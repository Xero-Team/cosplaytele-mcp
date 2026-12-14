"""HTTP API and static host for the optional gallery web UI.

Routes mount on the same Starlette app as the MCP transport through
``MCPServer.custom_route``, so one process serves both ``/mcp`` and the UI with
no extra dependency (Starlette and uvicorn already ship with ``mcp``).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import secrets
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode, urljoin

import httpx
from starlette.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Route

from cosplaytele_mcp.adult_labels import apply_adult_labels
from cosplaytele_mcp.ai import apply_ai_filter
from cosplaytele_mcp.http import (
    DEFAULT_HEADERS,
    HTTP_LIMITS,
    HTTP_TIMEOUT,
    AssetTooLargeError,
    Http,
    OutboundUrlError,
    describe_error,
)
from cosplaytele_mcp.models import (
    DEFAULT_IMAGE_LIMIT,
    MAX_IMAGE_LIMIT,
    Gallery,
    ImageAsset,
    VideoAsset,
)
from cosplaytele_mcp.service import (
    AllSourcesFailedError,
    flag_gallery,
    search_galleries,
    source_catalog,
)
from cosplaytele_mcp.sources import (
    SOURCE_TYPES,
    SourceError,
    SourceRegistry,
    source_allowed_hosts,
)
from cosplaytele_mcp.store import Store
from cosplaytele_mcp.version import __version__
from cosplaytele_mcp.video import (
    VIDEO_ALLOWED_HOSTS,
    VideoError,
    media_playlist,
    resolve_embed,
    stream_kind,
)
from cosplaytele_mcp.web.auth import WebAuth
from cosplaytele_mcp.web.imagecache import (
    OUTPUT_FORMATS,
    WIDTH_MAX,
    WIDTH_MIN,
    ImageCache,
    Variant,
)
from cosplaytele_mcp.web.jobs import JobRunner

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from starlette.requests import Request

    from cosplaytele_mcp.web.config import WebConfig

logger = logging.getLogger(__name__)

SOURCE_IDS: tuple[str, ...] = tuple(cls.id for cls in SOURCE_TYPES)
UNAUTHORIZED = {"error": "unauthorized"}
DOWNLOAD_KINDS = ("gallery", "video")
IMAGE_FORMATS = tuple(OUTPUT_FORMATS)
FRONTEND_HINT = "The gallery UI is served by the Nuxt frontend; this process only exposes /api/*."


def _encode_headers(headers: dict[str, str]) -> str:
    raw = json.dumps(headers, sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_headers(value: str | None) -> dict[str, str]:
    if not value:
        return {}
    padded = value + "=" * (-len(value) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded))
    except ValueError, TypeError:
        return {}
    if not isinstance(payload, dict):
        return {}
    return {str(name): str(item) for name, item in payload.items()}


def _int_param(request: Request, name: str, default: int, *, low: int, high: int) -> int:
    raw = request.query_params.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(low, min(high, value))


def _bool_param(request: Request, name: str, default: bool) -> bool:
    raw = request.query_params.get(name)
    if raw is None:
        return default
    return raw.lower() not in {"0", "false", "no", "off"}


def _optional_int(request: Request, name: str, *, low: int, high: int) -> int | None:
    raw = request.query_params.get(name)
    if raw is None or raw == "":
        return None
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    return max(low, min(high, value))


def _format_param(request: Request) -> str | None:
    raw = request.query_params.get("f")
    if raw is None or raw == "":
        return None
    value = raw.strip().lower()
    if value not in OUTPUT_FORMATS:
        raise ValueError(f"f must be one of {', '.join(IMAGE_FORMATS)}")
    return value


def _json(model: Any) -> JSONResponse:
    data = model.model_dump(mode="json") if hasattr(model, "model_dump") else model
    return JSONResponse(data)


def _error(message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


# Hop-by-hop headers are dropped; the player only needs the range metadata.
STREAM_HEADERS = (
    "content-length",
    "content-range",
    "accept-ranges",
    "last-modified",
    "etag",
)
# CDNs often serve MP4 as a generic binary type, which <video> refuses to play.
GENERIC_TYPES = {"", "application/octet-stream", "binary/octet-stream", "text/plain"}


def _streaming(upstream: httpx.Response, mime: str | None = None) -> StreamingResponse:
    """Relay an open upstream response, closing it when the client disconnects."""
    headers = {name: upstream.headers[name] for name in STREAM_HEADERS if name in upstream.headers}
    headers.setdefault("cache-control", "no-store")
    content_type = upstream.headers.get("content-type", "")
    if mime and content_type.split(";", 1)[0].strip().lower() in GENERIC_TYPES:
        content_type = mime

    async def body() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(
        body(),
        status_code=upstream.status_code,
        media_type=content_type or "application/octet-stream",
        headers=headers,
    )


def _rewrite_playlist(text: str, base: str, headers: dict[str, str]) -> str:
    """Point every playlist entry at ``/api/video/segment`` so the player stays proxied."""
    encoded = _encode_headers(headers) if headers else ""
    lines: list[str] = []
    for line in text.splitlines():
        entry = line.strip()
        if not entry or entry.startswith("#"):
            lines.append(line)
            continue
        params = {"u": urljoin(base, entry)}
        if encoded:
            params["h"] = encoded
        lines.append(f"/api/video/segment?{urlencode(params)}")
    return "\n".join(lines) + "\n"


class WebApp:
    """Owns the HTTP surface, the proxy cache, and the background download jobs."""

    def __init__(
        self,
        config: WebConfig,
        *,
        registry: SourceRegistry | None = None,
        http: Http | None = None,
        video_http: Http | None = None,
        store: Store | None = None,
        images: ImageCache | None = None,
    ) -> None:
        self.config = config
        self.auth = WebAuth(config.api_key, secure_cookie=config.secure_cookie)
        self._registry = registry
        self._http = http
        self._video_http = video_http
        self._store = store
        self._images = images
        self._jobs: JobRunner | None = None
        self._clients: list[httpx.AsyncClient] = []
        self._lock = asyncio.Lock()
        self._ready = False

    # lifecycle ---------------------------------------------------------

    @property
    def registry(self) -> SourceRegistry:
        if self._registry is None:  # pragma: no cover - guarded by ensure()
            raise RuntimeError("web app is not initialized")
        return self._registry

    @property
    def http(self) -> Http:
        if self._http is None:  # pragma: no cover - guarded by ensure()
            raise RuntimeError("web app is not initialized")
        return self._http

    @property
    def video_http(self) -> Http:
        if self._video_http is None:  # pragma: no cover - guarded by ensure()
            raise RuntimeError("web app is not initialized")
        return self._video_http

    @property
    def store(self) -> Store:
        if self._store is None:  # pragma: no cover - guarded by ensure()
            raise RuntimeError("web app is not initialized")
        return self._store

    @property
    def images(self) -> ImageCache:
        if self._images is None:  # pragma: no cover - guarded by ensure()
            raise RuntimeError("web app is not initialized")
        return self._images

    @property
    def jobs(self) -> JobRunner:
        if self._jobs is None:  # pragma: no cover - guarded by ensure()
            raise RuntimeError("web app is not initialized")
        return self._jobs

    async def ensure(self) -> None:
        async with self._lock:
            if self._ready:
                return
            self.config.data_dir.mkdir(parents=True, exist_ok=True)
            if self._http is None:
                client = httpx.AsyncClient(
                    headers=DEFAULT_HEADERS,
                    follow_redirects=False,
                    timeout=HTTP_TIMEOUT,
                    limits=HTTP_LIMITS,
                )
                self._clients.append(client)
                self._http = Http(client, allowed_hosts=source_allowed_hosts())
            if self._video_http is None:
                client = httpx.AsyncClient(
                    headers=DEFAULT_HEADERS,
                    follow_redirects=False,
                    timeout=HTTP_TIMEOUT,
                    limits=HTTP_LIMITS,
                )
                self._clients.append(client)
                self._video_http = Http(client, allowed_hosts=VIDEO_ALLOWED_HOSTS)
            if self._registry is None:
                self._registry = SourceRegistry(self._http)
            if self._store is None:
                self._store = await asyncio.to_thread(Store, self.config.db_path)
            if self._images is None:
                self._images = ImageCache(self.config.image_dir, max_bytes=self.config.cache_bytes)
            self._jobs = JobRunner(
                store=self._store,
                http=self._http,
                video_http=self._video_http,
                registry=self._registry,
                downloads_dir=self.config.downloads_dir,
            )
            self._ready = True

    async def aclose(self) -> None:
        for client in self._clients:
            await client.aclose()
        self._clients.clear()
        if self._store is not None:
            await asyncio.to_thread(self._store.close)

    def install(self, server: Any) -> None:
        """Mount every route on an MCP server's Starlette app."""
        for route in self.routes():
            server.custom_route(route.path, methods=sorted(route.methods or []))(route.endpoint)

    def routes(self) -> list[Route]:
        return [
            Route("/", self.root, methods=["GET"]),
            Route("/api/health", self.health, methods=["GET"]),
            Route("/api/session", self.session_info, methods=["GET"]),
            Route("/api/session", self.create_session, methods=["POST"]),
            Route("/api/session", self.delete_session, methods=["DELETE"]),
            Route("/api/sources", self._guard(self.sources), methods=["GET"]),
            Route("/api/search", self._guard(self.search), methods=["GET"]),
            Route("/api/browse", self._guard(self.browse), methods=["GET"]),
            Route("/api/tag", self._guard(self.tag), methods=["GET"]),
            Route("/api/related", self._guard(self.related), methods=["GET"]),
            Route("/api/gallery", self._guard(self.gallery), methods=["GET"]),
            Route("/api/random", self._guard(self.random), methods=["GET"]),
            Route("/api/img", self._guard(self.image), methods=["GET"]),
            Route("/api/video", self._guard(self.video_stream), methods=["GET"]),
            Route("/api/video/playlist", self._guard(self.video_playlist), methods=["GET"]),
            Route("/api/video/segment", self._guard(self.video_segment), methods=["GET"]),
            Route("/api/favorites", self._guard(self.favorites), methods=["GET", "POST"]),
            Route("/api/favorites", self._guard(self.remove_favorite), methods=["DELETE"]),
            Route("/api/history", self._guard(self.history), methods=["GET", "POST"]),
            Route("/api/history", self._guard(self.clear_history), methods=["DELETE"]),
            Route("/api/jobs", self._guard(self.jobs_list), methods=["GET"]),
            Route("/api/jobs/{job_id:int}", self._guard(self.job_delete), methods=["DELETE"]),
            Route("/api/downloads", self._guard(self.start_download), methods=["POST"]),
            Route("/api/export", self._guard(self.export_markdown), methods=["GET"]),
        ]

    # root --------------------------------------------------------------

    async def root(self, request: Request) -> Response:
        """The UI is a separate Nuxt process; point at it when configured."""
        if self.config.frontend_url:
            return RedirectResponse(self.config.frontend_url, status_code=302)
        return JSONResponse({"error": FRONTEND_HINT}, status_code=404)

    # auth --------------------------------------------------------------

    def _guard(self, handler: Any) -> Any:
        async def endpoint(request: Request) -> Response:
            await self.ensure()
            if not self.auth.authorized(request):
                return JSONResponse(
                    UNAUTHORIZED,
                    status_code=401,
                    headers={"www-authenticate": 'Bearer realm="cosplaytele"'},
                )
            return await handler(request)

        return endpoint

    async def session_info(self, request: Request) -> Response:
        """Tell the frontend whether the current cookie or header is valid."""
        await self.ensure()
        if not self.auth.authorized(request):
            return JSONResponse(UNAUTHORIZED, status_code=401)
        return JSONResponse({"ok": True})

    async def create_session(self, request: Request) -> Response:
        payload = await _json_body(request)
        token = payload.get("token")
        if not isinstance(token, str):
            header = request.headers.get("authorization", "")
            token = header[7:] if header[:7].lower() == "bearer " else None
        if not self.auth.check_token(token):
            return _error("invalid api key", 401)
        response = JSONResponse({"ok": True})
        response.headers["set-cookie"] = self.auth.set_cookie_header()
        return response

    async def delete_session(self, request: Request) -> Response:
        response = JSONResponse({"ok": True})
        response.headers["set-cookie"] = self.auth.clear_cookie_header()
        return response

    async def health(self, request: Request) -> Response:
        await self.ensure()
        return JSONResponse(
            {
                "ok": True,
                "version": __version__,
                "sources": len(SOURCE_IDS),
                "auth": "required",
                "cache_bytes": self.images.size(),
            }
        )

    # catalog and listings ----------------------------------------------

    async def sources(self, request: Request) -> Response:
        return _json({"items": [info.model_dump(mode="json") for info in source_catalog()]})

    async def search(self, request: Request) -> Response:
        query = (request.query_params.get("q") or "").strip()
        if not query:
            return _error("q must not be blank", 400)
        source = request.query_params.get("source") or "all"
        if source != "all" and source not in SOURCE_IDS:
            return _error(f"unknown source {source!r}", 400)
        try:
            page = await search_galleries(
                self.registry,
                query,
                source=source,
                page=_int_param(request, "page", 1, low=1, high=100),
                category=request.query_params.get("category") or None,
                exclude_ai=_bool_param(request, "exclude_ai", True),
            )
        except (SourceError, AllSourcesFailedError) as exc:
            return _error(str(exc), 502)
        except httpx.HTTPError as exc:
            return _error(describe_error(exc), 502)
        return JSONResponse(self.listing_payload(page, search=True))

    async def browse(self, request: Request) -> Response:
        source = request.query_params.get("source") or ""
        site = self._site(source)
        if site is None:
            return _error(f"unknown source {source!r}", 400)
        sort = request.query_params.get("sort") or "popular"
        page = _int_param(request, "page", 1, low=1, high=100)
        category = request.query_params.get("category") or None
        period = request.query_params.get("period") or None
        exclude_ai = _bool_param(request, "exclude_ai", True)
        try:
            if sort == "latest":
                if not site.supports_latest:
                    return _error(f"{site.name} does not support latest listings", 400)
                result = await site.latest(page, category)
            else:
                if not site.supports_popular:
                    return _error(f"{site.name} does not support popular listings", 400)
                result = await site.popular(page, category, period=period)
        except (SourceError, httpx.HTTPError) as exc:
            return _error(describe_error(exc), 502)
        if exclude_ai:
            result = apply_ai_filter(result, True)
        return JSONResponse(self.listing_payload(apply_adult_labels(result)))

    async def tag(self, request: Request) -> Response:
        source = request.query_params.get("source") or ""
        tag = (request.query_params.get("tag") or "").strip()
        site = self._site(source)
        if site is None:
            return _error(f"unknown source {source!r}", 400)
        if not tag:
            return _error("tag must not be blank", 400)
        exclude_ai = _bool_param(request, "exclude_ai", True)
        try:
            result = await site.by_tag(
                tag, _int_param(request, "page", 1, low=1, high=100), exclude_ai=exclude_ai
            )
        except (SourceError, httpx.HTTPError) as exc:
            return _error(describe_error(exc), 502)
        if exclude_ai:
            result = apply_ai_filter(result, True)
        return JSONResponse(self.listing_payload(apply_adult_labels(result)))

    async def related(self, request: Request) -> Response:
        source = request.query_params.get("source") or ""
        path = (request.query_params.get("path") or "").strip()
        site = self._site(source)
        if site is None:
            return _error(f"unknown source {source!r}", 400)
        if not path:
            return _error("path must not be blank", 400)
        exclude_ai = _bool_param(request, "exclude_ai", True)
        try:
            result = await site.related(
                path, _int_param(request, "page", 1, low=1, high=100), exclude_ai=exclude_ai
            )
        except (SourceError, httpx.HTTPError) as exc:
            return _error(describe_error(exc), 502)
        if exclude_ai:
            result = apply_ai_filter(result, True)
        return JSONResponse(self.listing_payload(apply_adult_labels(result)))

    async def random(self, request: Request) -> Response:
        candidates = [site for site in self.registry.all() if site.supports_popular]
        if not candidates:
            return _error("no source supports browsing", 400)
        site = secrets.choice(candidates)
        try:
            page = await site.popular(1)
        except (SourceError, httpx.HTTPError) as exc:
            return _error(describe_error(exc), 502)
        items = apply_ai_filter(page, True).items
        if not items:
            return _error(f"{site.name} returned no galleries", 404)
        return _json({"source": site.id, "item": secrets.choice(items).model_dump(mode="json")})

    # gallery -----------------------------------------------------------

    async def gallery(self, request: Request) -> Response:
        source = request.query_params.get("source") or ""
        path = (request.query_params.get("path") or "").strip()
        site = self._site(source)
        if site is None:
            return _error(f"unknown source {source!r}", 400)
        if not path:
            return _error("path must not be blank", 400)
        offset = _int_param(request, "offset", 0, low=0, high=100_000)
        limit = _int_param(request, "limit", DEFAULT_IMAGE_LIMIT, low=0, high=MAX_IMAGE_LIMIT)
        try:
            gallery = flag_gallery(await site.gallery(path, offset=offset, limit=limit))
        except (SourceError, httpx.HTTPError) as exc:
            return _error(describe_error(exc), 502)
        return JSONResponse(self.gallery_payload(gallery))

    def listing_payload(self, page: Any, *, search: bool = False) -> dict[str, Any]:
        """Serialize a listing page and attach a thumbnail proxy path per item."""
        payload = page.model_dump(mode="json")
        items: list[dict[str, Any]] = []
        for raw in payload["items"]:
            source = raw.get("source") or payload.get("source")
            raw.setdefault("source", source)
            raw["thumb"] = self.thumb_path(source, raw.get("thumbnail_url"))
            items.append(raw)
        payload["items"] = items
        if not search:
            payload.setdefault("successful_sources", [])
            payload.setdefault("errors", [])
        return payload

    def thumb_path(self, source: str | None, url: str | None) -> str | None:
        if not url or source not in SOURCE_IDS:
            return None
        headers = getattr(self.registry.get(source), "image_request_headers", None) or {}
        return self.proxy_path(ImageAsset(url=url, headers=dict(headers)))

    def _with_thumb(self, item: dict[str, Any]) -> dict[str, Any]:
        # Stored rows keep the bare thumbnail URL; rebuild the proxy path so the
        # image still carries the per-source request headers (some hosts 403
        # without them).
        return {**item, "thumb": self.thumb_path(item.get("source"), item.get("thumbnail_url"))}

    def gallery_payload(self, gallery: Gallery) -> dict[str, Any]:
        assets = gallery.image_assets or [ImageAsset(url=url) for url in gallery.image_urls]
        payload = gallery.model_dump(mode="json")
        payload["images"] = [
            {"url": asset.url, "proxy": self.proxy_path(asset), "headers": asset.headers}
            for asset in assets
        ]
        payload["videos"] = [
            {
                "url": asset.url,
                "kind": stream_kind(asset.url, asset.kind),
                "poster": self.proxy_path(ImageAsset(url=asset.poster)) if asset.poster else None,
                "proxy": self.video_proxy_path(asset),
                "headers": asset.headers,
            }
            for asset in gallery.video_assets
        ]
        return payload

    def proxy_path(self, asset: ImageAsset) -> str:
        params = {"u": asset.url}
        if asset.headers:
            params["h"] = _encode_headers(asset.headers)
        return f"/api/img?{urlencode(params)}"

    def video_proxy_path(self, asset: VideoAsset) -> str:
        kind = stream_kind(asset.url, asset.kind)
        params: dict[str, str] = {"u": asset.url}
        if kind == "mp4":
            endpoint = "/api/video"
        else:
            endpoint = "/api/video/playlist"
            if kind == "embed":
                params["embed"] = "1"
        if asset.headers:
            params["h"] = _encode_headers(asset.headers)
        return f"{endpoint}?{urlencode(params)}"

    async def image(self, request: Request) -> Response:
        url = request.query_params.get("u")
        if not url:
            return _error("u must not be blank", 400)
        try:
            variant = Variant(
                width=_optional_int(request, "w", low=WIDTH_MIN, high=WIDTH_MAX),
                quality=_optional_int(request, "q", low=1, high=100),
                fmt=_format_param(request),
            )
        except ValueError as exc:
            return _error(str(exc), 400)
        headers = _decode_headers(request.query_params.get("h"))
        try:
            path, mime, hit = await self.images.fetch(self.http, url, headers, variant)
        except AssetTooLargeError as exc:
            return _error(f"image is larger than the proxy limit: {exc.size} bytes", 413)
        except OutboundUrlError:
            return _error("image host is not on the source allowlist", 403)
        except httpx.HTTPError as exc:
            return _error(describe_error(exc), 502)
        return FileResponse(
            path,
            media_type=mime,
            headers={
                "cache-control": "public, max-age=604800, immutable",
                "x-image-cache": "hit" if hit else "miss",
            },
        )

    # video playback ----------------------------------------------------

    async def video_stream(self, request: Request) -> Response:
        """Proxy a progressive video file, forwarding Range so the player can seek."""
        url = request.query_params.get("u")
        if not url:
            return _error("u must not be blank", 400)
        headers = _decode_headers(request.query_params.get("h"))
        requested = request.headers.get("range")
        if requested:
            headers["Range"] = requested
        try:
            upstream = await self.video_http.open_stream(url, headers=headers or None)
        except OutboundUrlError:
            return _error("video host is not on the allowlist", 403)
        except (httpx.HTTPError, AssetTooLargeError) as exc:
            return _error(describe_error(exc), 502)
        return _streaming(upstream, "video/mp4")

    async def video_playlist(self, request: Request) -> Response:
        """Return a media playlist whose segments point back at this server."""
        url = request.query_params.get("u")
        if not url:
            return _error("u must not be blank", 400)
        headers = _decode_headers(request.query_params.get("h"))
        try:
            source = (
                await resolve_embed(self.video_http, url, headers)
                if request.query_params.get("embed") == "1"
                else url
            )
            text, base = await media_playlist(self.video_http, source, headers or None)
        except OutboundUrlError:
            return _error("video host is not on the allowlist", 403)
        except (httpx.HTTPError, VideoError) as exc:
            return _error(describe_error(exc), 502)
        return PlainTextResponse(
            _rewrite_playlist(text, base, headers),
            media_type="application/vnd.apple.mpegurl",
            headers={"cache-control": "no-store"},
        )

    async def video_segment(self, request: Request) -> Response:
        url = request.query_params.get("u")
        if not url:
            return _error("u must not be blank", 400)
        headers = _decode_headers(request.query_params.get("h"))
        requested = request.headers.get("range")
        if requested:
            headers["Range"] = requested
        try:
            upstream = await self.video_http.open_stream(url, headers=headers or None)
        except OutboundUrlError:
            return _error("video host is not on the allowlist", 403)
        except httpx.HTTPError as exc:
            return _error(describe_error(exc), 502)
        return _streaming(upstream)

    # favorites, history, jobs -------------------------------------------

    async def favorites(self, request: Request) -> Response:
        if request.method == "POST":
            payload = await _json_body(request)
            problem = _valid_item(payload)
            if problem:
                return _error(problem, 400)
            await asyncio.to_thread(self.store.add_favorite, payload)
        items = await asyncio.to_thread(self.store.list_favorites)
        return _json({"items": [self._with_thumb(item) for item in items]})

    async def remove_favorite(self, request: Request) -> Response:
        payload = await _json_body(request)
        source = payload.get("source") or request.query_params.get("source")
        path = payload.get("path") or request.query_params.get("path")
        if not source or not path:
            return _error("source and path are required", 400)
        removed = await asyncio.to_thread(self.store.remove_favorite, str(source), str(path))
        return _json({"removed": removed})

    async def history(self, request: Request) -> Response:
        if request.method == "POST":
            payload = await _json_body(request)
            problem = _valid_item(payload)
            if problem:
                return _error(problem, 400)
            await asyncio.to_thread(self.store.record_view, payload)
        items = await asyncio.to_thread(self.store.list_history)
        return _json({"items": [self._with_thumb(item) for item in items]})

    async def clear_history(self, request: Request) -> Response:
        await asyncio.to_thread(self.store.clear_history)
        return _json({"ok": True})

    async def jobs_list(self, request: Request) -> Response:
        items = await asyncio.to_thread(self.store.list_jobs)
        return _json({"items": [_job_payload(job) for job in items]})

    async def job_delete(self, request: Request) -> Response:
        job_id = int(request.path_params["job_id"])
        cancelled = self.jobs.cancel(job_id)
        removed = await asyncio.to_thread(self.store.delete_job, job_id)
        return _json({"removed": removed, "cancelled": cancelled})

    async def start_download(self, request: Request) -> Response:
        payload = await _json_body(request)
        kind = payload.get("kind") or "gallery"
        problem = _valid_item(payload)
        if problem:
            return _error(problem, 400)
        if kind not in DOWNLOAD_KINDS:
            return _error(f"kind must be one of {DOWNLOAD_KINDS}", 400)
        source = str(payload["source"])
        path = str(payload["path"])
        title = str(payload.get("title") or "")
        if kind == "video":
            job = await self.jobs.start_video(source, path, int(payload.get("index") or 0), title)
        else:
            job = await self.jobs.start_gallery(source, path, title)
        return _json(_job_payload(job))

    # export ------------------------------------------------------------

    async def export_markdown(self, request: Request) -> Response:
        source = request.query_params.get("source") or ""
        path = (request.query_params.get("path") or "").strip()
        site = self._site(source)
        if site is None:
            return _error(f"unknown source {source!r}", 400)
        if not path:
            return _error("path must not be blank", 400)
        try:
            gallery = flag_gallery(await site.gallery(path, offset=0, limit=MAX_IMAGE_LIMIT))
        except (SourceError, httpx.HTTPError) as exc:
            return _error(describe_error(exc), 502)
        lines = [
            f"# {gallery.title}",
            "",
            f"- 源站：<{gallery.url}>",
            f"- 来源：`{gallery.source}`",
        ]
        if gallery.tags:
            lines.append("- 标签：" + "、".join(f"`{tag}`" for tag in gallery.tags))
        if gallery.image_count is not None:
            lines.append(f"- 图片：{gallery.image_count}")
        lines.extend(["", "## 图片", ""])
        assets = gallery.image_assets or [ImageAsset(url=url) for url in gallery.image_urls]
        for index, asset in enumerate(assets, start=1):
            lines.append(f"![{index}]({self.proxy_path(asset)})")
        lines.append("")
        filename = f"{gallery.source}-{gallery.path.strip('/').rsplit('/', 1)[-1] or 'gallery'}.md"
        return PlainTextResponse(
            "\n".join(lines),
            media_type="text/markdown; charset=utf-8",
            headers={"content-disposition": f'attachment; filename="{filename}"'},
        )

    # helpers -----------------------------------------------------------

    def _site(self, source: str) -> Any:
        if source not in SOURCE_IDS:
            return None
        return self.registry.get(source)


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        payload = await request.json()
    except ValueError, UnicodeDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _valid_item(payload: dict[str, Any]) -> str | None:
    source = payload.get("source")
    path = payload.get("path")
    if not isinstance(source, str) or source not in SOURCE_IDS:
        return "source must be a known source id"
    if not isinstance(path, str) or not path.strip():
        return "path must not be blank"
    return None


def _job_payload(job: Any) -> dict[str, Any]:
    return {
        "id": job.id,
        "kind": job.kind,
        "source": job.source,
        "path": job.path,
        "title": job.title,
        "status": job.status,
        "total": job.total,
        "done": job.done,
        "file_path": job.file_path,
        "error": job.error,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
    }

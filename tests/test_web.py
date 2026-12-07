import base64
import io
import time
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from PIL import Image
from starlette.applications import Starlette
from starlette.testclient import TestClient

from cosplaytele_mcp import server
from cosplaytele_mcp.http import AssetTooLargeError, OutboundUrlError
from cosplaytele_mcp.models import Gallery, ImageAsset, ListingItem, ListingPage, VideoAsset
from cosplaytele_mcp.service import AllSourcesFailedError
from cosplaytele_mcp.store import Store
from cosplaytele_mcp.web import WebApp, WebConfig
from cosplaytele_mcp.web.auth import WebAuth
from cosplaytele_mcp.web.imagecache import ImageCache

API_KEY = "test-key-123"


def png_bytes(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (200, 40, 90)).save(buffer, "PNG")
    return buffer.getvalue()


class StubSource:
    supports_search = True
    supports_popular = True
    supports_latest = True
    image_request_headers: ClassVar[dict[str, str]] = {}
    name = "Stub"
    base_url = "https://stub.example"

    def __init__(self, source_id: str = "cosplaytele") -> None:
        self.id = source_id
        self.calls = 0

    def item(self, title: str = "Miku") -> ListingItem:
        return ListingItem(
            title=title,
            path=f"/{title.lower()}/",
            url=f"{self.base_url}/{title.lower()}/",
            thumbnail_url=f"{self.base_url}/thumb.webp",
            tags=["hatsune miku"],
        )

    async def search(
        self, query: str, page: int, category: str | None, *, exclude_ai: bool
    ) -> ListingPage:
        self.calls += 1
        return ListingPage(source=self.id, page=page, has_next_page=False, items=[self.item()])

    async def popular(
        self, page: int, category: str | None = None, period: str | None = None
    ) -> ListingPage:
        return ListingPage(source=self.id, page=page, has_next_page=False, items=[self.item()])

    async def latest(self, page: int, category: str | None = None) -> ListingPage:
        return ListingPage(
            source=self.id, page=page, has_next_page=False, items=[self.item("Latest")]
        )

    async def by_tag(self, tag: str, page: int, *, exclude_ai: bool = True) -> ListingPage:
        return ListingPage(source=self.id, page=page, has_next_page=False, items=[self.item()])

    async def related(self, path: str, page: int, *, exclude_ai: bool = True) -> ListingPage:
        return ListingPage(source=self.id, page=page, has_next_page=False, items=[self.item()])

    async def gallery(self, path: str, *, offset: int = 0, limit: int | None = None) -> Gallery:
        images = [
            ImageAsset(url=f"{self.base_url}/1.webp", headers={"Referer": self.base_url}),
            ImageAsset(url=f"{self.base_url}/2.webp", headers={"Referer": self.base_url}),
        ]
        window = images[offset : offset + limit] if limit else images[offset:]
        return Gallery(
            source=self.id,
            title="Miku set",
            path=path,
            url=f"{self.base_url}{path}",
            tags=["hatsune miku"],
            image_count=2,
            image_offset=offset,
            has_more_images=offset + len(window) < 2,
            image_urls=[asset.url for asset in window],
            image_assets=window,
        )


class StubRegistry:
    def __init__(self, *sources: StubSource) -> None:
        self._sources = {source.id: source for source in sources}

    def get(self, source_id: str) -> StubSource:
        return self._sources[source_id]

    def all(self) -> list[StubSource]:
        return list(self._sources.values())

    def by_url(self, url: str) -> StubSource:
        return next(iter(self._sources.values()))


class StubHttp:
    def __init__(self) -> None:
        self.fetches = 0
        self.failure: Exception | None = None
        self.content = b"\x89PNG\r\n\x1a\nfake"
        self.content_type = "image/png"

    async def get_binary(
        self,
        url: str,
        *,
        max_bytes: int,
        referer: str | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[bytes, str]:
        if self.failure is not None:
            raise self.failure
        self.fetches += 1
        return self.content, self.content_type


@pytest.fixture
def registry() -> StubRegistry:
    return StubRegistry(StubSource())


@pytest.fixture
def state(tmp_path: Path) -> tuple[WebApp, StubHttp]:
    http = StubHttp()
    store = Store(tmp_path / "db.sqlite3")
    images = ImageCache(tmp_path / "images")
    config = WebConfig(api_key=API_KEY, data_dir=tmp_path)
    app = WebApp(
        config,
        registry=StubRegistry(StubSource()),
        http=http,  # type: ignore[arg-type]
        video_http=http,  # type: ignore[arg-type]
        store=store,
        images=images,
    )
    return app, http


@pytest.fixture
def client(state: tuple[WebApp, StubHttp]) -> Any:
    app, _ = state
    starlette_app = Starlette(routes=app.routes())
    with TestClient(starlette_app) as test_client:
        test_client.headers.update({"authorization": f"Bearer {API_KEY}"})
        yield test_client


class VideoStubHttp:
    """Stands in for the video-only Http: streams and playlist reads are scripted."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str] | None]] = []
        self.playlist = (
            "#EXTM3U\n#EXTINF:2,\nhttps://o.chvideo.online/a/seg_1.ts\n"
            "#EXTINF:2,\nhttps://o.chvideo.online/a/seg_2.ts\n"
        )
        self.body = b"fake-mp4"
        self.content_type = "binary/octet-stream"
        self.embed_page: str | None = None

    async def open_stream(
        self, url: str, *, method: str = "GET", headers: dict[str, str] | None = None
    ) -> httpx.Response:
        self.calls.append((url, headers))
        return httpx.Response(
            206,
            headers={"content-range": "bytes 0-7/16", "content-type": self.content_type},
            content=self.body,
        )

    async def get(
        self, url: str, *, headers: dict[str, str] | None = None, cache: bool = True
    ) -> httpx.Response:
        self.calls.append((url, headers))
        if self.embed_page is not None and "/embed/" in url:
            return httpx.Response(200, text=self.embed_page)
        return httpx.Response(200, text=self.playlist)


def video_state(tmp_path: Path) -> tuple[WebApp, VideoStubHttp]:
    video_http = VideoStubHttp()
    app = WebApp(
        WebConfig(api_key=API_KEY, data_dir=tmp_path),
        registry=StubRegistry(StubSource()),
        http=StubHttp(),  # type: ignore[arg-type]
        video_http=video_http,  # type: ignore[arg-type]
        store=Store(tmp_path / "db.sqlite3"),
        images=ImageCache(tmp_path / "images"),
    )
    return app, video_http


def drop_headers(client: TestClient) -> TestClient:
    client.headers.pop("authorization", None)
    return client


def test_root_explains_the_frontend_is_separate(tmp_path: Path) -> None:
    app = WebApp(WebConfig(api_key=API_KEY, data_dir=tmp_path))
    with TestClient(Starlette(routes=app.routes())) as client:
        response = client.get("/")
    assert response.status_code == 404
    assert "Nuxt" in response.json()["error"]


def test_root_redirects_to_the_frontend(tmp_path: Path) -> None:
    config = WebConfig(api_key=API_KEY, data_dir=tmp_path, frontend_url="http://127.0.0.1:3000/")
    app = WebApp(config)
    with TestClient(Starlette(routes=app.routes())) as client:
        response = client.get("/", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "http://127.0.0.1:3000/"


def test_api_requires_auth(client: TestClient) -> None:
    drop_headers(client)
    assert client.get("/api/sources").status_code == 401
    assert client.get("/api/health").status_code == 200


def test_session_info_reports_cookie_state(client: TestClient) -> None:
    assert client.get("/api/session").status_code == 200
    drop_headers(client)
    assert client.get("/api/session").status_code == 401
    assert client.post("/api/session", json={"token": API_KEY}).status_code == 200
    assert client.get("/api/session").status_code == 200


def test_session_cookie_unlocks_the_api(client: TestClient) -> None:
    drop_headers(client)
    assert client.post("/api/session", json={"token": "wrong"}).status_code == 401
    response = client.post("/api/session", json={"token": API_KEY})
    assert response.status_code == 200
    assert "httponly" in response.headers["set-cookie"].lower()
    assert client.get("/api/sources").status_code == 200


def test_x_api_key_header_is_accepted(client: TestClient) -> None:
    drop_headers(client)
    response = client.get("/api/sources", headers={"x-api-key": API_KEY})
    assert response.status_code == 200


def test_sources_payload(client: TestClient) -> None:
    payload = client.get("/api/sources").json()
    assert payload["items"][0]["id"] == "cosplaytele"
    assert payload["items"][0]["supports_search"] is True


def test_search_returns_thumbnail_proxies(client: TestClient) -> None:
    payload = client.get("/api/search", params={"q": "miku", "source": "all"}).json()
    assert payload["query"] == "miku"
    item = payload["items"][0]
    assert item["source"] == "cosplaytele"
    assert item["thumb"].startswith("/api/img?u=")
    assert payload["errors"] == []


def test_browse_returns_listing_items(client: TestClient) -> None:
    payload = client.get("/api/browse", params={"source": "cosplaytele"}).json()
    assert payload["source"] == "cosplaytele"
    assert payload["items"][0]["thumb"].startswith("/api/img?u=")


def test_browse_rejects_unknown_source(client: TestClient) -> None:
    response = client.get("/api/browse", params={"source": "nope"})
    assert response.status_code == 400


def test_tag_and_related(client: TestClient) -> None:
    tag = client.get("/api/tag", params={"source": "cosplaytele", "tag": "miku"})
    assert tag.status_code == 200
    related = client.get("/api/related", params={"source": "cosplaytele", "path": "/miku/"})
    assert related.status_code == 200


def test_gallery_payload_carries_proxy_and_headers(client: TestClient) -> None:
    payload = client.get("/api/gallery", params={"source": "cosplaytele", "path": "/miku/"}).json()
    assert payload["title"] == "Miku set"
    assert payload["images"][0]["proxy"].startswith("/api/img?u=")
    assert "h=" in payload["images"][0]["proxy"]
    assert payload["images"][0]["headers"] == {"Referer": "https://stub.example"}


def test_gallery_window_limits_images(client: TestClient) -> None:
    payload = client.get(
        "/api/gallery", params={"source": "cosplaytele", "path": "/miku/", "limit": 1}
    ).json()
    assert len(payload["images"]) == 1
    assert payload["has_more_images"] is True


def test_image_proxy_serves_and_caches(client: TestClient, state: tuple[WebApp, StubHttp]) -> None:
    app, http = state
    path = app.proxy_path(ImageAsset(url="https://stub.example/1.webp"))
    first = client.get(path)
    second = client.get(path)
    assert first.status_code == 200
    assert first.headers["x-image-cache"] == "miss"
    assert second.headers["x-image-cache"] == "hit"
    assert http.fetches == 1


def test_image_proxy_resizes_and_converts(
    client: TestClient, state: tuple[WebApp, StubHttp]
) -> None:
    _, http = state
    http.content = png_bytes(64, 32)
    params = {"u": "https://stub.example/1.png", "w": "32", "f": "webp"}
    first = client.get("/api/img", params=params)
    second = client.get("/api/img", params=params)
    assert first.status_code == 200
    assert first.headers["content-type"] == "image/webp"
    assert first.headers["x-image-cache"] == "miss"
    assert second.headers["x-image-cache"] == "hit"
    with Image.open(io.BytesIO(first.content)) as image:
        assert image.size == (32, 16)
    assert http.fetches == 1


def test_image_proxy_ignores_upscale_and_keeps_original(
    client: TestClient, state: tuple[WebApp, StubHttp]
) -> None:
    _, http = state
    http.content = png_bytes(32, 16)
    response = client.get("/api/img", params={"u": "https://stub.example/1.png", "w": "5000"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    with Image.open(io.BytesIO(response.content)) as image:
        assert image.size == (32, 16)


def test_image_proxy_rejects_invalid_modifiers(client: TestClient) -> None:
    assert (
        client.get("/api/img", params={"u": "https://stub.example/1.jpg", "w": "wide"}).status_code
        == 400
    )
    assert (
        client.get("/api/img", params={"u": "https://stub.example/1.jpg", "f": "bmp"}).status_code
        == 400
    )


def test_image_proxy_rejects_offsite_hosts(
    client: TestClient, state: tuple[WebApp, StubHttp]
) -> None:
    _, http = state
    http.failure = OutboundUrlError("nope", request=None)
    response = client.get("/api/img", params={"u": "https://evil.example/1.jpg"})
    assert response.status_code == 403


def test_image_proxy_reports_oversized_assets(
    client: TestClient, state: tuple[WebApp, StubHttp]
) -> None:
    _, http = state
    http.failure = AssetTooLargeError(999, 10)
    response = client.get("/api/img", params={"u": "https://stub.example/1.jpg"})
    assert response.status_code == 413


def test_image_proxy_reports_upstream_errors(
    client: TestClient, state: tuple[WebApp, StubHttp]
) -> None:
    _, http = state
    http.failure = httpx.ConnectError("boom")
    response = client.get("/api/img", params={"u": "https://stub.example/1.jpg"})
    assert response.status_code == 502


def test_favorites_round_trip(client: TestClient) -> None:
    item = {
        "source": "cosplaytele",
        "path": "/miku/",
        "title": "Miku",
        "url": "u",
        "thumbnail_url": "https://stub.example/thumb.jpg",
    }
    saved = client.post("/api/favorites", json=item).json()["items"][0]
    assert saved["title"] == "Miku"
    assert saved["thumb"].startswith("/api/img?u=https%3A%2F%2Fstub.example%2Fthumb.jpg")
    removed = client.request("DELETE", "/api/favorites", json=item).json()
    assert removed["removed"] is True
    assert client.get("/api/favorites").json()["items"] == []


def test_favorites_reject_unknown_source(client: TestClient) -> None:
    response = client.post("/api/favorites", json={"source": "nope", "path": "/x/"})
    assert response.status_code == 400


def test_history_records_progress(client: TestClient) -> None:
    item = {"source": "cosplaytele", "path": "/miku/", "title": "Miku", "image_index": 3}
    payload = client.post("/api/history", json=item).json()
    assert payload["items"][0]["image_index"] == 3
    assert client.request("DELETE", "/api/history").json() == {"ok": True}
    assert client.get("/api/history").json()["items"] == []


def test_download_job_reaches_done(client: TestClient) -> None:
    job = client.post(
        "/api/downloads",
        json={"kind": "gallery", "source": "cosplaytele", "path": "/miku/", "title": "Miku"},
    ).json()
    assert job["kind"] == "gallery"
    for _ in range(60):
        jobs = client.get("/api/jobs").json()["items"]
        if jobs and jobs[0]["status"] in {"done", "error"}:
            break
        time.sleep(0.05)
    assert jobs[0]["status"] == "done", jobs[0]
    assert jobs[0]["done"] == 2
    assert Path(jobs[0]["file_path"]).is_dir()


def test_download_rejects_unknown_kind(client: TestClient) -> None:
    response = client.post(
        "/api/downloads", json={"kind": "zip", "source": "cosplaytele", "path": "/miku/"}
    )
    assert response.status_code == 400


def test_export_markdown_uses_proxy_links(client: TestClient) -> None:
    response = client.get("/api/export", params={"source": "cosplaytele", "path": "/miku/"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert "![1](/api/img?u=" in response.text
    assert "Miku set" in response.text


def test_random_returns_a_gallery(client: TestClient) -> None:
    payload = client.get("/api/random").json()
    assert payload["source"] == "cosplaytele"
    assert payload["item"]["path"] == "/miku/"


def test_health_reports_cache_size(client: TestClient) -> None:
    payload = client.get("/api/health").json()
    assert payload["ok"] is True
    assert payload["auth"] == "required"


def encrypt_video_url(plaintext: str, key: str) -> str:
    raw_key = key.encode()
    iv = bytes(range(16))
    pad = 16 - (len(plaintext) % 16)
    padded = (plaintext + chr(pad) * pad).encode()
    encryptor = Cipher(algorithms.AES(raw_key), modes.CBC(iv)).encryptor()
    return base64.b64encode(iv + encryptor.update(padded) + encryptor.finalize()).decode()


def test_gallery_payload_exposes_each_video_kind(tmp_path: Path) -> None:
    app, _ = video_state(tmp_path)
    gallery = Gallery(
        source="cosplaytele",
        title="Miku set",
        path="/miku/",
        url="https://stub.example/miku/",
        image_urls=["https://stub.example/1.webp"],
        video_assets=[
            VideoAsset(
                url="https://cosplay3x.com/a.mp4",
                kind="mp4",
                headers={"Referer": "https://cosplay3x.com/"},
            ),
            VideoAsset(url="https://o.chvideo.online/a/index.m3u8", kind="hls"),
            VideoAsset(
                url="https://cossora.stream/embed/abc",
                kind="embed",
                poster="https://stub.example/poster.jpg",
            ),
        ],
    )
    payload = app.gallery_payload(gallery)
    first, second, third = payload["videos"]
    assert first["kind"] == "mp4"
    assert first["proxy"].startswith("/api/video?u=")
    assert "h=" in first["proxy"]
    assert second["kind"] == "hls"
    assert second["proxy"].startswith("/api/video/playlist?u=")
    assert "embed=1" not in second["proxy"]
    assert third["kind"] == "embed"
    assert "embed=1" in third["proxy"]
    assert third["poster"].startswith("/api/img?u=")


def test_video_proxy_forwards_range(tmp_path: Path) -> None:
    app, video_http = video_state(tmp_path)
    with TestClient(Starlette(routes=app.routes())) as client:
        client.headers.update({"authorization": f"Bearer {API_KEY}"})
        response = client.get(
            "/api/video",
            params={"u": "https://cosplay3x.com/a.mp4"},
            headers={"range": "bytes=0-7"},
        )
    assert response.status_code == 206
    assert response.content == b"fake-mp4"
    assert response.headers["content-range"] == "bytes 0-7/16"
    # A generic CDN content type would make <video> refuse to play the file.
    assert response.headers["content-type"] == "video/mp4"
    assert video_http.calls == [("https://cosplay3x.com/a.mp4", {"Range": "bytes=0-7"})]


def test_video_playlist_rewrites_segments_to_the_proxy(tmp_path: Path) -> None:
    app, _ = video_state(tmp_path)
    with TestClient(Starlette(routes=app.routes())) as client:
        client.headers.update({"authorization": f"Bearer {API_KEY}"})
        response = client.get(
            "/api/video/playlist", params={"u": "https://o.chvideo.online/a/index.m3u8"}
        )
    assert response.headers["content-type"].startswith("application/vnd.apple.mpegurl")
    assert "#EXTM3U" in response.text
    assert "/api/video/segment?u=https%3A%2F%2Fo.chvideo.online%2Fa%2Fseg_1.ts" in response.text
    assert "https://o.chvideo.online/a/seg_1.ts\n" not in response.text


def test_video_playlist_resolves_a_cossora_embed_first(tmp_path: Path) -> None:
    app, video_http = video_state(tmp_path)
    key = "0f89f1e917284cd2a90fa1a13e196729"
    stream = "https://cossora.stream/api-embed/a/index.m3u8?token=x"
    video_http.embed_page = (
        f"const videoURL='{encrypt_video_url(stream, key)}';decryptLink(videoURL, '{key}');"
    )
    embed = "https://cossora.stream/embed/8f1f0f6e-1b1b-4c4c-9a9a-2f2f2f2f2f2f"
    with TestClient(Starlette(routes=app.routes())) as client:
        client.headers.update({"authorization": f"Bearer {API_KEY}"})
        response = client.get("/api/video/playlist", params={"u": embed, "embed": "1"})
    assert response.status_code == 200
    assert [url for url, _ in video_http.calls] == [embed, stream]


def test_search_failure_maps_to_bad_gateway(
    client: TestClient, state: tuple[WebApp, StubHttp]
) -> None:
    app, _ = state
    failing = StubSource()
    failing.search = _raise  # type: ignore[method-assign]
    app._registry = StubRegistry(failing)
    response = client.get("/api/search", params={"q": "miku", "source": "cosplaytele"})
    assert response.status_code == 502
    assert "boom" in response.json()["error"]


async def _raise(*args: Any, **kwargs: Any) -> ListingPage:
    raise AllSourcesFailedError("boom")


def test_cookie_auth_rejects_tampering() -> None:
    auth = WebAuth(API_KEY)
    cookie = auth.issue_cookie(now=1000)
    assert auth.verify_cookie(cookie, now=1001) is True
    assert auth.verify_cookie(cookie + "0", now=1001) is False
    assert auth.verify_cookie(cookie, now=10**9) is False


def test_session_cookie_flags(tmp_path: Path) -> None:
    auth = WebAuth(API_KEY, secure_cookie=True)
    header = auth.set_cookie_header()
    assert "Secure" in header
    assert "HttpOnly" in header


def test_main_rejects_web_without_api_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.delenv("COSPLAYTELE_API_KEY", raising=False)
    with pytest.raises(SystemExit) as exc:
        server.main(
            [
                "--transport",
                "streamable-http",
                "--web",
                "--env-file",
                str(tmp_path / "missing.env"),
            ]
        )
    assert exc.value.code == 2
    assert "--api-key" in capsys.readouterr().err


def test_main_reads_api_key_from_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("COSPLAYTELE_API_KEY", raising=False)
    monkeypatch.setattr(server.mcp, "run", lambda **kwargs: None)
    env_file = tmp_path / ".env"
    env_file.write_text("COSPLAYTELE_API_KEY=from-dotenv\n", encoding="utf-8")
    server._web_state.clear()
    server.main(
        [
            "--transport",
            "streamable-http",
            "--web",
            "--env-file",
            str(env_file),
            "--data-dir",
            str(tmp_path),
        ]
    )
    app = server._web_state["app"]
    assert app.config.api_key == "from-dotenv"


def test_main_rejects_web_on_stdio() -> None:
    with pytest.raises(SystemExit) as exc:
        server.main(["--web", "--api-key", "x"])
    assert exc.value.code == 2


def test_main_mounts_web_and_still_runs_mcp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(server.mcp, "run", lambda **kwargs: captured.update(kwargs))
    server._web_state.clear()
    server.main(
        [
            "--transport",
            "streamable-http",
            "--web",
            "--api-key",
            API_KEY,
            "--env-file",
            str(tmp_path / "missing.env"),
            "--data-dir",
            str(tmp_path),
        ]
    )
    assert captured["transport"] == "streamable-http"
    assert "app" in server._web_state
    assert any(
        getattr(route, "path", "") == "/api/health" for route in server.mcp._custom_starlette_routes
    )

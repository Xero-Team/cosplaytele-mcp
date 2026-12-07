from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import unquote

from cosplaytele_mcp.htmlutil import looks_like_video
from cosplaytele_mcp.models import Gallery, ListingItem, ListingPage, VideoAsset
from cosplaytele_mcp.sources.base import GallerySource, SourceError

if TYPE_CHECKING:
    from typing import Any

API = "/api/embed"
PAGE_SIZE = 18
PHOTO_CHUNK = 100
DEFAULT_CATEGORY = "cosplay"
CATEGORIES = {"cosplay": "cosplay", "video": "cosplay"}
CATEGORY_ENDPOINTS = {"video": "getCvPostList"}
# The site serves photo sets from lovestatic and videos from chvideo.online.
EXTRA_HOSTS = ("https://s.lovestatic.com", "https://o.chvideo.online")


class NshensSource(GallerySource):
    """Nuxt site whose listings and posts come from its own JSON endpoints.

    The Video category is a separate id space, so its listing items use
    ``/video/<postId>`` (served by ``getCvPost``) while everything else uses
    ``/post/<postId>/<slug>`` (served by ``getPost``).
    """

    id = "nshens"
    name = "Nshens"
    base_url = "https://nshens.com"
    supports_search = False
    popular_kind = "archive"
    category_names = tuple(CATEGORIES)
    extra_hosts = EXTRA_HOSTS

    async def popular(
        self, page: int, category: str | None = None, period: str | None = None
    ) -> ListingPage:
        key = (category or DEFAULT_CATEGORY).strip().lower()
        endpoint = CATEGORY_ENDPOINTS.get(key, "getPostList")
        return await self._post_list(endpoint, self._category(category), page)

    async def latest(self, page: int, category: str | None = None) -> ListingPage:
        if category:
            return await self._post_list("getPostList", self._category(category), page)
        return await self._post_list("latestPost", None, page)

    async def by_tag(self, tag: str, page: int, exclude_ai: bool = True) -> ListingPage:
        label = tag.strip()
        if not label:
            raise SourceError("tag must not be blank")
        return await self._post_list("getPostList", label, page)

    async def related(self, path: str, page: int, exclude_ai: bool = True) -> ListingPage:
        gallery = await self.gallery(path, offset=0, limit=0)
        slug = next(
            (
                CATEGORIES[tag.strip().lower()]
                for tag in gallery.tags
                if tag.strip().lower() in CATEGORIES
            ),
            DEFAULT_CATEGORY,
        )
        listing = await self._post_list("getPostList", slug, page)
        return listing.model_copy(
            update={"items": [item for item in listing.items if item.path != gallery.path]}
        )

    async def gallery(self, path: str, *, offset: int = 0, limit: int | None = None) -> Gallery:
        resolved = self.resolve_path(path)
        kind, post_id, slug = _split_path(resolved)
        data, endpoint, query = await self._open_post(kind, post_id, slug)
        title = _text(data.get("title")) or _text(data.get("title_en"))
        if not title:
            raise SourceError(f"nshens post has no title: {resolved}")
        need = None if limit is None else max(offset, 0) + limit
        images = await self._photos(data, endpoint, query, need)
        videos = _videos(data)
        total = _int(data.get("total")) or None
        return self.make_gallery(
            title=title,
            path=resolved,
            url=self._canonical(data, resolved),
            images=images,
            offset=offset,
            limit=limit,
            total=total,
            complete=False,
            tags=_tags(data),
            published_at=_date(data.get("date")),
            has_video=bool(videos) or bool(data.get("videoList")) or looks_like_video(title),
            video_assets=videos,
        )

    async def _post_list(self, endpoint: str, slug: str | None, page: int) -> ListingPage:
        params = {"page": str(page), "pageSize": str(PAGE_SIZE)}
        if slug:
            params["slug"] = slug
        data = await self._data(endpoint, params)
        rows = data.get("list")
        if not isinstance(rows, list):
            raise SourceError(f"nshens {endpoint} returned no list")
        kind = "video" if "CvPost" in endpoint else "photo"
        items = [item for row in rows if (item := self._item(row, kind)) is not None]
        total = _int(data.get("total"))
        return ListingPage(
            source=self.id,
            page=page,
            has_next_page=page * PAGE_SIZE < total if total else len(items) >= PAGE_SIZE,
            items=items,
        )

    def _item(self, row: object, kind: str) -> ListingItem | None:
        if not isinstance(row, dict):
            return None
        post_id = _text(row.get("postId"))
        title = _text(row.get("title")) or _text(row.get("title_en"))
        if not post_id or not title:
            return None
        slug = _text(row.get("slug")) or ""
        video = _int(row.get("isVideo")) == 1
        # The Video category is a separate id space: its ids only resolve through
        # getCvPost, while latestPost mixes both kinds into the photo id space.
        path = (
            f"/video/{post_id}"
            if kind == "video"
            else f"/post/{post_id}" + (f"/{slug}" if slug else "")
        )
        return ListingItem(
            title=title,
            path=path,
            url=self._post_url(row, post_id, slug),
            thumbnail_url=_text(row.get("img")),
            published_at=_date(row.get("date")),
            has_video=video,
        )

    async def _open_post(
        self, kind: str, post_id: str, slug: str
    ) -> tuple[dict[str, Any], str, dict[str, str]]:
        """Load one post; this site keeps separate photo and video id spaces."""
        query = {"p": "1", "n": str(PHOTO_CHUNK)}
        if kind == "video":
            data = await self._maybe("getCvPost", {"id": post_id, **query})
            if data is None:
                raise SourceError(f"nshens video post was not found: {post_id}")
            return data, "getCvPost", {"id": post_id}
        if slug:
            data = await self._maybe("getPost", {"slug": slug, **query})
            if data is not None:
                return data, "getPost", {"slug": slug}
        if post_id:
            data = await self._maybe("getPost", {"id": post_id, **query})
            if data is not None:
                return data, "getPost", {"id": post_id}
        raise SourceError(
            f"nshens photo post was not found: {post_id or slug}. Video posts are only "
            "addressable through their listing path (/video/<postId>)."
        )

    async def _photos(
        self,
        data: dict[str, Any],
        endpoint: str,
        query: dict[str, str],
        need: int | None,
    ) -> list[str]:
        photos = _photo_urls(data)
        total = _int(data.get("total"))
        page = 1
        while need is not None and len(photos) < need and (not total or len(photos) < total):
            page += 1
            batch_data = await self._maybe(
                endpoint, {**query, "p": str(page), "n": str(PHOTO_CHUNK)}
            )
            if batch_data is None:
                break
            batch = _photo_urls(batch_data)
            if not batch:
                break
            photos.extend(batch)
            if len(batch) < PHOTO_CHUNK:
                break
        return photos

    async def _data(self, endpoint: str, params: dict[str, str]) -> dict[str, Any]:
        data = await self._maybe(endpoint, params)
        if data is None:
            raise SourceError(f"nshens {endpoint} returned no data")
        return data

    async def _maybe(self, endpoint: str, params: dict[str, str]) -> dict[str, Any] | None:
        payload = await self.http.get_json(
            f"{self.base_url}{API}/{endpoint}",
            referer=f"{self.base_url}/",
            params=params,
        )
        if not isinstance(payload, dict) or payload.get("errno") != 0:
            return None
        data = payload.get("data")
        return data if isinstance(data, dict) and data else None

    def _post_url(self, row: dict[str, Any], post_id: str, slug: str) -> str:
        year, month, day = (str(row.get(key) or "") for key in ("y", "m", "d"))
        if slug and year and month and day:
            return f"{self.base_url}/web/{year}/{month}/{day}/{slug}"
        return f"{self.base_url}/post/{post_id}"

    def _canonical(self, data: dict[str, Any], resolved: str) -> str:
        slug = _text(data.get("slug"))
        year, month, day = (str(data.get(key) or "") for key in ("y", "m", "d"))
        if slug and year and month and day:
            return f"{self.base_url}/web/{year}/{month}/{day}/{slug}"
        return f"{self.base_url}{resolved}"

    @staticmethod
    def _category(category: str | None) -> str:
        key = (category or DEFAULT_CATEGORY).strip().lower()
        return CATEGORIES.get(key, key)


def _split_path(resolved: str) -> tuple[str, str, str]:
    """Read ``(kind, post_id, slug)`` from a listing path or a site URL."""
    parts = [part for part in resolved.strip("/").split("/") if part]
    if len(parts) >= 2 and parts[0] == "video":
        return "video", parts[1], ""
    if len(parts) >= 2 and parts[0] == "post" and parts[1].isdigit():
        slug = unquote(parts[2]) if len(parts) > 2 else ""
        return "photo", parts[1], slug
    if len(parts) >= 5 and parts[0] == "web":
        return "photo", "", unquote(parts[4])
    return "photo", "", unquote(parts[-1]) if parts else ""


def _videos(data: dict[str, Any]) -> list[VideoAsset]:
    assets: list[VideoAsset] = []
    for item in data.get("videoList") or []:
        if not isinstance(item, dict):
            continue
        url = _text(item.get("videourl"))
        if not url:
            continue
        assets.append(VideoAsset(url=url, kind="mp4", poster=_text(item.get("poster"))))
    return assets


def _photo_urls(data: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for item in data.get("photoList") or []:
        if isinstance(item, dict):
            url = _text(item.get("photourl"))
            if url:
                urls.append(url)
    return urls


def _tags(data: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for item in data.get("tagList") or []:
        if isinstance(item, dict):
            name = _text(item.get("name"))
            if name:
                names.append(name)
    return list(dict.fromkeys(names))


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _int(value: object) -> int:
    try:
        return int(str(value))
    except TypeError, ValueError:
        return 0


def _date(value: object) -> str | None:
    text = _text(value)
    return text.split(" ", 1)[0] if text else None

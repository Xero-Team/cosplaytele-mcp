from __future__ import annotations

from typing import TYPE_CHECKING

from cosplaytele_mcp.htmlutil import looks_like_video
from cosplaytele_mcp.models import Gallery, ListingItem, ListingPage, VideoAsset
from cosplaytele_mcp.sources.base import GallerySource, SourceError

if TYPE_CHECKING:
    from typing import Any

API = "/api/mobile"
PAGE_SIZE = 18
IMAGE_CHUNK = 100
DEFAULT_CATEGORY = "cosplay"
CATEGORIES = {"cosplay": "cosplay", "video": "video"}
# Photo sets live on adclickto; video files may sit on either video CDN.
EXTRA_HOSTS = ("https://s.adclickto.com", "https://o.chvideo.online")
ARCHIVES = "/blog/archives"


class ChineseHottieSource(GallerySource):
    """Nuxt site whose cosplay archive is served from ``/api/mobile`` endpoints.

    Video posts expose ``videoList`` only for non-VIP entries; VIP posts keep the
    poster and duration but withhold the stream URL, so they stay a ``has_video``
    hint with no playable asset.
    """

    id = "chinesehottie"
    name = "Chinese Hottie"
    base_url = "https://www.chinesehottie.com"
    supports_search = False
    popular_kind = "archive"
    category_names = tuple(CATEGORIES)
    extra_hosts = EXTRA_HOSTS

    async def popular(
        self, page: int, category: str | None = None, period: str | None = None
    ) -> ListingPage:
        slug = self._category(category)
        endpoint = "getcvpostlist" if slug == "video" else "getpostlist"
        return await self._post_list(endpoint, slug, page)

    async def latest(self, page: int, category: str | None = None) -> ListingPage:
        if category:
            return await self.popular(page, category)
        return await self._post_list("latestPost", None, page)

    async def by_tag(self, tag: str, page: int, exclude_ai: bool = True) -> ListingPage:
        label = tag.strip()
        if not label:
            raise SourceError("tag must not be blank")
        return await self._post_list("getpostlist", label, page)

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
        listing = await self.popular(page, slug)
        return listing.model_copy(
            update={"items": [item for item in listing.items if item.path != gallery.path]}
        )

    async def gallery(self, path: str, *, offset: int = 0, limit: int | None = None) -> Gallery:
        resolved = self.resolve_path(path)
        kind, post_id = _split_path(resolved)
        endpoint = "getcvpost" if kind == "video" else "getpost"
        data = await self._post(endpoint, post_id, 1)
        title = _text(data.get("title"))
        if not title:
            raise SourceError(f"chinesehottie post has no title: {resolved}")
        need = None if limit is None else max(offset, 0) + limit
        images = [] if kind == "video" else await self._images(data, post_id, need)
        videos = _videos(data)
        total = _int(data.get("total")) or None
        return self.make_gallery(
            title=title,
            path=resolved,
            url=f"{self.base_url}{ARCHIVES}/{post_id}" + ("?type=cv" if kind == "video" else ""),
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
        rows = data.get("postList")
        if not isinstance(rows, list):
            raise SourceError(f"chinesehottie {endpoint} returned no list")
        kind = "video" if endpoint == "getcvpostlist" else "photo"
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
        title = _text(row.get("title"))
        if not post_id or not title:
            return None
        video = _int(row.get("isVideo")) == 1 or looks_like_video(title)
        # The video category is a separate id space: its ids only resolve through
        # getcvpost, while latestPost mixes both kinds into the photo id space.
        path = f"/video/{post_id}" if kind == "video" else f"{ARCHIVES}/{post_id}"
        url = f"{self.base_url}{ARCHIVES}/{post_id}" + ("?type=cv" if kind == "video" else "")
        return ListingItem(
            title=title,
            path=path,
            url=url,
            thumbnail_url=_text(row.get("img")),
            published_at=_date(row.get("date")),
            has_video=video,
        )

    async def _post(self, endpoint: str, post_id: str, page: int) -> dict[str, Any]:
        data = await self._maybe(
            endpoint, {"id": post_id, "page": str(page), "pageSize": str(IMAGE_CHUNK)}
        )
        if data is None:
            raise SourceError(f"chinesehottie {endpoint} post was not found: {post_id}")
        return data

    async def _images(self, data: dict[str, Any], post_id: str, need: int | None) -> list[str]:
        images = _image_urls(data)
        total = _int(data.get("total"))
        page = 1
        while need is not None and len(images) < need and (not total or len(images) < total):
            page += 1
            batch_data = await self._maybe(
                "getpost", {"id": post_id, "page": str(page), "pageSize": str(IMAGE_CHUNK)}
            )
            if batch_data is None:
                break
            batch = _image_urls(batch_data)
            if not batch:
                break
            images.extend(batch)
            if len(batch) < IMAGE_CHUNK:
                break
        return images

    async def _data(self, endpoint: str, params: dict[str, str]) -> dict[str, Any]:
        data = await self._maybe(endpoint, params)
        if data is None:
            raise SourceError(f"chinesehottie {endpoint} returned no data")
        return data

    async def _maybe(self, endpoint: str, params: dict[str, str]) -> dict[str, Any] | None:
        payload = await self.http.get_json(
            f"{self.base_url}{API}/{endpoint}",
            referer=f"{self.base_url}/blog/",
            params=params,
        )
        if not isinstance(payload, dict) or payload.get("errno") != 0:
            return None
        data = payload.get("data")
        return data if isinstance(data, dict) and data else None

    @staticmethod
    def _category(category: str | None) -> str:
        key = (category or DEFAULT_CATEGORY).strip().lower()
        return CATEGORIES.get(key, key)


def _split_path(resolved: str) -> tuple[str, str]:
    """Read ``(kind, post_id)``; this site keeps separate photo and video id spaces."""
    parts = [part for part in resolved.strip("/").split("/") if part]
    if len(parts) >= 2 and parts[0] == "video" and parts[1].isdigit():
        return "video", parts[1]
    last = parts[-1] if parts else ""
    if not last.isdigit():
        raise SourceError(f"chinesehottie path has no numeric post id: {resolved}")
    return "photo", last


def _image_urls(data: dict[str, Any]) -> list[str]:
    normal = data.get("normal")
    if not isinstance(normal, dict):
        return []
    urls = normal.get("imgList")
    if not isinstance(urls, list):
        return []
    return [url for url in urls if isinstance(url, str) and url.strip()]


def _videos(data: dict[str, Any]) -> list[VideoAsset]:
    assets: list[VideoAsset] = []
    for item in data.get("videoList") or []:
        if not isinstance(item, dict):
            continue
        url = _text(item.get("link"))
        if not url:
            continue
        assets.append(VideoAsset(url=url, kind="mp4", poster=_text(item.get("poster"))))
    return assets


def _tags(data: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for key in ("tagList", "categoryList"):
        for item in data.get(key) or []:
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

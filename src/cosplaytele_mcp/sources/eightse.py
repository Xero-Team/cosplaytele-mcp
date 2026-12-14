from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import quote

from cosplaytele_mcp.htmlutil import abs_url, attr, host_belongs, looks_like_video, path_of, text_of
from cosplaytele_mcp.models import Gallery, ListingItem, ListingPage, VideoAsset, needed_images
from cosplaytele_mcp.sources.base import GallerySource, SourceError

if TYPE_CHECKING:
    from selectolax.lexbor import LexborHTMLParser as HTMLParser, LexborNode as Node

BACKGROUND_URL_RE = re.compile(r"url\('?([^')]+)'?\)")
THUMB_SUFFIX_RE = re.compile(r"_[0-9]+x[0-9]+\.webp$", re.IGNORECASE)
PHOTO_COUNT_RE = re.compile(r"(\d+)\s*P", re.IGNORECASE)
VIDEO_COUNT_RE = re.compile(r"(\d+)\s*V", re.IGNORECASE)
# Detail pages inline their MP4 list as ``var domain = "..."; var videos = [...]``.
VIDEO_DOMAIN_RE = re.compile(r'var\s+domain\s*=\s*"([^"]+)"')
VIDEO_LIST_RE = re.compile(r"var\s+videos\s*=\s*(\[.*?\])\s*;", re.DOTALL)
# Detail pages hold 18 images each; the largest sets reach ~1100 photos.
MAX_PAGES = 80


class EightSeSource(GallerySource):
    id = "eightse"
    name = "8se"
    base_url = "https://8se.me"
    # Images are served from img.xchina.io (and upload.xchina.io for avatars).
    extra_hosts = ("https://xchina.io",)
    # The image CDN answers 403 unless the request advertises an image type.
    image_request_headers: ClassVar[dict[str, str]] = {"Accept": "image/avif,image/webp,*/*"}
    # /search.html renders its results client-side, so the HTML page the client
    # can reach holds no hits. Tag archives are the usable entry point.
    supports_search = False
    supports_latest = False
    popular_kind = "archive"
    category_names = ("cosplay",)

    async def popular(
        self, page: int, category: str | None = None, period: str | None = None
    ) -> ListingPage:
        slug = (category or "cosplay").strip()
        if not slug or "/" in slug:
            raise SourceError(f"Invalid 8se category {category!r}")
        return await self._listing(f"/photos/tag/{quote(slug, safe='-')}", page)

    async def by_tag(self, tag: str, page: int, exclude_ai: bool = True) -> ListingPage:
        label = tag.strip()
        if not label:
            raise SourceError("tag must not be blank")
        # Tag pages are addressed by the site's own slug (stockings, lingerie, ...).
        return await self._listing(f"/photos/tag/{quote(label, safe='-')}", page)

    async def gallery(self, path: str, *, offset: int = 0, limit: int | None = None) -> Gallery:
        resolved = self.resolve_path(path)
        url = self.absolute(resolved)
        first = await self.http.get_html(url, referer=f"{self.base_url}/")
        title = self._title(first)
        if not title:
            raise SourceError(f"8se title missing: {url}")
        tags = self._tags(first)
        image_count = self._image_count(first)
        videos = self._videos(first, url)
        has_video = bool(videos) or looks_like_video(title, first.html or "")
        budget = needed_images(offset, limit)
        if budget == 0:
            return self.make_gallery(
                title=title,
                path=resolved,
                url=url,
                images=[],
                offset=offset,
                limit=limit,
                complete=False,
                has_more=True,
                total=image_count,
                tags=tags,
                has_video=has_video,
                video_assets=videos,
            )
        images: list[str] = []
        seen: set[str] = set()
        visited: set[str] = set()
        document = first
        page_url = url
        stopped = False
        for _ in range(MAX_PAGES):
            visited.add(page_url)
            for image in self._page_images(document):
                if image not in seen:
                    seen.add(image)
                    images.append(image)
            next_url = self._next_page(page_url, document)
            if budget is not None and len(images) >= budget:
                stopped = next_url is not None
                break
            if not next_url or next_url in visited:
                break
            page_url = next_url
            document = await self.http.get_html(page_url, referer=url)
        else:
            stopped = self._next_page(page_url, document) is not None
        if not images:
            raise SourceError(f"8se gallery has no images: {url}")
        return self.make_gallery(
            title=title,
            path=resolved,
            url=url,
            images=images,
            offset=offset,
            limit=limit,
            complete=not stopped,
            has_more=stopped,
            total=image_count if stopped else None,
            tags=tags,
            has_video=has_video,
            video_assets=videos,
        )

    async def _listing(self, path: str, page: int) -> ListingPage:
        url = f"{self.base_url}{path}"
        if page > 1:
            url = f"{url}/{page}"
        document = await self.http.get_html(url, referer=f"{self.base_url}/")
        items = self.listing_items(document)
        has_next = document.css_first("a.next[href]") is not None
        return ListingPage(source=self.id, page=page, has_next_page=has_next, items=items)

    def listing_items(self, document: HTMLParser) -> list[ListingItem]:
        items: list[ListingItem] = []
        seen: set[str] = set()
        for node in document.css("div.list.photo-list div.item.photo"):
            link = node.css_first('a[href^="/photo/id-"]')
            href = abs_url(self.base_url, attr(link, "href"))
            if not href:
                continue
            path = path_of(href)
            if path in seen:
                continue
            title = attr(link, "title") or text_of(node.css_first("div.title"))
            if not title:
                continue
            counts = text_of(node.css_first("div.tags"))
            photo = PHOTO_COUNT_RE.search(counts)
            seen.add(path)
            items.append(
                ListingItem(
                    title=title,
                    path=path,
                    url=href,
                    thumbnail_url=self._background_image(node.css_first("div.img")),
                    image_count=int(photo.group(1)) if photo else None,
                    has_video=VIDEO_COUNT_RE.search(counts) is not None,
                )
            )
        return items

    def _page_images(self, document: HTMLParser) -> list[str]:
        images: list[str] = []
        for node in document.css("div.list.photo-items div.item.photo-image div.img"):
            thumb = self._background_image(node)
            if thumb:
                images.append(self._full_size(thumb))
        return images

    def _videos(self, document: HTMLParser, referer: str) -> list[VideoAsset]:
        """Read the page's ``var videos`` list; it is the only server-side MP4 source."""
        html = document.html or ""
        array = VIDEO_LIST_RE.search(html)
        if array is None:
            return []
        try:
            entries = json.loads(array.group(1))
        except ValueError:
            return []
        domain = VIDEO_DOMAIN_RE.search(html)
        base = domain.group(1) if domain else self.base_url
        assets: list[VideoAsset] = []
        seen: set[str] = set()
        for entry in entries if isinstance(entries, list) else []:
            path = entry.get("url") if isinstance(entry, dict) else None
            url = abs_url(base, str(path)) if path else None
            if not url or url in seen:
                continue
            seen.add(url)
            assets.append(VideoAsset(url=url, kind="mp4", headers={"Referer": referer}))
        return assets

    def _next_page(self, page_url: str, document: HTMLParser) -> str | None:
        href = attr(document.css_first("div.pager a.next"), "href")
        resolved = abs_url(page_url, href)
        if not resolved or not host_belongs(resolved, self.base_url):
            return None
        return resolved

    def _title(self, document: HTMLParser) -> str:
        for node in document.css(".info-card.photo-detail .item .text"):
            label = text_of(node)
            if label and not PHOTO_COUNT_RE.fullmatch(label):
                return label
        return ""

    def _image_count(self, document: HTMLParser) -> int | None:
        for node in document.css(".info-card.photo-detail .item .text"):
            match = PHOTO_COUNT_RE.fullmatch(text_of(node))
            if match:
                return int(match.group(1))
        return None

    def _tags(self, document: HTMLParser) -> list[str]:
        tags: list[str] = []
        for selector in (
            ".model-container a, .model-avatar-container a",
            '.tags-line a[href^="/photos/tag/"]',
        ):
            for node in document.css(selector):
                label = text_of(node)
                if label and label not in tags:
                    tags.append(label)
        return tags

    @staticmethod
    def _background_image(node: Node | None) -> str | None:
        style = attr(node, "style") or ""
        match = BACKGROUND_URL_RE.search(style)
        return match.group(1) if match else None

    @staticmethod
    def _full_size(url: str) -> str:
        # Listings and detail pages only ever embed the 600px webp preview;
        # the original JPEG sits at the same index without the size suffix.
        if THUMB_SUFFIX_RE.search(url):
            return THUMB_SUFFIX_RE.sub(".jpg", url)
        return url

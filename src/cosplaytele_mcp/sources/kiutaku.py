from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import parse_qsl, urlencode, urlsplit

from cosplaytele_mcp.htmlutil import (
    abs_url,
    attr,
    host_belongs,
    img_src,
    looks_like_video,
    path_of,
    text_of,
)
from cosplaytele_mcp.models import Gallery, ListingItem, ListingPage, needed_images
from cosplaytele_mcp.sources.base import GallerySource, SourceError

if TYPE_CHECKING:
    from selectolax.lexbor import LexborHTMLParser as HTMLParser

PAGE_SUFFIX_RE = re.compile(r"\s*-\s*\(\s*Page\s+\d+\s*/\s*\d+\s*\)\s*$", re.IGNORECASE)
INFO_DATE_RE = re.compile(r"\b(\d{2})-(\d{2})-(\d{4})\b")


class KiutakuSource(GallerySource):
    id = "kiutaku"
    name = "Kiutaku"
    base_url = "https://kiutaku.com"
    listing_item_selector: ClassVar[str] = "div.blog > div.items-row"

    def _offset(self, page: int) -> int:
        return (page - 1) * 20

    async def popular(
        self, page: int, category: str | None = None, period: str | None = None
    ) -> ListingPage:
        return await self._listing(f"{self.base_url}/hot?start={self._offset(page)}", page)

    async def latest(self, page: int, category: str | None = None) -> ListingPage:
        return await self._listing(f"{self.base_url}/?start={self._offset(page)}", page)

    async def search(
        self, query: str, page: int, category: str | None, exclude_ai: bool = True
    ) -> ListingPage:
        if category:
            raise SourceError("Kiutaku does not support category filters")
        if not query.strip():
            return await self.latest(page)
        url = f"{self.base_url}/?{urlencode({'search': query.strip(), 'start': str(self._offset(page))})}"
        return await self._listing(url, page)

    async def gallery(self, path: str, *, offset: int = 0, limit: int | None = None) -> Gallery:
        resolved = self.resolve_path(path)
        url = self.absolute(resolved)
        first = await self.http.get_html(url, referer=f"{self.base_url}/")
        title = self._gallery_title(first)
        tags = list(
            dict.fromkeys(
                text_of(node).lstrip("#")
                for node in first.css("div.article-tags a.tag > span")
                if text_of(node)
            )
        )
        budget = needed_images(offset, limit)
        has_video = self._has_video(title, first.html or "")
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
                tags=tags,
                published_at=_published_at(first),
                has_video=has_video,
            )
        page_urls = [url]
        for node in first.css("nav.pagination a"):
            href = abs_url(self.base_url, attr(node, "href"))
            # Disabled controls keep href="javascript:;" so the theme can
            # intercept clicks; following them would try to leave the site.
            if href and host_belongs(href, self.base_url):
                page_urls.append(href)
        images: list[str] = []
        seen_images: set[str] = set()
        stopped = False
        all_pages = _unique_pages(page_urls)
        unique_pages = all_pages[:40]
        truncated = len(all_pages) > len(unique_pages)
        for index, page_url in enumerate(unique_pages):
            if budget is not None and len(images) >= budget:
                stopped = True
                break
            document = first if page_url == url else await self.http.get_html(page_url, referer=url)
            for src in self._page_images(document):
                if src not in seen_images:
                    seen_images.add(src)
                    images.append(src)
            if budget is not None and len(images) >= budget and index + 1 < len(unique_pages):
                stopped = True
                break
        if not images and not has_video:
            raise SourceError(f"{self.name} gallery has no images: {url}")
        return self.make_gallery(
            title=title,
            path=resolved,
            url=url,
            images=images,
            offset=offset,
            limit=limit,
            complete=not stopped and not truncated,
            has_more=stopped or truncated,
            tags=tags,
            published_at=_published_at(first),
            has_video=has_video,
        )

    async def _listing(self, url: str, page: int) -> ListingPage:
        document = await self.http.get_html(url, referer=f"{self.base_url}/")
        items = self.listing_items(document)
        next_link = document.css_first("a.pagination-next")
        has_next = False
        if next_link is not None:
            classes = (next_link.attributes.get("class") or "").split()
            has_next = "disabled" not in classes and next_link.attributes.get("disabled") is None
        return ListingPage(source=self.id, page=page, has_next_page=has_next, items=items)

    def listing_items(self, document: HTMLParser) -> list[ListingItem]:
        items: list[ListingItem] = []
        for node in document.css(self.listing_item_selector):
            link = node.css_first("a.item-link")
            href = abs_url(self.base_url, attr(link, "href"))
            title = text_of(node.css_first("h2")) or "Cosplay"
            if not href:
                continue
            items.append(
                ListingItem(
                    title=title,
                    path=path_of(href),
                    url=href,
                    thumbnail_url=img_src(node.css_first("img"), self.base_url),
                    has_video=self._has_video(title, ""),
                )
            )
        return items

    def _has_video(self, title: str, html: str) -> bool:
        return looks_like_video(title=title, html=html)

    def _gallery_title(self, document: HTMLParser) -> str:
        return (
            PAGE_SUFFIX_RE.sub(
                "", text_of(document.css_first("div.article-header, h1")) or "Cosplay"
            ).strip()
            or "Cosplay"
        )

    def _page_images(self, document: HTMLParser) -> list[str]:
        images: list[str] = []
        seen: set[str] = set()
        for img in document.css("div.article-fulltext img[src], div.article-fulltext img"):
            src = img_src(img, self.base_url)
            if src and src not in seen:
                seen.add(src)
                images.append(src)
        return images


def _page_key(url: str) -> tuple[str, int, str]:
    """Identify a page so ``/x`` and ``/x?page=1`` collapse into one entry."""
    parts = urlsplit(url)
    pairs = parse_qsl(parts.query)
    raw_page = next((value for name, value in pairs if name == "page"), "")
    rest = urlencode([(name, value) for name, value in pairs if name != "page"])
    return parts.path, int(raw_page) if raw_page.isdigit() else 1, rest


def _unique_pages(urls: list[str]) -> list[str]:
    seen: set[tuple[str, int, str]] = set()
    unique: list[str] = []
    for href in urls:
        key = _page_key(href)
        if key in seen:
            continue
        seen.add(key)
        unique.append(href)
    return unique


def _published_at(document: HTMLParser) -> str | None:
    """Date from ``div.article-info``, which renders it as ``17:50 06-12-2026``."""
    match = INFO_DATE_RE.search(text_of(document.css_first("div.article-info")))
    if not match:
        return None
    day, month, year = match.groups()
    try:
        return date(int(year), int(month), int(day)).isoformat()
    except ValueError:
        return None

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from cosplaytele_mcp.htmlutil import abs_url, img_src, text_of
from cosplaytele_mcp.models import Gallery, ListingItem, ListingPage
from cosplaytele_mcp.sources.base import GallerySource, SourceError

if TYPE_CHECKING:
    from selectolax.lexbor import LexborHTMLParser as HTMLParser

BASE = "https://www.wnacg.com"
CATEGORY = "cosplay"
# "寫真 & Cosplay": the only album category this source exposes.
CATEGORY_ID = 3
# Listing thumbnails come from t4, full-size pages from img5.
EXTRA_HOSTS = ("https://t4.qy0.ru", "https://img5.qy0.ru")
# The default mobile User-Agent gets a cut-down template that drops the album
# tags and per-album metadata, so this source asks for the desktop layout.
PAGE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
}
AID_RE = re.compile(r"aid-(\d+)")
PAGE_URLS_RE = re.compile(r'"page_url"\s*:\s*\[(.*?)\]', re.DOTALL)
JSON_URL_RE = re.compile(r'"(https?://[^"]+)"')
IMAGE_COUNT_RE = re.compile(r"(\d+)\s*張圖片")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


class WnacgSource(GallerySource):
    """Manga/photo album site; a gallery path points at one album id.

    The album index page carries the title and tags, while the reader data at
    ``photos-item-aid-<id>.html`` lists every page image at once.
    """

    id = "wnacg"
    name = "紳士漫畫 (wnacg)"
    base_url = BASE
    popular_kind = "archive"
    category_names = (CATEGORY,)
    extra_hosts = EXTRA_HOSTS

    async def popular(
        self, page: int, category: str | None = None, period: str | None = None
    ) -> ListingPage:
        self._check_category(category)
        return await self._listing(_category_url(page), page)

    async def latest(self, page: int, category: str | None = None) -> ListingPage:
        self._check_category(category)
        return await self._listing(_archive_url(page), page)

    async def search(
        self,
        query: str,
        page: int,
        category: str | None,
        exclude_ai: bool = True,
    ) -> ListingPage:
        self._check_category(category)
        if not query.strip():
            return await self.popular(page)
        return await self._listing(_search_url(query.strip(), page), page)

    async def gallery(self, path: str, *, offset: int = 0, limit: int | None = None) -> Gallery:
        resolved = self.resolve_path(path)
        match = AID_RE.search(resolved)
        if match is None:
            raise SourceError(f"wnacg path has no album id: {resolved}")
        album = match.group(1)
        url = f"{BASE}/photos-index-aid-{album}.html"
        document = await self.http.get_html(url, referer=f"{BASE}/", headers=PAGE_HEADERS)
        title = text_of(document.css_first("#bodywrap h2"))
        if not title:
            raise SourceError(f"wnacg album has no title: {resolved}")
        images = await self._album_images(album, referer=url)
        if not images:
            raise SourceError(f"wnacg album has no images: {resolved}")
        return self.make_gallery(
            title=title,
            path=resolved,
            url=url,
            images=images,
            offset=offset,
            limit=limit,
            tags=_tags(document),
            published_at=_published_at(document),
        )

    async def _album_images(self, album: str, *, referer: str) -> list[str]:
        response = await self.http.get(
            f"{BASE}/photos-item-aid-{album}.html", referer=referer, headers=PAGE_HEADERS
        )
        match = PAGE_URLS_RE.search(response.text)
        if match is None:
            return []
        images: list[str] = []
        seen: set[str] = set()
        for raw in JSON_URL_RE.findall(match.group(1)):
            url = raw.replace("http://", "https://", 1)
            if url not in seen:
                seen.add(url)
                images.append(url)
        return images

    async def _listing(self, url: str, page: int) -> ListingPage:
        document = await self.http.get_html(url, referer=f"{BASE}/", headers=PAGE_HEADERS)
        has_next = document.css_first("div.paginator span.next a") is not None
        return ListingPage(
            source=self.id, page=page, has_next_page=has_next, items=_items(document)
        )

    def _check_category(self, category: str | None) -> None:
        if category and category.strip().lower() != CATEGORY:
            raise SourceError(f"{self.name} lists the {CATEGORY} category only")


def _category_url(page: int) -> str:
    if page <= 1:
        return f"{BASE}/albums-index-cate-{CATEGORY_ID}.html"
    return f"{BASE}/albums-index-page-{page}-cate-{CATEGORY_ID}.html"


def _archive_url(page: int) -> str:
    if page <= 1:
        return f"{BASE}/albums-index.html"
    return f"{BASE}/albums-index-page-{page}.html"


def _search_url(query: str, page: int) -> str:
    params = {
        "q": query,
        "f": "_all",
        "syn": "yes",
        "s": "create_time_DESC",
        "p": str(page),
    }
    return f"{BASE}/search/?{urlencode(params)}"


def _items(document: HTMLParser) -> list[ListingItem]:
    items: list[ListingItem] = []
    for node in document.css("li.gallary_item"):
        link = node.css_first("div.pic_box a") or node.css_first("div.info .title a")
        href = abs_url(BASE, link.attributes.get("href") if link is not None else None)
        title = text_of(node.css_first("div.info .title a")) or text_of(
            node.css_first("div.pic_box img[alt]")
        )
        if not href or not title:
            continue
        meta = text_of(node.css_first("div.info_col"))
        count = IMAGE_COUNT_RE.search(meta)
        date = DATE_RE.search(meta)
        items.append(
            ListingItem(
                title=title,
                path=href.removeprefix(BASE),
                url=href,
                thumbnail_url=img_src(node.css_first("div.pic_box img"), BASE),
                published_at=date.group(1) if date else None,
                image_count=int(count.group(1)) if count else None,
            )
        )
    return items


def _tags(document: HTMLParser) -> list[str]:
    labels: list[str] = []
    for node in document.css("div.addtags a.tagshow"):
        label = text_of(node)
        if label and label not in labels:
            labels.append(label)
    return labels


def _published_at(document: HTMLParser) -> str | None:
    # The index page dates each page image; the first one is the album upload.
    date = DATE_RE.search(text_of(document.css_first("div.info_col")))
    return date.group(1) if date else None

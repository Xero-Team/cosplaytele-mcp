from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from cosplaytele_mcp.htmlutil import abs_url, attr, img_src, path_of, text_of
from cosplaytele_mcp.models import Gallery, ListingItem, ListingPage
from cosplaytele_mcp.sources.base import GallerySource, SourceError
from cosplaytele_mcp.sources.coswives import flight_document

if TYPE_CHECKING:
    from selectolax.lexbor import LexborHTMLParser as HTMLParser

# Images are served by UUID from a CDN host, not from galleryepic.com.
IMAGE_HOST = "https://static.galleryepic.xyz"
PHOTO_RE = re.compile(r"(\d+)\s*P")
SELFIE_RE = re.compile(r"(\d+)\s*S")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
# A coser-name filter returns at most a handful of cosers; their own pages are
# single-page lists, so searching deeper than the first few adds nothing.
MAX_SEARCH_COSERS = 3


class GalleryEpicSource(GallerySource):
    id = "galleryepic"
    name = "Gallery Epic"
    base_url = "https://galleryepic.com"
    extra_hosts = (IMAGE_HOST,)
    # /en/cosplays/N is the date-ordered archive; the site exposes no ranking.
    popular_kind = "archive"

    async def popular(
        self, page: int, category: str | None = None, period: str | None = None
    ) -> ListingPage:
        if category:
            raise SourceError(
                "Gallery Epic has no category pages. Use browse_tag with a coser name."
            )
        return await self._listing(page)

    async def latest(self, page: int, category: str | None = None) -> ListingPage:
        if category:
            raise SourceError(
                "Gallery Epic has no category pages. Use browse_tag with a coser name."
            )
        return await self._listing(page)

    async def search(
        self, query: str, page: int, category: str | None, exclude_ai: bool = True
    ) -> ListingPage:
        label = query.strip()
        if category:
            raise SourceError("Gallery Epic search does not take a category")
        if not label:
            return await self._listing(page)
        if page > 1:
            # The coser filter has no pagination behind it.
            return ListingPage(source=self.id, page=page, has_next_page=False, items=[])
        items: list[ListingItem] = []
        seen: set[str] = set()
        for coser_id in await self._coser_ids(label):
            document = await self.http.get_html(
                f"{self.base_url}/en/coser/{coser_id}/1",
                referer=f"{self.base_url}/en/cosers/1",
            )
            for item in self.listing_items(document):
                if item.path not in seen:
                    seen.add(item.path)
                    items.append(item)
        return ListingPage(source=self.id, page=page, has_next_page=False, items=items)

    async def gallery(self, path: str, *, offset: int = 0, limit: int | None = None) -> Gallery:
        resolved = self.resolve_path(path)
        url = self.absolute(resolved)
        cosplay_id = resolved.strip("/").rsplit("/", 1)[-1]
        if not cosplay_id.isdigit():
            raise SourceError(f"Invalid Gallery Epic cosplay path: {path}")
        document = await self.http.get_html(url, referer=f"{self.base_url}/en/cosplays/1")
        cosplay = self._cosplay_object(flight_document(document.html or ""), cosplay_id)
        images = [
            f"{IMAGE_HOST}/image/{image}"
            for image in cosplay.get("images") or []
            if isinstance(image, str) and image
        ]
        if not images:
            images = self._dom_images(document)
        if not images:
            raise SourceError(f"Gallery Epic gallery has no images: {url}")
        title = text_of(document.css_first("h1"))
        if not title:
            raise SourceError(f"Gallery Epic title missing: {url}")
        return self.make_gallery(
            title=title,
            path=resolved,
            url=url,
            images=images,
            offset=offset,
            limit=limit,
            tags=self._tags(cosplay),
            published_at=self._date(str(cosplay.get("createdAt") or "")),
            has_video=bool(cosplay.get("video")),
        )

    async def _listing(self, page: int) -> ListingPage:
        document = await self.http.get_html(
            f"{self.base_url}/en/cosplays/{page}",
            referer=f"{self.base_url}/en",
        )
        items = self.listing_items(document)
        has_next = f'/en/cosplays/{page + 1}"' in (document.html or "")
        return ListingPage(source=self.id, page=page, has_next_page=has_next, items=items)

    async def _coser_ids(self, label: str) -> list[str]:
        document = await self.http.get_html(
            f"{self.base_url}/en/cosers/1",
            referer=f"{self.base_url}/en",
            params={"coserName": label},
        )
        ids: list[str] = []
        for node in document.css('a[href^="/en/coser/"]'):
            parts = (
                path_of(str(abs_url(self.base_url, attr(node, "href")) or "")).strip("/").split("/")
            )
            if len(parts) < 3 or not parts[2].isdigit():
                continue
            if parts[2] not in ids:
                ids.append(parts[2])
        return ids[:MAX_SEARCH_COSERS]

    def listing_items(self, document: HTMLParser) -> list[ListingItem]:
        items: list[ListingItem] = []
        seen: set[str] = set()
        for link in document.css('a[href^="/en/cosplay/"]'):
            href = abs_url(self.base_url, attr(link, "href"))
            if not href:
                continue
            path = path_of(href)
            if path in seen:
                continue
            cover = link.css_first("img")
            character = text_of(link.css_first("h3"))
            parody = text_of(link.css_first("h3 + p"))
            title = character or attr(cover, "alt") or ""
            if not title:
                continue
            if parody:
                title = f"{title} ({parody})"
            counts = text_of(link.css_first("p.absolute"))
            seen.add(path)
            items.append(
                ListingItem(
                    title=title,
                    path=path,
                    url=href,
                    thumbnail_url=img_src(cover, self.base_url),
                    image_count=self._image_count(counts),
                )
            )
        return items

    def _dom_images(self, document: HTMLParser) -> list[str]:
        images: list[str] = []
        seen: set[str] = set()
        for node in document.css(f'img[src^="{IMAGE_HOST}/image/"]'):
            src = img_src(node, self.base_url)
            if src and src not in seen:
                seen.add(src)
                images.append(src)
        return images

    @staticmethod
    def _cosplay_object(flight: str, wanted: str) -> dict[str, Any]:
        decoder = json.JSONDecoder()
        fallback: dict[str, Any] = {}
        for match in re.finditer(r'"cosplay":\s*\{', flight):
            try:
                value, _ = decoder.raw_decode(flight, match.end() - 1)
            except json.JSONDecodeError:
                continue
            if not isinstance(value, dict):
                continue
            if str(value.get("id")) == wanted:
                return value
            if not fallback and value.get("images"):
                fallback = value
        return fallback

    @staticmethod
    def _tags(cosplay: dict[str, Any]) -> list[str]:
        tags: list[str] = []
        for entry in cosplay.get("charactersAndCosers") or []:
            if not isinstance(entry, dict):
                continue
            coser = entry.get("coser") or {}
            character = entry.get("character") or {}
            parody = character.get("parody") or {}
            for value in (
                coser.get("nameEnglish") or coser.get("name"),
                character.get("characterEnglish") or character.get("character"),
                parody.get("parodyEnglish") or parody.get("parody"),
            ):
                text = str(value or "").strip()
                if text and text not in tags:
                    tags.append(text)
        return tags

    @staticmethod
    def _image_count(counts: str) -> int | None:
        photo = PHOTO_RE.search(counts)
        selfie = SELFIE_RE.search(counts)
        total = (int(photo.group(1)) if photo else 0) + (int(selfie.group(1)) if selfie else 0)
        return total or None

    @staticmethod
    def _date(value: str) -> str | None:
        match = DATE_RE.search(value)
        return match.group(1) if match else None

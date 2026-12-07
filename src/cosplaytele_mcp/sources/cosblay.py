from __future__ import annotations

from typing import TYPE_CHECKING

from cosplaytele_mcp.htmlutil import attr, img_src, looks_like_video, text_of
from cosplaytele_mcp.sources.base import GallerySource, SourceError
from cosplaytele_mcp.wordpress import (
    fetch_wp_posts,
    fetch_wp_tag_id,
    fetch_wp_term_id,
    listing_from_posts,
    videos_from_html,
)

if TYPE_CHECKING:
    from selectolax.lexbor import LexborHTMLParser as HTMLParser

    from cosplaytele_mcp.models import Gallery, ListingPage

BASE = "https://cosblay.com"
POSTS_URL = f"{BASE}/wp-json/wp/v2/posts"
CATEGORIES_URL = f"{BASE}/wp-json/wp/v2/categories"
TAGS_URL = f"{BASE}/wp-json/wp/v2/tags"
CATEGORY = "cosplay"


class CosblaySource(GallerySource):
    """WordPress site whose listings come from WP REST and posts from the page HTML.

    Everything this source covers lives in the ``cosplay`` category, which is
    date-ordered, so the archive and the "latest" listing are the same feed.
    """

    id = "cosblay"
    name = "CosBlay"
    base_url = BASE
    popular_kind = "archive"
    category_names = (CATEGORY,)

    def __init__(self, http) -> None:
        super().__init__(http)
        self._cosplay_id: int | None = None

    async def popular(
        self, page: int, category: str | None = None, period: str | None = None
    ) -> ListingPage:
        return await self._listing(page, category)

    async def latest(self, page: int, category: str | None = None) -> ListingPage:
        return await self._listing(page, category)

    async def search(
        self,
        query: str,
        page: int,
        category: str | None,
        exclude_ai: bool = True,
    ) -> ListingPage:
        if not query.strip():
            return await self._listing(page, category)
        return await self._listing(page, category, search=query.strip())

    async def by_tag(self, tag: str, page: int, exclude_ai: bool = True) -> ListingPage:
        label = tag.strip()
        if not label:
            raise SourceError("tag must not be blank")
        tag_id = await fetch_wp_tag_id(self.http, TAGS_URL, referer=f"{BASE}/", tag=label)
        if tag_id is None:
            return await self.search(label, page, None, exclude_ai=exclude_ai)
        return await self._listing(page, None, extra={"tags": str(tag_id)})

    async def gallery(self, path: str, *, offset: int = 0, limit: int | None = None) -> Gallery:
        resolved = self.resolve_path(path)
        url = self.absolute(resolved)
        document = await self.http.get_html(url, referer=f"{BASE}/")
        title = text_of(document.css_first("h1.entry-title")) or text_of(
            document.css_first("article h1")
        )
        if not title:
            raise SourceError(f"cosblay gallery has no title: {url}")
        images = _images(document)
        if not images:
            raise SourceError(f"cosblay gallery has no images: {url}")
        videos = videos_from_html(document, BASE, referer=url)
        published = attr(document.css_first("time.entry-date[datetime]"), "datetime")
        return self.make_gallery(
            title=title,
            path=resolved,
            url=url,
            images=images,
            offset=offset,
            limit=limit,
            tags=_tags(document),
            published_at=published.split("T", 1)[0] if published else None,
            has_video=bool(videos) or looks_like_video(title=title),
            video_assets=videos,
        )

    async def _listing(
        self,
        page: int,
        category: str | None,
        *,
        search: str | None = None,
        extra: dict[str, str] | None = None,
    ) -> ListingPage:
        if category and category.strip().lower() != CATEGORY:
            raise SourceError(f"Cosblay lists the {CATEGORY} category only")
        params = dict(extra or {})
        params["categories"] = str(await self._category_id())
        posts, has_next = await fetch_wp_posts(
            self.http,
            POSTS_URL,
            page=page,
            referer=f"{BASE}/",
            search=search,
            extra=params,
        )
        return listing_from_posts(self.id, page, posts, has_next)

    async def _category_id(self) -> int:
        if self._cosplay_id is None:
            found = await fetch_wp_term_id(
                self.http, CATEGORIES_URL, referer=f"{BASE}/", term=CATEGORY
            )
            if found is None:
                raise SourceError(f"cosblay {CATEGORY} category not found")
            self._cosplay_id = found
        return self._cosplay_id


def _images(document: HTMLParser) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for node in document.css("div.entry-content img"):
        source = img_src(node, BASE)
        if source and source not in seen:
            seen.add(source)
            urls.append(source)
    return urls


def _tags(document: HTMLParser) -> list[str]:
    labels: list[str] = []
    for node in document.css("span.tags-links a"):
        label = text_of(node)
        if label and label not in labels:
            labels.append(label)
    return labels

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import quote, unquote

from cosplaytele_mcp.htmlutil import attr, img_src, text_of
from cosplaytele_mcp.sources.base import GallerySource, SourceError
from cosplaytele_mcp.wordpress import (
    fetch_wp_posts,
    fetch_wp_tag_id,
    listing_from_posts,
    videos_from_html,
)

if TYPE_CHECKING:
    from selectolax.lexbor import LexborHTMLParser as HTMLParser

    from cosplaytele_mcp.models import Gallery, ListingPage, VideoAsset

BASE = "https://cosplay3x.com"
POSTS_URL = f"{BASE}/wp-json/wp/v2/posts"
TAGS_URL = f"{BASE}/wp-json/wp/v2/tags"
# Article images are served from Google's Blogger CDN; originals are rehosted
# under wp-content/uploads on the site itself.
EXTRA_HOSTS = ("https://blogger.googleusercontent.com",)
VIDEO_SRC_ATTRS = ("data-c3x-original-video", "data-src", "src")


class Cosplay3XSource(GallerySource):
    """WordPress site: listings come from WP REST, posts from the rendered page.

    The REST body only carries the Blogger CDN previews, while the rendered page
    exposes the full-resolution originals in ``data-c3x-original`` and the video
    in a ``<video><source>`` tag, so ``gallery`` reads the HTML.
    """

    id = "cosplay3x"
    name = "Cosplay3X"
    base_url = BASE
    popular_kind = "archive"
    extra_hosts = EXTRA_HOSTS

    async def popular(
        self, page: int, category: str | None = None, period: str | None = None
    ) -> ListingPage:
        return await self.latest(page, category)

    async def latest(self, page: int, category: str | None = None) -> ListingPage:
        return await self._listing(page)

    async def search(
        self,
        query: str,
        page: int,
        category: str | None,
        exclude_ai: bool = True,
    ) -> ListingPage:
        return await self._listing(page, search=query.strip() or None)

    async def by_tag(self, tag: str, page: int, exclude_ai: bool = True) -> ListingPage:
        label = tag.strip()
        if not label:
            raise SourceError("tag must not be blank")
        tag_id = await fetch_wp_tag_id(self.http, TAGS_URL, referer=f"{BASE}/", tag=label)
        if tag_id is None:
            return await self.search(label, page, None, exclude_ai=exclude_ai)
        return await self._listing(page, extra={"tags": str(tag_id)})

    async def gallery(self, path: str, *, offset: int = 0, limit: int | None = None) -> Gallery:
        resolved = self.resolve_path(path)
        if not unquote(resolved.strip("/").rsplit("/", 1)[-1]):
            raise SourceError(f"cosplay3x path has no post slug: {resolved}")
        # Keep the percent-encoded path: post slugs are often Chinese, and this
        # URL doubles as the video Referer, which must stay ASCII to be sent.
        url = f"{BASE}{quote(resolved, safe='/%').rstrip('/')}/"
        document = await self.http.get_html(url, referer=f"{BASE}/")
        title = text_of(document.css_first(".entry-title")) or text_of(
            document.css_first("article h1")
        )
        if not title:
            raise SourceError(f"cosplay3x gallery has no title: {url}")
        images = _images(document)
        if not images:
            raise SourceError(f"cosplay3x gallery has no images: {url}")
        videos = _videos(document, url)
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
            has_video=bool(videos) or document.css_first("video") is not None,
            video_assets=videos,
        )

    async def _listing(
        self,
        page: int,
        *,
        search: str | None = None,
        extra: dict[str, str] | None = None,
    ) -> ListingPage:
        posts, has_next = await fetch_wp_posts(
            self.http,
            POSTS_URL,
            page=page,
            referer=f"{BASE}/",
            search=search,
            extra=extra,
        )
        return listing_from_posts(self.id, page, posts, has_next)


def _images(document: HTMLParser) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for node in document.css(".entry-content img, .penci-entry-content img"):
        source = img_src(node, BASE)
        if source and source not in seen:
            seen.add(source)
            urls.append(source)
    if urls:
        return urls
    for node in document.css("article img"):
        source = img_src(node, BASE)
        if source and source not in seen:
            seen.add(source)
            urls.append(source)
    return urls


def _videos(document: HTMLParser, referer: str) -> list[VideoAsset]:
    return videos_from_html(document, BASE, referer=referer, src_attrs=VIDEO_SRC_ATTRS)


def _tags(document: HTMLParser) -> list[str]:
    labels: list[str] = []
    for node in document.css("a[rel=tag]"):
        label = text_of(node)
        if label and label not in labels:
            labels.append(label)
    return labels

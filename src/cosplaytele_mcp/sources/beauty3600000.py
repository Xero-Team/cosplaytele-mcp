from __future__ import annotations

from urllib.parse import quote

from cosplaytele_mcp.htmlutil import abs_url, attr, img_src, path_of, slugify, text_of
from cosplaytele_mcp.models import Gallery, ListingItem, ListingPage
from cosplaytele_mcp.sources.base import GallerySource, SourceError
from cosplaytele_mcp.wordpress import images_from_html


class Beauty3600000Source(GallerySource):
    id = "beauty3600000"
    name = "3600000 Beauty"
    base_url = "https://3600000.xyz"
    # Full-size images are hotlinked from the author's own host.
    extra_hosts = ("https://reiobox.top",)
    supports_latest = False
    # The site's WordPress search endpoints (?s= and /wp-json/wp/v2/posts?search=)
    # exhaust PHP memory and return 500/fatal-error pages, so only browsing and
    # tag archives are usable.
    supports_search = False
    popular_kind = "archive"
    category_names = ("cosplay",)

    async def popular(
        self, page: int, category: str | None = None, period: str | None = None
    ) -> ListingPage:
        # /category/cosplay/ is cached empty by Cloudflare (0-byte body), so the
        # tag archive is used instead; it lists the same posts and still renders.
        suffix = f"/tag/cosplay/page/{page}/" if page > 1 else "/tag/cosplay/"
        return await self._listing(f"{self.base_url}{suffix}", page)

    async def search(
        self, query: str, page: int, category: str | None, exclude_ai: bool = True
    ) -> ListingPage:
        raise SourceError(
            f"{self.name} does not support search: the source site returns PHP memory errors "
            "for search requests. Use sort='popular' or browse_tag() instead."
        )

    async def by_tag(self, tag: str, page: int, exclude_ai: bool = True) -> ListingPage:
        slug = slugify(tag)
        if not slug:
            raise SourceError("tag must not be blank")
        encoded = quote(slug, safe="-")
        suffix = f"/tag/{encoded}/page/{page}/" if page > 1 else f"/tag/{encoded}/"
        return await self._listing(f"{self.base_url}{suffix}", page)

    async def gallery(self, path: str, *, offset: int = 0, limit: int | None = None) -> Gallery:
        resolved = self.resolve_path(path)
        url = self.absolute(resolved)
        document = await self.http.get_html(url, referer=f"{self.base_url}/")
        title = text_of(document.css_first("h1.entry-title, .entry-title, h1"))
        if not title:
            raise SourceError(f"3600000 title missing: {url}")
        tags = [text_of(node) for node in document.css("a[rel=tag]") if text_of(node)]
        content = document.css_first(".entry-content, article")
        html = content.html if content is not None else document.html or ""
        images = images_from_html(html, self.base_url)
        images = [src for src in images if "gravatar" not in src]
        if not images:
            raise SourceError(f"3600000 gallery has no images: {url}")
        return self.make_gallery(
            title=title,
            path=resolved,
            url=url,
            images=images,
            offset=offset,
            limit=limit,
            tags=tags,
        )

    async def _listing(self, url: str, page: int) -> ListingPage:
        document = await self.http.get_html(url, referer=f"{self.base_url}/")
        items: list[ListingItem] = []
        for node in document.css("article"):
            link = node.css_first(".entry-title a, h2 a") or node.css_first("a[rel=bookmark]")
            href = abs_url(self.base_url, attr(link, "href"))
            title = text_of(link)
            if not href or not title:
                continue
            items.append(
                ListingItem(
                    title=title,
                    path=path_of(href),
                    url=href,
                    thumbnail_url=img_src(node.css_first("img"), self.base_url),
                )
            )
        has_next = document.css_first("a.next, a.next.page-numbers") is not None
        return ListingPage(source=self.id, page=page, has_next_page=has_next, items=items)

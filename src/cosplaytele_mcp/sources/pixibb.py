from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cosplaytele_mcp.htmlutil import download_urls_from_html, path_of
from cosplaytele_mcp.sources.base import GallerySource, SourceError
from cosplaytele_mcp.wordpress import (
    fetch_wp_posts,
    fetch_wp_tag_id,
    images_from_html,
    listing_from_posts,
    wp_content_html,
    wp_date,
    wp_has_video,
    wp_terms,
    wp_title,
)

if TYPE_CHECKING:
    from cosplaytele_mcp.models import Gallery, ListingPage

# Every post on cosplay.pixibb.com sits in the Cosplay category (id 10); the
# other categories on the domain hold unrelated content.
BASE = "https://cosplay.pixibb.com"
COSPLAY_CATEGORY = "10"
GALLERY_FIELDS = ("id", "link", "title", "date", "content")
# The theme answers 403 on /wp-json/wp/v2/*, and a bare "/?rest_route=..." URL
# loses the route as soon as the query string is merged. index.php plus a
# rest_route query parameter keeps the route reachable.
REST_URL = f"{BASE}/index.php"
POSTS_ROUTE = {"rest_route": "/wp/v2/posts"}
TAGS_ROUTE = {"rest_route": "/wp/v2/tags"}


class PixibbSource(GallerySource):
    id = "pixibb"
    name = "PixiBB"
    base_url = BASE
    # Post bodies hotlink a rotating set of image hosts (imgx002, imgx006,
    # images01, images04, wpmedia001) that all live under pixibb.com.
    extra_hosts = ("https://pixibb.com",)
    # The REST API can only order by date; the site has no view or like ranking.
    popular_kind = "archive"
    category_names = ("cosplay",)

    async def popular(
        self, page: int, category: str | None = None, period: str | None = None
    ) -> ListingPage:
        return await self._posts(page, category)

    async def latest(self, page: int, category: str | None = None) -> ListingPage:
        return await self._posts(page, category)

    async def search(
        self, query: str, page: int, category: str | None, exclude_ai: bool = True
    ) -> ListingPage:
        return await self._posts(page, category, search=query)

    async def by_tag(self, tag: str, page: int, exclude_ai: bool = True) -> ListingPage:
        label = tag.strip()
        if not label:
            raise SourceError("tag must not be blank")
        tag_id = await fetch_wp_tag_id(
            self.http,
            REST_URL,
            referer=f"{self.base_url}/",
            tag=label,
            extra=TAGS_ROUTE,
        )
        if tag_id is None:
            return await self.search(label, page, None, exclude_ai=exclude_ai)
        return await self._posts(page, None, extra={"tags": str(tag_id)})

    async def gallery(self, path: str, *, offset: int = 0, limit: int | None = None) -> Gallery:
        resolved = self.resolve_path(path)
        url = self.absolute(resolved)
        slug = path_of(url).strip("/").split("/")[0]
        if not slug:
            raise SourceError(f"PixiBB post path is empty: {path}")
        # The REST payload carries the whole post body, so one request returns
        # every image; the HTML detail page would need ?/2/ pagination instead.
        entry = await self._post_by_slug(slug)
        title = wp_title(entry)
        if not title:
            raise SourceError(f"PixiBB title missing: {url}")
        content = wp_content_html(entry)
        images = images_from_html(content, self.base_url)
        if not images:
            raise SourceError(f"PixiBB gallery has no images: {url}")
        return self.make_gallery(
            title=title,
            path=resolved,
            url=url,
            images=images,
            offset=offset,
            limit=limit,
            tags=wp_terms(entry),
            published_at=wp_date(entry),
            has_video=wp_has_video(entry),
            download_urls=download_urls_from_html(content),
        )

    async def _category(self, category: str | None) -> str:
        if category and category.strip().lower() != "cosplay":
            raise SourceError(
                f"PixiBB listings are locked to the Cosplay category. Got {category!r}"
            )
        return COSPLAY_CATEGORY

    async def _posts(
        self,
        page: int,
        category: str | None,
        *,
        search: str = "",
        extra: dict[str, str] | None = None,
    ) -> ListingPage:
        params = {"categories": await self._category(category), **POSTS_ROUTE}
        if extra:
            params.update(extra)
        posts, has_next = await fetch_wp_posts(
            self.http,
            REST_URL,
            page=page,
            referer=f"{self.base_url}/",
            search=search or None,
            extra=params,
        )
        return listing_from_posts(self.id, page, posts, has_next)

    async def _post_by_slug(self, slug: str) -> dict[str, Any]:
        payload = await self.http.get_json(
            REST_URL,
            referer=f"{self.base_url}/",
            params={
                "slug": slug,
                "categories": COSPLAY_CATEGORY,
                **POSTS_ROUTE,
                "_embed": "wp:term",
                # _links and _embedded must stay so wp_terms() can read taxonomy data.
                "_fields": ",".join((*GALLERY_FIELDS, "_links", "_embedded")),
            },
        )
        for entry in payload if isinstance(payload, list) else []:
            if isinstance(entry, dict):
                return entry
        raise SourceError(f"PixiBB post not found: {slug}")

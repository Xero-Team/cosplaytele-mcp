"""Transport-agnostic gallery operations shared by the MCP tools and the web UI.

Everything here works on a ``SourceRegistry`` and returns models, so the same
call can serve a JSON-RPC tool result and an HTTP response. Timeouts are passed
in by the caller so the MCP layer keeps owning its own constants.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

import httpx

from cosplaytele_mcp import video as video_mod
from cosplaytele_mcp.adult_labels import label_gallery, label_listing_item
from cosplaytele_mcp.ai import apply_ai_filter, looks_like_ai
from cosplaytele_mcp.http import describe_error
from cosplaytele_mcp.models import (
    Gallery,
    ImageAsset,
    ListingItem,
    ListingPage,
    SearchHit,
    SearchPage,
    SourceFailure,
    SourceId,
    SourceInfo,
    VideoDownload,
)
from cosplaytele_mcp.sources import SOURCE_TYPES, SourceError

if TYPE_CHECKING:
    from pathlib import Path

    from cosplaytele_mcp.http import Http
    from cosplaytele_mcp.sources import SourceRegistry
    from cosplaytele_mcp.sources.base import GallerySource

logger = logging.getLogger(__name__)

SEARCHABLE_SOURCE_COUNT = sum(1 for cls in SOURCE_TYPES if cls.supports_search)
SEARCH_CONCURRENCY = max(6, SEARCHABLE_SOURCE_COUNT)
SOURCE_SEARCH_TIMEOUT = 35.0
SEARCH_TOTAL_TIMEOUT = 45.0
# Everia's WordPress search regularly needs 30-90s. Give an explicitly named
# source that budget without making every all-source search wait for it.
SINGLE_SOURCE_SEARCH_TIMEOUT = 90.0

ProgressCallback = Callable[[int, int, str], Awaitable[None]]


class AllSourcesFailedError(SourceError):
    """Every selected source failed, so there is nothing to return."""


def source_catalog() -> list[SourceInfo]:
    return [
        SourceInfo(
            id=cls.id,
            name=cls.name,
            base_url=cls.base_url,
            supports_popular=cls.supports_popular,
            supports_latest=cls.supports_latest,
            supports_search=cls.supports_search,
            popular_kind=cls.popular_kind,
            ranking_kinds=list(cls.ranking_kinds),
            categories=list(cls.category_names),
        )
        for cls in SOURCE_TYPES
    ]


def flag_gallery(gallery: Gallery) -> Gallery:
    """Add AI detection and age-coded label suffixes to one gallery."""
    if not gallery.is_ai:
        gallery = gallery.model_copy(
            update={
                "is_ai": looks_like_ai(title=gallery.title, path=gallery.path, tags=gallery.tags)
            },
        )
    return label_gallery(gallery)


def interleave_hits(groups: list[list[SearchHit]]) -> list[SearchHit]:
    """Round-robin the per-source groups so one site cannot bury the rest."""
    items: list[SearchHit] = []
    seen: set[tuple[str, str]] = set()
    index = 0
    while True:
        added = False
        for group in groups:
            if index >= len(group):
                continue
            hit = group[index]
            added = True
            key = (hit.source, hit.path)
            if key in seen:
                continue
            seen.add(key)
            items.append(hit)
        if not added:
            return items
        index += 1


def _hit_from_item(source: SourceId, item: ListingItem) -> SearchHit:
    return SearchHit(source=source, **item.model_dump())


def source_failure(source: SourceId, exc: Exception, detail: str) -> SourceFailure:
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)) or "timed out" in detail.lower():
        return SourceFailure(source=source, code="timeout", retryable=True, message=detail)
    if isinstance(exc, httpx.HTTPStatusError):
        return SourceFailure(
            source=source,
            code=f"http_{exc.response.status_code}",
            retryable=exc.response.status_code >= 500 or exc.response.status_code == 429,
            message=detail,
        )
    return SourceFailure(source=source, code="upstream_error", retryable=False, message=detail)


async def _search_site(
    site: GallerySource,
    query: str,
    page: int,
    category: str | None,
    exclude_ai: bool,
) -> ListingPage:
    try:
        return await site.search(query, page, category, exclude_ai=exclude_ai)
    except SourceError, httpx.HTTPError:
        raise
    except Exception as exc:
        raise SourceError(describe_error(exc)) from exc


SearchTask = asyncio.Task[tuple["GallerySource", ListingPage | Exception]]


async def _wait_for_search_tasks(
    tasks: list[SearchTask],
    task_sites: dict[SearchTask, GallerySource],
    total_timeout: float,
    record: Callable[[GallerySource, ListingPage | Exception], Awaitable[None]],
) -> None:
    pending = set(tasks)
    try:
        deadline = asyncio.get_running_loop().time() + total_timeout
        while pending:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            done, pending = await asyncio.wait(
                pending, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
            )
            if not done:
                break
            for task in done:
                site, outcome = task.result()
                await record(site, outcome)
        if not pending:
            return
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in pending:
            site = task_sites[task]
            await record(site, SourceError(f"search timed out after {total_timeout:g}s"))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


async def search_galleries(
    registry: SourceRegistry,
    query: str,
    *,
    source: SourceId | str = "all",
    page: int = 1,
    category: str | None = None,
    exclude_ai: bool = True,
    per_source_timeout: float | None = None,
    total_timeout: float | None = None,
    on_progress: ProgressCallback | None = None,
) -> SearchPage:
    """Search one source or every searchable source in parallel.

    Raises ``SourceError`` for a failed single-source search and
    ``AllSourcesFailedError`` when every selected source failed.
    """
    single_source = source != "all"
    if single_source:
        per_source_timeout = per_source_timeout or SINGLE_SOURCE_SEARCH_TIMEOUT
        total_timeout = total_timeout or per_source_timeout + 5.0
    else:
        per_source_timeout = per_source_timeout or SOURCE_SEARCH_TIMEOUT
        total_timeout = total_timeout or SEARCH_TOTAL_TIMEOUT

    sites = (
        [registry.get(source)]  # type: ignore[arg-type]
        if single_source
        else [site for site in registry.all() if site.supports_search]
    )
    semaphore = asyncio.Semaphore(SEARCH_CONCURRENCY)

    async def run(site: GallerySource) -> tuple[GallerySource, ListingPage | Exception]:
        try:
            async with semaphore:
                return site, await asyncio.wait_for(
                    _search_site(site, query, page, category, exclude_ai),
                    timeout=per_source_timeout,
                )
        except TimeoutError:
            return site, SourceError(f"search timed out after {per_source_timeout:g}s")
        except Exception as exc:
            return site, exc

    tasks = [asyncio.create_task(run(site)) for site in sites]
    task_sites = dict(zip(tasks, sites, strict=True))
    grouped: dict[str, list[SearchHit]] = {site.id: [] for site in sites}
    errors: list[SourceFailure] = []
    successful_sources: list[SourceId] = []
    has_next = False
    finished = 0

    async def record(site: GallerySource, outcome: ListingPage | Exception) -> None:
        nonlocal finished, has_next
        finished += 1
        if on_progress is not None:
            await on_progress(finished, len(tasks), site.id)
        if isinstance(outcome, Exception):
            if single_source:
                detail = (
                    str(outcome) if isinstance(outcome, SourceError) else describe_error(outcome)
                )
                raise SourceError(detail) from outcome
            detail = str(outcome) if isinstance(outcome, SourceError) else describe_error(outcome)
            logger.warning("search failed for %s: %s", site.id, detail)
            errors.append(source_failure(site.id, outcome, detail))
            return
        result = outcome
        successful_sources.append(result.source)
        has_next = has_next or result.has_next_page
        grouped[result.source] = [
            _hit_from_item(result.source, label_listing_item(item))
            for item in apply_ai_filter(result, exclude_ai).items
        ]

    await _wait_for_search_tasks(tasks, task_sites, total_timeout, record)
    if not successful_sources:
        summary = "; ".join(f"{error.source}: {error.message}" for error in errors)
        raise AllSourcesFailedError(f"All selected sources failed. {summary}")
    return SearchPage(
        query=query,
        page=page,
        has_next_page=has_next,
        items=interleave_hits([grouped[site.id] for site in sites]),
        successful_sources=successful_sources,
        errors=errors,
    )


def image_request(gallery: Gallery, index: int) -> ImageAsset:
    """Resolve one gallery image, falling back to a bare URL when assets are absent."""
    if gallery.image_assets:
        return gallery.image_assets[0]
    if gallery.image_urls:
        return ImageAsset(url=gallery.image_urls[0])
    raise SourceError(f"Gallery image index {index} was not found")


async def save_gallery_video(
    video_http: Http,
    gallery: Gallery,
    index: int,
    target_dir: Path,
) -> VideoDownload:
    """Download one video from a gallery to ``target_dir``.

    Progressive files are streamed straight to disk; HLS playlists (including the
    encrypted ``cossora.stream`` embeds) are concatenated and remuxed when ffmpeg
    is available.
    """
    assets = gallery.video_assets
    if not assets:
        raise SourceError(
            "gallery has no downloadable video; has_video is only a hint, and a "
            "video_assets entry is required"
        )
    if index >= len(assets):
        raise SourceError(f"video index {index} was not found (found {len(assets)})")
    asset = assets[index]
    slug = gallery.path.strip("/").rsplit("/", 1)[-1]
    kind = video_mod.stream_kind(asset.url, asset.kind)
    if kind == "mp4":
        filename = video_mod.safe_filename(slug, index, video_mod.progressive_suffix(asset.url))
        result = await video_mod.download_file(
            video_http,
            asset.url,
            target_dir / filename,
            headers=asset.headers or None,
        )
        return VideoDownload(
            file_path=result.file_path,
            file_size=result.file_size,
            mime_type=result.mime_type,
            segment_count=result.segment_count,
        )
    filename = video_mod.safe_filename(slug, index)
    playlist_url = (
        asset.url
        if kind == "hls"
        else await video_mod.resolve_embed(video_http, asset.url, asset.headers)
    )
    segments = await video_mod.resolve_segments(video_http, playlist_url, asset.headers or None)
    result = await video_mod.download_stream(
        video_http, segments, target_dir, filename, headers=asset.headers or None
    )
    return VideoDownload(
        file_path=result.file_path,
        file_size=result.file_size,
        mime_type=result.mime_type,
        segment_count=result.segment_count,
    )

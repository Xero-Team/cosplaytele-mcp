"""Background download jobs for whole galleries and videos.

Jobs run in the server process and report progress through the ``jobs`` table,
so the UI can poll ``GET /api/jobs`` without holding a connection open.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING

from cosplaytele_mcp.service import save_gallery_video
from cosplaytele_mcp.sources import SourceError
from cosplaytele_mcp.video import VideoError

if TYPE_CHECKING:
    from pathlib import Path

    from cosplaytele_mcp.http import Http
    from cosplaytele_mcp.sources import SourceRegistry
    from cosplaytele_mcp.store import Job, Store

logger = logging.getLogger(__name__)

MAX_ASSET_BYTES = 60 * 1024 * 1024
WINDOW = 20
SLUG_PATTERN = re.compile(r"[^A-Za-z0-9._-]+")
EXTENSIONS = {"image/jpeg": ".jpg", "image/avif": ".avif", "image/webp": ".webp"}


def slugify(value: str) -> str:
    slug = SLUG_PATTERN.sub("-", value.strip("/")).strip("-.")
    return slug[-80:] or "gallery"


class JobRunner:
    def __init__(
        self,
        *,
        store: Store,
        http: Http,
        video_http: Http,
        registry: SourceRegistry,
        downloads_dir: Path,
    ) -> None:
        self.store = store
        self.http = http
        self.video_http = video_http
        self.registry = registry
        self.downloads_dir = downloads_dir
        self._tasks: dict[int, asyncio.Task[None]] = {}

    async def start_gallery(self, source: str, path: str, title: str = "") -> Job:
        job = self.store.create_job(kind="gallery", source=source, path=path, title=title)
        self._spawn(job.id, self._run_gallery(job.id, source, path))
        return job

    async def start_video(self, source: str, path: str, index: int = 0, title: str = "") -> Job:
        job = self.store.create_job(kind="video", source=source, path=path, title=title)
        self._spawn(job.id, self._run_video(job.id, source, path, index))
        return job

    def cancel(self, job_id: int) -> bool:
        task = self._tasks.get(job_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    def _spawn(self, job_id: int, coro: object) -> None:
        task = asyncio.ensure_future(coro)  # type: ignore[arg-type]
        self._tasks[job_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(job_id, None))

    async def _run_gallery(self, job_id: int, source: str, path: str) -> None:
        self.store.update_job(job_id, status="running")
        try:
            site = self.registry.get(source)  # type: ignore[arg-type]
            gallery = await site.gallery(path, offset=0, limit=0)
            total = gallery.image_count or 0
            self.store.update_job(job_id, total=total)
            target = self.downloads_dir / source / slugify(gallery.path)
            await asyncio.to_thread(target.mkdir, parents=True, exist_ok=True)
            done = 0
            offset = 0
            while True:
                window = await site.gallery(path, offset=offset, limit=WINDOW)
                if not window.image_assets:
                    break
                for asset in window.image_assets:
                    content, content_type = await self.http.get_binary(
                        asset.url, headers=asset.headers or None, max_bytes=MAX_ASSET_BYTES
                    )
                    mime = content_type.split(";", 1)[0].strip().lower()
                    suffix = EXTENSIONS.get(mime, ".jpg")
                    name = f"{done + 1:03d}{suffix}"
                    await asyncio.to_thread((target / name).write_bytes, content)
                    done += 1
                    self.store.update_job(job_id, done=done)
                if not window.has_more_images:
                    break
                offset += len(window.image_assets)
            self.store.update_job(job_id, status="done", done=done, file_path=str(target))
        except asyncio.CancelledError:
            self.store.update_job(job_id, status="cancelled")
            raise
        except (SourceError, VideoError, OSError, ValueError) as exc:
            logger.warning("gallery download failed for %s: %s", path, exc)
            self.store.update_job(job_id, status="error", error=str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("unexpected gallery download failure for %s", path)
            self.store.update_job(job_id, status="error", error=str(exc))

    async def _run_video(self, job_id: int, source: str, path: str, index: int) -> None:
        self.store.update_job(job_id, status="running", total=1)
        try:
            site = self.registry.get(source)  # type: ignore[arg-type]
            gallery = await site.gallery(path, offset=0, limit=0)
            target = self.downloads_dir / "video" / source / slugify(gallery.path)
            await asyncio.to_thread(target.mkdir, parents=True, exist_ok=True)
            result = await save_gallery_video(self.video_http, gallery, index, target)
            self.store.update_job(job_id, status="done", done=1, file_path=result.file_path)
        except asyncio.CancelledError:
            self.store.update_job(job_id, status="cancelled")
            raise
        except (SourceError, VideoError, OSError, ValueError) as exc:
            logger.warning("video download failed for %s: %s", path, exc)
            self.store.update_job(job_id, status="error", error=str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("unexpected video download failure for %s", path)
            self.store.update_job(job_id, status="error", error=str(exc))

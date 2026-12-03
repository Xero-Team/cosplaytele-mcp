"""Configuration for the optional web UI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

DEFAULT_CACHE_BYTES = 2 * 1024 * 1024 * 1024


@dataclass
class WebConfig:
    """Everything the web layer needs to run.

    ``api_key`` is required: the UI exposes adult content and an image proxy,
    so there is no unauthenticated mode even on loopback. ``frontend_url`` is
    where the separate Nuxt process listens; ``/`` redirects there so the
    Python port is not mistaken for the UI.
    """

    api_key: str
    data_dir: Path
    frontend_url: str | None = None
    secure_cookie: bool = False
    cache_bytes: int = DEFAULT_CACHE_BYTES
    web_path: str = field(default="/")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "cosplaytele.sqlite3"

    @property
    def image_dir(self) -> Path:
        return self.data_dir / "images"

    @property
    def downloads_dir(self) -> Path:
        return self.data_dir / "downloads"

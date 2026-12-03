"""On-disk cache for proxied gallery images, with optional downscaling.

Source CDNs reject plain requests (Referer / Accept checks) and some serve
multi-megabyte originals, so the browser cannot load them directly. The proxy
fetches through ``Http`` (which enforces the source allowlist) and keeps the
bytes here so a second view costs no upstream request.

When the caller asks for a width or a format, the bytes are transcoded with
Pillow before they are cached. AVIF and animated GIF sources are passed through
unchanged: this build of Pillow cannot decode them, and re-encoding would lose
the animation. Callers that only need the original get it byte-for-byte.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import mimetypes
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PIL import Image, ImageOps, UnidentifiedImageError

if TYPE_CHECKING:
    from pathlib import Path

    from cosplaytele_mcp.http import Http

logger = logging.getLogger(__name__)

DEFAULT_CACHE_BYTES = 2 * 1024 * 1024 * 1024
MAX_IMAGE_BYTES = 40 * 1024 * 1024
MAX_PIXELS = 80_000_000
QUALITY_DEFAULT = 82
WIDTH_MIN = 32
WIDTH_MAX = 4096
SUPPORTED_TYPES = frozenset({"image/avif", "image/gif", "image/jpeg", "image/png", "image/webp"})
OUTPUT_FORMATS = {"webp": "image/webp", "jpeg": "image/jpeg", "png": "image/png"}
ENCODABLE = frozenset(OUTPUT_FORMATS.values())
DECODABLE = frozenset({"image/jpeg", "image/png", "image/webp", "image/bmp"})

# Pillow raises DecompressionBombError above twice this value and warns between
# one and two times; the explicit dimension check below closes the warning gap.
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


@dataclass(frozen=True)
class Variant:
    """A requested rendition of one cached image."""

    width: int | None = None
    quality: int | None = None
    fmt: str | None = None

    def key_suffix(self) -> str:
        if self.width is None and self.fmt is None:
            return ""
        return f"#w={self.width or 0}&q={self.quality or 0}&f={self.fmt or ''}"


def normalize_type(content_type: str) -> str:
    mime = content_type.split(";", 1)[0].strip().lower()
    return mime if mime in SUPPORTED_TYPES else "image/jpeg"


def extension_for(mime: str) -> str:
    known = {"image/jpeg": ".jpg", "image/avif": ".avif", "image/webp": ".webp"}
    return known.get(mime) or mimetypes.guess_extension(mime) or ".bin"


def _encode(frame: Image.Image, target: str, quality: int) -> bytes:
    buffer = io.BytesIO()
    if target == "image/webp":
        if frame.mode not in {"RGB", "RGBA"}:
            frame = frame.convert("RGBA" if "A" in frame.getbands() else "RGB")
        frame.save(buffer, "WEBP", quality=quality, method=4)
    elif target == "image/jpeg":
        if frame.mode != "RGB":
            canvas = Image.new("RGB", frame.size, (255, 255, 255))
            if "A" in frame.getbands():
                rgba = frame.convert("RGBA")
                canvas.paste(rgba, mask=rgba.getchannel("A"))
            else:
                canvas.paste(frame.convert("RGB"))
            frame = canvas
        frame.save(buffer, "JPEG", quality=quality, optimize=True, progressive=True)
    else:
        if frame.mode not in {"RGB", "RGBA", "P", "L", "LA"}:
            frame = frame.convert("RGBA")
        frame.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def transcode(content: bytes, mime: str, variant: Variant) -> tuple[bytes, str] | None:
    """Return resized/re-encoded bytes, or ``None`` to serve the original."""
    if variant.width is None and variant.fmt is None:
        return None
    target = OUTPUT_FORMATS.get(variant.fmt or "", mime)
    if target not in ENCODABLE or mime not in DECODABLE:
        return None
    quality = min(100, max(1, variant.quality or QUALITY_DEFAULT))
    try:
        with Image.open(io.BytesIO(content)) as opened:
            frame = _prepare(opened, variant, target, mime)
            if frame is None:
                return None
            return _encode(frame, target, quality), target
    except UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError:
        return None


def _prepare(opened: Image.Image, variant: Variant, target: str, mime: str) -> Image.Image | None:
    """Return a frame to encode, or ``None`` when the original is already best."""
    if getattr(opened, "is_animated", False):
        return None
    if opened.width * opened.height > MAX_PIXELS:
        return None
    frame = ImageOps.exif_transpose(opened)
    width = variant.width
    if width is not None and width >= frame.width and target == mime:
        return None
    if width is None and target == mime:
        return None
    if width is not None and width < frame.width:
        height = max(1, round(frame.height * width / frame.width))
        return frame.resize((width, height), Image.Resampling.LANCZOS)
    return frame


class ImageCache:
    def __init__(self, root: Path, *, max_bytes: int = DEFAULT_CACHE_BYTES) -> None:
        self.root = root
        self.max_bytes = max_bytes
        self._locks: dict[str, asyncio.Lock] = {}
        self._size_lock = threading.Lock()
        self._bytes = self._scan_size()

    def _scan_size(self) -> int:
        total = 0
        for path in self.root.rglob("*.bin"):
            try:
                total += path.stat().st_size
            except OSError:  # pragma: no cover - concurrent eviction
                continue
        return total

    def _key(self, url: str, headers: dict[str, str], variant: Variant) -> str:
        extra = sorted((name.lower(), value) for name, value in headers.items())
        material = url
        if extra:
            material = f"{url}#{json.dumps(extra)}"
        return hashlib.sha256((material + variant.key_suffix()).encode("utf-8")).hexdigest()

    def _paths(self, key: str) -> tuple[Path, Path]:
        bucket = self.root / key[:2]
        return bucket / f"{key}.meta", bucket / f"{key}.bin"

    def cached(
        self, url: str, headers: dict[str, str], variant: Variant | None = None
    ) -> tuple[Path, str] | None:
        meta_path, body = self._paths(self._key(url, headers, variant or Variant()))
        try:
            meta = json.loads(meta_path.read_text("utf-8"))
        except OSError, ValueError:
            return None
        if not body.exists():
            return None
        return body, str(meta.get("content_type") or "image/jpeg")

    async def fetch(
        self,
        http: Http,
        url: str,
        headers: dict[str, str],
        variant: Variant | None = None,
    ) -> tuple[Path, str, bool]:
        """Return (path, content_type, cache_hit), downloading on a miss."""
        wanted = variant or Variant()
        if (hit := self.cached(url, headers, wanted)) is not None:
            return hit[0], hit[1], True
        key = self._key(url, headers, wanted)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            if (hit := self.cached(url, headers, wanted)) is not None:
                return hit[0], hit[1], True
            content, content_type = await http.get_binary(
                url, headers=headers or None, max_bytes=MAX_IMAGE_BYTES
            )
            mime = normalize_type(content_type)
            converted = await asyncio.to_thread(transcode, content, mime, wanted)
            body_content, body_mime = converted if converted is not None else (content, mime)
            meta_path, body = self._paths(key)
            await asyncio.to_thread(self._store, meta_path, body, body_content, body_mime)
        return body, body_mime, False

    def _store(self, meta_path: Path, body: Path, content: bytes, mime: str) -> None:
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        body.write_bytes(content)
        meta_path.write_text(json.dumps({"content_type": mime}), "utf-8")
        with self._size_lock:
            self._bytes += len(content)
            over_budget = self._bytes > self.max_bytes
        if over_budget:
            self._evict()

    def _evict(self) -> None:
        files: list[tuple[float, int, Path]] = []
        for path in self.root.rglob("*.bin"):
            try:
                stat = path.stat()
            except OSError:  # pragma: no cover - concurrent eviction
                continue
            files.append((stat.st_mtime, stat.st_size, path))
        with self._size_lock:
            total = sum(size for _, size, _ in files)
            for _, size, path in sorted(files):
                if total <= self.max_bytes:
                    break
                try:
                    path.unlink()
                    path.with_suffix(".meta").unlink(missing_ok=True)
                except OSError:  # pragma: no cover - concurrent eviction
                    continue
                total -= size
            self._bytes = total

    def size(self) -> int:
        return self._bytes

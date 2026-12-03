"""SQLite-backed favorites, view history, and download job records.

The store is synchronous and thread-safe; async callers wrap it in
``asyncio.to_thread``. It never touches the network, so it is safe to unit test.

The schema lives in ``schema.sql`` next to this module. On open, the live
database is compared against that file: if the ``user_version`` or the
``sqlite_master`` layout differs, the database file is discarded and rebuilt.
The web UI only stores favourites, history, and job bookkeeping, so rebuilding
is cheaper and more predictable than migrating a half-known layout.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Iterator

logger = logging.getLogger(__name__)

SCHEMA_FILE: Final = "schema.sql"
JOB_FIELDS = {"status", "total", "done", "file_path", "error"}
SCHEMA_OBJECTS = (
    "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
)
Layout = tuple[int, tuple[tuple[str, str, str], ...]]


def schema_path() -> Path:
    return Path(__file__).with_name(SCHEMA_FILE)


def schema_script() -> str:
    return schema_path().read_text(encoding="utf-8")


def _layout(conn: sqlite3.Connection) -> Layout:
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    rows = conn.execute(SCHEMA_OBJECTS).fetchall()
    return version, tuple((str(row[0]), str(row[1]), str(row[2])) for row in rows)


@lru_cache(maxsize=1)
def expected_layout() -> Layout:
    """Describe what ``schema.sql`` produces, without touching the real database."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(schema_script())
        return _layout(conn)
    finally:
        conn.close()


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    source: str
    path: str
    title: str
    status: str
    total: int
    done: int
    file_path: str | None
    error: str | None
    created_at: str
    updated_at: str


def _job(row: sqlite3.Row) -> Job:
    return Job(**{name: row[name] for name in Job.__dataclass_fields__})


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = self._connect()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        expected = expected_layout()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            actual = _layout(conn)
        except sqlite3.DatabaseError as exc:
            logger.warning("discarding unreadable database %s: %s", self.path, exc)
            conn.close()
            return self._rebuild()
        if actual == expected:
            return conn
        logger.warning(
            "discarding database %s: schema does not match %s (found version %s, expected %s)",
            self.path,
            schema_path().name,
            actual[0],
            expected[0],
        )
        conn.close()
        return self._rebuild()

    def _rebuild(self) -> sqlite3.Connection:
        for suffix in ("", "-wal", "-shm"):
            path = self.path.with_name(f"{self.path.name}{suffix}")
            path.unlink(missing_ok=True)
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(schema_script())
        conn.commit()
        return conn

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def _cursor(self) -> Iterator[sqlite3.Cursor]:
        with self._lock:
            cursor = self._conn.cursor()
            try:
                yield cursor
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    # favorites ---------------------------------------------------------

    def list_favorites(self) -> list[dict[str, Any]]:
        with self._cursor() as cursor:
            rows = cursor.execute("SELECT * FROM favorites ORDER BY created_at DESC").fetchall()
        return [dict(row) for row in rows]

    def add_favorite(self, item: dict[str, Any]) -> None:
        with self._cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO favorites
                    (source, path, title, url, thumbnail_url, image_count, has_video, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (source, path) DO UPDATE SET
                    title = excluded.title,
                    url = excluded.url,
                    thumbnail_url = excluded.thumbnail_url,
                    image_count = excluded.image_count,
                    has_video = excluded.has_video
                """,
                (
                    item["source"],
                    item["path"],
                    item.get("title", ""),
                    item.get("url", ""),
                    item.get("thumbnail_url"),
                    item.get("image_count"),
                    int(bool(item.get("has_video"))),
                    now_iso(),
                ),
            )

    def remove_favorite(self, source: str, path: str) -> bool:
        with self._cursor() as cursor:
            cursor.execute("DELETE FROM favorites WHERE source = ? AND path = ?", (source, path))
            return cursor.rowcount > 0

    # history -----------------------------------------------------------

    def list_history(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._cursor() as cursor:
            rows = cursor.execute(
                "SELECT * FROM history ORDER BY viewed_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def record_view(self, item: dict[str, Any]) -> None:
        with self._cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO history
                    (source, path, title, url, thumbnail_url, image_count, image_index,
                     views, viewed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT (source, path) DO UPDATE SET
                    title = excluded.title,
                    url = excluded.url,
                    thumbnail_url = excluded.thumbnail_url,
                    image_count = excluded.image_count,
                    image_index = excluded.image_index,
                    views = history.views + 1,
                    viewed_at = excluded.viewed_at
                """,
                (
                    item["source"],
                    item["path"],
                    item.get("title", ""),
                    item.get("url", ""),
                    item.get("thumbnail_url"),
                    item.get("image_count"),
                    max(0, int(item.get("image_index") or 0)),
                    now_iso(),
                ),
            )

    def clear_history(self) -> None:
        with self._cursor() as cursor:
            cursor.execute("DELETE FROM history")

    # jobs --------------------------------------------------------------

    def create_job(self, *, kind: str, source: str, path: str, title: str = "") -> Job:
        stamp = now_iso()
        with self._cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO jobs (kind, source, path, title, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'queued', ?, ?)
                """,
                (kind, source, path, title, stamp, stamp),
            )
            job_id = int(cursor.lastrowid or 0)
        job = self.get_job(job_id)
        if job is None:  # pragma: no cover - only if the row vanished
            raise RuntimeError(f"job {job_id} disappeared after insert")
        return job

    def update_job(self, job_id: int, **fields: Any) -> Job | None:
        unknown = set(fields) - JOB_FIELDS
        if unknown:
            raise ValueError(f"unknown job field(s): {sorted(unknown)}")
        if not fields:
            return self.get_job(job_id)
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = [fields[name] for name in fields]
        with self._cursor() as cursor:
            cursor.execute(
                f"UPDATE jobs SET {assignments}, updated_at = ? WHERE id = ?",  # noqa: S608
                (*values, now_iso(), job_id),
            )
        return self.get_job(job_id)

    def get_job(self, job_id: int) -> Job | None:
        with self._cursor() as cursor:
            row = cursor.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _job(row) if row is not None else None

    def list_jobs(self, limit: int = 50) -> list[Job]:
        with self._cursor() as cursor:
            rows = cursor.execute(
                "SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_job(row) for row in rows]

    def delete_job(self, job_id: int) -> bool:
        with self._cursor() as cursor:
            cursor.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            return cursor.rowcount > 0

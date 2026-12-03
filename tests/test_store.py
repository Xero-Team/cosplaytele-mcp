from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

from cosplaytele_mcp.store import Store, expected_layout

if TYPE_CHECKING:
    from pathlib import Path

ITEM = {"source": "cosplaytele", "path": "/miku/", "title": "Miku", "url": "https://x/miku/"}


def columns(db: Path, table: str) -> set[str]:
    with sqlite3.connect(db) as conn:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def test_fresh_database_matches_the_schema_file(tmp_path: Path) -> None:
    db = tmp_path / "db.sqlite3"
    Store(db).close()
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == expected_layout()[0]
    assert {"source", "path", "created_at"} <= columns(db, "favorites")


def test_data_survives_reopen(tmp_path: Path) -> None:
    db = tmp_path / "db.sqlite3"
    store = Store(db)
    store.add_favorite(ITEM)
    store.close()
    reopened = Store(db)
    try:
        assert reopened.list_favorites()[0]["title"] == "Miku"
    finally:
        reopened.close()


def test_structural_drift_rebuilds_the_database(tmp_path: Path) -> None:
    db = tmp_path / "db.sqlite3"
    store = Store(db)
    store.add_favorite(ITEM)
    store.close()
    with sqlite3.connect(db) as conn:
        conn.execute("ALTER TABLE favorites ADD COLUMN surprise TEXT")
    store = Store(db)
    try:
        assert store.list_favorites() == []
        assert "surprise" not in columns(db, "favorites")
    finally:
        store.close()


def test_version_bump_rebuilds_the_database(tmp_path: Path) -> None:
    db = tmp_path / "db.sqlite3"
    store = Store(db)
    store.add_favorite(ITEM)
    store.close()
    with sqlite3.connect(db) as conn:
        conn.execute("PRAGMA user_version = 999")
    store = Store(db)
    try:
        assert store.list_favorites() == []
    finally:
        store.close()


def test_unreadable_database_is_rebuilt(tmp_path: Path) -> None:
    db = tmp_path / "db.sqlite3"
    db.write_bytes(b"this is not sqlite")
    store = Store(db)
    try:
        store.add_favorite(ITEM)
        assert store.list_favorites()[0]["path"] == "/miku/"
    finally:
        store.close()

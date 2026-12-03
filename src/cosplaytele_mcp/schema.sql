-- Persistent schema for the optional web UI.
--
-- The store compares this file against the live database at startup: the
-- `PRAGMA user_version` value and the full `sqlite_master` layout must match,
-- otherwise the database is discarded and rebuilt from scratch. Bump
-- `user_version` in the same change that edits a table so existing installs
-- rebuild on purpose instead of failing a structural check.

PRAGMA user_version = 1;

CREATE TABLE IF NOT EXISTS favorites (
    source TEXT NOT NULL,
    path TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    thumbnail_url TEXT,
    image_count INTEGER,
    has_video INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    PRIMARY KEY (source, path)
);

CREATE TABLE IF NOT EXISTS history (
    source TEXT NOT NULL,
    path TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    thumbnail_url TEXT,
    image_count INTEGER,
    image_index INTEGER NOT NULL DEFAULT 0,
    views INTEGER NOT NULL DEFAULT 1,
    viewed_at TEXT NOT NULL,
    PRIMARY KEY (source, path)
);

CREATE INDEX IF NOT EXISTS history_viewed ON history (viewed_at DESC);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    source TEXT NOT NULL,
    path TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    file_path TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS jobs_created ON jobs (created_at DESC);

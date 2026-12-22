"""SQLite access: schema, connections and tiny meta helpers.

Everything persistent (users, password hashes, the asset index) lives in a
single SQLite file inside the data directory.
"""

import os
import secrets
import sqlite3
from pathlib import Path

from .config import DATA_DIR

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS assets (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    path       TEXT UNIQUE NOT NULL,   -- absolute path inside the library
    rel_path   TEXT NOT NULL,          -- path relative to the library root
    media_type TEXT NOT NULL,          -- 'photo' | 'video'
    mime       TEXT,
    taken_at   TEXT NOT NULL,          -- 'YYYY-MM-DD HH:MM:SS' (local)
    year       INTEGER NOT NULL,
    month      INTEGER NOT NULL,
    width      INTEGER,
    height     INTEGER,
    duration   REAL,                   -- seconds (videos only)
    camera     TEXT,                   -- camera make/model (EXIF, photos)
    file_size  INTEGER NOT NULL,
    mtime      REAL NOT NULL,
    meta_json  TEXT,                   -- cached metadata (EXIF / streams)
    scanned_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_assets_year_month ON assets(year, month);
CREATE INDEX IF NOT EXISTS idx_assets_taken      ON assets(taken_at);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATA_DIR / "phothost.db", timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after v1.0.0 to existing databases."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(assets)")}
    if "meta_json" not in cols:
        conn.execute("ALTER TABLE assets ADD COLUMN meta_json TEXT")
    if "camera" not in cols:
        conn.execute("ALTER TABLE assets ADD COLUMN camera TEXT")
        # Force one full re-scan so existing photos get their camera recorded.
        conn.execute("UPDATE assets SET mtime = -1")


def get_secret_key() -> str:
    """Session secret, generated once and persisted in the data dir."""
    path = DATA_DIR / "secret.key"
    if path.exists():
        key = path.read_text().strip()
        if key:
            return key
    key = secrets.token_hex(32)
    path.write_text(key)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return key


def meta_get(conn: sqlite3.Connection, key: str, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def meta_set(conn: sqlite3.Connection, key: str, value) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )
    conn.commit()
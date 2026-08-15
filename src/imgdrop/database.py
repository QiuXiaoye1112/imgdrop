from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from . import config


SCHEMA = """
CREATE TABLE IF NOT EXISTS images (
    id TEXT PRIMARY KEY,
    storage_path TEXT NOT NULL UNIQUE,
    original_name TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    extension TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    delete_at TEXT,
    folder_id TEXT REFERENCES folders(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_images_created_at ON images(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_images_delete_at ON images(delete_at);
CREATE TABLE IF NOT EXISTS folders (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    convert_webp INTEGER NOT NULL DEFAULT 1,
    webp_quality INTEGER NOT NULL DEFAULT 85,
    strip_metadata INTEGER NOT NULL DEFAULT 1,
    watermark_enabled INTEGER NOT NULL DEFAULT 0,
    watermark_site_enabled INTEGER NOT NULL DEFAULT 0,
    watermark_username_enabled INTEGER NOT NULL DEFAULT 0,
    watermark_text TEXT NOT NULL DEFAULT '',
    auto_copy TEXT NOT NULL DEFAULT 'off',
    auto_delete_enabled INTEGER NOT NULL DEFAULT 0,
    auto_delete_days INTEGER NOT NULL DEFAULT 30,
    updated_at TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {
    "convert_webp": True,
    "webp_quality": 85,
    "strip_metadata": True,
    "watermark_enabled": False,
    "watermark_site_enabled": False,
    "watermark_username_enabled": False,
    "watermark_text": "",
    "auto_copy": "off",
    "auto_delete_enabled": False,
    "auto_delete_days": 30,
}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path: Path | None = None) -> sqlite3.Connection:
    db_path = path or config.DB_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = NORMAL")
    return connection


def init_db(path: Path | None = None) -> None:
    with connect(path) as connection:
        connection.executescript(SCHEMA)
        columns = {row[1] for row in connection.execute("PRAGMA table_info(images)")}
        if "folder_id" not in columns:
            connection.execute(
                "ALTER TABLE images ADD COLUMN folder_id TEXT REFERENCES folders(id) ON DELETE SET NULL"
            )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_images_folder_created ON images(folder_id, created_at DESC)"
        )
        connection.execute(
            """INSERT OR IGNORE INTO settings
               (id, convert_webp, webp_quality, strip_metadata,
                watermark_enabled, watermark_site_enabled,
                watermark_username_enabled, watermark_text, auto_copy,
                auto_delete_enabled, auto_delete_days, updated_at)
               VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                int(DEFAULT_SETTINGS["convert_webp"]),
                DEFAULT_SETTINGS["webp_quality"],
                int(DEFAULT_SETTINGS["strip_metadata"]),
                int(DEFAULT_SETTINGS["watermark_enabled"]),
                int(DEFAULT_SETTINGS["watermark_site_enabled"]),
                int(DEFAULT_SETTINGS["watermark_username_enabled"]),
                DEFAULT_SETTINGS["watermark_text"],
                DEFAULT_SETTINGS["auto_copy"],
                int(DEFAULT_SETTINGS["auto_delete_enabled"]),
                DEFAULT_SETTINGS["auto_delete_days"],
                utc_now(),
            ),
        )


@contextmanager
def transaction(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    connection = connect(path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def row_to_settings(row: sqlite3.Row) -> dict:
    return {
        "convert_webp": bool(row["convert_webp"]),
        "webp_quality": int(row["webp_quality"]),
        "strip_metadata": bool(row["strip_metadata"]),
        "watermark_enabled": bool(row["watermark_enabled"]),
        "watermark_site_enabled": bool(row["watermark_site_enabled"]),
        "watermark_username_enabled": bool(row["watermark_username_enabled"]),
        "watermark_text": row["watermark_text"],
        "auto_copy": row["auto_copy"],
        "auto_delete_enabled": bool(row["auto_delete_enabled"]),
        "auto_delete_days": int(row["auto_delete_days"]),
        "updated_at": row["updated_at"],
    }


def get_settings(connection: sqlite3.Connection | None = None) -> dict:
    owned = connection is None
    connection = connection or connect()
    try:
        row = connection.execute("SELECT * FROM settings WHERE id = 1").fetchone()
        if row is None:
            init_db()
            row = connection.execute("SELECT * FROM settings WHERE id = 1").fetchone()
        return row_to_settings(row)
    finally:
        if owned:
            connection.close()


def image_row(row: sqlite3.Row, public_base_url: str) -> dict:
    url = f"{public_base_url.rstrip('/')}/{row['storage_path']}"
    return {
        "id": row["id"],
        "path": row["storage_path"],
        "name": Path(row["storage_path"]).name,
        "original_name": row["original_name"],
        "mime_type": row["mime_type"],
        "extension": row["extension"],
        "size_bytes": int(row["size_bytes"]),
        "size": int(row["size_bytes"]),
        "width": int(row["width"]),
        "height": int(row["height"]),
        "sha256": row["sha256"],
        "created_at": row["created_at"],
        "delete_at": row["delete_at"],
        "folder_id": row["folder_id"],
        "url": url,
        "markdown": f"![图片]({url})",
        "html": f'<img src="{url}" alt="图片">',
    }


def folder_row(row: sqlite3.Row, image_count: int = 0) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "image_count": int(image_count),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }

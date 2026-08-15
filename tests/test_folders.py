from __future__ import annotations

import sqlite3
import uuid
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

from imgdrop import config
from imgdrop.app import app
from imgdrop.database import connect, init_db
from imgdrop.services.migration import reconcile


def png_bytes(color=(50, 120, 220)) -> bytes:
    stream = BytesIO()
    Image.new("RGB", (16, 12), color).save(stream, format="PNG")
    return stream.getvalue()


def login(client: TestClient) -> str:
    response = client.post("/api/login", json={"username": "tester", "password": "correct-password-123"})
    assert response.status_code == 200
    return response.json()["csrf"]


def test_old_database_migration_preserves_images_and_is_idempotent(tmp_path):
    path = tmp_path / "old.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """CREATE TABLE images (
            id TEXT PRIMARY KEY, storage_path TEXT NOT NULL UNIQUE,
            original_name TEXT NOT NULL, mime_type TEXT NOT NULL,
            extension TEXT NOT NULL, size_bytes INTEGER NOT NULL,
            width INTEGER NOT NULL DEFAULT 0, height INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT NOT NULL, created_at TEXT NOT NULL, delete_at TEXT
        );"""
    )
    connection.execute(
        "INSERT INTO images VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("old-id", "2026/08/existing.webp", "existing.webp", "image/webp", ".webp", 4, 10, 8, "hash", "2026-08-01T00:00:00+00:00", None),
    )
    connection.commit()
    connection.close()

    init_db(path)
    init_db(path)
    with connect(path) as migrated:
        columns = {row[1] for row in migrated.execute("PRAGMA table_info(images)")}
        row = migrated.execute("SELECT storage_path, folder_id FROM images WHERE id = 'old-id'").fetchone()
    assert "folder_id" in columns
    assert row["storage_path"] == "2026/08/existing.webp"
    assert row["folder_id"] is None


def test_folder_lifecycle_does_not_change_image_path_or_file():
    folder_name = "分类-" + uuid.uuid4().hex[:8]
    renamed_name = folder_name + "-新"
    with TestClient(app, base_url="https://images.example.test") as client:
        csrf = login(client)
        create = client.post("/api/folders", headers={"X-CSRF-Token": csrf}, json={"name": folder_name})
        assert create.status_code == 200, create.text
        folder = create.json()["folder"]
        image = client.post(
            "/api/upload",
            headers={"X-CSRF-Token": csrf},
            files={"files": ("folder.png", png_bytes(), "image/png")},
            data={"folder_id": folder["id"]},
        ).json()["files"][0]
        path = config.IMG_ROOT / image["path"]
        original_path = image["path"]
        assert path.is_file()
        assert image["folder_id"] == folder["id"]

        duplicate = client.post("/api/folders", headers={"X-CSRF-Token": csrf}, json={"name": folder_name.upper()})
        assert duplicate.status_code == 400
        renamed = client.patch(f"/api/folders/{folder['id']}", headers={"X-CSRF-Token": csrf}, json={"name": renamed_name})
        assert renamed.status_code == 200
        moved = client.post("/api/images/move", headers={"X-CSRF-Token": csrf}, json={"ids": [image["id"]], "folder_id": None})
        assert moved.status_code == 200
        detail = client.get(f"/api/images/{image['id']}")
        assert detail.status_code == 200
        assert detail.json()["path"] == original_path
        assert detail.json()["folder_id"] is None
        assert path.is_file()

        delete = client.delete(f"/api/folders/{folder['id']}", headers={"X-CSRF-Token": csrf})
        assert delete.status_code == 200
        assert path.is_file()


def test_folder_mutations_require_csrf():
    with TestClient(app, base_url="https://images.example.test") as client:
        login(client)
        assert client.post("/api/folders", json={"name": "no-csrf"}).status_code == 403
        assert client.post("/api/images/move", json={"ids": ["missing"], "folder_id": None}).status_code == 403


def test_migration_keeps_same_uuid_filename_in_different_paths():
    stem = uuid.uuid4().hex
    first = config.IMG_ROOT / "2098" / "01" / (stem + ".webp")
    second = config.IMG_ROOT / "2098" / "02" / (stem + ".webp")
    first.parent.mkdir(parents=True, exist_ok=True)
    second.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (4, 4), "red").save(first, format="WEBP")
    Image.new("RGB", (4, 4), "blue").save(second, format="WEBP")
    reconcile()
    with connect() as connection:
        rows = connection.execute(
            "SELECT id, storage_path FROM images WHERE storage_path IN (?, ?)",
            (f"2098/01/{stem}.webp", f"2098/02/{stem}.webp"),
        ).fetchall()
    assert len(rows) == 2
    assert rows[0]["id"] != rows[1]["id"]

from __future__ import annotations

from io import BytesIO
from datetime import datetime, timedelta, timezone
import errno
from pathlib import Path
import re
import tempfile

from PIL import Image
from fastapi.testclient import TestClient

from imgdrop.app import app
from imgdrop.services.migration import reconcile
from imgdrop.services.cleanup import cleanup
from imgdrop import config, storage
from imgdrop.database import connect, transaction
from imgdrop.processor import process
from imgdrop.storage import clean_relative_path
from imgdrop.auth import new_session, session_username, verify_password


def png_bytes(color=(50, 120, 220)) -> bytes:
    stream = BytesIO()
    Image.new("RGB", (32, 24), color).save(stream, format="PNG")
    return stream.getvalue()


def login(client: TestClient):
    response = client.post("/api/login", json={"username": "tester", "password": "correct-password-123"}, headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "images.example.test"})
    assert response.status_code == 200
    assert "Secure" in response.headers["set-cookie"]
    return response.json()["csrf"]


def test_login_me_and_proxy_url():
    with TestClient(app, base_url="https://images.example.test") as client:
        csrf = login(client)
        me = client.get("/api/me")
        assert me.status_code == 200
        assert me.json()["username"] == "tester"
        assert me.json()["usage"]["capacity"] == 3 * 1024**3
        settings = client.get("/api/settings")
        assert settings.status_code == 200
        assert settings.json()["convert_webp"] is True


def test_http_ip_mode_does_not_mark_cookie_secure():
    with TestClient(app, base_url="http://127.0.0.1:18080") as client:
        response = client.post("/api/login", json={"username": "tester", "password": "correct-password-123"})
        assert response.status_code == 200
        assert "Secure" not in response.headers["set-cookie"]


def test_server_processing_and_paginated_history():
    with TestClient(app, base_url="https://images.example.test") as client:
        csrf = login(client)
        changed = client.patch("/api/settings", headers={"X-CSRF-Token": csrf}, json={"convert_webp": False, "strip_metadata": True})
        assert changed.status_code == 200
        upload = client.post("/api/upload", headers={"X-CSRF-Token": csrf, "X-Forwarded-Proto": "https", "X-Forwarded-Host": "images.example.test"}, files={"files": ("original.png", png_bytes(), "image/png")})
        assert upload.status_code == 200, upload.text
        item = upload.json()["files"][0]
        assert item["extension"] == ".png"
        assert item["url"].startswith("https://images.example.test/")
        public = client.get(item["path"])
        assert public.status_code == 200
        assert public.headers["cache-control"].startswith("public, max-age=31536000")
        assert Path(config.IMG_ROOT / item["path"]).stat().st_mode & 0o004
        page = client.get("/api/images?page=1&page_size=1")
        assert page.status_code == 200
        assert page.json()["page_size"] == 1
        assert page.json()["total"] >= 1
        assert page.json()["files"][0]["width"] == 32
        assert page.json()["files"][0]["folder_id"] is None


def test_upload_survives_cross_filesystem_move(monkeypatch):
    with TestClient(app, base_url="https://images.example.test") as client:
        csrf = login(client)
        client.patch("/api/settings", headers={"X-CSRF-Token": csrf}, json={"convert_webp": False})
        real_replace = storage.os.replace
        calls = 0

        def replace_with_cross_device_error(old, new):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            return real_replace(old, new)

        monkeypatch.setattr(storage.os, "replace", replace_with_cross_device_error)
        response = client.post(
            "/api/upload",
            headers={"X-CSRF-Token": csrf},
            files={"files": ("cross-device.png", png_bytes(), "image/png")},
        )

        assert response.status_code == 200, response.text
        assert response.json()["files"][0]["extension"] == ".png"


def test_upload_detects_real_format_when_suffix_is_wrong():
    with TestClient(app, base_url="https://images.example.test") as client:
        csrf = login(client)
        client.patch("/api/settings", headers={"X-CSRF-Token": csrf}, json={"convert_webp": False})
        response = client.post(
            "/api/upload",
            headers={"X-CSRF-Token": csrf},
            files={"files": ("wallpaper.jpg", png_bytes(), "image/jpeg")},
        )

        assert response.status_code == 200, response.text
        assert response.json()["files"][0]["extension"] == ".png"


def test_upload_validation_csrf_and_batch_delete():
    with TestClient(app, base_url="https://images.example.test") as client:
        csrf = login(client)
        invalid = client.post("/api/upload", headers={"X-CSRF-Token": csrf}, files={"files": ("bad.png", b"not-an-image", "image/png")})
        assert invalid.status_code == 400
        no_csrf = client.delete("/api/images/does-not-exist")
        assert no_csrf.status_code == 403
        first = client.post("/api/upload", headers={"X-CSRF-Token": csrf}, files={"files": ("one.png", png_bytes(), "image/png")}).json()["files"][0]
        second = client.post("/api/upload", headers={"X-CSRF-Token": csrf}, files={"files": ("two.png", png_bytes((220, 40, 40)), "image/png")}).json()["files"][0]
        deleted = client.post("/api/images/batch-delete", headers={"X-CSRF-Token": csrf}, json={"ids": [first["id"], second["id"]]})
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] == 2


def test_reconcile_is_idempotent():
    path = config.IMG_ROOT / "2026" / "08" / "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.webp"
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (5, 5), "green").save(path, format="WEBP")
    first = reconcile()
    second = reconcile()
    assert first["inserted"] >= 1
    assert second["inserted"] == 0


def test_static_page_is_served_without_auth():
    with TestClient(app) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert "ImgDrop" in response.text
        assert response.headers["cache-control"].startswith("no-store")
        index = client.get("/index.html")
        assert index.status_code == 200
        assert index.headers["cache-control"].startswith("no-store")


def test_wrong_login_is_rejected():
    with TestClient(app) as client:
        response = client.post("/api/login", json={"username": "tester", "password": "wrong"})
        assert response.status_code == 401
        assert response.json()["error"] == "用户名或密码错误"


def test_settings_validation():
    with TestClient(app, base_url="https://images.example.test") as client:
        csrf = login(client)
        response = client.patch("/api/settings", headers={"X-CSRF-Token": csrf}, json={"webp_quality": 101})
        assert response.status_code == 400


def test_detail_and_single_delete():
    with TestClient(app, base_url="https://images.example.test") as client:
        csrf = login(client)
        item = client.post("/api/upload", headers={"X-CSRF-Token": csrf}, files={"files": ("detail.png", png_bytes(), "image/png")}).json()["files"][0]
        detail = client.get(f"/api/images/{item['id']}")
        assert detail.status_code == 200
        deleted = client.delete(f"/api/images/{item['id']}", headers={"X-CSRF-Token": csrf})
        assert deleted.status_code == 200
        assert client.get(f"/api/images/{item['id']}").status_code == 404


def test_batch_delete_limit():
    with TestClient(app, base_url="https://images.example.test") as client:
        csrf = login(client)
        response = client.post("/api/images/batch-delete", headers={"X-CSRF-Token": csrf}, json={"ids": [str(index) for index in range(101)]})
        assert response.status_code == 400


def test_logout_requires_csrf():
    with TestClient(app, base_url="https://images.example.test") as client:
        csrf = login(client)
        assert client.post("/api/logout").status_code == 403
        assert client.post("/api/logout", headers={"X-CSRF-Token": csrf}).status_code == 200


def test_upload_file_count_limit():
    with TestClient(app, base_url="https://images.example.test") as client:
        csrf = login(client)
        files = [("files", (f"{index}.png", b"x", "image/png")) for index in range(21)]
        response = client.post("/api/upload", headers={"X-CSRF-Token": csrf}, files=files)
        assert response.status_code == 400


def test_unauthenticated_oversized_upload_is_rejected_before_staging():
    temporary_root = config.IMG_ROOT / ".tmp"
    for path in temporary_root.glob("*"):
        path.unlink(missing_ok=True)
    with TestClient(app, base_url="https://images.example.test") as client:
        response = client.post(
            "/api/upload",
            headers={
                "Content-Type": "multipart/form-data; boundary=imgdrop",
                "Content-Length": str(config.MAX_REQUEST_BYTES + 1),
            },
            content=b"",
        )
    assert response.status_code == 401
    assert not list(temporary_root.glob("*"))


def test_path_traversal_is_rejected():
    assert clean_relative_path("2026/08/file.webp") == "2026/08/file.webp"
    for value in ("../secret", "/etc/passwd", "2026\\08\\file.webp"):
        try:
            clean_relative_path(value)
        except ValueError:
            pass
        else:
            raise AssertionError(value)


def test_processor_converts_png_to_webp():
    source = Path(tempfile.mkstemp(suffix=".png")[1])
    destination = Path(tempfile.mkstemp(suffix=".tmp")[1])
    try:
        source.write_bytes(png_bytes())
        result = process(source, ".png", destination, {"convert_webp": True, "webp_quality": 85, "strip_metadata": True, "watermark_enabled": False}, "tester", "https://images.example.test")
        assert result.extension == ".webp"
        assert destination.read_bytes()[:4] == b"RIFF"
    finally:
        source.unlink(missing_ok=True)
        destination.unlink(missing_ok=True)


def test_cleanup_removes_expired_file_and_record():
    relative = "2026/08/cleanup-test.webp"
    path = config.IMG_ROOT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (4, 4), "blue").save(path, format="WEBP")
    expired = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    with transaction() as connection:
        connection.execute("UPDATE settings SET auto_delete_enabled = 1 WHERE id = 1")
        connection.execute("INSERT OR REPLACE INTO images (id, storage_path, original_name, mime_type, extension, size_bytes, width, height, sha256, created_at, delete_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", ("cleanup-test", relative, "cleanup.webp", "image/webp", ".webp", path.stat().st_size, 4, 4, "x", expired, expired))
    assert cleanup() >= 1
    with connect() as connection:
        assert connection.execute("SELECT 1 FROM images WHERE id = 'cleanup-test'").fetchone() is None
        connection.execute("UPDATE settings SET auto_delete_enabled = 0 WHERE id = 1")


def test_page_size_is_clamped():
    with TestClient(app, base_url="https://images.example.test") as client:
        login(client)
        response = client.get("/api/images?page=999&page_size=1000")
        assert response.status_code == 200
        assert response.json()["page_size"] == 100


def test_username_format_matches_documented_rule():
    assert re.fullmatch(config.USERNAME_PATTERN, "user_name-01")
    assert not re.fullmatch(config.USERNAME_PATTERN, "中文用户名")


def test_password_and_session_primitives():
    assert verify_password("correct-password-123")
    assert not verify_password("wrong-password")
    assert session_username(new_session("tester")) == "tester"

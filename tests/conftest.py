from __future__ import annotations

import base64
import hashlib
import os
import secrets
import tempfile
import sys
from pathlib import Path


TEST_ROOT = Path(tempfile.mkdtemp(prefix="imgdrop-test-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
IMG_ROOT = TEST_ROOT / "files"
STATE_ROOT = TEST_ROOT / "state"
WEB_ROOT = Path(__file__).resolve().parents[1] / "web"
IMG_ROOT.mkdir()
STATE_ROOT.mkdir()

def encoded_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    iterations = 310000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    b64 = lambda value: base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")
    return f"pbkdf2_sha256${iterations}${b64(salt)}${b64(digest)}"


(STATE_ROOT / "username").write_text("tester\n", encoding="utf-8")
(STATE_ROOT / "password.hash").write_text(encoded_password("correct-password-123"), encoding="utf-8")
for key, value in {
    "IMG_ROOT": str(IMG_ROOT),
    "IMG_APP_ROOT": str(TEST_ROOT / "app"),
    "IMG_STATE_ROOT": str(STATE_ROOT),
    "IMG_WEB_ROOT": str(WEB_ROOT),
    "IMG_DB_PATH": str(STATE_ROOT / "imgdrop.sqlite3"),
    "IMG_USERNAME_FILE": str(STATE_ROOT / "username"),
    "IMG_PASSWORD_FILE": str(STATE_ROOT / "password.hash"),
    "IMG_SESSION_SECRET": "test-session-secret",
    "IMG_TRUST_PROXY": "1",
    "IMG_COOKIE_SECURE": "auto",
    "IMG_MAX_BYTES": str(10 * 1024 * 1024),
    "IMG_MAX_FILES": "20",
}.items():
    os.environ[key] = value

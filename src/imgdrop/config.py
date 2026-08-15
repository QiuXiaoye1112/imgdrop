from __future__ import annotations

import os
from pathlib import Path


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


IMG_ROOT = Path(os.environ.get("IMG_ROOT", "/srv/img/files")).resolve()
APP_ROOT = Path(os.environ.get("IMG_APP_ROOT", "/srv/img/app")).resolve()
STATE_ROOT = Path(os.environ.get("IMG_STATE_ROOT", str(APP_ROOT / "state"))).resolve()
WEB_ROOT = Path(os.environ.get("IMG_WEB_ROOT", "/srv/img/web")).resolve()
DB_PATH = Path(os.environ.get("IMG_DB_PATH", str(STATE_ROOT / "imgdrop.sqlite3"))).resolve()

USERNAME_FILE = Path(os.environ.get("IMG_USERNAME_FILE", str(STATE_ROOT / "username"))).resolve()
PASSWORD_FILE = Path(os.environ.get("IMG_PASSWORD_FILE", str(STATE_ROOT / "password.hash"))).resolve()
DEFAULT_LOGIN_USERNAME = os.environ.get("IMG_LOGIN_USERNAME", "")
INITIAL_PASSWORD_HASH = os.environ.get("IMG_PASSWORD_HASH", "")
SESSION_SECRET = os.environ.get("IMG_SESSION_SECRET", "")
SESSION_TTL = _int("IMG_SESSION_TTL", 7 * 24 * 60 * 60)

BIND = os.environ.get("IMG_BIND", "0.0.0.0")
PORT = _int("IMG_PORT", 18080)
CAPACITY_BYTES = _int("IMG_CAPACITY_BYTES", 3 * 1024**3)
MAX_BYTES = _int("IMG_MAX_BYTES", 10 * 1024**2)
MAX_FILES = _int("IMG_MAX_FILES", 20)
MAX_REQUEST_BYTES = _int("IMG_MAX_REQUEST_BYTES", MAX_FILES * MAX_BYTES + 1024 * 1024)
MAX_PIXELS = _int("IMG_MAX_PIXELS", 100_000_000)
COOKIE_SECURE = os.environ.get("IMG_COOKIE_SECURE", "auto").strip().lower()
TRUST_PROXY = _bool("IMG_TRUST_PROXY", False)

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}
ALLOWED_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".avif": "image/avif",
}
USERNAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{2,31}$"


def ensure_directories() -> None:
    IMG_ROOT.mkdir(parents=True, exist_ok=True)
    STATE_ROOT.mkdir(parents=True, exist_ok=True)

from __future__ import annotations

import hashlib
import errno
import mimetypes
import os
import re
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Request

from . import config


MAGIC = {
    ".jpg": lambda data: data[:3] == b"\xff\xd8\xff",
    ".jpeg": lambda data: data[:3] == b"\xff\xd8\xff",
    ".png": lambda data: data[:8] == b"\x89PNG\r\n\x1a\n",
    ".gif": lambda data: data[:6] in {b"GIF87a", b"GIF89a"},
    ".webp": lambda data: data[:4] == b"RIFF" and data[8:12] == b"WEBP",
    ".avif": lambda data: len(data) >= 12 and data[4:8] == b"ftyp" and any(tag in data[8:64] for tag in (b"avif", b"avis")),
}


def safe_extension(filename: str) -> str:
    return Path(filename or "").suffix.lower()


def valid_magic(extension: str, header: bytes) -> bool:
    checker = MAGIC.get(extension)
    return bool(checker and checker(header))


def detect_extension(header: bytes) -> str | None:
    for extension, checker in MAGIC.items():
        if checker(header):
            return extension
    return None


def safe_original_name(filename: str) -> str:
    name = Path(filename or "image").name
    return name[:255] or "image"


def public_base_url(request: Request) -> str:
    if config.TRUST_PROXY:
        proto = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
        host = request.headers.get("x-forwarded-host", "").split(",", 1)[0].strip()
        if proto in {"http", "https"} and host:
            return f"{proto}://{host}".rstrip("/")
    return f"{request.url.scheme}://{request.headers.get('host') or request.url.netloc}".rstrip("/")


def clean_relative_path(value: str) -> str:
    candidate = Path(value)
    if candidate.is_absolute() or ".." in candidate.parts or "\\" in value:
        raise ValueError("无效的图片路径")
    normalized = candidate.as_posix()
    if not normalized or normalized.startswith("."):
        raise ValueError("无效的图片路径")
    return normalized


def path_for(relative: str) -> Path:
    relative = clean_relative_path(relative)
    candidate = (config.IMG_ROOT / relative).resolve()
    try:
        candidate.relative_to(config.IMG_ROOT)
    except ValueError as exc:
        raise ValueError("无效的图片路径") from exc
    return candidate


def month_directory(now: datetime | None = None) -> Path:
    now = now or datetime.now(timezone.utc)
    directory = config.IMG_ROOT / f"{now.year:04d}" / f"{now.month:02d}"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def new_destination(extension: str) -> tuple[str, Path]:
    extension = extension.lower()
    for _ in range(10):
        filename = f"{uuid.uuid4().hex}{extension}"
        destination = month_directory() / filename
        if not destination.exists():
            return destination.relative_to(config.IMG_ROOT).as_posix(), destination
    raise OSError("无法生成唯一的图片文件名")


def temporary_file(prefix: str = "imgdrop-") -> Path:
    temporary_root = config.IMG_ROOT / ".tmp"
    temporary_root.mkdir(parents=True, exist_ok=True)
    handle, path = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=temporary_root)
    os.close(handle)
    return Path(path)


def cleanup_temporary_files() -> int:
    temporary_root = config.IMG_ROOT / ".tmp"
    if not temporary_root.is_dir():
        return 0
    removed = 0
    for path in temporary_root.iterdir():
        if not path.is_file():
            continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def mime_for(extension: str) -> str:
    return config.ALLOWED_MIME.get(extension, mimetypes.types_map.get(extension, "application/octet-stream"))


def atomic_move(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(source, destination)
        destination.chmod(0o644)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise

    # /tmp and the configured image directory can be different mounts.
    # Copy to a temporary file beside the destination, then replace it so
    # readers never observe a partially written image.
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, destination)
        destination.chmod(0o644)
        source.unlink()
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def remove_file(relative: str) -> None:
    path_for(relative).unlink(missing_ok=True)


UUID_FILENAME = re.compile(r"^[0-9a-f]{32}$|^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)

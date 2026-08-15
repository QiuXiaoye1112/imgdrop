from __future__ import annotations

import argparse
import hashlib
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .. import config
from ..database import connect, init_db, utc_now
from ..storage import mime_for


LOGGER = logging.getLogger("imgdrop.migration")


def _stable_id(relative: str) -> str:
    # Use the complete storage path for every migrated file. A UUID-looking
    # filename can legitimately occur in more than one YYYY/MM directory;
    # deriving the record id from only the filename would silently collide.
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"imgdrop:{relative}"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _dimensions(path: Path) -> tuple[int, int]:
    try:
        from PIL import Image

        with Image.open(path) as image:
            width, height = image.size
            if width * height > config.MAX_PIXELS:
                LOGGER.warning("跳过超过像素限制的文件：%s", path)
                return 0, 0
            return width, height
    except Exception as exc:  # Existing AVIF files may not be readable by this Pillow build.
        LOGGER.info("无法读取尺寸，保留文件并继续：%s (%s)", path, exc)
        return 0, 0


def reconcile() -> dict[str, int]:
    config.ensure_directories()
    init_db()
    found = inserted = 0
    with connect() as connection:
        for path in sorted(config.IMG_ROOT.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in config.ALLOWED_EXTENSIONS:
                continue
            relative = path.relative_to(config.IMG_ROOT).as_posix()
            found += 1
            exists = connection.execute("SELECT 1 FROM images WHERE storage_path = ?", (relative,)).fetchone()
            if exists:
                continue
            stat = path.stat()
            created = datetime.fromtimestamp(stat.st_mtime, timezone.utc).replace(microsecond=0).isoformat()
            width, height = _dimensions(path)
            connection.execute(
                """INSERT OR IGNORE INTO images
                   (id, storage_path, original_name, mime_type, extension,
                    size_bytes, width, height, sha256, created_at, delete_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
                (
                    _stable_id(relative),
                    relative,
                    path.name,
                    mime_for(path.suffix.lower()),
                    path.suffix.lower(),
                    stat.st_size,
                    width,
                    height,
                    _sha256(path),
                    created,
                ),
            )
            inserted += 1

        rows = connection.execute("SELECT storage_path FROM images").fetchall()
        missing = 0
        for row in rows:
            if not (config.IMG_ROOT / row["storage_path"]).is_file():
                LOGGER.warning("数据库记录对应的文件不存在：%s", row["storage_path"])
                missing += 1
    LOGGER.info("迁移完成：发现 %d 个文件，新增 %d 条记录，缺失 %d 个文件", found, inserted, missing)
    return {"found": found, "inserted": inserted, "missing": missing}


def main() -> None:
    parser = argparse.ArgumentParser(description="Reconcile ImgDrop files into SQLite")
    parser.add_argument("--reconcile", action="store_true", help="扫描并幂等补齐图片记录")
    parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    reconcile()


if __name__ == "__main__":
    main()

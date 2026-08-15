from __future__ import annotations

import logging
from datetime import datetime, timezone

from .. import config
from ..database import connect, init_db


LOGGER = logging.getLogger("imgdrop.cleanup")


def cleanup() -> int:
    config.ensure_directories()
    init_db()
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    removed = 0
    with connect() as connection:
        # delete_at is the durable schedule. Turning the setting off only
        # affects future uploads; it must not cancel already scheduled files.
        rows = connection.execute(
            "SELECT id, storage_path FROM images WHERE delete_at IS NOT NULL AND delete_at <= ?",
            (now,),
        ).fetchall()
        for row in rows:
            path = config.IMG_ROOT / row["storage_path"]
            try:
                path.unlink(missing_ok=True)
                connection.execute("DELETE FROM images WHERE id = ?", (row["id"],))
                removed += 1
            except OSError:
                LOGGER.exception("自动清理失败：%s", row["storage_path"])
    LOGGER.info("自动清理完成：删除 %d 张图片", removed)
    return removed


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cleanup()


if __name__ == "__main__":
    main()

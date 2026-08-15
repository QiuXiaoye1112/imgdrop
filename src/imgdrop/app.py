from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, File, HTTPException, Request, Response, UploadFile, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config
from .auth import (
    clear_session_cookie,
    csrf_token,
    current_username,
    new_session,
    require_auth,
    save_password,
    save_username,
    set_session_cookie,
    verify_password,
)
from .database import connect, get_settings, image_row, init_db, transaction, utc_now
from .processor import process
from .services.migration import reconcile
from .storage import (
    atomic_move,
    mime_for,
    new_destination,
    public_base_url,
    safe_original_name,
    safe_extension,
    detect_extension,
    sha256_file,
    temporary_file,
    valid_magic,
)


LOGGER = logging.getLogger("imgdrop")
UPLOAD_LOCK = threading.Lock()


def error(message: str, code: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(status_code=code, detail=message)


def json_error(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, str) else "请求失败"
    return JSONResponse({"error": detail}, status_code=exc.status_code, headers=exc.headers)


@asynccontextmanager
async def lifespan(_: FastAPI):
    config.ensure_directories()
    init_db()
    try:
        reconcile()
    except Exception:
        LOGGER.exception("启动迁移失败")
        raise
    yield


app = FastAPI(
    title="ImgDrop",
    version="2.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)
app.add_exception_handler(HTTPException, json_error)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse({"error": "请求参数无效"}, status_code=422)


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    LOGGER.exception("未处理的请求错误：%s", request.url.path, exc_info=exc)
    return JSONResponse({"error": "服务器处理失败"}, status_code=500)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'",
    )
    return response


def _usage() -> dict[str, int]:
    with connect() as connection:
        row = connection.execute("SELECT COUNT(*) AS count, COALESCE(SUM(size_bytes), 0) AS bytes FROM images").fetchone()
    return {"bytes": int(row["bytes"]), "capacity": config.CAPACITY_BYTES, "count": int(row["count"])}


def _settings_payload(connection=None) -> dict[str, Any]:
    return get_settings(connection)


def _api_image(row, base_url: str) -> dict:
    return image_row(row, base_url)


def _read_patch(data: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "convert_webp",
        "webp_quality",
        "strip_metadata",
        "watermark_enabled",
        "watermark_site_enabled",
        "watermark_username_enabled",
        "watermark_text",
        "auto_copy",
        "auto_delete_enabled",
        "auto_delete_days",
    }
    unknown = set(data) - allowed
    if unknown:
        raise error("包含未知设置")
    result: dict[str, Any] = {}
    for key, value in data.items():
        if key.endswith("_enabled") or key in {"convert_webp", "strip_metadata"}:
            if not isinstance(value, bool):
                raise error(f"设置 {key} 必须是布尔值")
            result[key] = value
        elif key == "webp_quality":
            try:
                quality = int(value)
            except (TypeError, ValueError):
                raise error("WebP 质量必须是整数")
            if not 60 <= quality <= 100:
                raise error("WebP 质量必须在 60-100 之间")
            result[key] = quality
        elif key == "auto_delete_days":
            try:
                days = int(value)
            except (TypeError, ValueError):
                raise error("自动删除天数必须是整数")
            if not 1 <= days <= 365:
                raise error("自动删除天数必须在 1-365 之间")
            result[key] = days
        elif key == "auto_copy":
            if value not in {"off", "direct", "markdown", "html"}:
                raise error("自动复制方式无效")
            result[key] = value
        elif key == "watermark_text":
            if not isinstance(value, str) or len(value) > 200:
                raise error("水印文字不能超过 200 个字符")
            result[key] = value.strip()
    return result


async def _stage_upload(upload: UploadFile) -> tuple[Path, str, int]:
    filename_extension = safe_extension(upload.filename or "")
    path = temporary_file()
    total = 0
    try:
        with path.open("wb") as output:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > config.MAX_BYTES:
                    raise error(f"单张图片不能超过 {config.MAX_BYTES // 1024 // 1024} MB")
                output.write(chunk)
        with path.open("rb") as stream:
            header = stream.read(128)
        detected_extension = detect_extension(header)
        if detected_extension is None:
            raise error(f"不是允许的图片文件：{safe_original_name(upload.filename or '')}")
        # Use the real image format for processing. This also handles images
        # exported with a wrong filename suffix without weakening magic checks.
        extension = filename_extension if valid_magic(filename_extension, header) else detected_extension
        return path, extension, total
    except Exception:
        path.unlink(missing_ok=True)
        raise


async def _prepare_uploads(files: list[UploadFile], settings: dict, username: str, base_url: str) -> list[dict]:
    if not files:
        raise error("请至少选择一张图片")
    if len(files) > config.MAX_FILES:
        raise error(f"一次最多上传 {config.MAX_FILES} 张图片")
    staged: list[tuple[UploadFile, Path, str, int]] = []
    processed: list[dict] = []
    try:
        for upload in files:
            source, extension, original_size = await _stage_upload(upload)
            staged.append((upload, source, extension, original_size))
        for upload, source, extension, original_size in staged:
            destination = temporary_file()
            try:
                result = process(source, extension, destination, settings, username, base_url)
                if result.size_bytes > config.MAX_BYTES:
                    raise error(f"处理后的图片不能超过 {config.MAX_BYTES // 1024 // 1024} MB")
                digest = result.sha256 or sha256_file(destination)
                processed.append(
                    {
                        "upload": upload,
                        "source": source,
                        "processed": destination,
                        "original_name": safe_original_name(upload.filename or "image"),
                        "original_size": original_size,
                        "extension": result.extension,
                        "mime_type": result.mime_type,
                        "size_bytes": result.size_bytes,
                        "width": result.width,
                        "height": result.height,
                        "sha256": digest,
                    }
                )
            except Exception:
                destination.unlink(missing_ok=True)
                raise
        return processed
    except Exception:
        for item in processed:
            item["processed"].unlink(missing_ok=True)
        for _, source, _, _ in staged:
            source.unlink(missing_ok=True)
        raise
    finally:
        for upload in files:
            await upload.close()


def _delete_rows(connection, rows) -> int:
    count = 0
    for row in rows:
        path = config.IMG_ROOT / row["storage_path"]
        path.unlink(missing_ok=True)
        connection.execute("DELETE FROM images WHERE id = ?", (row["id"],))
        count += 1
    return count


@app.get("/api/me")
async def api_me(request: Request):
    username, token = require_auth(request)
    usage = _usage()
    return {
        "username": username,
        "csrf": csrf_token(token),
        "image_count": usage["count"],
        "usage": usage,
    }


@app.post("/api/login")
async def api_login(request: Request, response: Response, data: dict[str, Any] = Body(...)):
    username = str(data.get("username", ""))
    password = str(data.get("password", ""))
    if username != current_username() or not verify_password(password):
        raise error("用户名或密码错误", status.HTTP_401_UNAUTHORIZED)
    token = new_session(username)
    set_session_cookie(response, request, token)
    usage = _usage()
    return {"username": username, "csrf": csrf_token(token), "image_count": usage["count"], "usage": usage}


@app.post("/api/logout")
async def api_logout(request: Request, response: Response):
    require_auth(request, csrf=True)
    clear_session_cookie(response, request)
    return {"ok": True}


@app.post("/api/password")
async def api_password(request: Request, response: Response, data: dict[str, Any] = Body(...)):
    require_auth(request, csrf=True)
    old_password = str(data.get("oldPassword", ""))
    new_password = str(data.get("newPassword", ""))
    confirm = str(data.get("confirmPassword", ""))
    if not verify_password(old_password):
        raise error("旧密码不正确", status.HTTP_403_FORBIDDEN)
    if len(new_password) < 12 or len(new_password) > 256:
        raise error("新密码长度必须为 12-256 位")
    if new_password != confirm:
        raise error("两次输入的新密码不一致")
    if hmac_compare(old_password, new_password):
        raise error("新密码不能与旧密码相同")
    save_password(new_password)
    clear_session_cookie(response, request)
    return {"ok": True, "message": "密码已修改，请重新登录"}


@app.post("/api/username")
async def api_username(request: Request, response: Response, data: dict[str, Any] = Body(...)):
    require_auth(request, csrf=True)
    username = str(data.get("newUsername", "")).strip()
    import re

    if not re.fullmatch(config.USERNAME_PATTERN, username):
        raise error("用户名需为 3-32 位字母、数字、点、横线或下划线")
    if username == current_username():
        raise error("新用户名不能与当前用户名相同")
    save_username(username)
    clear_session_cookie(response, request)
    return {"ok": True, "message": "用户名已修改，请重新登录"}


@app.get("/api/settings")
async def api_settings(request: Request):
    require_auth(request)
    return _settings_payload()


@app.patch("/api/settings")
async def api_settings_patch(request: Request, data: dict[str, Any] = Body(...)):
    require_auth(request, csrf=True)
    patch = _read_patch(data)
    if not patch:
        return _settings_payload()
    columns = ", ".join(f"{key} = ?" for key in patch)
    values = [int(value) if isinstance(value, bool) else value for value in patch.values()]
    values.append(utc_now())
    with transaction() as connection:
        connection.execute(f"UPDATE settings SET {columns}, updated_at = ? WHERE id = 1", values)
        return _settings_payload(connection)


@app.post("/api/upload")
async def api_upload(request: Request, files: list[UploadFile] = File(...)):
    username, _ = require_auth(request, csrf=True)
    with connect() as connection:
        settings = get_settings(connection)
    base_url = public_base_url(request)
    prepared = await _prepare_uploads(files, settings, username, base_url)
    moved: list[Path] = []
    saved: list[dict] = []
    delete_at = None
    if settings["auto_delete_enabled"]:
        delete_at = (datetime.now(timezone.utc) + timedelta(days=settings["auto_delete_days"])).replace(microsecond=0).isoformat()
    try:
        with UPLOAD_LOCK:
            with transaction() as connection:
                usage = int(connection.execute("SELECT COALESCE(SUM(size_bytes), 0) FROM images").fetchone()[0])
                total = sum(item["size_bytes"] for item in prepared)
                if usage + total > config.CAPACITY_BYTES:
                    raise error("图片容量已达到上限")
                for item in prepared:
                    image_id = str(uuid.uuid4())
                    relative, destination = new_destination(item["extension"])
                    atomic_move(item["processed"], destination)
                    moved.append(destination)
                    connection.execute(
                        """INSERT INTO images
                           (id, storage_path, original_name, mime_type, extension,
                            size_bytes, width, height, sha256, created_at, delete_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            image_id,
                            relative,
                            item["original_name"],
                            item["mime_type"],
                            item["extension"],
                            item["size_bytes"],
                            item["width"],
                            item["height"],
                            item["sha256"],
                            utc_now(),
                            delete_at,
                        ),
                    )
                    row = connection.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
                    saved.append(image_row(row, base_url))
    except Exception:
        for path in moved:
            path.unlink(missing_ok=True)
        for item in prepared:
            item["processed"].unlink(missing_ok=True)
        raise
    finally:
        for item in prepared:
            item["source"].unlink(missing_ok=True)
    return {"files": saved, "usage": _usage()}


@app.get("/api/images")
async def api_images(request: Request, page: int = 1, page_size: int = 40):
    require_auth(request)
    page = max(1, page)
    page_size = min(100, max(1, page_size))
    with connect() as connection:
        total = int(connection.execute("SELECT COUNT(*) FROM images").fetchone()[0])
        page_count = max(1, (total + page_size - 1) // page_size)
        page = min(page, page_count)
        rows = connection.execute(
            "SELECT * FROM images ORDER BY datetime(created_at) DESC, rowid DESC LIMIT ? OFFSET ?",
            (page_size, (page - 1) * page_size),
        ).fetchall()
    base_url = public_base_url(request)
    files = [_api_image(row, base_url) for row in rows if (config.IMG_ROOT / row["storage_path"]).is_file()]
    return {"files": files, "total": total, "page": page, "page_size": page_size, "page_count": page_count, "usage": _usage()}


@app.get("/api/images/{image_id}")
async def api_image(request: Request, image_id: str):
    require_auth(request)
    with connect() as connection:
        row = connection.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
    if row is None or not (config.IMG_ROOT / row["storage_path"]).is_file():
        raise error("图片不存在", status.HTTP_404_NOT_FOUND)
    return _api_image(row, public_base_url(request))


@app.delete("/api/images/{image_id}")
async def api_delete_image(request: Request, image_id: str):
    require_auth(request, csrf=True)
    with transaction() as connection:
        row = connection.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
        if row is None:
            raise error("图片不存在", status.HTTP_404_NOT_FOUND)
        _delete_rows(connection, [row])
    return {"ok": True, "usage": _usage()}


@app.post("/api/images/batch-delete")
async def api_batch_delete(request: Request, data: dict[str, Any] = Body(...)):
    require_auth(request, csrf=True)
    ids = data.get("ids", [])
    if not isinstance(ids, list) or not ids or len(ids) > 100:
        raise error("请选择 1-100 张图片")
    ids = [str(value) for value in ids]
    placeholders = ",".join("?" for _ in ids)
    with transaction() as connection:
        rows = connection.execute(f"SELECT * FROM images WHERE id IN ({placeholders})", ids).fetchall()
        deleted = _delete_rows(connection, rows)
    return {"ok": True, "deleted": deleted, "usage": _usage()}


def hmac_compare(left: str, right: str) -> bool:
    return hashlib.sha256(left.encode()).digest() == hashlib.sha256(right.encode()).digest()


@app.get("/healthz")
async def healthz():
    return {"ok": True, "version": "2.0.0"}


def web_shell() -> FileResponse:
    index = config.WEB_ROOT / "index.html"
    if not index.is_file():
        raise error("页面不存在", status.HTTP_404_NOT_FOUND)
    return FileResponse(
        index,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache"},
    )


@app.get("/", include_in_schema=False)
async def web_root():
    return web_shell()


@app.get("/index.html", include_in_schema=False)
async def web_index():
    return web_shell()


@app.get("/{year}/{month}/{filename}")
async def public_image(year: str, month: str, filename: str):
    if len(year) != 4 or not year.isdigit() or len(month) != 2 or not month.isdigit():
        raise error("图片不存在", status.HTTP_404_NOT_FOUND)
    extension = Path(filename).suffix.lower()
    if extension not in config.ALLOWED_EXTENSIONS or Path(filename).name != filename:
        raise error("图片不存在", status.HTTP_404_NOT_FOUND)
    relative = f"{year}/{month}/{filename}"
    from .storage import path_for

    try:
        path = path_for(relative)
    except ValueError:
        raise error("图片不存在", status.HTTP_404_NOT_FOUND)
    if not path.is_file():
        raise error("图片不存在", status.HTTP_404_NOT_FOUND)
    return FileResponse(
        path,
        media_type=mime_for(extension),
        headers={"Cache-Control": "public, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"},
    )


if config.WEB_ROOT.is_dir():
    app.mount("/", StaticFiles(directory=config.WEB_ROOT, html=True), name="web")

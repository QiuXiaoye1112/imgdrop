#!/usr/bin/env python3
"""Small authenticated upload service for ImgDrop.

The public web server remains Nginx. This process listens only on localhost,
accepts authenticated uploads, and writes random image names below IMG_ROOT.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
import uuid
from email.parser import BytesParser
from email.policy import default
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote


IMG_ROOT = Path(os.environ.get("IMG_ROOT", "/srv/img/files")).resolve()
DEFAULT_LOGIN_USERNAME = os.environ.get("IMG_LOGIN_USERNAME", "")
INITIAL_PASSWORD_HASH = os.environ.get("IMG_PASSWORD_HASH", "")
PASSWORD_FILE = Path(os.environ.get("IMG_PASSWORD_FILE", "/srv/img/app/state/password.hash"))
USERNAME_FILE = Path(os.environ.get("IMG_USERNAME_FILE", "/srv/img/app/state/username"))
SESSION_SECRET = os.environ.get("IMG_SESSION_SECRET", "")
SESSION_TTL = int(os.environ.get("IMG_SESSION_TTL", "604800"))
MAX_BYTES = int(os.environ.get("IMG_MAX_BYTES", str(10 * 1024 * 1024)))
MAX_FILES = int(os.environ.get("IMG_MAX_FILES", "20"))
CAPACITY_BYTES = int(os.environ.get("IMG_CAPACITY_BYTES", str(3 * 1024**3)))
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,31}$")
MAGIC = {
    ".jpg": lambda data: data[:3] == b"\xff\xd8\xff",
    ".jpeg": lambda data: data[:3] == b"\xff\xd8\xff",
    ".png": lambda data: data[:8] == b"\x89PNG\r\n\x1a\n",
    ".gif": lambda data: data[:6] in {b"GIF87a", b"GIF89a"},
    ".webp": lambda data: data[:4] == b"RIFF" and data[8:12] == b"WEBP",
    ".avif": lambda data: len(data) >= 12 and data[4:8] == b"ftyp" and any(tag in data[8:32] for tag in (b"avif", b"avis")),
}


def json_bytes(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def current_password_hash() -> str:
    try:
        value = PASSWORD_FILE.read_text(encoding="utf-8").strip()
        if value:
            return value
    except OSError:
        pass
    return INITIAL_PASSWORD_HASH


def current_username() -> str:
    try:
        value = USERNAME_FILE.read_text(encoding="utf-8").strip()
        if value and USERNAME_PATTERN.fullmatch(value):
            return value
    except OSError:
        pass
    return DEFAULT_LOGIN_USERNAME


def save_username(username: str) -> None:
    USERNAME_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = USERNAME_FILE.with_name(f".{USERNAME_FILE.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(username + "\n", encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, USERNAME_FILE)


def password_version() -> str:
    return hashlib.sha256(current_password_hash().encode("utf-8")).hexdigest()[:24]


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    iterations = 310000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${b64(salt)}${b64(digest)}"


def save_password_hash(password: str) -> None:
    PASSWORD_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = PASSWORD_FILE.with_name(f".{PASSWORD_FILE.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(hash_password(password) + "\n", encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, PASSWORD_FILE)


def verify_password(password: str, encoded: str | None = None) -> bool:
    try:
        scheme, iterations, salt, expected = (encoded or current_password_hash()).split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), unb64(salt), int(iterations))
        return hmac.compare_digest(actual, unb64(expected))
    except (ValueError, TypeError):
        return False


def new_session(username: str) -> str:
    expires = int(time.time()) + SESSION_TTL
    payload = f"{username}|{expires}|{password_version()}|{secrets.token_urlsafe(24)}".encode()
    signature = hmac.new(SESSION_SECRET.encode(), payload, hashlib.sha256).digest()
    return f"{b64(payload)}.{b64(signature)}"


def session_username(token: str | None) -> str | None:
    if not token or "." not in token:
        return None
    payload_part, signature_part = token.split(".", 1)
    try:
        payload = unb64(payload_part)
        expected = hmac.new(SESSION_SECRET.encode(), payload, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, unb64(signature_part)):
            return None
        username, expires, version, _ = payload.decode().split("|", 3)
        if int(expires) < int(time.time()) or not hmac.compare_digest(username, current_username()) or not hmac.compare_digest(version, password_version()):
            return None
        return username
    except (ValueError, UnicodeDecodeError):
        return None


def csrf_token(session: str) -> str:
    return b64(hmac.new(SESSION_SECRET.encode(), f"csrf:{session}".encode(), hashlib.sha256).digest())


def human_bytes(value: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{value} B"
        value /= 1024
    return "0 B"


def usage_bytes() -> int:
    total = 0
    if IMG_ROOT.is_dir():
        for path in IMG_ROOT.rglob("*"):
            if path.is_file() and path.suffix.lower() in ALLOWED_EXTENSIONS:
                try:
                    total += path.stat().st_size
                except OSError:
                    pass
    return total


def list_images(public_url: str) -> list[dict]:
    images = []
    if not IMG_ROOT.is_dir():
        return images
    for path in IMG_ROOT.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in ALLOWED_EXTENSIONS:
            continue
        try:
            stat = path.stat()
            relative = path.relative_to(IMG_ROOT).as_posix()
            url = f"{public_url}/{relative}"
            images.append({"path": relative, "name": path.name, "url": url, "markdown": f"![图片]({url})", "size": stat.st_size, "mtime": stat.st_mtime})
        except OSError:
            continue
    images.sort(key=lambda item: item["mtime"], reverse=True)
    return images[:300]


def valid_image(extension: str, data: bytes) -> bool:
    checker = MAGIC.get(extension)
    return bool(checker and checker(data))


def parse_multipart(content_type: str, body: bytes) -> list[tuple[str, bytes]]:
    if not content_type.lower().startswith("multipart/form-data"):
        raise ValueError("请求不是 multipart/form-data")
    message = BytesParser(policy=default).parsebytes(
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode() + body
    )
    files = []
    for part in message.iter_parts():
        if part.get_content_disposition() != "form-data" or not part.get_filename():
            continue
        filename = part.get_filename()
        data = part.get_payload(decode=True) or b""
        files.append((filename, data))
    return files


class Handler(BaseHTTPRequestHandler):
    server_version = "ImgDrop/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args) -> None:
        super().log_message(format, *args)

    def public_base_url(self) -> str:
        forwarded_proto = self.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip().lower()
        scheme = forwarded_proto if forwarded_proto in {"http", "https"} else "http"
        host = self.headers.get("X-Forwarded-Host", "").split(",", 1)[0].strip() or self.headers.get("Host", "").strip()
        return f"{scheme}://{host}".rstrip("/") if host else "http://127.0.0.1:18080"

    def send_json(self, status: int, payload: dict, headers: dict[str, str] | None = None) -> None:
        data = json_bytes(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def read_body(self, maximum: int) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if length < 0:
            raise ValueError("缺少 Content-Length")
        if length > maximum:
            raise OverflowError("上传请求过大")
        body = self.rfile.read(length)
        if len(body) != length:
            raise ValueError("请求内容不完整")
        return body

    def cookie_token(self) -> str | None:
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        return cookie.get("imgdrop_session").value if cookie.get("imgdrop_session") else None

    def require_auth(self, csrf: bool = False) -> tuple[str, str] | None:
        token = self.cookie_token()
        username = session_username(token)
        if not username or not token:
            self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "请先登录"})
            return None
        if csrf and not hmac.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token(token)):
            self.send_json(HTTPStatus.FORBIDDEN, {"error": "无效的请求令牌"})
            return None
        return username, token

    def do_GET(self) -> None:
        if self.path == "/api/me":
            auth = self.require_auth()
            if not auth:
                return
            _, token = auth
            used = usage_bytes()
            self.send_json(HTTPStatus.OK, {"username": current_username(), "csrf": csrf_token(token), "usage": {"bytes": used, "human": human_bytes(used), "capacity": CAPACITY_BYTES}})
            return
        if self.path == "/api/images":
            if not self.require_auth():
                return
            self.send_json(HTTPStatus.OK, {"files": list_images(self.public_base_url())})
            return
        self.send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:
        if self.path == "/api/login":
            try:
                body = self.read_body(64 * 1024)
                data = json.loads(body.decode("utf-8"))
                username = str(data.get("username", ""))
                password = str(data.get("password", ""))
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "无效的登录请求"})
                return
            if not hmac.compare_digest(username, current_username()) or not verify_password(password):
                self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "用户名或密码错误"})
                return
            token = new_session(username)
            self.send_json(HTTPStatus.OK, {"username": username, "csrf": csrf_token(token), "usage": {"bytes": usage_bytes(), "capacity": CAPACITY_BYTES}}, {"Set-Cookie": f"imgdrop_session={token}; Path=/; Max-Age={SESSION_TTL}; HttpOnly; Secure; SameSite=Lax"})
            return
        if self.path == "/api/logout":
            if not self.require_auth(csrf=True):
                return
            self.send_json(HTTPStatus.OK, {"ok": True}, {"Set-Cookie": "imgdrop_session=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"})
            return
        if self.path == "/api/password":
            if not self.require_auth(csrf=True):
                return
            try:
                body = self.read_body(64 * 1024)
                data = json.loads(body.decode("utf-8"))
                old_password = str(data.get("oldPassword", ""))
                new_password = str(data.get("newPassword", ""))
                confirm_password = str(data.get("confirmPassword", ""))
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "无效的密码修改请求"})
                return
            if not verify_password(old_password):
                self.send_json(HTTPStatus.FORBIDDEN, {"error": "旧密码不正确"})
                return
            if len(new_password) < 12:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "新密码至少需要 12 位"})
                return
            if len(new_password) > 256:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "新密码过长"})
                return
            if new_password != confirm_password:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "两次输入的新密码不一致"})
                return
            if hmac.compare_digest(old_password, new_password):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "新密码不能与旧密码相同"})
                return
            try:
                save_password_hash(new_password)
            except OSError as error:
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"保存新密码失败：{error}"})
                return
            self.send_json(HTTPStatus.OK, {"ok": True, "message": "密码已修改，请使用新密码重新登录"}, {"Set-Cookie": "imgdrop_session=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"})
            return
        if self.path == "/api/username":
            if not self.require_auth(csrf=True):
                return
            try:
                body = self.read_body(64 * 1024)
                data = json.loads(body.decode("utf-8"))
                new_username = str(data.get("newUsername", "")).strip()
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "无效的用户名修改请求"})
                return
            if not USERNAME_PATTERN.fullmatch(new_username):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "用户名需为 3-32 位字母、数字、点、横线或下划线"})
                return
            if hmac.compare_digest(new_username, current_username()):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "新用户名不能与当前用户名相同"})
                return
            try:
                save_username(new_username)
            except OSError as error:
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"保存新用户名失败：{error}"})
                return
            self.send_json(HTTPStatus.OK, {"ok": True, "message": "用户名已修改，请使用新用户名登录"}, {"Set-Cookie": "imgdrop_session=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"})
            return
        if self.path == "/api/upload":
            auth = self.require_auth(csrf=True)
            if not auth:
                return
            try:
                body = self.read_body(MAX_BYTES * MAX_FILES + 2 * 1024 * 1024)
                uploads = parse_multipart(self.headers.get("Content-Type", ""), body)
                if not uploads or len(uploads) > MAX_FILES:
                    raise ValueError(f"一次最多上传 {MAX_FILES} 张图片")
                files = self.save_uploads(uploads, self.public_base_url())
                self.send_json(HTTPStatus.OK, {"files": files})
            except OverflowError as error:
                self.send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": str(error)})
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        self.send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_DELETE(self) -> None:
        prefix = "/api/images/"
        if not self.path.startswith(prefix):
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        if not self.require_auth(csrf=True):
            return
        relative = unquote(self.path[len(prefix):]).lstrip("/")
        candidate = (IMG_ROOT / relative).resolve()
        try:
            candidate.relative_to(IMG_ROOT)
        except ValueError:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "无效的文件路径"})
            return
        if candidate.suffix.lower() not in ALLOWED_EXTENSIONS or not candidate.is_file():
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "图片不存在"})
            return
        try:
            candidate.unlink()
            self.send_json(HTTPStatus.OK, {"ok": True})
        except OSError as error:
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"删除失败：{error}"})

    def save_uploads(self, uploads: list[tuple[str, bytes]], public_url: str) -> list[dict]:
        IMG_ROOT.mkdir(parents=True, exist_ok=True)
        now = time.localtime()
        target_dir = IMG_ROOT / f"{now.tm_year:04d}" / f"{now.tm_mon:02d}"
        target_dir.mkdir(parents=True, exist_ok=True)
        saved = []
        pending_usage = usage_bytes()
        prepared = []
        for original_name, data in uploads:
            if len(data) > MAX_BYTES:
                raise ValueError(f"单张图片超过 {human_bytes(MAX_BYTES)}：{original_name}")
            extension = Path(original_name).suffix.lower()
            if extension not in ALLOWED_EXTENSIONS or not valid_image(extension, data):
                raise ValueError(f"不是允许的图片文件：{original_name}")
            output_extension, output_data = self.process_image(extension, data)
            pending_usage += len(output_data)
            if pending_usage > CAPACITY_BYTES:
                raise ValueError(f"图片容量已达到上限（{human_bytes(CAPACITY_BYTES)}）")
            prepared.append((original_name, output_extension, output_data))

        for original_name, output_extension, output_data in prepared:
            filename = f"{uuid.uuid4().hex}{output_extension}"
            destination = target_dir / filename
            with destination.open("xb") as stream:
                stream.write(output_data)
            relative = destination.relative_to(IMG_ROOT).as_posix()
            url = f"{public_url}/{relative}"
            saved.append({"path": relative, "name": filename, "original": original_name, "url": url, "markdown": f"![图片]({url})", "size": len(output_data)})
        return saved

    def process_image(self, extension: str, data: bytes) -> tuple[str, bytes]:
        if extension not in {".jpg", ".jpeg", ".png"}:
            return extension, data
        cwebp = shutil.which("cwebp")
        if not cwebp:
            raise ValueError("服务器缺少 cwebp 工具")
        with tempfile.TemporaryDirectory(prefix="imgdrop-") as directory:
            source = Path(directory) / f"source{extension}"
            destination = Path(directory) / "output.webp"
            source.write_bytes(data)
            result = subprocess.run([cwebp, "-quiet", "-metadata", "none", "-q", "85", str(source), "-o", str(destination)], capture_output=True, text=True, timeout=60)
            if result.returncode != 0 or not destination.is_file():
                raise ValueError(f"图片转换失败：{(result.stderr or result.stdout).strip()}")
            return ".webp", destination.read_bytes()


def main() -> None:
    if not current_username() or not (INITIAL_PASSWORD_HASH or PASSWORD_FILE.is_file()) or not SESSION_SECRET:
        raise SystemExit("缺少登录用户名、密码哈希文件或 IMG_SESSION_SECRET")
    IMG_ROOT.mkdir(parents=True, exist_ok=True)
    bind = os.environ.get("IMG_BIND", "127.0.0.1")
    port = int(os.environ.get("IMG_PORT", "18080"))
    server = ThreadingHTTPServer((bind, port), Handler)
    print(f"ImgDrop listening on {bind}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()

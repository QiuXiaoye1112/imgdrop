from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
import uuid
from http.cookies import SimpleCookie
from pathlib import Path

from fastapi import HTTPException, Request, Response, status

from . import config


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _read(path: Path, fallback: str = "") -> str:
    try:
        return path.read_text(encoding="utf-8").strip() or fallback
    except OSError:
        return fallback


def current_username() -> str:
    value = _read(config.USERNAME_FILE, config.DEFAULT_LOGIN_USERNAME)
    return value if re.fullmatch(config.USERNAME_PATTERN, value or "") else config.DEFAULT_LOGIN_USERNAME


def current_password_hash() -> str:
    return _read(config.PASSWORD_FILE, config.INITIAL_PASSWORD_HASH)


def _atomic_write(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(value + "\n", encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(path)


def save_username(username: str) -> None:
    _atomic_write(config.USERNAME_FILE, username)


def _hash_password(password: str) -> str:
    iterations = 310000
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${_b64(salt)}${_b64(digest)}"


def save_password(password: str) -> None:
    _atomic_write(config.PASSWORD_FILE, _hash_password(password))


def verify_password(password: str, encoded: str | None = None) -> bool:
    try:
        scheme, iterations, salt, expected = (encoded or current_password_hash()).split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), _unb64(salt), int(iterations))
        return hmac.compare_digest(actual, _unb64(expected))
    except (TypeError, ValueError):
        return False


def password_version() -> str:
    return hashlib.sha256(current_password_hash().encode()).hexdigest()[:24]


def _secret() -> bytes:
    return config.SESSION_SECRET.encode()


def new_session(username: str) -> str:
    expires = int(time.time()) + config.SESSION_TTL
    payload = f"{username}|{expires}|{password_version()}|{secrets.token_urlsafe(24)}".encode()
    signature = hmac.new(_secret(), payload, hashlib.sha256).digest()
    return f"{_b64(payload)}.{_b64(signature)}"


def session_username(token: str | None) -> str | None:
    if not token or "." not in token or not config.SESSION_SECRET:
        return None
    payload_part, signature_part = token.split(".", 1)
    try:
        payload = _unb64(payload_part)
        expected = hmac.new(_secret(), payload, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _unb64(signature_part)):
            return None
        username, expires, version, _ = payload.decode().split("|", 3)
        if int(expires) < int(time.time()):
            return None
        if not hmac.compare_digest(username, current_username()):
            return None
        if not hmac.compare_digest(version, password_version()):
            return None
        return username
    except (ValueError, UnicodeDecodeError):
        return None


def csrf_token(session: str) -> str:
    return _b64(hmac.new(_secret(), f"csrf:{session}".encode(), hashlib.sha256).digest())


def cookie_token(request: Request) -> str | None:
    return request.cookies.get("imgdrop_session")


def require_auth(request: Request, csrf: bool = False) -> tuple[str, str]:
    token = cookie_token(request)
    username = session_username(token)
    if not token or not username:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="请先登录")
    if csrf and not hmac.compare_digest(request.headers.get("X-CSRF-Token", ""), csrf_token(token)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无效的请求令牌")
    return username, token


def request_is_https(request: Request) -> bool:
    if config.TRUST_PROXY:
        forwarded = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
        if forwarded in {"http", "https"}:
            return forwarded == "https"
    return request.url.scheme == "https"


def cookie_secure(request: Request) -> bool:
    if config.COOKIE_SECURE in {"1", "true", "yes", "on"}:
        return True
    if config.COOKIE_SECURE in {"0", "false", "no", "off"}:
        return False
    return request_is_https(request)


def set_session_cookie(response: Response, request: Request, token: str, max_age: int | None = None) -> None:
    response.set_cookie(
        "imgdrop_session",
        token,
        max_age=config.SESSION_TTL if max_age is None else max_age,
        httponly=True,
        secure=cookie_secure(request),
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response, request: Request) -> None:
    response.delete_cookie("imgdrop_session", path="/", secure=cookie_secure(request), httponly=True, samesite="lax")

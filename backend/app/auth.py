"""本地单用户认证：owner token（OS keyring）+ 一次性 nonce 换浏览器会话。"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Protocol

from fastapi import Request

from backend.app.config import Settings
from backend.app.errors import Forbidden, Unauthorized

SESSION_COOKIE = "ecom_session"
CSRF_COOKIE = "ecom_csrf"
CSRF_HEADER = "X-CSRF-Token"


class TokenStore(Protocol):
    def get_or_create(self) -> str: ...
    def get(self) -> str | None: ...


class KeyringTokenStore:
    """正式运行：owner token 只存 OS 安全存储（Windows Credential Manager）。"""

    def __init__(self, service: str) -> None:
        self.service = service
        self.username = "owner-token"

    def _keyring(self):
        import keyring

        return keyring

    def get(self) -> str | None:
        return self._keyring().get_password(self.service, self.username)

    def get_or_create(self) -> str:
        existing = self.get()
        if existing:
            return existing
        token = secrets.token_urlsafe(48)
        self._keyring().set_password(self.service, self.username, token)
        return token


class StaticTokenStore:
    """测试/CI 专用：token 由显式配置提供，不持久化到磁盘。"""

    def __init__(self, token: str) -> None:
        self._token = token

    def get(self) -> str | None:
        return self._token

    def get_or_create(self) -> str:
        return self._token


def build_token_store(settings: Settings) -> TokenStore:
    if settings.owner_token:
        if not settings.test_mode:
            raise RuntimeError("owner_token requires ECOM_TEST_MODE=1")
        return StaticTokenStore(settings.owner_token)
    return KeyringTokenStore(settings.keyring_service)


def constant_time_equals(a: str, b: str) -> bool:
    return secrets.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


@dataclass(frozen=True)
class AuthContext:
    actor: str
    channel: str  # web | cli | mcp | scheduler | admin
    via: str  # bearer | cookie

    @property
    def is_cookie(self) -> bool:
        return self.via == "cookie"


class SessionStore:
    """进程内会话（单 worker 本地应用）。重启后需重新打开浏览器，不影响业务数据。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._nonces: dict[str, float] = {}
        self._sessions: dict[str, tuple[float, str]] = {}

    def issue_nonce(self, ttl_seconds: int) -> str:
        nonce = secrets.token_urlsafe(32)
        with self._lock:
            self._nonces[nonce] = time.time() + ttl_seconds
        return nonce

    def consume_nonce(self, nonce: str) -> str | None:
        """一次性消费；返回新会话 cookie 值，失败 None。"""
        with self._lock:
            expiry = self._nonces.pop(nonce, None)
            if expiry is None or expiry < time.time():
                return None
            session_id = secrets.token_urlsafe(32)
            self._sessions[session_id] = (time.time(), secrets.token_urlsafe(24))
            return session_id

    def get_session(self, session_id: str | None, ttl_seconds: int) -> tuple[bool, str]:
        if not session_id:
            return False, ""
        with self._lock:
            entry = self._sessions.get(session_id)
            if entry is None:
                return False, ""
            created, csrf = entry
            if time.time() - created > ttl_seconds:
                self._sessions.pop(session_id, None)
                return False, ""
            return True, csrf

    def drop_session(self, session_id: str | None) -> None:
        if not session_id:
            return
        with self._lock:
            self._sessions.pop(session_id, None)

    def clear(self) -> None:
        with self._lock:
            self._nonces.clear()
            self._sessions.clear()


class AuthService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.token_store = build_token_store(settings)
        self.sessions = SessionStore()

    def owner_token(self) -> str:
        return self.token_store.get_or_create()

    def authenticate(self, request: Request) -> AuthContext:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
            if constant_time_equals(token, self.owner_token()):
                return AuthContext(actor="owner", channel=_channel_from_request(request), via="bearer")
            raise Unauthorized("Bearer token 无效")
        cookie = request.cookies.get(SESSION_COOKIE)
        ok, _csrf = self.sessions.get_session(cookie, self.settings.session_ttl_seconds)
        if not ok:
            raise Unauthorized()
        return AuthContext(actor="owner", channel="web", via="cookie")

    def check_csrf(self, request: Request, ctx: AuthContext) -> None:
        if not ctx.is_cookie:
            return
        if request.method in {"GET", "HEAD", "OPTIONS"}:
            return
        cookie = request.cookies.get(SESSION_COOKIE)
        _ok, csrf = self.sessions.get_session(cookie, self.settings.session_ttl_seconds)
        supplied = request.headers.get(CSRF_HEADER, "")
        if not supplied or not constant_time_equals(supplied, csrf):
            raise Forbidden("CSRF_TOKEN_INVALID", "请求缺少有效 CSRF 令牌")


def _channel_from_request(request: Request) -> str:
    value = request.headers.get("x-ecom-channel", "cli").lower()
    return value if value in {"web", "cli", "mcp", "scheduler", "admin"} else "cli"


def request_is_loopback(request: Request) -> bool:
    host = (request.headers.get("host") or "").split(":")[0].strip("[]")
    client = request.client.host if request.client else ""
    return host in {"127.0.0.1", "localhost", "::1"} and client in {"127.0.0.1", "::1", "testclient"}


def allowed_origins(settings: Settings) -> set[str]:
    port = settings.port
    return {
        f"http://127.0.0.1:{port}",
        f"http://localhost:{port}",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:4173",
        "http://localhost:4173",
    }


def origin_allowed(request: Request, settings: Settings) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    return origin in allowed_origins(settings)


def auth_dependency(request: Request) -> AuthContext:
    app_state = request.app.state
    service: AuthService = app_state.auth
    ctx = service.authenticate(request)
    service.check_csrf(request, ctx)
    if not origin_allowed(request, app_state.settings):
        raise Forbidden("ORIGIN_NOT_ALLOWED", "请求来源不被允许")
    return ctx


def get_auth_service(request: Request) -> AuthService:
    return request.app.state.auth


def issue_launch(app_state: Any) -> dict[str, Any]:
    settings: Settings = app_state.settings
    auth: AuthService = app_state.auth
    nonce = auth.sessions.issue_nonce(settings.nonce_ttl_seconds)
    return {
        "nonce": nonce,
        "expires_in": settings.nonce_ttl_seconds,
        "url": f"http://127.0.0.1:{settings.port}/#nonce={nonce}",
    }

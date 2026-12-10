"""认证会话：CLI 生成一次性 nonce → 浏览器换取 HttpOnly 会话 cookie。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.app.api.deps import get_auth
from backend.app.api.envelope import success
from backend.app.auth import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    AuthContext,
    AuthService,
    constant_time_equals,
    get_auth_service,
    issue_launch,
)
from backend.app.errors import BadRequest, Unauthorized

router = APIRouter(prefix="/session", tags=["session"])


class NonceRequest(BaseModel):
    nonce: str = Field(min_length=8, max_length=128)


@router.post("/launch")
async def launch(request: Request, auth: AuthService = Depends(get_auth_service)):
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise Unauthorized("launch 需要 Bearer token")
    token = header[7:].strip()
    if not constant_time_equals(token, auth.owner_token()):
        raise Unauthorized("Bearer token 无效")
    return success(issue_launch(request.app.state))


@router.post("/exchange")
async def exchange(payload: NonceRequest, request: Request, auth: AuthService = Depends(get_auth_service)):
    session_id = auth.sessions.consume_nonce(payload.nonce)
    if session_id is None:
        raise BadRequest("NONCE_INVALID", "nonce 无效、已使用或已过期")
    ok, csrf = auth.sessions.get_session(session_id, request.app.state.settings.session_ttl_seconds)
    if not ok:
        raise BadRequest("NONCE_INVALID", "会话创建失败")
    response = success({"csrf_token": csrf, "expires_in": request.app.state.settings.session_ttl_seconds})
    secure = False  # 本地 http loopback
    response.set_cookie(
        SESSION_COOKIE,
        session_id,
        max_age=request.app.state.settings.session_ttl_seconds,
        httponly=True,
        samesite="strict",
        secure=secure,
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        max_age=request.app.state.settings.session_ttl_seconds,
        httponly=False,
        samesite="strict",
        secure=secure,
        path="/",
    )
    return response


@router.post("/logout")
async def logout(request: Request, auth: AuthService = Depends(get_auth_service)):
    auth.sessions.drop_session(request.cookies.get(SESSION_COOKIE))
    response = success({"logged_out": True})
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return response


@router.get("/me")
async def me(ctx: AuthContext = Depends(get_auth)):
    return success({"actor": ctx.actor, "channel": ctx.channel, "via": ctx.via})

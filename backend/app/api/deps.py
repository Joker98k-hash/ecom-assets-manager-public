"""FastAPI 依赖：数据库会话、认证上下文、分页参数、幂等键。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import Header, Query, Request
from sqlalchemy.orm import Session

from backend.app.auth import AuthContext, auth_dependency
from backend.app.config import Settings
from backend.app.db.session import Database


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_database(request: Request) -> Database:
    return request.app.state.db


def get_db(request: Request) -> Iterator[Session]:
    db: Database = request.app.state.db
    session = db.session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_auth(request: Request) -> AuthContext:
    return auth_dependency(request)


@dataclass(frozen=True)
class PageParams:
    offset: int
    limit: int


def pagination(
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
) -> PageParams:
    return PageParams(offset=offset, limit=limit)


def idempotency_key(
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> str | None:
    if idempotency_key is not None and (len(idempotency_key) < 8 or len(idempotency_key) > 128):
        from backend.app.errors import BadRequest

        raise BadRequest("BAD_IDEMPOTENCY_KEY", "Idempotency-Key 长度需在 8-128 之间")
    return idempotency_key

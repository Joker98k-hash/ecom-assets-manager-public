"""健康检查（未认证，仅脱敏存活信息）。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from backend.app.api.envelope import success
from backend.app.db.session import utcnow

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(request: Request):
    db_ok = True
    try:
        from sqlalchemy import text

        with request.app.state.db.read_session() as session:
            session.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    return success(
        {
            "status": "ok" if db_ok else "degraded",
            "db": "ok" if db_ok else "error",
            "checked_at": utcnow(),
        }
    )

"""回收站 API（恢复统一走 /operations 预演/提交）。"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import paginated, success
from backend.app.auth import AuthContext
from backend.app.domain.trash.service import list_trash, purge_trash_entries

router = APIRouter(prefix="/trash", tags=["trash"])


@router.get("")
async def trash(
    entity_type: str | None = Query(default=None),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    items, total = list_trash(session, entity_type=entity_type, offset=offset, limit=limit)
    return success(paginated(items, total, offset, limit))


@router.post("/purge")
async def purge(
    payload: dict = Body(...),
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    """永久清理回收站中的组内图片与 A+ 模块（素材请走 /assets/purge）。"""
    entries = payload.get("entries")
    if not isinstance(entries, list) or not entries:
        from backend.app.errors import BadRequest

        raise BadRequest("INVALID_PAYLOAD", "entries 必须是非空数组")
    data = purge_trash_entries(session, entries=entries, actor=ctx.actor, channel=ctx.channel)
    session.commit()
    return success(data)

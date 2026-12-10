"""操作审计摘要查询。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import json_loads, paginated, success
from backend.app.auth import AuthContext
from backend.app.db.models import AuditLog

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("")
async def list_audit(
    operation: str | None = Query(default=None),
    actor: str | None = Query(default=None),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    stmt = select(AuditLog)
    count_stmt = select(func.count()).select_from(AuditLog)
    if operation:
        stmt = stmt.where(AuditLog.operation.like(f"{operation}%"))
        count_stmt = count_stmt.where(AuditLog.operation.like(f"{operation}%"))
    if actor:
        stmt = stmt.where(AuditLog.actor == actor)
        count_stmt = count_stmt.where(AuditLog.actor == actor)
    total = session.execute(count_stmt).scalar_one()
    rows = session.execute(
        stmt.order_by(AuditLog.created_at.desc(), AuditLog.id).offset(offset).limit(limit)
    ).scalars().all()
    items = [
        {
            "id": row.id,
            "actor": row.actor,
            "channel": row.channel,
            "request_id": row.request_id,
            "operation": row.operation,
            "target": json_loads(row.target_json, {}),
            "change": json_loads(row.change_summary_json, {}),
            "outcome": row.outcome,
            "created_at": row.created_at,
        }
        for row in rows
    ]
    return success(paginated(items, int(total), offset, limit))

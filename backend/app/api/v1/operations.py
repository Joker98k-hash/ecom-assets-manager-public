"""预演/提交通用入口：所有写操作共用统一计划与幂等。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import success
from backend.app.auth import AuthContext
from backend.app.domain import operations as _operations_registry  # noqa: F401 - 注册所有域操作
from backend.app.domain.common import run_idempotent
from backend.app.domain.plans import commit_plan, preview_operation

router = APIRouter(prefix="/operations", tags=["operations"])


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: str = Field(min_length=3, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)


class CommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: bool = False


@router.post("/preview")
async def preview(
    body: PreviewRequest,
    request: Request,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
    idem: str | None = Header(default=None, alias="Idempotency-Key"),
):
    ttl = request.app.state.settings.plan_ttl_seconds

    def _run() -> dict[str, Any]:
        return preview_operation(
            session,
            actor=ctx.actor,
            channel=ctx.channel,
            operation=body.operation,
            payload=body.payload,
            ttl_seconds=ttl,
        )

    data, replayed = run_idempotent(
        session,
        actor=ctx.actor,
        operation=f"preview:{body.operation}",
        key=idem,
        payload=body.model_dump(),
        fn=_run,
    )
    return success({"replayed": replayed, **data})


@router.post("/{plan_id}/commit")
async def commit(
    plan_id: str,
    body: CommitRequest,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    result = commit_plan(
        session,
        plan_id=plan_id,
        actor=ctx.actor,
        channel=ctx.channel,
        confirm=body.confirm,
    )
    return success(result)

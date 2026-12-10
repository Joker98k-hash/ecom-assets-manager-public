"""标签 API：创建/查询；改名/合并/删除与批量打标统一走 /operations 预演/提交。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import success
from backend.app.auth import AuthContext
from backend.app.domain.tags.service import create_tag, list_tags

router = APIRouter(prefix="/tags", tags=["tags"])


@router.get("")
async def tags(
    q: str | None = Query(default=None),
    limit: int = Query(500, ge=1, le=1000),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    return success({"items": list_tags(session, q=q, limit=limit)})


class TagCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=60)
    color: str | None = Field(default=None, max_length=20)


@router.post("", status_code=201)
async def create(
    body: TagCreate,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    return success(create_tag(session, name=body.name, color=body.color, actor=ctx.actor, channel=ctx.channel))

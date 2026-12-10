"""使用场景 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import success
from backend.app.auth import AuthContext
from backend.app.domain.scenes.service import create_scene, list_scenes, rename_scene

router = APIRouter(prefix="/scenes", tags=["scenes"])


@router.get("")
async def scenes(
    sku_id: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(200, ge=1, le=500),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    return success({"items": list_scenes(session, sku_id=sku_id, q=q, limit=limit)})


class SceneCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku_id: str
    name: str = Field(min_length=1, max_length=120)
    note: str | None = None
    sort_order: int | None = Field(default=None, ge=0)


@router.post("", status_code=201)
async def create(
    body: SceneCreate,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    data = create_scene(
        session,
        sku_id=body.sku_id,
        name=body.name,
        note=body.note or "",
        sort_order=body.sort_order,
        actor=ctx.actor,
        channel=ctx.channel,
    )
    return success(data)


class SceneRename(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)


@router.patch("/{scene_id}")
async def rename(
    scene_id: str,
    body: SceneRename,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    return success(rename_scene(session, scene_id=scene_id, name=body.name, actor=ctx.actor, channel=ctx.channel))

"""素材组（轻量图片组合）API：只读查询与创建；写操作统一走 /operations 预演/提交。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import paginated, success
from backend.app.auth import AuthContext
from backend.app.db.models import ImageSet
from backend.app.domain.asset_sets.service import (
    create_set,
    get_set_detail,
    list_sets,
)
from backend.app.domain.common import audit, bump_revision, check_revision
from backend.app.errors import NotFound

router = APIRouter(prefix="/image-sets", tags=["image-sets"])


@router.get("")
async def sets(
    category_id: str | None = Query(default=None),
    sku_id: str | None = Query(default=None),
    scene: str | None = Query(default=None),
    scene_id: str | None = Query(default=None),
    asin: str | None = Query(default=None),
    asin_state: str | None = Query(default=None),
    tag_ids: str | None = Query(default=None, description="逗号分隔的标签 ID"),
    tag_mode: str = Query(default="any", pattern="^(any|all)$"),
    type: str | None = Query(default=None),
    q: str | None = Query(default=None),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    tags = [item for item in (tag_ids or "").split(",") if item.strip()]
    items, total = list_sets(
        session,
        category_id=category_id,
        sku_id=sku_id,
        scene=scene,
        scene_id=scene_id,
        asin=asin,
        asin_state=asin_state,
        tag_ids=tags,
        tag_mode=tag_mode,
        item_type=type,
        q=q,
        offset=offset,
        limit=limit,
    )
    return success(paginated(items, total, offset, limit))


@router.get("/{set_id}")
async def set_detail(
    set_id: str,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    return success(get_set_detail(session, set_id))


class SetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scene_id: str
    optional_label: str | None = Field(default=None, max_length=120)


@router.post("", status_code=201)
async def create(
    body: SetCreate,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    data = create_set(
        session,
        scene_id=body.scene_id,
        optional_label=body.optional_label,
        actor=ctx.actor,
        channel=ctx.channel,
    )
    return success(data)


class SetPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    optional_label: str | None = Field(default=None, max_length=120)
    expected_revision: int | None = Field(default=None, ge=1)


@router.patch("/{set_id}")
async def patch_set(
    set_id: str,
    body: SetPatch,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    image_set = session.get(ImageSet, set_id)
    if image_set is None:
        raise NotFound("SET_NOT_FOUND", "素材组不存在", set_id=set_id)
    check_revision(image_set, body.expected_revision, what="素材组")
    before = image_set.optional_label
    image_set.optional_label = (body.optional_label or "").strip() or None
    bump_revision(image_set)
    audit(
        session,
        actor=ctx.actor,
        channel=ctx.channel,
        operation="asset_set.patch",
        target={"set_id": set_id},
        change={"optional_label": {"before": before, "after": image_set.optional_label}},
    )
    return success(get_set_detail(session, set_id))

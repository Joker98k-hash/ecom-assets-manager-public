"""使用场景服务。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.db.models import ImageSet, Product, Scene
from backend.app.db.session import utcnow
from backend.app.domain.common import audit, commit_now, display_name, new_id, normalize_key
from backend.app.domain.products.service import escape_like, get_product_or_404, scene_to_dict
from backend.app.errors import BadRequest, NotFound


def list_scenes(
    session: Session,
    *,
    sku_id: str | None = None,
    q: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    stmt = (
        select(Scene, func.count(ImageSet.id))
        .outerjoin(ImageSet, ImageSet.scene_id == Scene.id)
        .group_by(Scene.id)
        .order_by(Scene.sort_order, Scene.name)
        .limit(limit)
    )
    if sku_id:
        stmt = stmt.where(Scene.sku_id == sku_id)
    term = (q or "").strip()
    if term:
        stmt = stmt.where(Scene.name.like(f"%{escape_like(term)}%", escape="\\"))
    rows = session.execute(stmt).all()
    return [scene_to_dict(scene, set_count=int(count)) for scene, count in rows]


def get_scene_or_404(session: Session, scene_id: str) -> Scene:
    scene = session.get(Scene, scene_id)
    if scene is None:
        raise NotFound("SCENE_NOT_FOUND", "使用场景不存在", scene_id=scene_id)
    return scene


def create_scene(
    session: Session,
    *,
    sku_id: str,
    name: str,
    note: str = "",
    sort_order: int | None = None,
    actor: str,
    channel: str,
) -> dict[str, Any]:
    get_product_or_404(session, sku_id)
    display = display_name(name)
    key = normalize_key(display)
    existing = session.execute(
        select(Scene).where(Scene.sku_id == sku_id, Scene.name_key == key)
    ).scalar_one_or_none()
    if existing is not None:
        return {**scene_to_dict(existing, set_count=_set_count(session, existing.id)), "reused": True}
    now = utcnow()
    if sort_order is None:
        max_order = session.execute(
            select(func.max(Scene.sort_order)).where(Scene.sku_id == sku_id)
        ).scalar()
        sort_order = int(max_order or 0) + 1
    scene = Scene(
        id=new_id(),
        sku_id=sku_id,
        name=display,
        name_key=key,
        note=str(note or "").strip(),
        sort_order=sort_order,
        created_at=now,
        updated_at=now,
    )
    session.add(scene)
    session.flush()
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="scene.create",
        target={"scene_id": scene.id, "sku_id": sku_id},
        change={"name": display},
    )
    commit_now(session)
    return {**scene_to_dict(scene, set_count=0), "reused": False}


def _set_count(session: Session, scene_id: str) -> int:
    return int(
        session.execute(select(func.count()).select_from(ImageSet).where(ImageSet.scene_id == scene_id)).scalar_one()
    )


def rename_scene(session: Session, *, scene_id: str, name: str, actor: str, channel: str) -> dict[str, Any]:
    scene = get_scene_or_404(session, scene_id)
    display = display_name(name)
    key = normalize_key(display)
    duplicated = session.execute(
        select(Scene).where(Scene.sku_id == scene.sku_id, Scene.name_key == key, Scene.id != scene_id)
    ).scalar_one_or_none()
    if duplicated is not None:
        raise BadRequest("DUPLICATE_SCENE", "同一 SKU 下场景名称已存在", scene_id=duplicated.id)
    old = scene.name
    scene.name = display
    scene.name_key = key
    scene.updated_at = utcnow()
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="scene.rename",
        target={"scene_id": scene.id},
        change={"old": old, "new": display},
    )
    commit_now(session)
    return scene_to_dict(scene, set_count=_set_count(session, scene.id))


def scene_product(session: Session, scene: Scene) -> Product:
    product = session.get(Product, scene.sku_id)
    if product is None:  # pragma: no cover - 外键保证
        raise NotFound("SKU_NOT_FOUND", "场景关联的产品不存在", sku_id=scene.sku_id)
    return product

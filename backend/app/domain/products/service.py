"""产品主数据服务：品类、SKU 记录查询/编辑、改名。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.orm import Session

from backend.app.db.models import (
    ApModule,
    Asset,
    Category,
    ImageSet,
    ImageSetAsin,
    ImageSetItem,
    ImportBatchRow,
    Product,
    Scene,
    SourceRecord,
    SyncConflict,
)
from backend.app.domain.common import (
    audit,
    bump_revision,
    check_revision,
    commit_now,
    display_name,
    find_or_create_category,
    normalize_sku,
)
from backend.app.errors import BadRequest, Conflict, NotFound


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def category_to_dict(category: Category, product_count: int = 0) -> dict[str, Any]:
    return {
        "id": category.id,
        "name": category.name,
        "sort_order": category.sort_order,
        "product_count": product_count,
    }


def list_categories(session: Session, *, q: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    stmt = (
        select(Category, func.count(Product.id))
        .outerjoin(Product, Product.category_id == Category.id)
        .group_by(Category.id)
        .order_by(Category.sort_order, Category.name)
        .limit(limit)
    )
    if q and q.strip():
        like = f"%{escape_like(q.strip())}%"
        stmt = stmt.where(Category.name.like(like, escape="\\"))
    rows = session.execute(stmt).all()
    return [category_to_dict(category, int(count)) for category, count in rows]


def product_to_dict(product: Product, category: Category | None = None) -> dict[str, Any]:
    return {
        "id": product.id,
        "sku_code": product.sku_code,
        "product_name": product.product_name,
        "category_id": product.category_id,
        "category_name": category.name if category else None,
        "spec": product.spec,
        "note": product.note,
        "cover_asset_id": product.cover_asset_id,
        "revision": product.revision,
        "created_at": product.created_at,
        "updated_at": product.updated_at,
    }


def list_products(
    session: Session,
    *,
    category_id: str | None = None,
    q: str | None = None,
    offset: int = 0,
    limit: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    stmt = select(Product, Category).join(Category, Category.id == Product.category_id)
    count_stmt = select(func.count()).select_from(Product)
    filters = []
    if category_id:
        filters.append(Product.category_id == category_id)
    term = (q or "").strip()
    escaped = escape_like(term)
    order = None
    if term:
        like = f"%{escaped}%"
        prefix = f"{escaped}%"
        filters.append(
            or_(
                Product.sku_code == term,
                Product.sku_code.like(prefix, escape="\\"),
                Product.sku_code.like(like, escape="\\"),
                Product.product_name.like(like, escape="\\"),
            )
        )
        order = case(
            (Product.sku_code == term, 0),
            (Product.sku_code.like(prefix, escape="\\"), 1),
            else_=2,
        )
    for item in filters:
        stmt = stmt.where(item)
        count_stmt = count_stmt.where(item)
    total = session.execute(count_stmt).scalar_one()
    stmt = stmt.order_by(order, Product.sku_code) if order is not None else stmt.order_by(Product.sku_code)
    rows = session.execute(stmt.offset(offset).limit(limit)).all()
    return [product_to_dict(product, category) for product, category in rows], int(total)


def get_product_or_404(session: Session, sku_id: str) -> Product:
    product = session.get(Product, sku_id)
    if product is None:
        raise NotFound("SKU_NOT_FOUND", "产品/SKU 记录不存在", sku_id=sku_id)
    return product


def product_detail(session: Session, sku_id: str) -> dict[str, Any]:
    product = get_product_or_404(session, sku_id)
    category = session.get(Category, product.category_id)
    scene_ids = session.execute(select(Scene.id).where(Scene.sku_id == sku_id)).scalars().all()
    set_count = 0
    asset_count = 0
    asin_count = 0
    if scene_ids:
        set_ids = session.execute(select(ImageSet.id).where(ImageSet.scene_id.in_(scene_ids))).scalars().all()
        set_count = len(set_ids)
        if set_ids:
            asset_count = session.execute(
                select(func.count(func.distinct(ImageSetItem.asset_id))).where(
                    ImageSetItem.image_set_id.in_(set_ids), ImageSetItem.removed_at.is_(None)
                )
            ).scalar_one()
            asin_count = session.execute(
                select(func.count(func.distinct(ImageSetAsin.asin))).where(
                    ImageSetAsin.image_set_id.in_(set_ids)
                )
            ).scalar_one()
    data = product_to_dict(product, category)
    data["scenes"] = [scene_to_dict(scene) for scene in session.execute(
        select(Scene).where(Scene.sku_id == sku_id).order_by(Scene.sort_order, Scene.name)
    ).scalars()]
    data["stats"] = {
        "scenes": len(scene_ids),
        "image_sets": int(set_count),
        "assets": int(asset_count),
        "asins": int(asin_count),
    }
    return data


def scene_to_dict(scene: Scene, *, set_count: int = 0) -> dict[str, Any]:
    return {
        "id": scene.id,
        "sku_id": scene.sku_id,
        "name": scene.name,
        "note": scene.note,
        "sort_order": scene.sort_order,
        "set_count": set_count,
        "created_at": scene.created_at,
        "updated_at": scene.updated_at,
    }


def update_product(
    session: Session,
    *,
    sku_id: str,
    payload: dict[str, Any],
    expected_revision: int | None,
    actor: str,
    channel: str,
) -> dict[str, Any]:
    product = get_product_or_404(session, sku_id)
    check_revision(product, expected_revision, what="产品资料")
    before = product_to_dict(product, session.get(Category, product.category_id))
    if payload.get("category"):
        category = find_or_create_category(session, display_name(payload["category"]))
        product.category_id = category.id
    if payload.get("category_id"):
        category = session.get(Category, payload["category_id"])
        if category is None:
            raise NotFound("CATEGORY_NOT_FOUND", "品类不存在", category_id=payload["category_id"])
        product.category_id = category.id
    if "product_name" in payload:
        name = display_name(payload["product_name"])
        product.product_name = name
    if "spec" in payload:
        product.spec = str(payload["spec"] or "").strip()
    if "note" in payload:
        product.note = str(payload["note"] or "").strip()
    if payload.get("sku_code"):
        new_sku = normalize_sku(payload["sku_code"])
        if new_sku != product.sku_code:
            raise Conflict("SKU_RENAME_REQUIRES_PLAN", "改号必须使用 product.rename_sku 预演确认")
    bump_revision(product)
    after = product_to_dict(product, session.get(Category, product.category_id))
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="product.update",
        target={"sku_id": sku_id},
        change={"before": before, "after": after},
    )
    commit_now(session)
    return after


def rename_sku(
    session: Session, *, sku_id: str, new_sku_code: str, actor: str, channel: str
) -> dict[str, Any]:
    product = get_product_or_404(session, sku_id)
    new_sku = normalize_sku(new_sku_code)
    if new_sku == product.sku_code:
        return {"sku_id": product.id, "sku_code": product.sku_code, "changed": False}
    existing = session.execute(select(Product).where(Product.sku_code == new_sku)).scalar_one_or_none()
    if existing is not None:
        raise Conflict("DUPLICATE_SKU", "目标 SKU 已被其他产品使用", sku_code=new_sku)
    old = product.sku_code
    product.sku_code = new_sku
    bump_revision(product)
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="product.rename_sku",
        target={"sku_id": sku_id},
        change={"old_sku": old, "new_sku": new_sku},
    )
    commit_now(session)
    return {"sku_id": product.id, "sku_code": product.sku_code, "old_sku": old, "changed": True}


def _deletion_scope(session: Session, product: Product) -> tuple[list[Scene], list[dict[str, Any]]]:
    scenes = list(session.scalars(select(Scene).where(Scene.sku_id == product.id).order_by(Scene.id)))
    set_count = session.scalar(
        select(func.count())
        .select_from(ImageSet)
        .join(Scene, ImageSet.scene_id == Scene.id)
        .where(Scene.sku_id == product.id)
    )
    conflicts: list[dict[str, Any]] = []
    if set_count:
        conflicts.append({
            "code": "PRODUCT_HAS_IMAGE_SETS",
            "message": f"该产品有 {set_count} 个素材组。请先在工作台处理这些素材组，再删除产品。",
        })
    source = session.scalar(select(SourceRecord.sku_id).where(SourceRecord.sku_id == product.id).limit(1))
    sync_conflict = session.scalar(select(SyncConflict.id).where(SyncConflict.sku_id == product.id).limit(1))
    if source or sync_conflict:
        conflicts.append({"code": "PRODUCT_LINKED_TO_SOURCE", "message": "该产品仍有关联的同步记录。"})
    return scenes, conflicts


def preview_delete_product(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    sku_id = payload.get("sku_id")
    if not isinstance(sku_id, str) or not sku_id:
        raise BadRequest("BAD_REQUEST", "sku_id 必填")
    product = get_product_or_404(session, sku_id)
    revision = payload.get("expected_revision")
    if revision is not None and (type(revision) is not int or revision < 1):
        raise BadRequest("BAD_REQUEST", "expected_revision 必须为正整数")
    check_revision(product, revision, what="产品资料")
    scenes, conflicts = _deletion_scope(session, product)
    can_apply = not conflicts
    if can_apply:
        empty_scenes = f"和 {len(scenes)} 个空场景" if scenes else ""
        conflicts.append({
            "code": "PRODUCT_DELETE_WARNING",
            "severity": "warning",
            "message": f"将删除「{product.product_name}」{empty_scenes}。原图保留，产品资料可重新导入。",
        })
    return {
        "can_apply": can_apply,
        "changes": int(can_apply),
        "conflicts": conflicts,
        "_preconditions": {"sku_id": sku_id, "revision": product.revision, "scene_ids": [scene.id for scene in scenes]},
    }


def apply_delete_product(
    session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str
) -> dict[str, Any]:
    product = get_product_or_404(session, payload["sku_id"])
    check_revision(product, preconditions["revision"], what="产品资料")
    scenes, conflicts = _deletion_scope(session, product)
    if conflicts:
        raise Conflict(conflicts[0]["code"], conflicts[0]["message"])
    if [scene.id for scene in scenes] != preconditions["scene_ids"]:
        raise Conflict("PRODUCT_SCENES_CHANGED", "产品场景已变更，请重新核对删除范围。")

    # 保留导入记录的原始数据及变更快照。旧预览尝试更新时会报告 IMPORT_STALE。
    session.execute(
        update(ImportBatchRow).where(ImportBatchRow.matched_sku_id == product.id).values(matched_sku_id=None)
    )
    for scene in scenes:
        session.delete(scene)
    session.flush()
    result = {"sku_id": product.id, "sku_code": product.sku_code, "product_name": product.product_name,
              "deleted_scenes": len(scenes)}
    session.delete(product)
    session.flush()
    return result


def count_products(session: Session) -> int:
    return int(session.execute(select(func.count()).select_from(Product)).scalar_one())


def count_categories(session: Session) -> int:
    return int(session.execute(select(func.count()).select_from(Category)).scalar_one())


def set_cover(session: Session, sku_id: str, asset_id: str | None, actor: str, channel: str) -> dict[str, Any]:
    product = get_product_or_404(session, sku_id)
    if asset_id is not None:
        asset = session.get(Asset, asset_id)
        if asset is None:
            raise NotFound("ASSET_NOT_FOUND", "素材不存在", asset_id=asset_id)
        if asset.status == "trash":
            raise Conflict("TARGET_TRASHED", "不能把回收站素材设为封面")
    product.cover_asset_id = asset_id
    bump_revision(product)
    audit(session, actor=actor, channel=channel, operation="product.set_cover",
          target={"sku_id": sku_id}, change={"cover_asset_id": asset_id})
    return {"sku_id": product.id, "cover_asset_id": asset_id}


def _unused(*_args: Any) -> None:  # pragma: no cover
    _ = (ApModule,)

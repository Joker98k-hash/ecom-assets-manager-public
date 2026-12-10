"""组合筛选候选与全库素材检索（同一有效使用关系内匹配）。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session

from backend.app.db.models import (
    Asset,
    AssetAlias,
    AssetTag,
    Category,
    ImageSet,
    ImageSetAsin,
    ImageSetItem,
    Product,
    Scene,
    Tag,
)
from backend.app.domain.asset_sets.service import asset_summary
from backend.app.errors import BadRequest

ITEM_TYPES = {"main", "extra", "other", "ap"}


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _asset_relation_exists(
    *,
    asset_id_column,
    category_id: str | None = None,
    sku_id: str | None = None,
    scene_id: str | None = None,
    scene_name: str | None = None,
    asin: str | None = None,
    asin_state: str | None = None,
    item_type: str | None = None,
):
    """构造 EXISTS(item→set→scene→product)，ASIN/类型条件必须落在同一素材组/同一图片上。"""
    item = ImageSetItem
    image_set = ImageSet
    scene = Scene
    product = Product
    conditions = [item.asset_id == asset_id_column, item.removed_at.is_(None)]
    if item_type:
        conditions.append(item.type == item_type)
    if category_id:
        conditions.append(product.category_id == category_id)
    if sku_id:
        conditions.append(scene.sku_id == sku_id)
    if scene_id:
        conditions.append(scene.id == scene_id)
    elif scene_name and scene_name.strip():
        term = scene_name.strip()
        conditions.append(
            or_(scene.id == term, scene.name.like(f"%{escape_like(term)}%", escape="\\"))
        )
    if asin:
        conditions.append(
            exists().where(
                and_(ImageSetAsin.image_set_id == image_set.id, ImageSetAsin.asin == asin)
            )
        )
    if asin_state == "unassigned":
        conditions.append(~exists().where(ImageSetAsin.image_set_id == image_set.id))
    elif asin_state == "assigned":
        conditions.append(exists().where(ImageSetAsin.image_set_id == image_set.id))
    subquery = (
        select(1)
        .select_from(item)
        .join(image_set, image_set.id == item.image_set_id)
        .join(scene, scene.id == image_set.scene_id)
        .join(product, product.id == scene.sku_id)
        .where(*conditions)
    )
    return exists(subquery)


def filter_options(
    session: Session,
    *,
    category_id: str | None = None,
    sku_id: str | None = None,
    scene: str | None = None,
    asin: str | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    """四项筛选候选：不强制级联；任何一项都可独立选择。"""
    categories = session.execute(
        select(Category, func.count(Product.id))
        .outerjoin(Product, Product.category_id == Category.id)
        .group_by(Category.id)
        .order_by(Category.sort_order, Category.name)
    ).all()
    scene_stmt = (
        select(Scene, Product, func.count(ImageSet.id))
        .join(Product, Product.id == Scene.sku_id)
        .outerjoin(ImageSet, ImageSet.scene_id == Scene.id)
        .group_by(Scene.id)
        .order_by(Product.sku_code, Scene.sort_order, Scene.name)
        .limit(500)
    )
    if sku_id:
        scene_stmt = scene_stmt.where(Scene.sku_id == sku_id)
    if scene and scene.strip():
        scene_stmt = scene_stmt.where(Scene.name.like(f"%{escape_like(scene.strip())}%", escape="\\"))
    scene_rows = session.execute(scene_stmt).all()
    asin_rows = session.execute(
        select(ImageSetAsin.asin, func.count(ImageSetAsin.id))
        .group_by(ImageSetAsin.asin)
        .order_by(ImageSetAsin.asin)
        .limit(500)
    ).all()
    unassigned = session.execute(
        select(func.count())
        .select_from(ImageSet)
        .where(~exists().where(ImageSetAsin.image_set_id == ImageSet.id))
    ).scalar_one()
    return {
        "categories": [
            {"id": category.id, "name": category.name, "product_count": int(count)}
            for category, count in categories
        ],
        "scenes": [
            {
                "id": scene_row.id,
                "name": scene_row.name,
                "sku_id": product.id,
                "sku_code": product.sku_code,
                "product_name": product.product_name,
                "set_count": int(set_count),
            }
            for scene_row, product, set_count in scene_rows
        ],
        "asins": [{"asin": row_asin, "set_count": int(count)} for row_asin, count in asin_rows],
        "unassigned_set_count": int(unassigned),
        "category_id": category_id,
        "sku_id": sku_id,
        "scene": scene,
        "asin": asin,
        "q": q,
    }


def usage_contexts(session: Session, asset_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not asset_ids:
        return {}
    rows = session.execute(
        select(ImageSetItem, ImageSet, Scene, Product, Category)
        .join(ImageSet, ImageSet.id == ImageSetItem.image_set_id)
        .join(Scene, Scene.id == ImageSet.scene_id)
        .join(Product, Product.id == Scene.sku_id)
        .join(Category, Category.id == Product.category_id)
        .where(ImageSetItem.asset_id.in_(asset_ids), ImageSetItem.removed_at.is_(None))
        .order_by(Product.sku_code, Scene.sort_order, ImageSetItem.type, ImageSetItem.sort_order)
    ).all()
    set_ids = {row[1].id for row in rows}
    asin_map: dict[str, list[str]] = {}
    if set_ids:
        for set_id, asin in session.execute(
            select(ImageSetAsin.image_set_id, ImageSetAsin.asin).where(ImageSetAsin.image_set_id.in_(set_ids))
        ).all():
            asin_map.setdefault(set_id, []).append(asin)
    contexts: dict[str, list[dict[str, Any]]] = {}
    for item, image_set, scene, product, category in rows:
        contexts.setdefault(item.asset_id, []).append(
            {
                "set_id": image_set.id,
                "scene_id": scene.id,
                "scene_name": scene.name,
                "sku_id": product.id,
                "sku_code": product.sku_code,
                "product_name": product.product_name,
                "category_name": category.name,
                "type": item.type,
                "item_id": item.id,
                "sort_order": item.sort_order,
                "module_id": item.module_id,
                "device": item.device,
                "asins": sorted(asin_map.get(image_set.id, [])),
            }
        )
    return contexts


def asset_to_dict(asset: Asset, contexts: list[dict[str, Any]], tags: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        **asset_summary(asset),
        "aliases": [],
        "tags": tags,
        "usage": contexts,
        "in_use": bool(contexts),
        "deleted_at": asset.deleted_at,
        "created_at": asset.created_at,
        "updated_at": asset.updated_at,
    }


def search_assets(
    session: Session,
    *,
    category_id: str | None = None,
    sku_id: str | None = None,
    scene_id: str | None = None,
    scene: str | None = None,
    asin: str | None = None,
    asin_state: str | None = None,
    tag_ids: list[str] | None = None,
    tag_mode: str = "any",
    status: str | None = None,
    item_type: str | None = None,
    q: str | None = None,
    include_trash: bool = False,
    offset: int = 0,
    limit: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    if item_type and item_type not in ITEM_TYPES:
        raise BadRequest("INVALID_ITEM_TYPE", f"图片类型必须是 {sorted(ITEM_TYPES)}")
    if item_type and item_type not in {"main", "extra", "other", "ap"}:
        raise BadRequest("INVALID_ITEM_TYPE", "图片类型不合法")
    stmt = select(Asset)
    count_stmt = select(func.count()).select_from(Asset)
    filters = []
    if not include_trash:
        filters.append(Asset.status != "trash")
    if status:
        if status not in {"unclassified", "library", "reference", "trash"}:
            raise BadRequest("INVALID_STATUS", "status 不合法")
        filters.append(Asset.status == status)
    has_relation = any([category_id, sku_id, scene_id, scene, asin, asin_state, item_type])
    if has_relation:
        filters.append(
            _asset_relation_exists(
                asset_id_column=Asset.id,
                category_id=category_id,
                sku_id=sku_id,
                scene_id=scene_id,
                scene_name=scene,
                asin=asin,
                asin_state=asin_state,
                item_type=item_type,
            )
        )
    if tag_ids:
        unique_tags = sorted(set(tag_ids))
        if tag_mode == "all":
            for tag_id in unique_tags:
                filters.append(
                    exists().where(and_(AssetTag.asset_id == Asset.id, AssetTag.tag_id == tag_id))
                )
        else:
            filters.append(
                exists().where(and_(AssetTag.asset_id == Asset.id, AssetTag.tag_id.in_(unique_tags)))
            )
    term = (q or "").strip()
    if term:
        like = f"%{escape_like(term)}%"
        filters.append(
            or_(
                Asset.original_name.like(like, escape="\\"),
                exists().where(
                    and_(AssetAlias.asset_id == Asset.id, AssetAlias.file_name.like(like, escape="\\"))
                ),
            )
        )
    for condition in filters:
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)
    total = session.execute(count_stmt).scalar_one()
    rows = session.execute(
        stmt.order_by(Asset.created_at.desc(), Asset.id).offset(offset).limit(limit)
    ).scalars().all()
    asset_ids = [asset.id for asset in rows]
    contexts = usage_contexts(session, asset_ids)
    tags_map = _tags_for_assets(session, asset_ids)
    aliases_map = _aliases_for_assets(session, asset_ids)
    items: list[dict[str, Any]] = []
    for asset in rows:
        data = asset_to_dict(asset, contexts.get(asset.id, []), tags_map.get(asset.id, []))
        data["aliases"] = aliases_map.get(asset.id, [])
        items.append(data)
    return items, int(total)


def _tags_for_assets(session: Session, asset_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not asset_ids:
        return {}
    rows = session.execute(
        select(AssetTag.asset_id, Tag)
        .join(Tag, Tag.id == AssetTag.tag_id)
        .where(AssetTag.asset_id.in_(asset_ids))
        .order_by(Tag.name)
    ).all()
    result: dict[str, list[dict[str, Any]]] = {}
    for asset_id, tag in rows:
        result.setdefault(asset_id, []).append({"id": tag.id, "name": tag.name, "color": tag.color})
    return result


def _aliases_for_assets(session: Session, asset_ids: list[str]) -> dict[str, list[str]]:
    if not asset_ids:
        return {}
    rows = session.execute(
        select(AssetAlias.asset_id, AssetAlias.file_name)
        .where(AssetAlias.asset_id.in_(asset_ids))
        .order_by(AssetAlias.file_name)
    ).all()
    result: dict[str, list[str]] = {}
    for asset_id, file_name in rows:
        result.setdefault(asset_id, []).append(file_name)
    return result

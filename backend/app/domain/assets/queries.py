"""素材查询：列表关系条件筛选、详情、别名/标签/使用上下文序列化。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Select, and_, exists, func, or_, select
from sqlalchemy.orm import Session

from backend.app.db.models import (
    Asset,
    AssetAlias,
    AssetTag,
    ImageSet,
    ImageSetAsin,
    ImageSetItem,
    Product,
    Scene,
    Tag,
)
from backend.app.errors import Invalid, NotFound

ASSET_STATUSES = frozenset({"unclassified", "library", "reference", "trash"})
ITEM_TYPES = frozenset({"main", "extra", "ap", "other"})
TAG_MODES = frozenset({"any", "all", "none"})


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def get_asset_or_404(session: Session, asset_id: str) -> Asset:
    asset = session.get(Asset, asset_id)
    if asset is None:
        raise NotFound("ASSET_NOT_FOUND", "素材不存在", asset_id=asset_id)
    return asset


# ---------------------------------------------------------------------------
# 批量读取别名/标签/使用上下文
# ---------------------------------------------------------------------------


def aliases_by_asset(session: Session, asset_ids: list[str]) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {asset_id: [] for asset_id in asset_ids}
    if not asset_ids:
        return result
    rows = session.execute(
        select(AssetAlias.asset_id, AssetAlias.file_name)
        .where(AssetAlias.asset_id.in_(asset_ids))
        .order_by(AssetAlias.created_at, AssetAlias.file_name)
    ).all()
    for asset_id, file_name in rows:
        result.setdefault(asset_id, []).append(file_name)
    return result


def tags_by_asset(session: Session, asset_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {asset_id: [] for asset_id in asset_ids}
    if not asset_ids:
        return result
    rows = session.execute(
        select(AssetTag.asset_id, Tag)
        .join(Tag, Tag.id == AssetTag.tag_id)
        .where(AssetTag.asset_id.in_(asset_ids))
        .order_by(Tag.name)
    ).all()
    for asset_id, tag in rows:
        result.setdefault(asset_id, []).append({"id": tag.id, "name": tag.name, "color": tag.color})
    return result


def usage_by_asset(session: Session, asset_ids: list[str]) -> dict[str, dict[str, Any]]:
    """活跃使用上下文：image_set_items（含 SKU/场景/组/ASIN）与 products.cover_asset_id。"""
    result: dict[str, dict[str, Any]] = {
        asset_id: {"in_use": False, "image_set_items": [], "cover_products": [], "counts": {}}
        for asset_id in asset_ids
    }
    if not asset_ids:
        return result

    item_rows = session.execute(
        select(ImageSetItem, ImageSet, Scene, Product)
        .join(ImageSet, ImageSet.id == ImageSetItem.image_set_id)
        .join(Scene, Scene.id == ImageSet.scene_id)
        .join(Product, Product.id == Scene.sku_id)
        .where(ImageSetItem.asset_id.in_(asset_ids), ImageSetItem.removed_at.is_(None))
        .order_by(ImageSetItem.created_at, ImageSetItem.id)
    ).all()
    set_ids = {image_set.id for _item, image_set, _scene, _product in item_rows}
    asin_map: dict[str, list[str]] = {set_id: [] for set_id in set_ids}
    if set_ids:
        asin_rows = session.execute(
            select(ImageSetAsin.image_set_id, ImageSetAsin.asin)
            .where(ImageSetAsin.image_set_id.in_(set_ids))
            .order_by(ImageSetAsin.asin)
        ).all()
        for set_id, asin in asin_rows:
            asin_map.setdefault(set_id, []).append(asin)
    for item, image_set, scene, product in item_rows:
        entry = result[item.asset_id]
        entry["image_set_items"].append(
            {
                "item_id": item.id,
                "image_set_id": image_set.id,
                "type": item.type,
                "title": item.title,
                "sort_order": item.sort_order,
                "module_id": item.module_id,
                "device": item.device,
                "scene_id": scene.id,
                "scene_name": scene.name,
                "sku_id": product.id,
                "sku_code": product.sku_code,
                "product_name": product.product_name,
                "asins": asin_map.get(image_set.id, []),
            }
        )

    cover_rows = session.execute(
        select(Product).where(Product.cover_asset_id.in_(asset_ids)).order_by(Product.sku_code)
    ).scalars().all()
    for product in cover_rows:
        if product.cover_asset_id in result:
            result[product.cover_asset_id]["cover_products"].append(
                {
                    "sku_id": product.id,
                    "sku_code": product.sku_code,
                    "product_name": product.product_name,
                }
            )

    for entry in result.values():
        entry["counts"] = {
            "image_set_items": len(entry["image_set_items"]),
            "cover_products": len(entry["cover_products"]),
        }
        entry["in_use"] = bool(entry["image_set_items"] or entry["cover_products"])
    return result


def asset_to_dict(
    asset: Asset,
    *,
    aliases: list[str] | None = None,
    tags: list[dict[str, Any]] | None = None,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    aspect_ratio = None
    if asset.display_height:
        aspect_ratio = round(asset.display_width / asset.display_height, 6)
    data: dict[str, Any] = {
        "id": asset.id,
        "original_name": asset.original_name,
        "content_hash": asset.content_hash,
        "storage_key": asset.storage_key,
        "mime_type": asset.mime_type,
        "byte_size": asset.byte_size,
        "original_width": asset.original_width,
        "original_height": asset.original_height,
        "display_width": asset.display_width,
        "display_height": asset.display_height,
        "aspect_ratio": aspect_ratio,
        "thumbnail_state": asset.thumbnail_state,
        "thumbnail_key": asset.thumbnail_key,
        "status": asset.status,
        "deleted_at": asset.deleted_at,
        "revision": asset.revision,
        "created_at": asset.created_at,
        "updated_at": asset.updated_at,
        "aliases": list(aliases or []),
        "tags": list(tags or []),
        "thumbnail_url": f"/api/v1/assets/{asset.id}/thumbnail",
        "file_url": f"/api/v1/assets/{asset.id}/file",
    }
    if usage is not None:
        data["usage"] = usage
    return data


def asset_detail(session: Session, asset_id: str) -> dict[str, Any]:
    asset = get_asset_or_404(session, asset_id)
    aliases = aliases_by_asset(session, [asset_id])
    tags = tags_by_asset(session, [asset_id])
    usage = usage_by_asset(session, [asset_id])
    return asset_to_dict(
        asset,
        aliases=aliases.get(asset_id, []),
        tags=tags.get(asset_id, []),
        usage=usage.get(asset_id),
    )


# ---------------------------------------------------------------------------
# 列表筛选
# ---------------------------------------------------------------------------


def _active_item_scope() -> Select:
    return select(ImageSetItem.id).where(
        ImageSetItem.asset_id == Asset.id,
        ImageSetItem.removed_at.is_(None),
    )


def _with_item_product(scope: Select) -> Select:
    return (
        scope.join(ImageSet, ImageSet.id == ImageSetItem.image_set_id)
        .join(Scene, Scene.id == ImageSet.scene_id)
        .join(Product, Product.id == Scene.sku_id)
    )


def _asset_has_item(*conditions: Any) -> Any:
    scope = _active_item_scope()
    if conditions:
        scope = _with_item_product(scope)
        scope = scope.where(*conditions)
    return exists(scope)


def _asset_has_asin(*, asin: str | None = None, state: str | None = None) -> Any:
    scope = _with_item_product(_active_item_scope()).join(
        ImageSetAsin, ImageSetAsin.image_set_id == ImageSetItem.image_set_id
    )
    if asin is not None:
        scope = scope.where(ImageSetAsin.asin == asin)
    return exists(scope)


def _tag_count_subquery(tag_ids: list[str]) -> Any:
    return (
        select(func.count(func.distinct(AssetTag.tag_id)))
        .where(AssetTag.asset_id == Asset.id, AssetTag.tag_id.in_(tag_ids))
        .scalar_subquery()
    )


def _apply_filters(
    *,
    category_id: str | None = None,
    sku_id: str | None = None,
    scene: str | None = None,
    asin: str | None = None,
    asin_state: str | None = None,
    q: str | None = None,
    tag_ids: list[str] | None = None,
    tag_mode: str = "any",
    status: str | None = None,
    item_type: str | None = None,
    unused: bool = False,
) -> list[Any]:
    filters: list[Any] = []
    if status is None:
        filters.append(Asset.status != "trash")
    else:
        if status not in ASSET_STATUSES:
            raise Invalid("INVALID_STATUS", f"status 只能是 {sorted(ASSET_STATUSES)} 之一", status=status)
        filters.append(Asset.status == status)
    if item_type is not None:
        if item_type not in ITEM_TYPES:
            raise Invalid("INVALID_ITEM_TYPE", f"type 只能是 {sorted(ITEM_TYPES)} 之一", type=item_type)
    if unused:
        # 「未归类」：没有挂到任何素材组（含已移出的历史项不算）
        filters.append(
            ~exists(
                select(1).where(
                    ImageSetItem.asset_id == Asset.id,
                    ImageSetItem.removed_at.is_(None),
                )
            )
        )
    normalized_asin = str(asin).strip().upper() if asin else None
    normalized_state = None
    if asin_state is not None:
        if asin_state in {"unassigned", "none"}:
            normalized_state = "unassigned"
        elif asin_state in {"assigned", "has"}:
            normalized_state = "assigned"
        else:
            raise Invalid(
                "INVALID_ASIN_STATE",
                "asin_state 只能是 assigned/unassigned（兼容 has/none）",
                asin_state=asin_state,
            )
    if any([category_id, sku_id, scene, normalized_asin, normalized_state, item_type]):
        # 关键：品类/SKU/场景/ASIN/图片类型必须在同一条有效使用关系（item→set→scene→product）内
        # 同时满足，不能把图片在不同素材组的关联拼成假匹配。
        from backend.app.domain.search.service import _asset_relation_exists

        filters.append(
            _asset_relation_exists(
                asset_id_column=Asset.id,
                category_id=category_id,
                sku_id=sku_id,
                scene_name=scene,
                asin=normalized_asin,
                asin_state=normalized_state,
                item_type=item_type,
            )
        )
    if tag_ids:
        rows = [row for row in dict.fromkeys(tag_ids) if row] if isinstance(tag_ids, list) else []
        if rows:
            if tag_mode not in TAG_MODES:
                raise Invalid("INVALID_TAG_MODE", "tag_mode 只能是 any/all/none", tag_mode=tag_mode)
            if tag_mode == "any":
                filters.append(
                    exists(
                        select(AssetTag.asset_id).where(
                            AssetTag.asset_id == Asset.id, AssetTag.tag_id.in_(rows)
                        )
                    )
                )
            elif tag_mode == "all":
                filters.append(_tag_count_subquery(rows) == len(rows))
            else:
                filters.append(
                    ~exists(
                        select(AssetTag.asset_id).where(
                            AssetTag.asset_id == Asset.id, AssetTag.tag_id.in_(rows)
                        )
                    )
                )
    term = (q or "").strip()
    if term:
        like = f"%{escape_like(term)}%"
        alias_exists = exists(
            select(AssetAlias.asset_id).where(
                AssetAlias.asset_id == Asset.id, AssetAlias.file_name.like(like, escape="\\")
            )
        )
        tag_exists = exists(
            select(AssetTag.asset_id)
            .join(Tag, Tag.id == AssetTag.tag_id)
            .where(AssetTag.asset_id == Asset.id, Tag.name.like(like, escape="\\"))
        )
        filters.append(
            or_(Asset.original_name.like(like, escape="\\"), alias_exists, tag_exists)
        )
    return filters


def list_assets(
    session: Session,
    *,
    category_id: str | None = None,
    sku_id: str | None = None,
    scene: str | None = None,
    asin: str | None = None,
    asin_state: str | None = None,
    q: str | None = None,
    tag_ids: list[str] | None = None,
    tag_mode: str = "any",
    status: str | None = None,
    item_type: str | None = None,
    unused: bool = False,
    offset: int = 0,
    limit: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    filters = _apply_filters(
        category_id=category_id,
        sku_id=sku_id,
        scene=scene,
        asin=asin,
        asin_state=asin_state,
        q=q,
        tag_ids=tag_ids,
        tag_mode=tag_mode,
        status=status,
        item_type=item_type,
        unused=unused,
    )
    count_stmt = select(func.count()).select_from(Asset)
    if filters:
        count_stmt = count_stmt.where(and_(*filters))
    total = int(session.execute(count_stmt).scalar_one())
    stmt = select(Asset).order_by(Asset.created_at.desc(), Asset.id).offset(offset).limit(limit)
    if filters:
        stmt = stmt.where(and_(*filters))
    assets = list(session.execute(stmt).scalars().all())
    if not assets:
        return [], total
    asset_ids = [asset.id for asset in assets]
    aliases = aliases_by_asset(session, asset_ids)
    tags = tags_by_asset(session, asset_ids)
    usage = usage_by_asset(session, asset_ids)
    items = [
        asset_to_dict(
            asset,
            aliases=aliases.get(asset.id, []),
            tags=tags.get(asset.id, []),
            usage=usage.get(asset.id),
        )
        for asset in assets
    ]
    return items, total

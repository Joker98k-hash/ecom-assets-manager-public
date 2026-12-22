"""素材组（轻量图片组合）服务：组、组内图片、A+ 模块、ASIN 关联、共享影响与拆分。

关键业务不变量：
- 一套图是轻量内部组合，ASIN 当前直接关联组合（可无/多），不建上架链接/版本。
- 同 SKU/场景下同一 ASIN 当前只指向一组（DB 唯一 (scene_id, asin)）。
- 组内图片引用、顺序、普通/A+ 结构独立；换图只改指定 item，不覆盖原图。
- 共享多 ASIN 的组在修改前必须明确 shared_policy：all（全部共享 ASIN 一起改）
  或 split（分出独立组合，仅转移指定 ASIN 后修改新组合）；默认拒绝模糊修改。
- A+ 以模块排序、PC/Mobile 各至多一份有效引用；允许缺端提示。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, exists, func, select
from sqlalchemy.orm import Session

from backend.app.api.envelope import json_dumps, json_loads
from backend.app.db.models import (
    ApModule,
    Asset,
    AssetTag,
    Category,
    ImageSet,
    ImageSetAsin,
    ImageSetItem,
    Product,
    Scene,
    TrashEntry,
)
from backend.app.db.session import utcnow
from backend.app.domain.common import (
    audit,
    bump_revision,
    check_revision,
    commit_now,
    display_name,
    new_id,
    normalize_asin,
    normalize_key,
)
from backend.app.errors import BadRequest, Conflict, Invalid, NotFound

NORMAL_TYPES = ("main", "extra", "other")
AP_TYPE = "ap"
ITEM_TYPES = ("main", "extra", "other", "ap")
DEVICES = ("pc", "mobile")


# ---------------------------------------------------------------- helpers


def _get_set(session: Session, set_id: str) -> ImageSet:
    row = session.get(ImageSet, set_id)
    if row is None:
        raise NotFound("SET_NOT_FOUND", "素材组不存在", set_id=set_id)
    return row


def _get_scene(session: Session, scene_id: str) -> Scene:
    row = session.get(Scene, scene_id)
    if row is None:
        raise NotFound("SCENE_NOT_FOUND", "使用场景不存在", scene_id=scene_id)
    return row


def _scene_asins(session: Session, set_id: str) -> list[str]:
    return list(
        session.execute(
            select(ImageSetAsin.asin).where(ImageSetAsin.image_set_id == set_id).order_by(ImageSetAsin.asin)
        ).scalars()
    )


def _set_asins(session: Session, set_id: str) -> list[ImageSetAsin]:
    return list(
        session.execute(
            select(ImageSetAsin).where(ImageSetAsin.image_set_id == set_id).order_by(ImageSetAsin.asin)
        ).scalars()
    )


def _active_items(session: Session, set_id: str, item_type: str | None = None) -> list[ImageSetItem]:
    stmt = select(ImageSetItem).where(
        ImageSetItem.image_set_id == set_id, ImageSetItem.removed_at.is_(None)
    )
    if item_type:
        stmt = stmt.where(ImageSetItem.type == item_type)
    stmt = stmt.order_by(ImageSetItem.type, ImageSetItem.sort_order, ImageSetItem.created_at)
    return list(session.execute(stmt).scalars())


def _active_modules(session: Session, set_id: str) -> list[ApModule]:
    return list(
        session.execute(
            select(ApModule)
            .where(ApModule.image_set_id == set_id, ApModule.removed_at.is_(None))
            .order_by(ApModule.sort_order, ApModule.created_at)
        ).scalars()
    )


def _next_normal_order(session: Session, set_id: str, item_type: str) -> int:
    current = session.execute(
        select(func.max(ImageSetItem.sort_order)).where(
            ImageSetItem.image_set_id == set_id,
            ImageSetItem.type == item_type,
            ImageSetItem.removed_at.is_(None),
        )
    ).scalar()
    return int(current) + 1 if current is not None else 0


def _next_module_order(session: Session, set_id: str) -> int:
    current = session.execute(
        select(func.max(ApModule.sort_order)).where(
            ApModule.image_set_id == set_id, ApModule.removed_at.is_(None)
        )
    ).scalar()
    return int(current) + 1 if current is not None else 0


def _asset_or_404(session: Session, asset_id: str) -> Asset:
    asset = session.get(Asset, asset_id)
    if asset is None:
        raise NotFound("ASSET_NOT_FOUND", "素材不存在", asset_id=asset_id)
    if asset.status == "trash":
        raise Conflict("TARGET_TRASHED", "素材在回收站，不能加入素材组", asset_id=asset_id)
    return asset


def _trash_snapshot(session: Session, *, entity_type: str, entity_id: str, payload: dict[str, Any]) -> None:
    now = utcnow()
    session.add(
        TrashEntry(
            id=new_id(),
            entity_type=entity_type,
            entity_id=entity_id,
            snapshot_json=json_dumps(payload),
            removed_at=now,
            restored_at=None,
        )
    )


def _item_snapshot(item: ImageSetItem, scene: Scene, product: Product) -> dict[str, Any]:
    return {
        "item": {
            "id": item.id,
            "image_set_id": item.image_set_id,
            "asset_id": item.asset_id,
            "type": item.type,
            "title": item.title,
            "sort_order": item.sort_order,
            "module_id": item.module_id,
            "device": item.device,
        },
        "context": {
            "scene_id": scene.id,
            "scene_name": scene.name,
            "sku_id": product.id,
            "sku_code": product.sku_code,
            "product_name": product.product_name,
        },
    }


def scope_context(session: Session, set_id: str) -> dict[str, Any]:
    image_set = _get_set(session, set_id)
    scene = _get_scene(session, image_set.scene_id)
    product = session.get(Product, scene.sku_id)
    assert product is not None
    category = session.get(Category, product.category_id)
    return {"set": image_set, "scene": scene, "product": product, "category": category, "asins": _scene_asins(session, set_id)}


# ---------------------------------------------------------------- read models


def item_to_dict(item: ImageSetItem, asset: Asset | None = None) -> dict[str, Any]:
    data = {
        "id": item.id,
        "image_set_id": item.image_set_id,
        "asset_id": item.asset_id,
        "type": item.type,
        "title": item.title,
        "sort_order": item.sort_order,
        "module_id": item.module_id,
        "device": item.device,
        "removed_at": item.removed_at,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }
    if asset is not None:
        data["asset"] = asset_summary(asset)
    return data


def asset_summary(asset: Asset) -> dict[str, Any]:
    return {
        "id": asset.id,
        "original_name": asset.original_name,
        "mime_type": asset.mime_type,
        "original_width": asset.original_width,
        "original_height": asset.original_height,
        "display_width": asset.display_width,
        "display_height": asset.display_height,
        "byte_size": asset.byte_size,
        "thumbnail_state": asset.thumbnail_state,
        "status": asset.status,
        "content_hash": asset.content_hash,
        "revision": asset.revision,
    }


def module_to_dict(module: ApModule, items: list[ImageSetItem], assets: dict[str, Asset]) -> dict[str, Any]:
    grouped: dict[str, Any] = {"pc": None, "mobile": None}
    for item in items:
        if item.module_id == module.id and item.device in grouped:
            grouped[item.device] = item_to_dict(item, assets.get(item.asset_id))
    return {
        "id": module.id,
        "image_set_id": module.image_set_id,
        "title": module.title,
        "sort_order": module.sort_order,
        "created_at": module.created_at,
        "updated_at": module.updated_at,
        "pc": grouped["pc"],
        "mobile": grouped["mobile"],
        "missing_devices": [device for device in DEVICES if grouped[device] is None],
    }


def set_summary(session: Session, image_set: ImageSet) -> dict[str, Any]:
    scene = _get_scene(session, image_set.scene_id)
    product = session.get(Product, scene.sku_id)
    assert product is not None
    category = session.get(Category, product.category_id)
    items = _active_items(session, image_set.id)
    counts = dict.fromkeys(ITEM_TYPES, 0)
    ap_devices: list[str] = []
    for item in items:
        counts[item.type] = counts.get(item.type, 0) + 1
        if item.type == AP_TYPE and item.device:
            ap_devices.append(item.device)
    modules = _active_modules(session, image_set.id)
    # A+ 双端齐全按模块计算：整组 ap_devices 只能表示出现过哪些端
    devices_by_module: dict[str, set[str]] = {}
    for item in items:
        if item.type == AP_TYPE and item.module_id and item.device:
            devices_by_module.setdefault(item.module_id, set()).add(item.device)
    complete_modules = sum(
        1 for module in modules if {"pc", "mobile"} <= devices_by_module.get(module.id, set())
    )
    asins = _scene_asins(session, image_set.id)
    cover_item = next((item for item in items if item.type == "main"), None) or (items[0] if items else None)
    return {
        "id": image_set.id,
        "scene_id": scene.id,
        "scene_name": scene.name,
        "sku_id": product.id,
        "sku_code": product.sku_code,
        "product_name": product.product_name,
        "category_id": category.id if category else None,
        "category_name": category.name if category else None,
        "optional_label": image_set.optional_label,
        "asins": asins,
        "is_unassigned": len(asins) == 0,
        "item_counts": counts,
        "ap_module_count": len(modules),
        "ap_complete_module_count": complete_modules,
        "ap_missing_module_count": len(modules) - complete_modules,
        "ap_devices": sorted(set(ap_devices)),
        "cover_asset_id": cover_item.asset_id if cover_item else None,
        "revision": image_set.revision,
        "created_at": image_set.created_at,
        "updated_at": image_set.updated_at,
    }


def get_set_detail(session: Session, set_id: str) -> dict[str, Any]:
    image_set = _get_set(session, set_id)
    scene = _get_scene(session, image_set.scene_id)
    product = session.get(Product, scene.sku_id)
    assert product is not None
    category = session.get(Category, product.category_id)
    items = _active_items(session, set_id)
    asset_ids = {item.asset_id for item in items}
    assets: dict[str, Asset] = {}
    if asset_ids:
        assets = {asset.id: asset for asset in session.execute(select(Asset).where(Asset.id.in_(asset_ids))).scalars()}
    modules = _active_modules(session, set_id)
    asins = _scene_asins(session, set_id)
    normal_items = [item_to_dict(item, assets.get(item.asset_id)) for item in items if item.type != AP_TYPE]
    ap_items = [item for item in items if item.type == AP_TYPE]
    return {
        "id": image_set.id,
        "scene": {"id": scene.id, "name": scene.name, "note": scene.note},
        "product": {
            "id": product.id,
            "sku_code": product.sku_code,
            "product_name": product.product_name,
            "category_id": category.id if category else None,
            "category_name": category.name if category else None,
        },
        "optional_label": image_set.optional_label,
        "asins": asins,
        "revision": image_set.revision,
        "normal_items": normal_items,
        "ap_modules": [module_to_dict(module, ap_items, assets) for module in modules],
        "counts": {
            "main": sum(1 for item in items if item.type == "main"),
            "extra": sum(1 for item in items if item.type == "extra"),
            "other": sum(1 for item in items if item.type == "other"),
            "ap": len(ap_items),
        },
        "created_at": image_set.created_at,
        "updated_at": image_set.updated_at,
    }


def list_sets(
    session: Session,
    *,
    category_id: str | None = None,
    sku_id: str | None = None,
    scene: str | None = None,
    scene_id: str | None = None,
    asin: str | None = None,
    asin_state: str | None = None,
    tag_ids: list[str] | None = None,
    tag_mode: str = "any",
    item_type: str | None = None,
    q: str | None = None,
    offset: int = 0,
    limit: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    stmt = (
        select(ImageSet, Scene, Product, Category)
        .join(Scene, Scene.id == ImageSet.scene_id)
        .join(Product, Product.id == Scene.sku_id)
        .join(Category, Category.id == Product.category_id)
    )
    count_stmt = (
        select(func.count())
        .select_from(ImageSet)
        .join(Scene, Scene.id == ImageSet.scene_id)
        .join(Product, Product.id == Scene.sku_id)
    )
    filters = []
    if category_id:
        filters.append(Product.category_id == category_id)
    if sku_id:
        filters.append(Scene.sku_id == sku_id)
    if scene_id:
        filters.append(Scene.id == scene_id)
    elif scene and scene.strip():
        filters.append(Scene.name.like(f"%{_escape(scene.strip())}%", escape="\\"))
    if asin and asin.strip():
        normalized = normalize_asin(asin) if len(asin.strip().upper()) == 10 else None
        term = normalized or asin.strip().upper()
        filters.append(
            exists().where(
                and_(ImageSetAsin.image_set_id == ImageSet.id, ImageSetAsin.asin == term)
            )
        )
    if asin_state == "unassigned":
        filters.append(
            ~exists().where(ImageSetAsin.image_set_id == ImageSet.id)
        )
    elif asin_state == "assigned":
        filters.append(exists().where(ImageSetAsin.image_set_id == ImageSet.id))
    if item_type:
        if item_type not in ITEM_TYPES:
            raise BadRequest("INVALID_ITEM_TYPE", "图片类型不合法")
        filters.append(
            exists().where(
                and_(
                    ImageSetItem.image_set_id == ImageSet.id,
                    ImageSetItem.removed_at.is_(None),
                    ImageSetItem.type == item_type,
                )
            )
        )
    if tag_ids:
        if tag_mode == "all":
            for tag_id in set(tag_ids):
                filters.append(
                    exists().where(
                        and_(
                            ImageSetItem.image_set_id == ImageSet.id,
                            ImageSetItem.removed_at.is_(None),
                            exists().where(
                                and_(
                                    AssetTag.asset_id == ImageSetItem.asset_id,
                                    AssetTag.tag_id == tag_id,
                                )
                            ),
                        )
                    )
                )
        else:
            filters.append(
                exists().where(
                    and_(
                        ImageSetItem.image_set_id == ImageSet.id,
                        ImageSetItem.removed_at.is_(None),
                        exists().where(
                            and_(
                                AssetTag.asset_id == ImageSetItem.asset_id,
                                AssetTag.tag_id.in_(set(tag_ids)),
                            )
                        ),
                    )
                )
            )
    if q and q.strip():
        term = f"%{_escape(q.strip())}%"
        filters.append(
            (Product.sku_code.like(term, escape="\\"))
            | (Product.product_name.like(term, escape="\\"))
            | (Scene.name.like(term, escape="\\"))
        )
    for condition in filters:
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)
    total = session.execute(count_stmt).scalar_one()
    rows = session.execute(
        stmt.order_by(Product.sku_code, Scene.sort_order, ImageSet.created_at, ImageSet.id)
        .offset(offset)
        .limit(limit)
    ).all()
    summaries = [set_summary(session, image_set) for image_set, _scene, _product, _category in rows]
    return summaries, int(total)


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ---------------------------------------------------------------- create


def create_set(
    session: Session,
    *,
    scene_id: str,
    optional_label: str | None,
    actor: str,
    channel: str,
) -> dict[str, Any]:
    scene = _get_scene(session, scene_id)
    now = utcnow()
    image_set = ImageSet(
        id=new_id(),
        scene_id=scene.id,
        optional_label=(optional_label or "").strip() or None,
        revision=1,
        created_at=now,
        updated_at=now,
    )
    session.add(image_set)
    session.flush()
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="asset_set.create",
        target={"set_id": image_set.id, "scene_id": scene.id},
        change={"optional_label": image_set.optional_label},
    )
    commit_now(session)
    return set_summary(session, image_set)


# ---------------------------------------------------------------- shared scope


def _shared_scope(
    session: Session,
    set_id: str,
    shared_policy: str | None,
    selected_asins: list[str] | None,
    *,
    for_write: bool,
) -> dict[str, Any]:
    context = scope_context(session, set_id)
    asins = context["asins"]
    policy = shared_policy or ("all" if len(asins) <= 1 else None)
    conflicts: list[dict[str, Any]] = []
    target_asins: list[str] = list(asins)
    split = False
    if len(asins) > 1:
        if policy == "all":
            target_asins = list(asins)
        elif policy == "split":
            selected = []
            for raw in selected_asins or []:
                selected.append(normalize_asin(raw))
            selected = sorted(set(selected))
            if not selected:
                conflicts.append({"code": "SELECTED_ASINS_REQUIRED", "message": "split 需要 selected_asins"})
            unknown = [asin for asin in selected if asin not in asins]
            if unknown:
                conflicts.append(
                    {"code": "ASIN_NOT_IN_SET", "message": "所选 ASIN 不属于该组", "asins": unknown}
                )
            if not unknown and selected and selected != sorted(asins):
                split = True
                target_asins = selected
        else:
            conflicts.append(
                {
                    "code": "SHARED_POLICY_REQUIRED",
                    "message": "该素材组被多个 ASIN 共享，必须明确 shared_policy=all 或 split",
                    "asins": asins,
                }
            )
    elif policy == "split":
        # 只有一个 ASIN 时 split 等价于 all
        split = False
    elif policy is not None and policy not in {"all", "split"}:
        conflicts.append({"code": "INVALID_SHARED_POLICY", "message": "shared_policy 只能是 all 或 split"})
    return {
        "context": context,
        "affected_asins": target_asins,
        "other_asins_unchanged": [asin for asin in asins if asin not in target_asins],
        "split": split,
        "conflicts": conflicts,
        "can_apply": not conflicts,
        "asins": asins,
    }


def _materialize_target_set(
    session: Session,
    scope: dict[str, Any],
    *,
    actor: str,
    maps: dict[str, dict[str, str]] | None = None,
) -> ImageSet:
    """split 时复制组内引用/A+ 模块并把指定 ASIN 转移到新组；返回后续操作的目标组。

    maps 回传「源 ID → 新 ID」映射，供 apply_* 在拆分后把负载里的源 item_id /
    module_id 翻译成新组 ID（方案任务 1 第 5 点）。
    """
    image_set: ImageSet = scope["context"]["set"]
    if maps is not None:
        maps.setdefault("item_map", {})
        maps.setdefault("module_map", {})
    if not scope["split"]:
        return image_set
    scene = scope["context"]["scene"]
    now = utcnow()
    new_set = ImageSet(
        id=new_id(),
        scene_id=image_set.scene_id,
        optional_label=image_set.optional_label,
        revision=1,
        created_at=now,
        updated_at=now,
    )
    session.add(new_set)
    session.flush()
    module_map: dict[str, str] = {}
    for module in _active_modules(session, image_set.id):
        new_module = ApModule(
            id=new_id(),
            image_set_id=new_set.id,
            title=module.title,
            sort_order=module.sort_order,
            created_at=now,
            updated_at=now,
            removed_at=None,
        )
        session.add(new_module)
        module_map[module.id] = new_module.id
    session.flush()
    if maps is not None:
        maps["module_map"] = dict(module_map)
    item_map: dict[str, str] = {}
    for item in _active_items(session, image_set.id):
        new_item_id = new_id()
        item_map[item.id] = new_item_id
        session.add(
            ImageSetItem(
                id=new_item_id,
                image_set_id=new_set.id,
                asset_id=item.asset_id,
                type=item.type,
                title=item.title,
                sort_order=item.sort_order,
                module_id=module_map.get(item.module_id) if item.module_id else None,
                device=item.device,
                created_at=now,
                updated_at=now,
                removed_at=None,
            )
        )
    session.flush()
    if maps is not None:
        maps["item_map"] = dict(item_map)
    moving = set(scope["affected_asins"])
    for row in _set_asins(session, image_set.id):
        if row.asin in moving:
            session.delete(row)
    session.flush()
    for asin in sorted(moving):
        session.add(
            ImageSetAsin(
                id=new_id(),
                image_set_id=new_set.id,
                scene_id=scene.id,
                asin=asin,
                created_at=now,
                updated_at=now,
            )
        )
    bump_revision(image_set)
    session.flush()
    audit(
        session,
        actor=actor,
        channel="web",
        operation="asset_set.split",
        target={"source_set_id": image_set.id, "new_set_id": new_set.id},
        change={"asins": sorted(moving), "copied_items": len(_active_items(session, new_set.id))},
    )
    return new_set


def _check_precondition(session: Session, set_id: str, expected_revision: int | None) -> None:
    image_set = _get_set(session, set_id)
    check_revision(image_set, expected_revision, what="素材组")


def _preconditions(payload: dict[str, Any], *set_ids: str) -> dict[str, Any]:
    revisions = {}
    expected = payload.get("expected_revisions") or {}
    for set_id in set_ids:
        if set_id and set_id in expected:
            revisions[set_id] = int(expected[set_id])
    return {"set_revisions": revisions}


def _verify_revisions(session: Session, preconditions: dict[str, Any]) -> None:
    for set_id, expected in (preconditions.get("set_revisions") or {}).items():
        _check_precondition(session, set_id, expected)


# ---------------------------------------------------------------- attach / replace / reorder / remove


def _validate_attach_assets(session: Session, target_set: ImageSet, assets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    problems: list[dict[str, Any]] = []
    seen_positions: set[tuple[str, str, str]] = set()
    for entry in assets:
        asset_id = entry.get("asset_id")
        item_type = entry.get("type")
        if not asset_id or item_type not in ITEM_TYPES:
            problems.append({"code": "INVALID_ENTRY", "message": "asset_id/type 不合法", "entry": entry})
            continue
        asset = session.get(Asset, asset_id)
        if asset is None:
            problems.append({"code": "ASSET_NOT_FOUND", "message": "素材不存在", "asset_id": asset_id})
            continue
        if asset.status == "trash":
            problems.append({"code": "TARGET_TRASHED", "message": "素材在回收站", "asset_id": asset_id})
            continue
        if item_type == AP_TYPE:
            module_id = entry.get("module_id")
            device = entry.get("device")
            module = session.get(ApModule, module_id) if module_id else None
            if module is None or module.image_set_id != target_set.id or module.removed_at is not None:
                problems.append(
                    {"code": "INVALID_MODULE", "message": "A+ 模块不属于目标组或已删除", "module_id": module_id}
                )
                continue
            if device not in DEVICES:
                problems.append({"code": "INVALID_DEVICE", "message": "A+ 端别只能是 pc/mobile", "entry": entry})
                continue
            key = (module_id, device, AP_TYPE)
            if key in seen_positions:
                problems.append({"code": "DUPLICATE_AP_POSITION", "message": "同模块同端重复"})
                continue
            existing = session.execute(
                select(ImageSetItem.id).where(
                    ImageSetItem.module_id == module_id,
                    ImageSetItem.device == device,
                    ImageSetItem.removed_at.is_(None),
                )
            ).scalar_one_or_none()
            if existing is not None:
                problems.append(
                    {"code": "AP_POSITION_OCCUPIED", "message": "该 A+ 模块端别已有图片，请使用替换", "module_id": module_id}
                )
                continue
            seen_positions.add(key)
    return problems


def preview_attach(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    set_id = payload.get("set_id")
    if not set_id:
        raise BadRequest("BAD_REQUEST", "set_id 必填")
    scope = _shared_scope(session, set_id, payload.get("shared_policy"), payload.get("selected_asins"), for_write=True)
    target_set = scope["context"]["set"]
    assets = payload.get("assets") or []
    if not assets:
        raise BadRequest("BAD_REQUEST", "assets 不能为空")
    problems = _validate_attach_assets(session, target_set, assets)
    conflicts = scope["conflicts"] + problems
    return {
        "can_apply": not conflicts,
        "changes": len(assets),
        "affected_asins": scope["affected_asins"],
        "other_asins_unchanged": scope["other_asins_unchanged"],
        "split_required": scope["split"],
        "source_set_id": target_set.id,
        "conflicts": conflicts,
        "_preconditions": _preconditions(payload, set_id),
    }


def apply_attach(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    _verify_revisions(session, preconditions)
    set_id = payload["set_id"]
    scope = _shared_scope(session, set_id, payload.get("shared_policy"), payload.get("selected_asins"), for_write=True)
    if not scope["can_apply"]:
        raise Conflict("SHARED_SCOPE_CONFLICT", "共享影响未明确", conflicts=scope["conflicts"])
    id_maps: dict[str, dict[str, str]] = {}
    target_set = _materialize_target_set(session, scope, actor=actor, maps=id_maps)
    # 拆分后负载里的 module_id 仍指向源组模块，先按映射翻译成新组模块
    assets_payload = [
        {
            **entry,
            "module_id": id_maps["module_map"].get(entry["module_id"], entry["module_id"])
            if entry.get("module_id")
            else None,
        }
        for entry in payload["assets"]
    ]
    problems = _validate_attach_assets(session, target_set, assets_payload)
    if problems:
        raise Conflict("ATTACH_INVALID", "存在无法加入的素材", conflicts=problems)
    now = utcnow()
    created: list[dict[str, Any]] = []
    for entry in assets_payload:
        item_type = entry["type"]
        kwargs: dict[str, Any] = {}
        if item_type == AP_TYPE:
            kwargs = {
                "sort_order": None,
                "module_id": entry["module_id"],
                "device": entry["device"],
            }
        else:
            kwargs = {"sort_order": _next_normal_order(session, target_set.id, item_type)}
        item = ImageSetItem(
            id=new_id(),
            image_set_id=target_set.id,
            asset_id=entry["asset_id"],
            type=item_type,
            title=str(entry.get("title") or "")[:200],
            created_at=now,
            updated_at=now,
            **kwargs,
        )
        session.add(item)
        session.flush()
        created.append({"id": item.id, "asset_id": item.asset_id, "type": item.type})
    bump_revision(target_set)
    audit(
        session,
        actor=actor,
        channel="web",
        operation="asset_set.attach",
        target={"set_id": target_set.id},
        change={"items": created, "split": scope["split"]},
    )
    return {
        "set_id": target_set.id,
        "new_set_id": target_set.id if scope["split"] else None,
        "created": created,
        "affected_asins": scope["affected_asins"],
        "other_asins_unchanged": scope["other_asins_unchanged"],
    }


def preview_replace(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    set_id = payload.get("set_id")
    item_id = payload.get("item_id")
    new_asset_id = payload.get("new_asset_id")
    if not (set_id and item_id and new_asset_id):
        raise BadRequest("BAD_REQUEST", "set_id/item_id/new_asset_id 必填")
    scope = _shared_scope(session, set_id, payload.get("shared_policy"), payload.get("selected_asins"), for_write=True)
    item = session.get(ImageSetItem, item_id)
    conflicts = list(scope["conflicts"])
    if item is None or item.image_set_id != set_id or item.removed_at is not None:
        conflicts.append({"code": "ITEM_NOT_FOUND", "message": "组内图片不存在或已移除", "item_id": item_id})
    asset = session.get(Asset, new_asset_id)
    if asset is None:
        conflicts.append({"code": "ASSET_NOT_FOUND", "message": "素材不存在", "asset_id": new_asset_id})
    elif asset.status == "trash":
        conflicts.append({"code": "TARGET_TRASHED", "message": "素材在回收站", "asset_id": new_asset_id})
    return {
        "can_apply": not conflicts,
        "changes": 1,
        "affected_asins": scope["affected_asins"],
        "other_asins_unchanged": scope["other_asins_unchanged"],
        "before": {"asset_id": item.asset_id} if item else None,
        "after": {"asset_id": new_asset_id},
        "split_required": scope["split"],
        "conflicts": conflicts,
        "_preconditions": _preconditions(payload, set_id),
    }


def apply_replace(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    _verify_revisions(session, preconditions)
    set_id = payload["set_id"]
    scope = _shared_scope(session, set_id, payload.get("shared_policy"), payload.get("selected_asins"), for_write=True)
    if not scope["can_apply"]:
        raise Conflict("SHARED_SCOPE_CONFLICT", "共享影响未明确", conflicts=scope["conflicts"])
    id_maps: dict[str, dict[str, str]] = {}
    target_set = _materialize_target_set(session, scope, actor=actor, maps=id_maps)
    source_item_id = str(payload["item_id"])
    # 拆分后 item_id 指向源组条目，按映射翻译为新组条目
    item = session.get(ImageSetItem, id_maps["item_map"].get(source_item_id, source_item_id))
    if item is None or item.image_set_id != target_set.id or item.removed_at is not None:
        raise NotFound("ITEM_NOT_FOUND", "组内图片不存在或已移除", item_id=payload.get("item_id"))
    asset = _asset_or_404(session, payload["new_asset_id"])
    old_asset_id = item.asset_id
    item.asset_id = asset.id
    item.updated_at = utcnow()
    bump_revision(target_set)
    audit(
        session,
        actor=actor,
        channel="web",
        operation="asset_set.replace",
        target={"set_id": target_set.id, "item_id": item.id},
        change={"old_asset_id": old_asset_id, "new_asset_id": asset.id, "split": scope["split"]},
    )
    return {
        "set_id": target_set.id,
        "new_set_id": target_set.id if scope["split"] else None,
        "item_id": item.id,
        "old_asset_id": old_asset_id,
        "new_asset_id": asset.id,
        "affected_asins": scope["affected_asins"],
        "other_asins_unchanged": scope["other_asins_unchanged"],
    }


def preview_reorder(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    set_id = payload.get("set_id")
    if not set_id:
        raise BadRequest("BAD_REQUEST", "set_id 必填")
    scope = _shared_scope(session, set_id, payload.get("shared_policy"), payload.get("selected_asins"), for_write=True)
    conflicts = list(scope["conflicts"])
    item_type = payload.get("type")
    ordered_items = payload.get("ordered_item_ids")
    ordered_modules = payload.get("ordered_module_ids")
    if item_type and item_type not in ITEM_TYPES:
        conflicts.append({"code": "INVALID_ITEM_TYPE", "message": "图片类型不合法"})
    if ordered_items is not None:
        if not item_type or item_type == AP_TYPE:
            conflicts.append({"code": "INVALID_REORDER", "message": "普通图片重排需指定 main/extra/other 类型"})
        else:
            current = {item.id for item in _active_items(session, set_id, item_type)}
            if set(ordered_items) != current:
                conflicts.append(
                    {
                        "code": "ORDER_SCOPE_MISMATCH",
                        "message": "排序 ID 必须等于该类型当前全部有效图片",
                        "expected": sorted(current),
                    }
                )
    elif ordered_modules is not None:
        current = {module.id for module in _active_modules(session, set_id)}
        if set(ordered_modules) != current:
            conflicts.append(
                {
                    "code": "ORDER_SCOPE_MISMATCH",
                    "message": "模块顺序 ID 必须等于当前全部有效模块",
                    "expected": sorted(current),
                }
            )
    else:
        conflicts.append({"code": "INVALID_REORDER", "message": "需要 ordered_item_ids 或 ordered_module_ids"})
    return {
        "can_apply": not conflicts,
        "changes": 1,
        "affected_asins": scope["affected_asins"],
        "other_asins_unchanged": scope["other_asins_unchanged"],
        "conflicts": conflicts,
        "_preconditions": _preconditions(payload, set_id),
    }


def apply_reorder(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    _verify_revisions(session, preconditions)
    set_id = payload["set_id"]
    scope = _shared_scope(session, set_id, payload.get("shared_policy"), payload.get("selected_asins"), for_write=True)
    if not scope["can_apply"]:
        raise Conflict("SHARED_SCOPE_CONFLICT", "共享影响未明确", conflicts=scope["conflicts"])
    id_maps: dict[str, dict[str, str]] = {}
    target_set = _materialize_target_set(session, scope, actor=actor, maps=id_maps)
    ordered_items = payload.get("ordered_item_ids")
    ordered_modules = payload.get("ordered_module_ids")
    # 拆分后负载里的 ID 指向源组，先翻译为新组 ID 再比对范围
    if ordered_items is not None:
        ordered_items = [id_maps["item_map"].get(item_id, item_id) for item_id in ordered_items]
    if ordered_modules is not None:
        ordered_modules = [id_maps["module_map"].get(module_id, module_id) for module_id in ordered_modules]
    if ordered_items is not None:
        item_type = payload["type"]
        items = _active_items(session, target_set.id, item_type)
        by_id = {item.id: item for item in items}
        if set(ordered_items) != set(by_id):
            raise Conflict("ORDER_SCOPE_MISMATCH", "排序范围已变化，请重新预览")
        # 两阶段：先移到远高于现有顺序的临时区间（CHECK 要求 >=0），再写实际顺序
        base = max((item.sort_order or 0) for item in items) + 1000
        for index, item_id in enumerate(ordered_items):
            by_id[item_id].sort_order = base + index
        session.flush()
        for index, item_id in enumerate(ordered_items):
            by_id[item_id].sort_order = index
            by_id[item_id].updated_at = utcnow()
        session.flush()
    else:
        modules = _active_modules(session, target_set.id)
        by_id = {module.id: module for module in modules}
        if set(ordered_modules) != set(by_id):
            raise Conflict("ORDER_SCOPE_MISMATCH", "模块范围已变化，请重新预览")
        base = max((module.sort_order for module in modules), default=0) + 1000
        for index, module_id in enumerate(ordered_modules):
            by_id[module_id].sort_order = base + index
        session.flush()
        for index, module_id in enumerate(ordered_modules):
            by_id[module_id].sort_order = index
            by_id[module_id].updated_at = utcnow()
        session.flush()
    bump_revision(target_set)
    audit(
        session,
        actor=actor,
        channel="web",
        operation="asset_set.reorder",
        target={"set_id": target_set.id},
        change={"ordered_items": ordered_items, "ordered_modules": ordered_modules, "split": scope["split"]},
    )
    return {"set_id": target_set.id, "affected_asins": scope["affected_asins"]}


def preview_remove_items(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    set_id = payload.get("set_id")
    item_ids = payload.get("item_ids") or []
    if not set_id or not item_ids:
        raise BadRequest("BAD_REQUEST", "set_id/item_ids 必填")
    scope = _shared_scope(session, set_id, payload.get("shared_policy"), payload.get("selected_asins"), for_write=True)
    items = session.execute(
        select(ImageSetItem).where(ImageSetItem.id.in_(item_ids), ImageSetItem.image_set_id == set_id)
    ).scalars().all()
    missing = [item_id for item_id in item_ids if all(item.id != item_id for item in items)]
    conflicts = list(scope["conflicts"])
    if missing:
        conflicts.append({"code": "ITEM_NOT_FOUND", "message": "部分图片不存在", "item_ids": missing})
    active = [item for item in items if item.removed_at is None]
    return {
        "can_apply": not conflicts,
        "changes": len(active),
        "affected_asins": scope["affected_asins"],
        "other_asins_unchanged": scope["other_asins_unchanged"],
        "conflicts": conflicts,
        "_preconditions": _preconditions(payload, set_id),
    }


def apply_remove_items(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    _verify_revisions(session, preconditions)
    set_id = payload["set_id"]
    scope = _shared_scope(session, set_id, payload.get("shared_policy"), payload.get("selected_asins"), for_write=True)
    if not scope["can_apply"]:
        raise Conflict("SHARED_SCOPE_CONFLICT", "共享影响未明确", conflicts=scope["conflicts"])
    id_maps: dict[str, dict[str, str]] = {}
    target_set = _materialize_target_set(session, scope, actor=actor, maps=id_maps)
    item_ids = [id_maps["item_map"].get(item_id, item_id) for item_id in payload["item_ids"]]
    scene = scope["context"]["scene"]
    product = scope["context"]["product"]
    now = utcnow()
    removed: list[str] = []
    for item in session.execute(
        select(ImageSetItem).where(
            ImageSetItem.id.in_(item_ids), ImageSetItem.image_set_id == target_set.id
        )
    ).scalars():
        if item.removed_at is not None:
            continue
        _trash_snapshot(
            session,
            entity_type="item",
            entity_id=item.id,
            payload=_item_snapshot(item, scene, product),
        )
        item.removed_at = now
        item.updated_at = now
        removed.append(item.id)
    bump_revision(target_set)
    audit(
        session,
        actor=actor,
        channel="web",
        operation="asset_set.remove_items",
        target={"set_id": target_set.id},
        change={"removed_item_ids": removed, "split": scope["split"]},
    )
    return {"set_id": target_set.id, "removed_item_ids": removed, "affected_asins": scope["affected_asins"]}


# ---------------------------------------------------------------- reuse


def preview_reuse(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    source_set_id = payload.get("source_set_id")
    if not source_set_id:
        raise BadRequest("BAD_REQUEST", "source_set_id 必填")
    source = _get_set(session, source_set_id)
    target_scene_id = payload.get("target_scene_id")
    target_set_id = payload.get("target_set_id")
    conflicts: list[dict[str, Any]] = []
    if not target_scene_id and not target_set_id:
        conflicts.append({"code": "TARGET_REQUIRED", "message": "需要 target_scene_id 或 target_set_id"})
    if target_scene_id and session.get(Scene, target_scene_id) is None:
        conflicts.append({"code": "SCENE_NOT_FOUND", "message": "目标场景不存在", "scene_id": target_scene_id})
    if target_set_id:
        target_set = session.get(ImageSet, target_set_id)
        if target_set is None:
            conflicts.append({"code": "SET_NOT_FOUND", "message": "目标素材组不存在", "set_id": target_set_id})
        elif target_set.scene_id != source.scene_id:
            conflicts.append(
                {
                    "code": "REUSE_SCENE_MISMATCH",
                    "message": "追加到已有组时必须同场景",
                }
            )
    selected_items = payload.get("selected_items")
    conflict_assets: list[str] = []
    for item in _active_items(session, source_set_id):
        if selected_items and item.id not in selected_items:
            continue
        asset = session.get(Asset, item.asset_id)
        if asset is None or asset.status == "trash":
            conflict_assets.append(item.asset_id)
    if conflict_assets:
        conflicts.append({"code": "ASSET_TRASHED", "message": "存在回收站素材", "asset_ids": conflict_assets})
    return {
        "can_apply": not conflicts,
        "changes": len(selected_items) if selected_items else len(_active_items(session, source_set_id)),
        "affected_asins": [],
        "other_asins_unchanged": [],
        "conflicts": conflicts,
        "_preconditions": _preconditions(payload, source_set_id, target_set_id or ""),
    }


def apply_reuse(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    _verify_revisions(session, preconditions)
    source = _get_set(session, payload["source_set_id"])
    selected_items = payload.get("selected_items")
    target_set_id = payload.get("target_set_id")
    now = utcnow()
    copied: list[dict[str, Any]] = []
    if target_set_id:
        target = _get_set(session, target_set_id)
        if target.scene_id != source.scene_id:
            raise Conflict("REUSE_SCENE_MISMATCH", "追加到已有组时必须同场景")
        offset = {
            item_type: _next_normal_order(session, target.id, item_type) for item_type in NORMAL_TYPES
        }
        module_map = {module.id: module.id for module in _active_modules(session, target.id)}
        for item in _active_items(session, source.id):
            if selected_items and item.id not in selected_items:
                continue
            _asset_or_404(session, item.asset_id)
            if item.type == AP_TYPE:
                new_module_id = module_map.get(item.module_id)
                if new_module_id is None:
                    continue
                existing = session.execute(
                    select(ImageSetItem.id).where(
                        ImageSetItem.module_id == new_module_id,
                        ImageSetItem.device == item.device,
                        ImageSetItem.removed_at.is_(None),
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    continue
            new_item = ImageSetItem(
                id=new_id(),
                image_set_id=target.id,
                asset_id=item.asset_id,
                type=item.type,
                title=item.title,
                sort_order=(offset[item.type] if item.type != AP_TYPE else None),
                module_id=module_map.get(item.module_id) if item.type == AP_TYPE else None,
                device=item.device if item.type == AP_TYPE else None,
                created_at=now,
                updated_at=now,
            )
            session.add(new_item)
            if item.type != AP_TYPE:
                offset[item.type] += 1
            copied.append({"item_id": new_item.id, "asset_id": new_item.asset_id, "type": new_item.type})
        bump_revision(target)
        session.flush()
        result_set_id = target.id
    else:
        scene = _get_scene(session, payload["target_scene_id"])
        target = ImageSet(
            id=new_id(),
            scene_id=scene.id,
            optional_label=payload.get("optional_label") or None,
            revision=1,
            created_at=now,
            updated_at=now,
        )
        session.add(target)
        session.flush()
        module_map = {}
        for module in _active_modules(session, source.id):
            new_module = ApModule(
                id=new_id(),
                image_set_id=target.id,
                title=module.title,
                sort_order=module.sort_order,
                created_at=now,
                updated_at=now,
            )
            session.add(new_module)
            module_map[module.id] = new_module.id
        session.flush()
        offset = dict.fromkeys(NORMAL_TYPES, 0)
        for item in _active_items(session, source.id):
            if selected_items and item.id not in selected_items:
                continue
            _asset_or_404(session, item.asset_id)
            new_item = ImageSetItem(
                id=new_id(),
                image_set_id=target.id,
                asset_id=item.asset_id,
                type=item.type,
                title=item.title,
                sort_order=(offset[item.type] if item.type != AP_TYPE else None),
                module_id=module_map.get(item.module_id) if item.type == AP_TYPE else None,
                device=item.device if item.type == AP_TYPE else None,
                created_at=now,
                updated_at=now,
            )
            session.add(new_item)
            if item.type != AP_TYPE:
                offset[item.type] += 1
            copied.append({"item_id": new_item.id, "asset_id": new_item.asset_id, "type": new_item.type})
        session.flush()
        result_set_id = target.id
    audit(
        session,
        actor=actor,
        channel="web",
        operation="asset_set.reuse",
        target={"source_set_id": source.id, "target_set_id": result_set_id},
        change={"copied": copied, "asins_copied": False},
    )
    return {"source_set_id": source.id, "target_set_id": result_set_id, "copied": copied}


# ---------------------------------------------------------------- AP modules


def preview_ap_module(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    action = payload.get("action") or payload.get("op")
    set_id = payload.get("set_id")
    conflicts: list[dict[str, Any]] = []
    scope = None
    if not set_id:
        conflicts.append({"code": "SET_NOT_FOUND", "message": "set_id 必填"})
    else:
        scope = _shared_scope(session, set_id, payload.get("shared_policy"), payload.get("selected_asins"), for_write=True)
        conflicts.extend(scope["conflicts"])
    if action == "create":
        if not (payload.get("title") or "").strip():
            conflicts.append({"code": "EMPTY_TITLE", "message": "A+ 模块标题不能为空"})
    elif action == "rename":
        module = session.get(ApModule, payload.get("module_id") or "")
        if module is None or module.removed_at is not None:
            conflicts.append({"code": "MODULE_NOT_FOUND", "message": "A+ 模块不存在"})
        elif not (payload.get("title") or "").strip():
            conflicts.append({"code": "EMPTY_TITLE", "message": "A+ 模块标题不能为空"})
    elif action == "remove":
        module = session.get(ApModule, payload.get("module_id") or "")
        if module is None or module.removed_at is not None:
            conflicts.append({"code": "MODULE_NOT_FOUND", "message": "A+ 模块不存在"})
    else:
        conflicts.append({"code": "INVALID_ACTION", "message": "action 只能是 create/rename/remove"})
    return {
        "can_apply": not conflicts,
        "changes": 1,
        "affected_asins": scope["affected_asins"] if scope else [],
        "other_asins_unchanged": scope["other_asins_unchanged"] if scope else [],
        "conflicts": conflicts,
        "_preconditions": _preconditions(payload, set_id or ""),
    }


def apply_ap_module(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    _verify_revisions(session, preconditions)
    action = payload.get("action") or payload.get("op")
    scope = _shared_scope(
        session, payload["set_id"], payload.get("shared_policy"), payload.get("selected_asins"), for_write=True
    )
    if not scope["can_apply"]:
        raise Conflict("SHARED_SCOPE_CONFLICT", "共享影响未明确", conflicts=scope["conflicts"])
    id_maps: dict[str, dict[str, str]] = {}
    target_set = _materialize_target_set(session, scope, actor=actor, maps=id_maps)
    target_module_id = (
        id_maps["module_map"].get(payload["module_id"], payload["module_id"])
        if payload.get("module_id")
        else ""
    )
    now = utcnow()
    if action == "create":
        module = ApModule(
            id=new_id(),
            image_set_id=target_set.id,
            title=display_name(payload.get("title", ""))[:120],
            sort_order=_next_module_order(session, target_set.id),
            created_at=now,
            updated_at=now,
        )
        session.add(module)
        session.flush()
        result: dict[str, Any] = {"module_id": module.id, "set_id": target_set.id, "title": module.title}
    elif action == "rename":
        module = session.get(ApModule, target_module_id)
        if module is None or module.removed_at is not None or module.image_set_id != target_set.id:
            raise NotFound("MODULE_NOT_FOUND", "A+ 模块不存在")
        module.title = display_name(payload.get("title", ""))[:120]
        module.updated_at = now
        result = {"module_id": module.id, "set_id": target_set.id, "title": module.title}
    elif action == "remove":
        module = session.get(ApModule, target_module_id)
        if module is None or module.removed_at is not None or module.image_set_id != target_set.id:
            raise NotFound("MODULE_NOT_FOUND", "A+ 模块不存在")
        scene = scope["context"]["scene"]
        product = scope["context"]["product"]
        for item in _active_items(session, target_set.id, AP_TYPE):
            if item.module_id == module.id:
                _trash_snapshot(
                    session, entity_type="item", entity_id=item.id, payload=_item_snapshot(item, scene, product)
                )
                item.removed_at = now
                item.updated_at = now
        session.flush()
        _trash_snapshot(
            session,
            entity_type="ap_module",
            entity_id=module.id,
            payload={
                "module": {
                    "id": module.id,
                    "image_set_id": module.image_set_id,
                    "title": module.title,
                    "sort_order": module.sort_order,
                },
                "context": {
                    "scene_id": scene.id,
                    "scene_name": scene.name,
                    "sku_id": product.id,
                    "sku_code": product.sku_code,
                    "product_name": product.product_name,
                    "set_id": target_set.id,
                },
            },
        )
        module.removed_at = now
        module.updated_at = now
        result = {"module_id": module.id, "set_id": target_set.id, "removed": True}
    else:  # pragma: no cover - 预演已校验
        raise BadRequest("INVALID_ACTION", "action 只能是 create/rename/remove")
    bump_revision(target_set)
    audit(
        session,
        actor=actor,
        channel="web",
        operation=f"ap_module.{action}",
        target={"set_id": target_set.id, "module_id": result.get("module_id")},
        change=result,
    )
    return {**result, "affected_asins": scope["affected_asins"]}


# ---------------------------------------------------------------- ASIN


def preview_asin(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    action = payload.get("action")
    conflicts: list[dict[str, Any]] = []
    affected: list[str] = []
    if action == "assign":
        set_id = payload.get("set_id")
        image_set = _get_set(session, set_id) if set_id else None
        if image_set is None:
            conflicts.append({"code": "SET_NOT_FOUND", "message": "素材组不存在"})
        asins = [normalize_asin(raw) for raw in payload.get("asins") or []]
        if not asins:
            conflicts.append({"code": "ASINS_REQUIRED", "message": "至少提供一个 ASIN"})
        if image_set is not None:
            for asin in asins:
                existing = session.execute(
                    select(ImageSetAsin).where(
                        ImageSetAsin.scene_id == image_set.scene_id, ImageSetAsin.asin == asin
                    )
                ).scalar_one_or_none()
                if existing is not None and existing.image_set_id != image_set.id:
                    conflicts.append(
                        {
                            "code": "ASIN_SCOPE_CONFLICT",
                            "message": "该 ASIN 在当前 SKU/场景下已指向另一素材组",
                            "asin": asin,
                            "other_set_id": existing.image_set_id,
                        }
                    )
            other_contexts = session.execute(
                select(ImageSetAsin.asin).where(ImageSetAsin.asin.in_(asins), ImageSetAsin.scene_id != image_set.scene_id)
            ).scalars().all()
            if other_contexts:
                conflicts.append(
                    {
                        "code": "ASIN_OTHER_CONTEXT",
                        "message": "同一 ASIN 在其他场景也存在，仅提示核对",
                        "asins": sorted(set(other_contexts)),
                        "severity": "warning",
                    }
                )
            affected = asins
    elif action == "transfer":
        source = payload.get("source_set_id")
        target = payload.get("target_set_id")
        source_set = _get_set(session, source) if source else None
        target_set = _get_set(session, target) if target else None
        if source_set is None or target_set is None:
            conflicts.append({"code": "SET_NOT_FOUND", "message": "源/目标素材组不存在"})
        elif source_set.scene_id != target_set.scene_id:
            conflicts.append({"code": "TRANSFER_SCENE_MISMATCH", "message": "只能在同一场景内转移 ASIN"})
        else:
            asins = [normalize_asin(raw) for raw in payload.get("asins") or []]
            current = set(_scene_asins(session, source))
            missing = [asin for asin in asins if asin not in current]
            if missing:
                conflicts.append({"code": "ASIN_NOT_IN_SOURCE", "message": "ASIN 不属于源组", "asins": missing})
            affected = asins
    elif action == "unassign":
        set_id = payload.get("set_id")
        image_set = _get_set(session, set_id) if set_id else None
        if image_set is None:
            conflicts.append({"code": "SET_NOT_FOUND", "message": "素材组不存在"})
        else:
            asins = [normalize_asin(raw) for raw in payload.get("asins") or []]
            current = set(_scene_asins(session, image_set.id))
            missing = [asin for asin in asins if asin not in current]
            if missing:
                conflicts.append({"code": "ASIN_NOT_IN_SET", "message": "ASIN 不属于该组", "asins": missing})
            affected = asins
    else:
        conflicts.append({"code": "INVALID_ACTION", "message": "action 只能是 assign/transfer/unassign"})
    hard = [item for item in conflicts if item.get("severity") != "warning"]
    return {
        "can_apply": not hard,
        "changes": len(affected),
        "affected_asins": affected,
        "other_asins_unchanged": [],
        "conflicts": conflicts,
        "_preconditions": _preconditions(
            payload, payload.get("set_id") or "", payload.get("source_set_id") or "", payload.get("target_set_id") or ""
        ),
    }


def apply_asin(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    _verify_revisions(session, preconditions)
    action = payload["action"]
    now = utcnow()
    if action == "assign":
        image_set = _get_set(session, payload["set_id"])
        asins = [normalize_asin(raw) for raw in payload["asins"]]
        for asin in asins:
            existing = session.execute(
                select(ImageSetAsin).where(
                    ImageSetAsin.scene_id == image_set.scene_id, ImageSetAsin.asin == asin
                )
            ).scalar_one_or_none()
            if existing is not None:
                if existing.image_set_id == image_set.id:
                    continue
                raise Conflict(
                    "ASIN_SCOPE_CONFLICT",
                    "该 ASIN 在当前 SKU/场景下已指向另一素材组",
                    asin=asin,
                    other_set_id=existing.image_set_id,
                )
            session.add(
                ImageSetAsin(
                    id=new_id(),
                    image_set_id=image_set.id,
                    scene_id=image_set.scene_id,
                    asin=asin,
                    created_at=now,
                    updated_at=now,
                )
            )
        bump_revision(image_set)
        result = {"set_id": image_set.id, "asins": asins, "action": "assign"}
    elif action == "transfer":
        source = _get_set(session, payload["source_set_id"])
        target = _get_set(session, payload["target_set_id"])
        if source.scene_id != target.scene_id:
            raise Conflict("TRANSFER_SCENE_MISMATCH", "只能在同一场景内转移 ASIN")
        asins = [normalize_asin(raw) for raw in payload["asins"]]
        for asin in asins:
            row = session.execute(
                select(ImageSetAsin).where(
                    ImageSetAsin.scene_id == source.scene_id, ImageSetAsin.asin == asin
                )
            ).scalar_one_or_none()
            if row is None or row.image_set_id != source.id:
                raise Conflict("ASIN_NOT_IN_SOURCE", "ASIN 不属于源组", asin=asin)
            session.delete(row)
        session.flush()
        for asin in asins:
            session.add(
                ImageSetAsin(
                    id=new_id(),
                    image_set_id=target.id,
                    scene_id=target.scene_id,
                    asin=asin,
                    created_at=now,
                    updated_at=now,
                )
            )
        bump_revision(source)
        bump_revision(target)
        result = {
            "source_set_id": source.id,
            "target_set_id": target.id,
            "asins": asins,
            "action": "transfer",
        }
    elif action == "unassign":
        image_set = _get_set(session, payload["set_id"])
        asins = [normalize_asin(raw) for raw in payload["asins"]]
        for asin in asins:
            row = session.execute(
                select(ImageSetAsin).where(
                    ImageSetAsin.image_set_id == image_set.id, ImageSetAsin.asin == asin
                )
            ).scalar_one_or_none()
            if row is not None:
                session.delete(row)
        bump_revision(image_set)
        result = {"set_id": image_set.id, "asins": asins, "action": "unassign"}
    else:  # pragma: no cover
        raise BadRequest("INVALID_ACTION", "action 只能是 assign/transfer/unassign")
    session.flush()
    audit(
        session,
        actor=actor,
        channel="web",
        operation=f"asin.{action}",
        target={"set_id": result.get("set_id") or result.get("source_set_id")},
        change=result,
    )
    return result


# ---------------------------------------------------------------- asset status


def preview_asset_status(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    asset_ids = payload.get("asset_ids") or []
    target_status = payload.get("target_status")
    conflicts: list[dict[str, Any]] = []
    if not asset_ids:
        conflicts.append({"code": "ASSETS_REQUIRED", "message": "asset_ids 不能为空"})
    if target_status not in {"unclassified", "library", "reference", "trash"}:
        conflicts.append(
            {"code": "INVALID_STATUS", "message": "target_status 只能是 unclassified/library/reference/trash"}
        )
    found = session.execute(select(Asset).where(Asset.id.in_(asset_ids))).scalars().all()
    if len(found) != len(set(asset_ids)):
        conflicts.append({"code": "ASSET_NOT_FOUND", "message": "部分素材不存在"})
    # 批量移入回收站：有引用或已在回收站的素材跳过，不阻塞整批
    skipped: list[dict[str, Any]] = []
    eligible = list(found)
    detach_items = 0
    if target_status == "trash":
        from backend.app.domain.assets import queries as asset_queries

        detach = bool(payload.get("detach"))
        eligible = []
        for asset in found:
            if asset.status == "trash":
                skipped.append({"asset_id": asset.id, "code": "ALREADY_TRASHED", "message": "已在回收站"})
                continue
            cover = session.execute(
                select(Product.id).where(Product.cover_asset_id == asset.id).limit(1)
            ).first()
            if cover is not None:
                skipped.append(
                    {
                        "asset_id": asset.id,
                        "code": "COVER_IN_USE",
                        "message": "是产品封面图，请先在产品资料里更换封面",
                    }
                )
                continue
            usage = asset_queries.usage_by_asset(session, [asset.id])[asset.id]
            if usage["in_use"]:
                if not detach:
                    skipped.append(
                        {
                            "asset_id": asset.id,
                            "code": "ASSET_IN_USE",
                            "message": "仍被素材组或产品封面引用，需先解除引用",
                        }
                    )
                    continue
                detach_items += len(usage["image_set_items"])
            eligible.append(asset)
    return {
        "can_apply": not conflicts,
        "changes": len(eligible),
        "affected_asins": [],
        "other_asins_unchanged": [],
        "conflicts": conflicts,
        "skipped": skipped,
        "detach_items": detach_items,
        "_preconditions": {},
    }


def apply_asset_status(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    target_status = payload["target_status"]
    asset_ids = sorted(set(payload["asset_ids"]))
    changed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    if target_status == "trash":
        from backend.app.domain.assets import queries as asset_queries
        from backend.app.domain.assets.service import trash_asset

        detach = bool(payload.get("detach"))
        for asset in session.execute(select(Asset).where(Asset.id.in_(asset_ids))).scalars():
            if asset.status == "trash":
                skipped.append({"asset_id": asset.id, "code": "ALREADY_TRASHED", "message": "已在回收站"})
                continue
            cover = session.execute(
                select(Product.id).where(Product.cover_asset_id == asset.id).limit(1)
            ).first()
            if cover is not None:
                skipped.append(
                    {"asset_id": asset.id, "code": "COVER_IN_USE", "message": "是产品封面图，已跳过"}
                )
                continue
            if asset_queries.usage_by_asset(session, [asset.id])[asset.id]["in_use"]:
                if not detach:
                    skipped.append(
                        {"asset_id": asset.id, "code": "ASSET_IN_USE", "message": "仍被引用，已跳过"}
                    )
                    continue
                now = utcnow()
                for item in session.execute(
                    select(ImageSetItem).where(
                        ImageSetItem.asset_id == asset.id, ImageSetItem.removed_at.is_(None)
                    )
                ).scalars():
                    item.removed_at = now
                    item.updated_at = now
                session.flush()
            trash_asset(session, asset_id=asset.id, actor=actor, channel="web")
            changed.append({"asset_id": asset.id, "from": "library", "to": "trash"})
        session.flush()
        audit(
            session,
            actor=actor,
            channel="web",
            operation="asset.set_status",
            target={"asset_ids": asset_ids},
            change={"target_status": target_status, "changed": changed, "skipped": skipped},
        )
        return {"asset_ids": asset_ids, "target_status": target_status, "changed": changed, "skipped": skipped}

    for asset in session.execute(select(Asset).where(Asset.id.in_(asset_ids))).scalars():
        if asset.status == "trash":
            skipped.append({"asset_id": asset.id, "code": "ALREADY_TRASHED", "message": "回收站素材不能直接改状态"})
            continue
        old = asset.status
        asset.status = target_status
        asset.updated_at = utcnow()
        changed.append({"asset_id": asset.id, "from": old, "to": target_status})
    session.flush()
    audit(
        session,
        actor=actor,
        channel="web",
        operation="asset.set_status",
        target={"asset_ids": asset_ids},
        change={"target_status": target_status, "changed": changed, "skipped": skipped},
    )
    return {"asset_ids": asset_ids, "target_status": target_status, "changed": changed, "skipped": skipped}


def _with_action(fn):
    """把 operation 名中的 action 注入 payload（payload 显式 action 优先）。"""

    def wrapper(session: Session, payload: dict[str, Any], *args, **kwargs):
        return fn(session, payload, *args, **kwargs)

    return wrapper


def register_operations() -> None:
    """向 plans 注册本模块操作（由 domain/operations.py 调用）。"""
    from backend.app.domain.plans import register_operation

    def _bind(action: str, preview_fn, apply_fn):
        def _preview(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
            return preview_fn(session, {**payload, "action": action}, actor)

        def _apply(
            session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str
        ) -> dict[str, Any]:
            return apply_fn(session, {**payload, "action": action}, preconditions, actor)

        return _preview, _apply

    register_operation("asset_set.attach", preview_attach, apply_attach)
    register_operation("asset_set.replace", preview_replace, apply_replace)
    register_operation("asset_set.reorder", preview_reorder, apply_reorder)
    register_operation("asset_set.remove_items", preview_remove_items, apply_remove_items)
    register_operation("asset_set.reuse", preview_reuse, apply_reuse)
    for action in ("create", "rename", "remove"):
        preview_fn, apply_fn = _bind(action, preview_ap_module, apply_ap_module)
        register_operation(f"ap_module.{action}", preview_fn, apply_fn)
    for action in ("assign", "transfer", "unassign"):
        preview_fn, apply_fn = _bind(action, preview_asin, apply_asin)
        register_operation(f"asin.{action}", preview_fn, apply_fn)
    register_operation("asset.set_status", preview_asset_status, apply_asset_status)
    register_operation("asset_set.attach_batch", preview_attach_batch, apply_attach_batch)
    register_operation("image_set.delete", preview_delete_set, apply_delete_set)


def unregister_operations_for_tests() -> None:  # pragma: no cover
    pass


_ = (json_loads, Invalid)


# ---------------------------------------------------------------- attach_batch


BATCH_TARGET_KINDS = {"existing_set", "new_set", "new_scene"}


def _batch_target(session: Session, payload: dict[str, Any]) -> tuple[dict[str, Any], Any, Any, Any, list[dict[str, Any]]]:
    """解析并校验三种目标形态，返回 (info, scene, product, image_set, conflicts)。"""
    target = payload.get("target") or {}
    kind = target.get("kind")
    conflicts: list[dict[str, Any]] = []
    info: dict[str, Any] = {"kind": kind}
    scene = product = image_set = None
    if kind not in BATCH_TARGET_KINDS:
        conflicts.append({"code": "INVALID_TARGET", "message": "target.kind 只能是 existing_set/new_set/new_scene"})
        return info, scene, product, image_set, conflicts
    if kind == "existing_set":
        set_id = target.get("set_id")
        if not set_id:
            conflicts.append({"code": "TARGET_REQUIRED", "message": "existing_set 需要 set_id"})
        else:
            image_set = session.get(ImageSet, set_id)
            if image_set is None:
                conflicts.append({"code": "SET_NOT_FOUND", "message": "目标素材组不存在"})
            else:
                scene = session.get(Scene, image_set.scene_id)
                product = session.get(Product, scene.sku_id) if scene else None
                info.update({"set_id": image_set.id, "scene_id": scene.id, "scene_name": scene.name})
                info["sku_code"] = product.sku_code if product else ""
        for extra in ("scene_id", "sku_id", "scene_name"):
            if target.get(extra):
                conflicts.append({"code": "TARGET_EXCLUSIVE", "message": "existing_set 不能同时指定新建字段"})
    elif kind == "new_set":
        scene = session.get(Scene, target.get("scene_id") or "")
        if scene is None:
            conflicts.append({"code": "SCENE_NOT_FOUND", "message": "目标场景不存在"})
        else:
            product = session.get(Product, scene.sku_id)
            info.update({"scene_id": scene.id, "scene_name": scene.name, "new_set": True})
            info["sku_code"] = product.sku_code if product else ""
    else:  # new_scene
        product = session.get(Product, target.get("sku_id") or "")
        name = display_name(str(target.get("scene_name") or ""))
        if product is None:
            conflicts.append({"code": "PRODUCT_NOT_FOUND", "message": "目标 SKU 不存在"})
        elif not name:
            conflicts.append({"code": "SCENE_NAME_REQUIRED", "message": "新场景需要名称"})
        else:
            existing = session.execute(
                select(Scene).where(Scene.sku_id == product.id, Scene.name_key == normalize_key(name))
            ).scalar_one_or_none()
            if existing is not None:
                info["existing_scene"] = {"id": existing.id, "name": existing.name}
                conflicts.append(
                    {
                        "code": "SCENE_EXISTS",
                        "message": f"同一 SKU 下已有同名场景「{existing.name}」，请确认使用已有场景还是换名",
                    }
                )
        info.update(
            {
                "sku_id": product.id if product else "",
                "sku_code": product.sku_code if product else "",
                "new_scene": True,
                "new_set": True,
            }
        )
    return info, scene, product, image_set, conflicts


def _batch_modules(session: Session, payload: dict[str, Any], set_id: str | None) -> tuple[dict[str, dict], list[dict], list[dict]]:
    """校验新模块与已有模块引用，返回 (key→描述, 新模块列表, conflicts)。"""
    conflicts: list[dict[str, Any]] = []
    new_modules = payload.get("new_modules") or []
    keys: dict[str, dict] = {}
    created: list[dict] = []
    for entry in new_modules:
        key = str(entry.get("key") or "").strip()
        title = display_name(str(entry.get("title") or ""))
        if not key:
            conflicts.append({"code": "MODULE_KEY_REQUIRED", "message": "新模块需要 key"})
            continue
        if key in keys:
            conflicts.append({"code": "DUPLICATE_MODULE_KEY", "message": f"新模块 key 重复：{key}"})
            continue
        if not title:
            conflicts.append({"code": "MODULE_TITLE_REQUIRED", "message": f"新模块 {key} 需要标题"})
            continue
        keys[key] = {"key": key, "title": title}
        created.append({"key": key, "title": title})

    used_ids: set[str] = set()
    used_keys: set[str] = set()
    positions: set[tuple[str, str]] = set()
    for entry in payload.get("assets") or []:
        if entry.get("type") != AP_TYPE:
            continue
        device = entry.get("device")
        module_id = entry.get("module_id")
        module_key = entry.get("module_key")
        if device not in {"pc", "mobile"}:
            conflicts.append({"code": "INVALID_DEVICE", "message": "A+ 行必须指定 device=pc/mobile"})
            continue
        if bool(module_id) == bool(module_key):
            conflicts.append({"code": "MODULE_REF_REQUIRED", "message": "A+ 行必须在 module_id 与 module_key 中二选一"})
            continue
        if module_key:
            if module_key not in keys:
                conflicts.append({"code": "UNKNOWN_MODULE_KEY", "message": f"未声明的新模块 key：{module_key}"})
            used_keys.add(str(module_key))
            position_key = (f"key:{module_key}", str(device))
        else:
            if set_id is None:
                conflicts.append({"code": "MODULE_NOT_FOUND", "message": "新建目标不能引用已有模块 ID"})
                continue
            module = session.get(ApModule, str(module_id))
            if module is None or module.image_set_id != set_id or module.removed_at is not None:
                conflicts.append({"code": "INVALID_MODULE", "message": "A+ 模块不属于目标组或已删除"})
                continue
            used_ids.add(str(module_id))
            position_key = (f"id:{module_id}", str(device))
        if position_key in positions:
            conflicts.append({"code": "DUPLICATE_AP_POSITION", "message": "同一模块同一端在本次提交中重复"})
        positions.add(position_key)

    for key in keys:
        if key not in used_keys:
            conflicts.append({"code": "UNUSED_MODULE_KEY", "message": f"新模块 {key} 没有任何图片使用"})
    return keys, created, conflicts


def preview_attach_batch(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    info, _scene, _product, image_set, conflicts = _batch_target(session, payload)
    assets = payload.get("assets") or []
    if not assets:
        conflicts.append({"code": "ASSETS_REQUIRED", "message": "至少需要一张图片"})
    _keys, created_modules, module_conflicts = _batch_modules(session, payload, image_set.id if image_set else None)
    conflicts.extend(module_conflicts)

    affected: list[str] = []
    unchanged: list[str] = []
    split = False
    if image_set is not None:
        scope = _shared_scope(
            session, image_set.id, payload.get("shared_policy"), payload.get("selected_asins"), for_write=True
        )
        conflicts.extend(scope["conflicts"])
        affected = scope["affected_asins"]
        unchanged = scope["other_asins_unchanged"]
        split = scope["split"]

    asset_ids = [str(entry.get("asset_id") or "") for entry in assets]
    found = {
        asset.id
        for asset in session.execute(select(Asset).where(Asset.id.in_(asset_ids))).scalars()
    } if asset_ids else set()
    for asset_id in asset_ids:
        if asset_id not in found:
            conflicts.append({"code": "ASSET_NOT_FOUND", "message": "素材不存在", "asset_id": asset_id})

    placement = [
        {
            "asset_id": entry.get("asset_id"),
            "type": entry.get("type"),
            "device": entry.get("device"),
            "module_key": entry.get("module_key"),
            "module_id": entry.get("module_id"),
        }
        for entry in assets
    ]
    return {
        "can_apply": not conflicts,
        "changes": len(assets),
        "affected_asins": affected,
        "other_asins_unchanged": unchanged,
        "split_required": split,
        "conflicts": conflicts,
        "target": info,
        "new_modules": created_modules,
        "placement": placement,
        "_preconditions": {
            **_preconditions(payload, image_set.id if image_set else ""),
            **({"expected_revisions": payload["expected_revisions"]} if payload.get("expected_revisions") else {}),
        },
    }


def apply_attach_batch(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    _verify_revisions(session, preconditions)
    info, scene, product, image_set, conflicts = _batch_target(session, payload)
    if conflicts:
        raise Conflict("INVALID_TARGET", "目标不合法", conflicts=conflicts)
    assets = payload["assets"]
    _keys, _created, module_conflicts = _batch_modules(session, payload, image_set.id if image_set else None)
    if module_conflicts:
        raise Conflict("INVALID_BATCH", "提交内容不合法", conflicts=module_conflicts)

    now = utcnow()
    created_objects: dict[str, Any] = {}
    new_set_id: str | None = None

    if info["kind"] == "existing_set":
        scope = _shared_scope(
            session, image_set.id, payload.get("shared_policy"), payload.get("selected_asins"), for_write=True
        )
        if not scope["can_apply"]:
            raise Conflict("SHARED_SCOPE_CONFLICT", "共享影响未明确", conflicts=scope["conflicts"])
        target_set = _materialize_target_set(session, scope, actor=actor)
        if scope["split"]:
            new_set_id = target_set.id
        affected = scope["affected_asins"]
        unchanged = scope["other_asins_unchanged"]
    else:
        if info["kind"] == "new_scene":
            scene = Scene(
                id=new_id(),
                sku_id=product.id,
                name=display_name(str(payload["target"].get("scene_name") or "")),
                name_key=normalize_key(display_name(str(payload["target"].get("scene_name") or ""))),
                note="",
                sort_order=_next_scene_order(session, product.id),
                created_at=now,
                updated_at=now,
            )
            session.add(scene)
            session.flush()
            created_objects["scene"] = {"id": scene.id, "name": scene.name}
        target_set = ImageSet(
            id=new_id(),
            scene_id=scene.id,
            optional_label=(str(payload["target"].get("label") or "").strip() or None),
            revision=1,
            created_at=now,
            updated_at=now,
        )
        session.add(target_set)
        session.flush()
        created_objects["set"] = {"id": target_set.id}
        affected, unchanged = [], []

    module_ids: dict[str, str] = {}
    for entry in payload.get("new_modules") or []:
        module = ApModule(
            id=new_id(),
            image_set_id=target_set.id,
            title=display_name(str(entry.get("title") or ""))[:120],
            sort_order=_next_module_order(session, target_set.id),
            created_at=now,
            updated_at=now,
        )
        session.add(module)
        session.flush()
        module_ids[str(entry["key"])] = module.id
    if module_ids:
        created_objects["modules"] = [{"key": key, "id": value} for key, value in module_ids.items()]

    created_items: list[dict[str, Any]] = []
    ordered: dict[str, int] = {}
    changed_assets: list[str] = []
    for entry in assets:
        item_type = entry["type"]
        if item_type == AP_TYPE:
            module_id = module_ids.get(str(entry.get("module_key") or "")) or str(entry.get("module_id"))
            kwargs: dict[str, Any] = {"sort_order": None, "module_id": module_id, "device": entry["device"]}
        else:
            if item_type not in ordered:
                ordered[item_type] = _next_normal_order(session, target_set.id, item_type)
            kwargs = {"sort_order": ordered[item_type]}
            ordered[item_type] += 1
        item = ImageSetItem(
            id=new_id(),
            image_set_id=target_set.id,
            asset_id=str(entry["asset_id"]),
            type=item_type,
            title=str(entry.get("title") or "")[:200],
            created_at=now,
            updated_at=now,
            **kwargs,
        )
        session.add(item)
        session.flush()
        created_items.append({"id": item.id, "asset_id": item.asset_id, "type": item.type, "device": item.device})
        asset = session.get(Asset, item.asset_id)
        if asset is not None and asset.status == "unclassified":
            asset.status = "library"
            asset.updated_at = now
            changed_assets.append(asset.id)

    bump_revision(target_set)
    audit(
        session,
        actor=actor,
        channel="web",
        operation="asset_set.attach_batch",
        target={"set_id": target_set.id, "kind": info["kind"]},
        change={"items": created_items, "new_modules": len(module_ids), "assets_library": changed_assets},
    )
    session.flush()
    return {
        "set_id": target_set.id,
        "new_set_id": new_set_id,
        "affected_asins": affected,
        "other_asins_unchanged": unchanged,
        "created": created_items,
        "created_objects": created_objects,
        "assets_status_changed": changed_assets,
    }


def _next_scene_order(session: Session, sku_id: str) -> int:
    value = session.execute(select(func.max(Scene.sort_order)).where(Scene.sku_id == sku_id)).scalar()
    return int(value or 0) + 1


# ---------------------------------------------------------------- 删除素材组


def preview_delete_set(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    """删除素材组：硬删组本身与组内引用/模块/ASIN 关联，素材留在素材库。"""
    set_id = payload.get("set_id")
    conflicts: list[dict[str, Any]] = []
    if not set_id:
        raise BadRequest("BAD_REQUEST", "set_id 必填")
    image_set = session.get(ImageSet, set_id)
    summary: dict[str, Any] = {"set_id": set_id, "exists": image_set is not None}
    asins: list[str] = []
    if image_set is None:
        conflicts.append({"code": "SET_NOT_FOUND", "message": "素材组不存在", "set_id": set_id})
    else:
        scene = session.get(Scene, image_set.scene_id)
        product = session.get(Product, scene.sku_id) if scene else None
        items = _active_items(session, image_set.id)
        modules = _active_modules(session, image_set.id)
        asins = _scene_asins(session, image_set.id)
        summary.update(
            {
                "scene_name": scene.name if scene else "",
                "sku_code": product.sku_code if product else "",
                "product_name": product.product_name if product else "",
                "item_count": len(items),
                "module_count": len(modules),
                "asins": asins,
            }
        )
    return {
        "can_apply": not conflicts,
        "changes": 1,
        "affected_asins": asins,
        "other_asins_unchanged": [],
        "conflicts": conflicts,
        "summary": summary,
        "_preconditions": {},
    }


def apply_delete_set(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    set_id = payload["set_id"]
    image_set = session.get(ImageSet, set_id)
    if image_set is None:
        raise NotFound("SET_NOT_FOUND", "素材组不存在", set_id=set_id)
    scene = session.get(Scene, image_set.scene_id)
    product = session.get(Product, scene.sku_id) if scene else None
    items = _active_items(session, image_set.id)
    modules = _active_modules(session, image_set.id)
    asins = _scene_asins(session, image_set.id)
    snapshot = {
        "set_id": image_set.id,
        "scene_id": image_set.scene_id,
        "optional_label": image_set.optional_label,
        "sku_code": product.sku_code if product else "",
        "scene_name": scene.name if scene else "",
        "asins": asins,
        "items": [{"id": item.id, "asset_id": item.asset_id, "type": item.type} for item in items],
        "modules": [{"id": module.id, "title": module.title} for module in modules],
    }
    item_ids = session.execute(
        select(ImageSetItem.id).where(ImageSetItem.image_set_id == image_set.id)
    ).scalars().all()
    session.query(TrashEntry).filter(
        TrashEntry.entity_type == "item", TrashEntry.entity_id.in_(item_ids)
    ).delete(synchronize_session=False) if item_ids else None
    session.query(ImageSetItem).filter(ImageSetItem.image_set_id == image_set.id).delete(
        synchronize_session=False
    )
    module_ids = list(
        session.execute(select(ApModule.id).where(ApModule.image_set_id == image_set.id)).scalars().all()
    )
    if module_ids:
        # 组内已在回收站的 A+ 模块会随组一起硬删，对应的回收站条目必须同步清掉，否则成为孤儿记录
        session.query(TrashEntry).filter(
            TrashEntry.entity_type == "ap_module", TrashEntry.entity_id.in_(module_ids)
        ).delete(synchronize_session=False)
    session.query(ApModule).filter(ApModule.image_set_id == image_set.id).delete(
        synchronize_session=False
    )
    session.query(ImageSetAsin).filter(ImageSetAsin.image_set_id == image_set.id).delete(
        synchronize_session=False
    )
    session.delete(image_set)
    session.flush()
    audit(
        session,
        actor=actor,
        channel="web",
        operation="image_set.delete",
        target={"set_id": set_id},
        change={"deleted": snapshot},
    )
    session.flush()
    return {"set_id": set_id, "deleted": True, "items": len(item_ids), "modules": len(modules), "asins": asins}

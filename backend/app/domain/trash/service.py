"""回收站：列出软删对象、恢复（校验原位置、原图与顺序冲突）。

P0 不自动永久清理；原图字节在恢复前不会被删除。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.envelope import json_loads
from backend.app.db.models import (
    ApModule,
    Asset,
    ImageSet,
    ImageSetItem,
    TrashEntry,
)
from backend.app.db.session import utcnow
from backend.app.domain.common import audit, commit_now
from backend.app.errors import BadRequest, Conflict, NotFound

ENTITY_TYPES = ("asset", "item", "ap_module")


def _entry_to_dict(entry: TrashEntry) -> dict[str, Any]:
    snapshot = json_loads(entry.snapshot_json, {})
    return {
        "id": entry.id,
        "entity_type": entry.entity_type,
        "entity_id": entry.entity_id,
        "removed_at": entry.removed_at,
        "restored_at": entry.restored_at,
        "snapshot": snapshot,
        "context": snapshot.get("context", {}),
    }


def list_trash(
    session: Session,
    *,
    entity_type: str | None = None,
    offset: int = 0,
    limit: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    stmt = select(TrashEntry).where(TrashEntry.restored_at.is_(None))
    count_stmt = select(func.count()).select_from(TrashEntry).where(TrashEntry.restored_at.is_(None))
    if entity_type:
        if entity_type not in ENTITY_TYPES:
            raise BadRequest("INVALID_ENTITY_TYPE", "entity_type 只能是 asset/item/ap_module")
        stmt = stmt.where(TrashEntry.entity_type == entity_type)
        count_stmt = count_stmt.where(TrashEntry.entity_type == entity_type)
    total = session.execute(count_stmt).scalar_one()
    rows = session.execute(
        stmt.order_by(TrashEntry.removed_at.desc()).offset(offset).limit(limit)
    ).scalars().all()
    items = [_entry_to_dict(entry) for entry in rows]
    # 回收站中的资产（可能由上传/状态操作直接置入），按资产记录补充
    if entity_type in (None, "asset"):
        assets = session.execute(
            select(Asset).where(Asset.status == "trash").order_by(Asset.deleted_at.desc())
        ).scalars().all()
        covered = {item["entity_id"] for item in items if item["entity_type"] == "asset"}
        for asset in assets:
            if asset.id in covered:
                continue
            items.append(
                {
                    "id": None,
                    "entity_type": "asset",
                    "entity_id": asset.id,
                    "removed_at": asset.deleted_at,
                    "restored_at": None,
                    "snapshot": {"asset": {"id": asset.id, "original_name": asset.original_name}},
                    "context": {
                        "original_name": asset.original_name,
                        "display_width": asset.display_width,
                        "display_height": asset.display_height,
                    },
                }
            )
    return items, int(total) + max(0, len(items) - int(total))


def _restore_item(session: Session, entry: TrashEntry, snapshot: dict[str, Any]) -> dict[str, Any]:
    item = session.get(ImageSetItem, entry.entity_id)
    if item is None:
        raise Conflict("RESTORE_ITEM_MISSING", "原图片引用记录已不存在", item_id=entry.entity_id)
    item_data = snapshot.get("item", {})
    image_set = session.get(ImageSet, item_data.get("image_set_id") or item.image_set_id)
    if image_set is None:
        raise Conflict("RESTORE_SET_MISSING", "原素材组不存在", set_id=item_data.get("image_set_id"))
    asset = session.get(Asset, item_data.get("asset_id") or item.asset_id)
    if asset is None or asset.status == "trash":
        raise Conflict("RESTORE_ASSET_MISSING", "原图不可用（不存在或仍在回收站）", asset_id=item.asset_id)
    if item.type == "ap":
        module = session.get(ApModule, item.module_id) if item.module_id else None
        if module is None or module.removed_at is not None:
            raise Conflict("RESTORE_MODULE_MISSING", "A+ 模块不可用", module_id=item.module_id)
    else:
        occupied = session.execute(
            select(ImageSetItem.id).where(
                ImageSetItem.image_set_id == item.image_set_id,
                ImageSetItem.type == item.type,
                ImageSetItem.sort_order == item.sort_order,
                ImageSetItem.removed_at.is_(None),
            )
        ).scalar_one_or_none()
        if occupied is not None:
            max_order = session.execute(
                select(func.max(ImageSetItem.sort_order)).where(
                    ImageSetItem.image_set_id == item.image_set_id,
                    ImageSetItem.type == item.type,
                    ImageSetItem.removed_at.is_(None),
                )
            ).scalar()
            item.sort_order = int(max_order) + 1 if max_order is not None else 0
    item.removed_at = None
    item.updated_at = utcnow()
    session.flush()
    return {"entity_type": "item", "entity_id": item.id, "set_id": item.image_set_id, "rescheduled": True}


def _restore_module(session: Session, entry: TrashEntry) -> dict[str, Any]:
    module = session.get(ApModule, entry.entity_id)
    if module is None:
        raise Conflict("RESTORE_MODULE_MISSING", "A+ 模块记录已不存在", module_id=entry.entity_id)
    if module.removed_at is None:
        return {"entity_type": "ap_module", "entity_id": module.id, "already_active": True}
    occupied = session.execute(
        select(ApModule.id).where(
            ApModule.image_set_id == module.image_set_id,
            ApModule.sort_order == module.sort_order,
            ApModule.removed_at.is_(None),
        )
    ).scalar_one_or_none()
    if occupied is not None:
        max_order = session.execute(
            select(func.max(ApModule.sort_order)).where(
                ApModule.image_set_id == module.image_set_id, ApModule.removed_at.is_(None)
            )
        ).scalar()
        module.sort_order = int(max_order) + 1 if max_order is not None else 0
    module.removed_at = None
    module.updated_at = utcnow()
    session.flush()
    return {"entity_type": "ap_module", "entity_id": module.id, "set_id": module.image_set_id}


def _restore_asset(session: Session, entry: TrashEntry | None, asset_id: str) -> dict[str, Any]:
    asset = session.get(Asset, asset_id)
    if asset is None:
        raise Conflict("RESTORE_ASSET_MISSING", "素材记录不存在", asset_id=asset_id)
    if asset.status != "trash":
        return {"entity_type": "asset", "entity_id": asset.id, "already_active": True}
    asset.status = "library"
    asset.deleted_at = None
    asset.updated_at = utcnow()
    session.flush()
    return {"entity_type": "asset", "entity_id": asset.id, "status": "library"}


def restore_entries(
    session: Session,
    *,
    entry_ids: list[str],
    asset_ids: list[str] | None = None,
    actor: str,
    channel: str,
) -> dict[str, Any]:
    entries: list[TrashEntry] = []
    for entry_id in entry_ids:
        entry = session.get(TrashEntry, entry_id)
        if entry is None:
            raise NotFound("TRASH_ENTRY_NOT_FOUND", "回收站记录不存在", entry_id=entry_id)
        if entry.restored_at is not None:
            continue
        entries.append(entry)
    # 先恢复 A+ 模块，再恢复其端引用，最后资产
    order = {"ap_module": 0, "item": 1, "asset": 2}
    entries.sort(key=lambda item: order.get(item.entity_type, 9))
    restored: list[dict[str, Any]] = []
    now = utcnow()
    for entry in entries:
        snapshot = json_loads(entry.snapshot_json, {})
        if entry.entity_type == "item":
            result = _restore_item(session, entry, snapshot)
        elif entry.entity_type == "ap_module":
            result = _restore_module(session, entry)
        else:
            result = _restore_asset(session, entry, entry.entity_id)
        entry.restored_at = now
        restored.append(result)
    for asset_id in asset_ids or []:
        restored.append(_restore_asset(session, None, asset_id))
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="trash.restore",
        target={"entry_ids": entry_ids, "asset_ids": asset_ids or []},
        change={"restored": restored},
    )
    commit_now(session)
    return {"restored": restored, "count": len(restored)}


def preview_restore(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    entry_ids = payload.get("trash_entry_ids") or payload.get("entry_ids") or []
    asset_ids = payload.get("asset_ids") or []
    conflicts: list[dict[str, Any]] = []
    if not entry_ids and not asset_ids:
        conflicts.append({"code": "NOTHING_TO_RESTORE", "message": "需要 entry_ids 或 asset_ids"})
    # 同批次中将被恢复的 A+ 模块，视为恢复后可用
    restoring_modules: set[str] = set()
    for entry_id in entry_ids:
        candidate = session.get(TrashEntry, entry_id)
        if candidate is not None and candidate.entity_type == "ap_module" and candidate.restored_at is None:
            restoring_modules.add(candidate.entity_id)
    for entry_id in entry_ids:
        entry = session.get(TrashEntry, entry_id)
        if entry is None:
            conflicts.append({"code": "TRASH_ENTRY_NOT_FOUND", "message": "回收站记录不存在", "entry_id": entry_id})
        elif entry.restored_at is not None:
            conflicts.append({"code": "ALREADY_RESTORED", "message": "已恢复", "entry_id": entry_id})
        else:
            snapshot = json_loads(entry.snapshot_json, {})
            if entry.entity_type == "item":
                item_data = snapshot.get("item", {}) or {}
                asset_id = item_data.get("asset_id")
                asset = session.get(Asset, asset_id) if asset_id else None
                if asset is None or asset.status == "trash":
                    conflicts.append(
                        {"code": "RESTORE_ASSET_MISSING", "message": "原图不可用", "entry_id": entry_id}
                    )
                module_id = item_data.get("module_id")
                if item_data.get("type") == "ap" and module_id and module_id not in restoring_modules:
                    module = session.get(ApModule, module_id)
                    if module is None or module.removed_at is not None:
                        conflicts.append(
                            {
                                "code": "RESTORE_MODULE_MISSING",
                                "message": "A+ 模块尚未恢复，请先恢复模块",
                                "entry_id": entry_id,
                                "module_id": module_id,
                            }
                        )
    return {
        "can_apply": not conflicts,
        "changes": len(entry_ids) + len(asset_ids),
        "affected_asins": [],
        "other_asins_unchanged": [],
        "conflicts": conflicts,
        "_preconditions": {},
    }


def apply_restore(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    return restore_entries(
        session,
        entry_ids=payload.get("trash_entry_ids") or payload.get("entry_ids") or [],
        asset_ids=payload.get("asset_ids") or [],
        actor=actor,
        channel="web",
    )


def register_operations() -> None:
    from backend.app.domain.plans import register_operation

    register_operation("trash.restore", preview_restore, apply_restore)


def purge_trash_entries(
    session: Session,
    *,
    entries: list[dict[str, Any]],
    actor: str,
    channel: str = "web",
) -> dict[str, Any]:
    """永久清理回收站中的组内图片与 A+ 模块（素材走 /assets/purge，连同原图处理）。"""
    deleted: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for raw in entries:
        entity_type = str(raw.get("entity_type") or "")
        entity_id = str(raw.get("entity_id") or "")
        if entity_type == "asset":
            skipped.append(
                {
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "code": "USE_ASSET_PURGE",
                    "message": "素材请使用素材库的永久删除（会同时清理原图）",
                }
            )
            continue
        if entity_type not in ENTITY_TYPES:
            skipped.append(
                {"entity_type": entity_type, "entity_id": entity_id, "code": "INVALID_TYPE", "message": "类型不支持"}
            )
            continue
        if entity_type == "ap_module":
            module = session.get(ApModule, entity_id)
            if module is None:
                # 旧版本删除素材组时留下的孤儿条目：模块行已不存在，只清掉这条回收站记录
                entry = (
                    session.query(TrashEntry)
                    .filter(TrashEntry.entity_type == "ap_module", TrashEntry.entity_id == entity_id)
                    .first()
                )
                if entry is None:
                    skipped.append(
                        {
                            "entity_type": entity_type,
                            "entity_id": entity_id,
                            "code": "MODULE_NOT_IN_TRASH",
                            "message": "A+ 模块不存在或未在回收站",
                        }
                    )
                    continue
                snapshot = json_loads(entry.snapshot_json, {}) or {}
                title = (snapshot.get("module") or {}).get("title") or entity_id[:8]
                session.delete(entry)
                session.flush()
                deleted.append(
                    {"entity_type": "ap_module", "entity_id": entity_id, "title": title, "items": 0, "orphan": True}
                )
                continue
            if module.removed_at is None:
                skipped.append(
                    {
                        "entity_type": entity_type,
                        "entity_id": entity_id,
                        "code": "MODULE_NOT_IN_TRASH",
                        "message": "A+ 模块不存在或未在回收站",
                    }
                )
                continue
            item_ids = [
                row[0]
                for row in session.execute(
                    select(ImageSetItem.id).where(ImageSetItem.module_id == module.id)
                ).all()
            ]
            if item_ids:
                session.query(TrashEntry).filter(
                    TrashEntry.entity_type == "item", TrashEntry.entity_id.in_(item_ids)
                ).delete(synchronize_session=False)
                session.query(ImageSetItem).filter(ImageSetItem.module_id == module.id).delete(
                    synchronize_session=False
                )
            session.query(TrashEntry).filter(
                TrashEntry.entity_type == "ap_module", TrashEntry.entity_id == module.id
            ).delete(synchronize_session=False)
            session.delete(module)
            session.flush()
            deleted.append(
                {"entity_type": "ap_module", "entity_id": entity_id, "title": module.title, "items": len(item_ids)}
            )
            continue
        item = session.get(ImageSetItem, entity_id)
        if item is None:
            entry = (
                session.query(TrashEntry)
                .filter(TrashEntry.entity_type == "item", TrashEntry.entity_id == entity_id)
                .first()
            )
            if entry is not None:
                session.delete(entry)
                session.flush()
                deleted.append({"entity_type": "item", "entity_id": entity_id, "orphan": True})
                continue
        if item is None or item.removed_at is None:
            skipped.append(
                {
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "code": "ITEM_NOT_IN_TRASH",
                    "message": "组内图片不存在或未在回收站",
                }
            )
            continue
        session.query(TrashEntry).filter(
            TrashEntry.entity_type == "item", TrashEntry.entity_id == item.id
        ).delete(synchronize_session=False)
        session.delete(item)
        session.flush()
        deleted.append({"entity_type": "item", "entity_id": entity_id})

    if deleted:
        audit(
            session,
            actor=actor,
            channel=channel,
            operation="trash.purge",
            target={"entries": [item["entity_id"] for item in deleted]},
            change={"deleted": deleted, "skipped": skipped},
        )
        session.flush()
    return {"deleted": deleted, "skipped": skipped}

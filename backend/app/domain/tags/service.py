"""标签词典与批量打标：单图/批量增删、重命名、合并、删除影响预览。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.db.models import Asset, AssetTag, Tag
from backend.app.db.session import utcnow
from backend.app.domain.common import audit, commit_now, display_name, new_id, normalize_key
from backend.app.errors import BadRequest, Conflict, NotFound


def tag_to_dict(tag: Tag, asset_count: int = 0) -> dict[str, Any]:
    return {
        "id": tag.id,
        "name": tag.name,
        "color": tag.color,
        "asset_count": int(asset_count),
        "created_at": tag.created_at,
        "updated_at": tag.updated_at,
    }


def list_tags(session: Session, *, q: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
    stmt = (
        select(Tag, func.count(AssetTag.asset_id))
        .outerjoin(AssetTag, AssetTag.tag_id == Tag.id)
        .group_by(Tag.id)
        .order_by(Tag.name)
        .limit(limit)
    )
    term = (q or "").strip()
    if term:
        stmt = stmt.where(Tag.name.like(f"%{term}%"))
    return [tag_to_dict(tag, count) for tag, count in session.execute(stmt).all()]


def _tag_or_404(session: Session, tag_id: str) -> Tag:
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise NotFound("TAG_NOT_FOUND", "标签不存在", tag_id=tag_id)
    return tag


def create_tag(
    session: Session, *, name: str, color: str | None, actor: str, channel: str
) -> dict[str, Any]:
    display = display_name(name)
    key = normalize_key(display)
    existing = session.execute(select(Tag).where(Tag.name_key == key)).scalar_one_or_none()
    if existing is not None:
        return {**tag_to_dict(existing, _asset_count(session, existing.id)), "reused": True}
    now = utcnow()
    tag = Tag(id=new_id(), name=display, name_key=key, color=(color or None), created_at=now, updated_at=now)
    session.add(tag)
    session.flush()
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="tag.create",
        target={"tag_id": tag.id},
        change={"name": display},
    )
    commit_now(session)
    return {**tag_to_dict(tag, 0), "reused": False}


def _asset_count(session: Session, tag_id: str) -> int:
    return int(
        session.execute(select(func.count()).select_from(AssetTag).where(AssetTag.tag_id == tag_id)).scalar_one()
    )


def _validate_assets(session: Session, asset_ids: list[str]) -> tuple[list[Asset], list[str]]:
    unique = sorted(set(asset_ids))
    found = session.execute(select(Asset).where(Asset.id.in_(unique))).scalars().all()
    missing = [asset_id for asset_id in unique if all(asset.id != asset_id for asset in found)]
    return list(found), missing


def _validate_tags(session: Session, tag_ids: list[str]) -> tuple[list[Tag], list[str]]:
    unique = sorted(set(tag_ids))
    found = session.execute(select(Tag).where(Tag.id.in_(unique))).scalars().all()
    missing = [tag_id for tag_id in unique if all(tag.id != tag_id for tag in found)]
    return list(found), missing


def preview_tag_assets(session: Session, payload: dict[str, Any], actor: str, *, adding: bool) -> dict[str, Any]:
    asset_ids = payload.get("asset_ids") or []
    tag_ids = payload.get("tag_ids") or []
    conflicts: list[dict[str, Any]] = []
    if not asset_ids:
        conflicts.append({"code": "ASSETS_REQUIRED", "message": "asset_ids 不能为空"})
    if not tag_ids:
        conflicts.append({"code": "TAGS_REQUIRED", "message": "tag_ids 不能为空"})
    _assets, missing_assets = _validate_assets(session, asset_ids)
    _tags, missing_tags = _validate_tags(session, tag_ids)
    if missing_assets:
        conflicts.append({"code": "ASSET_NOT_FOUND", "message": "部分素材不存在", "asset_ids": missing_assets})
    if missing_tags:
        conflicts.append({"code": "TAG_NOT_FOUND", "message": "部分标签不存在", "tag_ids": missing_tags})
    existing_pairs: set[tuple[str, str]] = set()
    if asset_ids and tag_ids:
        rows = session.execute(
            select(AssetTag.asset_id, AssetTag.tag_id).where(
                AssetTag.asset_id.in_(sorted(set(asset_ids))), AssetTag.tag_id.in_(sorted(set(tag_ids)))
            )
        ).all()
        existing_pairs = {(row[0], row[1]) for row in rows}
    changes = 0
    for asset_id in set(asset_ids):
        for tag_id in set(tag_ids):
            pair = (asset_id, tag_id)
            if adding and pair not in existing_pairs:
                changes += 1
            if not adding and pair in existing_pairs:
                changes += 1
    return {
        "can_apply": not conflicts,
        "changes": changes,
        "affected_assets": len(set(asset_ids)),
        "affected_tags": len(set(tag_ids)),
        "affected_asins": [],
        "other_asins_unchanged": [],
        "conflicts": conflicts,
        "_preconditions": {},
    }


def apply_tag_assets(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str, *,
                     adding: bool) -> dict[str, Any]:
    asset_ids = sorted(set(payload.get("asset_ids") or []))
    tag_ids = sorted(set(payload.get("tag_ids") or []))
    _assets, missing_assets = _validate_assets(session, asset_ids)
    _tags, missing_tags = _validate_tags(session, tag_ids)
    if missing_assets or missing_tags:
        raise Conflict(
            "TAG_TARGET_INVALID",
            "素材或标签不存在",
            asset_ids=missing_assets,
            tag_ids=missing_tags,
        )
    existing = {
        (row[0], row[1])
        for row in session.execute(
            select(AssetTag.asset_id, AssetTag.tag_id).where(
                AssetTag.asset_id.in_(asset_ids), AssetTag.tag_id.in_(tag_ids)
            )
        ).all()
    }
    now = utcnow()
    added: list[dict[str, str]] = []
    removed: list[dict[str, str]] = []
    for asset_id in asset_ids:
        for tag_id in tag_ids:
            pair = (asset_id, tag_id)
            if adding and pair not in existing:
                session.add(AssetTag(asset_id=asset_id, tag_id=tag_id, created_at=now))
                added.append({"asset_id": asset_id, "tag_id": tag_id})
            elif not adding and pair in existing:
                row = session.get(AssetTag, pair)
                if row is not None:
                    session.delete(row)
                removed.append({"asset_id": asset_id, "tag_id": tag_id})
    session.flush()
    operation = "tags.add" if adding else "tags.remove"
    audit(
        session,
        actor=actor,
        channel="web",
        operation=operation,
        target={"asset_ids": asset_ids, "tag_ids": tag_ids},
        change={"added": len(added), "removed": len(removed)},
    )
    return {
        "asset_ids": asset_ids,
        "tag_ids": tag_ids,
        "added": added,
        "removed": removed,
        "count": len(added) if adding else len(removed),
    }


def preview_rename(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    tag_id = payload.get("tag_id")
    new_name = display_name(payload.get("new_name") or "")
    conflicts: list[dict[str, Any]] = []
    tag = session.get(Tag, tag_id) if tag_id else None
    if tag is None:
        conflicts.append({"code": "TAG_NOT_FOUND", "message": "标签不存在"})
    else:
        key = normalize_key(new_name)
        duplicated = session.execute(
            select(Tag).where(Tag.name_key == key, Tag.id != tag.id)
        ).scalar_one_or_none()
        if duplicated is not None:
            conflicts.append(
                {"code": "DUPLICATE_TAG", "message": "同名标签已存在，请使用合并", "tag_id": duplicated.id}
            )
    return {
        "can_apply": not conflicts,
        "changes": 1 if tag else 0,
        "affected_assets": _asset_count(session, tag.id) if tag else 0,
        "affected_asins": [],
        "other_asins_unchanged": [],
        "before": {"name": tag.name} if tag else None,
        "after": {"name": new_name},
        "conflicts": conflicts,
        "_preconditions": {},
    }


def apply_rename(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    tag = _tag_or_404(session, payload["tag_id"])
    new_name = display_name(payload["new_name"])
    key = normalize_key(new_name)
    duplicated = session.execute(select(Tag).where(Tag.name_key == key, Tag.id != tag.id)).scalar_one_or_none()
    if duplicated is not None:
        raise Conflict("DUPLICATE_TAG", "同名标签已存在", tag_id=duplicated.id)
    old = tag.name
    tag.name = new_name
    tag.name_key = key
    tag.updated_at = utcnow()
    session.flush()
    audit(
        session,
        actor=actor,
        channel="web",
        operation="tags.rename",
        target={"tag_id": tag.id},
        change={"old": old, "new": new_name},
    )
    return {"tag_id": tag.id, "old_name": old, "new_name": new_name}


def preview_merge(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    source_id = payload.get("tag_id")
    target_id = payload.get("target_tag_id")
    conflicts: list[dict[str, Any]] = []
    source = session.get(Tag, source_id) if source_id else None
    target = session.get(Tag, target_id) if target_id else None
    if source is None:
        conflicts.append({"code": "TAG_NOT_FOUND", "message": "源标签不存在"})
    if target is None:
        conflicts.append({"code": "TAG_NOT_FOUND", "message": "目标标签不存在"})
    if source is not None and target is not None and source.id == target.id:
        conflicts.append({"code": "MERGE_SELF", "message": "不能与自身合并"})
    affected = 0
    if source is not None and target is not None:
        affected = session.execute(
            select(func.count()).select_from(AssetTag).where(AssetTag.tag_id == source.id)
        ).scalar_one()
    return {
        "can_apply": not conflicts,
        "changes": int(affected),
        "affected_assets": int(affected),
        "affected_asins": [],
        "other_asins_unchanged": [],
        "conflicts": conflicts,
        "_preconditions": {},
    }


def apply_merge(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    source = _tag_or_404(session, payload["tag_id"])
    target = _tag_or_404(session, payload["target_tag_id"])
    if source.id == target.id:
        raise BadRequest("MERGE_SELF", "不能与自身合并")
    moved = 0
    rows = session.execute(select(AssetTag).where(AssetTag.tag_id == source.id)).scalars().all()
    now = utcnow()
    for row in rows:
        duplicated = session.get(AssetTag, (row.asset_id, target.id))
        if duplicated is None:
            session.delete(row)
            session.add(AssetTag(asset_id=row.asset_id, tag_id=target.id, created_at=now))
            moved += 1
        else:
            session.delete(row)
    session.flush()
    session.delete(source)
    audit(
        session,
        actor=actor,
        channel="web",
        operation="tags.merge",
        target={"source_tag_id": source.id, "target_tag_id": target.id},
        change={"moved_assets": moved},
    )
    return {"source_tag_id": source.id, "target_tag_id": target.id, "moved_assets": moved}


def preview_delete(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    tag_id = payload.get("tag_id")
    tag = session.get(Tag, tag_id) if tag_id else None
    conflicts: list[dict[str, Any]] = []
    if tag is None:
        conflicts.append({"code": "TAG_NOT_FOUND", "message": "标签不存在"})
    affected = session.execute(
        select(func.count()).select_from(AssetTag).where(AssetTag.tag_id == tag_id)
    ).scalar_one() if tag else 0
    return {
        "can_apply": not conflicts,
        "changes": 1 if tag else 0,
        "affected_assets": int(affected),
        "affected_asins": [],
        "other_asins_unchanged": [],
        "conflicts": conflicts,
        "_preconditions": {},
    }


def apply_delete(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    tag = _tag_or_404(session, payload["tag_id"])
    removed = 0
    for row in session.execute(select(AssetTag).where(AssetTag.tag_id == tag.id)).scalars().all():
        session.delete(row)
        removed += 1
    session.flush()
    name = tag.name
    session.delete(tag)
    session.flush()
    audit(
        session,
        actor=actor,
        channel="web",
        operation="tags.delete",
        target={"tag_id": tag.id},
        change={"name": name, "removed_links": removed},
    )
    return {"tag_id": tag.id, "name": name, "removed_links": removed}


def register_operations() -> None:
    from backend.app.domain.plans import register_operation

    def _preview_add(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
        return preview_tag_assets(session, payload, actor, adding=True)

    def _apply_add(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
        return apply_tag_assets(session, payload, preconditions, actor, adding=True)

    def _preview_remove(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
        return preview_tag_assets(session, payload, actor, adding=False)

    def _apply_remove(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
        return apply_tag_assets(session, payload, preconditions, actor, adding=False)

    register_operation("tags.add", _preview_add, _apply_add)
    register_operation("tags.remove", _preview_remove, _apply_remove)
    register_operation("tags.rename", preview_rename, apply_rename)
    register_operation("tags.merge", preview_merge, apply_merge)
    register_operation("tags.delete", preview_delete, apply_delete)

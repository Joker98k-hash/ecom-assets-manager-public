"""素材域服务：上传入库、SHA-256 去重、缩略图状态、引用保护的软删/恢复。

业务不变量：原图按内容 hash 唯一且不可变；有活跃引用（image_set_items）或
products.cover_asset_id 时不得移入回收站；P0 不提供永久删除。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.envelope import current_request_id, json_dumps, json_loads
from backend.app.db.models import Asset, AssetAlias, AssetTag, Job, Tag, TrashEntry
from backend.app.db.session import utcnow
from backend.app.domain.assets import queries
from backend.app.domain.common import audit, bump_revision, display_name, new_id, normalize_key
from backend.app.domain.jobs.service import create_job
from backend.app.errors import ASSET_IN_USE, AppError, Conflict, Invalid
from backend.app.infra import thumbnails
from backend.app.infra.storage import ImageProbe, StagedFile, StorageService

logger = logging.getLogger(__name__)

INITIAL_STATUSES = frozenset({"unclassified", "library", "reference"})
RESTORABLE_STATUSES = frozenset({"unclassified", "library", "reference"})


# ---------------------------------------------------------------------------
# 文件名/标签
# ---------------------------------------------------------------------------


def normalize_original_name(raw: str | None) -> str:
    """只保留文件名本身（浏览器可能提交 fakepath），空名回退。"""
    value = str(raw or "").strip().replace("\\", "/").split("/")[-1].strip()
    if not value:
        return "upload"
    return value[:255]


def resolve_tags(session: Session, names: list[str]) -> list[Tag]:
    tags: list[Tag] = []
    seen: set[str] = set()
    for raw in names:
        key = normalize_key(raw)
        if key in seen:
            continue
        seen.add(key)
        tag = session.execute(select(Tag).where(Tag.name_key == key)).scalar_one_or_none()
        if tag is None:
            now = utcnow()
            tag = Tag(
                id=new_id(),
                name=display_name(raw),
                name_key=key,
                color=None,
                created_at=now,
                updated_at=now,
            )
            session.add(tag)
            session.flush()
        tags.append(tag)
    return tags


def attach_tags(session: Session, asset: Asset, tags: list[Tag]) -> int:
    existing = set(
        session.execute(select(AssetTag.tag_id).where(AssetTag.asset_id == asset.id)).scalars().all()
    )
    added = 0
    now = utcnow()
    for tag in tags:
        if tag.id in existing:
            continue
        session.add(AssetTag(asset_id=asset.id, tag_id=tag.id, created_at=now))
        existing.add(tag.id)
        added += 1
    if added:
        asset.updated_at = now
        session.flush()
    return added


def add_alias(session: Session, asset: Asset, file_name: str) -> bool:
    name = normalize_original_name(file_name)
    exists = session.execute(
        select(AssetAlias.asset_id).where(AssetAlias.asset_id == asset.id, AssetAlias.file_name == name)
    ).scalar_one_or_none()
    if exists is not None:
        return False
    session.add(AssetAlias(asset_id=asset.id, file_name=name, created_at=utcnow()))
    session.flush()
    return True


# ---------------------------------------------------------------------------
# 缩略图
# ---------------------------------------------------------------------------


def _find_active_thumbnail_job(session: Session, asset_id: str) -> str | None:
    return session.execute(
        select(Job.id)
        .where(
            Job.kind == "thumbnail",
            Job.status.in_(("queued", "running")),
            Job.payload_json.like(f'%"{asset_id}"%'),
        )
        .order_by(Job.created_at)
        .limit(1)
    ).scalar_one_or_none()


def ensure_thumbnail_job(session: Session, asset_id: str) -> str:
    existing = _find_active_thumbnail_job(session, asset_id)
    if existing is not None:
        return existing
    job = create_job(
        session,
        kind="thumbnail",
        payload={"asset_id": asset_id},
        request_id=current_request_id(),
    )
    return job.id


def ensure_thumbnail(
    session: Session,
    settings,
    storage: StorageService,
    asset: Asset,
) -> dict[str, Any]:
    """同步尝试生成缩略图；失败则记录 failed 并创建 thumbnail job 供 runner 重试。"""
    if asset.thumbnail_state == "ready" and asset.thumbnail_key:
        try:
            path = storage.thumbnail_path(asset.thumbnail_key)
            if path.is_file() and path.stat().st_size > 0:
                return {"state": "ready", "thumbnail_key": asset.thumbnail_key}
        except AppError:  # 路径异常视为需要重建
            pass
    try:
        rel_key = thumbnails.generate_thumbnail(
            storage,
            storage_key=asset.storage_key,
            content_hash=asset.content_hash,
            settings=settings,
        )
    except Exception:
        logger.warning("thumbnail generation failed for asset %s", asset.id, exc_info=True)
        asset.thumbnail_state = "failed"
        asset.thumbnail_key = None
        asset.updated_at = utcnow()
        session.flush()
        job_id = ensure_thumbnail_job(session, asset.id)
        return {"state": "failed", "job_id": job_id}
    asset.thumbnail_key = rel_key
    asset.thumbnail_state = "ready"
    asset.updated_at = utcnow()
    session.flush()
    return {"state": "ready", "thumbnail_key": rel_key}


# ---------------------------------------------------------------------------
# 上传入库 / 去重复用
# ---------------------------------------------------------------------------


def _ensure_original_present(
    storage: StorageService, asset: Asset, staged: StagedFile, probe: ImageProbe
) -> None:
    """DB 已有记录时校验原图完整性；文件缺失/损坏则用本次 staging 内容修复。"""
    if storage.verify_original(asset.storage_key, asset.content_hash):
        staged.discard()
        return
    rel_key, _created = storage.commit_original(staged, probe.format)
    if rel_key != asset.storage_key:
        asset.storage_key = rel_key
        asset.updated_at = utcnow()


def ingest_asset(
    session: Session,
    *,
    settings,
    storage: StorageService,
    staged: StagedFile,
    probe: ImageProbe,
    file_name: str,
    initial_status: str,
    tag_names: list[str],
    actor: str,
    channel: str,
) -> dict[str, Any]:
    """把一个已 staging/探测通过的图片写入素材库；同 hash 复用并累加别名。"""
    if initial_status not in INITIAL_STATUSES:
        raise Invalid(
            "INVALID_STATUS",
            f"initial_status 只能是 {sorted(INITIAL_STATUSES)} 之一",
            initial_status=initial_status,
        )
    original_name = normalize_original_name(file_name)
    tags = resolve_tags(session, tag_names)

    existing = session.execute(
        select(Asset).where(Asset.content_hash == staged.sha256)
    ).scalar_one_or_none()
    if existing is not None:
        if existing.status == "trash":
            staged.discard()
            return {
                "asset_id": existing.id,
                "reused": True,
                "trash": True,
                "restore_required": True,
                "file_name": original_name,
                "status": existing.status,
                "thumbnail": {"state": existing.thumbnail_state, "thumbnail_key": existing.thumbnail_key},
            }
        _ensure_original_present(storage, existing, staged, probe)
        alias_added = add_alias(session, existing, original_name)
        attach_tags(session, existing, tags)
        thumbnail = ensure_thumbnail(session, settings, storage, existing)
        audit(
            session,
            actor=actor,
            channel=channel,
            operation="asset.reuse",
            target={"asset_id": existing.id},
            change={"file_name": original_name, "alias_added": alias_added},
        )
        return {
            "asset_id": existing.id,
            "reused": True,
            "trash": False,
            "restore_required": False,
            "alias_added": alias_added,
            "file_name": original_name,
            "status": existing.status,
            "thumbnail": thumbnail,
        }

    storage_key, created = storage.commit_original(staged, probe.format)
    now = utcnow()
    asset = Asset(
        id=new_id(),
        original_name=original_name,
        content_hash=staged.sha256,
        storage_key=storage_key,
        mime_type=probe.mime_type,
        original_width=probe.original_width,
        original_height=probe.original_height,
        display_width=probe.display_width,
        display_height=probe.display_height,
        byte_size=staged.byte_size,
        thumbnail_key=None,
        thumbnail_state="pending",
        status=initial_status,
        deleted_at=None,
        revision=1,
        created_at=now,
        updated_at=now,
    )
    try:
        session.add(asset)
        session.flush()
        add_alias(session, asset, original_name)
        attach_tags(session, asset, tags)
        audit(
            session,
            actor=actor,
            channel=channel,
            operation="asset.upload",
            target={"asset_id": asset.id},
            change={
                "file_name": original_name,
                "content_hash": asset.content_hash,
                "byte_size": asset.byte_size,
                "initial_status": initial_status,
            },
        )
        thumbnail = ensure_thumbnail(session, settings, storage, asset)
    except BaseException:
        if created:
            storage.delete_original(storage_key)
        raise
    return {
        "asset_id": asset.id,
        "reused": False,
        "trash": False,
        "restore_required": False,
        "alias_added": True,
        "file_name": original_name,
        "status": asset.status,
        "thumbnail": thumbnail,
    }


# ---------------------------------------------------------------------------
# 引用保护：软删 / 恢复
# ---------------------------------------------------------------------------


def asset_usage(session: Session, asset_id: str) -> dict[str, Any]:
    return queries.usage_by_asset(session, [asset_id])[asset_id]


def _in_use_error(usage: dict[str, Any]) -> Conflict:
    return Conflict(
        ASSET_IN_USE,
        "素材仍被素材组或产品封面引用，不能移入回收站",
        counts=usage.get("counts", {}),
        image_set_items=usage.get("image_set_items", [])[:20],
        cover_products=usage.get("cover_products", [])[:20],
    )


def trash_asset(
    session: Session, *, asset_id: str, actor: str, channel: str
) -> dict[str, Any]:
    asset = queries.get_asset_or_404(session, asset_id)
    if asset.status == "trash":
        return {"asset_id": asset.id, "status": "trash", "changed": False}
    usage = queries.usage_by_asset(session, [asset.id])[asset.id]
    if usage["in_use"]:
        raise _in_use_error(usage)

    snapshot = queries.asset_to_dict(
        asset,
        aliases=queries.aliases_by_asset(session, [asset.id]).get(asset.id, []),
        tags=queries.tags_by_asset(session, [asset.id]).get(asset.id, []),
        usage=usage,
    )
    now = utcnow()
    entry = TrashEntry(
        id=new_id(),
        entity_type="asset",
        entity_id=asset.id,
        snapshot_json=json_dumps(snapshot),
        removed_at=now,
        restored_at=None,
    )
    session.add(entry)
    asset.status = "trash"
    asset.deleted_at = now
    bump_revision(asset)
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="asset.trash",
        target={"asset_id": asset.id, "trash_entry_id": entry.id},
        change={"snapshot_status": snapshot.get("status")},
    )
    session.flush()
    return {
        "asset_id": asset.id,
        "status": "trash",
        "changed": True,
        "trash_entry_id": entry.id,
        "removed_at": now,
    }


def restore_asset(
    session: Session,
    *,
    asset_id: str,
    actor: str,
    channel: str,
    settings=None,
    storage: StorageService | None = None,
) -> dict[str, Any]:
    asset = queries.get_asset_or_404(session, asset_id)
    if asset.status != "trash":
        return {"asset_id": asset.id, "status": asset.status, "changed": False}
    entry = session.execute(
        select(TrashEntry)
        .where(
            TrashEntry.entity_type == "asset",
            TrashEntry.entity_id == asset.id,
            TrashEntry.restored_at.is_(None),
        )
        .order_by(TrashEntry.removed_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    snapshot = json_loads(entry.snapshot_json, {}) if entry is not None else {}
    previous_status = snapshot.get("status") if isinstance(snapshot, dict) else None
    restore_status = previous_status if previous_status in RESTORABLE_STATUSES else "unclassified"
    now = utcnow()
    asset.status = restore_status
    asset.deleted_at = None
    bump_revision(asset)
    if entry is not None:
        entry.restored_at = now
    thumbnail = None
    if settings is not None and storage is not None:
        thumbnail = ensure_thumbnail(session, settings, storage, asset)
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="asset.restore",
        target={"asset_id": asset.id, "trash_entry_id": entry.id if entry else None},
        change={"status": restore_status},
    )
    session.flush()
    return {
        "asset_id": asset.id,
        "status": asset.status,
        "changed": True,
        "restored_status": restore_status,
        "trash_entry_id": entry.id if entry is not None else None,
        "thumbnail": thumbnail,
    }


# ---------------------------------------------------------------------------
# 其他
# ---------------------------------------------------------------------------


def find_duplicate_asset(session: Session, content_hash: str) -> Asset | None:
    return session.execute(select(Asset).where(Asset.content_hash == content_hash)).scalar_one_or_none()

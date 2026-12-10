"""回收站永久删除（连原图文件一起删，用户 2026-12-10 确认）。

口径：
- 只允许删除「已在回收站」且「未被任何素材组/产品封面引用」的素材；
- 删除数据库记录（别名、标签、回收站条目、素材行）；
- 若该 content_hash 已无其他素材引用，同时删除 originals/ 与 thumbnails/ 下的文件
  （上传时是复制进应用数据目录的，删除不影响用户源文件夹）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.db.models import Asset, AssetAlias, AssetTag, ImageSetItem, TrashEntry
from backend.app.domain.assets import queries
from backend.app.domain.common import audit

MAX_BATCH = 500


def purge_assets(
    session: Session,
    *,
    asset_ids: list[str],
    actor: str,
    channel: str = "web",
    storage: Any = None,
) -> dict[str, Any]:
    wanted = [str(item) for item in dict.fromkeys(asset_ids) if str(item).strip()]
    if not wanted:
        raise ValueError("asset_ids 不能为空")
    if len(wanted) > MAX_BATCH:
        raise ValueError(f"单次最多删除 {MAX_BATCH} 个素材")

    deleted: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for asset_id in wanted:
        asset = session.get(Asset, asset_id)
        if asset is None:
            skipped.append({"asset_id": asset_id, "code": "ASSET_NOT_FOUND", "message": "素材不存在"})
            continue
        if asset.status != "trash":
            skipped.append(
                {
                    "asset_id": asset_id,
                    "code": "NOT_IN_TRASH",
                    "message": "只能永久删除回收站中的素材，请先移入回收站",
                }
            )
            continue
        usage = queries.usage_by_asset(session, [asset.id])[asset.id]
        if usage["in_use"]:
            skipped.append(
                {
                    "asset_id": asset_id,
                    "code": "ASSET_IN_USE",
                    "message": "素材仍被素材组或产品封面引用，无法删除",
                }
            )
            continue

        record = {
            "asset_id": asset.id,
            "file_name": asset.original_name,
            "content_hash": asset.content_hash,
            "status": asset.status,
        }
        content_hash = asset.content_hash
        storage_key = asset.storage_key
        # 先清掉所有指向该素材的组内行（包括已软删除的历史行）。
        # 否则 DELETE assets 会撞外键：UNIQUE/removed_at 只是软删，行的 asset_id 仍存在。
        item_ids = [
            row[0]
            for row in session.execute(
                select(ImageSetItem.id).where(ImageSetItem.asset_id == asset.id)
            ).all()
        ]
        if item_ids:
            session.query(TrashEntry).filter(
                TrashEntry.entity_type == "item",
                TrashEntry.entity_id.in_(item_ids),
            ).delete(synchronize_session=False)
            session.query(ImageSetItem).filter(
                ImageSetItem.asset_id == asset.id
            ).delete(synchronize_session=False)
        # 只清净数据库记录；原图与缩略图按用户确认保留在磁盘上
        for model in (AssetAlias, AssetTag):
            session.query(model).filter(model.asset_id == asset.id).delete(synchronize_session=False)
        session.query(TrashEntry).filter(
            TrashEntry.entity_type == "asset",
            TrashEntry.entity_id == asset.id,
        ).delete(synchronize_session=False)
        session.execute(Asset.__table__.delete().where(Asset.__table__.c.id == asset.id))
        session.flush()
        # 同一 SHA-256 可能被多个素材共享：确认没有其他素材引用后才删文件
        still_used = session.execute(
            select(Asset.id).where(Asset.content_hash == content_hash).limit(1)
        ).first()
        record["files_deleted"] = False
        if still_used is None and storage is not None:
            from backend.app.infra.thumbnails import thumbnail_rel_key

            try:
                storage.original_path(storage_key).unlink(missing_ok=True)
                storage.thumbnail_path(thumbnail_rel_key(content_hash)).unlink(missing_ok=True)
                record["files_deleted"] = True
            except (OSError, ValueError):
                record["files_deleted"] = False
        deleted.append(record)

    session.flush()
    if deleted:
        audit(
            session,
            actor=actor,
            channel=channel,
            operation="asset.purge",
            target={"asset_ids": [item["asset_id"] for item in deleted]},
            change={"deleted": len(deleted), "skipped": len(skipped), "files_kept": True},
        )
        session.flush()
    files_kept = not any(item.get("files_deleted") for item in deleted)
    return {"deleted": deleted, "skipped": skipped, "files_kept": files_kept}


def list_purgeable(session: Session, asset_ids: list[str]) -> list[Asset]:
    """给界面提示用：返回确实可永久删除的素材。"""
    rows = session.execute(select(Asset).where(Asset.id.in_(asset_ids))).scalars().all()
    result: list[Asset] = []
    for asset in rows:
        if asset.status != "trash":
            continue
        if queries.usage_by_asset(session, [asset.id])[asset.id]["in_use"]:
            continue
        result.append(asset)
    return result

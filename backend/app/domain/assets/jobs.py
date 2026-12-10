"""素材域作业处理器：缩略图生成/失败重试（导入本模块即注册 handler）。

注册 kind：``thumbnail``；payload：``{"asset_id": "..."}``。
"""

from __future__ import annotations

import logging

from backend.app.db.models import Asset
from backend.app.db.session import utcnow
from backend.app.errors import Invalid
from backend.app.infra import thumbnails
from backend.app.infra.storage import StorageService
from backend.app.worker.registry import JobContext, register_handler

logger = logging.getLogger(__name__)

THUMBNAIL_JOB_KIND = "thumbnail"


def _mark_thumbnail_failed(ctx: JobContext, asset_id: str) -> None:
    with ctx.database.session() as session:
        asset = session.get(Asset, asset_id)
        if asset is None or asset.status == "trash":
            return
        asset.thumbnail_state = "failed"
        asset.thumbnail_key = None
        asset.updated_at = utcnow()


def handle_thumbnail_job(ctx: JobContext) -> dict:
    asset_id = str(ctx.payload.get("asset_id") or "").strip()
    if not asset_id:
        raise Invalid("INVALID_JOB_PAYLOAD", "thumbnail job 缺少 asset_id")

    with ctx.database.read_session() as session:
        asset = session.get(Asset, asset_id)
        snapshot = (
            None
            if asset is None
            else {"storage_key": asset.storage_key, "content_hash": asset.content_hash, "status": asset.status}
        )
    if snapshot is None:
        return {"asset_id": asset_id, "status": "skipped", "reason": "ASSET_NOT_FOUND"}
    if snapshot["status"] == "trash":
        return {"asset_id": asset_id, "status": "skipped", "reason": "ASSET_TRASHED"}

    storage = StorageService(ctx.settings)
    ctx.progress(stage="rendering", percent=20)
    try:
        rel_key = thumbnails.generate_thumbnail(
            storage,
            storage_key=snapshot["storage_key"],
            content_hash=snapshot["content_hash"],
            settings=ctx.settings,
        )
    except Exception:
        logger.exception("thumbnail job failed for asset %s", asset_id)
        _mark_thumbnail_failed(ctx, asset_id)
        raise

    with ctx.database.session() as session:
        asset = session.get(Asset, asset_id)
        if asset is None:
            return {"asset_id": asset_id, "status": "skipped", "reason": "ASSET_NOT_FOUND"}
        asset.thumbnail_key = rel_key
        asset.thumbnail_state = "ready"
        asset.updated_at = utcnow()
        session.flush()
    ctx.progress(stage="ready", percent=100)
    return {"asset_id": asset_id, "status": "ready", "thumbnail_key": rel_key}


register_handler(THUMBNAIL_JOB_KIND, handle_thumbnail_job)

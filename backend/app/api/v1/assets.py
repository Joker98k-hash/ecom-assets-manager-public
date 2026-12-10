"""素材 API（A04）：multipart 上传、内容去重、查询、缩略图/原图服务、引用保护软删/恢复。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db, get_settings_dep, idempotency_key
from backend.app.api.envelope import paginated, success
from backend.app.auth import AuthContext
from backend.app.config import Settings
from backend.app.domain.assets import jobs as _asset_jobs  # noqa: F401 - 导入即注册 thumbnail handler
from backend.app.domain.assets.queries import asset_detail, get_asset_or_404, list_assets
from backend.app.domain.assets.service import INITIAL_STATUSES, ingest_asset, restore_asset, trash_asset
from backend.app.domain.common import run_idempotent
from backend.app.errors import (
    AppError,
    BadRequest,
    Conflict,
    Invalid,
    NotFound,
)
from backend.app.infra.storage import ImageProbe, StorageService, probe_image

router = APIRouter(tags=["assets"])

UPLOAD_CHUNK_SIZE = 1024 * 1024


def _parse_tag_values(raw: list[str] | None) -> list[str]:
    values: list[str] = []
    for item in raw or []:
        for part in str(item).replace("，", ",").split(","):
            name = part.strip()
            if name and name not in values:
                values.append(name)
    return values


def _failed(file_name: str, exc: AppError) -> dict[str, Any]:
    return {"file_name": file_name, "code": exc.code, "message": exc.message, "details": exc.details}


@router.post("/assets/uploads")
async def upload_assets(
    files: list[UploadFile] = File(...),
    initial_status: str = Form("unclassified"),
    tags: list[str] = Form([]),
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    """多文件上传：真实格式/像素校验 → 流式 SHA-256 → 内容寻址存储 → 去重复用/别名。"""
    if initial_status not in INITIAL_STATUSES:
        raise Invalid(
            "INVALID_STATUS",
            f"initial_status 只能是 {sorted(INITIAL_STATUSES)} 之一",
            initial_status=initial_status,
        )
    if len(files) > settings.max_batch_files:
        raise Invalid(
            "TOO_MANY_FILES",
            f"单批最多 {settings.max_batch_files} 个文件",
            max_batch_files=settings.max_batch_files,
            received=len(files),
        )
    if not files:
        raise BadRequest("NO_FILES", "至少需要一个文件")

    tag_names = _parse_tag_values(tags)
    storage = StorageService(settings)
    storage.ensure_dirs()

    items: list[dict[str, Any]] = []
    asset_ids: list[str] = []
    reused: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    thumbnail_counts = {"ready": 0, "failed": 0, "pending": 0}

    for upload in files:
        file_name = upload.filename or "upload"
        writer = storage.staging_writer(max_bytes=settings.max_upload_bytes)
        try:
            while chunk := await upload.read(UPLOAD_CHUNK_SIZE):
                writer.write(chunk)
            staged = writer.finish()
        except AppError as exc:
            writer.abort()
            failed.append(_failed(file_name, exc))
            await upload.close()
            continue
        except BaseException:
            writer.abort()
            await upload.close()
            raise
        finally:
            await upload.close()

        if staged.byte_size == 0:
            staged.discard()
            failed.append(
                {"file_name": file_name, "code": "EMPTY_FILE", "message": "文件为空", "details": {}}
            )
            continue
        try:
            probe: ImageProbe = probe_image(staged.path, max_pixels=settings.max_image_pixels)
            item = ingest_asset(
                session,
                settings=settings,
                storage=storage,
                staged=staged,
                probe=probe,
                file_name=file_name,
                initial_status=initial_status,
                tag_names=tag_names,
                actor=ctx.actor,
                channel=ctx.channel,
            )
        except AppError as exc:
            staged.discard()
            failed.append(_failed(file_name, exc))
            continue
        except BaseException:
            staged.discard()
            raise
        items.append(item)
        if item["asset_id"] not in asset_ids:
            asset_ids.append(item["asset_id"])
        if item["reused"]:
            reused.append(
                {
                    "asset_id": item["asset_id"],
                    "file_name": item["file_name"],
                    "trash": bool(item.get("trash")),
                    "restore_required": bool(item.get("restore_required")),
                    "alias_added": bool(item.get("alias_added")),
                }
            )
        state = str(item.get("thumbnail", {}).get("state") or "pending")
        thumbnail_counts[state if state in thumbnail_counts else "pending"] += 1

    # 上传返回新 asset ID，显式提交保证下一次请求立即可见
    session.commit()
    return success(
        {
            "items": items,
            "asset_ids": asset_ids,
            "reused": reused,
            "failed": failed,
            "thumbnail": thumbnail_counts,
            "total": len(files),
            "succeeded": len(items),
            "reused_count": len(reused),
            "failed_count": len(failed),
        }
    )


@router.get("/assets")
async def assets(
    category_id: str | None = Query(default=None),
    sku_id: str | None = Query(default=None),
    scene: str | None = Query(default=None),
    asin: str | None = Query(default=None),
    asin_state: str | None = Query(default=None),
    q: str | None = Query(default=None),
    tag_ids: list[str] = Query(default=[]),
    tag_mode: str = Query("any"),
    status: str | None = Query(default=None),
    item_type: str | None = Query(default=None, alias="type"),
    unused: bool = Query(default=False, description="只看未挂到任何素材组的素材"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    items, total = list_assets(
        session,
        category_id=category_id,
        sku_id=sku_id,
        scene=scene,
        asin=asin,
        asin_state=asin_state,
        q=q,
        tag_ids=_parse_tag_values(tag_ids),
        tag_mode=tag_mode,
        status=status,
        item_type=item_type,
        unused=unused,
        offset=offset,
        limit=limit,
    )
    return success(paginated(items, total, offset, limit))


@router.get("/assets/{asset_id}")
async def asset_one(
    asset_id: str,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    return success(asset_detail(session, asset_id))


@router.get("/assets/{asset_id}/thumbnail")
async def asset_thumbnail(
    asset_id: str,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    asset = get_asset_or_404(session, asset_id)
    if asset.thumbnail_state != "ready" or not asset.thumbnail_key:
        raise Conflict(
            "THUMBNAIL_NOT_READY",
            "缩略图尚未生成",
            asset_id=asset.id,
            state=asset.thumbnail_state,
        )
    path = StorageService(settings).thumbnail_path(asset.thumbnail_key)
    if not path.is_file():
        raise Conflict(
            "THUMBNAIL_NOT_READY",
            "缩略图文件缺失，等待重新生成",
            asset_id=asset.id,
            state="missing",
        )
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "private, max-age=300"})


@router.get("/assets/{asset_id}/file")
async def asset_file(
    asset_id: str,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    asset = get_asset_or_404(session, asset_id)
    path = StorageService(settings).original_path(asset.storage_key)
    if not path.is_file():
        raise NotFound("ASSET_FILE_NOT_FOUND", "原图文件不存在", asset_id=asset.id)
    return FileResponse(
        path,
        media_type=asset.mime_type,
        headers={"Content-Disposition": "inline", "Cache-Control": "private, max-age=300"},
    )


@router.post("/assets/{asset_id}/trash")
async def asset_trash(
    asset_id: str,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
    key: str | None = Depends(idempotency_key),
):
    data, _replayed = run_idempotent(
        session,
        actor=ctx.actor,
        operation="asset.trash",
        key=key,
        payload={"asset_id": asset_id},
        fn=lambda: trash_asset(session, asset_id=asset_id, actor=ctx.actor, channel=ctx.channel),
    )
    session.commit()
    return success(data)


@router.post("/assets/{asset_id}/restore")
async def asset_restore(
    asset_id: str,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    key: str | None = Depends(idempotency_key),
):
    storage = StorageService(settings)
    data, _replayed = run_idempotent(
        session,
        actor=ctx.actor,
        operation="asset.restore",
        key=key,
        payload={"asset_id": asset_id},
        fn=lambda: restore_asset(
            session,
            asset_id=asset_id,
            actor=ctx.actor,
            channel=ctx.channel,
            settings=settings,
            storage=storage,
        ),
    )
    session.commit()
    return success(data)


@router.delete("/assets/{asset_id}")
async def asset_delete(
    asset_id: str,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    """保留端点用于明确拒绝：永久删除走 POST /assets/purge（仅限回收站素材）。"""
    get_asset_or_404(session, asset_id)
    raise Conflict(
        "PERMANENT_DELETE_FORBIDDEN",
        "请使用 POST /assets/{id}/trash 移入回收站，或用 POST /assets/purge 删除回收站中的素材",
        asset_id=asset_id,
    )


@router.post("/assets/purge")
async def assets_purge(
    payload: dict[str, Any],
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    """永久删除回收站中的素材：只删数据库记录，原图文件保留（用户 2026-12-10 确认口径）。"""
    from backend.app.domain.assets.purge import MAX_BATCH, purge_assets
    from backend.app.infra.storage import StorageService

    raw = payload.get("asset_ids")
    if not isinstance(raw, list) or not raw:
        raise BadRequest("INVALID_PAYLOAD", "asset_ids 必须是非空数组")
    if len(raw) > MAX_BATCH:
        raise BadRequest("INVALID_PAYLOAD", f"单次最多删除 {MAX_BATCH} 个素材")
    data = purge_assets(
        session,
        asset_ids=[str(item) for item in raw],
        actor=ctx.actor,
        channel=ctx.channel,
        storage=StorageService(settings),
    )
    session.commit()
    return success(data)

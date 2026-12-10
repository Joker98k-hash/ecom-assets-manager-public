"""统一导入 API：文件/剪贴板预览、批次详情、提交、错误行下载。"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import paginated, success
from backend.app.auth import AuthContext
from backend.app.db.models import ImportBatchRow
from backend.app.domain.imports.parser import ParseError, parse_file_bytes
from backend.app.domain.imports.service import (
    batch_to_dict,
    build_batch,
    commit_batch,
    errors_csv,
    get_batch_or_404,
    parse_table_from_rows,
    row_to_dict,
)
from backend.app.errors import BadRequest

router = APIRouter(prefix="/product-imports", tags=["product-imports"])


def _parse_mapping(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BadRequest("INVALID_MAPPING", "mapping 必须是 JSON") from exc
    if value is not None and not isinstance(value, dict):
        raise BadRequest("INVALID_MAPPING", "mapping 必须是 JSON 对象")
    return value


def _save_source_copy(settings, data: bytes, suffix: str) -> str:
    """暂存上传原文件到受控 tmp 目录（仅审计与重放用，不自动导入正式数据）。"""
    target_dir = Path(settings.tmp_dir) / "imports"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{uuid.uuid4().hex}{suffix}"
    target.write_bytes(data)
    return str(target.relative_to(Path(settings.root)))


@router.post("/preview-file")
async def preview_file(
    request: Request,
    file: UploadFile = File(...),
    sheet: str | None = Form(default=None),
    mapping: str | None = Form(default=None),
    mode: str = Form(default="insert_only"),
    has_header: bool | None = Form(default=None),
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    settings = request.app.state.settings
    data = await file.read()
    if not data:
        raise BadRequest("EMPTY_FILE", "文件为空")
    if len(data) > settings.max_upload_bytes:
        raise BadRequest("FILE_TOO_LARGE", "文件超过大小限制")
    filename = file.filename or "upload.xlsx"
    try:
        parsed = parse_file_bytes(
            data, filename, sheet=sheet, has_header=has_header, mapping=_parse_mapping(mapping)
        )
    except ParseError as exc:
        raise BadRequest(exc.code, exc.message) from exc
    _save_source_copy(settings, data, Path(filename).suffix.lower())
    batch = build_batch(
        session,
        parsed=parsed,
        mode=mode,
        source_kind="file",
        source_name=filename,
        actor=ctx.actor,
        channel=ctx.channel,
    )
    return success(batch_to_dict(session, batch, include_rows=True, limit=200))


class PreviewRowsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rows: list[Any] = Field(min_length=1)
    mapping: dict[str, Any] | None = None
    mode: str = "insert_only"
    source_kind: str = "clipboard"
    source_name: str = "剪贴板粘贴"
    has_header: bool | None = None


@router.post("/preview-rows")
async def preview_rows(
    body: PreviewRowsRequest,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    if len(body.rows) > 5000:
        raise BadRequest("TOO_MANY_ROWS", "单次粘贴不能超过 5000 行")
    try:
        parsed = parse_table_from_rows(body.rows, has_header=body.has_header, mapping=body.mapping)
    except ParseError as exc:
        raise BadRequest(exc.code, exc.message) from exc
    batch = build_batch(
        session,
        parsed=parsed,
        mode=body.mode,
        source_kind=body.source_kind,
        source_name=body.source_name,
        actor=ctx.actor,
        channel=ctx.channel,
    )
    return success(batch_to_dict(session, batch, include_rows=True, limit=200))


@router.get("/{batch_id}")
async def batch_detail(
    batch_id: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    action: str | None = Query(default=None),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    batch = get_batch_or_404(session, batch_id)
    data = batch_to_dict(session, batch, include_rows=True, offset=offset, limit=limit)
    if action:
        rows = [
            row_to_dict(row)
            for row in session.query(ImportBatchRow)
            .filter(ImportBatchRow.batch_id == batch_id, ImportBatchRow.action == action)
            .order_by(ImportBatchRow.row_no)
            .all()
        ]
        data["rows"] = rows
        data["rows_total"] = len(rows)
    return success(data)


class CommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str = "insert_only"
    allow_valid_only: bool = False
    confirm: bool = False


@router.post("/{batch_id}/commit")
async def commit(
    batch_id: str,
    body: CommitRequest,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    result = commit_batch(
        session,
        batch_id=batch_id,
        mode=body.mode,
        allow_valid_only=body.allow_valid_only,
        confirm=body.confirm,
        actor=ctx.actor,
        channel=ctx.channel,
    )
    return success(result)


@router.get("/{batch_id}/errors.csv")
async def errors_csv_download(
    batch_id: str,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    batch = get_batch_or_404(session, batch_id)
    rows = (
        session.query(ImportBatchRow)
        .filter(ImportBatchRow.batch_id == batch.id)
        .order_by(ImportBatchRow.row_no)
        .all()
    )
    content = errors_csv([row for row in rows if row.action in {"error", "conflict", "skip", "update"}])
    return Response(
        content=content.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="import-{batch.id[:8]}-report.csv"'},
    )


@router.get("")
async def list_batches(
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    from sqlalchemy import func, select

    from backend.app.db.models import ImportBatch

    total = session.execute(select(func.count()).select_from(ImportBatch)).scalar_one()
    rows = session.execute(
        select(ImportBatch).order_by(ImportBatch.created_at.desc()).offset(offset).limit(limit)
    ).scalars().all()
    return success(paginated([batch_to_dict(session, row) for row in rows], int(total), offset, limit))

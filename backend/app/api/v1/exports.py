"""导出 API：预演范围、创建 ZIP/A+ 长图任务、下载与重试。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import success
from backend.app.auth import AuthContext
from backend.app.domain.exports.service import (
    create_export_plan,
    enqueue_ap_stitch_job,
    enqueue_export_job,
    get_export_download,
)
from backend.app.domain.jobs.service import create_job, get_job_or_404, job_to_dict
from backend.app.errors import Conflict

router = APIRouter(prefix="/exports", tags=["exports"])


class ExportPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    set_ids: list[str] = Field(default_factory=list)
    asin: str | None = None
    item_ids: list[str] = Field(default_factory=list)
    format: str = "zip"


@router.post("/preview")
async def preview(
    body: ExportPreviewRequest,
    request: Request,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    settings = request.app.state.settings
    data = create_export_plan(session, settings, body.model_dump(), actor=ctx.actor)
    return success(data)


class ExportCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: str
    format: str = "zip"


@router.post("")
async def create(
    body: ExportCreateRequest,
    request: Request,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    if body.format != "zip":
        raise Conflict("UNSUPPORTED_FORMAT", "P0 仅支持 zip 导出")
    settings = request.app.state.settings
    data = enqueue_export_job(
        session,
        plan_id=body.plan_id,
        actor=ctx.actor,
        channel=ctx.channel,
        request_id=getattr(request.state, "request_id", None),
        settings=settings,
    )
    return success(data)


class ApStitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    set_id: str
    device: str


@router.post("/ap-stitch")
async def ap_stitch(
    body: ApStitchRequest,
    request: Request,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    settings = request.app.state.settings
    data = enqueue_ap_stitch_job(
        session,
        settings,
        set_id=body.set_id,
        device=body.device,
        actor=ctx.actor,
        channel=ctx.channel,
    )
    return success(data)


@router.get("/{job_id}/download")
async def download(
    job_id: str,
    request: Request,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    settings = request.app.state.settings
    path, media_type = get_export_download(session, settings, job_id)
    return FileResponse(path, media_type=media_type, filename=path.name)


@router.post("/{job_id}/retry")
async def retry(
    job_id: str,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    job = get_job_or_404(session, job_id)
    if job.kind != "export":
        raise Conflict("NOT_EXPORT_JOB", "该任务不是导出任务")
    if job.status not in {"failed", "partial", "interrupted"}:
        raise Conflict("JOB_NOT_RETRYABLE", f"任务状态为 {job.status}，无需重试")
    payload: dict[str, Any] = __import__("json").loads(job.payload_json or "{}")
    new_job = create_job(session, kind="export", payload=payload)
    return success(job_to_dict(new_job))

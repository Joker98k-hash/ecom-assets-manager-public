"""数据源（sources）API：WPS 数据源配置、测试连接、Schema、手动同步、冲突处理。

- 所有响应都不包含 token/secret，credential_ref 只是不透明引用；
- 真实 WPS 授权不可得时，test/schema/sync 会返回可操作的 reauth_required/错误，不会伪造成功；
- 手动执行与定时执行走同一入队逻辑（jobs kind='sync'，同源活跃唯一）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import json_loads, paginated, success
from backend.app.auth import AuthContext
from backend.app.db.models import SyncRun
from backend.app.domain.common import audit
from backend.app.domain.jobs.service import job_to_dict
from backend.app.domain.sources import service
from backend.app.errors import AppError, Invalid
from backend.app.infra import wps as wps_infra
from backend.app.infra.wps.errors import WpsAuthRequired, WpsCredentialMissing

router = APIRouter(prefix="/sources", tags=["sources"])

AUTH_STATUS_CODES = {
    "WPS_REAUTH_REQUIRED",
    "WPS_CREDENTIAL_MISSING",
    "WPS_FORBIDDEN",
    "WPS_AIRSHEET_UNAVAILABLE",
    "SOURCE_PROVIDER_UNAVAILABLE",
}


class ScheduleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = "manual"
    interval_seconds: int | None = None
    local_daily_time: str | None = None
    timezone: str = "Asia/Shanghai"


class MappingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_field_ref: str = Field(min_length=1, max_length=256)
    target_field: str
    update_policy: str = "sync"
    priority: int = Field(default=0, ge=0, le=1000)
    allow_empty: bool = False


class CreateSourceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    provider: str
    file_ref: str = Field(min_length=1, max_length=512)
    sheet_ref: str = Field(min_length=1, max_length=512)
    view_ref: str | None = None
    credential_ref: str | None = None
    enabled: bool = False
    config: dict[str, Any] = Field(default_factory=dict)
    schedule: ScheduleBody | None = None
    mappings: list[MappingBody] = Field(default_factory=list)


class UpdateSourceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    file_ref: str | None = None
    sheet_ref: str | None = None
    view_ref: str | None = None
    credential_ref: str | None = None
    enabled: bool | None = None
    config: dict[str, Any] | None = None
    schedule: ScheduleBody | None = None
    mappings: list[MappingBody] | None = None


class SyncBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str = "preview"


class ResolveConflictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution: str
    expected_revision: int | None = Field(default=None, ge=1)


def _mark_connection_failure(session: Session, source: Any, exc: AppError) -> None:
    """失败落库（connection_status）后再抛出；需要先提交否则 get_db 回滚会丢状态。"""
    code = getattr(exc, "code", "")
    status = "reauth_required" if code in AUTH_STATUS_CODES else "error"
    service.record_connection_status(session, source, status)
    session.commit()
    raise exc


def _serialize_source(session: Session, source_id: str) -> dict[str, Any]:
    source = service.get_source_or_404(session, source_id)
    return service.source_to_dict(source, service.get_mappings(session, source.id))


# ---------------------------------------------------------------------------
# 列表 / 创建 / 详情 / 更新
# ---------------------------------------------------------------------------


@router.get("")
async def list_sources(
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    rows, total = service.list_sources(session, offset=offset, limit=limit)
    items = [service.source_to_dict(source, mappings) for source, mappings in rows]
    return success(paginated(items, total, offset, limit))


@router.post("", status_code=201)
async def create_source(
    body: CreateSourceBody,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    payload = body.model_dump()
    source = service.create_source(session, payload=payload, actor=ctx.actor, channel=ctx.channel)
    return success(_serialize_source(session, source.id), status_code=201)


@router.get("/conflicts")
async def list_all_conflicts(
    status: str | None = Query(default="open"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    rows, total = service.list_conflicts(session, source_id=None, status=status, offset=offset, limit=limit)
    items = [service.conflict_to_dict(session, conflict, source_id) for conflict, source_id in rows]
    return success(paginated(items, total, offset, limit))


@router.post("/conflicts/{conflict_id}/resolve")
async def resolve_conflict(
    conflict_id: str,
    body: ResolveConflictBody,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    data, _source_id = service.resolve_conflict(
        session,
        conflict_id=conflict_id,
        resolution=body.resolution,
        expected_revision=body.expected_revision,
        actor=ctx.actor,
        channel=ctx.channel,
    )
    return success(data)


@router.get("/{source_id}")
async def get_source(
    source_id: str,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    return success(_serialize_source(session, source_id))


@router.patch("/{source_id}")
async def update_source(
    source_id: str,
    body: UpdateSourceBody,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    source = service.get_source_or_404(session, source_id)
    patch = body.model_dump(exclude_unset=True)
    expected_revision = patch.pop("expected_revision", None)
    source = service.update_source(
        session,
        source=source,
        payload=patch,
        expected_revision=expected_revision,
        actor=ctx.actor,
        channel=ctx.channel,
    )
    return success(_serialize_source(session, source.id))


# ---------------------------------------------------------------------------
# 连接测试 / Schema / 同步 / 冲突 / 运行历史
# ---------------------------------------------------------------------------


@router.post("/{source_id}/test")
async def test_source(
    source_id: str,
    request: Request,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    source = service.get_source_or_404(session, source_id)
    rules = service.mapping_rules(session, source.id)
    adapter = wps_infra.build_adapter(source, request.app.state.settings, mappings=rules)
    try:
        result = adapter.test_connection()
    except AppError as exc:
        _mark_connection_failure(session, source, exc)
        raise
    service.record_connection_status(session, source, result.connection_status or "ready")
    audit(
        session,
        actor=ctx.actor,
        channel=ctx.channel,
        operation="source.test",
        target={"source_id": source.id, "provider": source.provider},
        change={"connection_status": result.connection_status, "sample_rows": result.sample_rows},
    )
    return success({"source_id": source.id, "source_revision": source.revision, **result.to_dict()})


@router.get("/{source_id}/schema")
async def source_schema(
    source_id: str,
    request: Request,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    source = service.get_source_or_404(session, source_id)
    rules = service.mapping_rules(session, source.id)
    adapter = wps_infra.build_adapter(source, request.app.state.settings, mappings=rules)
    try:
        schema = adapter.discover_schema()
    except AppError as exc:
        _mark_connection_failure(session, source, exc)
        raise
    service.record_connection_status(session, source, "ready")
    return success({"source_id": source.id, "source_revision": source.revision, **schema.to_dict()})


@router.post("/{source_id}/sync", status_code=202)
async def start_sync(
    source_id: str,
    body: SyncBody,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    source = service.get_source_or_404(session, source_id)
    job = service.enqueue_sync_job(
        session,
        source=source,
        mode=body.mode,
        trigger_kind="manual",
        actor=ctx.actor,
        channel=ctx.channel,
    )
    return success(
        {
            "job_id": job.id,
            "status": job.status,
            "source_id": source.id,
            "mode": body.mode,
            "poll": f"/api/v1/jobs/{job.id}",
            "active_limit": "同一来源同时只允许一个排队/运行中的同步任务",
        },
        status_code=202,
    )


@router.get("/{source_id}/conflicts")
async def list_source_conflicts(
    source_id: str,
    status: str | None = Query(default="open"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    service.get_source_or_404(session, source_id)
    rows, total = service.list_conflicts(
        session, source_id=source_id, status=status, offset=offset, limit=limit
    )
    items = [service.conflict_to_dict(session, conflict, sid) for conflict, sid in rows]
    return success(paginated(items, total, offset, limit))


@router.get("/{source_id}/runs")
async def list_sync_runs(
    source_id: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    """同步历史（含计数与错误摘要），CLI/AI 可通过该接口查询任务与差异摘要。"""
    service.get_source_or_404(session, source_id)
    runs = session.execute(
        select(SyncRun)
        .where(SyncRun.source_id == source_id)
        .order_by(SyncRun.created_at.desc(), SyncRun.job_id)
        .offset(offset)
        .limit(limit)
    ).scalars().all()
    from sqlalchemy import func

    total = session.execute(
        select(func.count()).select_from(SyncRun).where(SyncRun.source_id == source_id)
    ).scalar_one()
    return success(
        paginated(
            [
                {
                    "job_id": run.job_id,
                    "source_id": run.source_id,
                    "trigger_kind": run.trigger_kind,
                    "mode": run.mode,
                    "import_batch_id": run.import_batch_id,
                    "snapshot_complete": bool(run.snapshot_complete),
                    "counts": json_loads(run.counts_json, {}),
                    "error_summary": run.error_summary,
                    "created_at": run.created_at,
                    "updated_at": run.updated_at,
                }
                for run in runs
            ],
            int(total),
            offset,
            limit,
        )
    )


__all__ = ["Invalid", "WpsAuthRequired", "WpsCredentialMissing", "job_to_dict", "router"]

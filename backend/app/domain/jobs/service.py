"""作业（jobs）服务：持久化任务、进度与状态查询。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.envelope import json_dumps, json_loads
from backend.app.db.models import Job, SyncRun
from backend.app.db.session import utcnow
from backend.app.domain.common import commit_now, new_id
from backend.app.errors import NotFound

JOB_KINDS = {"sync", "export", "thumbnail", "backup", "import_preview"}
ACTIVE_STATUSES = {"queued", "running"}


def create_job(
    session: Session,
    *,
    kind: str,
    payload: dict[str, Any] | None = None,
    source_id: str | None = None,
    request_id: str | None = None,
    available_at: str | None = None,
    sync_meta: dict[str, Any] | None = None,
    commit: bool = True,
) -> Job:
    if kind not in JOB_KINDS:
        raise ValueError(f"unknown job kind {kind}")
    now = utcnow()
    job = Job(
        id=new_id(),
        kind=kind,
        source_id=source_id,
        status="queued",
        request_id=request_id,
        payload_json=json_dumps(payload or {}),
        progress_json=json_dumps({"percent": 0, "stage": "queued"}),
        result_json=None,
        error_code=None,
        available_at=available_at or now,
        lease_until=None,
        worker_id=None,
        attempts=0,
        created_at=now,
        updated_at=now,
        started_at=None,
        finished_at=None,
    )
    session.add(job)
    session.flush()
    if sync_meta is not None:
        session.add(
            SyncRun(
                job_id=job.id,
                source_id=sync_meta["source_id"],
                trigger_kind=sync_meta.get("trigger_kind", "manual"),
                mode=sync_meta.get("mode", "preview"),
                import_batch_id=None,
                snapshot_complete=0,
                counts_json="{}",
                error_summary=None,
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
    if commit:
        commit_now(session)
    return job


def get_job_or_404(session: Session, job_id: str) -> Job:
    job = session.get(Job, job_id)
    if job is None:
        raise NotFound("JOB_NOT_FOUND", "任务不存在", job_id=job_id)
    return job


def job_to_dict(job: Job) -> dict[str, Any]:
    return {
        "id": job.id,
        "kind": job.kind,
        "status": job.status,
        "source_id": job.source_id,
        "progress": json_loads(job.progress_json, {}),
        "result": json_loads(job.result_json, None),
        "error_code": job.error_code,
        "attempts": job.attempts,
        "available_at": job.available_at,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "request_id": job.request_id,
    }


def list_jobs(
    session: Session,
    *,
    kind: str | None = None,
    status: str | None = None,
    offset: int = 0,
    limit: int = 50,
) -> tuple[list[Job], int]:
    stmt = select(Job)
    count_stmt = select(func.count()).select_from(Job)
    if kind:
        stmt = stmt.where(Job.kind == kind)
        count_stmt = count_stmt.where(Job.kind == kind)
    if status:
        stmt = stmt.where(Job.status == status)
        count_stmt = count_stmt.where(Job.status == status)
    total = session.execute(count_stmt).scalar_one()
    rows = session.execute(stmt.order_by(Job.created_at.desc(), Job.id).offset(offset).limit(limit)).scalars().all()
    return list(rows), int(total)

"""持久化作业 runner + 到期任务调度线程。

- 单进程单 worker；短事务领取任务（lease），网络/打包等 I/O 不占用数据库写事务。
- 重启后把超时任务标记 interrupted；失败可重试，不无限循环。
"""

from __future__ import annotations

import json
import logging
import threading
import traceback
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.api.envelope import json_dumps, json_loads
from backend.app.config import Settings
from backend.app.db.models import Job
from backend.app.db.session import Database, iso_add_seconds, parse_utc, utcnow
from backend.app.worker.registry import JobContext, get_handler

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3


def recover_interrupted(database: Database) -> int:
    """启动时把 lease 超时的 running 任务标为 interrupted（可安全重试的保留原因）。"""
    now = utcnow()
    count = 0
    with database.session() as session:
        rows = session.execute(select(Job).where(Job.status == "running")).scalars().all()
        for job in rows:
            lease = parse_utc(job.lease_until)
            if lease is None or lease < datetime.now(lease.tzinfo):
                job.status = "interrupted"
                job.error_code = "INTERRUPTED"
                job.updated_at = now
                job.finished_at = now
                count += 1
        session.flush()
    return count


def _claim_next(session: Session, worker_id: str, lease_seconds: int) -> Job | None:
    now = utcnow()
    candidates = session.execute(
        select(Job.id)
        .where(Job.status == "queued", Job.available_at <= now)
        .order_by(Job.available_at, Job.created_at)
        .limit(5)
    ).scalars().all()
    for job_id in candidates:
        result = session.execute(
            update(Job)
            .where(Job.id == job_id, Job.status == "queued")
            .values(
                status="running",
                worker_id=worker_id,
                started_at=now,
                updated_at=now,
                lease_until=iso_add_seconds(lease_seconds),
                attempts=Job.attempts + 1,
                progress_json=json_dumps({"percent": 0, "stage": "running"}),
            )
        )
        if result.rowcount == 1:
            return session.get(Job, job_id)
    return None


def _update_progress(database: Database, job_id: str, progress: dict[str, Any]) -> None:
    with database.session() as session:
        session.execute(
            update(Job).where(Job.id == job_id).values(progress_json=json_dumps(progress), updated_at=utcnow())
        )


def run_job(database: Database, settings: Settings, job_id: str) -> dict[str, Any]:
    """同步执行一个已领取的任务，写回终态。返回任务结果。"""
    with database.session() as session:
        job = session.get(Job, job_id)
        if job is None:
            return {"status": "missing"}
        kind = job.kind
        payload = json_loads(job.payload_json, {}) or {}
        job.lease_until = iso_add_seconds(settings.job_lease_seconds)
        job.updated_at = utcnow()
        session.flush()
    handler = get_handler(kind)
    ctx = JobContext(
        job_id=job_id,
        kind=kind,
        payload=payload,
        settings=settings,
        database=database,
        _progress_cb=lambda p: _update_progress(database, job_id, p),
    )
    error_code = None
    result: dict[str, Any] = {}
    status = "succeeded"
    if handler is None:
        status = "failed"
        error_code = "NO_HANDLER"
    else:
        try:
            result = handler(ctx) or {}
            if result.get("partial"):
                status = "partial"
        except Exception as exc:
            logger.exception("job %s (%s) failed", job_id, kind)
            error_code = getattr(exc, "code", type(exc).__name__)
            result = {"error": str(exc), "trace": traceback.format_exc(limit=3)}
            status = "failed"
    now = utcnow()
    with database.session() as session:
        job = session.get(Job, job_id)
        if job is None:
            return {"status": status}
        job.status = status
        job.error_code = error_code
        job.result_json = json_dumps(result) if result is not None else None
        job.progress_json = json_dumps({"percent": 100, "stage": status})
        job.finished_at = now
        job.updated_at = now
        job.lease_until = None
        session.flush()
    return result


def run_pending_once(
    database: Database,
    settings: Settings,
    *,
    max_jobs: int = 10,
    kinds: set[str] | None = None,
) -> int:
    """同步跑完当前可领取任务（测试/CLI 使用）。返回执行数量。"""
    worker_id = f"sync-{threading.get_ident()}"
    processed = 0
    for _ in range(max_jobs):
        with database.session() as session:
            job = _claim_next(session, worker_id, settings.job_lease_seconds)
            job_id = job.id if job else None
            if job is not None:
                session.flush()
        if job_id is None:
            break
        if kinds is not None:
            with database.session() as session:
                job = session.get(Job, job_id)
                kind = job.kind if job else ""
            if kind not in kinds:
                with database.session() as session:
                    session.execute(
                        update(Job)
                        .where(Job.id == job_id)
                        .values(status="queued", worker_id=None, lease_until=None, updated_at=utcnow())
                    )
                continue
        run_job(database, settings, job_id)
        processed += 1
    return processed


# ---------------- scheduler ----------------


def compute_next_run_now(source: Any) -> str:
    from datetime import timedelta

    now = datetime.now().astimezone()
    if source.schedule_kind == "interval" and source.interval_seconds:
        return (now + timedelta(seconds=int(source.interval_seconds))).astimezone(tz=None).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if source.schedule_kind == "daily" and source.local_daily_time:
        try:
            hour, minute = (int(p) for p in str(source.local_daily_time).split(":")[:2])
        except (TypeError, ValueError):
            hour, minute = 3, 0
        candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= now:
            candidate = candidate + timedelta(days=1)
        return candidate.astimezone(tz=None).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return iso_add_seconds(3600)


class JobRunner(threading.Thread):
    def __init__(self, database: Database, settings: Settings, stop_event: threading.Event) -> None:
        super().__init__(name="ecom-job-runner", daemon=True)
        self.database = database
        self.settings = settings
        self.stop_event = stop_event
        self.worker_id = f"runner-{threading.get_ident()}"

    def run(self) -> None:  # pragma: no cover - 线程循环
        while not self.stop_event.is_set():
            try:
                processed = run_pending_once(self.database, self.settings, max_jobs=5)
            except Exception:
                logger.exception("job runner loop error")
                processed = 0
            if processed == 0:
                self.stop_event.wait(self.settings.job_poll_seconds)


class Scheduler(threading.Thread):
    """每 30 秒把到期的启用数据源排入同步任务（同源活跃唯一索引防重叠）。"""

    def __init__(self, database: Database, settings: Settings, stop_event: threading.Event) -> None:
        super().__init__(name="ecom-scheduler", daemon=True)
        self.database = database
        self.settings = settings
        self.stop_event = stop_event

    def run(self) -> None:  # pragma: no cover - 线程循环
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception:
                logger.exception("scheduler tick error")
            self.stop_event.wait(self.settings.scheduler_interval_seconds)

    def tick(self) -> int:
        from backend.app.domain.sources.scheduler import enqueue_due_sources

        with self.database.session() as session:
            count = enqueue_due_sources(session, self.settings)
        return count


def parse_json(value: str | None, default: Any = None) -> Any:
    try:
        return json.loads(value) if value else default
    except json.JSONDecodeError:
        return default

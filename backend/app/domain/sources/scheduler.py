"""持久化调度：每 30 秒由 worker/runner.Scheduler.tick 调用 enqueue_due_sources。

- 只调度 enabled=1 且 next_run_at 已到期的 interval/daily 来源；
- 同源活跃唯一由 DB 部分索引 ``uq_active_sync_source`` 保证，重复入队被跳过；
- 恢复/停机后只补一次：next_run_at 以“当前时间 + 间隔/下一次本地时间”重算，不堆积历史次数；
- 时间统一 UTC ISO（%Y-%m-%dT%H:%M:%S.%fZ）。
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.db.models import DataSource
from backend.app.db.session import utcnow
from backend.app.domain.common import audit
from backend.app.domain.jobs.service import create_job
from backend.app.domain.sources.schedule import compute_source_next_run
from backend.app.domain.sources.service import active_sync_job

logger = logging.getLogger(__name__)

MAX_ENQUEUE_PER_TICK = 100


def enqueue_due_sources(session: Session, settings: Settings) -> int:
    """把到期来源排入 sync 任务；返回本次新建任务数（签名必须与 runner 调用一致）。"""
    del settings  # 调度参数来自来源自身配置；保留参数与 worker/runner 调用契约一致
    now = utcnow()
    due = session.execute(
        select(DataSource)
        .where(
            DataSource.enabled == 1,
            DataSource.schedule_kind != "manual",
            DataSource.next_run_at.is_not(None),
            DataSource.next_run_at <= now,
        )
        .order_by(DataSource.next_run_at, DataSource.id)
        .limit(MAX_ENQUEUE_PER_TICK)
    ).scalars().all()
    enqueued = 0
    for source in due:
        created = False
        try:
            if active_sync_job(session, source.id) is None:
                with session.begin_nested():
                    create_job(
                        session,
                        kind="sync",
                        payload={
                            "source_id": source.id,
                            "mode": "apply",
                            "trigger_kind": "scheduled",
                            "actor": "scheduler",
                            "channel": "scheduler",
                        },
                        source_id=source.id,
                        sync_meta={
                            "source_id": source.id,
                            "trigger_kind": "scheduled",
                            "mode": "apply",
                        },
                    )
                    session.flush()
                created = True
        except IntegrityError:
            # 并发入队被 DB 部分唯一索引拒绝：跳过即可（不重复同步）
            created = False
        if created:
            enqueued += 1
            audit(
                session,
                actor="scheduler",
                channel="scheduler",
                operation="source.sync.enqueue",
                target={"source_id": source.id},
                change={"mode": "apply", "trigger_kind": "scheduled"},
            )
        source.next_run_at = compute_source_next_run(source)
        source.last_attempt_at = now
        source.updated_at = now
        session.flush()
    if enqueued:
        logger.info("scheduler enqueued %s sync job(s)", enqueued)
    return enqueued


__all__ = ["enqueue_due_sources"]

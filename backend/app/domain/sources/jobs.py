"""sync 作业处理器：注册 ``kind='sync'``，由 worker/runner 领取执行。

接入方式（由 lead 在 worker/handlers.py 增加一行导入；本模块导入即注册）::

    from backend.app.domain.sources import jobs as _sources_jobs  # noqa: F401

导入路径：``backend.app.domain.sources.jobs``。
失败处理：同步内部异常先写入 sync_runs/source 失败状态（独立事务），再抛给 runner
记 job 失败，保证“失败保留上次成功快照”。
"""

from __future__ import annotations

import logging
from typing import Any

from backend.app.domain.sources.sync import record_sync_failure, run_sync_job
from backend.app.errors import AppError
from backend.app.worker.registry import JobContext, register_handler

logger = logging.getLogger(__name__)


def handle_sync(ctx: JobContext) -> dict[str, Any]:
    try:
        with ctx.database.session() as session:
            return run_sync_job(
                session,
                job_id=ctx.job_id,
                settings=ctx.settings,
                payload=ctx.payload,
                progress=ctx.progress,
            )
    except Exception as exc:
        _record_failure(ctx, exc)
        raise


def _record_failure(ctx: JobContext, exc: Exception) -> None:
    try:
        with ctx.database.session() as session:
            record_sync_failure(session, job_id=ctx.job_id, error=exc)
    except Exception:
        logger.exception("failed to record sync failure for job %s", ctx.job_id)


register_handler("sync", handle_sync)


__all__ = ["AppError", "handle_sync"]

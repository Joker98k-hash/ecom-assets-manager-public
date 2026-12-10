"""备份作业处理器。"""

from __future__ import annotations

from backend.app.domain.maintenance.service import create_backup
from backend.app.worker.registry import JobContext, register_handler


def handle_backup_job(ctx: JobContext) -> dict:
    ctx.progress(percent=10, stage="快照数据库并收集原图")
    result = create_backup(ctx.database, ctx.settings, label=ctx.payload.get("label"))
    ctx.progress(percent=100, stage="完成")
    return result


register_handler("backup", handle_backup_job)

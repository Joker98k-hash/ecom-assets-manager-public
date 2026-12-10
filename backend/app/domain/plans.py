"""预演/提交（operation plan）基础设施。

所有写操作：preview 计算并持久化计划（不改业务记录）→ commit 在复核 revision 后原子执行。
计划 TTL 默认 15 分钟；提交是操作安全机制，不是素材版本。

任务 1 第 6 点：同一计划可重放结果（响应丢失时前端按原 plan_id 核对），
并发提交通过条件更新抢占，保证一个计划最多应用一次。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import update
from sqlalchemy.orm import Session

from backend.app.api.envelope import json_dumps, json_loads
from backend.app.db.models import OperationPlan
from backend.app.db.session import iso_add_seconds, parse_utc, utcnow
from backend.app.domain.common import audit, commit_now, new_id
from backend.app.errors import Conflict, NotFound

PreviewFn = Callable[[Session, dict[str, Any], str], dict[str, Any]]
ApplyFn = Callable[[Session, dict[str, Any], dict[str, Any], str], dict[str, Any]]

_PREVIEW: dict[str, PreviewFn] = {}
_APPLY: dict[str, ApplyFn] = {}


def register_operation(operation: str, preview_fn: PreviewFn, apply_fn: ApplyFn) -> None:
    _PREVIEW[operation] = preview_fn
    _APPLY[operation] = apply_fn


def supported_operations() -> list[str]:
    return sorted(_PREVIEW)


def preview_operation(
    session: Session,
    *,
    actor: str,
    channel: str,
    operation: str,
    payload: dict[str, Any],
    ttl_seconds: int = 900,
) -> dict[str, Any]:
    preview_fn = _PREVIEW.get(operation)
    if preview_fn is None:
        raise NotFound("UNKNOWN_OPERATION", f"不支持的操作: {operation}", supported=supported_operations())
    summary = preview_fn(session, payload, actor)
    if not isinstance(summary, dict):
        raise RuntimeError(f"preview handler for {operation} must return dict")
    preconditions = summary.pop("_preconditions", {}) or {}
    now = utcnow()
    plan = OperationPlan(
        id=new_id(),
        actor=actor,
        operation=operation,
        target_json=json_dumps({"payload": payload}),
        preconditions_json=json_dumps(preconditions),
        summary_json=json_dumps(summary),
        status="ready",
        created_at=now,
        expires_at=iso_add_seconds(ttl_seconds),
        result_json=None,
    )
    session.add(plan)
    session.flush()
    audit(
        session,
        actor=actor,
        channel=channel,
        operation=f"{operation}.preview",
        target={"plan_id": plan.id},
        change=summary,
    )
    commit_now(session)
    return {
        "plan_id": plan.id,
        "operation": operation,
        "expires_at": plan.expires_at,
        **summary,
    }


def _replay(plan: OperationPlan, actor: str) -> dict[str, Any]:
    if plan.actor != actor:
        raise Conflict("PLAN_ACTOR_MISMATCH", "计划由其他 actor 创建", plan_actor=plan.actor)
    return {
        "plan_id": plan.id,
        "operation": plan.operation,
        "status": plan.status,
        "result": json_loads(plan.result_json, {}) or {},
        "replayed": True,
    }


def commit_plan(
    session: Session,
    *,
    plan_id: str,
    actor: str,
    channel: str,
    confirm: bool,
) -> dict[str, Any]:
    plan = session.get(OperationPlan, plan_id)
    if plan is None:
        raise NotFound("PLAN_NOT_FOUND", "操作计划不存在或已清理", plan_id=plan_id)

    # 已应用：同一 actor 直接取回已保存结果（响应丢失后不重复执行业务写入）
    if plan.status == "applied":
        return _replay(plan, actor)
    if plan.status != "ready":
        raise Conflict("PLAN_NOT_READY", f"计划状态为 {plan.status}，不能提交", status=plan.status)
    expires = parse_utc(plan.expires_at)
    if expires is None or expires < datetime.now(expires.tzinfo):
        plan.status = "expired"
        session.flush()
        raise Conflict("PLAN_EXPIRED", "操作计划已过期，请重新预演", plan_id=plan_id)
    if not confirm:
        raise Conflict("CONFIRM_REQUIRED", "提交需要 confirm=true")
    if plan.actor != actor:
        raise Conflict("PLAN_ACTOR_MISMATCH", "计划由其他 actor 创建", plan_actor=plan.actor)
    apply_fn = _APPLY.get(plan.operation)
    if apply_fn is None:
        raise NotFound("UNKNOWN_OPERATION", f"不支持的操作: {plan.operation}")

    # 并发保护：条件更新抢占计划（ready → applied），只有抢到的请求执行写入。
    # 与业务写入同一事务，apply 抛错时抢占随事务一起回滚。
    claimed = session.execute(
        update(OperationPlan)
        .where(OperationPlan.id == plan_id, OperationPlan.status == "ready")
        .values(status="applied")
    )
    if claimed.rowcount != 1:
        session.expire_all()
        current = session.get(OperationPlan, plan_id)
        if current is not None and current.status == "applied":
            return _replay(current, actor)
        raise Conflict("PLAN_NOT_READY", "计划已被其他请求处理，请重新预演", plan_id=plan_id)

    payload = (json_loads(plan.target_json, {}) or {}).get("payload", {})
    preconditions = json_loads(plan.preconditions_json, {}) or {}
    result = apply_fn(session, payload, preconditions, actor)
    plan = session.get(OperationPlan, plan_id)
    plan.result_json = json_dumps(result)
    session.flush()
    audit(
        session,
        actor=actor,
        channel=channel,
        operation=plan.operation,
        target={"plan_id": plan.id, **preconditions},
        change=result,
    )
    commit_now(session)
    return {
        "plan_id": plan.id,
        "operation": plan.operation,
        "status": plan.status,
        "result": result,
        "replayed": False,
    }

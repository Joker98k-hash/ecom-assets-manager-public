"""数据源领域服务：配置、字段映射、启停/计划、手动同步入队、冲突查询与解决。

安全：DB 只存 ``credential_ref`` 不透明引用；config_json 拒绝明文凭证键；
任何 API 序列化结果都不包含 token。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.api.envelope import json_dumps, json_loads
from backend.app.db.models import (
    DataSource,
    Job,
    Product,
    SourceFieldMapping,
    SourceRecord,
    SyncConflict,
    SyncRun,
)
from backend.app.db.session import utcnow
from backend.app.domain.common import (
    audit,
    bump_revision,
    check_revision,
    display_name,
    find_or_create_category,
    new_id,
    normalize_sku,
)
from backend.app.domain.jobs.service import ACTIVE_STATUSES, create_job
from backend.app.domain.sources.diff import FieldOutcome, RecordOutcome
from backend.app.domain.sources.schedule import (
    compute_source_next_run,
    validate_schedule,
)
from backend.app.errors import Conflict, Invalid, NotFound
from backend.app.infra.wps.credentials import validate_credential_ref
from backend.app.infra.wps.errors import WpsPlaintextSecretRejected
from backend.app.infra.wps.models import (
    PROVIDERS,
    TARGET_FIELDS,
    UPDATE_POLICIES,
    MappingRule,
)

PROVIDER_SYNC_READY = {"wps_sheet", "wps_dbsheet"}
SYNC_MODES = ("preview", "apply")
TRIGGER_KINDS = ("manual", "scheduled")
CONFIG_KEYS = {
    "header_row",
    "chunk_rows",
    "max_rows",
    "max_columns",
    "page_size",
    "max_records",
    "kso1_sign",
    "authoritative_fields",
}

_SECRET_KEYWORDS = (
    "token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "appkey",
    "app_key",
    "client_secret",
    "access_key",
    "authorization",
    "credential",
    "private_key",
)


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------


def _ensure_int(value: Any, *, code: str, minimum: int, maximum: int, name: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise Invalid(code, f"{name} 必须是整数") from exc
    if not minimum <= number <= maximum:
        raise Invalid(code, f"{name} 必须在 {minimum}-{maximum} 之间")
    return number


def validate_config(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise Invalid("INVALID_SOURCE_CONFIG", "config 必须是对象")
    cleaned: dict[str, Any] = {}
    for key, value in raw.items():
        name = str(key).strip()
        lowered = name.lower()
        if any(keyword in lowered for keyword in _SECRET_KEYWORDS):
            raise WpsPlaintextSecretRejected(
                f"config 不允许保存凭证类字段（{name}）；请使用 credential_ref 不透明引用"
            )
        if name not in CONFIG_KEYS:
            raise Invalid(
                "INVALID_SOURCE_CONFIG",
                f"未知配置项：{name}（允许：{', '.join(sorted(CONFIG_KEYS))}）",
            )
        cleaned[name] = value
    # 基本类型与边界校验，避免脏配置进入调度
    if "header_row" in cleaned:
        cleaned["header_row"] = _ensure_int(
            cleaned["header_row"], code="INVALID_SOURCE_CONFIG", minimum=0, maximum=100, name="header_row"
        )
    if "chunk_rows" in cleaned:
        cleaned["chunk_rows"] = _ensure_int(
            cleaned["chunk_rows"], code="INVALID_SOURCE_CONFIG", minimum=1, maximum=5000, name="chunk_rows"
        )
    if "max_rows" in cleaned:
        cleaned["max_rows"] = _ensure_int(
            cleaned["max_rows"], code="INVALID_SOURCE_CONFIG", minimum=1, maximum=100_000, name="max_rows"
        )
    if "max_columns" in cleaned:
        cleaned["max_columns"] = _ensure_int(
            cleaned["max_columns"], code="INVALID_SOURCE_CONFIG", minimum=1, maximum=200, name="max_columns"
        )
    if "page_size" in cleaned:
        cleaned["page_size"] = _ensure_int(
            cleaned["page_size"], code="INVALID_SOURCE_CONFIG", minimum=1, maximum=500, name="page_size"
        )
    if "max_records" in cleaned:
        cleaned["max_records"] = _ensure_int(
            cleaned["max_records"], code="INVALID_SOURCE_CONFIG", minimum=1, maximum=200_000,
            name="max_records",
        )
    if "kso1_sign" in cleaned:
        cleaned["kso1_sign"] = bool(cleaned["kso1_sign"])
    if "authoritative_fields" in cleaned:
        fields = cleaned["authoritative_fields"]
        if not isinstance(fields, list) or not all(isinstance(item, str) for item in fields):
            raise Invalid("INVALID_SOURCE_CONFIG", "authoritative_fields 必须是字段名数组")
        unknown = [item for item in fields if item not in TARGET_FIELDS]
        if unknown:
            raise Invalid("INVALID_SOURCE_CONFIG", f"authoritative_fields 含未知字段：{unknown}")
        cleaned["authoritative_fields"] = list(dict.fromkeys(fields))
    if len(json_dumps(cleaned)) > 4000:
        raise Invalid("INVALID_SOURCE_CONFIG", "config 过大")
    return cleaned


def validate_mappings(raw: Any) -> list[MappingRule]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise Invalid("INVALID_MAPPING", "mappings 必须是数组")
    rules: list[MappingRule] = []
    seen_targets: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise Invalid("INVALID_MAPPING", "每条映射必须是对象")
        ref = str(item.get("external_field_ref") or "").strip()
        if not ref or len(ref) > 256:
            raise Invalid("INVALID_MAPPING", "external_field_ref 不能为空且不超过 256 字符")
        target = str(item.get("target_field") or "").strip()
        if target not in TARGET_FIELDS:
            raise Invalid(
                "INVALID_MAPPING", f"target_field 只能是 {', '.join(TARGET_FIELDS)}（收到 {target}）"
            )
        if target in seen_targets:
            raise Invalid("INVALID_MAPPING", f"target_field 重复映射：{target}")
        seen_targets.add(target)
        policy = str(item.get("update_policy") or "sync").strip()
        if policy not in UPDATE_POLICIES:
            raise Invalid("INVALID_MAPPING", f"update_policy 只能是 {', '.join(UPDATE_POLICIES)}")
        priority = _ensure_int(
            item.get("priority", 0), code="INVALID_MAPPING", minimum=0, maximum=1000, name="priority"
        )
        allow_empty = bool(item.get("allow_empty", False))
        rules.append(
            MappingRule(
                external_field_ref=ref,
                target_field=target,
                update_policy=policy,
                priority=priority,
                allow_empty=allow_empty,
            )
        )
    return rules


def _validate_ref(value: Any, *, name: str, required: bool) -> str | None:
    text = str(value or "").strip()
    if not text:
        if required:
            raise Invalid("INVALID_SOURCE", f"{name} 不能为空")
        return None
    if len(text) > 512:
        raise Invalid("INVALID_SOURCE", f"{name} 不能超过 512 字符")
    return text


def _validate_schedule_payload(payload: dict[str, Any]) -> dict[str, object]:
    schedule = payload.get("schedule")
    if schedule is None:
        schedule = {
            "kind": payload.get("schedule_kind", "manual"),
            "interval_seconds": payload.get("interval_seconds"),
            "local_daily_time": payload.get("local_daily_time"),
            "timezone": payload.get("timezone", "Asia/Shanghai"),
        }
    if not isinstance(schedule, dict):
        raise Invalid("INVALID_SCHEDULE", "schedule 必须是对象")
    return validate_schedule(
        kind=schedule.get("kind"),
        interval_seconds=schedule.get("interval_seconds"),
        local_daily_time=schedule.get("local_daily_time"),
        timezone=schedule.get("timezone"),
    )


# ---------------------------------------------------------------------------
# 序列化
# ---------------------------------------------------------------------------


def _safe_config(source: DataSource) -> dict[str, Any]:
    config = json_loads(source.config_json, {})
    if not isinstance(config, dict):
        return {}
    return {
        key: value
        for key, value in config.items()
        if not any(keyword in str(key).lower() for keyword in _SECRET_KEYWORDS)
    }


def source_to_dict(source: DataSource, mappings: Sequence[SourceFieldMapping]) -> dict[str, Any]:
    return {
        "id": source.id,
        "name": source.name,
        "provider": source.provider,
        "file_ref": source.file_ref,
        "sheet_ref": source.sheet_ref,
        "view_ref": source.view_ref,
        "credential_ref": source.credential_ref,
        "enabled": bool(source.enabled),
        "config": _safe_config(source),
        "schedule": {
            "kind": source.schedule_kind,
            "interval_seconds": source.interval_seconds,
            "local_daily_time": source.local_daily_time,
            "timezone": source.timezone,
            "next_run_at": source.next_run_at,
        },
        "connection_status": source.connection_status,
        "last_success_at": source.last_success_at,
        "last_attempt_at": source.last_attempt_at,
        "revision": source.revision,
        "mappings": [mapping_to_dict(mapping) for mapping in mappings],
        "created_at": source.created_at,
        "updated_at": source.updated_at,
    }


def mapping_to_dict(mapping: SourceFieldMapping) -> dict[str, Any]:
    return {
        "id": mapping.id,
        "external_field_ref": mapping.external_field_ref,
        "target_field": mapping.target_field,
        "update_policy": mapping.update_policy,
        "priority": mapping.priority,
        "allow_empty": bool(mapping.allow_empty),
    }


# ---------------------------------------------------------------------------
# 查询与写入
# ---------------------------------------------------------------------------


def get_source_or_404(session: Session, source_id: str) -> DataSource:
    source = session.get(DataSource, source_id)
    if source is None:
        raise NotFound("SOURCE_NOT_FOUND", "数据源不存在", source_id=source_id)
    return source


def get_mappings(session: Session, source_id: str) -> list[SourceFieldMapping]:
    rows = session.execute(
        select(SourceFieldMapping)
        .where(SourceFieldMapping.source_id == source_id)
        .order_by(SourceFieldMapping.target_field)
    ).scalars().all()
    return list(rows)


def mapping_rules(session: Session, source_id: str) -> list[MappingRule]:
    return [
        MappingRule(
            external_field_ref=row.external_field_ref,
            target_field=row.target_field,
            update_policy=row.update_policy,
            priority=int(row.priority or 0),
            allow_empty=bool(row.allow_empty),
        )
        for row in get_mappings(session, source_id)
    ]


def list_sources(
    session: Session, *, offset: int = 0, limit: int = 50
) -> tuple[list[tuple[DataSource, list[SourceFieldMapping]]], int]:
    total = session.execute(select(func.count()).select_from(DataSource)).scalar_one()
    rows = session.execute(
        select(DataSource).order_by(DataSource.created_at, DataSource.id).offset(offset).limit(limit)
    ).scalars().all()
    return [(source, get_mappings(session, source.id)) for source in rows], int(total)


def _replace_mappings(session: Session, source_id: str, rules: Sequence[MappingRule]) -> None:
    session.execute(delete(SourceFieldMapping).where(SourceFieldMapping.source_id == source_id))
    for rule in rules:
        session.add(
            SourceFieldMapping(
                id=new_id(),
                source_id=source_id,
                external_field_ref=rule.external_field_ref,
                target_field=rule.target_field,
                update_policy=rule.update_policy,
                priority=int(rule.priority),
                allow_empty=1 if rule.allow_empty else 0,
            )
        )
    session.flush()


def _apply_schedule(source: DataSource, schedule: dict[str, object], *, enabled: bool) -> None:
    source.schedule_kind = str(schedule["schedule_kind"])
    source.interval_seconds = schedule["interval_seconds"]  # type: ignore[assignment]
    source.local_daily_time = schedule["local_daily_time"]  # type: ignore[assignment]
    source.timezone = str(schedule["timezone"])
    source.next_run_at = compute_source_next_run(source) if enabled else None


def create_source(
    session: Session,
    *,
    payload: dict[str, Any],
    actor: str,
    channel: str,
) -> DataSource:
    name = display_name(payload.get("name"))[:200]
    provider = str(payload.get("provider") or "").strip()
    if provider not in PROVIDERS:
        raise Invalid("INVALID_SOURCE", f"provider 只能是 {', '.join(PROVIDERS)}")
    file_ref = _validate_ref(payload.get("file_ref"), name="file_ref", required=True)
    sheet_ref = _validate_ref(payload.get("sheet_ref"), name="sheet_ref", required=True)
    view_ref = _validate_ref(payload.get("view_ref"), name="view_ref", required=False)
    credential_ref = validate_credential_ref(payload.get("credential_ref"))
    enabled = bool(payload.get("enabled", False))
    config = validate_config(payload.get("config"))
    rules = validate_mappings(payload.get("mappings"))
    schedule = _validate_schedule_payload(payload)
    now = utcnow()
    source = DataSource(
        id=new_id(),
        name=name,
        provider=provider,
        file_ref=str(file_ref),
        sheet_ref=str(sheet_ref),
        view_ref=view_ref,
        credential_ref=credential_ref,
        enabled=1 if enabled else 0,
        config_json=json_dumps(config),
        schedule_kind="manual",
        interval_seconds=None,
        local_daily_time=None,
        timezone="Asia/Shanghai",
        next_run_at=None,
        last_success_at=None,
        last_attempt_at=None,
        connection_status="unverified",
        revision=1,
        created_at=now,
        updated_at=now,
    )
    session.add(source)
    session.flush()
    _apply_schedule(source, schedule, enabled=enabled)
    if enabled:
        source.connection_status = "unverified"
    _replace_mappings(session, source.id, rules)
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="source.create",
        target={"source_id": source.id, "provider": provider},
        change={"name": name, "enabled": enabled, "mappings": len(rules), "schedule": schedule},
    )
    session.flush()
    return source


def update_source(
    session: Session,
    *,
    source: DataSource,
    payload: dict[str, Any],
    expected_revision: int | None,
    actor: str,
    channel: str,
) -> DataSource:
    check_revision(source, expected_revision, what="数据源")
    changed: list[str] = []
    if "name" in payload and payload["name"] is not None:
        source.name = display_name(payload["name"])[:200]
        changed.append("name")
    identity_changed = False
    for field_name in ("file_ref", "sheet_ref", "view_ref"):
        if field_name in payload:
            value = _validate_ref(
                payload[field_name], name=field_name, required=field_name != "view_ref"
            )
            if getattr(source, field_name) != value:
                setattr(source, field_name, value)
                changed.append(field_name)
                identity_changed = True
    if "credential_ref" in payload:
        new_ref = validate_credential_ref(payload["credential_ref"])
        if new_ref != source.credential_ref:
            source.credential_ref = new_ref
            changed.append("credential_ref")
            identity_changed = True
    if "config" in payload:
        source.config_json = json_dumps(validate_config(payload["config"]))
        changed.append("config")
    rules: list[MappingRule] | None = None
    if "mappings" in payload:
        rules = validate_mappings(payload["mappings"])
        changed.append("mappings")
    if "enabled" in payload and payload["enabled"] is not None:
        new_enabled = bool(payload["enabled"])
        if new_enabled != bool(source.enabled):
            source.enabled = 1 if new_enabled else 0
            changed.append("enabled")
            if new_enabled and source.connection_status == "paused":
                source.connection_status = "unverified"
            elif not new_enabled:
                source.connection_status = "paused"
    schedule_payload: dict[str, Any] | None = None
    if "schedule" in payload and payload["schedule"] is not None:
        schedule_payload = {"schedule": payload["schedule"]}
    else:
        for key in ("schedule_kind", "interval_seconds", "local_daily_time", "timezone"):
            if key in payload:
                schedule_payload = payload
                break
    if schedule_payload is not None:
        schedule = _validate_schedule_payload(schedule_payload)
        _apply_schedule(source, schedule, enabled=bool(source.enabled))
        changed.append("schedule")
    # 启停/计划变化后重算下次运行；停用来源不保留“下次运行”
    if "enabled" in payload or schedule_payload is not None:
        source.next_run_at = compute_source_next_run(source) if bool(source.enabled) else None
    if not bool(source.enabled):
        source.next_run_at = None
    if identity_changed and bool(source.enabled):
        source.connection_status = "unverified"
    elif not bool(source.enabled) and source.connection_status != "paused":
        source.connection_status = "paused"
    bump_revision(source)
    if rules is not None:
        _replace_mappings(session, source.id, rules)
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="source.update",
        target={"source_id": source.id},
        change={"changed": changed},
    )
    session.flush()
    return source


def record_connection_status(session: Session, source: DataSource, status: str) -> None:
    source.connection_status = status
    source.updated_at = utcnow()
    session.flush()


# ---------------------------------------------------------------------------
# 同步入队与字段权威
# ---------------------------------------------------------------------------


def active_sync_job(session: Session, source_id: str) -> Job | None:
    return session.execute(
        select(Job)
        .where(Job.kind == "sync", Job.source_id == source_id, Job.status.in_(ACTIVE_STATUSES))
        .order_by(Job.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()


def validate_ready_for_sync(source: DataSource, rules: Sequence[MappingRule]) -> None:
    if source.provider not in PROVIDER_SYNC_READY:
        raise Conflict(
            "SOURCE_PROVIDER_UNAVAILABLE",
            f"来源类型 {source.provider} 尚未在真实授权下验证，不能执行同步",
        )
    if not rules:
        raise Conflict("SOURCE_MAPPING_REQUIRED", "数据源尚未配置字段映射，无法同步")
    targets = {rule.target_field for rule in rules}
    if "sku_code" not in targets:
        raise Conflict("SOURCE_MAPPING_REQUIRED", "字段映射必须包含 sku_code（SKU 匹配锚点）")
    if not source.file_ref or not source.sheet_ref:
        raise Conflict("SOURCE_CONFIG_INCOMPLETE", "数据源缺少 file_ref/sheet_ref")


def enqueue_sync_job(
    session: Session,
    *,
    source: DataSource,
    mode: str,
    trigger_kind: str,
    actor: str,
    channel: str,
) -> Job:
    if mode not in SYNC_MODES:
        raise Invalid("INVALID_SYNC_MODE", "mode 只能是 preview 或 apply")
    if trigger_kind not in TRIGGER_KINDS:
        raise Invalid("INVALID_TRIGGER", "trigger_kind 只能是 manual 或 scheduled")
    rules = mapping_rules(session, source.id)
    validate_ready_for_sync(source, rules)
    active = active_sync_job(session, source.id)
    if active is not None:
        raise Conflict(
            "SOURCE_SYNC_ACTIVE",
            "该来源已有排队/运行中的同步任务，请等待完成或查询现有任务",
            active_job_id=active.id,
        )
    try:
        with session.begin_nested():
            job = create_job(
                session,
                kind="sync",
                payload={
                    "source_id": source.id,
                    "mode": mode,
                    "trigger_kind": trigger_kind,
                    "actor": actor,
                    "channel": channel,
                },
                source_id=source.id,
                sync_meta={"source_id": source.id, "trigger_kind": trigger_kind, "mode": mode},
            )
            session.flush()
    except IntegrityError as exc:  # 同源活跃唯一（DB 部分索引 uq_active_sync_source）
        active = active_sync_job(session, source.id)
        raise Conflict(
            "SOURCE_SYNC_ACTIVE",
            "该来源已有排队/运行中的同步任务（并发入队被数据库唯一索引阻止）",
            active_job_id=active.id if active else None,
        ) from exc
    source.last_attempt_at = utcnow()
    source.updated_at = utcnow()
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="source.sync.enqueue",
        target={"source_id": source.id, "job_id": job.id},
        change={"mode": mode, "trigger_kind": trigger_kind},
    )
    session.flush()
    return job


def compute_field_authority(
    session: Session, source: DataSource, rules: Sequence[MappingRule]
) -> dict[str, str]:
    """计算每个字段的权威方向：external / local / none（none 表示同级或未知 → 冲突）。"""
    config = _safe_config(source)
    explicit = set(config.get("authoritative_fields") or [])
    own = {rule.target_field: int(rule.priority or 0) for rule in rules}
    others_max: dict[str, int] = {}
    rows = session.execute(
        select(SourceFieldMapping.target_field, SourceFieldMapping.priority)
        .join(DataSource, DataSource.id == SourceFieldMapping.source_id)
        .where(DataSource.id != source.id, DataSource.enabled == 1)
    ).all()
    for target_field, priority in rows:
        others_max[target_field] = max(others_max.get(target_field, 0), int(priority or 0))
    authority: dict[str, str] = {}
    for target, priority in own.items():
        if target in explicit:
            authority[target] = "external"
        elif priority > others_max.get(target, 0):
            authority[target] = "external"
        elif priority < others_max.get(target, 0):
            authority[target] = "local"
        else:
            authority[target] = "none"
    return authority


# ---------------------------------------------------------------------------
# 冲突
# ---------------------------------------------------------------------------


def _conflict_json(value: Any) -> str:
    return json_dumps({"value": value})


def upsert_conflicts(
    session: Session,
    *,
    sync_job_id: str,
    source_id: str,
    outcome: RecordOutcome,
    local_product: Product | None,
) -> list[SyncConflict]:
    rows: list[SyncConflict] = []
    for field_outcome in outcome.conflicts:
        rows.append(
            _upsert_one_conflict(
                session,
                sync_job_id=sync_job_id,
                source_id=source_id,
                outcome=outcome,
                field_outcome=field_outcome,
                local_product=local_product,
            )
        )
    if rows:
        session.flush()
    return rows


def _upsert_one_conflict(
    session: Session,
    *,
    sync_job_id: str,
    source_id: str,
    outcome: RecordOutcome,
    field_outcome: FieldOutcome,
    local_product: Product | None,
) -> SyncConflict:
    existing = session.execute(
        select(SyncConflict)
        .join(SyncRun, SyncConflict.sync_job_id == SyncRun.job_id)
        .where(
            SyncRun.source_id == source_id,
            SyncConflict.external_record_key == outcome.anchor,
            SyncConflict.field_name == field_outcome.target_field,
            SyncConflict.status == "open",
        )
        .order_by(SyncConflict.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if existing is not None:
        existing.sync_job_id = sync_job_id
        existing.sku_id = local_product.id if local_product else existing.sku_id
        existing.base_json = _conflict_json(field_outcome.base)
        existing.local_json = _conflict_json(field_outcome.local)
        existing.external_json = _conflict_json(field_outcome.external)
        existing.reason = field_outcome.reason
        return existing
    conflict = SyncConflict(
        id=new_id(),
        sync_job_id=sync_job_id,
        external_record_key=outcome.anchor,
        sku_id=local_product.id if local_product else None,
        field_name=field_outcome.target_field,
        base_json=_conflict_json(field_outcome.base),
        local_json=_conflict_json(field_outcome.local),
        external_json=_conflict_json(field_outcome.external),
        reason=field_outcome.reason,
        status="open",
        resolution_json=None,
        created_at=utcnow(),
        resolved_at=None,
    )
    session.add(conflict)
    return conflict


def list_conflicts(
    session: Session,
    *,
    source_id: str | None = None,
    status: str | None = "open",
    offset: int = 0,
    limit: int = 50,
) -> tuple[list[tuple[SyncConflict, str]], int]:
    stmt = select(SyncConflict, SyncRun.source_id).join(SyncRun, SyncConflict.sync_job_id == SyncRun.job_id)
    count_stmt = select(func.count()).select_from(SyncConflict).join(
        SyncRun, SyncConflict.sync_job_id == SyncRun.job_id
    )
    if source_id:
        stmt = stmt.where(SyncRun.source_id == source_id)
        count_stmt = count_stmt.where(SyncRun.source_id == source_id)
    if status:
        stmt = stmt.where(SyncConflict.status == status)
        count_stmt = count_stmt.where(SyncConflict.status == status)
    total = session.execute(count_stmt).scalar_one()
    rows = session.execute(
        stmt.order_by(SyncConflict.created_at.desc(), SyncConflict.id).offset(offset).limit(limit)
    ).all()
    return [(row, source_id_value) for row, source_id_value in rows], int(total)


def conflict_to_dict(session: Session, conflict: SyncConflict, source_id: str) -> dict[str, Any]:
    sku_code = None
    if conflict.sku_id:
        product = session.get(Product, conflict.sku_id)
        sku_code = product.sku_code if product else None
    if sku_code is None and conflict.external_record_key:
        record = session.get(SourceRecord, (source_id, conflict.external_record_key))
        if record is not None:
            sku_code = record.last_sku_code
    return {
        "id": conflict.id,
        "source_id": source_id,
        "sync_job_id": conflict.sync_job_id,
        "external_record_key": conflict.external_record_key,
        "sku_id": conflict.sku_id,
        "sku_code": sku_code,
        "field_name": conflict.field_name,
        "base": json_loads(conflict.base_json, {}),
        "local": json_loads(conflict.local_json, {}),
        "external": json_loads(conflict.external_json, {}),
        "reason": conflict.reason,
        "status": conflict.status,
        "resolution": json_loads(conflict.resolution_json, None),
        "created_at": conflict.created_at,
        "resolved_at": conflict.resolved_at,
    }


def resolve_conflict(
    session: Session,
    *,
    conflict_id: str,
    resolution: str,
    expected_revision: int | None,
    actor: str,
    channel: str,
) -> tuple[dict[str, Any], str]:
    if resolution not in {"local", "external", "ignore"}:
        raise Invalid("INVALID_RESOLUTION", "resolution 只能是 local / external / ignore")
    conflict = session.get(SyncConflict, conflict_id)
    if conflict is None:
        raise NotFound("CONFLICT_NOT_FOUND", "冲突不存在", conflict_id=conflict_id)
    if conflict.status != "open":
        raise Conflict("CONFLICT_ALREADY_RESOLVED", f"冲突状态为 {conflict.status}，不能重复处理")
    run = session.get(SyncRun, conflict.sync_job_id)
    if run is None:  # pragma: no cover - FK 保证
        raise NotFound("SYNC_RUN_NOT_FOUND", "同步运行记录不存在")
    source = session.get(DataSource, run.source_id)
    if source is None:  # pragma: no cover - FK 保证
        raise NotFound("SOURCE_NOT_FOUND", "数据源不存在")
    external_value = str((json_loads(conflict.external_json, {}) or {}).get("value") or "")
    local_value = str((json_loads(conflict.local_json, {}) or {}).get("value") or "")
    now = utcnow()
    applied: dict[str, Any] = {}
    if resolution == "external":
        if not conflict.sku_id or not conflict.field_name:
            raise Conflict(
                "CONFLICT_NOT_APPLICABLE",
                "该冲突缺少 SKU 或字段，无法直接采用外部值；请先完成一次成功的 apply 同步",
            )
        product = session.get(Product, conflict.sku_id)
        if product is None:
            raise NotFound("PRODUCT_NOT_FOUND", "冲突关联的产品不存在", sku_id=conflict.sku_id)
        check_revision(product, expected_revision, what="产品资料")
        target = conflict.field_name
        if target not in TARGET_FIELDS:
            raise Invalid("CONFLICT_NOT_APPLICABLE", f"冲突字段不可写：{target}")
        if target == "category":
            if not external_value.strip():
                raise Invalid("EMPTY_CATEGORY", "外部值为空，不能覆盖品类")
            category = find_or_create_category(session, external_value)
            product.category_id = category.id
            applied[target] = external_value
        elif target == "sku_code":
            new_sku = normalize_sku(external_value)
            duplicated = session.execute(
                select(Product).where(Product.sku_code == new_sku, Product.id != product.id)
            ).scalar_one_or_none()
            if duplicated is not None:
                raise Conflict("DUPLICATE_SKU", "该 SKU 已被其他产品使用，不能改号", sku_code=new_sku)
            product.sku_code = new_sku
            applied[target] = new_sku
        else:
            if not external_value.strip():
                raise Invalid("EMPTY_VALUE", f"{target} 外部值为空，不能覆盖")
            setattr(product, target, external_value.strip())
            applied[target] = external_value.strip()
        bump_revision(product)
        _accept_external_baseline(
            session, source_id=run.source_id, anchor=conflict.external_record_key,
            target=target, value=applied[target],
        )
        conflict.status = "resolved"
        conflict.resolution_json = json_dumps(
            {"resolution": "external", "actor": actor, "applied": applied, "previous": local_value}
        )
        conflict.resolved_at = now
    elif resolution == "local":
        conflict.status = "resolved"
        conflict.resolution_json = json_dumps(
            {"resolution": "local", "actor": actor, "kept": local_value, "rejected": external_value}
        )
        conflict.resolved_at = now
        # 记录“已见外部值”作为新基准：之后外部不变时走 LOCAL_EDITED 保留本地，不再反复冲突
        if conflict.field_name and conflict.external_record_key:
            _accept_external_baseline(
                session, source_id=run.source_id, anchor=conflict.external_record_key,
                target=conflict.field_name, value=external_value,
            )
    else:
        conflict.status = "ignored"
        conflict.resolution_json = json_dumps(
            {"resolution": "ignore", "actor": actor, "local": local_value, "external": external_value}
        )
        conflict.resolved_at = now
        if conflict.field_name and conflict.external_record_key:
            _accept_external_baseline(
                session, source_id=run.source_id, anchor=conflict.external_record_key,
                target=conflict.field_name, value=external_value,
            )
    session.flush()
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="source.conflict.resolve",
        target={
            "conflict_id": conflict.id,
            "source_id": run.source_id,
            "field": conflict.field_name,
            "external_record_key": conflict.external_record_key,
        },
        change={"resolution": resolution, "applied": applied, "local": local_value, "external": external_value},
    )
    session.flush()
    return conflict_to_dict(session, conflict, run.source_id), run.source_id


def _accept_external_baseline(
    session: Session, *, source_id: str, anchor: str | None, target: str, value: str
) -> None:
    if not anchor:
        return
    record = session.get(SourceRecord, (source_id, anchor))
    if record is None:
        return
    snapshot = json_loads(record.last_success_snapshot_json, {}) or {}
    if not isinstance(snapshot, dict):
        snapshot = {}
    fields = snapshot.get("fields")
    if not isinstance(fields, dict):
        fields = {}
    fields[target] = value
    snapshot["fields"] = fields
    record.last_success_snapshot_json = json_dumps(snapshot)


# ---------------------------------------------------------------------------
# 同步运行辅助（供 sync.py 使用）
# ---------------------------------------------------------------------------


def synced_sources_for_field(
    session: Session, *, target_field: str, exclude_source_id: str
) -> list[tuple[str, int]]:
    rows = session.execute(
        select(SourceFieldMapping.source_id, SourceFieldMapping.priority).where(
            SourceFieldMapping.target_field == target_field,
            SourceFieldMapping.source_id != exclude_source_id,
        )
    ).all()
    return [(str(source_id), int(priority or 0)) for source_id, priority in rows]


def now_utc() -> datetime:
    return datetime.now(UTC)


__all__ = [
    "CONFIG_KEYS",
    "SYNC_MODES",
    "TRIGGER_KINDS",
    "active_sync_job",
    "compute_field_authority",
    "conflict_to_dict",
    "create_source",
    "enqueue_sync_job",
    "get_mappings",
    "get_source_or_404",
    "list_conflicts",
    "list_sources",
    "mapping_rules",
    "mapping_to_dict",
    "now_utc",
    "record_connection_status",
    "resolve_conflict",
    "source_to_dict",
    "synced_sources_for_field",
    "update_source",
    "upsert_conflicts",
    "validate_config",
    "validate_mappings",
    "validate_ready_for_sync",
]

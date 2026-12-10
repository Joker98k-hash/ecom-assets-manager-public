"""同步执行：完整读取 → 归一化/字段校验 → 三方差异 → 导入批次 → apply 提交与快照。

硬性规则：

- 全部分页成功后才提交快照；任何读取/校验失败保留上次成功数据（不写 source_records）；
- preview 不改主数据也不改基准快照，只持久化 sync_runs 统计与预览批次；
- apply 复用 domain/imports 引擎（build_batch / commit_batch，source_kind='wps'），
  同一事务内完成产品写入、冲突与快照，异常整体回滚；
- 空值不覆盖、来源记录消失不删除（仅标记 not_seen）；
- 冲突保留本地值并进入冲突列表，未解决冲突不算成功覆盖。
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.envelope import json_dumps, json_loads
from backend.app.config import Settings
from backend.app.db.models import (
    DataSource,
    ImportBatch,
    Job,
    Product,
    SourceRecord,
    SyncConflict,
    SyncRun,
)
from backend.app.db.session import utcnow
from backend.app.domain.common import audit, normalize_sku
from backend.app.domain.imports.parser import ParsedTable, RawRecord
from backend.app.domain.imports.service import build_batch, commit_batch
from backend.app.domain.sources.diff import (
    CONFLICT,
    ERROR,
    INSERT,
    UNCHANGED,
    UPDATE,
    FieldOutcome,
    RecordOutcome,
    compare_record,
    count_record_actions,
)
from backend.app.domain.sources.service import (
    compute_field_authority,
    get_source_or_404,
    mapping_rules,
    upsert_conflicts,
)
from backend.app.errors import Invalid, NotFound
from backend.app.infra import wps as wps_infra
from backend.app.infra.wps.models import (
    PROVIDER_DBSHEET,
    ExternalRow,
    MappingRule,
    SourceSchema,
)

ProgressFn = Callable[..., None]

logger = logging.getLogger(__name__)

REQUIRED_INSERT_FIELDS = ("sku_code", "product_name", "category")
AUTH_FAILURE_CODES = {"WPS_REAUTH_REQUIRED", "WPS_CREDENTIAL_MISSING", "WPS_FORBIDDEN"}


def _safe_progress(progress: ProgressFn | None) -> ProgressFn:
    """进度更新是“尽力而为”：独立会话写 jobs 进度，失败（如 SQLite 写锁）不影响同步本身。"""

    def _report(**values: Any) -> None:
        if progress is None:
            return
        try:
            progress(**values)
        except Exception:
            logger.debug("sync progress update skipped", exc_info=True)

    return _report


@dataclass
class SyncPlan:
    outcomes: list[RecordOutcome] = field(default_factory=list)
    record_conflicts: list[dict[str, Any]] = field(default_factory=list)
    batch_records: list[RawRecord] = field(default_factory=list)
    counts: dict[str, Any] = field(default_factory=dict)
    anchors: set[str] = field(default_factory=set)
    local_by_anchor: dict[str, Product | None] = field(default_factory=dict)
    external_by_anchor: dict[str, dict[str, str]] = field(default_factory=dict)
    base_by_anchor: dict[str, dict[str, str] | None] = field(default_factory=dict)
    warnings: list[dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def run_sync_job(
    session: Session,
    *,
    job_id: str,
    settings: Settings,
    payload: dict[str, Any],
    progress: ProgressFn | None = None,
) -> dict[str, Any]:
    report = _safe_progress(progress)
    job = session.get(Job, job_id)
    if job is None:
        raise NotFound("JOB_NOT_FOUND", "同步任务不存在", job_id=job_id)
    run = session.get(SyncRun, job_id)
    if run is None:
        raise NotFound("SYNC_RUN_NOT_FOUND", "同步运行记录不存在", job_id=job_id)
    source = get_source_or_404(session, run.source_id)
    mode = str(payload.get("mode") or run.mode or "preview")
    trigger_kind = str(payload.get("trigger_kind") or run.trigger_kind or "manual")
    actor = str(payload.get("actor") or "scheduler" if trigger_kind == "scheduled" else "owner")
    channel = str(payload.get("channel") or ("scheduler" if trigger_kind == "scheduled" else "web"))
    rules = mapping_rules(session, source.id)
    report(percent=5, stage="reading", mode=mode, source_id=source.id)

    adapter = wps_infra.build_adapter(source, settings, mappings=rules)
    if getattr(adapter, "is_mock", False):
        raise Invalid("MOCK_ADAPTER_FORBIDDEN", "Mock 适配器仅用于测试，不得用于真实同步/验收")
    schema = adapter.discover_schema()
    rows, warnings = _read_all(adapter, report)
    report(percent=50, stage="diff", rows=len(rows))
    plan = _build_plan(
        session,
        source=source,
        rules=rules,
        rows=rows,
        warnings=warnings,
        schema=schema,
        report=report,
    )
    batch: ImportBatch | None = None
    conflict_rows: list[SyncConflict] = []
    commit_result: dict[str, Any] | None = None
    if plan.batch_records:
        parsed = ParsedTable(
            records=plan.batch_records,
            mapping={
                "columns": {rule.target_field: rule.external_field_ref for rule in rules},
                "has_header": True,
                "header_row": _header_row_hint(source),
            },
            has_header=True,
            warnings=list(warnings),
        )
        batch = build_batch(
            session,
            parsed=parsed,
            mode="upsert",
            source_kind="wps",
            source_name=f"WPS 同步：{source.name}"[:255],
            actor=actor,
            channel=channel,
        )
    if mode == "apply":
        if batch is not None:
            commit_result = commit_batch(
                session,
                batch_id=batch.id,
                mode="upsert",
                allow_valid_only=True,
                confirm=True,
                actor=actor,
                channel=channel,
            )
        for conflict in plan.record_conflicts:
            conflict_rows.append(_upsert_record_level_conflict(session, run=run, entry=conflict))
        for outcome in plan.outcomes:
            if outcome.conflicts:
                conflict_rows.extend(
                    upsert_conflicts(
                        session,
                        sync_job_id=run.job_id,
                        source_id=source.id,
                        outcome=outcome,
                        local_product=plan.local_by_anchor.get(outcome.anchor),
                    )
                )
        not_seen = _persist_snapshots(session, source=source, plan=plan, run=run)
        plan.counts["not_seen"] = not_seen
    counts = _final_counts(plan, batch, commit_result)
    _finish_success(
        session,
        run=run,
        source=source,
        mode=mode,
        trigger_kind=trigger_kind,
        batch=batch,
        counts=counts,
        conflicts=conflict_rows,
        actor=actor,
        channel=channel,
    )
    return {
        "job_id": job.id,
        "source_id": source.id,
        "mode": mode,
        "provider": source.provider,
        "trigger_kind": trigger_kind,
        "batch_id": batch.id if batch is not None else None,
        "counts": counts,
        "conflicts": [
            {
                "id": conflict.id,
                "external_record_key": conflict.external_record_key,
                "field_name": conflict.field_name,
                "reason": conflict.reason,
                "status": conflict.status,
            }
            for conflict in conflict_rows
        ],
        "warnings": list(plan.warnings),
        "snapshot_complete": True,
        "last_success_at": source.last_success_at,
    }


# ---------------------------------------------------------------------------
# 读取与计划
# ---------------------------------------------------------------------------


def _header_row_hint(source: DataSource) -> int | None:
    config = json_loads(source.config_json, {}) or {}
    if isinstance(config, dict) and "header_row" in config:
        try:
            return int(config["header_row"])
        except (TypeError, ValueError):
            return None
    return None


def _read_all(adapter: Any, report: ProgressFn) -> tuple[list[ExternalRow], list[dict[str, Any]]]:
    rows: list[ExternalRow] = []
    warnings: list[dict[str, Any]] = []
    pages = 0
    for page in adapter.read_pages():
        pages += 1
        rows.extend(page.rows)
        warnings.extend(page.warnings)
        report(percent=min(49, 10 + pages * 5), stage="reading", pages=pages, rows=len(rows))
    return rows, warnings


def _base_fields(snapshot_json: str | None) -> dict[str, str] | None:
    snapshot = json_loads(snapshot_json, {}) or {}
    if not isinstance(snapshot, dict):
        return None
    fields = snapshot.get("fields")
    if isinstance(fields, dict):
        return {str(key): str(value) for key, value in fields.items() if value is not None}
    # 兼容早期可能直接存字段字典的记录
    compat = {key: value for key, value in snapshot.items() if isinstance(value, str)}
    return compat or None


def _local_fields(product: Product | None, category_name_by_id: dict[str, str]) -> dict[str, Any] | None:
    if product is None:
        return None
    return {
        "category": category_name_by_id.get(product.category_id, ""),
        "product_name": product.product_name,
        "sku_code": product.sku_code,
        "spec": product.spec or "",
        "note": product.note or "",
        "revision": product.revision,
        "_product_id": product.id,
    }


def _build_plan(
    session: Session,
    *,
    source: DataSource,
    rules: Sequence[MappingRule],
    rows: Sequence[ExternalRow],
    warnings: Sequence[dict[str, Any]],
    schema: SourceSchema,
    report: ProgressFn,
) -> SyncPlan:
    plan = SyncPlan(warnings=list(warnings))
    outcomes: list[RecordOutcome] = []
    authority = compute_field_authority(session, source, rules)
    normalized: list[tuple[ExternalRow, dict[str, str], str]] = []
    for index, row in enumerate(rows):
        values = _normalize_row(row, rules, schema)
        if row.anchor:
            anchor = row.anchor
        else:
            sku = str(values.get("sku_code") or "").strip()
            anchor = normalize_sku(sku) if sku else f"row:{row.row_no or index + 1}"
        normalized.append((row, values, anchor))
    anchors = {anchor for _row, _values, anchor in normalized}
    plan.anchors = anchors
    existing_records = _load_source_records(session, source.id, anchors)
    record_owner_by_sku_id = {
        str(record.sku_id): record.external_record_key
        for record in session.execute(
            select(SourceRecord).where(
                SourceRecord.source_id == source.id, SourceRecord.sku_id.is_not(None)
            )
        ).scalars().all()
    }
    external_skus = {
        str(values.get("sku_code") or "").strip()
        for _row, values, _anchor in normalized
        if str(values.get("sku_code") or "").strip()
    }
    products_by_sku, category_names = _load_products(session, external_skus)
    seen_skus: dict[str, str] = {}
    for row, values, anchor in normalized:
        sku = str(values.get("sku_code") or "").strip()
        record = existing_records.get(anchor)
        owned_product: Product | None = None
        if record is not None and record.sku_id:
            owned_product = session.get(Product, record.sku_id)
        local_product = owned_product or products_by_sku.get(sku)
        issue = _record_level_issue(
            source=source,
            record=record,
            row=row,
            values=values,
            sku=sku,
            anchor=anchor,
            local_product=local_product,
            seen_skus=seen_skus,
            products_by_sku=products_by_sku,
            record_owner_by_sku_id=record_owner_by_sku_id,
        )
        local_fields = _local_fields(local_product, category_names) if local_product else None
        base_fields = _base_fields(record.last_success_snapshot_json) if record is not None else None
        plan.local_by_anchor[anchor] = local_product
        plan.external_by_anchor[anchor] = dict(values)
        plan.base_by_anchor[anchor] = base_fields
        if issue is not None:
            outcomes.append(
                RecordOutcome(
                    anchor=anchor,
                    sku_code=sku,
                    external=dict(values),
                    local=local_fields,
                    base=base_fields,
                    record_action=CONFLICT,
                    reason=issue["reason"],
                )
            )
            plan.record_conflicts.append(issue)
            continue
        outcome = compare_record(
            external=values,
            local=local_fields,
            base=base_fields,
            mappings=rules,
            authority=authority,
        )
        outcome.anchor = anchor
        outcome.sku_code = sku or outcome.sku_code
        _guard_sku_rename(outcome, local_fields)
        outcomes.append(outcome)
        if outcome.record_action in {INSERT, UPDATE, ERROR}:
            plan.batch_records.append(_batch_row(outcome, local_fields, row, index=len(plan.batch_records) + 1))
        if outcome.record_action in {INSERT, UPDATE, UNCHANGED, CONFLICT} and sku:
            seen_skus.setdefault(sku, anchor)
    plan.outcomes = outcomes
    plan.counts = {
        "fetched": len(rows),
        **count_record_actions(outcomes),
        "warnings": len(warnings),
        "record_conflicts": len(plan.record_conflicts),
    }
    report(percent=60, stage="planned", counts=plan.counts)
    return plan


def _normalize_row(row: ExternalRow, rules: Sequence[MappingRule], schema: SourceSchema) -> dict[str, str]:
    from backend.app.domain.imports.parser import header_key
    from backend.app.infra.wps.models import normalize_row

    values = normalize_row(row, rules)
    available = set()
    for source_field in schema.fields:
        available.add(source_field.ref)
        available.add(header_key(source_field.ref))
        if source_field.name:
            available.add(source_field.name)
            available.add(header_key(source_field.name))
    missing = [
        rule.external_field_ref
        for rule in rules
        if rule.external_field_ref not in available and header_key(rule.external_field_ref) not in available
    ]
    if missing:
        from backend.app.infra.wps.errors import WpsFieldStructureChanged

        raise WpsFieldStructureChanged(
            "本次读取的字段不包含映射字段：" + ", ".join(missing) + "；请重新发现字段并映射"
        )
    return values


def _load_source_records(session: Session, source_id: str, anchors: set[str]) -> dict[str, SourceRecord]:
    if not anchors:
        return {}
    rows = session.execute(
        select(SourceRecord).where(
            SourceRecord.source_id == source_id,
            SourceRecord.external_record_key.in_(anchors),
        )
    ).scalars().all()
    return {record.external_record_key: record for record in rows}


def _load_products(session: Session, skus: set[str]) -> tuple[dict[str, Product], dict[str, str]]:
    products = {
        product.sku_code: product
        for product in session.execute(select(Product).where(Product.sku_code.in_(skus))).scalars().all()
    } if skus else {}
    category_ids = {product.category_id for product in products.values()}
    category_names: dict[str, str] = {}
    if category_ids:
        from backend.app.db.models import Category

        for category in session.execute(select(Category).where(Category.id.in_(category_ids))).scalars().all():
            category_names[category.id] = category.name
    return products, category_names


def _record_level_issue(
    *,
    source: DataSource,
    record: SourceRecord | None,
    row: ExternalRow,
    values: dict[str, str],
    sku: str,
    anchor: str,
    local_product: Product | None,
    seen_skus: dict[str, str],
    products_by_sku: dict[str, Product],
    record_owner_by_sku_id: dict[str, str],
) -> dict[str, Any] | None:
    """记录级冲突：SKU 改号、多记录指向同一 SKU、重复外部 SKU。"""
    base_fields = _base_fields(record.last_success_snapshot_json) if record is not None else None
    if source.provider == PROVIDER_DBSHEET and record is not None and record.last_sku_code and sku:
        if str(record.last_sku_code) != sku:
            return {
                "anchor": anchor,
                "sku_code": sku,
                "sku_id": local_product.id if local_product else None,
                "reason": "SKU_CHANGED",
                "field_name": None,
                "base": {"sku_code": record.last_sku_code},
                "local": {"sku_code": local_product.sku_code if local_product else record.last_sku_code},
                "external": {"sku_code": sku},
            }
    if sku and sku in seen_skus and seen_skus[sku] != anchor:
        return {
            "anchor": anchor,
            "sku_code": sku,
            "sku_id": local_product.id if local_product else None,
            "reason": "DUPLICATE_EXTERNAL_SKU",
            "field_name": None,
            "base": base_fields,
            "local": {"sku_code": sku},
            "external": {"sku_code": sku},
        }
    if source.provider == PROVIDER_DBSHEET and record is None and local_product is not None:
        owner = record_owner_by_sku_id.get(local_product.id)
        # 同一来源其它 record 已拥有该 SKU：不得自动重绑，生成待确认冲突
        if owner is not None and owner != anchor:
            return {
                "anchor": anchor,
                "sku_code": sku,
                "sku_id": local_product.id,
                "reason": "DUPLICATE_SOURCE_RECORD",
                "field_name": None,
                "base": None,
                "local": {"sku_code": sku},
                "external": {"sku_code": sku},
            }
    return None


def _guard_sku_rename(outcome: RecordOutcome, local_fields: dict[str, Any] | None) -> None:
    """SKU 改号必须人工确认：任何 SKU 变化都降级为冲突，不自动重绑。"""
    if local_fields is None:
        return
    field = outcome.fields.get("sku_code")
    if field is not None and field.external != field.local and field.action != CONFLICT:
        outcome.fields["sku_code"] = FieldOutcome(
            target_field="sku_code",
            external=field.external,
            local=field.local,
            base=field.base,
            policy=field.policy,
            action=CONFLICT,
            reason="SKU_RENAMED_REQUIRES_CONFIRMATION",
        )
        outcome.record_action = CONFLICT
        outcome.reason = "SKU_RENAMED_REQUIRES_CONFIRMATION"


def _batch_row(
    outcome: RecordOutcome,
    local_fields: dict[str, Any] | None,
    row: ExternalRow,
    *,
    index: int,
) -> RawRecord:
    if outcome.record_action == INSERT:
        values = {
            target: str(outcome.external.get(target) or "")
            for target in ("category", "product_name", "sku_code", "spec", "note")
            if outcome.external.get(target)
        }
        target_sku_id = None
    else:
        values = {}
        for target in ("category", "product_name", "sku_code", "spec", "note"):
            field = outcome.fields.get(target)
            if field is None:
                continue
            if field.action == UPDATE and target != "sku_code":
                values[target] = field.external
            else:
                values[target] = field.local or str((local_fields or {}).get(target) or "")
        target_sku_id = (local_fields or {}).get("_product_id")
    return RawRecord(
        row_no=row.row_no or index,
        values=values,
        target_sku_id=str(target_sku_id) if target_sku_id else None,
        external_record_key=outcome.anchor,
        warnings=[],
    )


# ---------------------------------------------------------------------------
# 快照与冲突
# ---------------------------------------------------------------------------


def _persist_snapshots(session: Session, *, source: DataSource, plan: SyncPlan, run: SyncRun) -> int:
    now = utcnow()
    previous_seen = {
        record.external_record_key
        for record in session.execute(
            select(SourceRecord).where(
                SourceRecord.source_id == source.id, SourceRecord.visibility == "seen"
            )
        ).scalars().all()
    }
    for outcome in plan.outcomes:
        local_product = plan.local_by_anchor.get(outcome.anchor)
        sku_id = local_product.id if local_product else _product_id_by_sku(session, outcome.sku_code)
        base = dict(plan.base_by_anchor.get(outcome.anchor) or {})
        for target, field_outcome in outcome.fields.items():
            if field_outcome.action in {UPDATE, UNCHANGED}:
                if field_outcome.external.strip():
                    base[target] = field_outcome.external
            elif field_outcome.action == CONFLICT:
                if target not in base and field_outcome.base:
                    base[target] = field_outcome.base
        if outcome.record_action == INSERT:
            for rule_target in ("category", "product_name", "sku_code", "spec", "note"):
                value = str(outcome.external.get(rule_target) or "")
                if value.strip():
                    base[rule_target] = value
        payload = {
            "fields": base,
            "record_id": outcome.anchor if source.provider == PROVIDER_DBSHEET else None,
            "sku_code": (local_product.sku_code if local_product else outcome.sku_code),
        }
        snapshot_json = json_dumps(payload)
        record = session.get(SourceRecord, (source.id, outcome.anchor))
        if record is None:
            record = SourceRecord(
                source_id=source.id,
                external_record_key=outcome.anchor,
                sku_id=sku_id,
                last_sku_code=payload["sku_code"],
                last_success_snapshot_json=snapshot_json,
                content_hash=_content_hash(payload),
                last_seen_at=now,
                visibility="seen",
            )
            session.add(record)
        else:
            record.sku_id = sku_id or record.sku_id
            record.last_sku_code = payload["sku_code"]
            record.last_success_snapshot_json = snapshot_json
            record.content_hash = _content_hash(payload)
            record.last_seen_at = now
            record.visibility = "seen"
    for record in session.execute(
        select(SourceRecord).where(
            SourceRecord.source_id == source.id,
            SourceRecord.external_record_key.not_in(plan.anchors) if plan.anchors else SourceRecord.source_id == source.id,
        )
    ).scalars().all():
        record.visibility = "not_seen"
    session.flush()
    not_seen = previous_seen - plan.anchors
    return len(not_seen)


def _product_id_by_sku(session: Session, sku: str) -> str | None:
    if not sku:
        return None
    product = session.execute(select(Product).where(Product.sku_code == sku)).scalar_one_or_none()
    return product.id if product else None


def _content_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json_dumps(payload["fields"]).encode("utf-8")).hexdigest()


def _upsert_record_level_conflict(session: Session, *, run: SyncRun, entry: dict[str, Any]) -> SyncConflict:
    existing = session.execute(
        select(SyncConflict)
        .join(SyncRun, SyncConflict.sync_job_id == SyncRun.job_id)
        .where(
            SyncRun.source_id == run.source_id,
            SyncConflict.external_record_key == entry["anchor"],
            SyncConflict.field_name.is_(None),
            SyncConflict.status == "open",
        )
        .order_by(SyncConflict.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    base_json = json_dumps(entry.get("base")) if entry.get("base") is not None else None
    local_json = json_dumps(entry.get("local")) if entry.get("local") is not None else None
    external_json = json_dumps(entry.get("external")) if entry.get("external") is not None else None
    if existing is not None:
        existing.sync_job_id = run.job_id
        existing.sku_id = entry.get("sku_id") or existing.sku_id
        existing.base_json = base_json
        existing.local_json = local_json
        existing.external_json = external_json
        existing.reason = str(entry["reason"])
        return existing
    conflict = SyncConflict(
        id=_new_id(),
        sync_job_id=run.job_id,
        external_record_key=entry["anchor"],
        sku_id=entry.get("sku_id"),
        field_name=None,
        base_json=base_json,
        local_json=local_json,
        external_json=external_json,
        reason=str(entry["reason"]),
        status="open",
        resolution_json=None,
        created_at=utcnow(),
        resolved_at=None,
    )
    session.add(conflict)
    session.flush()
    return conflict


def _new_id() -> str:
    from backend.app.domain.common import new_id

    return new_id()


# ---------------------------------------------------------------------------
# 完成 / 失败
# ---------------------------------------------------------------------------


def _final_counts(
    plan: SyncPlan, batch: ImportBatch | None, commit_result: dict[str, Any] | None
) -> dict[str, Any]:
    counts = dict(plan.counts)
    counts["batch_id"] = batch.id if batch is not None else None
    if batch is not None:
        batch_counts = json_loads(batch.counts_json, {}) or {}
        if isinstance(batch_counts, dict):
            counts["batch"] = batch_counts
    if commit_result is not None:
        counts["committed_created"] = commit_result.get("created", 0)
        counts["committed_updated"] = commit_result.get("updated", 0)
        counts["committed_skipped"] = commit_result.get("skipped", 0)
    return counts


def _finish_success(
    session: Session,
    *,
    run: SyncRun,
    source: DataSource,
    mode: str,
    trigger_kind: str,
    batch: ImportBatch | None,
    counts: dict[str, Any],
    conflicts: Sequence[SyncConflict],
    actor: str,
    channel: str,
) -> None:
    now = utcnow()
    run.mode = mode
    run.trigger_kind = trigger_kind
    run.import_batch_id = batch.id if batch is not None else None
    run.snapshot_complete = 1
    run.counts_json = json_dumps(counts)
    run.error_summary = None
    run.updated_at = now
    source.last_success_at = now
    source.last_attempt_at = now
    if bool(source.enabled):
        source.connection_status = "ready"
    source.updated_at = now
    session.flush()
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="source.sync.run",
        target={"source_id": source.id, "job_id": run.job_id, "mode": mode},
        change={
            "counts": counts,
            "conflicts": len(conflicts),
            "trigger_kind": trigger_kind,
            "batch_id": batch.id if batch is not None else None,
        },
    )
    session.flush()


def record_sync_failure(
    session: Session,
    *,
    job_id: str,
    error: Exception,
) -> None:
    """在独立事务中记录失败：不提交快照、保留上次成功数据与连接状态原因。"""
    run = session.get(SyncRun, job_id)
    if run is None:
        return
    source = session.get(DataSource, run.source_id)
    code = getattr(error, "code", None) or type(error).__name__
    message = str(getattr(error, "message", None) or str(error) or "")[:500]
    now = utcnow()
    counts = json_loads(run.counts_json, {}) or {}
    if not isinstance(counts, dict):
        counts = {}
    counts["failed"] = int(counts.get("failed", 0)) + 1
    counts["error_code"] = code
    run.counts_json = json_dumps(counts)
    run.snapshot_complete = 0
    run.error_summary = f"{code}: {message}"[:500]
    run.updated_at = now
    if source is not None:
        source.last_attempt_at = now
        if bool(source.enabled):
            if code in AUTH_FAILURE_CODES:
                source.connection_status = "reauth_required"
            else:
                source.connection_status = "error"
        source.updated_at = now
    session.flush()
    audit(
        session,
        actor="scheduler",
        channel="scheduler",
        operation="source.sync.run",
        target={"source_id": run.source_id, "job_id": run.job_id, "mode": run.mode},
        change={"outcome": "failed", "error_code": code},
        outcome="failure",
    )
    session.flush()


__all__ = ["SyncPlan", "record_sync_failure", "run_sync_job"]

"""统一导入引擎：文件 / 剪贴板 / 表格编辑 / WPS 共用预览与提交。

规则（PRD V1.5 §3.4 + 实施方案 §5.2）：
- 预览不改主表；持久化预览批次与逐行 before/after/expected_revision。
- 默认 insert_only；显式 upsert 才更新已存在 SKU；空白值不覆盖已有字段。
- 同一批次重复行去重并报告；同 SKU 不同内容冲突阻塞。
- 提交复核批次模式、过期、revision 与唯一键，事务内写入，重复提交幂等。
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.envelope import json_dumps, json_loads
from backend.app.db.models import Category, ImportBatch, ImportBatchRow, Product
from backend.app.db.session import parse_utc, utcnow
from backend.app.domain.common import (
    audit,
    bump_revision,
    check_revision,
    commit_now,
    display_name,
    find_or_create_category,
    new_id,
    normalize_key,
    normalize_sku,
)
from backend.app.domain.imports.parser import ParsedTable, ParseError, RawRecord
from backend.app.errors import AppError, BadRequest, Conflict, NotFound

MAX_MODE = {"insert_only", "upsert"}
BATCH_TTL_SECONDS = 900
MAX_FIELD_LEN = {"sku_code": 128, "product_name": 512, "category": 256, "spec": 256, "note": 1000}
ERROR_SEVERITY = "error"


@dataclass
class RowPlan:
    row_no: int
    raw: dict[str, str]
    sku_code: str | None = None
    target_sku_id: str | None = None
    matched_sku_id: str | None = None
    expected_revision: int | None = None
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    action: str = "error"
    issues: list[dict[str, str]] = field(default_factory=list)

    @property
    def errors(self) -> list[dict[str, str]]:
        return [i for i in self.issues if i.get("severity") == ERROR_SEVERITY]

    @property
    def warnings(self) -> list[dict[str, str]]:
        return [i for i in self.issues if i.get("severity") != ERROR_SEVERITY]


def _issue(code: str, message: str, severity: str = ERROR_SEVERITY) -> dict[str, str]:
    return {"code": code, "message": message, "severity": severity}


def _validate_record(record: RawRecord) -> RowPlan:
    plan = RowPlan(row_no=record.row_no, raw=dict(record.values), target_sku_id=record.target_sku_id)
    for warning in record.warnings:
        plan.issues.append(_issue(warning["code"], warning["message"], severity="warning"))
    sku_raw = record.values.get("sku_code", "")
    try:
        plan.sku_code = normalize_sku(sku_raw)
    except AppError:
        plan.sku_code = None
        plan.issues.append(_issue("EMPTY_SKU", "SKU 不能为空"))
    category = record.values.get("category", "")
    product_name = record.values.get("product_name", "")
    if record.target_sku_id is None:
        if not category.strip():
            plan.issues.append(_issue("EMPTY_CATEGORY", "品类不能为空"))
        if not product_name.strip():
            plan.issues.append(_issue("EMPTY_PRODUCT_NAME", "产品名称不能为空"))
    elif not category.strip() and not product_name.strip() and not (record.values.get("spec") or "").strip() and not (
        record.values.get("note") or ""
    ).strip() and not (record.values.get("sku_code") or "").strip():
        plan.issues.append(_issue("EMPTY_ROW", "没有可更新的字段"))
    for field_name, max_len in MAX_FIELD_LEN.items():
        value = record.values.get(field_name) or ""
        if len(value) > max_len:
            plan.issues.append(_issue("FIELD_TOO_LONG", f"{field_name} 超过 {max_len} 字符"))
    return plan


def _product_fields(product: Product, category_name: str) -> dict[str, Any]:
    return {
        "category": category_name,
        "product_name": product.product_name,
        "sku_code": product.sku_code,
        "spec": product.spec or "",
        "note": product.note or "",
        "category_id": product.category_id,
        "revision": product.revision,
    }


def _desired_after(
    mode: str,
    values: dict[str, str],
    existing: dict[str, Any] | None,
) -> dict[str, Any]:
    """计算目标字段（空白不覆盖已有值）。"""
    after = dict(existing or {})
    incoming = {
        "category": values.get("category", "").strip(),
        "product_name": values.get("product_name", "").strip(),
        "sku_code": (values.get("sku_code") or "").strip(),
        "spec": values.get("spec", "").strip(),
        "note": values.get("note", "").strip(),
    }
    for key, value in incoming.items():
        if key in {"category", "product_name", "sku_code"}:
            if value:
                after[key] = value
        elif value:
            after[key] = value
    if existing is None:
        for key in ("spec", "note"):
            after.setdefault(key, "")
    return after


def _changed_fields(before: dict[str, Any] | None, after: dict[str, Any] | None) -> list[str]:
    if before is None or after is None:
        return []
    keys = ("category", "product_name", "sku_code", "spec", "note")
    return [key for key in keys if (before.get(key) or "") != (after.get(key) or "")]


def build_batch(
    session: Session,
    *,
    parsed: ParsedTable,
    mode: str,
    source_kind: str,
    source_name: str,
    actor: str,
    channel: str,
) -> ImportBatch:
    if mode not in MAX_MODE:
        raise BadRequest("INVALID_MODE", "mode 只能是 insert_only 或 upsert")
    if source_kind not in {"file", "clipboard", "table_edit", "wps"}:
        raise BadRequest("INVALID_SOURCE_KIND", "不支持的来源类型")

    plans = [_validate_record(record) for record in parsed.records]
    target_ids = {p.target_sku_id for p in plans if p.target_sku_id}
    target_map: dict[str, Product] = {}
    if target_ids:
        for product in session.execute(select(Product).where(Product.id.in_(target_ids))).scalars():
            target_map[product.id] = product

    skus = {p.sku_code for p in plans if p.sku_code}
    existing_by_sku: dict[str, Product] = {}
    if skus:
        for product in session.execute(select(Product).where(Product.sku_code.in_(skus))).scalars():
            existing_by_sku[product.sku_code] = product

    category_names = {(p.raw.get("category") or "").strip() for p in plans if not p.errors}
    category_key_by_name = {name: normalize_key(name) for name in category_names if name}
    existing_categories: dict[str, Category] = {}
    if category_key_by_name:
        for category in session.execute(
            select(Category).where(Category.name_key.in_(set(category_key_by_name.values())))
        ).scalars():
            existing_categories[category.name_key] = category

    seen: dict[str, RowPlan] = {}
    for plan in plans:
        existing: Product | None = None
        if plan.target_sku_id:
            existing = target_map.get(plan.target_sku_id)
            if existing is None:
                plan.issues.append(_issue("TARGET_NOT_FOUND", "目标 SKU 记录不存在"))
        elif plan.sku_code:
            existing = existing_by_sku.get(plan.sku_code)

        if existing is not None and plan.sku_code and existing.sku_code != plan.sku_code:
            plan.issues.append(
                _issue(
                    "SKU_MISMATCH",
                    f"目标 SKU 为 {existing.sku_code}，与粘贴内容 {plan.sku_code} 不一致；改号需单独确认",
                )
            )

        if plan.errors:
            plan.action = "error"
            plan.matched_sku_id = existing.id if existing else None
            plan.expected_revision = existing.revision if existing else None
            plan.before = _existing_before(session, existing) if existing else None
            continue

        before = _existing_before(session, existing) if existing else None
        raw_category = plan.raw.get("category") or (before or {}).get("category") or ""
        category_name = display_name(raw_category) if raw_category else ""
        if not category_name:
            plan.issues.append(_issue("EMPTY_CATEGORY", "品类不能为空"))
            plan.action = "error"
            plan.before = before
            continue
        if plan.raw.get("category"):
            plan.raw["category"] = category_name
        if existing is not None and not plan.raw.get("category"):
            plan.raw["category"] = category_name
        if existing is None:
            after = _desired_after(mode, plan.raw, None)
            plan.after = after
            plan.action = "insert"
            plan.expected_revision = None
        else:
            after = _desired_after(mode, plan.raw, before)
            plan.matched_sku_id = existing.id
            plan.before = before
            plan.expected_revision = existing.revision
            changed = _changed_fields(before, after)
            if not changed:
                plan.action = "unchanged"
                plan.after = after
            elif mode == "insert_only":
                plan.action = "skip"
                plan.after = after
                plan.issues.append(
                    _issue(
                        "EXISTING_INSERT_ONLY",
                        "SKU 已存在，insert_only 模式不更新已有记录",
                        severity="warning",
                    )
                )
            else:
                plan.action = "update"
                plan.after = after
                plan.issues.append(
                    _issue("UPDATE_FIELDS", "将更新字段：" + ", ".join(changed), severity="warning")
                )

        # 批内重复
        if plan.action in {"insert", "update", "unchanged", "skip"} and plan.sku_code:
            first = seen.get(plan.sku_code)
            if first is not None:
                if first.after == plan.after and first.action == plan.action:
                    plan.action = "skip"
                    plan.issues.append(
                        _issue(
                            "DUPLICATE_ROW",
                            f"与第 {first.row_no} 行内容相同，已去重",
                            severity="warning",
                        )
                    )
                else:
                    plan.action = "conflict"
                    plan.issues.append(
                        _issue(
                            "DUPLICATE_SKU_CONFLICT",
                            f"同一批次内 SKU 出现不同内容（第 {first.row_no} 行与此行）",
                        )
                    )
            else:
                seen[plan.sku_code] = plan

    counts = {
        "insert": 0,
        "update": 0,
        "unchanged": 0,
        "skip": 0,
        "conflict": 0,
        "error": 0,
        "total": len(plans),
        "warnings": sum(1 for p in plans if p.warnings),
    }
    for plan in plans:
        counts[plan.action] = counts.get(plan.action, 0) + 1

    now = utcnow()
    from datetime import timedelta

    expires = (parse_utc(now) + timedelta(seconds=BATCH_TTL_SECONDS)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    batch = ImportBatch(
        id=new_id(),
        source_kind=source_kind,
        source_name=source_name[:255],
        mode=mode,
        status="ready",
        mapping_json=json_dumps(parsed.mapping),
        counts_json=json_dumps(counts),
        created_at=now,
        updated_at=now,
        expires_at=expires,
    )
    session.add(batch)
    session.flush()
    for plan in plans:
        session.add(
            ImportBatchRow(
                id=new_id(),
                batch_id=batch.id,
                row_no=plan.row_no,
                external_record_key=plan.target_sku_id,
                sku_code=plan.sku_code,
                matched_sku_id=plan.matched_sku_id,
                expected_revision=plan.expected_revision,
                raw_json=json_dumps(plan.raw),
                before_json=json_dumps(plan.before) if plan.before else None,
                after_json=json_dumps(plan.after) if plan.after else None,
                action=plan.action,
                errors_json=json_dumps(plan.issues),
            )
        )
    session.flush()
    audit(
        session,
        actor=actor,
        channel=channel,
        operation=f"product_import.preview:{source_kind}",
        target={"batch_id": batch.id, "source": source_name[:255]},
        change=counts,
    )
    commit_now(session)
    return batch


def _existing_before(session: Session, product: Product | None) -> dict[str, Any] | None:
    if product is None:
        return None
    category = session.get(Category, product.category_id)
    return _product_fields(product, category.name if category else "")


def batch_to_dict(session: Session, batch: ImportBatch, *, include_rows: bool = False, offset: int = 0,
                  limit: int = 100) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": batch.id,
        "source_kind": batch.source_kind,
        "source_name": batch.source_name,
        "mode": batch.mode,
        "status": batch.status,
        "counts": json_loads(batch.counts_json, {}),
        "mapping": json_loads(batch.mapping_json, {}),
        "created_at": batch.created_at,
        "expires_at": batch.expires_at,
        "committed_at": batch.committed_at,
    }
    if include_rows:
        total = session.execute(
            select(func.count()).select_from(ImportBatchRow).where(ImportBatchRow.batch_id == batch.id)
        ).scalar_one()
        rows = session.execute(
            select(ImportBatchRow)
            .where(ImportBatchRow.batch_id == batch.id)
            .order_by(ImportBatchRow.row_no)
            .offset(offset)
            .limit(limit)
        ).scalars().all()
        data["rows"] = [row_to_dict(row) for row in rows]
        data["rows_total"] = int(total)
    return data


def row_to_dict(row: ImportBatchRow) -> dict[str, Any]:
    return {
        "row_no": row.row_no,
        "sku_code": row.sku_code,
        "matched_sku_id": row.matched_sku_id,
        "expected_revision": row.expected_revision,
        "action": row.action,
        "raw": json_loads(row.raw_json, {}),
        "before": json_loads(row.before_json, None),
        "after": json_loads(row.after_json, None),
        "issues": json_loads(row.errors_json, []),
        "errors": [i for i in json_loads(row.errors_json, []) if i.get("severity") == ERROR_SEVERITY],
        "warnings": [i for i in json_loads(row.errors_json, []) if i.get("severity") != ERROR_SEVERITY],
    }


def get_batch_or_404(session: Session, batch_id: str) -> ImportBatch:
    batch = session.get(ImportBatch, batch_id)
    if batch is None:
        raise NotFound("BATCH_NOT_FOUND", "导入批次不存在", batch_id=batch_id)
    return batch


def commit_batch(
    session: Session,
    *,
    batch_id: str,
    mode: str,
    allow_valid_only: bool,
    confirm: bool,
    actor: str,
    channel: str,
) -> dict[str, Any]:
    batch = get_batch_or_404(session, batch_id)
    if batch.status == "committed":
        return {
            "batch_id": batch.id,
            "already_committed": True,
            "counts": json_loads(batch.counts_json, {}),
            "committed_at": batch.committed_at,
            "created": 0,
            "updated": 0,
        }
    if batch.status != "ready":
        raise Conflict("BATCH_NOT_READY", f"批次状态为 {batch.status}，不能提交")
    if not confirm:
        raise Conflict("CONFIRM_REQUIRED", "提交需要 confirm=true")
    if mode != batch.mode:
        raise Conflict("MODE_MISMATCH", "提交模式必须与预览模式一致，变更需重新预览", preview_mode=batch.mode)
    expires = parse_utc(batch.expires_at)
    if expires is not None:
        from datetime import UTC, datetime

        if expires < datetime.now(UTC):
            batch.status = "expired"
            batch.updated_at = utcnow()
            session.flush()
            raise Conflict("BATCH_EXPIRED", "预览已过期，请重新预览")

    rows = session.execute(
        select(ImportBatchRow).where(ImportBatchRow.batch_id == batch.id).order_by(ImportBatchRow.row_no)
    ).scalars().all()
    blocking = [row for row in rows if row.action in {"error", "conflict"}]
    if blocking and not allow_valid_only:
        raise Conflict(
            "IMPORT_HAS_ERRORS",
            "批次包含错误或冲突行，需修正后重试或选择仅导入有效行",
            blocked_rows=len(blocking),
            row_numbers=[row.row_no for row in blocking][:50],
        )

    created = 0
    updated = 0
    skipped = 0
    errors: list[dict[str, Any]] = []
    now = utcnow()
    for row in rows:
        if row.action in {"unchanged", "skip"}:
            skipped += 1
            continue
        if row.action in {"error", "conflict"}:
            errors.append({"row_no": row.row_no, "code": "ROW_NOT_IMPORTED"})
            continue
        after = json_loads(row.after_json, {}) or {}
        category_name = (after.get("category") or "").strip()
        product_name = (after.get("product_name") or "").strip()
        if not category_name or not product_name:
            errors.append({"row_no": row.row_no, "code": "EMPTY_REQUIRED_FIELD"})
            continue
        category = find_or_create_category(session, category_name)
        if row.action == "insert":
            if row.sku_code is None:
                errors.append({"row_no": row.row_no, "code": "EMPTY_SKU"})
                continue
            duplicated = session.execute(
                select(Product).where(Product.sku_code == row.sku_code)
            ).scalar_one_or_none()
            if duplicated is not None:
                raise Conflict(
                    "IMPORT_STALE",
                    "预览后 SKU 已被其他操作创建，请重新预览",
                    row_no=row.row_no,
                    sku_code=row.sku_code,
                )
            product = Product(
                id=new_id(),
                category_id=category.id,
                sku_code=row.sku_code,
                product_name=product_name,
                spec=(after.get("spec") or "").strip(),
                note=(after.get("note") or "").strip(),
                revision=1,
                created_at=now,
                updated_at=now,
            )
            session.add(product)
            session.flush()
            created += 1
        elif row.action == "update":
            product = session.get(Product, row.matched_sku_id) if row.matched_sku_id else None
            if product is None:
                raise Conflict("IMPORT_STALE", "目标 SKU 记录已不存在，请重新预览", row_no=row.row_no)
            check_revision(product, row.expected_revision, what="产品资料")
            product.category_id = category.id
            product.product_name = product_name
            product.spec = (after.get("spec") or "").strip()
            product.note = (after.get("note") or "").strip()
            bump_revision(product)
            row.matched_sku_id = product.id
            updated += 1
        else:  # pragma: no cover - 防御
            errors.append({"row_no": row.row_no, "code": "UNKNOWN_ACTION"})

    result = {
        "batch_id": batch.id,
        "already_committed": False,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
        "counts": {**json_loads(batch.counts_json, {}), "committed_created": created, "committed_updated": updated},
        "committed_at": now,
    }
    batch.status = "committed"
    batch.committed_at = now
    batch.updated_at = now
    batch.counts_json = json_dumps(result["counts"])
    session.flush()
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="product_import.commit",
        target={"batch_id": batch.id, "source_kind": batch.source_kind},
        change={"created": created, "updated": updated, "skipped": skipped, "errors": len(errors)},
    )
    commit_now(session)
    return result


def errors_csv(rows: list[ImportBatchRow]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["row_no", "sku_code", "action", "issue_code", "issue_message", "category", "product_name"])
    for row in rows:
        raw = json_loads(row.raw_json, {})
        issues = json_loads(row.errors_json, [])
        relevant = [i for i in issues if i.get("severity") == ERROR_SEVERITY] or issues
        for issue in relevant or [{"code": "", "message": ""}]:
            writer.writerow(
                [
                    row.row_no,
                    _csv_safe(row.sku_code or ""),
                    row.action,
                    issue.get("code", ""),
                    issue.get("message", ""),
                    _csv_safe(raw.get("category", "")),
                    _csv_safe(raw.get("product_name", "")),
                ]
            )
    return buffer.getvalue()


def _csv_safe(value: str) -> str:
    text = str(value)
    if text[:1] in {"=", "+", "-", "@"}:
        return "'" + text
    return text


def parse_table_from_rows(rows: list[Any], *, has_header: bool | None, mapping: dict[str, Any] | None):
    from backend.app.domain.imports.parser import records_from_dicts, records_from_grid

    if not rows:
        raise ParseError("EMPTY_SOURCE", "没有可导入的数据行")
    if isinstance(rows[0], dict):
        return records_from_dicts(rows)
    return records_from_grid(rows, has_header=has_header, mapping=mapping)

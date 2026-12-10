"""三方差异（E 外部 / L 本地 / B 上次接受基准）与字段权威规则。

规则来源：实施方案 §9.4、PRD §6.4。纯函数，不写 DB，便于单测覆盖冲突矩阵。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from backend.app.infra.wps.models import TARGET_FIELDS, MappingRule

UPDATE = "update"
KEEP_LOCAL = "keep_local"
UNCHANGED = "unchanged"
CONFLICT = "conflict"

INSERT = "insert"
ERROR = "error"

REASON_NO_BASELINE = "NO_BASELINE"
REASON_BOTH_CHANGED = "BOTH_CHANGED"
REASON_LOCAL_EDITED = "LOCAL_EDITED"
REASON_EXTERNAL_CHANGED = "EXTERNAL_CHANGED"
REASON_EMPTY_IGNORED = "EMPTY_IGNORED"
REASON_LOCAL_ONLY = "LOCAL_ONLY"
REASON_INSERT_ONLY = "INSERT_ONLY"
REASON_PRIORITY_EXTERNAL = "PRIORITY_EXTERNAL"
REASON_PRIORITY_LOCAL = "PRIORITY_LOCAL"
REASON_AUTHORITY_EXTERNAL = "AUTHORITY_EXTERNAL"
REASON_MISSING_REQUIRED = "MISSING_REQUIRED"
REASON_DUPLICATE_EXTERNAL_SKU = "DUPLICATE_EXTERNAL_SKU"
REASON_SKU_CHANGED = "SKU_CHANGED"
REASON_DUPLICATE_SOURCE_RECORD = "DUPLICATE_SOURCE_RECORD"


@dataclass(frozen=True)
class FieldOutcome:
    target_field: str
    external: str
    local: str
    base: str | None
    policy: str
    action: str
    reason: str

    @property
    def is_conflict(self) -> bool:
        return self.action == CONFLICT

    @property
    def is_update(self) -> bool:
        return self.action == UPDATE


@dataclass
class RecordOutcome:
    anchor: str
    sku_code: str
    external: dict[str, str]
    local: dict[str, Any] | None
    base: dict[str, str] | None
    fields: dict[str, FieldOutcome] = field(default_factory=dict)
    record_action: str = UNCHANGED
    reason: str | None = None

    @property
    def conflicts(self) -> list[FieldOutcome]:
        return [outcome for outcome in self.fields.values() if outcome.is_conflict]

    @property
    def updates(self) -> list[FieldOutcome]:
        return [outcome for outcome in self.fields.values() if outcome.is_update]

    @property
    def kept(self) -> list[FieldOutcome]:
        return [outcome for outcome in self.fields.values() if outcome.action == KEEP_LOCAL]


def compare_field(
    *,
    target_field: str,
    external: str,
    local: str,
    base: str | None,
    policy: str,
    allow_empty: bool,
    authority: str,
) -> FieldOutcome:
    external_text = str(external or "").strip()
    local_text = str(local or "")

    def outcome(action: str, reason: str) -> FieldOutcome:
        return FieldOutcome(
            target_field=target_field,
            external=external_text,
            local=local_text,
            base=base,
            policy=policy,
            action=action,
            reason=reason,
        )

    if policy == "local_only":
        return outcome(KEEP_LOCAL, REASON_LOCAL_ONLY)
    if not external_text and not allow_empty:
        # 空值默认不覆盖本地已有值（也不清空基准）
        return outcome(KEEP_LOCAL, REASON_EMPTY_IGNORED)
    if external_text == local_text:
        return outcome(UNCHANGED, REASON_EXTERNAL_CHANGED if False else "EQUAL")
    if policy == "insert_only":
        return outcome(KEEP_LOCAL, REASON_INSERT_ONLY)
    if base is None:
        if authority == "external":
            return outcome(UPDATE, REASON_AUTHORITY_EXTERNAL)
        if authority == "local":
            return outcome(KEEP_LOCAL, REASON_PRIORITY_LOCAL)
        return outcome(CONFLICT, REASON_NO_BASELINE)
    base_text = str(base or "")
    if local_text == base_text:
        return outcome(UPDATE, REASON_EXTERNAL_CHANGED)
    if external_text == base_text:
        return outcome(KEEP_LOCAL, REASON_LOCAL_EDITED)
    if authority == "external":
        return outcome(UPDATE, REASON_PRIORITY_EXTERNAL)
    if authority == "local":
        return outcome(KEEP_LOCAL, REASON_PRIORITY_LOCAL)
    return outcome(CONFLICT, REASON_BOTH_CHANGED)


def compare_record(
    *,
    external: dict[str, str],
    local: dict[str, Any] | None,
    base: dict[str, str] | None,
    mappings: Sequence[MappingRule],
    authority: dict[str, str] | None = None,
) -> RecordOutcome:
    authority_map = authority or {}
    sku_code = str(
        external.get("sku_code") or (local or {}).get("sku_code") or ""
    ).strip()
    anchor = str((local or {}).get("_anchor") or sku_code)
    outcome = RecordOutcome(
        anchor=anchor,
        sku_code=sku_code,
        external=dict(external),
        local=dict(local) if local is not None else None,
        base=dict(base) if base is not None else None,
    )
    if local is None:
        missing = [
            name
            for name in ("sku_code", "product_name", "category")
            if not str(external.get(name) or "").strip()
        ]
        for mapping in mappings:
            target = mapping.target_field
            if target not in TARGET_FIELDS:
                continue
            value = str(external.get(target) or "")
            if target in missing:
                action = KEEP_LOCAL
            elif value:
                action = UPDATE
            else:
                action = KEEP_LOCAL
            outcome.fields[target] = FieldOutcome(
                target_field=target,
                external=value,
                local="",
                base=None,
                policy=mapping.update_policy,
                action=action,
                reason=REASON_MISSING_REQUIRED if target in missing else "INSERT",
            )
        if missing:
            outcome.record_action = ERROR
            outcome.reason = REASON_MISSING_REQUIRED
        else:
            outcome.record_action = INSERT
        return outcome

    for mapping in mappings:
        if mapping.target_field not in TARGET_FIELDS:
            continue
        target = mapping.target_field
        if target not in external and target not in local:
            continue
        outcome.fields[target] = compare_field(
            target_field=target,
            external=str(external.get(target) or ""),
            local=str(local.get(target) or ""),
            base=(base or {}).get(target),
            policy=mapping.update_policy,
            allow_empty=bool(mapping.allow_empty),
            authority=authority_map.get(target, "none"),
        )
    if outcome.conflicts:
        outcome.record_action = CONFLICT
        outcome.reason = outcome.conflicts[0].reason
    elif outcome.updates:
        outcome.record_action = UPDATE
    else:
        outcome.record_action = UNCHANGED
    return outcome


def count_record_actions(outcomes: Sequence[RecordOutcome]) -> dict[str, int]:
    counts = {
        "insert": 0,
        "update": 0,
        "unchanged": 0,
        "conflict": 0,
        "error": 0,
    }
    for outcome in outcomes:
        counts[outcome.record_action] = counts.get(outcome.record_action, 0) + 1
    counts["conflict_fields"] = sum(len(outcome.conflicts) for outcome in outcomes)
    counts["update_fields"] = sum(len(outcome.updates) for outcome in outcomes)
    return counts


__all__ = [
    "CONFLICT",
    "ERROR",
    "INSERT",
    "KEEP_LOCAL",
    "UNCHANGED",
    "UPDATE",
    "FieldOutcome",
    "RecordOutcome",
    "compare_field",
    "compare_record",
    "count_record_actions",
]

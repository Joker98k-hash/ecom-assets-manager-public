"""WPS 来源适配器 DTO 与 Protocol（配置、连接结果、字段、分页行）。

适配器只负责“读取官方数据并给出统一结构”，不写业务表。差异、映射、调度、
告警由 ``backend.app.domain.sources`` 处理；任何凭证都不会出现在这些 DTO 中。
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from backend.app.api.envelope import json_loads
from backend.app.domain.imports.parser import header_key, normalize_text

PROVIDER_SHEET = "wps_sheet"
PROVIDER_DBSHEET = "wps_dbsheet"
PROVIDER_AIRSHEET = "wps_airsheet"
PROVIDERS = (PROVIDER_SHEET, PROVIDER_DBSHEET, PROVIDER_AIRSHEET)

TARGET_FIELDS = ("category", "product_name", "sku_code", "spec", "note")
UPDATE_POLICIES = ("insert_only", "sync", "local_only")


@dataclass(frozen=True)
class MappingRule:
    """一条字段映射：外部列/字段 ref → 标准产品字段。"""

    external_field_ref: str
    target_field: str
    update_policy: str = "sync"
    priority: int = 0
    allow_empty: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "external_field_ref": self.external_field_ref,
            "target_field": self.target_field,
            "update_policy": self.update_policy,
            "priority": self.priority,
            "allow_empty": self.allow_empty,
        }


@dataclass(frozen=True)
class SourceConfig:
    """从 DataSource 行解析出的只读配置（不含任何令牌）。"""

    provider: str
    file_ref: str
    sheet_ref: str
    view_ref: str | None = None
    credential_ref: str | None = None
    config: dict[str, Any] = field(default_factory=dict)
    mappings: tuple[MappingRule, ...] = ()

    @classmethod
    def from_source(cls, source: Any) -> SourceConfig:
        raw_config = getattr(source, "config_json", None)
        config = json_loads(raw_config, {}) if isinstance(raw_config, str) else (raw_config or {})
        if not isinstance(config, dict):
            config = {}
        return cls(
            provider=str(getattr(source, "provider", "") or ""),
            file_ref=str(getattr(source, "file_ref", "") or ""),
            sheet_ref=str(getattr(source, "sheet_ref", "") or ""),
            view_ref=(str(source.view_ref) if getattr(source, "view_ref", None) else None),
            credential_ref=(str(source.credential_ref) if getattr(source, "credential_ref", None) else None),
            config=dict(config),
        )

    def with_mappings(self, mappings: Sequence[MappingRule] | None) -> SourceConfig:
        from dataclasses import replace

        return replace(self, mappings=tuple(mappings or ()))

    def int_value(self, key: str, default: int, *, minimum: int = 0, maximum: int = 1_000_000) -> int:
        raw = self.config.get(key, default)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = default
        return max(minimum, min(maximum, value))

    def bool_value(self, key: str, default: bool = False) -> bool:
        raw = self.config.get(key, default)
        if isinstance(raw, str):
            return raw.strip().lower() in {"1", "true", "yes", "on"}
        return bool(raw)


@dataclass(frozen=True)
class SourceField:
    """外部字段/列：ref 是稳定引用，sheet 用表头文本，dbsheet 用字段 ID。"""

    ref: str
    name: str
    type: str = "text"
    index: int = -1
    required: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "name": self.name,
            "type": self.type,
            "index": self.index,
            "required": self.required,
        }


@dataclass
class SourceSchema:
    provider: str
    fields: list[SourceField] = field(default_factory=list)
    sheet_name: str | None = None
    sheet_id: str | None = None
    views: list[dict[str, Any]] = field(default_factory=list)
    row_count: int | None = None
    warnings: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "fields": [f.to_dict() for f in self.fields],
            "sheet_name": self.sheet_name,
            "sheet_id": self.sheet_id,
            "views": list(self.views),
            "row_count": self.row_count,
            "warnings": list(self.warnings),
        }


@dataclass
class ConnectionResult:
    ok: bool
    provider: str
    message: str
    schema: SourceSchema | None = None
    sample_rows: int = 0
    warnings: list[dict[str, Any]] = field(default_factory=list)
    connection_status: str = "ready"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "provider": self.provider,
            "message": self.message,
            "connection_status": self.connection_status,
            "schema": self.schema.to_dict() if self.schema else None,
            "sample_rows": self.sample_rows,
            "warnings": list(self.warnings),
        }


@dataclass
class ExternalRow:
    """来源中的一行/一条记录；anchor 为稳定外部标识（dbsheet record ID）。"""

    values: dict[str, str]
    anchor: str | None = None
    row_no: int | None = None


@dataclass
class SourcePage:
    rows: list[ExternalRow] = field(default_factory=list)
    cursor: str | None = None
    warnings: list[dict[str, Any]] = field(default_factory=list)


@runtime_checkable
class SourceAdapter(Protocol):
    provider: str
    is_mock: bool

    def test_connection(self) -> ConnectionResult: ...

    def discover_schema(self) -> SourceSchema: ...

    def read_pages(self) -> Iterator[SourcePage]: ...

    def normalize(self, row: ExternalRow, mappings: Sequence[MappingRule]) -> dict[str, str]: ...


# ---------------------------------------------------------------------------
# 响应与单元格解析（官方响应结构：{"code":0,"msg":"success","data":{...}}）
# ---------------------------------------------------------------------------


def api_data(payload: Any) -> dict[str, Any]:
    from backend.app.infra.wps.errors import WpsInvalidResponse

    if not isinstance(payload, dict):
        raise WpsInvalidResponse("WPS 响应不是 JSON 对象")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise WpsInvalidResponse("WPS 响应缺少 data 对象")
    return data


def first_list(data: dict[str, Any], keys: Sequence[str]) -> list[Any] | None:
    for key in keys:
        value = data.get(key)
        if isinstance(value, list):
            return value
    return None


def cell_text(cell: Any) -> tuple[str, bool]:
    """单元格 → (文本, 是否数字型)，保留前导零由调用方决定。"""
    numeric = False
    if cell is None:
        return "", numeric
    if isinstance(cell, bool):
        return str(cell), numeric
    if isinstance(cell, int):
        return str(cell), True
    if isinstance(cell, float):
        numeric = True
        if cell.is_integer() and abs(cell) < 1e15:
            return str(int(cell)), numeric
        return repr(cell), numeric
    if isinstance(cell, dict):
        for key in ("cell_text", "text", "value", "original_cell_value", "v"):
            if key in cell:
                return cell_text(cell[key])
        return "", numeric
    return normalize_text(cell), numeric


def normalize_row(row: ExternalRow, mappings: Sequence[MappingRule]) -> dict[str, str]:
    """按映射提取标准字段；容忍表头大小写/空白差异，但不按位置猜测。"""
    values: dict[str, str] = {}
    for mapping in mappings:
        raw = row.values.get(mapping.external_field_ref)
        if raw is None:
            wanted = header_key(mapping.external_field_ref)
            for key, value in row.values.items():
                if header_key(key) == wanted:
                    raw = value
                    break
        text, _numeric = cell_text(raw)
        values[mapping.target_field] = text
    return values


def mapping_dicts(mappings: Sequence[MappingRule]) -> list[dict[str, Any]]:
    return [mapping.to_dict() for mapping in mappings]


__all__ = [
    "PROVIDERS",
    "PROVIDER_AIRSHEET",
    "PROVIDER_DBSHEET",
    "PROVIDER_SHEET",
    "TARGET_FIELDS",
    "UPDATE_POLICIES",
    "ConnectionResult",
    "ExternalRow",
    "MappingRule",
    "SourceAdapter",
    "SourceConfig",
    "SourceField",
    "SourcePage",
    "SourceSchema",
    "api_data",
    "cell_text",
    "first_list",
    "mapping_dicts",
    "normalize_row",
]

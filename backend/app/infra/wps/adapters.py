"""WPS 来源适配器：普通在线表格、多维表格，以及智能表格骨架。

官方端点（docs/wps-probe.md 记录核验日期与未验证项）：

- 普通表格：GET /v7/sheets/{file_id}/worksheets
            GET /v7/sheets/{file_id}/worksheets/{worksheet_id}/range_data
  （查询四边界 row_from / row_to / col_from / col_to，0 起始；响应 data.range_data 为逐单元格列表）
- 多维表格：GET  /v7/coop/dbsheet/{file_id}/schema
            POST /v7/coop/dbsheet/{file_id}/sheets/{sheet_id}/records
  （page_size + page_token 游标分页；fields JSON 字符串，prefer_id=true 时按字段 ID）

只读：不提供任何写回 WPS 的方法。所有失败都转换为稳定错误码并保证不提交损坏快照。
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any
from urllib.parse import quote

from backend.app.api.envelope import json_loads
from backend.app.domain.imports.parser import header_key
from backend.app.infra.wps.client import WpsHttpClient
from backend.app.infra.wps.errors import (
    WpsAirSheetUnavailable,
    WpsDuplicatePageToken,
    WpsFieldStructureChanged,
    WpsInvalidResponse,
    WpsRequiredFieldMissing,
    WpsRowLimitExceeded,
    WpsUpstreamError,
    WpsViewNotFound,
)
from backend.app.infra.wps.models import (
    PROVIDER_AIRSHEET,
    PROVIDER_DBSHEET,
    PROVIDER_SHEET,
    ConnectionResult,
    ExternalRow,
    MappingRule,
    SourceConfig,
    SourceField,
    SourcePage,
    SourceSchema,
    api_data,
    cell_text,
    first_list,
    normalize_row,
)

DBSHEET_DATA_SHEET_TYPE = "xlEtDataBaseSheet"


def _blank(values: dict[str, str]) -> bool:
    return all(not str(value or "").strip() for value in values.values())


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class WpsSheetAdapter:
    """传统 WPS 在线表格：表头行映射 + 0 基四边界分块读取。"""

    provider = PROVIDER_SHEET
    is_mock = False

    def __init__(self, config: SourceConfig, client: WpsHttpClient) -> None:
        self.config = config
        self.client = client
        self._schema: SourceSchema | None = None
        self._worksheet: dict[str, Any] | None = None
        self._header_fields: dict[str, SourceField] = {}

    # ------------------------------------------------------------------ 发现
    def _worksheets(self) -> list[dict[str, Any]]:
        data = api_data(
            self.client.request_json("GET", f"/v7/sheets/{quote(self.config.file_ref, safe='')}/worksheets")
        )
        sheets = first_list(data, ("sheets", "worksheets"))
        if sheets is None:
            raise WpsInvalidResponse("工作表列表响应缺少 sheets")
        return [dict(item) for item in sheets if isinstance(item, dict)]

    @staticmethod
    def _worksheet_id(sheet: dict[str, Any]) -> str:
        value = sheet.get("id", sheet.get("sheet_id", sheet.get("worksheet_id")))
        if value is None:
            raise WpsInvalidResponse("工作表缺少 ID")
        return str(value)

    def _find_worksheet(self) -> dict[str, Any]:
        if self._worksheet is not None:
            return self._worksheet
        sheets = self._worksheets()
        wanted = str(self.config.sheet_ref or "").strip()
        selected: dict[str, Any] | None = None
        if wanted:
            for sheet in sheets:
                if wanted in {self._worksheet_id(sheet), str(sheet.get("name") or "")}:
                    selected = sheet
                    break
            if selected is None:
                raise WpsRequiredFieldMissing(f"WPS 工作表不存在：{wanted}")
        else:
            if not sheets:
                raise WpsRequiredFieldMissing("WPS 文件没有任何工作表")
            selected = sheets[0]
        self._worksheet = selected
        return selected

    def _read_range(
        self, worksheet_id: str, row_from: int, row_to: int, col_from: int, col_to: int
    ) -> dict[tuple[int, int], str]:
        """读取矩形区域 → {(row, col): 文本}；只读取，不写回。"""
        path = (
            f"/v7/sheets/{quote(self.config.file_ref, safe='')}"
            f"/worksheets/{quote(worksheet_id, safe='')}/range_data"
        )
        data = api_data(
            self.client.request_json(
                "GET",
                path,
                params={
                    "row_from": row_from,
                    "row_to": row_to,
                    "col_from": col_from,
                    "col_to": col_to,
                },
            )
        )
        cells = data.get("range_data")
        if cells is None:
            cells = data.get("cells")
        if cells is None:
            cells = data.get("values")
        grid: dict[tuple[int, int], str] = {}
        if isinstance(cells, list):
            for row_index, item in enumerate(cells):
                if isinstance(item, list):
                    for col_index, cell in enumerate(item):
                        text, _numeric = cell_text(cell)
                        grid[(row_from + row_index, col_from + col_index)] = text
                    continue
                if not isinstance(item, dict):
                    continue
                row_value = _int_or_none(item.get("row_from", item.get("row")))
                col_value = _int_or_none(item.get("col_from", item.get("col")))
                text, _numeric = cell_text(item)
                if row_value is None or col_value is None:
                    continue
                grid[(row_value, col_value)] = text
        elif isinstance(cells, dict):
            for key, cell in cells.items():
                try:
                    row_value, col_value = (int(part) for part in str(key).split(","))
                except (TypeError, ValueError):
                    continue
                text, _numeric = cell_text(cell)
                grid[(row_value, col_value)] = text
        if not grid:
            raise WpsInvalidResponse("range_data 响应没有可解析的单元格")
        return grid

    def discover_schema(self) -> SourceSchema:
        if self._schema is not None:
            return self._schema
        worksheet = self._find_worksheet()
        worksheet_id = self._worksheet_id(worksheet)
        header_row = self.config.int_value("header_row", 0, minimum=0, maximum=100)
        max_columns = _int_or_none(worksheet.get("max_column")) or self.config.int_value(
            "max_columns", 52, minimum=1, maximum=200
        )
        max_columns = max(1, min(200, int(max_columns)))
        cells = self._read_range(worksheet_id, header_row, header_row, 0, max_columns - 1)
        warnings: list[dict[str, Any]] = []
        fields: list[SourceField] = []
        seen: set[str] = set()
        for col in range(max_columns):
            text = str(cells.get((header_row, col), "") or "").strip()
            if not text:
                continue
            key = header_key(text)
            if key in seen:
                warnings.append(
                    {
                        "code": "WPS_DUPLICATE_HEADER",
                        "message": f"表头重复：{text}（列 {col}），仅使用首个同名列",
                    }
                )
                continue
            seen.add(key)
            fields.append(SourceField(ref=text, name=text, type="text", index=col))
        if not fields:
            raise WpsRequiredFieldMissing(f"表头行（0 基 {header_row}）没有可用字段，请检查表头行配置")
        max_row = _int_or_none(worksheet.get("max_row"))
        row_count = max(0, max_row - (header_row + 1)) if max_row is not None else None
        schema = SourceSchema(
            provider=self.provider,
            fields=fields,
            sheet_name=str(worksheet.get("name") or ""),
            sheet_id=worksheet_id,
            views=[],
            row_count=row_count,
            warnings=warnings,
        )
        self._schema = schema
        self._header_fields = {header_key(field.ref): field for field in fields}
        return schema

    def _resolve_columns(self, mappings: Sequence[MappingRule]) -> list[tuple[MappingRule, int]]:
        if not mappings:
            raise WpsRequiredFieldMissing("尚未配置字段映射，无法读取来源")
        schema = self.discover_schema()
        by_ref = {field.ref: field for field in schema.fields}
        for field in schema.fields:
            self._header_fields.setdefault(header_key(field.ref), field)
        resolved: list[tuple[MappingRule, int]] = []
        for mapping in mappings:
            field = by_ref.get(mapping.external_field_ref) or self._header_fields.get(
                header_key(mapping.external_field_ref)
            )
            if field is None:
                raise WpsFieldStructureChanged(
                    f"映射字段在表头中不存在：{mapping.external_field_ref}；请重新发现字段并映射（不猜列位置）"
                )
            resolved.append((mapping, field.index))
        return resolved

    # ------------------------------------------------------------------ 读取
    def read_pages(self) -> Iterator[SourcePage]:
        self.discover_schema()
        worksheet = self._find_worksheet()
        worksheet_id = self._worksheet_id(worksheet)
        header_row = self.config.int_value("header_row", 0, minimum=0, maximum=100)
        max_rows = self.config.int_value("max_rows", 10000, minimum=1, maximum=100_000)
        chunk_rows = self.config.int_value("chunk_rows", 500, minimum=1, maximum=5000)
        columns = self._resolve_columns(self.config.mappings)
        col_from = min(index for _mapping, index in columns)
        col_to = max(index for _mapping, index in columns)
        data_start = header_row + 1
        metadata_max_row = _int_or_none(worksheet.get("max_row"))
        warnings: list[dict[str, Any]] = []
        if metadata_max_row is not None:
            scan_end = metadata_max_row - 1
            available = scan_end - data_start + 1
            if available > max_rows:
                raise WpsRowLimitExceeded(
                    f"工作表数据行 {available} 超过配置上限 max_rows={max_rows}；"
                    "为避免提交不完整快照已中止，请扩大 max_rows 后重试"
                )
            if available >= int(max_rows * 0.9):
                warnings.append(
                    {
                        "code": "WPS_ROW_LIMIT_NEAR",
                        "message": f"数据行接近上限（{available}/{max_rows}），请按需扩大 max_rows",
                    }
                )
        else:
            scan_end = data_start + max_rows - 1
        offset = data_start
        total_rows = 0
        while offset <= scan_end:
            row_to = min(offset + chunk_rows - 1, scan_end)
            cells = self._read_range(worksheet_id, offset, row_to, col_from, col_to)
            rows: list[ExternalRow] = []
            for row_index in range(offset, row_to + 1):
                values = {
                    mapping.external_field_ref: str(cells.get((row_index, column), "") or "")
                    for mapping, column in columns
                }
                if _blank(values):
                    continue  # 空行停止？不——跳过该行继续读取后续行
                rows.append(ExternalRow(values=values, anchor=None, row_no=row_index + 1))
            total_rows += len(rows)
            yield SourcePage(rows=rows, cursor=None, warnings=list(warnings))
            offset = row_to + 1
        if metadata_max_row is None:
            cells = self._read_range(worksheet_id, scan_end + 1, scan_end + 1, col_from, col_to)
            probe = {
                mapping.external_field_ref: str(cells.get((scan_end + 1, column), "") or "")
                for mapping, column in columns
            }
            if not _blank(probe):
                raise WpsRowLimitExceeded(
                    f"读取到 max_rows={max_rows} 仍有数据；为避免提交不完整快照已中止，请扩大 max_rows"
                )

    # ------------------------------------------------------------------ 连接
    def test_connection(self) -> ConnectionResult:
        schema = self.discover_schema()
        sample_rows = 0
        pages = self.read_pages()
        try:
            first = next(pages, None)
        except StopIteration:  # pragma: no cover - 防御
            first = None
        if first is not None:
            sample_rows = len(first.rows)
        return ConnectionResult(
            ok=True,
            provider=self.provider,
            message=f"已读取工作表「{schema.sheet_name or schema.sheet_id}」表头 {len(schema.fields)} 列",
            schema=schema,
            sample_rows=sample_rows,
            warnings=list(schema.warnings),
            connection_status="ready",
        )

    def normalize(self, row: ExternalRow, mappings: Sequence[MappingRule]) -> dict[str, str]:
        return normalize_row(row, mappings)


class WpsDbSheetAdapter:
    """WPS 多维表格：Schema 发现 + record ID/field ID + page_token 游标分页。"""

    provider = PROVIDER_DBSHEET
    is_mock = False

    def __init__(self, config: SourceConfig, client: WpsHttpClient) -> None:
        self.config = config
        self.client = client
        self._schema: SourceSchema | None = None
        self._sheet: dict[str, Any] | None = None
        self._field_by_ref: dict[str, dict[str, Any]] = {}
        self._view_id: str | None = None

    # ------------------------------------------------------------------ 发现
    def _schema_payload(self) -> dict[str, Any]:
        return api_data(
            self.client.request_json(
                "GET", f"/v7/coop/dbsheet/{quote(self.config.file_ref, safe='')}/schema"
            )
        )

    def _pick_sheet(self, data: dict[str, Any]) -> dict[str, Any]:
        sheets = first_list(data, ("sheets",))
        if not sheets:
            raise WpsRequiredFieldMissing("多维表格 Schema 中没有数据表")
        dict_sheets = [dict(item) for item in sheets if isinstance(item, dict)]
        wanted = str(self.config.sheet_ref or "").strip()
        if wanted:
            for sheet in dict_sheets:
                if wanted in {str(sheet.get("id")), str(sheet.get("name") or "")}:
                    return sheet
            raise WpsRequiredFieldMissing(f"多维表格数据表不存在：{wanted}")
        for sheet in dict_sheets:
            if str(sheet.get("sheet_type") or "") == DBSHEET_DATA_SHEET_TYPE:
                return sheet
        return dict_sheets[0]

    def discover_schema(self) -> SourceSchema:
        if self._schema is not None:
            return self._schema
        data = self._schema_payload()
        sheet = self._pick_sheet(data)
        sheet_type = sheet.get("sheet_type")
        if sheet_type and str(sheet_type) != DBSHEET_DATA_SHEET_TYPE:
            raise WpsFieldStructureChanged(f"所选对象不是多维表格数据表（sheet_type={sheet_type}）")
        fields: list[SourceField] = []
        for item in sheet.get("fields") or []:
            if not isinstance(item, dict):
                continue
            field_id = str(item.get("id") or "").strip()
            name = str(item.get("name") or "").strip()
            if not field_id and not name:
                continue
            fields.append(
                SourceField(
                    ref=field_id or name,
                    name=name or field_id,
                    type=str(item.get("type") or "text"),
                    index=-1,
                )
            )
        if not fields:
            raise WpsRequiredFieldMissing("多维表格数据表没有可用字段")
        views: list[dict[str, Any]] = []
        for view in sheet.get("views") or []:
            if isinstance(view, dict):
                views.append(
                    {
                        "id": str(view.get("id") or ""),
                        "name": str(view.get("name") or ""),
                        "type": str(view.get("type") or ""),
                    }
                )
        if self.config.view_ref:
            wanted = str(self.config.view_ref).strip()
            selected = next(
                (view for view in views if wanted in {view.get("id"), view.get("name")}), None
            )
            if selected is None:
                raise WpsViewNotFound(f"多维表格视图不存在：{wanted}")
            self._view_id = str(selected.get("id") or "")
        schema = SourceSchema(
            provider=self.provider,
            fields=fields,
            sheet_name=str(sheet.get("name") or ""),
            sheet_id=str(sheet.get("id") or ""),
            views=views,
            row_count=_int_or_none(sheet.get("records_count")),
            warnings=[],
        )
        self._schema = schema
        self._sheet = sheet
        self._field_by_ref = {}
        for field in fields:
            self._field_by_ref[field.ref] = {"id": field.ref, "name": field.name}
            self._field_by_ref.setdefault(field.name, {"id": field.ref, "name": field.name})
        return schema

    def _resolve_fields(self, mappings: Sequence[MappingRule]) -> list[tuple[MappingRule, str, str]]:
        if not mappings:
            raise WpsRequiredFieldMissing("尚未配置字段映射，无法读取来源")
        schema = self.discover_schema()
        by_id = {field.ref: field for field in schema.fields}
        by_name = {field.name: field for field in schema.fields}
        resolved: list[tuple[MappingRule, str, str]] = []
        for mapping in mappings:
            field = by_id.get(mapping.external_field_ref) or by_name.get(
                str(mapping.external_field_ref).strip()
            )
            if field is None:
                raise WpsFieldStructureChanged(
                    f"映射字段在数据表 Schema 中不存在：{mapping.external_field_ref}；请重新发现字段并映射"
                )
            resolved.append((mapping, field.ref, field.name))
        return resolved

    # ------------------------------------------------------------------ 读取
    def read_pages(self) -> Iterator[SourcePage]:
        self.discover_schema()
        if not self._sheet:
            raise WpsInvalidResponse("多维表格数据表未发现")
        sheet_id = str(self._sheet.get("id") or "")
        resolved = self._resolve_fields(self.config.mappings)
        page_size = self.config.int_value("page_size", 100, minimum=1, maximum=500)
        max_records = self.config.int_value("max_records", 20000, minimum=1, maximum=200_000)
        path = (
            f"/v7/coop/dbsheet/{quote(self.config.file_ref, safe='')}"
            f"/sheets/{quote(sheet_id, safe='')}/records"
        )
        token = ""
        seen_tokens: set[str] = {token}
        total = 0
        while True:
            body: dict[str, Any] = {
                "prefer_id": True,
                "page_size": page_size,
                "fields": [],
                "show_fields_info": True,
                "show_record_extra_info": False,
            }
            if token:
                body["page_token"] = token
            if self._view_id:
                body["view_id"] = self._view_id
            data = api_data(self.client.request_json("POST", path, json_body=body))
            self._validate_fields_info(data, resolved)
            raw_records = data.get("records")
            if raw_records is None:
                raw_records = []
            if not isinstance(raw_records, list):
                raise WpsInvalidResponse("records 响应不是数组")
            rows: list[ExternalRow] = []
            for item in raw_records:
                if not isinstance(item, dict):
                    continue
                record_id = item.get("id", item.get("record_id"))
                if record_id is None:
                    raise WpsInvalidResponse("多维表格记录缺少稳定 record ID")
                raw_fields = item.get("fields")
                if isinstance(raw_fields, str):
                    raw_fields = json_loads(raw_fields, {}) or {}
                if not isinstance(raw_fields, dict):
                    raw_fields = {}
                values: dict[str, str] = {}
                for mapping, field_id, field_name in resolved:
                    raw = raw_fields.get(field_id)
                    if raw is None:
                        raw = raw_fields.get(field_name)
                    text, _numeric = cell_text(raw)
                    values[mapping.external_field_ref] = text
                rows.append(ExternalRow(values=values, anchor=str(record_id)))
            total += len(rows)
            if total > max_records:
                raise WpsRowLimitExceeded(
                    f"多维表格记录数超过配置上限 max_records={max_records}；"
                    "为避免提交不完整快照已中止，请扩大 max_records"
                )
            next_token = data.get("page_token")
            if next_token is None:
                next_token = data.get("next_page_token")
            next_token = str(next_token or "")
            yield SourcePage(rows=rows, cursor=next_token or None)
            if not next_token:
                break
            if next_token == token or next_token in seen_tokens:
                raise WpsDuplicatePageToken()
            seen_tokens.add(next_token)
            if len(seen_tokens) > 1000:
                raise WpsInvalidResponse("分页次数异常（超过 1000 页），请检查来源或视图")
            token = next_token

    @staticmethod
    def _validate_fields_info(data: dict[str, Any], resolved: list[tuple[MappingRule, str, str]]) -> None:
        fields_schema = data.get("fields_schema")
        if not isinstance(fields_schema, list) or not fields_schema:
            return
        ids = {str(item.get("id")) for item in fields_schema if isinstance(item, dict)}
        names = {str(item.get("name")) for item in fields_schema if isinstance(item, dict)}
        missing = [
            mapping.external_field_ref
            for mapping, field_id, field_name in resolved
            if field_id not in ids and field_name not in names
        ]
        if missing:
            raise WpsFieldStructureChanged(
                "多维表格返回字段与映射不一致，已中止：" + ", ".join(missing)
            )

    # ------------------------------------------------------------------ 连接
    def test_connection(self) -> ConnectionResult:
        schema = self.discover_schema()
        sample_rows = 0
        pages = self.read_pages()
        try:
            first = next(pages, None)
        except StopIteration:  # pragma: no cover - 防御
            first = None
        if first is not None:
            sample_rows = len(first.rows)
        return ConnectionResult(
            ok=True,
            provider=self.provider,
            message=(
                f"已读取数据表「{schema.sheet_name or schema.sheet_id}」"
                f"{len(schema.fields)} 个字段"
            ),
            schema=schema,
            sample_rows=sample_rows,
            warnings=list(schema.warnings),
            connection_status="ready",
        )

    def normalize(self, row: ExternalRow, mappings: Sequence[MappingRule]) -> dict[str, str]:
        return normalize_row(row, mappings)


class WpsAirSheetAdapter:
    """智能表格适配器骨架：真实授权不可得，API 形状未验证，禁止推测实现。"""

    provider = PROVIDER_AIRSHEET
    is_mock = False

    def __init__(self, config: SourceConfig, client: WpsHttpClient | None = None) -> None:
        self.config = config
        self.client = client

    def test_connection(self) -> ConnectionResult:
        raise WpsAirSheetUnavailable()

    def discover_schema(self) -> SourceSchema:
        raise WpsAirSheetUnavailable()

    def read_pages(self) -> Iterator[SourcePage]:
        raise WpsAirSheetUnavailable()
        yield SourcePage()  # pragma: no cover - 保持迭代器类型

    def normalize(self, row: ExternalRow, mappings: Sequence[MappingRule]) -> dict[str, str]:
        raise WpsAirSheetUnavailable()


class MockAdapter:
    """Mock 适配器：**仅测试/开发预览**，明确标识，不能冒充真实 WPS 连接。"""

    provider = "mock"
    is_mock = True
    display_name = "Mock 适配器（仅测试，不代表真实 WPS 连接）"

    def __init__(
        self,
        *,
        schema: SourceSchema | None = None,
        pages: list[SourcePage] | None = None,
        fail_at_page: int | None = None,
    ) -> None:
        self._schema = schema or SourceSchema(
            provider="mock", fields=[SourceField(ref="SKU", name="SKU", type="text", index=0)]
        )
        self._pages = list(pages or [SourcePage()])
        self._fail_at_page = fail_at_page
        self.read_count = 0

    def test_connection(self) -> ConnectionResult:
        return ConnectionResult(
            ok=True,
            provider=self.provider,
            message="Mock 连接成功（仅测试；真实 WPS 授权仍缺失）",
            schema=self._schema,
            sample_rows=sum(len(page.rows) for page in self._pages),
            connection_status="ready",
        )

    def discover_schema(self) -> SourceSchema:
        return self._schema

    def read_pages(self) -> Iterator[SourcePage]:
        for index, page in enumerate(self._pages):
            if self._fail_at_page is not None and index == self._fail_at_page:
                raise WpsUpstreamError("Mock 分页中断（仅测试）")
            self.read_count += 1
            yield page

    def normalize(self, row: ExternalRow, mappings: Sequence[MappingRule]) -> dict[str, str]:
        return normalize_row(row, mappings)


__all__ = [
    "DBSHEET_DATA_SHEET_TYPE",
    "MockAdapter",
    "WpsAirSheetAdapter",
    "WpsDbSheetAdapter",
    "WpsSheetAdapter",
]

"""产品表格解析：XLSX / CSV / TSV / 剪贴板行 → 统一原始记录。

只做“读取与字段定位”，不做业务写入；归一化在 ``normalize`` 中进行，
校验与差异计算在 ``service`` 中，确保文件、粘贴、WPS 入口复用同一套规则。
"""

from __future__ import annotations

import csv
import io
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

HEADER_ALIASES: dict[str, set[str]] = {
    "category": {"品类", "分类", "产品分类", "类别", "category", "category_name", "品类名称"},
    "product_name": {
        "产品",
        "产品名称",
        "产品名",
        "名称",
        "商品名称",
        "product",
        "product_name",
        "name",
        "title",
    },
    "sku_code": {"sku", "sku编码", "sku码", "sku_code", "skucode", "编码", "货号", "商品编码", "条码"},
    "spec": {"规格", "spec", "specification"},
    "note": {"备注", "note", "说明", "remark"},
}

REQUIRED_FIELDS = ("category", "product_name", "sku_code")
DEFAULT_ORDER = ("category", "product_name", "sku_code", "spec", "note")

MAX_HEADER_SCAN_ROWS = 10


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return unicodedata.normalize("NFC", str(value)).strip()


def header_key(value: Any) -> str:
    return normalize_text(value).replace(" ", "").replace("　", "").casefold()


def match_header_field(cell: Any) -> str | None:
    key = header_key(cell)
    if not key:
        return None
    for target, aliases in HEADER_ALIASES.items():
        if key in {header_key(alias) for alias in aliases}:
            return target
    return None


@dataclass
class RawRecord:
    """一条待校验记录；row_no 为源表真实行号（1 基，含表头行）。"""

    row_no: int
    values: dict[str, str]
    target_sku_id: str | None = None
    external_record_key: str | None = None
    warnings: list[dict[str, str]] = field(default_factory=list)


@dataclass
class ParsedTable:
    records: list[RawRecord]
    mapping: dict[str, Any]
    has_header: bool
    sheet_name: str | None = None
    warnings: list[dict[str, str]] = field(default_factory=list)


class ParseError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _is_blank_row(row: list[Any]) -> bool:
    return all(normalize_text(cell) == "" for cell in row)


def _cell_to_text(cell: Any) -> tuple[str, bool]:
    """单元格 → 文本；返回 (文本, 是否为数字型单元格)。"""
    if cell is None:
        return "", False
    if isinstance(cell, bool):
        return str(cell), False
    if isinstance(cell, int):
        return str(cell), True
    if isinstance(cell, float):
        if cell.is_integer() and abs(cell) < 1e15:
            return str(int(cell)), True
        return repr(cell), True
    if isinstance(cell, datetime):
        return cell.isoformat(), False
    return unicodedata.normalize("NFC", str(cell)).strip(), False


def detect_mapping(rows: list[list[Any]], *, has_header: bool | None = None) -> tuple[dict[str, int], bool, int]:
    """返回 (字段→列索引, 是否含表头, 表头行索引)。无法识别时按默认列序。"""
    if has_header is not False:
        scan = min(len(rows), MAX_HEADER_SCAN_ROWS)
        for idx in range(scan):
            row = rows[idx]
            if _is_blank_row(row):
                continue
            mapping: dict[str, int] = {}
            for col, cell in enumerate(row):
                target = match_header_field(cell)
                if target and target not in mapping:
                    mapping[target] = col
            if len(mapping) >= 2 and "sku_code" in mapping:
                return mapping, True, idx
            if has_header is True:
                # 明确声明有表头，但别名不足：退回默认列序并跳过该行
                return {field: i for i, field in enumerate(DEFAULT_ORDER[: max(3, len(row))])}, True, idx
            break
    width = max((len(row) for row in rows if not _is_blank_row(row)), default=0)
    mapping = {field: i for i, field in enumerate(DEFAULT_ORDER) if i < max(width, 3)}
    return mapping, has_header is True, 0 if has_header else -1


def records_from_grid(
    grid: list[list[Any]],
    *,
    has_header: bool | None = None,
    mapping: dict[str, Any] | None = None,
    start_row: int = 1,
) -> ParsedTable:
    grid = [list(row) for row in grid]
    if not grid:
        raise ParseError("EMPTY_SOURCE", "来源没有可读取的行")
    detected, header_present, header_index = detect_mapping(grid, has_header=has_header)
    resolved: dict[str, int] = dict(detected)
    if mapping:
        header_cells = grid[header_index] if header_present and 0 <= header_index < len(grid) else []
        for field_name, ref in mapping.items():
            if field_name not in {"category", "product_name", "sku_code", "spec", "note"}:
                continue
            if isinstance(ref, int):
                resolved[field_name] = ref
            elif isinstance(ref, str):
                text = ref.strip()
                if text.isdigit():
                    resolved[field_name] = int(text)
                else:
                    for col, cell in enumerate(header_cells):
                        if header_key(cell) == header_key(text):
                            resolved[field_name] = col
                            break
    # 表头行若通过 mapping 指定为列序号，仍按 detect_mapping 的表头标记跳过
    if mapping and header_present is False:
        header_index = -1
    data_rows = [
        (index, row)
        for index, row in enumerate(grid)
        if index > header_index and not _is_blank_row(row)
    ]
    records: list[RawRecord] = []
    warnings: list[dict[str, str]] = []
    for grid_index, row in data_rows:
        row_no = start_row + grid_index
        values: dict[str, str] = {}
        row_warnings: list[dict[str, str]] = []
        for target_field, col in resolved.items():
            cell = row[col] if col < len(row) else None
            text, numeric = _cell_to_text(cell)
            if target_field == "sku_code" and numeric and text:
                row_warnings.append(
                    {
                        "code": "NUMERIC_SKU",
                        "message": "SKU 为数字型单元格，已按文本保存，请核对是否丢失前导零",
                    }
                )
            values[target_field] = text
        if not any(values.get(field) for field in REQUIRED_FIELDS):
            continue
        records.append(
            RawRecord(
                row_no=row_no,
                values={k: v for k, v in values.items() if k in DEFAULT_ORDER},
                warnings=row_warnings,
            )
        )
    if not records:
        raise ParseError("EMPTY_SOURCE", "来源没有可导入的数据行")
    return ParsedTable(
        records=records,
        mapping={
            "columns": resolved,
            "has_header": header_present,
            "header_row": header_index + 1 if header_present else None,
        },
        has_header=header_present,
        warnings=warnings,
    )


def records_from_dicts(rows: list[dict[str, Any]]) -> ParsedTable:
    if not rows:
        raise ParseError("EMPTY_SOURCE", "没有可导入的数据行")
    records: list[RawRecord] = []
    for index, row in enumerate(rows):
        normalized: dict[str, str] = {}
        row_warnings: list[dict[str, str]] = []
        for key, cell in row.items():
            target = match_header_field(key) or (key if key in HEADER_ALIASES else None)
            if target is None or target not in DEFAULT_ORDER:
                continue
            text, numeric = _cell_to_text(cell)
            if target == "sku_code" and numeric and text:
                row_warnings.append(
                    {
                        "code": "NUMERIC_SKU",
                        "message": "SKU 为数字型单元格，已按文本保存，请核对是否丢失前导零",
                    }
                )
            normalized[target] = text
        if not any(normalized.get(field) for field in REQUIRED_FIELDS):
            continue
        target_sku = row.get("target_sku_id")
        records.append(
            RawRecord(
                row_no=int(row.get("row_no") or index + 1),
                values=normalized,
                target_sku_id=str(target_sku) if target_sku else None,
                external_record_key=row.get("external_record_key"),
                warnings=row_warnings,
            )
        )
    if not records:
        raise ParseError("EMPTY_SOURCE", "没有可导入的数据行")
    return ParsedTable(
        records=records,
        mapping={"columns": dict.fromkeys(DEFAULT_ORDER), "has_header": False, "header_row": None},
        has_header=False,
    )


def decode_bytes(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ParseError("ENCODING_ERROR", "无法识别文本文件编码，请另存为 UTF-8")


def parse_delimited_text(text: str, *, delimiter: str | None = None, has_header: bool | None = None,
                         mapping: dict[str, Any] | None = None) -> ParsedTable:
    if not text.strip():
        raise ParseError("EMPTY_SOURCE", "文本内容为空")
    if delimiter is None:
        first_line = text.splitlines()[0] if text.splitlines() else ""
        delimiter = "\t" if "\t" in first_line else ("," if "," in first_line else "\t")
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    grid = list(reader)
    return records_from_grid(grid, has_header=has_header, mapping=mapping)


def parse_xlsx_bytes(
    data: bytes,
    *,
    sheet: str | None = None,
    has_header: bool | None = None,
    mapping: dict[str, Any] | None = None,
) -> ParsedTable:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ParseError("INVALID_XLSX", f"无法读取 XLSX：{exc}") from exc
    try:
        worksheet = None
        if sheet:
            if sheet not in workbook.sheetnames:
                raise ParseError("SHEET_NOT_FOUND", f"工作表不存在：{sheet}")
            worksheet = workbook[sheet]
        else:
            for candidate in workbook.worksheets:
                if any(
                    not _is_blank_row(list(row))
                    for row in candidate.iter_rows(min_row=1, max_row=3, values_only=True)
                ):
                    worksheet = candidate
                    break
            worksheet = worksheet or workbook.worksheets[0]
        grid = [list(row) for row in worksheet.iter_rows(values_only=True)]
        # 去掉尾部空行
        while grid and _is_blank_row(grid[-1]):
            grid.pop()
        if not grid:
            raise ParseError("EMPTY_SOURCE", "工作表没有数据")
        parsed = records_from_grid(grid, has_header=has_header, mapping=mapping)
        parsed.sheet_name = worksheet.title
        return parsed
    finally:
        workbook.close()


def parse_file_bytes(
    data: bytes,
    filename: str,
    *,
    sheet: str | None = None,
    has_header: bool | None = None,
    mapping: dict[str, Any] | None = None,
) -> ParsedTable:
    suffix = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
    if suffix in {"xlsx", "xlsm"}:
        return parse_xlsx_bytes(data, sheet=sheet, has_header=has_header, mapping=mapping)
    if suffix == "xls":
        raise ParseError("UNSUPPORTED_FILE", "旧版 .xls 不受支持，请另存为 .xlsx 或 CSV")
    if suffix in {"csv", "txt"}:
        return parse_delimited_text(decode_bytes(data), delimiter="," if suffix == "csv" else None,
                                   has_header=has_header, mapping=mapping)
    if suffix == "tsv":
        return parse_delimited_text(decode_bytes(data), delimiter="\t", has_header=has_header, mapping=mapping)
    raise ParseError("UNSUPPORTED_FILE", "只支持 .xlsx / .csv / .tsv 文件")

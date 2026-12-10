/**
 * 粘贴解析：TSV / CSV 文本 → 结构化行（不依赖后端）。
 *
 * 要求：
 * - 支持 Excel/WPS 复制的 TSV 与 CSV；
 * - 支持引号内换行、双引号转义（""）；
 * - 全部按文本处理，SKU 前导零绝不通过 Number 转换；
 * - 自动识别「品类 / 产品 / SKU / 规格 / 备注」表头，也支持无表头默认列序。
 */

export type ProductField = "category" | "product_name" | "sku_code" | "spec" | "note";

export type PasteRecord = Partial<Record<ProductField, string>>;

export interface ParsedPaste {
  hasHeader: boolean;
  /** 数据列 → 字段映射（无表头时为默认列序；单列粘贴时为空）。 */
  columns: ProductField[];
  records: PasteRecord[];
  /** 单列粘贴（例如只复制一列 SKU）：由调用方决定写入当前列。 */
  singleColumn: boolean;
  singleValues: string[];
  rowCount: number;
  /** 同一批数据里重复且内容不一致的 SKU 数，用于提示核对。 */
  conflicts: number;
}

export const DEFAULT_FIELD_ORDER: ProductField[] = ["category", "product_name", "sku_code", "spec", "note"];

export const FIELD_ALIASES: Record<ProductField, string[]> = {
  category: ["品类", "分类", "产品分类", "类别", "category", "category_name", "品类名称"],
  product_name: ["产品", "产品名称", "产品名", "名称", "商品名称", "product", "product_name", "name", "title"],
  sku_code: ["sku", "sku编码", "sku码", "sku_code", "skucode", "编码", "货号", "商品编码", "条码"],
  spec: ["规格", "spec", "specification"],
  note: ["备注", "note", "说明", "remark"],
};

function headerKey(value: string): string {
  return value.replace(/[\s\u3000]/g, "").replace(/\ufeff/g, "").toLowerCase();
}

const ALIAS_LOOKUP: Map<string, ProductField> = (() => {
  const lookup = new Map<string, ProductField>();
  for (const field of DEFAULT_FIELD_ORDER) {
    for (const alias of FIELD_ALIASES[field]) lookup.set(headerKey(alias), field);
  }
  return lookup;
})();

export function matchHeaderField(cell: string): ProductField | null {
  return ALIAS_LOOKUP.get(headerKey(cell)) ?? null;
}

export function detectDelimiter(text: string): "," | "\t" {
  const firstLine = text.split(/\r?\n/, 1)[0] ?? "";
  return firstLine.includes("\t") ? "\t" : ",";
}

/** RFC4180 风格的定界文本解析：支持引号包裹、引号内换行、"" 转义。 */
export function parseDelimited(text: string, delimiter: string): string[][] {
  const source = text.startsWith("\ufeff") ? text.slice(1) : text;
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let inQuotes = false;

  for (let index = 0; index < source.length; index += 1) {
    const char = source[index];
    if (inQuotes) {
      if (char === '"') {
        if (source[index + 1] === '"') {
          cell += '"';
          index += 1;
        } else {
          inQuotes = false;
        }
      } else {
        cell += char;
      }
      continue;
    }
    if (char === '"') {
      inQuotes = true;
    } else if (char === delimiter) {
      row.push(cell);
      cell = "";
    } else if (char === "\n") {
      row.push(cell);
      rows.push(row);
      row = [];
      cell = "";
    } else if (char === "\r") {
      // \r\n 中的 \r 丢弃，单独的 \r 也视作换行边界（由后续 \n 处理或行尾收束）。
      if (source[index + 1] !== "\n") {
        row.push(cell);
        rows.push(row);
        row = [];
        cell = "";
      }
    } else {
      cell += char;
    }
  }
  if (cell !== "" || row.length > 0) {
    row.push(cell);
    rows.push(row);
  }
  return rows.filter((current) => current.some((value) => value.trim() !== ""));
}

function deriveColumns(row: string[]): ProductField[] {
  const columns: ProductField[] = [];
  const mapped = row.map((cell) => matchHeaderField(cell));
  const recognized = mapped.filter((value): value is ProductField => value !== null);
  if (recognized.length >= 2 && recognized.includes("sku_code")) {
    for (const field of mapped) {
      if (field !== null) columns.push(field);
    }
    return columns;
  }
  return [];
}

/**
 * 解析剪贴板文本。返回 null 表示没有可用内容。
 * - 首行识别为表头时按别名映射列，否则按 品类/产品/SKU/规格/备注 的默认列序；
 * - 只有一列（无分隔符）时返回 singleColumn=true，交给单元格/列粘贴逻辑。
 */
export function parsePastedText(text: string): ParsedPaste | null {
  const normalized = text.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  if (normalized.trim() === "") return null;
  const delimiter = detectDelimiter(normalized);
  const rows = parseDelimited(normalized, delimiter);
  if (rows.length === 0) return null;

  const width = Math.max(...rows.map((row) => row.length));
  if (width <= 1) {
    const values = rows.map((row) => (row[0] ?? "").trim()).filter((value) => value !== "");
    if (values.length === 0) return null;
    return {
      hasHeader: false,
      columns: [],
      records: [],
      singleColumn: true,
      singleValues: values,
      rowCount: values.length,
      conflicts: 0,
    };
  }

  const headerColumns = deriveColumns(rows[0]);
  const hasHeader = headerColumns.length >= 2;
  const columns = hasHeader ? headerColumns : DEFAULT_FIELD_ORDER.slice(0, Math.min(width, DEFAULT_FIELD_ORDER.length));
  const dataRows = hasHeader ? rows.slice(1) : rows;

  const records: PasteRecord[] = [];
  for (const row of dataRows) {
    const record: PasteRecord = {};
    columns.forEach((field, columnIndex) => {
      const value = (row[columnIndex] ?? "").trim();
      if (value !== "") record[field] = value;
    });
    if (Object.values(record).some((value) => value !== "")) records.push(record);
  }
  if (records.length === 0) return null;

  const seen = new Map<string, string>();
  let conflicts = 0;
  for (const record of records) {
    const sku = (record.sku_code ?? "").trim().toLowerCase();
    if (!sku) continue;
    const signature = JSON.stringify(record);
    const first = seen.get(sku);
    if (first !== undefined && first !== signature) conflicts += 1;
    else if (first === undefined) seen.set(sku, signature);
  }

  return {
    hasHeader,
    columns,
    records,
    singleColumn: false,
    singleValues: [],
    rowCount: records.length,
    conflicts,
  };
}

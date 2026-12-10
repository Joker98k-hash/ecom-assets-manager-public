/**
 * 产品资料表编辑模型（纯函数，便于单测）：
 * - 服务端数据为基线，编辑只存在内存中（绝不写入 localStorage 充当持久化）；
 * - 保留稳定 id：已存在行用 target_sku_id 锁定数据库 ID，视觉行号不参与写操作；
 * - 新增行独立保存，撤销栈（默认 50 步）覆盖编辑/粘贴/新增/删除。
 */

import type { Product } from "../api/types";
import type { ProductField } from "./paste";

export const NEW_ROW_PREFIX = "new:";
export const MAX_HISTORY = 50;

export interface RowValues {
  category: string;
  product_name: string;
  sku_code: string;
  spec: string;
  note: string;
}

export interface NewRow {
  key: string;
  values: RowValues;
}

export interface SheetSnapshot {
  edits: Record<string, RowValues>;
  newRows: NewRow[];
  nextNewId: number;
}

export interface SheetState extends SheetSnapshot {
  history: SheetSnapshot[];
}

export interface CellUpdate {
  rowKey: string;
  values: RowValues;
}

export interface PreviewRowPayload extends RowValues {
  row_no: number;
  target_sku_id?: string;
}

export function emptyValues(): RowValues {
  return { category: "", product_name: "", sku_code: "", spec: "", note: "" };
}

export function valuesFromProduct(product: Product): RowValues {
  return {
    category: product.category_name ?? "",
    product_name: product.product_name,
    sku_code: product.sku_code,
    spec: product.spec ?? "",
    note: product.note ?? "",
  };
}

export function valuesEqual(left: RowValues, right: RowValues): boolean {
  return (
    left.category === right.category &&
    left.product_name === right.product_name &&
    left.sku_code === right.sku_code &&
    left.spec === right.spec &&
    left.note === right.note
  );
}

export function isBlankValues(values: RowValues): boolean {
  return (
    values.category.trim() === "" &&
    values.product_name.trim() === "" &&
    values.sku_code.trim() === "" &&
    values.spec.trim() === "" &&
    values.note.trim() === ""
  );
}

export function emptySheet(): SheetState {
  return { edits: {}, newRows: [], nextNewId: 1, history: [] };
}

export function isNewRowKey(rowKey: string): boolean {
  return rowKey.startsWith(NEW_ROW_PREFIX);
}

function snapshotOf(state: SheetState): SheetSnapshot {
  const edits: Record<string, RowValues> = {};
  for (const [key, values] of Object.entries(state.edits)) edits[key] = { ...values };
  return {
    edits,
    newRows: state.newRows.map((row) => ({ key: row.key, values: { ...row.values } })),
    nextNewId: state.nextNewId,
  };
}

function withHistory(state: SheetState, next: SheetSnapshot): SheetState {
  const history = [...state.history, snapshotOf(state)];
  if (history.length > MAX_HISTORY) history.shift();
  return { ...next, history };
}

/** 批量应用单元格更新并追加新行，整体作为一步撤销。 */
export function applyBulk(state: SheetState, updates: CellUpdate[], appendValues: RowValues[]): SheetState {
  const edits: Record<string, RowValues> = { ...state.edits };
  const newRows: NewRow[] = state.newRows.map((row) => ({ key: row.key, values: row.values }));
  let nextNewId = state.nextNewId;

  for (const update of updates) {
    if (isNewRowKey(update.rowKey)) {
      const index = newRows.findIndex((row) => row.key === update.rowKey);
      if (index >= 0) newRows[index] = { key: update.rowKey, values: { ...update.values } };
    } else {
      edits[update.rowKey] = { ...update.values };
    }
  }

  for (const values of appendValues) {
    newRows.push({ key: `${NEW_ROW_PREFIX}${nextNewId}`, values: { ...values } });
    nextNewId += 1;
  }

  return withHistory(state, { edits, newRows, nextNewId });
}

export function updateRowValues(state: SheetState, rowKey: string, values: RowValues): SheetState {
  return applyBulk(state, [{ rowKey, values }], []);
}

export function addEmptyRow(state: SheetState): SheetState {
  return applyBulk(state, [], [emptyValues()]);
}

export function removeNewRow(state: SheetState, rowKey: string): SheetState {
  const target = state.newRows.find((row) => row.key === rowKey);
  if (!target) return state;
  const next = {
    edits: { ...state.edits },
    newRows: state.newRows.filter((row) => row.key !== rowKey),
    nextNewId: state.nextNewId,
  };
  return withHistory(state, next);
}

export function undoSheet(state: SheetState): SheetState {
  const history = state.history;
  if (history.length === 0) return state;
  const previous = history[history.length - 1];
  return {
    edits: previous.edits,
    newRows: previous.newRows,
    nextNewId: previous.nextNewId,
    history: history.slice(0, -1),
  };
}

/** 某行相对服务端基线是否有未保存修改；无修改返回 null。 */
export function changedRowValues(product: Product, state: SheetState): RowValues | null {
  const edited = state.edits[product.id];
  if (!edited) return null;
  const baseline = valuesFromProduct(product);
  return valuesEqual(edited, baseline) ? null : edited;
}

/** 收集待保存行：已改行带 target_sku_id（稳定 ID），新增行不带；空白新增行忽略。 */
export function collectPreviewRows(products: Product[], state: SheetState): PreviewRowPayload[] {
  const rows: PreviewRowPayload[] = [];
  let rowNo = 0;
  for (const product of products) {
    const changed = changedRowValues(product, state);
    if (!changed) continue;
    rowNo += 1;
    rows.push({ ...changed, row_no: rowNo, target_sku_id: product.id });
  }
  for (const newRow of state.newRows) {
    if (isBlankValues(newRow.values)) continue;
    rowNo += 1;
    const { category, product_name, sku_code, spec, note } = newRow.values;
    rows.push({ row_no: rowNo, category, product_name, sku_code, spec, note });
  }
  return rows;
}

export function editableValues(product: Product | null, state: SheetState, newRowKey?: string): RowValues {
  if (product) return state.edits[product.id] ?? valuesFromProduct(product);
  const newRow = state.newRows.find((row) => row.key === newRowKey);
  return newRow ? newRow.values : emptyValues();
}

export const EDITABLE_FIELDS: ProductField[] = ["category", "product_name", "sku_code", "spec", "note"];

export const FIELD_LABELS: Record<ProductField, string> = {
  category: "品类",
  product_name: "产品名称",
  sku_code: "SKU",
  spec: "规格",
  note: "备注",
};

export const REQUIRED_FIELDS: ProductField[] = ["category", "product_name", "sku_code"];

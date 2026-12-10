import { describe, expect, it } from "vitest";
import type { Product } from "../src/api/types";
import {
  addEmptyRow,
  applyBulk,
  changedRowValues,
  collectPreviewRows,
  emptySheet,
  emptyValues,
  removeNewRow,
  undoSheet,
  updateRowValues,
  valuesFromProduct,
} from "../src/lib/sheet";

function makeProduct(overrides: Partial<Product> = {}): Product {
  return {
    id: "p1",
    sku_code: "001234",
    product_name: "不锈钢锅",
    category_id: "c1",
    category_name: "厨房用品",
    spec: "",
    note: "",
    cover_asset_id: null,
    revision: 1,
    created_at: "2026-01-01T00:00:00.000000Z",
    updated_at: "2026-01-01T00:00:00.000000Z",
    ...overrides,
  };
}

describe("sheet 编辑模型", () => {
  it("编辑单元格后可单步撤销，撤销不清除其他改动", () => {
    const product = makeProduct();
    let state = emptySheet();
    state = updateRowValues(state, product.id, { ...valuesFromProduct(product), product_name: "新名称" });
    state = updateRowValues(state, product.id, { ...state.edits[product.id], spec: "长 1 米" });
    expect(changedRowValues(product, state)?.spec).toBe("长 1 米");

    state = undoSheet(state);
    expect(changedRowValues(product, state)?.product_name).toBe("新名称");
    expect(changedRowValues(product, state)?.spec).toBe("");

    state = undoSheet(state);
    expect(changedRowValues(product, state)).toBeNull();
    expect(state.history).toHaveLength(0);
  });

  it("新增空行、修改与移除都可以撤销", () => {
    let state = emptySheet();
    state = addEmptyRow(state);
    const newKey = state.newRows[0]?.key;
    expect(newKey).toBeDefined();
    state = updateRowValues(state, newKey as string, { ...state.newRows[0].values, category: "新品类" });
    expect(state.newRows[0]?.values.category).toBe("新品类");
    state = undoSheet(state);
    expect(state.newRows[0]?.values.category).toBe("");
    state = applyBulk(state, [], [{ ...emptyValues(), category: "临时" }]);
    const temporaryKey = state.newRows[state.newRows.length - 1]?.key as string;
    state = removeNewRow(state, temporaryKey);
    expect(state.newRows).toHaveLength(1);
    state = undoSheet(state);
    expect(state.newRows).toHaveLength(2);
  });

  it("collectPreviewRows 只收集变更行，已存在行带稳定 ID，前导零保留", () => {
    const first = makeProduct();
    const second = makeProduct({ id: "p2", sku_code: "000456", product_name: "硅胶铲" });
    let state = emptySheet();
    state = updateRowValues(state, first.id, { ...valuesFromProduct(first), spec: "长 1 米" });
    state = applyBulk(state, [], [{ ...emptyValues(), category: "清洁用品", product_name: "拖把", sku_code: "001235" }]);
    // 未修改的行不应出现
    state = updateRowValues(state, second.id, valuesFromProduct(second));

    const rows = collectPreviewRows([first, second], state);
    expect(rows).toHaveLength(2);
    expect(rows[0]?.target_sku_id).toBe(first.id);
    expect(rows[0]?.row_no).toBe(1);
    expect(rows[1]?.target_sku_id).toBeUndefined();
    expect(rows[1]?.sku_code).toBe("001235");
    expect(typeof rows[1]?.sku_code).toBe("string");
  });

  it("空白新增行不进入待保存列表", () => {
    const product = makeProduct();
    let state = emptySheet();
    state = addEmptyRow(state);
    expect(collectPreviewRows([product], state)).toHaveLength(0);
  });

  it("历史栈最多保留 50 步", () => {
    const product = makeProduct();
    let state = emptySheet();
    for (let index = 0; index < 60; index += 1) {
      state = updateRowValues(state, product.id, { ...valuesFromProduct(product), note: `备注 ${index}` });
    }
    expect(state.history).toHaveLength(50);
    expect(state.history.length).toBeGreaterThanOrEqual(1);
  });
});

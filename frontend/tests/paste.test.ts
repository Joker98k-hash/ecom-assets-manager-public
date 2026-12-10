import { describe, expect, it } from "vitest";
import { detectDelimiter, parseDelimited, parsePastedText } from "../src/lib/paste";

describe("parseDelimited", () => {
  it("解析 TSV，并支持引号内的换行", () => {
    const rows = parseDelimited('品类\t产品\tSKU\n厨房用品\t"煎锅\n带盖"\t001234\n', "\t");
    expect(rows).toEqual([
      ["品类", "产品", "SKU"],
      ["厨房用品", "煎锅\n带盖", "001234"],
    ]);
  });

  it("解析 CSV 引号字段与转义双引号", () => {
    const rows = parseDelimited('品类,产品,SKU\r\n"厨房,用品","14"" 煎锅",001235\r\n', ",");
    expect(rows).toEqual([
      ["品类", "产品", "SKU"],
      ["厨房,用品", '14" 煎锅', "001235"],
    ]);
  });

  it("忽略空白行与 BOM", () => {
    const rows = parseDelimited("\ufeff品类\tSKU\n\n厨房\t001234\n\n", "\t");
    expect(rows).toEqual([
      ["品类", "SKU"],
      ["厨房", "001234"],
    ]);
  });

  it("检测分隔符", () => {
    expect(detectDelimiter("品类\t产品\tSKU")).toBe("\t");
    expect(detectDelimiter("品类,产品,SKU")).toBe(",");
  });
});

describe("parsePastedText", () => {
  it("识别表头并按别名映射，SKU 前导零按文本保留", () => {
    const parsed = parsePastedText("品类\t产品\tSKU\n厨房用品\t不锈钢锅\t001234\n");
    expect(parsed).not.toBeNull();
    expect(parsed?.hasHeader).toBe(true);
    expect(parsed?.records).toEqual([{ category: "厨房用品", product_name: "不锈钢锅", sku_code: "001234" }]);
    expect(parsed?.records[0]?.sku_code).toBe("001234");
    expect(typeof parsed?.records[0]?.sku_code).toBe("string");
  });

  it("无表头时按 品类/产品/SKU 默认列序", () => {
    const parsed = parsePastedText("户外用品\t折叠椅\t900001\n户外用品\t折叠桌\t900002\n");
    expect(parsed?.hasHeader).toBe(false);
    expect(parsed?.records).toEqual([
      { category: "户外用品", product_name: "折叠椅", sku_code: "900001" },
      { category: "户外用品", product_name: "折叠桌", sku_code: "900002" },
    ]);
  });

  it("CSV 引号内换行不会被拆行", () => {
    const parsed = parsePastedText('品类,产品,SKU\r\n"厨房,用品","煎锅\n带盖",001235\r\n');
    expect(parsed?.records).toEqual([
      { category: "厨房,用品", product_name: "煎锅\n带盖", sku_code: "001235" },
    ]);
  });

  it("支持表头列序不同", () => {
    const parsed = parsePastedText("SKU\t品类\t产品\n001236\t清洁用品\t拖把\n");
    expect(parsed?.records).toEqual([{ sku_code: "001236", category: "清洁用品", product_name: "拖把" }]);
  });

  it("单列粘贴返回 singleColumn", () => {
    const parsed = parsePastedText("001234\n001235\n");
    expect(parsed?.singleColumn).toBe(true);
    expect(parsed?.singleValues).toEqual(["001234", "001235"]);
  });

  it("批内重复且内容不同的 SKU 计入冲突", () => {
    const parsed = parsePastedText("品类\t产品\tSKU\nA\t产品一\t001234\nA\t产品二\t001234\n");
    expect(parsed?.records).toHaveLength(2);
    expect(parsed?.conflicts).toBe(1);
  });

  it("空内容返回 null", () => {
    expect(parsePastedText("   \n\t\n")).toBeNull();
  });
});

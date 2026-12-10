import { describe, expect, it } from "vitest";
import {
  buildAssetQuery,
  buildImageSetQuery,
  EMPTY_FILTERS,
  filtersFromSearchParams,
  filtersToSearchParams,
  selectedSceneName,
} from "../src/lib/filters";
import { gridStyle, ratioOf, resolveColumnCount } from "../src/lib/viewDefaults";

describe("四项筛选查询参数", () => {
  it("image-sets 用 scene_id 且 tag_ids 为逗号串", () => {
    const query = buildImageSetQuery(
      { ...EMPTY_FILTERS, categoryId: "c1", skuId: "s1", sceneId: "sc1", asin: "B0E2ETEST1" },
      { offset: 24, limit: 24, tagIds: ["t1", "t2"], tagMode: "all", type: "main" },
    );
    const params = new URLSearchParams(query);
    expect(params.get("category_id")).toBe("c1");
    expect(params.get("sku_id")).toBe("s1");
    expect(params.get("scene_id")).toBe("sc1");
    expect(params.get("asin")).toBe("B0E2ETEST1");
    expect(params.get("tag_ids")).toBe("t1,t2");
    expect(params.get("tag_mode")).toBe("all");
    expect(params.get("type")).toBe("main");
    expect(params.get("offset")).toBe("24");
    expect(params.get("limit")).toBe("24");
  });

  it("assets 的 tag_ids 是重复 query 参数，且场景按名称", () => {
    const query = buildAssetQuery(
      {
        filters: { ...EMPTY_FILTERS, categoryId: "c1", skuId: "s1", asinState: "unassigned" },
        q: "锅",
        type: "",
        status: "library",
        tagIds: ["t1", "t2"],
        tagMode: "any",
      },
      { offset: 0, limit: 50, sceneName: "场景A1" },
    );
    const params = new URLSearchParams(query);
    expect(params.getAll("tag_ids")).toEqual(["t1", "t2"]);
    expect(params.get("scene")).toBe("场景A1");
    expect(params.get("asin_state")).toBe("unassigned");
    expect(params.get("asin")).toBeNull();
    expect(params.get("status")).toBe("library");
    expect(params.get("q")).toBe("锅");
  });

  it("筛选可在上游未选时独立设置/清空（不强制级联）", () => {
    const onlyAsin = buildImageSetQuery({ ...EMPTY_FILTERS, asin: "B0E2ETEST2" });
    expect(new URLSearchParams(onlyAsin).get("asin")).toBe("B0E2ETEST2");
    expect(new URLSearchParams(onlyAsin).get("category_id")).toBeNull();
    const cleared = buildImageSetQuery(EMPTY_FILTERS);
    const params = new URLSearchParams(cleared);
    expect(params.get("category_id")).toBeNull();
    expect(params.get("sku_id")).toBeNull();
    expect(params.get("scene_id")).toBeNull();
    expect(params.get("asin")).toBeNull();
  });

  it("URL 往返保留其它键；未关联 ASIN 时清除 asin", () => {
    const current = new URLSearchParams("set=abc&category=c1&asin=B0E2ETEST1&tag=t1");
    const next = filtersToSearchParams(current, {
      ...EMPTY_FILTERS,
      skuId: "s9",
      asinState: "unassigned",
      asin: "B0E2ETEST1",
    });
    expect(next.get("set")).toBe("abc");
    expect(next.get("category")).toBeNull();
    expect(next.get("tag")).toBe("t1");
    expect(next.get("asin")).toBeNull();
    expect(next.get("asin_state")).toBe("unassigned");
    const parsed = filtersFromSearchParams(next);
    expect(parsed.skuId).toBe("s9");
    expect(parsed.asinState).toBe("unassigned");
    expect(selectedSceneName({ ...EMPTY_FILTERS, sceneId: "sc1" }, [{ id: "sc1", name: "场景A1" }])).toBe("场景A1");
  });
});

describe("网格布局配置（普通 / A+ 独立）", () => {
  it("固定列数生成 repeat(n, minmax(0,1fr))", () => {
    const style = gridStyle({ mode: "columns", columns: 6, target_width_px: 170, min_card_px: 100, gap_px: 12 });
    expect(style.gridTemplateColumns).toBe("repeat(6, minmax(0, 1fr))");
    expect(style.gap).toBe("12px");
  });

  it("自动密度生成 auto-fill minmax(min(100%, min_card_px),1fr)", () => {
    const style = gridStyle({ mode: "auto", columns: 6, target_width_px: 170, min_card_px: 300, gap_px: 12 });
    expect(String(style.gridTemplateColumns)).toContain("auto-fill");
    expect(String(style.gridTemplateColumns)).toContain("300px");
  });

  it("resolveColumnCount 与真实渲染列数一致（自动模式按容器宽度）", () => {
    expect(resolveColumnCount({ mode: "columns", columns: 4, target_width_px: 170, min_card_px: 100, gap_px: 12 }, 1100)).toBe(4);
    expect(resolveColumnCount({ mode: "auto", columns: 6, target_width_px: 170, min_card_px: 300, gap_px: 12 }, 1116)).toBe(3);
    expect(resolveColumnCount({ mode: "auto", columns: 6, target_width_px: 170, min_card_px: 300, gap_px: 12 }, 300)).toBe(1);
  });

  it("宽高比计算", () => {
    expect(ratioOf(900, 900)).toBe(1);
    expect(ratioOf(1464, 600)).toBeCloseTo(2.44, 5);
    expect(ratioOf(0, 600)).toBe(1);
  });
});

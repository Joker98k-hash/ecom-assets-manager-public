/**
 * 四项组合筛选（品类｜SKU·产品名称｜使用场景｜当前使用 ASIN）的共享模型与查询参数构造。
 * 注意两个列表接口的 tag_ids 形式不同：/assets 用重复 query 参数，/image-sets 用逗号串。
 */

export interface DashboardFilters {
  categoryId: string;
  skuId: string;
  sceneId: string;
  asin: string;
  asinState: "" | "assigned" | "unassigned";
}

export const EMPTY_FILTERS: DashboardFilters = {
  categoryId: "",
  skuId: "",
  sceneId: "",
  asin: "",
  asinState: "",
};

export interface FilterUrlState {
  filters: DashboardFilters;
  q: string;
  type: string;
  status: string;
  tagIds: string[];
  tagMode: "any" | "all";
}

function setIf(params: URLSearchParams, key: string, value: string): void {
  if (value.trim() !== "") params.set(key, value.trim());
}

/** 工作台/素材组列表：场景用 scene_id，tag_ids 为逗号串（后端 image-sets 契约）。 */
export function buildImageSetQuery(
  filters: DashboardFilters,
  options: { offset?: number; limit?: number; tagIds?: string[]; tagMode?: "any" | "all"; type?: string; q?: string } = {},
): string {
  const params = new URLSearchParams();
  setIf(params, "category_id", filters.categoryId);
  setIf(params, "sku_id", filters.skuId);
  setIf(params, "scene_id", filters.sceneId);
  setIf(params, "asin", filters.asin);
  setIf(params, "asin_state", filters.asinState);
  if (options.tagIds && options.tagIds.length > 0) params.set("tag_ids", options.tagIds.join(","));
  if (options.tagMode) params.set("tag_mode", options.tagMode);
  if (options.type) params.set("type", options.type);
  setIf(params, "q", options.q ?? "");
  params.set("offset", String(options.offset ?? 0));
  params.set("limit", String(options.limit ?? 24));
  return params.toString();
}

/** 全库素材列表：场景用场景名（后端 assets 侧以名称匹配），tag_ids 为重复参数。 */
export function buildAssetQuery(
  state: FilterUrlState,
  options: { offset?: number; limit?: number; sceneName?: string } = {},
): string {
  const params = new URLSearchParams();
  setIf(params, "category_id", state.filters.categoryId);
  setIf(params, "sku_id", state.filters.skuId);
  setIf(params, "scene", options.sceneName ?? "");
  setIf(params, "asin", state.filters.asin);
  setIf(params, "asin_state", state.filters.asinState);
  setIf(params, "q", state.q);
  if (state.type === "unused") params.set("unused", "true");
  else setIf(params, "type", state.type);
  setIf(params, "status", state.status);
  if (state.tagIds.length > 0) {
    for (const tagId of state.tagIds) params.append("tag_ids", tagId);
    params.set("tag_mode", state.tagMode);
  }
  params.set("offset", String(options.offset ?? 0));
  params.set("limit", String(options.limit ?? 50));
  return params.toString();
}

/** 从 URLSearchParams 读取筛选（工作台与全库共用 key）。 */
export function filtersFromSearchParams(params: URLSearchParams): DashboardFilters {
  const asin = params.get("asin") ?? "";
  const rawState = params.get("asin_state") ?? "";
  const asinState: DashboardFilters["asinState"] =
    rawState === "assigned" || rawState === "unassigned" ? rawState : "";
  return {
    categoryId: params.get("category") ?? "",
    skuId: params.get("sku") ?? "",
    sceneId: params.get("scene") ?? "",
    asin,
    asinState,
  };
}

/** 把筛选写回 URLSearchParams（保留 set/q/type/status/tag 等其他键）。 */
export function filtersToSearchParams(current: URLSearchParams, filters: DashboardFilters): URLSearchParams {
  const next = new URLSearchParams(current);
  const write = (key: string, value: string) => {
    if (value.trim() === "") next.delete(key);
    else next.set(key, value.trim());
  };
  write("category", filters.categoryId);
  write("sku", filters.skuId);
  write("scene", filters.sceneId);
  write("asin", filters.asin);
  write("asin_state", filters.asinState);
  if (filters.asinState === "unassigned") next.delete("asin");
  return next;
}

export function selectedSceneName(
  filters: DashboardFilters,
  scenes: { id: string; name: string }[],
): string {
  if (!filters.sceneId) return "";
  return scenes.find((scene) => scene.id === filters.sceneId)?.name ?? "";
}

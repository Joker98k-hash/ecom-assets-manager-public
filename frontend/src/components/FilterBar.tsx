import { useMemo } from "react";
import type { ReactNode } from "react";
import type { FilterOptions } from "../api/types";
import type { DashboardFilters } from "../lib/filters";
import { SkuPicker } from "./SkuPicker";

interface FilterBarProps {
  filters: DashboardFilters;
  options?: FilterOptions;
  products: { id: string; sku_code: string; product_name: string; category_id?: string }[];
  onChange: (patch: Partial<DashboardFilters>) => void;
  onReset: () => void;
  extra?: ReactNode;
  /** 显示「未关联 ASIN」筛选项（默认显示）。 */
  showUnassigned?: boolean;
}

/**
 * 四项筛选：品类｜SKU·产品名称（同一框）｜使用场景｜当前使用 ASIN。
 *
 * 交互约定（依据用户实测反馈，选项收敛而非强制锁定）：
 * - 四项仍可独立选择/清空，不强制按顺序操作；
 * - 但候选会随上游条件收敛：选品类的 SKU 候选只剩该品类；选 SKU（或品类）的场景候选只剩范围内；
 * - 场景只显示名称；仅当收敛后仍有重名时才补 SKU 作为区分。
 */
export function FilterBar({ filters, options, products, onChange, onReset, extra, showUnassigned = true }: FilterBarProps) {
  const selectedSku = products.find((product) => product.id === filters.skuId);
  const asinValue = filters.asinState === "unassigned" ? "__unassigned__" : filters.asin;

  const skuItems = useMemo(
    () => (filters.categoryId ? products.filter((product) => product.category_id === filters.categoryId) : products),
    [products, filters.categoryId],
  );

  const sceneOptions = useMemo(() => {
    const scenes = options?.scenes ?? [];
    const categorySkuIds =
      filters.categoryId && !filters.skuId
        ? new Set(
            products
              .filter((product) => product.category_id === filters.categoryId)
              .map((product) => product.id),
          )
        : null;
    let narrowed = scenes;
    if (filters.skuId) {
      narrowed = scenes.filter((scene) => scene.sku_id === filters.skuId);
    } else if (categorySkuIds) {
      narrowed = scenes.filter((scene) => categorySkuIds.has(scene.sku_id));
    }
    const nameCount = new Map<string, number>();
    for (const scene of narrowed) nameCount.set(scene.name, (nameCount.get(scene.name) ?? 0) + 1);
    return narrowed.map((scene) => ({
      ...scene,
      label: (nameCount.get(scene.name) ?? 0) > 1 ? `${scene.name}（${scene.sku_code}）` : scene.name,
    }));
  }, [options?.scenes, filters.skuId, filters.categoryId, products]);

  return (
    <div className="filter-bar" data-testid="filter-bar">
      <div className="filter-item">
        <span className="filter-label">品类</span>
        <select
          className="select"
          aria-label="品类筛选"
          data-testid="filter-category"
          value={filters.categoryId}
          onChange={(event) => onChange({ categoryId: event.target.value })}
        >
          <option value="">全部品类</option>
          {(options?.categories ?? []).map((category) => (
            <option key={category.id} value={category.id}>
              {category.name}（{category.product_count}）
            </option>
          ))}
        </select>
      </div>

      <div className="filter-item">
        <SkuPicker
          items={skuItems}
          placeholder="全部 SKU · 产品名称（可搜索）"
          selectedLabel={selectedSku ? `${selectedSku.sku_code} · ${selectedSku.product_name}` : null}
          onClear={() => onChange({ skuId: "" })}
          onSelect={(item) => onChange({ skuId: item.id })}
          inputTestId="filter-sku-input"
          wrapTestId="filter-sku"
        />
      </div>

      <div className="filter-item">
        <span className="filter-label">使用场景</span>
        <select
          className="select"
          aria-label="使用场景筛选"
          data-testid="filter-scene"
          value={filters.sceneId}
          onChange={(event) => onChange({ sceneId: event.target.value })}
        >
          <option value="">全部场景</option>
          {sceneOptions.map((scene) => (
            <option key={scene.id} value={scene.id}>
              {scene.label}（{scene.set_count}）
            </option>
          ))}
        </select>
      </div>

      <div className="filter-item">
        <span className="filter-label">当前使用 ASIN</span>
        <select
          className="select"
          aria-label="当前使用 ASIN 筛选"
          data-testid="filter-asin"
          value={asinValue}
          onChange={(event) => {
            const value = event.target.value;
            if (value === "__unassigned__") onChange({ asin: "", asinState: "unassigned" });
            else onChange({ asin: value, asinState: "" });
          }}
        >
          <option value="">全部 ASIN</option>
          {showUnassigned ? (
            <option value="__unassigned__">未关联 ASIN（{options?.unassigned_set_count ?? 0}）</option>
          ) : null}
          {(options?.asins ?? []).map((item) => (
            <option key={item.asin} value={item.asin}>
              {item.asin}（{item.set_count}）
            </option>
          ))}
        </select>
      </div>

      {extra}

      <button type="button" className="btn sm" onClick={onReset} data-testid="filter-reset">
        重置筛选
      </button>
    </div>
  );
}

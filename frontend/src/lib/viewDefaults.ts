/** 视图默认参数（唯一来源 GET/PATCH /settings 的 view_defaults）：普通与 A+ 独立。 */
import type { CSSProperties } from "react";
import type { ViewConfig, ViewDefaults } from "../api/types";

export const DEFAULT_VIEW_DEFAULTS: ViewDefaults = {
  normal: { mode: "columns", columns: 6, target_width_px: 170, min_card_px: 100, gap_px: 12 },
  ap: { mode: "columns", columns: 3, target_width_px: 300, min_card_px: 220, gap_px: 12 },
  view: "grid",
};

export function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

/** 计算网格 CSS（宽高比由图片自身的 aspect-ratio 决定，不在这里处理）。 */
export function gridStyle(config: ViewConfig): CSSProperties {
  const gap = clamp(Number(config.gap_px) || 12, 1, 2000);
  if (config.mode === "auto") {
    const minCard = clamp(Number(config.min_card_px) || 100, 1, 2000);
    return {
      display: "grid",
      gap: `${gap}px`,
      gridTemplateColumns: `repeat(auto-fill, minmax(min(100%, ${minCard}px), 1fr))`,
    };
  }
  const columns = clamp(Math.round(Number(config.columns) || 1), 1, 20);
  return {
    display: "grid",
    gap: `${gap}px`,
    gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
  };
}

/** 用于虚拟化分行的列数估算（auto 模式按容器宽度与最小卡片宽度计算）。 */
export function resolveColumnCount(config: ViewConfig, containerWidth: number): number {
  if (config.mode === "auto") {
    const minCard = clamp(Number(config.min_card_px) || 100, 1, 2000);
    const gap = clamp(Number(config.gap_px) || 12, 1, 2000);
    if (containerWidth <= 0) return 1;
    return Math.max(1, Math.floor((containerWidth + gap) / (minCard + gap)));
  }
  return clamp(Math.round(Number(config.columns) || 1), 1, 20);
}

export function ratioOf(width: number, height: number): number {
  if (!width || !height) return 1;
  return width / height;
}

export function mergedViewDefaults(partial: Partial<ViewDefaults> | undefined): ViewDefaults {
  return {
    normal: { ...DEFAULT_VIEW_DEFAULTS.normal, ...(partial?.normal ?? {}) },
    ap: { ...DEFAULT_VIEW_DEFAULTS.ap, ...(partial?.ap ?? {}) },
    view: partial?.view ?? DEFAULT_VIEW_DEFAULTS.view,
  };
}

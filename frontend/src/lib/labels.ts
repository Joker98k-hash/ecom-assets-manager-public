/** 中文标签与格式化工具（界面统一文案）。 */
import type { AssetStatus, ItemType } from "../api/types";

export const ITEM_TYPE_LABELS: Record<ItemType, string> = {
  main: "主图",
  extra: "配图",
  other: "其他",
  ap: "A+",
};

export const ITEM_TYPE_ORDER: ItemType[] = ["main", "extra", "other"];

export const ASSET_STATUS_LABELS: Record<string, string> = {
  unclassified: "未归类",
  library: "素材库",
  reference: "参考图",
  trash: "回收站",
};

export const ENTITY_TYPE_LABELS: Record<string, string> = {
  asset: "素材",
  item: "组内图片",
  ap_module: "A+ 模块",
};

export function formatBytes(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatDimensions(width: number, height: number): string {
  return `${width || "?"} × ${height || "?"}`;
}

export function formatTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false });
}

export function statusLabel(status: AssetStatus | string): string {
  return ASSET_STATUS_LABELS[status] ?? status;
}

export function isTerminalJobStatus(status: string): boolean {
  return ["succeeded", "failed", "partial", "interrupted"].includes(status);
}

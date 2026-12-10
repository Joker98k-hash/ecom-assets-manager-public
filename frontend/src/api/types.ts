/** 后端统一响应契约对应的 TypeScript 类型（见 backend/app/api/envelope.py 与 v1/*.py）。 */

export interface Page<T> {
  items: T[];
  total: number;
  offset: number;
  limit: number;
}

export interface Product {
  id: string;
  sku_code: string;
  product_name: string;
  category_id: string;
  category_name: string | null;
  spec: string;
  note: string;
  cover_asset_id: string | null;
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface Category {
  id: string;
  name: string;
  sort_order: number;
  product_count: number;
}

export type ImportAction = "insert" | "update" | "unchanged" | "skip" | "conflict" | "error";

export interface ImportIssue {
  code: string;
  message: string;
  severity: "error" | "warning";
}

export interface ImportRow {
  row_no: number;
  sku_code: string | null;
  matched_sku_id: string | null;
  expected_revision: number | null;
  action: ImportAction;
  raw: Record<string, string>;
  before: Record<string, string> | null;
  after: Record<string, string> | null;
  issues: ImportIssue[];
  errors: ImportIssue[];
  warnings: ImportIssue[];
}

export interface ImportCounts {
  insert: number;
  update: number;
  unchanged: number;
  skip: number;
  conflict: number;
  error: number;
  total: number;
  warnings?: number;
  committed_created?: number;
  committed_updated?: number;
}

export type ImportMode = "insert_only" | "upsert";

export interface ImportBatch {
  id: string;
  source_kind: string;
  source_name: string;
  mode: ImportMode;
  status: string;
  counts: ImportCounts;
  mapping: {
    columns?: Record<string, number | string>;
    has_header?: boolean;
    header_row?: number | null;
  };
  created_at: string;
  expires_at: string;
  committed_at: string | null;
  rows: ImportRow[];
  rows_total: number;
}

export interface CommitResult {
  batch_id: string;
  already_committed: boolean;
  created: number;
  updated: number;
  skipped: number;
  errors: { row_no: number; code: string }[];
  counts: ImportCounts;
  committed_at: string;
}

export interface SessionMe {
  actor: string;
  channel: string;
  via: string;
}

export interface HealthInfo {
  status: "ok" | "degraded" | string;
  version?: string;
  db: string;
  auth?: string;
}

export interface SessionExchange {
  csrf_token: string;
  expires_in: number;
}

// ---------------------------------------------------------------- A06/A07 素材与素材组

export type ItemType = "main" | "extra" | "other" | "ap";
export type AssetStatus = "unclassified" | "library" | "reference" | "trash";

export interface Tag {
  id: string;
  name: string;
  color: string | null;
  asset_count: number;
  created_at: string;
  updated_at: string;
}

export interface AssetTagRef {
  id: string;
  name: string;
  color: string | null;
}

export interface AssetUsageItem {
  item_id: string;
  image_set_id: string;
  type: ItemType;
  title: string;
  sort_order: number | null;
  module_id: string | null;
  device: string | null;
  scene_id: string;
  scene_name: string;
  sku_id: string;
  sku_code: string;
  product_name: string;
  asins: string[];
}

export interface AssetUsage {
  in_use: boolean;
  image_set_items: AssetUsageItem[];
  cover_products: { sku_id: string; sku_code: string; product_name: string }[];
  counts: { image_set_items: number; cover_products: number };
}

export interface Asset {
  id: string;
  original_name: string;
  content_hash?: string;
  storage_key?: string;
  mime_type: string;
  byte_size: number;
  original_width: number;
  original_height: number;
  display_width: number;
  display_height: number;
  aspect_ratio: number | null;
  thumbnail_state: "ready" | "pending" | "failed" | string;
  status: AssetStatus | string;
  deleted_at: string | null;
  revision: number;
  created_at: string;
  updated_at: string;
  aliases: string[];
  tags: AssetTagRef[];
  thumbnail_url?: string;
  file_url?: string;
  usage?: AssetUsage;
}

export interface AssetSummary {
  id: string;
  original_name: string;
  mime_type: string;
  original_width: number;
  original_height: number;
  display_width: number;
  display_height: number;
  byte_size: number;
  thumbnail_state: string;
  status: string;
  content_hash: string;
  revision: number;
}

export interface SetItem {
  id: string;
  image_set_id: string;
  asset_id: string;
  type: ItemType;
  title: string;
  sort_order: number | null;
  module_id: string | null;
  device: string | null;
  removed_at: string | null;
  created_at: string;
  updated_at: string;
  asset: AssetSummary;
}

export interface ApModule {
  id: string;
  image_set_id: string;
  title: string;
  sort_order: number;
  pc: SetItem | null;
  mobile: SetItem | null;
  missing_devices: string[];
  created_at: string;
  updated_at: string;
}

export interface ImageSetSummary {
  id: string;
  scene_id: string;
  scene_name: string;
  sku_id: string;
  sku_code: string;
  product_name: string;
  category_id: string | null;
  category_name: string | null;
  optional_label: string | null;
  asins: string[];
  is_unassigned: boolean;
  item_counts: { main: number; extra: number; other: number; ap: number };
  ap_module_count: number;
  ap_complete_module_count?: number;
  ap_missing_module_count?: number;
  ap_devices: string[];
  cover_asset_id: string | null;
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface ImageSetDetail {
  id: string;
  scene: { id: string; name: string; note: string | null };
  product: {
    id: string;
    sku_code: string;
    product_name: string;
    category_id: string | null;
    category_name: string | null;
  };
  optional_label: string | null;
  asins: string[];
  revision: number;
  normal_items: SetItem[];
  ap_modules: ApModule[];
  counts: { main: number; extra: number; other: number; ap: number };
  created_at: string;
  updated_at: string;
}

export interface FilterOptions {
  categories: { id: string; name: string; product_count: number }[];
  scenes: {
    id: string;
    name: string;
    sku_id: string;
    sku_code: string;
    product_name: string;
    set_count: number;
  }[];
  asins: { asin: string; set_count: number }[];
  unassigned_set_count: number;
}

export interface ViewConfig {
  mode: "columns" | "auto";
  columns: number;
  target_width_px: number;
  min_card_px: number;
  gap_px: number;
}

export interface ViewDefaults {
  normal: ViewConfig;
  ap: ViewConfig;
  view: string;
}

export interface SettingsData {
  view_defaults: ViewDefaults;
  settings: Record<string, unknown>;
}

export interface Scene {
  id: string;
  sku_id: string;
  name: string;
  note: string | null;
  sort_order: number;
  set_count: number;
  created_at: string;
  updated_at: string;
}

export interface TrashEntry {
  id: string | null;
  entity_type: "asset" | "item" | "ap_module";
  entity_id: string;
  removed_at: string | null;
  restored_at: string | null;
  snapshot: Record<string, unknown>;
  context: Record<string, unknown>;
}

export interface Job {
  id: string;
  kind: string;
  status: "queued" | "running" | "succeeded" | "failed" | "partial" | "interrupted" | string;
  source_id: string | null;
  progress: { percent?: number; stage?: string; [key: string]: unknown };
  result: Record<string, unknown> | null;
  error_code: string | null;
  attempts: number;
  available_at: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  request_id: string | null;
}

export interface OperationConflict {
  code: string;
  message: string;
  severity?: "error" | "warning" | string;
  asins?: string[];
  asset_ids?: string[];
  [key: string]: unknown;
}

export interface OperationPreview {
  plan_id: string;
  operation: string;
  expires_at: string;
  can_apply: boolean;
  changes: number;
  affected_asins: string[];
  other_asins_unchanged: string[];
  conflicts: OperationConflict[];
  split_required?: boolean;
  before?: Record<string, unknown> | null;
  after?: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface OperationCommit {
  plan_id: string;
  operation: string;
  status: string;
  result: Record<string, unknown>;
}

export interface ExportSetSummary {
  set_id: string;
  sku_code: string;
  scene_name: string;
  target_asin: string | null;
  current_asins: string[];
  file_count: number;
  files: { asset_id: string; type: string; member_path: string; original_name: string; sha256: string }[];
}

export interface ExportPreview {
  plan_id: string;
  can_apply: boolean;
  changes: number;
  sets: ExportSetSummary[];
  conflicts: OperationConflict[];
  expires_at: string;
  affected_asins: string[];
  other_asins_unchanged: string[];
}

export interface MaintenanceCheck {
  checked_at: string;
  ok: boolean;
  issues: { code: string; detail?: string; count?: number; sample?: string[] }[];
  schema_revision: string | null;
  assets_total: number;
  assets_missing_files: number;
  assets_total_bytes: number;
  orphan_files: number;
  db_size_bytes: number;
}

export interface SourceItem {
  id: string;
  name: string;
  provider: string;
  enabled: boolean;
  connection_status: string | null;
  revision: number;
  [key: string]: unknown;
}


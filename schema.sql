-- Ecom Asset Manager / V1.5 implementation baseline.
-- NEW empty database only. Production schema changes MUST be Alembic migrations.
-- No real SKUs, ASINs, images, credentials or app secrets are seeded.
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;
BEGIN;
CREATE TABLE categories (
  id TEXT PRIMARY KEY NOT NULL,
  name TEXT NOT NULL CHECK(length(trim(name)) > 0),
  name_key TEXT NOT NULL UNIQUE,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE assets (
  id TEXT PRIMARY KEY NOT NULL,
  original_name TEXT NOT NULL,
  content_hash TEXT NOT NULL UNIQUE CHECK(length(content_hash) = 64 AND content_hash NOT GLOB '*[^0-9a-f]*'),
  storage_key TEXT NOT NULL UNIQUE,
  mime_type TEXT NOT NULL,
  original_width INTEGER NOT NULL CHECK(original_width > 0),
  original_height INTEGER NOT NULL CHECK(original_height > 0),
  display_width INTEGER NOT NULL CHECK(display_width > 0),
  display_height INTEGER NOT NULL CHECK(display_height > 0),
  byte_size INTEGER NOT NULL CHECK(byte_size > 0),
  thumbnail_key TEXT,
  thumbnail_state TEXT NOT NULL DEFAULT 'pending' CHECK(thumbnail_state IN ('pending','ready','failed')),
  status TEXT NOT NULL DEFAULT 'unclassified' CHECK(status IN ('unclassified','library','reference','trash')),
  deleted_at TEXT,
  revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CHECK((status = 'trash') = (deleted_at IS NOT NULL))
);
CREATE TABLE asset_aliases (
  asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  file_name TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(asset_id,file_name)
);
-- ONE row per SKU. product_name is an attribute, not a parent/group.
CREATE TABLE products (
  id TEXT PRIMARY KEY NOT NULL,
  category_id TEXT NOT NULL REFERENCES categories(id) ON DELETE RESTRICT,
  sku_code TEXT NOT NULL COLLATE BINARY UNIQUE CHECK(length(trim(sku_code)) > 0 AND sku_code = trim(sku_code)),
  product_name TEXT NOT NULL CHECK(length(trim(product_name)) > 0),
  spec TEXT NOT NULL DEFAULT '',
  cover_asset_id TEXT REFERENCES assets(id) ON DELETE RESTRICT,
  note TEXT NOT NULL DEFAULT '',
  revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE scenes (
  id TEXT PRIMARY KEY NOT NULL,
  sku_id TEXT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
  name TEXT NOT NULL CHECK(length(trim(name)) > 0),
  name_key TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(sku_id,name_key)
);
CREATE TABLE image_sets (
  id TEXT PRIMARY KEY NOT NULL,
  scene_id TEXT NOT NULL REFERENCES scenes(id) ON DELETE RESTRICT,
  optional_label TEXT,
  revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(id,scene_id)
);
-- One ASIN may point at one current set in the same SKU/scene.
-- One set may have zero or many ASINs. Only Amazon US. No listing table, version or launch state.
CREATE TABLE image_set_asins (
  id TEXT PRIMARY KEY NOT NULL,
  image_set_id TEXT NOT NULL,
  scene_id TEXT NOT NULL,
  asin TEXT NOT NULL CHECK(length(asin) = 10 AND asin NOT GLOB '*[^A-Z0-9]*'),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(image_set_id,scene_id) REFERENCES image_sets(id,scene_id) ON DELETE RESTRICT,
  UNIQUE(scene_id,asin)
);
-- A+ module order is independent of ordinary-image order.
CREATE TABLE ap_modules (
  id TEXT PRIMARY KEY NOT NULL,
  image_set_id TEXT NOT NULL REFERENCES image_sets(id) ON DELETE RESTRICT,
  title TEXT NOT NULL,
  sort_order INTEGER NOT NULL CHECK(sort_order >= 0),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  removed_at TEXT,
  UNIQUE(id,image_set_id)
);
CREATE UNIQUE INDEX uq_active_ap_module_order ON ap_modules(image_set_id,sort_order) WHERE removed_at IS NULL;
CREATE TABLE image_set_items (
  id TEXT PRIMARY KEY NOT NULL,
  image_set_id TEXT NOT NULL REFERENCES image_sets(id) ON DELETE RESTRICT,
  asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE RESTRICT,
  type TEXT NOT NULL CHECK(type IN ('main','extra','ap','other')),
  title TEXT NOT NULL DEFAULT '',
  sort_order INTEGER,
  module_id TEXT,
  device TEXT CHECK(device IN ('pc','mobile')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  removed_at TEXT,
  FOREIGN KEY(module_id,image_set_id) REFERENCES ap_modules(id,image_set_id) ON DELETE RESTRICT,
  CHECK((type = 'ap' AND module_id IS NOT NULL AND device IS NOT NULL AND sort_order IS NULL)
      OR (type <> 'ap' AND module_id IS NULL AND device IS NULL AND sort_order IS NOT NULL AND sort_order >= 0))
);
CREATE UNIQUE INDEX uq_active_normal_order ON image_set_items(image_set_id,type,sort_order)
  WHERE removed_at IS NULL AND type <> 'ap';
CREATE UNIQUE INDEX uq_active_ap_device ON image_set_items(module_id,device)
  WHERE removed_at IS NULL AND type = 'ap';
CREATE TABLE tags (
  id TEXT PRIMARY KEY NOT NULL,
  name TEXT NOT NULL CHECK(length(trim(name)) > 0),
  name_key TEXT NOT NULL UNIQUE,
  color TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE asset_tags (
  asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  tag_id TEXT NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  PRIMARY KEY(asset_id,tag_id)
);
CREATE TABLE trash_entries (
  id TEXT PRIMARY KEY NOT NULL,
  entity_type TEXT NOT NULL CHECK(entity_type IN ('asset','item','ap_module')),
  entity_id TEXT NOT NULL,
  snapshot_json TEXT NOT NULL,
  removed_at TEXT NOT NULL,
  restored_at TEXT
);
CREATE UNIQUE INDEX uq_open_trash ON trash_entries(entity_type,entity_id) WHERE restored_at IS NULL;

-- Shared import engine. Preview is durable; commit validates revisions and the saved plan.
CREATE TABLE import_batches (
  id TEXT PRIMARY KEY NOT NULL,
  source_kind TEXT NOT NULL CHECK(source_kind IN ('file','clipboard','table_edit','wps')),
  source_name TEXT NOT NULL,
  mode TEXT NOT NULL CHECK(mode IN ('insert_only','upsert')),
  status TEXT NOT NULL CHECK(status IN ('previewing','ready','committed','failed','cancelled','expired')),
  mapping_json TEXT NOT NULL DEFAULT '{}',
  counts_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  expires_at TEXT,
  committed_at TEXT
);
CREATE TABLE import_batch_rows (
  id TEXT PRIMARY KEY NOT NULL,
  batch_id TEXT NOT NULL REFERENCES import_batches(id) ON DELETE CASCADE,
  row_no INTEGER NOT NULL,
  external_record_key TEXT,
  sku_code TEXT,
  matched_sku_id TEXT REFERENCES products(id) ON DELETE RESTRICT,
  expected_revision INTEGER,
  raw_json TEXT NOT NULL,
  before_json TEXT,
  after_json TEXT,
  action TEXT NOT NULL CHECK(action IN ('insert','update','unchanged','skip','conflict','error')),
  errors_json TEXT NOT NULL DEFAULT '[]',
  UNIQUE(batch_id,row_no)
);

CREATE TABLE data_sources (
  id TEXT PRIMARY KEY NOT NULL,
  name TEXT NOT NULL,
  provider TEXT NOT NULL CHECK(provider IN ('wps_sheet','wps_dbsheet','wps_airsheet')),
  file_ref TEXT NOT NULL,
  sheet_ref TEXT NOT NULL,
  view_ref TEXT,
  credential_ref TEXT, -- opaque OS keyring handle only
  enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
  config_json TEXT NOT NULL DEFAULT '{}',
  schedule_kind TEXT NOT NULL DEFAULT 'manual' CHECK(schedule_kind IN ('manual','interval','daily')),
  interval_seconds INTEGER,
  local_daily_time TEXT,
  timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
  next_run_at TEXT,
  last_success_at TEXT,
  last_attempt_at TEXT,
  connection_status TEXT NOT NULL DEFAULT 'unverified' CHECK(connection_status IN ('unverified','ready','reauth_required','error','paused')),
  revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CHECK((schedule_kind='manual') OR (schedule_kind='interval' AND interval_seconds>=900)
    OR (schedule_kind='daily' AND local_daily_time IS NOT NULL))
);
CREATE TABLE source_field_mappings (
  id TEXT PRIMARY KEY NOT NULL,
  source_id TEXT NOT NULL REFERENCES data_sources(id) ON DELETE RESTRICT,
  external_field_ref TEXT NOT NULL,
  target_field TEXT NOT NULL CHECK(target_field IN ('category','product_name','sku_code','spec','note')),
  update_policy TEXT NOT NULL CHECK(update_policy IN ('insert_only','sync','local_only')),
  priority INTEGER NOT NULL DEFAULT 0,
  allow_empty INTEGER NOT NULL DEFAULT 0 CHECK(allow_empty IN (0,1)),
  UNIQUE(source_id,target_field)
);
CREATE TABLE source_records (
  source_id TEXT NOT NULL REFERENCES data_sources(id) ON DELETE RESTRICT,
  external_record_key TEXT NOT NULL,
  sku_id TEXT REFERENCES products(id) ON DELETE RESTRICT,
  last_sku_code TEXT,
  last_success_snapshot_json TEXT NOT NULL DEFAULT '{}',
  content_hash TEXT,
  last_seen_at TEXT,
  visibility TEXT NOT NULL DEFAULT 'seen' CHECK(visibility IN ('seen','not_seen','unknown')),
  PRIMARY KEY(source_id,external_record_key)
);
CREATE TABLE jobs (
  id TEXT PRIMARY KEY NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('sync','export','thumbnail','backup','import_preview')),
  source_id TEXT REFERENCES data_sources(id) ON DELETE RESTRICT,
  status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','partial','failed','cancelled','interrupted')),
  request_id TEXT,
  payload_json TEXT NOT NULL DEFAULT '{}',
  progress_json TEXT NOT NULL DEFAULT '{}',
  result_json TEXT,
  error_code TEXT,
  available_at TEXT NOT NULL,
  lease_until TEXT,
  worker_id TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT
);
CREATE UNIQUE INDEX uq_active_sync_source ON jobs(source_id)
  WHERE kind='sync' AND status IN ('queued','running') AND source_id IS NOT NULL;
CREATE TABLE sync_runs (
  job_id TEXT PRIMARY KEY NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
  source_id TEXT NOT NULL REFERENCES data_sources(id) ON DELETE RESTRICT,
  trigger_kind TEXT NOT NULL CHECK(trigger_kind IN ('manual','scheduled')),
  mode TEXT NOT NULL CHECK(mode IN ('preview','apply')),
  import_batch_id TEXT REFERENCES import_batches(id) ON DELETE RESTRICT,
  snapshot_complete INTEGER NOT NULL DEFAULT 0 CHECK(snapshot_complete IN (0,1)),
  counts_json TEXT NOT NULL DEFAULT '{}',
  error_summary TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE sync_conflicts (
  id TEXT PRIMARY KEY NOT NULL,
  sync_job_id TEXT NOT NULL REFERENCES sync_runs(job_id) ON DELETE RESTRICT,
  external_record_key TEXT,
  sku_id TEXT REFERENCES products(id) ON DELETE RESTRICT,
  field_name TEXT,
  base_json TEXT,
  local_json TEXT,
  external_json TEXT,
  reason TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','resolved','ignored')),
  resolution_json TEXT,
  created_at TEXT NOT NULL,
  resolved_at TEXT
);
CREATE TABLE operation_plans (
  id TEXT PRIMARY KEY NOT NULL,
  actor TEXT NOT NULL,
  operation TEXT NOT NULL,
  target_json TEXT NOT NULL,
  preconditions_json TEXT NOT NULL,
  summary_json TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('ready','applied','expired','cancelled')),
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  result_json TEXT
);
CREATE TABLE idempotency_keys (
  actor TEXT NOT NULL,
  operation TEXT NOT NULL,
  request_key TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  response_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(actor,operation,request_key)
);
CREATE TABLE audit_log (
  id TEXT PRIMARY KEY NOT NULL,
  actor TEXT NOT NULL,
  channel TEXT NOT NULL CHECK(channel IN ('web','cli','mcp','scheduler','admin')),
  request_id TEXT NOT NULL,
  operation TEXT NOT NULL,
  target_json TEXT NOT NULL,
  change_summary_json TEXT NOT NULL,
  outcome TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE settings (
  key TEXT PRIMARY KEY NOT NULL,
  value_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX ix_products_category ON products(category_id,sku_code);
CREATE INDEX ix_products_name ON products(product_name);
CREATE INDEX ix_scenes_sku ON scenes(sku_id,name_key);
CREATE INDEX ix_sets_scene ON image_sets(scene_id);
CREATE INDEX ix_asins_asin ON image_set_asins(asin,image_set_id);
CREATE INDEX ix_asins_set ON image_set_asins(image_set_id);
CREATE INDEX ix_items_asset_active ON image_set_items(asset_id,image_set_id) WHERE removed_at IS NULL;
CREATE INDEX ix_items_set_active ON image_set_items(image_set_id,type) WHERE removed_at IS NULL;
CREATE INDEX ix_modules_set_active ON ap_modules(image_set_id,sort_order) WHERE removed_at IS NULL;
CREATE INDEX ix_assets_status_created ON assets(status,created_at,id);
CREATE INDEX ix_asset_tags_tag ON asset_tags(tag_id,asset_id);
CREATE INDEX ix_jobs_status_available ON jobs(status,available_at);
CREATE INDEX ix_sources_schedule ON data_sources(enabled,next_run_at);
CREATE INDEX ix_conflicts_status ON sync_conflicts(status,created_at);
CREATE INDEX ix_audit_time ON audit_log(created_at);

-- Protect active references from being hidden by a trash transition.
CREATE TRIGGER guard_asset_trash BEFORE UPDATE OF status ON assets
WHEN NEW.status='trash' AND OLD.status<>'trash'
 AND (EXISTS(SELECT 1 FROM image_set_items WHERE asset_id=NEW.id AND removed_at IS NULL)
   OR EXISTS(SELECT 1 FROM products WHERE cover_asset_id=NEW.id))
BEGIN SELECT RAISE(ABORT,'ASSET_IN_USE'); END;
CREATE TRIGGER guard_item_insert BEFORE INSERT ON image_set_items
WHEN NEW.removed_at IS NULL
 AND (EXISTS(SELECT 1 FROM assets WHERE id=NEW.asset_id AND status='trash')
   OR EXISTS(SELECT 1 FROM ap_modules WHERE id=NEW.module_id AND removed_at IS NOT NULL))
BEGIN SELECT RAISE(ABORT,'TARGET_TRASHED'); END;
CREATE TRIGGER guard_item_update BEFORE UPDATE OF asset_id,module_id,removed_at ON image_set_items
WHEN NEW.removed_at IS NULL
 AND (EXISTS(SELECT 1 FROM assets WHERE id=NEW.asset_id AND status='trash')
   OR EXISTS(SELECT 1 FROM ap_modules WHERE id=NEW.module_id AND removed_at IS NOT NULL))
BEGIN SELECT RAISE(ABORT,'TARGET_TRASHED'); END;
CREATE TRIGGER guard_module_remove BEFORE UPDATE OF removed_at ON ap_modules
WHEN NEW.removed_at IS NOT NULL
 AND EXISTS(SELECT 1 FROM image_set_items WHERE module_id=NEW.id AND removed_at IS NULL)
BEGIN SELECT RAISE(ABORT,'MODULE_IN_USE'); END;
CREATE TRIGGER guard_cover_insert BEFORE INSERT ON products
WHEN EXISTS(SELECT 1 FROM assets WHERE id=NEW.cover_asset_id AND status='trash')
BEGIN SELECT RAISE(ABORT,'TARGET_TRASHED'); END;
CREATE TRIGGER guard_cover_update BEFORE UPDATE OF cover_asset_id ON products
WHEN EXISTS(SELECT 1 FROM assets WHERE id=NEW.cover_asset_id AND status='trash')
BEGIN SELECT RAISE(ABORT,'TARGET_TRASHED'); END;
COMMIT;

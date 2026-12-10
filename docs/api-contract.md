# API 契约（v1）

- Base：`/api/v1`；JSON UTF-8；成功 `{"ok":true,"data":...,"request_id":...}`，失败 `{"ok":false,"error":{"code","message","details"},"request_id":...}`。
- 认证：`Authorization: Bearer <owner token>`（CLI）或浏览器会话 cookie + `X-CSRF-Token`。
- 列表：`limit` 默认 50、上限 100，`offset` 默认 0；返回 `items,total,offset,limit`，稳定排序。
- 相对路径省略 `/api/v1` 前缀。本文件由各任务追加自己的章节，不覆盖其他任务内容。

## 素材（A04：上传/去重/缩略图/引用保护）

### POST /assets/uploads

multipart 字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `files` | file[] | 必填，多文件；单批上限 `settings.max_batch_files`（默认 200） |
| `initial_status` | string | 可选：`unclassified`（默认）\| `library` \| `reference` |
| `tags` | string[] | 可选，可重复字段或逗号分隔；名称去重、大小写不敏感识别已有标签 |

单文件上限 `settings.max_upload_bytes`（默认 100 MiB）；只接受真实格式 JPEG/PNG/WebP（Pillow 探测，不信任扩展名/Content-Type）；像素上限 `settings.max_image_pixels`（默认 100 MP）。

处理语义：流式分块计算 SHA-256 → staging 临时文件 → 校验通过后原子落盘到内容寻址路径 → DB 事务；同 hash 已存在时复用资产并追加原文件名别名；同 hash 在回收站时返回 `restore_required=true`，不重复存储。上传后同步尝试生成缩略图，失败置 `thumbnail_state=failed` 并创建 `thumbnail` job 由后台 runner 重试。

响应 `data`：

```json
{
  "items": [
    {
      "asset_id": "uuid",
      "reused": false,
      "trash": false,
      "restore_required": false,
      "alias_added": true,
      "file_name": "a.png",
      "status": "library",
      "thumbnail": {"state": "ready", "thumbnail_key": "thumbnails/ab/<sha>-thumb-v1.webp"}
    }
  ],
  "asset_ids": ["uuid"],
  "reused": [{"asset_id": "uuid", "file_name": "b.png", "trash": false, "restore_required": false, "alias_added": true}],
  "failed": [{"file_name": "bad.gif", "code": "UNSUPPORTED_MEDIA", "message": "...", "details": {}}],
  "thumbnail": {"ready": 1, "failed": 0, "pending": 0},
  "total": 2, "succeeded": 1, "reused_count": 1, "failed_count": 1
}
```

单文件失败不阻断同批其他文件；HTTP 200 且通过 `failed[].code` 表达。可识别错误码：`FILE_TOO_LARGE`、`INVALID_IMAGE`、`UNSUPPORTED_MEDIA`、`IMAGE_TOO_MANY_PIXELS`、`EMPTY_FILE`、`TOO_MANY_FILES`、`INVALID_STATUS`。

### GET /assets

查询参数：`category_id`、`sku_id`、`scene`（场景 ID 或名称）、`asin`、`asin_state=has|none`、`q`（原文件名/别名/标签）、`tag_ids`（重复或逗号分隔）、`tag_mode=any|all|none`、`status=unclassified|library|reference|trash`（缺省不含回收站）、`type=main|extra|ap|other`、`offset`、`limit`。均为可选组合条件，不强制级联。

返回去重资产（每资产一行）及使用信息：`id, original_name, content_hash, storage_key, mime_type, byte_size, original_width/height, display_width/height, aspect_ratio, thumbnail_state, status, revision, created_at, updated_at, aliases[], tags[], usage{in_use,image_set_items[],cover_products[],counts}`。

### GET /assets/{id}

元数据、原文件名别名、标签、使用上下文（SKU/场景/素材组/ASIN、产品封面）。TRASH 资产仍可查询详情。

### GET /assets/{id}/thumbnail

返回 WebP（最长边 640、不放大、保持 EXIF 显示方向与比例）。未就绪时 HTTP 409，`error.code=THUMBNAIL_NOT_READY`，`details.state` 为 `pending|failed|missing`。

### GET /assets/{id}/file

返回原图字节（媒体类型为资产真实 MIME）。`storage_key` 必须解析在 data root 的 `originals/` 内，路径穿越/绝对路径返回 HTTP 400 `INVALID_STORAGE_PATH`，文件缺失返回 404 `ASSET_FILE_NOT_FOUND`。

### POST /assets/{id}/trash

引用保护：被活跃 `image_set_items` 或 `products.cover_asset_id` 引用时返回 HTTP 409 `ASSET_IN_USE`（`details.counts` 与使用明细），DB 触发器同步兜底。允许软删时写 `trash_entries` 快照并把 `assets.status` 置 `trash`、写 `deleted_at`、递增 `revision`。支持可选 `Idempotency-Key`。

### POST /assets/{id}/restore

从回收站恢复为快照中的原状态（无快照回退 `unclassified`），清除 `deleted_at`、标记 `trash_entries.restored_at`，并尝试重建缩略图。支持可选 `Idempotency-Key`。

### DELETE /assets/{id}

P0 不提供永久删除：始终返回 HTTP 409 `PERMANENT_DELETE_FORBIDDEN`，原图文件不删除；软删请用 `POST /assets/{id}/trash`。

### 存储布局

- 原图：`originals/<sha[:2]>/<sha256>.<jpg|png|webp>`（内容寻址、不可变，不覆盖异内容；staging → `os.replace` 原子落盘）。
- 缩略图：`thumbnails/<sha[:2]>/<sha256>-thumb-v1.webp`。
- 上传 staging：`tmp/upload-*.part`，成功/失败均清理；缩略图重试 job kind=`thumbnail`，payload=`{"asset_id": "..."}`。

## 数据源（A09：WPS 只读同步/差异/冲突/调度）

> 真实 WPS 授权当前不可得（A01/A09 blocked，T16/T17/T18/T24 未通过）；以下契约是已实现的真实 HTTP 适配器 + 测试用 `httpx.MockTransport` 验证的工程契约，不代表真实 WPS 已验收。详见 `docs/wps-probe.md`。

认证：全部接口需要 owner token（Bearer 或浏览器会话 + CSRF）。响应 `data` 中**永远不包含** access_token / refresh_token / client_secret；`credential_ref` 只是不透明引用（`keyring:<service>/<username>` 或 `env:<VAR>`）。config 中若出现 token/secret/password 等键会返回 HTTP 422 `PLAINTEXT_SECRET_REJECTED`。

### 数据源对象

```json
{
  "id": "uuid",
  "name": "新品产品总表",
  "provider": "wps_sheet | wps_dbsheet | wps_airsheet",
  "file_ref": "WPS 文件 ID",
  "sheet_ref": "工作表 ID/名称 或 数据表 ID/名称",
  "view_ref": null,
  "credential_ref": "keyring:ecom-assets/wps-oauth",
  "enabled": true,
  "config": {"header_row": 0, "chunk_rows": 500, "max_rows": 10000},
  "schedule": {
    "kind": "manual | interval | daily",
    "interval_seconds": 900,
    "local_daily_time": "03:00",
    "timezone": "Asia/Shanghai",
    "next_run_at": "2026-12-09T19:00:00.000000Z"
  },
  "connection_status": "unverified | ready | reauth_required | error | paused",
  "last_success_at": "UTC ISO 或 null",
  "last_attempt_at": "UTC ISO 或 null",
  "revision": 1,
  "mappings": [
    {"id": "uuid", "external_field_ref": "SKU", "target_field": "sku_code",
     "update_policy": "insert_only | sync | local_only", "priority": 0, "allow_empty": false}
  ],
  "created_at": "UTC ISO",
  "updated_at": "UTC ISO"
}
```

- 普通表格 `external_field_ref` 为表头文本；多维表格优先为字段 ID（也接受字段名）；`sheet_ref` 支持 ID 或名称；`view_ref` 仅多维表格可选。
- `config` 允许键：`header_row`（0 基，默认 0）、`chunk_rows`（默认 500，1–5000）、`max_rows`（普通表上限，默认 10000）、`max_columns`（默认 52）、`page_size`（多维表，默认 100）、`max_records`（多维表上限，默认 20000）、`kso1_sign`（是否开启 KSO-1 签名，默认 false，需应用开启签名）、`authoritative_fields`（显式字段权威，如 `["product_name"]`）。
- 时间统一 UTC ISO `%Y-%m-%dT%H:%M:%S.%fZ`；`interval_seconds >= 900`；`daily` 必须给 `local_daily_time` 与 IANA 时区。
- 同源活跃唯一由 DB 部分索引 `uq_active_sync_source` 保证（`kind='sync' AND status IN ('queued','running')`）。

### GET /sources

分页列出数据源（不含任何凭证）。`items` 为上述对象；`total/offset/limit`。

### POST /sources

请求体：除 `id/revision/created_at/updated_at/connection_status` 外均可传（`mappings`/`schedule`/`config` 可选）。成功 HTTP 201 返回数据源对象。字段校验失败 422；`credential_ref` 非法 422 `INVALID_CREDENTIAL_REF`；计划非法 422 `INVALID_SCHEDULE/INVALID_INTERVAL/INVALID_DAILY_TIME/INVALID_TIMEZONE`。

### GET /sources/{id}

返回单个数据源对象；不存在 404 `SOURCE_NOT_FOUND`。

### PATCH /sources/{id}

必须带 `expected_revision`（技术并发检查，不是业务版本）；可改 `name/file_ref/sheet_ref/view_ref/credential_ref/config/enabled/schedule/mappings`。成功返回新对象并递增 `revision`；过期返回 409 `REVISION_STALE`。停用后 `connection_status=paused` 且 `next_run_at=null`；启用/计划变更会重算 `next_run_at`。

### POST /sources/{id}/test

真实调用适配器读取表头/字段与首批样例（`MockAdapter` 不参与正式路径）。成功返回：

```json
{"source_id":"uuid","source_revision":2,"ok":true,"provider":"wps_sheet",
 "message":"已读取工作表「Sheet1」表头 3 列","connection_status":"ready",
 "schema":{"provider":"wps_sheet","fields":[{"ref":"SKU","name":"SKU","type":"text","index":2,
 "required":false}],"sheet_name":"Sheet1","sheet_id":"1","views":[],"row_count":62,"warnings":[]},
 "sample_rows": 50, "warnings": []}
```

失败按原因返回稳定错误码（见下），同时把 `connection_status` 落库为 `reauth_required`/`error` 后再返回错误。

### GET /sources/{id}/schema

返回 `{"source_id","source_revision","provider","fields":[...],"sheet_name","sheet_id","views","row_count","warnings"}`。字段结构变化（表头改名/字段缺失）返回 409 `WPS_FIELD_STRUCTURE_CHANGED`，不猜测列位置。

### POST /sources/{id}/sync

请求体：`{"mode":"preview"}`（默认）或 `{"mode":"apply"}`。语义：

- `preview`：完整读取 + 映射 + 三方差异 + 生成预览 `ImportBatch`，**不写产品、不写基准快照**；
- `apply`：全部分页成功后在**同一事务**内提交产品写入、冲突与 `source_records` 快照；失败整体回滚并保留上次成功快照。

成功 HTTP 202 返回 `{"job_id","status":"queued","source_id","mode","poll":"/api/v1/jobs/{job_id}"}`。同源已有排队/运行任务返回 409 `SOURCE_SYNC_ACTIVE`（`details.active_job_id` 指向现有任务）。未配置映射或缺少 `sku_code` 映射返回 409 `SOURCE_MAPPING_REQUIRED`。任务结果（`GET /jobs/{id}` → `result`）包含 `counts`、`conflicts` 摘要、`batch_id`、`snapshot_complete`、`warnings`。

三方差异规则（E=外部、L=本地、B=上次接受基准）：`E=L` 无变化；`L=B 且 E 变` 更新同 SKU ID；`E=B 且 L 变` 保留本地；均变且不同 → 冲突；无 B 且不同 → 默认冲突（除非显式字段权威/更高优先级）；空值默认不覆盖；源记录消失默认不删除，仅在完整快照成功后标记 `visibility=not_seen`。两来源冲突按字段 `priority`（数字越大越权威），同级/未知进入冲突列表。

### GET /sources/{id}/conflicts

查询参数：`status`（默认 `open`，可 `resolved`/`ignored`）、`offset`、`limit`。冲突项：

```json
{"id":"uuid","source_id":"uuid","sync_job_id":"uuid","external_record_key":"SKU-001",
 "sku_id":"uuid|null","sku_code":"SKU-001","field_name":"product_name",
 "base":{"value":"旧值"},"local":{"value":"本地值"},"external":{"value":"外部值"},
 "reason":"NO_BASELINE | BOTH_CHANGED | LOCAL_EDITED | SKU_CHANGED | DUPLICATE_EXTERNAL_SKU | ...",
 "status":"open","resolution":null,"created_at":"UTC ISO","resolved_at":null}
```

`GET /sources/conflicts` 为跨来源列表（同结构）。

### POST /sources/conflicts/{id}/resolve

请求体 `{"resolution":"local|external|ignore","expected_revision": 可选}`。`external` 会复核产品 revision（冲突时本地已被改动则 409 `REVISION_STALE`），更新映射字段并写审计 `source.conflict.resolve`；`local` 保留本地并把外部值记为接受基准（之后外部不变不再反复冲突）；`ignore` 标记 `ignored` 同样记录基准。重复处理返回 409 `CONFLICT_ALREADY_RESOLVED`。

### GET /sources/{id}/runs

分页同步历史：`job_id/source_id/trigger_kind/mode/import_batch_id/snapshot_complete/counts/error_summary/created_at/updated_at`，供 CLI/AI 查询任务与差异摘要（配合 `GET /jobs/{id}`）。

### 稳定错误码（sources）

| code | HTTP | 含义 |
|---|---|---|
| `SOURCE_NOT_FOUND` | 404 | 数据源不存在 |
| `SOURCE_MAPPING_REQUIRED` | 409 | 未配置/缺少 `sku_code` 映射 |
| `SOURCE_SYNC_ACTIVE` | 409 | 同源已有活跃同步（DB 唯一索引兜底） |
| `SOURCE_PROVIDER_UNAVAILABLE` | 409 | 智能表格骨架未验证，不能同步 |
| `WPS_REAUTH_REQUIRED` | 409 | token 失效且刷新失败，需重新授权 |
| `WPS_CREDENTIAL_MISSING` | 409 | 未配置 credential_ref 或安全存储读不到凭证 |
| `WPS_FORBIDDEN` | 403 | 权限不足（不绕过、不重试） |
| `WPS_RATE_LIMITED` | 503 | 429 有界重试耗尽 |
| `WPS_UPSTREAM_ERROR` | 503 | 5xx/网络错误有界重试耗尽 |
| `WPS_REQUEST_FAILED` | 502 | 其他上游错误（消息已脱敏） |
| `WPS_INVALID_RESPONSE` | 502 | 响应结构不符合官方契约 |
| `WPS_DUPLICATE_PAGE_TOKEN` | 502 | 分页游标重复（防死循环） |
| `WPS_FIELD_STRUCTURE_CHANGED` | 409 | 字段/表头结构变化，需重新映射 |
| `WPS_VIEW_NOT_FOUND` | 409 | 多维表视图不存在/失效 |
| `WPS_ROW_LIMIT_EXCEEDED` | 409 | 超过 max_rows/max_records，为避免不完整快照中止 |
| `WPS_AIRSHEET_UNAVAILABLE` | 503 | 智能表格适配器仅骨架 |
| `MOCK_ADAPTER_FORBIDDEN` | 422 | Mock 适配器禁止用于真实同步 |
| `PLAINTEXT_SECRET_REJECTED` | 422 | config/DB 不允许明文凭证 |

### sync 作业处理器

- 注册路径：`backend.app.domain.sources.jobs`（模块导入即 `register_handler('sync', handle_sync)`）。
- 建议 `backend/app/worker/handlers.py` 增加显式导入：`from backend.app.domain.sources import jobs as _sources_jobs  # noqa: F401`（当前 app 经 API 包导入也会注册）。
- payload：`{"source_id","mode":"preview|apply","trigger_kind":"manual|scheduled","actor","channel"}`；`JobContext` 提供 `settings/database/payload/progress`。
- apply 复用统一导入引擎（`domain/imports.build_batch/commit_batch`，`source_kind='wps'`），失败写入 `sync_runs.error_summary` 并把 job 置 failed。

### 调度

`worker/runner.Scheduler.tick()` 每 30s 调用 `backend.app.domain.sources.scheduler.enqueue_due_sources(session, settings)`：选择 `enabled=1`、`schedule_kind != manual` 且 `next_run_at <= now` 的来源，创建 `sync` job（`trigger_kind=scheduled, mode=apply`），随后以当前时间重算 `next_run_at`（停机恢复只补一次，不堆积历史）；同源活跃由唯一索引防重。



## 补充：产品资料 / 场景 / 素材组 / ASIN / 标签 / 回收站 / 导出 / 维护（A03/A05/A07/A08/A10）

### 通用约定（跨模块）

- 认证：`Authorization: Bearer <owner token>` 或浏览器会话 cookie + `X-CSRF-Token`；写操作可带 `Idempotency-Key`（8–128 字符）。
- 写操作统一：`POST /operations/preview`（body `{"operation": "...", "payload": {...}}`）返回 `plan_id, can_apply, changes, affected_asins, other_asins_unchanged, conflicts[], expires_at`；
  `POST /operations/{plan_id}/commit`（body `{"confirm": true}`）复核 revision 后原子提交；计划 15 分钟过期（`PLAN_EXPIRED`），过期/冲突/模式不符返回 409。
- revision 只是技术并发检查，不是素材版本业务；`expected_revisions` 可随 payload 传入。
- `asin_state` 规范值：`assigned` / `unassigned`（`/assets` 兼容旧值 `has`/`none`）。
- 分页：`limit` 默认 50、上限 100；`offset` 默认 0。

### 产品资料（A03）

| 方法/路径 | 说明 |
|---|---|
| `GET /products?category_id=&q=&offset=&limit=` | SKU 精确匹配优先，其次 SKU 前缀/包含与产品名包含；返回 `id,sku_code,product_name,category_id,category_name,spec,note,cover_asset_id,revision,...` |
| `GET /products/{sku_id}` | 产品详情 + `scenes[]` + `stats{scenes,image_sets,assets,asins}` |
| `PATCH /products/{sku_id}` | 字段更新（`expected_revision` 可选）；改号必须走 `product.rename_sku` 预演 |
| `GET /categories?q=` | 品类与 `product_count` |
| `GET /scenes?sku_id=&q=` / `POST /scenes` | 场景候选/创建；同 SKU 同名场景复用（`reused=true`） |

导入引擎（文件/剪贴板/表格编辑/WPS 共用）：

- `POST /product-imports/preview-file`：multipart `file`、`sheet`、`mapping`(JSON)、`mode=insert_only|upsert`、`has_header`；返回批次与 `counts{insert,update,unchanged,skip,conflict,error,total,warnings}`。
- `POST /product-imports/preview-rows`：`rows[]`（对象或数组）、`mode`、`source_kind=clipboard|table_edit`、`has_header`；对象行支持 `target_sku_id` 锁定稳定 ID。
- `GET /product-imports/{id}?offset=&limit=&action=`：逐行 `action/raw/before/after/issues/errors/warnings`。
- `POST /product-imports/{id}/commit`：`mode` 必须与预览一致，`allow_valid_only`、`confirm`；错误/冲突阻断（`IMPORT_HAS_ERRORS`），重复提交幂等（`already_committed`）。
- `GET /product-imports/{id}/errors.csv`：错误/冲突/更新行 CSV（UTF-8 BOM、公式注入防护）。
- SKU 文本保真：前导零保留；Excel 数字单元格转文本并给出 `NUMERIC_SKU` 警告，不猜测丢失位。
- 空白值不覆盖已有字段；`insert_only` 下已存在 SKU 不同内容为 `skip`；同批同 SKU 不同内容为 `conflict`。

### 素材组与 ASIN（A05）

| 方法/路径 | 说明 |
|---|---|
| `GET /image-sets?category_id=&sku_id=&scene=&scene_id=&asin=&asin_state=&tag_ids=&tag_mode=&type=&q=&offset=&limit=` | 组摘要：SKU/产品/场景/ASIN[]/`is_unassigned`/`item_counts`/`ap_module_count`/`ap_devices`/封面/`revision` |
| `GET /image-sets/{set_id}` | 组详情：`product`、`scene`、`asins[]`、`normal_items[]`（含 asset 元数据与真实 display 尺寸）、`ap_modules[]`（`pc/mobile/missing_devices`）、`counts` |
| `POST /image-sets` | `{scene_id, optional_label}` 轻量空组，可直接导入 |
| `PATCH /image-sets/{set_id}` | 更新 `optional_label`（`expected_revision`） |

operations：

- `asset_set.attach`：`{set_id, assets:[{asset_id,type,module_id?,device?}], shared_policy?, selected_asins?}`；A+ 需 module+device 且同模块端位未被占用（`AP_POSITION_OCCUPIED`）。
- `asset_set.replace`：`{set_id,item_id,new_asset_id,shared_policy?,selected_asins?}` 仅改指定 item。
- `asset_set.reorder`：`{set_id,type,ordered_item_ids}` 或 `{set_id,ordered_module_ids}`，ID 集合必须等于当前全部有效位置（`ORDER_SCOPE_MISMATCH`）。
- `asset_set.remove_items`：软移除并写 `trash_entries` 快照。
- `asset_set.reuse`：`{source_set_id, target_scene_id|target_set_id, selected_items?}` 只复制引用与 A+ 结构，不复制 ASIN/字节。
- `ap_module.create|rename|remove`：`{set_id,module_id?,title,shared_policy?}`；移除先软删端引用并写快照。
- `asin.assign|transfer|unassign`：同 SKU/场景内 `(scene_id, asin)` 唯一；冲突 `ASIN_SCOPE_CONFLICT`；transfer 单事务、双 revision。
- 共享组（>1 ASIN）修改必须 `shared_policy=all`（全部共享 ASIN 一起改）或 `split` + `selected_asins`（先复制组内引用/A+ 模块并把指定 ASIN 转移到新组，再修改新组），默认拒绝（`SHARED_POLICY_REQUIRED`）。
- `asset.set_status`：`{asset_ids, target_status=unclassified|library|reference}`，不静默移除使用关系。

### 标签与检索（A07）

| 方法/路径 | 说明 |
|---|---|
| `GET /tags?q=` | 标签与 `asset_count` |
| `POST /tags` | `{name,color}`；已存在同名返回 `reused=true` |
| `GET /filters?category_id=&sku_id=&scene=&asin=&q=` | 四项独立候选：`categories[]`、`scenes[]`、`asins[]`、`unassigned_set_count` |
| `GET /trash?entity_type=asset|item|ap_module&offset=&limit=` | 软删对象、移除时间、原位置快照 |
| `GET /jobs`、`GET /jobs/{id}` | 任务状态/进度/结果（`queued/running/succeeded/partial/failed/cancelled/interrupted`） |

operations：`tags.add|remove`（`{asset_ids,tag_ids}`，资产去重、只动指定标签）、`tags.rename`（`{tag_id,new_name}`，同名冲突 `DUPLICATE_TAG`）、`tags.merge`（`{tag_id,target_tag_id}`）、`tags.delete`（`{tag_id}`，只删标签/关联，原图保留）、`trash.restore`（`{trash_entry_ids|asset_ids}`，校验原图/模块/顺序，冲突则追加位置或拒绝）。
GET /assets 的四项条件与类型必须在**同一条有效使用关系**（item→set→scene→product）内同时满足，避免跨组假匹配；标签 AND/ALL/OR、无标签 `tag_mode=none` 与其他维度取交集。

### 导出（A08）

- `POST /exports/preview`：`{set_ids[]|asin|item_ids[], format="zip"}`；返回 `plan_id, can_apply, changes, sets[{set_id,sku_code,scene_name,target_asin,current_asins,file_count,files[]}], conflicts[]`；冻结 asset ID/包内路径/类型顺序/ASIN/SHA-256。
- `POST /exports`：`{plan_id, format:"zip"}` → `job{id,...}`；作业逐文件校验原图存在与 SHA-256，先写临时 ZIP 再复核成员 hash，成功后原子交付。同一 plan 重复提交返回同一 job。
- `GET /exports/{job_id}/download`：ZIP（`manifest.csv` UTF-8 BOM，17 列含品类/产品/SKU/场景/目标 ASIN/当前 ASIN 列表/素材组 ID/asset_id/类型/顺序/A+模块/端别/原文件名/原始尺寸/包内路径/SHA-256）。
- 文件名：`SKU_场景_目标ASIN或未关联_组短ID_时间.zip`；多组导出为 `导出_N组_时间.zip`，包内按组/类型/顺序/端别生成安全路径（防穿越/同名覆盖）。
- `POST /exports/ap-stitch`：`{set_id, device=pc|mobile}` → 长图任务；缺端返回 409 `AP_DEVICE_MISSING`，源文件不改。
- `POST /exports/{job_id}/retry`：失败/部分失败任务重试（新 job）。

### 维护（A10）

- `POST /maintenance/backup`：创建 backup 作业；结果含 `backup_id, backup_path, restorable, files_total, files_missing, counts, db_sha256`。
- `GET /maintenance/check`：非破坏检查：`schema_revision`、`integrity_check`、外键、`assets_missing_files`、`orphan_files`、DB 体量。
- 恢复（`assetctl restore preview|apply`）是**停服务 + 独占锁**的管理员操作，不暴露普通 HTTP 写接口；恢复前自动安全备份现库，校验暂存库完整性/原图 hash 后受控切换，失败回退；缩略图目录清空重建缓存。

### 认证会话

- `POST /session/launch`（Bearer）→ `{nonce, expires_in, url}`；浏览器打开 `url` 的 `#nonce=...`。
- `POST /session/exchange` `{nonce}` → 设置 HttpOnly+SameSite=Strict `ecom_session` cookie 与可读 `ecom_csrf`，返回 `csrf_token`；nonce 一次性。
- `POST /session/logout`、`GET /session/me`。cookie 写请求必须带 `X-CSRF-Token`。
- `GET /health`、`GET /api/v1/health` 未认证，仅返回脱敏存活状态。

## asset_set.attach_batch（任务 2 新增）

一次性完成「目标定位 + 图片用途 +（可选）新建场景/组/A+ 模块 + 引用写入」的组合操作，
仍走通用 `POST /api/v1/operations/preview` 与 `/operations/{plan_id}/commit`。

请求 `payload`：

| 字段 | 说明 |
|---|---|
| `target.kind` | `existing_set` / `new_set` / `new_scene`，三者互斥 |
| `target.set_id` | `existing_set` 必填；禁止同时传新建字段 |
| `target.scene_id`, `target.label` | `new_set`：挂到已有场景，label 可选 |
| `target.sku_id`, `target.scene_name`, `target.label` | `new_scene`：同 SKU 同名场景已存在时返回 `SCENE_EXISTS` 并回带 `existing_scene` |
| `new_modules[]` | `{key,title}`，临时键仅用于本请求内把多张图指向待创建模块 |
| `assets[]` | `{asset_id,type}`；`type=ap` 时需 `device=pc/mobile` 且 `module_id` 与 `module_key` 二选一 |
| `shared_policy`,`selected_asins` | 仅 `existing_set` 且被多 ASIN 共享时使用，语义同 `asset_set.attach` |
| `expected_revisions` | 可选，写入 preconditions 供提交时复核 |

预览响应在通用字段外补充：`target`（kind/set_id/scene_id/sku_code/既有同名场景）、
`new_modules`、`placement`（每张图的用途与模块引用）。

提交响应：`set_id`、`new_set_id`（拆分时）、`affected_asins`、`other_asins_unchanged`、
`created`（新增条目）、`created_objects`（`scene`/`set`/`modules`）、`assets_status_changed`
（本次由 `unclassified` 转为 `library` 的素材）。

事务语义：预览不写业务表；提交在**单一事务**内创建场景/组/模块/条目并写审计，
内部只用 `flush`，不调用 `commit_now`，失败整体回滚。

# 开发进度（docs/progress.md）

> 每轮接手先读本文件 + `TASKS.json` + `git status`/`git diff`，再继续待完成任务。任务状态只允许 pending / in_progress / blocked / done。

## 状态总览

| 任务 | 状态 | 说明 |
|---|---|---|
| A00 | done | 环境/schema smoke/决策与进度文档（证据见 TASKS.json） |
| A01 | blocked | 真实 WPS 授权缺失；适配器与 mock 测试完成，见 docs/wps-probe.md |
| A02 | done | 项目骨架/DB 迁移/认证/API 契约/CLI 基座/测试基座 |
| A03–A08、A10 | done | 产品导入、素材、组/ASIN、工作台、标签/回收站、导出、CLI/备份均有真实测试证据 |
| A09 | blocked | WPS 适配器/差异/调度已实现；真实双来源读取不可得，见 docs/wps-probe.md |
| A11 | blocked | 21 项 P0 真实通过；WPS 相关 T16–T20/T24/T28 未真实通过，详见 docs/acceptance.md |

## 2026-12-09 接手指令与环境实测

- 工作目录：`D:\Deep Seek Project\电商素材管理`（新目录，无既有代码，已 `git init`）。
- 运行时：Python 3.12.10 / uv 0.12.7 / Node v25.5.0 / npm 11.8.0 / Git 2.52.0。
- `python checks/schema_smoke.py` → PASS，退出码 0。
- 输入资料：PRD V1.5（788 行）、实施方案（772 行）、`schema.sql`（345 行，22 表 + 触发器/部分索引）、
  `reference/产品资料.xlsx`（62 数据行 / 15 品类，三列：品类 / 产品 / SKU）、旧原型 HTML（仅视觉参考）。
- 独立数据目录：`.dev-data/`（开发）、pytest `tmp_path`（测试），不触碰正式数据。
- 阻塞预判：无 WPS 凭证 → A01/A09 真实项；无阻断其他模块。

## 下一步

1. A00 收尾：写 `docs/decisions.md`、本文件、更新 `TASKS.json`。
2. A02：uv 锁依赖、ORM 模型 + Alembic 初始迁移、配置/认证/统一响应/CLI 骨架、健康检查、测试基座。

## 2026-12-09 A04 素材存储/缩略图/引用保护（后端）

- 状态：done（TASKS.json A04；结论仅覆盖存储/尺寸/去重/缩略图/引用保护，A05/A07 的组内操作与回收站 UI 另计）
- 新增/修改文件：
  - `backend/app/infra/storage/`（`service.py` 内容寻址存储、`image_probe.py` 真实格式/EXIF 探测、`__init__.py`）
  - `backend/app/infra/thumbnails.py`（WebP、最长边 640、EXIF 显示方向、不放大、不裁剪）
  - `backend/app/domain/assets/`（`queries.py` 关系筛选/详情使用上下文、`service.py` 上传去重/软删恢复、`jobs.py` thumbnail handler）
  - `backend/app/api/v1/assets.py`（uploads/list/detail/thumbnail/file/trash/restore/DELETE 防护）
  - `backend/tests/unit/test_storage.py`、`backend/tests/integration/test_asset_upload_api.py`、`backend/tests/integration/test_asset_reuse.py`
  - `docs/api-contract.md`（素材章节；其他任务继续在末尾追加）
- 实测命令（项目根，真实退出码）：
  - `uv run pytest -q -k 'asset or storage or thumbnail'` → 36 passed, 57 deselected, exit 0
  - `uv run pytest -q` → 86 passed, exit 0
  - `uv run ruff check backend/app/domain/assets backend/app/infra/storage backend/app/infra/thumbnails.py backend/app/api/v1/assets.py backend/tests/unit/test_storage.py backend/tests/integration/test_asset_upload_api.py backend/tests/integration/test_asset_reuse.py` → All checks passed, exit 0
  - `uv run ruff check backend/app/domain/assets backend/app/infra backend/app/api/v1/assets.py backend/tests` → exit 1；剩余错误均位于其他协作者文件（`backend/app/infra/wps/`、`backend/tests/conftest.py`、`test_app_baseline.py`、A05/A07/A09/A10 测试），A04 自身文件 0 错误
- 关键实现与证据：
  - 原图按 `originals/<sha[:2]>/<sha256>.<jpg|png|webp>` 内容寻址；上传流式分块 SHA-256 写 staging，`os.replace` 原子落盘；目标已存在时校验内容一致，异内容拒绝覆盖（`STORAGE_INTEGRITY_ERROR`），失败清理 staging。
  - 同图多次上传：DB 单行、磁盘单文件、`asset_aliases` 累加；同 hash 在回收站时返回 `restore_required=true`，不重复存储。
  - 真实尺寸 + EXIF：orientation=6 时原图 800x400 保持像素值、display 400x800、缩略图 320x640；1280x800 → 640x400、100x50 不放大。
  - 引用保护：活跃 `image_set_items` 或 `products.cover_asset_id` 引用时 `POST /assets/{id}/trash` → 409 `ASSET_IN_USE`（DB 触发器兜底）；移出引用后软删写 `trash_entries` 快照（尺寸/别名/状态），restore 恢复原状态并标记 restored_at。
  - 安全：`storage_key` 为 `../` 或绝对路径时 `GET /assets/{id}/file` → 400 `INVALID_STORAGE_PATH`；`DELETE /assets/{id}` 恒 409 `PERMANENT_DELETE_FORBIDDEN` 且原图保留；未就绪缩略图返回 409 `THUMBNAIL_NOT_READY`。
  - 缩略图失败置 `failed` 并创建 `kind=thumbnail` job（handler 导入路径 `backend.app.domain.assets.jobs`，`api/v1/assets.py` 导入即注册，未改 `worker/handlers.py`），runner 重试后 `ready`。
- 未决/说明：测试用可配置 `max_image_pixels` 阈值验证 100MP 上限逻辑（未构造真实 100MP 图片）；CLI 上传/查询属 A10；如需集中注册 handler，可在 `worker/handlers.py` 增加一行 `from backend.app.domain.assets import jobs`。全量 `uv run pytest -q` 记录的是 A04 完成时结果（86 passed）；同期其他协作者仍在写 A09/A10 测试，之后的全量运行可能短暂出现其范围内失败，A04 自身 34 个测试（10+16+8）已稳定通过。

## 2026-12-09 前端基座 + 产品资料页（frontend）

- 状态：实现与本地验证完成（A03 状态由 lead 判定；`TASKS.json` 按 lead 指令未由前端修改，evidence 建议 lead 追加）。
- 新增/修改文件（均在 `frontend/**`）：
  - `src/`：`main.tsx`、`App.tsx`、`styles.css`、`api/{client,types}.ts`、`auth/AuthProvider.tsx`、
    `components/{AppShell,AuthNotice,PlaceholderPage,PreviewDialog,SkuPicker,Toast}.tsx`、
    `lib/{paste,sheet}.ts`、`features/products/{ProductSheetPage,ProductGrid,useProducts}.ts(x)`
  - `tests/`：`setup.ts`、`paste.test.ts`（11）、`sheet.test.ts`（5）、`sku-picker.test.tsx`（2）
  - `e2e/product-sheet.spec.ts`、`playwright.config.ts`、`index.html`、`tsconfig.json`
- 实测命令（cwd `frontend`，真实退出码）：
  - `npm run typecheck` → exit 0
  - `npm run test` → 3 files / 18 tests passed，exit 0
  - `npm run build` → `tsc -b && vite build` 成功（98 modules；dist js 278.79 kB / css 13.22 kB），exit 0
  - `npm run test:e2e -- product-sheet.spec.ts` → 1 passed（7.3s），exit 0；webServer 同时拉起 FastAPI（ECOM_DATA_DIR=.e2e-data）与 Vite，使用本机 Edge `channel:'msedge'`，未下载浏览器
- E2E 覆盖（真实）：Bearer `/session/launch` 取 nonce → `#nonce=` 交换 cookie+CSRF → 上传 `reference/产品资料.xlsx`（预览 insert=62）→ 提交 → 断言 62 条 / 15 品类；
  表格 Ctrl+V 粘贴 3 行前导零 SKU（001234/001235/001236）→ `preview-rows`（source_kind=table_edit、mode=upsert、target_sku_id 锁定稳定 ID）→ 提交 → API 与页面搜索 001234 均命中；
  再次粘贴相同 3 行 → preview insert=0 / unchanged=3 → 提交后总数仍为 65（不新增）。
- 额外手工浏览器验证（Edge，数据目录 `.e2e-data`，已清理）：单元格编辑 + Enter/Tab/方向键移动、Esc 取消、Ctrl+Z 撤销、新增空行、预览/取消/撤销、1065 行表格虚拟化仅渲染 27 个 DOM 行、页面无 4xx 资源请求；
  生产模式 FastAPI `GET /`、`GET /products`（SPA 回退）与 `/assets/*.js` 均 200。
- 发现的契约缺口（前端未改后端，仅适配/提示）：
  1. `GET /products` 无排序参数；前端先分页加载全部再本地搜索/排序，写操作仍用数据库 ID，不以视觉行号当 ID。如后续需大表服务端排序，建议加 `sort/direction`。
  2. 导入 upsert 规则「空白值不覆盖已有字段」→ 无法通过粘贴/文件清空已有字段；清空需另走 PATCH 计划化入口（现有 `PATCH /products/{id}` 非批量）。
  3. 真实 xlsx 的 SKU 列为数字单元格，62 行均带 `NUMERIC_SKU` 警告（按文本保存、非错误），预览已提示核对前导零。
  4. `preview-file` / `preview-rows` 返回 rows 最多 200 行；前端展示前 20 行差异并显示 rows_total。
  5. 根目录 `.gitignore` 未忽略 `.e2e-data/`（本次已清理，建议 lead 追加）。
- 未决：`TASKS.json` A03 evidence 需 lead 追加（前端被禁止修改该文件）；认证 401 提示已按 `uv run assetctl open` 文案实现（该 CLI 由 A10 协作者随后补齐 `open` 命令）。

## 2026-12-09 A09 WPS 适配器/差异同步/调度（后端，真实授权 blocked）

- 状态：**blocked**（TASKS.json A01/A09 均已置 blocked）。真实 WPS 授权缺失，T16/T17/T18/T24 未通过；MockTransport/MockAdapter 结果只证明工程逻辑，不记为真实接入。详见 `docs/wps-probe.md`。
- 新增/修改文件（均在 task-2 写入范围）：
  - `backend/app/infra/wps/`：`client.py`（httpx 固定官方 host/TLS、4 req/s 限流、超时、429/5xx 3 次指数退避、401 刷新/reauth_required、403 不绕过、可选 KSO-1 签名）、`credentials.py`（keyring/env 不透明引用、token 刷新与轮换写回、脱敏）、`models.py`（SourceAdapter Protocol + DTO）、`adapters.py`（WpsSheetAdapter/WpsDbSheetAdapter/WpsAirSheetAdapter 骨架/MockAdapter 标识）、`factory.py`、`errors.py`、`__init__.py`
  - `backend/app/domain/sources/`：`service.py`（数据源配置/映射/启停计划/手动与定时入队/冲突查询与解决/字段权威）、`diff.py`（E/L/B 三方比较纯规则）、`sync.py`（完整读取→归一化→差异→`build_batch/commit_batch(source_kind='wps')`→冲突/快照事务、失败保留上次成功）、`schedule.py`（UTC ISO next_run_at、interval>=900、daily+timezone）、`scheduler.py`（`enqueue_due_sources(session, settings)` 与 runner.Scheduler.tick 签名一致）、`jobs.py`（`register_handler('sync', handle_sync)`，导入路径 `backend.app.domain.sources.jobs`）、`__init__.py`（导入即注册）
  - `backend/app/api/v1/sources.py`：GET/POST `/sources`、GET/PATCH `/{id}`（expected_revision）、POST `/{id}/test`、GET `/{id}/schema`、POST `/{id}/sync`（preview|apply，同源活跃 409）、GET `/{id}/conflicts`、GET `/{id}/runs`、GET `/sources/conflicts`、POST `/sources/conflicts/{id}/resolve`（local/external/ignore + 审计）；响应不含任何令牌
  - `backend/tests/unit/test_wps_adapter.py`（29 项）、`backend/tests/integration/test_wps_conflicts.py`（29 项）、`docs/wps-probe.md`、`docs/api-contract.md`（末尾追加「数据源（A09）」章节）
- 实测命令（项目根，真实退出码）：
  - `uv run pytest -q -k 'wps or sync or scheduler'` → **58 passed, 109 deselected, exit 0**（2026-12-09）
  - `uv run ruff check backend/app/infra/wps backend/app/domain/sources backend/app/api/v1/sources.py backend/tests/unit/test_wps_adapter.py backend/tests/integration/test_wps_conflicts.py` → **All checks passed, exit 0**
  - `uv run pytest -q` 全量 → **167 passed, exit 0**（A09 收尾复跑；首跑时他人范围内 2 项曾因并发写入瞬时失败，随后单独复跑与全量复跑均通过）
- 关键证据：
  - KSO-1 签名实现用官方文档两段示例向量验证签名值完全一致；固定 host/TLS 拒绝非 `https://openapi.wps.cn` 且不跟随重定向（令牌不转发任意 URL）。
  - 普通表：worksheets 发现 + range_data 0 基四边界分块（默认 500 行/块）、表头行映射、空行跳过但不停止、`max_rows` 上限超限中止（`WPS_ROW_LIMIT_EXCEEDED`），不提交不完整快照。
  - 多维表：schema 发现 + `prefer_id=true`（record ID/field ID）+ page_size/page_token 游标分页至结束、重复 token 检测、字段结构变化 `WPS_FIELD_STRUCTURE_CHANGED`。
  - 三方差异矩阵（E=L 不变 / L=B 且 E 变更新同 SKU ID / E=B 且 L 变保留本地 / 均变冲突 / 无基准默认冲突 / 空值不覆盖 / 局部字段策略）与两来源 `priority` 权威；冲突解决 local/external/ignore 均写 `source.conflict.resolve` 审计，解析后更新接受基准避免反复冲突。
  - 分页中断/401/5xx/网络中断：job failed 且 `sync_runs.snapshot_complete=0`、`source_records` 与产品保留上次成功；401 → `connection_status=reauth_required`；源记录消失只标 `visibility=not_seen` 不删除本地。
  - 同源活跃唯一：API 第二次 sync 返回 409 `SOURCE_SYNC_ACTIVE`（带 active_job_id），DB 部分索引 `uq_active_sync_source` 直接插入触发 IntegrityError；调度到期只入队一次、停机恢复不堆积。
  - 凭证安全：DB 仅存 `credential_ref`（测试断言假 token 不出现在全部 API 响应、DB 全表 dump、日志）；`config` 明文凭证键 422 `PLAINTEXT_SECRET_REJECTED`；MockAdapter 用于同步被拒 `MOCK_ADAPTER_FORBIDDEN`。
- job handler 接入：`backend.app.domain.sources.jobs` 导入即注册；当前 app 经 API 包导入也会注册（`registered_kinds()` 含 `sync`）。建议 lead 在 `backend/app/worker/handlers.py` 增加一行 `from backend.app.domain.sources import jobs as _sources_jobs  # noqa: F401` 以显式注册（该文件不在本任务写入范围）。
- blocker：无真实 WPS 账号授权/回调/client_id/client_secret、无真实普通表与多维表 file_id/sheet_id、KSO-1 开启状态与 refresh_token 轮换未实测 → 真实 T16/T17/T18/T24 未通过；补齐后按 `docs/wps-probe.md` §4 复测。另 A03 依赖尚未完成。

## 2026-12-09 工作台/全库/标签/回收站/设置前端（A06+A07 UI，frontend）

- 状态：实现与本地验证完成（A06/A07 状态与 TASKS.json evidence 由 lead 判定；前端未改 `docs/TASKS.json`）。
- 新增/修改文件（均在 `frontend/**`，另 `artifacts/screenshots/**` 验收截图）：
  - `src/api/hooks.ts`（筛选候选/标签/设置/素材与素材组分页/作业轮询/预览提交重试）
  - `src/lib/filters.ts`（四项筛选模型与 URL 往返；assets tag_ids 重复参数 / image-sets 逗号串）、`src/lib/viewDefaults.ts`（普通/A+ 独立网格样式与列数）、`src/lib/labels.ts`
  - `src/components/`：`FilterBar`、`AspectImage`（display_width/height aspect-ratio + contain）、`Modal`、`OperationDialog`（预演→确认、shared_policy=all/split、conflicts 展示、PLAN_NOT_FOUND 竞态重试）、`AssetPickerDialog`、`ViewSettingsPanel`、`ExportDialog`（预览→任务→轮询→下载）、`TextPromptDialog`、`AssetLibraryView`（全库/未归类/参考图共用）
  - `src/features/workspace/`：`WorkspacePage`、`SetDetailPanel`（普通按类型网格、A+ PC/Mobile 双端与缺端提示、排序/替换/移出/A+/ASIN 操作）、`AttachDialog`（上传/归类，可新建场景与素材组）
  - `src/features/{assets,inbox,references,tags,trash,settings,sources,automation}/*Page.tsx`；`src/App.tsx` 路由接入（默认首页改为 /workspace）
  - `src/styles.css` 追加工作台/素材库/A+ 双端/批量栏/选择器等样式（图片容器按真实比例，标题在图片外）
  - `tests/dashboard.test.ts`（8 项：查询参数、URL 往返、gridStyle/自动密度列数/宽高比）
  - `e2e/workspace.spec.ts`（真实 API 种子 + 3 个串行用例 + 截图断言）、`e2e/node-shims.d.ts`、`e2e/fixtures/*.png`（Pillow 预生成 900x900 / 1464x600 / 600x1000 / 1200x900 / 600x1000）、`e2e/product-sheet.spec.ts`（默认首页变更后从侧栏进入 /products）
- 实测命令（cwd `frontend`，真实退出码）：
  - `npm run typecheck` → exit 0
  - `npm run test` → 4 files / 26 tests passed，exit 0
  - `npm run build` → `tsc -b && vite build` 成功（121 modules；dist js 362.04 kB / css 22.53 kB），exit 0
  - `npm run test:e2e`（product-sheet + workspace 共 4 用例）→ **4 passed (14.9s)，exit 0**，无 skip
- E2E 真实覆盖（`e2e/workspace.spec.ts`，后端 `.e2e-data`，Edge `channel:'msedge'`）：
  - 通过真实 API 准备 2 SKU / 3 场景 / 3 素材组 / 2 ASIN；5 张 Pillow 真实尺寸图片经 `/assets/uploads` 上传（900×900、1464×600、600×1000、1200×900、600×1000）。
  - 四项筛选独立可用：SKU/名称同一框候选显示「SKU · 产品名称」；未选上游时直接选 ASIN 正确返回组；未关联 ASIN 筛选返回无 ASIN 组；重置恢复。
  - 普通图片 DOM bounding box 宽高比与 display 宽高比一致（容差 ≤2px）、object-fit 非 cover、natural 比例一致（四角完整）、标题在图片外不压缩图像；A+ PC/Mobile 同样断言，并断言「缺 Mobile」提示。
  - 普通 6 列 / A+ 3 列默认生效；设置普通 4 列 + 目标宽度 200px + A+ 2 列 → `page.reload()` 后渲染列数与 `GET /settings` 值一致，自动密度模式实际列数与按容器宽度计算一致（输出 `[settings] reload 后 normal.columns=4 target=200px ap.columns=2`、`auto 模式实际列数=3`）。
  - 窄屏 900px：四项筛选仍可见可操作、图片比例仍一致、A+ 双端在窄屏堆叠为 1 列。
  - 共享组 split：A+ 模块创建预演先显示 `SHARED_POLICY_REQUIRED` 冲突；选择 split + 单个 ASIN 后 `can_apply=true`、受影响 ASIN 正确；提交后 API 断言原组仅剩另一 ASIN、新组仅含所选 ASIN 且模块已复制。
  - 截图（保留在 `artifacts/screenshots/`，E2E 内断言存在且非空）：`workspace-1440x900.png`(97,187B)、`workspace-900.png`(133,163B)、`aplus-dual-1440.png`(32,088B)、`workspace-split-preview.png`(121,580B)。
  - 额外手工冒烟（Edge，临时 `.e2e-data`，已清理）：/assets /inbox /references /tags /trash /settings /sources /automation 全部渲染、无 console/page error；素材详情抽屉、标签创建、`GET /maintenance/check`（ok=true）、备份任务（status=succeeded）均真实跑通。
- 发现的 API 缺口（前端已适配/提示，未改后端）：
  1. `GET /image-sets` 的 `tag_ids` 是逗号串而 `GET /assets` 是重复参数（已在 `lib/filters.ts` 分别实现并有单测）。
  2. 素材列表按场景筛选只能用场景名（`scene`），无 `scene_id`；工作台/组列表用 `scene_id`。前端按候选把 id→name 解析后请求。
  3. `GET /health`（顶层）含 version，`/api/v1/health` 不含；设置页用顶层 /health 获取版本与状态。数据目录绝对路径未在任何 API 暴露（页面如实说明由 ECOM_DATA_DIR 配置）。
  4. 预览接口的 `OperationPlan` 由依赖 session 在响应返回后才 commit，紧接的 commit 偶发 `PLAN_NOT_FOUND`；前端对 404 该码做了最多 3 次短重试（E2E 种子同样处理）。
  5. 导出/备份/一致性检查/作业接口均可用；真实 WPS 授权仍缺失，/sources 页面显示「未授权/未配置」提示，不伪造成功。
- 未决：真实 WPS T16/T17/T18/T24 仍 blocked（A09）；`docs/TASKS.json` 的 A06/A07 evidence 需 lead 追加；`artifacts/screenshots/` 为未忽略的新增验收证据文件。

## 最终收尾（2026-12-09 晚，lead 复核）

### 状态总览（以 TASKS.json 为准）

| 任务 | 状态 | 说明 |
|---|---|---|
| A00/A02/A03/A04/A05/A06/A07/A08/A10 | done | 均有真实命令、退出码与证据；见 TASKS.json evidence |
| A01/A09 | blocked | 真实 WPS 授权缺失（无 client_id/secret、回调、真实文档 ID）；适配器/映射/差异/调度已实现并有 58 项 mock 测试，不冒充真实接入 |
| A11 | blocked | 全量 P0 中 21 项真实通过；T16/T17/T18/T24 因授权缺失未通过，T19/T20 仅 mock，T28 的 WPS 路径阻塞；详见 docs/acceptance.md |

### 最终真实执行结果（本轮复核）

- `uv run pytest -q` → exit 0，**171 passed**（日志 artifacts/logs/pytest-full.log）
- `uv run pytest -q backend/tests/contracts` → exit 0，10 passed（artifacts/logs/pytest-contracts.log）
- `uv run ruff check backend/app backend/tests` → All checks passed
- `cd frontend && npm run typecheck / npm run test(26) / npm run build / npm run test:e2e(4 passed)` → 全部 exit 0
- `uv run assetctl doctor --json` → exit 0，全部检查 ok；生产模式 dist 同源服务 200
- 规模性能：1000 SKU/10000 素材，元数据筛选 P50 21.3ms / P95 36.0ms（artifacts/perf-report.json）
- 重启+迁移+备份恢复演练通过；CLI 无 GUI 全流程通过；截图 4 张见 artifacts/screenshots/

### 本轮修复的真实问题（复核中发现）

1. 素材检索原先按条件各自 EXISTS，可能把不同素材组的图片拼成假匹配；改为单一有效关系（item→set→scene→product）内同时满足。
2. 创建 plan/batch/job 等返回新 ID 的接口存在“响应先于依赖 teardown commit”的竞态，偶发 PLAN_NOT_FOUND；改为返回前显式提交。
3. A+ 模块移除未写回收站快照、恢复预演未校验模块可用性；已补快照与预演校验（先模块后端引用的恢复顺序）。
4. `preview-*` 的 mapping 按表头名解析占位实现；已实现按表头名/列序号解析。
5. 修复 ruff 全部告警（92 项）。

### 仍待用户提供（解除 A01/A09/A11 阻塞）

1. WPS 应用 client_id/secret 与官方可用授权回调；
2. 一份真实在线表格 + 一份真实多维表格的文件 ID/工作表 ID/视图 ID 与字段样例，并授予只读 scope；
3. 补齐后按 docs/wps-probe.md §4 复测 T16–T20/T24/T28。其余 P0 已可正式使用。
### 交付范围决定（2026-12-09）

用户选择「暂不接 WPS」：按当前范围交付；WPS 相关 T16–T20/T24/T28 保持未完成披露，A01/A09/A11 维持 blocked。
后续补齐授权材料后按 docs/wps-probe.md §4 复测即可转 done。其余 P0 已真实通过并可正式使用。
### 桌面快捷方式（2026-12-09，用户要求）

新增 `assets/app.ico`（多尺寸图标）、`scripts/make_icon.py`、`scripts/launch.ps1` / `launch.vbs`（隐藏启动服务 + 自动打开已认证浏览器）、
`scripts/stop.ps1` / `stop.vbs`（停止服务）、`scripts/install_shortcut.ps1`（在桌面创建「电商素材管理」「电商素材管理 - 停止」两个快捷方式，可选 -StartMenu）。

真实验证：`install_shortcut.ps1` → 桌面 .lnk 创建成功（目标 wscript.exe，图标 assets/app.ico）；`launch.ps1 -NoBrowser` 隐藏启动服务 → `/api/v1/health`=200、`GET /`=200；
再次执行识别「server already running」不重复启动；`assetctl stop` 后健康检查失败、进程归零；执行 launch.vbs 链式验证服务健康与浏览器会话请求成功，日志不含 nonce。
快捷方式默认使用正式数据目录 `%LOCALAPPDATA%\EcomAssetManager\data`；项目目录移动后重跑 install_shortcut.ps1 即可。
### 远程仓库与换机（2026-12-09）

- 已推送到 GitHub 私有仓库 https://github.com/Joker98k-hash/ecom-assets-manager（main 分支，含标签 v0.1.0-scope-delivery、v0.1.1-desktop-shortcut）。
- 仓库只含代码/文档/测试；业务数据（数据库、原图、导出、备份、日志、.dev-data、.venv、node_modules、dist）不进入 Git。
- 新增 `.gitattributes`（LF 存储、二进制与锁文件标记）、`scripts/setup.ps1`（新电脑一次性安装依赖+构建前端+建快捷方式）、README「远程仓库与换机使用」。
- 换机迁移业务数据：旧机 `assetctl backup create --wait` → 复制备份目录 → 新机停服后 `restore preview/apply`。

### 桌面安装包（2026-12-10，A12）

目标：让团队不用装 Python/Node，从 Releases 下载安装包，装完桌面一个图标双击就用。

- 新增 `backend/app/desktop.py`：窗口（WebView2，pywebview）与本地服务**同一进程**，服务跑在后台线程；
  窗口加载带一次性 nonce 的地址，因此不需要复制 token、也不打开外部浏览器；关闭窗口即停服并释放单实例锁。
  第二次双击图标时若已有实例在运行，则把已有窗口提到前台，不再启动第二个服务。
- 冻结运行适配：`backend/app/db/migrate.py` 的 `PROJECT_ROOT` 在 PyInstaller 下取 `_MEIPASS`；
  alembic 配置改为不加载 `alembic.ini`——原来的 `[loggers]` 会经 `fileConfig()` 重置根 logger，
  把桌面版写文件的日志全部关掉，异常无从留痕。
- 打包：`packaging/ecom_assets.spec`（PyInstaller onedir）。**必须 `collect_submodules("backend")`**：
  迁移脚本 `versions/0001_initial.py` 由 alembic 在运行时按文件路径动态加载，静态分析看不到其中的
  `from backend.app.db.ddl import ...`，否则打包版首次建库即 `ModuleNotFoundError`。
- 安装包：`packaging/installer.iss`（Inno Setup 6）。按用户安装到 `%LOCALAPPDATA%\Programs`，
  桌面单图标 + 开始菜单项 + 卸载程序；WebView2 运行时缺失时用随包引导程序静默安装；卸载保留业务数据。
  中文向导用随仓库的 `packaging/languages/ChineseSimplified.isl`（Inno 6.7 不自带简体中文）。
- 构建入口：`scripts/build_installer.ps1`，版本号唯一来源 `pyproject.toml`（本次 0.2.0）。

真实验证（发行版，非调试版）：

- `scripts/build_installer.ps1 -SkipFrontend` → exit 0，`dist/installer/EcomAssetsManager-Setup-0.2.0.exe` 29.9 MB。
- 静默安装 exit 0；安装目录 832 文件 / 64.9 MB；桌面只有 1 个快捷方式，开始菜单 1 项。
- 双击桌面图标：进程 1 个、窗口标题「电商素材管理」、`/health` 200；再次双击仍为 1 个进程。
- 发行版 `--selftest 8` → 退出码 0，日志 `selftest ok=True`，页面文本含「服务正常 / 已认证（浏览器会话）/ 素材工作台」。
- 关闭窗口 → 进程归零、8765 无 LISTEN、日志「窗口已关闭，服务停止」。
- 卸载 exit 0；安装目录与快捷方式删除，`%LOCALAPPDATA%\EcomAssetManager` 业务数据保留。

踩坑记录（后续不要再踩）：窗口版 exe 的 `sys.stdout/stderr` 为 `None`，uvicorn 默认日志配置调
`isatty()` 会直接抛 `ValueError` 导致窗口打开但服务没起来；已用 `log_config=None` + 占位流修复，
并且自检必须校验页面出现应用文案（白屏窗口同样能读到标题，只看标题会误判）。

### 工作台优化第一轮（2026-12-10，任务 0–3）

按《电商素材管理_工作台优化_AI实施方案》执行，详细证据见 `docs/task1-record.md`、基线见 `docs/task0-baseline.md`。

- 任务 0：基线（分支/提交/版本/工具链/隔离数据目录/DDL 冒烟/schema_smoke PASS）与源码缺陷定位。
- 任务 1：拆分后按 item/module 映射定向写入（attach/replace/reorder/remove/模块编辑）、共享范围与预览绑定、
  计划提交重放与并发抢占。
- 任务 2：新增 `asset_set.attach_batch`（三种目标、模块临时键、单事务原子保存），前端明确目标并去掉提前建库。
- 任务 3：A+ 双端完备度按模块统计、宽屏双栏/窄屏独立详情、URL 深链与滚动恢复、加载态与筛选空结果分流、
  失效组提示与选中高亮；Playwright 三档尺寸（1440×900 / 1366×768 / 900×768）3 个用例通过并刷新截图。
- 未完成：详情页签（主图与配图 / A+）—— CSS 切换方案导致 E2E 超时，已回退，待下轮定位。

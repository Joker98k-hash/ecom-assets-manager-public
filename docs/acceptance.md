# 验收报告（TASKS.json / PRD V1.5 T01–T28）

生成时间：2026-12-09（本地时区 Asia/Shanghai）
验收基线：PRD V1.5 §13 T01–T28 + 实施方案 §12；所有结论来自本机真实执行，未用模拟成功顶替。

## 一、总体结论

| 分类 | 数量 | 说明 |
|---|---|---|
| 真实通过 | 21 | T01–T15、T21–T23、T25–T27 |
| 仅工程 mock 覆盖（未真实通过） | 2 | T19、T20（依赖真实 WPS 双来源） |
| 阻塞未通过 | 5 | T16、T17、T18、T24、T28（T28 本地导入路径已验证，WPS 路径阻塞） |

- **可以正式交付的范围**：本地可运行的全栈应用（产品资料导入/编辑、素材存储、场景/素材组/ASIN、
  四项组合筛选、真实宽高比网格、普通/A+ 独立布局、标签、全库检索、回收站、ZIP/A+ 导出、CLI、备份恢复）。
- **未达到正式可交付终点的原因**：WPS 真实授权（client_id/secret、OAuth 回调、真实文档 ID）未取得，
  A01/A09 及依赖它们的 T16/T17/T18/T19/T20/T24/T28 不能标记真实通过。按 AGENTS.md 要求如实披露，
  不以 mock 或手动导入冒充自动同步。

## 二、环境与运行方式

| 项 | 实际 |
|---|---|
| OS | Windows（本机），应用仅监听 127.0.0.1 |
| Python | 3.12.14（uv 锁定；方案要求 3.12.x） |
| Node / npm | v25.5.0 / 11.8.0（方案建议 22.x；本机差异已记录，Vite5/React18 构建与 E2E 实测通过） |
| 依赖锁定 | `uv.lock`（58 包）、`frontend/package-lock.json`；为网络可达性经清华镜像锁定，版本/hash 与官方一致（docs/decisions.md） |
| 数据库 | SQLite（WAL、foreign_keys=ON、busy_timeout=5000），Alembic 初始迁移 `0001_initial` 与根 schema.sql 语句级一致 |
| 启动 | `uv run assetctl serve`（自动迁移、单实例锁、初始化 owner token、后台 runner/scheduler）；`scripts/start.ps1` / `stop.ps1` |
| 浏览器 | Playwright 使用本机 Microsoft Edge（channel=msedge），未下载额外浏览器 |

## 三、真实执行命令与结果

| 命令 | 退出码 | 结果 |
|---|---|---|
| `uv run pytest -q` | 0 | **171 passed**（unit/integration/contracts/规模/重启/CLI 全流程），日志 `artifacts/logs/pytest-full.log` |
| `uv run pytest -q backend/tests/contracts` | 0 | 10 passed（OpenAPI 覆盖、统一 envelope、认证边界、CLI 帮助/JSON/退出码），`artifacts/logs/pytest-contracts.log` |
| `uv run ruff check backend/app backend/tests` | 0 | All checks passed |
| `uv run alembic upgrade head` | 0 | 空库迁移成功；`PRAGMA integrity_check=ok`、`foreign_key_check` 空 |
| `uv run assetctl doctor --json` | 0 | python/data_dir/db_file/migration/data_writable/owner_token/frontend_dist 全部 ok |
| `python checks/schema_smoke.py` | 0 | PASS（随包 DDL 约束检查） |
| `cd frontend && npm run typecheck` | 0 | 通过 |
| `cd frontend && npm run test` | 0 | 4 files / 26 tests passed |
| `cd frontend && npm run build` | 0 | tsc -b + vite build 成功（dist js 362 kB / css 22.5 kB） |
| `cd frontend && npm run test:e2e` | 0 | **4 passed**（product-sheet 1 + workspace 3，Edge 真实浏览器） |
| 生产模式验证 | — | FastAPI 服务 `dist`：`GET /`=200、`/products`（SPA 回退）=200、`/assets/*.js`=200、`/api/v1/health`=200 |
| 规模性能 | 0 | 1000 SKU / 10000 素材 / 2000 素材组 / 20 标签；元数据筛选 P50 21.3ms、P95 36.0ms（目标 <500ms），`artifacts/perf-report.json` |
| 重启与迁移 | 0 | 导入→上传→归类→ASIN→打标→改布局 → 停服/迁移/重启 → 数据/文件/关联/设置完整（`test_restart_persistence.py`） |
| 备份恢复演练 | 0 | 一致性备份（integrity/fk/原图 hash）→ 篡改拒绝 → 停服独占锁恢复 → 数据回滚且引用完整（`test_backup_restore.py`） |
| CLI 无 GUI 全流程 | 0 | `test_cli_workflow.py`：仅用 assetctl 完成 62 SKU 导入→场景→上传→归类→ASIN→打标→检索→ZIP 导出并校验 hash→备份；重试不重复 |
| 视觉证据 | — | `artifacts/screenshots/workspace-1440x900.png`、`workspace-900.png`、`aplus-dual-1440.png`、`workspace-split-preview.png` |

## 四、T01–T28 明细

| 编号 | 结论 | 真实证据 |
|---|---|---|
| T01 导入原始产品 Excel 62 SKU/15 品类 | ✅ 通过 | `test_import_actual_workbook.py::test_actual_workbook_preview_counts/commit`；E2E 上传同文件断言 62/15 |
| T02 再次导入不新增不损信息 | ✅ 通过 | 同上 `insert=0/unchanged=62`；重复提交幂等 |
| T03 批量更新/冲突/错误行/SKU 保真 | ✅ 通过 | `test_product_imports.py`（错误行 CSV、冲突、upsert 保 ID、前导零 001234、NUMERIC_SKU 警告） |
| T04 SKU/名称合并选择 + 组合筛选 | ✅ 通过 | `test_asin_scope.py`、`/filters` 接口；E2E 同框候选「SKU · 产品名称」、四项独立可选 |
| T05 同 SKU/场景多组不同 ASIN + 未关联 | ✅ 通过 | `test_asin_scope.py`（两组两 ASIN、未关联筛选、组间不误改）；无 listings/versions 表（`test_openapi_contains_p0_paths` 反向断言） |
| T06 原图跨组复用并替换其中一组 | ✅ 通过 | `test_shared_asin_transfer.py::test_replace_in_one_set_does_not_affect_other_set`；A04 hash 单份 |
| T07 多 ASIN 共享组转移/换图影响范围 | ✅ 通过 | `test_shared_set_requires_explicit_policy`、`split`、`transfer`（同场景事务、双 revision、原组不变） |
| T08 普通/A+ 布局独立、固定/自动、重启恢复 | ✅ 通过 | E2E：普通 6 列/A+ 3 列默认；改普通 4 列 200px + A+ 2 列 → reload 后与 `GET /settings` 一致；自动密度实际列数符合计算；`test_view_defaults_roundtrip` |
| T09 真实宽高比、不裁切、标题不影响图像 | ✅ 通过 | E2E 混合尺寸 900×900、1464×600、1200×900、600×1000：DOM bounding box 比例 == display 比例（≤2px），object-fit=contain，四角完整；窄屏 900px 复检；截图 |
| T10 单张/批量打标精确无重复 | ✅ 通过 | `test_tags_and_search.py`（资产去重、只动指定标签、共享图只处理一次） |
| T11 全库组合检索准确、AND/OR、避免假匹配 | ✅ 通过 | `test_tags_and_search.py`（AND/OR、标签+SKU/ASIN 同一关系）+ `test_asset_reuse.py::test_asset_list_relation_filters`（同一 EXISTS 链路） |
| T12 删除/恢复不误删引用图 | ✅ 通过 | `test_trash_restore.py`（引用 409、软删快照、恢复原位置/顺序冲突、模块+端引用顺序恢复）；A04 引用保护测试 |
| T13 A+ 双端/缺端/排序/长图不改源 | ✅ 通过 | `test_ap_modules.py`、`test_export_zip.py::test_export_ap_stitch_long_image`（1464×1050 派生图，源文件尺寸不变，缺端 409） |
| T14 两 ASIN 与未关联分别导出、清单正确 | ✅ 通过 | `test_export_zip.py`（分别打包不混用、17 列 manifest、逐成员 SHA-256） |
| T15 重启/备份恢复/升级后完整 | ✅ 通过 | `test_restart_persistence.py`、`test_backup_restore.py`（真实恢复演练、迁移前后引用/哈希） |
| T16 真实 WPS 在线表格连接 | ❌ 未通过（阻塞） | 无 client_id/secret、无 OAuth 回调、无真实 file_id；适配器与分页逻辑已实现并用 MockTransport 覆盖（不算真实验收） |
| T17 真实 WPS 多维表格 schema/分页 | ❌ 未通过（阻塞） | 同上；`WpsDbSheetAdapter` page_token/record ID/field ID 已实现并 mock 覆盖 |
| T18 WPS 自动定时刷新（网页关闭仍执行） | ❌ 未通过（阻塞） | scheduler/runner/同源唯一/恢复补一次已实现并有测试，但无真实授权源可验收 |
| T19 重复同步/多来源/本地冲突 | ⚠️ 仅 mock | `test_wps_conflicts.py` 覆盖 L/B/E 全矩阵、优先级、冲突解决审计；真实来源不可用 |
| T20 WPS 删除/字段变化/授权失效/限流/分页中断 | ⚠️ 仅 mock | 401→reauth、429 退避、分页中断不提交快照等均有 mock 测试；真实来源不可用 |
| T21 CLI 无 GUI 查询与写入全流程 | ✅ 通过 | `test_cli_workflow.py`（真实 HTTP + 真实资产文件 + ZIP 校验） |
| T22 AI dry-run/确认/重试不重复 | ✅ 通过 | CLI 全流程 + `operations` 计划/幂等测试；导出计划重复提交返回同一 job |
| T23 权限保护与凭证不泄露 | ✅ 通过 | `test_all_mutating_p0_paths_require_auth`、CSRF 缺失 403、路径穿越拒绝、WPS 测试断言 token 不出现在响应/DB/日志 |
| T24 CLI 触发 WPS 同步与任务状态 | ❌ 未通过（阻塞） | 任务状态/历史 API 已实现（`GET /jobs/{id}`、`/sources/{id}/runs`），无真实来源可触发 |
| T25 产品页直接粘贴 62 行 | ✅ 通过 | E2E：带表头粘贴/导入 62 行 → 62 SKU/15 品类；再粘贴不新增；前端 Vitest paste 解析 11 项 |
| T26 单元格编辑/局部粘贴/筛选后编辑/撤销/前导零 | ✅ 通过 | E2E：单元格编辑、Ctrl+V 局部粘贴（target_sku_id 锁定稳定 ID）、Ctrl+Z、前导零；后端稳定 ID/冲突测试 |
| T27 工作台入口与首次归类、无取消功能回流 | ✅ 通过 | E2E：四项筛选可见可操作、产品页带条件跳转、SKU/场景直接上传建组不必填 ASIN；`test_openapi_contains_p0_paths` 断言无 listing/version/draft/final 接口 |
| T28 WPS 改名/品类调整保持 SKU ID | ⚠️ 部分（WPS 路径阻塞） | 本地导入/upsert 路径已验证：同 SKU 更新名称/品类保持 ID（`test_insert_only_skips_existing_and_upsert_updates_keeping_id`）；WPS 真实路径无法验收 |

## 五、技术验收额外门槛（实施方案 §12.1）

- **schema**：`integrity_check=ok`、`foreign_key_check` 空；同场景 ASIN 重复、跨组 A+、被引用原图删除均被 DB 约束/触发器或服务层拒绝（`test_schema_constraints.py`）。
- **文件**：上传所得 SHA-256 与源文件/导出成员逐一一致；原图内容寻址且不转码；staging→原子落盘；中断/失败可重试；导出先临时 ZIP 校验后原子交付；恢复演练通过。
- **API**：OpenAPI 覆盖 P0 路径；参数化查询；预演不写目标、过期/revision 冲突拒绝；幂等请求不重复；错误码稳定；鉴权与 CSRF 边界测试通过。
- **性能**：1000 SKU / 10000 素材元数据下元数据筛选 P95 36.0ms（<500ms 目标），最慢单项 P95 58.3ms（filters），详见 `artifacts/perf-report.json`；网格仅加载缩略图、按需原图。
- **安全**：未认证写调用 401；cookie 写请求缺 CSRF 403；路径穿越 400；ZIP 穿越防护；CSV 公式注入转义；假格式图片/超大/像素超限拒绝；WPS 固定官方 host；日志/响应/DB 无明文凭证；正式数据与测试数据目录分离。
- **视觉**：1440×900 与 900px 窄屏截图；SKU/产品名可识别；四项非强制筛选；普通/A+ 独立配置即时生效；混合比例不裁切不拉伸。

## 六、阻塞与未完成（必须披露）

1. **WPS 真实授权缺失（唯一外部阻塞）**：需要用户提供 WPS 应用 client_id/secret、可用 OAuth 回调、真实在线表格与多维表格文件/工作表/视图 ID 并授予只读 scope。补齐后按 `docs/wps-probe.md` §4 复测 T16–T20/T24/T28。
2. **智能表格**：仅骨架适配器；若真实文档为智能表格需补 `WpsAirSheetAdapter` 真实现。
3. **P1/P2 未做**（非 P0）：文件名/目录批量匹配、常用筛选保存、已提交导入批次撤销、MCP 适配器、AI 读图打标等。
4. **环境差异**：Node 25（方案建议 22）、依赖经清华镜像锁定（版本/hash 同官方）、Playwright 使用本机 Edge。
5. **已知小缺口**：`GET /products` 暂无服务端排序参数（前端本地排序，写操作用稳定 ID）；upsert 空白值不覆盖（清空字段需计划化 PATCH）；`/assets` 场景筛选按场景名（前端由 id 解析）；WPS sources 页面在未授权时显示明确提示。

## 七、交付物清单

- 源码：`backend/`（FastAPI/服务层/CLI/迁移/测试）、`frontend/`（React SPA/单测/E2E）、`scripts/`（启动/停止等）。
- 锁文件：`uv.lock`、`frontend/package-lock.json`；`alembic.ini` + 初始迁移。
- 文档：`README.md`、`docs/decisions.md`、`docs/api-contract.md`、`docs/progress.md`、`docs/wps-probe.md`、`TASKS.json`、本报告。
- 证据：`artifacts/logs/*.log`、`artifacts/perf-report.json`、`artifacts/screenshots/*.png`。

## 八、交付范围决定（2026-12-09）

用户明确指示「暂不接 WPS」。据此：

- 本次交付范围 = 本地应用全部非 WPS 的 P0 能力；WPS 相关 T16–T20/T24/T28 不纳入本次完成范围，保持未通过/仅 mock 状态。
- 本报告结论不变：可交付使用，但**不宣称全部 P0 通过**；A01/A09/A11 在 TASKS.json 中维持 blocked。
- 用户后续提供 WPS 授权材料时，按 `docs/wps-probe.md` §4 复测即可补完，无需重构。
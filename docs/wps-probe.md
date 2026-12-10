# WPS 真实接入探测与阻塞记录（docs/wps-probe.md）

> 更新：2026-12-09（A01/A09 探测）。**结论：真实 WPS 授权不可得，A01 与 A09 均为 blocked；
> T16 / T17 / T18 / T24 未通过，不得以 Mock 结果冒充真实接入。** 已实现不依赖真实授权的
> 全部可开发部分（真实 HTTP 适配器、三方差异、冲突、快照、调度、API 与测试），Mock 证据见下文。

## 1. 阻塞结论与具体缺什么

| 缺什么 | 具体说明 | 影响 |
|---|---|---|
| 真实 WPS 账号/租户授权 | 用户未提供可用的 WPS 应用 `client_id`（APPID）与 `client_secret`（APPKEY），也无法在本机完成 WPS 官方用户授权（需在 WPS 侧登录、同意最小只读 scope） | 无法获取 access_token/refresh_token，任何真实读取都无法开始 |
| 授权回调地址 | 无已配置且可用的 OAuth 回调；官方是否接受 `127.0.0.1` 本地回调未核实（不擅自对外暴露本地 app） | 无法完成授权码流程；state/code 换取 token 未实测 |
| 真实文件与位置 ID | 未提供真实普通在线表格与多维表格的 file_id、worksheet_id、sheet_id、view_id；无真实字段名/字段类型/样例记录 | 无法验证 worksheets/range_data/schema/records 的真实请求与响应形状、SKU 文本/数字返回形式 |
| KSO-1 签名条件 | 无法确认目标应用是否开启「安全设置-接口签名」；开启时 `X-Kso-Date`/`X-Kso-Authorization` 必填且 APPKEY 参与签名 | 已实现可选 KSO-1 签名，但真实开启状态与线上验签未实测 |
| token 刷新/轮换 | `refresh_token` 一次性轮换、401 后刷新、刷新失败重新授权的真实行为未实测（仅 Mock 覆盖逻辑分支） | 真实 401 恢复路径未验收 |
| 限频/错误码/上限 | 真实 429 限频（文档为应用 10 次/秒）、真实错误码、分页大小、行列上限、视图权限、企业高级权限限制未实测 | 限流/重试参数按文档默认值实现，需真实校准 |
| 智能表格 API | 若用户实际文档是 WPS 智能表格，其 API 形状未在真实授权下确认 | `WpsAirSheetAdapter` 仅保留骨架并明确报不可用，不推测调用 |

明确禁止：不以分享链接推断 API 授权，不模拟登录/网页爬取，不在仓库/日志/数据库/响应保存账号密码或明文令牌，
不修改真实 WPS 文档（本实现仅只读，没有写回 WPS 的端点）。

## 2. 已实现能力（真实代码，不依赖真实授权）

> 代码位置：`backend/app/infra/wps/`、`backend/app/domain/sources/`、`backend/app/api/v1/sources.py`。

### 2.1 HTTP 客户端（`infra/wps/client.py`）

- 固定官方 host `https://openapi.wps.cn` + TLS 校验；非官方地址/HTTP scheme 直接拒绝，`follow_redirects=False`，令牌不会被转发到任意 URL。
- `Authorization: Bearer`；统一 `Content-Type: application/json`；超时来自 `settings.wps_http_timeout`。
- 限流：默认 ≤4 req/s（可按 `settings.wps_rate_limit_per_second` 调整）。
- 有界重试：429/5xx/网络错误最多重试 3 次（指数退避，尊重 `Retry-After` 上限），耗尽返回稳定错误码；403 不重试、不绕过。
- 401：尝试用 refresh_token 调官方令牌端点刷新一次后重试；刷新失败 → `WPS_REAUTH_REQUIRED`。
- KSO-1 签名（可选，`config.kso1_sign=true`）：按官方算法实现（HMAC-SHA256(secretKey, "KSO-1"+Method+URI+ContentType+Date+sha256(body))），**已用官方文档两段示例向量验证签名值完全一致**（单元测试）。
- 日志只记录方法/路径/状态码，不记录请求头与响应体；错误消息对令牌做脱敏。

### 2.2 凭证（`infra/wps/credentials.py`）

- `credential_ref` 只允许不透明引用：`keyring:<service>/<username>`（正式，OS 安全存储 Windows Credential Manager）或 `env:<VAR>`（开发/受控 CI）。
- 明文令牌绝不进入 DB/API/日志/测试快照；数据库只存 `credential_ref`。
- 401 刷新成功后把轮换后的 `refresh_token`/`access_token` 写回 keyring（一次性轮换），不落明文。
- `config_json` 中若出现 token/secret/password 等键，创建/更新直接 422 `PLAINTEXT_SECRET_REJECTED`。

### 2.3 适配器（`infra/wps/adapters.py`）

- `SourceAdapter` Protocol：`test_connection / discover_schema / read_pages / normalize`。
- `WpsSheetAdapter`（传统表格）：`GET /v7/sheets/{file_id}/worksheets` 发现工作表；
  `GET .../range_data?row_from&row_to&col_from&col_to` 按 0 基四边界分块（默认 500 行/块）；
  表头行映射（默认第 0 行，可配置）；**空行跳过但不停止**，继续读取后续行；
  工作表元数据 `max_row/max_column` 限定扫描范围；默认上限 10000 行，超限报 `WPS_ROW_LIMIT_EXCEEDED`（不提交不完整快照）。
- `WpsDbSheetAdapter`（多维表格）：`GET /v7/coop/dbsheet/{file_id}/schema` 发现数据表/视图/字段；
  `POST .../sheets/{sheet_id}/records` 使用 `prefer_id=true` 保留 **record ID** 与 **field ID**，
  `page_size + page_token` 游标分页至结束；检测重复 `page_token` 防死循环；字段结构变化报错不猜测。
- `WpsAirSheetAdapter`（智能表格）：仅骨架，所有方法返回 `WPS_AIRSHEET_UNAVAILABLE`。
- `MockAdapter`：**仅供测试/开发预览**，带 `is_mock=True` 与明确标识；同步入口检测到 mock 直接拒绝（`MOCK_ADAPTER_FORBIDDEN`），Mock 不参与正式路径。

### 2.4 同步与差异（`domain/sources/`）

- 三方比较 E（外部）/L（本地）/B（上次接受基准）：实施方案 §9.4 全表规则实现（含无基准、空值、插入策略、字段权威、来源优先级、SKU 改号冲突）。
- 只有**全部分页成功且字段结构校验通过**才在同一事务提交产品写入、冲突与 `source_records` 快照；分页中断/401/429/5xx 失败整体回滚，保留上次成功快照。
- `preview` 不写产品、不写基准；`apply` 复用统一导入引擎（`build_batch/commit_batch`，`source_kind='wps'`）。
- 空值不覆盖、来源行消失不删除（完整成功后 `visibility=not_seen`）；重复同步幂等不重复新增；冲突可按 local/external/ignore 解决并写审计。
- 调度：`enqueue_due_sources(session, settings)` 与 `worker/runner.Scheduler.tick` 签名一致；`manual/interval(>=900s)/daily+timezone`；`next_run_at` 统一 UTC ISO `%Y-%m-%dT%H:%M:%S.%fZ`；同源活跃唯一由 DB 部分索引 `uq_active_sync_source` 保证，停机恢复只补一次。
- API：`GET/POST/PATCH /sources`、`/{id}/test`、`/{id}/schema`、`/{id}/sync`、`/{id}/conflicts`、`/{id}/runs`、`/sources/conflicts/{id}/resolve`（契约见 `docs/api-contract.md`）。
- 作业：`backend/app/domain/sources/jobs.py` 注册 `kind='sync'` 处理器；建议 `worker/handlers.py` 显式导入（当前 app 经 API 包导入也会注册）。

## 3. Mock 证据（只证明工程逻辑，不等于真实接入）

测试命令与环境（真实执行，2026-12-09，项目根 `D:\Deep Seek Project\电商素材管理`）：

```text
uv run pytest -q -k 'wps or sync or scheduler'   → 58 passed（退出码 0）
uv run ruff check backend/app/infra/wps backend/app/domain/sources \
    backend/app/api/v1/sources.py backend/tests/unit/test_wps_adapter.py \
    backend/tests/integration/test_wps_conflicts.py   → All checks passed（退出码 0）
```

- 单元（`backend/tests/unit/test_wps_adapter.py`，29 项）：官方 KSO-1 示例向量、固定 host/TLS、普通表分块/空行/表头/行上限、多维表 page_token 分页/record ID/字段 ID/重复 token/分页中断、429 有界重试与退避、5xx/网络中断、401 刷新成功/失败、403 不绕过、凭证不出现在日志、智能表格骨架、Mock 标识。
- 集成（`backend/tests/integration/test_wps_conflicts.py`，29 项）：真实 FastAPI + 真实 SQLite（tmp_path）+ 真实适配器 + `httpx.MockTransport`：
  首次 apply 新增、重复同步幂等、三方差异更新/保留本地/冲突、冲突解决与审计、无基准冲突、空值不覆盖、来源行消失不删除、preview 不写主数据、同源并发唯一（409 + DB 部分索引 IntegrityError）、分页失败保留上次快照、401 标记 reauth_required、调度到期只入队一次、interval/daily UTC 计算、多维表格分页同步、两来源优先级、凭证不出现在响应/DB/日志。

**这些通过只说明 MockTransport 下工程逻辑正确；没有一条能算 T16/T17/T18/T24 真实通过。**

## 4. 真实验收所需用户输入与步骤

1. **提供 WPS 应用凭证与权限**：`client_id/client_secret`；应用只申请最小只读权限（普通表格 `kso.sheets.read`、多维表格 `kso.dbsheet.read`）；确认是否开启 KSO-1 接口签名。
2. **完成官方用户授权**：由用户在 WPS 侧登录授权；若官方回调不接受 `localhost`，采用官方允许的方式（例如已获授权的企业自建应用/应用授权模式），不得为通过验收擅自暴露本地服务。
3. **安全写入令牌**：把 access/refresh token 写入 OS keyring（`credential_ref=keyring:<service>/<username>`，值为 JSON）；开发测试可临时用 `env:ECOM_WPS_ACCESS_TOKEN`，但不得写进仓库或日志。
4. **提供真实文档位置**：两份来源的 `file_id`、`worksheet_id`/`sheet_id`、可选 `view_id`；确认实际类型是传统表格还是多维表格（若是智能表格，需另做适配）。
5. **执行探测**：创建数据源 → `POST /sources/{id}/test` → `GET /sources/{id}/schema` → `POST /sources/{id}/sync {"mode":"preview"}` → 确认字段映射与样例 → `apply`；对照真实响应微调适配器（尤其 range_data 边界、max_row 语义、多维表字段 JSON 形状、token 刷新端点与返回值）。
6. **真实验收项**：
   - T16 真实普通表格授权+表头读取+三字段映射导入；
   - T17 真实多维表 Schema/字段/视图 + 完整分页记录 + record ID 保留；
   - T18 外部新增/修改一条记录后定时自动同步（网页关闭、后端运行）；
   - T24 AI/CLI 触发同步并查询任务状态、进度与差异摘要；
   - 同时复核 T19（重复同步/多来源冲突/优先级）、T20（删除/字段变化/授权失效/限频/分页中断不损坏快照）、T28（改名/品类调整后 SKU ID 与素材关系保留）。
7. **记录证据**：脱敏后的真实请求/分页/错误处理记录追加到本文件；真实通过后才可把 A01/A09 与对应 T 项改为通过。

## 5. 已知未验证风险

- 普通表格 `max_row/max_column` 的 1 基/0 基语义、`range_data` 越界行为需真实校准（当前按“行数”处理，越界探测作为兜底）。
- 令牌刷新使用 `POST https://openapi.wps.cn/oauth2/token`（client_credentials 同端点，user 授权 `grant_type=refresh_token`）；真实字段名/返回与 refresh_token 轮换规则待真实授权验证。
- KSO-1 是否必填、AppID/AppKey 与 OAuth client_id/secret 是否同一组需按真实应用核对。
- 若真实文档为 WPS 智能表格，需要补充智能表格独立适配器（本任务只保留骨架，明确不可用）。

# 工程决策记录（docs/decisions.md）

本文件记录「电商素材管理」实施过程中的技术决策、取舍与影响。业务基准是
`reference/电商素材管理_应用开发需求说明.md` V1.5；执行基准是《电商素材管理_AI落地执行方案.md》与 `TASKS.json`。

## A00 工作区与环境（2026-12-09）

- 工作目录：`D:\Deep Seek Project\电商素材管理`（从用户桌面执行包解压得到的新目录，无既有代码）。
- 已有目录仅含执行包资料（AGENTS.md、方案、PRD、schema.sql、checks、reference）。因此按新项目创建，初始化 Git。
- 已验证运行时：
  - Python 3.12.10
  - uv 0.12.7
  - Node v25.5.0（npm 11.8.0；Node 主版本高于方案建议 22.x，Vite/React 均兼容；记录为环境差异）
  - Git 2.52.0
- `python checks/schema_smoke.py` 通过（PASS：SKU 文本唯一、同场景 ASIN 唯一、共享素材、A+/引用保护）。
- 网络：PyPI 可达；npm 官方 registry 不可达，使用本机已配置的 `registry.npmmirror.com` 镜像（记录，不改变依赖版本语义）。
- 开发/测试数据目录固定为项目内 `.dev-data/` 与 pytest 的临时目录，绝不指向用户正式数据。

## A02 骨架与数据基座

1. **单仓结构**：`backend/`（FastAPI 模块化单体）+ `frontend/`（React/Vite SPA）+ `docs/` + `scripts/`。
   后端包名 `backend.app`，通过 hatchling editable 安装，`uv run assetctl` 为唯一 CLI 入口。
2. **schema 权威**：仓库根 `schema.sql` 为 DDL 基准；`backend/app/db/ddl.py` 内嵌同一组语句供 Alembic 初始迁移执行，
   并由 `backend/tests/unit/test_ddl_parity.py` 与根 `schema.sql` 做语句级比对，防止漂移。
   触发器/部分索引只能由该迁移创建，不依赖 `metadata.create_all()`。后续 schema 变更只追加 Alembic 迁移。
3. **SQLAlchemy 2.x**：ORM 模型只用于查询映射，不负责建表；每连接执行 `PRAGMA foreign_keys=ON; busy_timeout=5000; journal_mode=WAL`。
4. **时间**：DB TEXT 保存 UTC ISO8601（固定 `%Y-%m-%dT%H:%M:%S.%fZ`）以保证可排序；显示时转换 Asia/Shanghai。
5. **ID**：UUID4 字符串（服务端生成），不暴露自增；所有列表稳定排序。
6. **统一响应契约**：成功 `{"ok":true,"data":...,"request_id":...}`；失败 `{"ok":false,"error":{"code","message","details"},"request_id":...}`。
   业务异常统一 `AppError(code, status_code, message, details)`，禁止把底层异常直接暴露。
7. **认证**：单一本地 owner token（OS keyring：`ecom-assets/owner-token`）；CLI 用 `Authorization: Bearer`。
   浏览器由 `assetctl open` → `POST /session/launch` 生成一次性 nonce → 前端 `POST /session/exchange` 换 HttpOnly+SameSite=Strict cookie，
   cookie 写入请求额外要求 `X-CSRF-Token`（double-submit）；Host/Origin 白名单校验。仅监听 127.0.0.1。
   测试/CI 通过 `ECOM_OWNER_TOKEN`（仅当 `ECOM_TEST_MODE=1` 时生效）注入临时 token，正式运行不接受该变量。
8. **计划/提交**：所有写操作走 `POST /operations/preview` → plan_id（15 分钟 TTL、含 revision 前置条件）→ `POST /operations/{plan_id}/commit`；
   幂等键 `Idempotency-Key`（actor+operation+key+payload hash）保证重试不重复。
9. **后台任务**：DB `jobs` 表 + 进程内单 worker runner（lease 领取、超时标记 interrupted）+ 30s scheduler。
   浏览器关闭不影响；进程重启后补一次到期任务。不引入 Redis/Celery。
10. **前端**：React18+TS+Vite，TanStack Query 管理服务端状态，TanStack Virtual 行/网格虚拟化；
    布局参数唯一来源 `settings/view_defaults`，前端只做 fallback。开发用 Vite proxy 保持同源，生产由 FastAPI 服务 `frontend/dist`。
11. **禁止项**：不实现上架链接/素材版本/定稿/历史版本/多站点；不硬编码示例 SKU/ASIN；不把 mock 记为真实 WPS 接入。

## A01 WPS 真实接入（阻塞记录见 docs/wps-probe.md）

- 本机没有用户提供的 WPS 应用凭证、授权回调与真实文档 ID，因此真实 OAuth/读取无法执行 → A01 置 `blocked`。
- 适配器、映射、差异、调度按官方接口契约实现并用可控 mock 覆盖失败路径；任何 mock 结果都不算 T16/T17/T18/T24 通过。

## 环境差异与风险

| 项 | 方案要求 | 实际 | 处理 |
|---|---|---|---|
| Node | 22.x | 25.5.0 | 记录差异；Vite 6/React 18 构建与测试实测通过即可 |
| npm registry | 官方 | npmmirror 镜像 | 记录；锁文件仍锁定精确版本 |
| Playwright 浏览器 | 官方下载 | 使用本机已安装 Edge/Chrome channel | 不下载额外浏览器；记录 |
| WPS 授权 | 真实 | 缺失 | A01/A09 真实项 blocked，其余 P0 继续 |

## 交付范围决定（2026-12-09，用户明确指示）

用户明确选择「暂不接 WPS」：按当前范围交付本地应用，WPS 真实接入与相关验收项保持未完成状态，
待后续提供授权材料时复测。该决定不改变业务不变量，也不允许把 WPS 容器/mock 标记为真实通过。

影响：
- A01/A09 维持 `blocked`；A11 维持 `blocked`（因依赖 A01/A09 的真实 WPS 验收）。
- T16/T17/T18/T24 标记「未通过（阻塞）」；T19/T20 标记「仅 mock」；T28 标记「本地路径通过、WPS 路径阻塞」。
- 其余 P0（T01–T15、T21–T23、T25–T27）真实通过，按正式交付使用。
- 解除步骤不变：提供 WPS 应用 client_id/secret、官方回调、真实在线表格与多维表格 file_id 与字段样例后，
  按 docs/wps-probe.md §4 复测，通过即可把 A01/A09/A11 转 done。
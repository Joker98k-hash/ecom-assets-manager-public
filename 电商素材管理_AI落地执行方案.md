# 电商素材管理系统｜AI 落地执行方案 V1.0

**编制日期：** 2026-12-09  
**业务基准：** 《电商素材管理_应用开发需求说明.md》V1.5（R01–R08、T01–T28）  
**用途：** 交给 Codex、Claude Code 或具备终端、代码修改及测试能力的开发 AI，从空项目创建可运行、可验证、可持续迭代的正式应用。  
**当前状态：** 本包已完成技术实施设计、数据库 SQL 基准及约束烟雾测试；尚未开发正式应用，亦未建立真实 WPS 连接。

---

## 0. AI 执行入口及约束

将配套执行包解压至开发目录。AI 依次读取本方案、AGENTS.md、TASKS.json、schema.sql、reference 中 PRD V1.5、原型 HTML 与原始产品资料。

1. 检查工作区、Git 状态（若已存在项目则先理解当前架构，禁止覆盖已有工作）；确认开发运行时和独立测试数据目录。
2. 执行 `python checks/schema_smoke.py` 验证随包 SQL 基准；在 TASKS.json 中找到依赖已满足的第一个任务，记录实际状态。
3. 创建项目骨架、数据库迁移、统一服务、HTTP API、CLI 及前端。每阶段实现真实代码、执行自动测试、更新任务状态、留下可核验证据。
4. WPS 真实账号和权限验证单独开展；缺少实际授权时记录明确阻塞，并继续无关任务。不捏造数据或冒充连接成功。
5. P0 必须覆盖 R01–R08，并通过 T01–T28；不能在生成页面、纯计划或模拟功能后停止。

**决策优先级：** 用户最新确认的业务规则 > PRD V1.5 > 本方案技术默认决策 > 旧 HTML。合理、可逆的技术选择由 AI 解决；在 docs/decisions.md 留痕。涉及业务新增、实际外部授权、不可逆数据清除或公网暴露，须单独确认。

**固定业务边界：**

- 仅 Amazon 美国站；产品名称与 SKU 一一对应，SKU 优先识别。数据库一条产品记录，产品名称为属性，不建独立产品层级和 SKU 层级。
- 工作台使用 **品类｜SKU/产品名称（一个搜索框）｜使用场景｜当前使用 ASIN** 四项可选组合筛选；没有强制级联或逐级下钻。
- 一套图是轻量内部素材组合，ASIN 当前关联此组合，可为空或多个；原图可跨组合复用。
- 不开发上架链接实体、上架日期、商品 URL、德国站/其他站点、图片版本、草稿、定稿、历史只读、复制版本等流程。
- 不做电商发布、ERP、复杂多租户、微服务、内置 AI 聊天/生成图片。所有正常数据必须持久化，不存于单 HTML 内存/localStorage 中。

---

## 1. 固定技术选型及运行形态

默认采用 **Windows 个人电脑本地优先 + 浏览器界面 + 模块化单体后端**。不要求购买服务器、Docker、Redis 或多用户系统。Mac/Linux 可以使用同一工具链开发测试。后续确需电脑关机仍同步，再部署到持续运行的服务环境；不属于业务重构。

| 层 | 选型 | 工程约定 |
|---|---|---|
| 前端 | React + TypeScript + Vite | SPA；共享组件、CSS Modules/样式配置；产品表格采用自有粘贴和编辑逻辑，避免依赖收费表格功能 |
| 数据请求与渲染 | TanStack Query、TanStack Virtual | 分页、缓存失效、按需渲染；明确分离未提交表格编辑与服务端数据 |
| 后端 | Python 3.12.x、FastAPI、Pydantic v2、Uvicorn | REST /api/v1、统一业务服务、单 worker 启动 |
| DB | SQLite 本地文件、SQLAlchemy 2.x、Alembic | 主外键、事务、WAL、超时与迁移；按配套 DDL 建立可复现 schema |
| 图片 | 本地文件系统、Pillow、SHA-256 | 内容去重、原图不可变、真实宽高、缩略图独立 |
| 表格 | openpyxl、Python csv | XLSX/CSV/TSV/剪贴板/WPS 统一归一化和校验 |
| 异步任务 | 单后端持久化 jobs runner + scheduler | 定时同步/缩略图/导出/备份；失败可重试，无需 Redis |
| WPS | HTTPX + 官方读取 API 的独立适配器 | 区分普通表格及多维表格；真实可行性探测、授权、分页、差异 |
| AI 调用 | Typer CLI + HTTPX（P0） | assetctl 统一 API；JSON、dry-run、提交、任务状态；MCP 适配器可后加，不重复实现服务 |
| 凭证 | keyring + OS 安全凭证管理器 | Windows Credential Manager；不支持安全凭证时不持久化密钥；测试凭证隔离 |
| 测试 | Pytest、Vitest、Playwright | 单元、集成、API 合约、实际浏览器、真实 WPS 及恢复演练 |
| 依赖管理 | uv/uv.lock、npm/package-lock.json、Git | Python 固定 3.12.x；Node 固定 22.x 且 >=22.12；兼容性测试后锁具体依赖版本 |

上表为技术选型，不是今日最新版本的断言。A02 解析兼容依赖、构建并提交锁文件；后续统一使用锁定依赖，不自行升级。生产前端以 Vite build 静态文件由 FastAPI 同源服务，不运行 Vite dev server。

### 1.1 本地运行规范

- 默认 http://127.0.0.1:8765；只 bind loopback、不监听 0.0.0.0。开发前端通过 Vite proxy 保持同源；生产浏览器访问同一个本地服务。
- Windows 默认数据目录 %LOCALAPPDATA%/EcomAssetManager/data，支持 ECOM_DATA_DIR 配置到其他本地数据盘。开发/测试必须使用独立目录，首次建立空库，已有正式库不覆盖。
- SQLite 与原图放本地可靠磁盘；运行中的数据库不直接放普通同步盘/共享网络路径。使用一致性备份包同步备份，而非直接复制活跃 DB。
- 后端关闭、主机关机或休眠不能执行 WPS 刷新；浏览器关闭但后端保持运行时仍自动刷新。恢复运行后补一次已到期任务。需要开机启动时由用户明确设置，不偷偷注册服务。
- 运行实例锁确保一份数据目录只有一个服务、一个调度器。启动、停止、检查、打开浏览器由 CLI 提供便捷入口。

~~~mermaid
flowchart TD
  UI["Web UI"] --> API["REST API"]
  CLI["assetctl CLI"] --> API
  MCP["可选 MCP"] --> API
  API --> Service["统一业务服务"]
  Runner["本地任务 runner"] --> Service
  Service --> DB["SQLite"]
  Service --> FS["原图 / 缩略图"]
  Service --> WPS["WPS 只读接口"]
~~~

UI、CLI、可选 MCP、scheduler 共用业务服务与校验，不各写一套规则；UI 和日常 CLI 不直连数据库。

---

## 2. 项目目录、模块和数据目录

目标结构。已有项目按最小影响修改，不强制重建所有目录。

~~~text
ecom-assets/
  AGENTS.md
  README.md
  pyproject.toml
  uv.lock
  .python-version
  .gitignore
  .env.example
  alembic.ini
  backend/
    app/
      main.py
      config.py
      auth.py
      db/
      api/v1/
      domain/products/
      domain/imports/
      domain/scenes/
      domain/asset_sets/
      domain/assets/
      domain/tags/
      domain/search/
      domain/exports/
      domain/sources/
      domain/jobs/
      domain/maintenance/
      infra/storage/
      infra/wps/
      infra/credentials/
      worker/
      cli/
    migrations/versions/
    tests/unit/
    tests/integration/
    tests/contracts/
  frontend/
    package.json
    package-lock.json
    src/app/
    src/api/
    src/components/
    src/features/
    src/pages/
    src/styles/
    tests/
    e2e/
  scripts/
  docs/
    requirements.md
    implementation.md
    decisions.md
    api-contract.md
    wps-probe.md
    acceptance.md
    progress.md
  reference/
  TASKS.json
~~~

| 模块 | 负责的业务 | 不负责 |
|---|---|---|
| products/imports | 品类、实际产品/SKU、统一表格导入/编辑/预览/提交 | 修改素材及 ASIN |
| scenes/asset_sets | 使用场景、成套图、当前 ASIN 关联及图片编排 | 上架/版本生命周期 |
| assets/storage | 内容去重、文件存储、尺寸、预览、回收站、引用保护 | 按产品重命名移动原图 |
| tags/search | 标签词典、多选打标、来源关联、组合筛选及分页 | 复制素材字节 |
| exports | 指定组或 ASIN 的 ZIP、清单、A+ 长图 | 修改原文件 |
| sources/jobs | WPS 授权读取、映射、调度、冲突及任务状态 | 擅自写回 WPS 或删本地产品 |
| maintenance | 一致性备份、恢复、迁移及检查 | 无确认清空 |
| api/cli | 类型化契约、鉴权、参数规范、调用共享服务 | 直接改 DB 或另写业务逻辑 |

数据目录：

~~~text
<ECOM_DATA_DIR>/
  db/app.sqlite3
  originals/ab/<sha256>.<validated_ext>
  thumbnails/ab/<sha256>-thumb-v1.webp
  tmp/uploads/<job_id>/
  tmp/sync/<job_id>/
  exports/<job_id>/
  backups/<backup_id>/
  logs/
  config.json
~~~

DB 只保存相对 storage_key、真实元数据、业务关系。凭证只能是不透明 credential_ref，秘密在 OS 安全存储；一般配置单独保存。重命名品类/SKU/场景不搬文件。

---

## 3. 数据库实现规范

配套 schema.sql 是可执行的 SQLite 初始 DDL，包含表、唯一约束、部分索引、外键及关键引用保护触发器；**只可在空库运行此参考脚本。** A02 用 SQLAlchemy Model + Alembic 初始迁移实现对应对象，后续只追加迁移；触发器和部分索引用明确 migration 处理，不依赖 metadata.create_all() 自动升级正式库。

每次连接设置 foreign_keys=ON、busy_timeout=5000；本地 DB 启用 WAL。图片压缩、HTTP 网络、ZIP 打包不占用 DB 写事务。每次修改在事务内完成验证、更新、审计；使用独立测试数据目录。

### 3.1 关系和实体

~~~mermaid
erDiagram
    CATEGORIES ||--o{ PRODUCTS : contains
    PRODUCTS ||--o{ SCENES : has
    SCENES ||--o{ IMAGE_SETS : contains
    IMAGE_SETS ||--o{ IMAGE_SET_ASINS : used_by
    IMAGE_SETS ||--o{ IMAGE_SET_ITEMS : arranges
    IMAGE_SETS ||--o{ AP_MODULES : groups
    AP_MODULES o|--o{ IMAGE_SET_ITEMS : pairs
    ASSETS ||--o{ IMAGE_SET_ITEMS : reused
    ASSETS ||--o{ ASSET_TAGS : has
    TAGS ||--o{ ASSET_TAGS : assigned
~~~

| 表 | 关键约束/内容 |
|---|---|
| categories | id；规范化 name_key 唯一 |
| products | id、category_id、sku_code 文本唯一、product_name、revision；一个产品/SKU 一条记录 |
| scenes | (sku_id,name_key) 唯一；sku_id 引用 products.id |
| image_sets | scene_id、optional_label、revision；轻量图片组合 |
| image_set_asins | (scene_id,asin) 唯一；复合外键保证组与场景一致；同组可无或多 ASIN |
| assets/asset_aliases | content_hash、storage_key 唯一；实际元数据、显示方向、原始文件名别名 |
| image_set_items | asset、set、图片类型、顺序或 module_id/device；引用独立 |
| ap_modules | 同组有效模块顺序唯一；PC、Mobile 各至多一份有效引用 |
| tags/asset_tags | 标签规范键唯一；(asset_id,tag_id) 唯一 |
| trash_entries | 类型、实体、移除快照及恢复时间 |
| import_batches/import_batch_rows | 导入预览、行号、目标 SKU、before/after、预期修订号、错误 |
| data_sources/source_field_mappings/source_records | WPS 数据源、映射、外部记录 ID 与上次成功快照 |
| jobs/sync_runs/sync_conflicts | 后台任务、同源活跃同步唯一、冲突详情、任务进度 |
| operation_plans/idempotency_keys/audit_log | 预演计划、重试幂等、操作审计 |
| settings | key/value_json，布局和一般偏好 |

ID 使用 UUID 字符串，由服务生成。时间统一持久化 UTC；不当主键。品类/场景/标签规范键使用 Unicode NFC、trim、casefold，保留显示名称；SKU 只 trim、按原文本保存，保留前导零、不随意改变大小写。ASIN trim、uppercase、校验恰为 10 位英数字；仅格式校验，不声称获取了真实 Amazon 状态。

### 3.2 必须落实的数据不变量

1. SKU 全局唯一；产品更名、品类调整保持内部 ID；同名产品不自动合并不同 SKU。禁止新增独立 skus 父子表、listings、image_set_versions。
2. 同 SKU/场景下 ASIN 至多指向一个当前组。其他上下文的同 ASIN 提示核对，不强制合并；一个组可共享多个 ASIN。转移关联用单事务。
3. 重复文件 hash 只存一份；每组的图片引用、顺序、类型独立。换图仅更新指定 item 指向的资产，不覆盖任何原图。
4. 共享组修改前列出受影响 ASIN；明确「全部共享 ASIN 一起修改」或「分出独立组合仅转移指定 ASIN」，不产生历史版次。默认拒绝模糊修改。
5. 普通图 main/extra/other 组内按 type、sort_order 排序；A+ 通过模块顺序 PC/mobile 配对，允许缺端提示，禁止跨组模块引用。重排在事务中使用临时不冲突顺序再写实际顺序。
6. 未归类文件、参考图、库内图、回收站为资产状态。「已归类但未关联 ASIN」是组合关系，不是未归类文件。仍被有效引用或作封面的原图禁止软/永久删除；移出组仅解除引用并记录恢复快照。
7. 查询的 SKU、场景、ASIN、图片类型必须在同一个有效使用关系中满足；避免把图片在不同组的关联拼成假匹配。
8. revision 用于技术并发检查，不显示业务版本、不要求用户定稿。

### 3.3 组合筛选和查询

- 产品选择器查 products?category_id=&q=；精确 SKU 优先，其次 SKU 前缀/包含及名称包含；返回 sku_id,sku_code,product_name,category_id,category_name。SKU 和名称显示在一行，查询任何一项定位同一 ID。
- 素材组查询：category_id、sku_id、scene_name/scene_id、asin、asin_state 为可选交集；asin_state=unassigned 仅匹配已有组且无当前 ASIN。仅选 ASIN 也可执行查询；共享组只返回一次。
- 全库默认为唯一 asset，查询使用关系时采用 EXISTS：活跃 item→set→scene→product 同一链路，ASIN 条件匹配该 set，type 匹配该 item；不带关系过滤时包括未归类/参考图，不含回收站。
- 标签 AND 表示全部所选 tag，OR 表示至少一个；无标签筛选排除已打标资产；不同维度取交集。
- 使用 SQLite 适当索引和参数化 LIKE 搜索（转义通配符，禁止拼 SQL）。初版不引入外部搜索引擎。分页默认 limit=50，上限 100、offset=0，有稳定排序；组内图片按需加载。至少验证 1000 SKU、10000 资产元数据。
- 备份或产品更名后，筛选候选即时更新；尚无图片的新 SKU 也可被查找和归类。

---

## 4. 图片存储与素材操作（R03/R05 前置）

1. 上传 multipart 到受控 staging，默认每文件 100 MiB、单批 200（集中配置）；检测实际格式而非信任扩展名。P0 JPEG、PNG、WebP，其他明确提示；限制大像素图片（初始 100 MP）。
2. 流式计算 SHA-256、实际像素尺寸/文件大小，处理 EXIF 方向。原始 width/height 与 display_width/height 分开保存，原文件不转码。
3. 已有 hash 复用资产、添加文件名别名；若回收站含同 hash 则提示恢复，不重复存一个资产。
4. 按 hash 管理 originals 路径（非用户文件名）。同 hash 文件存在时验证完整性；新文件从 staging 原子进入目标，事务写 DB；失败清理 staging 或标记孤立文件，不覆盖异内容。
5. 缩略图最长边初始 640px，WebP，保持实际显示方向和比例，不放大、不裁剪；后台生成并记录失败/重试。只加载缩略图，点击预览才读原图。
6. 无归类目标进入未归类；有 SKU/场景可直接创建轻量组或追加至明确目标，ASIN 可留空。A+ 导入需选择模块及端别。上传成功但归类失败，原图在未归类仍可重试。
7. 原图使用 asset ID 下载。服务校验相对路径处于 data root；不暴露任意文件路径。复用只复制引用及模块结构，不复制原文件或 ASIN。
8. 移出组软删 item，写 trash_entries；恢复检查原图、目标组/模块、顺序冲突（必要时追加并提示）。活跃引用/封面保护资产删除。P0 回收站不自动执行永久清理。

---

## 5. 产品资料与统一导入引擎（R01）

### 5.1 产品表格

- 原始 XLSX 为 62 条、15 品类，三列品类/产品/SKU。保留独立表格字段，实际业务记录以 SKU 为唯一身份；原型示例数据不得自动导入正式库。
- 产品 Sheet 支持列宽、搜索、筛选、排序、行虚拟化、单元格编辑、Tab/Enter/方向键、多行多列 Ctrl+V、增加空行、撤销未保存编辑、一次保存变更。SKU/产品名选择器另在工作台合并显示。
- 剪贴板 TSV/CSV 用支持引用、换行的解析器；带表头自动识别品类/产品/SKU 及别名，无表头按选中起始列。不得把过滤/排序后的可视行号当数据库 ID。带 SKU 数据可按 SKU 匹配；直接局部粘贴锁定稳定目标 ID。
- 输入全部映射为同一 DTO；包括 Excel、CSV、剪贴板、手工编辑、WPS。UI 预览新增/更新/跳过/相同/错误/冲突，不逐行弹确认。

~~~json
{
  "row_no": 2,
  "category": "钢制置物架葫芦孔",
  "product_name": "长1200x宽600x高1861，5层两围栏",
  "sku_code": "24118863320",
  "spec": null,
  "note": null,
  "target_sku_id": null
}
~~~

### 5.2 统一校验和提交

~~~mermaid
flowchart TD
  Input["表格 / 剪贴板 / WPS"] --> Norm["字段归一"]
  Norm --> Validate["统一校验"]
  Validate --> Preview["差异预览"]
  Preview --> Apply["确认提交"]
  Apply --> Log["事务与报告"]
~~~

- SKU 必须是字符串。Excel 数字型可无损整数转字符串；发现可能丢失有效数字、前导零或科学计数法等问题报告待核对，不凭空补回；文本 001234 保持原样。忽略空行/空工作表。
- 预览记录 insert/update/unchanged/skip/conflict/error、row_no、原因、before/after、expected_revision。相同重复行去重并报告；同 SKU 不同内容阻塞并列出冲突。
- 默认仅新增；显式选择 upsert 将目标映射字段更新；空白值不覆盖已有字段（经明确允许才可）。源表没有某 SKU 不表示删除。批次预览不改主表。
- 提交前检查过期、重复键、目标 revision；默认阻止有错误批次或由用户明确选择仅导入有效行；事务保存并写入报告。修改名称和品类保持 SKU ID；改号须单独预览确认。
- 错误行可下载；CSV 转义及公式注入防护。复用同一校验器给 WPS 和 CLI，保证结果一致。

**验收：** 实际 XLSX 一次 62 SKU/15 品类，重复导入新增 0；直接粘贴相同 62 行也达到一致结果；文本前导零、错误行、冲突、筛选后编辑及不影响图片关系全部验证。

## 6. REST API v1 与机器可调用契约

A02 定义 OpenAPI 契约骨架并随业务实现；提交契约快照与测试。前端 API 客户端和 CLI 共用 DTO，以真实后端为准，不重复解释业务。

### 6.1 通用要求

- Base：/api/v1；JSON UTF-8；multipart 上传；受控媒体下载。下表相对路径省略前缀。
- 列表 limit=50（上限 100）、offset=0，返回 items、total、offset、limit；稳定排序。修改用稳定 ID，PATCH 带 expected_revision。
- 成功 200/201、作业接收 202；400 参数、401/403 认证/权限、404 对象不存在、409 冲突或过期、422 验证、429 限流、503 外部不可用。任务结果以持久状态及 error_code 返回。
- 统一响应：{"ok":true,"data":{...},"request_id":"..."}；异常：{"ok":false,"error":{"code":"ASSET_IN_USE","message":"素材仍被使用","details":{...}},"request_id":"..."}。不返回真实 token、私密路径或未经脱敏的响应。
- 修改请求带 Idempotency-Key，同 actor/operation/key 与同 payload hash 重试返回原结果；同键不同 payload 拒绝。预演不改业务记录，生成 plan_id、影响范围、前置条件及过期时间（初始 15 分钟）。
- 批量操作作用域用 ID 清单/服务端快照固定，不能因为筛选变化、分页或模糊“全部”误改其他对象；提交时再检查授权、目标状态和 revision。

### 6.2 P0 接口表

| 方法及路径 | 关键入参 | 响应及约束 |
|---|---|---|
| GET /health | 无 | 未认证只返回脱敏存活状态 |
| GET /products | category_id,q,offset,limit | 双字段搜索同一产品记录 |
| GET /products/{sku_id} | 稳定 ID | 产品资料、场景/素材/ASIN 计数 |
| GET /categories | q | 品类候选 |
| GET /scenes | sku_id（可选）,q | 场景候选 |
| POST /scenes | sku_id,name,note | 唯一场景；重复复用或冲突 |
| POST /product-imports/preview-file | multipart file、sheet、mapping、mode | batch_id 或 preview job_id |
| POST /product-imports/preview-rows | rows、mapping、mode、source_kind | 统一归一化预览 |
| GET /product-imports/{id} | offset,limit | 每行动作、差异、错误 |
| POST /product-imports/{id}/commit | mode、allow_valid_only、confirm | mode 必须与已预览策略一致，变更需重预览；counts；不改素材关联 |
| GET /filters | 可选 category_id,sku_id,scene,asin,q | 候选数据，无强制级联 |
| GET /image-sets | sku_id、category_id、scene、asin、asin_state、tag_ids、type | 分组摘要与当前 ASIN |
| GET /image-sets/{id} | id | SKU/产品名、场景、ASIN[]、图片顺序、revision |
| POST /image-sets | scene_id、optional_label | 轻量空组，可直接导入；无版本字段 |
| POST /assets/uploads | multipart files、initial_status、tags | asset IDs、重复、失败、缩略图 job |
| GET /assets | 关系条件、q、tag_ids、tag_mode、status、type | 去重资产及使用信息 |
| GET /assets/{id} | id | 元数据、原文件名、标签、使用上下文 |
| GET /assets/{id}/thumbnail | id | 缩略图；未生成返回可识别状态 |
| GET /assets/{id}/file | id | 有权限的原图下载/预览 |
| GET /tags | q | 标签和资产计数 |
| POST /tags | name,color | 创建/识别已有 |
| POST /operations/preview | operation,payload | plan_id、变化数、影响范围及冲突 |
| POST /operations/{plan_id}/commit | confirm=true | 复核计划及修订号，原子提交 |
| GET /trash | entity_type,offset,limit | 软删对象及原位置 |
| POST /exports/preview | set_ids/明确 ASIN 上下文/item ids | 导出文件范围及命名 |
| POST /exports | plan_id,format=zip | job_id；ZIP 与清单 |
| GET /exports/{job_id}/download | job_id | 已完成任务下载 |
| POST /exports/ap-stitch | set_id,device | A+ 派生长图任务 |
| GET /sources | 无凭证 | 来源、同步计划和连接状态 |
| POST /sources | provider,file_ref,sheet_ref,config | 待验证来源 |
| PATCH /sources/{id} | 映射、计划、启停、expected_revision | 已验证配置才允许启用定时任务 |
| POST /sources/{id}/test | id | 真实授权探测结果 |
| GET /sources/{id}/schema | id | 发现工作表、字段、视图 |
| POST /sources/{id}/sync | mode=preview/apply | job_id；同源活跃唯一 |
| GET /sources/{id}/conflicts | status,offset,limit | 冲突详情 |
| POST /sources/conflicts/{id}/resolve | resolution,expected_revision | 采用本地/外部/忽略，审计 |
| GET /jobs/{id} | id | 状态、进度、失败、结果 |
| GET/PATCH /settings | key,value_json | 类型校验，持久化配置 |
| GET /audit | 范围、操作、offset,limit | 安全操作摘要 |
| POST /maintenance/backup | 受控配置 | backup job_id |
| GET /maintenance/check | 非破坏检查 | schema、引用、缺失/孤立文件 |

认证专用 POST /session/launch（CLI Bearer 验证后生成一次性浏览器登录 nonce）、POST /session/exchange、POST /session/logout；WPS 官方 OAuth start/callback 由后端独立实现并验证 state。P0 实现并更新 OpenAPI。后端对前端生成的媒体访问身份及文件 ID 校验。

### 6.3 预演/提交操作规格

| operation | payload 基本字段 | 校验或效果 |
|---|---|---|
| asset_set.attach | set_id,assets[{asset_id,type,module_id?,device?}],shared_policy | 目标、顺序、A+ 端别、共享影响 |
| asset_set.replace | set_id,item_id,new_asset_id,shared_policy,selected_asins | 仅更新确定位置，提示共享影响 |
| asset_set.reorder | set_id,type,ordered_item_ids 或 ordered_module_ids,shared_policy | ID 必须等于目标有效位置集合 |
| asset_set.remove_items | set_id,item_ids,shared_policy | 软移除引用及恢复快照 |
| asset_set.reuse | source_set_id,target_scene_id/target_set_id,selected_items,shared_policy | 复制引用和模块，不复制 ASIN |
| ap_module.create / rename / remove | set_id,module_id?,title,shared_policy | 组内模块结构；移除先软删端引用 |
| asset.set_status | asset_ids,target_status | 未归类/参考图之间归类；已有使用关系不被静默移除 |
| asin.assign | set_id,asins | 唯一性及其他上下文提醒 |
| asin.transfer | source_set_id,target_set_id,asins | 同场景、事务转移和两个 revision |
| asin.unassign | set_id,asins | 只解除使用关系 |
| tags.add/remove | asset_ids,tag_ids | 资产去重、只操作指定标签 |
| tags.rename/merge/delete | tag_id,new_name/target_tag_id 等 | 受影响计数，原图保留 |
| asset.trash / trash.restore | asset_ids 或 trash_entry_ids | 检查活跃引用、封面、恢复冲突 |
| product.rename_sku | sku_id,new_sku_code | 唯一性、明确确认、稳定 ID |

ASIN 转移示例（示意 ID/ASIN，非正式业务数据）：

~~~json
{
  "operation": "asin.transfer",
  "payload": {
    "source_set_id": "set-1",
    "target_set_id": "set-2",
    "asins": ["B0DEMO4709"],
    "expected_revisions": {"set-1": 7, "set-2": 2}
  }
}
~~~

API preview 响应 data：

~~~json
{
  "plan_id": "plan-example",
  "can_apply": true,
  "changes": 1,
  "affected_asins": ["B0DEMO4709"],
  "other_asins_unchanged": ["B0DEMO4701"],
  "expires_at": "2026-12-09T12:15:00Z",
  "conflicts": []
}
~~~

前端展示同样信息，确认后按 plan_id 提交。对于修改共享组的 attach/replace/reorder/remove 及 A+ 模块操作，shared_policy=all 表示明确接受全部当前 ASIN 的影响；shared_policy=split 时提供 selected_asins，服务先复制组内引用和 A+ 模块、转移这些 ASIN，再将明确的修改应用到新组合；全过程一个事务，任何失败回滚。预演列出来源组和目标组、受影响 ASIN、原图是否复用及目标 revision。预演是操作安全机制，不是素材版本。所有可写命令和 UI 共享计划/提交流程。

---

## 7. 前端页面实施规范

### 7.1 页面与组件

| 路由 | 页面 | 核心组件 |
|---|---|---|
| /workspace | 素材工作台 | FilterBar、SkuPicker、AssetSetGroup、AssetGrid、ApModuleCard、BatchToolbar、TagFilter、PreviewDrawer |
| /products | 产品资料 | ProductSheet、CellEditor、PasteParser、ImportPreview、BulkSave |
| /assets | 全部素材 | FilterBar、AssetGrid（唯一 asset）、UsageDrawer |
| /inbox | 未归类 | 多选、归类弹窗、明确目标 |
| /references | 参考图 | 共用网格、标签及复用 |
| /tags | 标签管理 | 创建、重命名、合并、删除影响预览 |
| /trash | 回收站 | 来源位置、恢复预览 |
| /sources | WPS 数据源 | SourceConfig、AuthStatus、MappingEditor、ScheduleEditor、SyncLog、ConflictTable |
| /automation | AI 接口 | CLI 文档、真实命令示例、任务/审计状态；MCP P1 |
| /settings | 设置 | GridSettings、表格偏好、备份、运行状态 |

参考旧效果图的导航、卡片和信息密度；不得照搬已经取消的上架链接、版本选择器。工作台四项可独立选择，禁止为无选上游而禁用下游。SKU/产品名称在同一搜索框，支持部分或精确数字 SKU、产品名；候选及选中值均显示 **SKU · 产品名称**，SKU 优先。筛选写入 URL query，便于返回、复制和重开。

| 品类 | SKU / 产品名称 | 使用场景 | 当前使用 ASIN |
|---|---|---|---|
| 全部或指定品类 ▾ | 24118863320 · 长1200x宽600x高1861，5层两围栏 ▾ | 车库架 ▾ | 全部/具体 ASIN/未关联 ▾ |

当选中 SKU 尚无图片时仍显示可导入/归类入口。结果按素材组简洁展示 SKU、产品名称、场景及当前 ASIN[]、未关联；组内主图、A+、配图、其他。组标题 ASIN 快捷编辑不是新增筛选层级。导入可直接指定 SKU/场景、自动建轻量组。产品资料的「打开素材」直接带入品类与 SKU 条件。

### 7.2 浏览、标签及批操作

- 普通图片与 A+ 共用可配置网格组件；每个 A+ 模块并列双端或按窄屏自适应。缺端可保存并提示，每端单独预览/打标/替换；保留模块顺序与长图预览。
- 多选支持单张、当前已加载页、明确的整个筛选结果快照；显示选中数量，改变条件要提示或清空无效选中。批量标签对唯一资产 ID 去重。选中区域不能默认影响其他组。
- 允许组内拖动排序；过滤后如不能明确全部排序范围应禁用或打开完整顺序编辑。修改前确认目标组以及受影响 ASIN。
- 原始文件名、真实尺寸、源图预览、全标签和当前使用位置在详情中可见；参考图、未归类同样可打标。全库默认唯一资产展示，能定位到对应组。
- 上传/同步/导出明确进度、成功/失败、重试；无匹配空状态、图片缺失、未授权均有真实提示，不放空白无效按钮。

### 7.3 布局参数集中管理

初始示意值（非最终列数限制）：

~~~json
{
  "normal": {"mode":"columns","columns":6,"target_width_px":170,"min_card_px":100,"gap_px":12},
  "ap": {"mode":"columns","columns":3,"target_width_px":300,"min_card_px":220,"gap_px":12},
  "view":"grid"
}
~~~

单一默认配置源 settings/view_defaults，代码仅 fallback，用户变更 PATCH /settings 保存。固定列数模式按列数与最小宽度响应式降列；自动密度模式由目标像素宽度计算列数，互斥。普通 A+ 独立设置，重启恢复；调整不改变排序、选择或原图。

显示 img 使用真实 display_width/display_height，CSS width:100%、height:auto 或相同宽高比容器。标题/标签单独布局，绝不 cover 裁切或把整卡强制为 1:1。混合比例允许图片区高度不同。

| 原图 | 显示宽 240 CSS px 时 |
|---|---|
| 900×900 | 240×240 |
| 1464×600 | 240×约 98.36 |
| 1200×900 | 240×180 |

A+ PC/Mobile 每端各用真实比例。浏览采用缩略图懒加载，并用元数据预留空间；预览才下载原图。Playwright 检查实际 DOM bounding box、四角完整、不同宽度布局，不能仅检查 CSS 文本。

---

## 8. ZIP 导出、备份与恢复

### 8.1 导出

- 先明确选中素材组、具体 ASIN（带上下文）或 item IDs。若 ASIN 多上下文冲突，要求明确目标或按组分包；不悄悄混合。未关联图也可导出；共享组显示全部使用 ASIN，指定 ASIN 导出标识目标 ASIN。
- 文件名：SKU_场景_ASIN或未关联_组短ID_导出时间.zip；包内按组/类型/顺序/端别生成安全路径，防止非法路径、同名覆盖和 ZIP path traversal。
- 原图字节原样加入，不调用转码或裁图；CSV 清单 UTF-8 BOM，列包含品类、产品、SKU、场景、目标 ASIN、当前使用 ASIN 列表、素材组 ID、asset_id、类型、顺序、A+ 模块/端别、原文件名、原始尺寸、包内路径、SHA-256，安全转义公式及 CSV。
- 导出作业持久化，提交导出计划时冻结已确认的 asset ID、包内路径、类型/顺序、ASIN 和原图 hash 于任务 payload，后续改动不改变本次导出。先检查实际文件，暂写 ZIP，检查清单及文件 hash，成功后原子交付；失败不交付损坏包。A+ 纵向长图按端别、模块顺序生成独立派生图，源文件不动，缺端提示。

### 8.2 备份/恢复

- 获取一致性数据快照或短暂写入屏障；使用 SQLite backup API，不仅复制正在使用的 .sqlite 文件。按快照的 storage_key 收集原图；manifest 包含 schema revision、时间、DB/原图哈希、记录数量和一般配置。缩略图是可重生成缓存。凭证不明文入包。
- 验证备份 DB integrity_check、foreign_key_check、原图存在及 hash，才标可恢复；任务失败有报告。
- 恢复须停服务、获锁、先备份现库，解压到临时数据目录，验证兼容性和全部文件后受控切换；失败退回原目录。WPS 凭证丢失需重新授权。不得直接覆盖正式目录。
- 每次迁移先备份；在测试副本验证迁移及回滚；开发 AI 不删除现有数据库解决迁移。

---

## 9. WPS 自动同步真实落地方案（R07）

### 9.1 可行性关卡（A01）

需验证用户实际使用的一份 WPS 在线表格和一份多维表格、账号/租户类型、可创建应用和授权的方式。记录 docs/wps-probe.md：

- 实际文件类型、只读 scope、合规授权回调配置、文件 ID / 工作表或数据表 / 视图 ID。
- 真实字段名/字段类型、样例条数、获取全部记录的证据；普通表格数字/文本 SKU 返回形式，多维表 record ID/字段 ID。
- 探测权限不足、限流、token 过期及刷新/重新授权时的行为。只读取授权范围，不改实际 WPS 文档。
- 账号权限不足、回调不可用等障碍必须真实标记 blocked。只保留临时手动导入不能算自动同步完成。其他非依赖任务照常实现。

### 9.2 官方 API 基准（已核对 2026-12-09，实施时复核）

WPS 365 传统表格、智能表格、多维表格类型不同，API 路径、权限不能互用。下列路径为正式读取基准，参数、响应、签名、限额以官方文档以及真实测试为准。

| 类型 | 官方读取端点（base https://openapi.wps.cn） | 只读权限/用途 |
|---|---|---|
| 传统在线表格 | GET /v7/sheets/{file_id}/worksheets | kso.sheets.read；工作表发现 |
| 传统在线表格 | GET /v7/sheets/{file_id}/worksheets/{worksheet_id}/range_data | kso.sheets.read；按 0 基行列四边界分块读取 |
| 多维表格 | GET /v7/coop/dbsheet/{file_id}/schema | kso.dbsheet.read；数据表/字段/视图发现 |
| 多维表格 | POST /v7/coop/dbsheet/{file_id}/sheets/{sheet_id}/records | kso.dbsheet.read；page_token 遍历，字段 ID 映射 |
| 智能表格（如实际用户文档属于此类型） | GET /v7/airsheet/{file_id}/worksheets/{worksheet_id}/range_data | kso.airsheet.read；独立适配器 |

开发 AI 打开对应官方文档核对：

- [WPS 服务端 API 能力概览](https://open.wps.cn/documents/app-integration-dev/wps365/server/introduce)
- [授权概述](https://open.wps.cn/documents/app-integration-dev/wps365/server/certification-authorization/summary)
- [用户授权流程](https://open.wps.cn/documents/app-integration-dev/wps365/server/certification-authorization/user-authorization/flow)
- [传统表格：获取单元格选区数据](https://open.wps.cn/documents/app-integration-dev/wps365/server/sheets/rangedata/get-range-data)
- [多维表格：获取 Schema](https://open.wps.cn/documents/app-integration-dev/wps365/server/dbsheet/get-schema)
- [多维表格：列举记录及分页](https://open.wps.cn/documents/app-integration-dev/wps365/server/dbsheet/records/list-record)

优先采用实际账号支持的官方用户授权：申请最小读取权限、配置回调、验证 state、单次 code 在后端换令牌、按官方规则安全刷新并处理 refresh_token 轮换。若实际企业自建应用获管理授权则使用对应官方模式。不能凭分享 URL 推断 API 授权，不能模拟登录、长期保存账号密码。若回调不接受 localhost，记录限制并采用获得授权的官方方式，不以此擅自暴露本地 app。请求是否签名 KSO-1 按接口及安全配置核验，不猜测 token、签名、错误码。

### 9.3 适配器接口和读取规范

~~~python
# 接口契约示意；实现时声明 DTO 及 Protocol 类型。
class SourceAdapter(Protocol):
    def test_connection(self, config) -> ConnectionResult: ...
    def discover_schema(self, config) -> SourceSchema: ...
    def read_pages(self, config) -> Iterator[SourcePage]: ...
    def normalize(self, raw, mapping) -> NormalizedRecord: ...
~~~

- WpsSheetAdapter / WpsDbSheetAdapter 分离；若实际类型为智能表格则增加 WpsAirSheetAdapter。MockAdapter 仅供开发测试且明确标识，不能在正式页面冒充连接。
- 普通表格配置 header row、映射列、扫描范围；初始 500 行/块（依据实测限制调整）、范围可配置（初始上限 10000 行）；不能遇到空行停止，真正接近上限提醒扩展。使用官方可读边界，避免越界。
- 多维表格使用稳定 record ID、field ID；page_token 遍历至结束。字段内容按真实文档解析，检测重复 token、字段缺失或异常分页。普通表格用 SKU 作外部匹配锚点，行号仅诊断；记录型来源若同 record ID 的 SKU 改号，生成冲突不自动重绑。
- HTTP 超时、429 等可恢复错误有界重试（初始 3 次，指数退避）；默认每 app/source 适度限流（初始不超过 4 req/s，按真实限制调整）。401 尝试授权刷新，失败标重新授权；403 不绕过。固定官方 host、校验 TLS、不将密钥转发任意 URL。
- 全部页读取成功、字段及范围校验通过后才完成快照与差异计划。分页中断、缺字段、视图失效、外部读失败不提交损坏快照，保留上次成功数据。
- 首版全量拉取后差异比较，不依赖尚未确认的增量事件 API。来源自动同步只改映射授权的本地产品字段，不动图片/场景/ASIN/标签，也不写回 WPS。

### 9.4 三方比较和字段权威

用户在配置中映射 category/product_name/sku_code，其他可选；每字段设置 insert_only/sync/local_only、来源优先级（数字越高优先）、是否允许空值覆盖（默认否）。

| 条件（L=本地，B=上次接受基准，E=外部） | 结果 |
|---|---|
| 有效新 SKU，本地不存在 | 按新增策略建稳定记录 |
| E=L | unchanged，更新必要来源见到状态 |
| L=B、E 改变且允许更新 | 更新 L=E，保持 ID |
| E=B、L 改变 | 保留本地编辑 |
| L/E 均改变且不同 | 记录冲突，保留本地 |
| 无 B、已有 L 不同 E | 默认冲突，除非明确已配置字段权威 |
| 空值、缺列、源记录消失 | 默认不覆盖/不删除；成功全量后可标记未见 |
| 两来源给出不同值 | 明确优先级决定；同级/未知则冲突 |

每次同步持久化源、任务、拉取/新增/更新/无变化/冲突/失败数、必要前后值。冲突面板采用本地/外部/忽略，重新验证修订号、明确更新接受基准。重复运行不重复新增，不把未解决冲突视为成功覆盖。

### 9.5 调度器与 runner

- schedule_kind: manual/interval/daily；interval_seconds、local_daily_time、timezone、next_run_at，初始允许 15 分钟及以上/每小时/每天。统一 UTC 存储，显示来源时区。
- 后端 scheduler 每 30 秒读取启用且到期来源，通过短事务领取任务；jobs 的同源活跃唯一索引防止重叠。手动/计划由同一入口启动，preview 不改主数据，apply 执行已确认策略。
- runner 持久化 queued/running/succeeded/partial/failed/interrupted、progress、lease、attempts。一个 writer 流程及有限 I/O 并发；网络工作不占用 DB 写事务。重启后将超时任务标 interrupted，安全清理/重试，绝不无限循环。
- 网页关闭、服务仍在运行时继续调度；电脑关机后恢复只补一次，不堆积历史次数。日志显示下次、最后成功/尝试、不全可恢复错误。
- 定时真实验收：用户对授权源新增/修改一条测试记录，下一次运行准确新增/更新；同表重复不新增；源行删除不删本地；授权失效、分页中断均报告。真实测试不得擅自编辑用户正式表。

## 10. AI 接口、安全及 CLI 实施（R08）

### 10.1 CLI 契约

首版交付可运行的 assetctl 命令（pyproject console_script 注册），通过真实本地 HTTP API 调用业务服务；子命令帮助、结构化 JSON、dry-run、明确提交、任务状态和可重复重试。CLI 自身凭证通过 OS keyring 读取。正常 JSON 输出 stdout、诊断 stderr；退出码 0 成功，2 参数错误，3 权限/认证失败，4 冲突/需要确认，5 服务/任务失败，6 部分失败。长任务返回 job_id，--wait 查询直到终态，超时返回实际状态。

目标命令（正式开发完成后必须可执行；尖括号为需查询得到的 ID，不是固定业务数据）：

~~~bash
# 本机运行
assetctl doctor --json
assetctl serve
assetctl open

# 搜索查询
assetctl products list --q "24118863320" --json
assetctl products list --category "钢制置物架葫芦孔" --json
assetctl asset-sets list --sku "24118863320" --scene "车库架" --json
assetctl assets search --sku "24118863320" --tag "实景图" --json

# 导入预演及提交
assetctl products import --file "./reference/产品资料.xlsx" --dry-run --json
assetctl products commit --batch-id <BATCH_ID> --json

# 上传、归类、关联，明确预演/提交
assetctl assets upload --file "./sample.webp" --json
assetctl asset-sets create --scene-id <SCENE_ID> --json
assetctl asset-sets attach --set-id <SET_ID> --asset-id <ASSET_ID> --type main --dry-run --json
assetctl operations commit --plan-id <PLAN_ID> --confirm --json
assetctl asin assign --set-id <SET_ID> --asin B0DEMO4709 --dry-run --json
assetctl tags add --asset-ids-file "./selected.json" --tag "已审核" --dry-run --json

# 同步与导出
assetctl sources list --json
assetctl sources sync --id <SOURCE_ID> --dry-run --json
assetctl sources sync --id <SOURCE_ID> --json
assetctl exports create --set-id <SET_ID> --asin B0DEMO4709 --dry-run --json
assetctl exports commit --plan-id <EXPORT_PLAN_ID> --wait --json
assetctl jobs get --id <JOB_ID> --json

# 维护
assetctl backup create --wait --json
assetctl restore preview --backup <BACKUP_PATH> --json
assetctl restore apply --plan-id <RESTORE_PLAN_ID> --confirm
~~~

ASIN B0DEMO4709 仅为测试示意，不自动绑定实际 SKU。提交命令使用稳定 ID、计划 ID、幂等键，禁止自动使用显示名称猜 ID。CLI 支持非交互明确批量范围；风险操作先预演并确认。CLI 可从用户明确指定的文件读取上传数据，不允许服务器任意读本地路径。恢复/迁移是停服务和独占锁下的管理员操作，普通业务命令不绕过服务层。

MCP P1：采用本地 stdio 适配器封装相同 API/Schema，例如 product_list、asset_search、asin_usage_update、source_sync、export_asset_set。沿用权限及计划确认，不提供任意 shell、SQL 或不受限文件访问，不增加第二套服务/DB。若用户明确要求首版 MCP，可提前；必须通过同等无 GUI 端到端测试。

### 10.2 本地授权与安全基线

- 后端仅监听 loopback。首次初始化生成加密安全随机 owner/CLI token 存 OS keyring。无安全凭证后端的正式运行需配置安全方案；不把密钥明文写 .env、JSON、localStorage。
- assetctl open 用已认证 POST /session/launch 换取短时一次性 nonce；浏览器 fragment 中传 nonce（不是主 token），POST /session/exchange 后立即清除 fragment。服务端签发 HttpOnly、SameSite=Strict 的会话 cookie；nonce 防重放；服务端验证 Host/Origin 与 CSRF 防护。CLI 使用 Bearer。开发 Vite 同源代理显式配置，不 wildcard CORS，不默认对外开放。
- WPS token 仅在服务端使用，不进入前端、CLI 输出、测试快照或日志。日志过滤 Authorization、APPKEY、token、refresh_token、cookie、隐私字段。
- 文件输入路径、媒体读取、ZIP 解压/导出、XLSX/CSV、图片格式必须校验；防路径穿越、公式注入和异常尺寸/内容。WPS HTTP 固定官方 host，不把凭证发送任意 URL。来自外表的数据文本不当 AI 指令执行。
- DB 约束和服务层进行共同权限及业务校验；风险修改及提交前复核 revision，禁止 AI 直接写正式库。
- 审计 actor、channel(web/cli/mcp/scheduler/admin)、request_id、操作目标、变更摘要、结果及时间。记录必要差异，不记录真实凭证。
- 未经授权不 push Git、不部署公网、不操作用户现有正式数据或外部 WPS 文档。任何未来远程、多用户部署需单独授权与安全方案。

### 10.3 无 GUI 验收

只通过 assetctl 在测试库完成：产品导入预览→保存→查询 SKU→创建/查找场景→上传与归类→关联测试 ASIN→组合检索→批量打标预览并提交→导出→验证 ZIP→查询作业。重复请求不重复创建；前端打开后数据一致。真实授权后再从 CLI 触发 WPS 两类同步并检查状态。不得以自动点击网页、写 SQLite 脚本或模拟 JSON 代替此验收。

---

## 11. 开发任务拆分与 AI 执行节奏

TASKS.json 是机器可读任务状态表。每项任务状态只允许 pending / in_progress / blocked / done。AI 按依赖选择可执行任务；每完成一项必须写出改动文件、真实测试命令和结果、证据路径、剩余阻塞。失败修复再重跑；真实 WPS 权限阻塞不停止无关模块，但最终正式交付仍必须真实验收。

| 任务 | 依赖 | 交付/完成关卡 |
|---|---|---|
| A00 工作区/环境检查 | 无 | 识别运行环境、已有代码、材料及测试目录；记录 docs/decisions.md/progress.md；SQL smoke 实测 |
| A01 WPS 真实接入可行性 | A00 | wps-probe.md；普通表+多维表实际授权及读取证据，或明确 blocked；独立于其他开发 |
| A02 骨架和数据基座 | A00 | Git、依赖锁、schema 模型和初始迁移、API/CLI/浏览器认证骨架、运行健康检查、测试命令 |
| A03 产品主数据 | A02 | 统一导入/编辑引擎、产品 Sheet UI、API/CLI、实际 62 条/15 品类、重复和错误处理 |
| A04 图片资产存储 | A02 | 上传、实际尺寸、hash 去重、缩略图/原图、文件引用保护、无损校验 |
| A05 场景/组合/ASIN/筛选 | A03 A04 | 场景、轻量组、ASIN 关联/转移、复用/替换/排序/移出、准确交集查询 |
| A06 工作台 UI | A05 | 四项筛选 SKU/产品名合一、组视图、原比例、独立布局、A+ 双端、预览及产品页跳转 |
| A07 标签/全库/批操作 | A05 A06 | 标签管理、多选、组合搜索、去重、未归类/参考图、回收站/恢复 |
| A08 ZIP/A+ 导出 | A04 A05 | 指定组/ASIN 打包清单和原图校验、双端长图及失败恢复 |
| A09 WPS 接入与调度 | A01 A03 | 正式 adapter、映射、runner、三方差异/冲突、真实自动同步，不能用 mock 标 done |
| A10 CLI 全流程及维护 | A03 A04 A05 A07 A08 | CLI 无 GUI 工作流、幂等计划、日志、备份恢复、权限检查；若 A09 blocked，WPS 联调留 A11 |
| A11 集成验收与交付 | 全部 A01–A10 | T01–T28、真实 WPS 双源、性能/安全/恢复/重启、Windows 运行方式与文档全通过 |

A02 开始建设 API/CLI 契约，每个业务模块同时补接口和测试，A10 为联调，不是最后才补 AI 能力。

### 11.1 实施命令目标

在 AI 完成相应项目骨架后以下命令应可执行；本包不是预建应用环境。先判断已有项目，禁止重复初始化/覆盖依赖锁。缺运行时或联网权限时记录实际阻塞。

~~~bash
# A00 检查
git --version
python --version
uv --version
node --version
npm --version
python checks/schema_smoke.py

# A02 首次准备 pyproject、锁文件；仅初次 lock，之后使用锁定版本
uv python pin 3.12
uv lock
uv sync --locked --group dev

# 首次建立 frontend 后 npm install 生成 lock；后续复现：
cd frontend
npm ci
npm run build
cd ..

# 先设置 ECOM_DATA_DIR 为独立开发或测试目录
uv run alembic upgrade head
uv run pytest -q
uv run assetctl doctor --json
uv run assetctl serve
~~~

Windows PowerShell 开发示例（在项目根）：

~~~powershell
$env:ECOM_DATA_DIR = "$PWD\.dev-data"
uv run alembic upgrade head
uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 8765 --workers 1
# 新终端，进入 frontend 再运行 npm run dev
~~~

交付测试入口：

~~~bash
uv run pytest -q
uv run pytest -q backend/tests/contracts
cd frontend
npm run typecheck
npm run test
npm run build
npm run test:e2e
~~~

A02 创建所需 scripts 及配置；Playwright 浏览器按官方方式在授权网络中准备。未执行的测试如实标记，不静默 skip 成功。项目首次运行站点与 CLI 均能访问同一测试库；生产构建后 FastAPI 服务 frontend/dist。

---

## 12. 验收测试映射（必须真实执行）

PRD V1.5 的 T01–T28 是首版业务验收，不因为技术实现改变而删除。下表测试名为目标用例，AI 实际创建并运行，留日志/截图/JSON 报告；不要把文件存在当通过。

| 验收 | 任务 | 主要测试/证据 |
|---|---|---|
| T01–T03 | A03 | test_import_actual_workbook：62/15、重复新增 0、前导零、更新/冲突/错误 |
| T04 | A05 A06 | test_sku_picker：SKU 或名称找到同一 ID、同时显示、非强制级联 |
| T05 | A05 | test_asin_scope：不同 ASIN/场景、未关联；无链接/版本表 |
| T06 | A04 A05 | test_asset_reuse：原图 hash 单份，组合替换不影响其他组合 |
| T07 | A05 | test_shared_asin_transfer：共享影响、单 ASIN 拆分/转移、原组不变、原子事务 |
| T08 | A06 | test_grid_preferences：普通/A+ 独立列数和尺寸、自动/固定、重启与选择保留 |
| T09 | A04 A06 | test_image_ratio：900×900、1464×600、1200×900、竖图在网格不同列数下 DOM 实际比例、四角和标题区 |
| T10–T11 | A07 | test_tags_and_search：单图/批量增删标签、AND/OR、同一组交集、去重 |
| T12 | A04 A07 | test_trash_restore：引用/封面禁止删除、恢复位置、无引用安全软删 |
| T13 | A05 A08 | test_ap_modules：PC/Mobile 配对、缺端、排序、长图原图不改 |
| T14 | A08 | test_export_zip：两个 ASIN 与未关联分别包、CSV/顺序/原图 SHA256 正确 |
| T15 | A10 A11 | test_backup_restore：重启、实际备份恢复、迁移前后引用和哈希 |
| T16–T17 | A01 A09 | 真实 WPS 双表授权、schema、完整记录读取和映射，非 mock |
| T18 | A09 | 真实新增/修改后自动同步、网页关闭后服务继续、恢复补一次 |
| T19–T20 | A09 | test_wps_conflicts：三方比较、分页失败、删除/无权限/429、幂等，保护快照 |
| T21–T24 | A10 A11 | CLI 无 GUI 全流程、JSON、计划预演/确认/重试、权限保护、job 和真实同步 |
| T25–T26 | A03 A06 | Playwright 从原表生成 TSV 62 行直接粘贴，带/不带表头；筛选后编辑、撤销、SKU 保真 |
| T27 | A06 | 四项可选筛选、SKU/产品名一条、首次导入可无 ASIN、已取消功能不回流 |
| T28 | A03 A09 | WPS 产品更名或品类变更，同一 SKU ID，图片/场景/ASIN 关联完整 |

### 12.1 技术验收额外关卡

- schema：PRAGMA integrity_check=ok、foreign_key_check 空；同场景 ASIN 重复、跨组 A+、被引用原图删除等约束确实拒绝。
- 文件：上传所获 hash 与导出逐文件一致；数据库引用与原图文件完整；中断可重试或清理 staging。
- API：OpenAPI 及 CLI/前端契约一致，参数化查询；预演不写目标，过期或 revision 冲突拒绝；同请求重试不重复。
- 性能：在测试库生成至少 1000 SKU、10000 素材元数据，记录查询及浏览耗时、设备、缓存条件；建议热缓存元数据筛选 P95 <500ms，实际不达标需分析/记录，而非宣称已达标。大批上传/同步/导出有真实进度，网格不加载全量原图。
- 安全：未经认证的写调用拒绝，越权、恶意路径、ZIP、公式、异常图片、假格式 ASIN、并发重试均有测试；日志/安装包无凭证。
- 视觉：1440×900 与较窄窗口截图，SKU/产品名充分可识别，四项非强制筛选；改变普通/A+ 设置后即时生效、混合比例不裁切不拉伸。
- 最终实际验收：WPS 权限未取得、浏览器不具备、测试未运行或打包未跑，均不得标记 P0 done。

---

## 13. 改版、质量与最终交付

### 13.1 开发 AI 纪律

- 路由薄、服务层校验统一、repository 参数化访问、DTO 类型化、前端组件分离展示/业务；使用 Python lint/type 与 TypeScript typecheck、锁文件。应按功能小步提交并运行回归，不未经授权 push/reset/rebase。
- 不硬编码示例产品或示例 ASIN，不通过注释或跳过测试、吞异常、永远成功的 mock、纯视觉完成来让检查通过。
- TASKS.json 记录任务状态、阻塞、证据；docs/progress.md 记录实际成果、剩余事项和下一项；docs/decisions.md 记录变更与迁移影响。每一轮 AI 接手均读取现状后续做，避免重复搭建。
- 任何重大改版先盘点模块、数据迁移及备份，验证新老引用；不因 UI 下线自动删除历史原文件。不为个人项目引入复杂架构。

### 13.2 风险及回退

| 风险 | 出现时处理 |
|---|---|
| WPS 账号/回调/文档权限不足 | A01/A09 blocked、明确需要授权或官方可用方式；手动导入兜底但不能代替自动同步验收 |
| Excel 数字 SKU 已失真 | 显示行号和不可无损恢复原因，请核对源表，不猜测 |
| 共享原图或共享 ASIN 误修改 | 独立 item、共享影响计划、事务转移、原图不可覆盖 |
| 断电/文件和 DB 不一致 | staging、幂等回收、完整性检查及一致性备份 |
| 大量图片卡顿 | 分页/虚拟化/懒加载缩略图、后台任务；按实测优化 |
| AI 重试越权/重复/覆写 | 稳定 ID、预演、确认、幂等、revision、操作审计 |
| 未来破坏性改版 | 模块边界、迁移和回滚；原数据保护、自动回归 |

### 13.3 开发完成后的交付清单

- 可运行源代码、锁文件、Alembic 迁移、Windows 可复现启动/停止、健康检查。
- 完整测试命令、结果文件及 WPS 双来源真实脱敏验证证据。
- 用户操作说明：存储目录、产品粘贴/导入、工作台筛选、归类与 ASIN、打标、布局、导出、WPS 连接/自动同步。
- CLI 可执行命令与 OpenAPI、错误码、备份恢复、升级/回滚说明。
- 当前版本完成范围、P1/P2 未做内容、真实未解决阻塞及扩展边界。

**P0 交付终点：** 用户本地正常启动；直接粘贴或自动同步产品资料；按 SKU 或名称快速定位图片并组合筛选；正确维护当前 ASIN、批量打标、原比例浏览、可靠导出；CLI 与 UI 结果一致；后端运行时定时同步，重启保存完整数据。真实通过 R01–R08 和 T01–T28 后才宣称正式完成。

---

## 14. 交给开发 AI 的首条指令（可直接复制）

> 你是本项目实施负责人。阅读 AGENTS.md、实施方案、TASKS.json、schema.sql 以及 reference 中 PRD V1.5、原型和产品表。按照任务依赖从 A00 开始真正创建/改造项目、运行数据库迁移、逐项执行测试并更新任务状态；不要在列计划后停止。使用本方案固定技术栈；产品名称与 SKU 一一对应，四项独立组合筛选，ASIN 直接关联素材组，禁止上架链接/素材版本。CLI 调用统一后端，不直接改库。WPS 真实授权/读取单独验证，缺权限则真实记录阻塞并继续其他任务，不以模拟替代正式验收。每完成一项附真实测试和改动证据，全部 P0 验收通过才能宣告交付。未经授权不删除正式数据、不写外部 WPS、不部署公网，不添加未要求的新模块。


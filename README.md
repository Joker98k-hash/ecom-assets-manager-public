> 本仓库是**公开镜像**：只含源码与通用文档，真实产品资料（reference/ 下的 SKU 表与 PRD）不在其中。

# 电商素材管理系统（ecom-assets）

本地优先的 Amazon US 电商素材与产品资料管理应用。后端 FastAPI + SQLite，前端 React/Vite，
CLI 与 UI 共用同一业务服务与校验；不实现上架链接、素材版本、定稿/历史版本、多站点等已取消业务。

业务基准：《reference/电商素材管理_应用开发需求说明.md》V1.5；实施基线：《电商素材管理_AI落地执行方案.md》。
当前状态见 `docs/progress.md`、`TASKS.json`、`docs/acceptance.md`。

## 安装版（团队使用，推荐）

不需要装 Python/Node，下载安装包即可：

1. 打开 [Releases](https://github.com/Joker98k-hash/ecom-assets-manager/releases)，下载最新的
   `EcomAssetsManager-Setup-<版本>.exe`；
2. 双击安装（按当前用户安装，不要求管理员权限）；
3. 桌面只有一个「电商素材管理」图标，**双击即打开应用窗口，关闭窗口即退出**——
   不需要额外的「停止」快捷方式，也不会常驻后台。

说明：

- 窗口是应用自带的（WebView2），**不经过外部浏览器**；服务只监听 `127.0.0.1`，数据不出本机。
- 业务数据在 `%LOCALAPPDATA%\EcomAssetManager\data`，**卸载不会删除**；重装或升级后数据仍在。
  要彻底清除请手动删除该目录。
- 升级：直接安装新版本覆盖即可，无需先卸载。
- 排障：`%LOCALAPPDATA%\EcomAssetManager\data\logs\desktop.log`。
- 极少数未更新过的 Windows 10 可能缺 WebView2 运行时，安装包会检测并自动安装（自带引导程序）。

> 下面的「快速开始」是**源码开发**方式，供改代码或调试使用，团队日常使用请用上面的安装包。

## 快速开始（Windows）

推荐使用桌面快捷方式（无控制台窗口，双击即启动服务并打开已登录的浏览器）：

```powershell
# 一次性创建/更新桌面快捷方式（项目目录移动后重新运行即可）
powershell -ExecutionPolicy Bypass -File .\scripts\install_shortcut.ps1
```

之后桌面会出现：

- **电商素材管理**：启动本地服务（后台隐藏运行）并自动打开浏览器；服务已在运行时仅打开浏览器。
- **电商素材管理 - 停止**：停止后台服务。

也可手动启动：

```powershell
# 依赖（首次；本机为网络可达性使用清华镜像锁定，见 docs/decisions.md）
uv sync --locked --group dev
cd frontend; npm ci; npm run build; cd ..

# 数据目录：开发/测试必须使用独立目录（默认 %LOCALAPPDATA%/EcomAssetManager/data）
$env:ECOM_DATA_DIR = "$PWD\.dev-data"

# 迁移 + 启动（自动完成迁移、单实例锁、后台 runner/调度器、初始化 owner token）
uv run assetctl serve
```

新电脑可一条命令完成“依赖 + 前端构建 + 桌面快捷方式”：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

浏览器打开 http://127.0.0.1:8765 。浏览器会话通过一次性 nonce 建立：

```powershell
uv run assetctl open      # 用已认证 nonce 打开浏览器（无需复制 token）
```

只监听 loopback；同一数据目录只允许一个服务实例（单实例锁）。快捷方式启动日志在
`%LOCALAPPDATA%\EcomAssetManager\logs\`（`launch-*.log` / `serve.err.log`），启动失败时可查看。

## 远程仓库与换机使用

- 私有仓库（代码/文档/测试）：<https://github.com/Joker98k-hash/ecom-assets-manager>
  - 主分支 `main`；交付标签 `v0.1.0-scope-delivery`、`v0.1.1-desktop-shortcut`。
  - **仓库不包含业务数据**：`.dev-data/`、数据库、原图、缩略图、导出、备份、日志、`.venv/`、`node_modules/`、`dist/`
    均被 `.gitignore` 排除；每台电脑使用自己的本地数据目录。
- 换到新电脑：

```powershell
git clone https://github.com/Joker98k-hash/ecom-assets-manager.git
cd ecom-assets-manager
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

私有仓库首次克隆需要 GitHub 登录（浏览器授权）或 Personal Access Token；也可用 GitHub Desktop / VS Code 克隆。
- 迁移业务数据（推荐，含原图/标签/组/ASIN）：旧机执行 `uv run assetctl backup create --wait --json`，
  把 `backups/<backup_id>` 复制到新机同一数据目录后，先停止服务再：
  `uv run assetctl restore preview --backup <备份目录>` → `uv run assetctl restore apply --plan-id <ID> --confirm`。
- 提交前自检：`uv run pytest -q`、`cd frontend; npm run typecheck; npm run test; npm run build`。

## 常用命令

```powershell
uv run assetctl doctor --json             # 环境/迁移/认证/前端构建自检
uv run pytest -q                          # 后端单元/集成/契约/规模测试
uv run pytest -q backend/tests/contracts  # API/CLI 契约
cd frontend; npm run typecheck; npm run test; npm run test:e2e

# 产品资料（真实 62 SKU / 15 品类）
uv run assetctl products import --file ./reference/产品资料.xlsx --dry-run --json
uv run assetctl products commit --batch-id <BATCH_ID> --confirm --json
uv run assetctl products list --q 24118863320 --json

# 素材 / 素材组 / ASIN
uv run assetctl assets upload --file ./sample.png --json
uv run assetctl asset-sets list --sku 24118863320 --json
uv run assetctl asset-sets attach --set-id <SET_ID> --asset-id <ASSET_ID> --type main
uv run assetctl operations commit --plan-id <PLAN_ID> --confirm --json
uv run assetctl asin assign --set-id <SET_ID> --asin B0DEMO4709 --no-dry-run --confirm --json

# 导出 / 备份
uv run assetctl exports create --set-id <SET_ID> --no-dry-run --confirm --wait --json
uv run assetctl backup create --wait --json
```

所有写操作走“预演 → 确认提交”（`/operations/preview` + `/operations/{plan_id}/commit`），支持幂等键；
CLI 退出码：0 成功、2 参数错误、3 认证/权限、4 冲突或需要确认、5 服务/任务失败、6 部分失败。

## 目录结构

```
backend/app/            FastAPI 应用
  api/v1/               REST 路由（薄层）
  domain/               业务服务：products/imports/scenes/asset_sets/assets/tags/search/trash/export
                        s/sources/jobs/maintenance
  infra/                存储（内容寻址/哈希/路径安全）、WPS 适配器、缩略图
  worker/               持久化作业 runner + 定时调度
  cli/                  assetctl
  db/                   SQLAlchemy 模型、连接 PRAGMA、DDL、Alembic 调用
backend/migrations/     初始迁移（与根 schema.sql 语句级一致，触发器/部分索引由迁移创建）
backend/tests/          unit / integration / contracts（含真实 XLSX、CLI 全流程、备份恢复、规模性能）
frontend/src/           React SPA（产品资料、工作台、全库、标签、回收站、设置等）
docs/                   决策、接口契约、进度、WPS 探测、验收报告
reference/              PRD、旧原型（仅视觉参考）、真实产品资料
```

## 数据与安全

- 数据目录：`db/app.sqlite3`、`originals/<sha 前缀>/<sha256>.<ext>`（内容寻址、原图不可变）、
  `thumbnails/`、`tmp/`、`exports/`、`backups/`、`logs/`。支持 `ECOM_DATA_DIR` 指向本地其他磁盘；
  拒绝 UNC/网络共享路径。
- 原图按 SHA-256 去重、原文件不转码；缩略图独立生成（WebP，最长边 640，保持比例与 EXIF 方向）。
- 凭证：owner token 只存 OS Keyring（Windows Credential Manager）；WPS token 只在服务端使用，
  不进入前端/CLI 输出/日志。测试凭证通过 `ECOM_TEST_MODE=1` + `ECOM_OWNER_TOKEN` 注入，
  正式运行不接受该变量。
- 备份使用 SQLite backup API 获取一致性快照并收集原图哈希；恢复是停服务 + 独占锁管理员操作，
  先备份现库、校验后受控切换，失败回退。缩略图为可重生成缓存，不进备份包。
- API 契约与错误码见 `docs/api-contract.md`；决策与迁移影响见 `docs/decisions.md`。

## WPS 自动同步现状（重要）

代码已实现普通表格/多维表格/智能表格适配器、字段映射、三方差异与冲突、持久化同步任务与
interval/daily 调度、同源并发保护与失败重试；但**真实 WPS 授权尚未取得**（缺 client_id/secret、
授权回调与真实文档 ID），因此 T16/T17/T18/T24 真实验收未通过，A01/A09 在 `TASKS.json` 中记录为
blocked，详见 `docs/wps-probe.md`。Mock/HTTPTransport 测试不能替代真实接入验收。
用户完成授权后需：配置 `ECOM_WPS_CLIENT_ID/SECRET/REDIRECT_URI` → `POST /sources` 创建来源 →
`POST /sources/{id}/test` 验证 → 配置映射与 `schedule_kind` → 手动/定时 sync。

## 已知范围与未做项

- P0 已覆盖 R01–R08（除真实 WPS 授权验证外）；P1（文件名/目录批量匹配、常用筛选保存、导入批次撤销、
  MCP 适配器）与 P2（AI 读图打标等）未在首版实现。
- P0 不提供素材永久删除（仅软删回收站）；不提供多租户/公网部署。

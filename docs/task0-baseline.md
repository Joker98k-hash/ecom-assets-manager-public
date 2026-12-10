# 任务 0｜复现与验收基线

记录时间：2026-12-10　执行人：AI Dev

## 1. 工作区与版本

| 项 | 实测值 |
|---|---|
| 分支 | `main`（追踪 `origin/main`） |
| HEAD | `ff5b1c6 feat(workspace): 图片与 A+ 模块排序即时生效，不再弹确认（0.2.11）` |
| 工作区差异 | 仅 `uv.lock`（1 行，项目版本号） |
| `pyproject.toml` version | `0.2.11` |
| `uv.lock` 中 `ecom-assets` version | `0.2.11` |

方案 §2.3 指出公开镜像 `ff37469` 的 `pyproject` 为 0.2.11、`uv.lock` 记录 0.2.10。**当前分支已修复**：两处均为 0.2.11；
工作区里 `uv.lock` 的改动正是该修复，尚未提交。依赖集合未变化（仅版本行）。

工具链：uv 0.13.5、Node v22.22.1、Python 3.12.13（uv 管理）、Git 2.52。

## 2. 隔离测试环境

- 隔离数据目录：`D:\Agent Sandbox\ecom-testdata`（与正式库 `%LOCALAPPDATA%\EcomAssetManager` 完全分离）
- 测试开关：`ECOM_TEST_MODE=1`、`ECOM_OWNER_TOKEN=test-owner-token-000000`（仅隔离环境）
- 正式库与正式原图本轮未读写

命令与结果：

```
uv run python checks/schema_smoke.py
→ PASS: SKU string, one-record identity, duplicate constraints, ASIN scope,
   shared asset, A+ pairing, reference protection and per-source sync exclusion.
→ exit 0
```

## 3. 现有相关测试基线

```
uv run --frozen pytest -q \
  backend/tests/integration/test_shared_asin_transfer.py \
  backend/tests/integration/test_ap_modules.py \
  backend/tests/integration/test_export_zip.py \
  backend/tests/contracts
→ 28 passed, 1 warning in 27.04s（exit 0）
```

说明：既有用例全绿，但**未覆盖**方案 §2.5 列出的 5 个入口现象，也未覆盖 §2 「另有两处」的源码缺陷。下文为逐项核对结果。

## 4. 源码核对：方案点名的两处缺陷

### 4.1 拆分后仍用源组 ID（确认存在）

- `backend/app/domain/asset_sets/service.py:782 apply_replace`
  - 第 789 行 `item = session.get(ImageSetItem, payload["item_id"])`
  - 第 790 行 `if item is None or item.image_set_id != target_set.id` → `raise NotFound(ITEM_NOT_FOUND)`
  - `target_set` 在 split 后是新组（第 788 行 `_materialize_target_set`），而 `payload["item_id"]` 是**源组**的 item →
    换图在拆分路径上必然抛 `ITEM_NOT_FOUND`。缺少「源 item → 新 item」映射。
- `backend/app/domain/asset_sets/service.py:699 apply_attach`
  - 第 706 行 `_validate_attach_assets(session, target_set, payload["assets"])`
  - 第 717 行 A+ 行写入 `module_id=entry["module_id"]`
  - 校验要求模块归属 `target_set.id`（同文件 648 行），split 后 `module_id` 仍指向源组模块 →
    必然 `INVALID_MODULE`。缺少「源 module → 新 module」映射。
- 已有的映射能力仅存在于克隆阶段：第 547/559/570 行 `module_map` 在 `_materialize_target_set` 内建立，
  但**未回传给 apply_attach/apply_replace**，也未覆盖 item 级别的映射。

### 4.2 批量归类初始类型写死（确认存在）

- `frontend/src/components/AssetLibraryView.tsx:427`
  `existingAssets={[...selection].map((assetId) => ({ asset_id: assetId, type: "extra" as const }))}`
  → 批量归类一律以 `extra` 进入预演，用户在对话框里改选后是否真正落库为所选类型，交付时需用新测试断言。

## 5. 方案 §2.5 五个入口现象的当前状态

| 入口 | 结论 | 依据 |
|---|---|---|
| 工作台第二组 → 上传：SKU 未带入、预览指向第一组 | 代码确认 | `AttachDialog.tsx` 提交时用 `GET /image-sets?scene_id=...&limit=1` 取首个组，未使用当前 `set_id` |
| 共享 ASIN 预览：改为单个后仍执行旧全组计划 | 代码确认（待 UI 复核） | `OperationDialog` 以操作名+payload 打开后未绑定请求序号与输入签名，改选后旧预览仍可提交 |
| 共享组新增 A+：需新模块时被服务端拒绝 | 代码确认 | 见 4.1：`asset_set.attach` 只接受已存在且归属目标组的 `module_id`，无 `module_key` 暂存新模块 |
| 上传到新场景并取消：场景/组/模块已写入 | 代码确认 | `AttachDialog.tsx` 在「下一步：预演加入」前就调用 `createScene` / `createImageSet` / `ap_module.create` 并已提交 |
| 生成电脑端 A+ 长图后移动端仍禁用 | 未复现 | 需 Playwright/桌面实测；`ExportDialog` 两端状态依赖同一次预览结果 |

## 6. 本轮未实测项（如实记录）

- 真实工作簿 `reference/产品资料.xlsx` 导入：不在当前工作区，`test_import_actual_workbook.py` 与
  `product-sheet.spec.ts` 无法执行；本轮仅使用合成图片与合成 SKU。
- Playwright E2E：需浏览器与 `.e2e-data`，留待任务 3 界面验收时执行并记录。
- Windows 桌面安装包路径：本轮不涉及发布。

## 7. 结论与下一步

- 基线可用：测试全绿、DDL 冒烟通过、版本一致（uv.lock 版本行待随本轮提交）。
- 任务 1 的改造点已定位到具体行号，可直接进入实现：拆分需产生并回传
  `item_map` / `module_map`，`apply_replace` / `apply_attach` 先按源 ID 校验归属再翻译为目标组 ID；
  同时补齐预览与提交的输入绑定和 revision 复核。

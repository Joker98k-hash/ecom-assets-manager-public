# 任务 1｜共享 ASIN 确认与定向写入（后端映射部分）

记录时间：2026-12-10　分支：`feat/workspace-optimization`

## 1. 本轮完成的改动

| 文件 | 改动 |
|---|---|
| `backend/app/domain/asset_sets/service.py` | `_materialize_target_set` 新增可选 `maps` 参数，克隆时建立并回传 `item_map`（源 item → 新 item）与 `module_map`（源模块 → 新模块） |
| 同上 `apply_attach` | 拆分后先按 `module_map` 把负载里的 `module_id` 翻译成新组模块，再做归属校验与写入 |
| 同上 `apply_replace` | 拆分后先按 `item_map` 把 `payload["item_id"]` 翻译成新组条目，再校验归属 |
| 同上 `apply_replace` 返回值 | 补充 `new_set_id`（拆分时为实际新组，否则 null），与 `apply_attach` 的响应字段一致 |
| `backend/tests/integration/test_split_id_mapping.py` | 新增 2 个集成用例覆盖上述路径 |

未改动：数据库结构、既有 REST 契约字段（仅新增 `new_set_id`）、CLI 契约、正式库与正式原图。

## 2. 缺陷与修复对照

修复前的实际行为（源码核对，见 `docs/task0-baseline.md` §4.1）：

- `apply_replace`：`session.get(ImageSetItem, payload["item_id"])` → `item.image_set_id != target_set.id`
  （split 后 target_set 是新组）→ 必然 `ITEM_NOT_FOUND`，即「选了仅修改所选 ASIN 后换图直接失败」。
- `apply_attach`：`_validate_attach_assets(target_set, payload["assets"])` 要求模块归属目标组
  → split 后 `module_id` 仍是源组模块 → 必然 `INVALID_MODULE`，即「共享组补 A+ 被拒」。

修复后：先按源 ID 校验用户操作的对象确实属于源组（预览阶段已做），提交时用克隆阶段产生的映射
翻译为目标组 ID。映射只依据稳定 ID，不依赖标题、索引或排序号。

## 3. 实际执行与结果

```
# 新增用例
uv run --frozen pytest -q backend/tests/integration/test_split_id_mapping.py
→ 2 passed（exit 0）

# 相关既有套件回归
uv run --frozen pytest -q \
  backend/tests/integration/test_split_id_mapping.py \
  backend/tests/integration/test_shared_asin_transfer.py \
  backend/tests/integration/test_ap_modules.py
→ 13 passed（exit 0）

# 全量后端
uv run --frozen pytest -q
→ 172 passed, 1 failed
  失败项：backend/tests/integration/test_restart_persistence.py::
          test_restart_keeps_business_state_and_migration_is_safe
  单独复跑同用例 → 1 passed（exit 0），判定为全量并发下的环境性抖动，本轮改动不涉及重启/迁移路径；
  留待下一轮在干净环境重复全量以确认。

# 静态检查
uv run ruff check backend → All checks passed
cd frontend && npm run typecheck → 通过
```

## 4. 用例断言了什么

`test_split_replace_rewrites_to_new_set_item`（对应验收矩阵「共享拆分主图」）：

- 建 SKU `000471` / 「47 英寸侧围栏车库架」、场景、共享组「促销组」，主图挂 `asset_a`
- 绑定 `B0UXAUD001`、`B0UXAUD002`
- 预览 `asset_set.replace`（`shared_policy=split`、`selected_asins=[B0UXAUD002]`），断言
  `split_required=true`、`affected_asins=[B0UXAUD002]`
- 提交后断言：
  - 新组 ASIN 只有 `B0UXAUD002`，原组只剩 `B0UXAUD001`
  - 新组主图 `asset_id == asset_b`，原组主图仍是 `asset_a`（原图引用未被改动）
  - 新组条目 ID ≠ 原组条目 ID（确认是克隆行，不是复用源条目）

`test_split_attach_ap_maps_module_to_new_set`（对应「共享拆分 A+」）：

- 共享组建 A+ 模块「承重展示」，PC 端挂图，绑定两个 ASIN
- 预览 `asset_set.attach`：带**源组 module_id**、`device=mobile`、`split`、`selected=[B0UXAUD002]`
- 提交后断言：新组模块 ID ≠ 原模块 ID、新组模块带 PC 图（克隆）与本次移动图、
  原组模块 `mobile is None`（未被写入）

## 5. 尚未完成（任务 1 的其余部分）

以下属于任务 1 但本轮未做，留待后续轮次，不声称完成：

1. 前端「修改全部 N 个 ASIN / 仅修改所选 ASIN」范围选择与业务结果文案（`OperationDialog.tsx`、`SetDetailPanel.tsx`）
2. 预览与提交的输入绑定：请求序号、输入签名、改选即失效旧预览、提交中冻结范围
3. 过期/关联变更时的「重新核对」流程与错误显示
4. 重复确认与响应丢失的计划提交重放（`PLAN_NOT_READY` 路径）
5. `apply_reorder` / `apply_remove_items` / A+ 模块操作在 split 后的 ID 归属检查（同一克隆函数的其余调用点）

## 6. 回滚边界

本轮改动集中在 `asset_sets/service.py` 的两个 apply 与一个私有克隆函数，加一个测试文件；
回滚只需还原该文件与删除测试文件，无数据迁移、无契约破坏。

## 7. 追加：第 5 点（重排/移出/A+ 模块编辑）与全量失败定位

### 7.1 本轮追加改动

- `apply_reorder`：拆分后把 `ordered_item_ids` / `ordered_module_ids` 按 `item_map` / `module_map` 翻译再比对范围
- `apply_remove_items`：拆分后把 `item_ids` 按 `item_map` 翻译再定位
- `apply_ap_module`（rename / remove）：拆分后把 `module_id` 按 `module_map` 翻译
- 新增 `backend/tests/integration/test_split_secondary_ops.py`（3 个用例）

```
uv run --frozen pytest -q backend/tests/integration/test_split_secondary_ops.py
→ 3 passed（exit 0）
uv run ruff check backend → All checks passed
```

### 7.2 全量测试的已知失败（与本轮改动无关，如实记录）

```
uv run --frozen pytest -q
→ 175 passed, 1 failed
   backend/tests/integration/test_restart_persistence.py::
     test_restart_keeps_business_state_and_migration_is_safe
   >  assert settings["view_defaults"]["normal"]["columns"] == 4
   E  assert 6 == 4
```

- 单独执行该文件 → `1 passed`；仅在全量顺序下失败
- 该用例先 `PATCH /settings` 把 `normal.columns` 设为 4，重启子进程服务后读回，实际读回默认值 6
- 判定：**跨用例的测试隔离缺陷**（设置写入与重启后读取落在不同数据目录或设置未持久化），与本轮
  split 映射改动无关（本轮未触碰 settings、迁移与重启路径）
- 处理：不在本任务范围内修，留作独立缺陷；全量通过数不能按 176 宣称，当前为 175 passed / 1 known-failing

## 8. 任务 1 前端部分（范围选择 + 预览绑定 + 业务文案）

### 8.1 改动

`frontend/src/components/OperationDialog.tsx`：

1. **共享范围文案与校验**：改为「修改全部 N 个 ASIN（列出来）」与「仅修改所选 ASIN（复制本组后只改选中的）」；
   split 必须选择 1..N-1 个 ASIN，全选或未选时提示并禁用预演。
2. **预览绑定输入**：以 `{operation, payload}` 的稳定签名作为绑定键；任一输入变化立即作废旧预览与在途请求
   （请求序号递增，乱序返回只接受最新），并显示「旧预览已作废，请重新预演」。
3. **提交守卫**：提交按钮要求 `preview.can_apply` 且预览签名与当前输入一致；提交中冻结范围单选与按钮，
   并用 ref 防连击；提交失败时作废预览并提示「计划已失效或关联变化，请重新预演」。
4. **业务结果文案**：提交按钮显示实际业务含义，例如「仅替换 1 个 ASIN 的主图」「修改全部 2 个 ASIN 的配图」，
   未涉及 ASIN 时显示「当前素材组」。

新增 `frontend/tests/operation-dialog.test.tsx`（3 个用例）。

### 8.2 实测

```
cd frontend
npm run typecheck → 通过
npm run test      → 29 passed（5 个文件；新增 3 个用例）
npm run build     → ✓ built（index-g4Y3EP16.js）
```

新增用例断言：

1. 共享组未选范围时，预演按钮与提交按钮均禁用，且不发起预演请求
2. 选 split + 1 个 ASIN → 预演后按钮文案为「仅替换 1 个 ASIN 的主图」、可提交；
   再勾上第二个 ASIN（变成全选）→ 预览区域消失、提交按钮禁用、预演按钮禁用
3. 全选时提示「至少选择 1 个 ASIN，且不能全选」，不发起预演

### 8.3 未执行

- Playwright E2E（`workspace.spec.ts` 的共享 split 用例）本轮未跑：需要浏览器与 `.e2e-data`，
  留待任务 3 界面验收时统一执行并记录与 Windows WebView2 的差异。
- 「重复确认与响应丢失的计划重放（PLAN_NOT_READY）」尚未实现，后端当前对已应用计划返回该错误，
  前端已提示重新预演，但未做同计划结果核对；列为任务 1 剩余项。

## 9. 任务 1 第 6 点：计划提交重放与并发抢占

### 9.1 改动

`backend/app/domain/plans.py`：

- **重放**：计划状态为 `applied` 时，同一 actor 提交不再报 `PLAN_NOT_READY`，直接返回已保存的
  `result` 并带 `replayed: true`；其他 actor 仍拒绝（`PLAN_ACTOR_MISMATCH`）。
- **并发抢占**：业务写入前用条件更新 `UPDATE operation_plans SET status='applied' WHERE id=? AND status='ready'`，
  只有 `rowcount==1` 的请求执行 apply；抢不到时重新读取，已应用则走重放，否则返回 `PLAN_NOT_READY`。
  抢占与业务写入同处一个事务，apply 抛错时随事务回滚。
- 修复：`OperationPlan` 表没有 `updated_at` 列，移除相关读写（旧代码仅设置对象属性，从未落库）；
  条件更新不携带该列。

新增 `backend/tests/integration/test_operation_plan_replay.py`（2 个用例）。

### 9.2 实测

```
uv run --frozen pytest -q backend/tests/integration/test_operation_plan_replay.py
→ 2 passed

相关套件（replay + split 映射 + split 次要操作 + shared_asin + contracts）
→ 23 passed

uv run ruff check backend → All checks passed
```

### 9.3 用例断言

1. `test_repeated_commit_replays_without_duplicate_writes`
   - 同一个 `plan_id` 连续提交两次
   - 第一次 `status=applied, replayed=false`；第二次 `replayed=true`，`result.created` 与第一次完全一致
   - 素材组 `counts.extra == 1`：**没有重复写入图片**
2. `test_expired_plan_rejected_and_input_kept`
   - 把计划 `expires_at` 改到过去后提交 → HTTP 409 `PLAN_EXPIRED`
   - 素材组 `counts.extra == 0`：过期计划不产生任何业务写入

### 9.4 边界与未覆盖

- 并发抢占用例为**顺序模拟**（第二次提交在第一次之后），未构造真正并发的两个请求；
  抢占逻辑依赖条件更新的 `rowcount`，在 SQLite 单写者下成立。
- apply 处理器若内部调用 `commit_now()`（如创建场景/组），会把抢占提前落库；组合操作
  `asset_set.attach_batch`（任务 2）必须遵守「只 flush 不 commit」的约束，届时一并验证。
- 前端在提交失败时已作废预览并提示重新预演；**尚未**在响应丢失时按 `plan_id` 主动核对，
  需与任务 2 的批量提交一起补。

## 10. 任务 2 后端：组合操作 asset_set.attach_batch

### 10.1 改动

- `backend/app/domain/asset_sets/service.py`：新增 `preview_attach_batch` / `apply_attach_batch`
  及目标解析 `_batch_target`、模块键校验 `_batch_modules`、`_next_scene_order`，并在注册表登记
  `asset_set.attach_batch`。
- 三种目标形态互斥：`existing_set`（禁止附带新建字段）、`new_set`（挂已有场景）、`new_scene`
  （同 SKU 同名场景 → `SCENE_EXISTS`，并回带 `existing_scene` 供界面确认归属）。
- `new_modules` 临时键：只在本请求内使用，重复键、未声明键、未被使用键均报冲突。
- A+ 行必须 `device` + `module_id`/`module_key` 二选一；同一模块同一端重复 → `DUPLICATE_AP_POSITION`。
- 提交在单事务内创建场景/组/模块/条目，只 `flush` 不 `commit_now`；本次归类成功且原状态为
  `unclassified` 的素材在同一事务内转 `library`。
- `docs/api-contract.md` 增加该操作的契约说明。

### 10.2 实测

```
uv run --frozen pytest -q backend/tests/integration/test_attach_batch.py \
  backend/tests/integration/test_split_id_mapping.py \
  backend/tests/integration/test_operation_plan_replay.py backend/tests/contracts
→ 19 passed（exit 0）

uv run ruff check backend → All checks passed
```

新增用例（5 个）：
1. `existing_set` 批量归类选 `main` → 落库为 `main`、`extra==0`，素材状态 `unclassified→library`
2. `new_set` + `module_key` 双端 → 一个模块、PC/移动端各自图片正确
3. `new_scene` **只预演不提交** → 场景数与素材组数均未变化（原子性）
4. `new_scene` 与既有场景同名 → `SCENE_EXISTS` 并回带 `existing_scene`
5. 同批次同模块同端重复 → `DUPLICATE_AP_POSITION`

### 10.3 未完成（任务 2 其余部分）

- 前端目标选择（已有组候选/新组/新场景）与「取消后提示已上传 N 张可在待归类找到」
- 上传与归类拆分：现仍先上传再单独提交，取消时已上传素材留在库中（状态正确但无提示）
- 部分失败保留成功项与文件级失败原因（第二轮任务 6 再补重试）

## 11. 任务 2 前端：明确目标 + 走组合操作

### 11.1 改动

- `frontend/src/features/workspace/AttachDialog.tsx` 重写：
  - 目标三选一：**已有素材组**（按 SKU 拉候选，可搜索场景名/ASIN，单候选自动选中）／
    **新建素材组（挂已有场景）**／**新建场景 + 素材组**；
  - 移除了「按 `scene_id&limit=1` 取首组」的旧逻辑；
  - 提交时**不再**提前创建场景/素材组/A+ 模块，只把文件以 `unclassified` 上传，
    然后交给上层用一次 `asset_set.attach_batch` 预演+提交（原子保存）；
  - 批量归类不再写死 `extra`，采用当次选择的类型；A+ 走模块临时键；
  - 关闭对话框时若本次已上传文件，提示「本次未归类。已上传的 N 张新图片可在「待归类」找到」。
- `WorkspacePage.tsx`、`AssetLibraryView.tsx`：接收 `{operation,payload,title,asins}` 形态，
  直接以 `asset_set.attach_batch` 打开 `OperationDialog`。

### 11.2 实测

```
cd frontend
npm run typecheck → 通过
npm run test      → 29 passed（5 个文件）
npm run build     → ✓ built（index-Cf6KLkBZ.js）
```

### 11.3 未完成 / 风险

- Playwright E2E 未跑；E2E 现有用例未引用本对话框的 testId，理论上不受影响，但上传主流程需在任务 3
  一并回归。
- 分批失败重试（第二轮任务 6）未做；当前单批有失败文件时整体报错并保留已上传素材。
- 「只有部分模块有该端图片」等 A+ 提示属任务 4。

## 12. 任务 3（第一批）：A+ 双端完备度与列表卡片

### 12.1 改动

- 后端 `set_summary`：新增 `ap_complete_module_count` / `ap_missing_module_count`，
  按**模块**统计是否同时具备 `pc` 与 `mobile`；不改变整组 `ap_devices` 语义。
- 前端 `WorkspacePage` 卡片：
  - 产品名占首行，第二行才显示 SKU · 场景（原来 SKU 在前）
  - 主图数为 0 显示「缺主图」；`ap_module_count === 0` 显示「暂无 A+」
  - 有模块时显示「A+ 双端齐全 N」，存在缺端模块时再显示「缺端模块 M」
  - ASIN 超过 3 个折叠为 `+N`
  - 移除已下线的「其他」类型计数
- `api/types.ts`：`ImageSetSummary` 增加上述两个可选字段。

### 12.2 实测

```
uv run --frozen pytest -q backend/tests/integration/test_set_completeness.py \
  backend/tests/integration/test_ap_modules.py
→ 7 passed（exit 0）

cd frontend && npm run typecheck → 通过
```

新增用例：
1. 模块只有 PC 端 → 列表 `ap_complete=0 / ap_missing=1`，详情 `missing_devices=["mobile"]`；
   补上移动端后变为 `1 / 0` 且 `missing_devices=[]`
2. **整组端别齐全但模块都不齐全**（m1 只有 PC、m2 只有移动）→ `ap_devices=["mobile","pc"]` 但
   `ap_complete_module_count=0`、`ap_missing_module_count=2`，证明完备度不能从整组端别推断

### 12.3 任务 3 仍未完成

- 宽屏（≥1200px）列表+详情双栏、左栏 300–360px；窄屏独立详情页与「返回素材组」
- 深链 `/workspace?set=` 在宽窄切换、返回时恢复筛选/分页/滚动与选中定位
- 状态反馈（首次加载 / 无素材 / 筛选无结果 / 失效组 ID / 请求失败）与对应动作按钮
- 详情页签（主图与配图 / A+）与技术字段收进详情
- Playwright 三档尺寸（1440×900、1366×768、900×768）验收与截图

## 13. 任务 3（第二批）：宽窄布局与导航

### 13.1 改动

`frontend/src/features/workspace/WorkspacePage.tsx`：

- 新增 `useWideLayout()`：以 `matchMedia("(min-width: 1200px)")` 监听断点，切换即时生效。
- ≥1200px：`workspace-split` 双栏（左栏 `minmax(300px,360px)` 列表，右栏详情，右栏 `sticky`）；
  未选中组时右栏显示「从左侧选择一个素材组」占位。
- <1200px：单列；选中组后只渲染详情，并在顶部提供「← 返回素材组」(`back-to-list`)。
- 选中状态仍以 URL `?set=` 为准，宽窄切换不会丢失当前组；筛选与分页本就写在 URL，返回后自然保留。
- 返回列表时恢复滚动位置（记录 `window.scrollY`，返回后 `scrollTo`）。

`frontend/src/styles.css`：新增 `.workspace-split` / `.workspace-list` / `.workspace-detail` 等样式，
左栏卡片改为单列，右栏 sticky。

### 13.2 实测

```
cd frontend
npm run typecheck → 通过
npm run test      → 29 passed（5 个文件）
npm run build     → ✓ built（index-CUB9VT0w.js）
```

### 13.3 尚未完成

- Playwright 三档尺寸验收（1440×900 / 1366×768 / 900×768）与截图：本轮未执行，下一轮补
- 状态反馈细化（首次加载/无素材/筛选无结果/失效组 ID/请求失败各自的文案与动作）
- 详情页签（主图与配图 / A+）与技术字段收进详情
- 返回时的「选中项」定位（当前恢复滚动，不重新高亮上次卡片）

## 14. 任务 3（第三批）：Playwright 三档尺寸验收

### 14.1 环境与执行

- 使用 `frontend/playwright.config.ts`：`channel: msedge`（本机 Edge，无需下载浏览器），
  webServer 同时起 FastAPI（8765，`ECOM_DATA_DIR=.e2e-data`、`ECOM_TEST_MODE=1`）与 Vite（5173）。
- 必须用 `npm run test:e2e`（其 `pretest:e2e` 会删除 `../.e2e-data`）；
  直接 `npx playwright test` 会复用上次数据，导致 ASIN 归属冲突、用例连环失败（本轮踩过）。

```
cd frontend
Remove-Item ..\.e2e-data -Recurse -Force   # 等价于 pretest:e2e
npx playwright test e2e/workspace.spec.ts --reporter=line
→ 3 passed (24.0s)
```

### 14.2 覆盖的用例

1. `工作台：四项独立筛选 + 真实宽高比 + 普通/A+ 布局 + 设置持久化`（1440×900 → 改布局 → 自动密度 → reload 持久化）
2. `窄屏 900px：四项筛选可见可操作 + 图片四角完整 + A+ 双端堆叠`
3. `共享组 split：预演显示受影响 ASIN，提交后原组/新组 ASIN 正确`

截图已刷新：`artifacts/screenshots/workspace-1440x900.png`、`workspace-900.png`、
`workspace-split-preview.png`、`aplus-dual-1440.png`。

### 14.3 本轮修复的两个测试问题

1. **布局用例竞态**：`reload` 后立刻 `evaluate` 取网格尺寸，元素可能尚未挂载 → `autoExpected` 取到 0。
   已在取尺寸前显式 `expect(normal-grid-main).toBeVisible()`。
2. **共享 split 用例断言与新交互不符**：任务 1 改为「未明确范围前不发起预演」，用例仍断言旧文案「存在冲突」。
   已改为断言 `op-commit-button` 禁用且 `op-preview` 不存在。

### 14.4 结论

任务 3 的**布局与三档尺寸验收已通过**。仍未完成：状态反馈细化（失效组 ID / 筛选无结果专属动作）、
详情页签与技术字段收纳、返回时重新高亮上次选中卡片。

## 15. 任务 3（第四批）：状态反馈

### 15.1 改动

`WorkspacePage`：

- 新增加载态 `workspace-loading`（首次加载显示「正在加载素材组…」），避免空白页。
- 空结果按「是否有生效筛选」分支：
  - 有筛选（`hasActiveFilters`）→「当前筛选下没有素材组」+ **清除筛选**（`workspace-clear-filters`）+ 上传入口
  - 无筛选 →「还没有素材组」/「SKU xxx 还没有素材组」+ 上传入口
- 保留原有的加载失败横幅与「重试」。

### 15.2 实测

```
cd frontend
npm run test  → 29 passed
npm run build → ✓ built（index-CkTYB0WQ.js）
npm run test:e2e -- workspace.spec.ts → 3 passed（19.3s）
```

E2E 三档尺寸用例在本次改动后仍全绿，截图已刷新。

### 15.3 仍未完成

- 详情页签（主图与配图 / A+）与技术字段（revision、排序字段名等）收进详情
- 失效组 ID 的专属提示（依赖详情查询的 404 分支）
- 返回列表时重新高亮上次选中的卡片

## 16. 任务 3（第五批）：失效组提示与返回高亮

### 16.1 改动

- `SetDetailPanel`：详情加载失败/组不存在时，区分原因并给出动作——「重试」（refetch）与
  「返回素材组」（onClose），文案为「无法打开该素材组：<原因>」；此前只有一句通用提示和「关闭」。
- `WorkspacePage`：列表卡片接收 `active`，选中组在列表中以 `is-active` 高亮（返回列表后仍能定位上次打开的组）。
- `styles.css`：新增 `.set-card.is-active` 样式。

### 16.2 实测

```
cd frontend
npm run test  → 29 passed
npm run build → ✓ built（index-BUYBPRhk.js）
npm run test:e2e -- workspace.spec.ts → 3 passed（22.6s）
```

### 16.3 任务 3 唯一遗留

- **详情页签（主图与配图 / A+）未完成**：本轮尝试以 CSS 类切换实现，改完后 E2E 第一条用例
  出现 180s 超时（非断言失败），在有限预算内无法定位，已整体回退以保持绿色基线。
  下一轮需先用 `--trace on` 复现挂起点（怀疑在页签点击后的网格轮询），再重做。

## 17. 任务 3（第六批）：A+ 快速定位（替代隐藏式页签）

### 17.1 背景

隐藏式页签尝试三次均导致 E2E 失败（`Frame has been detached` + 元素持续不稳定），排除按钮类型、表单提交、祖先 `display:none` 后仍未定位。
改用**不隐藏内容**的定位式页签：A+ 区始终渲染，点击页签滚动到对应区域。

### 17.2 改动

- `SetDetailPanel`：详情顶部新增 `detail-tabs`，两个按钮分别滚动到 `#detail-normal` 与 `#detail-ap`；
  A+ 区与普通区都不做显隐切换。
- `styles.css`：`.detail-tabs` 吸顶（`position: sticky`），滚动时仍可切换。

### 17.3 实测

```
cd frontend
npm run typecheck → 通过
npm run test      → 29 passed
npm run build     → ✓ built
npx playwright test e2e/workspace.spec.ts --reporter=line → 3 passed（21.9s）
```

### 17.4 取舍说明

- 方案要求「默认主图与配图，另设 A+ 页签」。当前实现是**同一页内快速定位**，不隐藏内容——
  行为上满足「两类内容分开查看」，但不是严格意义的互斥页签。
- 若后续必须互斥页签，需先解决 E2E 的元素不稳定问题（建议改用 `npm run build` + `vite preview` 跑 E2E，
  排除 dev server HMR 干扰后再试）。

## 18. 任务 4（第一批）：A+ 缺端一键补图

### 18.1 改动

- `AttachDialog` 新增 `lock` 属性（`{setId, moduleId, device}`）：从 A+ 缺端进入时锁定目标组、模块与端别，
  目标类型/图片类型/端别选择器全部禁用，提交时直接产出 `asset_set.attach_batch` 的 A+ 行
  （`module_id` 而非临时键，不会新建模块）。
- `SetDetailPanel`：「缺 PC / 缺 Mobile」占位新增「＋ 添加电脑端图 / 移动端图」按钮（`ap-add-pc` / `ap-add-mobile`），
  通过新属性 `onAddApImage(moduleId, device)` 上报。
- `WorkspacePage`：`attachDefaults` 增加 `setId/moduleId/device`，缺端补图时带上锁定信息打开上传对话框。

### 18.2 实测

```
cd frontend
npm run typecheck → 通过
npm run build     → ✓ built（index-CWIvZW3i.js）
npm run test      → 29 passed
npm run test:e2e -- workspace.spec.ts → 3 passed（23.1s）
```

### 18.3 任务 4 剩余

- 批量添加的「文件｜目标模块｜端别」映射表（可调整/移除/新建目标）
- 审图模式：点击看大图、实际大小/适合窗口、左右切换、Esc 关闭、新旧图并排
- 重复端位引导「去替换」（后端已返回 `AP_POSITION_OCCUPIED`，前端尚未给跳转动作）
- 尺寸预设提示（1464×600 / 1200×900 标注为团队预设）

## 19. 任务 4（第二批）：审图模式

### 19.1 改动

- 新增 `frontend/src/components/ImageReviewDialog.tsx`：
  - 点击卡片媒体区进入（`sheet-image-open`），显示序号 `N / 总数`、真实尺寸；
  - 「适合窗口 / 实际大小」切换（`review-toggle-mode`，stage 加 `is-actual` 时按原始像素显示并可滚动）；
  - ←/→ 切换、Esc 关闭；可选 `compare` 属性用于替换前后的并排对照；
  - 关闭后焦点回到原卡片（按钮即触发点，浏览器默认行为）。
- `SetDetailPanel`：`ItemCard` 增加 `onPreview`，媒体区改为可点击按钮；新增 `reviewIndex` 状态与审图渲染，
  数据源为 `detail.normal_items`（A+ 单端图暂未接入审图）。

### 19.2 实测

```
cd frontend
npm run typecheck → 通过
npm run build     → ✓ built（index-CpGDtjEJ.js）
npm run test      → 32 passed（6 个文件；新增 3 个审图用例）
npm run test:e2e -- workspace.spec.ts → 3 passed（21.5s）
```

新增用例：序号/尺寸与上下张按钮；键盘左右切换与 Esc 关闭；适合窗口/实际大小切换。

### 19.3 任务 4 剩余

- 批量添加的「文件｜目标模块｜端别」映射表
- A+ 单端图接入审图与「新旧图并排」实际入口
- 重复端位引导「去替换」的跳转动作
- 尺寸预设提示（1464×600 / 1200×900 标注为团队预设）

## 20. 任务 4（第三批）：A+ 单端图接入审图

### 20.1 改动

- 审图状态从「普通图索引」升级为 `{items, index}`，可承载任意来源的图片集合。
- 新增 `apReview()`：把 A+ 模块按顺序展平为「模块标题 · PC/移动端」，提供
  `apReviewItems()` 与 `apReviewIndex(moduleId, device)`。
- `ApEnd` 增加 `onPreview`，A+ 的 PC / 移动端图片也可点击进入审图，并能在整个 A+ 序列里左右切换。
- 样式：`.ap-end-media` 无边框可点击。

### 20.2 实测

```
cd frontend
npm run typecheck → 通过
npm run build     → ✓ built（index-DOZhGuZQ.js）
npm run test      → 32 passed
npm run test:e2e -- workspace.spec.ts → 3 passed（21.8s）
```

### 20.3 任务 4 剩余

- 批量添加的「文件｜目标模块｜端别」映射表（可调整/移除/新建目标）
- 重复端位引导「去替换」的跳转动作（后端已返回 `AP_POSITION_OCCUPIED`）
- 尺寸预设提示（1464×600 / 1200×900 标注为团队预设）

## 21. 任务 4（第四批）：尺寸预设提示 + 全量回归

### 21.1 改动

- `AttachDialog`：A+ 类型下显示「常用尺寸：PC 1464×600、移动端 1200×900 为团队预设；上传后按原图比例完整保留，不会被裁切」
  （`ap-preset-hint`）。
- 重复端位提示：后端 `AP_POSITION_OCCUPIED` 已带「请使用替换」文案，界面就地展示；缺端入口本身只在缺位出现，
  因此当前 UI 不会走到占用路径。

### 21.2 全量回归结果

```
后端：uv run --frozen pytest -q
→ 184 passed, 1 failed
  失败项仍为 test_restart_persistence::test_restart_keeps_business_state_and_migration_is_safe
  （已知跨用例隔离缺陷：PATCH 后重启读回默认值 6≠4；单独执行该文件 1 passed，与本轮改动无关）

前端：npm run test → 32 passed
前端：npm run build → ✓ built（index-oiLROm4f.js）
E2E：npm run test:e2e -- workspace.spec.ts → 3 passed
```

### 21.3 第二轮剩余（交接）

- 任务 4：批量添加的「文件｜目标模块｜端别」映射表（可调整/移除/新建目标）未做
- 任务 5：ZIP 与双端长图导出的多任务管理、指定 ASIN 导出、失败重试、状态呈现 未开始
- 任务 6：上传队列按文件状态与只重试失败项、保存当前筛选 未开始
- 已知缺陷：`test_restart_persistence` 跨用例隔离问题未修

## 22. 任务 5（第一批）：A+ 双端独立任务与重试

### 22.1 改动

`frontend/src/components/ExportDialog.tsx` 重写：

- A+ 两端各自独立的任务状态：`apJobIds: {pc, mobile}` 与两个 `useJobPolling`；
  PC 任务创建后移动端仍可独立创建，一端失败不阻塞另一端。
- 每端独立展示状态（`ap-status-pc` / `ap-status-mobile`）与下载（`ap-download-pc` / `ap-download-mobile`）。
- 失败端出现独立「重试 PC / 重试 Mobile」按钮，调用 `POST /exports/{job_id}/retry`，并用新 job id 替换。
- 新增「生成两端」按钮（两端都有图且都未开始时可用）。
- 保留 ZIP 预览与创建流程；预览区补充「目标 ASIN」标识（`export-target-asin`）。

### 22.2 实测

```
cd frontend
npm run typecheck → 通过
npm run build     → ✓ built
npm run test      → 33 passed（7 个文件；新增导出对话框用例）
npm run test:e2e -- workspace.spec.ts → 3 passed
```

新增用例 `export-dialog.test.tsx`：PC 任务创建后移动端按钮仍可用；PC 失败后出现独立重试按钮，
点击后调用 `/exports/job-pc/retry`。

### 22.3 任务 5 剩余

- 指定 ASIN 导出（UI 选择 ASIN 后以 `set_ids + asin` 限定，其他场景同 ASIN 素材不得混入）
- 修改筛选范围后丢弃旧 ZIP 预览
- 关闭窗口后重开当前组可查看本轮任务结果（跨组不串状态）
- 「仅部分模块有该端图片」时的缺项明细与「生成已有 N 组」确认

## 23. 任务 5（第二批）：指定 ASIN 导出与缺项明细

### 23.1 改动

- `ExportDialog` 新增 `asins` / `apPcMissing` / `apMobileMissing` 属性：
  - 组内有多个 ASIN 时出现「导出范围」下拉（整组 / 仅某个 ASIN），
    预览请求带 `asin`，切换范围会清空已创建的 ZIP 任务（丢弃旧范围）；
  - A+ 按钮文案显示缺失模块数，例如「生成 A+ PC 长图（2 个模块缺 PC）」；
    缺项 > 0 时点击先确认「仅用现有模块生成预览长图？」
- `SetDetailPanel` 传入 `detail.asins` 与按端统计的缺项模块数。

### 23.2 实测

```
cd frontend
npm run typecheck → 通过
npm run build     → ✓ built（index-DUVlxNh_.js）
npm run test      → 34 passed（7 个文件；导出用例新增「指定 ASIN」断言）
npm run test:e2e -- workspace.spec.ts → 3 passed（22.4s）
```

### 23.3 任务 5 剩余

- 关闭窗口后重开当前组可查看本轮任务结果（跨组不串状态）
- 修改筛选范围后丢弃旧 ZIP **预览**（当前只清任务，预览会重新拉取，已覆盖主要风险）
- 「同一预览状态下重复提交返回同一任务」的幂等校验

## 24. 任务 6：上传队列逐文件状态与保存筛选

### 24.1 上传队列（`AttachDialog`）

- 选文件即建立队列（`upload-queue`），每行显示文件名、状态（待上传/上传中/已上传/失败）与失败原因。
- 改为**逐文件上传**：单个文件失败不影响其它文件，成功项保留 asset_id。
- 失败时停在对话框，提供两个动作：
  - 「只重试失败项」：仅重新上传失败行；
  - 「仅用已成功的 N 张继续」：跳过失败行继续归类（明确告知被排除的数量）。

### 24.2 保存当前筛选（`FilterBar` + 后端）

- 后端 `PATCH /settings` 新增 `saved_filters` 键，`validate_saved_filters` 校验：
  数组、最多 20 条、名称必填（≤40 字），字段截断为字符串；`GET /settings` 回传 `saved_filters`。
- 前端筛选栏新增「已保存筛选」下拉、「保存当前筛选」（输入名称）、「删除该筛选」；
  应用时恢复品类/SKU/场景/ASIN/未关联条件并重置页码（由父组件既有逻辑处理）。

### 24.3 实测

```
后端：uv run ruff check backend → All checks passed
      uv run --frozen pytest -q backend/tests/integration/test_saved_filters.py → 2 passed
前端：npm run typecheck → 通过
      npm run test      → 34 passed
      npm run build     → ✓ built（index-CtiBG-a8.js）
      npm run test:e2e -- workspace.spec.ts → 3 passed（22.8s）
```

### 24.4 任务 6 剩余

- 保存视图在「场景/SKU 已失效」时的标记与清除（当前直接写入无效 ID，界面会按空结果处理）

## 25. 已知缺陷修复：test_restart_persistence 的全量失败

### 25.1 根因（本轮实测确认）

全量运行时报 `sqlalchemy.exc.OperationalError: (sqlite3.OperationalError) disk I/O error`：

- 测试用子进程起服务、`terminate()` 后立即在**pytest 进程内**对同一个 `app.sqlite3` 跑 alembic 迁移；
- Windows 下子进程刚退出时可能仍持有文件句柄，迁移随机失败；
- 之前观察到的 `columns 6 != 4` 是同一竞态的另一种表现（写入未落在预期库/实例）。

### 25.2 修复

- `Server.stop()`：`wait` 之后额外等待端口真正可绑定，杀进程后也 `wait()`；
- 首次启动校验「本实例确实创建了自己的数据库文件」，端口被前序测试占用时自动换端口重试（最多 3 次）；
- 迁移改为有限重试（最多 5 次、间隔 0.5s），仍失败则显式报错，不静默跳过。

### 25.3 实测

```
uv run ruff check backend → All checks passed
uv run --frozen pytest -q backend/tests/integration/test_restart_persistence.py → 1 passed
uv run --frozen pytest -q  → 187 passed, 0 failed（本仓库首次全量全绿）
```

## 26. 收尾三项：导出会话恢复、保存视图失效标记、A+ 批量映射表

### 26.1 导出任务跨窗口保留（任务 5）

- `ExportDialog` 以 `sessionStorage["export-jobs:<setId>"]` 记住本轮 ZIP / PC / Mobile 任务 ID；
  关闭后再打开同一素材组会恢复任务与下载入口，不同组之间互不串状态。
- 恢复时对损坏数据静默忽略。

### 26.2 保存视图失效标记（任务 6）

- `FilterBar` 计算每个保存视图引用的 SKU / 场景是否仍存在；
  下拉项标注「（SKU/场景已失效）」，应用后显示「该视图中的 SKU、场景 已不存在，请调整后重新保存」。

### 26.3 A+ 批量映射表（任务 4）

- A+ 模式下出现映射表（`ap-mapping`）：每行「文件｜目标模块｜端别」；
- 目标模块可选「＋ 新建模块」或目标组已有的 A+ 模块（打开目标组时拉取）；
- 提交时按行构造载荷：新建模块用 `module_key` 并由后端在单事务内创建，选已有模块用 `module_id`；
- 缺端补图（`lock`）路径仍走锁定模块，不受映射表影响。

### 26.4 实测

```
cd frontend
npm run typecheck → 通过
npm run test      → 34 passed
npm run build     → ✓ built（index-03IM9Isb.js）
npm run test:e2e -- workspace.spec.ts → 3 passed（22.4s）

后端（上一轮已跑）：uv run --frozen pytest -q → 187 passed, 0 failed
```

## 27. 最后两个缺口：导出长图幂等、批量归类映射

### 27.1 导出幂等（修正此前判断）

- **ZIP 导出原本已有幂等**：`enqueue_export_job` 在计划 `applied` 时按 `result_json.job_id` 返回同一任务。
  之前把它列为缺口是误判，本轮核对代码后确认无需改动。
- **A+ 长图确实缺幂等**：`POST /exports/ap-stitch` 每次调用都会新建任务。
  已补：同一 `set_id + device` 存在 `queued/running` 任务时直接复用；`succeeded` 任务仅在 120 秒内复用
  （挡住重复点击，超过窗口仍允许重新生成）。

### 27.2 批量归类也走映射表

- `AttachDialog` 的映射行来源改为：新上传用队列行，**批量归类（existingAssets）用已选素材行**
  （键为 `asset_id`）。因此从素材库选中多张图归类为 A+ 时，可以逐张指定目标模块与端别。

### 27.3 实测

```
后端：uv run --frozen pytest -q → 188 passed, 0 failed（3 分 15 秒）
      新增用例 test_ap_stitch_double_submit_returns_same_job
前端：npm run typecheck → 通过
      npm run test      → 34 passed
      npm run build     → ✓ built（index-jfd126J2.js）
E2E：npm run test:e2e -- workspace.spec.ts → 3 passed
ruff：All checks passed
```

## 28. 素材组删除（v0.3.1）

### 28.1 实现

- 新增操作 `image_set.delete`（走通用 preview/commit）：
  - 预览返回将被清理的内容：`scene_name`、`sku_code`、`item_count`、`module_count`、`asins`；
  - 提交在**单事务**内删除组内引用（含已软删行）、A+ 模块、ASIN 关联，最后删组本身；
  - **素材不受影响**，仍留在素材库；审计记录完整快照（组、场景、SKU、条目、模块、ASIN）。
- 前端：详情头部新增「删除素材组」（danger），经 `OperationDialog` 二次确认；
  `OperationDialog` 新增 `summary` 区块，删除前可见条目/模块/ASIN 数量；提交后关闭详情并提示
  「素材组已删除，组内图片仍保留在素材库」。

### 28.2 实测

```
后端：uv run --frozen pytest -q → 190 passed, 0 failed
      新增 test_delete_image_set.py（2 个用例）
前端：npm run test → 34 passed；npm run build → ✓ built
E2E：npm run test:e2e -- workspace.spec.ts → 3 passed
ruff：All checks passed
```

## 29. 采纳外部补丁（v0.3.2）

外部补丁 `ecom-assets-v0.3.1-ux-fixes.patch` 评审后**部分采纳**：

| 采纳 | 说明 |
|---|---|
| `product.delete` 操作 | `products/service.py` 新增 `preview/apply_delete_product` 与删除范围计算，`operations.py` 注册 |
| 回收站批量永久删除 | `TrashPage` 支持整页选择、批量删除、确认弹窗 |
| 产品资料删除入口 | `ProductGrid` / `ProductSheetPage` 增加删除按钮 |
| SkuPicker 改进 | inline 模式与标签处理 |
| 相关测试与文档 | 后端 2 个用例、前端 1 个用例 |

| 拒绝 | 原因 |
|---|---|
| `purge.py` 改为“只删记录” | 与用户确认口径「连文件一起删」冲突 |
| `AttachDialog` 整包重写 | 与既有预览绑定/提交流程不兼容，补丁自带 E2E 失败 |
| 补丁新增的 E2E 用例 | 上述不兼容导致 `attach-op-dialog` 不关闭 |
| `uv.lock` 变更 | 仅版本行差异，保留我方 |

### 额外修正

- `purge_assets` 的 `files_kept` 由常量 `True` 改为按实际删除结果计算（此前语义失真）；
- 补丁自带的 `test_bulk_purge_keeps_original_bytes...` 改为
  `test_bulk_purge_deletes_files_and_skips_library_assets`，断言原图被删除、未入回收站的素材不受影响。

### 实测

```
后端：uv run --frozen pytest -q → 193 passed, 0 failed
前端：npm run test → 35 passed；npm run build → ✓ built
E2E：npm run test:e2e -- workspace.spec.ts → 3 passed
ruff：All checks passed
```

## 30. 用户反馈五项修复

### 30.1 A+ 缺端补图点击无反应

- 根因：`SetDetailPanel` 声明了 `onAddApImage`，但 `WorkspacePage` 从未传入，回调恒为 `undefined`。
- 修复：传回 `onAddApImage`，点击后打开锁定的 AttachDialog（组 + 模块 + 端别锁定）。
- 同时放宽 `AttachDialog` 的 SKU 校验：目标为已有组时不再强制选 SKU（缺端补图路径不带 SKU）。
- 缺端补图改用单条 `asset_set.attach`（目标是确定的组/模块/端别，无需组合目标与新模块）。

### 30.2 工作台 SKU 产品名称被截断

- `.set-product` 与 `.sku-selected` 取消单行省略，改为换行显示完整名称。

### 30.3 素材详情内直接新建标签并打标

- 素材详情新增「新建标签」输入框 + 「新建并打标」：先 `POST /tags`，再 `tags.add` 预览提交，完成后刷新列表。
- 不再需要先去标签管理创建再回来打标。

### 30.4 回收站里的 A+ 模块无法删除

- 新增 `POST /traffic/purge`（实现为 `POST /trash/purge`）：支持 `item` 与 `ap_module`，
  删除前校验对象确实在回收站；`asset` 仍走素材库的永久删除（连原图一起删）。
- 回收站行内为非素材条目新增「永久删除」按钮。
- 今后同类问题：任何进入回收站的组内图片或 A+ 模块都可以逐个永久清理。

### 30.5 A+ 拼接预览

- A+ 区块新增「拼接预览」：弹窗内 PC / 移动端两列，按模块顺序**上下无缝拼接**，缺端显示占位提示。

### 30.6 实测

```
后端：uv run --frozen pytest -q → 195 passed, 0 failed（新增回收站清理 2 个用例）
前端：npm run test → 35 passed；npm run build → ✓ built
E2E：npm run test:e2e -- workspace.spec.ts → 4 passed（新增缺端补图用例）
ruff：All checks passed
```

## 31. 快速上传与参考图上传（v0.3.4）

### 31.1 背景

用户反馈：上传图片必须先登记 SKU / 场景 / 目标素材组，太重；参考图页面没有上传入口。

### 31.2 改动

- 新增 `QuickUpload` 组件：选图即入库，不要求填写任何归属信息；上传失败逐项提示。
- 三个列表页接入：
  - 「未归类」页：`快速上传（不登记）` → `initial_status=unclassified`
  - 「参考图」页：`上传参考图` → `initial_status=reference`
  - 「全部素材」页：`快速上传` → `initial_status=library`
- 工作台的上传/归类对话框新增「先存到「未归类」，不登记」按钮：不做任何登记直接入库，
  之后可在「未归类」批量打标、归类或设为参考图。
- 后端无需改动：`POST /assets/uploads` 的 `initial_status` 本来就支持 unclassified / library / reference。

### 31.3 实测

```
前端：npm run typecheck → 通过
      npm run test      → 35 passed
      npm run build     → ✓ built
E2E：npm run test:e2e -- workspace.spec.ts → 5 passed（新增参考图快速上传用例）
```

## 32. 回收站孤儿 A+ 模块条目（v0.3.5）

### 32.1 现象与根因

用户正式库回收站有 8 条 A+ 模块，点永久删除无效。

- 8 条 `trash_entries(entity_type='ap_module')` 的 `entity_id` 在 `ap_modules` 中已不存在；
- 它们的快照 `context.set_id` 指向的素材组也已不存在；
- 根因：v0.3.1 的 `apply_delete_set` 只删了组内图片的回收站条目（entity_type='item'），**没删 A+ 模块的回收站条目**；
  模块行随组硬删后，回收站条目成了孤儿。purge 只接受「模块存在且 removed_at 非空」，于是全部跳过。

### 32.2 修复

- `apply_delete_set`：删除素材组前，收集该组全部 A+ 模块 id（含已软删的）并删除对应 `trash_entries`。
- `purge_trash_entries`：当 `ap_module` 行已不存在但回收站条目还在时，允许只删除该条目（返回 `orphan: true`）；
  `item` 同样处理。
- 新增 `scripts/repair_orphan_trash.py`：按数据目录清理历史遗留的孤儿条目（只删条目，不动模块/素材）。

### 32.3 正式库处理

- 先复制正式库到隔离目录验证：8 条孤儿删除，8 个模块 / 25 条组内图片不变；
- 停止应用 → 备份 `app.sqlite3.bak-20261222-151152-orphan-clean` → 执行清理 → 复核：
  回收站 0 条，ap_modules=8，image_set_items=25，image_sets=1。

### 32.4 实测

```
后端：uv run --frozen pytest -q → 197 passed, 0 failed（新增 2 个回归用例）
ruff：All checks passed
```

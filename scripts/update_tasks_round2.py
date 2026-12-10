"""第二轮 TASKS.json 状态更新：A06/A07/A10 done，A11 blocked（如实披露 WPS 真实授权缺失）。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
path = ROOT / "TASKS.json"
data = json.loads(path.read_text(encoding="utf-8"))

EVIDENCE = {
    "A06": [
        "cd frontend && npm run typecheck → exit 0；npm run test → 4 files / 26 tests passed；npm run build → exit 0；npm run test:e2e → 4 passed（product-sheet 1 + workspace 3，Edge 真实浏览器，无 skip）",
        "E2E workspace.spec.ts：四项筛选独立可用（未选上游可直接选 ASIN）、SKU/产品名同一搜索框显示「SKU · 产品名称」、ASIN/未关联筛选正确",
        "T09/E2E：900×900、1464×600、1200×900、600×1000 混合尺寸在普通 6 列、A+ 3 列、自动密度、900px 窄屏下 DOM bounding box 宽高比 == display 宽高比（≤2px），object-fit=contain 四角完整，标题不压缩图像",
        "T08/E2E：普通 4 列 200px + A+ 2 列设置 → page.reload() 后与 GET /settings 一致；自动密度列数与计算一致",
        "T07 split/E2E：共享组 A+ 修改先出现 SHARED_POLICY_REQUIRED；选 split+ASIN 后 can_apply=true，提交后原组仅剩另一 ASIN、新组含拆分 ASIN 且模块复制",
        "视觉证据 artifacts/screenshots/workspace-1440x900.png、workspace-900.png、aplus-dual-1440.png、workspace-split-preview.png",
        "后端支撑：GET /filters、/image-sets（列表/详情）、operations preview/commit；T27 反向断言无 listing/version/draft/final 接口",
    ],
    "A07": [
        "uv run pytest -q backend/tests/integration/test_tags_and_search.py test_trash_restore.py → exit 0：标签 CRUD/合并/删除影响计数、批量增删去重、AND/ALL/OR/无标签、同一使用关系交集",
        "T12：引用/封面资产 trash 409 ASSET_IN_USE；移出引用后软删写快照；trash.restore 恢复原位置（顺序冲突追加并提示）、A+ 模块先于端引用恢复、重复恢复拒绝",
        "T11：/assets 检索的品类/SKU/场景/ASIN/类型在同一条 item→set→scene→product 使用关系内匹配（修复了原先分离 EXISTS 可能产生的跨组假匹配）",
        "前端 /assets 全库（四项筛选+类型+标签 AND/OR+状态、虚拟化、懒加载、详情与使用位置、单张/本页/筛选快照批量选择、批量打标/状态）、/inbox 未归类、/references 参考图、/tags 管理、/trash 恢复；E2E 与手工冒烟无 console error",
        "npm run typecheck/test/build/test:e2e 全部 exit 0（含 workspace 中未关联筛选与 split 后的组/ASIN 断言）",
    ],
    "A10": [
        "uv run pytest -q backend/tests/contracts → exit 0（10 passed：OpenAPI P0 覆盖、统一 envelope、未认证写拒绝、CLI --help/JSON/退出码 2/3/5）",
        "uv run pytest -q backend/tests/integration/test_cli_workflow.py → exit 0：独立测试库仅用 assetctl 完成 62 SKU 导入（预览不改主表）→提交→场景→真实 PNG 上传→建组→归类→ASIN→标签→检索→ZIP 导出（manifest 与源文件 SHA-256 一致）→备份；重复导入 insert=0；导出计划重复提交返回同一 job",
        "uv run pytest -q backend/tests/integration/test_backup_restore.py → exit 0：一致性备份（integrity/fk/hash）、篡改备份拒绝、外部路径拒绝、服务运行/独占锁拒绝恢复、停服恢复数据与文件完整、迁移后重启数据完整（test_restart_persistence.py）",
        "uv run assetctl doctor --json → exit 0（python/data_dir/db_file/migration/data_writable/owner_token/frontend_dist 全部 ok）；uv run assetctl --help 列出全部子命令；退出码 0/2/3/4/5/6 契约有测试",
        "scripts/start.ps1 / stop.ps1；单实例锁与 --wait 任务轮询生效",
    ],
}

A11_EVIDENCE = [
    "uv run pytest -q → exit 0（171 passed，日志 artifacts/logs/pytest-full.log）；uv run pytest -q backend/tests/contracts → 10 passed（artifacts/logs/pytest-contracts.log）；ruff check → All checks passed",
    "cd frontend && npm run typecheck / npm run test(26) / npm run build / npm run test:e2e(4 passed) 全部 exit 0",
    "规模性能：1000 SKU/10000 素材/2000 组/20 标签，元数据筛选 P50 21.3ms、P95 36.0ms（目标<500ms），性能报告 artifacts/perf-report.json",
    "重启+迁移：停服→迁移→重启后数据/文件/标签/组/ASIN/布局设置完整（test_restart_persistence.py）；备份恢复演练（test_backup_restore.py）",
    "生产模式：FastAPI 同源服务 frontend/dist：GET / 200、SPA 回退 200、/assets/*.js 200、/api/v1/health 200",
    "视觉：1440×900 与 900px 窄屏截图 artifacts/screenshots/*.png；E2E bounding box 比例断言",
    "安全：未认证写 401、CSRF 缺失 403、路径穿越拒绝、ZIP 穿越防护、CSV 公式注入转义、WPS token 不出现在响应/DB/日志",
    "披露：T16/T17/T18/T24 因 WPS 真实授权缺失未通过；T19/T20 仅 Mock 覆盖；T28 WPS 路径阻塞（本地导入路径已验证）。详见 docs/acceptance.md 与 docs/wps-probe.md",
]

STATUS = {"A06": "done", "A07": "done", "A10": "done", "A11": "blocked"}

for task in data["tasks"]:
    tid = task["id"]
    if tid in EVIDENCE:
        task["status"] = STATUS[tid]
        task["evidence"] = EVIDENCE[tid]
        task["blocker"] = None
    if tid == "A11":
        task["status"] = "blocked"
        task["evidence"] = A11_EVIDENCE
        task["blocker"] = {
            "reason": "WPS 真实授权不可得：无 client_id/secret、无官方可用 OAuth 回调、无真实在线表格/多维表格 file_id，T16/T17/T18/T24 无法真实通过，T19/T20 仅 mock，T28 WPS 路径阻塞。",
            "not_blocking": "T01–T15、T21–T23、T25–T27 全部真实通过；本地应用可运行、可构建、可恢复。",
            "unblock_steps": [
                "用户提供 WPS 应用凭证与授权回调，完成官方用户授权（只读 scope kso.sheets.read / kso.dbsheet.read）",
                "按要求提供一份真实在线表格与一份真实多维表格及字段样例",
                "按 docs/wps-probe.md §4 复测 T16–T20/T24/T28 后，A01/A09/A11 方可转 done",
            ],
        }

path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print([(t["id"], t["status"]) for t in data["tasks"]])

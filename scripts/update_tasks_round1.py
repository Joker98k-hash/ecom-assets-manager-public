"""更新 TASKS.json 的真实状态与证据（每次只改明确字段，保持 JSON 合法）。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
path = ROOT / "TASKS.json"
data = json.loads(path.read_text(encoding="utf-8"))

EVIDENCE = {
    "A00": [
        "python checks/schema_smoke.py → exit 0，PASS（SKU 文本唯一、同场景 ASIN 唯一、共享素材、A+/引用保护）",
        "环境实测：Python 3.12.10 / uv 0.12.7 / Node v25.5.0 / npm 11.8.0 / Git 2.52.0（docs/decisions.md 记录）",
        "git init + 初始提交 61caddc；独立数据目录 .dev-data 与 pytest tmp_path",
        "docs/decisions.md、docs/progress.md 建立；输入资料（PRD V1.5/实施方案/schema.sql/产品资料.xlsx 62 行 15 品类）确认",
    ],
    "A02": [
        "uv sync --locked --group dev → exit 0（uv.lock 58 packages；为网络可达性经清华镜像锁定，版本/hash 与官方一致，见 docs/decisions.md）",
        "uv run alembic upgrade head → exit 0；PRAGMA integrity_check=ok、foreign_key_check 空、WAL 生效、24 表+20 索引+6 触发器",
        "uv run pytest -q → 通过（A02 基线：DDL 语句级与 schema.sql 一致、schema 约束/触发器、健康检查、认证 nonce/CSRF、健康/设置契约）",
        "cd frontend && npm ci && npm run build → exit 0（前端构建产物由 FastAPI 同源服务）",
        "uv run assetctl doctor --json → exit 0（python/data_dir/db_file/migration/data_writable/owner_token/frontend_dist 全部 ok）",
        "app 认证契约：Bearer 与 HttpOnly+SameSite=Strict cookie 双通道；cookie 写请求强制 X-CSRF-Token；Host/Origin 校验；仅 loopback",
    ],
    "A03": [
        "uv run pytest -q backend/tests/integration/test_import_actual_workbook.py → exit 0：真实 产品资料.xlsx 预览/提交 62 SKU、15 品类；再次导入 insert=0/unchanged=62；重复提交幂等",
        "uv run pytest -q backend/tests/integration/test_product_imports.py → exit 0：粘贴带/不带表头、前导零 001234 保真、错误行/冲突、部分提交、upsert 保 ID、target_sku_id 稳定 ID 与 SKU_MISMATCH、过期批次、csv/tsv",
        "前端：npm run typecheck / npm run test(18 tests) / npm run build / npm run test:e2e -- product-sheet.spec.ts 全部 exit 0（E2E 真实上传 62 行→提交→粘贴前导零 SKU→再次粘贴不新增）",
        "证据文件：backend/tests/integration/test_import_actual_workbook.py、test_product_imports.py、frontend/e2e/product-sheet.spec.ts",
    ],
    "A05": [
        "uv run pytest -q backend/tests/integration/test_asin_scope.py test_shared_asin_transfer.py test_ap_modules.py → exit 0（18 passed）",
        "T05：同 SKU/场景两组分别关联两个 ASIN；未关联筛选；同场景 ASIN 唯一冲突 409；单组多 ASIN；解除关联只解除使用关系",
        "T06：同一原图跨组复用仅一份资产；替换某组 item 不影响其他组图片/顺序/ASIN",
        "T07：共享组默认拒绝模糊修改（SHARED_POLICY_REQUIRED）；all 影响全部 ASIN；split 复制组内引用+A+模块并仅转移指定 ASIN，原组不变；transfer 同场景事务双 revision 递增",
        "T13：A+ PC/Mobile 配对、缺端提示、端位占用需替换、模块排序/软删除+回收站快照、普通图重排必须完整范围",
        "组合筛选：/filters 四项独立候选、/image-sets 按 category/sku/scene/asin/asin_state/tag/type 交集；ASSET 检索同一有效关系 EXISTS（避免跨组假匹配）",
    ],
    "A08": [
        "uv run pytest -q backend/tests/integration/test_export_zip.py → exit 0（7 passed）",
        "T14：两个 ASIN 与未关联分别打包、文件名含 SKU_场景_ASIN/未关联、ZIP 内 manifest.csv（17 列含目标 ASIN/当前 ASIN/SHA-256/包内路径），逐成员 SHA-256 与源文件一致，原图字节未改写",
        "按 ASIN 导出仅含该 ASIN 上下文；ASIN 不属于组 → can_apply=false ASIN_NOT_USING_SET；hash 不一致阻止交付；失败任务可重试；下载失败任务 409",
        "T13 长图：A+ 按端别、模块顺序生成 PNG（1464x1050），缺端 409 AP_DEVICE_MISSING，源文件尺寸不变；ZIP 路径穿越防护（UNSAFE_STORAGE_PATH）",
        "作业持久化：冻结 asset ID/包内路径/类型顺序/ASIN/hash 于 job payload；先写临时 ZIP 再校验，成功后原子交付",
    ],
}

STATUS = {"A00": "done", "A02": "done", "A03": "done", "A05": "done", "A08": "done"}
BLOCKERS = {
    "A01": {
        "reason": "缺少真实 WPS 授权：本机无用户 WPS 应用的 client_id/client_secret、授权回调与真实在线表格/多维表格文件 ID，无法完成官方 OAuth 授权与只读探测。",
        "required_from_user": [
            "WPS 365 企业/账号类型与可创建的应用（client_id/secret）",
            "官方允许的授权回调地址（若回调不接受 localhost，需官方可用方式）",
            "一份真实在线表格与一份真实多维表格的文件 ID / 工作表 ID / 视图 ID，并授权只读 scope kso.sheets.read / kso.dbsheet.read",
        ],
        "impact": "T16/T17/T18/T24 真实验收无法通过；其余 P0 不受影响。",
    }
}

for task in data["tasks"]:
    tid = task["id"]
    if tid in STATUS:
        task["status"] = STATUS[tid]
        task["evidence"] = EVIDENCE[tid]
        task["blocker"] = None
    if tid in BLOCKERS:
        task["status"] = "blocked"
        task["blocker"] = BLOCKERS[tid]
    if tid in {"A06", "A07"}:
        task["status"] = "in_progress"
    if tid == "A10":
        task["status"] = "in_progress"
    if tid == "A11":
        task["status"] = "pending"

path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("updated", [(t["id"], t["status"]) for t in data["tasks"]])

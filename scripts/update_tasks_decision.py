"""记录用户「暂不接 WPS」的交付范围决定（A01/A09/A11 保持 blocked，不冒充通过）。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
path = ROOT / "TASKS.json"
data = json.loads(path.read_text(encoding="utf-8"))

DECISION = (
    "交付范围决定（2026-12-09 用户明确指示「暂不接 WPS」）：按当前范围交付；"
    "WPS 相关 T16–T20/T24/T28 保持未通过/仅 mock 披露，A01/A09/A11 维持 blocked；"
    "后续提供 WPS 应用凭证、官方回调与真实文档 ID 后按 docs/wps-probe.md §4 复测即可转 done，无需重构。"
)

for task in data["tasks"]:
    if task["id"] in {"A01", "A09", "A11"}:
        evidence = task.get("evidence") or []
        if not any("暂不接 WPS" in str(item) for item in evidence):
            evidence.append(DECISION)
        task["evidence"] = evidence
        task["status"] = "blocked"
        blocker = task.get("blocker")
        if isinstance(blocker, dict):
            blocker["user_decision"] = "暂不接 WPS（2026-12-09），按当前范围交付；待授权材料补齐后复测。"

path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print([(t["id"], t["status"]) for t in data["tasks"]])

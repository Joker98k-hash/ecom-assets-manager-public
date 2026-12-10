"""生成尚未实现的 API 路由占位模块（已存在则跳过）。"""
from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
API = ROOT / "backend" / "app" / "api" / "v1"

STUBS = {
    "products": "产品资料/品类查询（A03）",
    "imports": "统一导入引擎 preview/commit（A03/A09）",
    "scenes": "使用场景（A05）",
    "image_sets": "轻量素材组/图片/A+（A05/A06）",
    "assets": "素材上传/元数据/原图/缩略图（A04/A07）",
    "tags": "标签 CRUD/批量打标（A07）",
    "filters": "四项组合筛选候选（A05/A06）",
    "operations": "预演/提交统一入口（A02 起）",
    "trash": "回收站/恢复（A07）",
    "exports": "ZIP 导出与 A+ 长图（A08）",
    "sources": "WPS 数据源（A09）",
    "maintenance": "备份/恢复/检查（A10）",
}

for module, desc in STUBS.items():
    path = API / f"{module}.py"
    if path.exists():
        continue
    path.write_text(
        f'"""{desc}"""\n\nfrom __future__ import annotations\n\nfrom fastapi import APIRouter\n\nrouter = APIRouter()\n',
        encoding="utf-8",
    )
print("stubs ok")

"""A11 性能门槛：1000 SKU / 10000 素材元数据下的查询与浏览延迟。

在独立测试库生成数据（不要求每张都是大原图），记录真实耗时到 artifacts/perf-report.json，
不达标时如实记录而不是宣称通过。热缓存元数据筛选目标 P95 < 500ms，本地硬上限 2000ms。
"""

from __future__ import annotations

import json
import statistics
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import insert

from backend.app.db.models import (
    Asset,
    AssetTag,
    Category,
    ImageSet,
    ImageSetItem,
    Product,
    Scene,
    Tag,
)
from backend.app.db.session import Database, utcnow

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SKU_COUNT = 1000
ASSET_COUNT = 10000
CATEGORY_COUNT = 15


def _seed_scale_data(database: Database) -> dict:
    now = utcnow()
    categories = [
        {"id": str(uuid.uuid4()), "name": f"品类-{index:02d}", "name_key": f"品类-{index:02d}",
         "sort_order": index, "created_at": now, "updated_at": now}
        for index in range(CATEGORY_COUNT)
    ]
    products = []
    scenes = []
    image_sets = []
    for index in range(SKU_COUNT):
        product_id = str(uuid.uuid4())
        products.append(
            {
                "id": product_id,
                "category_id": categories[index % CATEGORY_COUNT]["id"],
                "sku_code": f"PERF{index:05d}",
                "product_name": f"性能测试产品-{index:05d}",
                "spec": "",
                "note": "",
                "revision": 1,
                "created_at": now,
                "updated_at": now,
            }
        )
        scene_id = str(uuid.uuid4())
        scenes.append(
            {
                "id": scene_id,
                "sku_id": product_id,
                "name": "车库架" if index % 2 == 0 else "书架",
                "name_key": "车库架" if index % 2 == 0 else "书架",
                "note": "",
                "sort_order": 0,
                "created_at": now,
                "updated_at": now,
            }
        )
        for group_index in range(2):
            image_sets.append(
                {
                    "id": str(uuid.uuid4()),
                    "scene_id": scene_id,
                    "optional_label": f"组{group_index}",
                    "revision": 1,
                    "created_at": now,
                    "updated_at": now,
                }
            )
    assets = []
    for index in range(ASSET_COUNT):
        digest = f"{index:064x}"
        assets.append(
            {
                "id": str(uuid.uuid4()),
                "original_name": f"素材-{index:05d}.png",
                "content_hash": digest,
                "storage_key": f"originals/{digest[:2]}/{digest}.png",
                "mime_type": "image/png",
                "original_width": 900,
                "original_height": 900,
                "display_width": 900,
                "display_height": 900,
                "byte_size": 1024,
                "thumbnail_key": None,
                "thumbnail_state": "ready",
                "status": "library",
                "deleted_at": None,
                "revision": 1,
                "created_at": now,
                "updated_at": now,
            }
        )
    tags = [
        {"id": str(uuid.uuid4()), "name": f"标签-{index:02d}", "name_key": f"标签-{index:02d}",
         "color": None, "created_at": now, "updated_at": now}
        for index in range(20)
    ]
    items = []
    asset_per_set = ASSET_COUNT // len(image_sets)
    layout = ["main", "extra", "extra", "other"]
    for set_index, image_set in enumerate(image_sets):
        for offset in range(asset_per_set):
            asset_index = set_index * asset_per_set + offset
            item_type = layout[offset % len(layout)]
            sort_order = offset // len(layout) if item_type != "main" else offset
            items.append(
                {
                    "id": str(uuid.uuid4()),
                    "image_set_id": image_set["id"],
                    "asset_id": assets[asset_index]["id"],
                    "type": item_type,
                    "title": "",
                    "sort_order": sort_order,
                    "module_id": None,
                    "device": None,
                    "created_at": now,
                    "updated_at": now,
                    "removed_at": None,
                }
            )
    # 保证每个 (set,type) 内 sort_order 唯一：重写为顺序
    counters: dict[tuple[str, str], int] = {}
    for item in items:
        key = (item["image_set_id"], item["type"])
        item["sort_order"] = counters.get(key, 0)
        counters[key] = item["sort_order"] + 1
    asset_tags = []
    for index, asset in enumerate(assets):
        for tag_offset in range(2):
            asset_tags.append(
                {
                    "asset_id": asset["id"],
                    "tag_id": tags[(index + tag_offset) % len(tags)]["id"],
                    "created_at": now,
                }
            )
    with database.session() as session:
        session.execute(insert(Category), categories)
        session.execute(insert(Product), products)
        session.execute(insert(Scene), scenes)
        session.execute(insert(ImageSet), image_sets)
        session.execute(insert(Asset), assets)
        session.execute(insert(Tag), tags)
        session.execute(insert(ImageSetItem), items)
        session.execute(insert(AssetTag), asset_tags)
    return {
        "products": products,
        "categories": categories,
        "image_sets": image_sets,
        "assets": assets,
        "tags": tags,
    }


def _timed(client, url: str, params: dict, repeat: int = 5) -> list[float]:
    durations: list[float] = []
    for _ in range(repeat):
        start = time.perf_counter()
        response = client.get(url, params=params)
        elapsed = (time.perf_counter() - start) * 1000
        assert response.status_code == 200, response.text
        durations.append(elapsed)
    return durations


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(0.95 * (len(ordered) - 1))))
    return ordered[index]


@pytest.mark.slow
def test_scale_queries_under_threshold(client, database) -> None:
    seed = _seed_scale_data(database)
    product = seed["products"][500]
    category = seed["categories"][3]
    set_id = seed["image_sets"][10]["id"]
    tag_ids = [seed["tags"][0]["id"], seed["tags"][1]["id"]]

    measurements: dict[str, dict[str, float]] = {}
    samples: dict[str, list[float]] = {
        "products_exact_sku": _timed(client, "/api/v1/products", {"q": product["sku_code"]}),
        "products_name_search": _timed(client, "/api/v1/products", {"q": "性能测试产品-005"}),
        "products_category_page": _timed(client, "/api/v1/products", {"category_id": category["id"], "limit": 50}),
        "image_sets_by_sku": _timed(client, "/api/v1/image-sets", {"sku_id": product["id"]}),
        "image_sets_by_category": _timed(client, "/api/v1/image-sets", {"category_id": category["id"], "limit": 50}),
        "image_sets_unassigned": _timed(client, "/api/v1/image-sets", {"asin_state": "unassigned", "limit": 50}),
        "assets_by_category": _timed(client, "/api/v1/assets", {"category_id": category["id"], "limit": 50}),
        "assets_deep_page": _timed(client, "/api/v1/assets", {"offset": 9000, "limit": 50}),
        "assets_tags_and": _timed(client, "/api/v1/assets", {"tag_ids": tag_ids, "tag_mode": "all", "limit": 50}),
        "filters": _timed(client, "/api/v1/filters", {}),
        "image_set_detail": _timed(client, f"/api/v1/image-sets/{set_id}", {}),
    }
    for name, values in samples.items():
        measurements[name] = {
            "p50_ms": round(statistics.median(values), 2),
            "p95_ms": round(_p95(values), 2),
            "max_ms": round(max(values), 2),
            "samples": len(values),
        }
    metadata_latencies = [
        value
        for name, values in samples.items()
        if name != "image_set_detail"
        for value in values
    ]
    report = {
        "generated_at": utcnow(),
        "scale": {"sku": SKU_COUNT, "assets": ASSET_COUNT, "categories": CATEGORY_COUNT,
                  "image_sets": len(seed["image_sets"]), "tags": len(seed["tags"])},
        "measurements": measurements,
        "metadata_filter_p50_ms": round(statistics.median(metadata_latencies), 2),
        "metadata_filter_p95_ms": round(_p95(metadata_latencies), 2),
        "thresholds": {"target_p95_ms": 500, "hard_limit_ms": 2000},
        "device": {"os": __import__("platform").platform()},
    }
    artifacts_dir = PROJECT_ROOT / "artifacts"
    artifacts_dir.mkdir(exist_ok=True)
    (artifacts_dir / "perf-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    # 硬上限：超过 2s 视为真实性能问题
    worst = max(item["p95_ms"] for item in measurements.values())
    assert worst < 2000, f"最慢 P95 {worst}ms 超过硬上限；见 artifacts/perf-report.json"
    # 目标值只记录，不静默宣称达标
    if report["metadata_filter_p95_ms"] >= 500:
        report["warning"] = "元数据筛选 P95 超过 500ms 目标，需要在验收报告披露"
        (artifacts_dir / "perf-report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )

"""A03 验收：原始产品资料 XLSX 62 SKU / 15 品类，重复导入无新增。"""

from __future__ import annotations

from pathlib import Path


def _preview_file(client, reference_dir: Path, mode: str = "insert_only") -> dict:
    data = (reference_dir / "产品资料.xlsx").read_bytes()
    response = client.post(
        "/api/v1/product-imports/preview-file",
        files={"file": ("产品资料.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"mode": mode},
    )
    body = response.json()
    assert response.status_code < 300, body
    assert body["ok"] is True, body
    return body["data"]


def test_actual_workbook_preview_counts(client, reference_dir: Path) -> None:
    batch = _preview_file(client, reference_dir)
    counts = batch["counts"]
    assert counts["total"] == 62, counts
    assert counts["insert"] == 62, counts
    assert counts["error"] == 0, counts
    assert counts["conflict"] == 0, counts
    assert batch["mapping"]["has_header"] is True
    # 三列映射：品类/产品/SKU
    assert set(batch["mapping"]["columns"]) >= {"category", "product_name", "sku_code"}
    assert batch["rows_total"] == 62


def test_actual_workbook_commit_and_reimport(client, reference_dir: Path) -> None:
    batch = _preview_file(client, reference_dir)
    commit = client.post(
        f"/api/v1/product-imports/{batch['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    ).json()
    assert commit["ok"] is True, commit
    assert commit["data"]["created"] == 62, commit

    categories = client.get("/api/v1/categories").json()["data"]["items"]
    assert len(categories) == 15, len(categories)
    products = client.get("/api/v1/products", params={"limit": 100}).json()["data"]
    assert products["total"] == 62

    # 再次导入相同文件：不新增、不清空，全部 unchanged
    batch2 = _preview_file(client, reference_dir)
    assert batch2["counts"]["insert"] == 0, batch2["counts"]
    assert batch2["counts"]["unchanged"] == 62, batch2["counts"]
    commit2 = client.post(
        f"/api/v1/product-imports/{batch2['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    ).json()
    assert commit2["data"]["created"] == 0
    products = client.get("/api/v1/products", params={"limit": 100}).json()["data"]
    assert products["total"] == 62

    # 重复提交同一批次幂等
    again = client.post(
        f"/api/v1/product-imports/{batch['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    ).json()
    assert again["data"]["already_committed"] is True
    assert again["data"]["created"] == 0


def test_sku_text_preserved_and_search_same_record(client, reference_dir: Path) -> None:
    batch = _preview_file(client, reference_dir)
    client.post(
        f"/api/v1/product-imports/{batch['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    )
    products = client.get("/api/v1/products", params={"limit": 100}).json()["data"]["items"]
    sample = products[0]
    assert isinstance(sample["sku_code"], str)
    assert sample["product_name"]

    # SKU / 产品名称查询到同一条记录
    by_sku = client.get("/api/v1/products", params={"q": sample["sku_code"]}).json()["data"]
    assert by_sku["items"][0]["id"] == sample["id"]
    by_name = client.get("/api/v1/products", params={"q": sample["product_name"]}).json()["data"]
    assert by_name["items"][0]["id"] == sample["id"]

    detail = client.get(f"/api/v1/products/{sample['id']}").json()["data"]
    assert detail["id"] == sample["id"]
    assert detail["category_name"]
    assert detail["stats"] == {"scenes": 0, "image_sets": 0, "assets": 0, "asins": 0}


def test_category_filter(client, reference_dir: Path) -> None:
    batch = _preview_file(client, reference_dir)
    client.post(
        f"/api/v1/product-imports/{batch['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    )
    categories = client.get("/api/v1/categories").json()["data"]["items"]
    target = categories[0]
    assert target["product_count"] > 0
    filtered = client.get("/api/v1/products", params={"category_id": target["id"], "limit": 100}).json()["data"]
    assert filtered["total"] == target["product_count"]
    assert all(item["category_id"] == target["id"] for item in filtered["items"])

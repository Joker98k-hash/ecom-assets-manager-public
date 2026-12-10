"""A07/T10/T11：标签 CRUD、批量增删、AND/OR、同组交集与全库检索准确性。"""

from __future__ import annotations

from backend.app.domain.search.service import search_assets
from backend.tests.conftest import assert_ok


def preview_op(client, operation: str, payload: dict) -> dict:
    response = client.post("/api/v1/operations/preview", json={"operation": operation, "payload": payload})
    body = response.json()
    assert response.status_code < 300, body
    return body["data"]


def commit_op(client, plan: dict) -> dict:
    assert plan.get("can_apply") is True, plan
    response = client.post(f"/api/v1/operations/{plan['plan_id']}/commit", json={"confirm": True})
    body = response.json()
    assert response.status_code < 300, body
    return body["data"]


def apply_op(client, operation: str, payload: dict) -> dict:
    return commit_op(client, preview_op(client, operation, payload))


def create_tag(client, name: str) -> dict:
    return assert_ok(client.post("/api/v1/tags", json={"name": name}))


def setup_set(client, factories, sku: str = "SKU001", name: str = "测试产品"):
    product, scene = factories.product_scene(sku=sku, name=name, category=f"品类-{sku}")
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id}))
    return product, scene, image_set


def add_main(client, set_id: str, asset_id: str) -> None:
    apply_op(client, "asset_set.attach", {"set_id": set_id, "assets": [{"asset_id": asset_id, "type": "main"}]})


def test_tag_create_and_list_counts(client, factories) -> None:
    asset = factories.asset("图1.png")
    tag = create_tag(client, "实景图")
    assert tag["reused"] is False
    again = create_tag(client, "实景图")
    assert again["reused"] is True
    assert again["id"] == tag["id"]

    apply_op(client, "tags.add", {"asset_ids": [asset.id], "tag_ids": [tag["id"]]})
    items = assert_ok(client.get("/api/v1/tags"))["items"]
    assert items[0]["asset_count"] == 1


def test_tag_add_is_idempotent_and_only_targets_given_assets(client, factories) -> None:
    asset_a = factories.asset("a.png")
    asset_b = factories.asset("b.png")
    tag_a = create_tag(client, "A标签")
    tag_b = create_tag(client, "B标签")

    result = apply_op(client, "tags.add", {"asset_ids": [asset_a.id, asset_a.id], "tag_ids": [tag_a["id"]]})
    assert result["result"]["count"] == 1
    # 重复添加不再产生记录
    apply_op(client, "tags.add", {"asset_ids": [asset_a.id], "tag_ids": [tag_a["id"]]})
    # 只作用于指定资产
    detail_b = assert_ok(client.get(f"/api/v1/assets/{asset_b.id}"))
    assert [tag["name"] for tag in detail_b["tags"]] == []
    detail_a = assert_ok(client.get(f"/api/v1/assets/{asset_a.id}"))
    assert [tag["name"] for tag in detail_a["tags"]] == ["A标签"]

    # 批量移除只移除指定标签
    apply_op(client, "tags.add", {"asset_ids": [asset_a.id], "tag_ids": [tag_b["id"]]})
    apply_op(client, "tags.remove", {"asset_ids": [asset_a.id], "tag_ids": [tag_a["id"]]})
    detail_a = assert_ok(client.get(f"/api/v1/assets/{asset_a.id}"))
    assert [tag["name"] for tag in detail_a["tags"]] == ["B标签"]


def test_tag_rename_merge_delete_with_impact(client, factories) -> None:
    asset = factories.asset("图.png")
    tag1 = create_tag(client, "旧标签")
    tag2 = create_tag(client, "新标签")
    apply_op(client, "tags.add", {"asset_ids": [asset.id], "tag_ids": [tag1["id"], tag2["id"]]})

    # 改名
    apply_op(client, "tags.rename", {"tag_id": tag1["id"], "new_name": "改名标签"})
    names = {item["name"] for item in assert_ok(client.get("/api/v1/tags"))["items"]}
    assert "改名标签" in names and "旧标签" not in names

    # 重名冲突
    plan = preview_op(client, "tags.rename", {"tag_id": tag1["id"], "new_name": "新标签"})
    assert plan["can_apply"] is False
    assert any(item["code"] == "DUPLICATE_TAG" for item in plan["conflicts"])

    # 合并：影响计数准确，原图保留，连接去重
    plan = preview_op(client, "tags.merge", {"tag_id": tag1["id"], "target_tag_id": tag2["id"]})
    assert plan["affected_assets"] == 1
    apply_op(client, "tags.merge", {"tag_id": tag1["id"], "target_tag_id": tag2["id"]})
    detail = assert_ok(client.get(f"/api/v1/assets/{asset.id}"))
    assert [tag["name"] for tag in detail["tags"]] == ["新标签"]

    # 删除标签：只删标签与关联，原图保留
    plan = preview_op(client, "tags.delete", {"tag_id": tag2["id"]})
    assert plan["affected_assets"] == 1
    apply_op(client, "tags.delete", {"tag_id": tag2["id"]})
    assert assert_ok(client.get("/api/v1/tags"))["items"] == []
    assert assert_ok(client.get(f"/api/v1/assets/{asset.id}"))["status"] == "library"
    assert factories.asset_row(asset.id) is not None


def test_search_tag_and_or_and_relation_intersection(client, factories, database) -> None:
    product_a, _scene_a, set_a = setup_set(client, factories, sku="SKU-A", name="产品A")
    _product_b, _scene_b, set_b = setup_set(client, factories, sku="SKU-B", name="产品B")
    asset1 = factories.asset("a-实景.png")
    asset2 = factories.asset("a-细节.png")
    asset3 = factories.asset("b-实景.png")
    add_main(client, set_a["id"], asset1.id)
    add_main(client, set_a["id"], asset2.id)
    add_main(client, set_b["id"], asset3.id)
    tag_real = create_tag(client, "实景图")
    tag_detail = create_tag(client, "细节图")
    apply_op(client, "tags.add", {"asset_ids": [asset1.id, asset3.id], "tag_ids": [tag_real["id"]]})
    apply_op(client, "tags.add", {"asset_ids": [asset2.id], "tag_ids": [tag_detail["id"]]})
    apply_op(client, "asin.assign", {"set_id": set_a["id"], "asins": ["B0AAAA1111"]})

    with database.session() as session:
        # AND：两个标签都要
        items, total = search_assets(session, tag_ids=[tag_real["id"], tag_detail["id"]], tag_mode="all")
        assert [item["id"] for item in items] == []
        # OR：任一标签
        items, total = search_assets(session, tag_ids=[tag_real["id"], tag_detail["id"]], tag_mode="any")
        assert total == 3
        # 标签 + SKU（同一使用关系）
        items, total = search_assets(session, sku_id=product_a.id, tag_ids=[tag_real["id"]])
        assert [item["id"] for item in items] == [asset1.id]
        # 标签 + ASIN（同一素材组的 ASIN 条件）
        items, total = search_assets(session, asin="B0AAAA1111", tag_ids=[tag_real["id"]])
        assert [item["id"] for item in items] == [asset1.id]
        # 未归类资产（无使用关系）也在全库默认结果中
        loose = factories.asset("未归类.png", status="unclassified")
        items, total = search_assets(session, q="未归类")
        assert [item["id"] for item in items] == [loose.id]
        # 回收站默认不含
        trash_asset = factories.asset("回收.png", status="trash")
        items, total = search_assets(session, q="回收")
        assert total == 0
        assert trash_asset.id


def test_search_avoids_cross_relation_false_match(client, factories, database) -> None:
    product, _scene, image_set = setup_set(client, factories)
    asset = factories.asset("交叉.png")
    add_main(client, image_set["id"], asset.id)
    apply_op(client, "asin.assign", {"set_id": image_set["id"], "asins": ["B0AAAA1111"]})

    with database.session() as session:
        # 不存在的 ASIN 不能匹配
        items, total = search_assets(session, asin="B0ZZZZ9999")
        assert total == 0
        # 其他 SKU 的图片类型条件不能匹配（类型存在但与 SKU 不同）
        items, total = search_assets(session, sku_id="not-exist", item_type="main")
        assert total == 0
        items, total = search_assets(session, sku_id=product.id, item_type="ap")
        assert total == 0
        items, total = search_assets(session, sku_id=product.id, item_type="main")
        assert [item["id"] for item in items] == [asset.id]

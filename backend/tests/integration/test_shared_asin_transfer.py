"""A05/T06/T07：共享 ASIN 影响范围、split 拆分、独立换图与复用不复制字节。"""

from __future__ import annotations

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


def make_set(client, scene_id: str, label: str | None = None) -> dict:
    return assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene_id, "optional_label": label}))


def test_shared_set_requires_explicit_policy(client, factories) -> None:
    _product, scene = factories.product_scene()
    shared = make_set(client, scene.id, "共享组")
    asset = factories.asset("共享图.png")
    apply_op(client, "asset_set.attach", {"set_id": shared["id"], "assets": [{"asset_id": asset.id, "type": "main"}]})
    apply_op(client, "asin.assign", {"set_id": shared["id"], "asins": ["B0AAAA1111", "B0BBBB2222"]})

    plan = preview_op(
        client,
        "asset_set.attach",
        {"set_id": shared["id"], "assets": [{"asset_id": asset.id, "type": "extra"}]},
    )
    assert plan["can_apply"] is False
    assert any(item["code"] == "SHARED_POLICY_REQUIRED" for item in plan["conflicts"])
    assert sorted(plan["conflicts"][0]["asins"]) == ["B0AAAA1111", "B0BBBB2222"]
    response = client.post(f"/api/v1/operations/{plan['plan_id']}/commit", json={"confirm": True})
    assert response.status_code == 409


def test_shared_all_policy_applies_to_whole_set(client, factories) -> None:
    _product, scene = factories.product_scene()
    shared = make_set(client, scene.id)
    asset = factories.asset("图.png")
    extra = factories.asset("附加图.png")
    apply_op(client, "asset_set.attach", {"set_id": shared["id"], "assets": [{"asset_id": asset.id, "type": "main"}]})
    apply_op(client, "asin.assign", {"set_id": shared["id"], "asins": ["B0AAAA1111", "B0BBBB2222"]})

    plan = preview_op(
        client,
        "asset_set.attach",
        {
            "set_id": shared["id"],
            "assets": [{"asset_id": extra.id, "type": "extra"}],
            "shared_policy": "all",
        },
    )
    assert plan["can_apply"] is True
    assert sorted(plan["affected_asins"]) == ["B0AAAA1111", "B0BBBB2222"]
    result = commit_op(client, plan)
    assert result["result"]["set_id"] == shared["id"]
    detail = assert_ok(client.get(f"/api/v1/image-sets/{shared['id']}"))
    assert detail["counts"]["extra"] == 1
    assert len(detail["asins"]) == 2


def test_shared_split_creates_independent_set_for_selected_asin(client, factories) -> None:
    _product, scene = factories.product_scene()
    shared = make_set(client, scene.id, "共享组")
    asset_a = factories.asset("主图.png")
    asset_b = factories.asset("附加图.png")
    apply_op(client, "asset_set.attach", {"set_id": shared["id"], "assets": [{"asset_id": asset_a.id, "type": "main"}]})
    apply_op(client, "asin.assign", {"set_id": shared["id"], "asins": ["B0AAAA1111", "B0BBBB2222"]})

    plan = preview_op(
        client,
        "asset_set.attach",
        {
            "set_id": shared["id"],
            "assets": [{"asset_id": asset_b.id, "type": "main"}],
            "shared_policy": "split",
            "selected_asins": ["B0BBBB2222"],
        },
    )
    assert plan["can_apply"] is True
    assert plan["affected_asins"] == ["B0BBBB2222"]
    assert plan["other_asins_unchanged"] == ["B0AAAA1111"]
    result = commit_op(client, plan)
    new_set_id = result["result"]["new_set_id"]
    assert new_set_id and new_set_id != shared["id"]

    original = assert_ok(client.get(f"/api/v1/image-sets/{shared['id']}"))
    new_set = assert_ok(client.get(f"/api/v1/image-sets/{new_set_id}"))
    # 原组只保留其他 ASIN，且原图片未变
    assert original["asins"] == ["B0AAAA1111"]
    assert len(original["normal_items"]) == 1
    assert original["normal_items"][0]["asset_id"] == asset_a.id
    # 新组继承了原图片引用 + 新增图片，且只关联被拆分 ASIN
    assert new_set["asins"] == ["B0BBBB2222"]
    new_assets = [item["asset_id"] for item in new_set["normal_items"]]
    assert asset_a.id in new_assets
    assert new_assets.count(asset_b.id) == 1
    # 原图只有一份资产记录
    assert factories.asset_row(asset_a.id) is not None
    assert factories.count_assets("主图.png") == 1


def test_replace_in_one_set_does_not_affect_other_set(client, factories) -> None:
    _product, scene = factories.product_scene()
    set_a = make_set(client, scene.id, "A")
    set_b = make_set(client, scene.id, "B")
    asset_shared = factories.asset("共用原图.png")
    asset_other = factories.asset("另一组图.png")
    asset_new = factories.asset("替换图.png")
    apply_op(
        client,
        "asset_set.attach",
        {"set_id": set_a["id"], "assets": [{"asset_id": asset_shared.id, "type": "main"}]},
    )
    apply_op(
        client,
        "asset_set.attach",
        {"set_id": set_b["id"], "assets": [{"asset_id": asset_other.id, "type": "main"}]},
    )
    apply_op(client, "asin.assign", {"set_id": set_a["id"], "asins": ["B0AAAA1111"]})
    apply_op(client, "asin.assign", {"set_id": set_b["id"], "asins": ["B0BBBB2222"]})
    detail_a = assert_ok(client.get(f"/api/v1/image-sets/{set_a['id']}"))
    item_id = detail_a["normal_items"][0]["id"]

    apply_op(
        client,
        "asset_set.replace",
        {"set_id": set_a["id"], "item_id": item_id, "new_asset_id": asset_new.id},
    )
    detail_a = assert_ok(client.get(f"/api/v1/image-sets/{set_a['id']}"))
    detail_b = assert_ok(client.get(f"/api/v1/image-sets/{set_b['id']}"))
    assert detail_a["normal_items"][0]["asset_id"] == asset_new.id
    # B 组及其 ASIN 不受影响
    assert detail_b["normal_items"][0]["asset_id"] == asset_other.id
    assert detail_b["asins"] == ["B0BBBB2222"]
    # 被替换掉的旧图资产仍然存在（未删除）
    assert factories.asset_row(asset_shared.id).status == "library"


def test_remove_items_soft_deletes_and_records_trash(client, factories) -> None:
    _product, scene = factories.product_scene()
    image_set = make_set(client, scene.id)
    asset = factories.asset("待移除.png")
    apply_op(
        client, "asset_set.attach", {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "main"}]}
    )
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    item_id = detail["normal_items"][0]["id"]
    apply_op(client, "asset_set.remove_items", {"set_id": image_set["id"], "item_ids": [item_id]})

    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert detail["normal_items"] == []
    trash = assert_ok(client.get("/api/v1/trash", params={"entity_type": "item"}))
    assert trash["total"] == 1
    entry = trash["items"][0]
    assert entry["snapshot"]["item"]["id"] == item_id
    assert entry["context"]["sku_code"] == "SKU001"
    # 原图仍可访问，未删除
    assert factories.asset_row(asset.id).status == "library"


def test_reuse_copies_references_not_bytes(client, factories) -> None:
    _product, scene = factories.product_scene()
    source = make_set(client, scene.id, "源组")
    asset = factories.asset("复用图.png")
    apply_op(client, "asset_set.attach", {"set_id": source["id"], "assets": [{"asset_id": asset.id, "type": "main"}]})
    apply_op(client, "asin.assign", {"set_id": source["id"], "asins": ["B0AAAA1111"]})

    result = apply_op(
        client,
        "asset_set.reuse",
        {"source_set_id": source["id"], "target_scene_id": scene.id},
    )
    target_set_id = result["result"]["target_set_id"]
    target = assert_ok(client.get(f"/api/v1/image-sets/{target_set_id}"))
    source_detail = assert_ok(client.get(f"/api/v1/image-sets/{source['id']}"))
    assert target["normal_items"][0]["asset_id"] == asset.id
    # 不复制 ASIN
    assert target["asins"] == []
    assert source_detail["asins"] == ["B0AAAA1111"]
    # 资产记录仍只有一份
    assert factories.count_assets("复用图.png") == 1

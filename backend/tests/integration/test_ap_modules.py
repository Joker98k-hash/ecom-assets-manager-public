"""A05/T13：A+ PC/Mobile 配对、缺端、排序、模块移除，长图不改原图。"""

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


def setup_set(client, factories):
    _product, scene = factories.product_scene()
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id, "optional_label": "A+"}))
    return image_set


def test_ap_module_pc_mobile_pairing_and_missing_device(client, factories) -> None:
    image_set = setup_set(client, factories)
    asset_pc = factories.asset("a-plus-pc.png", width=1464, height=600)
    asset_mobile = factories.asset("a-plus-mobile.png", width=600, height=450)
    module = apply_op(client, "ap_module.create", {"set_id": image_set["id"], "title": "场景展示"})
    module_id = module["result"]["module_id"]

    apply_op(
        client,
        "asset_set.attach",
        {
            "set_id": image_set["id"],
            "assets": [{"asset_id": asset_pc.id, "type": "ap", "module_id": module_id, "device": "pc"}],
        },
    )
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    ap = detail["ap_modules"][0]
    assert ap["pc"]["asset_id"] == asset_pc.id
    assert ap["mobile"] is None
    assert ap["missing_devices"] == ["mobile"]

    apply_op(
        client,
        "asset_set.attach",
        {
            "set_id": image_set["id"],
            "assets": [{"asset_id": asset_mobile.id, "type": "ap", "module_id": module_id, "device": "mobile"}],
        },
    )
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    ap = detail["ap_modules"][0]
    assert ap["pc"]["asset_id"] == asset_pc.id
    assert ap["mobile"]["asset_id"] == asset_mobile.id
    assert ap["missing_devices"] == []


def test_ap_device_slot_occupied_requires_replace(client, factories) -> None:
    image_set = setup_set(client, factories)
    asset1 = factories.asset("pc-1.png")
    asset2 = factories.asset("pc-2.png")
    module = apply_op(client, "ap_module.create", {"set_id": image_set["id"], "title": "模块"})
    module_id = module["result"]["module_id"]
    apply_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": asset1.id, "type": "ap", "module_id": module_id, "device": "pc"}]},
    )
    plan = preview_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": asset2.id, "type": "ap", "module_id": module_id, "device": "pc"}]},
    )
    assert plan["can_apply"] is False
    assert any(item["code"] == "AP_POSITION_OCCUPIED" for item in plan["conflicts"])


def test_ap_module_reorder_and_remove(client, factories) -> None:
    image_set = setup_set(client, factories)
    assert image_set["id"]
    asset = factories.asset("ap-图.png")
    m1 = apply_op(client, "ap_module.create", {"set_id": image_set["id"], "title": "模块一"})["result"]["module_id"]
    m2 = apply_op(client, "ap_module.create", {"set_id": image_set["id"], "title": "模块二"})["result"]["module_id"]
    apply_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "ap", "module_id": m1, "device": "pc"}]},
    )
    apply_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "ap", "module_id": m2, "device": "pc"}]},
    )
    apply_op(client, "asset_set.reorder", {"set_id": image_set["id"], "ordered_module_ids": [m2, m1]})
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert [module["id"] for module in detail["ap_modules"]] == [m2, m1]

    # 移除模块：软删其端引用并写入回收站，原图资产保留
    apply_op(client, "ap_module.remove", {"set_id": image_set["id"], "module_id": m1})
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert [module["id"] for module in detail["ap_modules"]] == [m2]
    assert detail["counts"]["ap"] == 1
    trash = assert_ok(client.get("/api/v1/trash", params={"entity_type": "item"}))
    assert trash["total"] == 1
    assert factories.asset_row(asset.id).status == "library"


def test_ap_module_validation(client, factories) -> None:
    image_set = setup_set(client, factories)
    asset = factories.asset("x.png")
    # A+ 缺 module/device
    plan = preview_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "ap"}]},
    )
    assert plan["can_apply"] is False
    assert any(item["code"] == "INVALID_MODULE" for item in plan["conflicts"])
    # 普通图片不允许带 module
    plan = preview_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "main", "module_id": "x"}]},
    )
    assert plan["can_apply"] is True
    result = commit_op(client, plan)
    assert result["result"]["created"][0]["type"] == "main"


def test_normal_reorder_requires_full_scope(client, factories) -> None:
    image_set = setup_set(client, factories)
    a1 = factories.asset("1.png")
    a2 = factories.asset("2.png")
    apply_op(client, "asset_set.attach", {"set_id": image_set["id"], "assets": [{"asset_id": a1.id, "type": "main"}]})
    apply_op(client, "asset_set.attach", {"set_id": image_set["id"], "assets": [{"asset_id": a2.id, "type": "main"}]})
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    ids = [item["id"] for item in detail["normal_items"]]
    assert len(ids) == 2

    partial = preview_op(
        client,
        "asset_set.reorder",
        {"set_id": image_set["id"], "type": "main", "ordered_item_ids": [ids[0]]},
    )
    assert partial["can_apply"] is False
    assert any(item["code"] == "ORDER_SCOPE_MISMATCH" for item in partial["conflicts"])

    apply_op(
        client,
        "asset_set.reorder",
        {"set_id": image_set["id"], "type": "main", "ordered_item_ids": [ids[1], ids[0]]},
    )
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert [item["id"] for item in detail["normal_items"]] == [ids[1], ids[0]]
    assert [item["sort_order"] for item in detail["normal_items"]] == [0, 1]

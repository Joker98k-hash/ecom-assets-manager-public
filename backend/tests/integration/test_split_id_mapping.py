"""任务 1：拆分后按源 ID 校验并翻译为目标组 ID（attach / replace）。"""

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


def main_item(client, set_id: str) -> dict:
    detail = assert_ok(client.get(f"/api/v1/image-sets/{set_id}"))
    items = [item for item in detail["normal_items"] if item["type"] == "main"]
    assert items, detail
    return items[0]


def test_split_replace_rewrites_to_new_set_item(client, factories) -> None:
    """仅替换 B0UXAUD002 的主图：新组落到新条目，原组保持原图。"""
    _product, scene = factories.product_scene(sku="000471", name="47 英寸侧围栏车库架")
    shared = make_set(client, scene.id, "促销组")
    asset_a = factories.asset("主图-旧.png")
    asset_b = factories.asset("主图-新.png")
    apply_op(client, "asset_set.attach", {"set_id": shared["id"], "assets": [{"asset_id": asset_a.id, "type": "main"}]})
    apply_op(client, "asin.assign", {"set_id": shared["id"], "asins": ["B0UXAUD001", "B0UXAUD002"]})

    source_item = main_item(client, shared["id"])

    plan = preview_op(
        client,
        "asset_set.replace",
        {
            "set_id": shared["id"],
            "item_id": source_item["id"],
            "new_asset_id": asset_b.id,
            "shared_policy": "split",
            "selected_asins": ["B0UXAUD002"],
        },
    )
    assert plan["split_required"] is True
    assert sorted(plan["affected_asins"]) == ["B0UXAUD002"]
    result = commit_op(client, plan)
    payload = result["result"]
    new_set_id = payload["new_set_id"] or payload["set_id"]
    assert new_set_id != shared["id"]

    new_detail = assert_ok(client.get(f"/api/v1/image-sets/{new_set_id}"))
    old_detail = assert_ok(client.get(f"/api/v1/image-sets/{shared['id']}"))

    new_main = next(item for item in new_detail["normal_items"] if item["type"] == "main")
    old_main = next(item for item in old_detail["normal_items"] if item["type"] == "main")

    assert new_detail["asins"] == ["B0UXAUD002"]
    assert old_detail["asins"] == ["B0UXAUD001"]
    assert new_main["asset"]["id"] == asset_b.id, "新组主图应替换为新素材"
    assert old_main["asset"]["id"] == asset_a.id, "原组主图不应被改动"
    assert new_main["id"] != old_main["id"], "新组条目必须是克隆后的独立行"


def test_split_attach_ap_maps_module_to_new_set(client, factories) -> None:
    """共享组拆分后给 A+ 模块补移动端：源 module_id 需翻译到新组模块。"""
    _product, scene = factories.product_scene(sku="000472", name="共享 A+ 产品")
    shared = make_set(client, scene.id, "共享组")
    pc_asset = factories.asset("A+PC.png")
    mobile_asset = factories.asset("A+移动.png")

    module = apply_op(client, "ap_module.create", {"set_id": shared["id"], "title": "承重展示"})
    module_id = module["result"]["module_id"]
    apply_op(
        client,
        "asset_set.attach",
        {
            "set_id": shared["id"],
            "assets": [{"asset_id": pc_asset.id, "type": "ap", "module_id": module_id, "device": "pc"}],
        },
    )
    apply_op(client, "asin.assign", {"set_id": shared["id"], "asins": ["B0UXAUD001", "B0UXAUD002"]})

    plan = preview_op(
        client,
        "asset_set.attach",
        {
            "set_id": shared["id"],
            "assets": [{"asset_id": mobile_asset.id, "type": "ap", "module_id": module_id, "device": "mobile"}],
            "shared_policy": "split",
            "selected_asins": ["B0UXAUD002"],
        },
    )
    assert plan["can_apply"] is True, plan
    result = commit_op(client, plan)
    new_set_id = result["result"]["new_set_id"] or result["result"]["set_id"]
    assert new_set_id != shared["id"]

    new_detail = assert_ok(client.get(f"/api/v1/image-sets/{new_set_id}"))
    old_detail = assert_ok(client.get(f"/api/v1/image-sets/{shared['id']}"))

    new_module = new_detail["ap_modules"][0]
    old_module = old_detail["ap_modules"][0]
    assert new_module["id"] != old_module["id"], "新组模块应是克隆后的独立行"
    assert new_module["pc"]["asset"]["id"] == pc_asset.id, "克隆应带上原 PC 图"
    assert new_module["mobile"]["asset"]["id"] == mobile_asset.id, "移动端应写入新组模块"
    assert old_module["mobile"] is None, "原组不应被写入移动端"

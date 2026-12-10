"""任务 1 第 5 点：拆分后重排、移出、A+ 模块编辑同样按映射定位到新组。"""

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


def extras(detail: dict) -> list[dict]:
    return [item for item in detail["normal_items"] if item["type"] == "extra"]


def test_split_reorder_uses_mapped_item_ids(client, factories) -> None:
    _product, scene = factories.product_scene(sku="000481", name="拆分重排产品")
    shared = make_set(client, scene.id, "共享组")
    first = factories.asset("配图-1.png")
    second = factories.asset("配图-2.png")
    apply_op(
        client,
        "asset_set.attach",
        {
            "set_id": shared["id"],
            "assets": [
                {"asset_id": first.id, "type": "extra"},
                {"asset_id": second.id, "type": "extra"},
            ],
        },
    )
    apply_op(client, "asin.assign", {"set_id": shared["id"], "asins": ["B0UXAUD001", "B0UXAUD002"]})

    before = extras(assert_ok(client.get(f"/api/v1/image-sets/{shared['id']}")))
    ordered = [item["id"] for item in before]
    plan = preview_op(
        client,
        "asset_set.reorder",
        {
            "set_id": shared["id"],
            "type": "extra",
            "ordered_item_ids": list(reversed(ordered)),
            "shared_policy": "split",
            "selected_asins": ["B0UXAUD002"],
        },
    )
    result = commit_op(client, plan)
    new_set_id = result["result"].get("new_set_id") or result["result"]["set_id"]
    assert new_set_id != shared["id"]

    new_extras = extras(assert_ok(client.get(f"/api/v1/image-sets/{new_set_id}")))
    old_extras = extras(assert_ok(client.get(f"/api/v1/image-sets/{shared['id']}")))
    assert new_extras[0]["asset"]["id"] == second.id, "新组应完成倒序"
    assert old_extras[0]["asset"]["id"] == first.id, "原组顺序不应被改动"


def test_split_remove_items_uses_mapped_item_ids(client, factories) -> None:
    _product, scene = factories.product_scene(sku="000482", name="拆分移出产品")
    shared = make_set(client, scene.id, "共享组")
    keep = factories.asset("保留.png")
    drop = factories.asset("移出.png")
    apply_op(
        client,
        "asset_set.attach",
        {
            "set_id": shared["id"],
            "assets": [
                {"asset_id": keep.id, "type": "extra"},
                {"asset_id": drop.id, "type": "extra"},
            ],
        },
    )
    apply_op(client, "asin.assign", {"set_id": shared["id"], "asins": ["B0UXAUD001", "B0UXAUD002"]})
    items = extras(assert_ok(client.get(f"/api/v1/image-sets/{shared['id']}")))
    drop_item = next(item for item in items if item["asset"]["id"] == drop.id)

    plan = preview_op(
        client,
        "asset_set.remove_items",
        {
            "set_id": shared["id"],
            "item_ids": [drop_item["id"]],
            "shared_policy": "split",
            "selected_asins": ["B0UXAUD002"],
        },
    )
    result = commit_op(client, plan)
    new_set_id = result["result"].get("new_set_id") or result["result"]["set_id"]
    assert new_set_id != shared["id"]

    new_extras = extras(assert_ok(client.get(f"/api/v1/image-sets/{new_set_id}")))
    old_extras = extras(assert_ok(client.get(f"/api/v1/image-sets/{shared['id']}")))
    assert [item["asset"]["id"] for item in new_extras] == [keep.id], "新组应只剩保留图"
    assert len(old_extras) == 2, "原组两张图都应保留"


def test_split_ap_module_rename_uses_mapped_module_id(client, factories) -> None:
    _product, scene = factories.product_scene(sku="000483", name="拆分模块改名产品")
    shared = make_set(client, scene.id, "共享组")
    module = apply_op(client, "ap_module.create", {"set_id": shared["id"], "title": "旧标题"})
    module_id = module["result"]["module_id"]
    apply_op(client, "asin.assign", {"set_id": shared["id"], "asins": ["B0UXAUD001", "B0UXAUD002"]})

    plan = preview_op(
        client,
        "ap_module.rename",
        {
            "set_id": shared["id"],
            "module_id": module_id,
            "title": "新标题",
            "shared_policy": "split",
            "selected_asins": ["B0UXAUD002"],
        },
    )
    result = commit_op(client, plan)
    new_set_id = result["result"].get("new_set_id") or result["result"]["set_id"]
    assert new_set_id != shared["id"]

    new_detail = assert_ok(client.get(f"/api/v1/image-sets/{new_set_id}"))
    old_detail = assert_ok(client.get(f"/api/v1/image-sets/{shared['id']}"))
    assert new_detail["ap_modules"][0]["title"] == "新标题"
    assert old_detail["ap_modules"][0]["title"] == "旧标题", "原组模块标题不应被改动"
    assert new_detail["ap_modules"][0]["id"] != old_detail["ap_modules"][0]["id"]

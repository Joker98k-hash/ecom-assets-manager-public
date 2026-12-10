"""任务 3：A+ 双端齐全必须按模块计算（列表汇总 + 详情 missing_devices）。"""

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


def summary_of(client, set_id: str) -> dict:
    page = assert_ok(client.get("/api/v1/image-sets?limit=100"))
    return next(item for item in page["items"] if item["id"] == set_id)


def test_ap_completeness_is_per_module(client, factories) -> None:
    _product, scene = factories.product_scene(sku="000511", name="双端完备产品")
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id}))
    pc = factories.asset("PC.png")
    mobile = factories.asset("移动.png")

    module = apply_op(client, "ap_module.create", {"set_id": image_set["id"], "title": "模块一"})
    module_id = module["result"]["module_id"]
    apply_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": pc.id, "type": "ap", "module_id": module_id, "device": "pc"}]},
    )

    summary = summary_of(client, image_set["id"])
    assert summary["ap_module_count"] == 1
    assert summary["ap_complete_module_count"] == 0, "只有 PC 端不能算齐全"
    assert summary["ap_missing_module_count"] == 1

    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert detail["ap_modules"][0]["missing_devices"] == ["mobile"]

    apply_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": mobile.id, "type": "ap", "module_id": module_id, "device": "mobile"}]},
    )
    summary = summary_of(client, image_set["id"])
    assert summary["ap_complete_module_count"] == 1
    assert summary["ap_missing_module_count"] == 0
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert detail["ap_modules"][0]["missing_devices"] == []


def test_completeness_not_inferred_from_group_devices(client, factories) -> None:
    """两个模块各只有一个不同的端：整组 ap_devices 为 pc+mobile，但没有任何模块齐全。"""
    _product, scene = factories.product_scene(sku="000512", name="错位端产品")
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id}))
    pc = factories.asset("PC.png")
    mobile = factories.asset("移动.png")
    m1 = apply_op(client, "ap_module.create", {"set_id": image_set["id"], "title": "模块一"})["result"]["module_id"]
    m2 = apply_op(client, "ap_module.create", {"set_id": image_set["id"], "title": "模块二"})["result"]["module_id"]
    apply_op(client, "asset_set.attach", {"set_id": image_set["id"], "assets": [{"asset_id": pc.id, "type": "ap", "module_id": m1, "device": "pc"}]})
    apply_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": mobile.id, "type": "ap", "module_id": m2, "device": "mobile"}]},
    )

    summary = summary_of(client, image_set["id"])
    assert summary["ap_devices"] == ["mobile", "pc"]
    assert summary["ap_complete_module_count"] == 0, "整组端别齐全不等于模块齐全"
    assert summary["ap_missing_module_count"] == 2

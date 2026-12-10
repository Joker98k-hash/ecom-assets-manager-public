"""回收站永久清理：A+ 模块与组内图片（素材走 /assets/purge）。"""

from __future__ import annotations

from backend.tests.conftest import assert_ok


def preview_op(client, operation: str, payload: dict) -> dict:
    response = client.post("/api/v1/operations/preview", json={"operation": operation, "payload": payload})
    body = response.json()
    assert response.status_code < 300, body
    return body["data"]


def apply_op(client, operation: str, payload: dict) -> dict:
    plan = preview_op(client, operation, payload)
    assert plan.get("can_apply") is True, plan
    response = client.post(f"/api/v1/operations/{plan['plan_id']}/commit", json={"confirm": True})
    body = response.json()
    assert response.status_code < 300, body
    return body["data"]


def test_purge_trashed_ap_module(client, factories) -> None:
    _product, scene = factories.product_scene(sku="000551", name="模块清理产品")
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id}))
    asset = factories.asset("模块图.png")
    module = apply_op(client, "ap_module.create", {"set_id": image_set["id"], "title": "待删模块"})
    module_id = module["result"]["module_id"]
    apply_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "ap", "module_id": module_id, "device": "pc"}]},
    )
    apply_op(client, "ap_module.remove", {"set_id": image_set["id"], "module_id": module_id})

    trash = assert_ok(client.get("/api/v1/trash?entity_type=ap_module&limit=50"))
    assert any(item["entity_id"] == module_id for item in trash["items"])

    result = assert_ok(
        client.post("/api/v1/trash/purge", json={"entries": [{"entity_type": "ap_module", "entity_id": module_id}]})
    )
    assert [item["entity_id"] for item in result["deleted"]] == [module_id]
    assert result["deleted"][0]["items"] == 1

    trash_after = assert_ok(client.get("/api/v1/trash?entity_type=ap_module&limit=50"))
    assert all(item["entity_id"] != module_id for item in trash_after["items"])
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert all(module["id"] != module_id for module in detail["ap_modules"])


def test_purge_rejects_asset_and_missing_module(client) -> None:
    result = assert_ok(
        client.post(
            "/api/v1/trash/purge",
            json={
                "entries": [
                    {"entity_type": "asset", "entity_id": "a1"},
                    {"entity_type": "ap_module", "entity_id": "missing"},
                ]
            },
        )
    )
    codes = {item["code"] for item in result["skipped"]}
    assert "USE_ASSET_PURGE" in codes
    assert "MODULE_NOT_IN_TRASH" in codes
    assert result["deleted"] == []

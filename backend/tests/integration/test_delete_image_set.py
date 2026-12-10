"""素材组删除：单事务硬删组与关联，素材保留在素材库。"""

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


def test_delete_set_removes_set_and_children_but_keeps_assets(client, factories) -> None:
    _product, scene = factories.product_scene(sku="000541", name="可删素材组产品")
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id}))
    asset = factories.asset("组内图.png")
    apply_op(client, "asset_set.attach", {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "main"}]})
    module = apply_op(client, "ap_module.create", {"set_id": image_set["id"], "title": "模块"})
    assert module["result"]["module_id"]
    apply_op(client, "asin.assign", {"set_id": image_set["id"], "asins": ["B0DEL00001"]})

    plan = preview_op(client, "image_set.delete", {"set_id": image_set["id"]})
    assert plan["summary"]["item_count"] == 1
    assert plan["summary"]["module_count"] == 1
    assert plan["summary"]["asins"] == ["B0DEL00001"]
    result = commit_op(client, plan)["result"]
    assert result["deleted"] is True
    assert result["modules"] == 1

    # 组已不存在
    detail = client.get(f"/api/v1/image-sets/{image_set['id']}")
    assert detail.status_code == 404
    listing = assert_ok(client.get("/api/v1/image-sets?limit=100"))
    assert all(item["id"] != image_set["id"] for item in listing["items"])

    # 素材仍在素材库
    asset_after = assert_ok(client.get(f"/api/v1/assets/{asset.id}"))
    assert asset_after["status"] == "library"
    usage = asset_after["usage"]["image_set_items"]
    assert usage == [], "组内引用应一并清除"


def test_delete_missing_set_preview_reports_conflict(client) -> None:
    response = client.post(
        "/api/v1/operations/preview",
        json={"operation": "image_set.delete", "payload": {"set_id": "missing-set"}},
    )
    body = response.json()
    assert response.status_code < 300
    plan = body["data"]
    assert plan["can_apply"] is False
    assert any(item["code"] == "SET_NOT_FOUND" for item in plan["conflicts"])

"""任务 2：asset_set.attach_batch 的目标形态、模块暂存键与原子保存。"""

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


def test_batch_existing_set_keeps_type_and_promotes_status(client, factories) -> None:
    _product, scene = factories.product_scene(sku="000501", name="批量归类产品")
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id}))
    asset = factories.asset("主图候选.png")
    apply_op(client, "asset.set_status", {"asset_ids": [asset.id], "target_status": "unclassified"})

    plan = preview_op(
        client,
        "asset_set.attach_batch",
        {
            "target": {"kind": "existing_set", "set_id": image_set["id"]},
            "assets": [{"asset_id": asset.id, "type": "main"}],
        },
    )
    assert plan["can_apply"] is True, plan
    result = commit_op(client, plan)
    assert result["result"]["set_id"] == image_set["id"]

    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert detail["counts"]["main"] == 1, "必须采用当次选择的 main，而不是写死 extra"
    assert detail["counts"]["extra"] == 0
    asset_after = assert_ok(client.get(f"/api/v1/assets/{asset.id}"))
    assert asset_after["status"] == "library", "归类成功后 unclassified 应转为 library"


def test_batch_new_set_with_module_key(client, factories) -> None:
    _product, scene = factories.product_scene(sku="000502", name="新组加A+产品")
    pc = factories.asset("A+PC.png")
    mobile = factories.asset("A+移动.png")

    payload = {
        "target": {"kind": "new_set", "scene_id": scene.id, "label": "批量组"},
        "new_modules": [{"key": "module-1", "title": "承重展示"}],
        "assets": [
            {"asset_id": pc.id, "type": "ap", "module_key": "module-1", "device": "pc"},
            {"asset_id": mobile.id, "type": "ap", "module_key": "module-1", "device": "mobile"},
        ],
    }
    plan = preview_op(client, "asset_set.attach_batch", payload)
    assert plan["can_apply"] is True, plan
    assert [m["key"] for m in plan["new_modules"]] == ["module-1"]
    result = commit_op(client, plan)
    set_id = result["result"]["set_id"]

    detail = assert_ok(client.get(f"/api/v1/image-sets/{set_id}"))
    assert len(detail["ap_modules"]) == 1
    module = detail["ap_modules"][0]
    assert module["title"] == "承重展示"
    assert module["pc"]["asset"]["id"] == pc.id
    assert module["mobile"]["asset"]["id"] == mobile.id


def test_batch_new_scene_preview_writes_nothing(client, factories) -> None:
    product, _scene = factories.product_scene(sku="000503", name="新场景产品")
    asset = factories.asset("新场景图.png")
    scenes_before = len(assert_ok(client.get(f"/api/v1/scenes?sku_id={product.id}"))["items"])
    sets_before = assert_ok(client.get(f"/api/v1/image-sets?sku_id={product.id}"))["total"]

    plan = preview_op(
        client,
        "asset_set.attach_batch",
        {
            "target": {"kind": "new_scene", "sku_id": product.id, "scene_name": "圣诞促销"},
            "assets": [{"asset_id": asset.id, "type": "extra"}],
        },
    )
    assert plan["can_apply"] is True, plan

    # 未提交：不得创建场景或素材组
    assert len(assert_ok(client.get(f"/api/v1/scenes?sku_id={product.id}"))["items"]) == scenes_before
    assert assert_ok(client.get(f"/api/v1/image-sets?sku_id={product.id}"))["total"] == sets_before


def test_batch_new_scene_conflict_on_duplicate_name(client, factories) -> None:
    product, scene = factories.product_scene(sku="000504", name="重名场景产品")
    asset = factories.asset("图.png")
    first = preview_op(
        client,
        "asset_set.attach_batch",
        {
            "target": {"kind": "new_scene", "sku_id": product.id, "scene_name": scene.name},
            "assets": [{"asset_id": asset.id, "type": "extra"}],
        },
    )
    assert first["can_apply"] is False
    assert any(item["code"] == "SCENE_EXISTS" for item in first["conflicts"])
    assert first["target"]["existing_scene"]["id"] == scene.id


def test_batch_duplicate_ap_position_rejected(client, factories) -> None:
    _product, scene = factories.product_scene(sku="000505", name="重复端位产品")
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id}))
    a = factories.asset("A.png")
    b = factories.asset("B.png")
    plan = preview_op(
        client,
        "asset_set.attach_batch",
        {
            "target": {"kind": "existing_set", "set_id": image_set["id"]},
            "new_modules": [{"key": "m1", "title": "模块"}],
            "assets": [
                {"asset_id": a.id, "type": "ap", "module_key": "m1", "device": "pc"},
                {"asset_id": b.id, "type": "ap", "module_key": "m1", "device": "pc"},
            ],
        },
    )
    assert plan["can_apply"] is False
    assert any(item["code"] == "DUPLICATE_AP_POSITION" for item in plan["conflicts"])

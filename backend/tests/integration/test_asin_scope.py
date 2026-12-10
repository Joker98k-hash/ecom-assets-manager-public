"""A05/T05：同 SKU/场景多组分别关联不同 ASIN、未关联、转移与唯一性。

图片资源直接用测试库工厂构造（上传功能由 A04 测试覆盖）。
"""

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
    response = client.post("/api/v1/image-sets", json={"scene_id": scene_id, "optional_label": label})
    return assert_ok(response)


def attach(client, set_id: str, asset_id: str, item_type: str = "main", **extra) -> dict:
    payload = {"set_id": set_id, "assets": [{"asset_id": asset_id, "type": item_type}], **extra}
    return apply_op(client, "asset_set.attach", payload)


def test_two_sets_two_asins_and_unassigned_filter(client, factories) -> None:
    product, scene = factories.product_scene()
    set_a = make_set(client, scene.id, "默认")
    set_b = make_set(client, scene.id, "备选")
    asset = factories.asset("车库架图.png")

    attach(client, set_a["id"], asset.id, "main")
    attach(client, set_b["id"], asset.id, "main")

    apply_op(client, "asin.assign", {"set_id": set_a["id"], "asins": ["B0AAAA1111"]})
    apply_op(client, "asin.assign", {"set_id": set_b["id"], "asins": ["B0BBBB2222"]})

    # 按 ASIN 精确筛选：只返回对应组
    only_a = assert_ok(client.get("/api/v1/image-sets", params={"sku_id": product.id, "asin": "B0AAAA1111"}))
    assert only_a["total"] == 1
    assert only_a["items"][0]["id"] == set_a["id"]
    assert only_a["items"][0]["asins"] == ["B0AAAA1111"]

    both = assert_ok(client.get("/api/v1/image-sets", params={"sku_id": product.id}))
    assert both["total"] == 2

    # 未关联筛选
    unassigned = make_set(client, scene.id, "未关联组")
    result = assert_ok(
        client.get("/api/v1/image-sets", params={"sku_id": product.id, "asin_state": "unassigned"})
    )
    assert [item["id"] for item in result["items"]] == [unassigned["id"]]

    # 场景筛选
    by_scene = assert_ok(client.get("/api/v1/image-sets", params={"scene": "车库架"}))
    assert by_scene["total"] == 3

    # 组详情包含 SKU/场景/ASIN/图片顺序
    detail = assert_ok(client.get(f"/api/v1/image-sets/{set_a['id']}"))
    assert detail["product"]["sku_code"] == "SKU001"
    assert detail["scene"]["name"] == "车库架"
    assert detail["asins"] == ["B0AAAA1111"]
    assert detail["normal_items"][0]["asset_id"] == asset.id
    assert detail["normal_items"][0]["sort_order"] == 0
    assert detail["counts"]["main"] == 1


def test_asin_unique_per_scene_and_reassignment_rejected(client, factories) -> None:
    _product, scene = factories.product_scene()
    set_a = make_set(client, scene.id)
    set_b = make_set(client, scene.id)
    apply_op(client, "asin.assign", {"set_id": set_a["id"], "asins": ["B0AAAA1111"]})

    plan = preview_op(client, "asin.assign", {"set_id": set_b["id"], "asins": ["B0AAAA1111"]})
    assert plan["can_apply"] is False
    codes = {item["code"] for item in plan["conflicts"]}
    assert "ASIN_SCOPE_CONFLICT" in codes
    response = client.post(f"/api/v1/operations/{plan['plan_id']}/commit", json={"confirm": True})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ASIN_SCOPE_CONFLICT"

    # 幂等：重复 assign 同一组同一 ASIN 不报错、不重复
    plan2 = preview_op(client, "asin.assign", {"set_id": set_a["id"], "asins": ["B0AAAA1111"]})
    assert plan2["can_apply"] is True
    commit_op(client, plan2)
    detail = assert_ok(client.get(f"/api/v1/image-sets/{set_a['id']}"))
    assert detail["asins"] == ["B0AAAA1111"]


def test_one_set_many_asins_and_unassign(client, factories) -> None:
    _product, scene = factories.product_scene()
    image_set = make_set(client, scene.id)
    apply_op(client, "asin.assign", {"set_id": image_set["id"], "asins": ["B0AAAA1111", "B0BBBB2222"]})
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert detail["asins"] == ["B0AAAA1111", "B0BBBB2222"]

    apply_op(client, "asin.unassign", {"set_id": image_set["id"], "asins": ["B0AAAA1111"]})
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert detail["asins"] == ["B0BBBB2222"]

    # 只解除使用关系，不影响图片
    assert detail["counts"]["main"] == 0
    trash = assert_ok(client.get("/api/v1/trash", params={"entity_type": "item"}))
    assert trash["total"] == 0


def test_transfer_asin_between_sets_same_scene(client, factories) -> None:
    _product, scene = factories.product_scene()
    source = make_set(client, scene.id, "源组")
    target = make_set(client, scene.id, "目标组")
    asset = factories.asset("图.png")
    attach(client, source["id"], asset.id, "main")
    attach(client, target["id"], asset.id, "main")
    apply_op(client, "asin.assign", {"set_id": source["id"], "asins": ["B0AAAA1111", "B0BBBB2222"]})

    plan = preview_op(
        client,
        "asin.transfer",
        {"source_set_id": source["id"], "target_set_id": target["id"], "asins": ["B0AAAA1111"]},
    )
    assert plan["can_apply"] is True
    result = commit_op(client, plan)
    assert result["result"]["asins"] == ["B0AAAA1111"]

    source_detail = assert_ok(client.get(f"/api/v1/image-sets/{source['id']}"))
    target_detail = assert_ok(client.get(f"/api/v1/image-sets/{target['id']}"))
    assert source_detail["asins"] == ["B0BBBB2222"]
    assert target_detail["asins"] == ["B0AAAA1111"]
    # 两个 revision 都递增
    assert source_detail["revision"] > source["revision"]
    assert target_detail["revision"] > target["revision"]
    # 原图仍是同一份
    assert source_detail["normal_items"][0]["asset_id"] == target_detail["normal_items"][0]["asset_id"]


def test_transfer_across_scene_rejected(client, factories) -> None:
    _product, scene = factories.product_scene()
    import uuid

    from backend.app.db.models import Product, Scene
    from backend.app.db.session import utcnow
    from backend.app.domain.common import normalize_key

    with factories.database.session() as session:
        product = session.query(Product).first()
        other_scene = Scene(
            id=str(uuid.uuid4()),
            sku_id=product.id,
            name="书架场景",
            name_key=normalize_key("书架场景"),
            note="",
            sort_order=1,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        session.add(other_scene)
        session.flush()
        other_scene_id = other_scene.id
    source = make_set(client, scene.id)
    target = make_set(client, other_scene_id)
    apply_op(client, "asin.assign", {"set_id": source["id"], "asins": ["B0AAAA1111"]})
    plan = preview_op(
        client,
        "asin.transfer",
        {"source_set_id": source["id"], "target_set_id": target["id"], "asins": ["B0AAAA1111"]},
    )
    assert plan["can_apply"] is False
    codes = {item["code"] for item in plan["conflicts"]}
    assert "TRANSFER_SCENE_MISMATCH" in codes


def test_filters_endpoint_returns_independent_options(client, factories) -> None:
    product, scene = factories.product_scene()
    image_set = make_set(client, scene.id)
    apply_op(client, "asin.assign", {"set_id": image_set["id"], "asins": ["B0AAAA1111"]})
    data = assert_ok(client.get("/api/v1/filters"))
    categories = [item["name"] for item in data["categories"]]
    assert "测试品类" in categories
    assert any(item["id"] == scene.id for item in data["scenes"])
    assert any(item["asin"] == "B0AAAA1111" for item in data["asins"])
    assert data["unassigned_set_count"] == 0

    # 选中 SKU 时不强制联动其他筛选，仍可单独取 ASIN 候选
    scoped = assert_ok(client.get("/api/v1/filters", params={"sku_id": product.id}))
    assert scoped["sku_id"] == product.id
    assert scoped["asins"]


def test_invalid_asin_format_rejected(client, factories) -> None:
    _product, scene = factories.product_scene()
    image_set = make_set(client, scene.id)
    response = client.post(
        "/api/v1/operations/preview",
        json={"operation": "asin.assign", "payload": {"set_id": image_set["id"], "asins": ["bad"]}},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_ASIN"

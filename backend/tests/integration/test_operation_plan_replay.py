"""任务 1 第 6 点：同一计划的提交重放与并发抢占。"""

from __future__ import annotations

from backend.tests.conftest import assert_ok


def preview_op(client, operation: str, payload: dict) -> dict:
    response = client.post("/api/v1/operations/preview", json={"operation": operation, "payload": payload})
    body = response.json()
    assert response.status_code < 300, body
    return body["data"]


def commit_raw(client, plan_id: str) -> tuple[int, dict]:
    response = client.post(f"/api/v1/operations/{plan_id}/commit", json={"confirm": True})
    return response.status_code, response.json()


def test_repeated_commit_replays_without_duplicate_writes(client, factories) -> None:
    """响应丢失后前端按原 plan_id 再提交：只应用一次，返回同样的结果。"""
    _product, scene = factories.product_scene(sku="000491", name="重放产品")
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id}))
    asset = factories.asset("重放图.png")

    plan = preview_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "extra"}]},
    )
    first_status, first_body = commit_raw(client, plan["plan_id"])
    assert first_status < 300, first_body
    first = first_body["data"]
    assert first["status"] == "applied"
    assert first.get("replayed") is False
    created_once = len(first["result"]["created"])

    second_status, second_body = commit_raw(client, plan["plan_id"])
    assert second_status < 300, second_body
    second = second_body["data"]
    assert second["status"] == "applied"
    assert second.get("replayed") is True
    assert second["result"]["created"] == first["result"]["created"]
    assert len(second["result"]["created"]) == created_once

    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert detail["counts"]["extra"] == 1, "重复提交不得重复写入图片"


def test_expired_plan_rejected_and_input_kept(client, factories, session_factory=None) -> None:
    """过期计划必须拒绝，且不执行业务写入。"""
    _product, scene = factories.product_scene(sku="000492", name="过期产品")
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id}))
    asset = factories.asset("过期图.png")
    plan = preview_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "extra"}]},
    )

    # 直接把计划过期时间改到过去
    from backend.app.db.models import OperationPlan
    from backend.app.db.session import Database

    database = Database(client.app.state.settings.db_path)
    with database.session() as session:
        row = session.get(OperationPlan, plan["plan_id"])
        row.expires_at = "2000-01-01T00:00:00Z"
        session.commit()

    status, body = commit_raw(client, plan["plan_id"])
    assert status == 409, body
    assert body["error"]["code"] == "PLAN_EXPIRED"

    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert detail["counts"]["extra"] == 0, "过期计划不得写入图片"

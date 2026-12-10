"""A07/T12：引用保护、软删快照、回收站恢复原位置与顺序冲突处理。"""

from __future__ import annotations

from backend.tests.conftest import assert_ok


def preview_op(client, operation: str, payload: dict) -> dict:
    return assert_ok(
        client.post("/api/v1/operations/preview", json={"operation": operation, "payload": payload})
    )


def apply_op(client, operation: str, payload: dict) -> dict:
    plan = preview_op(client, operation, payload)
    assert plan["can_apply"] is True, plan
    return assert_ok(client.post(f"/api/v1/operations/{plan['plan_id']}/commit", json={"confirm": True}))


def setup_set(client, factories):
    _product, scene = factories.product_scene()
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id}))
    return image_set


def test_item_remove_and_restore_position(client, factories) -> None:
    image_set = setup_set(client, factories)
    asset1 = factories.asset("图1.png")
    asset2 = factories.asset("图2.png")
    apply_op(client, "asset_set.attach", {"set_id": image_set["id"], "assets": [{"asset_id": asset1.id, "type": "main"}]})
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    first_item = detail["normal_items"][0]["id"]
    apply_op(client, "asset_set.remove_items", {"set_id": image_set["id"], "item_ids": [first_item]})

    # 删除后先追加另一张图，再恢复：原 sort_order 被占用 → 追加到末尾并提示
    apply_op(client, "asset_set.attach", {"set_id": image_set["id"], "assets": [{"asset_id": asset2.id, "type": "main"}]})
    trash = assert_ok(client.get("/api/v1/trash", params={"entity_type": "item"}))
    entry = trash["items"][0]
    assert entry["snapshot"]["context"]["sku_code"] == "SKU001"
    restored = apply_op(client, "trash.restore", {"trash_entry_ids": [entry["id"]]})
    assert restored["result"]["restored"][0]["entity_type"] == "item"
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    asset_ids = [item["asset_id"] for item in detail["normal_items"]]
    assert asset_ids == [asset2.id, asset1.id]
    assert [item["sort_order"] for item in detail["normal_items"]] == [0, 1]
    # 回收站记录已关闭
    trash = assert_ok(client.get("/api/v1/trash", params={"entity_type": "item"}))
    assert trash["total"] == 0

    # 重复恢复被拒绝
    again = preview_op(client, "trash.restore", {"trash_entry_ids": [entry["id"]]})
    assert again["can_apply"] is False
    assert any(item["code"] == "ALREADY_RESTORED" for item in again["conflicts"])


def test_ap_module_remove_and_restore_order(client, factories) -> None:
    image_set = setup_set(client, factories)
    asset = factories.asset("A+图.png")
    module = apply_op(client, "ap_module.create", {"set_id": image_set["id"], "title": "模块"})
    module_id = module["result"]["module_id"]
    apply_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "ap", "module_id": module_id, "device": "pc"}]},
    )
    apply_op(client, "ap_module.remove", {"set_id": image_set["id"], "module_id": module_id})
    trash = assert_ok(client.get("/api/v1/trash", params={"entity_type": "ap_module"}))
    module_entry = trash["items"][0]
    item_entries = assert_ok(client.get("/api/v1/trash", params={"entity_type": "item"}))["items"]
    assert len(item_entries) == 1

    # 只恢复 item 而模块仍被移除 → 拒绝（原位置不可用）
    plan = preview_op(client, "trash.restore", {"trash_entry_ids": [item_entries[0]["id"]]})
    assert plan["can_apply"] is False
    assert any(item["code"] == "RESTORE_ASSET_MISSING" or item["code"] == "RESTORE_MODULE_MISSING"
               for item in plan["conflicts"])

    restored = apply_op(
        client, "trash.restore", {"trash_entry_ids": [item_entries[0]["id"], module_entry["id"]]}
    )
    types = [item["entity_type"] for item in restored["result"]["restored"]]
    assert types.index("ap_module") < types.index("item")
    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    assert len(detail["ap_modules"]) == 1
    assert detail["ap_modules"][0]["pc"]["asset_id"] == asset.id


def test_asset_delete_protection_and_restore(client, factories) -> None:
    image_set = setup_set(client, factories)
    asset = factories.asset("被引用.png")
    apply_op(client, "asset_set.attach", {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "main"}]})
    blocked = client.post(f"/api/v1/assets/{asset.id}/trash")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] in {"ASSET_IN_USE", "TARGET_TRASHED"}

    detail = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))
    item_id = detail["normal_items"][0]["id"]
    apply_op(client, "asset_set.remove_items", {"set_id": image_set["id"], "item_ids": [item_id]})
    assert_ok(client.post(f"/api/v1/assets/{asset.id}/trash"))
    trashed = assert_ok(client.get(f"/api/v1/assets/{asset.id}"))
    assert trashed["status"] == "trash"
    # 回收站资产不能加入素材组
    plan = preview_op(
        client,
        "asset_set.attach",
        {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "main"}]},
    )
    assert plan["can_apply"] is False
    # 恢复资产并重新加入组
    assert_ok(client.post(f"/api/v1/assets/{asset.id}/restore"))
    restored = assert_ok(client.get(f"/api/v1/assets/{asset.id}"))
    assert restored["status"] == "library"
    apply_op(client, "asset_set.attach", {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "main"}]})


def test_bulk_purge_deletes_files_and_skips_library_assets(client, factories, settings) -> None:
    first = factories.asset_with_file("回收站一.png", color=(90, 110, 120))
    second = factories.asset_with_file("回收站二.png", color=(120, 110, 90))
    active = factories.asset_with_file("素材库保留.png", color=(100, 95, 110))
    paths = {asset.id: settings.root / asset.storage_key for asset in (first, second, active)}
    active_bytes = paths[active.id].read_bytes()
    for asset in (first, second):
        assert_ok(client.post(f"/api/v1/assets/{asset.id}/trash"))

    result = assert_ok(client.post("/api/v1/assets/purge", json={"asset_ids": [first.id, active.id, second.id]}))
    assert {item["asset_id"] for item in result["deleted"]} == {first.id, second.id}
    assert [(item["asset_id"], item["code"]) for item in result["skipped"]] == [(active.id, "NOT_IN_TRASH")]
    # 用户确认口径：永久删除连原图一起删（不在别处复用时）
    assert result["files_kept"] is False
    assert not paths[first.id].exists()
    assert not paths[second.id].exists()
    assert paths[active.id].read_bytes() == active_bytes
    assert client.get(f"/api/v1/assets/{first.id}").status_code == 404
    assert client.get(f"/api/v1/assets/{second.id}").status_code == 404
    assert client.get(f"/api/v1/assets/{active.id}").status_code == 200

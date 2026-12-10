"""A03/T03/T25/T26：粘贴、前导零、错误/冲突/更新、稳定 ID、撤销前置条件。"""

from __future__ import annotations

from backend.tests.conftest import assert_ok


def _preview_rows(client, rows, *, mode="insert_only", has_header=None):
    response = client.post(
        "/api/v1/product-imports/preview-rows",
        json={"rows": rows, "mode": mode, "source_kind": "clipboard", "has_header": has_header},
    )
    body = response.json()
    assert response.status_code < 300, body
    return body["data"]


def _rows_by_sku(batch):
    return {row["sku_code"]: row for row in batch["rows"]}


def test_product_delete_preserves_import_history_and_rejects_stale_update(client, factories) -> None:
    product, _scene = factories.product_scene(sku="000579", name="待删除产品")
    updated = _preview_rows(client, [["测试品类", "更新后的名称", product.sku_code]], mode="upsert", has_header=False)
    assert_ok(client.post(f"/api/v1/product-imports/{updated['id']}/commit", json={"mode": "upsert", "confirm": True}))
    pending = _preview_rows(client, [["测试品类", "待提交名称", product.sku_code]], mode="upsert", has_header=False)
    plan = assert_ok(client.post("/api/v1/operations/preview", json={
        "operation": "product.delete", "payload": {"sku_id": product.id},
    }))
    assert plan["can_apply"]
    committed = assert_ok(client.post(f"/api/v1/operations/{plan['plan_id']}/commit", json={"confirm": True}))
    assert committed["result"]["deleted_scenes"] == 1
    assert client.get(f"/api/v1/products/{product.id}").status_code == 404
    stale = client.post(f"/api/v1/product-imports/{pending['id']}/commit", json={"mode": "upsert", "confirm": True})
    assert stale.json()["error"]["code"] == "IMPORT_STALE"
    assert assert_ok(client.get(f"/api/v1/product-imports/{updated['id']}"))["status"] == "committed"


def test_product_delete_rechecks_material_groups_at_commit(client, factories) -> None:
    product, scene = factories.product_scene()
    payload = {"operation": "product.delete", "payload": {"sku_id": product.id}}
    plan = assert_ok(client.post("/api/v1/operations/preview", json=payload))
    assert plan["can_apply"]
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id}))
    blocked = client.post(f"/api/v1/operations/{plan['plan_id']}/commit", json={"confirm": True})
    assert blocked.json()["error"]["code"] == "PRODUCT_HAS_IMAGE_SETS"
    assert not assert_ok(client.post("/api/v1/operations/preview", json=payload))["can_apply"]
    assert client.get(f"/api/v1/products/{product.id}").status_code == 200
    assert client.get(f"/api/v1/image-sets/{image_set['id']}").status_code == 200


def test_paste_with_header_and_leading_zero(client) -> None:
    rows = [
        ["品类", "产品", "SKU"],
        ["厨房用品", "不锈钢锅", "001234"],
        ["厨房用品", "硅胶铲", "001235"],
    ]
    batch = _preview_rows(client, rows, has_header=True)
    assert batch["counts"]["insert"] == 2
    skus = {row["sku_code"] for row in batch["rows"]}
    assert skus == {"001234", "001235"}
    commit = client.post(
        f"/api/v1/product-imports/{batch['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    ).json()
    assert commit["data"]["created"] == 2
    products = client.get("/api/v1/products", params={"q": "001234"}).json()["data"]["items"]
    assert products and products[0]["sku_code"] == "001234"
    assert products[0]["product_name"] == "不锈钢锅"


def test_paste_without_header_uses_first_column_triplet(client) -> None:
    rows = [["户外用品", "折叠椅", "900001"], ["户外用品", "折叠桌", "900002"]]
    batch = _preview_rows(client, rows, has_header=False)
    assert batch["counts"]["insert"] == 2
    assert batch["mapping"]["has_header"] is False


def test_error_rows_and_partial_commit(client) -> None:
    rows = [
        ["品类A", "正常产品", "A100"],
        ["品类A", "", "A101"],
        ["", "缺品类", "A102"],
    ]
    batch = _preview_rows(client, rows)
    actions = [row["action"] for row in batch["rows"]]
    assert actions.count("error") == 2
    assert batch["counts"]["error"] == 2

    blocked = client.post(
        f"/api/v1/product-imports/{batch['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "IMPORT_HAS_ERRORS"

    partial = client.post(
        f"/api/v1/product-imports/{batch['id']}/commit",
        json={"mode": "insert_only", "confirm": True, "allow_valid_only": True},
    ).json()
    assert partial["data"]["created"] == 1
    report = client.get(f"/api/v1/product-imports/{batch['id']}/errors.csv")
    assert report.status_code == 200
    assert "A101" in report.text
    assert "EMPTY_PRODUCT_NAME" in report.text


def test_duplicate_sku_conflict_within_batch(client) -> None:
    rows = [
        ["品类B", "产品一", "B100"],
        ["品类B", "产品二", "B100"],
    ]
    batch = _preview_rows(client, rows)
    assert batch["counts"]["conflict"] == 1
    blocked = client.post(
        f"/api/v1/product-imports/{batch['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    )
    assert blocked.status_code == 409


def test_insert_only_skips_existing_and_upsert_updates_keeping_id(client) -> None:
    seed = _preview_rows(client, [["品类C", "初始名称", "C100"]])
    client.post(
        f"/api/v1/product-imports/{seed['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    )
    product = client.get("/api/v1/products", params={"q": "C100"}).json()["data"]["items"][0]

    # insert_only 下不同内容 → skip，不覆盖
    batch_skip = _preview_rows(client, [["品类C", "新名称", "C100"]])
    row = _rows_by_sku(batch_skip)["C100"]
    assert row["action"] == "skip", row
    client.post(
        f"/api/v1/product-imports/{batch_skip['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    )
    unchanged = client.get("/api/v1/products", params={"q": "C100"}).json()["data"]["items"][0]
    assert unchanged["product_name"] == "初始名称"
    assert unchanged["id"] == product["id"]

    # upsert 更新名称，保持 ID，revision 递增
    batch_upsert = _preview_rows(client, [["品类D", "更新名称", "C100"]], mode="upsert")
    row = _rows_by_sku(batch_upsert)["C100"]
    assert row["action"] == "update"
    assert row["before"]["product_name"] == "初始名称"
    assert row["after"]["product_name"] == "更新名称"
    commit = client.post(
        f"/api/v1/product-imports/{batch_upsert['id']}/commit",
        json={"mode": "upsert", "confirm": True},
    ).json()
    assert commit["data"]["updated"] == 1
    updated = client.get("/api/v1/products", params={"q": "C100"}).json()["data"]["items"][0]
    assert updated["id"] == product["id"]
    assert updated["product_name"] == "更新名称"
    assert updated["category_name"] == "品类D"
    assert updated["revision"] == product["revision"] + 1


def test_blank_values_do_not_overwrite(client) -> None:
    seed = _preview_rows(client, [{"category": "品类E", "product_name": "有规格产品", "sku_code": "E100", "spec": "长1米"}])
    client.post(
        f"/api/v1/product-imports/{seed['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    )
    preview = _preview_rows(
        client,
        [{"category": "品类E", "product_name": "有规格产品", "sku_code": "E100", "spec": ""}],
        mode="upsert",
    )
    assert preview["counts"]["unchanged"] == 1


def test_target_sku_id_locks_stable_id_and_rejects_sku_mismatch(client) -> None:
    seed = _preview_rows(client, [["品类F", "目标产品", "F100"], ["品类F", "另一个", "F101"]])
    client.post(
        f"/api/v1/product-imports/{seed['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    )
    target = client.get("/api/v1/products", params={"q": "F100"}).json()["data"]["items"][0]
    another = client.get("/api/v1/products", params={"q": "F101"}).json()["data"]["items"][0]

    ok = _preview_rows(
        client,
        [{"target_sku_id": target["id"], "product_name": "目标产品改名", "sku_code": "F100"}],
        mode="upsert",
    )
    row = ok["rows"][0]
    assert row["action"] == "update"
    assert row["matched_sku_id"] == target["id"]
    commit = client.post(
        f"/api/v1/product-imports/{ok['id']}/commit",
        json={"mode": "upsert", "confirm": True},
    ).json()
    assert commit["data"]["updated"] == 1
    assert client.get("/api/v1/products", params={"q": "F100"}).json()["data"]["items"][0]["id"] == target["id"]

    mismatch = _preview_rows(
        client,
        [{"target_sku_id": another["id"], "product_name": "错位粘贴", "sku_code": "F100"}],
        mode="upsert",
    )
    assert mismatch["rows"][0]["action"] in {"error", "conflict"}
    codes = {issue["code"] for issue in mismatch["rows"][0]["issues"]}
    assert "SKU_MISMATCH" in codes


def test_commit_requires_confirm_and_matching_mode(client) -> None:
    batch = _preview_rows(client, [["品类G", "产品", "G100"]])
    missing_confirm = client.post(
        f"/api/v1/product-imports/{batch['id']}/commit", json={"mode": "insert_only"}
    )
    assert missing_confirm.status_code == 409
    wrong_mode = client.post(
        f"/api/v1/product-imports/{batch['id']}/commit",
        json={"mode": "upsert", "confirm": True},
    )
    assert wrong_mode.status_code == 409
    assert wrong_mode.json()["error"]["code"] == "MODE_MISMATCH"


def test_expired_batch_rejected(client, database) -> None:
    batch = _preview_rows(client, [["品类H", "产品", "H100"]])
    from backend.app.db.models import ImportBatch

    with database.session() as session:
        row = session.get(ImportBatch, batch["id"])
        row.expires_at = "2020-01-01T00:00:00.000000Z"
        session.flush()
    response = client.post(
        f"/api/v1/product-imports/{batch['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "BATCH_EXPIRED"


def test_tsv_and_csv_file_preview(client, tmp_path) -> None:
    tsv = "\u54c1\u7c7b\t\u4ea7\u54c1\tSKU\n\u65b0\u54c1\u7c7b\t\u65b0\u4ea7\u54c1\tT100\n"
    response = client.post(
        "/api/v1/product-imports/preview-file",
        files={"file": ("paste.tsv", tsv.encode("utf-8"), "text/tab-separated-values")},
        data={"mode": "insert_only"},
    )
    data = response.json()["data"]
    assert data["counts"]["insert"] == 1

    csv_text = "\u54c1\u7c7b,\u4ea7\u54c1,SKU\n\u65b0\u54c1\u7c7b,\u53e6\u4e00\u4ea7\u54c1,\"T101\"\n"
    response = client.post(
        "/api/v1/product-imports/preview-file",
        files={"file": ("paste.csv", csv_text.encode("utf-8-sig"), "text/csv")},
        data={"mode": "insert_only"},
    )
    data = response.json()["data"]
    assert data["counts"]["insert"] == 1


def test_numeric_sku_reported_for_review(client) -> None:
    batch = _preview_rows(client, [["数字品类", "数字产品", 1234567890]], has_header=False)
    assert batch["rows"][0]["sku_code"] == "1234567890"
    warnings = {issue["code"] for issue in batch["rows"][0]["warnings"]}
    assert "NUMERIC_SKU" in warnings


def test_scene_create_is_unique_per_sku(client) -> None:
    batch = _preview_rows(client, [["品类I", "场景产品", "I100"]])
    client.post(
        f"/api/v1/product-imports/{batch['id']}/commit",
        json={"mode": "insert_only", "confirm": True},
    )
    product = client.get("/api/v1/products", params={"q": "I100"}).json()["data"]["items"][0]
    first = client.post("/api/v1/scenes", json={"sku_id": product["id"], "name": "车库架"}).json()["data"]
    assert first["reused"] is False
    second = client.post("/api/v1/scenes", json={"sku_id": product["id"], "name": "车库架"}).json()["data"]
    assert second["reused"] is True
    assert second["id"] == first["id"]
    scenes = client.get("/api/v1/scenes", params={"sku_id": product["id"]}).json()["data"]["items"]
    assert len(scenes) == 1
    assert scenes[0]["name"] == "车库架"

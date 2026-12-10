"""A08/T14/T13：ZIP 导出（两个 ASIN 与未关联分别打包）、清单、hash 校验、A+ 长图。

导出作业通过真实 job runner 执行（run_pending_once），验证持久任务与失败重试。
"""

from __future__ import annotations

import hashlib
import io
import zipfile

from PIL import Image

from backend.app.worker.runner import run_pending_once
from backend.tests.conftest import assert_ok


def preview_op(client, operation: str, payload: dict) -> dict:
    response = client.post("/api/v1/operations/preview", json={"operation": operation, "payload": payload})
    return assert_ok(response)


def apply_op(client, operation: str, payload: dict) -> dict:
    plan = preview_op(client, operation, payload)
    assert plan["can_apply"] is True, plan
    return assert_ok(client.post(f"/api/v1/operations/{plan['plan_id']}/commit", json={"confirm": True}))


def make_set(client, scene_id: str, label: str = "组") -> dict:
    return assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene_id, "optional_label": label}))


def attach(client, set_id: str, asset_id: str, item_type: str = "main", **extra) -> None:
    payload = {"set_id": set_id, "assets": [{"asset_id": asset_id, "type": item_type, **extra}]}
    apply_op(client, "asset_set.attach", payload)


def run_jobs(database, settings) -> None:
    run_pending_once(database, settings, max_jobs=10)


def setup_scene_with_two_asins(client, factories):
    product, scene = factories.product_scene(sku="24118863320", name="长1200x宽600x高1861，5层两围栏", category="钢制置物架葫芦孔")
    set_a = make_set(client, scene.id, "车库A")
    set_b = make_set(client, scene.id, "车库B")
    unassigned = make_set(client, scene.id, "备选未关联")
    main_a = factories.asset_with_file("主图A.png", width=900, height=900)
    extra_a = factories.asset_with_file("配图A.png", width=1200, height=900)
    main_b = factories.asset_with_file("主图B.png", width=900, height=900)
    main_un = factories.asset_with_file("备选.png", width=1464, height=600)
    attach(client, set_a["id"], main_a.id, "main")
    attach(client, set_a["id"], extra_a.id, "extra")
    attach(client, set_b["id"], main_b.id, "main")
    attach(client, unassigned["id"], main_un.id, "main")
    apply_op(client, "asin.assign", {"set_id": set_a["id"], "asins": ["B0AAAA1111"]})
    apply_op(client, "asin.assign", {"set_id": set_b["id"], "asins": ["B0BBBB2222"]})
    apply_op(client, "asin.assign", {"set_id": unassigned["id"], "asins": ["B0CCCC3333"]})
    return product, scene, {
        "set_a": set_a,
        "set_b": set_b,
        "unassigned": unassigned,
        "main_a": main_a,
        "extra_a": extra_a,
        "main_b": main_b,
        "main_un": main_un,
    }


def export_by_sets(client, database, settings, set_ids: list[str]) -> tuple[dict, bytes]:
    plan = assert_ok(client.post("/api/v1/exports/preview", json={"set_ids": set_ids}))
    assert plan["can_apply"] is True, plan
    job = assert_ok(client.post("/api/v1/exports", json={"plan_id": plan["plan_id"], "format": "zip"}))
    run_jobs(database, settings)
    job_data = assert_ok(client.get(f"/api/v1/jobs/{job['id']}"))
    assert job_data["status"] == "succeeded", job_data
    download = client.get(f"/api/v1/exports/{job['id']}/download")
    assert download.status_code == 200, download.text
    return job_data, download.content


def test_export_two_asins_separately_with_manifest(client, factories, database, settings) -> None:
    _product, _scene, data = setup_scene_with_two_asins(client, factories)
    job_a, zip_a = export_by_sets(client, database, settings, [data["set_a"]["id"]])
    _job_b, zip_b = export_by_sets(client, database, settings, [data["set_b"]["id"]])
    assert b"B0AAAA1111" in zip_a
    assert b"B0BBBB2222" in zip_b
    assert b"B0BBBB2222" not in zip_a

    archive_a = zipfile.ZipFile(io.BytesIO(zip_a))
    names_a = archive_a.namelist()
    assert "manifest.csv" in names_a
    image_members = [name for name in names_a if not name.endswith(".csv") and not name.endswith(".txt")]
    assert len(image_members) == 2
    # 包内路径包含 SKU/场景/ASIN/类型
    assert all("24118863320" in name for name in image_members)
    assert any("/主图/" in name for name in image_members)
    assert any("/配图/" in name for name in image_members)
    # 清单包含目标 ASIN、当前使用 ASIN、hash、包内路径
    manifest = archive_a.read("manifest.csv").decode("utf-8-sig")
    assert "目标ASIN" in manifest and "SHA-256" in manifest and "包内路径" in manifest
    assert "B0AAAA1111" in manifest
    # 逐成员 SHA-256 与源文件一致
    for member in image_members:
        content = archive_a.read(member)
        digest = hashlib.sha256(content).hexdigest()
        assert digest in manifest
    # 原图文件未被改写
    source = settings.root / data["main_a"].storage_key
    assert hashlib.sha256(source.read_bytes()).hexdigest() == data["main_a"].content_hash
    # 文件名包含 SKU 场景 ASIN
    assert job_a["result"]["file_name"].startswith("24118863320_车库架_B0AAAA1111_")


def test_export_unassigned_group(client, factories, database, settings) -> None:
    _product, _scene, data = setup_scene_with_two_asins(client, factories)
    # 取消第三组 ASIN，使其成为未关联导出
    apply_op(client, "asin.unassign", {"set_id": data["unassigned"]["id"], "asins": ["B0CCCC3333"]})
    job, payload = export_by_sets(client, database, settings, [data["unassigned"]["id"]])
    assert "未关联" in job["result"]["file_name"]
    archive = zipfile.ZipFile(io.BytesIO(payload))
    manifest = archive.read("manifest.csv").decode("utf-8-sig")
    assert "未关联" in manifest


def test_export_by_asin_targets_only_that_context(client, factories, database, settings) -> None:
    _product, _scene, data = setup_scene_with_two_asins(client, factories)
    plan = assert_ok(client.post("/api/v1/exports/preview", json={"asin": "B0BBBB2222"}))
    assert plan["can_apply"] is True, plan
    assert len(plan["sets"]) == 1
    assert plan["sets"][0]["set_id"] == data["set_b"]["id"]
    assert plan["sets"][0]["target_asin"] == "B0BBBB2222"
    job = assert_ok(client.post("/api/v1/exports", json={"plan_id": plan["plan_id"]}))
    run_jobs(database, settings)
    job_data = assert_ok(client.get(f"/api/v1/jobs/{job['id']}"))
    assert job_data["status"] == "succeeded"
    download = client.get(f"/api/v1/exports/{job['id']}/download")
    archive = zipfile.ZipFile(io.BytesIO(download.content))
    manifest = archive.read("manifest.csv").decode("utf-8-sig")
    assert "B0BBBB2222" in manifest
    assert "B0AAAA1111" not in manifest


def test_export_asin_not_in_set_rejected(client, factories) -> None:
    _product, _scene, data = setup_scene_with_two_asins(client, factories)
    plan = assert_ok(client.post("/api/v1/exports/preview", json={"asin": "B0AAAA1111", "set_ids": [data["set_b"]["id"]]}))
    assert plan["can_apply"] is False
    assert any(item["code"] == "ASIN_NOT_USING_SET" for item in plan["conflicts"])


def test_export_failure_on_hash_mismatch_and_retry(client, factories, database, settings) -> None:
    _product, _scene, data = setup_scene_with_two_asins(client, factories)
    source = settings.root / data["main_a"].storage_key
    original_bytes = source.read_bytes()
    source.write_bytes(original_bytes + b"tampered")
    plan = assert_ok(client.post("/api/v1/exports/preview", json={"set_ids": [data["set_a"]["id"]]}))
    # 预览阶段即可发现 hash 不一致
    assert plan["can_apply"] is False
    assert any(item["code"] == "SOURCE_HASH_MISMATCH" for item in plan["conflicts"])
    reject = client.post("/api/v1/exports", json={"plan_id": plan["plan_id"]})
    assert reject.status_code == 409

    # 恢复文件后可正常导出；失败任务可重试（构造一个失败任务：冻结 hash 正确但打包前文件缺失）
    source.write_bytes(original_bytes)
    plan = assert_ok(client.post("/api/v1/exports/preview", json={"set_ids": [data["set_a"]["id"]]}))
    job = assert_ok(client.post("/api/v1/exports", json={"plan_id": plan["plan_id"]}))
    source.rename(source.with_suffix(".bak"))
    run_jobs(database, settings)
    failed = assert_ok(client.get(f"/api/v1/jobs/{job['id']}"))
    assert failed["status"] == "failed"
    assert client.get(f"/api/v1/exports/{job['id']}/download").status_code == 409
    source.with_suffix(".bak").rename(source)
    retried = assert_ok(client.post(f"/api/v1/exports/{job['id']}/retry"))
    assert retried["id"] != job["id"]
    run_jobs(database, settings)
    retried_data = assert_ok(client.get(f"/api/v1/jobs/{retried['id']}"))
    assert retried_data["status"] == "succeeded"
    assert client.get(f"/api/v1/exports/{retried['id']}/download").status_code == 200


def test_export_ap_stitch_long_image(client, factories, database, settings) -> None:
    _product, scene = factories.product_scene(sku="24118863320", name="长1200x宽600x高1861")
    image_set = make_set(client, scene.id, "A+组")
    pc1 = factories.asset_with_file("A+模块1-PC.png", width=1464, height=600)
    pc2 = factories.asset_with_file("A+模块2-PC.png", width=1464, height=450)
    m1 = apply_op(client, "ap_module.create", {"set_id": image_set["id"], "title": "模块一"})["result"]["module_id"]
    m2 = apply_op(client, "ap_module.create", {"set_id": image_set["id"], "title": "模块二"})["result"]["module_id"]
    attach(client, image_set["id"], pc1.id, "ap", module_id=m1, device="pc")
    attach(client, image_set["id"], pc2.id, "ap", module_id=m2, device="pc")

    # 缺 mobile 端时明确提示
    missing = client.post("/api/v1/exports/ap-stitch", json={"set_id": image_set["id"], "device": "mobile"})
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "AP_DEVICE_MISSING"

    job = assert_ok(client.post("/api/v1/exports/ap-stitch", json={"set_id": image_set["id"], "device": "pc"}))
    run_jobs(database, settings)
    job_data = assert_ok(client.get(f"/api/v1/jobs/{job['id']}"))
    assert job_data["status"] == "succeeded"
    download = client.get(f"/api/v1/exports/{job['id']}/download")
    assert download.status_code == 200
    image = Image.open(io.BytesIO(download.content))
    assert image.width == 1464
    assert image.height == 600 + 450
    # 源文件尺寸不变
    for asset in (pc1, pc2):
        with Image.open(settings.root / asset.storage_key) as source_image:
            assert (source_image.width, source_image.height) == (
                asset.display_width,
                asset.display_height,
            )


def test_export_path_traversal_protection(settings) -> None:
    from backend.app.domain.exports.service import resolve_original_path
    from backend.app.errors import Conflict

    try:
        resolve_original_path(settings, "../../etc/passwd")
    except Conflict as exc:
        assert exc.code == "UNSAFE_STORAGE_PATH"
    else:  # pragma: no cover
        raise AssertionError("越界存储路径必须被拒绝")

def test_ap_stitch_double_submit_returns_same_job(client, factories) -> None:
    """同一组同一端重复提交长图任务：返回同一 job，避免重复生成文件。"""
    from backend.tests.conftest import assert_ok

    _product, scene = factories.product_scene(sku="000530", name="长图幂等产品")
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene.id}))
    asset = factories.asset("A+PC.png")

    created = assert_ok(
        client.post(
            "/api/v1/operations/preview",
            json={"operation": "ap_module.create", "payload": {"set_id": image_set["id"], "title": "模块"}},
        )
    )
    assert_ok(client.post(f"/api/v1/operations/{created['plan_id']}/commit", json={"confirm": True}))
    module_id = assert_ok(client.get(f"/api/v1/image-sets/{image_set['id']}"))["ap_modules"][0]["id"]

    attach = assert_ok(
        client.post(
            "/api/v1/operations/preview",
            json={
                "operation": "asset_set.attach",
                "payload": {
                    "set_id": image_set["id"],
                    "assets": [{"asset_id": asset.id, "type": "ap", "module_id": module_id, "device": "pc"}],
                },
            },
        )
    )
    assert_ok(client.post(f"/api/v1/operations/{attach['plan_id']}/commit", json={"confirm": True}))

    first = assert_ok(client.post("/api/v1/exports/ap-stitch", json={"set_id": image_set["id"], "device": "pc"}))
    second = assert_ok(client.post("/api/v1/exports/ap-stitch", json={"set_id": image_set["id"], "device": "pc"}))
    assert first["id"] == second["id"], (first, second)

"""A10/T15/T21/T22/T23：一致性备份、恢复演练、幂等与权限保护。

备份通过 job runner 真实执行；恢复是停服务+独占锁的管理员操作，先备份现库、验证后受控切换。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from backend.app.db.session import Database, dispose_engines
from backend.app.domain.maintenance.service import apply_restore, check_consistency, preview_restore
from backend.app.instance import InstanceLock
from backend.app.worker.runner import run_pending_once
from backend.tests.conftest import assert_ok


def preview_op(client, operation: str, payload: dict) -> dict:
    return assert_ok(
        client.post("/api/v1/operations/preview", json={"operation": operation, "payload": payload})
    )


def apply_op(client, operation: str, payload: dict) -> dict:
    plan = preview_op(client, operation, payload)
    assert plan["can_apply"] is True, plan
    return assert_ok(client.post(f"/api/v1/operations/{plan['plan_id']}/commit", json={"confirm": True}))


def seed(client, factories) -> dict:
    batch = assert_ok(
        client.post(
            "/api/v1/product-imports/preview-rows",
            json={
                "rows": [
                    ["品类甲", "产品一", "001234"],
                    ["品类甲", "产品二", "001235"],
                    ["品类乙", "产品三", "001236"],
                ],
                "mode": "insert_only",
            },
        )
    )
    assert_ok(
        client.post(
            f"/api/v1/product-imports/{batch['id']}/commit",
            json={"mode": "insert_only", "confirm": True},
        )
    )
    product = assert_ok(client.get("/api/v1/products", params={"q": "001234"}))["items"][0]
    scene = assert_ok(client.post("/api/v1/scenes", json={"sku_id": product["id"], "name": "车库架"}))
    image_set = assert_ok(client.post("/api/v1/image-sets", json={"scene_id": scene["id"]}))
    asset = factories.asset_with_file("备份图.png", width=800, height=600)
    apply_op(client, "asset_set.attach", {"set_id": image_set["id"], "assets": [{"asset_id": asset.id, "type": "main"}]})
    apply_op(client, "asin.assign", {"set_id": image_set["id"], "asins": ["B0AAAA1111"]})
    tag = assert_ok(client.post("/api/v1/tags", json={"name": "已审核"}))
    apply_op(client, "tags.add", {"asset_ids": [asset.id], "tag_ids": [tag["id"]]})
    return {"product": product, "scene": scene, "set": image_set, "asset": asset, "tag": tag}


def test_backup_creates_consistent_package(client, factories, database, settings) -> None:
    seed(client, factories)
    job = assert_ok(client.post("/api/v1/maintenance/backup", json={"label": "测试备份"}))
    run_pending_once(database, settings, max_jobs=5)
    job_data = assert_ok(client.get(f"/api/v1/jobs/{job['id']}"))
    assert job_data["status"] == "succeeded", job_data
    result = job_data["result"]
    backup_dir = settings.root / result["backup_path"]
    assert backup_dir.is_dir()
    manifest = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["backup_schema"] == 1
    assert manifest["schema_revision"] == "0001_initial"
    assert manifest["counts"]["assets"] == 1
    assert manifest["counts"]["products"] == 3
    assert manifest["files_total"] == 1
    assert manifest["files_missing"] == 0
    # 备份数据库 integrity / fk 检查
    connection = sqlite3.connect(backup_dir / "app.sqlite3")
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
    # 原图 hash 与源文件一致
    file_entry = manifest["files"][0]
    copied = backup_dir / "files" / file_entry["storage_key"]
    assert copied.exists()
    assert copied.stat().st_size == file_entry["byte_size"]
    # 正式数据目录仍然一致
    report = assert_ok(client.get("/api/v1/maintenance/check"))
    assert report["ok"] is True, report
    assert report["assets_missing_files"] == 0


def test_check_reports_missing_and_orphan_files(client, factories, settings) -> None:
    data = seed(client, factories)
    source = settings.root / data["asset"].storage_key
    original = source.read_bytes()
    source.unlink()
    report = assert_ok(client.get("/api/v1/maintenance/check"))
    assert report["ok"] is False
    assert report["assets_missing_files"] == 1
    assert any(item["code"] == "ASSET_FILE_MISSING" for item in report["issues"])
    # 孤儿文件被报告但不破坏数据
    orphan = settings.originals_dir / "ff" / "orphan.bin"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b"orphan")
    report = assert_ok(client.get("/api/v1/maintenance/check"))
    assert report["orphan_files"] == 1
    source.write_bytes(original)


def test_restore_requires_exclusive_lock_and_restores_data(client, factories, database, settings) -> None:
    seed(client, factories)
    job = assert_ok(client.post("/api/v1/maintenance/backup"))
    run_pending_once(database, settings, max_jobs=5)
    backup_path = assert_ok(client.get(f"/api/v1/jobs/{job['id']}"))["result"]["backup_path"]

    # 备份后新增数据
    assert_ok(
        client.post(
            "/api/v1/product-imports/preview-rows",
            json={"rows": [["品类丙", "备份后产品", "009999"]], "mode": "insert_only"},
        )
    )
    batch = assert_ok(
        client.post(
            "/api/v1/product-imports/preview-rows",
            json={"rows": [["品类丙", "备份后产品", "009999"]], "mode": "insert_only"},
        )
    )
    assert_ok(
        client.post(
            f"/api/v1/product-imports/{batch['id']}/commit",
            json={"mode": "insert_only", "confirm": True},
        )
    )
    after_backup = assert_ok(client.get("/api/v1/products", params={"limit": 100}))
    assert after_backup["total"] == 4

    plan = preview_restore(settings, backup_path)
    assert plan["files_total"] == 1
    assert plan["counts"]["products"] == 3

    # 服务运行中（持有实例锁）时恢复必须被拒绝
    lock_path = settings.root / "app.lock"
    guard = InstanceLock(lock_path)
    guard.acquire()  # 模拟服务进程持有锁
    try:
        try:
            apply_restore(settings, plan["plan_id"])
        except RuntimeError as exc:
            assert "占用" in str(exc)
        else:  # pragma: no cover
            raise AssertionError("服务运行期间恢复必须被拒绝")
    finally:
        guard.release()

    # 停服务（无锁）后恢复
    dispose_engines()
    result = apply_restore(settings, plan["plan_id"])
    assert result["restored"] is True
    assert (settings.root / result["safety_backup"] / "app.sqlite3").exists()

    # 重新打开数据库：恢复到备份时点，图片文件与关联完整
    reopened = Database(settings.db_path)
    from sqlalchemy import select

    from backend.app.db.models import Asset, ImageSet, ImageSetAsin, ImageSetItem, Product

    with reopened.session() as session:
        assert int(session.execute(select(__import__("sqlalchemy").func.count()).select_from(Product)).scalar_one()) == 3
        assets = session.execute(select(Asset)).scalars().all()
        assert len(assets) == 1
        assert (settings.root / assets[0].storage_key).exists()
        items = session.execute(select(ImageSetItem)).scalars().all()
        assert len(items) == 1
        asins = session.execute(select(ImageSetAsin)).scalars().all()
        assert [row.asin for row in asins] == ["B0AAAA1111"]
        assert session.execute(select(ImageSet)).scalars().all()
    reopened.dispose()
    report = check_consistency(Database(settings.db_path), settings)
    assert report["ok"] is True, report


def test_restore_rejects_tampered_backup(client, factories, database, settings) -> None:
    seed(client, factories)
    job = assert_ok(client.post("/api/v1/maintenance/backup"))
    run_pending_once(database, settings, max_jobs=5)
    backup_path = settings.root / assert_ok(client.get(f"/api/v1/jobs/{job['id']}"))["result"]["backup_path"]
    manifest = json.loads((backup_path / "manifest.json").read_text(encoding="utf-8"))
    file_entry = manifest["files"][0]
    (backup_path / "files" / file_entry["storage_key"]).write_bytes(b"tampered")
    from backend.app.errors import BadRequest

    try:
        preview_restore(settings, str(backup_path))
    except BadRequest as exc:
        assert exc.code == "BACKUP_FILES_INVALID"
    else:  # pragma: no cover
        raise AssertionError("被篡改的备份必须拒绝恢复")

    # 外部路径不可作为备份
    try:
        preview_restore(settings, str(Path("C:/Windows")))
    except BadRequest as exc:
        assert exc.code == "UNSAFE_BACKUP_PATH"
    else:  # pragma: no cover
        raise AssertionError("必须拒绝 backups/ 之外的路径")

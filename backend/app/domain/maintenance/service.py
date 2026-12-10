"""一致性备份、恢复与只读检查。

备份：SQLite backup API 获取一致性快照 + 按快照 storage_key 收集原图 + manifest（含 schema 版本、
记录数、DB/文件 hash、一般配置）。缩略图是可重生成缓存，不进备份包。
恢复：停服务 + 独占锁下的管理员操作；先备份现库，解压到临时目录验证后受控切换，失败回退。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from backend.app.config import Settings
from backend.app.db.migrate import current_revision
from backend.app.db.models import Asset, Category, ImageSet, Product, Scene, Tag
from backend.app.db.session import Database, utcnow
from backend.app.errors import BadRequest, Conflict, NotFound

BACKUP_SCHEMA = 1


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _counts(database: Database) -> dict[str, int]:
    with database.read_session() as session:
        return {
            "categories": int(session.execute(select(func.count()).select_from(Category)).scalar_one()),
            "products": int(session.execute(select(func.count()).select_from(Product)).scalar_one()),
            "scenes": int(session.execute(select(func.count()).select_from(Scene)).scalar_one()),
            "image_sets": int(session.execute(select(func.count()).select_from(ImageSet)).scalar_one()),
            "assets": int(session.execute(select(func.count()).select_from(Asset)).scalar_one()),
            "tags": int(session.execute(select(func.count()).select_from(Tag)).scalar_one()),
        }


def create_backup(database: Database, settings: Settings, *, label: str | None = None) -> dict[str, Any]:
    backup_id = utcnow().replace("-", "").replace(":", "").replace(".", "") + "_" + uuid.uuid4().hex[:6]
    backup_dir = Path(settings.backups_dir) / backup_id
    backup_dir.mkdir(parents=True, exist_ok=False)
    db_target = backup_dir / "app.sqlite3"
    try:
        # SQLite backup API：一致性快照，不复制活跃 WAL 文件
        source = sqlite3.connect(settings.db_path)
        target = sqlite3.connect(db_target)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        integrity = sqlite3.connect(db_target)
        try:
            integrity_check = integrity.execute("PRAGMA integrity_check").fetchone()[0]
            fk_violations = integrity.execute("PRAGMA foreign_key_check").fetchall()
        finally:
            integrity.close()
        if integrity_check != "ok" or fk_violations:
            raise Conflict("BACKUP_VERIFY_FAILED", "备份数据库校验失败", integrity=integrity_check)
        # 按快照收集原图（缩略图可重生成，不备份）
        with database.read_session() as session:
            storage_keys = list(session.execute(select(Asset.storage_key)).scalars())
        files: list[dict[str, Any]] = []
        for storage_key in sorted(storage_keys):
            source_path = Path(settings.root) / storage_key
            if not source_path.exists():
                files.append({"storage_key": storage_key, "missing": True})
                continue
            target_path = backup_dir / "files" / storage_key
            target_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_path, target_path)
            files.append(
                {
                    "storage_key": storage_key,
                    "byte_size": target_path.stat().st_size,
                    "sha256": _sha256_file(target_path),
                }
            )
        missing = [item for item in files if item.get("missing")]
        revision = current_revision(settings.db_path)
        counts = _counts(database)
        manifest = {
            "backup_schema": BACKUP_SCHEMA,
            "backup_id": backup_id,
            "label": label or "",
            "created_at": utcnow(),
            "schema_revision": revision,
            "database_sha256": _sha256_file(db_target),
            "counts": counts,
            "files_total": len(files),
            "files_missing": len(missing),
            "files": files,
            "settings": {
                "max_upload_bytes": settings.max_upload_bytes,
                "max_image_pixels": settings.max_image_pixels,
                "thumbnail_max_edge": settings.thumbnail_max_edge,
            },
        }
        (backup_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        if missing:
            # 缺文件仍生成备份但标记不可完整恢复
            return {
                "backup_id": backup_id,
                "backup_path": str(backup_dir.relative_to(Path(settings.root))),
                "restorable": False,
                "files_total": len(files),
                "files_missing": len(missing),
                "counts": counts,
                "db_sha256": manifest["database_sha256"],
                "warnings": [{"code": "SOURCE_FILE_MISSING", "file": item["storage_key"]} for item in missing],
            }
        return {
            "backup_id": backup_id,
            "backup_path": str(backup_dir.relative_to(Path(settings.root))),
            "restorable": True,
            "files_total": len(files),
            "files_missing": 0,
            "counts": counts,
            "db_sha256": manifest["database_sha256"],
            "warnings": [],
        }
    except Exception:
        shutil.rmtree(backup_dir, ignore_errors=True)
        raise


def check_consistency(database: Database, settings: Settings) -> dict[str, Any]:
    report: dict[str, Any] = {"checked_at": utcnow(), "ok": True, "issues": []}
    revision = None
    try:
        revision = current_revision(settings.db_path)
    except Exception as exc:
        report["ok"] = False
        report["issues"].append({"code": "MIGRATION_STATE_INVALID", "detail": str(exc)})
    report["schema_revision"] = revision
    with database.read_session() as session:
        integrity = session.execute(__import__("sqlalchemy").text("PRAGMA integrity_check")).scalar()
        fk_rows = list(session.execute(__import__("sqlalchemy").text("PRAGMA foreign_key_check")))
        if integrity != "ok":
            report["ok"] = False
            report["issues"].append({"code": "DB_INTEGRITY_FAILED", "detail": integrity})
        if fk_rows:
            report["ok"] = False
            report["issues"].append({"code": "DB_FOREIGN_KEY_FAILED", "count": len(fk_rows)})
        storage_keys = list(session.execute(select(Asset.storage_key)).scalars())
        referenced = set(storage_keys)
        orphan_items = list(
            session.execute(
                __import__("sqlalchemy").text(
                    "SELECT id, asset_id FROM image_set_items WHERE removed_at IS NULL"
                )
            ).all()
        )
        asset_ids = set(session.execute(select(Asset.id)).scalars())
        dangling_refs = [
            {"item_id": row[0], "asset_id": row[1]} for row in orphan_items if row[1] not in asset_ids
        ]
        if dangling_refs:
            report["ok"] = False
            report["issues"].append({"code": "DANGLING_ITEM_REFERENCE", "count": len(dangling_refs)})
        report["assets_total"] = len(storage_keys)
    missing_files = []
    total_bytes = 0
    for storage_key in storage_keys:
        path = Path(settings.root) / storage_key
        if not path.exists():
            missing_files.append(storage_key)
        else:
            total_bytes += path.stat().st_size
    if missing_files:
        report["ok"] = False
        report["issues"].append(
            {"code": "ASSET_FILE_MISSING", "count": len(missing_files), "sample": missing_files[:20]}
        )
    report["assets_missing_files"] = len(missing_files)
    report["assets_total_bytes"] = total_bytes
    originals_dir = Path(settings.originals_dir)
    orphan_files: list[str] = []
    if originals_dir.exists():
        for path in originals_dir.rglob("*"):
            if path.is_file():
                relative = str(path.relative_to(Path(settings.root))).replace("\\", "/")
                if relative not in referenced:
                    orphan_files.append(relative)
    report["orphan_files"] = len(orphan_files)
    if orphan_files:
        report["issues"].append(
            {"code": "ORPHAN_FILES", "count": len(orphan_files), "sample": orphan_files[:20]}
        )
    report["db_size_bytes"] = Path(settings.db_path).stat().st_size if Path(settings.db_path).exists() else 0
    return report


# ---------------- 恢复（管理员、独占） ----------------


def _resolve_backup(settings: Settings, backup_path: str) -> Path:
    candidate = Path(backup_path)
    if not candidate.is_absolute():
        candidate = Path(settings.root) / candidate
    candidate = candidate.resolve()
    backups_root = Path(settings.backups_dir).resolve()
    if backups_root not in candidate.parents and candidate != backups_root:
        raise BadRequest("UNSAFE_BACKUP_PATH", "备份路径必须位于数据目录 backups/ 下")
    if not candidate.is_dir():
        raise NotFound("BACKUP_NOT_FOUND", "备份目录不存在", path=str(candidate))
    return candidate


def preview_restore(settings: Settings, backup_path: str) -> dict[str, Any]:
    backup_dir = _resolve_backup(settings, backup_path)
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.exists():
        raise BadRequest("BACKUP_MANIFEST_MISSING", "备份缺少 manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    db_file = backup_dir / "app.sqlite3"
    if not db_file.exists():
        raise BadRequest("BACKUP_DB_MISSING", "备份缺少数据库文件")
    if _sha256_file(db_file) != manifest.get("database_sha256"):
        raise BadRequest("BACKUP_DB_HASH_MISMATCH", "备份数据库 hash 与 manifest 不一致")
    integrity = sqlite3.connect(db_file)
    try:
        check = integrity.execute("PRAGMA integrity_check").fetchone()[0]
        fk_rows = integrity.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        integrity.close()
    if check != "ok" or fk_rows:
        raise BadRequest("BACKUP_DB_INVALID", "备份数据库完整性校验失败")
    missing: list[str] = []
    for item in manifest.get("files", []):
        if item.get("missing"):
            missing.append(item["storage_key"])
            continue
        path = backup_dir / "files" / item["storage_key"]
        if not path.exists() or _sha256_file(path) != item["sha256"]:
            missing.append(item["storage_key"])
    current_rev = current_revision(settings.db_path)
    target_rev = manifest.get("schema_revision")
    warnings: list[dict[str, Any]] = []
    if missing:
        raise BadRequest("BACKUP_FILES_INVALID", "备份原图缺失或 hash 不一致", files=missing[:20])
    if target_rev != current_rev:
        warnings.append(
            {
                "code": "SCHEMA_REVISION_DIFF",
                "message": f"备份 schema 版本 {target_rev} 与当前 {current_rev} 不同",
            }
        )
    plan_id = "restore-" + uuid.uuid4().hex[:12]
    plan_dir = Path(settings.root) / "restore_plans"
    plan_dir.mkdir(parents=True, exist_ok=True)
    plan = {
        "plan_id": plan_id,
        "backup_path": str(backup_dir),
        "created_at": utcnow(),
        "manifest": {key: manifest.get(key) for key in ("backup_id", "schema_revision", "counts", "created_at")},
        "files_total": manifest.get("files_total"),
        "warnings": warnings,
        "requires_service_stopped": True,
    }
    (plan_dir / f"{plan_id}.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "plan_id": plan_id,
        "backup_id": manifest.get("backup_id"),
        "schema_revision": target_rev,
        "counts": manifest.get("counts"),
        "files_total": manifest.get("files_total"),
        "warnings": warnings,
        "requires_service_stopped": True,
    }


def apply_restore(settings: Settings, plan_id: str) -> dict[str, Any]:
    from backend.app.instance import InstanceLock

    plan_dir = Path(settings.root) / "restore_plans"
    plan_path = plan_dir / f"{plan_id}.json"
    if not plan_path.exists():
        raise NotFound("RESTORE_PLAN_NOT_FOUND", "恢复计划不存在或已使用", plan_id=plan_id)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    backup_dir = Path(plan["backup_path"])
    lock = InstanceLock(Path(settings.root) / "app.lock")
    lock.acquire()
    try:
        # 1) 先备份现库（恢复到临时目录之外的独立备份）
        safety_dir = Path(settings.backups_dir) / (
            "pre-restore-" + utcnow().replace("-", "").replace(":", "").replace(".", "")
        )
        safety_dir.mkdir(parents=True, exist_ok=True)
        if Path(settings.db_path).exists():
            source = sqlite3.connect(settings.db_path)
            target = sqlite3.connect(safety_dir / "app.sqlite3")
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()
        # 2) 复制到临时数据目录并验证
        staging = Path(settings.root) / "restore_staging"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        shutil.copytree(backup_dir / "files", staging / "files")
        staged_db = staging / "app.sqlite3"
        shutil.copyfile(backup_dir / "app.sqlite3", staged_db)
        check = sqlite3.connect(staged_db)
        try:
            if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise Conflict("RESTORE_VERIFY_FAILED", "暂存数据库完整性校验失败")
        finally:
            check.close()
        manifest = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
        expected_files = {
            item["storage_key"]: item for item in manifest.get("files", []) if not item.get("missing")
        }
        originals = Path(settings.originals_dir)
        previous_db = safety_dir / "app.sqlite3"
        try:
            # 3a) 受控切换数据库内容（SQLite backup API 写入现有文件，兼容 Windows 文件句柄）
            staged = sqlite3.connect(staged_db)
            live = sqlite3.connect(settings.db_path)
            try:
                staged.backup(live)
            finally:
                live.close()
                staged.close()
            # 3b) 恢复原图（内容寻址；同名覆盖为相同字节）
            for storage_key in expected_files:
                source_file = staging / "files" / storage_key
                target_file = Path(settings.root) / storage_key
                target_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source_file, target_file)
            # 3c) 清理不在备份中的旧原图（尽力而为，失败不破坏数据）
            keep = set(expected_files)
            for path in originals.rglob("*") if originals.exists() else []:
                if not path.is_file():
                    continue
                relative = str(path.relative_to(Path(settings.root))).replace("\\", "/")
                if relative not in keep:
                    try:
                        path.unlink()
                    except OSError:
                        pass
        except Exception:
            # 回退：用安全备份恢复数据库内容
            if previous_db.exists():
                staged = sqlite3.connect(previous_db)
                live = sqlite3.connect(settings.db_path)
                try:
                    staged.backup(live)
                finally:
                    live.close()
                    staged.close()
            raise
        # 4) 清理暂存与计划（缩略图是可重生成缓存）
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(Path(settings.thumbnails_dir), ignore_errors=True)
        plan_path.unlink(missing_ok=True)
        return {
            "plan_id": plan_id,
            "restored": True,
            "safety_backup": str(safety_dir.relative_to(Path(settings.root))),
            "restored_files": len(expected_files),
            "schema_revision": manifest.get("schema_revision"),
        }
    finally:
        lock.release()

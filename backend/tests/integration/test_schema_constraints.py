"""A02：迁移后 schema 完整性、外键与关键约束/触发器真实生效。"""

from __future__ import annotations

import sqlite3

from sqlalchemy import inspect, text

from backend.app.db.session import Database

EXPECTED_TABLES = {
    "categories",
    "assets",
    "asset_aliases",
    "products",
    "scenes",
    "image_sets",
    "image_set_asins",
    "ap_modules",
    "image_set_items",
    "tags",
    "asset_tags",
    "trash_entries",
    "import_batches",
    "import_batch_rows",
    "data_sources",
    "source_field_mappings",
    "source_records",
    "jobs",
    "sync_runs",
    "sync_conflicts",
    "operation_plans",
    "idempotency_keys",
    "audit_log",
    "settings",
}


def test_all_tables_and_pragmas(settings) -> None:
    engine = Database(settings.db_path).engine
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    assert EXPECTED_TABLES <= tables
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA integrity_check")).scalar_one() == "ok"
        assert list(conn.execute(text("PRAGMA foreign_key_check"))) == []
        assert conn.execute(text("PRAGMA journal_mode")).scalar_one().lower() == "wal"
        fk = conn.execute(text("PRAGMA foreign_keys")).scalar_one()
        assert fk == 1


def test_partial_unique_indexes_exist(settings) -> None:
    conn = sqlite3.connect(settings.db_path)
    try:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        for expected in ("uq_active_normal_order", "uq_active_ap_device", "uq_open_trash", "uq_active_sync_source"):
            assert expected in names
        trigger_names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        for expected in ("guard_asset_trash", "guard_item_insert", "guard_item_update", "guard_module_remove"):
            assert expected in trigger_names
    finally:
        conn.close()


def test_trigger_rejects_trashing_referenced_asset(settings) -> None:
    conn = sqlite3.connect(settings.db_path)
    conn.execute("PRAGMA foreign_keys=ON")
    now = "2026-12-09T00:00:00.000000Z"
    try:
        conn.execute(
            "INSERT INTO assets(id, original_name, content_hash, storage_key, mime_type, original_width,"
            " original_height, display_width, display_height, byte_size, thumbnail_state, status, revision,"
            " created_at, updated_at) VALUES ('a1','x.png',?, 'originals/aa/x.png','image/png',10,10,10,10,1,"
            "'ready','library',1,?,?)",
            ("a" * 64, now, now),
        )
        conn.execute(
            "INSERT INTO categories(id,name,name_key,sort_order,created_at,updated_at) VALUES ('c1','c','c',0,?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO products(id,category_id,sku_code,product_name,spec,note,revision,created_at,updated_at)"
            " VALUES ('p1','c1','001234','名称','','',1,?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO scenes(id,sku_id,name,name_key,note,sort_order,created_at,updated_at)"
            " VALUES ('s1','p1','车库架','车库架','',0,?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO image_sets(id,scene_id,optional_label,revision,created_at,updated_at)"
            " VALUES ('set1','s1',NULL,1,?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO image_set_items(id,image_set_id,asset_id,type,title,sort_order,created_at,updated_at)"
            " VALUES ('i1','set1','a1','main','',0,?,?)",
            (now, now),
        )
        # 有活跃引用时不得把资产置为 trash
        try:
            conn.execute("UPDATE assets SET status='trash', deleted_at=? WHERE id='a1'", (now,))
        except sqlite3.IntegrityError as exc:
            assert "ASSET_IN_USE" in str(exc)
        else:  # pragma: no cover
            raise AssertionError("trigger guard_asset_trash 未生效")
        # products 必须引用已存在品类（外键）
        try:
            conn.execute(
                "INSERT INTO products(id,category_id,sku_code,product_name,revision,created_at,updated_at)"
                " VALUES ('p2','missing','X2','n',1,?,?)",
                (now, now),
            )
        except sqlite3.IntegrityError:
            pass
        else:  # pragma: no cover
            raise AssertionError("外键约束未生效")
    finally:
        conn.close()


def test_sku_is_text_and_unique(settings) -> None:
    conn = sqlite3.connect(settings.db_path)
    now = "2026-12-09T00:00:00.000000Z"
    try:
        conn.execute(
            "INSERT INTO categories(id,name,name_key,sort_order,created_at,updated_at) VALUES ('c','c','c',0,?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO products(id,category_id,sku_code,product_name,revision,created_at,updated_at)"
            " VALUES ('p1','c','001234','n',1,?,?)",
            (now, now),
        )
        row = conn.execute("SELECT sku_code, typeof(sku_code) FROM products WHERE id='p1'").fetchone()
        assert row == ("001234", "text")
        try:
            conn.execute(
                "INSERT INTO products(id,category_id,sku_code,product_name,revision,created_at,updated_at)"
                " VALUES ('p2','c','001234','n2',1,?,?)",
                (now, now),
            )
        except sqlite3.IntegrityError:
            pass
        else:  # pragma: no cover
            raise AssertionError("SKU 唯一约束未生效")
    finally:
        conn.close()

"""DDL 基线与根 schema.sql 语句级一致。"""

from __future__ import annotations

from pathlib import Path

from backend.app.db.ddl import DDL_STATEMENTS
from backend.app.db.sql_split import split_sql

ROOT = Path(__file__).resolve().parents[3]


def test_ddl_matches_schema_sql() -> None:
    raw = (ROOT / "schema.sql").read_text(encoding="utf-8")
    assert split_sql(raw) == list(DDL_STATEMENTS)


def test_ddl_contains_triggers_and_partial_indexes() -> None:
    joined = "\n".join(DDL_STATEMENTS)
    for name in ("guard_asset_trash", "guard_item_insert", "guard_item_update", "guard_module_remove"):
        assert name in joined
    for name in ("uq_active_normal_order", "uq_active_ap_device", "uq_open_trash", "uq_active_sync_source"):
        assert name in joined
    assert "WHERE removed_at IS NULL" in joined
    # 触发器必须完整包含 BEGIN…END 体
    trigger = next(s for s in DDL_STATEMENTS if "guard_asset_trash" in s)
    assert trigger.rstrip().upper().endswith("END")
    assert "RAISE(ABORT,'ASSET_IN_USE')" in trigger

"""初始 schema：V1.5 baseline（DDL 与仓库根 schema.sql 语句级一致）。

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

from backend.app.db.ddl import DDL_STATEMENTS

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

TABLE_ORDER = (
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
)


def upgrade() -> None:
    for statement in DDL_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for table in reversed(TABLE_ORDER):
        op.execute(f"DROP TABLE IF EXISTS {table}")

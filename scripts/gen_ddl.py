"""一次性工具：从根 schema.sql 生成 backend/app/db/ddl.py（保证语句级一致）。"""
from __future__ import annotations

import pathlib

from backend.app.db.sql_split import split_sql

ROOT = pathlib.Path(__file__).resolve().parents[1]
src = (ROOT / "schema.sql").read_text(encoding="utf-8")
stmts = split_sql(src)

header = '''"""Canonical SQLite DDL for the initial database (V1.5 baseline).

Kept statement-equivalent with the repository root ``schema.sql``;
``backend/tests/unit/test_ddl_parity.py`` enforces that parity.
Only the initial Alembic migration may create these objects; later schema
changes must be separate migrations.
"""

DDL_STATEMENTS: tuple[str, ...] = (
'''
parts = [header]
for s in stmts:
    esc = s.replace('"""', '\\"\\"\\"')
    parts.append(f'    """{esc}""",\n')
parts.append(")\n")
(ROOT / "backend" / "app" / "db" / "ddl.py").write_text("".join(parts), encoding="utf-8")
print("statements:", len(stmts))
print("tables:", sum(1 for s in stmts if s.upper().startswith("CREATE TABLE")))
print("indexes:", sum(1 for s in stmts if s.upper().startswith("CREATE INDEX") or s.upper().startswith("CREATE UNIQUE INDEX")))
print("triggers:", sum(1 for s in stmts if s.upper().startswith("CREATE TRIGGER")))

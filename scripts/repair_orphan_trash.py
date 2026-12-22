"""清理回收站中的孤儿 A+ 模块条目（模块行已随素材组硬删，只剩回收站记录）。

用法：uv run python repair_orphan_trash.py <data_dir>
只删除指向不存在模块的回收站条目；不会动现有模块、素材组或素材。
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT = Path(r"D:\Agent Sandbox\ecom-assets-manager")
sys.path.insert(0, str(PROJECT))

from backend.app.db.models import ApModule, ImageSetItem, TrashEntry  # noqa: E402
from backend.app.db.session import Database  # noqa: E402
from backend.app.domain.trash.service import purge_trash_entries  # noqa: E402


def main() -> None:
    data_dir = Path(sys.argv[1])
    db_path = data_dir / "db" / "app.sqlite3"
    if not db_path.exists():
        raise SystemExit(f"数据库不存在: {db_path}")
    database = Database(db_path)
    with database.session_factory() as session:
        entries: list[dict[str, str]] = []
        for entry in session.query(TrashEntry).filter(TrashEntry.entity_type.in_(("ap_module", "item"))).all():
            if entry.entity_type == "ap_module" and session.get(ApModule, entry.entity_id) is None:
                entries.append({"entity_type": "ap_module", "entity_id": entry.entity_id})
            elif entry.entity_type == "item" and session.get(ImageSetItem, entry.entity_id) is None:
                entries.append({"entity_type": "item", "entity_id": entry.entity_id})
        print("孤儿回收站条目:", len(entries))
        if not entries:
            return
        result = purge_trash_entries(session, entries=entries, actor="maintenance", channel="cli")
        session.commit()
        print("已删除:", len(result["deleted"]), "跳过:", len(result["skipped"]))
        for item in result["deleted"]:
            print("  -", item["entity_type"], item["entity_id"], item.get("title", ""), "orphan" if item.get("orphan") else "")
    database.engine.dispose()


if __name__ == "__main__":
    main()

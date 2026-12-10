"""程序化执行 Alembic 迁移（测试、serve、CLI 共用）。"""

from __future__ import annotations

import sys
from pathlib import Path


def _project_root() -> Path:
    """仓库根目录；PyInstaller 冻结后为解包目录（_MEIPASS）。"""
    frozen_root = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and frozen_root:
        return Path(frozen_root)
    return Path(__file__).resolve().parents[3]


PROJECT_ROOT = _project_root()


def get_alembic_config(db_path: Path):
    from alembic.config import Config

    # 故意不加载 alembic.ini：其中的 [loggers] 配置会经 fileConfig() 重置根 logger
    # （disable_existing_loggers），把桌面版写文件的日志全部关掉，异常就无法留痕。
    # 这里需要的两个选项在下面显式设置，行为与 ini 一致。
    cfg = Config()
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "backend" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{Path(db_path).as_posix()}")
    return cfg


def run_migrations(db_path: Path, *, revision: str = "head") -> None:
    from alembic import command

    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    command.upgrade(get_alembic_config(db_path), revision)


def current_revision(db_path: Path) -> str | None:
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import create_engine

    engine = create_engine(f"sqlite+pysqlite:///{Path(db_path).as_posix()}")
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(conn)
            return ctx.get_current_revision()
    finally:
        engine.dispose()


def downgrade_to_base(db_path: Path) -> None:
    from alembic import command

    command.downgrade(get_alembic_config(db_path), "base")

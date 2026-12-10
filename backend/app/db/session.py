"""数据库会话、PRAGMA 与时间工具。"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

TIME_FMT = "%Y-%m-%dT%H:%M:%S.%fZ"


def utcnow() -> str:
    """统一 UTC 时间字符串（可字典序排序）。"""
    return datetime.now(UTC).strftime(TIME_FMT)


def parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, TIME_FMT).replace(tzinfo=UTC)
    except ValueError:
        return None


def iso_add_seconds(seconds: float) -> str:
    from datetime import timedelta

    return (datetime.now(UTC) + timedelta(seconds=seconds)).strftime(TIME_FMT)


_engines: dict[str, Engine] = {}
_engine_lock = threading.Lock()


def _install_pragmas(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()


def create_db_engine(db_path: Path, *, echo: bool = False) -> Engine:
    """创建（并缓存）指向同一文件的 Engine，避免重复 PRAGMA/事件注册。"""
    key = str(db_path.resolve())
    with _engine_lock:
        engine = _engines.get(key)
        if engine is None:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            engine = create_engine(
                f"sqlite+pysqlite:///{db_path.as_posix()}",
                echo=echo,
                future=True,
                connect_args={"check_same_thread": False, "timeout": 5.0},
            )
            _install_pragmas(engine)
            _engines[key] = engine
        return engine


def dispose_engines() -> None:
    with _engine_lock:
        for engine in _engines.values():
            engine.dispose()
        _engines.clear()


class Database:
    """封装 engine 与 session 工厂。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.engine = create_db_engine(db_path)
        self.session_factory = sessionmaker(bind=self.engine, expire_on_commit=False, future=True)

    @contextmanager
    def session(self) -> Iterator[Session]:
        session = self.session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @contextmanager
    def read_session(self) -> Iterator[Session]:
        session = self.session_factory()
        try:
            yield session
            session.rollback()
        finally:
            session.close()

    def dispose(self) -> None:
        self.engine.dispose()

"""作业处理器注册表（各域在导入时注册）。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from backend.app.config import Settings
from backend.app.db.session import Database


@dataclass
class JobContext:
    job_id: str
    kind: str
    payload: dict[str, Any]
    settings: Settings
    database: Database
    progress_state: dict[str, Any] = field(default_factory=dict)
    _progress_cb: Callable[[dict[str, Any]], None] | None = None

    def progress(self, **values: Any) -> None:
        self.progress_state.update(values)
        if self._progress_cb is not None:
            self._progress_cb(dict(self.progress_state))


JobHandler = Callable[[JobContext], dict[str, Any]]

_HANDLERS: dict[str, JobHandler] = {}


def register_handler(kind: str, handler: JobHandler) -> None:
    _HANDLERS[kind] = handler


def get_handler(kind: str) -> JobHandler | None:
    return _HANDLERS.get(kind)


def registered_kinds() -> list[str]:
    return sorted(_HANDLERS)

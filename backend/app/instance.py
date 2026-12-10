"""单实例锁：同一数据目录只允许一个后端服务/调度器运行。"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False
        )
        return str(pid) in (result.stdout or "")
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class InstanceLock:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.acquired = False

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                existing = self._read_pid()
                if existing and _pid_alive(existing):
                    raise RuntimeError(
                        f"数据目录已被进程 {existing} 占用（{self.path}）。请先停止该服务。"
                    ) from None
                try:
                    self.path.unlink()
                except OSError:
                    pass
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"{os.getpid()}\n{os.getcwd()}\n")
            self.acquired = True
            return
        raise RuntimeError(f"无法获得单实例锁：{self.path}")

    def _read_pid(self) -> int:
        try:
            first = self.path.read_text(encoding="utf-8").splitlines()[0].strip()
            return int(first)
        except (OSError, ValueError, IndexError):
            return 0

    def release(self) -> None:
        if not self.acquired:
            return
        try:
            if self._read_pid() == os.getpid():
                self.path.unlink()
        except OSError:
            pass
        self.acquired = False

    def __enter__(self) -> InstanceLock:
        self.acquire()
        return self

    def __exit__(self, *_exc) -> None:
        self.release()

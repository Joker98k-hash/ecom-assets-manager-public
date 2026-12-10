"""数据源（WPS 只读同步）领域包。

导入本包即注册 ``sync`` 作业处理器（见 ``jobs``），保证 app 启动/测试导入 API 后
runner 能找到 handler；正式接入建议同时在 ``worker/handlers.py`` 显式导入一次。
"""

from __future__ import annotations

from backend.app.domain.sources import jobs as _jobs  # noqa: F401 - 注册 sync handler

__all__ = []

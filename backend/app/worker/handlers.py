"""导入各域作业处理器以完成注册（side-effect import）。

新增任务类型时在此 import 对应模块。
"""

from __future__ import annotations

# 域处理器在各自模块导入时调用 register_handler(kind, handler)。
from backend.app.domain.assets import jobs as _assets_jobs  # noqa: F401
from backend.app.domain.exports import jobs as _export_jobs  # noqa: F401
from backend.app.domain.maintenance import jobs as _maintenance_jobs  # noqa: F401

try:  # A09 WPS 同步处理器（真实授权 blocked 时仍存在适配器与 mock 测试）
    from backend.app.domain.sources import jobs as _source_jobs
except ImportError:  # pragma: no cover - 并行开发期间可能尚未落地
    _source_jobs = None

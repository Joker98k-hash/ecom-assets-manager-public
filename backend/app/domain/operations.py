"""域操作注册入口：导入即向 plans 注册所有预演/提交操作。"""

from __future__ import annotations

from backend.app.domain.asset_sets import service as asset_sets_service
from backend.app.domain.tags import service as tags_service
from backend.app.domain.trash import service as trash_service

asset_sets_service.register_operations()
tags_service.register_operations()
trash_service.register_operations()

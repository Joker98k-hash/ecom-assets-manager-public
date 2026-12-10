"""域操作注册入口：导入即向 plans 注册所有预演/提交操作。"""

from __future__ import annotations

from backend.app.domain.asset_sets import service as asset_sets_service
from backend.app.domain.plans import register_operation
from backend.app.domain.products.service import apply_delete_product, preview_delete_product
from backend.app.domain.tags import service as tags_service
from backend.app.domain.trash import service as trash_service

asset_sets_service.register_operations()
register_operation("product.delete", preview_delete_product, apply_delete_product)
tags_service.register_operations()
trash_service.register_operations()

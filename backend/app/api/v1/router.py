"""API v1 路由汇总。"""

from __future__ import annotations

from fastapi import APIRouter

from backend.app.api.v1 import (
    assets,
    audit,
    exports,
    filters,
    health,
    image_sets,
    imports,
    jobs,
    maintenance,
    operations,
    products,
    scenes,
    session,
    settings,
    sources,
    tags,
    trash,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(session.router)
api_router.include_router(products.router)
api_router.include_router(imports.router)
api_router.include_router(scenes.router)
api_router.include_router(image_sets.router)
api_router.include_router(assets.router)
api_router.include_router(tags.router)
api_router.include_router(filters.router)
api_router.include_router(operations.router)
api_router.include_router(trash.router)
api_router.include_router(exports.router)
api_router.include_router(sources.router)
api_router.include_router(jobs.router)
api_router.include_router(settings.router)
api_router.include_router(audit.router)
api_router.include_router(maintenance.router)

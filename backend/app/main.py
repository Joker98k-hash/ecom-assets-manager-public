"""FastAPI 应用入口：配置、认证、统一响应、静态前端与后台 runner。"""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.app.api.envelope import current_request_id, failure, success
from backend.app.api.middleware import RequestIdMiddleware
from backend.app.api.v1.router import api_router
from backend.app.auth import AuthService
from backend.app.config import Settings, get_settings
from backend.app.db.migrate import PROJECT_ROOT, run_migrations
from backend.app.db.session import Database, utcnow
from backend.app.errors import AppError
from backend.app.worker import handlers as job_handlers  # noqa: F401 - 注册作业处理器
from backend.app.worker.runner import JobRunner, Scheduler, recover_interrupted

APP_VERSION = "0.2.11"
logger = logging.getLogger(__name__)


def _migrate_if_needed(settings: Settings) -> None:
    settings.ensure_dirs()
    run_migrations(settings.db_path)


def create_app(settings: Settings | None = None, *, migrate: bool = True) -> FastAPI:
    settings = settings or get_settings()
    settings.ensure_dirs()
    if migrate:
        _migrate_if_needed(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.stop_event = threading.Event()
        app.state.started_at = utcnow()
        recover_interrupted(app.state.db)
        if settings.runner_enabled:
            app.state.runner = JobRunner(app.state.db, settings, app.state.stop_event)
            app.state.runner.start()
            app.state.scheduler = Scheduler(app.state.db, settings, app.state.stop_event)
            app.state.scheduler.start()
        yield
        app.state.stop_event.set()
        runner = getattr(app.state, "runner", None)
        if runner is not None:
            runner.join(timeout=5)
        scheduler = getattr(app.state, "scheduler", None)
        if scheduler is not None:
            scheduler.join(timeout=5)

    app = FastAPI(
        title="电商素材管理系统",
        version=APP_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = Database(settings.db_path)
    app.state.auth = AuthService(settings)
    app.state.runner = None
    app.state.scheduler = None
    app.state.stop_event = threading.Event()

    app.add_middleware(RequestIdMiddleware)

    # ---- 异常 → 统一响应 ----
    @app.exception_handler(AppError)
    async def _app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        return failure(exc.to_payload(), status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"loc": list(err.get("loc", [])), "msg": err.get("msg"), "type": err.get("type")}
            for err in exc.errors()
        ]
        return failure(
            {"code": "VALIDATION_ERROR", "message": "请求参数校验失败", "details": {"errors": details}},
            status_code=422,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {400: "BAD_REQUEST", 401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}
        return failure(
            {"code": code.get(exc.status_code, "HTTP_ERROR"), "message": str(exc.detail)},
            status_code=exc.status_code,
        )

    @app.exception_handler(Exception)
    async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return failure(
            {"code": "INTERNAL_ERROR", "message": "服务内部错误"},
            status_code=500,
        )

    app.include_router(api_router, prefix="/api/v1")

    @app.get("/health")
    async def health(request: Request) -> JSONResponse:
        db_ok = True
        try:
            with request.app.state.db.read_session() as session:
                session.execute(__import__("sqlalchemy").text("SELECT 1"))
        except Exception:
            db_ok = False
        return success(
            {
                "status": "ok" if db_ok else "degraded",
                "version": APP_VERSION,
                "db": "ok" if db_ok else "error",
                "auth": "required",
            }
        )

    _mount_frontend(app, settings)
    return app


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    dist = settings.frontend_dist or (PROJECT_ROOT / "frontend" / "dist")
    dist = Path(dist)
    index = dist / "index.html"
    if not index.exists():
        return
    assets_dir = dist / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="static-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        if full_path.startswith("api/") or full_path.startswith("health"):
            return JSONResponse(
                {"ok": False, "error": {"code": "NOT_FOUND", "message": "接口不存在"}, "request_id": current_request_id()},
                status_code=404,
            )
        candidate = (dist / full_path).resolve()
        if full_path and dist.resolve() in candidate.parents and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index)


_app: FastAPI | None = None


def __getattr__(name: str):
    """延迟创建模块级 ``app``（uvicorn backend.app.main:app 使用），避免导入即迁移数据库。"""
    global _app
    if name == "app":
        if _app is None:
            _app = create_app()
        return _app
    raise AttributeError(name)


def main() -> None:  # pragma: no cover - uvicorn 入口
    import uvicorn

    settings = get_settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, workers=1, log_level=settings.log_level.lower())


if __name__ == "__main__":  # pragma: no cover
    main()

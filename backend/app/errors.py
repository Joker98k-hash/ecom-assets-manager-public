"""统一业务异常与 API 错误映射。"""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """业务/接口异常基类，携带稳定 error code 与 HTTP 状态。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return payload


class NotFound(AppError):
    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(code, message, status_code=404, details=details or None)


class Conflict(AppError):
    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(code, message, status_code=409, details=details or None)


class Invalid(AppError):
    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(code, message, status_code=422, details=details or None)


class Forbidden(AppError):
    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(code, message, status_code=403, details=details or None)


class Unauthorized(AppError):
    def __init__(self, message: str = "需要身份验证") -> None:
        super().__init__("UNAUTHORIZED", message, status_code=401)


class BadRequest(AppError):
    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(code, message, status_code=400, details=details or None)


class Unavailable(AppError):
    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(code, message, status_code=503, details=details or None)


# 常用错误码（保持稳定，CLI/前端依赖）
ASSET_IN_USE = "ASSET_IN_USE"
TARGET_TRASHED = "TARGET_TRASHED"
MODULE_IN_USE = "MODULE_IN_USE"
ASIN_SCOPE_CONFLICT = "ASIN_SCOPE_CONFLICT"
REVISION_STALE = "REVISION_STALE"
PLAN_EXPIRED = "PLAN_EXPIRED"
PLAN_NOT_READY = "PLAN_NOT_READY"
IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
DUPLICATE_SCENE = "DUPLICATE_SCENE"
DUPLICATE_TAG = "DUPLICATE_TAG"
DUPLICATE_SKU = "DUPLICATE_SKU"
IMPORT_CONFLICT = "IMPORT_CONFLICT"
IMPORT_HAS_ERRORS = "IMPORT_HAS_ERRORS"
INVALID_ASIN = "INVALID_ASIN"
INVALID_IMAGE = "INVALID_IMAGE"
UNSUPPORTED_MEDIA = "UNSUPPORTED_MEDIA"
FILE_TOO_LARGE = "FILE_TOO_LARGE"
NOT_FOUND = "NOT_FOUND"
BAD_REQUEST = "BAD_REQUEST"
VALIDATION_ERROR = "VALIDATION_ERROR"

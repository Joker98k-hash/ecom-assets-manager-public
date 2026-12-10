"""WPS 数据源稳定错误码（API/CLI/前端依赖，不随底层实现变化）。

所有错误消息都不包含 access_token / refresh_token / client_secret 等凭证；
调用方看到的是可操作的中文原因与稳定 code。
"""

from __future__ import annotations

from backend.app.errors import AppError


def _wps_error(code: str, message: str, status_code: int, **details: object) -> AppError:
    return AppError(code, message, status_code=status_code, details=dict(details) or None)


class WpsAuthRequired(AppError):
    """access_token 失效且刷新失败：必须由用户在 WPS 侧重新授权。"""

    def __init__(self, message: str = "WPS 授权失效或尚未授权，需要重新授权") -> None:
        super().__init__("WPS_REAUTH_REQUIRED", message, status_code=409)


class WpsCredentialMissing(AppError):
    """未配置 credential_ref，或 OS keyring/环境变量中读不到凭证。"""

    def __init__(self, message: str = "未配置 WPS 凭证引用（credential_ref），无法读取来源") -> None:
        super().__init__("WPS_CREDENTIAL_MISSING", message, status_code=409)


class WpsForbidden(AppError):
    """403 权限不足：不重试、不绕过、不猜测替代路径。"""

    def __init__(self, message: str = "WPS 拒绝访问（403）：请确认文件读权限与 API scope") -> None:
        super().__init__("WPS_FORBIDDEN", message, status_code=403)


class WpsRateLimited(AppError):
    def __init__(self, message: str = "WPS 接口限流（429），重试次数已用尽，请稍后再试") -> None:
        super().__init__("WPS_RATE_LIMITED", message, status_code=503)


class WpsUpstreamError(AppError):
    def __init__(self, message: str = "WPS 服务暂时不可用，重试次数已用尽") -> None:
        super().__init__("WPS_UPSTREAM_ERROR", message, status_code=503)


class WpsInvalidResponse(AppError):
    def __init__(self, message: str = "WPS 响应结构不符合预期") -> None:
        super().__init__("WPS_INVALID_RESPONSE", message, status_code=502)


class WpsRequestFailed(AppError):
    def __init__(self, message: str, *, upstream_code: object | None = None) -> None:
        details = {"upstream_code": upstream_code} if upstream_code is not None else None
        super().__init__("WPS_REQUEST_FAILED", message, status_code=502, details=details)


class WpsDuplicatePageToken(AppError):
    def __init__(self, message: str = "WPS 分页返回重复 page_token，已中止以免重复/死循环") -> None:
        super().__init__("WPS_DUPLICATE_PAGE_TOKEN", message, status_code=502)


class WpsRequiredFieldMissing(AppError):
    def __init__(self, message: str = "WPS 数据源缺少必要字段/工作表/数据表") -> None:
        super().__init__("WPS_REQUIRED_FIELD_MISSING", message, status_code=409)


class WpsFieldStructureChanged(AppError):
    def __init__(self, message: str = "WPS 字段结构已变化，无法可靠映射；请重新发现字段并映射") -> None:
        super().__init__("WPS_FIELD_STRUCTURE_CHANGED", message, status_code=409)


class WpsViewNotFound(AppError):
    def __init__(self, message: str = "WPS 视图不存在或已失效，请重新选择") -> None:
        super().__init__("WPS_VIEW_NOT_FOUND", message, status_code=409)


class WpsRowLimitExceeded(AppError):
    def __init__(self, message: str = "来源行数超过配置上限，为避免提交不完整快照已中止；请扩大 max_rows") -> None:
        super().__init__("WPS_ROW_LIMIT_EXCEEDED", message, status_code=409)


class WpsAirSheetUnavailable(AppError):
    """智能表格适配器仅保留骨架：未在真实授权下确认 API 形状，禁止推测调用。"""

    def __init__(self, message: str = "WPS 智能表格适配器尚未在真实授权下验证，当前不可用") -> None:
        super().__init__("WPS_AIRSHEET_UNAVAILABLE", message, status_code=503)


class WpsUnsupportedProvider(AppError):
    def __init__(self, provider: str) -> None:
        super().__init__("WPS_UNSUPPORTED_PROVIDER", f"不支持的 WPS 来源类型：{provider}", status_code=422)


class WpsFixedHostRequired(AppError):
    def __init__(self, message: str = "WPS 请求必须发往固定官方地址 https://openapi.wps.cn") -> None:
        super().__init__("WPS_FIXED_HOST_REQUIRED", message, status_code=422)


class WpsPlaintextSecretRejected(AppError):
    def __init__(self, message: str = "禁止在 API/数据库保存明文凭证；请使用 credential_ref 不透明引用") -> None:
        super().__init__("PLAINTEXT_SECRET_REJECTED", message, status_code=422)


__all__ = [
    "WpsAirSheetUnavailable",
    "WpsAuthRequired",
    "WpsCredentialMissing",
    "WpsDuplicatePageToken",
    "WpsFieldStructureChanged",
    "WpsFixedHostRequired",
    "WpsForbidden",
    "WpsInvalidResponse",
    "WpsPlaintextSecretRejected",
    "WpsRateLimited",
    "WpsRequestFailed",
    "WpsRequiredFieldMissing",
    "WpsRowLimitExceeded",
    "WpsUnsupportedProvider",
    "WpsUpstreamError",
    "WpsViewNotFound",
]

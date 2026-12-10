"""WPS 官方 HTTP 客户端（httpx）：固定官方 host、TLS、限流、有界重试、
401 刷新/重新授权、403 不绕过、可选 KSO-1 请求签名。

设计要点：

- 真实实现，不模拟；测试通过注入 ``httpx.MockTransport`` 覆盖分页/429/401/中断，
  注入 transport 不改变真实请求语义；
- 密钥只在 Authorization / KSO-1 头中出现，日志只记录方法、路径、状态码；
- 只允许 https://openapi.wps.cn（不跟随重定向，避免令牌被转发到任意 URL）。
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from email.utils import formatdate
from typing import Any
from urllib.parse import urlencode

import httpx

from backend.app.api.envelope import json_loads
from backend.app.config import Settings
from backend.app.errors import AppError
from backend.app.infra.wps.credentials import MissingTokenProvider, TokenProvider
from backend.app.infra.wps.errors import (
    WpsAuthRequired,
    WpsCredentialMissing,
    WpsFixedHostRequired,
    WpsForbidden,
    WpsRateLimited,
    WpsRequestFailed,
    WpsUpstreamError,
)

logger = logging.getLogger(__name__)

OFFICIAL_HOST = "openapi.wps.cn"
OFFICIAL_BASE_URL = "https://openapi.wps.cn"
CONTENT_TYPE = "application/json"


def kso1_signature(
    access_key: str,
    secret_key: str,
    method: str,
    request_uri: str,
    content_type: str,
    kso_date: str,
    body: bytes = b"",
) -> str:
    """KSO-1 签名（官方文档算法）：HMAC-SHA256(secretKey, 版本+方法+URI+类型+日期+sha256(body))。"""
    sha256_hex = hashlib.sha256(body).hexdigest() if body else ""
    content = "KSO-1" + method.upper() + request_uri + content_type + kso_date + sha256_hex
    return hmac.new(secret_key.encode("utf-8"), content.encode("utf-8"), hashlib.sha256).hexdigest()


def kso1_headers(
    *,
    access_key: str,
    secret_key: str,
    method: str,
    request_uri: str,
    body: bytes = b"",
    content_type: str = CONTENT_TYPE,
    kso_date: str | None = None,
) -> dict[str, str]:
    date = kso_date or formatdate(timeval=None, localtime=False, usegmt=True)
    digest = kso1_signature(access_key, secret_key, method, request_uri, content_type, date, body)
    return {
        "Content-Type": content_type,
        "X-Kso-Date": date,
        "X-Kso-Authorization": f"KSO-1 {access_key}:{digest}",
    }


def validate_official_base_url(base_url: str) -> str:
    """固定官方 host + TLS；任何其他地址都拒绝，避免令牌被发送到任意 URL。"""
    value = str(base_url or "").rstrip("/")
    try:
        parsed = httpx.URL(value)
    except Exception as exc:
        raise WpsFixedHostRequired(f"WPS base URL 无效：{base_url!r}") from exc
    if parsed.scheme != "https" or parsed.host != OFFICIAL_HOST:
        raise WpsFixedHostRequired(
            f"WPS 请求必须使用 {OFFICIAL_BASE_URL}（当前 {parsed.scheme}://{parsed.host}）"
        )
    return value


@dataclass
class WpsHttpClient:
    settings: Settings
    token_provider: TokenProvider | None = None
    transport: httpx.BaseTransport | None = None
    sign_enabled: bool = False
    access_key: str | None = None
    secret_key: str | None = None
    sleeper: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    backoff_base: float = 0.5
    max_backoff: float = 8.0
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _next_allowed: float = field(default=0.0, init=False, repr=False)
    _client: httpx.Client = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._client = httpx.Client(
            timeout=self.settings.wps_http_timeout,
            transport=self.transport,
            follow_redirects=False,
        )

    # ------------------------------------------------------------------ 公共
    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> WpsHttpClient:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def request_json(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
    ) -> dict[str, Any]:
        method = method.upper()
        base_url = validate_official_base_url(self.settings.wps_base_url)
        body_text = _dumps(json_body) if json_body is not None else None
        body_bytes = body_text.encode("utf-8") if body_text else b""
        query = ""
        if params:
            pairs = [(str(k), v) for k, v in params.items() if v is not None]
            query = urlencode(pairs, doseq=True)
        request_uri = path + (f"?{query}" if query else "")
        url = base_url + request_uri
        max_retries = max(0, int(self.settings.wps_max_retries))
        refreshed = False
        attempt = 0
        while True:
            self._throttle()
            token = self._current_token()
            headers = {
                "Accept": CONTENT_TYPE,
                "Content-Type": CONTENT_TYPE,
                "Authorization": f"Bearer {token}",
            }
            if self.sign_enabled:
                headers.update(
                    kso1_headers(
                        access_key=self.access_key or "",
                        secret_key=self.secret_key or "",
                        method=method,
                        request_uri=request_uri,
                        body=body_bytes,
                    )
                )
            try:
                response = self._client.request(
                    method,
                    url,
                    headers=headers,
                    content=body_bytes if body_text is not None else None,
                )
            except httpx.HTTPError as exc:
                if attempt < max_retries:
                    self.sleeper(self._backoff(attempt))
                    attempt += 1
                    continue
                raise WpsUpstreamError("WPS 请求网络失败，重试次数已用尽") from exc
            status = response.status_code
            logger.debug("WPS %s %s -> %s", method, path, status)
            if status == 401:
                if not refreshed:
                    refreshed = True
                    if self._refresh():
                        continue
                raise WpsAuthRequired()
            if status == 403:
                raise WpsForbidden()
            if status == 429 or 500 <= status < 600:
                if attempt < max_retries:
                    self.sleeper(self._retry_wait(response, attempt))
                    attempt += 1
                    continue
                if status == 429:
                    raise WpsRateLimited()
                raise WpsUpstreamError(f"WPS 服务错误（HTTP {status}），重试次数已用尽")
            if status >= 400:
                raise self._request_error(response, token)
            return self._parse_payload(response, token)
        raise AssertionError("unreachable")  # pragma: no cover

    # ------------------------------------------------------------------ 内部
    def _throttle(self) -> None:
        rate = float(self.settings.wps_rate_limit_per_second or 0)
        if rate <= 0:
            return
        interval = 1.0 / rate
        with self._lock:
            now = self.clock()
            wait = self._next_allowed - now
            if wait > 0:
                self.sleeper(wait)
                now = self.clock()
            self._next_allowed = now + interval

    def _backoff(self, attempt: int) -> float:
        return min(self.backoff_base * (2**attempt), self.max_backoff)

    def _retry_wait(self, response: httpx.Response, attempt: int) -> float:
        wait = self._backoff(attempt)
        header = (response.headers.get("retry-after") or "").strip()
        if header:
            try:
                seconds = float(header)
            except ValueError:
                seconds = -1
            if 0 <= seconds <= 30:
                wait = max(wait, seconds)
        return wait

    def _current_token(self) -> str:
        provider = self.token_provider
        if provider is None:
            provider = MissingTokenProvider()
        token = str(provider.get_token() or "").strip()
        if not token:
            raise WpsCredentialMissing("WPS 凭证为空，需要重新授权")
        return token

    def _refresh(self) -> bool:
        provider = self.token_provider
        if provider is None:
            return False
        try:
            refreshed = provider.refresh()
        except AppError:
            raise
        except Exception as exc:
            raise WpsAuthRequired("刷新 WPS token 失败，需要重新授权") from exc
        return bool(refreshed)

    def _request_error(self, response: httpx.Response, token: str) -> AppError:
        payload = _safe_json(response)
        upstream_code = payload.get("code") if isinstance(payload, dict) else None
        message = ""
        if isinstance(payload, dict):
            message = str(payload.get("msg") or payload.get("message") or "")[:300]
        message = self._redact(message, token)
        prefix = f"WPS 请求失败（HTTP {response.status_code}）"
        return WpsRequestFailed(f"{prefix}: {message}" if message else prefix, upstream_code=upstream_code)

    def _parse_payload(self, response: httpx.Response, token: str) -> dict[str, Any]:
        payload = _safe_json(response)
        if not isinstance(payload, dict):
            from backend.app.infra.wps.errors import WpsInvalidResponse

            raise WpsInvalidResponse("WPS 响应不是 JSON 对象")
        upstream_code = payload.get("code")
        if upstream_code not in (None, 0, "0", 200, "200"):
            message = self._redact(str(payload.get("msg") or payload.get("message") or "")[:300], token)
            raise WpsRequestFailed(
                f"WPS 接口返回错误 code={upstream_code}: {message}", upstream_code=upstream_code
            )
        return payload

    def _redact(self, text: str, token: str) -> str:
        value = str(text)
        for secret in (token, self.access_key or "", self.secret_key or ""):
            if secret:
                value = value.replace(secret, "***")
        return value


def _dumps(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _safe_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return json_loads(response.text, None)


__all__ = [
    "CONTENT_TYPE",
    "OFFICIAL_BASE_URL",
    "OFFICIAL_HOST",
    "WpsHttpClient",
    "kso1_headers",
    "kso1_signature",
    "validate_official_base_url",
]

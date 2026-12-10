"""WPS 凭证读取与 token 刷新：凭证只来自 OS keyring 或环境变量。

安全约束（硬性）：

- DB 只保存 ``credential_ref`` 不透明引用（``keyring:<service>/<username>`` 或
  ``env:<VAR>``），绝不保存 token / client_secret 明文；
- 令牌只在本进程内存与 OS 安全存储之间流转，不写日志、不进响应、不进测试快照；
- 读取失败抛稳定错误码，错误消息不包含任何令牌内容。
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from backend.app.api.envelope import json_loads
from backend.app.config import Settings
from backend.app.errors import Invalid
from backend.app.infra.wps.errors import WpsAuthRequired, WpsCredentialMissing

logger = logging.getLogger(__name__)

CREDENTIAL_REF_RE = re.compile(
    r"^(?:keyring:(?P<service>[A-Za-z0-9._-]{1,128})/(?P<username>[A-Za-z0-9._@-]{1,128})"
    r"|env:(?P<env>[A-Z][A-Z0-9_]{0,127}))$"
)

# 环境变量读取时的兜底变量名（只用于开发/受控 CI；正式运行请用 keyring 引用）。
DEFAULT_ACCESS_TOKEN_ENV = "ECOM_WPS_ACCESS_TOKEN"


def validate_credential_ref(ref: str | None) -> str | None:
    """校验并返回不透明引用；拒绝把看起来像令牌的东西当引用写入。"""
    if ref is None or str(ref).strip() == "":
        return None
    value = str(ref).strip()
    if len(value) > 300 or not CREDENTIAL_REF_RE.match(value):
        raise Invalid(
            "INVALID_CREDENTIAL_REF",
            "credential_ref 必须是不透明引用：keyring:<service>/<username> 或 env:<VAR>",
        )
    return value


def parse_credential_ref(ref: str) -> dict[str, str]:
    match = CREDENTIAL_REF_RE.match(str(ref or "").strip())
    if match is None:
        raise Invalid("INVALID_CREDENTIAL_REF", "credential_ref 格式无效")
    if match.group("service"):
        return {"kind": "keyring", "service": match.group("service"), "username": match.group("username")}
    return {"kind": "env", "env": match.group("env")}


def _decode_secret(raw: str | None) -> dict[str, Any]:
    """keyring/env 中既可存 JSON 对象，也可只存一个 access token 字符串。"""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {"access_token": str(raw)}
    if isinstance(parsed, dict):
        return dict(parsed)
    if isinstance(parsed, str):
        return {"access_token": parsed}
    return {}


def _encode_secret(secret: dict[str, Any]) -> str:
    return json.dumps(secret, ensure_ascii=False, separators=(",", ":"))


class SecretStore(Protocol):
    def read(self, ref: str) -> dict[str, Any]: ...

    def write(self, ref: str, secret: dict[str, Any]) -> None: ...


@dataclass
class EnvSecretStore:
    """环境变量凭证：仅用于开发/受控 CI；进程退出即失效，不落盘。"""

    environ: dict[str, str] = field(default_factory=lambda: os.environ)

    def read(self, ref: str) -> dict[str, Any]:
        parsed = parse_credential_ref(ref)
        if parsed["kind"] != "env":
            raise Invalid("INVALID_CREDENTIAL_REF", "环境变量凭证引用格式无效")
        value = self.environ.get(parsed["env"], "")
        if not value and parsed["env"] == DEFAULT_ACCESS_TOKEN_ENV:
            value = self.environ.get(DEFAULT_ACCESS_TOKEN_ENV, "")
        return _decode_secret(value) if value else {}

    def write(self, ref: str, secret: dict[str, Any]) -> None:
        parsed = parse_credential_ref(ref)
        if parsed["kind"] != "env":
            raise Invalid("INVALID_CREDENTIAL_REF", "环境变量凭证引用格式无效")
        self.environ[parsed["env"]] = _encode_secret(secret)


@dataclass
class KeyringSecretStore:
    """OS 安全存储（Windows Credential Manager 等），正式运行使用。"""

    def read(self, ref: str) -> dict[str, Any]:
        parsed = parse_credential_ref(ref)
        if parsed["kind"] != "keyring":
            raise Invalid("INVALID_CREDENTIAL_REF", "keyring 凭证引用格式无效")
        import keyring

        try:
            value = keyring.get_password(parsed["service"], parsed["username"])
        except Exception as exc:
            raise WpsCredentialMissing(
                "无法读取 OS 安全存储中的 WPS 凭证，请确认 keyring 可用后重新授权"
            ) from exc
        return _decode_secret(value)

    def write(self, ref: str, secret: dict[str, Any]) -> None:
        parsed = parse_credential_ref(ref)
        if parsed["kind"] != "keyring":
            raise Invalid("INVALID_CREDENTIAL_REF", "keyring 凭证引用格式无效")
        import keyring

        try:
            keyring.set_password(parsed["service"], parsed["username"], _encode_secret(secret))
        except Exception as exc:
            raise WpsCredentialMissing("无法写入 OS 安全存储中的 WPS 凭证") from exc


@dataclass
class MemorySecretStore:
    """测试专用内存凭证存储；不写磁盘。"""

    secrets: dict[str, dict[str, Any]] = field(default_factory=dict)

    def read(self, ref: str) -> dict[str, Any]:
        return dict(self.secrets.get(ref, {}))

    def write(self, ref: str, secret: dict[str, Any]) -> None:
        self.secrets[ref] = dict(secret)


def secret_store_for(ref: str) -> SecretStore:
    parsed = parse_credential_ref(ref)
    if parsed["kind"] == "keyring":
        return KeyringSecretStore()
    return EnvSecretStore()


class TokenProvider(Protocol):
    def get_token(self) -> str: ...

    def refresh(self) -> str | None: ...


@dataclass
class StaticTokenProvider:
    """测试/受控开发用固定 token provider；正式同步不使用。"""

    token: str
    refresh_tokens: list[str] = field(default_factory=list)
    refresh_calls: int = 0

    def get_token(self) -> str:
        return self.token

    def refresh(self) -> str | None:
        self.refresh_calls += 1
        if not self.refresh_tokens:
            return None
        self.token = self.refresh_tokens.pop(0)
        return self.token


class MissingTokenProvider:
    """未配置 credential_ref 时的占位 provider：调用即要求重新授权。"""

    def get_token(self) -> str:
        raise WpsCredentialMissing()

    def refresh(self) -> str | None:
        raise WpsCredentialMissing()


def _fixed_host_ok(url: str) -> bool:
    try:
        parsed = httpx.URL(url)
    except Exception:
        return False
    return parsed.scheme == "https" and parsed.host == "openapi.wps.cn"


@dataclass
class SecretTokenProvider:
    """从 keyring/环境变量读取 token；401 时用 refresh_token 走官方 token 端点刷新。

    令牌刷新实现基于官方 OAuth 令牌端点 ``/oauth2/token``（client_credentials 同一端点，
    user 授权使用 ``grant_type=refresh_token``）；真实 WPS 账号授权不可得时该路径无法实测，
    详见 docs/wps-probe.md。刷新失败必须进入 reauth_required，不得绕过。
    """

    ref: str
    settings: Settings
    store: SecretStore | None = None
    http_client: httpx.Client | None = None
    clock: Callable[[], float] = time.time

    def _store(self) -> SecretStore:
        if self.store is None:
            self.store = secret_store_for(self.ref)
        return self.store

    def get_token(self) -> str:
        secret = self._store().read(self.ref)
        token = str(secret.get("access_token") or "").strip()
        expires_at = secret.get("expires_at")
        if token and not _expired(expires_at, self.clock()):
            return token
        if secret.get("refresh_token"):
            refreshed = self.refresh()
            if refreshed:
                return refreshed
        raise WpsAuthRequired("WPS access_token 缺失或已过期，且无法刷新，需要重新授权")

    def refresh(self) -> str | None:
        secret = self._store().read(self.ref)
        refresh_token = str(secret.get("refresh_token") or "").strip()
        if not refresh_token:
            raise WpsAuthRequired("WPS 凭证中没有 refresh_token，需要用户重新授权")
        if not self.settings.wps_client_id or not self.settings.wps_client_secret:
            raise WpsAuthRequired(
                "缺少 WPS 应用 client_id/client_secret，无法刷新 token；需要配置应用凭证并重新授权"
            )
        token_url = f"{self.settings.wps_base_url.rstrip('/')}/oauth2/token"
        if not _fixed_host_ok(token_url):
            raise WpsAuthRequired("WPS token 端点必须是固定官方地址 https://openapi.wps.cn")
        data = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": self.settings.wps_client_id,
            "client_secret": self.settings.wps_client_secret,
        }
        client = self.http_client or httpx.Client(timeout=self.settings.wps_http_timeout, follow_redirects=False)
        close_client = self.http_client is None
        try:
            response = client.post(token_url, data=data)
        except httpx.HTTPError as exc:
            raise WpsAuthRequired("刷新 WPS token 时网络失败，需要重新授权") from exc
        finally:
            if close_client:
                client.close()
        if response.status_code != 200:
            raise WpsAuthRequired(f"刷新 WPS token 失败（HTTP {response.status_code}），需要重新授权")
        payload = json_loads(response.text, {}) or {}
        new_access = str(payload.get("access_token") or "").strip()
        if not new_access:
            raise WpsAuthRequired("WPS 刷新响应缺少 access_token，需要重新授权")
        updated = dict(secret)
        updated["access_token"] = new_access
        rotated = str(payload.get("refresh_token") or "").strip()
        if rotated:
            updated["refresh_token"] = rotated  # refresh_token 一次性轮换
        expires_in = payload.get("expires_in")
        if isinstance(expires_in, (int, float)) and expires_in > 0:
            updated["expires_at"] = self.clock() + float(expires_in) - 30
        updated["token_type"] = payload.get("token_type") or "bearer"
        self._store().write(self.ref, updated)
        logger.info("WPS token 已刷新并写回安全存储（不含令牌内容）")
        return new_access


def _expired(expires_at: Any, now: float) -> bool:
    try:
        return float(expires_at) <= now
    except (TypeError, ValueError):
        return False


def redact(text: str, *secrets: str) -> str:
    """从错误/日志文本中移除已知令牌值（防御性，正常路径也不记录令牌）。"""
    value = str(text)
    for secret in secrets:
        if secret:
            value = value.replace(secret, "***")
    return value


__all__ = [
    "CREDENTIAL_REF_RE",
    "DEFAULT_ACCESS_TOKEN_ENV",
    "EnvSecretStore",
    "KeyringSecretStore",
    "MemorySecretStore",
    "MissingTokenProvider",
    "SecretStore",
    "SecretTokenProvider",
    "StaticTokenProvider",
    "TokenProvider",
    "parse_credential_ref",
    "redact",
    "secret_store_for",
    "validate_credential_ref",
]

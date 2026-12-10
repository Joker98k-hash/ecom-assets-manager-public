"""按数据源配置构建适配器（真实 HTTP 客户端；测试可注入 transport/token provider）。"""

from __future__ import annotations

from collections.abc import Sequence

import httpx

from backend.app.config import Settings
from backend.app.infra.wps.adapters import (
    MockAdapter,
    WpsAirSheetAdapter,
    WpsDbSheetAdapter,
    WpsSheetAdapter,
)
from backend.app.infra.wps.client import WpsHttpClient
from backend.app.infra.wps.credentials import MissingTokenProvider, SecretTokenProvider, TokenProvider
from backend.app.infra.wps.errors import WpsUnsupportedProvider
from backend.app.infra.wps.models import (
    PROVIDER_AIRSHEET,
    PROVIDER_DBSHEET,
    PROVIDER_SHEET,
    MappingRule,
    SourceAdapter,
    SourceConfig,
)


def build_adapter(
    source: object,
    settings: Settings,
    *,
    mappings: Sequence[MappingRule] | None = None,
    transport: httpx.BaseTransport | None = None,
    token_provider: TokenProvider | None = None,
) -> SourceAdapter:
    """构建来源适配器。

    - ``source`` 可为 ORM ``DataSource`` 或已解析的 ``SourceConfig``；
    - ``transport`` 仅用于测试注入 ``httpx.MockTransport``，不改变真实请求语义；
    - ``token_provider`` 仅用于测试/受控环境；默认从 credential_ref 读取 keyring/环境变量。
    """
    config = source if isinstance(source, SourceConfig) else SourceConfig.from_source(source)
    if mappings is not None:
        config = config.with_mappings(mappings)
    if token_provider is None:
        if config.credential_ref:
            token_provider = SecretTokenProvider(config.credential_ref, settings)
        else:
            token_provider = MissingTokenProvider()
    sign_enabled = config.bool_value("kso1_sign", False)
    client = WpsHttpClient(
        settings=settings,
        token_provider=token_provider,
        transport=transport,
        sign_enabled=sign_enabled,
        access_key=settings.wps_client_id,
        secret_key=settings.wps_client_secret,
    )
    if config.provider == PROVIDER_SHEET:
        return WpsSheetAdapter(config, client)
    if config.provider == PROVIDER_DBSHEET:
        return WpsDbSheetAdapter(config, client)
    if config.provider == PROVIDER_AIRSHEET:
        return WpsAirSheetAdapter(config, client)
    raise WpsUnsupportedProvider(config.provider or "<empty>")


__all__ = ["MockAdapter", "build_adapter"]

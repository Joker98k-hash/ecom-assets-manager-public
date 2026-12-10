"""WPS 适配器/HTTP 客户端单元测试（真实实现 + httpx.MockTransport 模拟官方响应）。

覆盖：KSO-1 官方签名示例、固定 host/TLS、普通表分块与空行、行数上限、
表头结构变化、多维表 page_token 分页与重复 token、429/5xx 有界重试、
401 刷新/重新授权、403 不绕过、分页中断、凭证不泄漏、智能表格骨架与 Mock 标识。

注意：这些测试全部使用 MockTransport，只能证明适配逻辑；真实 WPS 授权验收
仍为 blocked（见 docs/wps-probe.md），Mock 成功不能记为 T16/T17/T18/T24 通过。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable

import httpx
import pytest

from backend.app.config import Settings
from backend.app.errors import Invalid
from backend.app.infra.wps.adapters import (
    MockAdapter,
    WpsAirSheetAdapter,
    WpsDbSheetAdapter,
    WpsSheetAdapter,
)
from backend.app.infra.wps.client import (
    WpsHttpClient,
    kso1_headers,
    kso1_signature,
    validate_official_base_url,
)
from backend.app.infra.wps.credentials import (
    EnvSecretStore,
    MemorySecretStore,
    SecretTokenProvider,
    StaticTokenProvider,
    validate_credential_ref,
)
from backend.app.infra.wps.errors import (
    WpsAirSheetUnavailable,
    WpsAuthRequired,
    WpsDuplicatePageToken,
    WpsFieldStructureChanged,
    WpsFixedHostRequired,
    WpsForbidden,
    WpsRateLimited,
    WpsRowLimitExceeded,
    WpsUpstreamError,
)
from backend.app.infra.wps.models import MappingRule, SourceConfig, SourcePage


def make_settings(**overrides) -> Settings:
    values = {
        "test_mode": True,
        "wps_rate_limit_per_second": 10_000.0,
        "wps_http_timeout": 5.0,
        "wps_max_retries": 3,
    }
    values.update(overrides)
    return Settings(**values)


class FakeClock:
    def __init__(self) -> None:
        self.value = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.value += seconds


def json_response(payload: dict, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload)


def make_client(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    settings: Settings | None = None,
    token: str = "token-old",
    refresh_tokens: list[str] | None = None,
    clock: FakeClock | None = None,
    backoff: float = 0.01,
) -> tuple[WpsHttpClient, StaticTokenProvider, FakeClock]:
    clock = clock or FakeClock()
    provider = StaticTokenProvider(token, refresh_tokens=list(refresh_tokens or []))
    client = WpsHttpClient(
        settings=settings or make_settings(),
        token_provider=provider,
        transport=httpx.MockTransport(handler),
        sleeper=clock.sleep,
        clock=clock.now,
        backoff_base=backoff,
    )
    return client, provider, clock


def sheet_config(
    *,
    mappings: list[MappingRule],
    header_row: int = 0,
    chunk_rows: int = 500,
    max_rows: int = 10000,
) -> SourceConfig:
    return SourceConfig(
        provider="wps_sheet",
        file_ref="file-1",
        sheet_ref="Sheet1",
        config={"header_row": header_row, "chunk_rows": chunk_rows, "max_rows": max_rows},
        mappings=tuple(mappings),
    )


def default_sheet_mappings() -> list[MappingRule]:
    return [
        MappingRule("品类", "category"),
        MappingRule("产品名称", "product_name"),
        MappingRule("SKU", "sku_code"),
    ]


class SheetServer:
    """模拟传统表格官方响应：worksheets + range_data（逐单元格返回）。"""

    def __init__(
        self,
        rows: list[list[str]],
        *,
        fail_after: int | None = None,
        rate_limit_first: int = 0,
        token: str = "token-old",
    ) -> None:
        self.rows = rows
        self.fail_after = fail_after
        self.rate_limit_first = rate_limit_first
        self.token = token
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if len(self.requests) <= self.rate_limit_first:
            return json_response({"code": 429000001, "msg": "请求频率超限"}, status=429)
        if self.fail_after is not None and len(self.requests) > self.fail_after:
            return json_response({"code": 500000004, "msg": "服务内部错误"}, status=500)
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return json_response({"code": 401000001, "msg": "access_token 无效"}, status=401)
        path = request.url.path
        if path.endswith("/worksheets"):
            max_columns = max((len(row) for row in self.rows), default=1)
            return json_response(
                {
                    "code": 0,
                    "msg": "success",
                    "data": {
                        "sheets": [
                            {
                                "id": 1,
                                "name": "Sheet1",
                                "max_row": len(self.rows),
                                "max_column": max_columns,
                            }
                        ]
                    },
                }
            )
        if path.endswith("/range_data"):
            params = request.url.params
            row_from = int(params["row_from"])
            row_to = int(params["row_to"])
            col_from = int(params["col_from"])
            col_to = int(params["col_to"])
            cells = []
            for row_index in range(max(0, row_from), min(row_to, len(self.rows) - 1) + 1):
                for col_index in range(col_from, col_to + 1):
                    if row_index >= len(self.rows) or col_index >= len(self.rows[row_index]):
                        continue
                    cells.append(
                        {
                            "cell_text": self.rows[row_index][col_index],
                            "row_from": row_index,
                            "col_from": col_index,
                        }
                    )
            return json_response({"code": 0, "msg": "success", "data": {"range_data": cells}})
        return json_response({"code": 400000003, "msg": "unexpected path"}, status=400)


# ---------------------------------------------------------------------------
# KSO-1 与安全边界
# ---------------------------------------------------------------------------


def test_kso1_signature_matches_official_examples() -> None:
    """官方文档两段示例向量的签名值必须完全一致（真实算法，不猜测）。"""
    signature1 = kso1_signature(
        "AK123456",
        "sk098765",
        "GET",
        "/v7/test?key=value",
        "application/json",
        "Mon, 02 Jan 2006 15:04:05 GMT",
        b"",
    )
    assert signature1 == "ce8df66877175e5198c8ea1362ffddf82e4941c6f25a4ca205a1ad09d0faaf03"

    body = b'{"key": "value"}'
    headers = kso1_headers(
        access_key="AK123456",
        secret_key="sk098765",
        method="POST",
        request_uri="/v7/test/body",
        body=body,
        kso_date="Mon, 02 Jan 2006 15:04:05 GMT",
    )
    assert headers["X-Kso-Authorization"] == (
        "KSO-1 AK123456:c46e6c988130818ecba2484d51ac685948fbbef6814602c7874d6bfc41dc17b3"
    )
    assert headers["X-Kso-Date"] == "Mon, 02 Jan 2006 15:04:05 GMT"


@pytest.mark.parametrize(
    "url",
    [
        "http://openapi.wps.cn",
        "https://openapi.wps.cn.evil.example",
        "https://evil.example",
        "https://127.0.0.1:8443",
    ],
)
def test_fixed_official_host_and_tls_required(url: str) -> None:
    with pytest.raises(WpsFixedHostRequired):
        validate_official_base_url(url)


def test_client_never_sends_credentials_to_non_official_host() -> None:
    settings = make_settings(wps_base_url="https://evil.example")
    client, _provider, _clock = make_client(
        lambda request: json_response({"code": 0, "data": {}}), settings=settings
    )
    with pytest.raises(WpsFixedHostRequired):
        client.request_json("GET", "/v7/sheets/x/worksheets")


def test_credential_ref_must_be_opaque() -> None:
    assert validate_credential_ref("keyring:ecom-assets/wps-oauth") == "keyring:ecom-assets/wps-oauth"
    assert validate_credential_ref("env:ECOM_WPS_ACCESS_TOKEN") == "env:ECOM_WPS_ACCESS_TOKEN"
    assert validate_credential_ref(None) is None
    for bad in ("Bearer abcdef", "eyJhbGciOiJIUzI1NiJ9.payload.sig", "plain-token-123456"):
        with pytest.raises(Invalid):
            validate_credential_ref(bad)


def test_token_not_in_logs(monkeypatch: pytest.MonkeyPatch, caplog: pytest.CaptureFixture[str]) -> None:
    secret = "wps-secret-token-9f8e7d6c"
    settings = make_settings()
    provider = StaticTokenProvider(secret)
    client = WpsHttpClient(
        settings=settings,
        token_provider=provider,
        transport=httpx.MockTransport(lambda request: json_response({"code": 0, "data": {"ok": 1}})),
        sleeper=FakeClock().sleep,
    )
    caplog.set_level(logging.DEBUG)
    client.request_json("GET", "/v7/sheets/file/worksheets")
    assert secret not in caplog.text
    client.close()


# ---------------------------------------------------------------------------
# 普通表格
# ---------------------------------------------------------------------------


def test_sheet_chunked_read_continues_past_blank_rows_and_keeps_leading_zeros() -> None:
    rows = [
        ["品类", "产品名称", "SKU"],
        ["A", "产品一", "001"],
        ["", "", ""],
        ["B", "产品二", "002"],
        ["C", "产品三", "003"],
    ]
    server = SheetServer(rows)
    client, _provider, _clock = make_client(server)
    adapter = WpsSheetAdapter(
        sheet_config(mappings=default_sheet_mappings(), chunk_rows=2),
        client,
    )
    collected = list(adapter.read_pages())
    records = [row for page in collected for row in page.rows]
    assert [row.values["SKU"] for row in records] == ["001", "002", "003"]
    assert [row.row_no for row in records] == [2, 4, 5]
    assert records[0].values["产品名称"] == "产品一"
    # 分块读取：2 行/块，5 行工作表 => 多于一次 range_data 请求
    range_requests = [request for request in server.requests if request.url.path.endswith("/range_data")]
    assert len(range_requests) >= 3
    data_requests = [request for request in range_requests if request.url.params["row_from"] != "0"]
    first = data_requests[0]
    assert first.url.params["row_from"] == "1"
    assert first.url.params["row_to"] == "2"
    assert first.url.params["col_from"] == "0"
    assert first.url.params["col_to"] == "2"


def test_sheet_header_row_config_and_schema() -> None:
    rows = [
        ["标题行（忽略）", "", ""],
        ["品类", "产品名称", "SKU"],
        ["A", "产品一", "0001"],
    ]
    server = SheetServer(rows)
    client, _provider, _clock = make_client(server)
    adapter = WpsSheetAdapter(
        sheet_config(mappings=default_sheet_mappings(), header_row=1, chunk_rows=10),
        client,
    )
    schema = adapter.discover_schema()
    assert [field.ref for field in schema.fields] == ["品类", "产品名称", "SKU"]
    records = [row for page in adapter.read_pages() for row in page.rows]
    assert len(records) == 1
    assert records[0].values["SKU"] == "0001"


def test_sheet_mapped_header_missing_is_structure_change() -> None:
    server = SheetServer([["品类", "SKU"], ["A", "001"]])
    client, _provider, _clock = make_client(server)
    adapter = WpsSheetAdapter(
        sheet_config(
            mappings=[
                MappingRule("品类", "category"),
                MappingRule("产品名称", "product_name"),
                MappingRule("SKU", "sku_code"),
            ]
        ),
        client,
    )
    with pytest.raises(WpsFieldStructureChanged):
        list(adapter.read_pages())


def test_sheet_row_limit_exceeded_refuses_incomplete_snapshot() -> None:
    rows = [["品类", "产品名称", "SKU"]] + [
        ["A", f"产品{i}", f"{i:03d}"] for i in range(1, 8)
    ]
    server = SheetServer(rows)
    client, _provider, _clock = make_client(server)
    adapter = WpsSheetAdapter(sheet_config(mappings=default_sheet_mappings(), max_rows=3), client)
    with pytest.raises(WpsRowLimitExceeded):
        list(adapter.read_pages())


def test_sheet_test_connection_reports_fields_and_sample() -> None:
    server = SheetServer([["品类", "产品名称", "SKU"], ["A", "产品一", "001"]])
    client, _provider, _clock = make_client(server)
    result = WpsSheetAdapter(sheet_config(mappings=default_sheet_mappings()), client).test_connection()
    assert result.ok is True
    assert result.connection_status == "ready"
    assert result.sample_rows == 1
    assert result.schema is not None and len(result.schema.fields) == 3


# ---------------------------------------------------------------------------
# 多维表格
# ---------------------------------------------------------------------------


def db_schema_payload(fields: list[dict] | None = None) -> dict:
    fields = fields or [
        {"id": "B", "name": "名称", "type": "MultiLineText"},
        {"id": "C", "name": "SKU", "type": "SingleLineText"},
        {"id": "D", "name": "品类", "type": "SingleLineText"},
    ]
    return {
        "code": 0,
        "msg": "success",
        "data": {
            "sheets": [
                {
                    "id": 3,
                    "name": "数据表",
                    "sheet_type": "xlEtDataBaseSheet",
                    "records_count": 3,
                    "views": [{"id": "B", "name": "表格视图", "type": "Grid"}],
                    "fields": fields,
                }
            ]
        },
    }


class DbSheetServer:
    def __init__(self, pages: list[dict], *, schema: dict | None = None, token: str = "token-old") -> None:
        self.pages = pages
        self.schema = schema or db_schema_payload()
        self.token = token
        self.requests: list[httpx.Request] = []
        self.bodies: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return json_response({"code": 401000001, "msg": "access_token 无效"}, status=401)
        if request.url.path.endswith("/schema"):
            return json_response(self.schema)
        if request.url.path.endswith("/records"):
            body = json.loads(request.content.decode("utf-8"))
            self.bodies.append(body)
            index = len(self.bodies) - 1
            payload = self.pages[min(index, len(self.pages) - 1)]
            return json_response({"code": 0, "msg": "success", "data": payload})
        return json_response({"code": 400000003, "msg": "unexpected path"}, status=400)


def db_config(*, mappings: list[MappingRule] | None = None, max_records: int = 20000) -> SourceConfig:
    return SourceConfig(
        provider="wps_dbsheet",
        file_ref="dbfile-1",
        sheet_ref="3",
        config={"page_size": 2, "max_records": max_records},
        mappings=tuple(
            mappings
            or [
                MappingRule("B", "product_name"),
                MappingRule("C", "sku_code"),
                MappingRule("D", "category"),
            ]
        ),
    )


def db_page(records: list[dict], page_token: str = "") -> dict:
    return {"records": records, "page_token": page_token}


def db_record(record_id: str, fields: dict) -> dict:
    return {"id": record_id, "fields": json.dumps(fields, ensure_ascii=False)}


def test_db_sheet_page_token_pagination_and_record_ids() -> None:
    server = DbSheetServer(
        [
            db_page(
                [
                    db_record("rec1", {"B": "产品一", "C": "001", "D": "品类A"}),
                    db_record("rec2", {"B": "产品二", "C": "002", "D": "品类A"}),
                ],
                page_token="t2",
            ),
            db_page(
                [db_record("rec3", {"B": "产品三", "C": "003", "D": "品类B"})],
                page_token="",
            ),
        ]
    )
    client, _provider, _clock = make_client(server)
    adapter = WpsDbSheetAdapter(db_config(), client)
    schema = adapter.discover_schema()
    assert [field.ref for field in schema.fields] == ["B", "C", "D"]
    pages = list(adapter.read_pages())
    records = [row for page in pages for row in page.rows]
    assert [row.anchor for row in records] == ["rec1", "rec2", "rec3"]
    assert [row.values["C"] for row in records] == ["001", "002", "003"]
    assert records[2].values["D"] == "品类B"
    # 第一页无 page_token，第二页必须带上游标
    assert "page_token" not in server.bodies[0]
    assert server.bodies[1]["page_token"] == "t2"
    assert server.bodies[0]["prefer_id"] is True


def test_db_sheet_duplicate_page_token_detected() -> None:
    server = DbSheetServer(
        [
            db_page([db_record("rec1", {"B": "产品一", "C": "001", "D": "A"})], page_token="same"),
            db_page([db_record("rec2", {"B": "产品二", "C": "002", "D": "A"})], page_token="same"),
        ]
    )
    client, _provider, _clock = make_client(server)
    adapter = WpsDbSheetAdapter(db_config(), client)
    with pytest.raises(WpsDuplicatePageToken):
        list(adapter.read_pages())


def test_db_sheet_missing_field_id_raises_structure_change() -> None:
    schema = db_schema_payload(fields=[{"id": "B", "name": "名称", "type": "MultiLineText"}])
    server = DbSheetServer([db_page([])], schema=schema)
    client, _provider, _clock = make_client(server)
    adapter = WpsDbSheetAdapter(db_config(), client)
    with pytest.raises(WpsFieldStructureChanged):
        list(adapter.read_pages())


def test_db_sheet_page_interruption_raises() -> None:
    class FailingServer(DbSheetServer):
        def __call__(self, request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if request.url.path.endswith("/schema"):
                return json_response(self.schema)
            if request.url.path.endswith("/records"):
                self.bodies.append(json.loads(request.content.decode("utf-8")))
                if len(self.bodies) == 1:
                    return json_response(
                        {
                            "code": 0,
                            "msg": "success",
                            "data": db_page(
                                [db_record("rec1", {"B": "产品一", "C": "001", "D": "A"})],
                                page_token="t2",
                            ),
                        }
                    )
                return json_response({"code": 500000004, "msg": "服务内部错误"}, status=500)
            return json_response({"code": 400000003, "msg": "unexpected path"}, status=400)

    server = FailingServer([])
    client, _provider, _clock = make_client(server)
    adapter = WpsDbSheetAdapter(db_config(), client)
    with pytest.raises(WpsUpstreamError):
        list(adapter.read_pages())


# ---------------------------------------------------------------------------
# 重试 / 授权
# ---------------------------------------------------------------------------


def test_429_is_retried_with_exponential_backoff_then_succeeds() -> None:
    clock = FakeClock()

    def handler(request: httpx.Request) -> httpx.Response:
        handler.calls += 1  # type: ignore[attr-defined]
        if handler.calls <= 3:  # type: ignore[attr-defined]
            return json_response({"code": 429000001, "msg": "请求频率超限"}, status=429)
        return json_response({"code": 0, "data": {"ok": 1}})

    handler.calls = 0  # type: ignore[attr-defined]
    client, _provider, _clock = make_client(handler, clock=clock, backoff=0.5)
    payload = client.request_json("GET", "/v7/sheets/file/worksheets")
    assert payload["data"] == {"ok": 1}
    assert handler.calls == 4  # type: ignore[attr-defined]
    backoff_sleeps = [value for value in clock.sleeps if value >= 0.4]
    assert len(backoff_sleeps) == 3
    assert backoff_sleeps == sorted(backoff_sleeps)


def test_429_exhausted_raises_rate_limited() -> None:
    client, _provider, _clock = make_client(
        lambda request: json_response({"code": 429000001, "msg": "限流"}, status=429)
    )
    with pytest.raises(WpsRateLimited):
        client.request_json("GET", "/v7/sheets/file/worksheets")


def test_5xx_exhausted_raises_upstream_error() -> None:
    client, _provider, _clock = make_client(
        lambda request: json_response({"code": 500000004, "msg": "错误"}, status=500)
    )
    with pytest.raises(WpsUpstreamError):
        client.request_json("GET", "/v7/sheets/file/worksheets")


def test_network_interruption_retried_bounded() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        raise httpx.ConnectError("connection reset", request=request)

    client, _provider, _clock = make_client(handler)
    with pytest.raises(WpsUpstreamError):
        client.request_json("GET", "/v7/sheets/file/worksheets")
    assert calls["count"] == 4


def test_403_is_not_retried_or_bypassed() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return json_response({"code": 403000001, "msg": "权限不足"}, status=403)

    client, _provider, _clock = make_client(handler)
    with pytest.raises(WpsForbidden):
        client.request_json("GET", "/v7/sheets/file/worksheets")
    assert calls["count"] == 1


def test_401_refresh_success_retries_with_new_token() -> None:
    auth_headers: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        auth_headers.append(request.headers["authorization"])
        if request.headers["authorization"] != "Bearer token-new":
            return json_response({"code": 401000001, "msg": "过期"}, status=401)
        return json_response({"code": 0, "data": {"ok": 1}})

    client, provider, _clock = make_client(handler, token="token-old", refresh_tokens=["token-new"])
    payload = client.request_json("GET", "/v7/sheets/file/worksheets")
    assert payload["data"] == {"ok": 1}
    assert provider.refresh_calls == 1
    assert auth_headers == ["Bearer token-old", "Bearer token-new"]


def test_401_refresh_failure_requires_reauth_and_does_not_retry_forever() -> None:
    calls = {"count": 0}
    secret = "expired-token-abc"

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return json_response({"code": 401000001, "msg": "access_token 无效"}, status=401)

    client, _provider, _clock = make_client(handler, token=secret)
    with pytest.raises(WpsAuthRequired) as excinfo:
        client.request_json("GET", "/v7/sheets/file/worksheets")
    assert calls["count"] == 1
    assert secret not in str(excinfo.value)
    assert secret not in repr(excinfo.value.details)


def test_secret_token_provider_refresh_rotates_token_and_never_logs_it(
    caplog: pytest.CaptureFixture[str],
) -> None:
    ref = "keyring:ecom-assets/wps-oauth"
    store = MemorySecretStore(
        secrets={ref: {"access_token": "", "refresh_token": "rt-old", "expires_at": 0}}
    )
    token_calls: list[dict] = []

    def token_handler(request: httpx.Request) -> httpx.Response:
        token_calls.append(dict(httpx.QueryParams(request.content.decode("utf-8"))))
        return json_response(
            {"access_token": "fresh-access-token", "refresh_token": "rt-new", "expires_in": 7200}
        )

    settings = make_settings(wps_client_id="appid-1", wps_client_secret="appsecret-1")
    provider = SecretTokenProvider(
        ref,
        settings,
        store=store,
        http_client=httpx.Client(transport=httpx.MockTransport(token_handler)),
        clock=lambda: 1000.0,
    )
    caplog.set_level(logging.DEBUG)
    token = provider.get_token()
    assert token == "fresh-access-token"
    assert token_calls and token_calls[0]["grant_type"] == "refresh_token"
    assert token_calls[0]["refresh_token"] == "rt-old"
    assert store.secrets[ref]["refresh_token"] == "rt-new"  # 一次性轮换已保存
    # 第二次用缓存 access token，不再打 token 端点
    assert provider.get_token() == "fresh-access-token"
    assert len(token_calls) == 1
    assert "fresh-access-token" not in caplog.text
    assert "rt-old" not in caplog.text


def test_secret_token_provider_missing_client_credentials_requires_reauth() -> None:
    ref = "keyring:ecom-assets/wps-oauth"
    store = MemorySecretStore(secrets={ref: {"refresh_token": "rt-only"}})
    provider = SecretTokenProvider(ref, make_settings(), store=store)
    with pytest.raises(WpsAuthRequired):
        provider.get_token()


def test_env_secret_store_reads_and_writes_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ECOM_WPS_ACCESS_TOKEN", "env-access-token")
    store = EnvSecretStore()
    assert store.read("env:ECOM_WPS_ACCESS_TOKEN")["access_token"] == "env-access-token"
    store.write("env:ECOM_WPS_ACCESS_TOKEN", {"access_token": "rotated", "refresh_token": "rt"})
    assert store.read("env:ECOM_WPS_ACCESS_TOKEN")["refresh_token"] == "rt"


# ---------------------------------------------------------------------------
# 智能表格骨架 / Mock 标识
# ---------------------------------------------------------------------------


def test_airsheet_adapter_is_explicit_skeleton() -> None:
    adapter = WpsAirSheetAdapter(
        SourceConfig(provider="wps_airsheet", file_ref="f", sheet_ref="s")
    )
    assert adapter.is_mock is False
    with pytest.raises(WpsAirSheetUnavailable):
        adapter.test_connection()
    with pytest.raises(WpsAirSheetUnavailable):
        adapter.discover_schema()
    with pytest.raises(WpsAirSheetUnavailable):
        list(adapter.read_pages())


def test_mock_adapter_is_clearly_labeled() -> None:
    adapter = MockAdapter(pages=[SourcePage()])
    assert adapter.is_mock is True
    assert "仅测试" in adapter.display_name
    assert adapter.test_connection().ok is True

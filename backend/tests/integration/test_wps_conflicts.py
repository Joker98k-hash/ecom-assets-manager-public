"""A09 WPS 数据源集成测试：同步、三方差异、冲突、调度、凭证安全。

全部使用真实 FastAPI 应用 + 真实 SQLite（pytest tmp_path）+ 真实 WPS 适配器，
仅把 HTTP 层替换为 ``httpx.MockTransport`` 模拟官方分页/429/401/中断。

重要：MockTransport 只能证明适配/差异/调度逻辑；真实 WPS 授权仍缺失，
T16/T17/T18/T24 未通过（见 docs/wps-probe.md / TASKS.json）。
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from backend.app.config import Settings
from backend.app.db.migrate import run_migrations
from backend.app.db.models import (
    AuditLog,
    DataSource,
    ImportBatch,
    Job,
    Product,
    SourceRecord,
    SyncRun,
)
from backend.app.db.session import Database
from backend.app.domain.sources.diff import compare_field
from backend.app.domain.sources.schedule import compute_next_run_at
from backend.app.domain.sources.scheduler import enqueue_due_sources
from backend.app.main import create_app
from backend.app.worker.runner import Scheduler, run_pending_once

TEST_TOKEN = "test-owner-token-0123456789"
WPS_TOKEN = "wps-fake-access-token-4f3c2b1a"
SHEET_MAPPINGS = [
    {"external_field_ref": "品类", "target_field": "category", "update_policy": "sync"},
    {"external_field_ref": "产品名称", "target_field": "product_name", "update_policy": "sync"},
    {"external_field_ref": "SKU", "target_field": "sku_code", "update_policy": "sync"},
]
DB_MAPPINGS = [
    {"external_field_ref": "D", "target_field": "category", "update_policy": "sync"},
    {"external_field_ref": "B", "target_field": "product_name", "update_policy": "sync"},
    {"external_field_ref": "C", "target_field": "sku_code", "update_policy": "sync"},
]
UTC_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    value = Settings(
        data_dir=tmp_path / "data",
        test_mode=True,
        owner_token=TEST_TOKEN,
        runner_enabled=False,
        port=8765,
        log_level="WARNING",
        wps_rate_limit_per_second=10_000.0,
        wps_http_timeout=5.0,
        wps_max_retries=3,
    )
    value.ensure_dirs()
    run_migrations(value.db_path)
    return value


@pytest.fixture()
def database(settings: Settings):
    db = Database(settings.db_path)
    yield db
    db.dispose()


@pytest.fixture()
def app(settings: Settings):
    application = create_app(settings, migrate=False)
    yield application
    application.state.db.dispose()


@pytest.fixture()
def client(app, settings: Settings):
    with TestClient(app, raise_server_exceptions=False) as test_client:
        test_client.headers.update({"Authorization": f"Bearer {settings.owner_token}"})
        yield test_client


# ---------------------------------------------------------------------------
# MockTransport：官方响应形状
# ---------------------------------------------------------------------------


def json_response(payload: dict, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload)


DB_SCHEMA = {
    "code": 0,
    "msg": "success",
    "data": {
        "sheets": [
            {
                "id": 3,
                "name": "产品数据表",
                "sheet_type": "xlEtDataBaseSheet",
                "records_count": 3,
                "views": [{"id": "v1", "name": "表格视图", "type": "Grid"}],
                "fields": [
                    {"id": "B", "name": "产品名称", "type": "MultiLineText"},
                    {"id": "C", "name": "SKU", "type": "SingleLineText"},
                    {"id": "D", "name": "品类", "type": "SingleLineText"},
                ],
            }
        ]
    },
}


def db_page(records: list[dict], page_token: str = "") -> dict:
    return {"records": records, "page_token": page_token}


def db_record(record_id: str, fields: dict) -> dict:
    return {"id": record_id, "fields": json.dumps(fields, ensure_ascii=False)}


class WpsServer:
    """按官方响应结构模拟 WPS：普通表 worksheets/range_data、多维表 schema/records。"""

    def __init__(
        self,
        *,
        provider: str = "wps_sheet",
        sheet_rows: list[list[str]] | None = None,
        db_pages: list[dict] | None = None,
        db_schema: dict | None = None,
        token: str = WPS_TOKEN,
    ) -> None:
        self.provider = provider
        self.sheet_rows = sheet_rows or [["品类", "产品名称", "SKU"]]
        self.db_pages = db_pages or [db_page([])]
        self.db_schema = db_schema or DB_SCHEMA
        self.token = token
        self.requests: list[httpx.Request] = []
        self.auth_headers: list[str] = []
        self.record_bodies: list[dict] = []
        self.rate_limit_first = 0
        self.fail_records_after: int | None = None
        self.records_calls = 0
        self.clock = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.auth_headers.append(request.headers.get("authorization", ""))
        if len(self.requests) <= self.rate_limit_first:
            return json_response({"code": 429000001, "msg": "请求频率超限"}, status=429)
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return json_response({"code": 401000001, "msg": "access_token 无效或已过期"}, status=401)
        path = request.url.path
        if self.provider == "wps_sheet":
            return self._sheet(request, path)
        return self._dbsheet(request, path)

    # -- 普通表格 ---------------------------------------------------------
    def _sheet(self, request: httpx.Request, path: str) -> httpx.Response:
        if path.endswith("/worksheets"):
            max_columns = max((len(row) for row in self.sheet_rows), default=1)
            return json_response(
                {
                    "code": 0,
                    "msg": "success",
                    "data": {
                        "sheets": [
                            {
                                "id": 1,
                                "name": "Sheet1",
                                "max_row": len(self.sheet_rows),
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
            for row_index in range(max(0, row_from), min(row_to, len(self.sheet_rows) - 1) + 1):
                for col_index in range(col_from, col_to + 1):
                    if col_index >= len(self.sheet_rows[row_index]):
                        continue
                    cells.append(
                        {
                            "cell_text": self.sheet_rows[row_index][col_index],
                            "row_from": row_index,
                            "col_from": col_index,
                        }
                    )
            return json_response({"code": 0, "msg": "success", "data": {"range_data": cells}})
        return json_response({"code": 400000003, "msg": "unexpected path"}, status=400)

    # -- 多维表格 ---------------------------------------------------------
    def _dbsheet(self, request: httpx.Request, path: str) -> httpx.Response:
        if path.endswith("/schema"):
            return json_response(self.db_schema)
        if path.endswith("/records"):
            self.records_calls += 1
            body = json.loads(request.content.decode("utf-8"))
            self.record_bodies.append(body)
            if self.fail_records_after is not None and self.records_calls > self.fail_records_after:
                return json_response({"code": 500000004, "msg": "服务内部错误"}, status=500)
            token = body.get("page_token") or ""
            if token:
                index = next(
                    (
                        position + 1
                        for position, page in enumerate(self.db_pages)
                        if page.get("page_token") == token
                    ),
                    len(self.db_pages) - 1,
                )
            else:
                index = 0
            page = self.db_pages[min(index, len(self.db_pages) - 1)]
            return json_response({"code": 0, "msg": "success", "data": page})
        return json_response({"code": 400000003, "msg": "unexpected path"}, status=400)


class AdapterHarness:
    """monkeypatch infra.wps.build_adapter：真实适配器 + MockTransport + 环境变量凭证。"""

    def __init__(self, server: WpsServer) -> None:
        self.server = server
        self.calls = 0

    def __call__(self, source, settings, *, mappings=None, transport=None, token_provider=None):
        from backend.app.infra.wps.factory import build_adapter as real_build

        self.calls += 1
        return real_build(
            source,
            settings,
            mappings=mappings,
            transport=httpx.MockTransport(self.server),
            token_provider=token_provider,
        )


@pytest.fixture()
def install_wps(monkeypatch: pytest.MonkeyPatch):
    """安装 WPS MockTransport 并设置环境变量凭证；返回安装函数。"""

    def _install(server: WpsServer, *, env_token: str | None = None) -> AdapterHarness:
        harness = AdapterHarness(server)
        monkeypatch.setattr("backend.app.infra.wps.build_adapter", harness)
        monkeypatch.setenv("ECOM_WPS_ACCESS_TOKEN", server.token if env_token is None else env_token)
        return harness

    return _install


# ---------------------------------------------------------------------------
# 通用 helper
# ---------------------------------------------------------------------------


def assert_ok(response) -> dict:
    body = response.json()
    assert response.status_code < 300, (response.status_code, body)
    assert body.get("ok") is True, body
    return body["data"]


def assert_error(response, *, status: int, code: str) -> dict:
    body = response.json()
    assert response.status_code == status, (response.status_code, body)
    assert body.get("ok") is False, body
    assert body["error"]["code"] == code, body
    return body["error"]


def create_source(
    client: TestClient,
    *,
    provider: str = "wps_sheet",
    name: str = "WPS 产品来源",
    mappings: list[dict] | None = None,
    schedule: dict | None = None,
    config: dict | None = None,
    enabled: bool = True,
    credential_ref: str = "env:ECOM_WPS_ACCESS_TOKEN",
    file_ref: str = "file-1",
    sheet_ref: str | None = None,
) -> dict:
    payload = {
        "name": name,
        "provider": provider,
        "file_ref": file_ref,
        "sheet_ref": sheet_ref or ("Sheet1" if provider == "wps_sheet" else "3"),
        "view_ref": None,
        "credential_ref": credential_ref,
        "enabled": enabled,
        "config": config or {},
        "schedule": schedule or {"kind": "manual"},
        "mappings": mappings if mappings is not None else SHEET_MAPPINGS,
    }
    return assert_ok(client.post("/api/v1/sources", json=payload))


def start_and_run_sync(
    client: TestClient,
    database: Database,
    settings: Settings,
    source_id: str,
    *,
    mode: str = "apply",
) -> tuple[str, dict]:
    data = assert_ok(client.post(f"/api/v1/sources/{source_id}/sync", json={"mode": mode}))
    job_id = data["job_id"]
    processed = run_pending_once(database, settings, kinds={"sync"})
    assert processed == 1
    job = assert_ok(client.get(f"/api/v1/jobs/{job_id}"))
    return job_id, job


def load_products(database: Database) -> dict[str, dict]:
    with database.session() as session:
        return {
            product.sku_code: {
                "id": product.id,
                "product_name": product.product_name,
                "category_id": product.category_id,
                "spec": product.spec,
                "note": product.note,
                "revision": product.revision,
            }
            for product in session.execute(select(Product)).scalars().all()
        }


def load_source(database: Database, source_id: str) -> dict:
    with database.session() as session:
        source = session.get(DataSource, source_id)
        assert source is not None
        return {
            "connection_status": source.connection_status,
            "last_success_at": source.last_success_at,
            "last_attempt_at": source.last_attempt_at,
            "next_run_at": source.next_run_at,
            "enabled": bool(source.enabled),
            "revision": source.revision,
            "provider": source.provider,
        }


def load_records(database: Database, source_id: str) -> dict[str, dict]:
    with database.session() as session:
        rows = session.execute(
            select(SourceRecord).where(SourceRecord.source_id == source_id)
        ).scalars().all()
        return {
            row.external_record_key: {
                "visibility": row.visibility,
                "sku_id": row.sku_id,
                "last_sku_code": row.last_sku_code,
                "base": json.loads(row.last_success_snapshot_json or "{}"),
                "content_hash": row.content_hash,
            }
            for row in rows
        }


def load_sync_runs(database: Database, source_id: str | None = None) -> list[dict]:
    with database.session() as session:
        stmt = select(SyncRun)
        if source_id:
            stmt = stmt.where(SyncRun.source_id == source_id)
        rows = session.execute(stmt.order_by(SyncRun.created_at)).scalars().all()
        return [
            {
                "job_id": run.job_id,
                "mode": run.mode,
                "trigger_kind": run.trigger_kind,
                "snapshot_complete": bool(run.snapshot_complete),
                "import_batch_id": run.import_batch_id,
                "counts": json.loads(run.counts_json or "{}"),
                "error_summary": run.error_summary,
            }
            for run in rows
        ]


def dump_db_text(database: Database) -> str:
    chunks: list[str] = []
    with database.session() as session:
        tables = [
            str(row[0])
            for row in session.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).all()
            if not str(row[0]).startswith("sqlite_")
        ]
        for table in tables:
            rows = session.execute(text(f'SELECT * FROM "{table}"')).all()
            chunks.append(f"{table}:{rows}")
    return "\n".join(chunks)


def update_product(database: Database, sku: str, **fields) -> None:
    with database.session() as session:
        product = session.execute(select(Product).where(Product.sku_code == sku)).scalar_one()
        for key, value in fields.items():
            setattr(product, key, value)
        product.revision += 1
        session.flush()


# ---------------------------------------------------------------------------
# 配置安全与 API 契约
# ---------------------------------------------------------------------------


def test_source_crud_no_credentials_and_rejects_plaintext_secret(client: TestClient, database: Database) -> None:
    created = create_source(client, credential_ref="keyring:ecom-assets/wps-oauth")
    assert created["credential_ref"] == "keyring:ecom-assets/wps-oauth"
    assert created["enabled"] is True
    assert created["connection_status"] == "unverified"
    assert created["schedule"]["kind"] == "manual"
    assert created["schedule"]["next_run_at"] is None
    assert len(created["mappings"]) == 3

    listed = assert_ok(client.get("/api/v1/sources"))
    assert listed["total"] == 1
    assert listed["items"][0]["id"] == created["id"]
    assert "access_token" not in json.dumps(listed, ensure_ascii=False).lower()

    plain = client.post(
        "/api/v1/sources",
        json={
            "name": "明文凭证来源",
            "provider": "wps_sheet",
            "file_ref": "f",
            "sheet_ref": "s",
            "config": {"access_token": "should-not-be-stored"},
            "mappings": SHEET_MAPPINGS,
        },
    )
    assert_error(plain, status=422, code="PLAINTEXT_SECRET_REJECTED")

    bad_ref = client.post(
        "/api/v1/sources",
        json={
            "name": "坏引用",
            "provider": "wps_sheet",
            "file_ref": "f",
            "sheet_ref": "s",
            "credential_ref": "Bearer abcdefghijk",
            "mappings": SHEET_MAPPINGS,
        },
    )
    assert_error(bad_ref, status=422, code="INVALID_CREDENTIAL_REF")

    # 计划参数校验
    for schedule, code in (
        ({"kind": "interval", "interval_seconds": 60}, "INVALID_INTERVAL"),
        ({"kind": "daily"}, "INVALID_DAILY_TIME"),
        ({"kind": "hourly"}, "INVALID_SCHEDULE"),
    ):
        response = client.post(
            "/api/v1/sources",
            json={
                "name": "计划错误",
                "provider": "wps_sheet",
                "file_ref": "f",
                "sheet_ref": "s",
                "mappings": SHEET_MAPPINGS,
                "schedule": schedule,
            },
        )
        assert_error(response, status=422, code=code)

    # revision 并发检查
    patched = assert_ok(
        client.patch(
            f"/api/v1/sources/{created['id']}",
            json={"expected_revision": created["revision"], "name": "改名后的来源"},
        )
    )
    assert patched["revision"] == created["revision"] + 1
    assert patched["name"] == "改名后的来源"
    stale = client.patch(
        f"/api/v1/sources/{created['id']}",
        json={"expected_revision": created["revision"], "name": "过期修改"},
    )
    assert_error(stale, status=409, code="REVISION_STALE")

    # 未配置 sku_code 映射时不允许同步
    incomplete = create_source(
        client,
        name="缺 SKU 映射",
        mappings=[{"external_field_ref": "品类", "target_field": "category", "update_policy": "sync"}],
    )
    missing_mapping = client.post(f"/api/v1/sources/{incomplete['id']}/sync", json={"mode": "apply"})
    assert_error(missing_mapping, status=409, code="SOURCE_MAPPING_REQUIRED")


def test_source_test_and_schema_endpoints_with_mock_transport(
    client: TestClient, database: Database, install_wps, settings: Settings
) -> None:
    server = WpsServer(
        sheet_rows=[
            ["品类", "产品名称", "SKU"],
            ["收纳", "车库架 A", "SKU-001"],
            ["收纳", "车库架 B", "SKU-002"],
        ]
    )
    install_wps(server)
    source = create_source(client)

    tested = assert_ok(client.post(f"/api/v1/sources/{source['id']}/test"))
    assert tested["ok"] is True
    assert tested["connection_status"] == "ready"
    assert tested["sample_rows"] == 2
    assert [field["ref"] for field in tested["schema"]["fields"]] == ["品类", "产品名称", "SKU"]
    assert load_source(database, source["id"])["connection_status"] == "ready"

    schema = assert_ok(client.get(f"/api/v1/sources/{source['id']}/schema"))
    assert schema["sheet_name"] == "Sheet1"
    assert WPS_TOKEN not in json.dumps(schema, ensure_ascii=False)
    assert server.auth_headers and all(header == f"Bearer {WPS_TOKEN}" for header in server.auth_headers)


def test_schema_without_credentials_marks_reauth_required(
    client: TestClient, database: Database, install_wps, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = WpsServer()
    install_wps(server, env_token="wrong-token")
    source = create_source(client)
    response = client.get(f"/api/v1/sources/{source['id']}/schema")
    assert_error(response, status=409, code="WPS_REAUTH_REQUIRED")
    assert load_source(database, source["id"])["connection_status"] == "reauth_required"
    assert server.requests  # 真实发起了带凭证的 HTTP 请求（但 token 无效）


# ---------------------------------------------------------------------------
# 三方差异纯规则矩阵
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("external", "local", "base", "policy", "authority", "expected_action", "expected_reason"),
    [
        # E=L → unchanged
        ("v", "v", "v", "sync", "none", "unchanged", "EQUAL"),
        # L=B 且 E 变 → 更新
        ("new", "old", "old", "sync", "none", "update", "EXTERNAL_CHANGED"),
        # E=B 且 L 变 → 保留本地
        ("old", "local-edit", "old", "sync", "none", "keep_local", "LOCAL_EDITED"),
        # 均变且不同 → 冲突
        ("external", "local-edit", "old", "sync", "none", "conflict", "BOTH_CHANGED"),
        # 无 B 且 L != E → 默认冲突
        ("external", "local", "None", "sync", "none", "conflict", "NO_BASELINE"),
        # 无 B 但显式字段权威外部 → 更新
        ("external", "local", "None", "sync", "external", "update", "AUTHORITY_EXTERNAL"),
        # 均变但另一来源优先级更高 → 保留本地
        ("external", "local-edit", "old", "sync", "local", "keep_local", "PRIORITY_LOCAL"),
        # 均变且本来源优先级最高 → 更新
        ("external", "local-edit", "old", "sync", "external", "update", "PRIORITY_EXTERNAL"),
        # 空值默认不覆盖
        ("", "local", "old", "sync", "none", "keep_local", "EMPTY_IGNORED"),
        # 本地维护字段永不覆盖
        ("external", "local", "old", "local_only", "none", "keep_local", "LOCAL_ONLY"),
        # insert_only 不更新已存在记录
        ("external", "local", "local", "insert_only", "none", "keep_local", "INSERT_ONLY"),
    ],
)
def test_three_way_field_matrix(
    external: str,
    local: str,
    base: str,
    policy: str,
    authority: str,
    expected_action: str,
    expected_reason: str,
) -> None:
    outcome = compare_field(
        target_field="product_name",
        external=external,
        local=local,
        base=None if base == "None" else base,
        policy=policy,
        allow_empty=False,
        authority=authority,
    )
    assert outcome.action == expected_action, outcome
    assert outcome.reason == expected_reason, outcome


# ---------------------------------------------------------------------------
# 普通表格同步：插入/幂等/凭证安全
# ---------------------------------------------------------------------------


def test_sheet_apply_inserts_then_repeat_sync_is_idempotent(
    client: TestClient, database: Database, settings: Settings, install_wps, caplog: pytest.LogCaptureFixture
) -> None:
    server = WpsServer(
        sheet_rows=[
            ["品类", "产品名称", "SKU"],
            ["收纳", "车库架 A", "SKU-001"],
            ["收纳", "车库架 B", "SKU-002"],
            ["清洁", "拖把", "SKU-003"],
        ]
    )
    install_wps(server)
    caplog.set_level(logging.DEBUG, logger="backend.app.infra.wps")
    source = create_source(client)

    _job_id, job = start_and_run_sync(client, database, settings, source["id"])
    assert job["status"] == "succeeded", job
    result = job["result"]
    assert result["snapshot_complete"] is True
    assert result["counts"]["insert"] == 3
    assert result["counts"]["conflict"] == 0
    products = load_products(database)
    assert set(products) == {"SKU-001", "SKU-002", "SKU-003"}
    first_ids = {sku: item["id"] for sku, item in products.items()}

    records = load_records(database, source["id"])
    assert set(records) == {"SKU-001", "SKU-002", "SKU-003"}
    assert all(record["visibility"] == "seen" for record in records.values())
    assert records["SKU-001"]["base"]["fields"]["product_name"] == "车库架 A"
    assert records["SKU-001"]["base"]["fields"]["sku_code"] == "SKU-001"
    assert records["SKU-001"]["sku_id"] == first_ids["SKU-001"]
    assert records["SKU-001"]["content_hash"]

    runs = load_sync_runs(database, source["id"])
    assert len(runs) == 1
    assert runs[0]["snapshot_complete"] is True
    assert runs[0]["mode"] == "apply"
    assert runs[0]["import_batch_id"]
    source_state = load_source(database, source["id"])
    assert source_state["last_success_at"] is not None
    assert source_state["connection_status"] == "ready"
    assert assert_ok(client.get(f"/api/v1/sources/{source['id']}/conflicts"))["total"] == 0

    # 重复同步：不重复新增、保持稳定 ID
    _job2_id, job2 = start_and_run_sync(client, database, settings, source["id"])
    assert job2["status"] == "succeeded"
    assert job2["result"]["counts"]["insert"] == 0
    assert job2["result"]["counts"]["unchanged"] == 3
    assert load_products(database).keys() == first_ids.keys()
    assert {sku: item["id"] for sku, item in load_products(database).items()} == first_ids

    # 凭证确实通过 credential_ref 从环境变量解析并用于请求（不是伪造成功）
    assert server.auth_headers and WPS_TOKEN in server.auth_headers[0]
    # 令牌不出现在 API 响应 / 数据库 / 日志中
    payloads = [
        job,
        job2,
        assert_ok(client.get("/api/v1/sources")),
        assert_ok(client.get(f"/api/v1/sources/{source['id']}")),
        assert_ok(client.get(f"/api/v1/sources/{source['id']}/runs")),
        assert_ok(client.get(f"/api/v1/sources/{source['id']}/conflicts")),
    ]
    for payload in payloads:
        assert WPS_TOKEN not in json.dumps(payload, ensure_ascii=False)
    assert WPS_TOKEN not in dump_db_text(database)
    assert WPS_TOKEN not in caplog.text


# ---------------------------------------------------------------------------
# 三方差异端到端：更新 / 保留本地 / 冲突 / 解决与审计
# ---------------------------------------------------------------------------


def test_three_way_update_keep_local_conflict_and_resolve(
    client: TestClient, database: Database, settings: Settings, install_wps
) -> None:
    server = WpsServer(
        sheet_rows=[["品类", "产品名称", "SKU"], ["收纳", "车库架 A", "SKU-001"]]
    )
    install_wps(server)
    source = create_source(client)
    start_and_run_sync(client, database, settings, source["id"])
    original = load_products(database)["SKU-001"]
    assert original["product_name"] == "车库架 A"

    # L=B、E 变 → 更新同一 SKU ID
    server.sheet_rows = [["品类", "产品名称", "SKU"], ["收纳", "车库架 A 新名", "SKU-001"]]
    _job_id, job = start_and_run_sync(client, database, settings, source["id"])
    assert job["result"]["counts"]["update"] == 1
    updated = load_products(database)["SKU-001"]
    assert updated["id"] == original["id"]
    assert updated["product_name"] == "车库架 A 新名"
    assert updated["revision"] > original["revision"]

    # E=B、L 变 → 保留本地编辑，不覆盖
    update_product(database, "SKU-001", product_name="本地改名")
    _job_id, job = start_and_run_sync(client, database, settings, source["id"])
    assert job["result"]["counts"]["conflict"] == 0
    assert load_products(database)["SKU-001"]["product_name"] == "本地改名"
    assert job["result"]["counts"]["unchanged"] == 1

    # 均变且不同 → 冲突，保留本地
    server.sheet_rows = [["品类", "产品名称", "SKU"], ["收纳", "外部再改名", "SKU-001"]]
    _job_id, job = start_and_run_sync(client, database, settings, source["id"])
    assert job["result"]["counts"]["conflict"] == 1
    assert load_products(database)["SKU-001"]["product_name"] == "本地改名"
    conflicts = assert_ok(client.get(f"/api/v1/sources/{source['id']}/conflicts"))
    assert conflicts["total"] == 1
    conflict = conflicts["items"][0]
    assert conflict["field_name"] == "product_name"
    assert conflict["reason"] == "BOTH_CHANGED"
    assert conflict["base"]["value"] == "车库架 A 新名"
    assert conflict["local"]["value"] == "本地改名"
    assert conflict["external"]["value"] == "外部再改名"
    assert conflict["sku_code"] == "SKU-001"

    # 采用外部值：更新产品 + 记录新基准 + 审计
    resolved = assert_ok(
        client.post(
            f"/api/v1/sources/conflicts/{conflict['id']}/resolve",
            json={"resolution": "external"},
        )
    )
    assert resolved["status"] == "resolved"
    assert load_products(database)["SKU-001"]["product_name"] == "外部再改名"
    with database.session() as session:
        audits = session.execute(
            select(AuditLog).where(AuditLog.operation == "source.conflict.resolve")
        ).scalars().all()
    assert audits, "冲突解决必须写审计"
    assert "外部再改名" in audits[-1].change_summary_json

    # 基准更新后再次同步不再重复冲突
    _job_id, job = start_and_run_sync(client, database, settings, source["id"])
    assert job["result"]["counts"]["conflict"] == 0
    assert assert_ok(client.get(f"/api/v1/sources/{source['id']}/conflicts"))["total"] == 0


def test_no_baseline_conflict_and_local_ignore_resolution(
    client: TestClient, database: Database, settings: Settings, install_wps
) -> None:
    with database.session() as session:
        from backend.app.db.models import Category
        from backend.app.db.session import utcnow
        from backend.app.domain.common import normalize_key

        now = utcnow()
        category = Category(
            id="category-local", name="本地品类", name_key=normalize_key("本地品类"), sort_order=0,
            created_at=now, updated_at=now,
        )
        session.add(category)
        session.flush()
        product = Product(
            id="product-local", category_id=category.id, sku_code="SKU-001",
            product_name="本地名称", spec="", note="", revision=1, created_at=now, updated_at=now,
        )
        session.add(product)
        session.flush()

    server = WpsServer(
        sheet_rows=[
            ["品类", "产品名称", "SKU"],
            ["外部品类", "外部名称", "SKU-001"],
            ["收录", "新品", "SKU-002"],
        ]
    )
    install_wps(server)
    source = create_source(client)
    _job_id, job = start_and_run_sync(client, database, settings, source["id"])
    assert job["status"] == "succeeded"
    # 已有本地记录且无基准：默认冲突，不静默覆盖
    assert job["result"]["counts"]["conflict"] == 1
    assert job["result"]["counts"]["insert"] == 1
    local = load_products(database)["SKU-001"]
    assert local["product_name"] == "本地名称"
    conflicts = assert_ok(client.get(f"/api/v1/sources/{source['id']}/conflicts"))
    assert conflicts["total"] == 2  # product_name + category
    reasons = {item["reason"] for item in conflicts["items"]}
    assert reasons == {"NO_BASELINE"}

    product_conflict = next(item for item in conflicts["items"] if item["field_name"] == "product_name")
    category_conflict = next(item for item in conflicts["items"] if item["field_name"] == "category")
    assert_ok(
        client.post(
            f"/api/v1/sources/conflicts/{product_conflict['id']}/resolve",
            json={"resolution": "local"},
        )
    )
    assert load_products(database)["SKU-001"]["product_name"] == "本地名称"
    ignored = assert_ok(
        client.post(
            f"/api/v1/sources/conflicts/{category_conflict['id']}/resolve",
            json={"resolution": "ignore"},
        )
    )
    assert ignored["status"] == "ignored"
    assert len(assert_ok(client.get(f"/api/v1/sources/{source['id']}/conflicts"))["items"]) == 0

    # 解析后基准已更新：外部不变时保留本地编辑，不再反复冲突
    _job_id, job = start_and_run_sync(client, database, settings, source["id"])
    assert job["result"]["counts"]["conflict"] == 0
    assert load_products(database)["SKU-001"]["product_name"] == "本地名称"


def test_empty_value_never_overwrites_and_missing_row_never_deletes(
    client: TestClient, database: Database, settings: Settings, install_wps
) -> None:
    server = WpsServer(
        sheet_rows=[
            ["品类", "产品名称", "SKU"],
            ["收纳", "车库架 A", "SKU-001"],
            ["收纳", "车库架 B", "SKU-002"],
            ["清洁", "拖把", "SKU-003"],
        ]
    )
    install_wps(server)
    source = create_source(client)
    start_and_run_sync(client, database, settings, source["id"])

    # 外部清空商品名 + 删除一行
    server.sheet_rows = [
        ["品类", "产品名称", "SKU"],
        ["收纳", "", "SKU-001"],
        ["收纳", "车库架 B", "SKU-002"],
    ]
    _job_id, job = start_and_run_sync(client, database, settings, source["id"])
    assert job["status"] == "succeeded"
    assert job["result"]["counts"]["not_seen"] == 1
    products = load_products(database)
    assert set(products) == {"SKU-001", "SKU-002", "SKU-003"}
    assert products["SKU-001"]["product_name"] == "车库架 A"  # 空值不覆盖
    assert products["SKU-003"]["product_name"] == "拖把"  # 不删除
    records = load_records(database, source["id"])
    assert records["SKU-003"]["visibility"] == "not_seen"
    assert records["SKU-001"]["visibility"] == "seen"


def test_preview_does_not_write_products(
    client: TestClient, database: Database, settings: Settings, install_wps
) -> None:
    server = WpsServer(
        sheet_rows=[
            ["品类", "产品名称", "SKU"],
            ["收纳", "车库架 A", "SKU-001"],
            ["收纳", "车库架 B", "SKU-002"],
        ]
    )
    install_wps(server)
    source = create_source(client)
    _job_id, job = start_and_run_sync(client, database, settings, source["id"], mode="preview")
    assert job["status"] == "succeeded"
    result = job["result"]
    assert result["mode"] == "preview"
    assert result["counts"]["insert"] == 2
    assert result["batch_id"]
    assert load_products(database) == {}
    assert load_records(database, source["id"]) == {}
    runs = load_sync_runs(database, source["id"])
    assert runs[0]["mode"] == "preview"
    assert runs[0]["snapshot_complete"] is True
    with database.session() as session:
        batch = session.get(ImportBatch, result["batch_id"])
        assert batch is not None and batch.status == "ready"  # 预览批次未提交

    _job_id, applied = start_and_run_sync(client, database, settings, source["id"])
    assert applied["result"]["counts"]["insert"] == 2
    assert set(load_products(database)) == {"SKU-001", "SKU-002"}


# ---------------------------------------------------------------------------
# 同源并发唯一 / 作业注册
# ---------------------------------------------------------------------------


def test_same_source_sync_is_unique_and_returns_active_job(
    client: TestClient, database: Database, settings: Settings, install_wps
) -> None:
    from backend.app.domain.jobs.service import create_job

    server = WpsServer(sheet_rows=[["品类", "产品名称", "SKU"], ["收纳", "车库架 A", "SKU-001"]])
    install_wps(server)
    source = create_source(client)
    first = assert_ok(client.post(f"/api/v1/sources/{source['id']}/sync", json={"mode": "apply"}))
    second = client.post(f"/api/v1/sources/{source['id']}/sync", json={"mode": "apply"})
    error = assert_error(second, status=409, code="SOURCE_SYNC_ACTIVE")
    assert error["details"]["active_job_id"] == first["job_id"]

    # DB 部分唯一索引 uq_active_sync_source 本身也必须阻止重复入队
    with pytest.raises(IntegrityError):
        with database.session() as session:
            create_job(
                session,
                kind="sync",
                payload={"source_id": source["id"], "mode": "preview", "trigger_kind": "manual"},
                source_id=source["id"],
                sync_meta={"source_id": source["id"], "trigger_kind": "manual", "mode": "preview"},
            )

    # 活跃任务结束后允许再次手动同步
    processed = run_pending_once(database, settings, kinds={"sync"})
    assert processed == 1
    third = assert_ok(client.post(f"/api/v1/sources/{source['id']}/sync", json={"mode": "preview"}))
    assert third["job_id"] != first["job_id"]


def test_mock_adapter_cannot_be_used_for_real_sync(
    client: TestClient, database: Database, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.app.infra.wps import MockAdapter
    from backend.app.infra.wps.models import SourceField, SourceSchema

    monkeypatch.setenv("ECOM_WPS_ACCESS_TOKEN", WPS_TOKEN)
    mock = MockAdapter(
        schema=SourceSchema(
            provider="mock",
            fields=[
                SourceField(ref="品类", name="品类"),
                SourceField(ref="产品名称", name="产品名称"),
                SourceField(ref="SKU", name="SKU"),
            ],
        )
    )
    monkeypatch.setattr("backend.app.infra.wps.build_adapter", lambda *args, **kwargs: mock)
    source = create_source(client)
    _job_id, job = start_and_run_sync(client, database, settings, source["id"])
    assert job["status"] == "failed"
    assert job["error_code"] == "MOCK_ADAPTER_FORBIDDEN"
    assert load_products(database) == {}
    runs = load_sync_runs(database, source["id"])
    assert runs[0]["snapshot_complete"] is False
    assert "MOCK_ADAPTER_FORBIDDEN" in (runs[0]["error_summary"] or "")


# ---------------------------------------------------------------------------
# 失败保留上次成功快照 / 401 重新授权
# ---------------------------------------------------------------------------


def test_pagination_failure_keeps_last_successful_snapshot(
    client: TestClient, database: Database, settings: Settings, install_wps
) -> None:
    server = WpsServer(
        provider="wps_dbsheet",
        db_pages=[
            db_page(
                [
                    db_record("rec1", {"B": "产品一", "C": "SKU-001", "D": "收纳"}),
                    db_record("rec2", {"B": "产品二", "C": "SKU-002", "D": "收纳"}),
                ],
                page_token="t2",
            ),
            db_page([db_record("rec3", {"B": "产品三", "C": "SKU-003", "D": "清洁"})], ""),
        ],
    )
    install_wps(server)
    source = create_source(
        client, provider="wps_dbsheet", mappings=DB_MAPPINGS, file_ref="dbfile-1", sheet_ref="3"
    )
    _job_id, job = start_and_run_sync(client, database, settings, source["id"])
    assert job["status"] == "succeeded"
    snapshot_before = load_records(database, source["id"])
    products_before = load_products(database)
    success_state = load_source(database, source["id"])
    assert success_state["last_success_at"]
    assert len(snapshot_before) == 3

    # 分页中断（500 重试后仍失败）：不得提交损坏快照
    server.fail_records_after = server.records_calls
    server.db_pages = [
        db_page([db_record("rec1", {"B": "被改坏", "C": "SKU-001", "D": "收纳"})], "t2"),
        db_page([db_record("rec3", {"B": "产品三", "C": "SKU-003", "D": "清洁"})], ""),
    ]
    _job_id, failed = start_and_run_sync(client, database, settings, source["id"])
    assert failed["status"] == "failed"
    assert failed["error_code"] == "WPS_UPSTREAM_ERROR"
    assert load_records(database, source["id"]) == snapshot_before
    assert load_products(database) == products_before
    assert load_source(database, source["id"])["connection_status"] == "error"
    runs = load_sync_runs(database, source["id"])
    assert runs[-1]["snapshot_complete"] is False
    assert "WPS_UPSTREAM_ERROR" in (runs[-1]["error_summary"] or "")
    assert load_source(database, source["id"])["last_success_at"] == success_state["last_success_at"]

    # 恢复后再次同步成功，快照与数据更新
    server.fail_records_after = None
    _job_id, recovered = start_and_run_sync(client, database, settings, source["id"])
    assert recovered["status"] == "succeeded"
    assert load_products(database)["SKU-001"]["product_name"] == "被改坏"
    assert load_source(database, source["id"])["connection_status"] == "ready"


def test_401_marks_reauth_required_and_keeps_previous_state(
    client: TestClient, database: Database, settings: Settings, install_wps
) -> None:
    server = WpsServer(sheet_rows=[["品类", "产品名称", "SKU"], ["收纳", "车库架 A", "SKU-001"]])
    install_wps(server, env_token="wrong-token")
    source = create_source(client)
    _job_id, job = start_and_run_sync(client, database, settings, source["id"])
    assert job["status"] == "failed"
    assert job["error_code"] == "WPS_REAUTH_REQUIRED"
    assert load_products(database) == {}
    assert load_records(database, source["id"]) == {}
    state = load_source(database, source["id"])
    assert state["connection_status"] == "reauth_required"
    assert state["last_success_at"] is None

    # 修正凭证后恢复
    import os

    os.environ["ECOM_WPS_ACCESS_TOKEN"] = WPS_TOKEN
    try:
        _job_id, recovered = start_and_run_sync(client, database, settings, source["id"])
    finally:
        os.environ["ECOM_WPS_ACCESS_TOKEN"] = "wrong-token"
    assert recovered["status"] == "succeeded"
    assert load_source(database, source["id"])["connection_status"] == "ready"
    assert set(load_products(database)) == {"SKU-001"}


# ---------------------------------------------------------------------------
# 调度：到期入队 / 不接受重复 / interval 与 daily 时间计算
# ---------------------------------------------------------------------------


def _force_due(database: Database, source_id: str, *, when: str = "2000-01-01T00:00:00.000000Z") -> None:
    with database.session() as session:
        source = session.get(DataSource, source_id)
        assert source is not None
        source.next_run_at = when
        source.last_success_at = None
        session.flush()


def test_interval_next_run_and_scheduler_enqueues_due_once(
    client: TestClient, database: Database, settings: Settings
) -> None:
    source = create_source(
        client,
        schedule={"kind": "interval", "interval_seconds": 900, "timezone": "Asia/Shanghai"},
    )
    next_run_at = source["schedule"]["next_run_at"]
    assert next_run_at and UTC_ISO_RE.match(next_run_at)
    from backend.app.db.session import parse_utc

    parsed = parse_utc(next_run_at)
    assert parsed is not None and parsed > parse_utc("2000-01-01T00:00:00.000000Z")

    # 未到期不入队
    with database.session() as session:
        assert enqueue_due_sources(session, settings) == 0

    _force_due(database, source["id"])
    with database.session() as session:
        assert enqueue_due_sources(session, settings) == 1
        assert enqueue_due_sources(session, settings) == 0  # 同一次到期不重复入队

    runs = load_sync_runs(database, source["id"])
    assert len(runs) == 1
    assert runs[0]["trigger_kind"] == "scheduled"
    assert runs[0]["mode"] == "apply"
    with database.session() as session:
        jobs = session.execute(select(Job).where(Job.source_id == source["id"])).scalars().all()
        assert len(jobs) == 1
        payload = json.loads(jobs[0].payload_json)
        assert payload["trigger_kind"] == "scheduled"
        assert payload["mode"] == "apply"

    advanced = load_source(database, source["id"])["next_run_at"]
    assert advanced and UTC_ISO_RE.match(advanced)
    # Scheduler.tick 与 runner 的调用签名兼容
    scheduler = Scheduler(database, settings, threading.Event())
    assert scheduler.tick() == 0

    # 停用来源不会被调度
    disabled = create_source(client, name="停用来源", schedule={"kind": "interval", "interval_seconds": 900})
    with database.session() as session:
        row = session.get(DataSource, disabled["id"])
        row.enabled = 0
        row.next_run_at = "2000-01-01T00:00:00.000000Z"
        session.flush()
    with database.session() as session:
        assert enqueue_due_sources(session, settings) == 0

    # manual 来源即使 next_run_at 被写成过去也不入队
    manual = create_source(client, name="手动来源")
    _force_due(database, manual["id"])
    with database.session() as session:
        assert enqueue_due_sources(session, settings) == 0


def test_daily_and_interval_next_run_use_utc_iso() -> None:
    from datetime import UTC, datetime

    fixed_now = datetime(2026, 12, 9, 20, 0, 0, tzinfo=UTC)
    interval = compute_next_run_at(
        schedule_kind="interval", interval_seconds=900, now=fixed_now
    )
    assert interval == "2026-12-09T20:15:00.000000Z"
    daily = compute_next_run_at(
        schedule_kind="daily",
        local_daily_time="03:00",
        timezone="Asia/Shanghai",
        now=fixed_now,
    )
    # 上海时间已是 12-10 04:00，下一次本地 03:00 是 12-11 03:00 = UTC 12-10 19:00
    assert daily == "2026-12-10T19:00:00.000000Z"
    assert UTC_ISO_RE.match(interval or "")
    assert UTC_ISO_RE.match(daily or "")
    assert compute_next_run_at(schedule_kind="manual") is None


# ---------------------------------------------------------------------------
# 多维表格同步
# ---------------------------------------------------------------------------


def test_db_sheet_sync_uses_record_ids_and_page_tokens(
    client: TestClient, database: Database, settings: Settings, install_wps
) -> None:
    server = WpsServer(
        provider="wps_dbsheet",
        db_pages=[
            db_page(
                [
                    db_record("rec1", {"B": "产品一", "C": "SKU-001", "D": "收纳"}),
                    db_record("rec2", {"B": "产品二", "C": "SKU-002", "D": "收纳"}),
                ],
                "t2",
            ),
            db_page([db_record("rec3", {"B": "产品三", "C": "SKU-003", "D": "清洁"})], ""),
        ],
    )
    install_wps(server)
    source = create_source(
        client, provider="wps_dbsheet", mappings=DB_MAPPINGS, file_ref="dbfile-1", sheet_ref="3"
    )
    _job_id, job = start_and_run_sync(client, database, settings, source["id"])
    assert job["status"] == "succeeded"
    assert job["result"]["counts"]["insert"] == 3
    assert server.record_bodies[0]["prefer_id"] is True
    assert server.record_bodies[1]["page_token"] == "t2"
    records = load_records(database, source["id"])
    assert set(records) == {"rec1", "rec2", "rec3"}
    assert records["rec1"]["base"]["record_id"] == "rec1"
    assert records["rec1"]["last_sku_code"] == "SKU-001"
    product_id = load_products(database)["SKU-001"]["id"]
    assert records["rec1"]["sku_id"] == product_id

    # 重复同步幂等
    _job_id, second = start_and_run_sync(client, database, settings, source["id"])
    assert second["result"]["counts"]["insert"] == 0
    assert len(load_products(database)) == 3

    # 外部改名 → 更新同一产品（record ID 稳定）
    server.db_pages = [
        db_page(
            [
                db_record("rec1", {"B": "产品一（新）", "C": "SKU-001", "D": "收纳"}),
                db_record("rec2", {"B": "产品二", "C": "SKU-002", "D": "收纳"}),
            ],
            "t2",
        ),
        db_page([db_record("rec3", {"B": "产品三", "C": "SKU-003", "D": "清洁"})], ""),
    ]
    _job_id, third = start_and_run_sync(client, database, settings, source["id"])
    assert third["result"]["counts"]["update"] == 1
    updated = load_products(database)["SKU-001"]
    assert updated["product_name"] == "产品一（新）"
    assert updated["id"] == product_id


def test_two_sources_field_priority_authority(client: TestClient, database: Database) -> None:
    high = create_source(
        client,
        name="高优先级来源",
        file_ref="file-high",
        mappings=[
            {"external_field_ref": "品类", "target_field": "category", "update_policy": "sync", "priority": 20},
            {"external_field_ref": "产品名称", "target_field": "product_name", "update_policy": "sync", "priority": 20},
            {"external_field_ref": "SKU", "target_field": "sku_code", "update_policy": "sync", "priority": 20},
        ],
    )
    low = create_source(
        client,
        name="低优先级来源",
        file_ref="file-low",
        mappings=[
            {"external_field_ref": "品类", "target_field": "category", "update_policy": "sync", "priority": 10},
            {"external_field_ref": "产品名称", "target_field": "product_name", "update_policy": "sync", "priority": 10},
            {"external_field_ref": "SKU", "target_field": "sku_code", "update_policy": "sync", "priority": 10},
        ],
    )
    from backend.app.domain.sources.service import compute_field_authority, get_source_or_404, mapping_rules

    with database.session() as session:
        high_row = get_source_or_404(session, high["id"])
        authority_high = compute_field_authority(session, high_row, mapping_rules(session, high["id"]))
        low_row = get_source_or_404(session, low["id"])
        authority_low = compute_field_authority(session, low_row, mapping_rules(session, low["id"]))
    assert authority_high["product_name"] == "external"
    assert authority_low["product_name"] == "local"


def test_patch_schedule_enable_disable_and_mappings(client: TestClient, database: Database) -> None:
    source = create_source(client)
    revision = source["revision"]

    # 计划：daily + 时区 → next_run_at 以 UTC ISO 计算
    patched = assert_ok(
        client.patch(
            f"/api/v1/sources/{source['id']}",
            json={
                "expected_revision": revision,
                "schedule": {"kind": "daily", "local_daily_time": "03:00", "timezone": "Asia/Shanghai"},
            },
        )
    )
    revision = patched["revision"]
    assert patched["schedule"]["kind"] == "daily"
    assert patched["schedule"]["local_daily_time"] == "03:00"
    assert UTC_ISO_RE.match(patched["schedule"]["next_run_at"] or "")

    # 停用：paused，且不再安排下次运行
    disabled = assert_ok(
        client.patch(
            f"/api/v1/sources/{source['id']}",
            json={"expected_revision": revision, "enabled": False},
        )
    )
    revision = disabled["revision"]
    assert disabled["enabled"] is False
    assert disabled["connection_status"] == "paused"
    assert disabled["schedule"]["next_run_at"] is None

    # 映射替换 + 启用 interval（>=900s）
    replaced = assert_ok(
        client.patch(
            f"/api/v1/sources/{source['id']}",
            json={
                "expected_revision": revision,
                "enabled": True,
                "schedule": {"kind": "interval", "interval_seconds": 900, "timezone": "Asia/Shanghai"},
                "mappings": [
                    {"external_field_ref": "品类", "target_field": "category", "update_policy": "sync"},
                    {"external_field_ref": "产品名称", "target_field": "product_name", "update_policy": "sync"},
                    {"external_field_ref": "SKU", "target_field": "sku_code", "update_policy": "sync", "priority": 5},
                ],
            },
        )
    )
    assert replaced["enabled"] is True
    assert replaced["schedule"]["kind"] == "interval"
    assert replaced["schedule"]["interval_seconds"] == 900
    assert UTC_ISO_RE.match(replaced["schedule"]["next_run_at"] or "")
    mapping_by_target = {item["target_field"]: item for item in replaced["mappings"]}
    assert set(mapping_by_target) == {"category", "product_name", "sku_code"}
    assert mapping_by_target["sku_code"]["priority"] == 5

    # interval 小于 900 秒必须拒绝
    tiny = client.patch(
        f"/api/v1/sources/{source['id']}",
        json={
            "expected_revision": replaced["revision"],
            "schedule": {"kind": "interval", "interval_seconds": 60},
        },
    )
    assert_error(tiny, status=422, code="INVALID_INTERVAL")


class MultiAdapterHarness:
    """按 file_ref 选择不同 MockTransport 服务器（多来源优先级测试）。"""

    def __init__(self, server_by_file: dict[str, WpsServer]) -> None:
        self.server_by_file = server_by_file

    def __call__(self, source, settings, *, mappings=None, transport=None, token_provider=None):
        from backend.app.infra.wps.factory import build_adapter as real_build

        server = self.server_by_file[str(getattr(source, "file_ref", ""))]
        return real_build(
            source,
            settings,
            mappings=mappings,
            transport=httpx.MockTransport(server),
            token_provider=token_provider,
        )


def test_two_sources_conflict_resolved_by_priority(
    client: TestClient,
    database: Database,
    settings: Settings,
    install_wps,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server_high = WpsServer(sheet_rows=[["品类", "产品名称", "SKU"], ["收纳", "高优先级名称", "SKU-001"]])
    server_low = WpsServer(sheet_rows=[["品类", "产品名称", "SKU"], ["收纳", "低优先级名称", "SKU-001"]])
    monkeypatch.setattr(
        "backend.app.infra.wps.build_adapter",
        MultiAdapterHarness({"file-high": server_high, "file-low": server_low}),
    )
    monkeypatch.setenv("ECOM_WPS_ACCESS_TOKEN", WPS_TOKEN)
    high_priority = [
        {"external_field_ref": "品类", "target_field": "category", "update_policy": "sync", "priority": 20},
        {"external_field_ref": "产品名称", "target_field": "product_name", "update_policy": "sync", "priority": 20},
        {"external_field_ref": "SKU", "target_field": "sku_code", "update_policy": "sync", "priority": 20},
    ]
    low_priority = [
        {"external_field_ref": "品类", "target_field": "category", "update_policy": "sync", "priority": 10},
        {"external_field_ref": "产品名称", "target_field": "product_name", "update_policy": "sync", "priority": 10},
        {"external_field_ref": "SKU", "target_field": "sku_code", "update_policy": "sync", "priority": 10},
    ]
    low_source = create_source(client, name="低优先级来源", file_ref="file-low", mappings=low_priority)
    high_source = create_source(client, name="高优先级来源", file_ref="file-high", mappings=high_priority)

    # 低优先级来源先建立本地记录与基准
    _job_id, first = start_and_run_sync(client, database, settings, low_source["id"])
    assert first["status"] == "succeeded"
    assert load_products(database)["SKU-001"]["product_name"] == "低优先级名称"

    # 高优先级来源首次同步：无基准但字段权威为 external → 直接采用更高优先级值，不进入冲突
    _job_id, second = start_and_run_sync(client, database, settings, high_source["id"])
    assert second["result"]["counts"]["conflict"] == 0
    assert load_products(database)["SKU-001"]["product_name"] == "高优先级名称"

    # 低优先级来源再次同步：E 等于其自身基准且本地已被高优先级来源改过 → 保留本地
    _job_id, third = start_and_run_sync(client, database, settings, low_source["id"])
    assert third["result"]["counts"]["conflict"] == 0
    assert load_products(database)["SKU-001"]["product_name"] == "高优先级名称"

    # 高优先级来源改名：L==B → 正常更新
    server_high.sheet_rows = [["品类", "产品名称", "SKU"], ["收纳", "高优先级新名", "SKU-001"]]
    _job_id, fourth = start_and_run_sync(client, database, settings, high_source["id"])
    assert fourth["result"]["counts"]["update"] == 1
    assert load_products(database)["SKU-001"]["product_name"] == "高优先级新名"



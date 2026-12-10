"""A02：健康检查、认证边界、会话 nonce/CSRF、设置契约。"""

from __future__ import annotations

from backend.app.auth import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE


def test_health_is_public_and_masked(client) -> None:
    response = client.get("/api/v1/health", headers={"Authorization": ""})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["data"]["status"] in {"ok", "degraded"}
    assert "token" not in response.text.lower()
    top = client.get("/health", headers={"Authorization": ""})
    assert top.status_code == 200


def test_protected_endpoint_requires_auth(client) -> None:
    response = client.get("/api/v1/products", headers={"Authorization": ""})
    assert response.status_code == 401
    body = response.json()
    assert body["ok"] is False
    assert body["error"]["code"] == "UNAUTHORIZED"
    assert body["request_id"]


def test_wrong_bearer_rejected(client) -> None:
    response = client.get("/api/v1/products", headers={"Authorization": "Bearer nope"})
    assert response.status_code == 401


def test_bearer_token_ok(client) -> None:
    response = client.get("/api/v1/session/me")
    assert response.status_code == 200
    assert response.json()["data"]["via"] == "bearer"


def test_nonce_exchange_cookie_flow(client) -> None:
    launch = client.post("/api/v1/session/launch")
    assert launch.status_code == 200
    nonce = launch.json()["data"]["nonce"]
    assert launch.json()["data"]["url"].endswith("#nonce=" + nonce)

    anonymous = client
    exchange = anonymous.post("/api/v1/session/exchange", json={"nonce": nonce}, headers={"Authorization": ""})
    assert exchange.status_code == 200, exchange.text
    assert SESSION_COOKIE in exchange.cookies or SESSION_COOKIE in anonymous.cookies
    assert CSRF_COOKIE in anonymous.cookies

    # nonce 一次性
    replay = anonymous.post("/api/v1/session/exchange", json={"nonce": nonce}, headers={"Authorization": ""})
    assert replay.status_code == 400
    assert replay.json()["error"]["code"] == "NONCE_INVALID"

    # cookie 认证成功
    me = anonymous.get("/api/v1/session/me", headers={"Authorization": ""})
    assert me.status_code == 200
    assert me.json()["data"]["via"] == "cookie"

    # cookie 写操作缺少 CSRF 头必须被拒绝
    missing = anonymous.patch(
        "/api/v1/settings",
        json={"key": "theme", "value": "dark"},
        headers={"Authorization": ""},
    )
    assert missing.status_code == 403
    assert missing.json()["error"]["code"] == "CSRF_TOKEN_INVALID"

    csrf = anonymous.cookies.get(CSRF_COOKIE)
    ok = anonymous.patch(
        "/api/v1/settings",
        json={"key": "theme", "value": "dark"},
        headers={"Authorization": "", CSRF_HEADER: csrf},
    )
    assert ok.status_code == 200, ok.text


def test_view_defaults_roundtrip_and_validation(client) -> None:
    data = client.get("/api/v1/settings").json()["data"]
    assert data["view_defaults"]["normal"]["columns"] == 6
    assert data["view_defaults"]["ap"]["columns"] == 3

    bad = client.patch("/api/v1/settings", json={"key": "view_defaults", "value": {"normal": {"columns": 0}}})
    assert bad.status_code == 422

    good = client.patch(
        "/api/v1/settings",
        json={"key": "view_defaults", "value": {"normal": {"mode": "auto", "target_width_px": 220}}},
    )
    assert good.status_code == 200, good.text
    data = client.get("/api/v1/settings").json()["data"]
    assert data["view_defaults"]["normal"]["mode"] == "auto"
    assert data["view_defaults"]["normal"]["target_width_px"] == 220
    # 未提交的 A+ 配置保持默认
    assert data["view_defaults"]["ap"]["columns"] == 3


def test_request_id_and_error_envelope(client) -> None:
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["ok"] is False
    assert body["request_id"] == response.headers["x-request-id"]

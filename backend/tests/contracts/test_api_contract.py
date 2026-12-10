"""API 契约：OpenAPI 覆盖 P0 路径、统一响应 envelope、认证边界与稳定错误码。"""

from __future__ import annotations

MUTATING_P0_PATHS = {
    ("post", "/api/v1/scenes"),
    ("post", "/api/v1/product-imports/preview-file"),
    ("post", "/api/v1/product-imports/preview-rows"),
    ("post", "/api/v1/product-imports/{batch_id}/commit"),
    ("post", "/api/v1/assets/uploads"),
    ("post", "/api/v1/image-sets"),
    ("post", "/api/v1/operations/preview"),
    ("post", "/api/v1/operations/{plan_id}/commit"),
    ("post", "/api/v1/exports/preview"),
    ("post", "/api/v1/exports"),
    ("post", "/api/v1/exports/ap-stitch"),
    ("post", "/api/v1/sources"),
    ("post", "/api/v1/maintenance/backup"),
    ("patch", "/api/v1/settings"),
}

GET_P0_PATHS = {
    "/health",
    "/api/v1/health",
    "/api/v1/products",
    "/api/v1/products/{sku_id}",
    "/api/v1/categories",
    "/api/v1/scenes",
    "/api/v1/filters",
    "/api/v1/image-sets",
    "/api/v1/image-sets/{set_id}",
    "/api/v1/assets",
    "/api/v1/assets/{asset_id}",
    "/api/v1/assets/{asset_id}/thumbnail",
    "/api/v1/assets/{asset_id}/file",
    "/api/v1/tags",
    "/api/v1/trash",
    "/api/v1/sources",
    "/api/v1/jobs",
    "/api/v1/jobs/{job_id}",
    "/api/v1/settings",
    "/api/v1/audit",
    "/api/v1/maintenance/check",
}


def test_openapi_contains_p0_paths(app) -> None:
    schema = app.openapi()
    paths = schema["paths"]
    for path in sorted(GET_P0_PATHS):
        assert path in paths, f"缺少接口 {path}"
        assert "get" in paths[path], f"{path} 缺少 GET"
    for method, path in sorted(MUTATING_P0_PATHS):
        assert path in paths, f"缺少接口 {path}"
        assert method in paths[path], f"{path} 缺少 {method.upper()}"
    # 明确不存在已取消的业务实体
    for forbidden in ("listing", "version", "draft", "final"):
        assert not any(forbidden in path for path in paths), f"不应存在 {forbidden} 相关接口"


def test_openapi_envelope_documented_via_responses(client) -> None:
    response = client.get("/api/v1/products")
    body = response.json()
    assert set(body.keys()) == {"ok", "data", "request_id"}
    data = body["data"]
    assert set(data.keys()) == {"items", "total", "offset", "limit"}
    error = client.get("/api/v1/products/does-not-exist")
    assert error.status_code == 404
    payload = error.json()
    assert set(payload.keys()) == {"ok", "error", "request_id"}
    assert payload["error"]["code"] == "SKU_NOT_FOUND"
    assert "message" in payload["error"]


def test_all_mutating_p0_paths_require_auth(app) -> None:
    """未认证写调用必须被拒绝（401），避免绕过服务层。"""
    from fastapi.testclient import TestClient

    with TestClient(app, raise_server_exceptions=False) as anonymous:
        for method, path in sorted(MUTATING_P0_PATHS):
            concrete = path.replace("{batch_id}", "x").replace("{plan_id}", "x")
            response = anonymous.request(method, concrete, json={})
            assert response.status_code in {401, 403}, (path, response.status_code, response.text)


def test_health_is_unauthenticated_but_masked(app) -> None:
    from fastapi.testclient import TestClient

    with TestClient(app, raise_server_exceptions=False) as anonymous:
        response = anonymous.get("/api/v1/health")
        assert response.status_code == 200
        text = response.text.lower()
        for secret_word in ("token", "password", "secret", "credential"):
            assert secret_word not in text


def test_error_codes_are_stable(client) -> None:
    # 参数错误 → 422 VALIDATION_ERROR
    bad = client.post("/api/v1/operations/preview", json={"operation": "x", "payload": "not-object"})
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "VALIDATION_ERROR"
    # 未知操作 → 404 UNKNOWN_OPERATION
    unknown = client.post(
        "/api/v1/operations/preview", json={"operation": "does.not.exist", "payload": {}}
    )
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "UNKNOWN_OPERATION"
    # 不支持的设置键 → 422 INVALID_SETTING
    invalid = client.patch("/api/v1/settings", json={"key": "nope", "value": 1})
    assert invalid.status_code in {400, 422}

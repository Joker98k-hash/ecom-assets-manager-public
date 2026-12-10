"""任务 6：保存的筛选视图（saved_filters）持久化与校验。"""

from __future__ import annotations

from backend.tests.conftest import assert_ok


def test_saved_filters_roundtrip(client) -> None:
    payload = [
        {
            "id": "view-1",
            "name": "促销-枪柜",
            "categoryId": "",
            "skuId": "sku-1",
            "sceneId": "scene-1",
            "asin": "",
            "asinState": "unassigned",
        }
    ]
    assert_ok(client.patch("/api/v1/settings", json={"key": "saved_filters", "value": payload}))
    data = assert_ok(client.get("/api/v1/settings"))
    saved = data["saved_filters"]
    assert len(saved) == 1
    assert saved[0]["name"] == "促销-枪柜"
    assert saved[0]["asinState"] == "unassigned"


def test_saved_filters_requires_name(client) -> None:
    response = client.patch(
        "/api/v1/settings",
        json={"key": "saved_filters", "value": [{"id": "x", "name": "  "}]},
    )
    assert response.status_code in (400, 422), response.text
    assert response.json()["error"]["code"] == "INVALID_SAVED_FILTERS"

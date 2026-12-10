"""A04 去重/引用保护集成测试：同图单份、回收站同 hash 提示、引用/封面保护、软删快照与恢复。"""

from __future__ import annotations

import hashlib
import io
import uuid
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import func, select

from backend.app.api.envelope import json_loads
from backend.app.db.models import (
    Asset,
    AssetAlias,
    Category,
    ImageSet,
    ImageSetAsin,
    ImageSetItem,
    Product,
    Scene,
    TrashEntry,
)
from backend.app.db.session import utcnow
from backend.app.domain.assets import service as asset_service
from backend.app.domain.common import new_id, normalize_key
from backend.app.errors import Conflict


def make_png(width: int = 64, height: int = 48, color: tuple[int, int, int] = (7, 8, 9)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def upload_ok(client, files: list[tuple[str, bytes]], *, initial_status: str | None = None) -> dict:
    form: dict[str, Any] = {}
    if initial_status is not None:
        form["initial_status"] = initial_status
    response = client.post(
        "/api/v1/assets/uploads",
        files=[("files", (name, content, "application/octet-stream")) for name, content in files],
        data=form,
    )
    body = response.json()
    assert response.status_code == 200, body
    assert body["ok"] is True, body
    return body["data"]


def detail(client, asset_id: str) -> dict:
    response = client.get(f"/api/v1/assets/{asset_id}")
    assert response.status_code == 200, response.text
    return response.json()["data"]


def original_files(settings) -> list:
    return [item for item in settings.originals_dir.rglob("*") if item.is_file()]


def make_chain(
    database,
    asset_id: str,
    *,
    sku: str | None = None,
    asin: str | None = None,
    cover: bool = False,
) -> dict[str, str]:
    """写一条 Category→Product→Scene→ImageSet→Item（可选 ASIN/封面）引用链。"""
    now = utcnow()
    sku = sku or f"SKU-{uuid.uuid4().hex[:8]}"
    scene_name = f"场景{uuid.uuid4().hex[:6]}"
    with database.session() as session:
        category = Category(
            id=new_id(),
            name=f"品类{uuid.uuid4().hex[:6]}",
            name_key=f"cat-{uuid.uuid4().hex}",
            sort_order=0,
            created_at=now,
            updated_at=now,
        )
        session.add(category)
        session.flush()
        product = Product(
            id=new_id(),
            category_id=category.id,
            sku_code=sku,
            product_name="A04 产品",
            spec="",
            cover_asset_id=asset_id if cover else None,
            note="",
            revision=1,
            created_at=now,
            updated_at=now,
        )
        session.add(product)
        session.flush()
        scene = Scene(
            id=new_id(),
            sku_id=product.id,
            name=scene_name,
            name_key=normalize_key(scene_name),
            note="",
            sort_order=0,
            created_at=now,
            updated_at=now,
        )
        session.add(scene)
        session.flush()
        image_set = ImageSet(
            id=new_id(),
            scene_id=scene.id,
            optional_label=None,
            revision=1,
            created_at=now,
            updated_at=now,
        )
        session.add(image_set)
        session.flush()
        item = ImageSetItem(
            id=new_id(),
            image_set_id=image_set.id,
            asset_id=asset_id,
            type="main",
            title="",
            sort_order=0,
            module_id=None,
            device=None,
            created_at=now,
            updated_at=now,
            removed_at=None,
        )
        session.add(item)
        if asin:
            session.add(
                ImageSetAsin(
                    id=new_id(),
                    image_set_id=image_set.id,
                    scene_id=scene.id,
                    asin=asin,
                    created_at=now,
                    updated_at=now,
                )
            )
        session.flush()
        return {
            "category_id": category.id,
            "product_id": product.id,
            "sku_code": sku,
            "scene_id": scene.id,
            "scene_name": scene_name,
            "image_set_id": image_set.id,
            "item_id": item.id,
        }


def make_cover_product(database, asset_id: str) -> dict[str, str]:
    now = utcnow()
    with database.session() as session:
        category = Category(
            id=new_id(),
            name=f"封面品类{uuid.uuid4().hex[:6]}",
            name_key=f"cat-{uuid.uuid4().hex}",
            sort_order=0,
            created_at=now,
            updated_at=now,
        )
        session.add(category)
        session.flush()
        product = Product(
            id=new_id(),
            category_id=category.id,
            sku_code=f"SKU-{uuid.uuid4().hex[:8]}",
            product_name="封面产品",
            spec="",
            cover_asset_id=asset_id,
            note="",
            revision=1,
            created_at=now,
            updated_at=now,
        )
        session.add(product)
        session.flush()
        return {"category_id": category.id, "product_id": product.id}


def test_same_bytes_stored_once_and_aliases_accumulate(client, settings, database) -> None:
    data = make_png(96, 64, (11, 22, 33))
    digest = hashlib.sha256(data).hexdigest()

    first = upload_ok(client, [("first.png", data)], initial_status="library")
    second = upload_ok(client, [("second.png", data)])
    third = upload_ok(client, [("first.png", data)])

    asset_id = first["asset_ids"][0]
    assert first["items"][0]["reused"] is False
    assert third["asset_ids"] == [asset_id]

    assert second["items"][0]["reused"] is True
    assert second["items"][0]["alias_added"] is True
    assert second["reused"] == [
        {
            "asset_id": asset_id,
            "file_name": "second.png",
            "trash": False,
            "restore_required": False,
            "alias_added": True,
        }
    ]
    assert third["items"][0]["reused"] is True
    assert third["items"][0]["alias_added"] is False

    listing = client.get("/api/v1/assets").json()["data"]
    assert listing["total"] == 1
    assert listing["items"][0]["id"] == asset_id
    assert listing["items"][0]["content_hash"] == digest

    files = original_files(settings)
    assert len(files) == 1
    stored = settings.root / detail(client, asset_id)["storage_key"]
    assert stored.read_bytes() == data

    with database.session() as session:
        assert int(session.execute(select(func.count()).select_from(Asset)).scalar_one()) == 1
        aliases = list(
            session.execute(
                select(AssetAlias.file_name)
                .where(AssetAlias.asset_id == asset_id)
                .order_by(AssetAlias.created_at, AssetAlias.file_name)
            ).scalars()
        )
    assert aliases == ["first.png", "second.png"]
    assert detail(client, asset_id)["aliases"] == ["first.png", "second.png"]


def test_trashed_hash_hints_restore_instead_of_storing_again(client, settings, database) -> None:
    data = make_png(50, 50, (3, 3, 3))
    first = upload_ok(client, [("original.png", data)], initial_status="library")
    asset_id = first["asset_ids"][0]
    trashed = client.post(f"/api/v1/assets/{asset_id}/trash")
    assert trashed.status_code == 200, trashed.text
    assert trashed.json()["data"]["changed"] is True
    assert len(original_files(settings)) == 1

    duplicate = upload_ok(client, [("copy.png", data)])
    assert duplicate["reused"][0]["asset_id"] == asset_id
    assert duplicate["reused"][0]["trash"] is True
    assert duplicate["reused"][0]["restore_required"] is True
    assert duplicate["items"][0]["status"] == "trash"
    assert client.get("/api/v1/assets").json()["data"]["total"] == 0
    trash_list = client.get("/api/v1/assets", params={"status": "trash"}).json()["data"]
    assert trash_list["total"] == 1
    assert len(original_files(settings)) == 1
    with database.session() as session:
        assert int(session.execute(select(func.count()).select_from(Asset)).scalar_one()) == 1

    restored = client.post(f"/api/v1/assets/{asset_id}/restore")
    assert restored.status_code == 200, restored.text
    assert detail(client, asset_id)["status"] == "library"

    active_again = upload_ok(client, [("again.png", data)])
    assert active_again["reused"][0]["trash"] is False
    assert active_again["reused"][0]["alias_added"] is True


def test_trash_rejected_while_referenced_by_image_set(client, database) -> None:
    data = make_png(30, 20, (1, 2, 3))
    asset_id = upload_ok(client, [("used.png", data)], initial_status="library")["asset_ids"][0]
    chain = make_chain(database, asset_id, sku="SKU-A04-USED")

    response = client.post(f"/api/v1/assets/{asset_id}/trash")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "ASSET_IN_USE"
    assert error["details"]["counts"]["image_set_items"] == 1
    assert error["details"]["image_set_items"][0]["sku_code"] == "SKU-A04-USED"

    with database.session() as session:
        with pytest.raises(Conflict) as excinfo:
            asset_service.trash_asset(session, asset_id=asset_id, actor="test", channel="cli")
    assert excinfo.value.code == "ASSET_IN_USE"

    asset = detail(client, asset_id)
    assert asset["status"] == "library"
    assert asset["usage"]["in_use"] is True
    assert asset["usage"]["image_set_items"][0]["sku_id"] == chain["product_id"]
    assert asset["usage"]["image_set_items"][0]["scene_name"] == chain["scene_name"]

    # 移出组引用（软删 item）后允许软删，并写回收站快照
    with database.session() as session:
        item = session.get(ImageSetItem, chain["item_id"])
        item.removed_at = utcnow()
    trashed = client.post(f"/api/v1/assets/{asset_id}/trash")
    assert trashed.status_code == 200, trashed.text
    assert trashed.json()["data"]["changed"] is True

    with database.session() as session:
        asset_row = session.get(Asset, asset_id)
        assert asset_row.status == "trash"
        assert asset_row.deleted_at is not None
        entry = session.execute(
            select(TrashEntry).where(
                TrashEntry.entity_type == "asset", TrashEntry.entity_id == asset_id
            )
        ).scalar_one()
        snapshot = json_loads(entry.snapshot_json, {})
    assert snapshot["id"] == asset_id
    assert snapshot["original_width"] == 30
    assert snapshot["original_height"] == 20
    assert snapshot["aliases"] == ["used.png"]
    assert entry.restored_at is None


def test_trash_rejected_while_used_as_product_cover(client, database) -> None:
    data = make_png(22, 22, (9, 9, 9))
    asset_id = upload_ok(client, [("cover.png", data)], initial_status="library")["asset_ids"][0]
    cover = make_cover_product(database, asset_id)

    blocked = client.post(f"/api/v1/assets/{asset_id}/trash")
    assert blocked.status_code == 409
    error = blocked.json()["error"]
    assert error["code"] == "ASSET_IN_USE"
    assert error["details"]["cover_products"][0]["sku_id"] == cover["product_id"]

    with database.session() as session:
        product = session.get(Product, cover["product_id"])
        product.cover_asset_id = None
    allowed = client.post(f"/api/v1/assets/{asset_id}/trash")
    assert allowed.status_code == 200, allowed.text
    assert detail(client, asset_id)["status"] == "trash"


def test_restore_returns_previous_status_and_marks_trash_entry(client, settings, database) -> None:
    data = make_png(18, 12, (5, 5, 5))
    asset_id = upload_ok(client, [("ref.png", data)], initial_status="reference")["asset_ids"][0]
    client.post(f"/api/v1/assets/{asset_id}/trash")

    restored = client.post(f"/api/v1/assets/{asset_id}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["data"]["restored_status"] == "reference"
    asset = detail(client, asset_id)
    assert asset["status"] == "reference"
    assert asset["deleted_at"] is None
    with database.session() as session:
        entry = session.execute(
            select(TrashEntry).where(
                TrashEntry.entity_type == "asset", TrashEntry.entity_id == asset_id
            )
        ).scalar_one()
        assert entry.restored_at is not None

    again = client.post(f"/api/v1/assets/{asset_id}/restore")
    assert again.status_code == 200
    assert again.json()["data"]["changed"] is False


def test_removed_image_set_items_are_not_usage(client, database) -> None:
    data = make_png(26, 26, (2, 4, 6))
    asset_id = upload_ok(client, [("removed.png", data)], initial_status="library")["asset_ids"][0]
    chain = make_chain(database, asset_id)
    with database.session() as session:
        item = session.get(ImageSetItem, chain["item_id"])
        item.removed_at = utcnow()

    asset = detail(client, asset_id)
    assert asset["usage"]["in_use"] is False
    assert asset["usage"]["image_set_items"] == []
    trashed = client.post(f"/api/v1/assets/{asset_id}/trash")
    assert trashed.status_code == 200, trashed.text


def test_asset_list_relation_filters(client, database) -> None:
    data = make_png(44, 33, (8, 8, 8))
    asset_id = upload_ok(client, [("filter.png", data)], initial_status="library")["asset_ids"][0]
    chain = make_chain(database, asset_id, asin="B0ABCDEFGH")

    def ids(params: dict[str, Any]) -> set[str]:
        response = client.get("/api/v1/assets", params=params)
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()["data"]["items"]}

    assert ids({"sku_id": chain["product_id"]}) == {asset_id}
    assert ids({"category_id": chain["category_id"]}) == {asset_id}
    assert ids({"scene": chain["scene_name"]}) == {asset_id}
    assert ids({"scene": chain["scene_id"]}) == {asset_id}
    assert ids({"asin": "B0ABCDEFGH"}) == {asset_id}
    assert ids({"asin_state": "has"}) == {asset_id}
    assert ids({"asin_state": "none"}) == set()
    assert ids({"type": "main"}) == {asset_id}
    assert ids({"type": "other"}) == set()
    assert ids({"q": "filter.png"}) == {asset_id}

    invalid_type = client.get("/api/v1/assets", params={"type": "bogus"})
    assert invalid_type.status_code == 422
    assert invalid_type.json()["error"]["code"] == "INVALID_ITEM_TYPE"
    invalid_asin_state = client.get("/api/v1/assets", params={"asin_state": "bogus"})
    assert invalid_asin_state.status_code == 422


def test_duplicate_alias_is_not_repeated(client, database) -> None:
    data = make_png(31, 17, (4, 5, 6))
    upload_ok(client, [("same.png", data)], initial_status="library")
    upload_ok(client, [("same.png", data)])
    upload_ok(client, [("same.png", data)])
    with database.session() as session:
        asset_id = session.execute(select(Asset.id)).scalar_one()
        alias_count = int(
            session.execute(
                select(func.count())
                .select_from(AssetAlias)
                .where(AssetAlias.asset_id == asset_id)
            ).scalar_one()
        )
    assert alias_count == 1
    assert detail(client, asset_id)["aliases"] == ["same.png"]

"""A04 上传 API 集成测试：真实格式/尺寸/EXIF、缩略图、大小/像素/批量限制、路径穿越、删除保护。"""

from __future__ import annotations

import hashlib
import io
import os
from typing import Any

from PIL import Image
from sqlalchemy import select

from backend.app.api.envelope import json_loads
from backend.app.db.models import Asset, Job
from backend.app.infra import thumbnails
from backend.app.infra.storage import sha256_file
from backend.app.worker.runner import run_pending_once


def make_png(width: int = 80, height: int = 40, color: tuple[int, int, int] = (10, 20, 30)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def make_jpeg(width: int = 80, height: int = 40, orientation: int | None = None) -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", (width, height), (180, 40, 40))
    if orientation is None:
        image.save(buffer, format="JPEG", quality=90)
    else:
        exif = Image.Exif()
        exif[274] = orientation
        image.save(buffer, format="JPEG", quality=90, exif=exif)
    return buffer.getvalue()


def make_webp(width: int = 60, height: int = 30) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (20, 90, 200)).save(buffer, format="WEBP")
    return buffer.getvalue()


def make_gif() -> bytes:
    buffer = io.BytesIO()
    Image.new("P", (10, 10)).save(buffer, format="GIF")
    return buffer.getvalue()


def noisy_png(size: int = 128) -> bytes:
    buffer = io.BytesIO()
    Image.frombytes("RGB", (size, size), os.urandom(size * size * 3)).save(buffer, format="PNG")
    return buffer.getvalue()


def upload(client, files: list[tuple[str, bytes]], *, initial_status: str | None = None, tags=None):
    form: dict[str, Any] = {}
    if initial_status is not None:
        form["initial_status"] = initial_status
    if tags:
        form["tags"] = tags
    return client.post(
        "/api/v1/assets/uploads",
        files=[("files", (name, content, "application/octet-stream")) for name, content in files],
        data=form,
    )


def upload_ok(client, files: list[tuple[str, bytes]], *, initial_status: str | None = None, tags=None) -> dict:
    response = upload(client, files, initial_status=initial_status, tags=tags)
    body = response.json()
    assert response.status_code == 200, body
    assert body["ok"] is True, body
    return body["data"]


def detail(client, asset_id: str) -> dict:
    response = client.get(f"/api/v1/assets/{asset_id}")
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_upload_png_real_dimensions_hash_and_thumbnail(client, settings) -> None:
    data = make_png(80, 40)
    payload = upload_ok(client, [("测试图.png", data)], initial_status="library", tags=["海报", "新品"])
    assert payload["failed"] == []
    assert payload["reused"] == []
    assert payload["asset_ids"] and len(payload["asset_ids"]) == 1
    asset_id = payload["asset_ids"][0]

    asset = detail(client, asset_id)
    assert (asset["original_width"], asset["original_height"]) == (80, 40)
    assert (asset["display_width"], asset["display_height"]) == (80, 40)
    assert asset["mime_type"] == "image/png"
    assert asset["content_hash"] == hashlib.sha256(data).hexdigest()
    assert asset["status"] == "library"
    assert asset["aliases"] == ["测试图.png"]
    assert {tag["name"] for tag in asset["tags"]} == {"海报", "新品"}
    assert asset["thumbnail_state"] == "ready"

    digest = hashlib.sha256(data).hexdigest()
    assert asset["storage_key"] == f"originals/{digest[:2]}/{digest}.png"
    stored = settings.root / asset["storage_key"]
    assert stored.is_file()
    assert stored.read_bytes() == data
    assert sha256_file(stored) == digest

    file_response = client.get(asset["file_url"])
    assert file_response.status_code == 200
    assert file_response.headers["content-type"].startswith("image/png")
    assert file_response.content == data

    thumbnail_response = client.get(asset["thumbnail_url"])
    assert thumbnail_response.status_code == 200, thumbnail_response.text
    assert "image/webp" in thumbnail_response.headers["content-type"]
    with Image.open(io.BytesIO(thumbnail_response.content)) as thumbnail:
        assert thumbnail.format == "WEBP"
        assert thumbnail.size == (80, 40)  # 不放大
    assert not list(settings.tmp_dir.glob("upload-*.part"))


def test_upload_multiple_formats_in_one_batch(client) -> None:
    payload = upload_ok(
        client,
        [("a.jpg", make_jpeg(60, 30)), ("b.webp", make_webp(50, 25)), ("c.png", make_png(30, 20))],
    )
    assert payload["succeeded"] == 3
    assert payload["failed"] == []
    assert len(payload["asset_ids"]) == 3
    mimes = {detail(client, asset_id)["mime_type"] for asset_id in payload["asset_ids"]}
    assert mimes == {"image/jpeg", "image/webp", "image/png"}
    assert payload["thumbnail"] == {"ready": 3, "failed": 0, "pending": 0}


def test_exif_orientation_applies_to_display_and_thumbnail(client) -> None:
    data = make_jpeg(800, 400, orientation=6)
    payload = upload_ok(client, [("rotated.jpg", data)])
    asset = detail(client, payload["asset_ids"][0])
    assert (asset["original_width"], asset["original_height"]) == (800, 400)
    assert (asset["display_width"], asset["display_height"]) == (400, 800)
    thumbnail_response = client.get(asset["thumbnail_url"])
    assert thumbnail_response.status_code == 200
    with Image.open(io.BytesIO(thumbnail_response.content)) as thumbnail:
        assert thumbnail.size == (320, 640)


def test_thumbnail_keeps_aspect_ratio_without_upscale(client) -> None:
    payload = upload_ok(
        client,
        [("wide.png", make_png(1280, 800)), ("tiny.png", make_png(100, 50, (1, 1, 1)))],
    )
    expected = {(640, 400), (100, 50)}
    actual = set()
    for asset_id in payload["asset_ids"]:
        asset = detail(client, asset_id)
        response = client.get(asset["thumbnail_url"])
        assert response.status_code == 200
        with Image.open(io.BytesIO(response.content)) as thumbnail:
            actual.add(thumbnail.size)
    assert actual == expected


def test_reject_fake_unsupported_oversized_and_too_many_pixels(client, settings) -> None:
    fake = b"this is not an image"
    payload = upload_ok(
        client,
        [("fake.png", fake), ("anim.gif", make_gif()), ("good.png", make_png(20, 10))],
    )
    failed = {item["file_name"]: item["code"] for item in payload["failed"]}
    assert failed == {"fake.png": "INVALID_IMAGE", "anim.gif": "UNSUPPORTED_MEDIA"}
    assert payload["succeeded"] == 1
    assert len(payload["asset_ids"]) == 1
    assert not list(settings.tmp_dir.glob("upload-*.part"))

    # 单文件大小上限
    settings.max_upload_bytes = 512
    oversized = upload_ok(client, [("big.png", noisy_png(128))])
    assert oversized["succeeded"] == 0
    assert oversized["failed"][0]["code"] == "FILE_TOO_LARGE"

    # 像素上限（用可配置阈值代替真实 100MP 大图）
    settings.max_upload_bytes = 100 * 1024 * 1024
    settings.max_image_pixels = 100
    too_many = upload_ok(client, [("pixels.png", make_png(80, 40))])
    assert too_many["failed"][0]["code"] == "IMAGE_TOO_MANY_PIXELS"

    # 失败文件不落库、不落盘
    assert len(detail(client, payload["asset_ids"][0])["aliases"]) == 1
    original_files = [item for item in settings.originals_dir.rglob("*") if item.is_file()]
    assert len(original_files) == 1


def test_reject_empty_file_and_batch_limits(client, settings) -> None:
    empty = upload_ok(client, [("empty.png", b"")])
    assert empty["failed"][0]["code"] == "EMPTY_FILE"

    settings.max_batch_files = 1
    response = upload(client, [("a.png", make_png()), ("b.png", make_png(30, 20))])
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "TOO_MANY_FILES"

    missing = client.post("/api/v1/assets/uploads")
    assert missing.status_code == 422


def test_thumbnail_failure_is_retryable_via_job(client, settings, database, monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise RuntimeError("simulated thumbnail failure")

    monkeypatch.setattr(thumbnails, "generate_thumbnail", boom)
    data = make_png(40, 20)
    payload = upload_ok(client, [("retry.png", data)])
    asset_id = payload["asset_ids"][0]
    assert payload["items"][0]["thumbnail"]["state"] == "failed"
    asset = detail(client, asset_id)
    assert asset["thumbnail_state"] == "failed"

    with database.session() as session:
        jobs = list(
            session.execute(
                select(Job).where(Job.kind == "thumbnail", Job.status == "queued")
            ).scalars()
        )
    assert len(jobs) == 1
    assert json_loads(jobs[0].payload_json, {})["asset_id"] == asset_id

    not_ready = client.get(asset["thumbnail_url"])
    assert not_ready.status_code == 409
    assert not_ready.json()["error"]["code"] == "THUMBNAIL_NOT_READY"

    # 同 hash 再次上传仍复用且不重复排队
    again = upload_ok(client, [("retry-2.png", data)])
    assert again["reused"][0]["asset_id"] == asset_id
    with database.session() as session:
        active_jobs = list(
            session.execute(
                select(Job).where(Job.kind == "thumbnail", Job.status.in_(("queued", "running")))
            ).scalars()
        )
    assert len(active_jobs) == 1

    # 恢复真实生成函数后 runner 重试成功
    monkeypatch.undo()
    processed = run_pending_once(database, settings)
    assert processed >= 1
    asset = detail(client, asset_id)
    assert asset["thumbnail_state"] == "ready"
    ready = client.get(asset["thumbnail_url"])
    assert ready.status_code == 200
    with Image.open(io.BytesIO(ready.content)) as thumbnail:
        assert thumbnail.size == (40, 20)


def test_list_assets_filters_and_pagination(client) -> None:
    first = upload_ok(client, [("海报素材.png", make_png(40, 40))], tags=["海报"])["asset_ids"][0]
    second = upload_ok(client, [("参考素材.png", make_png(41, 41))], tags=["参考"])["asset_ids"][0]
    upload_ok(client, [("未归类.png", make_png(42, 42))])

    everything = client.get("/api/v1/assets").json()["data"]
    assert everything["total"] == 3
    assert len(everything["items"]) == 3

    by_name = client.get("/api/v1/assets", params={"q": "海报"}).json()["data"]
    assert by_name["total"] == 1
    assert by_name["items"][0]["id"] == first

    tag_id = detail(client, first)["tags"][0]["id"]
    any_tag = client.get("/api/v1/assets", params={"tag_ids": tag_id, "tag_mode": "any"}).json()["data"]
    assert {item["id"] for item in any_tag["items"]} == {first}
    none_tag = client.get("/api/v1/assets", params={"tag_ids": tag_id, "tag_mode": "none"}).json()["data"]
    assert second in {item["id"] for item in none_tag["items"]}
    assert first not in {item["id"] for item in none_tag["items"]}

    page = client.get("/api/v1/assets", params={"limit": 1, "offset": 1}).json()["data"]
    assert page["total"] == 3
    assert len(page["items"]) == 1
    assert page["limit"] == 1 and page["offset"] == 1

    assert client.get("/api/v1/assets", params={"limit": 101}).status_code == 422
    invalid_status = client.get("/api/v1/assets", params={"status": "nope"})
    assert invalid_status.status_code == 422
    assert invalid_status.json()["error"]["code"] == "INVALID_STATUS"


def test_original_file_route_blocks_path_traversal(client, settings, database) -> None:
    payload = upload_ok(client, [("safe.png", make_png(20, 20))])
    asset_id = payload["asset_ids"][0]
    secret = settings.root / "secret.txt"
    secret.write_bytes(b"do-not-serve")

    with database.session() as session:
        asset = session.get(Asset, asset_id)
        asset.storage_key = "../secret.txt"
    response = client.get(f"/api/v1/assets/{asset_id}/file")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_STORAGE_PATH"

    with database.session() as session:
        asset = session.get(Asset, asset_id)
        asset.storage_key = str(secret)
    absolute = client.get(f"/api/v1/assets/{asset_id}/file")
    assert absolute.status_code == 400
    assert absolute.json()["error"]["code"] == "INVALID_STORAGE_PATH"


def test_delete_guard_keeps_original_file(client, settings) -> None:
    payload = upload_ok(client, [("keep.png", make_png(24, 24))])
    asset_id = payload["asset_ids"][0]
    asset = detail(client, asset_id)
    stored = settings.root / asset["storage_key"]

    response = client.delete(f"/api/v1/assets/{asset_id}")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "PERMANENT_DELETE_FORBIDDEN"
    assert stored.is_file()
    assert detail(client, asset_id)["status"] == asset["status"]


def test_assets_require_auth(client) -> None:
    anonymous = {"Authorization": ""}
    assert client.get("/api/v1/assets", headers=anonymous).status_code == 401
    response = client.post(
        "/api/v1/assets/uploads",
        headers=anonymous,
        files=[("a.png", ("a.png", make_png(), "image/png"))],
    )
    assert response.status_code == 401


def test_thumbnail_missing_waits_with_recognizable_code(client, settings, database) -> None:
    payload = upload_ok(client, [("pending.png", make_png(30, 30))])
    asset_id = payload["asset_ids"][0]
    with database.session() as session:
        asset = session.get(Asset, asset_id)
        asset.thumbnail_state = "pending"
        asset.thumbnail_key = None
        session.flush()
    response = client.get(f"/api/v1/assets/{asset_id}/thumbnail")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "THUMBNAIL_NOT_READY"
    assert response.json()["error"].get("details", {}).get("state") == "pending"


def test_unknown_asset_returns_not_found(client) -> None:
    missing = client.get("/api/v1/assets/not-a-real-id")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "ASSET_NOT_FOUND"


def test_upload_initial_status_validation(client) -> None:
    response = upload(client, [("x.png", make_png())], initial_status="trash")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_STATUS"


def test_upload_creates_audit_entry(client, database) -> None:
    from backend.app.db.models import AuditLog

    payload = upload_ok(client, [("audit.png", make_png(12, 12))])
    with database.session() as session:
        rows = list(session.execute(select(AuditLog).where(AuditLog.operation == "asset.upload")).scalars())
    assert len(rows) == 1
    assert rows[0].target_json.find(payload["asset_ids"][0]) >= 0


def test_restore_retries_thumbnail_for_trashed_upload(client, database) -> None:
    payload = upload_ok(client, [("restore-me.png", make_png(16, 8))], initial_status="library")
    asset_id = payload["asset_ids"][0]
    client.post(f"/api/v1/assets/{asset_id}/trash")
    with database.session() as session:
        asset = session.get(Asset, asset_id)
        assert asset.status == "trash"
        # 模拟缩略图文件在回收站期间丢失，恢复时应尝试重建
        asset.thumbnail_state = "failed"
        asset.thumbnail_key = None
        session.flush()
    restored = client.post(f"/api/v1/assets/{asset_id}/restore")
    assert restored.status_code == 200, restored.text
    asset = detail(client, asset_id)
    assert asset["status"] == "library"
    assert asset["thumbnail_state"] == "ready"



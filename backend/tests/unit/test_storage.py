"""A04 存储单元测试：内容寻址、原子落盘、路径安全、staging 上限、图片探测、缩略图。"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest
from PIL import Image

from backend.app.errors import AppError, BadRequest, Conflict, Invalid
from backend.app.infra import thumbnails
from backend.app.infra.storage import StorageService, probe_image, sha256_file


def make_png(width: int = 80, height: int = 40, color: tuple[int, int, int] = (10, 20, 30)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def make_jpeg(width: int = 80, height: int = 40, orientation: int | None = None) -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", (width, height), (200, 30, 30))
    if orientation is None:
        image.save(buffer, format="JPEG", quality=90)
    else:
        exif = Image.Exif()
        exif[274] = orientation
        image.save(buffer, format="JPEG", quality=90, exif=exif)
    return buffer.getvalue()


def make_gif() -> bytes:
    buffer = io.BytesIO()
    Image.new("P", (10, 10)).save(buffer, format="GIF")
    return buffer.getvalue()


@pytest.fixture()
def storage(settings) -> StorageService:
    service = StorageService(settings)
    service.ensure_dirs()
    return service


def commit_bytes(storage: StorageService, data: bytes, image_format: str = "PNG") -> str:
    staged = storage.stage_stream(io.BytesIO(data))
    key, _created = storage.commit_original(staged, image_format)
    return key


def test_stage_stream_hashes_and_sizes(storage: StorageService) -> None:
    data = make_png()
    staged = storage.stage_stream(io.BytesIO(data))
    try:
        assert staged.sha256 == hashlib.sha256(data).hexdigest()
        assert staged.byte_size == len(data)
        assert staged.path.is_file()
        assert staged.path.read_bytes() == data
    finally:
        staged.discard()
    assert not staged.path.exists()


def test_commit_content_addressed_and_deduplicated(storage: StorageService) -> None:
    data = make_png(120, 60)
    digest = hashlib.sha256(data).hexdigest()
    key, created = storage.commit_original(storage.stage_stream(io.BytesIO(data)), "PNG")
    assert created is True
    assert key == f"originals/{digest[:2]}/{digest}.png"
    path = storage.original_path(key)
    assert path.is_file()
    assert path.read_bytes() == data
    assert sha256_file(path) == digest

    key_again, created_again = storage.commit_original(storage.stage_stream(io.BytesIO(data)), "PNG")
    assert created_again is False
    assert key_again == key
    files = [item for item in storage.originals_dir.rglob("*") if item.is_file()]
    assert files == [path]


def test_commit_refuses_to_overwrite_different_content(storage: StorageService) -> None:
    data = make_png(30, 30, (1, 2, 3))
    key = commit_bytes(storage, data)
    target = storage.original_path(key)
    target.write_bytes(b"tampered-original")

    with pytest.raises(Conflict) as excinfo:
        storage.commit_original(storage.stage_stream(io.BytesIO(data)), "PNG")
    assert excinfo.value.code == "STORAGE_INTEGRITY_ERROR"
    assert target.read_bytes() == b"tampered-original"
    # staging 已被清理，不留下临时文件
    assert not list(storage.tmp_dir.glob("upload-*.part"))


def test_resolve_rejects_path_traversal_and_wrong_media_dir(storage: StorageService) -> None:
    digest = "a" * 64
    valid = storage.original_rel_key(digest, "JPEG")
    assert valid == f"originals/{digest[:2]}/{digest}.jpg"
    assert storage.original_path(valid) == storage.originals_dir / digest[:2] / f"{digest}.jpg"

    for bad_key in (
        "../secret.txt",
        "originals/aa/../../secret.txt",
        "originals",
        str(storage.root / "originals" / "aa" / "x.png"),
        "thumbnails/aa/x-thumb-v1.webp",
    ):
        with pytest.raises(BadRequest) as excinfo:
            storage.original_path(bad_key)
        assert excinfo.value.code == "INVALID_STORAGE_PATH"


def test_staging_writer_enforces_max_bytes_and_cleans(storage: StorageService) -> None:
    writer = storage.staging_writer(max_bytes=16)
    path = writer.path
    with pytest.raises(AppError) as excinfo:
        writer.write(b"x" * 20)
    assert excinfo.value.code == "FILE_TOO_LARGE"
    assert not path.exists()


def test_staging_writer_abort_cleans(storage: StorageService) -> None:
    writer = storage.staging_writer()
    writer.write(b"partial")
    path = writer.path
    assert path.exists()
    writer.abort()
    assert not path.exists()


def test_probe_detects_real_format_and_rejects_fake(storage: StorageService, tmp_path: Path) -> None:
    png_path = tmp_path / "disguised.dat"
    png_path.write_bytes(make_png(64, 32))
    probe = probe_image(png_path, max_pixels=100_000_000)
    assert probe.format == "PNG"
    assert probe.mime_type == "image/png"
    assert probe.extension == "png"
    assert (probe.original_width, probe.original_height) == (64, 32)
    assert (probe.display_width, probe.display_height) == (64, 32)

    fake = tmp_path / "fake.png"
    fake.write_bytes(b"definitely not an image")
    with pytest.raises(Invalid) as fake_error:
        probe_image(fake, max_pixels=100_000_000)
    assert fake_error.value.code == "INVALID_IMAGE"

    gif = tmp_path / "anim.gif"
    gif.write_bytes(make_gif())
    with pytest.raises(AppError) as unsupported:
        probe_image(gif, max_pixels=100_000_000)
    assert unsupported.value.code == "UNSUPPORTED_MEDIA"

    with pytest.raises(Invalid) as pixels:
        probe_image(png_path, max_pixels=100)
    assert pixels.value.code == "IMAGE_TOO_MANY_PIXELS"


def test_probe_applies_exif_orientation_to_display_size(tmp_path: Path) -> None:
    path = tmp_path / "rotated.jpg"
    path.write_bytes(make_jpeg(40, 20, orientation=6))
    probe = probe_image(path, max_pixels=100_000_000)
    assert (probe.original_width, probe.original_height) == (40, 20)
    # orientation=6 表示需要顺时针旋转 90° 显示，显示宽高与像素宽高互换
    assert (probe.display_width, probe.display_height) == (20, 40)
    assert probe.orientation == 6


def test_thumbnail_preserves_ratio_and_does_not_upscale(storage: StorageService, settings) -> None:
    key = commit_bytes(storage, make_png(1280, 800))
    rel = thumbnails.generate_thumbnail(
        storage, storage_key=key, content_hash=key.split("/")[-1].split(".")[0], settings=settings
    )
    assert rel.endswith("-thumb-v1.webp")
    assert rel.startswith("thumbnails/")
    with Image.open(storage.thumbnail_path(rel)) as thumbnail:
        assert thumbnail.format == "WEBP"
        assert thumbnail.size == (640, 400)

    small_key = commit_bytes(storage, make_png(100, 50, (5, 5, 5)))
    small_rel = thumbnails.generate_thumbnail(
        storage, storage_key=small_key, content_hash=small_key.split("/")[-1].split(".")[0], settings=settings
    )
    with Image.open(storage.thumbnail_path(small_rel)) as thumbnail:
        assert thumbnail.size == (100, 50)


def test_thumbnail_uses_exif_display_orientation(storage: StorageService, settings) -> None:
    data = make_jpeg(800, 400, orientation=6)
    key = commit_bytes(storage, data, "JPEG")
    rel = thumbnails.generate_thumbnail(
        storage, storage_key=key, content_hash=key.split("/")[-1].split(".")[0], settings=settings
    )
    with Image.open(storage.thumbnail_path(rel)) as thumbnail:
        # 显示方向 400x800，最长边缩到 640 → 320x640
        assert thumbnail.size == (320, 640)

"""缩略图生成：最长边 640（可配置）WebP，保持 EXIF 显示方向与比例，不放大、不裁剪。"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from backend.app.config import Settings
from backend.app.errors import Invalid
from backend.app.infra.storage.service import StorageService

THUMBNAIL_VERSION = "1"


def thumbnail_rel_key(content_hash: str) -> str:
    if len(content_hash) != 64 or any(ch not in "0123456789abcdef" for ch in content_hash):
        raise Invalid("INVALID_CONTENT_HASH", "内容 hash 必须是 64 位小写十六进制")
    return f"thumbnails/{content_hash[:2]}/{content_hash}-thumb-v{THUMBNAIL_VERSION}.webp"


def _normalize_mode(image: Image.Image) -> Image.Image:
    has_alpha = image.mode in {"RGBA", "LA", "PA"} or (
        image.mode == "P" and "transparency" in image.info
    )
    if has_alpha:
        return image.convert("RGBA")
    if image.mode != "RGB":
        return image.convert("RGB")
    return image


def generate_thumbnail(
    storage: StorageService,
    *,
    storage_key: str,
    content_hash: str,
    settings: Settings,
) -> str:
    """生成（或复用已存在）缩略图，返回 thumbnails 相对 key。

    源图必须已通过 content-addressed 存储落盘；失败抛出业务异常，由调用方标记
    ``thumbnail_state='failed'`` 并排队重试。
    """
    rel_key = thumbnail_rel_key(content_hash)
    target = storage.thumbnail_path(rel_key)
    if target.is_file() and target.stat().st_size > 0:
        return rel_key

    source = storage.original_path(storage_key)
    if not source.is_file():
        raise Invalid("ASSET_FILE_MISSING", "原图文件缺失，无法生成缩略图", storage_key=storage_key)

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path = storage.tmp_dir / f"thumb-{uuid.uuid4().hex}.part"
    try:
        with Image.open(source) as image:
            displayed = ImageOps.exif_transpose(image)
            prepared = _normalize_mode(displayed)
            edge = max(1, int(settings.thumbnail_max_edge))
            prepared.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            prepared.save(
                tmp_path,
                format="WEBP",
                quality=int(settings.thumbnail_quality),
                method=4,
            )
        os.replace(tmp_path, target)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        raise Invalid("THUMBNAIL_GENERATION_FAILED", "缩略图生成失败", reason=str(exc)) from exc
    if not target.is_file() or target.stat().st_size == 0:  # pragma: no cover - os.replace 后正常存在
        raise Invalid("THUMBNAIL_GENERATION_FAILED", "缩略图写入后不存在")
    return rel_key

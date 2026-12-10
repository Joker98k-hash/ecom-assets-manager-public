"""图片真实格式/像素探测（Pillow），不信任扩展名与 Content-Type。

同时计算 EXIF 显示方向下的 ``display_width/display_height``，原文件不转码。
P0 只允许 JPEG/PNG/WebP；初始 100 MP 上限由 ``settings.max_image_pixels`` 控制。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from backend.app.errors import INVALID_IMAGE, UNSUPPORTED_MEDIA, AppError, Invalid
from backend.app.infra.storage.service import FORMAT_EXTENSIONS, FORMAT_MIME_TYPES

SUPPORTED_FORMATS = frozenset(FORMAT_EXTENSIONS)

# EXIF orientation 5-8 需要交换宽高才能得到真实显示方向尺寸。
_SWAP_ORIENTATIONS = frozenset({5, 6, 7, 8})


@dataclass(frozen=True)
class ImageProbe:
    format: str
    mime_type: str
    extension: str
    original_width: int
    original_height: int
    display_width: int
    display_height: int
    orientation: int


def _open_without_bomb_shield(path: Path) -> Image.Image:
    """打开图片头；像素上限由本模块按 settings 判断（Pillow 默认阈值低于 100MP）。"""
    saved_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = None
    try:
        return Image.open(path)
    finally:
        Image.MAX_IMAGE_PIXELS = saved_limit


def probe_image(path: Path, *, max_pixels: int) -> ImageProbe:
    if not path.is_file():
        raise Invalid(INVALID_IMAGE, "上传内容为空或文件不存在")
    try:
        with _open_without_bomb_shield(path) as image:
            image_format = (image.format or "").upper()
            if image_format not in SUPPORTED_FORMATS:
                raise AppError(
                    UNSUPPORTED_MEDIA,
                    f"不支持的图片格式 {image_format or 'unknown'}，仅支持 JPEG/PNG/WebP",
                    status_code=422,
                    details={"format": image_format or None},
                )
            width, height = image.size
            if width <= 0 or height <= 0:
                raise Invalid(INVALID_IMAGE, "图片尺寸无效")
            if max_pixels and width * height > int(max_pixels):
                raise Invalid(
                    "IMAGE_TOO_MANY_PIXELS",
                    f"图片像素数 {width * height} 超过上限 {int(max_pixels)}",
                    width=width,
                    height=height,
                    max_image_pixels=int(max_pixels),
                )
            # verify() 检测损坏文件（假扩展名/截断数据），之后需要重新打开读取 EXIF。
            image.verify()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise Invalid(INVALID_IMAGE, "文件不是有效图片", reason=str(exc)) from exc

    try:
        with _open_without_bomb_shield(path) as image:
            orientation = int(image.getexif().get(274, 1) or 1)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:  # pragma: no cover - verify 已拦截
        raise Invalid(INVALID_IMAGE, "文件不是有效图片", reason=str(exc)) from exc

    if orientation in _SWAP_ORIENTATIONS:
        display_width, display_height = height, width
    else:
        display_width, display_height = width, height
    return ImageProbe(
        format=image_format,
        mime_type=FORMAT_MIME_TYPES[image_format],
        extension=FORMAT_EXTENSIONS[image_format],
        original_width=width,
        original_height=height,
        display_width=display_width,
        display_height=display_height,
        orientation=orientation,
    )

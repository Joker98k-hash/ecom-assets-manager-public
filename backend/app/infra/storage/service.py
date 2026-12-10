"""内容寻址原图存储：受控 staging、流式 SHA-256、原子落盘、安全相对路径。

设计（实施方案 §4）：
- 原图只按内容 hash 保存为 ``originals/ab/<sha256>.<ext>``，不使用用户文件名；
- 上传先写 ``tmp/upload-*.part`` staging，校验通过后用 ``os.replace`` 原子进入目标；
- 目标已存在时必须内容一致才复用，绝不覆盖异内容；
- 所有 DB 中的相对 key 都必须解析在 data root 的 originals/ 子目录内，防路径穿越。
"""

from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from backend.app.config import Settings
from backend.app.errors import FILE_TOO_LARGE, AppError, BadRequest, Conflict

CHUNK_SIZE = 1024 * 1024

# Pillow 实际格式 → 存储扩展名/媒体类型（不信任上传扩展名与 Content-Type）。
FORMAT_EXTENSIONS: dict[str, str] = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
FORMAT_MIME_TYPES: dict[str, str] = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class StagedFile:
    path: Path
    sha256: str
    byte_size: int

    def discard(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


class StagingWriter:
    """边写边算 hash 的 staging 文件写入器；超限/失败自动清理。"""

    def __init__(self, storage: StorageService, *, max_bytes: int | None = None) -> None:
        self._storage = storage
        self._max_bytes = max_bytes
        self._digest = hashlib.sha256()
        self._size = 0
        self._closed = False
        self.path = storage.new_staging_path()
        self._handle = self.path.open("wb")

    def write(self, chunk: bytes) -> None:
        if self._closed:
            raise RuntimeError("staging writer already closed")
        if not chunk:
            return
        self._size += len(chunk)
        if self._max_bytes is not None and self._size > self._max_bytes:
            limit = self._max_bytes
            self.abort()
            raise AppError(
                FILE_TOO_LARGE,
                f"文件超过单文件上限 {limit} 字节",
                status_code=413,
                details={"max_upload_bytes": limit, "received_bytes": self._size},
            )
        self._handle.write(chunk)
        self._digest.update(chunk)

    def finish(self) -> StagedFile:
        if self._closed:
            raise RuntimeError("staging writer already closed")
        self._handle.flush()
        os.fsync(self._handle.fileno())
        self._handle.close()
        self._closed = True
        return StagedFile(path=self.path, sha256=self._digest.hexdigest(), byte_size=self._size)

    def abort(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._handle.close()
        except OSError:
            pass
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def __enter__(self) -> StagingWriter:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None:
            self.abort()


class StorageService:
    """按 hash 管理 originals，并提供受控路径解析。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    # ---- 路径 ----
    @property
    def root(self) -> Path:
        return self.settings.root

    @property
    def originals_dir(self) -> Path:
        return self.settings.originals_dir

    @property
    def thumbnails_dir(self) -> Path:
        return self.settings.thumbnails_dir

    @property
    def tmp_dir(self) -> Path:
        return self.settings.tmp_dir

    def ensure_dirs(self) -> None:
        for directory in (self.originals_dir, self.thumbnails_dir, self.tmp_dir):
            directory.mkdir(parents=True, exist_ok=True)

    def new_staging_path(self) -> Path:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        return self.tmp_dir / f"upload-{uuid.uuid4().hex}.part"

    def staging_writer(self, *, max_bytes: int | None = None) -> StagingWriter:
        return StagingWriter(self, max_bytes=max_bytes)

    def stage_stream(self, reader: BinaryIO, *, max_bytes: int | None = None) -> StagedFile:
        writer = StagingWriter(self, max_bytes=max_bytes)
        try:
            while chunk := reader.read(CHUNK_SIZE):
                writer.write(chunk)
        except BaseException:
            writer.abort()
            raise
        return writer.finish()

    # ---- key / path ----
    @staticmethod
    def original_rel_key(content_hash: str, image_format: str) -> str:
        if len(content_hash) != 64 or any(ch not in "0123456789abcdef" for ch in content_hash):
            raise BadRequest("INVALID_CONTENT_HASH", "内容 hash 必须是 64 位小写十六进制")
        ext = FORMAT_EXTENSIONS.get(image_format.upper())
        if ext is None:
            raise AppError("UNSUPPORTED_MEDIA", f"不支持的图片格式: {image_format}", status_code=422)
        return f"originals/{content_hash[:2]}/{content_hash}.{ext}"

    def resolve_rel_key(self, rel_key: str | os.PathLike[str]) -> Path:
        """把 DB 中的相对 key 解析为 data root 内的绝对路径；非法路径直接拒绝。"""
        raw = str(rel_key or "").strip().replace("\\", "/")
        if not raw:
            raise BadRequest("INVALID_STORAGE_PATH", "存储路径为空")
        candidate = Path(raw)
        if candidate.is_absolute() or candidate.drive:
            raise BadRequest("INVALID_STORAGE_PATH", "存储路径不允许是绝对路径", storage_key=raw)
        if any(part == ".." for part in candidate.parts):
            raise BadRequest("INVALID_STORAGE_PATH", "存储路径不允许包含上跳目录", storage_key=raw)
        root = self.root.resolve()
        resolved = (root / candidate).resolve()
        if resolved != root and root not in resolved.parents:
            raise BadRequest("INVALID_STORAGE_PATH", "存储路径超出数据目录", storage_key=raw)
        return resolved

    def _resolve_inside(self, rel_key: str, base: Path) -> Path:
        resolved = self.resolve_rel_key(rel_key)
        base_resolved = base.resolve()
        if base_resolved not in resolved.parents:
            raise BadRequest("INVALID_STORAGE_PATH", "存储路径不在允许的媒体目录内", storage_key=str(rel_key))
        return resolved

    def original_path(self, storage_key: str) -> Path:
        return self._resolve_inside(storage_key, self.originals_dir)

    def thumbnail_path(self, thumbnail_key: str) -> Path:
        return self._resolve_inside(thumbnail_key, self.thumbnails_dir)

    # ---- 写入/复用 ----
    def commit_original(self, staged: StagedFile, image_format: str) -> tuple[str, bool]:
        """把 staging 原子移动到内容寻址位置。

        返回 ``(storage_key, created)``；目标已存在时必须 hash 一致才复用，
        异内容绝不覆盖（抛 ``STORAGE_INTEGRITY_ERROR``）。
        """
        rel_key = self.original_rel_key(staged.sha256, image_format)
        target = self.original_path(rel_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            existing_hash = sha256_file(target)
            staged.discard()
            if existing_hash != staged.sha256:
                raise Conflict(
                    "STORAGE_INTEGRITY_ERROR",
                    "目标原图已存在但内容不一致，拒绝覆盖",
                    storage_key=rel_key,
                    expected_hash=staged.sha256,
                    actual_hash=existing_hash,
                )
            return rel_key, False
        os.replace(staged.path, target)
        actual_hash = sha256_file(target)
        if actual_hash != staged.sha256:
            try:
                target.unlink()
            except FileNotFoundError:
                pass
            raise Conflict("STORAGE_INTEGRITY_ERROR", "原图写入后 hash 校验失败", storage_key=rel_key)
        return rel_key, True

    def verify_original(self, storage_key: str, expected_hash: str) -> bool:
        try:
            path = self.original_path(storage_key)
        except AppError:
            return False
        return path.is_file() and sha256_file(path) == expected_hash

    def delete_original(self, storage_key: str) -> None:
        """仅用于事务失败回滚刚写入的原图；不做永久删除业务操作。"""
        try:
            path = self.original_path(storage_key)
        except AppError:
            return
        try:
            path.unlink()
        except FileNotFoundError:
            pass

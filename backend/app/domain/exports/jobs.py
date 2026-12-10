"""导出作业处理器：ZIP 打包与 A+ 双端长图（在 job runner 中执行，不占 DB 写事务）。"""

from __future__ import annotations

import hashlib
import os
import uuid
import zipfile
from pathlib import Path

from backend.app.config import Settings
from backend.app.domain.exports.service import (
    _sha256_file,
    group_export_label,
    manifest_csv,
    resolve_original_path,
    safe_segment,
    sanitize_zip_path,
    zip_filename,
)
from backend.app.worker.registry import JobContext, register_handler


def _output_dir(settings: Settings, job_id: str) -> Path:
    target = Path(settings.exports_dir) / job_id
    target.mkdir(parents=True, exist_ok=True)
    return target


def _group_folder(group: dict) -> str:
    asin_part = group_export_label(group)
    return sanitize_zip_path(
        safe_segment(f"{group['sku_code']}_{group['scene_name']}_{asin_part}", max_length=160, fallback="组")
    )


def _build_zip(settings: Settings, job_id: str, payload: dict) -> dict:
    groups = payload.get("groups") or []
    if not groups:
        raise ValueError("groups 为空")
    file_count = 0
    total_bytes = 0
    output_dir = _output_dir(settings, job_id)
    export_time = __import__("datetime").datetime.now().isoformat()
    if len(groups) == 1:
        zip_name = zip_filename(groups[0], export_time)
    else:
        stamp = export_time.replace("-", "").replace(":", "").replace(".", "")[:14]
        zip_name = f"导出_{len(groups)}组_{stamp}.zip"
    final_path = output_dir / zip_name
    temp_path = output_dir / (uuid.uuid4().hex + ".zip.tmp")
    manifest_root = manifest_csv(groups).encode("utf-8-sig")
    staging: list[tuple[dict, Path]] = []
    for group in groups:
        for entry in group["entries"]:
            source = resolve_original_path(settings, entry["storage_key"])
            if not source.exists():
                raise FileNotFoundError(f"原图缺失：{entry['asset_id']}")
            actual = _sha256_file(source)
            if actual != entry["sha256"]:
                raise ValueError(f"原图 hash 不一致：{entry['asset_id']}")
            staging.append((entry, source))
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
            for group in groups:
                folder = _group_folder(group)
                for entry in group["entries"]:
                    if all(entry is not item for item, _source in staging):
                        continue
                    _item, source = next((item, src) for item, src in staging if item is entry)
                    member = sanitize_zip_path(f"{folder}/{entry['member_path']}")
                    arcname = member
                    archive.write(source, arcname=arcname)
                    file_count += 1
            archive.writestr("manifest.csv", manifest_root)
            archive.writestr("README.txt", "本包由电商素材管理系统导出；原图字节未修改。清单见 manifest.csv。\n")
        # 校验：重新打开，逐成员 hash 与清单期望一致
        with zipfile.ZipFile(temp_path) as archive:
            if archive.testzip() is not None:
                raise ValueError("ZIP 校验失败：成员损坏")
            members = {info.filename for info in archive.infolist()}
            if "manifest.csv" not in members:
                raise ValueError("ZIP 校验失败：缺少清单")
            for group in groups:
                folder = _group_folder(group)
                for entry in group["entries"]:
                    member = sanitize_zip_path(f"{folder}/{entry['member_path']}")
                    if member not in members:
                        raise ValueError(f"ZIP 缺少成员：{member}")
                    with archive.open(member) as handle:
                        digest = hashlib.sha256(handle.read()).hexdigest()
                    if digest != entry["sha256"]:
                        raise ValueError(f"ZIP 成员 hash 不一致：{member}")
        total_bytes = temp_path.stat().st_size
        os.replace(temp_path, final_path)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
    manifest_path = output_dir / "manifest.csv"
    manifest_path.write_bytes(manifest_root)
    return {
        "output_path": str(final_path.relative_to(Path(settings.root))),
        "file_name": final_path.name,
        "file_count": file_count,
        "byte_size": total_bytes,
        "sha256": _sha256_file(final_path),
        "manifest_path": str(manifest_path.relative_to(Path(settings.root))),
        "media_type": "application/zip",
    }


def _stitch_ap(settings: Settings, job_id: str, payload: dict) -> dict:
    from PIL import Image, ImageOps

    entries = payload.get("entries") or []
    if not entries:
        raise ValueError("没有可拼接的 A+ 图片")
    output_dir = _output_dir(settings, job_id)
    images: list[Image.Image] = []
    try:
        for entry in entries:
            source = resolve_original_path(settings, entry["storage_key"])
            if not source.exists():
                raise FileNotFoundError(f"原图缺失：{entry['asset_id']}")
            if _sha256_file(source) != entry["sha256"]:
                raise ValueError(f"原图 hash 不一致：{entry['asset_id']}")
            with Image.open(source) as opened:
                image = ImageOps.exif_transpose(opened).convert("RGB")
                images.append(image.copy())
        target_width = max(image.width for image in images)
        target_width = min(target_width, 1500)
        scaled: list[Image.Image] = []
        total_height = 0
        for image in images:
            if image.width != target_width:
                height = max(1, round(image.height * target_width / image.width))
                scaled_image = image.resize((target_width, height), Image.LANCZOS)
            else:
                scaled_image = image
            scaled.append(scaled_image)
            total_height += scaled_image.height
        canvas = Image.new("RGB", (target_width, total_height), (255, 255, 255))
        offset = 0
        for image in scaled:
            canvas.paste(image, (0, offset))
            offset += image.height
        device = payload.get("device") or "pc"
        name = safe_segment(
            f"A+长图_{payload.get('sku_code')}_{payload.get('scene_name')}_{device}",
            max_length=160,
            fallback="A_plus_long",
        ) + ".png"
        final_path = output_dir / name
        temp_path = output_dir / (uuid.uuid4().hex + ".png.tmp")
        canvas.save(temp_path, format="PNG")
        canvas.close()
        for image in images:
            try:
                image.close()
            except Exception:
                pass
        os.replace(temp_path, final_path)
    finally:
        for image in images:
            try:
                image.close()
            except Exception:
                pass
    return {
        "output_path": str(final_path.relative_to(Path(settings.root))),
        "file_name": final_path.name,
        "file_count": len(entries),
        "byte_size": final_path.stat().st_size,
        "sha256": _sha256_file(final_path),
        "manifest_path": None,
        "media_type": "image/png",
        "device": payload.get("device"),
    }


def handle_export_job(ctx: JobContext) -> dict:
    payload = ctx.payload
    kind = payload.get("kind") or "zip"
    settings: Settings = ctx.settings
    if kind == "zip":
        ctx.progress(percent=10, stage="校验原图")
        result = _build_zip(settings, ctx.job_id, payload)
        ctx.progress(percent=100, stage="完成")
        return result
    if kind == "ap_stitch":
        ctx.progress(percent=10, stage="拼接 A+ 长图")
        result = _stitch_ap(settings, ctx.job_id, payload)
        ctx.progress(percent=100, stage="完成")
        return result
    raise ValueError(f"未知导出类型：{kind}")


register_handler("export", handle_export_job)

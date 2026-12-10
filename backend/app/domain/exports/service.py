"""ZIP 导出与 A+ 双端长图：冻结任务范围、安全命名、逐文件 hash 校验与清单。

导出是持久化作业：提交时冻结 asset ID、包内路径、类型/顺序、目标 ASIN 与 hash；
后续业务改动不影响本次导出；只有全部原图校验通过才交付 ZIP。
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.envelope import json_dumps, json_loads
from backend.app.config import Settings
from backend.app.db.models import (
    ApModule,
    Asset,
    Category,
    ImageSet,
    ImageSetAsin,
    ImageSetItem,
    Product,
    Scene,
)
from backend.app.db.session import iso_add_seconds, parse_utc, utcnow
from backend.app.domain.common import audit, commit_now, new_id, normalize_asin
from backend.app.domain.jobs.service import create_job, get_job_or_404, job_to_dict
from backend.app.errors import BadRequest, Conflict, NotFound

TYPE_LABELS = {"main": "主图", "extra": "配图", "other": "其他", "ap": "A_plus"}
TYPE_ORDER = {"main": 0, "extra": 1, "other": 2, "ap": 3}
ILLEGAL_FILENAME = re.compile(r'[\\/:*?"<>|\r\n\t\x00-\x1f]')


def safe_segment(value: str, *, max_length: int = 80, fallback: str = "未命名") -> str:
    text = unicodedata.normalize("NFC", str(value or "")).strip()
    text = ILLEGAL_FILENAME.sub("_", text)
    text = text.strip(" .")
    if not text:
        text = fallback
    return text[:max_length]


def sanitize_zip_path(path: str) -> str:
    """禁止绝对路径、..、盘符等 ZIP 路径穿越。"""
    parts = []
    for part in path.replace("\\", "/").split("/"):
        cleaned = safe_segment(part)
        if cleaned in {"", ".", ".."}:
            continue
        parts.append(cleaned)
    if not parts:
        parts = ["未命名"]
    return "/".join(parts)


def _csv_safe(value: Any) -> str:
    text = "" if value is None else str(value)
    if text[:1] in {"=", "+", "-", "@"}:
        return "'" + text
    return text


def resolve_original_path(settings: Settings, storage_key: str) -> Path:
    root = Path(settings.root).resolve()
    candidate = (root / storage_key).resolve()
    if root not in candidate.parents and candidate != root:
        raise Conflict("UNSAFE_STORAGE_PATH", "存储路径越界", storage_key=storage_key)
    return candidate


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _collect_set_items(session: Session, image_set: ImageSet) -> list[dict[str, Any]]:
    scene = session.get(Scene, image_set.scene_id)
    assert scene is not None
    product = session.get(Product, scene.sku_id)
    assert product is not None
    category = session.get(Category, product.category_id)
    modules = {
        module.id: module
        for module in session.execute(
            select(ApModule).where(ApModule.image_set_id == image_set.id, ApModule.removed_at.is_(None))
        ).scalars()
    }
    module_order = {module.id: module.sort_order for module in modules.values()}
    items = session.execute(
        select(ImageSetItem).where(
            ImageSetItem.image_set_id == image_set.id, ImageSetItem.removed_at.is_(None)
        )
    ).scalars().all()
    asset_ids = {item.asset_id for item in items}
    assets = {
        asset.id: asset
        for asset in session.execute(select(Asset).where(Asset.id.in_(asset_ids))).scalars()
    }
    asins = sorted(
        session.execute(
            select(ImageSetAsin.asin).where(ImageSetAsin.image_set_id == image_set.id)
        ).scalars()
    )
    entries: list[dict[str, Any]] = []
    for item in items:
        asset = assets.get(item.asset_id)
        if asset is None:
            raise Conflict("ASSET_MISSING", "素材组引用的素材不存在", item_id=item.id)
        module = modules.get(item.module_id) if item.module_id else None
        if item.type == "ap":
            if module is None:
                raise Conflict("AP_MODULE_MISSING", "A+ 图片引用的模块已删除", item_id=item.id)
            entries.append(
                {
                    "asset_id": asset.id,
                    "type": item.type,
                    "sort_order": module_order.get(module.id, 0),
                    "module_title": module.title,
                    "device": item.device,
                    "original_name": asset.original_name,
                    "display_width": asset.display_width,
                    "display_height": asset.display_height,
                    "original_width": asset.original_width,
                    "original_height": asset.original_height,
                    "sha256": asset.content_hash,
                    "storage_key": asset.storage_key,
                    "mime_type": asset.mime_type,
                }
            )
        else:
            entries.append(
                {
                    "asset_id": asset.id,
                    "type": item.type,
                    "sort_order": int(item.sort_order or 0),
                    "module_title": "",
                    "device": "",
                    "original_name": asset.original_name,
                    "display_width": asset.display_width,
                    "display_height": asset.display_height,
                    "original_width": asset.original_width,
                    "original_height": asset.original_height,
                    "sha256": asset.content_hash,
                    "storage_key": asset.storage_key,
                    "mime_type": asset.mime_type,
                }
            )
    entries.sort(key=lambda entry: (TYPE_ORDER.get(entry["type"], 9), entry["sort_order"],
                                   0 if entry["device"] == "pc" else 1, entry["asset_id"]))
    return [
        {
            "set_id": image_set.id,
            "scene_id": scene.id,
            "scene_name": scene.name,
            "product_name": product.product_name,
            "sku_code": product.sku_code,
            "category_name": category.name if category else "",
            "current_asins": asins,
            "entries": entries,
        }
    ]


def _target_sets(session: Session, payload: dict[str, Any]) -> list[ImageSet]:
    set_ids = payload.get("set_ids") or []
    asin_raw = payload.get("asin")
    item_ids = payload.get("item_ids") or []
    sets: list[ImageSet] = []
    if set_ids:
        for set_id in set_ids:
            image_set = session.get(ImageSet, set_id)
            if image_set is None:
                raise NotFound("SET_NOT_FOUND", "素材组不存在", set_id=set_id)
            sets.append(image_set)
    elif asin_raw:
        asin = normalize_asin(asin_raw)
        rows = session.execute(
            select(ImageSet)
            .join(ImageSetAsin, ImageSetAsin.image_set_id == ImageSet.id)
            .where(ImageSetAsin.asin == asin)
            .order_by(ImageSet.created_at)
        ).scalars().all()
        sets.extend(rows)
    elif item_ids:
        rows = session.execute(
            select(ImageSet)
            .join(ImageSetItem, ImageSetItem.image_set_id == ImageSet.id)
            .where(ImageSetItem.id.in_(item_ids), ImageSetItem.removed_at.is_(None))
            .distinct()
        ).scalars().all()
        sets.extend(rows)
    if not sets:
        raise BadRequest("EXPORT_SCOPE_REQUIRED", "需要 set_ids、asin 或 item_ids 明确导出范围")
    return sets


def build_export_scope(
    session: Session,
    settings: Settings,
    payload: dict[str, Any],
    *,
    actor: str,
) -> dict[str, Any]:
    sets = _target_sets(session, payload)
    requested_asin = payload.get("asin")
    normalized_requested = normalize_asin(requested_asin) if requested_asin else None
    item_ids = payload.get("item_ids") or []
    item_filter = set(item_ids) if item_ids else None
    conflicts: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []
    total_files = 0
    used_member_paths: set[str] = set()
    for image_set in sets:
        group = _collect_set_items(session, image_set)[0]
        if item_filter is not None:
            allowed = {
                item.id
                for item in session.execute(
                    select(ImageSetItem).where(ImageSetItem.image_set_id == image_set.id)
                ).scalars()
            }
            if not (item_filter & allowed):
                continue
            # item_ids 导出只包含指定 item
            selected_assets = {
                item.asset_id
                for item in session.execute(
                    select(ImageSetItem).where(
                        ImageSetItem.id.in_(item_filter),
                        ImageSetItem.image_set_id == image_set.id,
                        ImageSetItem.removed_at.is_(None),
                    )
                ).scalars()
            }
            group["entries"] = [entry for entry in group["entries"] if entry["asset_id"] in selected_assets]
        target_asin = None
        if normalized_requested:
            if normalized_requested not in group["current_asins"]:
                conflicts.append(
                    {
                        "code": "ASIN_NOT_USING_SET",
                        "message": "指定 ASIN 当前未关联该素材组",
                        "set_id": image_set.id,
                        "asin": normalized_requested,
                        "current_asins": group["current_asins"],
                    }
                )
                continue
            target_asin = normalized_requested
        group["target_asin"] = target_asin
        if not group["entries"]:
            conflicts.append({"code": "EMPTY_GROUP", "message": "素材组没有可导出图片", "set_id": image_set.id})
            continue
        for entry in group["entries"]:
            source = resolve_original_path(settings, entry["storage_key"])
            if not source.exists():
                conflicts.append(
                    {
                        "code": "SOURCE_FILE_MISSING",
                        "message": "原图文件缺失",
                        "asset_id": entry["asset_id"],
                        "path": entry["storage_key"],
                    }
                )
                continue
            actual = _sha256_file(source)
            if actual != entry["sha256"]:
                conflicts.append(
                    {
                        "code": "SOURCE_HASH_MISMATCH",
                        "message": "原图文件与数据库 hash 不一致",
                        "asset_id": entry["asset_id"],
                    }
                )
            entry["extension"] = source.suffix.lower() or ".bin"
        total_files += len(group["entries"])
        groups.append(group)
    # 预生成包内路径（预览可见，提交时冻结）
    for group in groups:
        type_counters: dict[str, int] = {}
        for entry in group["entries"]:
            type_label = TYPE_LABELS.get(entry["type"], entry["type"])
            folder_parts = [
                f"{safe_segment(group['sku_code'], fallback='SKU')}_{safe_segment(group['scene_name'])}",
                type_label,
            ]
            if entry["type"] == "ap":
                module_title = safe_segment(entry["module_title"], fallback="模块")
                device = "PC" if entry["device"] == "pc" else "Mobile"
                stem = f"{module_title}_{device}_{safe_segment(entry['original_name'], fallback='image')}"
                folder_parts = [*folder_parts, safe_segment(module_title, fallback="模块")]
            else:
                index = type_counters.get(entry["type"], 0)
                type_counters[entry["type"]] = index + 1
                stem = f"{index:03d}_{safe_segment(entry['original_name'], fallback='image')}"
            entry["member_path"] = sanitize_zip_path("/".join([*folder_parts, stem]))
            base = entry["member_path"]
            counter = 1
            while entry["member_path"] in used_member_paths:
                counter += 1
                entry["member_path"] = base + f"_{counter}"
            used_member_paths.add(entry["member_path"])
    return {
        "groups": groups,
        "file_count": total_files,
        "conflicts": conflicts,
        "can_apply": not conflicts,
        "requested_asin": normalized_requested,
    }


def _sets_summary(scope: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "set_id": group["set_id"],
            "sku_code": group["sku_code"],
            "scene_name": group["scene_name"],
            "target_asin": group["target_asin"],
            "current_asins": group["current_asins"],
            "file_count": len(group["entries"]),
            "files": [
                {
                    "asset_id": entry["asset_id"],
                    "type": entry["type"],
                    "member_path": entry["member_path"],
                    "original_name": entry["original_name"],
                    "sha256": entry["sha256"],
                }
                for entry in group["entries"]
            ],
        }
        for group in scope["groups"]
    ]


def preview_export(session: Session, settings: Settings, payload: dict[str, Any], *, actor: str) -> dict[str, Any]:
    scope = build_export_scope(session, settings, payload, actor=actor)
    return {
        "can_apply": scope["can_apply"],
        "changes": scope["file_count"],
        "affected_asins": [
            group["target_asin"] for group in scope["groups"] if group.get("target_asin")
        ],
        "other_asins_unchanged": [],
        "sets": _sets_summary(scope),
        "conflicts": scope["conflicts"],
        "frozen": {
            "groups": scope["groups"],
            "file_count": scope["file_count"],
        },
    }


def group_export_label(group: dict[str, Any]) -> str:
    """导出上下文标签：指定 ASIN > 唯一当前 ASIN > 多 ASIN > 未关联。"""
    if group.get("target_asin"):
        return str(group["target_asin"])
    asins = group.get("current_asins") or []
    if len(asins) == 1:
        return str(asins[0])
    if len(asins) > 1:
        return "多ASIN"
    return "未关联"


def zip_filename(group: dict[str, Any], export_time: str) -> str:
    asin_part = group_export_label(group)
    stamp = export_time.replace("-", "").replace(":", "").replace(".", "")[:14]
    short_id = group["set_id"].replace("-", "")[:8]
    return safe_segment(f"{group['sku_code']}_{group['scene_name']}_{asin_part}_{short_id}_{stamp}",
                        max_length=180, fallback="export") + ".zip"


def build_manifest_rows(groups: list[dict[str, Any]]) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for group in groups:
        for entry in group["entries"]:
            rows.append(
                [
                    _csv_safe(group["category_name"]),
                    _csv_safe(group["product_name"]),
                    _csv_safe(group["sku_code"]),
                    _csv_safe(group["scene_name"]),
                    _csv_safe(group_export_label(group)),
                    _csv_safe(",".join(group["current_asins"]).upper()),
                    group["set_id"],
                    entry["asset_id"],
                    TYPE_LABELS.get(entry["type"], entry["type"]),
                    entry["sort_order"],
                    _csv_safe(entry["module_title"]),
                    entry["device"],
                    _csv_safe(entry["original_name"]),
                    entry["original_width"],
                    entry["original_height"],
                    entry["member_path"],
                    entry["sha256"],
                ]
            )
    return rows


MANIFEST_HEADER = [
    "品类",
    "产品",
    "SKU",
    "场景",
    "目标ASIN",
    "当前使用ASIN列表",
    "素材组ID",
    "asset_id",
    "类型",
    "顺序",
    "A+模块",
    "端别",
    "原文件名",
    "原始宽",
    "原始高",
    "包内路径",
    "SHA-256",
]


def manifest_csv(groups: list[dict[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(MANIFEST_HEADER)
    writer.writerows(build_manifest_rows(groups))
    return buffer.getvalue()


def create_export_plan(session: Session, settings: Settings, payload: dict[str, Any], *, actor: str) -> dict[str, Any]:
    scope = build_export_scope(session, settings, payload, actor=actor)
    from backend.app.db.models import OperationPlan

    plan_payload = {
        "format": payload.get("format") or "zip",
        "groups": scope["groups"],
        "file_count": scope["file_count"],
        "requested_asin": scope.get("requested_asin"),
        "requested_by": actor,
    }
    conflict_details = scope["conflicts"]
    sets_summary = _sets_summary(scope)
    plan = OperationPlan(
        id=new_id(),
        actor=actor,
        operation="export.zip",
        target_json=json_dumps(plan_payload),
        preconditions_json=json_dumps({"conflicts": conflict_details}),
        summary_json=json_dumps(
            {
                "can_apply": scope["can_apply"],
                "changes": scope["file_count"],
                "sets": sets_summary,
                "conflicts": conflict_details,
            }
        ),
        status="ready",
        created_at=utcnow(),
        expires_at=iso_add_seconds(900),
        result_json=None,
    )
    session.add(plan)
    session.flush()
    audit(
        session,
        actor=actor,
        channel="web",
        operation="export.preview",
        target={"plan_id": plan.id},
        change={"file_count": scope["file_count"], "conflicts": len(conflict_details)},
    )
    commit_now(session)
    return {
        "plan_id": plan.id,
        "can_apply": scope["can_apply"],
        "changes": scope["file_count"],
        "sets": sets_summary,
        "conflicts": conflict_details,
        "expires_at": plan.expires_at,
        "affected_asins": [
            group["target_asin"] for group in scope["groups"] if group.get("target_asin")
        ],
        "other_asins_unchanged": [],
    }


def enqueue_export_job(
    session: Session,
    *,
    plan_id: str,
    actor: str,
    channel: str,
    request_id: str | None = None,
    settings: Settings,
) -> dict[str, Any]:
    from backend.app.db.models import OperationPlan

    plan = session.get(OperationPlan, plan_id)
    if plan is None or plan.operation != "export.zip":
        raise NotFound("PLAN_NOT_FOUND", "导出计划不存在", plan_id=plan_id)
    if plan.status == "applied" and plan.result_json:
        result = json_loads(plan.result_json, {})
        job = session.get(__import__("backend.app.db.models", fromlist=["Job"]).Job, result.get("job_id", ""))
        if job is not None:
            return job_to_dict(job)
    if plan.status != "ready":
        raise Conflict("PLAN_NOT_READY", f"计划状态为 {plan.status}", status=plan.status)
    expires = parse_utc(plan.expires_at)
    if expires is not None:
        from datetime import UTC, datetime

        if expires < datetime.now(UTC):
            plan.status = "expired"
            session.flush()
            raise Conflict("PLAN_EXPIRED", "导出计划已过期，请重新预演")
    conflicts = json_loads(plan.preconditions_json, {}).get("conflicts") or []
    if conflicts:
        raise Conflict("EXPORT_SCOPE_INVALID", "导出范围存在冲突，请重新预演", conflicts=conflicts)
    frozen = json_loads(plan.target_json, {})
    job = create_job(
        session,
        kind="export",
        payload={"kind": "zip", "groups": frozen["groups"], "file_count": frozen["file_count"]},
        request_id=request_id,
        commit=False,
    )
    plan.status = "applied"
    plan.result_json = json_dumps({"job_id": job.id})
    plan.updated_at = utcnow()
    session.flush()
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="export.commit",
        target={"plan_id": plan.id, "job_id": job.id},
        change={"file_count": frozen["file_count"]},
    )
    commit_now(session)
    return job_to_dict(job)


def enqueue_ap_stitch_job(
    session: Session,
    settings: Settings,
    *,
    set_id: str,
    device: str,
    actor: str,
    channel: str,
) -> dict[str, Any]:
    if device not in {"pc", "mobile"}:
        raise BadRequest("INVALID_DEVICE", "device 只能是 pc 或 mobile")
    image_set = session.get(ImageSet, set_id)
    if image_set is None:
        raise NotFound("SET_NOT_FOUND", "素材组不存在", set_id=set_id)
    group = _collect_set_items(session, image_set)[0]
    ap_entries = [entry for entry in group["entries"] if entry["type"] == "ap" and entry["device"] == device]
    if not ap_entries:
        raise Conflict("AP_DEVICE_MISSING", f"该素材组没有 {device} 端 A+ 图片", set_id=set_id)
    # 幂等：同一组同一端已有排队/运行中的长图任务时直接复用，避免重复点击生成多份文件
    from datetime import UTC, datetime

    from sqlalchemy import select as _select

    from backend.app.db.models import Job

    for existing in session.execute(
        _select(Job).where(Job.kind == "export", Job.status.in_(("queued", "running", "succeeded")))
    ).scalars():
        if existing.status == "succeeded":
            # 只在极短窗口内复用已完成任务，用于挡住重复点击；更久之后允许重新生成
            created = parse_utc(existing.created_at)
            if created is None or (datetime.now(UTC) - created).total_seconds() > 120:
                continue
        previous = json_loads(existing.payload_json, {}) or {}
        if (
            previous.get("kind") == "ap_stitch"
            and previous.get("set_id") == set_id
            and previous.get("device") == device
        ):
            return job_to_dict(existing)
    job = create_job(
        session,
        kind="export",
        payload={
            "kind": "ap_stitch",
            "set_id": set_id,
            "device": device,
            "sku_code": group["sku_code"],
            "scene_name": group["scene_name"],
            "entries": ap_entries,
        },
    )
    audit(
        session,
        actor=actor,
        channel=channel,
        operation="export.ap_stitch",
        target={"set_id": set_id, "job_id": job.id},
        change={"device": device, "modules": len(ap_entries)},
    )
    return job_to_dict(job)


def get_export_download(session: Session, settings: Settings, job_id: str) -> tuple[Path, str]:
    job = get_job_or_404(session, job_id)
    if job.kind != "export":
        raise NotFound("EXPORT_NOT_FOUND", "该任务不是导出任务", job_id=job_id)
    if job.status != "succeeded":
        raise Conflict("EXPORT_NOT_READY", f"任务状态为 {job.status}", status=job.status)
    result = json_loads(job.result_json, {}) or {}
    relative = result.get("output_path")
    if not relative:
        raise NotFound("EXPORT_FILE_MISSING", "任务没有输出文件", job_id=job_id)
    path = resolve_original_path(settings, relative)
    if not path.exists():
        raise NotFound("EXPORT_FILE_MISSING", "导出文件已不存在", job_id=job_id)
    return path, result.get("media_type") or "application/zip"

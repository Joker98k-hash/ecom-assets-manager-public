"""跨域共享：名称/SKU/ASIN 归一化、revision 校验、审计、幂等、设置。"""

from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.envelope import current_request_id, json_dumps, json_loads
from backend.app.db.models import AuditLog, IdempotencyKey, Setting
from backend.app.db.session import utcnow
from backend.app.errors import Conflict, Invalid

ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")


def new_id() -> str:
    return str(uuid.uuid4())


def commit_now(session: Session) -> None:
    """在返回“新对象 ID”给客户端前显式提交。

    FastAPI yield 依赖的 teardown（commit）晚于响应发送，客户端紧接着用新 ID
    发下一个请求时可能读到未提交事务（PLAN_NOT_FOUND / BATCH_NOT_FOUND 等竞态）。
    产生新 ID 的服务函数在返回前调用本函数，保证下一次请求可见。
    """
    session.commit()


def normalize_key(text: str) -> str:
    """品类/场景/标签规范键：NFC + trim + casefold。"""
    if text is None:
        raise Invalid("EMPTY_VALUE", "名称不能为空")
    value = unicodedata.normalize("NFC", str(text)).strip()
    if not value:
        raise Invalid("EMPTY_VALUE", "名称不能为空")
    return value.casefold()


def display_name(text: str) -> str:
    value = unicodedata.normalize("NFC", str(text or "")).strip()
    if not value:
        raise Invalid("EMPTY_VALUE", "名称不能为空")
    return value


def normalize_sku(raw: Any) -> str:
    """SKU 只做 trim，保留前导零与大小写；不做数字猜测。"""
    if raw is None:
        raise Invalid("EMPTY_SKU", "SKU 不能为空")
    value = str(raw).strip()
    if not value:
        raise Invalid("EMPTY_SKU", "SKU 不能为空")
    return value


def normalize_asin(raw: Any) -> str:
    if not isinstance(raw, str):
        raise Invalid("INVALID_ASIN", "ASIN 必须是字符串")
    value = raw.strip().upper()
    if not ASIN_RE.match(value):
        raise Invalid("INVALID_ASIN", "ASIN 必须是 10 位大写字母或数字", asin=raw)
    return value


def content_hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def payload_hash(payload: Any) -> str:
    return hashlib.sha256(json_dumps(payload).encode("utf-8")).hexdigest()


def check_revision(obj: Any, expected: int | None, *, what: str = "对象") -> None:
    """技术并发检查；不是素材版本业务。"""
    if expected is None:
        return
    current = getattr(obj, "revision", None)
    if current is None or int(current) != int(expected):
        raise Conflict(
            "REVISION_STALE",
            f"{what}已被其他操作修改，请刷新后重试",
            expected_revision=expected,
            current_revision=current,
        )


def bump_revision(obj: Any) -> None:
    current = getattr(obj, "revision", 1) or 1
    obj.revision = int(current) + 1
    if hasattr(obj, "updated_at"):
        obj.updated_at = utcnow()


def audit(
    session: Session,
    *,
    actor: str,
    channel: str,
    operation: str,
    target: Any,
    change: Any,
    outcome: str = "success",
    request_id: str | None = None,
) -> AuditLog:
    entry = AuditLog(
        id=new_id(),
        actor=actor,
        channel=channel if channel in {"web", "cli", "mcp", "scheduler", "admin"} else "cli",
        request_id=request_id or current_request_id(),
        operation=operation,
        target_json=json_dumps(target),
        change_summary_json=json_dumps(change),
        outcome=outcome,
        created_at=utcnow(),
    )
    session.add(entry)
    return entry


def run_idempotent(
    session: Session,
    *,
    actor: str,
    operation: str,
    key: str | None,
    payload: Any,
    fn,
) -> tuple[Any, bool]:
    """同 actor/operation/key 且同 payload 重试返回原结果；不同 payload 拒绝。"""
    if not key:
        return fn(), False
    phash = payload_hash(payload)
    existing = session.get(IdempotencyKey, (actor, operation, key))
    if existing is not None:
        if existing.payload_hash != phash:
            raise Conflict("IDEMPOTENCY_KEY_REUSED", "同一幂等键被用于不同请求内容", key=key)
        return json_loads(existing.response_json), True
    result = fn()
    session.add(
        IdempotencyKey(
            actor=actor,
            operation=operation,
            request_key=key,
            payload_hash=phash,
            response_json=json_dumps(result),
            created_at=utcnow(),
        )
    )
    session.flush()
    return result, False


# ---------------- settings ----------------

DEFAULT_VIEW_DEFAULTS: dict[str, Any] = {
    "normal": {"mode": "columns", "columns": 6, "target_width_px": 170, "min_card_px": 100, "gap_px": 12},
    "ap": {"mode": "columns", "columns": 3, "target_width_px": 300, "min_card_px": 220, "gap_px": 12},
    "view": "grid",
}


def get_setting(session: Session, key: str, default: Any = None) -> Any:
    row = session.get(Setting, key)
    if row is None:
        return default
    return json_loads(row.value_json, default)


def set_setting(session: Session, key: str, value: Any) -> Setting:
    row = session.get(Setting, key)
    now = utcnow()
    if row is None:
        row = Setting(key=key, value_json=json_dumps(value), updated_at=now)
        session.add(row)
    else:
        row.value_json = json_dumps(value)
        row.updated_at = now
    session.flush()
    return row


def get_view_defaults(session: Session) -> dict[str, Any]:
    stored = get_setting(session, "view_defaults", None)
    merged = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT_VIEW_DEFAULTS.items()}
    if isinstance(stored, dict):
        for key, value in stored.items():
            if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
                merged[key].update(value)
            else:
                merged[key] = value
    return merged


def validate_view_defaults(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise Invalid("INVALID_VIEW_DEFAULTS", "布局配置必须是对象")
    allowed_modes = {"columns", "auto"}
    out: dict[str, Any] = {}
    for group in ("normal", "ap"):
        if group not in value:
            continue
        cfg = value[group]
        if not isinstance(cfg, dict):
            raise Invalid("INVALID_VIEW_DEFAULTS", f"{group} 配置必须是对象")
        mode = cfg.get("mode")
        if mode is not None and mode not in allowed_modes:
            raise Invalid("INVALID_VIEW_DEFAULTS", "mode 只能是 columns 或 auto")
        columns = cfg.get("columns")
        if columns is not None and (not isinstance(columns, int) or not 1 <= columns <= 20):
            raise Invalid("INVALID_VIEW_DEFAULTS", "columns 必须是 1-20 的整数")
        for num in ("target_width_px", "min_card_px", "gap_px"):
            raw = cfg.get(num)
            if raw is not None and (not isinstance(raw, int) or not 1 <= raw <= 2000):
                raise Invalid("INVALID_VIEW_DEFAULTS", f"{num} 必须是 1-2000 的整数")
        out[group] = {k: v for k, v in cfg.items() if k in {"mode", "columns", "target_width_px", "min_card_px", "gap_px"}}
    if "view" in value:
        if value["view"] not in {"grid", "list"}:
            raise Invalid("INVALID_VIEW_DEFAULTS", "view 只能是 grid 或 list")
        out["view"] = value["view"]
    return out


def ensure_exists(obj: Any, code: str, message: str) -> Any:
    if obj is None:
        from backend.app.errors import NotFound

        raise NotFound(code, message)
    return obj


def find_or_create_category(session: Session, name: str) -> Any:
    from backend.app.db.models import Category

    key = normalize_key(name)
    row = session.execute(select(Category).where(Category.name_key == key)).scalar_one_or_none()
    if row is not None:
        return row
    now = utcnow()
    row = Category(id=new_id(), name=display_name(name), name_key=key, sort_order=0, created_at=now, updated_at=now)
    session.add(row)
    session.flush()
    return row


SAVED_FILTER_KEYS = ("categoryId", "skuId", "sceneId", "asin", "asinState")
MAX_SAVED_FILTERS = 20


def validate_saved_filters(value: Any) -> list[dict[str, str]]:
    """保存的筛选视图：最多 20 条，字段均为字符串，名称必填。"""
    if not isinstance(value, list):
        raise Invalid("INVALID_SAVED_FILTERS", "saved_filters 必须是数组")
    if len(value) > MAX_SAVED_FILTERS:
        raise Invalid("INVALID_SAVED_FILTERS", f"最多保存 {MAX_SAVED_FILTERS} 个筛选视图")
    result: list[dict[str, str]] = []
    for entry in value:
        if not isinstance(entry, dict):
            raise Invalid("INVALID_SAVED_FILTERS", "每个筛选视图必须是对象")
        name = str(entry.get("name") or "").strip()
        if not name:
            raise Invalid("INVALID_SAVED_FILTERS", "筛选视图需要名称")
        row = {"id": str(entry.get("id") or "").strip() or new_id(), "name": name[:40]}
        for key in SAVED_FILTER_KEYS:
            raw = entry.get(key, "")
            row[key] = str(raw or "").strip()[:64]
        result.append(row)
    return result

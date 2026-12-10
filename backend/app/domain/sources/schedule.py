"""同步计划时间计算：UTC ISO 存储、interval/daily+timezone、manual。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from datetime import timezone as dt_timezone

from backend.app.db.session import TIME_FMT
from backend.app.errors import Invalid

SCHEDULE_KINDS = ("manual", "interval", "daily")
MIN_INTERVAL_SECONDS = 900

try:  # 仅用于校验；tzdata 已在依赖中
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover - Python 3.12 自带 zoneinfo
    ZoneInfo = None  # type: ignore[assignment]
    ZoneInfoNotFoundError = Exception  # type: ignore[assignment,misc]


def validate_timezone(value: str | None) -> str:
    text = str(value or "Asia/Shanghai").strip() or "Asia/Shanghai"
    if ZoneInfo is None:  # pragma: no cover
        return text
    try:
        ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise Invalid("INVALID_TIMEZONE", f"无效的时区：{text}") from exc
    return text


def validate_local_daily_time(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        raise Invalid("INVALID_DAILY_TIME", "daily 计划必须提供 local_daily_time（HH:MM）")
    parts = text.split(":")
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except (TypeError, ValueError, IndexError) as exc:
        raise Invalid("INVALID_DAILY_TIME", "local_daily_time 必须是 HH:MM") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise Invalid("INVALID_DAILY_TIME", "local_daily_time 必须是 00:00–23:59")
    return f"{hour:02d}:{minute:02d}"


def validate_schedule(
    *,
    kind: str | None,
    interval_seconds: int | None,
    local_daily_time: str | None,
    timezone: str | None,
) -> dict[str, object]:
    schedule_kind = str(kind or "manual").strip().lower()
    if schedule_kind not in SCHEDULE_KINDS:
        raise Invalid("INVALID_SCHEDULE", "schedule_kind 只能是 manual / interval / daily")
    tz_name = validate_timezone(timezone)
    if schedule_kind == "manual":
        return {
            "schedule_kind": "manual",
            "interval_seconds": None,
            "local_daily_time": None,
            "timezone": tz_name,
        }
    if schedule_kind == "interval":
        try:
            interval = int(interval_seconds) if interval_seconds is not None else 0
        except (TypeError, ValueError) as exc:
            raise Invalid("INVALID_INTERVAL", "interval_seconds 必须是整数") from exc
        if interval < MIN_INTERVAL_SECONDS:
            raise Invalid(
                "INVALID_INTERVAL",
                f"interval_seconds 不能小于 {MIN_INTERVAL_SECONDS} 秒（15 分钟）",
            )
        return {
            "schedule_kind": "interval",
            "interval_seconds": interval,
            "local_daily_time": None,
            "timezone": tz_name,
        }
    return {
        "schedule_kind": "daily",
        "interval_seconds": None,
        "local_daily_time": validate_local_daily_time(local_daily_time),
        "timezone": tz_name,
    }


def _format_utc(value: datetime) -> str:
    return value.astimezone(UTC).strftime(TIME_FMT)


def compute_next_run_at(
    *,
    schedule_kind: str | None,
    interval_seconds: int | None = None,
    local_daily_time: str | None = None,
    timezone: str | None = "Asia/Shanghai",
    now: datetime | None = None,
) -> str | None:
    """计算下一次运行时间（UTC ISO，固定 ``%Y-%m-%dT%H:%M:%S.%fZ``）。"""
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    kind = str(schedule_kind or "manual").strip().lower()
    if kind == "manual":
        return None
    if kind == "interval":
        try:
            interval = int(interval_seconds or 0)
        except (TypeError, ValueError):
            return None
        if interval < MIN_INTERVAL_SECONDS:
            return None
        return _format_utc(now_utc + timedelta(seconds=interval))
    if kind == "daily":
        if not local_daily_time or ZoneInfo is None:
            return None
        try:
            hour, minute = (int(part) for part in str(local_daily_time).split(":")[:2])
            tz = ZoneInfo(validate_timezone(timezone))
        except (TypeError, ValueError, Invalid):
            return None
        local_now = now_utc.astimezone(tz)
        candidate = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= local_now:
            candidate = candidate + timedelta(days=1)
        return _format_utc(candidate)
    return None


def compute_source_next_run(source: object, *, now: datetime | None = None) -> str | None:
    return compute_next_run_at(
        schedule_kind=getattr(source, "schedule_kind", "manual"),
        interval_seconds=getattr(source, "interval_seconds", None),
        local_daily_time=getattr(source, "local_daily_time", None),
        timezone=getattr(source, "timezone", "Asia/Shanghai"),
        now=now,
    )


def parse_utc_iso(value: str | None) -> datetime | None:
    from backend.app.db.session import parse_utc

    return parse_utc(value)


def utc_now_string() -> str:
    from backend.app.db.session import utcnow

    return utcnow()


__all__ = [
    "MIN_INTERVAL_SECONDS",
    "SCHEDULE_KINDS",
    "compute_next_run_at",
    "compute_source_next_run",
    "dt_timezone",
    "parse_utc_iso",
    "utc_now_string",
    "validate_local_daily_time",
    "validate_schedule",
    "validate_timezone",
]

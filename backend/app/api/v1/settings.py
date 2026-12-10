"""一般设置：布局参数（view_defaults）等持久化配置。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import success
from backend.app.auth import AuthContext
from backend.app.db.models import Setting
from backend.app.db.session import utcnow
from backend.app.domain.common import (
    get_setting,
    get_view_defaults,
    set_setting,
    validate_saved_filters,
    validate_view_defaults,
)
from backend.app.errors import BadRequest

router = APIRouter(prefix="/settings", tags=["settings"])


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    value: Any = None
    value_json: Any = None


@router.get("")
async def read_settings(
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    rows = session.query(Setting).all()
    values = {row.key: __import__("json").loads(row.value_json) for row in rows}
    return success(
        {
            "view_defaults": get_view_defaults(session),
            "saved_filters": get_setting(session, "saved_filters", []),
            "settings": values,
        }
    )


@router.patch("")
async def patch_settings(
    payload: SettingsPatch,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    value = payload.value if payload.value is not None else payload.value_json
    if payload.key == "view_defaults":
        value = validate_view_defaults(value)
        set_setting(session, "view_defaults", value)
    elif payload.key.startswith("view_defaults."):
        group = payload.key.split(".", 1)[1]
        current = get_view_defaults(session)
        current[group] = validate_view_defaults({group: value}).get(group, current.get(group))
        set_setting(session, "view_defaults", current)
    elif payload.key == "saved_filters":
        set_setting(session, "saved_filters", validate_saved_filters(value))
    elif payload.key == "theme":
        if value not in {"light", "dark", "system"}:
            raise BadRequest("INVALID_SETTING", "theme 只能是 light/dark/system")
        set_setting(session, "theme", value)
    else:
        raise BadRequest("INVALID_SETTING", f"不支持的设置键: {payload.key}")
    session.flush()
    return success({"key": payload.key, "view_defaults": get_view_defaults(session), "updated_at": utcnow()})

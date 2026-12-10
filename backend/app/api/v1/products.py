"""产品资料/品类 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import paginated, success
from backend.app.auth import AuthContext
from backend.app.domain.plans import register_operation
from backend.app.domain.products.service import (
    get_product_or_404,
    list_categories,
    list_products,
    product_detail,
    rename_sku,
    set_cover,
    update_product,
)

router = APIRouter(tags=["products"])


@router.get("/categories")
async def categories(
    q: str | None = Query(default=None),
    limit: int = Query(200, ge=1, le=500),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    return success({"items": list_categories(session, q=q, limit=limit)})


@router.get("/products")
async def products(
    category_id: str | None = Query(default=None),
    q: str | None = Query(default=None),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    items, total = list_products(session, category_id=category_id, q=q, offset=offset, limit=limit)
    return success(paginated(items, total, offset, limit))


@router.get("/products/{sku_id}")
async def product_one(
    sku_id: str,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    return success(product_detail(session, sku_id))


class ProductPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str | None = None
    category_id: str | None = None
    product_name: str | None = None
    spec: str | None = None
    note: str | None = None
    cover_asset_id: str | None = None
    expected_revision: int | None = Field(default=None, ge=1)


@router.patch("/products/{sku_id}")
async def product_patch(
    sku_id: str,
    body: ProductPatch,
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    payload = body.model_dump(exclude_none=True, exclude={"expected_revision"})
    cover = payload.pop("cover_asset_id", "__missing__")
    data = update_product(
        session,
        sku_id=sku_id,
        payload=payload,
        expected_revision=body.expected_revision,
        actor=ctx.actor,
        channel=ctx.channel,
    )
    if cover != "__missing__":
        data = {**data, **set_cover(session, sku_id, cover, ctx.actor, ctx.channel)}
    return success(data)


# ---- 预演/提交操作：SKU 改号 ----
class _RenamePayload(BaseModel):
    sku_id: str
    new_sku_code: str


def _preview_rename(session: Session, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    sku_id = payload.get("sku_id")
    new_sku = str(payload.get("new_sku_code") or "").strip()
    if not sku_id or not new_sku:
        from backend.app.errors import BadRequest

        raise BadRequest("BAD_REQUEST", "sku_id 与 new_sku_code 必填")
    product = get_product_or_404(session, sku_id)
    from sqlalchemy import select

    from backend.app.db.models import Product

    existing = session.execute(select(Product).where(Product.sku_code == new_sku)).scalar_one_or_none()
    can_apply = existing is None and product.sku_code != new_sku
    return {
        "can_apply": can_apply,
        "changes": 0 if product.sku_code == new_sku else 1,
        "before": {"sku_code": product.sku_code},
        "after": {"sku_code": new_sku},
        "conflicts": [] if existing is None else [{"code": "DUPLICATE_SKU", "sku_code": new_sku}],
        "_preconditions": {"sku_id": sku_id, "revision": product.revision},
    }


def _apply_rename(session: Session, payload: dict[str, Any], preconditions: dict[str, Any], actor: str) -> dict[str, Any]:
    from backend.app.errors import Conflict

    sku_id = payload["sku_id"]
    product = get_product_or_404(session, sku_id)
    expected = preconditions.get("revision")
    if expected is not None and product.revision != expected:
        raise Conflict("REVISION_STALE", "产品资料已变化，请重新预演", current_revision=product.revision)
    return rename_sku(
        session,
        sku_id=sku_id,
        new_sku_code=payload["new_sku_code"],
        actor=actor,
        channel="web",
    )


register_operation("product.rename_sku", _preview_rename, _apply_rename)

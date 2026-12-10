"""四项组合筛选候选 API：各项独立可选，不强制级联。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import success
from backend.app.auth import AuthContext
from backend.app.domain.search.service import filter_options

router = APIRouter(prefix="/filters", tags=["filters"])


@router.get("")
async def filters(
    category_id: str | None = Query(default=None),
    sku_id: str | None = Query(default=None),
    scene: str | None = Query(default=None),
    asin: str | None = Query(default=None),
    q: str | None = Query(default=None),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    return success(
        filter_options(session, category_id=category_id, sku_id=sku_id, scene=scene, asin=asin, q=q)
    )

@router.get("/asset-skus")
async def asset_skus(
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    """只返回「确实有素材」的 SKU/品类，供全库素材页的筛选候选使用。"""
    from sqlalchemy import select

    from backend.app.db.models import Asset, ImageSet, ImageSetItem, Product, Scene

    rows = session.execute(
        select(Product.id, Product.sku_code, Product.product_name, Product.category_id)
        .join(Scene, Scene.sku_id == Product.id)
        .join(ImageSet, ImageSet.scene_id == Scene.id)
        .join(ImageSetItem, ImageSetItem.image_set_id == ImageSet.id)
        .join(Asset, Asset.id == ImageSetItem.asset_id)
        .where(ImageSetItem.removed_at.is_(None), Asset.status != "trash")
        .distinct()
    ).all()
    products = [
        {
            "id": row[0],
            "sku_code": row[1],
            "product_name": row[2],
            "category_id": row[3],
        }
        for row in rows
    ]
    products.sort(key=lambda item: item["sku_code"])
    return success({"items": products})

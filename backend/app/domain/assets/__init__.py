"""A04 素材域：存储/去重/缩略图/引用保护。"""

from __future__ import annotations

from backend.app.domain.assets.queries import (
    ASSET_STATUSES,
    ITEM_TYPES,
    TAG_MODES,
    asset_detail,
    asset_to_dict,
    get_asset_or_404,
    list_assets,
    usage_by_asset,
)
from backend.app.domain.assets.service import (
    INITIAL_STATUSES,
    add_alias,
    asset_usage,
    attach_tags,
    ensure_thumbnail,
    ensure_thumbnail_job,
    find_duplicate_asset,
    ingest_asset,
    normalize_original_name,
    resolve_tags,
    restore_asset,
    trash_asset,
)

__all__ = [
    "ASSET_STATUSES",
    "INITIAL_STATUSES",
    "ITEM_TYPES",
    "TAG_MODES",
    "add_alias",
    "asset_detail",
    "asset_to_dict",
    "asset_usage",
    "attach_tags",
    "ensure_thumbnail",
    "ensure_thumbnail_job",
    "find_duplicate_asset",
    "get_asset_or_404",
    "ingest_asset",
    "list_assets",
    "normalize_original_name",
    "resolve_tags",
    "restore_asset",
    "trash_asset",
    "usage_by_asset",
]

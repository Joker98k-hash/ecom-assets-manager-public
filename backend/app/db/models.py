"""SQLAlchemy ORM 映射（表结构由 Alembic 初始迁移/``ddl.py`` 创建，不依赖 create_all）。

映射与仓库根 ``schema.sql`` 一致；ORM 只用于查询与写入，DDL 约束（CHECK、触发器、
部分唯一索引）由迁移负责。
"""

from __future__ import annotations

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    name_key: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)

    products: Mapped[list[Product]] = relationship(back_populates="category")


class Asset(Base):
    __tablename__ = "assets"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    original_name: Mapped[str] = mapped_column(String, nullable=False)
    content_hash: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    storage_key: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    mime_type: Mapped[str] = mapped_column(String, nullable=False)
    original_width: Mapped[int] = mapped_column(Integer, nullable=False)
    original_height: Mapped[int] = mapped_column(Integer, nullable=False)
    display_width: Mapped[int] = mapped_column(Integer, nullable=False)
    display_height: Mapped[int] = mapped_column(Integer, nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    thumbnail_key: Mapped[str | None] = mapped_column(String, nullable=True)
    thumbnail_state: Mapped[str] = mapped_column(String, nullable=False, default="pending")
    status: Mapped[str] = mapped_column(String, nullable=False, default="unclassified")
    deleted_at: Mapped[str | None] = mapped_column(String, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)


class AssetAlias(Base):
    __tablename__ = "asset_aliases"

    asset_id: Mapped[str] = mapped_column(String, ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True)
    file_name: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    category_id: Mapped[str] = mapped_column(String, ForeignKey("categories.id"), nullable=False)
    sku_code: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    product_name: Mapped[str] = mapped_column(String, nullable=False)
    spec: Mapped[str] = mapped_column(String, nullable=False, default="")
    cover_asset_id: Mapped[str | None] = mapped_column(String, ForeignKey("assets.id"), nullable=True)
    note: Mapped[str] = mapped_column(String, nullable=False, default="")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)

    category: Mapped[Category] = relationship(back_populates="products")
    scenes: Mapped[list[Scene]] = relationship(back_populates="product")


class Scene(Base):
    __tablename__ = "scenes"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    sku_id: Mapped[str] = mapped_column(String, ForeignKey("products.id"), nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    name_key: Mapped[str] = mapped_column(String, nullable=False)
    note: Mapped[str] = mapped_column(String, nullable=False, default="")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)

    product: Mapped[Product] = relationship(back_populates="scenes")
    image_sets: Mapped[list[ImageSet]] = relationship(back_populates="scene")


class ImageSet(Base):
    __tablename__ = "image_sets"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    scene_id: Mapped[str] = mapped_column(String, ForeignKey("scenes.id"), nullable=False)
    optional_label: Mapped[str | None] = mapped_column(String, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)

    scene: Mapped[Scene] = relationship(back_populates="image_sets")
    asins: Mapped[list[ImageSetAsin]] = relationship(
        back_populates="image_set",
        primaryjoin="ImageSet.id == foreign(ImageSetAsin.image_set_id)",
    )
    items: Mapped[list[ImageSetItem]] = relationship(
        back_populates="image_set",
        primaryjoin="ImageSet.id == foreign(ImageSetItem.image_set_id)",
    )
    modules: Mapped[list[ApModule]] = relationship(
        back_populates="image_set",
        primaryjoin="ImageSet.id == foreign(ApModule.image_set_id)",
    )


class ImageSetAsin(Base):
    __tablename__ = "image_set_asins"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    image_set_id: Mapped[str] = mapped_column(String, nullable=False)
    scene_id: Mapped[str] = mapped_column(String, nullable=False)
    asin: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)

    image_set: Mapped[ImageSet] = relationship(
        back_populates="asins",
        primaryjoin="ImageSet.id == foreign(ImageSetAsin.image_set_id)",
    )


class ApModule(Base):
    __tablename__ = "ap_modules"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    image_set_id: Mapped[str] = mapped_column(String, ForeignKey("image_sets.id"), nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)
    removed_at: Mapped[str | None] = mapped_column(String, nullable=True)

    image_set: Mapped[ImageSet] = relationship(
        back_populates="modules",
        primaryjoin="ImageSet.id == foreign(ApModule.image_set_id)",
    )
    items: Mapped[list[ImageSetItem]] = relationship(
        back_populates="module",
        primaryjoin="ApModule.id == foreign(ImageSetItem.module_id)",
    )


class ImageSetItem(Base):
    __tablename__ = "image_set_items"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    image_set_id: Mapped[str] = mapped_column(String, ForeignKey("image_sets.id"), nullable=False)
    asset_id: Mapped[str] = mapped_column(String, ForeignKey("assets.id"), nullable=False)
    type: Mapped[str] = mapped_column(String, nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False, default="")
    sort_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    module_id: Mapped[str | None] = mapped_column(String, nullable=True)
    device: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)
    removed_at: Mapped[str | None] = mapped_column(String, nullable=True)

    image_set: Mapped[ImageSet] = relationship(
        back_populates="items",
        primaryjoin="ImageSet.id == foreign(ImageSetItem.image_set_id)",
    )
    asset: Mapped[Asset] = relationship()
    module: Mapped[ApModule | None] = relationship(
        back_populates="items",
        primaryjoin="foreign(ImageSetItem.module_id) == ApModule.id",
    )


class Tag(Base):
    __tablename__ = "tags"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    name_key: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    color: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)


class AssetTag(Base):
    __tablename__ = "asset_tags"

    asset_id: Mapped[str] = mapped_column(String, ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[str] = mapped_column(String, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class TrashEntry(Base):
    __tablename__ = "trash_entries"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    entity_type: Mapped[str] = mapped_column(String, nullable=False)
    entity_id: Mapped[str] = mapped_column(String, nullable=False)
    snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    removed_at: Mapped[str] = mapped_column(String, nullable=False)
    restored_at: Mapped[str | None] = mapped_column(String, nullable=True)


class ImportBatch(Base):
    __tablename__ = "import_batches"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_kind: Mapped[str] = mapped_column(String, nullable=False)
    source_name: Mapped[str] = mapped_column(String, nullable=False)
    mode: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    mapping_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    counts_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)
    expires_at: Mapped[str | None] = mapped_column(String, nullable=True)
    committed_at: Mapped[str | None] = mapped_column(String, nullable=True)


class ImportBatchRow(Base):
    __tablename__ = "import_batch_rows"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    batch_id: Mapped[str] = mapped_column(String, ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=False)
    row_no: Mapped[int] = mapped_column(Integer, nullable=False)
    external_record_key: Mapped[str | None] = mapped_column(String, nullable=True)
    sku_code: Mapped[str | None] = mapped_column(String, nullable=True)
    matched_sku_id: Mapped[str | None] = mapped_column(String, ForeignKey("products.id"), nullable=True)
    expected_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_json: Mapped[str] = mapped_column(Text, nullable=False)
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    action: Mapped[str] = mapped_column(String, nullable=False)
    errors_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")


class DataSource(Base):
    __tablename__ = "data_sources"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    provider: Mapped[str] = mapped_column(String, nullable=False)
    file_ref: Mapped[str] = mapped_column(String, nullable=False)
    sheet_ref: Mapped[str] = mapped_column(String, nullable=False)
    view_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    credential_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    schedule_kind: Mapped[str] = mapped_column(String, nullable=False, default="manual")
    interval_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    local_daily_time: Mapped[str | None] = mapped_column(String, nullable=True)
    timezone: Mapped[str] = mapped_column(String, nullable=False, default="Asia/Shanghai")
    next_run_at: Mapped[str | None] = mapped_column(String, nullable=True)
    last_success_at: Mapped[str | None] = mapped_column(String, nullable=True)
    last_attempt_at: Mapped[str | None] = mapped_column(String, nullable=True)
    connection_status: Mapped[str] = mapped_column(String, nullable=False, default="unverified")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)


class SourceFieldMapping(Base):
    __tablename__ = "source_field_mappings"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_id: Mapped[str] = mapped_column(String, ForeignKey("data_sources.id"), nullable=False)
    external_field_ref: Mapped[str] = mapped_column(String, nullable=False)
    target_field: Mapped[str] = mapped_column(String, nullable=False)
    update_policy: Mapped[str] = mapped_column(String, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    allow_empty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class SourceRecord(Base):
    __tablename__ = "source_records"

    source_id: Mapped[str] = mapped_column(String, ForeignKey("data_sources.id"), primary_key=True)
    external_record_key: Mapped[str] = mapped_column(String, primary_key=True)
    sku_id: Mapped[str | None] = mapped_column(String, ForeignKey("products.id"), nullable=True)
    last_sku_code: Mapped[str | None] = mapped_column(String, nullable=True)
    last_success_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    content_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    last_seen_at: Mapped[str | None] = mapped_column(String, nullable=True)
    visibility: Mapped[str] = mapped_column(String, nullable=False, default="seen")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    source_id: Mapped[str | None] = mapped_column(String, ForeignKey("data_sources.id"), nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    request_id: Mapped[str | None] = mapped_column(String, nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    progress_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String, nullable=True)
    available_at: Mapped[str] = mapped_column(String, nullable=False)
    lease_until: Mapped[str | None] = mapped_column(String, nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)
    started_at: Mapped[str | None] = mapped_column(String, nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String, nullable=True)


class SyncRun(Base):
    __tablename__ = "sync_runs"

    job_id: Mapped[str] = mapped_column(String, ForeignKey("jobs.id"), primary_key=True)
    source_id: Mapped[str] = mapped_column(String, ForeignKey("data_sources.id"), nullable=False)
    trigger_kind: Mapped[str] = mapped_column(String, nullable=False)
    mode: Mapped[str] = mapped_column(String, nullable=False)
    import_batch_id: Mapped[str | None] = mapped_column(String, ForeignKey("import_batches.id"), nullable=True)
    snapshot_complete: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    counts_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    error_summary: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)


class SyncConflict(Base):
    __tablename__ = "sync_conflicts"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    sync_job_id: Mapped[str] = mapped_column(String, ForeignKey("sync_runs.job_id"), nullable=False)
    external_record_key: Mapped[str | None] = mapped_column(String, nullable=True)
    sku_id: Mapped[str | None] = mapped_column(String, ForeignKey("products.id"), nullable=True)
    field_name: Mapped[str | None] = mapped_column(String, nullable=True)
    base_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    local_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    external_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="open")
    resolution_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    resolved_at: Mapped[str | None] = mapped_column(String, nullable=True)


class OperationPlan(Base):
    __tablename__ = "operation_plans"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    actor: Mapped[str] = mapped_column(String, nullable=False)
    operation: Mapped[str] = mapped_column(String, nullable=False)
    target_json: Mapped[str] = mapped_column(Text, nullable=False)
    preconditions_json: Mapped[str] = mapped_column(Text, nullable=False)
    summary_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    expires_at: Mapped[str] = mapped_column(String, nullable=False)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"

    actor: Mapped[str] = mapped_column(String, primary_key=True)
    operation: Mapped[str] = mapped_column(String, primary_key=True)
    request_key: Mapped[str] = mapped_column(String, primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String, nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    actor: Mapped[str] = mapped_column(String, nullable=False)
    channel: Mapped[str] = mapped_column(String, nullable=False)
    request_id: Mapped[str] = mapped_column(String, nullable=False)
    operation: Mapped[str] = mapped_column(String, nullable=False)
    target_json: Mapped[str] = mapped_column(Text, nullable=False)
    change_summary_json: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)

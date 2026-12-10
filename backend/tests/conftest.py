"""pytest 基座：独立临时数据目录 + 已迁移测试库 + 认证客户端。"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.db.migrate import run_migrations
from backend.app.db.session import Database
from backend.app.main import create_app

TEST_TOKEN = "test-owner-token-0123456789"


@pytest.fixture(scope="session")
def reference_dir() -> Path:
    root = Path(__file__).resolve().parents[2]
    return root / "reference"


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    s = Settings(
        data_dir=tmp_path / "data",
        test_mode=True,
        owner_token=TEST_TOKEN,
        runner_enabled=False,
        port=8765,
        log_level="WARNING",
    )
    s.ensure_dirs()
    s.ensure_no_shared_network_path()
    run_migrations(s.db_path)
    return s


@pytest.fixture()
def database(settings: Settings) -> Iterator[Database]:
    db = Database(settings.db_path)
    yield db
    db.dispose()


@pytest.fixture()
def app(settings: Settings):
    application = create_app(settings, migrate=False)
    yield application
    application.state.db.dispose()


@pytest.fixture()
def client(app, settings: Settings) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as test_client:
        test_client.headers.update({"Authorization": f"Bearer {settings.owner_token}"})
        yield test_client


@pytest.fixture()
def auth_headers(settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.owner_token}"}


@pytest.fixture()
def copy_workbook(reference_dir: Path, tmp_path: Path):
    """把真实产品资料复制到临时目录，避免测试改写源文件。"""

    def _copy() -> Path:
        target = tmp_path / "产品资料.xlsx"
        shutil.copyfile(reference_dir / "产品资料.xlsx", target)
        return target

    return _copy


def assert_ok(response) -> dict:
    body = response.json()
    assert response.status_code < 300, (response.status_code, body)
    assert body.get("ok") is True, body
    return body["data"]


class Factories:
    """直接写测试库的领域对象工厂（只用于构造图片/组等前置数据）。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings

    def asset(
        self,
        name: str = "图片.png",
        *,
        status: str = "library",
        width: int = 900,
        height: int = 900,
        mime: str = "image/png",
    ):
        import hashlib
        import uuid

        from backend.app.db.models import Asset
        from backend.app.db.session import utcnow

        now = utcnow()
        digest = hashlib.sha256(name.encode("utf-8") + uuid.uuid4().bytes).hexdigest()
        with self.database.session() as session:
            asset = Asset(
                id=str(uuid.uuid4()),
                original_name=name,
                content_hash=digest,
                storage_key=f"originals/{digest[:2]}/{digest}.png",
                mime_type=mime,
                original_width=width,
                original_height=height,
                display_width=width,
                display_height=height,
                byte_size=1024,
                thumbnail_key=None,
                thumbnail_state="ready",
                status=status,
                deleted_at=now if status == "trash" else None,
                revision=1,
                created_at=now,
                updated_at=now,
            )
            session.add(asset)
            session.flush()
            session.expunge(asset)
            return asset

    def asset_with_file(
        self,
        name: str = "图片.png",
        *,
        width: int = 900,
        height: int = 900,
        color: tuple[int, int, int] | None = None,
        fmt: str = "PNG",
        status: str = "library",
    ):
        """写入真实图片字节到 content-addressed 存储，并返回对应 Asset。"""
        import hashlib
        import io
        import uuid

        from PIL import Image

        from backend.app.db.models import Asset
        from backend.app.db.session import utcnow

        if color is None:
            color = (uuid.uuid4().int % 200 + 20, uuid.uuid4().int % 200 + 20, uuid.uuid4().int % 200 + 20)
        image = Image.new("RGB", (width, height), color)
        buffer = io.BytesIO()
        image.save(buffer, format=fmt)
        data = buffer.getvalue()
        digest = hashlib.sha256(data).hexdigest()
        extension = ".png" if fmt == "PNG" else (".webp" if fmt == "WEBP" else ".jpg")
        storage_key = f"originals/{digest[:2]}/{digest}{extension}"
        path = self.settings.root / storage_key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        now = utcnow()
        asset_id = str(uuid.uuid4())
        mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}.get(fmt, "image/png")
        with self.database.session() as session:
            asset = Asset(
                id=asset_id,
                original_name=name,
                content_hash=digest,
                storage_key=storage_key,
                mime_type=mime,
                original_width=width,
                original_height=height,
                display_width=width,
                display_height=height,
                byte_size=len(data),
                thumbnail_key=None,
                thumbnail_state="pending",
                status=status,
                deleted_at=now if status == "trash" else None,
                revision=1,
                created_at=now,
                updated_at=now,
            )
            session.add(asset)
            session.flush()
            session.expunge(asset)
            return asset

    def product_scene(self, *, sku: str = "SKU001", name: str = "测试产品", category: str = "测试品类"):
        import uuid

        from backend.app.db.models import Category, Product, Scene
        from backend.app.db.session import utcnow
        from backend.app.domain.common import normalize_key

        now = utcnow()
        with self.database.session() as session:
            category_row = Category(
                id=str(uuid.uuid4()), name=category, name_key=normalize_key(category), sort_order=0,
                created_at=now, updated_at=now,
            )
            session.add(category_row)
            session.flush()
            product = Product(
                id=str(uuid.uuid4()), category_id=category_row.id, sku_code=sku, product_name=name,
                spec="", note="", revision=1, created_at=now, updated_at=now,
            )
            session.add(product)
            session.flush()
            scene = Scene(
                id=str(uuid.uuid4()), sku_id=product.id, name="车库架", name_key=normalize_key("车库架"),
                note="", sort_order=0, created_at=now, updated_at=now,
            )
            session.add(scene)
            session.flush()
            session.expunge(product)
            session.expunge(scene)
            return product, scene

    def image_set(self, scene_id: str, label: str | None = None):
        import uuid

        from backend.app.db.models import ImageSet
        from backend.app.db.session import utcnow

        now = utcnow()
        with self.database.session() as session:
            image_set = ImageSet(
                id=str(uuid.uuid4()), scene_id=scene_id, optional_label=label, revision=1,
                created_at=now, updated_at=now,
            )
            session.add(image_set)
            session.flush()
            session.expunge(image_set)
            return image_set

    def asset_row(self, asset_id: str):
        from backend.app.db.models import Asset

        with self.database.session() as session:
            row = session.get(Asset, asset_id)
            if row is not None:
                session.expunge(row)
            return row

    def count_assets(self, name: str | None = None) -> int:
        from sqlalchemy import func, select

        from backend.app.db.models import Asset

        with self.database.session() as session:
            stmt = select(func.count()).select_from(Asset)
            if name is not None:
                stmt = stmt.where(Asset.original_name == name)
            return int(session.execute(stmt).scalar_one())


@pytest.fixture()
def factories(database: Database, settings: Settings) -> Factories:
    return Factories(database, settings)


"""A11/T15：应用重启后数据/标签/文件/组/ASIN/布局设置完整；迁移前后引用不破坏。"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[3]
TOKEN = "restart-owner-token-0123456789"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _health_ok(base_url: str, timeout: float = 60.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(f"{base_url}/health", timeout=1.5).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    return False


class Server:
    def __init__(self, data_dir: Path, port: int) -> None:
        self.data_dir = data_dir
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self.process: subprocess.Popen | None = None

    def start(self) -> None:
        env = os.environ.copy()
        env.update(
            {
                "ECOM_DATA_DIR": str(self.data_dir),
                "ECOM_TEST_MODE": "1",
                "ECOM_OWNER_TOKEN": TOKEN,
                "PYTHONIOENCODING": "utf-8",
            }
        )
        db_file = self.data_dir / "db" / "app.sqlite3"
        # 端口可能被其它测试遗留的服务占用：健康检查会连到别人的实例，
        # 后续写入就落到别的数据目录。启动后校验本实例确实创建了自己的数据库。
        fresh = not db_file.exists()
        for attempt in range(3):
            self.process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1",
                 "--port", str(self.port), "--log-level", "warning"],
                cwd=PROJECT_ROOT,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if _health_ok(self.base_url) and (not fresh or db_file.exists()):
                return
            self.stop()
            if attempt < 2:
                self.port = _free_port()
                self.base_url = f"http://127.0.0.1:{self.port}"
        raise AssertionError("服务启动失败：端口被占用或数据目录未创建")

    def stop(self) -> None:
        if self.process is None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:  # pragma: no cover
            self.process.kill()
            self.process.wait(timeout=10)
        self.process = None
        # 等监听端口真正释放，避免下次启动连到正在关闭的 socket
        deadline = time.time() + 10
        while time.time() < deadline:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                try:
                    sock.bind(("127.0.0.1", self.port))
                    break
                except OSError:  # pragma: no cover
                    time.sleep(0.2)

    def client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {TOKEN}"},
            timeout=60.0,
        )


def _api_ok(response: httpx.Response) -> dict:
    body = response.json()
    assert response.status_code < 300, (response.status_code, body)
    assert body["ok"] is True, body
    return body["data"]


@pytest.mark.slow
def test_restart_keeps_business_state_and_migration_is_safe(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    port = _free_port()
    server = Server(data_dir, port)
    server.start()
    asset_id = ""
    set_id = ""
    try:
        with server.client() as client:
            batch = _api_ok(
                client.post(
                    "/api/v1/product-imports/preview-rows",
                    json={
                        "rows": [["重启品类", "重启产品", "001234"], ["重启品类", "重启产品2", "001235"]],
                        "mode": "insert_only",
                    },
                )
            )
            _api_ok(
                client.post(
                    f"/api/v1/product-imports/{batch['id']}/commit",
                    json={"mode": "insert_only", "confirm": True},
                )
            )
            product = _api_ok(client.get("/api/v1/products", params={"q": "001234"}))["items"][0]
            scene = _api_ok(client.post("/api/v1/scenes", json={"sku_id": product["id"], "name": "车库架"}))
            image_set = _api_ok(client.post("/api/v1/image-sets", json={"scene_id": scene["id"]}))
            set_id = image_set["id"]
            image_path = tmp_path / "restart.png"
            Image.new("RGB", (640, 384), (30, 90, 180)).save(image_path)
            with image_path.open("rb") as handle:
                upload = _api_ok(
                    client.post(
                        "/api/v1/assets/uploads",
                        files={"files": ("restart.png", handle, "image/png")},
                        data={"initial_status": "library"},
                    )
                )
            asset_id = upload["asset_ids"][0]
            plan = _api_ok(
                client.post(
                    "/api/v1/operations/preview",
                    json={
                        "operation": "asset_set.attach",
                        "payload": {"set_id": set_id, "assets": [{"asset_id": asset_id, "type": "main"}]},
                    },
                )
            )
            _api_ok(client.post(f"/api/v1/operations/{plan['plan_id']}/commit", json={"confirm": True}))
            plan = _api_ok(
                client.post(
                    "/api/v1/operations/preview",
                    json={"operation": "asin.assign", "payload": {"set_id": set_id, "asins": ["B0REST1111"]}},
                )
            )
            _api_ok(client.post(f"/api/v1/operations/{plan['plan_id']}/commit", json={"confirm": True}))
            tag = _api_ok(client.post("/api/v1/tags", json={"name": "重启标签"}))
            plan = _api_ok(
                client.post(
                    "/api/v1/operations/preview",
                    json={"operation": "tags.add", "payload": {"asset_ids": [asset_id], "tag_ids": [tag["id"]]}},
                )
            )
            _api_ok(client.post(f"/api/v1/operations/{plan['plan_id']}/commit", json={"confirm": True}))
            # 布局偏好持久化
            _api_ok(
                client.patch(
                    "/api/v1/settings",
                    json={"key": "view_defaults", "value": {"normal": {"columns": 4}, "ap": {"columns": 2}}},
                )
            )
    finally:
        server.stop()

    # 迁移升级（幂等）后重启
    from backend.app.db.migrate import current_revision, run_migrations

    last_error: Exception | None = None
    for _attempt in range(5):
        try:
            run_migrations(data_dir / "db" / "app.sqlite3")
            last_error = None
            break
        except Exception as error:  # Windows 下子进程刚退出时可能短暂持有文件句柄
            last_error = error
            time.sleep(0.5)
    assert last_error is None, f"迁移失败：{last_error}"
    assert current_revision(data_dir / "db" / "app.sqlite3") == "0001_initial"

    server.start()
    try:
        with server.client() as client:
            products = _api_ok(client.get("/api/v1/products"))
            assert products["total"] == 2
            set_detail = _api_ok(client.get(f"/api/v1/image-sets/{set_id}"))
            assert set_detail["asins"] == ["B0REST1111"]
            assert set_detail["normal_items"][0]["asset_id"] == asset_id
            asset = _api_ok(client.get(f"/api/v1/assets/{asset_id}"))
            assert asset["display_width"] == 640 and asset["display_height"] == 384
            assert [item["name"] for item in asset["tags"]] == ["重启标签"]
            # 原图字节仍可下载且 hash 一致
            download = client.get(f"/api/v1/assets/{asset_id}/file")
            assert download.status_code == 200
            assert __import__("hashlib").sha256(download.content).hexdigest() == asset["content_hash"]
            settings = _api_ok(client.get("/api/v1/settings"))
            assert settings["view_defaults"]["normal"]["columns"] == 4
            assert settings["view_defaults"]["ap"]["columns"] == 2
            report = _api_ok(client.get("/api/v1/maintenance/check"))
            assert report["ok"] is True, report
    finally:
        server.stop()

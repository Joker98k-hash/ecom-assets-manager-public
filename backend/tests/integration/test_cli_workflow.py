"""A10/T21/T22/T23：只用 assetctl 在独立测试库完成完整业务流（无浏览器）。

覆盖：产品导入预览→提交→查询、场景、素材上传、素材组归类、ASIN 关联、组合检索、
批量打标（预演/确认）、导出 ZIP 并校验、任务查询、备份、幂等重试。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import httpx
import pytest
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[3]
TOKEN = "cli-e2e-owner-token-0123456789"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _assetctl() -> list[str]:
    executable = shutil.which("assetctl")
    if executable:
        return [executable]
    return [sys.executable, "-m", "backend.app.cli.main"]


def _wait_health(base_url: str, timeout: float = 90.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            response = httpx.get(f"{base_url}/health", timeout=2.0)
            if response.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"服务未在 {timeout}s 内启动：{base_url}")


@pytest.fixture(scope="module")
def live_server(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("cli-e2e-data")
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env.update(
        {
            "ECOM_DATA_DIR": str(data_dir),
            "ECOM_TEST_MODE": "1",
            "ECOM_OWNER_TOKEN": TOKEN,
            "PYTHONIOENCODING": "utf-8",
        }
    )
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend.app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=PROJECT_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_health(base_url)
        yield {"base_url": base_url, "data_dir": data_dir, "token": TOKEN}
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:  # pragma: no cover
            process.kill()


def run_cli(server: dict, *args: str, expect: int = 0, timeout: float = 180.0) -> dict:
    env = os.environ.copy()
    env.update(
        {
            "ECOM_API_URL": server["base_url"],
            "ECOM_CLI_TOKEN": server["token"],
            "ECOM_DATA_DIR": str(server["data_dir"]),
            "ECOM_TEST_MODE": "1",
            "ECOM_OWNER_TOKEN": server["token"],
            "PYTHONIOENCODING": "utf-8",
        }
    )
    result = subprocess.run(
        [*_assetctl(), *args, "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=PROJECT_ROOT,
        env=env,
        timeout=timeout,
    )
    assert result.returncode == expect, (args, result.returncode, result.stdout[-2000:], result.stderr[-2000:])
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:  # pragma: no cover
        raise AssertionError(f"CLI 未返回单个 JSON 文档：{result.stdout} {result.stderr}")


def test_cli_only_full_workflow(live_server, tmp_path: Path) -> None:
    server = live_server
    # 1) 产品导入预览（dry-run 只生成计划，不改主表）
    preview = run_cli(
        server,
        "products",
        "import",
        "--file",
        str(PROJECT_ROOT / "reference" / "产品资料.xlsx"),
        "--dry-run",
    )
    batch_id = preview["id"]
    assert preview["counts"]["insert"] == 62
    listed = run_cli(server, "products", "list")
    assert listed["total"] == 0, "预演不得写入主表"

    # 2) 提交并校验 62 SKU / 15 品类，重复导入不新增
    commit = run_cli(server, "products", "commit", "--batch-id", batch_id, "--confirm")
    assert commit["created"] == 62
    categories = run_cli(server, "categories", "list")
    assert len(categories["items"]) == 15
    products = run_cli(server, "products", "list", "--limit", "100")
    assert products["total"] == 62
    sample = products["items"][0]
    sku = sample["sku_code"]
    found = run_cli(server, "products", "list", "--q", sample["product_name"])
    assert any(item["id"] == sample["id"] for item in found["items"])

    second = run_cli(
        server,
        "products",
        "import",
        "--file",
        str(PROJECT_ROOT / "reference" / "产品资料.xlsx"),
        "--dry-run",
    )
    assert second["counts"]["insert"] == 0
    assert second["counts"]["unchanged"] == 62
    run_cli(server, "products", "commit", "--batch-id", second["id"], "--confirm")
    assert run_cli(server, "products", "list", "--limit", "100")["total"] == 62

    # 3) 场景
    scene = run_cli(server, "scenes", "create", "--sku-id", sample["id"], "--name", "车库架")
    scene_id = scene["id"]

    # 4) 素材上传（真实 PNG）
    image_path = tmp_path / "sample.png"
    Image.new("RGB", (900, 600), (10, 120, 200)).save(image_path)
    uploaded = run_cli(server, "assets", "upload", "--file", str(image_path))
    asset_id = uploaded["asset_ids"][0]
    detail = run_cli(server, "assets", "get", asset_id)
    assert detail["display_width"] == 900
    assert detail["display_height"] == 600

    # 5) 轻量素材组 + 归类
    image_set = run_cli(server, "asset-sets", "create", "--scene-id", scene_id)
    set_id = image_set["id"]
    attach_plan = run_cli(
        server,
        "asset-sets",
        "attach",
        "--set-id",
        set_id,
        "--asset-id",
        asset_id,
        "--type",
        "main",
    )
    assert attach_plan["can_apply"] is True
    attach_commit = run_cli(
        server,
        "operations",
        "commit",
        "--plan-id",
        attach_plan["plan_id"],
        "--confirm",
    )
    assert attach_commit["status"] == "applied"

    # 6) ASIN 关联（预演 → 确认）
    asin_plan = run_cli(server, "asin", "assign", "--set-id", set_id, "--asin", "B0DEMO4709")
    assert asin_plan["can_apply"] is True
    run_cli(server, "operations", "commit", "--plan-id", asin_plan["plan_id"], "--confirm")
    sets = run_cli(server, "asset-sets", "list", "--sku", sku, "--scene", "车库架")
    assert sets["items"][0]["asins"] == ["B0DEMO4709"]
    assert sets["items"][0]["item_counts"]["main"] == 1

    # 7) 标签创建 + 批量打标（预演/确认）
    run_cli(server, "tags", "create", "--name", "已审核")
    tag_plan = run_cli(server, "tags", "add", "--asset-id", asset_id, "--tag", "已审核")
    assert tag_plan["changes"] == 1
    run_cli(server, "operations", "commit", "--plan-id", tag_plan["plan_id"], "--confirm")
    searched = run_cli(server, "assets", "search", "--sku", sku, "--tag", "已审核")
    assert searched["total"] == 1
    assert searched["items"][0]["id"] == asset_id
    assert searched["items"][0]["usage"]["image_set_items"][0]["asins"] == ["B0DEMO4709"]

    # 8) 导出：预演 → 任务 → 等待 → 下载 → 校验 ZIP 清单与 hash
    export_plan = run_cli(server, "exports", "create", "--set-id", set_id)
    assert export_plan["can_apply"] is True
    final_job = run_cli(
        server,
        "exports",
        "create",
        "--set-id",
        set_id,
        "--no-dry-run",
        "--confirm",
        "--wait",
    )
    assert final_job["status"] == "succeeded", final_job
    job_id = final_job["id"]
    by_job = run_cli(server, "jobs", "get", "--id", job_id)
    assert by_job["status"] == "succeeded"
    download = httpx.get(
        f"{server['base_url']}/api/v1/exports/{job_id}/download",
        headers={"Authorization": f"Bearer {server['token']}"},
        timeout=30.0,
    )
    assert download.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(download.content))
    manifest = archive.read("manifest.csv").decode("utf-8-sig")
    assert "B0DEMO4709" in manifest
    members = [name for name in archive.namelist() if not name.endswith(".csv") and not name.endswith(".txt")]
    assert len(members) == 1
    digest = hashlib.sha256(archive.read(members[0])).hexdigest()
    assert digest == hashlib.sha256(image_path.read_bytes()).hexdigest()

    # 9) 备份任务（--wait 返回真实 manifest 校验结果）
    backup = run_cli(server, "backup", "create", "--wait")
    assert backup["backup_id"]
    assert backup["restorable"] is True
    assert backup["files_total"] == 1

    # 10) 重试不重复：同一导出计划（预览 dry-run 生成）重复提交只产生一个任务
    headers = {"Authorization": f"Bearer {server['token']}"}
    first = httpx.post(
        f"{server['base_url']}/api/v1/exports",
        json={"plan_id": export_plan["plan_id"], "format": "zip"},
        headers=headers,
        timeout=30.0,
    )
    second = httpx.post(
        f"{server['base_url']}/api/v1/exports",
        json={"plan_id": export_plan["plan_id"], "format": "zip"},
        headers=headers,
        timeout=30.0,
    )
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["data"]["id"] == second.json()["data"]["id"]
    assert first.json()["data"]["id"] != job_id  # 与 --wait 分支各自独立的计划

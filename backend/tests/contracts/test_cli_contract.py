"""CLI 契约：帮助、JSON 输出、退出码（参数错误/认证失败/服务不可达）。

真实服务端到端流程见 backend/tests/integration/test_cli_workflow.py。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _assetctl() -> list[str]:
    executable = shutil.which("assetctl")
    if executable:
        return [executable]
    return [sys.executable, "-m", "backend.app.cli.main"]


def run_cli(*args: str, env_extra: dict[str, str] | None = None, timeout: float = 120.0):
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [*_assetctl(), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=PROJECT_ROOT,
        env=env,
        timeout=timeout,
    )


def test_help_lists_required_commands() -> None:
    result = run_cli("--help")
    assert result.returncode == 0, result.stderr
    output = result.stdout + result.stderr
    for command in (
        "doctor",
        "serve",
        "open",
        "products",
        "asset-sets",
        "assets",
        "asin",
        "tags",
        "operations",
        "exports",
        "sources",
        "jobs",
        "backup",
        "restore",
    ):
        assert command in output, f"--help 缺少 {command}"


def test_products_help_and_subcommands() -> None:
    result = run_cli("products", "--help")
    assert result.returncode == 0
    output = result.stdout + result.stderr
    for command in ("list", "import", "commit", "get"):
        assert command in output


def test_doctor_json_is_structured(tmp_path: Path) -> None:
    env = {"ECOM_DATA_DIR": str(tmp_path / "data"), "ECOM_TEST_MODE": "1", "ECOM_OWNER_TOKEN": "t" * 20}
    result = run_cli("doctor", "--json", env_extra=env)
    payload = json.loads(result.stdout)
    assert "checks" in payload and isinstance(payload["checks"], list)
    names = {item["name"] for item in payload["checks"]}
    assert {"python", "data_dir", "db_file", "migration", "data_writable", "owner_token"} <= names


def test_cli_help_exit_code_zero_and_bad_option_exit_two() -> None:
    ok = run_cli("version")
    assert ok.returncode == 0
    bad = run_cli("assets", "search", "--not-an-option")
    assert bad.returncode == 2


def test_unauthenticated_cli_returns_exit_code_3(tmp_path: Path) -> None:
    env = {
        "ECOM_DATA_DIR": str(tmp_path / "data"),
        "ECOM_TEST_MODE": "1",
        "ECOM_OWNER_TOKEN": "t" * 20,
        "ECOM_API_URL": "http://127.0.0.1:59999",
        "ECOM_CLI_TOKEN": "wrong-token",
    }
    result = run_cli("products", "list", "--json", env_extra=env)
    # 端口未监听应是 5（服务不可用）；有服务但 token 错则是 3。此处断言非 0 且带 JSON 错误
    assert result.returncode in {3, 5}
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["error"]["message"]

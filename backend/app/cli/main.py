"""assetctl：通过真实本地 HTTP API 操作业务服务的命令行入口。

UI / CLI / scheduler 共用同一服务层与校验；CLI 从不直接写数据库。
退出码：0 成功，2 参数错误，3 认证/权限，4 冲突或需要确认，5 服务/任务失败，6 部分失败。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any

import httpx
import typer

from backend.app.config import Settings

app = typer.Typer(
    name="assetctl",
    help="电商素材管理 CLI（通过本地 HTTP API 操作，支持 JSON 输出、预演/确认与任务状态）。",
    no_args_is_help=True,
    add_completion=False,
)
products_app = typer.Typer(help="产品资料与导入")
asset_sets_app = typer.Typer(help="素材组")
assets_app = typer.Typer(help="素材")
asin_app = typer.Typer(help="当前使用 ASIN")
tags_app = typer.Typer(help="标签")
operations_app = typer.Typer(help="预演/提交")
exports_app = typer.Typer(help="导出")
sources_app = typer.Typer(help="WPS 数据源")
jobs_app = typer.Typer(help="任务")
settings_app = typer.Typer(help="设置")
backup_app = typer.Typer(help="备份")
restore_app = typer.Typer(help="恢复")
scenes_app = typer.Typer(help="使用场景")
categories_app = typer.Typer(help="品类")
for sub, name in (
    (products_app, "products"),
    (asset_sets_app, "asset-sets"),
    (assets_app, "assets"),
    (asin_app, "asin"),
    (tags_app, "tags"),
    (operations_app, "operations"),
    (exports_app, "exports"),
    (sources_app, "sources"),
    (jobs_app, "jobs"),
    (settings_app, "settings"),
    (backup_app, "backup"),
    (restore_app, "restore"),
    (scenes_app, "scenes"),
    (categories_app, "categories"),
):
    app.add_typer(sub, name=name)

STATE: dict[str, Any] = {"json": False, "base_url": None, "token": None}


class CliError(Exception):
    def __init__(self, message: str, exit_code: int, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code
        self.details = details


def _resolve_base_url(explicit: str | None) -> str:
    if explicit:
        return explicit.rstrip("/")
    if STATE.get("base_url"):
        return str(STATE["base_url"]).rstrip("/")
    env = os.environ.get("ECOM_API_URL")
    if env:
        return env.rstrip("/")
    settings = Settings()
    return f"http://127.0.0.1:{settings.port}"


def _resolve_token(explicit: str | None) -> str:
    if explicit:
        return explicit
    if STATE.get("token"):
        return str(STATE["token"])
    env = os.environ.get("ECOM_CLI_TOKEN")
    if env:
        return env
    try:
        import keyring

        token = keyring.get_password("ecom-assets", "owner-token")
    except Exception:
        token = None
    if not token:
        raise CliError(
            "找不到 owner token。请先运行 `assetctl serve` 初始化，或设置 ECOM_CLI_TOKEN。",
            3,
        )
    return token


class ApiClient:
    def __init__(self, base_url: str, token: str, *, timeout: float = 30.0) -> None:
        self.base_url = base_url
        self.token = token
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        files: Any = None,
        data: Any = None,
        idempotency_key: str | None = None,
        timeout: float | None = None,
    ) -> Any:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "X-Ecom-Channel": "cli",
            "Accept": "application/json",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        url = f"{self.base_url}/api/v1{path}"
        try:
            # trust_env=False：本机 loopback 请求不该走 HTTP_PROXY/NO_PROXY；
            # 某些机器的 NO_PROXY 含异常条目（如裸 [::1]）会让 httpx 构造 Client 直接抛错。
            with httpx.Client(
                timeout=timeout or self.timeout, follow_redirects=True, trust_env=False
            ) as client:
                response = client.request(
                    method, url, params=params, json=json_body, files=files, data=data, headers=headers
                )
        except httpx.ConnectError as exc:
            raise CliError(
                f"无法连接本地服务 {self.base_url}；请先运行 `assetctl serve`。({exc})", 5
            ) from exc
        except httpx.TimeoutException as exc:
            raise CliError(f"请求超时：{method} {path}", 5) from exc
        try:
            body = response.json()
        except ValueError:
            raise CliError(f"服务返回非 JSON（HTTP {response.status_code}）", 5) from None
        if body.get("ok"):
            return body.get("data")
        error = body.get("error") or {}
        status = response.status_code
        if status in (401, 403):
            code = 3
        elif status == 409:
            code = 4
        elif status in (400, 404, 405, 422):
            code = 2
        else:
            code = 5
        raise CliError(error.get("message") or f"请求失败（HTTP {status}）", code, error)

    def get(self, path: str, **kwargs) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs) -> Any:
        return self.request("POST", path, **kwargs)

    def patch(self, path: str, **kwargs) -> Any:
        return self.request("PATCH", path, **kwargs)


def _client() -> ApiClient:
    return ApiClient(_resolve_base_url(None), _resolve_token(None))


def emit(data: Any, *, human: str | None = None) -> None:
    """--json 时 stdout 只输出一个结构化文档；人读模式输出摘要。"""
    if STATE["json"]:
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    else:
        typer.echo(human if human is not None else json.dumps(data, ensure_ascii=False, indent=2, default=str))


def note(message: str) -> None:
    """辅助信息只写 stderr，避免污染 --json 的 stdout。"""
    typer.echo(message, err=True)


def run(fn) -> None:
    """统一异常 → 退出码。"""
    try:
        fn()
    except CliError as exc:
        if STATE["json"]:
            typer.echo(
                json.dumps(
                    {"ok": False, "error": {"message": exc.message, "details": exc.details}},
                    ensure_ascii=False,
                    indent=2,
                    default=str,
                )
            )
        else:
            typer.echo(f"错误：{exc.message}", err=True)
        raise typer.Exit(exc.exit_code) from exc


def preview_and_commit(operation: str, payload: dict[str, Any], *, confirm: bool) -> Any:
    client = _client()
    plan = client.post("/operations/preview", json_body={"operation": operation, "payload": payload})
    note(f"预演：{operation} can_apply={plan.get('can_apply')} changes={plan.get('changes')}")
    if not confirm:
        emit(plan)
        note(f"未提交。确认执行请加 --confirm（plan_id={plan['plan_id']}）。")
        return plan
    if not plan.get("can_apply"):
        raise CliError("预演存在冲突，拒绝提交", 4, plan.get("conflicts"))
    result = client.post(f"/operations/{plan['plan_id']}/commit", json_body={"confirm": True})
    emit(result, human=f"已提交：{operation}")
    return result


# ---------------------------------------------------------------- 全局参数


@app.callback()
def main(
    base_url: str | None = typer.Option(None, "--base-url", help="本地服务地址（默认 127.0.0.1:端口）"),
    token: str | None = typer.Option(None, "--token", help="owner token（默认从 OS keyring 读取）"),
    verbose: bool = typer.Option(False, "--verbose", help="输出更多诊断"),
) -> None:
    STATE["base_url"] = base_url
    STATE["token"] = token
    STATE["verbose"] = verbose


# ---------------------------------------------------------------- 运行与诊断


@app.command()
def doctor() -> None:
    """检查本机运行环境、数据目录、迁移、认证与前端构建。"""

    def _run() -> None:
        settings = Settings()
        checks: list[dict[str, Any]] = []

        def check(name: str, ok: bool, detail: str) -> None:
            checks.append({"name": name, "ok": bool(ok), "detail": detail})

        check("python", sys.version_info >= (3, 12), sys.version.split()[0])
        settings.ensure_dirs()
        check("data_dir", settings.root.exists(), str(settings.root))
        check("db_file", settings.db_path.exists(), str(settings.db_path))
        revision = None
        tables = 0
        if settings.db_path.exists():
            from backend.app.db.migrate import current_revision

            try:
                revision = current_revision(settings.db_path)
            except Exception:
                revision = None
            import sqlite3

            try:
                conn = sqlite3.connect(settings.db_path)
                try:
                    tables = int(
                        conn.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
                    )
                finally:
                    conn.close()
            except Exception:
                tables = 0
        check("migration", revision is not None, f"revision={revision}, tables={tables}")
        writable = False
        try:
            probe = settings.tmp_dir / ".doctor-probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            writable = True
        except OSError:
            writable = False
        check("data_writable", writable, str(settings.tmp_dir))
        token_present = False
        token_source = ""
        try:
            token = _resolve_token(None)
            token_present = bool(token)
            token_source = "env" if os.environ.get("ECOM_CLI_TOKEN") else "keyring"
        except CliError:
            token_present = False
        check("owner_token", token_present, token_source or "缺失")
        dist = settings.frontend_dist or (Path(__file__).resolve().parents[3] / "frontend" / "dist")
        check("frontend_dist", Path(dist).exists(), str(dist))
        server_status = "unreachable"
        try:
            with httpx.Client(timeout=2.0, trust_env=False) as http:
                response = http.get(f"{_resolve_base_url(None)}/health")
                if response.status_code == 200:
                    server_status = response.json().get("data", {}).get("status", "ok")
        except Exception:
            server_status = "unreachable"
        check("server", True, server_status)
        payload = {
            "ok": all(item["ok"] for item in checks if item["name"] not in {"server"}),
            "checks": checks,
            "version": "0.1.0",
        }
        if STATE["json"]:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            for item in checks:
                typer.echo(f"[{'OK' if item['ok'] else '!!'}] {item['name']}: {item['detail']}")
            typer.echo("诊断完成" if payload["ok"] else "存在未通过项")
        if not payload["ok"]:
            raise typer.Exit(5)

    run(_run)


@app.command()
def serve(
    port: int | None = typer.Option(None, "--port", help="监听端口（默认 8765，只监听 loopback）"),
    data_dir: Path | None = typer.Option(None, "--data-dir", help="数据目录（默认 %LOCALAPPDATA%）"),
    log_level: str = typer.Option("info", "--log-level"),
) -> None:
    """启动本地服务（含迁移、单实例锁、作业 runner 与调度器）。"""
    import uvicorn

    from backend.app.db.migrate import run_migrations
    from backend.app.instance import InstanceLock
    from backend.app.main import create_app

    settings = Settings()
    if data_dir is not None:
        settings = Settings(data_dir=data_dir)
    if port is not None:
        settings = settings.model_copy(update={"port": port})
    settings.ensure_dirs()
    settings.ensure_no_shared_network_path()
    lock = InstanceLock(settings.root / "app.lock")
    try:
        lock.acquire()
    except RuntimeError as exc:
        typer.echo(f"错误：{exc}", err=True)
        raise typer.Exit(5) from exc
    try:
        run_migrations(settings.db_path)
        # 首次运行初始化 owner token（只存 OS 安全存储，不写日志/配置）
        from backend.app.auth import AuthService

        auth = AuthService(settings)
        auth.owner_token()
        typer.echo(f"服务启动：http://127.0.0.1:{settings.port}  数据目录：{settings.root}", err=True)
        uvicorn.run(
            create_app(settings, migrate=False),
            host=settings.host,
            port=settings.port,
            workers=1,
            log_level=log_level.lower(),
        )
    finally:
        lock.release()


@app.command()
def open_browser() -> None:
    """使用已认证的一次性 nonce 打开浏览器（不需要手动复制 token）。"""

    def _run() -> None:
        client = _client()
        data = client.post("/session/launch")
        url = data["url"]
        typer.echo(f"打开：{url}")
        webbrowser.open(url)

    run(_run)


app.command(name="open")(open_browser)


@app.command()
def stop() -> None:
    """按数据目录的单实例锁停止本机服务（需本机权限）。"""
    settings = Settings()
    lock_path = settings.root / "app.lock"
    if not lock_path.exists():
        typer.echo("未发现运行中的服务（没有单实例锁）。", err=True)
        raise typer.Exit(5)
    try:
        pid = int(lock_path.read_text(encoding="utf-8").strip().splitlines()[0])
    except (ValueError, OSError):
        pid = 0
    if pid <= 0:
        typer.echo("锁文件内容无效", err=True)
        raise typer.Exit(5)
    typer.echo(f"停止服务进程 pid={pid}")
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    else:
        os.kill(pid, 15)
    try:
        lock_path.unlink()
    except OSError:
        pass


# ---------------------------------------------------------------- 产品/品类/场景


@categories_app.command("list")
def categories_list(q: str | None = typer.Option(None, "--q")) -> None:
    run(lambda: emit(_client().get("/categories", params={"q": q} if q else None)))


@products_app.command("list")
def products_list(
    q: str | None = typer.Option(None, "--q", help="SKU 或产品名称"),
    category: str | None = typer.Option(None, "--category", help="品类名称或 ID"),
    limit: int = typer.Option(50, "--limit"),
    offset: int = typer.Option(0, "--offset"),
) -> None:
    def _run() -> None:
        client = _client()
        category_id = category
        if category:
            categories = client.get("/categories", params={"q": category})
            for item in categories["items"]:
                if item["name"] == category or item["id"] == category:
                    category_id = item["id"]
                    break
        data = client.get("/products", params={"q": q, "category_id": category_id, "limit": limit, "offset": offset})
        emit(data, human="\n".join(f"{p['sku_code']} · {p['product_name']}" for p in data["items"]))

    run(_run)


@products_app.command("import")
def products_import(
    file: Path = typer.Option(..., "--file", exists=True, dir_okay=False),
    mode: str = typer.Option("insert_only", "--mode"),
    dry_run: bool = typer.Option(True, "--dry-run/--no-dry-run"),
    batch_out: Path | None = typer.Option(None, "--batch-out", help="把 batch_id 写入文件供 commit 使用"),
) -> None:
    """预览文件导入（dry-run 只生成计划，不改主表）。"""

    def _run() -> None:
        client = _client()
        with file.open("rb") as handle:
            data = client.post(
                "/product-imports/preview-file",
                files={"file": (file.name, handle, "application/octet-stream")},
                data={"mode": mode},
                timeout=120,
            )
        note(f"批次 {data['id']} 计数：{json.dumps(data['counts'], ensure_ascii=False)}")
        if batch_out:
            batch_out.write_text(data["id"], encoding="utf-8")
        if dry_run:
            emit(data)
            return
        result = client.post(
            f"/product-imports/{data['id']}/commit",
            json_body={"mode": mode, "confirm": True, "allow_valid_only": False},
        )
        emit(result, human=f"已提交：新增 {result['created']} 更新 {result['updated']}")

    run(_run)


@products_app.command("commit")
def products_commit(
    batch_id: str = typer.Option(..., "--batch-id"),
    mode: str = typer.Option("insert_only", "--mode"),
    allow_valid_only: bool = typer.Option(False, "--allow-valid-only"),
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    def _run() -> None:
        if not confirm:
            raise CliError("提交需要 --confirm", 4)
        result = _client().post(
            f"/product-imports/{batch_id}/commit",
            json_body={"mode": mode, "confirm": True, "allow_valid_only": allow_valid_only},
        )
        emit(result, human=f"已提交：新增 {result['created']} 更新 {result['updated']}")

    run(_run)


@products_app.command("get")
def products_get(sku_id: str = typer.Argument(...)) -> None:
    run(lambda: emit(_client().get(f"/products/{sku_id}")))


@scenes_app.command("list")
def scenes_list(
    sku_id: str | None = typer.Option(None, "--sku-id"),
    q: str | None = typer.Option(None, "--q"),
) -> None:
    run(lambda: emit(_client().get("/scenes", params={"sku_id": sku_id, "q": q})))


@scenes_app.command("create")
def scenes_create(
    sku_id: str = typer.Option(..., "--sku-id"),
    name: str = typer.Option(..., "--name"),
    note: str = typer.Option("", "--note"),
) -> None:
    run(lambda: emit(_client().post("/scenes", json_body={"sku_id": sku_id, "name": name, "note": note})))


# ---------------------------------------------------------------- 素材


@assets_app.command("upload")
def assets_upload(
    file: Path = typer.Option(..., "--file", exists=True, dir_okay=False),
    status: str = typer.Option("unclassified", "--status"),
    tag: list[str] = typer.Option([], "--tag", help="标签名称，可重复"),
) -> None:
    def _run() -> None:
        client = _client()
        form: dict[str, Any] = {"initial_status": status}
        if tag:
            form["tags"] = tag
        with file.open("rb") as handle:
            data = client.post(
                "/assets/uploads",
                files={"files": (file.name, handle, "application/octet-stream")},
                data=form,
                timeout=300,
            )
        emit(data, human=f"上传完成：{json.dumps(data, ensure_ascii=False)[:400]}")

    run(_run)


@assets_app.command("search")
def assets_search(
    sku: str | None = typer.Option(None, "--sku"),
    scene: str | None = typer.Option(None, "--scene"),
    asin: str | None = typer.Option(None, "--asin"),
    asin_state: str | None = typer.Option(None, "--asin-state"),
    tag: list[str] = typer.Option([], "--tag"),
    tag_mode: str = typer.Option("any", "--tag-mode"),
    q: str | None = typer.Option(None, "--q"),
    status: str | None = typer.Option(None, "--status"),
    type: str | None = typer.Option(None, "--type"),
    limit: int = typer.Option(50, "--limit"),
    offset: int = typer.Option(0, "--offset"),
) -> None:
    def _run() -> None:
        client = _client()
        params: dict[str, Any] = {"limit": limit, "offset": offset, "tag_mode": tag_mode}
        if q:
            params["q"] = q
        if scene:
            params["scene"] = scene
        if asin:
            params["asin"] = asin
        if asin_state:
            params["asin_state"] = asin_state
        if status:
            params["status"] = status
        if type:
            params["type"] = type
        if tag:
            tag_ids = []
            known = client.get("/tags")
            by_name = {item["name"]: item["id"] for item in known["items"]}
            for name in tag:
                if name not in by_name:
                    raise CliError(f"标签不存在：{name}", 2)
                tag_ids.append(by_name[name])
            params["tag_ids"] = tag_ids
        if sku:
            products = client.get("/products", params={"q": sku})
            match = next((item for item in products["items"] if item["sku_code"] == sku), None)
            if match is None:
                raise CliError(f"SKU 不存在：{sku}", 2)
            params["sku_id"] = match["id"]
        data = client.get("/assets", params=params)
        emit(data, human="\n".join(f"{a['id']}  {a['original_name']}" for a in data["items"]))

    run(_run)


@assets_app.command("get")
def assets_get(asset_id: str = typer.Argument(...)) -> None:
    run(lambda: emit(_client().get(f"/assets/{asset_id}")))


# ---------------------------------------------------------------- 素材组


@asset_sets_app.command("list")
def sets_list(
    sku: str | None = typer.Option(None, "--sku"),
    scene: str | None = typer.Option(None, "--scene"),
    asin: str | None = typer.Option(None, "--asin"),
    asin_state: str | None = typer.Option(None, "--asin-state"),
) -> None:
    def _run() -> None:
        client = _client()
        params: dict[str, Any] = {}
        if sku:
            products = client.get("/products", params={"q": sku})
            match = next((item for item in products["items"] if item["sku_code"] == sku), None)
            if match is None:
                raise CliError(f"SKU 不存在：{sku}", 2)
            params["sku_id"] = match["id"]
        if scene:
            params["scene"] = scene
        if asin:
            params["asin"] = asin
        if asin_state:
            params["asin_state"] = asin_state
        data = client.get("/image-sets", params=params)
        emit(data, human="\n".join(f"{s['id']}  {s['sku_code']} · {s['scene_name']}  ASIN={s['asins']}" for s in data["items"]))

    run(_run)


@asset_sets_app.command("get")
def sets_get(set_id: str = typer.Argument(...)) -> None:
    run(lambda: emit(_client().get(f"/image-sets/{set_id}")))


@asset_sets_app.command("create")
def sets_create(
    scene_id: str = typer.Option(..., "--scene-id"),
    label: str | None = typer.Option(None, "--label"),
) -> None:
    run(lambda: emit(_client().post("/image-sets", json_body={"scene_id": scene_id, "optional_label": label})))


def _attach_payload(
    set_id: str,
    asset_ids: list[str],
    item_type: str,
    module_id: str | None,
    device: str | None,
    shared_policy: str | None,
    selected_asins: list[str],
) -> dict[str, Any]:
    assets = []
    for asset_id in asset_ids:
        entry: dict[str, Any] = {"asset_id": asset_id, "type": item_type}
        if item_type == "ap":
            entry["module_id"] = module_id
            entry["device"] = device
        assets.append(entry)
    payload: dict[str, Any] = {"set_id": set_id, "assets": assets}
    if shared_policy:
        payload["shared_policy"] = shared_policy
    if selected_asins:
        payload["selected_asins"] = selected_asins
    return payload


@asset_sets_app.command("attach")
def sets_attach(
    set_id: str = typer.Option(..., "--set-id"),
    asset_id: list[str] = typer.Option(..., "--asset-id"),
    type: str = typer.Option("main", "--type"),
    module_id: str | None = typer.Option(None, "--module-id"),
    device: str | None = typer.Option(None, "--device"),
    shared_policy: str | None = typer.Option(None, "--shared-policy"),
    selected_asin: list[str] = typer.Option([], "--selected-asin"),
    dry_run: bool = typer.Option(True, "--dry-run/--no-dry-run"),
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    payload = _attach_payload(set_id, asset_id, type, module_id, device, shared_policy, selected_asin)
    if dry_run:
        run(lambda: emit(_client().post("/operations/preview", json_body={"operation": "asset_set.attach", "payload": payload})))
    else:
        run(lambda: preview_and_commit("asset_set.attach", payload, confirm=confirm))


@asset_sets_app.command("replace")
def sets_replace(
    set_id: str = typer.Option(..., "--set-id"),
    item_id: str = typer.Option(..., "--item-id"),
    asset_id: str = typer.Option(..., "--asset-id"),
    shared_policy: str | None = typer.Option(None, "--shared-policy"),
    selected_asin: list[str] = typer.Option([], "--selected-asin"),
    dry_run: bool = typer.Option(True, "--dry-run/--no-dry-run"),
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    payload: dict[str, Any] = {"set_id": set_id, "item_id": item_id, "new_asset_id": asset_id}
    if shared_policy:
        payload["shared_policy"] = shared_policy
    if selected_asin:
        payload["selected_asins"] = selected_asin
    if dry_run:
        run(lambda: emit(_client().post("/operations/preview", json_body={"operation": "asset_set.replace", "payload": payload})))
    else:
        run(lambda: preview_and_commit("asset_set.replace", payload, confirm=confirm))


@asset_sets_app.command("reorder")
def sets_reorder(
    set_id: str = typer.Option(..., "--set-id"),
    item_type: str | None = typer.Option(None, "--type"),
    ordered_item_id: list[str] = typer.Option([], "--ordered-item-id"),
    ordered_module_id: list[str] = typer.Option([], "--ordered-module-id"),
    shared_policy: str | None = typer.Option(None, "--shared-policy"),
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    payload: dict[str, Any] = {"set_id": set_id}
    if item_type:
        payload["type"] = item_type
    if ordered_item_id:
        payload["ordered_item_ids"] = ordered_item_id
    if ordered_module_id:
        payload["ordered_module_ids"] = ordered_module_id
    if shared_policy:
        payload["shared_policy"] = shared_policy
    run(lambda: preview_and_commit("asset_set.reorder", payload, confirm=confirm))


# ---------------------------------------------------------------- ASIN


@asin_app.command("assign")
def asin_assign(
    set_id: str = typer.Option(..., "--set-id"),
    asin: list[str] = typer.Option(..., "--asin"),
    dry_run: bool = typer.Option(True, "--dry-run/--no-dry-run"),
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    payload = {"set_id": set_id, "asins": asin}
    if dry_run:
        run(lambda: emit(_client().post("/operations/preview", json_body={"operation": "asin.assign", "payload": payload})))
    else:
        run(lambda: preview_and_commit("asin.assign", payload, confirm=confirm))


@asin_app.command("unassign")
def asin_unassign(
    set_id: str = typer.Option(..., "--set-id"),
    asin: list[str] = typer.Option(..., "--asin"),
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    run(lambda: preview_and_commit("asin.unassign", {"set_id": set_id, "asins": asin}, confirm=confirm))


@asin_app.command("transfer")
def asin_transfer(
    source_set_id: str = typer.Option(..., "--source-set-id"),
    target_set_id: str = typer.Option(..., "--target-set-id"),
    asin: list[str] = typer.Option(..., "--asin"),
    dry_run: bool = typer.Option(True, "--dry-run/--no-dry-run"),
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    payload = {"source_set_id": source_set_id, "target_set_id": target_set_id, "asins": asin}
    if dry_run:
        run(lambda: emit(_client().post("/operations/preview", json_body={"operation": "asin.transfer", "payload": payload})))
    else:
        run(lambda: preview_and_commit("asin.transfer", payload, confirm=confirm))


# ---------------------------------------------------------------- 标签


@tags_app.command("list")
def tags_list(q: str | None = typer.Option(None, "--q")) -> None:
    run(lambda: emit(_client().get("/tags", params={"q": q} if q else None)))


@tags_app.command("create")
def tags_create(name: str = typer.Option(..., "--name"), color: str | None = typer.Option(None, "--color")) -> None:
    run(lambda: emit(_client().post("/tags", json_body={"name": name, "color": color})))


def _resolve_tag_ids(client: ApiClient, names: list[str]) -> list[str]:
    known = client.get("/tags")
    by_name = {item["name"]: item["id"] for item in known["items"]}
    ids = []
    for name in names:
        if name not in by_name:
            raise CliError(f"标签不存在：{name}（可先 tags create）", 2)
        ids.append(by_name[name])
    return ids


@tags_app.command("add")
def tags_add(
    asset_id: list[str] = typer.Option([], "--asset-id"),
    asset_ids_file: Path | None = typer.Option(None, "--asset-ids-file", exists=True, dir_okay=False),
    tag: list[str] = typer.Option(..., "--tag"),
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    def _run() -> None:
        client = _client()
        ids = list(asset_id)
        if asset_ids_file is not None:
            raw = json.loads(asset_ids_file.read_text(encoding="utf-8"))
            ids.extend(raw if isinstance(raw, list) else raw.get("asset_ids", []))
        if not ids:
            raise CliError("需要 --asset-id 或 --asset-ids-file", 2)
        tag_ids = _resolve_tag_ids(client, tag)
        preview_and_commit("tags.add", {"asset_ids": ids, "tag_ids": tag_ids}, confirm=confirm)

    run(_run)


@tags_app.command("remove")
def tags_remove(
    asset_id: list[str] = typer.Option([], "--asset-id"),
    asset_ids_file: Path | None = typer.Option(None, "--asset-ids-file", exists=True, dir_okay=False),
    tag: list[str] = typer.Option(..., "--tag"),
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    def _run() -> None:
        client = _client()
        ids = list(asset_id)
        if asset_ids_file is not None:
            raw = json.loads(asset_ids_file.read_text(encoding="utf-8"))
            ids.extend(raw if isinstance(raw, list) else raw.get("asset_ids", []))
        if not ids:
            raise CliError("需要 --asset-id 或 --asset-ids-file", 2)
        tag_ids = _resolve_tag_ids(client, tag)
        preview_and_commit("tags.remove", {"asset_ids": ids, "tag_ids": tag_ids}, confirm=confirm)

    run(_run)


# ---------------------------------------------------------------- operations


@operations_app.command("commit")
def operations_commit(plan_id: str = typer.Option(..., "--plan-id"), confirm: bool = typer.Option(False, "--confirm")) -> None:
    def _run() -> None:
        if not confirm:
            raise CliError("提交需要 --confirm", 4)
        result = _client().post(f"/operations/{plan_id}/commit", json_body={"confirm": True})
        emit(result)

    run(_run)


@operations_app.command("preview")
def operations_preview(
    operation: str = typer.Option(..., "--operation"),
    payload: str = typer.Option("{}", "--payload", help="JSON payload"),
) -> None:
    run(lambda: emit(_client().post("/operations/preview", json_body={"operation": operation, "payload": json.loads(payload)})))


# ---------------------------------------------------------------- 导出 / 任务


@exports_app.command("create")
def exports_create(
    set_id: list[str] = typer.Option([], "--set-id"),
    asin: str | None = typer.Option(None, "--asin"),
    dry_run: bool = typer.Option(True, "--dry-run/--no-dry-run"),
    wait: bool = typer.Option(False, "--wait"),
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    payload: dict[str, Any] = {"set_ids": set_id}
    if asin:
        payload["asin"] = asin

    def _run() -> None:
        client = _client()
        plan = client.post("/exports/preview", json_body=payload)
        note(f"导出预演：can_apply={plan.get('can_apply')} files={plan.get('changes')}")
        if dry_run:
            emit(plan)
            return
        if not confirm:
            raise CliError("提交导出需要 --confirm", 4)
        job = client.post("/exports", json_body={"plan_id": plan["plan_id"], "format": "zip"})
        if wait and job.get("id"):
            job = _poll_job(client, job["id"])
        emit(job, human=f"导出任务：{job.get('id')} 状态 {job.get('status')}")

    run(_run)


@exports_app.command("ap-stitch")
def exports_ap_stitch(
    set_id: str = typer.Option(..., "--set-id"),
    device: str = typer.Option(..., "--device"),
    wait: bool = typer.Option(False, "--wait"),
) -> None:
    def _run() -> None:
        client = _client()
        job = client.post("/exports/ap-stitch", json_body={"set_id": set_id, "device": device})
        if wait and job.get("id"):
            job = _poll_job(client, job["id"])
        emit(job)

    run(_run)


def _poll_job(client: ApiClient, job_id: str, timeout: float = 300.0) -> dict[str, Any]:
    """等待任务终态；中间进度只写 stderr，最终由调用方统一 emit。"""
    deadline = time.time() + timeout
    last_status = ""
    while time.time() < deadline:
        data = client.get(f"/jobs/{job_id}")
        if data["status"] != last_status:
            note(f"任务 {job_id} 状态：{data['status']}")
            last_status = data["status"]
        if data["status"] in {"succeeded", "failed", "partial", "cancelled", "interrupted"}:
            if data["status"] in {"failed", "interrupted"}:
                raise CliError(f"任务失败：{data.get('error_code')}", 5, data)
            if data["status"] == "partial":
                raise CliError("任务部分失败", 6, data)
            return data
        time.sleep(1.0)
    raise CliError(f"等待任务超时：{job_id}", 5)


@jobs_app.command("get")
def jobs_get(job_id: str = typer.Option(..., "--id")) -> None:
    run(lambda: emit(_client().get(f"/jobs/{job_id}")))


@jobs_app.command("list")
def jobs_list(
    kind: str | None = typer.Option(None, "--kind"),
    status: str | None = typer.Option(None, "--status"),
) -> None:
    run(lambda: emit(_client().get("/jobs", params={"kind": kind, "status": status})))


# ---------------------------------------------------------------- WPS 数据源


@sources_app.command("list")
def sources_list() -> None:
    run(lambda: emit(_client().get("/sources")))


@sources_app.command("test")
def sources_test(source_id: str = typer.Option(..., "--id")) -> None:
    run(lambda: emit(_client().post(f"/sources/{source_id}/test")))


@sources_app.command("sync")
def sources_sync(
    source_id: str = typer.Option(..., "--id"),
    mode: str = typer.Option("preview", "--mode"),
    dry_run: bool = typer.Option(True, "--dry-run/--no-dry-run"),
    wait: bool = typer.Option(False, "--wait"),
) -> None:
    def _run() -> None:
        client = _client()
        job = client.post(f"/sources/{source_id}/sync", json_body={"mode": "preview" if dry_run else mode})
        if wait and job.get("id"):
            job = _poll_job(client, job["id"], timeout=600)
        emit(job, human=f"同步任务：{job.get('id')} 状态 {job.get('status')}")

    run(_run)


# ---------------------------------------------------------------- 设置 / 备份 / 恢复


@settings_app.command("get")
def settings_get() -> None:
    run(lambda: emit(_client().get("/settings")))


@settings_app.command("patch")
def settings_patch(key: str = typer.Option(..., "--key"), value: str = typer.Option(..., "--value")) -> None:
    run(lambda: emit(_client().patch("/settings", json_body={"key": key, "value": json.loads(value)})))


@backup_app.command("create")
def backup_create(wait: bool = typer.Option(False, "--wait")) -> None:
    def _run() -> None:
        client = _client()
        job = client.post("/maintenance/backup")
        if wait and job.get("id"):
            job = _poll_job(client, job["id"], timeout=600)
            emit(job.get("result") or job, human=f"备份完成：{(job.get('result') or {}).get('backup_id')}")
        else:
            emit(job)

    run(_run)


@restore_app.command("preview")
def restore_preview(backup: Path = typer.Option(..., "--backup", exists=True)) -> None:
    """校验备份包（管理员操作；恢复必须在服务停止时执行）。"""

    def _run() -> None:
        settings = Settings()
        from backend.app.domain.maintenance.service import preview_restore

        data = preview_restore(settings, str(backup))
        emit(data, human=f"恢复计划 {data['plan_id']}：{data['counts']}，文件 {data['files_total']}")

    run(_run)


@restore_app.command("apply")
def restore_apply(
    plan_id: str = typer.Option(..., "--plan-id"),
    confirm: bool = typer.Option(False, "--confirm"),
) -> None:
    """执行恢复（需服务已停止；先自动备份现库，失败回退）。"""

    def _run() -> None:
        if not confirm:
            raise CliError("恢复需要 --confirm", 4)
        settings = Settings()
        from backend.app.domain.maintenance.service import apply_restore

        try:
            data = apply_restore(settings, plan_id)
        except RuntimeError as exc:
            raise CliError(f"恢复被拒绝：{exc}", 4) from exc
        emit(data, human=f"恢复完成：{data['restored_files']} 个原图；安全备份 {data['safety_backup']}")

    run(_run)


@app.command()
def version() -> None:
    typer.echo("ecom-assets assetctl 0.1.0")


def cli() -> None:
    """真实命令行入口：允许 --json 出现在任意位置（如 `assetctl doctor --json`）。"""
    argv: list[str] = []
    json_flag = False
    for arg in sys.argv[1:]:
        if arg == "--json":
            json_flag = True
            continue
        argv.append(arg)
    if json_flag:
        STATE["json"] = True
    sys.argv = [sys.argv[0], *argv]
    app()


if __name__ == "__main__":  # pragma: no cover
    cli()

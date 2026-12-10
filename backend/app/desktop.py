"""桌面应用入口：内置 WebView2 窗口 + 本地服务，单进程、单实例、关窗即退出。

与 ``assetctl serve`` 的区别：
- 服务跑在本进程的后台线程里，窗口关闭时服务随之停止（不需要单独的“停止”快捷方式）；
- 窗口直接加载带一次性 nonce 的地址，用户无需复制 token、也无需打开外部浏览器；
- 第二次双击图标时若已有实例在跑，则把已有窗口提到前台，不再启动第二个服务。

打包后由 PyInstaller 生成的 exe 直接调用 :func:`main`。
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

APP_TITLE = "电商素材管理"
WINDOW_WIDTH = 1440
WINDOW_HEIGHT = 900
MIN_WIDTH = 1024
MIN_HEIGHT = 700

logger = logging.getLogger("ecom.desktop")

_SELFTEST = False


# --------------------------------------------------------------------- 资源定位


def resource_root() -> Path:
    """返回打包内资源根目录（冻结时为 _MEIPASS，源码运行为仓库根）。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parents[2]


def _icon_path() -> Path | None:
    candidate = resource_root() / "assets" / "app.ico"
    return candidate if candidate.exists() else None


# --------------------------------------------------------------------- Windows UI


def _show_message(text: str, title: str = APP_TITLE) -> None:
    """无依赖的系统消息框（打包后没有控制台，异常需要可见反馈）。"""
    logger.warning("用户提示: %s", text.replace("\n", " "))
    if _SELFTEST:
        # 自检/自动化场景不能弹阻塞式对话框，否则进程会一直挂着
        return
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception:
        pass


def _focus_existing_window() -> bool:
    """把已运行实例的窗口提到前台；找不到返回 False。"""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, APP_TITLE)
        if not hwnd:
            return False
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


# ------------------------------------------------------------------- 服务健康检查


def _health_ok(port: int, timeout: float = 1.5) -> bool:
    url = f"http://127.0.0.1:{port}/health"
    # 显式禁用代理：本地 loopback 不该走 HTTP_PROXY；设了代理且 NO_PROXY 配错的机器
    # 会在启动阶段把健康检查送进代理，误判成「服务没起来」。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            body = resp.read(4096).decode("utf-8", "replace")
        return resp.status == 200 and '"auth"' in body
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _wait_health(port: int, timeout: float = 40.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _health_ok(port):
            return True
        time.sleep(0.25)
    return False


# ------------------------------------------------------------------------- 主流程


def _configure_logging(settings: Any) -> None:
    try:
        logs_dir = settings.logs_dir
        logs_dir.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(logs_dir / "desktop.log", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        root.addHandler(handler)
    except Exception:
        pass


def _ensure_std_streams() -> None:
    """窗口版 exe 没有控制台，sys.stdout/stderr 为 None。

    很多库（uvicorn 的日志配置、alembic、logging 的 StreamHandler）会直接调用
    ``sys.stderr.isatty()``，None 会抛 AttributeError 并让服务起不来。
    这里挂一个到 devnull 的替代流，保证它们的行为正常。
    """
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        null_stream = open(os.devnull, "w", encoding="utf-8", errors="replace")
    except OSError:
        return
    if sys.stdout is None:
        sys.stdout = null_stream
    if sys.stderr is None:
        sys.stderr = null_stream


def _start_server(app: Any, host: str, port: int) -> tuple[Any, threading.Thread]:
    import uvicorn

    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        workers=1,
        log_level="info",
        access_log=False,
        # 日志统一由 desktop.log 的 FileHandler 接管；不让 uvicorn 重配 logging
        # （它默认会用 sys.stderr 配 StreamHandler，在无控制台时直接抛错）
        log_config=None,
    )
    server = uvicorn.Server(config)
    # 服务在后台线程运行，信号处理器只能在主线程安装
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    thread = threading.Thread(target=server.run, name="ecom-uvicorn", daemon=False)
    thread.start()
    return server, thread


def main(argv: list[str] | None = None) -> int:
    global _SELFTEST
    argv = list(sys.argv[1:] if argv is None else argv)
    selftest_seconds = _selftest_seconds(argv)
    _SELFTEST = selftest_seconds is not None
    deep_link_nonce = _flag_value(argv, "--nonce")

    _ensure_std_streams()

    from backend.app.auth import issue_launch
    from backend.app.config import Settings
    from backend.app.instance import InstanceLock
    from backend.app.main import create_app

    settings = Settings()
    _configure_logging(settings)

    if _health_ok(settings.port):
        logger.info("已有实例在 %s 运行", settings.port)
        if not _focus_existing_window():
            _show_message("应用已在运行中（可能被最小化），请在任务栏中切换过去。")
        return 0

    settings.ensure_dirs()
    settings.ensure_no_shared_network_path()

    lock = InstanceLock(settings.root / "app.lock")
    try:
        lock.acquire()
    except RuntimeError as exc:
        logger.warning("单实例锁被占用：%s", exc)
        if not _focus_existing_window():
            _show_message(f"已有另一个实例正在使用该数据目录。\n\n{exc}")
        return 0

    server: Any = None
    thread: threading.Thread | None = None
    try:
        from backend.app.db.migrate import run_migrations

        run_migrations(settings.db_path)
        app = create_app(settings, migrate=False)
        app.state.auth.owner_token()  # 首次运行初始化 owner token（OS keyring）

        server, thread = _start_server(app, settings.host, settings.port)
        if not _wait_health(settings.port):
            logger.error("服务未在超时内就绪")
            _show_message(
                f"本地服务启动失败。\n\n数据目录：{settings.root}\n日志：{settings.logs_dir / 'desktop.log'}"
            )
            return 1

        url = deep_link_nonce or issue_launch(app.state)["url"]
        logger.info("服务就绪，打开窗口 %s", url.split("#")[0])
        return _run_window(url, app, selftest_seconds)
    except Exception as exc:
        logger.exception("桌面启动失败")
        _show_message(f"应用启动失败：\n{exc}\n\n日志：{settings.logs_dir / 'desktop.log'}")
        return 1
    finally:
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(timeout=10)
        lock.release()


def _run_window(url: str, app: Any, selftest_seconds: float | None) -> int:
    import webview

    window = webview.create_window(
        APP_TITLE,
        url=url,
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        min_size=(MIN_WIDTH, MIN_HEIGHT),
        text_select=True,
    )

    icon = _icon_path()
    if icon is not None:
        try:
            # pywebview 在 Windows 上接受 .ico 作为窗口图标
            window.icon = str(icon)  # type: ignore[attr-defined]
        except Exception:
            pass

    outcome: dict[str, Any] = {"ok": None}
    if selftest_seconds:
        _schedule_selftest(window, app, selftest_seconds, outcome)

    try:
        webview.start(gui="edgechromium", debug=False)
    except TypeError:
        # 某些版本不接受 gui 关键字
        webview.start()
    logger.info("窗口已关闭，服务停止")

    if selftest_seconds and outcome.get("ok") is not True:
        logger.error("自检未通过：%s", outcome.get("detail"))
        return 1
    return 0


def _schedule_selftest(window: Any, app: Any, seconds: float, outcome: dict[str, Any]) -> None:
    """打包自检：等界面加载后确认真的渲染出应用界面，然后关闭窗口。

    仅能打开窗口还不够——服务没起来时窗口也会显示（只是白屏），
    所以必须检查页面里出现了应用自己的文案。
    """

    def probe() -> None:
        time.sleep(seconds)
        try:
            title = window.evaluate_js("document.title")
            text = window.evaluate_js("document.body.innerText.slice(0, 400)") or ""
            marker = "素材"
            ok = marker in text and "工作台" in text
            outcome["ok"] = ok
            outcome["detail"] = f"title={title!r} marker_found={ok}"
            logger.info("selftest ok=%s title=%s", ok, title)
            logger.info("selftest text=%s", text.replace("\n", " | "))
            _emit(f"SELFTEST_TITLE={title}")
            _emit(f"SELFTEST_TEXT={text!r}")
        except Exception as exc:
            outcome["ok"] = False
            outcome["detail"] = str(exc)
            logger.exception("selftest probe failed")
            _emit(f"SELFTEST_ERROR={exc}")
        finally:
            try:
                window.destroy()
            except Exception:
                pass

    threading.Thread(target=probe, daemon=True).start()


def _emit(line: str) -> None:
    """自检输出：无控制台（打包版）或编码不支持时也不能抛错。"""
    try:
        sys.stdout.write(line.encode("utf-8", "backslashreplace").decode("utf-8", "backslashreplace") + "\n")
        sys.stdout.flush()
    except Exception:
        pass


# ------------------------------------------------------------------------- 参数


def _selftest_seconds(argv: list[str]) -> float | None:
    raw = _flag_value(argv, "--selftest")
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return 3.0


def _flag_value(argv: list[str], flag: str) -> str | None:
    if flag in argv:
        index = argv.index(flag)
        if index + 1 < len(argv):
            return argv[index + 1]
    prefix = f"{flag}="
    for item in argv:
        if item.startswith(prefix):
            return item[len(prefix) :]
    return None


if __name__ == "__main__":
    sys.exit(main())

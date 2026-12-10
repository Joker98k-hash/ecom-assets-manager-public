# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包 spec：桌面版（onedir）。

用法（仓库根）：
    uv run pyinstaller packaging/ecom_assets.spec --noconfirm

产物：dist/EcomAssetsManager/EcomAssetsManager.exe
资源根（frozen 时 = _MEIPASS）需包含：frontend/dist、backend/migrations、
alembic.ini、schema.sql、assets/app.ico —— 与 backend/app/db/migrate.py 的
PROJECT_ROOT 约定一致。
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

import os

ROOT = Path(SPECPATH).resolve().parent  # noqa: F821 - SPECPATH 由 PyInstaller 注入
# 排障时设 ECOM_BUILD_CONSOLE=1 生成带控制台的版本，可直接看到 traceback
CONSOLE = os.environ.get("ECOM_BUILD_CONSOLE", "0") == "1"

datas = [
    (str(ROOT / "frontend" / "dist"), "frontend/dist"),
    (str(ROOT / "backend" / "migrations"), "backend/migrations"),
    (str(ROOT / "alembic.ini"), "."),
    (str(ROOT / "schema.sql"), "."),
    (str(ROOT / "assets" / "app.ico"), "assets"),
]

binaries = []
hiddenimports = [
    # uvicorn 通过字符串动态导入
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    # 数据库与迁移
    "sqlalchemy.dialects.sqlite",
    "alembic",
    "mako",
    # 凭证存储
    "keyring.backends.Windows",
    "keyring.backends.fail",
    # 桌面窗口
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
]

for _pkg in ("webview", "pythonnet", "clr_loader"):
    _datas, _binaries, _hidden = collect_all(_pkg)
    datas += _datas
    binaries += _binaries
    hiddenimports += _hidden

# Alembic 迁移脚本是运行时按文件路径动态加载的（importlib），静态分析看不到它们
# 内部的 import（例如 versions/0001_initial.py 里的 backend.app.db.ddl），
# 因此把整个 backend 包显式收集进来，否则打包版会在建库时 ModuleNotFoundError。
hiddenimports += collect_submodules("backend")

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "entry_desktop.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "pytest",
        "_pytest",
        "ruff",
        "pydoc_data",
        "matplotlib",
        "numpy",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="EcomAssetsManager",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=CONSOLE,
    icon=str(ROOT / "assets" / "app.ico"),
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="EcomAssetsManager",
)

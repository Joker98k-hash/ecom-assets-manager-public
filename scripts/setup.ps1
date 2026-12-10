<#
  新电脑一次性初始化：安装依赖、构建前端、创建桌面快捷方式。
  用法（项目根）：
    powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
    可选：-SkipShortcut  -DataDir "D:\data\ecom-assets"
#>
param(
    [switch]$SkipShortcut,
    [string]$DataDir = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Require-Command([string]$name, [string]$hint) {
    if (-not (Get-Command $name -ErrorAction SilentlyContinue)) {
        throw "缺少命令 $name。$hint"
    }
}

Require-Command "git" "请先安装 Git for Windows。"
Require-Command "uv" "请先安装 uv（https://docs.astral.sh/uv/）。"
Require-Command "npm" "请先安装 Node.js 22+（含 npm）。"

Write-Host "[1/4] 安装 Python 依赖（uv sync --locked）…" -ForegroundColor Cyan
& uv sync --locked --group dev
if ($LASTEXITCODE -ne 0) { throw "uv sync 失败" }

Write-Host "[2/4] 安装并构建前端（npm ci / npm run build）…" -ForegroundColor Cyan
Push-Location (Join-Path $root "frontend")
try {
    & npm ci
    if ($LASTEXITCODE -ne 0) { throw "npm ci 失败" }
    & npm run build
    if ($LASTEXITCODE -ne 0) { throw "npm run build 失败" }
} finally {
    Pop-Location
}

Write-Host "[3/4] 环境自检（assetctl doctor）…" -ForegroundColor Cyan
if ($DataDir -ne "") {
    $env:ECOM_DATA_DIR = $DataDir
    New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
}
& (Join-Path $root ".venv\Scripts\assetctl.exe") doctor
$doctorCode = $LASTEXITCODE
if ($doctorCode -ne 0) {
    Write-Host "提示：doctor 未全部通过（可能只是尚未首次启动初始化 token）。首次启动后会自动创建。" -ForegroundColor Yellow
}

if (-not $SkipShortcut) {
    Write-Host "[4/4] 创建桌面快捷方式…" -ForegroundColor Cyan
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "scripts\install_shortcut.ps1")
} else {
    Write-Host "[4/4] 已跳过桌面快捷方式（-SkipShortcut）" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "初始化完成。双击桌面「电商素材管理」即可启动。" -ForegroundColor Green
Write-Host "业务数据目录：$(if ($DataDir -ne '') { $DataDir } else { '%LOCALAPPDATA%\EcomAssetManager\data' })" -ForegroundColor DarkGray
Write-Host "换机迁移数据：旧机 assetctl backup create --wait --json，把 backups 目录复制到新机后用 assetctl restore preview/apply。" -ForegroundColor DarkGray

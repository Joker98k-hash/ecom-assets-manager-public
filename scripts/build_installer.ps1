<#
.SYNOPSIS
  一条命令产出 Windows 安装包：前端构建 → PyInstaller 打包 → Inno Setup 编译。

.DESCRIPTION
  版本号唯一来源是 pyproject.toml 的 version 字段，传给安装包，避免多处不一致。
  产物：dist\installer\EcomAssetsManager-Setup-<version>.exe

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\scripts\build_installer.ps1
  powershell -ExecutionPolicy Bypass -File .\scripts\build_installer.ps1 -SkipFrontend
#>
param(
    [switch]$SkipFrontend,
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Step([string]$text) { Write-Host "`n=== $text ===" -ForegroundColor Cyan }

if ($Version -eq "") {
    $match = Select-String -LiteralPath (Join-Path $root "pyproject.toml") -Pattern '^version = "(.+)"$'
    if (-not $match) { throw "无法从 pyproject.toml 读取版本号" }
    $Version = $match.Matches[0].Groups[1].Value
}
Write-Host "版本：$Version" -ForegroundColor Green

# ---- 0. WebView2 引导程序（只在目标机器缺少运行时时才会被执行）
Step "[0/3] 准备 WebView2 运行时引导程序"
$runtimeDir = Join-Path $root "packaging\runtime"
$bootstrapper = Join-Path $runtimeDir "MicrosoftEdgeWebView2Setup.exe"
if (Test-Path $bootstrapper) {
    Write-Host "已存在，跳过下载"
} else {
    New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null
    try {
        Invoke-WebRequest -Uri "https://go.microsoft.com/fwlink/p/?LinkId=2124703" -OutFile $bootstrapper -TimeoutSec 120 -UseBasicParsing
        Write-Host ("已下载（{0:N1} MB）" -f ((Get-Item $bootstrapper).Length / 1MB))
    } catch {
        Write-Warning "下载失败：安装包仍可生成，但缺少 WebView2 的机器需按提示手动安装。"
    }
}

# ---- 1. 前端构建
if (-not $SkipFrontend) {
    Step "[1/3] 构建前端（npm ci + npm run build）"
    Push-Location (Join-Path $root "frontend")
    try {
        if (-not (Test-Path "node_modules")) {
            & npm ci
            if ($LASTEXITCODE -ne 0) { throw "npm ci 失败" }
        }
        & npm run build
        if ($LASTEXITCODE -ne 0) { throw "npm run build 失败" }
    } finally { Pop-Location }
} else {
    Write-Host "`n[1/3] 跳过前端构建（-SkipFrontend）" -ForegroundColor Yellow
}

if (-not (Test-Path (Join-Path $root "frontend\dist\index.html"))) {
    throw "缺少 frontend\dist\index.html：请先构建前端，或去掉 -SkipFrontend"
}

# ---- 2. PyInstaller
Step "[2/3] 打包桌面程序（PyInstaller）"
& uv run --group package --group desktop pyinstaller packaging\ecom_assets.spec --noconfirm --distpath dist --workpath build
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败" }
$exe = Join-Path $root "dist\EcomAssetsManager\EcomAssetsManager.exe"
if (-not (Test-Path $exe)) { throw "未生成 $exe" }
Write-Host ("程序体积：{0:N1} MB" -f ((Get-ChildItem (Split-Path $exe) -Recurse -File | Measure-Object -Property Length -Sum).Sum / 1MB))

# ---- 3. Inno Setup
Step "[3/3] 生成安装包（Inno Setup）"
$isccCandidates = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Inno Setup 6\ISCC.exe"
)
$iscc = $isccCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $iscc) {
    throw "找不到 ISCC.exe。请先安装 Inno Setup 6：winget install JRSoftware.InnoSetup"
}

& $iscc "/DAppVersion=$Version" (Join-Path $root "packaging\installer.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup 编译失败" }

$setup = Join-Path $root "dist\installer\EcomAssetsManager-Setup-$Version.exe"
if (-not (Test-Path $setup)) { throw "未生成安装包：$setup" }

Write-Host "`n完成：" -ForegroundColor Green
Write-Host ("  {0}  ({1:N1} MB)" -f $setup, ((Get-Item $setup).Length / 1MB)) -ForegroundColor Green

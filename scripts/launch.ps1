<#
  桌面快捷方式启动器：确保本地服务在运行，然后用一次性 nonce 打开已登录浏览器。
  由「电商素材管理」桌面快捷方式通过 scripts\launch.vbs 隐藏调用，也可手动执行：
    powershell -ExecutionPolicy Bypass -File .\scripts\launch.ps1 [-NoBrowser]
#>
param(
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$port = if ($env:ECOM_PORT) { [int]$env:ECOM_PORT } else { 8765 }
$env:ECOM_PORT = "$port"
$baseUrl = "http://127.0.0.1:$port"
$logDir = Join-Path $env:LOCALAPPDATA "EcomAssetManager\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir ("launch-{0:yyyyMMdd}.log" -f (Get-Date))

function Write-LauncherLog([string]$message) {
    try {
        Add-Content -Path $logFile -Value ("[{0:yyyy-MM-dd HH:mm:ss}] {1}" -f (Get-Date), $message) -Encoding UTF8
    } catch {
        # 日志失败不影响主流程
    }
}

function Show-Message([string]$text, [string]$title) {
    try {
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show($text, $title) | Out-Null
    } catch {
        # 无图形环境时仅写日志
    }
}

# 优先使用项目内已安装的 CLI，避免依赖 PATH 中的 uv
$assetctl = Join-Path $root ".venv\Scripts\assetctl.exe"
$useUv = -not (Test-Path $assetctl)
if ($useUv) {
    $uv = (Get-Command uv -ErrorAction SilentlyContinue)
    if (-not $uv) {
        $msg = "找不到 .venv\Scripts\assetctl.exe 或 uv。请先在项目目录执行：`nuv sync --locked --group dev"
        Show-Message $msg "电商素材管理 - 启动失败"
        Write-LauncherLog "assetctl/uv not found"
        exit 1
    }
}

function Test-Health {
    try {
        $response = Invoke-WebRequest -Uri "$baseUrl/api/v1/health" -TimeoutSec 2 -UseBasicParsing
        return ($response.StatusCode -eq 200 -and $response.Content -match '"ok"\s*:\s*true')
    } catch {
        return $false
    }
}

Write-LauncherLog "launcher start (port=$port, useUv=$useUv)"

if (-not (Test-Health)) {
    Write-LauncherLog "server not running; starting hidden serve"
    $outLog = Join-Path $logDir "serve.out.log"
    $errLog = Join-Path $logDir "serve.err.log"
    if ($useUv) {
        Start-Process -FilePath "uv" -ArgumentList @("run", "--no-sync", "assetctl", "serve", "--port", "$port") `
            -WorkingDirectory $root -WindowStyle Hidden `
            -RedirectStandardOutput $outLog -RedirectStandardError $errLog | Out-Null
    } else {
        Start-Process -FilePath $assetctl -ArgumentList @("serve", "--port", "$port") `
            -WorkingDirectory $root -WindowStyle Hidden `
            -RedirectStandardOutput $outLog -RedirectStandardError $errLog | Out-Null
    }
    $started = $false
    for ($i = 0; $i -lt 120; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-Health) { $started = $true; break }
    }
    if (-not $started) {
        Write-LauncherLog "server failed to become healthy in 60s; see $errLog"
        Show-Message ("本地服务启动失败（端口 $port 可能被占用）。`n`n日志：`n$errLog`n$logFile") "电商素材管理 - 启动失败"
        exit 1
    }
    Write-LauncherLog "server healthy"
} else {
    Write-LauncherLog "server already running"
}

if (-not $NoBrowser) {
    Write-LauncherLog "opening authenticated browser session"
    try {
        # 不把含一次性 nonce 的 URL 写入日志
        if ($useUv) {
            & uv run --no-sync assetctl open 2>&1 | Out-Null
        } else {
            & $assetctl open 2>&1 | Out-Null
        }
        Write-LauncherLog "browser open requested"
    } catch {
        Write-LauncherLog ("open failed: " + $_.Exception.Message)
    }
}

Write-LauncherLog "launcher done"
exit 0

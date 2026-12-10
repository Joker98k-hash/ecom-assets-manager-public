<#
  本地启动脚本（Windows PowerShell）。
  用法：
    .\scripts\start.ps1                # 使用 %LOCALAPPDATA%\EcomAssetManager\data
    .\scripts\start.ps1 -DataDir .\.dev-data -Port 8765 -Open
#>
param(
    [string]$DataDir = "",
    [int]$Port = 8765,
    [switch]$Open
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if ($DataDir -ne "") {
    $env:ECOM_DATA_DIR = (Resolve-Path $DataDir -ErrorAction SilentlyContinue)
    if (-not $env:ECOM_DATA_DIR) { $env:ECOM_DATA_DIR = $DataDir }
}

Write-Host "启动电商素材管理服务…" -ForegroundColor Cyan
if ($Open) {
    Start-Job -ScriptBlock {
        param($p)
        Start-Sleep -Seconds 6
        Set-Location $using:root
        & uv run assetctl open
    } -ArgumentList $Port | Out-Null
}

& uv run assetctl serve --port $Port

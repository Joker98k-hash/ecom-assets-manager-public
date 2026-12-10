<#
  在桌面创建「电商素材管理」启动/停止快捷方式（图标 assets\app.ico）。
  项目目录移动后重新运行本脚本即可更新路径。
  用法：
    powershell -ExecutionPolicy Bypass -File .\scripts\install_shortcut.ps1
    powershell -ExecutionPolicy Bypass -File .\scripts\install_shortcut.ps1 -NoStopShortcut
    powershell -ExecutionPolicy Bypass -File .\scripts\install_shortcut.ps1 -StartMenu
#>
param(
    [switch]$NoStopShortcut,
    [switch]$StartMenu
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$icon = Join-Path $root "assets\app.ico"
$wscript = Join-Path $env:SystemRoot "System32\wscript.exe"

if (-not (Test-Path $icon)) {
    Write-Host "缺少图标 $icon，正在生成…"
    & (Join-Path $root ".venv\Scripts\python.exe") (Join-Path $root "scripts\make_icon.py")
}
if (-not (Test-Path $wscript)) {
    throw "找不到 wscript.exe：$wscript"
}

function New-AppShortcut {
    param(
        [string]$Directory,
        [string]$Name,
        [string]$ScriptFile,
        [string]$Description
    )
    New-Item -ItemType Directory -Force -Path $Directory | Out-Null
    $path = Join-Path $Directory ($Name + ".lnk")
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($path)
    $shortcut.TargetPath = $wscript
    $shortcut.Arguments = '"' + (Join-Path $root ("scripts\" + $ScriptFile)) + '"'
    $shortcut.WorkingDirectory = $root
    $shortcut.IconLocation = "$icon,0"
    $shortcut.Description = $Description
    $shortcut.WindowStyle = 7
    $shortcut.Save()
    return $path
}

$desktop = [Environment]::GetFolderPath('Desktop')
$created = @()
$created += New-AppShortcut -Directory $desktop -Name "电商素材管理" -ScriptFile "launch.vbs" `
    -Description "启动本地服务并自动打开已登录的浏览器界面"
if (-not $NoStopShortcut) {
    $created += New-AppShortcut -Directory $desktop -Name "电商素材管理 - 停止" -ScriptFile "stop.vbs" `
        -Description "停止电商素材管理本地服务"
}

if ($StartMenu) {
    $programs = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
    $created += New-AppShortcut -Directory (Join-Path $programs "电商素材管理") -Name "电商素材管理" -ScriptFile "launch.vbs" `
        -Description "启动本地服务并打开浏览器"
    $created += New-AppShortcut -Directory (Join-Path $programs "电商素材管理") -Name "停止服务" -ScriptFile "stop.vbs" `
        -Description "停止本地服务"
}

Write-Host ""
Write-Host "已创建快捷方式：" -ForegroundColor Green
foreach ($path in $created) {
    $item = Get-Item $path
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($path)
    Write-Host ("  {0}" -f $path)
    Write-Host ("    目标: {0} {1}" -f $shortcut.TargetPath, $shortcut.Arguments) -ForegroundColor DarkGray
}
Write-Host ""
Write-Host "双击桌面「电商素材管理」即可启动；「电商素材管理 - 停止」用于停止后台服务。" -ForegroundColor Cyan

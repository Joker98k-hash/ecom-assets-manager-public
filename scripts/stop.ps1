<#
  停止本地服务（供桌面「停止」快捷方式隐藏调用）：通过单实例锁停止服务进程。
#>
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$assetctl = Join-Path $root ".venv\Scripts\assetctl.exe"
if (-not (Test-Path $assetctl)) {
    $assetctl = "uv"
}
if ($assetctl -eq "uv") {
    & uv run --no-sync assetctl stop
} else {
    & $assetctl stop
}
$code = $LASTEXITCODE
try {
    Add-Type -AssemblyName System.Windows.Forms
    if ($code -eq 0) {
        [System.Windows.Forms.MessageBox]::Show("本地服务已停止。", "电商素材管理") | Out-Null
    } else {
        [System.Windows.Forms.MessageBox]::Show("没有检测到运行中的服务，或停止失败（退出码 $code）。", "电商素材管理") | Out-Null
    }
} catch {
    # 无图形环境时静默
}
exit $code

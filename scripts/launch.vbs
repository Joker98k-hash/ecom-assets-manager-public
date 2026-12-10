' 桌面快捷方式入口：无控制台窗口启动本地服务并打开浏览器。
' 由「电商素材管理」快捷方式调用，也可直接双击。
Option Explicit
Dim shell, fso, root, scriptPath, command
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
scriptPath = root & "\scripts\launch.ps1"
command = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & scriptPath & """"
shell.Run command, 0, False

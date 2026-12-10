; 电商素材管理 —— Windows 安装包（Inno Setup 6）
;
; 设计要点：
; - 按用户安装（不要求管理员权限），装到 %LOCALAPPDATA%\Programs，团队里非管理员也能装；
; - 桌面只有一个图标：双击即打开应用窗口，关窗即退出，没有单独的“停止”快捷方式；
; - 业务数据放在 %LOCALAPPDATA%\EcomAssetManager，卸载不删除，重装后数据还在；
; - 检查 WebView2 运行时（Windows 10 早期版本可能没有），缺失时自动安装随包附带的引导程序。
;
; 编译：ISCC.exe /DAppVersion=0.2.0 packaging\installer.iss
; 或直接运行 scripts\build_installer.ps1（会自动从 pyproject.toml 取版本号）

#ifndef AppVersion
  #define AppVersion "0.2.0"
#endif

#define AppName "电商素材管理"
#define AppExe "EcomAssetsManager.exe"
#define AppPublisher "Joker98k-hash"
#define AppId "{{6F1B9A2C-7C4E-4B3D-9A8F-2D5E1C0B7A46}"
#define SourceDir "..\dist\EcomAssetsManager"
#define WebView2Bootstrapper "runtime\MicrosoftEdgeWebView2Setup.exe"

[Setup]
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\EcomAssetsManager
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist\installer
OutputBaseFilename=EcomAssetsManager-Setup-{#AppVersion}
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
MinVersion=10.0
ArchitecturesAllowed=x64compatible
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes
DisableWelcomePage=no

[Languages]
Name: "chinese"; MessagesFile: "languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加快捷方式："; Flags: checkedonce

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#WebView2Bootstrapper}"; DestDir: "{tmp}"; DestName: "MicrosoftEdgeWebView2Setup.exe"; Flags: deleteafterinstall skipifsourcedoesntexist; Check: WebView2Missing

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "电商素材管理（本地运行，数据不出本机）"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "电商素材管理"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "立即启动 {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 只清理安装目录里由安装程序生成的残留；业务数据不在安装目录，故不会被删除
Type: filesandordirs; Name: "{app}"

[Code]
const
  WebView2Guid = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function ReadWebView2Version(Root: Integer; SubKey: String): String;
var
  Value: String;
begin
  Value := '';
  RegQueryStringValue(Root, SubKey + '\' + WebView2Guid, 'pv', Value);
  Result := Value;
end;

function WebView2Installed(): Boolean;
begin
  Result :=
    (ReadWebView2Version(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients') <> '') or
    (ReadWebView2Version(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients') <> '') or
    (ReadWebView2Version(HKCU, 'SOFTWARE\Microsoft\EdgeUpdate\Clients') <> '');
end;

function WebView2Missing(): Boolean;
begin
  Result := not WebView2Installed();
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
  Bootstrapper: String;
begin
  Result := '';
  if WebView2Installed() then
    exit;

  Bootstrapper := ExpandConstant('{tmp}\MicrosoftEdgeWebView2Setup.exe');
  if FileExists(Bootstrapper) then
  begin
    if MsgBox('本机缺少 Microsoft WebView2 运行时（应用显示界面需要它）。' + #13#10 +
              '现在自动安装（需要联网，约 2 分钟）？', mbConfirmation, MB_YESNO) = IDYES then
    begin
      if not Exec(Bootstrapper, '/silent /install', '', SW_SHOW, ewWaitUntilTerminated, ResultCode) then
        Result := '无法启动 WebView2 安装程序。';
      if (Result = '') and not WebView2Installed() then
        Result := 'WebView2 运行时安装未完成，请手动安装后重试。';
    end
    else
      Result := '应用需要 WebView2 运行时才能显示界面，请安装后重新运行本安装程序。';
  end
  else
  begin
    if MsgBox('本机缺少 Microsoft WebView2 运行时。' + #13#10 +
              '请先从 https://developer.microsoft.com/microsoft-edge/webview2/ 安装后重试。' + #13#10 + #13#10 +
              '仍要继续安装吗？', mbError, MB_YESNO) = IDNO then
      Result := '缺少 WebView2 运行时。';
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if not UninstallSilent then
      MsgBox('已卸载 {#AppName}。' + #13#10 + #13#10 +
             '业务数据（产品资料、原图、数据库）仍保留在：' + #13#10 +
             ExpandConstant('{localappdata}') + '\EcomAssetManager' + #13#10 + #13#10 +
             '如需彻底删除，请手动删除该目录。', mbInformation, MB_OK);
  end;
end;

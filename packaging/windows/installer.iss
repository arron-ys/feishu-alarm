#define Version "0.1.0"
[Setup]
AppId=FeishuAlarm
AppName=飞书闹钟
AppVersion={#Version}
AppVerName=飞书闹钟 {#Version}
AppPublisher=Feishu Alarm
DefaultDirName={localappdata}\Programs\FeishuAlarm
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000
UninstallDisplayIcon={app}\FeishuAlarm.exe
SetupIconFile=..\..\build\app.ico
OutputDir=..\..\release
OutputBaseFilename=Feishu-Alarm-{#Version}-preview-windows-x64-setup
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no
[Files]
Source: "..\..\dist\FeishuAlarm\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{userprograms}\飞书闹钟"; Filename: "{app}\FeishuAlarm.exe"
[Run]
Filename: "{app}\FeishuAlarm.exe"; Description: "打开飞书闹钟"; Flags: nowait postinstall skipifsilent
[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
  App: String;
begin
  Result := '';
  App := ExpandConstant('{app}\FeishuAlarm.exe');
  if FileExists(App) then
    if (not Exec(App, '--upgrade', '', SW_HIDE, ewWaitUntilTerminated, Code)) or (Code <> 0) then
      Result := '请等待当前任务结束并关闭飞书闹钟后重试。';
end;

function InitializeUninstall(): Boolean;
var
  Code: Integer;
  App: String;
begin
  App := ExpandConstant('{app}\FeishuAlarm.exe');
  Result := not FileExists(App) or (Exec(App, '--uninstall', '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0));
  if not Result then
    MsgBox('无法停止后台。请等待任务结束并关闭飞书闹钟后重试。', mbError, MB_OK);
end;

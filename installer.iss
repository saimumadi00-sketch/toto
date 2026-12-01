; Inno Setup script for Toboki.  Built by build.ps1.
#define AppName "Toboki"
#define AppVersion "1.0.0"

[Setup]
AppId={{6E2B1C7A-4F1D-4C8E-9A57-0D2F3B8E51A4}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Toboki
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist\installer
OutputBaseFilename=Toboki-Setup-{#AppVersion}
SetupIconFile=assets\toboki.ico
UninstallDisplayIcon={app}\Toboki.exe
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=force

[Tasks]
Name: "startup"; Description: "Start Toboki automatically when Windows starts"; GroupDescription: "Startup:"
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "dist\Toboki\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\Toboki.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\Toboki.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Toboki"; ValueData: """{app}\Toboki.exe"" --minimized"; Tasks: startup

[Run]
Filename: "{app}\Toboki.exe"; Description: "Launch Toboki now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/im Toboki.exe /f"; Flags: runhidden; RunOnceId: "StopToboki"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Toboki');
end;

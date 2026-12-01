; Inno Setup script for Ulton.  Built by build.ps1.
#define AppName "Ulton"
#define AppVersion "1.0.0"

[Setup]
AppId={{6E2B1C7A-4F1D-4C8E-9A57-0D2F3B8E51A4}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Ulton
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist\installer
OutputBaseFilename=Ulton-Setup-{#AppVersion}
SetupIconFile=assets\ulton.ico
UninstallDisplayIcon={app}\Ulton.exe
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=force

[Tasks]
Name: "startup"; Description: "Start Ulton automatically when Windows starts"; GroupDescription: "Startup:"
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "dist\Ulton\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\Ulton.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\Ulton.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Ulton"; ValueData: """{app}\Ulton.exe"" --minimized"; Tasks: startup

[Run]
Filename: "{app}\Ulton.exe"; Description: "Launch Ulton now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/im Ulton.exe /f"; Flags: runhidden; RunOnceId: "StopUlton"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Ulton');
end;

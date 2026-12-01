# Builds dist\Toboki\Toboki.exe and the installer dist\installer\Toboki-Setup-1.0.0.exe
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

python -c "from toboki.icon import save_ico; save_ico('assets/toboki.ico')"

python -m PyInstaller --noconfirm --clean --windowed --name Toboki --icon assets\toboki.ico `
  --collect-data resemblyzer --collect-data librosa --collect-data speech_recognition `
  --collect-data edge_tts --hidden-import pystray._win32 --additional-hooks-dir pyi_hooks `
  --add-data "toboki\ui;toboki\ui" --collect-all webview --collect-all playwright --hidden-import ollama `
  --exclude-module matplotlib --exclude-module IPython --exclude-module pytest `
  Toboki.pyw
if ($LASTEXITCODE) { throw "PyInstaller failed" }

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found - install it with: winget install JRSoftware.InnoSetup" }
& $iscc installer.iss
if ($LASTEXITCODE) { throw "Inno Setup failed" }
Write-Host "`nInstaller ready: dist\installer\Toboki-Setup-1.0.0.exe"

# Builds dist\Ulton\Ulton.exe and the installer dist\installer\Ulton-Setup-1.0.0.exe
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

python -c "from ulton.icon import save_ico; save_ico('assets/ulton.ico')"

python -m PyInstaller --noconfirm --clean --windowed --name Ulton --icon assets\ulton.ico `
  --collect-data resemblyzer --collect-data librosa --collect-data speech_recognition `
  --collect-data edge_tts --hidden-import pystray._win32 --additional-hooks-dir pyi_hooks `
  --add-data "ulton\ui;ulton\ui" --collect-all webview `
  --exclude-module matplotlib --exclude-module IPython --exclude-module pytest `
  Ulton.pyw
if ($LASTEXITCODE) { throw "PyInstaller failed" }

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found - install it with: winget install JRSoftware.InnoSetup" }
& $iscc installer.iss
if ($LASTEXITCODE) { throw "Inno Setup failed" }
Write-Host "`nInstaller ready: dist\installer\Ulton-Setup-1.0.0.exe"

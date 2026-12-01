"""Toboki desktop app entry point.   Run:  pythonw Toboki.pyw   [--minimized]"""
import ctypes
import shutil
import sys
from pathlib import Path

from toboki.paths import CONFIG_PATH, FROZEN, LOG_PATH, VOICEPRINT_PATH

# A windowed app has no console: send output to a log file instead.
if FROZEN or sys.stdout is None:
    log = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log

# Only one Toboki at a time (e.g. startup copy + a manual launch).
mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local" + chr(92) + "TobokiVoiceAssistant")
if ctypes.windll.kernel32.GetLastError() == 183:          # ERROR_ALREADY_EXISTS
    ctypes.windll.user32.MessageBoxW(None, "Toboki is already running - look for it in the system tray.",
                                     "Toboki", 0x40)
    sys.exit(0)

# Carry over the voiceprint/config from the earlier command-line version.
here = Path(__file__).resolve().parent
for old, new in ((here / "voiceprint.npz", VOICEPRINT_PATH),):
    if old.exists() and not new.exists():
        shutil.copy2(old, new)

try:                                                     # crisp text on high-DPI screens
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass
ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Toboki.VoiceAssistant")

from toboki.webapp import App  # noqa: E402

App(start_hidden="--minimized" in sys.argv).run()

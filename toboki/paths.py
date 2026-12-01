"""Where Toboki keeps its files. User data lives in %APPDATA%/Toboki so the app
works the same whether it runs from source or from Program Files."""
import os
import sys
from pathlib import Path

APP_NAME = "Toboki"
FROZEN = getattr(sys, "frozen", False)          # True inside the PyInstaller build

DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
_OLD_DIR = DATA_DIR.with_name("Ulton")  # app was renamed Ulton -> Toboki; keep users' config/voiceprint
if _OLD_DIR.is_dir() and not DATA_DIR.exists():
    _OLD_DIR.rename(DATA_DIR)
DATA_DIR.mkdir(parents=True, exist_ok=True)

CONFIG_PATH = DATA_DIR / "config.json"
VOICEPRINT_PATH = DATA_DIR / "voiceprint.npz"
CACHE_DIR = DATA_DIR / "voice_cache"
LOG_PATH = DATA_DIR / "toboki.log"
SCREENSHOT_DIR = Path.home() / "Pictures" / "Toboki Screenshots"

"""Where Ulton keeps its files. User data lives in %APPDATA%/Ulton so the app
works the same whether it runs from source or from Program Files."""
import os
import sys
from pathlib import Path

APP_NAME = "Ulton"
FROZEN = getattr(sys, "frozen", False)          # True inside the PyInstaller build

DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
DATA_DIR.mkdir(parents=True, exist_ok=True)

CONFIG_PATH = DATA_DIR / "config.json"
VOICEPRINT_PATH = DATA_DIR / "voiceprint.npz"
CACHE_DIR = DATA_DIR / "voice_cache"
LOG_PATH = DATA_DIR / "ulton.log"
SCREENSHOT_DIR = Path.home() / "Pictures" / "Ulton Screenshots"

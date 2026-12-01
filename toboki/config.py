import copy
import json

from .paths import CONFIG_PATH

NEURAL_VOICES = {
    "Christopher (deep)": "en-US-ChristopherNeural",
    "Steffan (cool)": "en-US-SteffanNeural",
    "Eric (measured)": "en-US-EricNeural",
    "Guy (intense)": "en-US-GuyNeural",
    "Andrew (smooth)": "en-US-AndrewNeural",
    "Ryan (British)": "en-GB-RyanNeural",
    "Thomas (British)": "en-GB-ThomasNeural",
}

VOICE_PRESETS = {
    "natural":   {"pitch": -6,  "rate": -5,  "deep": 0.0,  "metal": 0.0,  "reverb": 0.08},
    "synthetic": {"pitch": -12, "rate": -8,  "deep": 0.35, "metal": 0.45, "reverb": 0.18},
    "machine":   {"pitch": -18, "rate": -10, "deep": 0.6,  "metal": 0.85, "reverb": 0.25},
}

DEFAULT_CONFIG = {
    "wake_word": "toboki",
    "wake_word_aliases": ["alton", "ultron", "elton", "hilton", "walton", "ulten"],
    "require_wake_word": True,
    "language": "en-US",
    "mic_index": None,
    "listen_timeout": 5,
    "phrase_time_limit": 8,
    "start_minimized": False,
    "voice_lock": True,
    "voice_threshold": "auto",
    "tts": {
        "engine": "neural",                     # "neural" (online) or "windows" (offline)
        "voice": "en-US-ChristopherNeural",
        "preset": "synthetic",
        "rate": -8,                              # percent
        "pitch": -12,                            # Hz
        "metal": 0.45,                           # 0..1 synthetic sheen
        "deep": 0.35,                            # 0..1 octave-down undertone
        "reverb": 0.18,                          # 0..1 room
        "windows_voice_index": 0,
    },
    "apps": {
        "notepad": "notepad.exe",
        "calculator": "calc.exe",
        "paint": "mspaint.exe",
        "file explorer": "explorer.exe",
        "explorer": "explorer.exe",
        "command prompt": "cmd.exe",
        "powershell": "powershell.exe",
        "task manager": "taskmgr.exe",
        "settings": "ms-settings:",
        "chrome": "chrome",
        "edge": "msedge",
        "word": "winword",
        "excel": "excel",
        "vs code": "code",
        "spotify": "spotify:",
    },
    "websites": {
        "youtube": "https://www.youtube.com",
        "google": "https://www.google.com",
        "gmail": "https://mail.google.com",
        "github": "https://github.com",
        "wikipedia": "https://www.wikipedia.org",
    },
    "browser_agent": {
        "enabled": True,
        "headless": False,
        "backend": "ollama",                     # decision backend; see browser_agent.make_backend
        "model": "qwen2.5:7b",
        "num_ctx": 8192,
        "max_steps": 15,
        "allowed_domains": ["google.com", "wikipedia.org", "github.com", "youtube.com"],
    },
}


def load_config() -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            for key, value in user.items():
                if isinstance(value, dict) and isinstance(cfg.get(key), dict):
                    cfg[key].update(value)
                else:
                    cfg[key] = value
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[warn] config.json unreadable ({exc}); using defaults")
    save_config(cfg)
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

"""
Toboki desktop app: a WebView2 window (HTML/CSS UI in toboki/ui/index.html)
plus a system-tray icon. The bot runs on a worker thread; events for the page
are batched by an emitter thread and pushed with evaluate_js.
"""

import ctypes
import json
import os
import queue
import threading
import time
from pathlib import Path

import pystray
import webview

from . import __version__, startup
from .config import NEURAL_VOICES, VOICE_PRESETS, load_config, save_config
from .core import UI, Listener, VoiceBot
from .icon import make_icon
from .paths import CONFIG_PATH, DATA_DIR, VOICEPRINT_PATH
from .tts import Voice, apply_fx

UI_FILE = Path(__file__).with_name("ui") / "index.html"
PREVIEW_LINE = "Hello. All systems are online, and everything is under control. How can I help?"


class App(UI):
    def __init__(self, start_hidden: bool = False):
        self.cfg = load_config()
        self.bot: VoiceBot | None = None
        self.listener: Listener | None = None
        self.auth = None
        self.auth_loading = False
        self.state_name = "starting"
        self.history: list[dict] = []
        self.need_enroll = False
        self.enroll_cancelled = False
        self.enrolling = False
        self.quitting = False
        self.page_ready = False

        self._events: queue.Queue = queue.Queue()
        self._level = None
        self.voice = Voice(self.cfg, on_level=self._on_level, on_log=self.log)

        self.window = webview.create_window(
            "Toboki", url=str(UI_FILE), js_api=Api(self), width=440, height=720,
            min_size=(360, 520), background_color="#1c1c20",
            hidden=start_hidden or self.cfg.get("start_minimized", False),
        )
        self.window.events.closing += self._on_closing
        self.window.events.shown += self._dark_title_bar

    # ================================================================== #
    # UI interface used by the bot (any thread)
    # ================================================================== #
    def log(self, who, text, typed=False):
        if who == "lock" and text.endswith("owner"):
            return                                   # accepted commands: no need to clutter the chat
        entry = {"type": "log", "who": who, "text": text, "time": time.strftime("%H:%M"), "typed": typed}
        self.history = (self.history + [entry])[-150:]
        self.emit(entry)

    def state(self, name):
        if name != self.state_name:
            self.state_name = name
            self.emit({"type": "state", "name": name})

    def _on_level(self, level):
        self._level = level

    def emit(self, event: dict):
        self._events.put(event)

    def _emitter(self):
        """Batch page events every 50 ms; only the newest audio level is sent."""
        while not self.quitting:
            time.sleep(0.05)
            batch = []
            try:
                while True:
                    batch.append(self._events.get_nowait())
            except queue.Empty:
                pass
            if self._level is not None:
                batch.append({"type": "level", "v": round(self._level, 3)})
                self._level = None
            if batch and self.page_ready:
                try:
                    self.window.evaluate_js(f"toboki.events({json.dumps(batch)})")
                except Exception:
                    pass

    # ================================================================== #
    # State snapshots for the page
    # ================================================================== #
    def lock_status(self):
        return {
            "enabled": bool(self.cfg["voice_lock"]),
            "loaded": self.auth is not None,
            "enrolled": bool(self.auth and self.auth.enrolled) or VOICEPRINT_PATH.exists(),
            "calibrated": self.auth.calibrated_threshold if self.auth else None,
        }

    def settings_snapshot(self):
        import speech_recognition as sr
        try:
            names = sr.Microphone.list_microphone_names()
        except Exception:
            names = []
        seen, mics = set(), []
        for i, n in enumerate(names):
            low = n.lower()
            if any(w in low for w in ("output", "speaker", "sound mapper", "primary sound")) or n in seen:
                continue
            seen.add(n)
            mics.append({"index": i, "name": n})
        c = self.cfg
        return {
            "wake_word": c["wake_word"], "require_wake_word": c["require_wake_word"],
            "autostart": startup.is_enabled(), "start_minimized": c.get("start_minimized", False),
            "mic_index": c.get("mic_index"), "voice_lock": c["voice_lock"],
            "voice_threshold": c.get("voice_threshold", "auto"), "tts": dict(c["tts"]),
            "voices": [{"id": v, "label": k} for k, v in NEURAL_VOICES.items()],
            "presets": VOICE_PRESETS, "mics": mics, "version": __version__,
        }

    def apply_settings(self, s: dict):
        c = self.cfg
        for key in ("wake_word", "require_wake_word", "start_minimized", "mic_index", "voice_lock", "voice_threshold"):
            if key in s:
                c[key] = s[key]
        c["tts"].update({k: v for k, v in s.get("tts", {}).items() if k in c["tts"]})
        save_config(c)
        if "autostart" in s and s["autostart"] != startup.is_enabled():
            try:
                startup.set_enabled(bool(s["autostart"]))
            except OSError as exc:
                self.log("system", f"Couldn't change the startup setting: {exc}")
        self._apply_threshold()
        if c["voice_lock"] and self.auth is None:
            threading.Thread(target=self._load_auth, daemon=True).start()
        self.emit({"type": "lock", "lock": self.lock_status()})

    # ================================================================== #
    # Boot (worker thread)
    # ================================================================== #
    def _boot(self):
        try:
            import numpy as np
            apply_fx(np.zeros(4800, dtype="float32") + 1e-4, 24000, 0.3, 0.3, 0.2)   # warm up DSP
        except Exception:
            pass
        try:
            self.listener = Listener(self.cfg)
            self.listener.calibrate()
        except Exception as exc:
            self.listener = None
            self.log("system", f"No usable microphone ({exc}). You can still type commands.")

        self.bot = VoiceBot(self.cfg, self.voice, self, self.listener)
        self.bot.on_exit = self.quit
        if self.cfg["voice_lock"]:
            self._load_auth()

        self.bot.say("Toboki online.")
        if self.listener is None:
            self.state("error")
        self.bot.run()

    def _load_auth(self):
        if self.auth is not None or self.auth_loading:
            return
        self.auth_loading = True
        self.emit({"type": "lock", "lock": self.lock_status()})
        try:
            from .auth import VoiceAuth
            self.auth = VoiceAuth(VOICEPRINT_PATH)
            self._apply_threshold()
            if self.bot:
                self.bot.auth = self.auth
            if not self.auth.enrolled and self.listener is not None:
                self.need_enroll = True
                self.emit({"type": "need_enroll"})
        except Exception as exc:
            self.log("system", f"Voice lock failed to load: {exc}")
        self.auth_loading = False
        self.emit({"type": "lock", "lock": self.lock_status()})

    def _apply_threshold(self):
        if self.auth:
            th = self.cfg.get("voice_threshold")
            self.auth.override_threshold = float(th) if isinstance(th, (int, float)) else None

    # ================================================================== #
    # Enrollment
    # ================================================================== #
    def enroll(self):
        if self.enrolling:
            return
        post = lambda kind, **kw: self.emit({"type": "enroll", "kind": kind, **kw})
        if self.listener is None or self.bot is None:
            self.log("system", "No microphone available for recording your voice.")
            post("closed")
            return
        self.enrolling, self.enroll_cancelled = True, False
        was_paused = self.bot.paused.is_set()
        self.bot.paused.set()
        try:
            post("status", text="Waiting for the microphone…")
            self.bot.idle.wait(timeout=15)
            if self.auth is None:
                post("status", text="Loading the voice model…")
                self._load_auth()
            from .auth import EnrollCancelled
            self.listener.calibrate()
            lo, hi, th = self.auth.enroll(
                record=self.listener.record,
                on_prompt=lambda i, n, s: post("prompt", i=i, total=n, sentence=s),
                on_status=lambda s: post("status", text=s),
                cancelled=lambda: self.enroll_cancelled,
            )
            self.bot.auth = self.auth
            self.need_enroll = False
            post("done", threshold=th)
            self.emit({"type": "lock", "lock": self.lock_status()})
            self.log("lock", "Voice lock is on. Only your voice will be obeyed.")
        except EnrollCancelled:
            pass
        except Exception as exc:
            self.log("system", f"Recording failed: {exc}")
            post("closed")
        finally:
            self.enrolling = False
            if not was_paused:
                self.bot.paused.clear()
            self.emit({"type": "paused", "v": self.bot.paused.is_set()})

    # ================================================================== #
    # Window / tray
    # ================================================================== #
    def _dark_title_bar(self):
        try:
            hwnd = self.window.native.Handle.ToInt32()
            on = ctypes.c_int(1)
            for attr in (20, 19):          # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old builds)
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), 4) == 0:
                    break
        except Exception:
            pass

    def _on_closing(self):
        if self.quitting:
            return True
        self.hide()
        return False                       # keep running in the tray

    def show(self):
        self.window.show()
        self.window.restore()

    def hide(self):
        self.window.hide()
        if not getattr(self, "_hinted", False):
            self._hinted = True
            try:
                self.tray.notify("Toboki is still running in the system tray.", "Toboki")
            except Exception:
                pass

    def toggle_pause(self):
        if not self.bot:
            return
        if self.bot.paused.is_set():
            self.bot.paused.clear()
        else:
            self.bot.paused.set()
            self.state("paused")
        self.emit({"type": "paused", "v": self.bot.paused.is_set()})
        self.tray.update_menu()

    def quit(self):
        self.quitting = True
        if self.bot:
            self.bot.stop_browsing()
            self.bot.running = False
        try:
            self.tray.stop()
        except Exception:
            pass
        try:
            self.window.destroy()
        except Exception:
            pass
        os._exit(0)

    def _start_tray(self):
        paused = lambda item: bool(self.bot and self.bot.paused.is_set())
        menu = pystray.Menu(
            pystray.MenuItem("Open Toboki", lambda: self.show(), default=True),
            pystray.MenuItem("Pause listening", lambda: self.toggle_pause(), checked=paused),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda: self.quit()),
        )
        self.tray = pystray.Icon("Toboki", make_icon(64), "Toboki", menu)
        self.tray.run_detached()

    def run(self):
        self._start_tray()
        threading.Thread(target=self._emitter, daemon=True).start()
        threading.Thread(target=self._boot, daemon=True).start()
        webview.start(private_mode=False, storage_path=str(DATA_DIR / "webview"))


class Api:
    """Methods callable from the page as window.pywebview.api.<name>()."""

    def __init__(self, app: App):
        self._app = app                    # underscore: keep pywebview from walking it

    def ready(self):
        a = self._app
        a.page_ready = True
        return {
            "settings": a.settings_snapshot(), "lock": a.lock_status(), "state": a.state_name,
            "paused": bool(a.bot and a.bot.paused.is_set()), "history": a.history,
            "need_enroll": a.need_enroll,
        }

    def send(self, text):
        a = self._app
        if not a.bot:
            return
        a.log("you", text, typed=True)
        cmd = a.bot.strip_wake_word(text.lower())
        a.bot.typed.append(cmd if cmd else text)

    def toggle_pause(self):
        self._app.toggle_pause()

    def save_settings(self, s):
        self._app.apply_settings(s)

    def preview(self, tts):
        a = self._app
        a.cfg["tts"].update({k: v for k, v in tts.items() if k in a.cfg["tts"]})
        threading.Thread(target=a.voice.say, args=(PREVIEW_LINE,), daemon=True).start()

    def enroll_start(self):
        threading.Thread(target=self._app.enroll, daemon=True).start()

    def enroll_cancel(self):
        self._app.enroll_cancelled = True

    def open_config(self):
        os.startfile(CONFIG_PATH)

    def open_data(self):
        os.startfile(DATA_DIR)

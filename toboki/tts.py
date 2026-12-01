"""
Toboki's voice: a deep, calm neural voice run through a small effects chain
that makes it sound like a synthetic intelligence.

    neural TTS (Microsoft Edge voices, online)   - or Windows SAPI offline
      -> quiet octave-down undertone              (deep)
      -> detuned chorus double + faint resonance  (metal / "synthetic sheen")
      -> short dark reverb                        (reverb)

Rendered clips are cached on disk, so repeated phrases play instantly.
"""

import asyncio
import hashlib
import json
import math
import threading
import time

import numpy as np
import sounddevice as sd
import soundfile as sf
from scipy.signal import fftconvolve, butter, sosfilt

from .paths import CACHE_DIR

CACHE_DIR.mkdir(parents=True, exist_ok=True)
MAX_CACHE_FILES = 400


# --------------------------------------------------------------------------- #
# Synthesis back-ends
# --------------------------------------------------------------------------- #
def _neural(text: str, t: dict, out_path) -> tuple[np.ndarray, int]:
    import edge_tts
    comm = edge_tts.Communicate(text, t["voice"], rate=f"{int(t['rate']):+d}%",
                                pitch=f"{int(t['pitch']):+d}Hz")
    mp3 = out_path.with_suffix(".mp3")
    asyncio.run(comm.save(str(mp3)))
    y, sr = sf.read(str(mp3), dtype="float32")
    mp3.unlink(missing_ok=True)
    return y, sr


def _windows(text: str, t: dict, out_path) -> tuple[np.ndarray, int]:
    try:                                   # SAPI needs COM in this thread
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass
    import pyttsx3
    engine = pyttsx3.init()
    voices = engine.getProperty("voices")
    idx = t.get("windows_voice_index", 0)
    if voices and 0 <= idx < len(voices):
        engine.setProperty("voice", voices[idx].id)
    engine.setProperty("rate", int(175 * (1 + t["rate"] / 100)))
    raw = out_path.with_suffix(".sapi.wav")
    engine.save_to_file(text, str(raw))
    engine.runAndWait()
    engine.stop()
    y, sr = sf.read(str(raw), dtype="float32")
    raw.unlink(missing_ok=True)
    # SAPI has no pitch control - shift in post (Hz offset -> semitones around ~120 Hz)
    steps = 12 * math.log2(max(40, 120 + t["pitch"]) / 120)
    if abs(steps) > 0.1:
        import librosa
        y = librosa.effects.pitch_shift(y if y.ndim == 1 else y.mean(1), sr=sr, n_steps=steps)
    return y, sr


# --------------------------------------------------------------------------- #
# Effects
# --------------------------------------------------------------------------- #
def _shift(y, sr, steps):
    import librosa
    return librosa.effects.pitch_shift(y, sr=sr, n_steps=steps).astype(np.float32)


def apply_fx(y: np.ndarray, sr: int, metal: float, deep: float, reverb: float) -> np.ndarray:
    """
    Subtle "synthetic intelligence" treatment - it should still sound like a
    person, just processed:
      deep   - a quiet, low-passed octave-down double underneath the voice
      metal  - synthetic sheen: a slightly detuned chorus double plus a faint
               high comb resonance (no ring modulation - that sounds cheap)
      reverb - a short, dark plate-like space
    """
    if y.ndim > 1:
        y = y.mean(axis=1)
    y = y.astype(np.float32)
    y = sosfilt(butter(2, 70, "high", fs=sr, output="sos"), y).astype(np.float32)
    # gentle low-shelf warmth (+~3 dB below ~180 Hz)
    out = y + 0.4 * sosfilt(butter(2, 180, "low", fs=sr, output="sos"), y).astype(np.float32)

    if deep > 0:
        low = _shift(y, sr, -12)
        low = sosfilt(butter(4, 650, "low", fs=sr, output="sos"), low).astype(np.float32)
        out = out + deep * 0.55 * low

    if metal > 0:
        n = len(out)
        up, down = _shift(y, sr, 0.14), _shift(y, sr, -0.14)
        d1, d2 = int(sr * 0.011), int(sr * 0.017)          # short, different delays
        chorus = np.zeros(n, np.float32)
        chorus[d1:] += up[:n - d1]
        chorus[d2:] += down[:n - d2]
        out = out + metal * 0.35 * chorus
        d = int(sr * 0.0012)                                # ~830 Hz faint metallic ring
        comb = np.zeros(n, np.float32)
        comb[d:] = out[:-d]
        comb[2 * d:] += 0.5 * out[:-2 * d]
        out = out + metal * 0.18 * comb

    if reverb > 0:
        n = int(sr * 0.6)
        rng = np.random.default_rng(7)
        ir = rng.standard_normal(n).astype(np.float32) * np.exp(-np.arange(n) / (sr * 0.11))
        ir = sosfilt(butter(2, 4000, "low", fs=sr, output="sos"), ir).astype(np.float32)
        ir[: int(sr * 0.008)] = 0                           # pre-delay keeps words clear
        wet = fftconvolve(out, ir)[: len(out) + n // 2]
        wet *= (np.sqrt(np.mean(out ** 2)) + 1e-9) / (np.sqrt(np.mean(wet ** 2)) + 1e-9)
        out = np.pad(out, (0, len(wet) - len(out))) + reverb * 0.45 * wet

    out = out - np.mean(out)
    fade = min(len(out), int(sr * 0.01))
    out[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
    out[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    peak = np.max(np.abs(out)) or 1.0
    return (out / peak * 0.9).astype(np.float32)


# --------------------------------------------------------------------------- #
# Voice
# --------------------------------------------------------------------------- #
class Voice:
    def __init__(self, cfg: dict, on_level=None, on_log=None):
        self.cfg = cfg                       # shared dict; settings changes apply live
        self.on_level = on_level or (lambda level: None)
        self.on_log = on_log or print
        self._lock = threading.Lock()
        self._warned_offline = False

    def render(self, text: str) -> tuple[np.ndarray, int]:
        t = self.cfg["tts"]
        key = hashlib.sha1(json.dumps([text, t], sort_keys=True).encode()).hexdigest()[:20]
        cached = CACHE_DIR / f"{key}.wav"
        if cached.exists():
            y, sr = sf.read(str(cached), dtype="float32")
            return y, sr

        y = sr = None
        if t["engine"] == "neural":
            try:
                y, sr = _neural(text, t, cached)
            except Exception as exc:
                if not self._warned_offline:
                    self.on_log("system", f"Neural voice unavailable ({exc.__class__.__name__}); "
                                          "using the offline Windows voice.")
                    self._warned_offline = True
        if y is None:
            y, sr = _windows(text, t, cached)

        y = apply_fx(y, sr, t["metal"], t["deep"], t["reverb"])
        sf.write(str(cached), y, sr)
        self._trim_cache()
        return y, sr

    def say(self, text: str) -> None:
        with self._lock:
            y, sr = self.render(text)
            self.play(y, sr)

    def play(self, y: np.ndarray, sr: int) -> None:
        win = int(sr * 0.03)
        sd.play(y, sr)
        start = time.perf_counter()
        duration = len(y) / sr
        while (elapsed := time.perf_counter() - start) < duration:
            i = int(elapsed * sr)
            seg = y[i:i + win]
            self.on_level(float(np.sqrt(np.mean(seg ** 2))) * 3 if len(seg) else 0.0)
            time.sleep(0.03)
        sd.wait()
        self.on_level(0.0)

    @staticmethod
    def _trim_cache() -> None:
        files = sorted(CACHE_DIR.glob("*.wav"), key=lambda p: p.stat().st_mtime)
        for p in files[:-MAX_CACHE_FILES]:
            p.unlink(missing_ok=True)

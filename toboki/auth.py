"""
Speaker verification ("voice lock").

Resemblyzer, a pretrained neural speaker encoder, turns speech into a
256-number voiceprint. Same person -> embeddings point the same way, so we
compare with cosine similarity (1.0 identical, ~0.5-0.7 a different person).
Runs fully offline.
"""

import numpy as np
import speech_recognition as sr

SAMPLE_RATE = 16000
MIN_SPEECH_SECONDS = 0.6
MIN_ENROLL_SECONDS = 1.5

ENROLL_SENTENCES = [
    "Toboki, open notepad and then search the web for the weather tomorrow.",
    "The quick brown fox jumps over the lazy dog near the riverbank.",
    "My voice is my password, so only I can give you commands.",
    "Turn the volume up a little and play the next song on my playlist.",
    "Seven brave sailors watched the bright purple sunset over the harbour.",
    "Please lock the computer when I leave and take a screenshot first.",
    "Reading a few sentences out loud helps you recognise the way I speak.",
    "What time is it, and how much battery does this laptop have left?",
]


class EnrollCancelled(Exception):
    pass


def audio_to_wav(audio: sr.AudioData) -> np.ndarray:
    from resemblyzer import preprocess_wav
    raw = audio.get_raw_data(convert_rate=SAMPLE_RATE, convert_width=2)
    wav = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return preprocess_wav(wav, source_sr=SAMPLE_RATE)


class VoiceAuth:
    def __init__(self, path):
        from resemblyzer import VoiceEncoder       # heavy import (torch)
        self.path = path
        self.encoder = VoiceEncoder("cpu", verbose=False)
        self.voiceprint = None
        self.calibrated_threshold = 0.75
        self.override_threshold = None
        if path.exists():
            data = np.load(path)
            self.voiceprint = data["voiceprint"]
            self.calibrated_threshold = float(data["threshold"])

    @property
    def enrolled(self) -> bool:
        return self.voiceprint is not None

    @property
    def threshold(self) -> float:
        return self.override_threshold if self.override_threshold is not None else self.calibrated_threshold

    def score(self, audio: sr.AudioData):
        """Similarity to the owner (0..1), or None when the clip is too short to judge."""
        wav = audio_to_wav(audio)
        if len(wav) < MIN_SPEECH_SECONDS * SAMPLE_RATE:
            return None
        return float(np.dot(self.encoder.embed_utterance(wav), self.voiceprint))

    def enroll(self, record, on_prompt, on_status, cancelled):
        """
        record(timeout, phrase_time_limit) -> AudioData | None
        on_prompt(index, total, sentence); on_status(text); cancelled() -> bool
        """
        embeddings = []
        total = len(ENROLL_SENTENCES)
        for i, sentence in enumerate(ENROLL_SENTENCES, 1):
            while True:
                if cancelled():
                    raise EnrollCancelled
                on_prompt(i, total, sentence)
                on_status("Listening... read the sentence now")
                audio = record(timeout=10, phrase_time_limit=12)
                if cancelled():
                    raise EnrollCancelled
                if audio is None:
                    on_status("Didn't hear anything - try again")
                    continue
                wav = audio_to_wav(audio)
                if len(wav) < MIN_ENROLL_SECONDS * SAMPLE_RATE:
                    on_status("Too short - please read the whole sentence")
                    continue
                embeddings.append(self.encoder.embed_utterance(wav))
                break

        embeddings = np.array(embeddings)
        voiceprint = embeddings.mean(axis=0)
        voiceprint /= np.linalg.norm(voiceprint)

        loo = []                                   # leave-one-out consistency
        for i in range(len(embeddings)):
            others = np.delete(embeddings, i, axis=0).mean(axis=0)
            loo.append(float(np.dot(embeddings[i], others / np.linalg.norm(others))))
        threshold = float(np.clip(min(loo) - 0.08, 0.68, 0.78))

        np.savez(self.path, voiceprint=voiceprint, threshold=threshold)
        self.voiceprint, self.calibrated_threshold = voiceprint, threshold
        return min(loo), max(loo), threshold

"""Sarvam AI REST Speech-to-Text (Saaras v4) and Text-to-Speech (Bulbul v4-flash)."""

from __future__ import annotations

import base64
import io
import os
import platform
import subprocess
import tempfile
import wave
from pathlib import Path

import httpx

from dusker.config import VoiceConfig


class SarvamVoiceError(RuntimeError):
    """Raised when Sarvam voice credentials or audio hardware fail."""


class SarvamVoiceClient:
    """Thin, zero-idle-RAM REST client for Sarvam AI STT & TTS."""

    def __init__(self, cfg: VoiceConfig, transport: httpx.BaseTransport | None = None) -> None:
        self.cfg = cfg
        self.transport = transport

    def _require_key(self) -> str:
        key = self.cfg.get_api_key()
        if not key:
            raise SarvamVoiceError(
                f"Missing Sarvam API key. Set environment variable {self.cfg.api_key_env}."
            )
        return key

    def transcribe_wav(self, wav_bytes: bytes) -> str:
        """Transcribe WAV bytes via POST /speech-to-text (saaras:v4)."""
        key = self._require_key()
        url = f"{self.cfg.base_url.rstrip('/')}/speech-to-text"
        headers = {"api-subscription-key": key}
        data = {
            "model": self.cfg.stt_model,
            "mode": self.cfg.stt_mode,
            "language_code": self.cfg.language_code,
        }
        files = {"file": ("speech.wav", wav_bytes, "audio/wav")}
        with httpx.Client(timeout=30.0, transport=self.transport) as client:
            resp = client.post(url, headers=headers, data=data, files=files)
            resp.raise_for_status()
            payload = resp.json()
            return str(payload.get("transcript", "")).strip()

    def synthesize_wav(self, text: str) -> bytes:
        """Synthesize text to WAV bytes via POST /text-to-speech (bulbul:v4-flash)."""
        key = self._require_key()
        url = f"{self.cfg.base_url.rstrip('/')}/text-to-speech"
        headers = {
            "api-subscription-key": key,
            "Content-Type": "application/json",
        }
        payload = {
            "text": text[:1500],
            "language_code": self.cfg.language_code,
            "model": self.cfg.tts_model,
            "speaker": self.cfg.tts_speaker,
        }
        with httpx.Client(timeout=30.0, transport=self.transport) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            body = resp.json()
            audios = body.get("audios") or []
            if not audios:
                raise SarvamVoiceError("Sarvam TTS returned no audio payload.")
            return base64.b64decode(audios[0])


def record_microphone_wav(duration_seconds: int = 10, sample_rate: int = 16000) -> bytes:
    """Record mono 16kHz PCM audio from default microphone and return WAV bytes."""
    import numpy as np
    import sounddevice as sd

    capped = max(1, min(duration_seconds, 28))
    frames = sd.rec(int(capped * sample_rate), samplerate=sample_rate, channels=1, dtype="int16")
    sd.wait()

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(np.asarray(frames, dtype=np.int16).tobytes())
    return buf.getvalue()


def play_wav_bytes(wav_bytes: bytes) -> None:
    """Play WAV bytes cross-platform (Windows winsound / macOS afplay / sounddevice fallback)."""
    sys_name = platform.system().lower()
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp.write(wav_bytes)
            tmp_path = Path(tmp.name)

        if sys_name == "windows":
            import winsound

            winsound.PlaySound(str(tmp_path), winsound.SND_FILENAME)
            return
        if sys_name == "darwin":
            subprocess.run(["afplay", str(tmp_path)], check=False, timeout=30)
            return

        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            import numpy as np
            import sounddevice as sd

            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
            arr = np.frombuffer(raw, dtype=np.int16)
            sd.play(arr, sr)
            sd.wait()
    finally:
        if tmp_path and tmp_path.exists():
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

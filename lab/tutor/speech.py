"""Speech in and out.

In: Azure if switched on, then Gemini, then Vosk on this computer.
Out: the open Kokoro voice if its two files are in SCOPE_HOME/kokoro. Otherwise the browser speaks.
"""

import io
import os
import wave
from functools import lru_cache
from importlib.util import find_spec
from threading import Lock

import numpy as np
from django.conf import settings

from .. import assistant
from . import brains

MAX_SECONDS = 20


def _checked(raw):
    try:
        with wave.open(io.BytesIO(raw)) as w:
            seconds = w.getnframes() / w.getframerate()
            ok = w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getframerate() == 16000
    except (wave.Error, EOFError, ZeroDivisionError) as ex:
        raise ValueError("That recording could not be read. Try again.") from ex
    if not ok or seconds > MAX_SECONDS + 1:
        raise ValueError(f"Record up to {MAX_SECONDS} seconds.")
    if seconds < 0.3:
        raise ValueError("That was too short. Hold the button while you talk.")
    return raw


def hear(raw):
    raw = _checked(raw)
    if os.getenv("ENABLE_AZURE") == "1":
        return {"text": assistant.transcribe(raw), "source": "Azure Speech"}
    if brains.GEMINI.available:
        try:
            return {"text": brains.GEMINI.hear(raw), "source": "Gemini"}
        except Exception:  # noqa: BLE001  any cloud trouble falls back to this computer
            brains.GEMINI.down_until = 0
    try:
        return {"text": assistant.transcribe(raw), "source": "Vosk on this computer"}
    except ImportError as ex:
        raise ValueError("Speech recognition is not installed. Type your question instead.") from ex


VOICE_LOCK = Lock()


def _voice_files():
    folders = [d / "kokoro" for d in settings.ASSETS]
    folder = next((d for d in folders if d.exists()), folders[0])
    return folder / "kokoro-v1.0.int8.onnx", folder / "voices.bin"


@lru_cache(maxsize=1)
def can_speak():
    return all(f.exists() for f in _voice_files()) and find_spec("kokoro_onnx") is not None


@lru_cache(maxsize=1)
def _voice():
    from kokoro_onnx import Kokoro

    return Kokoro(*map(str, _voice_files()))


@lru_cache(maxsize=64)
def speak(text):
    with VOICE_LOCK:
        samples, rate = _voice().create(text, voice="af_heart", speed=0.98, lang="en-us")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return out.getvalue()

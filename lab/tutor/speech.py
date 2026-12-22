"""Speech in and out.

In: Azure if switched on, then Gemini, then Vosk on this computer.
Out: the open Kokoro voice if its two files are in SCOPE_HOME/kokoro. Otherwise the browser speaks.
"""

import io
import json
import os
import re
import wave
from functools import lru_cache
from hashlib import sha1
from importlib.util import find_spec
from pathlib import Path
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


# ---- recorded sentences

VOICE_INDEX = Path(__file__).resolve().parent.parent / "static/bench/voice/index.json"


SOUNDS = (
    (r"(\d) ?kΩ", r"\1 kiloohms"), (r"(\d) ?Ω", r"\1 ohms"), (r"(\d) ?kHz", r"\1 kilohertz"), (r"(\d) ?Hz", r"\1 hertz"),
    (r"(\d) ?Vpp", r"\1 volts peak to peak"), (r"(\d) ?mV", r"\1 millivolts"), (r"(\d) ?V\b", r"\1 volts"),
    (r"(\d) ?µA", r"\1 microamps"), (r"(\d) ?mA", r"\1 milliamps"), (r"(\d) ?nF", r"\1 nanofarads"),
    (r"\b(R|C)(\d)", r"\1 \2"), (r"\b(R|C)(C|E|F|I|L)\b", r"\1 \2"), (r"\b(A|D)C\b", r"\1 C"), (r"\bRMS\b", "R M S"),
)  # fmt: skip


def aloud(text):
    """How a line sounds: units as words. The same rules as in voice.js, for the recordings."""
    for written, spoken in SOUNDS:
        text = re.sub(written, spoken, text)
    return text


def digest(text):
    return sha1(text.encode()).hexdigest()[:10]


@lru_cache(maxsize=1)
def recordings():
    """Which file holds which sentence, by the fingerprint of its words."""
    try:
        return {v["text"]: name for name, v in json.loads(VOICE_INDEX.read_text()).items()}
    except (OSError, ValueError, KeyError):
        return {}


SPOKEN = ("say", "ask", "why", "q", "reply", "nudge", "model", "yes", "no")


def voiced(data):
    """Name the recording next to every sentence that has one, so the tutor keeps one voice."""
    if isinstance(data, list):
        return [voiced(d) for d in data]
    if not isinstance(data, dict):
        return data
    out = {k: voiced(v) for k, v in data.items()}
    clips = {k: name for k in SPOKEN if isinstance(data.get(k), str) and (name := recordings().get(digest(data[k])))}
    return {**out, "clips": clips} if clips else out

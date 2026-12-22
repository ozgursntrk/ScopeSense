"""Language models behind one small interface. The first one that answers wins."""

import base64
import json
import os
import threading
import time
from datetime import date

import requests
from django.conf import settings

LOCK = threading.Lock()


class BrainError(Exception):
    pass


class Brain:
    """Returns JSON that follows a schema. Never returns numbers we trust."""

    name = ""
    rest = 60  # seconds to leave a failing brain alone

    def __init__(self):
        self.down_until = 0

    def ready(self):
        return False

    def think(self, system, user, schema):
        raise NotImplementedError

    def ask(self, system, user, schema):
        try:
            answer = self.think(system, user, schema)
            if not isinstance(answer, dict):
                raise BrainError("not an object")
            return answer
        except (requests.RequestException, KeyError, IndexError, TypeError, ValueError, BrainError) as ex:
            self.down_until = time.monotonic() + self.rest
            raise BrainError(f"{self.name}: {type(ex).__name__}") from ex

    @property
    def available(self):
        return time.monotonic() >= self.down_until and self.ready()


class Gemini(Brain):
    name = "Gemini"
    url = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
    models = "gemini-flash-lite-latest,gemini-3.1-flash-lite"  # each has its own free quota

    @property
    def limit(self):
        return int(os.getenv("GEMINI_DAILY_LIMIT", "200"))

    def _usage(self, add=0):
        """Calls made today, kept on disk so a restart does not reset the cap."""
        file = settings.DATA / "gemini-usage.json"
        with LOCK:
            today = date.today().isoformat()
            try:
                used = json.loads(file.read_text())
            except (OSError, ValueError):
                used = {}
            count = used.get(today, 0) + add
            if add:
                file.write_text(json.dumps({today: count}))
        return count

    def ready(self):
        return (
            os.getenv("ENABLE_GEMINI") == "1"
            and bool(os.getenv("GEMINI_API_KEY"))
            and self._usage() < self.limit
        )

    def _post(self, parts, config, system=None):
        names = [m.strip() for m in (os.getenv("GEMINI_TUTOR_MODEL") or self.models).split(",") if m.strip()]
        for name in names:
            try:
                return self._send(name, parts, config, system)
            except requests.HTTPError as ex:  # over its quota, unknown, or busy: the next one may work
                if name == names[-1] or ex.response is None or ex.response.status_code not in (404, 429, 500, 503):
                    raise
        raise BrainError("no Gemini model is set")

    def _send(self, name, parts, config, system):
        self._usage(1)
        body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": config}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        r = requests.post(
            self.url.format(name),
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            json=body,
            timeout=(4, 20),
            allow_redirects=False,
        )
        r.raise_for_status()
        return "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])

    def think(self, system, user, schema):
        return json.loads(
            self._post(
                [{"text": user}],
                {"temperature": 0.2, "responseMimeType": "application/json", "responseSchema": _upper(schema)},
                system,
            )
        )

    def hear(self, wav):
        text = self._post(
            [
                {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(wav).decode()}},
                {"text": "Write down exactly what the student says in English, about an electronics "
                         "lab. Digits for numbers. Only the words. Empty if there is no speech."},
            ],
            {"temperature": 0},
        )  # fmt: skip
        return text.strip().strip('"')


def _upper(schema):
    """Gemini wants OpenAPI type names in capitals, and no additionalProperties."""
    if isinstance(schema, dict):
        return {
            k: v.upper() if k == "type" and isinstance(v, str) else _upper(v)
            for k, v in schema.items()
            if k != "additionalProperties"
        }
    return [_upper(v) for v in schema] if isinstance(schema, list) else schema


class Qwen(Brain):
    name = "Qwen on this computer"

    def ready(self):
        return os.getenv("TUTOR_LOCAL_MODEL", "1") == "1"

    def warm(self):
        """Load the model before the first question, so nobody waits for it."""
        try:
            requests.post(
                os.getenv("OLLAMA_URL", "http://127.0.0.1:11439") + "/api/generate",
                json={"model": os.getenv("SCOPE_MODEL", "qwen3-vl:4b-instruct"), "keep_alive": "30m"},
                timeout=(8, 90),
            )
        except requests.RequestException:
            pass

    def think(self, system, user, schema):
        r = requests.post(
            os.getenv("OLLAMA_URL", "http://127.0.0.1:11439") + "/api/chat",
            json={
                "model": os.getenv("SCOPE_MODEL", "qwen3-vl:4b-instruct"),
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "format": schema,
                "stream": False,
                "think": False,
                "keep_alive": "30m",
                "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 400},
            },
            timeout=(1.5, 45),
        )
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])


GEMINI, QWEN = Gemini(), Qwen()
BRAINS = [GEMINI, QWEN]


def first(system, user, schema):
    """(answer, brain name) from the first brain that works, or (None, '')."""
    for brain in BRAINS:
        if brain.available:
            try:
                return brain.ask(system, user, schema), brain.name
            except BrainError:
                continue
    return None, ""

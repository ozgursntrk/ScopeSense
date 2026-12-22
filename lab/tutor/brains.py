"""Language models behind one small interface. The first one that answers wins."""

import base64
import json
import logging
import os
import re
import threading
import time
from datetime import date

import requests
from django.conf import settings

LOCK = threading.Lock()
log = logging.getLogger(__name__)  # what went wrong, never what was asked and never a key


class BrainError(Exception):
    rest = None  # seconds until it is worth asking again, if the service said so


class Brain:
    """Returns JSON that follows a schema. Never returns numbers we trust."""

    name = ""
    rest = 60  # seconds to leave a failing brain alone
    deep = False  # has a bigger model for the few questions that deserve one

    def __init__(self):
        self.down_until = 0

    def ready(self):
        return False

    def think(self, system, user, schema):
        raise NotImplementedError

    def ask(self, system, user, schema, deep=False):
        try:
            answer = self.think(system, user, schema, **({"deep": True} if deep and self.deep else {}))
            if not isinstance(answer, dict):
                raise BrainError("not an object")
            return answer
        except (requests.RequestException, KeyError, IndexError, TypeError, ValueError, BrainError) as ex:
            if not deep:  # a long plan that failed says nothing about short questions
                self.down_until = time.monotonic() + (getattr(ex, "rest", None) or self.rest)
            log.warning("%s could not answer: %s %s", self.name, type(ex).__name__, _reason(ex))
            raise BrainError(f"{self.name}: {type(ex).__name__}") from ex

    @property
    def available(self):
        return time.monotonic() >= self.down_until and self.ready()


class Gemini(Brain):
    name = "Gemini"
    url = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
    deep = True
    models = "gemini-flash-lite-latest,gemini-3.1-flash-lite"  # each has its own free quota
    big = "gemini-flash-latest"  # few free calls a day, so only Study uses it

    def __init__(self):
        super().__init__()
        self.cool = {}  # model name: when its quota is worth another try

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

    def _post(self, parts, config, system=None, deep=False):
        chosen = (os.getenv("GEMINI_STUDY_MODEL") or self.big) + "," if deep else ""
        names = [m.strip() for m in (chosen + (os.getenv("GEMINI_TUTOR_MODEL") or self.models)).split(",") if m.strip()]
        for name in names:
            if time.monotonic() < self.cool.get(name, 0):
                continue
            try:
                return self._send(name, parts, config, system, 35 if deep and name + "," == chosen else 20)
            except requests.Timeout:
                self.cool[name] = time.monotonic() + 60
                log.warning("%s took too long", name)
            except requests.HTTPError as ex:  # over its quota, unknown, or busy: the next one may work
                if ex.response is None or ex.response.status_code not in (404, 429, 500, 503):
                    raise
                self.cool[name] = time.monotonic() + _patience(ex.response)
                log.warning("%s: %s, resting %.0f s", name, _reason(ex), _patience(ex.response))
        error = BrainError("every Gemini model is out of its quota for now")
        error.rest = max(1, min((self.cool.get(n, 0) for n in names), default=60) - time.monotonic())
        raise error

    def _send(self, name, parts, config, system, patience=20):
        self._usage(1)
        body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": config}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        r = requests.post(
            self.url.format(name),
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            json=body,
            timeout=(4, patience),
            allow_redirects=False,
        )
        r.raise_for_status()
        return "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])

    def think(self, system, user, schema, deep=False):
        return json.loads(
            self._post(
                [{"text": user}],
                {"temperature": 0.3, "responseMimeType": "application/json", "responseSchema": _upper(schema)},
                system,
                deep,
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


def _reason(ex):
    """The service's own words for a refusal, shortened."""
    response = getattr(ex, "response", None)
    if response is None:
        return str(ex)[:160]
    try:
        return f"{response.status_code} {response.json()['error']['message'][:160]}"
    except (ValueError, KeyError, TypeError):
        return str(response.status_code)


def _patience(response):
    """How long to leave a model alone: what the service asks for, an hour once the day is used up."""
    text = response.text if response.content else ""
    if response.status_code == 404 or "PerDay" in text:
        return 3600
    wait = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', text)
    return min(120, float(wait[1]) + 1) if wait else 20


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
                "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 500},
            },
            timeout=(1.5, 45),
        )
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])


GEMINI, QWEN = Gemini(), Qwen()
BRAINS = [GEMINI, QWEN]


def first(system, user, schema, deep=False):
    """(answer, brain name) from the first brain that works, or (None, '').

    `deep` prefers a bigger model, and no small one: our own written questions are better than those of a 4B model.
    """
    for brain in BRAINS:
        if brain.available and (brain.deep or not deep):
            try:
                return brain.ask(system, user, schema, deep), brain.name
            except BrainError:
                continue
    return None, ""

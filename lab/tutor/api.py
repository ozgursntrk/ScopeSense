"""Tutor endpoints. Students only, Practice only, and only the reviewed showcase labs."""

import json
import random
from functools import lru_cache
from pathlib import Path

from django.http import HttpResponse
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from .. import policy, showcase
from ..models import Measurement, Session
from ..views import allowed
from . import (
    agent,
    brains,
    evidence,
    faults,
    game,
    guess,
    lessons,
    oral,
    photo,
    scope,
    speech,
    viva,
)
from .circuits import CIRCUITS
from .tools import Context

PHOTO_LABS = ("rc-lowpass", "diode-halfwave")
VOICE_INDEX = Path(__file__).resolve().parent.parent / "static/bench/voice/index.json"


@lru_cache(maxsize=1)
def voices():
    try:
        return {k: v["seconds"] for k, v in json.loads(VOICE_INDEX.read_text()).items()}
    except (OSError, ValueError):
        return {}


def open_labs(user):
    """Showcase labs this student may explore. Exams and submitted work never appear here."""
    if user.is_staff:
        raise PermissionDenied("The tutor is for student accounts.")
    done = set(
        Session.objects.filter(student=user, submitted_at__isnull=False).values_list("lab_id", flat=True)
    )
    found = {}
    for lab in allowed(user):
        if lab.pk in done or lab.section_links.exists():
            continue
        key = showcase.key_for(lab, showcase.BENCH_KEYS)
        if key in CIRCUITS:
            pol = policy.effective_policy(lab)
            if pol["allow_exploration"] and pol["results_released"]:
                found[key] = lab
    return found


def _settings(circuit, data):
    values = data.get("settings") or {}
    if not isinstance(values, dict):
        raise ValueError("Settings must be an object.")
    try:
        return circuit.settings(values)
    except TypeError as ex:
        raise ValueError("Settings must be numbers.") from ex


def _card(key, lab, user):
    circuit = CIRCUITS[key]
    saved = Measurement.objects.filter(session__student=user, session__lab=lab).order_by("-pk").first()
    return {
        **circuit.describe(),
        "id": lab.pk,
        "course": lab.config.get("course", ""),
        "sim": circuit.run(),
        "preview": circuit.preview(),
        "saved": saved and {"value": saved.value, "status": saved.status},
    }


def _endpoint(view):
    def wrapped(request, *args, **kwargs):
        try:
            if request.method == "POST" and not hasattr(request.data, "get"):
                raise ValueError("Send an object.")
            return view(request, *args, **kwargs)
        except ValueError as ex:
            return Response({"detail": str(ex) or "Check the request."}, status=400)

    wrapped.__name__ = view.__name__
    return wrapped


@api_view(["GET"])
@_endpoint
def home(request):
    labs = open_labs(request.user)
    return Response(
        {
            "name": request.user.first_name or request.user.username,
            "labs": [_card(key, labs[key], request.user) for key in CIRCUITS if key in labs],
            "voices": voices(),
            "game": game.available(),
            "speaks": speech.can_speak(),
            "brain": next((b.name for b in brains.BRAINS if b.available), agent.SOURCE_RULES),
        }
    )


@api_view(["POST"])
@_endpoint
def ask(request, key=None):
    """A question from anywhere. Without a lab open, the tutor can open one."""
    labs, d = open_labs(request.user), request.data
    if key is not None and key not in labs:
        raise PermissionDenied("This lab is not open for practice.")
    circuit = CIRCUITS[key] if key else None
    turns = d.get("turns") if isinstance(d.get("turns"), list) else []
    ctx = Context(
        circuit=circuit,
        values=_settings(circuit, d) if circuit else {},
        pages=[str(p) for p in (labs[key].pages or [])] if key else [],
        question=str(d.get("text") or ""),
        level="engineer" if d.get("level") == "engineer" else "simple",
        turns=[str(t)[:300] for t in turns[-4:]],
        missing=str(d.get("missing") or "")[:120],
        scope=scope.state(d["scope"]) if circuit and d.get("scope") else None,
    )
    result = speech.voiced(agent.answer(ctx))
    if any(a.get("lab") not in (None, *labs) for a in result["actions"]):
        raise PermissionDenied("This lab is not open for practice.")
    return Response(result)


@api_view(["POST"])
@_endpoint
def lab(request, key, action):
    labs, d = open_labs(request.user), request.data
    if key not in labs:
        raise PermissionDenied("This lab is not open for practice.")
    circuit = CIRCUITS[key]
    if action == "simulate":
        values = _settings(circuit, d)
        return Response({"settings": values, **circuit.run(values)})
    if action == "transfer":
        if key != "bjt-bias":
            raise ValueError("Only the transistor lab needs this.")
        return Response(circuit.transfer(_settings(circuit, d)["rc"]))
    if action == "lesson":
        return Response({"steps": lessons.lesson(key, d.get("level"))})
    if action == "check":
        try:
            reading = float(d.get("reading"))
        except (TypeError, ValueError) as ex:
            raise ValueError("Enter a number.") from ex
        if not 0 <= reading <= 100:
            raise ValueError("Enter a voltage between 0 and 100.")
        return Response(evidence.check(circuit, _settings(circuit, d), reading))
    if action == "photo":
        file = request.FILES.get("file")
        if key not in PHOTO_LABS or file is None:
            raise ValueError("Choose a photo of a scope screen, for the filter or the rectifier.")
        if file.size > 12_000_000:
            raise ValueError("Use a photo under 12 MB.")
        raw = file.read()
        if not d.get("volts"):
            return Response(photo.look(raw))
        values = _settings(circuit, {"settings": json.loads(d.get("settings") or "{}")})
        return Response(
            photo.measure(raw, d["volts"], d.get("seconds"), d.get("channel", "yellow"), circuit, values)
        )
    if action == "oral":
        if d.get("question"):
            return Response(oral.listen(key, d["question"], d.get("text", "")))
        return Response({"questions": oral.public(key)})
    if action == "scope":
        values = _settings(circuit, d)
        if d.get("measure"):
            return Response(speech.voiced(scope.measure(circuit, values, scope.state(d.get("state")), d["measure"])))
        if d.get("deal") is not None:
            return Response(speech.voiced(scope.deal(circuit, values, d["deal"])))
        w = scope.waves(circuit, values)
        if d.get("state"):
            return Response({"wrong": scope.look(circuit, w, scope.state(d["state"]))})
        return Response({"waves": w, "power_on": scope.POWER_ON, "tidy": scope.tidy(circuit, w),
                         "measures": [{"id": m[0], "label": m[1]} for m in scope.MEASURES[key]]})  # fmt: skip
    if action == "viva":
        readings = viva.evidence_of(circuit, d.get("readings"), _settings(circuit, d))
        if d.get("question"):
            return Response(speech.voiced(viva.listen(circuit, readings, d["question"], d.get("text", ""), d.get("have"), d.get("names"))))
        return Response(speech.voiced({"questions": viva.public(circuit, readings)}))
    if action == "guess":
        if d.get("points") is None:
            return Response(guess.deal(key, d.get("number", 0)))
        return Response(guess.compare(key, d.get("number", 0), d["points"]))
    if action == "fault":
        token = str(d.get("token") or "")
        if not token:
            return Response(faults.deal(key))
        if d.get("suspect"):
            return Response(faults.accuse(key, token, d["suspect"], d.get("done")))
        return Response(faults.probe(key, token, d.get("probe")))
    raise ValueError("Unknown action.")


@api_view(["POST"])
@_endpoint
def hear(request):
    open_labs(request.user)
    file = request.FILES.get("file")
    if file is None or file.size > 1_500_000:
        raise ValueError("Send one short recording.")
    return Response(speech.hear(file.read()))


@api_view(["POST"])
@_endpoint
def say(request):
    open_labs(request.user)
    text = str(request.data.get("text") or "").strip()[:500]
    if not text or not speech.can_speak():
        raise ValueError("No natural voice is installed.")
    return HttpResponse(speech.speak(text), content_type="audio/wav")


@api_view(["POST"])
@_endpoint
def play(request):
    open_labs(request.user)
    if not game.available():
        raise ValueError("The waveform game needs PyTorch on this computer.")
    d = request.data
    if d.get("token"):
        return Response(game.reveal(str(d["token"]), d.get("round"), d.get("guess")))
    return Response(game.deal(random.SystemRandom().randrange(1_000_000)))

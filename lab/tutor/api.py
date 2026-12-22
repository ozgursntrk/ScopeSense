"""Tutor endpoints. Students only, and Practice only: an open exam never reaches this code."""

import json
import random
from functools import lru_cache
from pathlib import Path

from django.http import HttpResponse
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from ..models import StudyNote
from ..views import allowed
from . import (
    agent,
    brains,
    course,
    evidence,
    faults,
    game,
    guess,
    lessons,
    oral,
    photo,
    scope,
    speech,
    studies,
    study,
    viva,
)
from .circuits import CIRCUITS
from .tools import Context
from .world import World

FIVE_ONLY = ("check", "oral", "viva", "guess", "fault")
VOICE_INDEX = Path(__file__).resolve().parent.parent / "static/bench/voice/index.json"


@lru_cache(maxsize=1)
def voices():
    try:
        return {k: v["seconds"] for k, v in json.loads(VOICE_INDEX.read_text()).items()}
    except (OSError, ValueError):
        return {}


def open_labs(user):
    """Circuits this student may explore. Exams and submitted work never appear here."""
    if user.is_staff:
        raise PermissionDenied("The tutor is for student accounts.")
    return course.open_circuits(user)


def _settings(circuit, data):
    values = data.get("settings") or {}
    if not isinstance(values, dict):
        raise ValueError("Settings must be an object.")
    try:
        return circuit.settings(values)
    except TypeError as ex:
        raise ValueError("Settings must be numbers.") from ex


def _card(key, lab):
    """Everything the lab screen needs to draw one circuit and let it run."""
    circuit = course.circuit_for(key, lab)
    card = {**circuit.describe(), "id": lab.pk, "sim": circuit.run(), "scope": scope.works(circuit), "lesson": key in CIRCUITS or study.as_written(lab), "generator": course.generator(lab)}
    return card if key in CIRCUITS else {**card, "svg": course.sketch(circuit.net)}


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
    if request.user.is_staff:
        raise PermissionDenied("This page is for student accounts.")
    return Response(
        {
            "name": request.user.first_name or request.user.username,
            "labs": course.home(request.user),
            "study": World(request.user).sessions_to_study(),
            "voices": voices(),
            "game": game.available(),
            "speaks": speech.can_speak(),
            "brain": next((b.name for b in brains.BRAINS if b.available), agent.SOURCE_RULES),
        }
    )


@api_view(["GET"])
@_endpoint
def drawing(request, pk):
    """What an exam may show: the circuit itself. No waves, no numbers, no sliders."""
    lab = allowed(request.user).filter(pk=pk).first()
    if request.user.is_staff or lab is None:
        raise PermissionDenied("This lab is not open.")
    circuit = course.LabCircuit(lab)
    shown = {k: v for k, v in circuit.describe().items() if k in ("title", "source", "moving", "wave", "hertz", "elements", "generic")}
    return Response({**shown, "key": f"exam{pk}", "id": pk, "question": "", "params": [], "parts": circuit.parts, "sim": None, "scope": False, "svg": course.sketch(circuit.net), "generator": course.generator(lab)})


@api_view(["POST"])
@_endpoint
def ask(request, key=None):
    """A question from anywhere. Without a lab open, the tutor can open one."""
    labs, d = open_labs(request.user), request.data
    if key is not None and key not in labs:
        raise PermissionDenied("This lab is not open for practice.")
    circuit = course.circuit_for(key, labs[key]) if key else None
    turns = d.get("turns") if isinstance(d.get("turns"), list) else []
    ctx = Context(
        circuit=circuit,
        values=_settings(circuit, d) if circuit else {},
        pages=[str(p) for p in (labs[key].pages or [])] if key else [],
        question=str(d.get("text") or ""),
        level="engineer" if d.get("level") == "engineer" else "simple",
        turns=[str(t)[:300] for t in turns[-8:]],
        missing=str(d.get("missing") or "")[:120],
        scope=scope.state(d["scope"]) if circuit and d.get("scope") else None,
        world=World(request.user),
        page=str(d.get("page") or "")[:12],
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
    circuit = course.circuit_for(key, labs[key])
    if action == "open":
        return Response(_card(key, labs[key]))
    if action == "meaning":
        try:
            return Response(speech.voiced(evidence.meaning(labs[key], int(d.get("idx", -1)), d.get("value"))))
        except TypeError as ex:
            raise ValueError("Choose a reading and a value.") from ex
    if key not in CIRCUITS and action in FIVE_ONLY:
        raise ValueError("Only the five circuits with a longer lesson have this.")
    if action == "simulate":
        values = _settings(circuit, d)
        return Response({"settings": values, **circuit.run(values)})
    if action == "transfer" and key not in CIRCUITS:
        if not circuit.handy:
            raise ValueError("This circuit remembers its past, so a hand can't drive it.")
        return Response(circuit.sweep(_settings(circuit, d)))
    if action == "transfer":
        if key != "bjt-bias":
            raise ValueError("Only the transistor lab needs this.")
        return Response(circuit.transfer(_settings(circuit, d)["rc"]))
    if action == "lesson":
        if key in CIRCUITS:
            return Response({"steps": lessons.lesson(key, d.get("level"))})
        if not study.as_written(labs[key]):
            raise ValueError("This circuit has no lesson yet.")
        return Response(speech.voiced({"steps": studies.lesson(labs[key].title)}))
    if action == "study":
        return Response(speech.voiced(_study(request.user, circuit, labs[key], d)))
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
        if file is None:
            raise ValueError("Choose a photo of a scope screen.")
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
                         "measures": [{"id": m[0], "label": m[1]} for m in scope.measures(circuit)]})  # fmt: skip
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


def _study(user, circuit, lab, d):
    """One guided session. The plan travels with the student as a signed token, answers included."""
    token = d.get("token")
    if token and "text" in d:
        return study.explain(circuit, token, d["text"])
    if token and "value" in d:
        return study.alone(circuit, lab, token, d["value"], d.get("tries"))
    if token and ("points" in d or "pick" in d):
        return study.predict(circuit, token, d.get("points"), d.get("pick"))
    world, note = World(user), StudyNote.objects.filter(student=user, lab=lab).first()
    if d.get("done"):
        return study.finish(user, circuit, lab, world, d["done"] if isinstance(d["done"], dict) else {})
    if d.get("deep"):
        got = study.deep(circuit, lab, world, note)
        return study.pack(circuit, *got) if got else {"steps": []}
    return study.begin(circuit, lab, world.at(circuit.key), note)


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

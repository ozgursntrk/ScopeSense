"""The instructor's first screen: every lab, who has done what, and one switch between Practice and Exam."""

from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from . import assignments, exams, policy
from .analytics import latest, stats
from .models import Experiment, LabAssignment


def _class(assignment, sections):
    """One row per student: how much is measured, how much of it fits, hints, and handed in or not."""
    rows = {}
    for section in sections:
        for s in section.experiment.sessions.select_related("student").prefetch_related("entries"):
            found = latest(s)
            asked = max(sum(p.get("level", 0) for p in s.progress.values()), len(s.help_log or []))
            if not found and not asked and not s.progress and not s.notes:
                continue
            row = rows.setdefault(s.student_id, {"name": s.student.username, "done": 0, "right": 0, "hints": 0, "submitted_at": None})
            row["done"] += len(found)
            row["right"] += sum(v["status"] == "inside" for v in found.values())
            row["hints"] += asked
    for p in assignment.progress_entries.select_related("student").filter(submitted_at__isnull=False):
        row = rows.setdefault(p.student_id, {"name": p.student.username, "done": 0, "right": 0, "hints": 0, "submitted_at": None})
        row["submitted_at"] = p.submitted_at
    return sorted(rows.values(), key=lambda r: r["name"])


def _missed(sections):
    """The reading most students get wrong. That is where the next lecture should start."""
    fields = [
        {"circuit": s.title, "label": f["label"], "wrong": f["outside"], "of": f["total"]}
        for s in sections for f in stats(s.experiment)["fields"] if f["outside"]
    ]  # fmt: skip
    return max(fields, key=lambda f: (f["wrong"], f["wrong"] / f["of"]), default=None)


def card(assignment):
    sections = list(assignment.sections.select_related("experiment").order_by("order", "id"))
    pol = policy.effective_policy(assignment)
    people = _class(assignment, sections)
    return {
        "id": assignment.pk, "title": assignment.title, "number": assignment.config.get("number", ""),
        "mode": pol["mode"], "released": pol["results_released"], "policy": policy.public_policy(pol),
        "published": assignment.published, "archived": assignment.archived,
        "ready": all(s.approved and s.experiment.simulation and not s.incomplete_reason for s in sections),
        "built": str(assignment.config.get("import_key", "")).startswith("built:"),
        "circuits": [s.title for s in sections], "count": sum(len(s.experiment.readings) for s in sections),
        "students": people, "handed_in": sum(bool(p["submitted_at"]) for p in people), "missed": _missed(sections),
    }  # fmt: skip


def switch(assignment, mode, settings):
    """Give a lab as an exam, or open it for practice again.

    A lab that students have worked in keeps its record: they get a new version, and the old one closes.
    """
    if mode not in policy.MODES:
        raise ValueError("Choose practice or exam.")
    wanted = {k: settings[k] for k in ("max_attempts", "max_hints") if k in settings} if mode == "exam" else {}
    updated, _ = assignments.update_assignment(assignment, {"mode": mode, "policy": wanted})
    return assignments.publish_assignment(updated)


def _staff(request):
    if not request.user.is_staff:
        raise PermissionDenied("This page is for instructors.")


@api_view(["GET"])
def home(request):
    _staff(request)
    labs = LabAssignment.objects.filter(author=request.user).order_by("pk")
    cards = [card(a) for a in labs]
    alone = [e for e in Experiment.objects.filter(author=request.user, grouped=False, published=True).order_by("pk") if e.simulation]
    return Response({"name": request.user.first_name or request.user.username, "labs": [c for c in cards if not c["archived"] or c["students"]], "single": [e.title for e in alone]})


@api_view(["GET", "POST"])
def exam(request, action="menu"):
    """The exam builder: the list of circuits, one preview at a time, and the finished exam."""
    _staff(request)
    d = request.data if request.method == "POST" and hasattr(request.data, "get") else {}
    try:
        if request.method == "GET":
            return Response({"labs": exams.menu(request.user)})
        if action == "preview":
            return Response(exams.preview(request.user, d.get("id"), d.get("values")))
        if action == "shuffle":
            return Response(exams.shuffle(request.user, d.get("id")))
        if action == "propose":
            return Response(exams.propose(request.user, d.get("text")))
        if action == "create":
            return Response(card(exams.create(request.user, d)))
        raise ValueError("Unknown action.")
    except (ValueError, TypeError) as ex:
        return Response({"detail": str(ex) or "Check the request."}, status=400)


@api_view(["POST"])
def change(request, pk, action):
    _staff(request)
    lab = LabAssignment.objects.filter(author=request.user, pk=pk).first()
    if lab is None:
        raise PermissionDenied("This is not one of your labs.")
    try:
        if action in policy.MODES:
            lab = switch(lab, action, request.data)
        elif action == "remove":
            exams.remove(lab)
            return Response({"removed": pk})
        elif action in ("release", "hide"):
            if lab.mode != "exam":
                raise ValueError("Only an exam has results to release.")
            assignments.release_assignment(lab, action == "release")
        else:
            raise ValueError("Unknown action.")
    except ValueError as ex:
        return Response({"detail": str(ex)}, status=400)
    return Response(card(lab))

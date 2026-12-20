import json
import os
from functools import wraps
from pathlib import Path

from django.contrib.auth import authenticate
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import AccessToken

from . import assignments, assistant, signals
from .analytics import latest, stats, weekly
from .exchange import read_circuit
from .experiment_cases import run_variants
from .experiment_cases import target as reading_target
from .models import Experiment, Measurement, Session
from .schematic import asc, svg
from .spice import UNITS, SpiceRunner, bounded, change, compare, deck, expected, quantity


class Login(APIView):
    permission_classes = []
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        u = authenticate(
            username=request.data.get("username"), password=request.data.get("password")
        )
        if not u:
            return Response({"detail": "Check your username and password."}, status=401)
        return Response(
            {
                "token": str(AccessToken.for_user(u)),
                "staff": u.is_staff,
                "name": u.username,
            }
        )


def checked(f):
    @wraps(f)
    def wrapped(*args, **kwargs):
        try:
            return f(*args, **kwargs)
        except ValueError as e:
            return Response({"detail": str(e)[:300]}, status=400)
        except (
            KeyError,
            TypeError,
            AttributeError,
            IndexError,
            OverflowError,
            OSError,
        ):
            return Response(
                {"detail": "Check the uploaded file, field names and numeric values."},
                status=400,
            )

    return wrapped


def filedata(req):
    f = req.FILES.get("file")
    if not f or f.size > 12 * 1024 * 1024:
        raise ValueError("Select a file of 12 MB or less.")
    return f.read()


def allowed(u):
    if u.is_staff:
        return Experiment.objects.filter(author=u)
    return (
        Experiment.objects.filter(
            Q(published=True)
            | Q(grouped=True, sessions__student=u)
            | Q(grouped=True, section_links__assignment__progress_entries__student=u)
        )
        .distinct()
    )


def summary(lab):
    return dict(
        id=lab.pk,
        kind="experiment",
        section_count=1,
        course=lab.config.get("course", ""),
        title=lab.title,
        summary=lab.summary,
        mini=lab.simulation["wave"][::6],
        count=len(lab.readings),
        published=lab.published,
        archived=lab.config.get("archived", False),
        frequency=lab.simulation["frequency"],
        updated=lab.updated,
    )


@api_view(["GET"])
def validation(req):
    from .evidence import evidence

    return Response(evidence())


@api_view(["GET"])
def labs(req):
    u = req.user
    # Keep standalone experiments clean; multi-section child experiments live under LabAssignment.
    qs = (
        Experiment.objects.filter(author=u, grouped=False)
        if u.is_staff
        else Experiment.objects.filter(published=True, grouped=False)
    ).order_by("id")
    data = []
    from .catalog import LIBRARY

    rank = {
        LIBRARY[k]["title"]: i
        for i, k in enumerate(
            (
                "ee7",
                "ee8",
                "mit5",
                "ee6",
                "ku",
                "ucb",
                "ee5",
                "mit2",
                "ee2",
                "cu",
                "ee4",
                "ee3",
                "ee1",
            )
        )
    }
    assignment_qs = assignments.allowed_assignments(u).order_by("-updated", "-id")
    assignment_items = [assignments.assignment_summary(a, u) for a in assignment_qs]
    data.extend(assignment_items)
    for lab in sorted(
        qs,
        key=lambda item: rank.get(
            item.title,
            20
            if item.title in ("RC low-pass filter", "Resistive divider", "Diode limiter")
            else -1,
        ),
    ):
        item = summary(lab)
        if u.is_staff:
            item["stats"] = stats(lab)
        else:
            s = lab.sessions.filter(student=u).first()
            item["done"] = len(latest(s)) if s else 0
            item["last"] = s.updated if s else None
            item["fault"] = s.analysis.get("label") if s else None
        data.append(item)
    weekly_qs = Experiment.objects.filter(author=u) if u.is_staff else qs
    return Response(
        {
            "items": data,
            "assignments": assignment_items,
            "weekly": weekly(weekly_qs) if u.is_staff else None,
            "azure": os.getenv("ENABLE_AZURE") == "1",
        }
    )


@api_view(["GET"])
@checked
def assignments_list(req):
    qs = assignments.allowed_assignments(req.user).order_by("-updated", "-id")
    return Response({"items": [assignments.assignment_summary(a, req.user) for a in qs]})


@api_view(["POST"])
@checked
def assignment_create(req):
    if not req.user.is_staff:
        raise PermissionDenied()
    lab_group, duplicate = assignments.create_assignment(req.user, req.data)
    payload = assignments.assignment_detail(lab_group, req.user)
    payload["duplicate"] = duplicate
    return Response(payload)


@api_view(["GET"])
@checked
def assignment_view(req, pk):
    lab_group = get_object_or_404(assignments.allowed_assignments(req.user), pk=pk)
    sec_id = req.query_params.get("section")
    return Response(assignments.assignment_detail(lab_group, req.user, sec_id))


@api_view(["GET"])
@checked
def assignment_section(req, pk, section_pk):
    lab_group = get_object_or_404(assignments.allowed_assignments(req.user), pk=pk)
    return Response(assignments.assignment_detail(lab_group, req.user, section_pk))


@api_view(["POST"])
@checked
def assignment_action(req, pk, action):
    lab_group = get_object_or_404(assignments.allowed_assignments(req.user), pk=pk)
    d = req.data
    if action == "progress":
        if req.user.is_staff:
            raise PermissionDenied()
        return Response(assignments.update_progress(lab_group, req.user, d))
    if action == "report":
        if req.user.is_staff:
            raise PermissionDenied()
        from .report import assignment_report

        return download(assignment_report(lab_group, req.user), "pdf", "application/pdf")
    if not req.user.is_staff:
        raise PermissionDenied()
    if action == "update":
        updated, cloned = assignments.update_assignment(lab_group, d)
        res = assignments.assignment_detail(updated, req.user)
        res["cloned"] = cloned
        return Response(res)
    if action == "section-save":
        updated, sec, cloned = assignments.save_section(lab_group, d)
        res = assignments.assignment_detail(updated, req.user, sec.pk)
        res["cloned"] = cloned
        return Response(res)
    if action == "section-approve":
        sec = assignments.approve_section(
            lab_group, d["section_id"], d.get("approved", True) is not False
        )
        return Response(assignments.assignment_detail(lab_group, req.user, sec.pk))
    if action == "merge-sections":
        updated, cloned = assignments.merge_sections(
            lab_group, d["target_section_id"], d["source_section_id"]
        )
        res = assignments.assignment_detail(updated, req.user)
        res["cloned"] = cloned
        return Response(res)
    if action == "split":
        updated, child, cloned = assignments.split_assignment(
            lab_group, d.get("section_ids") or [], d.get("title", "")
        )
        return Response(
            {
                "assignment": assignments.assignment_detail(updated, req.user),
                "split_lab": assignments.assignment_summary(child, req.user),
                "cloned": cloned,
            }
        )
    if action == "publish":
        published = assignments.publish_assignment(lab_group)
        return Response(assignments.assignment_detail(published, req.user))
    if action == "archive":
        archived = assignments.archive_assignment(lab_group)
        return Response(assignments.assignment_detail(archived, req.user))
    raise ValueError("Unknown assignment operation.")


def student_state(s):
    return dict(
        progress=s.progress,
        analysis=s.analysis,
        bode=s.bode,
        notes=s.notes,
        values=latest(s),
        history=list(s.entries.values("idx", "value", "error", "status", "created")[:80]),
    )


@api_view(["GET"])
@checked
def detail(req, pk):
    lab = get_object_or_404(allowed(req.user), pk=pk)
    result = {
        **summary(lab),
        "netlist": lab.netlist,
        "config": lab.config,
        "readings": with_expected(lab),
        "simulation": lab.simulation,
        "svg": svg(lab.netlist),
        "source": lab.source,
    }
    if req.user.is_staff:
        result.update(questions=lab.questions, stats=stats(lab), pages=lab.pages)
    else:
        s, _ = Session.objects.get_or_create(student=req.user, lab=lab)
        result.update(
            questions=[{"text": q["text"], "unit": q["unit"]} for q in lab.questions],
            **student_state(s),
        )
    return Response(result)


def validate(data, sim):
    """Clean the measurement form and pre-lab questions. Expected values always come from SPICE."""
    fields = []
    for i, item in enumerate(data["readings"], 1):
        key = item["metric"]
        if key not in UNITS:
            raise ValueError(f"Reading {i} needs a supported measurement.")
        try:
            tolerance = bounded(item.get("tolerance", 5), 0.01, 100)
            absolute = bounded(item.get("absolute", 0), 0, 1e6)
        except (TypeError, ValueError) as ex:
            raise ValueError(
                f"Reading {i} needs a tolerance of 0.01–100% and a nonnegative absolute limit."
            ) from ex
        field = dict(
            metric=key,
            label=str(item["label"])[:90],
            unit=UNITS[key],
            tolerance=tolerance,
            absolute=absolute,
        )
        if item.get("frequency") not in (None, ""):
            field["frequency"] = bounded(item["frequency"], 1e-3, 1e9)
        if item.get("setting"):
            field["setting"] = int(item["setting"])
        reading_target(sim, field)
        fields.append(field)
    questions = []
    for q in data.get("questions", []):
        item = {
            k: str(q.get(k) or "")[:900] for k in ("text", "unit", "hint1", "hint2", "solution")
        }
        if q.get("metric") in UNITS:
            # The answer is simulated, never taken from the model or typed by hand.
            item["metric"] = q["metric"]
            if q.get("frequency") not in (None, ""):
                item["frequency"] = bounded(q["frequency"], 1e-3, 1e9)
            item["answer"] = expected(sim, item["metric"], item.get("frequency"))
            item["unit"] = item["unit"] or UNITS[item["metric"]]
        else:
            try:
                item["answer"] = bounded(q.get("answer"), -1e12, 1e12)
            except (TypeError, ValueError) as ex:
                raise ValueError(
                    f"Pre-lab question {len(questions) + 1} needs a numeric answer "
                    "or a simulated metric. Enter one or remove the question."
                ) from ex
        if not item["text"].strip():
            raise ValueError("Every pre-lab question needs text.")
        questions.append(item)
    if not 1 <= len(fields) <= 30 or len(questions) > 25 or not data["title"].strip():
        raise ValueError("Give the experiment a title and 1–30 measurements.")
    return fields, questions


def with_expected(lab):
    """Readings with their simulated target, so clients never recompute it."""
    return [{**f, "expected": reading_target(lab.simulation, f)} for f in lab.readings]


@api_view(["POST"])
@checked
def studio(req, action):
    if not req.user.is_staff:
        raise PermissionDenied()
    d = req.data
    if action == "extract":
        return Response(
            assistant.extract(
                filedata(req),
                d.get("page"),
                d.get("automatic") == "1",
                use_cloud=d.get("provider") == "gemini",
            )
        )
    if action == "preview":
        raw = filedata(req)
        page = int(d.get("page", 1))
        image = (
            assistant.render_page(raw, page) if raw.startswith(b"%PDF") else assistant.picture(raw)
        )
        return Response({"preview": assistant.encode(image)})
    if action == "import-start":
        from .import_jobs import submit

        return Response(
            submit(req.user.pk, filedata(req), d.get("provider", "local"), d.get("refresh") == "1"),
            status=202,
        )
    if action == "import-status":
        from .import_jobs import status

        return Response(status(req.user.pk, d.get("id")))
    if action == "import":
        from .handout import import_handout
        from .local_import import local_handout

        reader = import_handout if d.get("provider") == "gemini" else local_handout
        return Response(reader(filedata(req)))
    if action == "resolve":
        from .experiment_cases import fill
        from .handout import review

        item = d["input"]
        if d.get("recheck") is True:
            return Response(review(item))
        net, cfg = fill(item["netlist"], item.get("config", {}), d.get("values", {}))
        return Response(review({**item, "netlist": net, "config": cfg}))
    if action == "asc":
        return Response(read_circuit(filedata(req), Path(req.FILES["file"].name).suffix.lower()))
    if action == "notes":
        pages = assistant.page_text(filedata(req))
        return Response({"pages": pages})
    if action == "archive":
        lab = get_object_or_404(allowed(req.user), pk=d["id"])
        lab.published = False
        lab.config["archived"] = True
        lab.save()
        return Response({"ok": True})
    if action not in ("simulate", "save"):
        raise ValueError("Unknown operation.")
    net = d["netlist"][:6000]
    config = d["config"]
    result = SpiceRunner().run(net, config)
    result["variants"] = run_variants(net, config, config.get("variants", []))
    config["variants"] = [{"label": v["label"], "values": v["values"]} for v in result["variants"]]
    drawing = svg(net)
    if action == "simulate":
        return Response({"simulation": result, "svg": drawing})
    if d.get("published") and d.get("confirmed") is not True:
        raise ValueError("Review the drawing and approve all connections first.")
    fields, questions = validate(d, result)
    if d.get("id"):
        lab = get_object_or_404(allowed(req.user), pk=d["id"])
        if lab.sessions.exists():
            raise ValueError(
                "Students have opened this version. Save as a new experiment to preserve measurements."
            )
    else:
        lab = Experiment(author=req.user)
    lab.title = d["title"].strip()[:120]
    lab.summary = d.get("summary", "")[:1200]
    lab.netlist = net
    lab.questions = questions
    lab.simulation = result
    lab.readings = fields
    config["positions"] = d.get("positions") or config.get("positions", {})
    config.pop("archived", None)
    lab.config = config
    lab.pages = [str(p)[:6000] for p in d.get("pages", [])[:60]]
    lab.source = d.get("source", "")[:60000]
    lab.published = d.get("published") is True
    lab.save()
    return Response(summary(lab))


def download(data, ext, mime="text/plain"):
    return HttpResponse(
        data,
        content_type=mime,
        headers={"Content-Disposition": f'attachment; filename="ScopeSense.{ext}"'},
    )


def index(data, items):
    i = int(data["idx"])
    if i < 0 or i >= len(items):
        raise ValueError("Invalid row.")
    return i


def prelab(s, lab, d, action):
    idx = index(d, lab.questions)
    q = lab.questions[idx]
    item = s.progress.setdefault(str(idx), {"level": 0, "correct": False, "help": []})
    if action == "answer":
        ans = quantity(d["value"], q["unit"])
        item["correct"] = compare(ans, q["answer"], 3, 1e-12)["status"] == "inside"
        item["value"] = ans
    else:
        if "value" not in item or item["correct"]:
            raise ValueError("Try answering the question first.")
        if item["level"] < 3:
            key = ("hint1", "hint2", "solution")[item["level"]]
            item["help"].append(q[key])
            item["level"] += 1
    s.save(update_fields=["progress", "updated"])
    return item


@api_view(["POST"])
@checked
def act(req, pk, action):
    lab = get_object_or_404(allowed(req.user), pk=pk)
    d = req.data
    ref = lab.simulation
    if action == "transfer":
        from .trace import transfer

        return Response(transfer(filedata(req), json.loads(d["options"])))
    if action == "diagram":
        from resvg_py import svg_to_bytes

        return download(
            svg_to_bytes(
                svg_string=svg(lab.netlist), width=1600, background="white", font_family="Arial"
            ),
            "png",
            "image/png",
        )
    if action == "asc":
        return download(asc(lab.netlist, lab.config.get("positions")), "asc")
    if action == "cir":
        return download(deck(lab.netlist, lab.config, True), "cir")
    if action == "ltspice":
        from .ltspice import simulate

        return Response(simulate(d.get("netlist", lab.netlist), lab.config))
    if action == "tolerances":
        from .tolerances import study

        return Response(study(lab.netlist, lab.config, d))
    if action == "sweep":
        from .spice import sweep

        return Response(sweep(lab.netlist, lab.config, d))
    if action == "whatif":
        return Response(change(lab.netlist, d["name"], str(d["value"]), lab.config))
    if action in ("rebuild", "drawing", "uploadasc"):
        if action == "rebuild":
            draft = assistant.extract(filedata(req))
            draft.pop("questions", None)
            return Response(draft)
        uploaded = (
            read_circuit(filedata(req), Path(req.FILES["file"].name).suffix.lower())
            if action == "uploadasc"
            else {}
        )
        net = uploaded["netlist"] if uploaded else d["netlist"]
        if d.get("export") == "yes":
            return download(asc(net, d.get("positions")), "asc")
        cfg = (
            json.loads(d["config"])
            if isinstance(d.get("config"), str)
            else d.get("config", lab.config)
        )
        return Response(
            {
                "netlist": net,
                "svg": svg(net),
                "simulation": SpiceRunner().run(net, cfg),
                "warnings": uploaded.get("warnings", [])
                + (["Using the approved lab drive and output node."] if uploaded else []),
            }
        )
    if req.user.is_staff:
        raise PermissionDenied()
    s, _ = Session.objects.get_or_create(student=req.user, lab=lab)
    if action in ("hint", "answer"):
        return Response(prelab(s, lab, d, action))
    if action == "measure":
        i = index(d, lab.readings)
        field = lab.readings[i]
        k = field["metric"]
        v = quantity(d["value"], UNITS[k])
        target = reading_target(ref, field)
        r = compare(v, target, field["tolerance"], field.get("absolute", 0), phase=k == "phase")
        with transaction.atomic():
            Measurement.objects.create(
                session=s,
                idx=i,
                **{k: r[k] for k in ("value", "expected", "error", "status")},
            )
            s.save(update_fields=["updated"])
        r["advice"] = (
            []
            if r["status"] == "inside"
            else signals.ADVICE[
                {
                    "dc": "DC offset",
                    "offset": "DC offset",
                    "frequency": "Wrong frequency",
                }.get(k, "Amplitude mismatch")
            ]
        )
        return Response(r)
    if action == "bode":
        freq = bounded(d["frequency"], 0.0001, 1e11)
        gain = bounded(d["gain"], -300, 300)
        s.bode = sorted([p for p in s.bode if p[0] != freq] + [[freq, gain]])[:200]
        s.save(update_fields=["bode", "updated"])
        return Response(s.bode)
    if action == "read":
        return Response(assistant.screen(filedata(req)))
    if action in ("csv", "trace", "confirm"):
        if action == "csv":
            result = signals.analyze(*signals.read_csv(filedata(req)), ref)
        elif action == "trace":
            opt = json.loads(d["options"])
            from .trace import trace_image

            t, y, grid, info = trace_image(filedata(req), opt)
            result = signals.analyze(t, y, ref, opt.get("grounded") is True)
            result["capture"] = info
            if result["metrics"]["frequency"] is None:
                result["warning"] = (
                    "No reliable period. Capture at least two cycles. This trace was not saved."
                )
                return Response(result)
            if (
                opt.get("frequency")
                and abs(result["metrics"]["frequency"] / bounded(opt["frequency"], 1e-10, 1e10) - 1)
                > 0.08
            ):
                result["warning"] = (
                    "Frequency differs by more than 8%. Verify the timebase and channel. This trace was not saved."
                )
                return Response(result)
            result["grid"] = grid
            v = opt.get("vpp")
            if v is not None and abs(result["metrics"]["vpp"] - float(v)) > 0.12 * abs(float(v)):
                result["warning"] = (
                    "Vpp mismatch over 12%. Retake the photo or check the grid and scales. This trace was not saved."
                )
                return Response(result)
        else:
            m = {
                k: bounded(v, -1e9, 1e9)
                for k, v in d.items()
                if k in ("vpp", "frequency", "offset", "rms", "sdiv", "vdiv")
                and v not in ("", None)
            }
            if not any(k in m for k in ("vpp", "frequency", "offset", "rms")):
                raise ValueError("Confirm at least one measurement.")
            if any(m.get(key, 0) < 0 for key in ("vpp", "frequency", "rms", "vdiv", "sdiv")):
                raise ValueError("Only the voltage offset may be negative.")
            label = signals.diagnose(m, ref)
            result = {
                "metrics": m,
                "label": label,
                "advice": signals.ADVICE[label],
                "wave": [],
            }
        result["origin"] = action
        s.analysis = result
        s.save(update_fields=["analysis", "updated"])
        return Response(result)
    if action == "voice":
        return Response({"text": assistant.transcribe(filedata(req))})
    if action == "speak":
        from .integrations import azure

        return download(azure(text=d["text"]), "mp3", "audio/mpeg")
    if action == "ask":
        return Response(assistant.coach(lab, s, d["text"]))
    if action in ("notes", "feedback"):
        s.notes = d["text"].strip()[:5000]
        s.save(update_fields=["notes", "updated"])
        return Response(
            assistant.coach(lab, s, s.notes, True) if action == "feedback" else {"ok": True}
        )
    if action == "report":
        from .report import report

        return download(report(lab, s), "pdf", "application/pdf")
    raise ValueError("Unknown operation.")

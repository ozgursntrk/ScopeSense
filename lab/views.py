import json
import os
from functools import wraps
from pathlib import Path

from django.contrib.auth import authenticate
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import AccessToken

from . import assignments, assistant, policy, showcase, signals
from .analytics import latest, stats, weekly
from .exchange import read_circuit
from .experiment_cases import run_variants
from .experiment_cases import target as reading_target
from .models import AssignmentProgress, Experiment, Measurement, Session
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


def summary(lab, user=None):
    pol = policy.effective_policy(lab)
    hide = user is not None and policy.hide_expected_for(lab, user)
    return dict(
        id=lab.pk,
        kind="experiment",
        section_count=1,
        mode=pol["mode"],
        policy=policy.public_policy(pol, staff=bool(user and user.is_staff)),
        course=lab.config.get("course", ""),
        title=lab.title,
        summary=lab.summary,
        mini=[] if hide else lab.simulation["wave"][::6],
        count=len(lab.readings),
        published=lab.published,
        archived=lab.config.get("archived", False),
        frequency=lab.simulation["frequency"],
        updated=lab.updated,
        showcase_key=showcase.key_for(lab),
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
        item = summary(lab, user=u)
        if u.is_staff:
            item["stats"] = stats(lab)
        else:
            s = lab.sessions.filter(student=u).first()
            hide = policy.hide_expected_for(lab, u)
            item["done"] = len(latest(s)) if s else 0
            item["last"] = s.updated if s else None
            item["submitted_at"] = s.submitted_at if s else None
            item["fault"] = None if hide else (s.analysis.get("label") if s else None)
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

        hide = policy.hide_expected_for(lab_group, req.user)
        return download(
            assignment_report(lab_group, req.user, hide_expected=hide), "pdf", "application/pdf"
        )
    if not req.user.is_staff:
        raise PermissionDenied()
    if action == "release":
        released = assignments.release_assignment(lab_group, d.get("released", True) is not False)
        return Response(assignments.assignment_detail(released, req.user))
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
    pol = policy.effective_policy(lab)
    hide = policy.hide_expected_for(lab, req.user)
    result = {
        **summary(lab, user=req.user),
        "netlist": lab.netlist,
        "config": lab.config,
        "readings": policy.redact_readings(lab.readings) if hide else with_expected(lab),
        "simulation": policy.redact_simulation(lab.simulation) if hide else lab.simulation,
        "svg": svg(lab.netlist),
        "source": lab.source,
    }
    if req.user.is_staff:
        result.update(questions=lab.questions, stats=stats(lab), pages=lab.pages)
    else:
        s, _ = Session.objects.get_or_create(student=req.user, lab=lab)
        state = student_state(s)
        if hide:
            state = policy.redact_student_state(state, s, pol)
        else:
            state["submitted_at"] = s.submitted_at
            state["help_used"] = len(s.help_log or [])
        result.update(
            questions=[{"text": q["text"], "unit": q["unit"]} for q in lab.questions],
            **state,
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
            submit(
                req.user.pk,
                filedata(req),
                d.get("provider", "local"),
                d.get("refresh") == "1",
                quality=d.get("quality", "accurate"),
            ),
            status=202,
        )
    if action == "import-status":
        from .import_jobs import status

        return Response(status(req.user.pk, d.get("id")))
    if action == "import":
        from .handout import import_handout
        from .local_import import local_handout

        prov = d.get("provider", "local")
        if prov in ("gemini", "openai_compat"):
            return Response(
                import_handout(filedata(req), quality=d.get("quality", "accurate"), provider=prov)
            )
        return Response(local_handout(filedata(req)))
    if action == "resolve":
        from .experiment_cases import fill
        from .handout import review

        raw_item = d.get("input")
        if not isinstance(raw_item, dict):
            raise ValueError("Missing circuit review input.")
        item = dict(raw_item)
        if isinstance(d.get("graph"), dict) and not isinstance(item.get("graph"), dict):
            item["graph"] = d["graph"]
        if d.get("recheck") is True:
            return Response(review(item))
        answers = d.get("values") if isinstance(d.get("values"), dict) else {}
        net, cfg = fill(item["netlist"], item.get("config", {}), answers, partial=True)
        res = review({**item, "netlist": net, "config": cfg})
        # Preserve submitted values on any still-missing card so the UI never loses typed inputs
        if res.get("missing"):
            res["values"] = {k: str(v) for k, v in answers.items() if str(v).strip()}
        return Response(res)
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
    if action == "release":
        lab = get_object_or_404(allowed(req.user), pk=d["id"])
        pol = policy.normalize_policy(lab.mode, lab.policy)
        pol["results_released"] = d.get("released", True) is not False
        lab.policy = pol
        lab.save(update_fields=["policy", "updated"])
        return Response(summary(lab, user=req.user))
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
    pol = policy.normalize_policy(d.get("mode", lab.mode), d.get("policy", lab.policy))
    lab.mode = pol["mode"]
    lab.policy = pol
    lab.published = d.get("published") is True
    lab.save()
    return Response(summary(lab, user=req.user))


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


def _exam_submitted(lab, session):
    if session.submitted_at is not None:
        return True
    if lab.grouped:
        link = lab.section_links.select_related("assignment").first()
        if link is not None:
            return AssignmentProgress.objects.filter(
                assignment=link.assignment, student=session.student, submitted_at__isnull=False
            ).exists()
    return False


def prelab(s, lab, d, action, pol, locked):
    idx = index(d, lab.questions)
    q = lab.questions[idx]
    item = s.progress.setdefault(str(idx), {"level": 0, "correct": False, "help": [], "attempts": 0})
    if locked and _exam_submitted(lab, s):
        raise ValueError("This exam has already been submitted.")
    if action == "answer":
        max_attempts = pol["max_attempts"]
        attempts = int(item.get("attempts", 0))
        if max_attempts > 0 and attempts >= max_attempts:
            raise ValueError(f"Attempt limit ({max_attempts}) reached for this question.")
        ans = quantity(d["value"], q["unit"])
        item["correct"] = compare(ans, q["answer"], 3, 1e-12)["status"] == "inside"
        item["value"] = ans
        item["attempts"] = attempts + 1
    else:
        if pol["ai_mode"] == "disabled" or pol["max_hints"] <= 0:
            raise PermissionDenied("Hints are disabled for this lab.")
        max_level = min(pol["max_hints"], 2 if locked else 3)
        if not locked and ("value" not in item or item["correct"]):
            raise ValueError("Try answering the question first.")
        if item["level"] >= max_level:
            raise ValueError("No more hints available for this question.")
        if locked:
            # Exam mode NEVER advances to index 2 ("solution").
            approved = pol.get("approved_hints") or []
            hint_text = (
                approved[item["level"]]
                if item["level"] < len(approved)
                else q.get(("hint1", "hint2")[item["level"]])
                or "Review the circuit laws and units carefully."
            )
        else:
            key = ("hint1", "hint2", "solution")[item["level"]]
            hint_text = q[key]
        item["help"].append(hint_text)
        item["level"] += 1
        policy.log_help_event(s, "prelab_hint", f"Q{idx + 1} level {item['level']}")
    s.save(update_fields=["progress", "updated"])
    if locked:
        return {
            "level": item["level"],
            "help": list(item["help"]),
            "value": item.get("value"),
            "attempts": item.get("attempts", 0),
            "submitted": "value" in item,
            "max_hints": min(pol["max_hints"], 2),
            "max_attempts": pol["max_attempts"],
        }
    return item


@api_view(["POST"])
@checked
def act(req, pk, action):
    lab = get_object_or_404(allowed(req.user), pk=pk)
    d = req.data
    ref = lab.simulation
    pol = policy.effective_policy(lab)
    locked = policy.is_exam_locked(lab, req.user)
    hide = policy.hide_expected_for(lab, req.user)

    if not req.user.is_staff and locked and action in policy.EXPLORATION_ACTIONS and not pol["allow_exploration"]:
        raise PermissionDenied("Simulator exploration tools are disabled during Exam mode.")

    if action == "transfer":
        if not req.user.is_staff and locked and not pol["allow_photo_metrics"]:
            raise PermissionDenied("Automatic oscilloscope measurement is disabled in this exam.")
        from .trace import transfer

        return Response(transfer(filedata(req), json.loads(d["options"])))
    if action in (
        "scope-channels",
        "scope-transfer",
        "bode-analyze",
        "bode-compare",
        "bode-sweep",
        "bode-load",
        "bode-save",
        "bode-report",
    ):
        from . import bode_persistence, bode_reports, bode_service

        if action not in ("bode-load", "bode-report") and not req.user.is_staff and locked:
            existing = Session.objects.filter(student=req.user, lab=lab).first()
            if _exam_submitted(lab, existing or Session(student=req.user, lab=lab)):
                raise ValueError("This exam has already been submitted.")
        if action == "bode-load":
            return Response(
                bode_persistence.load_session(lab, req.user, d, hide_theory=hide)
            )
        if action == "bode-save":
            try:
                return Response(
                    bode_persistence.save_session(lab, req.user, d, hide_theory=hide)
                )
            except bode_persistence.RevisionConflict as conflict:
                return Response(
                    {
                        "detail": str(conflict),
                        "conflict": True,
                        "current_revision": conflict.current_revision,
                        "current_state": conflict.current_state,
                        "current_saved_at": conflict.current_saved_at,
                    },
                    status=409,
                )
        if action == "bode-report":
            report_format = str(d.get("format", "json")).strip().lower()
            context_source = d.get("context") if isinstance(d.get("context"), dict) else d
            if "state" in d:
                if not isinstance(d.get("state"), dict):
                    raise ValueError("Bode Studio report state must be an object.")
                state = bode_persistence.clean_state(
                    d["state"], compute_analysis=False
                )
            else:
                state, _ = bode_persistence.load_saved_state(lab, req.user, context_source)
                if state is None:
                    raise ValueError(
                        "No saved Bode Studio session is available to export."
                    )
            assignment, section, context_key = bode_persistence.resolve_context(
                lab, req.user, context_source
            )
            context = bode_persistence.context_payload(
                lab, assignment, section, context_key
            )
            theory_ac = None if hide else (ref.get("ac") if isinstance(ref, dict) else None)
            report = bode_reports.build_report(
                lab,
                req.user,
                state,
                context=context,
                hide_theory=hide,
                theory_ac=theory_ac,
                policy_info=policy.public_policy(pol, staff=bool(req.user.is_staff)),
            )
            content, content_type, extension, inline = bode_reports.render_report(
                report, report_format
            )
            disposition = "inline" if inline else "attachment"
            return HttpResponse(
                content,
                content_type=content_type,
                headers={
                    "Content-Disposition": (
                        f'{disposition}; filename="ScopeSense-Bode-Report.{extension}"'
                    )
                },
            )
        if action == "scope-channels":
            return Response(bode_service.discover_channels(filedata(req)))
        if action == "scope-transfer":
            if not req.user.is_staff and locked and not pol["allow_photo_metrics"]:
                raise PermissionDenied("Automatic oscilloscope measurement is disabled in this exam.")
            return Response(
                bode_service.analyze_csv_transfer(
                    filedata(req), d.get("input_channel"), d.get("output_channel")
                )
            )
        theory_ac = None if hide else (ref.get("ac") if isinstance(ref, dict) else None)
        if action == "bode-sweep":
            if not req.user.is_staff and locked and not pol["allow_photo_metrics"]:
                raise PermissionDenied("Automatic oscilloscope measurement is disabled in this exam.")
            uploads = req.FILES.getlist("files") or req.FILES.getlist("file")
            return Response(
                bode_service.sweep_csv_measurements(
                    uploads,
                    input_channel=d.get("input_channel"),
                    output_channel=d.get("output_channel"),
                    frequencies=d.get("frequencies"),
                    circuit_type=d.get("circuit_type", "auto"),
                    theory_ac=theory_ac,
                    hide_theory=hide,
                    **bode_service.tolerance_options(d),
                )
            )
        return Response(
            bode_service.analyze_measurements(
                d,
                theory_ac=theory_ac,
                hide_theory=hide,
                compare=action == "bode-compare",
            )
        )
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
    if action == "submit":
        if s.submitted_at is None:
            s.submitted_at = timezone.now()
            s.save(update_fields=["submitted_at", "updated"])
        return Response({"submitted_at": s.submitted_at})
    if action in ("hint", "answer"):
        return Response(prelab(s, lab, d, action, pol, locked))
    if action == "measure":
        if locked and _exam_submitted(lab, s):
            raise ValueError("This exam has already been submitted.")
        i = index(d, lab.readings)
        attempts = Measurement.objects.filter(session=s, idx=i).count()
        if pol["max_attempts"] > 0 and attempts >= pol["max_attempts"]:
            raise ValueError(f"Attempt limit ({pol['max_attempts']}) reached for this reading.")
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
        if hide:
            return Response(
                {
                    "value": r["value"],
                    "status": "recorded",
                    "attempts": attempts + 1,
                    "max_attempts": pol["max_attempts"],
                    "advice": [],
                }
            )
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
        r["attempts"] = attempts + 1
        return Response(r)
    if action == "bode":
        if locked and _exam_submitted(lab, s):
            raise ValueError("This exam has already been submitted.")
        freq = bounded(d["frequency"], 0.0001, 1e11)
        gain = bounded(d["gain"], -300, 300)
        s.bode = sorted([p for p in s.bode if p[0] != freq] + [[freq, gain]])[:200]
        s.save(update_fields=["bode", "updated"])
        return Response(s.bode)
    if action == "read":
        if locked and not pol["allow_photo_metrics"]:
            from PIL import Image

            from .vision import locate

            sc = locate(filedata(req))
            return Response(
                {
                    "style": sc.style,
                    "divx": sc.divisions[0],
                    "divy": sc.divisions[1],
                    "capture_only": True,
                    "message": "Exam mode: automatic instrument readout is disabled. Read scales and values directly from the oscilloscope.",
                    "preview": assistant.encode(Image.fromarray(sc.panel)),
                }
            )
        return Response(assistant.screen(filedata(req)))
    if action in ("csv", "trace", "confirm"):
        if locked and _exam_submitted(lab, s):
            raise ValueError("This exam has already been submitted.")
        if action == "trace" and locked and not pol["allow_photo_metrics"]:
            raise PermissionDenied("Automatic trace extraction is disabled in this exam.")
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
        if locked:
            if pol["allow_photo_metrics"]:
                return Response(
                    {
                        "origin": action,
                        "status": "recorded",
                        "metrics": result.get("metrics") or {},
                        "wave": result.get("wave") or [],
                        "capture": result.get("capture"),
                    }
                )
            return Response(
                {
                    "origin": action,
                    "status": "recorded",
                    "capture_only": True,
                    "wave": result.get("wave") or [] if action == "csv" else [],
                }
            )
        return Response(result)
    if action == "voice":
        return Response({"text": assistant.transcribe(filedata(req))})
    if action == "speak":
        from .integrations import azure

        return download(azure(text=d["text"]), "mp3", "audio/mpeg")
    if action == "ask":
        if locked and (pol["ai_mode"] == "disabled" or pol["max_hints"] <= 0):
            raise PermissionDenied("The AI assistant is disabled for this exam.")
        if locked:
            used_ai = sum(1 for ev in (s.help_log or []) if ev.get("kind") == "assistant")
            if used_ai >= pol["max_hints"]:
                raise ValueError(f"Exam hint limit ({pol['max_hints']}) reached.")
            policy.log_help_event(s, "assistant", str(d.get("text", ""))[:180])
        return Response(
            assistant.coach(
                lab,
                s,
                d["text"],
                exam_locked=locked,
                approved_hints=pol.get("approved_hints") or (),
            )
        )
    if action in ("notes", "feedback"):
        if locked and _exam_submitted(lab, s):
            raise ValueError("This exam has already been submitted.")
        if action == "feedback" and locked and pol["ai_mode"] == "disabled":
            raise PermissionDenied("AI feedback is disabled for this exam.")
        s.notes = d["text"].strip()[:5000]
        s.save(update_fields=["notes", "updated"])
        if action == "feedback":
            if locked:
                policy.log_help_event(s, "feedback", "Requested interpretation feedback")
            return Response(
                assistant.coach(
                    lab,
                    s,
                    s.notes,
                    True,
                    exam_locked=locked,
                    approved_hints=pol.get("approved_hints") or (),
                )
            )
        return Response({"ok": True})
    if action == "report":
        from .report import report

        return download(report(lab, s, hide_expected=hide), "pdf", "application/pdf")
    raise ValueError("Unknown operation.")

"""Multi-section LabAssignment service: one PDF handout -> one ordered lab with sections."""

from copy import deepcopy

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .analytics import latest, stats
from .experiment_cases import run_variants
from .models import AssignmentProgress, Experiment, LabAssignment, LabSection, Session
from .policy import (
    effective_policy,
    hide_expected_for,
    normalize_policy,
    public_policy,
    redact_readings,
    redact_simulation,
    redact_student_state,
)
from .schematic import svg
from .spice import UNITS, SpiceRunner, bounded, expected

MAX_SECTIONS = 30


def allowed_assignments(user):
    if user.is_staff:
        return LabAssignment.objects.filter(author=user)
    return (
        LabAssignment.objects.filter(
            Q(published=True, archived=False)
            | Q(progress_entries__student=user)
            | Q(sections__experiment__sessions__student=user)
        )
        .distinct()
    )


def has_student_activity(assignment):
    return (
        assignment.progress_entries.exists()
        or Session.objects.filter(lab__section_links__assignment=assignment).exists()
    )


def _clean_draft_readings(raw_readings):
    out = []
    for item in (raw_readings or [])[:30]:
        if not isinstance(item, dict):
            continue
        key = item.get("metric")
        if key not in UNITS:
            continue
        entry = {
            "metric": key,
            "label": str(item.get("label") or key)[:90],
            "unit": UNITS[key],
            "tolerance": float(item.get("tolerance") or 5),
            "absolute": float(item.get("absolute") or 0),
        }
        if item.get("frequency") not in (None, ""):
            try:
                entry["frequency"] = float(item["frequency"])
            except (TypeError, ValueError):
                pass
        if item.get("setting"):
            try:
                entry["setting"] = int(item["setting"])
            except (TypeError, ValueError):
                pass
        out.append(entry)
    return out or [{"metric": "vpp", "label": "Output swing", "unit": "V", "tolerance": 5, "absolute": 0}]


def _clean_draft_questions(raw_questions):
    out = []
    for q in (raw_questions or [])[:25]:
        if not isinstance(q, dict) or not str(q.get("text") or "").strip():
            continue
        item = {
            k: str(q.get(k) or "")[:900] for k in ("text", "unit", "hint1", "hint2", "solution")
        }
        if q.get("metric") in UNITS:
            item["metric"] = q["metric"]
            if q.get("frequency") not in (None, ""):
                try:
                    item["frequency"] = float(q["frequency"])
                except (TypeError, ValueError):
                    pass
        elif q.get("answer") not in (None, ""):
            try:
                item["answer"] = float(q["answer"])
            except (TypeError, ValueError):
                pass
        out.append(item)
    return out


def _build_experiment_payload(sec_data, source_text, pages):
    """Simulate and validate a section if complete, or preserve as incomplete draft."""
    from .views import validate

    title = str(sec_data.get("title") or sec_data.get("figure") or "Section").strip()[:120]
    summary = str(sec_data.get("summary") or "")[:1200]
    net = str(sec_data.get("netlist") or "")[:6000]
    cfg = deepcopy(sec_data.get("config") or {})
    if not isinstance(cfg, dict):
        cfg = {}
    reason = str(sec_data.get("incomplete_reason") or "").strip()[:500]
    raw_readings = sec_data.get("readings") or [
        {"metric": "vpp", "label": "Output swing", "tolerance": 5}
    ]
    raw_questions = sec_data.get("questions") or []

    if reason or not net.strip():
        return {
            "title": title,
            "summary": summary,
            "netlist": net,
            "config": cfg,
            "readings": _clean_draft_readings(raw_readings),
            "questions": _clean_draft_questions(raw_questions),
            "simulation": {},
            "source": str(sec_data.get("source") or source_text)[:60000],
            "pages": [str(p)[:6000] for p in (sec_data.get("pages") or pages)[:60]],
            "incomplete_reason": reason or "Circuit netlist is incomplete and needs review.",
        }

    try:
        result = SpiceRunner().run(net, cfg)
        result["variants"] = run_variants(net, cfg, cfg.get("variants", []))
        cfg["variants"] = [
            {"label": v["label"], "values": v["values"]} for v in result["variants"]
        ]
        fields, questions = validate(
            {"title": title, "readings": raw_readings, "questions": raw_questions},
            result,
        )
    except (ValueError, TypeError, KeyError) as ex:
        return {
            "title": title,
            "summary": summary,
            "netlist": net,
            "config": cfg,
            "readings": _clean_draft_readings(raw_readings),
            "questions": _clean_draft_questions(raw_questions),
            "simulation": {},
            "source": str(sec_data.get("source") or source_text)[:60000],
            "pages": [str(p)[:6000] for p in (sec_data.get("pages") or pages)[:60]],
            "incomplete_reason": str(ex)[:500],
        }

    return {
        "title": title,
        "summary": summary,
        "netlist": net,
        "config": cfg,
        "readings": fields,
        "questions": questions,
        "simulation": result,
        "source": str(sec_data.get("source") or source_text)[:60000],
        "pages": [str(p)[:6000] for p in (sec_data.get("pages") or pages)[:60]],
        "incomplete_reason": "",
    }


def _clean_page(val):
    if val in (None, ""):
        return None
    n = int(val)
    if not 1 <= n <= 500:
        raise ValueError("Source page must be between 1 and 500.")
    return n


@transaction.atomic
def create_assignment(user, data):
    """Create a multi-section lab draft in one transaction; idempotent on import_key."""
    title = str(data.get("title") or "").strip()[:160]
    if not title:
        raise ValueError("Give the lab assignment a title.")
    sections_data = data.get("sections")
    if not isinstance(sections_data, list) or not 1 <= len(sections_data) <= MAX_SECTIONS:
        raise ValueError(f"Include between 1 and {MAX_SECTIONS} sections.")

    import_key = str(data.get("import_key") or "").strip()[:128]
    if import_key:
        for existing in LabAssignment.objects.filter(author=user).order_by("-id"):
            if existing.config.get("import_key") == import_key:
                return existing, True

    source_text = str(data.get("source") or "")[:60000]
    pages = [str(p)[:6000] for p in (data.get("pages") or [])[:60]]
    cfg = deepcopy(data.get("config") or {})
    if not isinstance(cfg, dict):
        cfg = {}
    if data.get("course") is not None:
        cfg["course"] = str(data.get("course") or "")[:80]
    if data.get("steps") is not None:
        cfg["steps"] = data.get("steps")[:80]
    if import_key:
        cfg["import_key"] = import_key

    pol = normalize_policy(data.get("mode", "practice"), data.get("policy"))
    assignment = LabAssignment.objects.create(
        author=user,
        title=title,
        summary=str(data.get("summary") or "")[:1200],
        source=source_text,
        pages=pages,
        config=cfg,
        mode=pol["mode"],
        policy=pol,
        published=False,
        archived=False,
    )

    for order, sec_data in enumerate(sections_data):
        if not isinstance(sec_data, dict):
            raise ValueError(f"Section {order + 1} must be an object.")
        payload = _build_experiment_payload(sec_data, source_text, pages)
        exp = Experiment.objects.create(
            author=user,
            title=payload["title"],
            summary=payload["summary"],
            source=payload["source"],
            pages=payload["pages"],
            netlist=payload["netlist"],
            config=payload["config"],
            questions=payload["questions"],
            readings=payload["readings"],
            simulation=payload["simulation"],
            mode=pol["mode"],
            policy=pol,
            published=False,
            grouped=True,
        )
        LabSection.objects.create(
            assignment=assignment,
            experiment=exp,
            order=order,
            title=str(sec_data.get("title") or payload["title"])[:160],
            figure=str(sec_data.get("figure") or "")[:120],
            source_page=_clean_page(sec_data.get("page", sec_data.get("source_page"))),
            required=sec_data.get("required", True) is not False,
            approved=False,
            incomplete_reason=payload["incomplete_reason"],
        )

    return assignment, False


@transaction.atomic
def clone_assignment_for_edit(assignment):
    """Clone an assignment with student sessions into a fresh editable draft revision."""
    old_cfg = deepcopy(assignment.config or {})
    old_cfg.pop("import_key", None)
    old_cfg["revision_of"] = assignment.pk
    old_cfg["revision"] = int(old_cfg.get("revision", 1)) + 1

    new_assignment = LabAssignment.objects.create(
        author=assignment.author,
        title=assignment.title,
        summary=assignment.summary,
        source=assignment.source,
        pages=deepcopy(assignment.pages),
        config=old_cfg,
        mode=assignment.mode,
        policy=deepcopy(assignment.policy),
        published=False,
        archived=False,
    )
    section_map = {}
    for sec in assignment.sections.select_related("experiment").order_by("order", "id"):
        old_exp = sec.experiment
        new_exp = Experiment.objects.create(
            author=old_exp.author,
            title=old_exp.title,
            summary=old_exp.summary,
            source=old_exp.source,
            pages=deepcopy(old_exp.pages),
            netlist=old_exp.netlist,
            config=deepcopy(old_exp.config),
            questions=deepcopy(old_exp.questions),
            readings=deepcopy(old_exp.readings),
            simulation=deepcopy(old_exp.simulation),
            mode=assignment.mode,
            policy=deepcopy(assignment.policy),
            published=False,
            grouped=True,
        )
        new_sec = LabSection.objects.create(
            assignment=new_assignment,
            experiment=new_exp,
            order=sec.order,
            title=sec.title,
            figure=sec.figure,
            source_page=sec.source_page,
            required=sec.required,
            approved=sec.approved,
            incomplete_reason=sec.incomplete_reason,
        )
        section_map[sec.pk] = new_sec
    return new_assignment, section_map


def _reindex_sections(assignment):
    for idx, sec in enumerate(assignment.sections.order_by("order", "id")):
        if sec.order != idx:
            sec.order = idx
            sec.save(update_fields=["order"])


@transaction.atomic
def update_assignment(assignment, data):
    """Update assignment metadata and section ordering/renames/deletions/additions."""
    section_map = None
    cloned = False
    if has_student_activity(assignment):
        assignment, section_map = clone_assignment_for_edit(assignment)
        cloned = True

    def map_id(raw_id):
        sid = int(raw_id)
        return section_map[sid].pk if section_map and sid in section_map else sid

    if "title" in data:
        title = str(data["title"] or "").strip()[:160]
        if not title:
            raise ValueError("Give the lab assignment a title.")
        assignment.title = title
    if "summary" in data:
        assignment.summary = str(data["summary"] or "")[:1200]
    if "course" in data:
        cfg = deepcopy(assignment.config or {})
        cfg["course"] = str(data["course"] or "")[:80]
        assignment.config = cfg
    if "mode" in data or "policy" in data:
        pol = normalize_policy(
            data.get("mode", assignment.mode),
            data.get("policy", assignment.policy),
        )
        assignment.mode = pol["mode"]
        assignment.policy = pol
        for sec in assignment.sections.select_related("experiment"):
            sec.experiment.mode = pol["mode"]
            sec.experiment.policy = pol
            sec.experiment.save(update_fields=["mode", "policy"])

    sections_by_id = {s.pk: s for s in assignment.sections.select_related("experiment")}

    remove_ids = {map_id(x) for x in (data.get("remove_ids") or [])}
    if remove_ids:
        remaining = len(sections_by_id) - len(remove_ids & set(sections_by_id))
        if remaining < 1:
            raise ValueError("A lab assignment must keep at least one section.")
        for sid in remove_ids:
            sec = sections_by_id.pop(sid, None)
            if sec:
                exp = sec.experiment
                sec.delete()
                if exp.grouped and not exp.section_links.exists() and not exp.sessions.exists():
                    exp.delete()

    for patch in data.get("sections") or []:
        if not isinstance(patch, dict) or "id" not in patch:
            continue
        sec = sections_by_id.get(map_id(patch["id"]))
        if not sec:
            continue
        changed = []
        if "title" in patch:
            t = str(patch["title"] or "").strip()[:160]
            if t:
                sec.title = t
                changed.append("title")
        if "figure" in patch:
            sec.figure = str(patch["figure"] or "")[:120]
            changed.append("figure")
        if "source_page" in patch or "page" in patch:
            sec.source_page = _clean_page(patch.get("source_page", patch.get("page")))
            changed.append("source_page")
        if "required" in patch:
            sec.required = bool(patch["required"])
            changed.append("required")
        if changed:
            sec.save(update_fields=changed)

    if data.get("add_section"):
        if len(sections_by_id) >= MAX_SECTIONS:
            raise ValueError(f"Keep at most {MAX_SECTIONS} sections per lab.")
        sec_data = data["add_section"]
        payload = _build_experiment_payload(sec_data, assignment.source, assignment.pages)
        exp = Experiment.objects.create(
            author=assignment.author,
            title=payload["title"],
            summary=payload["summary"],
            source=payload["source"],
            pages=payload["pages"],
            netlist=payload["netlist"],
            config=payload["config"],
            questions=payload["questions"],
            readings=payload["readings"],
            simulation=payload["simulation"],
            published=False,
            grouped=True,
        )
        new_sec = LabSection.objects.create(
            assignment=assignment,
            experiment=exp,
            order=len(sections_by_id),
            title=str(sec_data.get("title") or payload["title"])[:160],
            figure=str(sec_data.get("figure") or "")[:120],
            source_page=_clean_page(sec_data.get("page", sec_data.get("source_page"))),
            required=sec_data.get("required", True) is not False,
            approved=False,
            incomplete_reason=payload["incomplete_reason"],
        )
        sections_by_id[new_sec.pk] = new_sec

    if data.get("order"):
        ordered_ids = [map_id(x) for x in data["order"]]
        pos = 0
        seen = set()
        for sid in ordered_ids:
            sec = sections_by_id.get(sid)
            if sec and sid not in seen:
                sec.order = pos
                sec.save(update_fields=["order"])
                seen.add(sid)
                pos += 1
        for sid, sec in sorted(sections_by_id.items(), key=lambda kv: (kv[1].order, kv[0])):
            if sid not in seen:
                sec.order = pos
                sec.save(update_fields=["order"])
                pos += 1
    else:
        _reindex_sections(assignment)

    assignment.save()
    return assignment, cloned


@transaction.atomic
def save_section(assignment, data):
    """Edit, re-simulate and optionally approve one section inside an assignment."""
    from .views import validate

    cloned = False
    raw_sid = int(data["section_id"])
    if has_student_activity(assignment):
        assignment, section_map = clone_assignment_for_edit(assignment)
        cloned = True
        if raw_sid not in section_map:
            raise ValueError("Section not found.")
        sec = section_map[raw_sid]
    else:
        sec = assignment.sections.select_related("experiment").filter(pk=raw_sid).first()
        if not sec:
            raise ValueError("Section not found.")

    exp = sec.experiment
    net = str(data.get("netlist", exp.netlist))[:6000]
    cfg = deepcopy(data.get("config", exp.config) or {})
    if not isinstance(cfg, dict):
        cfg = {}
    title = str(data.get("title", sec.title)).strip()[:160]
    if not title:
        raise ValueError("Give the section a title.")

    allow_incomplete = data.get("allow_incomplete") is True
    approve = data.get("approved") is True

    try:
        result = SpiceRunner().run(net, cfg)
        result["variants"] = run_variants(net, cfg, cfg.get("variants", []))
        cfg["variants"] = [
            {"label": v["label"], "values": v["values"]} for v in result["variants"]
        ]
        fields, questions = validate(
            {
                "title": title,
                "readings": data.get("readings", exp.readings),
                "questions": data.get("questions", exp.questions),
            },
            result,
        )
        incomplete_reason = ""
    except (ValueError, TypeError, KeyError) as ex:
        if approve or not allow_incomplete:
            raise ValueError(str(ex)) from ex
        result = {}
        fields = _clean_draft_readings(data.get("readings", exp.readings))
        questions = _clean_draft_questions(data.get("questions", exp.questions))
        incomplete_reason = str(ex)[:500]

    if approve and data.get("confirmed") is not True:
        raise ValueError("Review the drawing and confirm connections before approving this section.")

    exp.title = title[:120]
    exp.summary = str(data.get("summary", exp.summary))[:1200]
    exp.netlist = net
    cfg["positions"] = data.get("positions") or cfg.get("positions", {})
    exp.config = cfg
    exp.readings = fields
    exp.questions = questions
    exp.simulation = result
    exp.source = str(data.get("source", exp.source))[:60000]
    if "pages" in data:
        exp.pages = [str(p)[:6000] for p in (data.get("pages") or [])[:60]]
    exp.save()

    sec.title = title
    if "figure" in data:
        sec.figure = str(data.get("figure") or "")[:120]
    if "source_page" in data or "page" in data:
        sec.source_page = _clean_page(data.get("source_page", data.get("page")))
    if "required" in data:
        sec.required = bool(data["required"])
    sec.incomplete_reason = incomplete_reason
    sec.approved = approve and not incomplete_reason
    sec.save()
    assignment.save(update_fields=["updated"])
    return assignment, sec, cloned


@transaction.atomic
def approve_section(assignment, section_id, approved=True):
    sec = assignment.sections.select_related("experiment").filter(pk=int(section_id)).first()
    if not sec:
        raise ValueError("Section not found.")
    if approved:
        if sec.incomplete_reason or not sec.experiment.simulation:
            raise ValueError(
                "Simulate and resolve all issues in this section before approving it."
            )
    sec.approved = bool(approved)
    sec.save(update_fields=["approved"])
    return sec


@transaction.atomic
def merge_sections(assignment, target_id, source_id):
    """Merge source section's readings, questions and discussion into target section."""
    cloned = False
    tid, sid = int(target_id), int(source_id)
    if tid == sid:
        raise ValueError("Choose two different sections to merge.")
    if has_student_activity(assignment):
        assignment, section_map = clone_assignment_for_edit(assignment)
        cloned = True
        tid, sid = section_map[tid].pk, section_map[sid].pk

    target = assignment.sections.select_related("experiment").filter(pk=tid).first()
    source = assignment.sections.select_related("experiment").filter(pk=sid).first()
    if not target or not source:
        raise ValueError("Choose two existing sections in this lab.")

    t_exp, s_exp = target.experiment, source.experiment
    if not t_exp.simulation:
        raise ValueError("Simulate the target section before merging another section into it.")

    merged_readings = list(t_exp.readings)
    for r in s_exp.readings:
        if len(merged_readings) >= 30:
            break
        # Only carry readings that can be evaluated on target's simulation
        candidate = {k: v for k, v in r.items() if k != "setting"}
        try:
            expected(t_exp.simulation, candidate["metric"], candidate.get("frequency"))
        except (ValueError, KeyError, TypeError):
            continue
        if candidate not in merged_readings:
            merged_readings.append(candidate)

    merged_questions = list(t_exp.questions)
    seen_q = {q.get("text") for q in merged_questions}
    for q in s_exp.questions:
        if len(merged_questions) >= 25:
            break
        if q.get("text") not in seen_q:
            q_copy = deepcopy(q)
            if q_copy.get("metric") in UNITS:
                try:
                    q_copy["answer"] = expected(
                        t_exp.simulation, q_copy["metric"], q_copy.get("frequency")
                    )
                except (ValueError, KeyError, TypeError):
                    continue
            merged_questions.append(q_copy)
            seen_q.add(q_copy.get("text"))

    t_cfg = deepcopy(t_exp.config or {})
    s_cfg = s_exp.config or {}
    t_disc = list(t_cfg.get("discussion") or [])
    for item in s_cfg.get("discussion") or []:
        if item not in t_disc:
            t_disc.append(item)
    if t_disc:
        t_cfg["discussion"] = t_disc[:25]
    t_steps = list(t_cfg.get("steps") or [])
    for step in s_cfg.get("steps") or []:
        if step not in t_steps:
            t_steps.append(step)
    if t_steps:
        t_cfg["steps"] = t_steps[:60]

    if s_exp.summary and s_exp.summary not in t_exp.summary:
        t_exp.summary = (t_exp.summary + "\n" + s_exp.summary).strip()[:1200]
    t_exp.readings = merged_readings
    t_exp.questions = merged_questions
    t_exp.config = t_cfg
    t_exp.save()

    target.approved = False
    target.save(update_fields=["approved"])
    source.delete()
    if s_exp.grouped and not s_exp.section_links.exists() and not s_exp.sessions.exists():
        s_exp.delete()
    _reindex_sections(assignment)
    assignment.save(update_fields=["updated"])
    return assignment, cloned


@transaction.atomic
def split_assignment(assignment, section_ids, new_title=""):
    """Split selected sections out into an independent LabAssignment."""
    cloned = False
    if has_student_activity(assignment):
        assignment, section_map = clone_assignment_for_edit(assignment)
        cloned = True
        picked_ids = {section_map[int(x)].pk for x in section_ids if int(x) in section_map}
    else:
        picked_ids = {int(x) for x in section_ids}

    all_sections = list(assignment.sections.select_related("experiment").order_by("order", "id"))
    selected = [s for s in all_sections if s.pk in picked_ids]
    remaining = [s for s in all_sections if s.pk not in picked_ids]
    if not selected or not remaining:
        raise ValueError("Select at least one section to split while leaving at least one behind.")

    cfg = deepcopy(assignment.config or {})
    cfg.pop("import_key", None)
    cfg.pop("revision_of", None)
    cfg.pop("revision", None)
    child = LabAssignment.objects.create(
        author=assignment.author,
        title=(str(new_title or "").strip() or f"{assignment.title} · Part 2")[:160],
        summary=assignment.summary,
        source=assignment.source,
        pages=deepcopy(assignment.pages),
        config=cfg,
        published=False,
        archived=False,
    )
    for idx, sec in enumerate(selected):
        sec.assignment = child
        sec.order = idx
        sec.save(update_fields=["assignment", "order"])
    _reindex_sections(assignment)
    assignment.save(update_fields=["updated"])
    return assignment, child, cloned


@transaction.atomic
def publish_assignment(assignment):
    """Publish assignment only when every required section is complete and approved."""
    sections = list(assignment.sections.select_related("experiment").order_by("order", "id"))
    if not sections:
        raise ValueError("Add at least one section before publishing.")
    unready = []
    for i, sec in enumerate(sections, 1):
        if sec.required:
            if sec.incomplete_reason or not sec.experiment.simulation:
                unready.append(f"Section {i} ({sec.title}) is incomplete")
            elif not sec.approved:
                unready.append(f"Section {i} ({sec.title}) is not approved")
    if unready:
        raise ValueError("Cannot publish yet: " + "; ".join(unready[:5]) + ".")

    assignment.published = True
    assignment.archived = False
    assignment.save(update_fields=["published", "archived", "updated"])
    for sec in sections:
        if sec.experiment.simulation and not sec.incomplete_reason:
            sec.experiment.published = True
            sec.experiment.save(update_fields=["published"])

    prev_id = (assignment.config or {}).get("revision_of")
    if prev_id:
        prev = LabAssignment.objects.filter(pk=prev_id, author=assignment.author).first()
        if prev and not prev.archived:
            prev.archived = True
            prev.published = False
            prev.save(update_fields=["archived", "published", "updated"])
    return assignment


@transaction.atomic
def archive_assignment(assignment):
    assignment.published = False
    assignment.archived = True
    assignment.save(update_fields=["published", "archived", "updated"])
    for sec in assignment.sections.select_related("experiment"):
        sec.experiment.published = False
        sec.experiment.save(update_fields=["published"])
    return assignment


@transaction.atomic
def release_assignment(assignment, released=True):
    """Release or re-lock Exam results without mutating student sessions or cloning."""
    pol = normalize_policy(assignment.mode, assignment.policy)
    pol["results_released"] = bool(released)
    assignment.policy = pol
    assignment.save(update_fields=["policy", "updated"])
    for sec in assignment.sections.select_related("experiment"):
        sec.experiment.policy = pol
        sec.experiment.save(update_fields=["policy"])
    return assignment


def assignment_summary(assignment, user):
    sections = list(assignment.sections.select_related("experiment").order_by("order", "id"))
    first_sim = next((s.experiment.simulation for s in sections if s.experiment.simulation), {})
    pol = effective_policy(assignment)
    hide = hide_expected_for(assignment, user)
    total_readings = sum(len(s.experiment.readings) for s in sections)
    approved_count = sum(1 for s in sections if s.approved)
    incomplete_count = sum(
        1 for s in sections if s.incomplete_reason or not s.experiment.simulation
    )
    item = {
        "id": assignment.pk,
        "assignment_id": assignment.pk,
        "kind": "assignment",
        "mode": pol["mode"],
        "policy": public_policy(pol, staff=user.is_staff),
        "course": (assignment.config or {}).get("course", ""),
        "title": assignment.title,
        "summary": assignment.summary,
        "mini": [] if hide else (first_sim.get("wave", [])[::6] if first_sim else []),
        "count": total_readings,
        "section_count": len(sections),
        "approved_count": approved_count,
        "incomplete_count": incomplete_count,
        "published": assignment.published,
        "archived": assignment.archived,
        "frequency": first_sim.get("frequency", 1000) if first_sim else 1000,
        "updated": assignment.updated,
    }
    if user.is_staff:
        student_names = set()
        total_hints = 0
        for s in sections:
            st = stats(s.experiment)
            total_hints += st["hints"]
            student_names.update(row["name"] for row in st["students"])
        item["stats"] = {
            "students": [{"name": n} for n in sorted(student_names)],
            "hints": total_hints,
            "submitted": assignment.progress_entries.filter(submitted_at__isnull=False).count(),
        }
    else:
        done_readings = 0
        done_sections = 0
        fault = None
        for s in sections:
            sess = s.experiment.sessions.filter(student=user).first()
            d_cnt = len(latest(sess)) if sess else 0
            done_readings += d_cnt
            if s.experiment.readings and d_cnt >= len(s.experiment.readings):
                done_sections += 1
            if not hide and sess and sess.analysis and not fault:
                fault = sess.analysis.get("label")
        prog = assignment.progress_entries.filter(student=user).first()
        item["done"] = done_readings
        item["done_sections"] = done_sections
        item["active_section_id"] = prog.active_section_id if prog else None
        item["submitted_at"] = prog.submitted_at if prog else None
        item["last"] = prog.updated if prog else None
        item["fault"] = None if hide else fault
    return item


def section_detail_payload(section, user):
    from .views import student_state, summary, with_expected

    exp = section.experiment
    pol = effective_policy(section.assignment)
    hide = hide_expected_for(section.assignment, user)
    has_sim = bool(exp.simulation)
    try:
        drawing = svg(exp.netlist) if exp.netlist.strip() else ""
    except ValueError:
        drawing = ""
    payload = {
        **(
            summary(exp, user=user)
            if has_sim
            else {
                "id": exp.pk,
                "kind": "experiment",
                "section_count": 1,
                "mode": pol["mode"],
                "policy": public_policy(pol, staff=user.is_staff),
                "course": exp.config.get("course", ""),
                "title": exp.title,
                "summary": exp.summary,
                "mini": [],
                "count": len(exp.readings),
                "published": exp.published,
                "archived": exp.config.get("archived", False),
                "frequency": exp.config.get("frequency", 1000),
                "updated": exp.updated,
            }
        ),
        "section_id": section.pk,
        "section_order": section.order,
        "section_title": section.title,
        "figure": section.figure,
        "source_page": section.source_page,
        "required": section.required,
        "approved": section.approved,
        "incomplete_reason": section.incomplete_reason,
        "ready": has_sim and not section.incomplete_reason,
        "netlist": exp.netlist,
        "config": exp.config,
        "readings": (
            redact_readings(exp.readings)
            if hide
            else (with_expected(exp) if has_sim else exp.readings)
        ),
        "simulation": redact_simulation(exp.simulation) if hide else exp.simulation,
        "svg": drawing,
        "source": exp.source,
    }
    if user.is_staff:
        payload.update(
            questions=exp.questions,
            stats=stats(exp) if has_sim else {"students": [], "fields": [], "faults": {}, "hints": 0},
            pages=exp.pages,
        )
    else:
        s, _ = Session.objects.get_or_create(student=user, lab=exp)
        state = student_state(s)
        if hide:
            state = redact_student_state(state, s, pol)
        else:
            state["submitted_at"] = s.submitted_at
            state["help_used"] = len(s.help_log or [])
        payload.update(
            questions=[{"text": q["text"], "unit": q.get("unit", "")} for q in exp.questions],
            **state,
        )
    return payload


def assignment_detail(assignment, user, section_id=None):
    sections = list(assignment.sections.select_related("experiment").order_by("order", "id"))
    if not sections:
        raise ValueError("This assignment has no sections.")

    progress = None
    active = None
    if not user.is_staff:
        # Only expose simulated/complete sections to students
        visible = [s for s in sections if s.experiment.simulation and not s.incomplete_reason]
        if visible:
            sections = visible
        progress, _ = AssignmentProgress.objects.get_or_create(
            assignment=assignment, student=user
        )
        if section_id is not None:
            active = next((s for s in sections if s.pk == int(section_id)), None)
            if active is None:
                raise ValueError("Section not found.")
            if progress.active_section_id != active.pk:
                progress.active_section = active
                progress.save(update_fields=["active_section", "updated"])
        elif progress.active_section_id:
            active = next((s for s in sections if s.pk == progress.active_section_id), None)
    else:
        if section_id is not None:
            active = next((s for s in sections if s.pk == int(section_id)), None)
            if active is None:
                raise ValueError("Section not found.")

    if active is None:
        active = sections[0]
        if progress is not None and progress.active_section_id != active.pk:
            progress.active_section = active
            progress.save(update_fields=["active_section", "updated"])

    section_rows = []
    for sec in sections:
        exp = sec.experiment
        row = {
            "id": sec.pk,
            "order": sec.order,
            "title": sec.title,
            "figure": sec.figure,
            "source_page": sec.source_page,
            "required": sec.required,
            "approved": sec.approved,
            "incomplete_reason": sec.incomplete_reason,
            "ready": bool(exp.simulation) and not sec.incomplete_reason,
            "experiment_id": exp.pk,
            "count": len(exp.readings),
            "question_count": len(exp.questions),
        }
        if user.is_staff:
            row["stats"] = (
                stats(exp) if exp.simulation else {"students": [], "fields": [], "faults": {}, "hints": 0}
            )
        else:
            sess = exp.sessions.filter(student=user).first()
            done = len(latest(sess)) if sess else 0
            row["done"] = done
            row["completed"] = bool(exp.readings) and done >= len(exp.readings)
            row["fault"] = (
                None
                if hide_expected_for(assignment, user)
                else (sess.analysis.get("label") if sess and sess.analysis else None)
            )
            row["has_notes"] = bool(sess and sess.notes.strip())
        section_rows.append(row)

    result = {
        **assignment_summary(assignment, user),
        "source": assignment.source,
        "pages": assignment.pages if user.is_staff else [],
        "config": assignment.config,
        "has_sessions": has_student_activity(assignment) if user.is_staff else False,
        "sections": section_rows,
        "active_section_id": active.pk,
        "active_section": section_detail_payload(active, user),
    }
    if progress is not None:
        result["notes"] = progress.notes
        result["submitted_at"] = progress.submitted_at
    elif user.is_staff:
        # Aggregate per-student progress table across all sections
        student_rows = {}
        for sec in sections:
            for sess in sec.experiment.sessions.select_related("student").prefetch_related("entries"):
                uname = sess.student.username
                rec = student_rows.setdefault(
                    uname,
                    {
                        "name": uname,
                        "done": 0,
                        "outside": 0,
                        "hints": 0,
                        "help_log": [],
                        "submitted_at": None,
                    },
                )
                d = latest(sess)
                rec["done"] += len(d)
                rec["outside"] += sum(v["status"] == "outside" for v in d.values())
                prelab_hints = sum(p.get("level", 0) for p in sess.progress.values())
                rec["hints"] += max(prelab_hints, len(sess.help_log or []))
                rec["help_log"].extend(sess.help_log or [])
        for p in assignment.progress_entries.select_related("student"):
            rec = student_rows.setdefault(
                p.student.username,
                {
                    "name": p.student.username,
                    "done": 0,
                    "outside": 0,
                    "hints": 0,
                    "help_log": [],
                    "submitted_at": None,
                },
            )
            rec["submitted_at"] = p.submitted_at
        for rec in student_rows.values():
            rec["help_log"] = rec["help_log"][-30:]
        result["class_progress"] = sorted(student_rows.values(), key=lambda r: r["name"])
    return result


def update_progress(assignment, user, data):
    from .policy import is_exam_locked

    progress, _ = AssignmentProgress.objects.get_or_create(assignment=assignment, student=user)
    locked = is_exam_locked(assignment, user)
    changed = []
    if "active_section_id" in data and data["active_section_id"] is not None:
        sec = assignment.sections.filter(pk=int(data["active_section_id"])).first()
        if not sec:
            raise ValueError("Section not found.")
        progress.active_section = sec
        changed.append("active_section")
    if "notes" in data:
        new_notes = str(data["notes"] or "").strip()[:10000]
        if locked and progress.submitted_at is not None and new_notes != progress.notes:
            raise ValueError("This exam has already been submitted.")
        progress.notes = new_notes
        changed.append("notes")
    if data.get("submit") is True and progress.submitted_at is None:
        progress.submitted_at = timezone.now()
        changed.append("submitted_at")
    if changed:
        progress.save(update_fields=[*changed, "updated"])
    return {
        "active_section_id": progress.active_section_id,
        "notes": progress.notes,
        "submitted_at": progress.submitted_at,
    }


def bounded_order_check(value):
    return int(bounded(value, 0, MAX_SECTIONS))

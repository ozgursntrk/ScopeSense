"""Shared server-side Practice and Exam policy engine for browser and Android clients."""

from django.utils import timezone

MODES = ("practice", "exam")
AI_MODES = ("full", "hints_only", "disabled")

PRACTICE_DEFAULTS = {
    "mode": "practice",
    "ai_mode": "full",
    "hide_expected": False,
    "max_hints": 3,
    "max_attempts": 0,
    "allow_photo_metrics": True,
    "allow_exploration": True,
    "results_released": True,
    "approved_hints": [],
}

EXAM_DEFAULTS = {
    "mode": "exam",
    "ai_mode": "hints_only",
    "hide_expected": True,
    "max_hints": 1,
    "max_attempts": 3,
    "allow_photo_metrics": False,
    "allow_exploration": False,
    "results_released": False,
    "approved_hints": [],
}

EXPLORATION_ACTIONS = frozenset(
    {"whatif", "sweep", "tolerances", "ltspice", "asc", "cir", "drawing", "uploadasc", "rebuild"}
)


def _as_bool(value, default):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _as_int(value, default, lo, hi):
    if value in (None, ""):
        return default
    try:
        n = int(value)
    except (TypeError, ValueError) as ex:
        raise ValueError(f"Expected an integer between {lo} and {hi}.") from ex
    if not lo <= n <= hi:
        raise ValueError(f"Expected an integer between {lo} and {hi}.")
    return n


def normalize_policy(mode="practice", raw=None):
    """Validate and normalize a lab's assessment policy."""
    m = str(mode or "practice").strip().lower()
    if m not in MODES:
        raise ValueError("Choose either practice or exam mode.")
    base = dict(EXAM_DEFAULTS if m == "exam" else PRACTICE_DEFAULTS)
    src = raw if isinstance(raw, dict) else {}

    ai_mode = str(src.get("ai_mode") or base["ai_mode"]).strip().lower()
    if ai_mode not in AI_MODES:
        raise ValueError("Choose an AI policy: full, hints_only, or disabled.")
    if m == "exam" and ai_mode == "full":
        # Exam mode never permits full worked answers via AI before release.
        ai_mode = "hints_only"

    max_hints_cap = 2 if m == "exam" else 3
    max_hints = _as_int(src.get("max_hints"), base["max_hints"], 0, max_hints_cap)
    if ai_mode == "disabled":
        max_hints = 0
    max_attempts = _as_int(src.get("max_attempts"), base["max_attempts"], 0, 50)

    hints_raw = src.get("approved_hints")
    approved_hints = []
    if isinstance(hints_raw, list):
        approved_hints = [str(h).strip()[:400] for h in hints_raw if str(h).strip()][:20]
    elif isinstance(hints_raw, str):
        approved_hints = [line.strip()[:400] for line in hints_raw.splitlines() if line.strip()][:20]

    return {
        "mode": m,
        "ai_mode": ai_mode,
        "hide_expected": _as_bool(src.get("hide_expected"), base["hide_expected"]),
        "max_hints": max_hints,
        "max_attempts": max_attempts,
        "allow_photo_metrics": _as_bool(
            src.get("allow_photo_metrics"), base["allow_photo_metrics"]
        ),
        "allow_exploration": _as_bool(src.get("allow_exploration"), base["allow_exploration"]),
        "results_released": _as_bool(src.get("results_released"), base["results_released"]),
        "approved_hints": approved_hints,
    }


def effective_policy(obj):
    """Resolve the active policy for an Experiment or LabAssignment.

    If a grouped Experiment belongs to a LabAssignment, the parent assignment's pinned
    mode and policy govern every section uniformly.
    """
    from .models import Experiment

    target = obj
    if isinstance(obj, Experiment) and obj.grouped:
        link = obj.section_links.select_related("assignment").first()
        if link is not None:
            target = link.assignment
    return normalize_policy(getattr(target, "mode", "practice"), getattr(target, "policy", None))


def public_policy(pol, *, staff=False):
    """Policy metadata safe to return to clients."""
    keys = (
        "mode",
        "ai_mode",
        "hide_expected",
        "max_hints",
        "max_attempts",
        "allow_photo_metrics",
        "allow_exploration",
        "results_released",
    )
    out = {k: pol[k] for k in keys}
    if staff:
        out["approved_hints"] = list(pol.get("approved_hints", []))
    return out


def is_exam_locked(obj, user):
    """True when the user is a student viewing an unreleased Exam."""
    if user.is_staff:
        return False
    pol = effective_policy(obj)
    return pol["mode"] == "exam" and not pol["results_released"]


def hide_expected_for(obj, user):
    """True when expected targets, error percentages and reference plots must be omitted."""
    if user.is_staff:
        return False
    pol = effective_policy(obj)
    return pol["mode"] == "exam" and not pol["results_released"] and pol["hide_expected"]


def redact_simulation(sim):
    """Return non-answer metadata only (frequency, drive shape, output node name)."""
    if not sim:
        return {}
    return {
        "frequency": sim.get("frequency", 1000),
        "output": sim.get("output", "out"),
        "waveform": sim.get("waveform", "sine"),
        "amplitude": sim.get("amplitude"),
        "redacted": True,
    }


def redact_readings(readings):
    """Strip expected targets and grading tolerances from reading definitions."""
    out = []
    for f in readings:
        item = {
            "metric": f["metric"],
            "label": f["label"],
            "unit": f.get("unit", ""),
        }
        if f.get("frequency") not in (None, ""):
            item["frequency"] = f["frequency"]
        if f.get("setting"):
            item["setting"] = f["setting"]
        out.append(item)
    return out


def redact_student_state(state, session, pol):
    """Strip expected values, error percentages, pass/fail status, and reference diagnostics."""
    # Count attempts per measurement index from DB entries
    attempts_by_idx = {}
    for entry in session.entries.all():
        key = str(entry.idx)
        attempts_by_idx[key] = attempts_by_idx.get(key, 0) + 1

    redacted_values = {}
    for idx_str, row in (state.get("values") or {}).items():
        redacted_values[idx_str] = {
            "value": row["value"],
            "status": "recorded",
            "attempts": attempts_by_idx.get(idx_str, 1),
        }

    redacted_history = [
        {
            "idx": h["idx"],
            "value": h["value"],
            "status": "recorded",
            "created": h["created"],
        }
        for h in (state.get("history") or [])
    ]

    redacted_progress = {}
    for idx_str, p in (state.get("progress") or {}).items():
        redacted_progress[idx_str] = {
            "level": p.get("level", 0),
            "help": list(p.get("help") or []),
            "value": p.get("value"),
            "attempts": p.get("attempts", 1 if "value" in p else 0),
            "submitted": "value" in p,
        }

    raw_analysis = state.get("analysis") or {}
    if raw_analysis:
        if pol["allow_photo_metrics"]:
            redacted_analysis = {
                "origin": raw_analysis.get("origin"),
                "metrics": raw_analysis.get("metrics") or {},
                "wave": raw_analysis.get("wave") or [],
                "capture": raw_analysis.get("capture"),
                "status": "recorded",
            }
        else:
            redacted_analysis = {
                "origin": raw_analysis.get("origin"),
                "capture_only": True,
                "status": "recorded",
                "wave": raw_analysis.get("wave") or []
                if raw_analysis.get("origin") == "csv"
                else [],
            }
    else:
        redacted_analysis = {}

    return {
        "progress": redacted_progress,
        "analysis": redacted_analysis,
        "bode": state.get("bode") or [],
        "notes": state.get("notes") or "",
        "values": redacted_values,
        "history": redacted_history,
        "submitted_at": session.submitted_at,
        "help_used": len(session.help_log or []),
    }


def log_help_event(session, kind, detail):
    """Append an auditable help-usage event to the student's session."""
    events = list(session.help_log or [])
    events.append(
        {
            "at": timezone.now().isoformat(),
            "kind": str(kind)[:30],
            "detail": str(detail)[:240],
        }
    )
    session.help_log = events[-100:]
    session.save(update_fields=["help_log", "updated"])

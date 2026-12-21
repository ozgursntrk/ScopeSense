"""Persistent Experimental Bode Studio sessions with optimistic locking.

Raw CSV payloads are never stored.  Only normalized measurement points,
explicit channel selections, tolerances, notes, provenance metadata and a
server-computed experimental analysis snapshot are persisted.  Theoretical
curves/comparisons are never persisted; they are recomputed from the approved
simulation only when the active policy permits it.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import assignments, bode_service, experimental_bode
from .models import AssignmentProgress, BodeStudioSession

MAX_STATE_BYTES = 400_000
MAX_NOTES_LENGTH = 5000
MAX_POINTS = bode_service.MAX_POINTS
MAX_CHANNELS = 32
MAX_SOURCE_FILES = 40
DEFAULT_TOLERANCES = {
    "gain_tolerance_db": 1.0,
    "phase_tolerance_deg": 10.0,
    "duplicate_tolerance": 1e-3,
    "min_confidence": 0.35,
    "cutoff_tolerance_percent": None,
    "bandwidth_tolerance_percent": None,
}


class RevisionConflict(Exception):
    """Raised when a save is based on a stale Bode Studio revision."""

    def __init__(self, current_revision, current_state=None, current_saved_at=None, message=None):
        self.current_revision = int(current_revision or 0)
        self.current_state = bode_service._json_safe(current_state)
        self.current_saved_at = current_saved_at
        super().__init__(
            message
            or "The Bode Studio session was changed in another tab or device. "
            "Reload the latest revision before saving again."
        )


def _bool_value(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _optional_number(value, name, lo, hi, default=None):
    if value in (None, ""):
        return default
    return bode_service._number(value, name, lo, hi)


def _clean_channel_metadata(value):
    if not isinstance(value, list):
        return []
    cleaned = []
    for item in value[:MAX_CHANNELS]:
        if not isinstance(item, dict):
            continue
        entry = {}
        for key in ("name", "label", "time_unit", "voltage_unit"):
            if item.get(key) is not None:
                entry[key] = str(item[key]).strip()[:120]
        if "samples" in item and item["samples"] not in (None, ""):
            try:
                samples = int(item["samples"])
                if samples >= 0:
                    entry["samples"] = min(samples, 10_000_000)
            except (TypeError, ValueError, OverflowError):
                pass
        for key in ("duration_s", "time_scale", "voltage_scale"):
            if item.get(key) not in (None, ""):
                try:
                    number = float(item[key])
                    if math.isfinite(number):
                        entry[key] = number
                except (TypeError, ValueError, OverflowError):
                    pass
        if entry:
            cleaned.append(entry)
    return cleaned


def _clean_source_files(value):
    if not isinstance(value, list):
        return []
    cleaned = []
    for item in value[:MAX_SOURCE_FILES]:
        if isinstance(item, str):
            name = item
            size = None
            kind = ""
        elif isinstance(item, dict):
            name = item.get("name", "")
            size = item.get("size", item.get("size_bytes"))
            kind = item.get("type", "")
        else:
            continue
        name = Path(str(name).replace("\\", "/")).name[:160]
        if not name:
            continue
        entry = {"name": name}
        if size not in (None, ""):
            try:
                number = int(size)
                if number >= 0:
                    entry["size_bytes"] = min(number, 64 * 1024 * 1024)
            except (TypeError, ValueError, OverflowError):
                pass
        if kind:
            entry["type"] = str(kind)[:80]
        cleaned.append(entry)
    return cleaned


def clean_state(raw_state, *, compute_analysis=True):
    """Validate and normalize an untrusted Bode Studio state payload."""
    if not isinstance(raw_state, dict):
        raise ValueError("Bode Studio state must be an object.")
    points = bode_service._clean_points(raw_state.get("points", []), allow_empty=True)
    if len(points) > MAX_POINTS:
        raise ValueError(f"Use at most {MAX_POINTS} measurement points.")
    input_channel = raw_state.get("input_channel")
    output_channel = raw_state.get("output_channel")
    if input_channel is not None and not isinstance(input_channel, str):
        raise ValueError("input_channel must be a string.")
    if output_channel is not None and not isinstance(output_channel, str):
        raise ValueError("output_channel must be a string.")
    input_channel = (input_channel or "").strip()[:120]
    output_channel = (output_channel or "").strip()[:120]
    circuit_type = str(raw_state.get("circuit_type", "auto") or "auto")[:30]
    experimental_bode._normalize_circuit_type(circuit_type)
    nested = raw_state.get("tolerances") if isinstance(raw_state.get("tolerances"), dict) else {}
    tolerances = {
        "gain_tolerance_db": _optional_number(
            raw_state.get("gain_tolerance_db", nested.get("gain_tolerance_db")),
            "gain_tolerance_db",
            0.01,
            50.0,
            DEFAULT_TOLERANCES["gain_tolerance_db"],
        ),
        "phase_tolerance_deg": _optional_number(
            raw_state.get("phase_tolerance_deg", nested.get("phase_tolerance_deg")),
            "phase_tolerance_deg",
            0.01,
            180.0,
            DEFAULT_TOLERANCES["phase_tolerance_deg"],
        ),
        "duplicate_tolerance": _optional_number(
            raw_state.get("duplicate_tolerance", nested.get("duplicate_tolerance")),
            "duplicate_tolerance",
            0.0,
            0.1,
            DEFAULT_TOLERANCES["duplicate_tolerance"],
        ),
        "min_confidence": _optional_number(
            raw_state.get("min_confidence", nested.get("min_confidence")),
            "min_confidence",
            0.0,
            1.0,
            DEFAULT_TOLERANCES["min_confidence"],
        ),
        "cutoff_tolerance_percent": _optional_number(
            raw_state.get("cutoff_tolerance_percent", nested.get("cutoff_tolerance_percent")),
            "cutoff_tolerance_percent",
            0.0,
            1000.0,
            None,
        ),
        "bandwidth_tolerance_percent": _optional_number(
            raw_state.get("bandwidth_tolerance_percent", nested.get("bandwidth_tolerance_percent")),
            "bandwidth_tolerance_percent",
            0.0,
            1000.0,
            None,
        ),
    }
    notes = raw_state.get("notes", "")
    if notes is None:
        notes = ""
    if not isinstance(notes, str):
        raise ValueError("Notes must be text.")
    if len(notes) > MAX_NOTES_LENGTH:
        raise ValueError(f"Notes must be at most {MAX_NOTES_LENGTH} characters.")
    validated_loop_gain = _bool_value(
        raw_state.get("validated_loop_gain", raw_state.get("loop_gain_validated", False))
    )
    channels = _clean_channel_metadata(raw_state.get("channel_metadata", raw_state.get("channels", [])))
    source_files = _clean_source_files(raw_state.get("source_files", []))
    experimental = None
    if compute_analysis and points:
        try:
            experimental = experimental_bode.analyze_bode(
                points,
                circuit_type=circuit_type,
                duplicate_tolerance=tolerances["duplicate_tolerance"],
                min_confidence=tolerances["min_confidence"],
                validated_loop_gain=validated_loop_gain,
            )
        except ValueError as exc:
            raise ValueError(f"Could not analyze Bode Studio state: {exc}") from exc
        experimental = bode_service._json_safe(experimental)
    state = {
        "version": 1,
        "points": points,
        "input_channel": input_channel,
        "output_channel": output_channel,
        "circuit_type": circuit_type,
        "tolerances": tolerances,
        "gain_tolerance_db": tolerances["gain_tolerance_db"],
        "phase_tolerance_deg": tolerances["phase_tolerance_deg"],
        "duplicate_tolerance": tolerances["duplicate_tolerance"],
        "min_confidence": tolerances["min_confidence"],
        "cutoff_tolerance_percent": tolerances["cutoff_tolerance_percent"],
        "bandwidth_tolerance_percent": tolerances["bandwidth_tolerance_percent"],
        "validated_loop_gain": validated_loop_gain,
        "notes": notes,
        "channel_metadata": channels,
        "source_files": source_files,
        "experimental": experimental,
        "provenance": {
            "source_files": source_files,
            "channels": channels,
            "point_count": len(points),
            "manual_point_count": sum(1 for point in points if point.get("manual")),
            "derived_point_count": sum(1 for point in points if not point.get("manual")),
            "raw_csv_stored": False,
        },
    }
    encoded = json.dumps(state, separators=(",", ":"), ensure_ascii=False)
    if len(encoded.encode("utf-8")) > MAX_STATE_BYTES:
        raise ValueError("Bode Studio state is too large to save.")
    return state


def empty_state():
    return {
        "version": 1,
        "points": [],
        "input_channel": "",
        "output_channel": "",
        "circuit_type": "auto",
        "tolerances": dict(DEFAULT_TOLERANCES),
        "gain_tolerance_db": DEFAULT_TOLERANCES["gain_tolerance_db"],
        "phase_tolerance_deg": DEFAULT_TOLERANCES["phase_tolerance_deg"],
        "duplicate_tolerance": DEFAULT_TOLERANCES["duplicate_tolerance"],
        "min_confidence": DEFAULT_TOLERANCES["min_confidence"],
        "cutoff_tolerance_percent": None,
        "bandwidth_tolerance_percent": None,
        "validated_loop_gain": False,
        "notes": "",
        "channel_metadata": [],
        "source_files": [],
        "experimental": None,
        "provenance": {
            "source_files": [],
            "channels": [],
            "point_count": 0,
            "manual_point_count": 0,
            "derived_point_count": 0,
            "raw_csv_stored": False,
        },
    }


def resolve_context(lab, user, data=None):
    """Resolve the experiment/assignment/section persistence context."""
    data = data if isinstance(data, dict) else {}
    if not lab.grouped:
        return None, None, "standalone"
    links = list(lab.section_links.select_related("assignment").all())
    if not links:
        return None, None, "standalone"
    candidates = links
    if not user.is_staff:
        allowed_ids = set(
            assignments.allowed_assignments(user).values_list("pk", flat=True)
        )
        candidates = [link for link in candidates if link.assignment_id in allowed_ids]
    requested_section = data.get("section_id")
    if requested_section not in (None, ""):
        try:
            section_id = int(requested_section)
        except (TypeError, ValueError) as exc:
            raise ValueError("section_id must be an integer.") from exc
        candidates = [link for link in candidates if link.pk == section_id]
    requested_assignment = data.get("assignment_id")
    if requested_assignment not in (None, ""):
        try:
            assignment_id = int(requested_assignment)
        except (TypeError, ValueError) as exc:
            raise ValueError("assignment_id must be an integer.") from exc
        candidates = [link for link in candidates if link.assignment_id == assignment_id]
    if not candidates:
        raise ValueError("Assignment section context does not match this experiment.")
    if len(candidates) > 1 and not user.is_staff:
        for link in candidates:
            progress = AssignmentProgress.objects.filter(
                student=user, assignment_id=link.assignment_id
            ).first()
            if progress is not None and progress.active_section_id == link.pk:
                candidates = [link]
                break
    link = candidates[0]
    context_key = f"a{link.assignment_id}:s{link.pk}"
    return link.assignment, link, context_key


def context_payload(lab, assignment, section, context_key):
    return {
        "experiment_id": lab.pk,
        "context_key": context_key,
        "assignment_id": assignment.pk if assignment is not None else None,
        "section_id": section.pk if section is not None else None,
        "section_title": section.title if section is not None else "",
    }


def _saved_at(obj):
    return obj.updated_at.isoformat() if obj is not None and obj.updated_at else None


def _response(obj, lab, user, assignment, section, context_key, hide_theory=False):
    if obj is None:
        state = empty_state()
        revision = 0
    else:
        state = obj.state if isinstance(obj.state, dict) else empty_state()
        revision = obj.revision
    response = {
        "exists": obj is not None,
        "revision": int(revision),
        "saved_at": _saved_at(obj),
        "state": bode_service._json_safe(state),
        "context": context_payload(lab, assignment, section, context_key),
        "theory_hidden": bool(hide_theory),
        "theory_message": (
            "Theory comparison is hidden in Exam mode until results are released."
            if hide_theory
            else ""
        ),
    }
    return bode_service._json_safe(response)


def load_session(lab, user, data=None, *, hide_theory=False):
    assignment, section, context_key = resolve_context(lab, user, data)
    obj = BodeStudioSession.objects.filter(
        user=user, experiment=lab, context_key=context_key
    ).first()
    return _response(obj, lab, user, assignment, section, context_key, hide_theory=hide_theory)


def load_saved_state(lab, user, data=None):
    assignment, section, context_key = resolve_context(lab, user, data)
    obj = BodeStudioSession.objects.filter(
        user=user, experiment=lab, context_key=context_key
    ).first()
    if obj is None:
        return None, context_payload(lab, assignment, section, context_key)
    return bode_service._json_safe(obj.state), context_payload(
        lab, assignment, section, context_key
    )


def save_session(lab, user, payload, *, hide_theory=False):
    """Save state with optimistic revision control; never overwrite silently."""
    if not isinstance(payload, dict):
        raise ValueError("Save payload must be an object.")
    context_source = payload.get("context") if isinstance(payload.get("context"), dict) else payload
    assignment, section, context_key = resolve_context(lab, user, context_source)
    expected_raw = payload.get("expected_revision", 0)
    if isinstance(expected_raw, bool):
        raise ValueError("expected_revision must be a nonnegative integer.")
    try:
        expected_revision = int(expected_raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("expected_revision must be a nonnegative integer.") from exc
    if expected_revision < 0:
        raise ValueError("expected_revision must be a nonnegative integer.")
    if "state" in payload and not isinstance(payload.get("state"), dict):
        raise ValueError("Bode Studio state must be an object.")
    raw_state = payload.get("state") if isinstance(payload.get("state"), dict) else payload
    state = clean_state(raw_state)
    notes = state["notes"]
    existing = BodeStudioSession.objects.filter(
        user=user, experiment=lab, context_key=context_key
    ).first()
    if existing is None:
        if expected_revision != 0:
            raise RevisionConflict(0, empty_state(), None)
        try:
            with transaction.atomic():
                obj = BodeStudioSession.objects.create(
                    user=user,
                    experiment=lab,
                    assignment=assignment,
                    section=section,
                    context_key=context_key,
                    state=state,
                    notes=notes,
                    revision=1,
                )
        except IntegrityError as exc:
            current = BodeStudioSession.objects.filter(
                user=user, experiment=lab, context_key=context_key
            ).first()
            if current is None:
                raise
            raise RevisionConflict(current.revision, current.state, _saved_at(current)) from exc
        return _response(obj, lab, user, assignment, section, context_key, hide_theory=hide_theory)
    if expected_revision != existing.revision:
        raise RevisionConflict(existing.revision, existing.state, _saved_at(existing))
    now = timezone.now()
    with transaction.atomic():
        updated = BodeStudioSession.objects.filter(
            pk=existing.pk, revision=expected_revision
        ).update(
            revision=expected_revision + 1,
            state=state,
            notes=notes,
            assignment=assignment,
            section=section,
            updated_at=now,
        )
        if not updated:
            current = BodeStudioSession.objects.filter(pk=existing.pk).first()
            if current is None:
                raise RevisionConflict(0, empty_state(), None)
            raise RevisionConflict(current.revision, current.state, _saved_at(current))
    existing.refresh_from_db()
    return _response(existing, lab, user, assignment, section, context_key, hide_theory=hide_theory)

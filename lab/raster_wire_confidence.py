"""Explainable confidence and evidence helpers for raster wire results.

The public contract keeps the original keys and list shapes; these helpers
produce additional JSON-safe evidence dictionaries, aligned segment
confidence/evidence arrays, structured review items and confidence scores for
contacts, junctions and segments.
"""

from __future__ import annotations

import math

import numpy as np

from .raster_wire_geometry import point_segment_distance


def clamp_confidence(value, low=0.05, high=0.99):
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = 0.0
    if not math.isfinite(number):
        number = 0.0
    return float(round(max(low, min(high, number)), 3))


def _round(value, digits=3):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number):
        return 0.0
    return round(number, digits)


def contact_status(confidence, evidence):
    """Classify a contact for downstream staff review."""
    if evidence.get("ambiguous_corner") or evidence.get("multiple_boxes_ambiguous"):
        return "review"
    if float(confidence) < 0.65:
        return "review"
    if float(evidence.get("ink_evidence_ratio", 1.0)) < 0.45:
        return "review"
    return "verified"


def sanitize_evidence(evidence):
    """Recursively convert an evidence mapping into JSON-safe values."""
    if isinstance(evidence, dict):
        cleaned = {}
        for key, value in evidence.items():
            if value is None:
                continue
            cleaned[str(key)] = sanitize_evidence(value)
        return cleaned
    if isinstance(evidence, (list, tuple)):
        return [sanitize_evidence(item) for item in evidence]
    if isinstance(evidence, (bool, np.bool_)):
        return bool(evidence)
    if isinstance(evidence, (int, np.integer)):
        return int(evidence)
    if isinstance(evidence, (float, np.floating)):
        return _round(float(evidence), 3)
    return str(evidence)


def clean_contact_evidence(evidence, confidence):
    """Return a compact JSON-safe evidence dict for one contact."""
    result = {}
    for key in (
        "method",
        "box_distance_px",
        "ink_evidence_steps",
        "ink_evidence_span",
        "ink_evidence_ratio",
        "near_corner",
        "ambiguous_corner",
        "multiple_boxes_ambiguous",
        "run_width_px",
        "outward_ink",
        "label_touches_boxes",
        "attached_to_network",
    ):
        if key not in evidence:
            continue
        value = evidence[key]
        if isinstance(value, bool):
            result[key] = value
        elif isinstance(value, (int, np.integer)):
            result[key] = int(value)
        elif isinstance(value, (float, np.floating)):
            result[key] = _round(value, 3)
        else:
            result[key] = str(value)
    result["status"] = contact_status(confidence, result)
    return result


def dot_junction_confidence(evidence):
    """Confidence for a verified dot based on geometric thickness evidence."""
    ratio = float(evidence.get("dot_ratio", 1.0) or 1.0)
    required = float(evidence.get("thick_core_required", 1.0) or 1.0)
    core = float(evidence.get("thick_core_px", 0.0) or 0.0)
    margin = min(1.0, max(0.0, (ratio - 1.85) / 1.2))
    core_margin = min(1.0, max(0.0, (core - required) / max(required, 1.0)))
    return clamp_confidence(0.62 + 0.25 * margin + 0.12 * core_margin, 0.5, 0.99)


def tee_junction_confidence(evidence):
    """Confidence for a verified tee from collinearity and arm geometry."""
    angle = float(evidence.get("opposite_angle_deg", 0.0) or 0.0)
    margin = min(1.0, max(0.0, (angle - 130.0) / 45.0))
    return clamp_confidence(0.68 + 0.28 * margin, 0.5, 0.98)


def junction_confidence(kind, verified, evidence):
    if not verified:
        return clamp_confidence(0.30, 0.05, 0.45)
    if kind == "dot":
        return dot_junction_confidence(evidence)
    return tee_junction_confidence(evidence)


def _endpoint_type(point, contact_points, junction_points, lw):
    contact_tol = max(2.5, 0.9 * lw)
    for contact_id, cpoint in contact_points:
        if math.hypot(point[0] - cpoint[0], point[1] - cpoint[1]) <= contact_tol:
            return f"contact:{contact_id}"
    junction_tol = max(2.5, 0.9 * lw)
    for kind, jpoint in junction_points:
        if math.hypot(point[0] - jpoint[0], point[1] - jpoint[1]) <= junction_tol:
            return f"junction:{kind}"
    return "wire"


def _sample_ink_support(a, b, mask, lw):
    height, width = mask.shape[:2]
    length = math.hypot(float(b[0] - a[0]), float(b[1] - a[1]))
    count = int(max(2, min(80, round(length))))
    hits = 0
    for index in range(count):
        t = index / max(count - 1, 1)
        x = a[0] + (b[0] - a[0]) * t
        y = a[1] + (b[1] - a[1]) * t
        ix, iy = int(round(x)), int(round(y))
        found = False
        radius = 1 if lw < 3.0 else 2
        for yy in range(max(0, iy - radius), min(height, iy + radius + 1)):
            for xx in range(max(0, ix - radius), min(width, ix + radius + 1)):
                if mask[yy, xx]:
                    found = True
                    break
            if found:
                break
        if found:
            hits += 1
    return hits / count if count else 0.0, count


def segment_evidence_and_confidence(
    segments,
    mask,
    lw,
    contacts,
    junctions,
    *,
    coordinate_scale=1.0,
):
    """Build aligned segment confidence/evidence lists and review items.

    ``segments`` are straight endpoint pairs in working coordinates.
    ``coordinate_scale`` converts working pixel lengths to output crop pixels.
    """
    contact_points = [
        (str(contact.get("id", "")), contact["point"])
        for contact in contacts
        if contact.get("point")
    ]
    junction_points = [
        (str(junction.get("kind", "")), junction["point"])
        for junction in junctions
        if junction.get("point")
    ]
    confidences = []
    evidences = []
    review_items = []
    for a, b in segments:
        a_pt = (float(a[0]), float(a[1]))
        b_pt = (float(b[0]), float(b[1]))
        length = math.hypot(b_pt[0] - a_pt[0], b_pt[1] - a_pt[1])
        support, samples = _sample_ink_support(a_pt, b_pt, mask, lw)
        type_a = _endpoint_type(a_pt, contact_points, junction_points, lw)
        type_b = _endpoint_type(b_pt, contact_points, junction_points, lw)
        attached = int(type_a != "wire") + int(type_b != "wire")
        short_free = (
            length < max(3.0 * lw, 8.0) and type_a == "wire" and type_b == "wire"
        )
        confidence = 0.36 + 0.58 * support + 0.03 * min(attached, 2)
        if short_free:
            confidence -= 0.18
        if length < max(1.8 * lw, 4.0):
            confidence -= 0.06
        confidence = clamp_confidence(confidence, 0.05, 0.99)
        evidence = {
            "kind": "wire_segment",
            "length_px": _round(length * coordinate_scale, 2),
            "ink_support": _round(support, 3),
            "sample_count": int(samples),
            "endpoint_types": [type_a, type_b],
            "attached_endpoints": int(attached),
            "straight": True,
        }
        confidences.append(confidence)
        evidences.append(evidence)
        if support < 0.55:
            review_items.append(
                {
                    "kind": "segment",
                    "point": [
                        _round((a_pt[0] + b_pt[0]) * 0.5 * coordinate_scale, 2),
                        _round((a_pt[1] + b_pt[1]) * 0.5 * coordinate_scale, 2),
                    ],
                    "message": (
                        "Segment has weak ink support "
                        f"({support:.2f}); verify the connection."
                    ),
                    "evidence": evidence,
                }
            )
    return confidences, evidences, review_items


def segment_confidence_from_distance(a, b, mask):
    """Convenience single-segment support helper used by focused diagnostics."""
    support, samples = _sample_ink_support(a, b, mask, 3.0)
    return _round(support, 3), int(samples)


def contact_distance_to_segment(point, segment):
    """Small helper for evidence diagnostics in tests/tools."""
    return point_segment_distance(point, segment[0], segment[1])

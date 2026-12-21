"""Machine-readable reliability and clipping helpers shared by scope analysis."""

import math

CLIPPING_DESCRIPTIONS = {
    "none": "No clipping detected.",
    "signal_flat_top": (
        "Flat-topped extrema inside the graticule indicate signal/circuit clipping. "
        "The original unclipped amplitude and gain cannot be recovered from this capture."
    ),
    "screen_overflow": (
        "The trace reaches the top/bottom of the graticule. Peaks are cut by the display "
        "range or framing, not necessarily by the circuit. Amplitude/gain are not reliable."
    ),
    "both": (
        "The trace has flattened extrema and also reaches the graticule boundary; separate "
        "signal clipping from display overflow by reducing the drive or increasing volts/div."
    ),
}


def reliability(
    reliable,
    confidence=1.0,
    reason="",
    *,
    resolution_limited=False,
    auto_usable=None,
    **details,
):
    """Return a compact per-measurement reliability record."""
    confidence = float(max(0.0, min(1.0, confidence)))
    if auto_usable is None:
        auto_usable = bool(reliable and not resolution_limited)
    return {
        "reliable": bool(reliable),
        "auto_usable": bool(auto_usable),
        "confidence": round(confidence, 3),
        "reason": str(reason or ""),
        "resolution_limited": bool(resolution_limited),
        **details,
    }


def not_applicable(reason="not_applicable"):
    return reliability(False, 0.0, reason)


def clipping_assessment(
    *,
    screen_clipped=False,
    flat_top=False,
    flat_fraction=0.0,
    signal_clip_fraction=None,
):
    """Distinguish circuit/signal flat-topping from display-range overflow."""
    screen_clipped = bool(screen_clipped)
    flat_top = bool(flat_top)
    if screen_clipped and flat_top:
        kind = "both"
    elif screen_clipped:
        kind = "screen_overflow"
    elif flat_top:
        kind = "signal_flat_top"
    else:
        kind = "none"
    return {
        "detected": bool(kind != "none"),
        "kind": kind,
        "signal_clipped": bool(flat_top),
        "screen_overflow": bool(screen_clipped),
        "flat_fraction": round(float(flat_fraction), 4),
        "signal_clip_fraction": (
            None if signal_clip_fraction is None else round(float(signal_clip_fraction), 4)
        ),
        "description": CLIPPING_DESCRIPTIONS[kind],
    }


def auto_eligible(reliability_map, required=None):
    """Return whether all required measurements are reliable for automatic grading."""
    if required is None:
        required = list(reliability_map)
    missing = []
    for key in required:
        entry = reliability_map.get(key)
        if not entry or not entry.get("auto_usable", False):
            missing.append(key)
    return len(missing) == 0, missing


def combine_reliability(*entries):
    """Combine multiple reliability entries conservatively (AND, minimum confidence)."""
    if not entries:
        return reliability(False, 0.0, "no_evidence")
    reliable = all(bool(entry.get("reliable", False)) for entry in entries)
    auto = all(bool(entry.get("auto_usable", False)) for entry in entries)
    confidence = min(float(entry.get("confidence", 0.0)) for entry in entries)
    reasons = list(
        dict.fromkeys(str(entry.get("reason", "")) for entry in entries if entry.get("reason"))
    )
    resolution_limited = any(bool(entry.get("resolution_limited", False)) for entry in entries)
    out = reliability(
        reliable and auto,
        confidence,
        "; ".join(reasons),
        resolution_limited=resolution_limited,
    )
    out["reliable"] = bool(reliable and auto)
    out["auto_usable"] = bool(auto and reliable)
    return out


def circular_phase_error_deg(measured, reference):
    if measured is None or reference is None:
        return None
    return abs((float(measured) - float(reference) + 180.0) % 360.0 - 180.0)


def finite_or_none(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None

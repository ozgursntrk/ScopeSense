"""Experimental Bode-plot engine and theory-vs-experiment comparison.

This module deliberately does not guess missing cutoff/bandwidth values.  When
the measured frequency range does not bracket a -3 dB crossing, the feature is
returned as ``None`` together with a warning and a concrete recommendation for
additional measurements.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from scipy.interpolate import PchipInterpolator
from scipy.optimize import brentq

from . import bode_engineering

CUTOFF_DB = -3.01029995664  # -3 dB half-power point
_ALIASES = {
    "auto": "auto",
    "lowpass": "lowpass",
    "low-pass": "lowpass",
    "low_pass": "lowpass",
    "lp": "lowpass",
    "highpass": "highpass",
    "high-pass": "highpass",
    "high_pass": "highpass",
    "hp": "highpass",
    "bandpass": "bandpass",
    "band-pass": "bandpass",
    "band_pass": "bandpass",
    "bp": "bandpass",
    "bandstop": "bandstop",
    "band-stop": "bandstop",
    "band_stop": "bandstop",
    "notch": "bandstop",
    "bs": "bandstop",
}


def _normalize_circuit_type(value):
    key = str(value or "auto").strip().casefold()
    if key not in _ALIASES:
        raise ValueError(
            "circuit_type must be auto, lowpass, highpass, bandpass or bandstop "
            f"(received {value!r})."
        )
    return _ALIASES[key]


def _wrap_deg(angle):
    return float((float(angle) + 180.0) % 360.0 - 180.0)


def _measurement_dict(point):
    if isinstance(point, (tuple, list)):
        if len(point) < 3:
            raise ValueError("A tuple measurement needs frequency_hz, gain_db and phase_deg.")
        frequency, gain_db, phase_deg = point[:3]
        confidence = point[3] if len(point) > 3 else 1.0
        return {
            "frequency_hz": float(frequency),
            "gain_db": float(gain_db),
            "phase_deg": float(phase_deg),
            "confidence": float(confidence),
            "warnings": [],
            "reliable": True,
        }
    if not isinstance(point, dict):
        raise ValueError("Each Bode measurement must be a mapping or a tuple.")
    if "transfer" in point and isinstance(point["transfer"], dict):
        merged = dict(point["transfer"])
        merged.update({k: v for k, v in point.items() if k != "transfer"})
        point = merged
    frequency = point.get("frequency_hz", point.get("frequency"))
    gain_db = point.get("gain_db")
    phase = point.get("phase_deg")
    if phase is None:
        phase = point.get("phase_wrapped_deg")
    if phase is None:
        phase = point.get("phase_unwrapped_deg")
    if frequency is None or gain_db is None or phase is None:
        raise ValueError(
            "Each measurement needs frequency_hz, gain_db and phase_deg "
            "(transfer-function results can be passed directly)."
        )
    confidence = point.get("confidence", 1.0)
    return {
        "frequency_hz": float(frequency),
        "gain_db": float(gain_db),
        "phase_deg": float(phase),
        "confidence": float(confidence),
        "warnings": list(point.get("warnings", [])),
        "reliable": bool(point.get("reliable", True)),
        "source": point.get("source"),
        "input_channel": point.get("input_channel"),
        "output_channel": point.get("output_channel"),
    }


def _merge_duplicates(points, tolerance):
    groups = []
    for point in sorted(points, key=lambda item: item["frequency_hz"]):
        if groups:
            current = groups[-1]
            center = sum(item["frequency_hz"] for item in current) / len(current)
            relative = abs(point["frequency_hz"] - center) / max(center, 1e-15)
            if relative <= tolerance:
                current.append(point)
                continue
        groups.append([point])

    merged = []
    report = []
    for group in groups:
        if len(group) == 1:
            point = dict(group[0])
            point["gain_linear"] = float(10.0 ** (point["gain_db"] / 20.0))
            point["duplicate_count"] = 1
            merged.append(point)
            continue
        weights = [max(1e-6, item["confidence"]) for item in group]
        total_weight = sum(weights)
        frequency = sum(item["frequency_hz"] * w for item, w in zip(group, weights)) / total_weight
        linear = [float(10.0 ** (item["gain_db"] / 20.0)) for item in group]
        gain_linear = sum(value * w for value, w in zip(linear, weights)) / total_weight
        gain_db = 20.0 * math.log10(max(gain_linear, 1e-300))
        real = sum(math.cos(math.radians(item["phase_deg"])) * w for item, w in zip(group, weights))
        imag = sum(math.sin(math.radians(item["phase_deg"])) * w for item, w in zip(group, weights))
        phase = math.degrees(math.atan2(imag, real))
        confidence = sum(item["confidence"] * w for item, w in zip(group, weights)) / total_weight
        gain_spread = max(linear) - min(linear)
        linear_spread_db = (
            max(item["gain_db"] for item in group) - min(item["gain_db"] for item in group)
            if group
            else 0.0
        )
        phase_spread = max(
            abs(_wrap_deg(item["phase_deg"] - phase)) for item in group
        )
        warnings = []
        for item in group:
            warnings.extend(item.get("warnings", []))
        if linear_spread_db > 1.0:
            warnings.append(
                f"Duplicate measurements at {frequency:.6g} Hz differ by "
                f"{linear_spread_db:.2f} dB; merged by confidence-weighted mean."
            )
        if phase_spread > 20.0:
            warnings.append(
                f"Duplicate measurements at {frequency:.6g} Hz differ by up to "
                f"{phase_spread:.1f} degrees; merged by circular mean."
            )
        merged_point = {
            "frequency_hz": float(frequency),
            "gain_db": float(gain_db),
            "gain_linear": float(gain_linear),
            "phase_deg": float(phase),
            "confidence": float(confidence),
            "warnings": warnings,
            "reliable": all(item["reliable"] for item in group),
            "source": group[0].get("source"),
            "duplicate_count": len(group),
        }
        merged.append(merged_point)
        report.append(
            {
                "frequency_hz": float(frequency),
                "count": len(group),
                "frequencies_hz": [float(item["frequency_hz"]) for item in group],
                "gain_spread_db": float(linear_spread_db),
                "phase_spread_deg": float(phase_spread),
                "gain_linear_spread": float(gain_spread),
            }
        )
    return merged, report


def _infer_circuit_type(frequencies, gains):
    count = len(frequencies)
    if count < 3:
        return "unknown"
    peak_index = int(np.argmax(gains))
    peak = float(gains[peak_index])
    trough_index = int(np.argmin(gains))
    trough = float(gains[trough_index])
    low = float(gains[0])
    high = float(gains[-1])
    if 0 < trough_index < count - 1 and low - trough >= 1.0 and high - trough >= 1.0:
        return "bandstop"
    if 0 < peak_index < count - 1 and peak - low >= 1.0 and peak - high >= 1.0:
        return "bandpass"
    x = np.log10(frequencies)
    slope = float(np.polyfit(x, gains, 1)[0])
    third = max(1, count // 3)
    low_median = float(np.median(gains[:third]))
    high_median = float(np.median(gains[-third:]))
    if high_median <= low_median - 0.5 and slope < -0.25:
        return "lowpass"
    if high_median >= low_median + 0.5 and slope > 0.25:
        return "highpass"
    if count >= 4:
        half = count // 2
        left_slope = float(np.polyfit(x[:half], gains[:half], 1)[0]) if half >= 2 else 0.0
        right_slope = (
            float(np.polyfit(x[half:], gains[half:], 1)[0]) if count - half >= 2 else 0.0
        )
        if left_slope > 0.2 and right_slope < -0.2:
            return "bandpass"
        if left_slope < -0.2 and right_slope > 0.2:
            return "bandstop"
        if 0 < peak_index < count - 1 and peak - low >= 0.5 and peak - high >= 0.5:
            return "bandpass"
        if 0 < trough_index < count - 1 and low - trough >= 0.5 and high - trough >= 0.5:
            return "bandstop"
    return "unknown"


def _passband_gain(frequencies, gains, circuit_type, window_db):
    count = len(gains)
    if circuit_type in ("lowpass", "highpass"):
        edge = gains[: min(3, count)] if circuit_type == "lowpass" else gains[-min(3, count) :][::-1]
        edge_value = float(edge[0])
        close = [float(value) for value in edge if abs(float(value) - edge_value) <= window_db]
        anchor = float(np.median(close)) if len(close) >= 3 else edge_value
        mask = np.abs(gains - anchor) <= window_db
        return anchor, int(mask.sum()), anchor
    if circuit_type == "bandpass":
        peak = int(np.argmax(gains))
        anchor = float(gains[peak])
        mask = np.abs(gains - anchor) <= window_db
        return anchor, int(mask.sum()), anchor
    if circuit_type == "bandstop":
        anchors = [
            float(np.median(gains[: min(3, count)])),
            float(np.median(gains[-min(3, count) :])),
        ]
        anchor = float(np.median(anchors))
        mask = np.abs(gains - anchor) <= window_db
        return anchor, int(mask.sum()), anchor
    return None, 0, None


def _make_interpolator(frequencies, gains):
    log_f = np.log10(np.asarray(frequencies, dtype=float))
    values = np.asarray(gains, dtype=float)
    if len(log_f) < 2:
        return None
    try:
        return PchipInterpolator(log_f, values, extrapolate=False)
    except ValueError:
        return None


def _crossing(indices, frequencies, gains, interpolator, target, rising):
    for index in indices:
        g1 = float(gains[index])
        g2 = float(gains[index + 1])
        if rising:
            bracket = g1 <= target <= g2
        else:
            bracket = g1 >= target >= g2
        if not bracket:
            continue
        f1 = float(frequencies[index])
        f2 = float(frequencies[index + 1])
        if abs(g1 - target) < 1e-12:
            return f1, (f1, f2)
        if abs(g2 - target) < 1e-12:
            return f2, (f1, f2)
        if interpolator is not None:
            try:
                root = brentq(
                    lambda x: float(interpolator(x)) - target,
                    math.log10(f1),
                    math.log10(f2),
                    xtol=1e-12,
                )
                return float(10.0 ** root), (f1, f2)
            except ValueError:
                pass
        span = g2 - g1
        fraction = 0.5 if abs(span) < 1e-15 else (target - g1) / span
        return float(f1 * (f2 / f1) ** fraction), (f1, f2)
    return None, None


def _fit_rolloff(frequencies, gains, mask):
    selected = np.where(mask)[0]
    if len(selected) < 3:
        return None
    x = np.log10(np.asarray(frequencies, dtype=float)[selected])
    y = np.asarray(gains, dtype=float)[selected]
    if np.ptp(x) <= 1e-12:
        return None
    slope, intercept = np.polyfit(x, y, 1)
    predicted = slope * x + intercept
    residual = y - predicted
    ss_res = float(np.dot(residual, residual))
    ss_tot = float(np.dot(y - y.mean(), y - y.mean()))
    r_squared = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0
    return {
        "slope_db_per_decade": float(slope),
        "intercept_db": float(intercept),
        "frequency_range_hz": [float(frequencies[selected[0]]), float(frequencies[selected[-1]])],
        "point_count": int(len(selected)),
        "r_squared": float(r_squared),
    }


def analyze_bode(
    measurements,
    *,
    circuit_type="auto",
    duplicate_tolerance=1e-3,
    min_confidence=0.35,
    cutoff_db=CUTOFF_DB,
    passband_window_db=1.0,
    validated_loop_gain=False,
):
    """Build a JSON-ready experimental Bode result from multiple measurements.

    Each measurement may be a transfer-analysis result dictionary (containing
    ``frequency_hz``, ``gain_db``, ``phase_deg`` and optionally ``confidence``)
    or a mapping/tuple with those three values.  Duplicate frequencies inside
    ``duplicate_tolerance`` (relative) are merged by confidence-weighted gain
    and circular phase averaging.
    """
    requested_type = _normalize_circuit_type(circuit_type)
    if measurements is None:
        raise ValueError("Provide a sequence of Bode measurements.")
    raw_points = []
    for item in measurements:
        point = _measurement_dict(item)
        if (
            not math.isfinite(point["frequency_hz"])
            or point["frequency_hz"] <= 0
            or not math.isfinite(point["gain_db"])
            or not math.isfinite(point["phase_deg"])
        ):
            raise ValueError("Bode measurement values must be finite and frequency must be positive.")
        point["confidence"] = float(max(0.0, min(1.0, point["confidence"])))
        raw_points.append(point)
    if not raw_points:
        raise ValueError("At least one Bode measurement is required.")

    merged, duplicate_report = _merge_duplicates(raw_points, float(duplicate_tolerance))
    merged.sort(key=lambda item: item["frequency_hz"])
    frequencies = np.array([item["frequency_hz"] for item in merged], dtype=float)
    gains = np.array([item["gain_db"] for item in merged], dtype=float)
    wrapped_phases = np.array([item["phase_deg"] for item in merged], dtype=float)
    unwrapped_phases = np.degrees(np.unwrap(np.radians(wrapped_phases)))
    for index, point in enumerate(merged):
        point["phase_wrapped_deg"] = float(wrapped_phases[index])
        point["phase_unwrapped_deg"] = float(unwrapped_phases[index])
        point["phase_deg"] = float(unwrapped_phases[index])
        point["reliable"] = bool(
            point.get("reliable", True) and point["confidence"] >= min_confidence
        )
        point["anomalous"] = False
        point["anomaly_gain_residual_db"] = None
        point["anomaly_phase_residual_deg"] = None
        point["anomaly_score"] = None
        point["warnings"] = list(point.get("warnings", []))
        if point["confidence"] < min_confidence:
            point["warnings"].append(
                f"Confidence {point['confidence']:.2f} is below {min_confidence:.2f}; "
                "excluded from feature fits."
            )

    reliable_points = [point for point in merged if point["reliable"]]
    warnings = []
    required = []
    if len(reliable_points) < len(merged):
        warnings.append(
            f"{len(merged) - len(reliable_points)} low-confidence/unreliable point(s) excluded from fits."
        )

    anomaly_result = bode_engineering.detect_anomalies(
        np.array([point["frequency_hz"] for point in reliable_points], dtype=float),
        np.array([point["gain_db"] for point in reliable_points], dtype=float),
        np.array([point["phase_unwrapped_deg"] for point in reliable_points], dtype=float),
        np.array([point["confidence"] for point in reliable_points], dtype=float),
    )
    for index, point in enumerate(reliable_points):
        anomaly_point = anomaly_result["points"][index] if anomaly_result["available"] else {
            "anomalous": False,
            "gain_residual_db": None,
            "phase_residual_deg": None,
            "score": None,
        }
        point["anomalous"] = bool(anomaly_point["anomalous"])
        point["anomaly_gain_residual_db"] = anomaly_point["gain_residual_db"]
        point["anomaly_phase_residual_deg"] = anomaly_point["phase_residual_deg"]
        point["anomaly_score"] = anomaly_point["score"]
        if point["anomalous"]:
            point["warnings"].append(
                "Anomalous measurement detected by local consistency check; excluded from feature fits."
            )
    anomalies = [
        {
            "frequency_hz": float(point["frequency_hz"]),
            "gain_db": float(point["gain_db"]),
            "phase_unwrapped_deg": float(point["phase_unwrapped_deg"]),
            "gain_residual_db": point["anomaly_gain_residual_db"],
            "phase_residual_deg": point["anomaly_phase_residual_deg"],
            "score": point["anomaly_score"],
            "reason": "Gain or phase disagrees with neighbouring local trend.",
        }
        for point in reliable_points
        if point["anomalous"]
    ]
    if anomalies:
        frequencies_text = ", ".join(f"{item['frequency_hz']:.6g} Hz" for item in anomalies[:4])
        warnings.append(
            f"{len(anomalies)} anomalous measurement point(s) detected and excluded from feature fits: "
            f"{frequencies_text}."
        )
        required.append(
            f"Recheck the anomalous measurement(s) at {frequencies_text} before relying on the fitted features."
        )
    fit_points = [point for point in reliable_points if not point["anomalous"]]

    if fit_points:
        fit_freq = np.array([point["frequency_hz"] for point in fit_points], dtype=float)
        fit_gain = np.array([point["gain_db"] for point in fit_points], dtype=float)
        fit_phase = np.array([point["phase_unwrapped_deg"] for point in fit_points], dtype=float)
        fit_conf = np.array([point["confidence"] for point in fit_points], dtype=float)
    else:
        fit_freq = np.array([], dtype=float)
        fit_gain = np.array([], dtype=float)
        fit_phase = np.array([], dtype=float)
        fit_conf = np.array([], dtype=float)
        warnings.append("No reliable measurements; cutoff/bandwidth/roll-off were not estimated.")
        required.append("Provide reliable measurements with confidence above the threshold.")

    resolved_type = requested_type
    if resolved_type == "auto":
        resolved_type = _infer_circuit_type(fit_freq, fit_gain) if len(fit_points) else "unknown"
        if resolved_type == "unknown":
            warnings.append(
                "Circuit type could not be determined from the available measurements."
            )
            required.append(
                "Provide reliable measurements spanning the passband and stopband, "
                "or set circuit_type explicitly."
            )

    passband_gain_db = None
    plateau_count = 0
    cutoff_hz = None
    lower_cutoff_hz = None
    upper_cutoff_hz = None
    bandwidth_hz = None
    center_frequency_hz = None
    cutoff_bracket = None
    lower_bracket = None
    upper_bracket = None
    low_side_rolloff = None
    high_side_rolloff = None
    rolloff = None

    if len(fit_points) >= 3 and resolved_type != "unknown":
        passband_gain_db, plateau_count, _ = _passband_gain(
            fit_freq, fit_gain, resolved_type, float(passband_window_db)
        )
        insufficient_plateau = resolved_type in ("lowpass", "highpass") and plateau_count < 2
        if plateau_count < 2:
            warnings.append(
                "Passband plateau is represented by fewer than two reliable points; "
                "cutoff/passband estimates are less certain."
            )
            required.append(
                "Add at least one more reliable measurement inside the passband plateau."
            )
        target = float(passband_gain_db) + float(cutoff_db)
        interpolator = _make_interpolator(fit_freq, fit_gain)
        if insufficient_plateau:
            warnings.append(
                f"{resolved_type} cutoff/bandwidth were not estimated without at least "
                "two reliable passband plateau points."
            )
        elif resolved_type == "lowpass":
            cutoff_hz, cutoff_bracket = _crossing(
                range(len(fit_freq) - 1), fit_freq, fit_gain, interpolator, target, rising=False
            )
            if cutoff_hz is not None:
                upper_cutoff_hz = cutoff_hz
                upper_bracket = cutoff_bracket
                bandwidth_hz = cutoff_hz
            else:
                if fit_gain[-1] > target:
                    required.append(
                        f"Add measurements above {fit_freq[-1]:.6g} Hz until gain falls "
                        f"below {target:.2f} dB to bracket the -3 dB cutoff."
                    )
                else:
                    required.append(
                        "Add lower-frequency passband measurements to establish the "
                        "low-pass plateau and bracket the -3 dB cutoff."
                    )
                warnings.append("Low-pass -3 dB cutoff could not be bracketed; no cutoff was fitted.")
        elif resolved_type == "highpass":
            cutoff_hz, cutoff_bracket = _crossing(
                range(len(fit_freq) - 1), fit_freq, fit_gain, interpolator, target, rising=True
            )
            if cutoff_hz is not None:
                lower_cutoff_hz = cutoff_hz
                lower_bracket = cutoff_bracket
            else:
                if fit_gain[0] > target:
                    required.append(
                        f"Add measurements below {fit_freq[0]:.6g} Hz until gain falls "
                        f"below {target:.2f} dB to bracket the high-pass cutoff."
                    )
                else:
                    required.append(
                        "Add higher-frequency passband measurements to establish the "
                        "high-pass plateau and bracket the -3 dB cutoff."
                    )
                warnings.append("High-pass -3 dB cutoff could not be bracketed; no cutoff was fitted.")
        elif resolved_type == "bandstop":
            trough_index = int(np.argmin(fit_gain))
            lower_cutoff_hz, lower_bracket = _crossing(
                range(trough_index), fit_freq, fit_gain, interpolator, target, rising=False
            )
            upper_cutoff_hz, upper_bracket = _crossing(
                range(trough_index, len(fit_freq) - 1),
                fit_freq,
                fit_gain,
                interpolator,
                target,
                rising=True,
            )
            if lower_cutoff_hz is None:
                if fit_gain[0] < target:
                    required.append(
                        f"Add measurements below {fit_freq[0]:.6g} Hz to establish the lower "
                        "band-stop passband and bracket the -3 dB cutoff."
                    )
                else:
                    required.append(
                        "Add measurements between the low-frequency passband and the notch to "
                        "bracket the lower band-stop -3 dB cutoff."
                    )
                warnings.append("Lower band-stop cutoff could not be bracketed.")
            if upper_cutoff_hz is None:
                if fit_gain[-1] < target:
                    required.append(
                        f"Add measurements above {fit_freq[-1]:.6g} Hz to establish the upper "
                        "band-stop passband and bracket the -3 dB cutoff."
                    )
                else:
                    required.append(
                        "Add measurements between the notch and the high-frequency passband to "
                        "bracket the upper band-stop -3 dB cutoff."
                    )
                warnings.append("Upper band-stop cutoff could not be bracketed.")
            if lower_cutoff_hz is not None and upper_cutoff_hz is not None:
                bandwidth_hz = float(upper_cutoff_hz - lower_cutoff_hz)
                center_frequency_hz = float(math.sqrt(lower_cutoff_hz * upper_cutoff_hz))
                cutoff_hz = center_frequency_hz
                cutoff_bracket = (lower_bracket[0], upper_bracket[1])
            else:
                warnings.append("Band-stop bandwidth requires both cutoff crossings; no bandwidth was fitted.")
        elif resolved_type == "bandpass":
            peak_index = int(np.argmax(fit_gain))
            lower_cutoff_hz, lower_bracket = _crossing(
                range(peak_index), fit_freq, fit_gain, interpolator, target, rising=True
            )
            upper_cutoff_hz, upper_bracket = _crossing(
                range(peak_index, len(fit_freq) - 1),
                fit_freq,
                fit_gain,
                interpolator,
                target,
                rising=False,
            )
            if lower_cutoff_hz is None:
                if fit_gain[0] > target:
                    required.append(
                        f"Add measurements below {fit_freq[0]:.6g} Hz to bracket the lower "
                        "band-pass -3 dB cutoff."
                    )
                else:
                    required.append(
                        "Add measurements between the low-side stopband and the peak to "
                        "bracket the lower band-pass -3 dB cutoff."
                    )
                warnings.append("Lower band-pass cutoff could not be bracketed.")
            if upper_cutoff_hz is None:
                if fit_gain[-1] > target:
                    required.append(
                        f"Add measurements above {fit_freq[-1]:.6g} Hz to bracket the upper "
                        "band-pass -3 dB cutoff."
                    )
                else:
                    required.append(
                        "Add measurements between the peak and high-side stopband to "
                        "bracket the upper band-pass -3 dB cutoff."
                    )
                warnings.append("Upper band-pass cutoff could not be bracketed.")
            if lower_cutoff_hz is not None and upper_cutoff_hz is not None:
                bandwidth_hz = float(upper_cutoff_hz - lower_cutoff_hz)
                center_frequency_hz = float(math.sqrt(lower_cutoff_hz * upper_cutoff_hz))
                cutoff_hz = center_frequency_hz
                cutoff_bracket = lower_bracket if upper_bracket is None else (lower_bracket[0], upper_bracket[1])
            else:
                warnings.append("Band-pass bandwidth requires both cutoff crossings; no bandwidth was fitted.")

        if cutoff_hz is not None:
            cutoff_bracket = cutoff_bracket
        if resolved_type == "lowpass" and cutoff_hz is not None:
            mask = fit_freq >= cutoff_hz * 2.0
            high_side_rolloff = _fit_rolloff(fit_freq, fit_gain, mask)
            if high_side_rolloff is None:
                required.append(
                    "Add at least three reliable measurements above the cutoff to estimate roll-off."
                )
                warnings.append("Low-pass high-frequency roll-off could not be fitted.")
            rolloff = high_side_rolloff
        elif resolved_type == "highpass" and cutoff_hz is not None:
            mask = fit_freq <= cutoff_hz / 2.0
            low_side_rolloff = _fit_rolloff(fit_freq, fit_gain, mask)
            if low_side_rolloff is None:
                required.append(
                    "Add at least three reliable measurements below the cutoff to estimate roll-off."
                )
                warnings.append("High-pass low-frequency roll-off could not be fitted.")
            rolloff = low_side_rolloff
        elif resolved_type == "bandpass":
            if lower_cutoff_hz is not None:
                low_side_rolloff = _fit_rolloff(
                    fit_freq, fit_gain, fit_freq <= lower_cutoff_hz / 2.0
                )
            if upper_cutoff_hz is not None:
                high_side_rolloff = _fit_rolloff(
                    fit_freq, fit_gain, fit_freq >= upper_cutoff_hz * 2.0
                )
            rolloff = high_side_rolloff if high_side_rolloff is not None else low_side_rolloff
            if low_side_rolloff is None and lower_cutoff_hz is not None:
                required.append(
                    "Add at least three reliable band-pass measurements below the lower cutoff "
                    "to estimate low-side roll-off."
                )
            if high_side_rolloff is None and upper_cutoff_hz is not None:
                required.append(
                    "Add at least three reliable band-pass measurements above the upper cutoff "
                    "to estimate high-side roll-off."
                )
    elif len(fit_points) < 3:
        warnings.append(
            f"Only {len(fit_points)} reliable measurement(s); at least three are required "
            "for cutoff/bandwidth/roll-off estimation."
        )
        required.append(
            "Add reliable measurements on both sides of the expected -3 dB crossing(s); "
            "cutoff and bandwidth were not estimated."
        )

    if resolved_type == "highpass" and lower_cutoff_hz is not None:
        warnings.append(
            "High-pass bandwidth extends to infinite frequency; no finite bandwidth was fitted."
        )

    resonance = bode_engineering.estimate_resonance(
        fit_freq,
        fit_gain,
        resolved_type,
        bandwidth_hz,
        lower_bracket_hz=lower_bracket,
        upper_bracket_hz=upper_bracket,
    )
    passband_ripple = bode_engineering.estimate_passband_ripple(
        fit_freq, fit_gain, resolved_type, passband_gain_db, float(passband_window_db)
    )
    stopband_attenuation = bode_engineering.estimate_stopband_attenuation(
        fit_freq,
        fit_gain,
        resolved_type,
        passband_gain_db,
        lower_cutoff_hz,
        upper_cutoff_hz,
    )
    group_delay = bode_engineering.analyze_group_delay(fit_freq, fit_phase, fit_conf)
    gain_slope = bode_engineering.analyze_gain_slope(fit_freq, fit_gain)
    filter_order = bode_engineering.estimate_filter_order(
        resolved_type, low_side_rolloff, high_side_rolloff
    )
    measurement_uncertainty = bode_engineering.analyze_uncertainty(
        fit_freq,
        fit_phase,
        anomaly_result,
        cutoff_frequency_hz=cutoff_hz,
        lower_cutoff_hz=lower_cutoff_hz,
        upper_cutoff_hz=upper_cutoff_hz,
        cutoff_bracket_hz=cutoff_bracket,
        lower_bracket_hz=lower_bracket,
        upper_bracket_hz=upper_bracket,
        bandwidth_hz=bandwidth_hz,
    )
    loop_margins = bode_engineering.analyze_loop_margins(
        fit_freq,
        fit_gain,
        fit_phase,
        validated_loop_gain=bool(validated_loop_gain),
    )
    if resolved_type in ("bandpass", "bandstop") and not resonance["available"] and resonance["reason"]:
        warnings.append(resonance["reason"])
        required.append(
            "Add reliable measurements on both sides of the resonant peak/notch to estimate its frequency and Q."
        )
    if validated_loop_gain and not (loop_margins["phase_margin_deg"] is not None and loop_margins["gain_margin_db"] is not None):
        if loop_margins["reason"]:
            warnings.append(loop_margins["reason"])

    final_points = []
    for point in merged:
        clean = dict(point)
        clean["phase_deg"] = clean["phase_unwrapped_deg"]
        clean["warnings"] = list(clean.get("warnings", []))
        final_points.append(clean)

    reliable_confidences = [point["confidence"] for point in fit_points]
    overall_confidence = float(np.mean(reliable_confidences)) if reliable_confidences else 0.0
    curve = {
        "frequency_hz": [float(value) for value in frequencies],
        "gain_db": [float(value) for value in gains],
        "phase_deg": [float(value) for value in unwrapped_phases],
        "phase_unwrapped_deg": [float(value) for value in unwrapped_phases],
        "phase_wrapped_deg": [float(value) for value in wrapped_phases],
    }
    chart_data = [
        {
            "frequency_hz": point["frequency_hz"],
            "gain_db": point["gain_db"],
            "phase_deg": point["phase_unwrapped_deg"],
            "phase_wrapped_deg": point["phase_wrapped_deg"],
            "confidence": point["confidence"],
            "reliable": point["reliable"],
            "anomalous": point.get("anomalous", False),
        }
        for point in final_points
    ]
    result = {
        "circuit_type": resolved_type,
        "requested_circuit_type": requested_type,
        "point_count": len(final_points),
        "reliable_point_count": len(fit_points),
        "anomalous_point_count": len(anomalies),
        "confidence": overall_confidence,
        "points": final_points,
        "curve": curve,
        "chart": {
            "x_scale": "log",
            "x_label": "Frequency (Hz)",
            "series": [
                {"name": "gain_db", "x": "frequency_hz", "y": "gain_db", "axis": "gain"},
                {
                    "name": "phase_deg",
                    "x": "frequency_hz",
                    "y": "phase_deg",
                    "axis": "phase",
                },
            ],
            "data": chart_data,
        },
        "passband_gain_db": None if passband_gain_db is None else float(passband_gain_db),
        "passband_plateau_points": int(plateau_count),
        "cutoff_frequency_hz": None if cutoff_hz is None else float(cutoff_hz),
        "lower_cutoff_hz": None if lower_cutoff_hz is None else float(lower_cutoff_hz),
        "upper_cutoff_hz": None if upper_cutoff_hz is None else float(upper_cutoff_hz),
        "cutoff_bracket_hz": None
        if cutoff_bracket is None
        else [float(cutoff_bracket[0]), float(cutoff_bracket[1])],
        "bandwidth_hz": None if bandwidth_hz is None else float(bandwidth_hz),
        "center_frequency_hz": None if center_frequency_hz is None else float(center_frequency_hz),
        "rolloff_db_per_decade": None
        if rolloff is None
        else float(rolloff["slope_db_per_decade"]),
        "low_frequency_rolloff_db_per_decade": None
        if low_side_rolloff is None
        else float(low_side_rolloff["slope_db_per_decade"]),
        "high_frequency_rolloff_db_per_decade": None
        if high_side_rolloff is None
        else float(high_side_rolloff["slope_db_per_decade"]),
        "rolloff": rolloff,
        "low_side_rolloff": low_side_rolloff,
        "high_side_rolloff": high_side_rolloff,
        "duplicates_merged": duplicate_report,
        "uncertainty": {
            "cutoff_bracket_hz": None
            if cutoff_bracket is None
            else [float(cutoff_bracket[0]), float(cutoff_bracket[1])],
            "reliable_point_count": len(fit_points),
            "total_point_count": len(final_points),
            "min_reliable_frequency_hz": float(fit_freq[0]) if len(fit_freq) else None,
            "max_reliable_frequency_hz": float(fit_freq[-1]) if len(fit_freq) else None,
            "frequency_span_decades": float(math.log10(fit_freq[-1] / fit_freq[0]))
            if len(fit_freq) >= 2
            else None,
            "passband_window_db": float(passband_window_db),
            "confidence": overall_confidence,
        },
        "resonant_frequency_hz": resonance["resonant_frequency_hz"],
        "peak_frequency_hz": resonance["peak_frequency_hz"],
        "peak_gain_db": resonance["peak_gain_db"],
        "notch_frequency_hz": resonance["notch_frequency_hz"],
        "notch_gain_db": resonance["notch_gain_db"],
        "quality_factor_q": resonance["quality_factor_q"],
        "resonance": resonance,
        "passband_ripple_db": passband_ripple["passband_ripple_db"],
        "passband_ripple": passband_ripple,
        "stopband_attenuation_db": stopband_attenuation["stopband_attenuation_db"],
        "stopband_max_attenuation_db": stopband_attenuation["stopband_max_attenuation_db"],
        "stopband_attenuation": stopband_attenuation,
        "group_delay_s": group_delay["group_delay_s"],
        "group_delay": group_delay,
        "gain_slope_db_per_decade": gain_slope["gain_slope_db_per_decade"],
        "gain_slope_db_per_octave": gain_slope["gain_slope_db_per_octave"],
        "gain_slope": gain_slope,
        "filter_order_estimate": filter_order["filter_order_estimate"],
        "filter_order": filter_order,
        "validated_loop_gain": bool(validated_loop_gain),
        "phase_margin_deg": loop_margins["phase_margin_deg"],
        "gain_margin_db": loop_margins["gain_margin_db"],
        "loop_margins": loop_margins,
        "measurement_uncertainty": measurement_uncertainty,
        "anomalies": anomalies,
        "anomaly_detection": {
            "available": anomaly_result["available"],
            "reason": anomaly_result["reason"],
            "point_count": anomaly_result["point_count"],
            "gain_threshold_db": anomaly_result["gain_threshold_db"],
            "phase_threshold_deg": anomaly_result["phase_threshold_deg"],
            "gain_noise_estimate_db": anomaly_result["gain_noise_estimate_db"],
            "phase_noise_estimate_deg": anomaly_result["phase_noise_estimate_deg"],
            "anomalous_indices": anomaly_result["anomalous_indices"],
        },
        "warnings": warnings,
        "required_measurements": list(dict.fromkeys(required)),
    }
    result["next_measurement_suggestions"] = bode_engineering.suggest_measurements(
        final_points, result
    )
    return result


def _load_csv_payload(payload):
    if isinstance(payload, (bytes, bytearray, memoryview)):
        return bytes(payload)
    if isinstance(payload, (str, Path)):
        path = Path(payload)
        if path.is_file():
            return path.read_bytes()
        if isinstance(payload, str) and ("\n" in payload or "," in payload or ";" in payload or "\t" in payload):
            return payload
        raise ValueError(f"CSV file not found: {payload}")
    raise ValueError("CSV payload must be bytes, CSV text, or a local path.")


def analyze_bode_csv(measurements, input_channel, output_channel, **kwargs):
    """Analyze a sequence of CSV measurements and build an experimental Bode result.

    Each item may be a mapping with ``csv``/``raw`` data (and optional
    ``frequency_hz``, ``input_channel``, ``output_channel``), a tuple
    ``(frequency_hz, csv_data)``, or a pre-computed measurement mapping that
    already contains ``frequency_hz``, ``gain_db`` and ``phase_deg``.  CSV data
    may be bytes, CSV text or a local path; no network access is used.
    """
    from . import csv_transfer

    points = []
    for item in measurements:
        in_channel = input_channel
        out_channel = output_channel
        nominal_frequency = None
        if isinstance(item, (tuple, list)):
            if len(item) >= 2 and isinstance(item[1], (bytes, bytearray, memoryview, str, Path)):
                nominal_frequency = item[0]
                payload = item[1]
            elif len(item) == 1:
                payload = item[0]
            else:
                raise ValueError("CSV Bode items must be (frequency_hz, csv_data) or a mapping.")
            result = csv_transfer.analyze_csv_transfer(
                _load_csv_payload(payload), in_channel, out_channel
            )
            result = dict(result)
            result["measured_frequency_hz"] = result["frequency_hz"]
            if nominal_frequency is not None:
                result["frequency_hz"] = float(nominal_frequency)
            points.append(result)
            continue
        if not isinstance(item, dict):
            raise ValueError("Each Bode CSV measurement must be a mapping or tuple.")
        if "csv" in item or "raw" in item or "data" in item:
            payload = item.get("csv", item.get("raw", item.get("data")))
            nominal_frequency = item.get("frequency_hz", item.get("frequency"))
            in_channel = item.get("input_channel", in_channel)
            out_channel = item.get("output_channel", out_channel)
            result = csv_transfer.analyze_csv_transfer(
                _load_csv_payload(payload), in_channel, out_channel
            )
            point = dict(result)
            point["measured_frequency_hz"] = point["frequency_hz"]
            if nominal_frequency is not None:
                point["frequency_hz"] = float(nominal_frequency)
            if item.get("source") is not None:
                point["source"] = item["source"]
            points.append(point)
        else:
            points.append(item)
    return analyze_bode(points, **kwargs)


def _extract_simulation(simulated):
    if isinstance(simulated, dict):
        if "ac" in simulated:
            simulated = simulated["ac"]
        elif {"frequency_hz", "gain_db", "phase_deg"} <= set(simulated):
            f = np.atleast_1d(simulated["frequency_hz"])
            g = np.atleast_1d(simulated["gain_db"])
            p = np.atleast_1d(simulated["phase_deg"])
            simulated = np.column_stack([f, g, p])
        else:
            raise ValueError("Simulation mapping must contain 'ac' or frequency/gain/phase arrays.")
    array = np.asarray(simulated, dtype=float)
    if array.ndim != 2 or array.shape[1] < 3 or len(array) < 2:
        raise ValueError("Simulation AC sweep must have at least two rows of [frequency, gain_db, phase_deg].")
    array = array[:, :3]
    if not np.isfinite(array).all() or np.any(array[:, 0] <= 0):
        raise ValueError("Simulation AC sweep must contain finite values and positive frequencies.")
    order = np.argsort(array[:, 0])
    array = array[order]
    if not np.all(np.diff(array[:, 0]) > 0):
        raise ValueError("Simulation AC sweep frequencies must be unique and strictly increasing.")
    return array


def _simulation_band_edges(frequencies, gains):
    peak_index = int(np.argmax(gains))
    peak = float(gains[peak_index])
    target = peak + CUTOFF_DB

    def crossing(start, step):
        index = start
        while 0 <= index + step < len(frequencies):
            other = index + step
            g1 = float(gains[index])
            g2 = float(gains[other])
            if (g1 >= target >= g2) or (g1 <= target <= g2):
                f1 = float(frequencies[index])
                f2 = float(frequencies[other])
                if abs(g1 - g2) < 1e-15:
                    return f1
                fraction = (target - g1) / (g2 - g1)
                return float(f1 * (f2 / f1) ** fraction)
            index = other
        return None

    low = crossing(peak_index, -1)
    high = crossing(peak_index, 1)
    return low, high


def compare_theory(
    measured,
    simulated,
    *,
    gain_tolerance_db=1.0,
    phase_tolerance_deg=10.0,
    min_confidence=0.35,
    cutoff_tolerance_percent=None,
    bandwidth_tolerance_percent=None,
    theory_features=None,
):
    """Compare measured Bode data with an ngspice-style AC sweep.

    ``simulated`` may be the ``ac`` list from :class:`lab.spice.SpiceRunner`
    (columns frequency, gain dB, phase deg) or the simulation result dictionary
    containing it.  Simulation values are interpolated on a logarithmic
    frequency axis only inside the simulated range; points outside that range
    are flagged and never extrapolated.  Low-confidence/unreliable measured
    points are flagged and excluded from error metrics.
    """
    if isinstance(measured, dict) and "points" in measured:
        bode = measured
    else:
        bode = analyze_bode(measured, min_confidence=min_confidence)
    sim = _extract_simulation(simulated)
    sim_freq = sim[:, 0]
    sim_gain = sim[:, 1]
    sim_phase_unwrapped = np.degrees(np.unwrap(np.radians(sim[:, 2])))
    sim_log_f = np.log10(sim_freq)
    sim_gain_interp = PchipInterpolator(sim_log_f, sim_gain, extrapolate=False)
    sim_phase_interp = PchipInterpolator(sim_log_f, sim_phase_unwrapped, extrapolate=False)
    sim_low, sim_high = _simulation_band_edges(sim_freq, sim_gain)
    if theory_features is None:
        try:
            sim_points = [
                {
                    "frequency_hz": float(sim_freq[index]),
                    "gain_db": float(sim_gain[index]),
                    "phase_deg": float(sim[index, 2]),
                    "confidence": 1.0,
                }
                for index in range(len(sim_freq))
            ]
            theory_features = analyze_bode(
                sim_points,
                circuit_type="auto",
                duplicate_tolerance=0.0,
                min_confidence=0.0,
            )
        except (ValueError, TypeError):
            theory_features = {}

    warnings = []
    comparison_points = []
    usable = []
    unreliable = []
    out_of_range = []
    for index, point in enumerate(bode.get("points", [])):
        frequency = float(point["frequency_hz"])
        gain_measured = float(point["gain_db"])
        phase_measured = float(
            point.get("phase_unwrapped_deg", point.get("phase_deg", 0.0))
        )
        confidence = float(point.get("confidence", 1.0))
        anomalous = bool(point.get("anomalous", False))
        measurement_reliable = (
            bool(point.get("reliable", True))
            and confidence >= min_confidence
            and not anomalous
        )
        inside = float(sim_freq[0]) <= frequency <= float(sim_freq[-1])
        reasons = []
        if anomalous:
            reasons.append("anomalous measurement flagged by local consistency check")
        if not measurement_reliable and not anomalous:
            reasons.append(
                f"measurement confidence {confidence:.2f} below {min_confidence:.2f}"
            )
        if not inside:
            reasons.append(
                f"frequency {frequency:.6g} Hz outside simulated sweep "
                f"[{sim_freq[0]:.6g}, {sim_freq[-1]:.6g}] Hz"
            )
        result_point = {
            "index": index,
            "frequency_hz": frequency,
            "gain_measured_db": gain_measured,
            "phase_measured_deg": phase_measured,
            "confidence": confidence,
            "reliable": measurement_reliable,
            "inside_simulation_range": inside,
            "usable": measurement_reliable and inside,
            "reasons": reasons,
        }
        if inside:
            log_f = math.log10(frequency)
            gain_sim = float(sim_gain_interp(log_f))
            phase_sim_unwrapped = float(sim_phase_interp(log_f))
            phase_sim_wrapped = _wrap_deg(phase_sim_unwrapped)
            gain_deviation = float(gain_measured - gain_sim)
            phase_deviation = _wrap_deg(phase_measured - phase_sim_unwrapped)
            gain_status = (
                "inside"
                if abs(gain_deviation) <= gain_tolerance_db + 1e-12
                else "borderline"
                if abs(gain_deviation) <= 1.5 * gain_tolerance_db + 1e-12
                else "outside"
            )
            phase_status = (
                "inside"
                if abs(phase_deviation) <= phase_tolerance_deg + 1e-12
                else "borderline"
                if abs(phase_deviation) <= 1.5 * phase_tolerance_deg + 1e-12
                else "outside"
            )
            result_point.update(
                {
                    "gain_simulated_db": gain_sim,
                    "gain_deviation_db": gain_deviation,
                    "gain_abs_deviation_db": abs(gain_deviation),
                    "phase_simulated_deg": phase_sim_wrapped,
                    "phase_simulated_unwrapped_deg": phase_sim_unwrapped,
                    "phase_deviation_deg": phase_deviation,
                    "phase_abs_deviation_deg": abs(phase_deviation),
                    "gain_status": gain_status,
                    "phase_status": phase_status,
                    "status": "inside"
                    if gain_status == "inside" and phase_status == "inside"
                    else "borderline"
                    if gain_status != "outside" and phase_status != "outside"
                    else "outside",
                }
            )
            if measurement_reliable:
                usable.append(result_point)
        else:
            result_point.update(
                {
                    "gain_simulated_db": None,
                    "gain_deviation_db": None,
                    "gain_abs_deviation_db": None,
                    "phase_simulated_deg": None,
                    "phase_simulated_unwrapped_deg": None,
                    "phase_deviation_deg": None,
                    "phase_abs_deviation_deg": None,
                    "gain_status": "out_of_range",
                    "phase_status": "out_of_range",
                    "status": "out_of_range",
                }
            )
            out_of_range.append(
                {"frequency_hz": frequency, "reasons": list(reasons)}
            )
        if not measurement_reliable:
            unreliable.append(
                {"frequency_hz": frequency, "confidence": confidence, "reasons": list(reasons)}
            )
        comparison_points.append(result_point)

    if usable:
        gain_devs = np.array([point["gain_deviation_db"] for point in usable], dtype=float)
        phase_devs = np.array([point["phase_deviation_deg"] for point in usable], dtype=float)
        gain_mae = float(np.mean(np.abs(gain_devs)))
        gain_rmse = float(np.sqrt(np.mean(gain_devs * gain_devs)))
        phase_mae = float(np.mean(np.abs(phase_devs)))
        phase_rmse = float(np.sqrt(np.mean(phase_devs * phase_devs)))
        max_gain_dev = float(np.max(np.abs(gain_devs)))
        max_phase_dev = float(np.max(np.abs(phase_devs)))
        gain_inside = sum(point["gain_status"] == "inside" for point in usable)
        phase_inside = sum(point["phase_status"] == "inside" for point in usable)
        both_inside = sum(point["status"] == "inside" for point in usable)
        within_tolerance = bool(both_inside == len(usable))
        tolerance_evaluation = {
            "gain_tolerance_db": float(gain_tolerance_db),
            "phase_tolerance_deg": float(phase_tolerance_deg),
            "usable_points": len(usable),
            "gain_inside": int(gain_inside),
            "phase_inside": int(phase_inside),
            "both_inside": int(both_inside),
            "both_inside_fraction": float(both_inside / len(usable)),
            "gain_outside": int(len(usable) - gain_inside),
            "phase_outside": int(len(usable) - phase_inside),
            "within_tolerance": within_tolerance,
        }
        overall_status = "pass" if within_tolerance else "fail"
    else:
        gain_mae = gain_rmse = phase_mae = phase_rmse = None
        max_gain_dev = max_phase_dev = None
        warning = "No reliable measured points lie inside the simulated frequency range."
        if warning not in warnings:
            warnings.append(warning)
        tolerance_evaluation = {
            "gain_tolerance_db": float(gain_tolerance_db),
            "phase_tolerance_deg": float(phase_tolerance_deg),
            "usable_points": 0,
            "gain_inside": 0,
            "phase_inside": 0,
            "both_inside": 0,
            "both_inside_fraction": 0.0,
            "gain_outside": 0,
            "phase_outside": 0,
            "within_tolerance": False,
        }
        within_tolerance = False
        overall_status = "insufficient"

    # Cutoff/bandwidth comparison using the measured Bode features and the
    # simulated -3 dB crossings; nothing is extrapolated beyond the AC sweep.
    measured_lower = bode.get("lower_cutoff_hz")
    measured_upper = bode.get("upper_cutoff_hz")
    measured_circuit = bode.get("circuit_type")
    measured_cutoff = bode.get("cutoff_frequency_hz")
    measured_bandwidth = bode.get("bandwidth_hz")
    cutoff_comparison = {
        "variable": "cutoff frequency",
        "measured_hz": measured_cutoff,
        "simulated_hz": None,
        "deviation_hz": None,
        "deviation_percent": None,
        "measured_lower_hz": measured_lower,
        "measured_upper_hz": measured_upper,
        "simulated_lower_hz": sim_low,
        "simulated_upper_hz": sim_high,
        "lower": None,
        "upper": None,
        "bandwidth": None,
    }

    def edge_entry(measured_value, simulated_value):
        if measured_value is None or simulated_value is None:
            return None
        deviation = float(measured_value - simulated_value)
        percent = (
            float(100.0 * deviation / simulated_value)
            if abs(simulated_value) > 1e-15
            else None
        )
        return {
            "measured_hz": float(measured_value),
            "simulated_hz": float(simulated_value),
            "deviation_hz": deviation,
            "deviation_percent": percent,
        }

    if measured_lower is not None and sim_low is not None:
        cutoff_comparison["lower"] = edge_entry(measured_lower, sim_low)
    if measured_upper is not None and sim_high is not None:
        cutoff_comparison["upper"] = edge_entry(measured_upper, sim_high)

    if measured_circuit == "lowpass":
        primary = cutoff_comparison["upper"]
    elif measured_circuit == "highpass":
        primary = cutoff_comparison["lower"]
    elif measured_circuit == "bandpass":
        if cutoff_comparison["lower"] and cutoff_comparison["upper"]:
            simulated_center = math.sqrt(sim_low * sim_high)
            primary = edge_entry(measured_cutoff, simulated_center) if measured_cutoff else None
        else:
            primary = cutoff_comparison["upper"] or cutoff_comparison["lower"]
    else:
        primary = cutoff_comparison["upper"] or cutoff_comparison["lower"]
    if primary is not None:
        cutoff_comparison["simulated_hz"] = primary["simulated_hz"]
        cutoff_comparison["deviation_hz"] = primary["deviation_hz"]
        cutoff_comparison["deviation_percent"] = primary["deviation_percent"]
    elif measured_cutoff is None:
        warnings.append(
            "Measured cutoff frequency is unavailable; add the measurements listed "
            "by the Bode engine before comparing cutoff deviation."
        )
    simulated_bandwidth = None
    if sim_low is None and sim_high is not None:
        simulated_bandwidth = float(sim_high)
    elif sim_low is not None and sim_high is not None:
        simulated_bandwidth = float(sim_high - sim_low)
    if (
        measured_bandwidth is not None
        and simulated_bandwidth is not None
        and simulated_bandwidth > 0
    ):
        deviation = float(measured_bandwidth - simulated_bandwidth)
        cutoff_comparison["bandwidth"] = {
            "measured_hz": float(measured_bandwidth),
            "simulated_hz": simulated_bandwidth,
            "deviation_hz": deviation,
            "deviation_percent": 100.0 * deviation / simulated_bandwidth,
        }

    if cutoff_tolerance_percent is not None:
        cutoff_comparison["tolerance_percent"] = float(cutoff_tolerance_percent)
        if cutoff_comparison["deviation_percent"] is not None:
            cutoff_comparison["within_tolerance"] = bool(
                abs(cutoff_comparison["deviation_percent"]) <= cutoff_tolerance_percent
            )
        else:
            cutoff_comparison["within_tolerance"] = None
    if bandwidth_tolerance_percent is not None:
        cutoff_comparison["bandwidth_tolerance_percent"] = float(bandwidth_tolerance_percent)
        if cutoff_comparison["bandwidth"] is not None:
            cutoff_comparison["bandwidth"]["within_tolerance"] = bool(
                abs(cutoff_comparison["bandwidth"]["deviation_percent"] or 0.0)
                <= bandwidth_tolerance_percent
            )

    engineering_deviations = {}
    for key in (
        "passband_gain_db",
        "rolloff_db_per_decade",
        "resonant_frequency_hz",
        "notch_frequency_hz",
        "quality_factor_q",
        "passband_ripple_db",
        "stopband_attenuation_db",
        "stopband_max_attenuation_db",
        "group_delay_s",
        "gain_slope_db_per_decade",
        "gain_slope_db_per_octave",
        "filter_order_estimate",
    ):
        measured_value = bode.get(key)
        theoretical_value = theory_features.get(key) if isinstance(theory_features, dict) else None
        if (
            measured_value is None
            or theoretical_value is None
            or not isinstance(measured_value, (int, float))
            or not isinstance(theoretical_value, (int, float))
            or not math.isfinite(float(measured_value))
            or not math.isfinite(float(theoretical_value))
        ):
            continue
        deviation = float(measured_value) - float(theoretical_value)
        percent = (
            100.0 * deviation / abs(float(theoretical_value))
            if abs(float(theoretical_value)) > 1e-12
            else None
        )
        engineering_deviations[key] = {
            "measured": float(measured_value),
            "theoretical": float(theoretical_value),
            "deviation": deviation,
            "deviation_percent": percent,
        }

    return {
        "point_count": len(comparison_points),
        "usable_point_count": len(usable),
        "reliable_point_count": sum(point["reliable"] for point in comparison_points),
        "out_of_range_point_count": len(out_of_range),
        "points": comparison_points,
        "unreliable_points": unreliable,
        "out_of_range_points": out_of_range,
        "gain_mae_db": gain_mae,
        "gain_rmse_db": gain_rmse,
        "phase_mae_deg": phase_mae,
        "phase_rmse_deg": phase_rmse,
        "max_gain_deviation_db": max_gain_dev,
        "max_phase_deviation_deg": max_phase_dev,
        "cutoff": cutoff_comparison,
        "cutoff_deviation_hz": cutoff_comparison["deviation_hz"],
        "cutoff_deviation_percent": cutoff_comparison["deviation_percent"],
        "bandwidth_deviation_hz": cutoff_comparison["bandwidth"]["deviation_hz"]
        if cutoff_comparison["bandwidth"]
        else None,
        "bandwidth_deviation_percent": cutoff_comparison["bandwidth"]["deviation_percent"]
        if cutoff_comparison["bandwidth"]
        else None,
        "engineering_deviations": engineering_deviations,
        "measurement_tolerance": tolerance_evaluation,
        "within_tolerance": within_tolerance,
        "overall_status": overall_status,
        "measured_circuit_type": measured_circuit,
        "simulation_range_hz": [float(sim_freq[0]), float(sim_freq[-1])],
        "warnings": list(dict.fromkeys(warnings)),
    }


# Convenient aliases for integration code and tests.
build_bode = analyze_bode
compare_bode_to_theory = compare_theory
theory_vs_experiment = compare_theory

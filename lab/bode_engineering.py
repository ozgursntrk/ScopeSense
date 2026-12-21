"""Engineering-grade Bode feature extraction and measurement advice.

All functions operate on reliable, frequency-sorted measurement arrays and
never invent values when the data does not support an estimate.  Suggestions
are deterministic and use only the supplied experimental data unless the caller
explicitly passes an authorized theoretical summary (Practice mode).
"""

from __future__ import annotations

import math

import numpy as np

MIN_FREQUENCY_HZ = 1e-4
MAX_FREQUENCY_HZ = 1e11


def _finite(value):
    return value is not None and isinstance(value, (int, float, np.floating)) and math.isfinite(float(value))


def _wrapped_deg(angle):
    return float((float(angle) + 180.0) % 360.0 - 180.0)


def _robust_sigma(values):
    array = np.asarray([value for value in values if _finite(value)], dtype=float)
    if len(array) == 0:
        return None
    median = float(np.median(array))
    mad = float(np.median(np.abs(array - median)))
    return float(1.4826 * mad)


def _local_polynomial_prediction(xs, values, degree):
    xs = np.asarray(xs, dtype=float)
    values = np.asarray(values, dtype=float)
    degree = min(degree, len(xs) - 1)
    if degree < 1 or len(xs) < 2:
        return None
    matrix = np.vander(xs, degree + 1)
    try:
        coefficients, _, _, _ = np.linalg.lstsq(matrix, values, rcond=None)
    except np.linalg.LinAlgError:
        return None
    return float(coefficients[-1])


def detect_anomalies(frequencies, gains_db, phases_deg, confidences=None):
    """Flag isolated gain/phase outliers using leave-one-out local fits.

    At least five reliable points are required before any point can be called
    anomalous.  Smooth curves (including steep filter transitions) are modeled
    locally in log-frequency, while the threshold adapts to the robust residual
    scale.
    """
    frequencies = np.asarray(frequencies, dtype=float)
    gains = np.asarray(gains_db, dtype=float)
    phases = np.asarray(phases_deg, dtype=float)
    count = len(frequencies)
    if confidences is None:
        confidences = np.ones(count, dtype=float)
    confidences = np.asarray(confidences, dtype=float)
    points = [
        {
            "index": index,
            "anomalous": False,
            "gain_residual_db": None,
            "phase_residual_deg": None,
            "score": None,
        }
        for index in range(count)
    ]
    result = {
        "available": False,
        "reason": "At least five reliable measurements are required for anomaly detection.",
        "point_count": int(count),
        "gain_threshold_db": None,
        "phase_threshold_deg": None,
        "gain_noise_estimate_db": None,
        "phase_noise_estimate_deg": None,
        "points": points,
        "anomalous_indices": [],
    }
    if count < 5:
        return result

    log_f = np.log10(frequencies)
    active = set(range(1, count - 1))
    anomalous = set()
    max_removals = max(1, min(6, (count - 2) // 6))
    sigma_gain = sigma_phase = None
    gain_threshold = 2.0
    phase_threshold = 20.0
    for _ in range(max_removals + 1):
        for index in sorted(active):
            neighbors = sorted(
                (other for other in active if other != index),
                key=lambda other: abs(log_f[other] - log_f[index]),
            )[: min(4, len(active) - 1)]
            if len(neighbors) < 2:
                continue
            deltas = log_f[neighbors] - log_f[index]
            scale = max(float(np.max(np.abs(deltas))), 1e-12)
            xs = deltas / scale
            has_left = bool(np.any(deltas < 0))
            has_right = bool(np.any(deltas > 0))
            degree = 2 if len(neighbors) >= 4 and has_left and has_right else 1
            gain_pred = _local_polynomial_prediction(xs, gains[neighbors], degree)
            phase_pred = _local_polynomial_prediction(xs, phases[neighbors], degree)
            if gain_pred is None or phase_pred is None:
                points[index]["gain_residual_db"] = None
                points[index]["phase_residual_deg"] = None
                continue
            points[index]["gain_residual_db"] = float(gains[index] - gain_pred)
            points[index]["phase_residual_deg"] = float(phases[index] - phase_pred)
        gain_residuals = [
            points[index]["gain_residual_db"]
            for index in active
            if points[index]["gain_residual_db"] is not None
        ]
        phase_residuals = [
            points[index]["phase_residual_deg"]
            for index in active
            if points[index]["phase_residual_deg"] is not None
        ]
        if not gain_residuals or not phase_residuals:
            break
        sigma_gain = _robust_sigma(gain_residuals)
        sigma_phase = _robust_sigma(phase_residuals)
        gain_threshold = max(2.0, 4.0 * (sigma_gain or 0.0))
        phase_threshold = max(20.0, 4.0 * (sigma_phase or 0.0))
        scored = []
        for index in sorted(active):
            gain_res = points[index]["gain_residual_db"]
            phase_res = points[index]["phase_residual_deg"]
            if gain_res is None or phase_res is None:
                continue
            score = max(abs(gain_res) / gain_threshold, abs(phase_res) / phase_threshold)
            scored.append((score, index))
        if not scored:
            break
        score, worst_index = max(scored, key=lambda item: item[0])
        if score <= 1.0:
            break
        if len(anomalous) >= max_removals or len(active) <= 2:
            break
        anomalous.add(worst_index)
        active.discard(worst_index)
    raw_indices = sorted(anomalous)
    # Smooth steep transitions (notches, high-Q peaks) can produce several
    # adjacent large residuals.  Only isolated departures are treated as
    # measurement anomalies; contiguous runs are considered real curve shape.
    anomalous_indices = []
    run = []
    for index in raw_indices:
        if run and index == run[-1] + 1:
            run.append(index)
        else:
            if len(run) == 1:
                anomalous_indices.append(run[0])
            run = [index]
    if len(run) == 1:
        anomalous_indices.append(run[0])
    anomalous_set = set(anomalous_indices)
    for index, point in enumerate(points):
        gain_res = point["gain_residual_db"]
        phase_res = point["phase_residual_deg"]
        if gain_res is None or phase_res is None:
            continue
        point["score"] = float(max(abs(gain_res) / gain_threshold, abs(phase_res) / phase_threshold))
        point["anomalous"] = index in anomalous_set
    result.update(
        {
            "available": True,
            "reason": "",
            "gain_threshold_db": float(gain_threshold),
            "phase_threshold_deg": float(phase_threshold),
            "gain_noise_estimate_db": float(sigma_gain) if sigma_gain is not None else None,
            "phase_noise_estimate_deg": float(sigma_phase) if sigma_phase is not None else None,
            "anomalous_indices": anomalous_indices,
        }
    )
    return result


def estimate_resonance(
    frequencies,
    gains_db,
    circuit_type,
    bandwidth_hz,
    *,
    lower_bracket_hz=None,
    upper_bracket_hz=None,
):
    """Estimate resonant/notch frequency, peak gain and Q from band measurements."""
    result = {
        "available": False,
        "resonant_frequency_hz": None,
        "notch_frequency_hz": None,
        "peak_frequency_hz": None,
        "peak_gain_db": None,
        "notch_gain_db": None,
        "quality_factor_q": None,
        "quality_factor_note": "",
        "bandwidth_hz": None if bandwidth_hz is None else float(bandwidth_hz),
        "method": "Parabolic interpolation of the interior extremum in log-frequency",
        "reason": "",
    }
    frequencies = np.asarray(frequencies, dtype=float)
    gains = np.asarray(gains_db, dtype=float)
    if circuit_type not in ("bandpass", "bandstop"):
        result["reason"] = "Resonance features require explicit band-pass or band-stop data."
        return result
    if len(frequencies) < 3:
        result["reason"] = "At least three reliable points are required to locate a resonant peak or notch."
        return result
    if circuit_type == "bandpass":
        index = int(np.argmax(gains))
        if index == 0 or index == len(gains) - 1:
            result["reason"] = "Resonant peak is at the sweep edge; add measurements on both sides."
            return result
    else:
        index = int(np.argmin(gains))
        if index == 0 or index == len(gains) - 1:
            result["reason"] = "Notch minimum is at the sweep edge; add measurements on both sides."
            return result
    log_f = np.log10(frequencies[index - 1 : index + 2])
    local_gains = gains[index - 1 : index + 2]
    try:
        coefficients = np.polyfit(log_f, local_gains, 2)
    except (ValueError, np.linalg.LinAlgError):
        coefficients = None
    if coefficients is not None and abs(coefficients[0]) > 1e-12:
        vertex = -coefficients[1] / (2.0 * coefficients[0])
        if log_f[0] <= vertex <= log_f[2] and (
            (circuit_type == "bandpass" and coefficients[0] < 0)
            or (circuit_type == "bandstop" and coefficients[0] > 0)
        ):
            extreme_frequency = float(10.0 ** vertex)
            extreme_gain = float(np.polyval(coefficients, vertex))
        else:
            extreme_frequency = float(frequencies[index])
            extreme_gain = float(gains[index])
    else:
        extreme_frequency = float(frequencies[index])
        extreme_gain = float(gains[index])
    q_value = None
    q_note = ""
    if bandwidth_hz is not None and float(bandwidth_hz) > 0:
        bracket_ratios = []
        for bracket in (lower_bracket_hz, upper_bracket_hz):
            if bracket is not None and len(bracket) == 2 and float(bracket[0]) > 0:
                bracket_ratios.append(float(bracket[1]) / float(bracket[0]))
        if len(frequencies) < 5:
            q_note = "At least five reliable points are required for a quality-factor estimate."
        elif bracket_ratios and max(bracket_ratios) > 1.7:
            q_note = "Cutoff brackets are too wide for a reliable Q estimate; add measurements near the cutoffs."
        else:
            q_value = float(extreme_frequency / float(bandwidth_hz))
    if circuit_type == "bandpass":
        result.update(
            {
                "available": True,
                "resonant_frequency_hz": extreme_frequency,
                "peak_frequency_hz": extreme_frequency,
                "peak_gain_db": extreme_gain,
                "quality_factor_q": q_value,
                "quality_factor_note": q_note,
            }
        )
    else:
        result.update(
            {
                "available": True,
                "notch_frequency_hz": extreme_frequency,
                "notch_gain_db": extreme_gain,
                "quality_factor_q": q_value,
                "quality_factor_note": q_note,
            }
        )
    return result


def estimate_passband_ripple(frequencies, gains_db, circuit_type, passband_gain_db, window_db):
    """Peak-to-peak gain variation among reliable points in the passband plateau."""
    result = {
        "available": False,
        "passband_ripple_db": None,
        "point_count": 0,
        "window_db": float(window_db),
        "method": "Peak-to-peak gain of reliable points within the passband plateau window",
        "reason": "",
    }
    if passband_gain_db is None:
        result["reason"] = "Passband gain is not available."
        return result
    frequencies = np.asarray(frequencies, dtype=float)
    gains = np.asarray(gains_db, dtype=float)
    if len(frequencies) < 3:
        result["reason"] = "At least three reliable points are required for passband ripple."
        return result
    mask = np.abs(gains - float(passband_gain_db)) <= float(window_db)
    if circuit_type in ("lowpass", "highpass", "bandpass"):
        # The plateau definition already selects the passband neighborhood; keep
        # all points in that window and require multiple samples.
        selected = gains[mask]
    elif circuit_type == "bandstop":
        selected = gains[mask]
    else:
        selected = gains[mask]
    if len(selected) < 2:
        result["reason"] = "Passband plateau has fewer than two reliable points."
        return result
    result.update(
        {
            "available": True,
            "passband_ripple_db": float(np.ptp(selected)),
            "point_count": int(len(selected)),
        }
    )
    return result


def estimate_stopband_attenuation(
    frequencies,
    gains_db,
    circuit_type,
    passband_gain_db,
    lower_cutoff_hz,
    upper_cutoff_hz,
):
    """Stop-band attenuation relative to passband gain at the stop-band edge(s)."""
    result = {
        "available": False,
        "stopband_attenuation_db": None,
        "stopband_max_attenuation_db": None,
        "stopband_min_gain_db": None,
        "point_count": 0,
        "method": "Passband gain minus the maximum reliable gain in the stop-band region",
        "reason": "",
    }
    if passband_gain_db is None:
        result["reason"] = "Passband gain is not available."
        return result
    frequencies = np.asarray(frequencies, dtype=float)
    gains = np.asarray(gains_db, dtype=float)
    if len(frequencies) < 3:
        result["reason"] = "At least three reliable points are required for stop-band attenuation."
        return result
    mask = np.zeros(len(frequencies), dtype=bool)
    if circuit_type == "lowpass" and upper_cutoff_hz is not None:
        mask = frequencies >= float(upper_cutoff_hz) * 1.5
    elif circuit_type == "highpass" and lower_cutoff_hz is not None:
        mask = frequencies <= float(lower_cutoff_hz) / 1.5
    elif circuit_type == "bandpass":
        if lower_cutoff_hz is not None:
            mask |= frequencies <= float(lower_cutoff_hz) / 1.5
        if upper_cutoff_hz is not None:
            mask |= frequencies >= float(upper_cutoff_hz) * 1.5
    elif circuit_type == "bandstop" and lower_cutoff_hz is not None and upper_cutoff_hz is not None:
        mask = (frequencies >= float(lower_cutoff_hz)) & (frequencies <= float(upper_cutoff_hz))
    selected = gains[mask]
    if len(selected) < 1:
        result["reason"] = "No reliable stop-band points are available in the measured range."
        return result
    result.update(
        {
            "available": True,
            "stopband_attenuation_db": float(float(passband_gain_db) - float(np.max(selected))),
            "stopband_max_attenuation_db": float(float(passband_gain_db) - float(np.min(selected))),
            "stopband_min_gain_db": float(np.min(selected)),
            "point_count": int(len(selected)),
        }
    )
    return result


def analyze_group_delay(frequencies, phases_deg, confidences=None):
    """Local weighted slope of unwrapped phase gives group delay ``-dphi/domega``."""
    frequencies = np.asarray(frequencies, dtype=float)
    phases = np.asarray(phases_deg, dtype=float)
    count = len(frequencies)
    empty = {
        "available": False,
        "group_delay_s": None,
        "median_group_delay_s": None,
        "mean_group_delay_s": None,
        "min_group_delay_s": None,
        "max_group_delay_s": None,
        "points": [],
        "method": "Local weighted linear slope of unwrapped phase versus linear frequency",
        "reason": "",
    }
    if count < 2:
        empty["reason"] = "At least two reliable points are required for group delay."
        return empty
    if confidences is None:
        confidences = np.ones(count, dtype=float)
    confidences = np.asarray(confidences, dtype=float)
    phase_rad = np.radians(phases)
    delays = []
    samples = []
    window = min(5, count)
    half = window // 2
    for index in range(count):
        start = max(0, min(index - half, count - window))
        indices = list(range(start, start + window))
        selected_f = frequencies[indices]
        selected_p = phase_rad[indices]
        weights = np.sqrt(np.clip(confidences[indices], 1e-6, 1.0))
        if len(indices) < 2 or np.ptp(selected_f) <= 1e-12:
            delay = None
        else:
            design = np.column_stack([selected_f - selected_f[0], np.ones(len(indices))])
            try:
                coefficients, _, _, _ = np.linalg.lstsq(
                    design * weights[:, None], selected_p * weights, rcond=None
                )
                slope = float(coefficients[0])
                delay = float(-slope / (2.0 * math.pi)) if math.isfinite(slope) else None
            except np.linalg.LinAlgError:
                delay = None
        if delay is not None and math.isfinite(delay):
            delays.append(delay)
            samples.append(
                {"frequency_hz": float(frequencies[index]), "group_delay_s": float(delay), "window": int(len(indices))}
            )
    if not delays:
        empty["reason"] = "Group delay could not be estimated from the phase samples."
        return empty
    values = np.asarray(delays, dtype=float)
    median = float(np.median(values))
    return {
        "available": True,
        "group_delay_s": median,
        "median_group_delay_s": median,
        "mean_group_delay_s": float(np.mean(values)),
        "min_group_delay_s": float(np.min(values)),
        "max_group_delay_s": float(np.max(values)),
        "points": samples,
        "method": "Local weighted linear slope of unwrapped phase versus linear frequency",
        "reason": "",
    }


def analyze_gain_slope(frequencies, gains_db):
    """Least-squares gain slope over the full reliable frequency range."""
    frequencies = np.asarray(frequencies, dtype=float)
    gains = np.asarray(gains_db, dtype=float)
    empty = {
        "available": False,
        "gain_slope_db_per_decade": None,
        "gain_slope_db_per_octave": None,
        "intercept_db": None,
        "frequency_range_hz": None,
        "point_count": 0,
        "r_squared": None,
        "method": "Linear least squares of gain dB versus log10(frequency)",
        "reason": "",
    }
    if len(frequencies) < 2:
        empty["reason"] = "At least two reliable points are required for a gain slope."
        return empty
    x = np.log10(frequencies)
    slope, intercept = np.polyfit(x, gains, 1)
    predicted = slope * x + intercept
    residual = gains - predicted
    ss_res = float(np.dot(residual, residual))
    ss_tot = float(np.dot(gains - gains.mean(), gains - gains.mean()))
    r_squared = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0
    return {
        "available": True,
        "gain_slope_db_per_decade": float(slope),
        "gain_slope_db_per_octave": float(slope * math.log10(2.0)),
        "intercept_db": float(intercept),
        "frequency_range_hz": [float(frequencies[0]), float(frequencies[-1])],
        "point_count": int(len(frequencies)),
        "r_squared": float(r_squared),
        "method": "Linear least squares of gain dB versus log10(frequency)",
        "reason": "",
    }


def _order_from_fit(fit):
    if not fit:
        return None
    if int(fit.get("point_count", 0)) < 3:
        return None
    if float(fit.get("r_squared", 0.0)) < 0.85:
        return None
    slope = abs(float(fit.get("slope_db_per_decade", 0.0)))
    if slope < 3.0:
        return None
    return float(slope / 20.0)


def estimate_filter_order(circuit_type, low_side_fit, high_side_fit):
    """Estimate filter order from stop-band roll-off in dB/decade."""
    result = {
        "available": False,
        "filter_order_estimate": None,
        "filter_order_rounded": None,
        "low_side_order": None,
        "high_side_order": None,
        "method": "Stop-band roll-off magnitude divided by 20 dB/decade per order",
        "reason": "",
    }
    low_order = _order_from_fit(low_side_fit)
    high_order = _order_from_fit(high_side_fit)
    result["low_side_order"] = low_order
    result["high_side_order"] = high_order
    estimate = None
    if circuit_type == "lowpass":
        estimate = high_order
    elif circuit_type == "highpass":
        estimate = low_order
    elif circuit_type in ("bandpass", "bandstop"):
        if low_order is not None and high_order is not None:
            estimate = float(low_order + high_order)
    if estimate is None or estimate <= 0:
        result["reason"] = (
            "Reliable stop-band roll-off on the required side(s) is insufficient for an order estimate."
        )
        return result
    result.update(
        {
            "available": True,
            "filter_order_estimate": float(estimate),
            "filter_order_rounded": int(round(estimate)),
            "reason": "",
        }
    )
    return result


def analyze_uncertainty(
    frequencies,
    phases_deg,
    anomaly_result,
    *,
    cutoff_frequency_hz=None,
    lower_cutoff_hz=None,
    upper_cutoff_hz=None,
    cutoff_bracket_hz=None,
    lower_bracket_hz=None,
    upper_bracket_hz=None,
    bandwidth_hz=None,
):
    """Estimate measurement uncertainty from robust noise and cutoff brackets."""
    frequencies = np.asarray(frequencies, dtype=float)
    count = len(frequencies)
    result = {
        "available": False,
        "gain_standard_uncertainty_db": None,
        "phase_standard_uncertainty_deg": None,
        "gain_noise_estimate_db": None,
        "phase_noise_estimate_deg": None,
        "frequency_spacing_decades_median": None,
        "frequency_spacing_decades_max": None,
        "cutoff_uncertainty_hz": None,
        "cutoff_relative_uncertainty_percent": None,
        "lower_cutoff_uncertainty_hz": None,
        "upper_cutoff_uncertainty_hz": None,
        "bandwidth_uncertainty_hz": None,
        "point_count": int(count),
        "method": "Robust MAD of leave-one-out residuals plus -3 dB bracket half-widths",
        "reason": "",
    }
    if count >= 2:
        spacing = np.diff(np.log10(frequencies))
        result["frequency_spacing_decades_median"] = float(np.median(spacing))
        result["frequency_spacing_decades_max"] = float(np.max(spacing))
    if anomaly_result and anomaly_result.get("available"):
        gain_noise = anomaly_result.get("gain_noise_estimate_db")
        phase_noise = anomaly_result.get("phase_noise_estimate_deg")
        result["gain_noise_estimate_db"] = gain_noise
        result["phase_noise_estimate_deg"] = phase_noise
        if gain_noise is not None and count > 0:
            result["gain_standard_uncertainty_db"] = float(gain_noise / math.sqrt(count))
        if phase_noise is not None and count > 0:
            result["phase_standard_uncertainty_deg"] = float(phase_noise / math.sqrt(count))

    def bracket_half(bracket):
        if bracket is None or len(bracket) != 2:
            return None
        lo, hi = float(bracket[0]), float(bracket[1])
        if not (math.isfinite(lo) and math.isfinite(hi)):
            return None
        return abs(hi - lo) / 2.0

    lower_unc = bracket_half(lower_bracket_hz)
    upper_unc = bracket_half(upper_bracket_hz)
    result["lower_cutoff_uncertainty_hz"] = lower_unc
    result["upper_cutoff_uncertainty_hz"] = upper_unc
    if lower_unc is not None and upper_unc is not None:
        result["bandwidth_uncertainty_hz"] = float(math.hypot(lower_unc, upper_unc))
    if cutoff_bracket_hz is not None:
        cutoff_unc = bracket_half(cutoff_bracket_hz)
        result["cutoff_uncertainty_hz"] = cutoff_unc
        if cutoff_frequency_hz is not None and cutoff_frequency_hz > 0 and cutoff_unc is not None:
            result["cutoff_relative_uncertainty_percent"] = float(
                100.0 * cutoff_unc / float(cutoff_frequency_hz)
            )
    elif lower_unc is not None or upper_unc is not None:
        cutoff_unc = max(value for value in (lower_unc, upper_unc) if value is not None)
        result["cutoff_uncertainty_hz"] = float(cutoff_unc)
        if cutoff_frequency_hz is not None and cutoff_frequency_hz > 0:
            result["cutoff_relative_uncertainty_percent"] = float(
                100.0 * cutoff_unc / float(cutoff_frequency_hz)
            )
    if (
        result["cutoff_uncertainty_hz"] is not None
        or result["gain_noise_estimate_db"] is not None
        or result["frequency_spacing_decades_median"] is not None
    ):
        result["available"] = True
    else:
        result["reason"] = "Insufficient measurements for uncertainty estimation."
    return result


def analyze_loop_margins(frequencies, gains_db, phases_deg, *, validated_loop_gain=False):
    """Compute phase/gain margins only for explicitly validated loop-gain data."""
    result = {
        "validated_loop_gain": bool(validated_loop_gain),
        "phase_margin_deg": None,
        "gain_margin_db": None,
        "gain_crossover_hz": None,
        "phase_crossover_hz": None,
        "method": "Log-frequency interpolation of validated loop-gain 0 dB and -180 degree crossings",
        "reason": "",
    }
    if not validated_loop_gain:
        result["reason"] = (
            "Phase margin and gain margin require validated loop-gain data; "
            "closed-loop transfer measurements are not sufficient."
        )
        return result
    frequencies = np.asarray(frequencies, dtype=float)
    gains = np.asarray(gains_db, dtype=float)
    phases = np.asarray(phases_deg, dtype=float)
    if len(frequencies) < 5:
        result["reason"] = "At least five validated loop-gain points are required for stability margins."
        return result
    x = np.log10(frequencies)
    gain_cross = None
    phase_cross = None
    for index in range(len(frequencies) - 1):
        g1, g2 = float(gains[index]), float(gains[index + 1])
        if gain_cross is None and ((g1 <= 0.0 <= g2) or (g1 >= 0.0 >= g2)) and abs(g1 - g2) > 1e-12:
            fraction = (0.0 - g1) / (g2 - g1)
            log_f = float(x[index] + fraction * (x[index + 1] - x[index]))
            phase_at = float(phases[index] + fraction * (phases[index + 1] - phases[index]))
            gain_cross = (10.0 ** log_f, phase_at)
    # Locate the first phase crossing of -180 degrees (allow reversed sweeps).
    for index in range(len(frequencies) - 1):
        p1, p2 = float(phases[index]), float(phases[index + 1])
        if (p1 >= -180.0 >= p2) or (p1 <= -180.0 <= p2):
            if abs(p1 - p2) > 1e-12:
                fraction = (-180.0 - p1) / (p2 - p1)
                log_f = float(x[index] + fraction * (x[index + 1] - x[index]))
                gain_at = float(gains[index] + fraction * (gains[index + 1] - gains[index]))
                phase_cross = (10.0 ** log_f, gain_at)
                break
    if gain_cross is not None:
        result["gain_crossover_hz"] = float(gain_cross[0])
        result["phase_margin_deg"] = float(_wrapped_deg(180.0 + gain_cross[1]))
    if phase_cross is not None:
        result["phase_crossover_hz"] = float(phase_cross[0])
        result["gain_margin_db"] = float(-phase_cross[1])
    if gain_cross is None and phase_cross is None:
        result["reason"] = "Validated loop-gain sweep does not cross 0 dB or -180 degrees."
    elif gain_cross is None:
        result["reason"] = "Validated loop-gain sweep does not bracket the 0 dB gain crossover."
    elif phase_cross is None:
        result["reason"] = "Validated loop-gain sweep does not bracket the -180 degree phase crossover."
    return result


def suggest_measurements(points, analysis, *, theory=None, max_suggestions=6):
    """Recommend deterministic next measurement frequencies.

    Without an authorized ``theory`` summary (Exam mode) only experimental data
    and analysis results are used.  Recommending a measurement never fabricates
    a feature value.
    """
    suggestions = []
    reliable = sorted(
        [
            point
            for point in points
            if point.get("reliable", True) and not point.get("anomalous", False)
        ],
        key=lambda item: float(item.get("frequency_hz", 0.0)),
    )
    if not reliable:
        return []

    def add(kind, frequency, reason, priority="medium", basis="experimental_data"):
        try:
            value = float(frequency)
        except (TypeError, ValueError):
            return
        if not math.isfinite(value) or value < MIN_FREQUENCY_HZ or value > MAX_FREQUENCY_HZ:
            return
        for existing in suggestions:
            if abs(math.log10(existing["frequency_hz"] / value)) < 0.04:
                if priority == "high":
                    existing["priority"] = "high"
                return
        suggestions.append(
            {
                "kind": kind,
                "frequency_hz": float(value),
                "reason": reason,
                "priority": priority,
                "basis": basis,
            }
        )

    # Suspect outliers should be re-measured before adding unrelated points.
    for point in points:
        if point.get("anomalous"):
            add(
                "outlier_recheck",
                point.get("frequency_hz"),
                "Recheck the anomalous measurement or repeat it at this frequency.",
                "high",
            )
    # Large gaps in the measured frequency coverage.
    frequencies = [float(point["frequency_hz"]) for point in reliable]
    if len(frequencies) >= 2:
        log_f = [math.log10(value) for value in frequencies]
        gaps = [log_f[index + 1] - log_f[index] for index in range(len(log_f) - 1)]
        median_gap = float(np.median(gaps)) if gaps else 0.0
        for index, gap in enumerate(gaps):
            if gap > max(0.45, 2.8 * median_gap):
                midpoint = 10.0 ** ((log_f[index] + log_f[index + 1]) / 2.0)
                add(
                    "frequency_gap",
                    midpoint,
                    f"Large frequency gap between {bs_freq_text(frequencies[index])} and "
                    f"{bs_freq_text(frequencies[index + 1])}; measure inside this interval.",
                    "high" if gap >= 1.0 else "medium",
                )
    circuit_type = analysis.get("circuit_type")
    cutoff = analysis.get("cutoff_frequency_hz")
    lower_cutoff = analysis.get("lower_cutoff_hz")
    upper_cutoff = analysis.get("upper_cutoff_hz")
    passband_gain = analysis.get("passband_gain_db")
    # Cutoff neighborhood coverage.
    if circuit_type in ("lowpass", "highpass") and cutoff is not None:
        near = sum(1 for value in frequencies if cutoff / 1.35 <= value <= cutoff * 1.35)
        if near < 3:
            add(
                "cutoff_neighborhood",
                cutoff / 1.3,
                "Add measurements around the -3 dB cutoff for a tighter cutoff and slope estimate.",
                "high" if near < 2 else "medium",
            )
            add(
                "cutoff_neighborhood",
                cutoff * 1.3,
                "Add measurements around the -3 dB cutoff for a tighter cutoff and slope estimate.",
                "high" if near < 2 else "medium",
            )
    elif circuit_type in ("bandpass", "bandstop"):
        for edge, label in ((lower_cutoff, "lower cutoff"), (upper_cutoff, "upper cutoff")):
            if edge is None:
                continue
            near = sum(1 for value in frequencies if edge / 1.35 <= value <= edge * 1.35)
            if near < 3:
                add(
                    "cutoff_neighborhood",
                    edge / 1.3,
                    f"Add measurements around the band {label} for reliable -3 dB crossings.",
                    "medium",
                )
                add(
                    "cutoff_neighborhood",
                    edge * 1.3,
                    f"Add measurements around the band {label} for reliable -3 dB crossings.",
                    "medium",
                )
    elif circuit_type in ("lowpass", "highpass") and cutoff is None:
        if circuit_type == "lowpass":
            add("cutoff_neighborhood", frequencies[-1] * 2.0, "Extend the sweep to higher frequencies to bracket the low-pass cutoff.", "high")
            if passband_gain is None or len(reliable) < 3:
                add("passband_check", frequencies[0] * 0.5, "Add a low-frequency passband measurement.", "medium")
        else:
            add("cutoff_neighborhood", frequencies[0] * 0.5, "Extend the sweep to lower frequencies to bracket the high-pass cutoff.", "high")
            if passband_gain is None or len(reliable) < 3:
                add("passband_check", frequencies[-1] * 1.5, "Add a high-frequency passband measurement.", "medium")
    # Resonance peak/notch must be bracketed on both sides.
    if circuit_type in ("bandpass", "bandstop"):
        resonance = analysis.get("resonance") or {}
        center = resonance.get("resonant_frequency_hz") if circuit_type == "bandpass" else resonance.get("notch_frequency_hz")
        if center is None:
            extremes = [float(p["gain_db"]) for p in reliable]
            center = float(reliable[int(np.argmax(extremes) if circuit_type == "bandpass" else np.argmin(extremes))]["frequency_hz"])
        below = [value for value in frequencies if value < center / 1.05]
        above = [value for value in frequencies if value > center * 1.05]
        if not below:
            add("resonance_side", center / 1.6, "Measure the low-frequency side of the resonant feature.", "high")
        if not above:
            add("resonance_side", center * 1.6, "Measure the high-frequency side of the resonant feature.", "high")
        if below and above:
            nearest_below = max(below)
            nearest_above = min(above)
            if center / nearest_below > 1.8:
                add("resonance_side", math.sqrt(center * nearest_below), "Add a point between the low-side measurement and resonance.", "medium")
            if nearest_above / center > 1.8:
                add("resonance_side", math.sqrt(center * nearest_above), "Add a point between resonance and the high-side measurement.", "medium")
    # Passband plateau confirmation.
    plateau_points = int(analysis.get("passband_plateau_points") or 0)
    if circuit_type in ("lowpass", "highpass") and plateau_points < 2:
        if circuit_type == "lowpass":
            add("passband_check", max(MIN_FREQUENCY_HZ, frequencies[0] * 0.5), "Add another passband point to confirm the low-frequency plateau.", "medium")
        else:
            add("passband_check", min(MAX_FREQUENCY_HZ, frequencies[-1] * 1.5), "Add another passband point to confirm the high-frequency plateau.", "medium")
    elif circuit_type in ("bandpass", "bandstop") and plateau_points < 2 and len(reliable) < 4:
        add("passband_check", frequencies[0] * 0.5, "Add a passband measurement outside the resonant feature.", "medium")
        add("passband_check", frequencies[-1] * 1.5, "Add a passband measurement outside the resonant feature.", "medium")
    # Sparse data generally.
    if len(reliable) < 3:
        for value in frequencies:
            add("frequency_gap", value * 2.0, "Too few reliable points; add nearby measurements for a usable slope.", "high")
    # Authorized theoretical guidance is used only when the caller supplied it
    # (Practice mode / released results). Exam mode passes theory=None.
    if isinstance(theory, dict) and theory.get("available"):
        theory_pairs = (
            ("cutoff_neighborhood", theory.get("cutoff_frequency_hz"), "approved theoretical cutoff guidance"),
            ("resonance_side", theory.get("resonant_frequency_hz"), "approved theoretical resonance guidance"),
            ("resonance_side", theory.get("notch_frequency_hz"), "approved theoretical notch guidance"),
        )
        for kind, value, reason in theory_pairs:
            if value is None:
                continue
            near = sum(1 for freq in frequencies if 0.75 <= freq / float(value) <= 1.35)
            if near < 2:
                add(kind, float(value) * 0.85, f"Add measurements near the {reason} where coverage is sparse.", "low", "approved_theory")
                add(kind, float(value) * 1.15, f"Add measurements near the {reason} where coverage is sparse.", "low", "approved_theory")
    priority_order = {"high": 0, "medium": 1, "low": 2}
    suggestions.sort(key=lambda item: (priority_order.get(item["priority"], 9), item["frequency_hz"]))
    return suggestions[: int(max_suggestions)]


def bs_freq_text(value):
    value = float(value)
    if value >= 1e9:
        return f"{value / 1e9:.4g} GHz"
    if value >= 1e6:
        return f"{value / 1e6:.4g} MHz"
    if value >= 1e3:
        return f"{value / 1e3:.4g} kHz"
    return f"{value:.4g} Hz"

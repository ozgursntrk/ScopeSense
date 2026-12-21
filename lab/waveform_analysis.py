"""General waveform recognition and scope-style measurements.

The functions here operate on extracted time/voltage samples. They never assume that
the samples came from a real scope ADC: every measurement carries a resolution and
reliability note so callers can decide whether automatic evaluation is appropriate.
"""

import math

import numpy as np
from scipy.ndimage import median_filter
from scipy.optimize import minimize_scalar
from scipy.signal import savgol_filter

from .measurement_quality import (
    auto_eligible,
    clipping_assessment,
    not_applicable,
    reliability,
)
from .spectral_analysis import harmonic_spectrum
from .transient_analysis import (
    analytic_features,
    burst_features,
    crossing_frequency_features,
    detect_impulses,
    envelope_modulation_info,
    fit_am_model,
    fit_damped,
    fit_exponential,
    fit_frequency_modulation_cycles,
    fit_residual_tone,
    pulse_timing,
    pulse_train_analysis,
    robust_level_crossings,
    settle_time,
    slew_rate_measurement,
    trend_monotonic_fraction,
)

WAVEFORM_TYPES = (
    "sine",
    "square",
    "triangle",
    "sawtooth",
    "pwm",
    "half_wave_rectified",
    "full_wave_rectified",
    "clipped_sine",
    "dc",
    "noisy_unknown",
)

EXTENDED_WAVEFORM_TYPES = WAVEFORM_TYPES + (
    "multi_tone",
    "amplitude_modulation",
    "frequency_modulation",
    "chirp",
    "burst",
    "damped_oscillation",
    "exponential_rc",
    "narrow_duty_pwm",
    "asymmetric_triangle",
    "switching_ripple",
    "sine_with_harmonic_distortion",
    "crossover_distortion",
    "slew_rate_limited",
    "dc_with_ripple",
    "non_periodic_transient",
)

TWO_PI = 2.0 * math.pi
_PHASE_GRID = np.linspace(0.0, TWO_PI, 512, endpoint=False)
_PHASE_SIN = np.sin(_PHASE_GRID)
_PHASE_COS = np.cos(_PHASE_GRID)


def _template(kind, phase, param=None):
    phase = np.asarray(phase, dtype=float)
    if kind == "sine":
        return np.sin(phase)
    if kind == "triangle":
        return (2.0 / math.pi) * np.arcsin(np.sin(phase))
    if kind == "asymmetric_triangle":
        rise_fraction = 0.5 if param is None else float(param)
        frac = np.mod(phase / TWO_PI, 1.0)
        rise = -1.0 + 2.0 * frac / rise_fraction
        fall = 1.0 - 2.0 * (frac - rise_fraction) / (1.0 - rise_fraction)
        return np.where(frac < rise_fraction, rise, fall)
    if kind == "crossover":
        dead = 0.15 if param is None else float(param)
        sine = np.sin(phase)
        return np.sign(sine) * np.maximum(np.abs(sine) - dead, 0.0)
    if kind == "sawtooth":
        frac = np.mod(phase / TWO_PI, 1.0)
        return 2.0 * frac - 1.0
    if kind == "square":
        frac = np.mod(phase / TWO_PI, 1.0)
        return np.where(frac < 0.5, 1.0, -1.0)
    if kind == "square_soft":
        edge = 0.06 if param is None else float(param)
        frac = np.mod(phase / TWO_PI, 1.0)
        out = np.full_like(frac, -1.0)
        high = (frac >= edge / 2.0) & (frac <= 0.5 - edge / 2.0)
        out[high] = 1.0
        mask = (frac >= 0.0) & (frac < edge / 2.0)
        out[mask] = -1.0 + 2.0 * (frac[mask] + edge / 2.0) / edge
        mask = frac > 1.0 - edge / 2.0
        out[mask] = -1.0 + 2.0 * (frac[mask] - (1.0 - edge / 2.0)) / edge
        mask = np.abs(frac - 0.5) <= edge / 2.0
        out[mask] = 1.0 - 2.0 * (frac[mask] - (0.5 - edge / 2.0)) / edge
        return out
    if kind == "pwm":
        duty = 0.5 if param is None else float(param)
        frac = np.mod(phase / TWO_PI, 1.0)
        return np.where(frac < duty, 1.0, -1.0)
    if kind == "half_wave_rectified":
        return np.maximum(np.sin(phase), 0.0)
    if kind == "full_wave_rectified":
        return np.abs(np.sin(phase / 2.0))
    if kind == "clipped_sine":
        level = 0.85 if param is None else float(param)
        return np.clip(np.sin(phase), -level, level)
    if kind == "dc":
        return np.zeros_like(phase)
    raise ValueError(f"Unknown waveform template: {kind}")


def _template_phase(kind, param=None):
    values = _template(kind, _PHASE_GRID, param)
    s = (2.0 / len(values)) * float(np.dot(values, _PHASE_SIN))
    c = (2.0 / len(values)) * float(np.dot(values, _PHASE_COS))
    if math.hypot(s, c) < 1e-12:
        return 0.0
    return math.atan2(c, s)


def _fit_template(y, theta, kind, param, target_phase, phase_phase):
    """Fit offset + scale*template(theta+shift) with two possible polarities."""
    y_mean = float(np.mean(y))
    y_centred = y - y_mean
    sst = float(np.dot(y_centred, y_centred))
    if sst <= 1e-24:
        return None
    best = None
    for extra in (0.0, math.pi):
        shift = target_phase - phase_phase + extra
        tmpl = _template(kind, theta + shift, param)
        tmpl_centred = tmpl - float(np.mean(tmpl))
        denom = float(np.dot(tmpl_centred, tmpl_centred))
        if denom <= 1e-18:
            continue
        scale = float(np.dot(tmpl_centred, y_centred) / denom)
        offset = y_mean - scale * float(np.mean(tmpl))
        residual = y - (offset + scale * tmpl)
        sse = float(np.dot(residual, residual))
        r2 = 1.0 - sse / sst
        if best is None or sse < best["sse"]:
            best = {
                "r2": float(max(-1.0, min(1.0, r2))),
                "sse": sse,
                "scale": scale,
                "offset": offset,
                "parameter": param,
                "polarity": 1.0 if extra == 0.0 else -1.0,
                "shift": shift,
            }
    return best


def _robust_refit_template(y, theta, kind, param, fit, trim_percent=90.0):
    """Refit scale/offset after trimming extreme residual columns (sharp edges)."""
    if not fit or len(y) < 24:
        return fit
    tmpl = _template(kind, theta + float(fit["shift"]), param)
    residual = np.abs(y - (fit["offset"] + fit["scale"] * tmpl))
    threshold = float(np.percentile(residual, trim_percent))
    mask = residual <= threshold
    if int(np.sum(mask)) < max(12, len(y) // 4):
        return fit
    matrix = np.column_stack((np.ones(int(np.sum(mask))), tmpl[mask]))
    coeffs, *_ = np.linalg.lstsq(matrix, y[mask], rcond=None)
    offset, scale = float(coeffs[0]), float(coeffs[1])
    pred = offset + scale * tmpl
    sse = float(np.sum((y - pred) ** 2))
    sst = float(np.sum((y - np.mean(y)) ** 2))
    updated = dict(fit)
    updated["offset"] = offset
    updated["scale"] = scale
    updated["sse"] = sse
    updated["r2"] = float(max(-1.0, min(1.0, 1.0 - sse / max(sst, 1e-24))))
    updated["robust"] = True
    return updated


def _refine_template_fit(
    y, theta, kind, initial_fit, low, high, *, span=0.08, count=11
):
    """Locally refine a one-parameter template fit around a coarse optimum."""
    if not initial_fit:
        return initial_fit
    center = float(initial_fit["parameter"])
    low = max(float(low), center - span)
    high = min(float(high), center + span)
    if high <= low:
        return initial_fit
    best = initial_fit
    for param in np.linspace(low, high, count):
        value = round(float(param), 5)
        fit = _fit_template(y, theta, kind, value, 0.0, _template_phase(kind, value))
        if fit and fit["sse"] < best["sse"]:
            best = fit
    return best


def _harmonic_basis(t, frequency, harmonics, t0=0.0):
    omega = TWO_PI * frequency * (t - t0)
    columns = [np.ones(len(t))]
    for k in range(1, harmonics + 1):
        columns.append(np.sin(k * omega))
        columns.append(np.cos(k * omega))
    return np.column_stack(columns)


def _harmonic_fit(t, y, frequency, harmonics):
    t0 = float(t[0])
    matrix = _harmonic_basis(t, frequency, harmonics, t0)
    coeffs, *_ = np.linalg.lstsq(matrix, y, rcond=None)
    residual = y - matrix @ coeffs
    amplitudes = []
    for k in range(1, harmonics + 1):
        s = float(coeffs[2 * k - 1])
        c = float(coeffs[2 * k])
        amplitudes.append(math.hypot(s, c))
    fundamental = amplitudes[0] if amplitudes else 0.0
    thd = None
    if fundamental > 1e-12:
        harmonic_energy = sum(a * a for a in amplitudes[1:])
        thd = 100.0 * math.sqrt(harmonic_energy) / fundamental
    return {
        "coeffs": coeffs,
        "residual": residual,
        "amplitudes": amplitudes,
        "fundamental": fundamental,
        "phase": math.atan2(float(coeffs[2]), float(coeffs[1]))
        if len(coeffs) > 2
        else 0.0,
        "thd": thd,
        "noise_rms": float(np.sqrt(np.mean(residual * residual))),
    }


def _uniformize(t, y):
    t = np.asarray(t, dtype=float)
    y = np.asarray(y, dtype=float)
    if t.ndim != 1 or y.ndim != 1 or len(t) != len(y):
        raise ValueError("Provide matching one-dimensional time and voltage arrays.")
    if len(t) < 16:
        raise ValueError("Provide at least 16 samples for waveform analysis.")
    if not np.isfinite(t).all() or not np.isfinite(y).all():
        raise ValueError("Waveform samples must be finite.")
    steps = np.diff(t)
    if not np.all(steps > 0):
        raise ValueError("Time samples must be strictly increasing.")
    duration = float(t[-1] - t[0])
    if duration <= 0:
        raise ValueError("Waveform duration must be positive.")
    uniform = bool(np.max(np.abs(steps - np.median(steps))) <= 1e-4 * np.median(steps))
    if uniform and len(t) <= 4096:
        return t, y, float(np.median(steps))
    count = min(len(t), 4096)
    tu = np.linspace(t[0], t[-1], count)
    yu = np.interp(tu, t, y)
    return tu, yu, float((tu[-1] - tu[0]) / (count - 1))


def _flat_edge_fraction(y):
    smooth = median_filter(y, size=max(5, (len(y) // 80) | 1), mode="nearest")
    span = float(np.percentile(smooth, 99.5) - np.percentile(smooth, 0.5))
    if span <= 1e-15:
        return False, 0.0, 0.0, 0.0, 0.0
    tol = max(1e-12, 0.015 * span)
    top = float(np.mean(np.abs(smooth - np.max(smooth)) <= tol))
    bottom = float(np.mean(np.abs(smooth - np.min(smooth)) <= tol))
    flat = max(top, bottom)
    c = float(np.clip(1.0 - 2.0 * tol / span, -1.0, 1.0))
    sine_fraction = (math.pi - 2.0 * math.asin(c)) / (2.0 * math.pi)
    threshold = max(0.13, 1.4 * sine_fraction + 0.03)
    return bool(flat > threshold), flat, min(top, bottom), top, bottom


def _check_dc(y, meta):
    centred = y - float(np.mean(y))
    std = float(np.std(centred))
    span = float(np.ptp(y))
    robust_span = float(np.percentile(y, 99.5) - np.percentile(y, 0.5))
    mean = float(np.mean(y))
    if std <= 1e-12 or span <= 1e-12:
        return True
    pixel_volts = meta.get("pixel_volts")
    if pixel_volts and robust_span <= max(4.0 * float(pixel_volts), 1e-12):
        return True
    return bool(abs(mean) > 1e-12 and robust_span <= 0.003 * abs(mean))


def _crossing_times(t, signal, level, Rising):
    d = signal - level
    if Rising:
        idx = np.flatnonzero((d[:-1] <= 0.0) & (d[1:] > 0.0))
    else:
        idx = np.flatnonzero((d[:-1] >= 0.0) & (d[1:] < 0.0))
    out = []
    for i in idx:
        denom = d[i + 1] - d[i]
        frac = 0.0 if abs(denom) <= 1e-18 else -d[i] / denom
        frac = float(np.clip(frac, 0.0, 1.0))
        out.append(float(t[i] + frac * (t[i + 1] - t[i])))
    return out


def _median_noise_ratio(y):
    """High-frequency trace roughness via local quadratic-smoothing residual.

    Steep waveform edges are excluded so clean square/pulse trains are not
    mistaken for noisy traces. Unlike a median filter, local quadratic
    smoothing does not return exact zero residuals on monotonic smooth slopes.
    """
    y = np.asarray(y, dtype=float)
    if len(y) < 7:
        return 0.0
    span = float(np.percentile(y, 99.0) - np.percentile(y, 1.0))
    if span <= 1e-15:
        return 0.0
    smoothed = savgol_filter(y, 5, 2, mode="interp")
    residual = y - smoothed
    gradient = np.abs(np.gradient(y))
    median_gradient = float(np.median(gradient))
    mask = gradient <= max(5.0 * median_gradient, 0.02 * span)
    if int(np.sum(mask)) < max(8, len(y) // 5):
        mask = np.ones(len(y), dtype=bool)
    values = residual[mask]
    mad = float(np.median(np.abs(values - np.median(values)))) * 1.4826
    return float(mad / span)


def _duty_cycle(t, y, frequency, vmin, vmax):
    if not frequency or frequency <= 0:
        return None, False
    low, high = np.percentile(y, [0.5, 99.5])
    if high - low <= 1e-15:
        low, high = float(np.min(y)), float(np.max(y))
    span = high - low
    if span <= 1e-15:
        return None, False
    threshold = 0.5 * (low + high)
    period = 1.0 / frequency
    crossings = robust_level_crossings(t, y, threshold, period)
    rising = [item["time"] for item in crossings if item["direction"] > 0]
    falling = [item["time"] for item in crossings if item["direction"] < 0]
    if not rising or not falling:
        fraction = float(np.mean(y > threshold))
        if fraction <= 0.0 or fraction >= 1.0:
            return None, False
        return fraction, True
    durations = []
    for r in rising:
        later = [f for f in falling if 0.0 < f - r <= 0.98 * period]
        if later:
            durations.append(min(later) - r)
    if not durations:
        return None, False
    duty = float(np.median(durations) / period)
    return float(np.clip(duty, 0.0, 1.0)), True


def _edge_times(t, y, frequency, vmin, vmax, noise_ratio):
    if not frequency or frequency <= 0:
        return None
    span = vmax - vmin
    if span <= 1e-15:
        return None
    period = 1.0 / frequency
    dt = float(np.median(np.diff(t)))
    sample_count = period / dt if dt > 0 else 0.0
    low = vmin + 0.1 * span
    high = vmin + 0.9 * span
    low_cross = robust_level_crossings(t, y, low, period)
    high_cross = robust_level_crossings(t, y, high, period)
    rising_10 = [e["time"] for e in low_cross if e["direction"] > 0]
    rising_90 = [e["time"] for e in high_cross if e["direction"] > 0]
    falling_90 = [e["time"] for e in high_cross if e["direction"] < 0]
    falling_10 = [e["time"] for e in low_cross if e["direction"] < 0]
    rises = []
    for t10 in rising_10:
        candidates = [t90 for t90 in rising_90 if 0.0 < t90 - t10 < 0.90 * period]
        if candidates:
            rises.append(min(candidates) - t10)
    falls = []
    for t90 in falling_90:
        candidates = [t10 for t10 in falling_10 if 0.0 < t10 - t90 < 0.90 * period]
        if candidates:
            falls.append(min(candidates) - t90)
    result = {}
    for key, values in (("rise_time", rises), ("fall_time", falls)):
        if not values:
            result[key] = (None, False, False, 0.0)
            continue
        value = float(np.median(values))
        samples = value / dt if dt > 0 else 0.0
        resolution_limited = bool(samples < 3.5 or sample_count < 12.0)
        reliable = not resolution_limited
        result[key] = (value if reliable else None, reliable, resolution_limited, samples)
    return result


def _overshoot(t, y, waveform_type, noise_ratio):
    if waveform_type not in ("square", "pwm", "clipped_sine"):
        return None, not_applicable("not_applicable_to_waveform_type")
    if noise_ratio > 0.18:
        return None, reliability(False, 0.2, "noise_masks_ringing")
    vmin = float(np.min(y))
    vmax = float(np.max(y))
    mid = 0.5 * (vmin + vmax)
    top = y[y > mid]
    bottom = y[y < mid]
    if len(top) < 4 or len(bottom) < 4:
        return None, not_applicable("insufficient_level_samples")
    high_level = float(np.median(top))
    low_level = float(np.median(bottom))
    amplitude = high_level - low_level
    if amplitude <= 1e-12:
        return None, not_applicable("zero_pulse_amplitude")
    probe_high = float(np.percentile(y, 99.9))
    probe_low = float(np.percentile(y, 0.1))
    overshoot = max(0.0, (probe_high - high_level) / amplitude * 100.0)
    undershoot = max(0.0, (low_level - probe_low) / amplitude * 100.0)
    value = max(overshoot, undershoot)
    conf = max(0.2, min(0.95, 1.0 - noise_ratio * 3.0))
    return value, reliability(
        True,
        conf,
        "displayed_waveform_overshoot",
        overshoot_percent=round(overshoot, 3),
        undershoot_percent=round(undershoot, 3),
    )


def _derive_measurements(t, y, frequency, waveform_type, known_zero, noise_ratio):
    dt = float(np.median(np.diff(t)))
    period_samples = (1.0 / frequency / dt) if frequency and frequency > 0 else float(len(y))
    vmax = float(np.max(y))
    vmin = float(np.min(y))
    vpp = vmax - vmin
    mean = float(np.mean(y))
    rms_ac = float(np.std(y))
    rms = float(np.sqrt(np.mean(y * y))) if known_zero else None
    offset = mean if known_zero else None
    crest = None
    if rms_ac > 1e-15:
        peak_dev = max(abs(vmax - mean), abs(vmin - mean))
        crest = peak_dev / rms_ac
    duty, duty_found = _duty_cycle(t, y, frequency, vmin, vmax)
    edge = None
    if frequency and waveform_type not in ("dc", "noisy_unknown"):
        edge = _edge_times(t, y, frequency, vmin, vmax, noise_ratio)
    rise = edge["rise_time"] if edge else (None, False, False, 0.0)
    fall = edge["fall_time"] if edge else (None, False, False, 0.0)
    overshoot, overshoot_rel = _overshoot(t, y, waveform_type, noise_ratio)
    return {
        "vmax": vmax,
        "vmin": vmin,
        "vpp": vpp,
        "rms": rms,
        "rms_ac": rms_ac,
        "dc_offset": offset,
        "crest_factor": crest,
        "duty_cycle": duty,
        "rise_time": rise[0],
        "fall_time": fall[0],
        "overshoot": overshoot,
        "period_samples": period_samples,
        "dt": dt,
        "_duty_found": duty_found,
        "_rise": rise,
        "_fall": fall,
        "_overshoot_rel": overshoot_rel,
    }


def _dc_result(t, y, known_zero, meta):
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.0
    values = _derive_measurements(t, y, None, "dc", known_zero, 0.0)
    vpp = values["vpp"]
    pixel_volts = meta.get("pixel_volts")
    limit = 2.5 * float(pixel_volts) if pixel_volts else 1e-9
    perspective = float(meta.get("perspective", 0.0) or 0.0)
    noisy = bool(vpp > limit or (pixel_volts and perspective > 0.08))
    v_conf = 0.3 if noisy else 0.95
    level_reason = (
        "capture_noise_or_jitter_exceeds_resolution"
        if noisy
        else ("dc_ripple_or_capture_noise" if vpp > 1e-12 else "constant_dc")
    )
    rel = {
        "vmax": reliability(not noisy, v_conf, level_reason, auto_usable=not noisy),
        "vmin": reliability(not noisy, v_conf, level_reason, auto_usable=not noisy),
        "vpp": reliability(not noisy, v_conf, level_reason, auto_usable=not noisy),
        "rms": reliability(
            known_zero,
            0.95 if known_zero else 0.0,
            "" if known_zero else "ground_reference_required",
        ),
        "rms_ac": reliability(
            not noisy,
            0.9 if not noisy else 0.3,
            "ac_ripple_of_dc_trace" if not noisy else level_reason,
            auto_usable=not noisy,
        ),
        "frequency": not_applicable("dc_has_no_period"),
        "period": not_applicable("dc_has_no_period"),
        "duty_cycle": not_applicable("dc_has_no_period"),
        "rise_time": not_applicable("dc_has_no_edges"),
        "fall_time": not_applicable("dc_has_no_edges"),
        "dc_offset": reliability(
            known_zero and not noisy,
            0.95 if known_zero and not noisy else 0.2,
            "ground_reference_required"
            if not known_zero
            else ("" if not noisy else level_reason),
            auto_usable=known_zero and not noisy,
        ),
        "crest_factor": not_applicable("dc_has_no_ac_amplitude"),
        "overshoot": not_applicable("dc_has_no_edges"),
        "thd_percent": not_applicable("dc_has_no_period"),
    }
    advanced_defaults = {
        "thd_plus_n_percent": None,
        "spectral_purity": 0.0,
        "ripple_rms": float(values["rms_ac"]),
        "ripple_vpp": float(np.ptp(y - float(np.mean(y)))),
        "rc_time_constant": None,
        "damping_coefficient": None,
        "ringing_frequency": None,
        "settling_time": None,
        "pulse_width": None,
        "duty_cycle_jitter": None,
        "frequency_drift": None,
        "frequency_range": None,
        "slew_rate": None,
        "slew_rate_positive": None,
        "slew_rate_negative": None,
        "undershoot": None,
        "modulation_frequency": None,
        "modulation_depth": None,
        "frequency_deviation": None,
        "burst_width": None,
    }
    for key in advanced_defaults:
        if key not in rel:
            rel[key] = not_applicable("dc_waveform")
    rel["ripple_rms"] = reliability(
        not noisy,
        v_conf,
        "" if not noisy else level_reason,
        auto_usable=not noisy,
    )
    rel["ripple_vpp"] = reliability(
        not noisy,
        v_conf,
        "" if not noisy else level_reason,
        auto_usable=not noisy,
    )
    rel["thd_plus_n_percent"] = not_applicable("dc_has_no_period")
    rel["spectral_purity"] = not_applicable("dc_has_no_period")
    required = ["vmax", "vmin", "vpp", "rms", "dc_offset"]
    eligible, missing = auto_eligible(rel, required)
    result = {
        "type": "dc",
        "type_confidence": 0.97 if not noisy else 0.7,
        "ambiguous": False,
        "alternatives": [],
        "equivalent_types": [],
        "dominant_waveform": "dc",
        "dominant_type": "dc",
        "notes": ["No periodic component detected; waveform is DC/constant."],
        "features": {
            "frequency": None,
            "cycles_observed": 0.0,
            "period_samples": None,
            "harmonic_r2": None,
            "noise_ratio": 0.0,
            "thd_percent": None,
            "flat_top_fraction": 0.0,
            "flat_top": False,
            "template_r2": None,
            "candidate_scores": {},
            "spectral_purity": 0.0,
            "non_harmonic_amplitude_ratio": 0.0,
            "aliasing_risk": False,
            "samples_per_period": None,
        },
        "clipping": clipping_assessment(
            screen_clipped=bool(meta.get("screen_clipped", False)),
            flat_top=False,
        ),
        "frequency": None,
        "period": None,
        "vmax": values["vmax"],
        "vmin": values["vmin"],
        "vpp": values["vpp"],
        "rms": values["rms"],
        "rms_ac": values["rms_ac"],
        "dc_offset": values["dc_offset"],
        "duty_cycle": None,
        "rise_time": None,
        "fall_time": None,
        "crest_factor": None,
        "overshoot": None,
        "overshoot_percent": None,
        "thd_percent": None,
        "dominant_peaks": [],
        "non_harmonic_components": [],
        "non_harmonic_amplitude_ratio": 0.0,
        "harmonic_amplitudes": [],
        "sampling_rate_hz": float(1.0 / dt) if dt > 0 else None,
        "nyquist_hz": float(0.5 / dt) if dt > 0 else None,
        "samples_per_period": None,
        "aliasing_risk": False,
        "insufficient_sampling": False,
        "missing_periods": False,
        "reliability": rel,
        "auto_evaluation_eligible": bool(eligible),
        "auto_evaluation_blockers": list(missing),
        "known_zero": bool(known_zero),
        "resolution": {
            "sample_count": len(t),
            "time_step_s": float(np.median(np.diff(t))),
            "pixel_volts": meta.get("pixel_volts"),
            "samples_per_period": None,
            "sample_rate_note": (
                "Samples come from a photo/trace grid, not a calibrated scope ADC; "
                "DC ripple below pixel resolution is not reliable."
            ),
        },
    }
    for key, value in advanced_defaults.items():
        result[key] = value
    result["auto_evaluation_policy"] = {
        "global_eligible": bool(eligible),
        "required_measurements": required,
        "blockers": list(missing),
        "per_measurement": {
            key: {
                "reliable": bool(entry.get("reliable", False)),
                "auto_usable": bool(entry.get("auto_usable", False)),
                "reason": entry.get("reason", ""),
            }
            for key, entry in rel.items()
        },
        "alias_risk": False,
        "insufficient_sampling": False,
        "missing_periods": False,
        "screen_overflow": bool(result["clipping"].get("screen_overflow")),
        "signal_clipped": bool(result["clipping"].get("signal_clipped")),
        "classification_ambiguous": False,
    }
    return result


def _symmetric_sidebands(peaks, carrier, bin_width):
    if not peaks or not carrier or carrier <= 0:
        return False, []
    tolerance = max(2.0 * max(bin_width, 1e-12), 0.012 * carrier)
    carrier_peak = min(peaks, key=lambda item: abs(item["frequency"] - carrier))
    carrier_amp = max(float(carrier_peak["amplitude"]), 1e-15)
    others = [
        peak
        for peak in peaks
        if abs(float(peak["frequency"]) - carrier) > tolerance
    ]
    pairs = []
    for i, first in enumerate(others):
        partner_f = 2.0 * carrier - float(first["frequency"])
        if partner_f <= 0:
            continue
        for second in others[i + 1 :]:
            if abs(float(second["frequency"]) - partner_f) <= tolerance * 1.5:
                a1 = float(first["amplitude"])
                a2 = float(second["amplitude"])
                ratio = max(a1, a2) / max(min(a1, a2), 1e-15)
                if ratio <= 2.8 and max(a1, a2) >= 0.015 * carrier_amp:
                    pairs.append(
                        {
                            "low": min(float(first["frequency"]), float(second["frequency"])),
                            "high": max(float(first["frequency"]), float(second["frequency"])),
                            "ratio": round(ratio, 3),
                        }
                    )
                break
    return bool(pairs), pairs


def _segment_frequency(t, y, fallback):
    if len(t) < 16 or float(np.std(y)) <= 1e-15:
        return fallback
    dt = float(np.median(np.diff(t)))
    if dt <= 0:
        return fallback
    yc = y - float(np.mean(y))
    window = np.hanning(len(y))
    spec = np.abs(np.fft.rfft(yc * window))
    if len(spec) < 4:
        return fallback
    idx = int(np.argmax(spec[1:-1]) + 1)
    if spec[idx] <= 1e-15:
        return fallback
    return float(idx / (len(y) * dt))


def _evaluate_extended_waveform(
    t,
    y,
    *,
    dt,
    frequency,
    harmonic,
    low_harmonic,
    harmonic5_sse,
    harmonic_r2,
    spectral,
    fits,
    base_type,
    base_r2,
    base_confidence,
    base_ambiguous,
    noise_ratio,
    high_freq_noise,
    peak_ratio,
    cycles,
    meta,
    flat_top=False,
):
    """Detect advanced stationary/non-stationary waveform families."""
    duration = float(t[-1] - t[0])
    rms_ac = float(np.std(y))
    mean_y = float(np.mean(y))
    if rms_ac <= 1e-15:
        return {"override": None, "features": {}, "advanced": {}}
    analytic = analytic_features(t, y)
    env_mod = envelope_modulation_info(t, y)
    monotonic = trend_monotonic_fraction(y)
    fits = fits or {}
    notes = []
    override = None
    confidence = base_confidence
    ambiguous = base_ambiguous
    dominant = base_type
    details = {}
    abs_mean = abs(mean_y)
    dc_ratio = abs_mean / max(rms_ac, 1e-15)
    env_depth = float(env_mod.get("modulation_depth", 0.0))
    frequency_valid = (
        float(frequency)
        if frequency and np.isfinite(frequency) and frequency > 0
        else None
    )
    cross = crossing_frequency_features(t, y, rough_frequency=frequency_valid)
    pulse_train = pulse_train_analysis(t, y, frequency_hint=frequency_valid)
    f_med = cross.get("frequency")
    samples_per_period = (
        1.0 / (frequency_valid * dt) if frequency_valid and dt > 0 else None
    )

    alias_keys = {
        "half_wave_rectified": "half",
        "full_wave_rectified": "full",
        "asym_triangle": "asymmetric_triangle",
    }

    def fit_sse(name):
        fit = fits.get(alias_keys.get(name, name))
        return float(fit["sse"]) if fit else float("inf")

    def fit_r2(name):
        fit = fits.get(alias_keys.get(name, name))
        return float(fit["r2"]) if fit else -1.0

    # 1. DC with ripple / switching ripple. DC dominance is physical even when
    # the small AC ripple has a modest template fit, but random DC noise is not
    # treated as ripple without periodic evidence.
    periodic_ripple_evidence = bool(
        (harmonic_r2 is not None and float(harmonic_r2) >= 0.30)
        or base_r2 >= 0.50
        or base_type
        in (
            "sine",
            "triangle",
            "sawtooth",
            "square",
            "pwm",
            "half_wave_rectified",
            "full_wave_rectified",
        )
    )
    if (
        abs_mean > 1e-12
        and dc_ratio >= 4.0
        and periodic_ripple_evidence
        and monotonic < 0.88
    ):
        sine_r2 = fit_r2("sine")
        non_sine = {
            name: fit_r2(name)
            for name in ("triangle", "sawtooth", "square", "pwm")
        }
        best_ns_name = max(non_sine, key=non_sine.get)
        best_ns_r2 = non_sine[best_ns_name]
        base_is_non_sine = base_type in (
            "triangle",
            "sawtooth",
            "square",
            "pwm",
            "narrow_duty_pwm",
        )
        if base_is_non_sine and base_r2 >= 0.55:
            ripple_type = "switching_ripple"
            ripple_shape = base_type
            ripple_quality = max(base_r2, best_ns_r2)
        elif best_ns_r2 >= sine_r2 + 0.025:
            ripple_type = "switching_ripple"
            ripple_shape = best_ns_name
            ripple_quality = best_ns_r2
        else:
            ripple_type = "dc_with_ripple"
            ripple_shape = "sine"
            ripple_quality = max(sine_r2, 0.0)
        override = ripple_type
        dominant = "ripple" if ripple_type == "switching_ripple" else "dc"
        confidence = float(
            np.clip(
                0.55 + 0.4 * max(0.0, min(1.0, ripple_quality)),
                0.0,
                0.95,
            )
        )
        ambiguous = bool(
            ripple_quality < 0.55
            or (
                base_type == "noisy_unknown"
                and abs(sine_r2 - best_ns_r2) < 0.04
            )
        )
        details["ripple_kind"] = (
            "non_sinusoidal_or_harmonic_ripple"
            if ripple_type == "switching_ripple"
            else "sinusoidal_ripple_on_dc"
        )
        details["ripple_shape"] = ripple_shape
        details["ripple_fit_quality"] = float(ripple_quality)
        details["dc_component"] = mean_y
        notes.append(
            "Large DC component with periodic non-sinusoidal switching ripple."
            if ripple_type == "switching_ripple"
            else "Large DC component with a small periodic ripple."
        )

    # 2. Non-periodic exponential RC charging/discharging.
    rc_fit = None
    if override is None and (
        monotonic >= 0.80 or base_type in ("exponential_rc", "noisy_unknown")
    ):
        rc_fit = fit_exponential(t, y)
    rc_ok = bool(
        rc_fit
        and rc_fit.get("applicable")
        and float(rc_fit.get("tau", 0.0)) >= max(3.0 * dt, 0.01 * duration)
        and float(rc_fit.get("r2", 0.0)) >= 0.93
        and float(rc_fit.get("monotonic_fraction", 0.0)) >= 0.80
    )
    if (
        override is None
        and rc_ok
        and (
            base_type in ("noisy_unknown", "exponential_rc")
            or float(rc_fit["r2"]) >= base_r2 + 0.003
            or base_r2 < 0.95
        )
    ):
        override = "exponential_rc"
        confidence = float(np.clip(0.55 + 0.42 * rc_fit["r2"], 0.0, 0.97))
        ambiguous = False
        dominant = "exponential"
        details["rc_fit"] = rc_fit
        notes.append("Monotonic exponential RC charge/discharge fit.")

    # 3. Damped oscillation via variable-projection exponential fit.
    damped_fit = None
    if override is None and (
        analytic.get("envelope_std_rel", 0.0) > 0.08 or env_depth > 0.10
    ):
        damped_fit = fit_damped(t, y, analytic.get("inst_freq_median"))
    damped_ok = bool(
        damped_fit
        and damped_fit.get("applicable")
        and float(damped_fit.get("alpha_times_duration", 0.0)) >= 0.35
        and (
            float(damped_fit.get("envelope_r2", 0.0)) >= 0.74
            or (
                float(damped_fit.get("waveform_r2", 0.0)) >= 0.95
                and float(damped_fit.get("envelope_r2", 0.0)) >= 0.60
            )
        )
        and float(damped_fit.get("waveform_r2", 0.0)) >= 0.85
        and float(damped_fit.get("peak_decay_ratio", 1.0)) <= 0.88
        and int(damped_fit.get("peak_count", 0)) >= 3
        and damped_fit.get("ringing_frequency")
    )
    if override is None and damped_ok and base_type != "dc":
        override = "damped_oscillation"
        confidence = float(
            np.clip(
                0.55
                + 0.42
                * (
                    0.5 * float(damped_fit["waveform_r2"])
                    + 0.5 * float(damped_fit["envelope_r2"])
                ),
                0.0,
                0.97,
            )
        )
        ambiguous = False
        dominant = "sine"
        details["damped_fit"] = damped_fit
        notes.append("Exponentially decaying oscillatory fit detected.")

    # 4. Gated burst from a centred half-power moving RMS envelope.
    burst = burst_features(
        t, y, frequency_valid or cross.get("frequency")
    )
    burst_ok = bool(
        burst.get("applicable")
        and burst.get("carrier_frequency")
        and float(burst.get("burst_width", 0.0)) * float(burst["carrier_frequency"])
        >= 1.5
        and float(burst.get("active_cv", 1.0)) <= 0.35
    )
    if (
        override is None
        and burst_ok
        and base_type != "dc"
        and base_r2 < 0.88
        and not pulse_train.get("narrow")
    ):
        override = "burst"
        confidence = float(
            np.clip(
                0.72 + 0.25 * (1.0 - float(burst.get("quiet_fraction", 0.0))),
                0.0,
                0.96,
            )
        )
        ambiguous = False
        dominant = "sine"
        details["burst"] = burst
        notes.append("Gated finite-duration oscillatory burst detected.")

    # 4b. Narrow rectangular pulse train (Fourier dominant peak can be a harmonic).
    if (
        override is None
        and pulse_train.get("narrow")
        and pulse_train.get("frequency")
        and base_type != "dc"
    ):
        override = "narrow_duty_pwm"
        confidence = float(
            np.clip(
                0.74
                + 0.16 * min(1.0, float(pulse_train["plateau_fraction"]))
                - min(0.10, float(pulse_train["period_cv"])),
                0.0,
                0.95,
            )
        )
        ambiguous = bool(float(pulse_train["period_cv"]) > 0.12)
        dominant = "pwm"
        details["duty"] = float(pulse_train["duty_cycle"])
        details["pulse_train"] = pulse_train
        notes.append("Narrow-duty pulse train detected from repeated threshold crossings.")

    # 5. Chirp from cycle-by-cycle frequency history.
    if override is None and cross.get("n_intervals", 0) >= 2 and f_med:
        enough_linearity = bool(
            cross["n_intervals"] >= 3
            and cross["linear_r2"] >= 0.92
            and cross["span_rel"] >= 0.38
        ) or bool(
            cross["n_intervals"] == 2
            and cross["linear_r2"] >= 0.99
            and cross["span_rel"] >= 0.45
        )
        not_stationary = bool(
            base_r2 < 0.92
            or base_type in ("noisy_unknown", "sine")
        )
        if (
            enough_linearity
            and not_stationary
            and (samples_per_period is None or samples_per_period >= 6.0)
            and base_type != "dc"
        ):
            slope = float(cross["linear_slope"])
            center_frequency = float(cross["mean_frequency"] or f_med)
            span_hz = abs(slope) * duration
            override = "chirp"
            confidence = float(
                np.clip(
                    0.55
                    + 0.35 * cross["linear_r2"]
                    + min(0.08, cross["span_rel"] * 0.08),
                    0.0,
                    0.95,
                )
            )
            ambiguous = bool(
                cross["n_intervals"] < 3 or cross["linear_r2"] < 0.97
            )
            dominant = "sine"
            details["chirp"] = {
                "frequency_start": center_frequency - 0.5 * span_hz,
                "frequency_end": center_frequency + 0.5 * span_hz,
                "mean_frequency": center_frequency,
                "drift_hz_per_s": slope,
                "linear_r2": float(cross["linear_r2"]),
                "frequency_range": float(span_hz),
                "n_intervals": int(cross["n_intervals"]),
            }
            notes.append("Monotonic frequency sweep (chirp) detected.")

    # 6. Residual-tone decomposition and AM/FM model comparison.
    residual = None
    if override is None and frequency_valid and (
        base_type
        in (
            "sine",
            "triangle",
            "sawtooth",
            "noisy_unknown",
            "clipped_sine",
            "crossover_distortion",
            "slew_rate_limited",
            "sine_with_harmonic_distortion",
        )
        or base_r2 < 0.95
    ):
        residual = fit_residual_tone(t, y, frequency_valid)

    fm_fit = (
        fit_frequency_modulation_cycles(cross)
        if override is None and cross.get("n_intervals", 0) >= 4
        else None
    )
    if override is None and fm_fit and f_med:
        center_f = float(fm_fit["center_frequency"] or 0.0)
        mod_f = float(fm_fit["modulation_frequency"] or 0.0)
        deviation = float(fm_fit["frequency_deviation"] or 0.0)
        dev_ratio = deviation / max(abs(center_f), 1e-15)
        fm_ok = bool(
            fm_fit["n_intervals"] >= 5
            and cross.get("range_rel", 0.0) >= 0.10
            and fm_fit["sinusoid_r2"] >= 0.94
            and fm_fit["linear_r2"] <= 0.45
            and center_f > 0
            and mod_f > 0
            and mod_f <= 0.60 * center_f
            and 0.05 <= dev_ratio <= 0.35
            and base_type in ("sine", "triangle", "noisy_unknown")
        )
        if fm_ok:
            override = "frequency_modulation"
            confidence = float(
                np.clip(
                    0.62 + 0.32 * fm_fit["sinusoid_r2"] + min(0.05, dev_ratio * 0.2),
                    0.0,
                    0.96,
                )
            )
            ambiguous = bool(fm_fit["sinusoid_r2"] < 0.95 or fm_fit["n_intervals"] < 6)
            dominant = "sine"
            details["frequency_modulation"] = {
                "center_frequency": center_f,
                "modulation_frequency": mod_f,
                "frequency_iqr": float(analytic.get("inst_freq_iqr", 0.0)),
                "frequency_range": float(fm_fit["frequency_range"]),
                "frequency_deviation": float(deviation),
                "modulation_ratio": float(dev_ratio),
                "linear_r2": float(fm_fit["linear_r2"]),
                "sinusoid_r2": float(fm_fit["sinusoid_r2"]),
                "n_intervals": int(fm_fit["n_intervals"]),
            }
            notes.append("Oscillatory instantaneous-frequency modulation (FM) detected.")

    am_fit = None
    if (
        override is None
        and env_depth >= 0.08
        and cross.get("n_intervals", 0) >= 2
        and cross.get("frequency")
        and cross.get("range_rel", 1.0) <= 0.08
        and base_type in ("sine", "noisy_unknown", "triangle")
    ):
        am_fit = fit_am_model(t, y, cross["frequency"])
    if (
        override is None
        and am_fit
        and residual
        and float(am_fit["r2"]) >= max(0.975, base_r2 + 0.004)
        and float(am_fit["sideband_balance"]) >= 0.70
        and 0.05 <= float(am_fit["modulation_depth"]) <= 0.98
        and float(am_fit["sse"]) <= 0.80 * float(residual["sse_after"])
        and cross.get("range_rel", 1.0) <= 0.06
    ):
        override = "amplitude_modulation"
        confidence = float(np.clip(0.7 + 0.25 * am_fit["r2"], 0.0, 0.96))
        ambiguous = bool(am_fit["r2"] < 0.992 or am_fit["sideband_balance"] < 0.80)
        dominant = "sine"
        details["amplitude_modulation"] = {
            "carrier_frequency": float(am_fit["carrier_frequency"]),
            "modulation_frequency": float(am_fit["modulation_frequency"]),
            "modulation_depth": float(am_fit["modulation_depth"]),
            "sideband_balance": float(am_fit["sideband_balance"]),
            "model_r2": float(am_fit["r2"]),
            "sideband_pairs": [],
        }
        notes.append("Carrier amplitude modulation with symmetric spectral sidebands.")

    if (
        override is None
        and residual
        and residual.get("extra_component_present")
        and not residual.get("is_harmonic")
        and residual.get("amplitude_ratio", 0.0) >= 0.045
        and residual.get("residual_reduction_fraction", 0.0) >= 0.50
    ):
        override = "multi_tone"
        confidence = float(
            np.clip(
                0.65 + min(0.28, residual["amplitude_ratio"] * 1.3),
                0.0,
                0.95,
            )
        )
        ambiguous = False
        dominant = base_type if base_type != "noisy_unknown" else "sine"
        details["multi_tone"] = {
            "dominant_peaks": spectral.get("dominant_peaks", [])[:6],
            "non_harmonic_components": [residual["extra_component"]],
            "non_harmonic_ratio": float(residual["amplitude_ratio"]),
            "residual_tone": residual,
        }
        notes.append(
            "Multiple non-harmonically related spectral tones: dominant waveform "
            "shape is reported separately from low spectral purity."
        )

    # 6b. Harmonic distortion model comparison before shape-family extensions:
    # a low-order harmonic series should beat every pure-shape template by a
    # clear margin, while true clipped/crossover/rectified shapes beat it.
    if override is None and low_harmonic and base_type != "dc":
        shape_names = (
            "sine",
            "triangle",
            "sawtooth",
            "square",
            "pwm",
            "clip",
            "crossover",
            "asym_triangle",
            "half_wave_rectified",
            "full_wave_rectified",
            "square_soft",
        )
        best_shape_sse = min(fit_sse(name) for name in shape_names)
        amplitudes = low_harmonic.get("amplitudes", [])
        if len(amplitudes) >= 3:
            fundamental_amp = float(amplitudes[0])
            extra_amps = [float(a) for a in amplitudes[1:5]]
            extra_amp_sq = sum(a * a for a in extra_amps)
            extra_power = 0.5 * extra_amp_sq
            noise_var = float(harmonic5_sse) / max(len(y) - 11, 1)
            thd_low = 100.0 * math.sqrt(extra_amp_sq) / max(fundamental_amp, 1e-15)
            shape_ratio_limit = (
                0.10
                if base_type
                in ("clipped_sine", "slew_rate_limited", "crossover_distortion")
                and base_r2 >= 0.997
                else 0.80
            )
            if (
                thd_low >= 4.5
                and extra_power >= 0.8 * max(noise_var, 1e-24)
                and float(harmonic5_sse) <= shape_ratio_limit * best_shape_sse
                and base_r2 <= 0.9985
                and (cycles is not None and cycles >= 1.5)
                and base_type
                in (
                    "sine",
                    "triangle",
                    "clipped_sine",
                    "crossover_distortion",
                    "slew_rate_limited",
                    "sine_with_harmonic_distortion",
                )
            ):
                override = "sine_with_harmonic_distortion"
                confidence = max(base_confidence, 0.86)
                ambiguous = bool(base_ambiguous)
                dominant = "sine"
                details["harmonic_distortion"] = {"thd_percent": thd_low}
                notes.append(
                    "Dominant sine with integer harmonic distortion; reported separately "
                    "from multi-tone spectral impurity."
                )

    # 7. Shape-family extensions and distortion model comparisons.
    asym_fit = fits.get("asymmetric_triangle")
    if override is None and asym_fit and base_type != "dc":
        tri_sse = fit_sse("triangle")
        asym_param = float(asym_fit.get("parameter", 0.5))
        if (
            abs(asym_param - 0.5) >= 0.07
            and float(asym_fit["r2"]) >= max(0.88, base_r2 + 0.004)
            and float(asym_fit["sse"]) <= 0.85 * tri_sse
            and base_type
            in (
                "triangle",
                "clipped_sine",
                "sine",
                "noisy_unknown",
                "square",
                "sawtooth",
            )
            and (
                base_type != "sawtooth"
                or (
                    0.13 <= asym_param <= 0.87
                    and float(asym_fit["r2"]) >= base_r2 + 0.08
                    and float(asym_fit["r2"]) >= 0.98
                )
            )
        ):
            override = "asymmetric_triangle"
            confidence = float(
                np.clip(0.55 + 0.42 * float(asym_fit["r2"]), 0.0, 0.96)
            )
            ambiguous = False
            dominant = "triangle"
            details["rise_fraction"] = float(asym_fit["parameter"])
            notes.append("Asymmetric rise/fall triangle detected.")

    best_duty = fits.get("pwm_duty")
    if (
        override is None
        and base_type == "pwm"
        and best_duty is not None
        and (best_duty <= 0.10 or best_duty >= 0.90)
    ):
        override = "narrow_duty_pwm"
        confidence = max(base_confidence, 0.85)
        ambiguous = False
        dominant = "pwm"
        details["duty"] = float(best_duty)
        notes.append("Narrow-duty pulse train detected.")

    soft_fit = fits.get("square_soft")
    if override is None and soft_fit and base_type != "dc":
        competing_sse = min(
            fit_sse(name)
            for name in (
                "sine",
                "triangle",
                "sawtooth",
                "square",
                "pwm",
                "clip",
                "crossover",
                "asym_triangle",
                "half_wave_rectified",
                "full_wave_rectified",
            )
        )
        soft_sse = float(soft_fit["sse"])
        soft_margin = (
            (competing_sse - soft_sse) / max(competing_sse, 1e-24)
            if competing_sse < float("inf")
            else 0.0
        )
        if (
            float(soft_fit.get("parameter", 0.0)) >= 0.10
            and float(soft_fit["r2"]) >= 0.95
            and soft_sse < competing_sse
        ):
            override = "slew_rate_limited"
            confidence = float(
                np.clip(0.55 + 0.40 * float(soft_fit["r2"]), 0.0, 0.96)
            )
            ambiguous = bool(base_ambiguous or soft_margin < 0.025)
            if ambiguous:
                confidence = min(confidence, 0.64)
            dominant = "square"
            details["slew_edge_fraction"] = float(soft_fit["parameter"])
            details["slew_scale"] = float(soft_fit["scale"])
            details["slew_offset"] = float(soft_fit["offset"])
            details["slew_r2"] = float(soft_fit["r2"])
            notes.append("Finite linear pulse ramps indicate slew-rate limiting.")

    cross_fit = fits.get("crossover")
    if override is None and cross_fit and base_type != "dc":
        competing_sse = min(
            fit_sse(name)
            for name in (
                "sine",
                "triangle",
                "sawtooth",
                "square",
                "pwm",
                "clip",
                "asym_triangle",
                "half_wave_rectified",
                "full_wave_rectified",
                "square_soft",
            )
        )
        cross_sse = float(cross_fit["sse"])
        cross_ok = bool(
            float(cross_fit.get("parameter", 0.0)) >= 0.05
            and float(cross_fit["r2"]) >= 0.95
            and cross_sse < competing_sse
            and harmonic5_sse > 0.70 * cross_sse
            and base_type
            in ("sine", "triangle", "noisy_unknown", "clipped_sine")
        )
        if cross_ok:
            override = "crossover_distortion"
            confidence = float(
                np.clip(0.55 + 0.42 * float(cross_fit["r2"]), 0.0, 0.96)
            )
            ambiguous = bool((competing_sse - cross_sse) / max(competing_sse, 1e-24) < 0.005)
            dominant = "sine"
            details["deadzone_fraction"] = float(cross_fit["parameter"])
            details["crossover_scale"] = float(cross_fit["scale"])
            details["crossover_offset"] = float(cross_fit["offset"])
            details["crossover_r2"] = float(cross_fit["r2"])
            notes.append("Flat dead-zone around zero crossings indicates crossover distortion.")

    # 8. Non-periodic transient (single pulse/step not fitting periodic families).
    localized_event = False
    if override is None and base_type not in (
        "dc",
        "exponential_rc",
        "damped_oscillation",
        "burst",
    ):
        quiet_fraction = float(burst.get("quiet_fraction", 0.0))
        active_fraction = float(burst.get("active_fraction", 1.0))
        early = float(np.median(y[: max(3, len(y) // 10)]))
        late = float(np.median(y[-max(3, len(y) // 10) :]))
        step_change = abs(late - early) / max(float(np.ptp(y)), 1e-15)
        localized_event = bool(
            (quiet_fraction >= 0.08 and 0.02 <= active_fraction <= 0.95)
            or (step_change >= 0.55 and monotonic >= 0.55)
            or (cycles is not None and cycles < 1.25 and base_type != "sine")
        )
        transient_evidence = bool(
            base_type != "noisy_unknown"
            or (harmonic_r2 is not None and float(harmonic_r2) >= 0.55)
        )
        if localized_event and transient_evidence and (
            base_type == "noisy_unknown" or base_r2 < 0.80 or cycles < 2.0
        ):
            override = "non_periodic_transient"
            confidence = (
                0.72
                if base_type == "noisy_unknown"
                else max(base_confidence, 0.72)
            )
            ambiguous = bool(base_type == "noisy_unknown" and base_r2 < 0.55)
            dominant = "transient"
            notes.append("Single non-repeating pulse/step transient detected.")

    features = {
        "analytic": analytic,
        "envelope_modulation": env_mod,
        "exponential_fit": rc_fit,
        "damped_fit": damped_fit,
        "burst": burst,
        "crossing_frequency": {
            key: value
            for key, value in cross.items()
            if key not in ("frequencies", "times")
        },
        "am_fit": am_fit,
        "residual_tone": residual,
        "non_harmonic_ratio": float(
            residual.get("amplitude_ratio", 0.0) if residual else spectral.get(
                "non_harmonic_amplitude_ratio", 0.0
            )
        ),
        "spectral_purity": spectral.get("spectral_purity"),
        "thd_plus_n_percent": spectral.get("thd_plus_n_percent"),
        "monotonic_fraction": monotonic,
        "localized_event": localized_event,
    }
    advanced = {
        "peaks": spectral.get("dominant_peaks", []),
        "non_harmonic": spectral.get("non_harmonic_components", []),
        "rc_fit": rc_fit,
        "damped_fit": damped_fit,
        "burst": burst,
        "crossing": cross,
        "pulse_train": pulse_train,
        "am_fit": am_fit,
        "residual_tone": residual,
        "analytic": analytic,
        "envelope_modulation": env_mod,
        "details": details,
    }
    shape_ambiguous = False
    if override is None and base_type == "clipped_sine" and soft_fit:
        clip_sse = fit_sse("clip")
        soft_sse = float(soft_fit["sse"])
        if clip_sse < float("inf") and clip_sse > 0:
            if (
                abs(soft_sse - clip_sse) / clip_sse < 0.18
                and float(soft_fit.get("parameter", 0.0)) >= 0.10
                and float(soft_fit["r2"]) >= 0.985
            ):
                shape_ambiguous = True
    return {
        "override": override,
        "confidence": round(float(np.clip(confidence, 0.0, 0.98)), 3),
        "ambiguous": bool(ambiguous or shape_ambiguous),
        "shape_ambiguous": bool(shape_ambiguous),
        "dominant_waveform": dominant,
        "notes": notes,
        "details": details,
        "features": features,
        "advanced": advanced,
    }

def _finalize_extended_analysis(result, ctx):
    """Apply extended waveform overrides, engineered measurements and policy."""
    t = ctx["t"]
    y = ctx["y"]
    dt = ctx["dt"]
    duration = float(t[-1] - t[0])
    frequency = float(ctx["frequency"])
    harmonic = ctx["harmonic"]
    low_harmonic = ctx["low_harmonic"]
    harmonic5_sse = float(ctx["harmonic5_sse"])
    harmonic_r2 = ctx["harmonic_r2"]
    spectral = ctx["spectral"]
    fits = ctx["fits"]
    values = ctx["values"]
    known_zero = ctx["known_zero"]
    meta = ctx["meta"]
    noise_ratio = float(ctx["noise_ratio"])
    high_freq_noise = float(ctx.get("high_freq_noise", 0.0))
    cycles = float(ctx["cycles"])
    flat_top = bool(ctx.get("flat_top", False))
    rel = result["reliability"]
    base_type = result["type"]
    base_r2 = float(result.get("features", {}).get("template_r2") or 0.0)
    is_image = meta.get("source_width") is not None
    pixel_volts = meta.get("pixel_volts")
    harmonic_amplitudes = []
    fundamental_amp = float(harmonic["fundamental"])
    for order, amplitude in enumerate(harmonic["amplitudes"][1:13], start=2):
        harmonic_amplitudes.append(
            {
                "order": int(order),
                "amplitude": float(amplitude),
                "relative_to_fundamental": round(
                    float(amplitude / max(fundamental_amp, 1e-15)), 5
                ),
            }
        )
    result["dominant_peaks"] = spectral.get("dominant_peaks", [])
    result["non_harmonic_components"] = spectral.get("non_harmonic_components", [])
    result["non_harmonic_amplitude_ratio"] = float(
        spectral.get("non_harmonic_amplitude_ratio", 0.0)
    )
    result["spectral_purity"] = float(spectral.get("spectral_purity", 0.0))
    result["thd_plus_n_percent"] = spectral.get("thd_plus_n_percent")
    result["harmonic_amplitudes"] = harmonic_amplitudes
    result.setdefault("features", {})["spectral_purity"] = result["spectral_purity"]
    result["features"]["non_harmonic_amplitude_ratio"] = result[
        "non_harmonic_amplitude_ratio"
    ]
    result["features"]["dominant_peak_count"] = len(result["dominant_peaks"])
    result["features"]["sampling_rate_hz"] = float(1.0 / dt) if dt > 0 else None
    result["features"]["nyquist_hz"] = float(0.5 / dt) if dt > 0 else None

    extended = _evaluate_extended_waveform(
        t,
        y,
        dt=dt,
        frequency=frequency,
        harmonic=harmonic,
        low_harmonic=low_harmonic,
        harmonic5_sse=harmonic5_sse,
        harmonic_r2=harmonic_r2,
        spectral=spectral,
        fits=fits,
        base_type=base_type,
        base_r2=base_r2,
        base_confidence=float(result.get("type_confidence", 0.0)),
        base_ambiguous=bool(result.get("ambiguous", False)),
        noise_ratio=noise_ratio,
        high_freq_noise=high_freq_noise,
        peak_ratio=float(result.get("features", {}).get("peak_to_median", 0.0) or 0.0),
        cycles=cycles,
        meta=meta,
        flat_top=flat_top,
    )
    override = extended.get("override")
    advanced = extended.get("advanced", {})
    analytic = advanced.get("analytic", {})
    env_mod = advanced.get("envelope_modulation", {})
    crossing = advanced.get("crossing", {}) or {}
    cross_n_intervals = int(crossing.get("n_intervals", 0) or 0)
    details = extended.get("details", {})
    notes = list(result.get("notes", []))
    if override:
        if base_type != override:
            base_alt = {"type": base_type, "fit_r2": round(base_r2, 4)}
            if base_alt not in result.get("alternatives", []):
                result.setdefault("alternatives", []).append(base_alt)
        result["type"] = override
        result["ambiguous"] = bool(extended["ambiguous"])
        result["type_confidence"] = (
            min(float(extended["confidence"]), 0.64)
            if result["ambiguous"]
            else float(extended["confidence"])
        )
        result["dominant_waveform"] = extended.get("dominant_waveform") or base_type
        notes.extend(extended.get("notes", []))
    elif extended.get("shape_ambiguous"):
        result["ambiguous"] = True
        result["type_confidence"] = min(
            float(result.get("type_confidence", 0.0)), 0.64
        )
    result["dominant_waveform"] = result.get("dominant_waveform") or result["type"]
    result["dominant_type"] = result["dominant_waveform"]
    result["notes"] = list(dict.fromkeys(notes))
    if override and override not in (
        "asymmetric_triangle",
        "narrow_duty_pwm",
        "slew_rate_limited",
    ):
        mean_y = float(np.mean(y))
        vmax_direct = float(np.max(y))
        vmin_direct = float(np.min(y))
        rms_ac_direct = float(np.std(y))
        result["vmax"] = vmax_direct
        result["vmin"] = vmin_direct
        result["vpp"] = float(vmax_direct - vmin_direct)
        result["rms_ac"] = rms_ac_direct
        result["rms"] = (
            float(np.sqrt(np.mean(y * y))) if known_zero else None
        )
        result["dc_offset"] = mean_y if known_zero else None
        if rms_ac_direct > 1e-15:
            peak_dev = max(abs(vmax_direct - mean_y), abs(vmin_direct - mean_y))
            result["crest_factor"] = peak_dev / rms_ac_direct
        amp_ok = bool(
            not result.get("clipping", {}).get("detected", False)
            and result["type"] != "noisy_unknown"
            and high_freq_noise <= 0.004
        )
        amp_auto = bool(amp_ok and not is_image)
        amp_conf = (
            max(0.35, min(0.95, 1.0 - min(0.4, noise_ratio * 0.5)))
            if amp_auto
            else (0.5 if amp_ok else 0.2)
        )
        amp_reason = (
            "photo_trace_extrema_resolution_limited"
            if amp_ok and is_image
            else ("" if amp_ok else "noise_or_clipping_masks_extrema")
        )
        for key in ("vmax", "vmin", "vpp"):
            rel[key] = reliability(
                amp_ok,
                amp_conf,
                amp_reason,
                resolution_limited=is_image,
                auto_usable=amp_auto and not result.get("clipping", {}).get("detected", False),
            )
        rel["rms"] = reliability(
            known_zero and amp_ok,
            amp_conf if known_zero and amp_ok else 0.2,
            "ground_reference_required"
            if not known_zero
            else amp_reason,
            resolution_limited=is_image,
            auto_usable=known_zero and amp_auto,
        )
        rel["rms_ac"] = reliability(
            amp_ok,
            amp_conf,
            amp_reason,
            resolution_limited=is_image,
            auto_usable=amp_auto,
        )
        offset_ok = bool(known_zero and high_freq_noise <= 0.003)
        rel["dc_offset"] = reliability(
            offset_ok,
            0.92 if offset_ok else 0.2,
            "ground_reference_required"
            if not known_zero
            else ("" if offset_ok else "noisy_trace_dc_mean"),
            auto_usable=offset_ok,
        )
        rel["crest_factor"] = reliability(
            amp_ok and rms_ac_direct > 1e-15,
            amp_conf,
            "" if amp_ok else amp_reason,
            auto_usable=amp_auto and rms_ac_direct > 1e-15,
        )
    if (
        override
        and result.get("clipping", {}).get("kind") == "signal_flat_top"
        and override
        in (
            "slew_rate_limited",
            "asymmetric_triangle",
            "crossover_distortion",
            "sine_with_harmonic_distortion",
            "narrow_duty_pwm",
            "multi_tone",
            "amplitude_modulation",
            "frequency_modulation",
            "chirp",
            "burst",
            "damped_oscillation",
            "exponential_rc",
            "non_periodic_transient",
            "dc_with_ripple",
            "switching_ripple",
        )
    ):
        result["clipping"] = clipping_assessment(
            screen_clipped=bool(meta.get("screen_clipped", False)),
            flat_top=bool(meta.get("interior_flat_top", False)),
        )
        amp_ok = bool(
            not result["clipping"]["detected"]
            and noise_ratio <= 0.25
            and result.get("type") != "noisy_unknown"
        )
        amp_conf = max(0.3, min(0.95, 1.0 - noise_ratio * 2.2)) if amp_ok else 0.2
        for key in ("vmax", "vmin", "vpp", "rms", "rms_ac"):
            rel[key] = reliability(
                amp_ok,
                amp_conf,
                "" if amp_ok else "overridden_waveform_amplitude_not_reliable",
                auto_usable=amp_ok and not result["clipping"]["detected"],
            )
    result["features"].update(
        {
            "monotonic_fraction": round(
                float(extended.get("features", {}).get("monotonic_fraction", 0.0)), 4
            ),
            "envelope_modulation_depth": round(
                float(env_mod.get("modulation_depth", 0.0)), 4
            ),
            "envelope_modulation_frequency": env_mod.get("modulation_frequency"),
            "inst_freq_median": analytic.get("inst_freq_median"),
            "inst_freq_iqr": analytic.get("inst_freq_iqr"),
            "inst_freq_range": analytic.get("inst_freq_range"),
            "inst_freq_slope": analytic.get("inst_freq_slope"),
            "inst_freq_linear_r2": analytic.get("inst_freq_linear_r2"),
            "inst_freq_mod_frequency": analytic.get("inst_freq_mod_frequency"),
            "symmetric_sidebands": extended.get("features", {}).get(
                "symmetric_sidebands", False
            ),
            "localized_event": extended.get("features", {}).get("localized_event", False),
        }
    )

    advanced_values = {
        "dominant_peaks": result["dominant_peaks"],
        "non_harmonic_components": result["non_harmonic_components"],
        "thd_plus_n_percent": result["thd_plus_n_percent"],
        "harmonic_amplitudes": harmonic_amplitudes,
        "spectral_purity": result["spectral_purity"],
        "ripple_rms": None,
        "ripple_vpp": None,
        "rc_time_constant": None,
        "damping_coefficient": None,
        "ringing_frequency": None,
        "settling_time": None,
        "pulse_width": None,
        "duty_cycle_jitter": None,
        "frequency_drift": None,
        "frequency_range": None,
        "slew_rate": None,
        "slew_rate_positive": None,
        "slew_rate_negative": None,
        "undershoot": None,
        "modulation_frequency": None,
        "modulation_depth": None,
        "frequency_deviation": None,
        "burst_width": None,
    }
    advanced_keys = [
        "thd_plus_n_percent",
        "spectral_purity",
        "ripple_rms",
        "ripple_vpp",
        "rc_time_constant",
        "damping_coefficient",
        "ringing_frequency",
        "settling_time",
        "pulse_width",
        "duty_cycle_jitter",
        "frequency_drift",
        "frequency_range",
        "slew_rate",
        "slew_rate_positive",
        "slew_rate_negative",
        "undershoot",
        "modulation_frequency",
        "modulation_depth",
        "frequency_deviation",
        "burst_width",
    ]
    for key in advanced_keys:
        rel.setdefault(key, not_applicable("not_applicable_to_waveform_type"))
        result.setdefault(key, advanced_values.get(key))
    result["features"]["model_refined"] = list(result["features"].get("model_refined", []))

    # Waveform-specific overrides and measured applicability.
    waveform_type = result["type"]
    blocked_auto_types = {
        "multi_tone": "multi_tone_spectral_impurity",
        "amplitude_modulation": "amplitude_modulated_signal",
        "frequency_modulation": "frequency_modulated_signal",
        "chirp": "chirp_nonstationary_frequency",
        "burst": "gated_burst_noncontinuous",
        "damped_oscillation": "damped_transient_nonperiodic",
        "exponential_rc": "nonperiodic_exponential_response",
        "sine_with_harmonic_distortion": "harmonic_distortion_detected",
        "crossover_distortion": "crossover_distortion_detected",
        "non_periodic_transient": "non_periodic_transient_signal",
    }
    extra_blockers = []
    if waveform_type in blocked_auto_types:
        extra_blockers.append(blocked_auto_types[waveform_type])
    if override in ("switching_ripple", "dc_with_ripple"):
        ripple_rms = float(np.std(y - float(np.mean(y))))
        ripple_vpp = float(np.ptp(y - float(np.mean(y))))
        result["ripple_rms"] = ripple_rms
        result["ripple_vpp"] = ripple_vpp
        result["features"]["ripple_kind"] = details.get("ripple_kind")
        ripple_quality = float(details.get("ripple_fit_quality", base_r2))
        ripple_resolution_limited = bool(
            pixel_volts and ripple_vpp < 4.0 * float(pixel_volts)
        )
        ripple_rms_ok = bool(
            ripple_quality >= 0.50
            and not result["clipping"]["detected"]
            and noise_ratio < 0.12
            and high_freq_noise <= 0.006
            and not ripple_resolution_limited
        )
        ripple_vpp_ok = bool(
            ripple_rms_ok and noise_ratio < 0.035 and high_freq_noise <= 0.004
        )
        rel["ripple_rms"] = reliability(
            ripple_rms_ok,
            0.84 if ripple_rms_ok else 0.2,
            "" if ripple_rms_ok else "low_snr_or_resolution",
            auto_usable=ripple_rms_ok,
            resolution_limited=ripple_resolution_limited,
        )
        rel["ripple_vpp"] = reliability(
            ripple_vpp_ok,
            0.84 if ripple_vpp_ok else 0.2,
            "" if ripple_vpp_ok else "noise_or_resolution_limits_ripple_peak_to_peak",
            auto_usable=ripple_vpp_ok,
            resolution_limited=ripple_resolution_limited,
        )
        rel["crest_factor"] = reliability(
            ripple_vpp_ok,
            0.8 if ripple_vpp_ok else 0.2,
            ""
            if ripple_vpp_ok
            else "noise_or_resolution_limits_ripple_crest_factor",
            auto_usable=ripple_vpp_ok,
            resolution_limited=ripple_resolution_limited,
        )
        result["dc_component"] = float(details.get("dc_component", np.mean(y)))
    elif waveform_type == "dc":
        ripple_rms = float(np.std(y))
        ripple_vpp = float(np.ptp(y - float(np.mean(y))))
        result["ripple_rms"] = ripple_rms
        result["ripple_vpp"] = ripple_vpp
        result["dc_component"] = float(np.mean(y))

    if waveform_type == "exponential_rc":
        rc_fit = details.get("rc_fit") or advanced.get("rc_fit") or {}
        tau = rc_fit.get("tau")
        result["frequency"] = None
        result["period"] = None
        rel["frequency"] = reliability(False, 0.1, "non_periodic_exponential_response")
        rel["period"] = reliability(False, 0.1, "non_periodic_exponential_response")
        for key in ("duty_cycle", "thd_percent", "overshoot", "undershoot"):
            result[key] = None
            rel[key] = not_applicable("non_periodic_exponential_response")
        tau_samples = float(tau) / dt if tau else 0.0
        rc_resolution_limited = bool(tau_samples < 8.0 or (is_image and tau_samples < 20.0))
        rc_reliable = bool(
            rc_fit.get("r2", 0.0) >= 0.97
            and rc_fit.get("monotonic_fraction", 0.0) >= 0.85
            and not result["clipping"]["detected"]
            and noise_ratio <= 0.35
            and high_freq_noise <= 0.012
        )
        rc_conf = max(
            0.25,
            min(
                0.95,
                float(rc_fit.get("r2", 0.0)) * (1.0 - min(1.0, noise_ratio * 1.5)),
            ),
        )
        result["rc_time_constant"] = tau
        rel["rc_time_constant"] = reliability(
            rc_reliable and not rc_resolution_limited,
            rc_conf,
            ""
            if rc_reliable and not rc_resolution_limited
            else ("resolution_limited_tau_too_few_samples" if rc_resolution_limited else "poor_exponential_fit"),
            resolution_limited=rc_resolution_limited,
            tau_samples=round(tau_samples, 2),
            direction=rc_fit.get("direction"),
        )
        if rc_fit.get("tau"):
            fitted_settle = float(rc_fit["tau"]) * math.log(50.0)
            if fitted_settle <= duration:
                settle = fitted_settle
                settle_reason = "within_2pct_band_from_exponential_fit"
            else:
                settle = None
                settle_reason = "capture_too_short_for_2pct_settling"
            result["settling_time"] = settle
            settle_ok = bool(
                settle is not None
                and not rc_resolution_limited
                and rc_reliable
            )
            rel["settling_time"] = reliability(
                settle_ok,
                0.8 if settle_ok else 0.15,
                settle_reason,
                resolution_limited=rc_resolution_limited,
                auto_usable=bool(
                    settle_ok and settle is not None and settle <= 0.90 * duration
                ),
            )
        result["features"]["model_refined"].append("exponential_rc_fit")
    elif waveform_type == "damped_oscillation":
        damped_fit = details.get("damped_fit") or advanced.get("damped_fit") or {}
        ringing = damped_fit.get("ringing_frequency")
        alpha = damped_fit.get("damping_coefficient")
        waveform_r2 = float(damped_fit.get("waveform_r2", 0.0))
        envelope_r2 = float(damped_fit.get("envelope_r2", 0.0))
        if ringing and ringing > 0:
            result["frequency"] = float(ringing)
            result["period"] = 1.0 / float(ringing)
            ring_samples = 1.0 / (float(ringing) * dt) if dt > 0 else 0.0
            ring_rel_ok = bool(
                ring_samples >= 6.0
                and (envelope_r2 >= 0.74 or (waveform_r2 >= 0.95 and envelope_r2 >= 0.60))
                and waveform_r2 >= 0.85
                and int(damped_fit.get("peak_count", 0)) >= 3
                and not result["clipping"]["detected"]
            )
            rel["frequency"] = reliability(
                ring_rel_ok,
                min(0.94, max(envelope_r2, waveform_r2)),
                "" if ring_rel_ok else "damped_ringing_frequency_fit_or_resolution",
                samples_per_period=round(ring_samples, 2),
                auto_usable=ring_rel_ok,
            )
            rel["period"] = dict(rel["frequency"])
            rel["ringing_frequency"] = dict(rel["frequency"])
            result["ringing_frequency"] = float(ringing)
        else:
            result["frequency"] = None
            result["period"] = None
            rel["frequency"] = reliability(False, 0.1, "damped_ringing_frequency_unavailable")
            rel["period"] = reliability(False, 0.1, "damped_ringing_frequency_unavailable")
            result["ringing_frequency"] = None
            rel["ringing_frequency"] = not_applicable("ringing_frequency_unavailable")
        peak_count = int(damped_fit.get("peak_count", 0))
        alpha_resolution = bool(peak_count < 4 or (is_image and peak_count < 5))
        alpha_ok = bool(
            alpha
            and alpha > 0
            and float(damped_fit.get("alpha_times_duration", 0.0)) >= 0.35
            and (envelope_r2 >= 0.74 or (waveform_r2 >= 0.95 and envelope_r2 >= 0.60))
            and waveform_r2 >= 0.85
            and peak_count >= 3
            and not result["clipping"]["detected"]
        )
        result["damping_coefficient"] = alpha
        rel["damping_coefficient"] = reliability(
            alpha_ok and not alpha_resolution,
            min(0.92, max(envelope_r2, waveform_r2)),
            ""
            if alpha_ok and not alpha_resolution
            else ("insufficient_rings_or_resolution" if alpha_resolution else "poor_envelope_fit"),
            resolution_limited=alpha_resolution,
            peak_count=peak_count,
        )
        fitted_settle = (
            math.log(50.0) / float(alpha) if alpha and alpha > 0 else None
        )
        if fitted_settle is not None and fitted_settle <= duration:
            result["settling_time"] = float(fitted_settle)
            settle_reason = "within_2pct_band_from_damped_fit"
            settle_ok = bool(alpha_ok and not alpha_resolution)
        else:
            result["settling_time"] = None
            settle_reason = "capture_too_short_for_2pct_settling"
            settle_ok = False
        rel["settling_time"] = reliability(
            settle_ok,
            0.78 if settle_ok else 0.15,
            settle_reason,
            resolution_limited=alpha_resolution,
            auto_usable=bool(
                settle_ok
                and result["settling_time"] is not None
                and result["settling_time"] <= 0.90 * duration
            ),
        )
        result["features"]["damped_waveform_r2"] = round(waveform_r2, 5)
        result["features"]["damped_envelope_r2"] = round(envelope_r2, 5)
        for key in ("duty_cycle", "thd_percent", "overshoot", "undershoot"):
            result[key] = None
            rel[key] = not_applicable("damped_nonstationary_oscillation")
        result["features"]["model_refined"].append("damped_envelope_fit")
    elif waveform_type == "burst":
        binfo = advanced.get("burst") or {}
        segments = binfo.get("segments", [])
        f_burst = binfo.get("carrier_frequency")
        if not f_burst:
            longest = max(segments, key=lambda seg: seg[1] - seg[0]) if segments else None
            if longest:
                start = max(0, int(longest[0]))
                end = min(len(t), int(longest[1]))
                f_burst = _segment_frequency(t[start:end], y[start:end], frequency)
            else:
                f_burst = frequency
        active_cycles = float(binfo.get("burst_width", 0.0)) * max(
            float(f_burst or 0.0), 1e-15
        )
        freq_ok = bool(f_burst and f_burst > 0 and active_cycles >= 1.5)
        result["frequency"] = float(f_burst) if f_burst else None
        result["period"] = 1.0 / float(f_burst) if f_burst else None
        rel["frequency"] = reliability(
            freq_ok,
            0.85 if freq_ok else 0.2,
            "" if freq_ok else "burst_contains_too_few_carrier_cycles",
            auto_usable=freq_ok,
            carrier_frequency="within_active_burst",
        )
        rel["period"] = dict(rel["frequency"])
        burst_width = float(binfo.get("burst_width", 0.0))
        result["burst_width"] = burst_width
        result["pulse_width"] = burst_width
        burst_samples = burst_width / dt if dt > 0 else 0.0
        burst_ok = bool(
            burst_width > 0
            and burst_samples >= 6.0
            and not result["clipping"]["detected"]
            and high_freq_noise <= 0.008
        )
        burst_rel = reliability(
            burst_ok,
            0.82 if burst_ok else 0.2,
            "" if burst_ok else "burst_width_resolution_limited",
            resolution_limited=bool(burst_samples < 6.0),
            auto_usable=burst_ok,
            samples=round(burst_samples, 2),
        )
        rel["burst_width"] = burst_rel
        rel["pulse_width"] = reliability(
            False,
            0.45,
            "gated_burst_width_is_not_a_repeating_pulse_width",
            auto_usable=False,
        )
        result["duty_cycle"] = None
        rel["duty_cycle"] = not_applicable("gated_burst_not_repeating_pulse_train")
        result["thd_percent"] = None
        rel["thd_percent"] = not_applicable("gated_burst_nonstationary")
        result["features"]["burst_duty"] = round(
            float(binfo.get("active_fraction", 0.0)), 4
        )
        result["features"]["burst_carrier_frequency"] = f_burst
        result["features"]["model_refined"].append("burst_half_power_envelope")
        if is_image:
            for key in (
                "vmax",
                "vmin",
                "vpp",
                "rms",
                "rms_ac",
                "dc_offset",
                "crest_factor",
            ):
                entry = rel.get(key)
                if entry and (entry.get("auto_usable") or entry.get("reliable")):
                    updated = dict(entry)
                    updated["reliable"] = False
                    updated["auto_usable"] = False
                    updated["resolution_limited"] = True
                    updated["reason"] = "photo_burst_extrema_resolution_limited"
                    updated["confidence"] = round(
                        min(float(updated.get("confidence", 0.0)), 0.35), 3
                    )
                    rel[key] = updated
    elif waveform_type == "multi_tone":
        peaks = result.get("dominant_peaks", [])
        residual = details.get("multi_tone", {}).get("residual_tone") or advanced.get(
            "residual_tone"
        )
        dom_freq = (
            float(residual["fundamental_frequency"])
            if residual
            else (float(peaks[0]["frequency"]) if peaks else frequency)
        )
        result["frequency"] = dom_freq
        result["period"] = 1.0 / dom_freq if dom_freq else None
        result["dominant_frequency"] = dom_freq
        if residual:
            non_harmonic = (
                [residual["extra_component"]]
                if residual.get("extra_component") and not residual.get("is_harmonic")
                else []
            )
            result["non_harmonic_components"] = non_harmonic
            result["non_harmonic_amplitude_ratio"] = float(
                residual.get("amplitude_ratio", 0.0)
                if not residual.get("is_harmonic")
                else 0.0
            )
            result["spectral_purity"] = float(residual["spectral_purity"])
            result["thd_plus_n_percent"] = float(residual["thd_plus_n_percent"])
            result["features"]["spectral_purity"] = result["spectral_purity"]
            result["features"]["non_harmonic_amplitude_ratio"] = result[
                "non_harmonic_amplitude_ratio"
            ]
            result["features"]["dominant_spectral_frequency_hz"] = dom_freq
        rel["frequency"] = reliability(
            bool(dom_freq > 0),
            0.85 if dom_freq > 0 else 0.2,
            "dominant_spectral_peak_only_multi_tone",
            auto_usable=False,
        )
        rel["period"] = reliability(False, 0.15, "multi_tone_not_single_period")
        for key in ("duty_cycle", "rise_time", "fall_time", "overshoot", "undershoot"):
            result[key] = None
            rel[key] = not_applicable("multi_tone_no_single_waveform_period")
        average_frequency = 0.5 * sum(
            float(peak["amplitude"]) * float(peak["frequency"])
            for peak in peaks[:6]
        ) / max(sum(float(peak["amplitude"]) for peak in peaks[:6]), 1e-15)
        result["average_frequency"] = average_frequency
    elif waveform_type == "amplitude_modulation":
        am = details.get("amplitude_modulation") or {}
        carrier = am.get("carrier_frequency") or frequency
        result["frequency"] = float(carrier) if carrier else None
        result["period"] = 1.0 / float(carrier) if carrier else None
        model_r2 = float(am.get("model_r2", 0.0))
        balance = float(am.get("sideband_balance", 0.0))
        model_ok = bool(
            model_r2 >= 0.985
            and balance >= 0.75
            and not result["clipping"]["detected"]
        )
        rel["frequency"] = reliability(
            bool(carrier and model_ok),
            0.86 if carrier and model_ok else 0.2,
            "am_carrier_frequency" if model_ok else "am_model_quality_insufficient",
            auto_usable=bool(carrier and model_ok),
        )
        rel["period"] = dict(rel["frequency"])
        mfreq = am.get("modulation_frequency") or env_mod.get("modulation_frequency")
        result["modulation_frequency"] = mfreq
        result["modulation_depth"] = float(am.get("modulation_depth", 0.0))
        mf_cycles = float(mfreq or 0.0) * duration
        mf_ok = bool(mfreq and mf_cycles >= 1.5 and model_ok)
        rel["modulation_frequency"] = reliability(
            mf_ok,
            0.82 if mf_ok else 0.2,
            "" if mf_ok else "too_few_modulation_cycles_or_weak_model",
            auto_usable=mf_ok,
            modulation_cycles=round(mf_cycles, 2),
        )
        depth = result["modulation_depth"]
        depth_ok = bool(
            depth >= 0.03
            and model_ok
            and (not pixel_volts or depth * float(np.ptp(y)) >= 2.0 * float(pixel_volts))
        )
        rel["modulation_depth"] = reliability(
            depth_ok,
            0.82 if depth_ok else 0.2,
            "" if depth_ok else "modulation_depth_resolution_or_clipping",
            auto_usable=depth_ok,
        )
        result["features"]["am_model_r2"] = round(model_r2, 5)
        result["features"]["am_sideband_balance"] = round(balance, 4)
        result["features"]["model_refined"].append("am_sideband_model")
        for key in ("duty_cycle", "rise_time", "fall_time", "overshoot", "undershoot"):
            result[key] = None
            rel[key] = not_applicable("amplitude_modulated_waveform")
    elif waveform_type == "frequency_modulation":
        fm = details.get("frequency_modulation") or {}
        center = fm.get("center_frequency") or frequency
        result["frequency"] = float(center) if center else None
        result["period"] = 1.0 / float(center) if center else None
        rel["frequency"] = reliability(
            bool(center),
            0.78 if center else 0.2,
            "frequency_modulation_center_frequency_only",
            auto_usable=False,
        )
        rel["period"] = reliability(False, 0.15, "frequency_modulated_signal")
        result["frequency_range"] = fm.get("frequency_range")
        deviation_value = fm.get("frequency_deviation")
        if deviation_value is None and fm.get("frequency_range") is not None:
            deviation_value = float(fm["frequency_range"]) / 2.0
        result["frequency_deviation"] = deviation_value
        mfreq = fm.get("modulation_frequency") or analytic.get(
            "inst_freq_mod_frequency"
        )
        result["modulation_frequency"] = mfreq
        mf_cycles = float(mfreq or 0.0) * duration
        sinusoid_r2 = float(fm.get("sinusoid_r2", 0.0))
        fm_model_ok = bool(
            fm
            and sinusoid_r2 >= 0.95
            and int(fm.get("n_intervals", 0)) >= 5
            and not result["clipping"]["detected"]
        )
        mf_ok = bool(mfreq and mf_cycles >= 1.5 and fm_model_ok)
        rel["modulation_frequency"] = reliability(
            mf_ok,
            0.8 if mf_ok else 0.2,
            "" if mf_ok else "too_few_modulation_cycles_or_weak_fm_model",
            auto_usable=mf_ok,
        )
        freq_rel_ok = bool(
            fm_model_ok and deviation_value is not None and float(deviation_value) > 0
        )
        rel["frequency_range"] = reliability(
            freq_rel_ok,
            0.82 if freq_rel_ok else 0.2,
            "instantaneous_frequency_range" if freq_rel_ok else "fm_model_quality_insufficient",
            auto_usable=freq_rel_ok,
        )
        rel["frequency_deviation"] = dict(rel["frequency_range"])
        result["features"]["fm_sinusoid_r2"] = round(sinusoid_r2, 5)
        result["features"]["fm_cycle_intervals"] = int(fm.get("n_intervals", 0))
        result["features"]["model_refined"].append("fm_cycle_frequency_fit")
        rel["frequency_drift"] = reliability(
            False, 0.15, "frequency_modulation_not_linear_drift"
        )
        for key in ("duty_cycle", "rise_time", "fall_time", "overshoot", "undershoot", "thd_percent"):
            result[key] = None
            rel[key] = not_applicable("frequency_modulated_waveform")
    elif waveform_type == "chirp":
        chirp = details.get("chirp") or {}
        center = chirp.get("mean_frequency") or frequency
        result["frequency"] = float(center) if center else None
        result["period"] = 1.0 / float(center) if center else None
        rel["frequency"] = reliability(False, 0.2, "chirp_nonstationary_frequency")
        rel["period"] = reliability(False, 0.15, "chirp_nonstationary_frequency")
        drift = float(
            chirp.get("drift_hz_per_s", analytic.get("inst_freq_slope", 0.0))
        )
        result["frequency_drift"] = drift
        result["frequency_start"] = chirp.get("frequency_start")
        result["frequency_end"] = chirp.get("frequency_end")
        chirp_range = chirp.get("frequency_range")
        if chirp_range is None:
            chirp_range = abs(
                float(chirp.get("frequency_end", 0.0))
                - float(chirp.get("frequency_start", 0.0))
            )
        result["frequency_range"] = float(chirp_range)
        linear_r2 = float(chirp.get("linear_r2", 0.0))
        n_intervals = int(chirp.get("n_intervals", cross_n_intervals))
        drift_ok = bool(
            linear_r2 >= 0.90
            and n_intervals >= 3
            and cycles >= 1.5
            and not result["clipping"]["detected"]
            and high_freq_noise <= 0.008
        )
        drift_rel = reliability(
            drift_ok,
            min(0.92, linear_r2),
            "" if drift_ok else "nonlinear_short_or_low_resolution_chirp",
            auto_usable=drift_ok,
            hz_per_s=round(drift, 6),
            cycle_intervals=n_intervals,
        )
        rel["frequency_drift"] = drift_rel
        rel["frequency_range"] = dict(drift_rel)
        result["features"]["chirp_linear_r2"] = round(linear_r2, 5)
        result["features"]["chirp_cycle_intervals"] = n_intervals
        result["features"]["model_refined"].append("chirp_cycle_frequency_fit")
        result["thd_percent"] = None
        rel["thd_percent"] = not_applicable("chirp_nonstationary_sweep")
        rel["thd_plus_n_percent"] = reliability(
            False, 0.15, "chirp_nonstationary_sweep"
        )
        for key in ("duty_cycle", "rise_time", "fall_time", "overshoot", "undershoot", "thd_plus_n_percent"):
            if key != "thd_plus_n_percent":
                result[key] = None
                rel[key] = not_applicable("chirp_nonstationary_sweep")
    elif waveform_type == "non_periodic_transient":
        result["frequency"] = None
        result["period"] = None
        rel["frequency"] = reliability(False, 0.1, "non_periodic_transient_signal")
        rel["period"] = reliability(False, 0.1, "non_periodic_transient_signal")
        for key in ("duty_cycle", "thd_percent", "overshoot", "undershoot"):
            result[key] = None
            rel[key] = not_applicable("non_periodic_transient_signal")
        baseline_level = float(np.median(y))
        deviation = np.abs(y - baseline_level)
        if float(np.max(deviation)) > 1e-15:
            active = deviation > 0.5 * float(np.max(deviation))
            padded = np.concatenate(([False], active, [False]))
            edges = np.diff(padded.astype(np.int8))
            starts = np.flatnonzero(edges == 1)
            ends = np.flatnonzero(edges == -1)
            if len(starts):
                idx = int(np.argmax(ends - starts))
                if int(starts[idx]) == 0 or int(ends[idx]) >= len(y) - 1:
                    result["pulse_width"] = None
                    rel["pulse_width"] = not_applicable(
                        "step_transient_no_finite_pulse_width"
                    )
                else:
                    active_width = float((ends[idx] - starts[idx]) * dt)
                    result["pulse_width"] = active_width
                    result["burst_width"] = active_width
                    width_samples = active_width / dt if dt > 0 else 0.0
                    pulse_rel = reliability(
                        width_samples >= 3.0,
                        0.7 if width_samples >= 3.0 else 0.2,
                        "" if width_samples >= 3.0 else "transient_width_resolution_limited",
                        resolution_limited=width_samples < 3.0,
                        auto_usable=width_samples >= 3.0,
                    )
                    rel["pulse_width"] = pulse_rel
                    rel["burst_width"] = dict(pulse_rel)
        early = float(np.median(y[: max(3, len(y) // 10)]))
        late = float(np.median(y[-max(3, len(y) // 10) :]))
        if abs(late - early) > 0.2 * float(np.ptp(y)):
            settle, settle_reason = settle_time(
                t, y, final_value=late, step_amplitude=late - early, tolerance_ratio=0.02
            )
            result["settling_time"] = settle
            rel["settling_time"] = reliability(
                settle is not None,
                0.75 if settle is not None else 0.15,
                "within_2pct_band" if settle is not None else settle_reason,
                auto_usable=settle is not None,
            )
        if is_image:
            for key in (
                "vmax",
                "vmin",
                "vpp",
                "rms",
                "rms_ac",
                "dc_offset",
                "crest_factor",
            ):
                entry = rel.get(key)
                if entry and (entry.get("auto_usable") or entry.get("reliable")):
                    updated = dict(entry)
                    updated["reliable"] = False
                    updated["auto_usable"] = False
                    updated["resolution_limited"] = True
                    updated["reason"] = "photo_transient_extrema_resolution_limited"
                    updated["confidence"] = round(
                        min(float(updated.get("confidence", 0.0)), 0.35), 3
                    )
                    rel[key] = updated
    elif waveform_type == "narrow_duty_pwm":
        pt = details.get("pulse_train") or advanced.get("pulse_train") or {}
        pulse_width = pt.get("pulse_width")
        pulse_frequency = pt.get("frequency")
        pulse_period = pt.get("period")
        pulse_duty = pt.get("duty_cycle")
        if pulse_width is None or pulse_frequency is None:
            binfo = pulse_timing(
                t, y, frequency, vmin=result["vmin"], vmax=result["vmax"]
            )
            pulse_width = binfo.get("pulse_width")
            pulse_period = 1.0 / frequency if frequency and frequency > 0 else None
            pulse_frequency = frequency
            pulse_duty = binfo.get("duty_cycle")
        low = pt.get("low")
        high = pt.get("high")
        if low is None or high is None:
            low = float(np.percentile(y, 1.0))
            high = float(np.percentile(y, 99.0))
        span = float(high) - float(low)
        duty = float(pulse_duty) if pulse_duty is not None else 0.0
        result["frequency"] = float(pulse_frequency) if pulse_frequency else None
        result["period"] = (
            float(pulse_period)
            if pulse_period
            else (1.0 / float(pulse_frequency) if pulse_frequency else None)
        )
        result["duty_cycle"] = duty if pulse_duty is not None else None
        result["pulse_width"] = pulse_width
        result["vmin"] = float(low)
        result["vmax"] = float(high)
        result["vpp"] = span
        mean_level = (1.0 - duty) * float(low) + duty * float(high)
        rms_ac_level = math.sqrt(max(0.0, duty * (1.0 - duty))) * span
        result["rms_ac"] = rms_ac_level
        result["dc_offset"] = mean_level if known_zero else None
        result["rms"] = (
            math.sqrt(
                max(
                    0.0,
                    (1.0 - duty) * float(low) ** 2 + duty * float(high) ** 2,
                )
            )
            if known_zero
            else None
        )
        if rms_ac_level > 1e-15:
            peak_dev = max(abs(float(high) - mean_level), abs(float(low) - mean_level))
            result["crest_factor"] = peak_dev / rms_ac_level
        width_samples = pulse_width / dt if pulse_width and dt > 0 else 0.0
        period_samples = (
            result["period"] / dt if result.get("period") and dt > 0 else 0.0
        )
        pulse_cycles = int(pt.get("pulse_count", 0) or 0)
        resolution_pp = float(pt.get("resolution_duty_pp", 200.0 / max(period_samples, 1.0)))
        result["duty_cycle_jitter"] = pt.get("jitter_std_pp")
        result["duty_cycle_jitter_pp"] = pt.get("jitter_pp")
        result["duty_cycle_jitter_resolution_pp"] = resolution_pp
        freq_ok = bool(
            result["frequency"]
            and result["frequency"] > 0
            and period_samples >= 8.0
            and int(pt.get("rise_count", 0) or 0) >= 2
            and float(pt.get("period_cv", 0.0) or 0.0) <= 0.25
        )
        rel["frequency"] = reliability(
            freq_ok,
            0.84 if freq_ok else 0.2,
            "" if freq_ok else "narrow_pulse_period_unresolved",
            resolution_limited=period_samples < 8.0,
            samples_per_period=round(period_samples, 2),
            auto_usable=freq_ok,
        )
        rel["period"] = dict(rel["frequency"])
        amplitude_ok = bool(
            span > 1e-12
            and not result["clipping"]["detected"]
            and high_freq_noise <= 0.008
            and (not pixel_volts or span >= 8.0 * float(pixel_volts))
        )
        amp_auto = bool(amplitude_ok and not is_image)
        amp_reason = (
            "narrow_pulse_photo_resolution_limited"
            if amplitude_ok and is_image
            else ("" if amplitude_ok else "narrow_pulse_level_or_noise_limited")
        )
        amp_conf = 0.85 if amp_auto else (0.5 if amplitude_ok else 0.2)
        for key in ("vmax", "vmin", "vpp"):
            rel[key] = reliability(
                amplitude_ok,
                amp_conf,
                amp_reason,
                resolution_limited=is_image,
                auto_usable=amp_auto,
            )
        rel["rms"] = reliability(
            known_zero and amplitude_ok,
            amp_conf if known_zero and amplitude_ok else 0.2,
            "ground_reference_required"
            if not known_zero
            else amp_reason,
            resolution_limited=is_image,
            auto_usable=known_zero and amp_auto,
        )
        rel["rms_ac"] = reliability(
            amplitude_ok,
            amp_conf,
            amp_reason,
            resolution_limited=is_image,
            auto_usable=amp_auto,
        )
        rel["dc_offset"] = reliability(
            known_zero and amplitude_ok,
            amp_conf if known_zero and amplitude_ok else 0.2,
            "ground_reference_required"
            if not known_zero
            else amp_reason,
            resolution_limited=is_image,
            auto_usable=known_zero and amp_auto,
        )
        rel["crest_factor"] = reliability(
            amplitude_ok and rms_ac_level > 1e-15,
            amp_conf,
            amp_reason,
            resolution_limited=is_image,
            auto_usable=amp_auto and rms_ac_level > 1e-15,
        )
        duty_ok = bool(
            pulse_duty is not None
            and resolution_pp <= 1.5
            and high_freq_noise <= 0.01
            and not result["clipping"]["detected"]
        )
        rel["duty_cycle"] = reliability(
            duty_ok,
            0.82 if duty_ok else 0.2,
            "" if duty_ok else "narrow_pulse_duty_resolution_or_noise_limited",
            resolution_limited=resolution_pp > 1.5,
            resolution_pp=round(resolution_pp, 3),
            auto_usable=duty_ok,
        )
        pulse_ok = bool(
            pulse_width is not None
            and width_samples >= 4.0
            and not result["clipping"]["detected"]
            and high_freq_noise <= 0.006
        )
        pulse_resolution = bool(
            width_samples < 6.0 or resolution_pp > 1.5 or is_image
        )
        rel["pulse_width"] = reliability(
            pulse_ok and not pulse_resolution,
            0.82 if pulse_ok else 0.2,
            ""
            if pulse_ok and not pulse_resolution
            else "narrow_pulse_resolution_or_noise_limited",
            resolution_limited=pulse_resolution,
            samples=round(width_samples, 2),
            auto_usable=pulse_ok and not pulse_resolution,
        )
        jitter_ok = bool(
            pt.get("jitter_std_pp") is not None
            and pulse_cycles >= 4
            and resolution_pp <= 1.0
            and noise_ratio < 0.15
            and high_freq_noise <= 0.008
            and not result["clipping"]["detected"]
        )
        rel["duty_cycle_jitter"] = reliability(
            jitter_ok,
            0.78 if jitter_ok else 0.2,
            ""
            if jitter_ok
            else "insufficient_cycles_or_resolution_for_duty_jitter",
            resolution_limited=bool(pulse_cycles < 4 or resolution_pp > 1.0),
            auto_usable=jitter_ok,
            cycles=pulse_cycles,
            resolution_pp=round(resolution_pp, 3),
        )
        result["features"]["model_refined"].append("narrow_pulse_train_timing")
        result["features"]["pulse_train_plateau_fraction"] = round(
            float(pt.get("plateau_fraction", 0.0) or 0.0), 4
        )
        if pulse_duty is not None and 0.0 < duty < 1.0:
            denominator = abs(math.sin(math.pi * duty))
            if denominator > 1e-12:
                harmonic_energy = sum(
                    (math.sin(math.pi * k * duty) / k) ** 2 for k in range(2, 65)
                )
                result["thd_percent"] = float(
                    100.0 * math.sqrt(harmonic_energy) / denominator
                )
                rel["thd_percent"] = reliability(
                    True,
                    0.78,
                    "model_from_fitted_pulse_duty_band_limited_to_64_harmonics",
                    resolution_limited=True,
                    auto_usable=False,
                    band_limited=True,
                    harmonics=64,
                )
    elif waveform_type == "asymmetric_triangle":
        asym_fit = fits.get("asymmetric_triangle")
        if asym_fit:
            scale = float(asym_fit["scale"])
            offset = float(asym_fit["offset"])
            vmax_m = offset + abs(scale)
            vmin_m = offset - abs(scale)
            rms_ac_m = abs(scale) / math.sqrt(3.0)
            result["vmax"], result["vmin"] = vmax_m, vmin_m
            result["vpp"] = abs(scale) * 2.0
            result["rms_ac"] = rms_ac_m
            result["dc_offset"] = offset if known_zero else None
            if known_zero:
                result["rms"] = math.hypot(offset, rms_ac_m)
            if rms_ac_m > 1e-15:
                result["crest_factor"] = abs(scale) / rms_ac_m
            edge = _edge_times(
                t,
                y,
                float(result.get("frequency") or frequency),
                vmin_m,
                vmax_m,
                noise_ratio,
            )
            if edge:
                for key in ("rise_time", "fall_time"):
                    value, reliable, resolution_limited, samples = edge[key]
                    result[key] = value
                    limited = bool(resolution_limited or is_image)
                    rel[key] = reliability(
                        bool(reliable and not limited),
                        max(0.3, min(0.9, 0.75 - 0.25 / max(samples, 1.0)))
                        if reliable
                        else 0.0,
                        "Measured from displayed 10-90% crossings."
                        if reliable and not limited
                        else (
                            "photo_trace_edge_resolution_limited"
                            if limited
                            else "no_resolvable_edge"
                        ),
                        resolution_limited=limited,
                        samples=round(samples, 2),
                        auto_usable=bool(reliable and not limited),
                    )
            result["features"]["model_refined"].append("asymmetric_triangle_template")
        result["triangle_rise_fraction"] = details.get("rise_fraction")
    elif waveform_type == "slew_rate_limited":
        edge_fraction = float(details.get("slew_edge_fraction", 0.0))
        scale = abs(float(details.get("slew_scale", 0.0)))
        offset = float(details.get("slew_offset", np.mean(y)))
        model_r2 = float(details.get("slew_r2", 0.0))
        period_time = 1.0 / frequency if frequency and frequency > 0 else None
        period_samples = float(values.get("period_samples", 0.0))
        edge_samples = edge_fraction * period_samples
        if scale > 0 and period_time:
            rms_ac_m = scale * math.sqrt(max(0.0, 1.0 - 4.0 * edge_fraction / 3.0))
            result["vmax"] = offset + scale
            result["vmin"] = offset - scale
            result["vpp"] = 2.0 * scale
            result["rms_ac"] = rms_ac_m
            result["dc_offset"] = offset if known_zero else None
            if known_zero:
                result["rms"] = math.hypot(offset, rms_ac_m)
            if rms_ac_m > 1e-15:
                result["crest_factor"] = scale / rms_ac_m
            ramp_time = 0.8 * edge_fraction * period_time
            slope_value = 2.0 * scale / max(edge_fraction * period_time, 1e-15)
            result["rise_time"] = ramp_time
            result["fall_time"] = ramp_time
            result["slew_rate"] = slope_value
            result["slew_rate_positive"] = slope_value
            result["slew_rate_negative"] = -slope_value
            amplitude_ok = bool(
                model_r2 >= 0.95
                and not result["clipping"]["detected"]
                and high_freq_noise <= 0.008
                and (not pixel_volts or result["vpp"] >= 8.0 * float(pixel_volts))
            )
            amp_conf = min(0.95, model_r2) if amplitude_ok else 0.2
            for key in ("vmax", "vmin", "vpp"):
                rel[key] = reliability(
                    amplitude_ok,
                    amp_conf,
                    "" if amplitude_ok else "slew_template_fit_or_resolution_insufficient",
                    auto_usable=amplitude_ok,
                )
            rel["rms"] = reliability(
                known_zero and amplitude_ok,
                amp_conf if known_zero and amplitude_ok else 0.2,
                "ground_reference_required"
                if not known_zero
                else ("" if amplitude_ok else "slew_template_fit_or_resolution_insufficient"),
                auto_usable=known_zero and amplitude_ok,
            )
            rel["rms_ac"] = reliability(
                amplitude_ok,
                amp_conf,
                "" if amplitude_ok else "slew_template_fit_or_resolution_insufficient",
                auto_usable=amplitude_ok,
            )
            rel["dc_offset"] = reliability(
                known_zero,
                0.92 if known_zero else 0.0,
                "" if known_zero else "ground_reference_required",
                auto_usable=known_zero,
            )
            rel["crest_factor"] = reliability(
                amplitude_ok and rms_ac_m > 1e-15,
                amp_conf,
                "" if amplitude_ok else "slew_template_fit_or_resolution_insufficient",
                auto_usable=amplitude_ok,
            )
            ramp_ok = bool(
                model_r2 >= 0.95
                and edge_samples >= 4.0
                and not result["clipping"]["detected"]
                and high_freq_noise <= 0.004
            )
            for key in ("rise_time", "fall_time"):
                rel[key] = reliability(
                    ramp_ok,
                    0.82 if ramp_ok else 0.2,
                    "" if ramp_ok else "slew_limited_ramp_resolution_limited",
                    resolution_limited=bool(edge_samples < 4.0),
                    samples=round(edge_samples, 2),
                    auto_usable=bool(ramp_ok and not is_image),
                )
            slew_ok = bool(
                ramp_ok
                and edge_samples >= 4.0
                and noise_ratio <= 0.12
                and not is_image
            )
            for key, value in (
                ("slew_rate", slope_value),
                ("slew_rate_positive", slope_value),
                ("slew_rate_negative", -slope_value),
            ):
                rel[key] = reliability(
                    slew_ok,
                    0.84 if slew_ok else 0.2,
                    "" if slew_ok else "slew_limited_ramp_resolution_or_photo_derivative",
                    resolution_limited=bool(edge_samples < 4.0 or is_image),
                    auto_usable=slew_ok,
                    units="V/s",
                )
        result["features"]["slew_edge_fraction"] = edge_fraction
        result["features"]["slew_edge_samples"] = round(edge_samples, 2)
        result["features"]["slew_model_r2"] = round(model_r2, 5)
        result["features"]["model_refined"].append("slew_rate_limited_template")
    elif waveform_type in ("crossover_distortion", "sine_with_harmonic_distortion"):
        if waveform_type == "crossover_distortion":
            result["features"]["deadzone_fraction"] = details.get("deadzone_fraction")
            result["duty_cycle"] = None
            rel["duty_cycle"] = not_applicable(
                "crossover_dead_zone_no_single_duty_cycle"
            )
            dead = details.get("deadzone_fraction")
            if dead is not None and details.get("crossover_scale") is not None:
                shape = _template("crossover", _PHASE_GRID, float(dead))
                offset = float(details["crossover_offset"])
                scale = float(details["crossover_scale"])
                model_values = offset + scale * shape
                mean_shape = float(np.mean(shape))
                model_mean = offset + scale * mean_shape
                shape_std = float(np.std(shape))
                rms_ac_m = abs(scale) * shape_std
                model_high = float(np.max(model_values))
                model_low = float(np.min(model_values))
                result["vmax"] = model_high
                result["vmin"] = model_low
                result["vpp"] = model_high - model_low
                result["rms_ac"] = rms_ac_m
                result["dc_offset"] = model_mean if known_zero else None
                if known_zero:
                    result["rms"] = math.hypot(model_mean, rms_ac_m)
                if rms_ac_m > 1e-15:
                    peak_dev = max(
                        abs(model_high - model_mean),
                        abs(model_low - model_mean),
                    )
                    result["crest_factor"] = peak_dev / rms_ac_m
                result["features"]["model_refined"].append("crossover_template")
        else:
            result["features"]["harmonic_distortion"] = details.get(
                "harmonic_distortion"
            )
            if known_zero:
                result["dc_offset"] = float(harmonic["coeffs"][0])
            coeffs = low_harmonic.get("coeffs")
            if coeffs is not None and len(coeffs) >= 3:
                order_count = (len(coeffs) - 1) // 2
                phase = np.linspace(0.0, TWO_PI, 4096, endpoint=False)
                model_wave = np.full_like(phase, float(coeffs[0]))
                for order in range(1, order_count + 1):
                    model_wave += float(coeffs[2 * order - 1]) * np.sin(order * phase)
                    model_wave += float(coeffs[2 * order]) * np.cos(order * phase)
                model_high = float(np.max(model_wave))
                model_low = float(np.min(model_wave))
                model_mean = float(np.mean(model_wave))
                model_rms_ac = float(np.std(model_wave))
                result["vmax"] = model_high
                result["vmin"] = model_low
                result["vpp"] = model_high - model_low
                result["rms_ac"] = model_rms_ac
                result["dc_offset"] = model_mean if known_zero else None
                if known_zero:
                    result["rms"] = math.hypot(model_mean, model_rms_ac)
                if model_rms_ac > 1e-15:
                    peak_dev = max(
                        abs(model_high - model_mean),
                        abs(model_low - model_mean),
                    )
                    result["crest_factor"] = peak_dev / model_rms_ac
                result["features"]["model_refined"].append(
                    "harmonic_distortion_model"
                )
    elif waveform_type in ("switching_ripple", "dc_with_ripple"):
        pass

    # Slew rate for all waveforms with physical-applicability / resolution checks.
    policy_frequency = result.get("frequency")
    samples_per_period = (
        1.0 / (policy_frequency * dt)
        if policy_frequency and policy_frequency > 0 and dt > 0
        else None
    )
    if waveform_type == "slew_rate_limited" and result.get("slew_rate") is not None:
        advanced_values["slew_rate"] = result["slew_rate"]
        advanced_values["slew_rate_positive"] = result["slew_rate_positive"]
        advanced_values["slew_rate_negative"] = result["slew_rate_negative"]
    else:
        slew_info = slew_rate_measurement(t, y, noise_ratio=noise_ratio)
        if (
            waveform_type == "sine"
            and frequency
            and frequency > 0
            and float(harmonic.get("fundamental", 0.0)) > 1e-12
        ):
            model_slew = TWO_PI * float(frequency) * float(harmonic["fundamental"])
            slew_info = {
                **slew_info,
                "slew_rate": float(model_slew),
                "slew_positive": float(model_slew),
                "slew_negative": float(-model_slew),
            }
        advanced_values["slew_rate"] = slew_info["slew_rate"]
        advanced_values["slew_rate_positive"] = slew_info["slew_positive"]
        advanced_values["slew_rate_negative"] = slew_info["slew_negative"]
        steep_type = waveform_type in (
            "square",
            "pwm",
            "narrow_duty_pwm",
            "sawtooth",
            "clipped_sine",
        )
        slew_resolution_limited = bool(
            steep_type
            or result["clipping"]["detected"]
            or noise_ratio > 0.12
            or high_freq_noise > 0.002
            or (samples_per_period is not None and samples_per_period < 16.0)
            or is_image
        )
        slew_ok = bool(
            waveform_type
            not in (
                "dc",
                "noisy_unknown",
                "non_periodic_transient",
                "switching_ripple",
                "dc_with_ripple",
                "exponential_rc",
                "damped_oscillation",
                "burst",
                "chirp",
                "frequency_modulation",
                "multi_tone",
            )
            and not slew_resolution_limited
        )
        slew_reason = ""
        if waveform_type in ("dc", "noisy_unknown", "non_periodic_transient"):
            slew_reason = "not_applicable_to_waveform"
        elif result["clipping"]["detected"]:
            slew_reason = "clipped_waveform_slew_not_reliable"
        elif steep_type:
            slew_reason = "steep_edge_resolution_limited_use_slew_rate_limited_template"
        elif noise_ratio > 0.12:
            slew_reason = "noise_amplifies_derivative"
        elif samples_per_period is not None and samples_per_period < 16.0:
            slew_reason = "insufficient_samples_per_period_for_derivative"
        elif is_image:
            slew_reason = "photo_trace_derivative_resolution_limited"
        elif high_freq_noise > 0.002:
            slew_reason = "trace_noise_degrades_derivative"
        elif waveform_type in (
            "switching_ripple",
            "dc_with_ripple",
            "exponential_rc",
            "damped_oscillation",
            "burst",
            "chirp",
            "frequency_modulation",
            "multi_tone",
        ):
            slew_reason = "not_applicable_to_nonstationary_or_ripple_waveform"
        slew_conf = 0.85 if slew_ok else 0.2
        if noise_ratio > 0.03 and slew_ok:
            slew_conf = max(0.4, 0.85 - noise_ratio * 2.0)
        for key, value in (
            ("slew_rate", slew_info["slew_rate"]),
            ("slew_rate_positive", slew_info["slew_positive"]),
            ("slew_rate_negative", slew_info["slew_negative"]),
        ):
            result[key] = value
            rel[key] = reliability(
                slew_ok,
                slew_conf,
                slew_reason,
                resolution_limited=slew_resolution_limited,
                auto_usable=slew_ok,
                units="V/s",
            )

    if waveform_type == "sawtooth":
        result["fall_time"] = None
        rel["fall_time"] = not_applicable(
            "sawtooth_abrupt_reset_no_measurable_fall_transition"
        )

    # Undershoot from existing pulse overshoot measurement.
    overshoot_rel = rel.get("overshoot", {})
    undershoot_value = (
        overshoot_rel.get("undershoot_percent")
        if isinstance(overshoot_rel, dict)
        else None
    )
    advanced_values["undershoot"] = undershoot_value
    if undershoot_value is not None:
        result["undershoot"] = float(undershoot_value)
        rel["undershoot"] = dict(overshoot_rel)
    else:
        result["undershoot"] = None
        if "undershoot" not in rel or rel["undershoot"].get("reason") == "not_applicable_to_waveform_type":
            rel["undershoot"] = not_applicable("undershoot_not_applicable_to_waveform_type")
    result["overshoot_percent"] = result.get("overshoot")
    result["undershoot_percent"] = result.get("undershoot")

    # Pulse width and duty-cycle jitter for pulse trains.
    if waveform_type in ("square", "pwm", "slew_rate_limited"):
        pulse_frequency = (
            policy_frequency
            if policy_frequency and policy_frequency > 0
            else frequency
        )
        pulse_info = pulse_timing(
            t,
            y,
            pulse_frequency,
            vmin=result["vmin"],
            vmax=result["vmax"],
        )
        if result.get("pulse_width") is None:
            result["pulse_width"] = pulse_info.get("pulse_width")
        pulse_width = result.get("pulse_width")
        width_samples = pulse_width / dt if pulse_width and dt > 0 else 0.0
        pulse_ok = bool(
            pulse_width is not None
            and width_samples >= 3.0
            and not result["clipping"]["detected"]
        )
        pulse_resolution = bool(width_samples < 4.0 or (is_image and width_samples < 6.0))
        if waveform_type != "narrow_duty_pwm":
            rel["pulse_width"] = reliability(
                pulse_ok and not pulse_resolution,
                0.82 if pulse_ok else 0.2,
                ""
                if pulse_ok and not pulse_resolution
                else ("pulse_width_resolution_limited" if pulse_resolution else "no_pulse_crossings"),
                resolution_limited=pulse_resolution,
                auto_usable=pulse_ok and not pulse_resolution,
                samples=round(width_samples, 2),
            )
        jitter_std = pulse_info.get("duty_cycle_jitter_std_pp")
        jitter_pp = pulse_info.get("duty_cycle_jitter_pp")
        cycles_count = int(pulse_info.get("cycles", 0))
        resolution_pp = float(pulse_info.get("resolution_duty_pp", 0.0))
        jitter_ok = bool(
            jitter_std is not None
            and cycles_count >= 4
            and resolution_pp <= 1.0
            and noise_ratio < 0.15
            and not result["clipping"]["detected"]
            and (not is_image or resolution_pp <= 0.5)
        )
        jitter_res_limited = bool(
            cycles_count < 4 or resolution_pp > 1.0 or (is_image and resolution_pp > 0.5)
        )
        result["duty_cycle_jitter"] = jitter_std
        result["duty_cycle_jitter_pp"] = jitter_pp
        result["duty_cycle_jitter_resolution_pp"] = resolution_pp
        rel["duty_cycle_jitter"] = reliability(
            jitter_ok,
            0.78 if jitter_ok else 0.2,
            ""
            if jitter_ok
            else (
                "insufficient_cycles_or_resolution_for_duty_jitter"
                if jitter_res_limited
                else "noisy_pulse_duty"
            ),
            resolution_limited=jitter_res_limited,
            auto_usable=jitter_ok,
            cycles=cycles_count,
            resolution_pp=round(resolution_pp, 3),
        )
    elif rel.get("pulse_width", {}).get("reason") == "not_applicable_to_waveform_type":
        result["duty_cycle_jitter"] = None
        result["duty_cycle_jitter_pp"] = None

    # Frequency drift / range for oscillatory stationary or swept waveforms.
    if waveform_type not in ("dc", "exponential_rc", "non_periodic_transient", "noisy_unknown"):
        f_med = analytic.get("inst_freq_median")
        if f_med and f_med > 0:
            if result.get("frequency_drift") is None:
                result["frequency_drift"] = float(analytic.get("inst_freq_slope", 0.0))
            if result.get("frequency_range") is None:
                result["frequency_range"] = float(analytic.get("inst_freq_range", 0.0))
            advanced_values["frequency_drift"] = result.get("frequency_drift")
            advanced_values["frequency_range"] = result.get("frequency_range")
            if rel.get("frequency_drift", {}).get("reason") == "not_applicable_to_waveform_type":
                drift_ok = bool(
                    result["reliability"]["frequency"].get("reliable", False)
                    and cycles >= 3.0
                    and not result["clipping"]["detected"]
                    and noise_ratio < 0.20
                    and (samples_per_period is None or samples_per_period >= 10.0)
                )
                drift_resolution = bool(
                    cycles < 3.0
                    or (samples_per_period is not None and samples_per_period < 10.0)
                )
                drift_rel = reliability(
                    drift_ok,
                    0.78 if drift_ok else 0.2,
                    ""
                    if drift_ok
                    else "insufficient_cycles_or_sampling_for_frequency_drift",
                    resolution_limited=drift_resolution,
                    auto_usable=drift_ok,
                    hz_per_s=round(float(result["frequency_drift"]), 6),
                )
                result["reliability"]["frequency_drift"] = drift_rel
                result["reliability"]["frequency_range"] = dict(drift_rel)
            if rel.get("modulation_depth", {}).get("reason") == "not_applicable_to_waveform_type":
                if waveform_type in ("amplitude_modulation", "frequency_modulation"):
                    pass
            if waveform_type == "amplitude_modulation":
                if result.get("modulation_frequency") is None:
                    result["modulation_frequency"] = env_mod.get(
                        "modulation_frequency"
                    )
                if result.get("modulation_depth") is None:
                    result["modulation_depth"] = env_mod.get("modulation_depth")
                advanced_values["modulation_frequency"] = result.get(
                    "modulation_frequency"
                )
                advanced_values["modulation_depth"] = result.get("modulation_depth")
        if waveform_type == "frequency_modulation":
            advanced_values["modulation_frequency"] = result.get(
                "modulation_frequency"
            )
            advanced_values["frequency_deviation"] = result.get("frequency_deviation")
        if waveform_type == "chirp":
            advanced_values["frequency_range"] = result.get("frequency_range")
        if waveform_type == "burst":
            advanced_values["burst_width"] = result.get("burst_width")
    result["features"]["model_refined"] = list(
        dict.fromkeys(result["features"].get("model_refined", []))
    )

    if is_image:
        for key in ("rise_time", "fall_time"):
            entry = rel.get(key)
            if entry and (entry.get("auto_usable") or entry.get("reliable")):
                updated = dict(entry)
                updated["reliable"] = False
                updated["auto_usable"] = False
                updated["resolution_limited"] = True
                updated["reason"] = "photo_trace_edge_resolution_limited"
                updated["confidence"] = round(
                    min(float(updated.get("confidence", 0.0)), 0.35), 3
                )
                rel[key] = updated

    # THD+N and spectral-purity reliability policy.
    nonstationary_for_spectrum = waveform_type in (
        "exponential_rc",
        "damped_oscillation",
        "burst",
        "chirp",
        "frequency_modulation",
        "non_periodic_transient",
    )
    thd_n_value = result.get("thd_plus_n_percent")
    thd_n_ok = bool(
        thd_n_value is not None
        and harmonic["fundamental"] > 1e-12
        and not nonstationary_for_spectrum
        and result["type"] not in ("noisy_unknown",)
    )
    band_limited_type = waveform_type in (
        "square",
        "pwm",
        "sawtooth",
        "narrow_duty_pwm",
        "clipped_sine",
    )
    thd_n_auto = bool(
        thd_n_ok
        and not band_limited_type
        and waveform_type not in ("multi_tone", "amplitude_modulation")
        and not is_image
        and noise_ratio < 0.25
        and high_freq_noise <= 0.01
    )
    rel["thd_plus_n_percent"] = reliability(
        thd_n_ok,
        0.82 if thd_n_ok else 0.15,
        ""
        if thd_n_ok
        else "nonstationary_or_unknown_waveform",
        resolution_limited=bool(band_limited_type or is_image),
        auto_usable=thd_n_auto,
        band_limited=True,
    )
    rel["spectral_purity"] = reliability(
        bool(thd_n_value is not None and waveform_type != "dc"),
        0.82 if thd_n_value is not None else 0.15,
        "fundamental_rms_over_total_ac_rms",
        auto_usable=False,
    )

    # Sampling, aliasing and missing-period policy.
    sampling_rate = 1.0 / dt if dt > 0 else None
    nyquist = sampling_rate / 2.0 if sampling_rate else None
    alias_risk = bool(
        policy_frequency
        and policy_frequency > 0
        and sampling_rate
        and policy_frequency > 0.40 * sampling_rate
    )
    insufficient_sampling = bool(
        samples_per_period is not None and samples_per_period < 8.0
    )
    severe_undersampling = bool(
        samples_per_period is not None and samples_per_period < 4.0
    )
    missing_periods = bool(
        0 < cycles < 2.0
        and waveform_type
        not in (
            "dc",
            "exponential_rc",
            "damped_oscillation",
            "burst",
            "chirp",
            "non_periodic_transient",
            "noisy_unknown",
        )
    )
    result["sampling_rate_hz"] = sampling_rate
    result["nyquist_hz"] = nyquist
    result["samples_per_period"] = samples_per_period
    result["aliasing_risk"] = alias_risk
    result["insufficient_sampling"] = insufficient_sampling
    result["missing_periods"] = missing_periods
    result["features"]["aliasing_risk"] = alias_risk
    result["features"]["samples_per_period"] = (
        None if samples_per_period is None else round(samples_per_period, 3)
    )
    if alias_risk:
        extra_blockers.append("aliasing_risk_near_nyquist")
        result["ambiguous"] = True
        for key in ("frequency", "period", "frequency_drift", "frequency_range"):
            entry = rel.get(key)
            if entry:
                updated = dict(entry)
                updated["reliable"] = False
                updated["auto_usable"] = False
                updated["reason"] = "aliasing_risk_near_nyquist"
                rel[key] = updated
    if insufficient_sampling:
        extra_blockers.append("insufficient_sampling")
        result["ambiguous"] = True
        high_precision = (
            "rise_time",
            "fall_time",
            "slew_rate",
            "slew_rate_positive",
            "slew_rate_negative",
            "duty_cycle_jitter",
            "pulse_width",
            "thd_percent",
            "thd_plus_n_percent",
            "damping_coefficient",
            "overshoot",
            "undershoot",
        )
        for key in high_precision:
            entry = rel.get(key)
            if entry:
                updated = dict(entry)
                updated["reliable"] = False
                updated["auto_usable"] = False
                updated["resolution_limited"] = True
                updated["reason"] = "insufficient_sampling_per_period"
                rel[key] = updated
        if severe_undersampling:
            for key in ("frequency", "period"):
                entry = rel.get(key)
                if entry:
                    updated = dict(entry)
                    updated["reliable"] = False
                    updated["auto_usable"] = False
                    updated["reason"] = "severe_undersampling_aliasing_possible"
                    rel[key] = updated
    if missing_periods:
        extra_blockers.append("missing_periods")
        for key in ("frequency", "period"):
            entry = rel.get(key)
            if entry:
                updated = dict(entry)
                updated["reliable"] = False
                updated["auto_usable"] = False
                updated["reason"] = "insufficient_complete_cycles"
                rel[key] = updated
    if high_freq_noise > 0.003:
        for key in (
            "rise_time",
            "fall_time",
            "slew_rate",
            "slew_rate_positive",
            "slew_rate_negative",
            "duty_cycle_jitter",
            "pulse_width",
        ):
            entry = rel.get(key)
            if entry and entry.get("auto_usable"):
                updated = dict(entry)
                updated["auto_usable"] = False
                updated["reliable"] = False
                updated["reason"] = "trace_noise_degrades_high_precision_measurement"
                updated["confidence"] = round(
                    min(float(updated.get("confidence", 0.0)), 0.35), 3
                )
                rel[key] = updated
    if noise_ratio > 0.35 and override is None:
        extra_blockers.append("excessive_noise")
    if is_image:
        # Optical trace extraction has pixel-quantised amplitude, timing and
        # spectral metrics; keep them reportable but not auto-usable. Frequency
        # and period can remain auto-usable when timebase/capture checks pass.
        image_auto_allowed = {"frequency", "period"}
        if result.get("type") == "dc":
            image_auto_allowed.add("dc_offset")
        for key, entry in list(rel.items()):
            if key in image_auto_allowed or not isinstance(entry, dict):
                continue
            if entry.get("auto_usable") or entry.get("reliable"):
                updated = dict(entry)
                updated["auto_usable"] = False
                updated["resolution_limited"] = True
                if not updated.get("reason"):
                    updated["reason"] = "photo_trace_resolution_limited"
                rel[key] = updated

    # Recompute global eligibility from measurement reliability and policy.
    required = [
        "frequency",
        "period",
        "vmax",
        "vmin",
        "vpp",
        "rms",
        "dc_offset",
        "duty_cycle",
    ]
    if not known_zero:
        required.remove("rms")
        required.remove("dc_offset")
    if waveform_type == "noisy_unknown":
        required = ["frequency", "period", "vpp", "rms"]
    eligible, missing = auto_eligible(rel, required)
    blockers = []
    for item in [*missing, *extra_blockers]:
        if item and item not in blockers:
            blockers.append(item)
    if result["clipping"]["detected"]:
        eligible = False
        if "clipping_limits_source_measurement" not in blockers:
            blockers.append("clipping_limits_source_measurement")
    if result["type"] == "noisy_unknown" or result.get("ambiguous"):
        eligible = False
        if result["type"] == "noisy_unknown" and "waveform_unknown" not in blockers:
            blockers.append("waveform_unknown")
        if result.get("ambiguous") and "ambiguous_classification" not in blockers:
            blockers.append("ambiguous_classification")
    if extra_blockers:
        eligible = False
    result["auto_evaluation_eligible"] = bool(eligible)
    result["auto_evaluation_blockers"] = blockers
    result["auto_evaluation_policy"] = {
        "global_eligible": bool(eligible),
        "required_measurements": required,
        "blockers": blockers,
        "per_measurement": {
            key: {
                "reliable": bool(entry.get("reliable", False)),
                "auto_usable": bool(entry.get("auto_usable", False)),
                "reason": entry.get("reason", ""),
            }
            for key, entry in rel.items()
        },
        "alias_risk": alias_risk,
        "insufficient_sampling": insufficient_sampling,
        "missing_periods": missing_periods,
        "screen_overflow": bool(result["clipping"].get("screen_overflow")),
        "signal_clipped": bool(result["clipping"].get("signal_clipped")),
        "classification_ambiguous": bool(result.get("ambiguous")),
    }
    return result


def _apply_transient_metadata(result, t, y_raw, transient_info):
    """Add transient/impulse evidence without deleting physical short pulses."""
    info = dict(transient_info)
    detected = bool(info.get("detected", False))
    result["transient_evidence"] = info
    result["impulse_detected"] = detected
    result["impulse_count"] = len(info.get("indices", []))
    result["impulse_indices"] = list(info.get("indices", []))
    result["impulse_times"] = list(info.get("times", []))
    result["robust_vpp"] = float(info.get("robust_vpp", np.ptp(y_raw)))
    result["robust_vmax"] = float(info.get("robust_vmax", np.max(y_raw)))
    result["robust_vmin"] = float(info.get("robust_vmin", np.min(y_raw)))
    result["raw_vpp"] = float(np.ptp(y_raw))
    result["artifact_vs_physical"] = "ambiguous" if detected else "not_applicable"
    rel = result.setdefault("reliability", {})
    rel.setdefault(
        "robust_vpp",
        reliability(
            True,
            0.8 if detected else 0.7,
            "median_filtered_envelope_excludes_spike_limited_by_resolution",
        ),
    )
    if detected:
        # Preserve the actual measured raw extrema/Vpp/RMS while reporting robust values.
        result["vmax"] = float(np.max(y_raw))
        result["vmin"] = float(np.min(y_raw))
        result["vpp"] = float(np.ptp(y_raw))
        result["rms"] = (
            float(np.sqrt(np.mean(y_raw * y_raw)))
            if result.get("known_zero", True)
            else None
        )
        result["rms_ac"] = float(np.std(y_raw))
        result["ambiguous"] = True
        result["notes"] = list(result.get("notes", [])) + [
            "Isolated sample impulse/glitch detected; it may be a measurement artefact "
            "or a physical transient, so raw Vpp is preserved and amplitude/energy "
            "measurements are not auto-usable."
        ]
        result["type_confidence"] = round(
            min(float(result.get("type_confidence", 0.0)), 0.64), 3
        )
        for key in (
            "vmax",
            "vmin",
            "vpp",
            "rms",
            "rms_ac",
            "crest_factor",
            "thd_percent",
            "thd_plus_n_percent",
            "slew_rate",
        ):
            if key in rel:
                updated = dict(rel[key])
                updated["reliable"] = False
                updated["auto_usable"] = False
                updated["reason"] = "impulse_or_glitch_ambiguous_artifact_vs_transient"
                updated["confidence"] = round(
                    min(float(updated.get("confidence", 0.0)), 0.3), 3
                )
                rel[key] = updated
        result["auto_evaluation_eligible"] = False
        blockers = list(result.get("auto_evaluation_blockers", []))
        if "impulse_or_transient_ambiguous" not in blockers:
            blockers.append("impulse_or_transient_ambiguous")
        result["auto_evaluation_blockers"] = blockers
        if isinstance(result.get("auto_evaluation_policy"), dict):
            policy = result["auto_evaluation_policy"]
            policy["global_eligible"] = False
            policy["blockers"] = blockers
            policy["impulse_or_transient_ambiguous"] = True
            policy["per_measurement"] = {
                key: {
                    "reliable": bool(entry.get("reliable", False)),
                    "auto_usable": bool(entry.get("auto_usable", False)),
                    "reason": entry.get("reason", ""),
                }
                for key, entry in rel.items()
            }
    return result


def analyze_waveform(t, y, *, known_zero=True, meta=None):
    """Classify a waveform and return scope measurements with per-measurement reliability."""
    meta = dict(meta or {})
    t, y, dt = _uniformize(t, y)
    duration = float(t[-1] - t[0])
    y_raw = y.astype(float)
    transient_full = detect_impulses(t, y_raw)
    transient_clean = transient_full.get("clean_y", y_raw)
    transient_info = {k: v for k, v in transient_full.items() if k != "clean_y"}
    y = np.asarray(transient_clean, dtype=float)
    if _check_dc(y, meta):
        result = _dc_result(t, y_raw, known_zero, meta)
        return _apply_transient_metadata(result, t, y_raw, transient_info)

    mean_y = float(np.mean(y))
    yc = y - mean_y
    variance = float(np.mean(yc * yc))
    high_freq_noise = _median_noise_ratio(y)
    if variance <= 1e-24:
        result = _dc_result(t, y_raw, known_zero, meta)
        return _apply_transient_metadata(result, t, y_raw, transient_info)

    window = np.hanning(len(y))
    spectrum = np.abs(np.fft.rfft(yc * window))
    if len(spectrum) < 4:
        result = _dc_result(t, y_raw, known_zero, meta)
        return _apply_transient_metadata(result, t, y_raw, transient_info)
    peak_index = int(np.argmax(spectrum[1:-1]) + 1)
    df = 1.0 / (len(y) * dt)
    peak_f = float(peak_index * df)
    peak_ratio = float(spectrum[peak_index] / max(float(np.median(spectrum[1:])), 1e-12))
    low = max(1e-12, peak_f - 1.5 * df)
    high = min(0.49 / dt, peak_f + 1.5 * df)
    if high <= low:
        frequency = peak_f
    else:
        fit_harmonics = max(1, min(12, int(0.45 / max(peak_f * dt, 1e-15))))

        def loss(candidate):
            mat = _harmonic_basis(t, candidate, fit_harmonics)
            coeffs, *_ = np.linalg.lstsq(mat, y, rcond=None)
            residual = y - mat @ coeffs
            return float(np.mean(residual * residual))

        frequency = float(
            minimize_scalar(
                loss,
                bounds=(low, high),
                method="bounded",
                options={"xatol": max(1e-12, peak_f * 1e-7)},
            ).x
        )
    harmonics = max(1, min(25, int(0.45 / max(frequency * dt, 1e-15))))
    harmonic = _harmonic_fit(t, y, frequency, harmonics)
    low_harmonic = _harmonic_fit(t, y, frequency, min(5, harmonics))
    harmonic5_sse = float(np.sum(low_harmonic["residual"] ** 2))
    cycles = frequency * duration
    total_std = float(np.std(y))
    noise_ratio = harmonic["noise_rms"] / max(total_std, 1e-15)
    harmonic_r2 = None
    if total_std > 1e-15:
        harmonic_r2 = 1.0 - float(np.var(harmonic["residual"])) / (total_std * total_std)
        harmonic_r2 = float(np.clip(harmonic_r2, 0.0, 1.0))
    theta = TWO_PI * frequency * (t - t[0]) + harmonic["phase"]
    spectral = harmonic_spectrum(t, y, frequency, harmonics=harmonics)

    sine_fit = _fit_template(y, theta, "sine", None, 0.0, 0.0)
    triangle_fit = _fit_template(
        y, theta, "triangle", None, 0.0, _template_phase("triangle")
    )
    sawtooth_fit = _fit_template(
        y, theta, "sawtooth", None, 0.0, _template_phase("sawtooth")
    )
    sawtooth_fit = _robust_refit_template(y, theta, "sawtooth", None, sawtooth_fit, 90.0)
    square_fit = _fit_template(y, theta, "square", None, 0.0, _template_phase("square"))
    square_soft_fit = None
    square_blur_fit = None
    for edge in (0.02, 0.04, 0.06, 0.08, 0.12, 0.16, 0.20, 0.25, 0.30, 0.35):
        soft_fit = _fit_template(
            y, theta, "square_soft", edge, 0.0, _template_phase("square_soft", edge)
        )
        if soft_fit and (square_soft_fit is None or soft_fit["sse"] < square_soft_fit["sse"]):
            square_soft_fit = soft_fit
        if edge <= 0.10 and soft_fit and (
            square_blur_fit is None or soft_fit["sse"] < square_blur_fit["sse"]
        ):
            square_blur_fit = soft_fit
    square_soft_fit = _refine_template_fit(
        y, theta, "square_soft", square_soft_fit, 0.02, 0.50, span=0.04, count=17
    )
    square_blur_fit = _refine_template_fit(
        y, theta, "square_soft", square_blur_fit, 0.02, 0.10, span=0.02, count=7
    )
    if square_blur_fit and (square_fit is None or square_blur_fit["sse"] < square_fit["sse"]):
        square_fit = square_blur_fit
    half_fit = _fit_template(
        y, theta, "half_wave_rectified", None, 0.0, _template_phase("half_wave_rectified")
    )
    full_fit = _fit_template(
        y, theta, "full_wave_rectified", None, 0.0, _template_phase("full_wave_rectified")
    )
    best_pwm = None
    pwm_grid = sorted(
        set(
            [round(float(v), 4) for v in np.arange(0.10, 0.901, 0.025)]
            + [0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.09]
            + [0.91, 0.92, 0.93, 0.94, 0.95, 0.96, 0.97, 0.98]
        )
    )
    for duty in pwm_grid:
        fit = _fit_template(
            y, theta, "pwm", float(duty), 0.0, _template_phase("pwm", float(duty))
        )
        if fit and (best_pwm is None or fit["sse"] < best_pwm["sse"]):
            best_pwm = fit
    best_pwm = _refine_template_fit(
        y, theta, "pwm", best_pwm, 0.02, 0.98, span=0.02, count=9
    )
    crossover_fit = None
    for dead in (0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50, 0.60):
        fit = _fit_template(
            y, theta, "crossover", dead, 0.0, _template_phase("crossover", dead)
        )
        if fit and (crossover_fit is None or fit["sse"] < crossover_fit["sse"]):
            crossover_fit = fit
    crossover_fit = _refine_template_fit(
        y, theta, "crossover", crossover_fit, 0.02, 0.70, span=0.04, count=9
    )
    asym_triangle_fit = None
    if triangle_fit and triangle_fit["r2"] > 0.55:
        for rise_fraction in (0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85):
            fit = _fit_template(
                y,
                theta,
                "asymmetric_triangle",
                rise_fraction,
                0.0,
                _template_phase("asymmetric_triangle", rise_fraction),
            )
            if fit and (
                asym_triangle_fit is None or fit["sse"] < asym_triangle_fit["sse"]
            ):
                asym_triangle_fit = fit
        asym_triangle_fit = _refine_template_fit(
            y,
            theta,
            "asymmetric_triangle",
            asym_triangle_fit,
            0.05,
            0.95,
            span=0.04,
            count=9,
        )
    best_clip = None
    clip_levels = [0.40, 0.45, 0.50, 0.55, 0.60, 0.65]
    clip_levels += [0.70, 0.75, 0.80, 0.85, 0.90, 0.92, 0.94, 0.96]
    for level in clip_levels:
        fit = _fit_template(
            y, theta, "clipped_sine", level, 0.0, _template_phase("clipped_sine", level)
        )
        if fit and (best_clip is None or fit["sse"] < best_clip["sse"]):
            best_clip = fit
    best_clip = _refine_template_fit(
        y, theta, "clipped_sine", best_clip, 0.40, 0.97, span=0.04, count=17
    )

    flat_top, flat_fraction, flat_both, flat_upper, flat_lower = _flat_edge_fraction(y)
    scores = {
        "sine": sine_fit["r2"] if sine_fit else -1.0,
        "triangle": triangle_fit["r2"] if triangle_fit else -1.0,
        "sawtooth": sawtooth_fit["r2"] if sawtooth_fit else -1.0,
        "square": square_fit["r2"] if square_fit else -1.0,
        "half_wave_rectified": half_fit["r2"] if half_fit else -1.0,
        "full_wave_rectified": full_fit["r2"] if full_fit else -1.0,
    }
    notes = []
    equivalent = []
    clip_equivalent_to_sine = False
    if best_clip:
        clip_r2 = best_clip["r2"]
        clip_level = float(best_clip["parameter"])
        if clip_level >= 0.94 and clip_r2 - scores["sine"] < 0.003:
            clip_r2 = -1.0
            clip_equivalent_to_sine = True
        elif flat_top and clip_r2 >= scores["sine"] - 0.01:
            scores["clipped_sine"] = clip_r2
        else:
            sse_sine = float(sine_fit["sse"]) if sine_fit else float("inf")
            improvement = sse_sine - float(best_clip["sse"])
            noise_var = max(float(best_clip["sse"]) / max(len(y) - 5, 1), 1e-24)
            significant = bool(
                clip_r2 > scores["sine"]
                and clip_level <= 0.94
                and improvement > 10.0 * noise_var
            )
            if significant or clip_r2 - scores["sine"] > 0.03:
                scores["clipped_sine"] = clip_r2
            else:
                scores["clipped_sine"] = -1.0
    else:
        clip_level = None
    if best_pwm:
        best_duty = float(best_pwm["parameter"])
        if abs(best_duty - 0.5) <= 0.045:
            scores["pwm"] = -1.0
            equivalent.append("pwm_50pct")
        else:
            scores["pwm"] = best_pwm["r2"]
    else:
        best_duty = 0.5

    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    top_type, top_r2 = ranked[0]
    second_type, second_r2 = ranked[1]
    margin = top_r2 - second_r2
    # A flat-topped sine is classified as clipped_sine if its clipped model wins or
    # the edge dwell is strong enough and the clipped model is at least close.
    if (
        flat_top
        and top_type == "sine"
        and best_clip
        and float(best_clip["parameter"]) <= 0.94
        and best_clip["r2"] >= top_r2 - 0.012
    ):
        top_type = "clipped_sine"
        top_r2 = float(best_clip["r2"])
        second_type, second_r2 = "sine", scores["sine"]
        margin = top_r2 - second_r2
    # A blurred rectangular pulse has flat regions on both rails, whereas a
    # half/full-wave rectified sine has only one flat rail and a smooth hump.
    if (
        top_type in ("half_wave_rectified", "full_wave_rectified")
        and best_pwm
        and scores.get("pwm", -1.0)
        >= top_r2 - (0.10 if flat_both >= 0.25 else 0.04)
        and flat_both >= 0.15
    ):
        top_type = "pwm"
        top_r2 = scores["pwm"]
        remaining = [
            (name, value)
            for name, value in ranked
            if name not in ("pwm", "half_wave_rectified", "full_wave_rectified")
        ]
        if remaining:
            second_type, second_r2 = remaining[0]
            margin = top_r2 - second_r2
        notes.append("Two flat rails favour PWM over a rectified sine.")

    confidence = float(
        np.clip(0.25 + 0.65 * max(0.0, top_r2) + 2.2 * max(0.0, margin), 0.0, 0.98)
    )
    ambiguous = bool(margin < 0.007 or confidence < 0.70)
    if top_type == "sine" and clip_equivalent_to_sine:
        notes.append("Near-sinusoidal fit; no distinct clip plateau resolved.")
    if (
        top_r2 < 0.72
        or (peak_ratio < 6.0 and top_r2 < 0.85)
        or (noise_ratio > 0.60 and top_r2 < 0.88)
    ):
        top_type = "noisy_unknown"
        confidence = min(confidence, 0.40)
        ambiguous = True
        notes.append("No stable periodic template or harmonic fundamental fits this trace.")
    if top_type == "square" and abs(best_duty - 0.5) <= 0.045:
        equivalent.append("pwm_50pct")
        notes.append("A 50% duty rectangular pulse is mathematically identical to a square wave.")
    if top_type == "clipped_sine":
        notes.append("Flat-topped sine: displayed extrema are clipped; source amplitude is unknown.")
        if best_clip is None:
            clip_level = None
        else:
            clip_level = float(best_clip["parameter"])
    if top_type == "noisy_unknown":
        notes.append("Waveform is noisy or does not match a reliable periodic template.")

    if top_type == "noisy_unknown" and _check_dc(y, meta):
        return _dc_result(t, y, known_zero, meta)
    if top_type == "noisy_unknown" and peak_ratio < 6.0 and abs(mean_y) > 1e-12:
        if float(np.ptp(y)) <= 0.01 * abs(mean_y):
            return _dc_result(t, y, known_zero, meta)

    alternatives = []
    for name, value in ranked[1:4]:
        if value > -0.9 and value >= top_r2 - 0.08:
            alternatives.append({"type": name, "fit_r2": round(float(value), 4)})
    if top_type == "noisy_unknown" and not alternatives:
        for name, value in ranked[:3]:
            alternatives.append({"type": name, "fit_r2": round(float(max(value, -1.0)), 4)})
    confidence = round(float(np.clip(confidence, 0.0, 0.98)), 3)
    if ambiguous:
        confidence = min(confidence, 0.64)

    screen_clipped = bool(meta.get("screen_clipped", False))
    signal_clipped = bool(top_type == "clipped_sine" or flat_top and top_type == "sine")
    if screen_clipped and not meta.get("interior_flat_top", False):
        # Do not call display-range truncation "circuit clipping": boundary plateaus
        # are indistinguishable from screen overflow without an unclipped reference.
        signal_clipped = False
    clipping = clipping_assessment(
        screen_clipped=screen_clipped,
        flat_top=signal_clipped,
        flat_fraction=flat_fraction,
        signal_clip_fraction=clip_level if signal_clipped else None,
    )

    values = _derive_measurements(
        t, y, frequency, top_type, known_zero, noise_ratio
    )
    if top_type in ("square", "pwm") and frequency > 0:
        period_time = 1.0 / frequency
        for prefix in ("_rise", "_fall"):
            value, reliable, resolution_limited, samples = values[prefix]
            if value is not None and value < 0.10 * period_time:
                values["rise_time" if prefix == "_rise" else "fall_time"] = None
                values[prefix] = (None, False, True, samples)
    model_refined = []
    # Rasterized sharp extrema (triangle peaks, clipped sine plateaus) are slightly
    # shaved by stroke thickness. Use the high-R2 fitted template to refine displayed
    # extrema/RMS without inventing rise/fall timing beyond sample resolution.
    if top_type == "sine" and sine_fit and sine_fit["r2"] >= 0.90:
        scale = abs(float(sine_fit["scale"]))
        offset = float(sine_fit["offset"])
        vmax_m = offset + scale
        vmin_m = offset - scale
        rms_ac_m = scale / math.sqrt(2.0)
        values["vmax"], values["vmin"] = vmax_m, vmin_m
        values["vpp"] = 2.0 * scale
        values["rms_ac"] = rms_ac_m
        values["dc_offset"] = offset if known_zero else None
        if known_zero:
            values["rms"] = math.hypot(offset, rms_ac_m)
        if rms_ac_m > 1e-15:
            values["crest_factor"] = scale / rms_ac_m
        model_refined.append("sine_template")
    elif top_type == "triangle" and triangle_fit and triangle_fit["r2"] >= 0.92:
        scale = float(triangle_fit["scale"])
        offset = float(triangle_fit["offset"])
        lo, hi = (-1.0, 1.0) if scale >= 0 else (1.0, -1.0)
        vmax_m = offset + scale * hi
        vmin_m = offset + scale * lo
        rms_ac_m = abs(scale) / math.sqrt(3.0)
        values["vmax"], values["vmin"] = vmax_m, vmin_m
        values["vpp"] = abs(scale) * 2.0
        values["rms_ac"] = rms_ac_m
        values["dc_offset"] = offset if known_zero else None
        if known_zero:
            values["rms"] = math.hypot(offset, rms_ac_m)
        if rms_ac_m > 1e-15:
            values["crest_factor"] = abs(scale) / rms_ac_m
        model_refined.append("triangle_template")
    elif top_type == "sawtooth" and sawtooth_fit and sawtooth_fit["r2"] >= 0.90:
        scale = float(sawtooth_fit["scale"])
        offset = float(sawtooth_fit["offset"])
        hi, lo = (1.0, -1.0) if scale >= 0 else (-1.0, 1.0)
        vmax_m = offset + scale * hi
        vmin_m = offset + scale * lo
        rms_ac_m = abs(scale) / math.sqrt(3.0)
        values["vmax"], values["vmin"] = vmax_m, vmin_m
        values["vpp"] = abs(scale) * 2.0
        values["rms_ac"] = rms_ac_m
        values["dc_offset"] = offset if known_zero else None
        if known_zero:
            values["rms"] = math.hypot(offset, rms_ac_m)
        if rms_ac_m > 1e-15:
            values["crest_factor"] = abs(scale) / rms_ac_m
        model_refined.append("sawtooth_robust_template")
    elif (
        top_type == "half_wave_rectified"
        and half_fit
        and half_fit["r2"] >= 0.90
    ):
        scale = float(half_fit["scale"])
        offset = float(half_fit["offset"])
        mean_shape = 1.0 / math.pi
        variance = 0.25 - mean_shape**2
        model_mean = offset + scale * mean_shape
        vmax_m = offset + max(scale, 0.0)
        vmin_m = offset + min(scale, 0.0)
        rms_ac_m = abs(scale) * math.sqrt(variance)
        values["vmax"], values["vmin"] = vmax_m, vmin_m
        values["vpp"] = abs(scale)
        values["rms_ac"] = rms_ac_m
        values["dc_offset"] = model_mean if known_zero else None
        if known_zero:
            values["rms"] = math.hypot(model_mean, rms_ac_m)
        if rms_ac_m > 1e-15:
            peak_dev = max(abs(vmax_m - model_mean), abs(vmin_m - model_mean))
            values["crest_factor"] = peak_dev / rms_ac_m
        model_refined.append("half_wave_template")
    elif (
        top_type == "full_wave_rectified"
        and full_fit
        and full_fit["r2"] >= 0.90
    ):
        scale = float(full_fit["scale"])
        offset = float(full_fit["offset"])
        hi, lo = (1.0, 0.0) if scale >= 0 else (0.0, 1.0)
        mean_shape = 2.0 / math.pi
        variance = 0.5 - mean_shape**2
        model_mean = offset + scale * mean_shape
        vmax_m = offset + scale * hi
        vmin_m = offset + scale * lo
        rms_ac_m = abs(scale) * math.sqrt(variance)
        values["vmax"], values["vmin"] = vmax_m, vmin_m
        values["vpp"] = abs(scale)
        values["rms_ac"] = rms_ac_m
        values["dc_offset"] = model_mean if known_zero else None
        if known_zero:
            values["rms"] = math.hypot(model_mean, rms_ac_m)
        if rms_ac_m > 1e-15:
            peak_dev = max(abs(vmax_m - model_mean), abs(vmin_m - model_mean))
            values["crest_factor"] = peak_dev / rms_ac_m
        model_refined.append("full_wave_template")
    elif (
        top_type == "clipped_sine"
        and best_clip
        and best_clip["r2"] >= 0.92
    ):
        clip = float(best_clip["parameter"])
        scale = abs(float(best_clip["scale"]))
        offset = float(best_clip["offset"])
        theta0 = math.asin(clip)
        integral = (theta0 / 2.0 - math.sin(2.0 * theta0) / 4.0) + clip**2 * (
            math.pi / 2.0 - theta0
        )
        var = (2.0 / math.pi) * integral
        vmax_m = offset + scale * clip
        vmin_m = offset - scale * clip
        rms_ac_m = scale * math.sqrt(max(0.0, var))
        values["vmax"], values["vmin"] = vmax_m, vmin_m
        values["vpp"] = 2.0 * scale * clip
        values["rms_ac"] = rms_ac_m
        values["dc_offset"] = offset if known_zero else None
        if known_zero:
            values["rms"] = math.hypot(offset, rms_ac_m)
        if rms_ac_m > 1e-15:
            values["crest_factor"] = scale * clip / rms_ac_m
        model_refined.append("clipped_sine_template")
    elif (
        top_type in ("square", "pwm")
        and values["_duty_found"]
        and values["duty_cycle"] is not None
        and top_r2 >= 0.80
        and noise_ratio < 0.20
    ):
        duty = float(values["duty_cycle"])
        vmax_r, vmin_r = values["vmax"], values["vmin"]
        dc_pulse = duty * vmax_r + (1.0 - duty) * vmin_r
        rms_ac_p = math.sqrt(
            max(0.0, duty * (vmax_r - dc_pulse) ** 2 + (1.0 - duty) * (vmin_r - dc_pulse) ** 2)
        )
        values["rms_ac"] = rms_ac_p
        values["rms"] = (
            math.sqrt(max(0.0, duty * vmax_r**2 + (1.0 - duty) * vmin_r**2))
            if known_zero
            else None
        )
        if rms_ac_p > 1e-15:
            peak_dev = max(abs(vmax_r - dc_pulse), abs(vmin_r - dc_pulse))
            values["crest_factor"] = peak_dev / rms_ac_p
        model_refined.append("pulse_levels_and_duty")
    if top_type == "pwm" and best_pwm and best_pwm["r2"] >= 0.80:
        duty_model = float(best_pwm["parameter"])
        if float(best_pwm["scale"]) < 0.0:
            duty_model = 1.0 - duty_model
        model_mean = (
            duty_model * values["vmax"] + (1.0 - duty_model) * values["vmin"]
        )
        rms_ac_model = math.sqrt(
            max(
                0.0,
                duty_model * (values["vmax"] - model_mean) ** 2
                + (1.0 - duty_model) * (values["vmin"] - model_mean) ** 2,
            )
        )
        values["duty_cycle"] = duty_model
        values["_duty_found"] = True
        values["rms_ac"] = rms_ac_model
        values["dc_offset"] = model_mean if known_zero else None
        if known_zero:
            values["rms"] = math.sqrt(
                max(
                    0.0,
                    duty_model * values["vmax"] ** 2
                    + (1.0 - duty_model) * values["vmin"] ** 2,
                )
            )
        if rms_ac_model > 1e-15:
            peak_dev = max(
                abs(values["vmax"] - model_mean),
                abs(values["vmin"] - model_mean),
            )
            values["crest_factor"] = peak_dev / rms_ac_model
        model_refined.append("pwm_duty_model")
    elif known_zero and top_type == "square" and square_fit and square_fit["r2"] >= 0.90:
        model_mean = float(square_fit["offset"])
        values["dc_offset"] = model_mean
        if values["rms_ac"] is not None:
            values["rms"] = math.hypot(model_mean, values["rms_ac"])
        if values["rms_ac"] and values["rms_ac"] > 1e-15:
            peak_dev = max(
                abs(values["vmax"] - model_mean),
                abs(values["vmin"] - model_mean),
            )
            values["crest_factor"] = peak_dev / values["rms_ac"]
    if frequency and frequency > 0 and top_type in (
        "sine",
        "triangle",
        "sawtooth",
        "square",
        "pwm",
        "half_wave_rectified",
        "full_wave_rectified",
        "clipped_sine",
    ):
        refined_edges = _edge_times(
            t,
            y,
            frequency,
            float(values["vmin"]),
            float(values["vmax"]),
            noise_ratio,
        )
        if refined_edges:
            for key, prefix in (("rise_time", "_rise"), ("fall_time", "_fall")):
                value, reliable, resolution_limited, samples = refined_edges[key]
                if (
                    top_type in ("square", "pwm")
                    and value is not None
                    and value < 0.10 / frequency
                ):
                    value = None
                    reliable = False
                    resolution_limited = True
                values[key] = value
                values[prefix] = (value, reliable, resolution_limited, samples)
    period = 1.0 / frequency
    edge_reason = (
        "Pulse edges are limited by photo/display resolution; this is not a device rise time."
        if top_type in ("square", "pwm")
        else "Measured from displayed 10-90% crossings."
    )
    if values["_rise"][1]:
        rise_rel = reliability(
            True,
            max(0.3, min(0.9, 0.75 - 0.25 / max(values["_rise"][3], 1.0))),
            edge_reason,
            samples=round(values["_rise"][3], 2),
        )
    else:
        rise_rel = reliability(
            False,
            0.0,
            "resolution_limited" if values["_rise"][2] else "no_resolvable_rising_edge",
            resolution_limited=bool(values["_rise"][2]),
            samples=round(values["_rise"][3], 2),
        )
    if values["_fall"][1]:
        fall_rel = reliability(
            True,
            max(0.3, min(0.9, 0.75 - 0.25 / max(values["_fall"][3], 1.0))),
            edge_reason,
            samples=round(values["_fall"][3], 2),
        )
    else:
        fall_rel = reliability(
            False,
            0.0,
            "resolution_limited" if values["_fall"][2] else "no_resolvable_falling_edge",
            resolution_limited=bool(values["_fall"][2]),
            samples=round(values["_fall"][3], 2),
        )

    periodic_ok = top_type not in ("noisy_unknown",)
    freq_conf = float(
        np.clip(
            min(1.0, cycles / 4.0)
            * max(0.0, top_r2)
            * (1.0 - min(1.0, noise_ratio / 0.55)),
            0.0,
            1.0,
        )
    )
    freq_reliable = bool(
        periodic_ok
        and cycles >= 1.8
        and top_r2 >= 0.72
        and harmonic_r2 is not None
        and harmonic_r2 >= 0.55
        and noise_ratio <= 0.35
        and high_freq_noise <= 0.05
    )
    freq_rel = reliability(
        freq_reliable,
        freq_conf,
        "" if freq_reliable else "no_reliable_periodic_fit",
        cycles=round(cycles, 3),
        sample_resolution_s=round(dt, 12),
    )
    period_rel = dict(freq_rel)
    period_rel["cycles"] = round(cycles, 3)
    if top_type == "noisy_unknown":
        mean_rel = reliability(False, 0.1, "waveform_unknown")
        period_rel = dict(freq_rel)
        rise_rel = reliability(False, 0.0, "waveform_unknown")
        fall_rel = reliability(False, 0.0, "waveform_unknown")
        duty_rel = reliability(False, 0.1, "waveform_unknown")
        amp_rel = mean_rel
        rms_rel = mean_rel
        rms_ac_rel = mean_rel
        offset_rel = reliability(
            known_zero,
            0.25 if known_zero else 0.0,
            "waveform_unknown" if known_zero else "ground_reference_required",
            auto_usable=False,
        )
        crest_rel = mean_rel
        thd_rel = reliability(False, 0.1, "waveform_unknown")
        overshoot_rel = reliability(False, 0.0, "waveform_unknown")
        vmax_rel = vmin_rel = vpp_rel = amp_rel
    else:
        clip_signal = clipping["signal_clipped"]
        clip_screen = clipping["screen_overflow"]
        if clip_screen:
            amp_reason = "screen_overflow_truncated_by_graticule"
            amp_reliable = False
            amp_auto = False
            amp_conf = 0.15
        elif clip_signal:
            amp_reason = "signal_clipped_flat_top_source_amplitude_not_recoverable"
            amp_reliable = False
            amp_auto = False
            amp_conf = 0.35
        elif noise_ratio > 0.25 or high_freq_noise > 0.003:
            amp_reason = "noise_masks_extrema"
            amp_reliable = False
            amp_auto = False
            amp_conf = 0.25
        else:
            amp_reason = ""
            amp_reliable = True
            amp_auto = True
            amp_conf = max(0.45, min(0.97, 1.0 - noise_ratio * 2.5))
        amp_rel = reliability(
            amp_reliable, amp_conf, amp_reason,
            auto_usable=amp_auto, clipping=clipping["kind"],
        )
        rms_reliable = (
            known_zero
            and periodic_ok
            and noise_ratio <= 0.35
            and high_freq_noise <= 0.003
        )
        rms_rel = reliability(
            rms_reliable,
            0.0 if not known_zero else max(0.3, min(0.96, 1.0 - noise_ratio * 2.0)),
            "ground_reference_required" if not known_zero else (
                "" if rms_reliable else "noisy_waveform_rms"
            ),
            auto_usable=bool(rms_reliable and not (clip_signal or clip_screen)),
            clipping=clipping["kind"],
        )
        rms_ac_reliable = (
            periodic_ok and noise_ratio <= 0.35 and high_freq_noise <= 0.003
        )
        rms_ac_rel = reliability(
            rms_ac_reliable,
            max(0.25, min(0.96, 1.0 - noise_ratio * 2.0)),
            "" if rms_ac_reliable else "noisy_waveform_rms",
            auto_usable=bool(rms_ac_reliable and not (clip_signal or clip_screen)),
            clipping=clipping["kind"],
        )
        offset_rel = reliability(
            known_zero,
            0.92 if known_zero else 0.0,
            ""
            if known_zero and high_freq_noise <= 0.003
            else (
                "ground_reference_required"
                if not known_zero
                else "noisy_trace_dc_mean"
            ),
            auto_usable=bool(known_zero and high_freq_noise <= 0.003),
        )
        duty_ok = bool(
            periodic_ok
            and values["_duty_found"]
            and values["period_samples"] >= 12.0
            and noise_ratio < 0.30
            and high_freq_noise <= 0.003
        )
        duty_rel = reliability(
            duty_ok,
            max(0.25, min(0.95, 1.0 - noise_ratio * 1.5))
            if values["_duty_found"]
            else 0.0,
            "" if duty_ok else (
                "no_threshold_crossings" if not values["_duty_found"] else "coarse_or_noisy_duty"
            ),
        )
        crest_rel = reliability(
            rms_ac_rel["reliable"]
            and values["vpp"] > 1e-12
            and periodic_ok
            and high_freq_noise <= 0.003,
            max(0.25, min(0.93, 1.0 - noise_ratio * 2.0)),
            ""
            if rms_ac_rel["reliable"]
            else "rms_ac_unreliable_noisy_trace",
        )
        overshoot_rel = values["_overshoot_rel"]
        thd_ok = bool(periodic_ok and freq_reliable and harmonic["thd"] is not None)
        thd_resolution_limited = bool(top_type in ("square", "pwm", "sawtooth"))
        thd_conf = max(0.2, min(0.9, (top_r2 - 0.5) * 1.5))
        if not thd_ok:
            thd_reason = "no_reliable_periodic_fit"
        elif thd_resolution_limited:
            thd_reason = "band_limited_discontinuous_waveform_high_harmonics_unresolved"
            thd_conf = min(thd_conf, 0.4)
        else:
            thd_reason = ""
        thd_rel = reliability(
            thd_ok,
            thd_conf,
            thd_reason,
            auto_usable=bool(thd_ok and not thd_resolution_limited),
            resolution_limited=thd_resolution_limited,
            harmonics=harmonics,
            band_limited=True,
        )
        amp_rel_keep = amp_rel
        vmax_rel = amp_rel_keep
        vmin_rel = amp_rel_keep
        vpp_rel = dict(amp_rel_keep)
        rise_rel["resolution_limited"] = bool(rise_rel.get("resolution_limited", False))
        rise_rel["auto_usable"] = bool(
            rise_rel.get("reliable") and not rise_rel.get("resolution_limited")
            and not (clip_screen)
        )
        fall_rel["auto_usable"] = bool(
            fall_rel.get("reliable") and not fall_rel.get("resolution_limited")
            and not (clip_screen)
        )
        if top_type in ("square", "pwm") and rise_rel.get("reliable"):
            # Even when an optical/display edge is wide enough to cross 10-90%, it is
            # not a trustworthy physical device rise time.
            rise_rel["auto_usable"] = False
            rise_rel["note"] = edge_reason
            fall_rel["auto_usable"] = False
            fall_rel["note"] = edge_reason

    period_none = None if top_type == "noisy_unknown" else period
    frequency_out = None if top_type == "noisy_unknown" else frequency
    rel = {
        "frequency": freq_rel,
        "period": period_rel,
        "vmax": vmax_rel,
        "vmin": vmin_rel,
        "vpp": vpp_rel,
        "rms": rms_rel,
        "rms_ac": rms_ac_rel,
        "dc_offset": offset_rel,
        "duty_cycle": duty_rel,
        "rise_time": rise_rel,
        "fall_time": fall_rel,
        "crest_factor": crest_rel,
        "overshoot": overshoot_rel,
        "thd_percent": thd_rel,
    }
    required = ["frequency", "period", "vmax", "vmin", "vpp", "rms", "dc_offset", "duty_cycle"]
    if not known_zero:
        required.remove("rms")
        required.remove("dc_offset")
    if top_type == "noisy_unknown":
        required = ["frequency", "period", "vpp", "rms"]
    eligible, blockers = auto_eligible(rel, required)
    if clipping["detected"]:
        eligible = False
        if "clipping_limits_source_measurement" not in blockers:
            blockers.append("clipping_limits_source_measurement")
    if top_type == "noisy_unknown" or ambiguous:
        eligible = False
        if top_type == "noisy_unknown" and "waveform_unknown" not in blockers:
            blockers.append("waveform_unknown")
        if ambiguous and "ambiguous_classification" not in blockers:
            blockers.append("ambiguous_classification")
    result = {
        "type": top_type,
        "type_confidence": confidence,
        "ambiguous": bool(ambiguous),
        "alternatives": alternatives,
        "equivalent_types": equivalent,
        "notes": notes,
        "features": {
            "frequency": frequency,
            "cycles_observed": round(cycles, 3),
            "period_samples": round(values["period_samples"], 2),
            "harmonic_r2": None if harmonic_r2 is None else round(harmonic_r2, 4),
            "fit_r2": round(float(top_r2), 4),
            "template_r2": round(float(top_r2), 4),
            "noise_ratio": round(float(noise_ratio), 4),
            "peak_to_median": round(float(peak_ratio), 2),
            "thd_percent": None if harmonic["thd"] is None else round(harmonic["thd"], 3),
            "harmonics": [
                round(float(a / max(harmonic["fundamental"], 1e-12)), 4)
                for a in harmonic["amplitudes"][1:11]
            ],
            "flat_top_fraction": round(float(flat_fraction), 4),
            "flat_both_fraction": round(float(flat_both), 4),
            "flat_upper_fraction": round(float(flat_upper), 4),
            "flat_lower_fraction": round(float(flat_lower), 4),
            "flat_top": bool(flat_top),
            "duty_from_template": round(float(best_duty), 4),
            "clip_fraction_estimate": None if clip_level is None else round(clip_level, 4),
            "candidate_scores": {
                key: round(float(value), 4) for key, value in scores.items() if value > -0.9
            },
            "selected_second_type": second_type,
            "selected_margin": round(float(margin), 4),
            "model_refined": model_refined,
            "sampling_resolution_s": round(dt, 12),
            "trace_noise_ratio": round(float(high_freq_noise), 5),
        },
        "clipping": clipping,
        "frequency": frequency_out,
        "period": period_none,
        "vmax": values["vmax"],
        "vmin": values["vmin"],
        "vpp": values["vpp"],
        "rms": values["rms"],
        "rms_ac": values["rms_ac"],
        "dc_offset": values["dc_offset"],
        "duty_cycle": values["duty_cycle"],
        "rise_time": values["rise_time"],
        "fall_time": values["fall_time"],
        "crest_factor": values["crest_factor"],
        "overshoot": values["overshoot"],
        "thd_percent": None if harmonic["thd"] is None else float(harmonic["thd"]),
        "reliability": rel,
        "auto_evaluation_eligible": bool(eligible),
        "auto_evaluation_blockers": blockers,
        "known_zero": bool(known_zero),
        "resolution": {
            "sample_count": len(t),
            "time_step_s": round(dt, 12),
            "pixel_volts": meta.get("pixel_volts"),
            "samples_per_period": round(float(values["period_samples"]), 2),
            "cycles_observed": round(float(cycles), 3),
            "sample_rate_note": (
                "Samples come from a photo/trace grid, not a calibrated scope ADC; "
                "rise/fall and high-order harmonics are resolution-limited."
            ),
        },
    }
    result = _finalize_extended_analysis(
        result,
        {
            "t": t,
            "y": y,
            "y_raw": y_raw,
            "dt": dt,
            "frequency": frequency,
            "harmonics": harmonics,
            "harmonic": harmonic,
            "low_harmonic": low_harmonic,
            "harmonic5_sse": harmonic5_sse,
            "harmonic_r2": harmonic_r2,
            "spectral": spectral,
            "cycles": cycles,
            "noise_ratio": noise_ratio,
            "high_freq_noise": high_freq_noise,
            "values": values,
            "known_zero": known_zero,
            "meta": meta,
            "flat_top": flat_top,
            "fits": {
                "sine": sine_fit,
                "triangle": triangle_fit,
                "asymmetric_triangle": asym_triangle_fit,
                "sawtooth": sawtooth_fit,
                "square": square_fit,
                "square_soft": square_soft_fit,
                "pwm": best_pwm,
                "pwm_duty": best_duty,
                "crossover": crossover_fit,
                "clip": best_clip,
                "half": half_fit,
                "full": full_fit,
            },
        },
    )
    return _apply_transient_metadata(result, t, y_raw, transient_info)


def analyze_scope_image(raw, options, screen=None):
    """Extract a trace from a scope image (including DC) and analyse it."""
    from .spice import bounded
    from .trace import _extract_centerline, _spike_guard
    from .vision import locate, perspective_strength

    options = dict(options or {})
    screen = screen or locate(raw)
    crop = options.get("crop")
    if crop:
        left, top, right, bottom = [bounded(i, 0, 100) / 100 for i in crop]
        h, w = screen.image.shape[:2]
        img = screen.image[
            int(top * h) : int(bottom * h), int(left * w) : int(right * w)
        ]
    elif screen.style == "split-spectrum":
        raise ValueError(
            "Split time/FFT display. Crop just the time trace and enter its division count."
        )
    else:
        img = screen.grid()
    h, w = img.shape[:2]
    if min(h, w) < 50:
        raise ValueError("Select a larger grid.")
    dy = bounded(options.get("divy", screen.divisions[1]), 2, 24)
    dx = bounded(options.get("divx", screen.divisions[0]), 2, 24)
    channel = options.get("channel", "yellow")
    line, coverage, diagnostics = _extract_centerline(
        img, channel, "grid" if crop else screen.style, min_span_ratio=0.0
    )
    if not crop and screen.style != "grid":
        line = _spike_guard(line, h)
    if not options.get("vdiv") or not options.get("sdiv"):
        raise ValueError("Check volts/div and seconds/div before extracting.")
    zero = bounded(options.get("zero", 50), 0, 100) / 100
    vdiv = bounded(options["vdiv"], 1e-9, 1e5)
    sdiv = bounded(options["sdiv"], 1e-12, 100)
    pixel_volts = vdiv * dy / (h - 1)
    y = (zero - line / (h - 1)) * dy * vdiv
    t = np.arange(w) / (w - 1) * dx * sdiv
    screen_clipped = bool(
        np.mean(line <= 1.5) > 0.01 or np.mean(line >= h - 2.5) > 0.01
    )
    result = analyze_waveform(
        t,
        y,
        known_zero=("zero" in options),
        meta={
            "pixel_volts": pixel_volts,
            "screen_clipped": screen_clipped,
            "source_width": w,
            "source_height": h,
            "style": screen.style,
            "channel": channel,
            "perspective": perspective_strength(screen.corners),
        },
    )
    gap_frequency = result.get("frequency") or result.get("features", {}).get(
        "frequency"
    )
    if (
        result["type"] not in ("dc", "noisy_unknown")
        and gap_frequency
        and float(gap_frequency) > 0
    ):
        duration = float(t[-1] - t[0])
        gap_cycles = diagnostics["max_gap_fraction"] * float(gap_frequency) * duration
        if gap_cycles > 0.45:
            raise ValueError(
                "A long section of the trace is missing or obscured. Avoid interpolation "
                "across the gap; keep the full waveform visible or retake the capture."
            )
        result["extraction_gap_cycles"] = round(float(gap_cycles), 3)
        if gap_cycles > 0.10:
            result["ambiguous"] = True
            result["type_confidence"] = round(
                min(float(result.get("type_confidence", 0.0)), 0.64), 3
            )
            if isinstance(result.get("auto_evaluation_policy"), dict):
                result["auto_evaluation_policy"]["classification_ambiguous"] = True
            affected = (
                "frequency",
                "period",
                "frequency_drift",
                "frequency_range",
                "vmax",
                "vmin",
                "vpp",
                "rms",
                "rms_ac",
                "dc_offset",
                "duty_cycle",
                "crest_factor",
                "overshoot",
                "thd_percent",
                "thd_plus_n_percent",
            )
            for key in affected:
                entry = result.get("reliability", {}).get(key)
                if not entry:
                    continue
                if not entry.get("reliable", False) and not entry.get("auto_usable", False):
                    continue
                updated = dict(entry)
                updated["reliable"] = False
                updated["auto_usable"] = False
                updated["reason"] = "partial_trace_gap_interpolated"
                updated["confidence"] = round(
                    min(float(updated.get("confidence", 0.0)), 0.35), 3
                )
                result["reliability"][key] = updated
            result["auto_evaluation_eligible"] = False
            blockers = list(result.get("auto_evaluation_blockers", []))
            if "partial_trace_gap" not in blockers:
                blockers.append("partial_trace_gap")
            result["auto_evaluation_blockers"] = blockers
    result["extraction"] = {
        "coverage": round(float(coverage), 3),
        "max_gap_fraction": round(float(diagnostics["max_gap_fraction"]), 4),
        "style": screen.style,
        "channel": channel,
        "divx": dx,
        "divy": dy,
        "zero": round(100.0 * zero, 2),
        "perspective": perspective_strength(screen.corners),
        "pixel_volts": round(float(pixel_volts), 8),
        "pixel_time_s": round(float(dx * sdiv / max(w - 1, 1)), 12),
    }
    return result

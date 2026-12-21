"""General waveform recognition and scope-style measurements.

The functions here operate on extracted time/voltage samples. They never assume that
the samples came from a real scope ADC: every measurement carries a resolution and
reliability note so callers can decide whether automatic evaluation is appropriate.
"""

import math

import numpy as np
from scipy.ndimage import median_filter
from scipy.optimize import minimize_scalar

from .measurement_quality import (
    auto_eligible,
    clipping_assessment,
    not_applicable,
    reliability,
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
    if pixel_volts and robust_span <= max(10.0 * float(pixel_volts), 1e-12):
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


def _duty_cycle(t, y, frequency, vmin, vmax):
    if not frequency or frequency <= 0:
        return None, False
    span = vmax - vmin
    if span <= 1e-15:
        return None, False
    threshold = vmin + 0.5 * span
    rising = _crossing_times(t, y, threshold, True)
    falling = _crossing_times(t, y, threshold, False)
    if not rising or not falling:
        fraction = float(np.mean(y > threshold))
        if fraction <= 0.0 or fraction >= 1.0:
            return None, False
        return fraction, True
    period = 1.0 / frequency
    durations = []
    for r in rising:
        later = [f for f in falling if 0.0 < f - r <= 0.98 * period]
        if later:
            durations.append(min(later) - r)
    if not durations:
        return None, False
    duty = float(np.mean(durations) / period)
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
    edge_y = y
    if noise_ratio > 0.02:
        win = max(3, int(round(0.015 * sample_count)) | 1)
        win = min(win, 15)
        if win > 3:
            edge_y = median_filter(y, size=win, mode="nearest")
    low = vmin + 0.1 * span
    high = vmin + 0.9 * span
    events = []
    for level, name in ((low, "low"), (high, "high")):
        for direction, rising in (("rise", True), ("fall", False)):
            for tc in _crossing_times(t, edge_y, level, rising):
                events.append((tc, level, name, direction))
    events.sort(key=lambda item: item[0])
    rising_10 = [e[0] for e in events if e[2] == "low" and e[3] == "rise"]
    rising_90 = [e[0] for e in events if e[2] == "high" and e[3] == "rise"]
    falling_90 = [e[0] for e in events if e[2] == "high" and e[3] == "fall"]
    falling_10 = [e[0] for e in events if e[2] == "low" and e[3] == "fall"]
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
    values = _derive_measurements(t, y, None, "dc", known_zero, 0.0)
    vpp = values["vpp"]
    pixel_volts = meta.get("pixel_volts")
    limit = 2.5 * float(pixel_volts) if pixel_volts else 1e-9
    noisy = bool(vpp > limit)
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
            known_zero,
            0.95 if known_zero else 0.0,
            "" if known_zero else "ground_reference_required",
        ),
        "crest_factor": not_applicable("dc_has_no_ac_amplitude"),
        "overshoot": not_applicable("dc_has_no_edges"),
        "thd_percent": not_applicable("dc_has_no_period"),
    }
    required = ["vmax", "vmin", "vpp", "rms", "dc_offset"]
    eligible, missing = auto_eligible(rel, required)
    return {
        "type": "dc",
        "type_confidence": 0.97 if not noisy else 0.7,
        "ambiguous": False,
        "alternatives": [],
        "equivalent_types": [],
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
        "thd_percent": None,
        "reliability": rel,
        "auto_evaluation_eligible": bool(eligible),
        "auto_evaluation_blockers": missing,
        "known_zero": bool(known_zero),
        "resolution": {
            "sample_count": len(t),
            "time_step_s": float(np.median(np.diff(t))),
            "pixel_volts": meta.get("pixel_volts"),
            "samples_per_period": None,
        },
    }


def analyze_waveform(t, y, *, known_zero=True, meta=None):
    """Classify a waveform and return scope measurements with per-measurement reliability."""
    meta = dict(meta or {})
    t, y, dt = _uniformize(t, y)
    duration = float(t[-1] - t[0])
    if _check_dc(y, meta):
        return _dc_result(t, y, known_zero, meta)

    y = y.astype(float)
    mean_y = float(np.mean(y))
    yc = y - mean_y
    variance = float(np.mean(yc * yc))
    if variance <= 1e-24:
        return _dc_result(t, y, known_zero, meta)

    window = np.hanning(len(y))
    spectrum = np.abs(np.fft.rfft(yc * window))
    if len(spectrum) < 4:
        return _dc_result(t, y, known_zero, meta)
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
    cycles = frequency * duration
    total_std = float(np.std(y))
    noise_ratio = harmonic["noise_rms"] / max(total_std, 1e-15)
    harmonic_r2 = None
    if total_std > 1e-15:
        harmonic_r2 = 1.0 - float(np.var(harmonic["residual"])) / (total_std * total_std)
        harmonic_r2 = float(np.clip(harmonic_r2, 0.0, 1.0))
    theta = TWO_PI * frequency * (t - t[0]) + harmonic["phase"]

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
    for edge in (0.02, 0.04, 0.06, 0.08, 0.12, 0.16):
        soft_fit = _fit_template(
            y, theta, "square_soft", edge, 0.0, _template_phase("square_soft", edge)
        )
        if soft_fit and (square_soft_fit is None or soft_fit["r2"] > square_soft_fit["r2"]):
            square_soft_fit = soft_fit
    if square_soft_fit and (square_fit is None or square_soft_fit["r2"] > square_fit["r2"]):
        square_fit = square_soft_fit
    half_fit = _fit_template(
        y, theta, "half_wave_rectified", None, 0.0, _template_phase("half_wave_rectified")
    )
    full_fit = _fit_template(
        y, theta, "full_wave_rectified", None, 0.0, _template_phase("full_wave_rectified")
    )
    best_pwm = None
    for duty in np.arange(0.10, 0.901, 0.025):
        fit = _fit_template(
            y, theta, "pwm", float(duty), 0.0, _template_phase("pwm", float(duty))
        )
        if fit and (best_pwm is None or fit["r2"] > best_pwm["r2"]):
            best_pwm = fit
    best_clip = None
    clip_levels = [0.40, 0.45, 0.50, 0.55, 0.60, 0.65]
    clip_levels += [0.70, 0.75, 0.80, 0.85, 0.90, 0.92, 0.94, 0.96]
    for level in clip_levels:
        fit = _fit_template(
            y, theta, "clipped_sine", level, 0.0, _template_phase("clipped_sine", level)
        )
        if fit and (best_clip is None or fit["r2"] > best_clip["r2"]):
            best_clip = fit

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
            scores["clipped_sine"] = clip_r2 if clip_r2 - scores["sine"] > 0.002 else -1.0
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
        and scores.get("pwm", -1.0) >= top_r2 - 0.04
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
    if top_r2 < 0.72 or peak_ratio < 6.0 or (noise_ratio > 0.60 and top_r2 < 0.88):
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
            if value is not None and value < 0.05 * period_time:
                values["rise_time" if prefix == "_rise" else "fall_time"] = None
                values[prefix] = (None, False, True, samples)
    model_refined = []
    # Rasterized sharp extrema (triangle peaks, clipped sine plateaus) are slightly
    # shaved by stroke thickness. Use the high-R2 fitted template to refine displayed
    # extrema/RMS without inventing rise/fall timing beyond sample resolution.
    if top_type == "triangle" and triangle_fit and triangle_fit["r2"] >= 0.92:
        scale = float(triangle_fit["scale"])
        offset = float(triangle_fit["offset"])
        lo, hi = (-1.0, 1.0) if scale >= 0 else (1.0, -1.0)
        vmax_m = offset + scale * hi
        vmin_m = offset + scale * lo
        rms_ac_m = abs(scale) / math.sqrt(3.0)
        values["vmax"], values["vmin"] = vmax_m, vmin_m
        values["vpp"] = abs(scale) * 2.0
        values["rms_ac"] = rms_ac_m
        if known_zero:
            values["rms"] = math.hypot(mean_y, rms_ac_m)
        if rms_ac_m > 1e-15:
            peak_dev = max(abs(vmax_m - mean_y), abs(vmin_m - mean_y))
            values["crest_factor"] = peak_dev / rms_ac_m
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
        if known_zero:
            values["rms"] = math.hypot(mean_y, rms_ac_m)
        if rms_ac_m > 1e-15:
            peak_dev = max(abs(vmax_m - mean_y), abs(vmin_m - mean_y))
            values["crest_factor"] = peak_dev / rms_ac_m
        model_refined.append("sawtooth_robust_template")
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
        vmax_m = offset + scale * hi
        vmin_m = offset + scale * lo
        rms_ac_m = abs(scale) * math.sqrt(variance)
        values["vmax"], values["vmin"] = vmax_m, vmin_m
        values["vpp"] = abs(scale)
        values["rms_ac"] = rms_ac_m
        if known_zero:
            values["rms"] = math.hypot(mean_y, rms_ac_m)
        if rms_ac_m > 1e-15:
            peak_dev = max(abs(vmax_m - mean_y), abs(vmin_m - mean_y))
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
        if known_zero:
            values["rms"] = math.hypot(mean_y, rms_ac_m)
        if rms_ac_m > 1e-15:
            peak_dev = max(abs(vmax_m - mean_y), abs(vmin_m - mean_y))
            values["crest_factor"] = peak_dev / rms_ac_m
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
            "" if known_zero else "ground_reference_required",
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
        elif noise_ratio > 0.25:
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
        rms_reliable = known_zero and periodic_ok and noise_ratio <= 0.35
        rms_rel = reliability(
            rms_reliable,
            0.0 if not known_zero else max(0.3, min(0.96, 1.0 - noise_ratio * 2.0)),
            "ground_reference_required" if not known_zero else (
                "" if rms_reliable else "noisy_waveform_rms"
            ),
            auto_usable=bool(rms_reliable and not (clip_signal or clip_screen)),
            clipping=clipping["kind"],
        )
        rms_ac_reliable = periodic_ok and noise_ratio <= 0.35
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
            "" if known_zero else "ground_reference_required",
        )
        duty_ok = bool(
            periodic_ok
            and values["_duty_found"]
            and values["period_samples"] >= 12.0
            and noise_ratio < 0.30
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
            rms_ac_rel["reliable"] and values["vpp"] > 1e-12 and periodic_ok,
            max(0.25, min(0.93, 1.0 - noise_ratio * 2.0)),
            "" if rms_ac_rel["reliable"] else "rms_ac_unreliable",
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
    return {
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
    if result["type"] not in ("dc", "noisy_unknown") and result.get("frequency"):
        duration = float(t[-1] - t[0])
        gap_cycles = diagnostics["max_gap_fraction"] * result["frequency"] * duration
        if gap_cycles > 0.45:
            raise ValueError(
                "A long section of the trace is missing or obscured. Avoid interpolation "
                "across the gap; keep the full waveform visible or retake the capture."
            )
        result["extraction_gap_cycles"] = round(float(gap_cycles), 3)
        if gap_cycles > 0.10:
            affected = (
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

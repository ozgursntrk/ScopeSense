"""Transient, impulse, modulation, damping, RC and timing measurements."""

import math

import numpy as np
from scipy.ndimage import median_filter
from scipy.optimize import least_squares, minimize, minimize_scalar
from scipy.signal import find_peaks, hilbert, savgol_filter


def _uniform(t, y):
    t = np.asarray(t, dtype=float)
    y = np.asarray(y, dtype=float)
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.0
    if len(t) > 4096 or (len(t) > 2 and np.max(np.abs(np.diff(t) - dt)) > 1e-4 * abs(dt)):
        count = min(len(t), 4096)
        tu = np.linspace(t[0], t[-1], count)
        yu = np.interp(tu, t, y)
        return tu, yu, float((tu[-1] - tu[0]) / max(count - 1, 1))
    return t, y, dt


def _smooth_series(y, window):
    """Light Savitzky-Golay smoothing that preserves waveform extrema."""
    y = np.asarray(y, dtype=float)
    n = len(y)
    if n < 5:
        return y.copy()
    window = max(3, int(round(float(window))) | 1)
    if window > n:
        window = (n - 1) | 1
    if window < 5:
        return y.copy()
    return savgol_filter(y, window, min(3, window - 1), mode="interp")


def _block_medians(y, blocks=16):
    y = np.asarray(y, dtype=float)
    n = len(y)
    if n < 4:
        return np.array([], dtype=float)
    count = min(int(blocks), max(3, n // 4))
    edges = np.linspace(0, n, count + 1, dtype=int)
    values = [float(np.median(y[a:b])) for a, b in zip(edges[:-1], edges[1:]) if b > a]
    return np.asarray(values, dtype=float)


def trend_monotonic_fraction(y):
    """Noise-tolerant monotonic tendency using block medians."""
    medians = _block_medians(y, 16)
    if len(medians) < 2:
        return 0.0
    diffs = np.diff(medians)
    return float(max(np.mean(diffs >= 0.0), np.mean(diffs <= 0.0)))


def robust_level_crossings(t, y, level, period):
    """Noise-clustered threshold crossings with local linear interpolation."""
    t = np.asarray(t, dtype=float)
    y = np.asarray(y, dtype=float)
    n = len(t)
    if n < 3:
        return []
    dt = float(np.median(np.diff(t)))
    d = y - float(level)
    events = []
    up_idx = np.flatnonzero((d[:-1] <= 0.0) & (d[1:] > 0.0))
    down_idx = np.flatnonzero((d[:-1] >= 0.0) & (d[1:] < 0.0))
    for idx, direction in ((up_idx, 1), (down_idx, -1)):
        for i in idx:
            denom = d[i + 1] - d[i]
            fraction = (
                -d[i] / denom if abs(denom) > 1e-18 else 0.0
            )
            fraction = float(np.clip(fraction, 0.0, 1.0))
            events.append(
                (
                    float(t[i] + fraction * (t[i + 1] - t[i])),
                    direction,
                )
            )
    if not events:
        return []
    events.sort(key=lambda item: item[0])
    gap = max(0.5 * dt, min(6.0 * dt, 0.06 * max(float(period), dt)))
    clusters = []
    current = [events[0]]
    for event in events[1:]:
        if event[0] - current[-1][0] <= gap:
            current.append(event)
        else:
            clusters.append(current)
            current = [event]
    clusters.append(current)
    out = []
    for group in clusters:
        times = np.asarray([item[0] for item in group], dtype=float)
        center = float(np.median(times))
        span = float(np.max(times) - np.min(times))
        tc = center
        resolved_direction = int(group[0][1])
        if len(group) == 1:
            # A clean crossing is already linearly interpolated; a line fit
            # across neighbouring samples biases crossings near extrema.
            out.append({"time": tc, "direction": resolved_direction})
            continue
        half = max(0.6 * gap, 0.5 * span + 1.5 * dt, 2.0 * dt)
        mask = (t >= center - half) & (t <= center + half)
        if int(np.sum(mask)) >= 3:
            try:
                slope, intercept = np.polyfit(t[mask], y[mask], 1)
                if np.isfinite(slope) and abs(slope) > 1e-15:
                    candidate = float((float(level) - intercept) / slope)
                    if abs(candidate - center) <= half:
                        tc = candidate
                        resolved_direction = 1 if slope > 0 else -1
                    else:
                        resolved_direction = 1 if slope > 0 else -1
                else:
                    resolved_direction = int(np.sign(group[-1][1]))
            except (ValueError, np.linalg.LinAlgError):
                resolved_direction = int(group[0][1])
        else:
            resolved_direction = 1 if group[-1][1] > 0 else -1
        out.append({"time": tc, "direction": resolved_direction})
    cleaned = []
    for item in out:
        if (
            cleaned
            and item["direction"] == cleaned[-1]["direction"]
            and item["time"] - cleaned[-1]["time"] < 2.0 * gap
        ):
            cleaned[-1]["time"] = 0.5 * (cleaned[-1]["time"] + item["time"])
        else:
            cleaned.append(dict(item))
    return cleaned


def _rising_crossing_times(t, signal, level=0.0):
    d = np.asarray(signal, dtype=float) - float(level)
    idx = np.flatnonzero((d[:-1] <= 0.0) & (d[1:] > 0.0))
    times = []
    for i in idx:
        denom = d[i + 1] - d[i]
        fraction = -d[i] / denom if abs(denom) > 1e-18 else 0.0
        times.append(float(t[i] + np.clip(fraction, 0.0, 1.0) * (t[i + 1] - t[i])))
    return np.asarray(times, dtype=float)


def detect_impulses(t, y, *, max_support=2):
    """Detect isolated outlier clusters without silently deleting physical pulses."""
    t = np.asarray(t, dtype=float)
    y = np.asarray(y, dtype=float)
    n = len(y)
    if n < 9:
        return {
            "detected": False,
            "kind": "none",
            "indices": [],
            "times": [],
            "amplitudes": [],
            "support_samples": 0,
            "max_deviation": 0.0,
            "robust_vpp": float(np.ptp(y)) if n else 0.0,
            "robust_vmax": float(np.max(y)) if n else 0.0,
            "robust_vmin": float(np.min(y)) if n else 0.0,
            "clean_y": y.copy(),
            "periodic_suspects": False,
            "ambiguous_artifact_vs_physical": False,
        }
    window = min(7, n if n % 2 == 1 else n - 1)
    med = median_filter(y, size=max(3, window), mode="nearest")
    residual = y - med
    mad = float(np.median(np.abs(residual - np.median(residual)))) * 1.4826
    med_span = float(np.percentile(med, 99.0) - np.percentile(med, 1.0))
    residual_threshold = max(3.0 * mad, 0.20 * med_span, 1e-12)
    threshold = max(8.0 * mad, 0.35 * med_span, 1e-12)
    curvature = np.zeros(n, dtype=float)
    if n >= 3:
        curvature[1:-1] = y[1:-1] - 0.5 * (y[:-2] + y[2:])
    interior = curvature[1:-1] if n > 2 else curvature
    if len(interior) >= 5:
        curv_med = float(np.median(interior))
        curv_mad = float(np.median(np.abs(interior - curv_med))) * 1.4826
        threshold = max(8.0 * curv_mad, 0.35 * med_span, 1e-12)
    candidates = []
    for i in range(1, n - 1):
        dev_i = float(curvature[i])
        left_dev = float(curvature[i - 1]) if i - 1 >= 1 else 0.0
        right_dev = float(curvature[i + 1]) if i + 1 <= n - 2 else 0.0
        others = [value for value in (left_dev, right_dev) if abs(value) > 1e-15]
        neighbour_step = abs(float(y[i + 1]) - float(y[i - 1]))
        isolated_peak = bool(
            others
            and abs(dev_i) > 1.25 * max(abs(value) for value in others)
            and all(value * dev_i < 0.0 for value in others)
            and neighbour_step < 0.75 * abs(dev_i)
            and (
                len(others) < 2
                or min(abs(value) for value in others) >= 0.25 * abs(dev_i)
            )
        )
        if (
            abs(residual[i]) > residual_threshold
            and abs(dev_i) > threshold
            and isolated_peak
        ):
            candidates.append(i)
    # A one-sample pulse that repeats with the same sign/amplitude is a
    # sampled narrow pulse train (e.g. high-duty PWM), not an isolated glitch.
    positions = np.arange(n)
    filtered_candidates = []
    sibling_pulse = False
    for index in candidates:
        r_i = float(residual[index])
        if abs(r_i) > 1e-15:
            far = np.abs(positions - index) > 3
            siblings = (
                far
                & (residual * r_i > 0.0)
                & (np.abs(residual) >= 0.65 * abs(r_i))
                & (np.abs(residual) <= 1.5 * abs(r_i))
            )
            if int(np.sum(siblings)) >= 2:
                sibling_pulse = True
                continue
        filtered_candidates.append(index)
    candidates = filtered_candidates
    clusters = []
    for index in candidates:
        if clusters and index <= clusters[-1][-1] + 1:
            clusters[-1].append(index)
        else:
            clusters.append([index])
    periodic_suspects = bool(sibling_pulse)
    if len(clusters) >= 3:
        centres = [sum(cluster) / len(cluster) for cluster in clusters]
        spacing = np.diff(centres)
        if len(spacing) >= 2 and np.std(spacing) <= 0.12 * np.mean(spacing):
            periodic_suspects = True
    usable = [
        cluster
        for cluster in clusters
        if len(cluster) <= max_support and len(clusters) < 3
    ]
    cleaned = y.copy()
    indices, times, amplitudes = [], [], []
    for cluster in usable:
        for i in cluster:
            indices.append(int(i))
            times.append(float(t[i]))
            amplitudes.append(float(y[i] - med[i]))
        left, right = cluster[0] - 1, cluster[-1] + 1
        edge_values = np.linspace(y[left], y[right], len(cluster) + 2)[1:-1]
        cleaned[cluster] = edge_values
    # Robust Vpp removes the detected impulses without smoothing waveform peaks.
    robust_source = cleaned if indices else y
    if len(robust_source) >= 7:
        smooth_source = _smooth_series(robust_source, 7)
        robust_vmin = float(np.percentile(smooth_source, 0.5))
        robust_vmax = float(np.percentile(smooth_source, 99.5))
    elif len(robust_source) >= 20:
        robust_vmin = float(np.percentile(robust_source, 0.5))
        robust_vmax = float(np.percentile(robust_source, 99.5))
    else:
        robust_vmin = float(np.min(robust_source))
        robust_vmax = float(np.max(robust_source))
    detected = bool(indices)
    kind = "impulse" if detected else ("periodic_narrow_pulses" if periodic_suspects else "none")
    if detected:
        support = max(
            len(cluster) for cluster in usable
        ) if usable else 0
    else:
        support = 0
    return {
        "detected": detected,
        "kind": kind,
        "indices": indices,
        "times": times,
        "amplitudes": amplitudes,
        "support_samples": int(support),
        "max_deviation": float(max((abs(a) for a in amplitudes), default=0.0)),
        "robust_vpp": float(robust_vmax - robust_vmin),
        "robust_vmax": robust_vmax,
        "robust_vmin": robust_vmin,
        "raw_vpp": float(np.ptp(y)),
        "clean_y": cleaned,
        "periodic_suspects": bool(periodic_suspects),
        "ambiguous_artifact_vs_physical": bool(detected),
        "physical_transient_possible": bool(detected),
        "threshold": float(threshold),
    }


def analytic_features(t, y):
    """Envelope and instantaneous-frequency features from the analytic signal."""
    t, y, dt = _uniform(t, y)
    n = len(y)
    if n < 32 or float(np.std(y)) <= 1e-15:
        return {
            "envelope_mean": 0.0,
            "envelope_modulation": 0.0,
            "inst_freq_median": None,
            "inst_freq_iqr": 0.0,
            "inst_freq_range": 0.0,
            "inst_freq_slope": 0.0,
            "inst_freq_linear_r2": 0.0,
            "inst_freq_mod_frequency": None,
            "inst_freq_mod_ratio": 0.0,
            "inst_freq_full_mean": None,
            "inst_freq_full_median": None,
            "envelope_std_rel": 0.0,
        }
    yc = y - float(np.mean(y))
    analytic = hilbert(yc)
    envelope = np.abs(analytic)
    phase = np.unwrap(np.angle(analytic))
    inst_freq = np.gradient(phase, t) / (2.0 * math.pi)
    trim = max(2, n // 16)
    env = envelope[trim : n - trim] if n > 2 * trim + 4 else envelope
    freq = inst_freq[trim : n - trim] if n > 2 * trim + 4 else inst_freq
    freq = freq[np.isfinite(freq)]
    tt = t[trim : n - trim] if n > 2 * trim + 4 else t
    env_mean = float(np.mean(env))
    env_std_rel = float(np.std(env) / max(env_mean, 1e-15))
    env_modulation = float(
        (np.percentile(env, 98) - np.percentile(env, 2))
        / max(np.percentile(env, 98) + np.percentile(env, 2), 1e-15)
    )
    if len(freq) < 4:
        return {
            "envelope_mean": env_mean,
            "envelope_modulation": env_modulation,
            "inst_freq_median": None,
            "inst_freq_iqr": 0.0,
            "inst_freq_range": 0.0,
            "inst_freq_slope": 0.0,
            "inst_freq_linear_r2": 0.0,
            "inst_freq_mod_frequency": None,
            "inst_freq_mod_ratio": 0.0,
            "inst_freq_full_mean": None,
            "inst_freq_full_median": None,
            "envelope_std_rel": env_std_rel,
        }
    f_med = float(np.median(freq))
    q1, q3 = np.percentile(freq, [25, 75])
    if len(tt) == len(freq):
        tt_use = tt
    else:
        tt_use = np.linspace(t[0], t[-1], len(freq))
        freq = np.interp(tt_use, tt, freq)
    x = tt_use - tt_use.mean()
    slope, intercept = np.polyfit(x, freq, 1)
    pred = slope * x + intercept
    ss_res = float(np.sum((freq - pred) ** 2))
    ss_tot = float(np.sum((freq - freq.mean()) ** 2))
    lin_r2 = 1.0 - ss_res / max(ss_tot, 1e-18)
    mod_freq = None
    if len(freq) >= 16 and dt > 0:
        detrended_freq = freq - float(np.mean(freq))
        freq_win = np.hanning(len(detrended_freq))
        freq_spec = np.abs(np.fft.rfft(detrended_freq * freq_win))
        freq_axis = np.fft.rfftfreq(len(detrended_freq), dt)
        if len(freq_spec) > 2:
            idx = int(np.argmax(freq_spec[1:]) + 1)
            if 0 < idx < len(freq_spec) - 1 and freq_spec[idx] > max(
                float(np.median(freq_spec[1:])) * 5.0, 1e-15
            ):
                left, centre, right = (
                    freq_spec[idx - 1],
                    freq_spec[idx],
                    freq_spec[idx + 1],
                )
                denom = float(left - 2.0 * centre + right)
                delta = 0.0 if abs(denom) <= 1e-18 else 0.5 * float(left - right) / denom
                dfreq = float(freq_axis[1] - freq_axis[0])
                mod_freq = float(freq_axis[idx] + np.clip(delta, -0.5, 0.5) * dfreq)
    mod_ratio = (
        float((np.percentile(freq, 95) - np.percentile(freq, 5)) / max(abs(f_med), 1e-15))
        if f_med
        else 0.0
    )
    return {
        "envelope_mean": env_mean,
        "envelope_modulation": env_modulation,
        "envelope_std_rel": env_std_rel,
        "inst_freq_median": f_med,
        "inst_freq_iqr": float(q3 - q1),
        "inst_freq_range": float(np.percentile(freq, 98) - np.percentile(freq, 2)),
        "inst_freq_slope": float(slope),
        "inst_freq_linear_r2": float(max(0.0, min(1.0, lin_r2))),
        "inst_freq_start": float(np.percentile(freq, 5)),
        "inst_freq_end": float(np.percentile(freq, 95)),
        "inst_freq_mod_frequency": mod_freq,
        "inst_freq_mod_ratio": mod_ratio,
        "inst_freq_full_mean": float(np.mean(inst_freq)),
        "inst_freq_full_median": float(np.median(inst_freq)),
    }


def fit_exponential(t, y):
    """Fit y = final + (initial-final)*exp(-(t-t0)/tau) and score the fit."""
    t, y, _ = _uniform(t, y)
    t0 = float(t[0])
    tt = t - t0
    duration = max(float(tt[-1]), 1e-12)
    if len(y) < 12 or float(np.ptp(y)) <= 1e-15:
        return {"applicable": False, "reason": "flat_or_short"}
    initial_guess = float(np.mean(y[: max(3, len(y) // 40)]))
    final_guess = float(np.mean(y[-max(3, len(y) // 20) :]))
    span = float(np.ptp(y))
    if abs(final_guess - initial_guess) < 0.05 * span:
        return {"applicable": False, "reason": "no_monotonic_step"}
    direction = 1.0 if final_guess > initial_guess else -1.0

    def model(params, x):
        final, initial, log_tau = params
        tau = math.exp(log_tau)
        return final + (initial - final) * np.exp(-x / tau)

    def residual(params):
        return model(params, tt) - y

    tau0 = duration / 4.0
    x0 = np.array([final_guess, initial_guess, math.log(max(tau0, 1e-12))])
    lower = [min(initial_guess, final_guess) - 3 * span, min(initial_guess, final_guess) - 3 * span, math.log(max(duration * 1e-4, 1e-15))]
    upper = [max(initial_guess, final_guess) + 3 * span, max(initial_guess, final_guess) + 3 * span, math.log(max(duration * 100.0, 1e-12))]
    try:
        fit = least_squares(residual, x0, bounds=(lower, upper), max_nfev=320)
        final, initial, log_tau = [float(v) for v in fit.x]
        tau = math.exp(log_tau)
        pred = model(fit.x, tt)
        ss_res = float(np.sum((pred - y) ** 2))
        ss_tot = float(np.sum((y - y.mean()) ** 2))
        r2 = 1.0 - ss_res / max(ss_tot, 1e-24)
        final_residual = float(np.mean((y - pred) ** 2))
        medians = _block_medians(y, 16)
        if len(medians) >= 2:
            block_diffs = np.diff(medians) * direction
            monotonic_fraction = float(np.mean(block_diffs >= 0.0))
        else:
            monotonic_fraction = float(np.mean(np.sign(np.diff(y)) == direction))
        return {
            "applicable": bool(r2 >= 0.93 and monotonic_fraction >= 0.80 and tau > 0),
            "tau": float(tau),
            "initial": initial,
            "final": final,
            "r2": float(max(0.0, min(1.0, r2))),
            "final_residual": final_residual,
            "monotonic_fraction": monotonic_fraction,
            "direction": "charging" if final > initial else "discharging",
        }
    except Exception:
        return {"applicable": False, "reason": "fit_failed"}


def settle_time(t, y, *, final_value, step_amplitude, tolerance_ratio=0.02):
    """Time after which the waveform stays within tolerance of the final value."""
    t = np.asarray(t, dtype=float)
    y = np.asarray(y, dtype=float)
    if len(t) < 4 or abs(step_amplitude) <= 1e-15:
        return None, "not_applicable"
    tol = abs(step_amplitude) * tolerance_ratio
    outside = np.flatnonzero(np.abs(y - final_value) > tol)
    if len(outside) == 0:
        return 0.0, "settled_from_start"
    if outside[-1] >= len(t) - 1:
        return None, "capture_too_short"
    return float(t[outside[-1] + 1] - t[0]), "within_capture"


def fit_damped(t, y, rough_frequency=None):
    """Fit offset + exp(-alpha*t)*oscillation by variable projection."""
    t, y, dt = _uniform(t, y)
    n = len(y)
    yc = y - float(np.mean(y))
    if n < 24 or float(np.std(yc)) <= 1e-15 or dt <= 0:
        return {"applicable": False, "reason": "too_short_or_flat"}
    duration = float(t[-1] - t[0])
    if duration <= 0:
        return {"applicable": False, "reason": "zero_duration"}
    if rough_frequency is None or not np.isfinite(rough_frequency) or rough_frequency <= 0:
        spec = np.abs(np.fft.rfft(yc * np.hanning(n)))
        if len(spec) < 4 or float(np.max(spec[1:-1])) <= 1e-15:
            return {"applicable": False, "reason": "no_spectral_peak"}
        idx = int(np.argmax(spec[1:-1]) + 1)
        rough_frequency = float(idx / (n * dt))
    rough_frequency = float(rough_frequency)
    spp = 1.0 / max(rough_frequency * dt, 1e-9)

    y_smooth = _smooth_series(yc, max(3, int(round(spp / 5.0)) | 1))
    prominence = max(float(np.std(y_smooth)) * 0.03, 1e-12)
    distance = max(1, int(round(spp * 0.6)))
    peaks, _ = find_peaks(y_smooth, prominence=prominence, distance=distance)
    if len(peaks) >= 3:
        tail_level = float(np.median(y_smooth[-max(2, n // 20) :]))
        peak_values = y_smooth[peaks] - tail_level
    else:
        peaks, _ = find_peaks(-y_smooth, prominence=prominence, distance=distance)
        if len(peaks) >= 3:
            tail_level = float(np.median(y_smooth[-max(2, n // 20) :]))
            peak_values = -(y_smooth[peaks] - tail_level)
        else:
            return {"applicable": False, "reason": "too_few_rings"}
    peak_mask = np.abs(peak_values) > 1e-15
    if int(np.sum(peak_mask)) < 3:
        return {"applicable": False, "reason": "too_few_usable_rings"}
    peak_times = t[peaks][peak_mask] - t[0]
    peak_abs = np.abs(peak_values[peak_mask])
    log_peaks = np.log(peak_abs)
    env_slope, env_intercept = np.polyfit(peak_times, log_peaks, 1)
    env_pred = env_slope * peak_times + env_intercept
    env_ss_tot = float(np.sum((log_peaks - np.mean(log_peaks)) ** 2))
    env_r2 = 1.0 - float(np.sum((log_peaks - env_pred) ** 2)) / max(env_ss_tot, 1e-18)
    alpha0 = max(-float(env_slope), 0.1 / duration)
    peak_decay = float(peak_abs[-1] / max(peak_abs[0], 1e-15))

    # Ringing frequency from smoothed rising zero crossings.
    level = float(np.median(y_smooth))
    zt = _rising_crossing_times(t, y_smooth - level)
    if len(zt) >= 2:
        periods = np.diff(zt)
        periods = periods[periods > 0]
        f0 = float(1.0 / np.median(periods)) if len(periods) else rough_frequency
    else:
        f0 = rough_frequency
    if not np.isfinite(f0) or f0 <= 0:
        f0 = rough_frequency
    tt = t - t[0]

    def solve(alpha, freq):
        env = np.exp(-alpha * tt)
        angle = 2.0 * math.pi * freq * tt
        design = np.column_stack((np.ones(n), env * np.sin(angle), env * np.cos(angle)))
        coeffs, *_ = np.linalg.lstsq(design, y, rcond=None)
        residual = y - design @ coeffs
        return float(np.sum(residual * residual)), coeffs

    f_lo = max(0.5 * f0, 0.25 * rough_frequency, 1e-9)
    f_hi = min(2.0 * f0, 4.0 * rough_frequency, 0.45 / dt)
    if f_hi <= f_lo * 1.01:
        f_lo = max(0.5 * rough_frequency, 1e-9)
        f_hi = min(1.5 * rough_frequency, 0.45 / dt)
    a_lo = max(0.05 / duration, 1e-12)
    a_hi = max(alpha0 * 5.0, 12.0 / duration, a_lo * 10.0)
    alpha_grid = np.geomspace(max(a_lo, alpha0 * 0.25), min(a_hi, alpha0 * 4.0), 8)
    freq_grid = np.linspace(max(f_lo, f0 * 0.93), min(f_hi, f0 * 1.07), 11)
    best = None
    for alpha in alpha_grid:
        for freq in freq_grid:
            sse, _ = solve(float(alpha), float(freq))
            if best is None or sse < best[0]:
                best = (sse, float(alpha), float(freq))
    if best is None:
        return {"applicable": False, "reason": "fit_failed"}

    def objective(params):
        alpha = math.exp(float(params[0]))
        freq = float(params[1])
        if alpha <= 0 or freq <= 0 or freq >= 0.49 / dt:
            return 1e30
        return solve(alpha, freq)[0]

    result = minimize(
        objective,
        x0=np.array([math.log(max(best[1], 1e-12)), best[2]]),
        method="Nelder-Mead",
        options={"maxiter": 70, "xatol": 1e-4, "fatol": 1e-9},
    )
    alpha = math.exp(float(result.x[0]))
    ringing = float(result.x[1])
    sse, coeffs = solve(alpha, ringing)
    sst = float(np.sum((y - np.mean(y)) ** 2))
    waveform_r2 = 1.0 - sse / max(sst, 1e-24)
    alpha_duration = alpha * duration
    envelope_r2 = float(max(0.0, min(1.0, env_r2)))
    ringing = min(max(ringing, 1e-9), 0.49 / dt)
    applicable = bool(
        alpha > 0
        and alpha_duration >= 0.35
        and envelope_r2 >= 0.72
        and waveform_r2 >= 0.80
        and peak_decay <= 0.88
    )
    settling = math.log(50.0) / alpha if alpha > 0 and np.isfinite(alpha) else None
    return {
        "applicable": applicable,
        "damping_coefficient": float(alpha),
        "ringing_frequency": float(ringing),
        "envelope_r2": envelope_r2,
        "waveform_r2": float(max(0.0, min(1.0, waveform_r2))),
        "alpha_times_duration": float(alpha_duration),
        "peak_decay_ratio": peak_decay,
        "peak_count": int(np.sum(peak_mask)),
        "settling_time_2pct": settling,
        "amplitude": float(math.hypot(float(coeffs[1]), float(coeffs[2]))),
        "offset": float(coeffs[0]),
    }


def pulse_timing(t, y, frequency, *, vmin=None, vmax=None):
    """Measure high pulse widths and cycle-to-cycle duty jitter."""
    t, y, dt = _uniform(t, y)
    if not frequency or frequency <= 0:
        return {"pulse_width": None, "jitter_std_pp": None, "jitter_pp": None, "cycles": 0}
    if vmin is None:
        vmin = float(np.min(y))
    if vmax is None:
        vmax = float(np.max(y))
    span = vmax - vmin
    if span <= 1e-15:
        return {"pulse_width": None, "jitter_std_pp": None, "jitter_pp": None, "cycles": 0}
    level = vmin + 0.5 * span
    period = 1.0 / frequency
    crossings = robust_level_crossings(t, y, level, period)
    rise_t = np.asarray(
        [item["time"] for item in crossings if item["direction"] > 0], dtype=float
    )
    fall_t = np.asarray(
        [item["time"] for item in crossings if item["direction"] < 0], dtype=float
    )
    widths = []
    duties = []
    for rt in rise_t:
        after = fall_t[fall_t > rt]
        if len(after):
            width = float(after[0] - rt)
            if 0.0 < width < 0.98 * period:
                widths.append(width)
                duties.append(width / period)
    if not widths:
        return {"pulse_width": None, "jitter_std_pp": None, "jitter_pp": None, "cycles": 0}
    duties_arr = np.array(duties)
    return {
        "pulse_width": float(np.median(widths)),
        "duty_cycle": float(np.median(duties_arr)),
        "duty_cycle_jitter_std_pp": float(np.std(duties_arr) * 100.0)
        if len(duties_arr) > 1
        else 0.0,
        "duty_cycle_jitter_pp": float((np.max(duties_arr) - np.min(duties_arr)) * 100.0)
        if len(duties_arr) > 1
        else 0.0,
        "cycles": int(len(widths)),
        "resolution_duty_pp": float(2.0 * dt / period * 100.0),
    }


def envelope_modulation_info(t, y):
    """Return envelope modulation depth, frequency and stationarity hints."""
    t, y, dt = _uniform(t, y)
    n = len(y)
    if n < 32 or float(np.std(y)) <= 1e-15:
        return {"modulation_depth": 0.0, "modulation_frequency": None, "envelope": None}
    yc = y - float(np.mean(y))
    env = np.abs(hilbert(yc))
    trim = max(2, n // 16)
    body = env[trim : n - trim] if n > 2 * trim + 6 else env
    env_mean = float(np.mean(body))
    depth = float((np.max(body) - np.min(body)) / max(np.max(body) + np.min(body), 1e-15))
    mod_freq = None
    if len(body) >= 16 and env_mean > 1e-15:
        centred = body - env_mean
        win = np.hanning(len(centred))
        spec = np.abs(np.fft.rfft(centred * win))
        freqs = np.fft.rfftfreq(len(centred), dt)
        if len(spec) > 2:
            idx = int(np.argmax(spec[1:]) + 1)
            if 0 < idx < len(spec) - 1 and spec[idx] > max(
                float(np.median(spec[1:])) * 5.0, 1e-15
            ):
                left, centre, right = spec[idx - 1], spec[idx], spec[idx + 1]
                denom = float(left - 2.0 * centre + right)
                delta = 0.0 if abs(denom) <= 1e-18 else 0.5 * float(left - right) / denom
                dfreq = float(freqs[1] - freqs[0])
                mod_freq = float(freqs[idx] + np.clip(delta, -0.5, 0.5) * dfreq)
    return {
        "modulation_depth": depth,
        "modulation_frequency": mod_freq,
        "envelope_mean": env_mean,
    }


def _segment_carrier_frequency(t_seg, y_seg, dt):
    if len(y_seg) < 8:
        return None, 0
    margin = max(1, int(0.12 * len(y_seg)))
    if len(y_seg) - 2 * margin >= 8:
        t_inner = t_seg[margin : len(y_seg) - margin]
        y_inner = y_seg[margin : len(y_seg) - margin]
    else:
        t_inner, y_inner = t_seg, y_seg
    y_centred = y_inner - float(np.mean(y_inner))
    span = float(np.percentile(y_centred, 95.0) - np.percentile(y_centred, 5.0))
    if span <= 1e-15:
        return None, 0
    level = float(np.mean(y_inner))
    crossings = _rising_crossing_times(t_inner, y_inner, level)
    if len(crossings) >= 2:
        periods = np.diff(crossings)
        periods = periods[periods > 0]
        if len(periods):
            return float(1.0 / np.median(periods)), int(len(crossings))
    return None, int(len(crossings))


def burst_features(t, y, frequency=None):
    """Detect gated bursts with a centred, half-power moving RMS envelope."""
    t, y, dt = _uniform(t, y)
    n = len(y)
    empty = {
        "applicable": False,
        "quiet_fraction": 0.0,
        "segs": [],
        "segments": [],
    }
    if n < 24 or float(np.std(y)) <= 1e-15 or dt <= 0:
        return empty
    baseline = float(np.median(y))
    centred = y - baseline
    period = (
        1.0 / frequency
        if frequency and frequency > 0
        else (t[-1] - t[0]) / 5.0
    )
    window = max(5, min(n // 3, int(round(1.0 * period / max(dt, 1e-15))) | 1))
    kernel = np.ones(window, dtype=float) / window
    counts = np.convolve(np.ones(n, dtype=float), kernel, mode="same")
    energy = np.convolve(centred * centred, kernel, mode="same") / np.maximum(
        counts, 1e-12
    )
    rms = np.sqrt(np.maximum(energy, 0.0))
    trim = 0
    body = rms
    if len(body) < 4:
        return empty
    peak = float(np.max(body))
    quiet_floor = float(np.percentile(body, 10.0))
    if peak - quiet_floor <= max(1e-15, 1e-9 * max(peak, 0.0)):
        return empty
    threshold = math.sqrt(0.5 * (quiet_floor * quiet_floor + peak * peak))
    active = body > threshold
    quiet_fraction = float(1.0 - np.mean(active))
    segments = []
    index = 0
    while index < len(active):
        if not active[index]:
            index += 1
            continue
        start = index
        while index + 1 < len(active) and active[index + 1]:
            index += 1
        segments.append((start, index + 1))
        index += 1
    merged = []
    for seg in segments:
        if merged and seg[0] - merged[-1][1] < max(2, window // 3):
            merged[-1] = (merged[-1][0], seg[1])
        else:
            merged.append(seg)
    if not merged:
        return empty
    active_fraction = float(np.mean(active))
    main = merged[int(np.argmax([b - a for a, b in merged]))]
    longest = main[1] - main[0]
    values = body[main[0] : main[1]]
    central = values
    if len(values) >= 6:
        margin = max(1, len(values) // 5)
        central = values[margin:-margin]
    active_std = float(np.std(central) / max(np.mean(central), 1e-15))
    leading_quiet = float(main[0] / max(len(body), 1))
    trailing_quiet = float((len(body) - main[1]) / max(len(body), 1))
    start_idx = max(0, min(n - 1, trim + main[0]))
    end_idx = min(n, max(start_idx + 2, trim + main[1]))
    carrier_frequency, carrier_crossings = _segment_carrier_frequency(
        t[start_idx:end_idx], centred[start_idx:end_idx], dt
    )
    burst_width = float(longest * dt)
    applicable = bool(
        quiet_fraction >= 0.12
        and 0.08 <= active_fraction <= 0.88
        and quiet_floor <= 0.30 * peak
        and len(merged) <= 2
        and active_std <= 0.35
        and leading_quiet >= 0.03
        and trailing_quiet >= 0.03
        and carrier_crossings >= 2
        and carrier_frequency
        and burst_width * carrier_frequency >= 1.5
    )
    return {
        "applicable": applicable,
        "quiet_fraction": quiet_fraction,
        "active_fraction": active_fraction,
        "segments": merged,
        "active_cv": active_std,
        "burst_width": burst_width,
        "window_s": float(window * dt),
        "carrier_frequency": carrier_frequency,
        "carrier_crossings": int(carrier_crossings),
        "leading_quiet_fraction": leading_quiet,
        "trailing_quiet_fraction": trailing_quiet,
        "threshold": float(threshold),
        "quiet_floor": quiet_floor,
        "peak_rms": peak,
    }


def slew_rate_measurement(t, y, *, noise_ratio=0.0):
    """Estimate maximum positive and negative slew rates with resolution notes."""
    t, y, dt = _uniform(t, y)
    if len(t) < 4 or dt <= 0:
        return {"slew_positive": None, "slew_negative": None, "slew_rate": None}
    # Light smoothing only when noise is visible; derivative of raw clean data is fine.
    work = y
    if noise_ratio > 0.02:
        window = max(3, min(11, int(round(0.01 * (t[-1] - t[0]) / dt)) | 1))
        if window > 3:
            work = median_filter(y, size=window, mode="nearest")
    derivative = np.gradient(work, t)
    trim = max(1, len(t) // 50)
    body = derivative[trim : len(derivative) - trim] if len(derivative) > 2 * trim + 2 else derivative
    pos = float(np.max(body)) if len(body) else 0.0
    neg = float(np.min(body)) if len(body) else 0.0
    slew = max(abs(pos), abs(neg))
    return {
        "slew_positive": pos,
        "slew_negative": neg,
        "slew_rate": slew,
        "derivative_note": "max |dv/dt| from finite differences; resolution-limited by dt",
    }


def crossing_frequency_features(t, y, *, rough_frequency=None, max_smooth=True):
    """Cycle-by-cycle frequency history from lightly smoothed rising zero crossings."""
    t, y, dt = _uniform(t, y)
    n = len(y)
    duration = float(t[-1] - t[0]) if n > 1 else 0.0
    empty = {
        "n_crossings": 0,
        "n_intervals": 0,
        "frequency": None,
        "mean_frequency": None,
        "frequencies": np.array([]),
        "times": np.array([]),
        "linear_slope": 0.0,
        "linear_intercept": 0.0,
        "linear_r2": 0.0,
        "range_rel": 0.0,
        "span_rel": 0.0,
        "start_frequency": None,
        "end_frequency": None,
        "duration": duration,
        "dt": dt,
        "peak_frequency": None,
    }
    if n < 16 or duration <= 0 or dt <= 0 or float(np.std(y)) <= 1e-15:
        return empty
    yc = y - float(np.mean(y))
    spectrum = np.abs(np.fft.rfft(yc * np.hanning(n)))
    if len(spectrum) < 4:
        return empty
    idx = int(np.argmax(spectrum[1:-1]) + 1)
    f_peak = float(idx / (n * dt))
    f_ref = float(rough_frequency) if rough_frequency and rough_frequency > 0 else f_peak
    if not np.isfinite(f_ref) or f_ref <= 0:
        f_ref = max(f_peak, 1e-9)
    spp = 1.0 / max(f_ref * dt, 1e-9)
    work = yc
    if max_smooth and spp >= 10.0:
        window = max(3, int(round(spp / 6.0)) | 1)
        if window < spp * 0.25:
            work = _smooth_series(yc, window)
    times = _rising_crossing_times(t, work, 0.0)
    empty["peak_frequency"] = f_peak
    if len(times) < 2:
        empty["n_crossings"] = int(len(times))
        return empty
    if len(times) == 2:
        freqs = np.array([1.0 / max(times[1] - times[0], 1e-15)], dtype=float)
        mid = np.array([0.5 * (times[0] + times[1]) - t[0]], dtype=float)
    else:
        periods = np.diff(times)
        valid = periods > 0
        if not np.any(valid):
            empty["n_crossings"] = int(len(times))
            return empty
        freqs = 1.0 / periods[valid]
        mid = 0.5 * (times[:-1] + times[1:])[valid] - t[0]
    median_freq = float(np.median(freqs))
    if not np.isfinite(median_freq) or median_freq <= 0:
        empty["n_crossings"] = int(len(times))
        return empty
    positive = freqs[freqs > 0]
    if len(positive) >= 2 and len(positive) == len(freqs):
        x = mid - float(np.mean(mid))
        slope, intercept = np.polyfit(x, freqs, 1)
        prediction = slope * x + intercept
        ss_res = float(np.sum((freqs - prediction) ** 2))
        ss_tot = float(np.sum((freqs - float(np.mean(freqs))) ** 2))
        linear_r2 = 1.0 - ss_res / max(ss_tot, 1e-18) if ss_tot > 1e-18 else 1.0
        linear_r2 = float(max(0.0, min(1.0, linear_r2)))
    else:
        slope, intercept, linear_r2 = 0.0, median_freq, 0.0
    q05, q95 = np.percentile(freqs, [5.0, 95.0])
    mean_freq = float(np.mean(freqs))
    range_rel = float((q95 - q05) / max(abs(median_freq), 1e-15))
    span_rel = float(abs(slope) * duration / max(abs(median_freq), 1e-15))
    return {
        "n_crossings": int(len(times)),
        "n_intervals": int(len(freqs)),
        "frequency": median_freq,
        "mean_frequency": mean_freq,
        "frequencies": freqs,
        "times": mid,
        "linear_slope": float(slope),
        "linear_intercept": float(intercept),
        "linear_r2": linear_r2,
        "range_rel": range_rel,
        "span_rel": span_rel,
        "start_frequency": float(q05),
        "end_frequency": float(q95),
        "duration": duration,
        "dt": dt,
        "peak_frequency": f_peak,
    }


def fit_frequency_modulation_cycles(crossing):
    """Fit a sinusoidal instantaneous-frequency history to cycle frequencies."""
    if not crossing:
        return None
    freqs = np.asarray(crossing.get("frequencies", []), dtype=float)
    times = np.asarray(crossing.get("times", []), dtype=float)
    duration = float(crossing.get("duration", 0.0) or 0.0)
    dt = float(crossing.get("dt", 0.0) or 0.0)
    if len(freqs) < 4 or len(freqs) != len(times) or duration <= 0 or dt <= 0:
        return None
    center_guess = float(np.mean(freqs))
    if not np.isfinite(center_guess) or center_guess <= 0:
        return None
    f_min = max(0.5 / duration, 1e-9)
    f_max = min(0.60 * center_guess, 0.45 / dt)
    if f_max <= f_min * 1.05:
        return None
    x = times - 0.5 * duration
    steps = int(np.clip(math.ceil((f_max - f_min) * duration * 4.0), 64, 192))

    def fit_at(fm):
        angle = 2.0 * math.pi * fm * x
        design = np.column_stack((np.ones(len(x)), np.cos(angle), np.sin(angle)))
        coeffs, *_ = np.linalg.lstsq(design, freqs, rcond=None)
        residual = freqs - design @ coeffs
        return float(np.sum(residual * residual)), coeffs

    grid = np.linspace(f_min, f_max, steps)
    values = [fit_at(float(fm))[0] for fm in grid]
    best_index = int(np.argmin(values))
    lo = float(grid[max(0, best_index - 2)])
    hi = float(grid[min(len(grid) - 1, best_index + 2)])
    result = minimize_scalar(
        lambda fm: fit_at(float(fm))[0],
        bounds=(lo, hi),
        method="bounded",
        options={"xatol": max(1e-7, 0.01 / duration)},
    )
    fm = float(result.x)
    sse, coeffs = fit_at(fm)
    ss_tot = float(np.sum((freqs - float(np.mean(freqs))) ** 2))
    r2 = 1.0 - sse / max(ss_tot, 1e-18) if ss_tot > 1e-18 else 1.0
    center = float(coeffs[0])
    amplitude = float(math.hypot(float(coeffs[1]), float(coeffs[2])))
    ratio = fm / max(abs(center), 1e-15)
    sinc_factor = float(np.sinc(ratio)) if ratio < 1.0 else 0.5
    sinc_factor = max(abs(sinc_factor), 0.25)
    deviation = amplitude / sinc_factor
    return {
        "modulation_frequency": fm,
        "center_frequency": center,
        "raw_frequency_amplitude": amplitude,
        "sinc_correction": sinc_factor,
        "frequency_deviation": float(deviation),
        "frequency_range": float(2.0 * deviation),
        "sinusoid_r2": float(max(0.0, min(1.0, r2))),
        "linear_r2": float(crossing.get("linear_r2", 0.0)),
        "n_intervals": int(len(freqs)),
        "modulation_ratio": float(amplitude / max(abs(center), 1e-15)),
    }


def fit_am_model(t, y, carrier_frequency):
    """Fit carrier plus symmetric AM sidebands and return depth/frequency fit."""
    t, y, dt = _uniform(t, y)
    n = len(y)
    duration = float(t[-1] - t[0]) if n > 1 else 0.0
    if n < 24 or duration <= 0 or dt <= 0:
        return None
    try:
        fc = float(carrier_frequency)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(fc) or fc <= 0:
        return None
    x = (t - t[0]) - 0.5 * duration
    f_min = max(0.5 / duration, 1e-9)
    f_max = min(0.90 * fc, 0.48 / dt - fc)
    if f_max <= f_min * 1.1:
        return None
    base_angle = 2.0 * math.pi * fc * x

    def design(fm):
        wm = 2.0 * math.pi * fm * x
        upper = base_angle + wm
        lower = base_angle - wm
        return np.column_stack(
            (
                np.ones(n),
                np.sin(base_angle),
                np.cos(base_angle),
                np.sin(upper),
                np.cos(upper),
                np.sin(lower),
                np.cos(lower),
            )
        )

    def sse_at(fm):
        matrix = design(float(fm))
        coeffs, *_ = np.linalg.lstsq(matrix, y, rcond=None)
        residual = y - matrix @ coeffs
        return float(np.sum(residual * residual))

    steps = int(np.clip(math.ceil((f_max - f_min) * duration * 3.5), 36, 160))
    grid = np.linspace(f_min, f_max, steps)
    values = [sse_at(float(fm)) for fm in grid]
    index = int(np.argmin(values))
    lo = float(grid[max(0, index - 2)])
    hi = float(grid[min(len(grid) - 1, index + 2)])
    result = minimize_scalar(
        sse_at,
        bounds=(lo, hi),
        method="bounded",
        options={"xatol": max(1e-7, 0.015 / duration)},
    )
    fm = float(result.x)
    matrix = design(fm)
    coeffs, *_ = np.linalg.lstsq(matrix, y, rcond=None)
    residual = y - matrix @ coeffs
    sse = float(np.sum(residual * residual))
    sst = float(np.sum((y - float(np.mean(y))) ** 2))
    r2 = 1.0 - sse / max(sst, 1e-24)
    carrier_amp = float(math.hypot(float(coeffs[1]), float(coeffs[2])))
    upper_amp = float(math.hypot(float(coeffs[3]), float(coeffs[4])))
    lower_amp = float(math.hypot(float(coeffs[5]), float(coeffs[6])))
    if carrier_amp <= 1e-15:
        return None
    balance = min(upper_amp, lower_amp) / max(max(upper_amp, lower_amp), 1e-15)
    depth = (upper_amp + lower_amp) / carrier_amp
    return {
        "carrier_frequency": fc,
        "modulation_frequency": fm,
        "modulation_depth": float(depth),
        "sideband_balance": float(balance),
        "carrier_amplitude": carrier_amp,
        "upper_sideband_amplitude": upper_amp,
        "lower_sideband_amplitude": lower_amp,
        "offset": float(coeffs[0]),
        "r2": float(max(0.0, min(1.0, r2))),
        "sse": sse,
    }


def fit_residual_tone(t, y, rough_frequency, *, n_fft_pad=4):
    """Refine a single-tone fit and quantify the strongest residual component."""
    t, y, dt = _uniform(t, y)
    n = len(y)
    duration = float(t[-1] - t[0]) if n > 1 else 0.0
    if n < 16 or duration <= 0 or dt <= 0:
        return None
    try:
        f_guess = float(rough_frequency)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(f_guess) or f_guess <= 0:
        return None
    df = 1.0 / duration

    def fit_tone(signal, freq):
        tt = t - t[0]
        omega = 2.0 * math.pi * freq * tt
        matrix = np.column_stack((np.ones(len(signal)), np.sin(omega), np.cos(omega)))
        coeffs, *_ = np.linalg.lstsq(matrix, signal, rcond=None)
        residual = signal - matrix @ coeffs
        amplitude = float(math.hypot(float(coeffs[1]), float(coeffs[2])))
        return amplitude, float(np.sum(residual * residual)), residual

    def refine(signal, center, half_span):
        lo = max(1e-9, center - half_span)
        hi = min(0.49 / dt, center + half_span)
        if hi <= lo * 1.0001:
            return float(center), fit_tone(signal, center)[1]
        res = minimize_scalar(
            lambda freq: fit_tone(signal, float(freq))[1],
            bounds=(lo, hi),
            method="bounded",
            options={"xatol": max(1e-9, center * 1e-7)},
        )
        return float(res.x), float(res.fun)

    half = max(1.2 * df, 0.03 * f_guess)
    fundamental_frequency, _ = refine(y, f_guess, half)
    fundamental_amp, sse_before, residual = fit_tone(y, fundamental_frequency)
    if fundamental_amp <= 1e-15:
        return None
    spectrum = np.abs(np.fft.rfft(residual * np.hanning(n), n=n * max(1, int(n_fft_pad))))
    freqs = np.fft.rfftfreq(n * max(1, int(n_fft_pad)), dt)
    mask = (freqs >= max(1.2 * df, 1e-9)) & (
        np.abs(freqs - fundamental_frequency) > 0.6 * df
    )
    if not np.any(mask):
        return {
            "fundamental_frequency": fundamental_frequency,
            "fundamental_amplitude": fundamental_amp,
            "extra_component_present": False,
            "sse_before": sse_before,
            "sse_after": sse_before,
            "thd_plus_n_percent": 100.0
            * (math.sqrt(sse_before / n) / max(fundamental_amp / math.sqrt(2.0), 1e-15)),
            "spectral_purity": float(
                max(
                    0.0,
                    min(
                        1.0,
                        1.0
                        - 100.0
                        * (math.sqrt(sse_before / n) / max(fundamental_amp / math.sqrt(2.0), 1e-15))
                        / 100.0,
                    ),
                )
            ),
        }
    peak_index = int(np.argmax(np.where(mask, spectrum, -1.0)))
    extra_guess = float(freqs[peak_index])
    extra_frequency, _ = refine(residual, extra_guess, 1.2 * df)
    extra_amp, sse_after, _ = fit_tone(residual, extra_frequency)
    amplitude_ratio = float(extra_amp / max(fundamental_amp, 1e-15))
    residual_reduction = (sse_before - sse_after) / max(sse_before, 1e-24)
    nearest = max(1, int(round(extra_frequency / fundamental_frequency)))
    harmonic_tolerance = max(
        0.025 * extra_frequency, 0.25 * df
    )
    is_harmonic = bool(
        nearest >= 2
        and abs(extra_frequency - nearest * fundamental_frequency) <= harmonic_tolerance
    )
    thd_n = 100.0 * (
        math.sqrt(sse_before / n) / max(fundamental_amp / math.sqrt(2.0), 1e-15)
    )
    purity = float(max(0.0, min(1.0, 1.0 - thd_n / 100.0)))
    extra_component = {
        "frequency": round(extra_frequency, 6),
        "amplitude": round(extra_amp, 8),
        "relative_amplitude": round(amplitude_ratio, 5),
        "harmonic_order": int(nearest) if is_harmonic else None,
    }
    return {
        "fundamental_frequency": float(fundamental_frequency),
        "fundamental_amplitude": float(fundamental_amp),
        "extra_component_present": bool(
            amplitude_ratio >= 0.02 and residual_reduction >= 0.10
        ),
        "extra_frequency": float(extra_frequency),
        "extra_amplitude": float(extra_amp),
        "amplitude_ratio": amplitude_ratio,
        "is_harmonic": is_harmonic,
        "harmonic_order": int(nearest) if is_harmonic else None,
        "residual_reduction_fraction": float(
            max(0.0, min(1.0, residual_reduction))
        ),
        "sse_before": sse_before,
        "sse_after": sse_after,
        "thd_plus_n_percent": float(thd_n),
        "spectral_purity": purity,
        "extra_component": extra_component,
        "nearest_harmonic": int(nearest),
    }


def pulse_train_analysis(t, y, frequency_hint=None):
    """Detect narrow rectangular pulse trains and measure period/width/jitter."""
    t, y, dt = _uniform(t, y)
    y = np.asarray(y, dtype=float)
    n = len(y)
    empty = {"applicable": False, "narrow": False}
    if n < 24 or dt <= 0 or float(np.std(y)) <= 1e-15:
        return empty
    low = float(np.percentile(y, 1.0))
    high = float(np.percentile(y, 99.0))
    if high - low <= 1e-12:
        high = float(np.max(y))
        low = float(np.min(y))
        if high - low <= 1e-12:
            return empty
    threshold = 0.5 * (low + high)
    high_mask = y > threshold
    low_mask = ~high_mask
    if int(np.sum(high_mask)) >= 2 and int(np.sum(low_mask)) >= 2:
        low = float(np.median(y[low_mask]))
        high = float(np.median(y[high_mask]))
        if high - low <= 1e-12:
            return empty
        threshold = 0.5 * (low + high)
    span = high - low
    low_thr = low + 0.35 * span
    high_thr = low + 0.65 * span
    state = 1 if y[0] > high_thr else 0
    segment_start = 0
    events = []

    def cross_time(start_idx, end_idx, rising):
        for j in range(max(1, start_idx + 1), end_idx + 1):
            if rising and y[j - 1] <= threshold < y[j]:
                denom = y[j] - y[j - 1]
                frac = (threshold - y[j - 1]) / denom if abs(denom) > 1e-18 else 0.0
                return float(t[j - 1] + np.clip(frac, 0.0, 1.0) * dt)
            if (not rising) and y[j - 1] >= threshold > y[j]:
                denom = y[j] - y[j - 1]
                frac = (threshold - y[j - 1]) / denom if abs(denom) > 1e-18 else 0.0
                return float(t[j - 1] + np.clip(frac, 0.0, 1.0) * dt)
        j = max(1, end_idx)
        denom = y[j] - y[j - 1]
        frac = (threshold - y[j - 1]) / denom if abs(denom) > 1e-18 else 0.0
        return float(t[j - 1] + np.clip(frac, 0.0, 1.0) * dt)

    for i in range(1, n):
        if state == 0 and y[i] > high_thr:
            events.append((cross_time(segment_start, i, True), 1))
            state = 1
            segment_start = i
        elif state == 1 and y[i] < low_thr:
            events.append((cross_time(segment_start, i, False), -1))
            state = 0
            segment_start = i
    rise = np.asarray([item[0] for item in events if item[1] > 0], dtype=float)
    fall = np.asarray([item[0] for item in events if item[1] < 0], dtype=float)
    if len(rise) < 2 or len(fall) < 1:
        empty.update({"low": low, "high": high, "span": span, "rise_count": int(len(rise))})
        return empty
    periods = np.diff(rise)
    periods = periods[periods > 0]
    if not len(periods):
        return empty
    median_period = float(np.median(periods))
    good_periods = periods[
        (periods >= 0.5 * median_period) & (periods <= 1.5 * median_period)
    ]
    if not len(good_periods):
        good_periods = periods
    period = float(np.median(good_periods))
    period_cv = (
        float(np.std(good_periods) / max(np.mean(good_periods), 1e-15))
        if len(good_periods) > 1
        else 0.0
    )
    widths = []
    duties = []
    for rise_time in rise:
        later = fall[fall > rise_time]
        if len(later):
            width = float(later[0] - rise_time)
            if 0.0 < width < 0.95 * period:
                widths.append(width)
                duties.append(width / period)
    if not widths:
        return empty
    median_width = float(np.median(widths))
    good_widths = [
        (width, duty)
        for width, duty in zip(widths, duties)
        if width >= 0.4 * median_width
    ]
    if not good_widths:
        good_widths = list(zip(widths, duties))
    widths = [item[0] for item in good_widths]
    duties = [item[1] for item in good_widths]
    duty = float(np.median(duties))
    width = float(np.median(widths))
    normalized = (y - low) / span
    plateau_fraction = float(
        np.mean((normalized < 0.25) | (normalized > 0.75))
    )
    frac_high = float(np.mean(y > threshold))
    occ_low = float(np.mean(y > low + 0.25 * span))
    occ_mid = frac_high
    occ_high = float(np.mean(y > low + 0.75 * span))
    occupancy_spread = float(max(occ_low, occ_mid, occ_high) - min(occ_low, occ_mid, occ_high))
    resolution_pp = 2.0 * dt / period * 100.0 if period > 0 else 100.0
    narrow = bool(
        duty <= 0.12
        and period_cv <= 0.25
        and plateau_fraction >= 0.70
        and occupancy_spread <= max(0.05, 0.8 * duty)
        and len(widths) >= 1
        and len(rise) >= 2
    )
    return {
        "applicable": narrow,
        "narrow": narrow,
        "low": low,
        "high": high,
        "span": span,
        "threshold": threshold,
        "frequency": 1.0 / period if period > 0 else None,
        "period": period if period > 0 else None,
        "duty_cycle": duty,
        "frac_high": frac_high,
        "occ_low": occ_low,
        "occ_mid": occ_mid,
        "occ_high": occ_high,
        "occupancy_spread": occupancy_spread,
        "pulse_width": width,
        "pulse_count": int(len(widths)),
        "rise_count": int(len(rise)),
        "period_cv": period_cv,
        "plateau_fraction": plateau_fraction,
        "resolution_duty_pp": float(resolution_pp),
        "jitter_std_pp": float(np.std(duties) * 100.0) if len(duties) > 1 else 0.0,
        "jitter_pp": float((max(duties) - min(duties)) * 100.0) if len(duties) > 1 else 0.0,
    }

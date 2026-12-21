"""Spectral peak, harmonic, THD+N and spectral-purity analysis."""

import math

import numpy as np
from scipy.signal import find_peaks


def _uniform(t, y):
    t = np.asarray(t, dtype=float)
    y = np.asarray(y, dtype=float)
    dt = float(np.median(np.diff(t)))
    if len(t) <= 4096 and np.max(np.abs(np.diff(t) - dt)) <= 1e-4 * abs(dt):
        return t, y, dt
    count = min(len(t), 4096)
    tu = np.linspace(t[0], t[-1], count)
    return tu, np.interp(tu, t, y), float((tu[-1] - tu[0]) / max(count - 1, 1))


def dominant_peaks(t, y, *, max_peaks=8, min_relative=0.005):
    """Return dominant AC spectral peaks with interpolated frequency and amplitude."""
    t, y, dt = _uniform(t, y)
    n = len(y)
    if n < 16:
        return []
    yc = y - float(np.mean(y))
    if float(np.std(yc)) <= 1e-15:
        return []
    window = np.hanning(n)
    spectrum = np.abs(np.fft.rfft(yc * window))
    if len(spectrum) < 4:
        return []
    max_spec = float(np.max(spectrum[1:]))
    if max_spec <= 1e-15:
        return []
    prominence = max(max_spec * 0.005, float(np.median(spectrum[1:])) * 4.0)
    distance = max(1, n // 200)
    indices, _ = find_peaks(spectrum, prominence=prominence, distance=distance)
    indices = [int(i) for i in indices if 0 < i < len(spectrum) - 1]
    candidates = []
    sum_window = float(np.sum(window))
    for i in indices:
        left, centre, right = spectrum[i - 1], spectrum[i], spectrum[i + 1]
        denom = left - 2.0 * centre + right
        delta = 0.0 if abs(denom) <= 1e-18 else 0.5 * (left - right) / denom
        delta = float(np.clip(delta, -0.5, 0.5))
        frequency = float((i + delta) / (n * dt))
        amplitude = float(2.0 * centre / max(sum_window, 1e-15))
        if frequency <= 1.5 / max(t[-1] - t[0], 1e-12):
            continue
        candidates.append(
            {"frequency": frequency, "amplitude": amplitude, "bin": i, "delta": delta}
        )
    if not candidates:
        return []
    candidates.sort(key=lambda item: item["amplitude"], reverse=True)
    strongest = candidates[0]["amplitude"]
    selected = [
        item for item in candidates if item["amplitude"] >= strongest * min_relative
    ][:max_peaks]
    for item in selected:
        item["relative_amplitude"] = round(item["amplitude"] / strongest, 5)
        item["frequency"] = round(item["frequency"], 6)
        item["amplitude"] = round(item["amplitude"], 8)
        item.pop("bin", None)
        item.pop("delta", None)
    return selected


def harmonic_spectrum(t, y, frequency, *, harmonics=25, tolerance_ratio=0.025):
    """Classify FFT peaks as harmonics/non-harmonics of the given fundamental."""
    t, y, dt = _uniform(t, y)
    n = len(y)
    peaks = dominant_peaks(t, y, max_peaks=24, min_relative=0.003)
    if not peaks or not frequency or frequency <= 0:
        return {
            "dominant_peaks": peaks,
            "non_harmonic_components": [],
            "non_harmonic_amplitude_ratio": 0.0,
            "non_harmonic_energy_ratio": 0.0,
            "spectral_purity": 0.0,
            "thd_plus_n_percent": None,
            "noise_floor_amplitude": 0.0,
        }
    yc = y - float(np.mean(y))
    omega = 2.0 * math.pi * frequency * (t - t[0])
    basis = np.column_stack((np.ones(n), np.sin(omega), np.cos(omega)))
    coeffs, *_ = np.linalg.lstsq(basis, yc, rcond=None)
    sin_c, cos_c = float(coeffs[1]), float(coeffs[2])
    fundamental_amp = math.hypot(sin_c, cos_c)
    fundamental_signal = sin_c * np.sin(omega) + cos_c * np.cos(omega)
    fundamental_rms = float(np.sqrt(np.mean(fundamental_signal * fundamental_signal)))
    total_ac_rms = float(np.std(yc))
    fundamental_phase = math.atan2(cos_c, sin_c)
    non_harmonic = []
    fundamental_peak_amp = max(fundamental_amp, 1e-15)
    assigned_harmonics = set()
    for peak in peaks:
        pf = float(peak["frequency"])
        nearest = int(round(pf / frequency))
        if nearest < 1:
            non_harmonic.append(peak)
            continue
        expected = nearest * frequency
        bin_width = 1.0 / max(t[-1] - t[0], 1e-12)
        tolerance = max(
            0.4 * bin_width, tolerance_ratio * expected * 0.2
        )
        if abs(pf - expected) <= tolerance:
            assigned_harmonics.add(nearest)
        else:
            non_harmonic.append(peak)
    non_harmonic_ratio = max(
        (float(p["amplitude"]) / fundamental_peak_amp for p in non_harmonic),
        default=0.0,
    )
    non_harmonic_energy = math.sqrt(
        sum((float(p["amplitude"]) / fundamental_peak_amp) ** 2 for p in non_harmonic)
    )
    fundamental_fraction = fundamental_rms / max(total_ac_rms, 1e-15)
    thd_n = None
    if fundamental_rms > 1e-15:
        residual_signal = yc - float(coeffs[0]) - fundamental_signal
        residual_rms = float(np.sqrt(np.mean(residual_signal * residual_signal)))
        thd_n = 100.0 * residual_rms / fundamental_rms
    purity = (
        max(0.0, min(1.0, 1.0 - thd_n / 100.0))
        if thd_n is not None
        else max(0.0, min(1.0, fundamental_fraction))
    )
    median_floor = 0.0
    if n >= 16:
        window = np.hanning(n)
        spectrum = np.abs(np.fft.rfft(yc * window))
        median_floor = float(
            2.0 * np.median(spectrum[1:]) / max(float(np.sum(window)), 1e-15)
        )
    return {
        "dominant_peaks": peaks,
        "non_harmonic_components": non_harmonic,
        "non_harmonic_amplitude_ratio": round(float(non_harmonic_ratio), 5),
        "non_harmonic_energy_ratio": round(float(non_harmonic_energy), 5),
        "spectral_purity": round(float(min(1.0, max(0.0, purity))), 5),
        "fundamental_amplitude": float(fundamental_amp),
        "fundamental_phase": float(fundamental_phase),
        "fundamental_rms_fraction": round(float(fundamental_fraction), 5),
        "thd_plus_n_percent": None if thd_n is None else round(float(thd_n), 4),
        "noise_floor_amplitude": float(median_floor),
        "sampling_rate_hz": float(1.0 / dt) if dt > 0 else None,
        "nyquist_hz": float(0.5 / dt) if dt > 0 else None,
        "bin_width_hz": float(1.0 / (n * dt)) if dt > 0 else None,
    }

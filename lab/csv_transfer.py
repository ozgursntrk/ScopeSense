"""Two-channel CSV transfer-function analysis.

Phase sign convention matches :func:`lab.trace.transfer`: a least-squares fit
``dc + s*sin(wt) + c*cos(wt)`` represents the fundamental as ``s + j*c`` and
the reported phase is ``angle(H_out / H_in)``.  A causal lag therefore has a
negative phase and a positive time delay.
"""

from __future__ import annotations

import math

import numpy as np
from scipy.optimize import minimize_scalar

_DEFAULT_MAX_MISMATCH = 0.06
_DEFAULT_HARMONIC_LIMIT = 10


def _clean_signal(t, y, name, minimum_samples=8):
    t = np.asarray(t, dtype=float)
    y = np.asarray(y, dtype=float)
    if t.ndim != 1 or y.ndim != 1 or len(t) != len(y):
        raise ValueError(f"{name}: time and voltage arrays must be one-dimensional and equal length.")
    if len(t) < minimum_samples:
        raise ValueError(f"{name}: at least {minimum_samples} samples are required.")
    if not (np.isfinite(t).all() and np.isfinite(y).all()):
        raise ValueError(f"{name}: time and voltage samples must be finite.")
    if not np.all(np.diff(t) > 0):
        raise ValueError(f"{name}: time samples must be strictly increasing.")
    span = float(t[-1] - t[0])
    if span <= 0:
        raise ValueError(f"{name}: time span must be positive.")
    return t, y


def _sinusoid_fit(t, y, frequency, harmonics=1, reference=None):
    """Least-squares fit of DC + fundamental + harmonics at an exact frequency.

    Returns ``(coefficients, residual_rms, complex_fundamental, amplitudes)``.
    The basis order is ``[1, sin(wt), cos(wt), sin(2wt), cos(2wt), ...]`` and
    the fundamental complex coefficient is ``s + 1j*c`` for ``lab.trace``
    phase compatibility.
    """
    if reference is None:
        reference = 0.5 * (float(t[0]) + float(t[-1]))
    omega = 2.0 * np.pi * frequency
    angle = omega * (t - reference)
    columns = [np.ones_like(t)]
    for order in range(1, harmonics + 1):
        columns.append(np.sin(order * angle))
        columns.append(np.cos(order * angle))
    matrix = np.column_stack(columns)
    coefficients, _, _, _ = np.linalg.lstsq(matrix, y, rcond=None)
    residual = y - matrix @ coefficients
    residual_rms = float(np.sqrt(np.mean(residual * residual)))
    fundamental = complex(float(coefficients[1]), float(coefficients[2]))
    amplitudes = {}
    for order in range(1, harmonics + 1):
        s = float(coefficients[2 * order - 1])
        c = float(coefficients[2 * order])
        amplitudes[order] = float(math.hypot(s, c))
    return coefficients, residual_rms, fundamental, amplitudes


def _fundamental_cost(t, y, frequency):
    """Fast 3x3 least-squares objective for frequency refinement."""
    reference = 0.5 * (float(t[0]) + float(t[-1]))
    angle = 2.0 * np.pi * frequency * (t - reference)
    sin_part = np.sin(angle)
    cos_part = np.cos(angle)
    n = len(y)
    sum_s = float(sin_part.sum())
    sum_c = float(cos_part.sum())
    ss = float(np.dot(sin_part, sin_part))
    cc = float(np.dot(cos_part, cos_part))
    sc = float(np.dot(sin_part, cos_part))
    sum_y = float(y.sum())
    sy = float(np.dot(sin_part, y))
    cy = float(np.dot(cos_part, y))
    matrix = np.array(
        [[float(n), sum_s, sum_c], [sum_s, ss, sc], [sum_c, sc, cc]], dtype=float
    )
    vector = np.array([sum_y, sy, cy], dtype=float)
    try:
        coefficients = np.linalg.solve(matrix, vector)
    except np.linalg.LinAlgError:
        coefficients = np.linalg.lstsq(
            np.column_stack([np.ones(n), sin_part, cos_part]), y, rcond=None
        )[0]
    residual = y - (coefficients[0] + coefficients[1] * sin_part + coefficients[2] * cos_part)
    return float(np.dot(residual, residual))


def _fft_initial_frequency(t, y):
    centered = y - float(np.mean(y))
    median_dt = float(np.median(np.diff(t)))
    diffs = np.diff(t)
    uniform = bool(
        median_dt > 0
        and np.max(np.abs(diffs - median_dt)) <= max(median_dt * 1e-3, 1e-15)
    )
    if uniform:
        grid_t = t
        grid_y = centered
        sample_dt = median_dt
    else:
        count = max(256, min(len(t), 4096))
        grid_t = np.linspace(float(t[0]), float(t[-1]), count)
        grid_y = np.interp(grid_t, t, centered)
        sample_dt = float(grid_t[1] - grid_t[0])
    count = len(grid_y)
    nfft_target = max(4096, min(4 * count, 131072))
    nfft = 1 << int(math.ceil(math.log2(nfft_target)))
    window = np.hanning(count)
    spectrum = np.abs(np.fft.rfft(grid_y * window, nfft))
    spectrum[0] = 0.0
    if len(spectrum) < 4:
        raise ValueError("Signal is too short for frequency estimation.")
    peak = int(np.argmax(spectrum))
    peak = max(1, min(peak, len(spectrum) - 2))
    y0 = math.log(float(spectrum[peak - 1]) + 1e-300)
    y1 = math.log(float(spectrum[peak]) + 1e-300)
    y2 = math.log(float(spectrum[peak + 1]) + 1e-300)
    denominator = y0 - 2.0 * y1 + y2
    delta = 0.0 if abs(denominator) < 1e-18 else 0.5 * (y0 - y2) / denominator
    delta = max(-0.5, min(0.5, delta))
    fs = 1.0 / sample_dt
    frequency = (peak + delta) * fs / nfft
    if not math.isfinite(frequency) or frequency <= 0:
        raise ValueError("Could not determine a positive fundamental frequency.")
    return float(frequency)


def _estimate_channel(t, y, name):
    amplitude_span = float(np.ptp(y))
    if amplitude_span < 1e-12:
        raise ValueError(f"{name}: channel has no measurable AC signal.")
    guess = _fft_initial_frequency(t, y)
    duration = float(t[-1] - t[0])
    half_width = max(2.0 / duration, 0.01 * guess)
    median_dt = float(np.median(np.diff(t)))
    nyquist = 0.5 / median_dt if median_dt > 0 else float("inf")
    lower = max(1e-12, guess - half_width)
    upper = min(0.999 * nyquist, guess + half_width)
    if upper <= lower:
        frequency = guess
    else:
        result = minimize_scalar(
            lambda f: _fundamental_cost(t, y, f),
            bounds=(lower, upper),
            method="bounded",
            options={"xatol": max(1e-12, guess * 1e-11), "maxiter": 100},
        )
        frequency = float(result.x)
    coefficients, residual_rms, fundamental, _ = _sinusoid_fit(t, y, frequency, harmonics=1)
    amp = abs(fundamental)
    if amp < 1e-12:
        raise ValueError(f"{name}: could not find a measurable fundamental.")
    residual = y - (
        coefficients[0]
        + coefficients[1] * np.sin(2 * np.pi * frequency * (t - 0.5 * (t[0] + t[-1])))
        + coefficients[2] * np.cos(2 * np.pi * frequency * (t - 0.5 * (t[0] + t[-1])))
    )
    residual_rms = float(np.sqrt(np.mean(residual * residual)))
    snr_linear = (amp / math.sqrt(2.0)) / max(residual_rms, 1e-12)
    weight = min(max(snr_linear, 1e-6) ** 2, 1e12)
    return {
        "frequency": frequency,
        "amplitude": float(amp),
        "residual_rms": residual_rms,
        "snr_linear": float(snr_linear),
        "weight": float(weight),
    }


def _harmonic_count(t, frequency, limit):
    diffs = np.diff(t)
    median_dt = float(np.median(diffs))
    if median_dt <= 0:
        return 1
    max_order = int(math.floor(0.49 / (median_dt * frequency)))
    return max(1, min(int(limit), max_order))


def _snr_factor(snr_db):
    # 0 dB -> 0.25, 10 dB -> 0.5, 30 dB -> 1.0
    return float(min(1.0, max(0.0, (snr_db + 10.0) / 40.0)))


def analyze_transfer(
    t_in,
    v_in,
    t_out,
    v_out,
    *,
    max_frequency_mismatch=_DEFAULT_MAX_MISMATCH,
    harmonic_limit=_DEFAULT_HARMONIC_LIMIT,
):
    """Analyze a two-channel measurement and return a JSON-friendly dictionary.

    The fit uses the actual (possibly non-uniform) timestamps, so non-integer
    numbers of periods and different sampling rates do not require resampling
    to a common grid.  The phase/gain fit is evaluated at one shared frequency;
    each channel also reports its independently estimated frequency.
    """
    t_in, v_in = _clean_signal(t_in, v_in, "Input")
    t_out, v_out = _clean_signal(t_out, v_out, "Output")

    input_estimate = _estimate_channel(t_in, v_in, "Input")
    output_estimate = _estimate_channel(t_out, v_out, "Output")
    f_in = input_estimate["frequency"]
    f_out = output_estimate["frequency"]
    mismatch = abs(f_out - f_in) / max(abs(f_in), abs(f_out), 1e-12)
    if mismatch > max_frequency_mismatch:
        raise ValueError(
            "Channels have different fundamental frequencies "
            f"(input {f_in:.6g} Hz, output {f_out:.6g} Hz). "
            "Verify both probes use the same signal and timebase."
        )
    total_weight = input_estimate["weight"] + output_estimate["weight"]
    if total_weight > 0:
        common_frequency = (
            f_in * input_estimate["weight"] + f_out * output_estimate["weight"]
        ) / total_weight
    else:
        common_frequency = 0.5 * (f_in + f_out)
    reference = min(float(t_in[0]), float(t_out[0]))

    input_harmonics = _harmonic_count(t_in, common_frequency, harmonic_limit)
    output_harmonics = _harmonic_count(t_out, common_frequency, harmonic_limit)
    in_coeff, in_residual_rms, in_complex, in_amps = _sinusoid_fit(
        t_in, v_in, common_frequency, input_harmonics, reference
    )
    out_coeff, out_residual_rms, out_complex, out_amps = _sinusoid_fit(
        t_out, v_out, common_frequency, output_harmonics, reference
    )

    # Match lab.trace convention: s + j*c, angle is output phase - input phase.
    if abs(in_complex) < 1e-15:
        raise ValueError("Input channel has no measurable fundamental at the fitted frequency.")
    transfer = out_complex / in_complex
    gain_linear = float(abs(transfer))
    if gain_linear > 0:
        gain_db = float(20.0 * math.log10(gain_linear))
    else:
        gain_db = -240.0
    phase_rad = float(math.atan2(transfer.imag, transfer.real))
    phase_deg = float(math.degrees(phase_rad))
    omega = 2.0 * math.pi * common_frequency
    period = 1.0 / common_frequency
    time_delay_s = float(-phase_rad / omega)
    delay_mod = time_delay_s % period

    in_amp = abs(in_complex)
    out_amp = abs(out_complex)
    in_thd = (
        100.0 * float(np.linalg.norm(in_coeff[3:]) / max(1e-12, np.linalg.norm(in_coeff[1:3])))
        if input_harmonics > 1
        else 0.0
    )
    out_thd = (
        100.0 * float(np.linalg.norm(out_coeff[3:]) / max(1e-12, np.linalg.norm(out_coeff[1:3])))
        if output_harmonics > 1
        else 0.0
    )
    input_vpp = float(np.ptp(v_in))
    output_vpp = float(np.ptp(v_out))
    input_rms = float(np.sqrt(np.mean(v_in * v_in)))
    output_rms = float(np.sqrt(np.mean(v_out * v_out)))
    # Fit the DC term together with the fundamental/harmonics so partial
    # (non-integer) periods do not bias the reported DC offset.
    input_dc = float(in_coeff[0])
    output_dc = float(out_coeff[0])
    input_ac_rms = float(np.sqrt(np.mean((v_in - np.mean(v_in)) ** 2)))
    output_ac_rms = float(np.sqrt(np.mean((v_out - np.mean(v_out)) ** 2)))

    input_fundamental_rms = in_amp / math.sqrt(2.0)
    output_fundamental_rms = out_amp / math.sqrt(2.0)
    input_model_rms = math.sqrt(
        input_dc * input_dc + 0.5 * math.fsum(value * value for value in in_amps.values())
    )
    output_model_rms = math.sqrt(
        output_dc * output_dc + 0.5 * math.fsum(value * value for value in out_amps.values())
    )
    input_snr_db = 20.0 * math.log10(
        max(input_fundamental_rms, 1e-15) / max(in_residual_rms, 1e-15)
    )
    output_snr_db = 20.0 * math.log10(
        max(output_fundamental_rms, 1e-15) / max(out_residual_rms, 1e-15)
    )

    duration_in = float(t_in[-1] - t_in[0])
    duration_out = float(t_out[-1] - t_out[0])
    cycles_in = common_frequency * duration_in
    cycles_out = common_frequency * duration_out
    min_cycles = min(cycles_in, cycles_out)
    cycles_factor = float(min(1.0, max(0.0, min_cycles / 4.0)))
    frequency_factor = float(
        max(0.0, 1.0 - mismatch / max(float(max_frequency_mismatch), 1e-12))
    )
    snr_factor = min(_snr_factor(input_snr_db), _snr_factor(output_snr_db))
    max_thd = max(in_thd, out_thd)
    distortion_factor = float(max(0.0, 1.0 - max_thd / 50.0))
    confidence = float(
        max(
            0.0,
            min(
                1.0,
                snr_factor
                * cycles_factor
                * frequency_factor
                * (0.5 + 0.5 * distortion_factor),
            ),
        )
    )
    if confidence >= 0.75:
        confidence_label = "high"
    elif confidence >= 0.45:
        confidence_label = "medium"
    else:
        confidence_label = "low"

    warnings = []
    if mismatch > 0.02:
        warnings.append(
            f"Input and output frequencies differ by {100.0 * mismatch:.2f}%."
        )
    if min_cycles < 4:
        warnings.append(
            f"Fewer than four fundamental cycles captured ({min_cycles:.2f}); "
            "frequency and phase uncertainty are higher."
        )
    if max_thd > 10.0:
        warnings.append(
            f"Harmonic distortion is {max_thd:.1f}%; gain and phase may be biased."
        )
    if min(input_snr_db, output_snr_db) < 20.0:
        warnings.append("Signal-to-noise ratio is low on at least one channel.")
    if output_fundamental_rms < 1e-9:
        warnings.append("Output fundamental amplitude is very small; gain may be near the noise floor.")
    if abs(phase_deg) > 170.0:
        warnings.append("Phase is near +/-180 degrees; check polarity and phase wrapping.")

    return {
        "frequency_hz": float(common_frequency),
        "input_frequency_hz": float(f_in),
        "output_frequency_hz": float(f_out),
        "frequency_mismatch_percent": float(100.0 * mismatch),
        "input_vpp_v": input_vpp,
        "output_vpp_v": output_vpp,
        "input_rms_v": input_rms,
        "output_rms_v": output_rms,
        "input_ac_rms_v": input_ac_rms,
        "output_ac_rms_v": output_ac_rms,
        "input_model_rms_v": float(input_model_rms),
        "output_model_rms_v": float(output_model_rms),
        "input_dc_offset_v": input_dc,
        "output_dc_offset_v": output_dc,
        "dc_offset_difference_v": float(output_dc - input_dc),
        "input_fundamental_amplitude_v": float(in_amp),
        "output_fundamental_amplitude_v": float(out_amp),
        "input_fundamental_rms_v": float(input_fundamental_rms),
        "output_fundamental_rms_v": float(output_fundamental_rms),
        "input_thd_percent": float(in_thd),
        "output_thd_percent": float(out_thd),
        "thd_percent": float(max_thd),
        "gain_linear": gain_linear,
        "gain_db": gain_db,
        "phase_deg": phase_deg,
        "phase_rad": phase_rad,
        "time_delay_s": time_delay_s,
        "time_delay_ambiguity_s": float(period),
        "time_delay_ambiguous": True,
        "time_delay_candidates_s": [float(delay_mod), float(delay_mod + period)],
        "confidence": confidence,
        "confidence_label": confidence_label,
        "warnings": warnings,
        "quality": {
            "cycles_input": float(cycles_in),
            "cycles_output": float(cycles_out),
            "min_cycles": float(min_cycles),
            "input_snr_db": float(input_snr_db),
            "output_snr_db": float(output_snr_db),
            "input_residual_rms_v": float(in_residual_rms),
            "output_residual_rms_v": float(out_residual_rms),
            "input_harmonic_count": int(input_harmonics),
            "output_harmonic_count": int(output_harmonics),
            "input_fundamental_phase_deg": float(math.degrees(math.atan2(in_complex.imag, in_complex.real))),
            "output_fundamental_phase_deg": float(math.degrees(math.atan2(out_complex.imag, out_complex.real))),
            "time_delay_principal_limited": True,
        },
    }


def analyze_channels(channel_in, channel_out, **kwargs):
    """Run :func:`analyze_transfer` on two :class:`lab.scope_csv.ScopeChannel` objects."""
    result = analyze_transfer(
        channel_in.time, channel_in.voltage, channel_out.time, channel_out.voltage, **kwargs
    )
    result["input_channel"] = channel_in.name
    result["output_channel"] = channel_out.name
    return result


def analyze_csv_transfer(raw, input_channel, output_channel, **kwargs):
    """Parse a multi-channel CSV and analyze the explicitly selected pair."""
    from . import scope_csv

    pair = scope_csv.read_channel_pair(raw, input_channel, output_channel)
    result = analyze_channels(pair.input, pair.output, **kwargs)
    result["shared_time"] = bool(pair.shared_time)
    return result

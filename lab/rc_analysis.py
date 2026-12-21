"""Analytic single-pole RC low-pass model and checks for the RC preview service.

Public values use SI units throughout: ohms, farads, hertz, seconds, volts, decibels
and degrees. Measurements are compared with closed-form theory using explicit bounds
instead of assuming a fixed example table.
"""

import math

INPUT_VPP = 2.0
NOMINAL_CAPACITANCE_F = 1e-7
TOLERANCE_FRACTION = 0.05
LOWER_FACTOR = 1.0 - TOLERANCE_FRACTION
UPPER_FACTOR = 1.0 + TOLERANCE_FRACTION
CANDIDATE_FREQUENCIES_HZ = (100, 200, 1000, 2000, 5000)
NUMERICAL_EPSILON = 1e-9

# Explicit agreement bounds between the ngspice result and the closed-form model.
# They are wider than the observed numerical error across the supported R/f range
# (220..4700 ohm, 50..5000 Hz) while still rejecting a wrong or damaged trace.
VPP_RELATIVE_BOUND = 0.03
RMS_RELATIVE_BOUND = 0.01
GAIN_DB_BOUND = 0.05
PHASE_DEG_BOUND = 0.25
DRIVE_VPP_RELATIVE_BOUND = 0.02
DRIVE_AMPLITUDE_RELATIVE_BOUND = 0.02
DC_MEAN_ABSOLUTE_BOUND = 0.01
FUNDAMENTAL_AMPLITUDE_RELATIVE_BOUND = 0.02
FUNDAMENTAL_PHASE_DEG_BOUND = 1.0
WAVE_TRACE_RMSE_RELATIVE_BOUND = 0.06
WAVE_TRACE_PEAK_RELATIVE_BOUND = 0.08
DRIVE_TRACE_RMSE_RELATIVE_BOUND = 0.03
DRIVE_TRACE_PEAK_RELATIVE_BOUND = 0.05
SCALAR_RELATIVE_BOUND = 1e-6

UNUSABLE_DETAIL = "The simulator returned unusable RC waveforms; preview is unavailable."
NONSETTLED_DETAIL = "The simulated RC response did not settle; preview is unavailable."
INCONSISTENT_DETAIL = (
    "The simulated RC result failed its analytic consistency check; preview is unavailable."
)


class SimulationError(Exception):
    """A client-safe simulation failure: unusable arrays, nonsettling or mismatch."""


def time_constant(resistance_ohm, capacitance_f):
    return float(resistance_ohm) * float(capacitance_f)


def cutoff_hz(resistance_ohm, capacitance_f):
    return 1.0 / (2.0 * math.pi * time_constant(resistance_ohm, capacitance_f))


def gain_db(resistance_ohm, capacitance_f, frequency_hz):
    ratio = float(frequency_hz) / cutoff_hz(resistance_ohm, capacitance_f)
    return -10.0 * math.log10(1.0 + ratio * ratio)


def phase_deg(resistance_ohm, capacitance_f, frequency_hz):
    ratio = float(frequency_hz) / cutoff_hz(resistance_ohm, capacitance_f)
    return -math.degrees(math.atan(ratio))


def theoretical_output_vpp(
    resistance_ohm, capacitance_f, frequency_hz, input_vpp=INPUT_VPP
):
    ratio = float(frequency_hz) / cutoff_hz(resistance_ohm, capacitance_f)
    return float(input_vpp) / math.sqrt(1.0 + ratio * ratio)


def band(value):
    value = float(value)
    return [value * LOWER_FACTOR, value * UPPER_FACTOR]


def in_band(value, bounds):
    value = float(value)
    lo, hi = float(bounds[0]), float(bounds[1])
    eps = NUMERICAL_EPSILON * max(1.0, abs(lo), abs(hi))
    return lo - eps <= value <= hi + eps


def bands_overlap(first, second):
    a0, a1 = float(first[0]), float(first[1])
    b0, b1 = float(second[0]), float(second[1])
    eps = NUMERICAL_EPSILON * max(1.0, abs(a0), abs(a1), abs(b0), abs(b1))
    return a0 <= b1 + eps and b0 <= a1 + eps


def classify_reading(reading_vpp, input_band, output_band):
    if reading_vpp is None:
        return "preview"
    in_input = in_band(reading_vpp, input_band)
    in_output = in_band(reading_vpp, output_band)
    if in_input and in_output:
        return "inconclusive"
    if in_input:
        return "possible_input"
    if in_output:
        return "consistent"
    return "mismatch"


def suggested_frequency(
    resistance_ohm,
    capacitance_f,
    input_band,
    output_band,
    input_vpp=INPUT_VPP,
):
    """Lowest candidate frequency whose theoretical bands are disjoint, or None."""
    if not bands_overlap(input_band, output_band):
        return None
    for candidate in CANDIDATE_FREQUENCIES_HZ:
        output_vpp = theoretical_output_vpp(
            resistance_ohm, capacitance_f, candidate, input_vpp
        )
        if not bands_overlap(input_band, band(output_vpp)):
            return candidate
    return None


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def _wrap_degrees(angle):
    return (angle + 180.0) % 360.0 - 180.0


def _pairs(raw):
    if not isinstance(raw, (list, tuple)) or len(raw) < 128:
        raise SimulationError(UNUSABLE_DETAIL)
    pairs = []
    previous_time = None
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise SimulationError(UNUSABLE_DETAIL)
        time_s, volts = item
        if not (_finite(time_s) and _finite(volts)):
            raise SimulationError(UNUSABLE_DETAIL)
        time_s = float(time_s)
        volts = float(volts)
        if time_s < 0.0 or abs(volts) > 1e12:
            raise SimulationError(UNUSABLE_DETAIL)
        if previous_time is not None and time_s < previous_time:
            raise SimulationError(UNUSABLE_DETAIL)
        pairs.append([time_s, volts])
        previous_time = time_s
    if pairs[-1][0] <= pairs[0][0]:
        raise SimulationError(UNUSABLE_DETAIL)
    return pairs


def _check(condition):
    if not condition:
        raise SimulationError(INCONSISTENT_DETAIL)


def validate_simulation(sim, resistance_ohm, capacitance_f, frequency_hz):
    """Validate arrays/settlement and compare the result with closed-form theory."""
    if not isinstance(sim, dict):
        raise SimulationError(UNUSABLE_DETAIL)
    if sim.get("settled") is not True:
        raise SimulationError(NONSETTLED_DETAIL)

    drive = _pairs(sim.get("drive"))
    wave = _pairs(sim.get("wave"))
    if len(drive) != len(wave):
        raise SimulationError(UNUSABLE_DETAIL)
    times = []
    drive_values = []
    wave_values = []
    for (td, vd), (tw, vw) in zip(drive, wave, strict=True):
        if abs(td - tw) > 1e-12 * max(1.0, abs(td)):
            raise SimulationError(UNUSABLE_DETAIL)
        times.append(td)
        drive_values.append(vd)
        wave_values.append(vw)

    gain = sim.get("gain")
    phase = sim.get("phase")
    if not (_finite(gain) and _finite(phase)):
        raise SimulationError(UNUSABLE_DETAIL)
    gain = float(gain)
    phase = float(phase)

    output_vpp = max(wave_values) - min(wave_values)
    rms_v = math.sqrt(sum(v * v for v in wave_values) / len(wave_values))
    if "vpp" in sim:
        if not _finite(sim["vpp"]) or not math.isclose(
            output_vpp,
            float(sim["vpp"]),
            rel_tol=SCALAR_RELATIVE_BOUND,
            abs_tol=1e-9,
        ):
            raise SimulationError(UNUSABLE_DETAIL)
    if "rms" in sim:
        if not _finite(sim["rms"]) or not math.isclose(
            rms_v,
            float(sim["rms"]),
            rel_tol=SCALAR_RELATIVE_BOUND,
            abs_tol=1e-9,
        ):
            raise SimulationError(UNUSABLE_DETAIL)

    r = float(resistance_ohm)
    c = float(capacitance_f)
    f = float(frequency_hz)
    fc = cutoff_hz(r, c)
    ratio = f / fc
    expected_gain = -10.0 * math.log10(1.0 + ratio * ratio)
    expected_phase = -math.degrees(math.atan(ratio))
    expected_vpp = INPUT_VPP / math.sqrt(1.0 + ratio * ratio)
    expected_rms = (expected_vpp / 2.0) / math.sqrt(2.0)
    input_peak = INPUT_VPP / 2.0
    output_peak = expected_vpp / 2.0
    input_rms = INPUT_VPP / (2.0 * math.sqrt(2.0))

    _check(abs(output_vpp - expected_vpp) / expected_vpp <= VPP_RELATIVE_BOUND)
    _check(abs(rms_v - expected_rms) / expected_rms <= RMS_RELATIVE_BOUND)
    _check(abs(gain - expected_gain) <= GAIN_DB_BOUND)
    _check(abs(_wrap_degrees(phase - expected_phase)) <= PHASE_DEG_BOUND)
    drive_vpp = max(drive_values) - min(drive_values)
    _check(abs(drive_vpp - INPUT_VPP) / INPUT_VPP <= DRIVE_VPP_RELATIVE_BOUND)
    _check(abs(sum(drive_values) / len(drive_values)) <= DC_MEAN_ABSOLUTE_BOUND)
    _check(abs(sum(wave_values) / len(wave_values)) <= DC_MEAN_ABSOLUTE_BOUND)

    omega = 2.0 * math.pi * f
    cos_wt = [math.cos(omega * t) for t in times]
    sin_wt = [math.sin(omega * t) for t in times]
    count = len(times)
    d_re = 2.0 * sum(v * c for v, c in zip(drive_values, cos_wt, strict=True)) / count
    d_im = -2.0 * sum(v * s for v, s in zip(drive_values, sin_wt, strict=True)) / count
    w_re = 2.0 * sum(v * c for v, c in zip(wave_values, cos_wt, strict=True)) / count
    w_im = -2.0 * sum(v * s for v, s in zip(wave_values, sin_wt, strict=True)) / count
    drive_phasor = complex(d_re, d_im)
    wave_phasor = complex(w_re, w_im)
    drive_amplitude = abs(drive_phasor)
    wave_amplitude = abs(wave_phasor)
    _check(drive_amplitude > 0.0 and wave_amplitude > 0.0)
    _check(
        abs(drive_amplitude - input_peak) / input_peak
        <= FUNDAMENTAL_AMPLITUDE_RELATIVE_BOUND
    )
    _check(
        abs(wave_amplitude - output_peak) / output_peak
        <= FUNDAMENTAL_AMPLITUDE_RELATIVE_BOUND
    )
    transfer = wave_phasor / drive_phasor
    measured_phase = math.degrees(math.atan2(transfer.imag, transfer.real))
    _check(
        abs(_wrap_degrees(measured_phase - expected_phase))
        <= FUNDAMENTAL_PHASE_DEG_BOUND
    )

    analytic_transfer = 1.0 / complex(1.0, ratio)
    wave_residual_sq = 0.0
    wave_residual_max = 0.0
    drive_residual_sq = 0.0
    drive_residual_max = 0.0
    for i in range(count):
        rotation = complex(cos_wt[i], sin_wt[i])
        predicted_drive = (drive_phasor * rotation).real
        predicted_wave = (analytic_transfer * drive_phasor * rotation).real
        drive_error = abs(drive_values[i] - predicted_drive)
        wave_error = abs(wave_values[i] - predicted_wave)
        drive_residual_sq += drive_error * drive_error
        wave_residual_sq += wave_error * wave_error
        drive_residual_max = max(drive_residual_max, drive_error)
        wave_residual_max = max(wave_residual_max, wave_error)
    drive_rmse = math.sqrt(drive_residual_sq / count)
    wave_rmse = math.sqrt(wave_residual_sq / count)
    _check(drive_rmse / input_rms <= DRIVE_TRACE_RMSE_RELATIVE_BOUND)
    _check(drive_residual_max / input_peak <= DRIVE_TRACE_PEAK_RELATIVE_BOUND)
    _check(wave_rmse / expected_rms <= WAVE_TRACE_RMSE_RELATIVE_BOUND)
    _check(wave_residual_max / output_peak <= WAVE_TRACE_PEAK_RELATIVE_BOUND)

    return {
        "drive": drive,
        "wave": wave,
        "output_vpp": float(output_vpp),
        "rms_v": float(rms_v),
        "gain_db": gain,
        "phase_deg": phase,
    }


def build_preview(sim, resistance_ohm, capacitance_f, frequency_hz, reading_vpp=None):
    """Validate one simulation result and return the flat contract snapshot."""
    r = float(resistance_ohm)
    c = float(capacitance_f)
    f = float(frequency_hz)
    metrics = validate_simulation(sim, r, c, f)
    input_band = band(INPUT_VPP)
    output_band = band(metrics["output_vpp"])
    return {
        "resistance_ohm": r,
        "frequency_hz": f,
        "capacitance_f": c,
        "input_vpp": float(INPUT_VPP),
        "output_vpp": metrics["output_vpp"],
        "rms_v": metrics["rms_v"],
        "gain_db": metrics["gain_db"],
        "phase_deg": metrics["phase_deg"],
        "cutoff_hz": cutoff_hz(r, c),
        "input_band": input_band,
        "output_band": output_band,
        "suggested_hz": suggested_frequency(r, c, input_band, output_band),
        "reading_vpp": None if reading_vpp is None else float(reading_vpp),
        "verdict": classify_reading(reading_vpp, input_band, output_band),
        "drive": metrics["drive"],
        "wave": metrics["wave"],
    }

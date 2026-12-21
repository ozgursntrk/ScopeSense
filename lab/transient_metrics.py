"""Engineering metrics extracted from transient waveforms.

Metrics are only computed when the excitation/waveform makes them meaningful:
step/pulse responses for rise/fall/settling/overshoot/damping/ringing/time
constant, and a supplied steady-state reference for steady-state error.  A
pure sinusoidal steady-state run does not masquerade as a step response.
Every unavailable metric is returned as ``None`` with an explicit reason; no
values are fabricated or back-filled from circuit parameters.
"""

from __future__ import annotations

import math

DEFAULT_RISE_BAND = (0.1, 0.9)
DEFAULT_SETTLE_TOLERANCE = 0.02
ONE_MINUS_INV_E = 1.0 - math.exp(-1.0)


def _clean_series(time_points, values, min_points=3):
    if time_points is None or values is None:
        return None, None, "time_points and values are required"
    try:
        times = [float(v) for v in time_points]
        samples = [float(v) for v in values]
    except (TypeError, ValueError):
        return None, None, "waveform arrays must contain numeric values"
    if len(times) != len(samples):
        return None, None, "time_points and values must have identical lengths"
    if len(times) < min_points:
        return None, None, f"at least {min_points} samples are required"
    if not all(math.isfinite(v) for v in times) or not all(
        math.isfinite(v) for v in samples
    ):
        return None, None, "waveform contains non-finite values"
    if any(times[k] <= times[k - 1] for k in range(1, len(times))):
        return None, None, "time_points must be strictly increasing"
    return times, samples, None


def _tail_value(samples, tail_fraction=0.1, minimum=1):
    count = len(samples)
    take = max(minimum, int(math.ceil(count * tail_fraction)))
    return sum(samples[-take:]) / take


def _resolve_levels(times, samples, initial, final):
    init = float(samples[0]) if initial is None else float(initial)
    fin = _tail_value(samples) if final is None else float(final)
    span = fin - init
    scale = max(abs(init), abs(fin), 1.0)
    if not math.isfinite(init) or not math.isfinite(fin):
        return None, None, None, "non-finite initial/final levels"
    if abs(span) <= 1e-12 * scale:
        return None, None, None, "waveform has no resolvable step level change"
    return init, fin, span, None


def _crossing(times, samples, target, start=0, direction=1):
    """First crossing of ``target`` in direction (+1 up, -1 down)."""
    n = len(times)
    for k in range(max(1, start), n):
        v0 = samples[k - 1] - target
        v1 = samples[k] - target
        if direction >= 0:
            if v0 < 0.0 <= v1:
                if v1 == v0:
                    return float(times[k])
                frac = (-v0) / (v1 - v0)
                return float(times[k - 1] + frac * (times[k] - times[k - 1]))
        else:
            if v0 > 0.0 >= v1:
                if v1 == v0:
                    return float(times[k])
                frac = v0 / (v0 - v1)
                return float(times[k - 1] + frac * (times[k] - times[k - 1]))
    return None


def _crossing_occurrences(times, samples, target, start=0):
    """All sign crossings of target after start with linear interpolation."""
    out = []
    for k in range(max(1, start), len(times)):
        a = samples[k - 1] - target
        b = samples[k] - target
        if a == 0.0:
            out.append((float(times[k - 1]), 0))
            continue
        if (a < 0.0 <= b) or (a > 0.0 >= b):
            if b != a:
                frac = -a / (b - a)
                t = times[k - 1] + frac * (times[k] - times[k - 1])
            else:
                t = times[k]
            direction = 1 if b > a else -1
            out.append((float(t), direction))
    return out


def _is_step_like(times, samples, final, span):
    # Reject waveforms that keep oscillating around their tail without a
    # settled plateau (e.g. a steady-state sine); a step response should have
    # a tail whose range is small relative to the step span.
    take = max(3, len(samples) // 10)
    tail = samples[-take:]
    tail_range = max(tail) - min(tail)
    return tail_range <= max(0.2 * abs(span), 1e-9)


def estimate_time_constant(
    time_points,
    values,
    *,
    initial=None,
    final=None,
    fraction=ONE_MINUS_INV_E,
    max_overshoot_fraction=0.02,
):
    """Estimate first-order 63.2% step time constant from a monotonic response."""
    times, samples, error = _clean_series(time_points, values)
    if error:
        return None
    init, fin, span, error = _resolve_levels(times, samples, initial, final)
    if error:
        return None
    direction = 1.0 if span > 0 else -1.0
    # Reject oscillatory/multi-transition responses: response should not
    # overshoot significantly or move opposite the step direction early.
    normalized = [(v - init) / span for v in samples]
    max_progress = max(normalized)
    min_progress = min(normalized)
    if direction > 0:
        if max_progress > 1.0 + max_overshoot_fraction:
            return None
        if min_progress < -0.05:
            return None
    else:
        # normalized still divides by span; progress should be 0..1.
        if max_progress > 1.0 + max_overshoot_fraction:
            return None
        if min_progress < -0.05:
            return None
    if not (0.0 < fraction < 1.0):
        return None
    target = init + fraction * span
    crossing = _crossing(times, samples, target, start=1, direction=int(direction))
    if crossing is None:
        return None
    return float(crossing - times[0])


def estimate_rise_time(
    time_points,
    values,
    *,
    initial=None,
    final=None,
    low_fraction=0.1,
    high_fraction=0.9,
    peak=None,
):
    times, samples, error = _clean_series(time_points, values)
    if error:
        return None
    init = float(samples[0]) if initial is None else float(initial)
    if peak is not None:
        fin = float(peak)
    elif final is not None:
        fin = float(final)
    else:
        fin = _tail_value(samples)
    span = fin - init
    scale = max(abs(init), abs(fin), 1.0)
    if abs(span) <= 1e-12 * scale or span <= 0:
        return None
    if not (0.0 <= low_fraction < high_fraction <= 1.0):
        return None
    low_target = init + low_fraction * span
    high_target = init + high_fraction * span
    t_low = _crossing(times, samples, low_target, start=0, direction=1)
    if t_low is None:
        return None
    start = max(1, min(range(len(times)), key=lambda k: abs(times[k] - t_low)))
    t_high = _crossing(times, samples, high_target, start=start, direction=1)
    if t_high is None or t_high < t_low:
        return None
    return float(t_high - t_low)


def estimate_fall_time(
    time_points,
    values,
    *,
    initial=None,
    final=None,
    high_fraction=0.9,
    low_fraction=0.1,
    start_time=None,
    peak=None,
):
    times, samples, error = _clean_series(time_points, values)
    if error:
        return None
    init = float(samples[0]) if initial is None else float(initial)
    if peak is not None:
        fin = float(peak)
    elif final is not None:
        fin = float(final)
    else:
        fin = _tail_value(samples)
    span = fin - init
    scale = max(abs(init), abs(fin), 1.0)
    if abs(span) <= 1e-12 * scale or span >= 0:
        return None
    if not (0.0 <= low_fraction < high_fraction <= 1.0):
        return None
    # For a downward transition ``low_fraction`` is the first threshold
    # (near the initial high level) and ``high_fraction`` the second threshold
    # (near the final low level); both are crossed downward.
    start_target = init + low_fraction * span
    end_target = init + high_fraction * span
    start_index = 0
    if start_time is not None:
        start_index = max(0, min(range(len(times)), key=lambda k: abs(times[k] - start_time)))
    t_start = _crossing(times, samples, start_target, start=start_index, direction=-1)
    if t_start is None:
        return None
    start_after = max(1, min(range(len(times)), key=lambda k: abs(times[k] - t_start)))
    t_end = _crossing(times, samples, end_target, start=start_after, direction=-1)
    if t_end is None or t_end < t_start:
        return None
    return float(t_end - t_start)


def estimate_settling_time(
    time_points,
    values,
    *,
    initial=None,
    final=None,
    tolerance=0.02,
):
    times, samples, error = _clean_series(time_points, values)
    if error:
        return None
    init, fin, span, error = _resolve_levels(times, samples, initial, final)
    if error:
        return None
    if not (0.0 < tolerance < 1.0):
        return None
    band = tolerance * abs(span)
    last_bad = -1
    for k, value in enumerate(samples):
        if abs(value - fin) > band + 1e-15 * max(1.0, abs(fin)):
            last_bad = k
    if last_bad >= len(times) - 1:
        return None
    if last_bad < 0:
        return float(times[0])
    k = last_bad + 1
    v0, v1 = samples[k - 1] - fin, samples[k] - fin
    if abs(v0) == abs(v1) or v0 * v1 >= 0:
        return float(times[k])
    # Linear interpolate exit from the tolerance band between k-1 and k.
    edge = band if v0 > 0 else -band
    if v1 == v0:
        return float(times[k])
    frac = (edge - v0) / (v1 - v0)
    frac = min(1.0, max(0.0, frac))
    return float(times[k - 1] + frac * (times[k] - times[k - 1]))


def estimate_peak_overshoot(
    time_points,
    values,
    *,
    initial=None,
    final=None,
    allow_undershoot=True,
):
    """Return percent overshoot relative to the step size.

    Only valid for a settled step-like response; returns ``None`` if the
    waveform is still oscillating at the end or has no step change.
    """
    times, samples, error = _clean_series(time_points, values)
    if error:
        return None
    init, fin, span, error = _resolve_levels(times, samples, initial, final)
    if error:
        return None
    if not _is_step_like(times, samples, fin, span):
        return None
    if span > 0:
        extreme = max(samples)
        overshoot = (extreme - fin) / span
    else:
        if not allow_undershoot:
            return None
        extreme = min(samples)
        overshoot = (fin - extreme) / abs(span)
    overshoot = max(0.0, overshoot)
    if overshoot > 0.95:
        return None
    return float(overshoot * 100.0)


def estimate_damping_ratio(
    time_points,
    values,
    *,
    initial=None,
    final=None,
    overshoot_percent=None,
):
    """Estimate second-order damping ratio from positive step overshoot."""
    if overshoot_percent is None:
        overshoot_percent = estimate_peak_overshoot(
            time_points, values, initial=initial, final=final
        )
    if overshoot_percent is None:
        return None
    fraction = float(overshoot_percent) / 100.0
    if fraction <= 1e-4 or fraction >= 0.95:
        return None
    log_os = math.log(fraction)
    denominator = math.sqrt(math.pi * math.pi + log_os * log_os)
    if denominator <= 0:
        return None
    value = -log_os / denominator
    if not math.isfinite(value) or not (0.0 < value < 1.0):
        return None
    return float(value)


def estimate_ringing_frequency(
    time_points,
    values,
    *,
    initial=None,
    final=None,
    min_amplitude_fraction=0.002,
):
    """Estimate damped ringing frequency from final-level crossings."""
    times, samples, error = _clean_series(time_points, values)
    if error:
        return None
    init, fin, span, error = _resolve_levels(times, samples, initial, final)
    if error:
        return None
    if not _is_step_like(times, samples, fin, span):
        return None
    peak_index = (
        max(range(len(samples)), key=samples.__getitem__)
        if span > 0
        else min(range(len(samples)), key=samples.__getitem__)
    )
    if peak_index <= 0:
        return None
    # Track alternating crossings around final after the first peak.
    crossings = _crossing_occurrences(times, samples, fin, start=peak_index)
    # Remove zero-duration duplicates and crossings too close to the final level.
    filtered = []
    for t, direction in crossings:
        if filtered and abs(t - filtered[-1][0]) <= 1e-15:
            continue
        filtered.append((t, direction))
    if len(filtered) < 2:
        return None
    intervals = []
    for k in range(1, len(filtered)):
        dt = filtered[k][0] - filtered[k - 1][0]
        if dt > 0:
            intervals.append(dt)
    if not intervals:
        return None
    # Consecutive crossings of the final level are half a ringing period.
    half_period = sum(intervals) / len(intervals)
    period = 2.0 * half_period
    if period <= 0 or not math.isfinite(period):
        return None
    frequency = 1.0 / period
    return float(frequency) if math.isfinite(frequency) else None


def estimate_steady_state_error(
    time_points,
    values,
    reference_final,
    *,
    tail_fraction=0.1,
):
    times, samples, error = _clean_series(time_points, values)
    if error:
        return None
    try:
        reference = float(reference_final)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(reference):
        return None
    estimate = _tail_value(samples, tail_fraction=tail_fraction)
    return float(abs(estimate - reference))


def _compute_metrics_impl(
    time_points,
    values,
    *,
    output_name=None,
    reference_final=None,
    initial=None,
    final=None,
    circuit_kind=None,
    excitation=None,
    settle_tolerance=DEFAULT_SETTLE_TOLERANCE,
    rise_band=DEFAULT_RISE_BAND,
    energy=None,
):
    times, samples, error = _clean_series(time_points, values, min_points=3)
    if error:
        return {
            "status": "invalid",
            "applicable": False,
            "error": error,
            "reasons": [error],
        }
    excitation = dict(excitation or {})
    kinds = set()
    source_summary = excitation.get("source_kinds")
    if isinstance(source_summary, (list, tuple, set)):
        kinds.update(str(k).lower() for k in source_summary)
    elif isinstance(source_summary, dict):
        kinds.update(str(v.get("kind", "")).lower() for v in source_summary.values())
    elif isinstance(source_summary, str):
        kinds.add(source_summary.lower())
    if not kinds:
        kinds.add("unknown")
    has_step_pulse = bool(kinds & {"step", "pulse", "pwl"})
    has_sine = "sine" in kinds
    # Use the result's output/DC metadata when available.
    if final is None and reference_final is not None:
        final_for_metrics = float(reference_final)
    else:
        final_for_metrics = final
    init_level = float(initial) if initial is not None else float(samples[0])
    final_level = (
        _tail_value(samples) if final_for_metrics is None else float(final_for_metrics)
    )
    span = final_level - init_level
    scale = max(abs(init_level), abs(final_level), 1.0)
    resolvable_span = abs(span) > 1e-12 * scale
    tail_settled = (
        _is_step_like(times, samples, final_level, span) if resolvable_span else False
    )
    step_like = has_step_pulse and not has_sine and resolvable_span and tail_settled
    reasons = {}
    computed = {}
    metrics = {
        key: None
        for key in (
            "time_constant_s",
            "rc_time_constant_s",
            "rl_time_constant_s",
            "rise_time_s",
            "fall_time_s",
            "settling_time_s",
            "peak_overshoot_percent",
            "damping_ratio",
            "ringing_frequency_hz",
            "steady_state_value",
            "steady_state_error",
            "steady_state_relative_error",
            "energy_balance_residual_j",
            "energy_conservation_relative_error",
        )
    }
    metrics["steady_state_value"] = float(final_level)
    # Classify circuit kind from metadata if not supplied.
    kind = str(circuit_kind).lower() if circuit_kind is not None else None
    if kind is None and isinstance(excitation.get("circuit_summary"), dict):
        counts = excitation["circuit_summary"].get("component_counts") or {}
        n_c = int(counts.get("C", 0))
        n_l = int(counts.get("L", 0))
        if n_c == 1 and n_l == 0:
            kind = "rc"
        elif n_l == 1 and n_c == 0:
            kind = "rl"
        elif n_c > 0 and n_l > 0:
            kind = "rlc"
        elif n_c > 1 or n_l > 1:
            kind = "higher_order"
        else:
            kind = "resistive"
    kind = kind or "unknown"
    if not (has_step_pulse or has_sine):
        if kinds == {"dc"}:
            reasons["step_metrics"] = "DC-only excitation has no transient step metrics"
        else:
            reasons["step_metrics"] = "excitation is not a step/pulse response"
    elif has_sine and not has_step_pulse:
        reasons["step_metrics"] = "steady-state sine excitation is periodic, not a step response"
    elif has_sine and has_step_pulse:
        reasons["step_metrics"] = "mixed sine/step excitation is not used for simple step metrics"
    elif "pulse" in kinds and not has_sine and not resolvable_span:
        # A one-shot pulse returns to its initial level, so its rise/fall
        # times are defined relative to the pulse excursion rather than a
        # net step between initial and final levels.
        low_level = init_level
        peak_value = max(samples) if max(samples) > low_level else min(samples)
        peak_span = peak_value - low_level
        if abs(peak_span) <= 1e-12 * scale:
            reasons["step_metrics"] = "pulse waveform has no resolvable excursion"
        else:
            computed_pulse = False
            if peak_span > 0:
                rise = estimate_rise_time(
                    times,
                    samples,
                    initial=low_level,
                    peak=peak_value,
                    low_fraction=rise_band[0],
                    high_fraction=rise_band[1],
                )
                if rise is not None:
                    metrics["rise_time_s"] = rise
                    computed["rise_time_s"] = True
                    computed_pulse = True
                else:
                    reasons["rise_time_s"] = "no pulse rising 10-90% transition resolved"
                peak_index = max(range(len(samples)), key=samples.__getitem__)
                fall = _pulse_fall_time(
                    times,
                    samples,
                    low_level,
                    peak_value,
                    times[peak_index],
                    high_fraction=rise_band[1],
                    low_fraction=rise_band[0],
                )
                if fall is not None:
                    metrics["fall_time_s"] = fall
                    computed["fall_time_s"] = True
                    computed_pulse = True
                else:
                    reasons["fall_time_s"] = "no pulse falling transition resolved"
            else:
                fall = estimate_fall_time(
                    times,
                    samples,
                    initial=low_level,
                    final=peak_value,
                    high_fraction=rise_band[1],
                    low_fraction=rise_band[0],
                )
                if fall is not None:
                    metrics["fall_time_s"] = fall
                    computed["fall_time_s"] = True
                    computed_pulse = True
            for key in (
                "time_constant_s",
                "peak_overshoot_percent",
                "damping_ratio",
                "ringing_frequency_hz",
                "settling_time_s",
            ):
                reasons[key] = "not applicable to a pulse returning to its initial level"
            if not computed_pulse:
                reasons["step_metrics"] = "pulse rise/fall transitions not resolved"
            metrics["_pulse_metrics_applicable"] = computed_pulse
    elif not resolvable_span:
        reasons["step_metrics"] = "waveform does not change between distinct initial/final levels"
    elif not tail_settled:
        reasons["step_metrics"] = "waveform tail is not settled (possible sustained oscillation or too-short run)"
    else:
        # Time constant is meaningful only for first-order RC/RL-like waveforms.
        if kind in ("rc", "rl") and not (kind == "rlc"):
            tc = estimate_time_constant(
                times, samples, initial=init_level, final=final_level
            )
            if tc is not None:
                metrics["time_constant_s"] = tc
                computed["time_constant_s"] = True
                if kind == "rc":
                    metrics["rc_time_constant_s"] = tc
                    computed["rc_time_constant_s"] = True
                elif kind == "rl":
                    metrics["rl_time_constant_s"] = tc
                    computed["rl_time_constant_s"] = True
            else:
                reasons["time_constant_s"] = "response is not a monotonic first-order step"
        else:
            reasons["time_constant_s"] = f"first-order time constant not applicable to circuit kind {kind!r}"
        # Determine pulse vs simple step direction from source kinds.
        is_pulse = "pulse" in kinds and not (kinds - {"pulse", "dc"})
        rise = estimate_rise_time(
            times,
            samples,
            initial=init_level,
            final=final_level,
            low_fraction=rise_band[0],
            high_fraction=rise_band[1],
            peak=max(samples) if is_pulse else None,
        )
        if rise is not None:
            metrics["rise_time_s"] = rise
            computed["rise_time_s"] = True
        else:
            reasons["rise_time_s"] = "no upward 10-90% transition resolved"
        fall = None
        if span < 0:
            fall = estimate_fall_time(
                times,
                samples,
                initial=init_level,
                final=final_level,
                high_fraction=rise_band[1],
                low_fraction=rise_band[0],
            )
        elif is_pulse:
            # Measure the falling edge from the pulse peak to the tail level.
            peak_value = max(samples)
            peak_index = max(range(len(samples)), key=samples.__getitem__)
            peak_time = times[peak_index]
            fall = _pulse_fall_time(
                times, samples, init_level, peak_value, peak_time, high_fraction=rise_band[1], low_fraction=rise_band[0]
            )
        if fall is not None:
            metrics["fall_time_s"] = fall
            computed["fall_time_s"] = True
        else:
            reasons["fall_time_s"] = "no downward transition applicable"
        overshoot = estimate_peak_overshoot(
            times, samples, initial=init_level, final=final_level
        )
        if overshoot is not None:
            metrics["peak_overshoot_percent"] = overshoot
            computed["peak_overshoot_percent"] = True
            if overshoot > 0.05:
                damping = estimate_damping_ratio(
                    times,
                    samples,
                    initial=init_level,
                    final=final_level,
                    overshoot_percent=overshoot,
                )
                if damping is not None:
                    metrics["damping_ratio"] = damping
                    computed["damping_ratio"] = True
                else:
                    reasons["damping_ratio"] = "overshoot not in identifiable second-order range"
            else:
                reasons["damping_ratio"] = "no significant overshoot; damping ratio not identifiable from step response"
        else:
            reasons["peak_overshoot_percent"] = "step overshoot not resolvable"
        ringing = estimate_ringing_frequency(
            times, samples, initial=init_level, final=final_level
        )
        if ringing is not None:
            metrics["ringing_frequency_hz"] = ringing
            computed["ringing_frequency_hz"] = True
        else:
            reasons["ringing_frequency_hz"] = "no sustained post-step ringing crossings"
        settle = estimate_settling_time(
            times,
            samples,
            initial=init_level,
            final=final_level,
            tolerance=settle_tolerance,
        )
        if settle is not None:
            metrics["settling_time_s"] = settle
            computed["settling_time_s"] = True
        else:
            reasons["settling_time_s"] = "waveform does not settle within the observed window"
    # Steady-state error relative to supplied reference (step or DC only).
    if reference_final is not None:
        if has_sine and not has_step_pulse:
            reasons["steady_state_error"] = "periodic sine response has no DC steady-state error metric"
        elif not resolvable_span and kinds != {"dc"}:
            reasons["steady_state_error"] = "waveform has no resolvable final level"
        else:
            ref = float(reference_final)
            if not math.isfinite(ref):
                reasons["steady_state_error"] = "reference_final is not finite"
            else:
                estimate = _tail_value(samples)
                metrics["steady_state_value"] = estimate
                signed_error = estimate - ref
                absolute_error = abs(signed_error)
                metrics["steady_state_error"] = absolute_error
                denom = max(abs(ref), 1.0)
                metrics["steady_state_relative_error"] = absolute_error / denom
                metrics["steady_state_signed_error"] = signed_error
                computed["steady_state_error"] = True
    else:
        reasons["steady_state_error"] = "no reference_final supplied"
    # Energy metrics from the transient result summary.
    if isinstance(energy, dict):
        residual = energy.get("energy_balance_residual_j")
        relative = energy.get("energy_balance_relative_error")
        if residual is not None:
            metrics["energy_balance_residual_j"] = float(residual)
            computed["energy_balance_residual_j"] = True
        if relative is not None:
            metrics["energy_conservation_relative_error"] = float(relative)
            computed["energy_conservation_relative_error"] = True
    pulse_applicable = bool(metrics.pop("_pulse_metrics_applicable", False))
    return {
        "status": "ok",
        "applicable": bool(
            step_like
            or pulse_applicable
            or (reference_final is not None and not has_sine)
        ),
        "time_points_count": len(times),
        "output": output_name,
        "circuit_kind": kind,
        "excitation_kinds": sorted(kinds),
        "initial_value": init_level,
        "steady_state_value": metrics["steady_state_value"],
        "step_like": bool(step_like),
        "settle_tolerance": float(settle_tolerance),
        "computed": computed,
        "reasons": reasons,
        "metrics": dict(metrics),
        **metrics,
    }


def _pulse_fall_time(times, samples, low_level, high_level, start_time, *, high_fraction=0.9, low_fraction=0.1):
    span = high_level - low_level
    if abs(span) <= 1e-12 * max(abs(low_level), abs(high_level), 1.0):
        return None
    target_high = low_level + high_fraction * span
    target_low = low_level + low_fraction * span
    start_index = max(0, min(range(len(times)), key=lambda k: abs(times[k] - start_time)))
    t_high = _crossing(times, samples, target_high, start=start_index, direction=-1)
    if t_high is None:
        return None
    next_index = max(1, min(range(len(times)), key=lambda k: abs(times[k] - t_high)))
    t_low = _crossing(times, samples, target_low, start=next_index, direction=-1)
    if t_low is None or t_low < t_high:
        return None
    return float(t_low - t_high)


def compute_transient_metrics(
    result,
    *,
    output=None,
    reference_final=None,
    initial=None,
    final=None,
    circuit_kind=None,
    excitation=None,
    settle_tolerance=DEFAULT_SETTLE_TOLERANCE,
    rise_band=DEFAULT_RISE_BAND,
):
    """Compute applicable engineering metrics from a transient result mapping."""
    if not isinstance(result, dict):
        return {
            "status": "invalid",
            "applicable": False,
            "reasons": ["result must be a transient result mapping"],
        }
    if result.get("status") != "solved":
        return {
            "status": "invalid",
            "applicable": False,
            "reasons": [f"transient result status is {result.get('status')!r}, not 'solved'"],
        }
    time_points = result.get("time_points")
    values = None
    output_name = output
    if output is None:
        values = result.get("output_voltage")
        spec = result.get("output_specification") or {}
        output_name = (
            f"{spec.get('plus', '?')}-{spec.get('minus', '0')}" if spec else "output"
        )
    else:
        if isinstance(output, str):
            node = output.strip().lower()
            node_voltages = result.get("node_voltages") or {}
            if node in node_voltages:
                values = node_voltages[node]
            else:
                values = (result.get("branch_currents") or {}).get(output.upper())
                output_name = output
        elif isinstance(output, dict):
            node_voltages = result.get("node_voltages") or {}
            plus = str(output.get("plus", output.get("node", ""))).strip().lower()
            minus = str(output.get("minus", output.get("reference", "0"))).strip().lower()
            if plus in node_voltages and minus in node_voltages:
                values = [
                    float(a) - float(b)
                    for a, b in zip(node_voltages[plus], node_voltages[minus])
                ]
        elif isinstance(output, (list, tuple)) and len(output) == 2:
            node_voltages = result.get("node_voltages") or {}
            plus, minus = str(output[0]).lower(), str(output[1]).lower()
            if plus in node_voltages and minus in node_voltages:
                values = [
                    float(a) - float(b)
                    for a, b in zip(node_voltages[plus], node_voltages[minus])
                ]
    if values is None:
        return {
            "status": "invalid",
            "applicable": False,
            "reasons": ["no output waveform available for metrics"],
        }
    excitation_data = dict(excitation or {})
    excitation_data.setdefault("source_kinds", result.get("source_summary") or {})
    excitation_data.setdefault("circuit_summary", result.get("circuit_summary") or {})
    return _compute_metrics_impl(
        time_points,
        values,
        output_name=output_name,
        reference_final=reference_final,
        initial=initial,
        final=final,
        circuit_kind=circuit_kind,
        excitation=excitation_data,
        settle_tolerance=settle_tolerance,
        rise_band=rise_band,
        energy=result.get("energy"),
    )


def analyze_waveform(
    time_points,
    values,
    *,
    initial=None,
    final=None,
    reference_final=None,
    circuit_kind=None,
    excitation=None,
    output=None,
    settle_tolerance=DEFAULT_SETTLE_TOLERANCE,
    rise_band=DEFAULT_RISE_BAND,
    energy=None,
):
    """Compute metrics directly from waveforms without a full result mapping."""
    return _compute_metrics_impl(
        time_points,
        values,
        output_name=output,
        reference_final=reference_final,
        initial=initial,
        final=final,
        circuit_kind=circuit_kind,
        excitation=excitation,
        settle_tolerance=settle_tolerance,
        rise_band=rise_band,
        energy=energy,
    )


# Common aliases.
analyze_transient = compute_transient_metrics
extract_transient_metrics = compute_transient_metrics

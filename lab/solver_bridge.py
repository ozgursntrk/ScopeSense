"""Bridge utilities between the independent linear solvers and UI Bode engine.

The existing AC solver API is not changed.  This module converts AC sweep
results into the row/mapping contract consumed by the experimental Bode
engine (``lab.experimental_bode._extract_simulation`` on its own branch:
either ``{"frequency_hz", "gain_db", "phase_deg"}`` mappings or rows of
``[frequency, gain_db, phase_deg]``).

Conversion is deliberately conservative:

* failed/invalid frequency points are reported, never skipped silently;
* undefined phase and zero/near-zero magnitude points are reported, never
  assigned an arbitrary phase or ``-inf`` dB;
* numerical instability (failed numerical status or ill-conditioned solved
  points unless explicitly allowed) is reported;
* any exclusion makes the conversion incomplete and the interpolator-ready
  arrays are withheld so downstream interpolation cannot bridge a missing
  point.
"""

from __future__ import annotations

import math

AC_BODE_BRIDGE_SCHEMA = "scopesense.ac_bode_bridge/1"


def _finite_number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _issue(code, message, severity="error", category="bode_bridge", **extra):
    item = {
        "code": code,
        "message": str(message),
        "severity": severity,
        "category": category,
    }
    for key, value in extra.items():
        if value is not None:
            item[key] = value
    return item


def _empty_conversion(status="invalid", **updates):
    result = {
        "schema": AC_BODE_BRIDGE_SCHEMA,
        "analysis": "ac_bode_bridge",
        "status": status,
        "supported": False,
        "ok": False,
        "complete": False,
        "usable_for_bode_interpolation": False,
        "no_interpolation": True,
        "input_point_count": 0,
        "valid_point_count": 0,
        "excluded_point_count": 0,
        "excluded_points": [],
        "missing_indices": [],
        "valid_points": [],
        "partial_rows": [],
        "simulation": None,
        "warnings": [],
        "issues": [],
        "errors": [],
        "reasons": [],
    }
    result.update(updates)
    return result


def _point_reasons(point, frequency, gain, phase, *, allow_ill_conditioned):
    reasons = []
    warnings = []
    if point is not None:
        if not isinstance(point, dict):
            reasons.append("malformed_point")
        else:
            point_status = point.get("status")
            if point_status != "solved":
                reasons.append("failed_frequency_point")
                if point_status in (
                    "numerical_error",
                    "numerical_instability",
                    "resource_limit",
                ):
                    reasons.append("numerical_instability")
            conditions = point.get("conditions") or {}
            numerical_status = conditions.get("numerical_status")
            if numerical_status in (
                "numerical_error",
                "numerical_instability",
                "singular",
            ):
                if "numerical_instability" not in reasons:
                    reasons.append("numerical_instability")
            if (
                numerical_status == "ill_conditioned"
                or bool(conditions.get("ill_conditioned"))
            ):
                if not allow_ill_conditioned:
                    reasons.append("ill_conditioned")
                else:
                    warnings.append(
                        f"Point at {frequency!r} Hz is ill-conditioned but was "
                        "explicitly included with allow_ill_conditioned=True."
                    )
            if point.get("magnitude") is not None:
                magnitude = _finite_number(point.get("magnitude"))
                if magnitude is not None and magnitude <= 0.0:
                    reasons.append("zero_magnitude")
            output = point.get("output_voltage")
            if isinstance(output, dict) and output.get("magnitude") is not None:
                out_mag = _finite_number(output.get("magnitude"))
                if out_mag is not None and out_mag <= 0.0:
                    if "zero_magnitude" not in reasons:
                        reasons.append("zero_magnitude")
            transfer = point.get("transfer_function")
            if isinstance(transfer, dict):
                if transfer.get("phase_valid") is False and phase is None:
                    if "undefined_phase" not in reasons:
                        reasons.append("undefined_phase")
    if frequency is None or frequency <= 0.0:
        reasons.append("invalid_frequency")
    if gain is None:
        if "zero_magnitude" not in reasons:
            reasons.append("missing_gain")
    if phase is None:
        if "undefined_phase" not in reasons:
            reasons.append("undefined_phase")
    return reasons, warnings, (point if isinstance(point, dict) else None)


def ac_result_to_bode_point(result, index=None):
    """Convert one AC result (single result or sweep point) into a diagnostic point.

    The returned mapping contains ``frequency_hz``, ``gain_db``, ``phase_deg``,
    ``valid`` and explicit ``reasons`` when a value cannot be represented in a
    finite Bode table.
    """
    if not isinstance(result, dict):
        return {
            "index": index,
            "frequency_hz": None,
            "gain_db": None,
            "phase_deg": None,
            "valid": False,
            "reasons": ["malformed_result"],
            "warnings": [],
            "status": "invalid",
            "conditions": {},
        }
    frequency = _finite_number(
        result.get("frequency_hz",
                   (result.get("output_specification") or {}).get("frequency_hz"))
    )
    if frequency is None and isinstance(result.get("points"), list) and result["points"]:
        pass
    magnitude = _finite_number(result.get("magnitude"))
    if magnitude is None:
        output = result.get("output_voltage")
        if isinstance(output, dict):
            magnitude = _finite_number(output.get("magnitude"))
    gain = _finite_number(result.get("gain_db"))
    if gain is None and result.get("transfer_function") is not None:
        transfer = result.get("transfer_function")
        if isinstance(transfer, dict):
            gain = _finite_number(transfer.get("gain_db"))
    if gain is None and magnitude is not None and magnitude > 0.0:
        try:
            computed = 20.0 * math.log10(magnitude)
        except ValueError:
            computed = None
        gain = _finite_number(computed)
    phase = _finite_number(result.get("phase_deg"))
    if phase is None and isinstance(result.get("transfer_function"), dict):
        phase = _finite_number(result["transfer_function"].get("phase_deg"))
    if phase is None:
        output = result.get("output_voltage")
        if isinstance(output, dict):
            phase = _finite_number(output.get("phase_deg"))
    if phase is None and magnitude is None:
        # Phase is undefined for zero/near-zero output; keep explicit reason.
        pass
    reasons, warnings, _point = _point_reasons(
        result, frequency, gain, phase, allow_ill_conditioned=False
    )
    if magnitude is not None and magnitude <= 0.0:
        if "zero_magnitude" not in reasons:
            reasons.append("zero_magnitude")
    return {
        "index": index,
        "frequency_hz": frequency,
        "gain_db": gain,
        "phase_deg": phase,
        "magnitude": magnitude,
        "valid": not reasons,
        "reasons": reasons,
        "warnings": warnings,
        "status": result.get("status", "invalid"),
        "conditions": dict(result.get("conditions") or {}),
        "output_voltage": result.get("output_voltage"),
    }


def ac_sweep_to_bode(sweep, *, allow_ill_conditioned=False):
    """Convert an AC sweep result into a conservative Bode integration payload.

    On a complete, finite, strictly increasing sweep the returned mapping
    supplies ``frequency_hz``, ``gain_db`` and ``phase_deg`` arrays (and
    ``simulation`` with the same arrays) that can be passed directly to
    ``experimental_bode._extract_simulation`` as a mapping.  ``rows`` is also
    available for callers using the ``[frequency, gain_db, phase_deg]`` row
    contract.

    If any point is failed, missing, zero-magnitude, has undefined phase,
    or is numerically unstable/ill-conditioned (unless explicitly allowed),
    the conversion is marked ``ok=False``/``complete=False`` with explicit
    ``excluded_points`` and ``missing_indices``; top-level interpolator arrays
    and ``simulation`` are withheld (``None``) so no gap can be interpolated
    silently.  No point is ever fabricated or interpolated.
    """
    if not isinstance(sweep, dict):
        issue = _issue(
            "invalid_sweep",
            "AC sweep conversion expects a sweep result mapping.",
        )
        return _empty_conversion(
            status="invalid",
            issues=[issue],
            errors=[issue],
            reasons=[issue["message"]],
            warnings=[issue["message"]],
        )
    analysis = sweep.get("analysis")
    if analysis not in (None, "ac_frequency_sweep"):
        issue = _issue(
            "invalid_analysis",
            f"Expected an AC frequency sweep, got analysis={analysis!r}.",
        )
        return _empty_conversion(
            status="invalid",
            issues=[issue],
            errors=[issue],
            reasons=[issue["message"]],
            warnings=[issue["message"]],
        )
    top_status = sweep.get("status", "solved")
    if top_status in ("invalid", "unsupported"):
        issue = _issue(
            f"sweep_{top_status}",
            f"AC sweep top-level status is {top_status!r}; no Bode points are usable.",
        )
        return _empty_conversion(
            status=top_status,
            supported=top_status == "unsupported",
            issues=[issue],
            errors=[issue] if top_status == "invalid" else [],
            reasons=[issue["message"]],
            warnings=[issue["message"]],
        )

    frequencies = sweep.get("frequencies_hz")
    gains = sweep.get("gains_db")
    phases = sweep.get("phases_deg")
    points = sweep.get("points")
    if frequencies is None or gains is None or phases is None:
        issue = _issue(
            "missing_sweep_arrays",
            "AC sweep conversion requires frequencies_hz, gains_db and phases_deg.",
        )
        return _empty_conversion(
            status="invalid",
            issues=[issue],
            errors=[issue],
            reasons=[issue["message"]],
            warnings=[issue["message"]],
        )
    try:
        frequency_list = list(frequencies)
        gain_list = list(gains)
        phase_list = list(phases)
    except TypeError:
        issue = _issue(
            "invalid_sweep_arrays",
            "frequencies_hz, gains_db and phases_deg must be iterable.",
        )
        return _empty_conversion(
            status="invalid",
            issues=[issue],
            errors=[issue],
            reasons=[issue["message"]],
            warnings=[issue["message"]],
        )
    count = len(frequency_list)
    if len(gain_list) != count or len(phase_list) != count:
        issue = _issue(
            "length_mismatch",
            "frequencies_hz, gains_db and phases_deg must have identical lengths "
            f"({len(frequency_list)}, {len(gain_list)}, {len(phase_list)}).",
        )
        return _empty_conversion(
            status="invalid",
            input_point_count=count,
            issues=[issue],
            errors=[issue],
            reasons=[issue["message"]],
            warnings=[issue["message"]],
        )
    if count == 0:
        issue = _issue("empty_sweep", "AC sweep contains no frequency points.")
        return _empty_conversion(
            status="invalid",
            issues=[issue],
            errors=[issue],
            reasons=[issue["message"]],
            warnings=[issue["message"]],
        )
    if points is not None:
        if not isinstance(points, list):
            issue = _issue(
                "invalid_points",
                "AC sweep points must be a list when supplied.",
            )
            return _empty_conversion(
                status="invalid",
                input_point_count=count,
                issues=[issue],
                errors=[issue],
                reasons=[issue["message"]],
                warnings=[issue["message"]],
            )
        if len(points) != count:
            issue = _issue(
                "length_mismatch",
                f"points length {len(points)} does not match sweep arrays length {count}.",
            )
            return _empty_conversion(
                status="invalid",
                input_point_count=count,
                issues=[issue],
                errors=[issue],
                reasons=[issue["message"]],
                warnings=[issue["message"]],
            )
    else:
        points = [None] * count

    valid_points = []
    excluded_points = []
    missing_indices = []
    warnings = []
    issues = []
    previous_frequency = None
    order_valid = True
    for index in range(count):
        f_raw = frequency_list[index]
        g_raw = gain_list[index]
        p_raw = phase_list[index]
        frequency = _finite_number(f_raw)
        gain = _finite_number(g_raw)
        phase = _finite_number(p_raw)
        point = points[index]
        reasons, point_warnings, point_dict = _point_reasons(
            point, frequency, gain, phase, allow_ill_conditioned=allow_ill_conditioned
        )
        warnings.extend(point_warnings)
        if frequency is not None:
            if previous_frequency is not None and frequency <= previous_frequency:
                order_valid = False
            previous_frequency = frequency
        if reasons:
            excluded = {
                "index": index,
                "frequency_hz": frequency,
                "gain_db": gain,
                "phase_deg": phase,
                "reasons": sorted(set(reasons)),
                "status": (point_dict or {}).get("status"),
                "conditions": dict((point_dict or {}).get("conditions") or {}),
            }
            excluded_points.append(excluded)
            missing_indices.append(index)
        else:
            valid_points.append(
                {
                    "index": index,
                    "frequency_hz": frequency,
                    "gain_db": gain,
                    "phase_deg": phase,
                }
            )
    if not order_valid:
        issue = _issue(
            "invalid_frequency_order",
            "AC sweep frequencies must be finite, positive, unique and strictly increasing.",
        )
        issues.append(issue)
        warnings.append(issue["message"])

    complete = (
        not excluded_points
        and not issues
        and len(valid_points) == count
        and count >= 2
    )
    if not order_valid:
        status = "invalid"
    elif len(valid_points) < 2 and not excluded_points:
        status = "insufficient_points"
    elif complete:
        status = "ok"
    elif not valid_points:
        status = "invalid"
    else:
        status = "incomplete"
    if count < 2 and not excluded_points:
        issue = _issue(
            "insufficient_points",
            "At least two complete AC points are required for Bode simulation rows.",
        )
        issues.append(issue)
        warnings.append(issue["message"])
    if excluded_points:
        issue = _issue(
            "incomplete_sweep",
            "AC sweep conversion excluded "
            f"{len(excluded_points)} point(s); gaps are reported and not interpolated.",
            severity="warning",
        )
        issues.append(issue)
        warnings.append(issue["message"])

    result = _empty_conversion(
        status=status,
        supported=True,
        ok=complete,
        complete=complete,
        usable_for_bode_interpolation=complete,
        input_point_count=count,
        valid_point_count=len(valid_points),
        excluded_point_count=len(excluded_points),
        excluded_points=excluded_points,
        missing_indices=missing_indices,
        valid_points=valid_points,
        partial_rows=[
            [p["frequency_hz"], p["gain_db"], p["phase_deg"]] for p in valid_points
        ],
        warnings=warnings,
        issues=issues,
        errors=[],
        reasons=[item["message"] for item in issues],
        source_sweep_status=top_status,
        allow_ill_conditioned=bool(allow_ill_conditioned),
    )
    if complete:
        f_array = [p["frequency_hz"] for p in valid_points]
        g_array = [p["gain_db"] for p in valid_points]
        p_array = [p["phase_deg"] for p in valid_points]
        simulation = {
            "frequency_hz": list(f_array),
            "gain_db": list(g_array),
            "phase_deg": list(p_array),
        }
        result.update(
            frequency_hz=f_array,
            gain_db=g_array,
            phase_deg=p_array,
            rows=[
                [p["frequency_hz"], p["gain_db"], p["phase_deg"]]
                for p in valid_points
            ],
            simulation=simulation,
        )
    else:
        # Do not expose interpolator-ready arrays for incomplete sweeps.
        result["simulation"] = None
    return result


def bode_rows_from_ac_sweep(sweep, *, allow_ill_conditioned=False, require_complete=True):
    """Return validated ``[frequency, gain_db, phase_deg]`` rows.

    With ``require_complete=True`` (default), raises ``ValueError`` if the swap
    contains failed/missing/zero/undefined/ill-conditioned points instead of
    returning a partial table that an interpolator could bridge.
    """
    conversion = ac_sweep_to_bode(
        sweep, allow_ill_conditioned=allow_ill_conditioned
    )
    if require_complete and not conversion["complete"]:
        reasons = conversion.get("reasons") or ["incomplete AC sweep"]
        raise ValueError("; ".join(str(item) for item in reasons))
    return conversion.get("rows", [])


# Common aliases used by callers integrating the Bode engine.
bode_from_ac_sweep = ac_sweep_to_bode
bode_simulation_from_ac_sweep = ac_sweep_to_bode
convert_ac_sweep_to_bode = ac_sweep_to_bode
ac_sweep_to_bode_rows = bode_rows_from_ac_sweep


def _wrap_phase_deg(angle):
    return float((float(angle) + 180.0) % 360.0 - 180.0)


def _series_for_output(result, output=None):
    """Return (label, values) for a node/branch/differential output."""
    if not isinstance(result, dict):
        return None, None
    if output is None:
        values = result.get("output_voltage")
        spec = result.get("output_specification") or {}
        label = (
            f"{spec.get('plus', '?')}-{spec.get('minus', '0')}"
            if spec
            else "output"
        )
        return (label, list(values)) if values is not None else (None, None)
    node_voltages = result.get("node_voltages") or {}
    if isinstance(output, str):
        node = output.strip().lower()
        if node in node_voltages:
            return node, list(node_voltages[node])
        branch = (result.get("branch_currents") or {}).get(output.strip().upper())
        if branch is not None:
            return output.strip().upper(), list(branch)
        return None, None
    if isinstance(output, dict):
        plus = str(output.get("plus", output.get("node", ""))).strip().lower()
        minus = str(output.get("minus", output.get("reference", "0"))).strip().lower()
        if plus in node_voltages and minus in node_voltages:
            return f"{plus}-{minus}", [
                float(a) - float(b)
                for a, b in zip(node_voltages[plus], node_voltages[minus])
            ]
        return None, None
    if isinstance(output, (list, tuple)) and len(output) == 2:
        plus, minus = str(output[0]).strip().lower(), str(output[1]).strip().lower()
        if plus in node_voltages and minus in node_voltages:
            return f"{plus}-{minus}", [
                float(a) - float(b)
                for a, b in zip(node_voltages[plus], node_voltages[minus])
            ]
    return None, None


def measure_sine_phasor(
    time_points,
    values,
    frequency,
    *,
    start_time=None,
    end_time=None,
    fit_dc=True,
):
    """Measure a sinusoidal phasor with the AC convention Re{V exp(jwt)}.

    A linear least-squares fit of ``v(t) = dc + A cos(wt) + B sin(wt)`` is
    used on the selected (possibly non-uniform) samples; the complex phasor is
    ``A - jB``.  The returned residual diagnostics make poor fits visible.
    Missing/insufficient samples are reported, not extrapolated.
    """
    frequency = _finite_number(frequency)
    if frequency is None or frequency <= 0.0:
        return {
            "status": "invalid",
            "valid": False,
            "frequency_hz": frequency,
            "reasons": ["frequency must be finite and strictly positive"],
        }
    try:
        times = [float(v) for v in time_points]
        samples = [float(v) for v in values]
    except (TypeError, ValueError):
        return {
            "status": "invalid",
            "valid": False,
            "frequency_hz": frequency,
            "reasons": ["time_points and values must be numeric sequences"],
        }
    if len(times) != len(samples):
        return {
            "status": "invalid",
            "valid": False,
            "frequency_hz": frequency,
            "reasons": ["time_points and values must have identical lengths"],
        }
    if start_time is not None:
        start_value = _finite_number(start_time)
        if start_value is None:
            return {
                "status": "invalid",
                "valid": False,
                "frequency_hz": frequency,
                "reasons": ["start_time must be finite"],
            }
    else:
        start_value = None
    end_value = _finite_number(end_time) if end_time is not None else None
    selected_t = []
    selected_v = []
    for t, v in zip(times, samples):
        if not (math.isfinite(t) and math.isfinite(v)):
            return {
                "status": "invalid",
                "valid": False,
                "frequency_hz": frequency,
                "reasons": ["selected waveform contains non-finite values"],
            }
        if start_value is not None and t < start_value:
            continue
        if end_value is not None and t > end_value:
            continue
        selected_t.append(t)
        selected_v.append(v)
    if len(selected_t) < 4:
        return {
            "status": "insufficient_samples",
            "valid": False,
            "frequency_hz": frequency,
            "sample_count": len(selected_t),
            "reasons": ["at least four samples are required for sine phasor fitting"],
        }
    if any(selected_t[k] <= selected_t[k - 1] for k in range(1, len(selected_t))):
        return {
            "status": "invalid",
            "valid": False,
            "frequency_hz": frequency,
            "sample_count": len(selected_t),
            "reasons": ["selected time points must be strictly increasing"],
        }
    duration = selected_t[-1] - selected_t[0]
    period = 1.0 / frequency
    cycles = duration / period
    omega = 2.0 * math.pi * frequency
    import numpy as np

    if fit_dc:
        design = np.column_stack(
            [
                np.ones(len(selected_t)),
                np.cos(omega * np.asarray(selected_t)),
                np.sin(omega * np.asarray(selected_t)),
            ]
        )
    else:
        design = np.column_stack(
            [
                np.cos(omega * np.asarray(selected_t)),
                np.sin(omega * np.asarray(selected_t)),
            ]
        )
    condition = None
    try:
        sv = np.linalg.svd(design, compute_uv=False)
        if len(sv) and sv[-1] > 0:
            condition = float(sv[0] / sv[-1])
        if condition is None or not math.isfinite(condition) or condition > 1e12:
            return {
                "status": "ill_conditioned",
                "valid": False,
                "frequency_hz": frequency,
                "sample_count": len(selected_t),
                "window_duration_s": duration,
                "cycles": cycles,
                "condition_number": condition,
                "reasons": [
                    "sine fit design matrix is rank-deficient/ill-conditioned; "
                    "use more samples or a longer window"
                ],
            }
        coeffs, _residuals, _rank, _sv = np.linalg.lstsq(
            design, np.asarray(selected_v), rcond=None
        )
        fitted = design @ coeffs
        residual = np.asarray(selected_v) - fitted
        rms_residual = float(math.sqrt(float(np.mean(residual * residual))))
        signal_rms = float(math.sqrt(float(np.mean(np.asarray(selected_v) ** 2))))
        if fit_dc:
            dc_offset = float(coeffs[0])
            a_coeff = float(coeffs[1])
            b_coeff = float(coeffs[2])
        else:
            dc_offset = 0.0
            a_coeff = float(coeffs[0])
            b_coeff = float(coeffs[1])
    except (np.linalg.LinAlgError, ValueError) as ex:
        return {
            "status": "numerical_error",
            "valid": False,
            "frequency_hz": frequency,
            "reasons": [f"sine phasor least-squares fit failed: {ex}"],
        }
    real = a_coeff
    imag = -b_coeff
    magnitude = math.hypot(real, imag)
    phase = math.degrees(math.atan2(imag, real)) if magnitude > 0 else None
    relative_error = rms_residual / signal_rms if signal_rms > 0 else rms_residual
    warnings = []
    if cycles < 0.5:
        warnings.append(
            f"phasor fit window covers only {cycles:.3g} cycles; gain/phase may be biased"
        )
    if relative_error > 0.05:
        warnings.append(
            f"phasor fit residual is {relative_error:.3g} of signal RMS; waveform may not be sinusoidal or may still contain transient"
        )
    return {
        "status": "ok",
        "valid": True,
        "frequency_hz": frequency,
        "time_start": float(selected_t[0]),
        "time_end": float(selected_t[-1]),
        "window_duration_s": float(duration),
        "cycles": float(cycles),
        "sample_count": len(selected_t),
        "dc_offset": dc_offset,
        "cos_coefficient": a_coeff,
        "sin_coefficient": b_coeff,
        "real": float(real),
        "imag": float(imag),
        "magnitude": float(magnitude),
        "phase_deg": phase,
        "phasor": {
            "real": float(real),
            "imag": float(imag),
            "magnitude": float(magnitude),
            "phase_deg": phase,
        },
        "rms_residual": rms_residual,
        "signal_rms": signal_rms,
        "relative_fit_error": float(relative_error),
        "condition_number": condition,
        "warnings": warnings,
    }


def source_sine_phasor(source_summary, frequency, *, source=None):
    """Derive the steady-state AC phasor of a SIN source from its summary.

    Uses the AC convention ``Re{V exp(jwt)}``.  A SPICE ``SIN(vo va f ...)``
    time waveform is ``vo + va sin(wt + phase)`` so its phasor is
    ``va exp(j(phase - 90 deg - w*delay))``.  Damped or frequency-mismatched
    sources are rejected rather than pretending to be periodic steady state.
    """
    frequency = _finite_number(frequency)
    if frequency is None or frequency <= 0.0:
        return {
            "status": "invalid",
            "valid": False,
            "reasons": ["frequency must be finite and strictly positive"],
        }
    if source is not None and isinstance(source_summary, dict) and source in source_summary:
        entry = source_summary[source]
    elif source is not None and isinstance(source_summary, dict):
        entry = None
        for key, value in source_summary.items():
            if str(key).upper() == str(source).upper():
                entry = value
                break
    elif isinstance(source_summary, dict):
        if "kind" in source_summary:
            entry = source_summary
        else:
            # Choose the sole sine source if unambiguous.
            sine_entries = [
                (k, v)
                for k, v in source_summary.items()
                if isinstance(v, dict) and str(v.get("kind", "")).lower() == "sine"
            ]
            if len(sine_entries) == 1:
                source = sine_entries[0][0]
                entry = sine_entries[0][1]
            else:
                entry = None
    else:
        entry = None
    if not isinstance(entry, dict) or str(entry.get("kind", "")).lower() != "sine":
        return {
            "status": "unsupported_source",
            "valid": False,
            "source": source,
            "frequency_hz": frequency,
            "reasons": ["selected source is not a steady-state SIN source"],
        }
    params = entry.get("params") or {}
    try:
        amplitude = float(params.get("amplitude", 0.0))
        source_freq = float(params.get("frequency", 0.0))
        delay = float(params.get("delay", 0.0))
        damping = float(params.get("damping", 0.0))
        phase_deg = float(params.get("phase_deg", params.get("phase", 0.0)))
    except (TypeError, ValueError):
        return {
            "status": "invalid",
            "valid": False,
            "source": source,
            "frequency_hz": frequency,
            "reasons": ["SIN source parameters are not numeric"],
        }
    if not all(math.isfinite(v) for v in (amplitude, source_freq, delay, damping, phase_deg)):
        return {
            "status": "invalid",
            "valid": False,
            "source": source,
            "frequency_hz": frequency,
            "reasons": ["SIN source parameters are not finite"],
        }
    if abs(damping) > 1e-15:
        return {
            "status": "not_periodic",
            "valid": False,
            "source": source,
            "frequency_hz": frequency,
            "reasons": ["damped SIN source has no periodic steady-state phasor"],
        }
    tolerance = 1e-9 * max(1.0, abs(frequency), abs(source_freq))
    if abs(source_freq - frequency) > tolerance:
        return {
            "status": "frequency_mismatch",
            "valid": False,
            "source": source,
            "source_frequency_hz": source_freq,
            "frequency_hz": frequency,
            "reasons": [
                f"SIN source frequency {source_freq:g} Hz does not match requested {frequency:g} Hz"
            ],
        }
    angle = math.radians(phase_deg) - math.pi / 2.0 - 2.0 * math.pi * frequency * delay
    real = amplitude * math.cos(angle)
    imag = amplitude * math.sin(angle)
    magnitude = abs(amplitude)
    phase = math.degrees(angle) if magnitude > 0 else None
    if phase is not None:
        # Normalize into (-180, 180].
        phase = math.degrees(math.atan2(imag, real))
    return {
        "status": "ok",
        "valid": True,
        "source": source,
        "frequency_hz": frequency,
        "real": float(real),
        "imag": float(imag),
        "magnitude": float(magnitude),
        "phase_deg": phase,
        "phasor": {
            "real": float(real),
            "imag": float(imag),
            "magnitude": float(magnitude),
            "phase_deg": phase,
        },
        "warnings": [],
    }


def compare_ac_transient_sine(
    ac_result,
    transient_result,
    *,
    frequency=None,
    output=None,
    source=None,
    start_time=None,
    end_time=None,
    phase_magnitude_floor=1e-6,
):
    """Compare measured steady-state sine gain/phase with AC solver output."""
    from .linear_ac import phasor_to_complex

    reasons = []
    if not isinstance(ac_result, dict) or ac_result.get("status") != "solved":
        reasons.append("AC result is not solved")
    if not isinstance(transient_result, dict) or transient_result.get("status") != "solved":
        reasons.append("transient result is not solved")
    if reasons:
        return {"status": "invalid", "valid": False, "reasons": reasons}
    freq = _finite_number(frequency)
    if freq is None:
        freq = _finite_number(ac_result.get("frequency_hz"))
    if freq is None or freq <= 0:
        return {
            "status": "invalid",
            "valid": False,
            "reasons": ["a finite positive AC frequency is required"],
        }
    output_spec = output if output is not None else ac_result.get("output_specification")
    waveform_label, waveform = _series_for_output(transient_result, output_spec)
    if waveform is None:
        return {
            "status": "invalid",
            "valid": False,
            "reasons": ["transient output waveform is unavailable"],
        }
    source_name = source
    if source_name is None and isinstance(ac_result.get("transfer_function"), dict):
        source_name = ac_result["transfer_function"].get("input_source")
    if source_name is None:
        source_name = ac_result.get("input_source")
    source_info = source_sine_phasor(
        transient_result.get("source_summary") or {}, freq, source=source_name
    )
    if not source_info.get("valid"):
        return {
            "status": source_info.get("status", "invalid"),
            "valid": False,
            "frequency_hz": freq,
            "reasons": source_info.get("reasons", ["source phasor unavailable"]),
            "source": source_info,
        }
    measured = measure_sine_phasor(
        transient_result.get("time_points"),
        waveform,
        freq,
        start_time=start_time,
        end_time=end_time,
    )
    if not measured.get("valid"):
        return {
            "status": measured.get("status", "invalid"),
            "valid": False,
            "frequency_hz": freq,
            "reasons": measured.get("reasons", ["sine phasor measurement failed"]),
            "measurement": measured,
        }
    vout_phasor = complex(measured["real"], measured["imag"])
    vin_phasor = complex(source_info["real"], source_info["imag"])
    if abs(vin_phasor) == 0.0:
        return {
            "status": "invalid",
            "valid": False,
            "frequency_hz": freq,
            "reasons": ["source phasor is zero; transfer function is undefined"],
        }
    transfer_measured = vout_phasor / vin_phasor
    transfer_ref_raw = (
        (ac_result.get("transfer_function") or {}).get("real"),
        (ac_result.get("transfer_function") or {}).get("imag"),
    )
    if transfer_ref_raw[0] is None or transfer_ref_raw[1] is None:
        transfer_ref = None
    else:
        transfer_ref = complex(float(transfer_ref_raw[0]), float(transfer_ref_raw[1]))
    output_ref = phasor_to_complex(ac_result.get("output_voltage"))
    warnings = list(measured.get("warnings", []))
    result = {
        "status": "ok",
        "valid": True,
        "frequency_hz": freq,
        "output": waveform_label,
        "source": source_info.get("source"),
        "source_phasor": source_info["phasor"],
        "measurement": measured,
        "window_start_s": measured["time_start"],
        "window_end_s": measured["time_end"],
        "warnings": warnings,
        "errors": [],
        "issues": [],
    }
    if transfer_ref is not None:
        mag_meas = abs(transfer_measured)
        mag_ref = abs(transfer_ref)
        phase_meas = math.degrees(math.atan2(transfer_measured.imag, transfer_measured.real))
        phase_ref = math.degrees(math.atan2(transfer_ref.imag, transfer_ref.real))
        mag_error = abs(mag_meas - mag_ref)
        rel_mag_error = mag_error / mag_ref if mag_ref > 0 else None
        phase_compare = (
            mag_meas >= phase_magnitude_floor and mag_ref >= phase_magnitude_floor
        )
        phase_error = (
            abs(_wrap_phase_deg(phase_meas - phase_ref)) if phase_compare else None
        )
        if not phase_compare:
            warnings.append(
                "phase comparison skipped near zero transfer magnitude "
                f"(measured={mag_meas:g}, reference={mag_ref:g}, floor={phase_magnitude_floor:g})"
            )
        result.update(
            transfer_measured={
                "real": float(transfer_measured.real),
                "imag": float(transfer_measured.imag),
                "magnitude": float(mag_meas),
                "phase_deg": float(phase_meas) if mag_meas > 0 else None,
            },
            transfer_reference={
                "real": float(transfer_ref.real),
                "imag": float(transfer_ref.imag),
                "magnitude": float(mag_ref),
                "phase_deg": float(phase_ref) if mag_ref > 0 else None,
            },
            magnitude_abs_error=float(mag_error),
            magnitude_relative_error=rel_mag_error,
            phase_deg_error=float(phase_error) if phase_error is not None else None,
            phase_compared=bool(phase_compare),
            gain_db_measured=(
                float(20.0 * math.log10(mag_meas)) if mag_meas > 0 else None
            ),
            gain_db_reference=(
                float(20.0 * math.log10(mag_ref)) if mag_ref > 0 else None
            ),
        )
    if output_ref is not None:
        mag_meas_out = abs(vout_phasor)
        mag_ref_out = abs(output_ref)
        result.update(
            output_measured={
                "real": float(vout_phasor.real),
                "imag": float(vout_phasor.imag),
                "magnitude": float(mag_meas_out),
                "phase_deg": (
                    math.degrees(math.atan2(vout_phasor.imag, vout_phasor.real))
                    if mag_meas_out > 0
                    else None
                ),
            },
            output_reference={
                "real": float(output_ref.real),
                "imag": float(output_ref.imag),
                "magnitude": float(mag_ref_out),
                "phase_deg": (
                    math.degrees(math.atan2(output_ref.imag, output_ref.real))
                    if mag_ref_out > 0
                    else None
                ),
            },
            output_magnitude_abs_error=float(abs(mag_meas_out - mag_ref_out)),
        )
    return result


def compare_dc_transient_steady_state(
    dc_result,
    transient_result,
    output=None,
    *,
    window_fraction=0.1,
    output_reference=None,
):
    """Compare the tail of a transient output against the DC solver result."""
    reasons = []
    if not isinstance(dc_result, dict) or dc_result.get("status") != "solved":
        reasons.append("DC result is not solved")
    if not isinstance(transient_result, dict) or transient_result.get("status") != "solved":
        reasons.append("transient result is not solved")
    if reasons:
        return {"status": "invalid", "valid": False, "reasons": reasons}
    node_voltages_dc = dc_result.get("node_voltages") or {}
    if isinstance(output, str):
        node = output.strip().lower()
        if node not in node_voltages_dc:
            return {
                "status": "invalid",
                "valid": False,
                "reasons": [f"DC node {output!r} is unavailable"],
            }
        dc_value = float(node_voltages_dc[node])
        label = node
    elif isinstance(output, dict):
        plus = str(output.get("plus", output.get("node", ""))).strip().lower()
        minus = str(output.get("minus", output.get("reference", "0"))).strip().lower()
        if plus not in node_voltages_dc or minus not in node_voltages_dc:
            return {
                "status": "invalid",
                "valid": False,
                "reasons": ["DC output nodes are unavailable"],
            }
        dc_value = float(node_voltages_dc[plus] - node_voltages_dc[minus])
        label = f"{plus}-{minus}"
    elif isinstance(output, (list, tuple)) and len(output) == 2:
        plus, minus = str(output[0]).strip().lower(), str(output[1]).strip().lower()
        if plus not in node_voltages_dc or minus not in node_voltages_dc:
            return {
                "status": "invalid",
                "valid": False,
                "reasons": ["DC output nodes are unavailable"],
            }
        dc_value = float(node_voltages_dc[plus] - node_voltages_dc[minus])
        label = f"{plus}-{minus}"
    elif output is None:
        # Default: compare transient output against its node pair if possible.
        spec = transient_result.get("output_specification") or {}
        if spec:
            plus, minus = spec.get("plus"), spec.get("minus", "0")
            if plus in node_voltages_dc and minus in node_voltages_dc:
                dc_value = float(node_voltages_dc[plus] - node_voltages_dc[minus])
                label = f"{plus}-{minus}"
                output = spec
            else:
                return {
                    "status": "invalid",
                    "valid": False,
                    "reasons": ["DC output nodes are unavailable"],
                }
        else:
            return {
                "status": "invalid",
                "valid": False,
                "reasons": ["output node specification is required"],
            }
    else:
        return {
            "status": "invalid",
            "valid": False,
            "reasons": ["invalid output specification"],
        }
    waveform_label, waveform = _series_for_output(transient_result, output)
    if waveform is None:
        return {
            "status": "invalid",
            "valid": False,
            "reasons": ["transient output waveform is unavailable"],
        }
    if not isinstance(window_fraction, (int, float)) or not (0.0 < float(window_fraction) <= 1.0):
        return {
            "status": "invalid",
            "valid": False,
            "reasons": ["window_fraction must be in (0, 1]"],
        }
    count = max(1, int(math.ceil(len(waveform) * float(window_fraction))))
    tail = waveform[-count:]
    steady = sum(float(v) for v in tail) / len(tail)
    absolute_error = abs(steady - dc_value)
    scale = max(abs(dc_value), 1.0)
    result = {
        "status": "ok",
        "valid": True,
        "output": label,
        "waveform_label": waveform_label,
        "dc_value": dc_value,
        "transient_steady_state_value": float(steady),
        "absolute_error": float(absolute_error),
        "relative_error": float(absolute_error / scale),
        "window_fraction": float(window_fraction),
        "window_sample_count": count,
        "warnings": [],
    }
    if output_reference is not None:
        ref = _finite_number(output_reference)
        if ref is not None:
            result["physical_reference_value"] = ref
            result["physical_reference_error"] = float(abs(steady - ref))
    return result


# Common aliases for cross-engine helpers.
measure_phasor = measure_sine_phasor
compare_sine_transient_ac = compare_ac_transient_sine
compare_dc_steady_state = compare_dc_transient_steady_state

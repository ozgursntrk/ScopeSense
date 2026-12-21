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

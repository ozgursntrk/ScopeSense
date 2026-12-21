"""Service layer for Phase 2 CSV, transfer and Bode analysis behind the web API.

All policy decisions (whether theoretical data may be returned) are made by the
caller and passed in as ``hide_theory``; when it is true this module never
receives or returns the authoritative AC sweep.  Theoretical curve data is
always built server-side from the stored experiment simulation, never from
client input.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from . import bode_engineering, csv_transfer, experimental_bode, scope_csv

MAX_FILES = 40
MAX_SINGLE_BYTES = 12 * 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_TOTAL_SAMPLES = 1_500_000
MAX_POINTS = 100
MAX_AC_POINTS = 20_001
MIN_FREQUENCY_HZ = 1e-4
MAX_FREQUENCY_HZ = 1e11
MIN_GAIN_DB = -300.0
MAX_GAIN_DB = 300.0
MAX_ABS_PHASE_DEG = 3600.0


def _json_safe(value):
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _number(value, name, lo=None, hi=None, *, allow_bool=False):
    if isinstance(value, bool) and not allow_bool:
        raise ValueError(f"{name} must be a number.")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a number.") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite.")
    if lo is not None and number < lo:
        raise ValueError(f"{name} must be at least {lo:g}.")
    if hi is not None and number > hi:
        raise ValueError(f"{name} must be at most {hi:g}.")
    return number


def _selector(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Select an explicit {name} channel.")
    text = value.strip()
    if len(text) > 120:
        raise ValueError(f"{name} channel name is too long.")
    return text


def _check_upload_size(raw):
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise ValueError("CSV upload must contain file bytes.")
    data = bytes(raw)
    if not data:
        raise ValueError("The uploaded CSV file is empty.")
    if len(data) > MAX_SINGLE_BYTES:
        raise ValueError("Select a file of 12 MB or less.")
    return data


def discover_channels(raw):
    """Parse an uploaded CSV and return channel metadata for explicit selection."""
    data = _check_upload_size(raw)
    dataset = scope_csv.parse_channels(data)
    summary = scope_csv.list_channels(dataset)
    if sum(channel["samples"] for channel in summary) > MAX_TOTAL_SAMPLES:
        raise ValueError("CSV contains too many samples for interactive analysis.")
    return _json_safe(
        {
            "channels": summary,
            "names": dataset.names,
            "channel_count": len(dataset.names),
            "shared_time": dataset.shared_time,
            "delimiter": dataset.delimiter,
        }
    )


def analyze_csv_transfer(raw, input_channel, output_channel):
    """Run two-channel transfer analysis for explicitly selected channels."""
    data = _check_upload_size(raw)
    input_name = _selector(input_channel, "input")
    output_name = _selector(output_channel, "output")
    pair = scope_csv.read_channel_pair(data, input_name, output_name)
    if len(pair.input.time) + len(pair.output.time) > MAX_TOTAL_SAMPLES:
        raise ValueError("CSV contains too many samples for interactive analysis.")
    result = csv_transfer.analyze_channels(pair.input, pair.output)
    result["shared_time"] = bool(pair.shared_time)
    return _json_safe(result)


def _clean_points(points, *, allow_empty=False):
    if not isinstance(points, list):
        raise ValueError("Measurements must be supplied as a JSON list.")
    if not points and not allow_empty:
        raise ValueError("Add at least one measurement point.")
    if len(points) > MAX_POINTS:
        raise ValueError(f"Use at most {MAX_POINTS} measurement points.")
    cleaned = []
    for index, point in enumerate(points, 1):
        if not isinstance(point, dict):
            raise ValueError(f"Measurement point {index} must be an object.")
        frequency = point.get("frequency_hz", point.get("frequency"))
        gain = point.get("gain_db", point.get("gain"))
        phase = point.get("phase_deg", point.get("phase"))
        if frequency is None or gain is None or phase is None:
            raise ValueError(
                f"Measurement point {index} needs frequency_hz, gain_db and phase_deg."
            )
        confidence = _number(
            point.get("confidence", 1.0), f"Point {index} confidence", 0.0, 1.0
        )
        item = {
            "frequency_hz": _number(
                frequency,
                f"Point {index} frequency_hz",
                MIN_FREQUENCY_HZ,
                MAX_FREQUENCY_HZ,
            ),
            "gain_db": _number(gain, f"Point {index} gain_db", MIN_GAIN_DB, MAX_GAIN_DB),
            "phase_deg": _number(
                phase, f"Point {index} phase_deg", -MAX_ABS_PHASE_DEG, MAX_ABS_PHASE_DEG
            ),
            "confidence": confidence,
            "reliable": bool(point.get("reliable", True)),
            "warnings": [
                str(item)[:240]
                for item in (point.get("warnings") or [])[:8]
                if str(item).strip()
            ]
            if isinstance(point.get("warnings"), (list, tuple))
            else [],
        }
        source = point.get("source")
        if source is not None:
            item["source"] = str(source)[:160]
        if point.get("manual") is True or (source is not None and str(source).strip().casefold() == "manual entry"):
            item["manual"] = True
        for key in ("input_channel", "output_channel"):
            if point.get(key) is not None:
                item[key] = str(point[key])[:80]
        measured_frequency = point.get("measured_frequency_hz")
        if measured_frequency is not None:
            item["measured_frequency_hz"] = _number(
                measured_frequency,
                f"Point {index} measured_frequency_hz",
                MIN_FREQUENCY_HZ,
                MAX_FREQUENCY_HZ,
            )
        cleaned.append(item)
    return cleaned


def _analysis_options(payload):
    if not isinstance(payload, dict):
        raise ValueError("Request payload must be an object.")
    circuit_type = str(payload.get("circuit_type", "auto") or "auto")[:30]
    experimental_bode._normalize_circuit_type(circuit_type)
    duplicate_tolerance = _number(
        payload.get("duplicate_tolerance", 1e-3), "duplicate_tolerance", 0.0, 0.1
    )
    min_confidence = _number(
        payload.get("min_confidence", 0.35), "min_confidence", 0.0, 1.0
    )
    gain_tolerance = _number(
        payload.get("gain_tolerance_db", 1.0), "gain_tolerance_db", 0.01, 50.0
    )
    phase_tolerance = _number(
        payload.get("phase_tolerance_deg", 10.0), "phase_tolerance_deg", 0.01, 180.0
    )
    cutoff_tolerance = payload.get("cutoff_tolerance_percent")
    if cutoff_tolerance not in (None, ""):
        cutoff_tolerance = _number(cutoff_tolerance, "cutoff_tolerance_percent", 0.0, 1000.0)
    else:
        cutoff_tolerance = None
    bandwidth_tolerance = payload.get("bandwidth_tolerance_percent")
    if bandwidth_tolerance not in (None, ""):
        bandwidth_tolerance = _number(
            bandwidth_tolerance, "bandwidth_tolerance_percent", 0.0, 1000.0
        )
    else:
        bandwidth_tolerance = None
    validated_raw = payload.get("validated_loop_gain", False)
    validated_loop_gain = (
        validated_raw.strip().lower() in ("1", "true", "yes", "on")
        if isinstance(validated_raw, str)
        else bool(validated_raw)
    )
    return {
        "circuit_type": circuit_type,
        "duplicate_tolerance": duplicate_tolerance,
        "min_confidence": min_confidence,
        "gain_tolerance_db": gain_tolerance,
        "phase_tolerance_deg": phase_tolerance,
        "cutoff_tolerance_percent": cutoff_tolerance,
        "bandwidth_tolerance_percent": bandwidth_tolerance,
        "validated_loop_gain": validated_loop_gain,
    }


def tolerance_options(payload):
    """Return validated comparison/tolerance options from a request payload."""
    options = _analysis_options(payload)
    return {
        key: options[key]
        for key in (
            "gain_tolerance_db",
            "phase_tolerance_deg",
            "min_confidence",
            "cutoff_tolerance_percent",
            "bandwidth_tolerance_percent",
            "validated_loop_gain",
        )
    }


def _theory_payload(sim):
    frequencies = sim[:, 0]
    gains = sim[:, 1]
    wrapped = np.degrees(np.arctan2(np.sin(np.radians(sim[:, 2])), np.cos(np.radians(sim[:, 2]))))
    unwrapped = np.degrees(np.unwrap(np.radians(sim[:, 2])))
    points = [
        {
            "frequency_hz": float(frequencies[index]),
            "gain_db": float(gains[index]),
            "phase_deg": float(wrapped[index]),
            "confidence": 1.0,
        }
        for index in range(len(frequencies))
    ]
    try:
        features = experimental_bode.analyze_bode(
            points, circuit_type="auto", duplicate_tolerance=0.0, min_confidence=0.0
        )
        feature_fields = {
            key: features.get(key)
            for key in (
                "circuit_type",
                "passband_gain_db",
                "cutoff_frequency_hz",
                "lower_cutoff_hz",
                "upper_cutoff_hz",
                "cutoff_bracket_hz",
                "bandwidth_hz",
                "center_frequency_hz",
                "rolloff_db_per_decade",
                "low_frequency_rolloff_db_per_decade",
                "high_frequency_rolloff_db_per_decade",
                "resonant_frequency_hz",
                "peak_frequency_hz",
                "peak_gain_db",
                "notch_frequency_hz",
                "notch_gain_db",
                "quality_factor_q",
                "passband_ripple_db",
                "stopband_attenuation_db",
                "stopband_max_attenuation_db",
                "group_delay_s",
                "gain_slope_db_per_decade",
                "gain_slope_db_per_octave",
                "filter_order_estimate",
                "phase_margin_deg",
                "gain_margin_db",
                "confidence",
            )
        }
    except ValueError:
        feature_fields = {
            "circuit_type": "unknown",
            "passband_gain_db": None,
            "cutoff_frequency_hz": None,
            "lower_cutoff_hz": None,
            "upper_cutoff_hz": None,
            "cutoff_bracket_hz": None,
            "bandwidth_hz": None,
            "center_frequency_hz": None,
            "rolloff_db_per_decade": None,
            "low_frequency_rolloff_db_per_decade": None,
            "high_frequency_rolloff_db_per_decade": None,
            "resonant_frequency_hz": None,
            "peak_frequency_hz": None,
            "peak_gain_db": None,
            "notch_frequency_hz": None,
            "notch_gain_db": None,
            "quality_factor_q": None,
            "passband_ripple_db": None,
            "stopband_attenuation_db": None,
            "stopband_max_attenuation_db": None,
            "group_delay_s": None,
            "gain_slope_db_per_decade": None,
            "gain_slope_db_per_octave": None,
            "filter_order_estimate": None,
            "phase_margin_deg": None,
            "gain_margin_db": None,
            "confidence": 0.0,
        }
    return {
        "available": True,
        "ac": [[float(row[0]), float(row[1]), float(row[2])] for row in sim],
        "frequency_hz": [float(value) for value in frequencies],
        "gain_db": [float(value) for value in gains],
        "phase_deg": [float(value) for value in unwrapped],
        "phase_wrapped_deg": [float(value) for value in wrapped],
        **feature_fields,
    }


def _attach_theory(
    result,
    bode_result,
    theory_ac,
    hide_theory,
    *,
    gain_tolerance_db=1.0,
    phase_tolerance_deg=10.0,
    min_confidence=0.35,
    cutoff_tolerance_percent=None,
    bandwidth_tolerance_percent=None,
):
    result["theory_hidden"] = bool(hide_theory)
    if hide_theory:
        result["theory"] = None
        result["comparison"] = None
        result["theory_message"] = (
            "Theory comparison is hidden in Exam mode until results are released."
        )
        return result
    if theory_ac is None:
        result["theory"] = None
        result["comparison"] = None
        result["theory_message"] = "No authoritative AC simulation is available for this experiment."
        return result
    try:
        sim = experimental_bode._extract_simulation(theory_ac)
        if len(sim) > MAX_AC_POINTS:
            raise ValueError("Simulation AC sweep is too large for comparison.")
        theory = _theory_payload(sim)
        comparison = experimental_bode.compare_theory(
            bode_result,
            sim,
            gain_tolerance_db=gain_tolerance_db,
            phase_tolerance_deg=phase_tolerance_deg,
            min_confidence=min_confidence,
            cutoff_tolerance_percent=cutoff_tolerance_percent,
            bandwidth_tolerance_percent=bandwidth_tolerance_percent,
            theory_features=theory,
        )
    except (ValueError, TypeError) as exc:
        result["theory"] = None
        result["comparison"] = None
        result["theory_message"] = str(exc)[:300]
        return result
    result["theory"] = _json_safe(theory)
    result["comparison"] = _json_safe(comparison)
    result["theory_message"] = ""
    experimental = result.get("experimental")
    if isinstance(experimental, dict) and isinstance(result["theory"], dict):
        enhanced = bode_engineering.suggest_measurements(
            experimental.get("points", []),
            experimental,
            theory=result["theory"],
            max_suggestions=6,
        )
        experimental["next_measurement_suggestions"] = _json_safe(enhanced)
    return result


def analyze_measurements(payload, *, theory_ac=None, hide_theory=False, compare=True):
    """Run experimental Bode analysis and optionally server-side theory comparison."""
    options = _analysis_options(payload)
    points = _clean_points(payload.get("points"))
    bode_result = experimental_bode.analyze_bode(
        points,
        circuit_type=options["circuit_type"],
        duplicate_tolerance=options["duplicate_tolerance"],
        min_confidence=options["min_confidence"],
        validated_loop_gain=options["validated_loop_gain"],
    )
    result = {"experimental": _json_safe(bode_result), "analysis_only": not compare}
    if compare:
        return _json_safe(
            _attach_theory(
                result,
                bode_result,
                theory_ac,
                hide_theory,
                gain_tolerance_db=options["gain_tolerance_db"],
                phase_tolerance_deg=options["phase_tolerance_deg"],
                min_confidence=options["min_confidence"],
                cutoff_tolerance_percent=options["cutoff_tolerance_percent"],
                bandwidth_tolerance_percent=options["bandwidth_tolerance_percent"],
            )
        )
    result["theory_hidden"] = bool(hide_theory)
    result["theory"] = None
    result["comparison"] = None
    result["theory_message"] = (
        "Theory comparison is hidden in Exam mode until results are released."
        if hide_theory
        else "Run the comparison action to evaluate theory versus experiment."
    )
    return _json_safe(result)


def _read_uploads(uploads):
    if not uploads:
        raise ValueError("Select at least one CSV file.")
    if len(uploads) > MAX_FILES:
        raise ValueError(f"Upload at most {MAX_FILES} CSV files per sweep.")
    declared = sum(int(getattr(upload, "size", 0) or 0) for upload in uploads)
    if declared > MAX_TOTAL_BYTES:
        raise ValueError("Uploads exceed 32 MB total for one measurement sweep.")
    files = []
    total = 0
    for index, upload in enumerate(uploads, 1):
        name = Path(getattr(upload, "name", "") or f"measurement-{index}.csv").name[:120]
        size = int(getattr(upload, "size", 0) or 0)
        if size > MAX_SINGLE_BYTES:
            raise ValueError(f"{name}: select a file of 12 MB or less.")
        try:
            raw = upload.read()
        except (AttributeError, OSError) as exc:
            raise ValueError(f"{name}: could not read the uploaded file.") from exc
        if len(raw) > MAX_SINGLE_BYTES:
            raise ValueError(f"{name}: select a file of 12 MB or less.")
        if not raw:
            raise ValueError(f"{name}: the uploaded CSV file is empty.")
        total += len(raw)
        if total > MAX_TOTAL_BYTES:
            raise ValueError("Uploads exceed 32 MB total for one measurement sweep.")
        files.append((name, raw))
    return files


def _parse_frequencies(frequencies, count):
    if frequencies in (None, ""):
        return [None] * count
    if isinstance(frequencies, str):
        try:
            frequencies = json.loads(frequencies)
        except json.JSONDecodeError as exc:
            raise ValueError("frequencies must be a JSON list of numbers.") from exc
    if not isinstance(frequencies, list):
        raise ValueError("frequencies must be a list of numbers.")
    if len(frequencies) != count:
        raise ValueError("Provide exactly one optional frequency per uploaded CSV file.")
    return [
        _number(value, f"Frequency {index}", MIN_FREQUENCY_HZ, MAX_FREQUENCY_HZ)
        if value not in (None, "")
        else None
        for index, value in enumerate(frequencies, 1)
    ]


def sweep_csv_measurements(
    uploads,
    *,
    input_channel,
    output_channel,
    frequencies=None,
    circuit_type="auto",
    theory_ac=None,
    hide_theory=False,
    gain_tolerance_db=1.0,
    phase_tolerance_deg=10.0,
    min_confidence=0.35,
    cutoff_tolerance_percent=None,
    bandwidth_tolerance_percent=None,
    validated_loop_gain=False,
):
    """Analyze one or more uploaded CSVs as a multi-frequency Bode sweep."""
    input_name = _selector(input_channel, "input")
    output_name = _selector(output_channel, "output")
    files = _read_uploads(uploads)
    overrides = _parse_frequencies(frequencies, len(files))
    circuit_type = str(circuit_type or "auto")[:30]
    experimental_bode._normalize_circuit_type(circuit_type)
    points = []
    errors = []
    sample_total = 0
    for index, ((name, raw), nominal) in enumerate(zip(files, overrides, strict=True), 1):
        try:
            pair = scope_csv.read_channel_pair(raw, input_name, output_name)
            sample_total += len(pair.input.time) + len(pair.output.time)
            if sample_total > MAX_TOTAL_SAMPLES:
                raise ValueError("Uploads contain too many total samples for one sweep.")
            result = csv_transfer.analyze_channels(pair.input, pair.output)
            result["shared_time"] = bool(pair.shared_time)
            result["measured_frequency_hz"] = result["frequency_hz"]
            result["source"] = name
            if nominal is not None:
                result["frequency_hz"] = nominal
            points.append(result)
        except (ValueError, TypeError, OverflowError, OSError) as exc:
            errors.append({"file": name, "index": index, "detail": str(exc)[:300]})
    if not points:
        detail = errors[0]["detail"] if errors else "no measurements were produced"
        raise ValueError(f"No valid CSV measurements: {detail}")
    clean = _clean_points(points)
    bode_result = experimental_bode.analyze_bode(
        clean,
        circuit_type=circuit_type,
        duplicate_tolerance=1e-3,
        min_confidence=min_confidence,
        validated_loop_gain=validated_loop_gain,
    )
    response = {
        "points": _json_safe(points),
        "errors": errors,
        "partial": bool(errors),
        "experimental": _json_safe(bode_result),
    }
    _attach_theory(
        response,
        bode_result,
        theory_ac,
        hide_theory,
        gain_tolerance_db=gain_tolerance_db,
        phase_tolerance_deg=phase_tolerance_deg,
        min_confidence=min_confidence,
        cutoff_tolerance_percent=cutoff_tolerance_percent,
        bandwidth_tolerance_percent=bandwidth_tolerance_percent,
    )
    return _json_safe(response)

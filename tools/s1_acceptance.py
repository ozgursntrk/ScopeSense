#!/usr/bin/env python3
"""Independent helper for the Sprint 1 acceptance suite.

This module contains pure reference mathematics and adversarial validators for
the RC preview contract, plus a read-only database snapshot command used by
tools/s1_acceptance.js. It does not modify product state and does not import
Django unless the snapshot command is invoked.
"""

import argparse
import json
import math
import os
import sys
from pathlib import Path

CAPACITANCE_F = 1e-7
INPUT_VPP = 2.0
BAND_TOLERANCE = 0.05
SUGGEST_HZ = (100, 200, 1000, 2000, 5000)
EPS = 1e-9

PAYLOAD_KEYS = (
    "resistance_ohm",
    "frequency_hz",
    "capacitance_f",
    "input_vpp",
    "output_vpp",
    "rms_v",
    "gain_db",
    "phase_deg",
    "cutoff_hz",
    "input_band",
    "output_band",
    "suggested_hz",
    "reading_vpp",
    "verdict",
    "drive",
    "wave",
)
BODY_KEYS = ("resistance_ohm", "frequency_hz", "reading_vpp")
VERDICTS = ("preview", "inconclusive", "possible_input", "consistent", "mismatch")


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _close(actual, expected, *, rel=1e-3, abs_tol=1e-4):
    return abs(actual - expected) <= max(abs_tol, rel * abs(expected))


def _normalize_angle(angle):
    while angle > 180.0:
        angle -= 360.0
    while angle < -180.0:
        angle += 360.0
    return angle


def classify_verdict(reading_vpp, input_band, output_band, eps=EPS):
    """Classify a reading against inclusive input and output bands."""
    if reading_vpp is None:
        return "preview"
    in_input = input_band[0] - eps <= reading_vpp <= input_band[1] + eps
    in_output = output_band[0] - eps <= reading_vpp <= output_band[1] + eps
    if in_input and in_output:
        return "inconclusive"
    if in_input:
        return "possible_input"
    if in_output:
        return "consistent"
    return "mismatch"


def bands_overlap(first, second, eps=EPS):
    """Return True when two inclusive bands share at least one point."""
    return not (first[1] < second[0] - eps or second[1] < first[0] - eps)


def _ideal_bands(resistance_ohm, frequency_hz, capacitance_f=CAPACITANCE_F, input_vpp=INPUT_VPP):
    cutoff_hz = 1.0 / (2.0 * math.pi * resistance_ohm * capacitance_f)
    x = frequency_hz / cutoff_hz
    ratio = 1.0 / math.hypot(1.0, x)
    output_vpp = input_vpp * ratio
    return cutoff_hz, ratio, output_vpp, (
        [input_vpp * (1.0 - BAND_TOLERANCE), input_vpp * (1.0 + BAND_TOLERANCE)],
        [output_vpp * (1.0 - BAND_TOLERANCE), output_vpp * (1.0 + BAND_TOLERANCE)],
    )


def suggested_frequency(resistance_ohm, frequency_hz, capacitance_f=CAPACITANCE_F,
                       input_vpp=INPUT_VPP):
    """Lowest disjoint candidate only when the current two bands overlap."""
    _, _, _, (input_band, output_band) = _ideal_bands(
        resistance_ohm, frequency_hz, capacitance_f, input_vpp
    )
    if not bands_overlap(input_band, output_band):
        return None
    for candidate in SUGGEST_HZ:
        _, _, candidate_out, (_, candidate_out_band) = _ideal_bands(
            resistance_ohm, candidate, capacitance_f, input_vpp
        )
        if candidate_out <= 0:
            continue
        if not bands_overlap(input_band, candidate_out_band):
            return candidate
    return None


def rc_reference(resistance_ohm, frequency_hz, reading_vpp=None,
                 capacitance_f=CAPACITANCE_F, input_vpp=INPUT_VPP):
    """Analytic series RC low-pass response and contract classification."""
    if not _is_number(resistance_ohm) or resistance_ohm <= 0:
        raise ValueError("resistance_ohm must be a positive finite number")
    if not _is_number(frequency_hz) or frequency_hz <= 0:
        raise ValueError("frequency_hz must be a positive finite number")
    if not _is_number(capacitance_f) or capacitance_f <= 0:
        raise ValueError("capacitance_f must be a positive finite number")
    if not _is_number(input_vpp) or input_vpp <= 0:
        raise ValueError("input_vpp must be a positive finite number")
    if reading_vpp is not None and not _is_number(reading_vpp):
        raise ValueError("reading_vpp must be null or a finite number")

    cutoff_hz, ratio, output_vpp, (input_band, output_band) = _ideal_bands(
        resistance_ohm, frequency_hz, capacitance_f, input_vpp
    )
    # Equivalent closed-form checks make the reference independent of helpers.
    fc_check = 1.0 / (2.0 * math.pi * resistance_ohm * capacitance_f)
    if not math.isclose(cutoff_hz, fc_check, rel_tol=1e-12):
        raise AssertionError("cutoff mismatch")
    phase_rad = -math.atan(frequency_hz / cutoff_hz)
    rms_v = output_vpp / (2.0 * math.sqrt(2.0))
    gain_db = 20.0 * math.log10(ratio)
    phase_deg = math.degrees(phase_rad)
    verdict = classify_verdict(reading_vpp, input_band, output_band)
    return {
        "resistance_ohm": float(resistance_ohm),
        "frequency_hz": float(frequency_hz),
        "capacitance_f": float(capacitance_f),
        "input_vpp": float(input_vpp),
        "output_vpp": output_vpp,
        "rms_v": rms_v,
        "gain_db": gain_db,
        "phase_deg": phase_deg,
        "cutoff_hz": cutoff_hz,
        "input_band": input_band,
        "output_band": output_band,
        "suggested_hz": suggested_frequency(
            resistance_ohm, frequency_hz, capacitance_f, input_vpp
        ),
        "reading_vpp": None if reading_vpp is None else float(reading_vpp),
        "verdict": verdict,
    }


def validate_preview_body(body):
    """Validate the public JSON request body. Returns a list of issues."""
    issues = []
    if not isinstance(body, dict):
        return ["request body must be a JSON object"]
    extra = sorted(set(body) - set(BODY_KEYS))
    if extra:
        issues.append(f"unexpected request keys: {', '.join(extra)}")
    for key in ("resistance_ohm", "frequency_hz"):
        if key not in body:
            issues.append(f"missing request key: {key}")
            continue
        value = body[key]
        if not _is_number(value):
            issues.append(f"{key} must be a finite JSON number")
            continue
        if key == "resistance_ohm" and not 220.0 <= value <= 4700.0:
            issues.append("resistance_ohm outside 220..4700")
        if key == "frequency_hz" and not 50.0 <= value <= 5000.0:
            issues.append("frequency_hz outside 50..5000")
    if "reading_vpp" in body and body["reading_vpp"] is not None:
        reading = body["reading_vpp"]
        if not _is_number(reading):
            issues.append("reading_vpp must be null or a finite JSON number")
        elif not 0.0 <= reading <= 100.0:
            issues.append("reading_vpp outside 0..100")
    return issues


def _solve_3x3(matrix, vector):
    """Solve a 3x3 linear system with explicit partial pivoting."""
    aug = [list(matrix[row]) + [vector[row]] for row in range(3)]
    for col in range(3):
        pivot = max(range(col, 3), key=lambda row: abs(aug[row][col]))
        if abs(aug[pivot][col]) < 1e-15:
            raise ValueError("singular least-squares system")
        if pivot != col:
            aug[col], aug[pivot] = aug[pivot], aug[col]
        divisor = aug[col][col]
        for j in range(col, 4):
            aug[col][j] /= divisor
        for row in range(3):
            if row == col:
                continue
            factor = aug[row][col]
            for j in range(col, 4):
                aug[row][j] -= factor * aug[col][j]
    return [aug[row][3] for row in range(3)]


def fit_sinusoid(points, frequency_hz):
    """Least-squares DC + sine + cosine fit for sampled time/voltage pairs."""
    if not isinstance(points, list) or len(points) < 4:
        raise ValueError("need at least four samples")
    omega = 2.0 * math.pi * frequency_hz
    count = 0
    s = c = ss = cc = sc = y = ys = yc = 0.0
    for index, pair in enumerate(points):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError(f"sample {index} is not a [time, volts] pair")
        t, value = pair
        if not _is_number(t) or not _is_number(value):
            raise ValueError(f"sample {index} contains a non-finite value")
        sine = math.sin(omega * t)
        cosine = math.cos(omega * t)
        count += 1
        s += sine
        c += cosine
        ss += sine * sine
        cc += cosine * cosine
        sc += sine * cosine
        y += value
        ys += value * sine
        yc += value * cosine
    if count < 4:
        raise ValueError("need at least four samples")
    matrix = [
        [float(count), s, c],
        [s, ss, sc],
        [c, sc, cc],
    ]
    dc, sin_coef, cos_coef = _solve_3x3(matrix, [y, ys, yc])
    amplitude = math.hypot(sin_coef, cos_coef)
    phase_deg = math.degrees(math.atan2(cos_coef, sin_coef))
    # Residual RMS and peak residual for adversarial waveform validation.
    residual = 0.0
    max_residual = 0.0
    for t, value in points:
        predicted = dc + sin_coef * math.sin(omega * t) + cos_coef * math.cos(omega * t)
        diff = abs(value - predicted)
        residual += diff * diff
        max_residual = max(max_residual, diff)
    residual_rms = math.sqrt(residual / count)
    return {
        "dc": dc,
        "amplitude": amplitude,
        "pp": 2.0 * amplitude,
        "phase_deg": phase_deg,
        "residual_rms": residual_rms,
        "max_residual": max_residual,
    }


def _validate_waveform(points, label, frequency_hz, issues):
    if not isinstance(points, list):
        issues.append(f"{label} must be an array of [time, volts] pairs")
        return None
    if len(points) < 128:
        issues.append(f"{label} needs at least 128 pairs, got {len(points)}")
    previous_time = None
    time_span = 0.0
    good = True
    for index, pair in enumerate(points):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            issues.append(f"{label}[{index}] is not a two-element pair")
            good = False
            break
        t, volts = pair
        if not _is_number(t) or not _is_number(volts):
            issues.append(f"{label}[{index}] contains a non-finite or non-numeric value")
            good = False
            break
        if t < -1e-12:
            issues.append(f"{label}[{index}] has a negative timestamp")
            good = False
            break
        if previous_time is not None and t < previous_time - 1e-15:
            issues.append(f"{label} timestamps are not sorted at index {index}")
            good = False
            break
        previous_time = t
        time_span = max(time_span, t - points[0][0])
    if not good:
        return None
    if time_span <= 0:
        issues.append(f"{label} timestamps do not advance")
        return None
    try:
        fit = fit_sinusoid(points, frequency_hz)
    except ValueError as error:
        issues.append(f"{label} fit failed: {error}")
        return None
    return fit


def validate_preview_payload(payload, resistance_ohm, frequency_hz, reading_vpp=None,
                             capacitance_f=CAPACITANCE_F, input_vpp=INPUT_VPP):
    """Validate one preview snapshot against independent mathematics and channels.

    Returns a list of human-readable issues. An empty list means valid.
    """
    issues = []
    if not isinstance(payload, dict):
        return ["payload must be a JSON object"]
    expected_keys = set(PAYLOAD_KEYS)
    actual_keys = set(payload)
    if missing := sorted(expected_keys - actual_keys):
        issues.append(f"missing payload keys: {', '.join(missing)}")
    if extra := sorted(actual_keys - expected_keys):
        issues.append(f"unexpected payload keys: {', '.join(extra)}")

    try:
        reference = rc_reference(
            resistance_ohm,
            frequency_hz,
            reading_vpp,
            capacitance_f=capacitance_f,
            input_vpp=input_vpp,
        )
    except ValueError as error:
        return issues + [f"invalid request reference: {error}"]

    for key in (
        "resistance_ohm",
        "frequency_hz",
        "capacitance_f",
        "input_vpp",
        "output_vpp",
        "rms_v",
        "gain_db",
        "phase_deg",
        "cutoff_hz",
    ):
        value = payload.get(key)
        if not _is_number(value):
            issues.append(f"{key} must be a finite JSON number")
            continue
        expected = reference[key]
        if key in ("gain_db",):
            if abs(value - expected) > 0.02:
                issues.append(f"{key} disagrees with analytic value by {abs(value - expected):.5g}")
        elif key == "phase_deg":
            if abs(_normalize_angle(value - expected)) > 0.05:
                issues.append(f"{key} disagrees with analytic value by {abs(value - expected):.5g}")
        elif key in ("capacitance_f", "input_vpp"):
            if not _close(value, expected, rel=1e-6, abs_tol=1e-9):
                issues.append(f"{key} disagrees with contract constant")
        elif not _close(value, expected, rel=1e-3, abs_tol=1e-4):
            issues.append(f"{key} disagrees with analytic value")

    for key in ("input_band", "output_band"):
        band = payload.get(key)
        expected_band = reference[key]
        if not isinstance(band, list) or len(band) != 2 or not all(_is_number(x) for x in band):
            issues.append(f"{key} must be two finite numbers")
            continue
        if band[0] > band[1]:
            issues.append(f"{key} is reversed")
        for index in (0, 1):
            if not _close(band[index], expected_band[index], rel=1e-3, abs_tol=1e-4):
                issues.append(f"{key}[{index}] is not the inclusive +/-5% bound")

    suggested = payload.get("suggested_hz")
    expected_suggestion = reference["suggested_hz"]
    if expected_suggestion is None:
        if suggested is not None:
            issues.append("suggested_hz should be null when bands are disjoint")
    elif not _is_number(suggested) or int(suggested) != suggested or int(suggested) != expected_suggestion:
        issues.append(f"suggested_hz should be {expected_suggestion}")

    reading_echo = payload.get("reading_vpp")
    if reading_vpp is None:
        if reading_echo is not None:
            issues.append("reading_vpp must be null for a preview")
    elif not _is_number(reading_echo) or not _close(reading_echo, reading_vpp, rel=1e-6, abs_tol=1e-6):
        issues.append("reading_vpp does not echo the checked reading")

    verdict = payload.get("verdict")
    if verdict not in VERDICTS:
        issues.append("verdict is not a supported label")
    elif verdict != reference["verdict"]:
        issues.append(f"verdict {verdict!r} should be {reference['verdict']!r}")

    input_band = reference["input_band"]
    output_band = reference["output_band"]
    if reading_vpp is not None:
        band_verdict = classify_verdict(reading_vpp, input_band, output_band)
        if verdict in VERDICTS and verdict != band_verdict:
            issues.append("verdict disagrees with inclusive band classification")

    drive = payload.get("drive")
    wave = payload.get("wave")
    drive_fit = _validate_waveform(drive, "drive", frequency_hz, issues)
    wave_fit = _validate_waveform(wave, "wave", frequency_hz, issues)
    if isinstance(drive, list) and isinstance(wave, list):
        if len(drive) != len(wave):
            issues.append("drive and wave arrays must have the same length")
        else:
            for index, (first, second) in enumerate(zip(drive, wave)):
                if (
                    isinstance(first, (list, tuple))
                    and isinstance(second, (list, tuple))
                    and len(first) == 2
                    and len(second) == 2
                    and _is_number(first[0])
                    and _is_number(second[0])
                ):
                    tolerance = 1e-9 + 1e-6 * max(abs(first[0]), abs(second[0]))
                    if abs(first[0] - second[0]) > tolerance:
                        issues.append(f"drive and wave time columns differ at index {index}")
                        break

    output_vpp = payload.get("output_vpp")
    if drive_fit is not None:
        if not _close(drive_fit["pp"], input_vpp, rel=0.03, abs_tol=0.05):
            issues.append("drive channel peak-to-peak does not match the 2 Vpp source")
        if abs(drive_fit["dc"]) > 0.05 * input_vpp:
            issues.append("drive channel has an unexpected DC offset")
        if drive_fit["amplitude"] > 0 and (
            drive_fit["residual_rms"] > 0.02 * drive_fit["amplitude"]
            or drive_fit["max_residual"] > 0.15 * drive_fit["amplitude"]
        ):
            issues.append("drive channel is not a clean sinusoid")
    if wave_fit is not None:
        target_amp = output_vpp if _is_number(output_vpp) else reference["output_vpp"]
        if not _close(wave_fit["pp"], target_amp, rel=0.03, abs_tol=0.05):
            issues.append("wave channel amplitude does not match output_vpp")
        if wave_fit["amplitude"] > 0 and (
            wave_fit["residual_rms"] > 0.02 * wave_fit["amplitude"]
            or wave_fit["max_residual"] > 0.15 * wave_fit["amplitude"]
        ):
            issues.append("wave channel is not a clean sinusoid")
    if drive_fit is not None and wave_fit is not None:
        measured_phase = _normalize_angle(wave_fit["phase_deg"] - drive_fit["phase_deg"])
        expected_phase = reference["phase_deg"]
        if abs(_normalize_angle(measured_phase - expected_phase)) > 2.5:
            issues.append(
                "drive/wave phase alignment disagrees with analytic phase shift "
                f"({measured_phase:.2f} vs {expected_phase:.2f} deg)"
            )
    return issues


def db_snapshot(student, experiment_id):
    """Read-only snapshot of isolated demo database state for one student/lab."""
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
    import django

    django.setup()
    from django.contrib.auth.models import User

    from lab.models import Experiment, Measurement, Session

    experiment = Experiment.objects.filter(pk=experiment_id).first()
    sessions = Session.objects.filter(student__username=student, lab_id=experiment_id)
    measurements = Measurement.objects.filter(
        session__student__username=student, session__lab_id=experiment_id
    ).order_by("id")
    other_measurements = Measurement.objects.exclude(
        session__student__username=student, session__lab_id=experiment_id
    ).count()
    rows = []
    for item in measurements:
        rows.append(
            {
                "idx": item.idx,
                "value": item.value,
                "status": item.status,
                "error": item.error,
                "expected": item.expected,
            }
        )
    session_rows = []
    for session in sessions:
        session_rows.append(
            {
                "submitted_at": session.submitted_at.isoformat() if session.submitted_at else None,
                "updated": session.updated.isoformat() if session.updated else None,
                "progress_keys": sorted(str(key) for key in (session.progress or {}).keys()),
                "submitted_answers": sum(
                    1
                    for item in (session.progress or {}).values()
                    if isinstance(item, dict) and "value" in item
                ),
            }
        )
    return {
        "experiment_count": Experiment.objects.count(),
        "user_count": User.objects.count(),
        "experiment": None
        if experiment is None
        else {
            "id": experiment.pk,
            "title": experiment.title,
            "published": experiment.published,
            "grouped": experiment.grouped,
            "mode": experiment.mode,
            "course": experiment.config.get("course", ""),
        },
        "session_count": sessions.count(),
        "sessions": session_rows,
        "measurement_count": measurements.count(),
        "measurements": rows,
        "other_measurements": other_measurements,
    }


def _read_stdin_json():
    raw = sys.stdin.read()
    if not raw.strip():
        raise ValueError("empty stdin")
    return json.loads(raw)


def main(argv=None):
    parser = argparse.ArgumentParser(description="S1 acceptance helper")
    sub = parser.add_subparsers(dest="command", required=True)

    reference_cmd = sub.add_parser("rc-reference")
    reference_cmd.add_argument("--r", type=float, required=True)
    reference_cmd.add_argument("--f", type=float, required=True)
    reference_cmd.add_argument("--reading", type=float, default=None)
    reference_cmd.add_argument("--capacitance", type=float, default=CAPACITANCE_F)
    reference_cmd.add_argument("--input-vpp", type=float, default=INPUT_VPP)

    validate_cmd = sub.add_parser("validate-preview")
    validate_cmd.add_argument("--request-file", default="")

    snapshot_cmd = sub.add_parser("db-snapshot")
    snapshot_cmd.add_argument("--student", default="student")
    snapshot_cmd.add_argument("--experiment-id", type=int, required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "rc-reference":
            result = rc_reference(
                args.r,
                args.f,
                args.reading,
                capacitance_f=args.capacitance,
                input_vpp=args.input_vpp,
            )
            print(json.dumps(result, sort_keys=True))
            return 0
        if args.command == "validate-preview":
            data = (
                json.loads(Path(args.request_file).read_text(encoding="utf-8"))
                if args.request_file
                else _read_stdin_json()
            )
            request = data.get("request") if isinstance(data, dict) else None
            payload = data.get("payload") if isinstance(data, dict) else None
            if not isinstance(request, dict):
                issues = ["request object is required"]
            else:
                body_issues = validate_preview_body(
                    {
                        key: request[key]
                        for key in BODY_KEYS
                        if key in request and request[key] is not None
                    }
                    if request.get("reading_vpp") is not None
                    else {
                        key: request[key]
                        for key in ("resistance_ohm", "frequency_hz")
                        if key in request
                    }
                )
                issues = list(body_issues)
                issues.extend(
                    validate_preview_payload(
                        payload,
                        request.get("resistance_ohm"),
                        request.get("frequency_hz"),
                        request.get("reading_vpp"),
                    )
                )
            print(
                json.dumps(
                    {"ok": not issues, "issues": issues},
                    sort_keys=True,
                )
            )
            return 0 if not issues else 1
        if args.command == "db-snapshot":
            print(json.dumps(db_snapshot(args.student, args.experiment_id), sort_keys=True))
            return 0
    except (ValueError, KeyError, OSError, json.JSONDecodeError) as error:
        print(json.dumps({"ok": False, "issues": [str(error)]}))
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

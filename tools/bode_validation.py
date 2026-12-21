"""Deterministic Phase 4 validation: at least 300 engineering-analysis scenarios.

Independent analytic transfer functions for RC low-pass/high-pass, cascaded
RC filters, series RLC band-pass and band-stop filters generate measurement
points. Scenarios cover sparse/irregular sweeps, noisy phase, phase wrapping,
duplicate frequencies, outliers, missing crossings, high-Q resonance and
suggestions. Results report errors, non-estimated features and explicit
failures without filtering out unsuccessful scenarios.

Run from repository root:
    python tools/bode_validation.py --output tmp/bode-validation.json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lab import experimental_bode  # noqa: E402


def _wrap(angle):
    return (angle + 180.0) % 360.0 - 180.0


def _lp(f, fc):
    h = 1.0 / (1.0 + 1j * f / fc)
    return 20.0 * math.log10(abs(h)), math.degrees(math.atan2(h.imag, h.real))


def _hp(f, fc):
    s = 1j * f / fc
    h = s / (1.0 + s)
    return 20.0 * math.log10(abs(h)), math.degrees(math.atan2(h.imag, h.real))


def _cascade_lp(f, fc, order):
    h = (1.0 / (1.0 + 1j * f / fc)) ** order
    return 20.0 * math.log10(abs(h)), math.degrees(math.atan2(h.imag, h.real))


def _bp(f, f0, q):
    x = f / f0
    h = (1j * x / q) / (1.0 - x * x + 1j * x / q)
    return 20.0 * math.log10(abs(h)), math.degrees(math.atan2(h.imag, h.real))


def _bs(f, f0, q):
    x = f / f0
    h = (1.0 - x * x) / (1.0 - x * x + 1j * x / q)
    return (
        20.0 * math.log10(max(abs(h), 1e-9)),
        -math.degrees(math.atan2(x / q, 1.0 - x * x)),
    )


def _reference(kind, params):
    if kind == "lowpass":
        fc = params["fc"]
        return {
            "func": lambda f: _lp(f, fc),
            "phase_true": lambda f: -math.degrees(math.atan(f / fc)),
            "cutoff": fc,
            "bandwidth": fc,
            "order": 1.0,
            "q": None,
            "resonant": None,
            "expected_none": False,
        }
    if kind == "highpass":
        fc = params["fc"]
        return {
            "func": lambda f: _hp(f, fc),
            "phase_true": lambda f: 90.0 - math.degrees(math.atan(f / fc)),
            "cutoff": fc,
            "bandwidth": None,
            "order": 1.0,
            "q": None,
            "resonant": None,
            "expected_none": False,
        }
    if kind == "cascaded":
        fc = params["fc"]
        order = params["order"]
        cutoff = fc * math.sqrt(2.0 ** (1.0 / order) - 1.0)
        return {
            "func": lambda f: _cascade_lp(f, fc, order),
            "phase_true": lambda f: -order * math.degrees(math.atan(f / fc)),
            "cutoff": cutoff,
            "bandwidth": cutoff,
            "order": float(order),
            "q": None,
            "resonant": None,
            "expected_none": False,
        }
    if kind == "bandpass":
        f0, q = params["f0"], params["q"]
        root = math.sqrt(1.0 + 1.0 / (4.0 * q * q))
        lower = f0 * (root - 1.0 / (2.0 * q))
        upper = f0 * (root + 1.0 / (2.0 * q))
        return {
            "func": lambda f: _bp(f, f0, q),
            "phase_true": lambda f: 90.0 - math.degrees(math.atan2((f / f0) / q, 1.0 - (f / f0) ** 2)),
            "cutoff": f0,
            "lower": lower,
            "upper": upper,
            "bandwidth": upper - lower,
            "order": 2.0,
            "q": q,
            "resonant": f0,
            "expected_none": False,
        }
    if kind == "bandstop":
        f0, q = params["f0"], params["q"]
        root = math.sqrt(1.0 + 1.0 / (4.0 * q * q))
        lower = f0 * (root - 1.0 / (2.0 * q))
        upper = f0 * (root + 1.0 / (2.0 * q))
        return {
            "func": lambda f: _bs(f, f0, q),
            "phase_true": lambda f: -math.degrees(math.atan2((f / f0) / q, 1.0 - (f / f0) ** 2)),
            "cutoff": f0,
            "lower": lower,
            "upper": upper,
            "bandwidth": upper - lower,
            "order": 2.0,
            "q": q,
            "resonant": None,
            "notch": f0,
            "expected_none": False,
        }
    raise ValueError(kind)


def _make_points(frequencies, func, *, phase_noise=0.0, rng=None):
    points = []
    for frequency in frequencies:
        gain, phase = func(float(frequency))
        if phase_noise and rng is not None:
            phase = phase + float(rng.normal(0.0, phase_noise))
        points.append(
            {
                "frequency_hz": float(frequency),
                "gain_db": float(gain),
                "phase_deg": float(_wrap(phase)),
                "confidence": 0.99,
            }
        )
    return points


def _stats(values):
    if not values:
        return {"count": 0, "mean": None, "median": None, "p95": None, "max": None}
    array = np.asarray(values, dtype=float)
    return {
        "count": int(len(array)),
        "mean": float(np.mean(array)),
        "median": float(np.median(array)),
        "p95": float(np.percentile(array, 95)),
        "max": float(np.max(array)),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="")
    p = parser.parse_args()
    rng = np.random.default_rng(20261221)
    counters = {}
    overall_cutoff_errors = []
    overall_order_errors = []
    overall_q_errors = []
    overall_failures = []
    false_anomalies_clean = 0
    total = 0

    def bucket(category):
        return counters.setdefault(
            category,
            {
                "count": 0,
                "cutoff_estimated": 0,
                "cutoff_missing": 0,
                "cutoff_relative_error_percent": [],
                "order_estimated": 0,
                "order_abs_error": [],
                "q_estimated": 0,
                "q_relative_error_percent": [],
                "no_fabrication_checks": 0,
                "no_fabrication_violations": 0,
                "anomaly_checks": 0,
                "anomaly_failures": 0,
                "duplicate_checks": 0,
                "duplicate_failures": 0,
                "phase_wrap_checks": 0,
                "phase_wrap_failures": 0,
                "suggestion_checks": 0,
                "suggestion_failures": 0,
                "clean_false_anomalies": 0,
                "false_anomaly_examples": [],
                "failures": [],
            },
        )

    def record_failure(category, scenario, message):
        entry = {"scenario": scenario, "message": message}
        bucket(category)["failures"].append(entry)
        overall_failures.append({"category": category, **entry})

    def evaluate(
        category,
        scenario_id,
        kind,
        params,
        frequencies,
        *,
        phase_noise=0.0,
        duplicate_indices=(),
        outlier=None,
        expected_none=False,
        check_suggestion=False,
        check_phase_wrap=False,
        clean=True,
        circuit_type="auto",
    ):
        nonlocal total, false_anomalies_clean
        total += 1
        data = bucket(category)
        data["count"] += 1
        reference = _reference(kind, params)
        frequencies = sorted(set(float(f) for f in frequencies if f > 0))
        points = _make_points(frequencies, reference["func"], phase_noise=phase_noise, rng=rng)
        expected_outlier_frequency = None
        if duplicate_indices:
            for index in duplicate_indices:
                if 0 < index < len(points) - 1:
                    clone = dict(points[index])
                    clone["frequency_hz"] = points[index]["frequency_hz"] * (1.0 + 1e-4)
                    clone["gain_db"] += 0.05
                    points.append(clone)
            points.sort(key=lambda item: item["frequency_hz"])
            data["duplicate_checks"] += 1
        if outlier is not None:
            index, gain_shift, phase_shift = outlier
            points[index]["gain_db"] += gain_shift
            points[index]["phase_deg"] = _wrap(points[index]["phase_deg"] + phase_shift)
            expected_outlier_frequency = points[index]["frequency_hz"]
        result = experimental_bode.analyze_bode(points, circuit_type=circuit_type)
        if clean and result["anomalous_point_count"]:
            false_anomalies_clean += result["anomalous_point_count"]
            data["clean_false_anomalies"] += result["anomalous_point_count"]
            if len(data["false_anomaly_examples"]) < 5:
                data["false_anomaly_examples"].append(
                    {
                        "scenario": scenario_id,
                        "frequencies": [item["frequency_hz"] for item in result.get("anomalies", [])],
                    }
                )
        if check_phase_wrap:
            data["phase_wrap_checks"] += 1
            phase_true = reference["phase_true"]
            # compare on merged points using the continuous analytic phase
            true_seq = np.array(
                [phase_true(float(p["frequency_hz"])) for p in result["points"]]
            )
            measured_seq = np.array([p["phase_unwrapped_deg"] for p in result["points"]])
            if len(true_seq):
                shift = round((true_seq[0] - measured_seq[0]) / 360.0) * 360.0
                error = float(np.max(np.abs(measured_seq - (true_seq - shift))))
                if error > 1e-6:
                    data["phase_wrap_failures"] += 1
                    record_failure(category, scenario_id, f"phase unwrap error {error:.6g} deg")
        if expected_none:
            data["no_fabrication_checks"] += 1
            cutoff_value = result.get("cutoff_frequency_hz")
            bandwidth_value = result.get("bandwidth_hz")
            if cutoff_value is not None or bandwidth_value is not None:
                data["no_fabrication_violations"] += 1
                record_failure(
                    category,
                    scenario_id,
                    f"fabricated cutoff={cutoff_value!r} bandwidth={bandwidth_value!r}",
                )
        else:
            cutoff = result.get("cutoff_frequency_hz")
            reference_cutoff = reference.get("cutoff")
            if cutoff is None or reference_cutoff is None:
                data["cutoff_missing"] += 1
            else:
                data["cutoff_estimated"] += 1
                error = 100.0 * abs(float(cutoff) - float(reference_cutoff)) / abs(float(reference_cutoff))
                data["cutoff_relative_error_percent"].append(error)
                overall_cutoff_errors.append(error)
                limit = 12.0 if category == "noisy_phase" else 8.0
                if error > limit:
                    record_failure(category, scenario_id, f"cutoff error {error:.2f}%")
            order = result.get("filter_order_estimate")
            if order is not None and reference.get("order") is not None:
                data["order_estimated"] += 1
                error = abs(float(order) - float(reference["order"]))
                data["order_abs_error"].append(error)
                overall_order_errors.append(error)
                if round(float(order)) != int(round(float(reference["order"]))):
                    record_failure(category, scenario_id, f"order estimate {order:.2f} vs {reference['order']}")
            if reference.get("q") is not None:
                q_value = result.get("quality_factor_q")
                if q_value is not None:
                    data["q_estimated"] += 1
                    error = 100.0 * abs(float(q_value) - float(reference["q"])) / float(reference["q"])
                    data["q_relative_error_percent"].append(error)
                    overall_q_errors.append(error)
                    if error > 30.0:
                        record_failure(category, scenario_id, f"Q error {error:.2f}%")
            if expected_outlier_frequency is not None:
                data["anomaly_checks"] += 1
                detected = [item["frequency_hz"] for item in result.get("anomalies", [])]
                if not any(abs(freq - expected_outlier_frequency) < 1e-6 for freq in detected):
                    data["anomaly_failures"] += 1
                    record_failure(category, scenario_id, f"outlier at {expected_outlier_frequency} not detected")
                if not any(
                    item["kind"] == "outlier_recheck"
                    and abs(item["frequency_hz"] - expected_outlier_frequency) < 1e-3
                    for item in result.get("next_measurement_suggestions", [])
                ):
                    data["suggestion_failures"] += 1
                    record_failure(category, scenario_id, "missing outlier recheck suggestion")
        if duplicate_indices:
            expected_distinct = len(frequencies)
            if result["point_count"] != expected_distinct:
                data["duplicate_failures"] += 1
                record_failure(
                    category,
                    scenario_id,
                    f"duplicate merge count {result['point_count']} vs {expected_distinct}",
                )
        if check_suggestion:
            data["suggestion_checks"] += 1
            if not result.get("next_measurement_suggestions"):
                data["suggestion_failures"] += 1
                record_failure(category, scenario_id, "no next-measurement suggestions produced")
        return result

    # Dense analytic sweeps (low-pass, high-pass, band-pass, band-stop, high-Q, cascaded).
    for fc in (100.0, 500.0, 1000.0, 5000.0):
        for n in (21, 25, 31, 41, 55, 81):
            evaluate(
                "lowpass", f"lowpass_{fc:g}_{n}", "lowpass", {"fc": fc},
                np.geomspace(fc / 30, fc * 30, n), check_phase_wrap=True,
            )
            evaluate(
                "highpass", f"highpass_{fc:g}_{n}", "highpass", {"fc": fc},
                np.geomspace(fc / 30, fc * 30, n), check_phase_wrap=True,
            )
    for f0 in (500.0, 2000.0):
        for q in (1.5, 2.0, 5.0):
            for n in (41, 61, 81, 101, 121):
                evaluate(
                    "bandpass", f"bandpass_{f0:g}_{q}_{n}", "bandpass", {"f0": f0, "q": q},
                    np.geomspace(f0 / 40, f0 * 40, n),
                )
    for f0 in (500.0, 2000.0):
        for q in (1.5, 2.0):
            for n in (41, 61, 81):
                evaluate(
                    "bandstop", f"bandstop_{f0:g}_{q}_{n}", "bandstop", {"f0": f0, "q": q},
                    np.geomspace(f0 / 40, f0 * 40, n),
                )
    for f0 in (1000.0, 5000.0):
        for q in (10.0, 20.0):
            for n in (161, 241, 321, 401):
                evaluate(
                    "high_q", f"highq_{f0:g}_{q}_{n}", "bandpass", {"f0": f0, "q": q},
                    np.geomspace(f0 / 1.5, f0 * 1.5, n),
                )
    for order in (2, 3, 4):
        for fc in (200.0, 1000.0, 5000.0):
            for n in (31, 41, 61, 81):
                cutoff = fc * math.sqrt(2.0 ** (1.0 / order) - 1.0)
                evaluate(
                    "cascaded", f"cascaded_{order}_{fc:g}_{n}", "cascaded", {"fc": fc, "order": order},
                    np.geomspace(cutoff / 50, cutoff * 50, n),
                )

    # Sparse measurements and suggestions.
    for fc in (100.0, 1000.0, 5000.0):
        sparse_patterns = [
            ("passband_tail", [fc / 4, fc / 2, fc * 0.8, fc * 1.2, fc * 2, fc * 8]),
            ("edge_only", [fc / 8, fc * 8]),
            ("few_points", [fc / 2, fc * 2, fc * 10]),
            ("wide_gap", [fc / 20, fc * 0.3, fc * 20]),
        ]
        for name, freqs in sparse_patterns:
            evaluate("sparse", f"sparse_lp_{fc:g}_{name}", "lowpass", {"fc": fc}, freqs, check_suggestion=True)
            evaluate("sparse", f"sparse_hp_{fc:g}_{name}", "highpass", {"fc": fc}, freqs, check_suggestion=True)
    for f0 in (500.0, 2000.0, 5000.0):
        for q in (2.0, 5.0):
            for name, freqs in (
                ("peak_only", [f0 / 10, f0, f0 * 10]),
                ("gap", [f0 / 20, f0 / 2, f0 * 2, f0 * 20]),
            ):
                evaluate("sparse", f"sparse_bp_{f0:g}_{q}_{name}", "bandpass", {"f0": f0, "q": q}, freqs, check_suggestion=True)

    # Irregular frequency spacing.
    for fc in (100.0, 1000.0, 5000.0):
        for seed in range(3):
            local_rng = np.random.default_rng(1000 + seed + int(fc))
            base = np.geomspace(fc / 40, fc * 40, 36)
            jitter = local_rng.uniform(-0.02, 0.02, len(base))
            freqs = base * (10.0 ** jitter)
            evaluate("irregular", f"irregular_lp_{fc:g}_{seed}", "lowpass", {"fc": fc}, freqs)
            evaluate("irregular", f"irregular_hp_{fc:g}_{seed}", "highpass", {"fc": fc}, freqs)
    for f0 in (500.0, 2000.0):
        for seed in range(3):
            local_rng = np.random.default_rng(2000 + seed + int(f0))
            base = np.geomspace(f0 / 40, f0 * 40, 51)
            freqs = base * (10.0 ** local_rng.uniform(-0.025, 0.025, len(base)))
            evaluate("irregular", f"irregular_bp_{f0:g}_{seed}", "bandpass", {"f0": f0, "q": 2.0}, freqs)
            evaluate("irregular", f"irregular_bs_{f0:g}_{seed}", "bandstop", {"f0": f0, "q": 2.0}, freqs)

    # Noisy phase (deterministic Gaussian noise).
    for fc in (100.0, 1000.0, 5000.0):
        for noise_deg in (0.5, 1.5, 4.0, 8.0):
            freqs = np.geomspace(fc / 30, fc * 30, 51)
            evaluate("noisy_phase", f"noisy_lp_{fc:g}_{noise_deg}", "lowpass", {"fc": fc}, freqs, phase_noise=noise_deg, clean=False)
            evaluate("noisy_phase", f"noisy_hp_{fc:g}_{noise_deg}", "highpass", {"fc": fc}, freqs, phase_noise=noise_deg, clean=False)
    for f0 in (500.0, 2000.0):
        for noise_deg in (0.5, 2.0, 5.0):
            freqs = np.geomspace(f0 / 30, f0 * 30, 61)
            evaluate("noisy_phase", f"noisy_bp_{f0:g}_{noise_deg}", "bandpass", {"f0": f0, "q": 2.0}, freqs, phase_noise=noise_deg, clean=False)
            evaluate("noisy_phase", f"noisy_bs_{f0:g}_{noise_deg}", "bandstop", {"f0": f0, "q": 2.0}, freqs, phase_noise=noise_deg, clean=False)

    # Phase wrapping (explicit checks; includes >360 degree phase spans).
    for fc in (100.0, 1000.0, 5000.0):
        evaluate("phase_wrap", f"wrap_cascade_{fc:g}", "cascaded", {"fc": fc, "order": 4},
                 np.geomspace(fc / 200, fc * 200, 51), check_phase_wrap=True)
    for f0 in (500.0, 2000.0):
        for q in (2.0, 5.0):
            evaluate("phase_wrap", f"wrap_bp_{f0:g}_{q}", "bandpass", {"f0": f0, "q": q},
                     np.geomspace(f0 / 50, f0 * 50, 61), check_phase_wrap=True)
            evaluate("phase_wrap", f"wrap_bs_{f0:g}_{q}", "bandstop", {"f0": f0, "q": q},
                     np.geomspace(f0 / 50, f0 * 50, 61), check_phase_wrap=True)

    # Duplicate frequencies.
    for fc in (100.0, 1000.0, 5000.0):
        freqs = np.geomspace(fc / 30, fc * 30, 41)
        evaluate("duplicates", f"dup_lp_{fc:g}", "lowpass", {"fc": fc}, freqs, duplicate_indices=(10, 20, 30))
        evaluate("duplicates", f"dup_hp_{fc:g}", "highpass", {"fc": fc}, freqs, duplicate_indices=(11, 21, 31))
    for f0 in (500.0, 2000.0):
        freqs = np.geomspace(f0 / 40, f0 * 40, 51)
        for q in (2.0, 5.0):
            evaluate("duplicates", f"dup_bp_{f0:g}_{q}", "bandpass", {"f0": f0, "q": q}, freqs, duplicate_indices=(12, 25, 38))
            evaluate("duplicates", f"dup_bs_{f0:g}_{q}", "bandstop", {"f0": f0, "q": q}, freqs, duplicate_indices=(12, 25, 38))

    # Outliers: gain-only, phase-only and combined.
    for fc in (100.0, 1000.0, 5000.0):
        freqs = np.geomspace(fc / 30, fc * 30, 31)
        for index, gain_shift, phase_shift, label in ((8, 12.0, 0.0, "gain"), (16, 0.0, 80.0, "phase"), (22, 15.0, 60.0, "both")):
            evaluate("outliers", f"outlier_lp_{fc:g}_{label}", "lowpass", {"fc": fc}, freqs, outlier=(index, gain_shift, phase_shift), clean=False)
    for f0 in (500.0, 2000.0):
        freqs = np.geomspace(f0 / 40, f0 * 40, 41)
        for index, gain_shift, phase_shift, label in ((10, 12.0, 30.0, "gain"), (25, 0.0, 75.0, "phase")):
            evaluate("outliers", f"outlier_bp_{f0:g}_{label}", "bandpass", {"f0": f0, "q": 2.0}, freqs, outlier=(index, gain_shift, phase_shift), clean=False)
            evaluate("outliers", f"outlier_bs_{f0:g}_{label}", "bandstop", {"f0": f0, "q": 2.0}, freqs, outlier=(index, gain_shift, phase_shift), clean=False)

    # Missing measurements: no fabricated cutoff/bandwidth when crossings are absent.
    for fc in (100.0, 1000.0, 5000.0):
        evaluate("missing", f"missing_lp_passband_only_{fc:g}", "lowpass", {"fc": fc},
                 np.geomspace(fc / 100, fc / 3, 12), expected_none=True)
        evaluate("missing", f"missing_lp_stopband_only_{fc:g}", "lowpass", {"fc": fc},
                 np.geomspace(fc * 2, fc * 100, 12), expected_none=True)
        evaluate("missing", f"missing_hp_stopband_only_{fc:g}", "highpass", {"fc": fc},
                 np.geomspace(fc * 2, fc * 100, 12), expected_none=True)
        evaluate("missing", f"missing_hp_passband_only_{fc:g}", "highpass", {"fc": fc},
                 np.geomspace(fc / 100, fc / 3, 12), expected_none=True)
    for f0 in (500.0, 2000.0):
        evaluate("missing", f"missing_bp_low_side_{f0:g}", "bandpass", {"f0": f0, "q": 2.0},
                 np.geomspace(f0 * 0.95, f0 * 20, 16), expected_none=True, circuit_type="bandpass")
        evaluate("missing", f"missing_bp_high_side_{f0:g}", "bandpass", {"f0": f0, "q": 2.0},
                 np.geomspace(f0 / 20, f0 * 1.05, 16), expected_none=True, circuit_type="bandpass")
        evaluate("missing", f"missing_bs_low_side_{f0:g}", "bandstop", {"f0": f0, "q": 2.0},
                 np.geomspace(f0, f0 * 20, 16), expected_none=True, circuit_type="bandstop")
        evaluate("missing", f"missing_bs_high_side_{f0:g}", "bandstop", {"f0": f0, "q": 2.0},
                 np.geomspace(f0 / 20, f0, 16), expected_none=True, circuit_type="bandstop")

    category_summary = {}
    for name, data in counters.items():
        category_summary[name] = {
            "count": data["count"],
            "cutoff_estimated": data["cutoff_estimated"],
            "cutoff_missing": data["cutoff_missing"],
            "cutoff_relative_error_percent": _stats(data["cutoff_relative_error_percent"]),
            "order_estimated": data["order_estimated"],
            "order_abs_error": _stats(data["order_abs_error"]),
            "q_estimated": data["q_estimated"],
            "q_relative_error_percent": _stats(data["q_relative_error_percent"]),
            "no_fabrication_checks": data["no_fabrication_checks"],
            "no_fabrication_violations": data["no_fabrication_violations"],
            "anomaly_checks": data["anomaly_checks"],
            "anomaly_failures": data["anomaly_failures"],
            "duplicate_checks": data["duplicate_checks"],
            "duplicate_failures": data["duplicate_failures"],
            "phase_wrap_checks": data["phase_wrap_checks"],
            "phase_wrap_failures": data["phase_wrap_failures"],
            "suggestion_checks": data["suggestion_checks"],
            "suggestion_failures": data["suggestion_failures"],
            "clean_false_anomalies": data["clean_false_anomalies"],
            "false_anomaly_examples": data["false_anomaly_examples"],
            "failures": data["failures"][:8],
        }
    report = {
        "benchmark": "phase4_engineering_validation",
        "seed": 20261221,
        "total_scenarios": total,
        "categories": category_summary,
        "overall": {
            "cutoff_relative_error_percent": _stats(overall_cutoff_errors),
            "order_abs_error": _stats(overall_order_errors),
            "q_relative_error_percent": _stats(overall_q_errors),
            "clean_false_positive_anomalies": false_anomalies_clean,
            "failure_count": len(overall_failures),
            "failures": overall_failures[:20],
        },
    }
    text = json.dumps(report, indent=2)
    if p.output:
        Path(p.output).write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()

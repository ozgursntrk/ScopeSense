"""Independent analytic validation bench for CSV transfer and Bode analysis.

The reference values come directly from closed-form circuit equations using
component values; no result from ``lab.csv_transfer`` or
``lab.experimental_bode`` is used as a reference.  Each case is written as a
deterministic multi-channel CSV (with varying units, delimiters, metadata and
shared/separate time axes), parsed by ``lab.scope_csv``, analyzed by
``lab.csv_transfer`` and, for frequency-selective circuits, assembled into an
experimental Bode sweep.

Run from the repository root::

    python tools/csv_transfer_bench.py

The script emits deterministic JSON to stdout; ``--output PATH`` also writes
the same JSON to a file.  Noise-free and noisy statistics are reported
separately, including failures and missing feature estimates.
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

from lab import csv_transfer, experimental_bode, scope_csv  # noqa: E402


def _wrap_deg(angle):
    return (float(angle) + 180.0) % 360.0 - 180.0


def _phase_error(measured, reference):
    return abs(_wrap_deg(measured - reference))


# ---------------------------------------------------------------------------
# Independent analytic circuit equations (component values -> H(jw))
# ---------------------------------------------------------------------------
def _rc_lowpass(f, r, c):
    omega = 2.0 * math.pi * f
    h = 1.0 / (1.0 + 1j * omega * r * c)
    fc = 1.0 / (2.0 * math.pi * r * c)
    return {
        "h": h,
        "fc": fc,
        "lower": None,
        "upper": fc,
        "bandwidth": fc,
        "type": "lowpass",
    }


def _rc_highpass(f, r, c):
    omega = 2.0 * math.pi * f
    s_rc = 1j * omega * r * c
    h = s_rc / (1.0 + s_rc)
    fc = 1.0 / (2.0 * math.pi * r * c)
    return {
        "h": h,
        "fc": fc,
        "lower": fc,
        "upper": None,
        "bandwidth": None,
        "type": "highpass",
    }


def _rlc_bandpass(f, inductance, c, r):
    omega = 2.0 * math.pi * f
    h = r / (r + 1j * omega * inductance + 1.0 / (1j * omega * c))
    f0 = 1.0 / (2.0 * math.pi * math.sqrt(inductance * c))
    q = (1.0 / r) * math.sqrt(inductance / c)
    root = math.sqrt(1.0 + 1.0 / (4.0 * q * q))
    lower = f0 * (root - 1.0 / (2.0 * q))
    upper = f0 * (root + 1.0 / (2.0 * q))
    return {
        "h": h,
        "fc": f0,
        "lower": lower,
        "upper": upper,
        "bandwidth": upper - lower,
        "q": q,
        "type": "bandpass",
    }


def _inverting_amp(f, rin, rf):
    return {"h": complex(-rf / rin, 0.0), "fc": None, "lower": None, "upper": None, "bandwidth": None, "type": "inverting_amplifier"}


def _non_inverting_amp(f, rg, rf):
    return {"h": complex(1.0 + rf / rg, 0.0), "fc": None, "lower": None, "upper": None, "bandwidth": None, "type": "non_inverting_amplifier"}


def _integrator(f, r, c):
    omega = 2.0 * math.pi * f
    h = -1.0 / (1j * omega * r * c)
    fc = 1.0 / (2.0 * math.pi * r * c)
    return {"h": h, "fc": fc, "lower": None, "upper": None, "bandwidth": None, "type": "integrator"}


def _differentiator(f, r, c):
    omega = 2.0 * math.pi * f
    h = -1j * omega * r * c
    fc = 1.0 / (2.0 * math.pi * r * c)
    return {"h": h, "fc": fc, "lower": None, "upper": None, "bandwidth": None, "type": "differentiator"}


CIRCUITS = {
    "rc_lowpass": {
        "function": _rc_lowpass,
        "sweep": True,
        "configs": [(1_000.0, 1e-6), (2_200.0, 220e-9), (4_700.0, 47e-9)],
    },
    "rc_highpass": {
        "function": _rc_highpass,
        "sweep": True,
        "configs": [(1_000.0, 1e-6), (1_500.0, 100e-9), (470.0, 1e-6)],
    },
    "rlc_bandpass": {
        "function": _rlc_bandpass,
        "sweep": True,
        "configs": [(10e-3, 1e-6, 40.0), (47e-3, 100e-9, 300.0), (100e-3, 220e-9, 337.0)],
    },
    "inverting_amplifier": {
        "function": _inverting_amp,
        "sweep": False,
        "configs": [(10e3, 20e3), (4_700.0, 47e3)],
    },
    "non_inverting_amplifier": {
        "function": _non_inverting_amp,
        "sweep": False,
        "configs": [(10e3, 10e3), (4_700.0, 47e3)],
    },
    "integrator": {
        "function": _integrator,
        "sweep": False,
        "configs": [(1_000.0, 1e-6), (2_200.0, 470e-9)],
    },
    "differentiator": {
        "function": _differentiator,
        "sweep": False,
        "configs": [(1_000.0, 100e-9), (10e3, 22e-9)],
    },
}


# ---------------------------------------------------------------------------
# Deterministic multi-channel CSV writer (various units/delimiters/layouts)
# ---------------------------------------------------------------------------
STYLES = [
    # (delimiter, decimal, time_in_unit, time_out_unit, input_unit, output_unit)
    (",", ".", ("ms", 1e3), ("us", 1e6), ("mV", 1e3), ("V", 1.0)),
    (";", ",", ("us", 1e6), ("ms", 1e3), ("V", 1.0), ("mV", 1e3)),
    ("\t", ".", ("s", 1.0), ("us", 1e6), ("mV", 1e3), ("uV", 1e6)),
    (",", ",", ("ms", 1e3), ("us", 1e6), ("V", 1.0), ("mV", 1e3)),
    (",", ".", ("ms", 1e3), ("us", 1e6), ("mV", 1e3), ("V", 1.0)),
    (",", ".", ("ms", 1e3), ("us", 1e6), ("mV", 1e3), ("V", 1.0)),
]


def _fmt_value(value, decimal):
    text = f"{value:.12e}"
    return text.replace(".", ",") if decimal == "," else text


def _csv_bytes(t_in, v_in, t_out, v_out, style_index, shared_time, seed):
    style = STYLES[style_index % len(STYLES)]
    delimiter, decimal, time_in_unit, time_out_unit, input_unit, output_unit = style
    quoted = style_index == 2 or (delimiter == "," and decimal == ",")
    swapped = style_index == 5
    unit_row = style_index == 4
    metadata = style_index == 4
    time_in_scale = time_in_unit[1]
    time_out_scale = time_out_unit[1]
    input_scale = input_unit[1]
    output_scale = output_unit[1]

    def cell(text):
        if quoted and str(text):
            return f'"{text}"'
        return str(text)

    lines = []
    if metadata:
        lines.extend(
            [
                "ScopeSense Transfer Bench",
                "Model,SB-2",
                "Serial Number,SN-2026",
                "Sample Rate,1.000000e+06",
                f"Seed,{seed}",
                "2026,12",
            ]
        )
    if shared_time:
        if unit_row:
            header = "Time,Input,Output"
            unit_line = delimiter.join(
                [time_in_unit[0], input_unit[0], output_unit[0]]
            )
        elif swapped:
            header = delimiter.join(
                [f"Output ({output_unit[0]})", f"time_{time_in_unit[0]}", f"Input ({input_unit[0]})"]
            )
            unit_line = None
        else:
            header = delimiter.join(
                [f"Time ({time_in_unit[0]})", f"Input ({input_unit[0]})", f"Output ({output_unit[0]})"]
            )
            unit_line = None
        lines.append(header)
        if unit_line is not None:
            lines.append(unit_line)
        for ti, vi, vo in zip(t_in, v_in, v_out, strict=True):
            tv = _fmt_value(ti * time_in_scale, decimal)
            iv = _fmt_value(vi * input_scale, decimal)
            ov = _fmt_value(vo * output_scale, decimal)
            if swapped:
                cells = [cell(ov), cell(tv), cell(iv)]
            else:
                cells = [cell(tv), cell(iv), cell(ov)]
            lines.append(delimiter.join(cells))
    else:
        count = max(len(t_in), len(t_out))
        if unit_row:
            header = delimiter.join(["Time 1", "Input", "Time 2", "Output"])
            unit_line = delimiter.join(
                [time_in_unit[0], input_unit[0], time_out_unit[0], output_unit[0]]
            )
        elif swapped:
            header = delimiter.join(
                [
                    f"Input ({input_unit[0]})",
                    f"Time 1 ({time_in_unit[0]})",
                    f"Output ({output_unit[0]})",
                    f"Time 2 ({time_out_unit[0]})",
                ]
            )
            unit_line = None
        else:
            header = delimiter.join(
                [
                    f"Time 1 ({time_in_unit[0]})",
                    f"Input ({input_unit[0]})",
                    f"Time 2 ({time_out_unit[0]})",
                    f"Output ({output_unit[0]})",
                ]
            )
            unit_line = None
        lines.append(header)
        if unit_line is not None:
            lines.append(unit_line)
        for index in range(count):
            if index < len(t_in):
                tin = _fmt_value(t_in[index] * time_in_scale, decimal)
                vin = _fmt_value(v_in[index] * input_scale, decimal)
            else:
                tin = vin = ""
            if index < len(t_out):
                tout = _fmt_value(t_out[index] * time_out_scale, decimal)
                vout = _fmt_value(v_out[index] * output_scale, decimal)
            else:
                tout = vout = ""
            if swapped:
                cells = [cell(vin), cell(tin), cell(vout), cell(tout)]
            else:
                cells = [cell(tin), cell(vin), cell(tout), cell(vout)]
            lines.append(delimiter.join(cells))
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    if style_index == 4:
        payload = b"\xef\xbb\xbf" + payload
    return payload


def _generate_measurement(circuit_name, config, frequency, noisy, combo_index, seed):
    circuit = CIRCUITS[circuit_name]
    reference = circuit["function"](frequency, *config)
    h = reference["h"]
    gain = abs(h)
    phase = math.degrees(math.atan2(h.imag, h.real))
    if circuit_name == "differentiator":
        amplitude_in = 0.25
    elif circuit_name == "integrator":
        amplitude_in = 0.8
    elif circuit_name in ("inverting_amplifier", "non_inverting_amplifier"):
        amplitude_in = 0.3 / max(1.0, gain)
    else:
        amplitude_in = 1.0
    offset_in = (-0.25, 0.15, 0.4, -0.1)[combo_index % 4]
    offset_out = (-0.4, 0.25, 0.6, 0.05)[(combo_index + 1) % 4]
    phase_in = (0.0, 17.0, -23.0, 31.0)[(combo_index + 2) % 4]
    cycles = (6.37, 8.83, 11.29, 13.61)[combo_index % 4]
    spc_in = (36, 44, 52, 60)[(combo_index // 4) % 4]
    if combo_index % 3 == 0:
        ratio = 1.0
    else:
        ratio = (0.8, 1.25, 1.5, 0.75)[(combo_index // 3) % 4]
    spc_out = max(24, int(round(spc_in * ratio)))
    fs_in = frequency * spc_in
    fs_out = frequency * spc_out
    duration = cycles / frequency
    n_in = max(64, int(round(duration * fs_in)))
    n_out = max(64, int(round(duration * fs_out)))
    t_in = np.arange(n_in, dtype=float) / fs_in
    t_out = np.arange(n_out, dtype=float) / fs_out
    omega = 2.0 * math.pi * frequency
    phase_rad = math.radians(phase_in)
    shared = ratio == 1.0
    if shared:
        t_out = t_in
        n_out = n_in
    v_in = offset_in + amplitude_in * np.sin(omega * t_in + phase_rad)
    v_out = offset_out + amplitude_in * gain * np.sin(
        omega * t_out + phase_rad + math.radians(phase)
    )
    if noisy:
        rng = np.random.default_rng(seed)
        sigma = 0.003 * amplitude_in
        v_in = v_in + rng.normal(0.0, sigma, len(t_in))
        v_out = v_out + rng.normal(0.0, sigma, len(t_out))
    raw = _csv_bytes(t_in, v_in, t_out, v_out, combo_index % len(STYLES), shared, seed)
    reference.update(
        {
            "gain_db": 20.0 * math.log10(max(gain, 1e-300)),
            "phase_deg": phase,
            "dc_difference": offset_out - offset_in,
            "shared_time": shared,
            "samples_in": len(t_in),
            "samples_out": len(t_out),
        }
    )
    return raw, reference


def _error_stats(values):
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


def _new_bucket():
    return {
        "measurements_attempted": 0,
        "measurements_succeeded": 0,
        "measurements_failed": 0,
        "failure_examples": [],
        "errors": {
            "frequency_hz": [],
            "frequency_percent": [],
            "gain_db": [],
            "phase_deg": [],
            "dc_offset_v": [],
            "confidence": [],
            "cutoff_percent": [],
            "lower_cutoff_percent": [],
            "upper_cutoff_percent": [],
            "bandwidth_percent": [],
        },
        "bode_sweeps": {
            "attempted": 0,
            "completed": 0,
            "measurement_failures": 0,
            "cutoff_missing": 0,
            "bandwidth_missing": 0,
            "wrong_circuit_type": 0,
            "cutoff_warnings": [],
            "bandwidth_warnings": [],
        },
    }


def _finalize_bucket(bucket):
    return {
        "measurements_attempted": bucket["measurements_attempted"],
        "measurements_succeeded": bucket["measurements_succeeded"],
        "measurements_failed": bucket["measurements_failed"],
        "failure_examples": bucket["failure_examples"],
        "errors": {name: _error_stats(values) for name, values in bucket["errors"].items()},
        "bode_sweeps": bucket["bode_sweeps"],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="")
    parser.add_argument("--seed", type=int, default=20261221)
    args = parser.parse_args()

    conditions = {
        "noise_free": {"noisy": False, "overall": _new_bucket(), "by_circuit": {}},
        "noisy": {"noisy": True, "overall": _new_bucket(), "by_circuit": {}},
    }
    combo_index = 0
    for circuit_name, circuit in CIRCUITS.items():
        for condition_name, condition in conditions.items():
            condition["by_circuit"].setdefault(circuit_name, _new_bucket())
        for config_index, config in enumerate(circuit["configs"]):
            if circuit["sweep"]:
                reference = circuit["function"](1.0, *config)
                center = reference["fc"]
                frequencies = np.geomspace(center / 30.0, center * 30.0, 25)
            elif circuit_name in ("inverting_amplifier", "non_inverting_amplifier"):
                base = (80.0 + 40.0 * config_index) * np.array([1.0, 2.7, 9.0, 27.0, 81.0])
                frequencies = base
            elif circuit_name == "integrator":
                reference = circuit["function"](1.0, *config)
                fc = reference["fc"]
                frequencies = fc * (1.5 + 0.2 * config_index) * np.array([1.0, 2.0, 4.0, 8.0, 16.0])
            else:  # differentiator
                reference = circuit["function"](1.0, *config)
                fc = reference["fc"]
                frequencies = fc * (0.12 + 0.02 * config_index) * np.array([1.0, 2.0, 4.0, 8.0, 16.0])

            for condition_name, condition in conditions.items():
                noisy = condition["noisy"]
                points = []
                measured_this_sweep = 0
                failures_this_sweep = 0
                for frequency in frequencies:
                    combo_index += 1
                    seed = args.seed + combo_index * 101
                    raw, ref = _generate_measurement(
                        circuit_name, config, float(frequency), noisy, combo_index, seed
                    )
                    overall = condition["overall"]
                    by_circuit = condition["by_circuit"][circuit_name]
                    overall["measurements_attempted"] += 1
                    by_circuit["measurements_attempted"] += 1
                    try:
                        pair = scope_csv.read_channel_pair(raw, "Input", "Output")
                        result = csv_transfer.analyze_channels(pair.input, pair.output)
                        frequency_error = abs(result["frequency_hz"] - float(frequency))
                        gain_error = abs(result["gain_db"] - ref["gain_db"])
                        phase_error = _phase_error(result["phase_deg"], ref["phase_deg"])
                        dc_error = abs(result["dc_offset_difference_v"] - ref["dc_difference"])
                        for target in (overall, by_circuit):
                            target["measurements_succeeded"] += 1
                            target["errors"]["frequency_hz"].append(frequency_error)
                            target["errors"]["frequency_percent"].append(
                                100.0 * frequency_error / float(frequency)
                            )
                            target["errors"]["gain_db"].append(gain_error)
                            target["errors"]["phase_deg"].append(phase_error)
                            target["errors"]["dc_offset_v"].append(dc_error)
                            target["errors"]["confidence"].append(result["confidence"])
                        if circuit["sweep"]:
                            points.append(result)
                            measured_this_sweep += 1
                    except Exception as exc:  # noqa: BLE001 - report every failure honestly
                        failures_this_sweep += 1
                        for target in (overall, by_circuit):
                            target["measurements_failed"] += 1
                            if len(target["failure_examples"]) < 8:
                                target["failure_examples"].append(
                                    {
                                        "circuit": circuit_name,
                                        "config_index": config_index,
                                        "frequency_hz": float(frequency),
                                        "error": f"{type(exc).__name__}: {exc}",
                                    }
                                )
                if circuit["sweep"]:
                    overall_sweeps = condition["overall"]["bode_sweeps"]
                    circuit_sweeps = condition["by_circuit"][circuit_name]["bode_sweeps"]
                    for sweeps in (overall_sweeps, circuit_sweeps):
                        sweeps["attempted"] += 1
                        sweeps["measurement_failures"] += failures_this_sweep
                    if not points:
                        for sweeps in (overall_sweeps, circuit_sweeps):
                            sweeps["cutoff_missing"] += 1
                            sweeps["bandwidth_missing"] += 1
                        continue
                    try:
                        bode = experimental_bode.analyze_bode(points, circuit_type="auto")
                        for sweeps in (overall_sweeps, circuit_sweeps):
                            sweeps["completed"] += 1
                            if bode["circuit_type"] != ref["type"]:
                                sweeps["wrong_circuit_type"] += 1
                        reference_center = _rlc_bandpass(1.0, *config)["fc"] if circuit_name == "rlc_bandpass" else circuit["function"](1.0, *config)["fc"]
                        reference = circuit["function"](reference_center, *config)
                        cutoff = bode.get("cutoff_frequency_hz")
                        if cutoff is None:
                            for sweeps in (overall_sweeps, circuit_sweeps):
                                sweeps["cutoff_missing"] += 1
                                if len(sweeps["cutoff_warnings"]) < 4:
                                    sweeps["cutoff_warnings"].append(
                                        {
                                            "circuit": circuit_name,
                                            "config_index": config_index,
                                            "warnings": bode.get("warnings", [])[:3],
                                        }
                                    )
                        else:
                            cutoff_pct = 100.0 * abs(cutoff - reference["fc"]) / reference["fc"]
                            for target in (overall, by_circuit):
                                target["errors"]["cutoff_percent"].append(cutoff_pct)
                            if circuit_name == "rlc_bandpass":
                                lower = bode.get("lower_cutoff_hz")
                                upper = bode.get("upper_cutoff_hz")
                                for key, measured, expected in (
                                    ("lower_cutoff_percent", lower, reference["lower"]),
                                    ("upper_cutoff_percent", upper, reference["upper"]),
                                ):
                                    if measured is not None and expected:
                                        pct = 100.0 * abs(measured - expected) / expected
                                        for target in (overall, by_circuit):
                                            target["errors"][key].append(pct)
                        bandwidth = bode.get("bandwidth_hz")
                        if reference["bandwidth"] is None:
                            pass
                        elif bandwidth is None:
                            for sweeps in (overall_sweeps, circuit_sweeps):
                                sweeps["bandwidth_missing"] += 1
                                if len(sweeps["bandwidth_warnings"]) < 4:
                                    sweeps["bandwidth_warnings"].append(
                                        {
                                            "circuit": circuit_name,
                                            "config_index": config_index,
                                            "warnings": bode.get("warnings", [])[:3],
                                        }
                                    )
                        else:
                            bandwidth_pct = (
                                100.0
                                * abs(bandwidth - reference["bandwidth"])
                                / reference["bandwidth"]
                            )
                            for target in (overall, by_circuit):
                                target["errors"]["bandwidth_percent"].append(bandwidth_pct)
                    except Exception as exc:  # noqa: BLE001
                        for sweeps in (overall_sweeps, circuit_sweeps):
                            sweeps["cutoff_missing"] += 1
                            sweeps["bandwidth_missing"] += 1
                            if len(sweeps["cutoff_warnings"]) < 4:
                                sweeps["cutoff_warnings"].append(
                                    {"circuit": circuit_name, "error": f"{type(exc).__name__}: {exc}"}
                                )

    report = {
        "benchmark": "csv_transfer_analytic_validation",
        "deterministic_seed": args.seed,
        "total_combinations": combo_index,
        "circuits": list(CIRCUITS),
        "noise_free": {
            "measurements_attempted": conditions["noise_free"]["overall"]["measurements_attempted"],
            "measurements_succeeded": conditions["noise_free"]["overall"]["measurements_succeeded"],
            "measurements_failed": conditions["noise_free"]["overall"]["measurements_failed"],
            "overall": _finalize_bucket(conditions["noise_free"]["overall"]),
            "by_circuit": {
                name: _finalize_bucket(bucket)
                for name, bucket in conditions["noise_free"]["by_circuit"].items()
            },
        },
        "noisy": {
            "measurements_attempted": conditions["noisy"]["overall"]["measurements_attempted"],
            "measurements_succeeded": conditions["noisy"]["overall"]["measurements_succeeded"],
            "measurements_failed": conditions["noisy"]["overall"]["measurements_failed"],
            "overall": _finalize_bucket(conditions["noisy"]["overall"]),
            "by_circuit": {
                name: _finalize_bucket(bucket)
                for name, bucket in conditions["noisy"]["by_circuit"].items()
            },
        },
    }
    text = json.dumps(report, indent=2)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()

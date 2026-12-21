"""Independent deterministic AC validation benchmark for lab.linear_ac.

Generates at least 1000 deterministic linear AC circuit variations covering
RC/RL filters, series/parallel RLC, band-pass/notch filters, cascaded filters,
loaded dividers, Wien bridge, Twin-T, controlled-source amplifiers, coupled
feedback networks and random passive ladders.  Analytical references are
independent closed-form complex formulas/continued-fraction math; a
representative stratified subset is also swept with real local ngspice.
"""

from __future__ import annotations

import argparse
import cmath
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_SEED = 20261222
DEFAULT_COUNT = 1200
DEFAULT_NGSPICE_SAMPLES = 120
PHASE_MAGNITUDE_FLOOR = 1e-6
FAMILIES = [
    "rc_low_pass",
    "rc_high_pass",
    "rl_low_pass",
    "rl_high_pass",
    "series_rlc",
    "parallel_rlc",
    "band_pass",
    "notch",
    "cascaded_filter",
    "loaded_divider",
    "wien_bridge",
    "twin_t",
    "controlled_source_amp",
    "coupled_feedback",
    "random_passive_network",
]
RESISTOR_VALUES = [100.0, 220.0, 470.0, 680.0, 1e3, 1.5e3, 2.2e3, 3.3e3, 4.7e3, 10e3, 22e3, 47e3, 100e3]
CAP_VALUES = [1e-9, 2.2e-9, 4.7e-9, 10e-9, 22e-9, 47e-9, 100e-9, 220e-9, 470e-9, 1e-6, 4.7e-6]
INDUCTOR_VALUES = [1e-4, 2.2e-4, 4.7e-4, 1e-3, 2.2e-3, 4.7e-3, 1e-2, 2.2e-2, 4.7e-2, 1e-1]


def _fmt(value):
    if isinstance(value, str):
        return value
    return f"{float(value):.12g}"


def _node_name(rng, used):
    while True:
        candidate = "n" + "".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(3)) + str(rng.randint(1, 99))
        if candidate not in used and candidate != "0":
            used.add(candidate)
            return candidate


def _source_rows(rng, source_name, kind, drive_node, value=1.0):
    """Create a source with randomized orientation and return sign of drive."""
    sign = 1 if rng.random() < 0.5 else -1
    if kind == "V":
        nodes = [drive_node, "0"] if sign > 0 else ["0", drive_node]
    else:
        # MNA/ngspice current source p->n injects into n; positive drive into
        # drive_node corresponds to p=0, n=drive_node.
        nodes = ["0", drive_node] if sign > 0 else [drive_node, "0"]
    return [source_name, nodes[0], nodes[1], _fmt(value)], sign


def _finalize(rows, rng):
    rng.shuffle(rows)
    return "\n".join(" ".join(str(field) for field in row) for row in rows)


def _frequency_list(center, rng):
    center = max(float(center), 1e-3)
    multipliers = [0.1, 0.5, 1.0, 2.0, 10.0]
    if rng.random() < 0.5:
        multipliers = [0.2, 0.7, 1.0, 1.4, 5.0]
    return [round(center * m, 9) for m in multipliers]


def _build_variation(rng, index, family):
    used = {"0"}
    nodes = {}
    for key in ["in", "out", "n1", "n2", "n3", "a", "b", "e", "out1", "out2"]:
        nodes[key] = _node_name(rng, used)
    rows = []
    params = {
        "source_sign": 1,
        "probe": None,
        "nodes": nodes,
        "feature_kind": None,
        "feature_center_hz": None,
    }
    source_name = None
    source_kind = "V"

    if family == "rc_low_pass":
        r = rng.choice(RESISTOR_VALUES)
        c = rng.choice(CAP_VALUES)
        source_name = "V1"
        row, sign = _source_rows(rng, source_name, "V", nodes["in"])
        rows.append(row)
        rows += [
            ["R1", nodes["in"], nodes["out"], _fmt(r)],
            ["C1", nodes["out"], "0", _fmt(c)],
        ]
        params.update(r=r, c=c, source_sign=sign, probe="R1", sn=source_name, out_node=nodes["out"])
        center = 1.0 / (2.0 * math.pi * r * c)
        params.update(feature_kind="lowpass_cutoff", feature_center_hz=center, passband_gain=1.0)
    elif family == "rc_high_pass":
        r = rng.choice(RESISTOR_VALUES)
        c = rng.choice(CAP_VALUES)
        source_name = "V1"
        row, sign = _source_rows(rng, source_name, "V", nodes["in"])
        rows.append(row)
        rows += [
            ["C1", nodes["in"], nodes["out"], _fmt(c)],
            ["R1", nodes["out"], "0", _fmt(r)],
        ]
        params.update(r=r, c=c, source_sign=sign, probe="R1", sn=source_name, out_node=nodes["out"])
        center = 1.0 / (2.0 * math.pi * r * c)
        params.update(feature_kind="highpass_cutoff", feature_center_hz=center, passband_gain=1.0)
    elif family == "rl_low_pass":
        r = rng.choice(RESISTOR_VALUES)
        lval = rng.choice(INDUCTOR_VALUES)
        source_name = "V1"
        row, sign = _source_rows(rng, source_name, "V", nodes["in"])
        rows.append(row)
        rows += [
            ["L1", nodes["in"], nodes["out"], _fmt(lval)],
            ["R1", nodes["out"], "0", _fmt(r)],
        ]
        params.update(r=r, l=lval, source_sign=sign, probe="R1", sn=source_name, out_node=nodes["out"])
        center = r / (2.0 * math.pi * lval)
        params.update(feature_kind="lowpass_cutoff", feature_center_hz=center, passband_gain=1.0)
    elif family == "rl_high_pass":
        r = rng.choice(RESISTOR_VALUES)
        lval = rng.choice(INDUCTOR_VALUES)
        source_name = "V1"
        row, sign = _source_rows(rng, source_name, "V", nodes["in"])
        rows.append(row)
        rows += [
            ["R1", nodes["in"], nodes["out"], _fmt(r)],
            ["L1", nodes["out"], "0", _fmt(lval)],
        ]
        params.update(r=r, l=lval, source_sign=sign, probe="R1", sn=source_name, out_node=nodes["out"])
        center = r / (2.0 * math.pi * lval)
        params.update(feature_kind="highpass_cutoff", feature_center_hz=center, passband_gain=1.0)
    elif family in ("series_rlc", "band_pass"):
        r = rng.choice(RESISTOR_VALUES[:8])
        lval = rng.choice(INDUCTOR_VALUES)
        c = rng.choice(CAP_VALUES)
        subtype = "bandpass"
        if family == "series_rlc":
            subtype = rng.choice(["bandpass", "lowpass", "highpass"])
        source_name = "V1"
        row, sign = _source_rows(rng, source_name, "V", nodes["in"])
        rows.append(row)
        if subtype == "bandpass":
            rows += [
                ["L1", nodes["in"], nodes["n1"], _fmt(lval)],
                ["C1", nodes["n1"], nodes["out"], _fmt(c)],
                ["R1", nodes["out"], "0", _fmt(r)],
            ]
            probe = "R1"
        elif subtype == "lowpass":
            rows += [
                ["R1", nodes["in"], nodes["n1"], _fmt(r)],
                ["L1", nodes["n1"], nodes["out"], _fmt(lval)],
                ["C1", nodes["out"], "0", _fmt(c)],
            ]
            probe = "R1"
        else:
            rows += [
                ["R1", nodes["in"], nodes["n1"], _fmt(r)],
                ["C1", nodes["n1"], nodes["out"], _fmt(c)],
                ["L1", nodes["out"], "0", _fmt(lval)],
            ]
            probe = "R1"
        params.update(r=r, l=lval, c=c, subtype=subtype, source_sign=sign, probe=probe, sn=source_name, out_node=nodes["out"])
        center = 1.0 / (2.0 * math.pi * math.sqrt(lval * c))
        if subtype == "bandpass":
            params.update(feature_kind="bandpass_peak", feature_center_hz=center)
    elif family == "parallel_rlc":
        r = rng.choice(RESISTOR_VALUES[:8])
        lval = rng.choice(INDUCTOR_VALUES)
        c = rng.choice(CAP_VALUES)
        source_name = "I1"
        source_kind = "I"
        row, sign = _source_rows(rng, source_name, "I", nodes["out"])
        rows.append(row)
        rows += [
            ["R1", nodes["out"], "0", _fmt(r)],
            ["L1", nodes["out"], "0", _fmt(lval)],
            ["C1", nodes["out"], "0", _fmt(c)],
        ]
        params.update(r=r, l=lval, c=c, source_sign=sign, probe="R1", sn=source_name, out_node=nodes["out"])
        center = 1.0 / (2.0 * math.pi * math.sqrt(lval * c))
        params.update(feature_kind="bandpass_peak", feature_center_hz=center)
    elif family == "notch":
        r = rng.choice(RESISTOR_VALUES[:8])
        lval = rng.choice(INDUCTOR_VALUES)
        c = rng.choice(CAP_VALUES)
        source_name = "V1"
        row, sign = _source_rows(rng, source_name, "V", nodes["in"])
        rows.append(row)
        rows += [
            ["R1", nodes["in"], nodes["out"], _fmt(r)],
            ["L1", nodes["out"], nodes["n1"], _fmt(lval)],
            ["C1", nodes["n1"], "0", _fmt(c)],
        ]
        params.update(r=r, l=lval, c=c, source_sign=sign, probe="R1", sn=source_name, out_node=nodes["out"])
        center = 1.0 / (2.0 * math.pi * math.sqrt(lval * c))
        params.update(feature_kind="notch_min", feature_center_hz=center)
    elif family == "cascaded_filter":
        r1 = rng.choice(RESISTOR_VALUES)
        r2 = rng.choice(RESISTOR_VALUES)
        c1 = rng.choice(CAP_VALUES)
        c2 = rng.choice(CAP_VALUES)
        source_name = "V1"
        row, sign = _source_rows(rng, source_name, "V", nodes["in"])
        rows.append(row)
        rows += [
            ["R1", nodes["in"], nodes["n1"], _fmt(r1)],
            ["R2", nodes["n1"], nodes["out"], _fmt(r2)],
            ["C1", nodes["n1"], "0", _fmt(c1)],
            ["C2", nodes["out"], "0", _fmt(c2)],
        ]
        params.update(r1=r1, r2=r2, c1=c1, c2=c2, source_sign=sign, probe="R1", sn=source_name, out_node=nodes["out"])
        center = 1.0 / (2.0 * math.pi * math.sqrt(r1 * r2 * c1 * c2))
        params.update(feature_kind="lowpass_cutoff", feature_center_hz=center, passband_gain=1.0)
    elif family == "loaded_divider":
        r1 = rng.choice(RESISTOR_VALUES)
        r2 = rng.choice(RESISTOR_VALUES)
        c1 = rng.choice(CAP_VALUES)
        source_name = "V1"
        row, sign = _source_rows(rng, source_name, "V", nodes["in"])
        rows.append(row)
        rows += [
            ["R1", nodes["in"], nodes["out"], _fmt(r1)],
            ["R2", nodes["out"], "0", _fmt(r2)],
            ["C1", nodes["out"], "0", _fmt(c1)],
        ]
        params.update(r1=r1, r2=r2, c1=c1, source_sign=sign, probe="R1", sn=source_name, out_node=nodes["out"])
        center = (r1 + r2) / (2.0 * math.pi * r1 * r2 * c1)
        params.update(
            feature_kind="lowpass_cutoff",
            feature_center_hz=center,
            passband_gain=r2 / (r1 + r2),
        )
    elif family == "wien_bridge":
        r = rng.choice(RESISTOR_VALUES[:9])
        c = rng.choice(CAP_VALUES[:8])
        source_name = "V1"
        row, sign = _source_rows(rng, source_name, "V", nodes["in"])
        rows.append(row)
        rows += [
            ["R1", nodes["in"], nodes["n1"], _fmt(r)],
            ["C1", nodes["n1"], nodes["out"], _fmt(c)],
            ["R2", nodes["out"], "0", _fmt(r)],
            ["C2", nodes["out"], "0", _fmt(c)],
        ]
        params.update(r=r, c=c, source_sign=sign, probe="R2", sn=source_name, out_node=nodes["out"])
        center = 1.0 / (2.0 * math.pi * r * c)
        params.update(feature_kind="bandpass_peak", feature_center_hz=center)
    elif family == "twin_t":
        r = rng.choice(RESISTOR_VALUES[:9])
        c = rng.choice(CAP_VALUES[:8])
        source_name = "V1"
        row, sign = _source_rows(rng, source_name, "V", nodes["in"])
        rows.append(row)
        rows += [
            ["R1", nodes["in"], nodes["a"], _fmt(r)],
            ["R2", nodes["a"], nodes["out"], _fmt(r)],
            ["C3", nodes["a"], "0", _fmt(2.0 * c)],
            ["C1", nodes["in"], nodes["b"], _fmt(c)],
            ["C2", nodes["b"], nodes["out"], _fmt(c)],
            ["R3", nodes["b"], "0", _fmt(r / 2.0)],
        ]
        params.update(r=r, c=c, source_sign=sign, probe="R1", sn=source_name, out_node=nodes["out"])
        center = 1.0 / (2.0 * math.pi * r * c)
        params.update(feature_kind="notch_min", feature_center_hz=center)
    elif family == "controlled_source_amp":
        subtype = rng.choice(["noninverting", "inverting"])
        a = rng.choice([2.0, 5.0, 10.0, 20.0, 50.0])
        rl = rng.choice(RESISTOR_VALUES[:8])
        source_name = "V1"
        if subtype == "noninverting":
            rg = rng.choice(RESISTOR_VALUES)
            rf = rng.choice(RESISTOR_VALUES)
            row, sign = _source_rows(rng, source_name, "V", nodes["in"])
            rows.append(row)
            rows += [
                ["E1", nodes["out"], "0", nodes["in"], nodes["n1"], _fmt(a)],
                ["RG", nodes["n1"], "0", _fmt(rg)],
                ["RF", nodes["out"], nodes["n1"], _fmt(rf)],
                ["RL", nodes["out"], "0", _fmt(rl)],
            ]
            params.update(subtype=subtype, a=a, rg=rg, rf=rf, rl=rl, source_sign=sign, probe="RL", sn=source_name, out_node=nodes["out"])
        else:
            rin = rng.choice(RESISTOR_VALUES)
            rf = rng.choice(RESISTOR_VALUES)
            row, sign = _source_rows(rng, source_name, "V", nodes["in"])
            rows.append(row)
            rows += [
                ["E1", nodes["out"], "0", "0", nodes["n1"], _fmt(a)],
                ["R1", nodes["in"], nodes["n1"], _fmt(rin)],
                ["RF", nodes["out"], nodes["n1"], _fmt(rf)],
                ["RL", nodes["out"], "0", _fmt(rl)],
            ]
            params.update(subtype=subtype, a=a, rin=rin, rf=rf, rl=rl, source_sign=sign, probe="RL", sn=source_name, out_node=nodes["out"])
    elif family == "coupled_feedback":
        r_in = rng.choice(RESISTOR_VALUES)
        r_f = rng.choice(RESISTOR_VALUES)
        c_f = rng.choice(CAP_VALUES)
        a1 = rng.choice([2.0, 5.0, 10.0, 20.0])
        a2 = rng.choice([-2.0, -5.0, -10.0, -20.0])
        rl = rng.choice(RESISTOR_VALUES[:8])
        source_name = "V1"
        row, sign = _source_rows(rng, source_name, "V", nodes["in"])
        rows.append(row)
        rows += [
            ["RIN", nodes["in"], nodes["e"], _fmt(r_in)],
            ["RF", nodes["out2"], nodes["e"], _fmt(r_f)],
            ["CF", nodes["out2"], nodes["e"], _fmt(c_f)],
            ["E1", nodes["out1"], "0", nodes["e"], "0", _fmt(a1)],
            ["E2", nodes["out2"], "0", nodes["out1"], "0", _fmt(a2)],
            ["RL", nodes["out2"], "0", _fmt(rl)],
        ]
        h_open = a1 * a2
        w_c = (1.0 + (r_in / r_f) * (1.0 - h_open)) / (r_in * c_f * (1.0 - h_open))
        center = abs(w_c) / (2.0 * math.pi)
        params.update(
            r_in=r_in,
            r_f=r_f,
            c_f=c_f,
            a1=a1,
            a2=a2,
            rl=rl,
            source_sign=sign,
            probe="RIN",
            sn=source_name,
            out_node=nodes["out2"],
        )
        params.update(
            feature_kind="lowpass_cutoff",
            feature_center_hz=center,
            passband_gain=abs(h_open / (1.0 + (r_in / r_f) * (1.0 - h_open))),
        )
    elif family == "random_passive_network":
        sections = rng.randint(2, 4)
        source_name = "V1"
        row, sign = _source_rows(rng, source_name, "V", nodes["in"])
        rows.append(row)
        counters = Counter()
        node_chain = [nodes["in"]]
        for _ in range(sections - 1):
            node_chain.append(_node_name(rng, used))
        node_chain.append(nodes["out"])
        series = []
        shunt = []
        for k in range(1, sections + 1):
            kind = rng.choice(["R", "L", "C", "R", "C"])
            value = rng.choice(
                {"R": RESISTOR_VALUES, "L": INDUCTOR_VALUES, "C": CAP_VALUES}[kind]
            )
            counters[kind] += 1
            name = f"{kind}{counters[kind]}"
            rows.append([name, node_chain[k - 1], node_chain[k], _fmt(value)])
            series.append({"name": name, "kind": kind, "value": value})
            skind = rng.choice(["R", "C", "R", "L"])
            svalue = rng.choice(
                {"R": RESISTOR_VALUES, "L": INDUCTOR_VALUES, "C": CAP_VALUES}[skind]
            )
            counters[skind] += 1
            sname = f"{skind}{counters[skind]}"
            rows.append([sname, node_chain[k], "0", _fmt(svalue)])
            shunt.append({"name": sname, "kind": skind, "value": svalue})
        params.update(
            series=series,
            shunt=shunt,
            source_sign=sign,
            probe=series[0]["name"],
            probe_kind=series[0]["kind"],
            probe_value=series[0]["value"],
            sn=source_name,
            out_node=nodes["out"],
        )
        center = rng.choice([50.0, 500.0, 2000.0, 20000.0])
        params["feature_center_hz"] = center
    else:
        raise ValueError(f"unknown AC family {family}")

    variation = {
        "id": f"{family}-{index:05d}",
        "family": family,
        "netlist": _finalize(rows, rng),
        "source": source_name,
        "source_kind": source_kind,
        "output": params["out_node"],
        "probe_current": params["probe"],
        "params": params,
    }
    variation["frequencies"] = _frequency_list(params.get("feature_center_hz") or 1000.0, rng)
    return variation


def generate_variations(count=DEFAULT_COUNT, seed=DEFAULT_SEED):
    """Generate deterministic >=1000 AC validation circuit variations."""
    if count < 1000:
        count = 1000
    variations = []
    for index in range(count):
        family = FAMILIES[index % len(FAMILIES)]
        rng = random.Random(seed + 1000003 * index)
        variations.append(_build_variation(rng, index, family))
    return variations


def _ladder_analytic(series, shunt, f):
    """Closed-form complex ladder transfer/current via continued fraction."""
    w = 2.0 * math.pi * f
    zs = []
    ys = []
    for element in series:
        kind, value = element["kind"], float(element["value"])
        if kind == "R":
            zs.append(complex(value, 0.0))
        elif kind == "L":
            zs.append(complex(0.0, w * value))
        elif kind == "C":
            zs.append(complex(0.0, -1.0 / (w * value)))
        else:
            raise ValueError(kind)
    for element in shunt:
        kind, value = element["kind"], float(element["value"])
        if kind == "R":
            ys.append(complex(1.0 / value, 0.0))
        elif kind == "C":
            ys.append(complex(0.0, w * value))
        elif kind == "L":
            ys.append(complex(0.0, -1.0 / (w * value)))
        else:
            raise ValueError(kind)
    n = len(series)
    zright = [0j] * (n + 1)
    zright[n] = 1.0 / ys[n - 1]
    for k in range(n - 1, 0, -1):
        zright[k] = 1.0 / (ys[k - 1] + 1.0 / (zs[k] + zright[k + 1]))
    iin = 1.0 / (zs[0] + zright[1])
    voltages = [1.0 + 0j]
    # Input node n0 is fixed at 1.0 (reference); node k voltage:
    voltages.append(iin * zright[1])
    for k in range(2, n + 1):
        voltages.append(voltages[-1] * zright[k] / (zs[k - 1] + zright[k]))
    return voltages[n], iin


def _solve_3x3_complex(matrix, rhs):
    """Tiny Cramer's-rule solver used only for closed-form Twin-T reference."""
    def det3(m):
        return (
            m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
            - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
        )

    d = det3(matrix)
    result = []
    for col in range(3):
        m = [row[:] for row in matrix]
        for r in range(3):
            m[r][col] = rhs[r]
        result.append(det3(m) / d)
    return result


def analytic_reference(variation, frequency):
    """Independent analytical output phasor and probe current phasor."""
    params = variation["params"]
    family = variation["family"]
    f = float(frequency)
    w = 2.0 * math.pi * f
    jw = complex(0.0, w)
    sign = params["source_sign"]
    vin = complex(sign, 0.0)
    out = 0j
    iprobe = 0j
    if family == "rc_low_pass":
        r, c = params["r"], params["c"]
        zc = 1.0 / (jw * c)
        ztot = r + zc
        out = vin * zc / ztot
        iprobe = vin / ztot
    elif family == "rc_high_pass":
        r, c = params["r"], params["c"]
        zc = 1.0 / (jw * c)
        ztot = r + zc
        out = vin * r / ztot
        iprobe = out / r
    elif family == "rl_low_pass":
        r, lval = params["r"], params["l"]
        zl = jw * lval
        ztot = r + zl
        out = vin * r / ztot
        iprobe = out / r
    elif family == "rl_high_pass":
        r, lval = params["r"], params["l"]
        zl = jw * lval
        ztot = r + zl
        out = vin * zl / ztot
        iprobe = vin / ztot
    elif family in ("series_rlc", "band_pass"):
        r, lval, c = params["r"], params["l"], params["c"]
        subtype = params.get("subtype", "bandpass")
        zl = jw * lval
        zc = 1.0 / (jw * c)
        ztot = r + zl + zc
        if subtype == "bandpass":
            out = vin * r / ztot
            iprobe = out / r
        elif subtype == "lowpass":
            out = vin * zc / ztot
            iprobe = vin / ztot
        else:
            out = vin * zl / ztot
            iprobe = vin / ztot
    elif family in ("parallel_rlc",):
        r, lval, c = params["r"], params["l"], params["c"]
        zl = jw * lval
        zc = 1.0 / (jw * c)
        zp = 1.0 / (1.0 / r + 1.0 / zl + 1.0 / zc)
        iin = complex(sign, 0.0)
        out = zp * iin
        iprobe = out / r
    elif family == "notch":
        r, lval, c = params["r"], params["l"], params["c"]
        zlc = jw * lval + 1.0 / (jw * c)
        ztot = r + zlc
        out = vin * zlc / ztot
        iprobe = vin / ztot
    elif family == "cascaded_filter":
        r1, r2, c1, c2 = params["r1"], params["r2"], params["c1"], params["c2"]
        vout_norm, iin = _ladder_analytic(
            [
                {"kind": "R", "value": r1},
                {"kind": "R", "value": r2},
            ],
            [
                {"kind": "C", "value": c1},
                {"kind": "C", "value": c2},
            ],
            f,
        )
        out = vin * vout_norm
        iprobe = vin * iin
    elif family == "loaded_divider":
        r1, r2, c1 = params["r1"], params["r2"], params["c1"]
        zp = 1.0 / (1.0 / r2 + jw * c1)
        ztot = r1 + zp
        out = vin * zp / ztot
        iprobe = vin / ztot
    elif family == "wien_bridge":
        r, c = params["r"], params["c"]
        zs = r + 1.0 / (jw * c)
        zp = 1.0 / (1.0 / r + jw * c)
        out = vin * zp / (zs + zp)
        iprobe = out / r
    elif family == "twin_t":
        r, c = params["r"], params["c"]
        yc = jw * c
        g = 1.0 / r
        # Unknowns A, B, Out for symmetric Twin-T (C3=2C, R3=R/2).
        matrix = [
            [2.0 * g + 2.0 * yc, 0j, -g],
            [0j, 2.0 * yc + 2.0 * g, -yc],
            [-g, -yc, g + yc],
        ]
        rhs = [g * vin, yc * vin, 0j]
        a_node, b_node, out = _solve_3x3_complex(matrix, rhs)
        iprobe = (vin - a_node) / r
    elif family == "controlled_source_amp":
        a = params["a"]
        if params["subtype"] == "noninverting":
            rg, rf, rl = params["rg"], params["rf"], params["rl"]
            beta = rg / (rg + rf)
            out = vin * (a / (1.0 + a * beta))
            iprobe = out / rl
        else:
            rin, rf, rl = params["rin"], params["rf"], params["rl"]
            out = vin * (-a * rf / (rin + rf + a * rin))
            iprobe = out / rl
    elif family == "coupled_feedback":
        r_in, r_f, c_f = params["r_in"], params["r_f"], params["c_f"]
        h_open = params["a1"] * params["a2"]
        yf = 1.0 / r_f + jw * c_f
        ve = vin * (1.0 / r_in) / (1.0 / r_in + yf * (1.0 - h_open))
        out = h_open * ve
        iprobe = (vin - ve) / r_in
    elif family == "random_passive_network":
        vout_norm, iin = _ladder_analytic(
            params["series"], params["shunt"], f
        )
        out = vin * vout_norm
        iprobe = vin * iin
    else:
        raise ValueError(family)
    return {"output_voltage": complex(out), "current": complex(iprobe)}


def analytic_feature_hz(variation):
    """Analytical resonance/cutoff frequency reference (independent math)."""
    params = variation["params"]
    kind = params.get("feature_kind")
    if not kind:
        return None
    center = params.get("feature_center_hz")
    if kind in ("lowpass_cutoff", "highpass_cutoff"):
        hint = max(float(center), 1e-6)
        lo, hi = hint / 2.0, hint * 2.0
        target = float(params.get("passband_gain", 1.0)) / math.sqrt(2.0)
        # Cascaded poles can be many decades apart; expand the bracket using
        # the independent closed-form response until the -3 dB crossing is
        # bracketed, then bisect in log frequency.
        bracketed = False
        for _ in range(40):
            mag_lo = abs(analytic_reference(variation, lo)["output_voltage"])
            mag_hi = abs(analytic_reference(variation, hi)["output_voltage"])
            if kind == "lowpass_cutoff":
                bracketed = mag_lo >= target >= mag_hi
            else:
                bracketed = mag_lo <= target <= mag_hi
            if bracketed:
                break
            lo /= 10.0
            hi *= 10.0
        if not bracketed:
            return float(center)
        for _ in range(100):
            mid = math.sqrt(lo * hi)
            mag_mid = abs(analytic_reference(variation, mid)["output_voltage"])
            if kind == "lowpass_cutoff":
                if mag_mid > target:
                    lo = mid
                else:
                    hi = mid
            else:
                if mag_mid < target:
                    lo = mid
                else:
                    hi = mid
        return math.sqrt(lo * hi)
    return float(center)


def _magnitude_at(variation, frequency):
    sol = _solve_variation_point(variation, frequency)
    if sol["status"] != "solved":
        return None
    val = sol.get("output_voltage")
    if not isinstance(val, dict) or val.get("magnitude") is None:
        return None
    return float(val["magnitude"])


def _solve_variation_point(variation, frequency):
    from lab.linear_ac import solve_ac_linear

    return solve_ac_linear(
        variation["netlist"],
        frequency,
        source=variation["source"],
        output=variation["output"],
        include_input_impedance=False,
    )


def _mag_phase(phasor):
    if not isinstance(phasor, dict):
        return None, None
    mag = phasor.get("magnitude")
    phase = phasor.get("phase_deg")
    return mag, phase


def _complex_phasor(phasor):
    if not isinstance(phasor, dict) or phasor.get("real") is None or phasor.get("imag") is None:
        return None
    return complex(float(phasor["real"]), float(phasor["imag"]))


def _angle_diff_deg(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _solver_feature_hz(variation, kind):
    center = analytic_feature_hz(variation)
    if center is None:
        return None
    if kind in ("lowpass_cutoff", "highpass_cutoff"):
        lo = center / 5.0
        hi = center * 5.0
        pass_mag = float(variation["params"].get("passband_gain", 1.0))
        if pass_mag <= 0:
            return None
        target = pass_mag / math.sqrt(2.0)
        for _ in range(40):
            mag_lo = _magnitude_at(variation, lo)
            mag_hi = _magnitude_at(variation, hi)
            if mag_lo is None or mag_hi is None:
                return None
            if kind == "lowpass_cutoff":
                bracketed = mag_lo >= target >= mag_hi
            else:
                bracketed = mag_lo <= target <= mag_hi
            if bracketed:
                break
            lo /= 10.0
            hi *= 10.0
        for _ in range(50):
            mid = math.sqrt(lo * hi)
            mag = _magnitude_at(variation, mid)
            if mag is None:
                return None
            if kind == "lowpass_cutoff":
                if mag > target:
                    lo = mid
                else:
                    hi = mid
            else:
                if mag < target:
                    lo = mid
                else:
                    hi = mid
        return math.sqrt(lo * hi)
    # Peak/notch optimization in log frequency via dense scan + golden section.
    grid = [center * (0.5 + 1.5 * i / 60.0) for i in range(61)]
    values = []
    for freq in grid:
        mag = _magnitude_at(variation, freq)
        if mag is None:
            return None
        values.append(mag)
    best_idx = (
        min(range(len(values)), key=values.__getitem__)
        if kind == "notch_min"
        else max(range(len(values)), key=values.__getitem__)
    )
    lo = grid[max(0, best_idx - 1)]
    hi = grid[min(len(grid) - 1, best_idx + 1)]
    if lo == hi:
        return grid[best_idx]
    gr = (math.sqrt(5.0) - 1.0) / 2.0
    a, b = math.log(lo), math.log(hi)
    c = b - gr * (b - a)
    d = a + gr * (b - a)
    fc = _magnitude_at(variation, math.exp(c))
    fd = _magnitude_at(variation, math.exp(d))
    if fc is None or fd is None:
        return grid[best_idx]
    for _ in range(35):
        if kind == "notch_min":
            better_left = fc < fd
        else:
            better_left = fc > fd
        if better_left:
            b, d, fd = d, c, fc
            c = b - gr * (b - a)
            fc = _magnitude_at(variation, math.exp(c))
            if fc is None:
                return grid[best_idx]
        else:
            a, c, fc = c, d, fd
            d = a + gr * (b - a)
            fd = _magnitude_at(variation, math.exp(d))
            if fd is None:
                return grid[best_idx]
    return math.exp((a + b) / 2.0)


def _ngspice_executable():
    return (
        os.getenv("NGSPICE")
        or shutil.which("ngspice")
        or str(Path.home() / "AppData/Local/ScopeSense/ngspice_fftw.exe")
    )


def _parse_net_rows(netlist):
    rows = []
    for line in str(netlist).splitlines():
        fields = line.split()
        if len(fields) >= 4:
            rows.append(fields)
    return rows


def _ngspice_ac_sweep(variation, sweep_type, n_points, f_start, f_stop):
    """Run a real ngspice AC sweep and return node/current complex data."""
    rows = _parse_net_rows(variation["netlist"])
    source_name = variation["source"].upper()
    node_names = sorted(
        {
            node
            for fields in rows
            for node in (fields[1:-1] if fields[0][0] in "RCLVIE" else [])
            if node != "0"
        }
    )
    voltage_e_rows = [
        fields[0].lower()
        for fields in rows
        if fields[0][0] in "VE"
    ]
    query_keys = []
    query_expr = []
    for node in node_names:
        expr = f"v({node})"
        query_keys.append(("v", node))
        query_expr.append(expr)
    for comp in voltage_e_rows:
        expr = f"i({comp})"
        query_keys.append(("i", comp.upper()))
        query_expr.append(expr)
    deck_rows = []
    for fields in rows:
        if fields[0].upper() == source_name:
            deck_rows.append(
                f"{fields[0]} {fields[1]} {fields[2]} DC 0 AC 1"
            )
        else:
            deck_rows.append(" ".join(fields))
    if sweep_type == "lin":
        sweep_cmd = f"ac lin {int(n_points)} {f_start:.12g} {f_stop:.12g}"
    else:
        sweep_cmd = f"ac dec {int(n_points)} {f_start:.12g} {f_stop:.12g}"
    deck = (
        "* AC validation deck\n"
        + "\n".join(deck_rows)
        + "\n.control\nset numdgt=12\n"
        + sweep_cmd
        + "\nset wr_singlescale\nwrdata ac.tsv "
        + " ".join(query_expr)
        + "\nquit\n.endc\n.end\n"
    )
    exe = _ngspice_executable()
    try:
        import numpy as np

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "lab.cir").write_text(deck, encoding="ascii")
            result = subprocess.run(
                [exe, "-n", "-b", "-o", "batch.log", "lab.cir"],
                cwd=folder,
                timeout=15,
                capture_output=True,
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            log_path = root / "batch.log"
            log = log_path.read_text(encoding="utf-8", errors="ignore") if log_path.exists() else ""
            if result.returncode != 0 or re.search(r"(?im)^\s*Error:", log):
                return {"ok": False, "error": (log or result.stderr).strip()[:240]}
            data_path = root / "ac.tsv"
            if not data_path.exists():
                return {"ok": False, "error": "ngspice produced no ac.tsv"}
            data = np.loadtxt(data_path, ndmin=2)
            if data.size == 0 or data.shape[1] < 1 + 2 * len(query_keys):
                return {"ok": False, "error": f"unexpected ngspice data shape {data.shape}"}
            frequencies = data[:, 0].astype(float)
            node_voltages = {node: [] for node in node_names}
            source_currents = {}
            for qi, (kind, key) in enumerate(query_keys):
                real_col = 1 + 2 * qi
                imag_col = real_col + 1
                values = data[:, real_col] + 1j * data[:, imag_col]
                if kind == "v":
                    node_voltages[key] = values
                else:
                    source_currents[key] = values
            return {
                "ok": True,
                "frequencies": frequencies,
                "node_voltages": node_voltages,
                "source_currents": source_currents,
            }
    except (OSError, subprocess.SubprocessError, ValueError) as ex:
        return {"ok": False, "error": str(ex)[:240]}


def _ngspice_point_complex(ng_data, index):
    w = 2.0 * math.pi * float(ng_data["frequencies"][index])
    node_vals = {
        node: complex(values[index])
        for node, values in ng_data["node_voltages"].items()
    }
    node_vals["0"] = 0j
    return node_vals, w


def _ngspice_branch_from_nodes(row, node_vals, w):
    name, p, n, value = row
    kind = name[0].upper()
    vd = node_vals.get(p, 0j) - node_vals.get(n, 0j)
    num = _parse_float(value)
    if kind == "R":
        return vd / num
    if kind == "C":
        return vd * (1j * w * num)
    if kind == "L":
        return vd / (1j * w * num)
    if kind == "I":
        return complex(1.0, 0.0)
    return None


def _parse_float(text):
    from lab.spice import scalar

    return float(scalar(str(text)))


def _derive_ngspice_probe_current(variation, ng_data, index, node_vals, w):
    probe = variation["probe_current"].upper()
    rows = _parse_net_rows(variation["netlist"])
    for row in rows:
        if row[0].upper() == probe:
            kind = row[0][0].upper()
            if kind in ("V", "E"):
                current_values = ng_data["source_currents"].get(probe)
                if current_values is not None:
                    return complex(current_values[index])
            return _ngspice_branch_from_nodes(row, node_vals, w)
    return None


def _ngspice_kcl_residual(variation, ng_data, index, node_vals, w):
    rows = _parse_net_rows(variation["netlist"])
    residual = defaultdict(complex)
    for row in rows:
        name = row[0].upper()
        p, n = row[1], row[2]
        kind = name[0].upper()
        if kind in ("V", "E"):
            values = ng_data["source_currents"].get(name)
            if values is None:
                return None
            current = complex(values[index])
        elif kind == "I":
            current = 1.0 + 0j
        else:
            current = _ngspice_branch_from_nodes(row, node_vals, w)
            if current is None:
                return None
        residual[p] += current
        residual[n] -= current
    return max((abs(value) for value in residual.values()), default=0.0)


def _ngspice_extract_feature(frequencies, magnitudes, kind, passband_gain=None):
    if not frequencies or not magnitudes or len(frequencies) != len(magnitudes):
        return None
    if kind in ("lowpass_cutoff", "highpass_cutoff"):
        if passband_gain is not None and float(passband_gain) > 0:
            passband = float(passband_gain)
        elif kind == "lowpass_cutoff":
            passband = magnitudes[0]
        else:
            passband = magnitudes[-1]
        if passband is None or passband <= 0:
            return None
        target = passband / math.sqrt(2.0)
        for i in range(len(frequencies) - 1):
            m0, m1 = magnitudes[i], magnitudes[i + 1]
            if m0 is None or m1 is None:
                continue
            crosses = (m0 - target) * (m1 - target) <= 0 and m0 != m1
            if crosses:
                frac = (m0 - target) / (m0 - m1)
                logf0, logf1 = math.log(frequencies[i]), math.log(frequencies[i + 1])
                return math.exp(logf0 + frac * (logf1 - logf0))
        return None
    values = []
    for freq, mag in zip(frequencies, magnitudes):
        if mag is None:
            return None
        values.append(mag)
    if kind == "notch_min":
        best = min(range(len(values)), key=values.__getitem__)
    else:
        best = max(range(len(values)), key=values.__getitem__)
    if 0 < best < len(values) - 1:
        x0, x1, x2 = (
            math.log(frequencies[best - 1]),
            math.log(frequencies[best]),
            math.log(frequencies[best + 1]),
        )
        y0, y1, y2 = values[best - 1], values[best], values[best + 1]
        denom = (x0 - x1) * (x0 - x2) * (x1 - x2)
        if abs(denom) > 1e-30:
            a_coef = (x2 * (y1 - y0) + x1 * (y0 - y2) + x0 * (y2 - y1)) / denom
            b_coef = (x2 * x2 * (y0 - y1) + x1 * x1 * (y2 - y0) + x0 * x0 * (y1 - y2)) / denom
            if a_coef != 0:
                vertex = -b_coef / (2.0 * a_coef)
                is_max = a_coef < 0
                if (kind != "notch_min" and is_max) or (kind == "notch_min" and not is_max):
                    if x0 <= vertex <= x2:
                        return math.exp(vertex)
    return frequencies[best]


def _stats(values):
    if not values:
        return {
            "count": 0,
            "max": None,
            "mean": None,
            "p95": None,
        }
    ordered = sorted(float(v) for v in values)
    p95_index = min(len(ordered) - 1, int(math.ceil(0.95 * len(ordered))) - 1)
    return {
        "count": len(ordered),
        "max": ordered[-1],
        "mean": sum(ordered) / len(ordered),
        "p95": ordered[p95_index],
    }


def _choose_representative(variations, samples):
    by_family = defaultdict(list)
    for variation in variations:
        by_family[variation["family"]].append(variation)
    chosen = []
    per_family = max(1, int(math.ceil(samples / max(1, len(by_family)))))
    for family in FAMILIES:
        pool = by_family.get(family, [])
        if not pool:
            continue
        take = min(len(pool), per_family)
        for i in range(take):
            idx = round(i * (len(pool) - 1) / max(1, take - 1)) if take > 1 else 0
            chosen.append(pool[idx])
    # If rounding produced fewer than requested, top up deterministically.
    seen = {id(item) for item in chosen}
    for variation in variations:
        if len(chosen) >= samples:
            break
        if id(variation) not in seen:
            chosen.append(variation)
            seen.add(id(variation))
    return chosen[:samples]


def evaluate(
    variations=None,
    *,
    seed=DEFAULT_SEED,
    count=DEFAULT_COUNT,
    ngspice_samples=DEFAULT_NGSPICE_SAMPLES,
):
    from lab.linear_ac import solve_ac_linear

    if variations is None:
        variations = generate_variations(count=count, seed=seed)
    magnitude_errors = []
    phase_errors = []
    phase_skipped = 0
    current_errors = []
    current_relative_errors = []
    kcl_errors = []
    solver_points = 0
    failure_points = []
    for variation in variations:
        for freq in variation["frequencies"]:
            result = _solve_variation_point(variation, freq)
            reference = analytic_reference(variation, freq)
            if result["status"] != "solved":
                failure_points.append(
                    {
                        "id": variation["id"],
                        "frequency_hz": freq,
                        "status": result["status"],
                    }
                )
                continue
            solver_points += 1
            solver_out = _complex_phasor(result.get("output_voltage"))
            ref_out = reference["output_voltage"]
            if solver_out is None:
                failure_points.append(
                    {"id": variation["id"], "frequency_hz": freq, "status": "missing_output"}
                )
                continue
            magnitude_errors.append(abs(abs(solver_out) - abs(ref_out)))
            if (
                abs(solver_out) >= PHASE_MAGNITUDE_FLOOR
                and abs(ref_out) >= PHASE_MAGNITUDE_FLOOR
            ):
                phase_errors.append(
                    _angle_diff_deg(
                        math.degrees(cmath.phase(solver_out)),
                        math.degrees(cmath.phase(ref_out)),
                    )
                )
            else:
                phase_skipped += 1
            solver_current = _complex_phasor(
                result.get("branch_currents", {}).get(variation["probe_current"])
            )
            ref_current = reference["current"]
            if solver_current is not None:
                current_errors.append(abs(solver_current - ref_current))
                current_relative_errors.append(
                    abs(solver_current - ref_current) / max(abs(ref_current), 1e-9)
                )
            kcl_errors.append(float(result.get("kcl_max_residual") or 0.0))
    representative = _choose_representative(variations, ngspice_samples)
    ng_magnitude_errors = []
    ng_phase_errors = []
    ng_phase_skipped = 0
    ng_current_errors = []
    ng_current_relative_errors = []
    ng_kcl_errors = []
    solver_ng_magnitude_errors = []
    solver_ng_phase_errors = []
    solver_ng_phase_skipped = 0
    solver_ng_current_errors = []
    solver_ng_kcl_errors = []
    ng_feature_errors = defaultdict(list)
    solver_feature_errors = defaultdict(list)
    ng_failures = []
    ng_success = 0
    representative_families = Counter()
    for variation in representative:
        representative_families[variation["family"]] += 1
        params = variation["params"]
        kind = params.get("feature_kind")
        if kind:
            center = analytic_feature_hz(variation)
            if center:
                f_lo, f_hi = center * 0.5, center * 2.0
                # Logarithmic grid resolves narrow high-Q peaks and provides
                # symmetric samples in log-frequency for interpolation.
                sweep_type, n_points = "dec", 120
            else:
                f_lo, f_hi = min(variation["frequencies"]), max(variation["frequencies"])
                sweep_type, n_points = "lin", 9
        else:
            f_lo = min(variation["frequencies"])
            f_hi = max(variation["frequencies"])
            sweep_type, n_points = "lin", 9
        if f_lo == f_hi:
            f_hi = f_lo * 1.000001
        ng = _ngspice_ac_sweep(variation, sweep_type, n_points, f_lo, f_hi)
        if not ng.get("ok"):
            ng_failures.append({"id": variation["id"], "error": ng.get("error")})
            continue
        ng_success += 1
        out_node = variation["output"]
        analytic_features_to_compare = []
        if kind:
            ref_feature = analytic_feature_hz(variation)
            solver_feature = _solver_feature_hz(variation, kind)
            if ref_feature and solver_feature:
                solver_feature_errors[kind].append(
                    abs(solver_feature - ref_feature) / ref_feature
                )
            analytic_features_to_compare.append((ref_feature, kind))
        ng_mags = []
        for idx, freq in enumerate(ng["frequencies"]):
            node_vals, w = _ngspice_point_complex(ng, idx)
            ng_out = node_vals.get(out_node, 0j)
            ng_mags.append(abs(ng_out))
            reference = analytic_reference(variation, float(freq))
            ref_out = reference["output_voltage"]
            ng_magnitude_errors.append(abs(abs(ng_out) - abs(ref_out)))
            ng_current_ref = reference["current"]
            ng_probe = _derive_ngspice_probe_current(
                variation, ng, idx, node_vals, w
            )
            if ng_probe is not None:
                ng_current_errors.append(abs(ng_probe - ng_current_ref))
                ng_current_relative_errors.append(
                    abs(ng_probe - ng_current_ref) / max(abs(ng_current_ref), 1e-9)
                )
            ng_kcl = _ngspice_kcl_residual(variation, ng, idx, node_vals, w)
            if ng_kcl is not None:
                ng_kcl_errors.append(ng_kcl)
            if (
                abs(ng_out) >= PHASE_MAGNITUDE_FLOOR
                and abs(ref_out) >= PHASE_MAGNITUDE_FLOOR
            ):
                ng_phase_errors.append(
                    _angle_diff_deg(
                        math.degrees(cmath.phase(ng_out)),
                        math.degrees(cmath.phase(ref_out)),
                    )
                )
            else:
                ng_phase_skipped += 1
            sol = solve_ac_linear(
                variation["netlist"],
                float(freq),
                source=variation["source"],
                output=out_node,
                include_input_impedance=False,
            )
            if sol["status"] != "solved":
                continue
            sol_out = _complex_phasor(sol.get("output_voltage"))
            if sol_out is None:
                continue
            solver_ng_magnitude_errors.append(abs(abs(sol_out) - abs(ng_out)))
            if (
                abs(sol_out) >= PHASE_MAGNITUDE_FLOOR
                and abs(ng_out) >= PHASE_MAGNITUDE_FLOOR
            ):
                solver_ng_phase_errors.append(
                    _angle_diff_deg(
                        math.degrees(cmath.phase(sol_out)),
                        math.degrees(cmath.phase(ng_out)),
                    )
                )
            else:
                solver_ng_phase_skipped += 1
            sol_probe = _complex_phasor(
                sol.get("branch_currents", {}).get(variation["probe_current"])
            )
            if sol_probe is not None and ng_probe is not None:
                solver_ng_current_errors.append(abs(sol_probe - ng_probe))
            solver_ng_kcl_errors.append(float(sol.get("kcl_max_residual") or 0.0))
        if kind and analytic_features_to_compare:
            ref_feature = analytic_features_to_compare[0][0]
            ng_feature = _ngspice_extract_feature(
                list(ng["frequencies"]),
                ng_mags,
                kind,
                variation["params"].get("passband_gain"),
            )
            if ref_feature and ng_feature:
                ng_feature_errors[kind].append(
                    abs(ng_feature - ref_feature) / ref_feature
                )
    feature_stats = {
        kind: {
            "analytic_reference_count": None,
            "solver_relative_error": _stats(solver_feature_errors.get(kind, [])),
            "ngspice_relative_error": _stats(ng_feature_errors.get(kind, [])),
        }
        for kind in sorted(set(solver_feature_errors) | set(ng_feature_errors))
    }
    return {
        "seed": seed,
        "total": len(variations),
        "families": dict(sorted(Counter(v["family"] for v in variations).items())),
        "analytic_comparison": {
            "solver_points": solver_points,
            "failed_points": failure_points,
            "magnitude_abs_error": _stats(magnitude_errors),
            "phase_deg_error": _stats(phase_errors),
            "phase_compared": len(phase_errors),
            "phase_skipped_near_zero": phase_skipped,
            "phase_magnitude_floor": PHASE_MAGNITUDE_FLOOR,
            "current_abs_error": _stats(current_errors),
            "current_relative_error": _stats(current_relative_errors),
            "kcl_max_residual": _stats(kcl_errors),
        },
        "ngspice_comparison": {
            "representative_requested": len(representative),
            "representative_successful": ng_success,
            "representative_families": dict(sorted(representative_families.items())),
            "failures": ng_failures,
            "ngspice_vs_analytic": {
                "magnitude_abs_error": _stats(ng_magnitude_errors),
                "phase_deg_error": _stats(ng_phase_errors),
                "phase_compared": len(ng_phase_errors),
                "phase_skipped_near_zero": ng_phase_skipped,
                "current_abs_error": _stats(ng_current_errors),
                "current_relative_error": _stats(ng_current_relative_errors),
                "kcl_max_residual": _stats(ng_kcl_errors),
            },
            "solver_vs_ngspice": {
                "magnitude_abs_error": _stats(solver_ng_magnitude_errors),
                "phase_deg_error": _stats(solver_ng_phase_errors),
                "phase_compared": len(solver_ng_phase_errors),
                "phase_skipped_near_zero": solver_ng_phase_skipped,
                "current_abs_error": _stats(solver_ng_current_errors),
                "kcl_max_residual": _stats(solver_ng_kcl_errors),
            },
            "feature_relative_errors": feature_stats,
        },
    }


def format_report(report):
    lines = [
        "# Independent AC validation benchmark",
        "",
        f"Seed: {report['seed']}",
        f"Total variations: {report['total']}",
        "Families: "
        + ", ".join(f"{k}={v}" for k, v in report["families"].items()),
        "",
        "## Solver vs analytical reference (all variations)",
    ]
    analytic = report["analytic_comparison"]
    lines.append(f"Solved points: {analytic['solver_points']} (failed: {len(analytic['failed_points'])})")
    for key in (
        "magnitude_abs_error",
        "phase_deg_error",
        "current_abs_error",
        "current_relative_error",
        "kcl_max_residual",
    ):
        stats = analytic[key]
        lines.append(
            f"- {key}: n={stats['count']} max={stats['max']} mean={stats['mean']} p95={stats['p95']}"
        )
    lines.append(
        f"- phase skipped near zero: {analytic['phase_skipped_near_zero']} "
        f"(floor {analytic['phase_magnitude_floor']:g})"
    )
    ng = report["ngspice_comparison"]
    lines.extend(
        [
            "",
            "## ngspice representative sweep comparison",
            f"Representative circuits: {ng['representative_successful']}/"
            f"{ng['representative_requested']} successful; failures: {len(ng['failures'])}",
        ]
    )
    for heading, block in (
        ("ngspice vs analytic", ng["ngspice_vs_analytic"]),
        ("solver vs ngspice", ng["solver_vs_ngspice"]),
    ):
        lines.append(f"### {heading}")
        for key in (
            "magnitude_abs_error",
            "phase_deg_error",
            "current_abs_error",
            "current_relative_error",
            "kcl_max_residual",
        ):
            if key not in block:
                continue
            stats = block[key]
            lines.append(
                f"- {key}: n={stats['count']} max={stats['max']} mean={stats['mean']} p95={stats['p95']}"
            )
        if "phase_skipped_near_zero" in block:
            lines.append(
                f"- phase skipped near zero: {block['phase_skipped_near_zero']}"
            )
    lines.append(
        "### Feature frequency relative errors "
        "(resonance peak, notch minimum, -3 dB cutoffs)"
    )
    feature_labels = {
        "bandpass_peak": "resonance peak",
        "notch_min": "notch minimum",
        "lowpass_cutoff": "low-pass -3 dB cutoff",
        "highpass_cutoff": "high-pass -3 dB cutoff",
    }
    for kind, block in ng["feature_relative_errors"].items():
        s = block["solver_relative_error"]
        n = block["ngspice_relative_error"]
        label = feature_labels.get(kind, kind)
        lines.append(
            f"- {kind} [{label}]: solver n={s['count']} max={s['max']} "
            f"mean={s['mean']} p95={s['p95']}; ngspice n={n['count']} "
            f"max={n['max']} mean={n['mean']} p95={n['p95']}"
        )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument(
        "--ngspice-samples", type=int, default=DEFAULT_NGSPICE_SAMPLES
    )
    args = parser.parse_args(argv)
    variations = generate_variations(count=args.count, seed=args.seed)
    report = evaluate(
        variations,
        seed=args.seed,
        count=args.count,
        ngspice_samples=args.ngspice_samples,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

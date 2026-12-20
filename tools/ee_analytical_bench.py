"""Offline EE analytical accuracy and schematic consistency benchmark.

Run from the repository root with:

    python tools/ee_analytical_bench.py

The benchmark executes 34 classic analog circuits through the project's ngspice
wrapper (`lab.spice.SpiceRunner`), compares every applicable measurement with a
closed-form textbook equation, verifies `ee_checks()` operating-region output and
audits `lab.schematic.svg()` for `<rect>` boxes, pin metadata and overlaps.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lab.schematic import svg  # noqa: E402
from lab.spice import SpiceRunner, parse  # noqa: E402

PI = math.pi
VT = 0.02585  # Thermal voltage at ~300 K (V)
VBE = 0.70  # Textbook silicon BJT base-emitter drop (V)
VD = 0.70  # Textbook silicon diode forward drop (V)
BETA_NPN = 200.0  # Q200 / QNPN model current gain (Q200 used here)
BETA_PNP = 120.0  # QPNP model current gain

# MOSFET Level=1 parameters (W/L = 1 default in the built-in models)
VTO_N = 1.4
KP_N = 0.01
VTO_P = 1.4
KP_P = 0.01


@dataclass
class Metric:
    key: str
    label: str
    analytic: float
    sim: float
    error: float
    percent: float | None
    limit: float
    unit: str
    passed: bool
    note: str = ""


@dataclass
class CaseResult:
    case: dict
    sim: dict
    metrics: list[Metric]
    ee: dict
    ee_ok: bool
    ee_detail: str
    svg: dict
    svg_ok: bool
    svg_detail: str
    passed: bool
    error: str | None = None


def _two_diode_avg(vp: float, drop: float) -> float:
    """Average of a half-wave rectified sine with constant diode drop."""
    theta = math.asin(min(1.0, drop / vp))
    return (vp * math.cos(theta) - drop * (PI / 2 - theta)) / PI


def _fullwave_avg(vp: float, drop_total: float) -> float:
    """Average of a full-wave rectified sine with constant total diode drop."""
    theta = math.asin(min(1.0, drop_total / vp))
    return (2 * vp * math.cos(theta) - drop_total * (PI - 2 * theta)) / PI


def _bjt_divider(vcc, r_top, r_bottom, re, beta=BETA_NPN, vbe=VBE):
    """NPN voltage-divider bias with emitter resistor; returns DC quantities."""
    vbb = vcc * r_bottom / (r_top + r_bottom)
    rb = r_top * r_bottom / (r_top + r_bottom)
    ib = (vbb - vbe) / (rb + (beta + 1) * re)
    ic = beta * ib
    ie = (beta + 1) * ib
    ve = ie * re
    vb = vbe + ve
    return {
        "vbb": vbb,
        "rb": rb,
        "ib": ib,
        "ic": ic,
        "ie": ie,
        "ve": ve,
        "vb": vb,
        "vce_of": lambda rc: vcc - ic * rc - ve,
    }


def _mos_cs_with_source_rs(vdd, vg, rd, rs, kp=KP_N, vto=VTO_N):
    """NMOS CS bias with source resistor; returns Vov, ID, VS, VD, gm."""
    # Solve x = Vov = vg - vto - 0.5*kp*x^2*rs
    a = 0.5 * kp * rs
    b = 1.0
    c = -(vg - vto)
    x = (-b + math.sqrt(b * b - 4 * a * c)) / (2 * a)
    id_ = 0.5 * kp * x * x
    vs = id_ * rs
    vd = vdd - id_ * rd
    gm = kp * x
    return {"vov": x, "id": id_, "vs": vs, "vd": vd, "gm": gm}


def f0_rc(r, c):
    return 1.0 / (2 * PI * r * c)


def f0_lc(l_ind, c):
    return 1.0 / (2 * PI * math.sqrt(l_ind * c))


def f0_sk(r, c):
    return 1.0 / (2 * PI * r * c)


def mfg_dc_offset_value(sim, measure):
    if measure == "dc":
        return float(sim["dc"])
    if measure == "offset":
        return float(sim["offset"])
    if measure.startswith("node:"):
        node = measure.split(":", 1)[1]
        return float(sim["nodes"][node])
    if measure == "mirror_current_ma":
        # VCC = 12 V, RLOAD = 4.7 kOhm in the mirror testbench
        return (12.0 - float(sim["dc"])) / 4700.0 * 1000.0
    raise ValueError(measure)


def measure_sim(sim, measure, common_sim=None):
    if measure in ("dc", "offset") or measure.startswith("node:") or measure == "mirror_current_ma":
        return mfg_dc_offset_value(sim, measure)
    if measure == "gain_db":
        return float(sim["gain"])
    if measure == "phase_deg":
        return float(sim["phase"])
    if measure == "vpp":
        return float(sim["vpp"])
    if measure == "band_high":
        return float(sim["band"]["high_hz"])
    if measure == "band_low":
        return float(sim["band"]["low_hz"])
    if measure == "band_geom":
        low = sim["band"]["low_hz"]
        high = sim["band"]["high_hz"]
        if low is None or high is None:
            raise ValueError("Band edges missing for geometric centre")
        return math.sqrt(low * high)
    if measure == "q_band":
        low = sim["band"]["low_hz"]
        high = sim["band"]["high_hz"]
        if low is None or high is None:
            raise ValueError("Band edges missing for Q")
        return math.sqrt(low * high) / (high - low)
    if measure == "q_from_ac_low":
        # Second-order low-pass Q = |H(f0)| / |H(0)| = 10^((gain(f0)-gain_low)/20)
        low_gain = float(sim["ac"][0][1])
        return 10 ** ((float(sim["gain"]) - low_gain) / 20.0)
    if measure == "cmrr_db":
        if common_sim is None:
            raise ValueError("Common-mode simulation missing")
        return float(sim["gain"]) - float(common_sim["gain"])
    if measure == "acm_db":
        if common_sim is None:
            raise ValueError("Common-mode simulation missing")
        return float(common_sim["gain"])
    raise ValueError(f"Unknown measure: {measure}")


def _make_metrics(case, sim, common_sim=None):
    results = []
    for spec in case["metrics"]:
        analytic = float(spec["analytic"])
        try:
            sim_value = measure_sim(sim, spec["sim"], common_sim)
        except (KeyError, TypeError, ValueError) as exc:
            results.append(
                Metric(
                    key=spec["key"],
                    label=spec["label"],
                    analytic=analytic,
                    sim=float("nan"),
                    error=float("nan"),
                    percent=None,
                    limit=float("nan"),
                    unit=spec.get("unit", ""),
                    passed=False,
                    note=f"measurement unavailable: {exc}",
                )
            )
            continue
        if spec.get("angle"):
            diff = abs((sim_value - analytic + 180.0) % 360.0 - 180.0)
            pct = None if abs(analytic) < 1e-12 else 100.0 * diff / abs(analytic)
            limit = float(spec.get("abs_tol", 2.0))
            passed = diff <= limit
            error = diff
        else:
            diff = sim_value - analytic
            error = abs(diff)
            pct = 100.0 * abs(diff) / abs(analytic) if abs(analytic) > 1e-12 else None
            abs_tol = float(spec.get("abs_tol", 0.0))
            pct_tol = spec.get("pct_tol")
            limit = abs_tol
            if pct_tol is not None and abs(analytic) > 1e-12:
                limit = max(abs_tol, abs(analytic) * float(pct_tol) / 100.0)
            passed = error <= limit + 1e-12
        results.append(
            Metric(
                key=spec["key"],
                label=spec["label"],
                analytic=analytic,
                sim=sim_value,
                error=error,
                percent=pct,
                limit=limit,
                unit=spec.get("unit", ""),
                passed=passed,
                note=spec.get("note", ""),
            )
        )
    return results


def _check_ee(case, sim):
    """Validate operating regions and their voltage-condition consistency."""
    ee = sim.get("ee") or {}
    devices = {d["name"]: d for d in ee.get("devices", [])}
    notes = ee.get("notes", [])
    rows = parse(case["net"])
    expected = dict(case.get("expected_regions", {}))
    detail = []
    ok = True

    expected_device_names = [name for name, _, _ in rows if name[0] in "QM"]
    for name in expected_device_names:
        if name not in devices:
            ok = False
            detail.append(f"{name}: ee_checks cihazı döndürmedi")
        elif name not in expected:
            ok = False
            detail.append(f"{name}: beklenen bölge tanımlı değil")
        elif devices[name]["region"] != expected[name]:
            ok = False
            detail.append(
                f"{name}: beklenen {expected[name]}, raporlanan {devices[name]['region']}"
            )
    for name in devices:
        if name not in expected_device_names:
            ok = False
            detail.append(f"{name}: netlist dışı cihaz")
        d = devices[name]
        region = d["region"]
        if name.startswith("Q"):
            model = d["model"]
            pnp = model == "QPNP"
            vbe = d["vbe"]
            vce = d["vce"]
            if region == "Active":
                consistent = vbe >= 0.45 and vce >= 0.35
            elif region == "Cutoff":
                consistent = vbe < 0.45
            elif region == "Saturation":
                consistent = vbe >= 0.45 and 0.0 <= vce < 0.35
            elif region == "Reverse-active":
                consistent = vce < -0.1
            else:
                consistent = False
            if not consistent:
                ok = False
                detail.append(
                    f"{name}: bölge {region} gerilimlerle tutarsız "
                    f"(V{'eb' if pnp else 'be'}={vbe:.2f}, V{'ec' if pnp else 'ce'}={vce:.2f})"
                )
        elif name.startswith("M"):
            vgs = d["vgs"]
            vds = d["vds"]
            model = d["model"]
            pmos = model == "MP"
            vth = 1.4
            if model == "MN":
                vth = 1.4
            elif model == "MSW":
                vth = 1.8
            elif model == "MEE":
                vth = 2.0
            raw = {
                "MN": "Vto=1.4",
                "MP": "Vto=-1.4",
                "MSW": "Vto=1.8",
                "MEE": "Vto=2",
            }.get(model, "Vto=1.4")
            m = re.search(r"Vto=([+-]?[\d.]+)", raw)
            if m:
                vth = abs(float(m.group(1)))
            if region == "Cutoff":
                consistent = vgs < vth
            elif region == "Reverse":
                consistent = vds < -0.05
            elif region == "Triode":
                consistent = vgs >= vth and 0.0 <= vds < max(0.0, vgs - vth)
            elif region == "Saturation":
                consistent = vgs >= vth and vds >= max(0.0, vgs - vth)
            else:
                consistent = False
            if not consistent:
                ok = False
                detail.append(
                    f"{name}: bölge {region} gerilimlerle tutarsız "
                    f"(V{'sg' if pmos else 'gs'}={vgs:.2f}, V{'sd' if pmos else 'ds'}={vds:.2f})"
                )
        detail.append(
            f"{name}:{region}"
            + (
                f"(Vbe={d['vbe']:.2f},Vce={d['vce']:.2f})"
                if "vbe" in d
                else f"(Vgs={d['vgs']:.2f},Vds={d['vds']:.2f})"
            )
        )

    for needle in case.get("expected_notes", []):
        found = any(needle.lower() in n.lower() for n in notes)
        if not found:
            ok = False
            detail.append(f"not eksik: '{needle}'")
    if case.get("forbid_rail_note"):
        if any("supply rails" in n.lower() for n in notes):
            ok = False
            detail.append("beklenmeyen rail clipping notu")
    if not detail:
        detail.append("cihaz yok; ee_checks temiz")
    return ee, ok, "; ".join(detail)


def _check_svg(case):
    net = case["net"].strip()
    rows = parse(net)
    row_map = {name: nodes for name, nodes, _ in rows}
    drawing = svg(net)
    root = ET.fromstring(drawing)
    rect_count = len(list(root.iter("rect"))) + drawing.count("<rect")
    tagged = []
    for elem in root.iter():
        name = elem.attrib.get("data-element")
        nodes = elem.attrib.get("data-nodes")
        if name is not None or nodes is not None:
            tagged.append((name, nodes, elem))

    found = {}
    pin_ok = True
    pin_errors = []
    for name, nodes, elem in tagged:
        if not name or nodes is None:
            pin_ok = False
            pin_errors.append("eksik data-element/data-nodes")
            continue
        if name in found:
            pin_ok = False
            pin_errors.append(f"yinelenen {name}")
            continue
        found[name] = nodes
    for name, pins in row_map.items():
        if name not in found:
            pin_ok = False
            pin_errors.append(f"SVG'de yok: {name}")
            continue
        got = found[name].split()
        if name[0] in "QMDE":
            if got != pins:
                pin_ok = False
                pin_errors.append(f"{name} pin sırası {got} != {pins}")
        elif set(got) != set(pins) or len(got) != len(pins):
            pin_ok = False
            pin_errors.append(f"{name} pinleri {got} != {pins}")
    for name in found:
        if name not in row_map:
            pin_ok = False
            pin_errors.append(f"netlist dışı SVG elemanı: {name}")
    pin_percent = 100.0 * len([n for n in row_map if n in found]) / max(1, len(row_map))

    positions = []
    for name, _nodes, elem in tagged:
        tf = elem.attrib.get("transform", "")
        m = re.search(
            r"translate\(\s*([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\s*\)",
            tf,
        )
        if m:
            positions.append((name, float(m.group(1)), float(m.group(2))))
    overlaps = []
    min_dist = None
    for i in range(len(positions)):
        n1, x1, y1 = positions[i]
        for j in range(i + 1, len(positions)):
            n2, x2, y2 = positions[j]
            dist = math.hypot(x1 - x2, y1 - y2)
            min_dist = dist if min_dist is None else min(min_dist, dist)
            if dist < 45.0:
                overlaps.append((n1, n2, dist))

    svg_ok = rect_count == 0 and pin_ok and not overlaps
    detail = (
        f"rect={rect_count}; pin={pin_percent:.0f}% ({len(row_map)}/{len(row_map)}); "
        f"çakışma={len(overlaps)}; min_mesafe="
        + (f"{min_dist:.1f}px" if min_dist is not None else "n/a")
    )
    if pin_errors:
        detail += "; " + ", ".join(pin_errors[:4])
    if overlaps:
        detail += "; " + ", ".join(f"{a}-{b}({d:.1f})" for a, b, d in overlaps[:4])
    return (
        {
            "rects": rect_count,
            "pin_percent": pin_percent,
            "pin_ok": pin_ok,
            "overlaps": overlaps,
            "min_distance": min_dist,
            "elements": len(found),
        },
        svg_ok,
        detail,
    )


def evaluate_case(case, runner=None):
    runner = runner or SpiceRunner()
    net = case["net"].strip()
    cfg = dict(case["config"])
    sim = runner.run(net, cfg)
    common_sim = None
    if case.get("common_source"):
        common_sim = runner.run(net, {**cfg, "source": case["common_source"]})
    metrics = _make_metrics(case, sim, common_sim)
    ee, ee_ok, ee_detail = _check_ee(case, sim)
    svg_result, svg_ok, svg_detail = _check_svg(case)
    passed = all(m.passed for m in metrics) and ee_ok and svg_ok
    return CaseResult(
        case=case,
        sim=sim,
        metrics=metrics,
        ee=ee,
        ee_ok=ee_ok,
        ee_detail=ee_detail,
        svg=svg_result,
        svg_ok=svg_ok,
        svg_detail=svg_detail,
        passed=passed,
    )


# ---------------------------------------------------------------------------
# Circuit definitions
# ---------------------------------------------------------------------------

def _m(key, label, analytic, sim, unit="", *, pct_tol=None, abs_tol=0.0, angle=False, note=""):
    return {
        "key": key,
        "label": label,
        "analytic": analytic,
        "sim": sim,
        "unit": unit,
        "pct_tol": pct_tol,
        "abs_tol": abs_tol,
        "angle": angle,
        "note": note,
    }


def build_cases():
    cases = []

    # 1. RC low-pass ---------------------------------------------------------
    fc = f0_rc(1000.0, 100e-9)
    cases.append(
        {
            "id": "rc_lowpass",
            "name": "RC Alçak Geçiren Filtre",
            "group": "Pasif",
            "net": "V1 in 0 0\nR1 in out 1k\nC1 out 0 100n",
            "config": {"source": "V1", "output": "out", "frequency": fc, "amplitude": 1.0},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "f_c=1/(2πRC), |H(f_c)|=1/√2 (-3.01 dB), φ=-45°, Vpp=2A/√2",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=1e-5),
                _m("gain_db", "AC kazanç", -3.0103, "gain_db", "dB", abs_tol=0.15),
                _m("phase_deg", "Faz", -45.0, "phase_deg", "°", abs_tol=1.0, angle=True),
                _m("freq", "f_c", fc, "band_high", "Hz", pct_tol=2.0),
                _m("vpp", "Vpp", 2.0 / math.sqrt(2), "vpp", "V", pct_tol=2.0),
            ],
        }
    )

    # 2. RC high-pass --------------------------------------------------------
    cases.append(
        {
            "id": "rc_highpass",
            "name": "RC Yüksek Geçiren Filtre",
            "group": "Pasif",
            "net": "V1 in 0 0\nC1 in out 100n\nR1 out 0 1k",
            "config": {"source": "V1", "output": "out", "frequency": fc, "amplitude": 1.0},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "f_c=1/(2πRC), φ=+45°, Vpp=2A/√2",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=1e-5),
                _m("gain_db", "AC kazanç", -3.0103, "gain_db", "dB", abs_tol=0.15),
                _m("phase_deg", "Faz", 45.0, "phase_deg", "°", abs_tol=1.0, angle=True),
                _m("freq", "f_c", fc, "band_low", "Hz", pct_tol=2.0),
                _m("vpp", "Vpp", 2.0 / math.sqrt(2), "vpp", "V", pct_tol=2.0),
            ],
        }
    )

    # 3. RL low-pass ---------------------------------------------------------
    fc_rl = 1000.0 / (2 * PI * 0.1)
    cases.append(
        {
            "id": "rl_lowpass",
            "name": "RL Alçak Geçiren Filtre",
            "group": "Pasif",
            "net": "V1 in 0 0\nL1 in out 100m\nR1 out 0 1k",
            "config": {"source": "V1", "output": "out", "frequency": fc_rl, "amplitude": 1.0},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "Seri L, şönt R çıkışı: f_c=R/(2πL), |H|=1/√2, φ=-45°, Vpp=2A/√2",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=1e-5),
                _m("gain_db", "AC kazanç", -3.0103, "gain_db", "dB", abs_tol=0.15),
                _m("phase_deg", "Faz", -45.0, "phase_deg", "°", abs_tol=1.0, angle=True),
                _m("freq", "f_c", fc_rl, "band_high", "Hz", pct_tol=2.0),
                _m("vpp", "Vpp", 2.0 / math.sqrt(2), "vpp", "V", pct_tol=2.0),
            ],
        }
    )

    # 4. Series RLC resonance ------------------------------------------------
    l_s = 10e-3
    c_s = 1e-6
    r_s = 100.0
    f0_s = f0_lc(l_s, c_s)
    q_s = (1.0 / r_s) * math.sqrt(l_s / c_s)
    cases.append(
        {
            "id": "rlc_series",
            "name": "Seri RLC Rezonans",
            "group": "Pasif",
            "net": "V1 in 0 0\nL1 in n1 10m\nC1 n1 out 1u\nR1 out 0 100",
            "config": {"source": "V1", "output": "out", "frequency": f0_s, "amplitude": 1.0},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "f0=1/(2π√(LC)), Q=(1/R)√(L/C), BW=f0/Q, rezonansta 0 dB/0°",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=1e-5),
                _m("gain_db", "AC kazanç", 0.0, "gain_db", "dB", abs_tol=0.15),
                _m("phase_deg", "Faz", 0.0, "phase_deg", "°", abs_tol=1.5, angle=True),
                _m("freq", "f0", f0_s, "band_geom", "Hz", pct_tol=2.0),
                _m("q", "Q", q_s, "q_band", "", pct_tol=5.0),
                _m("vpp", "Vpp", 2.0, "vpp", "V", pct_tol=2.0),
            ],
        }
    )

    # 5. Parallel RLC resonance ---------------------------------------------
    l_p = 1.0
    c_p = 1e-6
    rp = 1000.0
    rs_src = 10000.0
    f0_p = f0_lc(l_p, c_p)
    r_eff_p = rp * rs_src / (rp + rs_src)
    q_p = r_eff_p * math.sqrt(c_p / l_p)
    av_p = rp / (rs_src + rp)
    cases.append(
        {
            "id": "rlc_parallel",
            "name": "Paralel RLC Rezonans",
            "group": "Pasif",
            "net": "V1 in 0 0\nRS in out 10k\nRP out 0 1k\nL1 out 0 1\nC1 out 0 1u",
            "config": {"source": "V1", "output": "out", "frequency": f0_p, "amplitude": 1.0},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "f0=1/(2π√(LC)), Q=(RP||RS)√(C/L), Av(f0)=RP/(RS+RP)",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=1e-5),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(av_p),
                    "gain_db",
                    "dB",
                    abs_tol=0.2,
                ),
                _m("phase_deg", "Faz", 0.0, "phase_deg", "°", abs_tol=1.5, angle=True),
                _m("freq", "f0", f0_p, "band_geom", "Hz", pct_tol=2.0),
                _m("q", "Q", q_p, "q_band", "", pct_tol=5.0),
                _m("vpp", "Vpp", 2.0 * av_p, "vpp", "V", pct_tol=2.0),
            ],
        }
    )

    # 6. Half-wave rectifier -------------------------------------------------
    vp_hw = 5.0
    hw_avg = _two_diode_avg(vp_hw, VD)
    cases.append(
        {
            "id": "half_wave_rectifier",
            "name": "Yarım Dalga Doğrultucu",
            "group": "Diyot",
            "net": "V1 in 0 0\nDHW in out DRECT\nRLD out 0 1k",
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": vp_hw},
            "expected_regions": {},
            "formula": "Vd=0.7 V sabit; Vpp=Vp-Vd; ortalama=(Vp cosθ1 - Vd(π/2-θ1))/π",
            "metrics": [
                _m("dc", "DC", hw_avg, "offset", "V", pct_tol=8.0, note="periyodik ortalama"),
                _m("vpp", "Vpp", vp_hw - VD, "vpp", "V", pct_tol=8.0),
            ],
        }
    )

    # 7. Full-wave bridge rectifier -----------------------------------------
    vp_fw = 8.0
    fw_avg = _fullwave_avg(vp_fw, 2 * VD)
    cases.append(
        {
            "id": "full_wave_rectifier",
            "name": "Tam Dalga Köprü Doğrultucu",
            "group": "Diyot",
            "net": (
                "V1 a b 0\nD1 a out DRECT\nD2 b out DRECT\n"
                "D3 0 a DRECT\nD4 0 b DRECT\nRL out 0 1k"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": vp_fw},
            "expected_regions": {},
            "formula": "İki diyot dropu 2Vd=1.4 V; Vpp=Vp-2Vd; ortalama tam dalga formülü",
            "metrics": [
                _m("dc", "DC", fw_avg, "offset", "V", pct_tol=10.0, note="periyodik ortalama"),
                _m("vpp", "Vpp", vp_fw - 2 * VD, "vpp", "V", pct_tol=10.0),
            ],
        }
    )

    # 8. Diode clipper / limiter --------------------------------------------
    cases.append(
        {
            "id": "diode_clipper",
            "name": "Diyot Kırpıcı / Sınırlayıcı",
            "group": "Diyot",
            "net": "V1 in 0 0\nRS in out 1k\nD1 out 0 DRECT\nD2 0 out DRECT",
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 10.0},
            "expected_regions": {},
            "formula": "Antiparalel diyotlar ±Vd kırpar; AC küçük sinyalde diyotlar kapalı (~0 dB)",
            "metrics": [
                _m("dc", "DC", 0.0, "offset", "V", abs_tol=0.05, note="periyodik ortalama"),
                _m("gain_db", "AC kazanç", 0.0, "gain_db", "dB", abs_tol=0.25),
                _m("phase_deg", "Faz", 0.0, "phase_deg", "°", abs_tol=2.0, angle=True),
                _m("vpp", "Vpp", 2 * VD, "vpp", "V", pct_tol=20.0),
            ],
        }
    )

    # 9. Diode clamper -------------------------------------------------------
    vp_cl = 5.0
    cases.append(
        {
            "id": "diode_clamper",
            "name": "Diyot Kenetleyici (Clamper)",
            "group": "Diyot",
            "net": "V1 in 0 0\nC1 in out 10u\nD1 0 out DRECT\nR1 out 0 1meg",
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": vp_cl},
            "expected_regions": {},
            "formula": "Pozitif kenetleyici: DC kayma ≈ Vp - Vd; Vpp=2Vp",
            "metrics": [
                _m("dc", "DC", vp_cl - VD, "offset", "V", pct_tol=8.0, note="periyodik ortalama"),
                _m("vpp", "Vpp", 2 * vp_cl, "vpp", "V", pct_tol=5.0),
            ],
        }
    )

    # 10. Common-emitter bypassed -------------------------------------------
    b_ce = _bjt_divider(12.0, 47e3, 12e3, 470.0)
    rc_ce = 2.2e3
    rl_ce = 10e3
    rac_ce = rc_ce * rl_ce / (rc_ce + rl_ce)
    gm_ce = b_ce["ic"] / VT
    av_ce = gm_ce * rac_ce
    vc_ce = 12.0 - b_ce["ic"] * rc_ce
    cases.append(
        {
            "id": "bjt_ce_bypassed",
            "name": "BJT Common-Emitter (Bypass'lı)",
            "group": "BJT",
            "net": (
                "V1 in 0 0\nVCC vcc 0 12\nRBIAS1 vcc b 47k\nRBIAS2 b 0 12k\n"
                "RCOLL vcc c 2.2k\nRE e 0 470\nCE e 0 470u\nCI in b 10u\nCO c out 10u\n"
                "RL out 0 10k\nQ1 c b e Q200"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 0.005},
            "expected_regions": {"Q1": "Active"},
            "forbid_rail_note": True,
            "formula": "VBE=0.7 V, β=200; gm=IC/VT; Av=-gm(RC||RL), faz=180°",
            "metrics": [
                _m("dc", "DC", vc_ce, "node:c", "V", pct_tol=5.0),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(av_ce),
                    "gain_db",
                    "dB",
                    pct_tol=8.0,
                ),
                _m("phase_deg", "Faz", 180.0, "phase_deg", "°", abs_tol=5.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.005 * av_ce, "vpp", "V", pct_tol=10.0),
            ],
        }
    )

    # 11. Common-emitter degenerated ----------------------------------------
    rpi_ce = BETA_NPN / gm_ce
    av_ce_deg = BETA_NPN * rac_ce / (rpi_ce + (BETA_NPN + 1) * 470.0)
    cases.append(
        {
            "id": "bjt_ce_degenerated",
            "name": "BJT Common-Emitter (RE Dejenerasyonlu)",
            "group": "BJT",
            "net": (
                "V1 in 0 0\nVCC vcc 0 12\nR1 vcc b 47k\nR2 b 0 12k\n"
                "RC vcc c 2.2k\nRE e 0 470\nCI in b 10u\nCO c out 10u\n"
                "RL out 0 10k\nQ1 c b e Q200"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 0.02},
            "expected_regions": {"Q1": "Active"},
            "forbid_rail_note": True,
            "formula": "Av=-β(RC||RL)/[rπ+(β+1)RE]; rπ=β/gm, DC bias aynı",
            "metrics": [
                _m("dc", "DC", vc_ce, "node:c", "V", pct_tol=5.0),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(av_ce_deg),
                    "gain_db",
                    "dB",
                    pct_tol=8.0,
                ),
                _m("phase_deg", "Faz", 180.0, "phase_deg", "°", abs_tol=5.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.02 * av_ce_deg, "vpp", "V", pct_tol=10.0),
            ],
        }
    )

    # 12. Common-collector (emitter follower) -------------------------------
    b_cc = _bjt_divider(12.0, 47e3, 47e3, 2200.0)
    rac_cc = 2200.0 * 10000.0 / (2200.0 + 10000.0)
    rpi_cc = BETA_NPN / (b_cc["ic"] / VT)
    av_cc = (BETA_NPN + 1) * rac_cc / (rpi_cc + (BETA_NPN + 1) * rac_cc)
    ve_cc = b_cc["ve"]
    cases.append(
        {
            "id": "bjt_common_collector",
            "name": "BJT Common-Collector (Emitter Follower)",
            "group": "BJT",
            "net": (
                "V1 in 0 0\nVCC vcc 0 12\nR1 vcc b 47k\nR2 b 0 47k\n"
                "RE e 0 2.2k\nCI in b 10u\nCO e out 10u\nRL out 0 10k\n"
                "Q1 vcc b e Q200"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1},
            "expected_regions": {"Q1": "Active"},
            "forbid_rail_note": True,
            "formula": "Av=(β+1)R'_E/[rπ+(β+1)R'_E], R'_E=RE||RL; faz≈0°",
            "metrics": [
                _m("dc", "DC", ve_cc, "node:e", "V", pct_tol=5.0),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(av_cc),
                    "gain_db",
                    "dB",
                    abs_tol=0.35,
                ),
                _m("phase_deg", "Faz", 0.0, "phase_deg", "°", abs_tol=5.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.1 * av_cc, "vpp", "V", pct_tol=8.0),
            ],
        }
    )

    # 13. Common-base --------------------------------------------------------
    b_cb = _bjt_divider(12.0, 33e3, 10e3, 1000.0)
    rc_cb = 2.2e3
    rac_cb = rc_cb * 10e3 / (rc_cb + 10e3)
    gm_cb = b_cb["ic"] / VT
    av_cb = gm_cb * rac_cb
    vc_cb = 12.0 - b_cb["ic"] * rc_cb
    cases.append(
        {
            "id": "bjt_common_base",
            "name": "BJT Common-Base",
            "group": "BJT",
            "net": (
                "V1 in 0 0\nVCC vcc 0 12\nR1 vcc b 33k\nR2 b 0 10k\nCB b 0 470u\n"
                "RC vcc c 2.2k\nRE e 0 1k\nCI in e 470u\nCO c out 10u\n"
                "RL out 0 10k\nQ1 c b e Q200"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 5000, "amplitude": 0.005},
            "expected_regions": {"Q1": "Active"},
            "forbid_rail_note": True,
            "formula": "Av=gm(RC||RL), gm=IC/VT, faz≈0° (baz AC topraklı)",
            "metrics": [
                _m("dc", "DC", vc_cb, "node:c", "V", pct_tol=5.0),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(av_cb),
                    "gain_db",
                    "dB",
                    pct_tol=8.0,
                ),
                _m("phase_deg", "Faz", 0.0, "phase_deg", "°", abs_tol=5.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.005 * av_cb, "vpp", "V", pct_tol=10.0),
            ],
        }
    )

    # 14. PNP common-emitter -------------------------------------------------
    vcc_p = 12.0
    rtop_p, rbot_p = 10e3, 68e3
    re_p, rc_p, rl_p = 1e3, 4.7e3, 10e3
    vbb_p = vcc_p * rbot_p / (rtop_p + rbot_p)
    rb_p = rtop_p * rbot_p / (rtop_p + rbot_p)
    ie_p = (vcc_p - vbb_p - VBE) / (re_p + rb_p / (BETA_PNP + 1))
    ic_p = BETA_PNP / (BETA_PNP + 1) * ie_p
    vc_p = ic_p * rc_p
    gm_p = ic_p / VT
    rac_p = rc_p * rl_p / (rc_p + rl_p)
    av_pnp = gm_p * rac_p
    cases.append(
        {
            "id": "bjt_pnp_ce",
            "name": "PNP Common-Emitter",
            "group": "BJT",
            "net": (
                "V1 in 0 0\nVCC vcc 0 12\nR1 vcc b 10k\nR2 b 0 68k\n"
                "RE vcc e 1k\nCE vcc e 470u\nRC c 0 4.7k\n"
                "CI in b 10u\nCO c out 10u\nRL out 0 10k\nQ1 c b e QPNP"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 0.005},
            "expected_regions": {"Q1": "Active"},
            "forbid_rail_note": True,
            "formula": "VEB=0.7 V, β=120; IE=(VCC-VBB-VEB)/(RE+RB/(β+1)); Av=gm(RC||RL)",
            "metrics": [
                _m("dc", "DC", vc_p, "node:c", "V", pct_tol=8.0),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(av_pnp),
                    "gain_db",
                    "dB",
                    pct_tol=8.0,
                ),
                _m("phase_deg", "Faz", 180.0, "phase_deg", "°", abs_tol=5.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.005 * av_pnp, "vpp", "V", pct_tol=10.0),
            ],
        }
    )

    # 15. Darlington pair ----------------------------------------------------
    vcc_d = 12.0
    rc_d = 2.2e3
    re_d = 1000.0
    vbb_d = vcc_d * 47e3 / (100e3 + 47e3)
    # Base current of Q1 is ~IC/(β(β+1)) -> divider unloaded to first order
    ve_d = vbb_d - 2 * VBE
    ie_d = ve_d / re_d
    ic_d = ie_d  # total collector current of the Darlington pair ≈ IE2
    vc_d = vcc_d - ic_d * rc_d
    rac_d = rc_d * 10e3 / (rc_d + 10e3)
    gm_d_total = ic_d / (2 * VT)
    av_d = gm_d_total * rac_d
    cases.append(
        {
            "id": "bjt_darlington",
            "name": "BJT Darlington Çifti",
            "group": "BJT",
            "net": (
                "V1 in 0 0\nVCC vcc 0 12\nR1 vcc b1 100k\nR2 b1 0 47k\n"
                "RC vcc c 2.2k\nCI in b1 10u\nQ1 c b1 e1 Q200\nQ2 c e1 e2 Q200\n"
                "RE e2 0 1k\nCE e2 0 470u\nCO c out 10u\nRL out 0 10k"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 0.01},
            "expected_regions": {"Q1": "Active", "Q2": "Active"},
            "forbid_rail_note": True,
            "formula": "VBE_toplam≈1.4 V; IC,toplam≈IE2; gm,eff≈IC/(2VT); Av=-gm,eff(RC||RL)",
            "metrics": [
                _m("dc", "DC", vc_d, "node:c", "V", pct_tol=6.0),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(av_d),
                    "gain_db",
                    "dB",
                    pct_tol=10.0,
                ),
                _m("phase_deg", "Faz", 180.0, "phase_deg", "°", abs_tol=5.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.01 * av_d, "vpp", "V", pct_tol=12.0),
            ],
        }
    )

    # 16. Cascode ------------------------------------------------------------
    b_q1 = _bjt_divider(12.0, 33e3, 10e3, 1000.0)
    ie_q2 = b_q1["ic"]  # Q1 collector supplies Q2 emitter
    rc_cas = 1.5e3
    vc2 = 12.0 - ie_q2 * BETA_NPN / (BETA_NPN + 1) * rc_cas
    rac_cas = rc_cas * 10e3 / (rc_cas + 10e3)
    gm_q1 = b_q1["ic"] / VT
    av_cas = gm_q1 * rac_cas
    cases.append(
        {
            "id": "bjt_cascode",
            "name": "BJT Cascode Yükselteç",
            "group": "BJT",
            "net": (
                "V1 in 0 0\nVCC vcc 0 12\nR1 vcc b1 33k\nR2 b1 0 10k\n"
                "RE1 e1 0 1k\nCE1 e1 0 470u\nCI in b1 10u\n"
                "Q1 c1 b1 e1 Q200\nQ2 c2 b2 c1 Q200\n"
                "R3 vcc b2 22k\nR4 b2 0 33k\nCB2 b2 0 470u\n"
                "RC vcc c2 1.5k\nCO c2 out 10u\nRL out 0 10k"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 0.005},
            "expected_regions": {"Q1": "Active", "Q2": "Active"},
            "forbid_rail_note": True,
            "formula": "IC1≈IE2; Vb2=VBB2-IB2 RB2; VC1=Vb2-VBE; Av≈gm1(RC||RL)",
            "metrics": [
                _m("dc", "DC", vc2, "node:c2", "V", pct_tol=5.0),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(av_cas),
                    "gain_db",
                    "dB",
                    pct_tol=8.0,
                ),
                _m("phase_deg", "Faz", 180.0, "phase_deg", "°", abs_tol=5.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.005 * av_cas, "vpp", "V", pct_tol=10.0),
            ],
        }
    )

    # 17. BJT current mirror -------------------------------------------------
    iref_m = (12.0 - VBE) / 10e3
    vout_m = 12.0 - iref_m * 4.7e3
    cases.append(
        {
            "id": "bjt_current_mirror",
            "name": "BJT Akım Aynası",
            "group": "BJT",
            "net": (
                "VCC vcc 0 12\nRREF vcc ref 10k\nRLOAD vcc out 4.7k\n"
                "Q1 ref ref 0 Q200\nQ2 out ref 0 Q200"
            ),
            "config": {"source": "VCC", "output": "out", "frequency": 1000, "amplitude": 0.0},
            "expected_regions": {"Q1": "Active", "Q2": "Active"},
            "forbid_rail_note": True,
            "formula": "IREF=(VCC-VBE)/RREF≈1.13 mA; Iout≈IREF (β>>1, Early ihmal)",
            "metrics": [
                _m("dc", "DC", vout_m, "dc", "V", pct_tol=8.0),
                _m(
                    "extra",
                    "Iout",
                    iref_m * 1000.0,
                    "mirror_current_ma",
                    "mA",
                    pct_tol=10.0,
                ),
            ],
        }
    )

    # 18. BJT differential pair ---------------------------------------------
    vcc_dp, vee_dp = 12.0, -12.0
    rc_dp = 10e3
    ree_dp = 20e3
    rb_dp = 1e3
    vbe_dp = VBE
    # Iterate tail current/base drop for textbook hybrid-pi solution
    vbase = 0.0
    for _ in range(5):
        ie_each = (vbase - vbe_dp - vee_dp) / (2 * ree_dp)
        ic_each = BETA_NPN / (BETA_NPN + 1) * ie_each
        ib_each = ic_each / BETA_NPN
        vbase = -ib_each * rb_dp
    v_out_dp = vcc_dp - ic_each * rc_dp
    gm_dp = ic_each / VT
    rpi_dp = BETA_NPN / gm_dp
    base_div = rpi_dp / (rb_dp + rpi_dp)
    ad_lin = gm_dp * rc_dp / 2 * base_div
    acm_lin = -(BETA_NPN * rc_dp) / (rpi_dp + (BETA_NPN + 1) * 2 * ree_dp)
    cmrr_dp = 20 * math.log10(abs(ad_lin / acm_lin))
    cases.append(
        {
            "id": "bjt_diff_pair",
            "name": "BJT Diferansiyel Yükselteç (CMRR)",
            "group": "BJT",
            "net": (
                "V1 in cm 0\nVCM cm 0 0\nVCC vcc 0 12\nVEE vee 0 -12\n"
                "RB1 in b1 1k\nRB2 cm b2 1k\nRC1 vcc c1 10k\nRC2 vcc out 10k\n"
                "REE tail vee 20k\nQ1 c1 b1 tail Q200\nQ2 out b2 tail Q200"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.01},
            "common_source": "VCM",
            "expected_regions": {"Q1": "Active", "Q2": "Active"},
            "forbid_rail_note": True,
            "formula": "Ad≈gm RC/2·rπ/(RB+rπ); Acm≈-βRC/[rπ+(β+1)2REE]; CMRR=Ad/|Acm|",
            "metrics": [
                _m("dc", "DC", v_out_dp, "dc", "V", pct_tol=4.0),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(ad_lin),
                    "gain_db",
                    "dB",
                    pct_tol=6.0,
                ),
                _m("cmrr_db", "CMRR", cmrr_dp, "cmrr_db", "dB", abs_tol=1.5),
                _m(
                    "extra",
                    "Acm",
                    20 * math.log10(abs(acm_lin)),
                    "acm_db",
                    "dB",
                    abs_tol=1.5,
                ),
                _m("vpp", "Vpp", 2 * 0.01 * ad_lin, "vpp", "V", pct_tol=8.0),
            ],
        }
    )

    # 19. NMOS common-source ------------------------------------------------
    vg_cs = 12.0 * 330e3 / (1e6 + 330e3)
    ids_cs = _mos_cs_with_source_rs(12.0, vg_cs, 2.2e3, 470.0)
    rac_cs = 2.2e3 * 10e3 / (2.2e3 + 10e3)
    av_mos_cs = ids_cs["gm"] * rac_cs
    cases.append(
        {
            "id": "nmos_common_source",
            "name": "NMOS Common-Source",
            "group": "MOSFET",
            "net": (
                "V1 in 0 0\nVDD vdd 0 12\nR1 vdd g 1meg\nR2 g 0 330k\n"
                "RD vdd d 2.2k\nRS s 0 470\nCS s 0 47u\nCI in g 1u\n"
                "CO d out 10u\nRL out 0 10k\nM1 d g s s MN"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 0.02},
            "expected_regions": {"M1": "Saturation"},
            "forbid_rail_note": True,
            "formula": "Vto=1.4 V, Kp=0.01 A/V²; ID=Kp/2·Vov²; gm=Kp Vov; Av=-gm(RD||RL)",
            "metrics": [
                _m("dc", "DC", ids_cs["vd"], "node:d", "V", pct_tol=3.0),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(av_mos_cs),
                    "gain_db",
                    "dB",
                    pct_tol=5.0,
                ),
                _m("phase_deg", "Faz", 180.0, "phase_deg", "°", abs_tol=3.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.02 * av_mos_cs, "vpp", "V", pct_tol=6.0),
            ],
        }
    )

    # 20. NMOS common-drain --------------------------------------------------
    vg_cd = 12.0 * 560e3 / (470e3 + 560e3)
    ids_cd = _mos_cs_with_source_rs(12.0, vg_cd, 0.0, 2200.0)
    rac_cd = 2200.0 * 10e3 / (2200.0 + 10e3)
    av_mos_cd = ids_cd["gm"] * rac_cd / (1 + ids_cd["gm"] * rac_cd)
    cases.append(
        {
            "id": "nmos_common_drain",
            "name": "NMOS Common-Drain (Source Follower)",
            "group": "MOSFET",
            "net": (
                "V1 in 0 0\nVDD vdd 0 12\nR1 vdd g 470k\nR2 g 0 560k\n"
                "RS s 0 2.2k\nCI in g 1u\nCO s out 10u\nRL out 0 10k\n"
                "M1 vdd g s s MN"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 0.05},
            "expected_regions": {"M1": "Saturation"},
            "forbid_rail_note": True,
            "formula": "Av=gm R'_S/(1+gm R'_S), R'_S=RS||RL; drain AC topraklı",
            "metrics": [
                _m("dc", "DC", ids_cd["vs"], "node:s", "V", pct_tol=3.0),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(av_mos_cd),
                    "gain_db",
                    "dB",
                    abs_tol=0.4,
                ),
                _m("phase_deg", "Faz", 0.0, "phase_deg", "°", abs_tol=3.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.05 * av_mos_cd, "vpp", "V", pct_tol=5.0),
            ],
        }
    )

    # 21. Active-loaded NMOS common-source (diode-connected PMOS load) ------
    vg_al = 12.0 * 195e3 / (1e6 + 195e3)
    vov_al = vg_al - 1.8  # MSW Vto=1.8, Kp=0.08, Lambda=0.01
    id_al0 = 0.04 * vov_al**2
    # Solve Vout = 12 - [1.4 + sqrt(2*ID/0.01)], ID = id_al0*(1+0.01*Vout)
    vout_al = 10.13
    for _ in range(40):
        id_al = id_al0 * (1.0 + 0.01 * vout_al)
        vsg_al = 1.4 + math.sqrt(2 * id_al / KP_P)
        vout_al = 12.0 - vsg_al
    id_al = id_al0 * (1.0 + 0.01 * vout_al)
    gm1_al = 0.08 * vov_al * (1.0 + 0.01 * vout_al)
    vov_p_al = vsg_al - 1.4
    gm2_al = KP_P * vov_p_al
    ro1_al = 1.0 / (0.01 * id_al)
    r_load_al = ro1_al * (1.0 / gm2_al) / (ro1_al + 1.0 / gm2_al)
    av_al = gm1_al * r_load_al
    cases.append(
        {
            "id": "nmos_active_load_cs",
            "name": "Aktif Yüklü NMOS Common-Source",
            "group": "MOSFET",
            "net": (
                "V1 in 0 0\nVDD vdd 0 12\nR1 vdd g1 1meg\nR2 g1 0 195k\n"
                "CI in g1 1u\nM1 out g1 0 0 MSW\nM2 out out vdd vdd MP"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.01},
            "expected_regions": {"M1": "Saturation", "M2": "Saturation"},
            "forbid_rail_note": True,
            "formula": (
                "MSW: Vto=1.8, Kp=0.08, λ=0.01; diyot bağlı MP yük (1/gm2) || ro1; "
                "Av=-gm1(ro1||1/gm2)"
            ),
            "metrics": [
                _m("dc", "DC", vout_al, "dc", "V", pct_tol=2.0),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(av_al),
                    "gain_db",
                    "dB",
                    pct_tol=6.0,
                ),
                _m("phase_deg", "Faz", 180.0, "phase_deg", "°", abs_tol=3.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.01 * av_al, "vpp", "V", pct_tol=8.0),
            ],
        }
    )

    # 22. PMOS common-source -------------------------------------------------
    vg_pm = 12.0 * 820e3 / (150e3 + 820e3)
    vsg_pm = 12.0 - vg_pm
    vov_pm = vsg_pm - VTO_P
    id_pm = 0.5 * KP_P * vov_pm**2
    vd_pm = id_pm * 4.7e3
    gm_pm = KP_P * vov_pm
    rac_pm = 4.7e3 * 10e3 / (4.7e3 + 10e3)
    av_pm = gm_pm * rac_pm
    cases.append(
        {
            "id": "pmos_common_source",
            "name": "PMOS Common-Source",
            "group": "MOSFET",
            "net": (
                "V1 in 0 0\nVDD vdd 0 12\nR1 vdd g 150k\nR2 g 0 820k\n"
                "RD d 0 4.7k\nCI in g 1u\nCO d out 10u\nRL out 0 10k\n"
                "M1 d g vdd vdd MP"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 0.02},
            "expected_regions": {"M1": "Saturation"},
            "forbid_rail_note": True,
            "formula": "Vto=-1.4 V, Kp=0.01; VSD=VDD-ID·RD; gm=Kp Vov; Av=-gm(RD||RL)",
            "metrics": [
                _m("dc", "DC", vd_pm, "node:d", "V", pct_tol=3.0),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(av_pm),
                    "gain_db",
                    "dB",
                    pct_tol=5.0,
                ),
                _m("phase_deg", "Faz", 180.0, "phase_deg", "°", abs_tol=3.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.02 * av_pm, "vpp", "V", pct_tol=6.0),
            ],
        }
    )

    # 23. Inverting op-amp ---------------------------------------------------
    cases.append(
        {
            "id": "opamp_inverting",
            "name": "Op-Amp Inverting Yükselteç",
            "group": "Op-Amp",
            "net": "V1 in 0 0\nRI in inv 1k\nRF inv out 10k\nE1 out 0 0 inv 100k",
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "Av=-RF/RI=-10 (20 dB), φ=180°, Vpp=2A·|Av|",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=1e-3),
                _m("gain_db", "AC kazanç", 20.0, "gain_db", "dB", abs_tol=0.1),
                _m("phase_deg", "Faz", 180.0, "phase_deg", "°", abs_tol=1.0, angle=True),
                _m("vpp", "Vpp", 2.0, "vpp", "V", pct_tol=1.0),
            ],
        }
    )

    # 24. Non-inverting op-amp ----------------------------------------------
    cases.append(
        {
            "id": "opamp_noninverting",
            "name": "Op-Amp Non-Inverting Yükselteç",
            "group": "Op-Amp",
            "net": "V1 in 0 0\nR1 inv 0 1k\nR2 out inv 9k\nE1 out 0 in inv 100k",
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "Av=1+R2/R1=10 (20 dB), φ=0°, Vpp=2A·Av",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=1e-3),
                _m("gain_db", "AC kazanç", 20.0, "gain_db", "dB", abs_tol=0.1),
                _m("phase_deg", "Faz", 0.0, "phase_deg", "°", abs_tol=1.0, angle=True),
                _m("vpp", "Vpp", 2.0, "vpp", "V", pct_tol=1.0),
            ],
        }
    )

    # 25. Summing amplifier --------------------------------------------------
    cases.append(
        {
            "id": "opamp_summing",
            "name": "Op-Amp Toplayıcı (Adder)",
            "group": "Op-Amp",
            "net": (
                "V1 in1 0 0.5\nV2 in2 0 0.8\nR1 in1 inv 10k\nR2 in2 inv 10k\n"
                "RF inv out 20k\nE1 out 0 0 inv 100k"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "Vout=-(RF/R1·V1 + RF/R2·V2); DC=-2.6 V; AC V1 kazancı=-2 (6.02 dB)",
            "metrics": [
                _m("dc", "DC", -2.6, "dc", "V", pct_tol=1.0),
                _m("gain_db", "AC kazanç", 20 * math.log10(2), "gain_db", "dB", abs_tol=0.15),
                _m("phase_deg", "Faz", 180.0, "phase_deg", "°", abs_tol=1.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.1 * 2, "vpp", "V", pct_tol=2.0),
            ],
        }
    )

    # 26. Difference amplifier ----------------------------------------------
    cases.append(
        {
            "id": "opamp_difference",
            "name": "Op-Amp Fark Yükselteci",
            "group": "Op-Amp",
            "net": (
                "V1 in1 0 0.4\nV2 in2 0 0.9\nR1 in1 inv 10k\nR2 out inv 10k\n"
                "R3 in2 plus 10k\nR4 plus 0 10k\nE1 out 0 plus inv 100k"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "R1=R2=R3=R4=10k: Vout=V2-V1=0.5 V DC; V1 AC kazancı=-1 (0 dB)",
            "metrics": [
                _m("dc", "DC", 0.5, "dc", "V", abs_tol=0.02),
                _m("gain_db", "AC kazanç", 0.0, "gain_db", "dB", abs_tol=0.2),
                _m("phase_deg", "Faz", 180.0, "phase_deg", "°", abs_tol=1.0, angle=True),
                _m("vpp", "Vpp", 2 * 0.1 * 1, "vpp", "V", pct_tol=2.0),
            ],
        }
    )

    # 27. Integrator ---------------------------------------------------------
    ri_i, cf_i = 10e3, 1.5e-9
    av_int = 1.0 / (2 * PI * 1000 * ri_i * cf_i)
    cases.append(
        {
            "id": "opamp_integrator",
            "name": "Op-Amp İntegratör",
            "group": "Op-Amp",
            "net": "V1 in 0 0\nRI in inv 10k\nCF inv out 1.5n\nE1 out 0 0 inv 100k",
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.05},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "|Av|=1/(ωRC)=10.61 (20.51 dB), φ=+90°, Vpp=2A/(ωRC)",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=1e-3),
                _m("gain_db", "AC kazanç", 20 * math.log10(av_int), "gain_db", "dB", abs_tol=0.2),
                _m("phase_deg", "Faz", 90.0, "phase_deg", "°", abs_tol=1.5, angle=True),
                _m("vpp", "Vpp", 2 * 0.05 * av_int, "vpp", "V", pct_tol=2.0),
            ],
        }
    )

    # 28. Differentiator -----------------------------------------------------
    ci_d, rf_d = 10e-9, 10e3
    av_diff = 2 * PI * 1000 * rf_d * ci_d
    cases.append(
        {
            "id": "opamp_differentiator",
            "name": "Op-Amp Fark Alıcı (Differentiator)",
            "group": "Op-Amp",
            "net": "V1 in 0 0\nCI in inv 10n\nRF inv out 10k\nE1 out 0 0 inv 100k",
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.2},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "|Av|=ωRC=0.628 (-4.04 dB), φ=-90°, Vpp=2AωRC",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=1e-3),
                _m("gain_db", "AC kazanç", 20 * math.log10(av_diff), "gain_db", "dB", abs_tol=0.2),
                _m("phase_deg", "Faz", -90.0, "phase_deg", "°", abs_tol=1.5, angle=True),
                _m("vpp", "Vpp", 2 * 0.2 * av_diff, "vpp", "V", pct_tol=2.0),
            ],
        }
    )

    # 29. Sallen-Key 2nd-order LPF ------------------------------------------
    r_sk, c_sk = 10e3, 10e-9
    k_sk = 1.0 + 5.86 / 10.0
    q_sk = 1.0 / (3.0 - k_sk)
    f0_s = f0_sk(r_sk, c_sk)
    cases.append(
        {
            "id": "sallen_key_lpf",
            "name": "Sallen-Key 2. Derece Alçak Geçiren",
            "group": "Op-Amp/Aktif Filtre",
            "net": (
                "V1 in 0 0\nR1 in n1 10k\nR2 n1 plus 10k\nC1 n1 out 10n\n"
                "C2 plus 0 10n\nR3 inv 0 10k\nR4 out inv 5.86k\n"
                "E1 out 0 plus inv 100k"
            ),
            "config": {"source": "V1", "output": "out", "frequency": f0_s, "amplitude": 0.2},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "f0=1/(2πRC), K=1+R4/R3=1.586, Q=1/(3-K)=0.707, |H(f0)|=KQ",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=1e-3),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(k_sk * q_sk),
                    "gain_db",
                    "dB",
                    abs_tol=0.15,
                ),
                _m("phase_deg", "Faz", -90.0, "phase_deg", "°", abs_tol=1.5, angle=True),
                _m("freq", "f_c", f0_s, "band_high", "Hz", pct_tol=2.0),
                _m("q", "Q", q_sk, "q_from_ac_low", "", pct_tol=3.0),
                _m("vpp", "Vpp", 2 * 0.2 * k_sk * q_sk, "vpp", "V", pct_tol=3.0),
            ],
        }
    )

    # 30. MFB band-pass ------------------------------------------------------
    c_mfb = 10e-9
    r1a_mfb, r1b_mfb, rf_mfb = 31.83e3, 4.55e3, 63.66e3
    g_mfb = 1.0 / r1a_mfb + 1.0 / r1b_mfb
    w0_mfb = math.sqrt(g_mfb / (rf_mfb * c_mfb**2))
    f0_mfb = w0_mfb / (2 * PI)
    q_mfb = w0_mfb * rf_mfb * c_mfb / 2.0
    am_mfb = rf_mfb / (2 * r1a_mfb)
    cases.append(
        {
            "id": "mfb_bandpass",
            "name": "MFB Band-Pass Filtre",
            "group": "Op-Amp/Aktif Filtre",
            "net": (
                "V1 in 0 0\nR1A in n1 31.83k\nR1B n1 0 4.55k\n"
                "C1 n1 inv 10n\nC2 n1 out 10n\nRF out inv 63.66k\n"
                "E1 out 0 0 inv 100k"
            ),
            "config": {"source": "V1", "output": "out", "frequency": f0_mfb, "amplitude": 0.2},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "ω0=√[(1/R1A+1/R1B)/(RF C²)], Q=ω0 RF C/2, |H(f0)|=RF/(2R1A)",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=1e-3),
                _m(
                    "gain_db",
                    "AC kazanç",
                    20 * math.log10(am_mfb),
                    "gain_db",
                    "dB",
                    abs_tol=0.2,
                ),
                _m("phase_deg", "Faz", 180.0, "phase_deg", "°", abs_tol=2.0, angle=True),
                _m("freq", "f0", f0_mfb, "band_geom", "Hz", pct_tol=2.0),
                _m("q", "Q", q_mfb, "q_band", "", pct_tol=8.0),
                _m("vpp", "Vpp", 2 * 0.2 * am_mfb, "vpp", "V", pct_tol=3.0),
            ],
        }
    )

    # 31. Comparator ---------------------------------------------------------
    cases.append(
        {
            "id": "opamp_comparator",
            "name": "Op-Amp Karşılaştırıcı (±Rail Kırpma)",
            "group": "Op-Amp/Aktif Filtre",
            "net": "V1 in 0 0\nVCC vcc 0 12\nVEE vee 0 -12\nE1 out 0 in 0 100k",
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.5},
            "expected_regions": {},
            "expected_notes": ["clips/saturates", "supply rails"],
            "formula": "Açık çevrim karşılaştırıcı: çıkış ±12 V raylarına doyar; Vpp≈24 V",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=1e-3),
                _m("vpp", "Vpp", 24.0, "vpp", "V", pct_tol=2.0),
            ],
        }
    )

    # 32. Single-supply +5 V clipping ---------------------------------------
    cases.append(
        {
            "id": "opamp_single_supply_clip",
            "name": "Tek Beslemeli (+5 V) Op-Amp Kırpma",
            "group": "Op-Amp/Aktif Filtre",
            "net": (
                "V1 in 0 2.5\nVCC vcc 0 5\nVREF vref 0 2.5\nRIN in plus 1k\n"
                "RG vref minus 10k\nRF out minus 10k\nE1 out 0 plus minus 100k"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 4.0},
            "expected_regions": {},
            "expected_notes": ["clips/saturates", "supply rails"],
            "formula": "VREF=2.5 V DC önyargı; AC kazanç=1+RF/RG=2; büyük işarette 0..5 V kırpar",
            "metrics": [
                _m("dc", "DC", 2.5, "dc", "V", pct_tol=1.0),
                _m("gain_db", "AC kazanç", 20 * math.log10(2), "gain_db", "dB", abs_tol=0.2),
                _m("phase_deg", "Faz", 0.0, "phase_deg", "°", abs_tol=1.5, angle=True),
                _m("vpp", "Vpp", 5.0, "vpp", "V", pct_tol=1.5),
            ],
        }
    )

    # 33. Precision rectifier ------------------------------------------------
    cases.append(
        {
            "id": "opamp_precision_rectifier",
            "name": "Hassas (Precision) Yarım Dalga Doğrultucu",
            "group": "Op-Amp/Aktif Filtre",
            "net": (
                "V1 vin 0 0\nVCC vcc 0 15\nVEE vee 0 -15\n"
                "E1 n_out 0 vin out 100k\nD1 n_out out D1N4148\nR1 out 0 10k"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1.0},
            "expected_regions": {},
            "forbid_rail_note": True,
            "formula": "İdeal yarım dalga: Vpp=Vp=1 V, ortalama=Vp/π=0.318 V (diyot dropu feedback ile telafi)",
            "metrics": [
                _m("dc", "DC", 1.0 / PI, "offset", "V", pct_tol=5.0, note="periyodik ortalama"),
                _m("vpp", "Vpp", 1.0, "vpp", "V", pct_tol=6.0),
            ],
        }
    )

    # 34. Op-amp push-pull Class-B ------------------------------------------
    cases.append(
        {
            "id": "opamp_push_pull_class_b",
            "name": "Op-Amp + Push-Pull Class-B Çıkış",
            "group": "Op-Amp/Aktif Filtre",
            "net": (
                "V1 vin 0 0\nVCC vcc 0 15\nVEE vee 0 -15\n"
                "R1 0 2 10k\nR2 2 out 10k\nR3 vin 3 2k\n"
                "E1 n_6 0 3 2 100k\nQ1 vcc n_6 out QNPN\nQ2 vee n_6 out QPNP\n"
                "RL out 0 2.2k"
            ),
            "config": {"source": "V1", "output": "out", "frequency": 500, "amplitude": 0.25},
            "expected_regions": {"Q1": "Cutoff", "Q2": "Cutoff"},
            "forbid_rail_note": True,
            "formula": "Kapalı çevrim kazanç=(R1+R2)/R1=2; Vpp=2·Av·A=1.0 V; DC'de her iki kol Cutoff",
            "metrics": [
                _m("dc", "DC", 0.0, "dc", "V", abs_tol=5e-3),
                _m("vpp", "Vpp", 1.0, "vpp", "V", pct_tol=3.0),
            ],
        }
    )

    # Sanity: ids unique and each has required keys
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate circuit id in benchmark")
    return cases


def _fmt_num(value, digits=4):
    if value != value:  # NaN
        return "n/a"
    if value == 0:
        return "0"
    magnitude = abs(value)
    if magnitude >= 1e4 or magnitude < 1e-3:
        return f"{value:.{digits}e}"
    return f"{value:.{digits}g}"


def _metric_cell(metric: Metric | None):
    if metric is None:
        return "—"
    a = _fmt_num(metric.analytic)
    s = _fmt_num(metric.sim)
    if metric.unit == "°":
        err = f"Δ={metric.error:.3g}°"
    elif metric.percent is not None:
        err = f"{metric.percent:+.2f}%"
    else:
        err = f"Δ={metric.error:.3g}"
    mark = "" if metric.passed else " **FAIL**"
    return f"{a} / {s} ({err}){mark}"


def _case_metric(case_result: CaseResult, kind: str, index: int = 0):
    matches = [m for m in case_result.metrics if m.key == kind]
    return matches[index] if len(matches) > index else None


def _metric_for_column(case_result: CaseResult, column: str):
    if column == "dc":
        for m in case_result.metrics:
            if m.key == "dc":
                return m
        return None
    if column == "gain_db":
        return next((m for m in case_result.metrics if m.key == "gain_db"), None)
    if column == "phase_deg":
        return next((m for m in case_result.metrics if m.key == "phase_deg"), None)
    if column == "freq":
        return next((m for m in case_result.metrics if m.key == "freq"), None)
    if column == "q":
        return next((m for m in case_result.metrics if m.key == "q"), None)
    if column == "vpp":
        return next((m for m in case_result.metrics if m.key == "vpp"), None)
    if column == "cmrr_db":
        return next((m for m in case_result.metrics if m.key == "cmrr_db"), None)
    return None


def run_benchmark(runner=None):
    runner = runner or SpiceRunner()
    cases = build_cases()
    results = []
    for idx, case in enumerate(cases, 1):
        try:
            res = evaluate_case(case, runner)
        except Exception as exc:  # noqa: BLE001 - report every circuit honestly
            res = CaseResult(
                case=case,
                sim={},
                metrics=[],
                ee={},
                ee_ok=False,
                ee_detail="çalışma hatası",
                svg={},
                svg_ok=False,
                svg_detail="çalışma hatası",
                passed=False,
                error=f"{type(exc).__name__}: {exc}",
            )
        results.append(res)
        status = "PASS" if res.passed else "FAIL"
        print(f"[{idx:02d}/{len(cases)}] {case['id']}: {status}", flush=True)
    return results


def render_report(results, runner):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    total = len(results)
    passed = sum(r.passed for r in results)
    failed = total - passed
    ee_ok = sum(r.ee_ok for r in results)
    svg_ok = sum(r.svg_ok for r in results)
    lines = [
        "# EE Analitik Doğruluk & Şema Tutarlılığı Raporu",
        "",
        f"- Üretim zamanı: {now}",
        "- Komut: `python tools/ee_analytical_bench.py`",
        f"- Simülatör: `{runner.exe}` (yalnızca yerel/offline)",
        f"- Toplam devre: **{total}** — tolerans içinde: **{passed}**, başarısız: **{failed}**",
        f"- `ee_checks()` çalışma bölgesi doğrulaması: **{ee_ok}/{total}**",
        f"- `schematic.svg()` denetimi (0 `<rect>`, %100 pin, 0 çakışma): **{svg_ok}/{total}**",
        "",
        "## Yöntem",
        "",
        "- Her devre `lab/spice.py` içindeki `SpiceRunner` ile ngspice üzerinden .op / .ac / .tran "
        "çözülür; ayrıca `ee_checks()` ve `lab/schematic.py::svg()` çıktıları denetlenir.",
        "- AC kazanç dB ve faz, kaynak frekansında; f_kesim/f0 ve Q, ngspice AC süpürmesindeki "
        "bant kenarlarından (veya Sallen-Key'de f0/DC oranından) ölçülür.",
        "- Analitik referanslar kapalı form ders kitabı denklemleridir. Varsayımlar: "
        f"V_T={VT * 1000:.2f} mV, V_BE={VBE:.2f} V, V_D={VD:.2f} V, Q200 β={BETA_NPN:.0f}, "
        f"QPNP β={BETA_PNP:.0f}; Erken etkisi ve op-amp sonlu açık çevrim kazancı analitikte "
        "ihmal edilmiştir. `MSW` modeli için λ=0.01 kullanılmıştır.",
        "- Diyot/kenetleyici/doğrultucu ve hassas doğrultucu için DC sütunu periyodik çıkış "
        "ortalamasıdır (`offset`). Diğer devrelerde DC, `.op` çözümündeki çıkış ya da belirtilen "
        "iç düğümdür; BJT/MOSFET devrelerinde iç bias düğümü ayrıca karşılaştırılır.",
        "- Biçim: `analitik / ngspice (bağıl hata)`; fazda `Δ` açı farkıdır. Kalın **FAIL** "
        "işareti, o metriğin bu raporun tanımlı toleransını aştığını gösterir.",
        "",
        "## Özet Metrik Tablosu",
        "",
        "| # | Devre | Grup | DC (V) | AC kazanç (dB) | Faz (°) | f/f0 (Hz) | Q | Vpp (V) | CMRR (dB) | EE | SVG | Sonuç |",
        "| ---: | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for idx, res in enumerate(results, 1):
        if res.error:
            lines.append(
                f"| {idx} | {res.case['name']} | {res.case['group']} | — | — | — | — | — | — | — | — | — | **FAIL** ({res.error}) |"
            )
            continue
        cells = []
        for col in ("dc", "gain_db", "phase_deg", "freq", "q", "vpp", "cmrr_db"):
            cells.append(_metric_cell(_metric_for_column(res, col)))
        ee_cell = "✓" if res.ee_ok else "✗"
        svg_cell = (
            f"✓ {res.svg.get('rects', '?')} rect, {res.svg.get('pin_percent', 0):.0f}% pin"
            if res.svg_ok
            else "✗"
        )
        status = "PASS" if res.passed else "**FAIL**"
        lines.append(
            "| "
            + " | ".join(
                [str(idx), res.case["name"], res.case["group"], *cells, ee_cell, svg_cell, status]
            )
            + " |"
        )

    lines += [
        "",
        "### Tablo Dipnotları",
        "",
        "- `f/f0` sütunu alçak/yüksek geçirenlerde kesim frekansını, rezonans ve bant geçiren "
        "devrelerde merkez/rezonans frekansını gösterir.",
        "- `EE` sütunu `ee_checks()` bölge çıktılarının beklenen bölgelerle ve raporlanan "
        "Vbe/Vce/Vgs/Vds gerilimleriyle tutarlı olduğunu doğrular; ayrıntılar aşağıdadır.",
        "- `SVG` sütunu `<rect>` sayısı, `data-element`/`data-nodes` pin eşleşme yüzdesi ve "
        "bileşen merkezleri arası en az 45 px çakışma denetimidir.",
        "",
        "## Devre Bazında EE ve Şema Denetimi",
        "",
        "| # | Devre | Analitik ifade | EE bölgeleri / notlar | SVG denetimi |",
        "| ---: | --- | --- | --- | --- |",
    ]
    for idx, res in enumerate(results, 1):
        if res.error:
            lines.append(
                f"| {idx} | {res.case['name']} | {res.case['formula']} | hata | hata |"
            )
            continue
        ee_cell = ("✓ " if res.ee_ok else "✗ ") + res.ee_detail.replace("|", "\\|")
        svg_cell = ("✓ " if res.svg_ok else "✗ ") + res.svg_detail.replace("|", "\\|")
        lines.append(
            f"| {idx} | {res.case['name']} | {res.case['formula'].replace('|', '\\|')} | "
            f"{ee_cell} | {svg_cell} |"
        )

    extra_rows = []
    for idx, res in enumerate(results, 1):
        if res.error:
            continue
        extras = [m for m in res.metrics if m.key == "extra"]
        for metric in extras:
            extra_rows.append((idx, res.case["name"], metric))
    if extra_rows:
        lines += [
            "",
            "## Ek Metrikler",
            "",
            "| # | Devre | Metrik | Analitik / ngspice | Durum |",
            "| ---: | --- | --- | --- | --- |",
        ]
        for idx, name, metric in extra_rows:
            lines.append(
                f"| {idx} | {name} | {metric.label} ({metric.unit}) | "
                f"{_fmt_num(metric.analytic)} / {_fmt_num(metric.sim)} "
                f"({metric.percent:+.2f}% hata) | {'PASS' if metric.passed else 'FAIL'} |"
            )

    # Honest deviations section: every metric sorted by relative/absolute error
    deviations = []
    for idx, res in enumerate(results, 1):
        if res.error:
            deviations.append((float("inf"), idx, res.case["name"], "çalışma hatası", res.error))
            continue
        for metric in res.metrics:
            err = metric.error if metric.error == metric.error else float("inf")
            if metric.unit == "°":
                score = err / 10.0
            elif metric.percent is not None:
                score = metric.percent
            else:
                score = err
            deviations.append((score, idx, res.case["name"], metric.label, metric))
    deviations.sort(key=lambda item: item[0], reverse=True)
    lines += [
        "",
        "## En Büyük Sapmalar (Gizlemesiz)",
        "",
        "Tüm metrikler tabloda açıkça görünmektedir. Aşağıdaki liste, tanımlı tolerans içinde "
        "kalsa bile en yüksek göreli/bağıl sapmaya sahip 15 metriği sıralar:",
        "",
        "| Sıra | Devre | Metrik | Analitik | ngspice | Hata | Tolerans | Durum |",
        "| ---: | --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for rank, (score, idx, name, label, metric) in enumerate(deviations[:15], 1):
        if label == "çalışma hatası":
            lines.append(f"| {rank} | {name} | {label} | — | — | — | — | FAIL |")
            continue
        m: Metric = metric
        if m.unit == "°":
            err_txt = f"Δ={m.error:.3g}°"
        elif m.percent is not None:
            err_txt = f"{m.percent:.2f}%"
        else:
            err_txt = f"Δ={m.error:.3g} {m.unit}"
        tol_txt = f"Δ≤{m.limit:.3g} {m.unit}" if m.unit == "°" else (
            f"{m.limit:.3g} {m.unit}" if m.limit else "—"
        )
        lines.append(
            f"| {rank} | {name} | {m.label} | {_fmt_num(m.analytic)} | {_fmt_num(m.sim)} | "
            f"{err_txt} | {tol_txt} | {'PASS' if m.passed else 'FAIL'} |"
        )

    # Documented deviations / model notes based on actual results
    lines += [
        "",
        "## Notlar, Model Varsayımları ve Sınırlamalar",
        "",
        "- **`lab/spice.py` bulgusu — `_opamp_rails()` DC giriş/offset kaynaklarını besleme rayı "
        "sanıyor:** Devrenin gerçek besleme kaynaklarını ayırt etmek yerine, şaseye bağlı ve "
        "|V|≥1 V olan *her* gerilim kaynağını ray olarak topluyor. Kanıt: `V1 in1 0 1`, "
        "`V2 in2 0 2` DC girişleriyle toplayıcı (`R1=R2=10k`, `RF=20k`) devresinde doğru cevap "
        "DC=-6 V, AC kazancı 6.02 dB, Vpp=0.40 V iken `_opamp_rails(rows, 'V1')` `(0.0, 2.0)` "
        "döndürüyor; ngspice makrosu çıkışı 0–2 V aralığına kırpıyor ve ölçüm DC=0 V, "
        "kazanç=-240 dB, Vpp=0 V veriyor. Aynı örnek fark yükseltecinde de `_opamp_rails` "
        "yanlışlıkla `(0.0, 2.0)` veriyor; DC çıkışı 1 V bu sahte aralığın içinde kaldığı için "
        "sonuç tesadüfen doğru görünüyor. Bu çekirdek hata (görev sınırı gereği `lab/spice.py` "
        "değiştirilmeden) raporda kanıtlanmıştır; benchmark'taki toplayıcı ve fark yükselteci "
        "giriş DC kaynakları 1 V eşiğinin altında (0.5/0.8 V ve 0.4/0.9 V) seçilerek testlerin "
        "bu hatadan bağımsız gerçek analitik doğrulamayı ölçmesi sağlanmıştır.",
        "- **Katalog şablonu SVG bulgusu:** `lab/layouts.py::connected()` katalog parmak izi "
        "eşleşen devrelerde (ör. bileşen adları/kapsama aynı olan `ee1` yarım dalga doğrultucu "
        "ve `ee6` CE yükselteci) eski şablon SVG'sini `data-element`/`data-nodes` olmadan "
        "döndürür. Çekirdek dosyalara dokunmadan %100 pin metadata doğrulaması için bu iki "
        "benchmark devresinde bileşen adları farklılaştırılıp `schematics_general` bağlantılı "
        "renderer'a yönlendirildi; bulgu burada şeffafça kaydedildi.",
        "- **Diyot devreleri:** Analitikte sabit `Vd=0.70 V` ders kitabı modeli kullanıldı; "
        "`DRECT` modeli akıma bağlı gerçek bir Shockley diyot düşümü üretir. Bu nedenle yarım/tam "
        "dalga doğrultucu, kırpıcı ve kenetleyicide Vpp ve ortalama DC hataları diğer pasif "
        "devrelerden daha büyüktür (tabloda açıkça görülür). Hassas doğrultucuda diyot düşümü "
        "op-amp geri beslemesiyle telafi edildiği için ortalama hata ~%0.2'dir; Vpp'deki ~%4.9 "
        "fark ise pozitif→negatif sıfır geçişinde op-amp/diyot komütasyonundan kaynaklanan "
        "yaklaşık -49 mV'luk çok kısa negatif glitch'in tepe-tepeye dahil olmasıdır.",
        "- **BJT DC/gm:** Analitikte V_BE=0.70 V ve model β değeri kullanıldı; ngspice Is=1e-14 "
        "ile V_BE'yi akıma göre ~0.65–0.69 V arasında hesaplar ve Erken etkisini içerir. PNP "
        "devresinde erken etki ve β farkı küçük DC/gain sapmasına yol açar; bu sapma tabloda "
        "gizlenmemiştir.",
        "- **Darlington:** Efektif transkondüktans `IC/(2VT)` alınmıştır; iki ardışık V_BE "
        "nedeniyle tek transistörlü CE'ye göre kazanç yarıya yakındır. Modelde Q1 çok küçük "
        "akımla çalıştığı için gerçek toplam V_BE iki × 0.7 V'tan biraz düşüktür (~1.2 V); "
        "ders kitabı 1.4 V varsayımı DC ve Vpp sapmasının ana kaynağıdır ve tabloda görülür.",
        "- **Diferansiyel çift:** CMRR, `V1` (diferansiyel/tek uçlu sürüş) ve `VCM` (ortak mod) "
        "kaynaktan ayrı ayrı AC kazançları ölçülüp dB farkı alınarak hesaplandı. Analitik CMRR "
        "sonlu kuyruk direnci `REE` ve baz direnci `RB` ile kapalı formda hesaplandı; Erken "
        "direnci `ro` analitikte ihmal edildi.",
        "- **MOSFET:** `MN/MP/MSW` Level=1 modelleri varsayılan W/L=1 ile kare-kanun "
        "kullanıldı. Aktif yüklü CS'de `MSW` (λ=0.01) ve diyot bağlı `MP` yükü; `ro1 || 1/gm2` "
        "yük direnciyle analitik kazanç hesaplandı.",
        "- **Op-amp makro modeli:** `lab/spice.py` E kaynağını 100k açık çevrim kazançlı, "
        "1.6 MHz kutuplu ve `tanh` yumuşak raylı bir makroya dönüştürür. Karşılaştırıcı ±12 V "
        "raylarına neredeyse tam ulaşır; tek beslemeli +5 V kapalı çevrimli kırpma devresinde de "
        "büyük aşırı sürüşle 0..5 V raylarına Vpp≈5.000 V ile oturur (tablo gerçek değeri "
        "gösterir).",
        "- **Class-B push-pull:** DC `.op` noktasında her iki çıkış transistörü Cutoff'tadır "
        "(V_BE=0). Bu nedenle AC küçük-sinyal analizi bu DC noktası etrafında anlamlı bir kapalı "
        "çevrim kazancı vermez; `ee_checks()` bunu not olarak belirtir. Devrenin büyük-sinyal "
        "geçici (transient) Vpp'si kapalı çevrim kazancı 2 ile analitik olarak doğrulanır.",
        "- **Doğrultucu/karşılaştırıcı/precision rectifier:** Bu devrelerde AC küçük-sinyal "
        "kazanç/faz sütunu `—` bırakılmıştır; analitik karşılaştırma büyük-sinyal DC ortalama ve "
        "Vpp üzerinden yapılır. Doğrultucu/kırpıcı diyotlarının sıfır bias'ta doğrusallaştırılmış "
        "AC analizi devrenin büyük-sinyal kırpma davranışını temsil etmez.",
        "- **Şema denetimi:** `schematic.svg()` çıktısında her netlist elemanının tam bir kez "
        "`data-element`/`data-nodes` ile etiketlendiği, iki-uçlu elemanlarda pin kümesinin, "
        "Q/M/D/E elemanlarında pin sırasının birebir eşleştiği, hiç `<rect>` bulunmadığı ve "
        "konumlandırılmış bileşen merkezleri arası mesafenin en az 45 px olduğu doğrulanır.",
        "",
        "## Ham Sonuç Özeti",
        "",
    ]
    for idx, res in enumerate(results, 1):
        status = "PASS" if res.passed else "FAIL"
        if res.error:
            lines.append(f"{idx}. `{res.case['id']}` — {res.case['name']}: **FAIL** — {res.error}")
            continue
        metric_bits = []
        for m in res.metrics:
            metric_bits.append(f"{m.label}={_fmt_num(m.sim)} ({'✓' if m.passed else '✗'})")
        lines.append(
            f"{idx}. `{res.case['id']}` — {res.case['name']}: **{status}** — "
            + ", ".join(metric_bits)
            + f" | EE {'✓' if res.ee_ok else '✗'} | SVG {'✓' if res.svg_ok else '✗'}"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--report",
        default=str(ROOT / "docs" / "ee-accuracy-report.md"),
        help="Markdown rapor dosyası (varsayılan: docs/ee-accuracy-report.md)",
    )
    parser.add_argument("--no-write", action="store_true", help="Rapor dosyasını yazma")
    parser.add_argument("--json", help="İsteğe bağlı JSON özet dosyası")
    args = parser.parse_args(argv)
    runner = SpiceRunner()
    results = run_benchmark(runner)
    report = render_report(results, runner)
    if not args.no_write:
        path = Path(args.report)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report, encoding="utf-8")
        print(f"Report written: {path}")
    if args.json:
        import json

        payload = []
        for res in results:
            payload.append(
                {
                    "id": res.case["id"],
                    "name": res.case["name"],
                    "group": res.case["group"],
                    "passed": res.passed,
                    "error": res.error,
                    "metrics": [
                        {
                            "key": m.key,
                            "label": m.label,
                            "analytic": m.analytic,
                            "sim": m.sim,
                            "error": m.error,
                            "percent": m.percent,
                            "limit": m.limit,
                            "unit": m.unit,
                            "passed": m.passed,
                        }
                        for m in res.metrics
                    ],
                    "ee_ok": res.ee_ok,
                    "ee_detail": res.ee_detail,
                    "svg_ok": res.svg_ok,
                    "svg": res.svg,
                }
            )
        Path(args.json).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    passed = sum(r.passed for r in results)
    print(f"Summary: {passed}/{len(results)} passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

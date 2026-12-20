"""A deliberately small SPICE language. Never pass user directives to a simulator."""

import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

HOME = Path.home() / "AppData/Local/ScopeSense"
MODELS = {
    "D1N4148": "D(Is=4.352n N=1.906 Rs=.6458 Cjo=7.048p Tt=3.48n)",
    "DRECT": "D(Is=14n N=1.85 Rs=.05 Cjo=25p Tt=2u)",
    "Q200": "NPN(Is=1e-14 Bf=200 Vaf=100 Cje=12p Cjc=4p Tf=.45n Tr=50n)",
    "Q300": "NPN(Is=1e-14 Bf=300 Vaf=100 Cje=12p Cjc=4p Tf=.45n)",
    "MEE": "NMOS(Level=1 Vto=2 Kp=.002)",
    "MSW": "NMOS(Level=1 Vto=1.8 Kp=.08 Lambda=.01)",
    "DGEN": "D(Is=1e-14 N=1)",
    "QNPN": "NPN(Is=1e-14 Bf=180 Vaf=80)",
    "QPNP": "PNP(Is=1e-14 Bf=120 Vaf=60)",
    "MN": "NMOS(Level=1 Vto=1.4 Kp=0.01)",
    "MP": "PMOS(Level=1 Vto=-1.4 Kp=0.01)",
}
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,3})?(?:meg|[fpnumkgt])?"
FACTORS = {
    "": 1,
    "f": 1e-15,
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    "meg": 1e6,
    "g": 1e9,
    "t": 1e12,
}
UNITS = {
    "dc": "V",
    "vpp": "V",
    "rms": "V",
    "offset": "V",
    "frequency": "Hz",
    "gain": "dB",
    "phase": "°",
}


def scalar(v):
    v = str(v).lower().replace("µ", "u").replace("μ", "u")
    if not re.fullmatch(NUMBER, v) or len(v) > 26:
        raise ValueError(f"Invalid SPICE value: {v[:28]}")
    suffix = re.search(r"[a-z]+$", v)
    factor = suffix.group() if suffix else ""
    n = float(v.removesuffix(factor)) * FACTORS[factor]
    if not math.isfinite(n) or abs(n) > 1e12:
        raise ValueError("Value out of range.")
    return n


def bounded(v, lo, hi):
    x = float(v)
    if not lo <= x <= hi:
        raise ValueError(f"Expected a number between {lo:g} and {hi:g}.")
    return x


def parse(net, *, allow_missing=False):
    rows = []
    names = set()
    for line in net.splitlines():
        if not line.strip() or line.lstrip().startswith("*"):
            continue
        p = line.replace("µ", "u").replace("μ", "u").split()
        name = p[0].upper()
        if not re.fullmatch("[RCLVIDQME][A-Z0-9_]{1,18}", name) or name in names:
            raise ValueError(
                f"Unsupported or duplicate component: {name[:20]}. Enter components only."
            )
        k = name[0]
        count = {"Q": 3, "M": 4, "E": 4}.get(k, 2)
        nodes = [n.lower() for n in p[1 : 1 + count]]
        if len(p) != count + 2 or any(not re.fullmatch(r"[a-z0-9_]{1,20}", n) for n in nodes):
            raise ValueError(f"Use {name}, {count} node names, then one value or model.")
        val = p[-1]
        if k in "DQM":
            val = val.upper()
            if val not in MODELS or not val.startswith(k):
                raise ValueError("Use a supported model: " + ", ".join(MODELS))
        elif not (allow_missing and val == "?"):
            n = scalar(val)
            if (k == "R" and n < 0) or (k in "LC" and n <= 0):
                raise ValueError(
                    "Use nonnegative resistances and positive capacitance and inductance."
                )
        names.add(name)
        rows.append((name, nodes, val))
    if len(rows) > 45 or not rows or "0" not in {n for _, nodes, _ in rows for n in nodes}:
        raise ValueError("Use 1–45 components, including ground node 0.")
    return rows


def open_capacitors(rows):
    """Identify isolated capacitor terminals with no DC reference."""
    from collections import Counter

    counts = Counter(n for _, pins, _ in rows for n in pins)
    return {
        name
        for name, pins, _ in rows
        if name.startswith("C") and any(n != "0" and counts[n] == 1 for n in pins)
    }


def circuit(net, cfg):
    rows = parse(net)
    src = str(cfg.get("source", "V1")).upper()
    out = str(cfg.get("output", "out")).lower()
    f = bounded(cfg.get("frequency", 1000), 0.1, 1e8)
    a = bounded(cfg.get("amplitude", 1), 0, 1e4)
    if out == "0" or out not in {n for _, nodes, _ in rows for n in nodes}:
        raise ValueError("Choose an existing output node other than ground.")
    waveform = cfg.get("waveform", "sine")
    if waveform not in ("sine", "triangle", "square"):
        raise ValueError("Choose sine, triangle or square.")
    lines = []
    found = False
    names = {part[0] for part in rows}
    floating = open_capacitors(rows)
    for name, nodes, val in rows:
        if name in floating:
            if out in nodes and sum(out in pins for _, pins, _ in rows) == 1:
                raise ValueError("Choose a connected output. This capacitor terminal is floating.")
            # A one-pin capacitor terminal has no DC equation. Reference it to
            # the other plate through 1 TΩ without creating a path to ground.
            ref = "RREF" + name
            while ref in names:
                ref += "X"
            names.add(ref)
            lines.append(" ".join([ref, *nodes, "1e12"]))
        # Both engines support ideal 0 V sources. Keep pin names for traces,
        # while retaining the original resistor in the editable schematic.
        if name.startswith("R") and scalar(val) == 0:
            if nodes[0] == nodes[1]:
                continue
            short = "VZ" + name
            while short in names:
                short += "Z"
            names.add(short)
            lines.append(" ".join([short, *nodes, "0"]))
            continue
        if name == src and name.startswith("V"):
            if waveform == "sine":
                val = f"DC {val} AC 1 SIN({val} {a:.10g} {f:.10g})"
            else:
                edge = (0.49999 if waveform == "triangle" else 0.001) / f
                center = scalar(val)
                val = f"DC {val} AC 1 PULSE({center - a:.11g} {center + a:.11g} 0 {edge:.11g} {edge:.11g} {0.5 / f - edge:.11g} {1 / f:.11g})"
            found = True
        lines.append(" ".join([name, *nodes, val]))
    if not found:
        raise ValueError("Select a voltage source in the netlist.")
    lines.extend(
        f".model {key} {MODELS[key]}" for key in sorted({v for _, _, v in rows if v in MODELS})
    )
    return "\n".join(lines), out, f, a


def deck(net, cfg, lt=False):
    lines, out, f, a = circuit(net, cfg)
    if lt:
        lines = re.sub(r"DC \S+ AC 1 SIN\(([^)]+)\)", r"SINE(\1) AC 1", lines)
        lines = re.sub(r"DC (\S+) AC 1 (PULSE\([^)]+\))", r"\2 AC 1", lines)
        lines += "\n.options plotwinsize=0"
        return f"ScopeSense\n{lines}\n.tran 0 {12 / f:.12g} 0 {1 / (f * 256):.12g}\n.end\n"
    nodes, drive = probes(net, cfg)
    return f"""ScopeSense
{lines}
.control
set wr_singlescale
op
wrdata op.tsv {" ".join("v(" + n + ")" for n in nodes)}
ac dec 30 {f / 1000:.12g} {1000 * f:.12g}
wrdata ac.tsv real(v({out})) imag(v({out}))
tran {1 / (f * 256):.12g} {12 / f:.12g} {8 / f:.12g}
wrdata tran.tsv v({out}) {drive}
quit
.endc
.end
"""


def probes(net, cfg):
    rows = parse(net)
    nodes = sorted({n for _, pins, _ in rows for n in pins} - {"0"})
    plus, minus = next(p for name, p, v in rows if name == str(cfg.get("source", "V1")).upper())
    drive = (
        f"v({plus})" if minus == "0" else f"-v({minus})" if plus == "0" else f"v({plus})-v({minus})"
    )
    return nodes, drive


def band_edges(freq, gain):
    peak = int(np.argmax(gain))
    threshold = gain[peak] - 3.01029995664

    def crossing(index, step):
        while 0 <= index + step < len(freq):
            other = index + step
            if gain[other] < threshold:
                frac = (threshold - gain[index]) / (gain[other] - gain[index])
                return float(freq[index] * (freq[other] / freq[index]) ** frac)
            index = other
        return None

    return {
        "peak_db": float(gain[peak]),
        "low_hz": crossing(peak, -1),
        "high_hz": crossing(peak, 1),
    }


class SpiceRunner:
    def __init__(self):
        self.exe = os.getenv("NGSPICE") or shutil.which("ngspice") or str(HOME / "ngspice_fftw.exe")

    def run(self, net, cfg):
        _, out, f, a = circuit(net, cfg)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "lab.cir").write_text(deck(net, cfg), encoding="ascii")
            try:
                res = subprocess.run(
                    [self.exe, "-n", "-b", "-o", "batch.log", "lab.cir"],
                    cwd=td,
                    timeout=12,
                    capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if res.returncode:
                    raise ValueError()
                nodes, _ = probes(net, cfg)
                nodevals = np.loadtxt(root / "op.tsv", ndmin=2)[0, 1:]
                bias = dict(zip(nodes, map(float, nodevals), strict=True))
                dc = bias[out]
                freq, re_, im = np.loadtxt(root / "ac.tsv", ndmin=2).T
                t, y, vin = np.loadtxt(root / "tran.tsv", ndmin=2).T
                if (
                    len(t) < 128
                    or np.max(np.abs(y)) > 1e12
                    or np.max(np.abs(vin)) > 1e12
                    or (t[-1] - t[0]) * f < 3.9
                    or len(freq) < 90
                    or not all(np.isfinite(v).all() for v in (t, y, vin, freq, re_, im, nodevals))
                ):
                    raise ValueError()
            except (OSError, ValueError, subprocess.TimeoutExpired, IndexError) as ex:
                raise ValueError(
                    "ngspice could not solve this circuit. Check the installation, floating nodes and source connections."
                ) from ex
        h = re_ + 1j * im
        gain = 20 * np.log10(np.maximum(abs(h), 1e-12))
        phase = np.angle(h, deg=True)
        i = int(np.argmin(abs(freq - f)))
        x = np.arange(1024) / (256 * f)
        wave = np.interp(8 / f + x, t, y)
        # The output of a full-wave rectifier repeats twice per drive period.
        centered = wave - wave.mean()
        double = np.ptp(wave) > 1e-5 and np.linalg.norm(
            centered[:896] - centered[128:]
        ) < 0.02 * np.linalg.norm(centered)
        return {
            "signal_hz": f * (2 if double else 1),
            "dc": dc,
            "nodes": bias,
            "band": band_edges(freq, gain) if max(gain) > -160 else None,
            "drive": np.column_stack([x, np.interp(8 / f + x, t, vin)]).tolist(),
            "waveform": cfg.get("waveform", "sine"),
            "vpp": float(np.ptp(wave)),
            "offset": float(wave.mean()),
            "rms": float(np.sqrt(np.mean(wave**2))),
            "gain": float(gain[i]),
            "phase": float(phase[i]),
            "frequency": f,
            "output": out,
            "amplitude": a,
            "wave": np.column_stack([x, wave]).tolist(),
            "ac": np.column_stack([freq, gain, phase]).round(9).tolist(),
        }


def sweep(net, cfg, data):
    rows = parse(net)
    name = str(data["name"]).upper()
    mode = data.get("mode", "component")
    choices = data.get("values")
    if mode == "common":
        if {"VCM", "V1"} - {n for n, p, v in rows}:
            raise ValueError("This circuit has no common-mode source.")
        diff = SpiceRunner().run(net, {**cfg, "source": "V1"})
        common = SpiceRunner().run(net, {**cfg, "source": "VCM"})
        return {
            "diff": diff["gain"],
            "common": common["gain"],
            "cmrr": diff["gain"] - common["gain"],
            "ac": common["ac"],
        }
    if not isinstance(choices, list) or not 1 <= len(choices) <= 7:
        raise ValueError("Choose one to seven sweep values.")
    if name not in {n for n, p, v in rows if n[0] in "RCLVI"}:
        raise ValueError("Choose an independent source or passive component.")
    results = []
    for val in choices:
        r = change(net, name, str(val), cfg)
        results.append(
            {
                "value": str(val),
                **{k: r[k] for k in ("dc", "vpp", "gain", "phase", "band")},
                "ac": r["ac"],
                "wave": r["wave"],
            }
        )
    return results


def change(net, name, value, cfg):
    name = name.upper()
    rows = parse(net)
    scalar(value)
    if name not in {k for k, _, _ in rows}:
        raise ValueError("Component not found.")
    new = "\n".join(" ".join([k, *n, value if name == k else v]) for k, n, v in rows)
    return SpiceRunner().run(new, cfg)


AT_FREQUENCY = ("gain", "phase", "vpp", "rms")


def expected(sim, metric, frequency=None):
    """Simulated target for a reading or question.

    Without a frequency the value comes from the drive frequency. With a frequency, gain and
    phase are interpolated on a log-frequency axis from the stored AC sweep. Vpp and RMS at
    another frequency assume a sine drive and a linear circuit: amplitude times the AC gain.
    """
    if frequency in (None, ""):
        return float(sim[metric])
    if metric not in AT_FREQUENCY:
        raise ValueError(f"A frequency can only be set for {', '.join(AT_FREQUENCY)}.")
    f = float(frequency)
    ac = np.asarray(sim["ac"], dtype=float)
    lo, hi = ac[0, 0], ac[-1, 0]
    if not lo <= f <= hi:
        raise ValueError(
            f"{f:g} Hz is outside the simulated sweep ({lo:.3g}–{hi:.3g} Hz). "
            "Move the source frequency closer to the measured band."
        )
    x = np.log10(ac[:, 0])
    gain = float(np.interp(math.log10(f), x, ac[:, 1]))
    if metric == "gain":
        return gain
    if metric == "phase":
        unwrapped = np.degrees(np.unwrap(np.radians(ac[:, 2])))
        return float((np.interp(math.log10(f), x, unwrapped) + 180) % 360 - 180)
    if sim.get("waveform", "sine") != "sine":
        raise ValueError("Vpp and RMS at another frequency need a sine drive.")
    peak = float(sim["amplitude"]) * 10 ** (gain / 20)
    return 2 * peak if metric == "vpp" else peak / math.sqrt(2)


def compare(v, target, tolerance, absolute=0, *, phase=False):
    delta = abs((v - target + 180) % 360 - 180) if phase else abs(v - target)
    limit = max(abs(target) * tolerance / 100, absolute)
    if abs(target) < 1e-9:
        limit = max(limit, 1e-6)
    return {
        "value": v,
        "expected": target,
        "error": 100 * delta / abs(target) if abs(target) >= 1e-9 else None,
        "limit": limit,
        "status": "inside"
        if delta <= limit + 1e-12
        else "borderline"
        if delta <= 1.5 * limit + 1e-12
        else "outside",
    }


def quantity(value, unit):
    s = str(value).strip().replace(",", ".").replace("μ", "u").replace("µ", "u").replace(" ", "")
    aliases = {
        "°": ["deg", "°"],
        "Ω": ["ohms", "ohm", "Ω"],
        "V": ["Vpp", "Vrms", "V"],
        "Hz": ["Hz"],
        "dB": ["dB"],
        "s": ["s"],
        "A": ["A"],
        "F": ["F"],
        "": [],
    }
    for suffix in aliases.get(unit, [unit]):
        if suffix and s.lower().endswith(suffix.lower()):
            s = s[: -len(suffix)]
            break
    if unit in ("dB", "°") and re.search("[a-zA-Z]$", s):
        raise ValueError(f"Enter a value in {unit}.")
    return scalar(s[:-1] + "meg" if s.endswith("M") else s)

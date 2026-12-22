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
    # A 4.7 V zener for the regulator lab. Soft knee, 8 ohms once it conducts.
    "DZ4V7": "D(Is=1e-14 N=1 Rs=8 Bv=4.66 Ibv=5m Nbv=4)",
}
# Equivalent standard JEDEC/industry parts mapped transparently to calibrated built-in models.
# Specialty diodes (Zener, Schottky, LED) are deliberately NOT aliased to plain silicon diodes.
MODEL_ALIASES = {
    # Small-signal silicon switching diodes
    "1N914": "D1N4148",
    "D1N914": "D1N4148",
    "1N914A": "D1N4148",
    "1N914B": "D1N4148",
    "1N4148": "D1N4148",
    "1N4151": "D1N4148",
    "BAW62": "D1N4148",
    "DIODE": "DGEN",
    # General-purpose silicon rectifier diodes
    "1N4001": "DRECT",
    "1N4002": "DRECT",
    "1N4003": "DRECT",
    "1N4004": "DRECT",
    "1N4005": "DRECT",
    "1N4006": "DRECT",
    "1N4007": "DRECT",
    "D1N4001": "DRECT",
    "D1N4002": "DRECT",
    "D1N4003": "DRECT",
    "D1N4004": "DRECT",
    "D1N4005": "DRECT",
    "D1N4006": "DRECT",
    "D1N4007": "DRECT",
    "1N5400": "DRECT",
    "1N5401": "DRECT",
    "1N5404": "DRECT",
    "1N5408": "DRECT",
    # General-purpose NPN BJTs
    "NPN": "QNPN",
    "2N3904": "QNPN",
    "Q2N3904": "QNPN",
    "2N2222": "QNPN",
    "2N2222A": "QNPN",
    "PN2222": "QNPN",
    "PN2222A": "QNPN",
    "Q2N2222": "QNPN",
    "2N4401": "QNPN",
    "BC547": "QNPN",
    "BC547B": "QNPN",
    "BC548": "QNPN",
    "BC549": "QNPN",
    "BC107": "QNPN",
    "BC108": "QNPN",
    "BC109": "QNPN",
    "BC337": "QNPN",
    "LM394": "QNPN",
    "CA3046": "QNPN",
    # General-purpose PNP BJTs
    "PNP": "QPNP",
    "2N3906": "QPNP",
    "Q2N3906": "QPNP",
    "2N2907": "QPNP",
    "2N2907A": "QPNP",
    "PN2907": "QPNP",
    "2N4403": "QPNP",
    "BC557": "QPNP",
    "BC558": "QPNP",
    "BC559": "QPNP",
    "BC327": "QPNP",
    # General-purpose NMOS / PMOS
    "NMOS": "MN",
    "2N7000": "MN",
    "2N7002": "MN",
    "BS170": "MN",
    "VN10": "MN",
    "IRF510": "MN",
    "IRF520": "MN",
    "IRF530": "MN",
    "IRF540": "MN",
    "CD4007N": "MN",
    "PMOS": "MP",
    "BS250": "MP",
    "VP10": "MP",
    "IRF9510": "MP",
    "IRF9520": "MP",
    "IRF9530": "MP",
    "IRF9540": "MP",
    "CD4007P": "MP",
}


def resolve_model(kind, token):
    """Resolve an exact built-in model or standard JEDEC alias for component kind D/Q/M."""
    key = str(token or "").strip().upper()
    resolved = MODEL_ALIASES.get(key, key)
    if resolved in MODELS and resolved.startswith(kind):
        return resolved
    return None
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


def parse(net, *, allow_missing=False, require_ground=True):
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
            resolved = resolve_model(k, val)
            if not resolved:
                raise ValueError("Use a supported model: " + ", ".join(MODELS))
            val = resolved
        elif not (allow_missing and val == "?"):
            n = scalar(val)
            if (k == "R" and n < 0) or (k in "LC" and n <= 0):
                raise ValueError(
                    "Use nonnegative resistances and positive capacitance and inductance."
                )
        names.add(name)
        rows.append((name, nodes, val))
    if len(rows) > 45 or not rows or (require_ground and "0" not in {n for _, nodes, _ in rows for n in nodes}):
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


def _opamp_rails(rows, src=""):
    """Infer physical op-amp supply rails (rail_lo, rail_hi) from DC voltage sources in the netlist."""
    src_u = str(src or "").upper()
    rails = []
    fallback = []
    for name, pins, val in rows:
        if name.startswith("V") and "0" in pins:
            try:
                rv = scalar(val) * (1 if pins[1] == "0" else -1)
            except ValueError:
                continue
            if abs(rv) >= 1.0:
                if name == src_u:
                    fallback.append(rv)
                else:
                    rails.append(rv)
    vals = rails or fallback
    rail_hi = max([x for x in vals if x > 0], default=15.0)
    rail_lo = min(
        [x for x in vals if x < 0],
        default=(0.0 if vals and min(vals) > 0 else -15.0),
    )
    if rail_hi <= rail_lo + 0.5:
        return -15.0, 15.0
    return rail_lo, rail_hi


def circuit(net, cfg, *, clamp_opamp=True):
    from .electrical import check_rows

    rows = parse(net)
    errors, _ = check_rows(rows, scalar)
    if errors:
        raise ValueError(" ".join(errors))
    src = str(cfg.get("source", "V1")).upper()
    out = str(cfg.get("output", "out")).lower()
    f = bounded(cfg.get("frequency", 1000), 0.1, 1e8)
    a = bounded(cfg.get("amplitude", 1), 0, 1e4)
    if out == "0" or out not in {n for _, nodes, _ in rows for n in nodes}:
        raise ValueError("Choose an existing output node other than ground.")
    waveform = cfg.get("waveform", "sine")
    if waveform not in ("sine", "triangle", "square"):
        raise ValueError("Choose sine, triangle or square.")
    rail_lo, rail_hi = _opamp_rails(rows, src)
    vmid = (rail_hi + rail_lo) / 2.0
    vhalf = (rail_hi - rail_lo) / 2.0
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
        if (
            clamp_opamp
            and name.startswith("E")
            and nodes[1] == "0"
            and scalar(val) >= 100
            and not (name == "EGAIN" and "EBUF" in names)
        ):
            # Physical rail-clamped op-amp macro: linear high-gain stage -> 1.6 MHz
            # stabilizing pole -> smooth C-infinity tanh rail limiter. Keeps .op/.ac/.tran
            # bounded on open-loop swings. This is a teaching approximation,
            # not a device-specific model of recovery, slew rate or drive current.
            g = scalar(val)
            tag = name.lower()
            n_int = f"opint_{tag}"
            n_flt = f"opflt_{tag}"
            ename = "EOP" + name
            rname = "ROP" + name
            cname = "COP" + name
            bname = "BOP" + name
            generated = []
            for cand in (ename, rname, cname, bname):
                while cand in names:
                    cand += "X"
                names.add(cand)
                generated.append(cand)
            ename, rname, cname, bname = generated
            lines.append(f"{ename} {n_int} 0 {nodes[2]} {nodes[3]} {g:.10g}")
            lines.append(f"{rname} {n_int} {n_flt} 1k")
            lines.append(f"{cname} {n_flt} 0 100p")
            lines.append(
                f"{bname} {nodes[0]} 0 V = {vmid:.10g} + {vhalf:.10g}*tanh(v({n_flt})/{vhalf:.10g})"
            )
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


def deck(net, cfg, lt=False, *, cycles=12, relaxed=False, every=False):
    lines, out, f, a = circuit(net, cfg, clamp_opamp=not lt)
    if lt:
        lines = re.sub(r"DC \S+ AC 1 SIN\(([^)]+)\)", r"SINE(\1) AC 1", lines)
        lines = re.sub(r"DC (\S+) AC 1 (PULSE\([^)]+\))", r"\2 AC 1", lines)
        lines += "\n.options plotwinsize=0"
        return f"ScopeSense\n{lines}\n.tran 0 {cycles / f:.12g} 0 {1 / (f * 256):.12g}\n.end\n"
    nodes, drive = probes(net, cfg)
    start = max(0, cycles - 4)
    more = "".join(f" v({n})" for n in nodes) if every else ""
    opts = (
        "\n.options gmin=1e-10 rshunt=1e12 reltol=3e-3 method=gear gminsteps=20 srcsteps=20"
        if relaxed
        else ""
    )
    return f"""ScopeSense
{lines}{opts}
.control
set wr_singlescale
op
wrdata op.tsv {" ".join("v(" + n + ")" for n in nodes)}
ac dec 30 {f / 1000:.12g} {1000 * f:.12g}
wrdata ac.tsv real(v({out})) imag(v({out}))
tran {1 / (f * 256):.12g} {cycles / f:.12g} {start / f:.12g}
wrdata tran.tsv v({out}) {drive}{more}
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


def ee_checks(rows, bias, sim):
    """Evaluate DC operating regions and AC vs transient consistency from EE principles."""
    v = {"0": 0.0, **bias}
    devices = []
    notes = []
    for name, pins, val in rows:
        if name.startswith("Q"):
            c, b, e = pins
            pnp = val == "QPNP"
            vbe = (v[e] - v[b]) if pnp else (v[b] - v[e])
            vce = (v[e] - v[c]) if pnp else (v[c] - v[e])
            if vbe < 0.45:
                region = "Cutoff"
                notes.append(
                    f"{name} ({val}) is in cutoff at DC bias (V{'eb' if pnp else 'be'}={vbe:.2f} V). "
                    "Small-signal AC gain near bias will be near zero even if a large input causes transient swing."
                )
            elif vce < -0.1:
                region = "Reverse-active"
                notes.append(
                    f"{name} ({val}) has inverted collector-emitter bias (V{'ec' if pnp else 'ce'}={vce:.2f} V). "
                    "Verify C-B-E pin order and NPN/PNP polarity."
                )
            elif vce < 0.35:
                region = "Saturation"
                c_deg = sum(c in p for _, p, _ in rows)
                if c_deg == 1 and c != "0":
                    notes.append(
                        f"{name} ({val}) has an unloaded open collector ('{c}'), so "
                        f"V{'ec' if pnp else 'ce'} collapses to {vce:.2f} V until connected to a load stage."
                    )
                else:
                    notes.append(
                        f"{name} ({val}) is saturated at DC bias (V{'ec' if pnp else 'ce'}={vce:.2f} V). "
                        "Check collector/emitter bias resistors and supply voltage."
                    )
            else:
                region = "Active"
            devices.append(
                {
                    "name": name,
                    "model": val,
                    "region": region,
                    "vbe": round(vbe, 4),
                    "vce": round(vce, 4),
                }
            )
        elif name.startswith("M"):
            d, g, s, _ = pins
            pmos = val == "MP"
            vto_m = re.search(r"Vto=([+-]?[\d.]+)", MODELS.get(val, ""))
            vth = abs(float(vto_m[1])) if vto_m else 1.4
            vgs = (v[s] - v[g]) if pmos else (v[g] - v[s])
            vds = (v[s] - v[d]) if pmos else (v[d] - v[s])
            if vgs < vth:
                region = "Cutoff"
                notes.append(
                    f"{name} ({val}) is in cutoff at DC bias (V{'sg' if pmos else 'gs'}={vgs:.2f} V < Vth={vth:.2f} V)."
                )
            elif vds < -0.05:
                region = "Reverse"
                notes.append(
                    f"{name} ({val}) has reversed drain-source polarity (V{'sd' if pmos else 'ds'}={vds:.2f} V)."
                )
            elif vds < max(0.0, vgs - vth):
                region = "Triode"
            else:
                region = "Saturation"
            devices.append(
                {
                    "name": name,
                    "model": val,
                    "region": region,
                    "vgs": round(vgs, 4),
                    "vds": round(vds, 4),
                }
            )

    a = sim.get("amplitude", 0) or 0
    vpp = sim.get("vpp", 0) or 0
    gain = sim.get("gain", -240)
    if a > 0 and sim.get("waveform", "sine") == "sine":
        linear_vpp = 2 * a * (10 ** (gain / 20))
        if gain < -40 and vpp > 0.1 * a:
            notes.append(
                "Small-signal AC gain at the DC bias point is near zero, while transient Vpp is large. "
                "Interpret AC small-signal gain and nonlinear transient swing separately."
            )
        elif linear_vpp > 0.05 and vpp < 0.72 * linear_vpp and not any(
            r[0].startswith("D") for r in rows
        ):
            notes.append(
                f"Transient swing ({vpp:.3g} Vpp) is noticeably lower than small-signal linear prediction "
                f"({linear_vpp:.3g} Vpp), indicating clipping or compression."
            )

    if any(r[0].startswith("E") for r in rows):
        rail_lo, rail_hi = _opamp_rails(rows)
        out_dc = float(sim.get("dc", 0))
        out_hi = out_dc + vpp / 2
        out_lo = out_dc - vpp / 2
        if out_hi >= rail_hi - 0.25 or out_lo <= rail_lo + 0.25:
            notes.append(
                f"Op-amp output reaches {out_lo:.3g} V to {out_hi:.3g} V and clips/saturates at its "
                f"{rail_lo:g} V / +{rail_hi:g} V supply rails."
            )

    return {"devices": devices, "notes": notes}


def _floating_nodes(rows):
    """Find non-ground nodes connected to only one non-supply, non-open-capacitor pin."""
    from collections import Counter

    counts = Counter(n for _, pins, _ in rows for n in pins)
    open_caps = open_capacitors(rows)
    has_e = any(name.startswith("E") for name, _, _ in rows)
    floating = []
    for name, pins, _ in rows:
        if name in open_caps:
            continue
        if has_e and name.startswith("V") and "0" in pins:
            # Standalone ideal-opamp supply rail metadata (Vcc/Vee) is intentionally one-ended.
            continue
        for n in pins:
            if n != "0" and counts[n] == 1:
                floating.append((n, name))
    return floating


def _ngspice_hint(log_path):
    """Extract a concise actionable ngspice failure line when a simulation fails."""
    if not log_path.is_file():
        return ""
    try:
        text = log_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    for pattern in (
        r"(?im)^.*singular matrix.*$",
        r"(?im)^.*check node\s+\S+.*$",
        r"(?im)^.*timestep too small.*$",
        r"(?im)^.*no convergence.*$",
        r"(?im)^Error:.*$",
    ):
        m = re.search(pattern, text)
        if m:
            return " ".join(m.group(0).split())[:140]
    return ""


class SpiceRunner:
    """`every` also returns the wave of each node, for a drawing that shows the whole circuit alive."""

    def __init__(self, every=False):
        self.every, self.everywhere = every, None
        self.exe = os.getenv("NGSPICE") or shutil.which("ngspice") or str(HOME / "ngspice_fftw.exe")

    def _run_once(self, net, cfg, cycles, *, relaxed=False):
        _, out, f, a = circuit(net, cfg)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "lab.cir").write_text(
                deck(net, cfg, cycles=cycles, relaxed=relaxed, every=self.every), encoding="ascii"
            )
            log_path = root / "batch.log"
            try:
                res = subprocess.run(
                    [self.exe, "-n", "-b", "-o", "batch.log", "lab.cir"],
                    cwd=td,
                    timeout=14,
                    capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if res.returncode:
                    raise ValueError(_ngspice_hint(log_path))
                nodes, _ = probes(net, cfg)
                nodevals = np.loadtxt(root / "op.tsv", ndmin=2)[0, 1:]
                bias = dict(zip(nodes, map(float, nodevals), strict=True))
                freq, re_, im = np.loadtxt(root / "ac.tsv", ndmin=2).T
                t, y, vin, *rest = np.loadtxt(root / "tran.tsv", ndmin=2).T
                self.everywhere = (t, dict(zip(nodes, rest, strict=False)))
                if (
                    len(t) < 128
                    or np.max(np.abs(y)) > 1e12
                    or np.max(np.abs(vin)) > 1e12
                    or (t[-1] - t[0]) * f < 3.9
                    or len(freq) < 90
                    or not all(np.isfinite(v).all() for v in (t, y, vin, freq, re_, im, nodevals))
                ):
                    raise ValueError(_ngspice_hint(log_path) or "Simulation diverged or produced non-finite values.")
                return out, f, a, bias, freq, re_, im, t, y, vin
            except subprocess.TimeoutExpired as ex:
                raise ValueError("ngspice timed out while solving nonlinear dynamics.") from ex
            except (OSError, ValueError, IndexError) as ex:
                hint = _ngspice_hint(log_path)
                if not hint and isinstance(ex, ValueError):
                    hint = str(ex).strip()
                raise ValueError(hint) from ex

    def _exec(self, net, cfg, cycles):
        rows = parse(net)
        try:
            return self._run_once(net, cfg, cycles, relaxed=False)
        except ValueError as first_err:
            # Check for obvious floating pins before retrying with relaxed solver options
            floating = _floating_nodes(rows)
            if floating:
                desc = ", ".join(f"'{n}' (only on {el})" for n, el in floating[:3])
                raise ValueError(
                    f"Floating node {desc}. Connect it to its feedback or reference node."
                ) from first_err
            # Retry once with standard SPICE convergence stabilization (gmin/rshunt/Gear)
            # for nonlinear dead-zone stages (e.g. Class-B push-pull inside op-amp feedback).
            try:
                return self._run_once(net, cfg, cycles, relaxed=True)
            except ValueError as second_err:
                detail = str(second_err) or str(first_err)
                suffix = f" ({detail})" if detail else ""
                raise ValueError(
                    "ngspice could not solve this circuit. Check floating nodes, feedback loops and source connections."
                    + suffix
                ) from second_err

    def run(self, net, cfg):
        rows = parse(net)
        cycles = 12
        out, f, a, bias, freq, re_, im, t, y, vin = self._exec(net, cfg, cycles)
        start = (cycles - 4) / f
        x = np.arange(1024) / (256 * f)
        wave = np.interp(start + x, t, y)
        vpp = float(np.ptp(wave))
        mean_drift = abs(float(wave[768:].mean() - wave[:256].mean()))
        amp_drift = abs(float(np.ptp(wave[768:]) - np.ptp(wave[:256])))
        settled = True
        # Slow AC-coupled circuits (large RC coupling/bypass caps) may still be charging at cycle 8.
        if a > 0 and (
            mean_drift > max(0.035 * vpp, 0.02) or amp_drift > max(0.06 * vpp, 0.025)
        ):
            try:
                cycles = 40
                out, f, a, bias, freq, re_, im, t, y, vin = self._exec(net, cfg, cycles)
                start = (cycles - 4) / f
                wave = np.interp(start + x, t, y)
                vpp = float(np.ptp(wave))
                mean_drift = abs(float(wave[768:].mean() - wave[:256].mean()))
                settled = mean_drift <= max(0.035 * vpp, 0.02)
            except ValueError:
                cycles = 12
                settled = False
        dc = bias[out]
        h = re_ + 1j * im
        gain = 20 * np.log10(np.maximum(abs(h), 1e-12))
        phase = np.angle(h, deg=True)
        i = int(np.argmin(abs(freq - f)))
        # The output of a full-wave rectifier repeats twice per drive period.
        centered = wave - wave.mean()
        double = np.ptp(wave) > 1e-5 and np.linalg.norm(
            centered[:896] - centered[128:]
        ) < 0.02 * np.linalg.norm(centered)
        result = {
            "signal_hz": f * (2 if double else 1),
            "dc": dc,
            "nodes": bias,
            "band": band_edges(freq, gain) if max(gain) > -160 else None,
            "drive": np.column_stack([x, np.interp(start + x, t, vin)]).tolist(),
            "waveform": cfg.get("waveform", "sine"),
            "vpp": vpp,
            "offset": float(wave.mean()),
            "rms": float(np.sqrt(np.mean(wave**2))),
            "gain": float(gain[i]),
            "phase": float(phase[i]),
            "frequency": f,
            "output": out,
            "amplitude": a,
            "settled": settled,
            "settling_cycles": cycles,
            "wave": np.column_stack([x, wave]).tolist(),
            "ac": np.column_stack([freq, gain, phase]).round(9).tolist(),
        }
        result["ee"] = ee_checks(rows, bias, result)
        if self.every:
            t, waves = self.everywhere
            result["everywhere"] = {n: np.interp(start + x, t, v) for n, v in waves.items()}
        return result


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
    if metric == "vpp":
        return 2 * peak
    # Total RMS includes the DC operating point consistently with the transient RMS metric.
    return math.hypot(float(sim.get("dc", 0.0)), peak / math.sqrt(2))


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

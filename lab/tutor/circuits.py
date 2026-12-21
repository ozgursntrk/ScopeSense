"""The five bench circuits. Every number shown to a student comes from here, via ngspice."""

import math
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from ..spice import SpiceRunner

POINTS = 256


@dataclass(frozen=True)
class Param:
    id: str
    label: str
    unit: str
    low: float
    high: float
    nominal: float
    part: str
    step: float = 1

    def clamp(self, value):
        value = float(value)
        if not math.isfinite(value):
            raise ValueError(f"{self.label} must be a number.")
        return float(f"{min(self.high, max(self.low, value)):.6g}")


class Circuit:
    """One lab: its parts, the settings a student may change, and how it is simulated."""

    key = title = question = summary = ""
    params: tuple = ()
    parts: dict = {}
    volts = 1.0  # half of the voltage range drawn on the paper
    drive = "in"
    target = "output_vpp"  # the fact a student's reading is compared with
    unit = "Vpp"
    ask = "Output on your scope"
    reading = 0  # which reading of the course record it is saved to

    def settings(self, values=None):
        values = values or {}
        known = {p.id for p in self.params}
        extra = set(values) - known
        if extra:
            raise ValueError(f"Unknown setting: {', '.join(sorted(map(str, extra)))}.")
        return {
            p.id: p.clamp(values[p.id]) if values.get(p.id) is not None else p.nominal
            for p in self.params
        }

    def run(self, values=None):
        s = self.settings(values)
        return _simulate(self.key, tuple(sorted(s.items())))

    def simulate(self, s):
        raise NotImplementedError

    def preview(self):
        return None

    def describe(self):
        return {
            "key": self.key,
            "title": self.title,
            "question": self.question,
            "summary": self.summary,
            "volts": self.volts,
            "drive": self.drive,
            "unit": self.unit,
            "ask": self.ask,
            "reading": self.reading,
            "params": [vars(p) for p in self.params],
            "parts": self.parts,
        }


def _period(points):
    """The second of the runner's four steady periods. The first starts a little late."""
    y = np.asarray(points, float)[:, 1]
    quarter = len(y) / 4
    return np.interp(quarter + np.arange(POINTS) * quarter / POINTS, np.arange(len(y)), y)


def _r(value, digits=4):
    return float(f"{float(value):.{digits}g}")


class RcLowPass(Circuit):
    key = "rc-lowpass"
    title = "RC low-pass filter"
    question = "Why can't the output keep up?"
    summary = "Slow signals pass. Fast ones shrink."
    volts = 1.25
    params = (
        Param("r", "R1", "Ω", 220, 4700, 1000, "R1"),
        Param("f", "Frequency", "Hz", 50, 5000, 1000, "V1"),
    )
    parts = {
        "V1": {"name": "Signal source", "is": "It swings 1 V up and 1 V down, over and over."},
        "R1": {"name": "Resistor R1", "is": "It limits how fast charge can reach the capacitor."},
        "C1": {"name": "Capacitor C1", "is": "It stores charge. Its voltage is the output."},
        "in": {"name": "Input", "is": "The signal before the filter."},
        "out": {"name": "Output", "is": "The voltage across the capacitor."},
    }
    C = 100e-9

    def simulate(self, s):
        sim = SpiceRunner().run(
            f"V1 in 0 0\nR1 in out {s['r']!r}\nC1 out 0 100n",
            {"source": "V1", "output": "out", "amplitude": 1.0, "frequency": s["f"]},
        )
        vin, out = _period(sim["drive"]), _period(sim["wave"])
        cutoff = 1 / (2 * math.pi * s["r"] * self.C)
        return {
            "period": 1 / s["f"],
            "in": vin.round(5).tolist(),
            "out": out.round(5).tolist(),
            "i": ((vin - out) / s["r"] * 1000).round(5).tolist(),
            "facts": {
                "input_vpp": 2.0,
                "output_vpp": _r(sim["vpp"]),
                "output_rms": _r(sim["rms"]),
                "gain_db": _r(sim["gain"], 3),
                "phase_deg": _r(sim["phase"], 3),
                "delay_us": _r(-sim["phase"] / 360 / s["f"] * 1e6, 3),
                "cutoff_hz": _r(cutoff),
                "passed_percent": _r(sim["vpp"] / 2 * 100, 3),
            },
            "headline": {"label": "Output", "value": _r(sim["vpp"], 3), "unit": "Vpp"},
        }


class DiodeHalfWave(Circuit):
    key = "diode-halfwave"
    title = "Half-wave rectifier"
    question = "Where does the other half go?"
    summary = "A one-way valve for current."
    volts = 6.2
    params = (
        Param("a", "Input peak", "V", 0.5, 10, 5, "V1", 0.1),
        Param("r", "R1", "Ω", 100, 10000, 1000, "R1"),
    )
    parts = {
        "V1": {"name": "Signal source", "is": "It swings above and below zero, 1,000 times a second."},
        "D1": {"name": "Diode D1", "is": "Current can pass in the direction of the arrow, not back."},
        "R1": {"name": "Load resistor R1", "is": "It turns the current that gets through into a voltage."},
        "in": {"name": "Input", "is": "The signal before the diode."},
        "out": {"name": "Output", "is": "The voltage across the load resistor."},
    }

    def simulate(self, s):
        sim = SpiceRunner().run(
            f"V1 in 0 0\nD1 in out DRECT\nR1 out 0 {s['r']!r}",
            {
                "source": "V1",
                "output": "out",
                "amplitude": s["a"],
                "frequency": 1000,
                "waveform": "triangle",
            },
        )
        vin, out = _period(sim["drive"]), _period(sim["wave"])
        peak = float(out.max())
        return {
            "period": 1e-3,
            "in": vin.round(5).tolist(),
            "out": out.round(5).tolist(),
            "i": (out / s["r"] * 1000).round(5).tolist(),
            "facts": {
                "input_peak": _r(s["a"]),
                "input_vpp": _r(2 * s["a"]),
                "output_peak": _r(peak),
                "output_vpp": _r(sim["vpp"]),
                "output_rms": _r(sim["rms"]),
                "output_mean": _r(sim["offset"]),
                "diode_drop": _r(s["a"] - peak, 3),
                "peak_current_ma": _r(peak / s["r"] * 1000, 3),
                "conducting_percent": _r(np.mean(out > 0.02 * max(peak, 1e-9)) * 100, 2),
            },
            "headline": {"label": "Output", "value": _r(sim["vpp"], 3), "unit": "Vpp"},
        }


class BjtBias(Circuit):
    key = "bjt-bias"
    title = "Transistor bias"
    question = "How does a tiny push steer a big flow?"
    summary = "Set the resting point of an amplifier."
    volts = 10.0
    drive = "base"
    target, unit, ask = "collector_v", "V", "Collector voltage on your meter"
    params = (
        Param("r2", "R2", "Ω", 5000, 150000, 51000, "R2", 100),
        Param("rc", "RC", "Ω", 1000, 10000, 4700, "RC", 10),
    )
    parts = {
        "V1": {"name": "10 V supply", "is": "It feeds the whole circuit."},
        "R1": {"name": "Resistor R1", "is": "With R2, it sets the base voltage."},
        "R2": {"name": "Resistor R2", "is": "Raise it and the base voltage goes up."},
        "RC": {"name": "Collector resistor RC", "is": "The main current drops voltage here."},
        "RE": {"name": "Emitter resistor RE", "is": "It steadies the current when things drift."},
        "Q1": {"name": "Transistor Q1", "is": "A small base current controls a large collector current."},
        "in": {"name": "Base", "is": "The control terminal."},
        "out": {"name": "Collector", "is": "The output, measured to ground."},
    }

    def _net(self, s, base="R1 vcc b 220k\nR2 b 0 {r2!r}\n"):
        return (
            "V1 vcc 0 10\n" + base.format(**s) + f"RC vcc out {s['rc']!r}\nRE e 0 1k\nQ1 out b e Q300"
        )

    def simulate(self, s):
        n = SpiceRunner().run(
            self._net(s),
            {"source": "V1", "output": "out", "amplitude": 0, "frequency": 1000},
        )["nodes"]
        vb, ve, vc = n["b"], n["e"], n["out"]
        ic, vce = (10 - vc) / s["rc"], vc - ve
        ie = ve / 1000
        region = "off" if ic < 2e-5 else "saturated" if vce < 0.3 else "active"
        flat = np.ones(POINTS)
        return {
            "period": 1e-3,
            "in": (flat * vb).round(5).tolist(),
            "out": (flat * vc).round(5).tolist(),
            "i": (flat * ic * 1000).round(5).tolist(),
            "emitter": round(ve, 5),
            "region": region,
            "facts": {
                "supply": 10.0,
                "base_v": _r(vb),
                "emitter_v": _r(ve),
                "collector_v": _r(vc),
                "vce": _r(vce),
                "vbe": _r(vb - ve, 3),
                "rc_drop": _r(10 - vc),
                "collector_current_ma": _r(ic * 1000, 3),
                "base_current_ua": _r(max(ie - ic, 0) * 1e6, 2),
                "region": region,
            },
            "headline": {"label": "Collector", "value": _r(vc, 3), "unit": "V"},
        }

    @lru_cache(maxsize=32)
    def transfer(self, rc):
        """Collector and emitter voltage for every base voltage, from two ngspice ramps."""
        s = self.settings({"rc": rc})
        cfg = {"source": "VB", "amplitude": 1.75, "frequency": 1000, "waveform": "triangle"}
        rows = {}
        for node in ("out", "e"):
            sim = SpiceRunner().run(self._net(s, "VB b 0 1.75\n"), {**cfg, "output": node})
            vb, v = np.asarray(sim["drive"])[:, 1], np.asarray(sim["wave"])[:, 1]
            order = np.argsort(vb)
            grid = np.linspace(0, 3.5, 71)
            rows[node] = np.interp(grid, vb[order], v[order]).round(4).tolist()
        return {"from": 0, "to": 3.5, "out": rows["out"], "e": rows["e"]}


    def preview(self):
        """A small signal on the base, for the home screen. Read off the ngspice ramp."""
        t, rest = self.transfer(4700), self.run()["facts"]["base_v"]
        base = rest + 0.55 * np.sin(np.arange(POINTS) * 2 * math.pi / POINTS)
        out = np.interp(base, np.linspace(t["from"], t["to"], len(t["out"])), t["out"])
        mid = (out.max() + out.min()) / 2
        return {"in": (base - rest).round(4).tolist(), "out": (out - mid).round(4).tolist()}


class BridgeReservoir(Circuit):
    key = "bridge-reservoir"
    title = "Bridge with a reservoir"
    question = "How do you get steady power from a wave?"
    summary = "Both halves count, and a capacitor fills the gaps."
    volts = 10.0
    ask = "Ripple on your scope"
    params = (
        Param("c", "C1", "F", 2.2e-6, 220e-6, 22e-6, "C1", 1e-7),
        Param("rl", "RL", "Ω", 330, 10000, 1200, "RL", 10),
    )
    parts = {
        "V1": {"name": "AC source", "is": "It swings 9 V each way, 50 times a second."},
        "D1": {"name": "Diode D1", "is": "It opens when the left side is high."},
        "D2": {"name": "Diode D2", "is": "It opens when the right side is high."},
        "D3": {"name": "Diode D3", "is": "It brings the current home when the right side is high."},
        "D4": {"name": "Diode D4", "is": "It brings the current home when the left side is high."},
        "C1": {"name": "Reservoir C1", "is": "It fills at every peak and feeds the load in between."},
        "RL": {"name": "Load RL", "is": "Whatever you power. A smaller resistor takes more current."},
        "out": {"name": "Output", "is": "The voltage across the reservoir and the load."},
    }

    def net(self, s):
        return (
            "V1 a b 0\nD1 a out DRECT\nD2 b out DRECT\nD3 0 a DRECT\nD4 0 b DRECT\n"
            f"RL out 0 {s['rl']!r}\nC1 out 0 {s['c']!r}"
        )

    def simulate(self, s):
        sim = SpiceRunner().run(
            self.net(s), {"source": "V1", "output": "out", "amplitude": 9, "frequency": 50}
        )
        vin, out = _period(sim["drive"]), _period(sim["wave"])
        load = out / s["rl"] * 1000
        slope = (np.roll(out, -1) - np.roll(out, 1)) * POINTS * 50 / 2
        charge = np.clip(load + slope * s["c"] * 1000, 0, None)
        return {
            "period": 0.02,
            "in": vin.round(5).tolist(),
            "out": out.round(5).tolist(),
            "i": charge.round(4).tolist(),
            "facts": {
                "input_peak": 9.0,
                "input_vpp": 18.0,
                "output_vpp": _r(sim["vpp"]),
                "output_peak": _r(out.max()),
                "output_low": _r(out.min()),
                "output_mean": _r(sim["offset"]),
                "two_diode_drops": _r(9 - out.max(), 3),
                "load_current_ma": _r(sim["offset"] / s["rl"] * 1000, 3),
                "charging_percent": _r(np.mean(charge > 0.05 * charge.max()) * 100, 2),
            },
            "headline": {"label": "Ripple", "value": _r(sim["vpp"], 3), "unit": "Vpp"},
        }


class OpampIntegrator(Circuit):
    key = "opamp-integrator"
    title = "Op-amp integrator"
    question = "Can a circuit add things up?"
    summary = "A square wave in, a ramp out."
    volts = 10.0
    reading = 2
    params = (
        Param("f", "Frequency", "Hz", 400, 5000, 500, "V1"),
        Param("rf", "RF", "Ω", 1000, 22000, 10000, "RF", 10),
    )
    parts = {
        "V1": {"name": "Signal source", "is": "A square wave. 2 V up, then 2 V down."},
        "RI": {"name": "Input resistor RI", "is": "It turns the input voltage into a steady current."},
        "CF": {"name": "Capacitor CF", "is": "It collects that current. Its voltage is the output."},
        "RF": {"name": "Feedback resistor RF", "is": "A slow leak, so the output can't drift away."},
        "U1": {"name": "Op-amp", "is": "It moves its output until its two inputs match."},
        "in": {"name": "Input", "is": "The square wave."},
        "inv": {"name": "Virtual ground", "is": "The op-amp holds this point at zero volts."},
        "out": {"name": "Output", "is": "The sum so far, upside down."},
    }
    AMP = "\nEGAIN raw 0 0 inv 100k\nRP raw pole 1k\nCP pole 0 15.915u\nEBUF out 0 pole 0 1"

    def net(self, s, ri="1k", cf="100n"):
        return f"V1 in 0 0\nRI in inv {ri}\nRF out inv {s['rf']!r}\nCF out inv {cf}{self.AMP}"

    def simulate(self, s):
        cfg = {"source": "V1", "amplitude": 2, "frequency": s["f"], "waveform": "square"}
        sim = SpiceRunner().run(self.net(s), {**cfg, "output": "out"})
        vin, out = _period(sim["drive"]), _period(sim["wave"])
        slope = np.gradient(out, 1 / s["f"] / POINTS)
        return {
            "period": 1 / s["f"],
            "in": vin.round(5).tolist(),
            "out": out.round(5).tolist(),
            "i": vin.round(5).tolist(),  # 1 V across 1 kΩ is 1 mA
            "facts": {
                "input_vpp": 4.0,
                "input_peak": 2.0,
                "output_vpp": _r(sim["vpp"]),
                "output_peak": _r(sim["vpp"] / 2),
                "output_rms": _r(sim["rms"]),
                "input_current_ma": 2.0,
                "leak_time_ms": _r(s["rf"] * 1e-7 * 1000, 3),
                "steepest_v_per_ms": _r(np.abs(slope[4:-4]).max() / 1000, 3),
            },
            "headline": {"label": "Output", "value": _r(sim["vpp"], 3), "unit": "Vpp"},
        }


CIRCUITS = {
    c.key: c for c in (RcLowPass(), DiodeHalfWave(), BridgeReservoir(), BjtBias(), OpampIntegrator())
}


@lru_cache(maxsize=512)
def _simulate(key, items):
    return CIRCUITS[key].simulate(dict(items))


def solve(circuit, values, param, fact, target, runs=14):
    """Find the setting that makes one fact hit a target, by bisection on real simulations."""
    p = next((p for p in circuit.params if p.id == param), None)
    if p is None:
        raise ValueError("That part cannot be changed in this lab.")
    lo, hi, tried = math.log(p.low), math.log(p.high), []

    def at(x):
        v = math.exp(x)
        y = circuit.run({**values, param: v})["facts"].get(fact)
        if not isinstance(y, int | float):
            raise ValueError("That quantity cannot be used as a target.")
        tried.append((v, y))
        return y

    a, b = at(lo), at(hi)
    if not min(a, b) <= target <= max(a, b):
        return {"found": False, "low": min(a, b), "high": max(a, b), "runs": len(tried)}
    for _ in range(runs):
        mid = (lo + hi) / 2
        y = at(mid)
        if abs(y - target) <= 0.004 * max(abs(target), 1e-9):
            break
        if (y < target) == (a < b):
            lo = mid
        else:
            hi = mid
    v, y = tried[-1]
    digits = 3
    v = float(f"{v:.{digits}g}")
    return {"found": True, "value": v, "result": y, "runs": len(tried)}

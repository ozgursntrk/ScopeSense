"""Find the fault. One part is broken or wrong. Two measurements, then an accusation.

Every suspect is a real netlist, run by ngspice. The verdict separates a lucky guess
from a proof: which other suspects would have given the same measurements?
"""

import secrets
from functools import lru_cache

import numpy as np
from django.core import signing
from django.utils.crypto import salted_hmac

from ..spice import SpiceRunner
from .circuits import CIRCUITS, _period

LIMIT = 2
SAME = 0.05
OPEN, SHORT = "1e9", "0.01"
FINE = ("none", "", "Nothing is wrong", {})

# id, part, what is wrong, how the netlist changes
SUSPECTS = {
    "rc-lowpass": [
        ("r_open", "R1", "R1 is broken", {"r": OPEN}),
        ("r_big", "R1", "R1 is 10 kΩ, not 1 kΩ", {"r": "10k"}),
        ("c_short", "C1", "C1 is shorted", {"c": "short"}),
        ("c_open", "C1", "C1 is not connected", {"c": "0.1p"}),
        ("c_big", "C1", "C1 is 1 µF, not 100 nF", {"c": "1u"}),
        FINE,
    ],
    "diode-halfwave": [
        ("d_back", "D1", "D1 is in backwards", {"d": "D1 out in DRECT"}),
        ("d_open", "D1", "D1 is burned out", {"d": f"RD in out {OPEN}"}),
        ("d_short", "D1", "D1 is shorted", {"d": f"RD in out {SHORT}"}),
        ("r_big", "R1", "R1 is 100 kΩ, not 1 kΩ", {"r": "100k"}),
        ("weak", "V1", "The source gives 2 V, not 5 V", {"a": 2}),
        FINE,
    ],
    "bridge-reservoir": [
        ("c_open", "C1", "C1 is not connected", {"c": "1p"}),
        ("c_dry", "C1", "C1 is worn out, 5 µF left", {"c": "5u"}),
        ("load", "RL", "RL is 270 Ω, not 1.2 kΩ", {"rl": 270}),
        ("rl_open", "RL", "RL is not connected", {"rl": 1e7}),
        ("d_open", "D1", "D1 is burned out", {"d": f"RD a out {OPEN}"}),
        FINE,
    ],
    "bjt-bias": [
        ("r1_open", "R1", "R1 is broken", {"r1": OPEN}),
        ("r2_open", "R2", "R2 is broken", {"r2": OPEN}),
        ("rc_open", "RC", "RC is broken", {"rc": OPEN}),
        ("re_open", "RE", "RE is broken", {"re": OPEN}),
        ("q_dead", "Q1", "Q1 has a burned base", {"q": ""}),
        ("q_short", "Q1", "Q1 is shorted, C to E", {"q": f"RQ out e {SHORT}"}),
        FINE,
    ],
    "opamp-integrator": [
        ("ri_open", "RI", "RI is broken", {"ri": OPEN}),
        ("ri_big", "RI", "RI is 10 kΩ, not 1 kΩ", {"ri": "10k"}),
        ("cf_short", "CF", "CF is shorted", {"cf": "short"}),
        ("cf_big", "CF", "CF is 1 µF, not 100 nF", {"cf": "1u"}),
        ("rf_small", "RF", "RF is 1 kΩ, not 10 kΩ", {"rf": 1000.0}),
        FINE,
    ],
}  # fmt: skip

PROBES = {
    "rc-lowpass": {"in": ("Input", "V"), "out": ("Output", "V"), "i": ("Current through R1", "mA")},
    "diode-halfwave": {"in": ("Input", "V"), "out": ("Output", "V"), "i": ("Current through R1", "mA")},
    "bridge-reservoir": {"in": ("Input", "V"), "out": ("Output", "V"), "i": ("Load current", "mA")},
    "bjt-bias": {"in": ("Base", "V"), "out": ("Collector", "V"), "e": ("Emitter", "V")},
    "opamp-integrator": {"in": ("Input", "V"), "out": ("Output", "V"), "i": ("Current through RI", "mA")},
}


def _ohms(text):
    from ..spice import scalar

    return scalar(text)


def _node(net, cfg, node):
    sim = SpiceRunner().run(net, {**cfg, "output": node})
    return _period(sim["drive"]), _period(sim["wave"]), sim["nodes"]


@lru_cache(maxsize=64)
def signals(key, suspect):
    """What each probe would show, with this fault built in."""
    f = next(x[3] for x in SUSPECTS[key] if x[0] == suspect)
    cfg = {"source": "V1", "amplitude": 1.0, "frequency": 1000}
    if key == "rc-lowpass":
        r, c = f.get("r", "1k"), f.get("c", "100n")
        part = f"RX out 0 {SHORT}" if c == "short" else f"C1 out 0 {c}"
        vin, out, _ = _node(f"V1 in 0 0\nR1 in out {r}\n{part}", cfg, "out")
        return {"in": vin, "out": out, "i": (vin - out) / _ohms(r) * 1000}
    if key == "diode-halfwave":
        r = f.get("r", "1k")
        cfg |= {"amplitude": f.get("a", 5), "waveform": "triangle"}
        vin, out, _ = _node(f"V1 in 0 0\n{f.get('d', 'D1 in out DRECT')}\nR1 out 0 {r}", cfg, "out")
        return {"in": vin, "out": out, "i": out / _ohms(r) * 1000}
    if key == "bridge-reservoir":
        rl = f.get("rl", 1200)
        net = (
            f"V1 a b 0\n{f.get('d', 'D1 a out DRECT')}\nD2 b out DRECT\nD3 0 a DRECT\nD4 0 b DRECT\n"
            f"RL out 0 {rl!r}\nC1 out 0 {f.get('c', '22u')}"
        )
        vin, out, _ = _node(net, cfg | {"amplitude": 9, "frequency": 50}, "out")
        return {"in": vin, "out": out, "i": out / rl * 1000}
    if key == "opamp-integrator":
        ri, cf = f.get("ri", "1k"), f.get("cf", "100n")
        net = CIRCUITS[key].net({"rf": f.get("rf", 10000.0)}, ri=ri, cf="100n" if cf == "short" else cf)
        if cf == "short":
            net += f"\nRX out inv {SHORT}"
        vin, out, _ = _node(net, cfg | {"amplitude": 2, "frequency": 500, "waveform": "square"}, "out")
        return {"in": vin, "out": out, "i": vin / _ohms(ri) * 1000}
    net = (
        f"V1 vcc 0 10\nR1 vcc b {f.get('r1', '220k')}\nR2 b 0 {f.get('r2', '51k')}\n"
        f"RC vcc out {f.get('rc', '4.7k')}\nRE e 0 {f.get('re', '1k')}\n{f.get('q', 'Q1 out b e Q300')}"
    )
    n = SpiceRunner().run(net, cfg | {"amplitude": 0, "output": "out"})["nodes"]
    flat = np.ones(256)
    return {"in": flat * n["b"], "out": flat * n["out"], "e": flat * n["e"]}


def _differs(key, probe, a, b):
    x, y = signals(key, a)[probe], signals(key, b)[probe]
    healthy = signals(key, "none")[probe]
    return float(np.sqrt(np.mean((x - y) ** 2))) > SAME * max(float(np.abs(healthy).max()), 1e-9)


def alike(key, suspect, probes):
    """Every suspect that would have given the same measurements, itself included."""
    return [s[0] for s in SUSPECTS[key] if not any(_differs(key, p, suspect, s[0]) for p in probes)]


def _pick(key, token):
    try:
        seed = signing.loads(token, salt=f"fault-{key}", max_age=7200)
    except signing.BadSignature as ex:
        raise ValueError("This hunt has ended. Start a new one.") from ex
    number = int(salted_hmac(f"fault-{key}", str(seed)).hexdigest()[:8], 16)  # the token gives nothing away
    return SUSPECTS[key][number % len(SUSPECTS[key])]


def deal(key):
    return {
        "token": signing.dumps(secrets.token_hex(8), salt=f"fault-{key}"),
        "limit": LIMIT,
        "probes": [{"id": k, "name": n, "unit": u} for k, (n, u) in PROBES[key].items()],
        "suspects": [{"id": i, "label": label} for i, _, label, _ in SUSPECTS[key]],
    }


def _words(wave, unit):
    span, mean = float(np.ptp(wave)), float(wave.mean())
    if span < 0.02 * max(abs(mean), 1) or span < 0.02:
        return f"{0 if abs(mean) < 0.005 else mean:.3g} {unit}, steady"
    if abs(mean) > 0.55 * span:  # rides on a steady level, so the swing alone would hide it
        return f"between {float(wave.min()):.3g} and {float(wave.max()):.3g} {unit}"
    return f"{span:.3g} {unit} peak to peak"


def probe(key, token, name):
    if name not in PROBES[key]:
        raise ValueError("Pick a place to measure.")
    here, fine = signals(key, _pick(key, token)[0])[name], signals(key, "none")[name]
    label, unit = PROBES[key][name]
    return {
        "probe": name,
        "name": label,
        "unit": unit,
        "wave": here.round(5).tolist(),
        "healthy": fine.round(5).tolist(),
        "shows": _words(here, unit),
        "should": _words(fine, unit),
    }


def accuse(key, token, suspect, done):
    truth = _pick(key, token)
    names = {i: label for i, _, label, _ in SUSPECTS[key]}
    if suspect not in names:
        raise ValueError("Pick one of the suspects.")
    done = [p for p in dict.fromkeys(done if isinstance(done, list) else []) if p in PROBES[key]][:LIMIT]
    left = alike(key, truth[0], done)
    others = [names[i] for i in left if i != truth[0]]
    settles = next((p for p in PROBES[key] if p not in done and len(alike(key, truth[0], [*done, p])) < len(left)), None)
    right, proved = suspect == truth[0], len(left) == 1
    lower = lambda t: t[0].lower() + t[1:] if not t[1:2].isdigit() and not t[1:2].isupper() else t  # noqa: E731
    if right and proved:
        title, say = "Case closed.", f"{truth[2]}. Your measurements leave no other suspect."
    elif right:
        title = "Right, but lucky."
        say = f"{truth[2]}. Your measurements also fit this: {lower(others[0])}."
    elif suspect in left:
        title = "It could have been."
        say = f"Your measurements fit both. But this time {lower(truth[2])}."
    else:
        title = "Not this one."
        say = f"{truth[2]}. Your measurements already ruled your suspect out."
    if settles and not (right and proved):
        where = PROBES[key][settles][0]
        say += f" Measuring the {where[0].lower() + where[1:]} would have told them apart."
    return {
        "right": right, "proved": proved, "truth": truth[0], "part": truth[1], "label": truth[2],
        "alike": others, "title": title, "say": say,
    }  # fmt: skip

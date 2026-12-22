"""What does a reading prove? A right number can come from the wrong place."""

TOLERANCE = 0.05
STEPS_HZ = (200, 500, 1000, 2000, 5000)


def _band(value, floor=0.0):
    d = max(abs(value) * TOLERANCE, floor)
    return value - d, value + d


def _inside(x, value, floor=0.0):
    lo, hi = _band(value, floor)
    return lo - 1e-9 <= x <= hi + 1e-9


def _overlap(a, b):
    (a0, a1), (b0, b1) = _band(a), _band(b)
    return a0 <= b1 and b0 <= a1


def candidates(key, facts):
    """The target first, then readings a student could have taken by mistake."""
    if key == "rc-lowpass":
        return [
            ("out", "the output", facts["output_vpp"], ""),
            ("in", "the input", facts["input_vpp"], "Move the probe to the output, across C1."),
            ("out", "the peak of the output", facts["output_vpp"] / 2,
             "Measure from the lowest point to the highest, not from zero."),
            ("out", "the RMS of the output", facts["output_rms"], "Switch the scope to peak-to-peak."),
        ]  # fmt: skip
    if key == "diode-halfwave":
        return [
            ("out", "the output", facts["output_vpp"], ""),
            ("in", "the full input", facts["input_vpp"], "Move the probe to the far side of the diode."),
            ("D1", "the input peak", facts["input_peak"],
             "That would be a perfect diode. A real one keeps some voltage for itself."),
            ("out", "the RMS of the output", facts["output_rms"], "Switch the scope to peak-to-peak."),
            ("out", "the average of the output", facts["output_mean"],
             "Switch the scope to peak-to-peak."),
        ]  # fmt: skip
    if key == "bridge-reservoir":
        return [
            ("out", "the ripple", facts["output_vpp"], ""),
            ("out", "the steady part of the output", facts["output_mean"],
             "Switch the scope to AC coupling. Then only the ripple is left."),
            ("out", "the top of the output", facts["output_peak"],
             "Measure from the lowest point of the ripple to the highest, not from zero."),
            ("V1", "the full input", facts["input_vpp"], "Move the probe to the far side of the bridge."),
        ]  # fmt: skip
    if key == "opamp-integrator":
        return [
            ("out", "the output", facts["output_vpp"], ""),
            ("in", "the input", facts["input_vpp"], "Move the probe to the output of the op-amp."),
            ("out", "the peak of the output", facts["output_peak"],
             "Measure from the lowest point to the highest, not from zero."),
            ("out", "the RMS of the output", facts["output_rms"], "Switch the scope to peak-to-peak."),
        ]  # fmt: skip
    return [
        ("out", "the collector to ground", facts["collector_v"], ""),
        ("RC", "the drop across RC", facts["rc_drop"], "Put the black lead on ground, not on the supply."),
        ("Q1", "collector to emitter", facts["vce"], "Put the black lead on ground, not on the emitter."),
        ("in", "the base", facts["base_v"], "Move the probe up to the collector."),
        ("RE", "the emitter", facts["emitter_v"], "Move the probe up to the collector."),
        ("V1", "the supply", facts["supply"], "Move the probe below RC."),
    ]


def next_experiment(circuit, values):
    """The nearest setting where the target and its look-alike stop overlapping."""
    if circuit.key in ("rc-lowpass", "opamp-integrator"):
        up = [f for f in STEPS_HZ if f > values["f"]]
        for f in up or (500,):
            facts = circuit.run({**values, "f": f})["facts"]
            if not _overlap(facts["output_vpp"], facts["input_vpp"]):
                return {"param": "f", "value": f, "label": f"Try {f / 1000:g} kHz" if f >= 1000 else f"Try {f} Hz"}
    if circuit.key == "bjt-bias":
        for rc in (3300, 2200, 6800):
            facts = circuit.run({**values, "rc": rc})["facts"]
            if not _overlap(facts["collector_v"], facts["rc_drop"]):
                return {"param": "rc", "value": rc, "label": f"Change RC to {rc / 1000:g} kΩ"}
    return None


def check(circuit, values, reading):
    values = circuit.settings(values)
    facts = circuit.run(values)["facts"]
    options = candidates(circuit.key, facts)
    unit = circuit.unit
    _, name, target, _ = options[0]
    hits = [o for o in options[1:] if _inside(reading, o[2])]
    good = _inside(reading, target, 0.015 if circuit.key == "bjt-bias" else 0)
    scale = [
        {"name": n, "value": round(v, 4), "low": round(_band(v)[0], 4), "high": round(_band(v)[1], 4),
         "part": p, "target": i == 0}
        for i, (p, n, v, _) in enumerate(options)
    ]  # fmt: skip
    base = {"reading": reading, "unit": unit, "settings": values, "scale": scale, "part": options[0][0]}
    saveable = good and values == circuit.settings()
    if good and hits:
        other = hits[0]
        return {
            **base,
            "verdict": "undecided",
            "title": "Right number. But it proves nothing yet.",
            "say": f"{reading:g} {unit} fits {name}. It also fits {other[1]}. "
            "Change the circuit so the two come apart.",
            "part": other[0],
            "next": next_experiment(circuit, values),
            "saveable": saveable,
        }
    if good:
        return {
            **base,
            "verdict": "confirmed",
            "title": "That is the output.",
            "say": f"{reading:g} {unit} fits {name}, and none of the usual mix-ups.",
            "saveable": saveable,
        }
    if hits:
        return {
            **base,
            "verdict": "elsewhere",
            "title": f"That looks like {hits[0][1]}.",
            "say": hits[0][3],
            "part": hits[0][0],
        }
    ratio = reading / target if target else 0
    side = "high" if reading > target else "low"
    hint = (
        "It is about ten times off. Check the probe's 10x switch."
        if 8.5 < ratio < 11.5 or 0.085 < ratio < 0.115
        else "Check the volts per division and measure again."
    )
    return {**base, "verdict": "off", "title": f"Too {side} for this circuit.", "say": hint}


# ---- any reading of any circuit


def _mixups(metric, sim, field):
    """What a student could have read instead, and what to do about it."""
    amplitude, out = float(sim.get("amplitude") or 0), str(sim.get("output", "out"))
    wave = [p[1] for p in sim.get("wave") or []]
    peak = max(map(abs, wave)) if wave else sim["vpp"] / 2
    moving = max(sim["rms"] ** 2 - sim["offset"] ** 2, 0) ** 0.5
    whole = "Measure from the lowest point to the highest, not from zero."
    volts = [
        ("vpp", "the peak-to-peak value", sim["vpp"], ""),
        ("peak", "the peak", peak, ""),
        ("half", "half of the swing", sim["vpp"] / 2, whole),
        ("rms", "the RMS value", sim["rms"], ""),
        ("ac", "the RMS value without the steady part", moving, "Switch the scope to DC coupling."),
        ("offset", "the average", sim["offset"], ""),
        ("in", "the input, peak-to-peak", 2 * amplitude, "Move the probe to the output."),
        ("in peak", "the peak of the input", amplitude, "Move the probe to the output."),
    ]
    ask = {
        "vpp": "Switch the scope to peak-to-peak.",
        "rms": "This row wants the RMS value.",
        "offset": "This row wants the average, so use the DC setting.",
    }
    if metric in ask:
        own = {"vpp": ("vpp",), "rms": ("rms",), "offset": ("offset",)}[metric]
        for name, say, value, fix in volts:
            if name not in own and value:
                yield say, value, whole if name == "peak" and metric == "vpp" else fix or ask[metric]
    if metric == "dc":
        nodes = sim.get("nodes") or {}
        for node, value in nodes.items():
            if node != out:
                yield f"the voltage at point {node}", value, "Move the red lead to the output. Keep the black one on ground."
        top = max(nodes.values(), default=0)
        yield "the drop below the supply", top - sim["dc"], "Put the black lead on ground, not on the supply."
        for node in ("e", "s"):
            if node in nodes:
                yield "the voltage across the transistor", sim["dc"] - nodes[node], "Put the black lead on ground, not on the transistor."
    if metric == "gain":
        g = sim["gain"] if not field.get("frequency") else field["expected"]
        yield "the ratio of the two voltages", 10 ** (g / 20), "This row wants decibels: 20 times the logarithm of that ratio."
        yield "the right size with the wrong sign", -g, "The output is " + ("bigger than the input, so decibels are positive." if g > 0 else "smaller than the input, so decibels are negative.")
    if metric == "phase":
        p = sim["phase"] if not field.get("frequency") else field["expected"]
        yield "the right size with the wrong sign", -p, "A late output has a negative phase, an early one a positive phase."
        yield "the rest of the circle", 360 - abs(p), "Take the shorter way around."
    if metric == "frequency":
        f = sim["frequency"]
        yield "the period in milliseconds", 1000 / f, "Frequency is 1 divided by the period."
        yield "the period", 1 / f, "Frequency is 1 divided by the period."


def meaning(lab, index, value):
    """A typed reading that does not fit: does it fit something else in this circuit?"""
    from ..experiment_cases import target
    from ..spice import UNITS, quantity

    if not 0 <= index < len(lab.readings):
        raise ValueError("Choose a reading of this lab.")
    field = lab.readings[index]
    metric = field["metric"]
    value = quantity(value, UNITS[metric])
    right = target(lab.simulation, field)
    setting = field.get("setting", 0)
    sim = {**lab.simulation, **(lab.simulation["variants"][setting - 1]["simulation"] if setting else {})}
    if setting:
        sim.pop("wave", None)
        sim.pop("nodes", None)
    close = lambda a, b: abs(a - b) <= max(0.04 * abs(b), 1e-9)  # noqa: E731
    if close(value, right):
        return {"fits": True, "say": ""}
    options = [o for o in _mixups(metric, sim, {**field, "expected": right}) if not close(o[1], right) and close(value, o[1])]
    if options:
        name, _, fix = min(options, key=lambda o: round(abs(o[1] - value) / max(abs(value), 1e-9), 2))
        return _no(name, fix)
    ratio = value / right if right else 0
    if metric in ("vpp", "rms", "offset", "dc") and (9 < ratio < 11 or 0.09 < ratio < 0.11):
        return _no(*TEN)
    if 900 < ratio < 1100 or 0.0009 < ratio < 0.0011:
        return _no(*THOUSAND)
    if -1.04 < ratio < -0.96:
        return _no(*SWAPPED)
    return _no(*(HIGH if value > right else LOW))


TEN = ("That is ten times off.", "Check the 10x switch on the probe, and the probe menu of the scope.")
THOUSAND = ("That is a thousand times off.", "Check the prefix. Milli or kilo?")
SWAPPED = ("Right size, wrong sign.", "Swap the two leads.")
AGAIN = "Check the settings and the wiring, then measure again."
HIGH, LOW = ("Too high for this circuit.", AGAIN), ("Too low for this circuit.", AGAIN)


def _no(name, fix):
    title = "Right size, wrong sign." if "wrong sign" in name else name if name[0].isupper() else f"That looks like {name}."
    return {"fits": False, "title": title, "say": f"{title} {fix}"}


def spoken_lines():
    """Every sentence about a reading that does not fit, for the recorded voice."""
    sim = {"amplitude": 1, "output": "out", "wave": [[0, 1]], "vpp": 3, "rms": 2, "offset": 1, "dc": 4, "gain": 6, "phase": -30, "frequency": 50,
           "nodes": {"out": 4, "b": 1, "e": 2, "vcc": 10, "x": 5}}  # fmt: skip
    found = [_no(*pair) for pair in (TEN, THOUSAND, SWAPPED, HIGH, LOW)]
    for metric in ("vpp", "rms", "offset", "dc", "gain", "phase", "frequency"):
        for turn in ({}, {"gain": -6}):
            found += [_no(name, fix) for name, _, fix in _mixups(metric, {**sim, **turn}, {})]
    return {f"reading-{n}": say for n, say in enumerate(sorted({f["say"] for f in found}))}

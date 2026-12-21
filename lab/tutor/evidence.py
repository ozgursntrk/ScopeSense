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

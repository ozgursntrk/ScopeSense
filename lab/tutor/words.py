"""Plain answers that do not depend on the numbers: what a word means, another way to see a circuit,
and how two circuits differ. Used when no language model is available."""

import re

# (pattern, answer). The first match wins, so the longer names come first.
GLOSSARY = [
    (r"impedance|reactance", "Impedance is resistance for a moving signal. For a capacitor it gets smaller when the signal gets faster."),
    (r"time constant|\btau\b|\brc\b (time|product)", "The time constant is R times C. After that time the capacitor is about two thirds full."),
    (r"cut.?off|corner frequency", "The cutoff is the frequency where the output has dropped to about 70 percent. Below it signals pass, above it they shrink."),
    (r"decibel|\bdb\b", "Decibels compare two sizes. Minus 3 decibels means about 70 percent of the voltage is left."),
    (r"\brms\b|root mean", "RMS is the steady voltage that would heat a resistor just as much as this wave."),
    (r"peak.to.peak|\bvpp\b|\bpp\b", "Peak to peak is the distance from the lowest point of the wave to the highest."),
    (r"amplitude", "The amplitude is how far the wave goes from its middle to its top."),
    (r"frequency|hertz", "Frequency is how many waves fit into one second. 1 kilohertz means a thousand."),
    (r"\bperiod\b", "The period is how long one complete wave takes. It is 1 divided by the frequency."),
    (r"phase", "Phase tells you how far one wave is shifted against another. A full wave is 360 degrees."),
    (r"virtual ground", "A virtual ground sits at zero volts because the op-amp keeps it there, not because a wire connects it to ground."),
    (r"feedback", "Feedback means the output is led back to the input, so the circuit can correct itself."),
    (r"offset", "An offset is a small steady error that adds to the signal."),
    (r"forward voltage|diode drop|threshold", "It is the voltage a diode needs to open. For a silicon diode it is around 0.6 volts, and it grows a little with the current."),
    (r"revers\w* bias", "Reverse biased means the voltage pushes against the arrow of the diode, so it stays shut."),
    (r"rectif", "Rectifying means turning a signal that goes both ways into one that only goes one way."),
    (r"ripple", "Ripple is what is left of the wave on a voltage that should be steady."),
    (r"\bbias\b|operating point|\bq.?point", "The bias is where a transistor rests while no signal comes in."),
    (r"saturat", "Saturated means the transistor is fully open. More base current changes nothing."),
    (r"collector|emitter|\bbase\b", "A transistor has three legs. A small current into the base controls a large current from the collector to the emitter."),
    (r"\bgm\b|transconduct", "It tells you how much the output current changes when the input voltage moves by one volt. More of it means more gain."),
    (r"\bgain\b", "Gain is how many times bigger the output is than the input."),
    (r"op.?amp|operational", "An op-amp compares its two inputs, and moves its output until they match."),
    (r"\bload\b", "The load is whatever uses the output. Here a resistor stands in for it."),
    (r"\bground\b", "Ground is the point we call zero volts. Every other voltage is measured against it."),
    (r"ohm'?s law", "Voltage is current times resistance. Know two of them, and you know the third."),
    (r"\b(dc|direct current)\b", "DC is the part of a voltage that stays the same. A battery gives only DC."),
    (r"\b(ac|alternating current)\b", "AC is a voltage that keeps changing direction, like the one from the wall socket."),
    (r"ngspice|simulat", "Ngspice is a circuit simulator. Every number and every wave you see here comes from it."),
    (r"oscilloscope|\bscope\b", "An oscilloscope draws voltage over time, so you can see the shape of a signal."),
    (r"filter", "A filter lets some frequencies pass and holds others back."),
    (r"transistor|\bbjt\b", "A transistor is a valve for current. A small signal on one leg controls a large current through the other two."),
    (r"diode", "A diode is a one way street for current. It passes in the direction of its arrow."),
    (r"capacit", "A capacitor stores charge. Its voltage can't jump, it has to fill up or drain."),
    (r"resist", "A resistor limits the current. The bigger it is, the less current flows at the same voltage."),
    (r"voltage|\bvolts?\b", "Voltage is the push between two points. That is why you always measure it with two leads."),
    (r"current|\bamps?\b|ampere", "Current is how much charge flows through a wire every second."),
]  # fmt: skip

# Two other ways to see each circuit, for "I don't get it".
AGAIN = {
    "rc-lowpass": [
        "Think of a bucket that you fill through a thin pipe. If you keep changing your mind between filling and draining, the level hardly moves.",
        "Think of pushing a heavy swing door back and forth. Slowly, it follows you. Fast, it barely moves.",
    ],
    "diode-halfwave": [
        "Think of a turnstile. People can go in, nobody comes back out. And everyone pays a small fee to pass.",
        "Think of a bicycle pump. Air goes into the tire when you push. When you pull, the valve shuts.",
    ],
    "bridge-reservoir": [
        "Think of a water tank on a roof. The pump fills it now and then. The tap below runs all the time.",
        "Think of four doors that always send the crowd the same way around, no matter which side it comes from.",
    ],
    "bjt-bias": [
        "Think of a water tap. A finger turns the handle, and the full pressure of the pipe does the work.",
        "Think of a dimmer. A small turn of the knob changes a lot of light, and here it works upside down.",
    ],
    "opamp-integrator": [
        "Think of filling a bathtub. The tap is the input, the water level is the output. A steady tap gives a level that rises steadily.",
        "Think of a counter that keeps adding what comes in. Positive input, it keeps going one way. Negative input, it goes back.",
    ],
}

ESSENCE = {
    "rc-lowpass": ("The filter", "looks at how fast a signal is"),
    "diode-halfwave": ("The rectifier", "looks at its direction"),
    "bridge-reservoir": ("The bridge", "uses both directions and stores the energy"),
    "bjt-bias": ("The transistor", "lets a small signal steer a large one"),
    "opamp-integrator": ("The integrator", "adds a signal up over time"),
}
START = "It starts with the values from the course lab. Then the sliders are yours."


def meaning(t):
    """'What is a ripple?' in any lab, or before one is open."""
    m = re.search(r"\b(?:what(?:'s| is| are| does| do)?|explain|define|meaning of|tell me about)\b (.*)", t)
    if not m:
        return None
    return next((say for words, say in GLOSSARY if re.search(words, m[1])), None)


def another_way(key, turns, t):
    """The circuit seen from somewhere else, a new picture each time."""
    if not re.search(
        r"(don'?t|do not|didn'?t|did not|can'?t) (get|understand|follow)|\bconfus|differently|another way|other words|simpl(er|y)|"
        r"easier|like i'?m|analogy|example|makes? no sense|still lost|i'?m lost|\bhuh\b",
        t,
    ):
        return None
    used = sum(any(a[:24] in turn for a in AGAIN[key]) for turn in turns)
    return AGAIN[key][used % 2]


def compared(key, labs, t):
    if not re.search(r"\bcompar|differen|similar|same as|\bvs\b|versus|instead of|like the", t):
        return None
    other = next((k for k, words in labs if k != key and re.search(words, t)), None)
    if other is None:
        return None
    (a, x), (b, y) = ESSENCE[key], ESSENCE[other]
    return f"{a} {x}. {b} {y}."


def spoken_lines():
    lines = {f"word{n}": say for n, (_, say) in enumerate(GLOSSARY)}
    for key, ways in AGAIN.items():
        lines.update({f"{key}-again{n}": say for n, say in enumerate(ways)})
    lines["start-values"] = START
    return lines

"""Draw your guess: the student draws the output first, then ngspice draws the real one on top."""

import numpy as np

from .circuits import CIRCUITS, POINTS

# settings, what the tutor asks, and why the real answer looks the way it does
ROUNDS = {
    "rc-lowpass": [
        ({"f": 3000}, "The input just got three times faster. Draw the output you expect.",
         "The capacitor runs out of time, so the output is smaller, and it comes late."),
        ({"r": 4700}, "R1 is almost five times bigger now. Draw the output.",
         "Less charge gets in every second, so the capacitor barely moves."),
        ({"f": 150}, "Now the input is slow. Draw the output.",
         "Slow enough for the capacitor to keep up. The output almost copies the input."),
    ],
    "diode-halfwave": [
        ({}, "The input is a triangle, five volts each way. Draw what comes out of the diode.",
         "Only the top half gets through, and the diode keeps about six tenths of a volt."),
        ({"a": 1}, "Now the input is only one volt. Draw the output.",
         "The diode still wants its share, so less than half of the peak is left."),
        ({"a": 10}, "Ten volts now. Draw the output.",
         "The diode takes almost the same small bite, so the loss hardly shows."),
    ],
    "bridge-reservoir": [
        ({}, "The gray line is the wave going in. Draw the output, with the reservoir connected.",
         "It is topped up twice in every cycle, and sags a little in between."),
        ({"c": 2.2e-6}, "Someone put in a tiny capacitor. Draw the output now.",
         "A small tank runs almost dry before the next refill, so the bumps come back."),
        ({"c": 220e-6}, "Now a huge capacitor. Draw the output.",
         "A big tank barely sags, so the output is almost a straight line."),
    ],
    "bjt-bias": [
        ({}, "The base wiggles a little. Draw what the collector does.",
         "It moves the other way, and several times further. That is an inverting amplifier."),
        ({"r2": 85000}, "Same wiggle, but the base rests higher now. Draw the collector.",
         "Near the bottom the transistor is fully open, so one side of the wave gets cut off."),
    ],
    "opamp-integrator": [
        ({}, "A square wave goes in. Draw what the op-amp makes of it.",
         "While the input is steady, the output keeps climbing or falling. Steps turn into ramps."),
        ({"f": 2000}, "Same square wave, four times faster. Draw the output.",
         "Less time to climb, so the ramps turn around sooner and stay small."),
        ({"rf": 1000}, "Now RF is only one kiloohm, a big leak. Draw the output.",
         "The leak wins. The output stops climbing and levels off, like a rounded square."),
    ],
}  # fmt: skip


def signals(circuit, settings):
    """One period of input and output, for the values a round asks about."""
    values = circuit.settings(settings)
    sim = circuit.run(values)
    if circuit.key != "bjt-bias":
        return values, np.array(sim["in"]), np.array(sim["out"])
    ramp = circuit.transfer(values["rc"])  # a small signal on the base, read off the ngspice ramp
    vin = sim["facts"]["base_v"] + 0.3 * np.sin(np.arange(POINTS) * 2 * np.pi / POINTS)
    return values, vin, np.interp(vin, np.linspace(ramp["from"], ramp["to"], len(ramp["out"])), ramp["out"])


def _round(key, number):
    if isinstance(number, bool) or not isinstance(number, int):
        raise ValueError("Pick a round.")
    number %= len(ROUNDS[key])
    return number, ROUNDS[key][number]


def deal(key, number):
    number, (settings, ask, _) = _round(key, number)
    values, vin, _ = signals(CIRCUITS[key], settings)
    return {
        "number": number,
        "rounds": len(ROUNDS[key]),
        "settings": values,
        "in": vin.round(4).tolist(),
        "ask": ask,
        "voice": f"{key}-guess{number}",
    }


def differs(a, b):
    """Is the change big enough to draw?"""
    a, b = np.asarray(a), np.asarray(b)
    return float(np.sqrt(np.mean((a - b) ** 2))) > 0.08 * max(np.ptp(a), np.ptp(b), 0.2 * np.abs(a).max(), 1e-3)


def compare(key, number, points):
    number, (settings, _, why) = _round(key, number)
    _, vin, t = signals(CIRCUITS[key], settings)
    return judge(vin, t, points, why)


def judge(vin, t, points, why):
    """How a drawn line differs from the one ngspice draws."""
    try:
        g = np.array(points, float)
    except (TypeError, ValueError) as ex:
        raise ValueError("Draw one line from left to right.") from ex
    if g.shape != (POINTS,) or not np.isfinite(g).all() or np.abs(g).max() > 100:
        raise ValueError("Draw one line from left to right.")
    span, drawn = np.ptp(t), np.ptp(g)
    room = max(span, 0.25 * np.ptp(vin), min(0.2, 0.5 * np.ptp(vin)), 1e-3)  # how big a mistake looks on this paper
    miss = np.sqrt(np.mean((g - t) ** 2)) / room
    a, b = t - t.mean(), g - g.mean()
    follows = float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))
    shift, best = 0, follows
    if drawn > 0.1 * room and span > 0.1 * room:
        turns = np.fft.irfft(np.fft.rfft(b).conj() * np.fft.rfft(a), POINTS)
        shift = int(turns.argmax())
        shift = shift - POINTS if shift > POINTS / 2 else shift
        best = float(turns.max() / (np.linalg.norm(a) * np.linalg.norm(b)))
    off = float(g.mean() - t.mean())
    if miss < 0.1:
        verdict, title = "right", "Spot on."
    elif follows < -0.4 and span > 0.1 * room:
        verdict, title = "upside", "Turn it upside down."
    elif drawn > 1.3 * span + 0.1 * room:
        verdict, title = "big", "Not that big."
    elif drawn < 0.72 * span - 0.05 * room:
        verdict, title = "small", "It moves more than that."
    elif abs(off) > 0.18 * room:
        verdict, title = "level", "Right idea, but it sits lower." if off > 0 else "Right idea, but it sits higher."
    elif abs(shift) > 0.05 * POINTS and best > 0.9:
        verdict, title = "time", "Right size, but it comes later." if shift > 0 else "Right size, but it comes sooner."
    elif miss < 0.2:
        verdict, title = "close", "Very close."
    else:
        verdict, title = "shape", "The shape is different."
    return {
        "out": t.round(4).tolist(),
        "verdict": verdict,
        "title": title,
        "say": why,
        "good": verdict in ("right", "close"),
    }

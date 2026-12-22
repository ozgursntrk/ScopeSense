"""The practice oscilloscope: its settings, what they do to the picture, and how the tutor uses it.

The waves come from ngspice. Everything the tutor reads, it reads off the screen like a person would:
from the cursors, at the resolution of the setting it chose.
"""

import math
import re

import numpy as np

STEPS = [m * 10**e for e in range(-8, 2) for m in (1, 2, 5)]
VOLTS = [round(v, 9) for v in STEPS if 0.00199 <= v <= 10]
TIMES = [round(t, 12) for t in STEPS if 0.99e-7 <= t <= 0.05]
WIDE, FINE = 10, 0.01  # divisions across, and how finely a cursor moves
WIGGLE = 0.2  # volts, the small signal on the base of the transistor

POWER_ON = {
    "on1": True, "on2": True, "v1": 5.0, "v2": 5.0, "p1": 2.0, "p2": -2.0, "c1": "DC", "c2": "DC",
    "x1": 1, "x2": 1, "t": 0.01, "h": 0.0, "src": 1, "slope": 1, "level": 12.0,
    "cur": "off", "cc": 2, "a": 1.0, "b": -1.0, "meas": False,
}  # fmt: skip
CHOICES = {"c1": ("DC", "AC"), "c2": ("DC", "AC"), "cur": ("off", "time", "volts")}
NUMBERS = {
    "v1": (0.002, 10), "v2": (0.002, 10), "p1": (-40, 40), "p2": (-40, 40), "t": (1e-7, 0.05), "h": (-50, 50),
    "level": (-60, 60), "a": (-5, 5), "b": (-5, 5),
}  # fmt: skip


def state(values=None):
    """A complete and valid set of scope settings."""
    s, values = dict(POWER_ON), values or {}
    if not isinstance(values, dict) or set(values) - set(s):
        raise ValueError("Those are not settings of this scope.")
    for key, value in values.items():
        if key in CHOICES:
            if value not in CHOICES[key]:
                raise ValueError(f"{key} must be one of {', '.join(CHOICES[key])}.")
            s[key] = value
        elif key in NUMBERS:
            value, (low, high) = float(value), NUMBERS[key]
            if not math.isfinite(value):
                raise ValueError("Scope settings must be numbers.")
            s[key] = min(high, max(low, value))
        elif key in ("x1", "x2"):
            s[key] = 10 if value == 10 else 1
        elif key in ("src", "cc"):
            s[key] = 1 if value == 1 else 2
        elif key == "slope":
            s[key] = -1 if value == -1 else 1
        else:
            s[key] = bool(value)
    return s


def waves(circuit, values):
    """What reaches the two inputs of the scope. One period, from ngspice."""
    sim = circuit.run(values)
    w = {"1": sim["in"], "2": sim["out"], "period": sim["period"], "every": sim["period"], "names": ["Input", "Output"]}
    if circuit.key == "bjt-bias":  # a small signal rides on the base, read off the ngspice ramp
        t, base = circuit.transfer(circuit.settings(values)["rc"]), sim["facts"]["base_v"]
        turn = np.arange(256) * 2 * math.pi / 256
        base = base + WIGGLE * np.sin(turn)
        out = np.interp(base, np.linspace(t["from"], t["to"], len(t["out"])), t["out"])
        out += sim["facts"]["collector_v"] - out[0]  # the ramp has 50 mV steps, the resting point is exact
        w.update({"1": base.round(5).tolist(), "2": out.round(5).tolist(), "names": ["Base", "Collector"]})
    else:  # 256 points can miss a sharp corner by a few percent, ngspice's own height does not
        out, tall = np.asarray(sim["out"]), sim["facts"]["output_vpp"]
        middle, drawn = (out.max() + out.min()) / 2, np.ptp(out)
        if drawn and abs(tall / drawn - 1) < 0.1:
            w["2"] = (middle + (out - middle) * tall / drawn).round(5).tolist()
    if getattr(circuit, "generic", False):
        w["every"] = sim["period"] / (2 if sim["twice"] else 1)
    if circuit.key == "bridge-reservoir" or getattr(circuit, "floating", False):
        # The source floats. A second ground clip there would short a diode, so channel 1 stays empty.
        w.update({"1": None, "every": sim["period"] / 2, "names": ["", "Output"]})
    return w


def works(circuit):
    """A scope needs something that moves. A pure DC circuit has nothing to trigger on."""
    return getattr(circuit, "moving", True)


# ---- reading the screen


def seen(w, s, n):
    """The wave after the coupling switch, in volts at the probe."""
    v = np.asarray(w[str(n)], float)
    return v - v.mean() if s[f"c{n}"] == "AC" else v


def divisions(w, s, n):
    return seen(w, s, n) / s[f"v{n}"] + s[f"p{n}"]


def crossing(v, level, slope, start=0.0):
    """The phase, from start on, where a wave passes a level in one direction. None if it never does."""
    n, k0 = len(v), int(math.floor(start * len(v)))
    for k in range(k0, k0 + n + 1):
        a, b = (v[k % n] - level) * slope, (v[(k + 1) % n] - level) * slope
        if a < 0 <= b:
            at = (k + a / (a - b)) / n
            if at >= start - 1e-9:
                return at
    return None


def trigger(w, s):
    return crossing(seen(w, s, s["src"]), s["level"], s["slope"]) if w[str(s["src"])] is not None else None


def place(w, s, phase):
    """Where a moment of the wave sits on the screen, in divisions from the middle."""
    start = trigger(w, s) or 0.0
    return (phase - start) * w["period"] / s["t"] + s["h"]


def fine(x):
    return round(round(x / FINE) * FINE, 4)


def cursors(s):
    """What the readout next to the cursors says."""
    if s["cur"] == "time":
        gap = abs(s["b"] - s["a"]) * s["t"]
        return {"seconds": gap, "hertz": 1 / gap if gap else 0}
    n = s["cc"]
    return {"volts": abs(s["b"] - s["a"]) * s[f"v{n}"] * s[f"x{n}"]}


# ---- choosing settings


def step_up(size, steps):
    return next((v for v in steps if v >= size * 0.9999), steps[-1])


def fit(low, high, tall=6.4):
    """Volts per division and position that show low..high as large as the screen allows."""
    v = step_up((high - low) / tall, VOLTS)
    return v, fine(-(low + high) / 2 / v)


def tidy(circuit, w):
    """The settings an experienced person would pick for this circuit."""
    s = dict(POWER_ON)
    s["on1"] = w["1"] is not None
    for n in (1, 2):
        if w[str(n)] is None:
            continue
        low, high = min(w[str(n)]), max(w[str(n)])
        if low > -0.05 * high:  # never goes below zero: ground line near the bottom
            s[f"v{n}"], s[f"p{n}"] = step_up(high / 6.4, VOLTS), -3.0
        else:
            s[f"v{n}"], s[f"p{n}"] = step_up(max(-low, high) / 3.2, VOLTS), 0.0
    if circuit.key in ("rc-lowpass", "diode-halfwave") and max(w["2"]) / s["v1"] >= 0.9:
        # one scale and one ground line, so the two are easy to compare
        s["v2"], s["p2"] = s["v1"], s["p1"]
    s["t"] = step_up(w["every"] * 1.8 / WIDE, TIMES)
    s["src"] = 1 if s["on1"] else 2
    v, grid = np.asarray(w[str(s["src"])]), s[f"v{s['src']}"] / 10
    s["level"] = float(f"{round((v.min() + v.max()) / 2 / grid) * grid:.3g}")
    return s


def look(circuit, w, s):
    """Everything that is wrong with the picture, worst first."""
    found = []
    live = [n for n in (1, 2) if w[str(n)] is not None]
    for n in live:
        if not s[f"on{n}"]:
            found.append(("off", f"on{n}"))
            continue
        d, zero = divisions(w, s, n), s[f"p{n}"] if s[f"c{n}"] == "DC" else 0
        low, high = d.min(), d.max()
        tall = max(high, zero) - min(low, zero) if s[f"c{n}"] == "DC" else high - low
        if low > 4 or high < -4:
            found.append(("lost", f"p{n}"))
        elif low < -4 or high > 4:
            found.append(("clipped", f"v{n}") if high - low > 6.5 else ("lost", f"p{n}"))
        elif tall < 0.8:
            found.append(("small", f"v{n}"))
    shown = WIDE * s["t"] / w["every"]
    if shown > 7:
        found.append(("squeezed", "t"))
    elif shown < 0.95:
        found.append(("stretched", "t"))
    if w[str(s["src"])] is None or trigger(w, s) is None:
        found.append(("rolling", "level"))
    for n in live:
        if s[f"x{n}"] != 1:
            found.append(("probe", f"x{n}"))
        v = np.asarray(w[str(n)])
        if s[f"c{n}"] == "AC" and (circuit.key in ("diode-halfwave", "bjt-bias") or getattr(circuit, "generic", False)) and abs(v.mean()) > 0.1 * np.ptp(v):
            found.append(("ac", f"c{n}"))
    order = list(PROBLEMS)
    found.sort(key=lambda f: order.index(f[0]))
    return [{"id": i, "at": at, "say": PROBLEMS[i][0]} for i, at in found]


# What is wrong, a question that helps you see it, and why the fix works.
PROBLEMS = {
    "off": ("One channel is switched off.", "How many waves do you expect to see?", "A channel only draws when it is on."),
    "lost": ("The trace has left the screen. Its position knob brings it back.", "Is the wave gone, or just outside the screen?", "The position knob only moves the picture. It never changes the voltage."),
    "clipped": ("The wave is taller than the screen. Use more volts per division.", "Can you see the top and the bottom of the wave?", "If you can't see the top, you can't measure the top."),
    "small": ("The wave is almost flat. Use fewer volts per division.", "Is the signal small, or did we draw it small?", "A tall picture gives a better reading, because the cursor can sit exactly on the wave."),
    "squeezed": ("Too many waves at once. Use less time per division.", "How many waves can you count?", "Two or three waves are enough to see the shape."),
    "stretched": ("You only see a small piece of the wave. Use more time per division.", "Can you see one complete wave?", "You need at least one full wave to know what it does."),
    "rolling": ("The trigger level is outside the wave, so the picture never stands still.", "What tells the scope when to start drawing?", "The scope starts each drawing when the wave passes the trigger level. Outside the wave, that never happens."),
    "probe": ("The menu says ten times, but this probe is one times. Every number is ten times too big.", "The picture looks fine. Do you believe the numbers?", "The scope multiplies by whatever the probe menu says. It can't see which probe you use."),
    "ac": ("AC coupling removes the steady part, so zero is no longer zero.", "Can this output really go below zero?", "DC coupling shows the real voltage. AC coupling only shows the part that changes."),
}  # fmt: skip


# ---- how the tutor measures


def _setup(circuit, w, s):
    """Turn a bad picture into a good one, one reason at a time."""
    good, now, steps = tidy(circuit, w), dict(s), []

    def go(at, say, *keys):
        patch = {k: good[k] for k in keys if now[k] != good[k]}
        if patch:
            now.update(patch)
            steps.append({"at": at, "do": patch, "say": say})

    first = 1 if good["on1"] else 2
    if first == 2:
        go("on1", LINES["single"], "on1")
    go(f"on{first}", LINES["on"], "on1", "on2")
    go("x2", LINES["probe"], "x1", "x2")
    go(f"c{3 - first if circuit.key == 'bjt-bias' else 2}", LINES["dc"], "c1", "c2")
    go(f"v{first}", LINES["volts"], "v1", "v2")
    go(f"p{first}", LINES["ground"] if good["p2"] else LINES["middle"], "p1", "p2")
    go("t", LINES["time"], "t", "h")
    go("level", LINES["trigger"], "level", "src", "slope")
    go("cur", "", "cur", "meas")
    return steps, now


LINES = {
    "on": "Both channels on. Yellow is the input, blue is the output.",
    "single": "Channel one stays empty. Here, its ground clip would short a diode.",
    "probe": "This is a one times probe, so the menu has to say one times.",
    "dc": "DC coupling. I want to see the real voltage, not only the part that changes.",
    "volts": "Volts per division first. I turn it until the wave fills the screen.",
    "middle": "I put zero volts on the middle line.",
    "ground": "Nothing here goes below zero, so I put the zero line near the bottom.",
    "time": "Now time per division. Two or three waves are enough.",
    "trigger": "And the trigger. The scope starts each drawing when the wave passes this level. Now it stands still.",
    "ready": "That is a picture you can measure.",
    "volt_cursors": "Now two voltage cursors.",
    "time_cursors": "Now two time cursors.",
    "top": "One goes to the top of the wave.",
    "bottom": "The other goes to the bottom.",
    "to_ground": "One goes on the zero line.",
    "to_top": "The other goes to the top.",
    "to_middle": "The other goes where the wiggle has its middle.",
    "zoom_time": "The gap is narrow. I zoom in on time.",
    "zoom_volts": "I zoom in, so a small error stays small.",
    "in_crosses": "The first one goes where the input passes zero, going up.",
    "out_crosses": "The second one waits until the output does the same.",
    "one_wave": "The first one goes where the wave passes the middle, going up.",
    "next_wave": "The second one goes where it does that again.",
    "tops": "I only care about the two tops, so I bring them close.",
    "in_top": "One goes to the top of the input.",
    "out_top": "The other goes to the top of the output.",
    "ripple_lost": "The ripple is small, so I zoom in. And now it is gone, because it sits on top of a big steady voltage.",
    "ripple_ac": "AC coupling takes the steady part away. Only the ripple is left.",
    "peak1": "The first one goes on a peak.",
    "peak2": "The second one goes on the next peak.",
    "both_ac": "AC coupling on both channels. I only want the part that wiggles.",
    "base_first": "First the base.",
    "then_collector": "Then the collector.",
    "lowest": "The first one goes where the ramp starts.",
    "highest": "The second one goes where it turns around.",
}


class Plan:
    """A measurement, as a list of moves. Each move changes real settings of the scope."""

    def __init__(self, circuit, values, w, s):
        self.circuit, self.values, self.w = circuit, values, w
        self.steps, self.s = ([], dict(s)) if not look(circuit, w, s) else _setup(circuit, w, s)

    def move(self, at, line, **patch):
        patch = {k: v for k, v in patch.items() if self.s[k] != v}
        self.s.update(patch)
        if patch or at in ("a", "b"):
            self.steps.append({"at": at, "do": patch, "say": LINES[line]})

    def y(self, n, volts):
        """A cursor position for a voltage at the probe."""
        mean = np.mean(self.w[str(n)]) if self.s[f"c{n}"] == "AC" else 0
        return fine((volts - mean) / self.s[f"v{n}"] + self.s[f"p{n}"])

    def ends(self, n):
        return min(self.w[str(n)]), max(self.w[str(n)])

    def height(self, n, low="bottom", high="top"):
        a, b = self.ends(n)
        self.move("cur", "volt_cursors", cur="volts", cc=n, a=3.6, b=-3.6)
        self.move("a", high, a=self.y(n, b))
        self.move("b", low, b=self.y(n, a))
        return cursors(self.s)["volts"]

    def closer(self, n):
        low, high = self.ends(n)
        v, p = fit(low, high)
        if v < self.s[f"v{n}"]:
            self.move(f"v{n}", "zoom_volts", **{f"v{n}": v, f"p{n}": p})

    def between(self, first, second, one, two):
        """Two time cursors on two moments of the wave, given as phases."""
        self.move("cur", "time_cursors", cur="time", a=-4.6, b=4.6)
        self.move("a", one, a=fine(place(self.w, self.s, first)))
        self.move("b", two, b=fine(place(self.w, self.s, second)))
        return cursors(self.s)["seconds"]

    def done(self, say, name, value, unit, **facts):
        return {
            "steps": self.steps, "say": say, "end": self.s,
            "result": {"name": name, "value": value, "unit": unit},
            "facts": {name.replace(" ", "_"): value, **facts},
        }  # fmt: skip


def _g(x, n=3):
    return float(f"{x:.{n}g}")


def spoken_time(t):
    for size, name in ((1, "seconds"), (1e-3, "milliseconds"), (1e-6, "microseconds")):
        if t >= size * 0.9995 or size == 1e-6:
            return f"{_g(t / size):g} {name[:-1] if _g(t / size) == 1 else name}"
    return ""


def spoken_hertz(f):
    return f"{_g(f / 1000):g} kilohertz" if f >= 999.5 else f"{_g(f):g} hertz"


def _swing(p):
    p.closer(2)
    v = _g(p.height(2))
    if p.circuit.key == "opamp-integrator":
        return p.done(f"The ramp swings {v:g} volts, from top to bottom.", "output swing", v, "Vpp")
    if getattr(p.circuit, "generic", False):
        return p.done(f"The output swings {v:g} volts, from top to bottom.", "output swing", v, "Vpp")
    return p.done(f"The output is {v:g} volts, from top to bottom. 2 volts went in.", "output", v, "Vpp")


def _delay(p):
    w = p.w
    a = crossing(np.asarray(w["1"]), 0, 1)
    b = crossing(np.asarray(w["2"]), 0, 1, a)
    gap = (b - a) * w["period"]
    p.move("p1", "middle", p1=0.0, p2=0.0)
    if gap / p.s["t"] < 1.5:
        p.move("t", "zoom_time", t=step_up(gap / 3, TIMES), h=-1.0)
    t = p.between(a, b, "in_crosses", "out_crosses")
    lag = _g(t / w["period"] * 360, 2)
    return p.done(
        f"The output is {spoken_time(t)} late. One wave takes {spoken_time(w['period'])}, so that is {lag:g} degrees.",
        "delay", _g(t * 1e6), "µs", phase_deg=lag,
    )  # fmt: skip


def _period(p):
    n = p.s["src"]
    v = np.asarray(p.w[str(n)])
    a = crossing(v, (v.min() + v.max()) / 2, 1)
    if place(p.w, p.s, a + 1) > 4.8:
        p.move("t", "time", t=step_up(p.w["period"] / 4.5, TIMES), h=0.0)
    if place(p.w, p.s, a) > 0.2 or place(p.w, p.s, a) < -4.5:
        p.move("level", "trigger", level=float((v.min() + v.max()) / 2), slope=1)
    t = p.between(a, a + 1, "one_wave", "next_wave")
    return p.done(
        f"One wave takes {spoken_time(t)}, so the frequency is {spoken_hertz(1 / t)}.",
        "period", _g(t * 1000), "ms", frequency_hz=_g(1 / t),
    )  # fmt: skip


def _peak(p):
    top = p.ends(2)[1]
    p.move("cur", "volt_cursors", cur="volts", cc=2, a=3.6, b=-3.6)
    p.move("b", "to_ground", b=p.y(2, 0))
    p.move("a", "to_top", a=p.y(2, top))
    v = _g(cursors(p.s)["volts"])
    if top <= 0:
        return p.done(f"The top of the output sits {v:g} volts below zero.", "output top", -v, "V")
    return p.done(f"The output climbs to {v:g} volts above zero.", "output peak", v, "V")


def _gap(p):
    top_in, top_out = p.ends(1)[1], p.ends(2)[1]
    v = step_up((top_in - top_out) / 3, VOLTS)
    at = fine(2 - top_in / v)
    if v < p.s["v1"]:
        p.move("v1", "tops", v1=v, v2=v, p1=at, p2=at)
    p.move("cur", "volt_cursors", cur="volts", cc=1, a=3.6, b=-3.6)
    p.move("a", "in_top", a=p.y(1, top_in))
    p.move("b", "out_top", b=p.y(2, top_out))
    v = _g(cursors(p.s)["volts"], 2)
    return p.done(f"The gap is {v:g} volts. That is what the diode costs you.", "diode drop", v, "V")


def _ripple(p):
    low, high = p.ends(2)
    v = min(fit(low, high)[0], p.s["v2"])
    if low / v > 4 and p.s["c2"] == "DC":  # zoom in the way everybody tries first, and watch it fail
        p.move("v2", "ripple_lost", v2=v, p2=0.0)
    middle = (low + high) / 2 - float(np.mean(p.w["2"]))
    p.move("c2", "ripple_ac", c2="AC", v2=v, p2=fine(-middle / v), level=0.0)
    v = _g(p.height(2))
    return p.done(f"The ripple is {v:g} volts, from top to bottom.", "ripple", v, "Vpp")


def _refill(p):
    v = np.asarray(p.w["2"])
    half = len(v) // 2
    a = int(v[:half].argmax()) / len(v)
    x = place(p.w, p.s, a)
    while x > -0.2:
        a, x = a - 0.5, place(p.w, p.s, a - 0.5)
    t = p.between(a, a + 0.5, "peak1", "peak2")
    return p.done(
        f"From peak to peak it takes {spoken_time(t)}. That is {spoken_hertz(1 / t)}, twice as often as the source.",
        "refill time", _g(t * 1000), "ms", refills_per_second=_g(1 / t),
    )  # fmt: skip


def _rest(p):
    p.move("c2", "dc", c2="DC")
    p.move("cur", "volt_cursors", cur="volts", cc=2, a=3.6, b=-3.6)
    p.move("b", "to_ground", b=p.y(2, 0))
    p.move("a", "to_middle", a=p.y(2, p.w["2"][0]))
    v = _g(cursors(p.s)["volts"])
    return p.done(f"The collector rests at {v:g} volts.", "collector voltage", v, "V")


def _gain(p):
    patch = {"c1": "AC", "c2": "AC", "p1": 0.0, "p2": 0.0, "level": 0.0}
    p.move("c1", "both_ac", **patch)
    for n in (1, 2):
        p.move(f"v{n}", "zoom_volts", **{f"v{n}": step_up(np.ptp(p.w[str(n)]) / 6.4, VOLTS)})
    got = []
    for n, line in ((1, "base_first"), (2, "then_collector")):
        low, high = p.ends(n)
        p.move("cur", line, cur="volts", cc=n, a=p.y(n, high), b=p.y(n, low))
        got.append(_g(cursors(p.s)["volts"]))
    times = _g(got[1] / got[0], 2)
    return p.done(
        f"{got[0]:g} volts in, {got[1]:g} volts out. "
        + (f"That is {times:g} times bigger, and upside down." if times > 1.05 else "So nothing got bigger."),
        "gain", times, "times", base_vpp=got[0], collector_vpp=got[1],
    )  # fmt: skip


def _slope(p):
    v = np.asarray(p.w["2"])
    swing = _g(p.height(2))
    a = int(v.argmin()) / len(v)
    b = int(v.argmax()) / len(v)
    b = b + 1 if b < a else b
    if place(p.w, p.s, a) < -4.8:
        a, b = a + 1, b + 1
    if place(p.w, p.s, b) > 4.8:
        a, b = a - 1, b - 1
    t = p.between(a, b, "lowest", "highest")
    bent = p.circuit.run(p.values)["facts"]["steepest_v_per_ms"] > 1.15 * swing / (t * 1000)
    return p.done(
        f"It climbs {swing:g} volts in {spoken_time(t)}." + (" The line bends, because RF lets some of it leak away." if bent else ""),
        "climb time", _g(t * 1000), "ms", output_swing=swing,
    )  # fmt: skip


# id, button, words that ask for it, how to do it
MEASURES = {
    "rc-lowpass": [
        ("output", "The output", r"output|height|amplitude|peak|vpp|volt|how (big|tall|high)", _swing),
        ("delay", "The delay", r"delay|late|lag|phase|shift|behind", _delay),
        ("period", "One wave", r"period|frequen|one wave|how (fast|long|often)", _period),
    ],
    "diode-halfwave": [
        ("drop", "The missing volts", r"drop|gap|missing|differ|lost|cost", _gap),
        ("peak", "The output peak", r"output|peak|height|top|volt|how (big|tall|high)", _peak),
        ("period", "One wave", r"period|frequen|one wave|how (fast|long|often)", _period),
    ],
    "bridge-reservoir": [
        ("ripple", "The ripple", r"ripple|sag|output|vpp", _ripple),
        ("refill", "The refill time", r"refill|period|frequen|how (fast|long|often)|peak to peak time|time", _refill),
        ("peak", "The highest point", r"peak|top|high|volt|level", _peak),
    ],
    "bjt-bias": [
        ("rest", "The resting point", r"rest|bias|collector|output|level|\bdc\b|volt", _rest),
        ("gain", "The gain", r"gain|amplif|how much bigger|ratio|times", _gain),
        ("period", "One wave", r"period|frequen|one wave|how (fast|long|often)", _period),
    ],
    "opamp-integrator": [
        ("output", "The ramp", r"output|height|swing|amplitude|peak|vpp|ramp|how (big|tall|high)", _swing),
        ("slope", "How fast it climbs", r"slope|climb|steep|rate|how fast", _slope),
        ("period", "One wave", r"period|frequen|one wave|how (long|often)", _period),
    ],
}  # fmt: skip


ANY = [
    ("output", "The output", r"output|height|swing|amplitude|vpp|volt|how (big|tall|high)", _swing),
    ("top", "The highest point", r"peak|top|high|level", _peak),
    ("period", "One wave", r"period|frequen|one wave|how (fast|long|often)", _period),
]


def measures(circuit):
    return MEASURES.get(circuit.key, ANY)


def measure(circuit, values, s, which):
    w = waves(circuit, values)
    if which == "setup":
        steps, end = _setup(circuit, w, s)
        say = LINES["ready"] if steps else "Nothing to fix. " + LINES["ready"]
        return {"steps": steps, "say": say, "end": end, "result": None, "facts": {}}
    found = next((m for m in measures(circuit) if m[0] == which), None)
    if found is None:
        raise ValueError(f"I can measure {', '.join(m[0] for m in measures(circuit))} here.")
    if which in ("gain", "output", "rest", "peak", "drop") and np.ptp(w["2"]) < 0.02:
        flat = next((m for m in measures(circuit) if m[0] == "rest"), None)
        if flat is None or which != "rest":
            return {"steps": [], "say": "The output is flat, so there is nothing to put cursors on. Change the circuit first.", "end": s, "result": None, "facts": {}}
    return found[3](Plan(circuit, values, w, s))


# ---- the student fixes it


def _wrong(kind, circuit, w, s):
    src = seen(w, s, s["src"])
    up = lambda v, k, steps: steps[max(0, min(len(steps) - 1, steps.index(v) + k))]  # noqa: E731
    live = [k for k in (1, 2) if w[str(k)] is not None]
    v2, t = s["v2"], s["t"]
    return {
        "small": {f"v{k}": up(s[f"v{k}"], 5, VOLTS) for k in live},
        "clipped": {"v2": up(v2, -2, VOLTS)},
        "lost": {"p2": 7.0 if s["p2"] >= 0 else -11.0},
        "squeezed": {"t": up(t, 5, TIMES)},
        "stretched": {"t": up(t, -4, TIMES)},
        "rolling": {"level": float(f"{src.max() + 1.5 * s[f'v{s['src']}']:.3g}")},
        "probe": {"x2": 10, "meas": True},
        "ac": {"c2": "AC"},
    }[kind]


def deal(circuit, values, number):
    """Three rounds of a scope with wrong settings. Each has one cause. The last one has two."""
    w = waves(circuit, values)
    good, number = tidy(circuit, w), abs(int(number))
    menus = (
        [("squeezed",), ("small",), ("lost",), ("stretched",), ("clipped",)],
        [("rolling",), ("probe",), ("ac",)],
        [("squeezed", "rolling"), ("lost", "probe"), ("small", "stretched"), ("rolling", "lost")],
    )
    rounds, used = [], set()
    for menu in menus:
        for turn in range(len(menu)):  # skip a setting that would not show on this circuit
            kinds, s = menu[(number + turn) % len(menu)], dict(good)
            for k in kinds:
                s.update(_wrong(k, circuit, w, s))
            found = {p["id"] for p in look(circuit, w, s)}
            if set(kinds) == found and kinds not in used:
                break
        used.add(kinds)
        rounds.append({"state": s, "kinds": list(kinds), "good": good})
    parts = {k: {"ask": ask, "say": say, "why": why} for k, (say, ask, why) in PROBLEMS.items()}
    return {"rounds": rounds, "parts": parts}


# ---- spoken orders and questions

TOPICS = [
    (r"trigger", "level", "The trigger tells the scope when to start drawing. Same moment every time, so the picture stands still."),
    (r"volts? (per|a) (div|square)|volts?.?div|vertical|\bv ?/ ?div", "v2", "Volts per division is how many volts one square is tall. Count the squares, multiply, and you have the voltage."),
    (r"(time|seconds?) (per|a) (div|square)|time.?(div|base)|horizontal", "t", "Time per division is how long one square is wide. Count the squares of one wave, multiply, and you have the period."),
    (r"coupl", "c2", "DC coupling shows the real voltage. AC coupling takes the steady part away, so you can zoom in on what changes."),
    (r"10 ?x\b|\bx ?10\b|10 times|1 times|probe (menu|setting|ratio|switch)", "x2", "A ten times probe makes the signal ten times smaller, so the menu has to multiply it back. If they don't match, every number is wrong."),
    (r"cursor", "cur", "Cursors are two lines you place yourself. The scope tells you the distance between them."),
    (r"position|ground line|zero line", "p2", "The position knob slides the picture up and down. The small arrow on the left shows where zero volts is."),
    (r"\bauto", "auto", "The auto button guesses all settings at once. Mine does the same, but it tells you why."),
    (r"channel", "on2", "Channel one watches the input, channel two watches the output. Both share one time axis."),
    (r"(second|other|two|both|channel 1).*(ground|clip|probe|input|empty)|ground clip|why.*channel 1", "on1", "All ground clips of a scope are the same wire. In this circuit a second one would short a diode."),
]  # fmt: skip
TOPICS.insert(0, TOPICS.pop())  # the ground clip question also contains "probe" and "channel"
OPEN = r"\b(scope|oscilloscope|cursors?|trigger|coupl\w*|time.?base|(volts?|time|seconds?) (per|a) div\w*)\b"


def _amount(t, kind):
    """0.5 from '500 millivolts' or 'half a volt', in volts or seconds."""
    unit = r"(volts?|v)" if kind == "volts" else r"(seconds?|sec|s)"
    if kind == "volts" and re.search(r"half a volt", t):
        return 0.5
    m = re.search(r"(?<![a-z\d.])(-?\d+(?:[.,]\d+)?)\s*(milli|micro|m|u|k|kilo)?\s*-?\s*" + unit + r"\b", t)
    if not m:
        return None
    return float(m[1].replace(",", ".")) * {"milli": 1e-3, "m": 1e-3, "micro": 1e-6, "u": 1e-6}.get(m[2], 1)


def asks(t):
    return re.search(r"\b(what|why|how|explain|when|which|who|does|do i|should)\b", t)


def topic(t):
    if asks(t) or re.search(r"tell me about|meaning|\?$", t):
        return next(((at, say) for words, at, say in TOPICS if re.search(words, t)), None)
    return None


def order(circuit, t, s):
    """A clear order for the scope, as (tool, details), or None. s is None while the scope is closed."""
    here = s is not None
    if not here and not re.search(OPEN, t):
        if re.search(r"^(can you |please |could you )?(measure|read)\b", t) and not re.search(r"\d", t):
            return _which(circuit, t)
        return None
    s = s or state()
    if re.search(r"(mess|scramble|screw|break|wrong setting|bad setting).*\b(it|this|up|scope|setting|picture)|test me|let me fix|challenge", t) and not asks(t):
        return "scope_break", {}
    if re.search(r"what('s| is| did i do)? .*(wrong|missing)|why can'?t i see|why (does|is|do|are) .*(run|jump|flicker|mov|still|unstable|flat|empty|black|nothing|small|cut|gone)|(is|does) (this|it|the picture|my screen) (ok|right|good|look)", t):
        return "scope_look", {}
    if topic(t):
        return None
    if re.search(r"\b(measure|read (off|out)|find|get|show me) (the |how |its |a )?", t) and not re.search(r"\d|channel|both", t):
        found = _which(circuit, t)
        if found:
            return found
    n = 1 if re.search(r"(channel|ch) ?1|\binput\b|\bbase\b|yellow", t) else 2
    less = re.search(r"\b(less|fewer|smaller|lower|down|reduce|decrease|zoom in|closer)\b", t)
    more = re.search(r"\b(more|bigger|larger|higher|up|raise|increase|zoom out|wider)\b", t)
    turn = lambda v, steps, k: steps[max(0, min(len(steps) - 1, steps.index(step_up(v, steps)) + k))]  # noqa: E731
    if re.search(r"trigger", t):
        level = _amount(t, "volts")
        if level is not None:
            return "scope_set", {"at": "level", "do": {"level": level}}
        if re.search(r"falling|negative|down", t):
            return "scope_set", {"at": "slope", "do": {"slope": -1}}
        if re.search(r"rising|positive", t):
            return "scope_set", {"at": "slope", "do": {"slope": 1}}
        if re.search(r"(channel|ch) ?[12]|input|output", t):
            return "scope_set", {"at": "src", "do": {"src": n}}
        if re.search(r"fix|set", t):
            return "scope_measure", {"query": "setup"}
        return None
    if re.search(r"\b(ac|a c)\b", t):
        return "scope_set", {"at": f"c{n}", "do": {f"c{n}": "AC"}}
    if re.search(r"\b(dc|d c)\b", t):
        return "scope_set", {"at": f"c{n}", "do": {f"c{n}": "DC"}}
    if re.search(r"\b(turn|switch|hide|remove|show)\b.*(channel|ch) ?[12]|(channel|ch) ?[12] (on|off)", t):
        return "scope_set", {"at": f"on{n}", "do": {f"on{n}": not re.search(r"\boff\b|hide|remove", t)}}
    if re.search(r"cursors?", t):
        kind = "off" if re.search(r"off|hide|remove", t) else "time" if re.search(r"time|vertical", t) else "volts"
        return "scope_set", {"at": "cur", "do": {"cur": kind}}
    seconds, volts = _amount(t, "seconds"), _amount(t, "volts")
    if seconds:
        return "scope_set", {"at": "t", "do": {"t": step_up(seconds, TIMES)}}
    if volts and re.search(r"div|square|channel|ch ?[12]|scale", t):
        return "scope_set", {"at": f"v{n}", "do": {f"v{n}": step_up(abs(volts), VOLTS)}}
    if re.search(r"\bmove|slide|shift", t) and (less or more):
        return "scope_set", {"at": f"p{n}", "do": {f"p{n}": s[f"p{n}"] + (1 if more else -1)}}
    if re.search(r"time|horizontal", t) and (less or more):
        return "scope_set", {"at": "t", "do": {"t": turn(s["t"], TIMES, -1 if less else 1)}}
    if re.search(r"volts?|vertical|channel|ch ?[12]", t) and (less or more):
        return "scope_set", {"at": f"v{n}", "do": {f"v{n}": turn(s[f"v{n}"], VOLTS, -1 if less else 1)}}
    if re.search(r"zoom in|closer|zoom out|wider", t):
        return "scope_set", {"at": "t", "do": {"t": turn(s["t"], TIMES, -1 if less else 1)}}
    if re.search(r"set (it |this |the scope )?up|\bauto|\bfix|clean|tidy|help me|make it (stand|stop|still)|both|stand still", t):
        return "scope_measure", {"query": "setup"}
    if re.search(r"scope", t) and not here:
        return "scope_open", {}
    return None


def _which(circuit, t):
    t = re.sub(r"\b(output|input)\b(?=.*\b(late|delay|lag|gain|ripple|slope)\b)", "", t)
    for which, _, words, _ in measures(circuit):
        if re.search(words, t):
            return "scope_measure", {"query": which}
    return None


NAMES = {
    "v1": "volts per division of channel 1", "v2": "volts per division of channel 2", "t": "time per division",
    "p1": "the position of channel 1", "p2": "the position of channel 2", "level": "the trigger level",
    "c1": "the coupling of channel 1", "c2": "the coupling of channel 2", "src": "the trigger source",
    "slope": "the trigger slope", "on1": "channel 1", "on2": "channel 2", "cur": "the cursors",
    "x1": "the probe menu of channel 1", "x2": "the probe menu of channel 2", "h": "the horizontal position",
}  # fmt: skip


def told(at, value):
    """One short sentence after a direct order."""
    if at in ("v1", "v2"):
        return f"Channel {at[1]}, {value * 1000:g} millivolts per division." if value < 1 else f"Channel {at[1]}, {value:g} {'volt' if value == 1 else 'volts'} per division."
    if at == "t":
        return f"{spoken_time(value).capitalize()} per division."
    if at in ("c1", "c2"):
        return f"Channel {at[1]} is on {value} coupling."
    if at in ("on1", "on2"):
        return f"Channel {at[2]} is {'on' if value else 'off'}."
    if at == "level":
        return f"The trigger level is at {value:g} volts."
    if at == "src":
        return f"The trigger now watches channel {value}."
    if at == "slope":
        return f"It starts on the {'rising' if value == 1 else 'falling'} side."
    if at == "cur":
        return {"off": "Cursors off.", "time": "Two time cursors. Drag them.", "volts": "Two voltage cursors. Drag them."}[value]
    return "Done."


def spoken_lines():
    """Fixed sentences, for the recorded voice."""
    lines = {f"scope-{k}": v for k, v in LINES.items()}
    for k, (say, ask, why) in PROBLEMS.items():
        lines.update({f"scope-bad-{k}": say, f"scope-ask-{k}": ask, f"scope-why-{k}": why})
    lines.update({f"scope-topic{n}": say for n, (_, _, say) in enumerate(sorted(TOPICS, key=lambda q: q[2]))})
    return lines

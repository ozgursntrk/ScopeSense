"""What the tutor can do. A brain picks a tool, the server runs it, the paper shows it."""

import re
from dataclasses import dataclass, field

from .circuits import CIRCUITS, solve
from .evidence import check


@dataclass
class Step:
    """One visible thing the tutor did."""

    label: str
    facts: dict = field(default_factory=dict)
    actions: list = field(default_factory=list)


@dataclass
class Context:
    circuit: object = None
    values: dict = field(default_factory=dict)
    pages: list = field(default_factory=list)
    question: str = ""
    level: str = "simple"
    turns: list = field(default_factory=list)

    @property
    def facts(self):
        return self.circuit.run(self.values)["facts"] if self.circuit else {}


def nice(value, unit):
    if unit == "F":
        return f"{value * 1e6:.3g} µF"
    for size, prefix in ((1e6, "M"), (1e3, "k"), (1, "")):
        if abs(value) >= size and unit in ("Ω", "Hz"):
            return f"{value / size:.3g} {prefix}{unit}"
    return f"{value:.3g} {unit}"


class Tool:
    name = what = ""
    uses: tuple = ()
    needs_lab = True

    def run(self, ctx, call):
        raise NotImplementedError


class ChangePart(Tool):
    name = "change_part"
    what = "Set one part to a new value and run ngspice. Gives the numbers before and after."
    uses = ("param", "value")

    def run(self, ctx, call):
        p = next((p for p in ctx.circuit.params if p.id == call.get("param")), None)
        if p is None or call.get("value") is None:
            raise ValueError("Choose one of the adjustable parts and a value.")
        wanted = float(call["value"])
        before, old = ctx.facts, ctx.values[p.id]
        ctx.values = ctx.circuit.settings({**ctx.values, p.id: wanted})
        now = ctx.values[p.id]
        facts = {
            "part": p.label,
            "part_before": old,
            "part_now": now,
            **{f"{k}_before": v for k, v in before.items() if v != ctx.facts.get(k)},
            **ctx.facts,
        }
        if now != wanted:
            facts["note"] = f"{p.label} stops at {nice(now, p.unit)} in this lab."
        return Step(
            f"Set {p.label} to {nice(now, p.unit)} and ran ngspice",
            facts,
            [{"ghost": True}, {"set": {p.id: now}}],
        )


class FindValue(Tool):
    name = "find_value"
    what = (
        "Search for the part value that makes one result reach a target. "
        "query is the result name from the numbers, value is the target in volts, hertz or percent."
    )
    uses = ("param", "query", "value")

    def run(self, ctx, call):
        param, fact, target = call.get("param"), call.get("query"), float(call["value"])
        found = solve(ctx.circuit, ctx.values, param, fact, target)
        p = next(p for p in ctx.circuit.params if p.id == param)
        if not found["found"]:
            return Step(
                f"Tried {p.label} from end to end, {found['runs']} ngspice runs",
                {"reachable_low": found["low"], "reachable_high": found["high"], "target": target},
            )
        ctx.values = ctx.circuit.settings({**ctx.values, param: found["value"]})
        return Step(
            f"Ran ngspice {found['runs']} times to find {p.label}",
            {"part": p.label, "part_now": found["value"], "target": target, "runs": found["runs"], **ctx.facts},
            [{"ghost": True}, {"set": {param: found["value"]}}],
        )


class PointAt(Tool):
    name = "point_at"
    what = "Run the highlighter over one part or node so the student sees what you mean."
    uses = ("part",)

    def run(self, ctx, call):
        part = call.get("part")
        if part not in ctx.circuit.parts:
            raise ValueError("That part is not in this circuit.")
        return Step(f"Pointed at {ctx.circuit.parts[part]['name']}", {}, [{"point": part}])


class CheckReading(Tool):
    name = "check_reading"
    what = "Judge a voltage the student measured. Finds common mix-ups."
    uses = ("value",)

    def run(self, ctx, call):
        r = check(ctx.circuit, ctx.values, float(call["value"]))
        return Step(
            "Compared the reading with every node",
            {"reading": r["reading"], "verdict": r["verdict"], "meaning": r["title"] + " " + r["say"]},
            [{"point": r["part"]}] + ([{"offer": r["next"]}] if r.get("next") else []),
        )


class ReadHandout(Tool):
    name = "read_handout"
    what = "Look up the lab handout. query is a few words to search for."
    uses = ("query",)

    def run(self, ctx, call):
        words = set(re.findall(r"[a-z0-9]{3,}", str(call.get("query") or ctx.question).lower()))
        best = sorted(
            (
                (sum(w in part.lower() for w in words), -n, page + 1, part)
                for page, text in enumerate(ctx.pages)
                for n, part in enumerate(text[j : j + 700] for j in range(0, len(text), 600))
            ),
            reverse=True,
        )[:1]
        if not best or not best[0][0]:
            return Step("Looked in the handout, found nothing", {"handout": "Nothing on this."})
        return Step(f"Read handout page {best[0][2]}", {"handout": best[0][3], "page": best[0][2]})


class Show(Tool):
    """Tools that only change what is on screen."""

    def __init__(self, name, what, label, action, needs_lab=True):
        self.name, self.what, self.label, self.action = name, what, label, action
        self.needs_lab = needs_lab

    def run(self, ctx, call):
        return Step(self.label, {}, [dict(self.action)])


class OpenLab(Tool):
    name = "open_lab"
    what = f"Open a lab. query is one of {', '.join(CIRCUITS)}."
    uses = ("query",)
    needs_lab = False

    def run(self, ctx, call):
        circuit = CIRCUITS.get(call.get("query"))
        if circuit is None:
            raise ValueError(f"Choose one of {', '.join(CIRCUITS)}.")
        ctx.circuit, ctx.values = circuit, circuit.settings()
        return Step(f"Opened {circuit.title}", {}, [{"lab": circuit.key}])


TOOLS = {
    t.name: t
    for t in (
        ChangePart(),
        FindValue(),
        PointAt(),
        CheckReading(),
        ReadHandout(),
        OpenLab(),
        Show("play_lesson", "Start the narrated lesson from the beginning.", "Started the lesson", {"lesson": True}),
        Show("resume_lesson", "Go on with the lesson where it stopped.", "Back to the lesson", {"lesson": "resume"}),
        Show("show_math", "Open the worked formulas.", "Opened the math", {"math": True}),
        Show("hand_signal", "Let the student be the signal with mouse or hand.", "Handed you the signal", {"source": "hand"}),
        Show("hear_it", "Play sound through the circuit.", "Opened the sound test", {"source": "voice"}),
        Show("quiz_me", "Start the spoken exam.", "Started the spoken exam", {"oral": True}),
        Show("draw_a_guess", "Let the student draw the output they expect, then compare.", "Handed you the pen", {"guess": True}),
        Show("find_the_fault", "Start the fault hunt: one hidden fault, two measurements.", "Hid a fault", {"fault": True}),
        Show("beat_the_net", "Start the student versus neural network game.", "Opened the waveform game", {"net": True}),
        Show("reset", "Put every part back to the reviewed value.", "Reset the circuit", {"reset": True}),
        Show("freeze", "Freeze the signal on screen.", "Froze the signal", {"hold": "here"}),
        Show("run", "Let a frozen signal move again.", "Let the signal run", {"play": True}),
    )
}  # fmt: skip


def run(ctx, call):
    tool = TOOLS.get(call.get("tool"))
    if tool is None:
        raise ValueError("Unknown tool.")
    if tool.needs_lab and ctx.circuit is None:
        raise ValueError("Open a lab first.")
    step = tool.run(ctx, call)
    if tool.name == "reset":
        ctx.values = ctx.circuit.settings()
    return step

"""What the tutor can do. A brain picks a tool, the server runs it, the paper shows it."""

import re
from dataclasses import dataclass, field

from . import scope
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
    missing: str = ""  # the idea this student left out last time
    scope: dict | None = None  # the settings of the practice scope while it is open
    world: object = None  # every lab and this student's record
    page: str = ""  # the page the student is on
    arrived: tuple = ()  # the place a go_to just opened, and whether it was named as a whole lab

    @property
    def facts(self):
        return self.circuit.run(self.values)["facts"] if self.circuit else {}


def nice(value, unit):
    steps = {
        "F": ((1e-6, "µ"), (1e-9, "n"), (1e-12, "p")), "H": ((1, ""), (1e-3, "m"), (1e-6, "µ")),
        "Ω": ((1e6, "M"), (1e3, "k")), "Hz": ((1e6, "M"), (1e3, "k")),
    }.get(unit, ())  # fmt: skip
    size, prefix = next(((s, p) for s, p in steps if abs(value) >= s * 0.9995), (1, ""))
    return f"{value / size:.3g} {prefix}{unit}"


class Tool:
    name = what = ""
    uses: tuple = ()
    needs_lab = True

    def run(self, ctx, call):
        raise NotImplementedError


class ChangePart(Tool):
    name = "change_part"
    what = "Set one adjustable part to a new value and run ngspice. param is its short name in adjustable, value is in base units, so 2.2 kilohms is 2200."
    uses = ("param", "value")

    def run(self, ctx, call):
        p = next((p for p in ctx.circuit.params if p.id == call.get("param")), None)
        p = p or next((q for q in ctx.circuit.params if str(call.get("param")).lower() in (q.label.lower(), q.part.lower())), None)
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
    what = "Run the highlighter over one part so the student sees what you mean. part is a name from parts."
    uses = ("part",)

    def run(self, ctx, call):
        part = call.get("part") or call.get("query")
        part = next((k for k, v in ctx.circuit.parts.items() if str(part).lower() in (k.lower(), v["name"].lower())), None)
        if part is None:
            raise ValueError("That part is not in this circuit.")
        return Step(f"Pointed at {ctx.circuit.parts[part]['name']}", {}, [{"point": part}])


class CheckReading(Tool):
    name = "check_reading"
    what = "Check a value the student says they measured. Finds common mix-ups. value is in base units."
    uses = ("value",)

    def run(self, ctx, call):
        if getattr(ctx.circuit, "generic", False):
            if ctx.world is None:
                raise ValueError("Readings of this circuit are checked on the Measure page.")
            r = ctx.world.judge(ctx.circuit.key, float(call["value"]), ctx.question)
            return Step("Compared your number with ngspice", {"reading": float(call["value"]), "verdict": "fits" if r["fits"] else "off", "meaning": r["say"]}, [{"book": [r["row"], float(call["value"])]}])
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


class ScopeMeasure(Tool):
    name = "scope_measure"
    what = (
        "Operate the practice oscilloscope: set it up and measure with cursors while the student watches. "
        "query is setup, or one measurement: " + "; ".join(f"{k}: {', '.join(m[0] for m in v)}" for k, v in scope.MEASURES.items()) + "."
    )
    uses = ("query",)

    def run(self, ctx, call):
        which = str(call.get("query") or "setup")
        plan = scope.measure(ctx.circuit, ctx.values, scope.state(ctx.scope), which)
        ctx.scope = plan["end"]
        label = "Set up the scope" if which == "setup" else f"Measured {next(m[1] for m in scope.measures(ctx.circuit) if m[0] == which).lower()} with cursors"
        return Step(label, {**plan["facts"], "scope_said": plan["say"]}, [{"scope": which}])


class ScopeSet(Tool):
    name = "scope_set"
    what = (
        "Turn one control of the practice oscilloscope. param is one of v1, v2 (volts per division), t (seconds per division), "
        "p1, p2 (position), level (trigger volts), c1, c2 (coupling), cur (cursors). value is the number. "
        "For coupling query is AC or DC, for cursors query is off, time or volts."
    )
    uses = ("param", "value", "query")

    def run(self, ctx, call):
        at = str(call.get("param"))
        value = call.get("query") if at in scope.CHOICES else call.get("value")
        if at not in scope.NAMES or value is None:
            raise ValueError(f"Choose a control: {', '.join(scope.NAMES)}.")
        return turned(ctx, at, {at: value})


def turned(ctx, at, patch):
    """One control of the scope, turned on request."""
    ctx.scope = scope.state({**scope.state(ctx.scope), **patch})
    now = ctx.scope[at]
    return Step(f"Turned {scope.NAMES[at]}", {"scope_said": scope.told(at, now)}, [{"turn": {at: now}, "at": at}])


class ScopeLook(Tool):
    name = "scope_look"
    what = "Look at the student's oscilloscope picture and say what is wrong with it, if anything."

    def run(self, ctx, call):
        w = scope.waves(ctx.circuit, ctx.values)
        wrong = scope.look(ctx.circuit, w, scope.state(ctx.scope))
        said = wrong[0]["say"] if wrong else "Nothing. You can measure with this picture."
        return Step("Looked at your screen", {"scope_said": said}, [{"glow": wrong[0]["at"]}] if wrong else [{"glow": ""}])


class Show(Tool):
    """Tools that only change what is on screen."""

    def __init__(self, name, what, label, action, needs_lab=True):
        self.name, self.what, self.label, self.action = name, what, label, action
        self.needs_lab = needs_lab

    def run(self, ctx, call):
        return Step(self.label, {}, [dict(self.action)])


class GoTo(Tool):
    name = "go_to"
    what = (
        "Open a lab or a circuit. query is its id, like 5 or 5.2, taken from labs. page is optional and opens that page. "
        "Leave query out to open another page of the circuit on screen."
    )
    uses = ("query", "page")
    needs_lab = False

    def run(self, ctx, call):
        page, query = call.get("page") or "", call.get("query")
        if page == "learn":
            page = "study"
        if not query or (ctx.world is None and query not in CIRCUITS):
            if ctx.circuit is None or not page:
                raise ValueError("Say which lab.")
            return Step(f"Opened {page}", {}, [{"mode": page}])
        if ctx.world is None:
            place, key, title = None, query, CIRCUITS[query].title
        else:
            place = ctx.world.at(query) or ctx.world.code(query)
            if place is None or not place.key:
                raise ValueError("That lab is not open for practice.")
            key, title = place.key, place.title
            ctx.arrived = (place, call.get("whole", "." not in str(query) and query != place.key))
        if ctx.circuit is not None and key == ctx.circuit.key:
            return Step(f"Opened {page}" if page else "", {}, [{"mode": page}] if page else [])
        ctx.circuit = ctx.world.circuit(place) if place else CIRCUITS[key]
        ctx.values, ctx.scope = ctx.circuit.settings(), None
        return Step(f"Opened {title}", {}, [{"lab": key, **({"page": page} if page else {})}])


TOOLS = {
    t.name: t
    for t in (
        ChangePart(),
        FindValue(),
        PointAt(),
        CheckReading(),
        ReadHandout(),
        GoTo(),
        ScopeMeasure(),
        ScopeSet(),
        ScopeLook(),
        Show("play_lesson", "Start the narrated lesson from the beginning.", "Started the lesson", {"lesson": True}),
        Show("resume_lesson", "Go on with the lesson where it stopped.", "Back to the lesson", {"lesson": "resume"}),
        Show("show_math", "Open the worked formulas.", "Opened the math", {"math": True}),
        Show("hand_signal", "Let the student be the signal with mouse or hand.", "Handed you the signal", {"source": "hand"}),
        Show("hear_it", "Play sound through the circuit.", "Opened the sound test", {"source": "voice"}),
        Show("quiz_me", "Start the spoken exam.", "Started the spoken exam", {"oral": True}),
        Show("draw_a_guess", "Let the student draw the output they expect, then compare.", "Handed you the pen", {"guess": True}),
        Show("scope_open", "Open the practice oscilloscope.", "Opened the scope", {"scope": "open"}),
        Show("scope_break", "Mess up the scope settings and let the student fix them.", "Changed some settings", {"scope": "break"}),
        Show("start_viva", "Start the lab viva: a spoken exam for two lab partners.", "Opened the lab viva", {"viva": True}),
        Show("find_the_fault", "Start the fault hunt: one hidden fault, two measurements.", "Hid a fault", {"fault": True}),
        Show("beat_the_net", "Start the student versus neural network game.", "Opened the waveform game", {"net": True}),
        Show("start_study", "Start a guided study session on the circuit on screen.", "Started a study session", {"mode": "study"}),
        Show("study_predict", "Let the student predict a change and draw it.", "Handed you the pen", {"mode": "study", "step": "predict"}),
        Show("study_explain", "Ask the student to explain this circuit.", "Your turn to explain", {"mode": "study", "step": "explain"}),
        Show("enter_reading", "Open the table where the student types readings and gets them checked.", "Opened your readings", {"mode": "measure"}),
        Show("open_prelab", "Open the questions that come before the lab.", "Opened the pre-lab", {"mode": "prelab"}),
        Show("open_report", "Open the report of this lab.", "Opened the report", {"mode": "report"}),
        Show("no_lesson_yet", "Say that only the five bench circuits have this.", "", {"untaught": True}),
        Show("reset", "Put every part back to the reviewed value.", "Reset the circuit", {"reset": True}),
        Show("freeze", "Freeze the signal on screen.", "Froze the signal", {"hold": "here"}),
        Show("run", "Let a frozen signal move again.", "Let the signal run", {"play": True}),
    )
}  # fmt: skip


def run(ctx, call):
    if call.get("tool") == "scope_turn":  # from the built-in rules only, already checked
        return turned(ctx, call["at"], call["do"])
    tool = TOOLS.get(call.get("tool"))
    if tool is None:
        raise ValueError("Unknown tool.")
    if tool.needs_lab and ctx.circuit is None:
        raise ValueError("Open a lab first.")
    step = tool.run(ctx, call)
    if tool.name == "reset":
        ctx.values = ctx.circuit.settings()
    return step

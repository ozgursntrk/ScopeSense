"""Every lab a student can open: practice and exam, with all circuits of each lab.

Five circuits have a hand-made lesson (`circuits.CIRCUITS`). Every other approved circuit gets a
`LabCircuit`, which reads its parts, sliders and waves from the netlist, so the tutor, the sliders and
the scope work there as well.
"""

import json
import re
from functools import lru_cache

import numpy as np

from .. import assignments, policy, showcase
from ..analytics import latest
from ..catalog import LIBRARY
from ..models import AssignmentProgress, Experiment, LabAssignment, Session
from ..spice import SpiceRunner, parse, scalar
from .circuits import CIRCUITS, POINTS, Circuit, Param, _period, _r
from .why import WHY

KINDS = {
    "R": "Resistor", "C": "Capacitor", "L": "Inductor", "D": "Diode", "Q": "Transistor", "M": "MOSFET",
    "E": "Op-amp", "U": "Op-amp", "V": "Supply", "I": "Current source",
}  # fmt: skip
WHAT = {
    "R": "It limits the current between {a} and {b}.",
    "C": "It stores charge between {a} and {b}. Its voltage can't jump.",
    "L": "It resists changes of the current between {a} and {b}.",
    "D": "Current can pass from {a} to {b}, not back.",
    "Q": "A small current into {b} controls a large one from {a} to {c}.",
    "M": "The voltage at {b} controls the current from {a} to {c}.",
    "E": "It moves {a} until its two inputs match, or until it runs out of supply.",
    "U": "It moves {a} until its two inputs match, or until it runs out of supply.",
    "V": "It holds {a} at a fixed voltage.",
    "I": "It pushes a fixed current.",
}
HIDDEN = {"EGAIN", "RP", "CP", "EBUF"}  # the inside of a library op-amp, not parts on the bench
DRIVE = ("source", "output", "frequency", "amplitude", "waveform")
MORE = "more"
BASICS = ("RC low-pass filter", "Resistive divider", "Diode limiter")
# Library circuits have no room for a hook line and slider ranges in their reviewed record.
EXTRA = {
    "Loaded common-emitter stage": ("How does a small wave become a big one?", [["RL", 1000, 100000], ["RE", 270, 4700], ["@amplitude", 0.01, 1]]),
    "NMOS inverter transfer": ("Why does more in mean less out?", [["RD", 100, 4700], ["@amplitude", 0.5, 3]]),
    "Bypassed amplifier design": ("What happens to slow signals?", [["CE", 1e-7, 4.7e-4], ["RL", 100, 100000], ["@frequency", 50, 1e6], ["@amplitude", 0.001, 0.05]]),
    "Differential pair with current mirror": ("What does it hear, when both sides shout?", [["RC2", 470, 10000], ["RREF", 1000, 10000], ["@amplitude", 0.001, 0.2]]),
    "BJT bias under supply ripple": ("Does noise on the supply reach the output?", [["R2", 10000, 150000], ["@amplitude", 0.01, 1]]),
    "Resistive divider": ("What does a load do to a divider?", [["R2", 100, 20000], ["R1", 100, 20000]]),
    "Diode limiter": ("Where does the top of the wave go?", [["@amplitude", 0.2, 10], ["R1", 100, 10000]]),
    "MOSFET switching and clipping": ("How hard must you push the gate?", [["RD", 100, 10000], ["@amplitude", 0.2, 1.5]]),
    "Long-tailed pair with degeneration": ("Which part keeps it linear?", [["RE1", 47, 4700], ["RE2", 47, 4700], ["@amplitude", 0.01, 2]]),
    "Closed-loop gain and bandwidth": ("What do you pay for a high gain?", [["RG", 47, 10000], ["@frequency", 50, 1e6]]),
    "Active low-pass synthesis": ("Can a filter amplify?", [["C1", 1e-9, 1e-6], ["RF", 1000, 100000], ["@frequency", 100, 100000]]),
    "Miller capacitance and bandwidth": ("Why does a tiny capacitor act so big?", [["CM", 1e-12, 1e-8], ["@frequency", 100, 1e6]]),
}  # fmt: skip


def _one_opamp(rows):
    """A library op-amp is four lines of SPICE. On the bench it is one part, U1."""
    legs = {n: pins for n, pins, _ in rows}
    if not {"EGAIN", "EBUF"} <= set(legs):
        return rows
    return [*rows, ("U1", [legs["EBUF"][0], "0", *legs["EGAIN"][2:]], "")]


def _place(node):
    return {"0": "ground", "out": "the output", "in": "the input"}.get(node, f"point {node}")


class LabCircuit(Circuit):
    """Any approved circuit. The numbers come from ngspice, the words from its parts."""

    generic = True
    drive = "in"

    def __init__(self, lab, title=""):
        cfg = lab.config
        self.key, self.pk = f"c{lab.pk}", lab.pk
        self.title, self.summary = title or lab.title, lab.summary
        hook, tune = EXTRA.get(lab.title, ("", None))
        self.question = cfg.get("hook") or hook or lab.summary
        self.net, self.cfg = lab.netlist, {k: cfg[k] for k in DRIVE if k in cfg}
        self.rows = _one_opamp(parse(self.net))
        self.source = str(self.cfg.get("source", "V1")).upper()
        self.moving = float(self.cfg.get("amplitude", 1)) > 0
        minus = next((pins[1] for name, pins, _ in self.rows if name == self.source), "0")
        self.floating = minus != "0"
        first = (lab.readings or [{}])[0]
        # "Ripple, RL = 330 Ω" and "Gain at 50 Hz" name a condition that a slider may change.
        self.first = (first.get("metric", "vpp"), re.sub(r", [\w ]+ (=|removed).*| at \d.*", "", first.get("label", "Output")))
        self.why = WHY.get(lab.title, ("", ""))
        self.params, self.parts = self._params(cfg.get("tune") or tune), self._parts()
        self.words = {p.id: self._word(p) for p in self.params}
        self.fixed = {abs(scalar(v)) for n, _, v in self.rows if n[0] in "RCLVI"} | {float(v) for v in self.cfg.values() if isinstance(v, int | float)}
        self.thoughts = [str(t) for t in cfg.get("discussion") or [] if isinstance(t, str)]

    def _params(self, tune):
        values = {n: scalar(v) for n, _, v in self.rows if n[0] in "RCL" and n not in HIDDEN}
        base = {"@amplitude": float(self.cfg.get("amplitude", 1)), "@frequency": float(self.cfg.get("frequency", 1000))}
        if not tune:
            tune = [["@amplitude", base["@amplitude"] / 5, base["@amplitude"] * 2], ["@frequency", base["@frequency"] / 10, base["@frequency"] * 10]] if self.moving else []
            tune += [[n, v / 10, v * 10] for n, v in values.items() if v > 0][: 4 - len(tune)]
        found = []
        for name, low, high in tune:
            if name == "@amplitude":
                found.append(Param("amplitude", "Input peak", "V", low, high, base[name], self.source))
            elif name == "@frequency":
                found.append(Param("frequency", "Frequency", "Hz", low, high, base[name], self.source))
            elif name in values:
                now = _r(values[name], 6)
                found.append(Param(name.lower(), name, {"R": "Ω", "C": "F", "L": "H"}[name[0]], min(low, now), max(high, now), now, name))
        return tuple(found[:4])

    def _parts(self):
        parts = {}
        for name, pins, model in self.rows:
            if name in HIDDEN:
                continue
            a, b, c = ([_place(p) for p in pins] + ["", ""])[:3]
            if name == self.source and self.moving:
                parts[name] = {"name": f"Signal source {name}", "is": "The signal you feed in."}
                continue
            if model.upper().startswith("DZ"):
                parts[name] = {"name": f"Zener diode {name}", "is": f"It holds a steady voltage between {b} and {a}, as long as some current is left for it."}
                continue
            parts[name] = {"name": f"{KINDS[name[0]]} {name}", "is": WHAT[name[0]].format(a=a, b=b, c=c)}
        parts["out"] = {"name": "Output", "is": "The point the lab asks you to measure, against ground."}
        return parts

    @staticmethod
    def _word(p):
        if p.id == "amplitude":
            return r"input|amplitude|peak|signal"
        if p.id == "frequency":
            return r"frequen|hertz|\bhz\b"
        letters = " ?".join(re.escape(ch) for ch in p.id)
        kind = {"R": r"|resist", "C": r"|capacit", "L": r"|induct"}[p.label[0]]
        return rf"\b{letters}\b{kind}"

    def run(self, values=None):
        s = self.settings(values)
        return _solve(self.net, json.dumps(self.cfg, sort_keys=True), tuple(sorted(s.items())), self.first)

    @property
    def handy(self):
        """Can a hand be the signal? Only where the output depends on the input of this moment, not on the past."""
        return self.moving and not any(n[0] in "CL" for n, _, _ in self.rows if n not in HIDDEN)

    def sweep(self, values):
        """Every node for every input voltage, from one very slow ngspice ramp."""
        s = self.settings(values)
        far = next((min(p.high, 3 * p.nominal) for p in self.params if p.id == "amplitude"), self.cfg.get("amplitude", 1))
        cfg = {**self.cfg, "amplitude": max(far, s.get("amplitude", 0)), "frequency": 1, "waveform": "triangle"}
        items = tuple(sorted((k, v) for k, v in s.items() if k not in ("amplitude", "frequency")))
        return _sweep(self.net, json.dumps(cfg, sort_keys=True), items)

    def chips(self):
        """Three things worth asking here, built from the parts."""
        turn = self.params[0] if self.params else None
        what = next((n for n in self.parts if n[0] in "QMUEDC"), next(iter(self.parts)))
        name = turn and (turn.label if turn.label.isupper() or turn.label[-1].isdigit() else f"the {turn.label.lower()}")
        return ["What does this circuit do?", *([f"Double {name}"] if turn else []), {"label": f"What does {what} do?", "ask": f"What does {self.parts[what]['name']} do here?"}]

    def describe(self):
        return {
            **super().describe(),
            "chips": self.chips(),
            "handy": self.handy,
            "generic": True,
            "moving": self.moving,
            "source": self.source,
            "wave": self.cfg.get("waveform", "sine"),
            "hertz": self.cfg.get("frequency", 1000),
            "elements": [[n, pins, v, scalar(v) if n[0] in "RCLVI" else None] for n, pins, v in self.rows if n not in HIDDEN],
        }


def solve_with(circuit, change):
    """A run with part values no slider reaches, for the written questions."""
    s = circuit.settings({k: v for k, v in change.items() if k in {p.id for p in circuit.params}})
    return _solve(circuit.net, json.dumps(circuit.cfg, sort_keys=True), tuple(sorted({**s, **change}.items())), circuit.first)


def _with(net, change):
    return "\n".join(" ".join([n, *pins, repr(change[n.lower()]) if n.lower() in change else v]) for n, pins, v in parse(net))


@lru_cache(maxsize=128)
def _sweep(net, config, items):
    sim = SpiceRunner(every=True).run(_with(net, dict(items)), json.loads(config))
    drive, out = np.asarray(sim["drive"])[:, 1], np.asarray(sim["wave"])[:, 1]
    order, grid = np.argsort(drive, kind="stable"), np.linspace(drive.min(), drive.max(), 81)
    read = lambda w: np.interp(grid, drive[order], np.asarray(w)[order]).round(4).tolist()  # noqa: E731
    return {"from": float(grid[0]), "to": float(grid[-1]), "out": read(out), "nodes": {n: read(w) for n, w in sim["everywhere"].items()}}


@lru_cache(maxsize=512)
def _solve(net, config, items, first):
    cfg, change = json.loads(config), dict(items)
    for name in ("amplitude", "frequency"):
        if name in change:
            cfg[name] = change.pop(name)
    changed = _with(net, change)
    sim = SpiceRunner(every=True).run(changed, cfg)
    vin, out = _period(sim["drive"]), _period(sim["wave"])
    a = float(cfg.get("amplitude", 1))
    facts = {
        "output_vpp": _r(sim["vpp"]),
        "output_mean": _r(sim["offset"]),
        "output_rms": _r(sim["rms"]),
        "output_peak": _r(max(out.max(), -out.min())),
        "output_low": _r(out.min()),
        "output_at_rest_v": _r(sim["dc"]),
    }
    if a:
        facts |= {"input_peak": _r(a), "input_vpp": _r(2 * a), "frequency_hz": _r(sim["frequency"])}
        if sim["gain"] > -80:
            facts |= {"gain_db": _r(sim["gain"], 3), "gain_times": _r(10 ** (sim["gain"] / 20), 3), "phase_deg": _r(sim["phase"], 3)}
    facts |= {f"rest_{n}_v": _r(v) for n, v in sim["nodes"].items() if n != cfg.get("output") and abs(v) > 1e-3}
    facts |= {f"{d['name'].lower()}_region": d["region"] for d in sim["ee"]["devices"]}
    level = {n: float(np.mean(w)) for n, w in sim["everywhere"].items()} | {"0": 0.0}
    for n, pins, v in parse(changed):  # the average current in every resistor, by Ohm's law on ngspice's voltages
        if n[0] == "R" and n not in HIDDEN and pins[0] in level and pins[1] in level and scalar(v) > 0:
            facts[f"current_in_{n.lower()}_ma"] = _r(abs(level[pins[0]] - level[pins[1]]) / scalar(v) * 1000, 3)
    band = sim.get("band") or {}
    facts |= {f"half_power_{k}_hz": _r(band[k], 3) for k in ("low", "high") if isinstance(band.get(k), int | float)}
    metric, label = first
    unit = {"vpp": "Vpp", "gain": "dB", "phase": "°", "frequency": "Hz"}.get(metric, "V")
    return {
        "period": 1 / sim["frequency"],
        "in": vin.round(6).tolist(),
        "out": out.round(6).tolist(),
        "i": [0.0] * POINTS,
        "nodes": {n: w[256:512:4].round(4).tolist() for n, w in sim["everywhere"].items()},
        "twice": sim["signal_hz"] > 1.5 * sim["frequency"],
        "facts": facts,
        "headline": {"label": label, "value": _r(sim[metric], 3), "unit": unit},
    }


def generator(lab):
    """How to set the signal generator for this circuit, in words."""
    cfg = lab.config
    peak, name = float(cfg.get("amplitude", 1)), str(cfg.get("source", "V1")).upper()
    level = next((scalar(v) for n, _, v in parse(lab.netlist) if n == name), 0)
    if not peak:
        return ""
    wave = cfg.get("waveform", "sine")
    size = f"{peak * 1000:.4g} mV" if peak < 0.1 else f"{peak:.4g} V"
    hertz = float(cfg.get("frequency", 1000))
    often = f"{hertz / 1000:.4g} kHz" if hertz >= 1000 else f"{hertz:.4g} Hz"
    if name != "V1":  # a wiggle on a supply, not a generator
        return f"Signal: a {wave} of {size} peak at {often}, on top of {level:.4g} V."
    return f"Generator: {wave}, {often}, {size} peak" + (f", offset {level:.4g} V." if level else ".")


@lru_cache(maxsize=128)
def sketch(net):
    """The server's own schematic, for a circuit the student app has no drawing of."""
    from ..schematic import svg

    try:
        return svg(net)
    except ValueError:
        return ""


@lru_cache(maxsize=256)
def _build(pk, updated, title):
    return LabCircuit(Experiment.objects.get(pk=pk), title)


def circuit_for(key, lab):
    """The hand-made circuit for this key, or the general one. Shared between requests."""
    return CIRCUITS.get(key) or _build(lab.pk, lab.updated, getattr(lab, "shown_as", ""))


# ---- what is open for whom


def _tick(session):
    """How many readings this student has, and how many of them fit."""
    rows = latest(session) if session else {}
    return len(rows), sum(r["status"] == "inside" for r in rows.values())


def shelves(user, light=False):
    """All labs of a student: (lab id, assignment or None, policy, [(experiment, section or None)]).

    `light` leaves the stored waves in the database. Exploring only needs the netlist.
    """
    found, taken = [], set()
    for a in assignments.allowed_assignments(user).order_by("pk"):
        rows = a.sections.filter(incomplete_reason="").exclude(experiment__simulation={}).select_related("experiment__author").order_by("order", "id")
        rows = [(s.experiment, s) for s in (rows.defer("experiment__simulation") if light else rows)]
        if rows and not (a.archived and _replaced(a)):
            found.append((f"a{a.pk}", a, policy.effective_policy(a), rows))
            taken |= {e.netlist.strip() for e, _ in rows}
    alone = Experiment.objects.filter(published=True, grouped=False).exclude(simulation={}).select_related("author").order_by("pk")
    used = set(Session.objects.filter(student=user, entries__isnull=False).values_list("lab_id", flat=True))
    locked = _under_exam(found, user)
    alone = [
        e for e in (alone.defer("simulation") if light else alone)
        if not e.config.get("archived") and e.netlist.strip() not in locked and (e.pk in used or e.netlist.strip() not in taken)
    ]  # fmt: skip
    policies = {e.pk: policy.effective_policy(e) for e in alone}
    first = [e for e in alone if policies[e.pk]["mode"] == "exam" or e.title == BASICS[0] or e.title not in _seeded()]
    named = {e.title: e for e in reversed(first)}  # a second copy, like an import, goes to the other circuits with its record
    first = [e for e in first if named[e.title] is e or policies[e.pk]["mode"] == "exam"]
    rest = [e for e in alone if e not in first]
    single = [(f"e{e.pk}", None, policies[e.pk], [(e, None)]) for e in first]
    more = [(MORE, None, policies[rest[0].pk], [(e, None) for e in rest])] if rest else []
    return [*single, *found, *more]


def _under_exam(shelf, user):
    """Circuits of an exam this student has not handed in yet. Practice on them waits until then."""
    handed_in = set(AssignmentProgress.objects.filter(student=user, submitted_at__isnull=False).values_list("assignment_id", flat=True))
    return {
        e.netlist.strip() for _, a, pol, rows in shelf for e, _ in rows
        if pol["mode"] == "exam" and not pol["results_released"] and not (a and a.pk in handed_in)
    }  # fmt: skip


def _replaced(assignment):
    """An old version, after the instructor published a new one of the same lab."""
    newer = LabAssignment.objects.filter(author=assignment.author, published=True).values_list("config", flat=True)
    return any(c.get("revision_of") == assignment.pk for c in newer)


@lru_cache(maxsize=1)
def _seeded():
    return {i["title"] for i in LIBRARY.values()} | set(BASICS)


def keys(shelf, user):
    """One key per open practice circuit. The five taught circuits keep their names."""
    found, locked = {}, _under_exam(shelf, user)
    done = set(Session.objects.filter(student=user, submitted_at__isnull=False).values_list("lab_id", flat=True))
    for _, _, pol, rows in shelf:
        if not (pol["allow_exploration"] and pol["results_released"]):
            continue
        for lab, section in rows:
            if lab.netlist.strip() in locked or lab.pk in done:
                continue
            lab.shown_as = section.title if section else lab.title
            name = showcase.bench_key(lab)
            found[name if name in CIRCUITS and name not in found else f"c{lab.pk}"] = lab
    return found


def open_circuits(user):
    """What the tutor may explore with this student. Exams and submitted work never appear here."""
    return keys(shelves(user, light=True), user)


def _thin(wave):
    return [_r(v, 3) for v in np.asarray(wave)[::4]]


def _preview(lab):
    """One period for the running strip on the home screen, from the stored simulation."""
    sim = lab.simulation
    if not sim.get("drive") or not sim.get("wave"):
        return None
    vin, out = _period(sim["drive"]), _period(sim["wave"])
    mid = (out.max() + out.min()) / 2
    if np.ptp(out) < 0.4 * abs(mid) and not re.search(r"^D", lab.netlist, re.M):  # a small signal on a big steady voltage: show the signal
        out = out - mid
    top = [max(float(np.abs(w).max()), 1e-9) for w in (vin, out)]
    return {"in": _thin(vin / top[0]), "out": _thin(out / top[1])} if np.ptp(out) > 1e-6 else {"in": [0.0] * 64, "out": [0.6] * 64}


def home(user):
    """Everything on the first screen."""
    shelf = shelves(user)
    open_now = {lab.pk: k for k, lab in keys(shelf, user).items()}
    sessions = {s.lab_id: s for s in Session.objects.filter(student=user).prefetch_related("entries")}
    labs, locked = [], _under_exam(shelf, user)
    alone = {rows[0][0].title for lab_id, a, _, rows in shelf if a is None and lab_id != MORE}
    for lab_id, a, pol, rows in shelf:
        hidden = pol["mode"] == "exam" and not pol["results_released"] and pol["hide_expected"]
        circuits = []
        for n, (lab, section) in enumerate(rows, 1):
            s = sessions.get(lab.pk)
            done, right = _tick(s)
            key, closed = open_now.get(lab.pk), pol["mode"] != "exam" and lab.netlist.strip() in locked
            circuits.append({
                "n": n, "id": lab.pk, "section": section and section.pk,
                "title": (section and section.title) or lab.title + (" (2)" if lab_id == MORE and lab.title in alone else ""),
                "hook": CIRCUITS[key].question if key in CIRCUITS else lab.config.get("hook") or EXTRA.get(lab.title, (lab.summary,))[0],
                "course": lab.config.get("course", ""),
                "key": key, "taught": key in CIRCUITS,
                "count": len(lab.readings), "asks": bool(lab.questions or lab.config.get("discussion")), "done": done, "right": None if hidden else right,
                "preview": None if hidden or closed else _preview(lab), "closed": closed, "last": s.updated if s else None,
            })  # fmt: skip
        progress = a and a.progress_entries.filter(student=user).first()
        sent = progress.submitted_at if progress else sessions[rows[0][0].pk].submitted_at if a is None and rows[0][0].pk in sessions else None
        labs.append({
            "id": lab_id, "assignment": a and a.pk,
            "title": a.title if a else "More circuits" if lab_id == MORE else rows[0][0].title,
            "number": a.config.get("number", "") if a else "",
            "summary": a.summary if a else "Labs from other courses, and the basics." if lab_id == MORE else rows[0][0].summary,
            "mode": pol["mode"], "policy": policy.public_policy(pol), "released": pol["results_released"],
            "submitted_at": sent, "circuits": circuits,
            "count": sum(c["count"] for c in circuits), "done": sum(c["done"] for c in circuits),
        })  # fmt: skip
    return labs

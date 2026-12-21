"""General-purpose electrical sanity checks for ScopeSense circuits.

This engine complements the structural checks in ``lab.electrical`` and the
solver-side EE diagnostics in ``lab.spice``.  It focuses on the gap between
"ngspice converged" and "the schematic is electrically sensible": floating
wires, missing DC bias/return paths, shorted parts, disconnected transistor
terminals, suspicious BJT/MOSFET orientation, op-amp feedback/input problems,
supply polarity, wrong measurement points and physically implausible
simulation results.

Findings are split into two severities:

* ``error``    — a definite electrical/topological fault;
* ``warning``  — a suspicious condition that needs engineering review.

Valid comparator, oscillator, current-source, open-collector/open-drain and
intentional clipping topologies are deliberately not classified as errors.
The engine diagnoses only; it never rewrites pins automatically.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict

from .spice import MODELS, parse, scalar

GROUND = "0"


def _numeric(value):
    if value is None or str(value).strip() in ("", "?"):
        return None
    try:
        number = scalar(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _device_kind(name):
    return name[0].upper()


def _pins_for(device):
    """Return [(pin_role, node), ...] with explicit roles for each device kind."""
    name, nodes, _ = device
    kind = _device_kind(name)
    if kind in ("R", "C", "L", "D", "V", "I"):
        return [("a", nodes[0]), ("b", nodes[1])]
    if kind == "Q":
        return [("c", nodes[0]), ("b", nodes[1]), ("e", nodes[2])]
    if kind == "M":
        return [("d", nodes[0]), ("g", nodes[1]), ("s", nodes[2]), ("b", nodes[3])]
    if kind == "E":
        return [
            ("out", nodes[0]),
            ("ref", nodes[1]),
            ("plus", nodes[2]),
            ("minus", nodes[3]),
        ]
    return []


def _issue(code, message, severity, category, *, component=None, nodes=None, pin=None):
    item = {
        "code": code,
        "message": str(message),
        "severity": severity if severity in ("error", "warning") else "warning",
        "category": category,
    }
    if component:
        item["component"] = str(component)
    if pin:
        item["pin"] = str(pin)
    if nodes:
        item["nodes"] = [str(n) for n in nodes]
    return item


class _Context:
    def __init__(self, rows):
        self.rows = rows
        self.devices = {name.upper(): (name.upper(), nodes, value) for name, nodes, value in rows}
        self.node_pins = defaultdict(list)
        self.all_nodes = set()
        self.node_values = {}
        self.potentials = {}
        self.potential_sources = {}
        self.val_conflicts = []
        self.adj = defaultdict(set)  # passive DC (R/L) adjacency for rail tendencies
        self.feedback_adj = defaultdict(set)  # component connectivity for feedback paths
        for name, nodes, value in rows:
            uname = name.upper()
            self.node_values[uname] = value
            for role, node in _pins_for((uname, nodes, value)):
                self.node_pins[node].append((uname, role))
                self.all_nodes.add(node)
            kind = _device_kind(uname)
            if kind in ("R", "L"):
                self.adj[nodes[0]].add(nodes[1])
                self.adj[nodes[1]].add(nodes[0])
            if kind in ("R", "L", "C", "D", "Q", "M", "I"):
                # Used only for feedback paths; voltage sources and ground are
                # handled separately so ground does not fake a feedback loop.
                if kind == "Q":
                    pairs = [(nodes[0], nodes[1]), (nodes[1], nodes[2])]
                elif kind == "M":
                    pairs = [(nodes[0], nodes[1]), (nodes[1], nodes[2])]
                else:
                    pairs = [(nodes[0], nodes[1])]
                for a, b in pairs:
                    if a != GROUND and b != GROUND:
                        self.feedback_adj[a].add(b)
                        self.feedback_adj[b].add(a)
        self._collect_potentials()

    def _collect_potentials(self):
        self.potentials = {}
        self.potential_sources = {}
        self.val_conflicts = []
        for name, nodes, value in self.rows:
            if _device_kind(name) != "V":
                continue
            number = _numeric(value)
            if number is None:
                continue
            a, b = nodes[0], nodes[1]
            if a == b:
                continue
            if a == GROUND and b != GROUND:
                node, potential = b, -number
            elif b == GROUND and a != GROUND:
                node, potential = a, number
            else:
                continue
            previous = self.potentials.get(node)
            if previous is not None and not math.isclose(
                previous, potential, rel_tol=1e-9, abs_tol=1e-9
            ):
                self.val_conflicts.append((node, previous, potential, name))
            self.potentials[node] = potential
            self.potential_sources[node] = name.upper()

    def supply_nodes(self, sign):
        return {
            node
            for node, value in self.potentials.items()
            if (value > 0.05 if sign > 0 else value < -0.05)
        }

    def has_ideal_opamp(self):
        return any(_device_kind(name) == "E" for name, _, _ in self.rows)

    def tendency(self, node):
        """Reachable DC rail tendency through R/L paths, stopping at sources."""
        if node == GROUND:
            return {"ground"}
        if node in self.potentials:
            value = self.potentials[node]
            if value > 0.05:
                return {"positive"}
            if value < -0.05:
                return {"negative"}
            return {"zero_source"}
        seen = {node}
        queue = [node]
        outcome = set()
        while queue:
            current = queue.pop()
            if current == GROUND:
                outcome.add("ground")
                continue
            if current in self.potentials:
                value = self.potentials[current]
                if value > 0.05:
                    outcome.add("positive")
                elif value < -0.05:
                    outcome.add("negative")
                else:
                    outcome.add("zero_source")
                continue
            for neighbour in self.adj.get(current, ()):
                if neighbour not in seen:
                    seen.add(neighbour)
                    queue.append(neighbour)
        return outcome

    @staticmethod
    def _positive_only(tendency):
        return "positive" in tendency and not (tendency & {"ground", "negative", "zero_source"})

    @staticmethod
    def _low_only(tendency):
        return bool(tendency & {"ground", "negative"}) and not (
            tendency & {"positive", "zero_source"}
        )

    def node_neighbours(self, node):
        return self.node_pins.get(node, [])

    def node_has_dc_neighbour(self, node, own_pin_owner, *, allow_capacitors=False):
        """True if node has a non-capacitive neighbour other than own device."""
        for device_name, role in self.node_pins.get(node, []):
            if device_name == own_pin_owner:
                continue
            kind = _device_kind(device_name)
            if kind == "C" and not allow_capacitors:
                continue
            return True
        return False


def _add(issues, seen, item):
    key = (item.get("code"), item.get("message"), item.get("component"), item.get("pin"))
    if key in seen:
        return
    seen.add(key)
    issues.append(item)


def _existing_wiring_findings(netlist_text, issues, seen):
    if not isinstance(netlist_text, str) or not netlist_text.strip():
        return
    try:
        from .experiment_cases import wiring_warnings

        messages = wiring_warnings(netlist_text)
    except (TypeError, ValueError, KeyError, AttributeError, IndexError):
        return
    for message in messages or []:
        text = str(message)
        lower = text.lower()
        severity = "warning"
        category = "existing_check"
        if "is open." in lower:
            severity, category = "error", "open_connection"
        elif "inputs share node" in lower or "bridges both inputs" in lower:
            severity, category = "error", "opamp"
        elif "has its two inputs shorted" in lower:
            severity, category = "warning", "opamp"
        elif "share all three nodes" in lower:
            severity, category = "error", "bjt"
        elif "is shorted between" in lower:
            severity, category = "error", "shorted_element"
        elif "outer terminals tied together" in lower:
            severity, category = "error", "shorted_element"
        elif "has both terminals on" in lower:
            severity, category = "warning", "shorted_element"
        elif "no dc return path" in lower:
            severity, category = "warning", "dc_bias"
        elif "parallel to ground" in lower:
            severity, category = "warning", "dc_bias"
        component = ""
        if lower.startswith("check "):
            match = re.match(r"Check ([A-Za-z][A-Za-z0-9_]*)", text)
            component = match.group(1) if match else ""
        else:
            match = re.match(r"([A-Za-z][A-Za-z0-9_]*)", text)
            component = match.group(1) if match else ""
        nodes = []
        for pattern in (
            r"pin ([A-Za-z0-9_]+) is open",
            r"at ([A-Za-z0-9_]+)\. No DC return",
            r"inputs share node ([A-Za-z0-9_]+)",
            r"shorted between ([A-Za-z0-9_]+) and ([A-Za-z0-9_]+)",
            r"both terminals on ([A-Za-z0-9_]+)",
        ):
            found = re.search(pattern, text, flags=re.IGNORECASE)
            if found:
                for group in found.groups():
                    if group.lower() not in {node.lower() for node in nodes}:
                        nodes.append(group.lower())
                break
        _add(
            issues,
            seen,
            _issue(
                "existing_warning",
                text,
                severity,
                category,
                component=component or None,
                nodes=nodes or None,
            ),
        )


def _check_floating(rows, ctx, issues, seen):
    for node in sorted(ctx.all_nodes):
        if node == GROUND:
            continue
        pins = ctx.node_pins.get(node, [])
        if len(pins) != 1:
            continue
        device_name, role = pins[0]
        kind = _device_kind(device_name)
        if kind == "E" and role in ("out", "plus", "minus"):
            # Existing wiring_warnings already reports open op-amp signal pins;
            # open-collector/open-drain outputs are legitimate externally
            # loaded patterns.
            continue
        if (kind == "Q" and role == "c") or (kind == "M" and role == "d"):
            continue
        value = ctx.node_values.get(device_name.upper())
        number = _numeric(value)
        if (
            kind == "V"
            and ctx.has_ideal_opamp()
            and number is not None
            and abs(number) >= 0.05
        ):
            # Standalone rail metadata for an ideal 3-pin op-amp has no power
            # pins to attach to; spice._opamp_rails uses it for clipping.  A
            # zero-volt signal source with an open load is still a real fault.
            other = [
                n
                for n in ctx.devices.get(device_name.upper(), ("", [], ""))[1]
                if n != node
            ]
            if other == [GROUND] or other == ["0"]:
                continue
        _add(
            issues,
            seen,
            _issue(
                "floating_node",
                f"Floating node '{node}' connects only to {device_name}.{role}; "
                "the wire is open or the return/load path is missing.",
                "error",
                "open_connection",
                component=device_name,
                nodes=[node],
                pin=role,
            ),
        )


def _check_shorts_and_commons(rows, ctx, issues, seen):
    for name, nodes, value in rows:
        name = name.upper()
        kind = _device_kind(name)
        number = _numeric(value)
        # Same-node two-terminal bypasses and tied Q/M outer terminals are
        # already reported by lab.electrical.check_rows via wiring_warnings.
        if kind == "R" and number is not None and number == 0:
            _add(
                issues,
                seen,
                _issue(
                    "zero_ohm_resistor",
                    f"{name} is a zero-ohm link between '{nodes[0]}' and '{nodes[1]}'; "
                    "verify this is an intentional jumper/current-sense resistor.",
                    "warning",
                    "shorted_element",
                    component=name,
                    nodes=list(nodes[:2]),
                ),
            )
        if kind == "Q":
            c, b, e = nodes
            if b == e and c != e:
                _add(
                    issues,
                    seen,
                    _issue(
                        "bjt_be_shorted",
                        f"{name} base and emitter both connect to node '{b}'; "
                        "base-emitter bias is shorted.",
                        "error",
                        "shorted_element",
                        component=name,
                        nodes=[b],
                    ),
                )
        if kind == "M":
            d, g, s, bulk = nodes
            if g == s and g != d:
                _add(
                    issues,
                    seen,
                    _issue(
                        "mosfet_gate_at_source",
                        f"{name} gate and source are both on node '{g}'; an enhancement "
                        "MOSFET is held off (verify whether this is intentional).",
                        "warning",
                        "mosfet",
                        component=name,
                        nodes=[g],
                    ),
                )
        if kind == "E":
            out, _ref, plus, minus = nodes
            if out == GROUND:
                _add(
                    issues,
                    seen,
                    _issue(
                        "opamp_output_shorted",
                        f"{name} output is tied directly to ground node 0.",
                        "error",
                        "opamp",
                        component=name,
                        nodes=[GROUND],
                    ),
                )
            elif out in ctx.potentials and abs(ctx.potentials[out]) > 0.05:
                _add(
                    issues,
                    seen,
                    _issue(
                        "opamp_output_at_supply",
                        f"{name} output node '{out}' is tied directly to a voltage-source rail; "
                        "the output is clamped/shorted to a supply.",
                        "error",
                        "opamp",
                        component=name,
                        nodes=[out],
                    ),
                )

    # Conflicting ideal voltage sources on the same node.
    for node, first, second, source in sorted(ctx.val_conflicts, key=lambda item: str(item[0])):
        _add(
            issues,
            seen,
            _issue(
                "conflicting_supply",
                f"Conflicting ideal voltage sources drive node '{node}' to different "
                f"potentials ({first:g} V and {second:g} V; check {source}).",
                "error",
                "supply",
                component=source,
                nodes=[node],
            ),
        )


def _check_bias_paths(rows, ctx, issues, seen):
    for name, nodes, _value in rows:
        name = name.upper()
        kind = _device_kind(name)
        if kind == "Q":
            c, b, e = nodes
            if b != GROUND and not ctx.node_has_dc_neighbour(b, name):
                _add(
                    issues,
                    seen,
                    _issue(
                        "missing_bias_path",
                        f"{name} base node '{b}' has no DC bias/return path "
                        "(only capacitive coupling or the transistor itself).",
                        "error",
                        "dc_bias",
                        component=name,
                        nodes=[b],
                        pin="b",
                    ),
                )
            if e != GROUND and not ctx.node_has_dc_neighbour(e, name):
                _add(
                    issues,
                    seen,
                    _issue(
                        "missing_dc_return",
                        f"{name} emitter node '{e}' has no DC return path "
                        "(only capacitive coupling); check the emitter resistor/tail source.",
                        "error",
                        "dc_bias",
                        component=name,
                        nodes=[e],
                        pin="e",
                    ),
                )
        elif kind == "M":
            d, g, s, bulk = nodes
            if g != GROUND and not ctx.node_has_dc_neighbour(g, name):
                _add(
                    issues,
                    seen,
                    _issue(
                        "missing_gate_bias",
                        f"{name} gate node '{g}' has no DC bias path; the insulated gate "
                        "is floating or only capacitively coupled.",
                        "error",
                        "dc_bias",
                        component=name,
                        nodes=[g],
                        pin="g",
                    ),
                )
            if s != GROUND and not ctx.node_has_dc_neighbour(s, name):
                _add(
                    issues,
                    seen,
                    _issue(
                        "missing_dc_return",
                        f"{name} source node '{s}' has no DC return path "
                        "(only capacitive coupling); check source resistor/tail.",
                        "error",
                        "dc_bias",
                        component=name,
                        nodes=[s],
                        pin="s",
                    ),
                )
            if bulk != GROUND and not ctx.node_has_dc_neighbour(bulk, name):
                _add(
                    issues,
                    seen,
                    _issue(
                        "mosfet_bulk_unconnected",
                        f"{name} bulk/body node '{bulk}' has no DC connection to a "
                        "source or supply rail.",
                        "error",
                        "mosfet",
                        component=name,
                        nodes=[bulk],
                        pin="b",
                    ),
                )



def _check_bjt_orientation(rows, ctx, issues, seen):
    for name, nodes, value in rows:
        name = name.upper()
        if _device_kind(name) != "Q":
            continue
        c, b, e = nodes
        model = str(value or "").upper()
        npn = "PNP" not in model
        t_c, t_e = ctx.tendency(c), ctx.tendency(e)
        p_c = ctx.potentials.get(c)
        p_e = ctx.potentials.get(e)
        reverse = False
        if npn:
            if ctx._low_only(t_c) and ctx._positive_only(t_e):
                reverse = True
            if p_c is not None and p_e is not None and p_c < p_e - 0.05:
                reverse = True
        else:
            if ctx._low_only(t_e) and ctx._positive_only(t_c):
                reverse = True
            if p_c is not None and p_e is not None and p_e < p_c - 0.05:
                reverse = True
            if (
                p_e is not None
                and p_e < -0.05
                and ("ground" in t_c or "positive" in t_c)
                and not ctx._positive_only(t_e)
            ):
                reverse = True
        if reverse:
            _add(
                issues,
                seen,
                _issue(
                    "bjt_reversed_bias",
                    f"{name} ({model or 'BJT'}) collector/emitter connections look reversed: "
                    f"collector at '{c}' and emitter at '{e}' have opposite rail tendencies. "
                    "Verify C-B-E pin order; no automatic pin swap was applied.",
                    "warning",
                    "bjt",
                    component=name,
                    nodes=[c, e],
                ),
            )


def _check_mosfet(rows, ctx, issues, seen):
    for name, nodes, value in rows:
        name = name.upper()
        if _device_kind(name) != "M":
            continue
        d, g, s, bulk = nodes
        model = str(value or "").upper()
        model_text = MODELS.get(model, "")
        pmos = "PMOS" in model_text.upper() or model == "MP"
        t_d, t_s = ctx.tendency(d), ctx.tendency(s)
        reverse = False
        if pmos:
            if ctx._low_only(t_s) and ctx._positive_only(t_d):
                reverse = True
        else:
            if ctx._low_only(t_d) and ctx._positive_only(t_s):
                reverse = True
        if reverse:
            _add(
                issues,
                seen,
                _issue(
                    "mosfet_reversed_ds",
                    f"{name} ({model or 'MOSFET'}) drain/source orientation looks reversed: "
                    f"drain at '{d}' and source at '{s}' have the wrong rail tendencies. "
                    "Verify D-G-S pin order; no automatic pin swap was applied.",
                    "warning",
                    "mosfet",
                    component=name,
                    nodes=[d, s],
                ),
            )
        if bulk == g or (bulk == d and bulk != s):
            _add(
                issues,
                seen,
                _issue(
                    "mosfet_bulk_wrong_node",
                    f"{name} bulk/body is tied to node '{bulk}' instead of its source/rail; "
                    "verify body-diode polarity.",
                    "warning",
                    "mosfet",
                    component=name,
                    nodes=[bulk],
                    pin="b",
                ),
            )
        if bulk != s:
            p_bulk = ctx.potentials.get(bulk)
            p_s = ctx.potentials.get(s)
            t_bulk = ctx.tendency(bulk)
            if p_bulk is not None and p_s is not None:
                if not pmos and p_bulk > p_s + 0.05:
                    _add(
                        issues,
                        seen,
                        _issue(
                            "mosfet_bulk_forward_bias",
                            f"{name} NMOS bulk is at {p_bulk:g} V while source is at "
                            f"{p_s:g} V; the bulk-source diode may be forward-biased.",
                            "warning",
                            "mosfet",
                            component=name,
                            nodes=[bulk, s],
                            pin="b",
                        ),
                    )
                if pmos and p_bulk < p_s - 0.05:
                    _add(
                        issues,
                        seen,
                        _issue(
                            "mosfet_bulk_forward_bias",
                            f"{name} PMOS bulk is at {p_bulk:g} V while source is at "
                            f"{p_s:g} V; the bulk-source diode may be forward-biased.",
                            "warning",
                            "mosfet",
                            component=name,
                            nodes=[bulk, s],
                            pin="b",
                        ),
                    )
            elif not pmos and ctx._positive_only(t_bulk) and ctx._low_only(t_s):
                _add(
                    issues,
                    seen,
                    _issue(
                        "mosfet_bulk_forward_bias",
                        f"{name} NMOS bulk reaches a positive rail while the source is on "
                        f"a ground/negative rail; verify bulk-source connection.",
                        "warning",
                        "mosfet",
                        component=name,
                        nodes=[bulk, s],
                        pin="b",
                    ),
                )
            elif pmos and ctx._low_only(t_bulk) and ctx._positive_only(t_s):
                _add(
                    issues,
                    seen,
                    _issue(
                        "mosfet_bulk_forward_bias",
                        f"{name} PMOS bulk reaches a ground/negative rail while the source "
                        "is on a positive rail; verify bulk-source connection.",
                        "warning",
                        "mosfet",
                        component=name,
                        nodes=[bulk, s],
                        pin="b",
                    ),
                )


def _feedback_path(ctx, start, target, *, avoid_ground=True):
    if start == target:
        return True
    if start == GROUND or target == GROUND:
        return False
    seen = {start}
    queue = [start]
    while queue:
        current = queue.pop()
        for neighbour in ctx.feedback_adj.get(current, ()):
            if avoid_ground and neighbour == GROUND:
                continue
            if neighbour == target:
                return True
            if neighbour not in seen:
                seen.add(neighbour)
                queue.append(neighbour)
    return False


def _check_opamp(rows, ctx, issues, seen):
    existing_messages = " ".join(
        str(item.get("message", "")).lower() for item in issues if item.get("code") == "existing_warning"
    )
    for name, nodes, _value in rows:
        name = name.upper()
        if _device_kind(name) != "E":
            continue
        out, _ref, plus, minus = nodes
        # plus==minus is already reported by experiment_cases.wiring_warnings;
        # direct unity-gain/positive feedback connections are handled below.

        neg_path = _feedback_path(ctx, out, minus)
        pos_path = _feedback_path(ctx, out, plus)
        if pos_path and not neg_path:
            _add(
                issues,
                seen,
                _issue(
                    "opamp_positive_feedback",
                    f"{name} has feedback from output '{out}' only to the non-inverting (+) "
                    "input; verify a comparator/Schmitt topology versus reversed inputs "
                    "(no negative feedback path to the inverting input).",
                    "warning",
                    "opamp",
                    component=name,
                    nodes=[out, plus],
                ),
            )
        # A two-terminal part directly bridging the two differential inputs
        # with no output connection breaks the feedback/input network.  A part
        # from an input to ground (plus or minus tied to 0) is a normal bias
        # element, not a differential bridge.
        for other, other_nodes, _ in rows:
            other_name = other.upper()
            kind = _device_kind(other_name)
            if other_name == name or kind not in ("R", "C", "L", "D"):
                continue
            if (
                plus != GROUND
                and minus != GROUND
                and plus != minus
                and set(other_nodes[:2]) == {plus, minus}
                and out not in other_nodes[:2]
            ):
                if kind == "R" and f"{other_name.lower()} bridges both inputs" in existing_messages:
                    continue
                _add(
                    issues,
                    seen,
                    _issue(
                        "opamp_input_bridge",
                        f"{other_name} directly bridges {name} inputs '{plus}' and "
                        f"'{minus}' without connecting the output; verify feedback wiring.",
                        "error",
                        "opamp",
                        component=other_name,
                        nodes=[plus, minus],
                    ),
                )
        if not neg_path and not pos_path and out not in (GROUND,):
            # Open-loop operation is a valid comparator topology; do not flag.
            pass


def _check_supplies(rows, ctx, issues, seen):
    for node, potential in sorted(ctx.potentials.items()):
        low = str(node).lower()
        positive_hint = bool(
            re.fullmatch(r"(?:vcc|vdd|vpos|v_p|rail_p\d+(?:_\d+)?|rail_\d+(?:_\d+)?)", low)
        )
        negative_hint = bool(
            re.fullmatch(r"(?:vee|vss|vneg|v_m|rail_n\d+(?:_\d+)?)", low)
        )
        if positive_hint and potential < -0.05:
            _add(
                issues,
                seen,
                _issue(
                    "supply_polarity_suspicion",
                    f"Node '{node}' is named like a positive rail but is driven to "
                    f"{potential:g} V; check supply polarity.",
                    "warning",
                    "supply",
                    component=ctx.potential_sources.get(node),
                    nodes=[node],
                ),
            )
        if negative_hint and potential > 0.05:
            _add(
                issues,
                seen,
                _issue(
                    "supply_polarity_suspicion",
                    f"Node '{node}' is named like a negative rail but is driven to "
                    f"{potential:g} V; check supply polarity.",
                    "warning",
                    "supply",
                    component=ctx.potential_sources.get(node),
                    nodes=[node],
                ),
            )
    # Forward-biased diode directly between two ideal-source-defined nodes.
    for name, nodes, _value in rows:
        name = name.upper()
        if _device_kind(name) != "D":
            continue
        a, b = nodes[0], nodes[1]
        if a in ctx.potentials and b in ctx.potentials:
            delta = ctx.potentials[a] - ctx.potentials[b]
            if delta > 0.5:
                _add(
                    issues,
                    seen,
                    _issue(
                        "diode_across_supply",
                        f"{name} is forward-biased directly between ideal-source nodes "
                        f"'{a}' and '{b}' ({delta:.2f} V); check polarity/supply short.",
                        "warning",
                        "supply",
                        component=name,
                        nodes=[a, b],
                    ),
                )
    # Unloaded DC supply rail (standalone rails beside an ideal op-amp are
    # accepted as clipping metadata, matching the existing diagnostics).
    has_opamp = ctx.has_ideal_opamp()
    unloaded_nodes = set()
    for name, nodes, value in rows:
        name = name.upper()
        if _device_kind(name) != "V":
            continue
        number = _numeric(value)
        if number is None or abs(number) < 0.05:
            continue
        a, b = nodes[0], nodes[1]
        rail = a if b == GROUND else b if a == GROUND else None
        if rail is None or rail == GROUND:
            continue
        if len(ctx.node_pins.get(rail, [])) == 1 and not has_opamp:
            unloaded_nodes.add(rail)
            _add(
                issues,
                seen,
                _issue(
                    "unloaded_supply",
                    f"Supply/voltage source {name} rail '{rail}' is not connected to any "
                    "component (missing load or supply connection).",
                    "warning",
                    "supply",
                    component=name,
                    nodes=[rail],
                ),
            )
    # Named supply rails that remain wired into the circuit but lost their
    # voltage source (for example a removed VCC/VDD/VEE row).
    positive_rail = re.compile(
        r"(?:vcc|vdd|vpos|v_p|rail_p\d+(?:_\d+)?|rail_\d+(?:_\d+)?)"
    )
    negative_rail = re.compile(r"(?:vee|vss|vneg|v_m|rail_n\d+(?:_\d+)?)")
    undriven_supply = False
    for node in sorted(ctx.all_nodes):
        if node == GROUND or node in ctx.potentials or node in unloaded_nodes:
            continue
        low = str(node).lower()
        if positive_rail.fullmatch(low) or negative_rail.fullmatch(low):
            undriven_supply = True
            _add(
                issues,
                seen,
                _issue(
                    "undriven_supply_rail",
                    f"Rail node '{node}' is connected in the circuit but is not driven by "
                    "any voltage source; check for a missing supply connection.",
                    "error",
                    "supply",
                    nodes=[node],
                ),
            )
    # Active loaded transistor stages need at least one nonzero DC bias/supply
    # source.  A bare open-collector/open-drain output relying on an external
    # load is intentionally not classified as a missing-supply fault.
    active_loaded = any(
        (
            _device_kind(name) == "Q"
            and len(ctx.node_pins.get(nodes[0], [])) > 1
        )
        or (
            _device_kind(name) == "M"
            and len(ctx.node_pins.get(nodes[0], [])) > 1
        )
        for name, nodes, _value in rows
    )
    if not undriven_supply and active_loaded:
        has_dc_source = any(
            _device_kind(name) == "V"
            and _numeric(value) is not None
            and abs(_numeric(value)) >= 0.05
            for name, _nodes, value in rows
        )
        if not has_dc_source:
            _add(
                issues,
                seen,
                _issue(
                    "missing_dc_supply",
                    "The netlist contains transistors but no nonzero DC supply/bias voltage "
                    "source; the stage cannot be biased (missing supply connection?).",
                    "error",
                    "supply",
                ),
            )


def _check_measurement(rows, ctx, cfg, issues, seen):
    if not isinstance(cfg, dict):
        cfg = {}
    source = cfg.get("source")
    if isinstance(source, str) and source.strip():
        source_name = source.strip().upper()
        device = ctx.devices.get(source_name)
        if device is None:
            _add(
                issues,
                seen,
                _issue(
                    "missing_source",
                    f"Configured drive source {source_name} is not present in the netlist.",
                    "error",
                    "measurement",
                    component=source_name,
                ),
            )
        elif _device_kind(source_name) != "V":
            _add(
                issues,
                seen,
                _issue(
                    "wrong_source_type",
                    f"Configured drive source {source_name} is not a voltage source.",
                    "error",
                    "measurement",
                    component=source_name,
                ),
            )
    output = cfg.get("output")
    if isinstance(output, str) and output.strip() and output.strip() != "?":
        out = output.strip().lower()
        if out in ("0", "gnd", "ground"):
            _add(
                issues,
                seen,
                _issue(
                    "measurement_ground",
                    "Output/measurement node cannot be ground (0).",
                    "error",
                    "measurement",
                    nodes=[out],
                ),
            )
        elif out not in ctx.all_nodes:
            _add(
                issues,
                seen,
                _issue(
                    "measurement_missing_node",
                    f"Output/measurement node '{out}' is not present in the netlist.",
                    "error",
                    "measurement",
                    nodes=[out],
                ),
            )
        else:
            for device_name, role in ctx.node_pins.get(out, []):
                if _device_kind(device_name) != "V":
                    continue
                device_nodes = ctx.devices.get(device_name.upper(), ("", [], ""))[1]
                if len(device_nodes) < 2:
                    continue
                if out in device_nodes[:2] and GROUND in device_nodes[:2]:
                    number = _numeric(ctx.node_values.get(device_name.upper()))
                    if number is not None and abs(number) >= 0.05:
                        _add(
                            issues,
                            seen,
                            _issue(
                                "measurement_at_supply",
                                f"Output node '{out}' is clamped by ideal voltage/supply "
                                f"source {device_name}; measurements cannot reflect the circuit response.",
                                "warning",
                                "measurement",
                                component=device_name,
                                nodes=[out],
                            ),
                        )
                    else:
                        _add(
                            issues,
                            seen,
                            _issue(
                                "measurement_at_source",
                                f"Output node '{out}' is driven directly by ideal source "
                                f"{device_name}; measurements show the stimulus, not the circuit response.",
                                "warning",
                                "measurement",
                                component=device_name,
                                nodes=[out],
                            ),
                        )
            for device_name, role in ctx.node_pins.get(out, []):
                if _device_kind(device_name) in ("Q", "M") and role in ("b", "g"):
                    _add(
                        issues,
                        seen,
                        _issue(
                            "measurement_control_pin",
                            f"Output node '{out}' is a transistor control pin "
                            f"({device_name}.{role}); verify this is the intended measurement point.",
                            "warning",
                            "measurement",
                            component=device_name,
                            nodes=[out],
                            pin=role,
                        ),
                    )


def _check_simulation(ctx, cfg, simulation, issues, seen):
    if not isinstance(simulation, dict):
        return
    for key in ("dc", "vpp", "rms", "gain", "phase", "offset"):
        if key not in simulation:
            continue
        value = simulation.get(key)
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            _add(
                issues,
                seen,
                _issue(
                    "invalid_simulation_value",
                    f"Simulation result '{key}' is not numeric; the result cannot be trusted.",
                    "error",
                    "simulation",
                ),
            )
            continue
        if not math.isfinite(number):
            _add(
                issues,
                seen,
                _issue(
                    "invalid_simulation_value",
                    f"Simulation result '{key}' is non-finite; the result cannot be trusted.",
                    "error",
                    "simulation",
                ),
            )
            continue
        if key in ("vpp", "rms") and number < -1e-12:
            _add(
                issues,
                seen,
                _issue(
                    "invalid_simulation_value",
                    f"Simulation result '{key}' is negative ({number:g}); this is physically invalid.",
                    "error",
                    "simulation",
                ),
            )
    nodes = simulation.get("nodes")
    if isinstance(nodes, dict):
        for node, value in nodes.items():
            if value is None:
                continue
            try:
                number = float(value)
            except (TypeError, ValueError):
                _add(
                    issues,
                    seen,
                    _issue(
                        "invalid_simulation_value",
                        f"Simulation node voltage '{node}' is not numeric; the result cannot be trusted.",
                        "error",
                        "simulation",
                        component=str(node),
                    ),
                )
                continue
            if not math.isfinite(number):
                _add(
                    issues,
                    seen,
                    _issue(
                        "invalid_simulation_value",
                        f"Simulation node voltage '{node}' is non-finite; the result cannot be trusted.",
                        "error",
                        "simulation",
                        component=str(node),
                    ),
                )
    cfg_out = str(cfg.get("output", "")).strip().lower() if isinstance(cfg, dict) else ""
    sim_out = str(simulation.get("output", "")).strip().lower()
    if cfg_out and sim_out and cfg_out != sim_out:
        _add(
            issues,
            seen,
            _issue(
                "measurement_mismatch",
                f"Simulation output node '{sim_out}' does not match configured output '{cfg_out}'.",
                "error",
                "measurement",
                nodes=[sim_out, cfg_out],
            ),
        )
    # Devices reported reverse-biased by the solver's EE analysis.
    ee = simulation.get("ee")
    if isinstance(ee, dict):
        for device in ee.get("devices") or []:
            if not isinstance(device, dict):
                continue
            ident = str(device.get("name") or "")
            region = str(device.get("region") or "")
            if region == "Reverse-active" and ident.startswith("Q"):
                _add(
                    issues,
                    seen,
                    _issue(
                        "bjt_reverse_active",
                        f"{ident} operates in reverse-active mode in simulation; verify "
                        "collector-emitter orientation and NPN/PNP polarity.",
                        "warning",
                        "simulation",
                        component=ident,
                    ),
                )
            if region == "Reverse" and ident.startswith("M"):
                _add(
                    issues,
                    seen,
                    _issue(
                        "mosfet_reverse_bias",
                        f"{ident} has reversed drain-source bias in simulation; verify "
                        "MOSFET pin order and polarity.",
                        "warning",
                        "simulation",
                        component=ident,
                    ),
                )
    # Op-amp output beyond its inferred supply rails.
    if ctx.has_ideal_opamp() and not any(_device_kind(name) == "D" for name, _, _ in ctx.rows):
        out = cfg_out or sim_out or "out"
        dc = _numeric(simulation.get("dc"))
        vpp = _numeric(simulation.get("vpp"))
        low = high = None
        if dc is not None and vpp is not None and vpp >= 0:
            low = dc - vpp / 2.0
            high = dc + vpp / 2.0
        if isinstance(nodes, dict):
            node_value = _numeric(nodes.get(out))
            if node_value is not None:
                low = node_value if low is None else min(low, node_value)
                high = node_value if high is None else max(high, node_value)
        wave = simulation.get("wave")
        if isinstance(wave, list) and wave:
            wave_values = []
            for point in wave:
                if isinstance(point, (list, tuple)) and len(point) >= 2:
                    y = _numeric(point[1])
                else:
                    y = _numeric(point)
                if y is not None and math.isfinite(y):
                    wave_values.append(y)
            if wave_values:
                wave_low, wave_high = min(wave_values), max(wave_values)
                low = wave_low if low is None else min(low, wave_low)
                high = wave_high if high is None else max(high, wave_high)
        if low is not None and high is not None:
            try:
                from .spice import _opamp_rails

                source = cfg.get("source", "") if isinstance(cfg, dict) else ""
                rail_lo, rail_hi = _opamp_rails(ctx.rows, str(source or "").upper())
            except (TypeError, ValueError, ZeroDivisionError):
                rail_lo = rail_hi = None
            if (
                rail_lo is not None
                and rail_hi is not None
                and rail_hi > rail_lo + 0.5
            ):
                span = rail_hi - rail_lo
                margin = max(0.25, 0.02 * span)
                if low < rail_lo - margin or high > rail_hi + margin:
                    _add(
                        issues,
                        seen,
                        _issue(
                            "output_beyond_rails",
                            f"Output '{out}' swings {low:.3g} V to {high:.3g} V, outside "
                            f"the inferred op-amp supply rails {rail_lo:g} V / {rail_hi:g} V.",
                            "error",
                            "simulation",
                            nodes=[out],
                        ),
                    )


def audit_circuit(net, cfg=None, simulation=None, *, rows=None):
    """Run conservative electrical sanity checks on one netlist.

    ``net`` may be a SPICE netlist string or an iterable of rows.  ``cfg`` and
    ``simulation`` are optional; when provided they enable measurement-point
    and simulation-result checks.  Returns a JSON-serialisable dictionary with
    ``issues`` (all structured findings), ``errors``, ``suspicions``,
    ``warnings`` (flat messages), counts and ``has_findings``.
    """
    netlist_text = ""
    parsed_rows = None
    if rows is not None:
        parsed_rows = list(rows)
        netlist_text = "\n".join(" ".join([name, *nodes, value]) for name, nodes, value in parsed_rows)
    else:
        if isinstance(net, (list, tuple)):
            netlist_text = "\n".join(str(row) for row in net)
        elif isinstance(net, str):
            netlist_text = net
        elif net is not None:
            netlist_text = str(net)
        try:
            parsed_rows = parse(netlist_text, allow_missing=True)
        except (TypeError, ValueError) as ex:
            issue = _issue(
                "parse_error",
                f"Netlist could not be parsed for electrical audit: {ex}",
                "error",
                "parse",
            )
            return _result([issue])
    if not parsed_rows:
        return _result(
            [_issue("empty_circuit", "Netlist has no components to audit.", "error", "parse")]
        )
    issues = []
    seen = set()
    _existing_wiring_findings(netlist_text, issues, seen)
    ctx = _Context(parsed_rows)
    _check_floating(parsed_rows, ctx, issues, seen)
    _check_shorts_and_commons(parsed_rows, ctx, issues, seen)
    _check_bias_paths(parsed_rows, ctx, issues, seen)
    _check_bjt_orientation(parsed_rows, ctx, issues, seen)
    _check_mosfet(parsed_rows, ctx, issues, seen)
    _check_opamp(parsed_rows, ctx, issues, seen)
    _check_supplies(parsed_rows, ctx, issues, seen)
    _check_measurement(parsed_rows, ctx, cfg, issues, seen)
    _check_simulation(ctx, cfg, simulation, issues, seen)
    # General DC constraint solver (voltage loops, zero-ohm/inductor DC
    # shorts, floating subnetworks, current-source cutsets, redundant loops).
    try:
        from .electrical_constraints import analyze_constraints

        constraint_result = analyze_constraints(rows=parsed_rows)
        for item in constraint_result.get("issues", []):
            if isinstance(item, dict) and item.get("message"):
                _add(issues, seen, item)
    except (TypeError, ValueError, KeyError, IndexError, AttributeError):
        pass
    # Independent linear DC MNA catches additional inconsistencies that are
    # specific to linear controlled-source constraints.  Nonlinear circuits
    # are explicitly unsupported and are not flagged merely for that reason.
    try:
        from .linear_mna import solve_linear_dc

        mna_result = solve_linear_dc(rows=parsed_rows)
        if mna_result.get("supported") and mna_result.get("inconsistent"):
            already_constrained = any(
                issue.get("code")
                in (
                    "inconsistent_voltage_loop",
                    "current_source_cutset",
                    "floating_subnetwork",
                )
                for issue in issues
            )
            if not already_constrained:
                for item in mna_result.get("issues", []):
                    if isinstance(item, dict) and item.get("message"):
                        _add(issues, seen, item)
    except (TypeError, ValueError, KeyError, IndexError, AttributeError):
        pass
    return _result(issues)


def _result(issues):
    errors = [item for item in issues if item.get("severity") == "error"]
    suspicions = [item for item in issues if item.get("severity") != "error"]
    return {
        "issues": issues,
        "errors": errors,
        "suspicions": suspicions,
        "warnings": [item["message"] for item in issues],
        "error_count": len(errors),
        "warning_count": len(suspicions),
        "has_findings": bool(issues),
        "clean": not issues,
        "valid": not errors,
    }


# Convenient public aliases for callers/tests that use a verb-style name.
audit = audit_circuit
audit_netlist = audit_circuit
check_circuit = audit_circuit

"""Deterministic mutation benchmark for the electrical sanity audit.

Every reference circuit is a physically valid, ngspice-solvable topology.
Mutations are constructed by explicit structural operators whose expected
label and physical rationale come from the mutation semantics (open wire,
shorted element, reversed supply, wrong probe, etc.), never from the audit
engine's own output.

Run from the project root:

    python tools/electrical_mutation_bench.py
    python tools/electrical_mutation_bench.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


BASES = [
    {
        "id": "rc_lowpass",
        "netlist": "V1 in 0 0\nR1 in out 1k\nC1 out 0 1u",
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
    },
    {
        "id": "rl_lowpass",
        "netlist": "V1 in 0 0\nR1 in out 100\nL1 out 0 10m",
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
    },
    {
        "id": "divider",
        "netlist": "V1 in 0 0\nR1 in out 1k\nR2 out 0 2k",
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
    },
    {
        "id": "bjt_ce_amp",
        "netlist": (
            "V1 in 0 0\nVCC vcc 0 12\nC1 in b 10u\nR1 vcc b 47k\n"
            "R2 b 0 10k\nQ1 c b e QNPN\nRC vcc c 2.2k\nRE e 0 470\n"
            "CE e 0 100u\nCO c out 10u\nRL out 0 10k"
        ),
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.01},
    },
    {
        "id": "bjt_emitter_follower",
        "netlist": (
            "V1 in 0 0\nVCC vcc 0 12\nC1 in b 10u\nR1 vcc b 100k\n"
            "R2 b 0 100k\nQ1 vcc b e QNPN\nRE e 0 1k\nCO e out 10u\nRL out 0 10k"
        ),
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.01},
    },
    {
        "id": "opamp_inverting",
        "netlist": (
            "V1 in 0 0\nVCC vcc 0 15\nVEE vee 0 -15\nR1 in minus 1k\n"
            "R2 minus out 2k\nE1 out 0 0 minus 100k\nRL out 0 10k"
        ),
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1},
    },
    {
        "id": "opamp_noninverting",
        "netlist": (
            "V1 in 0 0\nVCC vcc 0 15\nVEE vee 0 -15\nRIN in plus 1k\n"
            "RG minus 0 1k\nRF out minus 10k\nE1 out 0 plus minus 100k\nRL out 0 10k"
        ),
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1},
    },
    {
        "id": "opamp_follower",
        "netlist": (
            "V1 in 0 0\nVCC vcc 0 15\nVEE vee 0 -15\n"
            "E1 out 0 in out 100k\nRL out 0 10k"
        ),
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1},
    },
    {
        "id": "sallen_key",
        "netlist": (
            "V1 in 0 0\nR1 in n1 10k\nR2 n1 plus 10k\nC1 n1 out 10n\n"
            "C2 plus 0 10n\nE1 out 0 plus out 100k"
        ),
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1},
    },
    {
        "id": "mosfet_common_source",
        "netlist": (
            "V1 in 0 0\nVDD vdd 0 10\nR1 vdd g 1meg\nR2 g 0 1meg\n"
            "C1 in g 1u\nM1 d g 0 0 MN\nRD vdd d 2k\nCO d out 10u\nRL out 0 10k"
        ),
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.05},
    },
    {
        "id": "cmos_inverter",
        "netlist": (
            "V1 in 0 0\nVDD vdd 0 5\nMP1 out in vdd vdd MP\n"
            "MN1 out in 0 0 MN\nRL out 0 1meg"
        ),
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1},
    },
    {
        "id": "current_mirror",
        "netlist": (
            "VDD vdd 0 5\nI1 vdd ref 1m\nQ1 ref ref 0 QNPN\n"
            "Q2 out ref 0 QNPN\nRLOAD vdd out 1k"
        ),
        "config": {"source": "VDD", "output": "out", "frequency": 1000, "amplitude": 0.1},
    },
    {
        "id": "class_ab_push_pull",
        "netlist": (
            "V1 in 0 0\nVCC vcc 0 15\nVEE vee 0 -15\nR1 vcc b1 4.7k\n"
            "D1 b1 in D1N4148\nD2 in b2 D1N4148\nR2 b2 vee 4.7k\n"
            "Q1 vcc b1 out QNPN\nQ2 vee b2 out QPNP\nRL out 0 100"
        ),
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1},
    },
    {
        "id": "comparator",
        "netlist": "V1 in 0 0\nVREF ref 0 2.5\nE1 out 0 in ref 100k\nRL out 0 10k",
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1},
    },
    {
        "id": "diode_clipper",
        "netlist": "V1 in 0 0\nR1 in out 1k\nD1 out 0 DGEN\nD2 0 out DGEN",
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
    },
    {
        "id": "wien_oscillator",
        "netlist": (
            "R1 out n1 10k\nC1 n1 p 10n\nR2 p 0 10k\nC2 p 0 10n\n"
            "R3 out m 22k\nR4 m 0 10k\nE1 out 0 p m 100k"
        ),
        "config": {"output": "out"},
    },
    {
        "id": "open_collector",
        "netlist": "V1 in 0 0\nQ1 out in 0 QNPN",
        "config": {"source": "V1", "output": "out"},
    },
    {
        "id": "open_drain",
        "netlist": "V1 in 0 0\nM1 out in 0 0 MN",
        "config": {"source": "V1", "output": "out"},
    },
]

OPAMP_SWAP_BASES = {"opamp_inverting", "opamp_noninverting", "opamp_follower"}
FEEDBACK_BASES = {"opamp_inverting", "opamp_noninverting"}


def _parse_rows(net):
    from lab.spice import parse

    return [[name.upper(), *nodes, value] for name, nodes, value in parse(net, allow_missing=True)]


def _render_rows(rows):
    return "\n".join(" ".join(str(field) for field in row) for row in rows)


def _kind(row):
    return row[0][0]


def _node_count(rows):
    counts = Counter()
    for row in rows:
        kind = _kind(row)
        n_pins = {"Q": 3, "M": 4, "E": 4}.get(kind, 2)
        for node in row[1 : 1 + n_pins]:
            counts[node] += 1
    return counts


def _is_grounded_source(row):
    from lab.spice import scalar

    if _kind(row) != "V":
        return False
    try:
        value = scalar(row[3])
    except (TypeError, ValueError):
        return False
    return abs(value) >= 0.05 and ("0" in row[1:3])


def _is_supply_named(row):
    if not _is_grounded_source(row):
        return False
    nodes = [row[1], row[2]]
    node = next(n for n in nodes if n != "0")
    lower = node.lower()
    return bool(
        lower in {"vcc", "vdd", "vee", "vss", "vpos", "vneg"}
        or lower.startswith(("rail_p", "rail_n", "rail_"))
    )


def _new_node(rows, base_id, tag):
    existing = {node for row in rows for node in row[1:-1]}
    prefix = "".join(ch for ch in base_id.lower() if ch.isalnum())[:5]
    stamp = "".join(ch for ch in str(tag).lower() if ch.isalnum())
    candidate = f"o{prefix}{stamp}"[:20]
    serial = 1
    while candidate in existing:
        suffix = f"x{serial}"
        candidate = (f"o{prefix}{stamp}"[: 20 - len(suffix)] + suffix)
        serial += 1
    return candidate


def _variation(base, label, kind, netlist, config, expected_fault, rationale, evidence=None):
    return {
        "id": f"{base['id']}::{kind}::{label}",
        "base": base["id"],
        "mutation_type": kind,
        "netlist": netlist,
        "config": dict(config),
        "expected_fault": bool(expected_fault),
        "rationale": rationale,
        "evidence": evidence or {},
    }


def _open_allowed(kind, pin_index):
    if kind == "E" and pin_index == 1:
        return False  # output open-load is a valid comparator pattern
    if kind == "Q" and pin_index == 1:
        return False  # collector open = legitimate open collector
    if kind == "M" and pin_index == 1:
        return False  # drain open = legitimate open drain
    return True


def _eligible_broken_pin(row, pin_index):
    return _open_allowed(_kind(row), pin_index)


def _annotate_expected_metadata(variations, bases):
    """Attach independent ground-truth category/location/severity metadata.

    These labels come from the mutation construction and resulting netlist
    topology, never from the audit algorithm's output.
    """
    for variation in variations:
        kind = variation["mutation_type"]
        evidence = variation.get("evidence", {})
        base = bases[variation["base"]]
        base_rows = _parse_rows(base["netlist"])
        meta = {
            "expected_category": None,
            "expected_components": [],
            "expected_nodes": [],
            "expected_severity": None,
        }
        if kind == "control_valid":
            variation.update(meta)
            continue
        if kind in ("broken_wire", "transistor_pin_open"):
            comp = base_rows[evidence["row"]][0]
            meta.update(
                expected_category="open_connection",
                expected_components=[comp],
                expected_nodes=[evidence["fresh"]],
                expected_severity="error",
            )
        elif kind in ("bjt_ce_pin_swap", "mosfet_ds_pin_swap"):
            rows = _parse_rows(variation["netlist"])
            comp = base_rows[evidence["row"]][0]
            counts = _node_count(rows)
            short_nodes = []
            dangling_nodes = []
            for row in rows:
                row_kind = _kind(row)
                if row_kind == "Q":
                    c, b, e = row[1:4]
                    if c == e or b == e:
                        short_nodes.extend([c, e])
                    for role, node in (("b", b), ("e", e)):
                        if node != "0" and counts[node] == 1:
                            dangling_nodes.append(node)
                elif row_kind == "M":
                    d, g, s, bulk = row[1:5]
                    if d == s:
                        short_nodes.extend([d, s])
                    for role, node in (("g", g), ("s", s), ("b", bulk)):
                        if node != "0" and counts[node] == 1:
                            dangling_nodes.append(node)
            if short_nodes:
                meta.update(
                    expected_category="shorted_element",
                    expected_components=[comp],
                    expected_nodes=sorted(set(short_nodes)),
                    expected_severity="error",
                )
            elif dangling_nodes:
                meta.update(
                    expected_category="open_connection",
                    expected_components=[comp],
                    expected_nodes=sorted(set(dangling_nodes)),
                    expected_severity="error",
                )
            else:
                meta.update(
                    expected_category="bjt" if kind.startswith("bjt") else "mosfet",
                    expected_components=[comp],
                    expected_nodes=[],
                    expected_severity="warning",
                )
        elif kind == "opamp_input_swap":
            comp = base_rows[evidence["row"]][0]
            meta.update(
                expected_category="opamp",
                expected_components=[comp],
                expected_nodes=[],
                expected_severity="warning",
            )
        elif kind == "shorted_resistor":
            comp = evidence["component"]
            meta.update(
                expected_category="shorted_element",
                expected_components=[comp],
                expected_nodes=[],
                expected_severity="warning",
            )
        elif kind == "supply_removed":
            removed = base_rows[evidence["removed_row"]]
            node = removed[1] if removed[2] == "0" else removed[2]
            rows = _parse_rows(variation["netlist"])
            counts = _node_count(rows)
            if node in counts and counts[node] <= 1:
                meta.update(
                    expected_category="floating_network",
                    expected_components=[],
                    expected_nodes=[node],
                    expected_severity="error",
                )
            else:
                meta.update(
                    expected_category="supply",
                    expected_components=[],
                    expected_nodes=[node],
                    expected_severity="error",
                )
        elif kind == "supply_reversed":
            row = base_rows[evidence["row"]]
            comp = row[0]
            node = row[1] if row[2] == "0" else row[2]
            meta.update(
                expected_category="supply",
                expected_components=[comp],
                expected_nodes=[node],
                expected_severity="warning",
            )
        elif kind == "feedback_changed":
            action = evidence.get("action")
            comp = evidence["component"]
            if action == "bridge":
                meta.update(
                    expected_category="opamp",
                    expected_components=[comp],
                    expected_nodes=[],
                    expected_severity="error",
                )
            else:
                meta.update(
                    expected_category="shorted_element",
                    expected_components=[comp],
                    expected_nodes=[],
                    expected_severity="warning",
                )
        elif kind == "wrong_measurement":
            target = evidence["output"]
            meta.update(
                expected_category="measurement",
                expected_components=[],
                expected_nodes=[target],
                expected_severity="error"
                if target in ("0", "no_such_node")
                else "warning",
            )
        elif kind == "missing_load":
            meta.update(
                expected_category="open_connection",
                expected_components=[],
                expected_nodes=[evidence["dangling"]],
                expected_severity="error",
            )
        variation.update(meta)
    return variations


def generate_variations():
    """Return deterministic >=200 controls + physically labeled mutations."""
    variations = []
    for base in BASES:
        base_rows = _parse_rows(base["netlist"])
        base_net = _render_rows(base_rows)
        config = base["config"]
        variations.append(
            _variation(
                base,
                "control_original",
                "control_valid",
                base_net,
                config,
                False,
                "Unmodified known-good reference circuit; no electrical fault.",
                {"control": "original"},
            )
        )
        reordered = list(reversed(base_rows))
        variations.append(
            _variation(
                base,
                "control_reordered",
                "control_valid",
                _render_rows(reordered),
                config,
                False,
                "Known-good circuit with reordered SPICE rows; electrically identical.",
                {"control": "reordered"},
            )
        )

        # Broken wires / open terminals (including source, passive and active
        # control pins, but never the intentionally open collector/drain/output).
        candidates = []
        for ri, row in enumerate(base_rows):
            kind = _kind(row)
            n_pins = {"Q": 3, "M": 4, "E": 4}.get(kind, 2)
            for pi in range(1, 1 + n_pins):
                if _eligible_broken_pin(row, pi):
                    candidates.append((ri, pi))
        if candidates:
            picks = []
            for fraction in (0, 0.34, 0.67):
                index = min(len(candidates) - 1, int(fraction * len(candidates)))
                if candidates[index] not in picks:
                    picks.append(candidates[index])
            for serial, (ri, pi) in enumerate(picks):
                rows = [list(row) for row in base_rows]
                original_node = rows[ri][pi]
                fresh = _new_node(rows, base["id"], f"wire{serial}")
                rows[ri][pi] = fresh
                is_transistor_pin = _kind(rows[ri]) in ("Q", "M") and pi in (
                    (2, 3) if _kind(rows[ri]) == "Q" else (2, 3, 4)
                )
                kind = "transistor_pin_open" if is_transistor_pin else "broken_wire"
                rationale = (
                    f"Terminal {rows[ri][0]}.{pi} is moved from '{original_node}' to isolated "
                    f"node '{fresh}'; the connection is physically open."
                )
                variations.append(
                    _variation(
                        base,
                        f"pin{ri}_{pi}",
                        kind,
                        _render_rows(rows),
                        config,
                        True,
                        rationale,
                        {"row": ri, "pin": pi, "fresh": fresh, "original": original_node},
                    )
                )

        # BJT collector-emitter pin swaps.
        for ri, row in enumerate(base_rows):
            if _kind(row) != "Q":
                continue
            rows = [list(r) for r in base_rows]
            rows[ri][1], rows[ri][3] = rows[ri][3], rows[ri][1]
            variations.append(
                _variation(
                    base,
                    f"q{ri}",
                    "bjt_ce_pin_swap",
                    _render_rows(rows),
                    config,
                    True,
                    f"BJT {row[0]} collector and emitter are swapped; the device is reverse-biased/wrongly oriented.",
                    {"row": ri, "swap": [1, 3]},
                )
            )

        # MOSFET drain-source pin swaps.
        for ri, row in enumerate(base_rows):
            if _kind(row) != "M":
                continue
            rows = [list(r) for r in base_rows]
            rows[ri][1], rows[ri][3] = rows[ri][3], rows[ri][1]
            variations.append(
                _variation(
                    base,
                    f"m{ri}",
                    "mosfet_ds_pin_swap",
                    _render_rows(rows),
                    config,
                    True,
                    f"MOSFET {row[0]} drain and source are swapped; channel/body-diode polarity is wrong for the stage.",
                    {"row": ri, "swap": [1, 3]},
                )
            )

        # Op-amp polarity swap in linear amplifier bases (negative feedback
        # moves to the non-inverting input and becomes regenerative).
        if base["id"] in OPAMP_SWAP_BASES:
            for ri, row in enumerate(base_rows):
                if _kind(row) != "E":
                    continue
                rows = [list(r) for r in base_rows]
                rows[ri][3], rows[ri][4] = rows[ri][4], rows[ri][3]
                variations.append(
                    _variation(
                        base,
                        f"e{ri}",
                        "opamp_input_swap",
                        _render_rows(rows),
                        config,
                        True,
                        f"Op-amp {row[0]} + and - inputs are swapped, turning intended negative feedback into regenerative positive feedback.",
                        {"row": ri, "swap": [3, 4]},
                    )
                )

        # Short a resistor to 0 ohm (up to two per circuit).
        resistor_rows = [ri for ri, row in enumerate(base_rows) if _kind(row) == "R" and row[-1] != "0"]
        for serial, ri in enumerate(resistor_rows[:2]):
            rows = [list(r) for r in base_rows]
            rows[ri][-1] = "0"
            variations.append(
                _variation(
                    base,
                    f"r{ri}",
                    "shorted_resistor",
                    _render_rows(rows),
                    config,
                    True,
                    f"Resistor {rows[ri][0]} is replaced by 0 ohm between '{rows[ri][1]}' and '{rows[ri][2]}', bypassing the intended impedance.",
                    {"row": ri, "component": rows[ri][0]},
                )
            )

        # Remove a connected supply/reference source and reverse supply polarity.
        supply_rows = [
            ri
            for ri, row in enumerate(base_rows)
            if _is_grounded_source(row)
            and _node_count(base_rows)[next(n for n in row[1:3] if n != "0")] > 1
        ]
        for ri in supply_rows[:2]:
            row = base_rows[ri]
            rows = [
                list(r) for index, r in enumerate(base_rows) if index != ri
            ]
            variations.append(
                _variation(
                    base,
                    f"v{ri}",
                    "supply_removed",
                    _render_rows(rows),
                    config,
                    True,
                    f"Supply/reference source {row[0]} driving '{row[1] if row[2] == '0' else row[2]}' is removed; the stage loses its DC rail/bias.",
                    {"removed_row": ri, "component": row[0]},
                )
            )
        named_supplies = [
            ri for ri, row in enumerate(base_rows) if _is_supply_named(row)
        ]
        for ri in named_supplies[:2]:
            row = base_rows[ri]
            rows = [list(r) for r in base_rows]
            rows[ri][1], rows[ri][2] = rows[ri][2], rows[ri][1]
            variations.append(
                _variation(
                    base,
                    f"v{ri}",
                    "supply_reversed",
                    _render_rows(rows),
                    config,
                    True,
                    f"Supply {row[0]} polarity is reversed, applying opposite rail voltage to a named supply node.",
                    {"row": ri, "component": row[0]},
                )
            )

        # Feedback element changed: bridge inputs or short the feedback part.
        if base["id"] in FEEDBACK_BASES:
            for ri, row in enumerate(base_rows):
                if _kind(row) != "E":
                    continue
                out, _ref, plus, minus = row[1:5]
                for ci, crow in enumerate(base_rows):
                    if _kind(crow) not in ("R", "C", "L", "D"):
                        continue
                    endpoints = set(crow[1:3])
                    if endpoints == {out, minus}:
                        if plus != "0" and plus != minus:
                            rows = [list(r) for r in base_rows]
                            rows[ci][1 if rows[ci][1] == out else 2] = plus
                            variations.append(
                                _variation(
                                    base,
                                    f"bridge_c{ci}",
                                    "feedback_changed",
                                    _render_rows(rows),
                                    config,
                                    True,
                                    f"Feedback part {crow[0]} is rewired directly between op-amp inputs '{plus}' and '{minus}', bridging the differential input instead of feeding back from output.",
                                    {"row": ci, "action": "bridge", "component": crow[0]},
                                )
                            )
                        rows = [list(r) for r in base_rows]
                        rows[ci][1] = out
                        rows[ci][2] = out
                        variations.append(
                            _variation(
                                base,
                                f"short_c{ci}",
                                "feedback_changed",
                                _render_rows(rows),
                                config,
                                True,
                                f"Feedback part {crow[0]} has both terminals on output node '{out}', collapsing the feedback network.",
                                {"row": ci, "action": "short", "component": crow[0]},
                            )
                        )

        # Wrong measurement/output node.
        source_rows = [row for row in base_rows if _kind(row) == "V"]
        source = str(config.get("source", "")).strip().upper()
        source_node = None
        for row in source_rows:
            if row[0] == source:
                source_node = row[1] if row[2] == "0" else row[2]
                break
        supply_node = next(
            (
                row[1] if row[2] == "0" else row[2]
                for row in source_rows
                if _is_grounded_source(row)
            ),
            None,
        )
        control_pin = next(
            (
                (row[0], (row[2] if _kind(row) == "Q" else row[2]))
                for row in base_rows
                if _kind(row) in ("Q", "M")
            ),
            None,
        )
        measurement_candidates = [
            ("ground", "0", "Output/measurement is set to ground node 0, not a circuit output."),
            ("missing", "no_such_node", "Output/measurement node 'no_such_node' does not exist in the netlist."),
        ]
        if source_node and source_node != config.get("output"):
            measurement_candidates.append(
                (
                    "source",
                    source_node,
                    f"Output/measurement is moved to source node '{source_node}', measuring the stimulus instead of the response.",
                )
            )
        if supply_node and supply_node != config.get("output") and supply_node != source_node:
            measurement_candidates.append(
                (
                    "supply",
                    supply_node,
                    f"Output/measurement is moved to supply node '{supply_node}', which is clamped by an ideal source.",
                )
            )
        if control_pin and control_pin[1] not in {"0", config.get("output")}:
            measurement_candidates.append(
                (
                    "control",
                    control_pin[1],
                    f"Output/measurement is moved to transistor control node '{control_pin[1]}', not the stage output.",
                )
            )
        used_targets = set()
        for label, target, rationale in measurement_candidates:
            if target in used_targets:
                continue
            used_targets.add(target)
            cfg = {**config, "output": target}
            variations.append(
                _variation(
                    base,
                    label,
                    "wrong_measurement",
                    base_net,
                    cfg,
                    True,
                    rationale,
                    {"output": target, "previous_output": config.get("output")},
                )
            )
            if len(used_targets) >= 4:
                break

        # Missing load / removable part that leaves a dangling node.
        counts = _node_count(base_rows)
        load_candidates = []
        for ri, row in enumerate(base_rows):
            if _kind(row) not in ("R", "C", "L", "D"):
                continue
            after = Counter(counts)
            n_pins = {"Q": 3, "M": 4, "E": 4}.get(_kind(row), 2)
            for node in row[1 : 1 + n_pins]:
                after[node] -= 1
            dangling = []
            for node, count in after.items():
                if node == "0" or count != 1 or counts.get(node, 0) <= count:
                    continue
                # Sole remaining pin must not be an allowed open output.
                remaining = []
                for other_row in base_rows:
                    if other_row is row:
                        continue
                    other_kind = _kind(other_row)
                    other_pins = {"Q": 3, "M": 4, "E": 4}.get(other_kind, 2)
                    for pi, other_node in enumerate(other_row[1 : 1 + other_pins], 1):
                        if other_node == node:
                            remaining.append((other_kind, pi))
                if remaining and all(
                    _open_allowed(kind_value, pi) for kind_value, pi in remaining
                ):
                    dangling.append(node)
            if dangling:
                load_candidates.append((ri, dangling[0]))
        for ri, dangling in load_candidates[:2]:
            row = base_rows[ri]
            rows = [list(r) for index, r in enumerate(base_rows) if index != ri]
            variations.append(
                _variation(
                    base,
                    f"remove_{ri}",
                    "missing_load",
                    _render_rows(rows),
                    config,
                    True,
                    f"Removing {row[0]} leaves node '{dangling}' with a single terminal (open load/return path).",
                    {"removed_row": ri, "component": row[0], "dangling": dangling},
                )
            )
    return _annotate_expected_metadata(variations, {base["id"]: base for base in BASES})


def validate_references(variations):
    """Validate physical mutation semantics without calling the audit engine."""
    issues = []
    bases = {base["id"]: base for base in BASES}
    seen_ids = set()
    for variation in variations:
        vid = variation.get("id")
        if vid in seen_ids:
            issues.append(f"duplicate variation id {vid}")
        seen_ids.add(vid)
        base = bases.get(variation.get("base"))
        if base is None:
            issues.append(f"{vid}: unknown base")
            continue
        try:
            rows = _parse_rows(variation["netlist"])
            base_rows = _parse_rows(base["netlist"])
        except ValueError as ex:
            issues.append(f"{vid}: netlist does not parse: {ex}")
            continue
        kind = variation["mutation_type"]
        expected = variation["expected_fault"]
        rationale = str(variation.get("rationale") or "").strip()
        if not rationale:
            issues.append(f"{vid}: missing physical rationale")
        if kind == "control_valid":
            if expected:
                issues.append(f"{vid}: control marked faulty")
            if variation["netlist"] != base["netlist"]:
                if sorted(variation["netlist"].splitlines()) != sorted(base["netlist"].splitlines()):
                    issues.append(f"{vid}: reordered control is not row-equivalent")
            if variation.get("expected_category") is not None or variation.get("expected_severity") is not None:
                issues.append(f"{vid}: control has unexpected fault metadata")
            continue
        if not expected:
            issues.append(f"{vid}: mutation not marked faulty")
            continue
        if not variation.get("expected_category"):
            issues.append(f"{vid}: missing expected fault category")
        if variation.get("expected_severity") not in ("error", "warning"):
            issues.append(f"{vid}: invalid expected severity")
        if not (
            variation.get("expected_components") or variation.get("expected_nodes")
        ):
            issues.append(f"{vid}: missing expected fault location")
        if variation["netlist"] == base["netlist"] and kind != "wrong_measurement":
            issues.append(f"{vid}: mutation did not alter the netlist")
        if kind in ("broken_wire", "transistor_pin_open"):
            base_nodes = {n for row in base_rows for n in row[1:-1]}
            mut_nodes = Counter(n for row in rows for n in row[1:-1])
            fresh = [n for n in mut_nodes if n not in base_nodes]
            if not fresh or any(mut_nodes[n] != 1 for n in fresh):
                issues.append(f"{vid}: open-wire mutation has no isolated new node")
        elif kind == "bjt_ce_pin_swap":
            changed = [
                (a, b)
                for a, b in zip(base_rows, rows, strict=True)
                if a[0][0] == "Q" and a[1:4] != b[1:4]
            ]
            if not changed or not any(a[1] == b[3] and a[3] == b[1] and a[2] == b[2] for a, b in changed):
                issues.append(f"{vid}: BJT C/E swap not present")
        elif kind == "mosfet_ds_pin_swap":
            if not any(
                a[0][0] == "M" and a[1] == b[3] and a[3] == b[1] and a[2] == b[2] and a[4] == b[4]
                for a, b in zip(base_rows, rows, strict=True)
            ):
                issues.append(f"{vid}: MOSFET D/S swap not present")
        elif kind == "opamp_input_swap":
            if not any(
                a[0][0] == "E" and a[3] == b[4] and a[4] == b[3] and a[1] == b[1]
                for a, b in zip(base_rows, rows, strict=True)
            ):
                issues.append(f"{vid}: op-amp input swap not present")
        elif kind == "shorted_resistor":
            if not any(
                a[0][0] == "R" and a[-1] != "0" and b[-1] == "0"
                for a, b in zip(base_rows, rows, strict=True)
            ):
                issues.append(f"{vid}: no resistor changed to 0 ohm")
        elif kind == "supply_removed":
            if len(rows) != len(base_rows) - 1:
                issues.append(f"{vid}: supply-removal row count mismatch")
        elif kind == "supply_reversed":
            if not any(
                a[0][0] == "V" and a[1] == b[2] and a[2] == b[1] and a[1:3] != b[1:3]
                for a, b in zip(base_rows, rows, strict=True)
            ):
                issues.append(f"{vid}: reversed supply row not found")
        elif kind == "feedback_changed":
            action = variation.get("evidence", {}).get("action")
            if action == "short":
                if not any(
                    a[0][0] in "RCLD" and a[1:3] != b[1:3] and b[1] == b[2]
                    for a, b in zip(base_rows, rows, strict=True)
                ):
                    issues.append(f"{vid}: feedback short not present")
            elif action == "bridge":
                if not any(
                    a[0][0] in "RCLD" and a[1:3] != b[1:3]
                    for a, b in zip(base_rows, rows, strict=True)
                ):
                    issues.append(f"{vid}: feedback bridge not present")
            else:
                issues.append(f"{vid}: feedback mutation missing action")
        elif kind == "wrong_measurement":
            if variation["config"].get("output") == base["config"].get("output"):
                issues.append(f"{vid}: measurement output did not change")
        elif kind == "missing_load":
            if len(rows) != len(base_rows) - 1:
                issues.append(f"{vid}: missing-load row count mismatch")
        else:
            issues.append(f"{vid}: unknown mutation type {kind}")
    return issues


def _ratio(numerator, denominator):
    if not denominator:
        return "N/A"
    return round(numerator / denominator, 4)


def _format_metric(value):
    return "N/A" if value == "N/A" or value is None else f"{value:.3f}"


def _location_matches(issue, expected):
    components = set(expected.get("expected_components") or [])
    nodes = set(expected.get("expected_nodes") or [])
    if not components and not nodes:
        return True
    issue_component = str(issue.get("component") or "")
    issue_components = {
        str(value) for value in (issue.get("components") or []) if value is not None
    }
    issue_nodes = {str(value) for value in (issue.get("nodes") or []) if value is not None}
    if issue_component:
        issue_components.add(issue_component)
    if components and issue_components & components:
        return True
    if nodes and issue_nodes & nodes:
        return True
    return False


def _category_matches(issue, expected):
    return issue.get("category") == expected.get("expected_category")


def _strict_match(issue, expected):
    return _category_matches(issue, expected) and _location_matches(issue, expected)


def evaluate(variations=None):
    """Run the audit on every variation and compute honest metrics.

    Detection is strict: an unrelated warning never counts as catching the
    expected fault.  A fault is detected only by an issue matching both the
    expected physical category and the expected component/node location.
    Severity, category and localization are additionally reported separately.
    """
    from lab.electrical_audit import audit_circuit

    if variations is None:
        variations = generate_variations()
    rows = []
    for variation in variations:
        audit = audit_circuit(variation["netlist"], variation.get("config"))
        issues = [issue for issue in audit.get("issues", []) if isinstance(issue, dict)]
        expected = bool(variation["expected_fault"])
        if expected:
            matched_issues = [
                issue for issue in issues if _strict_match(issue, variation)
            ]
            detected = bool(matched_issues)
            category_correct = any(
                _category_matches(issue, variation) for issue in issues
            )
            localization_correct = any(
                _location_matches(issue, variation) for issue in issues
            )
            severity_correct = any(
                issue.get("severity") == variation.get("expected_severity")
                for issue in matched_issues
            )
        else:
            detected = bool(issues)
            category_correct = False
            localization_correct = False
            severity_correct = False
        rows.append(
            {
                "id": variation["id"],
                "base": variation["base"],
                "mutation_type": variation["mutation_type"],
                "expected_fault": expected,
                "expected_category": variation.get("expected_category"),
                "expected_components": variation.get("expected_components") or [],
                "expected_nodes": variation.get("expected_nodes") or [],
                "expected_severity": variation.get("expected_severity"),
                "detected": detected,
                "correct": detected == expected if expected else not detected,
                "has_findings": bool(issues),
                "unrelated_only": bool(expected and issues and not detected),
                "category_correct": category_correct,
                "localization_correct": localization_correct,
                "severity_correct": severity_correct,
                "error_detected": bool(audit.get("error_count")),
                "codes": [issue.get("code") for issue in issues],
                "categories": [issue.get("category") for issue in issues],
                "severities": [issue.get("severity") for issue in issues],
                "issues": issues,
                "messages": [issue.get("message") for issue in issues],
                "rationale": variation["rationale"],
            }
        )

    def metrics(selected):
        positives = [row for row in selected if row["expected_fault"]]
        negatives = [row for row in selected if not row["expected_fault"]]
        tp = sum(1 for row in positives if row["detected"])
        fn = len(positives) - tp
        fp_controls = sum(1 for row in negatives if row["has_findings"])
        tn_controls = len(negatives) - fp_controls
        unrelated = [row for row in positives if row["unrelated_only"]]
        fp_for_precision = fp_controls + len(unrelated)
        precision = _ratio(tp, tp + fp_for_precision)
        recall = _ratio(tp, tp + fn)
        fpr = _ratio(fp_controls, fp_controls + tn_controls)
        fnr = _ratio(fn, tp + fn)
        category_rate = _ratio(
            sum(1 for row in positives if row["category_correct"]), len(positives)
        )
        localization_rate = _ratio(
            sum(1 for row in positives if row["localization_correct"]),
            len(positives),
        )
        severity_rate = _ratio(
            sum(
                1
                for row in positives
                if row["detected"] and row["severity_correct"]
            ),
            tp,
        )
        return {
            "total": len(selected),
            "positives": len(positives),
            "negatives": len(negatives),
            "tp": tp,
            "fn": fn,
            "fp": fp_for_precision,
            "fp_controls": fp_controls,
            "tn": tn_controls,
            "unrelated_fault_cases": len(unrelated),
            "precision": precision,
            "recall": recall,
            "fault_presence_detection_rate": recall,
            "false_positive_rate": fpr,
            "false_negative_rate": fnr,
            "correct_category_rate": category_rate,
            "correct_localization_rate": localization_rate,
            "correct_severity_rate": severity_rate,
            "false_positives": [
                row["id"] for row in negatives if row["has_findings"]
            ],
            "unrelated_finding_ids": [row["id"] for row in unrelated],
            "false_negatives": [
                row["id"] for row in positives if not row["detected"]
            ],
        }

    by_type = defaultdict(list)
    for row in rows:
        by_type[row["mutation_type"]].append(row)
    return {
        "total": len(rows),
        "reference_validation_issues": validate_references(variations),
        "overall": metrics(rows),
        "by_type": {
            kind: metrics(selected) for kind, selected in sorted(by_type.items())
        },
        "rows": rows,
    }


def format_report(report):
    lines = [
        "# Electrical mutation benchmark",
        "",
        f"Total variations: {report['total']}",
        f"Reference validation issues: {len(report['reference_validation_issues'])}",
        "",
        "| Type | N | TP | FP | FN | TN | Precision | Recall | FPR | FNR | Category | Localization | Severity |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for kind, row in report["by_type"].items():
        lines.append(
            f"| {kind} | {row['total']} | {row['tp']} | {row['fp']} | {row['fn']} | "
            f"{row['tn']} | {_format_metric(row['precision'])} | "
            f"{_format_metric(row['recall'])} | {_format_metric(row['false_positive_rate'])} | "
            f"{_format_metric(row['false_negative_rate'])} | "
            f"{_format_metric(row['correct_category_rate'])} | "
            f"{_format_metric(row['correct_localization_rate'])} | "
            f"{_format_metric(row['correct_severity_rate'])} |"
        )
    overall = report["overall"]
    lines.extend(
        [
            "",
            f"Overall: TP={overall['tp']} FP={overall['fp']} FN={overall['fn']} "
            f"TN={overall['tn']} precision={_format_metric(overall['precision'])} "
            f"recall={_format_metric(overall['recall'])} "
            f"FPR={_format_metric(overall['false_positive_rate'])} "
            f"FNR={_format_metric(overall['false_negative_rate'])} "
            f"category={_format_metric(overall['correct_category_rate'])} "
            f"localization={_format_metric(overall['correct_localization_rate'])} "
            f"severity={_format_metric(overall['correct_severity_rate'])}",
        ]
    )
    if overall["false_positives"]:
        lines.append("False positives (controls): " + ", ".join(overall["false_positives"]))
    if overall["unrelated_finding_ids"]:
        lines.append(
            "Unrelated findings on faulty circuits (not counted as detections): "
            + ", ".join(overall["unrelated_finding_ids"])
        )
    if overall["false_negatives"]:
        lines.append("False negatives: " + ", ".join(overall["false_negatives"]))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print JSON instead of markdown")
    args = parser.parse_args(argv)
    variations = generate_variations()
    report = evaluate(variations)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

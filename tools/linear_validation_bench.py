"""Deterministic independent validation bench for linear DC constraints/MNA.

Generates at least 500 deterministic random linear circuits (valid and faulty)
with varied topologies, node names, component values and source polarities.
Fault labels come from construction (KVL/KCL/floating construction rules),
not from the solver output.  A representative subset of valid circuits is also
compared against real ngspice DC operating-point results.

Run from the project root:

    python tools/linear_validation_bench.py
    python tools/linear_validation_bench.py --json --ngspice-samples 30
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_SEED = 20261221
DEFAULT_COUNT = 560
DEFAULT_NGSPICE_SAMPLES = 40
RESISTOR_VALUES = [
    "100",
    "220",
    "470",
    "680",
    "1k",
    "1.5k",
    "2.2k",
    "3.3k",
    "4.7k",
    "10k",
    "22k",
    "47k",
    "100k",
]
VOLTAGE_VALUES = ["0.5", "1", "2", "3", "5", "9", "12", "15"]
CURRENT_VALUES = ["100u", "500u", "1m", "2m", "5m"]
CAP_VALUES = ["1n", "10n", "100n", "1u", "10u"]
INDUCTOR_VALUES = ["1m", "10m", "100m"]


def _node_name(rng, used):
    while True:
        letters = "".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(3))
        candidate = f"n{letters}{rng.randint(1, 99)}"
        if candidate != "0" and candidate not in used:
            used.add(candidate)
            return candidate


def _new_rows_builder(rng):
    rows = []
    counters = Counter()

    def add(name_prefix, node_list, value):
        counters[name_prefix] += 1
        name = f"{name_prefix}{counters[name_prefix]}"
        rows.append([name, *node_list, str(value)])
        return name

    return rows, add, counters


def _random_valid_circuit(rng, index):
    rows, add, _counters = _new_rows_builder(rng)
    used = {"0"}
    node_count = rng.randint(3, 7)
    nodes = [_node_name(rng, used) for _ in range(node_count)]
    all_nodes = ["0", *nodes]

    # Random spanning tree of resistors over all nodes including ground.
    connected = ["0"]
    remaining = list(nodes)
    rng.shuffle(remaining)
    resistor_edges = []
    for node in remaining:
        parent = rng.choice(connected)
        value = rng.choice(RESISTOR_VALUES)
        a, b = (node, parent) if rng.random() < 0.5 else (parent, node)
        name = add("R", [a, b], value)
        resistor_edges.append(name)
        connected.append(node)

    # Extra mesh resistors.
    existing_pairs = {
        frozenset((rows[int(name[1:]) - 1][1], rows[int(name[1:]) - 1][2]))
        for name in resistor_edges
    }
    extra = rng.randint(0, min(3, node_count))
    attempts = 0
    while extra > 0 and attempts < 20:
        attempts += 1
        a, b = rng.sample(all_nodes, 2)
        pair = frozenset((a, b))
        if pair in existing_pairs:
            continue
        existing_pairs.add(pair)
        add(
            "R",
            [a, b] if rng.random() < 0.5 else [b, a],
            rng.choice(RESISTOR_VALUES),
        )
        extra -= 1

    # Grounded voltage sources with randomized polarity/orientation.
    source_nodes = rng.sample(nodes, rng.randint(1, min(3, len(nodes))))
    for node in source_nodes:
        magnitude = rng.choice(VOLTAGE_VALUES)
        if rng.random() < 0.5:
            # Either flip the source orientation or the numeric sign; both
            # occur naturally and exercise polarity handling.
            value = magnitude if rng.random() < 0.5 else "-" + magnitude
            add("V", [node, "0"], value)
        else:
            value = magnitude if rng.random() < 0.5 else "-" + magnitude
            add("V", ["0", node], value)

    # Independent current sources between arbitrary distinct nodes.
    for _ in range(rng.randint(0, 2)):
        a, b = rng.sample(all_nodes, 2)
        magnitude = rng.choice(CURRENT_VALUES)
        value = magnitude if rng.random() < 0.5 else "-" + magnitude
        add("I", [a, b] if rng.random() < 0.5 else [b, a], value)

    # Capacitors are DC-open but randomly connected in the topology.
    for _ in range(rng.randint(0, 2)):
        a, b = rng.sample(all_nodes, 2)
        add("C", [a, b] if rng.random() < 0.5 else [b, a], rng.choice(CAP_VALUES))

    # Add inductors by splitting resistor branches in series with L; this
    # keeps the DC network connected and conflict-free while exercising the
    # ideal-inductor DC short equivalence.
    for _ in range(rng.randint(0, 2)):
        resistor_rows = [row for row in rows if row[0].startswith("R")]
        if not resistor_rows:
            break
        target = rng.choice(resistor_rows)
        p, n = target[1], target[2]
        value = target[3]
        new_node = _node_name(rng, used)
        target[1], target[2], target[3] = p, new_node, value
        add("L", [p, new_node], rng.choice(INDUCTOR_VALUES))
        add("R", [new_node, n], value)
        nodes.append(new_node)
        all_nodes.append(new_node)

    # Some circuits include a linear VCVS (E) with a resistive load.
    if rng.random() < 0.16 and len(nodes) >= 2:
        plus, minus = rng.sample(nodes, 2)
        out = _node_name(rng, used)
        gain = rng.choice(["2", "3", "5", "10", "-2", "-5"])
        add("E", [out, "0", plus, minus], gain)
        add("R", [out, "0"], rng.choice(RESISTOR_VALUES))
        nodes.append(out)
        all_nodes.append(out)

    rng.shuffle(rows)
    netlist = "\n".join(" ".join(row) for row in rows)
    return {
        "id": f"valid-{index:04d}",
        "kind": "valid",
        "mutation_type": "valid_random_linear",
        "expected_fault": False,
        "expected_status": "solved",
        "expected_category": None,
        "netlist": netlist,
        "rationale": "Randomly generated connected linear DC network with grounded ideal sources.",
    }


def _prefix_valid_rows(rng, node_count=3):
    """Small random grounded linear circuit used as a decoy main network."""
    rows, add, _counters = _new_rows_builder(rng)
    used = {"0"}
    nodes = [_node_name(rng, used) for _ in range(node_count)]
    connected = ["0"]
    for node in nodes:
        parent = rng.choice(connected)
        add("R", [node, parent], rng.choice(RESISTOR_VALUES))
        connected.append(node)
    node = rng.choice(nodes)
    add("V", [node, "0"], rng.choice(VOLTAGE_VALUES))
    a, b = rng.sample(["0", *nodes], 2)
    add("R", [a, b], rng.choice(RESISTOR_VALUES))
    return rows, add, used, nodes


def _random_faulty_circuit(rng, index, fault_kind):
    rows, add, used, nodes = _prefix_valid_rows(rng)
    rationale = ""
    if fault_kind == "inconsistent_voltage_loop":
        length = rng.randint(3, 7)
        loop_nodes = [_node_name(rng, used) for _ in range(length - 1)]
        sequence = ["0", *loop_nodes, "0"]
        values = []
        for i in range(length):
            if i < length - 1:
                val = rng.choice(VOLTAGE_VALUES)
                if rng.random() < 0.5:
                    val = "-" + val
                values.append(val)
            else:
                # Choose the closing edge value so the loop sum is certainly
                # inconsistent by a visible margin.
                previous_total = sum(float(v) for v in values)
                closing = rng.choice([v for v in VOLTAGE_VALUES if v != "0.5"])
                # Orient/sign the closing voltage so the loop residual is
                # plainly nonzero (never accidentally consistent).
                candidates = [closing, "-" + closing]
                if min(abs(previous_total + float(c)) for c in candidates) < 0.5:
                    closing = "15"
                    candidates = [closing, "-" + closing]
                    if min(abs(previous_total + float(c)) for c in candidates) < 0.5:
                        closing = "12"
                        candidates = [closing, "-" + closing]
                closing = max(candidates, key=lambda c: abs(previous_total + float(c)))
                values.append(closing)
        for i, val in enumerate(values):
            p, n = sequence[i], sequence[i + 1]
            if rng.random() < 0.5:
                p, n = n, p
                val = str(-float(val))
            add("V", [p, n], val)
        load_node = rng.choice(loop_nodes) if loop_nodes else "0"
        add("R", [load_node, "0"], rng.choice(RESISTOR_VALUES))
        rationale = (
            "Closed chain of ideal voltage sources has nonzero algebraic sum "
            "around the loop (arbitrary length KVL contradiction)."
        )
        expected_category = "voltage_constraint"
    elif fault_kind == "conflicting_sources":
        a, b = rng.sample(["0", *nodes], 2)
        first = rng.choice(VOLTAGE_VALUES)
        second = rng.choice([v for v in VOLTAGE_VALUES if v != first])
        add("V", [a, b] if rng.random() < 0.5 else [b, a], first)
        add("V", [a, b] if rng.random() < 0.5 else [b, a], second)
        rationale = (
            "Two ideal voltage sources are connected across the same node pair "
            "with different values (parallel conflicting constraints)."
        )
        expected_category = "voltage_constraint"
    elif fault_kind == "transitive_zero_ohm_conflict":
        a = _node_name(rng, used)
        b = _node_name(rng, used)
        va = rng.choice(VOLTAGE_VALUES)
        vb = rng.choice([v for v in VOLTAGE_VALUES if v != va])
        add("V", [a, "0"], va)
        add("V", [b, "0"], vb)
        chain = [a]
        for _ in range(rng.randint(2, 6)):
            chain.append(_node_name(rng, used))
        chain.append(b)
        for left, right in zip(chain, chain[1:]):
            add("R", [left, right], "0")
        add("R", [b, "0"], rng.choice(RESISTOR_VALUES))
        rationale = (
            "Two different ideal voltage-source potentials are tied together "
            "through a transitive chain of zero-ohm resistors."
        )
        expected_category = "voltage_constraint"
    elif fault_kind == "inductor_dc_conflict":
        a = _node_name(rng, used)
        b = _node_name(rng, used)
        va = rng.choice(VOLTAGE_VALUES)
        vb = rng.choice([v for v in VOLTAGE_VALUES if v != va])
        add("V", [a, "0"], va)
        add("L", [a, b], rng.choice(INDUCTOR_VALUES))
        add("V", [b, "0"], vb)
        add("R", [a, "0"], rng.choice(RESISTOR_VALUES))
        rationale = (
            "At DC an ideal inductor is a 0 V short between two nodes fixed to "
            "different potentials by ideal voltage sources (DC vs transient distinction)."
        )
        expected_category = "voltage_constraint"
    elif fault_kind == "current_source_cutset":
        isolated = _node_name(rng, used)
        magnitude = rng.choice(CURRENT_VALUES)
        sign = magnitude if rng.random() < 0.5 else "-" + magnitude
        add("I", ["0", isolated] if rng.random() < 0.5 else [isolated, "0"], sign)
        rationale = (
            "An isolated node is connected only through an ideal current source; "
            "the cutset has nonzero net boundary current and cannot satisfy KCL."
        )
        expected_category = "current_constraint"
    elif fault_kind == "floating_subnetwork":
        a = _node_name(rng, used)
        b = _node_name(rng, used)
        c = _node_name(rng, used)
        add("R", [a, b], rng.choice(RESISTOR_VALUES))
        add("R", [b, c], rng.choice(RESISTOR_VALUES))
        add("R", [c, a], rng.choice(RESISTOR_VALUES))
        if rng.random() < 0.5:
            add("C", [c, rng.choice(nodes)], rng.choice(CAP_VALUES))
        rationale = (
            "A resistor subnetwork has no DC reference path to ground 0 "
            "(optionally separated by a DC-open capacitor)."
        )
        expected_category = "floating_network"
    else:
        raise ValueError(f"unknown fault kind {fault_kind}")

    rng.shuffle(rows)
    netlist = "\n".join(" ".join(row) for row in rows)
    expected_status = (
        "underdetermined" if fault_kind == "floating_subnetwork" else "inconsistent"
    )
    return {
        "id": f"faulty-{fault_kind}-{index:04d}",
        "kind": "faulty",
        "mutation_type": fault_kind,
        "expected_fault": True,
        "expected_status": expected_status,
        "expected_category": expected_category,
        "netlist": netlist,
        "rationale": rationale,
    }


FAULT_KINDS = [
    "inconsistent_voltage_loop",
    "conflicting_sources",
    "transitive_zero_ohm_conflict",
    "inductor_dc_conflict",
    "current_source_cutset",
    "floating_subnetwork",
]


def generate_variations(count=DEFAULT_COUNT, seed=DEFAULT_SEED):
    """Return deterministic >=500 mixed valid/faulty linear circuits."""
    if count < 500:
        count = 500
    rng = random.Random(seed)
    variations = []
    valid_target = int(count * 0.54)
    redundant_target = max(8, int(count * 0.03))
    faulty_target = count - valid_target - redundant_target
    for index in range(valid_target):
        variations.append(_random_valid_circuit(rng, index))
    # Redundant but consistent voltage constraints are valid circuits with
    # non-unique branch currents; keep them in the valid control group.
    for index in range(redundant_target):
        rows, add, used, _nodes = _prefix_valid_rows(rng)
        node = _node_name(rng, used)
        value = rng.choice(VOLTAGE_VALUES)
        add("V", [node, "0"], value)
        orientation = rng.random() < 0.5
        add("V", ["0", node] if orientation else [node, "0"], "-" + value if orientation else value)
        add("R", [node, "0"], rng.choice(RESISTOR_VALUES))
        rng.shuffle(rows)
        variations.append(
            {
                "id": f"valid-redundant-{index:04d}",
                "kind": "valid_redundant",
                "mutation_type": "valid_redundant_consistent",
                "expected_fault": False,
                "expected_status": "underdetermined",
                "expected_category": None,
                "netlist": "\n".join(" ".join(row) for row in rows),
                "rationale": (
                    "Two consistent ideal voltage constraints drive the same "
                    "node; branch currents are non-unique but voltages are consistent."
                ),
            }
        )
    for index in range(faulty_target):
        fault_kind = FAULT_KINDS[index % len(FAULT_KINDS)]
        variations.append(_random_faulty_circuit(rng, index, fault_kind))
    return variations


def _ngspice_executable():
    return (
        os.getenv("NGSPICE")
        or shutil.which("ngspice")
        or str(Path.home() / "AppData/Local/ScopeSense/ngspice_fftw.exe")
    )


def _ngspice_probes(rows):
    """Collect print expressions matching MNA's branch-current convention."""
    queries = []
    for name, nodes, value in rows:
        kind = name[0].upper()
        if kind in ("R", "V", "L", "E"):
            if kind in ("R", "E"):
                queries.append((name, f"@{name.lower()}[i]"))
            else:
                queries.append((name, f"i({name.lower()})"))
    # Node voltages for every non-ground node.
    node_names = sorted(
        {
            node
            for _name, nodes, _value in rows
            for node in nodes
        }
        - {"0"}
    )
    for node in node_names:
        queries.append(("v:" + node, f"v({node})"))
    return queries


def _run_ngspice_dc(netlist, timeout=10):
    from lab.spice import parse

    parsed_rows = parse(netlist, allow_missing=True)
    probes = _ngspice_probes(parsed_rows)
    print_expr = " ".join(expr for _key, expr in probes)
    deck = (
        "* linear validation deck\n"
        + str(netlist).strip()
        + "\n.control\nset numdgt=12\nop\n"
        + f"print {print_expr}\n"
        + "quit\n.endc\n.end\n"
    )
    exe = _ngspice_executable()
    try:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "lab.cir").write_text(deck, encoding="ascii")
            result = subprocess.run(
                [exe, "-n", "-b", "-o", "batch.log", "lab.cir"],
                cwd=folder,
                timeout=timeout,
                capture_output=True,
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            log_path = root / "batch.log"
            log = log_path.read_text(encoding="utf-8", errors="ignore") if log_path.exists() else ""
            if result.returncode != 0:
                return {
                    "ok": False,
                    "error": (log or result.stderr or f"ngspice exit {result.returncode}").strip()[:240],
                }
            if re.search(r"(?im)^\s*Error:", log):
                return {"ok": False, "error": log.strip()[:240]}
            values = {}
            for line in log.splitlines():
                match = re.match(
                    r"^\s*([^=]+?)\s*=\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*$",
                    line,
                )
                if not match:
                    continue
                key = match.group(1).strip().lower().replace(" ", "")
                values[key] = float(match.group(2))
            nodes = {}
            currents = {}
            missing = []
            for key, expr in probes:
                normalized = expr.lower().replace(" ", "")
                if key.startswith("v:"):
                    if normalized in values:
                        nodes[key[2:]] = values[normalized]
                    else:
                        missing.append(normalized)
                else:
                    if normalized in values:
                        currents[key] = values[normalized]
                    else:
                        missing.append(normalized)
            if missing:
                return {
                    "ok": False,
                    "error": "ngspice output missing probes: " + ", ".join(missing[:4]),
                    "log": log[:240],
                }
            return {"ok": True, "node_voltages": nodes, "branch_currents": currents, "log": log}
    except (OSError, subprocess.SubprocessError) as ex:
        return {"ok": False, "error": str(ex)[:240]}


def _ngspice_kcl_and_power(rows, ng_nodes, ng_currents):
    """Compute KCL and power residuals from ngspice node/current results."""
    voltages = {"0": 0.0, **ng_nodes}
    currents = dict(ng_currents)
    # Current sources have the netlist-defined branch current.
    for name, nodes, value in rows:
        if name[0].upper() == "I":
            from lab.spice import scalar

            currents[name] = float(scalar(value))
    residual = defaultdict(float)
    for name, nodes, _value in rows:
        p, n = nodes[0], nodes[1]
        current = currents.get(name, 0.0)
        residual[p] += current
        residual[n] -= current
    kcl_max = max((abs(value) for value in residual.values()), default=0.0)
    total_power = 0.0
    for name, nodes, _value in rows:
        p, n = nodes[0], nodes[1]
        current = currents.get(name, 0.0)
        total_power += (voltages[p] - voltages[n]) * current
    return kcl_max, abs(total_power)


def compare_with_ngspice(netlist):
    from lab.linear_mna import solve_linear_dc
    from lab.spice import parse

    mna = solve_linear_dc(netlist)
    ng = _run_ngspice_dc(netlist)
    if not ng.get("ok"):
        return {"ok": False, "mna": mna, "error": ng.get("error", "ngspice failed")}
    rows = parse(netlist, allow_missing=True)
    node_errors = []
    for node, expected in ng["node_voltages"].items():
        actual = mna["node_voltages"].get(node)
        if actual is None:
            return {"ok": False, "mna": mna, "error": f"MNA missing node {node}"}
        node_errors.append(abs(actual - expected))
    branch_errors = []
    for name, expected in ng["branch_currents"].items():
        actual = mna["branch_currents"].get(name)
        if actual is None:
            return {"ok": False, "mna": mna, "error": f"MNA missing branch current {name}"}
        branch_errors.append(abs(actual - expected))
    ng_kcl, ng_power = _ngspice_kcl_and_power(
        rows, ng["node_voltages"], ng["branch_currents"]
    )
    return {
        "ok": True,
        "mna_status": mna["status"],
        "max_node_voltage_error": max(node_errors, default=0.0),
        "mean_node_voltage_error": (
            sum(node_errors) / len(node_errors) if node_errors else 0.0
        ),
        "max_branch_current_error": max(branch_errors, default=0.0),
        "mean_branch_current_error": (
            sum(branch_errors) / len(branch_errors) if branch_errors else 0.0
        ),
        "node_count": len(node_errors),
        "branch_count": len(branch_errors),
        "kcl_residual_mna": mna.get("kcl_max_residual") or 0.0,
        "power_balance_error_mna": mna.get("power_balance_error") or 0.0,
        "kcl_residual_ngspice": ng_kcl,
        "power_balance_error_ngspice": ng_power,
        "ngspice_nodes": ng["node_voltages"],
        "ngspice_currents": ng["branch_currents"],
    }


def evaluate(variations=None, *, seed=DEFAULT_SEED, count=DEFAULT_COUNT, ngspice_samples=DEFAULT_NGSPICE_SAMPLES):
    from lab.electrical_constraints import analyze_constraints
    from lab.linear_mna import solve_linear_dc

    if variations is None:
        variations = generate_variations(count=count, seed=seed)
    rows = []
    by_type = defaultdict(list)
    for variation in variations:
        mna = solve_linear_dc(variation["netlist"])
        constraints = analyze_constraints(variation["netlist"])
        expected_status = variation["expected_status"]
        status_ok = mna.get("status") == expected_status
        constraints_has_findings = bool(constraints.get("has_findings"))
        if variation["expected_fault"]:
            detected = constraints_has_findings or mna.get("status") in (
                "inconsistent",
                "underdetermined",
            )
            classification_correct = status_ok and detected
        else:
            detected = False
            classification_correct = status_ok and not constraints.get("has_findings")
        row = {
            "id": variation["id"],
            "kind": variation["kind"],
            "mutation_type": variation["mutation_type"],
            "expected_fault": variation["expected_fault"],
            "expected_status": expected_status,
            "mna_status": mna.get("status"),
            "mna_supported": mna.get("supported"),
            "mna_consistent": mna.get("consistent"),
            "mna_unique": mna.get("unique"),
            "mna_singular": mna.get("singular"),
            "constraints_status": constraints.get("status"),
            "constraints_findings": constraints_has_findings,
            "constraints_codes": [issue.get("code") for issue in constraints.get("issues", [])],
            "classification_correct": classification_correct,
            "status_correct": status_ok,
            "rationale": variation["rationale"],
        }
        rows.append(row)
        by_type[variation["mutation_type"]].append(row)

    def group_metrics(selected):
        total = len(selected)
        correct = sum(1 for row in selected if row["classification_correct"])
        status_ok = sum(1 for row in selected if row["status_correct"])
        return {
            "total": total,
            "classification_correct": correct,
            "accuracy": round(correct / total, 4) if total else "N/A",
            "status_accuracy": round(status_ok / total, 4) if total else "N/A",
        }

    valid_rows = [
        row
        for row, variation in zip(rows, variations, strict=True)
        if not variation["expected_fault"] and variation["expected_status"] == "solved"
    ]
    # Representative deterministic subset spread across the generated valid
    # circuits (includes varied topologies/values/names/polarities).
    sample_rows = []
    sample_variations = []
    if valid_rows and ngspice_samples > 0:
        total_valid = len(valid_rows)
        wanted = min(int(ngspice_samples), total_valid)
        if wanted == 1:
            indices = [0]
        else:
            indices = sorted(
                {
                    round(i * (total_valid - 1) / (wanted - 1))
                    for i in range(wanted)
                }
            )
        valid_lookup = {
            variation["id"]: variation
            for variation in variations
            if not variation["expected_fault"]
            and variation["expected_status"] == "solved"
        }
        sample_rows = [valid_rows[i] for i in indices]
        sample_variations = [valid_lookup[row["id"]] for row in sample_rows]
    comparisons = []
    for variation in sample_variations:
        comparison = compare_with_ngspice(variation["netlist"])
        comparison["id"] = variation["id"]
        comparisons.append(comparison)
    successful = [item for item in comparisons if item.get("ok")]
    failed = [
        {"id": item["id"], "error": item.get("error")}
        for item in comparisons
        if not item.get("ok")
    ]

    def maximum(key):
        values = [float(item[key]) for item in successful if item.get(key) is not None]
        return max(values) if values else None

    ngspice_summary = {
        "requested_samples": len(sample_variations),
        "successful_samples": len(successful),
        "failed_samples": failed,
        "max_node_voltage_error": maximum("max_node_voltage_error"),
        "mean_node_voltage_error": (
            round(
                sum(float(item["mean_node_voltage_error"]) for item in successful)
                / len(successful),
                9,
            )
            if successful
            else None
        ),
        "max_branch_current_error": maximum("max_branch_current_error"),
        "mean_branch_current_error": (
            round(
                sum(float(item["mean_branch_current_error"]) for item in successful)
                / len(successful),
                9,
            )
            if successful
            else None
        ),
        "max_kcl_residual_mna": maximum("kcl_residual_mna"),
        "max_power_balance_error_mna": maximum("power_balance_error_mna"),
        "max_kcl_residual_ngspice": maximum("kcl_residual_ngspice"),
        "max_power_balance_error_ngspice": maximum("power_balance_error_ngspice"),
    }
    return {
        "seed": seed,
        "total": len(rows),
        "valid_total": sum(1 for row in rows if not row["expected_fault"]),
        "faulty_total": sum(1 for row in rows if row["expected_fault"]),
        "variation_counts": dict(sorted(Counter(variation["mutation_type"] for variation in variations).items())),
        "classification": {
            "overall": group_metrics(rows),
            "by_type": {
                kind: group_metrics(selected)
                for kind, selected in sorted(by_type.items())
            },
        },
        "ngspice": ngspice_summary,
        "ngspice_comparisons": comparisons,
        "rows": rows,
    }


def format_report(report):
    lines = [
        "# Independent linear validation benchmark",
        "",
        f"Seed: {report['seed']}",
        f"Total variations: {report['total']} "
        f"(valid={report['valid_total']}, faulty={report['faulty_total']})",
        "",
        "| Type | N | Classification accuracy | Status accuracy |",
        "| --- | ---: | ---: | ---: |",
    ]
    for kind, metrics in report["classification"]["by_type"].items():
        lines.append(
            f"| {kind} | {metrics['total']} | {metrics['accuracy']} | "
            f"{metrics['status_accuracy']} |"
        )
    overall = report["classification"]["overall"]
    ng = report["ngspice"]
    lines.extend(
        [
            "",
            f"Overall classification accuracy: {overall['accuracy']} "
            f"({overall['classification_correct']}/{overall['total']})",
            "",
            "## ngspice comparison (representative valid subset)",
            f"Samples: {ng['successful_samples']}/{ng['requested_samples']} successful",
            f"Max node voltage error: {ng['max_node_voltage_error']}",
            f"Mean node voltage error: {ng['mean_node_voltage_error']}",
            f"Max branch current error: {ng['max_branch_current_error']}",
            f"Mean branch current error: {ng['mean_branch_current_error']}",
            f"Max MNA KCL residual: {ng['max_kcl_residual_mna']}",
            f"Max MNA power balance error: {ng['max_power_balance_error_mna']}",
            f"Max ngspice KCL residual: {ng['max_kcl_residual_ngspice']}",
            f"Max ngspice power balance error: {ng['max_power_balance_error_ngspice']}",
        ]
    )
    if ng["failed_samples"]:
        lines.append("Failed samples:")
        for item in ng["failed_samples"]:
            lines.append(f"- {item['id']}: {item['error']}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print JSON instead of markdown")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument("--ngspice-samples", type=int, default=DEFAULT_NGSPICE_SAMPLES)
    args = parser.parse_args(argv)
    variations = generate_variations(count=args.count, seed=args.seed)
    report = evaluate(
        variations,
        seed=args.seed,
        count=args.count,
        ngspice_samples=args.ngspice_samples,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

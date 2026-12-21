"""General DC electrical constraint analysis for SPICE netlists.

This module checks the constraints that a DC operating point must satisfy
without assuming that ngspice convergence proves electrical sanity:

* arbitrary-length ideal voltage loops (including polarity);
* transitive zero-ohm resistor and ideal-inductor DC shorts using a weighted
  union-find;
* redundant but consistent voltage constraints;
* floating/disconnected DC subnetworks and missing reference paths;
* capacitor DC isolation;
* current-source cutsets where KCL cannot be balanced.

The module is intentionally independent of the nonlinear devices themselves:
voltage-source/inductor/zero-ohm constraints and DC connectivity are general
topological constraints.  Linear MNA (``lab.linear_mna``) complements this for
numerical solutions of supported linear circuits.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque

from .spice import parse, scalar

GROUND = "0"
DEFAULT_TOL = 1e-9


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


def _nodes_for(row):
    name, nodes, value = row
    kind = _device_kind(name)
    if kind in ("R", "C", "L", "D", "V", "I"):
        return list(nodes[:2])
    if kind == "Q":
        return list(nodes[:3])
    if kind in ("M", "E"):
        return list(nodes[:4])
    return list(nodes)


def _pin_roles(device):
    name, nodes, _value = device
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


class WeightedUnionFind:
    """Union-find that stores potential differences between nodes.

    ``diff[x]`` is ``potential(x) - potential(parent[x])``.  ``union(a, b,
    value)`` imposes ``potential(a) - potential(b) = value`` and returns
    whether the constraint was consistent.  ``find`` returns ``(root,
    potential(x) - potential(root))``.
    """

    def __init__(self):
        self.parent = {}
        self.size = {}
        self.diff = {}

    def add(self, x):
        if x not in self.parent:
            self.parent[x] = x
            self.size[x] = 1
            self.diff[x] = 0.0

    def find(self, x):
        self.add(x)
        if self.parent[x] == x:
            return x, 0.0
        root, parent_diff = self.find(self.parent[x])
        self.diff[x] += parent_diff
        self.parent[x] = root
        return root, self.diff[x]

    def implied_difference(self, a, b):
        ra, da = self.find(a)
        rb, db = self.find(b)
        if ra != rb:
            return None
        return da - db

    def union(self, a, b, value):
        """Impose pot(a) - pot(b) = value; return (ok, actual_difference)."""
        ra, da = self.find(a)
        rb, db = self.find(b)
        if ra == rb:
            actual = da - db
            ok = math.isclose(actual, value, rel_tol=1e-9, abs_tol=DEFAULT_TOL)
            return ok, actual
        if self.size[ra] < self.size[rb]:
            # Attach ra below rb: pot(a)-pot(b) = value
            # pot(ra)-pot(rb) = value - da + db
            self.parent[ra] = rb
            self.diff[ra] = value - da + db
            self.size[rb] += self.size[ra]
        else:
            # Attach rb below ra: pot(rb)-pot(ra) = -value + da - db
            self.parent[rb] = ra
            self.diff[rb] = da - db - value
            self.size[ra] += self.size[rb]
        return True, value


def _issue(code, message, severity="error", category="voltage_constraint", **extra):
    item = {
        "code": code,
        "message": str(message),
        "severity": severity if severity in ("error", "warning") else "warning",
        "category": category,
    }
    for key, value in extra.items():
        if value is not None:
            item[key] = value
    return item


def _parse_rows(net, rows):
    if rows is not None:
        parsed = []
        for row in rows:
            if isinstance(row, (list, tuple)) and len(row) == 3:
                name, nodes, value = row
                parsed.append(
                    (
                        str(name).upper(),
                        [str(n).lower() for n in nodes],
                        str(value),
                    )
                )
        return parsed, ""
    if isinstance(net, (list, tuple)):
        text = "\n".join(str(line) for line in net)
    else:
        text = "" if net is None else str(net)
    if not text.strip():
        return [], text
    return parse(text, allow_missing=True), text


def _constraints_from_rows(rows):
    constraints = []
    inductors = []
    zero_resistors = []
    for name, nodes, value in rows:
        name = name.upper()
        kind = _device_kind(name)
        if kind == "V":
            number = _numeric(value)
            if number is None:
                continue
            constraints.append(
                {
                    "component": name,
                    "kind": "voltage_source",
                    "p": nodes[0],
                    "n": nodes[1],
                    "value": number,
                    "value_text": value,
                }
            )
        elif kind == "L":
            inductors.append(name)
            constraints.append(
                {
                    "component": name,
                    "kind": "inductor",
                    "p": nodes[0],
                    "n": nodes[1],
                    "value": 0.0,
                    "value_text": value,
                }
            )
        elif kind == "R":
            number = _numeric(value)
            if number is not None and math.isclose(number, 0.0, abs_tol=1e-15):
                zero_resistors.append(name)
                constraints.append(
                    {
                        "component": name,
                        "kind": "zero_ohm_resistor",
                        "p": nodes[0],
                        "n": nodes[1],
                        "value": 0.0,
                        "value_text": value,
                    }
                )
    return constraints, inductors, zero_resistors


def _path_between(accepted, start, target):
    """Find a constraint path start -> target and return edge records."""
    if start == target:
        return []
    adjacency = defaultdict(list)
    for edge in accepted:
        a, b = edge["p"], edge["n"]
        val = edge["value"]
        adjacency[a].append((b, -val, edge))  # pot(b) - pot(a) = -value
        adjacency[b].append((a, val, edge))
    queue = deque([start])
    previous = {start: None}
    while queue:
        current = queue.popleft()
        if current == target:
            break
        for neighbour, _delta, edge in adjacency.get(current, ()):
            if neighbour in previous:
                continue
            previous[neighbour] = (current, edge)
            queue.append(neighbour)
    if target not in previous:
        return []
    path = []
    current = target
    while previous[current] is not None:
        parent_node, edge = previous[current]
        path.append(edge)
        current = parent_node
    path.reverse()
    return path


def _format_constraint(edge):
    return (
        f"{edge['component']}({edge['p']} - {edge['n']} = "
        f"{edge['value']:g} V)"
    )


def _solve_voltage_constraints(constraints):
    uf = WeightedUnionFind()
    accepted = []
    conflicts = []
    redundant = []
    for edge in constraints:
        p, n, value = edge["p"], edge["n"], edge["value"]
        uf.add(p)
        uf.add(n)
        ok, actual = uf.union(p, n, value)
        if ok:
            if accepted:
                path_edges = _path_between(accepted, p, n)
                if path_edges:
                    # Existing path already implied a value and this edge
                    # agreed with it; it is redundant but consistent.
                    redundant.append(
                        {
                            "component": edge["component"],
                            "kind": edge["kind"],
                            "value": value,
                            "path_components": [
                                item["component"] for item in path_edges
                            ],
                        }
                    )
            accepted.append(edge)
            continue
        path_edges = _path_between(accepted, p, n)
        actual_diff = uf.implied_difference(p, n)
        if actual_diff is None:
            actual_diff = actual
        mismatch = actual_diff - value
        involved = [edge] + path_edges
        kinds = {item["kind"] for item in involved}
        components = []
        for item in involved:
            if item["component"] not in components:
                components.append(item["component"])
        nodes = []
        for item in involved:
            for node in (item["p"], item["n"]):
                if node not in nodes:
                    nodes.append(node)
        includes_inductor = "inductor" in kinds
        includes_zero = "zero_ohm_resistor" in kinds
        path_text = " -> ".join(_format_constraint(item) for item in involved)
        if includes_inductor:
            cause = (
                "At the DC operating point an ideal inductor is a 0 V short "
                "(transient/AC behavior is different)"
            )
        elif includes_zero:
            cause = "The zero-ohm resistor path enforces equal DC potentials"
        else:
            cause = "The ideal voltage-source loop violates KVL"
        message = (
            f"Inconsistent voltage constraints: {cause}; {path_text}. "
            f"Implied {edge['p']} - {edge['n']} = {actual_diff:g} V but "
            f"{edge['component']} requires {value:g} V "
            f"(mismatch {abs(mismatch):g} V)."
        )
        issue = _issue(
            "inconsistent_voltage_loop",
            message,
            "error",
            "voltage_constraint",
            component=edge["component"],
            components=components,
            nodes=nodes,
            constraint_kind=edge["kind"],
            implied_value=round(actual_diff, 12),
            required_value=value,
            mismatch=round(mismatch, 12),
        )
        if includes_inductor:
            issue["cause"] = "inductor_dc_short"
            issue["dc_operator"] = "ideal_inductor_short"
            issue["transient_note"] = (
                "An ideal inductor's transient/AC impedance differs from its "
                "0 V DC short; this finding applies to the DC operating point."
            )
        elif includes_zero:
            issue["cause"] = "zero_ohm_path"
        else:
            issue["cause"] = "voltage_loop"
        conflicts.append(issue)
    # Ground-referenced node potentials (only available when a constraint
    # component includes ground; floating components have an arbitrary offset).
    potentials = {}
    if "0" in uf.parent:
        root0, d0 = uf.find(GROUND)
        for node in sorted(uf.parent):
            root, dn = uf.find(node)
            if root == root0:
                potentials[node] = dn - d0
        potentials[GROUND] = 0.0
    return {
        "uf": uf,
        "accepted": accepted,
        "conflicts": conflicts,
        "redundant": redundant,
        "estimated_potentials": potentials,
    }


def _dc_connectivity(rows):
    """Union nodes connected by DC reference-capable elements.

    Capacitors are open at DC.  Ideal current sources are handled separately
    by cutsets because they constrain current but do not provide a voltage
    reference.  Active semiconductor terminals are kept in the same physical
    island so open-collector/open-drain stages are not falsely called
    floating subnetworks.
    """
    parent = {}
    all_nodes = set()

    def add(node):
        all_nodes.add(node)
        if node not in parent:
            parent[node] = node

    def find(node):
        add(node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for name, nodes, _value in rows:
        name = name.upper()
        kind = _device_kind(name)
        device_nodes = _nodes_for((name, nodes, _value))
        for node in device_nodes:
            add(node)
        if kind in ("R", "L", "V"):
            # A voltage source / resistor / DC-shorted inductor references or
            # links the two terminals; it can provide a DC return path.
            union(nodes[0], nodes[1])
        elif kind == "E":
            # Ideal VCVS output is a voltage source between out and ref.  Its
            # control inputs are high impedance.
            union(nodes[0], nodes[1])
        elif kind in ("D", "Q", "M"):
            for node in device_nodes[1:]:
                union(device_nodes[0], node)
        # C is open at DC and I does not establish a voltage reference.
    groups = defaultdict(set)
    for node in all_nodes:
        groups[find(node)].add(node)
    component_lists = defaultdict(set)
    for name, nodes, _value in rows:
        kind = _device_kind(name)
        if kind in ("C", "I"):
            continue
        device_nodes = _nodes_for((name.upper(), nodes, _value))
        if device_nodes:
            component_lists[find(device_nodes[0])].add(name.upper())
    return all_nodes, find, groups, component_lists


def _floating_networks(rows, all_nodes, find, groups, component_lists):
    ground_root = find(GROUND) if GROUND in all_nodes else None
    issues = []
    networks = []
    capacitor_links = defaultdict(set)
    current_links = defaultdict(set)
    for name, nodes, value in rows:
        name = name.upper()
        kind = _device_kind(name)
        if kind == "C":
            a, b = nodes[0], nodes[1]
            ra, rb = find(a), find(b)
            if ra != rb:
                capacitor_links[ra].add((name, a, b, rb))
                capacitor_links[rb].add((name, a, b, ra))
        elif kind == "I":
            if _numeric(value) is None:
                continue
            a, b = nodes[0], nodes[1]
            ra, rb = find(a), find(b)
            if ra != rb:
                current_links[ra].add((name, a, b, rb))
                current_links[rb].add((name, a, b, ra))
    for root, nodes in sorted(groups.items(), key=lambda item: sorted(item[1])):
        if ground_root is not None and root == ground_root:
            continue
        # Every ungrounded DC island is a floating/disconnected subnetwork.
        ordered_nodes = sorted(nodes)
        comps = sorted(component_lists.get(root, set()))
        cap_info = sorted(capacitor_links.get(root, set()))
        cur_info = sorted(current_links.get(root, set()))
        pieces = []
        if cap_info:
            pieces.append(
                "isolated through capacitor(s) "
                + ", ".join(sorted({item[0] for item in cap_info}))
            )
        if cur_info:
            pieces.append(
                "connected through current source(s) "
                + ", ".join(sorted({item[0] for item in cur_info}))
            )
        detail = ("; " + "; ".join(pieces)) if pieces else ""
        if comps:
            component_text = str(comps)
        elif cap_info:
            component_text = "capacitor-only pins"
        elif cur_info:
            component_text = "current-source-only pins"
        else:
            component_text = "no reference component"
        message = (
            f"Floating/disconnected DC subnetwork on nodes {ordered_nodes} "
            f"(components {component_text}) has no DC "
            f"reference path to ground 0{detail}."
        )
        issue = _issue(
            "floating_subnetwork",
            message,
            "error",
            "floating_network",
            component=comps[0] if comps else None,
            components=comps,
            nodes=ordered_nodes,
        )
        if comps:
            issue["subnetwork_components"] = comps
        issues.append(issue)
        networks.append(
            {
                "nodes": ordered_nodes,
                "components": comps,
                "capacitor_links": sorted({item[0] for item in cap_info}),
                "current_source_links": sorted({item[0] for item in cur_info}),
            }
        )
    return issues, networks


def _current_source_cutsets(rows, all_nodes, find, groups):
    ground_root = find(GROUND) if GROUND in all_nodes else None
    net_out = defaultdict(float)
    incident = defaultdict(set)
    for name, nodes, value in rows:
        name = name.upper()
        if _device_kind(name) != "I":
            continue
        number = _numeric(value)
        if number is None:
            continue
        p, n = nodes[0], nodes[1]
        rp, rn = find(p), find(n)
        if rp == rn:
            continue
        # Positive current flows from p through the source to n, so it leaves
        # supernode p and enters supernode n.
        net_out[rp] += number
        net_out[rn] -= number
        incident[rp].add(name)
        incident[rn].add(name)
    issues = []
    cutsets = []
    for root, nodes in sorted(groups.items(), key=lambda item: sorted(item[1])):
        if ground_root is not None and root == ground_root:
            continue
        net = net_out.get(root, 0.0)
        if abs(net) <= 1e-12:
            continue
        ordered_nodes = sorted(nodes)
        sources = sorted(incident.get(root, set()))
        message = (
            f"Current-source cutset on supernode {ordered_nodes}: the incident "
            f"current sources ({', '.join(sources)}) produce a net boundary "
            f"current of {net:g} A with no conductive return path; DC KCL cannot be satisfied."
        )
        issue = _issue(
            "current_source_cutset",
            message,
            "error",
            "current_constraint",
            component=sources[0] if sources else None,
            components=sources,
            nodes=ordered_nodes,
            net_current=round(net, 15),
        )
        issues.append(issue)
        cutsets.append(
            {"nodes": ordered_nodes, "current_sources": sources, "net_current": net}
        )
    return issues, cutsets


def analyze_constraints(net="", *, rows=None):
    """Run general DC constraint checks and return structured findings.

    ``net`` is a SPICE netlist string (or row iterable); ``rows`` may be a
    pre-parsed list of ``(name, nodes, value)`` tuples.  The result includes
    ``issues``/``errors``/``suspicions``/``warnings``, conflict and redundant
    constraint details, detected floating subnetworks/current cutsets and
    ground-referenced node potential estimates.
    """
    try:
        parsed_rows, _text = _parse_rows(net, rows)
    except (TypeError, ValueError) as ex:
        issue = _issue(
            "parse_error",
            f"Netlist could not be parsed for constraint analysis: {ex}",
            "error",
            "parse",
        )
        return _constraint_result([issue], parsed_rows=[])
    if not parsed_rows:
        issue = _issue(
            "empty_circuit",
            "Netlist has no components for constraint analysis.",
            "error",
            "parse",
        )
        return _constraint_result([issue], parsed_rows=[])
    constraints, inductors, zero_resistors = _constraints_from_rows(parsed_rows)
    solved = _solve_voltage_constraints(constraints)
    issues = list(solved["conflicts"])
    cutsets = []
    floating_networks = []
    try:
        all_nodes, find, groups, comp_lists = _dc_connectivity(parsed_rows)
        floating_issues, floating_networks = _floating_networks(
            parsed_rows, all_nodes, find, groups, comp_lists
        )
        issues.extend(floating_issues)
        cutset_issues, cutsets = _current_source_cutsets(
            parsed_rows, all_nodes, find, groups
        )
        issues.extend(cutset_issues)
    except (TypeError, ValueError, KeyError) as ex:
        issue = _issue(
            "constraint_error",
            f"Constraint connectivity analysis failed: {ex}",
            "error",
            "parse",
        )
        issues.append(issue)
        cutsets = []
        floating_networks = []
    # Deterministic ordering of findings.
    issues.sort(
        key=lambda item: (
            str(item.get("category") or ""),
            str(item.get("code") or ""),
            str(item.get("component") or ""),
            str(item.get("message") or ""),
        )
    )
    notes = []
    if inductors:
        notes.append(
            "At the DC operating point ideal inductors ("
            + ", ".join(sorted(set(inductors)))
            + ") behave as 0 V shorts; transient/AC behavior is different."
        )
    for item in solved["redundant"]:
        notes.append(
            f"Redundant but consistent voltage constraint on {item['component']} "
            f"({item['value']:g} V)."
        )
    return _constraint_result(
        issues,
        parsed_rows=parsed_rows,
        solved=solved,
        floating_networks=floating_networks,
        cutsets=cutsets,
        inductors=sorted(set(inductors)),
        zero_resistors=sorted(set(zero_resistors)),
        notes=notes,
    )


def _constraint_result(
    issues,
    *,
    parsed_rows,
    solved=None,
    floating_networks=None,
    cutsets=None,
    inductors=None,
    zero_resistors=None,
    notes=None,
):
    solved = solved or {
        "conflicts": [],
        "redundant": [],
        "accepted": [],
        "estimated_potentials": {},
    }
    errors = [issue for issue in issues if issue.get("severity") == "error"]
    suspicions = [issue for issue in issues if issue.get("severity") != "error"]
    has_conflict = any(
        issue.get("code") in ("inconsistent_voltage_loop", "current_source_cutset")
        for issue in issues
    )
    has_floating = any(issue.get("code") == "floating_subnetwork" for issue in issues)
    parse_problem = any(
        issue.get("code") in ("parse_error", "empty_circuit", "constraint_error")
        for issue in issues
    )
    if parse_problem:
        status = "invalid"
    elif has_conflict:
        status = "inconsistent"
    elif has_floating:
        status = "underdetermined"
    else:
        status = "consistent"
    return {
        "status": status,
        "invalid": parse_problem,
        "consistent": not has_conflict and not parse_problem,
        "inconsistent": has_conflict and not parse_problem,
        "underdetermined": has_floating and not parse_problem and not has_conflict,
        "redundant": bool(solved["redundant"]),
        "issues": issues,
        "errors": errors,
        "suspicions": suspicions,
        "warnings": [issue["message"] for issue in issues],
        "error_count": len(errors),
        "warning_count": len(suspicions),
        "has_findings": bool(issues),
        "clean": not issues,
        "voltage_constraints": solved["accepted"],
        "conflicts": solved["conflicts"],
        "redundant_constraints": solved["redundant"],
        "estimated_node_potentials": solved["estimated_potentials"],
        "floating_networks": floating_networks or [],
        "current_source_cutsets": cutsets or [],
        "inductor_dc_shorts": inductors or [],
        "zero_ohm_resistors": zero_resistors or [],
        "notes": notes or [],
        "component_count": len(parsed_rows),
    }


# Convenient aliases used by callers/tests.
analyze = analyze_constraints
solve_constraints = analyze_constraints
check_constraints = analyze_constraints
audit_constraints = analyze_constraints

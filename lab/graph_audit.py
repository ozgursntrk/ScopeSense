"""Conservative consistency checks between a Circuit Graph and an edited netlist.

A graph is inferred from the handout drawing and later a teacher may edit the
SPICE rows manually (values, probes, pins, parts, supplies).  The drawing only
remains a trustworthy reconstructed view while the edited netlist still
describes the same circuit.  This module compares the two without assuming
that a successful simulation proves the topology.

The comparison reuses :func:`lab.graph_diff.compare_graphs`, which already
ignores row order, net/component names and the orientation of symmetric
two-terminal parts.  This module adds the review-specific policy:

* missing graph values (``?``) filled in by the teacher are safe;
* equivalent SI values and harmless names/order/symmetric pin reversal are safe;
* real topology/value/shape disagreements are reported as structured issues;
* malformed input is rejected explicitly instead of being treated as verified;
* a graph whose pins have not had nets assigned yet is compared by component
  shape only and flagged as unverified connectivity so its geometry is kept;
* a single zero-volt voltage source in a passive drawing's netlist (the
  conventional synthetic AC drive row) is tolerated, while real added supplies
  or additional sources are not.
"""

from __future__ import annotations

import copy
import math
import re

from .circuit_graph import SCHEMA, graph_to_rows
from .experiment_cases import clean_value
from .graph_diff import compare_graphs
from .spice import MODELS, parse, resolve_model, scalar

PIN_NAMES = {
    "R": ("a", "b"),
    "C": ("a", "b"),
    "L": ("a", "b"),
    "D": ("a", "b"),
    "V": ("a", "b"),
    "I": ("a", "b"),
    "Q": ("c", "b", "e"),
    "M": ("d", "g", "s", "b"),
    "E": ("plus", "minus", "out"),
}
DEFAULT_MODELS = {"D": "DGEN", "Q": "QNPN", "M": "MN"}
MODEL_KINDS = {"D", "Q", "M"}
NETLIST_KINDS = {"R", "C", "L", "D", "Q", "M", "E", "V", "I"}
GROUND_ALIASES = {"gnd", "ground"}


def _is_missing(value):
    if value is None:
        return True
    text = str(value).strip()
    if not text or text == "?":
        return True
    try:
        return clean_value(text) == "?"
    except Exception:
        return text.lower() in {"unknown", "tbd", "null", "none"}


def _clean_value(kind, name, value):
    if _is_missing(value):
        return "?"
    try:
        return clean_value(value, kind=kind, name=name)
    except Exception:
        return str(value).strip()


def _model_family(kind, token):
    if _is_missing(token):
        return None
    text = str(token).strip().upper()
    resolved = resolve_model(kind, text) or text
    if resolved in MODELS:
        return MODELS[resolved].split("(")[0].upper()
    # A fully written SPICE model expression is also a family name.
    match = re.match(r"([A-Za-z]+)\s*\(", resolved)
    if match:
        return match.group(1).upper()
    return resolved


def _graph_token(component):
    kind = component.get("kind")
    if kind in MODEL_KINDS:
        token = component.get("model")
        if _is_missing(token):
            token = component.get("value")
        if _is_missing(token):
            token = DEFAULT_MODELS.get(kind, "")
        return token
    return component.get("value")


def _component_value_missing(component):
    kind = component.get("kind")
    token = _graph_token(component)
    if kind in MODEL_KINDS:
        return _is_missing(token)
    return _clean_value(kind, component.get("id"), token) == "?"


def _effective_graph_value(component):
    kind = component.get("kind")
    token = _graph_token(component)
    if kind in MODEL_KINDS:
        return token if not _is_missing(token) else "?"
    return _clean_value(kind, component.get("id"), token)


def _values_equivalent(kind, graph_component, net_value):
    """Strict value/model equivalence for one matched component."""
    a_raw = _graph_token(graph_component)
    b_raw = net_value
    a_missing = _component_value_missing(graph_component)
    b_missing = _is_missing(b_raw)
    if a_missing or b_missing:
        # A graph value filled in from the netlist is handled separately as a
        # safe update; a missing netlist value is an incomplete draft.
        return True
    if kind in MODEL_KINDS:
        return _model_family(kind, a_raw) == _model_family(kind, b_raw)
    ident = graph_component.get("id")
    a = _clean_value(kind, ident, a_raw)
    b = _clean_value(kind, ident, b_raw)
    try:
        x, y = scalar(a), scalar(b)
    except (TypeError, ValueError):
        return str(a).strip().upper() == str(b).strip().upper()
    return math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-15)


def _display_value(kind, component):
    value = _effective_graph_value(component)
    if _is_missing(value):
        return "?"
    return str(value)


def _normal_net_name(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    low = text.lower()
    if low in GROUND_ALIASES:
        return "0"
    return low


def _pin_point(graph, component_id, pin_name):
    try:
        for component in graph.get("components", []):
            if not isinstance(component, dict) or component.get("id") != component_id:
                continue
            for pin in component.get("pins", []):
                if isinstance(pin, dict) and pin.get("name") == pin_name:
                    point = pin.get("point")
                    if isinstance(point, (list, tuple)) and len(point) >= 2:
                        x, y = float(point[0]), float(point[1])
                        if math.isfinite(x) and math.isfinite(y):
                            return [[round(x, 2), round(y, 2)]]
    except (TypeError, ValueError, IndexError, AttributeError):
        return []
    return []


def _issue(kind, message, *, component=None, components=None, points=None):
    item = {"kind": kind, "message": str(message), "severity": "warn"}
    component = str(component or "").strip()
    related = [str(c) for c in (components or []) if str(c).strip()]
    if component and component not in related:
        related.insert(0, component)
    if component:
        item["component"] = component
    if related:
        item["components"] = related
    points = [p for p in (points or []) if isinstance(p, list) and len(p) == 2]
    if points:
        item["points"] = points
    return item


def _validate_graph(graph):
    """Return (issues, has_unresolved_nets). Structural problems are fatal."""
    issues = []
    if not isinstance(graph, dict):
        return [_issue("invalid_graph", "Graph data is malformed: expected an object.")], True
    if graph.get("schema") != SCHEMA:
        issues.append(
            _issue(
                "invalid_graph",
                "Graph data is malformed: missing or unsupported circuit graph schema.",
            )
        )
        return issues, True
    components = graph.get("components")
    if not isinstance(components, list) or not components:
        return (
            [
                _issue(
                    "invalid_graph",
                    "Graph data is malformed: it has no readable component list.",
                )
            ],
            True,
        )
    seen_ids = set()
    unresolved_nets = False
    for index, component in enumerate(components, 1):
        if not isinstance(component, dict):
            issues.append(
                _issue("invalid_graph", f"Graph data is malformed: component {index} is not an object.")
            )
            continue
        ident = component.get("id")
        if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", ident):
            issues.append(
                _issue(
                    "invalid_graph",
                    f"Graph data is malformed: component {index} has an invalid id {ident!r}.",
                )
            )
            continue
        if ident in seen_ids:
            issues.append(
                _issue(
                    "invalid_graph",
                    f"Graph data is malformed: component id {ident!r} is duplicated.",
                    component=ident,
                )
            )
            continue
        seen_ids.add(ident)
        kind = component.get("kind")
        if not isinstance(kind, str) or kind not in NETLIST_KINDS:
            issues.append(
                _issue(
                    "invalid_graph",
                    f"Graph data is malformed: {ident} has unsupported kind {kind!r}.",
                    component=ident,
                )
            )
            continue
        for field in ("value", "model"):
            field_value = component.get(field)
            if field_value is not None and not isinstance(field_value, (str, int, float)):
                issues.append(
                    _issue(
                        "invalid_graph",
                        f"Graph data is malformed: {ident} has a non-scalar {field}.",
                        component=ident,
                    )
                )
        pins = component.get("pins")
        if not isinstance(pins, list):
            issues.append(
                _issue(
                    "invalid_graph",
                    f"Graph data is malformed: {ident} has no readable pin list.",
                    component=ident,
                )
            )
            continue
        expected = PIN_NAMES[kind]
        names = []
        for pin in pins:
            if not isinstance(pin, dict):
                issues.append(
                    _issue(
                        "invalid_graph",
                        f"Graph data is malformed: {ident} contains a non-object pin.",
                        component=ident,
                    )
                )
                continue
            name = pin.get("name")
            if not isinstance(name, str) or not name:
                issues.append(
                    _issue(
                        "invalid_graph",
                        f"Graph data is malformed: {ident} has a pin without a name.",
                        component=ident,
                    )
                )
                continue
            names.append(name)
            if "point" in pin and pin.get("point") is not None:
                point = pin.get("point")
                valid_point = isinstance(point, (list, tuple)) and len(point) >= 2
                if valid_point:
                    try:
                        valid_point = all(
                            isinstance(v, (int, float))
                            and not isinstance(v, bool)
                            and math.isfinite(float(v))
                            for v in point[:2]
                        )
                    except (TypeError, ValueError, OverflowError):
                        valid_point = False
                if not valid_point:
                    issues.append(
                        _issue(
                            "invalid_graph",
                            f"Graph data is malformed: {ident}.{name} has an invalid source coordinate.",
                            component=ident,
                        )
                    )
            if "net" not in pin:
                issues.append(
                    _issue(
                        "invalid_graph",
                        f"Graph data is malformed: {ident}.{name} has no net field.",
                        component=ident,
                        points=_pin_point(graph, ident, name),
                    )
                )
            elif pin.get("net") is not None and not isinstance(pin.get("net"), str):
                issues.append(
                    _issue(
                        "invalid_graph",
                        f"Graph data is malformed: {ident}.{name} has a non-text net.",
                        component=ident,
                        points=_pin_point(graph, ident, name),
                    )
                )
            elif pin.get("net") == "":
                issues.append(
                    _issue(
                        "invalid_graph",
                        f"Graph data is malformed: {ident}.{name} has an empty net name.",
                        component=ident,
                        points=_pin_point(graph, ident, name),
                    )
                )
            elif pin.get("net") is None:
                unresolved_nets = True
        if len(set(names)) != len(names):
            issues.append(
                _issue(
                    "invalid_graph",
                    f"Graph data is malformed: {ident} has duplicate pin names.",
                    component=ident,
                )
            )
        elif set(names) != set(expected) or len(names) != len(expected):
            issues.append(
                _issue(
                    "invalid_graph",
                    f"Graph data is malformed: {ident} ({kind}) has pins {names}, "
                    f"expected {list(expected)}.",
                    component=ident,
                )
            )
    return issues, unresolved_nets


def _candidate_from_rows(rows):
    """Build a comparison graph from parsed SPICE rows with canonical roles."""
    components = []
    issues = []
    for name, nodes, value in rows:
        kind = name[0]
        if kind in ("R", "C", "L", "D", "V", "I"):
            pins = [
                {"name": "a", "net": _normal_net_name(nodes[0])},
                {"name": "b", "net": _normal_net_name(nodes[1])},
            ]
            token = value
        elif kind == "Q":
            pins = [
                {"name": "c", "net": _normal_net_name(nodes[0])},
                {"name": "b", "net": _normal_net_name(nodes[1])},
                {"name": "e", "net": _normal_net_name(nodes[2])},
            ]
            token = value
        elif kind == "M":
            pins = [
                {"name": "d", "net": _normal_net_name(nodes[0])},
                {"name": "g", "net": _normal_net_name(nodes[1])},
                {"name": "s", "net": _normal_net_name(nodes[2])},
                {"name": "b", "net": _normal_net_name(nodes[3])},
            ]
            token = value
        elif kind == "E":
            pins = [
                {"name": "out", "net": _normal_net_name(nodes[0])},
                {"name": "plus", "net": _normal_net_name(nodes[2])},
                {"name": "minus", "net": _normal_net_name(nodes[3])},
            ]
            token = value
            if str(nodes[1]).lower() != "0":
                issues.append(
                    _issue(
                        "pin_net_mismatch",
                        f"Graph/netlist mismatch: op-amp {name} uses reference node "
                        f"{nodes[1]!r}, but the graph represents only ground (0).",
                        component=name,
                    )
                )
        else:
            continue
        components.append(
            {
                "id": name,
                "kind": kind,
                "value": token,
                "model": token if kind in MODEL_KINDS else None,
                "pins": pins,
            }
        )
    return {
        "schema": SCHEMA,
        "components": components,
    }, issues


def _normalized_graph_for_compare(graph):
    """Copy graph with lower-case net names for comparison only."""
    copy_graph = {
        "schema": SCHEMA,
        "components": [],
    }
    for component in graph.get("components", []):
        item = {
            "id": component.get("id"),
            "kind": component.get("kind"),
            "value": component.get("value"),
            "model": component.get("model"),
            "pins": [],
        }
        if "bbox" in component:
            item["bbox"] = component.get("bbox")
        for pin in component.get("pins", []):
            net = pin.get("net")
            item["pins"].append(
                {
                    "name": pin.get("name"),
                    "net": _normal_net_name(net) if net is not None else None,
                }
            )
        copy_graph["components"].append(item)
    return copy_graph


def _pinless_comparison_graph(graph):
    """Replace pin nets with one dummy pin so only component shape/value is compared."""
    copy_graph = {
        "schema": SCHEMA,
        "components": [],
    }
    for component in graph.get("components", []):
        item = {
            "id": component.get("id"),
            "kind": component.get("kind"),
            "value": component.get("value"),
            "model": component.get("model"),
            "pins": [{"name": "pin", "net": "N"}],
        }
        if "bbox" in component:
            item["bbox"] = component.get("bbox")
        copy_graph["components"].append(item)
    return copy_graph


def _is_zero_voltage_source(component):
    if not isinstance(component, dict) or component.get("kind") != "V":
        return False
    value = component.get("value")
    if _is_missing(value):
        return False
    try:
        return scalar(clean_value(value, kind="V", name=component.get("id"))) == 0.0
    except (TypeError, ValueError):
        return False


def _pin_summary(component):
    pins = []
    for pin in component.get("pins", []) or []:
        if isinstance(pin, dict):
            pins.append(f"{pin.get('name')}={pin.get('net')}")
    return ", ".join(pins) or "no pin data"


def _warning_issues(report, graph, candidate, *, unresolved_net_names=False):
    """Convert graph_diff warnings to review issues, grouping missing/extra parts."""
    candidate_by_id = {
        c.get("id"): c for c in candidate.get("components", []) if isinstance(c, dict)
    }
    graph_by_id = {
        c.get("id"): c for c in graph.get("components", []) if isinstance(c, dict)
    }
    issues = []
    missing_groups = {}
    extra_groups = {}
    net_map = report.get("net_mapping") or {}
    candidate_sources = [
        component
        for component in candidate.get("components", [])
        if isinstance(component, dict) and component.get("kind") == "V"
    ]
    graph_has_source = any(
        isinstance(component, dict) and component.get("kind") == "V"
        for component in graph.get("components", [])
    )
    ignored_drive = None
    if (
        not graph_has_source
        and len(candidate_sources) == 1
        and _is_zero_voltage_source(candidate_sources[0])
    ):
        # Extracted passive drawings may omit the conventional 0 V AC drive
        # source row.  Only that single synthetic drive is tolerated; any
        # other added source (or a second source) is treated as a real edit.
        ignored_drive = candidate_sources[0].get("id")
    for warning in report.get("warnings", []):
        code = warning.get("code")
        if code == "value_mismatch":
            # Values are checked with the stricter comparator below.
            continue
        if code == "missing_component":
            ident = warning.get("component")
            missing_groups.setdefault(ident, []).append(warning)
            continue
        if code == "extra_component":
            ident = warning.get("component")
            candidate_component = candidate_by_id.get(ident)
            if ident == ignored_drive and _is_zero_voltage_source(candidate_component):
                continue
            extra_groups.setdefault(ident, []).append(warning)
            continue
        if code == "pin_net_mismatch":
            rid = warning.get("component")
            rpin = warning.get("pin")
            cid = warning.get("candidate")
            cpin = warning.get("candidate_pin")
            expected = warning.get("expected")
            actual = warning.get("actual")
            expected_target = (
                net_map.get(_normal_net_name(expected), expected)
                if expected is not None
                else expected
            )
            location = f"{rid}.{rpin}"
            if cid and cid != rid:
                location += f" ({cid}.{cpin})"
            elif cpin and cpin != rpin:
                location += f" ({cpin})"
            expected_text = (
                f"{expected_target!r} (graph net {expected!r})"
                if expected_target != expected
                else f"{expected!r}"
            )
            issues.append(
                _issue(
                    "pin_net_mismatch",
                    f"Graph/netlist mismatch at {location}: graph expects net "
                    f"{expected_text} but netlist has {actual!r}.",
                    component=rid,
                    components=[rid, cid] if cid and cid != rid else None,
                    points=_pin_point(graph, rid, rpin),
                )
            )
            continue
        if code == "missing_pin":
            rid = warning.get("component")
            rpin = warning.get("pin")
            issues.append(
                _issue(
                    "missing_pin",
                    f"Graph/netlist mismatch: {rid}.{rpin} pin is missing from the netlist graph "
                    f"(expected net {warning.get('expected')!r}).",
                    component=rid,
                    points=_pin_point(graph, rid, rpin),
                )
            )
            continue
        message = str(warning.get("message") or "").strip()
        if message:
            issues.append(
                _issue(
                    "graph_mismatch",
                    f"Graph/netlist mismatch: {message}",
                    component=warning.get("component"),
                    components=[warning.get("candidate")]
                    if warning.get("candidate")
                    else None,
                )
            )
    for ident in sorted(missing_groups, key=str):
        comp = graph_by_id.get(ident, {})
        issues.append(
            _issue(
                "missing_component",
                f"Graph/netlist mismatch: graph component {ident} is missing from the netlist "
                f"({_pin_summary(comp)}).",
                component=ident,
            )
        )
    for ident in sorted(extra_groups, key=str):
        comp = candidate_by_id.get(ident, {})
        issues.append(
            _issue(
                "extra_component",
                f"Graph/netlist mismatch: netlist component {ident} is missing from the graph "
                f"({_pin_summary(comp)}).",
                component=ident,
                components=[ident],
            )
        )
    # Guard against a report with fewer matched pins but no explicit warning.
    if (
        not issues
        and not unresolved_net_names
        and report.get("pin_total")
        and report.get("pin_matches", 0) < report.get("pin_total")
    ):
        issues.append(
            _issue(
                "pin_net_mismatch",
                "Graph/netlist mismatch: one or more graph pins could not be aligned "
                "with the netlist wiring.",
            )
        )
    return issues


def _reconcile_graph(
    graph,
    report,
    graph_by_id,
    candidate_by_id,
    resolved_values,
    *,
    update_nets=True,
):
    """Return (effective_graph, changed) with safe name/value updates applied.

    Geometry, strokes, points, labels and evidence are preserved verbatim; only
    identity/name/value fields needed to keep graph-derived pin data and views
    in sync with the current netlist are updated.
    """
    mapping = report.get("mapping") or {}
    net_mapping = report.get("net_mapping") or {}
    cleared_missing = set(resolved_values)
    needs_copy = False
    for rid, cid in mapping.items():
        ref = graph_by_id.get(rid)
        cand = candidate_by_id.get(cid)
        if ref is None or cand is None:
            continue
        if not _component_value_missing(ref):
            cleared_missing.add(rid)
        if rid != cid:
            needs_copy = True
        if rid in resolved_values:
            needs_copy = True
        if update_nets:
            for pin in ref.get("pins", []) or []:
                if not isinstance(pin, dict):
                    continue
                old_net = pin.get("net")
                if old_net is not None:
                    old_norm = _normal_net_name(old_net)
                    new_norm = net_mapping.get(old_norm, old_norm)
                    if new_norm != old_net:
                        needs_copy = True
    # Remove stale missing-value unknowns when a concrete value is available.
    def missing_is_cleared(unknown):
        if not isinstance(unknown, dict) or unknown.get("kind") != "missing_value":
            return False
        component = unknown.get("component")
        if component in cleared_missing:
            return True
        message = str(unknown.get("message") or "")
        return any(
            re.match(rf"^{re.escape(str(ident))}\b", message)
            for ident in cleared_missing
        )

    unknowns = graph.get("unknowns")
    if isinstance(unknowns, list):
        for unknown in unknowns:
            if missing_is_cleared(unknown):
                needs_copy = True
                break

    if not needs_copy:
        return graph, False

    effective = copy.deepcopy(graph)
    eff_by_id = {
        c.get("id"): c
        for c in effective.get("components", [])
        if isinstance(c, dict)
    }
    for rid, comp in eff_by_id.items():
        cid = mapping.get(rid)
        if cid:
            comp["id"] = cid
        cand = candidate_by_id.get(cid) if cid else None
        if update_nets:
            for pin in comp.get("pins", []) or []:
                if not isinstance(pin, dict):
                    continue
                old_net = pin.get("net")
                if old_net is None:
                    continue
                old_norm = _normal_net_name(old_net)
                new_net = net_mapping.get(old_norm, old_norm)
                pin["net"] = new_net
        if rid in resolved_values and cand is not None:
            kind = comp.get("kind")
            new_value = cand.get("value")
            comp["value"] = new_value
            if kind in MODEL_KINDS:
                comp["model"] = new_value
    # Update component references in unresolved warnings/unknowns that remain.
    if isinstance(effective.get("unknowns"), list):
        kept_unknowns = []
        for unknown in effective["unknowns"]:
            if not isinstance(unknown, dict):
                kept_unknowns.append(unknown)
                continue
            if missing_is_cleared(unknown):
                continue
            component = unknown.get("component")
            if component in mapping and mapping[component] != component:
                unknown["component"] = mapping[component]
            kept_unknowns.append(unknown)
        effective["unknowns"] = kept_unknowns
    # Rebuild derived net table and SPICE rows from the reconciled pin data.
    if "nets" in effective:
        nets = {}
        for comp in effective.get("components", []) or []:
            if not isinstance(comp, dict):
                continue
            for pin in comp.get("pins", []) or []:
                if not isinstance(pin, dict):
                    continue
                name = pin.get("net") or "?"
                entry = nets.setdefault(
                    name,
                    {"name": name, "pins": [], "ground": name == "0"},
                )
                entry["pins"].append(
                    {"component": comp.get("id"), "pin": pin.get("name")}
                )
        effective["nets"] = sorted(
            nets.values(), key=lambda n: (n["name"] != "0", n["name"])
        )
    if "rows" in effective:
        try:
            effective["rows"] = graph_to_rows(effective)
        except (KeyError, TypeError, ValueError):
            pass
    return effective, True


def audit_graph(graph, netlist):
    """Audit one graph against one SPICE netlist.

    Returns a JSON-serialisable dictionary:

    ``status``
        ``"compatible"`` (geometry may be shown), ``"mismatch"`` or
        ``"invalid"`` (stale reconstructed geometry and graph pin data must be
        suppressed).  ``"absent"`` is returned when ``graph`` is ``None``.
    ``usable``
        ``True`` only for a compatible graph.
    ``graph``
        The original graph object when unchanged, otherwise a reconciled copy
        with safe value/name updates.  ``None`` for mismatches/invalid input.
    ``issues``
        Structured review issues (same shape as ``graph_issues`` entries).
    ``warnings``
        Flat messages derived from ``issues``.
    ``report``
        The underlying :func:`compare_graphs` report when a comparison ran.
    """
    if graph is None:
        return {
            "status": "absent",
            "usable": False,
            "graph": None,
            "issues": [],
            "warnings": [],
            "report": None,
        }
    validation_issues, unresolved_nets = _validate_graph(graph)
    if validation_issues:
        return {
            "status": "invalid",
            "usable": False,
            "graph": None,
            "issues": validation_issues,
            "warnings": [issue["message"] for issue in validation_issues],
            "report": None,
        }
    raw_netlist = netlist
    if isinstance(raw_netlist, (list, tuple)):
        netlist_text = "\n".join(str(row) for row in raw_netlist)
    elif isinstance(raw_netlist, str):
        netlist_text = raw_netlist
    else:
        netlist_text = "" if raw_netlist is None else str(raw_netlist)
    try:
        # Compare unfinished raster drawings without inventing a reference.
        # Simulation and approval still use the strict parser.
        source = graph.get("source")
        raster = isinstance(source, dict) and "raster" in source
        rows = parse(netlist_text, allow_missing=True, require_ground=not raster)
    except (TypeError, ValueError) as ex:
        issue = _issue(
            "graph_mismatch",
            f"Graph/netlist mismatch: the netlist could not be parsed for comparison ({ex}).",
        )
        return {
            "status": "mismatch",
            "usable": False,
            "graph": None,
            "issues": [issue],
            "warnings": [issue["message"]],
            "report": None,
        }
    candidate, extra_issues = _candidate_from_rows(rows)
    if not candidate["components"]:
        issue = _issue(
            "graph_mismatch",
            "Graph/netlist mismatch: the netlist has no supported components to compare.",
        )
        return {
            "status": "mismatch",
            "usable": False,
            "graph": None,
            "issues": [issue],
            "warnings": [issue["message"]],
            "report": None,
        }

    normalized_graph = _normalized_graph_for_compare(graph)
    if unresolved_nets:
        # The drawing has geometry but no resolved pin nets (for example a
        # draft whose net resolution never completed).  Compare component
        # shape/value with synthetic pins and keep the geometry only with an
        # explicit unverified-connectivity flag.
        ref_for_compare = _pinless_comparison_graph(normalized_graph)
        cand_for_compare = _pinless_comparison_graph(candidate)
    else:
        ref_for_compare = normalized_graph
        cand_for_compare = candidate
    try:
        report = compare_graphs(ref_for_compare, cand_for_compare)
    except (TypeError, ValueError, KeyError, IndexError, AttributeError, ZeroDivisionError):
        issue = _issue(
            "graph_mismatch",
            "Graph/netlist mismatch: the graph and netlist could not be compared safely.",
        )
        return {
            "status": "mismatch",
            "usable": False,
            "graph": None,
            "issues": [issue],
            "warnings": [issue["message"]],
            "report": None,
        }

    issues = []
    issues.extend(extra_issues)
    issues.extend(
        _warning_issues(
            report,
            normalized_graph,
            candidate,
            unresolved_net_names=unresolved_nets,
        )
    )

    graph_by_id = {
        c.get("id"): c for c in normalized_graph.get("components", []) if isinstance(c, dict)
    }
    candidate_by_id = {
        c.get("id"): c for c in candidate.get("components", []) if isinstance(c, dict)
    }
    if unresolved_nets and not issues:
        known_pins = any(
            pin.get("net") is not None
            for component in normalized_graph.get("components", [])
            for pin in component.get("pins", [])
        )
        if known_pins:
            # Some pins already carry nets even though others are unresolved.
            # Fill only the missing pins from their matched netlist component
            # to check the known wiring without pretending the unknown pins
            # were verified.
            patched = copy.deepcopy(normalized_graph)
            mapping = report.get("mapping") or {}
            for component in patched.get("components", []):
                cand = candidate_by_id.get(mapping.get(component.get("id")))
                if cand is None:
                    continue
                cand_pins = {
                    pin.get("name"): pin
                    for pin in cand.get("pins", [])
                    if isinstance(pin, dict)
                }
                for pin in component.get("pins", []):
                    if not isinstance(pin, dict) or pin.get("net") is not None:
                        continue
                    target = cand_pins.get(pin.get("name"))
                    if target is not None:
                        pin["net"] = target.get("net")
            try:
                partial_report = compare_graphs(patched, candidate)
            except (
                TypeError,
                ValueError,
                KeyError,
                IndexError,
                AttributeError,
                ZeroDivisionError,
            ):
                partial_report = None
            if partial_report is not None:
                issues.extend(
                    _warning_issues(
                        partial_report,
                        normalized_graph,
                        candidate,
                        unresolved_net_names=True,
                    )
                )
    resolved_values = {}
    if not unresolved_nets:
        for rid, cid in (report.get("mapping") or {}).items():
            ref = graph_by_id.get(rid)
            cand = candidate_by_id.get(cid)
            if ref is None or cand is None:
                continue
            graph_missing = _component_value_missing(ref)
            net_missing = _is_missing(cand.get("value"))
            if not graph_missing and not net_missing:
                if not _values_equivalent(ref.get("kind"), ref, cand.get("value")):
                    issues.append(
                        _issue(
                            "value_mismatch",
                            f"Graph/netlist mismatch: {rid} value "
                            f"{_display_value(ref.get('kind'), ref)!r} differs from "
                            f"netlist value {cand.get('value')!r}.",
                            component=rid,
                        )
                    )
            elif graph_missing and not net_missing:
                resolved_values[rid] = cand.get("value")
    # On the partial-pin path values are also compared component-wise.
    if unresolved_nets:
        for rid, cid in (report.get("mapping") or {}).items():
            ref = graph_by_id.get(rid)
            cand = candidate_by_id.get(cid)
            if ref is None or cand is None:
                continue
            graph_missing = _component_value_missing(ref)
            net_missing = _is_missing(cand.get("value"))
            if not graph_missing and not net_missing:
                if not _values_equivalent(ref.get("kind"), ref, cand.get("value")):
                    issues.append(
                        _issue(
                            "value_mismatch",
                            f"Graph/netlist mismatch: {rid} value "
                            f"{_display_value(ref.get('kind'), ref)!r} differs from "
                            f"netlist value {cand.get('value')!r}.",
                            component=rid,
                        )
                    )
            elif graph_missing and not net_missing:
                resolved_values[rid] = cand.get("value")

    # Sort and deduplicate issues deterministically.
    unique = {}
    for item in issues:
        key = (
            str(item.get("component") or ""),
            str(item.get("kind") or ""),
            str(item.get("message") or ""),
        )
        unique.setdefault(key, item)
    issues = [unique[key] for key in sorted(unique)]
    warnings = [item["message"] for item in issues]

    if issues:
        return {
            "status": "mismatch",
            "usable": False,
            "graph": None,
            "issues": issues,
            "warnings": warnings,
            "report": report,
        }

    graph_by_original_id = {
        c.get("id"): c for c in graph.get("components", []) if isinstance(c, dict)
    }
    if unresolved_nets:
        issue = _issue(
            "unverified_graph_pins",
            "Graph pins have no resolved net names; verify the netlist wiring "
            "against the drawing before trusting the reconstructed view.",
        )
        issues.append(issue)
        warnings = [issue["message"]]
        # Keep geometry for incomplete pinless drafts, but only with the flag
        # and only after reconciling safely filled values/names.
        effective, changed = _reconcile_graph(
            graph,
            report,
            graph_by_id,
            candidate_by_id,
            resolved_values,
            update_nets=False,
        )
        return {
            "status": "compatible",
            "usable": True,
            "graph": effective,
            "issues": issues,
            "warnings": warnings,
            "report": report,
            "changed": changed,
        }

    # Reconcile only when names/nets actually changed or values were filled.
    effective, changed = _reconcile_graph(
        graph,
        report,
        graph_by_original_id,
        candidate_by_id,
        resolved_values,
    )
    return {
        "status": "compatible",
        "usable": True,
        "graph": effective,
        "issues": [],
        "warnings": [],
        "report": report,
        "changed": changed,
    }

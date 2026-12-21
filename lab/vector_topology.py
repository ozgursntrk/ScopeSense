"""Electrical topology helpers and evidence checks for vector schematics.

The graph builder keeps connectivity geometric.  This module contributes
electrical invariants that require inspecting both terminals and the reference
node of a supply, plus a compact topology summary useful to review and
diagnostics.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict


def _rail_label(entry):
    display = str(entry.get("text") or entry.get("name") or "").strip()
    return display or str(entry.get("name") or "rail")


def _expected_polarity(entry):
    polarity = entry.get("polarity")
    if polarity in ("positive", "negative"):
        return polarity
    name = str(entry.get("name") or "").lower()
    if any(token in name for token in ("vee", "vss", "neg")):
        return "negative"
    if name.startswith("rail_n"):
        return "negative"
    return "positive"


def _source_touch(component, rail_name):
    pins = component.get("pins") or []
    matches = [pin for pin in pins if pin.get("net") == rail_name]
    if not matches:
        return None
    rail_pin = matches[0]
    others = [pin for pin in pins if pin is not rail_pin]
    other = others[0] if others else {}
    # The source recognizer orients pin "a" to the explicit plus mark when one
    # is printed.  Without printed polarity, pin order is only geometric.
    polarity_known = bool(
        component.get("polarity_known")
        or component.get("_polarity_known")
    )
    if polarity_known:
        actual_polarity = "positive" if rail_pin.get("name") == "a" else "negative"
    else:
        actual_polarity = None
    return {
        "source": component.get("id"),
        "kind": component.get("kind"),
        "rail_pin": rail_pin.get("name"),
        "other_pin": other.get("name"),
        "other_net": other.get("net"),
        "ground_referenced": other.get("net") == "0",
        "polarity_known": polarity_known,
        "polarity": actual_polarity,
    }


def plan_supply_rails(components, ports, *, existing_ids=()):
    """Plan explicit supply placeholders without inventing or duplicating one.

    Returns ``{"additions": [...], "unknowns": [...], "rails": {...}}``.  A
    printed rail label that reaches a real component pin is a supply net.  If
    no voltage source is drawn on that net at all, a review-flagged placeholder
    is added.  A current source on the net is not a voltage supply.  A drawn
    voltage source is never duplicated, even when it is not ground referenced;
    instead the questionable reference or polarity is recorded for review.
    """
    existing_ids = set(existing_ids)
    additions = []
    unknowns = []
    rails = {}
    for (name, kind), entry in sorted(ports.items()):
        if kind not in ("supply", "numeric_rail"):
            continue
        if name == "0":
            continue
        pin_net_users = [
            component
            for component in components
            if any(pin.get("net") == name for pin in component.get("pins") or [])
        ]
        # A label on a decorative or unmodelled stub (for example an op-amp
        # power pin outside the three-pin E model) does not create a supply.
        if not pin_net_users:
            rails[name] = {
                "status": "unused_stub",
                "label": _rail_label(entry),
                "connected_components": [],
                "voltage_sources": [],
                "added": None,
            }
            continue
        voltage_sources = [
            component
            for component in components
            if component.get("kind") == "V"
        ]
        touches = []
        for source in voltage_sources:
            touched = _source_touch(source, name)
            if touched is not None:
                touches.append(touched)
        current_sources = [
            component.get("id")
            for component in components
            if component.get("kind") == "I"
            and any(pin.get("net") == name for pin in component.get("pins") or [])
        ]
        rail_info = {
            "label": _rail_label(entry),
            "connected_components": [
                component.get("id") for component in pin_net_users
            ],
            "voltage_sources": touches,
            "current_sources": current_sources,
            "polarity_expected": _expected_polarity(entry),
            "added": None,
        }
        if touches:
            if len(touches) > 1:
                unknowns.append(
                    {
                        "kind": "multiple_rail_sources",
                        "message": (
                            f"Several voltage sources touch rail {name}; no "
                            "additional supply was inferred. Verify whether "
                            "they are parallel, redundant or conflicting."
                        ),
                    }
                )
            for touched in touches:
                expected = rail_info["polarity_expected"]
                if not touched["ground_referenced"]:
                    unknowns.append(
                        {
                            "kind": "supply_reference_unverified",
                            "message": (
                                f"Voltage source {touched['source']} touches rail "
                                f"{name} but its other terminal is on "
                                f"{touched['other_net']!r}, not the 0 V reference; "
                                "no duplicate supply was inferred."
                            ),
                        }
                    )
                elif not touched["polarity_known"]:
                    unknowns.append(
                        {
                            "kind": "supply_polarity_unverified",
                            "message": (
                                f"Voltage source {touched['source']} supplies rail "
                                f"{name} relative to the reference, but printed "
                                "polarity was not found; verify orientation."
                            ),
                        }
                    )
                elif touched["polarity"] != expected:
                    unknowns.append(
                        {
                            "kind": "supply_polarity_mismatch",
                            "message": (
                                f"Voltage source {touched['source']} presents "
                                f"{touched['polarity']} polarity on rail {name}, "
                                f"but the label convention is {expected}; verify "
                                "the supply polarity."
                            ),
                        }
                    )
            rail_info["status"] = "existing_voltage_source"
            rails[name] = rail_info
            continue

        base_id = {"v+": "VPOS", "v-": "VNEG"}.get(name, name.upper())
        base_id = re.sub(r"[^A-Za-z0-9_]", "", base_id) or "VRAIL"
        if not base_id[0].isalpha():
            base_id = "V" + base_id
        component_id = base_id
        serial = 1
        while component_id in existing_ids or any(
            item["id"] == component_id for item in additions
        ):
            serial += 1
            component_id = f"{base_id}{serial}"
        anchor = entry["point"]
        evidence = [
            {
                "kind": "printed_rail_label",
                "label": entry.get("text", _rail_label(entry)),
                "role": entry.get("role"),
                "polarity_expected": rail_info["polarity_expected"],
            }
        ]
        if current_sources:
            evidence.append(
                {
                    "kind": "current_source_is_not_voltage_supply",
                    "components": list(current_sources),
                }
            )
        additions.append(
            {
                "id": component_id,
                "kind": "V",
                "pins": [
                    {"name": "a", "point": anchor, "net": name},
                    {
                        "name": "b",
                        "point": anchor,
                        "net": "0",
                    },
                ],
                "value": "?",
                "subtype": "supply",
                "confidence": 0.6,
                "evidence": evidence,
                "inferred": True,
                "unknown": {
                    "kind": "inferred_supply",
                    "message": (
                        f"Supply {component_id} ({entry.get('text', name)}) was "
                        "inferred from a printed rail label; "
                        + (
                            "current source(s) on the rail do not establish a "
                            "voltage supply; "
                            if current_sources
                            else ""
                        )
                        + "verify its voltage, reference and polarity."
                    ),
                },
            }
        )
        rail_info["status"] = "inferred_placeholder"
        rail_info["added"] = component_id
        rails[name] = rail_info

    return {"additions": additions, "unknowns": unknowns, "rails": rails}


def summarize_topology(components, nets=None):
    """Return compact, JSON-safe topology evidence for review/diagnostics."""
    components = list(components or [])
    net_map = defaultdict(list)
    if nets:
        for net in nets:
            for pin in net.get("pins") or []:
                net_map[net.get("name")].append(
                    (pin.get("component"), pin.get("pin"))
                )
    else:
        for component in components:
            for pin in component.get("pins") or []:
                net_map[pin.get("net")].append(
                    (component.get("id"), pin.get("name"))
                )
    opamps = [component for component in components if component.get("kind") == "E"]
    feedback_loops = []
    for opamp in opamps:
        pins = {pin.get("name"): pin.get("net") for pin in opamp.get("pins") or []}
        out_net = pins.get("out")
        if not out_net:
            continue
        # A feedback path exists when the output net also reaches any other
        # component; distinguish direct input feedback from a passive return.
        feedback_loops.append(
            {
                "opamp": opamp.get("id"),
                "output_net": out_net,
                "output_pin_count": len(net_map.get(out_net, ())),
                "plus_net": pins.get("plus"),
                "minus_net": pins.get("minus"),
            }
        )
    return {
        "component_count": len(components),
        "kind_counts": dict(sorted(Counter(c.get("kind") for c in components).items())),
        "transistor_count": sum(
            1 for component in components if component.get("kind") in ("Q", "M")
        ),
        "opamp_count": len(opamps),
        "supply_component_count": sum(
            1 for component in components if component.get("kind") in ("V", "I")
        ),
        "net_count": len(net_map),
        "opamp_feedback": feedback_loops,
    }


def source_graph_summary(graph):
    """Summarize voltage sources and their references for diagnostics."""
    sources = []
    for component in (graph or {}).get("components") or []:
        if component.get("kind") not in ("V", "I"):
            continue
        pins = component.get("pins") or []
        sources.append(
            {
                "id": component.get("id"),
                "kind": component.get("kind"),
                "subtype": component.get("subtype"),
                "nets": [pin.get("net") for pin in pins],
                "ground_referenced": any(pin.get("net") == "0" for pin in pins),
                "inferred": bool(component.get("inferred")),
            }
        )
    return sources

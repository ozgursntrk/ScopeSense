"""Explainable failure diagnostics for vector circuit reconstruction.

The output is a JSON-safe review record keyed by the problem categories used by
the Phase 4 benchmark and intended for a future teacher review screen.  It does
not alter graph extraction; it explains a reference-versus-candidate mismatch.
"""

from __future__ import annotations

import re

SCHEMA = "scopesense.vector_diagnostic/1"

CATEGORY_LABELS = {
    "missing_component": "Missing component",
    "missing_supply": "Missing supply",
    "incorrect_polarity": "Incorrect polarity",
    "wrong_pin": "Wrong pin",
    "missing_wire": "Missing wire",
    "false_connection": "False connection",
    "incorrect_label_association": "Incorrect label association",
    "figure_segmentation_failure": "Figure segmentation failure",
    "unsupported_symbol": "Unsupported symbol",
}

SUPPLY_NET_RE = re.compile(
    r"^(?:0|vcc|vdd|vee|vss|vpos|vneg|v\+|v-|rail_[pn][0-9_]+|"
    r"(?:a|d)?v(?:cc|dd|ee|ss)[0-9a-z]*)$"
)

POLARITY_PIN_SETS = {
    "D": ({"a", "b"},),
    "V": ({"a", "b"},),
    "I": ({"a", "b"},),
    "Q": ({"c", "e"},),
    "M": ({"d", "s"},),
    "E": ({"plus", "minus"},),
}


def _add(categories, code, *, evidence=None, message="", review_hint=""):
    if code not in CATEGORY_LABELS:
        return
    entry = categories.setdefault(
        code,
        {
            "code": code,
            "label": CATEGORY_LABELS[code],
            "count": 0,
            "severity": "error",
            "description": CATEGORY_LABELS[code],
            "review_hints": [],
            "evidence": [],
        },
    )
    entry["count"] += 1
    if review_hint and review_hint not in entry["review_hints"]:
        entry["review_hints"].append(review_hint)
    if evidence is not None and len(entry["evidence"]) < 24:
        entry["evidence"].append(evidence)
    return entry


def _component_by_id(graph, cid):
    for component in (graph or {}).get("components") or []:
        if component.get("id") == cid:
            return component
    return None


def _pin_lookup(component):
    return {
        pin.get("name"): pin
        for pin in (component or {}).get("pins") or []
        if pin.get("name") is not None
    }


def _supply_missing(component):
    component = component or {}
    if component.get("inferred") or component.get("subtype") == "supply":
        return True
    nets = [
        str(pin.get("net") or "").strip().lower()
        for pin in component.get("pins") or []
    ]
    if component.get("kind") == "V" and any(
        net and net != "0" and SUPPLY_NET_RE.fullmatch(net) for net in nets
    ):
        return True
    return bool(component.get("kind") == "I" and component.get("subtype") == "supply")


def _model_like(value):
    text = str(value or "").strip().upper()
    if not text or text == "?":
        return ""
    # Diode/BJT/MOSFET model tokens and polarity words, not passive values.
    return bool(
        re.fullmatch(
            r"(?:QNPN|QPNP|NPN|PNP|MN|MP|NMOS|PMOS|DGEN|DZENER|"
            r"Q[A-Z0-9_]+|M[A-Z0-9_]+)",
            text,
        )
    )


def _pair_connectivity_diagnostics(
    categories,
    reference,
    candidate,
    mapping,
    warnings,
):
    ref_by_id = {
        component.get("id"): component
        for component in (reference or {}).get("components") or []
    }
    cand_by_id = {
        component.get("id"): component
        for component in (candidate or {}).get("components") or []
    }
    mapped_pins = []
    for rid, cid in (mapping or {}).items():
        ref = ref_by_id.get(rid)
        cand = cand_by_id.get(cid)
        if not ref or not cand:
            continue
        ref_pins = _pin_lookup(ref)
        cand_pins = _pin_lookup(cand)
        # Use graph-diff's observed mapping hints first; otherwise pin names
        # match directly.
        explicit = {}
        for warning in warnings:
            if warning.get("code") == "pin_net_mismatch" and warning.get("component") == rid:
                explicit[warning.get("pin")] = warning.get("candidate_pin")
        for rname, rpin in ref_pins.items():
            cname = explicit.get(rname, rname)
            cpin = cand_pins.get(cname)
            if cpin is None:
                continue
            mapped_pins.append(
                {
                    "rid": rid,
                    "rpin": rname,
                    "cid": cid,
                    "cpin": cname,
                    "ref_net": rpin.get("net"),
                    "cand_net": cpin.get("net"),
                }
            )
    split_pairs = 0
    merge_pairs = 0
    for index, first in enumerate(mapped_pins):
        for second in mapped_pins[index + 1 :]:
            r1, r2 = first["ref_net"], second["ref_net"]
            c1, c2 = first["cand_net"], second["cand_net"]
            if r1 is None or r2 is None or c1 is None or c2 is None:
                continue
            ref_same = r1 == r2
            cand_same = c1 == c2
            if ref_same and not cand_same:
                split_pairs += 1
                if split_pairs <= 8:
                    _add(
                        categories,
                        "missing_wire",
                        evidence={
                            "kind": "net_split",
                            "reference_net": r1,
                            "pins": [
                                f"{first['rid']}.{first['rpin']}",
                                f"{second['rid']}.{second['rpin']}",
                            ],
                            "candidate_nets": [c1, c2],
                        },
                        review_hint="A wire, junction or gap bridge is missing between pins that share a reference net.",
                    )
            elif not ref_same and cand_same:
                merge_pairs += 1
                if merge_pairs <= 8:
                    _add(
                        categories,
                        "false_connection",
                        evidence={
                            "kind": "net_merge",
                            "candidate_net": c1,
                            "reference_nets": [r1, r2],
                            "pins": [
                                f"{first['rid']}.{first['rpin']}",
                                f"{second['rid']}.{second['rpin']}",
                            ],
                        },
                        review_hint="Distinct reference nets were merged by a false wire touch, junction, bridge or global label.",
                    )
    return {"split_pairs": split_pairs, "merge_pairs": merge_pairs}


def diagnose_failure(
    reference,
    candidate,
    *,
    diff=None,
    row=None,
    error_type="",
    error_message="",
    trace_info=None,
):
    """Return a JSON-safe diagnosis for one vector benchmark row."""
    trace_info = trace_info or {}
    categories = {}
    signals = []
    warnings = []
    mapping = {}
    if candidate is not None and reference is not None:
        if diff is None:
            from .graph_diff import compare_graphs

            diff = compare_graphs(reference, candidate)
        warnings = list(diff.get("warnings") or [])
        mapping = dict(diff.get("mapping") or {})
        exact = bool(diff.get("exact"))
    else:
        exact = False

    strict_exact = bool((row or {}).get("strict_exact", exact))
    if strict_exact and exact and not warnings:
        return {
            "schema": SCHEMA,
            "status": "exact",
            "exact": True,
            "captured": candidate is not None,
            "categories": [],
            "signals": [],
            "summary": "No reconstruction defect: reference graph matched exactly.",
        }

    captured = candidate is not None and bool((candidate or {}).get("components"))
    if not captured:
        message = str(error_message or "")
        lower = message.lower()
        figures = trace_info.get("figures")
        components_found = trace_info.get("recognized_components")
        if "raster" in lower or "scanned" in lower:
            _add(
                categories,
                "figure_segmentation_failure",
                evidence={"kind": "raster_only", "message": message[:240]},
                review_hint="The page contains no traceable vector schematic figure.",
            )
        elif figures == 0 or "no supported circuit" in lower or "no recognized" in lower:
            _add(
                categories,
                "figure_segmentation_failure",
                evidence={
                    "kind": "no_vector_figure",
                    "message": message[:240],
                    "trace": trace_info,
                },
                review_hint="Strokes and labels did not cluster into a complete electrical figure.",
            )
            if components_found == 0 or "symbol" in lower or "supported" in lower:
                _add(
                    categories,
                    "unsupported_symbol",
                    evidence={
                        "kind": "symbol_recognition_empty",
                        "message": message[:240],
                    },
                    review_hint="No supported component geometry was recognized; check symbol style or scale.",
                )
        else:
            _add(
                categories,
                "figure_segmentation_failure",
                evidence={"kind": "abstained", "message": message[:240]},
                review_hint="The figure did not produce an electrical graph for review.",
            )
        if error_type:
            signals.append({"source": "extractor_error", "type": error_type, "message": message[:240]})
        return {
            "schema": SCHEMA,
            "status": "abstained",
            "exact": False,
            "captured": False,
            "categories": sorted(categories.values(), key=lambda item: item["code"]),
            "signals": signals,
            "summary": "Extractor abstained: " + "; ".join(
                item["label"] for item in sorted(categories.values(), key=lambda item: item["code"])
            ),
        }

    # Matched/missing/extra/value/pin warnings.
    for warning in warnings:
        code = warning.get("code")
        signals.append(
            {
                "source": "graph_diff",
                "code": code,
                "component": warning.get("component"),
                "pin": warning.get("pin"),
                "expected": warning.get("expected"),
                "actual": warning.get("actual"),
            }
        )
        component_id = warning.get("component")
        if code == "missing_component":
            ref = _component_by_id(reference, component_id)
            if _supply_missing(ref):
                _add(
                    categories,
                    "missing_supply",
                    evidence={
                        "kind": "missing_supply_component",
                        "component": component_id,
                        "kind_expected": (ref or {}).get("kind"),
                        "expected_net": warning.get("expected"),
                    },
                    review_hint="A voltage/current supply component or inferred rail source is absent.",
                )
            else:
                _add(
                    categories,
                    "missing_component",
                    evidence={
                        "kind": "missing_component",
                        "component": component_id,
                        "kind_expected": (ref or {}).get("kind"),
                        "expected_net": warning.get("expected"),
                    },
                    review_hint="A declared component was not recognized; check symbol style, size, fills or overlap.",
                )
        elif code == "extra_component":
            cand = _component_by_id(candidate, component_id)
            kind = (cand or {}).get("kind")
            extra_pin_nets = {
                pin.get("net") for pin in (cand or {}).get("pins") or [] if pin.get("net")
            }
            if kind in ("V", "I") and (
                (cand or {}).get("inferred")
                or (cand or {}).get("subtype") == "supply"
                or len(extra_pin_nets) <= 2
            ):
                _add(
                    categories,
                    "false_connection",
                    evidence={
                        "kind": "extra_supply",
                        "component": component_id,
                        "component_kind": kind,
                        "nets": sorted(extra_pin_nets),
                    },
                    review_hint="An unwanted or duplicated supply was inferred; inspect rail labels, references and polarity.",
                )
            else:
                _add(
                    categories,
                    "unsupported_symbol",
                    evidence={
                        "kind": "extra_component",
                        "component": component_id,
                        "component_kind": kind,
                    },
                    review_hint="A non-circuit or misgrouped drawing shape became an extra component.",
                )
        elif code == "missing_pin":
            _add(
                categories,
                "wrong_pin",
                evidence={
                    "kind": "missing_pin",
                    "component": component_id,
                    "pin": warning.get("pin"),
                    "expected_net": warning.get("expected"),
                },
                review_hint="The matched symbol is missing a modeled terminal (for example a MOSFET bulk or BJT terminal); inspect symbol variant.",
            )
        elif code == "value_mismatch":
            ref = _component_by_id(reference, component_id)
            cand = _component_by_id(candidate, warning.get("candidate"))
            expected, actual = warning.get("expected"), warning.get("actual")
            if _model_like(expected) or _model_like(actual):
                _add(
                    categories,
                    "incorrect_polarity",
                    evidence={
                        "kind": "model_mismatch",
                        "component": component_id,
                        "expected": expected,
                        "actual": actual,
                    },
                    review_hint="Device polarity/model differs (for example NPN vs PNP or NMOS vs PMOS).",
                )
            else:
                _add(
                    categories,
                    "incorrect_label_association",
                    evidence={
                        "kind": "value_label",
                        "component": component_id,
                        "expected": expected,
                        "actual": actual,
                        "matched_kind": (ref or {}).get("kind"),
                        "candidate_kind": (cand or {}).get("kind"),
                    },
                    review_hint="A printed value was attached to the wrong component or missed during label grouping.",
                )
        elif code == "pin_net_mismatch":
            ref_pin = warning.get("pin")
            cand_pin = warning.get("candidate_pin")
            widened = False
            if cand_pin and cand_pin != ref_pin:
                ref = _component_by_id(reference, component_id)
                kind = (ref or {}).get("kind")
                for pin_pair in POLARITY_PIN_SETS.get(kind, ()):
                    if {ref_pin, cand_pin} == pin_pair:
                        _add(
                            categories,
                            "incorrect_polarity",
                            evidence={
                                "kind": "pin_swap",
                                "component": component_id,
                                "expected_pin": ref_pin,
                                "actual_pin": cand_pin,
                            },
                            review_hint="Polarity-sensitive terminals are swapped or rotated incorrectly.",
                        )
                        widened = True
                        break
                if not widened:
                    _add(
                        categories,
                        "wrong_pin",
                        evidence={
                            "kind": "pin_name_mismatch",
                            "component": component_id,
                            "expected_pin": ref_pin,
                            "actual_pin": cand_pin,
                        },
                        review_hint="A terminal was mapped to the wrong pin role.",
                    )
                    widened = True
            if not widened and warning.get("expected") == "0" and warning.get("actual") != "0":
                _add(
                    categories,
                    "missing_wire",
                    evidence={
                        "kind": "ground_not_connected",
                        "component": component_id,
                        "pin": ref_pin,
                        "expected": warning.get("expected"),
                        "actual": warning.get("actual"),
                    },
                    review_hint="A ground reference symbol or its wire connection was missed.",
                )

    connectivity = _pair_connectivity_diagnostics(
        categories, reference, candidate, mapping, warnings
    )

    # Detect model/polarity mismatch even when graph_diff matched the component
    # value through a wildcard or omitted a warning.
    ref_by_id = {
        component.get("id"): component
        for component in (reference or {}).get("components") or []
    }
    cand_by_id = {
        component.get("id"): component
        for component in (candidate or {}).get("components") or []
    }
    for rid, cid in mapping.items():
        ref = ref_by_id.get(rid)
        cand = cand_by_id.get(cid)
        if not ref or not cand:
            continue
        if (ref.get("kind") in ("Q", "M", "D") or ref.get("kind") == "E") and str(
            ref.get("value") or ""
        ) != str(cand.get("value") or ""):
            if _model_like(ref.get("value")) or _model_like(cand.get("value")):
                _add(
                    categories,
                    "incorrect_polarity",
                    evidence={
                        "kind": "model_mismatch",
                        "component": rid,
                        "expected": ref.get("value"),
                        "actual": cand.get("value"),
                    },
                    review_hint="Device polarity/model differs from the reference.",
                )
        # A declared supply component present with wrong reference wiring is a
        # supply problem rather than only a generic merge.
        if ref.get("kind") in ("V", "I") and not (
            {p.get("net") for p in ref.get("pins") or []}
            == {p.get("net") for p in cand.get("pins") or []}
        ):
            ref_nets = {p.get("net") for p in ref.get("pins") or []}
            cand_nets = {p.get("net") for p in cand.get("pins") or []}
            if ref_nets and "0" in ref_nets and "0" not in cand_nets:
                _add(
                    categories,
                    "missing_supply",
                    evidence={
                        "kind": "supply_reference_lost",
                        "component": rid,
                        "expected_nets": sorted(str(v) for v in ref_nets),
                        "actual_nets": sorted(str(v) for v in cand_nets),
                    },
                    review_hint="The supply is not referenced to ground; check its second terminal and ground symbol.",
                )

    if not categories and warnings:
        _add(
            categories,
            "unsupported_symbol",
            evidence={"kind": "unclassified_graph_mismatch", "warnings": len(warnings)},
            review_hint="The graph differs but did not match a more specific diagnostic rule.",
        )
    elif not categories and row is not None and not strict_exact:
        _add(
            categories,
            "figure_segmentation_failure",
            evidence={"kind": "unclassified_mismatch"},
            review_hint="Graph mismatch without a specific electrical category; inspect figure grouping.",
        )

    ordered = sorted(categories.values(), key=lambda item: item["code"])
    return {
        "schema": SCHEMA,
        "status": "exact" if not ordered and strict_exact else "incorrect",
        "exact": bool(exact),
        "strict_exact": strict_exact,
        "captured": True,
        "categories": ordered,
        "signals": signals[:80],
        "connectivity": connectivity,
        "summary": (
            "No reconstruction defect: reference graph matched exactly."
            if not ordered
            else "; ".join(item["label"] for item in ordered)
        ),
    }


def summarize_diagnostics(rows):
    """Aggregate category counts across diagnostic records."""
    counts = {code: 0 for code in sorted(CATEGORY_LABELS)}
    failed_rows = 0
    exact_rows = 0
    for record in rows:
        if record.get("status") == "exact":
            exact_rows += 1
            continue
        if record.get("status") in ("incorrect", "abstained"):
            failed_rows += 1
        for entry in record.get("categories") or []:
            code = entry.get("code")
            if code in counts:
                counts[code] += 1
    return {
        "schema": SCHEMA,
        "rows": len(rows),
        "exact_rows": exact_rows,
        "failed_rows": failed_rows,
        "category_row_counts": counts,
    }

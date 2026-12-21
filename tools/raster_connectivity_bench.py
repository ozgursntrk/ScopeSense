"""Offline deterministic benchmark for Phase 3 raster pin/connectivity/calibration.

Usage (from the worktree root after loading tmp/env.ps1):
    & $py tools/raster_connectivity_bench.py
    & $py tools/raster_connectivity_bench.py --single 340 --circuits 160 --out tmp/phase3_metrics.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
import django  # noqa: E402

django.setup()

from lab import (  # noqa: E402
    raster_confidence,
    raster_connectivity,
    raster_import,
    raster_pins,
    raster_wires,
)
from lab.circuit_graph import NetResolver  # noqa: E402
from lab.test_raster_pins import (  # noqa: E402
    build_dataset,
    build_phase3_circuit_dataset,
    build_phase3_single_dataset,
)

PASSIVE_CLASSES = {"resistor", "capacitor", "inductor"}
ACTIVE_CLASSES = {"bjt", "mosfet", "diode", "opamp", "voltage", "current"}


def _pin_match_map(entry, reference_component):
    """Map reference pin names -> predicted pin dicts (unordered for passives)."""
    ref_pins = reference_component["pins"]
    pred_pins = {
        name: data
        for name, data in ((entry.get("pins") or {}).items() if isinstance(entry, dict) else [])
        if isinstance(data, dict) and isinstance(data.get("point"), (list, tuple))
    }
    mapping = {}
    cls = reference_component.get("class") or reference_component.get("cls")
    if cls in PASSIVE_CLASSES and len(ref_pins) == 2 and len(pred_pins) == 2:
        ref_items = list(ref_pins.items())
        pred_items = list(pred_pins.items())
        best = None
        for order in ((0, 1), (1, 0)):
            total = 0.0
            for (_, rp), pi in zip(ref_items, order):
                pp = pred_items[pi][1]["point"]
                total += math.hypot(pp[0] - rp[0], pp[1] - rp[1])
            if best is None or total < best[0]:
                best = (total, order)
        for (name, _rp), pi in zip(ref_items, best[1]):
            mapping[name] = pred_items[pi][1]
        return mapping
    for name in ref_pins:
        if name in pred_pins:
            mapping[name] = pred_pins[name]
    return mapping


def _tolerance(reference_component):
    box = reference_component.get("box_px")
    if not box and "symbol_size" in reference_component:
        size = float(reference_component["symbol_size"])
    elif box:
        size = max(float(box[2] - box[0]), float(box[3] - box[1]))
    else:
        size = 90.0
    return max(3.0, 0.05 * size)


def _record_pin(
    records,
    pin_data,
    correct,
    *,
    cls,
    kind,
    wired,
    distance,
    symbol_entry,
):
    if not isinstance(pin_data, dict):
        return
    conf = float(pin_data.get("confidence", 0.0) or 0.0)
    accepted = pin_data.get("policy_accepted")
    if accepted is None:
        accepted = raster_confidence.policy_decision(
            symbol_entry, None
        )["accepted"] and conf >= raster_confidence.DEFAULT_POLICY["min_pin_confidence"]
    records.append(
        {
            "confidence": conf,
            "correct": bool(correct),
            "accepted": bool(accepted),
            "class": cls,
            "kind": kind,
            "wired": bool(wired),
            "distance": round(float(distance), 3),
        }
    )


def evaluate_single_sample(sample):
    det = sample["detections"][0]
    ref = sample["reference"]
    cls = ref["class"]
    rgb = sample["rgb"]
    result = raster_pins.recognize_pins(rgb, [det])
    entry = result["symbols"].get(det["id"], {})
    tol = _tolerance(ref)
    mapping = _pin_match_map(entry, ref)
    stats = Counter()
    per_class = defaultdict(Counter)
    pin_records = []
    polarity_records = []
    max_conf = 0.0
    for name, ref_point in ref["pins"].items():
        per_class[cls]["pins"] += 1
        stats["pins"] += 1
        if name not in mapping:
            stats["missing"] += 1
            per_class[cls]["missing"] += 1
            continue
        pin_data = mapping[name]
        point = pin_data["point"]
        distance = math.hypot(point[0] - ref_point[0], point[1] - ref_point[1])
        pconf = float(pin_data.get("confidence", 0.0) or 0.0)
        max_conf = max(max_conf, pconf)
        correct = distance <= tol
        if correct:
            stats["correct"] += 1
            per_class[cls]["correct"] += 1
        else:
            stats["wrong"] += 1
            per_class[cls]["wrong"] += 1
            if pconf >= 0.8:
                stats["raw_high_conf_wrong"] += 1
        if ref.get("wires"):
            stats["wired_pins"] += 1
            if correct:
                stats["wired_correct"] += 1
        else:
            stats["wireless_pins"] += 1
            if correct:
                stats["wireless_correct"] += 1
        _record_pin(
            pin_records,
            pin_data,
            correct,
            cls=cls,
            kind="single",
            wired=bool(ref.get("wires")),
            distance=distance,
            symbol_entry=entry,
        )
    predicted_names = set((entry.get("pins") or {}).keys())
    for name in predicted_names - set(ref["pins"].keys()):
        stats["extra"] += 1
    if ref.get("polarity") is not None:
        stats["polarity_total"] += 1
        predicted = entry.get("polarity")
        if predicted is None:
            stats["pol_missing"] += 1
        elif predicted == ref["polarity"]:
            stats["pol_correct"] += 1
        else:
            stats["pol_wrong"] += 1
        polarity_records.append(
            {
                "actual": ref["polarity"],
                "predicted": predicted,
                "class": cls,
                "kind": "single",
                "wired": bool(ref.get("wires")),
            }
        )
    return {
        "stats": stats,
        "per_class": per_class,
        "pin_records": pin_records,
        "polarity_records": polarity_records,
        "max_pin_confidence": max_conf,
    }


def _sample_components(sample):
    ref = sample["reference"]
    if ref.get("class") == "circuit":
        return ref.get("components") or []
    # Normalize single-symbol samples to a component view.
    return [
        {
            "id": ref["id"],
            "class": ref["class"],
            "pins": ref["pins"],
            "box_px": ref["box_px"],
            "polarity": ref.get("polarity"),
        }
    ]


def evaluate_circuit_sample(sample):
    rgb = sample["rgb"]
    detections = sample["detections"]
    ref = sample["reference"]
    height, width = rgb.shape[:2]
    pin_result = raster_pins.recognize_pins(rgb, detections)
    raw_trace = raster_wires.trace_wires(rgb, detections)
    trace = raster_import.sanitize_trace(raw_trace, width, height, detections)
    connectivity = raster_connectivity.reconstruct_connectivity(
        rgb,
        detections,
        pin_result,
        trace,
        ports_result={"open_circles": []},
    )
    components = ref.get("components") or []
    stats = Counter()
    per_class = defaultdict(Counter)
    pin_records = []
    polarity_records = []
    tolerance_by_component = {}
    predicted_points = {}
    matched_ref_pins = set()
    for component in components:
        ident = component["id"]
        entry = pin_result["symbols"].get(ident, {})
        mapping = _pin_match_map(entry, component)
        tol = _tolerance(component)
        tolerance_by_component[ident] = tol
        cls = component.get("class")
        for name, ref_point in component["pins"].items():
            stats["pins"] += 1
            per_class[cls]["pins"] += 1
            if name not in mapping:
                stats["missing"] += 1
                per_class[cls]["missing"] += 1
                continue
            pin_data = mapping[name]
            point = pin_data["point"]
            matched_ref_pins.add((ident, name))
            predicted_points[(ident, name)] = [float(point[0]), float(point[1])]
            distance = math.hypot(point[0] - ref_point[0], point[1] - ref_point[1])
            pconf = float(pin_data.get("confidence", 0.0) or 0.0)
            correct = distance <= tol
            if correct:
                stats["correct"] += 1
                per_class[cls]["correct"] += 1
            else:
                stats["wrong"] += 1
                per_class[cls]["wrong"] += 1
                if pconf >= 0.8:
                    stats["raw_high_conf_wrong"] += 1
            _record_pin(
                pin_records,
                pin_data,
                correct,
                cls=cls,
                kind="circuit",
                wired=True,
                distance=distance,
                symbol_entry=entry,
            )
        predicted_names = set((entry.get("pins") or {}).keys())
        for name in predicted_names - set(component["pins"].keys()):
            stats["extra"] += 1
        if component.get("polarity") is not None and entry:
            stats["polarity_total"] += 1
            predicted = entry.get("polarity")
            if predicted is None:
                stats["pol_missing"] += 1
            elif predicted == component["polarity"]:
                stats["pol_correct"] += 1
            else:
                stats["pol_wrong"] += 1
            polarity_records.append(
                {
                    "actual": component["polarity"],
                    "predicted": predicted,
                    "class": cls,
                    "kind": "circuit",
                    "wired": True,
                }
            )
    # Resolve predicted net partition in crop pixel coordinates matching the
    # production resolver (segment merge tolerance 0.45, pin tolerance 3.5).
    verified_junctions = [
        tuple(junction["point"])
        for junction in connectivity["trace"].get("junctions") or []
        if junction.get("verified")
    ]
    resolver = NetResolver(
        connectivity["trace"].get("segments") or [],
        verified_junctions,
        tol=0.45,
    )
    pin_net_keys = {}
    unrooted = []
    for pin_key, point in predicted_points.items():
        roots = resolver.roots_at(point, tol=3.5)
        if len(roots) == 1:
            pin_net_keys[pin_key] = ("wire", min(roots))
        elif len(roots) > 1:
            pin_net_keys[pin_key] = ("conflict", pin_key, tuple(sorted(roots)))
            stats["conflict_pins"] += 1
        else:
            unrooted.append(pin_key)
    coincident = defaultdict(list)
    for pin_key in unrooted:
        x, y = predicted_points[pin_key]
        coincident[(round(x * 2) / 2.0, round(y * 2) / 2.0)].append(pin_key)
    for coordinate, keys in coincident.items():
        if len(keys) > 1:
            for pin_key in keys:
                pin_net_keys[pin_key] = ("pin", coordinate)
        else:
            pin_net_keys[keys[0]] = ("open", keys[0])
    truth_group = {}
    for group_index, group in enumerate(ref.get("nets") or []):
        for component_id, pin_name in group:
            truth_group[(component_id, pin_name)] = group_index
    all_pins = [
        (component["id"], pin_name)
        for component in components
        for pin_name in component["pins"]
    ]
    for pin_key in all_pins:
        if pin_key not in pin_net_keys:
            pin_net_keys[pin_key] = ("missing", pin_key)
    # Recovered truth edges and pair precision/recall.
    edge_style_counter = Counter()
    edge_style_recovered = Counter()
    for edge in ref.get("edges") or []:
        key_a = (edge["a"][0], edge["a"][1])
        key_b = (edge["b"][0], edge["b"][1])
        style = edge.get("style", "unknown")
        edge_style_counter[style] += 1
        predicted_a = pin_net_keys.get(key_a)
        predicted_b = pin_net_keys.get(key_b)
        if (
            predicted_a is not None
            and predicted_a == predicted_b
            and not (isinstance(predicted_a, tuple) and predicted_a[0] in ("open", "missing", "conflict"))
        ):
            edge_style_recovered[style] += 1
            edge_style_recovered["_total"] += 1
        edge_style_counter["_total"] += 1
        stats["edges_total"] += 1
        if key_a in truth_group and key_b in truth_group:
            stats["true_pairs_total"] += 1
            if predicted_a == predicted_b and not (
                isinstance(predicted_a, tuple) and predicted_a[0] in ("open", "missing", "conflict")
            ):
                stats["true_pairs_connected"] += 1
    false_merge_pairs = 0
    for first_index in range(len(all_pins)):
        first = all_pins[first_index]
        first_net = pin_net_keys.get(first)
        for second_index in range(first_index + 1, len(all_pins)):
            second = all_pins[second_index]
            if truth_group.get(first) != truth_group.get(second):
                if (
                    first_net is not None
                    and first_net == pin_net_keys.get(second)
                    and isinstance(first_net, tuple)
                    and first_net[0] not in ("open", "missing", "conflict")
                ):
                    false_merge_pairs += 1
    stats["false_merge_pairs"] += false_merge_pairs
    if false_merge_pairs:
        stats["samples_with_false_merge"] += 1
    all_edges_recovered = edge_style_recovered["_total"] == edge_style_counter["_total"] and edge_style_counter["_total"] > 0
    if all_edges_recovered:
        stats["samples_all_edges_recovered"] += 1
    if false_merge_pairs == 0:
        stats["samples_no_false_merge"] += 1
    stats["samples"] += 1
    stats["components"] += len(components)
    stats["unmatched_pins"] += len(all_pins) - len(matched_ref_pins)
    stats["inferred_segments"] += len(connectivity.get("inferred_segments") or [])
    for method, count in (connectivity.get("diagnostics", {}).get("inferred_methods") or {}).items():
        stats[f"inferred_{method}"] += count
    return {
        "stats": stats,
        "per_class": per_class,
        "pin_records": pin_records,
        "polarity_records": polarity_records,
        "edge_styles": dict(edge_style_recovered),
        "edge_style_totals": {key: edge_style_counter[key] for key in edge_style_counter if key != "_total"},
        "connectivity": connectivity["diagnostics"],
    }


def _merge_metrics(parts):
    merged = Counter()
    per_class = defaultdict(Counter)
    pin_records = []
    polarity_records = []
    for part in parts:
        merged.update(part["stats"])
        for cls, counts in part["per_class"].items():
            per_class[cls].update(counts)
        pin_records.extend(part.get("pin_records") or [])
        polarity_records.extend(part.get("polarity_records") or [])
    return merged, per_class, pin_records, polarity_records


def _finalize_pin_metrics(stats):
    pins = stats.get("pins", 0)
    correct = stats.get("correct", 0)
    missing = stats.get("missing", 0)
    wrong = stats.get("wrong", 0)
    return {
        "samples": stats.get("samples", 0),
        "components": stats.get("components", 0),
        "pins": pins,
        "correct": correct,
        "missing": missing,
        "wrong": wrong,
        "extra": stats.get("extra", 0),
        "pin_accuracy": round(correct / pins, 4) if pins else 0.0,
        "raw_high_confidence_wrong_pins": stats.get("raw_high_conf_wrong", 0),
        "polarity_total": stats.get("polarity_total", 0),
        "polarity_correct": stats.get("pol_correct", 0),
        "polarity_missing": stats.get("pol_missing", 0),
        "polarity_wrong": stats.get("pol_wrong", 0),
        "polarity_accuracy": round(
            stats.get("pol_correct", 0) / max(stats.get("polarity_total", 0), 1), 4
        ),
    }


def _oracle_pin_result(sample):
    symbols = {}
    for component in sample["reference"].get("components") or []:
        symbols[component["id"]] = {
            "status": "ok",
            "confidence": 0.95,
            "polarity": component.get("polarity"),
            "pins": {
                name: {"point": [float(point[0]), float(point[1])], "confidence": 0.95}
                for name, point in component["pins"].items()
            },
        }
    return {"symbols": symbols, "warnings": []}


def _resolved_net_keys(points, segments, junctions):
    resolver = NetResolver(segments, junctions, tol=0.45)
    keys = {}
    unrooted = []
    for pin_key, point in points.items():
        roots = resolver.roots_at(point, tol=3.5)
        if len(roots) == 1:
            keys[pin_key] = ("wire", min(roots))
        elif len(roots) > 1:
            keys[pin_key] = ("conflict", pin_key, tuple(sorted(roots)))
        else:
            unrooted.append(pin_key)
    groups = defaultdict(list)
    for pin_key in unrooted:
        x, y = points[pin_key]
        groups[(round(x * 2) / 2.0, round(y * 2) / 2.0)].append(pin_key)
    for coordinate, keys_in_group in groups.items():
        if len(keys_in_group) > 1:
            for pin_key in keys_in_group:
                keys[pin_key] = ("pin", coordinate)
        else:
            keys[keys_in_group[0]] = ("open", keys_in_group[0])
    return keys


def _edge_partition_metrics(ref, keys):
    all_pins = [
        (component_id, pin_name)
        for component_id, pins in (ref.get("pins") or {}).items()
        for pin_name in pins
    ]
    if ref.get("class") == "circuit":
        all_pins = [
            (component["id"], pin_name)
            for component in ref.get("components") or []
            for pin_name in component["pins"]
        ]
    truth_group = {}
    for group_index, group in enumerate(ref.get("nets") or []):
        for component_id, pin_name in group:
            truth_group[(component_id, pin_name)] = group_index
    edge_by_style = Counter()
    recovered_by_style = Counter()
    edges_total = 0
    edges_recovered = 0
    for edge in ref.get("edges") or []:
        key_a = (edge["a"][0], edge["a"][1])
        key_b = (edge["b"][0], edge["b"][1])
        style = edge.get("style", "unknown")
        edges_total += 1
        edge_by_style[style] += 1
        predicted_a = keys.get(key_a)
        predicted_b = keys.get(key_b)
        connected = (
            predicted_a is not None
            and predicted_a == predicted_b
            and not (
                isinstance(predicted_a, tuple)
                and predicted_a[0] in ("open", "missing", "conflict")
            )
        )
        if connected:
            edges_recovered += 1
            recovered_by_style[style] += 1
    false_merges = 0
    for first_index in range(len(all_pins)):
        first = all_pins[first_index]
        first_key = keys.get(first)
        if not isinstance(first_key, tuple) or first_key[0] in ("open", "missing", "conflict"):
            continue
        for second_index in range(first_index + 1, len(all_pins)):
            second = all_pins[second_index]
            if truth_group.get(first) == truth_group.get(second):
                continue
            if keys.get(second) == first_key:
                false_merges += 1
    return {
        "edges_total": edges_total,
        "edges_recovered": edges_recovered,
        "edge_by_style": dict(edge_by_style),
        "recovered_by_style": dict(recovered_by_style),
        "false_merges": false_merges,
    }


def evaluate_oracle_connectivity(circuits):
    """Measure connectivity reconstruction with reference pins held fixed."""
    results = {
        "baseline": Counter(),
        "reconstructed": Counter(),
        "baseline_styles": Counter(),
        "reconstructed_styles": Counter(),
        "baseline_style_totals": Counter(),
        "reconstructed_style_totals": Counter(),
    }
    for sample in circuits:
        rgb = sample["rgb"]
        detections = sample["detections"]
        height, width = rgb.shape[:2]
        raw_trace = raster_wires.trace_wires(rgb, detections)
        trace = raster_import.sanitize_trace(raw_trace, width, height, detections)
        pin_result = _oracle_pin_result(sample)
        connectivity = raster_connectivity.reconstruct_connectivity(
            rgb,
            detections,
            pin_result,
            trace,
            ports_result={"open_circles": []},
        )
        points = {
            (component["id"], name): [float(point[0]), float(point[1])]
            for component in sample["reference"].get("components") or []
            for name, point in component["pins"].items()
        }
        for label, segments, junctions in (
            ("baseline", trace["segments"], trace.get("junctions") or []),
            (
                "reconstructed",
                connectivity["trace"]["segments"],
                connectivity["trace"].get("junctions") or [],
            ),
        ):
            verified = [
                tuple(junction["point"])
                for junction in junctions
                if junction.get("verified")
            ]
            keys = _resolved_net_keys(points, segments, verified)
            metrics = _edge_partition_metrics(sample["reference"], keys)
            results[label]["samples"] += 1
            results[label]["edges_total"] += metrics["edges_total"]
            results[label]["edges_recovered"] += metrics["edges_recovered"]
            results[label]["false_merges"] += metrics["false_merges"]
            results[f"{label}_styles"].update(metrics["recovered_by_style"])
            results[f"{label}_style_totals"].update(metrics["edge_by_style"])
            if metrics["edges_recovered"] == metrics["edges_total"] and metrics["false_merges"] == 0:
                results[label]["samples_all_edges"] += 1
    output = {}
    for label in ("baseline", "reconstructed"):
        stats = results[label]
        total = stats.get("edges_total", 0)
        recovered = stats.get("edges_recovered", 0)
        output[label] = {
            "samples": stats.get("samples", 0),
            "edges_total": total,
            "edges_recovered": recovered,
            "edge_recall": round(recovered / max(total, 1), 4),
            "false_merges": stats.get("false_merges", 0),
            "samples_all_edges": stats.get("samples_all_edges", 0),
            "edge_recall_by_style": {
                style: {
                    "total": results[f"{label}_style_totals"][style],
                    "recovered": results[f"{label}_styles"].get(style, 0),
                    "recall": round(
                        results[f"{label}_styles"].get(style, 0)
                        / max(results[f"{label}_style_totals"][style], 1),
                        4,
                    ),
                }
                for style in sorted(results[f"{label}_style_totals"])
            },
        }
    return output


def evaluate_original_138():
    samples = build_dataset()
    parts = []
    for sample in samples:
        part = evaluate_single_sample(sample)
        part["stats"]["samples"] = 1
        parts.append(part)
    stats, per_class, pin_records, polarity_records = _merge_metrics(parts)
    return {
        "n": len(samples),
        "pin_metrics": _finalize_pin_metrics(stats),
        "per_class": {
            cls: {
                "pins": values.get("pins", 0),
                "correct": values.get("correct", 0),
                "missing": values.get("missing", 0),
                "wrong": values.get("wrong", 0),
            }
            for cls, values in sorted(per_class.items())
        },
        "calibration": raster_confidence.calibration_report(pin_records, polarity_records),
    }


def run_benchmark(single_count, circuit_count, seed_single, seed_circuit):
    start = time.time()
    singles = build_phase3_single_dataset(single_count, seed=seed_single)
    circuits = build_phase3_circuit_dataset(circuit_count, seed=seed_circuit)
    single_parts = []
    for sample in singles:
        part = evaluate_single_sample(sample)
        part["stats"]["samples"] = 1
        single_parts.append(part)
    single_stats, single_per_class, single_records, single_polarity = _merge_metrics(single_parts)
    circuit_parts = []
    edge_style_recovered = Counter()
    edge_style_totals = Counter()
    for sample in circuits:
        part = evaluate_circuit_sample(sample)
        circuit_parts.append(part)
        edge_style_recovered.update(part.get("edge_styles") or {})
        edge_style_totals.update(part.get("edge_style_totals") or {})
    circuit_stats, circuit_per_class, circuit_records, circuit_polarity = _merge_metrics(circuit_parts)
    all_stats = single_stats + circuit_stats
    all_records = single_records + circuit_records
    all_polarity = single_polarity + circuit_polarity
    calibration = raster_confidence.calibration_report(all_records, all_polarity)
    single_calibration = raster_confidence.calibration_report(single_records, single_polarity)
    circuit_calibration = raster_confidence.calibration_report(circuit_records, circuit_polarity)
    wired_records = [record for record in all_records if record.get("wired")]
    wireless_records = [record for record in all_records if not record.get("wired")]
    wired_polarity = [record for record in all_polarity if record.get("wired")]
    wireless_polarity = [record for record in all_polarity if not record.get("wired")]
    connectivity_metrics = {
        "samples": circuit_stats.get("samples", 0),
        "components": circuit_stats.get("components", 0),
        "edges_total": circuit_stats.get("edges_total", 0),
        "edges_recovered": edge_style_recovered.get("_total", 0),
        "edge_recall": round(
            edge_style_recovered.get("_total", 0) / max(circuit_stats.get("edges_total", 0), 1),
            4,
        ),
        "edge_recall_by_style": {
            style: {
                "total": edge_style_totals.get(style, 0),
                "recovered": edge_style_recovered.get(style, 0),
                "recall": round(
                    edge_style_recovered.get(style, 0) / max(edge_style_totals.get(style, 0), 1),
                    4,
                ),
            }
            for style in sorted(edge_style_totals)
        },
        "true_pair_recall": round(
            circuit_stats.get("true_pairs_connected", 0)
            / max(circuit_stats.get("true_pairs_total", 0), 1),
            4,
        ),
        "false_merge_pairs": circuit_stats.get("false_merge_pairs", 0),
        "samples_all_edges_recovered": circuit_stats.get("samples_all_edges_recovered", 0),
        "samples_no_false_merge": circuit_stats.get("samples_no_false_merge", 0),
        "samples_with_false_merge": circuit_stats.get("samples_with_false_merge", 0),
        "unmatched_pins": circuit_stats.get("unmatched_pins", 0),
        "conflict_pins": circuit_stats.get("conflict_pins", 0),
        "inferred_segments_total": circuit_stats.get("inferred_segments", 0),
        "inferred_methods": {
            key[len("inferred_"):]: value
            for key, value in circuit_stats.items()
            if key.startswith("inferred_") and key != "inferred_segments"
        },
    }
    oracle_connectivity = evaluate_oracle_connectivity(circuits)
    result = {
        "config": {
            "single_count": len(singles),
            "circuit_count": len(circuits),
            "total_samples": len(singles) + len(circuits),
            "seed_single": seed_single,
            "seed_circuit": seed_circuit,
            "policy": raster_confidence.DEFAULT_POLICY,
            "elapsed_seconds": round(time.time() - start, 2),
        },
        "oracle_pin_connectivity": oracle_connectivity,
        "single": {
            "pin_metrics": _finalize_pin_metrics(single_stats),
            "per_class": {
                cls: {
                    "pins": values.get("pins", 0),
                    "correct": values.get("correct", 0),
                    "missing": values.get("missing", 0),
                    "wrong": values.get("wrong", 0),
                }
                for cls, values in sorted(single_per_class.items())
            },
            "calibration": single_calibration,
        },
        "circuit": {
            "pin_metrics": _finalize_pin_metrics(circuit_stats),
            "per_class": {
                cls: {
                    "pins": values.get("pins", 0),
                    "correct": values.get("correct", 0),
                    "missing": values.get("missing", 0),
                    "wrong": values.get("wrong", 0),
                }
                for cls, values in sorted(circuit_per_class.items())
            },
            "connectivity": connectivity_metrics,
            "calibration": circuit_calibration,
        },
        "all": {
            "pin_metrics": _finalize_pin_metrics(all_stats),
            "calibration": calibration,
            "single_calibration": single_calibration,
            "circuit_calibration": circuit_calibration,
            "wired_calibration": raster_confidence.calibration_report(
                wired_records, wired_polarity
            ),
            "wireless_calibration": raster_confidence.calibration_report(
                wireless_records, wireless_polarity
            ),
            "raw_confidence_max": round(max((record["confidence"] for record in all_records), default=0.0), 4),
        },
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--single", type=int, default=340)
    parser.add_argument("--circuits", type=int, default=160)
    parser.add_argument("--seed-single", type=int, default=9001)
    parser.add_argument("--seed-circuit", type=int, default=9002)
    parser.add_argument("--out", default="tmp/phase3_metrics.json")
    parser.add_argument("--skip-original", action="store_true")
    args = parser.parse_args()
    output = {
        "phase3": run_benchmark(args.single, args.circuits, args.seed_single, args.seed_circuit),
        "original_138": None if args.skip_original else evaluate_original_138(),
    }
    destination = Path(args.out)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")
    phase3 = output["phase3"]
    print(
        "phase3",
        "samples", phase3["config"]["total_samples"],
        "pins", phase3["all"]["pin_metrics"]["pins"],
        "correct", phase3["all"]["pin_metrics"]["correct"],
        "missing", phase3["all"]["pin_metrics"]["missing"],
        "wrong", phase3["all"]["pin_metrics"]["wrong"],
        "pin_acc", phase3["all"]["pin_metrics"]["pin_accuracy"],
        "edge_recall", phase3["circuit"]["connectivity"]["edge_recall"],
        "oracle_base", phase3["oracle_pin_connectivity"]["baseline"]["edge_recall"],
        "oracle_recon", phase3["oracle_pin_connectivity"]["reconstructed"]["edge_recall"],
        "false_merges", phase3["circuit"]["connectivity"]["false_merge_pairs"],
        "brier", phase3["all"]["calibration"]["brier_score"],
        "ece", phase3["all"]["calibration"]["expected_calibration_error"],
        "wrong_accepted", phase3["all"]["calibration"]["accepted"]["wrong_accepted"],
        "elapsed", phase3["config"]["elapsed_seconds"],
    )
    if output["original_138"]:
        print(
            "original_138",
            "pins", output["original_138"]["pin_metrics"]["pins"],
            "correct", output["original_138"]["pin_metrics"]["correct"],
            "missing", output["original_138"]["pin_metrics"]["missing"],
            "wrong", output["original_138"]["pin_metrics"]["wrong"],
        )


if __name__ == "__main__":
    main()

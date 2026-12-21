"""Coordinate normalization, exact inverse mapping, and adaptive multi-scale verification.

Wraps the core vector tracer so every figure is analyzed inside a canonical 1.0x
coordinate space determined by :mod:`lab.vector_scale`, then mapped back to
exact original PDF coordinates (for overlays, SVG views, and review evidence).

Efficiency & confidence discipline:
- High-confidence primary scale estimates with electrically clean graphs execute
  in a SINGLE pass (zero brute-force overhead).
- Only when primary scale confidence is low or structural red flags appear
  (abstention, shorted component pins, unresolved junction conflicts, or low
  connectivity) are at most 2 alternative scale hypotheses evaluated and scored
  for electrical/geometric consistency.
- If competing scale hypotheses yield conflicting topologies with close scores,
  graph confidence is lowered and a ``scale_ambiguity`` review unknown is added
  so ambiguous extractions are never reported as confident.
"""

from __future__ import annotations

import math
from collections import Counter

from . import vector_scale


def normalize_figure(figure, sx, sy=None):
    """Return a scale-normalized shallow copy of ``figure`` and its transform dict."""
    sx = max(0.05, float(sx))
    sy = sx if sy is None else max(0.05, float(sy))
    s_geom = math.sqrt(sx * sy)

    def _norm_stroke(stroke):
        pts = tuple((float(p[0]) / sx, float(p[1]) / sy) for p in stroke["points"])
        b = stroke["bbox"]
        w_raw = float(stroke.get("width", 1.0))
        norm_w = round(w_raw / s_geom, 4) if w_raw > 0 else 0.0
        return {
            **stroke,
            "points": pts,
            "bbox": (float(b[0]) / sx, float(b[1]) / sy, float(b[2]) / sx, float(b[3]) / sy),
            "width": norm_w,
        }

    def _norm_label(label):
        b = label["bbox"]
        out = {
            **label,
            "bbox": (float(b[0]) / sx, float(b[1]) / sy, float(b[2]) / sx, float(b[3]) / sy),
        }
        if "size" in out and out["size"] is not None:
            out["size"] = float(out["size"]) / sy
        if "x" in out and out["x"] is not None:
            out["x"] = float(out["x"]) / sx
        if "y" in out and out["y"] is not None:
            out["y"] = float(out["y"]) / sy
        return out

    fb = figure["bbox"]
    norm = {
        **figure,
        "drawable": [_norm_stroke(s) for s in figure["drawable"]],
        "fills": [_norm_stroke(s) for s in figure["fills"]],
        "labels": [_norm_label(lb) for lb in figure.get("labels", ())],
        "bbox": (float(fb[0]) / sx, float(fb[1]) / sy, float(fb[2]) / sx, float(fb[3]) / sy),
    }
    transform = {"sx": sx, "sy": sy, "s_geom": s_geom}
    return norm, transform


def _inv_pt(pt, sx, sy):
    return [round(float(pt[0]) * sx, 2), round(float(pt[1]) * sy, 2)]


def _inv_box(box, sx, sy):
    return [
        round(float(box[0]) * sx, 2),
        round(float(box[1]) * sy, 2),
        round(float(box[2]) * sx, 2),
        round(float(box[3]) * sy, 2),
    ]


def denormalize_result(result, transform, orig_figure, page_size, *, scale_meta=None):
    """Map every spatial coordinate in a traced result back to original PDF space."""
    sx = float(transform["sx"])
    sy = float(transform["sy"])
    s_geom = float(transform["s_geom"])
    graph = result["graph"]

    if isinstance(graph.get("source"), dict):
        graph["source"]["width"] = round(float(page_size[0]), 2)
        graph["source"]["height"] = round(float(page_size[1]), 2)
    graph["figure"]["bbox"] = [round(float(v), 2) for v in orig_figure["bbox"]]

    for comp in graph.get("components", ()):
        if comp.get("bbox") and len(comp["bbox"]) == 4:
            comp["bbox"] = _inv_box(comp["bbox"], sx, sy)
        if abs(sx - sy) > 1e-4 and comp.get("orientation") is not None:
            rad = math.radians(float(comp["orientation"]))
            comp["orientation"] = round(
                math.degrees(math.atan2(math.sin(rad) * sy, math.cos(rad) * sx)), 2
            )
        for pin in comp.get("pins", ()):
            if pin.get("point") is not None:
                pin["point"] = _inv_pt(pin["point"], sx, sy)
        for ev in comp.get("evidence", ()):
            if isinstance(ev, dict) and isinstance(ev.get("point"), (list, tuple)) and len(ev["point"]) == 2:
                ev["point"] = _inv_pt(ev["point"], sx, sy)

    for wire in graph.get("wires", ()):
        wire["points"] = [_inv_pt(p, sx, sy) for p in wire.get("points", ())]
        for ev in wire.get("evidence", ()):
            if isinstance(ev, dict) and isinstance(ev.get("gap"), (int, float)):
                ev["gap"] = round(float(ev["gap"]) * s_geom, 2)

    for junc in graph.get("junctions", ()):
        if junc.get("point") is not None:
            junc["point"] = _inv_pt(junc["point"], sx, sy)
        for ev in junc.get("evidence", ()):
            if isinstance(ev, dict):
                if isinstance(ev.get("radius"), (int, float)):
                    ev["radius"] = round(float(ev["radius"]) * s_geom, 2)
                if isinstance(ev.get("overshoot"), (int, float)):
                    ev["overshoot"] = round(float(ev["overshoot"]) * s_geom, 2)

    for label in graph.get("labels", ()):
        if label.get("bbox") and len(label["bbox"]) == 4:
            label["bbox"] = _inv_box(label["bbox"], sx, sy)

    for port in graph.get("ports", ()):
        if port.get("point") is not None:
            port["point"] = _inv_pt(port["point"], sx, sy)

    for unk in graph.get("unknowns", ()):
        if unk.get("points"):
            unk["points"] = [_inv_pt(p, sx, sy) for p in unk["points"]]

    # Restore exact un-rounded original PDF strokes & fills for overlays/SVG.
    if "source" in graph:
        graph["source"]["strokes"] = [
            {
                "points": [[round(float(x), 2), round(float(y), 2)] for x, y in s["points"]],
                "closed": bool(s.get("closed")),
                "stroked": bool(s.get("stroked")),
                "filled": bool(s.get("filled")),
                "width": s.get("width", 1),
            }
            for s in orig_figure["drawable"]
        ]
        graph["source"]["fills"] = [
            {
                "points": [[round(float(x), 2), round(float(y), 2)] for x, y in s["points"]],
                "filled": True,
            }
            for s in orig_figure["fills"]
        ]

    if scale_meta is not None:
        graph["scale_normalization"] = scale_meta
    return result


def _shorted_components(graph):
    """Count components whose distinct functional pins are collapsed onto one net."""
    shorted = 0
    for comp in graph.get("components", ()):
        if comp.get("inferred"):
            continue
        kind = comp.get("kind")
        pins = {p["name"]: p.get("net") for p in comp.get("pins", ())}
        if kind in ("R", "C", "L", "D", "V", "I"):
            if pins.get("a") is not None and pins.get("a") == pins.get("b"):
                shorted += 1
        elif kind == "Q":
            if len({pins.get("c"), pins.get("b"), pins.get("e")}) <= 1:
                shorted += 1
        elif kind == "M":
            if len({pins.get("d"), pins.get("g"), pins.get("s")}) <= 1:
                shorted += 1
        elif kind == "E":
            if pins.get("plus") == pins.get("minus") or pins.get("out") in (None, "0"):
                shorted += 1
    return shorted


def _graph_topology_signature(graph):
    """Return a compact permutation-invariant signature for quick consensus check."""
    comps = graph.get("components", ())
    kind_counts = tuple(sorted(Counter(c.get("kind") for c in comps).items()))
    model_counts = tuple(
        sorted(Counter((c.get("kind"), c.get("model") or "") for c in comps).items())
    )
    # Degree multiset of nets (number of component pins per net, separating ground "0").
    net_degs = Counter()
    gnd_deg = 0
    for c in comps:
        for p in c.get("pins", ()):
            net = p.get("net")
            if net == "0":
                gnd_deg += 1
            else:
                net_degs[net] += 1
    deg_profile = tuple(sorted(net_degs.values()))
    return (kind_counts, model_counts, gnd_deg, deg_profile)


def score_traced_graph(result, info, figure):
    """Score electrical and geometric consistency of a candidate normalized trace."""
    if result is None:
        return {"score": -1000.0, "clean": False, "shorted": 0, "open_pins": 0, "conflicts": 0}
    graph = result["graph"]
    comps = graph.get("components", ())
    drawn_comps = [c for c in comps if not c.get("inferred")]
    shorted = _shorted_components(graph)

    net_counts = Counter()
    total_pins = 0
    for c in comps:
        for p in c.get("pins", ()):
            total_pins += 1
            net_counts[p.get("net")] += 1

    connected_pins = 0
    open_pins = 0
    for c in drawn_comps:
        for p in c.get("pins", ()):
            net = p.get("net")
            if net == "0" or net_counts[net] >= 2:
                connected_pins += 1
            else:
                open_pins += 1

    conflicts = sum(
        1 for u in graph.get("unknowns", ()) if u.get("kind") == "ambiguous_pin_junction"
    )
    # An inferred drive source when a drawn signal voltage source ALREADY exists
    # indicates a broken input wire (open op-amp pin) that split the source away.
    has_drawn_v = any(
        c.get("kind") == "V" and not c.get("inferred") and c.get("subtype") != "supply"
        for c in comps
    )
    has_inferred_drive = any(
        u.get("kind") == "inferred_drive" for u in graph.get("unknowns", ())
    )
    duplicate_ids = len(comps) - len({c.get("id") for c in comps})
    broken_drive = 1 if (has_drawn_v and has_inferred_drive) else 0
    conn_ratio = connected_pins / max(total_pins, 1)

    # Stroke coverage: fraction of drawable strokes accounted for by components + wires.
    total_strokes = max(len(figure.get("drawable", ())), 1)
    explained = set()
    for c in drawn_comps:
        for ev in c.get("evidence", ()):
            if isinstance(ev, dict) and isinstance(ev.get("stroke"), int):
                explained.add(ev["stroke"])
    for w in graph.get("wires", ()):
        for ev in w.get("evidence", ()):
            if isinstance(ev, dict) and isinstance(ev.get("stroke"), int) and ev["stroke"] >= 0:
                explained.add(ev["stroke"])
    for j in graph.get("junctions", ()):
        for ev in j.get("evidence", ()):
            if isinstance(ev, dict):
                for sid in ev.get("strokes", ()):
                    if isinstance(sid, int) and sid >= 0:
                        explained.add(sid)
    coverage = min(1.0, len(explained) / total_strokes)

    score = 0.0
    for c in drawn_comps:
        score += 4.5 if c.get("kind") in ("M", "Q", "E", "D", "V", "I") else 2.5
    score += 10.0 * conn_ratio
    score += 6.0 * coverage
    score -= 60.0 * shorted
    score -= 15.0 * broken_drive
    score -= 15.0 * duplicate_ids
    score -= 10.0 * conflicts
    score -= 2.5 * open_pins

    clean = (
        shorted == 0
        and broken_drive == 0
        and duplicate_ids == 0
        and conflicts == 0
        and len(drawn_comps) >= 2
        and conn_ratio >= 0.72
    )
    return {
        "score": round(score, 3),
        "clean": clean,
        "shorted": shorted,
        "open_pins": open_pins,
        "conflicts": conflicts,
        "conn_ratio": round(conn_ratio, 4),
        "coverage": round(coverage, 4),
    }


def trace_figure_normalized(
    figure,
    page,
    fig_index,
    page_size,
    *,
    trace_fn,
    local_tables=None,
):
    """Run ``trace_fn`` in per-figure normalized coordinates with adaptive verification."""
    scale_info = figure.get("scale_info") or vector_scale.estimate_figure_scale(
        figure["drawable"],
        figure["fills"],
        figure.get("labels", ()),
        figure["bbox"],
    )
    aniso = float(scale_info.get("anisotropy", 1.0))
    is_aniso = bool(scale_info.get("anisotropic"))
    ax = math.sqrt(aniso) if is_aniso else 1.0
    ay = (1.0 / ax) if is_aniso else 1.0

    def _run_scale(s_val):
        sx, sy = s_val * ax, s_val * ay
        norm_fig, transform = normalize_figure(figure, sx, sy)
        norm_page_size = (float(page_size[0]) / sx, float(page_size[1]) / sy)
        res, info = trace_fn(
            norm_fig,
            page,
            fig_index,
            norm_page_size,
            local_tables=local_tables,
        )
        metrics = score_traced_graph(res, info, norm_fig)
        return {
            "scale": s_val,
            "transform": transform,
            "result": res,
            "info": info,
            "metrics": metrics,
        }

    primary_scale = float(scale_info["scale"])
    primary = _run_scale(primary_scale)
    evaluated = [primary]

    # Fast path: high/moderate-confidence scale estimate with electrically clean
    # graph executes in 1 pass (zero brute-force overhead).
    need_fallback = (
        not primary["metrics"]["clean"]
        or float(scale_info.get("confidence", 0.0)) < 0.62
    )
    # Never trigger brute-force fallback on empty/negative non-circuit probes that
    # produced zero symbols at primary scale AND had zero symbol cues!
    has_symbol_evidence = any(
        c["kind"] not in ("text_height", "segment_q25")
        for c in scale_info.get("cues", ())
    )
    if primary["result"] is None and not has_symbol_evidence:
        need_fallback = False

    if need_fallback:
        for alt_s in scale_info.get("hypotheses", ())[1:3]:
            evaluated.append(_run_scale(float(alt_s)))

    valid = [ev for ev in evaluated if ev["result"] is not None]
    if not valid:
        return None, primary["info"]

    # Prefer highest consistency score; on exact ties prefer the primary estimate.
    valid.sort(key=lambda ev: (-ev["metrics"]["score"], abs(math.log(ev["scale"] / primary_scale))))
    winner = valid[0]

    consensus = "single_pass" if len(evaluated) == 1 else "resolved"
    alternatives = []
    if len(valid) >= 2:
        runner_up = valid[1]
        sig_win = _graph_topology_signature(winner["result"]["graph"])
        sig_alt = _graph_topology_signature(runner_up["result"]["graph"])
        if sig_win == sig_alt:
            consensus = "agreed"
        else:
            score_gap = winner["metrics"]["score"] - runner_up["metrics"]["score"]
            alternatives.append(
                {
                    "scale": round(runner_up["scale"], 4),
                    "score": runner_up["metrics"]["score"],
                    "components": len(runner_up["result"]["graph"].get("components", ())),
                    "nets": len(runner_up["result"]["graph"].get("nets", ())),
                }
            )
            if score_gap <= 3.0:
                consensus = "ambiguous"
                graph = winner["result"]["graph"]
                graph["confidence"] = min(float(graph.get("confidence", 0.6)), 0.58)
                msg = (
                    f"Scale normalization had competing topology interpretations "
                    f"(primary scale {winner['scale']:.2f} vs alternative {runner_up['scale']:.2f}); "
                    "verify component recognition and connections in review."
                )
                graph.setdefault("unknowns", []).append(
                    {"kind": "scale_ambiguity", "message": msg}
                )
                winner["result"].setdefault("uncertainties", []).append(msg)

    scale_meta = {
        "scale": round(winner["scale"], 4),
        "sx": round(winner["transform"]["sx"], 4),
        "sy": round(winner["transform"]["sy"], 4),
        "anisotropy": round(aniso, 4),
        "anisotropic": is_aniso,
        "confidence": float(scale_info.get("confidence", 0.0)),
        "method": scale_info.get("method", "unknown"),
        "hypotheses_tested": len(evaluated),
        "consensus": consensus,
        "cues": scale_info.get("cues", ()),
        "alternatives": alternatives,
    }
    denormalize_result(
        winner["result"],
        winner["transform"],
        figure,
        page_size,
        scale_meta=scale_meta,
    )
    return winner["result"], winner["info"]

"""Reversible affine normalization (orientation, shear, scale) and adaptive verification.

Wraps the core vector tracer so every figure is analyzed inside a canonical
axis-aligned 1.0x coordinate space determined by :mod:`lab.vector_orientation`
and :mod:`lab.vector_scale` via :class:`lab.vector_transform.AffineFrame`, then
mapped back to exact original PDF coordinates (for overlays, SVG views, and
review evidence).

Efficiency & confidence discipline:
- High-confidence primary orientation & scale estimates with electrically clean
  graphs execute in a SINGLE pass (zero brute-force overhead).
- Only when primary orientation/scale confidence is low or structural red flags
  appear (abstention, shorted pins, unresolved junction conflicts, or low
  connectivity) are at most 2 alternative hypotheses evaluated and scored for
  electrical/geometric consistency.
- If competing hypotheses yield conflicting topologies with close scores, graph
  confidence is lowered (<= 0.58) and an explicit review unknown is recorded so
  ambiguous extractions are never reported as confident.
"""

from __future__ import annotations

import math
from collections import Counter

from . import vector_orientation, vector_scale, vector_transform


def normalize_figure(figure, sx, sy=None, *, theta_deg=0.0, shear_deg=0.0):
    """Return a normalized shallow copy of ``figure`` and its reversible transform dict."""
    frame = vector_transform.AffineFrame.for_figure(
        figure,
        theta_deg=theta_deg,
        shear_deg=shear_deg,
        sx=sx,
        sy=sy,
    )
    norm, norm_page = frame.transform_figure(figure)
    transform = {
        "sx": frame.sx,
        "sy": frame.sy,
        "s_geom": frame.s_geom,
        "theta_deg": frame.theta_deg,
        "shear_deg": frame.shear_deg,
        "frame": frame,
        "norm_page_size": norm_page,
    }
    return norm, transform


def denormalize_result(result, transform, orig_figure, page_size, *, scale_meta=None):
    """Map every spatial coordinate in a traced result back to original PDF space."""
    frame = transform.get("frame")
    if frame is None:
        frame = vector_transform.AffineFrame.for_figure(
            orig_figure,
            theta_deg=float(transform.get("theta_deg", 0.0)),
            shear_deg=float(transform.get("shear_deg", 0.0)),
            sx=float(transform["sx"]),
            sy=float(transform["sy"]),
        )
    graph = result["graph"]

    if isinstance(graph.get("source"), dict):
        graph["source"]["width"] = round(float(page_size[0]), 2)
        graph["source"]["height"] = round(float(page_size[1]), 2)
    graph["figure"]["bbox"] = [round(float(v), 2) for v in orig_figure["bbox"]]

    for comp in graph.get("components", ()):
        if comp.get("bbox") and len(comp["bbox"]) == 4:
            comp["bbox"] = frame.inv_bbox_rounded(comp["bbox"])
        if comp.get("orientation") is not None and (
            not frame.is_axis_aligned or abs(frame.sx - frame.sy) > 1e-4
        ):
            comp["orientation"] = frame.inv_orientation_deg(comp["orientation"])
        for pin in comp.get("pins", ()):
            if pin.get("point") is not None:
                pin["point"] = frame.inv_pt_rounded(pin["point"])
        for ev in comp.get("evidence", ()):
            if isinstance(ev, dict) and isinstance(ev.get("point"), (list, tuple)) and len(ev["point"]) == 2:
                ev["point"] = frame.inv_pt_rounded(ev["point"])

    for wire in graph.get("wires", ()):
        wire["points"] = [frame.inv_pt_rounded(p) for p in wire.get("points", ())]
        for ev in wire.get("evidence", ()):
            if isinstance(ev, dict) and isinstance(ev.get("gap"), (int, float)):
                ev["gap"] = frame.inv_scalar(ev["gap"])

    for junc in graph.get("junctions", ()):
        if junc.get("point") is not None:
            junc["point"] = frame.inv_pt_rounded(junc["point"])
        for ev in junc.get("evidence", ()):
            if isinstance(ev, dict):
                if isinstance(ev.get("radius"), (int, float)):
                    ev["radius"] = frame.inv_scalar(ev["radius"])
                if isinstance(ev.get("overshoot"), (int, float)):
                    ev["overshoot"] = frame.inv_scalar(ev["overshoot"])

    # Restore exact original PDF label bboxes when available (zero rotated-AABB inflation).
    orig_labels = orig_figure.get("labels") or ()
    orig_by_id = {lb.get("id"): lb.get("bbox") for lb in orig_labels if lb.get("id") is not None}
    orig_by_text: dict[str, list[tuple[float, float, tuple]]] = {}
    for lb in orig_labels:
        ob = lb.get("bbox")
        if ob and len(ob) == 4:
            txt = str(lb.get("text") or "").strip()
            oc = ((float(ob[0]) + float(ob[2])) / 2.0, (float(ob[1]) + float(ob[3])) / 2.0)
            orig_by_text.setdefault(txt, []).append((oc[0], oc[1], tuple(float(v) for v in ob)))

    for label in graph.get("labels", ()):
        lid = label.get("id")
        if lid is not None and lid in orig_by_id and orig_by_id[lid]:
            label["bbox"] = [round(float(v), 2) for v in orig_by_id[lid]]
        elif label.get("bbox") and len(label["bbox"]) == 4:
            inv_b = frame.inv_bbox_rounded(label["bbox"])
            txt = str(label.get("text") or "").strip()
            candidates = orig_by_text.get(txt)
            if candidates and not frame.is_axis_aligned:
                icx = (inv_b[0] + inv_b[2]) / 2.0
                icy = (inv_b[1] + inv_b[3]) / 2.0
                best_ob = min(candidates, key=lambda item: math.hypot(item[0] - icx, item[1] - icy))
                if math.hypot(best_ob[0] - icx, best_ob[1] - icy) <= max(6.0, 2.5 * frame.linear_scale):
                    label["bbox"] = [round(v, 2) for v in best_ob[2]]
                    continue
            label["bbox"] = inv_b

    for port in graph.get("ports", ()):
        if port.get("point") is not None:
            port["point"] = frame.inv_pt_rounded(port["point"])

    for unk in graph.get("unknowns", ()):
        if unk.get("points"):
            unk["points"] = [frame.inv_pt_rounded(p) for p in unk["points"]]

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
    """Run ``trace_fn`` in per-figure orientation- & scale-normalized coordinates."""
    ori_info = figure.get("orientation_info")
    if ori_info is None:
        ori_info = vector_orientation.estimate_figure_orientation(
            figure["drawable"],
            figure["fills"],
            figure.get("labels", ()),
            figure["bbox"],
        )

    primary_theta = float(ori_info.get("theta_deg", 0.0))
    primary_shear = float(ori_info.get("shear_deg", 0.0))
    ori_conf = float(ori_info.get("confidence", 0.85))

    primary_scale_info = figure.get("scale_info")
    if primary_scale_info is None:
        primary_scale_info, ori_info = vector_scale.estimate_figure_scale_oriented(
            figure["drawable"],
            figure["fills"],
            figure.get("labels", ()),
            figure["bbox"],
            orientation_info=ori_info,
        )

    def _run_candidate(theta_val, shear_val, s_val, scale_info_for_ori):
        aniso = float(scale_info_for_ori.get("anisotropy", 1.0))
        is_aniso = bool(scale_info_for_ori.get("anisotropic"))
        ax = math.sqrt(aniso) if is_aniso else 1.0
        ay = (1.0 / ax) if is_aniso else 1.0
        sx, sy = s_val * ax, s_val * ay
        norm_fig, transform = normalize_figure(
            figure, sx, sy, theta_deg=theta_val, shear_deg=shear_val
        )
        if transform["frame"].is_axis_aligned:
            norm_page_size = (float(page_size[0]) / sx, float(page_size[1]) / sy)
        else:
            norm_page_size = transform["norm_page_size"]
        res, info = trace_fn(
            norm_fig,
            page,
            fig_index,
            norm_page_size,
            local_tables=local_tables,
        )
        metrics = score_traced_graph(res, info, norm_fig)
        return {
            "theta_deg": float(theta_val),
            "shear_deg": float(shear_val),
            "scale": float(s_val),
            "scale_info": scale_info_for_ori,
            "transform": transform,
            "result": res,
            "info": info,
            "metrics": metrics,
        }

    primary_scale = float(primary_scale_info["scale"])
    primary = _run_candidate(primary_theta, primary_shear, primary_scale, primary_scale_info)
    evaluated = [primary]

    # Fast single-pass path: high/moderate orientation & scale confidence with clean graph.
    need_ori_fallback = (
        not primary["metrics"]["clean"]
        or ori_conf < 0.62
    )
    need_scale_fallback = (
        not primary["metrics"]["clean"]
        or float(primary_scale_info.get("confidence", 0.0)) < 0.62
    )
    has_symbol_evidence = any(
        c["kind"] not in ("text_height", "segment_q25")
        for c in primary_scale_info.get("cues", ())
    )
    if primary["result"] is None and not has_symbol_evidence:
        need_ori_fallback = False
        need_scale_fallback = False

    # 1. Try at most 1 alternative orientation hypothesis (e.g. 45 deg bimodal or rigid vs shear).
    if need_ori_fallback:
        for alt_theta, alt_shear in ori_info.get("hypotheses", ())[1:2]:
            alt_ori_stub = {**ori_info, "theta_deg": alt_theta, "shear_deg": alt_shear}
            alt_scale_info, _ = vector_scale.estimate_figure_scale_oriented(
                figure["drawable"],
                figure["fills"],
                figure.get("labels", ()),
                figure["bbox"],
                orientation_info=alt_ori_stub,
            )
            evaluated.append(
                _run_candidate(alt_theta, alt_shear, float(alt_scale_info["scale"]), alt_scale_info)
            )

    # 2. Try at most 2 alternative scale hypotheses (keeping total evaluations bounded <= 3).
    if need_scale_fallback and len(evaluated) < 3:
        budget = 3 - len(evaluated)
        for alt_s in primary_scale_info.get("hypotheses", ())[1 : 1 + budget]:
            evaluated.append(
                _run_candidate(primary_theta, primary_shear, float(alt_s), primary_scale_info)
            )

    valid = [ev for ev in evaluated if ev["result"] is not None]
    if not valid:
        return None, primary["info"]

    # Prefer highest electrical/geometric consistency; on exact ties prefer primary hypothesis.
    valid.sort(
        key=lambda ev: (
            -ev["metrics"]["score"],
            abs(ev["theta_deg"] - primary_theta) + abs(ev["shear_deg"] - primary_shear),
            abs(math.log(max(ev["scale"], 1e-6) / max(primary_scale, 1e-6))),
        )
    )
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
                    "theta_deg": round(runner_up["theta_deg"], 4),
                    "shear_deg": round(runner_up["shear_deg"], 4),
                    "score": runner_up["metrics"]["score"],
                    "components": len(runner_up["result"]["graph"].get("components", ())),
                    "nets": len(runner_up["result"]["graph"].get("nets", ())),
                }
            )
            if score_gap <= 3.0:
                consensus = "ambiguous"
                graph = winner["result"]["graph"]
                graph["confidence"] = min(float(graph.get("confidence", 0.6)), 0.58)
                ori_differs = (
                    abs(winner["theta_deg"] - runner_up["theta_deg"]) > 1.0
                    or abs(winner["shear_deg"] - runner_up["shear_deg"]) > 1.0
                )
                unk_kind = "orientation_ambiguity" if ori_differs else "scale_ambiguity"
                msg = (
                    f"Coordinate normalization had competing topology interpretations "
                    f"(primary scale {winner['scale']:.2f}, theta {winner['theta_deg']:+.2f} deg vs "
                    f"alternative scale {runner_up['scale']:.2f}, theta {runner_up['theta_deg']:+.2f} deg); "
                    "verify component recognition and connections in review."
                )
                graph.setdefault("unknowns", []).append({"kind": unk_kind, "message": msg})
                winner["result"].setdefault("uncertainties", []).append(msg)

    win_scale_info = winner["scale_info"]
    frame = winner["transform"]["frame"]
    sample_pts = [pt for s in figure["drawable"][:40] for pt in (s.get("points") or ())[:4]]
    rt_err = frame.round_trip_error(sample_pts) if sample_pts else 0.0

    scale_meta = {
        "scale": round(winner["scale"], 4),
        "sx": round(winner["transform"]["sx"], 4),
        "sy": round(winner["transform"]["sy"], 4),
        "anisotropy": round(float(win_scale_info.get("anisotropy", 1.0)), 4),
        "anisotropic": bool(win_scale_info.get("anisotropic")),
        "theta_deg": round(winner["theta_deg"], 4),
        "shear_deg": round(winner["shear_deg"], 4),
        "orientation_confidence": round(ori_conf, 4),
        "orientation_method": ori_info.get("method", "unknown"),
        "round_trip_error_pt": round(rt_err, 9),
        "confidence": float(win_scale_info.get("confidence", 0.0)),
        "method": win_scale_info.get("method", "unknown"),
        "hypotheses_tested": len(evaluated),
        "consensus": consensus,
        "cues": win_scale_info.get("cues", ()),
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

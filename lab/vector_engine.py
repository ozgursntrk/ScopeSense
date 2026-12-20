"""General vector schematic extraction from PDF path geometry.

The engine works on page-space polylines from :mod:`lab.pdf_geometry`; it
recognises electrical primitives by geometry (orientation independent where
the drawing allows it), joins wires with explicit T/crossing junction rules,
and emits the shared circuit graph used by SVG and SPICE.  Unknown symbols or
polarity stay unresolved instead of guessing a netlist.
"""

import math
import re
from collections import Counter, defaultdict

from .circuit_graph import (
    add_component,
    add_junction,
    add_label,
    add_unknown,
    add_wire,
    assign_net_names,
    finalize_graph,
    graph_to_rows,
    new_graph,
    point_segment_distance,
    resolve_pin_nets,
)
from .pdf_geometry import extract as extract_geometry


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def _mul(a, k):
    return (a[0] * k, a[1] * k)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _length(v):
    return math.hypot(v[0], v[1])


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _unit(v):
    n = _length(v)
    return (v[0] / n, v[1] / n) if n > 1e-9 else (0.0, 0.0)


def _bbox_union(boxes):
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _bbox_diag(b):
    return math.hypot(b[2] - b[0], b[3] - b[1])


def _bbox_close(a, b, tol=0.8):
    return all(abs(a[i] - b[i]) <= tol for i in range(4))


def _bbox_gap(a, b):
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def _bbox_center(b):
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def _point_bbox_dist(p, b):
    dx = max(b[0] - p[0], 0.0, p[0] - b[2])
    dy = max(b[1] - p[1], 0.0, p[1] - b[3])
    return math.hypot(dx, dy)


def _point_in_triangle(p, a, b, c, *, margin=0.0):
    """True if p lies inside triangle abc with an inward margin in points."""

    def side(p1, p2):
        return _cross(_sub(p2, p1), _sub(p, p1))

    area = abs(_cross(_sub(b, a), _sub(c, a))) / 2
    if area <= 1e-9:
        return False
    s1, s2, s3 = side(a, b), side(b, c), side(c, a)
    if margin > 0:
        # Convert distance margin to signed area units using each edge length.
        for (p1, p2), s in (((a, b), s1), ((b, c), s2), ((c, a), s3)):
            edge_len = _dist(p1, p2)
            if abs(s) / max(edge_len, 1e-9) < margin:
                return False
    return (s1 >= -1e-9 and s2 >= -1e-9 and s3 >= -1e-9) or (
        s1 <= 1e-9 and s2 <= 1e-9 and s3 <= 1e-9
    )


# ---------------------------------------------------------------------------
# Geometry preparation


def prepare_geometry(geom):
    """Split source strokes into drawable symbol/wire strokes, fills, labels."""
    strokes = []
    for index, raw in enumerate(geom.get("strokes", [])):
        stroke = dict(raw)
        stroke["id"] = index
        stroke["points"] = tuple((float(p[0]), float(p[1])) for p in raw["points"])
        stroke["bbox"] = tuple(float(v) for v in raw["bbox"])
        strokes.append(stroke)
    labels = []
    for index, raw in enumerate(geom.get("labels", [])):
        label = dict(raw)
        label["id"] = index
        label["bbox"] = tuple(float(v) for v in raw["bbox"])
        labels.append(label)

    glyph_ids = set()
    fills = [s for s in strokes if s.get("filled") and not s.get("stroked")]
    label_boxes = [tuple(label["bbox"]) for label in labels]
    for stroke in strokes:
        if not stroke.get("stroked") or stroke["id"] in glyph_ids:
            continue
        box = stroke["bbox"]
        if _bbox_diag(box) > 36:
            continue
        for fill in fills:
            if fill["id"] in glyph_ids:
                continue
            if not _bbox_close(box, fill["bbox"], 0.8):
                continue
            center = _bbox_center(fill["bbox"])
            # Only drop a filled outline when it lies inside a real text run.
            # Schematic arrowheads, terminal circles and filled symbols can
            # also be drawn as identical fill+stroke pairs and must survive.
            if not any(
                lb[0] - 1.5 <= center[0] <= lb[2] + 1.5 and lb[1] - 1.5 <= center[1] <= lb[3] + 1.5
                for lb in label_boxes
            ):
                continue
            glyph_ids.add(stroke["id"])
            glyph_ids.add(fill["id"])
            break

    active = [
        s
        for s in strokes
        if s.get("stroked") and s["id"] not in glyph_ids and s.get("width", 1) >= 0
    ]
    fills = [s for s in fills if s["id"] not in glyph_ids]
    for stroke in strokes:
        stroke["is_glyph"] = stroke["id"] in glyph_ids
    return active, fills, labels, glyph_ids


def _straight_axis(a, b, tol=0.12):
    if abs(a[0] - b[0]) <= tol:
        return "v"
    if abs(a[1] - b[1]) <= tol:
        return "h"
    return None


def _polyline_segments(stroke, *, min_len=1.2):
    pts = stroke["points"]
    for a, b in zip(pts, pts[1:]):
        if _dist(a, b) >= min_len:
            yield a, b


def _all_axis_segments(active, min_len=1.2):
    result = []
    for stroke in active:
        for a, b in _polyline_segments(stroke, min_len=min_len):
            axis = _straight_axis(a, b)
            if axis:
                result.append((stroke["id"], axis, a, b))
    return result


# ---------------------------------------------------------------------------
# Primitive recognisers


def _find_grounds(active, fills):
    """Stacked parallel bars of decreasing width with a stem at the wide bar."""
    candidates = []
    for stroke in active:
        pts = stroke["points"]
        if len(pts) != 2 or stroke.get("closed"):
            continue
        a, b = pts
        axis = _straight_axis(a, b)
        if not axis:
            continue
        length = _dist(a, b)
        if not 2.0 <= length <= 42.0:
            continue
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        candidates.append(
            {"stroke": stroke["id"], "axis": axis, "a": a, "b": b, "len": length, "mid": mid}
        )
    used_ids = set()
    grounds = []
    # Widest bar first so the stem bar claims its smaller companions.
    for bar in sorted(candidates, key=lambda c: -c["len"]):
        if bar["stroke"] in used_ids:
            continue
        axis = bar["axis"]
        perp_idx = 1 if axis == "h" else 0
        along_idx = 0 if axis == "h" else 1
        stack = None
        for side in (-1, 1):
            # Companions must shrink away from the widest bar on one side.
            # Ignore unrelated parallel strokes (e.g. a capacitor plate in the
            # same column) by filtering on gap and monotone shrinking lengths.
            accepted = []
            signed = []
            for other in candidates:
                if other is bar or other["stroke"] in used_ids or other["axis"] != axis:
                    continue
                if other["len"] >= bar["len"] * 0.94:
                    continue
                offset = other["mid"][perp_idx] - bar["mid"][perp_idx]
                if offset * side <= 0.8:
                    continue
                gap = abs(offset)
                if gap > max(0.55 * bar["len"], 5.5):
                    continue
                along = abs(other["mid"][along_idx] - bar["mid"][along_idx])
                if along > max(1.2, 0.12 * bar["len"]):
                    continue
                signed.append((gap, other))
            signed.sort(key=lambda item: item[0])
            last_len = bar["len"]
            last_gap = 0.0
            for gap, other in signed:
                if gap <= last_gap + 0.4:
                    continue
                if other["len"] > last_len * 0.9 or other["len"] < last_len * 0.2:
                    continue
                accepted.append(other)
                last_len = other["len"]
                last_gap = gap
            if len(accepted) >= 2:
                stack = (side, accepted)
                break
        if stack is None:
            continue
        sign, accepted = stack
        # Need a lead/stem ending at the wide bar midpoint, on its outer side.
        stem = None
        best_stem = 0.0
        for other in active:
            if other["id"] in used_ids or other["id"] == bar["stroke"]:
                continue
            pts = other["points"]
            if other.get("closed") or len(pts) > 4:
                continue
            for a, b in _polyline_segments(other):
                for end, far in ((a, b), (b, a)):
                    if _dist(end, bar["mid"]) > 0.9:
                        continue
                    # The far end must point away from the smaller bars.
                    delta = far[perp_idx] - end[perp_idx]
                    reach = abs(far[perp_idx] - bar["mid"][perp_idx])
                    if delta * sign < -0.4 and reach > 0.8 and reach > best_stem:
                        stem = (other["id"], end, far)
                        best_stem = reach
        if not stem:
            continue
        used_ids.add(bar["stroke"])
        for other in accepted:
            used_ids.add(other["stroke"])
        grounds.append(
            {
                "stroke": bar["stroke"],
                "bars": [bar["stroke"], *[o["stroke"] for o in accepted]],
                "pin": bar["mid"],
                "stem": stem,
                "bbox": _bbox_union([(
                    min(bar["a"][0], bar["b"][0]), min(bar["a"][1], bar["b"][1]),
                    max(bar["a"][0], bar["b"][0]), max(bar["a"][1], bar["b"][1]),
                )] + [
                    (min(o["a"][0], o["b"][0]), min(o["a"][1], o["b"][1]),
                     max(o["a"][0], o["b"][0]), max(o["a"][1], o["b"][1]))
                    for o in accepted
                ]),
                "confidence": 0.92,
            }
        )
    # Open triangle ground: wire ends at the base midpoint and the triangle
    # points away from the connection.
    for stroke in active:
        if stroke["id"] in used_ids or not stroke.get("closed"):
            continue
        pts = []
        for x, y in stroke["points"]:
            p = (float(x), float(y))
            if not pts or _dist(pts[-1], p) > 0.25:
                pts.append(p)
        if len(pts) >= 2 and _dist(pts[0], pts[-1]) <= 0.25:
            pts.pop()
        if len(pts) != 3:
            continue
        a, b, c = pts
        sides = [(_dist(a, b), (a, b), c), (_dist(a, c), (a, c), b), (_dist(b, c), (b, c), a)]
        base_len, (ba, bb), apex = max(sides, key=lambda row: row[0])
        if not 5.0 <= base_len <= 26.0:
            continue
        base_mid = _mul(_add(ba, bb), 0.5)
        height = point_segment_distance(apex, ba, bb)
        if not 2.0 <= height <= 15.0:
            continue
        away = _sub(apex, base_mid)
        axis = _unit(away)
        apex_tol = max(1.4, 0.08 * base_len)
        # A diode has a cathode bar across its apex and a terminal lead at the
        # apex; an op-amp has an output lead at the apex and two base inputs.
        # Those triangles must stay for the diode/op-amp recognizers instead
        # of being consumed as open-triangle ground symbols.
        cathode_bar = False
        apex_contact = False
        base_side_contact = False
        for other in active:
            if (
                other["id"] in used_ids
                or other["id"] == stroke["id"]
                or other.get("closed")
            ):
                continue
            for a_s, b_s in _polyline_segments(other):
                if (
                    point_segment_distance(apex, a_s, b_s) <= apex_tol
                    or _dist(a_s, apex) <= apex_tol
                    or _dist(b_s, apex) <= apex_tol
                ):
                    apex_contact = True
                # A perpendicular bar centred on the apex identifies a diode.
                if len(other["points"]) == 2 and not other.get("curved"):
                    length = _dist(a_s, b_s)
                    midpoint = _mul(_add(a_s, b_s), 0.5)
                    if (
                        0.55 * base_len <= length <= 1.7 * base_len
                        and _dist(midpoint, apex) <= max(1.4, 0.10 * base_len)
                        and abs(_dot(_unit(_sub(b_s, a_s)), axis)) <= 0.35
                    ):
                        cathode_bar = True
                # Op-amp inputs attach away from the base midpoint.
                for point in (a_s, b_s):
                    if (
                        point_segment_distance(point, ba, bb) <= 0.5
                        and _dist(point, base_mid) > max(1.3, 0.12 * base_len)
                    ):
                        base_side_contact = True
        if cathode_bar or apex_contact or base_side_contact:
            continue
        stem = None
        for other in active:
            if other["id"] in used_ids or other["id"] == stroke["id"] or other.get("closed"):
                continue
            opts = other["points"]
            for p, q in zip(opts, opts[1:]):
                for end, far in ((p, q), (q, p)):
                    if _dist(end, base_mid) > 1.2:
                        continue
                    if _dot(_sub(far, end), away) < -0.5:
                        stem = (other["id"], end, far)
                        break
                if stem:
                    break
            if stem:
                break
        if stem is None:
            continue
        used_ids.add(stroke["id"])
        grounds.append(
            {
                "stroke": stroke["id"],
                "bars": [stroke["id"]],
                "pin": base_mid,
                "stem": stem,
                "bbox": stroke["bbox"],
                "confidence": 0.86,
            }
        )
    return grounds, used_ids


def _find_capacitors(active, used):
    bars = []
    for stroke in active:
        if stroke["id"] in used:
            continue
        pts = stroke["points"]
        if len(pts) != 2 or stroke.get("closed"):
            continue
        a, b = pts
        length = _dist(a, b)
        if not 3.0 <= length <= 90.0:
            continue
        axis = _straight_axis(a, b)
        if not axis:
            continue
        bars.append(
            {
                "stroke": stroke["id"],
                "a": a,
                "b": b,
                "len": length,
                "mid": ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2),
                "dir": _unit(_sub(b, a)),
                "axis": axis,
            }
        )
    # Lead segments from every remaining straight stroke/polyline edge.
    leads = []
    for stroke in active:
        if stroke["id"] in used:
            continue
        pts = stroke["points"]
        if stroke.get("closed") or len(pts) > 8:
            continue
        for a, b in _polyline_segments(stroke):
            if _dist(a, b) < 1.0:
                continue
            leads.append((stroke["id"], a, b))

    def has_lead(bar, normal):
        for stroke_id, a, b in leads:
            if stroke_id == bar["stroke"]:
                continue
            for end, far in ((a, b), (b, a)):
                if _dist(end, bar["mid"]) > 0.9:
                    continue
                direction = _sub(far, end)
                length = _length(direction)
                if length < 0.8:
                    continue
                # Lead must leave perpendicular to the plate and outward.
                if abs(_dot(_unit(direction), bar["dir"])) > 0.35:
                    continue
                if _dot(_unit(direction), normal) > 0.35:
                    return (stroke_id, end, far)
        return None

    pairs = []
    for i in range(len(bars)):
        p = bars[i]
        for j in range(i + 1, len(bars)):
            q = bars[j]
            if p["stroke"] == q["stroke"]:
                continue
            if abs(p["len"] - q["len"]) > 0.22 * max(p["len"], q["len"]):
                continue
            if abs(_cross(p["dir"], q["dir"])) > 0.14:
                continue
            delta = _sub(q["mid"], p["mid"])
            normal = _unit(delta)
            gap = _length(delta)
            if not 0.4 <= gap <= 0.85 * max(p["len"], q["len"]):
                continue
            along = abs(_dot(delta, p["dir"]))
            if along > max(0.9, 0.16 * max(p["len"], q["len"])):
                continue
            lead_p = has_lead(p, _mul(normal, -1)) if gap > 0 else None
            lead_q = has_lead(q, normal)
            if not lead_p or not lead_q:
                continue
            # A third parallel bar close by is a ground/transistor pattern, not C.
            third = any(
                r is not p
                and r is not q
                and abs(_cross(p["dir"], r["dir"])) < 0.15
                and abs(_dot(_sub(r["mid"], p["mid"]), p["dir"])) <= max(1.0, 0.2 * p["len"])
                and 0.35 <= _length(_sub(r["mid"], p["mid"])) <= 1.2 * max(p["len"], q["len"])
                for r in bars
            )
            if third:
                continue
            pairs.append((gap, p, q))
    used_ids = set()
    capacitors = []
    for gap, p, q in sorted(pairs, key=lambda item: item[0]):
        if p["stroke"] in used_ids or q["stroke"] in used_ids:
            continue
        used_ids.update((p["stroke"], q["stroke"]))
        bbox = _bbox_union([
            (min(p["a"][0], p["b"][0]), min(p["a"][1], p["b"][1]),
             max(p["a"][0], p["b"][0]), max(p["a"][1], p["b"][1])),
            (min(q["a"][0], q["b"][0]), min(q["a"][1], q["b"][1]),
             max(q["a"][0], q["b"][0]), max(q["a"][1], q["b"][1])),
        ])
        orientation = math.degrees(math.atan2(q["mid"][1] - p["mid"][1], q["mid"][0] - p["mid"][0]))
        capacitors.append(
            {
                "kind": "C",
                "pins": [
                    {"name": "a", "point": p["mid"]},
                    {"name": "b", "point": q["mid"]},
                ],
                "bbox": bbox,
                "orientation": orientation,
                "strokes": [p["stroke"], q["stroke"]],
                "confidence": 0.86,
            }
        )
    return capacitors, used_ids


def zigzag_geometry(points):
    """Return (angle, length) if polyline is a rotation-invariant zigzag."""
    body = _zigzag_core(points)
    if body is None:
        return None
    return body["angle"], body["length"]


def _zigzag_core(points):
    """Recognise one zigzag body inside a polyline, allowing straight leads."""
    pts = [tuple(p) for p in points]
    if len(pts) < 6 or len(pts) > 24:
        return None
    p0, p1 = pts[0], pts[-1]
    length = _dist(p0, p1)
    if length < 5.0:
        return None
    u = _unit(_sub(p1, p0))
    ts, ds = [], []
    for point in pts:
        v = _sub(point, p0)
        ts.append(_dot(v, u))
        ds.append(_cross(u, v))
    tol_axis = max(0.55, 0.018 * length)
    if abs(ds[0]) > tol_axis or abs(ds[-1]) > tol_axis:
        return None
    # Projected positions must advance along the axis, not double back.
    if any(b <= a + 0.05 for a, b in zip(ts, ts[1:])):
        return None
    threshold = max(0.45, 0.022 * length)
    signs = [0 if abs(d) <= threshold else (1 if d > 0 else -1) for d in ds]
    bend_indices = [i for i, s in enumerate(signs) if s]
    if len(bend_indices) < 4:
        return None
    # First and last points are on the baseline, and every interior bend
    # alternates sides.  A straight lead before/after the zigzag may remain.
    if bend_indices[0] == 0 or bend_indices[-1] == len(pts) - 1:
        return None
    bends = [signs[i] for i in bend_indices]
    if any(a == b for a, b in zip(bends, bends[1:])):
        return None
    amps = [abs(ds[i]) for i in bend_indices]
    max_amp = max(amps)
    if max_amp > 0.55 * length or max_amp < max(1.0, 0.035 * length):
        return None
    if min(amps) < 0.6 * max_amp:
        return None
    # All baseline points before the first bend are lead; body endpoints are
    # the baseline points immediately surrounding the bends.
    start = max(i for i in range(0, bend_indices[0] + 1) if signs[i] == 0)
    end = min(i for i in range(bend_indices[-1], len(pts)) if signs[i] == 0)
    body = pts[start:end + 1]
    if len(body) < 6 or len(set(body)) < len(body) - 1:
        return None
    if _dist(body[0], body[-1]) < 5.0:
        return None
    angle = math.degrees(math.atan2(body[-1][1] - body[0][1], body[-1][0] - body[0][0]))
    return {
        "angle": angle,
        "length": _dist(body[0], body[-1]),
        "points": body,
        "start": start,
        "end": end,
    }


def find_zigzag_body(points):
    """Locate the best zigzag sub-polyline within one stroke."""
    pts = [tuple(p) for p in points]
    if len(pts) < 6:
        return None
    best = None
    best_key = None
    max_slice = min(len(pts), 22)
    for i in range(len(pts)):
        for j in range(i + 5, min(len(pts), i + max_slice)):
            body = _zigzag_core(pts[i:j + 1])
            if not body:
                continue
            key = (len(body["points"]), body["length"])
            if best_key is None or key > best_key:
                best_key = key
                best = {
                    **body,
                    "start": i + body["start"],
                    "end": i + body["end"],
                }
    return best


def _rect_corners(stroke):
    pts = [tuple(p) for p in stroke["points"]]
    if len(pts) == 5 and _dist(pts[0], pts[-1]) <= 0.2:
        pts = pts[:4]
    elif len(pts) == 4 and stroke.get("closed"):
        pass
    else:
        return None
    # Collapse duplicate consecutive corners.
    unique = []
    for p in pts:
        if not unique or _dist(unique[-1], p) > 0.2:
            unique.append(p)
    if len(unique) == 5 and _dist(unique[0], unique[-1]) <= 0.2:
        unique.pop()
    if len(unique) != 4:
        return None
    # Rotated rectangles are allowed when edges are perpendicular and parallel.
    edges = [_sub(unique[(i + 1) % 4], unique[i]) for i in range(4)]
    if any(_length(e) < 2.0 for e in edges):
        return None
    for i in range(4):
        if abs(_dot(_unit(edges[i]), _unit(edges[(i + 1) % 4]))) > 0.12:
            return None
    # Identify the two opposite short sides without depending on how the
    # rectangle path was wound or which corner it started from.  The terminal
    # axis always points from mid_a towards mid_b so leads can be checked
    # outward from -axis at mid_a and +axis at mid_b for every path order.
    lengths = [_length(edge) for edge in edges]
    if lengths[0] <= lengths[1]:
        short_indices = (0, 2)
        mid_a = _mul(_add(unique[0], unique[1]), 0.5)
        mid_b = _mul(_add(unique[2], unique[3]), 0.5)
    else:
        short_indices = (1, 3)
        mid_a = _mul(_add(unique[1], unique[2]), 0.5)
        mid_b = _mul(_add(unique[3], unique[0]), 0.5)
    long_vec = _sub(mid_b, mid_a)
    long_len = _length(long_vec)
    short_len = sum(lengths[index] for index in short_indices) / 2.0
    if short_len < 2.5 or short_len > 42 or long_len > 110:
        return None
    if not 1.7 <= long_len / short_len <= 7.0:
        return None
    axis = _unit(long_vec)
    return {
        "corners": unique,
        "mid_a": mid_a,
        "mid_b": mid_b,
        "axis": axis,
        "long": long_len,
        "short": short_len,
    }


def _find_resistors(active, used):
    used_ids = set()
    resistors = []
    leftovers = []

    def _lead_at(point, outward):
        for stroke in active:
            if stroke["id"] in used or stroke["id"] in used_ids:
                continue
            pts = stroke["points"]
            if stroke.get("closed") or len(pts) > 8:
                continue
            for a, b in _polyline_segments(stroke):
                for end, far in ((a, b), (b, a)):
                    if _dist(end, point) > 1.0:
                        continue
                    direction = _sub(far, end)
                    length = _length(direction)
                    if length < 0.8:
                        continue
                    if _dot(_unit(direction), outward) > 0.35:
                        return True
        return False

    for stroke in active:
        if stroke["id"] in used or stroke["id"] in used_ids:
            continue
        pts = stroke["points"]
        if not stroke.get("closed"):
            body = find_zigzag_body(pts)
            if body:
                p0, p1 = body["points"][0], body["points"][-1]
                bbox = _bbox_union([
                    (min(p[0] for p in body["points"]), min(p[1] for p in body["points"]),
                     max(p[0] for p in body["points"]), max(p[1] for p in body["points"])),
                ])
                used_ids.add(stroke["id"])
                resistors.append({
                    "kind": "R",
                    "pins": [{"name": "a", "point": p0}, {"name": "b", "point": p1}],
                    "bbox": bbox,
                    "orientation": body["angle"],
                    "strokes": [stroke["id"]],
                    "subtype": "zigzag",
                    "confidence": 0.9,
                })
                start, end = int(body["start"]), int(body["end"])
                for piece in (pts[:start + 1], pts[end:]):
                    if len(piece) >= 2 and _polyline_length(piece) > 0.4:
                        leftovers.append(list(piece))
                continue
        if stroke.get("closed") or len(pts) in (4, 5):
            rect = _rect_corners(stroke)
            if rect:
                axis = rect["axis"]
                if _lead_at(rect["mid_a"], _mul(axis, -1)) and _lead_at(rect["mid_b"], axis):
                    used_ids.add(stroke["id"])
                    xs = [p[0] for p in rect["corners"]]
                    ys = [p[1] for p in rect["corners"]]
                    resistors.append({
                        "kind": "R",
                        "pins": [
                            {"name": "a", "point": rect["mid_a"]},
                            {"name": "b", "point": rect["mid_b"]},
                        ],
                        "bbox": (min(xs), min(ys), max(xs), max(ys)),
                        "orientation": math.degrees(math.atan2(axis[1], axis[0])),
                        "strokes": [stroke["id"]],
                        "subtype": "box",
                        "confidence": 0.84,
                    })
    chain_resistors, chain_used = _find_zigzag_chains(active, used, used_ids)
    resistors.extend(chain_resistors)
    used_ids.update(chain_used)
    return resistors, used_ids, leftovers


def _find_zigzag_chains(active, used, used_ids):
    """Detect a zigzag drawn as separate diagonal line segments."""
    candidates = []
    for stroke in active:
        if stroke["id"] in used or stroke["id"] in used_ids:
            continue
        if stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke["points"]
        if len(pts) != 2:
            continue
        a, b = pts
        delta = _sub(b, a)
        if abs(delta[0]) < 0.4 or abs(delta[1]) < 0.4:
            continue
        length = _length(delta)
        if 1.5 <= length <= 18.0:
            candidates.append((stroke, a, b))
    nodes = []

    def node_id(point):
        for index, existing in enumerate(nodes):
            if _dist(point, existing) <= 0.5:
                return index
        nodes.append(point)
        return len(nodes) - 1

    segments = []
    adjacency = defaultdict(list)
    for stroke, a, b in candidates:
        u, v = node_id(a), node_id(b)
        if u == v:
            continue
        index = len(segments)
        segments.append((stroke, u, v))
        adjacency[u].append((index, v))
        adjacency[v].append((index, u))
    seen = set()
    found = []
    found_ids = set()
    for seed in range(len(segments)):
        if seed in seen:
            continue
        component = set()
        stack = [seed]
        component_nodes = set()
        while stack:
            current = stack.pop()
            if current in component:
                continue
            component.add(current)
            _, u, v = segments[current]
            component_nodes.update((u, v))
            for neighbour, _ in adjacency[u] + adjacency[v]:
                if neighbour not in component:
                    stack.append(neighbour)
        seen.update(component)
        if not 5 <= len(component) <= 13:
            continue
        degree = {node: 0 for node in component_nodes}
        for index in component:
            _, u, v = segments[index]
            degree[u] += 1
            degree[v] += 1
        ends = [node for node, value in degree.items() if value == 1]
        if len(ends) != 2 or any(value not in (1, 2) for value in degree.values()):
            continue
        path = [ends[0]]
        walked = set()
        current = ends[0]
        while True:
            options = [
                (index, other)
                for index, other in adjacency[current]
                if index in component and index not in walked
            ]
            if not options:
                break
            index, other = options[0]
            walked.add(index)
            path.append(other)
            current = other
        if len(walked) != len(component):
            continue
        points = [nodes[node] for node in path]
        if _dist(points[0], points[-1]) < 5.0:
            continue
        if _dist(points[0], points[-1]) < _dist(points[-1], points[0]):
            points.reverse()
        p0, p1 = points[0], points[-1]
        length = _dist(p0, p1)
        axis = _unit(_sub(p1, p0))
        normal = (-axis[1], axis[0])
        ts = [_dot(_sub(point, p0), axis) for point in points]
        ds = [_dot(_sub(point, p0), normal) for point in points]
        if any(b <= a + 0.05 for a, b in zip(ts, ts[1:])):
            continue
        amplitude = max(abs(value) for value in ds)
        if amplitude < 1.0 or amplitude > 0.55 * length:
            continue
        if abs(ds[0]) > max(1.2, 0.32 * amplitude) or abs(ds[-1]) > max(1.2, 0.32 * amplitude):
            continue
        interior = ds[1:-1]
        if len(interior) < 4:
            continue
        if any(abs(value) < 0.55 * amplitude for value in interior):
            continue
        signs = [1 if value > 0 else -1 for value in interior]
        if any(a == b for a, b in zip(signs, signs[1:])):
            continue
        strokes = sorted((segments[index][0] for index in component), key=lambda s: s["id"])
        box = _bbox_union([stroke["bbox"] for stroke in strokes])
        found.append({
            "kind": "R",
            "pins": [
                {"name": "a", "point": p0},
                {"name": "b", "point": p1},
            ],
            "bbox": box,
            "orientation": math.degrees(math.atan2(p1[1] - p0[1], p1[0] - p0[0])),
            "strokes": [stroke["id"] for stroke in strokes],
            "subtype": "zigzag-chain",
            "confidence": 0.88,
        })
        found_ids.update(stroke["id"] for stroke in strokes)
    return found, found_ids


def _find_sources(active, fills, labels, used):
    """Recognise circular independent voltage/current sources."""
    circles = []
    def add_circle(box, stroke_id=None, fill_id=None):
        w, h = box[2] - box[0], box[3] - box[1]
        if not (12.0 <= w <= 42.0 and 12.0 <= h <= 42.0):
            return
        if not 0.72 <= w / max(h, 0.1) <= 1.38:
            return
        center = _bbox_center(box)
        for existing in circles:
            if _dist(existing["center"], center) <= 2.0:
                if stroke_id is not None:
                    existing["stroke_id"] = stroke_id
                if fill_id is not None:
                    existing["fill_id"] = fill_id
                return
        circles.append({
            "bbox": box,
            "center": center,
            "stroke_id": stroke_id,
            "fill_id": fill_id,
        })

    for fill in fills:
        add_circle(fill["bbox"], fill_id=fill["id"])
    for stroke in active:
        if stroke["id"] in used or not stroke.get("closed") or not stroke.get("curved"):
            continue
        add_circle(stroke["bbox"], stroke_id=stroke["id"])

    net_words = {"vcc", "vee", "vdd", "vss", "vin", "vout", "vo", "vi", "vref", "gnd"}
    joined = join_component_labels(labels)
    sources = []
    used_ids = set()
    for circle in circles:
        if circle["stroke_id"] in used_ids:
            continue
        box = circle["bbox"]
        center = circle["center"]
        radius = (box[2] - box[0]) / 2
        # Strokes entirely inside the circle are its printed symbol glyph.
        internal = []
        for stroke in active:
            if stroke["id"] in used or stroke["id"] in used_ids:
                continue
            if stroke["id"] == circle["stroke_id"]:
                continue
            b = stroke["bbox"]
            if (
                b[0] >= box[0] - 0.8
                and b[2] <= box[2] + 0.8
                and b[1] >= box[1] - 0.8
                and b[3] <= box[3] + 0.8
                and b[2] - b[0] < box[2] - box[0]
                and b[3] - b[1] < box[3] - box[1]
            ):
                internal.append(stroke)
        has_curve = any(s.get("curved") for s in internal)
        has_arrow = any(_fill_triangle(s) is not None for s in fills if s["bbox"][0] >= box[0] - 1 and s["bbox"][2] <= box[2] + 1 and s["bbox"][1] >= box[1] - 1 and s["bbox"][3] <= box[3] + 1)
        plus_label = minus_label = None
        voltage_id = current_id = None
        for item in joined:
            text = item["text"].strip()
            lbox = item["bbox"]
            lcenter = _bbox_center(lbox)
            distance = _dist(center, lcenter)
            if text in ("+", "−", "-") and distance <= radius + 5.0:
                if text == "+":
                    plus_label = lcenter
                else:
                    minus_label = lcenter
            if distance > radius + 38.0:
                continue
            low = text.lower()
            if re.fullmatch(r"v[a-z0-9_]{0,6}", low) and low not in net_words and not re.fullmatch(r"v\d+", low):
                if voltage_id is None or distance < voltage_id[0]:
                    voltage_id = (distance, text)
            if re.fullmatch(r"i[a-z0-9_]{0,6}", low) and low not in {"in", "int"}:
                if current_id is None or distance < current_id[0]:
                    current_id = (distance, text)
        if has_curve:
            kind, subtype = "V", "ac_source"
            designator = voltage_id[1] if voltage_id else None
            value = "0"
        elif has_arrow and current_id and not voltage_id:
            kind, subtype = "I", "current_source"
            designator = current_id[1]
            value = "?"
        elif voltage_id or plus_label or minus_label or not has_arrow:
            kind, subtype = "V", "dc_source"
            designator = voltage_id[1] if voltage_id else None
            value = "?"
        else:
            continue
        if subtype == "current_source" and not has_arrow:
            continue
        if subtype == "dc_source" and not (voltage_id or plus_label or minus_label or internal):
            continue
        # Find leads touching the circle circumference.
        points = []
        for stroke in active:
            if stroke["id"] in used or stroke["id"] in used_ids:
                continue
            if stroke["id"] == circle["stroke_id"] or stroke in internal:
                continue
            if stroke.get("closed") or stroke.get("curved") or len(stroke["points"]) > 8:
                continue
            for p, q in zip(stroke["points"], stroke["points"][1:]):
                for end, far in ((p, q), (q, p)):
                    radial = _dist(end, center)
                    if abs(radial - radius) <= 2.2 and radial <= radius + 2.2:
                        # Keep only the endpoint at the circle boundary.
                        if _dist(end, center) <= _dist(far, center) + 1.0:
                            points.append(end)
        # Deduplicate near-identical leads and choose the two most opposite.
        unique = []
        for point in points:
            if not any(_dist(point, existing) <= 1.5 for existing in unique):
                unique.append(point)
        if len(unique) >= 2:
            best_pair = None
            for i in range(len(unique)):
                for j in range(i + 1, len(unique)):
                    sep = _dist(unique[i], unique[j])
                    if best_pair is None or sep > best_pair[0]:
                        best_pair = (sep, unique[i], unique[j])
            pin_a, pin_b = best_pair[1], best_pair[2]
        elif len(unique) == 1:
            pin_a = unique[0]
            pin_b = (2 * center[0] - pin_a[0], 2 * center[1] - pin_a[1])
        else:
            pin_a = (center[0], box[3])
            pin_b = (center[0], box[1])
        if kind == "V" and plus_label is not None and minus_label is not None:
            if _dist(pin_b, plus_label) < _dist(pin_a, plus_label):
                pin_a, pin_b = pin_b, pin_a
        elif kind == "V" and plus_label is not None:
            if _dist(pin_b, plus_label) < _dist(pin_a, plus_label):
                pin_a, pin_b = pin_b, pin_a
        elif kind == "V" and subtype == "dc_source" and minus_label is not None:
            if _dist(pin_a, minus_label) < _dist(pin_b, minus_label):
                pin_a, pin_b = pin_b, pin_a
        if subtype == "dc_source" and value == "?":
            nearest_value = None
            for item in joined:
                match = re.fullmatch(
                    r"([+-]?\d+(?:\.\d+)?)\s*V(?:dc)?", item["text"].strip(), re.I
                )
                if not match:
                    continue
                dist = _dist(center, _bbox_center(item["bbox"]))
                if dist <= radius + 55.0 and (
                    nearest_value is None or dist < nearest_value[0]
                ):
                    nearest_value = (dist, match[1].lstrip("+"))
            if nearest_value is not None:
                value = nearest_value[1]
        sources.append({
            "kind": kind,
            "pins": [
                {"name": "a", "point": pin_a},
                {"name": "b", "point": pin_b},
            ],
            "bbox": box,
            "orientation": math.degrees(math.atan2(pin_b[1] - pin_a[1], pin_b[0] - pin_a[0])),
            "strokes": [
                sid for sid in ([circle["stroke_id"]] + [s["id"] for s in internal])
                if sid is not None
            ],
            "subtype": subtype,
            "value": value,
            "confidence": 0.8,
            "designator": designator,
            "_printed_id": designator,
            "evidence": [{"kind": "source-circle", "subtype": subtype}],
        })
        if circle["stroke_id"] is not None:
            used_ids.add(circle["stroke_id"])
        for stroke in internal:
            used_ids.add(stroke["id"])
    return sources, used_ids


def _find_diodes(active, fills, labels, used):
    """Recognise diode symbols (triangle + cathode bar) and split their leads."""
    used_ids = set()
    diodes = []
    leftovers = []
    for stroke in active:
        if stroke["id"] in used or stroke["id"] in used_ids:
            continue
        if not stroke.get("closed") or stroke.get("curved"):
            continue
        pts = []
        for x, y in stroke["points"]:
            p = (float(x), float(y))
            if not pts or _dist(pts[-1], p) > 0.25:
                pts.append(p)
        if len(pts) >= 2 and _dist(pts[0], pts[-1]) <= 0.25:
            pts.pop()
        if len(pts) != 3:
            continue
        vertices = pts
        for apex_index, apex in enumerate(vertices):
            base = [p for i, p in enumerate(vertices) if i != apex_index]
            base_mid = _mul(_add(base[0], base[1]), 0.5)
            axis_vec = _sub(apex, base_mid)
            height = _length(axis_vec)
            base_len = _dist(base[0], base[1])
            if not (2.2 <= height <= 20.0 and 4.0 <= base_len <= 26.0):
                continue
            if base_len > 3.5 * height:
                continue
            axis = _unit(axis_vec)
            bar = None
            for other in active:
                if (
                    other["id"] in used
                    or other["id"] in used_ids
                    or other["id"] == stroke["id"]
                    or other.get("closed")
                    or other.get("curved")
                ):
                    continue
                opts = other["points"]
                if len(opts) != 2:
                    continue
                oa, ob = opts
                length = _dist(oa, ob)
                if length < 0.5:
                    continue
                midpoint = _mul(_add(oa, ob), 0.5)
                if _dist(midpoint, apex) > 1.4:
                    continue
                if abs(_dot(_unit(_sub(ob, oa)), axis)) > 0.35:
                    continue
                if not (0.65 * base_len <= length <= 1.5 * base_len):
                    continue
                bar = other
                break
            if bar is None:
                continue
            anode, cathode = base_mid, apex
            leads = []
            for other in active:
                if (
                    other["id"] in used
                    or other["id"] in used_ids
                    or other["id"] in (stroke["id"], bar["id"])
                    or other.get("closed")
                    or other.get("curved")
                ):
                    continue
                opts = other["points"]
                if len(opts) != 2:
                    continue
                oa, ob = opts
                if _dist(oa, ob) < 0.4:
                    continue
                direction = _unit(_sub(ob, oa))
                if abs(_cross(direction, axis)) > 0.32:
                    continue
                if min(
                    point_segment_distance(anode, oa, ob),
                    point_segment_distance(cathode, oa, ob),
                ) > 1.5:
                    continue
                s1 = _dot(_sub(oa, anode), axis)
                s2 = _dot(_sub(ob, anode), axis)
                low_s, high_s = sorted((s1, s2))
                if high_s < -0.8 or low_s > height + 0.8:
                    continue
                low_point = oa if s1 <= s2 else ob
                high_point = ob if s1 <= s2 else oa
                leads.append((other, low_point, high_point, low_s, high_s))
            for other, low_point, high_point, low_s, high_s in leads:
                used_ids.add(other["id"])
                if low_s < -0.4:
                    leftovers.append([low_point, anode])
                if high_s > height + 0.4:
                    leftovers.append([cathode, high_point])
            box = stroke["bbox"]
            printed_id = _nearest_label(labels, base_mid, ID_PATTERNS["D"], 42.0)
            diodes.append({
                "kind": "D",
                "pins": [
                    {"name": "a", "point": anode},
                    {"name": "b", "point": cathode},
                ],
                "bbox": box,
                "orientation": math.degrees(math.atan2(axis[1], axis[0])),
                "strokes": [stroke["id"], bar["id"]],
                "subtype": "diode",
                "model": "DGEN",
                "value": "DGEN",
                "confidence": 0.88,
                "designator": printed_id,
                "_printed_id": printed_id,
                "evidence": [{"kind": "diode-triangle", "cathode_bar": bar["id"]}],
            })
            used_ids.update((stroke["id"], bar["id"]))
            break
    return diodes, used_ids, leftovers


def _polyline_length(points):
    return sum(_dist(a, b) for a, b in zip(points, points[1:]))


def _wire_candidates(active, used):
    """Collect straight segments usable as symbol leads or wires."""
    result = []
    for stroke in active:
        if stroke["id"] in used or stroke.get("closed"):
            continue
        pts = stroke["points"]
        if len(pts) > 10:
            continue
        for a, b in _polyline_segments(stroke, min_len=1.0):
            result.append((stroke["id"], a, b))
    return result


def _joined_labels(labels):
    return join_component_labels(labels)


def _nearest_label(labels, point, pattern, limit):
    best = None
    for item in _joined_labels(labels):
        if not re.fullmatch(pattern, item["text"], re.I):
            continue
        box = item["bbox"]
        center = _bbox_center(box)
        # Prefer distance to the label box, then to its centre.
        distance = min(
            _point_bbox_dist(point, box),
            _dist(point, center) * 0.85,
        )
        if distance <= limit and (best is None or distance < best[0]):
            best = (distance, item["text"])
    return best[1] if best else None


def _fill_triangle(fill):
    """Return arrow triangle geometry from a filled polygon, or None."""
    color = fill.get("fill")
    if color and len(color) >= 3 and min(color[:3]) >= 240:
        return None
    pts = []
    for x, y in fill.get("points", ()):
        p = (float(x), float(y))
        if not pts or _dist(pts[-1], p) > 0.25:
            pts.append(p)
    if len(pts) >= 2 and _dist(pts[0], pts[-1]) <= 0.25:
        pts.pop()
    if len(pts) != 3:
        return None
    box = fill["bbox"]
    if max(box[2] - box[0], box[3] - box[1]) > 14:
        return None
    a, b, c = pts
    # Arrowheads are nearly equilateral; the base is the shortest side and the
    # apex is the vertex opposite it.
    sides = [(_dist(a, b), c), (_dist(a, c), b), (_dist(b, c), a)]
    shortest, apex = min(sides, key=lambda row: row[0])
    others = [p for p in pts if p is not apex]
    base_mid = ((others[0][0] + others[1][0]) / 2, (others[0][1] + others[1][1]) / 2)
    direction = _sub(apex, base_mid)
    if _length(direction) < 0.2:
        return None
    centroid = ((a[0] + b[0] + c[0]) / 3, (a[1] + b[1] + c[1]) / 3)
    return {
        "points": pts,
        "centroid": centroid,
        "apex": apex,
        "base_mid": base_mid,
        "direction": _unit(direction),
        "bbox": box,
    }


def _point_on_or_near(point, a, b, tol=1.2):
    return point_segment_distance(point, a, b) <= tol


def _nearest_other_point(active, excludes, targets, tol=3.0):
    """Find a nearby wire/lead attach point for a symbol terminal."""
    best = None
    for stroke in active:
        if stroke["id"] in excludes or stroke.get("closed"):
            continue
        pts = stroke["points"]
        if len(pts) > 12:
            continue
        for a, b in zip(pts, pts[1:]):
            if _dist(a, b) < 0.6:
                continue
            for target in targets:
                # Clamp the target onto this segment.
                v = _sub(b, a)
                length2 = _dot(v, v)
                if length2 < 1e-9:
                    continue
                t = max(0.0, min(1.0, _dot(_sub(target, a), v) / length2))
                foot = (a[0] + t * v[0], a[1] + t * v[1])
                distance = _dist(target, foot)
                if distance <= tol and (best is None or distance < best[0]):
                    best = (distance, foot)
    return best[1] if best else None


def _find_bjts(active, fills, labels, used):
    """Recognise bipolar junction transistors from base bar + two branches.

    Works for NPN and PNP, all four rotations, with the base bar horizontal or
    vertical.  The emitter is the branched lead that carries the arrowhead;
    the arrow direction (away from base = NPN, toward base = PNP) sets polarity.
    """
    used_ids = set()
    transistors = []
    bars = []
    for stroke in active:
        if stroke["id"] in used or stroke["id"] in used_ids:
            continue
        if stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke["points"]
        if len(pts) != 2:
            continue
        if not _straight_axis(pts[0], pts[1], tol=0.35):
            continue
        length = _dist(pts[0], pts[1])
        if 8.0 <= length <= 34.0:
            bars.append(stroke)
    for bar in bars:
        if bar["id"] in used_ids:
            continue
        a, b = bar["points"]
        m = _mul(_add(a, b), 0.5)
        u = _unit(_sub(b, a))
        n = (-u[1], u[0])
        length = _dist(a, b)
        # Base lead: perpendicular segment touching the bar midpoint and
        # pointing away from the collector/emitter branches.
        base_lead = None
        for stroke in active:
            if (
                stroke["id"] in used
                or stroke["id"] in used_ids
                or stroke["id"] == bar["id"]
                or stroke.get("closed")
                or stroke.get("curved")
            ):
                continue
            pts = stroke["points"]
            if len(pts) > 8:
                continue
            for p, q in zip(pts, pts[1:]):
                for end, far in ((p, q), (q, p)):
                    if _dist(end, m) > 1.4:
                        continue
                    direction = _sub(far, end)
                    lead_len = _length(direction)
                    if lead_len < 2.0:
                        continue
                    if abs(_dot(_unit(direction), u)) > 0.4:
                        continue
                    side = 1 if _dot(direction, n) > 0 else -1
                    candidate = {
                        "stroke": stroke,
                        "end": end,
                        "far": far,
                        "side": side,
                        "len": lead_len,
                        "point_index": pts.index(far) if far in pts else 0,
                    }
                    if base_lead is None or candidate["len"] > base_lead["len"]:
                        base_lead = candidate
        if base_lead is None:
            continue
        n_out = _mul(n, -base_lead["side"])
        branches = {1: None, -1: None}
        for stroke in active:
            if (
                stroke["id"] in used
                or stroke["id"] in used_ids
                or stroke["id"] in (bar["id"], base_lead["stroke"]["id"])
                or stroke.get("closed")
                or stroke.get("curved")
            ):
                continue
            pts = stroke["points"]
            if len(pts) > 6 or len(pts) < 2:
                continue
            for index, (p, q) in enumerate(zip(pts, pts[1:])):
                if index != 0:
                    continue
                v = _sub(p, m)
                along = _dot(v, u)
                perp = _dot(v, n)
                if abs(perp) > 1.5:
                    continue
                if not (0.10 * length <= abs(along) <= 0.50 * length):
                    continue
                direction = _sub(q, p)
                outward = _dot(direction, n_out)
                if outward < 3.0 or outward > 34.0:
                    continue
                lateral = _dot(direction, u)
                if abs(lateral) > outward * 0.92:
                    continue
                term = q
                for r in pts[index + 2 :]:
                    if _dot(_sub(r, term), n_out) >= -0.5:
                        term = r
                    else:
                        break
                side_along = 1 if along > 0 else -1
                score = outward + abs(lateral) * 0.1
                current = branches[side_along]
                if current is None or score > current["score"]:
                    branches[side_along] = {
                        "stroke": stroke,
                        "p": p,
                        "q": q,
                        "term": term,
                        "vector": direction,
                        "score": score,
                        "side": side_along,
                    }
        if not branches[1] or not branches[-1]:
            continue
        branch_list = [branches[1], branches[-1]]
        # Arrowhead triangle on one of the two branches identifies the emitter.
        emitter = None
        polarity = None
        emitter_arrow = None
        for fill in fills:
            triangle = _fill_triangle(fill)
            if triangle is None:
                continue
            best_branch = None
            best_dist = 4.8
            for branch in branch_list:
                for point in (branch["p"], branch["q"]):
                    if _dist(triangle["centroid"], point) < best_dist:
                        best_dist = _dist(triangle["centroid"], point)
                        best_branch = branch
                if point_segment_distance(
                    triangle["centroid"], branch["p"], branch["q"]
                ) < best_dist:
                    best_dist = point_segment_distance(
                        triangle["centroid"], branch["p"], branch["q"]
                    )
                    best_branch = branch
            if best_branch is None:
                continue
            if emitter is not None and best_branch is not emitter:
                continue
            emitter = best_branch
            emitter_arrow = triangle
            vector = _sub(best_branch["q"], best_branch["p"])
            projection = _dot(_sub(triangle["centroid"], best_branch["p"]), vector) / max(
                _dot(vector, vector), 1e-6
            )
            polarity = "npn" if projection >= 0.42 else "pnp"
        if emitter is None:
            continue
        collector = next(branch for branch in branch_list if branch is not emitter)
        # Printed labels may confirm or override the geometric polarity.
        center = _mul(_add(a, b), 0.5)
        printed_polarity = _nearest_label(labels, center, r"(?:NPN|PNP)", 42.0)
        if printed_polarity:
            polarity = printed_polarity.lower()
        model = "QNPN" if polarity == "npn" else "QPNP"
        printed_id = _nearest_label(labels, center, ID_PATTERNS["Q"], 46.0)
        snap_targets = [emitter["term"]]
        if emitter_arrow is not None:
            snap_targets.extend([emitter_arrow["centroid"], *emitter_arrow["points"]])
        emitter_term = _nearest_other_point(
            active,
            used
            | used_ids
            | {
                emitter["stroke"]["id"],
                collector["stroke"]["id"],
                bar["id"],
            },
            snap_targets,
            tol=5.4,
        ) or emitter["term"]
        pins = [
            {"name": "c", "point": collector["term"]},
            {"name": "b", "point": base_lead["far"]},
            {"name": "e", "point": emitter_term},
        ]
        boxes = [
            bar["bbox"],
            emitter["stroke"]["bbox"],
            collector["stroke"]["bbox"],
        ]
        bbox = _bbox_union(boxes)
        transistors.append({
            "kind": "Q",
            "pins": pins,
            "bbox": bbox,
            "orientation": math.degrees(math.atan2(u[1], u[0])),
            "strokes": [bar["id"], emitter["stroke"]["id"], collector["stroke"]["id"]],
            "subtype": polarity,
            "model": model,
            "value": model,
            "confidence": 0.88,
            "designator": printed_id,
            "_printed_id": printed_id,
            "evidence": [
                {"kind": "bjt-base-bar", "stroke": bar["id"]},
                {"kind": "bjt-emitter-arrow", "polarity": polarity},
            ],
        })
        used_ids.update({bar["id"], emitter["stroke"]["id"], collector["stroke"]["id"]})
    return transistors, used_ids


def _find_mosfets(active, fills, labels, used):
    """Recognise enhancement MOSFETs from gate/channel bars and source arrow.

    Supports NMOS/PMOS, vertical or horizontal orientation.  The source lead
    carries the arrowhead; gate pin sits on the gate bar midpoint and the
    fourth (bulk) pin uses the source terminal.
    """
    used_ids = set()
    transistors = []
    bars = []
    for stroke in active:
        if stroke["id"] in used or stroke["id"] in used_ids:
            continue
        if stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke["points"]
        if len(pts) != 2:
            continue
        axis = _straight_axis(pts[0], pts[1], tol=0.35)
        if not axis:
            continue
        length = _dist(pts[0], pts[1])
        if 10.0 <= length <= 34.0:
            bars.append((stroke, axis, length))
    for gate, axis, gate_len in bars:
        if gate["id"] in used_ids:
            continue
        a, b = gate["points"]
        gate_mid = _mul(_add(a, b), 0.5)
        u = _unit(_sub(b, a))
        n = (-u[1], u[0])
        # The gate bar has a perpendicular lead attached at its midpoint.
        gate_lead = None
        for stroke in active:
            if (
                stroke["id"] in used
                or stroke["id"] in used_ids
                or stroke["id"] == gate["id"]
                or stroke.get("closed")
                or stroke.get("curved")
            ):
                continue
            pts = stroke["points"]
            if len(pts) > 8:
                continue
            for p, q in zip(pts, pts[1:]):
                for end, far in ((p, q), (q, p)):
                    if _dist(end, gate_mid) > 1.4:
                        continue
                    direction = _sub(far, end)
                    lead_len = _length(direction)
                    if lead_len < 2.0:
                        continue
                    if abs(_dot(_unit(direction), u)) > 0.45:
                        continue
                    side = 1 if _dot(direction, n) > 0 else -1
                    candidate = (lead_len, stroke, far, side)
                    if gate_lead is None or candidate[0] > gate_lead[0]:
                        gate_lead = candidate
        if gate_lead is None:
            continue
        _, lead_stroke, _, gate_side = gate_lead
        # Find the parallel channel bar on the opposite side of the gate lead.
        channel = None
        best_gap = None
        for other, other_axis, other_len in bars:
            if other["id"] == gate["id"] or other["id"] in used_ids or other["id"] == lead_stroke["id"]:
                continue
            if other_axis != axis:
                continue
            if not (0.72 * gate_len <= other_len <= 1.55 * gate_len):
                continue
            oa, ob = other["points"]
            om = _mul(_add(oa, ob), 0.5)
            delta = _sub(om, gate_mid)
            gap = _dot(delta, n) * (-gate_side)
            if gap < 2.2 or gap > 11.0:
                continue
            along = abs(_dot(delta, u))
            if along > 4.0:
                continue
            if best_gap is None or gap < best_gap:
                best_gap = gap
                channel = (other, u, n, gate_side)
        if channel is None:
            continue
        channel_stroke, cu, cn, side = channel
        # Channel side normal points from gate toward channel.
        n_channel = _mul(cn, -side)
        # Normalise n_channel so it points from gate to channel.
        mid_delta = _sub(
            _mul(_add(*channel_stroke["points"]), 0.5), gate_mid
        )
        if _dot(mid_delta, n_channel) < 0:
            n_channel = _mul(n_channel, -1)
        ca, cb = channel_stroke["points"]
        cm = _mul(_add(ca, cb), 0.5)
        c_len = _dist(ca, cb)
        leads = {1: None, -1: None}
        for stroke in active:
            if (
                stroke["id"] in used
                or stroke["id"] in used_ids
                or stroke["id"] in (gate["id"], channel_stroke["id"], lead_stroke["id"])
                or stroke.get("closed")
                or stroke.get("curved")
            ):
                continue
            pts = stroke["points"]
            if len(pts) > 7 or len(pts) < 2:
                continue
            # A channel lead starts on the channel bar away from its midpoint.
            p = pts[0]
            q = pts[1]
            v = _sub(p, cm)
            along = _dot(v, cu)
            perp = _dot(v, n_channel)
            # Some symbols stop the drawn lead under the arrowhead, so allow
            # the lead to start a few points off the channel bar.
            if perp < -1.6 or perp > 11.5:
                continue
            if not (0.12 * c_len <= abs(along) <= 0.48 * c_len):
                continue
            direction = _sub(q, p)
            outward = _dot(direction, n_channel)
            if outward < 2.0 or outward > 26.0:
                continue
            lateral = abs(_dot(direction, cu))
            if lateral > outward * 0.95 + 2.5:
                continue
            term = q
            for r in pts[2:]:
                if _dot(_sub(r, term), n_channel) >= -1.0 or abs(_dot(_sub(r, term), n_channel)) < 24:
                    term = r
                else:
                    break
            sign = 1 if along > 0 else -1
            score = outward + abs(along)
            current = leads[sign]
            if current is None or score > current["score"]:
                leads[sign] = {
                    "stroke": stroke,
                    "p": p,
                    "q": q,
                    "term": term,
                    "direction": direction,
                    "score": score,
                }
        if not leads[1] or not leads[-1]:
            continue
        lead_list = [leads[1], leads[-1]]
        source = None
        source_arrow = None
        mos_type = None
        for fill in fills:
            triangle = _fill_triangle(fill)
            if triangle is None:
                continue
            best_lead = None
            best_dist = 4.8
            for lead in lead_list:
                distance = point_segment_distance(
                    triangle["centroid"], lead["p"], lead["q"]
                )
                if distance < best_dist:
                    best_dist = distance
                    best_lead = lead
            if best_lead is None:
                continue
            if source is not None and best_lead is not source:
                continue
            source = best_lead
            source_arrow = triangle
            outward = _unit(best_lead["direction"])
            # The arrow nose is the triangle vertex whose projection along the
            # lead differs from the other two (the base is perpendicular).
            tri = triangle["points"]
            projections = [_dot(p, outward) for p in tri]
            outlier_scores = []
            for index in range(len(tri)):
                others = [projections[j] for j in range(len(tri)) if j != index]
                outlier_scores.append(abs(projections[index] - sum(others) / len(others)))
            apex_index = max(range(len(tri)), key=lambda i: outlier_scores[i])
            apex = tri[apex_index]
            base_pts = [tri[j] for j in range(len(tri)) if j != apex_index]
            base_mid = (
                sum(p[0] for p in base_pts) / len(base_pts),
                sum(p[1] for p in base_pts) / len(base_pts),
            )
            arrow_dir = _unit(_sub(apex, base_mid))
            dot = _dot(arrow_dir, outward)
            mos_type = "nmos" if dot >= -0.1 else "pmos"
        if source is None:
            continue
        drain = next(lead for lead in lead_list if lead is not source)
        center = _mul(_add(ca, cb), 0.5)
        printed_type = _nearest_label(labels, center, r"(?:NMOS|PMOS)", 40.0)
        if printed_type:
            mos_type = printed_type.lower()
        printed_id = _nearest_label(labels, center, ID_PATTERNS["M"], 46.0)
        model = "MN" if mos_type == "nmos" else "MP"
        # The source lead often ends under the arrowhead; snap to a nearby
        # wire endpoint so ground/supply connections are preserved.
        source_term = source["term"]
        snap_targets = [source["term"], source_arrow["centroid"], *source_arrow["points"]]
        snap = _nearest_other_point(
            active,
            {
                source["stroke"]["id"],
                channel_stroke["id"],
                gate["id"],
                drain["stroke"]["id"],
            },
            snap_targets,
            tol=2.8,
        )
        if snap is not None:
            source_term = snap
        pins = [
            {"name": "d", "point": drain["term"]},
            {"name": "g", "point": gate_mid},
            {"name": "s", "point": source_term},
            {"name": "b", "point": source_term},
        ]
        bbox = _bbox_union([
            gate["bbox"], channel_stroke["bbox"], source["stroke"]["bbox"], drain["stroke"]["bbox"],
        ])
        transistors.append({
            "kind": "M",
            "pins": pins,
            "bbox": bbox,
            "orientation": math.degrees(math.atan2(u[1], u[0])),
            "strokes": [
                gate["id"], channel_stroke["id"],
                source["stroke"]["id"], drain["stroke"]["id"],
            ],
            "subtype": mos_type,
            "model": model,
            "value": model,
            "confidence": 0.88,
            "designator": printed_id,
            "_printed_id": printed_id,
            "evidence": [
                {"kind": "mosfet-bars", "gate": gate["id"], "channel": channel_stroke["id"]},
                {"kind": "mosfet-source-arrow", "polarity": mos_type},
            ],
        })
        used_ids.update({
            gate["id"], channel_stroke["id"],
            source["stroke"]["id"], drain["stroke"]["id"],
        })
    return transistors, used_ids


def _short_glyph_strokes(active, used, excludes=()):
    result = []
    for stroke in active:
        if stroke["id"] in used or stroke["id"] in excludes:
            continue
        pts = stroke["points"]
        if len(pts) != 2 or stroke.get("closed") or stroke.get("curved"):
            continue
        a, b = pts
        result.append({"id": stroke["id"], "a": a, "b": b})
    return result


def _find_opamps(active, fills, labels, used):
    used_ids = set()
    opamps = []
    raw_wires = _wire_candidates(active, used)
    # Track sign strokes forever once consumed by an opamp.
    consumed_signs = set()
    used_now = set(used)
    for stroke in active:
        if stroke["id"] in used_now:
            continue
        pts = list(stroke["points"])
        if len(pts) == 4 and _dist(pts[0], pts[-1]) <= 0.2:
            pts = pts[:3]
        elif len(pts) == 3 and stroke.get("closed"):
            pass
        else:
            continue
        if len(pts) != 3 or len(set(pts)) != 3:
            continue
        a, b, c = pts
        tri_bbox = stroke["bbox"]
        sides = [
            (_dist(b, c), b, c, a),
            (_dist(a, c), a, c, b),
            (_dist(a, b), a, b, c),
        ]
        side_lengths = sorted(s[0] for s in sides)
        if side_lengths[0] < 11 or side_lengths[2] > side_lengths[0] * 1.5:
            continue
        if side_lengths[2] < 12:
            continue
        # General iso/equilateral triangle check.
        base_options = []
        for base_len, p, q, apex in sides:
            s1, s2 = _dist(p, apex), _dist(q, apex)
            if abs(s1 - s2) > 0.12 * max(s1, s2, 1.0):
                continue
            base_vec = _sub(q, p)
            base_u = _unit(base_vec)
            normal_raw = (-base_u[1], base_u[0])
            # Orient normal from base toward apex.
            if _dot(_sub(apex, p), normal_raw) < 0:
                normal_raw = _mul(normal_raw, -1)
            height = _dot(_sub(apex, p), normal_raw)
            if height <= 0:
                continue
            ratio = height / base_len
            if not 0.35 <= ratio <= 1.25:
                continue
            base_options.append((base_len, p, q, apex, base_u, normal_raw, height))
        if not base_options:
            continue

        best = None
        for option in base_options:
            base_len, p, q, apex, base_u, normal, height = option
            tol = max(0.9, 0.03 * base_len)
            base_attachments = []

            def cluster_points(items):
                clusters = []
                for point, extra in items:
                    for cluster in clusters:
                        if _dist(cluster["point"], point) <= max(1.3, tol * 1.2):
                            cluster["items"].append((point, extra))
                            break
                    else:
                        clusters.append({"point": point, "items": [(point, extra)]})
                return clusters

            for sid, wa, wb in raw_wires:
                if sid == stroke["id"] or sid in used or sid in used_now:
                    continue
                for end, far in ((wa, wb), (wb, wa)):
                    d_base = point_segment_distance(end, p, q)
                    if d_base <= tol:
                        along = _dot(_sub(end, p), base_u)
                        if 0.06 * base_len < along < 0.94 * base_len:
                            # Wire must leave the base towards the outside.
                            direction = _sub(far, end)
                            if _length(direction) >= 0.6 and _dot(_unit(direction), normal) < -0.25:
                                base_attachments.append((end, (sid, far)))
            clusters = cluster_points(base_attachments)
            # Cluster point: use the actual wire endpoint closest to the mean.
            for cluster in clusters:
                mean = (
                    sum(pt[0] for pt, _ in cluster["items"]) / len(cluster["items"]),
                    sum(pt[1] for pt, _ in cluster["items"]) / len(cluster["items"]),
                )
                best_point = min((pt for pt, _ in cluster["items"]), key=lambda pt: _dist(pt, mean))
                cluster["point"] = best_point
                cluster["along"] = _dot(_sub(best_point, p), base_u)
            # Apex/output attachments.
            apex_items = []
            for sid, wa, wb in raw_wires:
                if sid == stroke["id"] or sid in used or sid in used_now:
                    continue
                for end, far in ((wa, wb), (wb, wa)):
                    if _dist(end, apex) <= max(1.4, 0.04 * base_len):
                        direction = _sub(far, end)
                        if _length(direction) >= 0.5 and _dot(_unit(direction), normal) > 0.15:
                            apex_items.append((end, (sid, far)))
            apex_cluster = cluster_points(apex_items)
            apex_point = None
            if apex_cluster:
                # Use the furthest outward end? Keep actual endpoint at apex.
                items = apex_cluster[0]["items"]
                apex_point = min((pt for pt, _ in items), key=lambda pt: _dist(pt, apex))

            # Polarity glyph strokes inside triangle.
            signs = []
            sign_stroke_ids = set()
            shorts = []
            for short in _short_glyph_strokes(active, used | used_now, excludes=consumed_signs):
                if short["id"] == stroke["id"]:
                    continue
                a_s, b_s = short["a"], short["b"]
                length = _dist(a_s, b_s)
                if not 0.03 * base_len <= length <= 0.16 * base_len:
                    continue
                if not (
                    _point_in_triangle(a_s, p, q, apex, margin=0.8)
                    and _point_in_triangle(b_s, p, q, apex, margin=0.8)
                ):
                    continue
                mid = _mul(_add(a_s, b_s), 0.5)
                if _dot(_sub(mid, p), normal) > 0.55 * height:
                    continue
                shorts.append(
                    {
                        "id": short["id"],
                        "a": a_s,
                        "b": b_s,
                        "len": length,
                        "mid": mid,
                        "dir": _unit(_sub(b_s, a_s)),
                    }
                )
            grouped = set()
            for i in range(len(shorts)):
                if i in grouped:
                    continue
                s1 = shorts[i]
                mate = None
                for j in range(i + 1, len(shorts)):
                    if j in grouped:
                        continue
                    s2 = shorts[j]
                    if unlikely_perpendicular(s1, s2):
                        mate = j
                        break
                if mate is not None:
                    s2 = shorts[mate]
                    grouped.update((i, mate))
                    center = _mul(_add(s1["mid"], s2["mid"]), 0.5)
                    signs.append({"type": "+", "center": center})
                    sign_stroke_ids.update((s1["id"], s2["id"]))
            # Minus glyphs: unpaired short segments parallel to the input axis
            # (perpendicular to the base), close to the base side.
            base_perp = (-base_u[1], base_u[0])
            for idx, s in enumerate(shorts):
                if idx in grouped:
                    continue
                if abs(_cross(s["dir"], base_perp)) > 0.45:
                    continue
                signs.append({"type": "-", "center": s["mid"]})
                sign_stroke_ids.add(s["id"])
            # Polarity signs printed as text.
            for label in labels:
                text = label["text"].strip().replace("−", "-").replace("–", "-").replace("—", "-")
                if text not in ("+", "-"):
                    continue
                center = _bbox_center(label["bbox"])
                if not _point_in_triangle(center, p, q, apex, margin=0.3):
                    continue
                if _dot(_sub(center, p), normal) > 0.6 * height:
                    continue
                dedup = False
                for existing in signs:
                    if existing["type"] == text and _dist(existing["center"], center) <= max(2.0, 0.05 * base_len):
                        dedup = True
                        break
                if not dedup:
                    signs.append({"type": text, "center": center, "label": label["id"]})
            # Score candidate base orientation.
            n_att = min(len(clusters), 2)
            score = (
                3.0 * n_att
                + (2.0 if len(clusters) >= 2 else 0.0)
                + 1.4 * len(signs)
                + (1.5 if apex_cluster else 0.0)
            )
            if len(clusters) < 1 or (len(clusters) < 2 and not apex_cluster):
                continue
            candidate = {
                "score": score,
                "base": (p, q, apex, base_u, normal, height),
                "clusters": sorted(clusters, key=lambda c: c["along"]),
                "apex": apex,
                "apex_point": apex_point,
                "signs": signs,
                "sign_stroke_ids": sign_stroke_ids,
                "tol": tol,
            }
            if best is None or candidate["score"] > best["score"] + 0.01:
                best = candidate
        if not best:
            continue
        p, q, apex, base_u, normal, height = best["base"]
        clusters = best["clusters"]
        if len(clusters) != 2:
            continue
        # Map polarity signs onto the two input pins by their base coordinate.
        inputs = []
        for idx, cluster in enumerate(clusters):
            inputs.append({"point": cluster["point"], "along": cluster["along"], "sign": None})
        plus_signs = [s for s in best["signs"] if s["type"] == "+"]
        minus_signs = [s for s in best["signs"] if s["type"] == "-"]

        def nearest_sign(sign_list):
            if not sign_list:
                return None
            matches = []
            for sign in sign_list:
                along = _dot(_sub(sign["center"], p), base_u)
                dists = sorted((abs(along - inp["along"]), i) for i, inp in enumerate(inputs))
                if dists[0][0] > max(base_len * 0.35, 8.0):
                    continue
                if len(dists) > 1 and dists[1][0] - dists[0][0] < 1.0:
                    continue
                matches.append((dists[0][0], dists[0][1]))
            if not matches:
                return None
            matches.sort()
            return matches[0][1]

        plus_index = nearest_sign(plus_signs)
        minus_index = nearest_sign(minus_signs)
        if plus_index is not None and minus_index is not None and plus_index == minus_index:
            continue
        if plus_index is None and minus_index is not None:
            plus_index = 1 - minus_index
        elif minus_index is None and plus_index is not None:
            minus_index = 1 - plus_index
        if plus_index is None or minus_index is None or plus_index == minus_index:
            continue
        inputs[plus_index]["sign"] = "+"
        inputs[minus_index]["sign"] = "-"
        plus_pin = next(inp for inp in inputs if inp["sign"] == "+")
        minus_pin = next(inp for inp in inputs if inp["sign"] == "-")
        out_point = best["apex_point"] or apex
        angle = math.degrees(math.atan2(apex[1] - _mul(_add(p, q), 0.5)[1],
                                        apex[0] - _mul(_add(p, q), 0.5)[0]))
        used_ids.add(stroke["id"])
        used_now.add(stroke["id"])
        used_now.update(best["sign_stroke_ids"])
        consumed_signs.update(best["sign_stroke_ids"])
        opamps.append(
            {
                "kind": "E",
                "pins": [
                    {"name": "plus", "point": plus_pin["point"]},
                    {"name": "minus", "point": minus_pin["point"]},
                    {"name": "out", "point": out_point},
                ],
                "bbox": tri_bbox,
                "orientation": angle,
                "strokes": [stroke["id"], *sorted(best["sign_stroke_ids"])],
                "confidence": 0.9 if best["signs"] else 0.72,
                "evidence": [
                    {"kind": "triangle", "stroke": stroke["id"]},
                    {"kind": "polarity", "plus": plus_pin["sign"], "minus": minus_pin["sign"]},
                ],
                "subtype": "opamp",
            }
        )
    return opamps, used_ids | consumed_signs


def unlikely_perpendicular(s1, s2):
    # perpendicular orientation and crossing at their midpoints
    if abs(s1["len"] - s2["len"]) > 0.55 * max(s1["len"], s2["len"]):
        return False
    if abs(_cross(s1["dir"], s2["dir"])) < 0.72:
        return False
    m1, m2 = s1["mid"], s2["mid"]
    if _dist(m1, m2) > 0.3 * max(s1["len"], s2["len"]):
        return False
    if point_segment_distance(m1, s2["a"], s2["b"]) > 0.22 * max(s1["len"], s2["len"]):
        return False
    if point_segment_distance(m2, s1["a"], s1["b"]) > 0.22 * max(s1["len"], s2["len"]):
        return False
    return True


def _junction_dots(fills, active):
    dots = []
    for stroke in fills:
        box = stroke["bbox"]
        fill = stroke.get("fill")
        if fill and len(fill) >= 3 and min(fill[:3]) >= 240:
            continue
        w, h = box[2] - box[0], box[3] - box[1]
        if not 1.2 <= max(w, h) <= 11.0:
            continue
        if min(w, h) <= 0.6 or not 0.6 <= w / h <= 1.65:
            continue
        pts = stroke["points"]
        if len(pts) < 5 and not stroke.get("curved"):
            continue
        dots.append({"point": _bbox_center(box), "stroke": stroke["id"]})
    return dots


def _wire_segments(active, used):
    segments = []
    wire_strokes = []
    for stroke in active:
        if stroke["id"] in used:
            continue
        if stroke.get("curved"):
            continue
        pts = stroke["points"]
        if len(pts) > 10:
            continue
        found = []
        for a, b in _polyline_segments(stroke, min_len=1.2):
            dx = abs(a[0] - b[0])
            dy = abs(a[1] - b[1])
            span = math.hypot(dx, dy)
            tolerance = max(1.0, 0.05 * span)
            axis = "v" if dx <= tolerance else ("h" if dy <= tolerance else None)
            if not axis:
                continue
            # Keep original endpoints so component pins on slightly skewed
            # PDF paths stay attached; collinear gaps are closed separately.
            found.append(((float(a[0]), float(a[1])), (float(b[0]), float(b[1]))))
        if found:
            segments.extend((stroke["id"], a, b) for a, b in found)
            wire_strokes.append({"stroke": stroke, "segments": found})
    return segments, wire_strokes


def _wire_gap_bridges(wire_segments, max_gap=2.8):
    """Close tiny gaps between separately drawn wire strokes.

    Handouts exported from drawing tools often leave 1-2 pt slack at L
    corners and T junctions.  Only nearby endpoints/orthogonal touches are
    bridged; ordinary interior crossings stay electrically separate.
    """
    bridges = []
    for i, (sid_i, a, b) in enumerate(wire_segments):
        u1 = _unit(_sub(b, a))
        for p in (a, b):
            for j, (sid_j, c, d) in enumerate(wire_segments):
                if i == j:
                    continue
                v = _sub(d, c)
                length2 = _dot(v, v)
                if length2 < 1e-9:
                    continue
                t = max(0.0, min(1.0, _dot(_sub(p, c), v) / length2))
                q = (c[0] + t * v[0], c[1] + t * v[1])
                gap = _dist(p, q)
                if not 0.2 < gap <= max_gap:
                    continue
                u2 = _unit(v)
                interior = 0.03 < t < 0.97
                if interior:
                    # Endpoint touching the middle of another wire (T).
                    if gap > 2.0 or abs(_dot(u1, u2)) > 0.35:
                        continue
                else:
                    # Endpoint-to-endpoint L corner or collinear gap.
                    if abs(_dot(u1, u2)) > 0.35 and abs(_cross(u1, u2)) > 0.35:
                        continue
                mid = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
                if any(_dist(mid, item["mid"]) <= 0.8 for item in bridges):
                    continue
                bridges.append({
                    "mid": mid,
                    "p": p,
                    "q": q,
                    "strokes": [sid_i, sid_j],
                    "gap": gap,
                })
    return bridges


def _t_junctions(segments):
    points = []
    for i in range(len(segments)):
        _, a, b = segments[i]
        for j in range(len(segments)):
            if i == j:
                continue
            _, c, d = segments[j]
            for end in (a, b):
                if _dist(end, c) <= 0.5 or _dist(end, d) <= 0.5:
                    continue
                if point_segment_distance(end, c, d) <= 0.6:
                    # Ignore collinear continuation joined at endpoints.
                    if abs(_cross(_unit(_sub(b, a)), _unit(_sub(d, c)))) < 0.08:
                        continue
                    if not any(_dist(end, p["point"]) <= 0.8 for p in points):
                        points.append({"point": end, "kind": "t-connection", "verified": True})
    return points


def _segment_crossing(a, b, c, d):
    """Return the interior crossing of two non-parallel segments, if any."""
    ab = _sub(b, a)
    cd = _sub(d, c)
    denom = _cross(ab, cd)
    if abs(denom) < 1e-6:
        return None
    ac = _sub(c, a)
    t = _cross(ac, cd) / denom
    u = _cross(ac, ab) / denom
    if not (0.04 < t < 0.96 and 0.04 < u < 0.96):
        return None
    return (a[0] + t * ab[0], a[1] + t * ab[1])


def _find_bare_crossings(wire_segments, junctions):
    crossings = []
    for i in range(len(wire_segments)):
        sid_i, a, b = wire_segments[i]
        for j in range(i + 1, len(wire_segments)):
            sid_j, c, d = wire_segments[j]
            if sid_i == sid_j:
                continue
            point = _segment_crossing(a, b, c, d)
            if point is None:
                continue
            if any(_dist(point, tuple(junc)) <= 0.9 for junc in junctions):
                continue
            if any(_dist(point, item["point"]) <= 0.9 for item in crossings):
                continue
            crossings.append({"point": point, "strokes": [sid_i, sid_j]})
    return crossings


def _inferred_crossing_junctions(graph, segments, base_junctions, ground_points):
    """Resolve an undotted 4-way crossing only in unambiguous feedback form.

    A bare crossing is normally an unconnected crossing.  Some hand-drawn
    handouts omit the dot where an op-amp output wire crosses its own passive
    feedback loop.  That single case is inferred and explicitly flagged for
    review; every other interior crossing stays disconnected.
    """
    if not segments:
        return [], None
    resolver, raw_net, _ = resolve_pin_nets(
        graph, segments, base_junctions, ground_points, tol=0.65
    )
    root_pins = defaultdict(list)
    for ci, component in enumerate(graph["components"]):
        for pi, pin in enumerate(component["pins"]):
            key = raw_net.get((ci, pi))
            if isinstance(key, tuple) and key[0] == "wire":
                root_pins[key[1]].append((ci, pi))
    active_outputs = set()
    for root, pins in root_pins.items():
        for ci, pi in pins:
            component = graph["components"][ci]
            name = component["pins"][pi]["name"]
            if (
                (component["kind"] == "E" and name == "out")
                or (component["kind"] == "Q" and name == "c")
                or (component["kind"] == "M" and name == "d")
            ):
                active_outputs.add(root)
    ground_roots = set()
    for anchor in ground_points:
        ground_roots.update(resolver.roots_at(anchor, tol=max(resolver.tol, 0.85)))

    inferred = []
    unresolved = []
    for crossing in _find_bare_crossings(
        [(i, a, b) for i, (a, b) in enumerate(segments)], base_junctions
    ):
        point = crossing["point"]
        roots = resolver.roots_at(point, tol=max(resolver.tol, 0.9))
        if len(roots) != 2:
            continue
        first, second = sorted(roots)
        pairs = [(first, second), (second, first)]
        match = None
        for out_root, passive_root in pairs:
            if out_root not in active_outputs or passive_root in active_outputs:
                continue
            if passive_root in ground_roots:
                continue
            pins = root_pins.get(passive_root, [])
            if not pins or len(pins) > 4:
                continue
            if not all(graph["components"][ci]["kind"] in ("R", "C", "L", "D") for ci, _ in pins):
                continue
            active_kind = next(
                graph["components"][ci]["kind"] for ci, _ in root_pins.get(out_root, [])
                if graph["components"][ci]["kind"] in ("E", "Q", "M")
            )
            match = (out_root, passive_root, active_kind)
            break
        if match is None:
            if root_pins.get(first) or root_pins.get(second):
                unresolved.append(crossing)
            continue
        out_root, passive_root, active_kind = match
        inferred.append({
            "point": point,
            "kind": "inferred-crossing",
            "verified": True,
            "evidence": [{
                "kind": "inferred-feedback-crossing",
                "strokes": crossing["strokes"],
                "active_output": active_kind,
                "passive_pins": len(root_pins.get(passive_root, [])),
            }],
            "message": (
                f"Bare wire crossing at ({point[0]:.1f}, {point[1]:.1f}) was "
                f"connected to the {active_kind} output feedback path; verify "
                "the missing junction dot in review."
            ),
        })
    return inferred, unresolved


# ---------------------------------------------------------------------------
# Label attachment


def join_component_labels(labels):
    """Join split designators and unit suffixes without swallowing prose."""
    runs = []
    for label in labels:
        text = label["text"].strip()
        if not text or len(text) > 30:
            continue
        runs.append({
            "id": label["id"],
            "text": text,
            "x": label["bbox"][0],
            "y": label["bbox"][1],
            "right": label["bbox"][2],
            "top": label["bbox"][3],
        })
    runs.sort(key=lambda run: (run["x"], -run["y"]))
    used = set()
    merged = []
    start_re = re.compile(r"^[RCLDQMUVIGB]|^[a-z]$|^[β\d.+-]")
    for i, run in enumerate(runs):
        if i in used or not start_re.match(run["text"]):
            continue
        used.add(i)
        text = run["text"]
        x, y, right, top = run["x"], run["y"], run["right"], run["top"]
        for _ in range(4):
            candidates = []
            for j, other in enumerate(runs):
                if j in used or other["id"] == run["id"]:
                    continue
                if not (right - 2.5 <= other["x"] <= right + 3.2):
                    continue
                if abs(other["y"] - y) > 4.6 and abs(other["y"] - run["y"]) > 4.6:
                    continue
                if other["right"] <= right + 0.35:
                    continue
                if len(other["text"]) > 4:
                    continue
                if other["right"] - x > 38:
                    continue
                candidates.append((abs(right - other["x"]) + abs(other["y"] - run["y"]) * 0.25, j))
            if not candidates:
                break
            _, j = min(candidates)
            other = runs[j]
            text += other["text"]
            right = max(right, other["right"])
            top = max(top, other["top"])
            used.add(j)
            # A complete reference designator (M1, R2, QA...) must not absorb
            # the next adjacent label (M2, value, polarity word).
            if re.fullmatch(r"[A-Za-z]{1,3}\d{1,4}", text):
                break
        merged.append({"text": text, "bbox": (x, y, right, top)})
    for i, run in enumerate(runs):
        if i not in used:
            merged.append({"text": run["text"], "bbox": (run["x"], run["y"], run["right"], run["top"])})
    # Deduplicate identical text/bbox pairs produced by the join above.
    result = []
    seen = set()
    for item in merged:
        key = (item["text"], tuple(round(v, 1) for v in item["bbox"]))
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _normalize_value(text, kind):
    t = text.strip().replace("Ω", "").replace("Ω", "").replace("µ", "u").replace("μ", "u")
    t = t.replace("ohms", "").replace("Ohm", "").replace("OHM", "").replace("ohm", "")
    t = t.strip()
    if kind == "R":
        m = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*([pnumkKMGT]?)\s*(?:[Oo]hm)?", t)
        if not m:
            return None
        number, prefix = m[1], m[2]
        if not prefix and "." not in number and len(number) == 1:
            # Bare pin/table numbers are not resistor values.
            return None
        if prefix == "M":
            prefix = "meg"
        return number + prefix.lower()
    if kind == "C":
        m = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*([pnumkKMGT]?)\s*F?", t)
        if not m:
            return None
        number, prefix = m[1], m[2]
        if not prefix and "." not in number and len(number) == 1:
            return None
        if prefix == "M":
            prefix = "meg"
        return number + prefix.lower()
    if kind == "L":
        m = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*([pnumkKMGT]?)\s*H?", t)
        if not m:
            return None
        return m[1] + (m[2].lower() if m[2] != "M" else "meg")
    return None


ID_PATTERNS = {
    "R": r"R(?:[A-Za-z]{1,4}\d{0,3}|\d{1,3}[A-Za-z]?)",
    "C": r"C(?:[A-Za-z]{1,4}\d{0,3}|\d{1,3}[A-Za-z]?)",
    "L": r"L(?:[A-Za-z]{1,4}\d{0,3}|\d{1,3}[A-Za-z]?)",
    "D": r"D(?:[A-Za-z]{1,4}\d{0,3}|\d{1,3}[A-Za-z]?)",
    "Q": r"Q(?:[A-Za-z]{1,3}\d{0,3}|\d{1,3}[A-Za-z]?)",
    "M": r"M(?:[A-Za-z]{1,3}\d{0,3}|\d{1,3}[A-Za-z]?)",
    "E": r"(?:U|E|IC|OP)(?:\d{1,3})",
}


def _label_distance(label, bbox, kind):
    cx, cy = _bbox_center(label["bbox"])
    # Measure to component bbox, tolerating label inside/next to bbox.
    return _point_bbox_dist((cx, cy), bbox)


def attach_component_labels(components, labels):
    """Attach unique printed IDs/values; ambiguous labels stay unknown."""
    for component in components:
        component.pop("_value_claims", None)
        component.pop("_ambiguous_value", None)
        component["_printed_id"] = (
            component.get("_printed_id") or component.get("designator")
        )
        component["_printed_value"] = None
    joined = join_component_labels(labels)

    def nearest(item, kind):
        label_box = item["bbox"]
        scored = []
        for ci, component in enumerate(components):
            if component["kind"] != kind:
                continue
            box = component["bbox"]
            dx = max(0.0, box[0] - label_box[2], label_box[0] - box[2])
            dy = max(0.0, box[1] - label_box[3], label_box[1] - box[3])
            dist = math.hypot(dx, dy)
            limit = max(36.0, 1.8 * max(box[2] - box[0], box[3] - box[1]))
            if dist <= limit:
                scored.append((dist, ci, box))
        if not scored:
            return None
        scored.sort(key=lambda row: row[0])
        if len(scored) > 1 and scored[1][0] - scored[0][0] < 2.5:
            return None
        return scored[0][0], scored[0][1]

    # Values require an explicit unit, prefix or decimal point.  Bare pin
    # numbers and course years therefore never become component values.
    value_hits = []
    forced_kind = None
    for item in joined:
        text = item["text"].strip()
        if not re.search(r"\d", text):
            continue
        forced_kind = None
        if "Ω" in text or "Ω" in text or re.search(r"(?i)ohm", text):
            forced_kind = "R"
        elif re.search(r"(?i)F$", text):
            forced_kind = "C"
        elif re.search(r"(?i)H$", text):
            forced_kind = "L"
        elif re.search(r"(?i)[VvAaWw]$", text):
            continue
        candidates = [forced_kind] if forced_kind else ["R", "C", "L"]
        for kind in candidates:
            if kind == "R" and not re.search(r"(?:[kKMGTpnum]|\.\d|\d\.|Ω|Ω|[Oo]hm)", text):
                continue
            if kind == "C" and not re.search(r"(?:[pnumkKMGT]|\.\d|\d\.|F)", text):
                continue
            if kind == "L" and not re.search(r"(?:[pnumkMGT]|\.\d|\d\.|H)", text):
                continue
            value = _normalize_value(text, kind)
            if value is None or value.startswith("-"):
                continue
            near = nearest(item, kind)
            if near is None:
                continue
            dist, ci = near
            value_hits.append((dist, ci, value, kind, item))
    # Resolve values to nearest compatible component, uniquely.
    value_hits.sort(key=lambda row: row[0])
    claimed_values = {}
    ambiguous_values = set()
    for dist, ci, value, kind, item in value_hits:
        # A label almost equally close to another component's kind is ambiguous.
        rival = next(
            (
                row for row in value_hits
                if row[4] is item and row[1] != ci and abs(row[0] - dist) < 2.5
            ),
            None,
        )
        if rival is not None:
            ambiguous_values.update((ci, rival[1]))
            continue
        if ci in ambiguous_values:
            continue
        if ci in claimed_values and claimed_values[ci] != value:
            ambiguous_values.add(ci)
            claimed_values.pop(ci, None)
            continue
        if ci not in claimed_values:
            claimed_values[ci] = value
            item["_claimed_value"] = True
    for ci, component in enumerate(components):
        if ci in ambiguous_values:
            component["_ambiguous_value"] = True
        elif ci in claimed_values:
            component["_printed_value"] = claimed_values[ci]

    # IDs by kind: every candidate must name one unique nearest component.
    id_hits = []
    for label_index, item in enumerate(joined):
        text = item["text"].strip()
        if not text or len(text) > 10:
            continue
        for kind, pattern in ID_PATTERNS.items():
            if re.fullmatch(pattern, text):
                near = nearest(item, kind)
                if near is not None:
                    dist, ci = near
                    id_hits.append((dist, ci, text, kind, label_index))
                break
    # Global greedy assignment: closer labels win their component, so port
    # annotations such as Rout/Rin cannot steal a component from its real
    # designator just because they were iterated first.
    id_hits.sort(key=lambda row: row[0])
    claimed_components = {}
    used_labels = set()
    for dist, ci, text, kind, label_index in id_hits:
        if label_index in used_labels or ci in claimed_components:
            continue
        used_labels.add(label_index)
        claimed_components[ci] = text
    for ci, text in claimed_components.items():
        if not components[ci].get("_printed_id"):
            components[ci]["_printed_id"] = text
    return claimed_components


def _assign_component_names(graph, components, logger=None):
    """Set unique graph component IDs and values after label matching."""
    labels = graph.get("labels_internal", [])
    if labels:
        attach_component_labels(components, labels)
    used_ids = set()
    # Positional ordering mirrors the established trace convention:
    # kind then left-to-right by leftmost pin, then top-to-bottom.
    def order_key(item):
        index, c = item
        kind_rank = {"R": 0, "C": 1, "L": 2, "D": 3, "Q": 4, "M": 5, "E": 6}.get(c["kind"], 9)
        xs = [p["point"][0] for p in c["pins"]] or [c["bbox"][0]]
        ys = [p["point"][1] for p in c["pins"]] or [c["bbox"][3]]
        return (kind_rank, min(xs), -max(ys), c["bbox"][0], -c["bbox"][3])
    serial = Counter()
    assigned_id = {}
    for index, c in sorted(enumerate(components), key=order_key):
        kind = c["kind"]
        printed = c.get("_printed_id")
        if printed:
            printed = printed.replace(" ", "")
            if kind == "E" and printed.upper().startswith(("U", "IC", "OP", "E")):
                serial["E"] += 1
                candidate = f"E{serial['E']}"
                c["designator"] = printed
                if candidate not in used_ids:
                    assigned_id[index] = candidate
                    used_ids.add(candidate)
                    continue
            elif printed.upper().startswith(kind) and printed not in used_ids:
                assigned_id[index] = printed
                used_ids.add(printed)
                continue
        serial[kind] += 1
        candidate = f"{kind}{serial[kind]}"
        while candidate in used_ids:
            serial[kind] += 1
            candidate = f"{kind}{serial[kind]}"
        assigned_id[index] = candidate
        used_ids.add(candidate)
    for index, c in enumerate(components):
        c["id"] = assigned_id[index]
        if c.get("_ambiguous_value"):
            value = "?"
        else:
            value = c.get("_printed_value") or "?"
        if c["kind"] == "E":
            value = c.get("value") if c.get("value") not in (None, "?") else (value if value != "?" else "100k")
        if c["kind"] in ("Q", "M", "D", "V", "I") and c.get("value") not in (None, "?"):
            value = c["value"]
        c["value"] = value
    return assigned_id


# ---------------------------------------------------------------------------
# Figure segmentation and tracing


def segment_figures(geom, *, gap=12.0):
    """Cluster strokes into separate schematic figures without fixed citations."""
    active, fills, labels, glyph_ids = prepare_geometry(geom)
    all_strokes = active + fills
    if not all_strokes:
        return []
    # Ignore obvious page rules in cluster construction; they remain in source.
    page_w = max(float(geom.get("width", 0)), 1.0)
    page_h = max(float(geom.get("height", 0)), 1.0)
    clusterable = []
    for stroke in all_strokes:
        b = stroke["bbox"]
        w, h = b[2] - b[0], b[3] - b[1]
        if (w > 0.78 * page_w and h < 4) or (h > 0.78 * page_h and w < 4):
            continue
        if stroke in fills and w * h < 0.8:
            continue
        clusterable.append(stroke)
    parent = list(range(len(clusterable)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(clusterable)):
        for j in range(i):
            if _bbox_gap(clusterable[i]["bbox"], clusterable[j]["bbox"]) <= gap:
                ri, rj = root(i), root(j)
                if ri != rj:
                    parent[rj] = ri
    groups = defaultdict(list)
    for i, stroke in enumerate(clusterable):
        groups[root(i)].append(stroke)
    figures = []
    for strokes in groups.values():
        strokes.sort(key=lambda s: s["id"])
        if len(strokes) < 2:
            continue
        bbox = _bbox_union([s["bbox"] for s in strokes])
        if bbox[2] - bbox[0] < 6 or bbox[3] - bbox[1] < 6:
            continue
        # Exclude isolated tiny specs/arrowheads that cannot be a figure.
        if len(strokes) < 3 and not any(s["stroked"] for s in strokes):
            continue
        fig_labels = []
        for label in labels:
            center = _bbox_center(label["bbox"])
            if _point_bbox_dist(center, bbox) <= 24:
                fig_labels.append(label)
        figures.append({
            "strokes": strokes,
            "fills": [s for s in strokes if not s.get("stroked")],
            "drawable": [s for s in strokes if s.get("stroked")],
            "labels": fig_labels,
            "bbox": bbox,
            "glyph_ids": glyph_ids,
        })
    figures.sort(key=lambda f: (-f["bbox"][3], f["bbox"][0]))
    return figures


def _net_label(text):
    """Return (normalized-name, kind) for printed net/port labels."""
    s = re.sub(r"\s+", "", str(text or "")).replace("−", "-").replace("–", "-")
    low = s.lower()
    if low in ("gnd", "ground"):
        return "0", "ground"
    if re.fullmatch(r"(?:vcc|vdd|vee|vss|vpos|vneg|v\+|v-)", low):
        return low, "supply"
    numeric = re.fullmatch(r"([+-]?)(\d+(?:\.\d+)?)v(dc)?", low)
    if numeric and (numeric[1] or numeric[3]):
        sign = "p" if numeric[1] != "-" else "n"
        number = numeric[2].replace(".", "_")
        return f"rail_{sign}{number}", "numeric_rail"
    if re.fullmatch(r"v(?:in|out|o|i|s|sig|b|b1|b2|d|g|ref)", low):
        if low in ("vin", "vi"):
            return "vin", "signal"
        if low in ("vout", "vo"):
            return "out", "signal"
        return low, "signal"
    return None


def _find_ports(active, fills, labels, wire_segments, resolver):
    """Find net labels at wire ends and open terminal circles."""
    circles = []
    for fill in fills:
        box = fill["bbox"]
        w, h = box[2] - box[0], box[3] - box[1]
        if 3.0 <= w <= 10.0 and 3.0 <= h <= 10.0 and 0.7 <= w / max(h, 0.1) <= 1.4:
            circles.append(_bbox_center(box))
    for stroke in active:
        if not stroke.get("closed") or not stroke.get("curved"):
            continue
        box = stroke["bbox"]
        w, h = box[2] - box[0], box[3] - box[1]
        if 3.0 <= w <= 10.0 and 3.0 <= h <= 10.0 and 0.7 <= w / max(h, 0.1) <= 1.4:
            circles.append(_bbox_center(box))
    endpoints = []
    for _, a, b in wire_segments:
        endpoints.extend([tuple(a), tuple(b)])
    named = []
    for item in _joined_labels(labels):
        parsed = _net_label(item["text"])
        if parsed is None:
            continue
        name, kind = parsed
        box = item["bbox"]
        center = _bbox_center(box)
        anchor = None
        best = None
        circle_anchor = False
        for circle in circles:
            distance = _point_bbox_dist(circle, box)
            if distance <= 22.0 and (best is None or distance < best):
                best = distance
                anchor = circle
                circle_anchor = True
        if anchor is None:
            for point in endpoints:
                distance = _point_bbox_dist(point, box)
                if distance <= 12.0 and (best is None or distance < best):
                    best = distance
                    anchor = point
        if anchor is None:
            continue
        roots = resolver.roots_at(
            anchor, tol=max(resolver.tol, 6.0 if circle_anchor else 3.0)
        )
        if not roots:
            continue
        named.append({
            "name": name,
            "kind": kind,
            "text": item["text"],
            "point": anchor,
            "roots": set(roots),
            "label_center": center,
        })
    # Merge entries sharing a name (global net labels, e.g. several Vcc ports).
    grouped = {}
    for entry in named:
        key = (entry["name"], entry["kind"])
        if key not in grouped:
            grouped[key] = {**entry, "roots": set(entry["roots"])}
        else:
            grouped[key]["roots"].update(entry["roots"])
    return grouped


def _snap_component_pins(components, wire_segments, min_gap=0.65, max_gap=1.9):
    """Close sub-2pt drawing gaps between component leads and wire ends."""
    for component in components:
        for pin in component.get("pins", []):
            point = (float(pin["point"][0]), float(pin["point"][1]))
            best = None
            for _, a, b in wire_segments:
                v = _sub(b, a)
                length2 = _dot(v, v)
                if length2 < 1e-9:
                    continue
                t = max(0.0, min(1.0, _dot(_sub(point, a), v) / length2))
                foot = (a[0] + t * v[0], a[1] + t * v[1])
                distance = _dist(point, foot)
                if best is None or distance < best[0]:
                    best = (distance, foot)
            if best is not None and min_gap < best[0] <= max_gap:
                pin["point"] = (best[1][0], best[1][1])


def _rebuild_graph_nets(graph):
    nets = {}
    for component in graph.get("components", []):
        for pin in component.get("pins", []):
            name = pin.get("net") or "?"
            entry = nets.setdefault(
                name,
                {"name": name, "pins": [], "ground": name == "0"},
            )
            entry["pins"].append({"component": component["id"], "pin": pin["name"]})
    graph["nets"] = sorted(nets.values(), key=lambda n: (n["name"] != "0", n["name"]))


def _trace_figure(figure, page, fig_index, page_size):
    active = [dict(s) for s in figure["drawable"]]
    # Local ids are unique; use fresh sequential IDs for recognizers.
    for new_id, stroke in enumerate(active):
        stroke["id"] = new_id
    fills = [dict(s) for s in figure["fills"]]
    labels = figure["labels"]
    used = set()
    grounds, g_used = _find_grounds(active, fills)
    used.update(g_used)
    capacitors, c_used = _find_capacitors(active, used)
    used.update(c_used)
    resistors, r_used, leftover_polylines = _find_resistors(active, used)
    used.update(r_used)
    next_id = max((s["id"] for s in active), default=-1) + 1
    for points in leftover_polylines:
        pts = tuple((float(x), float(y)) for x, y in points)
        if len(pts) < 2:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        active.append({
            "id": next_id,
            "points": pts,
            "closed": False,
            "curved": False,
            "filled": False,
            "stroked": True,
            "stroke": None,
            "fill": None,
            "width": 1.0,
            "bbox": (min(xs), min(ys), max(xs), max(ys)),
            "synthetic": "zigzag-lead",
        })
        next_id += 1
    diodes, d_used, diode_leftovers = _find_diodes(active, fills, labels, used)
    used.update(d_used)
    next_id = max((s["id"] for s in active), default=-1) + 1
    for points in diode_leftovers:
        pts = tuple((float(x), float(y)) for x, y in points)
        if len(pts) < 2 or _dist(pts[0], pts[-1]) < 0.3:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        active.append({
            "id": next_id,
            "points": pts,
            "closed": False,
            "curved": False,
            "filled": False,
            "stroked": True,
            "stroke": None,
            "fill": None,
            "width": 1.0,
            "bbox": (min(xs), min(ys), max(xs), max(ys)),
            "synthetic": "diode-lead",
        })
        next_id += 1
    sources, s_used = _find_sources(active, fills, labels, used)
    used.update(s_used)
    bjts, b_used = _find_bjts(active, fills, labels, used)
    used.update(b_used)
    mosfets, m_used = _find_mosfets(active, fills, labels, used)
    used.update(m_used)
    opamps, o_used = _find_opamps(active, fills, labels, used)
    used.update(o_used)
    components = [*resistors, *capacitors, *diodes, *sources, *bjts, *mosfets, *opamps]
    if not components:
        return None, {"reason": "no recognized electrical symbols", "strokes": len(active)}
    # A figure needs at least a two-terminal part or active device + wires.
    if len(components) < 2 and not opamps:
        return None, {"reason": "isolated symbol without a network", "strokes": len(active)}
    wire_segments, wire_strokes = _wire_segments(active, used)
    dots = _junction_dots(fills, active)
    t_points = _t_junctions(wire_segments)
    bridges = _wire_gap_bridges(wire_segments)
    bridge_evidence = {}
    for bridge_index, item in enumerate(bridges):
        synthetic_id = -1000 - bridge_index
        wire_segments.append((synthetic_id, item["p"], item["q"]))
        bridge_evidence[synthetic_id] = item
    _snap_component_pins(components, wire_segments)
    junction_records = [
        {"point": d["point"], "kind": "dot", "verified": True, "evidence": [{"kind": "filled-dot", "stroke": d["stroke"]}]}
        for d in dots
    ] + t_points
    # Build graph shell.
    graph = new_graph(
        page,
        page_size[0],
        page_size[1],
        figure["bbox"],
        figure=f"figure-{fig_index}",
        source={
            "strokes": [
                {
                    "points": [[round(x, 2), round(y, 2)] for x, y in s["points"]],
                    "closed": bool(s.get("closed")),
                    "stroked": bool(s.get("stroked")),
                    "filled": bool(s.get("filled")),
                    "width": s.get("width", 1),
                }
                for s in active
            ],
            "fills": [
                {
                    "points": [[round(x, 2), round(y, 2)] for x, y in s["points"]],
                    "filled": True,
                }
                for s in fills
            ],
            "figure_count_on_page": figure.get("count", 1),
        },
    )
    for wire in wire_strokes:
        pts = []
        for a, b in wire["segments"]:
            if not pts:
                pts.append(a)
            if _dist(pts[-1], a) > 0.4 and _dist(pts[-1], b) <= 0.4:
                pts.append(b)
            else:
                pts.append(b)
        add_wire(
            graph,
            wire["stroke"]["points"],
            evidence=[{"kind": "stroked-wire", "stroke": wire["stroke"]["id"]}],
        )
    for record in junction_records:
        add_junction(
            graph,
            record["point"],
            kind=record["kind"],
            verified=True,
            evidence=record.get("evidence"),
        )
    # Record source labels for SVG/evidence.
    for label in labels:
        add_label(
            graph,
            label["text"],
            label["bbox"],
            role="text",
            confidence=0.95,
        )
    # Label attachment uses the figure's labels.
    graph["labels_internal"] = labels
    figure["count"] = figure.get("count", 1)
    _assign_component_names(graph, components)
    graph.pop("labels_internal", None)

    # Add components to graph (before & after net resolution).
    for component in components:
        c = component
        evidence = list(c.get("evidence") or [])
        for sid in c.get("strokes", []):
            if not any(e.get("stroke") == sid for e in evidence):
                evidence.append({"kind": "stroke", "stroke": sid})
        add_component(
            graph,
            c["id"],
            c["kind"],
            [{"name": p["name"], "point": p["point"]} for p in c["pins"]],
            value=c.get("value", "?"),
            model=c.get("model"),
            subtype=c.get("subtype"),
            orientation=c.get("orientation", 0.0),
            bbox=c.get("bbox"),
            confidence=c.get("confidence", 0.8),
            evidence=evidence,
            extra={"subtype": c.get("subtype")} if c.get("subtype") else None,
        )
        if c.get("designator"):
            graph["components"][-1]["designator"] = c["designator"]
        if not c.get("value") or c.get("value") == "?":
            if c["kind"] in "RCLVIE":
                add_unknown(
                    graph,
                    "missing_value",
                    f"{c['id']} has no printed value; enter it during review.",
                    component=c["id"],
                )

    # Assign nets.  Interior wire crossings stay disconnected unless a dot,
    # T-junction or unambiguous output-feedback inference connects them.
    segments = [((a[0], a[1]), (b[0], b[1])) for _, a, b in wire_segments]
    junction_points = [j["point"] for j in graph["junctions"]]
    ground_points = [g["pin"] for g in grounds]
    inferred_junctions, unresolved_crossings = _inferred_crossing_junctions(
        graph, segments, junction_points, ground_points
    )
    for record in inferred_junctions:
        add_junction(
            graph,
            record["point"],
            kind=record["kind"],
            verified=True,
            evidence=record.get("evidence"),
        )
        add_unknown(
            graph,
            "inferred_junction",
            record["message"],
            points=[record["point"]],
        )
        junction_points.append(record["point"])
    resolver, raw_net, conflicts = resolve_pin_nets(
        graph, segments, junction_points, ground_points, tol=0.65
    )
    if conflicts:
        for conflict in conflicts:
            add_unknown(
                graph,
                "ambiguous_pin_junction",
                f"{conflict['component']} pin touches crossing wires without a verified junction.",
                component=conflict["component"],
                points=[conflict["point"]],
            )

    # Determine semantic node names for the common active-filter topology.
    # Component pin points are already in graph order: resistors, caps, opamps.
    ground_roots = set()
    for anchor in ground_points:
        roots = resolver.roots_at(anchor, tol=max(resolver.tol, 0.85))
        ground_roots.update(roots)
    raw_keys = {}
    for ci, component in enumerate(graph["components"]):
        for pi, pin in enumerate(component["pins"]):
            raw_keys[(ci, pi)] = raw_net[(ci, pi)]
    # Propagate ground naming to pins that are attached to ground anchors.
    ground_keys = {("ground", "0")}
    for key in raw_keys.values():
        if isinstance(key, tuple) and key[0] == "wire" and key[1] in ground_roots:
            ground_keys.add(key)
    # Named net labels at wire ends / terminal circles merge wire islands and
    # provide readable net names (Vcc, Vee, Vin, Vout, VDD...).
    preferred = {}
    ports = _find_ports(active, fills, labels, wire_segments, resolver)
    connected_roots = {
        value[1]
        for value in raw_keys.values()
        if isinstance(value, tuple) and value[0] == "wire"
    }
    for entry in ports.values():
        roots = set(entry["roots"])
        if roots & connected_roots:
            continue
        if entry["kind"] != "signal":
            # Supply labels on unused stubs (op-amp power pins) must never be
            # snapped onto a neighbouring signal wire.
            entry["roots"] = set()
            continue
        # A floating label stub (Vin/Vout marker ending a few points away from
        # the drawn node) names the nearest connected wire node.
        port_points = []
        for index, (a, b) in enumerate(segments):
            if resolver.root(index) in roots:
                port_points.extend([tuple(a), tuple(b)])
        if not port_points:
            port_points = [tuple(entry["point"])]
        best = None
        for index, (a, b) in enumerate(segments):
            root = resolver.root(index)
            if root not in connected_roots:
                continue
            for point in port_points:
                distance = point_segment_distance(point, a, b)
                if best is None or distance < best[0]:
                    best = (distance, root)
        entry["roots"] = {best[1]} if best is not None and best[0] <= 14.0 else set()
    for (name, kind), entry in ports.items():
        canonical = ("ground", "0") if kind == "ground" else ("label", name)
        for root in entry["roots"]:
            for key, value in list(raw_keys.items()):
                if value == ("wire", root):
                    raw_keys[key] = canonical
        if kind == "ground":
            ground_keys.add(canonical)
        else:
            preferred[canonical] = name
    pin_count = Counter(raw_keys.values())
    opamp_rows = [i for i, c in enumerate(graph["components"]) if c["kind"] == "E"]
    config = {
        "source": "",
        "output": "out" if "out" in preferred.values() else "",
        "frequency": "?",
        "amplitude": "?",
    }
    inferred_source = False
    source_point = None
    source_ground_point = ground_points[0] if ground_points else None
    if len(opamp_rows) == 1:
        op_index = opamp_rows[0]
        op = graph["components"][op_index]
        pins = {p["name"]: raw_keys[(op_index, pi)] for pi, p in enumerate(op["pins"])}
        out_key = pins.get("out")
        if out_key is not None and out_key not in ground_keys:
            preferred[out_key] = "out"
            config["output"] = "out"
            opened = [
                key for key, count in pin_count.items()
                if count == 1 and key not in ground_keys and key != out_key
            ]
            if len(opened) == 1:
                src_key = opened[0]
                preferred[src_key] = "vin"
                inferred_source = True
                config["source"] = "V1"
                # Pick a representative wire endpoint for virtual source pin.
                for ci, component in enumerate(graph["components"]):
                    for pi, pin in enumerate(component["pins"]):
                        if raw_keys[(ci, pi)] == src_key:
                            source_point = tuple(pin["point"])
                            break
                    if source_point:
                        break
            elif len(opened) > 1:
                add_unknown(
                    graph,
                    "ambiguous_source",
                    "Several open one-pin nets could be the drive; choose the input source in review.",
                )
        else:
            add_unknown(graph, "missing_output", "Op-amp output net could not be resolved.")
    # Assign names to all nets.
    used_names = set()
    assign_net_names(
        graph,
        raw_keys,
        ground_roots=ground_keys,
        preferred_names=preferred,
        name_prefix="tap",
        reserved=used_names,
    )
    # Explicit rail labels (Vcc, Vdd, Vee, Vss) define named supply nets.  If no
    # source is drawn on that net, keep an explicit placeholder voltage source
    # instead of silently leaving transistors unpowered.
    supply_ids = set()
    for (name, kind), entry in ports.items():
        if kind != "supply" or name == "0":
            continue
        if not any(
            pin.get("net") == name
            for c in graph["components"]
            for pin in c["pins"]
        ):
            # The label only decorates an unused stub (for example an op-amp
            # power pin not modelled by the three-pin E source).  Do not add
            # a dummy supply component to an otherwise complete circuit.
            continue
        if any(
            c["kind"] in ("V", "I")
            and any(pin.get("net") == name for pin in c["pins"])
            for c in graph["components"]
        ):
            continue
        base_id = {"v+": "VPOS", "v-": "VNEG"}.get(name, name.upper())
        base_id = re.sub(r"[^A-Za-z0-9_]", "", base_id) or "VRAIL"
        if not base_id[0].isalpha():
            base_id = "V" + base_id
        component_id = base_id
        serial = 1
        existing_ids = {c["id"] for c in graph["components"]}
        while component_id in existing_ids:
            serial += 1
            component_id = f"{base_id}{serial}"
        anchor = entry["point"]
        add_component(
            graph,
            component_id,
            "V",
            [
                {"name": "a", "point": anchor, "net": name},
                {
                    "name": "b",
                    "point": source_ground_point or anchor,
                    "net": "0",
                },
            ],
            value="?",
            subtype="supply",
            confidence=0.6,
            evidence=[{"kind": "printed_rail_label", "label": entry["text"]}],
        )
        graph["components"][-1]["inferred"] = True
        supply_ids.add(component_id)
        add_unknown(
            graph,
            "inferred_supply",
            f"Supply {component_id} ({entry['text']}) was inferred from a printed rail label; verify its voltage and polarity.",
        )
    if not config["source"]:
        signal_sources = [
            c["id"]
            for c in graph["components"]
            if c["kind"] == "V"
            and c.get("subtype") != "supply"
            and c.get("type") != "supply"
        ]
        if signal_sources:
            config["source"] = signal_sources[0]
    # Electrical sanity checks: impossible active-device wiring and isolated
    # symbols without any connections are rejected instead of emitted.
    for component in graph["components"]:
        if component["kind"] != "E":
            continue
        nets = {pin["name"]: pin.get("net") for pin in component["pins"]}
        if (
            nets.get("out") in (None, "0")
            or nets.get("plus") == nets.get("minus")
        ):
            return None, {"reason": "op-amp pins shorted or grounded", "strokes": len(active)}
    if len(graph["components"]) == 1 and graph["components"][0]["kind"] == "E":
        nets = {pin["name"]: pin.get("net") for pin in graph["components"][0]["pins"]}
        if nets.get("out") not in (nets.get("plus"), nets.get("minus")):
            return None, {"reason": "isolated op-amp without feedback", "strokes": len(active)}
    if inferred_source and source_point:
        # Add inferred voltage source with explicit evidence and pins on source
        # net / nearest ground anchor so graph and SPICE stay in sync.
        add_component(
            graph,
            "V1",
            "V",
            [
                {"name": "a", "point": source_point, "net": "vin"},
                {"name": "b", "point": source_ground_point or source_point, "net": "0"},
            ],
            value="0",
            subtype="inferred_drive",
            confidence=0.55,
            evidence=[{"kind": "inferred_open_port", "point": list(source_point)}],
        )
        graph["components"][-1]["inferred"] = True
        add_unknown(
            graph,
            "inferred_drive",
            "Drive source V1 was inferred from the single open input port; verify its connection and set amplitude/frequency.",
        )
    # Ground symbols recorded as graph nets/evidence.
    for index, ground in enumerate(grounds, 1):
        add_junction(
            graph,
            ground["pin"],
            kind="ground-symbol",
            verified=True,
            evidence=[{"kind": "ground-bars", "strokes": ground["bars"]}],
        )
    # Rebuild pin nets from final names for every component (including added V1).
    graph["wires"] = [
        {
            "points": [[round(a[0], 2), round(a[1], 2)], [round(b[0], 2), round(b[1], 2)]],
            "confidence": 0.8 if sid is not None and sid < 0 else 0.95,
            "evidence": [
                {
                    "kind": "inferred-wire-gap",
                    "strokes": bridge_evidence[sid]["strokes"],
                    "gap": round(bridge_evidence[sid]["gap"], 2),
                }
                if sid is not None and sid < 0
                else {"kind": "wire-segment", "stroke": sid}
            ],
        }
        for sid, a, b in wire_segments
    ]
    _rebuild_graph_nets(graph)
    graph["rows"] = graph_to_rows(graph)
    graph["arrows"] = []
    finalize_graph(graph)
    return {
        "graph": graph,
        "netlist": "\n".join(graph["rows"]),
        "config": config,
        "title": "Vector schematic · figure " + str(fig_index),
        "figure": f"Figure {fig_index}",
        "uncertainties": [
            "Vector trace is a review draft. Check symbol polarity, printed values, sources and probes.",
            *[
                f"{u.get('message', '')}"
                for u in graph.get("unknowns", [])
                if u.get("kind") in ("ambiguous_pin_junction", "ambiguous_source", "missing_output", "inferred_drive")
            ],
        ],
    }, {"components": len(graph["components"]), "wires": len(wire_segments), "grounds": len(grounds)}


def trace_geometry(geom, page=1):
    """Trace all figures on one extracted page geometry."""
    figures = segment_figures(geom)
    results = []
    diagnostics = []
    for index, figure in enumerate(figures, 1):
        figure["count"] = len(figures)
        figure["id"] = f"figure-{index}"
        result, info = _trace_figure(
            figure, page, index, (geom.get("width", 0), geom.get("height", 0))
        )
        if result:
            result["figure"] = f"Figure {index}"
            result["title"] = (
                f"Vector schematic · figure {index}" if len(figures) > 1 else "Vector schematic"
            )
            result["graph"]["figure"]["id"] = f"page-{page}-figure-{index}"
            result["graph"]["figure"]["bbox"] = [round(float(v), 2) for v in figure["bbox"]]
            results.append(result)
            diagnostics.append({"figure": index, "ok": True, **info})
        else:
            diagnostics.append({"figure": index, "ok": False, **info})
    return results, diagnostics


def trace_page(raw, number):
    geom = extract_geometry(raw, number)
    return trace_geometry(geom, page=number)

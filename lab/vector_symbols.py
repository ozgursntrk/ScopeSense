"""Geometry-first symbol recognition helpers for the offline vector engine.

The recognizers in this module work on the shared page-space stroke
dictionaries produced by :mod:`lab.pdf_geometry`.  They deliberately combine
shape evidence with terminal/lead evidence and surrounding context so that
symbols stay recognisable across path directions, mirrors, rotations and
scales while ambiguous triangles or isolated shapes do not become components.
"""

import math
from collections import defaultdict

from .circuit_graph import point_segment_distance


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


def _polyline_length(points):
    return sum(_dist(a, b) for a, b in zip(points, points[1:]))


def _polyline_segments(stroke, *, min_len=1.2):
    pts = stroke["points"]
    for a, b in zip(pts, pts[1:]):
        if _dist(a, b) >= min_len:
            yield a, b


def _straight_axis(a, b, tol=0.12):
    if abs(a[0] - b[0]) <= tol:
        return "v"
    if abs(a[1] - b[1]) <= tol:
        return "h"
    return None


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


def _clean_points(points, tol=0.25):
    clean = []
    for x, y in points:
        p = (float(x), float(y))
        if not clean or _dist(clean[-1], p) > tol:
            clean.append(p)
    return clean


def _remove_collinear(points, *, closed, angle_tol=0.06):
    pts = _clean_points(points)
    if closed and len(pts) > 2 and _dist(pts[0], pts[-1]) <= 0.3:
        pts = pts[:-1]
    if len(pts) <= 2:
        return pts
    changed = True
    while changed and len(pts) > (3 if closed else 2):
        changed = False
        n = len(pts)
        kept = []
        for index, current in enumerate(pts):
            if not closed and index in (0, n - 1):
                kept.append(current)
                continue
            prev = pts[(index - 1) % n]
            nxt = pts[(index + 1) % n]
            v1 = _sub(current, prev)
            v2 = _sub(nxt, current)
            if _length(v1) <= 1e-9 or _length(v2) <= 1e-9:
                changed = True
                continue
            if abs(_cross(_unit(v1), _unit(v2))) <= angle_tol and _dot(v1, v2) >= 0:
                changed = True
                continue
            kept.append(current)
        pts = kept
    return pts


def _point_in_triangle(point, a, b, c):
    s1 = _cross(_sub(b, a), _sub(point, a))
    s2 = _cross(_sub(c, b), _sub(point, b))
    s3 = _cross(_sub(a, c), _sub(point, c))
    return (s1 >= -1e-7 and s2 >= -1e-7 and s3 >= -1e-7) or (
        s1 <= 1e-7 and s2 <= 1e-7 and s3 <= 1e-7
    )


def _segment_intersection(a, b, c, d):
    r = _sub(b, a)
    s = _sub(d, c)
    denom = _cross(r, s)
    if abs(denom) < 1e-9:
        return None
    t = _cross(_sub(c, a), s) / denom
    u = _cross(_sub(c, a), r) / denom
    if -1e-7 <= t <= 1 + 1e-7 and -1e-7 <= u <= 1 + 1e-7:
        return (a[0] + t * r[0], a[1] + t * r[1])
    return None


def _segment_distance(a, b, c, d):
    intersection = _segment_intersection(a, b, c, d)
    if intersection is not None:
        return 0.0
    return min(
        point_segment_distance(a, c, d),
        point_segment_distance(b, c, d),
        point_segment_distance(c, a, b),
        point_segment_distance(d, a, b),
    )


# ---------------------------------------------------------------------------
# Shared straight-line graph for split symbols


def _straight_open_edges(active, excluded):
    edges = []
    for stroke in active:
        if (
            stroke["id"] in excluded
            or stroke.get("closed")
            or stroke.get("curved")
            or stroke.get("filled") and not stroke.get("stroked")
        ):
            continue
        pts = _remove_collinear(stroke["points"], closed=False, angle_tol=0.05)
        if len(pts) != 2:
            continue
        a, b = pts
        if _dist(a, b) < 1.2:
            continue
        edges.append({"a": a, "b": b, "strokes": {stroke["id"]}})
    return edges


def _line_segment_cycles(active, excluded, cycle_len, *, node_tol=0.75, max_cycles=240):
    raw_edges = _straight_open_edges(active, excluded)
    if len(raw_edges) < cycle_len:
        return []
    nodes = []

    def node_for(point):
        for index, existing in enumerate(nodes):
            if _dist(existing, point) <= node_tol:
                return index
        nodes.append(point)
        return len(nodes) - 1

    edges = {}
    next_id = 0
    for raw in raw_edges:
        u, v = node_for(raw["a"]), node_for(raw["b"])
        if u == v:
            continue
        edges[next_id] = {"u": u, "v": v, "strokes": set(raw["strokes"])}
        next_id += 1

    # Contract collinear straight continuations even through T-junction nodes
    # (a lead touching the middle of a split rectangle side).
    merged_steps = 0
    changed = True
    while changed and merged_steps < max(64, len(edges) * 2):
        changed = False
        merged_steps += 1
        adjacency = defaultdict(list)
        for eid, edge in edges.items():
            adjacency[edge["u"]].append(eid)
            adjacency[edge["v"]].append(eid)
        for node, incident in adjacency.items():
            incident = [eid for eid in incident if eid in edges]
            found = False
            for i in range(len(incident)):
                for j in range(i + 1, len(incident)):
                    e1, e2 = edges[incident[i]], edges[incident[j]]
                    o1 = e1["v"] if e1["u"] == node else e1["u"]
                    o2 = e2["v"] if e2["u"] == node else e2["u"]
                    if o1 == node or o2 == node or o1 == o2:
                        continue
                    v1 = _unit(_sub(nodes[o1], nodes[node]))
                    v2 = _unit(_sub(nodes[o2], nodes[node]))
                    if abs(_cross(v1, v2)) <= 0.06 and _dot(v1, v2) < -0.3:
                        strokes = e1["strokes"] | e2["strokes"]
                        del edges[incident[i]]
                        del edges[incident[j]]
                        edges[next_id] = {"u": o1, "v": o2, "strokes": strokes}
                        next_id += 1
                        changed = True
                        found = True
                        break
                if found:
                    break
            if found:
                break

    adjacency = defaultdict(set)
    pair_edge = {}
    for eid, edge in edges.items():
        adjacency[edge["u"]].add(edge["v"])
        adjacency[edge["v"]].add(edge["u"])
        pair_edge[(min(edge["u"], edge["v"]), max(edge["u"], edge["v"]))] = eid

    def strokes_for(ordered):
        ids = set()
        for i, u in enumerate(ordered):
            v = ordered[(i + 1) % len(ordered)]
            eid = pair_edge.get((min(u, v), max(u, v)))
            if eid is None:
                return None
            ids.update(edges[eid]["strokes"])
        return ids

    cycles = []
    seen = set()
    if cycle_len == 3:
        for u in sorted(adjacency):
            neighbours = sorted(v for v in adjacency[u] if v > u)
            for i, v in enumerate(neighbours):
                for w in neighbours[i + 1 :]:
                    if w in adjacency[v] and w in adjacency[u]:
                        key = frozenset((u, v, w))
                        if key in seen:
                            continue
                        ordered = [u, v, w]
                        ids = strokes_for(ordered)
                        if not ids:
                            continue
                        seen.add(key)
                        cycles.append(
                            {
                                "corners": [nodes[index] for index in ordered],
                                "strokes": ids,
                            }
                        )
                        if len(cycles) >= max_cycles:
                            return cycles
    elif cycle_len == 4:
        for u in sorted(adjacency):
            for v in sorted(x for x in adjacency[u] if x > u):
                for w in sorted(x for x in adjacency[v] if x > u and x != u):
                    for x in sorted(
                        y for y in adjacency[w] if y > u and y not in (u, v)
                    ):
                        if x not in adjacency[u]:
                            continue
                        key = frozenset((u, v, w, x))
                        if len(key) != 4 or key in seen:
                            continue
                        ordered = [u, v, w, x]
                        ids = strokes_for(ordered)
                        if not ids:
                            continue
                        seen.add(key)
                        cycles.append(
                            {
                                "corners": [nodes[index] for index in ordered],
                                "strokes": ids,
                            }
                        )
                        if len(cycles) >= max_cycles:
                            return cycles
    return cycles


# ---------------------------------------------------------------------------
# Rectangles and resistors


def rect_corners(stroke):
    """Return a winding-independent rectangle geometry or ``None``."""
    raw = _clean_points(stroke["points"], 0.2)
    if not raw:
        return None
    if len(raw) >= 2 and _dist(raw[0], raw[-1]) <= 0.2:
        core = raw[:-1]
    elif len(raw) == 5 and _dist(raw[0], raw[-1]) <= 0.2:
        core = raw[:4]
    else:
        core = raw if stroke.get("closed") else None
    if core is None:
        return None
    core = _clean_points(core, 0.2)
    if len(core) == 5 and _dist(core[0], core[-1]) <= 0.2:
        core.pop()
    if len(core) != 4:
        return None
    edges = [_sub(core[(i + 1) % 4], core[i]) for i in range(4)]
    lengths = [_length(edge) for edge in edges]
    if any(length < 2.0 for length in lengths):
        return None
    for i in range(4):
        if abs(_dot(_unit(edges[i]), _unit(edges[(i + 1) % 4]))) > 0.14:
            return None
    pair_a = (lengths[0] + lengths[2]) / 2.0
    pair_b = (lengths[1] + lengths[3]) / 2.0
    if pair_a <= pair_b:
        short_len, long_len = pair_a, pair_b
        mid_a = _mul(_add(core[0], core[1]), 0.5)
        mid_b = _mul(_add(core[2], core[3]), 0.5)
    else:
        short_len, long_len = pair_b, pair_a
        mid_a = _mul(_add(core[1], core[2]), 0.5)
        mid_b = _mul(_add(core[3], core[0]), 0.5)
    if short_len < 2.2 or short_len > 55 or long_len > 130:
        return None
    if not 1.55 <= long_len / max(short_len, 1e-9) <= 8.0:
        return None
    axis = _unit(_sub(mid_b, mid_a))
    return {
        "corners": core,
        "mid_a": mid_a,
        "mid_b": mid_b,
        "axis": axis,
        "long": long_len,
        "short": short_len,
    }


def _rect_from_ordered_corners(corners):
    edges = [_sub(corners[(i + 1) % 4], corners[i]) for i in range(4)]
    if any(_length(edge) < 2.0 for edge in edges):
        return None
    for i in range(4):
        if abs(_dot(_unit(edges[i]), _unit(edges[(i + 1) % 4]))) > 0.14:
            return None
    lengths = [_length(edge) for edge in edges]
    if abs(lengths[0] - lengths[2]) > 0.22 * max(lengths[0], lengths[2]):
        return None
    if abs(lengths[1] - lengths[3]) > 0.22 * max(lengths[1], lengths[3]):
        return None
    pair_a = (lengths[0] + lengths[2]) / 2.0
    pair_b = (lengths[1] + lengths[3]) / 2.0
    if pair_a <= pair_b:
        short_len, long_len = pair_a, pair_b
        mid_a = _mul(_add(corners[0], corners[1]), 0.5)
        mid_b = _mul(_add(corners[2], corners[3]), 0.5)
    else:
        short_len, long_len = pair_b, pair_a
        mid_a = _mul(_add(corners[1], corners[2]), 0.5)
        mid_b = _mul(_add(corners[3], corners[0]), 0.5)
    if short_len < 2.2 or short_len > 55 or long_len > 130:
        return None
    if not 1.55 <= long_len / max(short_len, 1e-9) <= 8.0:
        return None
    axis = _unit(_sub(mid_b, mid_a))
    return {
        "corners": corners,
        "mid_a": mid_a,
        "mid_b": mid_b,
        "axis": axis,
        "long": long_len,
        "short": short_len,
    }


def _lead_segments(active, point, outward, *, exclude_ids, used, used_ids, tol=1.1):
    found = []
    for stroke in active:
        sid = stroke["id"]
        if sid in exclude_ids or sid in used or sid in used_ids:
            continue
        if stroke.get("closed") or stroke.get("curved"):
            continue
        for a, b in _polyline_segments(stroke, min_len=0.4):
            for end, far in ((a, b), (b, a)):
                if _dist(end, point) > tol:
                    continue
                direction = _sub(far, end)
                length = _length(direction)
                if length < 0.5:
                    continue
                if _dot(_unit(direction), outward) > 0.3:
                    found.append({"stroke": sid, "end": end, "far": far, "segment": (a, b)})
                    break
            if any(item["stroke"] == sid for item in found):
                break
    return found


def _boundary_contacts_ok(rect, active, rect_strokes, used, used_ids, *, tol=0.8):
    corners = rect["corners"]
    mid_a, mid_b, axis = rect["mid_a"], rect["mid_b"], rect["axis"]
    leeway = max(tol, 0.03 * rect["short"])
    boundaries = [(corners[i], corners[(i + 1) % 4]) for i in range(4)]
    for stroke in active:
        sid = stroke["id"]
        if (
            sid in rect_strokes
            or sid in used
            or sid in used_ids
            or stroke.get("closed")
            or stroke.get("curved")
        ):
            continue
        for a, b in _polyline_segments(stroke, min_len=0.3):
            if min(_segment_distance(a, b, c, d) for c, d in boundaries) > leeway:
                continue
            allowed = False
            for pin, outward in ((mid_a, _mul(axis, -1)), (mid_b, axis)):
                for end, far in ((a, b), (b, a)):
                    if _dist(end, pin) <= max(1.1, leeway):
                        direction = _sub(far, end)
                        if _length(direction) >= 0.5 and _dot(_unit(direction), outward) > 0.3:
                            allowed = True
                            break
                if allowed:
                    break
            if not allowed:
                # A lead may be split into smaller collinear strokes; allow a
                # stub whose endpoint stops near the midpoint before its
                # continuation continues outward.
                for pin, outward in ((mid_a, _mul(axis, -1)), (mid_b, axis)):
                    for end in (a, b):
                        other = b if end is a else a
                        if (
                            _dist(end, pin) <= max(1.1, leeway)
                            and _dot(_sub(other, end), outward) >= -0.1
                        ):
                            allowed = True
                            break
                    if allowed:
                        break
            if not allowed:
                return False
    return True


def _validate_box(rect, active, rect_strokes, used, used_ids):
    axis = rect["axis"]
    leads_a = _lead_segments(
        active,
        rect["mid_a"],
        _mul(axis, -1),
        exclude_ids=rect_strokes,
        used=used,
        used_ids=used_ids,
    )
    leads_b = _lead_segments(
        active,
        rect["mid_b"],
        axis,
        exclude_ids=rect_strokes,
        used=used,
        used_ids=used_ids,
    )
    if not leads_a or not leads_b:
        return False
    return _boundary_contacts_ok(rect, active, rect_strokes, used, used_ids)


def _zigzag_core(points):
    pts = _clean_points(points, 0.25)
    if len(pts) < 6 or len(pts) > 32:
        return None
    p0, p1 = pts[0], pts[-1]
    length = _dist(p0, p1)
    if length < 4.0:
        return None
    u = _unit(_sub(p1, p0))
    ts, ds = [], []
    for point in pts:
        v = _sub(point, p0)
        ts.append(_dot(v, u))
        ds.append(_cross(u, v))
    tol_axis = max(0.55, 0.02 * length)
    if abs(ds[0]) > tol_axis or abs(ds[-1]) > tol_axis:
        return None
    if any(b <= a + 0.05 for a, b in zip(ts, ts[1:])):
        return None
    threshold = max(0.4, 0.02 * length)
    signs = [0 if abs(d) <= threshold else (1 if d > 0 else -1) for d in ds]
    bend_indices = [i for i, sign in enumerate(signs) if sign]
    if len(bend_indices) < 4:
        return None
    if bend_indices[0] == 0 or bend_indices[-1] == len(pts) - 1:
        return None
    bends = [signs[i] for i in bend_indices]
    if any(a == b for a, b in zip(bends, bends[1:])):
        return None
    amps = [abs(ds[i]) for i in bend_indices]
    max_amp = max(amps)
    if max_amp > 0.6 * length or max_amp < max(0.8, 0.03 * length):
        return None
    if min(amps) < 0.55 * max_amp:
        return None
    start = max(i for i in range(0, bend_indices[0] + 1) if signs[i] == 0)
    end = min(i for i in range(bend_indices[-1], len(pts)) if signs[i] == 0)
    body = pts[start : end + 1]
    if len(body) < 6 or len(set(body)) < len(body) - 1:
        return None
    if _dist(body[0], body[-1]) < 4.0:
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
    pts = [(float(x), float(y)) for x, y in points]
    if len(pts) < 6:
        return None
    best = None
    best_key = None
    max_slice = min(len(pts), 28)
    for i in range(len(pts)):
        for j in range(i + 5, min(len(pts), i + max_slice)):
            body = _zigzag_core(pts[i : j + 1])
            if not body:
                continue
            key = (len(body["points"]), body["length"])
            if best_key is None or key > best_key:
                best_key = key
                best = {**body, "start": i + body["start"], "end": i + body["end"]}
    return best


def _terminal_contacts(active, points, *, exclude_ids, used, used_ids, tol=1.15):
    hits = []
    for stroke in active:
        sid = stroke["id"]
        if sid in exclude_ids or sid in used or sid in used_ids:
            continue
        if stroke.get("closed") or stroke.get("curved"):
            continue
        for point in points:
            if any(hit[0] == point for hit in hits):
                continue
            for a, b in _polyline_segments(stroke, min_len=0.3):
                if (
                    point_segment_distance(point, a, b) <= tol
                    or _dist(a, point) <= tol
                    or _dist(b, point) <= tol
                ):
                    hits.append((point, sid))
                    break
            if any(hit[0] == point for hit in hits):
                break
    # Count distinct terminal points, not individual strokes.
    return {hit[0] for hit in hits}


def _split_zigzag_resistors(active, used, used_ids):
    candidates = []
    for stroke in active:
        sid = stroke["id"]
        if (
            sid in used
            or sid in used_ids
            or stroke.get("closed")
            or stroke.get("curved")
            or stroke.get("filled") and not stroke.get("stroked")
        ):
            continue
        pts = _remove_collinear(stroke["points"], closed=False, angle_tol=0.05)
        if len(pts) != 2:
            continue
        a, b = pts
        delta = _sub(b, a)
        if abs(delta[0]) < 0.25 or abs(delta[1]) < 0.25:
            continue
        length = _length(delta)
        if 0.8 <= length <= 55.0:
            candidates.append((stroke, a, b))
    nodes = []

    def node_id(point):
        for index, existing in enumerate(nodes):
            if _dist(point, existing) <= 0.75:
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
        if not 5 <= len(component) <= 61:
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
        simple = _remove_collinear(points, closed=False, angle_tol=0.06)
        if len(simple) < 6:
            continue
        body = _zigzag_core(simple)
        if not body or body["start"] != 0 or body["end"] != len(simple) - 1:
            # Split zigzags normally cover the whole path; allow tiny lead
            # artefacts only when the body still dominates.
            if not body:
                continue
        p0, p1 = simple[0], simple[-1]
        if _dist(p0, p1) < 4.0:
            continue
        strokes = sorted(
            (segments[index][0] for index in component),
            key=lambda item: item["id"],
        )
        stroke_ids = {stroke["id"] for stroke in strokes}
        terminals = _terminal_contacts(
            active, (p0, p1), exclude_ids=stroke_ids, used=used, used_ids=used_ids
        )
        if not terminals:
            continue
        box = _bbox_union([stroke["bbox"] for stroke in strokes])
        found.append(
            {
                "kind": "R",
                "pins": [
                    {"name": "a", "point": p0},
                    {"name": "b", "point": p1},
                ],
                "bbox": box,
                "orientation": math.degrees(math.atan2(p1[1] - p0[1], p1[0] - p0[0])),
                "strokes": [stroke["id"] for stroke in strokes],
                "subtype": "zigzag-chain",
                "confidence": 0.88 if len(terminals) >= 2 else 0.68,
                "evidence": [{"kind": "split-zigzag", "terminals": len(terminals)}],
            }
        )
        found_ids.update(stroke_ids)
    return found, found_ids


def find_resistors(active, used):
    used_ids = set()
    resistors = []
    leftovers = []
    for stroke in active:
        sid = stroke["id"]
        if sid in used or sid in used_ids:
            continue
        if not stroke.get("closed") and not stroke.get("curved"):
            pts = stroke["points"]
            body = find_zigzag_body(pts)
            if body:
                p0, p1 = body["points"][0], body["points"][-1]
                start, end = int(body["start"]), int(body["end"])
                internal_terminals = set()
                if start > 0:
                    internal_terminals.add(p0)
                if end < len(pts) - 1:
                    internal_terminals.add(p1)
                external = _terminal_contacts(
                    active,
                    (p0, p1),
                    exclude_ids={sid},
                    used=used,
                    used_ids=used_ids,
                )
                terminal_count = len(internal_terminals | external)
                if terminal_count == 0:
                    continue
                box = (
                    min(p[0] for p in body["points"]),
                    min(p[1] for p in body["points"]),
                    max(p[0] for p in body["points"]),
                    max(p[1] for p in body["points"]),
                )
                used_ids.add(sid)
                resistors.append(
                    {
                        "kind": "R",
                        "pins": [{"name": "a", "point": p0}, {"name": "b", "point": p1}],
                        "bbox": box,
                        "orientation": body["angle"],
                        "strokes": [sid],
                        "subtype": "zigzag",
                        "confidence": 0.9 if terminal_count >= 2 else 0.68,
                        "evidence": [{"kind": "zigzag", "terminals": terminal_count}],
                    }
                )
                for piece in (pts[: start + 1], pts[end:]):
                    if len(piece) >= 2 and _polyline_length(piece) > 0.4:
                        leftovers.append(list(piece))
                continue

    # Single closed rectangle paths in every winding.
    for stroke in active:
        sid = stroke["id"]
        if sid in used or sid in used_ids or stroke.get("curved"):
            continue
        if not stroke.get("closed") and len(stroke["points"]) not in (4, 5):
            continue
        rect = rect_corners(stroke)
        if not rect:
            continue
        if not _validate_box(rect, active, {sid}, used, used_ids):
            continue
        used_ids.add(sid)
        resistors.append(_box_resistor(rect, [sid], confidence=0.86))

    # Rectangles drawn as open edges, optionally split into collinear stubs.
    for cycle in _line_segment_cycles(active, used | used_ids, 4):
        rect = _rect_from_ordered_corners(cycle["corners"])
        if not rect:
            continue
        if not _validate_box(rect, active, cycle["strokes"], used, used_ids):
            continue
        used_ids.update(cycle["strokes"])
        resistors.append(_box_resistor(rect, sorted(cycle["strokes"]), confidence=0.84))

    chain_resistors, chain_used = _split_zigzag_resistors(active, used, used_ids)
    resistors.extend(chain_resistors)
    used_ids.update(chain_used)
    return resistors, used_ids, leftovers


def _box_resistor(rect, strokes, *, confidence):
    xs = [point[0] for point in rect["corners"]]
    ys = [point[1] for point in rect["corners"]]
    return {
        "kind": "R",
        "pins": [
            {"name": "a", "point": rect["mid_a"]},
            {"name": "b", "point": rect["mid_b"]},
        ],
        "bbox": (min(xs), min(ys), max(xs), max(ys)),
        "orientation": math.degrees(math.atan2(rect["axis"][1], rect["axis"][0])),
        "strokes": list(strokes),
        "subtype": "box",
        "confidence": confidence,
        "evidence": [{"kind": "box-edges", "strokes": list(strokes)}],
    }


# ---------------------------------------------------------------------------
# Triangles: shared decomposition and context evidence


def _triangle_candidates(active, excluded, fills=()):
    candidates = []
    seen = {}
    for stroke in active:
        sid = stroke["id"]
        if sid in excluded or stroke.get("curved"):
            continue
        raw_points = list(stroke.get("points") or ())
        geometrically_closed = bool(stroke.get("closed"))
        if (
            not geometrically_closed
            and len(raw_points) >= 4
            and _dist(raw_points[0], raw_points[-1]) <= 0.6
        ):
            # Some PDF exporters emit a filled+stroked polygon without a close
            # operator even though it returns to its first vertex.
            geometrically_closed = True
        if not geometrically_closed:
            continue
        pts = _remove_collinear(raw_points, closed=True, angle_tol=0.08)
        if len(pts) != 3:
            continue
        area = abs(_cross(_sub(pts[1], pts[0]), _sub(pts[2], pts[0]))) / 2.0
        if area < 1.5:
            continue
        key = tuple(sorted((round(p[0], 1), round(p[1], 1)) for p in pts))
        if key in seen:
            # Overlapping duplicate redraws belong to the same candidate;
            # otherwise they look like extra terminal contacts to the shape
            # analyser.
            seen[key]["strokes"].add(sid)
            continue
        candidate = {
            "vertices": pts,
            "strokes": {sid},
            "bbox": stroke["bbox"],
            "source": "closed",
        }
        seen[key] = candidate
        candidates.append(candidate)
    # Filled-only triangles (no stroked outline) are common in exported
    # schematics for diodes, ground and op-amp bodies.
    for fill in fills:
        sid = fill.get("id")
        if sid in excluded or fill.get("stroked"):
            continue
        pts = [tuple(point) for point in fill.get("points", ())]
        if len(pts) < 3:
            continue
        pts = _remove_collinear(pts, closed=True, angle_tol=0.08)
        if len(pts) != 3:
            continue
        area = abs(_cross(_sub(pts[1], pts[0]), _sub(pts[2], pts[0]))) / 2.0
        if area < 1.5:
            continue
        key = tuple(sorted((round(p[0], 1), round(p[1], 1)) for p in pts))
        if key in seen:
            seen[key]["strokes"].add(sid)
            continue
        candidate = {
            "vertices": pts,
            "strokes": {sid},
            "bbox": fill["bbox"],
            "source": "filled",
        }
        seen[key] = candidate
        candidates.append(candidate)
    for cycle in _line_segment_cycles(active, excluded, 3):
        corners = _remove_collinear(cycle["corners"], closed=True, angle_tol=0.08)
        if len(corners) != 3:
            continue
        area = abs(_cross(_sub(corners[1], corners[0]), _sub(corners[2], corners[0]))) / 2.0
        if area < 1.5:
            continue
        key = tuple(sorted((round(p[0], 1), round(p[1], 1)) for p in corners))
        if key in seen:
            seen[key]["strokes"].update(cycle["strokes"])
            continue
        boxes = [
            stroke["bbox"]
            for stroke in active
            if stroke["id"] in cycle["strokes"]
        ]
        candidate = {
            "vertices": corners,
            "strokes": set(cycle["strokes"]),
            "bbox": _bbox_union(boxes),
            "source": "split",
        }
        seen[key] = candidate
        candidates.append(candidate)
    return candidates


def _triangle_options(vertices):
    options = []
    for apex_index in range(3):
        apex = vertices[apex_index]
        base = [vertices[i] for i in range(3) if i != apex_index]
        base_a, base_b = base[0], base[1]
        base_len = _dist(base_a, base_b)
        if base_len < 3.0 or base_len > 90.0:
            continue
        height = point_segment_distance(apex, base_a, base_b)
        if height < 1.5 or height > 70.0:
            continue
        if base_len > 4.2 * height or height > 3.2 * base_len:
            continue
        side_a = _dist(base_a, apex)
        side_b = _dist(base_b, apex)
        if abs(side_a - side_b) > 0.34 * max(side_a, side_b, 1.0):
            continue
        base_mid = _mul(_add(base_a, base_b), 0.5)
        axis = _unit(_sub(apex, base_mid))
        if _length(axis) < 0.5:
            continue
        base_dir = _unit(_sub(base_b, base_a))
        options.append(
            {
                "apex": apex,
                "base_a": base_a,
                "base_b": base_b,
                "base_mid": base_mid,
                "base_len": base_len,
                "height": height,
                "axis": axis,
                "base_dir": base_dir,
            }
        )
    return options


def _merge_intervals(intervals, gap):
    if not intervals:
        return []
    intervals = sorted(intervals, key=lambda item: item[0])
    merged = []
    for lo, hi, sid, seg_len in intervals:
        if not merged or lo > merged[-1][1] + gap:
            merged.append([lo, hi, {sid}, seg_len])
        else:
            merged[-1][1] = max(merged[-1][1], hi)
            merged[-1][2].add(sid)
            merged[-1][3] += seg_len
    return merged


def _triangle_analysis(active, candidate, option, blocked_ids):
    vertices = candidate["vertices"]
    base_a, base_b = option["base_a"], option["base_b"]
    apex, base_mid = option["apex"], option["base_mid"]
    base_len = option["base_len"]
    axis, base_dir = option["axis"], option["base_dir"]
    contact_tol = max(0.95, 0.045 * base_len)
    bar_tol = max(1.35, 0.08 * base_len)

    others = [
        stroke
        for stroke in active
        if stroke["id"] not in blocked_ids and stroke["id"] not in candidate["strokes"]
    ]

    internal_glyphs = set()
    for stroke in others:
        if stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke["points"]
        if len(pts) < 2:
            continue
        seg_len = _dist(pts[0], pts[-1])
        if not (0.02 * base_len <= seg_len <= 0.42 * base_len):
            continue
        if _point_in_triangle(pts[0], *vertices) and _point_in_triangle(
            pts[-1], *vertices
        ):
            internal_glyphs.add(stroke["id"])

    bar_intervals = []
    for stroke in others:
        if stroke.get("closed") or stroke.get("curved"):
            continue
        for a, b in _polyline_segments(stroke, min_len=0.3):
            seg_len = _dist(a, b)
            if seg_len < 0.3:
                continue
            seg_dir = _unit(_sub(b, a))
            if abs(_dot(seg_dir, axis)) > 0.35:
                continue
            proj_a = _dot(_sub(a, apex), axis)
            proj_b = _dot(_sub(b, apex), axis)
            if max(abs(proj_a), abs(proj_b)) > bar_tol:
                continue
            along_a = _dot(_sub(a, apex), base_dir)
            along_b = _dot(_sub(b, apex), base_dir)
            lo, hi = sorted((along_a, along_b))
            bar_intervals.append((lo, hi, stroke["id"], seg_len))

    merged_bars = _merge_intervals(bar_intervals, gap=max(0.9, 0.055 * base_len))
    best_bar = None
    for lo, hi, sids, merged_len in merged_bars:
        # Overlapping duplicate strokes are common in exported figures (and
        # split bar pieces may sum longer than the span); measure the actual
        # bar extent so duplicate redraws do not inflate it out of range.
        span = hi - lo
        center = (lo + hi) / 2.0
        if not (0.55 * base_len <= span <= 1.8 * base_len):
            continue
        if abs(center) > max(1.5, 0.22 * base_len):
            continue
        if lo > bar_tol or hi < -bar_tol:
            continue
        if best_bar is None or span > best_bar["span"]:
            best_bar = {
                "strokes": sids,
                "span": span,
                "lo": lo,
                "hi": hi,
                "touches_apex": lo - bar_tol <= 0 <= hi + bar_tol,
            }
    bar_ids = best_bar["strokes"] if best_bar else set()

    base_contacts = []
    apex_contacts = set()
    for stroke in others:
        if stroke.get("closed") or stroke.get("curved"):
            continue
        sid = stroke["id"]
        for a, b in _polyline_segments(stroke, min_len=0.2):
            # Base contact point(s).
            candidates = []
            for pt in (a, b):
                if point_segment_distance(pt, base_a, base_b) <= contact_tol:
                    candidates.append((pt, True))
            for pt in (base_a, base_b):
                if point_segment_distance(pt, a, b) <= contact_tol:
                    candidates.append((pt, False))
            intersection = _segment_intersection(a, b, base_a, base_b)
            if intersection is not None:
                candidates.append((intersection, False))
            if candidates:
                # Keep the closest contact to the base segment.
                cp, endpoint_near = min(
                    candidates,
                    key=lambda item: point_segment_distance(item[0], base_a, base_b),
                )
                outward = False
                for end, far in ((a, b), (b, a)):
                    if _dist(end, cp) > contact_tol * 1.5 and _dist(end, base_mid) > contact_tol * 1.5:
                        continue
                    direction = _sub(far, end)
                    if (
                        _length(direction) >= 0.5
                        and _dot(_unit(direction), _mul(axis, -1)) > 0.3
                        and _dot(_sub(far, base_mid), _mul(axis, -1)) > 0.1
                    ):
                        outward = True
                        break
                base_contacts.append(
                    {
                        "point": cp,
                        "stroke": sid,
                        "endpoint_near": endpoint_near,
                        "outward": outward,
                    }
                )
            # Apex contact.
            if (
                point_segment_distance(apex, a, b) <= contact_tol
                or _dist(a, apex) <= contact_tol
                or _dist(b, apex) <= contact_tol
            ):
                apex_contacts.add(sid)

    # Cluster base contacts by location.
    clusters = []
    for contact in base_contacts:
        for cluster in clusters:
            if _dist(cluster["point"], contact["point"]) <= max(1.4, 0.07 * base_len):
                cluster["items"].append(contact)
                break
        else:
            clusters.append(
                {
                    "point": contact["point"],
                    "items": [contact],
                }
            )
    clustered_contacts = []
    for cluster in clusters:
        point = cluster["point"]
        along = _dot(_sub(point, base_a), base_dir)
        near_mid = abs(along - base_len / 2.0) <= max(1.25, 0.16 * base_len)
        outward = any(item["outward"] for item in cluster["items"])
        endpoint_near = any(item["endpoint_near"] for item in cluster["items"])
        clustered_contacts.append(
            {
                "point": point,
                "near_mid": near_mid,
                "outward": outward,
                "endpoint_near": endpoint_near,
                "strokes": {item["stroke"] for item in cluster["items"]},
            }
        )

    apex_nonbar = apex_contacts - bar_ids
    if best_bar and best_bar["touches_apex"]:
        apex_nonbar = apex_nonbar - bar_ids
    looks_opamp = bool(internal_glyphs) or len(clustered_contacts) >= 2
    looks_diode = (
        bool(best_bar)
        and not internal_glyphs
        and len(clustered_contacts) == 1
        and clustered_contacts[0]["near_mid"]
        and (bool(apex_nonbar) or bool(best_bar and best_bar["touches_apex"]))
    )
    looks_ground = (
        not best_bar
        and not internal_glyphs
        and not apex_contacts
        and len(clustered_contacts) == 1
        and clustered_contacts[0]["near_mid"]
        and clustered_contacts[0]["outward"]
    )
    return {
        "bar": best_bar,
        "bar_ids": bar_ids,
        "base_contacts": clustered_contacts,
        "apex_contacts": apex_contacts,
        "apex_nonbar": apex_nonbar,
        "internal_glyphs": internal_glyphs,
        "looks_opamp": looks_opamp,
        "looks_diode": looks_diode,
        "looks_ground": looks_ground,
    }


# ---------------------------------------------------------------------------
# Grounds


def _bar_candidates(active, min_len=1.2):
    candidates = []
    for stroke in active:
        pts = stroke["points"]
        if len(pts) != 2 or stroke.get("closed") or stroke.get("curved"):
            continue
        a, b = pts
        axis = _straight_axis(a, b)
        if not axis:
            continue
        length = _dist(a, b)
        if not min_len <= length <= 90.0:
            continue
        mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
        candidates.append(
            {
                "stroke": stroke["id"],
                "axis": axis,
                "a": a,
                "b": b,
                "len": length,
                "mid": mid,
                "dir": _unit(_sub(b, a)),
            }
        )
    return candidates


def _find_stem(active, bar, used_ids, side, exclude_ids=()):
    axis = bar["axis"]
    perp_idx = 1 if axis == "h" else 0
    tol = max(0.9, 0.025 * bar["len"])
    best = None
    best_reach = 0.0
    for other in active:
        if (
            other["id"] in used_ids
            or other["id"] in exclude_ids
            or other["id"] == bar["stroke"]
            or other.get("closed")
            or other.get("curved")
        ):
            continue
        pts = other["points"]
        if len(pts) > 6:
            continue
        for a, b in _polyline_segments(other, min_len=0.3):
            for end, far in ((a, b), (b, a)):
                if _dist(end, bar["mid"]) > tol:
                    continue
                delta = far[perp_idx] - end[perp_idx]
                reach = abs(far[perp_idx] - bar["mid"][perp_idx])
                along_idx = 0 if axis == "h" else 1
                along = abs(far[along_idx] - bar["mid"][along_idx])
                if (
                    delta * side < -0.4
                    and reach > 0.7
                    and along <= max(1.6, 0.28 * bar["len"])
                    and reach > best_reach
                ):
                    best = (other["id"], end, far)
                    best_reach = reach
    return best


def _find_fork_ground(active, candidates, used_ids):
    grounds = []
    for bar in sorted(candidates, key=lambda item: -item["len"]):
        if bar["stroke"] in used_ids:
            continue
        axis = bar["axis"]
        perp_idx = 1 if axis == "h" else 0
        tol = max(0.9, 0.04 * bar["len"])
        for side in (-1, 1):
            stem = _find_stem(active, bar, used_ids, side)
            if not stem:
                continue
            teeth = []
            other_contacts = 0
            for other in active:
                if (
                    other["id"] in used_ids
                    or other["id"] == bar["stroke"]
                    or other["id"] == stem[0]
                    or other.get("closed")
                    or other.get("curved")
                ):
                    continue
                for a, b in _polyline_segments(other, min_len=0.3):
                    if abs(_dot(_unit(_sub(b, a)), bar["dir"])) > 0.28:
                        continue
                    end = None
                    far = None
                    for point, other_point in ((a, b), (b, a)):
                        if point_segment_distance(point, bar["a"], bar["b"]) <= tol:
                            end, far = point, other_point
                            break
                    if end is None:
                        if point_segment_distance(a, bar["a"], bar["b"]) <= tol or point_segment_distance(b, bar["a"], bar["b"]) <= tol:
                            other_contacts += 1
                        continue
                    offset = _dot(_sub(end, bar["mid"]), bar["dir"])
                    vertical_delta = far[perp_idx] - end[perp_idx]
                    tooth_len = _dist(end, far)
                    if (
                        abs(offset) <= 0.48 * bar["len"]
                        and vertical_delta * side > 0.8
                        and 0.08 * bar["len"] <= tooth_len <= 0.8 * bar["len"]
                    ):
                        teeth.append((other["id"], end, far, offset, tooth_len))
                    else:
                        other_contacts += 1
            if len(teeth) != 3 or other_contacts:
                continue
            offsets = sorted(item[3] for item in teeth)
            if min(offsets) > -0.05 * bar["len"] or max(offsets) < 0.05 * bar["len"]:
                continue
            tooth_lengths = [item[4] for item in teeth]
            if max(tooth_lengths) > 1.9 * max(min(tooth_lengths), 0.1):
                continue
            # Fork teeth should end free; a branch that continues elsewhere is
            # a circuit wire junction rather than a ground symbol.
            tooth_ids = {item[0] for item in teeth}
            endpoints = [item[2] for item in teeth]
            free = True
            for other in active:
                if (
                    other["id"] in used_ids
                    or other["id"] in tooth_ids
                    or other["id"] == bar["stroke"]
                ):
                    continue
                if other.get("closed") or other.get("curved"):
                    continue
                for a, b in _polyline_segments(other, min_len=0.3):
                    for endpoint in endpoints:
                        if point_segment_distance(endpoint, a, b) <= tol:
                            free = False
                            break
                    if not free:
                        break
                if not free:
                    break
            if not free:
                continue
            used_ids.add(bar["stroke"])
            used_ids.update(tooth_ids)
            grounds.append(
                {
                    "stroke": bar["stroke"],
                    "bars": [bar["stroke"], *sorted(tooth_ids)],
                    "pin": bar["mid"],
                    "stem": stem,
                    "bbox": _bbox_union(
                        [bar_bbox(bar)] + [s["bbox"] for s in active if s["id"] in tooth_ids]
                    ),
                    "confidence": 0.82,
                    "subtype": "fork",
                }
            )
            break
    return grounds


def bar_bbox(bar):
    return (
        min(bar["a"][0], bar["b"][0]),
        min(bar["a"][1], bar["b"][1]),
        max(bar["a"][0], bar["b"][0]),
        max(bar["a"][1], bar["b"][1]),
    )


def _bbox_bbox_distance(a, b):
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def _triangle_supply_label(cbox, base_len, labels):
    """Return parsed supply-rail label if an open triangle is clearly a power port.

    Unlabeled open triangles remain ground symbols (preserving rotated/inverted
    ground triangles).  When a supply rail label (VDD/VCC/VEE/+12V/V+...) sits
    uniquely nearest to the triangle — and no ground label is closer or tied —
    the triangle is a power-port symbol rather than ground.
    """
    if not labels:
        return None
    from . import vector_ports

    max_dist = max(18.0, 1.5 * base_len)
    best_supply = None
    best_ground = None
    for item in labels:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        parsed = vector_ports.parse_port_label(text)
        if parsed is None:
            continue
        kind = parsed.get("kind")
        if kind not in ("supply", "numeric_rail", "ground"):
            continue
        lbox = item.get("bbox")
        if not lbox or len(lbox) != 4:
            continue
        dist = _bbox_bbox_distance(cbox, lbox)
        if dist > max_dist:
            continue
        if kind == "ground":
            if best_ground is None or dist < best_ground[0]:
                best_ground = (dist, text, parsed)
        else:
            if best_supply is None or dist < best_supply[0]:
                best_supply = (dist, text, parsed)
    if best_supply is None:
        return None
    if best_ground is not None and best_ground[0] <= best_supply[0] + 2.0:
        return None
    return {
        "distance": best_supply[0],
        "text": best_supply[1],
        "parsed": best_supply[2],
    }


def find_grounds(active, fills, labels=None, *, supply_ports=None):
    used_ids = set()
    grounds = []
    candidates = _bar_candidates(active)
    # Stacked parallel bars of decreasing width with a stem at the wide bar.
    for bar in sorted(candidates, key=lambda item: -item["len"]):
        if bar["stroke"] in used_ids:
            continue
        axis = bar["axis"]
        perp_idx = 1 if axis == "h" else 0
        along_idx = 0 if axis == "h" else 1
        stack = None
        for side in (-1, 1):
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
                if gap > max(0.58 * bar["len"], 6.0):
                    continue
                along = abs(other["mid"][along_idx] - bar["mid"][along_idx])
                if along > max(1.2, 0.14 * bar["len"]):
                    continue
                signed.append((gap, other))
            signed.sort(key=lambda item: item[0])
            last_len = bar["len"]
            last_gap = 0.0
            gap_tol = max(0.25, 0.015 * bar["len"])
            for gap, other in signed:
                if gap <= last_gap + gap_tol:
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
        side, accepted = stack
        stem = _find_stem(active, bar, used_ids, side)
        if not stem:
            continue
        used_ids.add(bar["stroke"])
        for other in accepted:
            used_ids.add(other["stroke"])
        grounds.append(
            {
                "stroke": bar["stroke"],
                "bars": [bar["stroke"], *[other["stroke"] for other in accepted]],
                "pin": bar["mid"],
                "stem": stem,
                "bbox": _bbox_union(
                    [bar_bbox(bar)] + [bar_bbox(other) for other in accepted]
                ),
                "confidence": 0.92,
                "subtype": "bars",
            }
        )

    grounds.extend(_find_fork_ground(active, candidates, used_ids))

    # Open triangle ground: one stem at the base midpoint, a free apex and no
    # cathode bar / input attachments belonging to a diode or op-amp.
    for candidate in _triangle_candidates(active, used_ids, fills):
        if candidate["strokes"] & used_ids:
            continue
        cbox = candidate.get("bbox")
        min_tri_size = 8.0 if candidate.get("source") == "filled" else 6.0
        if not cbox or max(cbox[2] - cbox[0], cbox[3] - cbox[1]) < min_tri_size:
            # Tiny filled arrowheads and glyph triangles are not ground symbols;
            # compact stroked open-triangle ground/supply symbols can be ~6.5-8.5 pt.
            continue
        blocked = used_ids | candidate["strokes"]
        accepted = False
        for option in _triangle_options(candidate["vertices"]):
            # Narrow filled arrowheads (e.g. probe pointers, height/base >= 1.2)
            # are not ground triangles; broad filled ground triangles stay below
            # ~1.15 while stroked ground triangles keep reasonable proportions.
            ratio = option["height"] / max(option["base_len"], 1e-9)
            is_filled = candidate.get("source") == "filled"
            min_ratio = 0.55 if is_filled else 0.25
            max_ratio = 1.15 if is_filled else 1.55
            if not min_ratio <= ratio <= max_ratio:
                continue
            analysis = _triangle_analysis(active, candidate, option, blocked)
            if not analysis["looks_ground"]:
                continue
            contact = analysis["base_contacts"][0]
            stem_ids = contact["strokes"] - candidate["strokes"]
            stem = None
            for stroke in active:
                if stroke["id"] in stem_ids:
                    stem = (stroke["id"], option["base_mid"], option["base_mid"])
                    break
            if not analysis["looks_opamp"]:
                supply_match = _triangle_supply_label(cbox, option["base_len"], labels)
                if supply_match is not None:
                    # Open-triangle power port (e.g. VDD/VCC/VEE/+12V): consume
                    # triangle outline strokes so they do not become wires, keep
                    # the stem intact, and record the port anchor for vector_ports.
                    used_ids.update(candidate["strokes"])
                    if supply_ports is not None:
                        supply_ports.append(
                            {
                                "pin": option["base_mid"],
                                "apex": option["apex"],
                                "bbox": cbox,
                                "base_len": option["base_len"],
                                "strokes": sorted(candidate["strokes"]),
                                "label": supply_match["text"],
                                "parsed": supply_match["parsed"],
                            }
                        )
                    accepted = True
                    break
                used_ids.update(candidate["strokes"])
                grounds.append(
                    {
                        "stroke": min(candidate["strokes"]),
                        "bars": sorted(candidate["strokes"]),
                        "pin": option["base_mid"],
                        "stem": stem,
                        "bbox": candidate["bbox"],
                        "confidence": 0.86 if candidate["source"] == "closed" else 0.82,
                        "subtype": "triangle",
                    }
                )
                accepted = True
                break
        if accepted:
            continue
    return grounds, used_ids


# ---------------------------------------------------------------------------
# Diodes


# ---------------------------------------------------------------------------
# Inductors


def _arc_profile(points, tol):
    """Return baseline endpoints, peak count and peak side for a curved arc."""
    if len(points) < 3:
        return None
    a, b = points[0], points[-1]
    chord = _sub(b, a)
    length = _length(chord)
    if length < 3.0:
        return None
    u = _unit(chord)
    n = (-u[1], u[0])
    ts = [_dot(_sub(point, a), u) for point in points]
    ds = [_dot(_sub(point, a), n) for point in points]
    if min(ts) < -0.35 * length or max(ts) > 1.35 * length:
        return None
    max_abs = max(abs(value) for value in ds)
    if max_abs < 1.2 or max_abs > 2.4 * length:
        return None
    if min(ds) < -tol and max(ds) > tol:
        # Inflected or S-shaped stroke is not a one-sided coil hump.
        return None
    sign = 1 if sum(ds) >= 0 else -1
    signed = [value * sign for value in ds]
    threshold = 0.45 * max_abs
    bumps = 0
    inside = False
    for value in signed:
        if value >= threshold and not inside:
            bumps += 1
            inside = True
        elif value < threshold * 0.65:
            inside = False
    peak_index = max(range(len(points)), key=lambda index: abs(ds[index]))
    return {
        "a": a,
        "b": b,
        "length": length,
        "peak": points[peak_index],
        "bumps": bumps,
        "max_height": max_abs,
        "direction": u,
        "side": sign,
    }


def find_inductors(active, used):
    """Recognise coil inductors drawn as 3-6 consecutive curved humps."""
    inductors = []
    used_ids = set()
    arcs = []
    direct = []
    for stroke in active:
        if stroke["id"] in used or stroke["id"] in used_ids:
            continue
        if not stroke.get("curved") or stroke.get("closed"):
            continue
        points = [tuple(point) for point in stroke["points"]]
        if not 4 <= len(points) <= 90:
            continue
        profile = _arc_profile(
            points, tol=max(0.35, 0.04 * _dist(points[0], points[-1]))
        )
        if profile is None:
            continue
        # Multi-bump continuous path (a single curved polyline for the coil).
        if profile["bumps"] >= 3:
            length = profile["length"]
            if 6.0 <= length <= 140.0:
                direct.append((stroke, profile, points))
        elif profile["bumps"] == 1:
            # A single arch is a coil candidate only when it is chained with
            # neighbours.  Skip near-circles that are flattened source curves.
            if 4.0 <= profile["length"] <= 36.0:
                profile["stroke"] = stroke
                profile["points"] = points
                arcs.append(profile)

    for stroke, profile, points in direct:
        pins = [profile["a"], profile["b"]]
        inductors.append(
            {
                "kind": "L",
                "pins": [
                    {"name": "a", "point": pins[0]},
                    {"name": "b", "point": pins[1]},
                ],
                "bbox": stroke["bbox"],
                "orientation": math.degrees(
                    math.atan2(
                        pins[1][1] - pins[0][1],
                        pins[1][0] - pins[0][0],
                    )
                ),
                "strokes": [stroke["id"]],
                "subtype": "coil",
                "confidence": 0.86,
                "evidence": [
                    {"kind": "inductor-coil", "bumps": profile["bumps"]}
                ],
            }
        )
        used_ids.add(stroke["id"])

    # Chain separate single-hump strokes into a 3-6 arc coil.  The seed arc can
    # be any stroke in the drawn order, so extend at both ends of the chain.
    remaining = [arc for arc in arcs if arc["stroke"]["id"] not in used_ids]
    while remaining:
        seed = remaining.pop(0)
        chain = [seed]
        chain_start = seed["a"]
        chain_end = seed["b"]
        chain_dir = _unit(_sub(chain_end, chain_start))
        chain_side = seed["side"]
        reference_len = seed["length"]
        while len(chain) < 6:
            best = None
            for index, arc in enumerate(remaining):
                tol = max(1.8, 0.28 * min(reference_len, arc["length"]))
                if not 0.55 <= arc["length"] / max(reference_len, 0.1) <= 1.8:
                    continue
                # Append at the end of the growing chain.
                for first, second in (
                    (arc["a"], arc["b"]),
                    (arc["b"], arc["a"]),
                ):
                    touch = _dist(chain_end, first)
                    if touch > tol:
                        continue
                    direction = _unit(_sub(second, chain_end))
                    if _dot(direction, chain_dir) < 0.65:
                        continue
                    side = (
                        1
                        if _cross(chain_dir, _sub(arc["peak"], chain_end)) >= 0
                        else -1
                    )
                    if side != chain_side:
                        continue
                    new_delta = abs(
                        _cross(chain_dir, _sub(second, chain_start))
                    )
                    if new_delta > max(
                        2.2, 0.12 * reference_len * (len(chain) + 1)
                    ):
                        continue
                    score = touch + abs(arc["length"] - reference_len) * 0.25
                    if best is None or score < best[0]:
                        best = (score, index, arc, second, "append")
                # Prepend at the start of the growing chain.
                for first, second in (
                    (arc["a"], arc["b"]),
                    (arc["b"], arc["a"]),
                ):
                    touch = _dist(chain_start, first)
                    if touch > tol:
                        continue
                    direction = _unit(_sub(second, chain_start))
                    if _dot(direction, _mul(chain_dir, -1)) < 0.65:
                        continue
                    side = (
                        1
                        if _cross(
                            chain_dir, _sub(arc["peak"], chain_start)
                        )
                        >= 0
                        else -1
                    )
                    if side != chain_side:
                        continue
                    new_delta = abs(
                        _cross(chain_dir, _sub(second, chain_start))
                    )
                    if new_delta > max(
                        2.2, 0.12 * reference_len * (len(chain) + 1)
                    ):
                        continue
                    score = touch + abs(arc["length"] - reference_len) * 0.25
                    if best is None or score < best[0]:
                        best = (score, index, arc, second, "prepend")
            if best is None:
                break
            _, index, arc, second, mode = best
            remaining.pop(index)
            if mode == "append":
                chain.append(arc)
                chain_end = second
            else:
                chain.insert(0, arc)
                chain_start = second
        if len(chain) < 3:
            continue
        # Validate a common baseline and one consistent coil side.
        span = _dist(chain_start, chain_end)
        if span < 6.0:
            continue
        axis = _unit(_sub(chain_end, chain_start))
        max_drift = max(
            abs(_cross(axis, _sub(arc["peak"], chain_start)))
            for arc in chain
        )
        heights = [arc["max_height"] for arc in chain]
        if max_drift > max(2.5, 0.22 * span):
            continue
        if max(heights) > 3.0 * max(min(heights), 0.2):
            continue
        stroke_ids = sorted(arc["stroke"]["id"] for arc in chain)
        boxes = [arc["stroke"]["bbox"] for arc in chain]
        inductors.append(
            {
                "kind": "L",
                "pins": [
                    {"name": "a", "point": chain_start},
                    {"name": "b", "point": chain_end},
                ],
                "bbox": _bbox_union(boxes),
                "orientation": math.degrees(
                    math.atan2(
                        chain_end[1] - chain_start[1],
                        chain_end[0] - chain_start[0],
                    )
                ),
                "strokes": stroke_ids,
                "subtype": "coil",
                "confidence": 0.84,
                "evidence": [
                    {"kind": "inductor-coil", "bumps": len(chain)}
                ],
            }
        )
        used_ids.update(stroke_ids)
    return inductors, used_ids


def find_diodes(active, fills, used):
    used_ids = set()
    diodes = []
    leftovers = []
    for candidate in _triangle_candidates(active, used | used_ids, fills):
        if candidate["strokes"] & used_ids:
            continue
        accepted = False
        for option in _triangle_options(candidate["vertices"]):
            blocked = used | used_ids | candidate["strokes"]
            analysis = _triangle_analysis(active, candidate, option, blocked)
            if not analysis["looks_diode"] or analysis["looks_opamp"]:
                continue
            bar = analysis["bar"]
            if not bar:
                continue
            anode = option["base_mid"]
            cathode = option["apex"]
            axis = option["axis"]
            height = option["height"]
            blocked_ids = (
                used
                | used_ids
                | candidate["strokes"]
                | analysis["bar_ids"]
            )
            axis_tol = max(1.0, 0.06 * height)
            lead_evidence = False
            new_leftovers = []
            consumed = set()
            for stroke in active:
                sid = stroke["id"]
                if (
                    sid in blocked_ids
                    or stroke.get("closed")
                    or stroke.get("curved")
                ):
                    continue
                opts = stroke["points"]
                if len(opts) < 2:
                    continue
                # Only collinear inline leads/through-wires need to be split
                # away from the component body so they cannot short the diode.
                distances = []
                for point in opts:
                    line_point = _add(
                        anode,
                        _mul(axis, _dot(_sub(point, anode), axis)),
                    )
                    distances.append(_dist(point, line_point))
                if max(distances) > axis_tol:
                    continue
                s_values = [_dot(_sub(point, anode), axis) for point in opts]
                smin, smax = min(s_values), max(s_values)
                if smax < -0.8 or smin > height + 0.8:
                    continue
                low_index = min(range(len(opts)), key=lambda index: s_values[index])
                high_index = max(range(len(opts)), key=lambda index: s_values[index])
                low_point = opts[low_index]
                high_point = opts[high_index]
                consumed.add(sid)
                lead_evidence = True
                if smin < -0.4:
                    new_leftovers.append([low_point, anode])
                if smax > height + 0.4:
                    new_leftovers.append([cathode, high_point])
            if not lead_evidence:
                # Keep isolated diodes reviewable but do not boost confidence.
                confidence = 0.68
            else:
                confidence = 0.9
            used_ids.update(consumed)
            used_ids.update(candidate["strokes"])
            used_ids.update(analysis["bar_ids"])
            leftovers.extend(new_leftovers)
            pins = [
                {"name": "a", "point": anode},
                {"name": "b", "point": cathode},
            ]
            diode = {
                "kind": "D",
                "pins": pins,
                "bbox": candidate["bbox"],
                "orientation": math.degrees(math.atan2(axis[1], axis[0])),
                "strokes": sorted(candidate["strokes"] | analysis["bar_ids"]),
                "subtype": "diode",
                "model": "DGEN",
                "value": "DGEN",
                "confidence": confidence,
                "designator": None,
                "_printed_id": None,
                "evidence": [
                    {"kind": "diode-triangle", "source": candidate["source"]},
                    {"kind": "cathode_bar", "strokes": sorted(analysis["bar_ids"])},
                ],
            }
            diodes.append(diode)
            accepted = True
            break
        if accepted:
            continue
    return diodes, used_ids, leftovers

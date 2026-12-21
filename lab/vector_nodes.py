"""Geometry-driven node markers, T-overshoots, diagonal wires and callout arrows.

Real university schematics exported from CAD tools and drawing suites exhibit
four recurring geometric idioms that strict Manhattan wire extraction misses:

1. Small circular node markers (inline binding posts / terminal rings and thick
   filled junction dots) whose radius exceeds narrow endpoint tolerances.
2. T-junctions where a terminating wire overshoots a perpendicular bus by a
   tiny CAD line-width margin, causing naive intersection checks to classify
   them as bare unconnected crossings.
3. Non-Manhattan straight wires (e.g. 45-degree diode bridge arms or diagonal
   interconnects) anchored at both ends to verified schematic geometry.
4. Detached narrow filled measurement/callout arrows (e.g. Vin/Vout/Rin/Rout)
   that carry no electrical connectivity and must not become ground symbols or
   floating wire stubs.

Every decision here relies strictly on local geometry, circularity, direction,
and pin-level electrical safety checks (never shorting distinct pins of the
same component or slicing through component bodies).
"""

from __future__ import annotations

import math
from collections import defaultdict

from .circuit_graph import point_segment_distance


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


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


def _bbox_center(box):
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def _component_core(bbox, inset=0.16):
    x0, y0, x1, y1 = bbox
    dx = max(0.0, (x1 - x0) * inset)
    dy = max(0.0, (y1 - y0) * inset)
    return (x0 + dx, y0 + dy, x1 - dx, y1 - dy)


def _point_in_bbox(point, bbox, margin=0.0):
    return (
        bbox[0] - margin <= point[0] <= bbox[2] + margin
        and bbox[1] - margin <= point[1] <= bbox[3] + margin
    )


def _segment_intersects_bbox(a, b, bbox, margin=0.0):
    """Liang-Barsky segment/rectangle intersection check."""
    x0, y0, x1, y1 = bbox
    xmin, ymin = x0 - margin, y0 - margin
    xmax, ymax = x1 + margin, y1 + margin
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in (
        (-dx, a[0] - xmin),
        (dx, xmax - a[0]),
        (-dy, a[1] - ymin),
        (dy, ymax - a[1]),
    ):
        if abs(p) <= 1e-12:
            if q < 0:
                return False
        else:
            r = q / p
            if p < 0:
                if r > t1:
                    return False
                t0 = max(t0, r)
            else:
                if r < t0:
                    return False
                t1 = min(t1, r)
    return t0 <= t1


def _foot(point, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 <= 1e-12:
        return a
    t = max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length2))
    return (a[0] + t * dx, a[1] + t * dy)


def _clean_polygon_vertices(points):
    cleaned = []
    for raw in points or ():
        pt = (float(raw[0]), float(raw[1]))
        if not cleaned or _dist(cleaned[-1], pt) > 0.15:
            cleaned.append(pt)
    if len(cleaned) >= 2 and _dist(cleaned[0], cleaned[-1]) <= 0.15:
        cleaned.pop()
    return cleaned


def _is_dark_fill(fill):
    if not fill or len(fill) < 3:
        return True
    return min(fill[:3]) < 235


def _pin_pairs_within(pin_ids):
    by_comp = defaultdict(set)
    for comp_index, pin_index in pin_ids:
        by_comp[comp_index].add(pin_index)
    pairs = set()
    for comp_index, indices in by_comp.items():
        ordered = sorted(indices)
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                pairs.add((comp_index, ordered[i], ordered[j]))
    return pairs


class _DSU:
    def __init__(self, n):
        self.parent = list(range(n))

    def find(self, i):
        p = self.parent
        while p[i] != i:
            p[i] = p[p[i]]
            i = p[i]
        return i

    def union(self, i, j):
        ri, rj = self.find(i), self.find(j)
        if ri != rj:
            self.parent[rj] = ri
            return True
        return False


def _triangle_arrow_geometry(points):
    """Return acute isosceles arrowhead metrics if points form a narrow dart."""
    verts = _clean_polygon_vertices(points)
    if len(verts) != 3:
        return None
    best = None
    for idx in range(3):
        apex = verts[idx]
        base_a, base_b = verts[(idx + 1) % 3], verts[(idx + 2) % 3]
        base_len = _dist(base_a, base_b)
        if base_len < 2.2:
            continue
        leg1 = _dist(base_a, apex)
        leg2 = _dist(base_b, apex)
        if abs(leg1 - leg2) > 0.25 * max(leg1, leg2, 1e-6):
            continue
        base_mid = ((base_a[0] + base_b[0]) / 2.0, (base_a[1] + base_b[1]) / 2.0)
        axis_vec = _sub(apex, base_mid)
        height = _length(axis_vec)
        if height < 3.5 or max(height, base_len) > 28.0:
            continue
        ratio = height / base_len
        if ratio < 1.18 or ratio > 4.5:
            continue
        if best is None or ratio > best["ratio"]:
            best = {
                "apex": apex,
                "base_a": base_a,
                "base_b": base_b,
                "base_mid": base_mid,
                "base_len": base_len,
                "height": height,
                "ratio": ratio,
                "axis": _unit(axis_vec),
            }
    return best


def find_annotation_arrows(active, fills, used, components=()):
    """Identify detached narrow measurement callout arrows (head + floating shaft).

    Only consumes a shaft when its far end is completely disconnected from all
    component pins and all other schematic wires, preserving attached signal
    wires and voltage probe stubs.
    """
    consumed_strokes = set()
    consumed_fills = set()
    comp_boxes = [c["bbox"] for c in components if c.get("bbox")]
    comp_pins = [
        (float(p["point"][0]), float(p["point"][1]))
        for c in components
        for p in c.get("pins", ())
        if p.get("point") is not None
    ]

    for fill in fills:
        if fill["id"] in used or not _is_dark_fill(fill.get("fill")):
            continue
        arrow = _triangle_arrow_geometry(fill.get("points"))
        if arrow is None:
            continue
        # Never touch arrowheads inside recognized symbols (e.g. BJT/MOSFET/source).
        if any(_point_in_bbox(arrow["base_mid"], box, margin=1.0) for box in comp_boxes):
            continue
        # Look for a single open straight/elbow shaft landing cleanly at base_mid
        # from behind the arrowhead.
        base_mid = arrow["base_mid"]
        axis = arrow["axis"]
        base_tol = max(1.8, 0.35 * arrow["base_len"])
        matched_shaft = None
        for stroke in active:
            sid = stroke["id"]
            if sid in used or sid in consumed_strokes:
                continue
            if stroke.get("closed") or stroke.get("curved"):
                continue
            pts = stroke["points"]
            if len(pts) < 2 or len(pts) > 6:
                continue
            for end_idx, prev_idx, far_idx in ((0, 1, -1), (-1, -2, 0)):
                end = pts[end_idx]
                prev = pts[prev_idx]
                if _dist(end, base_mid) > base_tol:
                    continue
                seg_vec = _sub(end, prev)
                if _length(seg_vec) < 1.5:
                    continue
                if _dot(_unit(seg_vec), axis) < 0.55:
                    continue
                far = pts[far_idx]
                matched_shaft = (stroke, far)
                break
            if matched_shaft is not None:
                break
        if matched_shaft is None:
            continue
        shaft, far = matched_shaft
        sid = shaft["id"]
        # Verify the shaft is genuinely floating: far end touches NO pin and NO
        # other active stroke, and no other stroke touches the shaft interior.
        if any(_dist(far, pin_pt) <= 2.4 for pin_pt in comp_pins):
            continue
        touches_circuit = False
        shaft_pts = shaft["points"]
        for other in active:
            oid = other["id"]
            if oid == sid or oid in used or oid in consumed_strokes or other.get("closed"):
                continue
            opts = other["points"]
            for a, b in zip(opts, opts[1:]):
                if point_segment_distance(far, a, b) <= 2.2:
                    touches_circuit = True
                    break
                # Check if another wire terminates onto the shaft interior.
                for sa, sb in zip(shaft_pts, shaft_pts[1:]):
                    if (
                        point_segment_distance(a, sa, sb) <= 1.2
                        or point_segment_distance(b, sa, sb) <= 1.2
                    ):
                        touches_circuit = True
                        break
                if touches_circuit:
                    break
            if touches_circuit:
                break
        if touches_circuit:
            continue
        consumed_fills.add(fill["id"])
        consumed_strokes.add(sid)
        # Also consume any coincident closed stroked outline of this arrowhead.
        fbox = fill["bbox"]
        for stroke in active:
            if stroke["id"] in used or not stroke.get("closed"):
                continue
            sbox = stroke["bbox"]
            if (
                abs(sbox[0] - fbox[0]) <= 1.2
                and abs(sbox[1] - fbox[1]) <= 1.2
                and abs(sbox[2] - fbox[2]) <= 1.2
                and abs(sbox[3] - fbox[3]) <= 1.2
            ):
                consumed_strokes.add(stroke["id"])
    return consumed_strokes, consumed_fills


def find_node_circles(active, fills, used=(), components=()):
    """Find small circular node markers (filled dots and inline binding rings)."""
    comp_cores = [
        _component_core(c["bbox"], inset=0.16)
        for c in components
        if c.get("bbox") and max(c["bbox"][2] - c["bbox"][0], c["bbox"][3] - c["bbox"][1]) >= 8.0
    ]
    raw = []

    def maybe_add(stroke, *, is_fill):
        box = stroke["bbox"]
        w, h = box[2] - box[0], box[3] - box[1]
        if not (1.2 <= w <= 11.0 and 1.2 <= h <= 11.0):
            return
        if not (0.62 <= w / max(h, 1e-6) <= 1.60):
            return
        pts = stroke.get("points") or ()
        if not stroke.get("curved") and len(pts) < 8:
            return
        center = _bbox_center(box)
        radius = max(w, h) / 2.0
        if len(pts) >= 5:
            dists = [_dist(p, center) for p in pts]
            if min(dists) < 0.52 * radius or max(dists) > 1.28 * radius:
                return
        if any(_point_in_bbox(center, core) for core in comp_cores):
            return
        raw.append(
            {
                "center": center,
                "radius": radius,
                "dark_fill": bool(is_fill and _is_dark_fill(stroke.get("fill"))),
                "stroke_id": stroke["id"],
                "is_fill": is_fill,
            }
        )

    for fill in fills:
        if fill["id"] in used or not fill.get("closed"):
            continue
        maybe_add(fill, is_fill=True)
    for stroke in active:
        if stroke["id"] in used or not stroke.get("curved"):
            continue
        pts = stroke.get("points") or ()
        is_closed = bool(stroke.get("closed"))
        if not is_closed and len(pts) >= 5:
            is_closed = _dist(pts[0], pts[-1]) <= 0.8
        if is_closed:
            maybe_add(stroke, is_fill=False)

    # Cluster strictly concentric / overlapping circles (e.g. stacked fill + stroke
    # layers of one junction dot) while keeping separate nearby terminal circles
    # strictly distinct.
    raw.sort(key=lambda item: -item["radius"])
    clusters = []
    for item in raw:
        matched = None
        for cluster in clusters:
            merge_tol = max(1.6, 0.65 * max(cluster["radius"], item["radius"]))
            if _dist(cluster["center"], item["center"]) <= merge_tol:
                matched = cluster
                break
        if matched is None:
            clusters.append(
                {
                    "center": item["center"],
                    "radius": item["radius"],
                    "dark_fill": item["dark_fill"],
                    "strokes": [item["stroke_id"]],
                }
            )
        else:
            matched["dark_fill"] = matched["dark_fill"] or item["dark_fill"]
            matched["strokes"].append(item["stroke_id"])
            if item["radius"] > matched["radius"]:
                matched["radius"] = item["radius"]
                matched["center"] = item["center"]
    return clusters


def find_node_circle_bridges(active, fills, wire_segments, components=(), used=()):
    """Bridge wire segments terminating cleanly at the same circular node marker.

    Handles both:
    - inline binding-post / terminal rings splitting a continuous wire, and
    - thick filled junction dots whose radius exceeds narrow endpoint tolerances.

    Single-wire open terminals, bare gaps without a circle, and facing twin
    terminal circles produce ZERO bridges.
    """
    if not wire_segments:
        return [], []
    circles = find_node_circles(active, fills, used=used, components=components)
    if not circles:
        return [], []

    n = len(wire_segments)
    dsu = _DSU(n)
    tol = 0.48
    for i in range(n):
        _, a, b = wire_segments[i]
        for j in range(i + 1, n):
            if dsu.find(i) == dsu.find(j):
                continue
            _, c, d = wire_segments[j]
            if (
                point_segment_distance(a, c, d) <= tol
                or point_segment_distance(b, c, d) <= tol
                or point_segment_distance(c, a, b) <= tol
                or point_segment_distance(d, a, b) <= tol
            ):
                dsu.union(i, j)

    # Map current wire DSU roots to their attached component pins.
    root_pins = defaultdict(set)
    comp_cores = []
    for ci, comp in enumerate(components):
        bbox = comp.get("bbox")
        if bbox is not None:
            comp_cores.append(_component_core(bbox, inset=0.16))
        for pi, pin in enumerate(comp.get("pins") or ()):
            pt = pin.get("point")
            if pt is None:
                continue
            pt = (float(pt[0]), float(pt[1]))
            for idx, (_, a, b) in enumerate(wire_segments):
                if point_segment_distance(pt, a, b) <= 0.7:
                    root_pins[dsu.find(idx)].add((ci, pi))

    bridges = []
    junctions = []
    for circle in circles:
        center = circle["center"]
        radius = circle["radius"]
        rim_tol = radius + 0.65
        inline_reach = radius + max(2.5, 1.35 * radius)
        lateral_tol = max(1.25, 0.85 * radius)

        # Gather best contact point per wire segment index.
        contacts = []
        for idx, (sid, a, b) in enumerate(wire_segments):
            seg_len = _dist(a, b)
            if seg_len < 0.4:
                continue
            d_seg = point_segment_distance(center, a, b)
            # A continuous wire passing through a dot must actually cross its
            # interior (not merely pass just outside the rim as a nearby parallel bus).
            if d_seg <= radius * 0.92 + 0.1:
                foot = _foot(center, a, b)
                contacts.append((d_seg, idx, sid, foot, "on_dot"))
                continue
            best_end = None
            for end, far in ((a, b), (b, a)):
                d_end = _dist(end, center)
                d_far = _dist(far, center)
                if d_end >= d_far - 0.35:
                    continue
                if d_end <= rim_tol:
                    cand = (d_end, idx, sid, end, "rim")
                elif d_end <= inline_reach and seg_len >= 2.0:
                    u_to = _unit(_sub(end, far))
                    vec = _sub(center, end)
                    if _dot(u_to, vec) <= 0.0:
                        continue
                    lateral = abs(_cross(u_to, vec))
                    if lateral > lateral_tol:
                        continue
                    cand = (d_end, idx, sid, end, "inline")
                else:
                    continue
                if best_end is None or cand[0] < best_end[0]:
                    best_end = cand
            if best_end is not None:
                contacts.append(best_end)

        if len(contacts) < 2:
            continue

        # Collapse to one closest contact per distinct current wire DSU root.
        by_root = {}
        for item in sorted(contacts, key=lambda x: x[0]):
            r = dsu.find(item[1])
            if r not in by_root:
                by_root[r] = item
        if len(by_root) < 2:
            continue

        # Filter out any spoke that enters a component interior core or touches an
        # unrelated wire island not attached to this circle.
        attached_roots = set(by_root.keys())
        safe_entries = []
        for r, item in by_root.items():
            _, idx, sid, pt, mode = item
            spoke_len = _dist(pt, center)
            if spoke_len > 0.25:
                if any(_segment_intersects_bbox(pt, center, core) for core in comp_cores):
                    continue
                # Ensure inline spokes don't graze an unrelated wire segment.
                if mode == "inline":
                    hits_foreign = False
                    for other_idx, (_, oa, ob) in enumerate(wire_segments):
                        if dsu.find(other_idx) in attached_roots:
                            continue
                        if (
                            point_segment_distance(pt, oa, ob) <= 0.6
                            or point_segment_distance(center, oa, ob) <= 0.6
                        ):
                            hits_foreign = True
                            break
                    if hits_foreign:
                        continue
            safe_entries.append((r, item))

        if len(safe_entries) < 2:
            continue

        # Electrical safety guard: never let a synthetic node-circle bridge newly
        # short two distinct pins of the SAME component.
        existing_pairs = set()
        combined_pins = set()
        for r, _ in safe_entries:
            pins_r = root_pins.get(r, set())
            existing_pairs |= _pin_pairs_within(pins_r)
            combined_pins |= pins_r
        if _pin_pairs_within(combined_pins) - existing_pairs:
            continue

        # Accept this node marker: connect all attached roots cleanly into center.
        merged_strokes = []
        first_root = safe_entries[0][0]
        for r, (_, idx, sid, pt, mode) in safe_entries:
            merged_strokes.append(sid)
            gap = _dist(pt, center)
            if gap > 0.15:
                bridges.append(
                    {
                        "p": pt,
                        "q": center,
                        "gap": gap,
                        "strokes": [sid, *circle["strokes"][:1]],
                        "kind": "node-circle",
                    }
                )
            dsu.union(first_root, r)
        # Merge tracked pins onto the new representative root.
        new_rep = dsu.find(first_root)
        root_pins[new_rep] = set(combined_pins)
        junctions.append(
            {
                "point": center,
                "kind": "dot" if circle["dark_fill"] else "node-circle",
                "verified": True,
                "evidence": [
                    {
                        "kind": "node-circle-hub",
                        "strokes": sorted(set(merged_strokes)),
                        "radius": round(radius, 2),
                    }
                ],
            }
        )
    return bridges, junctions


def find_t_overshoot_junctions(wire_segments, existing_junctions=()):
    """Detect T-junctions (and mitered L-corners) with tiny CAD line-width overshoot.

    When a terminating wire overshoots a perpendicular bus by ~0.5..1.6 pt,
    exact endpoint distance checks miss it and naive crossing checks treat it
    as an unconnected crossover.  True crossovers extend well past the
    intersection on BOTH segments and remain strictly disconnected.
    """
    junctions = []
    existing = [tuple(p) for p in existing_junctions]
    n = len(wire_segments)
    for i in range(n):
        sid_i, a, b = wire_segments[i]
        ab = _sub(b, a)
        len_i = _length(ab)
        if len_i < 2.0:
            continue
        u_ab = (ab[0] / len_i, ab[1] / len_i)
        for j in range(i + 1, n):
            sid_j, c, d = wire_segments[j]
            if sid_i == sid_j:
                continue
            cd = _sub(d, c)
            len_j = _length(cd)
            if len_j < 2.0:
                continue
            u_cd = (cd[0] / len_j, cd[1] / len_j)
            if abs(_cross(u_ab, u_cd)) < 0.35:
                continue
            denom = _cross(ab, cd)
            if abs(denom) < 1e-6:
                continue
            ac = _sub(c, a)
            t = _cross(ac, cd) / denom
            u = _cross(ac, ab) / denom
            if not (0.0 < t < 1.0 and 0.0 < u < 1.0):
                continue
            arm_i_min = min(t, 1.0 - t) * len_i
            arm_i_max = max(t, 1.0 - t) * len_i
            arm_j_min = min(u, 1.0 - u) * len_j
            arm_j_max = max(u, 1.0 - u) * len_j

            i_short = arm_i_min <= 1.6 and arm_i_min <= 0.14 * len_i and arm_i_max >= max(4.0, 3.0 * arm_i_min)
            j_short = arm_j_min <= 1.6 and arm_j_min <= 0.14 * len_j and arm_j_max >= max(4.0, 3.0 * arm_j_min)

            # Case 1: T-junction with tiny overshoot on exactly one segment.
            is_t = (
                (i_short and not j_short and arm_j_min >= max(2.2, 2.0 * arm_i_min))
                or (j_short and not i_short and arm_i_min >= max(2.2, 2.0 * arm_j_min))
            )
            # Case 2: Mitered L-corner with tiny overshoot on both arms.
            is_l = i_short and j_short and max(arm_i_min, arm_j_min) <= 1.35
            if not (is_t or is_l):
                continue

            pt = (a[0] + t * ab[0], a[1] + t * ab[1])
            if any(_dist(pt, ex) <= 0.9 for ex in existing):
                continue
            if any(_dist(pt, rec["point"]) <= 0.9 for rec in junctions):
                continue
            over = arm_i_min if i_short else arm_j_min
            junctions.append(
                {
                    "point": pt,
                    "kind": "t-connection",
                    "verified": True,
                    "evidence": [
                        {
                            "kind": "t-overshoot",
                            "strokes": [sid_i, sid_j],
                            "overshoot": round(over, 2),
                        }
                    ],
                }
            )
    return junctions


def find_anchored_diagonal_wires(active, used, existing_segments, components=(), node_circles=()):
    """Accept unconsumed straight diagonal wire chains anchored at ALL outer ends.

    Uses graph-theoretic dead-end pruning: candidate diagonal strokes form a
    small graph whose vertices are marked anchored if they touch verified
    schematic geometry (wires, component pins, or circular node markers).
    Iteratively pruning every unanchored degree-1 leaf removes all floating
    diagonal callout leaders/fragments while preserving both single diagonal
    wires and multi-segment fragmented diagonal chains (e.g. split 45-degree
    diode bridge leads) whose endpoints connect verified anchors.
    """
    anchors = []
    for _, a, b in existing_segments:
        anchors.append(a)
        anchors.append(b)
    for comp in components:
        for pin in comp.get("pins") or ():
            pt = pin.get("point")
            if pt is not None:
                anchors.append((float(pt[0]), float(pt[1])))
    circle_anchors = [(c["center"], c["radius"]) for c in node_circles]
    comp_cores = [
        _component_core(c["bbox"], inset=0.18)
        for c in components
        if c.get("bbox")
    ]

    def is_anchored(pt):
        for anc in anchors:
            if _dist(pt, anc) <= 2.4:
                return True
        for _, a, b in existing_segments:
            if point_segment_distance(pt, a, b) <= 1.2:
                return True
        for center, radius in circle_anchors:
            if _dist(pt, center) <= radius + 1.5:
                return True
        return False

    existing_sids = {sid for sid, _, _ in existing_segments}
    candidates = []
    for stroke in active:
        sid = stroke["id"]
        if sid in used or sid in existing_sids:
            continue
        if stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke["points"]
        if len(pts) != 2:
            continue
        a = (float(pts[0][0]), float(pts[0][1]))
        b = (float(pts[1][0]), float(pts[1][1]))
        span = _dist(a, b)
        if span < 2.2:
            continue
        # Only diagonal segments (near-axis already handled in _wire_segments).
        if min(abs(a[0] - b[0]), abs(a[1] - b[1])) <= 1.35:
            continue
        # Must not slice through any component interior.
        if any(_segment_intersects_bbox(a, b, core) for core in comp_cores):
            continue
        candidates.append((stroke, a, b))

    if not candidates:
        return [], []

    # Cluster diagonal endpoints into graph vertices and prune unanchored leaves.
    nodes = []
    node_anchored = []

    def get_node(pt):
        for idx, existing in enumerate(nodes):
            if _dist(pt, existing) <= 1.2:
                return idx
        nodes.append(pt)
        node_anchored.append(is_anchored(pt))
        return len(nodes) - 1

    edge_nodes = []
    adj = defaultdict(set)
    for eidx, (stroke, a, b) in enumerate(candidates):
        u, v = get_node(a), get_node(b)
        edge_nodes.append((u, v))
        if u != v:
            adj[u].add(eidx)
            adj[v].add(eidx)

    alive_edges = {eidx for eidx, (u, v) in enumerate(edge_nodes) if u != v}
    changed = True
    while changed:
        changed = False
        for node_idx in range(len(nodes)):
            if node_anchored[node_idx]:
                continue
            inc = [e for e in adj[node_idx] if e in alive_edges]
            if len(inc) == 1:
                alive_edges.remove(inc[0])
                changed = True

    # Also ensure every surviving connected component touches >= 2 distinct
    # anchored vertices (preventing an isolated closed diagonal triangle/loop
    # floating in space with zero anchor contacts from becoming wires).
    final_edges = set()
    visited = set()
    for eidx in sorted(alive_edges):
        if eidx in visited:
            continue
        comp_edges = set()
        comp_nodes = set()
        stack = [eidx]
        while stack:
            cur = stack.pop()
            if cur in comp_edges:
                continue
            comp_edges.add(cur)
            u, v = edge_nodes[cur]
            comp_nodes.update((u, v))
            for nb in adj[u] | adj[v]:
                if nb in alive_edges and nb not in comp_edges:
                    stack.append(nb)
        visited.update(comp_edges)
        anchored_nodes = [n for n in comp_nodes if node_anchored[n]]
        if len(anchored_nodes) >= 2:
            final_edges.update(comp_edges)

    added_segments = []
    added_strokes = []
    for eidx in sorted(final_edges):
        stroke, a, b = candidates[eidx]
        added_segments.append((stroke["id"], a, b))
        added_strokes.append({"stroke": stroke, "segments": [(a, b)]})
    return added_segments, added_strokes

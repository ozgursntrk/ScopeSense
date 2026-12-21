"""Geometry-aware gap bridging for vector schematic wire segments.

Drawing exports often leave tiny slack between wire strokes that were meant to
meet at a corner, T junction or straight continuation.  A fixed distance
threshold alone cannot distinguish that slack from the gap between two
component terminals (for example a capacitor's plates) or from independent
nearby wires.

This module evaluates:

* wire direction and endpoint/junction geometry (collinear, L-corner, T),
* local line width and geometric scale,
* component terminal locations, component bodies and pin associations,
* explicit junction dots / T evidence,
* the electrical connectivity consequences of every accepted bridge.

Every bridge is tested against the current connectivity graph: a synthetic
bridge may never create a new connection between two distinct pins of one
component, may not pass through an unrelated component body or terminal, and
may not touch an unrelated wire island (preventing chained false merges).
Existing drawn connections, including real intentional shorts, are preserved
because bridges are only ever added and existing wire segments are untouched.
"""

from __future__ import annotations

import math
from collections import defaultdict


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


def _point_segment_distance(point, a, b):
    px, py = point
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _foot(point, a, b):
    px, py = point
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 <= 1e-12:
        return a
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return (ax + t * dx, ay + t * dy)


def _point_in_bbox(point, bbox, margin=0.0):
    return (
        bbox[0] - margin <= point[0] <= bbox[2] + margin
        and bbox[1] - margin <= point[1] <= bbox[3] + margin
    )


def _bbox_bbox_distance(a, b):
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def _local_scale_hint(p, q, comps, fallback, *, gap, local_width):
    seg_box = (min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1]))
    proximity = max(4.0 * gap, 2.0 * local_width, 2.0)
    spans = []
    for comp in comps:
        bbox = comp["bbox"]
        if bbox is None:
            continue
        if _bbox_bbox_distance(seg_box, bbox) <= proximity:
            spans.append(max(bbox[2] - bbox[0], bbox[3] - bbox[1]))
    if spans:
        return max(max(spans), fallback * 0.1)
    return fallback


def _component_core(bbox, inset_fraction=0.15):
    x0, y0, x1, y1 = bbox
    width = max(0.0, x1 - x0)
    height = max(0.0, y1 - y0)
    dx = width * inset_fraction
    dy = height * inset_fraction
    return (x0 + dx, y0 + dy, x1 - dx, y1 - dy)


def _segment_intersects_bbox(a, b, bbox, margin=0.0):
    """Liang-Barsky segment/rectangle intersection test."""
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


def _segments_touch(a, b, c, d, tol):
    if (
        _point_segment_distance(a, c, d) <= tol
        or _point_segment_distance(b, c, d) <= tol
        or _point_segment_distance(c, a, b) <= tol
        or _point_segment_distance(d, a, b) <= tol
    ):
        return True
    return False


def _segment_distances_pairs(a, b, c, d):
    return min(
        _point_segment_distance(a, c, d),
        _point_segment_distance(b, c, d),
        _point_segment_distance(c, a, b),
        _point_segment_distance(d, a, b),
    )


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segments_cross_or_touch(a, b, c, d, tol):
    if _segment_distances_pairs(a, b, c, d) <= tol:
        return True
    o1, o2 = _orient(a, b, c), _orient(a, b, d)
    o3, o4 = _orient(c, d, a), _orient(c, d, b)
    if (o1 > 0 and o2 < 0 or o1 < 0 and o2 > 0) and (
        o3 > 0 and o4 < 0 or o3 < 0 and o4 > 0
    ):
        return True
    return False


class _DSU:
    def __init__(self, count):
        self.parent = list(range(count))
        self.rank = [0] * count

    def find(self, index):
        parent = self.parent
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(self, left, right):
        root_l, root_r = self.find(left), self.find(right)
        if root_l == root_r:
            return root_l
        if self.rank[root_l] < self.rank[root_r]:
            root_l, root_r = root_r, root_l
        self.parent[root_r] = root_l
        if self.rank[root_l] == self.rank[root_r]:
            self.rank[root_l] += 1
        return root_l


def _stroke_width_map(wire_strokes):
    widths = {}
    for item in wire_strokes or ():
        stroke = item.get("stroke") if isinstance(item, dict) and "stroke" in item else item
        if not isinstance(stroke, dict):
            continue
        sid = stroke.get("id")
        if sid is None:
            continue
        try:
            width = float(stroke.get("width", 1.0))
        except (TypeError, ValueError):
            width = 1.0
        widths[sid] = width if math.isfinite(width) and width > 0 else 1.0
    return widths


def _component_records(components):
    records = []
    for index, comp in enumerate(components or ()):
        if not isinstance(comp, dict):
            continue
        pins = []
        for pin_index, pin in enumerate(comp.get("pins") or ()):
            if not isinstance(pin, dict):
                continue
            point = pin.get("point")
            if not (isinstance(point, (list, tuple)) and len(point) >= 2):
                continue
            try:
                p = (float(point[0]), float(point[1]))
            except (TypeError, ValueError):
                continue
            pins.append(
                {
                    "index": pin_index,
                    "name": str(pin.get("name") or pin_index),
                    "point": p,
                }
            )
        bbox = comp.get("bbox")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            try:
                bbox = tuple(float(v) for v in bbox)
            except (TypeError, ValueError):
                bbox = None
        else:
            bbox = None
        if bbox is None and pins:
            xs = [pin["point"][0] for pin in pins]
            ys = [pin["point"][1] for pin in pins]
            bbox = (min(xs), min(ys), max(xs), max(ys))
        records.append(
            {
                "index": index,
                "kind": comp.get("kind"),
                "bbox": bbox,
                "pins": pins,
            }
        )
    return records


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


def _width_for_sid(sid, width_map, fallback):
    return float(width_map.get(sid, fallback))


def _candidate_endpoints(segments, i, j, p_index, *, max_gap):
    """Yield possible bridge endpoints from one endpoint of segment i to j."""
    sidi, a, b = segments[i]
    sidj, c, d = segments[j]
    if i == j or sidi == sidj:
        return []
    p, other_i = (a, b) if p_index == 0 else (b, a)
    ui = _unit(_sub(b, a))
    if _length(_sub(b, a)) < 1e-6:
        return []
    away_i = _unit(_sub(other_i, p))
    v = _sub(d, c)
    length2 = _dot(v, v)
    if length2 < 1e-9:
        return []
    uj = _unit(v)
    t = _dot(_sub(p, c), v) / length2
    results = []
    interior = 0.03 < t < 0.97
    if interior:
        q = _foot(p, c, d)
        gap = _dist(p, q)
        if not (0.2 < gap <= max_gap):
            return []
        # T branch endpoint -> trunk interior. Branch must be transverse and
        # extend outward away from the trunk, not through it.
        if abs(_dot(ui, uj)) > 0.35:
            return []
        gap_dir = _unit(_sub(q, p))
        if _dot(gap_dir, away_i) > -0.5:
            return []
        results.append(
            {
                "i": i,
                "j": j,
                "p": p,
                "q": q,
                "gap": gap,
                "relation": "T",
                "interior": True,
                "lateral": 0.0,
            }
        )
        return results
    # Endpoint-to-endpoint relation: use the actual nearest end of j.
    if t <= 0.0:
        q, other_j = c, d
    elif t >= 1.0:
        q, other_j = d, c
    else:
        if _dist(p, c) <= _dist(p, d):
            q, other_j = c, d
        else:
            q, other_j = d, c
    gap = _dist(p, q)
    if not (0.2 < gap <= max_gap):
        return []
    away_j = _unit(_sub(other_j, q))
    cross_angle = abs(_cross(ui, uj))
    dot_angle = _dot(ui, uj)
    gap_vec = _sub(q, p)
    gap_dir = _unit(gap_vec)
    if cross_angle <= 0.22 and _dot(away_i, away_j) < -0.5:
        # Collinear continuation across a small gap.
        if abs(_dot(gap_dir, ui)) < 0.78:
            return []
        if _dot(gap_dir, away_i) > -0.5:
            return []
        lateral = max(
            abs(_cross(ui, gap_vec)),
            abs(_cross(uj, _sub(p, c))),
        )
        results.append(
            {
                "i": i,
                "j": j,
                "p": p,
                "q": q,
                "gap": gap,
                "relation": "collinear",
                "interior": False,
                "lateral": lateral,
            }
        )
        return results
    if abs(dot_angle) <= 0.35:
        # L corner between two transverse wire ends.  The bridge must leave
        # both endpoints generally forward (not backtrack into either body).
        if _dot(gap_dir, away_i) > 0.35 or _dot(gap_dir, away_j) < -0.35:
            return []
        results.append(
            {
                "i": i,
                "j": j,
                "p": p,
                "q": q,
                "gap": gap,
                "relation": "corner",
                "interior": False,
                "lateral": 0.0,
            }
        )
    return results


def analyze_gap_bridges(
    wire_segments,
    *,
    components=(),
    wire_strokes=(),
    dots=(),
    t_points=(),
    max_gap=2.8,
    min_gap=0.2,
):
    """Analyze candidate bridges and return accepted bridges plus diagnostics."""
    segments = []
    for sid, a, b in wire_segments:
        segments.append(
            (
                sid,
                (float(a[0]), float(a[1])),
                (float(b[0]), float(b[1])),
            )
        )
    if len(segments) < 2:
        return {
            "bridges": [],
            "candidates": [],
            "rejected": [],
            "stats": {"segments": len(segments), "candidates": 0, "accepted": 0},
        }
    comps = _component_records(components)
    width_map = _stroke_width_map(wire_strokes)
    if width_map:
        widths_sorted = sorted(width_map.values())
        median_width = widths_sorted[len(widths_sorted) // 2]
    else:
        median_width = 1.0
    median_width = max(0.25, float(median_width))
    # Geometric scale hint: median characteristic component bbox span relative
    # to line width.  It is kept as evidence and used for component-body
    # clearances; it does not replace local line width.
    spans = []
    for comp in comps:
        bbox = comp["bbox"]
        if bbox:
            spans.append(max(bbox[2] - bbox[0], bbox[3] - bbox[1]))
    scale_hint = max(1.0, sorted(spans)[len(spans) // 2] if spans else 10.0 * median_width)

    # Initial connectivity of existing drawn wire segments.
    dsu = _DSU(len(segments))
    first_by_stroke = {}
    for index, (sid, a, b) in enumerate(segments):
        if sid in first_by_stroke:
            dsu.union(first_by_stroke[sid], index)
        else:
            first_by_stroke[sid] = index
    touch_tol = 0.08
    for i in range(len(segments)):
        _, a, b = segments[i]
        for j in range(i + 1, len(segments)):
            _, c, d = segments[j]
            if dsu.find(i) == dsu.find(j):
                continue
            if _segments_touch(a, b, c, d, touch_tol):
                dsu.union(i, j)
    # Explicit junction dots merge their incident segments.
    dot_points = []
    for dot in dots or ():
        point = dot.get("point") if isinstance(dot, dict) else dot
        if isinstance(point, (list, tuple)) and len(point) >= 2:
            dot_point = (float(point[0]), float(point[1]))
            dot_points.append(dot_point)
            incident = [
                idx
                for idx, (_, a, b) in enumerate(segments)
                if _point_segment_distance(dot_point, a, b) <= 0.9
            ]
            for other in incident[1:]:
                dsu.union(incident[0], other)
    t_point_list = []
    for item in t_points or ():
        point = item.get("point") if isinstance(item, dict) else item
        if isinstance(point, (list, tuple)) and len(point) >= 2:
            t_point_list.append((float(point[0]), float(point[1])))

    # Attach component pins to wire islands using the same touch/snap window
    # as the graph resolver (<=0.65 touch, otherwise nearest <=1.9 snap).
    pin_records = []
    for comp in comps:
        for pin in comp["pins"]:
            pin_records.append(
                {
                    "comp": comp,
                    "pin": pin,
                    "id": (comp["index"], pin["index"]),
                    "point": pin["point"],
                }
            )
    root_pins = defaultdict(set)
    pin_touching_segments = {}
    for record in pin_records:
        point = record["point"]
        distances = [
            _point_segment_distance(point, a, b)
            for _, a, b in segments
        ]
        touching = [idx for idx, dist in enumerate(distances) if dist <= 0.65]
        pin_touching_segments[record["id"]] = touching
        if touching:
            for idx in touching:
                root_pins[dsu.find(idx)].add(record["id"])
        else:
            if distances:
                nearest = min(range(len(distances)), key=lambda idx: distances[idx])
                if distances[nearest] <= 1.9:
                    root_pins[dsu.find(nearest)].add(record["id"])

    candidates = []
    for i in range(len(segments)):
        sidi, a, b = segments[i]
        width_i = _width_for_sid(sidi, width_map, median_width)
        for p_index in (0, 1):
            for j in range(len(segments)):
                if i == j:
                    continue
                sidj = segments[j][0]
                width_j = _width_for_sid(sidj, width_map, median_width)
                for raw in _candidate_endpoints(
                    segments, i, j, p_index, max_gap=max_gap
                ):
                    if raw["gap"] < min_gap:
                        continue
                    local_width = max(width_i, width_j, 0.2)
                    lateral = raw["lateral"]
                    if raw["relation"] == "collinear":
                        if lateral > max(0.42, 0.3 * local_width, 0.28 * raw["gap"]):
                            continue
                    raw["strokes"] = [sidi, sidj]
                    raw["mid"] = (
                        (raw["p"][0] + raw["q"][0]) / 2.0,
                        (raw["p"][1] + raw["q"][1]) / 2.0,
                    )
                    raw["line_width"] = round(local_width, 4)
                    raw["line_width_ratio"] = round(raw["gap"] / local_width, 4)
                    raw["scale_hint"] = round(scale_hint, 4)
                    raw["geometry_quality"] = {
                        "collinear": 3.0,
                        "corner": 2.4,
                        "T": 2.0,
                    }[raw["relation"]]
                    candidates.append(raw)

    # Stable processing order: smallest slack first, then cleaner geometry.
    candidates.sort(
        key=lambda item: (
            round(item["gap"], 6),
            -item["geometry_quality"],
            round(item["p"][0], 4),
            round(item["p"][1], 4),
            round(item["q"][0], 4),
            round(item["q"][1], 4),
            str(item["strokes"]),
        )
    )

    accepted = []
    rejected = []
    accepted_segments = []  # (a, b, representative_original_segment_index)

    # Two independent wire ends approaching the same interior point of a
    # floating segment from different sides are a chain-hop ambiguity: bridging
    # both would route a synthetic connection through that segment's interior.
    interior_by_target = defaultdict(list)
    for index, cand in enumerate(candidates):
        if cand["relation"] == "T" and cand.get("interior"):
            interior_by_target[cand["j"]].append(index)
    ambiguous_indices = set()
    for target_indices in interior_by_target.values():
        for a_index in range(len(target_indices)):
            for b_index in range(a_index + 1, len(target_indices)):
                first = candidates[target_indices[a_index]]
                second = candidates[target_indices[b_index]]
                if _dist(first["q"], second["q"]) <= 0.8:
                    ambiguous_indices.add(target_indices[a_index])
                    ambiguous_indices.add(target_indices[b_index])

    for cand_index, cand in enumerate(candidates):
        if cand_index in ambiguous_indices:
            rejected.append(
                {
                    **cand,
                    "reason": "ambiguous_multiple_bridges_same_target_point",
                }
            )
            continue
        i, j = cand["i"], cand["j"]
        root_i, root_j = dsu.find(i), dsu.find(j)
        if root_i == root_j:
            rejected.append({**cand, "reason": "already_connected"})
            continue
        p, q = cand["p"], cand["q"]
        local_width = float(cand["line_width"])
        local_scale_hint = _local_scale_hint(
            p,
            q,
            comps,
            scale_hint,
            gap=cand["gap"],
            local_width=local_width,
        )
        cand["scale_hint"] = round(local_scale_hint, 4)
        # Adaptive slack budget: exported slack scales with stroke weight and
        # the nearby drawing/symbol scale but never exceeds the configured
        # absolute maximum gap.  The 1.0 pt floor keeps very thin prints
        # repairable; wider strokes or larger symbols allow proportionally
        # larger slack up to max_gap.
        adaptive_limit = min(
            max_gap,
            max(4.0 * local_width, 0.08 * local_scale_hint, 1.0),
        )
        if cand["gap"] > adaptive_limit + 1e-9:
            rejected.append(
                {
                    **cand,
                    "reason": "gap_exceeds_width_scale_limit",
                    "adaptive_limit": round(adaptive_limit, 4),
                }
            )
            continue
        # Local pin contact tolerance scales with line width and drawing scale
        # and stays near the resolver's snap range.
        pin_tol = max(
            1.2,
            min(
                2.6,
                1.0 + 0.6 * local_width + 0.02 * min(local_scale_hint, 80.0),
            ),
        )
        # Candidate segment must not come close to unrelated pins in a way
        # that creates a new component short or ambiguous terminal contact.
        near_pin_ids = set()
        for record in pin_records:
            pin_point = record["point"]
            distance = _point_segment_distance(pin_point, p, q)
            if distance <= pin_tol:
                near_pin_ids.add(record["id"])
        # Combine pins already attached to both roots plus pins that the new
        # bridge segment itself passes/snaps near.
        root1_pins = set(root_pins.get(root_i, set()))
        root2_pins = set(root_pins.get(root_j, set()))
        before_pairs = _pin_pairs_within(root1_pins) | _pin_pairs_within(root2_pins)
        merged_pins = root1_pins | root2_pins | near_pin_ids
        after_pairs = _pin_pairs_within(merged_pins)
        new_short_pairs = after_pairs - before_pairs
        if new_short_pairs:
            rejected.append({**cand, "reason": "component_terminal_short"})
            continue

        # Endpoint terminal contacts: if the two bridge ends sit at distinct
        # component terminals, the gap is between components/terminals rather
        # than a wire slack.
        endpoint_contacts = {"p": set(), "q": set()}
        for record in pin_records:
            pin_point = record["point"]
            if _dist(pin_point, p) <= pin_tol:
                endpoint_contacts["p"].add(record["id"])
            if _dist(pin_point, q) <= pin_tol:
                endpoint_contacts["q"].add(record["id"])
        if endpoint_contacts["p"] and endpoint_contacts["q"]:
            if endpoint_contacts["p"] != endpoint_contacts["q"]:
                rejected.append({**cand, "reason": "distinct_terminal_contacts"})
                continue
        all_endpoint_contacts = endpoint_contacts["p"] | endpoint_contacts["q"]
        if len(all_endpoint_contacts) > 1:
            # Multiple terminal identities at one tiny gap are ambiguous even
            # if they happen to coincide with a single root pair.
            rejected.append({**cand, "reason": "multiple_terminal_contacts"})
            continue

        # The bridge may not approach an unrelated terminal already attached
        # to a different graph island (a near-miss to another component).
        foreign_pins = near_pin_ids - root1_pins - root2_pins
        if foreign_pins:
            # If a foreign pin belongs to the same component whose pin is on
            # one of the roots it was already caught as a new short above.
            # Otherwise it would be an unintended connection to another net.
            rejected.append({**cand, "reason": "unintended_terminal_contact"})
            continue

        # Check component-body crossings.  A bridge may never pass through a
        # component's inner body core.  Near the footprint edge it is allowed
        # only when one of its wire islands is already attached to that
        # component (wire repair next to its pin), never when it crosses an
        # unrelated symbol body, runs from a pin into its own body, or spans
        # two components at once.
        body_rejected = False
        body_reason = "through_component_body"
        body_margin = min(0.5 * local_width, 0.06 * local_scale_hint)
        midpoint = ((p[0] + q[0]) / 2.0, (p[1] + q[1]) / 2.0)
        body_hits = []
        for comp in comps:
            bbox = comp["bbox"]
            if bbox is None:
                continue
            if not _segment_intersects_bbox(p, q, bbox, margin=body_margin):
                continue
            body_hits.append(comp)
            core = _component_core(bbox)
            if _segment_intersects_bbox(p, q, core, margin=0.0):
                body_rejected = True
                body_reason = "through_component_core"
                break
            comp_pin_ids = {
                (comp["index"], pin["index"]) for pin in comp["pins"]
            }
            if not (root1_pins & comp_pin_ids or root2_pins & comp_pin_ids):
                body_rejected = True
                body_reason = "through_component_body"
                break
            comp_endpoint_contacts = all_endpoint_contacts & comp_pin_ids
            if comp_endpoint_contacts and _point_in_bbox(midpoint, bbox, margin=0.0):
                # A bridge starting near a terminal that reaches into the
                # component's body is an ambiguous/accidental short.
                body_rejected = True
                body_reason = "pin_into_component_body"
                break
        if len(body_hits) > 1:
            body_rejected = True
            body_reason = "bridge_intersects_multiple_component_bodies"
        if body_rejected:
            rejected.append({**cand, "reason": body_reason})
            continue

        # A large gap relative to local line width next to a component is
        # ambiguous; require the much cleaner free-wire case instead.
        near_component = False
        near_limit = max(2.0, 2.0 * local_width)
        for comp in comps:
            bbox = comp["bbox"]
            if bbox is not None:
                if _segment_intersects_bbox(p, q, bbox, margin=near_limit):
                    near_component = True
                    break
            if any(_dist(pin["point"], p) <= near_limit or _dist(pin["point"], q) <= near_limit for pin in comp["pins"]):
                near_component = True
                break
        if near_component and cand["gap"] > max(6.0 * local_width, 1.0):
            rejected.append({**cand, "reason": "ambiguous_gap_near_component"})
            continue

        # Reject bridges touching another wire island (chained false merges).
        contact_tol = max(0.4, 0.25 * local_width)
        extra_contact = None
        for k, (_, ka, kb) in enumerate(segments):
            root_k = dsu.find(k)
            if root_k in (root_i, root_j):
                continue
            if _segments_cross_or_touch(p, q, ka, kb, contact_tol):
                extra_contact = k
                break
        if extra_contact is not None:
            rejected.append({**cand, "reason": "touches_unrelated_wire"})
            continue
        # Accepted earlier synthetic bridges also count as wire islands; a new
        # bridge may not touch or cross another synthetic bridge segment
        # (prevents chaining several tiny gaps through a floating fragment).
        for oa, ob, representative in accepted_segments:
            if _segments_cross_or_touch(p, q, oa, ob, contact_tol):
                extra_contact = representative
                break
        if extra_contact is not None:
            rejected.append({**cand, "reason": "chained_bridge_contact"})
            continue

        # Keep away from a component body if the gap lies strictly inside it
        # between two distinct terminal directions (terminal corridor).  The
        # new-short check above already catches pinned scenarios; this also
        # protects unpinned leads inside the footprint.
        terminal_corridor_reject = False
        for comp in comps:
            bbox = comp["bbox"]
            if bbox is None or len(comp["pins"]) < 2:
                continue
            midpoint = (
                (p[0] + q[0]) / 2.0,
                (p[1] + q[1]) / 2.0,
            )
            if not _point_in_bbox(midpoint, bbox, margin=body_margin):
                continue
            comp_pin_ids = {(comp["index"], pin["index"]) for pin in comp["pins"]}
            attached_here = root1_pins | root2_pins
            if not (attached_here & comp_pin_ids):
                terminal_corridor_reject = True
                break
        if terminal_corridor_reject:
            rejected.append({**cand, "reason": "terminal_corridor"})
            continue

        # Accept the bridge and update connectivity with all attached pins.
        new_root = dsu.union(root_i, root_j)
        root_pins[new_root] = set(root_pins.get(root_i, set())) | set(
            root_pins.get(root_j, set())
        ) | set(near_pin_ids)
        # Clean stale root entries to keep diagnostics deterministic.
        for old_root in (root_i, root_j):
            if old_root != new_root:
                root_pins.pop(old_root, None)
        bridge = {
            "mid": cand["mid"],
            "p": p,
            "q": q,
            "strokes": list(cand["strokes"]),
            "gap": cand["gap"],
            "relation": cand["relation"],
            "line_width": cand["line_width"],
            "line_width_ratio": cand["line_width_ratio"],
            "scale_hint": cand["scale_hint"],
            "adaptive_limit": round(adaptive_limit, 4),
            "evidence": {
                "relation": cand["relation"],
                "line_width": cand["line_width"],
                "line_width_ratio": cand["line_width_ratio"],
                "scale_hint": cand["scale_hint"],
                "adaptive_limit": round(adaptive_limit, 4),
                "near_dot": any(
                    _dist(cand["mid"], dot_point) <= max(1.6, local_width)
                    for dot_point in dot_points
                ),
                "near_t_point": any(
                    _dist(cand["mid"], tpoint) <= max(1.6, local_width)
                    for tpoint in t_point_list
                ),
            },
        }
        accepted.append(bridge)
        accepted_segments.append((p, q, i))

    # Deduplicate near-identical accepted mids defensively.
    final_bridges = []
    for bridge in accepted:
        if any(_dist(bridge["mid"], kept["mid"]) <= 0.8 for kept in final_bridges):
            continue
        final_bridges.append(bridge)

    stats = {
        "segments": len(segments),
        "candidates": len(candidates),
        "accepted": len(final_bridges),
        "rejected": len(rejected),
        "components": len(comps),
        "median_width": round(median_width, 4),
        "scale_hint": round(scale_hint, 4),
    }
    return {
        "bridges": final_bridges,
        "candidates": candidates,
        "rejected": rejected,
        "stats": stats,
    }


def find_gap_bridges(
    wire_segments,
    *,
    components=(),
    wire_strokes=(),
    dots=(),
    t_points=(),
    max_gap=2.8,
    min_gap=0.2,
):
    """Return safe synthetic bridges with the legacy bridge dictionary keys."""
    result = analyze_gap_bridges(
        wire_segments,
        components=components,
        wire_strokes=wire_strokes,
        dots=dots,
        t_points=t_points,
        max_gap=max_gap,
        min_gap=min_gap,
    )
    return result["bridges"]

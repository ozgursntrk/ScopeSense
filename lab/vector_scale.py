"""Scale-equivariant local geometric scale estimation, anisotropy detection, and figure clustering.

Every cue detector in this module is homogeneous of degree 1 with respect to
uniform coordinate scaling: scaling all input geometry by any positive factor
``k`` multiplies the estimated scale by ``k`` without relying on hardcoded PDF
point (pt) windows.  Dividing figure coordinates by the estimated scale maps
any readable schematic (whether exported at 0.4x, 1.0x, or 2.5x, or embedded
inside a mixed-scale multi-figure page) into one canonical 1.0x coordinate
frame where downstream symbol, wire, gap-guard, and net-resolver tolerances
behave consistently.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict

from .circuit_graph import point_segment_distance

# Canonical 1.0x physical feature sizes (in PDF points) matching the sweet spot
# of the offline vector engine and immutable NetResolver.
CANONICAL_ZIGZAG_AMP = 4.0
CANONICAL_ZIGZAG_LEN = 24.0
CANONICAL_BOX_SHORT = 8.0
CANONICAL_BOX_LONG = 26.0
CANONICAL_CAP_PLATE = 15.0
CANONICAL_GROUND_BAR = 15.0
CANONICAL_MOS_SPAN = 17.0
CANONICAL_SOURCE_DIAM = 24.0
CANONICAL_NODE_DOT = 3.4
CANONICAL_TRI_SMALL = 14.0
CANONICAL_TRI_OPAMP = 42.0
CANONICAL_TEXT_HEIGHT = 8.5
CANONICAL_SEG_Q25 = 8.5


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


def _bbox_union(boxes):
    boxes = [b for b in boxes if b]
    if not boxes:
        return (0.0, 0.0, 0.0, 0.0)
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _bbox_gap(a, b):
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def _bbox_center(b):
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def _point_bbox_dist(p, b):
    dx = max(b[0] - p[0], 0.0, p[0] - b[2])
    dy = max(b[1] - p[1], 0.0, p[1] - b[3])
    return math.hypot(dx, dy)


def _segments_intersect(a1, a2, b1, b2):
    def _orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    o1 = _orient(a1, a2, b1)
    o2 = _orient(a1, a2, b2)
    o3 = _orient(b1, b2, a1)
    o4 = _orient(b1, b2, a2)
    if (o1 * o2 < 0.0) and (o3 * o4 < 0.0):
        return True
    return False


def _segment_segment_dist(a1, a2, b1, b2):
    if _segments_intersect(a1, a2, b1, b2):
        return 0.0
    return min(
        point_segment_distance(a1, b1, b2),
        point_segment_distance(a2, b1, b2),
        point_segment_distance(b1, a1, a2),
        point_segment_distance(b2, a1, a2),
    )


def _point_in_poly(pt, poly):
    """Ray-casting point-in-polygon test (exact at any rotation)."""
    if len(poly) < 3:
        return False
    x, y = pt[0], pt[1]
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def _stroke_gap_within(s1, s2, limit):
    """Return True iff the true geometric distance between strokes ``s1`` and ``s2`` is <= ``limit``."""
    if _bbox_gap(s1["bbox"], s2["bbox"]) > limit:
        return False
    pts1 = s1.get("points") or ()
    pts2 = s2.get("points") or ()
    if not pts1 or not pts2:
        return False
    if len(pts1) == 1 and len(pts2) == 1:
        return _dist(pts1[0], pts2[0]) <= limit
    # A filled polygon (e.g. circuit panel fill, filled dot, or filled symbol body)
    # contains any stroke whose vertex lies inside its interior (exact at any rotation).
    if s1.get("filled") and not s1.get("stroked") and len(pts1) >= 3:
        if any(_point_in_poly(p, pts1) for p in (pts2[0], pts2[-1])):
            return True
    if s2.get("filled") and not s2.get("stroked") and len(pts2) >= 3:
        if any(_point_in_poly(p, pts2) for p in (pts1[0], pts1[-1])):
            return True
    # Downsample very dense curves slightly while keeping endpoints exact.
    if len(pts1) > 20:
        step1 = max(1, len(pts1) // 16)
        pts1 = tuple(pts1[::step1]) + (pts1[-1],)
    if len(pts2) > 20:
        step2 = max(1, len(pts2) // 16)
        pts2 = tuple(pts2[::step2]) + (pts2[-1],)
    segs1 = list(zip(pts1, pts1[1:])) if len(pts1) >= 2 else [(pts1[0], pts1[0])]
    segs2 = list(zip(pts2, pts2[1:])) if len(pts2) >= 2 else [(pts2[0], pts2[0])]
    for a1, a2 in segs1:
        ax0, ax1 = (a1[0], a2[0]) if a1[0] <= a2[0] else (a2[0], a1[0])
        ay0, ay1 = (a1[1], a2[1]) if a1[1] <= a2[1] else (a2[1], a1[1])
        for b1, b2 in segs2:
            bx0, bx1 = (b1[0], b2[0]) if b1[0] <= b2[0] else (b2[0], b1[0])
            by0, by1 = (b1[1], b2[1]) if b1[1] <= b2[1] else (b2[1], b1[1])
            if max(ax0 - bx1, bx0 - ax1, 0.0) > limit or max(ay0 - by1, by0 - ay1, 0.0) > limit:
                continue
            if _segment_segment_dist(a1, a2, b1, b2) <= limit:
                return True
    return False


def _core_gap_within(core_a, core_b, limit):
    """Return True iff true stroke-to-stroke gap between two cores is <= ``limit``."""
    if _bbox_gap(core_a["bbox"], core_b["bbox"]) > limit:
        return False
    sa = core_a["strokes"]
    sb = core_b["strokes"]
    if len(sa) > len(sb):
        sa, sb = sb, sa
    for s1 in sa:
        if _bbox_gap(s1["bbox"], core_b["bbox"]) > limit and _bbox_gap(s1["bbox"], core_a["bbox"]) > limit:
            continue
        for s2 in sb:
            if _stroke_gap_within(s1, s2, limit):
                return True
    return False


def _figure_obb(figure):
    """Return cached oriented bounding box ``(theta_rad, u0, v0, u1, v1)`` for ``figure``."""
    cached = figure.get("_obb")
    if cached is not None:
        return cached
    ori = figure.get("orientation_info") or {}
    theta_deg = float(ori.get("theta_deg", 0.0))
    if abs(theta_deg) < 0.08:
        b = figure["bbox"]
        obb = (0.0, float(b[0]), float(b[1]), float(b[2]), float(b[3]))
    else:
        rad = math.radians(-theta_deg)
        c, s = math.cos(rad), math.sin(rad)
        us, vs = [], []
        for st in figure.get("drawable") or figure.get("strokes") or ():
            for px, py in st.get("points") or ():
                us.append(c * px - s * py)
                vs.append(s * px + c * py)
        if us and vs:
            obb = (rad, min(us), min(vs), max(us), max(vs))
        else:
            b = figure["bbox"]
            obb = (0.0, float(b[0]), float(b[1]), float(b[2]), float(b[3]))
    figure["_obb"] = obb
    return obb


def point_to_figure_dist(point, figure):
    """Return rotation-safe distance from ``point`` to ``figure``'s oriented bounding box."""
    rad, u0, v0, u1, v1 = _figure_obb(figure)
    px, py = float(point[0]), float(point[1])
    if rad == 0.0:
        return _point_bbox_dist((px, py), (u0, v0, u1, v1))
    c, s = math.cos(rad), math.sin(rad)
    u = c * px - s * py
    v = s * px + c * py
    return _point_bbox_dist((u, v), (u0, v0, u1, v1))


def estimate_figure_scale_oriented(drawable, fills=(), labels=(), bbox=None, orientation_info=None):
    """Estimate figure scale after aligning to the figure's local orthogonal frame.

    Returns ``(scale_info, orientation_info)``.  On axis-aligned figures
    (``|theta| < 0.08`` and ``|shear| < 0.08``), delegates directly to
    :func:`estimate_figure_scale` with zero overhead.
    """
    from . import vector_orientation, vector_transform

    all_boxes = [s["bbox"] for s in [*drawable, *fills] if s.get("bbox")]
    if bbox is None:
        bbox = _bbox_union(all_boxes)
    if orientation_info is None:
        orientation_info = vector_orientation.estimate_figure_orientation(
            drawable, fills, labels, bbox
        )
    theta = float(orientation_info.get("theta_deg", 0.0))
    shear = float(orientation_info.get("shear_deg", 0.0))
    if abs(theta) < 0.08 and abs(shear) < 0.08:
        return estimate_figure_scale(drawable, fills, labels, bbox), orientation_info

    # Align figure at unit scale (1.0) so all parallel-bar, box, MOSFET, and
    # text-height scale cues fire identically regardless of figure rotation.
    fig_stub = {"drawable": drawable, "fills": fills, "labels": labels, "bbox": bbox}
    frame = vector_transform.AffineFrame.for_figure(
        fig_stub, theta_deg=theta, shear_deg=shear, sx=1.0, sy=1.0
    )
    aligned, _ = frame.transform_figure(fig_stub)
    scale_info = estimate_figure_scale(
        aligned["drawable"], aligned["fills"], aligned["labels"], aligned["bbox"]
    )
    return scale_info, orientation_info


def _weighted_median(values, weights):
    if not values:
        return 0.0
    pairs = sorted(zip(values, weights), key=lambda item: item[0])
    total = sum(w for _, w in pairs)
    if total <= 0:
        return statistics.median(values)
    acc = 0.0
    half = total / 2.0
    for val, w in pairs:
        acc += w
        if acc >= half:
            return val
    return pairs[-1][0]


def _dedup_points(pts, tol):
    out = []
    for raw in pts or ():
        p = (float(raw[0]), float(raw[1]))
        if not out or _dist(out[-1], p) > tol:
            out.append(p)
    if len(out) >= 2 and _dist(out[0], out[-1]) <= tol:
        out.pop()
    return out


def _detect_ellipses(drawable, fills, fig_diag):
    """Detect closed smooth circles/ellipses using strictly scale-free criteria."""
    ellipses = []
    seen = []
    min_dim = 0.003 * fig_diag
    max_dim = 0.42 * fig_diag

    for stroke in [*drawable, *fills]:
        pts = stroke.get("points") or ()
        if len(pts) < 8:
            continue
        is_closed = bool(stroke.get("closed"))
        if not is_closed and stroke.get("curved") and len(pts) >= 8:
            b = stroke["bbox"]
            sz = max(b[2] - b[0], b[3] - b[1], 1e-6)
            is_closed = _dist(pts[0], pts[-1]) <= 0.12 * sz
        if not is_closed:
            continue
        b = stroke["bbox"]
        w, h = b[2] - b[0], b[3] - b[1]
        if w <= min_dim or h <= min_dim or max(w, h) > max_dim:
            continue
        aspect = w / h
        if not (0.35 <= aspect <= 2.85):
            continue
        cx, cy = (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0
        rx, ry = w / 2.0, h / 2.0
        # Fit axis-aligned ellipse: ((x-cx)/rx)^2 + ((y-cy)/ry)^2 == 1.
        errs = [
            abs(((p[0] - cx) / rx) ** 2 + ((p[1] - cy) / ry) ** 2 - 1.0)
            for p in pts
        ]
        if not errs or max(errs) > 0.28:
            continue
        # Reject rectangles/polygons whose vertices cluster at 4 corners: an
        # ellipse has points well-distributed in angular quadrants.
        if not stroke.get("curved") and len(pts) < 12:
            continue
        eq_diam = math.sqrt(w * h)
        # Deduplicate overlapping fill + stroke of the same circle.
        dup = False
        for ex in seen:
            if _dist(ex["center"], (cx, cy)) <= 0.25 * max(ex["diam"], eq_diam):
                if eq_diam > ex["diam"]:
                    ex["diam"] = eq_diam
                    ex["w"] = w
                    ex["h"] = h
                    ex["aspect"] = aspect
                    ex["bbox"] = b
                dup = True
                break
        if not dup:
            entry = {
                "center": (cx, cy),
                "w": w,
                "h": h,
                "diam": eq_diam,
                "aspect": aspect,
                "bbox": b,
                "id": stroke.get("id"),
                "curved": bool(stroke.get("curved")),
            }
            seen.append(entry)
            ellipses.append(entry)
    return ellipses


def _detect_zigzags_scale_free(drawable, fig_diag):
    """Detect single-stroke and split-chain zigzags using only dimensionless ratios."""
    scales = []
    orient_ratios = {"h": [], "v": []}
    min_span = 0.01 * fig_diag
    max_span = 0.55 * fig_diag

    # 1. Single-stroke zigzag polylines (including leads + zigzag body).
    for stroke in drawable:
        if stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke.get("points") or ()
        if len(pts) < 6 or len(pts) > 30:
            continue
        # Slide window over sub-polylines if stroke has leading/trailing wire leads.
        best_body = None
        for i in range(len(pts)):
            for j in range(i + 5, min(len(pts), i + 20)):
                sub = pts[i : j + 1]
                p0, p1 = sub[0], sub[-1]
                span = _dist(p0, p1)
                if not (min_span <= span <= max_span):
                    continue
                u = _unit(_sub(p1, p0))
                n = (-u[1], u[0])
                ts = [_dot(_sub(p, p0), u) for p in sub]
                if any(b < a - 0.02 * span for a, b in zip(ts, ts[1:])):
                    continue
                ds = [_dot(_sub(p, p0), n) for p in sub]
                mx = max(abs(d) for d in ds)
                if not (0.04 * span <= mx <= 0.55 * span):
                    continue
                if abs(ds[0]) > 0.25 * mx or abs(ds[-1]) > 0.25 * mx:
                    continue
                bends = [
                    (idx, 1 if d > 0.50 * mx else (-1 if d < -0.50 * mx else 0))
                    for idx, d in enumerate(ds)
                ]
                nz = [(idx, sgn) for idx, sgn in bends if sgn != 0]
                if len(nz) < 4 or len(nz) > 12:
                    continue
                if any(a[1] == b[1] for a, b in zip(nz, nz[1:])):
                    continue
                amps = [abs(ds[idx]) for idx, _ in nz]
                if min(amps) < 0.60 * mx:
                    continue
                # Extract tight zigzag body between first & last zero-crossings.
                key = (len(nz), span)
                if best_body is None or key > best_body[0]:
                    best_body = (key, span, mx, u)
        if best_body is not None:
            _, span, mx, u = best_body
            s_val = math.sqrt((mx / CANONICAL_ZIGZAG_AMP) * (span / CANONICAL_ZIGZAG_LEN))
            scales.append(s_val)
            if abs(u[0]) > 0.9:
                orient_ratios["h"].append((span, mx))
            elif abs(u[1]) > 0.9:
                orient_ratios["v"].append((span, mx))

    # 2. Split 2-point diagonal segment chains (e.g. N10 resistor drawn as separate strokes).
    diag_segs = []
    for stroke in drawable:
        if stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke.get("points") or ()
        if len(pts) != 2:
            continue
        a, b = pts[0], pts[1]
        dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
        L = math.hypot(dx, dy)
        if not (0.004 * fig_diag <= L <= 0.12 * fig_diag):
            continue
        if min(dx, dy) < 0.18 * L:
            continue
        diag_segs.append((stroke["id"], a, b, L))

    if len(diag_segs) >= 5:
        med_seg = statistics.median(item[3] for item in diag_segs)
        join_tol = max(1e-3, 0.18 * med_seg)
        nodes = []

        def node_id(pt):
            for idx, ex in enumerate(nodes):
                if _dist(pt, ex) <= join_tol:
                    return idx
            nodes.append(pt)
            return len(nodes) - 1

        edges = []
        adj = defaultdict(list)
        for sid, a, b, L in diag_segs:
            u, v = node_id(a), node_id(b)
            if u != v:
                eidx = len(edges)
                edges.append((u, v))
                adj[u].append((eidx, v))
                adj[v].append((eidx, u))
        seen = set()
        for seed in range(len(edges)):
            if seed in seen:
                continue
            comp = set()
            comp_nodes = set()
            stack = [seed]
            while stack:
                cur = stack.pop()
                if cur in comp:
                    continue
                comp.add(cur)
                u, v = edges[cur]
                comp_nodes.update((u, v))
                for nb, _ in adj[u] + adj[v]:
                    if nb not in comp:
                        stack.append(nb)
            seen.update(comp)
            if not (5 <= len(comp) <= 13):
                continue
            deg = {n: 0 for n in comp_nodes}
            for eidx in comp:
                u, v = edges[eidx]
                deg[u] += 1
                deg[v] += 1
            ends = [n for n, d in deg.items() if d == 1]
            if len(ends) != 2 or any(d not in (1, 2) for d in deg.values()):
                continue
            # Walk chain from ends[0] to ends[1].
            path = [ends[0]]
            walked = set()
            cur = ends[0]
            while True:
                opts = [(e, nxt) for e, nxt in adj[cur] if e in comp and e not in walked]
                if not opts:
                    break
                e, nxt = opts[0]
                walked.add(e)
                path.append(nxt)
                cur = nxt
            if len(walked) != len(comp):
                continue
            cpts = [nodes[n] for n in path]
            p0, p1 = cpts[0], cpts[-1]
            span = _dist(p0, p1)
            if span <= min_span:
                continue
            u = _unit(_sub(p1, p0))
            n = (-u[1], u[0])
            ts = [_dot(_sub(p, p0), u) for p in cpts]
            ds = [_dot(_sub(p, p0), n) for p in cpts]
            if any(b <= a + 0.002 * span for a, b in zip(ts, ts[1:])):
                continue
            mx = max(abs(d) for d in ds)
            if not (0.04 * span <= mx <= 0.55 * span):
                continue
            interior = ds[1:-1]
            if len(interior) < 4 or any(abs(v) < 0.50 * mx for v in interior):
                continue
            signs = [1 if v > 0 else -1 for v in interior]
            if any(a == b for a, b in zip(signs, signs[1:])):
                continue
            s_val = math.sqrt((mx / CANONICAL_ZIGZAG_AMP) * (span / CANONICAL_ZIGZAG_LEN))
            scales.append(s_val)

    return scales, orient_ratios


def _detect_parallel_motifs_scale_free(drawable, fig_diag):
    """Scale-free detection of capacitor plates, ground stacks, and 3-island MOSFETs."""
    bars = []
    min_len = 0.004 * fig_diag
    max_len = 0.25 * fig_diag
    for stroke in drawable:
        if stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke.get("points") or ()
        if len(pts) != 2:
            continue
        a, b = pts[0], pts[1]
        L = _dist(a, b)
        if not (min_len <= L <= max_len):
            continue
        u = _unit(_sub(b, a))
        # Canonical direction.
        if u[1] < -1e-6 or (abs(u[1]) <= 1e-6 and u[0] < 0):
            a, b = b, a
            u = (-u[0], -u[1])
        # Keep axis-aligned or nearly axis-aligned bars.
        if min(abs(u[0]), abs(u[1])) > 0.08:
            continue
        axis = "v" if abs(u[1]) > abs(u[0]) else "h"
        mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
        bars.append({"id": stroke["id"], "a": a, "b": b, "mid": mid, "len": L, "u": u, "axis": axis})

    # Collect all open segments for lead verification.
    all_segs = []
    for stroke in drawable:
        if stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke.get("points") or ()
        if len(pts) > 8:
            continue
        for a, b in zip(pts, pts[1:]):
            if _dist(a, b) > 0.002 * fig_diag:
                all_segs.append((stroke["id"], a, b))

    def has_mid_lead(bar, direction):
        tol = max(0.08 * bar["len"], 1e-3)
        for sid, a, b in all_segs:
            if sid == bar["id"]:
                continue
            for end, far in ((a, b), (b, a)):
                if _dist(end, bar["mid"]) > tol:
                    continue
                v = _sub(far, end)
                if _length(v) >= 0.20 * bar["len"] and _dot(_unit(v), direction) >= 0.72:
                    return True
        return False

    # 1. Stacked ground bars (3 decreasing centered bars with perpendicular stem).
    gnd_scales = []
    gnd_used = set()
    for bar in sorted(bars, key=lambda x: -x["len"]):
        if bar["id"] in gnd_used:
            continue
        n = (-bar["u"][1], bar["u"][0])
        for side in (-1, 1):
            signed = []
            for other in bars:
                if other is bar or other["id"] in gnd_used or other["axis"] != bar["axis"]:
                    continue
                if other["len"] >= bar["len"] * 0.94:
                    continue
                delta = _sub(other["mid"], bar["mid"])
                off = _dot(delta, n)
                if off * side <= 0.06 * bar["len"]:
                    continue
                gap = abs(off)
                if gap > 0.65 * bar["len"]:
                    continue
                along = abs(_dot(delta, bar["u"]))
                if along > 0.16 * bar["len"]:
                    continue
                signed.append((gap, other))
            signed.sort(key=lambda item: item[0])
            accepted = []
            last_len = bar["len"]
            last_gap = 0.0
            for gap, other in signed:
                if gap <= last_gap + 0.04 * bar["len"]:
                    continue
                if other["len"] > last_len * 0.92 or other["len"] < last_len * 0.18:
                    continue
                accepted.append(other)
                last_len = other["len"]
                last_gap = gap
            if len(accepted) >= 2 and has_mid_lead(bar, (-n[0] * side, -n[1] * side)):
                gnd_used.add(bar["id"])
                for o in accepted:
                    gnd_used.add(o["id"])
                gnd_scales.append(bar["len"] / CANONICAL_GROUND_BAR)
                break

    # 2. Parallel-plate capacitors (2 equal parallel bars with outward midpoint leads).
    cap_scales = []
    cap_used = set(gnd_used)
    for i, p in enumerate(bars):
        if p["id"] in cap_used:
            continue
        for j in range(i + 1, len(bars)):
            q = bars[j]
            if q["id"] in cap_used or q["axis"] != p["axis"]:
                continue
            max_l = max(p["len"], q["len"])
            if abs(p["len"] - q["len"]) > 0.22 * max_l:
                continue
            delta = _sub(q["mid"], p["mid"])
            gap = _length(delta)
            if not (0.10 * max_l <= gap <= 0.85 * max_l):
                continue
            along = abs(_dot(delta, p["u"]))
            if along > 0.16 * max_l:
                continue
            norm = _unit(delta)
            if has_mid_lead(p, (-norm[0], -norm[1])) and has_mid_lead(q, norm):
                cap_used.add(p["id"])
                cap_used.add(q["id"])
                cap_scales.append(((p["len"] + q["len"]) / 2.0) / CANONICAL_CAP_PLATE)
                break

    # 3. 3-island broken-channel MOSFETs (3 collinear equal short bars + parallel gate).
    mos_scales = []
    seen_triples = set()
    for seed in bars:
        if seed["id"] in cap_used or seed["len"] > 0.08 * fig_diag:
            continue
        u = seed["u"]
        n = (-u[1], u[0])
        ref = seed["mid"]
        group = []
        for b in bars:
            if b["id"] in cap_used or b["axis"] != seed["axis"]:
                continue
            if abs(_dot(_sub(b["mid"], ref), n)) <= 0.14 * max(seed["len"], b["len"]):
                s0 = _dot(_sub(b["a"], ref), u)
                s1 = _dot(_sub(b["b"], ref), u)
                group.append((min(s0, s1), max(s0, s1), b))
        if len(group) < 3:
            continue
        group.sort(key=lambda item: item[0])
        for k in range(len(group) - 2):
            win = group[k : k + 3]
            key = tuple(sorted(item[2]["id"] for item in win))
            if key in seen_triples:
                continue
            lens = [item[2]["len"] for item in win]
            avg_l = sum(lens) / 3.0
            if min(lens) < 0.55 * max(lens):
                continue
            g1 = win[1][0] - win[0][1]
            g2 = win[2][0] - win[1][1]
            if g1 <= 0.12 * avg_l or g2 <= 0.12 * avg_l:
                continue
            if g1 > 2.2 * avg_l or g2 > 2.2 * avg_l:
                continue
            if abs(g1 - g2) > 0.48 * max(g1, g2):
                continue
            span = win[2][1] - win[0][0]
            # Confirm a parallel gate segment sits beside the 3 islands.
            ch_mid = (
                ref[0] + u[0] * (win[0][0] + win[2][1]) / 2.0,
                ref[1] + u[1] * (win[0][0] + win[2][1]) / 2.0,
            )
            has_gate = False
            for sid, ga, gb in all_segs:
                if sid in key:
                    continue
                gl = _dist(ga, gb)
                if not (0.48 * span <= gl <= 1.45 * span):
                    continue
                if abs(_cross(_unit(_sub(gb, ga)), u)) > 0.12:
                    continue
                gm = ((ga[0] + gb[0]) / 2.0, (ga[1] + gb[1]) / 2.0)
                perp = abs(_dot(_sub(gm, ch_mid), n))
                along = abs(_dot(_sub(gm, ch_mid), u))
                if 0.04 * span <= perp <= 0.55 * span and along <= 0.38 * span:
                    has_gate = True
                    break
            if has_gate:
                seen_triples.add(key)
                mos_scales.append(span / CANONICAL_MOS_SPAN)

    return cap_scales, gnd_scales, mos_scales


def _detect_triangles_and_boxes_scale_free(drawable, fills, fig_diag):
    """Scale-free detection of box resistors and diode/ground/op-amp triangles."""
    box_scales = []
    small_tri_scales = []
    opamp_tri_scales = []
    min_sz = 0.012 * fig_diag
    max_sz = 0.42 * fig_diag

    open_segs = []
    for s in drawable:
        if s.get("closed") or s.get("curved"):
            continue
        pts = s.get("points") or ()
        if len(pts) <= 8:
            for a, b in zip(pts, pts[1:]):
                if _dist(a, b) > 0.002 * fig_diag:
                    open_segs.append((s["id"], a, b))

    seen_tris = []
    for stroke in [*drawable, *fills]:
        if not stroke.get("closed") or stroke.get("curved"):
            continue
        b = stroke["bbox"]
        w, h = b[2] - b[0], b[3] - b[1]
        sz = max(w, h)
        if not (min_sz <= sz <= max_sz):
            continue
        pts = _dedup_points(stroke.get("points"), tol=0.02 * sz)
        # Box resistor: 4 orthogonal corners with 1.55 <= long/short <= 8.0.
        if len(pts) == 4 and stroke.get("stroked"):
            edges = [_sub(pts[(i + 1) % 4], pts[i]) for i in range(4)]
            lens = [_length(e) for e in edges]
            if min(lens) > 0 and all(
                abs(_dot(_unit(edges[i]), _unit(edges[(i + 1) % 4]))) <= 0.14
                for i in range(4)
            ):
                short_l = min((lens[0] + lens[2]) / 2.0, (lens[1] + lens[3]) / 2.0)
                long_l = max((lens[0] + lens[2]) / 2.0, (lens[1] + lens[3]) / 2.0)
                if 1.55 <= long_l / max(short_l, 1e-6) <= 8.0:
                    box_scales.append(
                        math.sqrt((short_l / CANONICAL_BOX_SHORT) * (long_l / CANONICAL_BOX_LONG))
                    )
        # Isosceles triangle: 3 corners.
        elif len(pts) == 3:
            # Tiny filled-only triangles (< 2.4% of figure diagonal) are typically
            # transistor emitter/bulk arrowheads rather than diode/ground bodies.
            if not stroke.get("stroked") and sz < 0.024 * fig_diag:
                continue
            c = ((pts[0][0] + pts[1][0] + pts[2][0]) / 3.0, (pts[0][1] + pts[1][1] + pts[2][1]) / 3.0)
            if any(_dist(c, ex) <= 0.15 * sz for ex in seen_tris):
                continue
            for apex_idx in range(3):
                apex = pts[apex_idx]
                p1, p2 = pts[(apex_idx + 1) % 3], pts[(apex_idx + 2) % 3]
                base_l = _dist(p1, p2)
                s1, s2 = _dist(p1, apex), _dist(p2, apex)
                if base_l <= 0 or abs(s1 - s2) > 0.20 * max(s1, s2):
                    continue
                height = point_segment_distance(apex, p1, p2)
                ratio = height / base_l
                if not (0.35 <= ratio <= 1.20):
                    continue
                # Count distinct wire contacts on the base AND internal short glyph
                # strokes (+/- signs) to distinguish op-amp vs diode/ground triangles.
                base_contacts = []
                tol = max(0.08 * base_l, 1e-3)
                internal_glyphs = 0
                tri_box = (
                    min(pts[0][0], pts[1][0], pts[2][0]),
                    min(pts[0][1], pts[1][1], pts[2][1]),
                    max(pts[0][0], pts[1][0], pts[2][0]),
                    max(pts[0][1], pts[1][1], pts[2][1]),
                )
                for sid, wa, wb in open_segs:
                    if sid == stroke.get("id"):
                        continue
                    seg_l = _dist(wa, wb)
                    if (
                        0.03 * base_l <= seg_l <= 0.22 * base_l
                        and tri_box[0] < (wa[0] + wb[0]) / 2.0 < tri_box[2]
                        and tri_box[1] < (wa[1] + wb[1]) / 2.0 < tri_box[3]
                    ):
                        internal_glyphs += 1
                    for end in (wa, wb):
                        if point_segment_distance(end, p1, p2) <= tol:
                            if not any(_dist(end, bc) <= 0.15 * base_l for bc in base_contacts):
                                base_contacts.append(end)
                if len(base_contacts) >= 2 or internal_glyphs >= 2:
                    opamp_tri_scales.append(base_l / CANONICAL_TRI_OPAMP)
                    seen_tris.append(c)
                    break
                if len(base_contacts) == 1:
                    small_tri_scales.append(base_l / CANONICAL_TRI_SMALL)
                    seen_tris.append(c)
                    break

    return box_scales, small_tri_scales, opamp_tri_scales


def estimate_anisotropy(ellipses, orient_ratios=None):
    """Estimate non-uniform X/Y aspect ratio (sx / sy) from axis-aligned ellipses.

    Returns ``(rho, is_anisotropic)``.  Stays strictly 1.0 (isotropic) unless
    consistent ellipse evidence shows genuine X/Y stretching (|log(rho)| >= 0.14).
    """
    if ellipses:
        # Prefer larger curved circles (source bodies) alongside dots, weighting
        # curved circles higher than tiny polygonal markers.
        ratios = []
        weights = []
        for item in ellipses:
            r = item["aspect"]
            if 0.38 <= r <= 2.65:
                ratios.append(r)
                weights.append(2.0 if item["curved"] else 1.0)
        if ratios:
            log_ratios = [math.log(r) for r in ratios]
            med_log = _weighted_median(log_ratios, weights)
            if abs(med_log) >= 0.14:
                # Require strong majority agreement (>= 70% of weight within +/- 0.18 in log space)
                # so mixed isotropic circles + 1-2 oblong decorations never trigger stretching.
                total_w = sum(weights)
                agree_w = sum(w for lr, w in zip(log_ratios, weights) if abs(lr - med_log) <= 0.18)
                if agree_w >= 0.70 * total_w:
                    rho = max(0.42, min(2.40, math.exp(med_log)))
                    return rho, True
            # Direct circular/elliptical evidence already measured sx/sy; never override
            # isotropic circles with H-vs-V resistor span differences.
            return 1.0, False
    # Secondary cue when zero ellipses exist: compare H vs V zigzag amplitude/span ratios.
    if orient_ratios and orient_ratios.get("h") and orient_ratios.get("v"):
        h_ratio = statistics.median(mx / span for span, mx in orient_ratios["h"] if span > 0)
        v_ratio = statistics.median(mx / span for span, mx in orient_ratios["v"] if span > 0)
        if h_ratio > 0 and v_ratio > 0:
            # Under (sx, sy), H zigzag has mx/span scaled by sy/sx, V zigzag by sx/sy -> sqrt(v/h) = sx/sy!
            rho = math.sqrt(v_ratio / h_ratio)
            if abs(math.log(rho)) >= 0.22 and 0.45 <= rho <= 2.25:
                return rho, True
    return 1.0, False


def estimate_figure_scale(drawable, fills=(), labels=(), bbox=None):
    """Estimate intrinsic geometric scale ``s`` (and anisotropy ``sx, sy``) for one figure.

    Purely homogeneous of degree 1: scaling input geometry by ``k`` multiplies
    the returned ``scale``, ``sx``, and ``sy`` by ``k``.
    """
    all_boxes = [s["bbox"] for s in [*drawable, *fills] if s.get("bbox")]
    if bbox is None:
        bbox = _bbox_union(all_boxes)
    fig_w = max(0.0, bbox[2] - bbox[0])
    fig_h = max(0.0, bbox[3] - bbox[1])
    fig_diag = math.hypot(fig_w, fig_h)
    if fig_diag < 1e-3 or not drawable:
        return {
            "scale": 1.0,
            "sx": 1.0,
            "sy": 1.0,
            "anisotropy": 1.0,
            "anisotropic": False,
            "confidence": 0.0,
            "cues": [],
            "hypotheses": [1.0],
            "method": "empty",
        }

    ellipses = _detect_ellipses(drawable, fills, fig_diag)
    zz_scales, orient_ratios = _detect_zigzags_scale_free(drawable, fig_diag)
    rho, is_aniso = estimate_anisotropy(ellipses, orient_ratios)

    # If anisotropic stretching is detected, un-stretch a lightweight copy of
    # coordinates by (sqrt(rho), 1/sqrt(rho)) before running geometric cues so
    # circle/triangle/bar ratios are measured in isotropic aspect!
    if is_aniso:
        ax = math.sqrt(rho)
        ay = 1.0 / ax

        def _un_s(stroke):
            pts = tuple((p[0] / ax, p[1] / ay) for p in stroke["points"])
            b = stroke["bbox"]
            return {
                **stroke,
                "points": pts,
                "bbox": (b[0] / ax, b[1] / ay, b[2] / ax, b[3] / ay),
            }

        iso_dr = [_un_s(s) for s in drawable]
        iso_fl = [_un_s(s) for s in fills]
        iso_lb = [
            {
                **lb,
                "bbox": (
                    lb["bbox"][0] / ax,
                    lb["bbox"][1] / ay,
                    lb["bbox"][2] / ax,
                    lb["bbox"][3] / ay,
                ),
            }
            for lb in labels
        ]
        iso_bbox = (bbox[0] / ax, bbox[1] / ay, bbox[2] / ax, bbox[3] / ay)
        iso_diag = math.hypot(iso_bbox[2] - iso_bbox[0], iso_bbox[3] - iso_bbox[1])
        ellipses = _detect_ellipses(iso_dr, iso_fl, iso_diag)
        zz_scales, _ = _detect_zigzags_scale_free(iso_dr, iso_diag)
    else:
        iso_dr, iso_fl, iso_lb, iso_diag = drawable, fills, labels, fig_diag

    cap_scales, gnd_scales, mos_scales = _detect_parallel_motifs_scale_free(iso_dr, iso_diag)
    box_scales, small_tri_scales, opamp_tri_scales = _detect_triangles_and_boxes_scale_free(
        iso_dr, iso_fl, iso_diag
    )

    # Split ellipses cleanly into true source circles (must have internal glyph/sign
    # strokes OR two opposite perimeter leads) vs small node dots / open terminal rings.
    # This prevents an empty 1-wire terminal post (e.g. a 3.4 pt probe ring on a small
    # core or an 8.6 pt rail terminal) from being mistaken for a 24 pt voltage source.
    src_diams = []
    dot_diams = []
    for item in ellipses:
        d = item["diam"]
        eb = item["bbox"]
        ecx, ecy = item["center"]
        er = d / 2.0
        has_internal = False
        for s in [*iso_dr, *iso_fl]:
            if s.get("id") == item.get("id"):
                continue
            sb = s["bbox"]
            if (
                sb[0] >= eb[0] - 0.15 * er
                and sb[2] <= eb[2] + 0.15 * er
                and sb[1] >= eb[1] - 0.15 * er
                and sb[3] <= eb[3] + 0.15 * er
                and (sb[2] - sb[0]) < 0.92 * (eb[2] - eb[0])
                and (sb[3] - sb[1]) < 0.92 * (eb[3] - eb[1])
            ):
                has_internal = True
                break
        if not has_internal:
            for lb in iso_lb or ():
                if str(lb.get("text") or "").strip() in ("+", "-", "−"):
                    lc = _bbox_center(lb["bbox"])
                    if _dist(lc, (ecx, ecy)) <= 1.15 * er:
                        has_internal = True
                        break
        has_two_opposite_leads = False
        if not has_internal and d >= 0.030 * iso_diag:
            touch_pts = []
            for s in iso_dr:
                if s.get("id") == item.get("id") or s.get("closed") or s.get("curved"):
                    continue
                pts = s.get("points") or ()
                for a, b in zip(pts, pts[1:]):
                    for end, far in ((a, b), (b, a)):
                        rad_d = _dist(end, (ecx, ecy))
                        if abs(rad_d - er) <= max(0.22 * er, 0.5) and _dist(far, (ecx, ecy)) > rad_d + 0.15 * er:
                            touch_pts.append(end)
            for i_pt in range(len(touch_pts)):
                for j_pt in range(i_pt + 1, len(touch_pts)):
                    if _dist(touch_pts[i_pt], touch_pts[j_pt]) >= 1.45 * er:
                        has_two_opposite_leads = True
                        break
                if has_two_opposite_leads:
                    break
        if (has_internal or has_two_opposite_leads) and d >= 0.025 * iso_diag:
            src_diams.append(d)
        elif d >= 0.004 * iso_diag and d <= 0.065 * iso_diag:
            dot_diams.append(d)

    # Filter out any secondary small ellipse if genuine larger sources exist.
    if src_diams:
        max_src = max(src_diams)
        kept_src = [d for d in src_diams if d >= 0.55 * max_src]
        dot_diams.extend(d for d in src_diams if d < 0.55 * max_src and d <= 0.35 * max_src)
        src_diams = kept_src
    # Exclude oversized terminal rings from node_dot cue if real source circles anchor scale.
    if src_diams:
        max_src = max(src_diams)
        dot_diams = [d for d in dot_diams if d <= 0.30 * max_src]
    src_scales = [d / CANONICAL_SOURCE_DIAM for d in src_diams]
    dot_scales = [d / CANONICAL_NODE_DOT for d in dot_diams]

    # Short schematic label text heights (secondary cue, lower weight).
    text_scales = []
    for lb in iso_lb or ():
        txt = str(lb.get("text") or "").strip()
        if not (1 <= len(txt) <= 12):
            continue
        b = lb["bbox"]
        h = b[3] - b[1]
        if 0.005 * iso_diag <= h <= 0.16 * iso_diag:
            text_scales.append(h / CANONICAL_TEXT_HEIGHT)

    # Segment length fallback cue (used mainly when zero symbols & zero text).
    seg_lens = []
    for s in iso_dr:
        if s.get("closed") or s.get("curved"):
            continue
        pts = s.get("points") or ()
        for a, b in zip(pts, pts[1:]):
            L = _dist(a, b)
            if 0.003 * iso_diag <= L <= 0.60 * iso_diag:
                seg_lens.append(L)

    cues = []

    def add_cue(kind, vals, weight):
        if not vals:
            return
        med = statistics.median(vals)
        if med > 1e-4:
            cues.append(
                {
                    "kind": kind,
                    "scale": med,
                    "weight": weight * min(2.0, 1.0 + 0.25 * (len(vals) - 1)),
                    "count": len(vals),
                }
            )

    add_cue("zigzag", zz_scales, 2.2)
    add_cue("mosfet_broken", mos_scales, 2.2)
    add_cue("box_resistor", box_scales, 1.8)
    add_cue("capacitor", cap_scales, 1.8)
    add_cue("ground_bars", gnd_scales, 1.8)
    add_cue("source_circle", src_scales, 1.5)
    add_cue("opamp_triangle", opamp_tri_scales, 1.5)
    add_cue("small_triangle", small_tri_scales, 1.3)
    add_cue("node_dot", dot_scales, 0.9)

    symbol_cue_count = len(cues)
    # Text is a solid independent anchor but weighted below direct symbol geometry.
    add_cue("text_height", text_scales, 0.75 if symbol_cue_count else 1.5)

    if not cues and seg_lens:
        seg_lens.sort()
        q25 = seg_lens[max(0, len(seg_lens) // 4)]
        add_cue("segment_q25", [q25 / CANONICAL_SEG_Q25], 0.5)

    if not cues:
        return {
            "scale": 1.0,
            "sx": math.sqrt(rho) if is_aniso else 1.0,
            "sy": (1.0 / math.sqrt(rho)) if is_aniso else 1.0,
            "anisotropy": rho,
            "anisotropic": is_aniso,
            "confidence": 0.25,
            "cues": [],
            "hypotheses": [1.0],
            "method": "fallback_identity",
        }

    log_vals = [math.log(c["scale"]) for c in cues]
    weights = [c["weight"] for c in cues]
    med_log = _weighted_median(log_vals, weights)
    scale = math.exp(med_log)
    # Clamp only against physically absurd numerical explosions (still allows 0.1x..10x!).
    scale = max(0.08, min(12.0, scale))

    # Weighted log-MAD measures inter-cue agreement.
    devs = [abs(lv - med_log) for lv in log_vals]
    mad = _weighted_median(devs, weights)

    if symbol_cue_count >= 2:
        method = "symbol_consensus"
        conf = max(0.45, min(0.98, 0.95 - 0.65 * mad))
    elif symbol_cue_count == 1:
        method = "single_symbol_cue"
        conf = max(0.45, min(0.86, 0.84 - 0.55 * mad))
    elif text_scales:
        method = "text_anchor"
        conf = 0.68
    else:
        method = "segment_fallback"
        conf = 0.40

    # Build compact alternative hypotheses for adaptive fallback (only used if
    # primary pass has low confidence or structural red flags).
    hypotheses = [scale]
    alt_candidates = []
    # 1. Competing high-weight cue that disagrees with primary scale by > 22%.
    for c in sorted(cues, key=lambda x: -x["weight"]):
        ratio = c["scale"] / scale
        if ratio < 0.78 or ratio > 1.28:
            alt_candidates.append(c["scale"])
    # 2. Gentle bracket around primary scale if no distinct cue cluster exists.
    if len(alt_candidates) < 2:
        alt_candidates.extend([scale * 0.72, scale * 1.38])
    for cand in alt_candidates:
        cand = max(0.08, min(12.0, cand))
        if all(abs(math.log(cand / existing)) >= 0.16 for existing in hypotheses):
            hypotheses.append(cand)
        if len(hypotheses) >= 3:
            break

    sx = scale * math.sqrt(rho) if is_aniso else scale
    sy = scale / math.sqrt(rho) if is_aniso else scale
    return {
        "scale": scale,
        "sx": sx,
        "sy": sy,
        "anisotropy": rho,
        "anisotropic": is_aniso,
        "confidence": round(conf, 4),
        "mad": round(mad, 4),
        "cues": [
            {
                "kind": c["kind"],
                "scale": round(c["scale"], 4),
                "weight": round(c["weight"], 2),
                "count": c["count"],
            }
            for c in cues
        ],
        "hypotheses": [round(h, 4) for h in hypotheses],
        "method": method,
    }


def segment_figures_scale_aware(active, fills, labels, geom, *, base_gap=12.0, glyph_ids=()):
    """Cluster page strokes into separate figures across arbitrary and mixed scales.

    Uses a two-pass scale-equivariant algorithm:
    1. Build exact/near-touching topological stroke cores (independent of page size).
    2. Estimate each multi-stroke core's local intrinsic scale ``s_c`` and merge
       sub-parts using ``base_gap * min(s_a, s_b)`` (preventing small circuits on
       mixed-scale pages from fusing into nearby large circuits, while keeping
       2.5x circuits intact).
    3. Assign page labels using scale-normalized distance ``dist / figure_scale``.
    """
    all_strokes = [*active, *fills]
    if not all_strokes:
        return []
    page_w = max(float(geom.get("width", 0)), 1.0)
    page_h = max(float(geom.get("height", 0)), 1.0)
    fill_ids = {s["id"] for s in fills}

    clusterable = []
    for stroke in all_strokes:
        b = stroke["bbox"]
        w, h = b[2] - b[0], b[3] - b[1]
        # Ignore full-width/full-height page header/footer rules (scale- and rotation-safe).
        rule_thick = max(4.0, 0.008 * min(page_w, page_h))
        if (w > 0.78 * page_w and h < rule_thick) or (h > 0.78 * page_h and w < rule_thick):
            continue
        pts = stroke.get("points") or ()
        if len(pts) == 2 and not stroke.get("closed") and not stroke.get("curved"):
            if _dist(pts[0], pts[1]) > 0.84 * max(page_w, page_h):
                continue
        # Only filter sub-pixel dust specs so 0.4x junction dots (e.g. 0.8x0.8) survive.
        if stroke["id"] in fill_ids and w * h < 0.08:
            continue
        clusterable.append(stroke)
    if not clusterable:
        return []

    n = len(clusterable)
    parent = list(range(n))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        ri, rj = root(i), root(j)
        if ri != rj:
            parent[rj] = ri

    # Pass 1: Touching topological cores (exact/sub-pt polyline contact regardless of rotation/scale).
    touch_tol = 0.45
    for i in range(n):
        si = clusterable[i]
        for j in range(i):
            if _stroke_gap_within(si, clusterable[j], touch_tol):
                union(i, j)

    core_groups = defaultdict(list)
    for i, s in enumerate(clusterable):
        core_groups[root(i)].append(i)

    # Estimate local orientation & scale for each multi-stroke core.
    cores = []
    for members in core_groups.values():
        strokes = [clusterable[i] for i in members]
        dr = [s for s in strokes if s.get("stroked")]
        fl = [s for s in strokes if not s.get("stroked")]
        box = _bbox_union([s["bbox"] for s in strokes])
        cores.append(
            {
                "members": members,
                "strokes": strokes,
                "drawable": dr,
                "fills": fl,
                "bbox": box,
                "size": len(strokes),
                "scale": None,
            }
        )

    substantial = [c for c in cores if len(c["drawable"]) >= 4]
    if substantial:
        for core in substantial:
            # Include nearby labels to help anchor sparse cores (e.g. diode bridge + text).
            cbox = core["bbox"]
            cdiag = math.hypot(cbox[2] - cbox[0], cbox[3] - cbox[1])
            near_lb = [
                lb
                for lb in labels
                if _point_bbox_dist(_bbox_center(lb["bbox"]), cbox) <= max(24.0, 0.12 * cdiag)
            ]
            est, _ = estimate_figure_scale_oriented(
                core["drawable"], core["fills"], near_lb, cbox
            )
            core["scale"] = est["scale"]
        # Assign tiny fragments (<= 3 strokes, e.g. ground bar / inline circle / arrow)
        # the scale of their nearest substantial core if reasonably close.
        for core in cores:
            if core["scale"] is not None:
                continue
            best = None
            for sub in substantial:
                g = _bbox_gap(core["bbox"], sub["bbox"])
                norm_g = g / max(sub["scale"], 0.1)
                if best is None or norm_g < best[0]:
                    best = (norm_g, sub["scale"])
            if best is not None and best[0] <= base_gap * 8.0:
                core["scale"] = best[1]
            else:
                b = core["bbox"]
                sz = max(b[2] - b[0], b[3] - b[1], 1.0)
                core["scale"] = max(0.25, min(4.0, sz / 15.0))
    else:
        # Ultra-fragmented page (every stroke is disconnected): estimate one page scale.
        page_est, _ = estimate_figure_scale_oriented(active, fills, labels)
        for core in cores:
            core["scale"] = page_est["scale"]

    # Pass 2: Scale-adaptive & rotation-safe core merging.
    # Uses true stroke-to-stroke proximity within base_gap * min(s_a, s_b) so
    # rotated figures whose AABBs overlap (e.g. 30/45 deg stacked schematics)
    # and mixed-scale neighbors stay cleanly isolated!
    m = len(cores)
    c_parent = list(range(m))

    def croot(i):
        while c_parent[i] != i:
            c_parent[i] = c_parent[c_parent[i]]
            i = c_parent[i]
        return i

    for i in range(m):
        ci = cores[i]
        is_sub_i = len(ci["drawable"]) >= 4
        for j in range(i):
            cj = cores[j]
            is_sub_j = len(cj["drawable"]) >= 4
            if is_sub_i and is_sub_j:
                eff_scale = min(ci["scale"], cj["scale"])
            elif is_sub_i:
                eff_scale = ci["scale"]
            elif is_sub_j:
                eff_scale = cj["scale"]
            else:
                eff_scale = min(ci["scale"], cj["scale"])
            if _core_gap_within(ci, cj, base_gap * eff_scale):
                ri, rj = croot(i), croot(j)
                if ri != rj:
                    c_parent[rj] = ri

    merged_groups = defaultdict(list)
    for i, core in enumerate(cores):
        merged_groups[croot(i)].extend(core["strokes"])

    figures = []
    for strokes in merged_groups.values():
        strokes.sort(key=lambda s: s["id"])
        if len(strokes) < 2:
            continue
        bbox = _bbox_union([s["bbox"] for s in strokes])
        if bbox[2] - bbox[0] < 2.0 or bbox[3] - bbox[1] < 2.0:
            continue
        if len(strokes) < 3 and not any(s.get("stroked") for s in strokes):
            continue
        drawable = [s for s in strokes if s.get("stroked")]
        fig_fills = [s for s in strokes if not s.get("stroked")]
        est, ori = estimate_figure_scale_oriented(drawable, fig_fills, (), bbox)
        figures.append(
            {
                "strokes": strokes,
                "fills": fig_fills,
                "drawable": drawable,
                "labels": [],
                "bbox": bbox,
                "glyph_ids": glyph_ids,
                "scale_info": est,
                "orientation_info": ori,
            }
        )

    figures.sort(key=lambda f: (-f["bbox"][3], f["bbox"][0]))

    # Assign each printed label to its uniquely nearest figure using rotation-safe
    # stroke distance normalized by figure scale (dist / figure_scale <= 24.0).
    for label in labels:
        center = _bbox_center(label["bbox"])
        best = None
        for fig_index, figure in enumerate(figures):
            fig_scale = max(0.15, float(figure["scale_info"]["scale"]))
            norm_dist = point_to_figure_dist(center, figure) / fig_scale
            if norm_dist <= 24.0 and (best is None or norm_dist < best[0] - 1e-6):
                best = (norm_dist, fig_index)
        if best is not None:
            figures[best[1]]["labels"].append(label)

    # Refresh each figure's orientation and scale estimate with its own labels attached.
    for figure in figures:
        est, ori = estimate_figure_scale_oriented(
            figure["drawable"],
            figure["fills"],
            figure["labels"],
            figure["bbox"],
        )
        figure["scale_info"] = est
        figure["orientation_info"] = ori
    return figures

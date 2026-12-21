"""General per-figure orientation and mild affine-shear estimation.

Estimates a schematic figure's local orthogonal Manhattan frame angle
``theta_deg in (-45, +45]`` (modulo 90 degrees, since downstream primitive
recognizers are 90/180/270-degree invariant) plus optional mild oblique shear
``shear_deg`` (e.g. affine shear or combined rotation + non-uniform scaling).

Design principles:
- Strictly scale-invariant: all length and proximity criteria are normalized by
  the figure's own diagonal ``fig_diag`` (zero hardcoded ``pt`` windows).
- Per-figure local: never mixes orientations across distinct figures on the
  same page.
- Deliberate 45-degree protection: rotation-invariant Manhattan symbol frames
  (zigzags, parallel-bar capacitors/grounds/MOSFETs, box resistors, circular
  source lead axes, op-amp bases, and non-diode orthogonal wire buses) dominate
  voting while triangle-adjacent diode leads receive reduced auxiliary weight,
  so a 45-degree diamond diode bridge never tricks a 0-degree circuit into a
  spurious 45-degree rotation — yet a genuinely 45-degree-rotated circuit IS
  correctly de-rotated!
- Exact zero-perturbation snap: axis-aligned figures (``|theta| < 0.08 deg``
  and no shear) snap to exact ``0.0 deg`` so unrotated schematics incur zero
  coordinate drift.
"""

from __future__ import annotations

import math
import statistics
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


def _wrap_90(deg: float) -> float:
    """Wrap angle into ``(-45.0, +45.0]``."""
    v = ((deg + 45.0) % 90.0) - 45.0
    if v <= -45.0:
        v += 90.0
    return v


def _wrap_180(deg: float) -> float:
    """Wrap undirected line angle into ``[0.0, 180.0)``."""
    return deg % 180.0


def _ang_diff_90(a: float, b: float) -> float:
    """Shortest unsigned distance between two angles modulo 90 degrees."""
    d = abs((a - b) % 90.0)
    return min(d, 90.0 - d)


def _ang_diff_180(a: float, b: float) -> float:
    """Shortest unsigned distance between two undirected angles modulo 180 degrees."""
    d = abs((a - b) % 180.0)
    return min(d, 180.0 - d)


def _dedup_poly(pts, tol):
    out = []
    for raw in pts or ():
        p = (float(raw[0]), float(raw[1]))
        if not out or _dist(out[-1], p) > tol:
            out.append(p)
    if len(out) >= 2 and _dist(out[0], out[-1]) <= tol:
        out.pop()
    return out


def _detect_zigzag_axes(drawable, fig_diag):
    """Return ``(axes_deg, zigzag_stroke_ids)`` for single- and multi-stroke zigzags.

    Completely rotation- and scale-invariant.
    """
    axes_deg: list[float] = []
    zz_ids: set[int] = set()
    min_span = 0.015 * fig_diag

    # 1. Single-polyline zigzags (6..15 vertices alternating across chord).
    for stroke in drawable:
        if stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke.get("points") or ()
        if not (6 <= len(pts) <= 15):
            continue
        p0, p1 = pts[0], pts[-1]
        span = _dist(p0, p1)
        if span <= min_span or span > 0.55 * fig_diag:
            continue
        u = _unit(_sub(p1, p0))
        n = (-u[1], u[0])
        ts = [_dot(_sub(p, p0), u) for p in pts]
        ds = [_dot(_sub(p, p0), n) for p in pts]
        if any(b <= a + 0.002 * span for a, b in zip(ts, ts[1:])):
            continue
        mx = max(abs(d) for d in ds)
        if not (0.04 * span <= mx <= 0.55 * span):
            continue
        interior = ds[1:-1]
        if len(interior) < 4:
            continue
        if any(abs(v) < 0.50 * mx for v in interior):
            continue
        signs = [1 if v > 0 else -1 for v in interior]
        if any(a == b for a, b in zip(signs, signs[1:])):
            continue
        axes_deg.append(_wrap_180(math.degrees(math.atan2(u[1], u[0]))))
        zz_ids.add(stroke["id"])

    # 2. Fragmented zigzag chains (5..13 equal-length short segments alternating).
    short_segs = []
    for stroke in drawable:
        if stroke["id"] in zz_ids or stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke.get("points") or ()
        if len(pts) != 2:
            continue
        a, b = pts[0], pts[1]
        L = _dist(a, b)
        if 0.004 * fig_diag <= L <= 0.12 * fig_diag:
            short_segs.append((stroke["id"], a, b, L))

    if len(short_segs) >= 5:
        med_l = statistics.median(item[3] for item in short_segs)
        join_tol = max(1e-3, 0.16 * med_l)
        nodes: list[tuple[float, float]] = []

        def _nid(pt):
            for idx, ex in enumerate(nodes):
                if _dist(pt, ex) <= join_tol:
                    return idx
            nodes.append(pt)
            return len(nodes) - 1

        edges = []
        adj = defaultdict(list)
        for sid, a, b, L in short_segs:
            u, v = _nid(a), _nid(b)
            if u != v:
                eidx = len(edges)
                edges.append((sid, u, v, L))
                adj[u].append((eidx, v))
                adj[v].append((eidx, u))

        # Only walk vertices of degree <= 2 whose incident segments meet at acute/zigzag angle (25..115 deg).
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
                _, u, v, _ = edges[cur]
                comp_nodes.update((u, v))
                for nb, _ in adj[u] + adj[v]:
                    if nb not in comp:
                        stack.append(nb)
            seen.update(comp)
            if not (5 <= len(comp) <= 13):
                continue
            deg = {n: 0 for n in comp_nodes}
            for eidx in comp:
                _, u, v, _ = edges[eidx]
                deg[u] += 1
                deg[v] += 1
            ends = [n for n, d in deg.items() if d == 1]
            if len(ends) != 2 or any(d not in (1, 2) for d in deg.values()):
                continue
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
            axes_deg.append(_wrap_180(math.degrees(math.atan2(u[1], u[0]))))
            for eidx in comp:
                zz_ids.add(edges[eidx][0])

    return axes_deg, zz_ids


def _detect_triangles_and_boxes(drawable, fills, fig_diag, zz_ids):
    """Rotation-invariant detection of box resistors, op-amp triangles, and diode triangles.

    Returns ``(box_axes, opamp_axes, diode_triangles, poly_stroke_ids)``.
    """
    box_axes: list[float] = []
    opamp_axes: list[float] = []
    diode_tris: list[dict] = []
    poly_ids: set[int] = set()

    open_segs = []
    for s in drawable:
        if s["id"] in zz_ids or s.get("closed") or s.get("curved"):
            continue
        pts = s.get("points") or ()
        if len(pts) > 10:
            continue
        for a, b in zip(pts, pts[1:]):
            if _dist(a, b) > 0.002 * fig_diag:
                open_segs.append((s["id"], a, b))

    for stroke in [*drawable, *fills]:
        if stroke.get("curved"):
            continue
        pts = stroke.get("points") or ()
        is_closed = bool(stroke.get("closed")) or (
            len(pts) >= 4 and _dist(pts[0], pts[-1]) <= 0.005 * fig_diag
        )
        if not is_closed:
            continue
        dedup = _dedup_poly(pts, 0.003 * fig_diag)
        # 4-vertex rectangles (box resistors / IC boxes)
        if len(dedup) == 4 and stroke.get("stroked"):
            sides = [_dist(dedup[i], dedup[(i + 1) % 4]) for i in range(4)]
            if min(sides) >= 0.008 * fig_diag and max(sides) <= 0.45 * fig_diag:
                # Check opposite sides nearly equal & corners nearly right-angled (allows mild shear up to ~25 deg!)
                if (
                    abs(sides[0] - sides[2]) <= 0.14 * max(sides[0], sides[2])
                    and abs(sides[1] - sides[3]) <= 0.14 * max(sides[1], sides[3])
                ):
                    u0 = _unit(_sub(dedup[1], dedup[0]))
                    u1 = _unit(_sub(dedup[2], dedup[1]))
                    if abs(_dot(u0, u1)) <= 0.42:  # >= 65 deg corner
                        ratio = max(sides[0], sides[1]) / max(min(sides[0], sides[1]), 1e-6)
                        if 1.35 <= ratio <= 5.5:
                            # Record both edge directions so shear/rotation both see exact rectangle frame!
                            box_axes.append(_wrap_180(math.degrees(math.atan2(u0[1], u0[0]))))
                            box_axes.append(_wrap_180(math.degrees(math.atan2(u1[1], u1[0]))))
                            poly_ids.add(stroke["id"])
                            continue
        # 3-vertex triangles (op-amps vs diodes / ground / supply triangles)
        if len(dedup) == 3:
            a, b, c = dedup
            sides = [
                (_dist(b, c), b, c, a),
                (_dist(a, c), a, c, b),
                (_dist(a, b), a, b, c),
            ]
            max_side = max(s[0] for s in sides)
            min_side = min(s[0] for s in sides)
            if not (0.015 * fig_diag <= max_side <= 0.55 * fig_diag):
                continue
            if min_side < 0.30 * max_side:
                continue
            poly_ids.add(stroke["id"])
            for base_l, p1, p2, apex in sides:
                s1, s2 = _dist(p1, apex), _dist(p2, apex)
                if abs(s1 - s2) > 0.25 * max(s1, s2, 1e-6):
                    continue
                bu = _unit(_sub(p2, p1))
                # Count base contacts to distinguish op-amp (>= 2) vs diode/port (1)
                tol = max(0.10 * base_l, 0.003 * fig_diag)
                contacts = []
                for sid, wa, wb in open_segs:
                    if sid == stroke.get("id"):
                        continue
                    for end in (wa, wb):
                        if point_segment_distance(end, p1, p2) <= tol:
                            if not any(_dist(end, ex) <= 0.16 * base_l for ex in contacts):
                                contacts.append(end)
                if len(contacts) >= 2:
                    opamp_axes.append(_wrap_180(math.degrees(math.atan2(bu[1], bu[0]))))
                else:
                    cx = (a[0] + b[0] + c[0]) / 3.0
                    cy = (a[1] + b[1] + c[1]) / 3.0
                    diode_tris.append(
                        {
                            "center": (cx, cy),
                            "base_mid": ((p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0),
                            "apex": apex,
                            "radius": max_side,
                            "axis_deg": _wrap_180(math.degrees(math.atan2(bu[1], bu[0]))),
                        }
                    )
                break

    return box_axes, opamp_axes, diode_tris, poly_ids


def _detect_parallel_bar_axes(drawable, fig_diag, exclude_ids):
    """Rotation-invariant detection of parallel bar pairs (capacitors, ground stacks, MOSFET bars).

    Returns ``(motif_axes_deg, bar_stroke_ids)``.
    """
    bars = []
    min_len = 0.005 * fig_diag
    max_len = 0.26 * fig_diag
    for stroke in drawable:
        if stroke["id"] in exclude_ids or stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke.get("points") or ()
        if len(pts) != 2:
            continue
        a, b = pts[0], pts[1]
        L = _dist(a, b)
        if not (min_len <= L <= max_len):
            continue
        u = _unit(_sub(b, a))
        if u[1] < -1e-6 or (abs(u[1]) <= 1e-6 and u[0] < 0):
            u = (-u[0], -u[1])
        mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
        bars.append({"id": stroke["id"], "a": a, "b": b, "mid": mid, "len": L, "u": u})

    # Collect open segments to verify capacitor centered opposite leads vs parallel bus wires.
    open_segs = []
    for stroke in drawable:
        if stroke["id"] in exclude_ids or stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke.get("points") or ()
        if len(pts) > 8:
            continue
        for a, b in zip(pts, pts[1:]):
            if _dist(a, b) > 0.002 * fig_diag:
                open_segs.append((stroke["id"], a, b))

    def _has_mid_lead(bar, direction):
        tol = max(0.10 * bar["len"], 0.002 * fig_diag)
        for sid, a, b in open_segs:
            if sid == bar["id"]:
                continue
            for end, far in ((a, b), (b, a)):
                if _dist(end, bar["mid"]) <= tol:
                    v = _sub(far, end)
                    if _length(v) >= 0.20 * bar["len"] and _dot(_unit(v), direction) >= 0.65:
                        return True
        return False

    motif_axes: list[float] = []
    bar_ids: set[int] = set()

    # 1. Stacked ground bars (3 decreasing parallel centered bars).
    for bar in sorted(bars, key=lambda x: -x["len"]):
        if bar["id"] in bar_ids:
            continue
        n = (-bar["u"][1], bar["u"][0])
        for side in (-1, 1):
            signed = []
            for other in bars:
                if other is bar or other["id"] in bar_ids:
                    continue
                if abs(_cross(bar["u"], other["u"])) > 0.08:
                    continue
                if other["len"] >= bar["len"] * 0.94:
                    continue
                delta = _sub(other["mid"], bar["mid"])
                off = _dot(delta, n)
                if off * side <= 0.05 * bar["len"]:
                    continue
                gap = abs(off)
                if gap > 0.65 * bar["len"]:
                    continue
                if abs(_dot(delta, bar["u"])) > 0.20 * bar["len"]:
                    continue
                signed.append((gap, other))
            signed.sort(key=lambda item: item[0])
            acc = []
            last_len = bar["len"]
            last_gap = 0.0
            for gap, other in signed:
                if gap <= last_gap + 0.04 * bar["len"]:
                    continue
                if other["len"] > last_len * 0.92 or other["len"] < last_len * 0.18:
                    continue
                acc.append(other)
                last_len = other["len"]
                last_gap = gap
            if len(acc) >= 2 and _has_mid_lead(bar, (-n[0] * side, -n[1] * side)):
                ang = _wrap_180(math.degrees(math.atan2(bar["u"][1], bar["u"][0])))
                motif_axes.append(ang)
                bar_ids.add(bar["id"])
                bar_ids.update(o["id"] for o in acc)
                break

    # 2. Equal parallel capacitor plates with outward centered leads.
    for i, p in enumerate(bars):
        if p["id"] in bar_ids:
            continue
        for q in bars[i + 1 :]:
            if q["id"] in bar_ids:
                continue
            if abs(_cross(p["u"], q["u"])) > 0.08:
                continue
            mlen = max(p["len"], q["len"])
            if abs(p["len"] - q["len"]) > 0.24 * mlen:
                continue
            delta = _sub(q["mid"], p["mid"])
            gap = _length(delta)
            if not (0.06 * mlen <= gap <= 0.85 * mlen):
                continue
            if abs(_dot(delta, p["u"])) > 0.24 * mlen:
                continue
            normal = _unit(delta)
            if _has_mid_lead(p, (-normal[0], -normal[1])) and _has_mid_lead(q, normal):
                ang = _wrap_180(math.degrees(math.atan2(p["u"][1], p["u"][0])))
                motif_axes.append(ang)
                bar_ids.update((p["id"], q["id"]))
                break

    return motif_axes, bar_ids


def _detect_source_lead_axes(drawable, fig_diag):
    """Return orientation angles of 2-lead circular sources (rotation/scale invariant)."""
    axes: list[float] = []
    for stroke in drawable:
        if not stroke.get("curved"):
            continue
        pts = stroke.get("points") or ()
        if len(pts) < 8:
            continue
        is_closed = bool(stroke.get("closed")) or _dist(pts[0], pts[-1]) <= 0.03 * fig_diag
        if not is_closed:
            continue
        b = stroke["bbox"]
        w, h = b[2] - b[0], b[3] - b[1]
        d = (w + h) / 2.0
        if not (0.025 * fig_diag <= d <= 0.35 * fig_diag):
            continue
        if not (0.55 <= w / max(h, 1e-6) <= 1.85):
            continue
        cx, cy = (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0
        r = d / 2.0
        touches = []
        for s in drawable:
            if s["id"] == stroke["id"] or s.get("closed") or s.get("curved"):
                continue
            spts = s.get("points") or ()
            if len(spts) > 8:
                continue
            for a, bb in zip(spts, spts[1:]):
                for end, far in ((a, bb), (bb, a)):
                    rd = _dist(end, (cx, cy))
                    if abs(rd - r) <= max(0.24 * r, 0.004 * fig_diag) and _dist(far, (cx, cy)) > rd + 0.12 * r:
                        touches.append(end)
        best_pair = None
        for i in range(len(touches)):
            for j in range(i + 1, len(touches)):
                sep = _dist(touches[i], touches[j])
                if sep >= 1.45 * r and (best_pair is None or sep > best_pair[0]):
                    best_pair = (sep, touches[i], touches[j])
        if best_pair is not None:
            v = _sub(best_pair[2], best_pair[1])
            axes.append(_wrap_180(math.degrees(math.atan2(v[1], v[0]))))
    return axes


def _circular_peaks_4fold(votes: list[tuple[float, float]]) -> list[dict]:
    """Find weighted circular histogram peaks on ``[0, 90)`` with Huber-RANSAC refinement."""
    if not votes:
        return []
    n_bins = 360  # 0.25 deg resolution across [0, 90)
    bin_w = 90.0 / n_bins
    hist = [0.0] * n_bins
    for deg, w in votes:
        b = int((deg % 90.0) / bin_w) % n_bins
        hist[b] += w

    # Smooth with narrow Gaussian kernel (sigma = 0.75 deg -> 3 bins).
    sigma_bins = 3.0
    radius = 9
    kernel = [math.exp(-0.5 * (k / sigma_bins) ** 2) for k in range(-radius, radius + 1)]
    smooth = [0.0] * n_bins
    for i in range(n_bins):
        acc = 0.0
        for off, kv in zip(range(-radius, radius + 1), kernel):
            acc += hist[(i + off) % n_bins] * kv
        smooth[i] = acc

    # Local maxima separated by >= 10 degrees.
    raw_peaks = []
    for i in range(n_bins):
        if smooth[i] >= smooth[(i - 1) % n_bins] and smooth[i] >= smooth[(i + 1) % n_bins] and smooth[i] > 0:
            raw_peaks.append((smooth[i], (i + 0.5) * bin_w))
    raw_peaks.sort(key=lambda item: -item[0])

    peaks = []
    for _, init_deg in raw_peaks:
        if any(_ang_diff_90(init_deg, p["angle_90"]) < 10.0 for p in peaks):
            continue
        # Two-stage weighted 4-fold circular mean refinement (RANSAC inliers).
        est = init_deg
        inlier_w = 0.0
        mad = 0.0
        for tol in (3.5, 1.5, 0.9):
            s_acc = 0.0
            c_acc = 0.0
            w_acc = 0.0
            inliers = []
            for deg, w in votes:
                d = _ang_diff_90(deg, est)
                if d <= tol:
                    rad4 = math.radians(4.0 * deg)
                    s_acc += w * math.sin(rad4)
                    c_acc += w * math.cos(rad4)
                    w_acc += w
                    inliers.append((d, w))
            if w_acc <= 0:
                break
            est = (math.degrees(math.atan2(s_acc, c_acc)) / 4.0) % 90.0
            inlier_w = w_acc
            if inliers:
                mad = sum(d * w for d, w in inliers) / max(w_acc, 1e-9)
        if inlier_w > 0:
            peaks.append(
                {
                    "angle_90": est,
                    "theta_deg": _wrap_90(est),
                    "weight": inlier_w,
                    "mad_deg": mad,
                }
            )
        if len(peaks) >= 4:
            break
    peaks.sort(key=lambda item: -item["weight"])
    return peaks


def _detect_oblique_two_axis_frame(votes_180: list[tuple[float, float]]) -> dict | None:
    """Detect mild affine shear or rotated non-uniform scaling via 2-fold axis peaks.

    Looks for TWO strong, sharp undirected wire/symbol axis families ``(t1, t2)``
    in ``[0, 180)`` whose separation deviates from 90 degrees by ``1.0..32.0 deg``
    while still explaining >= 65% of Manhattan vote weight with tight spread.
    """
    if len(votes_180) < 4:
        return None
    total_w = sum(w for _, w in votes_180)
    if total_w <= 0:
        return None

    n_bins = 360  # 0.5 deg resolution across [0, 180)
    bin_w = 180.0 / n_bins
    hist = [0.0] * n_bins
    for deg, w in votes_180:
        b = int((deg % 180.0) / bin_w) % n_bins
        hist[b] += w

    sigma_bins = 2.0  # 1.0 deg smoothing
    radius = 6
    kernel = [math.exp(-0.5 * (k / sigma_bins) ** 2) for k in range(-radius, radius + 1)]
    smooth = [0.0] * n_bins
    for i in range(n_bins):
        acc = 0.0
        for off, kv in zip(range(-radius, radius + 1), kernel):
            acc += hist[(i + off) % n_bins] * kv
        smooth[i] = acc

    raw_peaks = []
    for i in range(n_bins):
        if smooth[i] >= smooth[(i - 1) % n_bins] and smooth[i] >= smooth[(i + 1) % n_bins] and smooth[i] > 0:
            raw_peaks.append((smooth[i], (i + 0.5) * bin_w))
    raw_peaks.sort(key=lambda item: -item[0])

    peaks = []
    for _, init_deg in raw_peaks:
        if any(_ang_diff_180(init_deg, p["angle"]) < 14.0 for p in peaks):
            continue
        est = init_deg
        w_acc = 0.0
        mad = 99.0
        for tol in (3.0, 1.4, 0.9):
            s_acc = 0.0
            c_acc = 0.0
            w_acc = 0.0
            devs = []
            for deg, w in votes_180:
                d = _ang_diff_180(deg, est)
                if d <= tol:
                    rad2 = math.radians(2.0 * deg)
                    s_acc += w * math.sin(rad2)
                    c_acc += w * math.cos(rad2)
                    w_acc += w
                    devs.append((d, w))
            if w_acc <= 0:
                break
            est = (math.degrees(math.atan2(s_acc, c_acc)) / 2.0) % 180.0
            mad = sum(d * w for d, w in devs) / max(w_acc, 1e-9)
        if w_acc > 0:
            peaks.append({"angle": est, "weight": w_acc, "mad": mad})
        if len(peaks) >= 4:
            break

    peaks.sort(key=lambda p: -p["weight"])
    if len(peaks) < 2:
        return None

    # Inspect top two axes (t1, t2) for genuine oblique grid (shear / rotated stretch).
    p1, p2 = peaks[0], peaks[1]
    if p1["weight"] < 0.16 * total_w or p2["weight"] < 0.16 * total_w:
        return None
    if (p1["weight"] + p2["weight"]) < 0.65 * total_w:
        return None
    if p1["mad"] > 0.85 or p2["mad"] > 0.85:
        return None

    # Choose primary axis closer to horizontal (0 deg mod 180) and keep exact
    # directed axis angle in (-90, +90] — NEVER wrap by 90 deg on an oblique pair
    # because shifting only one axis by 90 deg rotates off both true sheared axes!
    a1, a2 = p1["angle"], p2["angle"]
    if _ang_diff_180(a2, 0.0) < _ang_diff_180(a1, 0.0):
        a1, a2 = a2, a1
    if a1 > 90.0:
        a1 -= 180.0
    sep = (a2 - a1) % 180.0
    shear_deg = sep - 90.0
    # Require genuine non-orthogonal deviation 1.0..32.0 deg (never 45 deg diagonal!).
    if not (1.0 <= abs(shear_deg) <= 32.0):
        return None
    return {
        "theta_deg": a1,
        "raw_a1": a1,
        "raw_a2": a2,
        "shear_deg": shear_deg,
        "coverage": (p1["weight"] + p2["weight"]) / total_w,
        "mad_deg": max(p1["mad"], p2["mad"]),
    }


def estimate_figure_orientation(drawable, fills=(), labels=(), bbox=None) -> dict:
    """Estimate dominant local frame orientation ``theta_deg`` and optional mild shear.

    Returns a dictionary::

        {
            "theta_deg": float,          # in (-45.0, +45.0]
            "shear_deg": float,          # 0.0 for rigid rotation; nonzero for oblique shear
            "confidence": float,         # in [0.0, 0.99]
            "method": str,
            "hypotheses": list[tuple[float, float]],  # [(theta_deg, shear_deg), ...]
            "symbol_votes": int,
            "wire_votes": int,
            "bimodal_45": bool,
        }
    """
    all_boxes = [s["bbox"] for s in [*drawable, *fills] if s.get("bbox")]
    if bbox is None:
        bbox = _bbox_union(all_boxes)
    fig_w = max(0.0, float(bbox[2]) - float(bbox[0]))
    fig_h = max(0.0, float(bbox[3]) - float(bbox[1]))
    fig_diag = math.hypot(fig_w, fig_h)

    if fig_diag < 1e-3 or not drawable:
        return {
            "theta_deg": 0.0,
            "shear_deg": 0.0,
            "confidence": 1.0,
            "method": "empty",
            "hypotheses": [(0.0, 0.0)],
            "symbol_votes": 0,
            "wire_votes": 0,
            "bimodal_45": False,
        }

    # 1. Rotation-invariant Manhattan symbol frames (strongest, immune to 45 deg bridges).
    zz_axes, zz_ids = _detect_zigzag_axes(drawable, fig_diag)
    box_axes, opamp_axes, diode_tris, poly_ids = _detect_triangles_and_boxes(
        drawable, fills, fig_diag, zz_ids
    )
    bar_axes, bar_ids = _detect_parallel_bar_axes(drawable, fig_diag, zz_ids | poly_ids)
    src_axes = _detect_source_lead_axes(drawable, fig_diag)

    # 2. Extract open straight wire segments (excluding zigzag teeth and closed polygons).
    wire_segs = []
    for stroke in drawable:
        if stroke["id"] in zz_ids or stroke["id"] in poly_ids:
            continue
        if stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke.get("points") or ()
        if len(pts) > 12:
            continue
        for a, b in zip(pts, pts[1:]):
            L = _dist(a, b)
            if L >= 0.005 * fig_diag:
                v = _sub(b, a)
                ang = _wrap_180(math.degrees(math.atan2(v[1], v[0])))
                wire_segs.append({"sid": stroke["id"], "a": a, "b": b, "len": L, "ang": ang})

    med_len = statistics.median([w["len"] for w in wire_segs]) if wire_segs else 0.05 * fig_diag
    med_len = max(med_len, 1e-3)

    # Flag segments attached to small diode triangles (so 45 deg diode bridges never override Manhattan rails).
    def _is_diode_adjacent(seg) -> bool:
        if not diode_tris:
            return False
        for tri in diode_tris:
            tol = max(0.35 * tri["radius"], 0.006 * fig_diag)
            # Touching diode apex, base midpoint, or cathode bar parallel to diode base
            if (
                _dist(seg["a"], tri["apex"]) <= tol
                or _dist(seg["b"], tri["apex"]) <= tol
                or _dist(seg["a"], tri["base_mid"]) <= tol
                or _dist(seg["b"], tri["base_mid"]) <= tol
                or (
                    _dist(((seg["a"][0] + seg["b"][0]) / 2.0, (seg["a"][1] + seg["b"][1]) / 2.0), tri["apex"])
                    <= 0.55 * tri["radius"]
                    and seg["len"] <= 1.6 * tri["radius"]
                )
            ):
                return True
        return False

    # Build weighted vote lists (4-fold for rotation; 2-fold for oblique shear).
    votes_all: list[tuple[float, float]] = []
    votes_manhattan: list[tuple[float, float]] = []
    symbol_vote_count = 0

    for ang in zz_axes:
        votes_all.append((ang, 4.5))
        votes_manhattan.append((ang, 4.5))
        symbol_vote_count += 1
    for ang in bar_axes:
        votes_all.append((ang, 3.8))
        votes_manhattan.append((ang, 3.8))
        symbol_vote_count += 1
    for ang in box_axes:
        votes_all.append((ang, 2.5))
        votes_manhattan.append((ang, 2.5))
        symbol_vote_count += 1
    for ang in opamp_axes:
        votes_all.append((ang, 3.2))
        votes_manhattan.append((ang, 3.2))
        symbol_vote_count += 1
    for ang in src_axes:
        votes_all.append((ang, 3.2))
        votes_manhattan.append((ang, 3.2))
        symbol_vote_count += 1

    wire_vote_count = 0
    for seg in wire_segs:
        # Length-weighted (capped so one giant border line cannot dominate everything).
        lw = min(3.0, max(0.45, seg["len"] / med_len))
        if seg["sid"] in bar_ids:
            # Already counted via parallel-bar motif; give light wire weight.
            lw *= 0.4
        if _is_diode_adjacent(seg):
            # Diode-attached leads get reduced auxiliary weight so genuine 45 deg bridges
            # stay at 45 deg when Manhattan rails/symbols define the circuit frame.
            votes_all.append((seg["ang"], 0.22 * lw))
        else:
            votes_all.append((seg["ang"], 1.3 * lw))
            votes_manhattan.append((seg["ang"], 1.3 * lw))
            wire_vote_count += 1

    if not votes_all:
        return {
            "theta_deg": 0.0,
            "shear_deg": 0.0,
            "confidence": 0.5,
            "method": "no_segments",
            "hypotheses": [(0.0, 0.0)],
            "symbol_votes": 0,
            "wire_votes": 0,
            "bimodal_45": False,
        }

    # 3. Check for genuine oblique two-axis frame (mild affine shear or rotated non-uniform scale).
    oblique = _detect_oblique_two_axis_frame(votes_manhattan if len(votes_manhattan) >= 4 else votes_all)

    # 4. Run 4-fold weighted circular histogram + RANSAC peak refinement.
    peaks = _circular_peaks_4fold(votes_all)
    if not peaks:
        return {
            "theta_deg": 0.0,
            "shear_deg": 0.0,
            "confidence": 0.4,
            "method": "no_peaks",
            "hypotheses": [(0.0, 0.0)],
            "symbol_votes": symbol_vote_count,
            "wire_votes": wire_vote_count,
            "bimodal_45": False,
        }

    total_w = sum(w for _, w in votes_all)
    best = peaks[0]
    best_frac = best["weight"] / max(total_w, 1e-9)

    # Check if an oblique (sheared) frame beats pure orthogonal rotation cleanly!
    # Compare strict +/-0.55 deg inlier coverage (matching downstream _straight_axis
    # tolerance): under mild 2-4 deg shear, the 4-fold midpoint misses BOTH axes
    # at 0.55 deg while the oblique two-axis frame aligns BOTH axes simultaneously!
    use_oblique = False
    if oblique is not None:
        a1 = oblique["raw_a1"]
        a2 = oblique["raw_a2"]
        rigid_tight_w = sum(w for deg, w in votes_all if _ang_diff_90(deg, best["angle_90"]) <= 0.55)
        oblique_tight_w = sum(
            w
            for deg, w in votes_all
            if _ang_diff_180(deg, a1) <= 0.55 or _ang_diff_180(deg, a2) <= 0.55
        )
        rigid_tight_frac = rigid_tight_w / max(total_w, 1e-9)
        oblique_tight_frac = oblique_tight_w / max(total_w, 1e-9)
        if oblique_tight_frac >= rigid_tight_frac + 0.14 and oblique["mad_deg"] <= 0.85:
            use_oblique = True

    if use_oblique:
        theta = oblique["theta_deg"]
        shear = oblique["shear_deg"]
        if abs(theta) < 0.08:
            theta = 0.0
        conf = max(0.55, min(0.95, 0.90 * oblique["coverage"] - 0.10 * oblique["mad_deg"]))
        hyps = [(theta, shear), (best["theta_deg"], 0.0)]
        return {
            "theta_deg": round(theta, 4),
            "shear_deg": round(shear, 4),
            "confidence": round(conf, 4),
            "method": "oblique_two_axis",
            "hypotheses": [(round(t, 4), round(sh, 4)) for t, sh in hyps],
            "symbol_votes": symbol_vote_count,
            "wire_votes": wire_vote_count,
            "bimodal_45": False,
        }

    theta = best["theta_deg"]
    # Exact zero-perturbation snap for already axis-aligned schematics.
    if abs(theta) < 0.08:
        theta = 0.0

    # Detect genuine bimodal 45-degree competition (e.g. heavy diamond bridge with few rails).
    bimodal_45 = False
    hyps: list[tuple[float, float]] = [(theta, 0.0)]
    if len(peaks) >= 2:
        sec = peaks[1]
        sec_ratio = sec["weight"] / max(best["weight"], 1e-9)
        if sec_ratio >= 0.28 and _ang_diff_90(best["angle_90"], sec["angle_90"]) >= 30.0:
            bimodal_45 = True
            sec_t = 0.0 if abs(sec["theta_deg"]) < 0.08 else sec["theta_deg"]
            hyps.append((sec_t, 0.0))

    # If the best rigid peak leaves significant unexplained weight and oblique candidate exists,
    # include it as a secondary hypothesis (still <= 2 extra hypotheses!).
    if oblique is not None and len(hyps) < 2:
        hyps.append((oblique["theta_deg"], oblique["shear_deg"]))

    # Confidence from inlier coverage, symbol support, and peak sharpness.
    conf = min(0.99, 0.45 + 0.55 * best_frac - 0.12 * best["mad_deg"])
    if symbol_vote_count >= 2:
        conf = min(0.99, conf + 0.08)
    if bimodal_45 and len(peaks) >= 2 and (peaks[1]["weight"] / max(best["weight"], 1e-9)) > 0.65:
        # Close 45-degree tie: trigger adaptive verification instead of guessing blindly!
        conf = min(conf, 0.58)
    conf = max(0.30, conf)

    return {
        "theta_deg": round(theta, 4),
        "shear_deg": 0.0,
        "confidence": round(conf, 4),
        "method": "circular_4fold_ransac",
        "hypotheses": [(round(t, 4), round(sh, 4)) for t, sh in hyps],
        "symbol_votes": symbol_vote_count,
        "wire_votes": wire_vote_count,
        "bimodal_45": bimodal_45,
    }

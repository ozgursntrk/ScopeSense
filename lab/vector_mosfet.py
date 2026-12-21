"""Universal IEEE/IEC 3-segment broken-channel enhancement MOSFET recognizer.

Recognises enhancement MOSFETs drawn with three collinear channel islands
(drain, bulk, source), a parallel straight or L-shaped gate bar (including
tight CAD gate-to-channel gaps), and either a bulk arrowhead (inward = NMOS,
outward = PMOS) or an outer source arrowhead.

Handles:
- arbitrary rotations (0, 90, 180, 270 deg) and reflections,
- arbitrary drawing scale, stroke ordering, and reversed path directions,
- 3-terminal devices (bulk internally jumpered to source: b == s),
- 4-terminal devices (bulk exiting independently: b != s),
- merged CAD routing strokes (splitting off long external wires beyond the
  symbol footprint so no routing connectivity is ever lost).
"""

from __future__ import annotations

import math

from .circuit_graph import point_segment_distance


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _mul(v, s):
    return (v[0] * s, v[1] * s)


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
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _clean_triangle(points):
    cleaned = []
    for raw in points or ():
        pt = (float(raw[0]), float(raw[1]))
        if not cleaned or _dist(cleaned[-1], pt) > 0.12:
            cleaned.append(pt)
    if len(cleaned) >= 2 and _dist(cleaned[0], cleaned[-1]) <= 0.12:
        cleaned.pop()
    if len(cleaned) != 3:
        return None
    area = abs(_cross(_sub(cleaned[1], cleaned[0]), _sub(cleaned[2], cleaned[0]))) / 2.0
    if area < 0.35:
        return None
    xs = [p[0] for p in cleaned]
    ys = [p[1] for p in cleaned]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    if max(w, h) < 1.4 or max(w, h) > 12.0:
        return None
    cx = sum(xs) / 3.0
    cy = sum(ys) / 3.0
    return {
        "points": cleaned,
        "centroid": (cx, cy),
        "bbox": (min(xs), min(ys), max(xs), max(ys)),
    }


def _arrow_direction(tri_points, axis_hint):
    """Return unit direction from triangle base midpoint to apex along axis_hint."""
    projs = [_dot(p, axis_hint) for p in tri_points]
    scores = []
    for i in range(3):
        others = [projs[j] for j in range(3) if j != i]
        scores.append(abs(projs[i] - sum(others) / 2.0))
    apex_idx = max(range(3), key=lambda i: scores[i])
    apex = tri_points[apex_idx]
    base_pts = [tri_points[j] for j in range(3) if j != apex_idx]
    base_mid = (
        (base_pts[0][0] + base_pts[1][0]) / 2.0,
        (base_pts[0][1] + base_pts[1][1]) / 2.0,
    )
    return _unit(_sub(apex, base_mid))


def _collect_channel_triples(active, used):
    """Find candidate triples of 3 collinear, evenly spaced short channel islands."""
    short_bars = []
    for stroke in active:
        sid = stroke["id"]
        if sid in used or stroke.get("closed") or stroke.get("curved"):
            continue
        pts = stroke["points"]
        if len(pts) != 2:
            continue
        a = (float(pts[0][0]), float(pts[0][1]))
        b = (float(pts[1][0]), float(pts[1][1]))
        length = _dist(a, b)
        if not (1.6 <= length <= 14.0):
            continue
        u = _unit(_sub(b, a))
        # Canonicalize direction so parallel segments share sign.
        if u[1] < -1e-6 or (abs(u[1]) <= 1e-6 and u[0] < 0):
            a, b = b, a
            u = (-u[0], -u[1])
        mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
        short_bars.append({"stroke": stroke, "id": sid, "a": a, "b": b, "mid": mid, "len": length, "u": u})

    # Group nearly collinear parallel short bars.
    visited_triples = set()
    triples = []
    for i, seed in enumerate(short_bars):
        u = seed["u"]
        n = (-u[1], u[0])
        ref = seed["mid"]
        line_group = []
        for bar in short_bars:
            if abs(_cross(u, bar["u"])) > 0.10:
                continue
            lat = abs(_dot(_sub(bar["mid"], ref), n))
            tol = max(0.55, 0.14 * max(seed["len"], bar["len"]))
            if lat <= tol:
                s0 = _dot(_sub(bar["a"], ref), u)
                s1 = _dot(_sub(bar["b"], ref), u)
                lo, hi = (s0, s1) if s0 <= s1 else (s1, s0)
                line_group.append((lo, hi, bar))
        if len(line_group) < 3:
            continue
        line_group.sort(key=lambda item: item[0])

        # Sliding window of 3 consecutive bars along the line.
        for k in range(len(line_group) - 2):
            win = line_group[k : k + 3]
            ids = tuple(sorted(item[2]["id"] for item in win))
            if ids in visited_triples:
                continue
            lens = [item[2]["len"] for item in win]
            avg_len = sum(lens) / 3.0
            if min(lens) < 0.55 * max(lens):
                continue
            g1 = win[1][0] - win[0][1]
            g2 = win[2][0] - win[1][1]
            if g1 < 0.45 or g2 < 0.45:
                continue
            if g1 > 2.2 * avg_len or g2 > 2.2 * avg_len:
                continue
            if abs(g1 - g2) > max(1.8, 0.48 * max(g1, g2)):
                continue
            span = win[2][1] - win[0][0]
            if not (6.5 <= span <= 56.0):
                continue
            # Reject if a 4th identically spaced dash immediately continues the
            # same dashed line (decorative dashed box/border, not a 3-island MOSFET).
            avg_gap = (g1 + g2) / 2.0
            has_4th = False
            if k > 0:
                prev_lo, prev_hi, prev_bar = line_group[k - 1]
                g_prev = win[0][0] - prev_hi
                if (
                    0.55 * avg_len <= prev_bar["len"] <= 1.65 * avg_len
                    and abs(g_prev - avg_gap) <= max(1.8, 0.48 * max(g_prev, avg_gap))
                ):
                    has_4th = True
            if k + 3 < len(line_group):
                next_lo, next_hi, next_bar = line_group[k + 3]
                g_next = next_lo - win[2][1]
                if (
                    0.55 * avg_len <= next_bar["len"] <= 1.65 * avg_len
                    and abs(g_next - avg_gap) <= max(1.8, 0.48 * max(g_next, avg_gap))
                ):
                    has_4th = True
            if has_4th:
                continue
            visited_triples.add(ids)
            lo_bar, mid_bar, hi_bar = win[0][2], win[1][2], win[2][2]
            ch_center = _add(ref, _mul(u, (win[0][0] + win[2][1]) / 2.0))
            triples.append(
                {
                    "lo": lo_bar,
                    "mid": mid_bar,
                    "hi": hi_bar,
                    "ids": set(ids),
                    "u": u,
                    "n": n,
                    "center": ch_center,
                    "span": span,
                    "avg_len": avg_len,
                    "s_lo": (win[0][0] + win[0][1]) / 2.0,
                    "s_mid": (win[1][0] + win[1][1]) / 2.0,
                    "s_hi": (win[2][0] + win[2][1]) / 2.0,
                    "ref": ref,
                }
            )
    return triples


def _find_gate(active, used, triple):
    """Find a parallel gate bar (L-shaped polyline OR straight bar + gate lead)."""
    ch_u = triple["u"]
    ch_n = triple["n"]
    ch_center = triple["center"]
    span = triple["span"]
    min_gap = max(0.7, 0.04 * span)
    max_gap = max(8.5, 0.55 * span)

    best = None
    for stroke in active:
        sid = stroke["id"]
        if sid in used or sid in triple["ids"] or stroke.get("closed") or stroke.get("curved"):
            continue
        pts = [(float(p[0]), float(p[1])) for p in stroke["points"]]
        if len(pts) < 2 or len(pts) > 6:
            continue
        for seg_idx in range(len(pts) - 1):
            a, b = pts[seg_idx], pts[seg_idx + 1]
            seg_len = _dist(a, b)
            if not (0.48 * span <= seg_len <= 1.45 * span):
                continue
            seg_u = _unit(_sub(b, a))
            if abs(_cross(seg_u, ch_u)) > 0.12:
                continue
            mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
            delta = _sub(mid, ch_center)
            signed_gap = _dot(delta, ch_n)
            gap = abs(signed_gap)
            if not (min_gap <= gap <= max_gap):
                continue
            along = abs(_dot(delta, ch_u))
            if along > 0.38 * span:
                continue
            n_gate = ch_n if signed_gap > 0 else (-ch_n[0], -ch_n[1])

            # Case A: L-shaped (or U/T-bent) polyline where an adjacent segment
            # leaves one end of the gate bar in direction n_gate.
            if len(pts) >= 3:
                # Check which end of the gate bar continues into the gate lead.
                l_info = None
                if seg_idx == len(pts) - 2:
                    # Gate bar is pts[-2] -> pts[-1]; lead enters at corner pts[-2].
                    corner = pts[seg_idx]
                    prev_pt = pts[seg_idx - 1]
                    v = _sub(prev_pt, corner)
                    if _length(v) >= 2.2 and _dot(_unit(v), n_gate) >= 0.72:
                        l_info = (corner, pts[0], pts[: seg_idx + 1])
                if l_info is None and seg_idx == 0:
                    # Gate bar is pts[0] -> pts[1]; lead leaves from corner pts[1].
                    corner = pts[1]
                    next_pt = pts[2]
                    v = _sub(next_pt, corner)
                    if _length(v) >= 2.2 and _dot(_unit(v), n_gate) >= 0.72:
                        l_info = (corner, pts[-1], list(reversed(pts[1:])))
                if l_info is not None:
                    corner, far_end, lead_chain = l_info
                    # Identify which end of the channel the L-corner aligns with.
                    s_corner = _dot(_sub(corner, triple["ref"]), ch_u)
                    l_end = "lo" if abs(s_corner - triple["s_lo"]) < abs(s_corner - triple["s_hi"]) else "hi"
                    # If the L-gate stroke is very long or multi-bent, split off
                    # its far routing segments so external wires remain intact.
                    leftovers = []
                    if len(lead_chain) == 2 and _dist(corner, far_end) <= max(36.0, 2.6 * span):
                        g_pin = far_end
                    else:
                        # Keep a clean short lead stub up to first bend/reach; emit remainder.
                        p_near = lead_chain[-2]
                        lead_dir = _unit(_sub(p_near, corner))
                        stub_len = min(_dist(corner, p_near), max(14.0, 1.0 * span))
                        g_pin = _add(corner, _mul(lead_dir, stub_len))
                        rem = [g_pin]
                        if _dist(g_pin, p_near) > 0.5:
                            rem.append(p_near)
                        rem.extend(reversed(lead_chain[:-2]))
                        if len(rem) >= 2 and _dist(rem[0], rem[-1]) > 0.5:
                            leftovers.append(rem)
                    cand = {
                        "gap": gap,
                        "stroke_ids": {sid},
                        "boxes": [stroke["bbox"]],
                        "n_gate": n_gate,
                        "n_chan": (-n_gate[0], -n_gate[1]),
                        "g_pin": g_pin,
                        "l_end": l_end,
                        "bar_a": a,
                        "bar_b": b,
                        "leftovers": leftovers,
                        "lead_arm": (corner, g_pin),
                    }
                    if best is None or cand["gap"] < best["gap"]:
                        best = cand
                    continue

            # Case B: Straight 2-point gate bar with a separate perpendicular lead
            # stroke touching segment (a, b) and extending along n_gate.
            if len(pts) == 2:
                lead_touch = None
                for other in active:
                    oid = other["id"]
                    if (
                        oid == sid
                        or oid in used
                        or oid in triple["ids"]
                        or other.get("closed")
                        or other.get("curved")
                    ):
                        continue
                    opts = other["points"]
                    if len(opts) < 2 or len(opts) > 8:
                        continue
                    for p, q in zip(opts, opts[1:]):
                        for end, far in ((p, q), (q, p)):
                            if point_segment_distance(end, a, b) > max(1.2, 0.1 * seg_len):
                                continue
                            v = _sub(far, end)
                            if _length(v) >= 2.2 and _dot(_unit(v), n_gate) >= 0.72:
                                lead_touch = end
                                break
                        if lead_touch is not None:
                            break
                    if lead_touch is not None:
                        break
                if lead_touch is not None:
                    s_touch = _dot(_sub(lead_touch, triple["ref"]), ch_u)
                    l_end = None
                    if abs(s_touch - triple["s_lo"]) < 0.25 * span:
                        l_end = "lo"
                    elif abs(s_touch - triple["s_hi"]) < 0.25 * span:
                        l_end = "hi"
                    cand = {
                        "gap": gap,
                        "stroke_ids": {sid},
                        "boxes": [stroke["bbox"]],
                        "n_gate": n_gate,
                        "n_chan": (-n_gate[0], -n_gate[1]),
                        "g_pin": lead_touch,
                        "l_end": l_end,
                        "bar_a": a,
                        "bar_b": b,
                        "leftovers": [],
                        "lead_arm": None,
                    }
                    if best is None or cand["gap"] < best["gap"]:
                        best = cand
    return best


def _extract_island_leads(active, used, triple, gate, bar, key_name):
    """Find outward channel-side lead stroke(s) attached to one channel island."""
    n_chan = gate["n_chan"]
    ch_u = triple["u"]
    span = triple["span"]
    bar_a, bar_b = bar["a"], bar["b"]
    touch_tol = max(1.1, 0.28 * triple["avg_len"])
    blocked = used | triple["ids"] | gate["stroke_ids"]

    matches = []
    for stroke in active:
        sid = stroke["id"]
        if sid in blocked or stroke.get("closed") or stroke.get("curved"):
            continue
        raw_pts = [(float(p[0]), float(p[1])) for p in stroke["points"]]
        if len(raw_pts) < 2 or len(raw_pts) > 6:
            continue
        for pts in (raw_pts, list(reversed(raw_pts))):
            p0, p1 = pts[0], pts[1]
            if point_segment_distance(p0, bar_a, bar_b) > touch_tol:
                continue
            v = _sub(p1, p0)
            v_len = _length(v)
            if v_len < 1.8 or v_len > max(32.0, 2.4 * span):
                continue
            if _dot(_unit(v), n_chan) < 0.72:
                continue
            # Follow internal symbol lead up to its external pin (keeping any
            # far routing segments as leftovers so long merged wires never break).
            leftovers = []
            if len(pts) == 2:
                pin_pt = p1
                internal_pts = [p0, p1]
            else:
                # 3+ point polyline (typically L-lead [island, corner, pin]).
                p2 = pts[2]
                v2 = _sub(p2, p1)
                len2 = _length(v2)
                # For outer leads, an L-bend runs roughly parallel to +/-ch_u.
                if (
                    len(pts) == 3
                    and len2 <= max(32.0, 2.4 * span)
                    and (key_name == "mid" or abs(_dot(_unit(v2), ch_u)) >= 0.72)
                ):
                    pin_pt = p2
                    internal_pts = list(pts)
                elif key_name != "mid" and abs(_dot(_unit(v2), ch_u)) >= 0.72:
                    stub = min(len2, max(12.0, 0.9 * span))
                    pin_pt = _add(p1, _mul(_unit(v2), stub))
                    internal_pts = [p0, p1, pin_pt]
                    rem = [pin_pt]
                    if _dist(pin_pt, p2) > 0.5:
                        rem.append(p2)
                    rem.extend(pts[3:])
                    if len(rem) >= 2:
                        leftovers.append(rem)
                else:
                    pin_pt = p1
                    internal_pts = [p0, p1]
                    if len(pts) >= 3:
                        leftovers.append(list(pts[1:]))
            matches.append(
                {
                    "stroke": stroke,
                    "id": sid,
                    "pts": pts,
                    "p0": p0,
                    "p1": p1,
                    "pin": pin_pt,
                    "internal_pts": internal_pts,
                    "out_len": v_len,
                    "leftovers": leftovers,
                }
            )
            break
    return matches


def _point_touches_polyline(pt, poly_pts, tol=1.25):
    for a, b in zip(poly_pts, poly_pts[1:]):
        if point_segment_distance(pt, a, b) <= tol:
            return True
    return False


def _find_mosfet_arrow(active, fills, used, triple, gate, lead_lo, lead_mid, lead_hi):
    """Find the MOSFET polarity arrowhead on the middle bulk lead or outer source."""
    n_chan = gate["n_chan"]
    span = triple["span"]
    max_dist = max(2.8, 0.35 * span)

    # Candidate triangles from filled shapes and small closed stroked triangles.
    tris = []
    for fill in fills:
        if fill["id"] in used:
            continue
        tri = _clean_triangle(fill.get("points"))
        if tri is not None:
            tri["ids"] = {fill["id"]}
            tris.append(tri)
    for stroke in active:
        if stroke["id"] in used or not stroke.get("closed") or stroke.get("curved"):
            continue
        tri = _clean_triangle(stroke.get("points"))
        if tri is not None:
            tri["ids"] = {stroke["id"]}
            tris.append(tri)

    # Deduplicate overlapping fill + stroked outline of the exact same arrowhead.
    merged = []
    for tri in tris:
        matched = False
        for existing in merged:
            if _dist(existing["centroid"], tri["centroid"]) <= 1.2:
                existing["ids"].update(tri["ids"])
                matched = True
                break
        if not matched:
            merged.append(tri)

    best = None
    lead_entries = [
        ("mid", lead_mid["p0"], lead_mid["p1"]),
        ("lo", lead_lo["p0"], lead_lo["p1"]),
        ("hi", lead_hi["p0"], lead_hi["p1"]),
    ]
    for tri in merged:
        c = tri["centroid"]
        for role, a, b in lead_entries:
            d = point_segment_distance(c, a, b)
            if d > max_dist:
                continue
            arrow_dir = _arrow_direction(tri["points"], n_chan)
            proj = _dot(arrow_dir, n_chan)
            if abs(proj) < 0.25:
                continue
            # Prefer bulk arrow when distance is comparable.
            priority = (0 if role == "mid" else 1, d)
            if best is None or priority < best[0]:
                best = (priority, role, proj, tri)
    if best is None:
        return None
    _, role, proj, tri = best
    if role == "mid":
        # Bulk arrow: pointing TOWARD channel (-n_chan) = NMOS, AWAY (+n_chan) = PMOS.
        mos_type = "nmos" if proj < 0 else "pmos"
    else:
        # Outer source arrow: pointing OUTWARD (+n_chan) = NMOS, INWARD (-n_chan) = PMOS.
        mos_type = "nmos" if proj > 0 else "pmos"
    return {
        "role": role,
        "mos_type": mos_type,
        "ids": tri["ids"],
        "bbox": tri["bbox"],
    }


def _pin_label_near(labels, pt, token, max_dist=18.0):
    target = token.upper()
    for item in labels or ():
        if str(item.get("text") or "").strip().upper() != target:
            continue
        box = item.get("bbox")
        if not box or len(box) != 4:
            continue
        cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
        if _dist((cx, cy), pt) <= max_dist:
            return _dist((cx, cy), pt)
    return None


def find_broken_channel_mosfets(active, fills, labels, used):
    """Recognise 3-segment broken-channel enhancement MOSFETs.

    Returns ``(transistors, used_ids, leftover_polylines)``.
    """
    used_ids = set()
    transistors = []
    leftovers = []

    triples = _collect_channel_triples(active, used)
    for triple in triples:
        if triple["ids"] & used_ids:
            continue
        gate = _find_gate(active, used | used_ids, triple)
        if gate is None:
            continue
        lo_leads = _extract_island_leads(active, used | used_ids, triple, gate, triple["lo"], "lo")
        hi_leads = _extract_island_leads(active, used | used_ids, triple, gate, triple["hi"], "hi")
        mid_leads = _extract_island_leads(active, used | used_ids, triple, gate, triple["mid"], "mid")
        if not lo_leads or not hi_leads or not mid_leads:
            continue

        # Pick longest valid lead on each outer island; keep ALL mid leads so
        # duplicate CAD bulk segments + L-jumpers are completely consumed.
        lead_lo = max(lo_leads, key=lambda item: (len(item["internal_pts"]), item["out_len"]))
        lead_hi = max(hi_leads, key=lambda item: (len(item["internal_pts"]), item["out_len"]))
        lead_mid = max(mid_leads, key=lambda item: (len(item["internal_pts"]), item["out_len"]))
        if len({lead_lo["id"], lead_hi["id"], lead_mid["id"]}) < 3:
            continue

        arrow = _find_mosfet_arrow(
            active,
            fills,
            used | used_ids,
            triple,
            gate,
            lead_lo,
            lead_mid,
            lead_hi,
        )
        if arrow is None:
            continue

        # Check whether the middle bulk lead(s) internally jumper to lo or hi.
        tied_lo = False
        tied_hi = False
        for ml in mid_leads:
            for pt in ml["internal_pts"][1:]:
                if _point_touches_polyline(pt, lead_lo["internal_pts"], tol=1.3):
                    tied_lo = True
                if _point_touches_polyline(pt, lead_hi["internal_pts"], tol=1.3):
                    tied_hi = True

        mos_type = arrow["mos_type"]
        # Determine Source vs Drain from arrow role, bulk jumper, pin labels, or L-gate corner.
        if arrow["role"] == "lo":
            source_role = "lo"
        elif arrow["role"] == "hi":
            source_role = "hi"
        elif tied_lo and not tied_hi:
            source_role = "lo"
        elif tied_hi and not tied_lo:
            source_role = "hi"
        else:
            # 4-terminal untied bulk: check printed S/D pin letters, else IEEE L-gate corner.
            s_lo = _pin_label_near(labels, lead_lo["pin"], "S")
            s_hi = _pin_label_near(labels, lead_hi["pin"], "S")
            d_lo = _pin_label_near(labels, lead_lo["pin"], "D")
            d_hi = _pin_label_near(labels, lead_hi["pin"], "D")
            if s_lo is not None and (s_hi is None or s_lo < s_hi):
                source_role = "lo"
            elif s_hi is not None and (s_lo is None or s_hi < s_lo):
                source_role = "hi"
            elif d_lo is not None and (d_hi is None or d_lo < d_hi):
                source_role = "hi"
            elif d_hi is not None and (d_lo is None or d_hi < d_lo):
                source_role = "lo"
            elif gate["l_end"] in ("lo", "hi"):
                source_role = gate["l_end"]
            else:
                source_role = "lo" if mos_type == "nmos" else "hi"

        source_lead = lead_lo if source_role == "lo" else lead_hi
        drain_lead = lead_hi if source_role == "lo" else lead_lo

        if (source_role == "lo" and tied_lo) or (source_role == "hi" and tied_hi):
            bulk_pin = source_lead["pin"]
            bulk_tied = True
        else:
            bulk_pin = lead_mid["pin"]
            bulk_tied = False

        # If another external wire T-touches the interior of the L-gate arm, emit
        # a short leftover segment stopping safely short of the gate bar so that
        # external T-tap still connects cleanly to g_pin.
        gate_leftovers = list(gate["leftovers"])
        if gate["lead_arm"] is not None:
            g_corner, g_pin = gate["lead_arm"]
            arm_vec = _sub(g_pin, g_corner)
            arm_len = _length(arm_vec)
            if arm_len > 3.5:
                arm_u = _unit(arm_vec)
                safe_start = _add(g_corner, _mul(arm_u, min(2.4, 0.35 * arm_len)))
                consumed_so_far = (
                    used
                    | used_ids
                    | triple["ids"]
                    | gate["stroke_ids"]
                    | {lead_lo["id"], lead_hi["id"]}
                    | {ml["id"] for ml in mid_leads}
                    | arrow["ids"]
                )
                has_mid_tap = False
                for other in active:
                    if other["id"] in consumed_so_far or other.get("closed"):
                        continue
                    for pt in other["points"]:
                        if (
                            point_segment_distance(pt, safe_start, g_pin) <= 1.2
                            and _dist(pt, g_pin) > 1.2
                        ):
                            has_mid_tap = True
                            break
                    if has_mid_tap:
                        break
                if has_mid_tap:
                    gate_leftovers.append([safe_start, g_pin])

        consumed_ids = (
            set(triple["ids"])
            | set(gate["stroke_ids"])
            | {lead_lo["id"], lead_hi["id"]}
            | {ml["id"] for ml in mid_leads}
            | set(arrow["ids"])
        )
        boxes = [
            triple["lo"]["stroke"]["bbox"],
            triple["mid"]["stroke"]["bbox"],
            triple["hi"]["stroke"]["bbox"],
            *gate["boxes"],
            lead_lo["stroke"]["bbox"],
            lead_hi["stroke"]["bbox"],
            *(ml["stroke"]["bbox"] for ml in mid_leads),
            arrow["bbox"],
        ]
        bbox = _bbox_union(boxes)
        model = "MN" if mos_type == "nmos" else "MP"
        pins = [
            {"name": "d", "point": drain_lead["pin"]},
            {"name": "g", "point": gate["g_pin"]},
            {"name": "s", "point": source_lead["pin"]},
            {"name": "b", "point": bulk_pin},
        ]
        transistors.append(
            {
                "kind": "M",
                "pins": pins,
                "bbox": bbox,
                "orientation": math.degrees(math.atan2(triple["u"][1], triple["u"][0])),
                "strokes": sorted(consumed_ids),
                "subtype": mos_type,
                "model": model,
                "value": model,
                "confidence": 0.90,
                "designator": None,
                "_printed_id": None,
                "evidence": [
                    {
                        "kind": "mosfet-broken-channel",
                        "islands": sorted(triple["ids"]),
                        "gate": sorted(gate["stroke_ids"]),
                    },
                    {
                        "kind": "mosfet-bulk-arrow" if arrow["role"] == "mid" else "mosfet-source-arrow",
                        "polarity": mos_type,
                        "bulk_tied": bulk_tied,
                    },
                ],
            }
        )
        used_ids.update(consumed_ids)
        leftovers.extend(gate_leftovers)
        leftovers.extend(lead_lo["leftovers"])
        leftovers.extend(lead_hi["leftovers"])
        if not bulk_tied:
            leftovers.extend(lead_mid["leftovers"])

    return transistors, used_ids, leftovers

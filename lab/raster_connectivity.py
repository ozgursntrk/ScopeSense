"""Joint pin-to-wire connectivity reconstruction for raster schematics.

The wire tracer reports geometric segments and contacts, while the pin
recognizer reports symbol-local pin tips.  Neither alone reliably handles
abutting transistor/resistor leads, fragmented tracer segments around a pin,
missing short lead stubs, or port circles next to a base pin.  This module
combines both sources plus the crop ink mask and only adds short bridge
segments when geometric and ink evidence agree.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict

import cv2
import numpy as np


def _gray_ink(rgb):
    if not isinstance(rgb, np.ndarray) or rgb.ndim != 3 or rgb.shape[2] != 3:
        return None
    if rgb.dtype != np.uint8:
        rgb = np.clip(rgb, 0, 255).astype(np.uint8)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    if float(gray.mean()) < 110:
        gray = 255 - gray
    try:
        otsu, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        threshold = max(110.0, min(205.0, float(otsu)))
    except cv2.error:
        threshold = 175.0
    ink = (gray < threshold).astype(np.uint8)
    if not ink.any():
        return ink, np.full(gray.shape, 99.0, dtype=np.float32)
    # Drop isolated single-pixel scanner noise; keep connectivity geometry.
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    clean = np.zeros_like(ink)
    for label in range(1, count):
        if int(stats[label, cv2.CC_STAT_AREA]) >= 2:
            clean[labels == label] = 1
    dist = cv2.distanceTransform((1 - clean).astype(np.uint8), cv2.DIST_L2, 5)
    return clean, dist


def _box_pixels(det, width, height):
    try:
        x1, y1, x2, y2 = (float(v) for v in det["box"])
    except (KeyError, TypeError, ValueError):
        return None
    return [
        max(0.0, x1 * width),
        max(0.0, y1 * height),
        min(float(width), x2 * width),
        min(float(height), y2 * height),
    ]


def _selected_pins(detections, pin_result, width, height, min_confidence):
    det_by_id = {}
    for det in detections:
        if isinstance(det, dict) and isinstance(det.get("id"), str):
            det_by_id[det["id"]] = det
    pins = []
    symbols = (pin_result or {}).get("symbols") if isinstance(pin_result, dict) else None
    if not isinstance(symbols, dict):
        return pins
    for ident, entry in symbols.items():
        if not isinstance(entry, dict) or entry.get("status") != "ok":
            continue
        if float(entry.get("confidence", 0.0)) < min_confidence:
            continue
        det = det_by_id.get(ident)
        if det is None:
            continue
        box = _box_pixels(det, width, height)
        if box is None:
            continue
        box_w = max(1.0, box[2] - box[0])
        box_h = max(1.0, box[3] - box[1])
        cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
        for name, data in (entry.get("pins") or {}).items():
            if not isinstance(data, dict):
                continue
            conf = float(data.get("confidence", 0.0))
            if conf < min_confidence:
                continue
            point = data.get("point")
            if not isinstance(point, (list, tuple)) or len(point) < 2:
                continue
            try:
                px, py = float(point[0]), float(point[1])
            except (TypeError, ValueError):
                continue
            if not (0 <= px <= width and 0 <= py <= height):
                continue
            ox, oy = px - cx, py - cy
            length = math.hypot(ox, oy)
            outward = [ox / length, oy / length] if length > 1e-6 else [0.0, 0.0]
            pins.append(
                {
                    "key": f"{ident}.{name}",
                    "component": ident,
                    "pin": name,
                    "class": det.get("class"),
                    "point": [px, py],
                    "confidence": conf,
                    "box_px": box,
                    "box_size": max(box_w, box_h),
                    "outward": outward,
                }
            )
    pins.sort(key=lambda item: (item["component"], item["pin"]))
    return pins


def _closest_point_on_segment(point, a, b):
    px, py = float(point[0]), float(point[1])
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 <= 1e-12:
        return [ax, ay], math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    qx, qy = ax + t * dx, ay + t * dy
    return [qx, qy], math.hypot(px - qx, py - qy)


def _line_ink_fraction(ink_dist, a, b, radius=1.6, skip_inside_circle=None):
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    length = math.hypot(bx - ax, by - ay)
    steps = max(2, int(math.ceil(length / 1.0)))
    if skip_inside_circle is not None:
        cx, cy, radius_circle = skip_inside_circle
    else:
        cx = cy = radius_circle = None
    samples = 0
    hits = 0
    for index in range(steps + 1):
        t = index / steps
        px = ax + (bx - ax) * t
        py = ay + (by - ay) * t
        if cx is not None and math.hypot(px - cx, py - cy) <= radius_circle:
            continue
        samples += 1
        ix = int(round(px))
        iy = int(round(py))
        if 0 <= iy < ink_dist.shape[0] and 0 <= ix < ink_dist.shape[1]:
            if float(ink_dist[iy, ix]) <= radius:
                hits += 1
    if samples == 0:
        return 0.0
    return hits / samples


def _line_enters_other_box(a, b, boxes, owner_boxes, endpoint_margin=3.0):
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    length = math.hypot(bx - ax, by - ay)
    if length <= 1e-6:
        return False
    steps = max(3, int(math.ceil(length / 2.0)))
    checked = 0
    inside = 0
    for index in range(1, steps):
        t = index / steps
        px = ax + (bx - ax) * t
        py = ay + (by - ay) * t
        # Ignore the portions nearest the two endpoint boxes (leads live there).
        if math.hypot(px - ax, py - ay) <= endpoint_margin or math.hypot(px - bx, py - by) <= endpoint_margin:
            continue
        checked += 1
        for box_index, box in enumerate(boxes):
            if box_index in owner_boxes:
                continue
            if box[0] + 1.0 <= px <= box[2] - 1.0 and box[1] + 1.0 <= py <= box[3] - 1.0:
                inside += 1
                break
    if checked == 0:
        return False
    return inside / checked > 0.45


def _direction_dot(pin, target):
    ox, oy = pin["outward"]
    vx = float(target[0]) - float(pin["point"][0])
    vy = float(target[1]) - float(pin["point"][1])
    length = math.hypot(vx, vy)
    if length <= 1e-6 or math.hypot(ox, oy) <= 1e-6:
        return 0.0
    return (ox * vx + oy * vy) / length


def _nearest_port_for_pin(pin, open_circles, ink_dist, max_distance):
    best = None
    for circle in open_circles:
        center = circle.get("center")
        if not (isinstance(center, (list, tuple)) and len(center) == 2):
            continue
        distance = math.hypot(
            float(center[0]) - pin["point"][0], float(center[1]) - pin["point"][1]
        )
        if distance > max_distance:
            continue
        align = _direction_dot(pin, center)
        if align < 0.15:
            continue
        radius = float(circle.get("radius", 4.0) or 4.0)
        ink_fraction = _line_ink_fraction(
            ink_dist,
            pin["point"],
            center,
            radius=1.7,
            skip_inside_circle=(center[0], center[1], max(1.0, radius * 0.55)),
        )
        if ink_fraction < 0.55:
            continue
        score = 0.55 * ink_fraction + 0.30 * max(0.0, align) + 0.15 * (1.0 - distance / max_distance)
        candidate = {
            "circle": circle,
            "point": [float(center[0]), float(center[1])],
            "distance": distance,
            "ink_fraction": ink_fraction,
            "alignment": align,
            "score": score,
        }
        if best is None or score > best["score"]:
            best = candidate
    return best


def reconstruct_connectivity(
    rgb,
    detections,
    pin_result,
    trace,
    *,
    ports_result=None,
    min_pin_confidence=0.5,
    policy=None,
):
    """Jointly reconcile pin tips with traced wires and local ink evidence."""
    del policy  # Policy filtering is applied by callers; raw geometry stays here.
    if not isinstance(trace, dict):
        trace = {"segments": [], "junctions": [], "contacts": [], "warnings": []}
    segments = []
    for segment in trace.get("segments") or []:
        if not isinstance(segment, (list, tuple)) or len(segment) != 2:
            continue
        try:
            a = [float(segment[0][0]), float(segment[0][1])]
            b = [float(segment[1][0]), float(segment[1][1])]
        except (TypeError, ValueError, IndexError):
            continue
        if math.hypot(a[0] - b[0], a[1] - b[1]) <= 0.25:
            continue
        segments.append([a, b])
    junctions = [dict(item) for item in (trace.get("junctions") or []) if isinstance(item, dict)]
    contacts = [dict(item) for item in (trace.get("contacts") or []) if isinstance(item, dict)]
    warnings = []
    ambiguities = []
    inferred = []
    pin_attachments = defaultdict(list)
    height, width = (rgb.shape[:2] if isinstance(rgb, np.ndarray) and rgb.ndim >= 2 else (0, 0))
    if height < 4 or width < 4:
        return {
            "trace": {
                "segments": segments,
                "junctions": junctions,
                "contacts": contacts,
                "warnings": list(trace.get("warnings") or []) + ["Crop too small for connectivity reconstruction."],
                "inferred_segments": [],
            },
            "inferred_segments": [],
            "pin_attachments": {},
            "ambiguities": [],
            "warnings": ["Crop too small for connectivity reconstruction."],
            "diagnostics": {"pins": 0, "inferred_segments": 0, "original_segments": len(segments)},
        }
    ink, ink_dist = _gray_ink(rgb)
    if ink is None:
        ink = np.zeros((height, width), dtype=np.uint8)
        ink_dist = np.full((height, width), 99.0, dtype=np.float32)
    det_boxes = []
    det_index = {}
    for index, det in enumerate(detections):
        box = _box_pixels(det, width, height) if isinstance(det, dict) else None
        det_boxes.append(box)
        if isinstance(det, dict) and isinstance(det.get("id"), str):
            det_index[det["id"]] = index
    pins = _selected_pins(detections, pin_result, width, height, min_pin_confidence)
    pin_by_component = defaultdict(list)
    for pin in pins:
        pin_by_component[pin["component"]].append(pin)
    if isinstance(ports_result, dict):
        open_circles = list(ports_result.get("open_circles") or [])
    else:
        try:
            from .raster_ports import detect_open_circles

            open_circles = detect_open_circles(rgb, detections)
        except Exception:
            open_circles = []
    inferred_methods = Counter()

    def add_inferred(a, b, method, confidence, evidence, extra_pins=()):
        ax, ay = float(a[0]), float(a[1])
        bx, by = float(b[0]), float(b[1])
        if math.hypot(bx - ax, by - ay) <= 0.05:
            return None
        index = len(segments)
        segments.append([[ax, ay], [bx, by]])
        entry = {
            "segment_index": index,
            "a": [ax, ay],
            "b": [bx, by],
            "method": method,
            "confidence": round(float(max(0.0, min(1.0, confidence))), 3),
            "evidence": evidence,
            "pins": list(extra_pins),
        }
        inferred.append(entry)
        inferred_methods[method] += 1
        return index

    def attachment(pin, method, confidence, segment_index=None, detail=None):
        record = {
            "method": method,
            "confidence": round(float(max(0.0, min(1.0, confidence))), 3),
            "segment_index": segment_index,
        }
        if detail:
            record.update(detail)
        pin_attachments[pin["key"]].append(record)

    # 1. Reconcile each pin with nearby traced segments.  Bridging several
    # nearby segments through the same pin point also repairs fragmented tracer
    # output around a lead (for example, two pieces ending a few pixels apart
    # on opposite sides of the pin).
    original_segment_count = len(segments)
    for pin in pins:
        box_index = det_index.get(pin["component"])
        owner_boxes = {box_index} if box_index is not None else set()
        attach_tol = max(4.0, min(7.5, 0.07 * pin["box_size"]))
        near = []
        for seg_index in range(original_segment_count):
            a, b = segments[seg_index]
            q, dist = _closest_point_on_segment(pin["point"], a, b)
            if dist <= attach_tol:
                near.append((dist, seg_index, q))
        near.sort(key=lambda item: (item[0], item[1]))
        for dist, seg_index, q in near:
            if dist <= 0.2:
                attachment(pin, "segment_on_pin", pin["confidence"], seg_index, {"distance": round(dist, 2)})
                continue
            ink_fraction = _line_ink_fraction(ink_dist, pin["point"], q, radius=1.6)
            if ink_fraction < 0.45 and dist > 1.5:
                continue
            if _line_enters_other_box(pin["point"], q, det_boxes, owner_boxes, endpoint_margin=1.0):
                continue
            bridge_index = add_inferred(
                pin["point"],
                q,
                "pin_segment_bridge",
                min(pin["confidence"], 0.85) * (0.75 + 0.25 * ink_fraction),
                {
                    "pin": pin["key"],
                    "nearest_point": [round(q[0], 2), round(q[1], 2)],
                    "ink_fraction": round(ink_fraction, 3),
                    "gap": round(dist, 2),
                },
                extra_pins=[pin["key"]],
            )
            if bridge_index is not None:
                attachment(
                    pin,
                    "pin_segment_bridge",
                    pin["confidence"],
                    bridge_index,
                    {"target_segment": seg_index, "gap": round(dist, 2)},
                )
        # If a pin is not near any traced segment, try a conservative short gap
        # bridge to the nearest traced segment along the outward lead direction.
        if not near and original_segment_count:
            max_gap = min(36.0, max(12.0, 0.45 * pin["box_size"]))
            best = None
            for seg_index in range(original_segment_count):
                a, b = segments[seg_index]
                q, dist = _closest_point_on_segment(pin["point"], a, b)
                if dist > max_gap or dist <= 0.2:
                    continue
                align = _direction_dot(pin, q)
                if align < 0.25:
                    continue
                if _line_enters_other_box(pin["point"], q, det_boxes, owner_boxes, endpoint_margin=2.0):
                    continue
                ink_fraction = _line_ink_fraction(ink_dist, pin["point"], q, radius=1.6)
                if ink_fraction < 0.82:
                    continue
                score = ink_fraction * 0.7 + align * 0.2 + (1.0 - dist / max_gap) * 0.1
                candidate = (score, dist, seg_index, q, ink_fraction, align)
                if best is None or candidate[0] > best[0]:
                    best = candidate
            if best is not None:
                score, dist, seg_index, q, ink_fraction, align = best
                bridge_index = add_inferred(
                    pin["point"],
                    q,
                    "gap_pin_wire",
                    min(pin["confidence"], 0.8) * ink_fraction,
                    {
                        "pin": pin["key"],
                        "target_segment": seg_index,
                        "gap": round(dist, 2),
                        "ink_fraction": round(ink_fraction, 3),
                        "alignment": round(align, 3),
                    },
                    extra_pins=[pin["key"]],
                )
                if bridge_index is not None:
                    attachment(
                        pin,
                        "gap_pin_wire",
                        min(pin["confidence"], 0.8) * ink_fraction,
                        bridge_index,
                        {"target_segment": seg_index, "gap": round(dist, 2)},
                    )

    # 2. Bridge tiny endpoint-to-endpoint tracer fragmentation only when ink
    # proves continuity.  This is intentionally narrower than pin bridging.
    endpoints = []
    for seg_index in range(original_segment_count):
        a, b = segments[seg_index]
        endpoints.append((seg_index, 0, a))
        endpoints.append((seg_index, 1, b))
    for first in range(len(endpoints)):
        seg_a, end_a, point_a = endpoints[first]
        for second in range(first + 1, len(endpoints)):
            seg_b, end_b, point_b = endpoints[second]
            if seg_a == seg_b:
                continue
            gap = math.hypot(point_a[0] - point_b[0], point_a[1] - point_b[1])
            if gap <= 0.35 or gap > 2.5:
                continue
            if _line_ink_fraction(ink_dist, point_a, point_b, radius=1.4) < 0.8:
                continue
            add_inferred(
                point_a,
                point_b,
                "wire_fragment_bridge",
                min(0.75, 0.55 + 0.2 * (1.0 - gap / 2.5)),
                {
                    "segments": [seg_a, seg_b],
                    "gap": round(gap, 2),
                },
            )

    # 3. Pairwise pin reconciliation: abutting leads, short missing gaps with
    # ink continuity, and close multi-candidate ambiguity guards.
    gap_candidates = defaultdict(list)
    abut_pairs = []
    for first in range(len(pins)):
        pin_a = pins[first]
        for second in range(first + 1, len(pins)):
            pin_b = pins[second]
            if pin_a["component"] == pin_b["component"]:
                continue
            distance = math.hypot(
                pin_a["point"][0] - pin_b["point"][0],
                pin_a["point"][1] - pin_b["point"][1],
            )
            abut_tol = max(4.0, min(6.5, 0.05 * min(pin_a["box_size"], pin_b["box_size"])))
            max_gap = min(48.0, max(12.0, 0.62 * max(pin_a["box_size"], pin_b["box_size"])))
            if distance > max_gap:
                continue
            ink_fraction = _line_ink_fraction(
                ink_dist, pin_a["point"], pin_b["point"], radius=1.5
            )
            if distance <= abut_tol:
                if ink_fraction < 0.55:
                    continue
                score = ink_fraction * 0.8 + (1.0 - distance / max(abut_tol, 1.0)) * 0.2
                abut_pairs.append(
                    {
                        "a": pin_a,
                        "b": pin_b,
                        "distance": distance,
                        "ink_fraction": ink_fraction,
                        "score": score,
                    }
                )
                continue
            if ink_fraction < 0.85:
                continue
            align_a = _direction_dot(pin_a, pin_b["point"])
            align_b = _direction_dot(pin_b, pin_a["point"])
            if align_a < 0.2 or align_b < 0.2:
                continue
            owner_boxes = {
                index for index in (det_index.get(pin_a["component"]), det_index.get(pin_b["component"])) if index is not None
            }
            if _line_enters_other_box(pin_a["point"], pin_b["point"], det_boxes, owner_boxes, endpoint_margin=3.0):
                continue
            score = (
                ink_fraction * 0.55
                + (align_a + align_b) * 0.15
                + max(0.0, 1.0 - distance / max_gap) * 0.15
            )
            candidate = {
                "a": pin_a,
                "b": pin_b,
                "distance": distance,
                "ink_fraction": ink_fraction,
                "alignment": (align_a + align_b) / 2.0,
                "score": score,
            }
            gap_candidates[pin_a["key"]].append(candidate)
            gap_candidates[pin_b["key"]].append(candidate)

    def choose_unique(candidates, pin_key):
        if not candidates:
            return None
        ordered = sorted(candidates, key=lambda item: (-item["score"], item["distance"]))
        best = ordered[0]
        if len(ordered) > 1:
            second = ordered[1]
            other_best = second["b"] if best["a"]["key"] == pin_key else second["a"]
            best_other = best["b"] if best["a"]["key"] == pin_key else best["a"]
            if (
                other_best["key"] != best_other["key"]
                and best["score"] - second["score"] < 0.08
                and abs(best["distance"] - second["distance"]) < 1.35
            ):
                ambiguities.append(
                    {
                        "kind": "ambiguous_contact",
                        "pin": pin_key,
                        "candidates": [best_other["key"], other_best["key"]],
                        "points": [best_other["point"], other_best["point"]],
                        "reason": "two nearby terminals have comparable ink-bridge evidence.",
                    }
                )
                return None
        return best

    # 3a. Abutment links (mutually nearest).
    abut_by_pin = defaultdict(list)
    for pair in abut_pairs:
        abut_by_pin[pair["a"]["key"]].append(pair)
        abut_by_pin[pair["b"]["key"]].append(pair)
    abut_seen = set()
    for pin_key in sorted(abut_by_pin):
        chosen = choose_unique(abut_by_pin[pin_key], pin_key)
        if chosen is None:
            continue
        other_key = (
            chosen["b"]["key"] if chosen["a"]["key"] == pin_key else chosen["a"]["key"]
        )
        pair_id = tuple(sorted((pin_key, other_key)))
        if pair_id in abut_seen:
            continue
        other_chosen = choose_unique(abut_by_pin.get(other_key, []), other_key)
        if other_chosen is None:
            continue
        other_target = (
            other_chosen["b"]["key"]
            if other_chosen["a"]["key"] == other_key
            else other_chosen["a"]["key"]
        )
        if other_target != pin_key:
            continue
        abut_seen.add(pair_id)
        confidence = (
            min(chosen["a"]["confidence"], chosen["b"]["confidence"])
            * (0.75 + 0.25 * chosen["ink_fraction"])
        )
        seg_index = add_inferred(
            chosen["a"]["point"],
            chosen["b"]["point"],
            "pin_abutment",
            confidence,
            {
                "pins": [chosen["a"]["key"], chosen["b"]["key"]],
                "distance": round(chosen["distance"], 2),
                "ink_fraction": round(chosen["ink_fraction"], 3),
            },
            extra_pins=[chosen["a"]["key"], chosen["b"]["key"]],
        )
        if seg_index is not None:
            for pin in (chosen["a"], chosen["b"]):
                attachment(
                    pin,
                    "pin_abutment",
                    confidence,
                    seg_index,
                    {"other_pin": chosen["b"]["key"] if pin is chosen["a"] else chosen["a"]["key"]},
                )

    # 3b. Short pin-to-pin gaps with continuous ink (missing lead/wire stub).
    gap_seen = set()
    for pin_key in sorted(gap_candidates):
        chosen = choose_unique(gap_candidates[pin_key], pin_key)
        if chosen is None:
            continue
        other_key = (
            chosen["b"]["key"] if chosen["a"]["key"] == pin_key else chosen["a"]["key"]
        )
        pair_id = tuple(sorted((pin_key, other_key)))
        if pair_id in gap_seen:
            continue
        other_chosen = choose_unique(gap_candidates.get(other_key, []), other_key)
        if other_chosen is None:
            continue
        other_target = (
            other_chosen["b"]["key"]
            if other_chosen["a"]["key"] == other_key
            else other_chosen["a"]["key"]
        )
        if other_target != pin_key:
            continue
        gap_seen.add(pair_id)
        confidence = (
            min(chosen["a"]["confidence"], chosen["b"]["confidence"])
            * chosen["ink_fraction"]
            * 0.85
        )
        seg_index = add_inferred(
            chosen["a"]["point"],
            chosen["b"]["point"],
            "pin_gap_bridge",
            confidence,
            {
                "pins": [chosen["a"]["key"], chosen["b"]["key"]],
                "distance": round(chosen["distance"], 2),
                "ink_fraction": round(chosen["ink_fraction"], 3),
                "alignment": round(chosen["alignment"], 3),
            },
            extra_pins=[chosen["a"]["key"], chosen["b"]["key"]],
        )
        if seg_index is not None:
            for pin in (chosen["a"], chosen["b"]):
                attachment(
                    pin,
                    "pin_gap_bridge",
                    confidence,
                    seg_index,
                    {"other_pin": chosen["b"]["key"] if pin is chosen["a"] else chosen["a"]["key"]},
                )

    # 4. Pin to open-circle port terminal links (covers old tracer output
    # where a short base wire to the circle was not traced at all).
    for pin in pins:
        max_port_distance = max(22.0, min(38.0, 0.42 * pin["box_size"]))
        candidate = _nearest_port_for_pin(pin, open_circles, ink_dist, max_port_distance)
        if candidate is None:
            continue
        confidence = min(pin["confidence"], 0.85) * (
            0.75 + 0.25 * candidate["ink_fraction"]
        )
        seg_index = add_inferred(
            pin["point"],
            candidate["point"],
            "pin_to_port",
            confidence,
            {
                "pin": pin["key"],
                "port_id": candidate["circle"].get("id"),
                "distance": round(candidate["distance"], 2),
                "ink_fraction": round(candidate["ink_fraction"], 3),
                "alignment": round(candidate["alignment"], 3),
            },
            extra_pins=[pin["key"]],
        )
        if seg_index is not None:
            attachment(
                pin,
                "pin_to_port",
                confidence,
                seg_index,
                {"port_id": candidate["circle"].get("id")},
            )

    # 4b. Open-circle terminals are wire endpoints on the symbol's side.  A
    # cleaned wire tracer may stop at the ring edge several pixels short of the
    # circle centre; bridge the terminal to the nearest substantial wire
    # segment so the port/net label can resolve to the same electrical root.
    if open_circles:
        existing_segments = list(segments)
        for circle in open_circles:
            center = circle.get("center")
            if not (isinstance(center, (list, tuple)) and len(center) == 2):
                continue
            cx, cy = float(center[0]), float(center[1])
            radius = float(circle.get("radius", 4.0) or 4.0)
            max_distance = max(12.0, radius * 2.2)
            best = None
            for seg_index, (a, b) in enumerate(existing_segments):
                length = math.hypot(b[0] - a[0], b[1] - a[1])
                if length < 8.0:
                    continue
                q, dist = _closest_point_on_segment(center, a, b)
                if dist > max_distance:
                    continue
                if best is None or dist < best[0]:
                    best = (dist, seg_index, q)
            if best is None or best[0] <= 0.8:
                continue
            dist, seg_index, q = best
            confidence = 0.78 * (1.0 - 0.35 * (dist / max_distance))
            add_inferred(
                [cx, cy],
                q,
                "port_terminal_bridge",
                confidence,
                {
                    "port_id": circle.get("id"),
                    "target_segment": seg_index,
                    "distance": round(dist, 2),
                },
            )

    # 5. Report ambiguous pin recognition entries without altering geometry.
    symbols = (pin_result or {}).get("symbols") if isinstance(pin_result, dict) else None
    if isinstance(symbols, dict):
        for ident, entry in sorted(symbols.items()):
            if not isinstance(entry, dict):
                continue
            if entry.get("status") != "ok":
                ambiguities.append(
                    {
                        "kind": "ambiguous_pin",
                        "symbol": ident,
                        "status": entry.get("status"),
                        "confidence": entry.get("confidence"),
                        "warnings": list(entry.get("warnings") or []),
                        "reason": "pin recognizer reported an uncertain symbol; pins were not assumed.",
                    }
                )
            elif any(float(data.get("confidence", 0.0)) < 0.6 for data in (entry.get("pins") or {}).values() if isinstance(data, dict)):
                low_pins = [
                    name
                    for name, data in (entry.get("pins") or {}).items()
                    if isinstance(data, dict) and float(data.get("confidence", 0.0)) < 0.6
                ]
                unresolved = [
                    name
                    for name in low_pins
                    if not pin_attachments.get(f"{ident}.{name}")
                ]
                ambiguities.append(
                    {
                        "kind": "low_confidence_pin",
                        "symbol": ident,
                        "pins": low_pins,
                        "unresolved_pins": unresolved,
                        "resolved": not unresolved,
                        "confidence": entry.get("confidence"),
                        "reason": (
                            "at least one pin confidence is below 0.6; "
                            + (
                                "wire geometry resolved the attachment but manual review is required."
                                if not unresolved
                                else "one or more low-confidence pins have no verified wire attachment."
                            )
                        ),
                    }
                )
    if ambiguities:
        warnings.append(
            f"{len(ambiguities)} pin/contact ambiguity item(s) recorded for review."
        )
    attachment_counts = {
        key: {
            "count": len(records),
            "methods": sorted({record["method"] for record in records}),
            "max_confidence": max((record["confidence"] for record in records), default=0.0),
        }
        for key, records in sorted(pin_attachments.items())
    }
    result_trace = {
        "segments": segments,
        "junctions": junctions,
        "contacts": contacts,
        "warnings": list(dict.fromkeys(list(trace.get("warnings") or []) + warnings)),
        "inferred_segments": inferred,
    }
    return {
        "trace": result_trace,
        "inferred_segments": inferred,
        "pin_attachments": attachment_counts,
        "pin_attachment_details": {key: value for key, value in pin_attachments.items()},
        "ambiguities": ambiguities,
        "warnings": list(dict.fromkeys(str(w)[:240] for w in warnings if str(w).strip())),
        "diagnostics": {
            "pins": len(pins),
            "original_segments": original_segment_count,
            "final_segments": len(segments),
            "inferred_segments": len(inferred),
            "inferred_methods": dict(sorted(inferred_methods.items())),
            "attached_pins": sum(1 for records in pin_attachments.values() if records),
            "open_circles": len(open_circles),
            "ambiguities": len(ambiguities),
        },
    }


def audit_electrical_completeness(
    graph,
    *,
    schema_issues=(),
    detections=None,
    pin_result=None,
    ports_result=None,
    connectivity=None,
    ground_expected=0,
    ground_anchor_names=(),
    trace=None,
):
    """Separate graph-schema validity from electrical completeness review."""
    findings = []

    def add_finding(kind, severity, message, **extra):
        finding = {"kind": kind, "severity": severity, "message": message}
        for key, value in extra.items():
            if value is not None:
                finding[key] = value
        findings.append(finding)

    components = list(graph.get("components") or []) if isinstance(graph, dict) else []
    pins_by_net = defaultdict(list)
    for component in components:
        for pin in component.get("pins") or []:
            net = pin.get("net")
            if not net:
                continue
            pins_by_net[str(net)].append(
                {
                    "component": component.get("id"),
                    "kind": component.get("kind"),
                    "pin": pin.get("name"),
                    "point": pin.get("point"),
                }
            )
    ports = [item for item in (graph.get("ports") or []) if isinstance(item, dict)] if isinstance(graph, dict) else []
    supplies = [item for item in (graph.get("supplies") or []) if isinstance(item, dict)] if isinstance(graph, dict) else []
    port_nets = {str(item.get("net")) for item in ports if item.get("net")}
    supply_nets = {str(item.get("net")) for item in supplies if item.get("net")}
    intentional_nets = port_nets | supply_nets | {"0"}
    active_kinds = {"Q", "M", "E"}

    # 1. Floating pins and open active terminals.
    for net_name, entries in sorted(pins_by_net.items()):
        if len(entries) != 1 or net_name in intentional_nets:
            continue
        entry = entries[0]
        add_finding(
            "floating_pin",
            "blocker",
            f"{entry['component']}.{entry['pin']} on net {net_name} has no second connection "
            "and is not a recognized supply, ground, test point or port.",
            component=entry["component"],
            pin=entry["pin"],
            net=net_name,
            points=[entry["point"]] if entry.get("point") else None,
        )
        if entry.get("kind") in active_kinds:
            add_finding(
                "open_transistor_terminal",
                "blocker",
                f"{entry['component']} ({entry.get('kind')}) terminal {entry['pin']} is open.",
                component=entry["component"],
                pin=entry["pin"],
                net=net_name,
                points=[entry["point"]] if entry.get("point") else None,
            )

    # 2. Intentional ports (and test points) are review metadata, not floating pins.
    for port in ports:
        label = port.get("label")
        role = port.get("role") or "unknown"
        net = port.get("net")
        if net is None:
            add_finding(
                "ambiguous_contact",
                "warning",
                f"Port terminal {port.get('id')} ({label or 'unlabeled'}) has no resolved net.",
                points=[port.get("point")] if port.get("point") else None,
            )
        else:
            add_finding(
                "intentional_port",
                "info",
                f"Port {port.get('id')} role={role} label={label or '?'} on net {net}.",
                net=str(net),
                label=label,
                role=role,
                points=[port.get("point")] if port.get("point") else None,
            )

    # 3. Ground loss.
    anchor_names = [str(name) for name in (ground_anchor_names or ())]
    expected_grounds = int(ground_expected or 0)
    if expected_grounds > 0:
        if anchor_names:
            if any(name != "0" for name in anchor_names) or not any(name == "0" for name in anchor_names):
                add_finding(
                    "ground_loss",
                    "blocker",
                    f"{expected_grounds} ground symbol(s) were detected but anchor net names "
                    f"{sorted(set(anchor_names))} do not all resolve to SPICE ground 0.",
                    nets=sorted(set(anchor_names)),
                )
        elif not any(str(net.get("name")) == "0" for net in graph.get("nets") or []) and "0" not in pins_by_net:
            add_finding(
                "ground_loss",
                "blocker",
                f"{expected_grounds} ground symbol(s) were detected but the graph has no ground net 0.",
            )

    # 4. Suspected shorts: multiple pins of one component on one net, or
    # conflicting supply polarity/ground on one electrical net.
    for component in components:
        pins = component.get("pins") or []
        by_net = defaultdict(list)
        for pin in pins:
            if pin.get("net"):
                by_net[str(pin["net"])].append(pin.get("name"))
        for net_name, names in sorted(by_net.items()):
            if len(names) <= 1:
                continue
            name_set = set(names)
            diode_tie = (
                component.get("kind") == "Q"
                and name_set == {"b", "c"}
            ) or (
                component.get("kind") == "M"
                and name_set == {"g", "d"}
            )
            if diode_tie:
                add_finding(
                    "suspected_short",
                    "warning",
                    f"{component.get('id')} {component.get('kind')} pins {sorted(names)} share "
                    f"net {net_name} (diode-connected configuration; verify intent).",
                    component=component.get("id"),
                    net=net_name,
                    pins=sorted(names),
                    diode_connected=True,
                )
            else:
                add_finding(
                    "suspected_short",
                    "blocker",
                    f"{component.get('id')} pins {sorted(names)} share net {net_name}.",
                    component=component.get("id"),
                    net=net_name,
                    pins=sorted(names),
                )
    supply_by_net = defaultdict(list)
    for supply in supplies:
        if supply.get("net"):
            supply_by_net[str(supply["net"])].append(supply)
    for net_name, items in sorted(supply_by_net.items()):
        polarities = {item.get("polarity") for item in items if item.get("polarity")}
        if len(polarities) > 1:
            add_finding(
                "suspected_short",
                "blocker",
                f"Net {net_name} carries conflicting supply polarities {sorted(polarities)}.",
                net=net_name,
            )
        if net_name == "0" and any(p != "ground" for p in polarities):
            add_finding(
                "suspected_short",
                "blocker",
                f"Supply label(s) are attached to ground net 0 on {net_name}.",
                net=net_name,
            )

    # 5. Missing positive supply on active circuits.
    active_components = [
        component for component in components if component.get("kind") in active_kinds
    ]
    if active_components:
        positive_supplies = [
            item
            for item in supplies
            if item.get("polarity") == "positive" and item.get("net") is not None
        ]
        if not positive_supplies:
            add_finding(
                "missing_supply",
                "blocker",
                "Active circuit has no recognized positive supply rail (VCC/VDD/positive voltage label).",
                components=[component.get("id") for component in active_components],
            )

    # 6. Ambiguities from connectivity and graph construction.
    seen_ambiguous_components = set()
    for item in (connectivity or {}).get("ambiguities") or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        if kind == "low_confidence_pin" and item.get("resolved"):
            add_finding(
                "ambiguous_contact",
                "warning",
                f"{item.get('symbol')} low-confidence pin(s) {item.get('pins')} were attached "
                "using wire/ink geometry; verify manually.",
                component=item.get("symbol"),
                resolved=True,
            )
            continue
        add_finding(
            "ambiguous_contact",
            "blocker",
            str(item.get("reason") or "ambiguous pin/contact evidence."),
            component=item.get("symbol") or item.get("pin"),
            details=item,
        )
        if item.get("symbol"):
            seen_ambiguous_components.add(item["symbol"])
    for unknown in graph.get("unknowns") or [] if isinstance(graph, dict) else []:
        kind = unknown.get("kind")
        if kind == "ambiguous_pin_junction":
            add_finding(
                "ambiguous_contact",
                "blocker",
                str(unknown.get("message") or "ambiguous pin junction."),
                points=unknown.get("points"),
            )
        elif kind == "unconnected_pin":
            component = unknown.get("component")
            if component and component not in seen_ambiguous_components:
                add_finding(
                    "floating_pin",
                    "blocker",
                    str(unknown.get("message") or "unconnected pin."),
                    component=component,
                    points=unknown.get("points"),
                )

    # 7. Unconnected component islands (union by shared electrical net name).
    parent = {component.get("id"): component.get("id") for component in components}

    def find(item):
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(first, second):
        root_a, root_b = find(first), find(second)
        if root_a != root_b:
            parent[root_b] = root_a

    for entries in pins_by_net.values():
        components_on_net = sorted({entry["component"] for entry in entries})
        for other in components_on_net[1:]:
            union(components_on_net[0], other)
    islands = defaultdict(list)
    for component in components:
        ident = component.get("id")
        if ident in parent:
            islands[find(ident)].append(ident)
    if len(islands) > 1:
        groups = sorted((sorted(ids) for ids in islands.values()), key=lambda ids: ids[0])
        add_finding(
            "unconnected_island",
            "blocker",
            f"Circuit graph has {len(groups)} electrically disconnected component islands: {groups}.",
            islands=groups,
        )

    counts = Counter(finding["kind"] for finding in findings)
    severity_counts = Counter(finding["severity"] for finding in findings)
    blockers = [finding for finding in findings if finding["severity"] == "blocker"]
    schema_issues_list = [str(issue) for issue in (schema_issues or ())]
    electrical_ok = not blockers
    schema_ok = not schema_issues_list
    missing_values = [
        unknown
        for unknown in (graph.get("unknowns") or [])
        if isinstance(unknown, dict) and unknown.get("kind") == "missing_value"
    ] if isinstance(graph, dict) else []
    return {
        "schema_valid": schema_ok,
        "schema_issues": schema_issues_list,
        "electrically_complete": bool(schema_ok and electrical_ok),
        "auto_grade_ready": bool(schema_ok and electrical_ok and not missing_values),
        "missing_value_count": len(missing_values),
        "findings": findings,
        "counts": dict(sorted(counts.items())),
        "severity_counts": dict(sorted(severity_counts.items())),
        "blockers": [finding["message"] for finding in blockers],
        "warnings": [
            finding["message"] for finding in findings if finding["severity"] == "warning"
        ],
        "component_count": len(components),
        "net_count": len(pins_by_net),
        "island_count": len(islands),
    }

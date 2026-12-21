"""Procedural, fixed-seed tests for the pure OpenCV raster wire tracer.

The fixtures are generated from geometry only (no reference images or
filename/hash lookups).  Contacts, junctions and connectivity are checked
against explicit ground truth, and connectivity is verified independently
through :func:`lab.circuit_graph.resolve_pin_nets` after pixel-to-page
coordinate conversion.
"""

from __future__ import annotations

import itertools
import math
import time

import cv2
import numpy as np
from django.test import SimpleTestCase

from .circuit_graph import add_component, new_graph, resolve_pin_nets
from .raster_wires import trace_wires

INK = (18, 18, 18)
PAPER = (249, 248, 244)

CLASS_TO_KIND = {
    "resistor": "R",
    "capacitor": "C",
    "inductor": "L",
    "diode": "D",
    "bjt": "Q",
    "mosfet": "M",
    "opamp": "E",
    "voltage": "V",
    "current": "I",
    "ground": "J",
}


class Fixture:
    """Small procedural schematic canvas with explicit ground truth."""

    def __init__(self, width, height, scale=1.0, paper=PAPER, lw=3.0):
        self.scale = float(scale)
        self.width = int(round(width * scale))
        self.height = int(round(height * scale))
        self.lw = max(1, int(round(lw * scale)))
        self.base_lw = lw
        self.rgb = np.full((self.height, self.width, 3), paper, dtype=np.uint8)
        self.detections = []
        self.contacts = []
        self.junctions = []
        self.text_boxes = []
        self._contact_serial = 0

    def px(self, x, y):
        return int(round(x * self.scale)), int(round(y * self.scale))

    def line(self, points, *, color=INK, width=None, closed=False):
        thickness = self.lw if width is None else max(1, int(round(width * self.scale)))
        pts = np.array([self.px(x, y) for x, y in points], dtype=np.int32)
        cv2.polylines(self.rgb, [pts], closed, color, thickness, cv2.LINE_AA)

    def circle(self, x, y, radius, *, fill=True, color=INK, width=None):
        center = self.px(x, y)
        r = max(1, int(round(radius * self.scale)))
        thickness = -1 if fill else max(1, int(round((width or self.base_lw) * self.scale)))
        cv2.circle(self.rgb, center, r, color, thickness, cv2.LINE_AA)

    def text(self, text, x, y, scale=0.55, color=INK):
        font_scale = scale * self.scale
        thickness = max(1, int(round(1.2 * self.scale)))
        org = self.px(x, y)
        cv2.putText(
            self.rgb, text, org, cv2.FONT_HERSHEY_SIMPLEX, font_scale, color, thickness, cv2.LINE_AA
        )
        (tw, th), baseline = cv2.getTextSize(
            text, cv2.FONT_HERSHEY_SIMPLEX, font_scale, thickness
        )
        self.text_boxes.append((org[0], org[1] - th, org[0] + tw, org[1] + baseline))

    def add_detection(self, det_id, cls, box, glyph="box", contacts=(), orientation=0.0):
        """Add an axis-aligned detection box and draw a small symbol glyph.

        ``box`` is in base coordinates.  ``contacts`` items are
        ``(pin_key, side, position, net, outward)`` where ``position`` is a
        0..1 fraction along the side and ``outward`` is one of ``left``,
        ``right``, ``top``, ``bottom`` or a unit (dx, dy) pair.  The contact
        point is snapped onto the box side.
        """
        x1, y1, x2, y2 = [float(v) for v in box]
        ax1, ay1 = self.px(x1, y1)
        ax2, ay2 = self.px(x2, y2)
        self.detections.append(
            {
                "id": det_id,
                "class": cls,
                "box": [
                    ax1 / self.width,
                    ay1 / self.height,
                    ax2 / self.width,
                    ay2 / self.height,
                ],
                "score": 0.93,
            }
        )
        new_contact_points = []
        for pin_key, side, position, net, outward in contacts:
            if side == "left":
                point = (ax1, ay1 + position * (ay2 - ay1))
            elif side == "right":
                point = (ax2, ay1 + position * (ay2 - ay1))
            elif side == "top":
                point = (ax1 + position * (ax2 - ax1), ay1)
            else:
                point = (ax1 + position * (ax2 - ax1), ay2)
            if isinstance(outward, str):
                vec = {
                    "left": (-1.0, 0.0),
                    "right": (1.0, 0.0),
                    "top": (0.0, -1.0),
                    "bottom": (0.0, 1.0),
                }[outward]
            else:
                vec = (float(outward[0]), float(outward[1]))
            norm = math.hypot(vec[0], vec[1]) or 1.0
            vec = (vec[0] / norm, vec[1] / norm)
            self._contact_serial += 1
            self.contacts.append(
                {
                    "key": f"{det_id}:{pin_key}",
                    "id": det_id,
                    "class": cls,
                    "pin": pin_key,
                    "point": [float(point[0]), float(point[1])],
                    "side": side,
                    "net": net,
                    "outward": vec,
                }
            )
            new_contact_points.append(point)
        self._draw_glyph(det_id, cls, (ax1, ay1, ax2, ay2), glyph, orientation)
        if len(new_contact_points) >= 2:
            cx, cy = (ax1 + ax2) / 2.0, (ay1 + ay2) / 2.0
            w, h = max(2, ax2 - ax1), max(2, ay2 - ay1)
            for p in new_contact_points:
                dx, dy = cx - p[0], cy - p[1]
                dist = math.hypot(dx, dy)
                if dist > 2:
                    frac = min(0.22, max(0.08, 0.18 * min(w, h) / dist))
                    self.wire_actual(
                        [p, (p[0] + dx * frac, p[1] + dy * frac)],
                        width=max(1.0, self.base_lw - 0.6),
                    )
        return (ax1, ay1, ax2, ay2)

    def _draw_glyph(self, det_id, cls, box, glyph, orientation):
        x1, y1, x2, y2 = box
        w = max(2, x2 - x1)
        h = max(2, y2 - y1)
        m = max(2, int(round(0.14 * min(w, h))))
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        color = (30, 30, 30)
        if glyph == "resistor":
            if h >= w:
                pts = []
                n = 7
                for i in range(n):
                    yy = y1 + m + (h - 2 * m) * i / (n - 1)
                    xx = cx + (w * 0.24 if i % 2 else -w * 0.24) if 0 < i < n - 1 else cx
                    pts.append((xx, yy))
                cv2.polylines(
                    self.rgb,
                    [np.array([[int(round(x)), int(round(y))] for x, y in pts], dtype=np.int32)],
                    False,
                    color,
                    max(1, self.lw - 1),
                    cv2.LINE_AA,
                )
            else:
                pts = []
                n = 7
                for i in range(n):
                    xx = x1 + m + (w - 2 * m) * i / (n - 1)
                    yy = cy + (h * 0.24 if i % 2 else -h * 0.24) if 0 < i < n - 1 else cy
                    pts.append((xx, yy))
                cv2.polylines(
                    self.rgb,
                    [np.array([[int(round(x)), int(round(y))] for x, y in pts], dtype=np.int32)],
                    False,
                    color,
                    max(1, self.lw - 1),
                    cv2.LINE_AA,
                )
        elif glyph == "capacitor":
            if w >= h:
                px = (x1 + x2) / 2.0
                gap = w * 0.12
                cv2.line(self.rgb, (int(px - gap), y1 + m), (int(px - gap), y2 - m), color, self.lw)
                cv2.line(self.rgb, (int(px + gap), y1 + m), (int(px + gap), y2 - m), color, self.lw)
            else:
                py = (y1 + y2) / 2.0
                gap = h * 0.12
                cv2.line(self.rgb, (x1 + m, int(py - gap)), (x2 - m, int(py - gap)), color, self.lw)
                cv2.line(self.rgb, (x1 + m, int(py + gap)), (x2 - m, int(py + gap)), color, self.lw)
        elif glyph == "ground":
            icy = int(round(cy))
            cv2.line(self.rgb, (x1 + m, icy), (x2 - m, icy), color, self.lw)
            cv2.line(
                self.rgb,
                (x1 + m * 2, min(y2 - m, int(cy + h * 0.18))),
                (x2 - m * 2, min(y2 - m, int(cy + h * 0.18))),
                color,
                self.lw,
            )
        elif glyph in ("bjt", "mosfet"):
            cv2.line(self.rgb, (int(cx - w * 0.18), y1 + m * 2), (int(cx - w * 0.18), y2 - m * 2), color, self.lw)
            cv2.line(self.rgb, (x1 + m, int(cy)), (int(cx - w * 0.18), int(cy)), color, self.lw)
            cv2.line(
                self.rgb,
                (int(cx - w * 0.18), int(cy - h * 0.16)),
                (int(cx), int(y1 + h * 0.28)),
                color,
                self.lw,
            )
            cv2.line(
                self.rgb,
                (int(cx - w * 0.18), int(cy + h * 0.16)),
                (int(cx), int(y2 - h * 0.28)),
                color,
                self.lw,
            )
        elif glyph == "opamp":
            cv2.line(self.rgb, (x1 + m * 2, y1 + m), (x1 + m * 2, y2 - m), color, self.lw)
            cv2.line(self.rgb, (x1 + m * 2, y1 + m), (x2 - m, int(cy)), color, self.lw)
            cv2.line(self.rgb, (x1 + m * 2, y2 - m), (x2 - m, int(cy)), color, self.lw)
        else:
            cv2.rectangle(self.rgb, (x1 + m, y1 + m), (x2 - m, y2 - m), color, max(1, self.lw - 1))

    def wire(self, points, *, width=None, color=INK):
        """Draw a polyline whose points are given in base coordinates."""
        self.line(points, color=color, width=width)

    def wire_actual(self, points, *, width=None, color=INK):
        """Draw a polyline whose points are already in crop pixels."""
        base = [(x / self.scale, y / self.scale) for x, y in points]
        self.line(base, color=color, width=width)

    def dot(self, x, y, radius=7.0):
        self.circle(x, y, radius, fill=True)
        self.junctions.append({"point": [x * self.scale, y * self.scale], "kind": "dot", "verified": True})

    def tee(self, x, y):
        self.junctions.append({"point": [x * self.scale, y * self.scale], "kind": "tee", "verified": True})

    def connect_contact(self, contact_key, points, *, dots=(), tees=(), width=None):
        """Draw a wire from a contact point through base-coordinate points."""
        contact = next(c for c in self.contacts if c["key"] == contact_key)
        path = [(contact["point"][0] / self.scale, contact["point"][1] / self.scale)]
        path.extend(points)
        self.wire(path, width=width)
        for x, y in dots:
            self.dot(x, y)
        for x, y in tees:
            self.tee(x, y)

    def extend_into_boxes(self):
        """Small ink overshoot past contacts so lines reliably meet masked boxes."""
        for contact in self.contacts:
            px, py = contact["point"]
            ox, oy = contact["outward"]
            # Draw about two pixels into the box interior (opposite outward).
            end = (px - ox * max(2.0, 0.6 * self.lw), py - oy * max(2.0, 0.6 * self.lw))
            cv2.line(
                self.rgb,
                (int(round(px)), int(round(py))),
                (int(round(end[0])), int(round(end[1]))),
                INK,
                self.lw,
                cv2.LINE_AA,
            )


def _validate_fixture(fx):
    assert fx.detections, "fixture needs detections"
    for det in fx.detections:
        x1, y1, x2, y2 = det["box"]
        assert 0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1


def _transform_fixture(fx, *, angle=0.0, shear=0.0, pad=24):
    """Rotate/shear a fixture and recompute axis-aligned boxes and contacts."""
    if isinstance(fx, dict):
        src_rgb = fx["rgb"]
        src_h, src_w = src_rgb.shape[:2]
        src_dets = fx["detections"]
        src_contacts = fx["contacts"]
        src_junctions = fx["junctions"]
        src_text_boxes = fx.get("text_boxes", [])
        src_scale = fx.get("scale", 1.0)
    else:
        src_rgb = fx.rgb
        src_h, src_w = src_rgb.shape[:2]
        src_dets = fx.detections
        src_contacts = fx.contacts
        src_junctions = fx.junctions
        src_text_boxes = fx.text_boxes
        src_scale = fx.scale
    if abs(angle) < 1e-6 and abs(shear) < 1e-6:
        return {
            "rgb": src_rgb.copy(),
            "detections": [dict(d, box=list(d["box"])) for d in src_dets],
            "contacts": [dict(c, point=list(c["point"])) for c in src_contacts],
            "junctions": [dict(j, point=list(j["point"])) for j in src_junctions],
            "scale": src_scale,
            "text_boxes": list(src_text_boxes),
        }
    w, h = src_w, src_h
    theta = math.radians(angle)
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    # Affine linear part: rotation followed by horizontal shear.
    a = np.array(
        [[cos_t, -sin_t + shear * cos_t], [sin_t, cos_t + shear * sin_t]], dtype=np.float64
    )
    corners = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float64)
    mapped = corners @ a.T
    min_xy = mapped.min(axis=0)
    max_xy = mapped.max(axis=0)
    out_w = int(math.ceil(max_xy[0] - min_xy[0])) + 2 * pad
    out_h = int(math.ceil(max_xy[1] - min_xy[1])) + 2 * pad
    shift = np.array([pad - min_xy[0], pad - min_xy[1]], dtype=np.float64)
    mat = np.hstack([a, shift[:, None]])
    rgb = cv2.warpAffine(
        src_rgb, mat, (out_w, out_h), flags=cv2.INTER_LINEAR, borderValue=PAPER
    )

    def apply(point):
        arr = np.asarray(point, dtype=np.float64)
        if arr.ndim == 1:
            return a @ arr + shift
        return arr @ a.T + shift

    detections = []
    boxes_actual = {}
    for det in src_dets:
        x1, y1, x2, y2 = [det["box"][0] * w, det["box"][1] * h, det["box"][2] * w, det["box"][3] * h]
        c = apply(
            [
                [x1, y1],
                [x2, y1],
                [x2, y2],
                [x1, y2],
            ]
        )
        nx1, ny1 = c.min(axis=0) / [out_w, out_h]
        nx2, ny2 = c.max(axis=0) / [out_w, out_h]
        detections.append(
            {
                **det,
                "box": [float(nx1), float(ny1), float(nx2), float(ny2)],
            }
        )
        boxes_actual[det["id"]] = (
            float(nx1 * out_w),
            float(ny1 * out_h),
            float(nx2 * out_w),
            float(ny2 * out_h),
        )

    contacts = []
    for contact in src_contacts:
        point = apply(contact["point"])
        vec = a @ np.asarray(contact["outward"], dtype=np.float64)
        norm = float(np.linalg.norm(vec))
        vec = vec / norm if norm > 1e-9 else np.array([1.0, 0.0])
        box = boxes_actual[contact["id"]]
        x1, y1, x2, y2 = box
        # The wire exits the enlarged axis-aligned box along the transformed ray.
        candidates = []
        if abs(vec[0]) > 1e-9:
            for side, xx in (("left", x1), ("right", x2)):
                t = (xx - point[0]) / vec[0]
                if t >= -1e-6:
                    yy = point[1] + t * vec[1]
                    if y1 - 1e-6 <= yy <= y2 + 1e-6:
                        candidates.append((t, side, (xx, yy)))
        if abs(vec[1]) > 1e-9:
            for side, yy in (("top", y1), ("bottom", y2)):
                t = (yy - point[1]) / vec[1]
                if t >= -1e-6:
                    xx = point[0] + t * vec[0]
                    if x1 - 1e-6 <= xx <= x2 + 1e-6:
                        candidates.append((t, side, (xx, yy)))
        if candidates:
            t, side, hit = min(candidates, key=lambda item: item[0])
            new_point = [float(hit[0]), float(hit[1])]
        else:
            side = contact["side"]
            new_point = [float(point[0]), float(point[1])]
        contacts.append({**contact, "point": new_point, "side": side})

    # Transform existing contact-line extensions by re-rendering contracts:
    # external wires already cross the new AABB boundary because the old wire
    # continues outside the old box.
    junctions = [
        {**j, "point": [float(v) for v in apply(j["point"])]} for j in src_junctions
    ]
    text_boxes = []
    for x1, y1, x2, y2 in src_text_boxes:
        pts = apply([[x1, y1], [x2, y1], [x2, y2], [x1, y2]])
        text_boxes.append(tuple(pts.min(axis=0).tolist() + pts.max(axis=0).tolist()))
    return {
        "rgb": rgb,
        "detections": detections,
        "contacts": contacts,
        "junctions": junctions,
        "scale": src_scale,
        "text_boxes": text_boxes,
    }


def _apply_noise_blur(rgb, *, noise=0.0, blur=0.0, seed=7, gradient=0.0):
    out = rgb.astype(np.float32)
    if gradient:
        h, w = out.shape[:2]
        ramp = np.linspace(-gradient, gradient, w, dtype=np.float32)[None, :]
        out = out + ramp[:, :, None]
    if blur > 0:
        k = max(1, int(round(blur * 6)) | 1)
        out = cv2.GaussianBlur(out, (k, k), blur)
    if noise > 0:
        rng = np.random.default_rng(seed)
        out = out + rng.normal(0.0, noise, out.shape).astype(np.float32)
    return np.clip(out, 0, 255).astype(np.uint8)


def _match_contacts(predicted, truth, scale):
    tol = 5.0 * max(0.65, scale)
    used_pred = set()
    pairs = []
    unmatched_truth = []
    for gt in truth:
        best = None
        for index, pred in enumerate(predicted):
            if index in used_pred or pred["id"] != gt["id"]:
                continue
            dist = math.hypot(pred["point"][0] - gt["point"][0], pred["point"][1] - gt["point"][1])
            if dist > tol:
                continue
            side_ok = pred["side"] == gt["side"]
            score = dist + (0.0 if side_ok else tol * 2.0)
            if best is None or score < best[0]:
                best = (score, index, dist, side_ok)
        if best is None:
            unmatched_truth.append(gt)
        else:
            used_pred.add(best[1])
            pairs.append((gt, predicted[best[1]], best[2], best[3]))
    extras = [pred for index, pred in enumerate(predicted) if index not in used_pred]
    return pairs, extras, unmatched_truth


def _resolver_nets_for_result(result, detections, width, height, unit=2.0):
    graph = new_graph(1, width / unit, height / unit, [0, 0, width / unit, height / unit])
    by_det = {det["id"]: [] for det in detections}
    det_by_id = {det["id"]: det for det in detections}
    for index, contact in enumerate(result["contacts"]):
        by_det.setdefault(contact["id"], []).append((index, contact))
    pin_index = {}
    for det_id in sorted(by_det):
        items = sorted(
            by_det[det_id], key=lambda it: (it[1]["side"], it[1]["point"][0], it[1]["point"][1])
        )
        if not items:
            continue
        cls = det_by_id.get(det_id, {}).get("class", "resistor")
        kind = CLASS_TO_KIND.get(cls, "R")
        pins = [
            {
                "name": f"p{order}",
                "point": [contact["point"][0] / unit, contact["point"][1] / unit],
            }
            for order, (_, contact) in enumerate(items)
        ]
        component_id = det_id if det_id[0].isalpha() else "C" + det_id
        component_id = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in component_id)
        if not component_id[0].isalpha():
            component_id = "C" + component_id
        add_component(graph, component_id, kind, pins)
        component_index = len(graph["components"]) - 1
        for order, (contact_index, _) in enumerate(items):
            pin_index[contact_index] = (component_index, order)
    segments = [
        [
            [segment[0][0] / unit, segment[0][1] / unit],
            [segment[1][0] / unit, segment[1][1] / unit],
        ]
        for segment in result["segments"]
    ]
    junctions = [
        [junction["point"][0] / unit, junction["point"][1] / unit]
        for junction in result["junctions"]
        if junction.get("verified")
    ]
    _, raw_net, conflicts = resolve_pin_nets(graph, segments, junctions, tol=0.45)
    contact_nets = {}
    for contact_index, pin in pin_index.items():
        contact_nets[contact_index] = raw_net[pin]
    return contact_nets, conflicts


def evaluate_fixture(testcase, fixture_data, *, check_junctions=True, check_connectivity=True):
    rgb = fixture_data["rgb"]
    detections = fixture_data["detections"]
    truth = fixture_data["contacts"]
    width, height = rgb.shape[1], rgb.shape[0]
    start = time.perf_counter()
    result = trace_wires(rgb, detections)
    elapsed = time.perf_counter() - start
    # JSON-safety and contract shape checks.
    testcase.assertTrue(isinstance(result, dict))
    for key in ("segments", "junctions", "contacts", "warnings"):
        testcase.assertIn(key, result)
        testcase.assertIsInstance(result[key], list)
    testcase.assertGreaterEqual(len(result["segments"]), 0)
    for segment in result["segments"]:
        testcase.assertEqual(len(segment), 2)
        for point in segment:
            testcase.assertEqual(len(point), 2)
            testcase.assertTrue(all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in point))
    for junction in result["junctions"]:
        testcase.assertIn(junction["kind"], ("dot", "tee"))
        testcase.assertIsInstance(junction["verified"], bool)
        testcase.assertEqual(len(junction["point"]), 2)
    for contact in result["contacts"]:
        testcase.assertIn(contact["side"], ("left", "right", "top", "bottom"))
        testcase.assertIsInstance(contact["id"], str)
        testcase.assertIsInstance(contact["confidence"], (int, float))
        testcase.assertGreaterEqual(contact["confidence"], 0.0)
        testcase.assertLessEqual(contact["confidence"], 1.0)
    for warning in result["warnings"]:
        testcase.assertIsInstance(warning, str)

    pairs, extras, missing = _match_contacts(result["contacts"], truth, fixture_data["scale"])
    tp = sum(1 for _, _, _, side_ok in pairs if side_ok)
    side_wrong = sum(1 for _, _, _, side_ok in pairs if not side_ok)
    fp = len(extras) + side_wrong
    fn = len(missing) + side_wrong
    precision = tp / (tp + fp) if tp + fp else (1.0 if not truth else 0.0)
    recall = tp / (tp + fn) if tp + fn else 1.0

    false_merges = 0
    false_splits = 0
    conflicts = []
    if check_connectivity:
        contact_nets, conflicts = _resolver_nets_for_result(result, detections, width, height)
        matched_nets = []
        for gt, pred, _, _ in pairs:
            pred_index = next(
                i for i, c in enumerate(result["contacts"]) if c is pred
            )
            matched_nets.append((gt["key"], gt["net"], contact_nets.get(pred_index)))
        for a, b in itertools.combinations(matched_nets, 2):
            key_a, net_a, pred_a = a
            key_b, net_b, pred_b = b
            if net_a != net_b and pred_a == pred_b:
                false_merges += 1
            if net_a == net_b and pred_a != pred_b:
                false_splits += 1

    junction_tp = junction_fp = junction_fn = 0
    if check_junctions:
        tol = 7.0 * max(0.7, fixture_data["scale"])
        used = set()
        for gt in fixture_data["junctions"]:
            best = None
            for index, pred in enumerate(result["junctions"]):
                if index in used:
                    continue
                dist = math.hypot(
                    pred["point"][0] - gt["point"][0], pred["point"][1] - gt["point"][1]
                )
                if dist <= tol and pred["kind"] == gt["kind"] and pred["verified"]:
                    if best is None or dist < best[0]:
                        best = (dist, index)
            if best is None:
                junction_fn += 1
            else:
                used.add(best[1])
                junction_tp += 1
        junction_fp = len(result["junctions"]) - len(used)

    metrics = {
        "elapsed": elapsed,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "false_merges": false_merges,
        "false_splits": false_splits,
        "conflicts": len(conflicts),
        "junction_tp": junction_tp,
        "junction_fp": junction_fp,
        "junction_fn": junction_fn,
        "predicted_contacts": len(result["contacts"]),
        "truth_contacts": len(truth),
        "warnings": result["warnings"],
    }
    return result, metrics


def _crossing_fixture(*, dot=False, tee=False, scale=1.0, labels=False, lw=3.0):
    fx = Fixture(640, 420, scale=scale, lw=lw)
    fx.add_detection(
        "RA", "resistor", (40, 185, 110, 215), contacts=[("right", "right", 0.5, "h", "right")]
    )
    fx.add_detection(
        "RB", "resistor", (530, 185, 600, 215), contacts=[("left", "left", 0.5, "h", "left")]
    )
    fx.add_detection(
        "RC", "resistor", (285, 50, 315, 110), contacts=[("bottom", "bottom", 0.5, "v", "bottom")]
    )
    if dot or tee:
        # Dot merges both wires; a T merges the branch into the trunk.
        for contact in fx.contacts:
            contact["net"] = "all"
    if not tee:
        fx.add_detection(
            "RD", "resistor", (285, 310, 315, 370), contacts=[("top", "top", 0.5, "v", "top")]
        )
        if dot:
            fx.contacts[-1]["net"] = "all"
            for contact in fx.contacts:
                contact["net"] = "all"
    fx.wire([(110, 200), (530, 200)])
    fx.wire([(300, 110), (300, 310 if not tee else 200)])
    if dot:
        fx.dot(300, 200)
    if tee:
        fx.tee(300, 200)
    if labels:
        fx.text("Vcc", 150, 150)
        fx.text("R1 10k", 60, 250)
        fx.text("Figure 2", 230, 405)
        fx.text("Vout", 470, 150)
    fx.extend_into_boxes()
    _validate_fixture(fx)
    return {
        "rgb": fx.rgb,
        "detections": fx.detections,
        "contacts": fx.contacts,
        "junctions": fx.junctions,
        "scale": fx.scale,
        "text_boxes": fx.text_boxes,
    }


def _gap_parallel_fixture(*, gap=0.0, scale=1.0, lw=3.0, labels=False):
    fx = Fixture(720, 320, scale=scale, lw=lw)
    # Two close pins on the same side of each component, joined by two
    # near-parallel horizontal wires.
    fx.add_detection(
        "PA",
        "resistor",
        (40, 70, 110, 150),
        contacts=[
            ("p1", "right", 0.25, "netA", "right"),
            ("p2", "right", 0.47, "netB", "right"),
        ],
    )
    fx.add_detection(
        "PB",
        "resistor",
        (610, 70, 680, 150),
        contacts=[
            ("p1", "left", 0.25, "netA", "left"),
            ("p2", "left", 0.47, "netB", "left"),
        ],
    )
    fx.wire([(110, 90), (610, 90)])
    fx.wire([(110, 107.6), (610, 107.6)])
    # Bottom channel with an optional scan gap.
    fx.add_detection(
        "GA", "capacitor", (40, 220, 110, 250), contacts=[("p", "right", 0.5, "g1", "right")]
    )
    fx.add_detection(
        "GB", "capacitor", (610, 220, 680, 250), contacts=[("p", "left", 0.5, "g2", "left")]
    )
    if gap <= 0:
        fx.contacts[-2]["net"] = "gap"
        fx.contacts[-1]["net"] = "gap"
        fx.wire([(110, 235), (610, 235)])
    else:
        # gap > 0 means intentional separation; caller flips nets when bridged.
        fx.wire([(110, 235), (360 - gap / 2.0, 235)])
        fx.wire([(360 + gap / 2.0, 235), (610, 235)])
    if labels:
        fx.text("R1", 120, 180)
        fx.text("C1 100n", 330, 290)
    fx.extend_into_boxes()
    _validate_fixture(fx)
    return {
        "rgb": fx.rgb,
        "detections": fx.detections,
        "contacts": fx.contacts,
        "junctions": fx.junctions,
        "scale": fx.scale,
        "text_boxes": fx.text_boxes,
    }


def _multi_side_fixture(*, scale=1.0, lw=3.0):
    fx = Fixture(760, 520, scale=scale, lw=lw)
    fx.add_detection(
        "OP1",
        "opamp",
        (280, 200, 420, 340),
        glyph="opamp",
        contacts=[
            ("in1", "left", 0.52, "n_in1", "left"),
            ("in2", "left", 0.74, "n_in2", "left"),
            ("out", "right", 0.5, "n_out", "right"),
            ("ptop", "top", 0.5, "n_top", "top"),
            ("pbot", "bottom", 0.5, "n_bot", "bottom"),
        ],
    )
    fx.add_detection(
        "R1", "resistor", (80, 175, 160, 205), contacts=[("right", "right", 0.5, "n_in1", "right")]
    )
    fx.add_detection(
        "R2", "resistor", (80, 295, 160, 325), contacts=[("right", "right", 0.5, "n_in2", "right")]
    )
    fx.add_detection(
        "R3", "resistor", (600, 255, 680, 285), contacts=[("left", "left", 0.5, "n_out", "left")]
    )
    fx.add_detection(
        "R4", "resistor", (335, 60, 365, 130), contacts=[("bottom", "bottom", 0.5, "n_top", "bottom")]
    )
    fx.add_detection(
        "G1", "ground", (335, 430, 365, 450), glyph="ground", contacts=[("top", "top", 0.5, "n_bot", "top")]
    )
    # Wire routes, including two close pins on the left side of OP1.
    fx.wire([(160, 190), (240, 190), (240, 272.8), (280, 272.8)])
    fx.wire([(160, 310), (250, 310), (250, 303.6), (280, 303.6)])
    fx.wire([(420, 270), (600, 270)])
    fx.wire([(350, 200), (350, 130)])
    fx.wire([(350, 340), (350, 430)])
    fx.extend_into_boxes()
    _validate_fixture(fx)
    return {
        "rgb": fx.rgb,
        "detections": fx.detections,
        "contacts": fx.contacts,
        "junctions": fx.junctions,
        "scale": fx.scale,
        "text_boxes": fx.text_boxes,
    }


def _hidden_wire_fixture(*, scale=1.0, lw=3.0):
    fx = Fixture(640, 300, scale=scale, lw=lw)
    fx.add_detection(
        "L1", "resistor", (40, 130, 120, 170), contacts=[("right", "right", 0.5, "left", "right")]
    )
    fx.add_detection(
        "M1",
        "capacitor",
        (260, 110, 380, 190),
        glyph="capacitor",
        contacts=[
            ("left", "left", 0.5, "left", "left"),
            ("right", "right", 0.5, "right", "right"),
        ],
    )
    fx.add_detection(
        "R1", "resistor", (520, 130, 600, 170), contacts=[("left", "left", 0.5, "right", "left")]
    )
    fx.wire([(120, 150), (260, 150)])
    fx.wire([(380, 150), (520, 150)])
    fx.extend_into_boxes()
    _validate_fixture(fx)
    return {
        "rgb": fx.rgb,
        "detections": fx.detections,
        "contacts": fx.contacts,
        "junctions": fx.junctions,
        "scale": fx.scale,
        "text_boxes": fx.text_boxes,
    }


def _rotated_passive_fixture(*, angle_deg=35.0, scale=1.0, lw=3.0, labels=False):
    fx = Fixture(760, 560, scale=scale, lw=lw)
    theta = math.radians(angle_deg)
    u = np.array([math.cos(theta), math.sin(theta)])
    p = np.array([-u[1], u[0]])

    def ray_box_exit(origin, direction, box):
        x1, y1, x2, y2 = box
        best = None
        if abs(direction[0]) > 1e-9:
            for side, xx in (("left", x1), ("right", x2)):
                t = (xx - origin[0]) / direction[0]
                if t >= -1e-9:
                    yy = origin[1] + t * direction[1]
                    if y1 - 1e-6 <= yy <= y2 + 1e-6:
                        if best is None or t < best[0]:
                            best = (t, side, np.array([xx, yy]))
        if abs(direction[1]) > 1e-9:
            for side, yy in (("top", y1), ("bottom", y2)):
                t = (yy - origin[1]) / direction[1]
                if t >= -1e-9:
                    xx = origin[0] + t * direction[0]
                    if x1 - 1e-6 <= xx <= x2 + 1e-6:
                        if best is None or t < best[0]:
                            best = (t, side, np.array([xx, yy]))
        return best

    center = np.array([330.0, 270.0])
    half_len, half_w = 58.0, 18.0
    corners = [
        center + u * sx * half_len + p * sy * half_w
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))
    ]
    rot_box = (
        min(c[0] for c in corners),
        min(c[1] for c in corners),
        max(c[0] for c in corners),
        max(c[1] for c in corners),
    )

    def add_det(det_id, cls, box):
        pb = [round(v * scale, 4) for v in box]
        fx.detections.append(
            {
                "id": det_id,
                "class": cls,
                "box": [
                    pb[0] / fx.width,
                    pb[1] / fx.height,
                    pb[2] / fx.width,
                    pb[3] / fx.height,
                ],
                "score": 0.9,
            }
        )

    def add_contact(det_id, cls, point, side, net, outward, pin):
        fx.contacts.append(
            {
                "key": f"{det_id}:{pin}",
                "id": det_id,
                "class": cls,
                "pin": pin,
                "point": [float(point[0] * scale), float(point[1] * scale)],
                "side": side,
                "net": net,
                "outward": (float(outward[0]), float(outward[1])),
            }
        )

    add_det("ROT", "resistor", rot_box)
    hit_left = ray_box_exit(center, -u, rot_box)
    hit_right = ray_box_exit(center, u, rot_box)
    p_left, side_left = hit_left[2], hit_left[1]
    p_right, side_right = hit_right[2], hit_right[1]
    add_contact("ROT", "resistor", p_left, side_left, "netA", -u, "a")
    add_contact("ROT", "resistor", p_right, side_right, "netB", u, "b")

    # Draw the rotated resistor glyph inside its box.
    zig = []
    for i in range(9):
        t = -44.0 + 88.0 * i / 8.0
        amp = 0.0 if i in (0, 8) else (12.0 if i % 2 else -12.0)
        zig.append(center + u * t + p * amp)
    fx.wire([tuple(v) for v in zig], width=max(1.0, lw - 1.0))
    fx.wire([tuple(center - u * half_len), tuple(center - u * 44.0)])
    fx.wire([tuple(center + u * 44.0), tuple(center + u * half_len)])

    box_a_half = 32.0
    center_a = p_left - u * 98.0
    box_a = (
        center_a[0] - box_a_half,
        center_a[1] - box_a_half,
        center_a[0] + box_a_half,
        center_a[1] + box_a_half,
    )
    add_det("RA", "resistor", box_a)
    hit_a = ray_box_exit(center_a, u, box_a)
    q_a, side_a = hit_a[2], hit_a[1]
    add_contact("RA", "resistor", q_a, side_a, "netA", u, "b")
    # Draw a short resistor-looking glyph inside RA.
    fx.wire(
        [
            (center_a[0] - 18, center_a[1]),
            (center_a[0] + 18, center_a[1]),
        ],
        width=max(1.0, lw - 1.0),
    )
    # Wire from inside box A through its side to the rotated component.
    fx.wire([tuple(center_a), tuple(p_left)])

    center_b = p_right + u * 98.0
    box_b = (
        center_b[0] - box_a_half,
        center_b[1] - box_a_half,
        center_b[0] + box_a_half,
        center_b[1] + box_a_half,
    )
    add_det("RB", "resistor", box_b)
    hit_b = ray_box_exit(center_b, -u, box_b)
    q_b, side_b = hit_b[2], hit_b[1]
    add_contact("RB", "resistor", q_b, side_b, "netB", -u, "a")
    fx.wire(
        [
            (center_b[0] - 18, center_b[1]),
            (center_b[0] + 18, center_b[1]),
        ],
        width=max(1.0, lw - 1.0),
    )
    fx.wire([tuple(p_right), tuple(center_b)])
    if labels:
        fx.text("R1", rot_box[0] + 10, rot_box[3] + 24)
        fx.text("RA", box_a[0], box_a[3] + 24)
    fx.extend_into_boxes()
    _validate_fixture(fx)
    return {
        "rgb": fx.rgb,
        "detections": fx.detections,
        "contacts": fx.contacts,
        "junctions": fx.junctions,
        "scale": fx.scale,
        "text_boxes": fx.text_boxes,
    }


def _compose_fixtures(parts, *, cols=2, gap=24):
    """Paste independent procedural panels onto one larger dense sheet."""
    labelled = [f"{chr(65 + i)}" for i in range(len(parts))]
    positions = []
    rows = (len(parts) + cols - 1) // cols
    col_widths = [0] * cols
    row_heights = [0] * rows
    for idx, part in enumerate(parts):
        h, w = part["rgb"].shape[:2]
        c = idx % cols
        r = idx // cols
        col_widths[c] = max(col_widths[c], w)
        row_heights[r] = max(row_heights[r], h)
    total_w = sum(col_widths) + gap * (cols + 1)
    total_h = sum(row_heights) + gap * (rows + 1)
    canvas = np.full((total_h, total_w, 3), PAPER, dtype=np.uint8)
    x_offsets = [gap]
    for w in col_widths[:-1]:
        x_offsets.append(x_offsets[-1] + w + gap)
    y_offsets = [gap]
    for h in row_heights[:-1]:
        y_offsets.append(y_offsets[-1] + h + gap)
    for idx, part in enumerate(parts):
        c = idx % cols
        r = idx // cols
        ox = x_offsets[c]
        oy = y_offsets[r]
        positions.append((ox, oy))
    detections = []
    contacts = []
    junctions = []
    for idx, part in enumerate(parts):
        ox, oy = positions[idx]
        h, w = part["rgb"].shape[:2]
        canvas[oy : oy + h, ox : ox + w] = part["rgb"]
        prefix = labelled[idx]
        id_map = {}
        for det in part["detections"]:
            old_id = det["id"]
            new_id = f"{prefix}_{old_id}"
            id_map[old_id] = new_id
            x1, y1, x2, y2 = det["box"]
            px1, py1, px2, py2 = x1 * w + ox, y1 * h + oy, x2 * w + ox, y2 * h + oy
            detections.append(
                {
                    **det,
                    "id": new_id,
                    "box": [
                        px1 / total_w,
                        py1 / total_h,
                        px2 / total_w,
                        py2 / total_h,
                    ],
                }
            )
        for contact in part["contacts"]:
            contacts.append(
                {
                    **contact,
                    "key": f"{prefix}_{contact['key']}",
                    "id": id_map[contact["id"]],
                    "net": f"{prefix}_{contact['net']}",
                    "point": [contact["point"][0] + ox, contact["point"][1] + oy],
                }
            )
        for junction in part["junctions"]:
            junctions.append(
                {
                    **junction,
                    "point": [junction["point"][0] + ox, junction["point"][1] + oy],
                }
            )
    return {
        "rgb": canvas,
        "detections": detections,
        "contacts": contacts,
        "junctions": junctions,
        "scale": max(part["scale"] for part in parts),
        "text_boxes": [],
    }


def _dense_fixture(*, noise=0.0, seed=31):
    gap_panel = _gap_parallel_fixture(gap=2.5, labels=True)
    for contact in gap_panel["contacts"]:
        if contact["id"].startswith("G"):
            contact["net"] = "gap"
    parts = [
        _crossing_fixture(dot=False, labels=True),
        _multi_side_fixture(),
        gap_panel,
        _crossing_fixture(dot=True, labels=True),
        _rotated_passive_fixture(angle_deg=35.0, labels=True),
    ]
    data = _compose_fixtures(parts, cols=2, gap=26)
    if noise > 0:
        data["rgb"] = _apply_noise_blur(data["rgb"], noise=noise, blur=0.5, seed=seed)
    return data


class RasterWireCoreTests(SimpleTestCase):
    def test_crossing_without_dot_stays_unconnected(self):
        result, metrics = evaluate_fixture(self, _crossing_fixture(dot=False))
        self.assertGreaterEqual(metrics["precision"], 0.95, metrics)
        self.assertGreaterEqual(metrics["recall"], 0.95, metrics)
        self.assertEqual(metrics["false_merges"], 0, metrics)
        self.assertEqual(metrics["false_splits"], 0, metrics)
        self.assertEqual(metrics["junction_fp"], 0, metrics)
        self.assertEqual(result["junctions"], [])
        self.assertEqual(metrics["conflicts"], 0)

    def test_crossing_with_dot_is_verified_and_connects(self):
        result, metrics = evaluate_fixture(self, _crossing_fixture(dot=True))
        self.assertGreaterEqual(metrics["precision"], 0.95, metrics)
        self.assertGreaterEqual(metrics["recall"], 0.95, metrics)
        self.assertEqual(metrics["false_merges"], 0, metrics)
        self.assertEqual(metrics["false_splits"], 0, metrics)
        self.assertEqual(metrics["junction_tp"], 1, metrics)
        self.assertEqual(metrics["junction_fp"], 0, metrics)
        self.assertEqual(metrics["conflicts"], 0)
        self.assertTrue(any(j["kind"] == "dot" and j["verified"] for j in result["junctions"]))

    def test_tee_without_dot_is_verified_and_connects(self):
        result, metrics = evaluate_fixture(self, _crossing_fixture(tee=True))
        self.assertGreaterEqual(metrics["precision"], 0.95, metrics)
        self.assertGreaterEqual(metrics["recall"], 0.95, metrics)
        self.assertEqual(metrics["false_merges"], 0, metrics)
        self.assertEqual(metrics["false_splits"], 0, metrics)
        self.assertEqual(metrics["junction_tp"], 1, metrics)
        self.assertEqual(metrics["junction_fp"], 0, metrics)
        self.assertTrue(any(j["kind"] == "tee" and j["verified"] for j in result["junctions"]))

    def test_lettering_does_not_create_contacts_or_merges(self):
        data = _crossing_fixture(dot=False, labels=True)
        result, metrics = evaluate_fixture(self, data)
        self.assertGreaterEqual(metrics["precision"], 0.95, metrics)
        self.assertGreaterEqual(metrics["recall"], 0.95, metrics)
        self.assertEqual(metrics["false_merges"], 0, metrics)
        self.assertFalse(any("Vcc" in w or "Figure" in w for w in result["warnings"]))
        for a, b in result["segments"]:
            mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
            for x1, y1, x2, y2 in data["text_boxes"]:
                self.assertFalse(
                    x1 - 2 <= mid[0] <= x2 + 2 and y1 - 2 <= mid[1] <= y2 + 2,
                    (a, b, (x1, y1, x2, y2)),
                )

    def test_angled_crossings_and_verified_dots(self):
        def scene(angle, dot):
            rgb = np.full((400, 500, 3), PAPER, dtype=np.uint8)
            cv2.line(rgb, (70, 200), (430, 200), INK, 3, cv2.LINE_AA)
            theta = math.radians(angle)
            ux, uy = math.cos(theta), math.sin(theta)
            p1 = (int(round(250 - ux * 180)), int(round(200 - uy * 180)))
            p2 = (int(round(250 + ux * 180)), int(round(200 + uy * 180)))
            cv2.line(rgb, p1, p2, INK, 3, cv2.LINE_AA)
            if dot:
                cv2.circle(rgb, (250, 200), 7, INK, -1, cv2.LINE_AA)
            result = trace_wires(rgb, [])
            probes = {
                "HL": (150, 200),
                "HR": (350, 200),
                "A1": (int(round(250 - ux * 100)), int(round(200 - uy * 100))),
                "A2": (int(round(250 + ux * 100)), int(round(200 + uy * 100))),
            }
            unit = 2.0
            graph = new_graph(1, 500 / unit, 400 / unit, [0, 0, 500 / unit, 400 / unit])
            for name, point in probes.items():
                add_component(
                    graph, name, "R", [{"name": "p", "point": [point[0] / unit, point[1] / unit]}]
                )
            segments = [
                [[p[0] / unit, p[1] / unit] for p in seg] for seg in result["segments"]
            ]
            junctions = [
                [j["point"][0] / unit, j["point"][1] / unit]
                for j in result["junctions"]
                if j["verified"]
            ]
            _, raw_net, conflicts = resolve_pin_nets(graph, segments, junctions, tol=0.45)
            self.assertEqual(conflicts, [])
            return result, {name: raw_net[(i, 0)] for i, name in enumerate(probes)}

        for angle in (90.0, 60.0, 35.0, 20.0):
            result, nets = scene(angle, dot=False)
            self.assertEqual(result["junctions"], [], angle)
            self.assertEqual(nets["HL"], nets["HR"], angle)
            self.assertEqual(nets["A1"], nets["A2"], angle)
            self.assertNotEqual(nets["HL"], nets["A1"], angle)
            result, nets = scene(angle, dot=True)
            self.assertEqual(len(result["junctions"]), 1, (angle, result["junctions"]))
            self.assertEqual(result["junctions"][0]["kind"], "dot")
            self.assertTrue(result["junctions"][0]["verified"])
            self.assertEqual(len(set(nets.values())), 1, angle)

    def test_tee_with_dot_is_verified_dot(self):
        fx = Fixture(520, 360)
        fx.add_detection(
            "RA", "resistor", (40, 170, 100, 200), contacts=[("right", "right", 0.5, "all", "right")]
        )
        fx.add_detection(
            "RB", "resistor", (420, 170, 480, 200), contacts=[("left", "left", 0.5, "all", "left")]
        )
        fx.add_detection(
            "RC", "resistor", (250, 50, 280, 110), contacts=[("bottom", "bottom", 0.5, "all", "bottom")]
        )
        fx.wire([(100, 185), (420, 185)])
        fx.wire([(265, 110), (265, 185)])
        fx.dot(265, 185)
        fx.extend_into_boxes()
        data = {
            "rgb": fx.rgb,
            "detections": fx.detections,
            "contacts": fx.contacts,
            "junctions": fx.junctions,
            "scale": fx.scale,
            "text_boxes": fx.text_boxes,
        }
        result, metrics = evaluate_fixture(self, data)
        self.assertGreaterEqual(metrics["precision"], 0.95, metrics)
        self.assertGreaterEqual(metrics["recall"], 0.95, metrics)
        self.assertEqual(metrics["junction_tp"], 1, metrics)
        self.assertEqual(metrics["junction_fp"], 0, metrics)
        self.assertEqual(metrics["false_merges"], 0, metrics)
        self.assertEqual(metrics["false_splits"], 0, metrics)
        self.assertTrue(any(j["kind"] == "dot" and j["verified"] for j in result["junctions"]))

    def test_near_parallel_wires_and_close_pins_stay_distinct(self):
        data = _gap_parallel_fixture(gap=0.0)
        result, metrics = evaluate_fixture(self, data)
        self.assertGreaterEqual(metrics["precision"], 0.95, metrics)
        self.assertGreaterEqual(metrics["recall"], 0.95, metrics)
        self.assertEqual(metrics["false_merges"], 0, metrics)
        self.assertEqual(metrics["false_splits"], 0, metrics)
        pa_contacts = [c for c in result["contacts"] if c["id"] == "PA"]
        self.assertEqual(len(pa_contacts), 2, result["contacts"])
        self.assertEqual(len({c["side"] for c in pa_contacts}), 1)
        self.assertGreater(abs(pa_contacts[0]["point"][1] - pa_contacts[1]["point"][1]), 8.0)

    def test_tiny_scan_gap_bridges_but_wide_gap_does_not(self):
        small = _gap_parallel_fixture(gap=2.5)
        for contact in small["contacts"]:
            if contact["id"].startswith("G"):
                contact["net"] = "gap"
        _, small_metrics = evaluate_fixture(self, small)
        self.assertGreaterEqual(small_metrics["precision"], 0.95, small_metrics)
        self.assertGreaterEqual(small_metrics["recall"], 0.95, small_metrics)
        self.assertEqual(small_metrics["false_merges"], 0, small_metrics)
        self.assertEqual(small_metrics["false_splits"], 0, small_metrics)

        wide = _gap_parallel_fixture(gap=18.0)
        _, wide_metrics = evaluate_fixture(self, wide)
        self.assertGreaterEqual(wide_metrics["precision"], 0.95, wide_metrics)
        self.assertGreaterEqual(wide_metrics["recall"], 0.95, wide_metrics)
        self.assertEqual(wide_metrics["false_merges"], 0, wide_metrics)

    def test_hidden_wire_across_component_box_is_not_bridged(self):
        result, metrics = evaluate_fixture(self, _hidden_wire_fixture())
        self.assertGreaterEqual(metrics["precision"], 0.95, metrics)
        self.assertGreaterEqual(metrics["recall"], 0.95, metrics)
        self.assertEqual(metrics["false_merges"], 0, metrics)
        self.assertEqual(metrics["false_splits"], 0, metrics)
        # No predicted segment may cross the masked component interior.
        for a, b in result["segments"]:
            mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
            self.assertFalse(260 < mid[0] < 380 and 110 < mid[1] < 190, (a, b))

    def test_symbols_with_three_or_more_sides_and_close_pins(self):
        data = _multi_side_fixture()
        result, metrics = evaluate_fixture(self, data)
        self.assertGreaterEqual(metrics["precision"], 0.95, metrics)
        self.assertGreaterEqual(metrics["recall"], 0.95, metrics)
        self.assertEqual(metrics["false_merges"], 0, metrics)
        self.assertEqual(metrics["false_splits"], 0, metrics)
        op_contacts = [c for c in result["contacts"] if c["id"] == "OP1"]
        self.assertEqual({c["side"] for c in op_contacts}, {"left", "right", "top", "bottom"})
        left_contacts = [c for c in op_contacts if c["side"] == "left"]
        self.assertEqual(len(left_contacts), 2, left_contacts)
        self.assertAlmostEqual(
            abs(left_contacts[0]["point"][1] - left_contacts[1]["point"][1]),
            (0.74 - 0.52) * 140.0,
            delta=2.0,
        )

    def test_rotated_passive_diagonal_contacts(self):
        for angle in (35.0, 70.0, -40.0):
            data = _rotated_passive_fixture(angle_deg=angle, labels=True)
            result, metrics = evaluate_fixture(self, data)
            self.assertGreaterEqual(metrics["precision"], 0.9, (angle, metrics))
            self.assertGreaterEqual(metrics["recall"], 0.9, (angle, metrics))
            self.assertEqual(metrics["false_merges"], 0, (angle, metrics))
            self.assertEqual(metrics["false_splits"], 0, (angle, metrics))
            rot_contacts = [c for c in result["contacts"] if c["id"] == "ROT"]
            self.assertEqual(len(rot_contacts), 2, (angle, result["contacts"]))
            # Diagonal wiring must be represented by non-axis-aligned segments.
            non_axis = [
                s
                for s in result["segments"]
                if abs(s[0][0] - s[1][0]) > 4.0 and abs(s[0][1] - s[1][1]) > 4.0
            ]
            self.assertTrue(non_axis, (angle, result["segments"]))
        # Combined lower resolution + fixed-seed noise/blur on a rotated part.
        noisy = _rotated_passive_fixture(angle_deg=35.0, scale=0.85, labels=True)
        noisy["rgb"] = _apply_noise_blur(noisy["rgb"], noise=10.0, blur=0.7, seed=5)
        _, metrics = evaluate_fixture(self, noisy)
        self.assertGreaterEqual(metrics["precision"], 0.9, metrics)
        self.assertGreaterEqual(metrics["recall"], 0.9, metrics)
        self.assertEqual(metrics["false_merges"], 0, metrics)
        self.assertEqual(metrics["false_splits"], 0, metrics)

    def test_lightly_skewed_scan(self):
        for angle, shear in ((1.6, 0.0), (0.0, 0.025), (-1.2, -0.015)):
            base = _crossing_fixture(dot=True)
            skewed = _transform_fixture(base, angle=angle, shear=shear)
            _, metrics = evaluate_fixture(self, skewed)
            self.assertGreaterEqual(metrics["precision"], 0.9, (angle, shear, metrics))
            self.assertGreaterEqual(metrics["recall"], 0.9, (angle, shear, metrics))
            self.assertEqual(metrics["false_merges"], 0, (angle, shear, metrics))
            self.assertEqual(metrics["false_splits"], 0, (angle, shear, metrics))
            self.assertEqual(metrics["junction_tp"], 1, (angle, shear, metrics))
            self.assertEqual(metrics["junction_fp"], 0, (angle, shear, metrics))

    def test_multiple_resolutions(self):
        for scale in (0.7, 1.0, 1.45):
            data = _multi_side_fixture(scale=scale)
            _, metrics = evaluate_fixture(self, data)
            self.assertGreaterEqual(metrics["precision"], 0.9, (scale, metrics))
            self.assertGreaterEqual(metrics["recall"], 0.9, (scale, metrics))
            self.assertEqual(metrics["false_merges"], 0, (scale, metrics))
            self.assertEqual(metrics["false_splits"], 0, (scale, metrics))
            self.assertLess(metrics["elapsed"], 4.0, (scale, metrics))

    def test_noisy_blurred_and_gradient_scan(self):
        perturbations = (
            {"noise": 10.0, "blur": 0.7, "gradient": 14.0, "seed": 11},
            {"noise": 16.0, "blur": 1.0, "gradient": 22.0, "seed": 23},
        )
        for settings in perturbations:
            data = _multi_side_fixture()
            data["rgb"] = _apply_noise_blur(data["rgb"], **settings)
            _, metrics = evaluate_fixture(self, data)
            self.assertGreaterEqual(metrics["precision"], 0.9, (settings, metrics))
            self.assertGreaterEqual(metrics["recall"], 0.9, (settings, metrics))
            self.assertEqual(metrics["false_merges"], 0, (settings, metrics))
            self.assertEqual(metrics["false_splits"], 0, (settings, metrics))

    def test_dense_mixed_circuit_sheet(self):
        data = _dense_fixture()
        _, metrics = evaluate_fixture(self, data)
        self.assertGreaterEqual(metrics["precision"], 0.93, metrics)
        self.assertGreaterEqual(metrics["recall"], 0.93, metrics)
        self.assertEqual(metrics["false_merges"], 0, metrics)
        self.assertEqual(metrics["false_splits"], 0, metrics)
        self.assertEqual(metrics["junction_fn"], 0, metrics)
        self.assertEqual(metrics["junction_fp"], 0, metrics)
        self.assertLess(metrics["elapsed"], 6.0, metrics)

        noisy = _dense_fixture(noise=7.0, seed=47)
        _, noisy_metrics = evaluate_fixture(self, noisy)
        self.assertGreaterEqual(noisy_metrics["precision"], 0.9, noisy_metrics)
        self.assertGreaterEqual(noisy_metrics["recall"], 0.9, noisy_metrics)
        self.assertEqual(noisy_metrics["false_merges"], 0, noisy_metrics)
        self.assertEqual(noisy_metrics["false_splits"], 0, noisy_metrics)

    def test_blank_and_invalid_inputs_are_safe(self):
        blank = np.full((160, 220, 3), 250, dtype=np.uint8)
        result = trace_wires(blank, [])
        self.assertEqual(result["segments"], [])
        self.assertEqual(result["contacts"], [])
        self.assertEqual(result["junctions"], [])
        self.assertIsInstance(result["warnings"], list)
        self.assertTrue(result["warnings"])

        malformed = trace_wires(
            blank,
            [
                {"id": "R1", "class": "resistor", "box": [0.8, 0.8, 0.2, 0.2], "score": 0.9},
                {"id": "R2", "class": "resistor", "box": [float("nan"), 0, 1, 1], "score": 0.9},
                {"id": "", "class": "resistor", "box": [0.1, 0.1, 0.2, 0.2], "score": 0.9},
            ],
        )
        self.assertEqual(malformed["contacts"], [])
        self.assertGreaterEqual(len(malformed["warnings"]), 3)

        # Degenerate / invalid boxes are ignored with warnings, not crashes.
        noisy_blank = np.full((160, 220, 3), 250, dtype=np.uint8)
        result = trace_wires(
            noisy_blank,
            [
                {"id": "X1", "class": "resistor", "box": [0.5, 0.5, 0.5, 0.7], "score": 0.9},
                {"id": "X2", "class": "resistor", "box": [0.1, 0.1, 0.1 + 1e-9, 0.3], "score": 0.9},
            ],
        )
        self.assertEqual(result["contacts"], [])
        self.assertTrue(result["warnings"])
        bad = trace_wires(np.zeros((2, 2, 3), dtype=np.uint8), [])
        self.assertIsInstance(bad["warnings"], list)
        with self.assertRaises(ValueError):
            trace_wires([[0]], [])
        with self.assertRaises(ValueError):
            trace_wires(np.zeros((10, 10), dtype=np.uint8), [])
        with self.assertRaises(ValueError):
            trace_wires(np.zeros((10, 10, 3), dtype=np.float32), [])

    def test_no_detections_still_traces_crossing_without_merge(self):
        rgb = np.full((320, 440, 3), PAPER, dtype=np.uint8)
        cv2.line(rgb, (50, 160), (390, 160), INK, 3, cv2.LINE_AA)
        cv2.line(rgb, (220, 40), (220, 280), INK, 3, cv2.LINE_AA)
        result = trace_wires(rgb, [])
        self.assertGreaterEqual(len(result["segments"]), 2)
        self.assertEqual(result["junctions"], [])
        graph = new_graph(1, 440, 320, [0, 0, 440, 320])
        probes = {
            "P1": (50, 160),
            "P2": (390, 160),
            "P3": (220, 40),
            "P4": (220, 280),
        }
        for name, point in probes.items():
            add_component(graph, name, "R", [{"name": "p", "point": list(point)}])
        segments = [[a, b] for a, b in result["segments"]]
        _, raw_net, conflicts = resolve_pin_nets(graph, segments, [], tol=0.45)
        self.assertEqual(conflicts, [])
        nets = {name: raw_net[(index, 0)] for index, name in enumerate(probes)}
        self.assertEqual(nets["P1"], nets["P2"])
        self.assertEqual(nets["P3"], nets["P4"])
        self.assertNotEqual(nets["P1"], nets["P3"])

    def test_ambiguous_corner_contact_emits_warning(self):
        fx = Fixture(400, 400)
        fx.add_detection(
            "QB",
            "resistor",
            (80, 92, 140, 152),
            contacts=[("right", "right", 0.833333, "n", (1.0, 1.0))],
        )
        fx.add_detection(
            "QA",
            "resistor",
            (200, 200, 280, 280),
            contacts=[("left", "left", 0.025, "n", (-1.0, -1.0))],
        )
        qb = fx.contacts[0]["point"]
        qa = fx.contacts[1]["point"]
        fx.wire([(qb[0], qb[1]), (qa[0], qa[1])])
        fx.extend_into_boxes()
        result = trace_wires(
            fx.rgb,
            fx.detections,
        )
        self.assertTrue(
            any("Ambiguous contact near corner" in warning for warning in result["warnings"]),
            result["warnings"],
        )
        qa_contacts = [c for c in result["contacts"] if c["id"] == "QA"]
        self.assertEqual(len(qa_contacts), 1)
        self.assertIn(qa_contacts[0]["side"], ("left", "top"))

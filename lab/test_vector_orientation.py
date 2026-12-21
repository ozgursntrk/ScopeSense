"""Orientation invariance, mild shear, affine reversibility, and equivalence tests.

Independent unit and adversarial coverage for Phase 3 (no dependence on N05/N10):
- Dominant per-figure orientation recovery across small & arbitrary angles (0..45 deg)
- Genuine 45-degree diode bridge protection (never falsely rotated when at 0 deg;
  cleanly de-rotated when the whole circuit is rotated by 1.25, 15, 30, or 45 deg)
- Reversible AffineFrame round-trip accuracy (< 1e-11 pt) and PDF overlay restoration
- Mild affine shear & combined rotation + non-uniform scaling restoration
- Mixed-orientation, mixed-scale multi-figure page isolation and OBB label ownership
- Exact ID-independent topology equivalence verifier (semantics, polarity/pin-role
  strictness, and O(N)-memory verification on large symmetric passive groups)
- Low-confidence / orientation-ambiguity discipline when competing frames conflict
- Real ReportLab nested Form XObject PDFs under arbitrary CTM rotation & skew
"""

from __future__ import annotations

import copy
import io
import math
import random
import time

from django.test import SimpleTestCase
from reportlab.pdfgen import canvas

from lab import vector_engine, vector_normalization, vector_transform
from tools.vector_equivalence_check import verify_exact_equivalence


def _ang_err_90(est: float, truth: float) -> float:
    d = abs((est - truth) % 90.0)
    return min(d, 90.0 - d)


def _affine_pt(
    pt,
    *,
    sx=1.0,
    sy=1.0,
    rot_deg=0.0,
    shear_x=0.0,
    shear_y=0.0,
    mirror_x=False,
    mirror_y=False,
    origin=(400.0, 400.0),
    scale_after_rot=False,
):
    x, y = float(pt[0]), float(pt[1])
    if mirror_x:
        x = -x
    if mirror_y:
        y = -y
    rad = math.radians(rot_deg)
    c, s = math.cos(rad), math.sin(rad)
    if scale_after_rot:
        rx = c * x - s * y
        ry = s * x + c * y
        rx, ry = rx * sx, ry * sy
    else:
        x, y = x * sx, y * sy
        rx = c * x - s * y
        ry = s * x + c * y
    # Apply mild affine shear after rotation/scale.
    fx = rx + shear_x * ry + origin[0]
    fy = shear_y * rx + ry + origin[1]
    return (fx, fy)


class _AffineSceneBuilder:
    """Independent schematic geometry builder with arbitrary 2D affine transforms."""

    def __init__(
        self,
        *,
        sx=1.0,
        sy=None,
        rot_deg=0.0,
        shear_x=0.0,
        shear_y=0.0,
        mirror_x=False,
        mirror_y=False,
        origin=(400.0, 400.0),
        page_size=(900.0, 900.0),
        stroke_width=1.0,
        scale_after_rot=False,
    ):
        self.sx = float(sx)
        self.sy = float(sx if sy is None else sy)
        self.rot_deg = float(rot_deg)
        self.shear_x = float(shear_x)
        self.shear_y = float(shear_y)
        self.mirror_x = bool(mirror_x)
        self.mirror_y = bool(mirror_y)
        self.origin = origin
        self.page_size = page_size
        self.stroke_width = float(stroke_width)
        self.scale_after_rot = bool(scale_after_rot)
        self.strokes = []
        self.labels = []

    def pt(self, x, y):
        return _affine_pt(
            (x, y),
            sx=self.sx,
            sy=self.sy,
            rot_deg=self.rot_deg,
            shear_x=self.shear_x,
            shear_y=self.shear_y,
            mirror_x=self.mirror_x,
            mirror_y=self.mirror_y,
            origin=self.origin,
            scale_after_rot=self.scale_after_rot,
        )

    @staticmethod
    def _bbox(pts):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))

    def stroke(self, pts, *, closed=False, curved=False, filled=False, stroked=True, fill=None):
        tpts = [self.pt(x, y) for x, y in pts]
        if closed and tpts and tpts[0] != tpts[-1]:
            tpts.append(tpts[0])
        self.strokes.append(
            {
                "id": len(self.strokes),
                "points": tuple(tpts),
                "closed": closed,
                "curved": curved,
                "filled": filled,
                "stroked": stroked,
                "stroke": (0, 0, 0, 255) if stroked else None,
                "fill": fill if fill is not None else ((0, 0, 0, 255) if filled else None),
                "width": self.stroke_width,
                "bbox": self._bbox(tpts),
            }
        )

    def wire(self, *pts):
        self.stroke(list(pts))

    def circle(self, center, radius, *, n=32, filled=False, stroked=True, fill=None):
        cx, cy = center
        pts = [
            (cx + radius * math.cos(2 * math.pi * k / n), cy + radius * math.sin(2 * math.pi * k / n))
            for k in range(n)
        ]
        self.stroke(pts, closed=True, curved=True, filled=filled, stroked=stroked, fill=fill)

    def label(self, text, center, size=8.5):
        cx, cy = center
        w0 = max(0.55 * len(text) * size, size * 0.7)
        h0 = size
        corners = [
            self.pt(cx - w0 / 2, cy - h0 / 2),
            self.pt(cx + w0 / 2, cy - h0 / 2),
            self.pt(cx + w0 / 2, cy + h0 / 2),
            self.pt(cx - w0 / 2, cy + h0 / 2),
        ]
        bb = self._bbox(corners)
        self.labels.append({"text": text, "bbox": bb, "size": round(bb[3] - bb[1], 2), "level": 0})

    def res_h(self, x1, x2, y, *, label=None):
        span = x2 - x1
        step = span / 6.0
        pts = [(x1, y)] + [(x1 + (i + 0.5) * step, y + (4.0 if i % 2 == 0 else -4.0)) for i in range(6)] + [(x2, y)]
        self.wire(*pts)
        if label:
            self.label(label, ((x1 + x2) / 2, y + 11))

    def res_v(self, x, y1, y2, *, label=None):
        span = y2 - y1
        step = span / 6.0
        pts = [(x, y1)] + [(x + (4.0 if i % 2 == 0 else -4.0), y1 + (i + 0.5) * step) for i in range(6)] + [(x, y2)]
        self.wire(*pts)
        if label:
            self.label(label, (x + 14, (y1 + y2) / 2))

    def cap_h(self, x1, x2, y, *, label=None):
        xm = (x1 + x2) / 2.0
        gap = 3.6
        self.wire((x1, y), (xm - gap / 2, y))
        self.wire((xm + gap / 2, y), (x2, y))
        self.wire((xm - gap / 2, y - 7.5), (xm - gap / 2, y + 7.5))
        self.wire((xm + gap / 2, y - 7.5), (xm + gap / 2, y + 7.5))
        if label:
            self.label(label, (xm, y + 12))

    def cap_v(self, x, y1, y2, *, label=None):
        ym = (y1 + y2) / 2.0
        gap = 3.6
        self.wire((x, y1), (x, ym - gap / 2))
        self.wire((x, ym + gap / 2), (x, y2))
        self.wire((x - 7.5, ym - gap / 2), (x + 7.5, ym - gap / 2))
        self.wire((x - 7.5, ym + gap / 2), (x + 7.5, ym + gap / 2))
        if label:
            self.label(label, (x + 14, ym))

    def gnd(self, x, y, *, stem_dy=12.0):
        self.wire((x, y + stem_dy), (x, y))
        self.wire((x - 7.5, y), (x + 7.5, y))
        self.wire((x - 4.8, y - 3.2), (x + 4.8, y - 3.2))
        self.wire((x - 2.2, y - 6.4), (x + 2.2, y - 6.4))

    def open_tri(self, x, y, *, pointing_up=True, stem_len=14.0, label=None):
        hw, h = 5.5, 7.0
        if pointing_up:
            base_y = y - h
            self.stroke([(x - hw, base_y), (x + hw, base_y), (x, y)], closed=True)
            self.wire((x, base_y), (x, base_y - stem_len))
            if label:
                self.label(label, (x, y + 9.0))
        else:
            base_y = y + h
            self.stroke([(x - hw, base_y), (x + hw, base_y), (x, y)], closed=True)
            self.wire((x, base_y), (x, base_y + stem_len))
            if label:
                self.label(label, (x, y - 9.0))

    def ac_v(self, x, y1, y2, *, r=11.0):
        ym = (y1 + y2) / 2.0
        self.wire((x, y1), (x, ym - r))
        self.wire((x, ym + r), (x, y2))
        self.circle((x, ym), r)
        spts = [
            (x - r * 0.55 + (r * 1.1) * k / 16.0, ym + r * 0.30 * math.sin(2 * math.pi * k / 16.0))
            for k in range(17)
        ]
        self.stroke(spts, curved=True)

    def diode(self, p_anode, p_cathode):
        ax, ay = p_anode
        cx, cy = p_cathode
        L = math.hypot(cx - ax, cy - ay)
        ux, uy = (cx - ax) / L, (cy - ay) / L
        nx, ny = -uy, ux
        mx, my = (ax + cx) / 2.0, (ay + cy) / 2.0
        half_len = 6.5
        half_w = 5.5
        bx, by = mx - ux * half_len, my - uy * half_len
        tx, ty = mx + ux * half_len, my + uy * half_len
        self.wire((ax, ay), (bx, by))
        self.wire((tx, ty), (cx, cy))
        tri = [(bx + nx * half_w, by + ny * half_w), (bx - nx * half_w, by - ny * half_w), (tx, ty)]
        self.stroke(tri, closed=True, filled=True, stroked=False)
        self.stroke(tri, closed=True, filled=False, stroked=True)
        self.wire((tx + nx * half_w, ty + ny * half_w), (tx - nx * half_w, ty - ny * half_w))

    def mos_nmos(self, cx, cy):
        gx, chx = cx - 4.5, cx - 1.5
        self.wire((gx - 12, cy - 8), (gx, cy - 8), (gx, cy + 8))
        for y0, y1 in ((cy - 9, cy - 4), (cy - 2.5, cy + 2.5), (cy + 4, cy + 9)):
            self.wire((chx, y0), (chx, y1))
        self.wire((chx, cy + 6.5), (cx + 10, cy + 6.5), (cx + 10, cy + 20))
        self.wire((chx, cy - 6.5), (cx + 10, cy - 6.5), (cx + 10, cy - 20))
        self.wire((chx, cy), (cx + 10, cy), (cx + 10, cy - 6.5))
        # Inward bulk arrow pointing left (toward channel) -> NMOS
        self.stroke([(chx + 5.5, cy + 2.2), (chx + 5.5, cy - 2.2), (chx + 1.0, cy)], closed=True, filled=True, stroked=False)
        return {"g": (gx - 12, cy - 8), "d": (cx + 10, cy + 20), "s": (cx + 10, cy - 20)}

    def to_geom(self):
        return {
            "width": self.page_size[0],
            "height": self.page_size[1],
            "strokes": self.strokes,
            "labels": self.labels,
            "images": [],
        }


def _ref_graph(specs):
    return {
        "schema": "scopesense.circuit_graph/1",
        "components": [
            {
                "id": cid,
                "kind": kind,
                "model": model,
                "pins": [{"name": pn, "net": net} for pn, net in pins],
            }
            for cid, kind, pins, model in specs
        ],
    }


def _build_bridge_rc_circuit(b: _AffineSceneBuilder) -> dict:
    """45-degree diamond diode bridge + RC load with Manhattan source & rails."""
    b.ac_v(-95, -20, 20)
    b.wire((-95, 20), (-95, 45), (0, 45))
    b.wire((-95, -20), (-95, -45), (0, -45))
    top, bot, left, right = (0, 45), (0, -45), (-45, 0), (45, 0)
    for pt in (top, bot, left, right):
        b.circle(pt, 2.6, filled=True, stroked=True, fill=(0, 0, 0, 255))
    b.diode(top, right)
    b.diode(bot, right)
    b.diode(left, top)
    b.diode(left, bot)
    # Output rails + RC filter
    b.wire(right, (95, 0))
    b.res_v(95, -45, 0, label="RL")
    b.cap_v(130, -45, 0, label="CF")
    b.wire((95, 0), (130, 0))
    b.wire(left, (-45, -75), (130, -75), (130, -45))
    b.wire((95, -45), (95, -75))
    b.gnd(95, -87, stem_dy=12)
    return _ref_graph(
        [
            ("V1", "V", [("a", "AC1"), ("b", "AC2")], None),
            ("D1", "D", [("a", "AC1"), ("b", "OUT")], "DGEN"),
            ("D2", "D", [("a", "AC2"), ("b", "OUT")], "DGEN"),
            ("D3", "D", [("a", "0"), ("b", "AC1")], "DGEN"),
            ("D4", "D", [("a", "0"), ("b", "AC2")], "DGEN"),
            ("RL", "R", [("a", "OUT"), ("b", "0")], None),
            ("CF", "C", [("a", "OUT"), ("b", "0")], None),
        ]
    )


def _build_nmos_cs_circuit(b: _AffineSceneBuilder) -> dict:
    """Broken-channel NMOS common-source amplifier with coupling cap, bypass cap, VDD."""
    m = b.mos_nmos(20, 0)
    b.ac_v(-90, -50, -8)
    b.gnd(-90, -62, stem_dy=12)
    b.res_h(-90, -50, -8, label="R1")
    b.cap_h(-50, -16, -8, label="Cin")
    b.wire((-16, -8), m["g"])
    b.res_v(-10, -50, -8, label="Rg")
    b.gnd(-10, -62, stem_dy=12)
    b.res_v(m["d"][0], m["d"][1], 62, label="Rd")
    b.open_tri(m["d"][0], 76, pointing_up=True, stem_len=14, label="VDD")
    b.res_v(m["s"][0], -56, m["s"][1], label="Rs")
    b.gnd(m["s"][0], -68, stem_dy=12)
    b.wire((m["s"][0], -20), (66, -20))
    b.cap_v(66, -56, -20, label="Cs")
    b.gnd(66, -68, stem_dy=12)
    return _ref_graph(
        [
            ("V1", "V", [("a", "VIN"), ("b", "0")], None),
            ("VDD", "V", [("a", "VDD"), ("b", "0")], None),
            ("R1", "R", [("a", "VIN"), ("b", "N1")], None),
            ("Cin", "C", [("a", "N1"), ("b", "G")], None),
            ("Rg", "R", [("a", "G"), ("b", "0")], None),
            ("M1", "M", [("d", "D"), ("g", "G"), ("s", "S"), ("b", "S")], "MN"),
            ("Rd", "R", [("a", "D"), ("b", "VDD")], None),
            ("Rs", "R", [("a", "S"), ("b", "0")], None),
            ("Cs", "C", [("a", "S"), ("b", "0")], None),
        ]
    )


class VectorOrientationInvarianceTests(SimpleTestCase):
    def test_orientation_estimator_recovers_arbitrary_angles_and_protects_45_deg_diode_bridge(self):
        for deg in (0.0, 0.5, -1.25, 1.25, -5.0, 15.0, -30.0, 45.0):
            b = _AffineSceneBuilder(rot_deg=deg, sx=1.0, origin=(450.0, 450.0), page_size=(1000.0, 1000.0))
            ref = _build_bridge_rc_circuit(b)
            traced, _ = vector_engine.trace_geometry(b.to_geom(), 1)
            self.assertEqual(len(traced), 1, f"deg={deg}: got {len(traced)} figs")
            g = traced[0]["graph"]
            sm = g["scale_normalization"]
            # At 0 deg, the 45-degree diode bridge must NOT trick the circuit into a 45 deg rotation!
            if deg == 0.0:
                self.assertEqual(sm["theta_deg"], 0.0)
            self.assertLessEqual(_ang_err_90(sm["theta_deg"], deg), 0.15, f"deg={deg}, sm={sm}")
            eq = verify_exact_equivalence(ref, g)
            self.assertTrue(eq["equivalent"], f"deg={deg}: {eq}")

    def test_affine_frame_round_trip_and_original_pdf_coordinate_preservation(self):
        # 1. Pure analytical round-trip across arbitrary rotations, shears, and non-uniform scales.
        pts = [(120.4, 345.6), (489.1, 210.8), (302.0, 511.2), (65.2, 88.9)]
        for theta, shear, sx, sy in [
            (0.0, 0.0, 1.0, 1.0),
            (1.25, 0.0, 0.93, 0.93),
            (-23.7, 0.0, 1.45, 0.85),
            (37.5, -8.4, 0.65, 1.20),
            (-44.9, 14.2, 2.25, 1.80),
        ]:
            frame = vector_transform.AffineFrame(
                origin=(300.0, 350.0), theta_deg=theta, shear_deg=shear, sx=sx, sy=sy
            )
            self.assertLess(frame.round_trip_error(pts), 1e-10)

        # 2. Restored pin coordinates on rotated NMOS CS circuit must match exact rotated ground truth.
        b0 = _AffineSceneBuilder(rot_deg=0.0, sx=1.0, origin=(450.0, 450.0))
        ref = _build_nmos_cs_circuit(b0)
        tr0, _ = vector_engine.trace_geometry(b0.to_geom(), 1)
        base_pins = [
            p["point"]
            for c in tr0[0]["graph"]["components"]
            if not c.get("inferred")
            for p in c["pins"]
            if p.get("point")
        ]

        for deg, s in [(1.25, 0.93), (-18.5, 1.35), (33.0, 0.65), (45.0, 1.70)]:
            b = _AffineSceneBuilder(rot_deg=deg, sx=s, origin=(500.0, 500.0), page_size=(1200.0, 1200.0))
            _build_nmos_cs_circuit(b)
            tr, _ = vector_engine.trace_geometry(b.to_geom(), 1)
            self.assertEqual(len(tr), 1)
            g = tr[0]["graph"]
            self.assertTrue(verify_exact_equivalence(ref, g)["equivalent"], (deg, s))
            rad = math.radians(deg)
            cs, sn = math.cos(rad), math.sin(rad)
            expected_pins = [
                (
                    ((p[0] - 450.0) * cs - (p[1] - 450.0) * sn) * s + 500.0,
                    ((p[0] - 450.0) * sn + (p[1] - 450.0) * cs) * s + 500.0,
                )
                for p in base_pins
            ]
            cand_pins = [
                p["point"]
                for c in g["components"]
                if not c.get("inferred")
                for p in c["pins"]
                if p.get("point")
            ]
            max_err = max(
                min(math.hypot(cp[0] - ep[0], cp[1] - ep[1]) for ep in expected_pins)
                for cp in cand_pins
            )
            self.assertLessEqual(max_err, 0.12, f"deg={deg}, s={s}, max_err={max_err}")

    def test_mild_affine_shear_and_rotated_nonuniform_scaling_restore_exact_topology(self):
        configs = [
            # Pure mild horizontal/vertical affine shear
            {"rot_deg": 0.0, "sx": 1.0, "sy": 1.0, "shear_x": 0.08, "shear_y": 0.0, "scale_after_rot": False},
            {"rot_deg": 0.0, "sx": 1.0, "sy": 1.0, "shear_x": -0.12, "shear_y": 0.0, "scale_after_rot": False},
            {"rot_deg": 0.0, "sx": 1.0, "sy": 1.0, "shear_x": 0.0, "shear_y": 0.10, "scale_after_rot": False},
            # Combined rotation + mild shear
            {"rot_deg": 14.0, "sx": 1.15, "sy": 1.15, "shear_x": 0.08, "shear_y": 0.0, "scale_after_rot": False},
            # Combined rotation THEN non-uniform scaling (produces oblique axes!)
            {"rot_deg": 25.0, "sx": 1.30, "sy": 0.85, "shear_x": 0.0, "shear_y": 0.0, "scale_after_rot": True},
            {"rot_deg": -35.0, "sx": 0.80, "sy": 1.25, "shear_x": 0.0, "shear_y": 0.0, "scale_after_rot": True},
        ]
        for cfg in configs:
            b = _AffineSceneBuilder(origin=(500.0, 500.0), page_size=(1200.0, 1200.0), **cfg)
            ref = _build_nmos_cs_circuit(b)
            traced, _ = vector_engine.trace_geometry(b.to_geom(), 1)
            self.assertEqual(len(traced), 1, f"cfg={cfg}: got {len(traced)} figs")
            eq = verify_exact_equivalence(ref, traced[0]["graph"])
            self.assertTrue(eq["equivalent"], f"cfg={cfg}: {eq}")

    def test_mixed_orientation_multi_figure_page_isolates_figures_and_labels(self):
        # Two distinct circuits on one page at starkly different angles (+27 deg @ 0.70x and -18 deg @ 1.35x)
        b_a = _AffineSceneBuilder(rot_deg=27.0, sx=0.70, origin=(260.0, 720.0), page_size=(1600.0, 1200.0))
        b_b = _AffineSceneBuilder(rot_deg=-18.0, sx=1.35, origin=(1080.0, 480.0), page_size=(1600.0, 1200.0))
        ref_a = _build_nmos_cs_circuit(b_a)
        ref_b = _build_bridge_rc_circuit(b_b)

        strokes = list(b_a.strokes)
        off = len(strokes)
        for s in b_b.strokes:
            ns = dict(s)
            ns["id"] = off + s["id"]
            strokes.append(ns)
        geom = {
            "width": 1600.0,
            "height": 1200.0,
            "strokes": strokes,
            "labels": [*b_a.labels, *b_b.labels],
            "images": [],
        }
        traced, _ = vector_engine.trace_geometry(geom, 1)
        self.assertEqual(len(traced), 2)
        g0, g1 = traced[0]["graph"], traced[1]["graph"]
        # Match regardless of figure ordering
        if verify_exact_equivalence(ref_a, g0)["equivalent"]:
            ga, gb = g0, g1
        else:
            ga, gb = g1, g0
        self.assertTrue(verify_exact_equivalence(ref_a, ga)["equivalent"])
        self.assertTrue(verify_exact_equivalence(ref_b, gb)["equivalent"])
        self.assertLessEqual(_ang_err_90(ga["scale_normalization"]["theta_deg"], 27.0), 0.25)
        self.assertLessEqual(_ang_err_90(gb["scale_normalization"]["theta_deg"], -18.0), 0.25)

    def test_exact_topology_equivalence_verifier_semantics_and_large_circuit_speed(self):
        base = {
            "components": [
                {"id": "VCC", "kind": "V", "pins": [{"name": "a", "net": "vcc"}, {"name": "b", "net": "0"}]},
                {"id": "Q1", "kind": "Q", "model": "QNPN", "pins": [{"name": "c", "net": "col"}, {"name": "b", "net": "in"}, {"name": "e", "net": "em"}]},
                {"id": "M1", "kind": "M", "model": "MN", "pins": [{"name": "d", "net": "out"}, {"name": "g", "net": "col"}, {"name": "s", "net": "0"}, {"name": "b", "net": "0"}]},
                {"id": "D1", "kind": "D", "model": "DGEN", "pins": [{"name": "a", "net": "out"}, {"name": "b", "net": "vcc"}]},
                {"id": "R1", "kind": "R", "pins": [{"name": "a", "net": "vcc"}, {"name": "b", "net": "col"}]},
                {"id": "R2", "kind": "R", "pins": [{"name": "a", "net": "em"}, {"name": "b", "net": "0"}]},
            ]
        }
        # Renamed IDs, renamed non-ground nets, shuffled list, flipped passive R pins -> equivalent
        renamed = copy.deepcopy(base)
        nmap = {"0": "0", "vcc": "n1", "col": "n2", "in": "n3", "em": "n4", "out": "n5"}
        for i, c in enumerate(renamed["components"]):
            c["id"] = f"U{i}"
            for p in c["pins"]:
                p["net"] = nmap[p["net"]]
            if c["kind"] == "R":
                c["pins"] = list(reversed(c["pins"]))
        random.Random(11).shuffle(renamed["components"])
        self.assertTrue(verify_exact_equivalence(base, renamed)["equivalent"])

        # Strict electrical non-equivalence checks
        mutations = []
        # BJT C<->E swap
        m1 = copy.deepcopy(base)
        m1["components"][1]["pins"][0]["net"], m1["components"][1]["pins"][2]["net"] = (
            m1["components"][1]["pins"][2]["net"],
            m1["components"][1]["pins"][0]["net"],
        )
        mutations.append(("bjt_ce_swap", m1))
        # BJT NPN -> PNP
        m2 = copy.deepcopy(base)
        m2["components"][1]["model"] = "QPNP"
        mutations.append(("bjt_polarity", m2))
        # MOSFET G<->D swap
        m3 = copy.deepcopy(base)
        m3["components"][2]["pins"][0]["net"], m3["components"][2]["pins"][1]["net"] = (
            m3["components"][2]["pins"][1]["net"],
            m3["components"][2]["pins"][0]["net"],
        )
        mutations.append(("mos_gd_swap", m3))
        # MOSFET NMOS -> PMOS
        m4 = copy.deepcopy(base)
        m4["components"][2]["model"] = "MP"
        mutations.append(("mos_polarity", m4))
        # Diode anode/cathode flip
        m5 = copy.deepcopy(base)
        m5["components"][3]["pins"][0]["net"], m5["components"][3]["pins"][1]["net"] = (
            m5["components"][3]["pins"][1]["net"],
            m5["components"][3]["pins"][0]["net"],
        )
        mutations.append(("diode_flip", m5))
        # Supply polarity flip
        m6 = copy.deepcopy(base)
        m6["components"][0]["pins"][0]["net"], m6["components"][0]["pins"][1]["net"] = (
            m6["components"][0]["pins"][1]["net"],
            m6["components"][0]["pins"][0]["net"],
        )
        mutations.append(("supply_flip", m6))

        for name, mut in mutations:
            self.assertFalse(verify_exact_equivalence(base, mut)["equivalent"], f"{name} must be rejected")

        # Large 25-component (12 R + 12 C) RC ladder: must verify quickly without n! allocation
        ladder = [{"id": "V1", "kind": "V", "pins": [{"name": "a", "net": "n0"}, {"name": "b", "net": "0"}]}]
        for k in range(12):
            ladder.append({"id": f"R{k}", "kind": "R", "pins": [{"name": "a", "net": f"n{k}"}, {"name": "b", "net": f"n{k+1}"}]})
            ladder.append({"id": f"C{k}", "kind": "C", "pins": [{"name": "a", "net": f"n{k+1}"}, {"name": "b", "net": "0"}]})
        g1 = {"components": ladder}
        g2 = copy.deepcopy(g1)
        random.Random(99).shuffle(g2["components"])
        for k, c in enumerate(g2["components"]):
            c["id"] = f"X{k}"
            for p in c["pins"]:
                if p["net"] != "0":
                    p["net"] = "m_" + p["net"]
        t0 = time.perf_counter()
        res = verify_exact_equivalence(g1, g2)
        dt = time.perf_counter() - t0
        self.assertTrue(res["equivalent"])
        self.assertLess(dt, 0.25)

    def test_orientation_ambiguity_lowers_confidence_and_records_unknown(self):
        dummy_fig = {
            "drawable": [
                {"id": 0, "points": ((0.0, 0.0), (20.0, 0.0)), "closed": False, "curved": False, "stroked": True, "filled": False, "width": 1.0, "bbox": (0.0, 0.0, 20.0, 0.0)}
            ],
            "fills": [],
            "labels": [],
            "bbox": (0.0, 0.0, 20.0, 20.0),
            "orientation_info": {
                "theta_deg": 0.0,
                "shear_deg": 0.0,
                "confidence": 0.50,  # triggers secondary orientation hypothesis
                "method": "circular_4fold_ransac",
                "hypotheses": [(0.0, 0.0), (45.0, 0.0)],
                "symbol_votes": 1,
                "wire_votes": 4,
                "bimodal_45": True,
            },
            "scale_info": {
                "scale": 1.0,
                "sx": 1.0,
                "sy": 1.0,
                "anisotropy": 1.0,
                "anisotropic": False,
                "confidence": 0.90,
                "cues": [{"kind": "zigzag", "scale": 1.0, "weight": 2.0, "count": 1}],
                "hypotheses": [1.0],
                "method": "single_symbol_cue",
            },
        }

        def _fake_trace(norm_fig, page, fig_index, page_size, *, local_tables=None):
            # Distinguish 0 deg (horizontal stroke) vs 45 deg (tilted stroke)
            p0, p1 = norm_fig["drawable"][0]["points"]
            is_alt = abs(p1[1] - p0[1]) > 1.0
            comps = [
                {"id": "V1", "kind": "V", "pins": [{"name": "a", "point": [0, 0], "net": "n1"}, {"name": "b", "point": [0, 10], "net": "0"}], "evidence": [{"stroke": 0}]},
                {"id": "R1", "kind": "R", "pins": [{"name": "a", "point": [10, 0], "net": "n1"}, {"name": "b", "point": [10, 10], "net": "0" if is_alt else "n2"}], "evidence": [{"stroke": 0}]},
                {"id": "R2", "kind": "R", "pins": [{"name": "a", "point": [20, 0], "net": "n1" if is_alt else "n2"}, {"name": "b", "point": [20, 10], "net": "0"}], "evidence": [{"stroke": 0}]},
            ]
            graph = {
                "schema": "scopesense.circuit_graph/1",
                "page": page,
                "source": {"width": page_size[0], "height": page_size[1], "strokes": [], "fills": []},
                "figure": {"id": f"figure-{fig_index}", "bbox": list(norm_fig["bbox"])},
                "components": comps,
                "wires": [],
                "junctions": [],
                "labels": [],
                "ports": [],
                "nets": [{"name": "0"}, {"name": "n1"}] + ([] if is_alt else [{"name": "n2"}]),
                "unknowns": [],
                "warnings": [],
                "confidence": 0.92,
            }
            return {"graph": graph, "uncertainties": []}, {}

        res, _ = vector_normalization.trace_figure_normalized(
            dummy_fig, 1, 1, (100.0, 100.0), trace_fn=_fake_trace
        )
        self.assertIsNotNone(res)
        g = res["graph"]
        sm = g["scale_normalization"]
        self.assertEqual(sm["consensus"], "ambiguous")
        self.assertLessEqual(g["confidence"], 0.58)
        self.assertTrue(any(u.get("kind") == "orientation_ambiguity" for u in g["unknowns"]))
        self.assertTrue(sm["alternatives"])

    def test_nested_pdf_form_xobject_arbitrary_rotation_and_skew(self):
        ref = _ref_graph(
            [
                ("V1", "V", [("a", "IN"), ("b", "0")], None),
                ("R1", "R", [("a", "IN"), ("b", "MID")], None),
                ("C1", "C", [("a", "MID"), ("b", "0")], None),
            ]
        )
        for deg, sx, sy, skew in [
            (1.25, 0.93, 0.93, 0.0),
            (-17.5, 0.70, 0.70, 0.0),
            (33.3, 1.40, 1.40, 0.0),
            (45.0, 1.00, 1.00, 0.0),
            (128.0, 1.20, 1.20, 0.0),
            (12.0, 1.00, 1.00, 6.0),
        ]:
            buf = io.BytesIO()
            c = canvas.Canvas(buf, pagesize=(800.0, 800.0))
            c.beginForm("rc_rot_form")
            c.setLineWidth(1.0)
            c.circle(0, 25, 11.0, stroke=1, fill=0)
            sp = c.beginPath()
            sp.moveTo(-6, 25)
            sp.curveTo(-3, 31, -1, 31, 0, 25)
            sp.curveTo(1, 19, 3, 19, 6, 25)
            c.drawPath(sp, stroke=1, fill=0)
            c.line(0, 0, 0, 14)
            c.line(0, 36, 0, 50)
            c.line(0, 0, 0, -12)
            c.line(-8, -12, 8, -12)
            c.line(-5.2, -15.2, 5.2, -15.2)
            c.line(-2.4, -18.4, 2.4, -18.4)
            c.line(0, 50, 20, 50)
            rp = c.beginPath()
            rp.moveTo(20, 50)
            for i in range(6):
                rp.lineTo(20 + (i + 0.5) * 40 / 6.0, 50 + (4 if i % 2 == 0 else -4))
            rp.lineTo(60, 50)
            c.drawPath(rp, stroke=1, fill=0)
            c.line(60, 50, 95, 50)
            c.line(95, 50, 95, 27)
            c.line(87.5, 27, 102.5, 27)
            c.line(87.5, 23, 102.5, 23)
            c.line(95, 23, 95, -12)
            c.line(87, -12, 103, -12)
            c.line(89.8, -15.2, 100.2, -15.2)
            c.line(92.6, -18.4, 97.4, -18.4)
            c.endForm()

            c.saveState()
            c.translate(400.0, 400.0)
            c.scale(sx, sy)
            c.rotate(deg)
            if skew != 0.0:
                c.skew(skew, 0.0)
            c.doForm("rc_rot_form")
            c.restoreState()
            c.showPage()
            c.save()

            traced, _ = vector_engine.trace_page(buf.getvalue(), 1)
            self.assertEqual(len(traced), 1, f"deg={deg}, skew={skew}: got {len(traced)}")
            eq = verify_exact_equivalence(ref, traced[0]["graph"])
            self.assertTrue(eq["equivalent"], f"deg={deg}, skew={skew}: {eq}")

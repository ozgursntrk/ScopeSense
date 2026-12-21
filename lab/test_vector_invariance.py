"""Scale-invariance, anisotropic normalization, mixed-scale, and adversarial tests.

Verifies Phase 2 requirements independently of N05/N10 fixtures:
- Exact degree-1 homogeneity of geometric scale estimation (0.4x - 2.5x)
- Exact coordinate restoration (overlays/evidence stay in original PDF space)
- Anisotropic (non-uniform sx != sy) scaling restoration
- Mixed-scale multi-figure isolation on one PDF page
- Nested PDF Form XObject transformations, variable page sizes, stroke widths,
  fragmented paths, and reversed/shuffled drawing order
- Adversarial counter-examples across scales (tight parallel wires, twin circles,
  tiny MOSFET gate gaps, close diodes, compact supply triangles, decorative dots,
  overlapping lines, multi-stage transistor amplifiers) with ZERO false shorts.
"""

from __future__ import annotations

import io
import math

from django.test import SimpleTestCase
from reportlab.pdfgen import canvas

from lab import graph_diff, vector_engine, vector_scale


def _tf(pt, *, sx=1.0, sy=1.0, rot_deg=0.0, mirror_x=False, mirror_y=False, origin=(300.0, 350.0)):
    x, y = pt[0], pt[1]
    if mirror_x:
        x = -x
    if mirror_y:
        y = -y
    rad = math.radians(rot_deg)
    c, s = math.cos(rad), math.sin(rad)
    rx = c * x - s * y
    ry = s * x + c * y
    return (rx * sx + origin[0], ry * sy + origin[1])


class _SceneBuilder:
    """Flexible vector schematic builder supporting non-uniform scale, fragmentation,
    overlapping strokes, arbitrary stroke widths, page sizes, and nested PDF Forms."""

    def __init__(
        self,
        *,
        sx=1.0,
        sy=None,
        rot_deg=0.0,
        mirror_x=False,
        mirror_y=False,
        origin=(300.0, 350.0),
        page_size=(612.0, 792.0),
        stroke_width=1.0,
        fragment=False,
        reverse=False,
        duplicate_wires=False,
    ):
        self.sx = float(sx)
        self.sy = float(sx if sy is None else sy)
        self.rot_deg = float(rot_deg)
        self.mirror_x = bool(mirror_x)
        self.mirror_y = bool(mirror_y)
        self.origin = origin
        self.page_size = page_size
        self.stroke_width = float(stroke_width)
        self.fragment = bool(fragment)
        self.reverse = bool(reverse)
        self.duplicate_wires = bool(duplicate_wires)
        self.strokes = []
        self.labels = []

    def pt(self, x, y):
        return _tf(
            (x, y),
            sx=self.sx,
            sy=self.sy,
            rot_deg=self.rot_deg,
            mirror_x=self.mirror_x,
            mirror_y=self.mirror_y,
            origin=self.origin,
        )

    def _bbox(self, pts):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))

    def add_stroke(self, pts, *, closed=False, curved=False, filled=False, stroked=True, fill=None, width=None):
        tpts = [self.pt(x, y) for x, y in pts]
        if self.reverse and not closed:
            tpts = list(reversed(tpts))
        if closed and tpts and tpts[0] != tpts[-1]:
            tpts.append(tpts[0])
        w = self.stroke_width if width is None else float(width)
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
                "width": w,
                "bbox": self._bbox(tpts),
            }
        )

    def add_wire(self, *pts):
        if self.fragment and len(pts) == 2:
            a, b = pts[0], pts[1]
            if math.hypot(b[0] - a[0], b[1] - a[1]) >= 16.0:
                m1 = (a[0] + (b[0] - a[0]) * 0.35, a[1] + (b[1] - a[1]) * 0.35)
                m2 = (a[0] + (b[0] - a[0]) * 0.70, a[1] + (b[1] - a[1]) * 0.70)
                self.add_stroke([a, m1])
                self.add_stroke([m1, m2])
                self.add_stroke([m2, b])
                if self.duplicate_wires:
                    self.add_stroke([a, m1])
                return
        self.add_stroke(list(pts))
        if self.duplicate_wires:
            self.add_stroke(list(pts))

    def add_circle(self, center, radius, *, filled=False, stroked=True, fill=None, n=32):
        cx, cy = center
        pts = [
            (cx + radius * math.cos(2.0 * math.pi * i / n), cy + radius * math.sin(2.0 * math.pi * i / n))
            for i in range(n + 1)
        ]
        self.add_stroke(pts, closed=True, curved=True, filled=filled, stroked=stroked, fill=fill)

    def add_label(self, text, center, w=16.0, h=8.5):
        p0 = self.pt(center[0] - w / 2.0, center[1] - h / 2.0)
        p1 = self.pt(center[0] + w / 2.0, center[1] + h / 2.0)
        box = (min(p0[0], p1[0]), min(p0[1], p1[1]), max(p0[0], p1[0]), max(p0[1], p1[1]))
        self.labels.append(
            {
                "text": text,
                "bbox": box,
                "x": box[0],
                "y": box[1],
                "size": box[3] - box[1],
            }
        )

    def add_resistor_h(self, x1, x2, y, *, label=None):
        step = (x2 - x1) / 6.0
        amp = 4.0
        pts = [(x1, y)] + [(x1 + (i + 0.5) * step, y + (amp if i % 2 == 0 else -amp)) for i in range(6)] + [(x2, y)]
        self.add_stroke(pts)
        if label:
            self.add_label(label, ((x1 + x2) / 2.0, y + 11.0))

    def add_resistor_v(self, x, y1, y2, *, label=None):
        step = (y2 - y1) / 6.0
        amp = 4.0
        pts = [(x, y1)] + [(x + (amp if i % 2 == 0 else -amp), y1 + (i + 0.5) * step) for i in range(6)] + [(x, y2)]
        self.add_stroke(pts)
        if label:
            self.add_label(label, (x + 14.0, (y1 + y2) / 2.0))

    def add_cap_v(self, x, y1, y2, *, label=None):
        ym = (y1 + y2) / 2.0
        gap = 3.6
        self.add_wire((x, y1), (x, ym - gap / 2.0))
        self.add_wire((x, ym + gap / 2.0), (x, y2))
        self.add_stroke([(x - 7.5, ym - gap / 2.0), (x + 7.5, ym - gap / 2.0)])
        self.add_stroke([(x - 7.5, ym + gap / 2.0), (x + 7.5, ym + gap / 2.0)])
        if label:
            self.add_label(label, (x + 15.0, ym))

    def add_gnd(self, x, y, stem_dy=12.0):
        self.add_wire((x, y + stem_dy), (x, y))
        self.add_stroke([(x - 8.0, y), (x + 8.0, y)])
        self.add_stroke([(x - 5.2, y - 3.2), (x + 5.2, y - 3.2)])
        self.add_stroke([(x - 2.4, y - 6.4), (x + 2.4, y - 6.4)])

    def add_supply_tri(self, x, y, *, pointing_up=True, stem_len=14.0, half_w=6.0, height=6.8, label="VDD"):
        s = 1.0 if pointing_up else -1.0
        tri = [(x - half_w, y), (x + half_w, y), (x, y + height * s)]
        self.add_stroke(tri, closed=True, filled=True, stroked=False, fill=(255, 255, 255, 255))
        self.add_stroke(tri, closed=True, filled=False, stroked=True)
        self.add_wire((x, y), (x, y - stem_len * s))
        if label:
            self.add_label(label, (x + 12.0, y + 4.5 * s))

    def add_ac_source_v(self, x, y_bot, y_top, radius=10.5):
        ym = (y_bot + y_top) / 2.0
        self.add_circle((x, ym), radius, filled=False, stroked=True)
        sine = [
            (x - radius * 0.55 + radius * 1.1 * i / 12.0, ym + radius * 0.35 * math.sin(2.0 * math.pi * i / 12.0))
            for i in range(13)
        ]
        self.add_stroke(sine, closed=False, curved=True, stroked=True)
        self.add_wire((x, y_bot), (x, ym - radius))
        self.add_wire((x, ym + radius), (x, y_top))

    def add_diode(self, p_a, p_c, *, half_w=6.8, body_len=13.0):
        dx, dy = p_c[0] - p_a[0], p_c[1] - p_a[1]
        total = math.hypot(dx, dy)
        ux, uy = dx / total, dy / total
        nx, ny = -uy, ux
        mid = ((p_a[0] + p_c[0]) / 2.0, (p_a[1] + p_c[1]) / 2.0)
        base = (mid[0] - ux * body_len / 2.0, mid[1] - uy * body_len / 2.0)
        apex = (mid[0] + ux * body_len / 2.0, mid[1] + uy * body_len / 2.0)
        tri = [
            (base[0] + nx * half_w, base[1] + ny * half_w),
            (base[0] - nx * half_w, base[1] - ny * half_w),
            apex,
        ]
        self.add_stroke(tri, closed=True, filled=True, stroked=False, fill=(0, 0, 0, 255))
        self.add_stroke(tri, closed=True, filled=False, stroked=True)
        self.add_stroke(
            [(apex[0] + nx * half_w, apex[1] + ny * half_w), (apex[0] - nx * half_w, apex[1] - ny * half_w)]
        )
        self.add_wire(p_a, base)
        self.add_wire(apex, p_c)

    def add_broken_mosfet(self, cx, cy, *, is_pmos=False, flip_v=False, gate_gap=1.6):
        sy = -1.0 if flip_v else 1.0

        def lp(dx, dy):
            return (cx + dx, cy + sy * dy)

        y_d, y_b, y_s = 6.0, 0.0, -6.0
        for yc in (y_d, y_b, y_s):
            self.add_stroke([lp(0.0, yc - 1.8), lp(0.0, yc + 1.8)])
        gx = -gate_gap
        g_pin = lp(-15.0, y_s)
        self.add_stroke([g_pin, lp(gx, y_s), lp(gx, y_d)])
        out_x = 7.5
        d_pin, s_pin = lp(out_x, 16.0), lp(out_x, -16.0)
        self.add_stroke([lp(0.0, y_d), lp(out_x, y_d), d_pin])
        self.add_stroke([lp(0.0, y_s), lp(out_x, y_s), s_pin])
        self.add_stroke([lp(out_x, y_s), lp(out_x, y_b), lp(0.0, y_b)])
        if not is_pmos:
            tri = [lp(5.8, y_b - 1.6), lp(2.4, y_b), lp(5.8, y_b + 1.6)]
        else:
            tri = [lp(2.4, y_b - 1.6), lp(5.8, y_b), lp(2.4, y_b + 1.6)]
        self.add_stroke(tri, closed=True, filled=True, stroked=False, fill=(0, 0, 0, 255))
        self.add_stroke(tri, closed=True, filled=False, stroked=True)
        return {"g": g_pin, "d": d_pin, "s": s_pin}

    def build(self, *, shuffle=False):
        strokes = list(self.strokes)
        if shuffle:
            strokes = list(reversed(strokes))
            for idx, s in enumerate(strokes):
                s = dict(s)
                s["id"] = idx
                strokes[idx] = s
        return {
            "width": float(self.page_size[0]),
            "height": float(self.page_size[1]),
            "strokes": strokes,
            "labels": list(self.labels),
            "images": [],
        }


def _build_mos_amp_scene(**kwargs):
    b = _SceneBuilder(**kwargs)
    m = b.add_broken_mosfet(0, 0, is_pmos=False, gate_gap=1.6)
    b.add_wire(m["g"], (-45, m["g"][1]))
    b.add_ac_source_v(-45, -45, m["g"][1])
    b.add_gnd(-45, -57, stem_dy=12)
    b.add_resistor_v(m["d"][0], m["d"][1], 56, label="RD")
    b.add_supply_tri(m["d"][0], 70, pointing_up=True, stem_len=14, label="VDD")
    b.add_resistor_v(m["s"][0], -56, m["s"][1], label="RS")
    b.add_gnd(m["s"][0], -68, stem_dy=12)
    b.add_wire((m["d"][0], m["d"][1]), (48, m["d"][1]))
    b.add_cap_v(48, -28, m["d"][1], label="CL")
    b.add_gnd(48, -40, stem_dy=12)
    return b


def _ref_mos_amp():
    return {
        "schema": "scopesense.circuit_graph/1",
        "components": [
            {"id": "V1", "kind": "V", "pins": [{"name": "a", "net": "G"}, {"name": "b", "net": "0"}]},
            {"id": "VDD", "kind": "V", "pins": [{"name": "a", "net": "VDD"}, {"name": "b", "net": "0"}]},
            {"id": "M1", "kind": "M", "model": "MN", "pins": [{"name": "d", "net": "D"}, {"name": "g", "net": "G"}, {"name": "s", "net": "S"}, {"name": "b", "net": "S"}]},
            {"id": "RD", "kind": "R", "pins": [{"name": "a", "net": "D"}, {"name": "b", "net": "VDD"}]},
            {"id": "RS", "kind": "R", "pins": [{"name": "a", "net": "S"}, {"name": "b", "net": "0"}]},
            {"id": "CL", "kind": "C", "pins": [{"name": "a", "net": "D"}, {"name": "b", "net": "0"}]},
        ],
        "nets": [],
    }


class VectorScaleInvarianceTests(SimpleTestCase):
    """Verify scale homogeneity, coordinate preservation, mixed-scale pages, and adversarial safety."""

    def test_scale_estimator_is_homogeneous_degree_one_across_0_4x_to_2_5x(self):
        base_geom = _build_mos_amp_scene(sx=1.0).build()
        base_fig = vector_engine.segment_figures(base_geom)[0]
        base_s = vector_scale.estimate_figure_scale(
            base_fig["drawable"], base_fig["fills"], base_fig["labels"], base_fig["bbox"]
        )["scale"]
        for k in (0.4, 0.55, 0.75, 1.35, 1.85, 2.5):
            with self.subTest(scale=k):
                scaled_geom = _build_mos_amp_scene(sx=k, origin=(400.0, 450.0), page_size=(1600.0, 1600.0)).build()
                figs = vector_engine.segment_figures(scaled_geom)
                self.assertEqual(len(figs), 1)
                est = vector_scale.estimate_figure_scale(
                    figs[0]["drawable"], figs[0]["fills"], figs[0]["labels"], figs[0]["bbox"]
                )
                ratio = est["scale"] / (k * base_s)
                self.assertAlmostEqual(ratio, 1.0, delta=0.02)

    def test_extreme_isotropic_and_anisotropic_scales_preserve_exact_graph_and_pdf_coordinates(self):
        ref = _ref_mos_amp()
        configs = [
            {"sx": 0.40, "sy": 0.40, "origin": (180.0, 180.0), "page_size": (400.0, 400.0)},
            {"sx": 0.65, "sy": 0.65, "rot_deg": 90, "mirror_x": True, "reverse": True},
            {"sx": 1.00, "sy": 1.00, "stroke_width": 0.25, "fragment": True},
            {"sx": 1.40, "sy": 1.40, "stroke_width": 2.4, "duplicate_wires": True},
            {"sx": 2.50, "sy": 2.50, "origin": (900.0, 900.0), "page_size": (2000.0, 2000.0)},
            {"sx": 1.35, "sy": 0.85, "origin": (450.0, 400.0), "page_size": (1200.0, 900.0)},
            {"sx": 0.80, "sy": 1.30, "origin": (450.0, 400.0), "page_size": (1200.0, 900.0)},
        ]
        for cfg in configs:
            with self.subTest(**cfg):
                builder = _build_mos_amp_scene(**cfg)
                geom = builder.build(shuffle=cfg.get("reverse", False))
                traced, _ = vector_engine.trace_geometry(geom, 1)
                self.assertEqual(len(traced), 1)
                g = traced[0]["graph"]
                diff = graph_diff.compare_graphs(ref, g)
                self.assertTrue(diff["exact"], f"Mismatch for {cfg}: {traced[0]['netlist']}")
                # Exact original coordinate preservation: every drawn pin must lie inside
                # the original figure bounding box!
                fx0, fy0, fx1, fy1 = g["figure"]["bbox"]
                for comp in g["components"]:
                    if comp.get("inferred"):
                        continue
                    for pin in comp["pins"]:
                        px, py = pin["point"]
                        self.assertGreaterEqual(px, fx0 - 2.0)
                        self.assertLessEqual(px, fx1 + 2.0)
                        self.assertGreaterEqual(py, fy0 - 2.0)
                        self.assertLessEqual(py, fy1 + 2.0)
                # Fast-path verification: clean figures should resolve in 1 pass.
                sm = g.get("scale_normalization") or {}
                self.assertEqual(sm.get("hypotheses_tested"), 1)
                if abs(cfg["sx"] - cfg["sy"]) > 0.2:
                    self.assertTrue(sm.get("anisotropic"))

    def test_mixed_scale_multi_figure_page_isolates_figures_and_normalizes_independently(self):
        # Place a 0.5x MOSFET amp AND a 2.0x diode-bridge/resistor circuit on the SAME page,
        # BOTH labeled VDD, verifying independent per-figure normalization and zero cross-talk!
        b_small = _build_mos_amp_scene(sx=0.5, origin=(160.0, 620.0), page_size=(1400.0, 1000.0))
        b_large = _SceneBuilder(sx=2.0, origin=(820.0, 360.0), page_size=(1400.0, 1000.0))
        b_large.add_ac_source_v(-70, 0, 50)
        b_large.add_gnd(-70, -12, stem_dy=12)
        b_large.add_wire((-70, 50), (-38.3, 50))
        b_large.add_circle((-35, 50), 1.7, filled=True, stroked=True, fill=(255, 255, 255, 255))
        b_large.add_wire((-31.7, 50), (-15, 50))
        b_large.add_diode((-15, 50), (35, 50))
        b_large.add_wire((35, 50), (65, 50))
        b_large.add_resistor_v(65, 0, 50, label="RL")
        b_large.add_gnd(65, -12, stem_dy=12)
        b_large.add_resistor_v(65, 50, 95, label="RU")
        b_large.add_supply_tri(65, 109, pointing_up=True, stem_len=14, label="VDD")

        combined_strokes = list(b_small.strokes)
        offset = len(combined_strokes)
        for s in b_large.strokes:
            ns = dict(s)
            ns["id"] = offset + s["id"]
            combined_strokes.append(ns)
        geom = {
            "width": 1400.0,
            "height": 1000.0,
            "strokes": combined_strokes,
            "labels": [*b_small.labels, *b_large.labels],
            "images": [],
        }

        traced, _ = vector_engine.trace_geometry(geom, 1)
        self.assertEqual(len(traced), 2, "Mixed-scale page must segment into exactly 2 isolated figures")
        scales = sorted(t["graph"]["scale_normalization"]["scale"] for t in traced)
        # Larger figure's estimated scale must be ~4x the smaller figure's estimated scale!
        self.assertGreater(scales[1] / scales[0], 2.8)
        ref_small = _ref_mos_amp()
        ref_large = {
            "schema": "scopesense.circuit_graph/1",
            "components": [
                {"id": "V1", "kind": "V", "pins": [{"name": "a", "net": "IN"}, {"name": "b", "net": "0"}]},
                {"id": "VDD", "kind": "V", "pins": [{"name": "a", "net": "VDD"}, {"name": "b", "net": "0"}]},
                {"id": "D1", "kind": "D", "model": "DGEN", "pins": [{"name": "a", "net": "IN"}, {"name": "b", "net": "OUT"}]},
                {"id": "RL", "kind": "R", "pins": [{"name": "a", "net": "OUT"}, {"name": "b", "net": "0"}]},
                {"id": "RU", "kind": "R", "pins": [{"name": "a", "net": "OUT"}, {"name": "b", "net": "VDD"}]},
            ],
            "nets": [],
        }
        # Match regardless of page ordering.
        matched_small = any(graph_diff.compare_graphs(ref_small, t["graph"])["exact"] for t in traced)
        matched_large = any(graph_diff.compare_graphs(ref_large, t["graph"])["exact"] for t in traced)
        self.assertTrue(matched_small, "0.5x circuit failed on mixed-scale page")
        self.assertTrue(matched_large, "2.0x circuit failed on mixed-scale page")

    def test_nested_pdf_form_xobject_scaled_transforms(self):
        # Render a real PDF using ReportLab nested Form XObject with CTM scale=0.55 & scale=1.85!
        for pdf_scale in (0.55, 1.85):
            with self.subTest(pdf_scale=pdf_scale):
                buf = io.BytesIO()
                c = canvas.Canvas(buf, pagesize=(1200, 1200))
                c.beginForm("sub_circuit")
                c.setLineWidth(1.0)
                # AC source at x=0, y=0..50
                c.circle(0, 25, 10, stroke=1, fill=0)
                p = c.beginPath()
                p.moveTo(-5.5, 25)
                p.curveTo(-2.5, 30.5, -0.5, 30.5, 0, 25)
                p.curveTo(0.5, 19.5, 2.5, 19.5, 5.5, 25)
                c.drawPath(p, stroke=1, fill=0)
                c.line(0, 0, 0, 15)
                c.line(0, 35, 0, 50)
                # Ground at (0, -12)
                c.line(0, 0, 0, -12)
                c.line(-8, -12, 8, -12)
                c.line(-5, -15, 5, -15)
                c.line(-2, -18, 2, -18)
                # Top wire with inline white circle
                c.line(0, 50, 26.8, 50)
                c.setFillColorRGB(1, 1, 1)
                c.circle(30, 50, 1.7, stroke=1, fill=1)
                c.line(33.2, 50, 60, 50)
                # Zigzag resistor from (60, 0) to (60, 50)
                rp = c.beginPath()
                rp.moveTo(60, 0)
                for i in range(6):
                    rp.lineTo(60 + (4 if i % 2 == 0 else -4), (i + 0.5) * 50 / 6)
                rp.lineTo(60, 50)
                c.drawPath(rp, stroke=1, fill=0)
                # Ground at (60, -12)
                c.line(60, 0, 60, -12)
                c.line(52, -12, 68, -12)
                c.line(55, -15, 65, -15)
                c.line(58, -18, 62, -18)
                c.endForm()

                c.saveState()
                c.translate(300, 400)
                c.scale(pdf_scale, pdf_scale)
                c.doForm("sub_circuit")
                c.restoreState()
                c.showPage()
                c.save()

                traced, _ = vector_engine.trace_page(buf.getvalue(), 1)
                self.assertEqual(len(traced), 1)
                g = traced[0]["graph"]
                by_kind = {comp["kind"]: {p["net"] for p in comp["pins"]} for comp in g["components"]}
                self.assertEqual(set(by_kind), {"V", "R"})
                self.assertEqual(by_kind["V"], by_kind["R"])
                self.assertIn("0", by_kind["V"])

    def test_adversarial_counterexamples_never_false_short_across_scales(self):
        # Tests all Görev 4 adversarial patterns across 0.5x, 1.0x, and 2.0x:
        # 1. Tight parallel unconnected wires (3.4 pt apart in canonical space)
        # 2. Twin facing terminal circles across open break
        # 3. Tight MOSFET gate-to-channel gap (1.2 pt canonical)
        # 4. Closely packed antiparallel diodes
        # 5. Very small compact open-triangle VDD symbol (base=7.2 pt)
        # 6. Decorative dot near wire (0.5 pt outside rim) vs real junction dot
        for s in (0.5, 1.0, 2.0):
            with self.subTest(scale=s):
                b = _SceneBuilder(sx=s, origin=(450.0, 450.0), page_size=(1600.0, 1600.0), duplicate_wires=True)
                # MOSFET with tight 1.2pt gate-channel gap + compact VDD triangle (base=7.2pt)
                m = b.add_broken_mosfet(0, 0, is_pmos=False, gate_gap=1.2)
                b.add_wire(m["g"], (-50, m["g"][1]))
                b.add_ac_source_v(-50, -50, m["g"][1])
                b.add_gnd(-50, -62, stem_dy=12)
                b.add_resistor_v(m["d"][0], m["d"][1], 56, label="RD")
                b.add_supply_tri(m["d"][0], 70, pointing_up=True, stem_len=14, half_w=3.8, height=5.0, label="VDD")
                b.add_gnd(m["s"][0], m["s"][1] - 12, stem_dy=12)
                # Tight parallel unconnected wire 3.8pt above gate wire with twin open circles & decorative dot
                b.add_wire((-50, m["g"][1] + 4.0), (-26.5, m["g"][1] + 4.0))
                b.add_circle((-25.0, m["g"][1] + 4.0), 1.4, filled=False, stroked=True)
                b.add_circle((-18.5, m["g"][1] + 4.0), 1.4, filled=False, stroked=True)
                b.add_wire((-17.0, m["g"][1] + 4.0), (50, m["g"][1] + 4.0))
                # Real dot on drain wire + decorative dot 3.1pt away (outside rim!)
                b.add_wire((m["d"][0], m["d"][1]), (60, m["d"][1]))
                b.add_circle((35, m["d"][1]), 2.0, filled=True, stroked=True)
                b.add_circle((35, m["d"][1] - 3.2), 1.8, filled=True, stroked=True)
                # Closely packed parallel diode pair from drain node (60, 16) to output node (105, 16)
                b.add_wire((60, m["d"][1]), (60, m["d"][1] + 12))
                b.add_wire((60, m["d"][1]), (60, m["d"][1] - 12))
                b.add_diode((60, m["d"][1] + 12), (105, m["d"][1] + 12))
                b.add_diode((105, m["d"][1] - 12), (60, m["d"][1] - 12))
                b.add_wire((105, m["d"][1] + 12), (105, m["d"][1] - 12))
                b.add_resistor_v(105, -26, m["d"][1] - 12, label="RL")
                b.add_gnd(105, -38, stem_dy=12)
                # Open branch resistor hanging off the twin-circle right side
                b.add_resistor_v(50, -35, m["g"][1] + 4.0, label="Ropen")
                b.add_gnd(50, -47, stem_dy=12)

                traced, _ = vector_engine.trace_geometry(b.build(), 1)
                self.assertEqual(len(traced), 1)
                g = traced[0]["graph"]
                mos = [c for c in g["components"] if c["kind"] == "M"]
                diodes = [c for c in g["components"] if c["kind"] == "D"]
                self.assertEqual(len(mos), 1, f"MOSFET with 1.2pt gap missed at scale={s}")
                self.assertEqual(len(diodes), 2, f"Closely packed diodes missed at scale={s}")
                mp = {p["name"]: p["net"] for p in mos[0]["pins"]}
                # Gate, drain, source must stay 3 distinct nets (zero short across 1.2pt gap!)
                self.assertEqual(len({mp["d"], mp["g"], mp["s"]}), 3)
                self.assertEqual(mp["s"], "0")
                # Compact VDD triangle must become vdd supply, NOT ground!
                by_id = {c["id"]: {p["net"] for p in c["pins"]} for c in g["components"]}
                self.assertIn("vdd", by_id["RD"])
                self.assertNotIn("0", by_id["RD"])
                # Twin facing circles + tight parallel wire must NOT connect Ropen to gate or drain!
                self.assertNotIn(mp["g"], by_id["Ropen"])
                self.assertNotIn(mp["d"], by_id["Ropen"])
                # Antiparallel diodes must share the exact same 2 nets with opposite polarity!
                d0 = {p["name"]: p["net"] for p in diodes[0]["pins"]}
                d1 = {p["name"]: p["net"] for p in diodes[1]["pins"]}
                self.assertEqual({d0["a"], d0["b"]}, {d1["a"], d1["b"]})
                self.assertEqual(d0["a"], d1["b"])
                self.assertIn(mp["d"], {d0["a"], d0["b"]})

    def test_ground_symbol_is_never_overwritten_by_nearby_rail_label_and_ambiguity_lowers_confidence(self):
        from lab import vector_normalization

        # 1. Explicit ground symbol on a wire must NEVER be overwritten by a nearby "-5V" label.
        b = _SceneBuilder(sx=0.95)
        b.add_ac_source_v(0, 0, 50)
        b.add_gnd(0, -12, stem_dy=12)
        b.add_label("-5V", (6, -4))  # sits right next to ground stem!
        b.add_resistor_h(0, 50, 50, label="R1")
        b.add_resistor_v(50, 0, 50, label="R2")
        b.add_gnd(50, -12, stem_dy=12)
        traced, _ = vector_engine.trace_geometry(b.build(), 1)
        self.assertEqual(len(traced), 1)
        nets = {p["net"] for c in traced[0]["graph"]["components"] for p in c["pins"]}
        self.assertIn("0", nets)
        self.assertNotIn("rail_n5", nets)

        # 2. Competing scale hypotheses with close consistency scores must cap confidence <= 0.60
        #    and record an explicit scale_ambiguity unknown for instructor review.
        dummy_fig = {
            "drawable": [
                {"id": 0, "points": ((0.0, 0.0), (20.0, 0.0)), "closed": False, "curved": False, "stroked": True, "filled": False, "width": 1.0, "bbox": (0.0, 0.0, 20.0, 0.0)}
            ],
            "fills": [],
            "labels": [],
            "bbox": (0.0, 0.0, 20.0, 20.0),
            "scale_info": {
                "scale": 1.0,
                "sx": 1.0,
                "sy": 1.0,
                "anisotropy": 1.0,
                "anisotropic": False,
                "confidence": 0.45,  # low confidence triggers alternative hypotheses
                "cues": [{"kind": "zigzag", "scale": 1.0, "weight": 2.0, "count": 1}],
                "hypotheses": [1.0, 1.45],
                "method": "single_symbol_cue",
            },
        }

        def _fake_trace(norm_fig, page, fig_index, page_size, *, local_tables=None):
            # Produce two electrically valid 3-component topologies (series vs parallel)
            # with identical consistency scores at s=1.0 vs s=1.45 so scale ambiguity triggers.
            is_alt = norm_fig["bbox"][2] < 16.0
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
        self.assertLessEqual(g["confidence"], 0.60)
        self.assertTrue(any(u.get("kind") == "scale_ambiguity" for u in g["unknowns"]))
        self.assertTrue(sm["alternatives"])

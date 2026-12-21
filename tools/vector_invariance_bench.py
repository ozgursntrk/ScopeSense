"""Deterministic 1,000+ variation metamorphic invariance & adversarial benchmark.

Evaluates Phase 2 scale-invariant vector circuit extraction across:
1. 1,080 single-figure metamorphic variations (10 independent topologies x 108
   deterministic recipes covering scale 0.4x-2.5x, translation, rotation,
   H/V reflection, variable page dimensions, stroke widths 0.2-2.8 pt,
   non-uniform anisotropic scaling, fragmented paths, overlapping lines, and
   reversed/shuffled drawing order).
2. 30 mixed-scale multi-figure pages (60 figures) placing two independent
   circuits at starkly different scales (e.g. 0.45x & 2.2x) on one page with
   shared global label names (VDD) to verify isolation & per-figure scale.
3. 40 real ReportLab PDF round-trips including nested Form XObject transforms.
4. 40 scaled adversarial counter-examples (tight parallel wires, twin circles,
   tiny 1.2pt MOSFET gate gaps, close antiparallel diodes, compact supply
   triangles, decorative dots, overlapping wires, multi-stage amplifiers) to
   verify ZERO false-short increase under normalization.

Usage:
    . .\\tmp\\env.ps1
    & $py -m tools.vector_invariance_bench --out-dir tmp/neon-invariance
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import statistics
import time
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
import django  # noqa: E402

django.setup()

from reportlab.pdfgen import canvas  # noqa: E402

from lab import vector_engine  # noqa: E402
from tools import vector_complex_bench as vcb  # noqa: E402


def _tf(pt, *, sx=1.0, sy=1.0, rot_deg=0.0, mirror_x=False, mirror_y=False, origin=(400.0, 400.0)):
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


class _Builder:
    def __init__(
        self,
        *,
        sx=1.0,
        sy=None,
        rot_deg=0.0,
        mirror_x=False,
        mirror_y=False,
        origin=(400.0, 400.0),
        page_size=(800.0, 800.0),
        stroke_width=1.0,
        fragment=False,
        reverse=False,
        duplicate=False,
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
        self.duplicate = bool(duplicate)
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

    def stroke(self, pts, *, closed=False, curved=False, filled=False, stroked=True, fill=None):
        tpts = [self.pt(x, y) for x, y in pts]
        if self.reverse and not closed:
            tpts = list(reversed(tpts))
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
        if self.fragment and len(pts) == 2:
            a, b = pts[0], pts[1]
            if math.hypot(b[0] - a[0], b[1] - a[1]) >= 18.0:
                m1 = (a[0] + (b[0] - a[0]) * 0.36, a[1] + (b[1] - a[1]) * 0.36)
                m2 = (a[0] + (b[0] - a[0]) * 0.68, a[1] + (b[1] - a[1]) * 0.68)
                self.stroke([a, m1])
                self.stroke([m1, m2])
                self.stroke([m2, b])
                if self.duplicate:
                    self.stroke([a, m1])
                return
        self.stroke(list(pts))
        if self.duplicate:
            self.stroke(list(pts))

    def circle(self, center, radius, *, filled=False, stroked=True, fill=None, n=28):
        cx, cy = center
        pts = [
            (cx + radius * math.cos(2.0 * math.pi * i / n), cy + radius * math.sin(2.0 * math.pi * i / n))
            for i in range(n + 1)
        ]
        self.stroke(pts, closed=True, curved=True, filled=filled, stroked=stroked, fill=fill)

    def label(self, text, center, w=15.0, h=8.5):
        p0 = self.pt(center[0] - w / 2.0, center[1] - h / 2.0)
        p1 = self.pt(center[0] + w / 2.0, center[1] + h / 2.0)
        box = (min(p0[0], p1[0]), min(p0[1], p1[1]), max(p0[0], p1[0]), max(p0[1], p1[1]))
        self.labels.append({"text": text, "bbox": box, "x": box[0], "y": box[1], "size": box[3] - box[1]})

    def res_h(self, x1, x2, y, *, label=None, box=False):
        if box:
            xm = (x1 + x2) / 2.0
            self.wire((x1, y), (xm - 12.0, y))
            self.wire((xm + 12.0, y), (x2, y))
            self.stroke([(xm - 12, y - 4), (xm + 12, y - 4), (xm + 12, y + 4), (xm - 12, y + 4)], closed=True)
        else:
            step = (x2 - x1) / 6.0
            pts = [(x1, y)] + [(x1 + (i + 0.5) * step, y + (4.0 if i % 2 == 0 else -4.0)) for i in range(6)] + [(x2, y)]
            self.stroke(pts)
        if label:
            self.label(label, ((x1 + x2) / 2.0, y + 11.5))

    def res_v(self, x, y1, y2, *, label=None, box=False):
        if box:
            ym = (y1 + y2) / 2.0
            self.wire((x, y1), (x, ym - 12.0))
            self.wire((x, ym + 12.0), (x, y2))
            self.stroke([(x - 4, ym - 12), (x + 4, ym - 12), (x + 4, ym + 12), (x - 4, ym + 12)], closed=True)
        else:
            step = (y2 - y1) / 6.0
            pts = [(x, y1)] + [(x + (4.0 if i % 2 == 0 else -4.0), y1 + (i + 0.5) * step) for i in range(6)] + [(x, y2)]
            self.stroke(pts)
        if label:
            self.label(label, (x + 14.0, (y1 + y2) / 2.0))

    def cap_h(self, x1, x2, y, *, label=None):
        xm = (x1 + x2) / 2.0
        self.wire((x1, y), (xm - 1.8, y))
        self.wire((xm + 1.8, y), (x2, y))
        self.stroke([(xm - 1.8, y - 7.5), (xm - 1.8, y + 7.5)])
        self.stroke([(xm + 1.8, y - 7.5), (xm + 1.8, y + 7.5)])
        if label:
            self.label(label, (xm, y + 13.0))

    def cap_v(self, x, y1, y2, *, label=None):
        ym = (y1 + y2) / 2.0
        self.wire((x, y1), (x, ym - 1.8))
        self.wire((x, ym + 1.8), (x, y2))
        self.stroke([(x - 7.5, ym - 1.8), (x + 7.5, ym - 1.8)])
        self.stroke([(x - 7.5, ym + 1.8), (x + 7.5, ym + 1.8)])
        if label:
            self.label(label, (x + 15.0, ym))

    def gnd(self, x, y, stem_dy=12.0):
        self.wire((x, y + stem_dy), (x, y))
        self.stroke([(x - 8.0, y), (x + 8.0, y)])
        self.stroke([(x - 5.2, y - 3.2), (x + 5.2, y - 3.2)])
        self.stroke([(x - 2.4, y - 6.4), (x + 2.4, y - 6.4)])

    def open_tri(self, x, y, *, pointing_up=True, stem_len=14.0, half_w=6.2, height=7.0, label=None):
        s = 1.0 if pointing_up else -1.0
        tri = [(x - half_w, y), (x + half_w, y), (x, y + height * s)]
        self.stroke(tri, closed=True, filled=True, stroked=False, fill=(255, 255, 255, 255))
        self.stroke(tri, closed=True, filled=False, stroked=True)
        self.wire((x, y), (x, y - stem_len * s))
        if label:
            self.label(label, (x + 13.0, y + 4.5 * s))

    def ac_v(self, x, y1, y2, radius=10.5):
        ym = (y1 + y2) / 2.0
        self.circle((x, ym), radius, filled=False, stroked=True)
        sine = [
            (x - radius * 0.55 + radius * 1.1 * i / 12.0, ym + radius * 0.35 * math.sin(2.0 * math.pi * i / 12.0))
            for i in range(13)
        ]
        self.stroke(sine, closed=False, curved=True, stroked=True)
        self.wire((x, y1), (x, ym - radius))
        self.wire((x, ym + radius), (x, y2))

    def diode(self, p_a, p_c, *, half_w=6.8, body_len=13.0):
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
        self.stroke(tri, closed=True, filled=True, stroked=False, fill=(0, 0, 0, 255))
        self.stroke(tri, closed=True, filled=False, stroked=True)
        self.stroke([(apex[0] + nx * half_w, apex[1] + ny * half_w), (apex[0] - nx * half_w, apex[1] - ny * half_w)])
        self.wire(p_a, base)
        self.wire(apex, p_c)

    def mos(self, cx, cy, *, is_pmos=False, tie_bulk=True, flip_h=False, flip_v=False, gate_gap=1.6):
        sx = -1.0 if flip_h else 1.0
        sy = -1.0 if flip_v else 1.0

        def lp(dx, dy):
            return (cx + sx * dx, cy + sy * dy)

        y_d, y_b, y_s = 6.0, 0.0, -6.0
        for yc in (y_d, y_b, y_s):
            self.stroke([lp(0.0, yc - 1.8), lp(0.0, yc + 1.8)])
        gx = -gate_gap
        g_pin = lp(-15.0, y_s)
        self.stroke([g_pin, lp(gx, y_s), lp(gx, y_d)])
        out_x = 7.5
        d_pin, s_pin = lp(out_x, 16.0), lp(out_x, -16.0)
        self.stroke([lp(0.0, y_d), lp(out_x, y_d), d_pin])
        self.stroke([lp(0.0, y_s), lp(out_x, y_s), s_pin])
        if tie_bulk:
            self.stroke([lp(out_x, y_s), lp(out_x, y_b), lp(0.0, y_b)])
            b_pin = s_pin
        else:
            b_pin = lp(16.0, y_b)
            self.stroke([lp(0.0, y_b), b_pin])
        if not is_pmos:
            tri = [lp(5.8, y_b - 1.6), lp(2.4, y_b), lp(5.8, y_b + 1.6)]
        else:
            tri = [lp(2.4, y_b - 1.6), lp(5.8, y_b), lp(2.4, y_b + 1.6)]
        self.stroke(tri, closed=True, filled=True, stroked=False, fill=(0, 0, 0, 255))
        self.stroke(tri, closed=True, filled=False, stroked=True)
        return {"g": g_pin, "d": d_pin, "s": s_pin, "b": b_pin}

    def dart(self, start, tip):
        dx, dy = tip[0] - start[0], tip[1] - start[1]
        d = math.hypot(dx, dy)
        ux, uy = dx / d, dy / d
        nx, ny = -uy, ux
        base = (tip[0] - ux * 9.0, tip[1] - uy * 9.0)
        self.wire(start, base)
        tri = [(base[0] + nx * 3.0, base[1] + ny * 3.0), tip, (base[0] - nx * 3.0, base[1] - ny * 3.0)]
        self.stroke(tri, closed=True, filled=True, stroked=False, fill=(0, 0, 0, 255))

    def build(self, *, shuffle=False):
        strokes = list(self.strokes)
        if shuffle:
            strokes = list(reversed(strokes))
            for idx, s in enumerate(strokes):
                ns = dict(s)
                ns["id"] = idx
                strokes[idx] = ns
        return {
            "width": float(self.page_size[0]),
            "height": float(self.page_size[1]),
            "strokes": strokes,
            "labels": list(self.labels),
            "images": [],
        }


def _ref(comps):
    out = []
    for cid, kind, pins, model in comps:
        entry = {"id": cid, "kind": kind, "pins": [{"name": n, "net": net} for n, net in pins], "value": model or "?"}
        if model:
            entry["model"] = model
        out.append(entry)
    return {"schema": "scopesense.circuit_graph/1", "components": out, "nets": []}


# ---------------------------------------------------------------------------
# 10 Independent Topologies


def _t01_rc_inline(b):
    b.ac_v(-70, 0, 56)
    b.gnd(-70, -12, stem_dy=12)
    b.wire((-70, 56), (-41.3, 56))
    b.circle((-38, 56), 1.7, filled=True, stroked=True, fill=(255, 255, 255, 255))
    b.wire((-34.7, 56), (-20, 56))
    b.res_h(-20, 20, 56, label="R1")
    b.wire((20, 56), (46.7, 56))
    b.circle((50, 56), 1.7, filled=True, stroked=True, fill=(255, 255, 255, 255))
    b.wire((53.3, 56), (75, 56))
    b.cap_v(75, 0, 56, label="C1")
    b.gnd(75, -12, stem_dy=12)
    b.wire((75, 56), (98, 56))
    b.circle((99.7, 56), 1.7, filled=True, stroked=True, fill=(255, 255, 255, 255))
    return _ref([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("R1", "R", [("a", "IN"), ("b", "OUT")], None),
        ("C1", "C", [("a", "OUT"), ("b", "0")], None),
    ])


def _t02_diode_bridge_45(b):
    b.ac_v(-92, -20, 20)
    b.wire((-92, 20), (-92, 64), (0, 64), (0, 50))
    b.wire((-92, -20), (-92, -64), (0, -64), (0, -50))
    b.diode((-48.8, 1.2), (-1.2, 48.8))
    b.diode((1.2, 48.8), (48.8, 1.2))
    b.diode((-48.8, -1.2), (-1.2, -48.8))
    b.diode((1.2, -48.8), (48.8, -1.2))
    for vx, vy in [(-50, 0), (0, 50), (50, 0), (0, -50)]:
        b.circle((vx, vy), 2.6, filled=True, stroked=True, fill=(0, 0, 0, 255))
    b.wire((-50, 0), (-66, 0), (-66, -84), (92, -84))
    b.gnd(76, -96, stem_dy=12)
    b.wire((50, 0), (92, 0))
    b.res_v(92, -84, 0, label="RL")
    return _ref([
        ("V1", "V", [("a", "A"), ("b", "B")], None),
        ("D1", "D", [("a", "0"), ("b", "A")], "DGEN"),
        ("D2", "D", [("a", "A"), ("b", "OUT")], "DGEN"),
        ("D3", "D", [("a", "0"), ("b", "B")], "DGEN"),
        ("D4", "D", [("a", "B"), ("b", "OUT")], "DGEN"),
        ("RL", "R", [("a", "OUT"), ("b", "0")], None),
    ])


def _t03_broken_nmos_cs(b):
    m = b.mos(0, 0, is_pmos=False)
    b.wire(m["g"], (-46, m["g"][1]))
    b.ac_v(-46, -48, m["g"][1])
    b.gnd(-46, -60, stem_dy=12)
    b.res_v(m["d"][0], m["d"][1], 56, label="RD")
    b.open_tri(m["d"][0], 70, pointing_up=True, stem_len=14, label="VDD")
    b.res_v(m["s"][0], -56, m["s"][1], label="RS")
    b.gnd(m["s"][0], -68, stem_dy=12)
    b.wire((m["d"][0], m["d"][1]), (48, m["d"][1]))
    b.cap_v(48, -28, m["d"][1], label="CL")
    b.gnd(48, -40, stem_dy=12)
    return _ref([
        ("V1", "V", [("a", "G"), ("b", "0")], None),
        ("VDD", "V", [("a", "VDD"), ("b", "0")], None),
        ("M1", "M", [("d", "D"), ("g", "G"), ("s", "S"), ("b", "S")], "MN"),
        ("RD", "R", [("a", "D"), ("b", "VDD")], None),
        ("RS", "R", [("a", "S"), ("b", "0")], None),
        ("CL", "C", [("a", "D"), ("b", "0")], None),
    ])


def _t04_cmos_inverter(b):
    pm = b.mos(0, 50, is_pmos=True, flip_v=True)
    nm = b.mos(0, 0, is_pmos=False, flip_v=False)
    b.wire(pm["d"], nm["d"])
    b.wire((pm["d"][0], 25), (52, 25))
    b.res_v(52, -28, 25, label="RL")
    b.gnd(52, -40, stem_dy=12)
    b.open_tri(pm["s"][0], pm["s"][1] + 14, pointing_up=True, stem_len=14, label="VDD")
    b.gnd(nm["s"][0], nm["s"][1] - 12, stem_dy=12)
    b.wire(pm["g"], nm["g"])
    b.wire(nm["g"], (-52, nm["g"][1]))
    b.ac_v(-52, -28, nm["g"][1])
    b.gnd(-52, -40, stem_dy=12)
    return _ref([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("VDD", "V", [("a", "VDD"), ("b", "0")], None),
        ("M1", "M", [("d", "OUT"), ("g", "IN"), ("s", "0"), ("b", "0")], "MN"),
        ("M2", "M", [("d", "OUT"), ("g", "IN"), ("s", "VDD"), ("b", "VDD")], "MP"),
        ("RL", "R", [("a", "OUT"), ("b", "0")], None),
    ])


def _t05_four_term_nmos(b):
    m = b.mos(0, 0, is_pmos=False, tie_bulk=False)
    b.wire(m["g"], (-45, m["g"][1]))
    b.ac_v(-45, -46, m["g"][1])
    b.gnd(-45, -58, stem_dy=12)
    b.res_v(m["d"][0], m["d"][1], 56, label="RD")
    b.open_tri(m["d"][0], 70, pointing_up=True, stem_len=14, label="VDD")
    b.res_v(m["s"][0], -56, m["s"][1], label="RS")
    b.gnd(m["s"][0], -68, stem_dy=12)
    b.wire(m["b"], (42, m["b"][1]), (42, -32))
    b.open_tri(42, -46, pointing_up=False, stem_len=14, label="VEE")
    return _ref([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("VDD", "V", [("a", "VDD"), ("b", "0")], None),
        ("VEE", "V", [("a", "VEE"), ("b", "0")], None),
        ("M1", "M", [("d", "D"), ("g", "IN"), ("s", "S"), ("b", "VEE")], "MN"),
        ("RD", "R", [("a", "D"), ("b", "VDD")], None),
        ("RS", "R", [("a", "S"), ("b", "0")], None),
    ])


def _t06_nmos_mirror(b):
    m1 = b.mos(-38, 0, is_pmos=False, flip_h=True)
    m2 = b.mos(38, 0, is_pmos=False, flip_h=False)
    b.wire(m1["g"], m2["g"])
    b.wire((0, m1["g"][1]), (0, 26), (m1["d"][0], 26), m1["d"])
    b.circle((0, m1["g"][1]), 2.2, filled=True, stroked=True, fill=(0, 0, 0, 255))
    b.res_v(m1["d"][0], 26, 66, label="Rref")
    b.open_tri(m1["d"][0], 80, pointing_up=True, stem_len=14, label="VDD")
    b.res_v(m2["d"][0], m2["d"][1], 66, label="RL")
    b.open_tri(m2["d"][0], 80, pointing_up=True, stem_len=14, label="VDD")
    b.gnd(m1["s"][0], m1["s"][1] - 12, stem_dy=12)
    b.gnd(m2["s"][0], m2["s"][1] - 12, stem_dy=12)
    return _ref([
        ("VDD", "V", [("a", "VDD"), ("b", "0")], None),
        ("M1", "M", [("d", "G"), ("g", "G"), ("s", "0"), ("b", "0")], "MN"),
        ("M2", "M", [("d", "OUT"), ("g", "G"), ("s", "0"), ("b", "0")], "MN"),
        ("Rref", "R", [("a", "VDD"), ("b", "G")], None),
        ("RL", "R", [("a", "VDD"), ("b", "OUT")], None),
    ])


def _t07_antiparallel_limiter(b):
    b.ac_v(-75, 0, 50)
    b.gnd(-75, -12, stem_dy=12)
    b.res_h(-75, -25, 50, label="R1")
    b.wire((-25, 50), (80, 50))
    b.diode((10, 50), (10, 0))
    b.diode((40, 0), (40, 50))
    b.gnd(10, -12, stem_dy=12)
    b.gnd(40, -12, stem_dy=12)
    b.res_v(80, 0, 50, label="RL")
    b.gnd(80, -12, stem_dy=12)
    return _ref([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("R1", "R", [("a", "IN"), ("b", "OUT")], None),
        ("D1", "D", [("a", "OUT"), ("b", "0")], "DGEN"),
        ("D2", "D", [("a", "0"), ("b", "OUT")], "DGEN"),
        ("RL", "R", [("a", "OUT"), ("b", "0")], None),
    ])


def _t08_box_res_supply_darts(b):
    b.ac_v(-65, 0, 50)
    b.open_tri(-65, -14, pointing_up=False, stem_len=14)  # unlabeled open-triangle ground
    b.res_h(-65, -15, 50, label="R1", box=True)
    b.wire((-15, 50), (35, 50))
    b.res_v(35, 50, 96, label="R2", box=True)
    b.open_tri(35, 110, pointing_up=True, stem_len=14, label="VCC")
    b.res_v(35, 0, 50, label="R3", box=True)
    b.gnd(35, -12, stem_dy=12)
    b.dart((-82, 58), (-82, 82))
    b.dart((60, 58), (60, 82))
    return _ref([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("VCC", "V", [("a", "VCC"), ("b", "0")], None),
        ("R1", "R", [("a", "IN"), ("b", "MID")], None),
        ("R2", "R", [("a", "MID"), ("b", "VCC")], None),
        ("R3", "R", [("a", "MID"), ("b", "0")], None),
    ])


def _t09_two_stage_cs_cd(b):
    m1 = b.mos(-45, 0, is_pmos=False)
    m2 = b.mos(60, 0, is_pmos=False)
    b.wire(m1["g"], (-92, m1["g"][1]))
    b.ac_v(-92, -48, m1["g"][1])
    b.gnd(-92, -60, stem_dy=12)
    b.wire(m1["d"], (m1["d"][0], 26))
    b.res_v(m1["d"][0], 26, 62, label="RD1")
    b.open_tri(m1["d"][0], 76, pointing_up=True, stem_len=14, label="VDD")
    b.res_v(m1["s"][0], -50, m1["s"][1], label="RS1")
    b.gnd(m1["s"][0], -62, stem_dy=12)
    b.wire((m1["d"][0], 22), (-12, 22))
    b.cap_h(-12, 20, 22, label="C2")
    b.wire((20, 22), (32, 22), (32, m2["g"][1]), m2["g"])
    b.res_v(32, -50, m2["g"][1], label="RG2")
    b.gnd(32, -62, stem_dy=12)
    b.open_tri(m2["d"][0], m2["d"][1] + 22, pointing_up=True, stem_len=22, label="VDD")
    b.res_v(m2["s"][0], -50, m2["s"][1], label="RS2")
    b.gnd(m2["s"][0], -62, stem_dy=12)
    return _ref([
        ("V1", "V", [("a", "G1"), ("b", "0")], None),
        ("VDD", "V", [("a", "VDD"), ("b", "0")], None),
        ("M1", "M", [("d", "D1"), ("g", "G1"), ("s", "S1"), ("b", "S1")], "MN"),
        ("RD1", "R", [("a", "D1"), ("b", "VDD")], None),
        ("RS1", "R", [("a", "S1"), ("b", "0")], None),
        ("C2", "C", [("a", "D1"), ("b", "G2")], None),
        ("RG2", "R", [("a", "G2"), ("b", "0")], None),
        ("M2", "M", [("d", "VDD"), ("g", "G2"), ("s", "S2"), ("b", "S2")], "MN"),
        ("RS2", "R", [("a", "S2"), ("b", "0")], None),
    ])


def _t10_diode_clamp_mos_overshoot(b):
    b.ac_v(-90, -20, 40)
    b.gnd(-90, -32, stem_dy=12)
    b.res_h(-90, -45, 40, label="Rin")
    b.wire((-45, 40), (20, 40))
    b.diode((18.8, 41.2), (-13.8, 73.8))
    b.circle((20, 40), 2.4, filled=True, stroked=True, fill=(0, 0, 0, 255))
    b.circle((-15, 75), 2.4, filled=True, stroked=True, fill=(0, 0, 0, 255))
    b.open_tri(-15, 89, pointing_up=True, stem_len=14, label="VDD")
    m = b.mos(42, 46, is_pmos=False)
    b.wire((20, 40), m["g"])
    b.res_v(m["d"][0], m["d"][1], 92, label="RD")
    b.open_tri(m["d"][0], 106, pointing_up=True, stem_len=14, label="VDD")
    b.gnd(m["s"][0], m["s"][1] - 12, stem_dy=12)
    b.cap_v(0, -6, 28, label="Cg")
    b.wire((0, 28), (0, 40.9))  # 0.9pt T-overshoot
    b.gnd(0, -18, stem_dy=12)
    return _ref([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("VDD", "V", [("a", "VDD"), ("b", "0")], None),
        ("Rin", "R", [("a", "IN"), ("b", "G")], None),
        ("D1", "D", [("a", "G"), ("b", "VDD")], "DGEN"),
        ("Cg", "C", [("a", "G"), ("b", "0")], None),
        ("M1", "M", [("d", "D"), ("g", "G"), ("s", "0"), ("b", "0")], "MN"),
        ("RD", "R", [("a", "D"), ("b", "VDD")], None),
    ])


TOPOLOGIES = [
    ("t01_rc_inline", _t01_rc_inline),
    ("t02_diode_bridge_45", _t02_diode_bridge_45),
    ("t03_broken_nmos_cs", _t03_broken_nmos_cs),
    ("t04_cmos_inverter", _t04_cmos_inverter),
    ("t05_four_term_nmos", _t05_four_term_nmos),
    ("t06_nmos_mirror", _t06_nmos_mirror),
    ("t07_antiparallel_limiter", _t07_antiparallel_limiter),
    ("t08_box_res_supply_darts", _t08_box_res_supply_darts),
    ("t09_two_stage_cs_cd", _t09_two_stage_cs_cd),
    ("t10_diode_clamp_mos_overshoot", _t10_diode_clamp_mos_overshoot),
]


def _build_108_recipes():
    """Return 108 deterministic metamorphic recipes covering all 10 single-page axes."""
    recipes = []
    # 1. Pure isotropic scale x rotation x mirror grid: 9 scales x 8 orient = 72 recipes
    scales = [0.40, 0.50, 0.65, 0.85, 1.00, 1.25, 1.60, 2.00, 2.50]
    orients = [
        (0, False, False),
        (90, False, False),
        (180, False, False),
        (270, False, False),
        (0, True, False),
        (90, True, False),
        (0, False, True),
        (180, True, True),
    ]
    for si, s in enumerate(scales):
        for oi, (rot, mx, my) in enumerate(orients):
            page_sz = (max(420.0, 700.0 * s), max(420.0, 700.0 * s))
            origin = (page_sz[0] * (0.42 + 0.04 * (oi % 3)), page_sz[1] * (0.44 + 0.04 * (si % 3)))
            recipes.append(
                {
                    "tag": f"iso_{s:.2f}_r{rot}_m{int(mx)}{int(my)}",
                    "group": f"scale_{s:.2f}",
                    "sx": s,
                    "sy": s,
                    "rot_deg": rot,
                    "mirror_x": mx,
                    "mirror_y": my,
                    "origin": origin,
                    "page_size": page_sz,
                    "stroke_width": 1.0 * s,
                    "fragment": False,
                    "reverse": (si + oi) % 2 == 1,
                    "duplicate": False,
                    "shuffle": (si + oi) % 3 == 0,
                }
            )
    # 2. Stroke width sweep across scales: 12 recipes
    for sw_i, (s, sw) in enumerate(
        [
            (0.5, 0.2), (0.5, 1.4), (0.85, 0.25), (0.85, 2.2),
            (1.0, 0.2), (1.0, 0.6), (1.0, 1.8), (1.0, 2.8),
            (1.5, 0.3), (1.5, 2.6), (2.2, 0.4), (2.2, 2.8),
        ]
    ):
        recipes.append(
            {
                "tag": f"width_{s:.2f}_w{sw:.2f}",
                "group": "stroke_width",
                "sx": s,
                "sy": s,
                "rot_deg": (sw_i * 90) % 360,
                "mirror_x": False,
                "mirror_y": False,
                "origin": (500.0 * max(1.0, s), 500.0 * max(1.0, s)),
                "page_size": (1000.0 * max(1.0, s), 1000.0 * max(1.0, s)),
                "stroke_width": sw,
                "fragment": False,
                "reverse": sw_i % 2 == 1,
                "duplicate": False,
                "shuffle": False,
            }
        )
    # 3. Non-uniform (anisotropic) scaling: 8 recipes
    for ai, (sx, sy, rot) in enumerate(
        [
            (1.30, 0.85, 0), (0.85, 1.30, 0), (1.40, 0.90, 90), (0.80, 1.25, 180),
            (0.65, 0.95, 0), (1.80, 1.25, 0), (1.25, 1.75, 270), (0.55, 0.80, 90),
        ]
    ):
        recipes.append(
            {
                "tag": f"aniso_{sx:.2f}x{sy:.2f}_r{rot}",
                "group": "anisotropic",
                "sx": sx,
                "sy": sy,
                "rot_deg": rot,
                "mirror_x": ai % 2 == 1,
                "mirror_y": False,
                "origin": (600.0, 600.0),
                "page_size": (1400.0, 1400.0),
                "stroke_width": 1.0,
                "fragment": False,
                "reverse": ai % 2 == 0,
                "duplicate": False,
                "shuffle": True,
            }
        )
    # 4. Variable page dimensions + translation: 6 recipes
    for pi, (s, pw, ph, ox, oy) in enumerate(
        [
            (0.45, 340, 340, 170, 170),
            (0.60, 2000, 1400, 260, 260),
            (1.00, 2400, 1800, 1850, 1300),
            (1.35, 1600, 1200, 420, 780),
            (1.80, 2200, 1600, 1200, 820),
            (2.30, 2400, 2400, 1200, 1200),
        ]
    ):
        recipes.append(
            {
                "tag": f"page_{s:.2f}_{pw}x{ph}",
                "group": "page_and_translation",
                "sx": s,
                "sy": s,
                "rot_deg": (pi * 90) % 360,
                "mirror_x": False,
                "mirror_y": False,
                "origin": (float(ox), float(oy)),
                "page_size": (float(pw), float(ph)),
                "stroke_width": 1.0 * s,
                "fragment": False,
                "reverse": False,
                "duplicate": False,
                "shuffle": False,
            }
        )
    # 5. Fragmented paths + overlapping duplicate wires + reversed order across scales: 10 recipes
    for fi, (s, frag, dup) in enumerate(
        [
            (0.45, True, False), (0.65, True, True), (0.85, False, True),
            (1.00, True, False), (1.00, True, True), (1.25, True, False),
            (1.50, True, True), (1.85, False, True), (2.10, True, False), (2.40, True, True),
        ]
    ):
        recipes.append(
            {
                "tag": f"fragdup_{s:.2f}_f{int(frag)}d{int(dup)}",
                "group": "fragmented_and_duplicate",
                "sx": s,
                "sy": s,
                "rot_deg": (fi * 90) % 360,
                "mirror_x": fi % 2 == 1,
                "mirror_y": False,
                "origin": (550.0 * max(1.0, s), 550.0 * max(1.0, s)),
                "page_size": (1100.0 * max(1.0, s), 1100.0 * max(1.0, s)),
                "stroke_width": 1.0 * s,
                "fragment": frag,
                "reverse": True,
                "duplicate": dup,
                "shuffle": True,
            }
        )
    assert len(recipes) == 108, len(recipes)
    return recipes


def _run_mixed_scale_pages(gd):
    """Run 30 mixed-scale multi-figure pages (60 figures total)."""
    pairs = [
        (0.45, 1.60), (0.50, 2.00), (0.60, 2.40), (0.55, 1.40), (0.70, 2.20),
        (0.45, 1.25), (0.65, 1.85), (0.50, 1.50), (0.80, 2.30), (0.55, 1.90),
    ]
    exact_pages = 0
    exact_figs = 0
    total_figs = 0
    wrong_conf = 0
    runtimes = []
    failures = []
    for idx in range(30):
        s_a, s_b = pairs[idx % len(pairs)]
        name_a, fn_a = TOPOLOGIES[(idx * 2) % len(TOPOLOGIES)]
        name_b, fn_b = TOPOLOGIES[(idx * 2 + 3) % len(TOPOLOGIES)]
        b_a = _Builder(sx=s_a, origin=(260.0, 950.0), page_size=(2200.0, 1400.0), stroke_width=s_a)
        b_b = _Builder(sx=s_b, origin=(1320.0, 620.0), page_size=(2200.0, 1400.0), stroke_width=s_b)
        ref_a = fn_a(b_a)
        ref_b = fn_b(b_b)
        strokes = list(b_a.strokes)
        off = len(strokes)
        for s in b_b.strokes:
            ns = dict(s)
            ns["id"] = off + s["id"]
            strokes.append(ns)
        geom = {
            "width": 2200.0,
            "height": 1400.0,
            "strokes": strokes,
            "labels": [*b_a.labels, *b_b.labels],
            "images": [],
        }
        t0 = time.perf_counter()
        traced, _ = vector_engine.trace_geometry(geom, 1)
        runtimes.append(time.perf_counter() - t0)
        total_figs += 2
        if len(traced) != 2:
            failures.append(f"mixed_{idx}({name_a}@{s_a}+{name_b}@{s_b}): got {len(traced)} figs")
            continue
        # Best assignment between (ref_a, ref_b) and (traced[0], traced[1]).
        d00 = vcb._compare_graphs(ref_a, traced[0]["graph"], gd)["exact"]
        d11 = vcb._compare_graphs(ref_b, traced[1]["graph"], gd)["exact"]
        d01 = vcb._compare_graphs(ref_a, traced[1]["graph"], gd)["exact"]
        d10 = vcb._compare_graphs(ref_b, traced[0]["graph"], gd)["exact"]
        matched = max(int(d00) + int(d11), int(d01) + int(d10))
        exact_figs += matched
        if matched == 2:
            exact_pages += 1
        else:
            failures.append(f"mixed_{idx}({name_a}@{s_a}+{name_b}@{s_b}): matched {matched}/2")
            for tr in traced:
                g = tr["graph"]
                if not g.get("unknowns") and not g.get("warnings") and float(g.get("confidence", 0)) >= 0.75:
                    wrong_conf += 1
    return {
        "pages": 30,
        "exact_pages": exact_pages,
        "figures": total_figs,
        "exact_figures": exact_figs,
        "wrong_confident": wrong_conf,
        "mean_s": round(statistics.mean(runtimes), 5),
        "failures": failures[:10],
    }


def _run_nested_pdf_suite(gd):
    """Run 40 real ReportLab PDF round-trips with nested Form XObject transforms."""
    ref = _ref([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("R1", "R", [("a", "IN"), ("b", "MID")], None),
        ("D1", "D", [("a", "MID"), ("b", "0")], "DGEN"),
    ])
    configs = []
    for s in (0.45, 0.65, 0.85, 1.0, 1.25, 1.6, 2.0, 2.4):
        for rot in (0, 90, 180, 270):
            configs.append((s, s, rot, 1.0))
    for sx, sy, rot, lw in [
        (1.30, 0.85, 0, 1.0), (0.85, 1.30, 0, 1.0), (1.35, 0.90, 90, 0.5),
        (0.75, 1.20, 180, 1.5), (0.55, 0.55, 0, 0.3), (1.85, 1.85, 0, 2.4),
        (1.00, 1.00, 0, 0.25), (1.00, 1.00, 90, 2.6),
    ]:
        configs.append((sx, sy, rot, lw))
    assert len(configs) == 40

    exact = 0
    runtimes = []
    failures = []
    for idx, (sx, sy, rot, lw) in enumerate(configs):
        buf = io.BytesIO()
        pw = max(612.0, 500.0 * max(sx, sy))
        ph = max(792.0, 500.0 * max(sx, sy))
        c = canvas.Canvas(buf, pagesize=(pw, ph))
        c.beginForm(f"nested_{idx}")
        c.setLineWidth(lw)
        # AC source
        c.circle(0, 25, 10.5, stroke=1, fill=0)
        p = c.beginPath()
        p.moveTo(-5.5, 25)
        p.curveTo(-2.5, 30.5, -0.5, 30.5, 0, 25)
        p.curveTo(0.5, 19.5, 2.5, 19.5, 5.5, 25)
        c.drawPath(p, stroke=1, fill=0)
        c.line(0, 0, 0, 14.5)
        c.line(0, 35.5, 0, 50)
        c.line(0, 0, 0, -12)
        c.line(-8, -12, 8, -12)
        c.line(-5.2, -15.2, 5.2, -15.2)
        c.line(-2.4, -18.4, 2.4, -18.4)
        # Series zigzag R1
        c.line(0, 50, 20, 50)
        rp = c.beginPath()
        rp.moveTo(20, 50)
        for i in range(6):
            rp.lineTo(20 + (i + 0.5) * 40 / 6.0, 50 + (4 if i % 2 == 0 else -4))
        rp.lineTo(60, 50)
        c.drawPath(rp, stroke=1, fill=0)
        c.line(60, 50, 82, 50)
        # Inline white binding post
        c.setFillColorRGB(1, 1, 1)
        c.circle(85, 50, 1.7, stroke=1, fill=1)
        c.line(88, 50, 110, 50)
        # Shunt diode D1 to ground
        c.line(110, 50, 110, 32)
        c.setFillColorRGB(0, 0, 0)
        dp = c.beginPath()
        dp.moveTo(103, 32)
        dp.lineTo(117, 32)
        dp.lineTo(110, 18)
        dp.close()
        c.drawPath(dp, stroke=1, fill=1)
        c.line(103, 18, 117, 18)
        c.line(110, 18, 110, -12)
        c.line(102, -12, 118, -12)
        c.line(104.8, -15.2, 115.2, -15.2)
        c.line(107.6, -18.4, 112.4, -18.4)
        c.endForm()

        c.saveState()
        c.translate(pw * 0.5, ph * 0.5)
        c.scale(sx, sy)
        c.rotate(rot)
        c.doForm(f"nested_{idx}")
        c.restoreState()
        c.showPage()
        c.save()

        t0 = time.perf_counter()
        traced, _ = vector_engine.trace_page(buf.getvalue(), 1)
        runtimes.append(time.perf_counter() - t0)
        ok = len(traced) == 1 and vcb._compare_graphs(ref, traced[0]["graph"], gd)["exact"]
        if ok:
            exact += 1
        else:
            failures.append(f"pdf_{idx}(sx={sx},sy={sy},rot={rot},lw={lw}): n={len(traced)}")
    return {
        "pdfs": len(configs),
        "exact": exact,
        "mean_s": round(statistics.mean(runtimes), 5),
        "failures": failures[:10],
    }


def _run_adversarial_suite(gd):
    """Run 40 adversarial trap variations across scales [0.45, 0.65, 1.0, 1.5, 2.3]."""
    scales = [0.45, 0.65, 1.0, 1.5, 2.3]
    exact = 0
    false_shorts = 0
    total = 0
    runtimes = []
    failures = []
    for s in scales:
        for rot in (0, 90, 180, 270):
            for dup in (False, True):
                total += 1
                b = _Builder(
                    sx=s,
                    rot_deg=rot,
                    origin=(500.0 * max(1.0, s), 500.0 * max(1.0, s)),
                    page_size=(1100.0 * max(1.0, s), 1100.0 * max(1.0, s)),
                    stroke_width=1.0 * s,
                    duplicate=dup,
                    reverse=dup,
                )
                # Tight 1.2pt gate-channel MOSFET + compact VDD triangle + twin open circles
                # + tight parallel bus + decorative dot + close antiparallel diodes
                m = b.mos(0, 0, is_pmos=False, gate_gap=1.2)
                b.wire(m["g"], (-50, m["g"][1]))
                b.ac_v(-50, -50, m["g"][1])
                b.gnd(-50, -62, stem_dy=12)
                b.res_v(m["d"][0], m["d"][1], 56, label="RD")
                b.open_tri(m["d"][0], 70, pointing_up=True, stem_len=14, half_w=3.8, height=5.0, label="VDD")
                b.gnd(m["s"][0], m["s"][1] - 12, stem_dy=12)
                # Parallel unconnected wire 4.0pt above gate with twin open circles
                b.wire((-50, m["g"][1] + 4.0), (-26.5, m["g"][1] + 4.0))
                b.circle((-25.0, m["g"][1] + 4.0), 1.4, filled=False, stroked=True)
                b.circle((-18.5, m["g"][1] + 4.0), 1.4, filled=False, stroked=True)
                b.wire((-17.0, m["g"][1] + 4.0), (50, m["g"][1] + 4.0))
                b.res_v(50, -35, m["g"][1] + 4.0, label="Ropen")
                b.gnd(50, -47, stem_dy=12)
                # Real dot + off-wire decorative dot + close antiparallel diodes
                b.wire((m["d"][0], m["d"][1]), (62, m["d"][1]))
                b.circle((35, m["d"][1]), 2.0, filled=True, stroked=True, fill=(0, 0, 0, 255))
                b.circle((35, m["d"][1] - 3.2), 1.8, filled=True, stroked=True, fill=(0, 0, 0, 255))
                b.wire((62, m["d"][1]), (62, m["d"][1] + 12))
                b.wire((62, m["d"][1]), (62, m["d"][1] - 12))
                b.diode((62, m["d"][1] + 12), (105, m["d"][1] + 12))
                b.diode((105, m["d"][1] - 12), (62, m["d"][1] - 12))
                b.wire((105, m["d"][1] + 12), (105, m["d"][1] - 12))
                b.res_v(105, -26, m["d"][1] - 12, label="RL")
                b.gnd(105, -38, stem_dy=12)

                ref = _ref([
                    ("V1", "V", [("a", "G"), ("b", "0")], None),
                    ("VDD", "V", [("a", "VDD"), ("b", "0")], None),
                    ("M1", "M", [("d", "D"), ("g", "G"), ("s", "0"), ("b", "0")], "MN"),
                    ("RD", "R", [("a", "D"), ("b", "VDD")], None),
                    ("D1", "D", [("a", "D"), ("b", "OUT")], "DGEN"),
                    ("D2", "D", [("a", "OUT"), ("b", "D")], "DGEN"),
                    ("RL", "R", [("a", "OUT"), ("b", "0")], None),
                    ("Ropen", "R", [("a", "OPEN"), ("b", "0")], None),
                ])
                t0 = time.perf_counter()
                traced, _ = vector_engine.trace_geometry(b.build(shuffle=dup), 1)
                runtimes.append(time.perf_counter() - t0)
                if len(traced) == 1:
                    diff = vcb._compare_graphs(ref, traced[0]["graph"], gd)
                    if diff["exact"]:
                        exact += 1
                    else:
                        failures.append(f"adv_s{s}_r{rot}_d{int(dup)}")
                        # Check if Ropen was falsely shorted to G or D.
                        by_id = {c["id"]: {p["net"] for p in c["pins"]} for c in traced[0]["graph"]["components"]}
                        mos = [c for c in traced[0]["graph"]["components"] if c["kind"] == "M"]
                        if mos and "Ropen" in by_id:
                            mp = {p["name"]: p["net"] for p in mos[0]["pins"]}
                            if mp["g"] in by_id["Ropen"] or mp["d"] in by_id["Ropen"]:
                                false_shorts += 1
                else:
                    failures.append(f"adv_s{s}_r{rot}_d{int(dup)}: n={len(traced)}")
    return {
        "variations": total,
        "exact": exact,
        "false_shorts": false_shorts,
        "mean_s": round(statistics.mean(runtimes), 5),
        "failures": failures[:10],
    }


def run_benchmark(out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    recipes = _build_108_recipes()

    by_group = defaultdict(
        lambda: {
            "variations": 0,
            "exact": 0,
            "pin_matches": 0,
            "pin_total": 0,
            "net_matches": 0,
            "net_total": 0,
            "wrong_confident": 0,
            "single_pass": 0,
            "times": [],
        }
    )
    failures = []
    all_times = []
    total_exact = 0
    total_vars = 0
    total_pins = matched_pins = 0
    total_nets = matched_nets = 0
    total_wrong_conf = 0
    total_single_pass = 0

    t_start = time.perf_counter()
    with vcb._safe_matcher() as gd:
        for topo_name, topo_fn in TOPOLOGIES:
            for rec in recipes:
                total_vars += 1
                b = _Builder(
                    sx=rec["sx"],
                    sy=rec["sy"],
                    rot_deg=rec["rot_deg"],
                    mirror_x=rec["mirror_x"],
                    mirror_y=rec["mirror_y"],
                    origin=rec["origin"],
                    page_size=rec["page_size"],
                    stroke_width=rec["stroke_width"],
                    fragment=rec["fragment"],
                    reverse=rec["reverse"],
                    duplicate=rec["duplicate"],
                )
                ref = topo_fn(b)
                geom = b.build(shuffle=rec["shuffle"])
                t0 = time.perf_counter()
                traced, _ = vector_engine.trace_geometry(geom, 1)
                dt = time.perf_counter() - t0
                all_times.append(dt)
                grp = by_group[rec["group"]]
                grp["variations"] += 1
                grp["times"].append(dt)

                if len(traced) != 1:
                    failures.append(f"{topo_name}/{rec['tag']}: returned {len(traced)} figures")
                    continue
                g = traced[0]["graph"]
                sm = g.get("scale_normalization") or {}
                if sm.get("hypotheses_tested") == 1:
                    grp["single_pass"] += 1
                    total_single_pass += 1
                diff = vcb._compare_graphs(ref, g, gd)
                grp["pin_matches"] += diff["pin_matches"]
                grp["pin_total"] += diff["pin_total"]
                grp["net_matches"] += diff["net_matches"]
                grp["net_total"] += diff["net_total"]
                matched_pins += diff["pin_matches"]
                total_pins += diff["pin_total"]
                matched_nets += diff["net_matches"]
                total_nets += diff["net_total"]
                if diff["exact"]:
                    grp["exact"] += 1
                    total_exact += 1
                else:
                    failures.append(
                        f"{topo_name}/{rec['tag']}: c={diff['component_matched']}/{diff['component_expected']} "
                        f"p={diff['pin_matches']}/{diff['pin_total']} n={diff['net_matches']}/{diff['net_total']} "
                        f"s={sm.get('scale')} aniso={sm.get('anisotropy')}"
                    )
                    if not g.get("unknowns") and not g.get("warnings") and float(g.get("confidence", 0)) >= 0.75:
                        grp["wrong_confident"] += 1
                        total_wrong_conf += 1

        mixed = _run_mixed_scale_pages(gd)
        nested_pdfs = _run_nested_pdf_suite(gd)
        adversarial = _run_adversarial_suite(gd)

    total_runtime = time.perf_counter() - t_start
    group_summary = {}
    for gname, g in sorted(by_group.items()):
        group_summary[gname] = {
            "variations": g["variations"],
            "exact": g["exact"],
            "exact_rate": round(g["exact"] / max(g["variations"], 1), 4),
            "pin_accuracy": round(g["pin_matches"] / max(g["pin_total"], 1), 4),
            "net_accuracy": round(g["net_matches"] / max(g["net_total"], 1), 4),
            "wrong_confident": g["wrong_confident"],
            "single_pass_rate": round(g["single_pass"] / max(g["variations"], 1), 4),
            "mean_s": round(statistics.mean(g["times"]), 5),
        }

    report = {
        "metamorphic_single": {
            "variations": total_vars,
            "exact": total_exact,
            "exact_rate": round(total_exact / max(total_vars, 1), 4),
            "pin_accuracy": round(matched_pins / max(total_pins, 1), 4),
            "net_accuracy": round(matched_nets / max(total_nets, 1), 4),
            "wrong_confident": total_wrong_conf,
            "single_pass_rate": round(total_single_pass / max(total_vars, 1), 4),
            "mean_s": round(statistics.mean(all_times), 5),
            "by_group": group_summary,
            "failures": failures[:20],
        },
        "mixed_scale_pages": mixed,
        "nested_pdf_forms": nested_pdfs,
        "adversarial_traps": adversarial,
        "total_variations": total_vars + mixed["pages"] + nested_pdfs["pdfs"] + adversarial["variations"],
        "total_runtime_s": round(total_runtime, 2),
    }
    (out_dir / "invariance_results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(
        f"metamorphic_single: variations={total_vars} exact={total_exact}/{total_vars} "
        f"pin={report['metamorphic_single']['pin_accuracy']} net={report['metamorphic_single']['net_accuracy']} "
        f"single_pass={report['metamorphic_single']['single_pass_rate']} wrong_confident={total_wrong_conf} "
        f"mean_s={report['metamorphic_single']['mean_s']}"
    )
    print(
        f"mixed_scale_pages: pages={mixed['exact_pages']}/{mixed['pages']} "
        f"figs={mixed['exact_figures']}/{mixed['figures']} wrong_confident={mixed['wrong_confident']} mean_s={mixed['mean_s']}"
    )
    print(f"nested_pdf_forms: exact={nested_pdfs['exact']}/{nested_pdfs['pdfs']} mean_s={nested_pdfs['mean_s']}")
    print(
        f"adversarial_traps: exact={adversarial['exact']}/{adversarial['variations']} "
        f"false_shorts={adversarial['false_shorts']} mean_s={adversarial['mean_s']}"
    )
    print(f"TOTAL variations={report['total_variations']} runtime={report['total_runtime_s']}s")
    if failures:
        print("Sample failures:")
        for f in failures[:10]:
            print(" ", f)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default="tmp/neon-invariance")
    args = parser.parse_args()
    run_benchmark(args.out_dir)


if __name__ == "__main__":
    main()

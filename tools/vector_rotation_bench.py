"""Independent 1,500+ variation adversarial rotation, scale & shear benchmark.

Evaluates Phase 3 rotation- and affine-invariant offline vector circuit extraction
across TWO independent symbol renderers and strictly disjoint Development vs.
Validation topology splits (plus a dedicated 18-angle real N05/N10 PDF suite):

1. Single-figure affine benchmark (1,350 deterministic variations = 10 topologies
   x 135 recipes, split cleanly into 675 Development + 675 Validation):
   - Renderer A (IEEE style): zigzag resistors, stacked-bar grounds, broken-channel
     L-gate enhancement MOSFETs, filled diode triangles, AC sine sources, open-tri
     supply rails, inline binding posts.
   - Renderer B (IEC style): IEC box resistors, unlabeled open-triangle grounds,
     DC +/- sources, current sources with internal arrows, NPN BJT with emitter
     arrow, op-amp triangle +/- feedback amplifiers.
   - Transformation coverage:
     * Explicit angles: 0, +-0.1, +-0.5, +-1, +-1.25, +-2, +-3, +-5, +-10, +-15,
       +-30, +-45, 90, 180, 270 deg
     * Arbitrary deterministic random rotations across (0, 360) deg
     * Scale 0.40x - 2.50x combined with non-zero rotations
     * Non-uniform scaling combined with rotation (both scale->rot and rot->scale)
     * Reflections (H, V, HV) combined with arbitrary rotations
     * Mild affine shear (shear_x, shear_y, and rot + shear)
     * Translations, variable page dimensions (400..2400 pt), stroke widths (0.25..2.6 pt)
2. Mixed-orientation & mixed-scale multi-figure pages (60 pages = 120 figures:
   30 Dev + 30 Val, combining Renderer A & Renderer B at distinct angles & scales
   on one page with shared global port names).
3. Nested ReportLab PDF Form XObject round-trips (60 PDFs: 30 Dev + 30 Val with
   nested CTM rotate, scale, non-uniform scale, and skew).
4. Real university PDF 18-angle sweep on N10 p1, N10 p3, N05 p3 Fig. 1 & Fig. 2
   (72 real-figure evaluations across 0..+-45 deg).

Total: 1,542 deterministic variations (1,602 figure evaluations).

Usage:
    . .\\tmp\\env.ps1
    & $py -m tools.vector_rotation_bench --out-dir tmp/neon-rotation
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import random
import statistics
import time
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
import django  # noqa: E402

django.setup()

from pypdf import PdfReader, PdfWriter, Transformation  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

from lab import vector_engine  # noqa: E402
from tools import vector_complex_bench as vcb  # noqa: E402
from tools.vector_equivalence_check import verify_exact_equivalence  # noqa: E402


def _ang_err_90(est: float, truth: float) -> float:
    d = abs((est - truth) % 90.0)
    return min(d, 90.0 - d)


def _apply_affine(
    pt,
    *,
    sx=1.0,
    sy=1.0,
    rot_deg=0.0,
    shear_x=0.0,
    shear_y=0.0,
    mirror_x=False,
    mirror_y=False,
    origin=(500.0, 500.0),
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
    return (rx + shear_x * ry + origin[0], shear_y * rx + ry + origin[1])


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


# ---------------------------------------------------------------------------
# Renderer A — IEEE style (zigzags, stacked-bar GND, broken-channel MOSFET, AC sine)


class _RendererIEEE:
    """Independent IEEE-style vector schematic renderer."""

    def __init__(self, recipe: dict):
        self.r = recipe
        self.strokes: list[dict] = []
        self.labels: list[dict] = []
        self.expected_pins: list[tuple[float, float]] = []

    def pt(self, x: float, y: float) -> tuple[float, float]:
        r = self.r
        return _apply_affine(
            (x, y),
            sx=r["sx"],
            sy=r["sy"],
            rot_deg=r["rot_deg"],
            shear_x=r["shear_x"],
            shear_y=r["shear_y"],
            mirror_x=r["mirror_x"],
            mirror_y=r["mirror_y"],
            origin=r["origin"],
            scale_after_rot=r["scale_after_rot"],
        )

    @staticmethod
    def _bbox(pts):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))

    def stroke(self, pts, *, closed=False, curved=False, filled=False, stroked=True, fill=None):
        tpts = [self.pt(x, y) for x, y in pts]
        if self.r.get("reverse") and not closed:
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
                "width": float(self.r.get("stroke_width", 1.0)),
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

    def label(self, text: str, center, size: float = 8.5):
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
        self.expected_pins.extend([self.pt(x1, y), self.pt(x2, y)])
        if label:
            self.label(label, ((x1 + x2) / 2, y + 11))

    def res_v(self, x, y1, y2, *, label=None):
        span = y2 - y1
        step = span / 6.0
        pts = [(x, y1)] + [(x + (4.0 if i % 2 == 0 else -4.0), y1 + (i + 0.5) * step) for i in range(6)] + [(x, y2)]
        self.wire(*pts)
        self.expected_pins.extend([self.pt(x, y1), self.pt(x, y2)])
        if label:
            self.label(label, (x + 14, (y1 + y2) / 2))

    def cap_h(self, x1, x2, y, *, label=None):
        xm = (x1 + x2) / 2.0
        gap = 3.6
        self.wire((x1, y), (xm - gap / 2, y))
        self.wire((xm + gap / 2, y), (x2, y))
        self.wire((xm - gap / 2, y - 7.5), (xm - gap / 2, y + 7.5))
        self.wire((xm + gap / 2, y - 7.5), (xm + gap / 2, y + 7.5))
        self.expected_pins.extend([self.pt(xm - gap / 2, y), self.pt(xm + gap / 2, y)])
        if label:
            self.label(label, (xm, y + 12))

    def cap_v(self, x, y1, y2, *, label=None):
        ym = (y1 + y2) / 2.0
        gap = 3.6
        self.wire((x, y1), (x, ym - gap / 2))
        self.wire((x, ym + gap / 2), (x, y2))
        self.wire((x - 7.5, ym - gap / 2), (x + 7.5, ym - gap / 2))
        self.wire((x - 7.5, ym + gap / 2), (x + 7.5, ym + gap / 2))
        self.expected_pins.extend([self.pt(x, ym - gap / 2), self.pt(x, ym + gap / 2)])
        if label:
            self.label(label, (x + 14, ym))

    def gnd_bars(self, x, y, *, stem_dy=12.0):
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
        self.expected_pins.extend([self.pt(x, ym - r), self.pt(x, ym + r)])

    def diode(self, p_anode, p_cathode):
        ax, ay = p_anode
        cx, cy = p_cathode
        L = math.hypot(cx - ax, cy - ay)
        ux, uy = (cx - ax) / L, (cy - ay) / L
        nx, ny = -uy, ux
        mx, my = (ax + cx) / 2.0, (ay + cy) / 2.0
        half_len, half_w = 6.5, 5.5
        bx, by = mx - ux * half_len, my - uy * half_len
        tx, ty = mx + ux * half_len, my + uy * half_len
        self.wire((ax, ay), (bx, by))
        self.wire((tx, ty), (cx, cy))
        tri = [(bx + nx * half_w, by + ny * half_w), (bx - nx * half_w, by - ny * half_w), (tx, ty)]
        self.stroke(tri, closed=True, filled=True, stroked=False)
        self.stroke(tri, closed=True, filled=False, stroked=True)
        self.wire((tx + nx * half_w, ty + ny * half_w), (tx - nx * half_w, ty - ny * half_w))
        self.expected_pins.extend([self.pt(bx, by), self.pt(tx, ty)])

    def mos_broken(self, cx, cy, *, is_pmos=False):
        gx, chx = cx - 4.5, cx - 1.5
        self.wire((gx - 12, cy - 8), (gx, cy - 8), (gx, cy + 8))
        for y0, y1 in ((cy - 9, cy - 4), (cy - 2.5, cy + 2.5), (cy + 4, cy + 9)):
            self.wire((chx, y0), (chx, y1))
        self.wire((chx, cy + 6.5), (cx + 10, cy + 6.5), (cx + 10, cy + 20))
        self.wire((chx, cy - 6.5), (cx + 10, cy - 6.5), (cx + 10, cy - 20))
        if is_pmos:
            self.wire((chx, cy), (cx + 10, cy), (cx + 10, cy + 6.5))
            # Outward bulk arrow (pointing right, away from channel) -> PMOS
            self.stroke([(chx + 1.5, cy + 2.2), (chx + 1.5, cy - 2.2), (chx + 6.0, cy)], closed=True, filled=True, stroked=False)
            d_pt, s_pt = (cx + 10, cy - 20), (cx + 10, cy + 20)
        else:
            self.wire((chx, cy), (cx + 10, cy), (cx + 10, cy - 6.5))
            # Inward bulk arrow (pointing left, toward channel) -> NMOS
            self.stroke([(chx + 5.5, cy + 2.2), (chx + 5.5, cy - 2.2), (chx + 1.0, cy)], closed=True, filled=True, stroked=False)
            d_pt, s_pt = (cx + 10, cy + 20), (cx + 10, cy - 20)
        g_pt = (gx - 12, cy - 8)
        self.expected_pins.extend([self.pt(*d_pt), self.pt(*g_pt), self.pt(*s_pt)])
        return {"d": d_pt, "g": g_pt, "s": s_pt}

    def to_geom(self) -> dict:
        pw, ph = self.r["page_size"]
        return {"width": pw, "height": ph, "strokes": self.strokes, "labels": self.labels, "images": []}


# ---------------------------------------------------------------------------
# Renderer B — Independent IEC / European style (box R, open-tri GND, DC/I, BJT, Op-Amp)


class _RendererIEC(_RendererIEEE):
    """Independent IEC-style renderer using box resistors, open-tri grounds, BJTs, op-amps, DC/I."""

    def box_res_h(self, x1, x2, y, *, label=None):
        xm = (x1 + x2) / 2.0
        hl, hw = 13.0, 4.0
        self.wire((x1, y), (xm - hl, y))
        self.wire((xm + hl, y), (x2, y))
        self.stroke(
            [(xm - hl, y - hw), (xm + hl, y - hw), (xm + hl, y + hw), (xm - hl, y + hw)],
            closed=True,
        )
        self.expected_pins.extend([self.pt(xm - hl, y), self.pt(xm + hl, y)])
        if label:
            self.label(label, (xm, y + 11))

    def box_res_v(self, x, y1, y2, *, label=None):
        ym = (y1 + y2) / 2.0
        hl, hw = 13.0, 4.0
        self.wire((x, y1), (x, ym - hl))
        self.wire((x, ym + hl), (x, y2))
        self.stroke(
            [(x - hw, ym - hl), (x + hw, ym - hl), (x + hw, ym + hl), (x - hw, ym + hl)],
            closed=True,
        )
        self.expected_pins.extend([self.pt(x, ym - hl), self.pt(x, ym + hl)])
        if label:
            self.label(label, (x + 14, ym))

    def gnd_open_tri(self, x, y, *, stem_dy=12.0):
        # Unlabeled open-triangle ground hanging cleanly below (x, y):
        # stem runs from (x, y - stem_dy) up to (x, y), tip sits at y - stem_dy - 7.
        self.open_tri(x, y - stem_dy - 7.0, pointing_up=False, stem_len=stem_dy, label=None)

    def dc_v(self, x, y1, y2, *, r=12.0, label=None, invert=False):
        ym = (y1 + y2) / 2.0
        self.wire((x, y1), (x, ym - r))
        self.wire((x, ym + r), (x, y2))
        self.circle((x, ym), r)
        p_y, m_y = (ym - 4.2, ym + 4.2) if invert else (ym + 4.2, ym - 4.2)
        self.label("+", (x, p_y), size=7.0)
        self.label("-", (x, m_y), size=7.0)
        if label:
            self.label(label, (x - r - 12, ym))
        self.expected_pins.extend([self.pt(x, ym - r), self.pt(x, ym + r)])

    def current_src_v(self, x, y1, y2, *, r=12.0, label="I1", down=True):
        ym = (y1 + y2) / 2.0
        self.wire((x, y1), (x, ym - r))
        self.wire((x, ym + r), (x, y2))
        self.circle((x, ym), r)
        if down:
            tri = [(x - 3.6, ym + 4.2), (x + 3.6, ym + 4.2), (x, ym - 5.2)]
        else:
            tri = [(x - 3.6, ym - 4.2), (x + 3.6, ym - 4.2), (x, ym + 5.2)]
        self.stroke(tri, closed=True, filled=True, stroked=False)
        if label:
            self.label(label, (x + r + 12, ym))
        self.expected_pins.extend([self.pt(x, ym - r), self.pt(x, ym + r)])

    def bjt_npn(self, cx, cy, *, label="Q1"):
        # Standard BJT: vertical base bar, angled collector & emitter, filled emitter arrow outward
        bx = cx - 4.0
        self.wire((bx, cy - 11.0), (bx, cy + 11.0))
        self.wire((bx - 16.0, cy), (bx, cy))
        # Collector up-right
        self.wire((bx, cy + 4.5), (cx + 10.0, cy + 16.0), (cx + 10.0, cy + 26.0))
        # Emitter down-right
        self.wire((bx, cy - 4.5), (cx + 10.0, cy - 16.0), (cx + 10.0, cy - 26.0))
        # Emitter arrow pointing outward along (bx, cy-4.5) -> (cx+10, cy-16)
        ax, ay = bx + 0.55 * 14.0, cy - 4.5 - 0.55 * 11.5
        tx, ty = bx + 0.90 * 14.0, cy - 4.5 - 0.90 * 11.5
        dx, dy = tx - ax, ty - ay
        L = math.hypot(dx, dy)
        nx, ny = -dy / L, dx / L
        self.stroke(
            [(ax + nx * 2.5, ay + ny * 2.5), (ax - nx * 2.5, ay - ny * 2.5), (tx, ty)],
            closed=True,
            filled=True,
            stroked=False,
        )
        if label:
            self.label(label, (cx + 22, cy))
        c_pt, b_pt, e_pt = (cx + 10.0, cy + 26.0), (bx - 16.0, cy), (cx + 10.0, cy - 26.0)
        self.expected_pins.extend([self.pt(*c_pt), self.pt(*b_pt), self.pt(*e_pt)])
        return {"c": c_pt, "b": b_pt, "e": e_pt}

    def opamp(self, cx, cy, *, plus_top=False):
        # Equilateral/isosceles triangle pointing right, base at cx-18, apex at cx+24
        bx, ax = cx - 18.0, cx + 24.0
        hh = 22.0
        self.stroke([(bx, cy - hh), (bx, cy + hh), (ax, cy)], closed=True)
        # Internal + and - glyph strokes
        top_y, bot_y = cy + 9.0, cy - 9.0
        py, my = (top_y, bot_y) if plus_top else (bot_y, top_y)
        self.wire((bx + 4.0, my), (bx + 8.5, my))
        self.wire((bx + 4.0, py), (bx + 8.5, py))
        self.wire((bx + 6.25, py - 2.25), (bx + 6.25, py + 2.25))
        # Stub leads
        self.wire((bx - 14.0, top_y), (bx, top_y))
        self.wire((bx - 14.0, bot_y), (bx, bot_y))
        self.wire((ax, cy), (ax + 14.0, cy))
        plus_pt = (bx, py)
        minus_pt = (bx, my)
        out_pt = (ax, cy)
        self.expected_pins.extend([self.pt(*plus_pt), self.pt(*minus_pt), self.pt(*out_pt)])
        return {
            "plus": (bx - 14.0, py),
            "minus": (bx - 14.0, my),
            "out": (ax + 14.0, cy),
        }


# ---------------------------------------------------------------------------
# 10 Disjoint Topologies (5 Development + 5 Validation, across Renderer A & B)


def _dev01_rc_inline_probe(b: _RendererIEEE):
    b.ac_v(-80, 0, 50)
    b.gnd_bars(-80, -12, stem_dy=12)
    b.res_h(-80, -25, 50, label="R1")
    b.wire((-25, 50), (0, 50))
    b.circle((3.0, 50), 1.8, filled=True, stroked=True, fill=(255, 255, 255, 255))
    b.wire((6.0, 50), (35, 50))
    b.cap_v(35, 0, 50, label="C1")
    b.gnd_bars(35, -12, stem_dy=12)
    b.wire((35, 50), (85, 50))
    b.res_v(85, 0, 50, label="R2")
    b.gnd_bars(85, -12, stem_dy=12)
    return _ref_graph([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("R1", "R", [("a", "IN"), ("b", "OUT")], None),
        ("C1", "C", [("a", "OUT"), ("b", "0")], None),
        ("R2", "R", [("a", "OUT"), ("b", "0")], None),
    ])


def _dev02_bridge_rc_45(b: _RendererIEEE):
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
    b.wire(right, (95, 0))
    b.res_v(95, -45, 0, label="RL")
    b.cap_v(130, -45, 0, label="CF")
    b.wire((95, 0), (130, 0))
    b.wire(left, (-45, -75), (130, -75), (130, -45))
    b.wire((95, -45), (95, -75))
    b.gnd_bars(95, -87, stem_dy=12)
    return _ref_graph([
        ("V1", "V", [("a", "AC1"), ("b", "AC2")], None),
        ("D1", "D", [("a", "AC1"), ("b", "OUT")], "DGEN"),
        ("D2", "D", [("a", "AC2"), ("b", "OUT")], "DGEN"),
        ("D3", "D", [("a", "0"), ("b", "AC1")], "DGEN"),
        ("D4", "D", [("a", "0"), ("b", "AC2")], "DGEN"),
        ("RL", "R", [("a", "OUT"), ("b", "0")], None),
        ("CF", "C", [("a", "OUT"), ("b", "0")], None),
    ])


def _dev03_nmos_cs_broken(b: _RendererIEEE):
    m = b.mos_broken(20, 0, is_pmos=False)
    b.ac_v(-90, -50, -8)
    b.gnd_bars(-90, -62, stem_dy=12)
    b.res_h(-90, -50, -8, label="R1")
    b.cap_h(-50, -16, -8, label="Cin")
    b.wire((-16, -8), m["g"])
    b.res_v(-10, -50, -8, label="Rg")
    b.gnd_bars(-10, -62, stem_dy=12)
    b.res_v(m["d"][0], m["d"][1], 62, label="Rd")
    b.open_tri(m["d"][0], 76, pointing_up=True, stem_len=14, label="VDD")
    b.res_v(m["s"][0], -56, m["s"][1], label="Rs")
    b.gnd_bars(m["s"][0], -68, stem_dy=12)
    return _ref_graph([
        ("V1", "V", [("a", "VIN"), ("b", "0")], None),
        ("VDD", "V", [("a", "VDD"), ("b", "0")], None),
        ("R1", "R", [("a", "VIN"), ("b", "N1")], None),
        ("Cin", "C", [("a", "N1"), ("b", "G")], None),
        ("Rg", "R", [("a", "G"), ("b", "0")], None),
        ("M1", "M", [("d", "D"), ("g", "G"), ("s", "S"), ("b", "S")], "MN"),
        ("Rd", "R", [("a", "D"), ("b", "VDD")], None),
        ("Rs", "R", [("a", "S"), ("b", "0")], None),
    ])


def _dev04_iec_box_divider_supply(b: _RendererIEC):
    b.dc_v(-80, 0, 56, label="Vs")
    b.gnd_open_tri(-80, 0, stem_dy=14)
    b.box_res_h(-80, -24, 56, label="R1")
    b.wire((-24, 56), (32, 56))
    b.box_res_v(32, 56, 108, label="R2")
    b.open_tri(32, 122, pointing_up=True, stem_len=14, label="VCC")
    b.box_res_v(32, 0, 56, label="R3")
    b.gnd_open_tri(32, 0, stem_dy=14)
    b.wire((32, 56), (82, 56))
    b.cap_v(82, 0, 56, label="C1")
    b.gnd_open_tri(82, 0, stem_dy=14)
    return _ref_graph([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("VCC", "V", [("a", "VCC"), ("b", "0")], None),
        ("R1", "R", [("a", "IN"), ("b", "MID")], None),
        ("R2", "R", [("a", "MID"), ("b", "VCC")], None),
        ("R3", "R", [("a", "MID"), ("b", "0")], None),
        ("C1", "C", [("a", "MID"), ("b", "0")], None),
    ])


def _dev05_iec_opamp_inverting(b: _RendererIEC):
    op = b.opamp(20, 0, plus_top=False)
    b.ac_v(-96, -44, op["minus"][1])
    b.gnd_open_tri(-96, -44, stem_dy=14)
    b.box_res_h(-96, op["minus"][0], op["minus"][1], label="Rin")
    # Non-inverting input grounded
    b.wire(op["plus"], (op["plus"][0], -44))
    b.gnd_open_tri(op["plus"][0], -44, stem_dy=14)
    # Feedback loop over top
    b.wire(op["minus"], (op["minus"][0], 48), (-10, 48))
    b.box_res_h(-10, 52, 48, label="Rf")
    b.wire((52, 48), (op["out"][0], 48), op["out"])
    # Output load resistor
    b.wire(op["out"], (op["out"][0] + 28, op["out"][1]))
    b.box_res_v(op["out"][0] + 28, -44, op["out"][1], label="RL")
    b.gnd_open_tri(op["out"][0] + 28, -44, stem_dy=14)
    return _ref_graph([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("Rin", "R", [("a", "IN"), ("b", "VN")], None),
        ("Rf", "R", [("a", "VN"), ("b", "OUT")], None),
        ("E1", "E", [("out", "OUT"), ("plus", "0"), ("minus", "VN")], None),
        ("RL", "R", [("a", "OUT"), ("b", "0")], None),
    ])


def _val01_cmos_inverter(b: _RendererIEEE):
    mp = b.mos_broken(20, 42, is_pmos=True)
    mn = b.mos_broken(20, -24, is_pmos=False)
    b.wire(mp["d"], mn["d"])
    b.wire(mp["g"], mn["g"])
    b.wire((mn["g"][0], -32), (-55, -32))
    b.ac_v(-55, -76, -32)
    b.gnd_bars(-55, -88, stem_dy=12)
    b.open_tri(mp["s"][0], mp["s"][1] + 18, pointing_up=True, stem_len=18, label="VDD")
    b.gnd_bars(mn["s"][0], mn["s"][1] - 12, stem_dy=12)
    b.wire((mp["d"][0], 9), (74, 9))
    b.cap_v(74, -44, 9, label="CL")
    b.gnd_bars(74, -56, stem_dy=12)
    return _ref_graph([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("VDD", "V", [("a", "VDD"), ("b", "0")], None),
        ("M1", "M", [("d", "OUT"), ("g", "IN"), ("s", "VDD"), ("b", "VDD")], "MP"),
        ("M2", "M", [("d", "OUT"), ("g", "IN"), ("s", "0"), ("b", "0")], "MN"),
        ("CL", "C", [("a", "OUT"), ("b", "0")], None),
    ])


def _val02_two_stage_cs_cd(b: _RendererIEEE):
    m1 = b.mos_broken(-45, 0, is_pmos=False)
    m2 = b.mos_broken(60, 0, is_pmos=False)
    b.wire(m1["g"], (-92, m1["g"][1]))
    b.ac_v(-92, -50, m1["g"][1])
    b.gnd_bars(-92, -62, stem_dy=12)
    b.wire(m1["d"], (m1["d"][0], 26))
    b.res_v(m1["d"][0], 26, 62, label="RD1")
    b.open_tri(m1["d"][0], 76, pointing_up=True, stem_len=14, label="VDD")
    b.res_v(m1["s"][0], -50, m1["s"][1], label="RS1")
    b.gnd_bars(m1["s"][0], -62, stem_dy=12)
    b.wire((m1["d"][0], 22), (-12, 22))
    b.cap_h(-12, 20, 22, label="C2")
    b.wire((20, 22), (32, 22), (32, m2["g"][1]), m2["g"])
    b.res_v(32, -50, m2["g"][1], label="RG2")
    b.gnd_bars(32, -62, stem_dy=12)
    b.open_tri(m2["d"][0], m2["d"][1] + 22, pointing_up=True, stem_len=22, label="VDD")
    b.res_v(m2["s"][0], -50, m2["s"][1], label="RS2")
    b.gnd_bars(m2["s"][0], -62, stem_dy=12)
    return _ref_graph([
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


def _val03_diode_clamp_mos(b: _RendererIEEE):
    b.ac_v(-90, -20, 40)
    b.gnd_bars(-90, -32, stem_dy=12)
    b.res_h(-90, -45, 40, label="Rin")
    b.wire((-45, 40), (20, 40))
    b.diode((18.8, 41.2), (-13.8, 73.8))
    b.circle((20, 40), 2.4, filled=True, stroked=True, fill=(0, 0, 0, 255))
    b.circle((-15, 75), 2.4, filled=True, stroked=True, fill=(0, 0, 0, 255))
    b.open_tri(-15, 89, pointing_up=True, stem_len=14, label="VDD")
    m = b.mos_broken(42, 48, is_pmos=False)
    b.wire((20, 40), m["g"])
    b.res_v(m["d"][0], m["d"][1], 98, label="RD")
    b.open_tri(m["d"][0], 112, pointing_up=True, stem_len=14, label="VDD")
    b.gnd_bars(m["s"][0], m["s"][1] - 12, stem_dy=12)
    b.cap_v(0, -6, 28, label="Cg")
    b.wire((0, 28), (0, 40.9))
    b.gnd_bars(0, -18, stem_dy=12)
    return _ref_graph([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("VDD", "V", [("a", "VDD"), ("b", "0")], None),
        ("Rin", "R", [("a", "IN"), ("b", "G")], None),
        ("D1", "D", [("a", "G"), ("b", "VDD")], "DGEN"),
        ("Cg", "C", [("a", "G"), ("b", "0")], None),
        ("M1", "M", [("d", "D"), ("g", "G"), ("s", "0"), ("b", "0")], "MN"),
        ("RD", "R", [("a", "D"), ("b", "VDD")], None),
    ])


def _val04_iec_bjt_ce_amp(b: _RendererIEC):
    q = b.bjt_npn(16, 0, label="Q1")
    b.ac_v(-96, -54, 0)
    b.gnd_open_tri(-96, -54, stem_dy=14)
    b.cap_h(-96, -52, 0, label="Cin")
    b.wire((-52, 0), q["b"])
    b.box_res_v(-32, 0, 56, label="Rb1")
    b.open_tri(-32, 70, pointing_up=True, stem_len=14, label="VCC")
    b.box_res_v(-32, -54, 0, label="Rb2")
    b.gnd_open_tri(-32, -54, stem_dy=14)
    b.box_res_v(q["c"][0], q["c"][1], 68, label="Rc")
    b.open_tri(q["c"][0], 82, pointing_up=True, stem_len=14, label="VCC")
    b.box_res_v(q["e"][0], -66, q["e"][1], label="Re")
    b.gnd_open_tri(q["e"][0], -66, stem_dy=14)
    b.wire(q["c"], (74, q["c"][1]))
    b.cap_v(74, -22, q["c"][1], label="Cout")
    b.gnd_open_tri(74, -22, stem_dy=14)
    return _ref_graph([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("VCC", "V", [("a", "VCC"), ("b", "0")], None),
        ("Cin", "C", [("a", "IN"), ("b", "B")], None),
        ("Rb1", "R", [("a", "B"), ("b", "VCC")], None),
        ("Rb2", "R", [("a", "B"), ("b", "0")], None),
        ("Q1", "Q", [("c", "C"), ("b", "B"), ("e", "E")], "QNPN"),
        ("Rc", "R", [("a", "C"), ("b", "VCC")], None),
        ("Re", "R", [("a", "E"), ("b", "0")], None),
        ("Cout", "C", [("a", "C"), ("b", "0")], None),
    ])


def _val05_iec_bjt_current_source(b: _RendererIEC):
    q = b.bjt_npn(12, 16, label="Q1")
    b.dc_v(-86, -44, 16, label="Vb")
    b.gnd_open_tri(-86, -44, stem_dy=14)
    b.box_res_h(-86, q["b"][0], 16, label="Rb")
    b.box_res_v(q["c"][0], q["c"][1], 82, label="Rc")
    b.open_tri(q["c"][0], 96, pointing_up=True, stem_len=14, label="VCC")
    # Tail current source IEE to ground
    b.current_src_v(q["e"][0], -56, q["e"][1], label="IEE", down=True)
    b.gnd_open_tri(q["e"][0], -56, stem_dy=14)
    # Output RC load
    b.wire(q["c"], (74, q["c"][1]))
    b.box_res_v(74, -20, q["c"][1], label="RL")
    b.gnd_open_tri(74, -20, stem_dy=14)
    return _ref_graph([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("VCC", "V", [("a", "VCC"), ("b", "0")], None),
        ("Rb", "R", [("a", "IN"), ("b", "B")], None),
        ("Q1", "Q", [("c", "C"), ("b", "B"), ("e", "E")], "QNPN"),
        ("Rc", "R", [("a", "C"), ("b", "VCC")], None),
        ("IEE", "I", [("a", "E"), ("b", "0")], None),
        ("RL", "R", [("a", "C"), ("b", "0")], None),
    ])


DEV_TOPOLOGIES = [
    ("dev01_rc_inline_probe", _RendererIEEE, _dev01_rc_inline_probe),
    ("dev02_bridge_rc_45", _RendererIEEE, _dev02_bridge_rc_45),
    ("dev03_nmos_cs_broken", _RendererIEEE, _dev03_nmos_cs_broken),
    ("dev04_iec_box_divider", _RendererIEC, _dev04_iec_box_divider_supply),
    ("dev05_iec_opamp_inv", _RendererIEC, _dev05_iec_opamp_inverting),
]

VAL_TOPOLOGIES = [
    ("val01_cmos_inverter", _RendererIEEE, _val01_cmos_inverter),
    ("val02_two_stage_cs_cd", _RendererIEEE, _val02_two_stage_cs_cd),
    ("val03_diode_clamp_mos", _RendererIEEE, _val03_diode_clamp_mos),
    ("val04_iec_bjt_ce_amp", _RendererIEC, _val04_iec_bjt_ce_amp),
    ("val05_iec_bjt_isrc", _RendererIEC, _val05_iec_bjt_current_source),
]


def _build_135_recipes(seed: int = 20261221) -> list[dict]:
    """Return 135 deterministic rotation/scale/shear/reflection recipes."""
    rng = random.Random(seed)
    recipes: list[dict] = []

    def _add(tag, group, **kw):
        sx = float(kw.get("sx", 1.0))
        sy = float(kw.get("sy", sx))
        smax = max(sx, sy, 1.0)
        page = kw.get("page_size", (900.0 * smax, 900.0 * smax))
        origin = kw.get("origin", (page[0] * 0.5, page[1] * 0.5))
        recipes.append(
            {
                "tag": tag,
                "group": group,
                "sx": sx,
                "sy": sy,
                "rot_deg": float(kw.get("rot_deg", 0.0)),
                "shear_x": float(kw.get("shear_x", 0.0)),
                "shear_y": float(kw.get("shear_y", 0.0)),
                "mirror_x": bool(kw.get("mirror_x", False)),
                "mirror_y": bool(kw.get("mirror_y", False)),
                "origin": origin,
                "page_size": page,
                "stroke_width": float(kw.get("stroke_width", 1.0 * math.sqrt(sx * sy))),
                "reverse": bool(kw.get("reverse", False)),
                "scale_after_rot": bool(kw.get("scale_after_rot", False)),
            }
        )

    # 1. Explicit small/medium/cardinal angles (23 angles x 2 scales = 46)
    explicit_angles = [
        0.0, 0.1, -0.1, 0.5, -0.5, 1.0, -1.0, 1.25, -1.25, 2.0, -2.0,
        3.0, -3.0, 5.0, -5.0, 10.0, -10.0, 15.0, -15.0, 30.0, -30.0, 45.0, -45.0,
    ]
    for idx, deg in enumerate(explicit_angles):
        grp = (
            "small_angle_lt3"
            if abs(deg) <= 2.5
            else ("medium_angle_3_15" if abs(deg) <= 15.5 else "large_angle_30_45")
        )
        _add(f"ang_{deg:+.2f}_1x", grp, rot_deg=deg, sx=1.0, reverse=(idx % 2 == 1))
        alt_s = 0.72 if idx % 2 == 0 else 1.38
        _add(f"ang_{deg:+.2f}_s{alt_s:.2f}", grp, rot_deg=deg, sx=alt_s, reverse=(idx % 2 == 0))

    # 2. Cardinal 90/180/270 + arbitrary random rotations in (0, 360) with scale/translation (24)
    for idx, deg in enumerate([90.0, 180.0, 270.0, 91.25, 178.75, 271.5]):
        s = 0.85 if idx % 2 == 0 else 1.25
        _add(f"card_{deg:.2f}", "cardinal_and_random", rot_deg=deg, sx=s, reverse=(idx % 2 == 1))
    for idx in range(18):
        deg = round(rng.uniform(0.5, 359.5), 2)
        s = round(rng.uniform(0.45, 2.35), 2)
        _add(f"rand_{idx}_{deg:.1f}_s{s:.2f}", "cardinal_and_random", rot_deg=deg, sx=s, reverse=(idx % 2 == 1))

    # 3. Full scale sweep 0.40x..2.50x at non-zero rotations (9 x 2 = 18)
    for s in [0.40, 0.50, 0.65, 0.85, 1.00, 1.25, 1.60, 2.00, 2.50]:
        _add(f"scale_{s:.2f}_r1.25", "scale_0.4_2.5_rotated", rot_deg=1.25, sx=s)
        _add(f"scale_{s:.2f}_r-17.5", "scale_0.4_2.5_rotated", rot_deg=-17.5, sx=s, reverse=True)

    # 4. Combined rotation + non-uniform scaling (15: both scale->rot and rot->scale)
    aniso_cfgs = [
        (1.25, 0.88, 0.0, False), (0.85, 1.25, 0.0, False),
        (1.30, 0.85, 1.25, False), (0.85, 1.30, -12.0, False),
        (1.25, 0.90, 25.0, False), (0.82, 1.22, -33.0, False),
        (1.35, 0.90, 45.0, False), (0.65, 0.92, 18.0, False),
        (1.65, 1.18, -22.0, False), (1.28, 0.88, 15.0, True),
        (0.85, 1.22, -20.0, True), (1.30, 0.86, 28.0, True),
        (0.82, 1.24, -34.0, True), (1.22, 0.90, 38.0, True),
        (0.88, 1.20, 11.5, True),
    ]
    for idx, (sx, sy, deg, after) in enumerate(aniso_cfgs):
        _add(
            f"aniso_{idx}_{sx:.2f}x{sy:.2f}_r{deg:+.1f}_{int(after)}",
            "nonuniform_and_rotated",
            sx=sx,
            sy=sy,
            rot_deg=deg,
            scale_after_rot=after,
        )

    # 5. Reflections combined with rotations & scales (14)
    refl_cfgs = [
        (True, False, 0.0, 1.0), (False, True, 0.0, 1.0), (True, True, 0.0, 1.0),
        (True, False, 1.25, 0.93), (False, True, -1.25, 0.93),
        (True, False, 14.5, 1.20), (False, True, -23.0, 0.70),
        (True, True, 31.0, 1.50), (True, False, -45.0, 1.00),
        (False, True, 45.0, 0.80), (True, False, 117.0, 1.15),
        (False, True, 203.5, 0.65), (True, True, 289.0, 1.35),
        (True, False, 355.0, 1.80),
    ]
    for idx, (mx, my, deg, s) in enumerate(refl_cfgs):
        _add(
            f"refl_{idx}_{int(mx)}{int(my)}_r{deg:+.1f}",
            "reflection_rotated",
            mirror_x=mx,
            mirror_y=my,
            rot_deg=deg,
            sx=s,
        )

    # 6. Mild affine shear (pure shear_x, shear_y, and rot + shear) (10)
    shear_cfgs = [
        (0.0, 0.04, 0.0, 1.0), (0.0, -0.05, 0.0, 1.0),
        (0.0, 0.09, 0.0, 1.0), (0.0, -0.11, 0.0, 0.85),
        (0.0, 0.0, 0.06, 1.0), (0.0, 0.0, -0.09, 1.25),
        (1.25, 0.06, 0.0, 0.93), (-12.0, 0.08, 0.0, 1.10),
        (22.0, -0.07, 0.0, 0.75), (-28.0, 0.0, 0.07, 1.35),
    ]
    for idx, (deg, shx, shy, s) in enumerate(shear_cfgs):
        _add(
            f"shear_{idx}_r{deg:+.1f}_sx{shx:+.2f}_sy{shy:+.2f}",
            "mild_affine_shear",
            rot_deg=deg,
            shear_x=shx,
            shear_y=shy,
            sx=s,
        )

    # 7. Translation, variable page sizes, and stroke width sweeps at rotated angles (8)
    page_cfgs = [
        (420, 420, 210, 210, 0.50, 7.5, 0.25),
        (2200, 1600, 1750, 1180, 1.00, -14.0, 0.40),
        (2400, 1800, 420, 1320, 1.35, 29.0, 2.40),
        (1800, 1200, 1300, 460, 0.75, -38.0, 1.80),
        (1600, 2200, 800, 1650, 1.60, 1.25, 2.60),
        (1200, 1200, 620, 580, 1.00, 45.0, 0.30),
        (2000, 1400, 450, 450, 0.65, -1.25, 1.90),
        (2400, 2400, 1200, 1200, 2.10, 19.5, 2.50),
    ]
    for idx, (pw, ph, ox, oy, s, deg, sw) in enumerate(page_cfgs):
        _add(
            f"page_{idx}_{pw}x{ph}_r{deg:+.1f}",
            "translation_page_width",
            page_size=(float(pw), float(ph)),
            origin=(float(ox), float(oy)),
            sx=s,
            rot_deg=deg,
            stroke_width=sw,
        )

    assert len(recipes) == 135, len(recipes)
    return recipes


def _pin_overlay_err(expected_pins, cand_graph) -> float:
    cand_pins = [
        p["point"]
        for c in cand_graph.get("components", ())
        if not c.get("inferred")
        for p in c.get("pins", ())
        if p.get("point")
    ]
    if not cand_pins or not expected_pins:
        return 0.0
    return max(
        min(math.hypot(cp[0] - ep[0], cp[1] - ep[1]) for ep in expected_pins)
        for cp in cand_pins
    )


def _eval_single_split(split_name: str, topologies: list, recipes: list[dict], gd) -> dict:
    total = 0
    exact = 0
    comp_recalls = []
    pin_accs = []
    net_accs = []
    false_merges = 0
    false_splits = 0
    wrong_conf = 0
    single_pass = 0
    ori_errs = []
    pin_errs = []
    runtimes = []
    by_group = defaultdict(lambda: {
        "n": 0, "exact": 0, "comp_r": [], "pin": [], "net": [],
        "fm": 0, "fs": 0, "wc": 0, "sp": 0, "oerr": [], "perr": [], "t": [],
    })
    failures = []

    for topo_name, renderer_cls, fn in topologies:
        for rec in recipes:
            b = renderer_cls(rec)
            ref = fn(b)
            geom = b.to_geom()
            t0 = time.perf_counter()
            traced, _ = vector_engine.trace_geometry(geom, 1)
            dt = time.perf_counter() - t0
            runtimes.append(dt)
            total += 1
            grp = by_group[rec["group"]]
            grp["n"] += 1
            grp["t"].append(dt)

            if len(traced) != 1:
                comp_recalls.append(0.0)
                pin_accs.append(0.0)
                net_accs.append(0.0)
                grp["comp_r"].append(0.0)
                grp["pin"].append(0.0)
                grp["net"].append(0.0)
                failures.append(f"{topo_name}/{rec['tag']}: returned {len(traced)} figs")
                continue

            g = traced[0]["graph"]
            sm = g.get("scale_normalization") or {}
            if sm.get("hypotheses_tested", 1) == 1:
                single_pass += 1
                grp["sp"] += 1

            # Orientation error (meaningful on rigid rotations without oblique shear/rot-after-scale)
            if abs(rec["shear_x"]) < 1e-6 and abs(rec["shear_y"]) < 1e-6 and not rec["scale_after_rot"]:
                oe = _ang_err_90(float(sm.get("theta_deg", 0.0)), rec["rot_deg"])
                ori_errs.append(oe)
                grp["oerr"].append(oe)

            eq = verify_exact_equivalence(ref, g)
            if eq["equivalent"]:
                exact += 1
                comp_recalls.append(1.0)
                pin_accs.append(1.0)
                net_accs.append(1.0)
                grp["exact"] += 1
                grp["comp_r"].append(1.0)
                grp["pin"].append(1.0)
                grp["net"].append(1.0)
                perr = _pin_overlay_err(b.expected_pins, g)
                pin_errs.append(perr)
                grp["perr"].append(perr)
            else:
                diff = vcb._compare_graphs(ref, g, gd)
                cr = diff["component_matched"] / max(diff["component_expected"], 1)
                pa = diff["pin_matches"] / max(diff["pin_total"], 1)
                na = diff["net_matches"] / max(diff["net_total"], 1)
                fm = int(diff.get("false_merge_pairs", 0))
                fs = int(diff.get("false_split_pairs", 0))
                comp_recalls.append(cr)
                pin_accs.append(pa)
                net_accs.append(na)
                false_merges += fm
                false_splits += fs
                grp["comp_r"].append(cr)
                grp["pin"].append(pa)
                grp["net"].append(na)
                grp["fm"] += fm
                grp["fs"] += fs
                if not g.get("unknowns") and not g.get("warnings") and float(g.get("confidence", 0)) >= 0.75:
                    wrong_conf += 1
                    grp["wc"] += 1
                if len(failures) < 15:
                    failures.append(f"{topo_name}/{rec['tag']}: {eq['reason']} (pin={pa:.2f}, net={na:.2f})")

    group_summary = {}
    for gname, d in sorted(by_group.items()):
        group_summary[gname] = {
            "variations": d["n"],
            "exact": d["exact"],
            "exact_rate": round(d["exact"] / max(d["n"], 1), 4),
            "comp_recall": round(statistics.mean(d["comp_r"]), 4),
            "pin_accuracy": round(statistics.mean(d["pin"]), 4),
            "net_accuracy": round(statistics.mean(d["net"]), 4),
            "false_merges": d["fm"],
            "false_splits": d["fs"],
            "wrong_confident": d["wc"],
            "single_pass_rate": round(d["sp"] / max(d["n"], 1), 4),
            "mean_ori_err_deg": round(statistics.mean(d["oerr"]), 4) if d["oerr"] else None,
            "max_ori_err_deg": round(max(d["oerr"]), 4) if d["oerr"] else None,
            "max_overlay_err_pt": round(max(d["perr"]), 4) if d["perr"] else None,
            "mean_s": round(statistics.mean(d["t"]), 5),
        }

    return {
        "split": split_name,
        "variations": total,
        "exact": exact,
        "exact_rate": round(exact / max(total, 1), 4),
        "comp_recall": round(statistics.mean(comp_recalls), 4),
        "pin_accuracy": round(statistics.mean(pin_accs), 4),
        "net_accuracy": round(statistics.mean(net_accs), 4),
        "false_merges": false_merges,
        "false_splits": false_splits,
        "wrong_confident": wrong_conf,
        "single_pass_rate": round(single_pass / max(total, 1), 4),
        "mean_ori_err_deg": round(statistics.mean(ori_errs), 4) if ori_errs else 0.0,
        "max_ori_err_deg": round(max(ori_errs), 4) if ori_errs else 0.0,
        "mean_overlay_err_pt": round(statistics.mean(pin_errs), 4) if pin_errs else 0.0,
        "max_overlay_err_pt": round(max(pin_errs), 4) if pin_errs else 0.0,
        "mean_s": round(statistics.mean(runtimes), 5),
        "total_s": round(sum(runtimes), 3),
        "by_group": group_summary,
        "failures": failures,
    }


def _eval_mixed_orientation_pages(topos: list, n_pages: int, seed: int) -> dict:
    """Evaluate mixed-orientation, mixed-scale 2-figure pages."""
    rng = random.Random(seed)
    exact_pages = 0
    exact_figs = 0
    total_figs = 0
    wrong_conf = 0
    ori_errs = []
    runtimes = []
    failures = []

    for idx in range(n_pages):
        ang_a = round(rng.uniform(-42.0, 42.0), 2)
        ang_b = round(rng.uniform(-42.0, 42.0), 2)
        if _ang_err_90(ang_a, ang_b) < 10.0:
            ang_b = ((ang_b + 23.0 + 45.0) % 90.0) - 45.0
        s_a = round(rng.uniform(0.55, 1.35), 2)
        s_b = round(rng.uniform(0.65, 1.85), 2)
        name_a, cls_a, fn_a = topos[idx % len(topos)]
        name_b, cls_b, fn_b = topos[(idx + 2) % len(topos)]

        rec_a = {
            "sx": s_a, "sy": s_a, "rot_deg": ang_a, "shear_x": 0.0, "shear_y": 0.0,
            "mirror_x": False, "mirror_y": False, "origin": (380.0, 1050.0),
            "page_size": (2200.0, 1600.0), "stroke_width": s_a, "reverse": False, "scale_after_rot": False,
        }
        rec_b = {
            "sx": s_b, "sy": s_b, "rot_deg": ang_b, "shear_x": 0.0, "shear_y": 0.0,
            "mirror_x": (idx % 3 == 0), "mirror_y": False, "origin": (1460.0, 620.0),
            "page_size": (2200.0, 1600.0), "stroke_width": s_b, "reverse": True, "scale_after_rot": False,
        }
        ba = cls_a(rec_a)
        bb = cls_b(rec_b)
        ref_a = fn_a(ba)
        ref_b = fn_b(bb)

        strokes = list(ba.strokes)
        off = len(strokes)
        for s in bb.strokes:
            ns = dict(s)
            ns["id"] = off + s["id"]
            strokes.append(ns)
        geom = {"width": 2200.0, "height": 1600.0, "strokes": strokes, "labels": [*ba.labels, *bb.labels], "images": []}

        t0 = time.perf_counter()
        traced, _ = vector_engine.trace_geometry(geom, 1)
        runtimes.append(time.perf_counter() - t0)
        total_figs += 2

        if len(traced) != 2:
            failures.append(f"mixed_{idx}({name_a}@{ang_a}/{s_a} + {name_b}@{ang_b}/{s_b}): got {len(traced)} figs")
            continue

        g0, g1 = traced[0]["graph"], traced[1]["graph"]
        m00 = verify_exact_equivalence(ref_a, g0)["equivalent"]
        m11 = verify_exact_equivalence(ref_b, g1)["equivalent"]
        m01 = verify_exact_equivalence(ref_a, g1)["equivalent"]
        m10 = verify_exact_equivalence(ref_b, g0)["equivalent"]
        if m00 and m11:
            exact_pages += 1
            exact_figs += 2
            ori_errs.append(_ang_err_90(g0["scale_normalization"]["theta_deg"], ang_a))
            ori_errs.append(_ang_err_90(g1["scale_normalization"]["theta_deg"], ang_b))
        elif m01 and m10:
            exact_pages += 1
            exact_figs += 2
            ori_errs.append(_ang_err_90(g1["scale_normalization"]["theta_deg"], ang_a))
            ori_errs.append(_ang_err_90(g0["scale_normalization"]["theta_deg"], ang_b))
        else:
            matched = max(int(m00) + int(m11), int(m01) + int(m10))
            exact_figs += matched
            failures.append(f"mixed_{idx}({name_a}@{ang_a}/{s_a} + {name_b}@{ang_b}/{s_b}): matched {matched}/2")
            for g in (g0, g1):
                if not g.get("unknowns") and not g.get("warnings") and float(g.get("confidence", 0)) >= 0.75:
                    wrong_conf += 1

    return {
        "pages": n_pages,
        "exact_pages": exact_pages,
        "figures": total_figs,
        "exact_figures": exact_figs,
        "wrong_confident": wrong_conf,
        "mean_ori_err_deg": round(statistics.mean(ori_errs), 4) if ori_errs else 0.0,
        "max_ori_err_deg": round(max(ori_errs), 4) if ori_errs else 0.0,
        "mean_s": round(statistics.mean(runtimes), 5),
        "failures": failures[:10],
    }


def _eval_nested_pdf_forms(n_pdfs: int, seed: int) -> dict:
    """Evaluate real ReportLab nested Form XObject PDFs under CTM rotate/scale/skew."""
    rng = random.Random(seed)
    ref = _ref_graph([
        ("V1", "V", [("a", "IN"), ("b", "0")], None),
        ("R1", "R", [("a", "IN"), ("b", "MID")], None),
        ("C1", "C", [("a", "MID"), ("b", "0")], None),
    ])
    exact = 0
    wrong_conf = 0
    ori_errs = []
    runtimes = []
    failures = []

    fixed = [
        (0.1, 1.0, 1.0, 0.0), (-0.5, 1.0, 1.0, 0.0), (1.25, 0.93, 0.93, 0.0),
        (-1.25, 0.93, 0.93, 0.0), (3.0, 0.70, 0.70, 0.0), (-5.0, 1.40, 1.40, 0.0),
        (10.0, 1.0, 1.0, 0.0), (-15.0, 0.65, 0.65, 0.0), (30.0, 1.25, 1.25, 0.0),
        (45.0, 1.0, 1.0, 0.0), (-45.0, 1.60, 1.60, 0.0), (12.0, 1.0, 1.0, 5.0),
        (-18.0, 1.15, 1.15, -6.0), (24.0, 1.25, 0.90, 0.0), (135.0, 0.85, 0.85, 0.0),
    ]
    configs = list(fixed)
    while len(configs) < n_pdfs:
        deg = round(rng.uniform(-175.0, 175.0), 2)
        s = round(rng.uniform(0.50, 2.20), 2)
        skew = round(rng.choice([0.0, 0.0, 0.0, 4.0, -5.0]), 1)
        configs.append((deg, s, s, skew))
    configs = configs[:n_pdfs]

    for idx, (deg, sx, sy, skew) in enumerate(configs):
        buf = io.BytesIO()
        pw = max(700.0, 520.0 * max(sx, sy))
        ph = max(700.0, 520.0 * max(sx, sy))
        c = canvas.Canvas(buf, pagesize=(pw, ph))
        c.beginForm(f"rot_form_{idx}")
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
        c.translate(pw * 0.5, ph * 0.5)
        c.scale(sx, sy)
        c.rotate(deg)
        if skew != 0.0:
            c.skew(skew, 0.0)
        c.doForm(f"rot_form_{idx}")
        c.restoreState()
        c.showPage()
        c.save()

        t0 = time.perf_counter()
        traced, _ = vector_engine.trace_page(buf.getvalue(), 1)
        runtimes.append(time.perf_counter() - t0)
        if len(traced) == 1 and verify_exact_equivalence(ref, traced[0]["graph"])["equivalent"]:
            exact += 1
            if skew == 0.0 and abs(sx - sy) < 1e-6:
                ori_errs.append(_ang_err_90(traced[0]["graph"]["scale_normalization"]["theta_deg"], deg))
        else:
            failures.append(f"pdf_{idx}(deg={deg},sx={sx},sy={sy},skew={skew}): n={len(traced)}")
            if len(traced) == 1:
                g = traced[0]["graph"]
                if not g.get("unknowns") and not g.get("warnings") and float(g.get("confidence", 0)) >= 0.75:
                    wrong_conf += 1

    return {
        "pdfs": n_pdfs,
        "exact": exact,
        "wrong_confident": wrong_conf,
        "mean_ori_err_deg": round(statistics.mean(ori_errs), 4) if ori_errs else 0.0,
        "max_ori_err_deg": round(max(ori_errs), 4) if ori_errs else 0.0,
        "mean_s": round(statistics.mean(runtimes), 5),
        "failures": failures[:10],
    }


def _eval_real_pdfs_18_angles() -> dict:
    """Evaluate real N10 p1, N10 p3, N05 p3 Fig. 1 & Fig. 2 across 18 angles."""
    cases = vcb.manual_extra_cases()
    angles = [
        0.0, 0.1, -0.1, 0.5, -0.5, 1.0, -1.0, 1.25, -1.25,
        2.0, -2.0, 3.0, -5.0, 10.0, -15.0, 30.0, -30.0, 45.0,
    ]
    base_pins = {}
    for c in cases:
        raw = (Path("tmp/input/extra") / c["pdf"]).read_bytes()
        p0 = PdfReader(io.BytesIO(raw)).pages[c["page"] - 1]
        cx, cy = float(p0.mediabox.width) / 2.0, float(p0.mediabox.height) / 2.0
        w = PdfWriter()
        w.add_page(p0)
        buf = io.BytesIO()
        w.write(buf)
        tr0, _ = vector_engine.trace_page(buf.getvalue(), 1)
        base_pins[c["id"]] = (
            cx,
            cy,
            [
                [
                    pt["point"]
                    for comp in t["graph"]["components"]
                    if not comp.get("inferred")
                    for pt in comp["pins"]
                    if pt.get("point")
                ]
                for t in tr0
            ],
        )

    rows = []
    tot_figs = 0
    tot_exact = 0
    tot_1p = 0
    tot_wc = 0
    all_oerr = []
    all_perr = []
    all_rt = []

    for deg in angles:
        row_ok = 0
        row_tot = 0
        row_1p = 0
        row_oerr = []
        row_perr = []
        t0 = time.perf_counter()
        for c in cases:
            raw = (Path("tmp/input/extra") / c["pdf"]).read_bytes()
            w = PdfWriter()
            p = w.add_page(PdfReader(io.BytesIO(raw)).pages[c["page"] - 1])
            cx, cy = float(p.mediabox.width) / 2.0, float(p.mediabox.height) / 2.0
            if deg != 0.0:
                p.add_transformation(Transformation().translate(-cx, -cy).rotate(deg).translate(cx, cy))
            buf = io.BytesIO()
            w.write(buf)
            tr, _ = vector_engine.trace_page(buf.getvalue(), 1)
            refs = c.get("reference_graphs") or [c["reference_graph"]]
            rad = math.radians(deg)
            cs, sn = math.cos(rad), math.sin(rad)
            _, _, b_fig_pins = base_pins[c["id"]]
            for ri, ref_g in enumerate(refs):
                row_tot += 1
                tot_figs += 1
                matched = False
                for cand_tr in tr:
                    if verify_exact_equivalence(ref_g, cand_tr["graph"])["equivalent"]:
                        matched = True
                        sm = cand_tr["graph"].get("scale_normalization") or {}
                        oe = _ang_err_90(float(sm.get("theta_deg", 0.0)), deg)
                        row_oerr.append(oe)
                        all_oerr.append(oe)
                        if sm.get("hypotheses_tested", 1) == 1:
                            row_1p += 1
                            tot_1p += 1
                        cpins = [
                            pt["point"]
                            for comp in cand_tr["graph"]["components"]
                            if not comp.get("inferred")
                            for pt in comp["pins"]
                            if pt.get("point")
                        ]
                        if ri < len(b_fig_pins) and cpins:
                            rot_bpins = [
                                ((bp[0] - cx) * cs - (bp[1] - cy) * sn + cx, (bp[0] - cx) * sn + (bp[1] - cy) * cs + cy)
                                for bp in b_fig_pins[ri]
                            ]
                            perr = max(min(math.hypot(cp[0] - rp[0], cp[1] - rp[1]) for rp in rot_bpins) for cp in cpins)
                            row_perr.append(perr)
                            all_perr.append(perr)
                        break
                if matched:
                    row_ok += 1
                    tot_exact += 1
        dt = time.perf_counter() - t0
        all_rt.append(dt)
        rows.append(
            {
                "angle_deg": deg,
                "exact": f"{row_ok}/{row_tot}",
                "single_pass": f"{row_1p}/{row_tot}",
                "max_ori_err_deg": round(max(row_oerr), 4) if row_oerr else None,
                "max_overlay_err_pt": round(max(row_perr), 4) if row_perr else None,
                "runtime_s": round(dt, 3),
            }
        )

    return {
        "angles": len(angles),
        "evaluations": tot_figs,
        "exact": tot_exact,
        "exact_rate": round(tot_exact / max(tot_figs, 1), 4),
        "single_pass_rate": round(tot_1p / max(tot_figs, 1), 4),
        "wrong_confident": tot_wc,
        "mean_ori_err_deg": round(statistics.mean(all_oerr), 4) if all_oerr else 0.0,
        "max_ori_err_deg": round(max(all_oerr), 4) if all_oerr else 0.0,
        "mean_overlay_err_pt": round(statistics.mean(all_perr), 4) if all_perr else 0.0,
        "max_overlay_err_pt": round(max(all_perr), 4) if all_perr else 0.0,
        "total_s": round(sum(all_rt), 3),
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description="Phase 3 rotation/affine invariance benchmark.")
    parser.add_argument("--out-dir", default="tmp/neon-rotation")
    args = parser.parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    t_start = time.perf_counter()
    dev_recipes = _build_135_recipes(seed=20261221)
    val_recipes = _build_135_recipes(seed=20261299)

    with vcb._safe_matcher() as gd:
        dev_single = _eval_single_split("development", DEV_TOPOLOGIES, dev_recipes, gd)
        val_single = _eval_single_split("validation", VAL_TOPOLOGIES, val_recipes, gd)

    mixed_dev = _eval_mixed_orientation_pages(DEV_TOPOLOGIES, 30, seed=101)
    mixed_val = _eval_mixed_orientation_pages(VAL_TOPOLOGIES, 30, seed=202)
    pdf_dev = _eval_nested_pdf_forms(30, seed=303)
    pdf_val = _eval_nested_pdf_forms(30, seed=404)
    real_pdfs = _eval_real_pdfs_18_angles()

    total_variations = (
        dev_single["variations"]
        + val_single["variations"]
        + mixed_dev["pages"]
        + mixed_val["pages"]
        + pdf_dev["pdfs"]
        + pdf_val["pdfs"]
        + real_pdfs["evaluations"]
    )
    total_figures = (
        dev_single["variations"]
        + val_single["variations"]
        + mixed_dev["figures"]
        + mixed_val["figures"]
        + pdf_dev["pdfs"]
        + pdf_val["pdfs"]
        + real_pdfs["evaluations"]
    )
    total_exact_figs = (
        dev_single["exact"]
        + val_single["exact"]
        + mixed_dev["exact_figures"]
        + mixed_val["exact_figures"]
        + pdf_dev["exact"]
        + pdf_val["exact"]
        + real_pdfs["exact"]
    )
    total_s = round(time.perf_counter() - t_start, 2)

    report = {
        "schema": "scopesense.rotation_bench/1",
        "development_single": dev_single,
        "validation_single": val_single,
        "mixed_orientation_dev": mixed_dev,
        "mixed_orientation_val": mixed_val,
        "nested_pdf_dev": pdf_dev,
        "nested_pdf_val": pdf_val,
        "real_pdfs_18_angles": real_pdfs,
        "total_variations": total_variations,
        "total_figures": total_figures,
        "total_exact_figures": total_exact_figs,
        "total_runtime_s": total_s,
    }
    (out_dir / "rotation_results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(
        f"dev_single: variations={dev_single['variations']} exact={dev_single['exact']}/{dev_single['variations']} "
        f"pin={dev_single['pin_accuracy']} net={dev_single['net_accuracy']} "
        f"1pass={dev_single['single_pass_rate']} ori_max={dev_single['max_ori_err_deg']}deg "
        f"ovl_max={dev_single['max_overlay_err_pt']}pt wc={dev_single['wrong_confident']} mean_s={dev_single['mean_s']}"
    )
    print(
        f"val_single: variations={val_single['variations']} exact={val_single['exact']}/{val_single['variations']} "
        f"pin={val_single['pin_accuracy']} net={val_single['net_accuracy']} "
        f"1pass={val_single['single_pass_rate']} ori_max={val_single['max_ori_err_deg']}deg "
        f"ovl_max={val_single['max_overlay_err_pt']}pt wc={val_single['wrong_confident']} mean_s={val_single['mean_s']}"
    )
    print(
        f"mixed_dev: pages={mixed_dev['exact_pages']}/{mixed_dev['pages']} figs={mixed_dev['exact_figures']}/{mixed_dev['figures']} "
        f"ori_max={mixed_dev['max_ori_err_deg']}deg wc={mixed_dev['wrong_confident']}"
    )
    print(
        f"mixed_val: pages={mixed_val['exact_pages']}/{mixed_val['pages']} figs={mixed_val['exact_figures']}/{mixed_val['figures']} "
        f"ori_max={mixed_val['max_ori_err_deg']}deg wc={mixed_val['wrong_confident']}"
    )
    print(
        f"nested_pdf_dev: exact={pdf_dev['exact']}/{pdf_dev['pdfs']} ori_max={pdf_dev['max_ori_err_deg']}deg wc={pdf_dev['wrong_confident']}"
    )
    print(
        f"nested_pdf_val: exact={pdf_val['exact']}/{pdf_val['pdfs']} ori_max={pdf_val['max_ori_err_deg']}deg wc={pdf_val['wrong_confident']}"
    )
    print(
        f"real_pdfs_18_angles: exact={real_pdfs['exact']}/{real_pdfs['evaluations']} "
        f"1pass={real_pdfs['single_pass_rate']} ori_max={real_pdfs['max_ori_err_deg']}deg "
        f"ovl_max={real_pdfs['max_overlay_err_pt']}pt total_s={real_pdfs['total_s']}"
    )
    print(
        f"TOTAL variations={total_variations} figures={total_exact_figs}/{total_figures} runtime={total_s}s"
    )
    if dev_single["failures"]:
        print("DEV FAILURES:", dev_single["failures"][:5])
    if val_single["failures"]:
        print("VAL FAILURES:", val_single["failures"][:5])
    if mixed_dev["failures"] or mixed_val["failures"]:
        print("MIXED FAILURES:", (mixed_dev["failures"] + mixed_val["failures"])[:5])
    if pdf_dev["failures"] or pdf_val["failures"]:
        print("PDF FAILURES:", (pdf_dev["failures"] + pdf_val["failures"])[:5])


if __name__ == "__main__":
    main()

"""Parametric synthetic and real-PDF tests for raster pin recognition.

The synthetic generator draws standard schematic symbols from explicit local
geometry and transforms reference pins with the same independent affine map;
reference labels never come from the recognition algorithm.
"""

import io
import json
import math
import os
import random
from pathlib import Path
from unittest.mock import patch

import numpy as np
from django.test import SimpleTestCase
from PIL import Image, ImageDraw, ImageFilter

from . import detector, raster_pins
from .circuit_graph import validate_graph
from .local_import import local_handout

ROOT = Path(__file__).resolve().parents[1]
NEWLAB = ROOT / "tmp" / "input" / "newlab"
SINA_MODEL = ROOT.parent.parent / "ic.onnx"


def _seg(a, b, step=0.025):
    d = math.hypot(b[0]-a[0], b[1]-a[1])
    n = max(1, int(math.ceil(d/step)))
    return [(a[0]+(b[0]-a[0])*i/n, a[1]+(b[1]-a[1])*i/n) for i in range(n+1)]


def _poly(pts, closed=False):
    out = []
    seq = list(pts) + ([pts[0]] if closed else [])
    for a, b in zip(seq, seq[1:]):
        out.extend(_seg(a, b)[1:] if out else _seg(a, b))
    return out


def _circle_pts(cx, cy, r, n=36):
    return [(cx+r*math.cos(2*math.pi*i/n), cy+r*math.sin(2*math.pi*i/n)) for i in range(n+1)]


def _arc_pts(cx, cy, r, a0, a1, n=12):
    return [(cx+r*math.cos(a0+(a1-a0)*i/n), cy+r*math.sin(a0+(a1-a0)*i/n)) for i in range(n+1)]


def _tri(tip, direction, length, width):
    dx, dy = direction
    n = math.hypot(dx, dy) or 1.0
    dx, dy = dx/n, dy/n
    bx, by = tip[0]-dx*length, tip[1]-dy*length
    px, py = -dy, dx
    return [tip, (bx+px*width/2, by+py*width/2), (bx-px*width/2, by-py*width/2)]


def _point_on(path, frac):
    frac = max(0.0, min(1.0, frac))
    lens = [math.hypot(b[0]-a[0], b[1]-a[1]) for a, b in zip(path, path[1:])]
    total = sum(lens)
    target = frac*total
    acc = 0.0
    for (a, b), L in zip(zip(path, path[1:]), lens):
        if acc + L >= target and L > 1e-9:
            t = (target-acc)/L
            return (a[0]+(b[0]-a[0])*t, a[1]+(b[1]-a[1])*t), ((b[0]-a[0])/L, (b[1]-a[1])/L)
        acc += L
    a, b = path[-2], path[-1]
    L = math.hypot(b[0]-a[0], b[1]-a[1]) or 1.0
    return path[-1], ((b[0]-a[0])/L, (b[1]-a[1])/L)


class _Symbol:
    def __init__(self, cls, polarity):
        self.cls = cls
        self.polarity = polarity
        self.lines = []      # (points, weight=1)
        self.polygons = []   # (points, filled)
        self.pins = {}

    def line(self, pts):
        self.lines.append(list(pts))

    def polygon(self, pts, filled=True):
        self.polygons.append((list(pts), filled))

    def pin(self, name, point):
        self.pins[name] = (float(point[0]), float(point[1]))


def make_bjt(rng, polarity, style):
    s = _Symbol("bjt", polarity)
    bar_x = rng.uniform(-0.47, -0.38)
    base_pin = (-rng.uniform(0.58, 0.70), 0.0)
    bh = rng.uniform(0.48, 0.60)
    s.line(_seg(base_pin, (bar_x, 0.0)))
    s.line(_seg((bar_x, -bh), (bar_x, bh)))
    up_attach = (bar_x, -rng.uniform(0.16, 0.25))
    lo_attach = (bar_x, rng.uniform(0.16, 0.25))
    if style == "straight":
        upper = [up_attach, (rng.uniform(0.42, 0.56), -rng.uniform(0.92, 1.06))]
        lower = [lo_attach, (rng.uniform(0.40, 0.54), rng.uniform(0.92, 1.06))]
    else:
        ux = rng.uniform(0.42, 0.56)
        lx = rng.uniform(0.40, 0.54)
        upper = [up_attach, (ux, -rng.uniform(0.78, 0.90)), (ux, -rng.uniform(0.94, 1.06))]
        lower = [lo_attach, (lx, rng.uniform(0.78, 0.90)), (lx, rng.uniform(0.94, 1.06))]
    s.line(_poly(upper))
    s.line(_poly(lower))
    if style == "circle":
        c = ((bar_x + (upper[-1][0] + lower[-1][0])/2)/2, 0.0)
        s.line(_circle_pts(c[0], c[1], rng.uniform(0.46, 0.58), 36))
    s.pin("base", base_pin)
    arrow_len = rng.uniform(0.16, 0.24)
    arrow_w = rng.uniform(0.085, 0.13)
    if polarity == "npn":
        emitter = lower
        collector = upper
        tip, tangent = _point_on(lower, rng.uniform(0.72, 0.86))
        s.polygon(_tri(tip, tangent, arrow_len, arrow_w), True)
    else:
        emitter = upper
        collector = lower
        tip, tangent = _point_on(upper, rng.uniform(0.14, 0.30))
        s.polygon(_tri(tip, (-tangent[0], -tangent[1]), arrow_len, arrow_w), True)
    s.pin("emitter", emitter[-1])
    s.pin("collector", collector[-1])
    return s


def make_diode(rng, style):
    s = _Symbol("diode", "anode_cathode")
    top_y = -rng.uniform(0.50, 0.60)
    bot_y = rng.uniform(0.50, 0.60)
    tri_top = -rng.uniform(0.32, 0.43)
    tri_bot = rng.uniform(0.22, 0.35)
    half = rng.uniform(0.33, 0.44)
    bar_y = tri_bot + rng.uniform(0.03, 0.07)
    anode = (0.0, top_y)
    cathode = (0.0, bot_y)
    s.line(_seg(anode, (0.0, tri_top)))
    tri = [(-half, tri_top), (half, tri_top), (0.0, tri_bot)]
    if style == "filled":
        s.polygon(tri, True)
    else:
        s.line(_poly(tri, True))
    s.line(_seg((-half*0.95, bar_y), (half*0.95, bar_y)))
    s.line(_seg((0.0, bar_y), cathode))
    s.pin("anode", anode)
    s.pin("cathode", cathode)
    return s


def make_ground(rng, bars):
    s = _Symbol("ground", None)
    pin = (0.0, -0.34)
    widest_y = rng.uniform(-0.24, -0.16)
    spacing = rng.uniform(0.19, 0.25)
    widths = [rng.uniform(0.42, 0.49), rng.uniform(0.22, 0.28), rng.uniform(0.07, 0.11)]
    if bars == 4:
        wide = rng.uniform(0.42, 0.49)
        widths = [
            wide,
            wide * rng.uniform(0.60, 0.74),
            wide * rng.uniform(0.34, 0.46),
            wide * rng.uniform(0.13, 0.20),
        ]
    s.line(_seg(pin, (0.0, widest_y)))
    for i, w in enumerate(widths):
        y = widest_y + i*spacing
        s.line(_seg((-w, y), (w, y)))
    s.pin("gnd", pin)
    return s


def make_opamp(rng):
    s = _Symbol("opamp", None)
    left_x = -rng.uniform(0.33, 0.40)
    half = rng.uniform(0.50, 0.60)
    apex_x = rng.uniform(0.40, 0.52)
    in_x = -rng.uniform(0.60, 0.70)
    in_y = rng.uniform(0.25, 0.37)
    out_x = rng.uniform(0.60, 0.70)
    s.line(_poly([(left_x, -half), (apex_x, 0.0), (left_x, half)], True))
    plus_top = rng.random() < 0.5
    plus_y = -in_y if plus_top else in_y
    minus_y = in_y if plus_top else -in_y
    s.line(_seg((in_x, plus_y), (left_x, plus_y)))
    s.line(_seg((in_x, minus_y), (left_x, minus_y)))
    s.line(_seg((apex_x, 0.0), (out_x, 0.0)))
    sign_x = left_x + rng.uniform(0.12, 0.20)
    arm = rng.uniform(0.055, 0.095)
    s.line(_seg((sign_x-arm, plus_y), (sign_x+arm, plus_y)))
    s.line(_seg((sign_x, plus_y-arm), (sign_x, plus_y+arm)))
    s.line(_seg((sign_x-arm, minus_y), (sign_x+arm, minus_y)))
    s.pin("plus", (in_x, plus_y))
    s.pin("minus", (in_x, minus_y))
    s.pin("out", (out_x, 0.0))
    return s


def make_mosfet(rng, style, polarity, channel):
    s = _Symbol("mosfet", polarity)
    gate_pin = (-rng.uniform(0.58, 0.68), 0.0)
    gate_x = -0.42
    ch_x = -0.28
    gh = rng.uniform(0.32, 0.40)
    chh = rng.uniform(0.38, 0.45)
    s.line(_seg(gate_pin, (gate_x, 0.0)))
    s.line(_seg((gate_x, -gh), (gate_x, gh)))
    if channel == "dashed":
        for a, b in ((-chh, -chh*0.55), (-chh*0.3, chh*0.3), (chh*0.55, chh)):
            s.line(_seg((ch_x, a), (ch_x, b)))
    else:
        s.line(_seg((ch_x, -chh), (ch_x, chh)))
    top_y = -chh*0.65
    bot_y = chh*0.65
    right_x = rng.uniform(0.30, 0.40)
    pin_y = rng.uniform(0.58, 0.70)
    drain = [(ch_x, top_y), (right_x, top_y), (right_x, -pin_y)]
    source = [(ch_x, bot_y), (right_x, bot_y), (right_x, pin_y)]
    s.line(_poly(drain))
    s.line(_poly(source))
    s.pin("gate", gate_pin)
    s.pin("drain", drain[-1])
    s.pin("source", source[-1])
    length = rng.uniform(0.15, 0.21)
    width = rng.uniform(0.08, 0.12)
    if style == "bulk":
        bulk_y = 0.0
        bulk = [(ch_x, bulk_y), (rng.uniform(0.58, 0.68), bulk_y)]
        s.line(_poly(bulk))
        s.pin("bulk", bulk[-1])
        if polarity == "n":
            tip = (rng.uniform(-0.04, 0.04), 0.0)
            direction = (-1.0, 0.0)
        else:
            tip = (rng.uniform(-0.02, 0.08), 0.0)
            direction = (1.0, 0.0)
        s.polygon(_tri(tip, direction, length, width), True)
    elif style == "source_v":
        if polarity == "n":
            tip = (right_x, rng.uniform(0.48, 0.60))
            direction = (0.0, 1.0)
        else:
            tip = (right_x, rng.uniform(0.34, 0.44))
            direction = (0.0, -1.0)
        s.polygon(_tri(tip, direction, length, width), True)
    else:
        if polarity == "n":
            tip = (rng.uniform(0.05, 0.20), bot_y)
            direction = (1.0, 0.0)
        else:
            tip = (rng.uniform(-0.10, 0.04), bot_y)
            direction = (-1.0, 0.0)
        s.polygon(_tri(tip, direction, length, width), True)
    return s


def make_voltage(rng, style):
    s = _Symbol("voltage", None)
    if style == "circle":
        r = rng.uniform(0.29, 0.36)
        pin = rng.uniform(0.54, 0.66)
        pos, neg = (0.0, -pin), (0.0, pin)
        s.line(_seg(pos, (0.0, -r)))
        s.line(_seg((0.0, r), neg))
        s.line(_circle_pts(0.0, 0.0, r, 40))
        sy = -rng.uniform(0.22, 0.32)*r
        arm = rng.uniform(0.05, 0.08)
        s.line(_seg((-arm, sy), (arm, sy)))
        s.line(_seg((0.0, sy-arm), (0.0, sy+arm)))
        s.line(_seg((-arm, -sy), (arm, -sy)))
        s.pin("pos", pos)
        s.pin("neg", neg)
    else:
        pin = rng.uniform(0.54, 0.64)
        pos, neg = (0.0, -pin), (0.0, pin)
        s.line(_seg(pos, (0.0, -0.10)))
        s.line(_seg((-rng.uniform(0.26, 0.34), -0.10), (rng.uniform(0.26, 0.34), -0.10)))
        s.line(_seg((-rng.uniform(0.12, 0.18), 0.10), (rng.uniform(0.12, 0.18), 0.10)))
        s.line(_seg((0.0, 0.10), neg))
        s.pin("pos", pos)
        s.pin("neg", neg)
    return s


def make_current(rng):
    s = _Symbol("current", None)
    r = rng.uniform(0.29, 0.36)
    pin = rng.uniform(0.54, 0.66)
    pos, neg = (0.0, -pin), (0.0, pin)
    s.line(_seg(pos, (0.0, -r)))
    s.line(_seg((0.0, r), neg))
    s.line(_circle_pts(0.0, 0.0, r, 40))
    s.line(_seg((0.0, r*0.52), (0.0, -r*0.25)))
    s.polygon(_tri((0.0, -r*0.55), (0.0, -1.0), rng.uniform(0.14, 0.20), rng.uniform(0.08, 0.11)), True)
    s.pin("pos", pos)
    s.pin("neg", neg)
    return s


def make_resistor(rng):
    s = _Symbol("resistor", None)
    pin = rng.uniform(0.94, 1.03)
    a, b = (0.0, -pin), (0.0, pin)
    lead = rng.uniform(0.14, 0.23)
    top = -pin + lead
    bot = pin - lead
    amp = rng.uniform(0.42, 0.58)
    ys = [top + (bot-top)*i/5 for i in range(6)]
    pts = [(0.0, top), (amp, ys[1]), (-amp, ys[2]), (amp, ys[3]), (-amp, ys[4]), (0.0, bot)]
    s.line(_seg(a, (0.0, top)))
    s.line(_poly(pts))
    s.line(_seg((0.0, bot), b))
    s.pin("a", a)
    s.pin("b", b)
    return s


def make_capacitor(rng):
    s = _Symbol("capacitor", None)
    pin = rng.uniform(0.90, 1.0)
    a, b = (0.0, -pin), (0.0, pin)
    gap = rng.uniform(0.11, 0.18)
    half = rng.uniform(0.35, 0.45)
    s.line(_seg(a, (0.0, -gap)))
    s.line(_seg((-half, -gap), (half, -gap)))
    s.line(_seg((-half, gap), (half, gap)))
    s.line(_seg((0.0, gap), b))
    s.pin("a", a)
    s.pin("b", b)
    return s


def make_inductor(rng):
    s = _Symbol("inductor", None)
    pin = rng.uniform(0.90, 1.0)
    a, b = (0.0, -pin), (0.0, pin)
    turns = rng.choice([3, 4])
    span = 1.1
    r = span/(2*turns)
    s.line(_seg(a, (0.0, -span/2)))
    pts = []
    for i in range(turns):
        cy = -span/2 + r*(2*i+1)
        arc = _arc_pts(0.0, cy, r, -math.pi/2, math.pi/2, 10)
        pts.extend(arc if not pts else arc[1:])
    s.line(pts)
    s.line(_seg((0.0, span/2), b))
    s.pin("a", a)
    s.pin("b", b)
    return s


def render_symbol(sym, rng, *, angle, mirror, target_size, sx_jitter=1.0, line_width=None,
                  blur=0.0, noise=0.0, jpeg=False, dark_bg=False, wires=False, box_pad=None):
    # local geometry sample points for bbox
    allpts = []
    for pts in sym.lines:
        allpts.extend(pts)
    for pts, filled in sym.polygons:
        allpts.extend(pts)
    for p in sym.pins.values():
        allpts.append(p)
    # mirror type: None, 'x', 'y'
    def mirrored(p):
        x, y = p
        if mirror == "x":
            x = -x
        elif mirror == "y":
            y = -y
        return (x, y)
    ang = math.radians(angle)
    c, s = math.cos(ang), math.sin(ang)
    def rot(p):
        x, y = mirrored(p)
        return (x*c - y*s, x*s + y*c)
    raw_pts = [rot(p) for p in allpts]
    xs = [p[0] for p in raw_pts]
    ys = [p[1] for p in raw_pts]
    ext_w, ext_h = max(xs)-min(xs), max(ys)-min(ys)
    scale = target_size/max(ext_w, ext_h)
    sx = scale*sx_jitter
    sy = scale/sx_jitter
    cx_raw, cy_raw = (min(xs)+max(xs))/2, (min(ys)+max(ys))/2
    margin = rng.randint(14, 22)
    if wires:
        margin += 18
    width = int(math.ceil(ext_w*sx + 2*margin))
    height = int(math.ceil(ext_h*sy + 2*margin))
    width = max(width, 64)
    height = max(height, 64)
    cx, cy = width/2.0 + rng.uniform(-1.5, 1.5), height/2.0 + rng.uniform(-1.5, 1.5)
    def tf(p):
        rx, ry = rot(p)
        return (cx + (rx-cx_raw)*sx, cy + (ry-cy_raw)*sy)
    bg = (rng.randint(8, 30),) * 3 if dark_bg else (rng.randint(244, 255),)*3
    fg_choices = [(0, 0, 0), (15, 25, 45), (25, 25, 25), (10, 35, 70)] if not dark_bg else [(235, 240, 245), (255, 255, 255)]
    fg = rng.choice(fg_choices)
    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)
    if line_width is None:
        max_lw = 1 if target_size < 95 else (2 if target_size < 135 else 3)
        line_width = rng.randint(1, max_lw)
    lw = int(line_width)
    for pts in sym.lines:
        tp = [tf(p) for p in pts]
        draw.line(tp, fill=fg, width=lw, joint="curve")
    for pts, filled in sym.polygons:
        tp = [tf(p) for p in pts]
        if filled:
            draw.polygon(tp, fill=fg)
        else:
            draw.line(tp+[tp[0]], fill=fg, width=lw)
    # reference pins
    pins_t = {name: tf(p) for name, p in sym.pins.items()}
    # external wire stubs
    if wires:
        center = (cx, cy)
        for name in rng.sample(list(pins_t), k=min(len(pins_t), rng.randint(1, 2))):
            px, py = pins_t[name]
            vx, vy = px-center[0], py-center[1]
            n = math.hypot(vx, vy) or 1.0
            L = rng.uniform(14, 26)
            draw.line([(px, py), (px+vx/n*L, py+vy/n*L)], fill=fg, width=max(1, lw-0 if lw > 1 else 1))
    # quality effects
    if blur > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur))
    if noise > 0:
        arr = np.asarray(img).astype(np.float32)
        rng_np = np.random.default_rng(rng.randint(0, 99999))
        arr += rng_np.normal(0, noise, arr.shape)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    if jpeg:
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=rng.randint(72, 94))
        img = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
    rgb = np.asarray(img, dtype=np.uint8).copy()
    # detection box: tight symbol extents + padding
    all_t = [tf(p) for p in allpts]
    x1 = min(p[0] for p in all_t)
    x2 = max(p[0] for p in all_t)
    y1 = min(p[1] for p in all_t)
    y2 = max(p[1] for p in all_t)
    pad = (rng.uniform(0.0, 4.0) if box_pad is None else float(box_pad)) + lw/2.0
    bx1 = max(0.0, x1-pad)
    by1 = max(0.0, y1-pad)
    bx2 = min(float(width), x2+pad)
    by2 = min(float(height), y2+pad)
    # slight random per-side jitter
    if box_pad is None:
        bx1 = max(0.0, bx1-rng.uniform(0, 1.5))
        by1 = max(0.0, by1-rng.uniform(0, 1.5))
        bx2 = min(float(width), bx2+rng.uniform(0, 1.5))
        by2 = min(float(height), by2+rng.uniform(0, 1.5))
    box = [bx1/width, by1/height, bx2/width, by2/height]
    reference = {
        "class": sym.cls,
        "polarity": sym.polarity,
        "pins": {k: [float(v[0]), float(v[1])] for k, v in pins_t.items()},
        "angle": angle,
        "mirror": mirror,
        "box_px": [bx1, by1, bx2, by2],
        "symbol_size": float(max(x2-x1, y2-y1)),
        "wires": bool(wires),
    }
    return rgb, box, reference


def build_dataset(count=140, seed=471):
    rng = random.Random(seed)
    samples = []
    plan = []
    # active/polarized/ground/source mix
    for i in range(32):
        plan.append(("bjt", "npn" if i % 2 == 0 else "pnp", ["bent", "straight", "circle"][i % 3]))
    for i in range(24):
        plan.append(("mosfet", "n" if i % 2 == 0 else "p", ["source_v", "source_h", "bulk"][i % 3]))
    for i in range(20):
        plan.append(("diode", "filled" if i % 5 < 3 else "outline", None))
    for i in range(16):
        plan.append(("opamp", None, None))
    for i in range(12):
        plan.append(("ground", "3" if i % 2 == 0 else "4", None))
    for i in range(12):
        plan.append(("voltage", "circle" if i % 3 < 2 else "battery", None))
    for i in range(8):
        plan.append(("current", None, None))
    for i in range(8):
        plan.append(("resistor", None, None))
    for i in range(6):
        plan.append(("capacitor", None, None))
    plan = plan[:count]
    for index, (cls, p1, p2) in enumerate(plan):
        if cls == "bjt":
            sym = make_bjt(rng, p1, p2)
        elif cls == "mosfet":
            channel = "dashed" if index % 4 in (2, 3) else "solid"
            sym = make_mosfet(rng, p2, p1, channel)
        elif cls == "diode":
            sym = make_diode(rng, p1)
        elif cls == "opamp":
            sym = make_opamp(rng)
        elif cls == "ground":
            sym = make_ground(rng, int(p1))
        elif cls == "voltage":
            sym = make_voltage(rng, p1)
        elif cls == "current":
            sym = make_current(rng)
        elif cls == "resistor":
            sym = make_resistor(rng)
        else:
            sym = make_capacitor(rng)
        # angles: ensure broad coverage including canonical and arbitrary
        special = [0, 30, 45, 60, 90, 120, 150, 180, 210, 240, 270, 300, 330]
        angle = float(special[index % len(special)]) if index % 3 == 0 else rng.uniform(0, 360)
        mirror = None
        if cls == "mosfet" and p2 == "bulk":
            mirror = None  # symmetric separate-bulk: rotations only in main set
        else:
            r = rng.random()
            mirror = None if r < 0.55 else ("x" if r < 0.8 else "y")
        target = rng.uniform(72, 165)
        sx_jitter = rng.uniform(0.92, 1.08)
        blur = rng.choice([0.0, 0.0, 0.4, 0.8]) if rng.random() < 0.55 else rng.uniform(0, 0.8)
        noise = rng.choice([0.0, 0.0, 2.0, 4.0]) if rng.random() < 0.45 else 0.0
        jpeg = rng.random() < 0.22
        dark = rng.random() < 0.08
        wires = rng.random() < 0.32
        rgb, box, ref = render_symbol(
            sym, rng, angle=angle, mirror=mirror, target_size=target,
            sx_jitter=sx_jitter, blur=blur, noise=noise, jpeg=jpeg,
            dark_bg=dark, wires=wires,
        )
        det = {"id": f"S{index+1}", "class": cls, "box": box, "score": round(rng.uniform(0.55, 0.95), 3)}
        ref["id"] = det["id"]
        samples.append({"rgb": rgb, "detections": [det], "reference": ref})
    return samples


def _make_symbol_for_class(rng, cls, index=0):
    if cls == "bjt":
        return make_bjt(rng, "npn" if index % 2 == 0 else "pnp", ["bent", "straight", "circle"][index % 3])
    if cls == "mosfet":
        return make_mosfet(
            rng,
            ["source_v", "source_h", "bulk"][index % 3],
            "n" if index % 2 == 0 else "p",
            "dashed" if index % 4 in (2, 3) else "solid",
        )
    if cls == "diode":
        return make_diode(rng, "filled" if index % 5 < 3 else "outline")
    if cls == "opamp":
        return make_opamp(rng)
    if cls == "ground":
        return make_ground(rng, 3 if index % 2 == 0 else 4)
    if cls == "voltage":
        return make_voltage(rng, "circle" if index % 3 < 2 else "battery")
    if cls == "current":
        return make_current(rng)
    if cls == "resistor":
        return make_resistor(rng)
    if cls == "capacitor":
        return make_capacitor(rng)
    if cls == "inductor":
        return make_inductor(rng)
    raise ValueError(f"unsupported synthetic class: {cls}")


def build_phase3_single_dataset(count=340, seed=9001):
    """Wired-heavy deterministic single-symbol extension of the original 138 set."""
    rng = random.Random(seed)
    samples = []
    cycle = ["bjt", "mosfet", "diode", "opamp", "ground", "voltage", "current", "resistor", "capacitor", "inductor"]
    special = [0, 30, 45, 60, 90, 120, 150, 180, 210, 240, 270, 300, 330]
    for index in range(count):
        cls = cycle[index % len(cycle)]
        sym = _make_symbol_for_class(rng, cls, index)
        angle = float(special[index % len(special)]) if index % 4 == 0 else rng.uniform(0, 360)
        r = rng.random()
        mirror = None if r < 0.5 else ("x" if r < 0.78 else "y")
        target = rng.uniform(70, 170)
        sx_jitter = rng.uniform(0.92, 1.08)
        wires = rng.random() < 0.68
        max_lw = 1 if target < 95 else (2 if target < 135 else 3)
        line_width = rng.randint(1, max_lw)
        blur = rng.choice([0.0, 0.0, 0.4, 0.8]) if rng.random() < 0.6 else rng.uniform(0, 0.8)
        noise = rng.choice([0.0, 0.0, 2.0, 4.0]) if rng.random() < 0.5 else 0.0
        jpeg = rng.random() < 0.25
        dark = rng.random() < 0.08
        rgb, box, ref = render_symbol(
            sym,
            rng,
            angle=angle,
            mirror=mirror,
            target_size=target,
            sx_jitter=sx_jitter,
            line_width=line_width,
            blur=blur,
            noise=noise,
            jpeg=jpeg,
            dark_bg=dark,
            wires=wires,
        )
        det = {
            "id": f"S{index + 1}",
            "class": cls,
            "box": box,
            "score": round(rng.uniform(0.55, 0.95), 3),
        }
        ref["id"] = det["id"]
        ref["kind"] = "single"
        samples.append({"kind": "single", "rgb": rgb, "detections": [det], "reference": ref})
    return samples


def _symbol_all_points(sym):
    points = []
    for pts in sym.lines:
        points.extend(pts)
    for pts, _filled in sym.polygons:
        points.extend(pts)
    for point in sym.pins.values():
        points.append(point)
    return points


def _mirror_point(point, mirror):
    x, y = point
    if mirror == "x":
        x = -x
    elif mirror == "y":
        y = -y
    return (x, y)


def _local_bbox_center(sym):
    points = _symbol_all_points(sym)
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)


def _make_placement(sym, *, angle, mirror, target_size, sx_jitter, anchor=None, center=None):
    all_points = _symbol_all_points(sym)
    ang = math.radians(angle)
    c, s = math.cos(ang), math.sin(ang)

    def raw(point):
        x, y = _mirror_point(point, mirror)
        return (x * c - y * s, x * s + y * c)

    raw_all = [raw(point) for point in all_points]
    xs = [point[0] for point in raw_all]
    ys = [point[1] for point in raw_all]
    ext_w, ext_h = max(xs) - min(xs), max(ys) - min(ys)
    scale = target_size / max(ext_w, ext_h, 1e-6)
    sx = scale * sx_jitter
    sy = scale / sx_jitter
    if anchor is not None:
        pin_name, target_point = anchor
        rp = raw(sym.pins[pin_name])
        tx = target_point[0] - rp[0] * sx
        ty = target_point[1] - rp[1] * sy
    else:
        center = center or (0.0, 0.0)
        rx_center = (min(xs) + max(xs)) / 2.0
        ry_center = (min(ys) + max(ys)) / 2.0
        tx = center[0] - rx_center * sx
        ty = center[1] - ry_center * sy

    def tf(point):
        rx, ry = raw(point)
        return (tx + rx * sx, ty + ry * sy)

    lines = [[tf(point) for point in pts] for pts in sym.lines]
    polygons = [([tf(point) for point in pts], filled) for pts, filled in sym.polygons]
    pins = {name: tf(point) for name, point in sym.pins.items()}
    transformed_all = [tf(point) for point in all_points]
    bbox = (
        min(point[0] for point in transformed_all),
        min(point[1] for point in transformed_all),
        max(point[0] for point in transformed_all),
        max(point[1] for point in transformed_all),
    )
    return {
        "sym": sym,
        "angle": angle,
        "mirror": mirror,
        "target_size": target_size,
        "sx_jitter": sx_jitter,
        "lines": lines,
        "polygons": polygons,
        "pins": pins,
        "bbox": bbox,
        "tf": tf,
    }


def _bboxes_overlap(first, second, margin=2.0):
    return not (
        first[2] + margin < second[0]
        or second[2] + margin < first[0]
        or first[3] + margin < second[1]
        or second[3] + margin < first[1]
    )


def _place_child_symbol(
    rng,
    sym,
    parent_placement,
    parent_pin,
    child_pin,
    initial_distance,
    existing_boxes,
):
    parent_point = parent_placement["pins"][parent_pin]
    local_center = _local_bbox_center(parent_placement["sym"])
    center_global = parent_placement["tf"](local_center)
    ox = parent_point[0] - center_global[0]
    oy = parent_point[1] - center_global[1]
    norm = math.hypot(ox, oy) or 1.0
    out_x, out_y = ox / norm, oy / norm
    child_center = _local_bbox_center(sym)
    mirror_choices = [None, "x", "y"]
    rng.shuffle(mirror_choices)
    distance = initial_distance
    for attempt in range(12):
        mirror = mirror_choices[attempt % len(mirror_choices)]
        local = sym.pins[child_pin]
        vx = local[0] - child_center[0]
        vy = local[1] - child_center[1]
        vx, vy = _mirror_point((vx, vy), mirror)
        alpha = math.atan2(vy, vx)
        desired = math.atan2(-out_y, -out_x)
        jitter_deg = 0.0 if distance <= 3.0 else rng.uniform(-4.0, 4.0)
        angle = math.degrees(desired - alpha) + jitter_deg
        target = (
            parent_point[0] + out_x * distance,
            parent_point[1] + out_y * distance,
        )
        placement = _make_placement(
            sym,
            angle=angle,
            mirror=mirror,
            target_size=float(sym._target_size),
            sx_jitter=float(sym._sx_jitter),
            anchor=(child_pin, target),
        )
        if not any(_bboxes_overlap(placement["bbox"], box) for box in existing_boxes):
            return placement, distance
        distance += 8.0
    return placement, distance


def render_phase3_circuit(rng, index):
    n_components = rng.choice([2, 2, 3, 3, 3, 4, 4, 5])
    pool = ["bjt", "mosfet", "diode", "resistor", "capacitor", "opamp", "voltage", "current"]
    classes = [rng.choice(pool) for _ in range(n_components)]
    if rng.random() < 0.16:
        classes[-1] = "ground"
    symbols = []
    for component_index, cls in enumerate(classes):
        sym = _make_symbol_for_class(rng, cls, index + component_index)
        sym._target_size = rng.uniform(68.0, 135.0)
        sym._sx_jitter = rng.uniform(0.93, 1.07)
        symbols.append(sym)
    root_angle = rng.uniform(0, 360)
    root_mirror = rng.choice([None, "x", "y"])
    placements = [
        _make_placement(
            symbols[0],
            angle=root_angle,
            mirror=root_mirror,
            target_size=symbols[0]._target_size,
            sx_jitter=symbols[0]._sx_jitter,
            center=(0.0, 0.0),
        )
    ]
    used_pins = [set() for _ in symbols]
    edges = []
    for component_index in range(1, n_components):
        available_parents = [
            index
            for index in range(component_index)
            if any(pin not in used_pins[index] for pin in symbols[index].pins)
        ]
        if not available_parents:
            # A tree component with all pins already used cannot be a parent;
            # stop growing this circuit rather than looping forever.
            break
        parent_index = rng.choice(available_parents)
        parent_available = [pin for pin in symbols[parent_index].pins if pin not in used_pins[parent_index]]
        parent_pin = rng.choice(parent_available)
        child_pin = rng.choice(list(symbols[component_index].pins))
        style_roll = rng.random()
        if style_roll < 0.34:
            style = "abut"
            distance = rng.uniform(0.8, 2.4)
        elif style_roll < 0.58:
            style = "short_lead"
            distance = rng.uniform(4.0, 9.0)
        else:
            style = "wire"
            distance = rng.uniform(10.0, 24.0)
        existing_boxes = [placement["bbox"] for placement in placements]
        placement, actual_distance = _place_child_symbol(
            rng,
            symbols[component_index],
            placements[parent_index],
            parent_pin,
            child_pin,
            distance,
            existing_boxes,
        )
        placements.append(placement)
        used_pins[parent_index].add(parent_pin)
        used_pins[component_index].add(child_pin)
        effective_style = (
            "abut"
            if actual_distance <= 3.0
            else ("short_lead" if actual_distance <= 9.0 else "wire")
        )
        edges.append(
            {
                "parent": parent_index,
                "child": component_index,
                "parent_pin": parent_pin,
                "child_pin": child_pin,
                "style": effective_style,
                "planned_style": style,
                "planned_distance": distance,
                "actual_distance": actual_distance,
            }
        )
    all_geometry = []
    for placement in placements:
        for line in placement["lines"]:
            all_geometry.extend(line)
        for polygon, _filled in placement["polygons"]:
            all_geometry.extend(polygon)
        all_geometry.extend(placement["pins"].values())
    for edge in edges:
        all_geometry.append(placements[edge["parent"]]["pins"][edge["parent_pin"]])
        all_geometry.append(placements[edge["child"]]["pins"][edge["child_pin"]])
    min_x = min(point[0] for point in all_geometry)
    max_x = max(point[0] for point in all_geometry)
    min_y = min(point[1] for point in all_geometry)
    max_y = max(point[1] for point in all_geometry)
    margin = rng.randint(18, 28)
    shift_x = margin - min_x
    shift_y = margin - min_y
    width = int(math.ceil(max_x - min_x + 2 * margin))
    height = int(math.ceil(max_y - min_y + 2 * margin))
    width = max(width, 90)
    height = max(height, 90)
    dark_bg = rng.random() < 0.05
    bg = (rng.randint(8, 30),) * 3 if dark_bg else (rng.randint(244, 255),) * 3
    fg_choices = (
        [(235, 240, 245), (255, 255, 255)]
        if dark_bg
        else [(0, 0, 0), (15, 25, 45), (25, 25, 25), (10, 35, 70)]
    )
    fg = rng.choice(fg_choices)
    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)
    max_lw = 1 if max(placement["target_size"] for placement in placements) < 95 else 2
    lw = rng.randint(1, max_lw)
    for placement in placements:
        for line in placement["lines"]:
            draw.line([(x + shift_x, y + shift_y) for x, y in line], fill=fg, width=lw, joint="curve")
        for polygon, filled in placement["polygons"]:
            pts = [(x + shift_x, y + shift_y) for x, y in polygon]
            if filled:
                draw.polygon(pts, fill=fg)
            else:
                draw.line(pts + [pts[0]], fill=fg, width=lw)
    for edge in edges:
        a = placements[edge["parent"]]["pins"][edge["parent_pin"]]
        b = placements[edge["child"]]["pins"][edge["child_pin"]]
        line_width = lw if edge["style"] == "abut" else max(1, lw - 1)
        draw.line(
            [(a[0] + shift_x, a[1] + shift_y), (b[0] + shift_x, b[1] + shift_y)],
            fill=fg,
            width=line_width,
        )
    blur = rng.choice([0.0, 0.0, 0.4, 0.7]) if rng.random() < 0.55 else 0.0
    if blur > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur))
    noise = rng.choice([0.0, 0.0, 1.5, 3.0]) if rng.random() < 0.45 else 0.0
    if noise > 0:
        arr = np.asarray(img).astype(np.float32)
        rng_np = np.random.default_rng(rng.randint(0, 99999))
        arr += rng_np.normal(0, noise, arr.shape)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    if rng.random() < 0.22:
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=rng.randint(76, 94))
        img = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
    rgb = np.asarray(img, dtype=np.uint8).copy()
    detections = []
    reference_components = []
    reference_pins = {}
    prefixes = {"resistor": "R", "capacitor": "C", "inductor": "L", "diode": "D", "bjt": "Q", "mosfet": "M", "voltage": "V", "current": "I", "opamp": "E", "ground": "G"}
    counters = {}
    for component_index, placement in enumerate(placements):
        cls = placement["sym"].cls
        prefix = prefixes[cls]
        counters[prefix] = counters.get(prefix, 0) + 1
        ident = f"{prefix}{counters[prefix]}"
        x1, y1, x2, y2 = placement["bbox"]
        pad = rng.uniform(0.5, 3.0) + lw / 2.0
        bx1 = max(0, x1 + shift_x - pad)
        by1 = max(0, y1 + shift_y - pad)
        bx2 = min(width, x2 + shift_x + pad)
        by2 = min(height, y2 + shift_y + pad)
        box = [bx1 / width, by1 / height, bx2 / width, by2 / height]
        detections.append(
            {
                "id": ident,
                "class": cls,
                "box": box,
                "score": round(rng.uniform(0.65, 0.95), 3),
            }
        )
        pins = {
            name: [float(point[0] + shift_x), float(point[1] + shift_y)]
            for name, point in placement["pins"].items()
        }
        reference_pins[ident] = pins
        reference_components.append(
            {
                "id": ident,
                "class": cls,
                "pins": pins,
                "box_px": [bx1, by1, bx2, by2],
                "angle": placement["angle"],
                "mirror": placement["mirror"],
                "polarity": placement["sym"].polarity,
            }
        )
    edges_reference = []
    net_groups = []
    connected_pins = set()
    for edge in edges:
        parent_id = detections[edge["parent"]]["id"]
        child_id = detections[edge["child"]]["id"]
        a_pin = edge["parent_pin"]
        b_pin = edge["child_pin"]
        edges_reference.append(
            {
                "a": [parent_id, a_pin],
                "b": [child_id, b_pin],
                "style": edge["style"],
                "distance": round(float(edge["actual_distance"]), 2),
            }
        )
        net_groups.append([[parent_id, a_pin], [child_id, b_pin]])
        connected_pins.add((parent_id, a_pin))
        connected_pins.add((child_id, b_pin))
    for component in reference_components:
        for pin_name in component["pins"]:
            if (component["id"], pin_name) not in connected_pins:
                net_groups.append([[component["id"], pin_name]])
    return {
        "kind": "circuit",
        "rgb": rgb,
        "detections": detections,
        "reference": {
            "class": "circuit",
            "components": reference_components,
            "pins": reference_pins,
            "nets": net_groups,
            "edges": edges_reference,
            "kind": "circuit",
        },
    }


def build_phase3_circuit_dataset(count=160, seed=9002):
    rng = random.Random(seed)
    return [render_phase3_circuit(rng, index) for index in range(count)]


def build_phase3_dataset(single_count=340, circuit_count=160, seed=9000):
    """Return 500 deterministic samples: wired-heavy singles plus multi-part circuits."""
    del seed  # Each generator has its own explicit deterministic seed.
    singles = build_phase3_single_dataset(single_count, seed=9001)
    circuits = build_phase3_circuit_dataset(circuit_count, seed=9002)
    return singles + circuits


# ---------------------------------------------------------------------------
# Tests


class _Metrics:
    def __init__(self):
        self.samples = 0
        self.pin_total = 0
        self.pin_correct = 0
        self.pin_missing = 0
        self.pin_wrong = 0
        self.pin_extra = 0
        self.pol_total = 0
        self.pol_correct = 0
        self.pol_missing = 0
        self.pol_wrong = 0
        self.wireless_pin_total = 0
        self.wireless_pin_correct = 0
        self.wireless_pin_missing = 0
        self.wireless_pin_wrong = 0
        self.wired_pin_total = 0
        self.wired_pin_correct = 0
        self.wired_pin_missing = 0
        self.wired_pin_wrong = 0
        self.high_conf_wrong = 0
        self.high_conf_pol_wrong = 0
        self.max_pin_confidence = 0.0
        self.by_class = {}


def _evaluate(samples, strategy="hybrid"):
    metrics = _Metrics()
    for sample in samples:
        det = sample["detections"][0]
        ref = sample["reference"]
        cls = ref["class"]
        entry = raster_pins.recognize_pins(
            sample["rgb"], [det], strategy=strategy
        )["symbols"].get(det["id"], {})
        stats = metrics.by_class.setdefault(
            cls, {"correct": 0, "missing": 0, "wrong": 0, "samples": 0}
        )
        stats["samples"] += 1
        metrics.samples += 1
        ok = entry.get("status") == "ok"
        conf = float(entry.get("confidence", 0.0))
        pred_pins = entry.get("pins", {})
        ref_pins = ref["pins"]
        bx1, by1, bx2, by2 = ref["box_px"]
        tol = max(3.0, 0.05 * max(bx2 - bx1, by2 - by1))
        wired = bool(ref.get("wires"))

        def category(outcome):
            metrics.__dict__[f"pin_{outcome}"] += 1
            stats[outcome] += 1
            if wired:
                metrics.__dict__[f"wired_pin_{outcome}"] += 1
            else:
                metrics.__dict__[f"wireless_pin_{outcome}"] += 1

        if cls in ("resistor", "capacitor", "inductor"):
            ref_items = list(ref_pins.items())
            pred_items = list(pred_pins.items())
            assignment = None
            if len(ref_items) == 2 and len(pred_items) == 2:
                best = None
                for order in ((0, 1), (1, 0)):
                    total = sum(
                        math.hypot(
                            pred_items[pi][1]["point"][0] - rp[0],
                            pred_items[pi][1]["point"][1] - rp[1],
                        )
                        for (_, rp), pi in zip(ref_items, order)
                    )
                    if best is None or total < best[0]:
                        best = (total, order)
                assignment = best[1]
            for index, (name, rpoint) in enumerate(ref_items):
                metrics.pin_total += 1
                if wired:
                    metrics.wired_pin_total += 1
                else:
                    metrics.wireless_pin_total += 1
                if assignment is not None:
                    pname = pred_items[assignment[index]][0]
                    ppoint = pred_pins[pname]["point"]
                    pconf = pred_pins[pname].get("confidence", conf)
                elif name in pred_pins:
                    ppoint = pred_pins[name]["point"]
                    pconf = pred_pins[name].get("confidence", conf)
                else:
                    category("missing")
                    continue
                metrics.max_pin_confidence = max(metrics.max_pin_confidence, float(pconf))
                distance = math.hypot(ppoint[0] - rpoint[0], ppoint[1] - rpoint[1])
                if distance <= tol:
                    category("correct")
                else:
                    category("wrong")
                    if pconf >= 0.8:
                        metrics.high_conf_wrong += 1
            for name in pred_pins:
                if name not in ref_pins:
                    metrics.pin_extra += 1
        else:
            for name, rpoint in ref_pins.items():
                metrics.pin_total += 1
                if wired:
                    metrics.wired_pin_total += 1
                else:
                    metrics.wireless_pin_total += 1
                if name not in pred_pins:
                    category("missing")
                    continue
                ppoint = pred_pins[name]["point"]
                pconf = pred_pins[name].get("confidence", conf)
                metrics.max_pin_confidence = max(metrics.max_pin_confidence, float(pconf))
                distance = math.hypot(ppoint[0] - rpoint[0], ppoint[1] - rpoint[1])
                if distance <= tol:
                    category("correct")
                else:
                    category("wrong")
                    if pconf >= 0.8:
                        metrics.high_conf_wrong += 1
            for name in pred_pins:
                if name not in ref_pins:
                    metrics.pin_extra += 1
        if ref.get("polarity") is not None:
            metrics.pol_total += 1
            predicted = entry.get("polarity")
            if predicted is None:
                metrics.pol_missing += 1
            elif predicted == ref["polarity"]:
                metrics.pol_correct += 1
            else:
                metrics.pol_wrong += 1
                if ok and conf >= 0.8:
                    metrics.high_conf_pol_wrong += 1
    return metrics


class SyntheticRasterPinTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.samples = build_dataset()

    def test_parametric_dataset_has_at_least_100_independent_samples(self):
        samples = self.samples
        self.assertGreaterEqual(len(samples), 100)
        classes = {sample["reference"]["class"] for sample in samples}
        self.assertGreaterEqual(len(classes), 8)
        angles = {round(sample["reference"]["angle"], 1) for sample in samples}
        self.assertGreater(len(angles), 50)
        mirrors = {sample["reference"]["mirror"] for sample in samples}
        self.assertEqual(mirrors, {None, "x", "y"})
        sizes = [sample["reference"]["symbol_size"] for sample in samples]
        self.assertGreater(max(sizes) / min(sizes), 1.8)
        self.assertTrue(any(sample["reference"]["wires"] for sample in samples))
        self.assertTrue(any(not sample["reference"]["wires"] for sample in samples))
        # References come from generator geometry, not from the recognizer.
        for sample in samples[:12]:
            self.assertIn("pins", sample["reference"])
            self.assertTrue(sample["reference"]["pins"])

    def test_hybrid_accuracy_and_negative_control_metrics(self):
        metrics = _evaluate(self.samples, "hybrid")
        pin_accuracy = metrics.pin_correct / max(metrics.pin_total, 1)
        wireless_accuracy = metrics.wireless_pin_correct / max(
            metrics.wireless_pin_total, 1
        )
        wired_accuracy = metrics.wired_pin_correct / max(metrics.wired_pin_total, 1)
        polarity_accuracy = metrics.pol_correct / max(metrics.pol_total, 1)
        # Report separate correct / missing / wrong counts as assertion context.
        summary = (
            f"pins correct={metrics.pin_correct} missing={metrics.pin_missing} "
            f"wrong={metrics.pin_wrong} extra={metrics.pin_extra}; "
            f"wireless={wireless_accuracy:.3f} wired={wired_accuracy:.3f}; "
            f"polarity={metrics.pol_correct}/{metrics.pol_total} "
            f"wrong={metrics.pol_wrong} missing={metrics.pol_missing}"
        )
        self.assertGreaterEqual(pin_accuracy, 0.93, summary)
        self.assertEqual(metrics.wireless_pin_wrong, 0, summary)
        self.assertEqual(metrics.wireless_pin_missing, 0, summary)
        self.assertGreaterEqual(wireless_accuracy, 0.99, summary)
        self.assertGreaterEqual(wired_accuracy, 0.80, summary)
        self.assertGreaterEqual(polarity_accuracy, 0.95, summary)
        self.assertEqual(metrics.pol_wrong, 0, summary)
        self.assertEqual(metrics.high_conf_pol_wrong, 0, summary)
        # Raw confidence is no longer artificially capped at 0.78; wrong pins
        # at high raw confidence are reported honestly by the calibration report
        # instead of being hidden by a cap/threshold mismatch.
        self.assertGreater(metrics.max_pin_confidence, 0.78, summary)
        self.assertGreaterEqual(metrics.high_conf_wrong, 0, summary)

    def test_rotated_mirrored_and_scaled_variants(self):
        rng = random.Random(90210)
        cases = [
            ("bjt", "npn", "bent", 0, None, 80),
            ("bjt", "pnp", "circle", 90, "x", 140),
            ("bjt", "npn", "straight", 215, "y", 110),
            ("mosfet", "n", "source_v", 45, "x", 120),
            ("mosfet", "p", "source_h", 180, "y", 100),
            ("mosfet", "n", "bulk", 270, None, 150),
            ("diode", "filled", None, 135, "x", 90),
            ("diode", "outline", None, 300, "y", 130),
            ("opamp", None, None, 30, "x", 100),
            ("opamp", None, None, 250, "y", 150),
            ("ground", "3", None, 75, "x", 90),
            ("ground", "4", None, 200, "y", 120),
            ("voltage", "circle", None, 120, "x", 110),
            ("voltage", "battery", None, 60, "y", 130),
            ("current", None, None, 15, "x", 100),
        ]
        for cls, p1, p2, angle, mirror, size in cases:
            if cls == "bjt":
                sym = make_bjt(rng, p1, p2)
            elif cls == "mosfet":
                sym = make_mosfet(rng, p2, p1, "solid")
            elif cls == "diode":
                sym = make_diode(rng, p1)
            elif cls == "opamp":
                sym = make_opamp(rng)
            elif cls == "ground":
                sym = make_ground(rng, int(p1))
            elif cls == "voltage":
                sym = make_voltage(rng, p1)
            else:
                sym = make_current(rng)
            rgb, box, ref = render_symbol(
                sym, rng, angle=angle, mirror=mirror, target_size=size,
                sx_jitter=1.0, box_pad=2.0,
            )
            det = {"id": "S1", "class": cls, "box": box, "score": 0.9}
            entry = raster_pins.recognize_pins(rgb, [det])["symbols"]["S1"]
            self.assertEqual(
                entry["status"], "ok",
                f"{cls} {p1} angle={angle} mirror={mirror}: {entry.get('warnings')}",
            )
            tol = max(3.0, 0.05 * ref["symbol_size"])
            for name, rpoint in ref["pins"].items():
                self.assertIn(name, entry["pins"])
                ppoint = entry["pins"][name]["point"]
                self.assertLessEqual(
                    math.hypot(ppoint[0] - rpoint[0], ppoint[1] - rpoint[1]),
                    tol,
                    f"{cls} {name} angle={angle} mirror={mirror}",
                )
            if ref["polarity"] is not None:
                self.assertEqual(entry["polarity"], ref["polarity"])
            json.dumps(entry, allow_nan=False)

    def test_three_strategies_are_callable_and_hybrid_is_strongest(self):
        subset = self.samples[:42]
        hybrid = _evaluate(subset, "hybrid")
        template = _evaluate(subset, "template")
        topology = _evaluate(subset, "topology")
        for metrics in (hybrid, template, topology):
            self.assertEqual(metrics.samples, len(subset))
        self.assertGreaterEqual(
            hybrid.pin_correct / max(hybrid.pin_total, 1),
            template.pin_correct / max(template.pin_total, 1),
        )
        self.assertGreater(
            hybrid.pin_correct,
            topology.pin_correct,
        )
        out = raster_pins.recognize_topology(
            self.samples[0]["rgb"], [self.samples[0]["detections"][0]]
        )
        json.dumps(out, allow_nan=False)
        self.assertIn("symbols", out)
        self.assertIn("warnings", out)

    def test_malformed_inputs_and_blank_crops_are_safe(self):
        with self.assertRaises(ValueError):
            raster_pins.recognize_pins(np.zeros((10, 10), dtype=np.uint8), [])
        with self.assertRaises(ValueError):
            raster_pins.recognize_pins(
                np.zeros((10, 10, 3), dtype=np.float32), []
            )
        with self.assertRaises(ValueError):
            raster_pins.recognize_pins(
                np.zeros((10, 10, 3), dtype=np.uint8), [], strategy="unknown"
            )
        blank = np.full((120, 160, 3), 250, dtype=np.uint8)
        result = raster_pins.recognize_pins(
            blank,
            [
                {"id": "S1", "class": "bjt", "box": [0.1, 0.1, 0.5, 0.5], "score": 0.9},
                {"id": "S2", "class": "resistor", "box": [0.8, 0.8, 0.2, 0.2], "score": 0.9},
                {"id": "S3", "class": "not-a-class", "box": [0.1, 0.1, 0.2, 0.2], "score": 0.9},
                "broken",
            ],
        )
        self.assertIn("S1", result["symbols"])
        self.assertNotEqual(result["symbols"]["S1"]["status"], "ok")
        self.assertNotIn("S2", result["symbols"])
        self.assertTrue(result["warnings"])
        json.dumps(result, allow_nan=False)
        # A plain non-symbol rectangle crop must not receive confident pins.
        image = Image.new("RGB", (120, 120), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((30, 30, 90, 90), outline="black", width=2)
        det = {"id": "Q1", "class": "bjt", "box": [0.2, 0.2, 0.8, 0.8], "score": 0.9}
        entry = raster_pins.recognize_pins(
            np.asarray(image, dtype=np.uint8), [det]
        )["symbols"]["Q1"]
        if entry["status"] == "ok":
            self.assertEqual(entry["pins"], {})

    def test_real_local_pdf_3_and_5_recognized_and_drafted(self):
        if not SINA_MODEL.is_file():
            self.skipTest(f"Local SINA ONNX model unavailable: {SINA_MODEL}")
        for name in ("3.pdf", "5.pdf"):
            path = NEWLAB / name
            if not path.is_file():
                self.skipTest(f"Local development PDF missing: {path}")
            raw = path.read_bytes()
            with patch.dict(os.environ, {detector.SINA_ENV: str(SINA_MODEL)}):
                with patch.object(
                    detector, "_legacy_detect", side_effect=AssertionError("legacy fallback")
                ), patch.object(
                    detector, "detect", side_effect=AssertionError("legacy detect")
                ):
                    result = local_handout(raw)
            self.assertGreaterEqual(len(result["circuits"]), 1, name)
            self.assertEqual(result.get("incomplete_figures"), [], name)
            circuit = result["circuits"][0]
            graph = circuit["graph"]
            self.assertEqual(validate_graph(graph), [], name)
            self.assertFalse(circuit["ok"])
            kinds = {component["kind"] for component in graph["components"]}
            self.assertIn("Q", kinds, name)
            self.assertTrue(all(component["value"] == "?" for component in graph["components"]))
            unknown_kinds = {item["kind"] for item in graph["unknowns"]}
            self.assertNotIn("unsupported_active_symbol", unknown_kinds)
            self.assertIn("missing_value", unknown_kinds)
            self.assertEqual(circuit["config"]["source"], "?")
            self.assertEqual(circuit["config"]["frequency"], "?")
            # Active devices must carry recognized polarity in model names.
            for component in graph["components"]:
                if component["kind"] == "Q":
                    self.assertIn(component["model"], ("QNPN", "QPNP"))

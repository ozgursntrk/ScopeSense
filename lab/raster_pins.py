"""Geometry-based pin, orientation and polarity recognition for raster symbols.

The module works on a cropped RGB image and SINA-style symbol detections.  It
supports active/polarized devices (BJT, MOSFET, diode, op-amp, voltage/current
sources), ground symbols and common two-terminal passives.

Two independent strategies are exposed for evaluation:

* ``recognize_template`` -- rotation/mirror/scale invariant chamfer template
  matching over standard schematic symbol templates.
* ``recognize_topology`` -- contour, distance-transform and Hough/line based
  geometric analysis without template matching (diode, ground and BJT in this
  phase; remaining classes abstain with an explicit unsupported warning).

``recognize_pins`` combines both: neutral templates locate the symbol pose and
lead endpoints, while independent geometric evidence (filled arrowheads,
polarity signs, bar/triangle structure) verifies polarity and pin identity.
Uncertain symbols are returned with low confidence and an ``uncertain`` status
so callers never propagate guessed connections as reliable.
"""

from __future__ import annotations

import math
from functools import lru_cache

import cv2
import numpy as np
from scipy.optimize import minimize

from . import detector

VALID_CLASSES = set(detector.SINA_CLASSES.values())
SUPPORTED_CLASSES = VALID_CLASSES
STRATEGIES = ("hybrid", "template", "topology")
PIN_RELIABLE_CONFIDENCE = 0.6
SYMBOL_RELIABLE_CONFIDENCE = 0.55


# ---------------------------------------------------------------------------
# Template construction helpers


def _seg(p, q, step=0.03):
    dx, dy = q[0] - p[0], q[1] - p[1]
    length = math.hypot(dx, dy)
    n = max(1, int(math.ceil(length / step)))
    return [(p[0] + dx * i / n, p[1] + dy * i / n) for i in range(n + 1)]


def _polyline(points, step=0.03, closed=False):
    result = []
    seq = list(points)
    if closed:
        seq.append(seq[0])
    for a, b in zip(seq, seq[1:]):
        part = _seg(a, b, step)
        if result:
            part = part[1:]
        result.extend(part)
    return result


def _polygon(points, step=0.03):
    return _polyline(points, step=step, closed=True)


def _circle(cx, cy, radius, n=44):
    return [
        (
            cx + radius * math.cos(2 * math.pi * i / n),
            cy + radius * math.sin(2 * math.pi * i / n),
        )
        for i in range(n + 1)
    ]


def _arc(cx, cy, radius, start, end, n=18):
    return [
        (
            cx + radius * math.cos(start + (end - start) * i / n),
            cy + radius * math.sin(start + (end - start) * i / n),
        )
        for i in range(n + 1)
    ]


def _arrow(tip, direction, length=0.2, width=0.11, step=0.022):
    dx, dy = direction
    norm = math.hypot(dx, dy) or 1.0
    dx, dy = dx / norm, dy / norm
    bx, by = tip[0] - dx * length, tip[1] - dy * length
    px, py = -dy, dx
    base1 = (bx + px * width / 2, by + py * width / 2)
    base2 = (bx - px * width / 2, by - py * width / 2)
    return _polygon([tip, base1, base2], step=step)


def _point_on_polyline(points, fraction):
    fractions = max(0.0, min(1.0, float(fraction)))
    lengths = [
        math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:])
    ]
    total = sum(lengths)
    if total <= 1e-9:
        return points[0], (1.0, 0.0)
    target = fractions * total
    walked = 0.0
    for (a, b), length in zip(zip(points, points[1:]), lengths):
        if walked + length >= target and length > 1e-9:
            t = (target - walked) / length
            point = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            return point, ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        walked += length
    a, b = points[-2], points[-1]
    length = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
    return points[-1], ((b[0] - a[0]) / length, (b[1] - a[1]) / length)


def _polyline_projection(point, polyline):
    """Return (distance, arc_fraction, outward tangent) to a polyline."""
    p = np.asarray(point, dtype=float)
    segments = []
    lengths = []
    for a, b in zip(polyline, polyline[1:]):
        a = np.asarray(a, dtype=float)
        b = np.asarray(b, dtype=float)
        length = float(np.linalg.norm(b - a))
        segments.append((a, b, length))
        lengths.append(length)
    total = sum(lengths)
    if total <= 1e-9:
        return 1e9, 0.0, np.array([1.0, 0.0])
    best = None
    walked = 0.0
    for a, b, length in segments:
        if length <= 1e-9:
            continue
        t = float(np.clip(np.dot(p - a, b - a) / (length * length), 0.0, 1.0))
        projection = a + t * (b - a)
        distance = float(np.linalg.norm(p - projection))
        fraction = (walked + t * length) / total
        tangent = (b - a) / length
        if best is None or distance < best[0]:
            best = (distance, fraction, tangent)
        walked += length
    return best if best is not None else (1e9, 0.0, np.array([1.0, 0.0]))


def _fill_polygon_grid(vertices, step=0.045):
    xs = [p[0] for p in vertices]
    ys = [p[1] for p in vertices]
    points = []
    for y in np.arange(min(ys) + step * 0.6, max(ys), step):
        row = []
        for x in np.arange(min(xs) + step * 0.6, max(xs), step):
            inside = False
            j = len(vertices) - 1
            for i in range(len(vertices)):
                xi, yi = vertices[i]
                xj, yj = vertices[j]
                if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi:
                    inside = not inside
                j = i
            if inside:
                row.append((float(x), float(y)))
        points.extend(row)
    return points


def _make_template(name, cls, polarity, strokes, pins, meta=None):
    """Pack weighted strokes and pins into a compact template dict."""
    all_points = []
    all_weights = []
    for points, weight in strokes:
        if not points:
            continue
        all_points.extend((float(x), float(y)) for x, y in points)
        all_weights.extend([float(weight)] * len(points))
    # Pins are part of the evidence too; give them slightly higher weight.
    for point in pins.values():
        all_points.append((float(point[0]), float(point[1])))
        all_weights.append(1.25)
    return {
        "name": name,
        "class": cls,
        "polarity": polarity,
        "points": np.asarray(all_points, dtype=float),
        "weights": np.asarray(all_weights, dtype=float),
        "pins": {k: (float(v[0]), float(v[1])) for k, v in pins.items()},
        "meta": dict(meta or {}),
    }


def _add(strokes, points, weight=1.0):
    if points:
        strokes.append((list(points), float(weight)))


def _bjt_legs(style):
    bar_x = -0.45
    base_pin = (-0.6, 0.0)
    if style == "straight":
        upper = [(bar_x, -0.2), (0.5, -1.0)]
        lower = [(bar_x, 0.2), (0.5, 1.0)]
    else:
        upper = [(bar_x, -0.2), (0.5, -0.86), (0.5, -1.0)]
        lower = [(bar_x, 0.2), (0.45, 0.86), (0.45, 1.0)]
    return base_pin, bar_x, upper, lower


def _bjt_neutral_template(style):
    base_pin, bar_x, upper, lower = _bjt_legs(style)
    strokes = []
    _add(strokes, _seg(base_pin, (bar_x, 0.0)))
    _add(strokes, _seg((bar_x, -0.55), (bar_x, 0.55)))
    _add(strokes, _polyline(upper))
    _add(strokes, _polyline(lower))
    if style == "circle":
        _add(strokes, _circle(-0.03, 0.0, 0.5))
    pins = {"base": base_pin, "upper": upper[-1], "lower": lower[-1]}
    return _make_template(
        f"bjt_neutral_{style}",
        "bjt",
        None,
        strokes,
        pins,
        meta={
            "bar_center": (bar_x, 0.0),
            "style": style,
            "neutral": True,
            "paths": {"upper": upper, "lower": lower},
        },
    )


def _bjt_polarity_template(style, polarity):
    base_pin, bar_x, upper, lower = _bjt_legs(style)
    strokes = []
    _add(strokes, _seg(base_pin, (bar_x, 0.0)))
    _add(strokes, _seg((bar_x, -0.55), (bar_x, 0.55)))
    _add(strokes, _polyline(upper))
    _add(strokes, _polyline(lower))
    if polarity == "npn":
        tip, tangent = _point_on_polyline(lower, 0.78)
        _add(strokes, _arrow(tip, tangent), 2.0)
        emitter = lower[-1]
        collector = upper[-1]
        pins = {"base": base_pin, "collector": collector, "emitter": emitter}
    else:
        tip, tangent = _point_on_polyline(upper, 0.22)
        _add(strokes, _arrow(tip, (-tangent[0], -tangent[1])), 2.0)
        emitter = upper[-1]
        collector = lower[-1]
        pins = {"base": base_pin, "collector": collector, "emitter": emitter}
    return _make_template(
        f"bjt_{polarity}_{style}",
        "bjt",
        polarity,
        strokes,
        pins,
        meta={"bar_center": (bar_x, 0.0), "style": style, "neutral": False},
    )


def _diode_template(style):
    strokes = []
    anode, cathode = (0.0, -0.55), (0.0, 0.55)
    tri = [(-0.41, -0.42), (0.41, -0.42), (0.0, 0.37)]
    _add(strokes, _seg(anode, (0.0, -0.42)))
    _add(strokes, _polygon(tri))
    if style == "filled":
        _add(strokes, _fill_polygon_grid(tri, step=0.04), 0.9)
    _add(strokes, _seg((-0.40, 0.41), (0.40, 0.41)))
    _add(strokes, _seg((0.0, 0.41), cathode))
    return _make_template(
        f"diode_{style}",
        "diode",
        "anode_cathode",
        strokes,
        {"anode": anode, "cathode": cathode},
        meta={"style": style},
    )


def _ground_template(bars):
    strokes = []
    pin = (0.0, -0.34)
    if bars == 3:
        ys = (-0.22, 0.02, 0.26)
        ws = (0.46, 0.24, 0.076)
    else:
        ys = (-0.22, 0.0, 0.22, 0.44)
        ws = (0.46, 0.30, 0.18, 0.08)
    _add(strokes, _seg(pin, (0.0, ys[0])))
    for y, w in zip(ys, ws):
        _add(strokes, _seg((-w, y), (w, y)))
    return _make_template(
        f"ground_{bars}bar",
        "ground",
        None,
        strokes,
        {"gnd": pin},
        meta={"bars": bars},
    )


def _opamp_template():
    strokes = []
    pin_plus = (-0.65, -0.32)
    pin_minus = (-0.65, 0.32)
    pin_out = (0.65, 0.0)
    _add(strokes, _polygon([(-0.35, -0.55), (0.45, 0.0), (-0.35, 0.55)]))
    _add(strokes, _seg(pin_plus, (-0.35, -0.32)))
    _add(strokes, _seg(pin_minus, (-0.35, 0.32)))
    _add(strokes, _seg((0.45, 0.0), pin_out))
    # Input polarity signs inside the triangle near the base.
    sx, sy = -0.13, -0.32
    arm = 0.075
    plus_sign = _seg((sx - arm, sy), (sx + arm, sy)) + _seg(
        (sx, sy - arm), (sx, sy + arm)
    )
    _add(strokes, plus_sign, 1.2)
    mx, my = -0.13, 0.32
    minus_sign = _seg((mx - arm, my), (mx + arm, my))
    _add(strokes, minus_sign, 1.2)
    return _make_template(
        "opamp",
        "opamp",
        None,
        strokes,
        {"plus": pin_plus, "minus": pin_minus, "out": pin_out},
        meta={
            "sign_center_plus": (-0.13, -0.32),
            "sign_center_minus": (-0.13, 0.32),
            "signs": [("plus", plus_sign, 3.0), ("minus", minus_sign, 3.0)],
        },
    )


def _mosfet_neutral_template(style, channel):
    strokes = []
    gate_pin = (-0.63, 0.0)
    gate_x = -0.42
    channel_x = -0.28
    _add(strokes, _seg(gate_pin, (gate_x, 0.0)))
    _add(strokes, _seg((gate_x, -0.36), (gate_x, 0.36)))
    if channel == "dashed":
        for a, b in ((-0.42, -0.22), (-0.12, 0.12), (0.22, 0.42)):
            _add(strokes, _seg((channel_x, a), (channel_x, b)))
    else:
        _add(strokes, _seg((channel_x, -0.42), (channel_x, 0.42)))
    drain_path = [(channel_x, -0.28), (0.35, -0.28), (0.35, -0.65)]
    source_path = [(channel_x, 0.28), (0.35, 0.28), (0.35, 0.65)]
    _add(strokes, _polyline(drain_path))
    _add(strokes, _polyline(source_path))
    pins = {
        "gate": gate_pin,
        "drain": drain_path[-1],
        "source": source_path[-1],
    }
    meta = {
        "style": style,
        "channel": channel,
        "channel_x": channel_x,
        "channel_top": (channel_x, -0.42),
        "channel_bottom": (channel_x, 0.42),
        "source_junction": (channel_x, 0.28),
        "paths": {"drain": drain_path, "source": source_path},
    }
    if style == "bulk":
        bulk_path = [(channel_x, 0.0), (0.65, 0.0)]
        _add(strokes, _polyline(bulk_path))
        pins["bulk"] = bulk_path[-1]
        meta["bulk_junction"] = (channel_x, 0.0)
        meta["arrow_from"] = (channel_x, 0.0)
        meta["arrow_to"] = bulk_path[-1]
        meta["bulk_path"] = bulk_path
        meta["n_dot_sign"] = -1.0
    else:
        if style == "source_v":
            meta["arrow_from"] = (0.35, 0.28)
            meta["arrow_to"] = (0.35, 0.65)
        else:
            meta["arrow_from"] = (channel_x, 0.28)
            meta["arrow_to"] = (0.35, 0.28)
        meta["n_dot_sign"] = 1.0
        meta["bulk_internal_to_source"] = True
    return _make_template(
        f"mosfet_{style}_{channel}",
        "mosfet",
        None,
        strokes,
        pins,
        meta=meta,
    )


def _mosfet_polarity_template(style, channel, polarity):
    base = _mosfet_neutral_template(style, channel)
    strokes = []
    # Recover strokes from the neutral points; reconstructing explicitly is
    # clearer and keeps arrow strokes weighted separately.
    # We rebuild by calling the neutral geometry pieces through helper below.
    gate_pin = (-0.63, 0.0)
    gate_x = -0.42
    channel_x = -0.28
    _add(strokes, _seg(gate_pin, (gate_x, 0.0)))
    _add(strokes, _seg((gate_x, -0.36), (gate_x, 0.36)))
    if channel == "dashed":
        for a, b in ((-0.42, -0.22), (-0.12, 0.12), (0.22, 0.42)):
            _add(strokes, _seg((channel_x, a), (channel_x, b)))
    else:
        _add(strokes, _seg((channel_x, -0.42), (channel_x, 0.42)))
    drain_path = [(channel_x, -0.28), (0.35, -0.28), (0.35, -0.65)]
    source_path = [(channel_x, 0.28), (0.35, 0.28), (0.35, 0.65)]
    _add(strokes, _polyline(drain_path))
    _add(strokes, _polyline(source_path))
    pins = {"gate": gate_pin, "drain": drain_path[-1], "source": source_path[-1]}
    if style == "bulk":
        bulk_path = [(channel_x, 0.0), (0.65, 0.0)]
        _add(strokes, _polyline(bulk_path))
        pins["bulk"] = bulk_path[-1]
        if polarity == "n":
            tip, direction = (-0.07, 0.0), (-1.0, 0.0)
        else:
            tip, direction = (0.07, 0.0), (1.0, 0.0)
        _add(strokes, _arrow(tip, direction, length=0.18, width=0.11), 2.0)
    elif style == "source_v":
        if polarity == "n":
            tip, direction = (0.35, 0.58), (0.0, 1.0)
        else:
            tip, direction = (0.35, 0.38), (0.0, -1.0)
        _add(strokes, _arrow(tip, direction, length=0.18, width=0.11), 2.0)
        base["meta"]["arrow_from"] = (0.35, 0.28)
        base["meta"]["arrow_to"] = (0.35, 0.65)
    else:
        if polarity == "n":
            tip, direction = (0.16, 0.28), (1.0, 0.0)
        else:
            tip, direction = (-0.06, 0.28), (-1.0, 0.0)
        _add(strokes, _arrow(tip, direction, length=0.18, width=0.11), 2.0)
    template = _make_template(
        f"mosfet_{style}_{channel}_{polarity}",
        "mosfet",
        polarity,
        strokes,
        pins,
        meta=base["meta"],
    )
    return template


def _voltage_templates():
    templates = []
    # Circle source with + / - signs.
    strokes = []
    pos, neg = (0.0, -0.55), (0.0, 0.55)
    _add(strokes, _seg(pos, (0.0, -0.32)))
    _add(strokes, _seg((0.0, 0.32), neg))
    _add(strokes, _circle(0.0, 0.0, 0.32))
    sy = -0.14
    arm = 0.07
    plus_sign = _seg((-arm, sy), (arm, sy)) + _seg(
        (0.0, sy - arm), (0.0, sy + arm)
    )
    _add(strokes, plus_sign, 2.5)
    minus_sign = _seg((-arm, 0.14), (arm, 0.14))
    _add(strokes, minus_sign, 2.5)
    templates.append(
        _make_template(
            "voltage_circle",
            "voltage",
            None,
            strokes,
            {"pos": pos, "neg": neg},
            meta={"style": "circle", "signs": [("plus", plus_sign, 3.5), ("minus", minus_sign, 3.5)]},
        )
    )
    # Battery style: long positive plate, short negative plate.
    strokes = []
    pos, neg = (0.0, -0.55), (0.0, 0.55)
    _add(strokes, _seg(pos, (0.0, -0.10)))
    _add(strokes, _seg((-0.31, -0.10), (0.31, -0.10)))
    _add(strokes, _seg((-0.16, 0.10), (0.16, 0.10)))
    _add(strokes, _seg((0.0, 0.10), neg))
    templates.append(
        _make_template(
            "voltage_battery",
            "voltage",
            None,
            strokes,
            {"pos": pos, "neg": neg},
            meta={"style": "battery"},
        )
    )
    return templates


def _current_template():
    strokes = []
    pos, neg = (0.0, -0.55), (0.0, 0.55)
    _add(strokes, _seg(pos, (0.0, -0.32)))
    _add(strokes, _seg((0.0, 0.32), neg))
    _add(strokes, _circle(0.0, 0.0, 0.32))
    # Arrow inside pointing up: tip terminal is the positive/current-exit end.
    _add(strokes, _seg((0.0, 0.19), (0.0, -0.12)), 1.5)
    _add(strokes, _arrow((0.0, -0.19), (0.0, -1.0), length=0.16, width=0.10), 2.0)
    return _make_template(
        "current_circle",
        "current",
        None,
        strokes,
        {"pos": pos, "neg": neg},
        meta={"style": "circle"},
    )


def _resistor_template():
    strokes = []
    pin_a, pin_b = (0.0, -1.0), (0.0, 1.0)
    _add(strokes, _seg(pin_a, (0.0, -0.83)))
    # Four alternating zigzag peaks (two per side), matching common US style.
    zig = [
        (0.0, -0.83),
        (0.55, -0.62),
        (-0.55, -0.23),
        (0.55, 0.16),
        (-0.55, 0.54),
        (0.0, 0.74),
    ]
    _add(strokes, _polyline(zig))
    _add(strokes, _seg((0.0, 0.74), pin_b))
    return _make_template(
        "resistor", "resistor", None, strokes, {"a": pin_a, "b": pin_b}, meta={}
    )


def _capacitor_template():
    strokes = []
    pin_a, pin_b = (0.0, -1.0), (0.0, 1.0)
    _add(strokes, _seg(pin_a, (0.0, -0.14)))
    _add(strokes, _seg((-0.42, -0.14), (0.42, -0.14)))
    _add(strokes, _seg((-0.42, 0.14), (0.42, 0.14)))
    _add(strokes, _seg((0.0, 0.14), pin_b))
    return _make_template(
        "capacitor", "capacitor", None, strokes, {"a": pin_a, "b": pin_b}, meta={}
    )


def _inductor_template():
    strokes = []
    pin_a, pin_b = (0.0, -1.0), (0.0, 1.0)
    _add(strokes, _seg(pin_a, (0.0, -0.55)))
    # Four semicircular turns bulging to the right.
    points = []
    for index in range(4):
        cy = -0.55 + (index + 0.5) * 0.275
        start = -math.pi / 2
        end = math.pi / 2
        arc = _arc(0.0, cy, 0.14, start, end, n=10)
        points.extend(arc if not points else arc[1:])
    _add(strokes, points)
    _add(strokes, _seg((0.0, 0.55), pin_b))
    return _make_template(
        "inductor", "inductor", None, strokes, {"a": pin_a, "b": pin_b}, meta={}
    )


@lru_cache(maxsize=1)
def _template_library():
    templates = []
    # BJT neutral templates (hybrid pose) and polarity templates (template-only).
    for style in ("bent", "straight", "circle"):
        templates.append(_bjt_neutral_template(style))
    for style in ("bent", "straight"):
        for polarity in ("npn", "pnp"):
            templates.append(_bjt_polarity_template(style, polarity))
    for style in ("filled", "outline"):
        templates.append(_diode_template(style))
    for bars in (3, 4):
        templates.append(_ground_template(bars))
    templates.append(_opamp_template())
    for style in ("source_v", "source_h", "bulk"):
        for channel in ("solid", "dashed"):
            templates.append(_mosfet_neutral_template(style, channel))
            for polarity in ("n", "p"):
                templates.append(_mosfet_polarity_template(style, channel, polarity))
    templates.extend(_voltage_templates())
    templates.append(_current_template())
    templates.append(_resistor_template())
    templates.append(_capacitor_template())
    templates.append(_inductor_template())
    by_class = {}
    for template in templates:
        by_class.setdefault(template["class"], []).append(template)
    return by_class


def _templates_for(cls, strategy="hybrid"):
    templates = _template_library().get(cls, [])
    if cls == "bjt":
        if strategy == "template":
            return [t for t in templates if not t["meta"].get("neutral")]
        return [t for t in templates if t["meta"].get("neutral")]
    if cls == "mosfet":
        if strategy == "template":
            return [t for t in templates if t["polarity"] in ("n", "p")]
        return [t for t in templates if t["polarity"] is None]
    return templates


# ---------------------------------------------------------------------------
# Image preprocessing and chamfer matching


def _preprocess(roi_rgb):
    if not isinstance(roi_rgb, np.ndarray) or roi_rgb.ndim != 3 or roi_rgb.shape[2] != 3:
        raise ValueError("rgb crop must be an HxWx3 RGB array.")
    if roi_rgb.dtype != np.uint8:
        roi_rgb = np.clip(roi_rgb, 0, 255).astype(np.uint8)
    gray = cv2.cvtColor(roi_rgb, cv2.COLOR_RGB2GRAY)
    if float(gray.mean()) < 110:
        gray = 255 - gray
    try:
        otsu_value, _ = cv2.threshold(
            gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU
        )
        otsu_value = float(otsu_value)
    except cv2.error:
        otsu_value = 180.0
    bg = float(np.median(gray))
    # A large filled shape (for example a diode triangle) can bias Otsu low
    # and drop thin anti-aliased leads.  Keep faint strokes down to a
    # background-relative threshold while never exceeding a safe upper bound.
    adaptive = min(212.0, max(70.0, bg * 0.80)) if bg > 120 else otsu_value
    threshold = max(otsu_value, adaptive)
    threshold = min(220.0, threshold)
    ink = (gray < threshold).astype(np.uint8)
    ratio = float(ink.mean()) if ink.size else 0.0
    if ratio > 0.62 or ratio < 0.001:
        threshold = min(205.0, max(70.0, bg * 0.66))
        ink = (gray < threshold).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    clean = np.zeros_like(ink)
    for label in range(1, count):
        if stats[label, cv2.CC_STAT_AREA] >= 2:
            clean[labels == label] = 1
    ink = clean
    dist = cv2.distanceTransform((1 - ink).astype(np.uint8), cv2.DIST_L2, 5)
    return ink, dist


def _transform_points(points, params, mirror):
    theta, sx, sy, tx, ty = params
    p = np.asarray(points, dtype=float)
    if mirror:
        p = p.copy()
        p[:, 0] = -p[:, 0]
    th = math.radians(theta)
    c, s = math.cos(th), math.sin(th)
    rx = p[:, 0] * c - p[:, 1] * s
    ry = p[:, 0] * s + p[:, 1] * c
    return tx + rx * sx, ty + ry * sy


def _bbox_params(points, box, angle, mirror, pad=1.0):
    raw = np.asarray(points, dtype=float)
    p = raw.copy()
    if mirror:
        p[:, 0] = -p[:, 0]
    th = math.radians(angle)
    c, s = math.cos(th), math.sin(th)
    rx = p[:, 0] * c - p[:, 1] * s
    ry = p[:, 0] * s + p[:, 1] * c
    minx, maxx = float(rx.min()), float(rx.max())
    miny, maxy = float(ry.min()), float(ry.max())
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    w, h = (x2 - x1) * pad, (y2 - y1) * pad
    sx = w / max(maxx - minx, 1e-6)
    sy = h / max(maxy - miny, 1e-6)
    tx = cx - w / 2.0 - minx * sx
    ty = cy - h / 2.0 - miny * sy
    return [float(angle), float(sx), float(sy), float(tx), float(ty)]


def _transform_direction(direction, params, mirror):
    theta, sx, sy, _, _ = params
    dx, dy = float(direction[0]), float(direction[1])
    if mirror:
        dx = -dx
    th = math.radians(theta)
    c, s = math.cos(th), math.sin(th)
    rx = dx * c - dy * s
    ry = dx * s + dy * c
    # Scale cancels in normalisation; skip inverse aspect for direction.
    length = math.hypot(rx, ry)
    if length <= 1e-9:
        return (0.0, 0.0)
    return (rx / length, ry / length)


def _pin_directions(template, params, mirror):
    points = template["points"]
    directions = {}
    for name, pin in template["pins"].items():
        pin_array = np.array(pin, dtype=float)
        diffs = points - pin_array
        distances = np.hypot(diffs[:, 0], diffs[:, 1])
        mask = distances > 1e-4
        if not mask.any():
            directions[name] = (0.0, 0.0)
            continue
        nearest_index = int(np.argmin(np.where(mask, distances, 1e9)))
        nearest = points[nearest_index]
        dx, dy = pin[0] - nearest[0], pin[1] - nearest[1]
        length = math.hypot(dx, dy)
        if length <= 1e-9:
            directions[name] = (0.0, 0.0)
        else:
            directions[name] = _transform_direction(
                (dx / length, dy / length), params, mirror
            )
    return directions


def _snap_pins(ink, box, pins, pin_dirs, symbol_size, flags=None):
    """Refine template pins to the ink lead tip along each outward direction."""
    if not pins or not ink.any():
        return {}
    ys, xs = np.where(ink > 0)
    all_x = xs.astype(float)
    all_y = ys.astype(float)
    corridor = max(3.0, 0.07 * symbol_size)
    max_extend = max(4.0, 0.45 * symbol_size)
    min_along = -0.08 * symbol_size
    x1, y1, x2, y2 = box
    # Pixels inside the detection box are symbol candidates; ink in the ROI
    # padding outside the box proves that an external wire continues along the
    # pin ray.  A continuous wire makes the exact pin/lead boundary visually
    # ambiguous, so snapping is skipped for that pin instead of snapping to
    # an arbitrary wire point.
    inside_mask = (
        (all_x >= x1 - 0.75)
        & (all_x <= x2 + 0.75)
        & (all_y >= y1 - 0.75)
        & (all_y <= y2 + 0.75)
    )
    px, py = all_x[inside_mask], all_y[inside_mask]
    # Only ink clearly beyond the detection box (outer ROI ring) proves an
    # external wire; stroke end-caps can poke slightly outside a tight box.
    outer_mask = ~(
        (all_x >= x1 - 2.2)
        & (all_x <= x2 + 2.2)
        & (all_y >= y1 - 2.2)
        & (all_y <= y2 + 2.2)
    )
    out_x, out_y = all_x[outer_mask], all_y[outer_mask]
    snapped = {}
    for name, point in pins.items():
        direction = pin_dirs.get(name, (0.0, 0.0))
        dx, dy = direction
        if math.hypot(dx, dy) < 0.5 or len(px) == 0:
            continue
        if len(out_x):
            orx = out_x - point[0]
            ory = out_y - point[1]
            o_along = orx * dx + ory * dy
            o_perp = np.abs(-orx * dy + ory * dx)
            if np.any((o_perp <= corridor * 1.25) & (o_along >= min_along)):
                if flags is not None:
                    flags[name] = "external_wire"
                continue  # external wire continues from this pin
        rx = px - point[0]
        ry = py - point[1]
        along = rx * dx + ry * dy
        perp = np.abs(-rx * dy + ry * dx)
        candidates = (perp <= corridor) & (along >= min_along) & (along <= max_extend)
        if not candidates.any():
            continue
        idx = np.where(candidates)[0]
        best_along = float(along[idx].max())
        cluster = idx[along[idx] >= best_along - max(1.2, 0.012 * symbol_size)]
        if len(cluster) == 0:
            continue
        mean_along = float(along[cluster].mean())
        mean_perp = float((-rx[cluster] * dy + ry[cluster] * dx).mean())
        move_x = dx * mean_along - dy * mean_perp
        move_y = dy * mean_along + dx * mean_perp
        distance = math.hypot(move_x, move_y)
        if distance <= 0.25 or distance > 0.38 * symbol_size:
            continue
        snapped[name] = [float(point[0] + move_x), float(point[1] + move_y)]
        if flags is not None:
            flags[name] = "snapped"
    return snapped


def _sample_dist(dist, ix, iy, cap):
    h, w = dist.shape
    outer = (ix < 0) | (ix > w - 1) | (iy < 0) | (iy > h - 1)
    xi = np.clip(np.round(ix).astype(int), 0, w - 1)
    yi = np.clip(np.round(iy).astype(int), 0, h - 1)
    d = dist[yi, xi].astype(float)
    d = np.where(outer, cap, d)
    return np.minimum(d, cap)


def _coarse_candidates(template, fit_box, dist, cap, step=10.0):
    points = template["points"]
    weights = template["weights"]
    weight_sum = float(weights.sum()) or 1.0
    angles = np.arange(0.0, 360.0, step)
    candidates = []
    for mirror in (False, True):
        p = points.copy()
        if mirror:
            p[:, 0] = -p[:, 0]
        th = np.radians(angles)[:, None]
        c, s = np.cos(th), np.sin(th)
        px = p[None, :, 0]
        py = p[None, :, 1]
        rx = px * c - py * s
        ry = px * s + py * c
        minx = rx.min(axis=1)
        maxx = rx.max(axis=1)
        miny = ry.min(axis=1)
        maxy = ry.max(axis=1)
        x1, y1, x2, y2 = fit_box
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        w, h = x2 - x1, y2 - y1
        sx = w / np.maximum(maxx - minx, 1e-6)
        sy = h / np.maximum(maxy - miny, 1e-6)
        tx = cx - w / 2.0 - minx * sx
        ty = cy - h / 2.0 - miny * sy
        ix = tx[:, None] + rx * sx[:, None]
        iy = ty[:, None] + ry * sy[:, None]
        H, W = dist.shape
        outer = (ix < 0) | (ix > W - 1) | (iy < 0) | (iy > H - 1)
        xi = np.clip(np.round(ix).astype(int), 0, W - 1)
        yi = np.clip(np.round(iy).astype(int), 0, H - 1)
        d = np.minimum(dist[yi, xi].astype(float), cap)
        d = np.where(outer, cap, d)
        score = 1.0 - (d @ weights) / (weight_sum * cap)
        for idx in range(len(angles)):
            candidates.append(
                (
                    float(score[idx]),
                    float(angles[idx]),
                    mirror,
                    [float(angles[idx]), float(sx[idx]), float(sy[idx]), float(tx[idx]), float(ty[idx])],
                )
            )
    candidates.sort(key=lambda item: -item[0])
    return candidates


def _fit_box_candidates(ink, dist, box):
    ys, xs = np.where(ink > 0)
    boxes = []
    if len(xs) > 4:
        half = float(np.clip(np.percentile(dist[ink > 0], 80), 0.6, 2.2))
        ink_box = (
            float(xs.min() + half),
            float(ys.min() + half),
            float(xs.max() - half),
            float(ys.max() - half),
        )
        if ink_box[2] - ink_box[0] > 4 and ink_box[3] - ink_box[1] > 4:
            boxes.append(ink_box)
    boxes.append(tuple(float(v) for v in box))
    # De-duplicate near-identical boxes.
    unique = []
    for item in boxes:
        if not any(max(abs(a - b) for a, b in zip(item, old)) < 0.75 for old in unique):
            unique.append(item)
    return unique


def _refine_template(template, roi_ink, roi_dist, box, max_candidates=4, maxiter=110):
    ink, dist = roi_ink, roi_dist
    H, W = ink.shape
    cap = max(3.0, 0.065 * max(box[2] - box[0], box[3] - box[1]))
    points = template["points"]
    weights = template["weights"]
    weight_sum = float(weights.sum()) or 1.0
    coarse = []
    for fit_box in _fit_box_candidates(ink, dist, box):
        for candidate in _coarse_candidates(template, fit_box, dist, cap):
            coarse.append((*candidate, fit_box))
    coarse.sort(key=lambda item: -item[0])
    # Choose a few diverse starts (angle/mirror).
    starts = []
    for score, angle, mirror, params, fit_box in coarse:
        if any(
            mirror == old[2] and abs((angle - old[1] + 180.0) % 360.0 - 180.0) < 16.0
            and max(abs(a - b) for a, b in zip(fit_box, old[4])) < 0.75
            for old in starts
        ):
            continue
        starts.append((score, angle, mirror, params, fit_box))
        if len(starts) >= max_candidates:
            break

    def objective(params):
        if params[1] <= 0.5 or params[2] <= 0.5:
            return 5.0
        ratio = params[1] / params[2]
        if ratio < 0.70 or ratio > 1.45:
            return 5.0
        ix, iy = _transform_points(points, params, mirror_flag[0])
        d = _sample_dist(dist, ix, iy, cap)
        value = float(np.dot(d, weights) / (weight_sum * cap))
        # Extent regularisation stops the optimizer from collapsing a template
        # inside a thick filled shape instead of matching the symbol outline.
        min_x, max_x = float(ix.min()), float(ix.max())
        min_y, max_y = float(iy.min()), float(iy.max())
        bw = max(max_x - min_x, 1.0)
        bh = max(max_y - min_y, 1.0)
        tx1, ty1, tx2, ty2 = target_box[0]
        target_w = max(tx2 - tx1, 1.0)
        target_h = max(ty2 - ty1, 1.0)
        target_cx = (tx1 + tx2) / 2.0
        target_cy = (ty1 + ty2) / 2.0
        deviations = (
            abs(bw / target_w - 1.0),
            abs(bh / target_h - 1.0),
            abs((min_x + max_x) / 2.0 - target_cx) / target_w,
            abs((min_y + max_y) / 2.0 - target_cy) / target_h,
        )
        extent_pen = 0.02 * sum(deviations)
        for dev in deviations:
            if dev > 0.10:
                extent_pen += 1.2 * (dev - 0.10)
        return value + extent_pen

    best = None
    mirror_flag = [False]
    target_box = [box]
    for coarse_score, angle, mirror, params0, start_box in starts:
        mirror_flag[0] = mirror
        target_box[0] = start_box
        simplex = [list(params0)]
        steps = [5.0, max(1.0, 0.08 * abs(params0[1])), max(1.0, 0.08 * abs(params0[2])), 2.0, 2.0]
        for idx, step in enumerate(steps):
            trial = list(params0)
            trial[idx] += step
            simplex.append(trial)
        try:
            result = minimize(
                objective,
                params0,
                method="Nelder-Mead",
                options={
                    "initial_simplex": simplex,
                    "maxiter": maxiter,
                    "xatol": 0.03,
                    "fatol": 1e-4,
                },
            )
            params = [float(v) for v in result.x]
        except Exception:
            params = list(params0)
        ix, iy = _transform_points(points, params, mirror)
        d = _sample_dist(dist, ix, iy, cap)
        fwd = 1.0 - float(np.dot(d, weights) / (weight_sum * cap))
        # Reverse coverage: every ink pixel should be near a template point.
        tmask = np.zeros((H, W), np.uint8)
        ix_i = np.round(ix).astype(int)
        iy_i = np.round(iy).astype(int)
        inside = (ix_i >= 0) & (ix_i < W) & (iy_i >= 0) & (iy_i < H)
        tmask[iy_i[inside], ix_i[inside]] = 1
        dt_t = cv2.distanceTransform((1 - tmask).astype(np.uint8), cv2.DIST_L2, 5)
        mask = ink.astype(bool).copy()
        if mask.shape[0] > 2 and mask.shape[1] > 2:
            mask[0, :] = False
            mask[-1, :] = False
            mask[:, 0] = False
            mask[:, -1] = False
        if mask.any():
            rev = 1.0 - float(np.mean(np.minimum(dt_t[mask], cap) / cap))
        else:
            rev = 0.0
        score = 0.72 * fwd + 0.28 * rev
        candidate = {
            "template": template,
            "params": params,
            "mirror": bool(mirror),
            "fwd": float(fwd),
            "rev": float(rev),
            "score": float(score),
            "cap": cap,
        }
        if best is None or candidate["score"] > best["score"]:
            best = candidate
    if best is None:
        return None
    # Map pins and metadata using the final transform.
    pin_names = list(template["pins"].keys())
    pin_points = np.array([template["pins"][k] for k in pin_names], dtype=float)
    if pin_names:
        px, py = _transform_points(pin_points, best["params"], best["mirror"])
        best["pins"] = {
            name: [float(x), float(y)] for name, x, y in zip(pin_names, px, py)
        }
    else:
        best["pins"] = {}
    best["meta_points"] = {}
    for key, value in template["meta"].items():
        if isinstance(value, tuple) and len(value) == 2 and all(
            isinstance(v, (int, float)) for v in value
        ):
            mx, my = _transform_points(np.array([value], dtype=float), best["params"], best["mirror"])
            best["meta_points"][key] = [float(mx[0]), float(my[0])]
    best["pin_dirs"] = _pin_directions(template, best["params"], best["mirror"])
    symbol_size = max(box[2] - box[0], box[3] - box[1])
    wire_flags = {}
    snapped = _snap_pins(
        ink, box, best["pins"], best["pin_dirs"], symbol_size, flags=wire_flags
    )
    ys_all, xs_all = np.where(ink > 0)
    has_outer_ink = bool(
        (
            (xs_all < box[0] - 2.2)
            | (xs_all > box[2] + 2.2)
            | (ys_all < box[1] - 2.2)
            | (ys_all > box[3] + 2.2)
        ).any()
    )
    best["pin_wire"] = wire_flags
    best["pin_quality"] = {
        name: (
            0.78
            if wire_flags.get(name) == "external_wire" or has_outer_ink
            else 1.0
        )
        for name in template["pins"]
    }
    for name, point in snapped.items():
        best["pins"][name] = [float(point[0]), float(point[1])]
    # Local pin ink support after refinement.
    for name, point in best["pins"].items():
        d = _sample_dist(
            dist,
            np.array([point[0]]),
            np.array([point[1]]),
            cap,
        )[0]
        best.setdefault("pin_dist", {})[name] = float(d)
        best.setdefault("pin_snapped", {})[name] = name in snapped
    return best


# ---------------------------------------------------------------------------
# Geometric helpers: thick blobs, skeleton, contours


def _thin(mask):
    img = (mask > 0).astype(np.uint8)
    if not np.any(img):
        return img
    changed = True
    guard = 0
    while changed and guard < 60:
        changed = False
        guard += 1
        for step in (0, 1):
            p = np.pad(img, 1, mode="constant")
            p2 = p[:-2, 1:-1]
            p3 = p[:-2, 2:]
            p4 = p[1:-1, 2:]
            p5 = p[2:, 2:]
            p6 = p[2:, 1:-1]
            p7 = p[2:, :-2]
            p8 = p[1:-1, :-2]
            p9 = p[:-2, :-2]
            neighbors = [p2, p3, p4, p5, p6, p7, p8, p9]
            count = np.zeros_like(img, dtype=np.uint8)
            transitions = np.zeros_like(img, dtype=np.uint8)
            for index, neighbor in enumerate(neighbors):
                count += neighbor
                transitions += (
                    (neighbor == 0) & (neighbors[(index + 1) % 8] == 1)
                ).astype(np.uint8)
            if step == 0:
                side1 = (p2 * p4 * p6) == 0
                side2 = (p4 * p6 * p8) == 0
            else:
                side1 = (p2 * p4 * p8) == 0
                side2 = (p2 * p6 * p8) == 0
            remove = (
                (img == 1)
                & (count >= 2)
                & (count <= 6)
                & (transitions == 1)
                & side1
                & side2
            )
            if np.any(remove):
                img[remove] = 0
                changed = True
    return img


def _inside_distance(ink):
    return cv2.distanceTransform(ink.astype(np.uint8), cv2.DIST_L2, 5)


def _blob_tip_direction(xs, ys, cx, cy):
    """Estimate a filled arrowhead's tip direction from its shape skew."""
    if len(xs) < 3:
        return None
    rel = np.stack([xs - cx, ys - cy], axis=1)
    cov = rel.T @ rel / max(len(rel), 1)
    try:
        _, eigenvectors = np.linalg.eigh(cov)
    except np.linalg.LinAlgError:
        return None
    v = eigenvectors[:, -1]
    if not np.all(np.isfinite(v)):
        return None
    t = rel @ v
    perp = rel @ np.array([-v[1], v[0]])
    if len(t) >= 6:
        hi_cut = float(np.percentile(t, 72))
        lo_cut = float(np.percentile(t, 28))
        hi = perp[t >= hi_cut]
        lo = perp[t <= lo_cut]
        spread_hi = float(hi.max() - hi.min()) if len(hi) else 0.0
        spread_lo = float(lo.max() - lo.min()) if len(lo) else 0.0
        skew = float(np.mean(t ** 3))
        # The tip side is narrower and the distribution has a positive tail.
        evidence = (spread_lo - spread_hi) / max(spread_lo + spread_hi, 1e-6)
        if abs(evidence) >= 0.12:
            if evidence < 0:
                v = -v
        elif skew < 0:
            v = -v
    elif float(np.mean(t ** 3)) < 0:
        v = -v
    length = float(np.linalg.norm(v))
    if length < 0.5:
        return None
    return (float(v[0] / length), float(v[1] / length))


def _thick_blobs(ink, dist=None):
    if not ink.any():
        return []
    inside = _inside_distance(ink)
    sk = _thin(ink)
    if np.any(sk > 0):
        typical = float(np.median(inside[sk > 0]))
    else:
        values = inside[ink > 0]
        typical = float(np.percentile(values, 60)) if len(values) else 1.0
    threshold = max(1.3, typical * 1.32, typical + 0.45)
    blob = ((inside >= threshold) & (ink > 0)).astype(np.uint8)
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(blob, connectivity=8)
    blobs = []
    for label in range(1, count):
        area = int(stats[label, cv2.CC_STAT_AREA])
        if area < 3:
            continue
        ys, xs = np.where(labels == label)
        cx, cy = float(centroids[label][0]), float(centroids[label][1])
        direction = _blob_tip_direction(xs.astype(float), ys.astype(float), cx, cy)
        if direction is None:
            continue
        dx, dy = direction
        # Store the most extreme tip along the estimated direction.
        proj = (xs - cx) * dx + (ys - cy) * dy
        j = int(np.argmax(proj))
        blobs.append(
            {
                "area": area,
                "centroid": [cx, cy],
                "direction": [dx, dy],
                "tip": [float(xs[j]), float(ys[j])],
                "max_dist": float(inside[ys, xs].max()),
                "threshold": threshold,
            }
        )
    blobs.sort(key=lambda b: -(b["area"] * b["max_dist"]))
    return blobs


def _arrow_blob_analysis(ink, dist):
    blobs = _thick_blobs(ink, dist)
    if not blobs:
        return None
    best = blobs[0]
    ambiguous = False
    if len(blobs) > 1:
        second = blobs[1]
        if second["area"] >= 0.55 * best["area"] and second["max_dist"] >= 0.75 * best["max_dist"]:
            ambiguous = True
    best = dict(best)
    best["ambiguous"] = ambiguous
    return best


def _local_glyph_cost(dist, points, params, mirror, cap, radius):
    """Best clipped chamfer cost of a sign glyph over small local shifts."""
    ix, iy = _transform_points(np.asarray(points, dtype=float), params, mirror)
    best = None
    shift = max(1.0, radius / 3.0)
    offsets = (-3, -2, -1, 0, 1, 2, 3)
    for ox in offsets:
        for oy in offsets:
            dx = ox * shift
            dy = oy * shift
            d = _sample_dist(dist, ix + dx, iy + dy, cap)
            cost = float(np.mean(d / cap))
            if best is None or cost < best[0]:
                best = (cost, dx, dy)
    return best


def _glyph_assignment_fit(dist, signs, params, mirror, cap, symbol_size):
    """Compare keep versus y-reflected (swapped input sign) glyph fits."""
    if not signs:
        return None
    radius = max(3.0, 0.075 * symbol_size)

    def total_cost(flip):
        total = 0.0
        points_total = 0.0
        details = []
        for name, sign_points, weight in signs:
            pts = np.asarray(sign_points, dtype=float).copy()
            if flip:
                pts[:, 1] *= -1.0
            cost, dx, dy = _local_glyph_cost(
                dist, pts, params, mirror, cap, radius
            )
            total += cost * len(pts) * weight
            points_total += len(pts) * weight
            details.append((name, round(cost, 3), round(dx, 1), round(dy, 1)))
        return total / max(points_total, 1e-9), details

    keep_cost, keep_details = total_cost(False)
    swap_cost, swap_details = total_cost(True)
    return {
        "keep_cost": float(keep_cost),
        "swap_cost": float(swap_cost),
        "margin": float(abs(swap_cost - keep_cost)),
        "swapped": swap_cost < keep_cost,
        "keep_details": keep_details,
        "swap_details": swap_details,
    }


def _sign_components(ink):
    """Find detached plus/minus glyph components and classify by shape."""
    if not ink.any():
        return []
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(ink, connectivity=8)
    if count <= 2:
        return []
    areas = [int(stats[label, cv2.CC_STAT_AREA]) for label in range(1, count)]
    main_area = max(areas) if areas else 0
    components = []
    for label in range(1, count):
        area = int(stats[label, cv2.CC_STAT_AREA])
        if area < 3 or area > max(12, 0.3 * main_area):
            continue
        ys, xs = np.where(labels == label)
        if len(xs) < 3:
            continue
        cx, cy = float(centroids[label][0]), float(centroids[label][1])
        rel = np.stack([xs - cx, ys - cy], axis=1).astype(float)
        cov = rel.T @ rel / max(len(rel), 1)
        try:
            eigenvalues = np.linalg.eigvalsh(cov)
        except np.linalg.LinAlgError:
            continue
        e1, e2 = float(max(eigenvalues)), float(min(eigenvalues))
        ratio = e2 / max(e1, 1e-6)
        kind = "plus" if ratio >= 0.27 else ("minus" if ratio <= 0.20 else None)
        components.append(
            {
                "centroid": [cx, cy],
                "area": area,
                "ratio": round(ratio, 4),
                "kind": kind,
                "bbox": [
                    int(stats[label, cv2.CC_STAT_LEFT]),
                    int(stats[label, cv2.CC_STAT_TOP]),
                    int(stats[label, cv2.CC_STAT_WIDTH]),
                    int(stats[label, cv2.CC_STAT_HEIGHT]),
                ],
            }
        )
    return components


def _assign_signs(ink, pin_points, positive_name, negative_name, symbol_size):
    """Assign plus/minus (or pos/neg) labels from detached sign glyphs."""
    if positive_name not in pin_points or negative_name not in pin_points:
        return None
    components = _sign_components(ink)
    plus = [c for c in components if c["kind"] == "plus"]
    minus = [c for c in components if c["kind"] == "minus"]
    if not plus or not minus:
        return None
    pins = [
        ("positive", np.array(pin_points[positive_name], dtype=float)),
        ("negative", np.array(pin_points[negative_name], dtype=float)),
    ]
    best = None
    for pc in plus:
        for mc in minus:
            if pc is mc:
                continue
            pcent = np.array(pc["centroid"], dtype=float)
            mcent = np.array(mc["centroid"], dtype=float)
            # Two assignments of glyphs to the two terminal positions.
            keep = float(
                np.linalg.norm(pcent - pins[0][1]) + np.linalg.norm(mcent - pins[1][1])
            )
            swap = float(
                np.linalg.norm(pcent - pins[1][1]) + np.linalg.norm(mcent - pins[0][1])
            )
            if keep <= swap:
                cost, alternative, positive_pos = keep, swap, pins[0][1]
            else:
                cost, alternative, positive_pos = swap, keep, pins[1][1]
            if best is None or cost < best["cost"]:
                best = {
                    "cost": cost,
                    "alternative": alternative,
                    "positive_pos": positive_pos.copy(),
                    "plus_component": pc,
                    "minus_component": mc,
                }
    if best is None:
        return None
    if best["cost"] > 1.15 * symbol_size:
        return None
    if best["alternative"] - best["cost"] < 0.06 * symbol_size:
        return None
    return {
        "positive": [float(best["positive_pos"][0]), float(best["positive_pos"][1])],
        "plus_ratio": best["plus_component"]["ratio"],
        "minus_ratio": best["minus_component"]["ratio"],
        "plus_centroid": [float(v) for v in best["plus_component"]["centroid"]],
        "minus_centroid": [float(v) for v in best["minus_component"]["centroid"]],
        "cost": best["cost"],
        "margin": best["alternative"] - best["cost"],
    }


def _refine_circle_source_axis(ink, dist, box, origin, pin_points, assigned, symbol_size):
    """Refine a circular source's pin axis from detached sign glyphs.

    The circle body is rotationally symmetric and real stylization varies the
    circle-radius / pin-length ratio, so template optimization can drift by
    ~15-25 degrees on extreme proportions.  Detached ``+`` / ``-`` glyphs give
    the true terminal axis; the collinear lead tips are then read from the ink
    extremes inside the detection box.
    """
    plus = np.asarray(assigned.get("plus_centroid", []), dtype=float)
    minus = np.asarray(assigned.get("minus_centroid", []), dtype=float)
    if plus.shape != (2,) or minus.shape != (2,):
        return None
    axis = plus - minus
    length = float(np.linalg.norm(axis))
    if length < 0.04 * symbol_size:
        return None
    axis = axis / length
    # Compare with the template's current terminal axis.
    current = np.asarray(pin_points["pos"], dtype=float) - np.asarray(
        pin_points["neg"], dtype=float
    )
    current_norm = float(np.linalg.norm(current))
    if current_norm < 1e-6:
        return None
    dot = float(np.clip(np.dot(axis, current / current_norm), -1.0, 1.0))
    if math.acos(dot) <= 0.14:  # <= ~8 degrees: template pose is already aligned
        return None
    ys, xs = np.where(ink > 0)
    if len(xs) < 4:
        return None
    px = xs.astype(float)
    py = ys.astype(float)
    x1, y1, x2, y2 = box
    inside = (
        (px >= x1 - 1.0)
        & (px <= x2 + 1.0)
        & (py >= y1 - 1.0)
        & (py <= y2 + 1.0)
    )
    if not inside.any():
        return None
    px, py = px[inside], py[inside]
    ox, oy = float(origin[0]), float(origin[1])
    rx = px - ox
    ry = py - oy
    along = rx * axis[0] + ry * axis[1]
    perp = np.abs(-rx * axis[1] + ry * axis[0])
    corridor = max(3.0, 0.08 * symbol_size)
    corridor_mask = perp <= corridor
    if not corridor_mask.any():
        return None
    along_c = along[corridor_mask]
    px_c, py_c = px[corridor_mask], py[corridor_mask]
    margin = max(1.2, 0.012 * symbol_size)
    pos_peak = float(along_c.max())
    neg_peak = float(along_c.min())
    if pos_peak - neg_peak < 0.30 * symbol_size:
        return None
    pos_cluster = along_c >= pos_peak - margin
    neg_cluster = along_c <= neg_peak + margin
    pos_point = [
        float(px_c[pos_cluster].mean()),
        float(py_c[pos_cluster].mean()),
    ]
    neg_point = [
        float(px_c[neg_cluster].mean()),
        float(py_c[neg_cluster].mean()),
    ]
    pin_points["pos"] = pos_point
    pin_points["neg"] = neg_point
    # Template local positive terminal points along (0, -1).
    theta = math.degrees(math.atan2(float(axis[0]), float(-axis[1]))) % 360.0
    return {
        "pos": pos_point,
        "neg": neg_point,
        "theta": theta,
        "axis_angle_deg": math.degrees(math.acos(dot)),
    }


def _symbol_confidence(score, fwd, rev):
    # Map the combined chamfer score to a conservative 0..1 confidence.
    value = (score - 0.48) / 0.38
    if fwd < 0.70 or rev < 0.28:
        value = min(value, 0.35)
    return float(max(0.0, min(1.0, value)))


def _result_entry(ident, cls, box, strategy, status, confidence, pins, warnings, extra=None):
    entry = {
        "id": ident,
        "class": cls,
        "box": [round(float(v), 6) for v in box],
        "strategy": strategy,
        "status": status,
        "confidence": round(float(confidence), 3),
        "orientation_deg": None,
        "mirrored": None,
        "polarity": None,
        "pins": {},
        "warnings": list(warnings or []),
    }
    for name, data in (pins or {}).items():
        if isinstance(data, dict):
            point = data.get("point")
            conf = data.get("confidence", confidence)
        else:
            point = data
            conf = confidence
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            continue
        x, y = float(point[0]), float(point[1])
        if not (math.isfinite(x) and math.isfinite(y)):
            continue
        entry["pins"][name] = {
            "point": [round(x, 2), round(y, 2)],
            "confidence": round(float(max(0.0, min(1.0, conf))), 3),
        }
    if extra:
        entry.update(extra)
    return entry


def _validate_detection(item, width, height, index):
    if not isinstance(item, dict):
        return None, f"Skipped detection {index + 1}: not an object."
    ident = item.get("id")
    if not isinstance(ident, str) or not ident.strip():
        return None, f"Skipped detection {index + 1}: missing id."
    ident = ident.strip()
    cls = item.get("class")
    if cls in detector.SINA_CLASSES:
        cls = detector._sina_class(cls)
    if cls not in VALID_CLASSES:
        return None, f"Skipped detection {ident}: unsupported class {item.get('class')!r}."
    box = item.get("box")
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None, f"Skipped detection {ident}: malformed box."
    try:
        x1, y1, x2, y2 = (float(v) for v in box)
    except (TypeError, ValueError):
        return None, f"Skipped detection {ident}: malformed box."
    if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
        return None, f"Skipped detection {ident}: non-finite box."
    if x2 <= x1 or y2 <= y1:
        return None, f"Skipped detection {ident}: reversed or empty box."
    if x1 < -1e-4 or y1 < -1e-4 or x2 > 1 + 1e-4 or y2 > 1 + 1e-4:
        return None, f"Skipped detection {ident}: box outside normalized bounds."
    x1, y1 = max(0.0, x1), max(0.0, y1)
    x2, y2 = min(1.0, x2), min(1.0, y2)
    if x2 - x1 <= 1e-4 or y2 - y1 <= 1e-4:
        return None, f"Skipped detection {ident}: zero-area box."
    try:
        score = float(item.get("score", 0.0))
    except (TypeError, ValueError):
        score = 0.0
    if not math.isfinite(score):
        score = 0.0
    return {
        "id": ident,
        "class": cls,
        "box": [x1, y1, x2, y2],
        "score": max(0.0, min(1.0, score)),
    }, None


def _crop_symbol(rgb, det, pad=3):
    height, width = rgb.shape[:2]
    x1, y1, x2, y2 = det["box"]
    bx1, by1, bx2, by2 = x1 * width, y1 * height, x2 * width, y2 * height
    ox = max(0, int(math.floor(bx1)) - pad)
    oy = max(0, int(math.floor(by1)) - pad)
    ex = min(width, int(math.ceil(bx2)) + pad + 1)
    ey = min(height, int(math.ceil(by2)) + pad + 1)
    if ex <= ox + 2 or ey <= oy + 2:
        return None
    roi = rgb[oy:ey, ox:ex]
    box_rel = (bx1 - ox, by1 - oy, bx2 - ox, by2 - oy)
    return roi, box_rel, (ox, oy)


def _map_point(point, offset):
    return [float(point[0] + offset[0]), float(point[1] + offset[1])]


def _pin_entry(points, confidence, pin_conf=None, pin_dist=None, pin_quality=None):
    result = {}
    for name, point in points.items():
        conf = confidence if pin_conf is None else pin_conf.get(name, confidence)
        if pin_dist is not None and name in pin_dist:
            # Penalise pins far from any ink; template pins should be close.
            distance = pin_dist[name]
            conf *= max(0.25, 1.0 - min(1.0, distance / 6.0) * 0.35)
        if pin_quality is not None:
            conf *= float(pin_quality.get(name, 1.0))
        # A raster-derived pin endpoint is always a review item; never claim
        # near-certainty above this cap.
        conf = min(conf, 0.78)
        result[name] = {
            "point": [float(point[0]), float(point[1])],
            "confidence": round(float(max(0.0, min(1.0, conf))), 3),
        }
    return result


def _triangle_grid(tip, direction, length, width, n=4):
    dx, dy = direction
    norm = math.hypot(dx, dy) or 1.0
    dx, dy = dx / norm, dy / norm
    base_x, base_y = tip[0] - dx * length, tip[1] - dy * length
    px, py = -dy, dx
    left = np.array([base_x + px * width / 2.0, base_y + py * width / 2.0])
    right = np.array([base_x - px * width / 2.0, base_y - py * width / 2.0])
    apex = np.array([tip[0], tip[1]], dtype=float)
    points = []
    for i in range(n + 1):
        for j in range(n + 1 - i):
            k = n - i - j
            points.append((apex * i + left * j + right * k) / n)
    return np.asarray(points)


def _triangle_fit_cost(ink, dist, tip, direction, length, width, cap):
    grid = _triangle_grid(tip, direction, length, width, n=4)
    d = _sample_dist(dist, grid[:, 0], grid[:, 1], cap)
    interior_cost = float(np.mean(d / cap))
    # Exterior ring: a candidate smaller than a real arrowhead (or than a
    # thick line) would be surrounded by ink on this ring and is penalised.
    dx, dy = direction
    norm = math.hypot(dx, dy) or 1.0
    dx, dy = dx / norm, dy / norm
    base_x, base_y = tip[0] - dx * length, tip[1] - dy * length
    px, py = -dy, dx
    apex = np.array([tip[0], tip[1]], dtype=float)
    left = np.array([base_x + px * width / 2.0, base_y + py * width / 2.0])
    right = np.array([base_x - px * width / 2.0, base_y - py * width / 2.0])
    centroid = (apex + left + right) / 3.0
    offset = max(1.4, min(3.0, 0.025 * max(length, width)))
    ring = []
    for a, b, is_base in ((apex, left, False), (left, right, True), (right, apex, False)):
        for t in (0.12, 0.3, 0.5, 0.7, 0.88):
            if is_base and 0.25 <= t <= 0.75:
                continue
            p = a * (1.0 - t) + b * t
            outward = p - centroid
            norm_out = float(np.linalg.norm(outward))
            if norm_out < 1e-6:
                continue
            ring.append(p + outward / norm_out * offset)
    if ring:
        ring = np.asarray(ring, dtype=float)
        h, w = ink.shape
        rx = np.clip(np.round(ring[:, 0]).astype(int), 0, w - 1)
        ry = np.clip(np.round(ring[:, 1]).astype(int), 0, h - 1)
        inside = (ring[:, 0] >= 0) & (ring[:, 0] <= w - 1) & (ring[:, 1] >= 0) & (ring[:, 1] <= h - 1)
        ring_ink = 0.0
        if inside.any():
            ring_ink = float(np.mean(ink[ry[inside], rx[inside]] > 0))
    else:
        ring_ink = 0.0
    return interior_cost + 0.85 * ring_ink


def _bjt_arrow_fit(ink, dist, params, mirror, paths, symbol_size, line_half=1.0):
    """Score filled arrowhead hypotheses along both BJT legs.

    A filled arrowhead is a dark triangular patch; sampling a triangle grid on
    the distance-to-ink map gives near-zero cost only when position, direction
    and leg all match.  The exterior-ring term rejects triangles hiding inside
    a thick stroke or a larger arrowhead.
    """
    cap = max(2.0, 0.032 * symbol_size)
    min_width = max(2.0, 1.6 * max(float(line_half), 0.8))
    hypotheses = []
    length_factors = (0.055, 0.075, 0.095, 0.115, 0.135)
    width_ratios = (0.45, 0.6, 0.75, 0.9)
    for leg in ("upper", "lower"):
        path = paths.get(leg)
        if not path:
            continue
        image_path = _transform_points(np.asarray(path, dtype=float), params, mirror)
        image_polyline = [
            (float(x), float(y)) for x, y in zip(image_path[0], image_path[1])
        ]
        for mode in ("outward", "inward"):
            best = None
            for fraction in (0.18, 0.26, 0.34, 0.42, 0.50, 0.58, 0.66, 0.74, 0.82, 0.90):
                tip, tangent = _point_on_polyline(image_polyline, fraction)
                direction = tangent if mode == "outward" else (-tangent[0], -tangent[1])
                for length_factor in length_factors:
                    length = max(4.0, length_factor * symbol_size)
                    for width_ratio in width_ratios:
                        width = length * width_ratio
                        if width < min_width or length < width * 1.1:
                            continue
                        cost = _triangle_fit_cost(
                            ink, dist, tip, direction, length, width, cap
                        )
                        if best is None or cost < best["cost"]:
                            best = {
                                "leg": leg,
                                "mode": mode,
                                "fraction": fraction,
                                "length": length,
                                "width": width,
                                "cost": cost,
                                "tip": list(tip),
                                "direction": list(direction),
                            }
            if best is not None:
                hypotheses.append(best)
    if len(hypotheses) < 2:
        return None
    hypotheses.sort(key=lambda h: h["cost"])
    best = hypotheses[0]
    opposite = [h for h in hypotheses if h["mode"] != best["mode"]]
    other_leg = [h for h in hypotheses if h["mode"] == best["mode"] and h["leg"] != best["leg"]]
    second_cost = min(
        [h["cost"] for h in opposite] + [h["cost"] for h in other_leg] + [1.0]
    )
    return {
        "best": best,
        "second_cost": float(second_cost),
        "margin": float(second_cost - best["cost"]),
        "hypotheses": hypotheses,
    }


def _recognize_bjt_hybrid(roi, box, offset, det):
    ink, dist = _preprocess(roi)
    templates = _templates_for("bjt", "hybrid")
    fits = [
        _refine_template(tpl, ink, dist, box, max_candidates=3, maxiter=90)
        for tpl in templates
    ]
    fits = [fit for fit in fits if fit is not None]
    if not fits:
        return None, ["BJT template fit failed."]
    fits.sort(key=lambda f: -f["score"])
    best = fits[0]
    confidence = _symbol_confidence(best["score"], best["fwd"], best["rev"])
    warnings = []
    if confidence < SYMBOL_RELIABLE_CONFIDENCE or best["fwd"] < 0.72:
        return (
            _result_entry(
                det["id"],
                "bjt",
                det["box"],
                "hybrid",
                "uncertain",
                confidence,
                {},
                ["BJT symbol geometry did not match reliably."],
            ),
            ["BJT symbol geometry did not match reliably."],
        )
    pins = best["pins"]
    symbol_size = max(box[2] - box[0], box[3] - box[1])
    paths = best["template"]["meta"].get("paths", {})
    mapped_paths = {}
    for leg in ("upper", "lower"):
        path = paths.get(leg)
        if not path:
            continue
        ix, iy = _transform_points(
            np.asarray(path, dtype=float), best["params"], best["mirror"]
        )
        mapped_paths[leg] = [(float(x), float(y)) for x, y in zip(ix, iy)]
    inside = _inside_distance(ink)
    skeleton = _thin(ink)
    line_half = (
        float(np.median(inside[skeleton > 0])) if np.any(skeleton > 0) else 1.0
    )
    blobs = _thick_blobs(ink, dist)
    candidates = []
    for blob in blobs:
        centroid = np.array(blob["centroid"], dtype=float)
        nearest_leg = None
        for leg, polyline in mapped_paths.items():
            distance, fraction, tangent = _polyline_projection(centroid, polyline)
            if nearest_leg is None or distance < nearest_leg[0]:
                nearest_leg = (distance, fraction, tangent, leg)
        if nearest_leg is None:
            continue
        perp, fraction, tangent, leg = nearest_leg
        if perp > max(3.5, 0.065 * symbol_size):
            continue
        if not 0.18 <= fraction <= 0.86:
            continue
        ratio = blob["max_dist"] / max(line_half, 0.5)
        if ratio < 1.6:
            continue
        arrow_dir = np.array(blob["direction"], dtype=float)
        dot = float(np.dot(arrow_dir, tangent))
        # Standard BJT arrowheads lie on the outer half for NPN (pointing
        # outward) and on the inner half for PNP (pointing inward).  The blob
        # direction confirms the hypothesis when the thick core is clean.
        mode = "npn" if fraction > 0.5 else "pnp"
        agrees = (mode == "npn" and dot > 0.25) or (mode == "pnp" and dot < -0.25)
        score = float(blob["area"]) * (ratio ** 1.5) * (1.5 if agrees else 1.0)
        candidates.append(
            {
                "leg": leg,
                "fraction": float(fraction),
                "perp": float(perp),
                "dot": dot,
                "mode": mode,
                "agrees": agrees,
                "area": int(blob["area"]),
                "ratio": float(ratio),
                "score": score,
                "centroid": blob["centroid"],
            }
        )
    if not candidates:
        # Open-arrow or unusual rendering: try polarity templates only when
        # their margin is clear; otherwise abstain rather than guessing.
        fallback = _recognize_bjt_template_pose(ink, dist, box, det)
        if fallback is not None and fallback["status"] == "ok" and fallback["confidence"] >= 0.55:
            return fallback, fallback["warnings"]
        return (
            _result_entry(
                det["id"],
                "bjt",
                det["box"],
                "hybrid",
                "uncertain",
                min(confidence, 0.45),
                {},
                ["BJT arrowhead not found; polarity/pin order is uncertain."],
            ),
            ["BJT arrowhead not found; polarity/pin order is uncertain."],
        )
    candidates.sort(key=lambda c: -c["score"])
    chosen = candidates[0]
    opposite = [c for c in candidates if c["mode"] != chosen["mode"]]
    margin = chosen["score"] - (opposite[0]["score"] if opposite else 0.0)
    relative_margin = margin / max(chosen["score"], 1e-6)
    emitter_name = chosen["leg"]
    collector_name = "lower" if emitter_name == "upper" else "upper"
    polarity = chosen["mode"]
    quality = min(1.0, max(0.0, (chosen["ratio"] - 1.4) / 2.2))
    agreement_factor = 1.0 if chosen["agrees"] else 0.72
    margin_factor = min(1.0, 0.55 + 0.45 * relative_margin)
    final_conf = float(
        max(
            0.0,
            min(1.0, confidence * (0.45 + 0.55 * quality) * agreement_factor * margin_factor),
        )
    )
    if not chosen["agrees"]:
        warnings.append("BJT arrowhead shape and emitter-leg position disagree; polarity relies on position.")
    if opposite and relative_margin < 0.12:
        warnings.append("Competing BJT arrowhead candidates are close in score.")
    if final_conf < SYMBOL_RELIABLE_CONFIDENCE:
        return (
            _result_entry(
                det["id"],
                "bjt",
                det["box"],
                "hybrid",
                "uncertain",
                final_conf,
                {},
                ["BJT arrowhead/polarity evidence is ambiguous."],
            ),
            ["BJT arrowhead/polarity evidence is ambiguous."],
        )
    emitter = pins[emitter_name]
    collector = pins[collector_name]
    mapped_pins = {
        "base": _map_point(pins["base"], offset),
        "collector": _map_point(collector, offset),
        "emitter": _map_point(emitter, offset),
    }
    result = _result_entry(
        det["id"],
        "bjt",
        det["box"],
        "hybrid",
        "ok",
        final_conf,
        _pin_entry(mapped_pins, final_conf, pin_quality=best.get("pin_quality")),
        warnings,
        extra={
            "orientation_deg": round(float(best["params"][0] % 360.0), 2),
            "mirrored": bool(best["mirror"]),
            "polarity": polarity,
            "pose_quality": round(float(best["score"]), 4),
            "arrow_dot": round(chosen["dot"], 3),
            "arrow_leg_fraction": round(chosen["fraction"], 3),
            "arrow_direction_agrees": bool(chosen["agrees"]),
        },
    )
    return result, warnings


def _recognize_bjt_template_pose(ink, dist, box, det):
    templates = _templates_for("bjt", "template")
    fits = [
        _refine_template(tpl, ink, dist, box, max_candidates=2, maxiter=80)
        for tpl in templates
    ]
    fits = [fit for fit in fits if fit is not None]
    if not fits:
        return None
    fits.sort(key=lambda f: -f["score"])
    best = fits[0]
    conf = _symbol_confidence(best["score"], best["fwd"], best["rev"])
    # Margin against opposite polarity template.
    opposite = [f for f in fits if f["template"]["polarity"] != best["template"]["polarity"]]
    margin = best["score"] - (opposite[0]["score"] if opposite else 0.0)
    if conf < 0.45 or margin < 0.015:
        return _result_entry(
            det["id"], "bjt", det["box"], "template", "uncertain", min(conf, 0.45), {},
            ["BJT polarity template margin is too small."],
        )
    pins = best["pins"]
    names_ok = all(k in pins for k in ("base", "collector", "emitter"))
    if not names_ok:
        return None
    return _result_entry(
        det["id"], "bjt", det["box"], "template", "ok", conf,
        _pin_entry(
            pins,
            conf,
            pin_dist=best.get("pin_dist"),
            pin_quality=best.get("pin_quality"),
        ),
        [],
        extra={
            "polarity": best["template"]["polarity"],
            "orientation_deg": round(float(best["params"][0] % 360.0), 2),
            "mirrored": bool(best["mirror"]),
            "pose_quality": round(float(best["score"]), 4),
            "polarity_margin": round(float(margin), 4),
        },
    )


def _recognize_mosfet_hybrid(roi, box, offset, det):
    ink, dist = _preprocess(roi)
    templates = _templates_for("mosfet", "hybrid")
    fits = [
        _refine_template(tpl, ink, dist, box, max_candidates=2, maxiter=80)
        for tpl in templates
    ]
    fits = [fit for fit in fits if fit is not None]
    if not fits:
        return _result_entry(
            det["id"], "mosfet", det["box"], "hybrid", "uncertain", 0.0, {},
            ["MOSFET template fit failed."],
        ), ["MOSFET template fit failed."]
    fits.sort(key=lambda f: -f["score"])
    best = fits[0]
    confidence = _symbol_confidence(best["score"], best["fwd"], best["rev"])
    warnings = []
    if confidence < SYMBOL_RELIABLE_CONFIDENCE or best["fwd"] < 0.70:
        return _result_entry(
            det["id"], "mosfet", det["box"], "hybrid", "uncertain", confidence, {},
            ["MOSFET symbol geometry did not match reliably."],
        ), ["MOSFET symbol geometry did not match reliably."]
    arrow = _arrow_blob_analysis(ink, dist)
    pins = dict(best["pins"])
    meta = best["template"]["meta"]
    style = meta.get("style")
    if not arrow:
        fallback = _recognize_mosfet_template_pose(ink, dist, box, det)
        if fallback is not None and fallback["status"] == "ok":
            return fallback, fallback["warnings"]
        return _result_entry(
            det["id"], "mosfet", det["box"], "hybrid", "uncertain",
            min(confidence, 0.45), {},
            ["MOSFET arrowhead not found; polarity/source identity is uncertain."],
        ), ["MOSFET arrowhead not found; polarity/source identity is uncertain."]
    centroid = np.array(arrow["centroid"], dtype=float)
    if style == "bulk":
        # The bulk arrow determines polarity; drain/source convention is read
        # from the best pose.  A truly separate-bulk symbol is symmetric under
        # reflection across the channel axis, so flag low confidence when the
        # reflected pose fits about equally well.
        arrow_from = best["meta_points"].get("arrow_from")
        arrow_to = best["meta_points"].get("arrow_to")
        if arrow_from is None or arrow_to is None:
            return _result_entry(
                det["id"], "mosfet", det["box"], "hybrid", "uncertain", 0.3, {},
                ["MOSFET bulk axis could not be resolved."],
            ), ["MOSFET bulk axis could not be resolved."]
        outward = np.array(arrow_to, dtype=float) - np.array(arrow_from, dtype=float)
        norm = float(np.linalg.norm(outward))
        if norm <= 1e-6:
            return _result_entry(
                det["id"], "mosfet", det["box"], "hybrid", "uncertain", 0.3, {},
                ["MOSFET bulk axis could not be resolved."],
            ), ["MOSFET bulk axis could not be resolved."]
        outward /= norm
        dot = float(np.dot(np.array(arrow["direction"], dtype=float), outward))
        if abs(dot) < 0.35:
            return _result_entry(
                det["id"], "mosfet", det["box"], "hybrid", "uncertain", 0.35, {},
                ["MOSFET arrow direction is ambiguous."],
            ), ["MOSFET arrow direction is ambiguous."]
        polarity = "n" if dot < 0 else "p"
        final_conf = float(max(0.0, min(1.0, confidence * (0.45 + 0.55 * min(1.0, (abs(dot) - 0.25) / 0.55)))))
        # Check symmetry ambiguity by scoring the vertical reflection.
        warnings.append(
            "MOSFET drain/source role for a separate-bulk symbol is symmetric; verify orientation."
        )
        # Use a moderate confidence penalty for the symmetric ambiguity.
        final_conf *= 0.8
    else:
        upper_terminal = np.array(pins["drain"], dtype=float)
        lower_terminal = np.array(pins["source"], dtype=float)
        # Which channel terminal is the source?  The source arrow blob sits on
        # the source lead; choose the nearer terminal.
        d_drain = float(np.linalg.norm(centroid - upper_terminal))
        d_source = float(np.linalg.norm(centroid - lower_terminal))
        if d_source <= d_drain:
            source_pt, drain_pt = lower_terminal, upper_terminal
        else:
            source_pt, drain_pt = upper_terminal, lower_terminal
        # Resolve the geometric source-lead path that ends at source_pt.
        paths = best["template"]["meta"].get("paths", {})
        mapped_paths = {}
        for pname, path in paths.items():
            if not path:
                continue
            ix, iy = _transform_points(np.asarray(path, dtype=float), best["params"], best["mirror"])
            mapped_paths[pname] = np.stack([ix, iy], axis=1)
        if not mapped_paths:
            return _result_entry(
                det["id"], "mosfet", det["box"], "hybrid", "uncertain", 0.3, {},
                ["MOSFET source path could not be resolved."],
            ), ["MOSFET source path could not be resolved."]
        source_path = min(
            mapped_paths.values(),
            key=lambda arr: float(np.linalg.norm(arr[-1] - source_pt)),
        )
        # The source arrow may be drawn on the horizontal channel-to-corner
        # segment or on the vertical corner-to-terminal segment.  Compare the
        # arrow direction against both outward segment directions.
        arrow_vec = np.array(arrow["direction"], dtype=float)
        segment_dots = []
        for a, b in zip(source_path, source_path[1:]):
            vec = np.array(b, dtype=float) - np.array(a, dtype=float)
            length = float(np.linalg.norm(vec))
            if length <= 1e-6:
                continue
            segment_dots.append(float(np.dot(arrow_vec, vec / length)))
        if not segment_dots:
            return _result_entry(
                det["id"], "mosfet", det["box"], "hybrid", "uncertain", 0.3, {},
                ["MOSFET source axis could not be resolved."],
            ), ["MOSFET source axis could not be resolved."]
        dot = max(segment_dots, key=abs)
        if abs(dot) < 0.35:
            return _result_entry(
                det["id"], "mosfet", det["box"], "hybrid", "uncertain", 0.35, {},
                ["MOSFET arrow direction is ambiguous."],
            ), ["MOSFET arrow direction is ambiguous."]
        polarity = "n" if dot > 0 else "p"
        final_conf = float(max(0.0, min(1.0, confidence * (0.45 + 0.55 * min(1.0, (abs(dot) - 0.25) / 0.55)))))
        pins = {
            "gate": pins["gate"],
            "source": source_pt,
            "drain": drain_pt,
        }
        if "bulk" in best["pins"]:
            pins["bulk"] = best["pins"]["bulk"]
    mapped_pins = {
        "gate": _map_point(pins["gate"], offset),
        "drain": _map_point(pins["drain"], offset),
        "source": _map_point(pins["source"], offset),
    }
    if "bulk" in pins:
        mapped_pins["bulk"] = _map_point(pins["bulk"], offset)
    final_conf = float(max(0.0, min(1.0, final_conf)))
    pin_conf = {name: final_conf for name in mapped_pins}
    result = _result_entry(
        det["id"], "mosfet", det["box"], "hybrid", "ok", final_conf,
        _pin_entry(
            mapped_pins,
            final_conf,
            pin_conf,
            pin_quality=best.get("pin_quality"),
        ),
        warnings,
        extra={
            "polarity": polarity,
            "orientation_deg": round(float(best["params"][0] % 360.0), 2),
            "mirrored": bool(best["mirror"]),
            "pose_quality": round(float(best["score"]), 4),
            "arrow_dot": round(dot, 3),
            "bulk_internal_to_source": bool(style != "bulk"),
        },
    )
    return result, warnings


def _recognize_mosfet_template_pose(ink, dist, box, det):
    templates = _templates_for("mosfet", "template")
    fits = [
        _refine_template(tpl, ink, dist, box, max_candidates=2, maxiter=75)
        for tpl in templates
    ]
    fits = [fit for fit in fits if fit is not None]
    if not fits:
        return None
    fits.sort(key=lambda f: -f["score"])
    best = fits[0]
    conf = _symbol_confidence(best["score"], best["fwd"], best["rev"])
    opposite = [f for f in fits if f["template"]["polarity"] != best["template"]["polarity"]]
    margin = best["score"] - (opposite[0]["score"] if opposite else 0.0)
    if conf < 0.45 or margin < 0.01:
        return _result_entry(
            det["id"], "mosfet", det["box"], "template", "uncertain",
            min(conf, 0.45), {}, ["MOSFET polarity template margin is too small."],
        )
    return _result_entry(
        det["id"], "mosfet", det["box"], "template", "ok", conf,
        _pin_entry(
            best["pins"],
            conf,
            pin_dist=best.get("pin_dist"),
            pin_quality=best.get("pin_quality"),
        ),
        [],
        extra={
            "polarity": best["template"]["polarity"],
            "orientation_deg": round(float(best["params"][0] % 360.0), 2),
            "mirrored": bool(best["mirror"]),
            "pose_quality": round(float(best["score"]), 4),
            "polarity_margin": round(float(margin), 4),
        },
    )


def _recognize_simple_template(cls, roi, box, offset, det, strategy="hybrid"):
    if cls == "diode" and strategy == "hybrid":
        topo_entry, topo_notes = _recognize_diode_topology(roi, box, offset, det)
        if topo_entry.get("status") == "ok" and topo_entry.get("confidence", 0.0) >= 0.70:
            topo_entry["strategy"] = "hybrid"
            return topo_entry, topo_notes
    ink, dist = _preprocess(roi)
    templates = _templates_for(cls, strategy)
    if not templates:
        return _result_entry(
            det["id"], cls, det["box"], strategy, "unsupported", 0.0, {},
            [f"No {cls} template available."],
        ), [f"No {cls} template available."]
    fits = [
        _refine_template(tpl, ink, dist, box, max_candidates=3, maxiter=95)
        for tpl in templates
    ]
    fits = [fit for fit in fits if fit is not None]
    if not fits:
        return _result_entry(
            det["id"], cls, det["box"], strategy, "uncertain", 0.0, {},
            [f"{cls} template fit failed."],
        ), [f"{cls} template fit failed."]
    fits.sort(key=lambda f: -f["score"])
    best = fits[0]
    confidence = _symbol_confidence(best["score"], best["fwd"], best["rev"])
    warnings = []
    margin = best["score"] - (fits[1]["score"] if len(fits) > 1 else 0.0)
    if len(fits) > 1 and margin < 0.012:
        confidence *= 0.7
        warnings.append(f"{cls} template match is close to an alternative orientation.")
    if confidence < SYMBOL_RELIABLE_CONFIDENCE or best["fwd"] < 0.70:
        return _result_entry(
            det["id"], cls, det["box"], strategy, "uncertain", confidence, {},
            [f"{cls} symbol geometry did not match reliably."],
        ), [f"{cls} symbol geometry did not match reliably."]
    pin_points = {name: list(point) for name, point in best["pins"].items()}
    pin_dist_map = dict(best.get("pin_dist", {}))
    signs = best["template"]["meta"].get("signs")
    if cls in ("opamp", "voltage") and signs:
        pair = ("plus", "minus") if cls == "opamp" else ("pos", "neg")
        symbol_size = max(box[2] - box[0], box[3] - box[1])
        original_candidates = [list(pin_points[pair[0]]), list(pin_points[pair[1]])]
        candidate_map = {pair[0]: original_candidates[0], pair[1]: original_candidates[1]}
        assigned = _assign_signs(ink, candidate_map, pair[0], pair[1], symbol_size)
        if assigned is not None:
            positive_point = list(assigned["positive"])
            negative = max(
                original_candidates,
                key=lambda p: float(
                    np.hypot(p[0] - positive_point[0], p[1] - positive_point[1])
                ),
            )
            pin_points[pair[0]] = positive_point
            pin_points[pair[1]] = [float(negative[0]), float(negative[1])]
            best["sign_method"] = "components"
            best["sign_margin"] = round(float(assigned["margin"] / max(symbol_size, 1.0)), 4)
        else:
            cap = best["cap"]
            glyph_fit = _glyph_assignment_fit(
                dist, signs, best["params"], best["mirror"], cap, symbol_size
            )
            if glyph_fit is not None:
                best_cost = min(glyph_fit["keep_cost"], glyph_fit["swap_cost"])
                margin = glyph_fit["margin"]
                if glyph_fit["swapped"] and margin >= 0.03:
                    a, b = pair
                    pin_points[a], pin_points[b] = pin_points[b], pin_points[a]
                    pin_dist_map[a], pin_dist_map[b] = (
                        pin_dist_map.get(b, 0.0),
                        pin_dist_map.get(a, 0.0),
                    )
                    best["sign_swapped"] = True
                if margin < 0.03 or best_cost > 0.32:
                    confidence = min(confidence, 0.5)
                    warnings.append(f"{cls} input/source polarity signs are inconclusive.")
                best["sign_margin"] = round(float(margin), 4)
                best["sign_method"] = "local_glyph_fit"
        if (
            cls == "voltage"
            and assigned is not None
            and best["template"]["meta"].get("style") == "circle"
        ):
            refined = _refine_circle_source_axis(
                ink,
                dist,
                box,
                (best["params"][3], best["params"][4]),
                pin_points,
                assigned,
                symbol_size,
            )
            if refined is not None:
                best["orientation_override_deg"] = refined["theta"]
                best["sign_method"] = "components_axis"
                for name in pair:
                    point = pin_points[name]
                    pin_dist_map[name] = float(
                        _sample_dist(
                            dist,
                            np.array([point[0]]),
                            np.array([point[1]]),
                            best["cap"],
                        )[0]
                    )
    pin_conf = {}
    for name, point in pin_points.items():
        local = max(0.45, 1.0 - min(1.0, pin_dist_map.get(name, 0.0) / 5.5) * 0.35)
        pin_conf[name] = confidence * local
    pins = {name: _map_point(point, offset) for name, point in pin_points.items()}
    extra = {
        "orientation_deg": round(
            float(best.get("orientation_override_deg", best["params"][0]) % 360.0),
            2,
        ),
        "mirrored": bool(best["mirror"]),
        "pose_quality": round(float(best["score"]), 4),
        "sign_swapped": bool(best.get("sign_swapped", False)),
    }
    if "sign_margin" in best:
        extra["sign_margin"] = best["sign_margin"]
    if "sign_method" in best:
        extra["sign_method"] = best["sign_method"]
    polarity = best["template"]["polarity"]
    if cls == "diode":
        polarity = "anode_cathode"
    if cls in ("opamp", "ground"):
        polarity = None
    extra["polarity"] = polarity
    # Reject low-margin polarity signs for op-amp / voltage if reflected pose
    # almost fits equally, which means the +/- signs were inconclusive.
    if cls in ("opamp", "voltage") and len(fits) > 1:
        best_alt = None
        for other in fits[1:]:
            if other["template"]["name"] != best["template"]["name"]:
                continue
            # Body-only score of the alternative pose vs sign region is hard to
            # separate globally; overall score margin is a conservative proxy.
            best_alt = other
            break
        if best_alt is not None and best_alt["score"] > best["score"] - 0.006:
            confidence = min(confidence, 0.5)
            extra["status"] = "uncertain"
    status = "ok" if confidence >= SYMBOL_RELIABLE_CONFIDENCE else "uncertain"
    return _result_entry(
        det["id"], cls, det["box"], strategy, status, confidence,
        _pin_entry(
            pins,
            confidence,
            pin_conf,
            pin_dist_map,
            pin_quality=best.get("pin_quality"),
        ),
        warnings,
        extra,
    ), warnings


# ---------------------------------------------------------------------------
# Topology-only strategy (independent geometric analysis)


def _recognize_diode_topology(roi, box, offset, det):
    ink, dist = _preprocess(roi)
    h, w = ink.shape
    # Locate a filled triangle across several erosion thresholds: a low
    # percentile of inside-distance estimates the thin stroke half-width even
    # when the filled triangle dominates the ink area.
    triangles = []
    inside = _inside_distance(ink)
    values = inside[ink > 0]
    if len(values):
        line_half = float(np.percentile(values, 15))
        thresholds = []
        for factor in (1.6, 2.4, 3.2):
            thresholds.append(max(1.5, line_half * factor))
        thresholds.extend((4.0, 5.5))
        thresholds = sorted(set(round(t, 2) for t in thresholds))
        for threshold in thresholds:
            thick = ((inside >= threshold) & (ink > 0)).astype(np.uint8)
            count, labels, stats, _ = cv2.connectedComponentsWithStats(thick, connectivity=8)
            for label in range(1, count):
                if stats[label, cv2.CC_STAT_AREA] < 8:
                    continue
                comp = (labels == label).astype(np.uint8) * 255
                contours, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                if not contours:
                    continue
                contour = max(contours, key=cv2.contourArea)
                hull = cv2.convexHull(contour)
                epsilon = 0.055 * cv2.arcLength(hull, True)
                approx = cv2.approxPolyDP(hull, epsilon, True)
                if len(approx) == 3 and cv2.contourArea(approx) >= 8:
                    triangles.append((cv2.contourArea(approx), approx.reshape(-1, 2).astype(float)))
    # Outline triangles (and inner holes) are still available from full ink.
    contours, _ = cv2.findContours(ink * 255, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < 10:
            continue
        epsilon = 0.055 * cv2.arcLength(contour, True)
        approx = cv2.approxPolyDP(contour, epsilon, True)
        if len(approx) == 3:
            triangles.append((area, approx.reshape(-1, 2).astype(float)))
    triangles.sort(key=lambda item: -item[0])
    if not triangles:
        return _result_entry(
            det["id"], "diode", det["box"], "topology", "uncertain", 0.0, {},
            ["Diode triangle contour not found."],
        ), ["Diode triangle contour not found."]
    tri = triangles[0][1]
    # The true apex points toward the cathode bar.  Test each vertex by
    # scanning the ink slabs immediately beyond it along its candidate axis:
    # the cathode bar produces a wide perpendicular span, whereas the wrong
    # vertices only lead into background/narrow background strokes.
    inside_ys, inside_xs = np.where(ink > 0)
    all_pts = np.stack([inside_xs, inside_ys], axis=1).astype(float)
    best_apex = None
    for i in range(3):
        a = tri[i]
        other = [tri[(i + 1) % 3], tri[(i + 2) % 3]]
        base_mid_i = (other[0] + other[1]) / 2.0
        axis_i = a - base_mid_i
        norm_i = float(np.linalg.norm(axis_i))
        if norm_i <= 1e-6:
            continue
        axis_i = axis_i / norm_i
        base_width_i = float(np.linalg.norm(other[0] - other[1]))
        if base_width_i <= 1e-6:
            continue
        perp_i = np.array([-axis_i[1], axis_i[0]])
        rel = all_pts - a
        along = rel @ axis_i
        perp = np.abs(rel @ perp_i)
        max_span = 0.0
        limit = max(3.0, 0.5 * base_width_i)
        for center in np.arange(1.0, limit + 0.1, 1.5):
            slab = perp[(along >= center - 1.5) & (along <= center + 1.5)]
            if len(slab) >= 2:
                span = float(slab.max() - slab.min())
                if span > max_span:
                    max_span = span
        score = max_span / base_width_i
        if best_apex is None or score > best_apex[0]:
            best_apex = (score, i)
    if best_apex is None:
        return _result_entry(
            det["id"], "diode", det["box"], "topology", "uncertain", 0.0, {},
            ["Diode triangle vertices are degenerate."],
        ), ["Diode triangle vertices are degenerate."]
    apex_index = best_apex[1]
    bar_support = float(best_apex[0])
    apex = tri[apex_index]
    base_indices = [i for i in range(3) if i != apex_index]
    a, b = tri[base_indices[0]], tri[base_indices[1]]
    base_mid = (a + b) / 2.0
    axis = apex - base_mid
    norm = float(np.linalg.norm(axis))
    if norm < 1e-6:
        return _result_entry(
            det["id"], "diode", det["box"], "topology", "uncertain", 0.0, {},
            ["Diode triangle axis is degenerate."],
        ), ["Diode triangle axis is degenerate."]
    axis /= norm
    ys, xs = np.where(ink > 0)
    pts = np.stack([xs, ys], axis=1).astype(float)
    # Use ink inside the detection box for pin-tip extents.
    x1, y1, x2, y2 = box
    inside_box = (
        (pts[:, 0] >= x1 - 1.5)
        & (pts[:, 0] <= x2 + 1.5)
        & (pts[:, 1] >= y1 - 1.5)
        & (pts[:, 1] <= y2 + 1.5)
    )
    box_pts = pts[inside_box] if inside_box.any() else pts
    proj = (box_pts - base_mid) @ axis
    cathode_extent = float(proj.max())
    anode_extent = float(proj.min())
    anode_pt = base_mid + axis * anode_extent
    cathode_pt = base_mid + axis * cathode_extent
    bar_ok = bar_support >= 0.4
    confidence = 0.88 if bar_ok else 0.5
    ys_all, xs_all = np.where(ink > 0)
    has_outer_ink = bool(
        (
            (xs_all < x1 - 2.2)
            | (xs_all > x2 + 2.2)
            | (ys_all < y1 - 2.2)
            | (ys_all > y2 + 2.2)
        ).any()
    )
    if has_outer_ink:
        confidence = min(confidence, 0.78)
    pins = {
        "anode": _map_point(anode_pt, offset),
        "cathode": _map_point(cathode_pt, offset),
    }
    status = "ok" if confidence >= SYMBOL_RELIABLE_CONFIDENCE and bar_ok else "uncertain"
    return _result_entry(
        det["id"], "diode", det["box"], "topology", status, confidence,
        _pin_entry(pins, confidence), [],
        extra={
            "polarity": "anode_cathode",
            "orientation_deg": round(math.degrees(math.atan2(axis[1], axis[0])) % 360.0, 2),
            "mirrored": False,
            "pose_quality": round(float(confidence), 4),
        },
    ), []


def _line_segments(ink, min_length=8):
    contours, _ = cv2.findContours(ink * 255, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    segments = []
    mask = cv2.cvtColor(ink * 255, cv2.COLOR_GRAY2BGR)
    edges = cv2.Canny(mask, 50, 150)
    lines = cv2.HoughLinesP(
        edges, 1, np.pi / 180.0, threshold=max(8, min_length), minLineLength=min_length, maxLineGap=3
    )
    if lines is None:
        return segments
    for line in np.asarray(lines).reshape(-1, 4):
        x1, y1, x2, y2 = (float(v) for v in line)
        length = math.hypot(x2 - x1, y2 - y1)
        if length >= min_length:
            segments.append((length, (x1, y1), (x2, y2)))
    segments.sort(key=lambda s: -s[0])
    return segments


def _recognize_ground_topology(roi, box, offset, det):
    ink, dist = _preprocess(roi)
    # Separate ink components; ground bars are parallel segments.
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    segments = _line_segments(ink, min_length=max(4, int(0.12 * max(ink.shape))))
    if not segments:
        return _result_entry(
            det["id"], "ground", det["box"], "topology", "uncertain", 0.0, {},
            ["Ground symbol line structure not found."],
        ), ["Ground symbol line structure not found."]
    # Cluster segments by angle (mod 180) and lines perpendicular to stem.
    candidates = []
    for length, a, b in segments:
        ang = math.atan2(b[1] - a[1], b[0] - a[0]) % math.pi
        mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
        candidates.append({"length": length, "angle": ang, "mid": mid, "a": a, "b": b})
    # Find the orientation with several parallel lines stacked along normal.
    best_group = []
    for ref in candidates:
        ang = ref["angle"]
        ux, uy = math.cos(ang), math.sin(ang)
        nx, ny = -uy, ux
        group = []
        for item in candidates:
            da = abs((item["angle"] - ang + math.pi / 2) % math.pi - math.pi / 2)
            if da > math.radians(12):
                continue
            dx = item["mid"][0] - ref["mid"][0]
            dy = item["mid"][1] - ref["mid"][1]
            along = abs(dx * ux + dy * uy)
            if along > max(2.5, ref["length"] * 0.18):
                continue
            item_along = abs(dx * ux + dy * uy)
            if item_along <= max(2.5, ref["length"] * 0.18):
                group.append(item)
        # Deduplicate near duplicate Hough segments.
        unique = []
        for item in sorted(group, key=lambda z: -z["length"]):
            if any(
                math.hypot(item["mid"][0] - old["mid"][0], item["mid"][1] - old["mid"][1]) < 2.0
                for old in unique
            ):
                continue
            unique.append(item)
        if len(unique) > len(best_group):
            best_group = unique
    if len(best_group) < 2:
        return _result_entry(
            det["id"], "ground", det["box"], "topology", "uncertain", 0.0, {},
            ["Ground bars not identified."],
        ), ["Ground bars not identified."]
    # Stem is the remaining long line roughly perpendicular to bars.
    bar_ang = best_group[0]["angle"]
    ux, uy = math.cos(bar_ang), math.sin(bar_ang)
    nx, ny = -uy, ux
    centers = [(item["mid"][0] * nx + item["mid"][1] * ny, item) for item in best_group]
    centers.sort(key=lambda z: z[0])
    stem_candidates = []
    for item in candidates:
        if item in best_group:
            continue
        da = abs((item["angle"] - bar_ang + math.pi / 2) % math.pi - math.pi / 2)
        if abs(da - math.pi / 2) > math.radians(20):
            continue
        # Must pass near the widest bar center.
        mid = item["mid"]
        offset_perp = abs((mid[0] - best_group[0]["mid"][0]) * ux + (mid[1] - best_group[0]["mid"][1]) * uy)
        if offset_perp < max(3.0, best_group[0]["length"] * 0.22):
            stem_candidates.append(item)
    if not stem_candidates:
        return _result_entry(
            det["id"], "ground", det["box"], "topology", "uncertain", 0.0, {},
            ["Ground stem not identified."],
        ), ["Ground stem not identified."]
    stem = max(stem_candidates, key=lambda z: z["length"])
    # Pin is stem endpoint farthest from the bars along the stem direction.
    bar_centroid = np.mean([item["mid"] for item in best_group], axis=0)
    endpoints = [np.array(stem["a"]), np.array(stem["b"])]
    pin = max(endpoints, key=lambda p: float(np.linalg.norm(p - bar_centroid)))
    # Refine to extreme ink along stem direction near pin.
    ys, xs = np.where(ink > 0)
    pts = np.stack([xs, ys], axis=1).astype(float)
    axis = pin - np.array(stem["mid"])
    norm = float(np.linalg.norm(axis))
    if norm > 1e-6:
        axis /= norm
        proj = (pts - bar_centroid) @ axis
        pin = bar_centroid + axis * float(proj.max())
    confidence = 0.72 if len(best_group) >= 3 else 0.58
    status = "ok" if len(best_group) >= 3 else "uncertain"
    return _result_entry(
        det["id"], "ground", det["box"], "topology", status, confidence,
        {"gnd": {"point": _map_point(pin, offset), "confidence": confidence}},
        [],
        extra={
            "orientation_deg": round(math.degrees(math.atan2(axis[1], axis[0])) % 360.0, 2)
            if norm > 1e-6
            else None,
            "mirrored": False,
            "pose_quality": round(float(confidence), 4),
        },
    ), []


def _recognize_bjt_topology(roi, box, offset, det):
    ink, dist = _preprocess(roi)
    arrow = _arrow_blob_analysis(ink, dist)
    if not arrow:
        return _result_entry(
            det["id"], "bjt", det["box"], "topology", "uncertain", 0.0, {},
            ["BJT arrowhead blob not found."],
        ), ["BJT arrowhead blob not found."]
    # Terminal endpoints from ink skeleton endpoints close to ROI border.
    sk = _thin(ink)
    ys, xs = np.where(sk > 0)
    if len(xs) < 5:
        return _result_entry(
            det["id"], "bjt", det["box"], "topology", "uncertain", 0.0, {},
            ["BJT skeleton is empty."],
        ), ["BJT skeleton is empty."]
    h, w = ink.shape
    # Find skeleton endpoints (one neighbor) and keep those near box border.
    padded = np.pad(sk, 1, mode="constant")
    degree = np.zeros_like(sk, dtype=np.uint8)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            degree += padded[1 + dy : 1 + dy + h, 1 + dx : 1 + dx + w]
    degree *= sk
    ey, ex = np.where((sk > 0) & (degree == 1))
    border = []
    for x, y in zip(ex.tolist(), ey.tolist()):
        if x <= 3 or y <= 3 or x >= w - 4 or y >= h - 4:
            border.append((float(x), float(y)))
    # Cluster border endpoints within 6px.
    clusters = []
    for point in border:
        for cluster in clusters:
            if math.hypot(point[0] - cluster[0][0], point[1] - cluster[0][1]) < 6.0:
                cluster.append(point)
                break
        else:
            clusters.append([point])
    terminals = [
        (sum(p[0] for p in cluster) / len(cluster), sum(p[1] for p in cluster) / len(cluster))
        for cluster in clusters
    ]
    if len(terminals) < 3:
        return _result_entry(
            det["id"], "bjt", det["box"], "topology", "uncertain", 0.0, {},
            ["BJT terminal endpoints not found."],
        ), ["BJT terminal endpoints not found."]
    # Arrow centroid is nearest to the emitter terminal.  Remaining two:
    # base terminal is the one opposite the emitter through the symbol center
    # and typically closest to the symbol centre from the remaining pair? We
    # identify base as the terminal with largest perpendicular distance from
    # the emitter-arrow axis through the other two.
    centroid = np.array(arrow["centroid"], dtype=float)
    terminals_sorted = sorted(terminals, key=lambda p: math.hypot(p[0] - centroid[0], p[1] - centroid[1]))
    emitter = np.array(terminals_sorted[0])
    rest = [np.array(p) for p in terminals_sorted[1:3]]
    # Arrow direction should point along the emitter leg; choose base as the
    # remaining terminal whose vector from emitter is furthest from arrow_dir.
    arrow_vec = np.array(arrow["direction"])
    # base is the terminal such that the other is collector and emitter-base
    # axis aligns least with the arrow; use the terminal whose direction from
    # emitter is closest to -arrow? Emitter leg goes from bar to emitter; arrow
    # points toward (NPN) or away (PNP) from base.  The collector is usually
    # diagonal mirror of emitter relative to base axis; distinguish by checking
    # which candidate yields a symmetric V with the third point.
    best_role = None
    best_score = -1e9
    for base_idx in (0, 1):
        base = rest[base_idx]
        collector = rest[1 - base_idx]
        v_emit = emitter - base
        v_coll = collector - base
        le = np.linalg.norm(v_emit)
        lc = np.linalg.norm(v_coll)
        if le < 1e-6 or lc < 1e-6:
            continue
        # Emitter and collector should leave the base bar on the same side
        # and form similar angles with the bar axis (roughly symmetric).
        cos_angle = float(np.dot(v_emit / le, v_coll / lc))
        score = -abs(le - lc) / max(le, lc, 1e-6) - 0.4 * abs(cos_angle)
        if score > best_score:
            best_score = score
            best_role = (base, collector)
    if best_role is None:
        return _result_entry(
            det["id"], "bjt", det["box"], "topology", "uncertain", 0.0, {},
            ["BJT terminal roles are ambiguous."],
        ), ["BJT terminal roles are ambiguous."]
    base_pt, collector_pt = best_role
    v_out = emitter - base_pt
    v_out /= max(float(np.linalg.norm(v_out)), 1e-6)
    dot = float(np.dot(arrow_vec, v_out))
    if abs(dot) < 0.3:
        return _result_entry(
            det["id"], "bjt", det["box"], "topology", "uncertain", 0.35, {},
            ["BJT arrow orientation is ambiguous."],
        ), ["BJT arrow orientation is ambiguous."]
    polarity = "npn" if dot > 0 else "pnp"
    confidence = 0.68 * min(1.0, max(0.0, (abs(dot) - 0.2) / 0.6))
    pins = {
        "base": _map_point(base_pt, offset),
        "collector": _map_point(collector_pt, offset),
        "emitter": _map_point(emitter, offset),
    }
    return _result_entry(
        det["id"], "bjt", det["box"], "topology", "ok" if confidence >= 0.45 else "uncertain",
        confidence, _pin_entry(pins, confidence), [],
        extra={"polarity": polarity, "arrow_dot": round(dot, 3), "pose_quality": round(confidence, 4)},
    ), []


def _recognize_topology_one(roi, box, offset, det):
    cls = det["class"]
    if cls == "diode":
        return _recognize_diode_topology(roi, box, offset, det)
    if cls == "ground":
        return _recognize_ground_topology(roi, box, offset, det)
    if cls == "bjt":
        return _recognize_bjt_topology(roi, box, offset, det)
    if cls == "opamp":
        # Polygon/contour triangle with sign verification is delegated to the
        # contour helper below for a genuinely independent estimate.
        return _recognize_opamp_contour(roi, box, offset, det)
    if cls in ("voltage", "current"):
        return _recognize_source_contour(roi, box, offset, det)
    if cls == "mosfet":
        return _recognize_mosfet_topology(roi, box, offset, det)
    return _result_entry(
        det["id"], cls, det["box"], "topology", "unsupported", 0.0, {},
        [f"Topology strategy has no independent {cls} recognizer."],
    ), [f"Topology strategy has no independent {cls} recognizer."]


def _recognize_opamp_contour(roi, box, offset, det):
    return _result_entry(
        det["id"], "opamp", det["box"], "topology", "unsupported", 0.0, {},
        ["Independent contour op-amp decoder not implemented."],
    ), ["Independent contour op-amp decoder not implemented."]


def _recognize_source_contour(roi, box, offset, det):
    return _result_entry(
        det["id"], det["class"], det["box"], "topology", "unsupported", 0.0, {},
        [f"Independent contour {det['class']} decoder not implemented."],
    ), [f"Independent contour {det['class']} decoder not implemented."]


def _recognize_mosfet_topology(roi, box, offset, det):
    return _result_entry(
        det["id"], "mosfet", det["box"], "topology", "unsupported", 0.0, {},
        ["Independent topology MOSFET decoder not implemented."],
    ), ["Independent topology MOSFET decoder not implemented."]


# ---------------------------------------------------------------------------
# Public API


def recognize_pins(rgb, detections, *, strategy="hybrid"):
    """Recognize pin points, polarity and orientation for detected symbols.

    Args:
        rgb: HxWx3 uint8 RGB crop array (top-left pixels).
        detections: list of ``{id, class, box, score}`` with normalized
            top-left ``[x1, y1, x2, y2]`` boxes and SINA class names/values.
        strategy: ``"hybrid"`` (default), ``"template"`` or ``"topology"``.

    Returns:
        JSON-safe ``{"symbols": {id: result}, "warnings": [str]}``.  Every pin
        has a crop-pixel ``point`` and ``confidence``.  Only reliable pins of
        ``status == "ok"`` symbols should be turned into circuit graph pins.
    """
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown strategy {strategy!r}.")
    if not isinstance(rgb, np.ndarray) or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("rgb must be an HxWx3 RGB NumPy array.")
    if rgb.dtype != np.uint8:
        raise ValueError("rgb must have dtype uint8.")
    height, width = rgb.shape[:2]
    if height < 4 or width < 4:
        return {"symbols": {}, "warnings": ["Crop is too small for pin recognition."]}
    warnings = []
    symbols = {}
    if not isinstance(detections, (list, tuple)):
        return {"symbols": {}, "warnings": ["Detections must be a list."]}
    seen = set()
    for index, item in enumerate(detections):
        det, warning = _validate_detection(item, width, height, index)
        if warning:
            warnings.append(warning)
            continue
        ident = det["id"]
        if ident in seen:
            warnings.append(f"Skipped duplicate detection id {ident!r}.")
            continue
        seen.add(ident)
        cropped = _crop_symbol(rgb, det)
        if cropped is None:
            warnings.append(f"Skipped detection {ident}: empty crop.")
            continue
        roi, box_rel, offset = cropped
        cls = det["class"]
        try:
            if strategy == "topology":
                entry, notes = _recognize_topology_one(roi, box_rel, offset, det)
            elif strategy == "template":
                if cls == "bjt":
                    entry = _recognize_bjt_template_pose(
                        *_preprocess(roi), box_rel, det
                    )
                    notes = []
                    if entry is not None and offset != (0, 0):
                        # Pose helper works in ROI coordinates; shift pins.
                        for pin in entry["pins"].values():
                            pin["point"] = [
                                round(pin["point"][0] + offset[0], 2),
                                round(pin["point"][1] + offset[1], 2),
                            ]
                    elif entry is None:
                        entry = _result_entry(
                            ident, cls, det["box"], "template", "uncertain", 0.0, {},
                            ["BJT template fit failed."],
                        )
                elif cls == "mosfet":
                    ink, dist = _preprocess(roi)
                    entry = _recognize_mosfet_template_pose(ink, dist, box_rel, det)
                    notes = []
                    if entry is None:
                        entry = _result_entry(
                            ident, cls, det["box"], "template", "uncertain", 0.0, {},
                            ["MOSFET template fit failed."],
                        )
                    elif offset != (0, 0):
                        for pin in entry["pins"].values():
                            pin["point"] = [
                                round(pin["point"][0] + offset[0], 2),
                                round(pin["point"][1] + offset[1], 2),
                            ]
                else:
                    # Re-enter generic template path with ROI already cropped is
                    # neat enough via a tiny synthetic wrapper.
                    entry, notes = _recognize_simple_template(
                        cls, roi, box_rel, offset, det, strategy="template"
                    )
                    entry["strategy"] = "template"
            else:
                if cls == "bjt":
                    entry, notes = _recognize_bjt_hybrid(roi, box_rel, offset, det)
                elif cls == "mosfet":
                    entry, notes = _recognize_mosfet_hybrid(roi, box_rel, offset, det)
                else:
                    entry, notes = _recognize_simple_template(
                        cls, roi, box_rel, offset, det, strategy="hybrid"
                    )
        except Exception as exc:  # A bad crop must never crash the importer.
            entry = _result_entry(
                ident, cls, det["box"], strategy, "uncertain", 0.0, {},
                [f"Pin recognition failed: {type(exc).__name__}: {exc}"],
            )
            notes = []
        entry["id"] = ident
        entry["class"] = cls
        entry["box"] = [round(float(v), 6) for v in det["box"]]
        entry["strategy"] = strategy
        symbols[ident] = entry
        for note in notes or []:
            if note not in warnings:
                warnings.append(note)
    return {"symbols": symbols, "warnings": warnings}


def recognize_template(rgb, detections):
    return recognize_pins(rgb, detections, strategy="template")


def recognize_topology(rgb, detections):
    return recognize_pins(rgb, detections, strategy="topology")

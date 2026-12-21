"""Independent deterministic synthetic benchmark for ``trace_wires``.

Ground truth is generated from circuit geometry before rendering and is
independent of the tracer.  The same base circuits are evaluated under
different geometric transforms (scale, rotation, shear, perspective) and
raster corruptions (noise, blur, JPEG, low contrast, inversion, gradients,
faded/dashed wires), plus mixed dense sheets.

Usage (from the worktree root with the local environment loaded):

    python -m tools.raster_wire_bench --cases 600 --out tmp/raster_wire_bench
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import random
import time
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

from lab.circuit_graph import add_component, new_graph, resolve_pin_nets
from lab.raster_wires import trace_wires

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
SIDE_NORMALS = {
    "left": (-1.0, 0.0),
    "right": (1.0, 0.0),
    "top": (0.0, -1.0),
    "bottom": (0.0, 1.0),
}


class Motif:
    """Geometry of one small schematic drawn in base coordinates."""

    def __init__(self, width=600, height=400, line_width=3.0):
        self.width = float(width)
        self.height = float(height)
        self.line_width = float(line_width)
        self.components = []
        self.contacts = []
        self.wires = []
        self.junctions = []
        self.texts = []
        self.circles = []
        self.decor_lines = []

    def add_component(self, ident, cls, box, contacts, *, glyph="inset", glyph_lines=None):
        x1, y1, x2, y2 = [float(v) for v in box]
        self.components.append(
            {
                "id": ident,
                "class": cls,
                "box": [x1, y1, x2, y2],
                "glyph": glyph,
                "glyph_lines": glyph_lines,
            }
        )
        for index, spec in enumerate(contacts):
            side = spec.get("side", "right")
            pin = spec.get("pin", chr(97 + index))
            if "point" in spec:
                point = (float(spec["point"][0]), float(spec["point"][1]))
            else:
                pos = float(spec.get("pos", 0.5))
                if side == "left":
                    point = (x1, y1 + pos * (y2 - y1))
                elif side == "right":
                    point = (x2, y1 + pos * (y2 - y1))
                elif side == "top":
                    point = (x1 + pos * (x2 - x1), y1)
                else:
                    point = (x1 + pos * (x2 - x1), y2)
            outward = spec.get("outward")
            if outward is None:
                outward = SIDE_NORMALS[side]
            norm = math.hypot(outward[0], outward[1]) or 1.0
            self.contacts.append(
                {
                    "id": ident,
                    "class": cls,
                    "pin": pin,
                    "key": f"{ident}:{pin}",
                    "side": side,
                    "point": [float(point[0]), float(point[1])],
                    "outward": (float(outward[0]) / norm, float(outward[1]) / norm),
                    "net": str(spec.get("net", f"{ident}_{pin}")),
                }
            )

    def contact(self, ident, pin=None):
        for contact in self.contacts:
            if contact["id"] == ident and (pin is None or contact["pin"] == pin):
                return contact
        raise KeyError((ident, pin))

    def wire(self, points, *, fade=0.0, width=1.0):
        self.wires.append(
            {
                "points": [(float(x), float(y)) for x, y in points],
                "fade": float(fade),
                "width": float(width),
            }
        )

    def dot(self, x, y):
        self.junctions.append({"point": [float(x), float(y)], "kind": "dot"})

    def tee(self, x, y):
        self.junctions.append({"point": [float(x), float(y)], "kind": "tee"})

    def text(self, value, x, y, scale=0.5):
        self.texts.append((str(value), float(x), float(y), float(scale)))

    def circle(self, x, y, radius, width=2.0):
        self.circles.append((float(x), float(y), float(radius), float(width)))

    def decor(self, points):
        self.decor_lines.append([(float(x), float(y)) for x, y in points])


def _merge_motifs(parts, cols, gap, margin=28):
    """Place independent motifs on a grid with a small gap between panels."""
    rows = (len(parts) + cols - 1) // cols
    col_widths = [0.0] * cols
    row_heights = [0.0] * rows
    for index, part in enumerate(parts):
        c, r = index % cols, index // cols
        col_widths[c] = max(col_widths[c], part.width)
        row_heights[r] = max(row_heights[r], part.height)
    merged = Motif(
        sum(col_widths) + gap * (cols - 1) + 2 * margin,
        sum(row_heights) + gap * (rows - 1) + 2 * margin,
        max(part.line_width for part in parts),
    )
    x_offsets = [margin]
    for width in col_widths[:-1]:
        x_offsets.append(x_offsets[-1] + width + gap)
    y_offsets = [margin]
    for height in row_heights[:-1]:
        y_offsets.append(y_offsets[-1] + height + gap)
    for index, part in enumerate(parts):
        ox = x_offsets[index % cols]
        oy = y_offsets[index // cols]
        prefix = chr(65 + index)
        id_map = {comp["id"]: f"{prefix}_{comp['id']}" for comp in part.components}

        def shift_point(point):
            return [float(point[0] + ox), float(point[1] + oy)]

        for comp in part.components:
            box = comp["box"]
            glyph_lines = comp.get("glyph_lines")
            merged.components.append(
                {
                    "id": id_map[comp["id"]],
                    "class": comp["class"],
                    "box": [box[0] + ox, box[1] + oy, box[2] + ox, box[3] + oy],
                    "glyph": comp["glyph"],
                    "glyph_lines": (
                        [
                            [(p[0] + ox, p[1] + oy) for p in line]
                            for line in glyph_lines
                        ]
                        if glyph_lines
                        else None
                    ),
                }
            )
        for contact in part.contacts:
            merged.contacts.append(
                {
                    **contact,
                    "id": id_map[contact["id"]],
                    "key": f"{prefix}_{contact['key']}",
                    "net": f"{prefix}_{contact['net']}",
                    "point": shift_point(contact["point"]),
                }
            )
        for wire in part.wires:
            merged.wires.append(
                {
                    "points": [tuple(shift_point(p)) for p in wire["points"]],
                    "fade": wire["fade"],
                    "width": wire["width"],
                }
            )
        for junction in part.junctions:
            merged.junctions.append(
                {
                    "point": shift_point(junction["point"]),
                    "kind": junction["kind"],
                }
            )
        for value, x, y, scale in part.texts:
            merged.texts.append((value, x + ox, y + oy, scale))
        for cx, cy, radius, width in part.circles:
            merged.circles.append((cx + ox, cy + oy, radius, width))
        for line in part.decor_lines:
            merged.decor_lines.append([(x + ox, y + oy) for x, y in line])
    return merged


# ---------------------------------------------------------------------------
# Procedural base motifs (independent of the tracer implementation)


def _wire_between(motif, first, second, *, fade=0.0, width=1.0, waypoints=()):
    p1 = motif.contact(*first)["point"]
    p2 = motif.contact(*second)["point"]
    motif.wire([p1, *waypoints, p2], fade=fade, width=width)


def _crossing_motif(rng, *, dot=False, tee=False, angle=90.0, lw=3.0):
    motif = Motif(640, 420, line_width=lw)
    h_net = "all" if dot else "h"
    v_net = "all" if dot else "v"
    motif.add_component(
        "RA", rng.choice(["resistor", "capacitor"]), (40, 185, 110, 215),
        [{"pin": "p", "side": "right", "pos": 0.5, "net": h_net}],
    )
    motif.add_component(
        "RB", rng.choice(["resistor", "capacitor"]), (530, 185, 600, 215),
        [{"pin": "p", "side": "left", "pos": 0.5, "net": h_net}],
    )
    cx, cy = 300.0, 200.0
    if abs(angle - 90.0) < 1e-6:
        motif.add_component(
            "RC", "resistor", (285, 50, 315, 110),
            [{"pin": "p", "side": "bottom", "pos": 0.5, "net": v_net}],
        )
        end = (300.0, 200.0) if tee else (300.0, 310.0)
        if not tee:
            motif.add_component(
                "RD", "resistor", (285, 310, 315, 370),
                [{"pin": "p", "side": "top", "pos": 0.5, "net": v_net}],
            )
    else:
        theta = math.radians(angle)
        ux, uy = math.cos(theta), math.sin(theta)
        # Put the diagonal endpoints in small boxes whose contacts face the line.
        top_x = int(round(cx - ux * 140))
        top_y = int(round(cy - uy * 140))
        if uy < 0:
            box_c = (top_x - 16, top_y - 36, top_x + 16, top_y + 10)
            side_c, pos_c = "bottom", 0.72
        else:
            box_c = (top_x - 16, top_y - 10, top_x + 16, top_y + 36)
            side_c, pos_c = "top", 0.28
        motif.add_component(
            "RC", "resistor", box_c,
            [{"pin": "p", "side": side_c, "pos": pos_c, "net": v_net}],
        )
        end = (cx, cy) if tee else (cx + ux * 140, cy + uy * 140)
        if not tee:
            bot_x = int(round(end[0]))
            bot_y = int(round(end[1]))
            box_d = (bot_x - 16, bot_y - 36, bot_x + 16, bot_y + 10)
            motif.add_component(
                "RD", "resistor", box_d,
                [{"pin": "p", "side": "bottom", "pos": 0.5, "net": v_net}],
            )
            end = motif.contact("RD", "p")["point"]
    motif.wire([motif.contact("RA", "p")["point"], motif.contact("RB", "p")["point"]])
    motif.wire([motif.contact("RC", "p")["point"], end])
    if dot:
        motif.dot(cx, cy)
    elif tee:
        motif.tee(cx, cy)
    return motif


def _diagonal_crossing_motif(rng, *, dot=False, lw=3.0):
    motif = Motif(680, 440, line_width=lw)
    h_net = "all" if dot else "h"
    d_net = "all" if dot else "d"
    motif.add_component(
        "RA", "resistor", (40, 200, 115, 230),
        [{"pin": "p", "side": "right", "pos": 0.5, "net": h_net}],
    )
    motif.add_component(
        "RB", "resistor", (565, 200, 640, 230),
        [{"pin": "p", "side": "left", "pos": 0.5, "net": h_net}],
    )
    motif.add_component(
        "RC", "resistor", (60, 60, 130, 90),
        [{"pin": "p", "side": "bottom", "pos": 0.7, "net": d_net}],
    )
    motif.add_component(
        "RD", "resistor", (560, 350, 630, 380),
        [{"pin": "p", "side": "top", "pos": 0.35, "net": d_net}],
    )
    motif.wire([motif.contact("RA")["point"], motif.contact("RB")["point"]])
    motif.wire([motif.contact("RC")["point"], motif.contact("RD")["point"]])
    if dot:
        motif.dot(340.0, 215.0)
    return motif


def _tee_motif(rng, *, dot=False, lw=3.0):
    motif = Motif(640, 380, line_width=lw)
    motif.add_component(
        "RA", "resistor", (40, 170, 110, 200),
        [{"pin": "p", "side": "right", "pos": 0.5, "net": "all"}],
    )
    motif.add_component(
        "RB", "resistor", (530, 170, 600, 200),
        [{"pin": "p", "side": "left", "pos": 0.5, "net": "all"}],
    )
    motif.add_component(
        "RC", "resistor", (285, 45, 315, 110),
        [{"pin": "p", "side": "bottom", "pos": 0.5, "net": "all"}],
    )
    motif.wire([motif.contact("RA")["point"], motif.contact("RB")["point"]])
    motif.wire([motif.contact("RC")["point"], (300.0, 185.0)])
    if dot:
        motif.dot(300.0, 185.0)
    else:
        motif.tee(300.0, 185.0)
    return motif


def _multi_side_motif(rng, lw=3.0):
    motif = Motif(760, 520, line_width=lw)
    motif.add_component(
        "OP1", "opamp", (280, 200, 420, 340),
        [
            {"pin": "in1", "side": "left", "pos": 0.52, "net": "n1"},
            {"pin": "in2", "side": "left", "pos": 0.74, "net": "n2"},
            {"pin": "out", "side": "right", "pos": 0.5, "net": "n3"},
            {"pin": "ptop", "side": "top", "pos": 0.5, "net": "n4"},
            {"pin": "pbot", "side": "bottom", "pos": 0.5, "net": "n5"},
        ],
        glyph="opamp",
    )
    motif.add_component(
        "R1", "resistor", (80, 175, 160, 205),
        [{"pin": "p", "side": "right", "pos": 0.5, "net": "n1"}],
    )
    motif.add_component(
        "R2", "capacitor", (80, 295, 160, 325),
        [{"pin": "p", "side": "right", "pos": 0.5, "net": "n2"}],
    )
    motif.add_component(
        "R3", "resistor", (600, 255, 680, 285),
        [{"pin": "p", "side": "left", "pos": 0.5, "net": "n3"}],
    )
    motif.add_component(
        "R4", "resistor", (335, 60, 365, 130),
        [{"pin": "p", "side": "bottom", "pos": 0.5, "net": "n4"}],
    )
    motif.add_component(
        "G1", "ground", (335, 430, 365, 450),
        [{"pin": "p", "side": "top", "pos": 0.5, "net": "n5"}],
    )
    c_op = motif.contact("OP1")
    p1 = motif.contact("OP1", "in1")["point"]
    p2 = motif.contact("OP1", "in2")["point"]
    motif.wire([motif.contact("R1")["point"], (240, 190), (240, p1[1]), p1])
    motif.wire([motif.contact("R2")["point"], (250, 310), (250, p2[1]), p2])
    motif.wire([motif.contact("OP1", "out")["point"], motif.contact("R3")["point"]])
    motif.wire([motif.contact("OP1", "ptop")["point"], motif.contact("R4")["point"]])
    motif.wire([motif.contact("OP1", "pbot")["point"], motif.contact("G1")["point"]])
    del c_op
    return motif


def _rotated_passive_motif(rng, angle_deg=35.0, lw=3.0):
    motif = Motif(760, 560, line_width=lw)
    theta = math.radians(angle_deg)
    u = np.array([math.cos(theta), math.sin(theta)])
    p = np.array([-u[1], u[0]])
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

    hit_left = ray_box_exit(center, -u, rot_box)
    hit_right = ray_box_exit(center, u, rot_box)
    p_left, side_left = hit_left[2], hit_left[1]
    p_right, side_right = hit_right[2], hit_right[1]
    zig = []
    for i in range(9):
        t = -44.0 + 88.0 * i / 8.0
        amp = 0.0 if i in (0, 8) else (12.0 if i % 2 else -12.0)
        zig.append(tuple(center + u * t + p * amp))
    zig.append(tuple(center + u * half_len))
    zig.insert(0, tuple(center - u * half_len))
    motif.add_component(
        "ROT", "resistor", rot_box,
        [
            {"pin": "a", "point": p_left, "side": side_left, "outward": tuple(-u), "net": "netA"},
            {"pin": "b", "point": p_right, "side": side_right, "outward": tuple(u), "net": "netB"},
        ],
        glyph="lines",
        glyph_lines=[zig],
    )
    box_a_half = 32.0
    center_a = p_left - u * 98.0
    box_a = (
        center_a[0] - box_a_half,
        center_a[1] - box_a_half,
        center_a[0] + box_a_half,
        center_a[1] + box_a_half,
    )
    hit_a = ray_box_exit(center_a, u, box_a)
    q_a, side_a = hit_a[2], hit_a[1]
    motif.add_component(
        "RA", "resistor", box_a,
        [{"pin": "p", "point": q_a, "side": side_a, "outward": tuple(u), "net": "netA"}],
    )
    motif.wire([tuple(q_a), tuple(p_left)])
    center_b = p_right + u * 98.0
    box_b = (
        center_b[0] - box_a_half,
        center_b[1] - box_a_half,
        center_b[0] + box_a_half,
        center_b[1] + box_a_half,
    )
    hit_b = ray_box_exit(center_b, -u, box_b)
    q_b, side_b = hit_b[2], hit_b[1]
    motif.add_component(
        "RB", "resistor", box_b,
        [{"pin": "p", "point": q_b, "side": side_b, "outward": tuple(-u), "net": "netB"}],
    )
    motif.wire([tuple(p_right), tuple(q_b)])
    return motif


def _jumper_motif(rng, lw=3.0):
    motif = Motif(640, 360, line_width=lw)
    motif.add_component(
        "HL", "resistor", (40, 150, 100, 180),
        [{"pin": "p", "side": "right", "pos": 0.5, "net": "h"}],
    )
    motif.add_component(
        "HR", "resistor", (540, 150, 600, 180),
        [{"pin": "p", "side": "left", "pos": 0.5, "net": "h"}],
    )
    motif.add_component(
        "VT", "resistor", (285, 20, 315, 70),
        [{"pin": "p", "side": "bottom", "pos": 0.5, "net": "v"}],
    )
    motif.add_component(
        "VB", "resistor", (285, 280, 315, 330),
        [{"pin": "p", "side": "top", "pos": 0.5, "net": "v"}],
    )
    radius = rng.uniform(18.0, 28.0)
    arc = [
        (300 + radius * math.cos(a), 165 + radius * math.sin(a))
        for a in np.linspace(math.pi, 0, 25)
    ]
    p_l = motif.contact("HL")["point"]
    p_r = motif.contact("HR")["point"]
    motif.wire([p_l, (300 - radius, 165), *arc[1:], p_r])
    motif.wire([motif.contact("VT")["point"], motif.contact("VB")["point"]])
    return motif


def _parallel_motif(rng, *, gap=2.0, lw=3.0):
    motif = Motif(640, 300, line_width=lw)
    motif.add_component(
        "RA", "resistor", (40, 100, 110, 170),
        [
            {"pin": "a", "side": "right", "pos": 0.3, "net": "na"},
            {"pin": "b", "side": "right", "pos": 0.68, "net": "nb"},
        ],
    )
    motif.add_component(
        "RB", "resistor", (530, 100, 600, 170),
        [
            {"pin": "a", "side": "left", "pos": 0.3, "net": "na"},
            {"pin": "b", "side": "left", "pos": 0.68, "net": "nb"},
        ],
    )
    ca = motif.contact("RA", "a")["point"]
    cb = motif.contact("RA", "b")["point"]
    da = motif.contact("RB", "a")["point"]
    db = motif.contact("RB", "b")["point"]
    if gap <= 0:
        motif.wire([ca, da])
        motif.wire([cb, db])
    else:
        fade = rng.uniform(0.0, 0.35)
        motif.wire([ca, da], fade=fade)
        motif.wire([cb, db])
    return motif


def _hidden_wire_motif(rng, lw=3.0):
    motif = Motif(640, 300, line_width=lw)
    motif.add_component(
        "L1", "resistor", (40, 130, 120, 170),
        [{"pin": "p", "side": "right", "pos": 0.5, "net": "left"}],
    )
    motif.add_component(
        "M1", "capacitor", (260, 100, 380, 200),
        [
            {"pin": "l", "side": "left", "pos": 0.5, "net": "left"},
            {"pin": "r", "side": "right", "pos": 0.5, "net": "right"},
        ],
    )
    motif.add_component(
        "R1", "resistor", (520, 130, 600, 170),
        [{"pin": "p", "side": "left", "pos": 0.5, "net": "right"}],
    )
    motif.wire([motif.contact("L1")["point"], motif.contact("M1", "l")["point"]])
    motif.wire([motif.contact("M1", "r")["point"], motif.contact("R1")["point"]])
    return motif


def _faded_dashed_motif(rng, lw=3.0):
    motif = Motif(720, 320, line_width=lw)
    motif.add_component(
        "GA", "capacitor", (40, 100, 110, 130),
        [{"pin": "p", "side": "right", "pos": 0.5, "net": "faint"}],
    )
    motif.add_component(
        "GB", "capacitor", (610, 100, 680, 130),
        [{"pin": "p", "side": "left", "pos": 0.5, "net": "faint"}],
    )
    motif.add_component(
        "DA", "resistor", (40, 220, 110, 250),
        [{"pin": "p", "side": "right", "pos": 0.5, "net": "dash"}],
    )
    motif.add_component(
        "DB", "resistor", (610, 220, 680, 250),
        [{"pin": "p", "side": "left", "pos": 0.5, "net": "dash"}],
    )
    p1 = motif.contact("GA")["point"]
    p2 = motif.contact("GB")["point"]
    mode = rng.choice(["faded", "dashed", "both"])
    if mode in ("faded", "both"):
        # Fade the middle section; endpoints remain strong.
        x1 = p1[0] + (p2[0] - p1[0]) * 0.28
        x2 = p1[0] + (p2[0] - p1[0]) * 0.72
        color_fade = rng.uniform(0.72, 0.86)
        motif.wire([p1, (x1, p1[1])])
        motif.wire([(x1, p1[1]), (x2, p1[1])], fade=color_fade)
        motif.wire([(x2, p1[1]), p2])
    else:
        motif.wire([p1, p2])
    q1 = motif.contact("DA")["point"]
    q2 = motif.contact("DB")["point"]
    if mode in ("dashed", "both"):
        gap = rng.uniform(2.0, 4.0)
        cuts = [0.3, 0.55, 0.8]
        cur = q1[0]
        for frac in cuts:
            center = q1[0] + (q2[0] - q1[0]) * frac
            motif.wire([(cur, q1[1]), (center - gap / 2, q1[1])])
            cur = center + gap / 2
        motif.wire([(cur, q1[1]), q2])
    else:
        motif.wire([q1, q2])
    return motif


def _decor_motif(rng, lw=3.0):
    motif = Motif(760, 560, line_width=lw)
    motif.add_component(
        "OP1", "opamp", (280, 200, 420, 340),
        [
            {"pin": "in1", "side": "left", "pos": 0.4, "net": "n1"},
            {"pin": "in2", "side": "left", "pos": 0.7, "net": "n2"},
            {"pin": "out", "side": "right", "pos": 0.5, "net": "n4"},
            {"pin": "pbot", "side": "bottom", "pos": 0.5, "net": "n5"},
        ],
        glyph="opamp",
    )
    motif.add_component(
        "Q1", "bjt", (70, 80, 150, 210),
        [
            {"pin": "b", "side": "left", "pos": 0.6, "net": "n1"},
            {"pin": "c", "side": "top", "pos": 0.8, "net": "n3"},
            {"pin": "e", "side": "bottom", "pos": 0.8, "net": "n2"},
        ],
    )
    motif.add_component(
        "M1", "mosfet", (570, 80, 650, 210),
        [
            {"pin": "g", "side": "left", "pos": 0.5, "net": "n4"},
            {"pin": "d", "side": "top", "pos": 0.5, "net": "n3"},
            {"pin": "s", "side": "bottom", "pos": 0.5, "net": "n5"},
        ],
    )
    motif.wire([motif.contact("Q1", "b")["point"], (40, 158), (40, 256), motif.contact("OP1", "in1")["point"]])
    motif.wire([motif.contact("Q1", "e")["point"], (134, 380), (240, 380), (240, 298), motif.contact("OP1", "in2")["point"]])
    motif.wire([motif.contact("Q1", "c")["point"], (134, 40), (610, 40), motif.contact("M1", "d")["point"]])
    motif.wire([motif.contact("OP1", "out")["point"], (540, 270), (540, 145), motif.contact("M1", "g")["point"]])
    motif.wire([motif.contact("M1", "s")["point"], (610, 420), (350, 420), motif.contact("OP1", "pbot")["point"]])
    if rng.random() < 0.7:
        motif.circle(110, 145, 58, width=2.0)
    motif.circle(255, 232, 8, width=1.5)
    motif.circle(255, 322, 8, width=1.5)
    motif.text("Q1", 160, 145, 0.5)
    motif.text("Rin", 180, 140, 0.42)
    motif.text("10k", 188, 170, 0.35)
    motif.decor([(460, 330), (480, 325), (468, 340)])
    motif.decor([(600, 330), (615, 345)])
    motif.decor([(615, 330), (600, 345)])
    return motif


MOTIF_BUILDERS = {
    "crossing": lambda rng: _crossing_motif(rng, dot=False),
    "crossing_dot": lambda rng: _crossing_motif(rng, dot=True),
    "diagonal_crossing": lambda rng: _diagonal_crossing_motif(rng, dot=False),
    "diagonal_dot": lambda rng: _diagonal_crossing_motif(rng, dot=True),
    "tee": lambda rng: _tee_motif(rng, dot=False),
    "tee_dot": lambda rng: _tee_motif(rng, dot=True),
    "multi_side": _multi_side_motif,
    "rotated": lambda rng: _rotated_passive_motif(rng, rng.uniform(-65.0, 65.0)),
    "jumper": _jumper_motif,
    "parallel": lambda rng: _parallel_motif(rng),
    "hidden": _hidden_wire_motif,
    "faded": _faded_dashed_motif,
    "decor": _decor_motif,
}


# ---------------------------------------------------------------------------
# Geometry transform and rendering


def _matrix_transform(base_w, base_h, spec, rng):
    scale = float(spec.get("scale", 1.0))
    angle = math.radians(float(spec.get("angle_deg", 0.0)))
    shear = float(spec.get("shear", 0.0))
    perspective = float(spec.get("perspective", 0.0))
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    affine = np.array(
        [
            [scale * cos_a, scale * (cos_a * shear - sin_a)],
            [scale * sin_a, scale * (sin_a * shear + cos_a)],
        ],
        dtype=np.float64,
    )
    corners = np.array(
        [[0.0, 0.0], [base_w, 0.0], [base_w, base_h], [0.0, base_h]], dtype=np.float64
    )
    mapped = corners @ affine.T
    if perspective:
        # Add a small trapezoid perturbation to the four corners.
        span = max(base_w, base_h) * scale
        delta = perspective * span
        mapped = mapped + np.array(
            [
                [rng.uniform(-0.2, 0.2) * delta, rng.uniform(-0.2, 0.2) * delta],
                [rng.uniform(-0.5, 0.5) * delta, rng.uniform(0.2, 0.8) * delta],
                [rng.uniform(-0.3, 0.3) * delta, rng.uniform(-0.5, 0.5) * delta],
                [rng.uniform(0.2, 0.8) * delta, rng.uniform(-0.2, 0.2) * delta],
            ],
            dtype=np.float64,
        )
    src = np.float32(corners)
    dst_unshifted = np.float32(mapped)
    homography = cv2.getPerspectiveTransform(src, dst_unshifted)
    transformed = cv2.perspectiveTransform(
        corners.reshape(-1, 1, 2).astype(np.float32), homography
    ).reshape(-1, 2)
    min_xy = transformed.min(axis=0)
    max_xy = transformed.max(axis=0)
    pad = 24
    out_w = int(math.ceil(max_xy[0] - min_xy[0])) + 2 * pad
    out_h = int(math.ceil(max_xy[1] - min_xy[1])) + 2 * pad
    shift = np.array(
        [[1.0, 0.0, pad - min_xy[0]], [0.0, 1.0, pad - min_xy[1]], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    final_h = shift @ homography
    pixel_scale = scale
    descriptor = {
        "scale": round(scale, 3),
        "angle_deg": round(float(spec.get("angle_deg", 0.0)), 2),
        "shear": round(shear, 3),
        "perspective": round(perspective, 3),
        "output": [out_w, out_h],
    }
    return final_h, out_w, out_h, pixel_scale, descriptor


def _apply_h(homography, point):
    vec = homography @ np.array([float(point[0]), float(point[1]), 1.0])
    if abs(vec[2]) < 1e-12:
        return np.array([0.0, 0.0])
    return np.array([vec[0] / vec[2], vec[1] / vec[2]])


def _apply_h_many(homography, points):
    arr = np.asarray(points, dtype=np.float64)
    if len(arr) == 0:
        return arr
    hom = np.hstack((arr, np.ones((len(arr), 1), dtype=np.float64)))
    out = hom @ homography.T
    denom = np.where(np.abs(out[:, 2]) < 1e-12, 1.0, out[:, 2])
    return out[:, :2] / denom[:, None]


def _polyline_box_exit(points, box):
    """First exit of a polyline starting inside an axis-aligned box."""
    x1, y1, x2, y2 = [float(v) for v in box]
    eps = 1e-6
    for index in range(len(points) - 1):
        p = np.asarray(points[index], dtype=np.float64)
        q = np.asarray(points[index + 1], dtype=np.float64)
        d = q - p
        candidates = []
        if d[0] > eps:
            candidates.append(((x2 - p[0]) / d[0], "right"))
        elif d[0] < -eps:
            candidates.append(((x1 - p[0]) / d[0], "left"))
        if d[1] > eps:
            candidates.append(((y2 - p[1]) / d[1], "bottom"))
        elif d[1] < -eps:
            candidates.append(((y1 - p[1]) / d[1], "top"))
        candidates = [(t, side) for t, side in candidates if t >= -eps]
        if not candidates:
            continue
        t_exit, side = min(candidates, key=lambda item: item[0])
        if t_exit <= 1.0 + eps:
            hit = p + max(0.0, t_exit) * d
            hit[0] = min(max(hit[0], x1), x2)
            hit[1] = min(max(hit[1], y1), y2)
            if side in ("left", "right"):
                hit[0] = x1 if side == "left" else x2
            else:
                hit[1] = y1 if side == "top" else y2
            return [float(hit[0]), float(hit[1])], side
    # Fallback: nearest side of the transformed start point.
    start = np.asarray(points[0], dtype=np.float64)
    options = [
        (abs(start[0] - x1), "left", [x1, min(max(start[1], y1), y2)]),
        (abs(start[0] - x2), "right", [x2, min(max(start[1], y1), y2)]),
        (abs(start[1] - y1), "top", [min(max(start[0], x1), x2), y1]),
        (abs(start[1] - y2), "bottom", [min(max(start[0], x1), x2), y2]),
    ]
    _, side, hit = min(options, key=lambda item: item[0])
    return [float(hit[0]), float(hit[1])], side


def _glyph_lines_for(component):
    if component.get("glyph_lines"):
        return component["glyph_lines"]
    x1, y1, x2, y2 = component["box"]
    width, height = x2 - x1, y2 - y1
    margin = 0.16 * min(width, height)
    if component.get("glyph") == "outline":
        return [
            [(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)],
            [(x1, (y1 + y2) / 2), (x2, (y1 + y2) / 2)],
        ]
    ix1, iy1, ix2, iy2 = x1 + margin, y1 + margin, x2 - margin, y2 - margin
    glyph = component["class"]
    if glyph in ("resistor", "inductor"):
        if height >= width:
            cy = (ix1 + ix2) / 2.0
            n = 6
            zig = []
            for i in range(n + 1):
                yy = iy1 + (iy2 - iy1) * i / n
                xx = cy + (0.25 * (ix2 - ix1) if i % 2 else -0.25 * (ix2 - ix1)) if 0 < i < n else cy
                zig.append((xx, yy))
            return [zig]
        cy = (iy1 + iy2) / 2.0
        n = 6
        zig = []
        for i in range(n + 1):
            xx = ix1 + (ix2 - ix1) * i / n
            yy = cy + (0.25 * (iy2 - iy1) if i % 2 else -0.25 * (iy2 - iy1)) if 0 < i < n else cy
            zig.append((xx, yy))
        return [zig]
    if glyph == "capacitor":
        mid = (ix1 + ix2) / 2.0 if width >= height else (iy1 + iy2) / 2.0
        if width >= height:
            return [
                [(mid - 4, iy1), (mid - 4, iy2)],
                [(mid + 4, iy1), (mid + 4, iy2)],
            ]
        return [
            [(ix1, mid - 4), (ix2, mid - 4)],
            [(ix1, mid + 4), (ix2, mid + 4)],
        ]
    if glyph == "ground":
        cy = (iy1 + iy2) / 2.0
        return [
            [(ix1, cy), (ix2, cy)],
            [(ix1 + width * 0.15, cy + height * 0.12), (ix2 - width * 0.15, cy + height * 0.12)],
        ]
    if glyph in ("bjt", "mosfet"):
        bar_x = ix1 + (ix2 - ix1) * 0.35
        cy = (iy1 + iy2) / 2.0
        return [
            [(bar_x, iy1), (bar_x, iy2)],
            [(ix1, cy), (bar_x, cy)],
            [(bar_x, cy - height * 0.15), (ix2, iy1)],
            [(bar_x, cy + height * 0.15), (ix2, iy2)],
        ]
    if glyph == "opamp":
        mid_y = (iy1 + iy2) / 2.0
        return [
            [(ix1, iy1), (ix1, iy2), (ix2, mid_y), (ix1, iy1)],
            [(ix1, mid_y * 0.75 + iy1 * 0.25), (ix1 + 12, mid_y * 0.75 + iy1 * 0.25)],
        ]
    return [
        [(ix1, iy1), (ix2, iy1), (ix2, iy2), (ix1, iy2), (ix1, iy1)],
        [(ix1, (iy1 + iy2) / 2), (ix2, (iy1 + iy2) / 2)],
    ]


def render_case(
    motif,
    *,
    case_id,
    category,
    rng,
    transform_spec,
    raster_effects,
    paired_group=None,
    pair_transform=None,
):
    homography, out_w, out_h, pixel_scale, transform_desc = _matrix_transform(
        motif.width, motif.height, transform_spec, rng
    )
    paper = np.array(
        [rng.randint(246, 253), rng.randint(245, 253), rng.randint(243, 252)],
        dtype=np.float32,
    )
    ink = np.array(
        [rng.randint(10, 28), rng.randint(10, 28), rng.randint(10, 30)],
        dtype=np.float32,
    )
    image = np.tile(paper, (out_h, out_w, 1)).astype(np.uint8)
    lw_px = max(1, int(round(motif.line_width * pixel_scale)))

    def draw_line(points, color, thickness):
        pts = _apply_h_many(homography, points)
        if len(pts) < 2:
            return
        cv2.polylines(
            image,
            [np.round(pts).astype(np.int32)],
            False,
            tuple(int(max(0, min(255, v))) for v in color),
            max(1, int(thickness)),
            cv2.LINE_AA,
        )

    # Component glyphs inside their detector boxes.
    boxes_px = {}
    for component in motif.components:
        box = component["box"]
        corners = [(box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])]
        transformed = _apply_h_many(homography, corners)
        min_xy = transformed.min(axis=0)
        max_xy = transformed.max(axis=0)
        x1, y1 = float(min_xy[0]), float(min_xy[1])
        x2, y2 = float(max_xy[0]), float(max_xy[1])
        boxes_px[component["id"]] = (x1, y1, x2, y2)
        for glyph_line in _glyph_lines_for(component):
            draw_line(glyph_line, ink * 1.05, max(1, lw_px - 1))

    # Decorative circles and lines (drawn before wires).
    for cx, cy, radius, width in motif.circles:
        angles = np.linspace(0.0, 2.0 * math.pi, 40, endpoint=False)
        pts = [(cx + radius * math.cos(a), cy + radius * math.sin(a)) for a in angles]
        pts.append(pts[0])
        draw_line(pts, ink, max(1, int(round(width * pixel_scale))))
    for line in motif.decor_lines:
        draw_line(line, ink, max(1, lw_px - 1))

    # Wires with optional fade/width multipliers.
    for wire in motif.wires:
        fade = float(wire.get("fade", 0.0))
        color = paper * (1.0 - fade) + ink * fade if fade > 0 else ink
        thickness = max(1, int(round(motif.line_width * wire.get("width", 1.0) * pixel_scale)))
        draw_line(wire["points"], color, thickness)

    # Filled junction dots.
    dot_radius_base = max(4.2, 2.25 * motif.line_width)
    for junction in motif.junctions:
        if junction["kind"] != "dot":
            continue
        point = _apply_h(homography, junction["point"])
        cv2.circle(
            image,
            (int(round(point[0])), int(round(point[1]))),
            max(2, int(round(dot_radius_base * pixel_scale))),
            tuple(int(v) for v in ink),
            -1,
            cv2.LINE_AA,
        )

    # Text labels near leads/components.
    for value, x, y, font_scale in motif.texts:
        point = _apply_h(homography, (x, y))
        cv2.putText(
            image,
            value,
            (int(round(point[0])), int(round(point[1]))),
            cv2.FONT_HERSHEY_SIMPLEX,
            max(0.3, font_scale * pixel_scale),
            tuple(int(v) for v in ink),
            max(1, int(round(1.2 * pixel_scale))),
            cv2.LINE_AA,
        )

    # Detector boxes as normalized AABBs.
    detections = []
    for component in motif.components:
        x1, y1, x2, y2 = boxes_px[component["id"]]
        x1 = max(0.0, min(out_w - 1.0, x1))
        y1 = max(0.0, min(out_h - 1.0, y1))
        x2 = max(0.0, min(out_w - 1.0, x2))
        y2 = max(0.0, min(out_h - 1.0, y2))
        if x2 - x1 < 1.0 or y2 - y1 < 1.0:
            continue
        detections.append(
            {
                "id": component["id"],
                "class": component["class"],
                "box": [x1 / out_w, y1 / out_h, x2 / out_w, y2 / out_h],
                "score": round(rng.uniform(0.75, 0.98), 3),
            }
        )

    # Ground-truth contacts: exit of the connected wire from the AABB.
    gt_contacts = []
    for contact in motif.contacts:
        component_box = boxes_px.get(contact["id"])
        if component_box is None:
            continue
        start = np.asarray(contact["point"], dtype=np.float64)
        candidate_wires = []
        for wire in motif.wires:
            pts = wire["points"]
            if len(pts) < 2:
                continue
            if math.hypot(pts[0][0] - start[0], pts[0][1] - start[1]) < 1e-3:
                candidate_wires.append(pts)
            elif math.hypot(pts[-1][0] - start[0], pts[-1][1] - start[1]) < 1e-3:
                candidate_wires.append(pts[::-1])
        exit_info = None
        for wire_pts in candidate_wires:
            transformed = _apply_h_many(homography, wire_pts)
            exit_info = _polyline_box_exit(transformed, component_box)
            if exit_info is not None:
                break
        if exit_info is None:
            continue
        hit, side = exit_info
        side_margin = max(1.5, 0.75 * max(1, lw_px))
        side_distances = {
            "left": abs(hit[0] - component_box[0]),
            "right": abs(hit[0] - component_box[2]),
            "top": abs(hit[1] - component_box[1]),
            "bottom": abs(hit[1] - component_box[3]),
        }
        allowed_sides = [
            name for name, distance in side_distances.items() if distance <= side_margin
        ]
        if side not in allowed_sides:
            allowed_sides.append(side)
        gt_contacts.append(
            {
                "key": contact["key"],
                "id": contact["id"],
                "class": contact["class"],
                "pin": contact["pin"],
                "side": side,
                "allowed_sides": allowed_sides,
                "corner_ambiguous": len(allowed_sides) > 1,
                "point": [round(hit[0], 2), round(hit[1], 2)],
                "net": contact["net"],
                "box_short": round(
                    min(component_box[2] - component_box[0], component_box[3] - component_box[1]),
                    2,
                ),
            }
        )

    gt_junctions = []
    for junction in motif.junctions:
        point = _apply_h(homography, junction["point"])
        if 0 <= point[0] < out_w and 0 <= point[1] < out_h:
            gt_junctions.append(
                {
                    "point": [round(float(point[0]), 2), round(float(point[1]), 2)],
                    "kind": junction["kind"],
                    "verified": True,
                }
            )

    # Raster effects (contrast, gradient, inversion, blur, noise, JPEG).
    result = image.astype(np.float32)
    contrast = float(raster_effects.get("contrast", 1.0))
    if contrast != 1.0:
        result = 255.0 - (255.0 - result) * contrast
    gradient = float(raster_effects.get("gradient", 0.0))
    if gradient:
        horizontal = rng.random() < 0.5
        if horizontal:
            ramp = np.linspace(-gradient, gradient, out_w, dtype=np.float32)[None, :, None]
        else:
            ramp = np.linspace(-gradient, gradient, out_h, dtype=np.float32)[:, None, None]
        result = result + ramp
    result = np.clip(result, 0, 255).astype(np.uint8)
    if raster_effects.get("invert", False):
        result = (255 - result).astype(np.uint8)
    blur = float(raster_effects.get("blur", 0.0))
    if blur > 0:
        k = max(1, int(round(blur * 6)) | 1)
        result = cv2.GaussianBlur(result, (k, k), blur)
    noise = float(raster_effects.get("noise", 0.0))
    if noise > 0:
        noise_rng = np.random.default_rng(rng.getrandbits(63))
        result = np.clip(
            result.astype(np.float32)
            + noise_rng.normal(0.0, noise, result.shape).astype(np.float32),
            0,
            255,
        ).astype(np.uint8)
    jpeg = raster_effects.get("jpeg")
    if jpeg:
        ok, encoded = cv2.imencode(
            ".jpg",
            cv2.cvtColor(result, cv2.COLOR_RGB2BGR),
            [cv2.IMWRITE_JPEG_QUALITY, int(jpeg)],
        )
        if ok:
            result = cv2.cvtColor(cv2.imdecode(encoded, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)

    return {
        "id": case_id,
        "category": category,
        "rgb": result,
        "detections": detections,
        "contacts_gt": gt_contacts,
        "junctions_gt": gt_junctions,
        "line_width_px": lw_px,
        "transform": transform_desc,
        "raster_effects": dict(raster_effects),
        "paired_group": paired_group,
        "pair_transform": pair_transform,
    }


# ---------------------------------------------------------------------------
# Case generation


def _random_transform(rng, *, allow_perspective=True):
    scale = rng.choice([0.72, 0.82, 0.92, 1.0, 1.1, 1.25, 1.4])
    angle = rng.uniform(-4.5, 4.5) if rng.random() < 0.45 else 0.0
    shear = rng.uniform(-0.055, 0.055) if rng.random() < 0.35 else 0.0
    perspective = rng.uniform(0.015, 0.055) if allow_perspective and rng.random() < 0.22 else 0.0
    return {
        "scale": scale,
        "angle_deg": angle,
        "shear": shear,
        "perspective": perspective,
    }


def _random_effects(rng, category):
    effects = {}
    if category == "faded":
        effects["noise"] = rng.uniform(0.0, 9.0) if rng.random() < 0.55 else 0.0
        effects["blur"] = rng.uniform(0.0, 0.7) if rng.random() < 0.45 else 0.0
    else:
        if rng.random() < 0.55:
            effects["noise"] = rng.uniform(1.0, 12.0)
        if rng.random() < 0.35:
            effects["blur"] = rng.uniform(0.3, 1.0)
        if rng.random() < 0.25:
            effects["jpeg"] = rng.randint(25, 85)
        if rng.random() < 0.22:
            effects["contrast"] = rng.uniform(0.18, 0.45)
        if rng.random() < 0.12:
            effects["invert"] = True
        if rng.random() < 0.22:
            effects["gradient"] = rng.uniform(6.0, 22.0)
    effects.setdefault("noise", 0.0)
    effects.setdefault("blur", 0.0)
    effects.setdefault("contrast", 1.0)
    effects.setdefault("gradient", 0.0)
    effects.setdefault("invert", False)
    effects.setdefault("jpeg", None)
    return effects


PAIRED_TRANSFORMS = [
    ("identity", {"scale": 1.0}),
    ("scale_down", {"scale": 0.78}),
    ("scale_up", {"scale": 1.25}),
    ("rotate_pos", {"scale": 1.0, "angle_deg": 3.0}),
    ("rotate_neg", {"scale": 1.0, "angle_deg": -3.0}),
    ("shear", {"scale": 1.0, "shear": 0.045}),
    ("perspective", {"scale": 1.05, "angle_deg": 1.2, "perspective": 0.035}),
    ("skew_perspective", {"scale": 0.95, "angle_deg": -2.0, "shear": -0.03, "perspective": 0.03}),
    ("lowcontrast", {"scale": 1.0, "angle_deg": 0.8}),
    ("invert", {"scale": 1.0, "angle_deg": -0.8}),
    ("jpeg_noise", {"scale": 0.9, "angle_deg": 1.5, "shear": 0.02}),
    ("blur_noise", {"scale": 1.1, "angle_deg": -1.5, "perspective": 0.025}),
]


def _effects_for_paired(name):
    base = {"noise": 0.0, "blur": 0.0, "contrast": 1.0, "gradient": 0.0, "invert": False, "jpeg": None}
    if name == "lowcontrast":
        base.update({"contrast": 0.30, "gradient": 10.0})
    elif name == "invert":
        base.update({"invert": True, "noise": 5.0})
    elif name == "jpeg_noise":
        base.update({"jpeg": 35, "noise": 8.0})
    elif name == "blur_noise":
        base.update({"blur": 0.9, "noise": 10.0})
    elif name in ("perspective", "skew_perspective"):
        base.update({"noise": 3.0})
    return base


PAIRED_BASES = [
    ("crossing", lambda rng: _crossing_motif(rng, dot=False)),
    ("crossing_dot", lambda rng: _crossing_motif(rng, dot=True)),
    ("tee", lambda rng: _tee_motif(rng, dot=False)),
    ("multi_side", _multi_side_motif),
    ("rotated", lambda rng: _rotated_passive_motif(rng, 35.0)),
    ("jumper", _jumper_motif),
    ("parallel", lambda rng: _parallel_motif(rng)),
    ("faded", _faded_dashed_motif),
    ("decor", _decor_motif),
]


def generate_cases(total_cases=600, seed=471):
    """Yield deterministic benchmark cases."""
    total_cases = max(1, int(total_cases))
    paired = []
    for base_index, (base_name, builder) in enumerate(PAIRED_BASES):
        for transform_name, transform_spec in PAIRED_TRANSFORMS:
            paired.append(
                (
                    f"pair_{base_name}_{transform_name}",
                    "paired_transform",
                    builder,
                    transform_spec,
                    _effects_for_paired(transform_name),
                    f"paired_{base_name}",
                    f"{base_name}+{transform_name}",
                )
            )
    rng = random.Random(seed)
    if total_cases <= len(paired):
        selected = paired[:total_cases]
    else:
        selected = list(paired)
        categories = [
            ("crossing", 18),
            ("crossing_dot", 10),
            ("diagonal_crossing", 8),
            ("diagonal_dot", 7),
            ("tee", 8),
            ("tee_dot", 6),
            ("multi_side", 12),
            ("rotated", 10),
            ("jumper", 8),
            ("parallel", 6),
            ("hidden", 4),
            ("faded", 9),
            ("decor", 8),
        ]
        remaining = total_cases - len(selected)
        total_weight = sum(weight for _, weight in categories)
        allocations = []
        used = 0
        for cat, weight in categories:
            count = int(round(remaining * weight / total_weight))
            allocations.append((cat, count))
            used += count
        delta = remaining - used
        allocations[0] = (allocations[0][0], allocations[0][1] + delta)
        for cat, count in allocations:
            for index in range(max(0, count)):
                selected.append(
                    (
                        f"{cat}_{index:04d}",
                        cat if cat not in ("crossing_dot", "diagonal_dot", "tee_dot") else cat.replace("_dot", ""),
                        MOTIF_BUILDERS[cat],
                        None,
                        None,
                        None,
                        f"{cat}_dot" if cat.endswith("_dot") else cat,
                    )
                )
    rng.shuffle(selected)
    for number, (case_id, category, builder, fixed_transform, fixed_effects, pair_group, pair_name) in enumerate(selected):
        case_rng = random.Random(seed * 1000003 + number * 97 + 11)
        if pair_group:
            # Reuse identical motif parameters for all transforms of a base.
            base_rng = random.Random(seed * 7919 + 31 + sum(ord(c) for c in pair_group))
            if pair_group.endswith("rotated"):
                motif = _rotated_passive_motif(base_rng, 35.0)
            else:
                motif = builder(base_rng)
            transform_spec = dict(fixed_transform)
            effects = dict(fixed_effects)
            motif.line_width = 3.0
            if pair_name and "jpeg_noise" in pair_name:
                effects["jpeg"] = 35
        else:
            motif = builder(case_rng)
            # Randomize the base line width for scale adaptation coverage.
            motif.line_width = case_rng.choice([2.0, 2.5, 3.0, 3.5, 4.0, 4.5])
            transform_spec = _random_transform(case_rng)
            effects = _random_effects(case_rng, category)
            if category == "parallel":
                # Make close parallel wires a real stress with varying pitch.
                motif = _parallel_motif(case_rng, gap=case_rng.choice([0.0, 2.0, 4.0]))
            if category == "crossing":
                motif = _crossing_motif(
                    case_rng, dot=False, tee=False, angle=case_rng.choice([90.0, 60.0, 35.0, 20.0])
                )
            if category == "decor":
                motif.line_width = case_rng.choice([2.5, 3.0, 3.5])
        if pair_group:
            case_rng = random.Random(seed * 1000003 + number * 97 + 11)
        yield render_case(
            motif,
            case_id=case_id,
            category=category,
            rng=case_rng,
            transform_spec=transform_spec,
            raster_effects=effects,
            paired_group=pair_group,
            pair_transform=pair_name,
        )


# ---------------------------------------------------------------------------
# Evaluation


def _match_contacts(predicted, truth, tolerance):
    used = set()
    pairs = []
    missing = []
    side_wrong = 0
    for gt in truth:
        best = None
        for index, pred in enumerate(predicted):
            if index in used or pred.get("id") != gt["id"]:
                continue
            dist = math.hypot(
                pred["point"][0] - gt["point"][0], pred["point"][1] - gt["point"][1]
            )
            if dist > tolerance:
                continue
            allowed_sides = gt.get("allowed_sides") or [gt["side"]]
            side_ok = pred.get("side") in allowed_sides
            score = dist + (0.0 if side_ok else tolerance * 2.0)
            if best is None or score < best[0]:
                best = (score, index, side_ok)
        if best is None:
            missing.append(gt)
        else:
            used.add(best[1])
            if best[2]:
                pairs.append((gt, predicted[best[1]]))
            else:
                side_wrong += 1
                pairs.append((gt, predicted[best[1]], False))
    extras = [pred for index, pred in enumerate(predicted) if index not in used]
    return pairs, extras, missing, side_wrong


def _match_junctions(predicted, truth, tolerance):
    used = set()
    tp = fp = fn = 0
    missed_kinds = []
    for gt in truth:
        best = None
        for index, pred in enumerate(predicted):
            if index in used:
                continue
            dist = math.hypot(
                pred["point"][0] - gt["point"][0], pred["point"][1] - gt["point"][1]
            )
            if (
                dist <= tolerance
                and pred.get("kind") == gt["kind"]
                and bool(pred.get("verified"))
            ):
                if best is None or dist < best[0]:
                    best = (dist, index)
        if best is None:
            fn += 1
            missed_kinds.append(gt["kind"])
        else:
            used.add(best[1])
            tp += 1
    fp = len(predicted) - len(used)
    return tp, fp, fn, missed_kinds


def _resolver_nets(result, detections, width, height, unit):
    graph = new_graph(1, width / unit, height / unit, [0, 0, width / unit, height / unit])
    by_det = defaultdict(list)
    det_by_id = {det["id"]: det for det in detections}
    for index, contact in enumerate(result["contacts"]):
        by_det[contact["id"]].append((index, contact))
    pin_index = {}
    for det_id in sorted(by_det):
        items = sorted(
            by_det[det_id], key=lambda item: (item[1]["side"], item[1]["point"][0], item[1]["point"][1])
        )
        cls = det_by_id.get(det_id, {}).get("class", "resistor")
        kind = CLASS_TO_KIND.get(cls, "R")
        pins = [
            {
                "name": f"p{order}",
                "point": [contact["point"][0] / unit, contact["point"][1] / unit],
            }
            for order, (_, contact) in enumerate(items)
        ]
        component_id = det_id if det_id and det_id[0].isalpha() else "C" + str(det_id)
        component_id = "".join(
            ch if ch.isalnum() or ch == "_" else "_" for ch in component_id
        ) or "C"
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
        for segment in result.get("segments", [])
    ]
    junctions = [
        [junction["point"][0] / unit, junction["point"][1] / unit]
        for junction in result.get("junctions", [])
        if junction.get("verified")
    ]
    _, raw_net, conflicts = resolve_pin_nets(graph, segments, junctions, tol=0.45)
    contact_nets = {
        contact_index: raw_net[pin] for contact_index, pin in pin_index.items()
    }
    return contact_nets, conflicts


def _contact_segment_confidence(contact, result, tolerance=8.0):
    best = 0.0
    point = contact["point"]
    confidences = result.get("segment_confidence") or []
    for index, segment in enumerate(result.get("segments", [])):
        a, b = segment
        distance = 1e9
        for candidate in ((a, b), (b, a)):
            px, py = point
            ax, ay = candidate[0]
            bx, by = candidate[1]
            dx, dy = bx - ax, by - ay
            length2 = dx * dx + dy * dy
            t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
            distance = min(distance, math.hypot(px - (ax + t * dx), py - (ay + t * dy)))
        if distance <= tolerance and index < len(confidences):
            best = max(best, float(confidences[index]))
    return best


def evaluate_case(case, result):
    height, width = case["rgb"].shape[:2]
    tolerance = max(4.0, 0.011 * max(width, height) + 0.35 * case["line_width_px"])
    pairs, extras, missing, side_wrong = _match_contacts(
        result.get("contacts", []), case["contacts_gt"], tolerance
    )
    tp = sum(1 for item in pairs if len(item) == 2)
    fp = len(extras) + side_wrong
    fn = len(missing) + side_wrong
    j_tol = max(5.0, 1.3 * tolerance)
    j_tp, j_fp, j_fn, missed_kinds = _match_junctions(
        result.get("junctions", []), case["junctions_gt"], j_tol
    )
    contact_nets, conflicts = _resolver_nets(
        result, case["detections"], width, height, unit=max(2.0, float(case["line_width_px"]))
    )
    predicted_contact_index = {}
    for gt, pred, *rest in pairs:
        for index, candidate in enumerate(result.get("contacts", [])):
            if candidate is pred:
                predicted_contact_index[gt["key"]] = index
                break
    matched_pred = {
        gt["key"]: result["contacts"][idx]
        for gt, pred, *rest in pairs
        for idx in [predicted_contact_index.get(gt["key"])]
        if idx is not None
    }
    gt_by_key = {item["key"]: item for item in case["contacts_gt"]}
    contact_state = {}
    for gt in case["contacts_gt"]:
        pred = matched_pred.get(gt["key"])
        if pred is None:
            contact_state[gt["key"]] = ("missed", gt["key"], gt["net"], None)
        else:
            idx = predicted_contact_index.get(gt["key"])
            contact_state[gt["key"]] = (
                "matched",
                gt["key"],
                gt["net"],
                contact_nets.get(idx),
            )
    false_merge_pairs = 0
    false_split_pairs = 0
    correct_pairs = 0
    total_pairs = 0
    wrong_confident_merge_pairs = 0
    keys = [item["key"] for item in case["contacts_gt"]]
    junction_conf = [
        0.0
        if not j.get("verified")
        else float(j.get("confidence", 0.0))
        for j in result.get("junctions", [])
    ]
    for first_index in range(len(keys)):
        for second_index in range(first_index + 1, len(keys)):
            key_a, key_b = keys[first_index], keys[second_index]
            net_a = gt_by_key[key_a]["net"]
            net_b = gt_by_key[key_b]["net"]
            state_a = contact_state[key_a]
            state_b = contact_state[key_b]
            same_predicted = (
                state_a[0] == "matched"
                and state_b[0] == "matched"
                and state_a[3] is not None
                and state_a[3] == state_b[3]
            )
            same_truth = net_a == net_b
            total_pairs += 1
            if same_predicted == same_truth:
                correct_pairs += 1
            if same_predicted and not same_truth:
                false_merge_pairs += 1
                pred_a, pred_b = matched_pred[key_a], matched_pred[key_b]
                confident = (
                    float(pred_a.get("confidence", 0.0)) >= 0.7
                    and float(pred_b.get("confidence", 0.0)) >= 0.7
                    and _contact_segment_confidence(pred_a, result) >= 0.65
                    and _contact_segment_confidence(pred_b, result) >= 0.65
                )
                if confident and any(value >= 0.7 for value in junction_conf):
                    wrong_confident_merge_pairs += 1
            if same_truth and not same_predicted:
                false_split_pairs += 1
    conflicts_count = len(conflicts)
    exact_topology = (
        tp == len(case["contacts_gt"])
        and fp == 0
        and fn == 0
        and false_merge_pairs == 0
        and false_split_pairs == 0
        and j_tp == len(case["junctions_gt"])
        and j_fp == 0
        and j_fn == 0
        and conflicts_count == 0
    )
    abstained = (
        not result.get("contacts")
        and not result.get("segments")
    ) or any(
        marker in warning.lower()
        for warning in result.get("warnings", [])
        for marker in ("skipped", "no dark ink", "too much dark ink", "no wire segments")
    )
    failures = []
    if abstained:
        failures.append("abstention")
    if tp < len(case["contacts_gt"]):
        failures.append("contact_miss")
    if fp > 0:
        failures.append("contact_false_or_side")
    if side_wrong:
        failures.append("contact_side_wrong")
    if j_tp < len(case["junctions_gt"]):
        failures.append("junction_miss_" + ("dot" if "dot" in missed_kinds else "tee"))
    if j_fp > 0:
        failures.append("junction_false")
    if false_merge_pairs:
        failures.append("false_merge")
    if false_split_pairs:
        failures.append("false_split")
    if wrong_confident_merge_pairs:
        failures.append("wrong_confident_connection")
    if conflicts_count:
        failures.append("resolver_conflict")
    return {
        "contact_tp": tp,
        "contact_fp": fp,
        "contact_fn": fn,
        "contact_side_wrong": side_wrong,
        "junction_tp": j_tp,
        "junction_fp": j_fp,
        "junction_fn": j_fn,
        "false_merge_pairs": false_merge_pairs,
        "false_split_pairs": false_split_pairs,
        "wrong_confident_merge_pairs": wrong_confident_merge_pairs,
        "connectivity_correct_pairs": correct_pairs,
        "connectivity_total_pairs": total_pairs,
        "exact_topology": bool(exact_topology),
        "abstained": bool(abstained),
        "conflicts": conflicts_count,
        "failures": failures,
        "contact_tolerance": round(tolerance, 2),
        "matched_predictions": result.get("contacts", []),
    }


def _aggregate(rows):
    contact_tp = sum(row["metrics"]["contact_tp"] for row in rows)
    contact_fp = sum(row["metrics"]["contact_fp"] for row in rows)
    contact_fn = sum(row["metrics"]["contact_fn"] for row in rows)
    j_tp = sum(row["metrics"]["junction_tp"] for row in rows)
    j_fp = sum(row["metrics"]["junction_fp"] for row in rows)
    j_fn = sum(row["metrics"]["junction_fn"] for row in rows)
    correct_pairs = sum(row["metrics"]["connectivity_correct_pairs"] for row in rows)
    total_pairs = sum(row["metrics"]["connectivity_total_pairs"] for row in rows)
    total_cases = len(rows)
    runtimes = sorted(row["runtime_s"] for row in rows)
    if runtimes:
        median = runtimes[len(runtimes) // 2]
        p95 = runtimes[min(len(runtimes) - 1, int(round(0.95 * (len(runtimes) - 1))))]
    else:
        median = p95 = 0.0
    category_failures = Counter()
    for row in rows:
        for failure in row["metrics"]["failures"]:
            category_failures[failure] += 1
    return {
        "cases": total_cases,
        "contact_precision": round(contact_tp / (contact_tp + contact_fp), 4)
        if contact_tp + contact_fp
        else 1.0,
        "contact_recall": round(contact_tp / (contact_tp + contact_fn), 4)
        if contact_tp + contact_fn
        else 1.0,
        "contact_tp": contact_tp,
        "contact_fp": contact_fp,
        "contact_fn": contact_fn,
        "junction_precision": round(j_tp / (j_tp + j_fp), 4) if j_tp + j_fp else 1.0,
        "junction_recall": round(j_tp / (j_tp + j_fn), 4) if j_tp + j_fn else 1.0,
        "junction_tp": j_tp,
        "junction_fp": j_fp,
        "junction_fn": j_fn,
        "net_connectivity_accuracy": round(correct_pairs / total_pairs, 4)
        if total_pairs
        else 1.0,
        "connectivity_pairs_total": total_pairs,
        "exact_topology_accuracy": round(
            sum(1 for row in rows if row["metrics"]["exact_topology"]) / total_cases, 4
        )
        if total_cases
        else 1.0,
        "false_merge_pairs": sum(row["metrics"]["false_merge_pairs"] for row in rows),
        "false_split_pairs": sum(row["metrics"]["false_split_pairs"] for row in rows),
        "cases_with_false_merge": sum(
            1 for row in rows if row["metrics"]["false_merge_pairs"] > 0
        ),
        "cases_with_false_split": sum(
            1 for row in rows if row["metrics"]["false_split_pairs"] > 0
        ),
        "wrong_confident_connection_pairs": sum(
            row["metrics"]["wrong_confident_merge_pairs"] for row in rows
        ),
        "cases_with_wrong_confident_connection": sum(
            1 for row in rows if row["metrics"]["wrong_confident_merge_pairs"] > 0
        ),
        "abstentions": sum(1 for row in rows if row["metrics"]["abstained"]),
        "resolver_conflicts": sum(row["metrics"]["conflicts"] for row in rows),
        "runtime_total_s": round(sum(runtimes), 3),
        "runtime_mean_s": round(sum(runtimes) / total_cases, 4) if total_cases else 0.0,
        "runtime_median_s": round(median, 4),
        "runtime_p95_s": round(p95, 4),
        "runtime_max_s": round(runtimes[-1], 4) if runtimes else 0.0,
        "failure_counts": dict(category_failures.most_common()),
    }


def _save_failure_overlay(case, result, path):
    image = cv2.cvtColor(case["rgb"], cv2.COLOR_RGB2BGR).copy()
    for segment in result.get("segments", []):
        a, b = segment
        cv2.line(
            image,
            (int(round(a[0])), int(round(a[1]))),
            (int(round(b[0])), int(round(b[1]))),
            (0, 180, 0),
            1,
            cv2.LINE_AA,
        )
    for contact in case["contacts_gt"]:
        cv2.circle(
            image,
            (int(round(contact["point"][0])), int(round(contact["point"][1]))),
            5,
            (0, 160, 255),
            1,
        )
    for contact in result.get("contacts", []):
        cv2.circle(
            image,
            (int(round(contact["point"][0])), int(round(contact["point"][1]))),
            4,
            (255, 0, 0),
            1,
        )
    for junction in case["junctions_gt"]:
        cv2.drawMarker(
            image,
            (int(round(junction["point"][0])), int(round(junction["point"][1]))),
            (0, 0, 255),
            cv2.MARKER_CROSS,
            10,
            1,
        )
    for junction in result.get("junctions", []):
        cv2.circle(
            image,
            (int(round(junction["point"][0])), int(round(junction["point"][1]))),
            6,
            (255, 0, 255),
            1,
        )
    cv2.imwrite(str(path), image)


def run_benchmark(total_cases=600, seed=471, output_dir="tmp/raster_wire_bench", save_failures=16):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    failures_dir = output_dir / "failures"
    if failures_dir.exists():
        for old in failures_dir.glob("*.png"):
            old.unlink()
    failures_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    saved_failures = 0
    max_image_bytes = 0
    max_rgb_shape = None
    try:
        import tracemalloc

        tracemalloc.start()
        have_tracemalloc = True
    except Exception:
        have_tracemalloc = False
    start_wall = time.perf_counter()
    for case in generate_cases(total_cases, seed):
        rgb = case["rgb"]
        max_image_bytes = max(max_image_bytes, int(rgb.nbytes))
        max_rgb_shape = list(rgb.shape)
        start = time.perf_counter()
        error = None
        result = None
        try:
            result = trace_wires(rgb, case["detections"])
        except Exception as exc:  # benchmark records crashes explicitly
            error = f"{type(exc).__name__}: {exc}"
        elapsed = time.perf_counter() - start
        if error is not None:
            metrics = {
                "contact_tp": 0,
                "contact_fp": 0,
                "contact_fn": len(case["contacts_gt"]),
                "contact_side_wrong": 0,
                "junction_tp": 0,
                "junction_fp": 0,
                "junction_fn": len(case["junctions_gt"]),
                "false_merge_pairs": 0,
                "false_split_pairs": 0,
                "wrong_confident_merge_pairs": 0,
                "connectivity_correct_pairs": 0,
                "connectivity_total_pairs": len(case["contacts_gt"]) * (len(case["contacts_gt"]) - 1) // 2,
                "exact_topology": False,
                "abstained": True,
                "conflicts": 0,
                "failures": ["crash"],
                "crash": error,
            }
            result = {"segments": [], "junctions": [], "contacts": [], "warnings": [error]}
        else:
            metrics = evaluate_case(case, result)
            metrics.pop("matched_predictions", None)
        row = {
            "id": case["id"],
            "category": case["category"],
            "transform": case["transform"],
            "raster_effects": case["raster_effects"],
            "paired_group": case["paired_group"],
            "pair_transform": case["pair_transform"],
            "runtime_s": round(elapsed, 4),
            "output_contacts": len(result.get("contacts", [])),
            "output_segments": len(result.get("segments", [])),
            "output_junctions": len(result.get("junctions", [])),
            "review_items": len(result.get("review_items", [])),
            "metrics": metrics,
        }
        rows.append(row)
        if metrics["failures"] and saved_failures < save_failures:
            try:
                _save_failure_overlay(
                    case, result, failures_dir / f"{case['id']}.png"
                )
                saved_failures += 1
            except Exception:
                pass
        del case
        del result
        if len(rows) % 50 == 0:
            gc.collect()
    overall = _aggregate(rows)
    by_category = {}
    for category in sorted({row["category"] for row in rows}):
        by_category[category] = _aggregate([row for row in rows if row["category"] == category])
    paired_rows = [row for row in rows if row["paired_group"]]
    paired_summary = _aggregate(paired_rows) if paired_rows else {}
    paired_by_transform = {}
    for transform_name in sorted({row["pair_transform"] for row in paired_rows}):
        subset = [
            row for row in paired_rows if row["pair_transform"] == transform_name
        ]
        paired_by_transform[transform_name] = _aggregate(subset)
    paired_by_base = {}
    for group in sorted({row["paired_group"] for row in paired_rows}):
        paired_by_base[group] = _aggregate(
            [row for row in paired_rows if row["paired_group"] == group]
        )
    failure_examples = defaultdict(list)
    for row in rows:
        for failure in row["metrics"]["failures"]:
            if len(failure_examples[failure]) < 8:
                failure_examples[failure].append(
                    {
                        "id": row["id"],
                        "category": row["category"],
                        "transform": row["transform"],
                        "raster_effects": row["raster_effects"],
                        "metrics": {
                            key: row["metrics"][key]
                            for key in (
                                "contact_tp",
                                "contact_fp",
                                "contact_fn",
                                "junction_tp",
                                "junction_fp",
                                "junction_fn",
                                "false_merge_pairs",
                                "false_split_pairs",
                                "wrong_confident_merge_pairs",
                            )
                        },
                    }
                )
    current_mem = peak_mem = 0
    if have_tracemalloc:
        current_mem, peak_mem = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    wall = time.perf_counter() - start_wall
    report = {
        "seed": seed,
        "requested_cases": total_cases,
        "executed_cases": len(rows),
        "overall": overall,
        "by_category": by_category,
        "paired_transform_suite": paired_summary,
        "paired_by_transform": paired_by_transform,
        "paired_by_base": paired_by_base,
        "failure_examples": dict(failure_examples),
        "memory": {
            "max_image_bytes": max_image_bytes,
            "max_image_shape": max_rgb_shape,
            "python_tracemalloc_peak_mb": round(peak_mem / (1024 * 1024), 2),
            "python_tracemalloc_current_mb": round(current_mem / (1024 * 1024), 2),
            "wall_time_s": round(wall, 2),
        },
        "rows": rows,
    }
    (output_dir / "results.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return report


def _print_summary(report):
    overall = report["overall"]
    print(
        "cases={cases} contact P={contact_precision:.4f} R={contact_recall:.4f} "
        "junction P={junction_precision:.4f} R={junction_recall:.4f} "
        "connectivity={net_connectivity_accuracy:.4f} exact_topology={exact_topology_accuracy:.4f}".format(
            **overall
        )
    )
    print(
        "false_merges={false_merge_pairs} cases_merge={cases_with_false_merge} "
        "false_splits={false_split_pairs} cases_split={cases_with_false_split} "
        "wrong_confident={wrong_confident_connection_pairs} abstentions={abstentions} "
        "runtime_mean={runtime_mean_s:.4f}s p95={runtime_p95_s:.4f}s max={runtime_max_s:.4f}s".format(
            **overall
        )
    )
    print("failures:", overall["failure_counts"])
    print(
        "memory: max_image_bytes={max_image_bytes} tracemalloc_peak_mb={python_tracemalloc_peak_mb} wall={wall_time_s}s".format(
            **report["memory"]
        )
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=600)
    parser.add_argument("--seed", type=int, default=471)
    parser.add_argument("--out", type=Path, default=Path("tmp/raster_wire_bench"))
    parser.add_argument("--save-failures", type=int, default=16)
    args = parser.parse_args(argv)
    report = run_benchmark(
        total_cases=args.cases,
        seed=args.seed,
        output_dir=args.out,
        save_failures=args.save_failures,
    )
    _print_summary(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

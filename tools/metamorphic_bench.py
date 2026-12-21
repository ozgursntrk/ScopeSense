"""Deterministic metamorphic stress benchmark for vector symbol recognition.

This tool is separate from the Phase 1 benchmark (``tools.night_bench``).  It
generates electrically equivalent visual variants of independent synthetic
circuits (reversed paths, shuffled drawing order, moved/scaled/mirrored/rotated
geometry, colour/line-width changes, equivalent node/designator names, split
wires and split symbol strokes), verifies that every transformed reference graph
remains equivalent to its base graph, then evaluates the offline importer.

It also runs a small set of negative shape probes to measure false-positive
component extraction.  Outputs go under ``tmp/night_bench_phase2`` by default.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import random
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "tmp/night_bench_phase2"
BASE_SEED = 20261222
PAGE_WIDTH = 760
PAGE_HEIGHT = 600
CONFIDENT_THRESHOLD = 0.70

PALETTES = [
    (0.0, 0.0, 0.0),
    (0.04, 0.18, 0.62),
    (0.55, 0.08, 0.08),
    (0.05, 0.38, 0.18),
]
LINE_WIDTHS = [1.0, 1.1, 2.0, 0.7, 1.6, 1.4]
GROUND_STYLES = ["bars", "triangle", "fork"]
TEMPLATE_NAMES = ["rc_zigzag", "rc_box", "diode_rectifier", "opamp_inverting", "bjt_ce"]

RECIPES = [
    {"name": "baseline"},
    {"name": "reverse_paths", "reverse": True},
    {"name": "reverse_shuffle", "reverse": True, "shuffle": True},
    {"name": "shuffle_order", "shuffle": True},
    {"name": "position_top_left", "placement": "top_left"},
    {"name": "position_bottom_right", "placement": "bottom_right"},
    {"name": "position_top_right", "placement": "top_right"},
    {"name": "position_bottom_left", "placement": "bottom_left"},
    {"name": "scale_065", "scale": 0.65},
    {"name": "scale_085", "scale": 0.85},
    {"name": "scale_125", "scale": 1.25},
    {"name": "scale_145", "scale": 1.45},
    {"name": "mirror_x", "mirror_x": True},
    {"name": "mirror_y", "mirror_y": True},
    {"name": "mirror_xy", "mirror_x": True, "mirror_y": True},
    {"name": "rotate_90", "rotation": 90},
    {"name": "rotate_180", "rotation": 180},
    {"name": "rotate_270", "rotation": 270},
    {"name": "split_wires_2", "split_wires": 2},
    {"name": "split_wires_3", "split_wires": 3},
    {"name": "split_wires_4", "split_wires": 4},
    {"name": "split_symbols", "split_symbols": True},
    {"name": "split_both", "split_wires": 2, "split_symbols": True},
    {"name": "colors_blue", "color": 1, "width": 1.1},
    {"name": "colors_red_thick", "color": 2, "width": 2.0},
    {"name": "colors_green_thin", "color": 3, "width": 0.7},
    {"name": "rename_nodes", "rename_nodes": True},
    {
        "name": "mirror_reverse_split",
        "mirror_x": True,
        "reverse": True,
        "split_wires": 2,
        "split_symbols": True,
    },
    {
        "name": "rotate90_scale_mirror",
        "rotation": 90,
        "scale": 0.85,
        "mirror_y": True,
        "placement": "top_left",
    },
    {
        "name": "reverse_mirror_color",
        "reverse": True,
        "mirror_x": True,
        "color": 2,
        "width": 1.6,
    },
    {
        "name": "split_symbols_scale",
        "split_symbols": True,
        "scale": 1.25,
        "reverse": True,
    },
    {
        "name": "rename_mirror_color",
        "rename_nodes": True,
        "mirror_y": True,
        "color": 1,
        "width": 1.4,
    },
    {
        "name": "triangle_ground_mix",
        "ground_style": "triangle",
        "shuffle": True,
        "split_wires": 2,
    },
]


def _seed_for(base_seed: int, name: str) -> int:
    digest = hashlib.sha256(f"{base_seed}:{name}".encode()).digest()
    return int.from_bytes(digest[:4], "big")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# Editable primitive scene


class Scene:
    def __init__(self, ground_style="bars"):
        self.primitives = []
        self.components = []
        self.ground_style = ground_style
        self._wire_count = 0
        self._ground_count = 0

    def add_line(self, a, b, kind, group, role="symbol", **extra):
        primitive = {
            "type": "line",
            "points": [(float(a[0]), float(a[1])), (float(b[0]), float(b[1]))],
            "kind": kind,
            "group": group,
            "role": role,
        }
        primitive.update(extra)
        self.primitives.append(primitive)

    def add_polyline(self, points, *, closed, kind, group, role="symbol", filled=False, **extra):
        primitive = {
            "type": "polyline",
            "points": [(float(x), float(y)) for x, y in points],
            "closed": bool(closed),
            "kind": kind,
            "group": group,
            "role": role,
            "filled": bool(filled),
        }
        primitive.update(extra)
        self.primitives.append(primitive)

    def add_circle(self, center, radius, *, kind, group, role="symbol", white_fill=False):
        primitive = {
            "type": "fill_circle_white" if white_fill else "circle",
            "center": (float(center[0]), float(center[1])),
            "radius": float(radius),
            "kind": kind,
            "group": group,
            "role": role,
        }
        self.primitives.append(primitive)

    def text(self, text, x, y, *, group, component=None, role="label", size=9.0):
        self.primitives.append(
            {
                "type": "text",
                "text": str(text),
                "x": float(x),
                "y": float(y),
                "size": float(size),
                "font": "Helvetica",
                "group": group,
                "component": component,
                "role": role,
            }
        )

    def wire(self, points, *, group=None):
        if group is None:
            self._wire_count += 1
            group = f"wire:{self._wire_count}"
        for a, b in zip(points, points[1:]):
            self.add_line(a, b, "wire", group, role="wire")

    def port(self, endpoint, label="Vout"):
        self.text(label, endpoint[0] - 14, endpoint[1] + 4, group="port", role="port")

    def ground(self, x, y):
        self._ground_count += 1
        group = f"ground:{self._ground_count}"
        style = self.ground_style
        if style == "bars":
            self.add_line((x - 10, y), (x + 10, y), "ground_bar", group)
            self.add_line((x - 6, y - 2), (x + 6, y - 2), "ground_bar", group)
            self.add_line((x - 3, y - 4), (x + 3, y - 4), "ground_bar", group)
        elif style == "triangle":
            self.add_polyline(
                [(x - 8, y), (x + 8, y), (x, y - 12)],
                closed=True,
                kind="ground_triangle",
                group=group,
            )
        elif style == "fork":
            self.add_line((x - 10, y), (x + 10, y), "ground_bar", group)
            for offset in (-5, 0, 5):
                self.add_line(
                    (x + offset, y), (x + offset, y - 5), "ground_tooth", group
                )
        else:
            raise ValueError(f"Unknown ground style {style!r}")
        return (x, y)

    def resistor(self, cid, value, x, y, orient="h", nets=("a", "b"), style="zigzag"):
        if orient == "h":
            pin_a, pin_b = (x - 13, y), (x + 13, y)
            box = (x - 13, y - 4, x + 13, y + 4)
        else:
            pin_a, pin_b = (x, y - 13), (x, y + 13)
            box = (x - 4, y - 13, x + 4, y + 13)
        group = f"comp:{cid}"
        if style == "box":
            x0, y0, x1, y1 = box
            self.add_polyline(
                [(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
                closed=True,
                kind="resistor_box",
                group=group,
            )
        elif style == "zigzag":
            if orient == "h":
                points = [
                    (x - 13, y),
                    (x - 7.8, y + 5),
                    (x - 2.6, y - 5),
                    (x + 2.6, y + 5),
                    (x + 7.8, y - 5),
                    (x + 13, y),
                ]
            else:
                points = [
                    (x, y - 13),
                    (x + 5, y - 7.8),
                    (x - 5, y - 2.6),
                    (x + 5, y + 2.6),
                    (x - 5, y + 7.8),
                    (x, y + 13),
                ]
            self.add_polyline(points, closed=False, kind="resistor_zigzag", group=group)
        else:
            raise ValueError(style)
        self.components.append(
            {
                "id": cid,
                "kind": "R",
                "value": value,
                "pins": [
                    {"name": "a", "net": nets[0]},
                    {"name": "b", "net": nets[1]},
                ],
            }
        )
        x0, y0, x1, y1 = box
        if orient == "h":
            self.text(cid, x0, y1 + 6, group=group, component=cid, role="id")
            self.text(value, x0, y0 - 13, group=group, component=cid, role="value")
        else:
            self.text(cid, x1 + 6, (y0 + y1) / 2 + 8, group=group, component=cid, role="id")
            self.text(
                value, x1 + 6, (y0 + y1) / 2 - 18, group=group, component=cid, role="value"
            )
        return pin_a, pin_b

    def capacitor(self, cid, value, x, y, orient="h", nets=("a", "b")):
        group = f"comp:{cid}"
        if orient == "h":
            pin_a, pin_b = (x - 1.5, y), (x + 1.5, y)
            self.add_line((x - 1.5, y - 7), (x - 1.5, y + 7), "cap_plate", group)
            self.add_line((x + 1.5, y - 7), (x + 1.5, y + 7), "cap_plate", group)
            self.text(cid, x - 8, y + 12, group=group, component=cid, role="id")
            self.text(value, x - 8, y - 18, group=group, component=cid, role="value")
        else:
            pin_a, pin_b = (x, y + 1.5), (x, y - 1.5)
            self.add_line((x - 7, y - 1.5), (x + 7, y - 1.5), "cap_plate", group)
            self.add_line((x - 7, y + 1.5), (x + 7, y + 1.5), "cap_plate", group)
            self.text(cid, x + 12, y + 8, group=group, component=cid, role="id")
            self.text(value, x + 12, y - 18, group=group, component=cid, role="value")
        self.components.append(
            {
                "id": cid,
                "kind": "C",
                "value": value,
                "pins": [
                    {"name": "a", "net": nets[0]},
                    {"name": "b", "net": nets[1]},
                ],
            }
        )
        return pin_a, pin_b

    def source(self, cid, value, x, y, orient="v", nets=("a", "b")):
        group = f"comp:{cid}"
        radius = 10.0
        self.add_circle((x, y), radius, kind="source_fill", group=group, white_fill=True)
        self.add_circle((x, y), radius, kind="source_circle", group=group)
        if orient == "v":
            pin_a, pin_b = (x, y + radius), (x, y - radius)
            self.text("+", x - 3, y + 2, group=group, component=cid, role="sign", size=7)
            self.text("-", x - 3, y - 8, group=group, component=cid, role="sign", size=7)
            self.text(f"{value}V", x + 14, y + 8, group=group, component=cid, role="value")
            self.text(cid, x + 14, y - 18, group=group, component=cid, role="id")
        else:
            pin_a, pin_b = (x - radius, y), (x + radius, y)
            self.text("+", x - 16, y - 3, group=group, component=cid, role="sign", size=7)
            self.text("-", x + 10, y - 3, group=group, component=cid, role="sign", size=7)
            self.text(f"{value}V", x - 8, y + 13, group=group, component=cid, role="value")
            self.text(cid, x - 8, y - 20, group=group, component=cid, role="id")
        self.components.append(
            {
                "id": cid,
                "kind": "V",
                "value": value,
                "pins": [
                    {"name": "a", "net": nets[0]},
                    {"name": "b", "net": nets[1]},
                ],
            }
        )
        return pin_a, pin_b

    def diode(self, cid, x, y, nets=("a", "b")):
        group = f"comp:{cid}"
        self.add_polyline(
            [(x - 4, y - 6), (x - 4, y + 6), (x + 4, y)],
            closed=True,
            kind="diode_triangle",
            group=group,
        )
        self.add_line((x + 4, y - 7), (x + 4, y + 7), "diode_bar", group)
        self.text(cid, x - 8, y + 12, group=group, component=cid, role="id")
        self.components.append(
            {
                "id": cid,
                "kind": "D",
                "value": "DGEN",
                "model": "DGEN",
                "pins": [
                    {"name": "a", "net": nets[0]},
                    {"name": "b", "net": nets[1]},
                ],
            }
        )
        return (x - 4, y), (x + 4, y)

    def opamp(self, cid, x, y, nets, plus_top=True):
        group = f"comp:{cid}"
        self.add_polyline(
            [(x, y - 14), (x, y + 14), (x + 26, y)],
            closed=True,
            kind="opamp_triangle",
            group=group,
        )
        sx = x + 6
        plus_y = y + 6 if plus_top else y - 6
        minus_y = y - 6 if plus_top else y + 6
        self.add_line((sx - 1.5, plus_y), (sx + 1.5, plus_y), "opamp_sign", group)
        self.add_line((sx, plus_y - 1.5), (sx, plus_y + 1.5), "opamp_sign", group)
        self.add_line((sx - 1.5, minus_y), (sx + 1.5, minus_y), "opamp_sign", group)
        self.text(cid, x + 2, y + 18, group=group, component=cid, role="id")
        top, bottom, out = (x, y + 7), (x, y - 7), (x + 26, y)
        plus_pt = top if plus_top else bottom
        minus_pt = bottom if plus_top else top
        self.components.append(
            {
                "id": cid,
                "kind": "E",
                "value": "100k",
                "pins": [
                    {"name": "plus", "net": nets["plus"]},
                    {"name": "minus", "net": nets["minus"]},
                    {"name": "out", "net": nets["out"]},
                ],
            }
        )
        return plus_pt, minus_pt, out

    def bjt(self, cid, x, y, nets, model="QNPN"):
        group = f"comp:{cid}"
        self.add_line((x, y - 8), (x, y + 8), "bjt_base_bar", group)
        self.add_line((x, y), (x - 12, y), "bjt_base_lead", group)
        self.add_polyline(
            [(x, y + 4), (x + 8, y + 7), (x + 8, y + 15)],
            closed=False,
            kind="bjt_collector",
            group=group,
        )
        self.add_polyline(
            [(x, y - 4), (x + 8, y - 7), (x + 8, y - 15)],
            closed=False,
            kind="bjt_emitter",
            group=group,
        )
        self.add_polyline(
            [(x + 5, y - 7), (x + 8, y - 5), (x + 5, y - 3)],
            closed=True,
            filled=True,
            kind="bjt_arrow",
            group=group,
        )
        pins = {"c": (x + 8, y + 15), "b": (x - 12, y), "e": (x + 8, y - 15)}
        self.components.append(
            {
                "id": cid,
                "kind": "Q",
                "value": model,
                "model": model,
                "pins": [
                    {"name": "c", "net": nets["c"]},
                    {"name": "b", "net": nets["b"]},
                    {"name": "e", "net": nets["e"]},
                ],
            }
        )
        self.text(cid, x + 12, y + 10, group=group, component=cid, role="id")
        return pins


def _template_scene(name, ground_style="bars"):
    scene = Scene(ground_style=ground_style)
    if name == "rc_zigzag":
        va, vb = scene.source("V1", "5", 30, 90, "v", ("in", "0"))
        g1 = scene.ground(30, 60)
        scene.wire([vb, g1])
        ra, rb = scene.resistor("R1", "1k", 120, 130, "h", ("in", "out"), "zigzag")
        scene.wire([va, (30, 130), ra])
        ca, cb = scene.capacitor("C1", "100n", 190, 95, "v", ("out", "0"))
        scene.wire([rb, (190, 130), ca])
        g2 = scene.ground(190, 60)
        scene.wire([cb, g2])
        scene.wire([(190, 130), (230, 130)])
        scene.port((230, 130))
    elif name == "rc_box":
        va, vb = scene.source("V1", "5", 30, 90, "v", ("in", "0"))
        g1 = scene.ground(30, 60)
        scene.wire([vb, g1])
        ra, rb = scene.resistor("R1", "2.2k", 120, 130, "h", ("in", "out"), "box")
        scene.wire([va, (30, 130), ra])
        ca, cb = scene.capacitor("C1", "47n", 190, 95, "v", ("out", "0"))
        scene.wire([rb, (190, 130), ca])
        g2 = scene.ground(190, 60)
        scene.wire([cb, g2])
        scene.wire([(190, 130), (230, 130)])
        scene.port((230, 130))
    elif name == "diode_rectifier":
        va, vb = scene.source("V1", "5", 30, 90, "v", ("in", "0"))
        g1 = scene.ground(30, 58)
        scene.wire([vb, g1])
        ra, rb = scene.resistor("R1", "1k", 100, 130, "h", ("in", "out"), "zigzag")
        scene.wire([va, (30, 130), ra])
        da, db = scene.diode("D1", 180, 130, ("out", "0"))
        scene.wire([rb, da])
        g2 = scene.ground(220, 60)
        scene.wire([db, (220, 130), g2])
        scene.wire([(140, 130), (140, 160)])
        scene.port((140, 160))
    elif name == "opamp_inverting":
        va, vb = scene.source("V1", "5", 30, 80, "v", ("in", "0"))
        g1 = scene.ground(30, 50)
        scene.wire([vb, g1])
        r1a, r1b = scene.resistor("R1", "10k", 100, 110, "h", ("in", "sum"), "box")
        scene.wire([va, (30, 110), r1a])
        r2a, r2b = scene.resistor("R2", "10k", 160, 160, "h", ("sum", "out"), "box")
        plus, minus, out = scene.opamp(
            "E1", 190, 110, {"plus": "0", "minus": "sum", "out": "out"}, plus_top=False
        )
        scene.wire([r1b, (160, 110), (160, 117), minus])
        g2 = scene.ground(160, 75)
        scene.wire([plus, (160, 103), g2])
        scene.wire([r2a, (140, 160), (140, 117), (160, 117)])
        scene.wire([out, (240, 110), (240, 160), r2b])
        scene.wire([(240, 110), (270, 110)])
        scene.port((270, 110))
    elif name == "bjt_ce":
        va, vb = scene.source("V1", "5", 30, 90, "v", ("vcc", "0"))
        g1 = scene.ground(30, 58)
        scene.wire([vb, g1])
        scene.wire([va, (30, 180), (195, 180)])
        rba, rbb = scene.resistor("RB", "100k", 105, 160, "h", ("vcc", "base"), "box")
        scene.wire([rba, (70, 160), (70, 180)])
        q = scene.bjt("Q1", 170, 100, {"c": "collector", "b": "base", "e": "0"})
        scene.wire([rbb, (145, 160), (145, 100), q["b"]])
        rca, rcb = scene.resistor("RC", "2k", 220, 140, "h", ("vcc", "collector"), "box")
        scene.wire([rca, (195, 140), (195, 180)])
        scene.wire([rcb, (250, 140), (250, 115), q["c"]])
        g2 = scene.ground(178, 45)
        scene.wire([q["e"], g2])
        scene.wire([(250, 130), (280, 130)])
        scene.port((280, 130))
    else:
        raise ValueError(f"Unknown template {name!r}")
    return scene


# ---------------------------------------------------------------------------
# Metamorphic transforms and rendering


def _reference_graph(components, page=1, figure_id="figure-1"):
    comps = []
    for comp in components:
        item = {
            "id": comp["id"],
            "kind": comp["kind"],
            "value": comp.get("value", "?"),
            "pins": [
                {"name": pin["name"], "net": pin["net"]}
                for pin in comp.get("pins") or []
            ],
        }
        if comp.get("model") is not None:
            item["model"] = comp["model"]
        comps.append(item)
    net_names = sorted({pin["net"] for comp in comps for pin in comp["pins"]})
    nets = []
    for net in net_names:
        pins = [
            {"component": comp["id"], "pin": pin["name"]}
            for comp in comps
            for pin in comp["pins"]
            if pin["net"] == net
        ]
        nets.append({"name": net, "pins": pins, "ground": net == "0"})
    return {
        "schema": "scopesense.circuit_graph/1",
        "page": page,
        "figure": {"id": figure_id, "bbox": [0, 0, 0, 0]},
        "components": comps,
        "wires": [],
        "junctions": [],
        "labels": [],
        "ports": [],
        "nets": nets,
        "unknowns": [],
        "warnings": [],
        "confidence": 1.0,
    }


def _rename_mapping(scene, seed):
    net_map = {}
    non_ground = sorted(
        {
            pin["net"]
            for comp in scene.components
            for pin in comp["pins"]
            if pin["net"] != "0"
        }
    )
    rng = random.Random(seed ^ 0x5A17)
    shuffled = list(non_ground)
    rng.shuffle(shuffled)
    for index, net in enumerate(shuffled):
        net_map[net] = f"net_{chr(ord('a') + (index % 26))}{index + 1}"
    comp_map = {}
    used = set()
    for comp in scene.components:
        kind = comp["kind"]
        number = 2
        while True:
            candidate = f"{kind}{number}"
            if candidate not in used:
                used.add(candidate)
                comp_map[comp["id"]] = candidate
                break
            number += 1
    return comp_map, net_map


def _renamed_reference(scene, comp_map, net_map):
    components = []
    for comp in scene.components:
        item = {
            **comp,
            "id": comp_map[comp["id"]],
            "pins": [
                {"name": pin["name"], "net": net_map.get(pin["net"], pin["net"])}
                for pin in comp["pins"]
            ],
        }
        components.append(item)
    return _reference_graph(components, page=1, figure_id="page-1-figure-1")


def _split_symbols(primitives):
    out = []
    for primitive in primitives:
        kind = primitive.get("kind")
        if kind == "resistor_zigzag" and primitive["type"] == "polyline":
            pts = primitive["points"]
            for a, b in zip(pts, pts[1:]):
                out.append(
                    {
                        **primitive,
                        "type": "line",
                        "points": [a, b],
                        "kind": "resistor_zigzag_segment",
                    }
                )
            continue
        if kind in ("resistor_box", "diode_triangle", "ground_triangle") and primitive[
            "type"
        ] == "polyline" and primitive.get("closed"):
            pts = primitive["points"]
            for i in range(len(pts)):
                out.append(
                    {
                        **primitive,
                        "type": "line",
                        "points": [pts[i], pts[(i + 1) % len(pts)]],
                        "kind": f"{kind}_edge",
                    }
                )
            continue
        if kind == "diode_bar" and primitive["type"] == "line":
            (a, b) = primitive["points"]
            mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
            out.append({**primitive, "points": [a, mid], "kind": "diode_bar_half"})
            out.append({**primitive, "points": [mid, b], "kind": "diode_bar_half"})
            continue
        out.append(primitive)
    return out


def _split_wires(primitives, parts):
    if parts <= 1:
        return list(primitives)
    out = []
    for primitive in primitives:
        if (
            primitive["type"] == "line"
            and primitive.get("role") == "wire"
            and primitive.get("kind") == "wire"
        ):
            (a, b) = primitive["points"]
            for index in range(parts):
                t0 = index / parts
                t1 = (index + 1) / parts
                p0 = (a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0)
                p1 = (a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1)
                out.append({**primitive, "points": [p0, p1]})
        else:
            out.append(primitive)
    return out


def _reverse_paths(primitives):
    out = []
    for primitive in primitives:
        if primitive["type"] == "line":
            out.append({**primitive, "points": list(reversed(primitive["points"]))})
        elif primitive["type"] == "polyline":
            out.append({**primitive, "points": list(reversed(primitive["points"]))})
        else:
            out.append(primitive)
    return out


def _shuffle_primitives(primitives, seed):
    groups = []
    by_group = defaultdict(list)
    for primitive in primitives:
        group = primitive.get("group") or "misc"
        if group not in by_group:
            groups.append(group)
        by_group[group].append(primitive)
    rng = random.Random(seed ^ 0xBEEF)
    rng.shuffle(groups)
    shuffled = []
    for group in groups:
        shuffled.extend(by_group[group])
    return shuffled


def _text_width(text, size):
    return max(size * 0.34, size * 0.56 * len(str(text)))


def _prepare_primitives(scene, recipe, seed, comp_map):
    primitives = []
    for primitive in scene.primitives:
        item = dict(primitive)
        if item["type"] == "text":
            item["points"] = None
            if item.get("role") == "id" and item.get("component") in comp_map:
                item["text"] = comp_map[item["component"]]
        elif item["type"] in ("line", "polyline"):
            item["points"] = list(item["points"])
        primitives.append(item)
    if recipe.get("split_symbols"):
        primitives = _split_symbols(primitives)
    if recipe.get("split_wires"):
        primitives = _split_wires(primitives, int(recipe["split_wires"]))
    if recipe.get("reverse"):
        primitives = _reverse_paths(primitives)
    if recipe.get("shuffle"):
        primitives = _shuffle_primitives(primitives, seed)
    return primitives


def _transform_primitives(primitives, recipe, seed):
    scale = float(recipe.get("scale", 1.0))
    mirror_x = bool(recipe.get("mirror_x"))
    mirror_y = bool(recipe.get("mirror_y"))
    angle = math.radians(float(recipe.get("rotation", 0)))
    ca, sa = math.cos(angle), math.sin(angle)

    def affine(point):
        x = -point[0] if mirror_x else point[0]
        y = -point[1] if mirror_y else point[1]
        x *= scale
        y *= scale
        return (x * ca - y * sa, x * sa + y * ca)

    transformed = []
    for primitive in primitives:
        item = dict(primitive)
        ptype = item["type"]
        if ptype in ("line", "polyline"):
            item["points"] = [affine(point) for point in item["points"]]
        elif ptype in ("circle", "fill_circle_white"):
            item["center"] = affine(item["center"])
            item["radius"] = float(item["radius"]) * abs(scale)
        elif ptype == "text":
            size = float(item["size"])
            width = _text_width(item["text"], size)
            height = size * 0.72
            center0 = (item["x"] + width / 2.0, item["y"] + height / 2.0)
            item["center"] = affine(center0)
            item["width"] = width * abs(scale)
            item["height"] = height * abs(scale)
            item["size"] = size * abs(scale)
        transformed.append(item)

    min_x = min_y = float("inf")
    max_x = max_y = float("-inf")
    for item in transformed:
        ptype = item["type"]
        if ptype in ("line", "polyline"):
            for x, y in item["points"]:
                min_x, min_y = min(min_x, x), min(min_y, y)
                max_x, max_y = max(max_x, x), max(max_y, y)
        elif ptype in ("circle", "fill_circle_white"):
            cx, cy = item["center"]
            r = item["radius"]
            min_x, min_y = min(min_x, cx - r), min(min_y, cy - r)
            max_x, max_y = max(max_x, cx + r), max(max_y, cy + r)
        elif ptype == "text":
            cx, cy = item["center"]
            half_w, half_h = item["width"] / 2.0, item["height"] / 2.0
            min_x, min_y = min(min_x, cx - half_w), min(min_y, cy - half_h)
            max_x, max_y = max(max_x, cx + half_w), max(max_y, cy + half_h)
    if not math.isfinite(min_x):
        min_x = min_y = 0.0
        max_x = max_y = 1.0

    width = max_x - min_x
    height = max_y - min_y
    rng = random.Random(seed ^ 0x1234)
    jitter_x = rng.randint(-18, 18)
    jitter_y = rng.randint(-14, 14)
    placement = recipe.get("placement", "center")
    margin = 70.0
    if placement == "center":
        left = (PAGE_WIDTH - width) / 2.0 + jitter_x
        bottom = (PAGE_HEIGHT - height) / 2.0 + jitter_y
    elif placement == "top_left":
        left = margin + jitter_x
        bottom = PAGE_HEIGHT - margin - height + jitter_y
    elif placement == "top_right":
        left = PAGE_WIDTH - margin - width + jitter_x
        bottom = PAGE_HEIGHT - margin - height + jitter_y
    elif placement == "bottom_left":
        left = margin + jitter_x
        bottom = margin + jitter_y
    elif placement == "bottom_right":
        left = PAGE_WIDTH - margin - width + jitter_x
        bottom = margin + jitter_y
    else:
        raise ValueError(placement)
    left = max(35.0, min(PAGE_WIDTH - 35.0 - width, left))
    bottom = max(35.0, min(PAGE_HEIGHT - 35.0 - height, bottom))
    tx = left - min_x
    ty = bottom - min_y

    placed = []
    for item in transformed:
        ptype = item["type"]
        if ptype in ("line", "polyline"):
            item["points"] = [(x + tx, y + ty) for x, y in item["points"]]
        elif ptype in ("circle", "fill_circle_white"):
            cx, cy = item["center"]
            item["center"] = (cx + tx, cy + ty)
        elif ptype == "text":
            cx, cy = item["center"]
            item["center"] = (cx + tx, cy + ty)
            item["x"] = item["center"][0] - item["width"] / 2.0
            item["y"] = item["center"][1] - item["height"] / 2.0
        placed.append(item)
    return placed


def render_scene_pdf(primitives, recipe):
    from reportlab.pdfgen import canvas as rl_canvas

    palette = PALETTES[int(recipe.get("color", 0)) % len(PALETTES)]
    width_key = recipe.get("width")
    if width_key is None:
        recipe_index = int(recipe.get("_recipe_index", 0))
        line_width = LINE_WIDTHS[recipe_index % len(LINE_WIDTHS)]
    else:
        line_width = float(width_key)
    buffer = io.BytesIO()
    pdf = rl_canvas.Canvas(
        buffer, pagesize=(PAGE_WIDTH, PAGE_HEIGHT), invariant=1
    )
    for primitive in primitives:
        ptype = primitive["type"]
        if ptype == "text":
            pdf.setFillColorRGB(*palette)
            pdf.setFont(primitive.get("font", "Helvetica"), primitive["size"])
            pdf.drawString(primitive["x"], primitive["y"], primitive["text"])
            continue
        pdf.setLineWidth(line_width)
        if ptype == "fill_circle_white":
            pdf.setFillColorRGB(1, 1, 1)
            cx, cy = primitive["center"]
            pdf.circle(cx, cy, primitive["radius"], stroke=0, fill=1)
            continue
        pdf.setStrokeColorRGB(*palette)
        if ptype == "circle":
            cx, cy = primitive["center"]
            pdf.circle(cx, cy, primitive["radius"], stroke=1, fill=0)
        elif ptype == "line":
            (a, b) = primitive["points"]
            pdf.line(a[0], a[1], b[0], b[1])
        elif ptype == "polyline":
            pts = primitive["points"]
            if primitive.get("filled"):
                pdf.setFillColorRGB(*palette)
                path = pdf.beginPath()
                path.moveTo(*pts[0])
                for point in pts[1:]:
                    path.lineTo(*point)
                path.close()
                pdf.drawPath(path, stroke=0, fill=1)
            else:
                path = pdf.beginPath()
                path.moveTo(*pts[0])
                for point in pts[1:]:
                    path.lineTo(*point)
                if primitive.get("closed"):
                    path.close()
                pdf.drawPath(path, stroke=1, fill=0)
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _variation_id(index, template, recipe):
    return f"var_{index:03d}_{template}_{recipe['name']}"


def _features_for(template, recipe, ground_style):
    features = {f"template_{template}", f"ground_{ground_style}"}
    features.add(f"recipe_{recipe['name']}")
    for key in (
        "reverse",
        "shuffle",
        "mirror_x",
        "mirror_y",
        "split_symbols",
        "rename_nodes",
    ):
        if recipe.get(key):
            features.add(key)
    if recipe.get("placement"):
        features.add(f"placement_{recipe['placement']}")
    if recipe.get("scale"):
        features.add("scale")
    if recipe.get("rotation"):
        features.add(f"rotation_{int(recipe['rotation'])}")
    if recipe.get("split_wires"):
        features.add("split_wires")
    if recipe.get("color") is not None:
        features.add("color")
    if recipe.get("width") is not None:
        features.add("line_width")
    return sorted(features)


def build_variation_specs(*, seed=BASE_SEED):
    """Build deterministic variation descriptors and verify reference equivalence."""
    from lab.graph_diff import compare_graphs

    variations = []
    index = 0
    for template_index, template in enumerate(TEMPLATE_NAMES):
        for recipe_index, recipe in enumerate(RECIPES):
            variation_seed = _seed_for(seed, f"{template}:{recipe['name']}:{recipe_index}")
            ground_style = recipe.get("ground_style") or GROUND_STYLES[
                (template_index + recipe_index) % len(GROUND_STYLES)
            ]
            base_scene = _template_scene(template, ground_style=ground_style)
            base_reference = _reference_graph(
                base_scene.components, page=1, figure_id="page-1-figure-1"
            )
            comp_map, net_map = ({}, {})
            if recipe.get("rename_nodes"):
                comp_map, net_map = _rename_mapping(base_scene, variation_seed)
                variant_reference = _renamed_reference(base_scene, comp_map, net_map)
            else:
                variant_reference = json.loads(json.dumps(base_reference))
            equivalence = compare_graphs(base_reference, variant_reference)
            if not equivalence.get("exact"):
                raise RuntimeError(
                    f"Metamorphic reference equivalence failed for {template}/{recipe['name']}"
                )
            variation_id = _variation_id(index, template, recipe)
            variations.append(
                {
                    "id": variation_id,
                    "index": index,
                    "template": template,
                    "recipe": recipe["name"],
                    "recipe_index": recipe_index,
                    "recipe_spec": dict(recipe),
                    "ground_style": ground_style,
                    "seed": variation_seed,
                    "features": _features_for(template, recipe, ground_style),
                    "reference_graph": variant_reference,
                    "base_reference_equivalent": True,
                    "comp_map": comp_map,
                }
            )
            index += 1
    return variations


def _build_pdf_and_reference(variation):
    recipe = dict(variation["recipe_spec"])
    recipe["_recipe_index"] = variation["recipe_index"]
    scene = _template_scene(variation["template"], ground_style=variation["ground_style"])
    primitives = _prepare_primitives(scene, recipe, variation["seed"], variation["comp_map"])
    primitives = _transform_primitives(primitives, recipe, variation["seed"])
    pdf_bytes = render_scene_pdf(primitives, recipe)
    return pdf_bytes, scene


def generate_variation_files(out_dir, *, seed=BASE_SEED):
    out_dir = Path(out_dir)
    pdf_dir = out_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    variations = build_variation_specs(seed=seed)
    manifest = []
    for variation in variations:
        pdf_bytes, _scene = _build_pdf_and_reference(variation)
        pdf_path = pdf_dir / f"{variation['id']}.pdf"
        pdf_path.write_bytes(pdf_bytes)
        manifest.append(
            {
                "id": variation["id"],
                "index": variation["index"],
                "template": variation["template"],
                "recipe": variation["recipe"],
                "ground_style": variation["ground_style"],
                "seed": variation["seed"],
                "features": variation["features"],
                "pdf": pdf_path.relative_to(out_dir).as_posix(),
                "pdf_sha256": _sha256(pdf_bytes),
                "reference_sha256": _sha256(
                    json.dumps(variation["reference_graph"], sort_keys=True).encode()
                ),
                "reference_graph": variation["reference_graph"],
                "base_reference_equivalent": variation["base_reference_equivalent"],
            }
        )
    manifest_path = out_dir / "variation_manifest.json"
    manifest_data = {
        "schema": "scopesense.metamorphic_manifest/1",
        "base_seed": seed,
        "variation_count": len(manifest),
        "variations": manifest,
    }
    manifest_path.write_text(
        json.dumps(manifest_data, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "manifest_path": manifest_path,
        "manifest": manifest_data,
        "variation_count": len(manifest),
    }


# ---------------------------------------------------------------------------
# Negative probes (shapes that must not become electrical components)


def negative_probe_specs():
    probes = []

    def add(pid, primitives, description):
        scene = Scene(ground_style="bars")
        scene.primitives = primitives
        probes.append(
            {
                "id": f"neg_{len(probes) + 1:02d}_{pid}",
                "description": description,
                "scene": scene,
                "reference_graph": _reference_graph([]),
            }
        )

    def pl(points, closed=False, **extra):
        return {
            "type": "polyline",
            "points": [(float(x), float(y)) for x, y in points],
            "closed": closed,
            "kind": extra.pop("kind", "probe"),
            "group": extra.pop("group", "probe"),
            "role": "symbol",
            "filled": False,
            **extra,
        }

    def ln(a, b, **extra):
        return {
            "type": "line",
            "points": [(float(a[0]), float(a[1])), (float(b[0]), float(b[1]))],
            "kind": extra.pop("kind", "probe"),
            "group": extra.pop("group", "probe"),
            "role": "symbol",
            **extra,
        }

    add(
        "isolated_box",
        [pl([(0, 0), (36, 0), (36, 12), (0, 12)], closed=True)],
        "Closed rectangular resistor body without any leads.",
    )
    add(
        "split_box_no_leads",
        [
            ln((0, 0), (36, 0)),
            ln((36, 0), (36, 12)),
            ln((36, 12), (0, 12)),
            ln((0, 12), (0, 0)),
        ],
        "Four-edge box rectangle with no terminal leads.",
    )
    add(
        "box_wrong_side_leads",
        [
            ln((0, 0), (36, 0)),
            ln((36, 0), (36, 12)),
            ln((36, 12), (0, 12)),
            ln((0, 12), (0, 0)),
            ln((18, 0), (18, -12)),
            ln((18, 12), (18, 24)),
        ],
        "Box rectangle with leads on the long sides instead of terminals.",
    )
    zigzag = [
        (-13.0, 0.0),
        (-7.8, 5.0),
        (-2.6, -5.0),
        (2.6, 5.0),
        (7.8, -5.0),
        (13.0, 0.0),
    ]
    add(
        "isolated_zigzag",
        [pl([(40 + x, 40 + y) for x, y in zigzag], kind="resistor_zigzag")],
        "Isolated single-stroke zigzag with no terminal wires.",
    )
    add(
        "isolated_zigzag_split",
        [
            ln((40 + zigzag[i][0], 40 + zigzag[i][1]), (40 + zigzag[i + 1][0], 40 + zigzag[i + 1][1]))
            for i in range(len(zigzag) - 1)
        ],
        "Isolated split diagonal zigzag strokes without terminal wires.",
    )
    add(
        "isolated_triangle",
        [pl([(-10, 0), (10, 0), (0, 12)], closed=True)],
        "Closed triangle with no stem, bar or leads.",
    )
    add(
        "triangle_vertex_wires",
        [
            pl([(-10, 0), (10, 0), (0, 12)], closed=True),
            ln((-10, 0), (-22, 0)),
            ln((10, 0), (22, 0)),
            ln((0, 12), (0, 24)),
        ],
        "Triangle whose three vertices connect to wires (closed loop, not ground).",
    )
    add(
        "parallel_caps_like_bars",
        [
            ln((0, 0), (14, 0)),
            ln((0, 3), (14, 3)),
            ln((7, 0), (7, -10)),
        ],
        "Two equal parallel bars with a single-sided lead, not a capacitor.",
    )
    add(
        "stacked_bars_no_stem",
        [
            ln((0, 0), (20, 0)),
            ln((4, -2), (16, -2)),
            ln((7, -4), (13, -4)),
        ],
        "Three decreasing stacked bars without a stem, not a ground.",
    )
    add(
        "diode_no_contacts",
        [
            pl([(0, -6), (0, 6), (8, 0)], closed=True),
            ln((8, -7), (8, 7)),
        ],
        "Triangle plus cathode-like bar but no terminals, not a diode.",
    )
    add(
        "opamp_no_signs",
        [
            pl([(0, -14), (0, 14), (26, 0)], closed=True),
            ln((-12, 7), (0, 7)),
            ln((-12, -7), (0, -7)),
            ln((26, 0), (40, 0)),
        ],
        "Op-amp-like triangle/leads without polarity signs or feedback.",
    )
    add(
        "random_grid",
        [
            ln((0, 0), (60, 0)),
            ln((0, 20), (60, 20)),
            ln((0, 40), (60, 40)),
            ln((20, 0), (20, 40)),
            ln((40, 0), (40, 40)),
        ],
        "Orthogonal grid lines with no component symbols.",
    )
    add(
        "text_only",
        [
            {
                "type": "text",
                "text": "R1 1k",
                "x": 20.0,
                "y": 20.0,
                "size": 10.0,
                "font": "Helvetica",
                "group": "probe",
                "component": None,
                "role": "label",
            }
        ],
        "Text label only, no vector component geometry.",
    )
    return probes


def render_negative_probe(probe, recipe=None):
    recipe = dict(recipe or {"placement": "center"})
    primitives = []
    for primitive in probe["scene"].primitives:
        item = dict(primitive)
        if item["type"] == "text":
            item["points"] = None
        elif item["type"] in ("line", "polyline"):
            item["points"] = list(item["points"])
        primitives.append(item)
    placed = _transform_primitives(primitives, recipe, 4242)
    return render_scene_pdf(placed, {**recipe, "_recipe_index": 0})


# ---------------------------------------------------------------------------
# Evaluation


def _circuit_candidate(circuits):
    from tools import eval_circuits

    candidates = [
        circuit
        for circuit in circuits
        if isinstance(circuit, dict) and int(circuit.get("page") or 0) == 1
    ]
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    matching = [
        circuit
        for circuit in candidates
        if eval_circuits.figure_token(circuit.get("figure")) == "1"
    ]
    if len(matching) == 1:
        return matching[0]
    if matching:
        return matching[0]
    return candidates[0]


def _evaluate_importer_result(raw, reference, extractor):
    from lab.graph_diff import compare_graphs
    from tools import eval_circuits

    started = time.perf_counter()
    error_type = ""
    error_message = ""
    circuits = []
    try:
        result = extractor(raw)
        circuits = result.get("circuits", []) if isinstance(result, dict) else []
    except Exception as exc:
        error_type = type(exc).__name__
        error_message = str(exc)[:280]
    elapsed = time.perf_counter() - started
    reference_components = reference.get("components") or []
    reference_pins = sum(len(comp.get("pins") or []) for comp in reference_components)
    reference_nets = len(
        {
            pin.get("net")
            for comp in reference_components
            for pin in comp.get("pins") or []
            if pin.get("net") is not None and str(pin.get("net")).strip()
        }
    )
    row = {
        "captured": False,
        "abstained": True,
        "exact_graph": False,
        "strict_exact": False,
        "component_precision": 0.0,
        "component_recall": 0.0,
        "component_matched": 0,
        "component_value_accuracy": None,
        "pin_matches": 0,
        "pin_total": reference_pins,
        "pin_accuracy": 0.0,
        "net_matches": 0,
        "net_total": reference_nets,
        "net_accuracy": 0.0,
        "components_expected": len(reference_components),
        "components_found": 0,
        "graph_confidence": 0.0,
        "graph_unknowns": 0,
        "graph_warnings": 0,
        "captured_incorrect": False,
        "wrong_confident": False,
        "error_codes": [],
        "error_category": "",
        "failure_subcategory": "",
        "error_type": error_type,
        "error_message": error_message,
        "seconds": round(elapsed, 4),
    }
    candidate = _circuit_candidate(circuits)
    if candidate is None:
        if error_type:
            row["error_category"] = (
                "abstained_extractor_exception"
                if error_type == "ValueError"
                else "extractor_error"
            )
        else:
            row["error_category"] = "abstained_no_circuit"
        row["failure_subcategory"] = row["error_category"]
        return row
    graph = candidate.get("graph") or eval_circuits.graph_from_netlist(
        candidate.get("netlist")
    )
    if not graph.get("components"):
        row["error_category"] = "abstained_empty_graph"
        row["failure_subcategory"] = row["error_category"]
        return row
    row["captured"] = True
    row["abstained"] = False
    row["components_found"] = len(graph.get("components") or [])
    diff = compare_graphs(reference, graph)
    exact = bool(diff.get("exact"))
    warnings = diff.get("warnings") or []
    codes = sorted({warning.get("code") for warning in warnings if warning.get("code")})
    ref_by_id = {c.get("id"): c for c in reference.get("components") or []}
    cand_by_id = {c.get("id"): c for c in graph.get("components") or []}
    mapping = diff.get("mapping") or {}
    fidelity = len(mapping) == len(ref_by_id)
    for rid, cid in mapping.items():
        ref = ref_by_id.get(rid)
        cand = cand_by_id.get(cid)
        if not ref or not cand:
            fidelity = False
            continue
        ref_missing = str(ref.get("value") or "").strip() in ("", "?")
        cand_missing = str(cand.get("value") or "").strip() in ("", "?")
        if ref_missing != cand_missing:
            fidelity = False
    strict = exact and fidelity
    unknowns = len(graph.get("unknowns") or [])
    graph_warnings = len(graph.get("warnings") or [])
    confidence = float(graph.get("confidence") or 0.0)
    review_flags = unknowns + graph_warnings
    wrong_confident = bool(
        not strict
        and not review_flags
        and confidence >= CONFIDENT_THRESHOLD
    )
    value_mismatches = sum(1 for warning in warnings if warning.get("code") == "value_mismatch")
    matched = int(diff.get("component_matched") or 0)
    row.update(
        {
            "exact_graph": exact,
            "strict_exact": strict,
            "component_precision": diff.get("component_precision", 0.0),
            "component_recall": diff.get("component_recall", 0.0),
            "component_matched": matched,
            "component_value_accuracy": round(1.0 - value_mismatches / matched, 6)
            if matched
            else None,
            "pin_matches": diff.get("pin_matches", 0),
            "pin_total": diff.get("pin_total", 0),
            "pin_accuracy": diff.get("pin_accuracy", 0.0),
            "net_matches": diff.get("net_matches", 0),
            "net_total": diff.get("net_total", 0),
            "net_accuracy": diff.get("net_accuracy", 0.0),
            "graph_confidence": round(confidence, 4),
            "graph_unknowns": unknowns,
            "graph_warnings": graph_warnings,
            "captured_incorrect": not strict,
            "wrong_confident": wrong_confident,
            "error_codes": codes,
        }
    )
    subcategory = ""
    if strict:
        row["error_category"] = "exact"
        subcategory = "exact"
    elif wrong_confident:
        row["error_category"] = "wrong_confident"
        if "pin_net_mismatch" in codes:
            shorted = False
            for warning in warnings:
                if warning.get("code") != "pin_net_mismatch":
                    continue
                candidate = cand_by_id.get(warning.get("candidate"))
                if candidate and len(candidate.get("pins") or []) == 2:
                    nets = {pin.get("net") for pin in candidate.get("pins") or []}
                    if len(nets) == 1:
                        shorted = True
            subcategory = (
                "wrong_confident_shorted_passive_pins"
                if shorted
                else "wrong_confident_pin_net_mismatch"
            )
        elif "missing_component" in codes:
            subcategory = "wrong_confident_missing_component"
        elif "extra_component" in codes:
            subcategory = "wrong_confident_extra_component"
        elif "value_mismatch" in codes:
            subcategory = "wrong_confident_value_mismatch"
        else:
            subcategory = "wrong_confident_other"
    elif "matcher_guard" in codes:
        row["error_category"] = "matcher_guard"
        subcategory = "matcher_guard"
    elif "missing_component" in codes:
        row["error_category"] = "missing_component"
        subcategory = "missing_component"
    elif "extra_component" in codes:
        row["error_category"] = "extra_component"
        subcategory = "extra_component"
    elif "pin_net_mismatch" in codes:
        row["error_category"] = "pin_net_mismatch"
        subcategory = "pin_net_mismatch"
    elif codes:
        row["error_category"] = "value_or_other_graph_mismatch"
        subcategory = ";".join(codes)
    else:
        row["error_category"] = "unclassified_mismatch"
        subcategory = "missing_value_status_mismatch"
    row["failure_subcategory"] = subcategory
    return row


def evaluate_metamorphic(manifest_path, pdf_root, *, extractor=None):
    from lab.local_import import local_handout
    from tools.night_bench import guarded_graph_matcher

    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    run_extractor = extractor or local_handout
    rows = []
    with guarded_graph_matcher():
        for variation in manifest["variations"]:
            pdf_path = Path(pdf_root) / variation["pdf"]
            if not pdf_path.is_file():
                raise RuntimeError(f"Missing variation PDF: {pdf_path}")
            raw = pdf_path.read_bytes()
            if _sha256(raw) != variation["pdf_sha256"]:
                raise RuntimeError(f"Variation PDF hash mismatch: {variation['id']}")
            result = _evaluate_importer_result(
                raw, variation["reference_graph"], run_extractor
            )
            row = {
                "id": variation["id"],
                "index": variation["index"],
                "template": variation["template"],
                "recipe": variation["recipe"],
                "ground_style": variation["ground_style"],
                "features": variation["features"],
                "reference_equivalent": variation["base_reference_equivalent"],
                **result,
            }
            rows.append(row)
    return rows, manifest


def _ratio(value, total):
    return round(float(value) / float(total), 6) if total else None


def summarize_metamorphic(rows):
    count = len(rows)
    if not count:
        return {"status": "unavailable", "reason": "zero variations", "variations": 0}
    captured = sum(bool(row["captured"]) for row in rows)
    abstained = sum(bool(row["abstained"]) for row in rows)
    exact = sum(bool(row["strict_exact"]) for row in rows)
    exact_graph = sum(bool(row["exact_graph"]) for row in rows)
    wrong_confident = sum(bool(row["wrong_confident"]) for row in rows)
    captured_incorrect = sum(bool(row["captured_incorrect"]) for row in rows)
    seconds = [float(row["seconds"]) for row in rows]
    expected_components = sum(int(row["components_expected"] or 0) for row in rows)
    found_components = sum(int(row["components_found"] or 0) for row in rows)
    matched_components = sum(int(row.get("component_matched") or 0) for row in rows)
    pin_matches = sum(int(row.get("pin_matches") or 0) for row in rows)
    pin_total = sum(int(row.get("pin_total") or 0) for row in rows)
    net_matches = sum(int(row.get("net_matches") or 0) for row in rows)
    net_total = sum(int(row.get("net_total") or 0) for row in rows)
    error_categories = Counter(row["error_category"] for row in rows)
    failure_subcategories = Counter(
        row.get("failure_subcategory")
        for row in rows
        if row.get("failure_subcategory") and row.get("failure_subcategory") != "exact"
    )
    error_codes = Counter(
        code for row in rows for code in (row.get("error_codes") or [])
    )
    by_recipe = {}
    for recipe in dict.fromkeys(row["recipe"] for row in rows):
        subset = [row for row in rows if row["recipe"] == recipe]
        by_recipe[recipe] = {
            "variations": len(subset),
            "exact": sum(bool(row["strict_exact"]) for row in subset),
            "exact_rate": _ratio(
                sum(bool(row["strict_exact"]) for row in subset), len(subset)
            ),
            "abstained": sum(bool(row["abstained"]) for row in subset),
            "wrong_confident": sum(bool(row["wrong_confident"]) for row in subset),
            "error_categories": dict(
                Counter(row["error_category"] for row in subset if row["error_category"] != "exact")
            ),
        }
    by_template = {}
    for template in dict.fromkeys(row["template"] for row in rows):
        subset = [row for row in rows if row["template"] == template]
        by_template[template] = {
            "variations": len(subset),
            "exact": sum(bool(row["strict_exact"]) for row in subset),
            "exact_rate": _ratio(
                sum(bool(row["strict_exact"]) for row in subset), len(subset)
            ),
            "abstained": sum(bool(row["abstained"]) for row in subset),
            "wrong_confident": sum(bool(row["wrong_confident"]) for row in subset),
            "mean_seconds": round(
                statistics.mean(float(row["seconds"]) for row in subset), 4
            ),
        }
    by_ground_style = {}
    for style in dict.fromkeys(row["ground_style"] for row in rows):
        subset = [row for row in rows if row["ground_style"] == style]
        by_ground_style[style] = {
            "variations": len(subset),
            "exact": sum(bool(row["strict_exact"]) for row in subset),
            "exact_rate": _ratio(
                sum(bool(row["strict_exact"]) for row in subset), len(subset)
            ),
            "abstained": sum(bool(row["abstained"]) for row in subset),
            "wrong_confident": sum(bool(row["wrong_confident"]) for row in subset),
        }
    by_feature = {}
    all_features = sorted({feature for row in rows for feature in row["features"]})
    for feature in all_features:
        subset = [row for row in rows if feature in row["features"]]
        by_feature[feature] = {
            "variations": len(subset),
            "exact": sum(bool(row["strict_exact"]) for row in subset),
            "exact_rate": _ratio(
                sum(bool(row["strict_exact"]) for row in subset), len(subset)
            ),
            "abstained": sum(bool(row["abstained"]) for row in subset),
            "wrong_confident": sum(bool(row["wrong_confident"]) for row in subset),
            "error_categories": dict(
                Counter(
                    row["error_category"]
                    for row in subset
                    if row["error_category"] != "exact"
                )
            ),
        }
    return {
        "status": "ok",
        "variations": count,
        "captured": captured,
        "abstained": abstained,
        "figure_capture_rate": _ratio(captured, count),
        "abstention_rate": _ratio(abstained, count),
        "exact_graph_count": exact_graph,
        "exact_graph_rate": _ratio(exact_graph, count),
        "strict_exact_count": exact,
        "strict_exact_rate": _ratio(exact, count),
        "component_matched": matched_components,
        "component_found": found_components,
        "component_expected": expected_components,
        "component_precision": _ratio(matched_components, found_components) or 0.0,
        "component_recall": _ratio(matched_components, expected_components) or 0.0,
        "pin_matches": pin_matches,
        "pin_total": pin_total,
        "pin_accuracy": _ratio(pin_matches, pin_total) or 0.0,
        "net_matches": net_matches,
        "net_total": net_total,
        "net_accuracy": _ratio(net_matches, net_total) or 0.0,
        "pin_accuracy_macro": round(
            statistics.mean(float(row["pin_accuracy"]) for row in rows), 6
        ),
        "net_accuracy_macro": round(
            statistics.mean(float(row["net_accuracy"]) for row in rows), 6
        ),
        "captured_incorrect_count": captured_incorrect,
        "captured_incorrect_rate": _ratio(captured_incorrect, count),
        "wrong_confident_count": wrong_confident,
        "wrong_confident_rate": _ratio(wrong_confident, count),
        "wrong_confident_given_captured_rate": _ratio(wrong_confident, captured),
        "error_categories": dict(error_categories.most_common()),
        "failure_subcategories": dict(failure_subcategories.most_common()),
        "error_codes": dict(error_codes.most_common()),
        "by_recipe": by_recipe,
        "by_template": by_template,
        "by_ground_style": by_ground_style,
        "by_feature": by_feature,
        "mean_seconds": round(statistics.mean(seconds), 4),
        "median_seconds": round(statistics.median(seconds), 4),
        "total_seconds": round(sum(seconds), 4),
    }


def evaluate_negative_probes(*, extractor=None, write_dir=None):
    from lab.local_import import local_handout
    from tools.night_bench import guarded_graph_matcher

    run_extractor = extractor or local_handout
    rows = []
    probes = negative_probe_specs()
    with guarded_graph_matcher():
        for probe in probes:
            pdf_bytes = render_negative_probe(probe)
            started = time.perf_counter()
            error_type = ""
            error_message = ""
            circuits = []
            try:
                result = run_extractor(pdf_bytes)
                circuits = result.get("circuits", []) if isinstance(result, dict) else []
            except Exception as exc:
                error_type = type(exc).__name__
                error_message = str(exc)[:240]
            elapsed = time.perf_counter() - started
            components = []
            for circuit in circuits:
                if not isinstance(circuit, dict):
                    continue
                graph = circuit.get("graph")
                if graph:
                    components.extend(graph.get("components") or [])
                else:
                    net = str(circuit.get("netlist") or "")
                    components.extend(
                        [line for line in net.splitlines() if line.strip()]
                    )
            false_positive = bool(components)
            rows.append(
                {
                    "id": probe["id"],
                    "description": probe["description"],
                    "false_positive": false_positive,
                    "components_found": len(components),
                    "circuits_returned": len(circuits),
                    "abstained": not bool(circuits),
                    "error_type": error_type,
                    "error_message": error_message,
                    "seconds": round(elapsed, 4),
                    "pdf_sha256": _sha256(pdf_bytes),
                }
            )
            if write_dir is not None:
                directory = Path(write_dir) / "negative_pdfs"
                directory.mkdir(parents=True, exist_ok=True)
                (directory / f"{probe['id']}.pdf").write_bytes(pdf_bytes)
    return {
        "status": "ok",
        "probes": len(rows),
        "false_positives": sum(bool(row["false_positive"]) for row in rows),
        "false_positive_rate": _ratio(
            sum(bool(row["false_positive"]) for row in rows), len(rows)
        ),
        "abstained": sum(bool(row["abstained"]) for row in rows),
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# Phase 1 before/after comparison


def compare_phase1_results(before_path, after_path):
    before = json.loads(Path(before_path).read_text(encoding="utf-8"))
    after = json.loads(Path(after_path).read_text(encoding="utf-8"))
    before_rows = {
        (row.get("dataset"), row.get("case")): row for row in before.get("rows", [])
    }
    after_rows = {
        (row.get("dataset"), row.get("case")): row for row in after.get("rows", [])
    }
    missing = sorted(set(before_rows) - set(after_rows))
    added = sorted(set(after_rows) - set(before_rows))
    regressions = []
    recovered = []
    wrong_before = []
    wrong_after = []
    for key in sorted(set(before_rows) & set(after_rows)):
        b_row, a_row = before_rows[key], after_rows[key]
        if b_row.get("wrong_confident"):
            wrong_before.append(key[1])
        if a_row.get("wrong_confident"):
            wrong_after.append(key[1])
        if b_row.get("exact_graph") and not a_row.get("exact_graph"):
            regressions.append(
                {
                    "dataset": key[0],
                    "case": key[1],
                    "before_exact": True,
                    "after_exact": False,
                    "after_strict": bool(a_row.get("strict_exact")),
                }
            )
        if not b_row.get("strict_exact") and a_row.get("strict_exact"):
            recovered.append({"dataset": key[0], "case": key[1]})
    dataset_comparison = {}
    for dataset in ("development", "synthetic"):
        b_summary = (before.get("datasets") or {}).get(dataset, {}).get("summary")
        a_summary = (after.get("datasets") or {}).get(dataset, {}).get("summary")
        if not b_summary or not a_summary:
            continue
        keys = [
            "cases",
            "captured",
            "abstained",
            "component_precision",
            "component_recall",
            "pin_accuracy",
            "net_accuracy",
            "exact_graph_count",
            "exact_graph_rate",
            "strict_exact_count",
            "strict_exact_rate",
            "wrong_confident_count",
            "captured_incorrect_count",
            "simulation_raw_count",
            "simulation_nominal_count",
            "mean_seconds",
            "total_seconds",
        ]
        dataset_comparison[dataset] = {
            key: {"before": b_summary.get(key), "after": a_summary.get(key)}
            for key in keys
        }
    synthetic_after = (after.get("datasets") or {}).get("synthetic", {}).get("summary", {})
    vector_before_exact = [
        (key[0], key[1])
        for key in sorted(set(before_rows) & set(after_rows))
        if key[0] == "synthetic" and before_rows[key].get("exact_graph")
    ]
    vector_regressions = [
        item
        for item in regressions
        if item["dataset"] == "synthetic"
        and (item["dataset"], item["case"]) in set(vector_before_exact)
    ]
    wrong_after_summary = synthetic_after.get("wrong_confident_count")
    targets = {
        "original_synthetic_exact_at_least_17": (
            int(synthetic_after.get("exact_graph_count") or 0) >= 17
        ),
        "original_synthetic_wrong_confident_zero": (
            wrong_after_summary is not None and int(wrong_after_summary) == 0
        ),
        "no_regression_on_previously_exact_vector_cases": len(vector_regressions) == 0,
    }
    return {
        "before_path": str(before_path),
        "after_path": str(after_path),
        "dataset_comparison": dataset_comparison,
        "recovered_cases": recovered,
        "regressions": regressions,
        "missing_cases": [list(item) for item in missing],
        "added_cases": [list(item) for item in added],
        "wrong_confident_before": sorted(wrong_before),
        "wrong_confident_after": sorted(wrong_after),
        "wrong_confident_eliminated": sorted(set(wrong_before) - set(wrong_after)),
        "vector_regressions": vector_regressions,
        "targets": targets,
        "targets_met": all(targets.values()),
    }


def _markdown_summary(result):
    summary = result["metamorphic"]
    lines = [
        "# Night Phase 2 metamorphic stress summary",
        "",
        "Deterministic visual variants of electrically equivalent circuits; separate from Phase 1.",
        "",
        "## Metamorphic variations",
        "",
        f"- variations: {summary['variations']}",
        f"- captured: {summary['captured']} ({summary.get('figure_capture_rate')})",
        f"- abstained: {summary['abstained']} ({summary.get('abstention_rate')})",
        f"- exact / strict: {summary['strict_exact_count']} ({summary.get('strict_exact_rate')})",
        f"- wrong confident: {summary['wrong_confident_count']} "
        f"({summary.get('wrong_confident_rate')})",
        f"- component precision / recall: {summary['component_precision']} / "
        f"{summary['component_recall']}",
        f"- weighted pin / net accuracy: {summary['pin_accuracy']} / "
        f"{summary['net_accuracy']}",
        f"- mean / total seconds: {summary['mean_seconds']} / {summary['total_seconds']}",
        f"- error categories: {summary['error_categories']}",
        f"- failure subcategories: {summary['failure_subcategories']}",
        "",
        "## By template",
        "",
        "| Template | Variations | Exact | Exact rate | Abstained | Wrong confident | Mean s |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, item in summary["by_template"].items():
        lines.append(
            f"| {name} | {item['variations']} | {item['exact']} | {item['exact_rate']} "
            f"| {item['abstained']} | {item['wrong_confident']} | {item['mean_seconds']} |"
        )
    lines.extend(
        [
            "",
            "## By ground style",
            "",
            "| Ground | Variations | Exact | Exact rate | Abstained | Wrong confident |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for name, item in summary["by_ground_style"].items():
        lines.append(
            f"| {name} | {item['variations']} | {item['exact']} | {item['exact_rate']} "
            f"| {item['abstained']} | {item['wrong_confident']} |"
        )
    lines.extend(
        [
            "",
            "## By recipe",
            "",
            "| Recipe | Variations | Exact | Exact rate | Abstained | Wrong confident | Categories |",
            "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for name, item in summary["by_recipe"].items():
        lines.append(
            f"| {name} | {item['variations']} | {item['exact']} | {item['exact_rate']} "
            f"| {item['abstained']} | {item['wrong_confident']} "
            f"| {item['error_categories']} |"
        )
    negative = result.get("negative_probes") or {}
    if negative.get("status") == "ok":
        lines.extend(
            [
                "",
                "## Negative probes",
                "",
                f"- probes: {negative['probes']}, false positives: {negative['false_positives']} "
                f"({negative['false_positive_rate']}), abstained: {negative['abstained']}",
                "",
            ]
        )
    comparison = result.get("phase1_comparison")
    if comparison:
        lines.extend(
            [
                "",
                "## Phase 1 before/after",
                "",
                f"- targets met: {comparison.get('targets_met')} {comparison.get('targets')}",
                f"- recovered: {comparison.get('recovered_cases')}",
                f"- regressions: {comparison.get('regressions')}",
                f"- wrong confident eliminated: {comparison.get('wrong_confident_eliminated')}",
                f"- vector regressions: {comparison.get('vector_regressions')}",
                "",
            ]
        )
    return "\n".join(lines) + "\n"


def run_metamorphic(
    *,
    out_dir=DEFAULT_OUT,
    seed=BASE_SEED,
    extractor=None,
    write=True,
    phase1_before=None,
    phase1_after=None,
):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    generated = generate_variation_files(out_dir, seed=seed)
    rows, manifest = evaluate_metamorphic(
        generated["manifest_path"], out_dir, extractor=extractor
    )
    summary = summarize_metamorphic(rows)
    negative = evaluate_negative_probes(
        extractor=extractor, write_dir=out_dir if write else None
    )
    result = {
        "schema": "scopesense.metamorphic_results/1",
        "base_seed": seed,
        "variation_count": generated["variation_count"],
        "manifest_path": str(generated["manifest_path"]),
        "rows": rows,
        "metamorphic": summary,
        "negative_probes": negative,
        "phase1_comparison": None,
    }
    if phase1_before and phase1_after:
        result["phase1_comparison"] = compare_phase1_results(
            phase1_before, phase1_after
        )
    results_path = out_dir / "metamorphic_results.json"
    summary_path = out_dir / "metamorphic_summary.md"
    result["results_path"] = str(results_path)
    result["summary_path"] = str(summary_path)
    if write:
        results_path.write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8"
        )
        summary_path.write_text(_markdown_summary(result), encoding="utf-8")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--seed", type=int, default=BASE_SEED)
    parser.add_argument("--phase1-before", type=Path, default=None)
    parser.add_argument("--phase1-after", type=Path, default=None)
    parser.add_argument(
        "--generate-only",
        action="store_true",
        help="write variation PDFs and manifest without running the importer",
    )
    args = parser.parse_args(argv)
    if args.generate_only:
        generated = generate_variation_files(args.out_dir, seed=args.seed)
        print(
            f"Generated {generated['variation_count']} variations: "
            f"{generated['manifest_path']}"
        )
        return 0
    result = run_metamorphic(
        out_dir=args.out_dir,
        seed=args.seed,
        phase1_before=args.phase1_before,
        phase1_after=args.phase1_after,
    )
    summary = result["metamorphic"]
    print(
        f"metamorphic: variations={summary['variations']} "
        f"captured={summary['captured']} exact={summary['strict_exact_count']} "
        f"abstained={summary['abstained']} wrong_confident={summary['wrong_confident_count']} "
        f"mean_s={summary['mean_seconds']} categories={summary['error_categories']}"
    )
    negative = result["negative_probes"]
    print(
        f"negative_probes: probes={negative['probes']} "
        f"false_positives={negative['false_positives']} abstained={negative['abstained']}"
    )
    comparison = result.get("phase1_comparison")
    if comparison:
        print(
            f"phase1 targets_met={comparison['targets_met']} "
            f"targets={comparison['targets']} regressions={len(comparison['regressions'])} "
            f"wrong_confident_after={comparison['wrong_confident_after']}"
        )
    if result.get("results_path"):
        print(f"Wrote {result['results_path']} and {result['summary_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

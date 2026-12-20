"""Reproducible offline benchmark for the ScopeSense handout importer.

The harness evaluates the pure offline importer (``lab.local_import.local_handout``)
against two deliberately separate datasets:

* ``development``: the local PDF reference cases used by ``tools.eval_circuits``.
* ``synthetic``: deterministic diagrams drawn independently with reportlab/Pillow
  whose ground-truth connectivity is declared in the generator, never inferred by
  the extractor or the product renderer.

Results, generated PDFs, seeds and machine-readable JSON are written under the
supplied output directory (``tmp/night_bench`` by default, which is git-ignored).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import statistics
import sys
import time
from collections import Counter
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEV_REFERENCES = ROOT / "docs/circuit_reference/cases.json"
DEFAULT_PDF_ROOT = ROOT / "tmp/input"
DEFAULT_OUT = ROOT / "tmp/night_bench"
DEFAULT_EXTRA = ROOT / "tmp/input/extra"

SCHEMA_RESULTS = "scopesense.night_bench/1"
SCHEMA_BASELINE = "scopesense.night_bench.baseline/1"
SCHEMA_SEEDS = "scopesense.night_bench.seeds/1"
BASE_SEED = 20261221
CONFIDENT_THRESHOLD = 0.70
MATCH_PERMUTATION_LIMIT = 5040


class NightBenchError(RuntimeError):
    """A required input is missing or an evaluation set is empty."""


def _seed_for(base_seed: int, name: str) -> int:
    digest = hashlib.sha256(f"{base_seed}:{name}".encode()).digest()
    return int.from_bytes(digest[:4], "big")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_missing_value(value) -> bool:
    return str("" if value is None else value).strip() in ("", "?")


# ---------------------------------------------------------------------------
# Guarded graph comparison (prevents factorial matcher hangs)


def matcher_permutation_risk(reference, candidate) -> dict:
    """Return the largest per-kind assignment space graph_diff would enumerate."""
    ref_comps = [c for c in (reference.get("components") or []) if isinstance(c, dict)]
    cand_comps = [c for c in (candidate.get("components") or []) if isinstance(c, dict)]
    kinds = sorted({c.get("kind") for c in ref_comps} | {c.get("kind") for c in cand_comps})
    per_kind = {}
    largest = 1
    for kind in kinds:
        r = sum(1 for c in ref_comps if c.get("kind") == kind)
        if not r:
            continue
        c = sum(1 for x in cand_comps if x.get("kind") == kind)
        permutations_count = math.perm(max(r, c), r)
        per_kind[str(kind)] = permutations_count
        largest = max(largest, permutations_count)
    return {"largest": largest, "per_kind": per_kind}


def _conservative_matcher_report(reference, candidate, reason: str) -> dict:
    ref_comps = [c for c in (reference.get("components") or []) if isinstance(c, dict)]
    cand_comps = [c for c in (candidate.get("components") or []) if isinstance(c, dict)]
    ref_pins = sum(len(c.get("pins") or []) for c in ref_comps)
    ref_nets = {
        str(pin.get("net")).strip()
        for comp in ref_comps
        for pin in comp.get("pins") or []
        if pin.get("net") is not None and str(pin.get("net")).strip()
    }
    warning = {
        "code": "matcher_guard",
        "severity": "warning",
        "color": "yellow",
        "component": "*",
        "pin": None,
        "expected": None,
        "actual": None,
        "message": f"Combinatorial graph matcher skipped: {reason}.",
    }
    return {
        "exact": False,
        "matcher_guard": True,
        "mapping": {},
        "net_mapping": {},
        "component_matched": 0,
        "component_expected": len(ref_comps),
        "component_found": len(cand_comps),
        "component_precision": 0.0,
        "component_recall": 0.0,
        "component_f1": 0.0,
        "pin_matches": 0,
        "pin_total": ref_pins,
        "pin_accuracy": 0.0,
        "net_matches": 0,
        "net_total": len(ref_nets),
        "net_accuracy": 0.0,
        "warnings": [warning],
    }


def safe_compare_graphs(reference, candidate, *, limit: int = MATCH_PERMUTATION_LIMIT):
    """Call graph_diff unless its per-kind permutation list would explode."""
    risk = matcher_permutation_risk(reference, candidate)
    if risk["largest"] > limit:
        return _conservative_matcher_report(
            reference,
            candidate,
            f"per-kind permutations {risk['largest']} exceed {limit}",
        )
    import lab.graph_diff as graph_diff

    return graph_diff.compare_graphs(reference, candidate)


@contextmanager
def strict_figure_matching():
    """Keep figure identity strict: never reuse a lone circuit for another figure."""
    from tools import eval_circuits

    original = eval_circuits._candidate_for

    def strict(case, circuits):
        page = int(case.get("page") or 1)
        candidates = [
            circuit
            for circuit in circuits
            if isinstance(circuit, dict) and int(circuit.get("page") or 0) == page
        ]
        figure = case.get("figure")
        if figure:
            token = eval_circuits.figure_token(figure)
            matching = [
                circuit
                for circuit in candidates
                if eval_circuits.figure_token(circuit.get("figure")) == token
            ]
            if len(matching) == 1:
                return matching[0]
            if matching:
                candidates = matching
            else:
                return None
        elif len(candidates) == 1:
            return candidates[0]
        if not candidates:
            return None
        reference = case.get("reference_graph") or {}
        best = None
        for circuit in candidates:
            graph = circuit.get("graph") or eval_circuits.graph_from_netlist(
                circuit.get("netlist")
            )
            score = eval_circuits._component_score(reference, graph)
            if best is None or score > best[0]:
                best = (score, circuit)
        return best[1] if best else None

    eval_circuits._candidate_for = strict
    try:
        yield strict
    finally:
        eval_circuits._candidate_for = original


@contextmanager
def guarded_graph_matcher(limit: int = MATCH_PERMUTATION_LIMIT):
    """Temporarily guard every lab.graph_diff.compare_graphs call in this process."""
    import lab.graph_diff as graph_diff

    original = graph_diff.compare_graphs

    def guarded(reference, candidate, **kwargs):
        risk = matcher_permutation_risk(reference, candidate)
        if risk["largest"] > limit:
            return _conservative_matcher_report(
                reference,
                candidate,
                f"per-kind permutations {risk['largest']} exceed {limit}",
            )
        return original(reference, candidate, **kwargs)

    graph_diff.compare_graphs = guarded
    try:
        yield guarded
    finally:
        graph_diff.compare_graphs = original


# ---------------------------------------------------------------------------
# Independent synthetic schematic generator (reportlab + Pillow)


class _DrawingStyle:
    def __init__(
        self,
        name: str,
        resistor: str,
        color,
        width: float,
        font: str,
        font_size: float,
        mirror: bool = False,
    ):
        self.name = name
        self.resistor = resistor
        self.color = color
        self.width = width
        self.font = font
        self.font_size = font_size
        self.mirror = mirror


def _make_style(name: str) -> _DrawingStyle:
    from reportlab.lib.colors import Color, black

    presets = {
        "ansi_black": dict(
            resistor="zigzag", color=black, width=1.0, font="Helvetica", font_size=9
        ),
        "iec_blue": dict(
            resistor="box",
            color=Color(0.0, 0.18, 0.55),
            width=1.4,
            font="Helvetica",
            font_size=9,
        ),
        "thin_mono": dict(
            resistor="zigzag", color=black, width=0.85, font="Times-Roman", font_size=9
        ),
    }
    if name not in presets:
        raise ValueError(f"Unknown drawing style {name!r}")
    return _DrawingStyle(name=name, **presets[name])


class _Figure:
    """Small independent reportlab drawing builder with declared connectivity."""

    def __init__(self, canvas, style: _DrawingStyle, ox: float = 0.0, oy: float = 0.0):
        self.canvas = canvas
        self.style = style
        self.ox = ox
        self.oy = oy
        self.components: list[dict] = []

    def _xy(self, x, y):
        return self.ox + x, self.oy + y

    def line(self, x1, y1, x2, y2):
        self.canvas.setStrokeColor(self.style.color)
        self.canvas.setLineWidth(self.style.width)
        a = self._xy(x1, y1)
        b = self._xy(x2, y2)
        self.canvas.line(a[0], a[1], b[0], b[1])

    def polyline(self, points):
        self.canvas.setStrokeColor(self.style.color)
        self.canvas.setLineWidth(self.style.width)
        pts = [self._xy(x, y) for x, y in points]
        path = self.canvas.beginPath()
        path.moveTo(*pts[0])
        for point in pts[1:]:
            path.lineTo(*point)
        self.canvas.drawPath(path, stroke=1, fill=0)

    def closed_path(self, points, *, stroke=1, fill=0):
        self.canvas.setStrokeColor(self.style.color)
        if fill:
            self.canvas.setFillColor(self.style.color)
        self.canvas.setLineWidth(self.style.width)
        pts = [self._xy(x, y) for x, y in points]
        path = self.canvas.beginPath()
        path.moveTo(*pts[0])
        for point in pts[1:]:
            path.lineTo(*point)
        path.close()
        self.canvas.drawPath(path, stroke=stroke, fill=fill)

    def rect(self, x0, y0, x1, y1):
        self.canvas.setStrokeColor(self.style.color)
        self.canvas.setLineWidth(self.style.width)
        a = self._xy(x0, y0)
        self.canvas.rect(a[0], a[1], x1 - x0, y1 - y0, stroke=1, fill=0)

    def circle(self, x, y, radius):
        self.canvas.setStrokeColor(self.style.color)
        self.canvas.setLineWidth(self.style.width)
        a = self._xy(x, y)
        self.canvas.circle(a[0], a[1], radius, stroke=1, fill=0)

    def white_fill_circle(self, x, y, radius):
        self.canvas.setFillColorRGB(1, 1, 1)
        a = self._xy(x, y)
        self.canvas.circle(a[0], a[1], radius, stroke=0, fill=1)
        self.canvas.setFillColor(self.style.color)

    def filled_circle(self, x, y, radius):
        self.canvas.setFillColor(self.style.color)
        a = self._xy(x, y)
        self.canvas.circle(a[0], a[1], radius, stroke=0, fill=1)

    def dot(self, x, y):
        self.filled_circle(x, y, 2.0)

    def text(self, text, x, y, *, size=None):
        self.canvas.setFillColor(self.style.color)
        self.canvas.setFont(self.style.font, size or self.style.font_size)
        a = self._xy(x, y)
        self.canvas.drawString(a[0], a[1], str(text))

    def wire(self, points):
        for a, b in zip(points, points[1:]):
            self.line(a[0], a[1], b[0], b[1])

    def ground(self, x, y):
        self.line(x - 10, y, x + 10, y)
        self.line(x - 6, y - 2, x + 6, y - 2)
        self.line(x - 3, y - 4, x + 3, y - 4)
        return (x, y)

    def port(self, endpoint, label="Vout"):
        self.text(label, endpoint[0] - 14, endpoint[1] + 4)

    def _value_text(self, value):
        return value is not None and str(value).strip() not in ("", "?")

    def resistor(
        self,
        cid,
        value,
        x,
        y,
        orient="h",
        nets=("a", "b"),
        mirror=False,
    ):
        if orient == "h":
            pin_a, pin_b = (x - 13, y), (x + 13, y)
            box = (x - 13, y - 4, x + 13, y + 4)
        else:
            pin_a, pin_b = (x, y - 13), (x, y + 13)
            box = (x - 4, y - 13, x + 4, y + 13)
        if self.style.resistor == "box":
            self.rect(*box)
        else:
            flop = self.style.mirror != bool(mirror)
            dy = -1 if flop else 1
            if orient == "h":
                points = [
                    (x - 13, y),
                    (x - 7.8, y + 5 * dy),
                    (x - 2.6, y - 5 * dy),
                    (x + 2.6, y + 5 * dy),
                    (x + 7.8, y - 5 * dy),
                    (x + 13, y),
                ]
            else:
                points = [
                    (x, y - 13),
                    (x + 5 * dy, y - 7.8),
                    (x - 5 * dy, y - 2.6),
                    (x + 5 * dy, y + 2.6),
                    (x - 5 * dy, y + 7.8),
                    (x, y + 13),
                ]
            self.polyline(points)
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
            self.text(cid, x0, y1 + 6)
            if self._value_text(value):
                self.text(value, x0, y0 - 13)
        else:
            self.text(cid, x1 + 6, (y0 + y1) / 2 + 2)
            if self._value_text(value):
                self.text(value, x1 + 6, (y0 + y1) / 2 - 10)
        return pin_a, pin_b

    def capacitor(self, cid, value, x, y, orient="h", nets=("a", "b")):
        if orient == "h":
            pin_a, pin_b = (x - 1.5, y), (x + 1.5, y)
            self.line(x - 1.5, y - 7, x - 1.5, y + 7)
            self.line(x + 1.5, y - 7, x + 1.5, y + 7)
            self.text(cid, x - 8, y + 12)
            if self._value_text(value):
                self.text(value, x - 8, y - 18)
        else:
            pin_a, pin_b = (x, y + 1.5), (x, y - 1.5)
            self.line(x - 7, y - 1.5, x + 7, y - 1.5)
            self.line(x - 7, y + 1.5, x + 7, y + 1.5)
            self.text(cid, x + 12, y + 2)
            if self._value_text(value):
                self.text(value, x + 12, y - 10)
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
        radius = 10.0
        self.white_fill_circle(x, y, radius)
        self.circle(x, y, radius)
        small = max(6, self.style.font_size - 2)
        if orient == "v":
            pin_a, pin_b = (x, y + radius), (x, y - radius)
            self.text("+", x - 3, y + 2, size=small)
            self.text("-", x - 3, y - 8, size=small)
            self.text(f"{value}V", x + 14, y + 2)
            self.text(cid, x + 14, y - 10)
        else:
            pin_a, pin_b = (x - radius, y), (x + radius, y)
            self.text("+", x - 16, y - 3, size=small)
            self.text("-", x + 10, y - 3, size=small)
            self.text(f"{value}V", x - 8, y + 13)
            self.text(cid, x - 8, y - 20)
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

    def bjt(self, cid, x, y, nets, model="QNPN"):
        self.line(x, y - 8, x, y + 8)
        self.line(x, y, x - 12, y)
        self.polyline([(x, y + 4), (x + 8, y + 7), (x + 8, y + 15)])
        self.polyline([(x, y - 4), (x + 8, y - 7), (x + 8, y - 15)])
        self.closed_path(
            [(x + 5, y - 7), (x + 8, y - 5), (x + 5, y - 3)],
            stroke=0,
            fill=1,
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
        self.text(cid, x + 12, y + 10)
        return pins

    def opamp(self, cid, x, y, nets, plus_top=True):
        self.closed_path([(x, y - 14), (x, y + 14), (x + 26, y)])
        sx = x + 6
        plus_y = y + 6 if plus_top else y - 6
        minus_y = y - 6 if plus_top else y + 6
        self.line(sx - 1.5, plus_y, sx + 1.5, plus_y)
        self.line(sx, plus_y - 1.5, sx, plus_y + 1.5)
        self.line(sx - 1.5, minus_y, sx + 1.5, minus_y)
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
        self.text(cid, x + 2, y + 18)
        return plus_pt, minus_pt, out

    def diode(self, cid, x, y, orient="h", nets=("a", "b")):

        def point(dx, dy):
            if orient == "h":
                return (x + dx, y + dy)
            return (x + dy, y + dx)

        base_a, base_b = point(-4, -6), point(-4, 6)
        apex = point(4, 0)
        bar_a, bar_b = point(4, -7), point(4, 7)
        self.closed_path([base_a, base_b, apex])
        self.line(*bar_a, *bar_b)
        pin_a, pin_b = point(-4, 0), point(4, 0)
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
        self.text(cid, x - 8, y + 12)
        return pin_a, pin_b


def layout_rc_lp_ansi(f: _Figure):
    va, vb = f.source("V1", "5", 30, 90, "v", ("in", "0"))
    g1 = f.ground(30, 60)
    f.wire([vb, g1])
    ra, rb = f.resistor("R1", "1k", 120, 130, "h", ("in", "out"))
    f.wire([va, (30, 130), ra])
    ca, cb = f.capacitor("C1", "100n", 190, 95, "v", ("out", "0"))
    f.wire([rb, (190, 130), ca])
    g2 = f.ground(190, 60)
    f.wire([cb, g2])
    f.wire([(190, 130), (230, 130)])
    f.port((230, 130))


def layout_rc_hp_iec_blue(f: _Figure):
    va, vb = f.source("V1", "5", 30, 90, "v", ("in", "0"))
    g1 = f.ground(30, 60)
    f.wire([vb, g1])
    ca, cb = f.capacitor("C1", "2.2u", 110, 130, "h", ("in", "out"))
    f.wire([va, (30, 130), ca])
    ra, rb = f.resistor("R1", "10k", 180, 95, "v", ("0", "out"))
    f.wire([cb, (180, 130), rb])
    g2 = f.ground(180, 62)
    f.wire([ra, g2])
    f.wire([(180, 130), (220, 130)])
    f.port((220, 130))


def layout_divider_mirrored(f: _Figure):
    va, vb = f.source("V1", "5", 30, 95, "v", ("in", "0"))
    g1 = f.ground(30, 65)
    f.wire([vb, g1])
    r1a, r1b = f.resistor("R1", "47k", 120, 130, "v", ("mid", "in"))
    f.wire([va, (30, 155), (120, 155), r1b])
    r2a, r2b = f.resistor("R2", "12k", 120, 70, "v", ("0", "mid"), mirror=True)
    f.wire([r1a, r2b])
    g2 = f.ground(120, 38)
    f.wire([r2a, g2])
    f.wire([(120, 100), (155, 100)])
    f.port((155, 100))


def layout_parallel_caps_renamed(f: _Figure):
    va, vb = f.source("V1", "5", 30, 95, "v", ("node_alpha", "0"))
    g1 = f.ground(30, 65)
    f.wire([vb, g1])
    ra, rb = f.resistor("RIN", "2.2k", 115, 130, "h", ("node_alpha", "node_beta"))
    f.wire([va, (30, 130), ra])
    c1a, c1b = f.capacitor("CX1", "10n", 190, 95, "v", ("node_beta", "0"))
    f.wire([rb, (190, 130), c1a])
    g2 = f.ground(190, 60)
    f.wire([c1b, g2])
    c2a, c2b = f.capacitor("CX2", "47n", 245, 130, "h", ("node_beta", "0"))
    f.wire([(190, 130), c2a])
    g3 = f.ground(270, 70)
    f.wire([c2b, (270, 130), g3])
    f.wire([(150, 130), (150, 155)])
    f.port((150, 155))


def layout_opamp_inverting(f: _Figure):
    va, vb = f.source("V1", "5", 30, 80, "v", ("in", "0"))
    g1 = f.ground(30, 50)
    f.wire([vb, g1])
    r1a, r1b = f.resistor("R1", "10k", 100, 110, "h", ("in", "sum"))
    f.wire([va, (30, 110), r1a])
    r2a, r2b = f.resistor("R2", "10k", 160, 160, "h", ("sum", "out"))
    plus, minus, out = f.opamp(
        "E1", 190, 110, {"plus": "0", "minus": "sum", "out": "out"}, plus_top=False
    )
    f.wire([r1b, (160, 110), (160, 117), minus])
    g2 = f.ground(160, 75)
    f.wire([plus, (160, 103), g2])
    f.wire([r2a, (140, 160), (140, 117), (160, 117)])
    f.wire([out, (240, 110), (240, 160), r2b])
    f.wire([(240, 110), (270, 110)])
    f.port((270, 110))


def layout_opamp_noninverting(f: _Figure):
    va, vb = f.source("V1", "5", 30, 75, "v", ("in", "0"))
    g1 = f.ground(30, 45)
    f.wire([vb, g1])
    plus, minus, out = f.opamp(
        "E1", 190, 120, {"plus": "in", "minus": "fb", "out": "out"}, plus_top=True
    )
    f.wire([va, (30, 127), plus])
    r1a, r1b = f.resistor("R1", "10k", 100, 65, "v", ("0", "fb"))
    g2 = f.ground(100, 28)
    f.wire([r1a, g2])
    r2a, r2b = f.resistor("R2", "20k", 155, 85, "h", ("fb", "out"))
    f.wire([minus, (100, 113)])
    f.wire([r1b, (100, 113)])
    f.wire([r2a, (100, 85)])
    f.wire([out, (240, 120), (240, 85), r2b])
    f.wire([(240, 120), (270, 120)])
    f.port((270, 120))


def layout_bjt_common_emitter(f: _Figure):
    va, vb = f.source("V1", "5", 30, 90, "v", ("vcc", "0"))
    g1 = f.ground(30, 58)
    f.wire([vb, g1])
    f.wire([va, (30, 180), (195, 180)])
    rba, rbb = f.resistor("RB", "100k", 105, 160, "h", ("vcc", "base"))
    f.wire([rba, (70, 160), (70, 180)])
    q = f.bjt("Q1", 170, 100, {"c": "collector", "b": "base", "e": "0"})
    f.wire([rbb, (145, 160), (145, 100), q["b"]])
    rca, rcb = f.resistor("RC", "2k", 220, 140, "h", ("vcc", "collector"))
    f.wire([rca, (195, 140), (195, 180)])
    f.wire([rcb, (250, 140), (250, 115), q["c"]])
    g2 = f.ground(178, 45)
    f.wire([q["e"], g2])
    f.wire([(250, 130), (280, 130)])
    f.port((280, 130))


def layout_bjt_common_collector(f: _Figure):
    va, vb = f.source("V1", "5", 30, 90, "v", ("vcc", "0"))
    g1 = f.ground(30, 58)
    f.wire([vb, g1])
    q = f.bjt("Q1", 170, 100, {"c": "vcc", "b": "base", "e": "emit"})
    f.wire([va, (30, 175), (178, 175), q["c"]])
    rba, rbb = f.resistor("RB", "47k", 100, 145, "h", ("vcc", "base"))
    f.wire([rba, (70, 145), (70, 175)])
    f.wire([rbb, (135, 145), (135, 100), q["b"]])
    rea, reb = f.resistor("RE", "1k", 230, 72, "v", ("0", "emit"), mirror=True)
    f.wire([q["e"], (210, 85), (210, 105), (230, 105), reb])
    g2 = f.ground(230, 38)
    f.wire([rea, g2])
    f.wire([(195, 85), (195, 120), (215, 120)])
    f.port((215, 120))


def layout_crossing_no_dot(f: _Figure):
    va, vb = f.source("V1", "5", 30, 90, "v", ("in", "0"))
    g1 = f.ground(30, 58)
    f.wire([vb, g1])
    r1a, r1b = f.resistor("R1", "1k", 100, 120, "h", ("in", "mid"))
    f.wire([va, (30, 120), r1a])
    r2a, r2b = f.resistor("R2", "2k", 180, 120, "h", ("mid", "b"))
    f.wire([r1b, r2a])
    r3a, r3b = f.resistor("R3", "3k", 180, 170, "h", ("b", "0"))
    f.wire([r2b, (193, 80), (150, 80), (150, 170), r3a])
    g2 = f.ground(220, 145)
    f.wire([r3b, (220, 170), g2])
    f.wire([(130, 120), (130, 100)])
    f.port((130, 100))


def layout_junction_dot(f: _Figure):
    va, vb = f.source("V1", "5", 30, 90, "v", ("in", "0"))
    g1 = f.ground(30, 58)
    f.wire([vb, g1])
    r1a, r1b = f.resistor("R1", "1k", 100, 120, "h", ("in", "out"))
    f.wire([va, (30, 120), r1a])
    r2a, r2b = f.resistor("R2", "2k", 200, 70, "v", ("0", "out"))
    f.wire([r1b, (200, 120), r2b])
    r3a, r3b = f.resistor("R3", "3k", 150, 60, "v", ("0", "out"))
    g3 = f.ground(150, 25)
    f.wire([r3a, g3])
    f.wire([r3b, (150, 150)])
    f.dot(150, 120)
    g2 = f.ground(200, 35)
    f.wire([r2a, g2])
    f.wire([(130, 120), (130, 150)])
    f.port((130, 150))


def layout_missing_values(f: _Figure):
    va, vb = f.source("V1", "5", 30, 90, "v", ("in", "0"))
    g1 = f.ground(30, 60)
    f.wire([vb, g1])
    ra, rb = f.resistor("R1", "?", 120, 130, "h", ("in", "out"))
    f.wire([va, (30, 130), ra])
    ca, cb = f.capacitor("C1", "?", 190, 95, "v", ("out", "0"))
    f.wire([rb, (190, 130), ca])
    g2 = f.ground(190, 60)
    f.wire([cb, g2])
    f.wire([(190, 130), (230, 130)])
    f.port((230, 130))


def layout_diode_rectifier(f: _Figure):
    va, vb = f.source("V1", "5", 30, 90, "v", ("in", "0"))
    g1 = f.ground(30, 58)
    f.wire([vb, g1])
    ra, rb = f.resistor("R1", "1k", 100, 130, "h", ("in", "out"))
    f.wire([va, (30, 130), ra])
    da, db = f.diode("D1", 180, 130, "h", ("out", "0"))
    f.wire([rb, da])
    g2 = f.ground(220, 60)
    f.wire([db, (220, 130), g2])
    f.wire([(140, 130), (140, 160)])
    f.port((140, 160))


LAYOUTS = {
    "rc_lp_ansi": layout_rc_lp_ansi,
    "rc_hp_iec_blue": layout_rc_hp_iec_blue,
    "divider_mirrored": layout_divider_mirrored,
    "parallel_caps_renamed": layout_parallel_caps_renamed,
    "opamp_inverting": layout_opamp_inverting,
    "opamp_noninverting": layout_opamp_noninverting,
    "bjt_common_emitter": layout_bjt_common_emitter,
    "bjt_common_collector": layout_bjt_common_collector,
    "crossing_no_dot": layout_crossing_no_dot,
    "junction_dot": layout_junction_dot,
    "missing_values": layout_missing_values,
    "diode_rectifier": layout_diode_rectifier,
}

PRINTED_NETLIST_COMPONENTS = [
    {
        "id": "V1",
        "kind": "V",
        "value": "5",
        "pins": [{"name": "a", "net": "in"}, {"name": "b", "net": "0"}],
    },
    {
        "id": "R1",
        "kind": "R",
        "value": "1k",
        "pins": [{"name": "a", "net": "in"}, {"name": "b", "net": "out"}],
    },
    {
        "id": "C1",
        "kind": "C",
        "value": "100n",
        "pins": [{"name": "a", "net": "out"}, {"name": "b", "net": "0"}],
    },
]

# Declarative synthetic case/document specs.  Ground truth comes from the
# declared component nets above, never from the importer's output.
SYNTHETIC_CASES = [
    {
        "id": "rc_lp_ansi",
        "document": "rc_lp_ansi",
        "layout": "rc_lp_ansi",
        "style": "ansi_black",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "ansi_zigzag", "rc_lowpass", "port_label"],
    },
    {
        "id": "rc_hp_iec_blue",
        "document": "rc_hp_iec_blue",
        "layout": "rc_hp_iec_blue",
        "style": "iec_blue",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "iec_box_blue", "rc_highpass", "rotated_passives"],
    },
    {
        "id": "divider_mirrored",
        "document": "divider_mirrored",
        "layout": "divider_mirrored",
        "style": "thin_mono",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "thin_mono", "mirrored_passives", "rotated_passives"],
    },
    {
        "id": "parallel_caps_renamed",
        "document": "parallel_caps_renamed",
        "layout": "parallel_caps_renamed",
        "style": "ansi_black",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "renamed_nodes", "renamed_designators", "parallel_caps"],
    },
    {
        "id": "opamp_inverting",
        "document": "opamp_inverting",
        "layout": "opamp_inverting",
        "style": "ansi_black",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "opamp", "opamp_polarity_inverting", "ansi_zigzag"],
    },
    {
        "id": "opamp_noninverting",
        "document": "opamp_noninverting",
        "layout": "opamp_noninverting",
        "style": "ansi_black",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "opamp", "opamp_polarity_noninverting", "ansi_zigzag"],
    },
    {
        "id": "bjt_common_emitter",
        "document": "bjt_common_emitter",
        "layout": "bjt_common_emitter",
        "style": "ansi_black",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "bjt", "common_emitter", "ansi_zigzag"],
    },
    {
        "id": "bjt_common_collector",
        "document": "bjt_common_collector",
        "layout": "bjt_common_collector",
        "style": "ansi_black",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "bjt", "common_collector", "ansi_zigzag"],
    },
    {
        "id": "crossing_no_dot",
        "document": "crossing_no_dot",
        "layout": "crossing_no_dot",
        "style": "ansi_black",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "crossing_bare", "dots_absent"],
    },
    {
        "id": "junction_dot",
        "document": "junction_dot",
        "layout": "junction_dot",
        "style": "ansi_black",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "crossing_dot", "junction_dot"],
    },
    {
        "id": "missing_values",
        "document": "missing_values",
        "layout": "missing_values",
        "style": "thin_mono",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "missing_values", "thin_mono"],
    },
    {
        "id": "box_resistor_horizontal_rc",
        "document": "box_resistor_horizontal_rc",
        "layout": "rc_lp_ansi",
        "style": "iec_blue",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "iec_box_blue", "horizontal_box_style_probe"],
    },
    {
        "id": "diode_rectifier",
        "document": "diode_rectifier",
        "layout": "diode_rectifier",
        "style": "ansi_black",
        "page": 1,
        "figure": "Figure 1",
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "diode", "diode_polarity", "ansi_zigzag"],
    },
    {
        "id": "printed_netlist_rc",
        "document": "printed_netlist_rc",
        "layout": "printed_netlist_rc",
        "style": None,
        "page": 1,
        "figure": "Printed netlist",
        "group": "vector",
        "perturbation": "none",
        "features": ["printed_netlist", "literal_rows"],
    },
    {
        "id": "multi_figure_p1_fig1",
        "document": "multi_figure",
        "layout": "rc_lp_ansi",
        "style": "ansi_black",
        "page": 1,
        "figure": "Figure 1",
        "origin": (40, 205),
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "multiple_figures", "rc_lowpass"],
    },
    {
        "id": "multi_figure_p1_fig2",
        "document": "multi_figure",
        "layout": "divider_mirrored",
        "style": "thin_mono",
        "page": 1,
        "figure": "Figure 2",
        "origin": (60, 25),
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "multiple_figures", "mirrored_passives"],
    },
    {
        "id": "multi_figure_p2_fig1",
        "document": "multi_figure",
        "layout": "opamp_inverting",
        "style": "thin_mono",
        "page": 2,
        "figure": "Figure 1",
        "origin": (70, 55),
        "group": "vector",
        "perturbation": "none",
        "features": ["vector", "multiple_figures", "opamp_polarity_inverting"],
    },
    {
        "id": "raster_clean_rc_lp",
        "document": "raster_clean_rc_lp",
        "layout": "rc_lp_ansi",
        "style": "ansi_black",
        "page": 1,
        "figure": "Figure 1",
        "group": "raster",
        "perturbation": "clean",
        "features": ["raster", "perturbation_clean", "rc_lowpass"],
    },
    {
        "id": "raster_blur_opamp",
        "document": "raster_blur_opamp",
        "layout": "opamp_inverting",
        "style": "iec_blue",
        "page": 1,
        "figure": "Figure 1",
        "group": "raster",
        "perturbation": "blur",
        "features": ["raster", "perturbation_blur", "opamp"],
    },
    {
        "id": "raster_noise_divider",
        "document": "raster_noise_divider",
        "layout": "divider_mirrored",
        "style": "thin_mono",
        "page": 1,
        "figure": "Figure 1",
        "group": "raster",
        "perturbation": "noise",
        "features": ["raster", "perturbation_noise", "mirrored_passives"],
    },
    {
        "id": "raster_blur_noise_rc_hp",
        "document": "raster_blur_noise_rc_hp",
        "layout": "rc_hp_iec_blue",
        "style": "iec_blue",
        "page": 1,
        "figure": "Figure 1",
        "group": "raster",
        "perturbation": "blur_noise",
        "features": ["raster", "perturbation_blur_noise", "rotated_passives"],
    },
]

SINGLE_PAGE_SIZE = (480, 320)
MULTI_PAGE_SIZE = (520, 430)
PRINTED_PAGE_SIZE = (320, 190)


def _reference_graph(components: list[dict], page: int, figure_id: str) -> dict:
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


def _pdf_bytes_from_canvas(width: int, height: int, draw, *, pages: int = 1) -> bytes:
    from reportlab.pdfgen import canvas as rl_canvas

    buffer = io.BytesIO()
    pdf = rl_canvas.Canvas(buffer, pagesize=(width, height), invariant=1)
    for page_index in range(pages):
        draw(pdf, page_index)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _draw_vector_document(doc_cases: list[dict], *, is_multi: bool) -> tuple[bytes, dict]:
    width, height = MULTI_PAGE_SIZE if is_multi else SINGLE_PAGE_SIZE
    pages = sorted({int(case["page"]) for case in doc_cases})
    components_by_case = {}

    def draw(pdf, page_index):
        page_number = pages[page_index] if page_index < len(pages) else pages[-1]
        for case in [c for c in doc_cases if int(c["page"]) == page_number]:
            if case["layout"] == "printed_netlist_rc":
                pdf.setFont("Helvetica", 11)
                lines = ["V1 in 0 5", "R1 in out 1k", "C1 out 0 100n"]
                for index, line in enumerate(lines):
                    pdf.drawString(40, 140 - index * 20, line)
                components_by_case[case["id"]] = PRINTED_NETLIST_COMPONENTS
                continue
            style = _make_style(case["style"])
            ox, oy = case.get("origin", (70, 55))
            figure = _Figure(pdf, style, ox, oy)
            LAYOUTS[case["layout"]](figure)
            components_by_case[case["id"]] = figure.components

    pages_count = len(pages) if pages else 1
    if any(case["layout"] == "printed_netlist_rc" for case in doc_cases):
        width, height = PRINTED_PAGE_SIZE
    data = _pdf_bytes_from_canvas(width, height, draw, pages=pages_count)
    return data, components_by_case


def _perturb_image(image, perturbation: str, seed: int):
    import numpy as np
    from PIL import Image, ImageFilter

    if perturbation == "clean":
        return image
    rng = np.random.default_rng(seed)
    result = image
    if perturbation in ("blur", "blur_noise"):
        result = result.filter(ImageFilter.GaussianBlur(radius=0.7))
    if perturbation in ("noise", "blur_noise"):
        array = np.asarray(result, dtype=np.float32)
        noise = rng.normal(0.0, 5.0, size=array.shape)
        array = np.clip(array + noise, 0, 255).astype(np.uint8)
        result = Image.fromarray(array)
    return result


def _rasterize_pdf(vector_bytes: bytes, perturbation: str, seed: int) -> tuple[bytes, tuple[int, int]]:
    import pypdfium2 as pdfium
    from PIL import Image
    from reportlab.lib.utils import ImageReader

    with pdfium.PdfDocument(vector_bytes) as document:
        page = document[0]
        width_pt, height_pt = page.get_size()
        image = page.render(scale=2.0).to_pil().convert("RGB")
    image = _perturb_image(image, perturbation, seed)
    if not isinstance(image, Image.Image):
        image = Image.fromarray(image)
    buffer = io.BytesIO()
    from reportlab.pdfgen import canvas as rl_canvas

    pdf = rl_canvas.Canvas(
        buffer, pagesize=(width_pt, height_pt), invariant=1
    )
    pdf.drawImage(
        ImageReader(image), 0, 0, width=width_pt, height=height_pt, preserveAspectRatio=False
    )
    pdf.showPage()
    pdf.save()
    return buffer.getvalue(), (int(round(width_pt)), int(round(height_pt)))


def _software_versions() -> dict:
    from importlib import metadata

    versions = {"python": sys.version.split()[0]}
    for name in ("reportlab", "Pillow", "pypdfium2", "numpy"):
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = "unavailable"
    return versions


def generate_synthetic_dataset(out_dir, *, seed: int = BASE_SEED) -> dict:
    """Generate deterministic synthetic PDFs, reference graphs and seed manifest."""
    out_dir = Path(out_dir)
    pdf_dir = out_dir / "synthetic" / "pdfs"
    graph_dir = out_dir / "graphs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    graph_dir.mkdir(parents=True, exist_ok=True)

    documents = list(dict.fromkeys(spec["document"] for spec in SYNTHETIC_CASES))
    case_manifest_entries = []
    seed_documents = []
    seed_cases = []

    for doc_id in documents:
        doc_cases = [spec for spec in SYNTHETIC_CASES if spec["document"] == doc_id]
        doc_cases.sort(key=lambda item: (int(item["page"]), str(item["figure"])))
        is_multi = len(doc_cases) > 1 or len({int(c["page"]) for c in doc_cases}) > 1
        doc_seed = _seed_for(seed, f"doc:{doc_id}")
        perturbation = str(doc_cases[0].get("perturbation", "none"))
        is_raster = doc_cases[0].get("group") == "raster"
        if is_raster:
            base_spec = doc_cases[0]
            vector_bytes, components_by_case = _draw_vector_document([base_spec], is_multi=False)
            perturbation_seed = _seed_for(seed, f"perturb:{doc_id}:{perturbation}")
            pdf_bytes, page_size = _rasterize_pdf(
                vector_bytes, perturbation, perturbation_seed
            )
        else:
            vector_bytes, components_by_case = _draw_vector_document(doc_cases, is_multi=is_multi)
            pdf_bytes = vector_bytes
            perturbation_seed = None
            page_size = (
                PRINTED_PAGE_SIZE
                if any(c["layout"] == "printed_netlist_rc" for c in doc_cases)
                else (MULTI_PAGE_SIZE if is_multi else SINGLE_PAGE_SIZE)
            )
        pdf_path = pdf_dir / f"{doc_id}.pdf"
        pdf_path.write_bytes(pdf_bytes)
        pdf_sha = _sha256(pdf_bytes)
        pdf_rel = pdf_path.relative_to(out_dir).as_posix()
        case_ids = []
        for case in doc_cases:
            components = components_by_case.get(case["id"])
            if not components:
                raise NightBenchError(f"Generator produced no components for {case['id']}")
            graph = _reference_graph(
                components,
                int(case["page"]),
                f"page-{case['page']}-{case['figure'].lower().replace(' ', '-')}",
            )
            graph_path = graph_dir / f"{case['id']}.json"
            graph_bytes = (json.dumps(graph, indent=2) + "\n").encode("utf-8")
            graph_path.write_bytes(graph_bytes)
            case_seed = _seed_for(seed, f"case:{case['id']}")
            case_ids.append(case["id"])
            entry = {
                "id": case["id"],
                "title": f"Synthetic {case['layout']} · {case['perturbation']}",
                "dataset": "synthetic",
                "group": case["group"],
                "pdf": pdf_rel,
                "page": int(case["page"]),
                "figure": case["figure"],
                "reference": f"graphs/{case['id']}.json",
                "document": doc_id,
                "layout": case["layout"],
                "style": case["style"],
                "perturbation": perturbation,
                "features": list(case["features"]),
                "seed": case_seed,
            }
            case_manifest_entries.append(entry)
            seed_cases.append(
                {
                    "id": case["id"],
                    "document": doc_id,
                    "page": int(case["page"]),
                    "figure": case["figure"],
                    "layout": case["layout"],
                    "style": case["style"],
                    "style_mirror": bool(_make_style(case["style"]).mirror)
                    if case["style"]
                    else False,
                    "perturbation": perturbation,
                    "features": list(case["features"]),
                    "seed": case_seed,
                    "reference": f"graphs/{case['id']}.json",
                    "reference_sha256": _sha256(graph_bytes),
                }
            )
        seed_documents.append(
            {
                "document": doc_id,
                "pdf": pdf_rel,
                "pdf_sha256": pdf_sha,
                "pages": sorted({int(c["page"]) for c in doc_cases}),
                "page_size": list(page_size),
                "perturbation": perturbation,
                "document_seed": doc_seed,
                "perturbation_seed": perturbation_seed,
                "raster": is_raster,
                "multi_figure": is_multi,
                "cases": case_ids,
            }
        )

    case_manifest = {
        "schema": "scopesense.circuit_reference/1",
        "cases": case_manifest_entries,
    }
    case_manifest_path = out_dir / "case_manifest.json"
    case_manifest_bytes = (json.dumps(case_manifest, indent=2) + "\n").encode("utf-8")
    case_manifest_path.write_bytes(case_manifest_bytes)

    seed_manifest = {
        "schema": SCHEMA_SEEDS,
        "base_seed": seed,
        "generator": {
            "name": "tools.night_bench",
            "version": 1,
            "drawing": "reportlab vector diagrams + Pillow/pypdfium2 raster perturbations",
            "ground_truth": "declared component nets in generator; extractor/renderer not used",
            "deterministic": True,
        },
        "software": _software_versions(),
        "documents": seed_documents,
        "cases": seed_cases,
        "coverage": {
            feature: sorted({case["id"] for case in seed_cases if feature in case["features"]})
            for feature in sorted({f for case in seed_cases for f in case["features"]})
        },
    }
    seed_manifest_path = out_dir / "seed_manifest.json"
    seed_manifest_path.write_text(
        json.dumps(seed_manifest, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )
    return {
        "out_dir": out_dir,
        "case_manifest_path": case_manifest_path,
        "seed_manifest_path": seed_manifest_path,
        "cases_meta": {entry["id"]: entry for entry in case_manifest_entries},
        "documents_meta": seed_documents,
        "seed_manifest": seed_manifest,
        "seed_manifest_sha256": _sha256(seed_manifest_path.read_bytes()),
    }


# ---------------------------------------------------------------------------
# Evaluation


@dataclass
class ExtractionCall:
    pdf_sha: str
    ok: bool
    circuits: list = field(default_factory=list)
    error_type: str = ""
    error_message: str = ""
    seconds: float = 0.0


class RecordingExtractor:
    """Record every extractor call without changing its behaviour or exceptions."""

    def __init__(self, extractor):
        self.extractor = extractor
        self.calls: list[ExtractionCall] = []

    def __call__(self, raw):
        digest = _sha256(raw)
        started = time.perf_counter()
        try:
            result = self.extractor(raw)
        except Exception as exc:
            self.calls.append(
                ExtractionCall(
                    pdf_sha=digest,
                    ok=False,
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                    seconds=time.perf_counter() - started,
                )
            )
            raise
        circuits = result.get("circuits", []) if isinstance(result, dict) else []
        self.calls.append(
            ExtractionCall(
                pdf_sha=digest,
                ok=True,
                circuits=list(circuits),
                seconds=time.perf_counter() - started,
            )
        )
        return result


def _default_extractor():
    from lab.local_import import local_handout

    return local_handout


def _resolve_pdf(case: dict, pdf_root) -> Path:
    path = Path(case.get("pdf") or "")
    if not path.is_absolute():
        path = Path(pdf_root) / path
    return path


def _check_pdfs(cases: list[dict], pdf_root, dataset: str) -> None:
    missing = []
    for case in cases:
        path = _resolve_pdf(case, pdf_root)
        if not path.is_file():
            missing.append(f"{case.get('id')}: {path}")
    if missing:
        raise NightBenchError(
            f"Missing PDF(s) for {dataset} dataset: " + "; ".join(missing[:8])
        )


def _strict_value_metrics(reference: dict, candidate: dict, diff: dict):
    mapping = diff.get("mapping") or {}
    ref_by_id = {c.get("id"): c for c in reference.get("components") or []}
    cand_by_id = {c.get("id"): c for c in candidate.get("components") or []}
    ref_missing_ids = [
        rid for rid, comp in ref_by_id.items() if _is_missing_value(comp.get("value"))
    ]
    missing_expected = len(ref_missing_ids)
    missing_preserved = 0
    fidelity = True
    for rid in ref_missing_ids:
        cid = mapping.get(rid)
        if cid and cid in cand_by_id and _is_missing_value(cand_by_id[cid].get("value")):
            missing_preserved += 1
        else:
            fidelity = False
    if len(mapping) != len(ref_by_id):
        fidelity = False
    for rid, cid in mapping.items():
        ref = ref_by_id.get(rid)
        cand = cand_by_id.get(cid)
        if not ref or not cand:
            fidelity = False
            continue
        if _is_missing_value(ref.get("value")) != _is_missing_value(cand.get("value")):
            fidelity = False
    return bool(diff.get("exact") and fidelity), missing_expected, missing_preserved


def _enrich_row(row: dict, case: dict, call: ExtractionCall, *, dataset: str) -> dict:
    import lab.graph_diff as graph_diff
    from tools import eval_circuits

    reference = case.get("reference_graph") or {}
    row.update(
        {
            "dataset": dataset,
            "document": case.get("document") or case.get("pdf", ""),
            "perturbation": case.get("perturbation", "none"),
            "features": list(case.get("features") or []),
            "pdf_sha": call.pdf_sha,
            "extraction_status": "ok",
            "extraction_error": "",
            "exact_graph": False,
            "strict_exact": False,
            "missing_expected": 0,
            "missing_preserved": 0,
            "value_mismatches": 0,
            "graph_unknowns": 0,
            "graph_warnings": 0,
            "graph_confidence": 0.0,
            "captured_incorrect": False,
            "wrong_confident": False,
            "matcher_guard": False,
        }
    )
    if not call.ok:
        row["extraction_status"] = "error"
        row["extraction_error"] = call.error_message[:300]
        return row
    candidate = eval_circuits._candidate_for(case, call.circuits)
    if candidate is None:
        return row
    graph = candidate.get("graph") or eval_circuits.graph_from_netlist(candidate.get("netlist"))
    if not graph.get("components"):
        return row
    diff = graph_diff.compare_graphs(reference, graph)
    exact = bool(diff.get("exact"))
    strict, missing_expected, missing_preserved = _strict_value_metrics(
        reference, graph, diff
    )
    warnings = diff.get("warnings") or []
    matcher_guard = any(w.get("code") == "matcher_guard" for w in warnings)
    unknowns = len(graph.get("unknowns") or [])
    graph_warnings = len(graph.get("warnings") or [])
    confidence = float(graph.get("confidence") or 0.0)
    review_flags = unknowns + graph_warnings
    captured = bool(row.get("captured"))
    captured_incorrect = captured and not strict
    wrong_confident = bool(
        captured
        and not strict
        and not review_flags
        and confidence >= CONFIDENT_THRESHOLD
    )
    row.update(
        {
            "exact_graph": exact,
            "strict_exact": strict,
            "missing_expected": missing_expected,
            "missing_preserved": missing_preserved,
            "value_mismatches": sum(
                1 for warning in warnings if warning.get("code") == "value_mismatch"
            ),
            "graph_unknowns": unknowns,
            "graph_warnings": graph_warnings,
            "graph_confidence": round(confidence, 4),
            "captured_incorrect": captured_incorrect,
            "wrong_confident": wrong_confident,
            "matcher_guard": matcher_guard,
        }
    )
    return row


def evaluate_dataset(
    dataset: str,
    cases: list[dict],
    pdf_root,
    *,
    extractor=None,
    case_meta: dict | None = None,
    strict_figures: bool = True,
) -> tuple[list[dict], RecordingExtractor, dict]:
    from tools import eval_circuits

    if not cases:
        raise NightBenchError(f"No {dataset} cases selected; refusing to report zero cases.")
    _check_pdfs(cases, pdf_root, dataset)
    recorder = RecordingExtractor(extractor or _default_extractor())
    with ExitStack() as stack:
        stack.enter_context(guarded_graph_matcher())
        if strict_figures:
            stack.enter_context(strict_figure_matching())
        rows = eval_circuits.evaluate_cases(cases, pdf_root=pdf_root, extractor=recorder)
        if len(recorder.calls) != len(rows):
            raise NightBenchError(
                f"Extractor call count {len(recorder.calls)} != row count {len(rows)} "
                f"for {dataset}."
            )
        for row, case, call in zip(rows, cases, recorder.calls, strict=True):
            if row.get("skipped"):
                raise NightBenchError(
                    f"Case {case.get('id')} was skipped despite PDF precheck: {row.get('error')}"
                )
            _enrich_row(row, case, call, dataset=dataset)
    meta = case_meta or {case.get("id"): case for case in cases}
    return rows, recorder, meta


def _ratio(numerator, denominator):
    if not denominator:
        return None
    return round(float(numerator) / float(denominator), 6)


def summarize_rows(rows: list[dict], *, figure_metrics: dict | None = None) -> dict:
    """Aggregate one dataset while retaining every captured/abstained/failed case."""
    count = len(rows)
    if not count:
        return {"status": "unavailable", "reason": "zero evaluated cases", "cases": 0}
    captured = sum(bool(row.get("captured")) for row in rows)
    abstained = sum(bool(row.get("abstained")) for row in rows)
    extraction_errors = sum(row.get("extraction_status") == "error" for row in rows)
    exact_count = sum(bool(row.get("exact_graph")) for row in rows)
    strict_count = sum(bool(row.get("strict_exact")) for row in rows)
    wrong_confident = sum(bool(row.get("wrong_confident")) for row in rows)
    captured_incorrect = sum(bool(row.get("captured_incorrect")) for row in rows)
    matched = sum(int(row.get("component_matched") or 0) for row in rows)
    found = int(sum(int(row.get("components_found") or 0) for row in rows))
    expected = int(sum(int(row.get("components_expected") or 0) for row in rows))
    pin_matches = int(sum(int(row.get("pin_matches") or 0) for row in rows))
    pin_total = int(sum(int(row.get("pin_total") or 0) for row in rows))
    net_matches = int(sum(int(row.get("net_matches") or 0) for row in rows))
    net_total = int(sum(int(row.get("net_total") or 0) for row in rows))
    seconds = [float(row.get("seconds") or 0.0) for row in rows]
    missing_expected = sum(int(row.get("missing_expected") or 0) for row in rows)
    missing_preserved = sum(int(row.get("missing_preserved") or 0) for row in rows)
    value_mismatches = sum(int(row.get("value_mismatches") or 0) for row in rows)
    raw_sim = sum(bool(row.get("simulates")) for row in rows)
    nominal_sim = sum(bool(row.get("simulates_nominal")) for row in rows)
    raw_failures = Counter(
        str(row.get("sim_error") or "unknown") for row in rows if not row.get("simulates")
    )
    nominal_failures = Counter(
        str(row.get("sim_error_nominal") or "unknown")
        for row in rows
        if not row.get("simulates_nominal")
    )
    summary = {
        "status": "ok",
        "cases": count,
        "captured": captured,
        "abstained": abstained,
        "extraction_error_cases": extraction_errors,
        "figure_capture_rate": _ratio(captured, count),
        "abstention_rate": _ratio(abstained, count),
        "figure_precision": figure_metrics.get("figure_precision")
        if figure_metrics
        else None,
        "figure_recall": figure_metrics.get("figure_recall") if figure_metrics else None,
        "components_expected": expected,
        "components_found": found,
        "component_matched": matched,
        "component_precision": _ratio(matched, found) or 0.0,
        "component_recall": _ratio(matched, expected) or 0.0,
        "component_precision_macro": round(
            statistics.mean(float(row.get("component_precision") or 0.0) for row in rows),
            6,
        ),
        "component_recall_macro": round(
            statistics.mean(float(row.get("component_recall") or 0.0) for row in rows),
            6,
        ),
        "component_value_accuracy": _ratio(matched - value_mismatches, matched)
        if matched
        else None,
        "pin_matches": pin_matches,
        "pin_total": pin_total,
        "pin_accuracy": _ratio(pin_matches, pin_total) or 0.0,
        "net_matches": net_matches,
        "net_total": net_total,
        "net_accuracy": _ratio(net_matches, net_total) or 0.0,
        "exact_graph_count": exact_count,
        "exact_graph_rate": _ratio(exact_count, count),
        "strict_exact_count": strict_count,
        "strict_exact_rate": _ratio(strict_count, count),
        "missing_value_expected": missing_expected,
        "missing_value_preserved": missing_preserved,
        "missing_value_preservation_rate": _ratio(
            missing_preserved, missing_expected
        ),
        "wrong_confident_count": wrong_confident,
        "wrong_confident_rate": _ratio(wrong_confident, count),
        "wrong_confident_given_captured_rate": _ratio(wrong_confident, captured),
        "captured_incorrect_count": captured_incorrect,
        "captured_incorrect_rate": _ratio(captured_incorrect, count),
        "simulation_raw_count": raw_sim,
        "simulation_rate_raw": _ratio(raw_sim, count),
        "simulation_nominal_count": nominal_sim,
        "simulation_rate_nominal": _ratio(nominal_sim, count),
        "simulation_raw_failure_reasons": dict(raw_failures.most_common(8)),
        "simulation_nominal_failure_reasons": dict(nominal_failures.most_common(8)),
        "mean_seconds": round(statistics.mean(seconds), 4),
        "median_seconds": round(statistics.median(seconds), 4),
        "max_seconds": round(max(seconds), 4),
        "total_seconds": round(sum(seconds), 4),
    }
    return summary


def compute_figure_metrics(
    cases: list[dict],
    rows: list[dict],
    recorder: RecordingExtractor,
    *,
    dataset: str,
) -> dict:
    """Document/page-level figure precision and recall against exhaustive labels."""
    docs: dict[str, dict] = {}
    for case in cases:
        doc_id = str(case.get("document") or case.get("pdf") or "")
        docs.setdefault(doc_id, {"cases": [], "row_pdf_sha": None})
        docs[doc_id]["cases"].append(case)
    for row in rows:
        doc_id = str(row.get("document") or "")
        if doc_id in docs and docs[doc_id]["row_pdf_sha"] is None:
            docs[doc_id]["row_pdf_sha"] = row.get("pdf_sha")
    call_by_sha = {}
    for call in recorder.calls:
        call_by_sha.setdefault(call.pdf_sha, call)

    document_rows = []
    total_expected = 0
    total_predicted = 0
    total_tp = 0
    total_fp = 0
    total_fn = 0
    for doc_id, info in docs.items():
        expected_by_page = Counter(int(case.get("page") or 1) for case in info["cases"])
        sha = info["row_pdf_sha"]
        call = call_by_sha.get(sha)
        predicted_by_page = Counter()
        if call is not None and call.ok:
            for circuit in call.circuits:
                if isinstance(circuit, dict):
                    predicted_by_page[int(circuit.get("page") or 0)] += 1
        pages = []
        doc_tp = doc_fp = doc_fn = 0
        for page in sorted(set(expected_by_page) | set(predicted_by_page)):
            expected_count = expected_by_page.get(page, 0)
            predicted_count = predicted_by_page.get(page, 0)
            tp = min(expected_count, predicted_count)
            fp = max(predicted_count - expected_count, 0)
            fn = max(expected_count - predicted_count, 0)
            doc_tp += tp
            doc_fp += fp
            doc_fn += fn
            pages.append(
                {
                    "page": page,
                    "expected_figures": expected_count,
                    "predicted_figures": predicted_count,
                    "matched_figures": tp,
                    "false_positives": fp,
                    "false_negatives": fn,
                }
            )
        exp_total = sum(expected_by_page.values())
        pred_total = sum(predicted_by_page.values())
        total_expected += exp_total
        total_predicted += pred_total
        total_tp += doc_tp
        total_fp += doc_fp
        total_fn += doc_fn
        call_error = ""
        extraction_status = "ok"
        if call is not None and not call.ok:
            extraction_status = "error"
            call_error = call.error_message[:240]
        document_rows.append(
            {
                "dataset": dataset,
                "document": doc_id,
                "pdf": info["cases"][0].get("pdf", ""),
                "pdf_sha": sha,
                "extraction_status": extraction_status,
                "error": call_error,
                "seconds": round(call.seconds, 4) if call else 0.0,
                "expected_figures": exp_total,
                "predicted_figures": pred_total,
                "matched_figures": doc_tp,
                "false_positives": doc_fp,
                "false_negatives": doc_fn,
                "figure_precision": _ratio(doc_tp, pred_total)
                if pred_total
                else (0.0 if exp_total else None),
                "figure_recall": _ratio(doc_tp, exp_total),
                "pages": pages,
            }
        )
    if not total_expected:
        return {
            "status": "unavailable",
            "reason": "zero labeled figures",
            "documents": document_rows,
        }
    return {
        "status": "ok",
        "expected_figures": total_expected,
        "predicted_figures": total_predicted,
        "matched_figures": total_tp,
        "false_positives": total_fp,
        "false_negatives": total_fn,
        "figure_precision": _ratio(total_tp, total_predicted)
        if total_predicted
        else 0.0,
        "figure_recall": _ratio(total_tp, total_expected),
        "documents": document_rows,
    }


def feature_breakdown(rows: list[dict]) -> dict:
    features = sorted({feature for row in rows for feature in row.get("features") or []})
    out = {}
    for feature in features:
        subset = [row for row in rows if feature in (row.get("features") or [])]
        n = len(subset)
        out[feature] = {
            "cases": n,
            "captured": sum(bool(row.get("captured")) for row in subset),
            "exact_graph_rate": _ratio(
                sum(bool(row.get("exact_graph")) for row in subset), n
            ),
            "abstention_rate": _ratio(
                sum(bool(row.get("abstained")) for row in subset), n
            ),
            "wrong_confident_count": sum(
                bool(row.get("wrong_confident")) for row in subset
            ),
            "simulation_rate_raw": _ratio(
                sum(bool(row.get("simulates")) for row in subset), n
            ),
            "simulation_rate_nominal": _ratio(
                sum(bool(row.get("simulates_nominal")) for row in subset), n
            ),
            "mean_seconds": round(
                statistics.mean(float(row.get("seconds") or 0.0) for row in subset), 4
            ),
        }
    return out


def evaluate_stress(extra_root, *, extractor=None) -> dict:
    """Report unlabeled local stress inputs without any accuracy scoring."""
    if extra_root is None:
        return {"status": "not_requested", "files": 0, "rows": []}
    root = Path(extra_root)
    if not root.is_dir():
        return {
            "status": "unavailable",
            "reason": f"directory not found: {root}",
            "root": str(root),
            "files": 0,
            "rows": [],
        }
    pdfs = sorted(root.glob("*.pdf"))
    if not pdfs:
        return {
            "status": "unavailable",
            "reason": f"no PDF files under {root}",
            "root": str(root),
            "files": 0,
            "rows": [],
        }
    run_extractor = extractor or _default_extractor()
    rows = []
    for path in pdfs:
        started = time.perf_counter()
        error_type = ""
        error_message = ""
        circuits = []
        try:
            result = run_extractor(path.read_bytes())
            circuits = result.get("circuits", []) if isinstance(result, dict) else []
            status = "ok" if circuits else "empty"
        except Exception as exc:
            status = "error"
            error_type = type(exc).__name__
            error_message = str(exc)[:300]
        elapsed = time.perf_counter() - started
        component_count = 0
        pages = sorted(
            {
                int(circuit.get("page") or 0)
                for circuit in circuits
                if isinstance(circuit, dict)
            }
        )
        figures = []
        for circuit in circuits:
            if not isinstance(circuit, dict):
                continue
            graph = circuit.get("graph") or {}
            component_count += len(graph.get("components") or [])
            figures.append(circuit.get("figure") or "")
        rows.append(
            {
                "file": path.name,
                "dataset": "stress_unlabeled",
                "status": status,
                "seconds": round(elapsed, 4),
                "circuits": len(circuits),
                "components": component_count,
                "pages": pages,
                "figures": figures,
                "error_type": error_type,
                "error": error_message,
            }
        )
    return {
        "status": "ok",
        "root": str(root),
        "files": len(rows),
        "completed": sum(row["status"] == "ok" for row in rows),
        "errors": sum(row["status"] != "ok" for row in rows),
        "note": "Unlabeled local development stress inputs; no accuracy is inferred.",
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# Output writing and CLI


def _render_summary_markdown(result: dict) -> str:
    lines = [
        "# Night offline importer benchmark summary",
        "",
        "Generated by `python -m tools.night_bench`. Development and synthetic cases are separate;",
        "failed and abstained cases remain in every denominator. This is not a blind real-world set.",
        "",
    ]
    for name in ("development", "synthetic"):
        dataset = result.get("datasets", {}).get(name)
        if not dataset:
            continue
        summary = dataset.get("summary", {})
        lines.extend(
            [
                f"## {name.title()} dataset",
                "",
                f"- status: {dataset.get('status')} ({summary.get('cases', 0)} cases)",
                f"- figure precision / recall: {summary.get('figure_precision')} / "
                f"{summary.get('figure_recall')}",
                f"- exact graph rate: {summary.get('exact_graph_rate')} "
                f"(strict: {summary.get('strict_exact_rate')})",
                f"- component precision / recall: {summary.get('component_precision')} / "
                f"{summary.get('component_recall')}",
                f"- pin accuracy / net accuracy: {summary.get('pin_accuracy')} / "
                f"{summary.get('net_accuracy')}",
                f"- abstention rate: {summary.get('abstention_rate')} "
                f"({summary.get('abstained')}/{summary.get('cases')})",
                f"- wrong confident outputs: {summary.get('wrong_confident_count')} "
                f"({summary.get('wrong_confident_rate')})",
                f"- raw / nominal simulation: {summary.get('simulation_rate_raw')} / "
                f"{summary.get('simulation_rate_nominal')}",
                f"- mean / total extraction seconds: {summary.get('mean_seconds')} / "
                f"{summary.get('total_seconds')}",
                "",
            ]
        )
    lines.extend(
        [
            "## Rows",
            "",
            "| Case | Dataset | Perturbation | Captured | Abstained | Exact | Strict | "
            "Wrong confident | Pin acc | Net acc | Raw sim | Nominal sim | Seconds | Error |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | ---: | ---: | --- | --- | "
            "---: | --- |",
        ]
    )
    for row in result.get("rows", []):
        error = str(row.get("error") or row.get("extraction_error") or "").replace("|", "/")
        lines.append(
            f"| {row.get('case')} | {row.get('dataset')} | {row.get('perturbation')} "
            f"| {'yes' if row.get('captured') else 'no'} "
            f"| {'yes' if row.get('abstained') else 'no'} "
            f"| {'yes' if row.get('exact_graph') else 'no'} "
            f"| {'yes' if row.get('strict_exact') else 'no'} "
            f"| {'yes' if row.get('wrong_confident') else 'no'} "
            f"| {float(row.get('pin_accuracy') or 0):.3f} "
            f"| {float(row.get('net_accuracy') or 0):.3f} "
            f"| {'yes' if row.get('simulates') else 'no'} "
            f"| {'yes' if row.get('simulates_nominal') else 'no'} "
            f"| {float(row.get('seconds') or 0):.3f} | {error[:120]} |"
        )
    stress = result.get("stress") or {}
    if stress.get("status") == "ok":
        lines.extend(
            [
                "",
                "## Unlabeled local stress inputs",
                "",
                f"{stress.get('files')} local PDF(s), {stress.get('completed')} completed, "
                f"{stress.get('errors')} failed/abstained. No accuracy is reported.",
                "",
            ]
        )
    lines.append("")
    return "\n".join(lines)


def write_outputs(out_dir, result: dict, *, write_json: bool = True) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.json"
    baseline_path = out_dir / "baseline.json"
    summary_path = out_dir / "summary.md"
    if write_json:
        results_path.write_text(
            json.dumps(result, indent=2, sort_keys=False) + "\n", encoding="utf-8"
        )
        baseline = {
            "schema": SCHEMA_BASELINE,
            "base_seed": result.get("metadata", {}).get("base_seed"),
            "seed_manifest_sha256": result.get("metadata", {}).get("seed_manifest_sha256"),
            "datasets": {
                name: {
                    "status": info.get("status"),
                    "summary": info.get("summary"),
                    "figure_metrics": {
                        key: value
                        for key, value in (info.get("figure_metrics") or {}).items()
                        if key != "documents"
                    },
                }
                for name, info in result.get("datasets", {}).items()
            },
            "wrong_confident_case_ids": [
                row.get("case") for row in result.get("rows", []) if row.get("wrong_confident")
            ],
            "abstained_case_ids": [
                row.get("case") for row in result.get("rows", []) if row.get("abstained")
            ],
            "failed_case_ids": [
                row.get("case")
                for row in result.get("rows", [])
                if not row.get("strict_exact")
            ],
            "stress": {
                key: value
                for key, value in (result.get("stress") or {}).items()
                if key not in ("rows",)
            },
        }
        baseline_path.write_text(
            json.dumps(baseline, indent=2, sort_keys=False) + "\n", encoding="utf-8"
        )
        summary_path.write_text(_render_summary_markdown(result) + "\n", encoding="utf-8")
    return {
        "results": str(results_path),
        "baseline": str(baseline_path),
        "summary": str(summary_path),
    }


def run_benchmark(
    *,
    out_dir=DEFAULT_OUT,
    pdf_root=DEFAULT_PDF_ROOT,
    dev_references=DEFAULT_DEV_REFERENCES,
    datasets=("development", "synthetic"),
    only=None,
    extra_root=DEFAULT_EXTRA,
    extractor=None,
    seed: int = BASE_SEED,
    write: bool = True,
    command=None,
) -> dict:
    from tools import eval_circuits

    out_dir = Path(out_dir)
    only_set = set(only) if only else None
    requested = [name for name in ("development", "synthetic") if name in datasets]
    if not requested:
        raise NightBenchError("No datasets selected.")

    result = {
        "schema": SCHEMA_RESULTS,
        "status": "ok",
        "datasets": {},
        "rows": [],
        "metadata": {
            "base_seed": seed,
            "pdf_root": str(pdf_root),
            "dev_references": str(dev_references),
            "out_dir": str(out_dir),
            "datasets": requested,
            "filtered_by_only": bool(only_set),
            "command": list(command) if command else [],
            "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
        "definitions": {
            "figure_capture_rate": "labeled reference figures with a returned circuit / cases",
            "figure_precision": "TP / predicted figures at page level on exhaustively labeled documents",
            "figure_recall": "TP / labeled figures at page level on exhaustively labeled documents",
            "exact_graph": "lab.graph_diff exact (IDs, order, net names ignored; '?' wildcard)",
            "strict_exact": "exact_graph plus identical missing-value status for every matched part",
            "wrong_confident": (
                "captured circuit that is not strict_exact, has no graph unknown/warning review "
                f"flags, and graph confidence >= {CONFIDENT_THRESHOLD}"
            ),
            "abstention": "no candidate circuit for the reference figure, including raster-only PDFs",
            "figure_precision_zero_prediction": "0.0 when labeled figures exist but no figure was returned",
            "retained_failures": "every selected case stays in case-count denominators",
            "matcher_guard": (
                f"combinations with per-kind permutations above {MATCH_PERMUTATION_LIMIT} are "
                "scored conservatively instead of enumerating assignments"
            ),
        },
        "notes": [
            "Development and synthetic results are separate; no combined accuracy is reported.",
            "Synthetic diagrams are deterministic and are not blind real-world results.",
            "Raster/perturbed synthetic PDFs test offline raster abstention, not vision-model reading.",
        ],
    }

    if "development" in requested:
        dev_path = Path(dev_references)
        if not dev_path.is_file():
            raise NightBenchError(f"Development reference manifest not found: {dev_path}")
        try:
            dev_cases = eval_circuits.load_cases(dev_path)
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            raise NightBenchError(f"Could not load development cases: {exc}") from exc
        if only_set is not None:
            dev_cases = [case for case in dev_cases if case.get("id") in only_set]
        if not dev_cases:
            if only_set is None:
                raise NightBenchError(
                    "No evaluated development cases selected; refusing zero-case report."
                )
            result["datasets"]["development"] = {
                "status": "unavailable",
                "reason": "no development cases matched --only",
                "cases": 0,
            }
        else:
            for case in dev_cases:
                case.setdefault("dataset", "development")
                case.setdefault("document", str(case.get("pdf") or ""))
                case.setdefault(
                    "features", ["development_reference", f"group_{case.get('group')}"]
                )
                case.setdefault("perturbation", "none")
            dev_rows, _dev_recorder, _ = evaluate_dataset(
                "development",
                dev_cases,
                pdf_root,
                extractor=extractor,
                strict_figures=False,
            )
            dev_figure_metrics = {
                "status": "unavailable",
                "reason": (
                    "Development references label selected evaluation figures rather than "
                    "exhaustive per-document figure lists."
                ),
            }
            dev_summary = summarize_rows(dev_rows, figure_metrics=None)
            dev_summary["figure_metrics_status"] = "unavailable"
            result["datasets"]["development"] = {
                "status": "ok",
                "source": "tools.eval_circuits local PDF references",
                "cases": len(dev_rows),
                "case_ids": [row["case"] for row in dev_rows],
                "pdf_root": str(pdf_root),
                "summary": dev_summary,
                "figure_metrics": dev_figure_metrics,
                "feature_breakdown": feature_breakdown(dev_rows),
            }
            result["rows"].extend(dev_rows)

    if "synthetic" in requested:
        if only_set is not None and not any(
            spec["id"] in only_set for spec in SYNTHETIC_CASES
        ):
            result["datasets"]["synthetic"] = {
                "status": "unavailable",
                "reason": "no synthetic cases matched --only",
                "cases": 0,
            }
        else:
            generated = generate_synthetic_dataset(out_dir, seed=seed)
            manifest_path = generated["case_manifest_path"]
            if not manifest_path.is_file():
                raise NightBenchError(
                    f"Synthetic manifest missing after generation: {manifest_path}"
                )
            syn_cases = eval_circuits.load_cases(manifest_path)
            if only_set is not None:
                syn_cases = [case for case in syn_cases if case.get("id") in only_set]
            if not syn_cases:
                raise NightBenchError(
                    "No evaluated synthetic cases selected; refusing zero-case report."
                )
            syn_rows, syn_recorder, _meta = evaluate_dataset(
                "synthetic",
                syn_cases,
                out_dir,
                extractor=extractor,
                case_meta=generated["cases_meta"],
            )
            figure_metrics = compute_figure_metrics(
                syn_cases, syn_rows, syn_recorder, dataset="synthetic"
            )
            syn_summary = summarize_rows(syn_rows, figure_metrics=figure_metrics)
            result["datasets"]["synthetic"] = {
                "status": "ok",
                "source": "deterministic reportlab/Pillow synthetic diagrams",
                "cases": len(syn_rows),
                "case_ids": [row["case"] for row in syn_rows],
                "manifest": str(manifest_path),
                "seed_manifest": str(generated["seed_manifest_path"]),
                "seed_manifest_sha256": generated["seed_manifest_sha256"],
                "summary": syn_summary,
                "figure_metrics": figure_metrics,
                "feature_breakdown": feature_breakdown(syn_rows),
            }
            result["rows"].extend(syn_rows)
            result["metadata"]["seed_manifest_sha256"] = generated["seed_manifest_sha256"]
            result["metadata"]["coverage"] = generated["seed_manifest"]["coverage"]
            result["metadata"]["synthetic_documents"] = generated["documents_meta"]

    if not result["rows"]:
        raise NightBenchError("Zero evaluated cases across requested datasets.")
    result["stress"] = evaluate_stress(extra_root, extractor=extractor) if extra_root else {
        "status": "not_requested",
        "files": 0,
        "rows": [],
    }

    paths = {
        "results": str(out_dir / "results.json"),
        "baseline": str(out_dir / "baseline.json"),
        "summary": str(out_dir / "summary.md"),
    }
    result["outputs"] = paths
    if write:
        write_outputs(out_dir, result, write_json=True)
    return result


def main(argv=None) -> int:
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
    os.environ["ENABLE_GEMINI"] = "0"
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    django.setup()
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--pdf-root", type=Path, default=DEFAULT_PDF_ROOT)
    parser.add_argument("--dev-references", type=Path, default=DEFAULT_DEV_REFERENCES)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--datasets",
        nargs="+",
        choices=("development", "synthetic"),
        default=["development", "synthetic"],
    )
    parser.add_argument("--only", nargs="+", help="case ids to evaluate")
    parser.add_argument("--extra-root", type=Path, default=DEFAULT_EXTRA)
    parser.add_argument("--no-extra", action="store_true", help="skip unlabeled stress inputs")
    parser.add_argument("--seed", type=int, default=BASE_SEED)
    args = parser.parse_args(argv)
    extra_root = None if args.no_extra else args.extra_root
    try:
        result = run_benchmark(
            out_dir=args.out_dir,
            pdf_root=args.pdf_root,
            dev_references=args.dev_references,
            datasets=tuple(args.datasets),
            only=args.only,
            extra_root=extra_root,
            seed=args.seed,
            write=True,
            command=["python", "-m", "tools.night_bench", *(argv if argv is not None else sys.argv[1:])],
        )
    except NightBenchError as exc:
        print(f"night_bench error: {exc}", file=sys.stderr)
        return 2
    for name in ("development", "synthetic"):
        dataset = result["datasets"].get(name)
        if not dataset:
            continue
        summary = dataset.get("summary")
        if not summary:
            print(f"{name}: status={dataset.get('status')} {dataset.get('reason', '')}")
            continue
        print(
            f"{name}: cases={summary['cases']} captured={summary['captured']} "
            f"exact={summary['exact_graph_count']}/{summary['cases']} "
            f"strict={summary['strict_exact_count']}/{summary['cases']} "
            f"abstained={summary['abstained']} "
            f"pin={summary['pin_accuracy']} net={summary['net_accuracy']} "
            f"raw_sim={summary['simulation_rate_raw']} "
            f"nominal_sim={summary['simulation_rate_nominal']} "
            f"mean_s={summary['mean_seconds']}"
        )
    stress = result.get("stress") or {}
    if stress.get("status") == "ok":
        print(
            f"stress(unlabeled): files={stress['files']} completed={stress['completed']} "
            f"errors={stress['errors']}"
        )
    print(f"Wrote {result['outputs']['results']}, {result['outputs']['baseline']}, "
          f"{result['outputs']['summary']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

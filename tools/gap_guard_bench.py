"""Independent stress benchmark for the geometry-aware gap guard.

This tool is separate from the Phase 1 and Phase 2 benchmarks.  It generates
at least 500 deterministic wire/component geometry fixtures with independently
declared ground truth (nets, expected repairable gaps and terminal identities),
evaluates ``lab.vector_gap_guard`` on them and writes machine-readable JSON
under ``tmp/night_bench_phase3`` by default.

Guard fixtures cover scale, stroke width, rotation/mirror, broken wire slack
(L/T/collinear, chains near pins), intentional open wires, nearby independent
wires, capacitor/resistor/inductor/diode terminal gaps, dotted/undotted
crossings, intentional shorts, nearby component bodies, chained fragment traps
and gaps below/above the old 2.8 pt threshold.

A second end-to-end PDF suite checks the offline importer's exact graph, pin/net
accuracy, wrong-confident rate and extraction time on independently declared
circuits with scale/orientation/style/gap variations.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "tmp/night_bench_phase3"
BASE_SEED = 20261223
CONFIDENT_THRESHOLD = 0.70

SCALES = [0.55, 0.7, 0.85, 1.0, 1.2, 1.45, 1.8]
WIDTHS = [0.3, 0.6, 0.9, 1.2, 1.8, 2.4, 3.2]
ROTATIONS = [0, 45, 90, 135, 180, 225, 270, 315]
MIRRORS = [(False, False), (True, False), (False, True), (True, True)]
GAP_VALUES_TRUE = [2.1, 2.3, 2.5, 2.75]
GAP_VALUES_OPEN = [2.95, 3.1, 3.4, 3.8]


def _seed_for(base_seed, name):
    digest = hashlib.sha256(f"{base_seed}:{name}".encode()).digest()
    return int.from_bytes(digest[:4], "big")


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _transform_point(point, spec):
    x, y = float(point[0]), float(point[1])
    if spec["mirror_x"]:
        x = -x
    if spec["mirror_y"]:
        y = -y
    scale = float(spec["scale"])
    x *= scale
    y *= scale
    angle = math.radians(float(spec["rotation"]))
    ca, sa = math.cos(angle), math.sin(angle)
    xr = x * ca - y * sa
    yr = x * sa + y * ca
    return (round(xr + spec["tx"], 5), round(yr + spec["ty"], 5))


def _transform_fixture(local, spec):
    segments = []
    ordered_local = list(local["segments"])
    if spec.get("shuffle"):
        rng = random.Random(spec["seed"] ^ 0x7133)
        rng.shuffle(ordered_local)
    width = spec["width"]
    for seg in ordered_local:
        a, b = seg["a"], seg["b"]
        if spec.get("reverse"):
            a, b = b, a
        segments.append(
            {
                "id": seg["id"],
                "a": _transform_point(a, spec),
                "b": _transform_point(b, spec),
                "net": seg["net"],
            }
        )
    components = []
    for comp in local.get("components", []):
        bbox = comp.get("bbox")
        transformed_bbox = None
        if bbox is not None:
            corners = [
                _transform_point((bbox[0], bbox[1]), spec),
                _transform_point((bbox[0], bbox[3]), spec),
                _transform_point((bbox[2], bbox[1]), spec),
                _transform_point((bbox[2], bbox[3]), spec),
            ]
            xs = [p[0] for p in corners]
            ys = [p[1] for p in corners]
            transformed_bbox = (min(xs), min(ys), max(xs), max(ys))
        pins = []
        for pin in comp.get("pins", []):
            pins.append(
                {
                    **pin,
                    "point": _transform_point(pin["point"], spec),
                }
            )
        components.append(
            {
                "kind": comp.get("kind"),
                "bbox": transformed_bbox,
                "pins": pins,
            }
        )
    dots = [
        {"point": _transform_point(dot["point"], spec)}
        for dot in local.get("dots", [])
    ]
    wire_strokes = [
        {"stroke": {"id": seg["id"], "width": width}, "segments": []}
        for seg in segments
    ]
    expected_bridges = {
        frozenset((int(a), int(b))) for a, b in local.get("expected_bridges", [])
    }
    return {
        "segments": segments,
        "components": components,
        "dots": dots,
        "t_points": [],
        "wire_strokes": wire_strokes,
        "expected_bridges": expected_bridges,
    }


def _seg(sid, a, b, net):
    return {"id": sid, "a": (float(a[0]), float(a[1])), "b": (float(b[0]), float(b[1])), "net": net}


def _pin(name, point, net):
    return {"name": name, "point": (float(point[0]), float(point[1])), "net": net}


# ---------------------------------------------------------------------------
# Fixture families (local coordinates; ground truth declared independently)


def _family_l_slack(gap):
    return {
        "segments": [
            _seg(1, (0, 0), (10, 0), "N"),
            _seg(2, (10 + gap, gap), (10 + gap, 10), "N"),
        ],
        "expected_bridges": [(1, 2)],
    }


def _family_t_slack(gap):
    return {
        "segments": [
            _seg(1, (0, 0), (20, 0), "N"),
            _seg(2, (8, gap), (8, 10), "N"),
        ],
        "expected_bridges": [(1, 2)],
    }


def _family_collinear_slack(gap):
    return {
        "segments": [
            _seg(1, (0, 0), (10, 0), "N"),
            _seg(2, (10 + gap, 0), (20 + gap, 0), "N"),
        ],
        "expected_bridges": [(1, 2)],
    }


def _family_collinear_chain_slack(gap):
    return {
        "segments": [
            _seg(1, (0, 0), (6, 0), "N"),
            _seg(2, (6 + gap, 0), (12, 0), "N"),
            _seg(3, (12 + gap, 0), (18, 0), "N"),
        ],
        "expected_bridges": [(1, 2), (2, 3)],
    }


def _family_corner_from_pin(gap):
    return {
        "segments": [
            _seg(1, (0, -10), (0, -20), "N"),
            _seg(2, (gap, -20), (12, -20), "N"),
            _seg(3, (0, 10), (0, 20), "M"),
        ],
        "components": [
            {
                "kind": "R",
                "bbox": (-4, -10, 4, 10),
                "pins": [_pin("a", (0, -10), "N"), _pin("b", (0, 10), "M")],
            }
        ],
        "expected_bridges": [(1, 2)],
    }


def _family_parallel_near_open(offset):
    return {
        "segments": [
            _seg(1, (0, 0), (10, 0), "A"),
            _seg(2, (10, offset), (20, offset), "B"),
        ],
        "expected_bridges": [],
    }


def _family_collinear_lateral_open(gap, lateral):
    return {
        "segments": [
            _seg(1, (0, 0), (10, 0), "A"),
            _seg(2, (10 + gap, lateral), (20 + gap, lateral), "B"),
        ],
        "expected_bridges": [],
    }


def _family_perpendicular_cross_open(gap):
    return {
        "segments": [
            _seg(1, (0, 0), (20, 0), "A"),
            _seg(2, (10, gap), (10, -10), "B"),
        ],
        "expected_bridges": [],
    }


def _family_crossing_no_dot():
    return {
        "segments": [
            _seg(1, (0, 0), (20, 0), "A"),
            _seg(2, (10, -10), (10, 10), "B"),
        ],
        "expected_bridges": [],
    }


def _family_crossing_dot():
    return {
        "segments": [
            _seg(1, (0, 0), (20, 0), "N"),
            _seg(2, (10, -10), (10, 10), "N"),
        ],
        "dots": [{"point": (10, 0)}],
        "expected_bridges": [],
    }


def _component_gap(kind, pin_gap, plate_half=7.0, body_width=4.0):
    half = pin_gap / 2.0
    if kind == "C":
        bbox = (-plate_half, -half, plate_half, half)
    else:
        bbox = (-body_width, -half, body_width, half)
    return {
        "segments": [
            _seg(1, (0, half), (0, half + 10), "A"),
            _seg(2, (0, -half), (0, -half - 10), "B"),
        ],
        "components": [
            {
                "kind": kind,
                "bbox": bbox,
                "pins": [_pin("a", (0, half), "A"), _pin("b", (0, -half), "B")],
            }
        ],
        "expected_bridges": [],
    }


def _component_complete_short(pin_gap=2.4):
    half = pin_gap / 2.0
    return {
        "segments": [
            _seg(1, (0, half), (0, half + 10), "S"),
            _seg(2, (0, -half), (0, -half - 10), "S"),
            _seg(3, (0, half), (0, -half), "S"),
        ],
        "components": [
            {
                "kind": "C",
                "bbox": (-7, -half, 7, half),
                "pins": [_pin("a", (0, half), "S"), _pin("b", (0, -half), "S")],
            }
        ],
        "expected_bridges": [],
    }


def _close_components_open(body_gap=2.2):
    lead_end_1 = body_gap * 0.35
    lead_end_2 = body_gap * 0.65
    return {
        "segments": [
            _seg(1, (0, 0), (lead_end_1, 0), "B1"),
            _seg(2, (body_gap, 0), (lead_end_2, 0), "A2"),
            _seg(3, (-10, 0), (-20, 0), "A1"),
            _seg(4, (body_gap + 10, 0), (body_gap + 20, 0), "B2"),
        ],
        "components": [
            {
                "kind": "R",
                "bbox": (-10, -2, 0, 2),
                "pins": [_pin("a", (-10, 0), "A1"), _pin("b", (0, 0), "B1")],
            },
            {
                "kind": "R",
                "bbox": (body_gap, -2, body_gap + 10, 2),
                "pins": [
                    _pin("a", (body_gap, 0), "A2"),
                    _pin("b", (body_gap + 10, 0), "B2"),
                ],
            },
        ],
        "expected_bridges": [],
    }


def _body_cross_open(gap):
    half = gap / 2.0
    return {
        "segments": [
            _seg(1, (0, 2), (0, 12), "PA"),
            _seg(2, (0, -2), (0, -12), "PB"),
            _seg(3, (-10, 0), (-half, 0), "F1"),
            _seg(4, (half, 0), (10, 0), "F2"),
        ],
        "components": [
            {
                "kind": "C",
                "bbox": (-7, -2, 7, 2),
                "pins": [_pin("a", (0, 2), "PA"), _pin("b", (0, -2), "PB")],
            }
        ],
        "expected_bridges": [],
    }


def _body_cross_from_pin_open():
    return {
        "segments": [
            _seg(1, (0, 2), (0, 10), "A"),
            _seg(2, (0, -2), (0, -10), "B"),
            _seg(3, (0, 5), (0, -0.5), "A"),
            _seg(4, (1, 0), (10, 0), "G"),
        ],
        "components": [
            {
                "kind": "C",
                "bbox": (-7, -2, 7, 2),
                "pins": [_pin("a", (0, 2), "A"), _pin("b", (0, -2), "B")],
            }
        ],
        "expected_bridges": [],
    }


def _chained_fragment_open(gap=1.5):
    return {
        "segments": [
            _seg(1, (0, 1), (0, 8), "A"),
            _seg(2, (0, -1), (0, -8), "B"),
            _seg(3, (0, -0.5), (5, -0.5), "F"),
        ],
        "components": [
            {
                "kind": "C",
                "bbox": (-7, -1, 7, 1),
                "pins": [_pin("a", (0, 1), "A"), _pin("b", (0, -1), "B")],
            }
        ],
        "expected_bridges": [],
    }


def _chain_hop_open(gap=4.0, half=2.0):
    mid = gap / 2.0
    return {
        "segments": [
            _seg(1, (-10, 0), (0, 0), "A"),
            _seg(2, (gap, 0), (gap + 10, 0), "B"),
            _seg(3, (mid, -half), (mid, half), "C"),
        ],
        "expected_bridges": [],
    }


def _short_external_path(pin_gap=4.0):
    half = pin_gap / 2.0
    return {
        "segments": [
            _seg(1, (0, half), (0, half + 8), "S"),
            _seg(2, (0, -half), (0, -half - 8), "S"),
            _seg(3, (0, half), (10, half), "S"),
            _seg(4, (10, half), (10, -half - 2), "S"),
            _seg(5, (10, -half - 2), (0, -half - 2), "S"),
            _seg(6, (0, -half - 2), (0, -half), "S"),
        ],
        "components": [
            {
                "kind": "R",
                "bbox": (-4, -half, 4, half),
                "pins": [_pin("a", (0, half), "S"), _pin("b", (0, -half), "S")],
            }
        ],
        "expected_bridges": [],
    }


def _family_threshold_true_repair(gap, kind="collinear"):
    if kind == "corner":
        return {
            "segments": [
                _seg(1, (0, 0), (20, 0), "N"),
                _seg(2, (20 + gap, 0), (20 + gap, 12), "N"),
            ],
            "expected_bridges": [(1, 2)],
        }
    if kind == "T":
        return {
            "segments": [
                _seg(1, (0, 0), (28, 0), "N"),
                _seg(2, (10, gap), (10, 12), "N"),
            ],
            "expected_bridges": [(1, 2)],
        }
    return {
        "segments": [
            _seg(1, (0, 0), (20, 0), "N"),
            _seg(2, (20 + gap, 0), (40 + gap, 0), "N"),
        ],
        "expected_bridges": [(1, 2)],
    }


def _family_threshold_open_gap(gap, kind="collinear"):
    if kind == "corner":
        return {
            "segments": [
                _seg(1, (0, 0), (20, 0), "A"),
                _seg(2, (20 + gap, 0), (20 + gap, 12), "B"),
            ],
            "expected_bridges": [],
        }
    if kind == "T":
        return {
            "segments": [
                _seg(1, (0, 0), (28, 0), "A"),
                _seg(2, (10, gap), (10, 12), "B"),
            ],
            "expected_bridges": [],
        }
    return {
        "segments": [
            _seg(1, (0, 0), (20, 0), "A"),
            _seg(2, (20 + gap, 0), (40 + gap, 0), "B"),
        ],
        "expected_bridges": [],
    }


FAMILY_BUILDERS = {
    "l_slack": lambda k, spec: _family_l_slack(0.3),
    "t_slack": lambda k, spec: _family_t_slack(0.4),
    "collinear_slack": lambda k, spec: _family_collinear_slack(0.4),
    "collinear_chain_slack": lambda k, spec: _family_collinear_chain_slack(0.4),
    "corner_from_pin": lambda k, spec: _family_corner_from_pin(0.4),
    "parallel_near_open": lambda k, spec: _family_parallel_near_open(1.2),
    "collinear_lateral_open": lambda k, spec: _family_collinear_lateral_open(0.6, 1.5),
    "perpendicular_cross_open": lambda k, spec: _family_perpendicular_cross_open(0.6),
    "crossing_no_dot": lambda k, spec: _family_crossing_no_dot(),
    "crossing_dot": lambda k, spec: _family_crossing_dot(),
    "component_gap_capacitor": lambda k, spec: _component_gap("C", 2.2, plate_half=7.0),
    "component_gap_resistor": lambda k, spec: _component_gap("R", 2.2, body_width=4.0),
    "component_gap_inductor": lambda k, spec: _component_gap("L", 2.2, body_width=6.0),
    "component_gap_diode": lambda k, spec: _component_gap("D", 2.2, body_width=3.0),
    "short_complete_capacitor": lambda k, spec: _component_complete_short(2.4),
    "short_external_path": lambda k, spec: _short_external_path(4.0),
    "close_components_open": lambda k, spec: _close_components_open(2.2),
    "body_cross_open": lambda k, spec: _body_cross_open(1.0),
    "body_cross_from_pin_open": lambda k, spec: _body_cross_from_pin_open(),
    "chained_fragment_open": lambda k, spec: _chained_fragment_open(1.5),
    "chain_hop_open": lambda k, spec: _chain_hop_open(4.0, 2.0),
    "threshold_true_repair": lambda k, spec: _family_threshold_true_repair(
        GAP_VALUES_TRUE[k % len(GAP_VALUES_TRUE)],
        ("collinear", "corner", "T")[k % 3],
    ),
    "threshold_open_gap": lambda k, spec: _family_threshold_open_gap(
        GAP_VALUES_OPEN[k % len(GAP_VALUES_OPEN)],
        ("collinear", "corner", "T")[k % 3],
    ),
}

FAMILY_CATEGORIES = {
    "l_slack": "true_repair_L",
    "t_slack": "true_repair_T",
    "collinear_slack": "true_repair_collinear",
    "collinear_chain_slack": "true_repair_chain",
    "corner_from_pin": "true_repair_near_pin",
    "parallel_near_open": "close_independent_wires",
    "collinear_lateral_open": "close_independent_wires",
    "perpendicular_cross_open": "crossing_open",
    "crossing_no_dot": "crossing_no_dot",
    "crossing_dot": "crossing_with_dot",
    "component_gap_capacitor": "component_gap_C",
    "component_gap_resistor": "component_gap_R",
    "component_gap_inductor": "component_gap_L",
    "component_gap_diode": "component_gap_D",
    "short_complete_capacitor": "intentional_short",
    "short_external_path": "intentional_short",
    "close_components_open": "close_components",
    "body_cross_open": "component_body",
    "body_cross_from_pin_open": "component_body",
    "chained_fragment_open": "chained_fragments",
    "chain_hop_open": "chained_fragments",
    "threshold_true_repair": "threshold_below_2_8",
    "threshold_open_gap": "threshold_above_2_8",
}


def build_variation_specs(*, seed=BASE_SEED, variants_per_family=32):
    specs = []
    for family_index, family in enumerate(FAMILY_BUILDERS):
        for k in range(variants_per_family):
            variant_seed = _seed_for(seed, f"{family}:{k}")
            transform = {
                "scale": SCALES[k % len(SCALES)],
                "width": WIDTHS[
                    (k // len(SCALES) + k * 3 + family_index) % len(WIDTHS)
                ],
                "rotation": ROTATIONS[(k * 5 + family_index) % len(ROTATIONS)],
                "mirror_x": MIRRORS[(k * 7 + family_index) % len(MIRRORS)][0],
                "mirror_y": MIRRORS[(k * 7 + family_index) % len(MIRRORS)][1],
                "reverse": bool((k // 2 + family_index) % 2),
                "shuffle": bool((k // 3 + family_index) % 2),
                "tx": 80.0 + ((k * 37 + family_index * 13) % 480),
                "ty": 80.0 + ((k * 53 + family_index * 17) % 300),
                "seed": variant_seed,
            }
            if family.startswith("threshold"):
                transform["scale"] = 1.0
                transform["width"] = max(1.0, transform["width"])
            specs.append(
                {
                    "id": f"guard_{len(specs):04d}_{family}_{k:02d}",
                    "index": len(specs),
                    "family": family,
                    "category": FAMILY_CATEGORIES[family],
                    "variant": k,
                    "seed": variant_seed,
                    "transform": transform,
                }
            )
    return specs


# ---------------------------------------------------------------------------
# Independent connectivity evaluation for guard fixtures


class _DSU:
    def __init__(self, items):
        self.parent = {item: item for item in items}

    def find(self, item):
        parent = self.parent
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(self, left, right):
        root_l, root_r = self.find(left), self.find(right)
        if root_l != root_r:
            self.parent[root_r] = root_l
        return root_l

    def groups(self):
        grouped = defaultdict(set)
        for item in self.parent:
            grouped[self.find(item)].add(item)
        return {frozenset(group) for group in grouped.values()}


def _point_segment_distance(point, a, b):
    px, py = point
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def evaluate_connectivity(fixture, accepted_bridges):
    segments = fixture["segments"]
    nodes = []
    node_item = {}
    for seg in segments:
        key = ("seg", int(seg["id"]))
        nodes.append(key)
        node_item[key] = seg["net"]
    for ci, comp in enumerate(fixture.get("components", [])):
        for pi, pin in enumerate(comp.get("pins", [])):
            key = ("pin", ci, pi)
            nodes.append(key)
            node_item[key] = pin.get("net", "")
    dsu = _DSU(nodes)
    # Exact endpoint/segment touches (only endpoints connect; interior crossing
    # without a dot stays separate).
    for i, left in enumerate(segments):
        a, b = left["a"], left["b"]
        for right in segments[i + 1 :]:
            c, d = right["a"], right["b"]
            if min(
                math.dist(a, c),
                math.dist(a, d),
                math.dist(b, c),
                math.dist(b, d),
            ) <= 0.12 or (
                _point_segment_distance(a, c, d) <= 0.12
                or _point_segment_distance(b, c, d) <= 0.12
                or _point_segment_distance(c, a, b) <= 0.12
                or _point_segment_distance(d, a, b) <= 0.12
            ):
                dsu.union(("seg", int(left["id"])), ("seg", int(right["id"])))
    for dot in fixture.get("dots", []):
        point = dot["point"]
        incident = [
            ("seg", int(seg["id"]))
            for seg in segments
            if _point_segment_distance(point, seg["a"], seg["b"]) <= 0.2
        ]
        for other in incident[1:]:
            dsu.union(incident[0], other)
    for accepted in accepted_bridges:
        strokes = accepted.get("strokes") or []
        if len(strokes) >= 2:
            dsu.union(("seg", int(strokes[0])), ("seg", int(strokes[1])))
    for ci, comp in enumerate(fixture.get("components", [])):
        for pi, pin in enumerate(comp.get("pins", [])):
            point = pin["point"]
            for seg in segments:
                if (
                    _point_segment_distance(point, seg["a"], seg["b"]) <= 0.15
                    or math.dist(point, seg["a"]) <= 0.15
                    or math.dist(point, seg["b"]) <= 0.15
                ):
                    dsu.union(("pin", ci, pi), ("seg", int(seg["id"])))
    expected_groups = defaultdict(set)
    for node in nodes:
        expected_groups[node_item[node]].add(node)
    expected_partition = {frozenset(group) for group in expected_groups.values()}
    actual_partition = dsu.groups()
    exact = actual_partition == expected_partition
    pin_total = 0
    pin_correct = 0
    for ci, comp in enumerate(fixture.get("components", [])):
        for pi, pin in enumerate(comp.get("pins", [])):
            pin_total += 1
            root = dsu.find(("pin", ci, pi))
            group = {item for item in nodes if dsu.find(item) == root}
            expected_net = pin.get("net", "")
            if all(node_item[item] == expected_net for item in group):
                pin_correct += 1
    segment_total = len(segments)
    segment_correct = 0
    for seg in segments:
        key = ("seg", int(seg["id"]))
        root = dsu.find(key)
        group = {item for item in nodes if dsu.find(item) == root}
        if all(node_item[item] == seg["net"] for item in group):
            segment_correct += 1
    return {
        "connectivity_exact": exact,
        "pin_total": pin_total,
        "pin_correct": pin_correct,
        "segment_total": segment_total,
        "segment_correct": segment_correct,
    }


def _ratio(numerator, denominator):
    return round(float(numerator) / float(denominator), 6) if denominator else None


def evaluate_guard_fixtures(specs):
    from lab.vector_gap_guard import analyze_gap_bridges

    rows = []
    for spec in specs:
        transform = spec["transform"]
        local = FAMILY_BUILDERS[spec["family"]](spec["variant"], transform)
        fixture = _transform_fixture(local, transform)
        started = time.perf_counter()
        result = analyze_gap_bridges(
            [
                (seg["id"], seg["a"], seg["b"])
                for seg in fixture["segments"]
            ],
            components=fixture["components"],
            wire_strokes=fixture["wire_strokes"],
            dots=fixture["dots"],
            t_points=fixture["t_points"],
        )
        elapsed = time.perf_counter() - started
        bridges = result["bridges"]
        accepted_pairs = {
            frozenset(int(sid) for sid in bridge["strokes"])
            for bridge in bridges
        }
        expected_pairs = set(fixture["expected_bridges"])
        tp = len(accepted_pairs & expected_pairs)
        fp = len(accepted_pairs - expected_pairs)
        fn = len(expected_pairs - accepted_pairs)
        connectivity = evaluate_connectivity(fixture, bridges)
        component_short_false = 0
        for bridge in bridges:
            if frozenset(int(sid) for sid in bridge["strokes"]) in expected_pairs:
                continue
            # Count bridges that newly merge different nets containing two
            # distinct pins of the same component.
            nets_by_comp = defaultdict(dict)
            for ci, comp in enumerate(fixture.get("components", [])):
                for pi, pin in enumerate(comp.get("pins", [])):
                    nets_by_comp[ci][(ci, pi)] = pin.get("net")
            seg_net = {int(seg["id"]): seg["net"] for seg in fixture["segments"]}
            s0, s1 = [int(x) for x in bridge["strokes"][:2]]
            if seg_net.get(s0) != seg_net.get(s1):
                for comp in fixture.get("components", []):
                    nets = [pin.get("net") for pin in comp.get("pins", [])]
                    if seg_net.get(s0) in nets and seg_net.get(s1) in nets:
                        component_short_false += 1
                        break
        rows.append(
            {
                "id": spec["id"],
                "index": spec["index"],
                "family": spec["family"],
                "category": spec["category"],
                "variant": spec["variant"],
                "seed": spec["seed"],
                "transform": transform,
                "expected_bridge_count": len(expected_pairs),
                "accepted_bridge_count": len(bridges),
                "bridge_tp": tp,
                "bridge_fp": fp,
                "bridge_fn": fn,
                "false_positive": fp > 0,
                "false_negative": fn > 0,
                "wrong_bridge_confidence": fp > 0,
                "component_short_false_connection": component_short_false,
                "rejection_reasons": dict(
                    Counter(item.get("reason") for item in result["rejected"])
                ),
                "seconds": round(elapsed, 6),
                **connectivity,
            }
        )
    return rows


def summarize_guard(rows):
    total = len(rows)
    if not total:
        return {"status": "unavailable", "variations": 0}
    tp = sum(row["bridge_tp"] for row in rows)
    fp = sum(row["bridge_fp"] for row in rows)
    fn = sum(row["bridge_fn"] for row in rows)
    seconds = [row["seconds"] for row in rows]
    pin_total = sum(row["pin_total"] for row in rows)
    pin_correct = sum(row["pin_correct"] for row in rows)
    seg_total = sum(row["segment_total"] for row in rows)
    seg_correct = sum(row["segment_correct"] for row in rows)
    by_category = {}
    for category in dict.fromkeys(row["category"] for row in rows):
        subset = [row for row in rows if row["category"] == category]
        c_tp = sum(row["bridge_tp"] for row in subset)
        c_fp = sum(row["bridge_fp"] for row in subset)
        c_fn = sum(row["bridge_fn"] for row in subset)
        by_category[category] = {
            "variations": len(subset),
            "expected_bridges": sum(row["expected_bridge_count"] for row in subset),
            "bridge_tp": c_tp,
            "bridge_fp": c_fp,
            "bridge_fn": c_fn,
            "bridge_precision": _ratio(c_tp, c_tp + c_fp),
            "bridge_recall": _ratio(c_tp, c_tp + c_fn),
            "false_positive_variations": sum(bool(row["false_positive"]) for row in subset),
            "false_negative_variations": sum(bool(row["false_negative"]) for row in subset),
            "connectivity_exact_rate": _ratio(
                sum(bool(row["connectivity_exact"]) for row in subset), len(subset)
            ),
            "pin_accuracy": _ratio(
                sum(row["pin_correct"] for row in subset),
                sum(row["pin_total"] for row in subset),
            ),
            "component_short_false_connections": sum(
                row["component_short_false_connection"] for row in subset
            ),
            "mean_seconds": round(statistics.mean(row["seconds"] for row in subset), 6),
        }
    by_family = {}
    for family in dict.fromkeys(row["family"] for row in rows):
        subset = [row for row in rows if row["family"] == family]
        by_family[family] = {
            "variations": len(subset),
            "bridge_tp": sum(row["bridge_tp"] for row in subset),
            "bridge_fp": sum(row["bridge_fp"] for row in subset),
            "bridge_fn": sum(row["bridge_fn"] for row in subset),
            "connectivity_exact_rate": _ratio(
                sum(bool(row["connectivity_exact"]) for row in subset), len(subset)
            ),
            "component_short_false_connections": sum(
                row["component_short_false_connection"] for row in subset
            ),
        }
    return {
        "status": "ok",
        "variations": total,
        "bridge_tp": tp,
        "bridge_fp": fp,
        "bridge_fn": fn,
        "bridge_precision": _ratio(tp, tp + fp),
        "bridge_recall": _ratio(tp, tp + fn),
        "false_positive_variations": sum(bool(row["false_positive"]) for row in rows),
        "false_negative_variations": sum(bool(row["false_negative"]) for row in rows),
        "false_positive_rate": _ratio(
            sum(bool(row["false_positive"]) for row in rows), total
        ),
        "false_negative_rate": _ratio(
            sum(bool(row["false_negative"]) for row in rows), total
        ),
        "wrong_bridge_confidence": sum(
            bool(row["wrong_bridge_confidence"]) for row in rows
        ),
        "component_short_false_connections": sum(
            row["component_short_false_connection"] for row in rows
        ),
        "connectivity_exact_count": sum(
            bool(row["connectivity_exact"]) for row in rows
        ),
        "connectivity_exact_rate": _ratio(
            sum(bool(row["connectivity_exact"]) for row in rows), total
        ),
        "pin_total": pin_total,
        "pin_correct": pin_correct,
        "pin_accuracy": _ratio(pin_correct, pin_total),
        "segment_total": seg_total,
        "segment_correct": seg_correct,
        "segment_accuracy": _ratio(seg_correct, seg_total),
        "mean_seconds": round(statistics.mean(seconds), 6),
        "median_seconds": round(statistics.median(seconds), 6),
        "total_seconds": round(sum(seconds), 4),
        "by_category": by_category,
        "by_family": by_family,
    }


# ---------------------------------------------------------------------------
# End-to-end PDF stress suite (importer exact graph / pin / net / runtime)


def _reference_graph(components):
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
        nets.append(
            {
                "name": net,
                "pins": [
                    {"component": comp["id"], "pin": pin["name"]}
                    for comp in comps
                    for pin in comp["pins"]
                    if pin["net"] == net
                ],
                "ground": net == "0",
            }
        )
    return {
        "schema": "scopesense.circuit_graph/1",
        "page": 1,
        "figure": {"id": "page-1-figure-1", "bbox": [0, 0, 0, 0]},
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


def _inject_gap(primitives, gap_size, selector, kind="corner"):
    wires = [
        index
        for index, primitive in enumerate(primitives)
        if primitive.get("type") == "line"
        and primitive.get("role") == "wire"
        and primitive.get("kind") == "wire"
    ]
    if kind == "corner":
        candidates = []
        for ai in range(len(wires)):
            i = wires[ai]
            pa, pb = primitives[i]["points"]
            vi = (pb[0] - pa[0], pb[1] - pa[1])
            li = math.hypot(*vi)
            if li < 4.0:
                continue
            ui = (vi[0] / li, vi[1] / li)
            for bj in range(ai + 1, len(wires)):
                j = wires[bj]
                qa, qb = primitives[j]["points"]
                vj = (qb[0] - qa[0], qb[1] - qa[1])
                lj = math.hypot(*vj)
                if lj < 4.0:
                    continue
                uj = (vj[0] / lj, vj[1] / lj)
                if abs(ui[0] * uj[0] + ui[1] * uj[1]) > 0.2:
                    continue
                for pi, point_i in enumerate((pa, pb)):
                    for pj, point_j in enumerate((qa, qb)):
                        if math.dist(point_i, point_j) > 0.05:
                            continue
                        shared = point_i
                        # Only simple degree-2 joints are perturbed; picking a
                        # 3-way junction would leave an unintended stub.
                        incident = 0
                        for k, primitive in enumerate(primitives):
                            if primitive.get("type") != "line" or primitive.get("role") != "wire":
                                continue
                            ka, kb = primitive["points"]
                            if (
                                math.dist(ka, shared) <= 0.08
                                or math.dist(kb, shared) <= 0.08
                                or _point_segment_distance(shared, ka, kb) <= 0.08
                            ):
                                incident += 1
                        if incident != 2:
                            continue
                        candidates.append((i, pi, j, pj, shared, ui, uj))
        if not candidates:
            return False
        i, pi, j, pj, shared, ui, uj = candidates[selector % len(candidates)]
        # Shorten both ends by delta so endpoint separation becomes gap_size.
        delta = gap_size / math.sqrt(2.0)
        for index, endpoint_index, axis in ((i, pi, ui), (j, pj, uj)):
            other_index = 1 - endpoint_index
            other = primitives[index]["points"][other_index]
            length = math.dist(shared, other)
            if length <= delta + 0.5:
                return False
            direction_to_other = (
                (other[0] - shared[0]) / length,
                (other[1] - shared[1]) / length,
            )
            new_point = (
                shared[0] + delta * direction_to_other[0],
                shared[1] + delta * direction_to_other[1],
            )
            primitives[index]["points"][endpoint_index] = new_point
        return True
    if kind == "collinear":
        candidates = []
        for ai in range(len(wires)):
            i = wires[ai]
            pa, pb = primitives[i]["points"]
            for bj in range(ai + 1, len(wires)):
                j = wires[bj]
                qa, qb = primitives[j]["points"]
                vi = (pb[0] - pa[0], pb[1] - pa[1])
                li = math.hypot(*vi)
                vj = (qb[0] - qa[0], qb[1] - qa[1])
                lj = math.hypot(*vj)
                if li < 4.0 or lj < 4.0:
                    continue
                ui = (vi[0] / li, vi[1] / li)
                uj = (vj[0] / lj, vj[1] / lj)
                if abs(ui[0] * uj[1] - ui[1] * uj[0]) > 0.15:
                    continue
                if abs(ui[0] * uj[0] + ui[1] * uj[1]) < 0.8:
                    continue
                for pi, point_i in enumerate((pa, pb)):
                    for pj, point_j in enumerate((qa, qb)):
                        if math.dist(point_i, point_j) <= 0.05:
                            candidates.append((i, pi, j, pj, point_i, ui))
        if not candidates:
            return False
        i, pi, j, pj, shared, ui = candidates[selector % len(candidates)]
        delta = gap_size / 2.0
        for index, endpoint_index in ((i, pi), (j, pj)):
            other_index = 1 - endpoint_index
            other = primitives[index]["points"][other_index]
            length = math.dist(shared, other)
            if length <= delta + 0.5:
                return False
            direction_to_other = (
                (other[0] - shared[0]) / length,
                (other[1] - shared[1]) / length,
            )
            primitives[index]["points"][endpoint_index] = (
                shared[0] + delta * direction_to_other[0],
                shared[1] + delta * direction_to_other[1],
            )
        return True
    if kind == "T":
        candidates = []
        for ai, i in enumerate(wires):
            pa, pb = primitives[i]["points"]
            vi = (pb[0] - pa[0], pb[1] - pa[1])
            li = math.hypot(*vi)
            if li < 4.0:
                continue
            ui = (vi[0] / li, vi[1] / li)
            for bj, j in enumerate(wires):
                if ai == bj:
                    continue
                qa, qb = primitives[j]["points"]
                vj = (qb[0] - qa[0], qb[1] - qa[1])
                lj = math.hypot(*vj)
                if lj < 4.0:
                    continue
                uj = (vj[0] / lj, vj[1] / lj)
                if abs(ui[0] * uj[0] + ui[1] * uj[1]) > 0.2:
                    continue
                for pi, point in enumerate((pa, pb)):
                    if _point_segment_distance(point, qa, qb) <= 0.05:
                        # Ensure not at trunk endpoints and a clean T only.
                        dqa, dqb = math.dist(point, qa), math.dist(point, qb)
                        if dqa < 0.2 or dqb < 0.2:
                            continue
                        incident_end = 0
                        for k, primitive in enumerate(primitives):
                            if primitive.get("type") != "line" or primitive.get("role") != "wire":
                                continue
                            ka, kb = primitive["points"]
                            if math.dist(ka, point) <= 0.08 or math.dist(kb, point) <= 0.08:
                                incident_end += 1
                        if incident_end != 1:
                            continue
                        candidates.append((i, pi, point, j))
        if not candidates:
            return False
        i, pi, point, j = candidates[selector % len(candidates)]
        other = primitives[i]["points"][1 - pi]
        length = math.dist(point, other)
        if length <= gap_size + 0.5:
            return False
        direction = (
            (other[0] - point[0]) / length,
            (other[1] - point[1]) / length,
        )
        primitives[i]["points"][pi] = (
            point[0] + gap_size * direction[0],
            point[1] + gap_size * direction[1],
        )
        return True
    return False


def _build_end_to_end_specs():
    recipes = [
        {"name": "baseline", "placement": "center"},
        {"name": "scale085", "scale": 0.85},
        {"name": "scale065", "scale": 0.65},
        {"name": "scale125", "scale": 1.25},
        {"name": "scale145", "scale": 1.45},
        {"name": "rotate90", "rotation": 90},
        {"name": "rotate180", "rotation": 180},
        {"name": "rotate270", "rotation": 270, "placement": "top_left"},
        {"name": "mirror_x", "mirror_x": True},
        {"name": "mirror_y", "mirror_y": True},
        {"name": "mirror_xy_scale085", "mirror_x": True, "mirror_y": True, "scale": 0.85},
        {"name": "split_wires2", "split_wires": 2},
        {"name": "split_wires4", "split_wires": 4},
        {"name": "split_symbols", "split_symbols": True},
        {"name": "colors_blue_thin", "color": 1, "width": 0.8},
        {"name": "colors_red_thick", "color": 2, "width": 2.0},
        {"name": "gap_corner", "inject_gap": ("corner", 0.8), "width": 1.0},
        {
            "name": "gap_corner_rotated_scaled",
            "inject_gap": ("corner", 1.0),
            "rotation": 90,
            "scale": 0.85,
            "width": 1.0,
        },
        {
            "name": "gap_collinear",
            "inject_gap": ("collinear", 0.9),
            "width": 1.0,
        },
        {
            "name": "gap_T_branch",
            "inject_gap": ("T", 0.8),
            "mirror_x": True,
            "width": 1.0,
        },
    ]
    templates = ["rc_zigzag", "rc_box", "diode_rectifier", "opamp_inverting", "bjt_ce"]
    specs = []
    for template in templates:
        for recipe_index, recipe in enumerate(recipes):
            for ground_style in ("bars", "triangle"):
                spec = dict(recipe)
                spec["template"] = template
                spec["ground_style"] = ground_style
                spec["recipe_index"] = recipe_index
                spec["id"] = (
                    f"pdf_{len(specs):03d}_{template}_{recipe['name']}_{ground_style}"
                )
                spec["seed"] = _seed_for(BASE_SEED, spec["id"])
                specs.append(spec)
    return specs


def generate_end_to_end_suite(out_dir, *, seed=BASE_SEED):
    from tools import metamorphic_bench as mb

    out_dir = Path(out_dir)
    pdf_dir = out_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    specs = _build_end_to_end_specs()
    manifest = []
    for spec in specs:
        recipe = {
            key: value
            for key, value in spec.items()
            if key
            not in (
                "template",
                "ground_style",
                "recipe_index",
                "id",
                "seed",
                "inject_gap",
                "name",
            )
        }
        recipe["_recipe_index"] = spec.get("recipe_index", 0)
        scene = mb._template_scene(spec["template"], ground_style=spec["ground_style"])
        reference = _reference_graph(scene.components)
        primitives = []
        for primitive in scene.primitives:
            item = dict(primitive)
            if item["type"] == "text":
                item["points"] = None
            elif item["type"] in ("line", "polyline"):
                item["points"] = list(item["points"])
            primitives.append(item)
        gap_injected = False
        if spec.get("inject_gap"):
            gap_kind, gap_size = spec["inject_gap"]
            gap_injected = _inject_gap(
                primitives, gap_size, spec.get("recipe_index", 0), gap_kind
            )
            if not gap_injected and gap_kind != "corner":
                gap_injected = _inject_gap(
                    primitives, gap_size, spec.get("recipe_index", 1) + 1, "corner"
                )
        prepared = mb._prepare_primitives(
            type("SceneView", (), {"primitives": primitives})(),
            recipe,
            spec["seed"],
            {},
        )
        placed = mb._transform_primitives(prepared, recipe, spec["seed"])
        pdf_bytes = mb.render_scene_pdf(placed, recipe)
        pdf_path = pdf_dir / f"{spec['id']}.pdf"
        pdf_path.write_bytes(pdf_bytes)
        features = [
            f"template_{spec['template']}",
            f"ground_{spec['ground_style']}",
            f"recipe_{spec.get('name', 'recipe')}",
        ]
        if spec.get("scale"):
            features.append("scale")
        if spec.get("rotation"):
            features.append("rotation")
        if spec.get("mirror_x") or spec.get("mirror_y"):
            features.append("mirror")
        if spec.get("split_wires"):
            features.append("split_wires")
        if spec.get("split_symbols"):
            features.append("split_symbols")
        if spec.get("inject_gap"):
            features.append(f"inject_gap_{spec['inject_gap'][0]}")
            features.append(f"gap_injected_{str(gap_injected).lower()}")
        manifest.append(
            {
                "id": spec["id"],
                "index": len(manifest),
                "template": spec["template"],
                "recipe": spec.get("name", ""),
                "ground_style": spec["ground_style"],
                "seed": spec["seed"],
                "features": features,
                "gap_injected": gap_injected,
                "pdf": pdf_path.relative_to(out_dir).as_posix(),
                "pdf_sha256": _sha256(pdf_bytes),
                "reference_graph": reference,
            }
        )
    manifest_path = out_dir / "end_to_end_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema": "scopesense.gap_guard_end_to_end/1",
                "base_seed": seed,
                "variation_count": len(manifest),
                "variations": manifest,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return {"manifest_path": manifest_path, "manifest": manifest}


def _evaluate_end_to_end(pdf_root, manifest_path, *, extractor=None):
    from lab.graph_diff import compare_graphs
    from lab.local_import import local_handout
    from tools import eval_circuits
    from tools.night_bench import guarded_graph_matcher

    run_extractor = extractor or local_handout
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    rows = []
    with guarded_graph_matcher():
        for variation in manifest["variations"]:
            pdf_path = Path(pdf_root) / variation["pdf"]
            raw = pdf_path.read_bytes()
            started = time.perf_counter()
            error_type = ""
            error_message = ""
            circuits = []
            try:
                result = run_extractor(raw)
                circuits = result.get("circuits", []) if isinstance(result, dict) else []
            except Exception as exc:
                error_type = type(exc).__name__
                error_message = str(exc)[:240]
            elapsed = time.perf_counter() - started
            candidates = [
                circuit
                for circuit in circuits
                if isinstance(circuit, dict) and int(circuit.get("page") or 0) == 1
            ]
            candidate = candidates[0] if candidates else None
            row = {
                "id": variation["id"],
                "index": variation["index"],
                "template": variation["template"],
                "recipe": variation["recipe"],
                "ground_style": variation["ground_style"],
                "features": variation["features"],
                "captured": False,
                "abstained": True,
                "exact_graph": False,
                "strict_exact": False,
                "component_precision": 0.0,
                "component_recall": 0.0,
                "pin_matches": 0,
                "pin_total": 0,
                "pin_accuracy": 0.0,
                "net_matches": 0,
                "net_total": 0,
                "net_accuracy": 0.0,
                "component_matched": 0,
                "component_found": 0,
                "components_expected": len(
                    variation["reference_graph"].get("components") or []
                ),
                "graph_confidence": 0.0,
                "graph_unknowns": 0,
                "graph_warnings": 0,
                "wrong_confident": False,
                "error_type": error_type,
                "error_message": error_message,
                "error_codes": [],
                "seconds": round(elapsed, 4),
            }
            reference = variation["reference_graph"]
            ref_components = reference.get("components") or []
            row["pin_total"] = sum(len(c.get("pins") or []) for c in ref_components)
            row["net_total"] = len(
                {
                    pin.get("net")
                    for comp in ref_components
                    for pin in comp.get("pins") or []
                    if pin.get("net") is not None and str(pin.get("net")).strip()
                }
            )
            if candidate is None:
                rows.append(row)
                continue
            graph = candidate.get("graph") or eval_circuits.graph_from_netlist(
                candidate.get("netlist")
            )
            if not graph.get("components"):
                rows.append(row)
                continue
            row["captured"] = True
            row["abstained"] = False
            row["component_found"] = len(graph.get("components") or [])
            diff = compare_graphs(reference, graph)
            warnings = diff.get("warnings") or []
            codes = sorted({w.get("code") for w in warnings if w.get("code")})
            ref_by_id = {c.get("id"): c for c in ref_components}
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
            exact = bool(diff.get("exact"))
            strict = exact and fidelity
            unknowns = len(graph.get("unknowns") or [])
            graph_warnings = len(graph.get("warnings") or [])
            confidence = float(graph.get("confidence") or 0.0)
            wrong_confident = bool(
                not strict
                and unknowns + graph_warnings == 0
                and confidence >= CONFIDENT_THRESHOLD
            )
            row.update(
                {
                    "exact_graph": exact,
                    "strict_exact": strict,
                    "component_precision": diff.get("component_precision", 0.0),
                    "component_recall": diff.get("component_recall", 0.0),
                    "component_matched": diff.get("component_matched", 0),
                    "pin_matches": diff.get("pin_matches", 0),
                    "pin_total": diff.get("pin_total", 0),
                    "pin_accuracy": diff.get("pin_accuracy", 0.0),
                    "net_matches": diff.get("net_matches", 0),
                    "net_total": diff.get("net_total", 0),
                    "net_accuracy": diff.get("net_accuracy", 0.0),
                    "graph_confidence": round(confidence, 4),
                    "graph_unknowns": unknowns,
                    "graph_warnings": graph_warnings,
                    "wrong_confident": wrong_confident,
                    "error_codes": codes,
                }
            )
            rows.append(row)
    return rows, manifest


def summarize_end_to_end(rows):
    total = len(rows)
    if not total:
        return {"status": "unavailable", "variations": 0}
    seconds = [row["seconds"] for row in rows]
    matched = sum(row["component_matched"] for row in rows)
    found = sum(row["component_found"] for row in rows)
    expected = sum(row["components_expected"] for row in rows)
    pin_matches = sum(row["pin_matches"] for row in rows)
    pin_total = sum(row["pin_total"] for row in rows)
    net_matches = sum(row["net_matches"] for row in rows)
    net_total = sum(row["net_total"] for row in rows)
    by_recipe = {}
    for recipe in dict.fromkeys(row["recipe"] for row in rows):
        subset = [row for row in rows if row["recipe"] == recipe]
        by_recipe[recipe] = {
            "variations": len(subset),
            "exact": sum(bool(row["strict_exact"]) for row in subset),
            "exact_rate": _ratio(
                sum(bool(row["strict_exact"]) for row in subset), len(subset)
            ),
            "wrong_confident": sum(bool(row["wrong_confident"]) for row in subset),
            "abstained": sum(bool(row["abstained"]) for row in subset),
        }
    return {
        "status": "ok",
        "variations": total,
        "captured": sum(bool(row["captured"]) for row in rows),
        "abstained": sum(bool(row["abstained"]) for row in rows),
        "exact_graph_count": sum(bool(row["strict_exact"]) for row in rows),
        "exact_graph_rate": _ratio(
            sum(bool(row["strict_exact"]) for row in rows), total
        ),
        "component_precision": _ratio(matched, found) or 0.0,
        "component_recall": _ratio(matched, expected) or 0.0,
        "pin_accuracy": _ratio(pin_matches, pin_total) or 0.0,
        "net_accuracy": _ratio(net_matches, net_total) or 0.0,
        "wrong_confident_count": sum(bool(row["wrong_confident"]) for row in rows),
        "wrong_confident_rate": _ratio(
            sum(bool(row["wrong_confident"]) for row in rows), total
        ),
        "abstention_rate": _ratio(
            sum(bool(row["abstained"]) for row in rows), total
        ),
        "mean_seconds": round(statistics.mean(seconds), 4),
        "median_seconds": round(statistics.median(seconds), 4),
        "total_seconds": round(sum(seconds), 4),
        "by_recipe": by_recipe,
    }


def run_benchmark(
    *,
    out_dir=DEFAULT_OUT,
    seed=BASE_SEED,
    guard_variants=32,
    end_to_end=True,
    extractor=None,
    write=True,
):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    specs = build_variation_specs(seed=seed, variants_per_family=guard_variants)
    started = time.perf_counter()
    guard_rows = evaluate_guard_fixtures(specs)
    guard_summary = summarize_guard(guard_rows)
    result = {
        "schema": "scopesense.gap_guard_results/1",
        "base_seed": seed,
        "guard": {
            "summary": guard_summary,
            "rows": guard_rows,
            "manifest": {
                "variation_count": len(specs),
                "families": list(FAMILY_BUILDERS),
                "categories": FAMILY_CATEGORIES,
                "variants_per_family": guard_variants,
                "seeds": [
                    {
                        "id": spec["id"],
                        "seed": spec["seed"],
                        "transform": spec["transform"],
                    }
                    for spec in specs
                ],
            },
        },
        "end_to_end": {"status": "not_requested", "variations": 0},
    }
    if end_to_end:
        generated = generate_end_to_end_suite(out_dir, seed=seed)
        rows, manifest = _evaluate_end_to_end(
            out_dir, generated["manifest_path"], extractor=extractor
        )
        result["end_to_end"] = {
            "status": "ok",
            "manifest_path": str(generated["manifest_path"]),
            "variation_count": manifest["variation_count"],
            "summary": summarize_end_to_end(rows),
            "rows": rows,
            "seeds": [
                {
                    "id": item["id"],
                    "seed": item["seed"],
                    "pdf_sha256": item["pdf_sha256"],
                    "reference_sha256": _sha256(
                        json.dumps(item["reference_graph"], sort_keys=True).encode()
                    ),
                }
                for item in manifest["variations"]
            ],
        }
    result["runtime_seconds"] = round(time.perf_counter() - started, 4)
    result["variation_totals"] = {
        "guard_fixtures": guard_summary["variations"],
        "end_to_end_pdfs": result["end_to_end"].get("variation_count", 0),
        "total": guard_summary["variations"]
        + result["end_to_end"].get("variation_count", 0),
    }
    seed_manifest_path = out_dir / "gap_guard_seed_manifest.json"
    seed_manifest = {
        "schema": "scopesense.gap_guard_seeds/1",
        "base_seed": seed,
        "guard": result["guard"]["manifest"],
        "end_to_end": {
            "variation_count": result["end_to_end"].get("variation_count", 0),
            "seeds": result["end_to_end"].get("seeds", []),
        },
    }
    result["outputs"] = {
        "results": str(out_dir / "gap_guard_results.json"),
        "summary": str(out_dir / "gap_guard_summary.md"),
        "seed_manifest": str(seed_manifest_path),
    }
    if write:
        (out_dir / "gap_guard_results.json").write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8"
        )
        (out_dir / "gap_guard_summary.md").write_text(
            _markdown_summary(result), encoding="utf-8"
        )
        seed_manifest_path.write_text(
            json.dumps(seed_manifest, indent=2) + "\n", encoding="utf-8"
        )
    return result


def _markdown_summary(result):
    guard = result["guard"]["summary"]
    e2e = result["end_to_end"]
    lines = [
        "# Phase 3 gap guard stress summary",
        "",
        "Deterministic independent geometry fixtures and end-to-end PDF cases; separate from",
        "Phase 1/2 benchmark artifacts.",
        "",
        "## Guard fixtures",
        "",
        f"- variations: {guard['variations']}",
        f"- bridge TP / FP / FN: {guard['bridge_tp']} / {guard['bridge_fp']} / {guard['bridge_fn']}",
        f"- bridge precision / recall: {guard.get('bridge_precision')} / {guard.get('bridge_recall')}",
        f"- false-positive variations: {guard['false_positive_variations']} "
        f"({guard.get('false_positive_rate')})",
        f"- false-negative variations: {guard['false_negative_variations']} "
        f"({guard.get('false_negative_rate')})",
        f"- connectivity exact: {guard['connectivity_exact_count']}/{guard['variations']} "
        f"({guard.get('connectivity_exact_rate')})",
        f"- pin accuracy: {guard.get('pin_accuracy')}; segment accuracy: "
        f"{guard.get('segment_accuracy')}",
        f"- false component short connections: {guard.get('component_short_false_connections')}",
        f"- mean / median / total seconds: {guard.get('mean_seconds')} / "
        f"{guard.get('median_seconds')} / {guard.get('total_seconds')}",
        "",
        "| Category | Cases | TP | FP | FN | Exact rate | Pin acc | Short FP |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, item in guard["by_category"].items():
        lines.append(
            f"| {name} | {item['variations']} | {item['bridge_tp']} | {item['bridge_fp']} "
            f"| {item['bridge_fn']} | {item['connectivity_exact_rate']} "
            f"| {item['pin_accuracy']} | {item['component_short_false_connections']} |"
        )
    lines.extend(["", "## End-to-end PDF suite", ""])
    if e2e.get("status") == "ok":
        summary = e2e["summary"]
        lines.extend(
            [
                f"- variations: {summary['variations']}",
                f"- exact graph: {summary['exact_graph_count']}/{summary['variations']} "
                f"({summary.get('exact_graph_rate')})",
                f"- component precision / recall: {summary.get('component_precision')} / "
                f"{summary.get('component_recall')}",
                f"- pin / net accuracy: {summary.get('pin_accuracy')} / "
                f"{summary.get('net_accuracy')}",
                f"- wrong confident: {summary.get('wrong_confident_count')} "
                f"({summary.get('wrong_confident_rate')})",
                f"- mean / total seconds: {summary.get('mean_seconds')} / "
                f"{summary.get('total_seconds')}",
            ]
        )
    else:
        lines.append("- not run")
    lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--seed", type=int, default=BASE_SEED)
    parser.add_argument("--guard-variants", type=int, default=32)
    parser.add_argument("--guard-only", action="store_true")
    args = parser.parse_args(argv)
    result = run_benchmark(
        out_dir=args.out_dir,
        seed=args.seed,
        guard_variants=args.guard_variants,
        end_to_end=not args.guard_only,
    )
    guard = result["guard"]["summary"]
    print(
        f"guard: variations={guard['variations']} TP/FP/FN="
        f"{guard['bridge_tp']}/{guard['bridge_fp']}/{guard['bridge_fn']} "
        f"exact={guard['connectivity_exact_count']}/{guard['variations']} "
        f"short_fp={guard['component_short_false_connections']} "
        f"mean_s={guard['mean_seconds']}"
    )
    if guard["false_positive_variations"] or guard["false_negative_variations"]:
        print("guard failure categories:")
        for name, item in guard["by_category"].items():
            if (
                item["false_positive_variations"]
                or item["false_negative_variations"]
                or item["component_short_false_connections"]
            ):
                print(f"  {name}: {item}")
    e2e = result["end_to_end"]
    if e2e.get("status") == "ok":
        summary = e2e["summary"]
        print(
            f"end_to_end: variations={summary['variations']} "
            f"exact={summary['exact_graph_count']}/{summary['variations']} "
            f"pin={summary['pin_accuracy']} net={summary['net_accuracy']} "
            f"wrong_confident={summary['wrong_confident_count']} "
            f"mean_s={summary['mean_seconds']}"
        )
    print(f"total variations: {result['variation_totals']}")
    print(f"Wrote {result['outputs']['results']} and {result['outputs']['summary']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

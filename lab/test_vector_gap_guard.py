"""Focused tests for the geometry-aware wire gap guard."""

import math

from django.test import SimpleTestCase

from . import vector_engine as ve
from . import vector_gap_guard as vg


def _stroke_widths(ids, width=1.0):
    return [{"stroke": {"id": sid, "width": width}, "segments": []} for sid in ids]


def _seg(sid, a, b):
    return (sid, (float(a[0]), float(a[1])), (float(b[0]), float(b[1])))


def _pin(name, point, net=""):
    return {"name": name, "point": (float(point[0]), float(point[1])), "net": net}


def _component(kind, bbox, pins):
    return {"kind": kind, "bbox": bbox, "pins": pins}


class GapGuardStressSuiteTests(SimpleTestCase):
    def test_stress_generator_is_deterministic_and_large_enough(self):
        from tools import gap_guard_bench

        first = gap_guard_bench.build_variation_specs()
        second = gap_guard_bench.build_variation_specs()
        self.assertGreaterEqual(len(first), 500)
        self.assertEqual(
            [(item["id"], item["seed"], item["transform"]) for item in first],
            [(item["id"], item["seed"], item["transform"]) for item in second],
        )
        self.assertEqual(
            len({item["id"] for item in first}), len(first)
        )
        families = {item["family"] for item in first}
        for required in (
            "component_gap_capacitor",
            "component_gap_resistor",
            "component_gap_inductor",
            "component_gap_diode",
            "l_slack",
            "t_slack",
            "collinear_slack",
            "threshold_true_repair",
            "threshold_open_gap",
            "crossing_no_dot",
            "crossing_dot",
            "short_complete_capacitor",
            "close_components_open",
            "chained_fragment_open",
            "chain_hop_open",
        ):
            self.assertIn(required, families)
        end_to_end = gap_guard_bench._build_end_to_end_specs()
        self.assertGreaterEqual(len(end_to_end), 50)
        self.assertEqual(
            len({item["id"] for item in end_to_end}), len(end_to_end)
        )

    def test_all_guard_stress_fixtures_pass(self):
        from tools import gap_guard_bench

        specs = gap_guard_bench.build_variation_specs()
        rows = gap_guard_bench.evaluate_guard_fixtures(specs)
        summary = gap_guard_bench.summarize_guard(rows)
        self.assertEqual(summary["variations"], len(specs))
        self.assertEqual(summary["bridge_fp"], 0, summary["by_category"])
        self.assertEqual(summary["bridge_fn"], 0, summary["by_category"])
        self.assertEqual(summary["component_short_false_connections"], 0)
        self.assertEqual(summary["connectivity_exact_count"], len(specs))
        self.assertEqual(summary["pin_correct"], summary["pin_total"])
        self.assertGreater(summary["bridge_tp"], 0)


class GapGuardRepairTests(SimpleTestCase):
    def test_legacy_signature_repairs_corner_t_and_collinear_slack(self):
        segments = [
            _seg(1, (0, 0), (10, 0)),
            _seg(2, (10.4, 0.4), (10.4, 10)),
        ]
        bridges = ve._wire_gap_bridges(segments)
        self.assertEqual(len(bridges), 1)
        self.assertEqual(set(bridges[0]["strokes"]), {1, 2})
        self.assertAlmostEqual(bridges[0]["gap"], math.hypot(0.4, 0.4), places=4)
        self.assertEqual(bridges[0]["relation"], "corner")
        self.assertIn("p", bridges[0])
        self.assertIn("q", bridges[0])
        self.assertIn("mid", bridges[0])

        t_segments = [
            _seg(1, (0, 0), (20, 0)),
            _seg(2, (8, 0.5), (8, 10)),
        ]
        bridges = ve._wire_gap_bridges(t_segments)
        self.assertEqual(len(bridges), 1)
        self.assertEqual(bridges[0]["relation"], "T")

        collinear = [
            _seg(1, (0, 0), (10, 0)),
            _seg(2, (10.6, 0), (20, 0)),
        ]
        bridges = ve._wire_gap_bridges(collinear)
        self.assertEqual(len(bridges), 1)
        self.assertEqual(bridges[0]["relation"], "collinear")

        too_wide = [
            _seg(1, (0, 0), (10, 0)),
            _seg(2, (13.1, 0), (20, 0)),
        ]
        self.assertEqual(ve._wire_gap_bridges(too_wide), [])

    def test_rotation_mirror_and_line_width_do_not_change_slack_repair(self):
        base_segments = [
            _seg(1, (0, 0), (10, 0)),
            _seg(2, (10.4, 0.4), (10.4, 10)),
        ]
        angle = math.radians(57)
        ca, sa = math.cos(angle), math.sin(angle)

        def transform(point):
            x = -point[0] if point[0] else point[0]
            y = -point[1] * 0.9
            return (round(x * ca - y * sa + 90, 6), round(x * sa + y * ca + 40, 6))

        segments = [
            (sid, transform(a), transform(b))
            for sid, a, b in base_segments
        ]
        widths = _stroke_widths([1, 2], width=1.8)
        bridges = vg.find_gap_bridges(segments, wire_strokes=widths)
        self.assertEqual(len(bridges), 1)
        self.assertEqual(set(bridges[0]["strokes"]), {1, 2})
        self.assertAlmostEqual(bridges[0]["line_width"], 1.8, places=4)


class GapGuardSafetyTests(SimpleTestCase):
    def test_independent_parallel_perpendicular_and_crossing_wires_stay_open(self):
        parallel = [
            _seg(1, (0, 0), (10, 0)),
            _seg(2, (10, 1.2), (20, 1.2)),
        ]
        self.assertEqual(vg.find_gap_bridges(parallel, wire_strokes=_stroke_widths([1, 2])), [])

        lateral = [
            _seg(1, (0, 0), (10, 0)),
            _seg(2, (10.6, 1.5), (20, 1.5)),
        ]
        self.assertEqual(vg.find_gap_bridges(lateral, wire_strokes=_stroke_widths([1, 2])), [])

        crossing = [
            _seg(1, (0, 0), (20, 0)),
            _seg(2, (10, 0.6), (10, -10)),
        ]
        self.assertEqual(vg.find_gap_bridges(crossing, wire_strokes=_stroke_widths([1, 2])), [])

        # A dotted/undotted crossing itself is not a gap candidate; dots are
        # provided separately by the engine and are not converted into bridges.
        crossing_dot = [
            _seg(1, (0, 0), (20, 0)),
            _seg(2, (10, -10), (10, 10)),
        ]
        result = vg.analyze_gap_bridges(
            crossing_dot,
            wire_strokes=_stroke_widths([1, 2]),
            dots=[{"point": (10, 0)}],
        )
        self.assertEqual(result["bridges"], [])

    def test_component_terminal_gaps_never_short_capacitor_resistor_inductor_diode(self):
        for kind in ("C", "R", "L", "D"):
            for pin_gap in (1.2, 2.2, 2.6):
                half = pin_gap / 2.0
                width = 7.0 if kind == "C" else 4.0
                components = [
                    _component(
                        kind,
                        (-width, -half, width, half),
                        [_pin("a", (0, half)), _pin("b", (0, -half))],
                    )
                ]
                segments = [
                    _seg(1, (0, half), (0, half + 10)),
                    _seg(2, (0, -half), (0, -half - 10)),
                ]
                result = vg.analyze_gap_bridges(
                    segments,
                    components=components,
                    wire_strokes=_stroke_widths([1, 2], width=1.0),
                )
                self.assertEqual(
                    result["bridges"], [], f"{kind} gap {pin_gap} was bridged"
                )

    def test_explicit_complete_short_is_left_cost_and_component_pins_share_node(self):
        components = [
            _component(
                "C",
                (-7, -1.2, 7, 1.2),
                [_pin("a", (0, 1.2), "S"), _pin("b", (0, -1.2), "S")],
            )
        ]
        segments = [
            _seg(1, (0, 1.2), (0, 11.2)),
            _seg(2, (0, -1.2), (0, -11.2)),
            _seg(3, (0, 1.2), (0, -1.2)),
        ]
        result = vg.analyze_gap_bridges(
            segments,
            components=components,
            wire_strokes=_stroke_widths([1, 2, 3]),
        )
        self.assertEqual(result["bridges"], [])
        # The explicit short stroke remains in the caller's input/reference
        # geometry (the guard only returns candidate bridges to append).
        self.assertIn(_seg(3, (0, 1.2), (0, -1.2)), segments)

    def test_chained_fragments_and_chain_hop_are_rejected(self):
        components = [
            _component(
                "C",
                (-7, -1, 7, 1),
                [_pin("a", (0, 1)), _pin("b", (0, -1))],
            )
        ]
        fragments = [
            _seg(1, (0, 1), (0, 8)),
            _seg(2, (0, -1), (0, -8)),
            _seg(3, (0, -0.5), (5, -0.5)),
        ]
        result = vg.analyze_gap_bridges(
            fragments,
            components=components,
            wire_strokes=_stroke_widths([1, 2, 3]),
        )
        self.assertEqual(result["bridges"], [])

        chain_hop = [
            _seg(1, (-10, 0), (0, 0)),
            _seg(2, (4, 0), (14, 0)),
            _seg(3, (2, -2), (2, 2)),
        ]
        for scale, width in ((1.0, 1.0), (0.55, 0.6), (1.8, 2.4)):
            scaled = [
                (sid, (a[0] * scale, a[1] * scale), (b[0] * scale, b[1] * scale))
                for sid, a, b in chain_hop
            ]
            result = vg.analyze_gap_bridges(
                scaled, wire_strokes=_stroke_widths([1, 2, 3], width=width)
            )
            self.assertEqual(result["bridges"], [])

    def test_bridge_through_component_body_or_pin_wire_is_rejected(self):
        components = [
            _component(
                "C",
                (-7, -2, 7, 2),
                [_pin("a", (0, 2)), _pin("b", (0, -2))],
            )
        ]
        # Floating wire gap in the component core.
        core_cross = [
            _seg(1, (0, 2), (0, 12)),
            _seg(2, (0, -2), (0, -12)),
            _seg(3, (-10, 0), (-0.5, 0)),
            _seg(4, (0.5, 0), (10, 0)),
        ]
        self.assertEqual(
            vg.find_gap_bridges(
                core_cross,
                components=components,
                wire_strokes=_stroke_widths([1, 2, 3, 4]),
            ),
            [],
        )
        # Wire attached to a pin must not be bridged through the body to a
        # floating segment inside the footprint.
        pin_into_body = [
            _seg(1, (0, 2), (0, 10)),
            _seg(2, (0, -2), (0, -10)),
            _seg(3, (0, 5), (0, -0.5)),
            _seg(4, (1, 0), (10, 0)),
        ]
        self.assertEqual(
            vg.find_gap_bridges(
                pin_into_body,
                components=components,
                wire_strokes=_stroke_widths([1, 2, 3, 4]),
            ),
            [],
        )

    def test_close_components_do_not_get_a_synthetic_connection(self):
        components = [
            _component(
                "R",
                (-10, -2, 0, 2),
                [_pin("a", (-10, 0)), _pin("b", (0, 0))],
            ),
            _component(
                "R",
                (2.2, -2, 12.2, 2),
                [_pin("a", (2.2, 0)), _pin("b", (12.2, 0))],
            ),
        ]
        segments = [
            _seg(1, (0, 0), (0.77, 0)),
            _seg(2, (2.2, 0), (1.43, 0)),
            _seg(3, (-10, 0), (-20, 0)),
            _seg(4, (12.2, 0), (22.2, 0)),
        ]
        self.assertEqual(
            vg.find_gap_bridges(
                segments,
                components=components,
                wire_strokes=_stroke_widths([1, 2, 3, 4], width=0.6),
            ),
            [],
        )

    def test_line_width_and_scale_evidence_for_ambiguous_free_gap(self):
        segments = [
            _seg(1, (0, 0), (20, 0)),
            _seg(2, (22.5, 0), (40, 0)),
        ]
        # Same 2.5 pt gap: hairline free wires are ambiguous and rejected,
        # normal-width wires are repaired.
        self.assertEqual(
            vg.find_gap_bridges(segments, wire_strokes=_stroke_widths([1, 2], width=0.3)),
            [],
        )
        bridges = vg.find_gap_bridges(
            segments, wire_strokes=_stroke_widths([1, 2], width=1.0)
        )
        self.assertEqual(len(bridges), 1)
        # A large nearby component supplies geometric-scale evidence for thin
        # lines (but the gap is still capped by max_gap=2.8).
        components = [
            _component(
                "R",
                (-25, -10, 25, -8),
                [_pin("a", (-25, -9)), _pin("b", (25, -9))],
            )
        ]
        bridges = vg.find_gap_bridges(
            segments,
            components=components,
            wire_strokes=_stroke_widths([1, 2], width=0.3),
        )
        self.assertEqual(len(bridges), 1)
        self.assertLessEqual(bridges[0]["gap"], 2.8)

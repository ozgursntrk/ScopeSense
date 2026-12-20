"""Synthetic geometry tests for the general vector engine and shared graph.

None of these fixtures come from a course handout: every stroke is generated in
page space, so the tests guard rotation/scale-independent behaviour rather
than a known handout layout.
"""

import math

from django.test import SimpleTestCase

from . import circuit_graph as cg
from . import vector_engine as ve


def stroke(sid, points, *, closed=False, filled=False, stroked=True, width=1.0):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return {
        "id": sid,
        "points": tuple((float(x), float(y)) for x, y in points),
        "closed": closed,
        "curved": False,
        "filled": filled,
        "stroked": stroked,
        "stroke": (0, 0, 0, 255) if stroked else None,
        "fill": (0, 0, 0, 255) if filled else None,
        "width": width,
        "bbox": (min(xs), min(ys), max(xs), max(ys)),
    }


class VectorPrimitiveTests(SimpleTestCase):
    def test_zigzag_body_is_split_from_attached_wire(self):
        # Horizontal resistor body followed by a vertical and horizontal wire.
        points = [
            (0, 0), (5, 5), (10, -5), (15, 5), (20, -5), (25, 0),
            (25, 20), (40, 20),
        ]
        body = ve.find_zigzag_body(points)
        self.assertIsNotNone(body)
        self.assertAlmostEqual(body["length"], 25.0, places=3)
        self.assertEqual((body["start"], body["end"]), (0, 5))

        active = [stroke(0, points)]
        resistors, used, leftovers = ve._find_resistors(active, set())
        self.assertEqual(len(resistors), 1)
        self.assertEqual(used, {0})
        self.assertEqual(len(resistors[0]["pins"]), 2)
        self.assertEqual(leftovers, [[(25.0, 0.0), (25.0, 20.0), (40.0, 20.0)]])

    def test_zigzag_is_rotation_invariant(self):
        angle = math.radians(37)
        ca, sa = math.cos(angle), math.sin(angle)

        def rotate(p):
            return (p[0] * ca - p[1] * sa, p[0] * sa + p[1] * ca)

        body = [rotate(p) for p in ((0, 0), (5, 5), (10, -5), (15, 5), (20, -5), (25, 0))]
        geometry = ve.zigzag_geometry(body)
        self.assertIsNotNone(geometry)
        self.assertAlmostEqual(geometry[0], 37.0, places=2)
        self.assertAlmostEqual(geometry[1], 25.0, places=2)

    def test_straight_diagonal_line_is_not_a_zigzag(self):
        self.assertIsNone(ve.zigzag_geometry([(0, 0), (5, 5), (10, 10), (15, 15)]))

    def test_ground_bars_required_three_decreasing_widths_and_stem(self):
        active = [
            stroke(0, [(30, 10), (50, 10)]),
            stroke(1, [(34, 8), (46, 8)]),
            stroke(2, [(37, 6), (43, 6)]),
            stroke(3, [(40, 10), (40, 20)]),
        ]
        grounds, used = ve._find_grounds(active, [])
        self.assertEqual(len(grounds), 1)
        self.assertEqual(grounds[0]["pin"], (40.0, 10.0))
        self.assertEqual(used, {0, 1, 2})

    def test_parallel_plates_without_stem_are_capacitor_not_ground(self):
        active = [
            stroke(0, [(10, 0), (10, 12)]),
            stroke(1, [(5, 12), (15, 12)]),
            stroke(2, [(5, 15), (15, 15)]),
            stroke(3, [(10, 15), (10, 28)]),
            stroke(4, [(33, 12), (47, 12)]),
            stroke(5, [(35, 14), (45, 14)]),
        ]
        grounds, _ = ve._find_grounds(active, [])
        self.assertEqual(grounds, [])
        caps, used = ve._find_capacitors(active, set())
        # The first pair has opposite leads and is a capacitor; the detached
        # pair of parallel equal bars is ignored because nothing touches its
        # plate midpoints.
        self.assertEqual(len(caps), 1)
        self.assertEqual(caps[0]["pins"][0]["point"], (10.0, 12.0))
        self.assertEqual(caps[0]["pins"][1]["point"], (10.0, 15.0))
        self.assertEqual(used, {1, 2})

    def test_capacitor_needs_opposite_leads(self):
        active = [
            stroke(0, [(40, 0), (40, 12)]),
            stroke(1, [(32, 12), (48, 12)]),
            stroke(2, [(32, 15), (48, 15)]),
            stroke(3, [(40, 15), (40, 30)]),
        ]
        caps, used = ve._find_capacitors(active, set())
        self.assertEqual(len(caps), 1)
        self.assertEqual(used, {1, 2})
        self.assertCountEqual(
            [caps[0]["pins"][0]["point"], caps[0]["pins"][1]["point"]],
            [(40.0, 12.0), (40.0, 15.0)],
        )

    def test_value_label_with_unit_requires_unique_nearest_component(self):
        components = [
            {
                "kind": "R",
                "bbox": (0, 0, 20, 6),
                "pins": [{"name": "a", "point": (0, 3)}, {"name": "b", "point": (20, 3)}],
            },
            {
                "kind": "R",
                "bbox": (60, 0, 80, 6),
                "pins": [{"name": "a", "point": (60, 3)}, {"name": "b", "point": (80, 3)}],
            },
        ]
        labels = [
            {"id": 0, "text": "10k", "bbox": (4, 8, 14, 14)},
            {"id": 1, "text": "Ω", "bbox": (14, 8, 19, 14)},
            {"id": 2, "text": "R7", "bbox": (66, 8, 74, 14)},
        ]
        ve.attach_component_labels(components, labels)
        self.assertEqual(components[0]["_printed_value"], "10k")
        self.assertIsNone(components[1]["_printed_value"])
        self.assertEqual(components[1]["_printed_id"], "R7")

    def test_bare_crossing_stays_disconnected_but_verified_junction_connects(self):
        segments = [((0, 0), (10, 0)), ((5, -5), (5, 5))]
        bare = cg.NetResolver(segments, tol=0.4)
        self.assertEqual(len(bare.roots_at((5, 0))), 2)
        joined = cg.NetResolver(segments, junctions=[(5, 0)], tol=0.4)
        self.assertEqual(len(joined.roots_at((5, 0))), 1)

    def test_t_junction_endpoint_connects_without_dot(self):
        resolver = cg.NetResolver([((0, 0), (10, 0)), ((5, 0), (5, 5))], tol=0.4)
        self.assertEqual(len(resolver.roots_at((5, 0))), 1)


class CircuitGraphTests(SimpleTestCase):
    def test_graph_pins_nets_rows_and_validation(self):
        graph = cg.new_graph(1, 200, 100, (0, 0, 100, 50), figure="figure-1")
        cg.add_component(
            graph, "R1", "R",
            [{"name": "a", "point": (0, 0)}, {"name": "b", "point": (20, 0)}],
            value="?", evidence=[{"kind": "stroke", "stroke": 0}],
        )
        cg.add_component(
            graph, "R2", "R",
            [{"name": "a", "point": (20, 0)}, {"name": "b", "point": (40, 0)}],
            value="1k", evidence=[{"kind": "stroke", "stroke": 1}],
        )
        raw_net = {
            (0, 0): ("open", "R1.a"),
            (0, 1): ("wire", 0),
            (1, 0): ("wire", 0),
            (1, 1): ("ground", "0"),
        }
        cg.assign_net_names(graph, raw_net, ground_roots={("ground", "0")})
        self.assertEqual(cg.validate_graph(graph), [])
        rows = cg.graph_to_rows(graph)
        self.assertEqual(rows[0], "R1 r1_a tap1 ?")
        self.assertEqual(rows[1], "R2 tap1 0 1k")
        cg.add_junction(graph, (20, 0), verified=False)
        self.assertTrue(any("not verified" in issue for issue in cg.validate_graph(graph)))

    def test_unknowns_and_confidence_are_explicit(self):
        graph = cg.new_graph(1, 200, 100, (0, 0, 100, 50))
        cg.add_component(
            graph, "R1", "R",
            [{"name": "a", "point": (0, 0)}, {"name": "b", "point": (20, 0)}],
            confidence=0.8, evidence=[{"kind": "stroke", "stroke": 0}],
        )
        cg.add_unknown(graph, "missing_value", "R1 has no printed value.")
        cg.finalize_graph(graph)
        self.assertLess(graph["confidence"], 0.8)
        self.assertTrue(graph["unknowns"][0]["message"])

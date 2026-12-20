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


    def test_diode_detector_splits_through_wire(self):
        active = [
            stroke(0, [(0, 6), (3.2, 0), (6.4, 6), (0, 6)], closed=True),
            stroke(1, [(0, 0), (6.4, 0)]),
            stroke(2, [(3.2, -10), (3.2, 12)]),
        ]
        labels = [{"id": 0, "text": "D1", "bbox": (-8, 7, -2, 13)}]
        diodes, used, leftovers = ve._find_diodes(active, [], labels, set())
        self.assertEqual(len(diodes), 1)
        diode = diodes[0]
        self.assertEqual(diode["model"], "DGEN")
        self.assertEqual(diode["designator"], "D1")
        self.assertEqual(diode["pins"][0]["point"], (3.2, 6.0))
        self.assertEqual(diode["pins"][1]["point"], (3.2, 0.0))
        self.assertEqual(used, {0, 1, 2})
        self.assertEqual(len(leftovers), 2)
        self.assertCountEqual(
            [tuple(round(v, 1) for v in piece[0]) for piece in leftovers],
            [(3.2, 12.0), (3.2, 0.0)],
        )

    def test_bjt_detector_identifies_npn_emitter_arrow(self):
        active = [
            stroke(0, [(0, -8), (0, 8)]),
            stroke(1, [(-10, 0), (0, 0)]),
            stroke(2, [(0, 4), (8, 7), (8, 15)]),
            stroke(3, [(0, -4), (8, -7), (8, -15)]),
        ]
        fills = [stroke(10, [(5, -7), (8, -5), (5, -3), (5, -7)], closed=True, filled=True, stroked=False)]
        labels = [{"id": 0, "text": "Q1", "bbox": (1, 0, 7, 5)}]
        transistors, used = ve._find_bjts(active, fills, labels, set())
        self.assertEqual(len(transistors), 1)
        transistor = transistors[0]
        self.assertEqual(transistor["subtype"], "npn")
        self.assertEqual(transistor["model"], "QNPN")
        pins = {pin["name"]: pin["point"] for pin in transistor["pins"]}
        self.assertEqual(pins["b"], (-10.0, 0.0))
        self.assertEqual(pins["c"], (8.0, 15.0))
        self.assertEqual(pins["e"], (8.0, -15.0))
        self.assertEqual(used, {0, 2, 3})

    def test_circle_dc_source_reads_nearby_value(self):
        import math as _math

        cx, cy, radius = 50.0, 50.0, 10.0
        circle = [
            (cx + radius * _math.cos(i * _math.tau / 24), cy + radius * _math.sin(i * _math.tau / 24))
            for i in range(25)
        ]
        active = [
            stroke(0, circle, closed=True),
            stroke(1, [(cx, cy + radius), (cx, cy + 30)]),
            stroke(2, [(cx, cy - radius), (cx, cy - 30)]),
        ]
        active[0]["curved"] = True
        fills = [dict(active[0], id=5, stroke=None, fill=(255, 255, 255, 255), stroked=False, filled=True)]
        labels = [
            {"id": 0, "text": "5V", "bbox": (40, 64, 52, 72)},
            {"id": 1, "text": "+", "bbox": (46, 58, 50, 62)},
            {"id": 2, "text": "-", "bbox": (46, 38, 50, 42)},
        ]
        sources, used = ve._find_sources(active, fills, labels, set())
        self.assertEqual(len(sources), 1)
        source = sources[0]
        self.assertEqual((source["kind"], source["subtype"], source["value"]), ("V", "dc_source", "5"))
        self.assertEqual(len(source["pins"]), 2)
        self.assertEqual(used, {0})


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

    def test_reconstructed_svg_uses_graph_layout_and_semantic_groups(self):
        from .graph_svg import graph_views, reconstructed_svg

        graph = cg.new_graph(
            1,
            200,
            100,
            (10, 10, 90, 60),
            source={
                "strokes": [
                    {"points": [[20, 35], [40, 35]], "closed": False, "stroked": True},
                    {"points": [[40, 35], [60, 35]], "closed": False, "stroked": True},
                ]
            },
        )
        cg.add_component(
            graph,
            "R1",
            "R",
            [{"name": "a", "point": (40, 35), "net": "vin"}, {"name": "b", "point": (60, 35), "net": "out"}],
            value="1k",
            evidence=[{"kind": "stroke", "stroke": 1}],
        )
        cg.add_wire(graph, [(20, 35), (40, 35)], evidence=[{"kind": "wire-segment", "stroke": 0}])
        cg.add_junction(graph, (40, 35))
        cg.add_label(graph, "R1", (42, 39, 50, 45), role="text")
        cg.finalize_graph(graph)
        svg = reconstructed_svg(graph)
        self.assertNotIn("<rect", svg)
        self.assertIn('data-element="R1"', svg)
        self.assertIn('data-nodes="vin out"', svg)
        self.assertIn("viewBox=", svg)
        self.assertIn(">R1</text>", svg)
        views = graph_views(graph)
        self.assertEqual(set(views), {"reconstructed", "optimized"})
        self.assertNotIn("<rect", views["optimized"])

    def test_graph_issues_collect_unknowns_inferred_crossings_and_highlights(self):
        from .graph_svg import graph_issues, reconstructed_svg

        graph = cg.new_graph(1, 200, 100, (0, 0, 100, 50))
        cg.add_component(
            graph,
            "R1",
            "R",
            [{"name": "a", "point": (20, 20)}, {"name": "b", "point": (40, 20)}],
            value="?",
            confidence=0.8,
            evidence=[{"kind": "stroke", "stroke": 0}],
        )
        cg.add_component(
            graph,
            "R2",
            "R",
            [{"name": "a", "point": (60, 20)}, {"name": "b", "point": (80, 20)}],
            value="1k",
            confidence=0.6,
            evidence=[{"kind": "stroke", "stroke": 1}],
        )
        cg.add_wire(
            graph,
            [(20, 20), (40, 20)],
            confidence=0.8,
            evidence=[{"kind": "inferred-wire-gap", "gap": 1.2}],
        )
        cg.add_junction(graph, (70, 25), kind="inferred-crossing", verified=True)
        cg.add_unknown(
            graph,
            "inferred_junction",
            "Bare crossing inferred as feedback; verify <dot>.",
            points=[(30, 15)],
        )
        cg.add_unknown(
            graph,
            "missing_value",
            "R1 has no printed value; enter it during review.",
            component="R1",
        )
        graph["warnings"].append("Check feedback polarity.")
        cg.finalize_graph(graph)
        issues = graph_issues(graph)
        kinds = {issue["kind"] for issue in issues}
        self.assertIn("inferred_junction", kinds)
        self.assertIn("inferred_crossing", kinds)
        self.assertIn("inferred_wire_gap", kinds)
        self.assertIn("low_confidence_component", kinds)
        self.assertIn("warning", kinds)
        self.assertTrue(all(issue["message"] for issue in issues))
        self.assertIn("R2", {issue.get("component") for issue in issues})
        svg = reconstructed_svg(graph)
        self.assertNotIn("<rect", svg)
        self.assertIn('data-graph-issues="', svg)
        self.assertIn("graph-issue-point", svg)
        self.assertIn("graph-issue-junction", svg)
        self.assertIn("graph-issue-component", svg)
        self.assertIn("inferred_wire_gap", svg)
        self.assertIn("&lt;dot&gt;", svg)

    def test_review_keeps_graph_in_input_and_attaches_views_and_issues(self):
        from . import handout

        graph = cg.new_graph(1, 200, 100, (0, 0, 100, 50))
        cg.add_component(
            graph,
            "R1",
            "R",
            [{"name": "a", "point": (20, 20)}, {"name": "b", "point": (40, 20)}],
            value="?",
            confidence=0.8,
            evidence=[{"kind": "stroke", "stroke": 0}],
        )
        cg.add_unknown(
            graph,
            "missing_value",
            "R1 has no printed value; enter it during review.",
            component="R1",
        )
        cg.finalize_graph(graph)
        item = {
            "title": "RC graph draft",
            "figure": "Fig. 1",
            "page": 1,
            "netlist": "V1 in 0 0\nR1 in out ?",
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
            "graph": graph,
        }
        result = handout.review(item)
        self.assertIs(result["graph"], graph)
        self.assertIs(result["input"]["graph"], graph)
        self.assertEqual(set(result["views"]), {"reconstructed", "optimized"})
        self.assertIn("graph_issues", result)
        self.assertTrue(
            any("R1 has no printed value" in issue["message"] for issue in result["graph_issues"])
        )
        self.assertEqual(result["svg"], result["views"]["reconstructed"])
        self.assertIn("graph-issue-component", result["svg"])

    def test_cache_refresh_upgrades_graph_items_and_keeps_legacy_drafts(self):
        from . import import_jobs

        graph = cg.new_graph(1, 200, 100, (0, 0, 100, 50))
        cg.add_component(
            graph,
            "R1",
            "R",
            [{"name": "a", "point": (20, 20), "net": "in"}, {"name": "b", "point": (40, 20), "net": "out"}],
            value="1k",
            evidence=[{"kind": "stroke", "stroke": 0}],
        )
        cg.add_component(
            graph,
            "R2",
            "R",
            [{"name": "a", "point": (40, 20), "net": "out"}, {"name": "b", "point": (60, 20), "net": "0"}],
            value="1k",
            evidence=[{"kind": "stroke", "stroke": 1}],
        )
        cg.finalize_graph(graph)
        legacy_net = "V1 in 0 0\nR1 in out 1k\nR2 out 0 1k"
        data = {
            "circuits": [
                {
                    "title": "Graph draft",
                    "ok": True,
                    "netlist": legacy_net,
                    "config": {"source": "V1", "output": "out"},
                    "graph": graph,
                    "views": {"reconstructed": "<svg>old</svg>", "optimized": "<svg>old</svg>"},
                    "graph_issues": [{"kind": "old", "message": "stale"}],
                },
                {"title": "Legacy draft", "ok": True, "netlist": legacy_net, "config": {}},
            ]
        }
        refreshed = import_jobs._refresh_cached_drawings(data)["circuits"]
        upgraded, legacy = refreshed
        self.assertEqual(set(upgraded["views"]), {"reconstructed", "optimized"})
        self.assertEqual(upgraded["svg"], upgraded["views"]["reconstructed"])
        self.assertIn("graph_issues", upgraded)
        self.assertNotIn("stale", [issue["message"] for issue in upgraded["graph_issues"]])
        self.assertIn("<svg", legacy["svg"])
        self.assertNotIn("views", legacy)

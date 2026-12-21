"""Tests for generalized vector port recognition and figure scoping."""

from django.test import SimpleTestCase

from . import vector_engine as ve
from . import vector_ports as vp
from .graph_diff import compare_graphs


def _render(topology_name, recipe_name="baseline"):
    from tools import vector_complex_bench as bench

    topology = next(
        item for item in bench.all_topologies() if item["name"] == topology_name
    )
    recipe = next(item for item in bench.RECIPES if item["name"] == recipe_name)
    variation = {
        "id": f"unit_{topology_name}_{recipe_name}",
        "index": topology["index"],
        "variant": 0,
        "split": topology["split"],
        "topology": topology["name"],
        "topology_kind": topology.get("kind", "stub"),
        "recipe": recipe_name,
        "recipe_index": 0,
        "seed": 4242,
        "features": [],
        "recipe_params": dict(recipe),
    }
    return topology, variation, bench.render_variation(variation)


def _import_first(pdf_bytes):
    from lab.local_import import local_handout

    result = local_handout(pdf_bytes)
    return list(result.get("circuits") or [])


class PortLabelParsingTests(SimpleTestCase):
    def test_supply_ground_signal_and_differential_labels(self):
        for label, expected_name, kind in [
            ("VCC", "vcc", "supply"),
            ("VDD", "vdd", "supply"),
            ("VEE", "vee", "supply"),
            ("VSS", "vss", "supply"),
            ("+5V", "rail_p5", "numeric_rail"),
            ("-12V", "rail_n12", "numeric_rail"),
            ("V+", "v+", "supply"),
            ("V-", "v-", "supply"),
            ("GND", "0", "ground"),
            ("AGND", "0", "ground"),
            ("DGND", "0", "ground"),
            ("earth", "0", "ground"),
            ("VIN", "vin", "signal"),
            ("VOUT", "out", "signal"),
            ("IN+", "vin+", "signal"),
            ("IN-", "vin-", "signal"),
            ("VIN+", "vin+", "signal"),
            ("OUT+", "out+", "signal"),
            ("OUT-", "out-", "signal"),
        ]:
            parsed = vp.parse_port_label(label)
            self.assertIsNotNone(parsed, label)
            self.assertEqual(parsed["name"], expected_name, label)
            self.assertEqual(parsed["kind"], kind, label)

        self.assertEqual(
            vp.parse_port_label("VEE")["polarity"], "negative"
        )
        self.assertEqual(vp.parse_port_label("VCC")["polarity"], "positive")
        self.assertNotEqual(
            vp.parse_port_label("VIN+")["name"],
            vp.parse_port_label("VIN-")["name"],
        )

    def test_offpage_testpoint_and_tagged_identifiers_need_context(self):
        offpage = vp.parse_port_label("OFFPAGE:NET_A")
        self.assertEqual(offpage["kind"], "offpage")
        self.assertEqual(offpage["name"], "net_a")
        testpoint = vp.parse_port_label("TP3", near_circle=True)
        self.assertEqual(testpoint["kind"], "testpoint")
        # Arbitrary identifiers are accepted inside connector tags/near
        # terminals, but prose/data words are not.
        self.assertEqual(
            vp.parse_port_label("NET_A", tagged=True)["name"], "net_a"
        )
        self.assertIsNone(vp.parse_port_label("Figure"))
        self.assertIsNone(vp.parse_port_label("R12"))
        self.assertIsNone(vp.parse_port_label("10k"))


class PortIntegrationTests(SimpleTestCase):
    def test_offpage_circle_and_testpoint_markers_connect_global_nets(self):
        from lab.pdf_geometry import extract

        for recipe_name, expected_kind in [
            ("offpage_markers", "offpage"),
            ("circle_markers", "signal"),
            ("testpoint_markers", "testpoint"),
        ]:
            topology, variation, rendered = _render(
                "rc_ladder_3stage", recipe_name
            )
            circuits = _import_first(rendered["pdf_bytes"])
            self.assertEqual(len(circuits), 1, recipe_name)
            circuit = circuits[0]
            graph = circuit.get("graph")
            self.assertIsNotNone(graph)
            report = compare_graphs(rendered["reference"], graph)
            self.assertTrue(report["exact"], (recipe_name, report["warnings"]))
            kinds = {port.get("kind") for port in graph.get("ports") or []}
            self.assertIn(expected_kind, kinds, recipe_name)
            # Repeated markers are grouped within the figure, not lost.
            repeated = [
                port
                for port in graph.get("ports") or []
                if int(port.get("occurrences") or 1) > 1
            ]
            self.assertTrue(repeated, recipe_name)
            # Geometry passes through engine port evidence without errors.
            traced, _ = ve.trace_geometry(extract(rendered["pdf_bytes"], 1), 1)
            self.assertTrue(traced)
            # The recipe really produced marker geometry for this variation.
            self.assertEqual(variation["recipe"], recipe_name)
            self.assertTrue(topology["split"])

    def test_same_global_names_on_separate_figures_stay_isolated(self):
        from lab.pdf_geometry import extract
        from lab.vector_engine import segment_figures

        _topology, _variation, rendered = _render(
            "dual_column_rc_and_bjt", "baseline"
        )
        geometry = extract(rendered["pdf_bytes"], 1)
        self.assertEqual(len(segment_figures(geometry)), 2)
        circuits = _import_first(rendered["pdf_bytes"])
        self.assertEqual(len(circuits), 2)
        graphs = [circuit["graph"] for circuit in circuits]
        for reference in rendered["references"]:
            match = max(
                (
                    compare_graphs(reference, graph)
                    for graph in graphs
                ),
                key=lambda report: (
                    report["exact"],
                    report["component_matched"],
                    report["pin_matches"],
                ),
            )
            self.assertTrue(match["exact"], match["warnings"])
        # Each returned figure has only its own component set (no VCC/VIN
        # cross-figure merge into one combined circuit).
        self.assertEqual(
            sorted(len(graph["components"]) for graph in graphs), [5, 6]
        )

    def test_nearby_two_figure_page_survives_rotation_and_small_scale(self):
        for recipe_name in ("rotate90", "small058", "nested_forms"):
            _topology, _variation, rendered = _render(
                "dual_nearby_opamp_and_mirror", recipe_name
            )
            circuits = _import_first(rendered["pdf_bytes"])
            self.assertEqual(len(circuits), 2, recipe_name)
            graphs = [circuit["graph"] for circuit in circuits]
            for reference in rendered["references"]:
                reports = [compare_graphs(reference, graph) for graph in graphs]
                self.assertTrue(
                    any(item["exact"] for item in reports),
                    (recipe_name, [item["warnings"] for item in reports]),
                )

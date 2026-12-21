"""Tests for supply planning, complex topology coverage and diagnostics."""

import json

from django.test import SimpleTestCase

from . import vector_diagnostics as vd
from . import vector_topology as vt
from .graph_diff import compare_graphs


def _port(name, kind="supply", polarity="positive", label=None):
    return {
        "name": name,
        "kind": kind,
        "role": f"supply_{polarity}",
        "polarity": polarity,
        "text": label or name.upper(),
        "point": (10.0, 20.0),
        "roots": {1},
        "label_center": (10.0, 20.0),
        "tagged": False,
        "near_circle": False,
    }


def _component(cid, kind, pins, *, polarity_known=None, inferred=False):
    item = {
        "id": cid,
        "kind": kind,
        "value": "?",
        "pins": [{"name": name, "net": net} for name, net in pins],
    }
    if polarity_known is not None:
        item["polarity_known"] = polarity_known
    if inferred:
        item["inferred"] = True
    return item


class SupplyPlannerTests(SimpleTestCase):
    def test_current_source_on_rail_does_not_suppress_voltage_supply(self):
        components = [
            _component("REE", "R", [("a", "OUT"), ("b", "vee")]),
            _component(
                "IEE",
                "I",
                [("a", "OUT"), ("b", "vee")],
            ),
        ]
        ports = {("vee", "supply"): _port("vee", polarity="negative")}
        plan = vt.plan_supply_rails(components, ports)
        self.assertEqual(len(plan["additions"]), 1)
        addition = plan["additions"][0]
        self.assertEqual(addition["kind"], "V")
        self.assertEqual(addition["pins"][0]["net"], "vee")
        self.assertEqual(addition["pins"][1]["net"], "0")
        self.assertEqual(addition["inferred"], True)
        evidence_kinds = {item["kind"] for item in addition["evidence"]}
        self.assertIn("current_source_is_not_voltage_supply", evidence_kinds)
        self.assertEqual(addition["unknown"]["kind"], "inferred_supply")

    def test_grounded_supply_source_is_not_duplicated(self):
        components = [
            _component(
                "VEE",
                "V",
                [("a", "0"), ("b", "vee")],
                polarity_known=True,
            ),
            _component("REE", "R", [("a", "OUT"), ("b", "vee")]),
        ]
        ports = {("vee", "supply"): _port("vee", polarity="negative")}
        plan = vt.plan_supply_rails(components, ports)
        self.assertEqual(plan["additions"], [])
        self.assertEqual(plan["unknowns"], [])
        info = plan["rails"]["vee"]
        self.assertEqual(info["status"], "existing_voltage_source")

    def test_floating_or_polarity_mismatched_sources_are_flagged_not_duplicated(self):
        floating = [
            _component(
                "V1",
                "V",
                [("a", "vee"), ("b", "SIGNAL")],
                polarity_known=True,
            ),
            _component("RI", "I", [("a", "vee"), ("b", "0")]),
        ]
        plan = vt.plan_supply_rails(
            floating,
            {("vee", "supply"): _port("vee", polarity="negative")},
        )
        self.assertEqual(plan["additions"], [])
        self.assertTrue(
            any(item["kind"] == "supply_reference_unverified" for item in plan["unknowns"])
        )

        mismatched = [
            _component(
                "VCC",
                "V",
                [("a", "vcc"), ("b", "0")],
                polarity_known=True,
            ),
            _component("R1", "R", [("a", "vcc"), ("b", "0")]),
        ]
        plan = vt.plan_supply_rails(
            mismatched,
            {("vcc", "supply"): _port("vcc", polarity="negative", label="VCC")},
        )
        self.assertEqual(plan["additions"], [])
        self.assertTrue(
            any(item["kind"] == "supply_polarity_mismatch" for item in plan["unknowns"])
        )

    def test_multiple_sources_and_unused_stub_and_numeric_rail(self):
        components = [
            _component(
                "V1", "V", [("a", "vcc"), ("b", "0")], polarity_known=True
            ),
            _component(
                "V2", "V", [("a", "vcc"), ("b", "0")], polarity_known=True
            ),
        ]
        plan = vt.plan_supply_rails(
            components,
            {("vcc", "supply"): _port("vcc")},
        )
        self.assertEqual(plan["additions"], [])
        self.assertTrue(
            any(item["kind"] == "multiple_rail_sources" for item in plan["unknowns"])
        )

        unused = vt.plan_supply_rails(
            [_component("R1", "R", [("a", "OUT"), ("b", "0")])],
            {("vcc", "supply"): _port("vcc")},
        )
        self.assertEqual(unused["additions"], [])
        self.assertEqual(unused["rails"]["vcc"]["status"], "unused_stub")

        numeric_components = [
            _component("R1", "R", [("a", "OUT"), ("b", "rail_p5")])
        ]
        numeric = vt.plan_supply_rails(
            numeric_components,
            {
                (
                    "rail_p5",
                    "numeric_rail",
                ): _port("rail_p5", kind="numeric_rail", polarity="positive", label="+5V")
            },
        )
        self.assertEqual(len(numeric["additions"]), 1)
        self.assertEqual(numeric["additions"][0]["pins"][0]["net"], "rail_p5")


class TopologyAndDiagnosticsTests(SimpleTestCase):
    def _graph(self, components):
        return {
            "components": components,
            "nets": [],
        }

    def test_summarize_topology_and_sources(self):
        graph = self._graph(
            [
                _component("Q1", "Q", [("c", "1"), ("b", "2"), ("e", "0")]),
                _component("R1", "R", [("a", "1"), ("b", "2")]),
                _component("VCC", "V", [("a", "1"), ("b", "0")], inferred=True),
            ]
        )
        summary = vt.summarize_topology(graph["components"])
        self.assertEqual(summary["component_count"], 3)
        self.assertEqual(summary["transistor_count"], 1)
        self.assertEqual(summary["kind_counts"], {"Q": 1, "R": 1, "V": 1})
        sources = vt.source_graph_summary(graph)
        self.assertEqual(sources[0]["id"], "VCC")
        self.assertTrue(sources[0]["ground_referenced"])
        self.assertTrue(sources[0]["inferred"])

    def _diagnose(self, reference, candidate, **kwargs):
        diff = (
            compare_graphs(reference, candidate)
            if candidate is not None
            else None
        )
        record = vd.diagnose_failure(
            reference, candidate, diff=diff, **kwargs
        )
        json.dumps(record)
        return record

    def test_missing_supply_and_component_and_label_association(self):
        reference = self._graph(
            [
                _component("VCC", "V", [("a", "vcc"), ("b", "0")]),
                _component("R1", "R", [("a", "vcc"), ("b", "0")]),
            ]
        )
        # Missing VCC supply.
        candidate = self._graph(
            [_component("R1", "R", [("a", "vcc"), ("b", "0")])]
        )
        record = self._diagnose(reference, candidate)
        codes = {item["code"] for item in record["categories"]}
        self.assertIn("missing_supply", codes)

        # Missing ordinary component.
        reference2 = self._graph(
            [
                _component("R1", "R", [("a", "A"), ("b", "B")]),
                _component("R2", "R", [("a", "B"), ("b", "0")]),
            ]
        )
        candidate2 = self._graph(
            [_component("R1", "R", [("a", "A"), ("b", "B")])]
        )
        record = self._diagnose(reference2, candidate2)
        self.assertIn(
            "missing_component",
            {item["code"] for item in record["categories"]},
        )

        # Value/label association mismatch.
        candidate3 = self._graph(
            [
                _component("R1", "R", [("a", "A"), ("b", "B")]),
                _component("R2", "R", [("a", "B"), ("b", "0")]),
            ]
        )
        reference3 = self._graph(
            [
                {**_component("R1", "R", [("a", "A"), ("b", "B")]), "value": "1k"},
                {**_component("R2", "R", [("a", "B"), ("b", "0")]), "value": "2k"},
            ]
        )
        candidate3["components"][0]["value"] = "3k"
        candidate3["components"][1]["value"] = "2k"
        record = self._diagnose(reference3, candidate3)
        self.assertIn(
            "incorrect_label_association",
            {item["code"] for item in record["categories"]},
        )

    def test_polarity_wrong_pin_split_merge_and_abstain_categories(self):
        # Polarity: NPN vs PNP model value mismatch.
        ref = self._graph(
            [
                {
                    **_component(
                        "Q1", "Q", [("c", "C"), ("b", "B"), ("e", "E")]
                    ),
                    "value": "QNPN",
                }
            ]
        )
        cand = self._graph(
            [
                {
                    **_component(
                        "Q1", "Q", [("c", "C"), ("b", "B"), ("e", "E")]
                    ),
                    "value": "QPNP",
                }
            ]
        )
        record = self._diagnose(ref, cand)
        self.assertIn(
            "incorrect_polarity",
            {item["code"] for item in record["categories"]},
        )

        # Missing pin -> wrong pin category.
        ref_pins = self._graph(
            [
                _component(
                    "Q1", "Q", [("c", "C"), ("b", "B"), ("e", "E")]
                )
            ]
        )
        cand_pins = self._graph(
            [_component("Q1", "Q", [("c", "C"), ("b", "B")])]
        )
        record = self._diagnose(ref_pins, cand_pins)
        self.assertIn(
            "wrong_pin", {item["code"] for item in record["categories"]}
        )

        # Split net -> missing wire; merged net -> false connection.
        ref_connect = self._graph(
            [
                _component("R1", "R", [("a", "A"), ("b", "B")]),
                _component("R2", "R", [("a", "B"), ("b", "C")]),
            ]
        )
        cand_split = self._graph(
            [
                _component("R1", "R", [("a", "A"), ("b", "B")]),
                _component("R2", "R", [("a", "D"), ("b", "C")]),
            ]
        )
        record = self._diagnose(ref_connect, cand_split)
        self.assertIn(
            "missing_wire", {item["code"] for item in record["categories"]}
        )
        ref_merge = self._graph(
            [
                _component("R1", "R", [("a", "A"), ("b", "B")]),
                _component("R2", "R", [("a", "C"), ("b", "D")]),
            ]
        )
        cand_merge = self._graph(
            [
                _component("R1", "R", [("a", "A"), ("b", "B")]),
                _component("R2", "R", [("a", "B"), ("b", "D")]),
            ]
        )
        record = self._diagnose(ref_merge, cand_merge)
        self.assertIn(
            "false_connection",
            {item["code"] for item in record["categories"]},
        )

        # Abstained / unsupported symbol / segmentation.
        record = self._diagnose(
            ref_pins,
            None,
            error_type="ValueError",
            error_message="No supported circuit found offline.",
            trace_info={"figures": 0, "recognized_components": 0},
        )
        codes = {item["code"] for item in record["categories"]}
        self.assertIn("figure_segmentation_failure", codes)
        self.assertIn("unsupported_symbol", codes)
        self.assertEqual(record["status"], "abstained")


class ComplexTopologyCoverageTests(SimpleTestCase):
    def _render(self, topology_name, recipe_name):
        from tools import vector_complex_bench as bench

        topology = next(
            item
            for item in bench.all_topologies()
            if item["name"] == topology_name
        )
        recipe = next(item for item in bench.RECIPES if item["name"] == recipe_name)
        variation = {
            "id": f"coverage_{topology_name}_{recipe_name}",
            "index": topology["index"],
            "variant": 0,
            "split": topology["split"],
            "topology": topology["name"],
            "topology_kind": topology.get("kind", "stub"),
            "recipe": recipe_name,
            "recipe_index": 0,
            "seed": 2027,
            "features": [],
            "recipe_params": dict(recipe),
        }
        return bench.render_variation(variation)

    def test_generator_has_300_plus_variations_and_30_plus_topologies(self):
        from tools import vector_complex_bench as bench

        specs = bench.build_variation_specs()
        self.assertGreaterEqual(len(specs), 300)
        topologies = {item["topology"] for item in specs}
        self.assertGreaterEqual(len(topologies), 30)
        development = {item["topology"] for item in specs if item["split"] == "development"}
        validation = {item["topology"] for item in specs if item["split"] == "validation"}
        self.assertTrue(development)
        self.assertTrue(validation)
        self.assertFalse(development & validation)
        recipes = {item["recipe"] for item in specs}
        self.assertEqual(recipes, {item["name"] for item in bench.RECIPES})
        # Deterministic output.
        again = bench.build_variation_specs()
        self.assertEqual(
            [(item["id"], item["seed"], item["recipe"]) for item in specs],
            [(item["id"], item["seed"], item["recipe"]) for item in again],
        )
        counts = []
        for topology in bench.all_topologies():
            if topology.get("kind") == "dual":
                counts.append(sum(len(panel) for panel in topology["panels"]))
            elif "specs" in topology:
                counts.append(len(topology["specs"]))
        self.assertTrue(counts)
        self.assertGreaterEqual(min(counts), 3)
        self.assertLessEqual(max(counts), 30)

    def test_representation_recipes_and_complex_topologies_are_exact(self):
        from lab.local_import import local_handout
        from tools import vector_complex_bench as bench

        scenarios = [
            ("rc_lowpass", "filled_symbols"),
            ("rc_lowpass", "bezier_wires"),
            ("bjt_current_mirror", "split_reverse_shuffle"),
            ("opamp_inverting", "small058"),
            ("sallen_key_lowpass", "nested_forms"),
            ("opamp_integrator", "testpoint_markers"),
            ("bjt_diff_pair_current_source", "rotate90"),
            ("bjt_diff_pair_mirror_load", "circle_markers"),
            ("bjt_cascode_amplifier", "offpage_markers"),
            ("cmos_diff_pair_active_load", "rotate270_mirror_x"),
            ("instrumentation_amp_3opamp", "bezier_wires"),
            ("bjt_nested_feedback_amp", "annotation_noise"),
            ("capacitor_diode_multiplier_chain", "rotated_text"),
            ("dual_column_rc_and_bjt", "baseline"),
        ]
        with bench._safe_matcher() as gd:
            for topology_name, recipe_name in scenarios:
                rendered = self._render(topology_name, recipe_name)
                result = local_handout(rendered["pdf_bytes"])
                circuits = list(result.get("circuits") or [])
                references = rendered.get("references") or [
                    rendered["reference"]
                ]
                self.assertEqual(
                    len(circuits),
                    len(references),
                    (topology_name, recipe_name),
                )
                graphs = [item.get("graph") for item in circuits]
                self.assertTrue(all(graphs), (topology_name, recipe_name))
                for reference in references:
                    reports = [
                        bench._compare_graphs(reference, graph, gd)
                        for graph in graphs
                    ]
                    self.assertTrue(
                        any(report["exact"] for report in reports),
                        (
                            topology_name,
                            recipe_name,
                            [report["warnings"][:3] for report in reports],
                        ),
                    )

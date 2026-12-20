"""Unit tests for permutation-independent circuit graph comparison."""

from django.test import SimpleTestCase

from .graph_diff import compare_graphs, warning_list


def comp(ident, kind, pins, value="?"):
    return {
        "id": ident,
        "kind": kind,
        "value": value,
        "pins": [{"name": name, "net": net} for name, net in pins],
    }


def graph(*components):
    return {
        "schema": "scopesense.circuit_graph/1",
        "components": list(components),
    }


class GraphDiffTests(SimpleTestCase):
    def test_identical_graph_is_exact(self):
        g = graph(
            comp("V1", "V", [("a", "in"), ("b", "0")], "0"),
            comp("R1", "R", [("a", "in"), ("b", "out")], "1k"),
            comp("C1", "C", [("a", "out"), ("b", "0")], "100n"),
        )
        report = compare_graphs(g, g)
        self.assertTrue(report["exact"])
        self.assertEqual(report["warnings"], [])
        self.assertAlmostEqual(report["pin_accuracy"], 1.0)
        self.assertAlmostEqual(report["net_accuracy"], 1.0)
        self.assertAlmostEqual(report["component_precision"], 1.0)

    def test_ids_order_net_names_and_symmetric_pins_are_permutation_independent(self):
        ref = graph(
            comp("V1", "V", [("a", "in"), ("b", "0")], "0"),
            comp("R1", "R", [("a", "in"), ("b", "out")], "1k"),
            comp("R2", "R", [("a", "out"), ("b", "0")], "10k"),
            comp("C1", "C", [("a", "out"), ("b", "0")], "100n"),
        )
        cand = graph(
            comp("CZ", "C", [("a", "0"), ("b", "load")], "100n"),
            comp("RB", "R", [("a", "load"), ("b", "src")], "1k"),
            comp("RA", "R", [("a", "0"), ("b", "load")], "10k"),
            comp("VS", "V", [("a", "src"), ("b", "0")], "0"),
        )
        report = compare_graphs(ref, cand)
        self.assertEqual(report["warnings"], [])
        self.assertTrue(report["exact"])
        self.assertEqual(report["component_matched"], 4)
        self.assertAlmostEqual(report["pin_accuracy"], 1.0)
        self.assertAlmostEqual(report["net_accuracy"], 1.0)

    def test_ordered_polarity_swap_reports_yellow_pin_warnings(self):
        ref = graph(
            comp("V1", "V", [("a", "in"), ("b", "0")], "0"),
            comp("D1", "D", [("a", "in"), ("b", "out")], "DGEN"),
            comp("R1", "R", [("a", "out"), ("b", "0")], "1k"),
        )
        cand = graph(
            comp("V1", "V", [("a", "in"), ("b", "0")], "0"),
            comp("D1", "D", [("a", "out"), ("b", "in")], "DGEN"),
            comp("R1", "R", [("a", "out"), ("b", "0")], "1k"),
        )
        report = compare_graphs(ref, cand)
        self.assertFalse(report["exact"])
        self.assertLess(report["pin_accuracy"], 1.0)
        self.assertTrue(report["warnings"])
        self.assertTrue(all(item["color"] == "yellow" for item in report["warnings"]))
        self.assertTrue(
            any(item["code"] == "pin_net_mismatch" and item["component"] == "D1"
                for item in report["warnings"])
        )
        self.assertEqual(warning_list(ref, cand), report["warnings"])

    def test_bjt_pin_roles_cannot_be_swapped(self):
        ref = graph(
            comp("Q1", "Q", [("c", "vcc"), ("b", "in"), ("e", "0")], "QNPN"),
            comp("R1", "R", [("a", "vcc"), ("b", "in")], "10k"),
        )
        cand = graph(
            comp("Q1", "Q", [("c", "0"), ("b", "in"), ("e", "vcc")], "QNPN"),
            comp("R1", "R", [("a", "vcc"), ("b", "in")], "10k"),
        )
        report = compare_graphs(ref, cand)
        mismatched = {
            item["pin"] for item in report["warnings"] if item["code"] == "pin_net_mismatch"
        }
        self.assertEqual(mismatched, {"c", "e"})

    def test_missing_and_extra_components_are_reported_per_pin(self):
        ref = graph(
            comp("R1", "R", [("a", "in"), ("b", "out")], "1k"),
            comp("C1", "C", [("a", "out"), ("b", "0")], "1u"),
        )
        missing = graph(comp("R1", "R", [("a", "in"), ("b", "out")], "1k"))
        report = compare_graphs(ref, missing)
        self.assertEqual(report["component_recall"], 0.5)
        self.assertEqual(report["component_precision"], 1.0)
        self.assertEqual(
            {item["code"] for item in report["warnings"]}, {"missing_component"}
        )
        self.assertEqual(len(report["warnings"]), 2)
        self.assertTrue(all(item["color"] == "yellow" for item in report["warnings"]))

        extra = graph(
            comp("R1", "R", [("a", "in"), ("b", "out")], "1k"),
            comp("C1", "C", [("a", "out"), ("b", "0")], "1u"),
            comp("R9", "R", [("a", "out"), ("b", "0")], "9k"),
        )
        report = compare_graphs(ref, extra)
        self.assertAlmostEqual(report["component_precision"], 2 / 3, places=5)
        self.assertIn("extra_component", {item["code"] for item in report["warnings"]})

    def test_empty_candidate_is_an_abstention(self):
        ref = graph(comp("R1", "R", [("a", "in"), ("b", "0")], "1k"))
        report = compare_graphs(ref, graph())
        self.assertFalse(report["exact"])
        self.assertEqual(report["component_recall"], 0.0)
        self.assertEqual(report["pin_accuracy"], 0.0)
        self.assertTrue(all(item["code"] == "missing_component" for item in report["warnings"]))

    def test_value_mismatch_can_be_ignored(self):
        ref = graph(comp("R1", "R", [("a", "in"), ("b", "0")], "1k"))
        cand = graph(comp("R1", "R", [("a", "in"), ("b", "0")], "2k"))
        report = compare_graphs(ref, cand)
        self.assertIn("value_mismatch", {item["code"] for item in report["warnings"]})
        clean = compare_graphs(ref, cand, ignore_values=True)
        self.assertEqual(clean["warnings"], [])
        self.assertTrue(clean["exact"])

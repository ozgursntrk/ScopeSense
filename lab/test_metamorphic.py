"""Tests for the deterministic metamorphic stress benchmark."""

import copy
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from tools import metamorphic_bench as mb


class MetamorphicGenerationTests(SimpleTestCase):
    def test_variation_specs_are_deterministic_and_reference_equivalent(self):
        with (
            patch(
                "lab.local_import.local_handout",
                side_effect=AssertionError("generator called extractor"),
            ),
            patch(
                "lab.vector_engine.trace_geometry",
                side_effect=AssertionError("generator called tracer"),
            ),
            patch(
                "lab.graph_svg.reconstructed_svg",
                side_effect=AssertionError("generator called product renderer"),
            ),
        ):
            first = mb.build_variation_specs(seed=mb.BASE_SEED)
        second = mb.build_variation_specs(seed=mb.BASE_SEED)
        self.assertGreaterEqual(len(first), 150)
        self.assertEqual(
            [item["id"] for item in first], [item["id"] for item in second]
        )
        self.assertEqual(
            [item["features"] for item in first],
            [item["features"] for item in second],
        )
        self.assertEqual(len({item["id"] for item in first}), len(first))
        self.assertTrue(all(item["base_reference_equivalent"] for item in first))
        recipes = {item["recipe"] for item in first}
        for required in (
            "baseline",
            "reverse_paths",
            "shuffle_order",
            "scale_065",
            "mirror_x",
            "mirror_y",
            "rotate_90",
            "split_wires_2",
            "split_symbols",
            "rename_nodes",
        ):
            self.assertIn(required, recipes)
        styles = {item["ground_style"] for item in first}
        self.assertEqual(styles, {"bars", "triangle", "fork"})
        templates = {item["template"] for item in first}
        self.assertEqual(set(mb.TEMPLATE_NAMES), templates)

    def test_reference_renaming_is_electrically_equivalent_but_names_differ(self):
        from lab.graph_diff import compare_graphs

        base = mb._reference_graph(
            mb._template_scene("rc_zigzag").components,
            page=1,
            figure_id="page-1-figure-1",
        )
        scene = mb._template_scene("rc_zigzag")
        comp_map, net_map = mb._rename_mapping(scene, 1234)
        renamed = mb._renamed_reference(scene, comp_map, net_map)
        self.assertTrue(compare_graphs(base, renamed)["exact"])
        self.assertNotEqual(
            {comp["id"] for comp in base["components"]},
            {comp["id"] for comp in renamed["components"]},
        )
        base_nets = {
            pin["net"] for comp in base["components"] for pin in comp["pins"]
        }
        renamed_nets = {
            pin["net"] for comp in renamed["components"] for pin in comp["pins"]
        }
        self.assertIn("0", renamed_nets)
        self.assertNotEqual(base_nets, renamed_nets)

    def test_generated_pdf_bytes_are_reproducible_and_transforms_differ(self):
        variations = mb.build_variation_specs(seed=mb.BASE_SEED)
        reverse = next(
            item
            for item in variations
            if item["template"] == "rc_zigzag" and item["recipe"] == "reverse_paths"
        )
        scaled = next(
            item
            for item in variations
            if item["template"] == "rc_zigzag" and item["recipe"] == "scale_145"
        )
        pdf_a, _ = mb._build_pdf_and_reference(reverse)
        pdf_b, _ = mb._build_pdf_and_reference(copy.deepcopy(reverse))
        pdf_scaled, _ = mb._build_pdf_and_reference(scaled)
        self.assertEqual(pdf_a, pdf_b)
        self.assertNotEqual(pdf_a, pdf_scaled)
        self.assertTrue(pdf_a.startswith(b"%PDF"))

    def test_selected_visual_variants_extract_equivalently_and_negative_probes_abstain(self):
        from lab.local_import import local_handout

        variations = mb.build_variation_specs(seed=mb.BASE_SEED)
        wanted = [
            ("rc_zigzag", "reverse_paths"),
            ("rc_box", "split_symbols"),
            ("rc_box", "rename_nodes"),
            ("diode_rectifier", "split_symbols"),
            ("diode_rectifier", "mirror_x"),
            ("opamp_inverting", "rotate_180"),
            ("bjt_ce", "reverse_paths"),
            ("bjt_ce", "split_symbols_scale"),
        ]
        checked = 0
        for template, recipe in wanted:
            variation = next(
                item
                for item in variations
                if item["template"] == template and item["recipe"] == recipe
            )
            pdf_bytes, _ = mb._build_pdf_and_reference(variation)
            row = mb._evaluate_importer_result(
                pdf_bytes, variation["reference_graph"], local_handout
            )
            self.assertTrue(
                row["strict_exact"],
                f"{variation['id']} failed: {row['error_category']} "
                f"{row['error_codes']}",
            )
            checked += 1
        self.assertEqual(checked, len(wanted))

        negative = mb.evaluate_negative_probes(extractor=local_handout)
        self.assertEqual(negative["probes"], 13)
        self.assertEqual(negative["false_positives"], 0)
        self.assertEqual(negative["abstained"], negative["probes"])


class MetamorphicMetricTests(SimpleTestCase):
    def test_shorted_passive_is_wrong_confident_subcategory(self):
        reference = mb._reference_graph(
            [
                {
                    "id": "R1",
                    "kind": "R",
                    "value": "1k",
                    "pins": [
                        {"name": "a", "net": "in"},
                        {"name": "b", "net": "out"},
                    ],
                }
            ]
        )
        candidate = copy.deepcopy(reference)
        candidate["components"][0]["pins"][1]["net"] = "in"
        candidate["confidence"] = 0.91
        candidate["unknowns"] = []
        candidate["warnings"] = []

        def fake_extractor(_raw):
            return {
                "circuits": [
                    {
                        "page": 1,
                        "figure": "Figure 1",
                        "graph": candidate,
                        "netlist": "R1 in in 1k",
                        "config": {},
                    }
                ]
            }

        row = mb._evaluate_importer_result(b"pdf", reference, fake_extractor)
        self.assertTrue(row["captured"])
        self.assertFalse(row["strict_exact"])
        self.assertTrue(row["wrong_confident"])
        self.assertEqual(row["error_category"], "wrong_confident")
        self.assertEqual(row["failure_subcategory"], "wrong_confident_shorted_passive_pins")
        self.assertEqual(row["pin_total"], 2)
        self.assertEqual(row["net_total"], 2)
        summary = mb.summarize_metamorphic(
            [
                {
                    "id": "v1",
                    "template": "t",
                    "recipe": "r",
                    "ground_style": "bars",
                    "features": ["f"],
                    **row,
                }
            ]
        )
        self.assertEqual(summary["variations"], 1)
        self.assertEqual(summary["wrong_confident_count"], 1)
        self.assertEqual(
            summary["failure_subcategories"],
            {"wrong_confident_shorted_passive_pins": 1},
        )

    def test_phase1_comparison_detects_recovery_elimination_and_regression(self):
        def row(dataset, case, *, exact, wrong=False):
            return {
                "dataset": dataset,
                "case": case,
                "exact_graph": exact,
                "strict_exact": exact,
                "wrong_confident": wrong,
            }

        before = {
            "datasets": {
                "synthetic": {
                    "summary": {
                        "cases": 2,
                        "exact_graph_count": 1,
                        "wrong_confident_count": 1,
                        "captured": 2,
                        "abstained": 0,
                    }
                }
            },
            "rows": [
                row("synthetic", "fixed", exact=False, wrong=True),
                row("synthetic", "kept", exact=True),
            ],
        }
        after = {
            "datasets": {
                "synthetic": {
                    "summary": {
                        "cases": 2,
                        "exact_graph_count": 17,
                        "wrong_confident_count": 0,
                        "captured": 2,
                        "abstained": 0,
                    }
                }
            },
            "rows": [
                row("synthetic", "fixed", exact=True),
                row("synthetic", "kept", exact=True),
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            before_path = Path(folder) / "before.json"
            after_path = Path(folder) / "after.json"
            before_path.write_text(json.dumps(before), encoding="utf-8")
            after_path.write_text(json.dumps(after), encoding="utf-8")
            comparison = mb.compare_phase1_results(before_path, after_path)
        self.assertEqual(
            [item["case"] for item in comparison["recovered_cases"]], ["fixed"]
        )
        self.assertEqual(comparison["regressions"], [])
        self.assertEqual(comparison["wrong_confident_eliminated"], ["fixed"])
        self.assertTrue(comparison["targets"]["original_synthetic_exact_at_least_17"])
        self.assertTrue(
            comparison["targets"]["original_synthetic_wrong_confident_zero"]
        )
        self.assertTrue(comparison["targets_met"])

        after_regressed = copy.deepcopy(after)
        after_regressed["rows"][1]["exact_graph"] = False
        after_regressed["rows"][1]["strict_exact"] = False
        with tempfile.TemporaryDirectory() as folder:
            before_path = Path(folder) / "before.json"
            after_path = Path(folder) / "after.json"
            before_path.write_text(json.dumps(before), encoding="utf-8")
            after_path.write_text(json.dumps(after_regressed), encoding="utf-8")
            regressed = mb.compare_phase1_results(before_path, after_path)
        self.assertEqual(len(regressed["regressions"]), 1)
        self.assertFalse(regressed["targets"]["no_regression_on_previously_exact_vector_cases"])
        self.assertFalse(regressed["targets_met"])

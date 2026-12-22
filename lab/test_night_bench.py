"""Tests for the independent offline night benchmark (tools/night_bench.py)."""

import copy
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from tools import eval_circuits, night_bench


def _tiny_reference(value="1k"):
    components = [
        {
            "id": "V1",
            "kind": "V",
            "value": "5",
            "pins": [{"name": "a", "net": "in"}, {"name": "b", "net": "0"}],
        },
        {
            "id": "R1",
            "kind": "R",
            "value": value,
            "pins": [{"name": "a", "net": "in"}, {"name": "b", "net": "out"}],
        },
    ]
    return night_bench._reference_graph(components, 1, "figure-1")


def _circuit(graph, *, page=1, figure="Figure 1", config=None):
    return {
        "page": page,
        "figure": figure,
        "netlist": "V1 in 0 5\nR1 in out 1k",
        "graph": copy.deepcopy(graph),
        "config": config or {},
    }


class NightBenchGenerationTests(SimpleTestCase):
    def test_generation_is_deterministic_and_independent_of_extractor_renderer(self):
        with tempfile.TemporaryDirectory() as folder_a, tempfile.TemporaryDirectory() as folder_b:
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
                first = night_bench.generate_synthetic_dataset(folder_a, seed=20261221)
            second = night_bench.generate_synthetic_dataset(folder_b, seed=20261221)
            self.assertEqual(first["seed_manifest"], second["seed_manifest"])
            self.assertEqual(
                Path(first["case_manifest_path"]).read_bytes(),
                Path(second["case_manifest_path"]).read_bytes(),
            )
            manifest = json.loads(Path(first["case_manifest_path"]).read_text(encoding="utf-8"))
            cases = manifest["cases"]
            self.assertEqual(len(cases), len(night_bench.SYNTHETIC_CASES))
            self.assertEqual(
                len({case["id"] for case in cases}), len(cases), "duplicate synthetic case ids"
            )
            seed_manifest = first["seed_manifest"]
            coverage = seed_manifest["coverage"]
            for feature in [
                "vector",
                "raster",
                "ansi_zigzag",
                "iec_box_blue",
                "thin_mono",
                "renamed_nodes",
                "mirrored_passives",
                "rotated_passives",
                "crossing_bare",
                "dots_absent",
                "junction_dot",
                "common_emitter",
                "common_collector",
                "opamp_polarity_inverting",
                "opamp_polarity_noninverting",
                "missing_values",
                "multiple_figures",
                "perturbation_clean",
                "perturbation_blur",
                "perturbation_noise",
                "perturbation_blur_noise",
            ]:
                self.assertIn(feature, coverage, f"missing coverage tag {feature}")
            docs = {doc["document"]: doc for doc in seed_manifest["documents"]}
            self.assertTrue(docs["multi_figure"]["multi_figure"])
            self.assertEqual(len(docs["multi_figure"]["pages"]), 2)
            self.assertGreaterEqual(
                len([doc for doc in docs.values() if doc["raster"]]), 4
            )
            for case in cases:
                pdf = Path(folder_a) / case["pdf"]
                graph_path = Path(folder_a) / case["reference"]
                self.assertTrue(pdf.is_file(), case["id"])
                self.assertTrue(graph_path.is_file(), case["id"])
                graph = json.loads(graph_path.read_text(encoding="utf-8"))
                self.assertEqual(graph["schema"], "scopesense.circuit_graph/1")
                self.assertTrue(graph["components"])
                self.assertTrue(all(comp["pins"] for comp in graph["components"]))
            # Ground truth reflects declared changes, not an extractor guess.
            missing = json.loads(
                (Path(folder_a) / "graphs/missing_values.json").read_text(encoding="utf-8")
            )
            values = {comp["id"]: comp["value"] for comp in missing["components"]}
            self.assertEqual(values["R1"], "?")
            self.assertEqual(values["C1"], "?")
            renamed = json.loads(
                (Path(folder_a) / "graphs/parallel_caps_renamed.json").read_text(
                    encoding="utf-8"
                )
            )
            nets = {pin["net"] for comp in renamed["components"] for pin in comp["pins"]}
            self.assertIn("node_alpha", nets)
            self.assertIn("node_beta", nets)

    def test_case_manifest_is_compatible_with_eval_circuits(self):
        with tempfile.TemporaryDirectory() as folder:
            generated = night_bench.generate_synthetic_dataset(folder, seed=7)
            cases = eval_circuits.load_cases(generated["case_manifest_path"])
            self.assertEqual(len(cases), len(night_bench.SYNTHETIC_CASES))
            for case in cases:
                self.assertIn("reference_graph", case)
                self.assertTrue(case["reference_graph"]["components"])
                pdf = Path(folder) / case["pdf"]
                self.assertTrue(pdf.is_file())
            ids = [case["id"] for case in cases]
            self.assertIn("raster_clean_rc_lp", ids)
            self.assertIn("multi_figure_p2_fig1", ids)


class NightBenchMetricsTests(SimpleTestCase):
    def _evaluate_fake(self, cases, extractor):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for pdf_name in {case["pdf"] for case in cases}:
                (root / pdf_name).write_bytes(b"fake-pdf")
            with (
                patch.object(eval_circuits, "_simulates", return_value=(False, "stubbed")),
                patch.object(
                    eval_circuits, "_simulates_nominal", return_value=(False, "stubbed")
                ),
            ):
                rows, recorder, _ = night_bench.evaluate_dataset(
                    "synthetic", cases, root, extractor=extractor
                )
            metrics = night_bench.compute_figure_metrics(
                cases, rows, recorder, dataset="synthetic"
            )
            return rows, metrics, night_bench.summarize_rows(rows, figure_metrics=metrics)

    def test_failures_stay_in_denominators_and_figure_precision_recall(self):
        ref = _tiny_reference("1k")

        def case(cid, doc, page, figure):
            return {
                "id": cid,
                "dataset": "synthetic",
                "document": doc,
                "pdf": f"{doc}.pdf",
                "page": page,
                "figure": figure,
                "perturbation": "none",
                "features": ["vector"],
                "reference_graph": copy.deepcopy(ref),
            }

        cases_doc_a = [case("a1", "doc_a", 1, "Figure 1")]
        cases_doc_b = [
            case("b1", "doc_b", 1, "Figure 1"),
            case("b2", "doc_b", 1, "Figure 2"),
        ]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "doc_a.pdf").write_bytes(b"a")
            (root / "doc_b.pdf").write_bytes(b"b")
            with (
                patch.object(eval_circuits, "_simulates", return_value=(False, "stubbed")),
                patch.object(
                    eval_circuits, "_simulates_nominal", return_value=(False, "stubbed")
                ),
            ):
                rows_a, rec_a, _ = night_bench.evaluate_dataset(
                    "synthetic", cases_doc_a, root, extractor=lambda _raw: {
                        "circuits": [
                            _circuit(ref, page=1, figure="Figure 1"),
                            _circuit(ref, page=1, figure="Figure 2"),
                        ]
                    }
                )
                rows_b, rec_b, _ = night_bench.evaluate_dataset(
                    "synthetic", cases_doc_b, root, extractor=lambda _raw: {
                        "circuits": [_circuit(ref, page=1, figure="Figure 1")]
                    }
                )
            fig_a = night_bench.compute_figure_metrics(
                cases_doc_a, rows_a, rec_a, dataset="synthetic"
            )
            fig_b = night_bench.compute_figure_metrics(
                cases_doc_b, rows_b, rec_b, dataset="synthetic"
            )
            self.assertEqual((fig_a["expected_figures"], fig_a["predicted_figures"]), (1, 2))
            self.assertEqual(fig_a["false_positives"], 1)
            self.assertEqual(fig_a["figure_precision"], 0.5)
            self.assertEqual((fig_b["expected_figures"], fig_b["predicted_figures"]), (2, 1))
            self.assertEqual(fig_b["false_negatives"], 1)
            self.assertEqual(fig_b["figure_recall"], 0.5)
            rows = rows_a + rows_b
            summary = night_bench.summarize_rows(rows, figure_metrics=fig_b)
            self.assertEqual(summary["cases"], 3)
            self.assertEqual(summary["abstained"], 1)
            self.assertEqual(summary["exact_graph_count"], 2)
            self.assertAlmostEqual(summary["exact_graph_rate"], 2 / 3, places=6)
            self.assertAlmostEqual(summary["abstention_rate"], 1 / 3, places=6)
            # Abstracted failure keeps expected pins/nets in the denominator.
            self.assertEqual(summary["pin_total"], 12)
            self.assertEqual(summary["net_total"], 9)
            self.assertAlmostEqual(summary["pin_accuracy"], 8 / 12, places=6)
            self.assertAlmostEqual(summary["net_accuracy"], 6 / 9, places=6)
            self.assertEqual(summary["figure_recall"], 0.5)
            self.assertEqual(summary["simulation_rate_raw"], 0.0)
            self.assertGreaterEqual(summary["mean_seconds"], 0.0)  # a mocked page can take less than the clock can show

    def test_wrong_confident_and_missing_value_invention(self):
        ref = _tiny_reference("?")
        candidate = _tiny_reference("1k")  # invents a value for a missing part
        candidate["components"][1]["id"] = "R1"
        case = {
            "id": "missing-invented",
            "dataset": "synthetic",
            "document": "doc",
            "pdf": "doc.pdf",
            "page": 1,
            "figure": "Figure 1",
            "perturbation": "none",
            "features": ["missing_values"],
            "reference_graph": ref,
        }
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "doc.pdf").write_bytes(b"pdf")
            graph = copy.deepcopy(candidate)
            graph["confidence"] = 0.92
            graph["unknowns"] = []
            graph["warnings"] = []
            with (
                patch.object(eval_circuits, "_simulates", return_value=(False, "stubbed")),
                patch.object(
                    eval_circuits, "_simulates_nominal", return_value=(True, "")
                ),
            ):
                rows, recorder, _ = night_bench.evaluate_dataset(
                    "synthetic",
                    [case],
                    root,
                    extractor=lambda _raw: {
                        "circuits": [
                            {
                                "page": 1,
                                "figure": "Figure 1",
                                "netlist": "V1 in 0 5\nR1 in out 1k",
                                "graph": graph,
                                "config": {},
                            }
                        ]
                    },
                )
        row = rows[0]
        self.assertTrue(row["captured"])
        self.assertTrue(row["exact_graph"], "graph_diff treats '?' as a wildcard")
        self.assertFalse(row["strict_exact"])
        self.assertEqual(row["missing_expected"], 1)
        self.assertEqual(row["missing_preserved"], 0)
        self.assertTrue(row["captured_incorrect"])
        self.assertTrue(row["wrong_confident"])
        summary = night_bench.summarize_rows(rows)
        self.assertEqual(summary["wrong_confident_count"], 1)
        self.assertEqual(summary["wrong_confident_rate"], 1.0)
        self.assertEqual(summary["missing_value_preservation_rate"], 0.0)
        self.assertEqual(summary["simulation_rate_nominal"], 1.0)

    def test_matcher_guard_avoids_combinatorial_enumeration(self):
        def many_resistors(count):
            components = [
                {
                    "id": f"R{index}",
                    "kind": "R",
                    "value": "1k",
                    "pins": [
                        {"name": "a", "net": f"n{index}"},
                        {"name": "b", "net": f"n{index + 1}"},
                    ],
                }
                for index in range(count)
            ]
            return night_bench._reference_graph(components, 1, "figure-1")

        reference = many_resistors(9)
        candidate = many_resistors(9)
        risk = night_bench.matcher_permutation_risk(reference, candidate)
        self.assertGreater(risk["largest"], night_bench.MATCH_PERMUTATION_LIMIT)

        import lab.graph_diff as graph_diff

        guarded = night_bench.safe_compare_graphs(reference, candidate)
        self.assertFalse(guarded["exact"])
        self.assertTrue(
            any(warning["code"] == "matcher_guard" for warning in guarded["warnings"])
        )
        with night_bench.guarded_graph_matcher():
            guarded_again = graph_diff.compare_graphs(reference, candidate)
        self.assertTrue(
            any(warning["code"] == "matcher_guard" for warning in guarded_again["warnings"])
        )
        small = night_bench.safe_compare_graphs(_tiny_reference("1k"), _tiny_reference("1k"))
        self.assertTrue(small["exact"])
        self.assertNotIn(
            "matcher_guard", {warning["code"] for warning in small["warnings"]}
        )


class NightBenchErrorAndIntegrationTests(SimpleTestCase):
    def test_missing_pdf_and_zero_cases_are_explicit_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(night_bench.NightBenchError, "Missing PDF"):
                night_bench.run_benchmark(
                    out_dir=Path(folder) / "out",
                    pdf_root=Path(folder) / "empty",
                    datasets=("development",),
                    extra_root=None,
                    write=False,
                )
            with self.assertRaisesRegex(night_bench.NightBenchError, "No synthetic cases"):
                night_bench.evaluate_dataset(
                    "synthetic",
                    [],
                    Path(folder),
                    extractor=lambda _raw: {"circuits": []},
                )
            with self.assertRaisesRegex(
                night_bench.NightBenchError, "Zero evaluated cases"
            ):
                night_bench.run_benchmark(
                    out_dir=Path(folder) / "zero",
                    datasets=("development", "synthetic"),
                    only=["definitely-not-a-case-id"],
                    extra_root=None,
                    write=False,
                )
            self.assertEqual(
                night_bench.summarize_rows([])["status"],
                "unavailable",
            )

    def test_real_importer_smoke_on_generated_vector_and_raster(self):
        with tempfile.TemporaryDirectory() as folder:
            result = night_bench.run_benchmark(
                out_dir=Path(folder),
                datasets=("synthetic",),
                only=[
                    "rc_lp_ansi",
                    "raster_clean_rc_lp",
                    "missing_values",
                    "printed_netlist_rc",
                ],
                extra_root=None,
                write=False,
            )
            rows = {row["case"]: row for row in result["rows"]}
            self.assertEqual(len(rows), 4)
            self.assertTrue(rows["rc_lp_ansi"]["captured"])
            self.assertTrue(rows["rc_lp_ansi"]["exact_graph"])
            self.assertTrue(rows["rc_lp_ansi"]["strict_exact"])
            self.assertTrue(rows["missing_values"]["strict_exact"])
            self.assertEqual(rows["missing_values"]["missing_preserved"], 2)
            self.assertEqual(rows["missing_values"]["missing_expected"], 2)
            self.assertGreater(rows["missing_values"]["graph_unknowns"], 0)
            self.assertFalse(rows["missing_values"]["wrong_confident"])
            self.assertFalse(rows["raster_clean_rc_lp"]["captured"])
            self.assertTrue(rows["raster_clean_rc_lp"]["abstained"])
            self.assertIn("raster", str(rows["raster_clean_rc_lp"].get("error", "")).lower())
            self.assertTrue(rows["printed_netlist_rc"]["exact_graph"])
            self.assertTrue(rows["printed_netlist_rc"]["simulates"])
            summary = result["datasets"]["synthetic"]["summary"]
            self.assertEqual(summary["cases"], 4)
            self.assertEqual(summary["abstained"], 1)
            self.assertGreaterEqual(summary["pin_total"], 1)

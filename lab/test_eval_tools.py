"""Offline tests for the circuit/raster evaluation helpers."""

from django.test import SimpleTestCase

from tools import eval_circuits, eval_raster

from .test_graph_diff import comp, graph


class EvalCircuitsTests(SimpleTestCase):
    def test_missing_value_sanitizer_keeps_component_count(self):
        net = "V1 in 0 ?\nR1 in out ?\nQ1 out in 0 QNPN"
        clean = eval_circuits.sanitize_netlist(net)
        self.assertNotIn("?", clean)
        self.assertEqual(len(clean.splitlines()), 3)

    def test_graph_from_netlist_preserves_pin_roles(self):
        g = eval_circuits.graph_from_netlist(
            "V1 in 0 0\nR1 in out 1k\nQ1 out in 0 QNPN\nE1 y 0 x 0 100k"
        )
        by_id = {component["id"]: component for component in g["components"]}
        self.assertEqual([p["name"] for p in by_id["Q1"]["pins"]], ["c", "b", "e"])
        self.assertEqual(by_id["E1"]["pins"][0], {"name": "out", "net": "y"})
        self.assertEqual(by_id["R1"]["value"], "1k")

    def test_evaluate_cases_scores_capture_and_abstention(self):
        reference = graph(
            comp("V1", "V", [("a", "in"), ("b", "0")], "0"),
            comp("R1", "R", [("a", "in"), ("b", "out")], "1k"),
        )
        candidate = graph(
            comp("VS", "V", [("a", "src"), ("b", "0")], "0"),
            comp("RX", "R", [("a", "src"), ("b", "load")], "1k"),
        )
        case = {
            "id": "case-ok",
            "group": "vector",
            "pdf": "unused.pdf",
            "page": 1,
            "figure": "Figure 1",
            "reference_graph": reference,
        }
        abstain = {**case, "id": "case-abstain"}

        def fake_extractor(_raw):
            return {
                "circuits": [
                    {
                        "page": 1,
                        "figure": "Figure 1",
                        "netlist": "VS src 0 0\nRX src load 1k",
                        "graph": candidate,
                        "config": {},
                    }
                ]
            }

        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "unused.pdf"
            pdf.write_bytes(b"%PDF")
            case["pdf"] = str(pdf)
            abstain["pdf"] = str(pdf)
            with patch.object(eval_circuits, "_simulates", return_value=(False, "")):
                with patch.object(
                    eval_circuits, "_simulates_nominal", return_value=(False, "")
                ):
                    ok = eval_circuits.evaluate_case(case, extractor=fake_extractor)
        self.assertTrue(ok["captured"])
        self.assertFalse(ok["abstained"])
        self.assertAlmostEqual(ok["component_precision"], 1.0)
        self.assertAlmostEqual(ok["pin_accuracy"], 1.0)
        self.assertEqual(ok["ned"], 0)
        self.assertGreaterEqual(ok["seconds"], 0.0)

        def abstaining(_raw):
            raise ValueError("Only raster or scanned diagrams were found.")

        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "unused.pdf"
            pdf.write_bytes(b"%PDF")
            abstain["pdf"] = str(pdf)
            missed = eval_circuits.evaluate_case(abstain, extractor=abstaining)
        self.assertFalse(missed["captured"])
        self.assertTrue(missed["abstained"])
        self.assertEqual(missed["component_recall"], 0.0)
        self.assertEqual(missed["ned"], 2)
        summary = eval_circuits.summarize([ok, missed])
        self.assertEqual(summary["cases"], 2)
        self.assertAlmostEqual(summary["figure_capture_rate"], 0.5)
        self.assertAlmostEqual(summary["abstention_rate"], 0.5)


class EvalRasterTests(SimpleTestCase):
    def test_iou_and_perfect_prediction_metrics(self):
        box = [0.1, 0.1, 0.3, 0.3]
        self.assertAlmostEqual(eval_raster.box_iou(box, box), 1.0)
        self.assertAlmostEqual(eval_raster.box_iou(box, [0.3, 0.3, 0.5, 0.5]), 0.0)
        cases = [
            {
                "id": "c1",
                "annotations": [
                    {"class": "Resistor", "box": box},
                    {"class": "Diode", "box": [0.5, 0.5, 0.7, 0.7]},
                ],
            }
        ]
        predictions = {
            "c1": [
                {"class": "Resistor", "score": 0.9, "box": box},
                {"class": "Diode", "score": 0.8, "box": [0.5, 0.5, 0.7, 0.7]},
            ]
        }
        report = eval_raster.evaluate_predictions(cases, predictions)
        self.assertEqual((report["tp"], report["fp"], report["fn"]), (2, 0, 0))
        self.assertAlmostEqual(report["precision"], 1.0)
        self.assertAlmostEqual(report["recall"], 1.0)
        self.assertAlmostEqual(report["map50"], 1.0)

    def test_class_or_location_mismatch_counts_as_error(self):
        cases = [
            {"id": "c1", "annotations": [{"class": "Resistor", "box": [0.1, 0.1, 0.3, 0.3]}]}
        ]
        predictions = {
            "c1": [
                {"class": "Capacitor", "score": 0.9, "box": [0.1, 0.1, 0.3, 0.3]},
                {"class": "Resistor", "score": 0.8, "box": [0.7, 0.7, 0.9, 0.9]},
            ]
        }
        report = eval_raster.evaluate_predictions(cases, predictions)
        self.assertEqual((report["tp"], report["fp"], report["fn"]), (0, 2, 1))

    def test_raw_stats_and_onnx_decoder(self):
        raw = [0.0, 1.0, 2.0]
        stats = eval_raster.raw_stats(raw, [0.0, 1.001, 2.0])
        self.assertTrue(stats["same_shape"])
        self.assertAlmostEqual(stats["max_abs_diff"], 0.001, places=6)
        meta = {
            "imgsz": 960,
            "new_w": 960,
            "new_h": 960,
            "left": 0,
            "top": 0,
            "orig_w": 100,
            "orig_h": 100,
        }
        import numpy as np

        raw = np.zeros((1, 14, 1), dtype=float)
        raw[0, :4, 0] = [480.0, 480.0, 100.0, 100.0]
        raw[0, 4, 0] = 0.9
        detections = eval_raster.decode_raw(raw, eval_raster.SINA_NAMES, meta)
        self.assertEqual(len(detections), 1)
        self.assertEqual(detections[0]["class"], "Resistor")
        self.assertEqual(detections[0]["box"], [0.44792, 0.44792, 0.55208, 0.55208])

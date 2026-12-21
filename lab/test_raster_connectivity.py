"""Phase 3 regression tests for raster connectivity and electrical graph reconstruction."""

from django.test import SimpleTestCase

from . import raster_import
from .circuit_graph import validate_graph


def _pin_result():
    return {
        "symbols": {
            "R1": {
                "status": "ok",
                "confidence": 0.9,
                "pins": {
                    "a": {"point": [10.0, 30.0], "confidence": 0.7},
                    "b": {"point": [10.0, 60.0], "confidence": 0.7},
                },
            },
            "R2": {
                "status": "ok",
                "confidence": 0.9,
                "pins": {
                    "a": {"point": [90.0, 30.0], "confidence": 0.7},
                    "b": {"point": [90.0, 60.0], "confidence": 0.7},
                },
            },
            "G1": {
                "status": "ok",
                "confidence": 0.9,
                "pins": {"gnd": {"point": [10.0, 70.0], "confidence": 0.7}},
            },
            "G2": {
                "status": "ok",
                "confidence": 0.9,
                "pins": {"gnd": {"point": [90.0, 70.0], "confidence": 0.7}},
            },
        },
        "warnings": [],
    }


class GroundNetRegressionTests(SimpleTestCase):
    def test_distinct_ground_symbols_merge_to_spice_node_zero(self):
        """Regression: preferred name "0" was sanitized to "n0"."""
        detections = [
            {"id": "R1", "class": "resistor", "box": [0.05, 0.2, 0.15, 0.65], "score": 0.9},
            {"id": "R2", "class": "resistor", "box": [0.85, 0.2, 0.95, 0.65], "score": 0.9},
            {"id": "G1", "class": "ground", "box": [0.05, 0.7, 0.15, 0.85], "score": 0.9},
            {"id": "G2", "class": "ground", "box": [0.85, 0.7, 0.95, 0.85], "score": 0.9},
        ]
        trace = {
            "segments": [
                [[10.0, 60.0], [10.0, 70.0]],
                [[90.0, 60.0], [90.0, 70.0]],
            ],
            "junctions": [],
            "contacts": [],
            "warnings": [],
        }
        transform = raster_import.make_transform([0, 0, 100, 100], (100, 100), (100, 100))
        draft, record, diagnostics = raster_import._build_figure(
            1, 1, detections, trace, transform, [], pin_result=_pin_result()
        )
        self.assertIsNotNone(draft)
        self.assertIsNone(record)
        graph = draft["graph"]
        self.assertEqual(validate_graph(graph), [])
        pins = {
            (component["id"], pin["name"]): pin["net"]
            for component in graph["components"]
            for pin in component["pins"]
        }
        self.assertEqual(pins[("R1", "b")], "0")
        self.assertEqual(pins[("R2", "b")], "0")
        self.assertNotIn("n0", set(pins.values()))
        ground_nets = [net for net in graph["nets"] if net["name"] == "0"]
        self.assertTrue(ground_nets)
        self.assertTrue(all(net["ground"] for net in ground_nets))
        self.assertEqual(
            sorted(
                (p["component"], p["pin"])
                for net in ground_nets
                for p in net["pins"]
            ),
            [("R1", "b"), ("R2", "b")],
        )
        self.assertTrue(diagnostics["draft"])

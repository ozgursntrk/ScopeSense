"""Phase 3 regression tests for raster connectivity and electrical graph reconstruction."""

import cv2
import numpy as np
from django.test import SimpleTestCase

from . import raster_import, raster_ports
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


class PortAndSupplyRecognitionTests(SimpleTestCase):
    def test_label_classification_categories(self):
        cases = {
            "GND": ("ground", "0"),
            "AGND": ("ground", "agnd"),
            "VCC": ("supply", "vcc"),
            "VDD_3": ("supply", "vdd_3"),
            "VEE": ("supply", "vee"),
            "VSS": ("supply", "vss"),
            "+5V": ("supply", "+5v"),
            "+12V": ("supply", "+12v"),
            "-15V": ("supply", "-15v"),
            "Vi+": ("port", "vi+"),
            "Vi-": ("port", "vi-"),
            "Vo+": ("port", "vo+"),
            "Vo-": ("port", "vo-"),
            "TP3": ("test_point", "tp3"),
            "BIAS": ("net_label", "bias"),
        }
        for text, (kind, net_name) in cases.items():
            result = raster_ports.classify_label(text)
            self.assertIsNotNone(result, text)
            self.assertEqual(result["kind"], kind, text)
            self.assertEqual(result["net_name"], net_name, text)
        self.assertEqual(raster_ports.classify_label("VEE")["polarity"], "negative")
        self.assertEqual(raster_ports.classify_label("VCC")["polarity"], "positive")
        self.assertEqual(raster_ports.classify_label("-15V")["polarity"], "negative")
        self.assertIsNone(raster_ports.classify_label("3.9k"))
        self.assertIsNone(raster_ports.classify_label("100"))
        near_source = raster_ports.classify_label("+5V", near_source=True)
        self.assertEqual(near_source["kind"], "component_value")

    def test_open_circle_terminal_detection(self):
        rgb = np.full((120, 140, 3), 255, dtype=np.uint8)
        cv2.line(rgb, (20, 60), (100, 60), (0, 0, 0), 2)
        cv2.circle(rgb, (105, 60), 5, (0, 0, 0), 2)
        circles = raster_ports.detect_open_circles(rgb, [])
        self.assertEqual(len(circles), 1)
        cx, cy = circles[0]["center"]
        self.assertAlmostEqual(cx, 105.0, delta=1.5)
        self.assertAlmostEqual(cy, 60.0, delta=1.5)
        # A digit-like detached glyph ring must not be reported as a terminal.
        text_rgb = np.full((120, 140, 3), 255, dtype=np.uint8)
        cv2.putText(text_rgb, "9", (40, 70), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2)
        self.assertEqual(raster_ports.detect_open_circles(text_rgb, []), [])

    def test_repeated_explicit_labels_and_numeric_voltage_policy(self):
        rgb = np.full((160, 220, 3), 255, dtype=np.uint8)
        trace = {
            "segments": [
                [[20.0, 40.0], [80.0, 40.0]],
                [[140.0, 40.0], [200.0, 40.0]],
            ],
            "junctions": [],
            "contacts": [],
            "warnings": [],
        }
        vcc = raster_ports.recognize_ports(
            rgb,
            [],
            trace=trace,
            use_ocr=False,
            labels=[
                {"text": "VCC", "bbox": [40.0, 22.0, 62.0, 36.0]},
                {"text": "VCC", "bbox": [160.0, 22.0, 182.0, 36.0]},
            ],
        )
        self.assertEqual(len(vcc["supplies"]), 2)
        group = next(group for group in vcc["net_aliases"] if group["net_name"] == "vcc")
        self.assertTrue(group["merge"])
        self.assertEqual(len(group["attachments"]), 2)
        self.assertEqual(vcc["warnings"], [])

        # Same numeric voltage label as two independent source values: not a net.
        detections = [
            {"id": "V1", "class": "voltage", "box": [0.05, 0.15, 0.25, 0.4], "score": 0.9},
            {"id": "V2", "class": "voltage", "box": [0.65, 0.15, 0.85, 0.4], "score": 0.9},
        ]
        source_values = raster_ports.recognize_ports(
            rgb,
            detections,
            trace=trace,
            use_ocr=False,
            labels=[
                {"text": "+5V", "bbox": [30.0, 50.0, 55.0, 64.0]},
                {"text": "+5V", "bbox": [150.0, 50.0, 175.0, 64.0]},
            ],
        )
        self.assertEqual(source_values["supplies"], [])
        self.assertEqual(len(source_values["ignored_value_labels"]), 2)

        # Repeated numeric rail labels with multiple independent sources present
        # stay separate under the conservative ambiguity rule.
        trace_low = {
            "segments": [
                [[20.0, 120.0], [80.0, 120.0]],
                [[140.0, 120.0], [200.0, 120.0]],
            ],
            "junctions": [],
            "contacts": [],
            "warnings": [],
        }
        ambiguous = raster_ports.recognize_ports(
            rgb,
            detections,
            trace=trace_low,
            use_ocr=False,
            labels=[
                {"text": "+5V", "bbox": [40.0, 96.0, 62.0, 112.0]},
                {"text": "+5V", "bbox": [160.0, 96.0, 182.0, 112.0]},
            ],
        )
        group = next(group for group in ambiguous["net_aliases"] if group["net_name"] == "+5v")
        self.assertFalse(group["merge"])
        self.assertTrue(any("independent sources" in w for w in ambiguous["warnings"]))

    def test_open_circle_port_with_label_and_unattached_label(self):
        rgb = np.full((160, 220, 3), 255, dtype=np.uint8)
        cv2.line(rgb, (40, 80), (125, 80), (0, 0, 0), 2)
        cv2.circle(rgb, (130, 80), 5, (0, 0, 0), 2)
        trace = {
            "segments": [[[40.0, 80.0], [125.0, 80.0]]],
            "junctions": [],
            "contacts": [],
            "warnings": [],
        }
        result = raster_ports.recognize_ports(
            rgb,
            [],
            trace=trace,
            use_ocr=False,
            labels=[
                {"text": "Vo+", "bbox": [145.0, 72.0, 180.0, 90.0]},
                {"text": "Vi-", "bbox": [10.0, 120.0, 44.0, 138.0]},
            ],
        )
        port = result["ports"][0]
        self.assertEqual(port["label"], "Vo+")
        self.assertEqual(port["role"], "output")
        self.assertEqual(port["net_name"], "vo+")
        self.assertEqual(port["anchor_kind"], "open_circle")
        self.assertEqual(len(result["unattached_labels"]), 1)
        # Label at a location with no wire/pin/port anchor is not attached.
        far = raster_ports.recognize_ports(
            rgb,
            [],
            trace=trace,
            use_ocr=False,
            labels=[{"text": "Vi-", "bbox": [10.0, 120.0, 44.0, 138.0]}],
        )
        self.assertTrue(all(port.get("label") is None for port in far["ports"]))
        self.assertEqual(len(far["unattached_labels"]), 1)

"""Phase 3 regression tests for raster connectivity and electrical graph reconstruction."""

import json
import os
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from django.test import SimpleTestCase

from . import (
    detector,
    raster_confidence,
    raster_connectivity,
    raster_import,
    raster_pins,
    raster_ports,
    raster_wires,
)
from .circuit_graph import NetResolver, validate_graph
from .local_import import local_handout
from .test_raster_pins import build_dataset, build_phase3_dataset

ROOT = Path(__file__).resolve().parents[1]
NEWLAB = ROOT / "tmp" / "input" / "newlab"
SINA_MODEL = ROOT.parent.parent / "ic.onnx"

REAL_PDF_REFERENCES = {
    "3.pdf": {
        "nets": {
            "0": [["R1", "b"], ["Q2", "c"]],
            "V12": [["R5", "b"], ["Q1", "c"]],
            "VN1": [["R5", "a"], ["D1", "a"], ["Q1", "b"]],
            "VD1C": [["D1", "b"], ["R6", "b"]],
            "VIN": [["R6", "a"], ["R3", "b"]],
            "VN3": [["R3", "a"], ["D2", "a"]],
            "VN2": [["D2", "b"], ["R1", "a"], ["Q2", "b"]],
            "VOUT": [["R4", "b"], ["R2", "b"]],
            "VQ1E": [["Q1", "e"], ["R4", "a"]],
            "VN4": [["Q2", "e"], ["R2", "a"]],
        },
        "supply_labels": {"12V": "V12"},
        "ports": {},
    },
    "5.pdf": {
        "nets": {
            "0": [["Q1", "e"], ["Q3", "e"]],
            "V12": [["R1", "a"], ["R2", "b"], ["R3", "b"]],
            "VMIRROR": [["R2", "a"], ["Q1", "c"], ["Q1", "b"], ["Q3", "b"]],
            "VOUTP": [["R1", "b"], ["Q2", "c"]],
            "VI_N": [["Q2", "b"]],
            "VTAIL": [["Q2", "e"], ["Q3", "c"], ["Q4", "e"]],
            "VOUTN": [["R3", "a"], ["Q4", "c"]],
            "VI_P": [["Q4", "b"]],
        },
        "supply_labels": {"12V": "V12"},
        "ports": {
            "Vo-": ("output", "VOUTN"),
            "Vo+": ("output", "VOUTP"),
            "Vi+": ("input", "VI_P"),
            "Vi-": ("input", "VI_N"),
        },
    },
}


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

    def test_pdf_text_layer_labels_are_mapped_into_crop_and_attached(self):
        rgb = np.full((120, 220, 3), 255, dtype=np.uint8)
        cv2.line(rgb, (20, 20), (120, 20), (0, 0, 0), 2)
        transform = raster_import.make_transform([0, 0, 200, 120], (200, 120), (220, 120))
        # Page PDF coordinates are bottom-left; crop y = 120 - page_y.
        geometry = {
            "width": 200,
            "height": 120,
            "labels": [
                {"text": "VCC", "bbox": [22, 92, 52, 104]},
                {"text": "bodytext", "bbox": [10, 10, 60, 18]},
            ],
        }
        trace = {
            "segments": [[[20.0, 20.0], [120.0, 20.0]]],
            "junctions": [],
            "contacts": [],
            "warnings": [],
        }
        result = raster_ports.recognize_ports(
            rgb,
            [],
            trace=trace,
            geometry=geometry,
            transform=transform,
            use_ocr=False,
        )
        self.assertTrue(any(item["text"] == "VCC" for item in result["labels"]))
        group = next(group for group in result["net_aliases"] if group["net_name"] == "vcc")
        self.assertEqual(group["kind"], "supply")
        self.assertEqual(group["attachments"][0]["anchor_kind"], "wire")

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


def _pin_result_from(entries):
    symbols = {}
    for ident, data in entries.items():
        pins = {}
        for name, value in data["pins"].items():
            if (
                isinstance(value, tuple)
                and len(value) == 2
                and isinstance(value[0], (list, tuple))
            ):
                point, confidence = value
            else:
                point, confidence = value, data.get("pin_confidence", 0.85)
            pins[name] = {
                "point": [float(point[0]), float(point[1])],
                "confidence": float(confidence),
                "policy_accepted": True,
            }
        symbols[ident] = {
            "status": data.get("status", "ok"),
            "confidence": float(data.get("confidence", 0.9)),
            "polarity": data.get("polarity"),
            "pins": pins,
            "warnings": list(data.get("warnings") or []),
            "policy_accepted": data.get("status", "ok") == "ok",
        }
    return {"symbols": symbols, "warnings": []}


def _det(ident, cls, x1, y1, x2, y2, width, height):
    return {
        "id": ident,
        "class": cls,
        "box": [x1 / width, y1 / height, x2 / width, y2 / height],
        "score": 0.9,
    }


def _resolver_roots(segments, points, junctions=()):
    resolver = NetResolver(segments, junctions, tol=0.45)
    return [resolver.roots_at(point, tol=3.5) for point in points]


class ConnectivityReconstructionTests(SimpleTestCase):
    def test_pin_abutment_recovers_direct_transistor_resistor_joint(self):
        width, height = 220, 160
        rgb = np.full((height, width, 3), 255, dtype=np.uint8)
        cv2.line(rgb, (95, 74), (120, 80), (0, 0, 0), 2)
        cv2.line(rgb, (121, 80), (145, 86), (0, 0, 0), 2)
        detections = [
            _det("Q1", "bjt", 44, 32, 121, 88, width, height),
            _det("R4", "resistor", 118, 78, 180, 140, width, height),
        ]
        pin_result = _pin_result_from(
            {
                "Q1": {
                    "pins": {
                        "base": (55, 60),
                        "collector": (70, 40),
                        "emitter": (120, 80),
                    }
                },
                "R4": {
                    "pins": {
                        "a": (121, 80),
                        "b": (150, 130),
                    }
                },
            }
        )
        trace = {"segments": [], "junctions": [], "contacts": [], "warnings": []}
        result = raster_connectivity.reconstruct_connectivity(
            rgb, detections, pin_result, trace, ports_result={"open_circles": []}
        )
        methods = [item["method"] for item in result["inferred_segments"]]
        self.assertIn("pin_abutment", methods)
        abut = next(item for item in result["inferred_segments"] if item["method"] == "pin_abutment")
        self.assertIn("Q1.emitter", abut["pins"])
        self.assertIn("R4.a", abut["pins"])
        roots = _resolver_roots(
            result["trace"]["segments"],
            [(120, 80), (121, 80), (55, 60), (150, 130)],
        )
        self.assertTrue(roots[0] and roots[0] == roots[1])
        self.assertNotEqual(roots[0], roots[2])
        self.assertNotEqual(roots[0], roots[3])

    def test_fragmented_segments_at_pin_merge_through_pin_bridge(self):
        width, height = 220, 160
        rgb = np.full((height, width, 3), 255, dtype=np.uint8)
        cv2.line(rgb, (40, 60), (160, 60), (0, 0, 0), 2)
        detections = [_det("R3", "resistor", 30, 20, 130, 110, width, height)]
        pin_result = _pin_result_from(
            {"R3": {"pins": {"a": (80, 60), "b": (120, 60)}}}
        )
        trace = {
            "segments": [
                [[40.0, 60.0], [74.0, 60.0]],
                [[86.0, 60.0], [160.0, 60.0]],
            ],
            "junctions": [],
            "contacts": [],
            "warnings": [],
        }
        result = raster_connectivity.reconstruct_connectivity(
            rgb, detections, pin_result, trace, ports_result={"open_circles": []}
        )
        bridges = [
            item
            for item in result["inferred_segments"]
            if item["method"] == "pin_segment_bridge" and "R3.a" in item["pins"]
        ]
        self.assertGreaterEqual(len(bridges), 2)
        roots = _resolver_roots(result["trace"]["segments"], [(80, 60), (74, 60), (86, 60)])
        self.assertTrue(roots[0] and roots[0] == roots[1] == roots[2])

    def test_missing_lead_gap_to_wire_segment_is_bridged_only_with_ink(self):
        width, height = 220, 160
        rgb = np.full((height, width, 3), 255, dtype=np.uint8)
        cv2.line(rgb, (80, 60), (95, 64), (0, 0, 0), 2)
        cv2.line(rgb, (95, 64), (160, 70), (0, 0, 0), 2)
        detections = [_det("Q1", "bjt", 30, 20, 78, 90, width, height)]
        pin_result = _pin_result_from(
            {
                "Q1": {
                    "pins": {
                        "base": (45, 55),
                        "collector": (50, 30),
                        "emitter": (80, 60),
                    }
                }
            }
        )
        trace = {
            "segments": [[[92.0, 64.0], [160.0, 70.0]]],
            "junctions": [],
            "contacts": [],
            "warnings": [],
        }
        result = raster_connectivity.reconstruct_connectivity(
            rgb, detections, pin_result, trace, ports_result={"open_circles": []}
        )
        gap_links = [
            item for item in result["inferred_segments"] if item["method"] == "gap_pin_wire"
        ]
        self.assertTrue(any("Q1.emitter" in item["pins"] for item in gap_links))
        roots = _resolver_roots(result["trace"]["segments"], [(80, 60), (92, 64)])
        self.assertTrue(roots[0] and roots[0] == roots[1])

    def test_close_terminals_without_ink_do_not_merge(self):
        width, height = 220, 160
        rgb = np.full((height, width, 3), 255, dtype=np.uint8)
        cv2.line(rgb, (79, 38), (79, 60), (0, 0, 0), 1)
        cv2.line(rgb, (89, 38), (89, 60), (0, 0, 0), 1)
        detections = [
            _det("R1", "resistor", 40, 35, 78, 80, width, height),
            _det("R2", "resistor", 90, 35, 128, 80, width, height),
        ]
        pin_result = _pin_result_from(
            {
                "R1": {"pins": {"a": (60, 45), "b": (79, 60)}},
                "R2": {"pins": {"a": (89, 60), "b": (108, 45)}},
            }
        )
        trace = {"segments": [], "junctions": [], "contacts": [], "warnings": []}
        result = raster_connectivity.reconstruct_connectivity(
            rgb, detections, pin_result, trace, ports_result={"open_circles": []}
        )
        self.assertFalse(
            any(item["method"] in ("pin_abutment", "pin_gap_bridge") for item in result["inferred_segments"])
        )
        roots = _resolver_roots(result["trace"]["segments"], [(79, 60), (89, 60)])
        self.assertFalse(set(roots[0]) & set(roots[1]))

    def test_ambiguous_tie_between_close_candidates_is_not_guessed(self):
        width, height = 230, 180
        rgb = np.full((height, width, 3), 255, dtype=np.uint8)
        cv2.line(rgb, (60, 80), (86, 80), (0, 0, 0), 2)
        cv2.line(rgb, (60, 80), (84, 86), (0, 0, 0), 2)
        detections = [
            _det("Q1", "bjt", 10, 35, 58, 125, width, height),
            _det("R1", "resistor", 98, 35, 188, 125, width, height),
            _det("R2", "resistor", 98, 50, 188, 140, width, height),
        ]
        pin_result = _pin_result_from(
            {
                "Q1": {
                    "pins": {
                        "base": (60, 80),
                        "collector": (45, 50),
                        "emitter": (45, 110),
                    }
                },
                "R1": {"pins": {"a": (86, 80), "b": (120, 40)}},
                "R2": {"pins": {"a": (84, 86), "b": (120, 100)}},
            }
        )
        trace = {"segments": [], "junctions": [], "contacts": [], "warnings": []}
        result = raster_connectivity.reconstruct_connectivity(
            rgb, detections, pin_result, trace, ports_result={"open_circles": []}
        )
        self.assertTrue(
            any(item.get("kind") == "ambiguous_contact" for item in result["ambiguities"])
        )
        self.assertFalse(
            any(
                item["method"] in ("pin_gap_bridge", "pin_abutment")
                for item in result["inferred_segments"]
            )
        )

    def test_pin_to_port_bridge_and_low_confidence_pin_resolution(self):
        width, height = 180, 220
        rgb = np.full((height, width, 3), 255, dtype=np.uint8)
        cv2.line(rgb, (150, 80), (110, 80), (0, 0, 0), 2)
        cv2.circle(rgb, (105, 80), 5, (0, 0, 0), 2)
        detections = [_det("Q1", "bjt", 138, 40, 176, 120, width, height)]
        pin_result = _pin_result_from(
            {
                "Q1": {
                    "pins": {
                        "base": ((110, 80), 0.57),
                        "collector": ((155, 55), 0.73),
                        "emitter": ((155, 105), 0.73),
                    }
                }
            }
        )
        ports_result = {
            "open_circles": [
                {"id": "P1", "center": [105.0, 80.0], "radius": 6.0, "confidence": 0.82}
            ]
        }
        trace = {"segments": [], "junctions": [], "contacts": [], "warnings": []}
        result = raster_connectivity.reconstruct_connectivity(
            rgb, detections, pin_result, trace, ports_result=ports_result
        )
        port_links = [
            item for item in result["inferred_segments"] if item["method"] == "pin_to_port"
        ]
        self.assertTrue(any("Q1.base" in item["pins"] for item in port_links))
        low = next(
            item
            for item in result["ambiguities"]
            if item.get("kind") == "low_confidence_pin" and item.get("symbol") == "Q1"
        )
        self.assertTrue(low["resolved"])
        self.assertEqual(low["pins"], ["base"])
        self.assertEqual(low["unresolved_pins"], [])

    def test_open_circle_terminal_bridges_to_cleaned_wire_endpoint(self):
        width, height = 180, 140
        rgb = np.full((height, width, 3), 255, dtype=np.uint8)
        cv2.line(rgb, (30, 70), (126, 70), (0, 0, 0), 2)
        cv2.circle(rgb, (132, 70), 5, (0, 0, 0), 2)
        detections = []
        pin_result = {"symbols": {}, "warnings": []}
        trace = {
            "segments": [[[30.0, 70.0], [126.0, 70.0]]],
            "junctions": [],
            "contacts": [],
            "warnings": [],
        }
        ports_result = {
            "open_circles": [
                {"id": "P1", "center": [132.0, 70.0], "radius": 6.0, "confidence": 0.82}
            ]
        }
        result = raster_connectivity.reconstruct_connectivity(
            rgb, detections, pin_result, trace, ports_result=ports_result
        )
        bridges = [
            item
            for item in result["inferred_segments"]
            if item["method"] == "port_terminal_bridge"
        ]
        self.assertEqual(len(bridges), 1)
        self.assertEqual(bridges[0]["evidence"]["port_id"], "P1")
        roots = _resolver_roots(result["trace"]["segments"], [(132, 70), (126, 70)])
        self.assertTrue(roots[0] and roots[0] == roots[1])

    def test_uncertain_symbol_is_not_guessed_into_graph_geometry(self):
        width, height = 180, 180
        rgb = np.full((height, width, 3), 255, dtype=np.uint8)
        cv2.line(rgb, (50, 60), (120, 60), (0, 0, 0), 2)
        detections = [_det("Q1", "bjt", 30, 30, 110, 100, width, height)]
        pin_result = _pin_result_from(
            {
                "Q1": {
                    "status": "uncertain",
                    "confidence": 0.4,
                    "pins": {},
                    "warnings": ["ambiguous arrowhead"],
                }
            }
        )
        trace = {"segments": [], "junctions": [], "contacts": [], "warnings": []}
        result = raster_connectivity.reconstruct_connectivity(
            rgb, detections, pin_result, trace, ports_result={"open_circles": []}
        )
        self.assertEqual(result["diagnostics"]["pins"], 0)
        self.assertTrue(any(item.get("kind") == "ambiguous_pin" for item in result["ambiguities"]))


def _component(ident, kind, pin_nets, points=None):
    pins = []
    for index, (name, net) in enumerate(pin_nets):
        point = points[index] if points else [float(index + 1), 1.0]
        pins.append(
            {
                "name": name,
                "net": net,
                "point": point,
                "confidence": 0.8,
                "evidence": [{"kind": "test"}],
            }
        )
    return {
        "id": ident,
        "kind": kind,
        "pins": pins,
        "value": "?",
        "evidence": [{"kind": "test"}],
        "bbox": [0, 0, 10, 10],
    }


def _graph(components, *, ports=None, supplies=None, unknowns=None):
    return {
        "schema": "scopesense.circuit_graph/1",
        "components": components,
        "ports": list(ports or []),
        "supplies": list(supplies or []),
        "unknowns": list(unknowns or []),
        "nets": [],
        "wires": [],
        "junctions": [],
        "labels": [],
        "warnings": [],
    }


class ElectricalCompletenessAuditTests(SimpleTestCase):
    def test_floating_pin_vs_intentional_port_and_open_transistor(self):
        graph = _graph(
            [
                _component("R1", "R", [("a", "n1"), ("b", "n2")]),
                _component("Q1", "Q", [("c", "n1"), ("b", "n2"), ("e", "n3")]),
            ]
        )
        audit = raster_connectivity.audit_electrical_completeness(graph, schema_issues=[])
        self.assertTrue(audit["schema_valid"])
        self.assertFalse(audit["electrically_complete"])
        self.assertFalse(audit["auto_grade_ready"])
        kinds = audit["counts"]
        self.assertIn("floating_pin", kinds)
        self.assertIn("open_transistor_terminal", kinds)
        # A recognized port turns its single-pin net into an intentional terminal
        # without hiding a genuine floating pin on another net.
        graph_with_port = _graph(
            [_component("R1", "R", [("a", "n1"), ("b", "n2")])],
            ports=[
                {
                    "id": "P1",
                    "kind": "port",
                    "role": "output",
                    "label": "Vo+",
                    "net": "n1",
                    "point": [1.0, 2.0],
                }
            ],
        )
        audit_port = raster_connectivity.audit_electrical_completeness(
            graph_with_port, schema_issues=[]
        )
        self.assertIn("intentional_port", audit_port["counts"])
        floating = [
            finding
            for finding in audit_port["findings"]
            if finding["kind"] == "floating_pin"
        ]
        self.assertEqual([finding.get("net") for finding in floating], ["n2"])

    def test_missing_supply_and_ground_loss(self):
        graph = _graph(
            [
                _component("Q1", "Q", [("c", "n1"), ("b", "n2"), ("e", "n0")]),
                _component("R1", "R", [("a", "n1"), ("b", "n2")]),
                _component("R2", "R", [("a", "n0"), ("b", "n2")]),
            ]
        )
        audit = raster_connectivity.audit_electrical_completeness(
            graph,
            schema_issues=[],
            ground_expected=1,
            ground_anchor_names=["n0"],
        )
        self.assertIn("missing_supply", audit["counts"])
        self.assertIn("ground_loss", audit["counts"])
        self.assertTrue(audit["blockers"])
        graph_with_supply = _graph(
            [
                _component("Q1", "Q", [("c", "n1"), ("b", "n2"), ("e", "n0")]),
                _component("R1", "R", [("a", "n1"), ("b", "n2")]),
                _component("R2", "R", [("a", "n0"), ("b", "n2")]),
            ],
            supplies=[
                {
                    "id": "S1",
                    "label": "12V",
                    "polarity": "positive",
                    "net": "n1",
                    "point": [1.0, 1.0],
                }
            ],
        )
        audit_ok = raster_connectivity.audit_electrical_completeness(
            graph_with_supply,
            schema_issues=[],
            ground_expected=1,
            ground_anchor_names=["0"],
        )
        self.assertNotIn("missing_supply", audit_ok["counts"])
        self.assertNotIn("ground_loss", audit_ok["counts"])
        self.assertTrue(audit_ok["electrically_complete"])

    def test_suspected_short_diode_tie_and_missing_value_auto_grade(self):
        short_graph = _graph(
            [_component("R1", "R", [("a", "n1"), ("b", "n1")])],
            unknowns=[{"kind": "missing_value", "message": "R1 value unknown"}],
        )
        audit = raster_connectivity.audit_electrical_completeness(short_graph, schema_issues=[])
        blockers = [f for f in audit["findings"] if f["kind"] == "suspected_short"]
        self.assertTrue(any(f["severity"] == "blocker" for f in blockers))
        diode_tie = _graph(
            [
                _component("Q1", "Q", [("c", "n1"), ("b", "n1"), ("e", "n0")]),
                _component("R1", "R", [("a", "n1"), ("b", "n0")]),
            ],
            supplies=[
                {"id": "S1", "label": "12V", "polarity": "positive", "net": "n1"}
            ],
            unknowns=[{"kind": "missing_value", "message": "Q1 value unknown"}],
        )
        tie_audit = raster_connectivity.audit_electrical_completeness(diode_tie, schema_issues=[])
        tie_findings = [f for f in tie_audit["findings"] if f["kind"] == "suspected_short"]
        self.assertTrue(tie_findings)
        self.assertTrue(all(f["severity"] != "blocker" for f in tie_findings))
        self.assertTrue(tie_audit["electrically_complete"])
        # Missing values keep automatic grading off even when wiring is complete.
        self.assertFalse(tie_audit["auto_grade_ready"])

    def test_ambiguous_contact_unconnected_island_and_schema_separation(self):
        graph = _graph(
            [
                _component("R1", "R", [("a", "n1"), ("b", "n2")]),
                _component("R2", "R", [("a", "n1"), ("b", "n2")]),
                _component("R3", "R", [("a", "n3"), ("b", "n4")]),
                _component("R4", "R", [("a", "n3"), ("b", "n4")]),
            ]
        )
        connectivity = {
            "ambiguities": [
                {
                    "kind": "ambiguous_contact",
                    "reason": "two wires overlap without junction dot",
                    "points": [[1.0, 2.0]],
                }
            ]
        }
        audit = raster_connectivity.audit_electrical_completeness(
            graph,
            schema_issues=["R1: synthetic schema issue"],
            connectivity=connectivity,
        )
        self.assertFalse(audit["schema_valid"])
        self.assertIn("unconnected_island", audit["counts"])
        self.assertIn("ambiguous_contact", audit["counts"])
        self.assertFalse(audit["auto_grade_ready"])
        self.assertIn("R1: synthetic schema issue", audit["schema_issues"])

    def test_resolved_low_confidence_pin_is_warning_not_blocker(self):
        graph = _graph([_component("R1", "R", [("a", "n1"), ("b", "n1")])])
        # Deliberately isolate a single component pin example without shorts:
        graph = _graph(
            [
                _component("R1", "R", [("a", "n1"), ("b", "n2")]),
                _component("R2", "R", [("a", "n1"), ("b", "n2")]),
            ]
        )
        audit = raster_connectivity.audit_electrical_completeness(
            graph,
            schema_issues=[],
            connectivity={
                "ambiguities": [
                    {
                        "kind": "low_confidence_pin",
                        "symbol": "R1",
                        "pins": ["a"],
                        "resolved": True,
                        "unresolved_pins": [],
                        "reason": "resolved by wire geometry",
                    }
                ]
            },
        )
        self.assertTrue(audit["electrically_complete"])
        findings = [f for f in audit["findings"] if f["kind"] == "ambiguous_contact"]
        self.assertTrue(findings)
        self.assertEqual(findings[0]["severity"], "warning")


class ConfidenceCalibrationTests(SimpleTestCase):
    def test_calibration_metrics_brier_ece_bins_and_confusion(self):
        records = [
            {"confidence": 0.92, "correct": True, "accepted": True},
            {"confidence": 0.92, "correct": False, "accepted": True},
            {"confidence": 0.52, "correct": False, "accepted": False},
            {"confidence": 0.52, "correct": True, "accepted": False},
        ]
        polarity = [
            {"actual": "npn", "predicted": "npn"},
            {"actual": "pnp", "predicted": "npn"},
            {"actual": "npn", "predicted": None},
        ]
        report = raster_confidence.calibration_report(records, polarity, bins=10)
        self.assertEqual(report["n"], 4)
        self.assertAlmostEqual(report["accuracy"], 0.5)
        self.assertAlmostEqual(report["mean_confidence"], 0.72, places=3)
        expected_brier = ((0.92 - 1) ** 2 + 0.92 ** 2 + 0.52 ** 2 + (0.52 - 1) ** 2) / 4
        self.assertAlmostEqual(report["brier_score"], expected_brier, places=4)
        # Bin [0.9,1.0): conf 0.92, acc 0.5 gap .42; bin [0.5,0.6): conf .52 acc .5 gap .02
        expected_ece = 0.5 * 0.42 + 0.5 * 0.02
        self.assertAlmostEqual(report["expected_calibration_error"], expected_ece, places=4)
        self.assertEqual(report["accepted"]["n"], 2)
        self.assertEqual(report["accepted"]["wrong_accepted"], 1)
        self.assertAlmostEqual(report["accepted"]["coverage"], 0.5)
        self.assertEqual(report["raw_high_confidence_wrong"], 1)
        self.assertEqual(report["polarity_wrong"], 1)
        self.assertEqual(report["polarity_missing"], 1)
        self.assertEqual(report["polarity_confusion"]["npn"]["npn"], 1)
        self.assertEqual(report["polarity_confusion"]["pnp"]["npn"], 1)
        nonempty = [item for item in report["reliability_bins"] if item["count"]]
        self.assertEqual(len(nonempty), 2)
        self.assertEqual(report["confidence_distribution"][9]["count"], 2)
        coverage = {item["threshold"]: item for item in report["coverage_accuracy"]}
        self.assertEqual(coverage[0.9]["accepted"], 2)
        self.assertEqual(coverage[0.9]["wrong_accepted"], 1)

    def test_raw_confidence_and_policy_are_separate_fields(self):
        entry = {
            "status": "ok",
            "confidence": 0.95,
            "pins": {
                "a": {"point": [1.0, 2.0], "confidence": 0.95},
                "b": {"point": [3.0, 4.0], "confidence": 0.4},
            },
        }
        good = raster_confidence.policy_decision(entry, "a")
        bad = raster_confidence.policy_decision(entry, "b")
        uncertain = raster_confidence.policy_decision(
            {**entry, "status": "uncertain"}, "a"
        )
        self.assertTrue(good["accepted"])
        self.assertEqual(good["raw_confidence"], 0.95)
        self.assertFalse(bad["accepted"])
        self.assertEqual(bad["raw_confidence"], 0.4)
        self.assertFalse(uncertain["accepted"])
        result = {
            "symbols": {"R1": dict(entry, pins=dict(entry["pins"]))},
            "warnings": [],
        }
        raster_confidence.annotate_pin_result(result)
        annotated = result["symbols"]["R1"]
        self.assertTrue(annotated["policy_accepted"])
        self.assertEqual(annotated["pins"]["a"]["confidence"], 0.95)
        self.assertEqual(annotated["pins"]["a"]["raw_confidence"], 0.95)
        self.assertTrue(annotated["pins"]["a"]["policy_accepted"])
        self.assertEqual(annotated["pins"]["b"]["confidence"], 0.4)
        self.assertFalse(annotated["pins"]["b"]["policy_accepted"])
        self.assertIn("min_pin_confidence", result["auto_use_policy"])
        json.dumps(result, allow_nan=False)

    def test_original_138_dataset_is_preserved(self):
        samples = build_dataset()
        self.assertEqual(len(samples), 138)
        self.assertEqual(samples[0]["reference"]["class"], "bjt")


class Phase3LargeDatasetTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.samples = build_phase3_dataset(340, 160)

    def test_500_deterministic_independent_samples_and_coverage_contract(self):
        samples = self.samples
        self.assertEqual(len(samples), 500)
        singles = [sample for sample in samples if sample["kind"] == "single"]
        circuits = [sample for sample in samples if sample["kind"] == "circuit"]
        self.assertEqual(len(singles), 340)
        self.assertEqual(len(circuits), 160)
        wired_singles = sum(1 for sample in singles if sample["reference"]["wires"])
        self.assertGreaterEqual(wired_singles / len(singles), 0.55)
        self.assertTrue(all(len(sample["reference"]["components"]) >= 2 for sample in circuits))
        styles = {
            edge["style"]
            for sample in circuits
            for edge in sample["reference"]["edges"]
        }
        self.assertTrue({"abut", "short_lead", "wire"}.issubset(styles))
        angles = {round(sample["reference"].get("angle", 0.0), 1) for sample in singles}
        self.assertGreater(len(angles), 80)
        mirrors = {sample["reference"].get("mirror") for sample in singles}
        self.assertTrue({"x", "y"}.issubset(mirrors))
        sizes = [sample["reference"]["symbol_size"] for sample in singles]
        self.assertGreater(max(sizes) / min(sizes), 1.8)
        # Reference labels come from renderer transforms, never from recognition.
        first = singles[0]
        ref = first["reference"]
        self.assertTrue(ref["pins"])
        for point in ref["pins"].values():
            self.assertEqual(len(point), 2)
            self.assertTrue(all(isinstance(value, float) for value in point))
        # Determinism: a fresh build reproduces the same references/images.
        rebuilt = build_phase3_dataset(340, 160)
        self.assertEqual(len(rebuilt), 500)
        for index in (0, 137, 340, 499):
            self.assertEqual(rebuilt[index]["detections"], samples[index]["detections"])
            self.assertEqual(rebuilt[index]["reference"], samples[index]["reference"])
            self.assertTrue(np.array_equal(rebuilt[index]["rgb"], samples[index]["rgb"]))

    def test_small_slice_end_to_end_pin_and_oracle_connectivity(self):
        # Exercises a deterministic prefix without making the unit test expensive.
        singles = self.samples[:12]
        circuits = [sample for sample in self.samples if sample["kind"] == "circuit"][:6]
        recognized = 0
        total = 0
        for sample in singles:
            det = sample["detections"][0]
            entry = raster_pins.recognize_pins(sample["rgb"], [det])["symbols"][det["id"]]
            total += len(sample["reference"]["pins"])
            recognized += len(entry.get("pins") or {})
        self.assertGreater(recognized, total // 2)
        reconstructed_edges = 0
        total_edges = 0
        for sample in circuits:
            rgb = sample["rgb"]
            detections = sample["detections"]
            height, width = rgb.shape[:2]
            oracle = {
                "symbols": {
                    component["id"]: {
                        "status": "ok",
                        "confidence": 0.95,
                        "pins": {
                            name: {"point": point, "confidence": 0.95}
                            for name, point in component["pins"].items()
                        },
                    }
                    for component in sample["reference"]["components"]
                },
                "warnings": [],
            }
            raw_trace = raster_wires.trace_wires(rgb, detections)
            trace = raster_import.sanitize_trace(raw_trace, width, height, detections)
            connectivity = raster_connectivity.reconstruct_connectivity(
                rgb,
                detections,
                oracle,
                trace,
                ports_result={"open_circles": []},
            )
            ref = sample["reference"]
            truth_group = {}
            for group_index, group in enumerate(ref["nets"]):
                for component_id, pin_name in group:
                    truth_group[(component_id, pin_name)] = group_index
            points = {
                (component["id"], name): point
                for component in ref["components"]
                for name, point in component["pins"].items()
            }
            resolver = NetResolver(
                connectivity["trace"]["segments"],
                [tuple(j["point"]) for j in connectivity["trace"]["junctions"] if j.get("verified")],
                tol=0.45,
            )
            keys = {}
            for pin_key, point in points.items():
                roots = resolver.roots_at(point, tol=3.5)
                keys[pin_key] = min(roots) if len(roots) == 1 else ("open", pin_key)
            for edge in ref["edges"]:
                key_a = (edge["a"][0], edge["a"][1])
                key_b = (edge["b"][0], edge["b"][1])
                total_edges += 1
                if (
                    keys[key_a] == keys[key_b]
                    and not (isinstance(keys[key_a], tuple) and keys[key_a][0] == "open")
                ):
                    reconstructed_edges += 1
            # No false merges between distinct truth nets in this slice.
            for first in points:
                for second in points:
                    if first < second and truth_group[first] != truth_group[second]:
                        self.assertNotEqual(
                            keys[first], keys[second],
                            f"false merge {first} {second}",
                        )
        self.assertGreaterEqual(reconstructed_edges / max(total_edges, 1), 0.85)


class RealPdfHandVerifiedBenchmarkTests(SimpleTestCase):
    def _pdf_path(self, name):
        return NEWLAB / name

    def test_hand_verified_real_pdf_3_and_5_netlists_ports_and_audit(self):
        if not SINA_MODEL.is_file():
            self.skipTest(f"Local SINA ONNX model unavailable: {SINA_MODEL}")
        for name, reference in REAL_PDF_REFERENCES.items():
            path = self._pdf_path(name)
            if not path.is_file():
                self.skipTest(f"Local development PDF missing: {path}")
            raw = path.read_bytes()
            with patch.dict(os.environ, {detector.SINA_ENV: str(SINA_MODEL)}):
                with patch.object(
                    detector, "_legacy_detect", side_effect=AssertionError("legacy fallback")
                ), patch.object(detector, "detect", side_effect=AssertionError("legacy detect")):
                    result = local_handout(raw)
            self.assertEqual(len(result["circuits"]), 1, name)
            self.assertEqual(result.get("incomplete_figures"), [], name)
            circuit = result["circuits"][0]
            graph = circuit["graph"]
            self.assertFalse(circuit["ok"])
            self.assertEqual(validate_graph(graph), [], name)
            pin_to_net = {}
            for component in graph["components"]:
                for pin in component["pins"]:
                    pin_to_net[(component["id"], pin["name"])] = pin["net"]
            expected_groups = {
                group: {tuple(pin) for pin in pins}
                for group, pins in reference["nets"].items()
            }
            actual_groups = {}
            for pin_key, net in pin_to_net.items():
                actual_groups.setdefault(net, set()).add(pin_key)
            normalized_actual = sorted(
                tuple(sorted((pin[0], pin[1]) for pin in pins))
                for pins in actual_groups.values()
            )
            normalized_expected = sorted(
                tuple(sorted((pin[0], pin[1]) for pin in pins))
                for pins in expected_groups.values()
            )
            self.assertEqual(normalized_actual, normalized_expected, name)
            ground_pins = {
                pin_key for pin_key, net in pin_to_net.items() if net == "0"
            }
            self.assertEqual(
                ground_pins,
                {tuple(pin) for pin in reference["nets"]["0"]},
                name,
            )
            # Supply labels and repeated ground symbols resolve to proper nets.
            supplies = graph.get("supplies") or []
            self.assertTrue(supplies, name)
            for label, group_name in reference["supply_labels"].items():
                matching = [supply for supply in supplies if supply.get("label") == label]
                self.assertTrue(matching, f"{name} missing supply label {label}")
                expected_pins = expected_groups[group_name]
                expected_net = pin_to_net[next(iter(expected_pins))]
                for supply in matching:
                    self.assertEqual(supply.get("net"), expected_net, name)
                    self.assertEqual(supply.get("polarity"), "positive", name)
            ports = {port.get("label"): port for port in graph.get("ports") or [] if port.get("label")}
            self.assertEqual(set(ports), set(reference["ports"]), name)
            for label, (role, group_name) in reference["ports"].items():
                port = ports[label]
                self.assertEqual(port.get("role"), role, f"{name} {label}")
                expected_net = pin_to_net[next(iter(expected_groups[group_name]))]
                self.assertEqual(port.get("net"), expected_net, f"{name} {label}")
            audit = graph.get("electrical_audit") or {}
            self.assertTrue(audit.get("schema_valid"), name)
            self.assertTrue(audit.get("electrically_complete"), name)
            self.assertFalse(audit.get("auto_grade_ready"), name)
            self.assertEqual(audit.get("blockers"), [], name)
            self.assertFalse(graph.get("auto_grade_ready"), name)
            self.assertNotIn("open_transistor_terminal", audit.get("counts", {}), name)
            self.assertNotIn("ground_loss", audit.get("counts", {}), name)
            self.assertNotIn("unconnected_island", audit.get("counts", {}), name)
            self.assertNotIn("floating_pin", audit.get("counts", {}), name)
            if name == "5.pdf":
                self.assertIn("intentional_port", audit.get("counts", {}))
                self.assertEqual(audit["counts"].get("intentional_port", 0), 4)
            json.dumps(graph, allow_nan=False)

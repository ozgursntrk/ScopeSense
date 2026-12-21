"""Offline tests for the bounded opt-in raster path and wire tracer.

All fixtures are synthetic or local development PDFs under ignored tmp/.
Model tests use injected detections unless a local read-only ONNX checkpoint is
present, and never allow legacy detector fallback.
"""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from django.test import SimpleTestCase
from PIL import Image, ImageDraw

from . import assistant, detector, raster_import
from .circuit_graph import validate_graph
from .local_import import local_handout
from .pdf_geometry import extract as extract_geometry
from .raster_import import (
    _build_figure,
    _call_trace_wires,
    _fit_working_crop,
    _page_point_in_pixels,
    configured_model,
    crop_point_to_page,
    diagram_evidence,
    extract_raster,
    make_transform,
    prepare_detections,
    sanitize_trace,
)
from .raster_wires import trace_wires

ROOT = Path(__file__).resolve().parents[1]
NEWLAB = ROOT / "tmp" / "input" / "newlab"
SINA_MODEL = ROOT.parent.parent / "ic.onnx"


def _pdf(image):
    buffer = io.BytesIO()
    image.save(buffer, "PDF", resolution=100.0)
    return buffer.getvalue()


def _diagram_image(width=600, height=400, *, stubs=True, t_branch=False, dot=False):
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 120, 100, 200), outline="black", width=3)
    draw.rectangle((500, 120, 560, 200), outline="black", width=3)
    draw.line((100, 160, 500, 160), fill="black", width=3)
    if stubs:
        draw.line((10, 160, 40, 160), fill="black", width=3)
        draw.line((560, 160, 590, 160), fill="black", width=3)
    if t_branch:
        draw.line((300, 160, 300, 300), fill="black", width=3)
        if dot:
            draw.ellipse((294, 154, 306, 166), fill="black")
    return image


def _resistor_detections(width=600, height=400):
    return [
        {
            "class": "Resistor",
            "box": [40 / width, 120 / height, 100 / width, 200 / height],
            "score": 0.9,
        },
        {
            "class": "Resistor",
            "box": [500 / width, 120 / height, 560 / width, 200 / height],
            "score": 0.88,
        },
    ]


def _both_side_contacts(detections, width, height):
    contacts = []
    for det in detections:
        x1, y1, x2, y2 = det["box"]
        mid = (y1 + y2) / 2 * height
        contacts.extend(
            [
                {
                    "id": det["id"],
                    "point": [x1 * width, mid],
                    "side": "left",
                    "confidence": 0.92,
                },
                {
                    "id": det["id"],
                    "point": [x2 * width, mid],
                    "side": "right",
                    "confidence": 0.9,
                },
            ]
        )
    return contacts


def _fake_connect(width, height, detections):
    contacts = _both_side_contacts(detections, width, height)
    a, b = detections[0], detections[1]
    y = (a["box"][1] + a["box"][3]) / 2 * height
    return {
        "segments": [
            [[a["box"][2] * width, y], [b["box"][0] * width, y]]
        ],
        "junctions": [],
        "contacts": contacts,
        "warnings": [],
    }


class RasterCoordinateTests(SimpleTestCase):
    def test_crop_to_page_preserves_scale_and_inverts_y(self):
        transform = make_transform([100.0, 400.0, 300.0, 700.0], (612.0, 792.0), (1198, 1550))
        self.assertIsNotNone(transform)
        width, height = transform["working_size"]
        top_left = crop_point_to_page((0, 0), transform)
        bottom_right = crop_point_to_page((width, height), transform)
        # PDF origin is bottom-left: crop top-left has the larger page Y.
        self.assertAlmostEqual(top_left[0], 100.0, delta=0.6)
        self.assertAlmostEqual(top_left[1], 700.0, delta=0.6)
        self.assertAlmostEqual(bottom_right[0], 300.0, delta=0.6)
        self.assertAlmostEqual(bottom_right[1], 400.0, delta=0.6)
        self.assertGreater(top_left[1], bottom_right[1])
        middle = crop_point_to_page((width / 2, height / 2), transform)
        self.assertAlmostEqual(middle[0], 200.0, delta=0.6)
        self.assertAlmostEqual(middle[1], 550.0, delta=0.6)
        round_trip = _page_point_in_pixels(middle, transform)
        self.assertAlmostEqual(round_trip[0], width / 2, delta=0.02)
        self.assertAlmostEqual(round_trip[1], height / 2, delta=0.02)
        self.assertIn("crop_pixels", transform)
        self.assertIn("render_scale", transform)

    def test_overlarge_crop_is_bounded_and_mapping_stays_accurate(self):
        transform = make_transform([0, 0, 4000, 3000], (4000.0, 3000.0), (2000, 1500))
        resized, scale = _fit_working_crop(Image.new("RGB", (2000, 1500), "white"))
        self.assertLessEqual(max(resized.size), 1200)
        self.assertLessEqual(resized.size[0] * resized.size[1], 1_200_000)
        self.assertLess(scale[0], 1.0)
        transform["working_size"] = list(resized.size)
        transform["detector_scale"] = list(scale)
        center = crop_point_to_page((resized.size[0] / 2, resized.size[1] / 2), transform)
        self.assertAlmostEqual(center[0], 2000.0, delta=2.0)
        self.assertAlmostEqual(center[1], 1500.0, delta=2.0)

    def test_bbox_clamping_and_invalid_bbox(self):
        self.assertIsNone(make_transform([10, 10, 10, 50], (100, 100), (200, 200)))
        self.assertIsNone(make_transform([float("nan"), 0, 20, 20], (100, 100), (200, 200)))
        transform = make_transform([-20, -20, 120, 120], (100.0, 100.0), (200, 200))
        self.assertEqual(transform["crop_pixels"], [0, 0, 200, 200])


class RasterDetectorInputTests(SimpleTestCase):
    def test_diagram_evidence_accepts_lines_and_rejects_noise(self):
        rgb = np.asarray(_diagram_image(t_branch=True, dot=True), dtype=np.uint8)
        has_evidence, metrics = diagram_evidence(rgb)
        self.assertTrue(has_evidence, metrics)
        rng = np.random.default_rng(3)
        noise = (rng.random((240, 320, 3)) * 255).astype(np.uint8)
        self.assertFalse(diagram_evidence(noise)[0])
        self.assertFalse(diagram_evidence(np.full((240, 320, 3), 255, np.uint8))[0])

    def test_prepare_detections_skips_malformed_boxes_and_assigns_ids(self):
        raw = [
            {"class": "Resistor", "box": [0.1, 0.2, 0.3, 0.5], "score": 0.9},
            {"class": "Resistor", "box": [0.8, 0.8, 0.2, 0.2], "score": 0.9},
            {"class": "Capacitor", "box": [float("nan"), 0.1, 0.2, 0.3], "score": 0.8},
            {"class": "Diode", "box": [-0.2, 0.1, 0.2, 0.3], "score": 0.8},
            {"class": "Op-Amp", "box": [0.1, 0.1, 0.2], "score": 0.8},
            {"class": "UnknownThing", "box": [0.1, 0.1, 0.2, 0.2], "score": 0.8},
            {"class": "Capacitor", "box": [0.4, 0.4, 0.6, 0.7], "score": float("inf")},
            "not a dict",
        ]
        detections, warnings = prepare_detections(raw)
        self.assertEqual([d["id"] for d in detections], ["R1", "C1"])
        self.assertEqual(detections[1]["score"], 0.0)
        self.assertGreaterEqual(len(warnings), 6)

    def test_sanitize_trace_handles_malformed_output(self):
        detections = [{"id": "R1", "class": "resistor", "box": [0, 0, 1, 1], "score": 0.9}]
        clean = sanitize_trace(
            {
                "segments": [[[0, 0], [10, 10]], [[1, 1]], "bad", [[float("nan"), 0], [1, 1]]],
                "junctions": [
                    {"point": [5, 5], "kind": "dot", "verified": True},
                    {"point": [5, 5], "kind": "star", "verified": True},
                    "bad",
                ],
                "contacts": [
                    {"id": "R1", "point": [0, 5], "side": "left", "confidence": 0.9},
                    {"id": "missing", "point": [0, 5], "side": "left", "confidence": 0.9},
                    {"id": "R1", "point": [0, 5], "side": "diagonal", "confidence": 0.9},
                ],
                "warnings": ["trace note"],
            },
            100,
            80,
            detections,
        )
        self.assertEqual(len(clean["segments"]), 1)
        self.assertEqual(len(clean["junctions"]), 1)
        self.assertEqual(len(clean["contacts"]), 1)
        self.assertIn("trace note", clean["warnings"])
        self.assertGreaterEqual(len(clean["warnings"]), 4)


class RasterWireTracerTests(SimpleTestCase):
    def test_tee_with_dot_and_contacts(self):
        rgb = np.asarray(_diagram_image(t_branch=True, dot=True), dtype=np.uint8)
        dets = [
            {**det, "id": ident, "class": detector._sina_class(det["class"])}
            for ident, det in zip(
                ("R1", "R2"), _resistor_detections()
            )
        ]
        result = trace_wires(rgb, dets)
        self.assertTrue(result["segments"])
        self.assertTrue(any(j["kind"] == "dot" and j["verified"] for j in result["junctions"]))
        junction = result["junctions"][0]
        self.assertAlmostEqual(junction["point"][0], 300.0, delta=3.0)
        self.assertAlmostEqual(junction["point"][1], 160.0, delta=3.0)
        contacts = {(c["id"], c["side"]) for c in result["contacts"]}
        self.assertIn(("R1", "right"), contacts)
        self.assertIn(("R2", "left"), contacts)
        for contact in result["contacts"]:
            self.assertGreaterEqual(contact["confidence"], 0.5)
            self.assertLessEqual(contact["confidence"], 1.0)
        json.dumps(result, allow_nan=False)
        self.assertEqual(result, trace_wires(rgb, dets))

    def test_tee_without_dot_is_verified_tee(self):
        rgb = np.asarray(_diagram_image(t_branch=True, dot=False), dtype=np.uint8)
        dets = [
            {**det, "id": ident, "class": "resistor"}
            for ident, det in zip(("R1", "R2"), _resistor_detections())
        ]
        result = trace_wires(rgb, dets)
        self.assertEqual(len(result["junctions"]), 1)
        self.assertEqual(result["junctions"][0]["kind"], "tee")
        self.assertTrue(result["junctions"][0]["verified"])

    def test_bare_crossing_has_no_junction(self):
        rgb = np.full((300, 400, 3), 255, dtype=np.uint8)
        rgb[150, 20:380] = 0
        rgb[20:280, 200] = 0
        result = trace_wires(
            rgb,
            [{"id": "R1", "class": "resistor", "box": [0.02, 0.42, 0.12, 0.58], "score": 0.9}],
        )
        self.assertEqual(result["junctions"], [])
        self.assertGreaterEqual(len(result["segments"]), 2)
        json.dumps(result)

    def test_blank_image_malformed_detections_and_no_contacts(self):
        blank = np.full((120, 160, 3), 255, dtype=np.uint8)
        result = trace_wires(blank, [])
        self.assertEqual(result["segments"], [])
        self.assertEqual(result["contacts"], [])
        self.assertTrue(result["warnings"])
        rgb = np.asarray(_diagram_image(), dtype=np.uint8)
        malformed = trace_wires(
            rgb,
            [
                {"id": "R1", "class": "resistor", "box": [0.9, 0.9, 0.1, 0.1], "score": 0.9},
                {"id": "R2", "class": "resistor", "box": [float("nan"), 0, 1, 1], "score": 0.9},
                {"id": "", "class": "resistor", "box": [0.1, 0.1, 0.2, 0.2], "score": 0.9},
            ],
        )
        self.assertEqual(malformed["contacts"], [])
        self.assertGreaterEqual(len(malformed["warnings"]), 3)
        with self.assertRaises(ValueError):
            trace_wires(np.zeros((10, 10), dtype=np.uint8), [])
        with self.assertRaises(ValueError):
            trace_wires(np.zeros((10, 10, 3), dtype=np.float32), [])

    def test_verified_contacts_snap_wire_end_to_box_side(self):
        rgb = np.asarray(_diagram_image(), dtype=np.uint8)
        dets = [
            {**det, "id": ident, "class": "resistor"}
            for ident, det in zip(("R1", "R2"), _resistor_detections())
        ]
        result = trace_wires(rgb, dets)
        by_key = {(c["id"], c["side"]): c["point"] for c in result["contacts"]}
        endpoints = {tuple(seg[0]) for seg in result["segments"]} | {
            tuple(seg[1]) for seg in result["segments"]
        }
        self.assertIn(tuple(by_key[("R1", "right")]), endpoints)
        self.assertIn(tuple(by_key[("R2", "left")]), endpoints)


class RasterGraphAndPipelineTests(SimpleTestCase):
    def test_missing_model_configuration_and_disabled_path(self):
        with patch.dict(os.environ, {detector.SINA_ENV: ""}):
            self.assertEqual(configured_model(), (None, []))
        with patch.dict(os.environ, {detector.SINA_ENV: "model.pt"}):
            path, warnings = configured_model()
            self.assertIsNone(path)
            self.assertIn("ONNX", warnings[0])
        with tempfile.TemporaryDirectory() as folder:
            missing = str(Path(folder) / "missing.onnx")
            with patch.dict(os.environ, {detector.SINA_ENV: missing}):
                path, warnings = configured_model()
                self.assertIsNone(path)
                self.assertIn("not found", warnings[0])
        raw = _pdf(_diagram_image())
        with patch.dict(os.environ, {detector.SINA_ENV: ""}):
            with patch.object(detector, "_sina_detect") as detect, patch.object(
                detector, "_legacy_detect"
            ) as legacy:
                with self.assertRaisesRegex(ValueError, "Only raster or scanned"):
                    local_handout(raw)
                detect.assert_not_called()
                legacy.assert_not_called()

    def test_configured_broken_model_uses_no_legacy_fallback(self):
        raw = _pdf(_diagram_image())
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / "broken.onnx"
            broken.write_bytes(b"not an onnx model")
            with patch.dict(os.environ, {detector.SINA_ENV: str(broken)}):
                with patch.object(
                    detector, "_legacy_detect", side_effect=AssertionError("legacy fallback")
                ), patch.object(detector, "detect", side_effect=AssertionError("legacy detect")):
                    result = local_handout(raw)
        self.assertEqual(result["circuits"], [])
        self.assertEqual(len(result["incomplete_figures"]), 1)
        record = result["incomplete_figures"][0]
        self.assertEqual(record["status"], "model_failed")
        self.assertTrue(record["staff_only"])
        self.assertFalse(record["auto_grade"])
        self.assertTrue(any("no legacy fallback" in w for w in record["warnings"]))
        for key in ("config", "source", "readings", "questions", "netlist"):
            self.assertNotIn(key, record)

    def test_fake_contacts_build_draft_with_page_points_and_unknowns(self):
        raw = _pdf(_diagram_image())
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "fake.onnx"
            model.write_bytes(b"placeholder")
            rendered_calls = []

            def fake_trace(rgb, detections):
                rendered_calls.append(rgb.shape)
                h, w = rgb.shape[:2]
                return _fake_connect(w, h, detections)

            with patch.dict(os.environ, {detector.SINA_ENV: str(model)}):
                with patch.object(
                    detector, "_sina_detect", return_value=_resistor_detections()
                ), patch.object(raster_import, "trace_wires", fake_trace), patch.object(
                    detector, "detect", side_effect=AssertionError("legacy detector")
                ):
                    result = local_handout(raw)
        self.assertEqual(len(result["circuits"]), 1)
        self.assertIn("incomplete_figures", result)
        self.assertEqual(result["incomplete_figures"], [])
        circuit = result["circuits"][0]
        self.assertFalse(circuit["ok"])
        self.assertTrue(rendered_calls)
        graph = circuit["graph"]
        self.assertIn("raster", graph["source"])
        self.assertIn("crop_pixels", graph["source"])
        self.assertIn("render_scale", graph["source"])
        self.assertTrue(graph["source"]["raster"]["working_size"])
        components = {component["id"]: component for component in graph["components"]}
        self.assertEqual(set(components), {"R1", "R2"})
        for component in components.values():
            self.assertEqual(component["kind"], "R")
            self.assertEqual(component["value"], "?")
            self.assertEqual([pin["name"] for pin in component["pins"]], ["a", "b"])
            self.assertEqual([pin["net"] for pin in component["pins"]][0][0], "r")
            self.assertIsNotNone(component["bbox"])
        # The connecting wire gives R1.b and R2.a a shared net, not a source.
        self.assertEqual(components["R1"]["pins"][1]["net"], components["R2"]["pins"][0]["net"])
        self.assertFalse(any(c["kind"] == "V" for c in graph["components"]))
        unknown_kinds = {item["kind"] for item in graph["unknowns"]}
        self.assertIn("missing_value", unknown_kinds)
        self.assertIn("uncertain_orientation", unknown_kinds)
        self.assertEqual(circuit["config"]["source"], "?")
        self.assertEqual(circuit["config"]["frequency"], "?")
        self.assertEqual(circuit["config"]["amplitude"], "?")
        self.assertIn(circuit["config"]["output"], ("?", "n0"))
        self.assertIn("R1", circuit["missing"])
        self.assertIn("R2", circuit["missing"])
        self.assertIn("views", circuit)

    def test_real_trace_wires_end_to_end_synthetic_pdf(self):
        raw = _pdf(_diagram_image(stubs=True))
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "fake.onnx"
            model.write_bytes(b"placeholder")
            with patch.dict(os.environ, {detector.SINA_ENV: str(model)}):
                with patch.object(
                    detector, "_sina_detect", return_value=_resistor_detections()
                ), patch.object(
                    detector, "detect", side_effect=AssertionError("legacy detector")
                ):
                    result = local_handout(raw)
        self.assertEqual(len(result["circuits"]), 1)
        circuit = result["circuits"][0]
        self.assertEqual(len(circuit["graph"]["wires"]), 3)
        components = {c["id"]: c for c in circuit["graph"]["components"]}
        self.assertEqual(
            components["R1"]["pins"][1]["net"], components["R2"]["pins"][0]["net"]
        )
        # Three separate nets: left stub, middle wire, right stub.
        self.assertNotEqual(
            components["R1"]["pins"][0]["net"], components["R1"]["pins"][1]["net"]
        )

    def test_active_symbol_returns_staff_only_metadata_without_source_or_grading(self):
        raw = _pdf(_diagram_image())
        detections = [
            {"class": "Transistor_BJT", "box": [0.4, 0.25, 0.6, 0.65], "score": 0.85}
        ]
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "fake.onnx"
            model.write_bytes(b"placeholder")
            with patch.dict(os.environ, {detector.SINA_ENV: str(model)}):
                with patch.object(
                    detector, "_sina_detect", return_value=detections
                ), patch.object(
                    raster_import,
                    "trace_wires",
                    lambda rgb, deps: {
                        "segments": [],
                        "junctions": [],
                        "contacts": [
                            {
                                "id": deps[0]["id"],
                                "point": [0.4 * rgb.shape[1], 0.45 * rgb.shape[0]],
                                "side": "left",
                                "confidence": 0.9,
                            }
                        ],
                        "warnings": [],
                    },
                ):
                    result = local_handout(raw)
        self.assertEqual(result["circuits"], [])
        self.assertEqual(len(result["incomplete_figures"]), 1)
        record = result["incomplete_figures"][0]
        self.assertEqual(record["status"], "incomplete")
        self.assertTrue(record["staff_only"])
        self.assertFalse(record["auto_grade"])
        self.assertFalse(record["draft_emitted"])
        self.assertEqual(record["symbols"][0]["class"], "bjt")
        for key in ("config", "source", "readings", "questions", "netlist"):
            self.assertNotIn(key, record)
        unknowns = {item["kind"] for item in record["graph"]["unknowns"]}
        self.assertIn("unsupported_active_symbol", unknowns)
        self.assertIn("uncertain_orientation", unknowns)
        self.assertTrue(any("polarity" in w for w in record["warnings"]))

    def test_no_detections_and_false_positive_image_return_safe_shape(self):
        raw = _pdf(_diagram_image())
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "fake.onnx"
            model.write_bytes(b"placeholder")
            with patch.dict(os.environ, {detector.SINA_ENV: str(model)}):
                with patch.object(detector, "_sina_detect", return_value=[]):
                    no_detections = local_handout(raw)
        for key in ("method", "circuits", "steps", "pages", "source", "warnings"):
            self.assertIn(key, no_detections)
        self.assertEqual(no_detections["circuits"], [])
        record = no_detections["incomplete_figures"][0]
        self.assertEqual(record["status"], "no_detections")
        self.assertTrue(record["staff_only"])
        self.assertFalse(record["auto_grade"])

        # A non-diagram image must never reach the detector (false-positive guard).
        photo = Image.new("RGB", (320, 240), "white")
        pixels = np.asarray(photo).copy()
        rng = np.random.default_rng(7)
        pixels[:] = (rng.random((240, 320, 3)) * 255).astype(np.uint8)
        raw_photo = _pdf(Image.fromarray(pixels))
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "fake.onnx"
            model.write_bytes(b"placeholder")
            with patch.dict(os.environ, {detector.SINA_ENV: str(model)}):
                with patch.object(
                    detector, "_sina_detect", side_effect=AssertionError("false positive processed")
                ):
                    result = local_handout(raw_photo)
        self.assertEqual(result["circuits"], [])
        self.assertEqual(result["incomplete_figures"][0]["status"], "no_diagram_evidence")

    def test_malformed_detector_boxes_and_unverified_junction_are_incomplete(self):
        raw = _pdf(_diagram_image())
        bad_detections = [
            {"class": "Resistor", "box": [0.9, 0.9, 0.1, 0.1], "score": 0.9},
            {"class": "Resistor", "box": "bad", "score": 0.9},
        ]
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "fake.onnx"
            model.write_bytes(b"placeholder")
            with patch.dict(os.environ, {detector.SINA_ENV: str(model)}):
                with patch.object(detector, "_sina_detect", return_value=bad_detections):
                    malformed = local_handout(raw)
        self.assertEqual(malformed["circuits"], [])
        record = malformed["incomplete_figures"][0]
        self.assertEqual(record["status"], "no_detections")
        self.assertTrue(any("malformed box" in w or "reversed" in w for w in record["warnings"]))

        # Unverified junction blocks a normal draft even with complete passive contacts.
        transform = make_transform([0, 0, 100, 100], (100.0, 100.0), (200, 200))
        dets, _ = prepare_detections(_resistor_detections())
        # Use boxes within this transform's working crop.
        dets = [
            {"id": "R1", "class": "resistor", "box": [0.1, 0.2, 0.3, 0.6], "score": 0.9},
            {"id": "R2", "class": "resistor", "box": [0.7, 0.2, 0.9, 0.6], "score": 0.9},
        ]
        w, h = transform["working_size"]
        contacts = _both_side_contacts(dets, w, h)
        draft, incomplete, diag = _build_figure(
            1,
            1,
            dets,
            {
                "segments": [[[0.3 * w, 0.4 * h], [0.7 * w, 0.4 * h]]],
                "junctions": [
                    {"point": [0.5 * w, 0.4 * h], "kind": "tee", "verified": False}
                ],
                "contacts": contacts,
                "warnings": [],
            },
            transform,
            [],
        )
        self.assertIsNone(draft)
        self.assertIsNotNone(incomplete)
        self.assertFalse(diag["draft"])
        self.assertIn("unverified junction", diag["reason"])

    def test_missing_contact_or_low_confidence_contact_blocks_draft(self):
        transform = make_transform([0, 0, 100, 100], (100.0, 100.0), (200, 200))
        dets = [
            {"id": "R1", "class": "resistor", "box": [0.1, 0.2, 0.3, 0.6], "score": 0.9},
            {"id": "R2", "class": "resistor", "box": [0.7, 0.2, 0.9, 0.6], "score": 0.9},
        ]
        w, h = transform["working_size"]
        contacts = _both_side_contacts(dets, w, h)
        for item in contacts:
            if item["id"] == "R1" and item["side"] == "right":
                item["confidence"] = 0.2
        draft, incomplete, diag = _build_figure(
            1,
            1,
            dets,
            {
                "segments": [],
                "junctions": [],
                "contacts": contacts,
                "warnings": [],
            },
            transform,
            [],
        )
        self.assertIsNone(draft)
        self.assertGreaterEqual(len(incomplete["warnings"]), 2)
        self.assertIn("R1", diag["reason"])

    def test_optional_trace_wires_import_is_guarded(self):
        rgb = np.zeros((20, 20, 3), dtype=np.uint8)
        with patch.object(raster_import, "trace_wires", None):
            result = _call_trace_wires(rgb, [])
        self.assertEqual(result["segments"], [])
        self.assertTrue(result["warnings"])

    @unittest.skipUnless(SINA_MODEL.exists(), "The local raster model is not in the repository")
    def test_multiple_pictures_on_one_page_are_each_processed(self):
        page = Image.new("RGB", (800, 600), "white")
        draw = ImageDraw.Draw(page)
        # Two separate diagram-like regions in rendered top-left pixels.
        for x0, y0, x1, y1 in ((30, 30, 370, 270), (430, 30, 770, 270)):
            draw.rectangle((x0 + 20, y0 + 60, x0 + 90, y0 + 150), outline="black", width=3)
            draw.rectangle((x1 - 90, y0 + 60, x1 - 20, y0 + 150), outline="black", width=3)
            draw.line((x0 + 90, y0 + 105, x1 - 90, y0 + 105), fill="black", width=3)
            draw.line((x0 + 20, y0 + 20, x0 + 20, y1 - 40), fill="black", width=3)
            draw.line((x0 + 20, y0 + 20, x1 - 20, y0 + 20), fill="black", width=3)
        geometry = {
            "width": 800.0,
            "height": 600.0,
            "strokes": [],
            "labels": [],
            "images": [
                {"bbox": (20.0, 330.0, 380.0, 570.0), "area": 86400.0},
                {"bbox": (420.0, 330.0, 780.0, 570.0), "area": 86400.0},
            ],
        }
        calls = []

        def fake_detect(image, path):
            calls.append(image.size)
            return _resistor_detections()

        def fake_trace(rgb, detections):
            return _fake_connect(rgb.shape[1], rgb.shape[0], detections)

        with patch.object(raster_import, "extract_geometry", return_value=geometry), patch.object(
            assistant, "render_page", return_value=page
        ), patch.object(detector, "_sina_detect", side_effect=fake_detect), patch.object(
            raster_import, "trace_wires", fake_trace
        ):
            result = extract_raster(b"unused", 1, model=SINA_MODEL)
        self.assertTrue(result["attempted"])
        self.assertEqual(len(result["drafts"]), 2)
        self.assertEqual(len(calls), 2)
        first, second = result["drafts"]
        self.assertNotEqual(
            first["graph"]["source"]["raster"]["crop_pixels"],
            second["graph"]["source"]["raster"]["crop_pixels"],
        )
        self.assertEqual(first["figure"], "Raster figure 1")
        self.assertEqual(second["figure"], "Raster figure 2")
        self.assertEqual(len(result["diagnostics"]), 2)

    @staticmethod
    def _real_pdf(name):
        return NEWLAB / name

    def test_real_local_pdfs_3_and_5_with_injected_detections(self):
        for name in ("3.pdf", "5.pdf"):
            path = self._real_pdf(name)
            if not path.is_file():
                self.skipTest(f"Local development PDF missing: {path}")
            raw = path.read_bytes()
            geometry = extract_geometry(raw, 1)
            image = geometry["images"][0]
            rendered = assistant.render_page(raw, 1, size=1550)
            detections = [
                {"class": "Resistor", "box": [0.1, 0.25, 0.25, 0.6], "score": 0.9},
                {"class": "Resistor", "box": [0.75, 0.25, 0.9, 0.6], "score": 0.88},
            ]

            def fake_trace(rgb, deps):
                return _fake_connect(rgb.shape[1], rgb.shape[0], deps)

            with tempfile.TemporaryDirectory() as folder:
                model = Path(folder) / "fake.onnx"
                model.write_bytes(b"placeholder")
                with patch.dict(os.environ, {detector.SINA_ENV: str(model)}):
                    with patch.object(
                        detector, "_sina_detect", return_value=detections
                    ), patch.object(raster_import, "trace_wires", fake_trace):
                        result = local_handout(raw)
            self.assertEqual(len(result["circuits"]), 1, name)
            circuit = result["circuits"][0]
            bbox = image["bbox"]
            working_size = circuit["graph"]["source"]["raster"]["working_size"]
            expected = make_transform(bbox, (geometry["width"], geometry["height"]), rendered.size)
            expected["working_size"] = working_size
            expected["detector_scale"] = circuit["graph"]["source"]["raster"]["detector_scale"]
            for component in circuit["graph"]["components"]:
                self.assertEqual(component["value"], "?")
                for pin in component["pins"]:
                    px, py = pin["point"]
                    self.assertGreaterEqual(px, bbox[0] - 2)
                    self.assertLessEqual(px, bbox[2] + 2)
                    self.assertGreaterEqual(py, bbox[1] - 2)
                    self.assertLessEqual(py, bbox[3] + 2)
                    # Top-left contact pixel maps to a higher PDF Y than bottom.
                    self.assertGreater(
                        crop_point_to_page((0, 0), expected)[1],
                        crop_point_to_page((0, working_size[1]), expected)[1],
                    )

    @patch.dict(os.environ, {}, clear=False)
    def test_real_local_pdfs_3_and_5_with_real_local_model(self):
        if not SINA_MODEL.is_file():
            self.skipTest(f"Local SINA ONNX model unavailable: {SINA_MODEL}")
        for name in ("3.pdf", "5.pdf"):
            path = self._real_pdf(name)
            if not path.is_file():
                self.skipTest(f"Local development PDF missing: {path}")
            raw = path.read_bytes()
            with patch.dict(os.environ, {detector.SINA_ENV: str(SINA_MODEL)}):
                with patch.object(
                    detector, "_legacy_detect", side_effect=AssertionError("legacy fallback")
                ), patch.object(detector, "detect", side_effect=AssertionError("legacy detect")):
                    result = local_handout(raw)
            # Phase 2 recognizes active-device pins/polarity, so both raster
            # PDFs now yield a structurally valid review draft with unknown
            # values instead of staff-only incomplete metadata.
            self.assertEqual(len(result["circuits"]), 1, name)
            self.assertEqual(result.get("incomplete_figures"), [], name)
            circuit = result["circuits"][0]
            self.assertEqual(validate_graph(circuit["graph"]), [], name)
            self.assertFalse(circuit["ok"])
            self.assertTrue(circuit["graph"]["wires"])
            self.assertIn("?", circuit["config"]["source"])
            kinds = {component["kind"] for component in circuit["graph"]["components"]}
            self.assertIn("Q", kinds, name)
            self.assertTrue(
                all(component["value"] == "?" for component in circuit["graph"]["components"])
            )

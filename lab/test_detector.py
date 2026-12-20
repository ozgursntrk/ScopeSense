"""Tests for optional detector fallbacks; no model weights are required."""

import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from . import detector


class DetectorFallbackTests(SimpleTestCase):
    def test_missing_legacy_model_returns_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(detector, "MODEL", Path(folder) / "missing.pt"):
                with patch.dict(os.environ, {detector.SINA_ENV: ""}):
                    self.assertEqual(detector.detect(object()), [])

    def test_legacy_model_failure_is_silent(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "symbols.pt"
            model.write_bytes(b"not a real checkpoint")
            with patch.object(detector, "MODEL", model):
                with patch.dict(os.environ, {detector.SINA_ENV: ""}):
                    with patch.object(
                        detector, "detector", side_effect=RuntimeError("broken model")
                    ):
                        self.assertEqual(detector.detect(object()), [])

    def test_missing_sina_checkpoint_falls_back_to_legacy(self):
        sentinel = [{"class": "resistor", "box": [0.1, 0.1, 0.2, 0.2], "score": 0.9}]
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(
                os.environ, {detector.SINA_ENV: str(Path(folder) / "missing.pt")}
            ):
                with patch.object(detector, "_legacy_detect", return_value=sentinel):
                    self.assertEqual(detector.detect(object()), sentinel)

    def test_failing_sina_detector_falls_back_to_legacy(self):
        sentinel = [{"class": "capacitor", "box": [0.0, 0.0, 0.5, 0.5], "score": 0.8}]
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "ic.pt"
            model.write_bytes(b"broken")
            with patch.dict(os.environ, {detector.SINA_ENV: str(model)}):
                with patch.object(
                    detector, "_sina_detect", side_effect=RuntimeError("load failed")
                ):
                    with patch.object(detector, "_legacy_detect", return_value=sentinel):
                        self.assertEqual(detector.detect(object()), sentinel)

    def test_configured_sina_detector_is_used_first(self):
        sentinel = [{"class": "opamp", "box": [0.2, 0.2, 0.4, 0.4], "score": 0.9}]
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "ic.pt"
            model.write_bytes(b"placeholder")
            with patch.dict(os.environ, {detector.SINA_ENV: str(model)}):
                with patch.object(detector, "_sina_detect", return_value=sentinel) as mock:
                    with patch.object(detector, "_legacy_detect") as legacy:
                        self.assertEqual(detector.detect(object()), sentinel)
                        mock.assert_called_once()
                        legacy.assert_not_called()

    def test_sina_class_mapping(self):
        self.assertEqual(detector._sina_class("Resistor"), "resistor")
        self.assertEqual(detector._sina_class("Op-Amp"), "opamp")
        self.assertEqual(detector._sina_class("GND"), "ground")
        self.assertEqual(detector._sina_class("Current_src"), "current")

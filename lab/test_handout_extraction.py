"""Tests for generalized handout extraction, question classification, unknown-value grouping, and disk cache."""

import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from . import handout, import_jobs
from .experiment_cases import group
from .spice import SpiceRunner
from .tests import EX, NET


class HandoutExtractionTests(SimpleTestCase):
    def test_quantitative_cutoff_and_resistance_questions_preserved(self):
        sim = SpiceRunner().run(NET, {})
        # Printed numeric answers for cutoff/resistance/bandwidth are kept
        q_cutoff = handout.clean_question(
            {"text": "What is the -3 dB cutoff frequency?", "answer": 1591.55, "unit": "Hz"}, sim
        )
        self.assertIsNotNone(q_cutoff)
        self.assertAlmostEqual(q_cutoff["answer"], 1591.55)

        q_res = handout.clean_question(
            {"text": "Calculate the input resistance of the stage.", "answer": 10000, "unit": "Ω"},
            sim,
        )
        self.assertIsNotNone(q_res)
        self.assertEqual(q_res["answer"], 10000.0)

        # Qualitative questions still dropped to discussion
        for prose in (
            "Explain why the bandwidth decreases with Miller capacitance.",
            "Is the amplifier inverting?",
            "Is common mode gain high or low?",
            "Compare the resonant peak for two damping values.",
        ):
            self.assertIsNone(handout.clean_question({"text": prose, "metric": "gain"}, sim), prose)

    def test_group_handles_unknown_and_concrete_values_without_crashing(self):
        c1 = {"title": "Part A", "netlist": "V1 in 0 0\nR1 in out ?\nR2 out 0 1k"}
        c2 = {"title": "Part B", "netlist": "V1 in 0 0\nR1 in out ?\nR2 out 0 2k"}
        groups, indices = group([c1, c2])
        self.assertEqual(len(groups), 1)
        self.assertEqual(indices, {1: 1, 2: 1})
        self.assertEqual(len(groups[0]["variants"]), 1)
        self.assertEqual(groups[0]["variants"][0]["values"]["R2"], "2k")

    @patch.dict(os.environ, {"ENABLE_GEMINI": "1", "GEMINI_API_KEY": "test"})
    def test_disk_import_cache_survives_memory_reset_and_respects_refresh(self):
        raw = (EX / "RC-handout.pdf").read_bytes()
        base = {"circuits": [{"title": "RC", "netlist": NET, "metrics": ["vpp"], "page": 1}]}
        with tempfile.TemporaryDirectory() as td:
            with patch("lab.import_jobs.DISK_CACHE", True), patch(
                "lab.import_jobs.settings.DATA", Path(td)
            ), patch("lab.assistant.cloud", return_value=base) as mock_cloud:
                import_jobs._JOBS.clear()
                job1 = import_jobs.submit(999, raw, "gemini", refresh=False)
                self.assertFalse(job1["cached"])
                for _ in range(100):
                    st = import_jobs.status(999, job1["id"])
                    if "result" in st or "error" in st:
                        break
                    time.sleep(0.05)
                self.assertIn("result", st)
                mock_cloud.assert_called_once()

                # Simulate server restart by clearing in-memory _JOBS
                import_jobs._JOBS.clear()
                job2 = import_jobs.submit(999, raw, "gemini", refresh=False)
                self.assertTrue(job2["cached"])
                self.assertIn("result", import_jobs.status(999, job2["id"]))
                # Zero extra Gemini API calls!
                mock_cloud.assert_called_once()

                # Explicit refresh=True bypasses disk cache
                job3 = import_jobs.submit(999, raw, "gemini", refresh=True)
                self.assertFalse(job3["cached"])
                for _ in range(100):
                    st3 = import_jobs.status(999, job3["id"])
                    if "result" in st3 or "error" in st3:
                        break
                    time.sleep(0.05)
                self.assertEqual(mock_cloud.call_count, 2)
                import_jobs._JOBS.clear()

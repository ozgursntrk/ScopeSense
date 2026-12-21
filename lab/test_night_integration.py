"""Checks at the interfaces between offline extraction, review and simulation."""

import json
from unittest.mock import patch

from django.test import SimpleTestCase

from . import import_jobs, spice
from .semantic_bridge import instructor_outline


class ReviewIntegrationTests(SimpleTestCase):
    def test_instruction_review_is_bounded_and_does_not_edit_netlist(self):
        pages = ["Figure 1. RC filter.\nSet the function generator to a 1 kHz sine wave at 2 Vpp.\nMeasure the output voltage."]
        data = {"pages": pages, "circuits": [{"netlist": "R1 out 0 ?"}]}
        with patch.object(import_jobs, "_JOBS", {"check": {}}), patch.object(
            import_jobs, "local_handout", return_value=data
        ), patch.object(import_jobs, "DISK_CACHE", False):
            import_jobs.work("check", b"mock", "local", "unused")
            result = import_jobs._JOBS["check"]["result"]
        self.assertEqual(result["circuits"], [{"netlist": "R1 out 0 ?"}])
        outline = result["instruction_review"]
        self.assertEqual({row["kind"] for row in outline["rows"]}, {"Generator", "Measurement"})
        self.assertEqual(len(instructor_outline(pages, limit=1)["rows"]), 1)
        for row in outline["rows"]:
            self.assertEqual(set(row), {"page", "kind", "text", "figure"})
            self.assertIn(row["text"], pages[row["page"] - 1])

    def test_preview_exception_does_not_change_spice_policy(self):
        with self.assertRaises(ValueError):
            spice.parse("R1 in out 1k")
        self.assertEqual(len(spice.parse("R1 in out 1k", require_ground=False)), 1)

    def test_wire_outputs_are_strict_json(self):
        from tools.raster_wire_bench import evaluate_case, generate_cases, trace_wires

        for case in generate_cases(8, 471):
            result = trace_wires(case["rgb"], case["detections"])
            json.dumps([result, evaluate_case(case, result)], allow_nan=False)

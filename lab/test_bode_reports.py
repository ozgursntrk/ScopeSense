import io
import json
import math

from django.contrib.auth.models import User
from django.core.management import call_command
from pypdf import PdfReader
from rest_framework.test import APITestCase

from .models import BodeStudioSession
from .tests import NET


def _points():
    fc = 1591.5494309189535
    points = []
    for frequency in (160, 500, 1000, 1591.549, 3000, 8000, 12000):
        h = 1.0 / (1.0 + 1j * frequency / fc)
        points.append(
            {
                "frequency_hz": float(frequency),
                "gain_db": 20 * math.log10(abs(h)),
                "phase_deg": math.degrees(math.atan2(h.imag, h.real)),
                "confidence": 0.98,
                "reliable": True,
                "source": f"rc_{frequency}.csv",
                "input_channel": "Input",
                "output_channel": "Output",
                "warnings": [],
            }
        )
    points.append(
        {
            "frequency_hz": 700.0,
            "gain_db": -1.2,
            "phase_deg": -23.0,
            "confidence": 0.95,
            "reliable": True,
            "source": "Manual entry",
            "manual": True,
            "warnings": [],
        }
    )
    return points


def _state(notes="Measured RC low-pass response."):
    return {
        "points": _points(),
        "input_channel": "Input",
        "output_channel": "Output",
        "circuit_type": "auto",
        "gain_tolerance_db": 1.0,
        "phase_tolerance_deg": 10.0,
        "notes": notes,
        "channel_metadata": [
            {"name": "Input", "samples": 375, "time_unit": "ms", "voltage_unit": "mV"},
            {"name": "Output", "samples": 375, "time_unit": "ms", "voltage_unit": "V"},
        ],
        "source_files": [{"name": "rc_1000.csv", "size": 21000, "type": "text/csv"}],
        "raw_csv": "REPORT_RAW_CSV_SECRET",
    }


class BodeReportTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", stdout=io.StringIO())
        cls.teacher = User.objects.get(username="instructor")
        cls.student = User.objects.get(username="student")
        cls.other = User.objects.create_user(username="bode_report_other", password="Scope471!")

    def setUp(self):
        self.client.force_authenticate(self.teacher)
        self.lab_id = self._create_lab("Report Practice RC", "practice")
        self.client.force_authenticate(self.student)

    def _create_lab(self, title, mode="practice", policy=None):
        response = self.client.post(
            "/api/studio/save/",
            {
                "title": title,
                "summary": "RC low-pass filter.",
                "netlist": NET,
                "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
                "readings": [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                "questions": [],
                "mode": mode,
                "policy": policy if policy is not None else ({"hide_expected": True} if mode == "exam" else {}),
                "published": True,
                "confirmed": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data["id"]

    def _report(self, fmt, state=None, lab_id=None, **extra):
        payload = {"format": fmt, **extra}
        if state is not None:
            payload["state"] = state
        return self.client.post(
            f"/api/labs/{lab_id or self.lab_id}/bode-report/", payload, format="json"
        )

    def test_practice_report_exports_all_formats_with_content(self):
        notes = "Note with <script>alert('x')</script> and & symbols."
        state = _state(notes)
        json_response = self._report("json", state)
        self.assertEqual(json_response.status_code, 200)
        report = json.loads(json_response.content.decode("utf-8"))
        self.assertEqual(report["experiment_title"], "Report Practice RC")
        self.assertEqual(report["student"], "student")
        self.assertEqual(report["notes"], notes)
        self.assertEqual(len(report["measurement_table"]), 8)
        self.assertFalse(report["theory_hidden"])
        self.assertIsNotNone(report["experimental"])
        self.assertIsNotNone(report["theory_comparison"])
        self.assertIsNotNone(report["theory"])
        self.assertIn("cutoff_frequency_hz", report["engineering_metrics"])
        self.assertIn("bandwidth_hz", report["engineering_metrics"])
        self.assertIn("group_delay_s", report["engineering_metrics"])
        self.assertIn("measurement_uncertainty", report["engineering_metrics"])
        self.assertTrue(report["next_measurement_suggestions"])
        self.assertFalse(report["provenance"]["raw_csv_stored"])
        self.assertNotIn("REPORT_RAW_CSV_SECRET", json_response.content.decode("utf-8"))
        self.assertEqual(report["channel_selection"]["input_channel"], "Input")

        csv_response = self._report("csv", state)
        self.assertEqual(csv_response.status_code, 200)
        csv_text = csv_response.content.decode("utf-8")
        self.assertIn("ScopeSense Experimental Bode Report", csv_text)
        self.assertIn("Report Practice RC", csv_text)
        self.assertIn("Measurement table", csv_text)
        self.assertIn("rc_1000.csv", csv_text)
        self.assertIn("Manual entry", csv_text)
        self.assertIn("Theory comparison", csv_text)
        self.assertIn("Engineering metrics", csv_text)
        self.assertNotIn("REPORT_RAW_CSV_SECRET", csv_text)

        html_response = self._report("html", state)
        self.assertEqual(html_response.status_code, 200)
        html = html_response.content.decode("utf-8")
        self.assertIn("ScopeSense Experimental Bode Report", html)
        self.assertIn("Report Practice RC", html)
        self.assertIn("data:image/png;base64,", html)
        self.assertIn("window.print()", html)
        self.assertIn("Theory comparison", html)
        self.assertIn("Student notes", html)
        self.assertIn("&lt;script&gt;alert", html)
        self.assertNotIn("<script>alert('x')</script>", html)
        self.assertNotIn("REPORT_RAW_CSV_SECRET", html)

        pdf_response = self._report("pdf", state)
        self.assertEqual(pdf_response.status_code, 200)
        self.assertEqual(pdf_response["Content-Type"], "application/pdf")
        self.assertTrue(pdf_response.content.startswith(b"%PDF"))
        pdf_text = "\n".join(
            page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_response.content)).pages
        )
        self.assertIn("Report Practice RC", pdf_text)
        self.assertIn("ScopeSense Experimental Bode Report", pdf_text)
        self.assertIn("Theory comparison", pdf_text)

        saved = self.client.post(
            f"/api/labs/{self.lab_id}/bode-save/",
            {"state": state, "expected_revision": 0},
            format="json",
        )
        self.assertEqual(saved.status_code, 200, saved.data)
        saved_report = self._report("json")
        self.assertEqual(saved_report.status_code, 200)
        self.assertEqual(json.loads(saved_report.content.decode("utf-8"))["notes"], notes)

        self.assertEqual(self._report("xml", state).status_code, 400)
        # A fresh lab without a saved session and without posted state cannot export.
        self.client.force_authenticate(self.teacher)
        other_lab = self._create_lab("Empty report lab")
        self.client.force_authenticate(self.student)
        self.assertEqual(self._report("json", None, lab_id=other_lab).status_code, 400)

    def test_empty_measurements_report_contains_missing_data_warnings(self):
        empty = {
            "points": [],
            "input_channel": "",
            "output_channel": "",
            "notes": "Notes only.",
        }
        response = self._report("json", empty)
        self.assertEqual(response.status_code, 200)
        report = json.loads(response.content.decode("utf-8"))
        self.assertEqual(report["measurement_table"], [])
        self.assertIsNone(report["experimental"])
        self.assertTrue(report["warnings"])
        self.assertIn("No measurements", " ".join(report["warnings"]))
        self.assertEqual(report["notes"], "Notes only.")

    def test_exam_report_policy_blocks_theory_leaks_in_every_format(self):
        self.client.force_authenticate(self.teacher)
        exam_id = self._create_lab(
            "Report Exam RC",
            "exam",
            {
                "hide_expected": True,
                "allow_photo_metrics": False,
                "allow_exploration": False,
                "ai_mode": "hints_only",
            },
        )
        self.client.force_authenticate(self.student)
        state = _state("Exam notes")
        saved = self.client.post(
            f"/api/labs/{exam_id}/bode-save/",
            {"state": state, "expected_revision": 0},
            format="json",
        )
        self.assertEqual(saved.status_code, 200, saved.data)
        stored = BodeStudioSession.objects.get(user=self.student, experiment_id=exam_id)
        stored_text = json.dumps(stored.state)
        self.assertNotIn('"theory"', stored_text)
        self.assertNotIn('"comparison"', stored_text)
        self.assertNotIn('"ac"', stored_text)

        json_response = self.client.post(
            f"/api/labs/{exam_id}/bode-report/", {"format": "json"}, format="json"
        )
        self.assertEqual(json_response.status_code, 200)
        raw = json_response.content.decode("utf-8")
        report = json.loads(raw)
        self.assertTrue(report["theory_hidden"])
        self.assertIsNone(report["theory"])
        self.assertIsNone(report["theory_comparison"])
        self.assertIn("hidden", report["theory_message"].lower())
        self.assertNotIn('"ac"', raw)
        self.assertNotIn('"simulation"', raw)
        self.assertNotIn("simulated_hz", raw)
        self.assertNotIn("gain_mae_db", raw)
        self.assertNotIn("theory_comparison\": {", raw)

        html_response = self.client.post(
            f"/api/labs/{exam_id}/bode-report/", {"format": "html", "state": state}, format="json"
        )
        self.assertEqual(html_response.status_code, 200)
        html = html_response.content.decode("utf-8")
        self.assertIn("Theory comparison is hidden in Exam mode", html)
        self.assertNotIn("Gain MAE", html)
        self.assertNotIn("Cutoff deviation", html)
        csv_response = self.client.post(
            f"/api/labs/{exam_id}/bode-report/", {"format": "csv", "state": state}, format="json"
        )
        self.assertEqual(csv_response.status_code, 200)
        csv_text = csv_response.content.decode("utf-8")
        self.assertNotIn("\nTheory comparison\n", "\n" + csv_text)
        self.assertNotIn("Gain MAE", csv_text)
        pdf_response = self.client.post(
            f"/api/labs/{exam_id}/bode-report/", {"format": "pdf", "state": state}, format="json"
        )
        self.assertEqual(pdf_response.status_code, 200)
        self.assertTrue(pdf_response.content.startswith(b"%PDF"))
        self.assertNotIn(b"Gain MAE", pdf_response.content)

        # Teacher still receives the authorized theory section for the same exam.
        self.client.force_authenticate(self.teacher)
        teacher_report = self.client.post(
            f"/api/labs/{exam_id}/bode-report/", {"format": "json", "state": state}, format="json"
        )
        self.assertEqual(teacher_report.status_code, 200)
        teacher_data = json.loads(teacher_report.content.decode("utf-8"))
        self.assertFalse(teacher_data["theory_hidden"])
        self.assertIsNotNone(teacher_data["theory_comparison"])
        self.assertIsNotNone(teacher_data["theory"])

    def test_exam_save_load_submit_and_release_policy(self):
        self.client.force_authenticate(self.teacher)
        exam_id = self._create_lab(
            "Persistence Exam RC",
            "exam",
            {"hide_expected": True, "allow_photo_metrics": False, "allow_exploration": False},
        )
        self.client.force_authenticate(self.student)
        loaded = self.client.post(f"/api/labs/{exam_id}/bode-load/", {}, format="json")
        self.assertEqual(loaded.status_code, 200, loaded.data)
        self.assertTrue(loaded.data["theory_hidden"])
        saved = self.client.post(
            f"/api/labs/{exam_id}/bode-save/",
            {"state": _state("Before submission"), "expected_revision": 0},
            format="json",
        )
        self.assertEqual(saved.status_code, 200, saved.data)
        self.assertTrue(saved.data["theory_hidden"])
        submitted = self.client.post(f"/api/labs/{exam_id}/submit/", {}, format="json")
        self.assertEqual(submitted.status_code, 200, submitted.data)
        blocked_save = self.client.post(
            f"/api/labs/{exam_id}/bode-save/",
            {"state": _state("After submission"), "expected_revision": 1},
            format="json",
        )
        self.assertEqual(blocked_save.status_code, 400)
        self.assertIn("submitted", blocked_save.data["detail"].lower())
        still_loaded = self.client.post(f"/api/labs/{exam_id}/bode-load/", {}, format="json")
        self.assertEqual(still_loaded.status_code, 200, still_loaded.data)
        self.assertEqual(still_loaded.data["state"]["notes"], "Before submission")
        self.assertTrue(still_loaded.data["theory_hidden"])
        after_submit_report = self.client.post(
            f"/api/labs/{exam_id}/bode-report/", {"format": "json"}, format="json"
        )
        self.assertEqual(after_submit_report.status_code, 200)
        self.assertTrue(json.loads(after_submit_report.content)["theory_hidden"])

        self.client.force_authenticate(self.teacher)
        released = self.client.post(
            "/api/studio/release/", {"id": exam_id, "released": True}, format="json"
        )
        self.assertEqual(released.status_code, 200, released.data)
        self.client.force_authenticate(self.student)
        loaded_after = self.client.post(f"/api/labs/{exam_id}/bode-load/", {}, format="json")
        self.assertFalse(loaded_after.data["theory_hidden"])
        report_after = self.client.post(
            f"/api/labs/{exam_id}/bode-report/", {"format": "json"}, format="json"
        )
        self.assertEqual(report_after.status_code, 200)
        data_after = json.loads(report_after.content.decode("utf-8"))
        self.assertFalse(data_after["theory_hidden"])
        self.assertIsNotNone(data_after["theory_comparison"])

    def test_other_user_cannot_export_or_load_another_users_session(self):
        self.client.post(
            f"/api/labs/{self.lab_id}/bode-save/",
            {"state": _state("Private student report"), "expected_revision": 0},
            format="json",
        )
        self.client.force_authenticate(self.other)
        loaded = self.client.post(f"/api/labs/{self.lab_id}/bode-load/", {}, format="json")
        self.assertFalse(loaded.data["exists"])
        self.assertEqual(loaded.data["state"]["notes"], "")
        # Report from saved session is unavailable for the other user unless they post their own state.
        missing = self.client.post(f"/api/labs/{self.lab_id}/bode-report/", {"format": "json"}, format="json")
        self.assertEqual(missing.status_code, 400)
        own = self.client.post(
            f"/api/labs/{self.lab_id}/bode-report/",
            {"format": "json", "state": _state("Other user own notes")},
            format="json",
        )
        self.assertEqual(own.status_code, 200)
        self.assertEqual(json.loads(own.content.decode("utf-8"))["notes"], "Other user own notes")
        self.assertNotIn("Private student report", own.content.decode("utf-8"))

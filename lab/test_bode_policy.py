import io
import json
import math

import numpy as np
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from rest_framework.test import APITestCase

from .tests import NET


def _manual_points():
    fc = 1591.5494309189535
    points = []
    for frequency in np.geomspace(100.0, 10000.0, 10):
        h = 1.0 / (1.0 + 1j * float(frequency) / fc)
        gain = 20 * math.log10(abs(h))
        phase = math.degrees(math.atan2(h.imag, h.real))
        points.append(
            {
                "frequency_hz": float(frequency),
                "gain_db": gain,
                "phase_deg": phase,
                "confidence": 0.98,
            }
        )
    return points


def _csv_two_channel(frequency=1000.0):
    fs = frequency * 40
    t = np.arange(400, dtype=float) / fs
    v_in = 0.1 + np.sin(2 * math.pi * frequency * t)
    v_out = 0.2 + 0.5 * np.sin(2 * math.pi * frequency * t - 0.4)
    lines = ["Time (ms),Input (mV),Output (V)"]
    for ti, vi, vo in zip(t, v_in, v_out, strict=True):
        lines.append(f"{ti * 1e3:.12e},{vi * 1e3:.12e},{vo:.12e}")
    return ("\n".join(lines) + "\n").encode()


class BodePolicyTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", stdout=io.StringIO())
        cls.teacher = User.objects.get(username="instructor")
        cls.student = User.objects.get(username="student")

    def setUp(self):
        self.client.force_authenticate(self.teacher)

    def _create_lab(self, title, mode, policy=None):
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
                "policy": policy or {},
                "published": True,
                "confirmed": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data["id"]

    def _create_assignment(self, title, mode, policy=None):
        response = self.client.post(
            "/api/assignments/create/",
            {
                "title": title,
                "mode": mode,
                "policy": policy or {},
                "sections": [
                    {
                        "title": "Section A",
                        "netlist": NET,
                        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
                        "readings": [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                    },
                    {
                        "title": "Section B",
                        "netlist": NET,
                        "config": {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 1},
                        "readings": [{"metric": "gain", "label": "Gain", "tolerance": 5}],
                    },
                ],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        aid = response.data["id"]
        for section in response.data["sections"]:
            approve = self.client.post(
                f"/api/assignments/{aid}/section-approve/",
                {"section_id": section["id"], "approved": True},
                format="json",
            )
            self.assertEqual(approve.status_code, 200, approve.data)
        published = self.client.post(f"/api/assignments/{aid}/publish/", {}, format="json")
        self.assertEqual(published.status_code, 200, published.data)
        return aid

    def test_practice_compares_and_exam_hides_theory_everywhere(self):
        practice_id = self._create_lab("Bode practice policy", "practice")
        exam_id = self._create_lab(
            "Bode exam policy",
            "exam",
            {
                "hide_expected": True,
                "allow_photo_metrics": False,
                "allow_exploration": False,
                "ai_mode": "hints_only",
                "max_hints": 1,
            },
        )
        points = _manual_points()

        # Practice: full experimental analysis and theory comparison.
        self.client.force_authenticate(self.student)
        practice = self.client.post(
            f"/api/labs/{practice_id}/bode-compare/",
            {"points": points, "circuit_type": "auto"},
            format="json",
        )
        self.assertEqual(practice.status_code, 200, practice.data)
        self.assertFalse(practice.data["theory_hidden"])
        self.assertTrue(practice.data["theory"]["available"])
        self.assertIsNotNone(practice.data["comparison"])
        self.assertIsNotNone(practice.data["theory"]["cutoff_frequency_hz"])
        self.assertIsNotNone(practice.data["experimental"]["cutoff_frequency_hz"])

        # Exam: experimental analysis of explicitly entered points is allowed,
        # but theory data, expected values and comparison metrics never leak.
        exam = self.client.post(
            f"/api/labs/{exam_id}/bode-compare/",
            {"points": points, "circuit_type": "auto"},
            format="json",
        )
        self.assertEqual(exam.status_code, 200, exam.data)
        self.assertTrue(exam.data["theory_hidden"])
        self.assertIsNone(exam.data["theory"])
        self.assertIsNone(exam.data["comparison"])
        raw = exam.content.decode()
        for forbidden in ('"ac"', '"comparison": {', '"sinulation"', "simulation", "cutoff_deviation", "gain_mae"):
            self.assertNotIn(forbidden, raw)
        for hidden_key in ("gain_mae_db", "phase_rmse_deg", "simulated_hz", "within_tolerance"):
            self.assertNotIn(hidden_key, raw)

        # Automatic CSV measurement endpoints follow existing Exam policy.
        upload = SimpleUploadedFile("m.csv", _csv_two_channel())
        self.assertEqual(
            self.client.post(
                f"/api/labs/{exam_id}/scope-transfer/",
                {"file": upload, "input_channel": "Input", "output_channel": "Output"},
            ).status_code,
            403,
        )
        upload = SimpleUploadedFile("m.csv", _csv_two_channel())
        self.assertEqual(
            self.client.post(
                f"/api/labs/{exam_id}/bode-sweep/",
                {
                    "files": [upload],
                    "input_channel": "Input",
                    "output_channel": "Output",
                },
            ).status_code,
            403,
        )
        channels = self.client.post(
            f"/api/labs/{exam_id}/scope-channels/",
            {"file": SimpleUploadedFile("m.csv", _csv_two_channel())},
        )
        self.assertEqual(channels.status_code, 200)
        self.assertEqual(channels.data["names"], ["Input", "Output"])

        # Teacher still sees theory for the exam.
        self.client.force_authenticate(self.teacher)
        teacher = self.client.post(
            f"/api/labs/{exam_id}/bode-compare/",
            {"points": points, "circuit_type": "auto"},
            format="json",
        )
        self.assertEqual(teacher.status_code, 200, teacher.data)
        self.assertIsNotNone(teacher.data["theory"])
        self.assertIsNotNone(teacher.data["comparison"])

        # Submission locks new write-like analysis endpoints.
        self.client.force_authenticate(self.student)
        submitted = self.client.post(f"/api/labs/{exam_id}/submit/", {}, format="json")
        self.assertEqual(submitted.status_code, 200, submitted.data)
        locked_after = self.client.post(
            f"/api/labs/{exam_id}/bode-compare/",
            {"points": points},
            format="json",
        )
        self.assertEqual(locked_after.status_code, 400)
        self.assertIn("submitted", locked_after.data["detail"].lower())

        # Release restores server-side theory comparison for the student.
        self.client.force_authenticate(self.teacher)
        released = self.client.post(
            "/api/studio/release/", {"id": exam_id, "released": True}, format="json"
        )
        self.assertEqual(released.status_code, 200, released.data)
        self.client.force_authenticate(self.student)
        after = self.client.post(
            f"/api/labs/{exam_id}/bode-compare/",
            {"points": points},
            format="json",
        )
        self.assertEqual(after.status_code, 200, after.data)
        self.assertFalse(after.data["theory_hidden"])
        self.assertIsNotNone(after.data["theory"])
        self.assertIsNotNone(after.data["comparison"])

    def test_exam_allowing_csv_metrics_still_hides_theory(self):
        exam_id = self._create_lab(
            "Bode exam capture allowed",
            "exam",
            {
                "hide_expected": True,
                "allow_photo_metrics": True,
                "allow_exploration": False,
                "ai_mode": "hints_only",
            },
        )
        self.client.force_authenticate(self.student)
        upload = SimpleUploadedFile("m.csv", _csv_two_channel())
        transfer = self.client.post(
            f"/api/labs/{exam_id}/scope-transfer/",
            {"file": upload, "input_channel": "Input", "output_channel": "Output"},
        )
        self.assertEqual(transfer.status_code, 200, transfer.data)
        self.assertNotIn("theory", transfer.data)
        uploads = [
            SimpleUploadedFile(f"m{i}.csv", _csv_two_channel())
            for i in range(2)
        ]
        sweep = self.client.post(
            f"/api/labs/{exam_id}/bode-sweep/",
            {
                "files": uploads,
                "input_channel": "Input",
                "output_channel": "Output",
            },
        )
        self.assertEqual(sweep.status_code, 200, sweep.data)
        self.assertTrue(sweep.data["theory_hidden"])
        self.assertIsNone(sweep.data["theory"])
        self.assertIsNone(sweep.data["comparison"])
        raw = sweep.content.decode()
        self.assertNotIn('"ac"', raw)
        self.assertNotIn("simulated_hz", raw)

    def test_multi_section_assignment_exam_policy_and_release(self):
        teacher_client = self.client
        teacher_client.force_authenticate(self.teacher)
        aid = self._create_assignment(
            "Bode exam assignment",
            "exam",
            {
                "hide_expected": True,
                "allow_photo_metrics": False,
                "allow_exploration": False,
                "ai_mode": "disabled",
                "max_hints": 0,
            },
        )
        self.client.force_authenticate(self.student)
        detail = self.client.get(f"/api/assignments/{aid}/")
        self.assertEqual(detail.status_code, 200, detail.data)
        self.assertEqual(detail.data["mode"], "exam")
        section = detail.data["active_section"]
        experiment_id = section["id"]
        points = _manual_points()

        hidden = self.client.post(
            f"/api/labs/{experiment_id}/bode-compare/",
            {"points": points, "circuit_type": "auto"},
            format="json",
        )
        self.assertEqual(hidden.status_code, 200, hidden.data)
        self.assertTrue(hidden.data["theory_hidden"])
        self.assertIsNone(hidden.data["theory"])
        self.assertIsNone(hidden.data["comparison"])
        raw = hidden.content.decode()
        self.assertNotIn('"ac"', raw)
        self.assertNotIn("simulated_hz", raw)
        self.assertNotIn("gain_mae_db", raw)

        blocked = self.client.post(
            f"/api/labs/{experiment_id}/scope-transfer/",
            {
                "file": SimpleUploadedFile("m.csv", _csv_two_channel()),
                "input_channel": "Input",
                "output_channel": "Output",
            },
        )
        self.assertEqual(blocked.status_code, 403)

        # A second section is governed by the same parent assignment policy.
        other_experiment_id = detail.data["sections"][1]["experiment_id"]
        hidden_second = self.client.post(
            f"/api/labs/{other_experiment_id}/bode-compare/",
            {"points": points, "circuit_type": "auto"},
            format="json",
        )
        self.assertEqual(hidden_second.status_code, 200, hidden_second.data)
        self.assertTrue(hidden_second.data["theory_hidden"])
        self.assertIsNone(hidden_second.data["theory"])

        # Only the teacher can release the assignment.
        self.assertEqual(
            self.client.post(
                f"/api/assignments/{aid}/release/", {"released": True}, format="json"
            ).status_code,
            403,
        )
        self.client.force_authenticate(self.teacher)
        released = self.client.post(
            f"/api/assignments/{aid}/release/", {"released": True}, format="json"
        )
        self.assertEqual(released.status_code, 200, released.data)
        self.client.force_authenticate(self.student)
        visible = self.client.post(
            f"/api/labs/{experiment_id}/bode-compare/",
            {"points": points, "circuit_type": "auto"},
            format="json",
        )
        self.assertEqual(visible.status_code, 200, visible.data)
        self.assertFalse(visible.data["theory_hidden"])
        self.assertIsNotNone(visible.data["theory"])
        self.assertIsNotNone(visible.data["comparison"])
        json.dumps(visible.data)

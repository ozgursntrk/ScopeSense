import io
import json
import math

from django.contrib.auth.models import User
from django.core.management import call_command
from rest_framework.test import APITestCase

from .models import BodeStudioSession
from .tests import NET


def _points():
    fc = 1591.5494309189535
    return [
        {
            "frequency_hz": float(frequency),
            "gain_db": 20 * math.log10(abs(1.0 / (1.0 + 1j * frequency / fc))),
            "phase_deg": math.degrees(math.atan2((1.0 / (1.0 + 1j * frequency / fc)).imag, (1.0 / (1.0 + 1j * frequency / fc)).real)),
            "confidence": 0.98,
        }
        for frequency in (160, 500, 1000, 1591.549, 3000, 8000, 12000)
    ]


def _state(notes):
    return {
        "points": _points(),
        "input_channel": "Input",
        "output_channel": "Output",
        "notes": notes,
        "gain_tolerance_db": 1.0,
        "phase_tolerance_deg": 10.0,
        "source_files": [{"name": "rc.csv", "size": 20000}],
    }


class BodePhase4PolicyTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", stdout=io.StringIO())
        cls.teacher = User.objects.get(username="instructor")
        cls.student = User.objects.get(username="student")

    def setUp(self):
        self.client.force_authenticate(self.teacher)

    def _create_assignment(self):
        response = self.client.post(
            "/api/assignments/create/",
            {
                "title": "Bode Persistence Exam Assignment",
                "mode": "exam",
                "policy": {
                    "hide_expected": True,
                    "allow_photo_metrics": False,
                    "allow_exploration": False,
                    "ai_mode": "hints_only",
                },
                "sections": [
                    {
                        "title": "Section A",
                        "netlist": NET,
                        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
                        "readings": [{"metric": "vpp", "label": "Output", "tolerance": 5}],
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
            self.assertEqual(
                self.client.post(
                    f"/api/assignments/{aid}/section-approve/",
                    {"section_id": section["id"], "approved": True},
                    format="json",
                ).status_code,
                200,
            )
        self.assertEqual(
            self.client.post(f"/api/assignments/{aid}/publish/", {}, format="json").status_code,
            200,
        )
        return aid

    def test_assignment_section_sessions_submission_release_and_reports(self):
        aid = self._create_assignment()
        self.client.force_authenticate(self.student)
        detail_a = self.client.get(f"/api/assignments/{aid}/")
        self.assertEqual(detail_a.status_code, 200, detail_a.data)
        section_a = detail_a.data["active_section"]
        exp_a = section_a["id"]
        sid_a = section_a["section_id"]
        saved_a = self.client.post(
            f"/api/labs/{exp_a}/bode-save/",
            {
                "state": _state("Section A private notes"),
                "expected_revision": 0,
                "assignment_id": aid,
                "section_id": sid_a,
            },
            format="json",
        )
        self.assertEqual(saved_a.status_code, 200, saved_a.data)
        self.assertTrue(saved_a.data["theory_hidden"])
        self.assertIsNone(saved_a.data["state"].get("theory"))
        self.assertEqual(saved_a.data["context"]["assignment_id"], aid)
        self.assertEqual(saved_a.data["context"]["section_id"], sid_a)

        section_b_row = detail_a.data["sections"][1]
        detail_b = self.client.get(f"/api/assignments/{aid}/section/{section_b_row['id']}/")
        self.assertEqual(detail_b.status_code, 200, detail_b.data)
        section_b = detail_b.data["active_section"]
        exp_b = section_b["id"]
        sid_b = section_b["section_id"]
        loaded_b = self.client.post(
            f"/api/labs/{exp_b}/bode-load/",
            {"assignment_id": aid, "section_id": sid_b},
            format="json",
        )
        self.assertEqual(loaded_b.status_code, 200, loaded_b.data)
        self.assertFalse(loaded_b.data["exists"])
        self.assertEqual(loaded_b.data["state"]["notes"], "")
        saved_b = self.client.post(
            f"/api/labs/{exp_b}/bode-save/",
            {
                "state": _state("Section B private notes"),
                "expected_revision": 0,
                "assignment_id": aid,
                "section_id": sid_b,
            },
            format="json",
        )
        self.assertEqual(saved_b.status_code, 200, saved_b.data)

        loaded_a = self.client.post(
            f"/api/labs/{exp_a}/bode-load/",
            {"assignment_id": aid, "section_id": sid_a},
            format="json",
        )
        self.assertEqual(loaded_a.data["state"]["notes"], "Section A private notes")
        self.assertTrue(loaded_a.data["theory_hidden"])
        self.assertEqual(BodeStudioSession.objects.filter(experiment_id=exp_a).count(), 1)
        self.assertEqual(BodeStudioSession.objects.filter(experiment_id=exp_b).count(), 1)
        stored = json.dumps(BodeStudioSession.objects.get(experiment_id=exp_a).state)
        self.assertNotIn('"ac"', stored)
        self.assertNotIn('"theory"', stored)

        report_before = self.client.post(
            f"/api/labs/{exp_a}/bode-report/",
            {"format": "json", "assignment_id": aid, "section_id": sid_a},
            format="json",
        )
        self.assertEqual(report_before.status_code, 200)
        raw_before = report_before.content.decode("utf-8")
        parsed_before = json.loads(raw_before)
        self.assertTrue(parsed_before["theory_hidden"])
        self.assertIsNone(parsed_before["theory"])
        self.assertIsNone(parsed_before["theory_comparison"])
        self.assertNotIn('"ac"', raw_before)
        self.assertEqual(parsed_before["notes"], "Section A private notes")

        submitted = self.client.post(
            f"/api/assignments/{aid}/progress/",
            {"submit": True, "active_section_id": sid_a},
            format="json",
        )
        self.assertEqual(submitted.status_code, 200, submitted.data)
        blocked = self.client.post(
            f"/api/labs/{exp_a}/bode-save/",
            {
                "state": _state("Should not save"),
                "expected_revision": 1,
                "assignment_id": aid,
                "section_id": sid_a,
            },
            format="json",
        )
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("submitted", blocked.data["detail"].lower())
        still_loaded = self.client.post(
            f"/api/labs/{exp_a}/bode-load/",
            {"assignment_id": aid, "section_id": sid_a},
            format="json",
        )
        self.assertEqual(still_loaded.status_code, 200, still_loaded.data)
        self.assertEqual(still_loaded.data["state"]["notes"], "Section A private notes")
        after_submit_report = self.client.post(
            f"/api/labs/{exp_a}/bode-report/",
            {"format": "json", "assignment_id": aid, "section_id": sid_a},
            format="json",
        )
        self.assertEqual(after_submit_report.status_code, 200)
        self.assertTrue(json.loads(after_submit_report.content)["theory_hidden"])

        self.client.force_authenticate(self.teacher)
        released = self.client.post(
            f"/api/assignments/{aid}/release/", {"released": True}, format="json"
        )
        self.assertEqual(released.status_code, 200, released.data)
        self.client.force_authenticate(self.student)
        loaded_released = self.client.post(
            f"/api/labs/{exp_a}/bode-load/",
            {"assignment_id": aid, "section_id": sid_a},
            format="json",
        )
        self.assertEqual(loaded_released.status_code, 200, loaded_released.data)
        self.assertFalse(loaded_released.data["theory_hidden"])
        report_released = self.client.post(
            f"/api/labs/{exp_a}/bode-report/",
            {"format": "json", "assignment_id": aid, "section_id": sid_a},
            format="json",
        )
        self.assertEqual(report_released.status_code, 200)
        parsed = json.loads(report_released.content.decode("utf-8"))
        self.assertFalse(parsed["theory_hidden"])
        self.assertIsNotNone(parsed["theory"])
        self.assertIsNotNone(parsed["theory_comparison"])
        self.assertEqual(parsed["notes"], "Section A private notes")

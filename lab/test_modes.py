"""Zero-leak server policy tests for Practice and Exam modes."""

import io
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from pypdf import PdfReader
from rest_framework.test import APITestCase

from .models import Experiment, LabAssignment, Session
from .tests import EX, NET


class PracticeAndExamPolicyTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", stdout=io.StringIO())
        cls.teacher = User.objects.get(username="instructor")
        cls.student1 = User.objects.get(username="student")
        cls.student2 = User.objects.create_user(username="exam_student2", password="Scope471!")

    def setUp(self):
        self.client.force_authenticate(self.teacher)

    def _create_standalone_lab(self, title, mode, policy=None):
        data = {
            "title": title,
            "summary": "1 kHz RC low-pass filter.",
            "netlist": NET,
            "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
            "readings": [
                {"metric": "vpp", "label": "Output swing", "tolerance": 5},
                {"metric": "gain", "label": "Small-signal gain", "tolerance": 5, "absolute": 0.5},
            ],
            "questions": [
                {
                    "text": "One cycle lasts 1 ms. What is the frequency?",
                    "answer": 1000,
                    "unit": "Hz",
                    "hint1": "How does frequency relate to period? Check your units.",
                    "hint2": "Convert 1 ms to 0.001 s and take the reciprocal.",
                    "solution": "WORKED_SECRET_SOLUTION_1000HZ",
                }
            ],
            "mode": mode,
            "policy": policy or {},
            "published": True,
            "confirmed": True,
        }
        r = self.client.post("/api/studio/save/", data, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        return r.data["id"]

    def test_exam_zero_leak_across_all_endpoints_and_release_flow(self):
        practice_id = self._create_standalone_lab("RC Practice", "practice")
        exam_id = self._create_standalone_lab(
            "RC Midterm Exam",
            "exam",
            {
                "ai_mode": "hints_only",
                "max_hints": 1,
                "max_attempts": 2,
                "hide_expected": True,
                "allow_photo_metrics": False,
                "allow_exploration": False,
                "approved_hints": ["How does frequency relate to period? Check your units."],
            },
        )

        # Student sees both labs; Exam hides mini reference waveform
        self.client.force_authenticate(self.student1)
        items = self.client.get("/api/labs/").data["items"]
        exam_card = next(x for x in items if x["kind"] == "experiment" and x["id"] == exam_id)
        prac_card = next(x for x in items if x["kind"] == "experiment" and x["id"] == practice_id)
        self.assertEqual(exam_card["mode"], "exam")
        self.assertEqual(exam_card["mini"], [])
        self.assertGreater(len(prac_card["mini"]), 10)

        # Raw HTTP JSON leak audit on Exam detail()
        exam_resp = self.client.get(f"/api/labs/{exam_id}/")
        exam_detail = exam_resp.data
        raw_json = exam_resp.content.decode()
        self.assertNotIn("WORKED_SECRET_SOLUTION_1000HZ", raw_json)
        self.assertNotIn('"expected"', raw_json)
        self.assertNotIn("1.693", raw_json)
        self.assertNotIn("-1.445", raw_json)
        self.assertTrue(exam_detail["simulation"]["redacted"])
        self.assertNotIn("wave", exam_detail["simulation"])
        self.assertNotIn("ac", exam_detail["simulation"])
        self.assertNotIn("vpp", exam_detail["simulation"])

        # Instructor still sees full simulation & answers for review
        self.client.force_authenticate(self.teacher)
        teacher_resp = self.client.get(f"/api/labs/{exam_id}/")
        teacher_detail = teacher_resp.data
        self.assertAlmostEqual(teacher_detail["simulation"]["vpp"], 1.693, places=2)
        self.assertIn("WORKED_SECRET_SOLUTION_1000HZ", teacher_resp.content.decode())

        # Back to Student 1: Practice vs Exam hints & worked answers
        self.client.force_authenticate(self.student1)
        # Practice permits full 3 levels including worked solution
        self.client.post(f"/api/labs/{practice_id}/answer/", {"idx": 0, "value": "500 Hz"}, format="json")
        for level in (1, 2, 3):
            hr = self.client.post(f"/api/labs/{practice_id}/hint/", {"idx": 0}, format="json")
            self.assertEqual(hr.status_code, 200)
            self.assertEqual(hr.data["level"], level)
        self.assertIn("WORKED_SECRET_SOLUTION_1000HZ", str(hr.data["help"]))

        # Exam permits ONLY 1 approved conceptual hint, NEVER the worked solution
        eh1 = self.client.post(f"/api/labs/{exam_id}/hint/", {"idx": 0}, format="json")
        self.assertEqual(eh1.status_code, 200, eh1.data)
        self.assertEqual(eh1.data["help"], ["How does frequency relate to period? Check your units."])
        self.assertNotIn("correct", eh1.data)
        self.assertNotIn("WORKED_SECRET_SOLUTION_1000HZ", json.dumps(eh1.data))
        # Second hint blocked by max_hints=1
        eh2 = self.client.post(f"/api/labs/{exam_id}/hint/", {"idx": 0}, format="json")
        self.assertEqual(eh2.status_code, 400)

        # Pre-lab answer in Exam enforces max_attempts=2 and hides correctness
        a1 = self.client.post(f"/api/labs/{exam_id}/answer/", {"idx": 0, "value": "500 Hz"}, format="json")
        self.assertEqual(a1.status_code, 200)
        self.assertNotIn("correct", a1.data)
        self.assertTrue(a1.data["submitted"])
        a2 = self.client.post(f"/api/labs/{exam_id}/answer/", {"idx": 0, "value": "1 kHz"}, format="json")
        self.assertEqual(a2.status_code, 200)
        a3 = self.client.post(f"/api/labs/{exam_id}/answer/", {"idx": 0, "value": "2 kHz"}, format="json")
        self.assertEqual(a3.status_code, 400)

        # Measurement in Exam hides expected/error/status and enforces max_attempts=2
        m1 = self.client.post(f"/api/labs/{exam_id}/measure/", {"idx": 0, "value": "1.69 V"}, format="json")
        self.assertEqual(m1.status_code, 200)
        self.assertEqual(m1.data["status"], "recorded")
        self.assertNotIn("expected", m1.data)
        self.assertNotIn("error", m1.data)
        self.assertNotIn("limit", m1.data)
        m2 = self.client.post(f"/api/labs/{exam_id}/measure/", {"idx": 0, "value": "1.70 V"}, format="json")
        self.assertEqual(m2.status_code, 200)
        m3 = self.client.post(f"/api/labs/{exam_id}/measure/", {"idx": 0, "value": "1.71 V"}, format="json")
        self.assertEqual(m3.status_code, 400)

        # All simulator exploration / export endpoints MUST be blocked (403) in Exam mode
        for action, body in [
            ("whatif", {"name": "R1", "value": "2.2k"}),
            ("sweep", {"name": "R1", "values": ["1k", "2k"]}),
            ("tolerances", {"resistors": 5, "beta": 0, "count": 4}),
            ("ltspice", {"netlist": NET}),
            ("asc", {}),
            ("cir", {}),
            ("drawing", {"netlist": NET}),
        ]:
            res = self.client.post(f"/api/labs/{exam_id}/{action}/", body, format="json")
            self.assertEqual(res.status_code, 403, f"Expected 403 for {action} in exam mode")

        # Schematic PNG diagram is still allowed so students can build the circuit
        diag = self.client.post(f"/api/labs/{exam_id}/diagram/", {}, format="json")
        self.assertEqual(diag.status_code, 200)
        self.assertTrue(diag.content.startswith(b"\x89PNG"))

        # Photo auto-metrics blocked by default (capture-only)
        shot = SimpleUploadedFile("scope.png", (EX / "scope.png").read_bytes())
        read_res = self.client.post(f"/api/labs/{exam_id}/read/", {"file": shot})
        self.assertEqual(read_res.status_code, 200)
        self.assertTrue(read_res.data["capture_only"])
        self.assertNotIn("vpp", read_res.data)
        self.assertNotIn("frequency", read_res.data)
        shot2 = SimpleUploadedFile("scope.png", (EX / "scope.png").read_bytes())
        trace_res = self.client.post(
            f"/api/labs/{exam_id}/trace/",
            {"file": shot2, "options": '{"vdiv":0.5,"sdiv":0.0005}'},
        )
        self.assertEqual(trace_res.status_code, 403)

        # AI assistant in Exam mode NEVER sends ngspice values or executes what-if
        with patch("lab.assistant.local", return_value="Check the time constant formula.") as mock_llm:
            ask_res = self.client.post(
                f"/api/labs/{exam_id}/ask/", {"text": "What if R1 = 2.2k?"}, format="json"
            )
            self.assertEqual(ask_res.status_code, 200)
            self.assertNotIn("simulation", ask_res.data)
            prompt_sent = mock_llm.call_args[0][0]
            self.assertNotIn("ngspice", prompt_sent)
            self.assertNotIn("1.693", prompt_sent)
            # 2nd assistant call exceeds max_hints=1
            ask_res2 = self.client.post(
                f"/api/labs/{exam_id}/ask/", {"text": "Give me another hint"}, format="json"
            )
            self.assertEqual(ask_res2.status_code, 400)

        # Exam PDF report before release contains ZERO expected values or pass/fail verdicts
        pdf_res = self.client.post(f"/api/labs/{exam_id}/report/", {}, format="json")
        self.assertEqual(pdf_res.status_code, 200)
        pdf_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_res.content)).pages)
        self.assertIn("PENDING RELEASE", pdf_text)
        self.assertNotIn("1.6933", pdf_text)
        self.assertNotIn("-1.445", pdf_text)
        self.assertNotIn("Expected", pdf_text)

        # Submit exam twice (idempotent) and verify post-submission write lock
        sub1 = self.client.post(f"/api/labs/{exam_id}/submit/", {}, format="json")
        self.assertEqual(sub1.status_code, 200)
        sub2 = self.client.post(f"/api/labs/{exam_id}/submit/", {}, format="json")
        self.assertEqual(sub2.status_code, 200)
        self.assertEqual(sub1.data["submitted_at"], sub2.data["submitted_at"])
        after_sub = self.client.post(
            f"/api/labs/{exam_id}/measure/", {"idx": 1, "value": "-1.4 dB"}, format="json"
        )
        self.assertEqual(after_sub.status_code, 400)
        self.assertIn("submitted", after_sub.data["detail"])

        # Student 2 isolation check
        self.client.force_authenticate(self.student2)
        s2 = self.client.get(f"/api/labs/{exam_id}/").data
        self.assertEqual(s2["values"], {})
        self.assertIsNone(s2["submitted_at"])

        # Instructor verifies help log was recorded and releases results
        self.client.force_authenticate(self.teacher)
        t_data = self.client.get(f"/api/labs/{exam_id}/").data
        s1_stat = next(x for x in t_data["stats"]["students"] if x["name"] == "student")
        self.assertGreaterEqual(len(s1_stat["help_log"]), 2)
        self.assertIsNotNone(s1_stat["submitted_at"])

        rel = self.client.post("/api/studio/release/", {"id": exam_id, "released": True}, format="json")
        self.assertEqual(rel.status_code, 200)
        self.assertTrue(rel.data["policy"]["results_released"])

        # After release, Student 1 sees real expected values, errors, and reference plots!
        self.client.force_authenticate(self.student1)
        released_detail = self.client.get(f"/api/labs/{exam_id}/").data
        self.assertAlmostEqual(released_detail["readings"][0]["expected"], 1.693, places=2)
        self.assertEqual(released_detail["values"]["0"]["status"], "inside")
        self.assertTrue(released_detail["progress"]["0"]["correct"])
        self.assertIn("wave", released_detail["simulation"])

        # Practice and Exam sessions remain completely distinct
        self.assertNotEqual(
            Session.objects.get(student=self.student1, lab_id=practice_id).pk,
            Session.objects.get(student=self.student1, lab_id=exam_id).pk,
        )

    def test_exam_schematic_inspector_payload_zero_leak(self):
        """Interactive schematic metadata works in Practice while Exam hides all operating-point data."""
        bjt = (
            "V1 in 0 0\nVCC vcc 0 12\nRB1 vcc b 33k\nRB2 b 0 10k\n"
            "RC1 vcc c 2.2k\nRE1 e 0 470\nCE1 e 0 47u\nCIN in b 10u\n"
            "COUT c out 10u\nRLOAD out 0 10k\nQ1 c b e Q200"
        )

        def create(title, mode):
            r = self.client.post(
                "/api/studio/save/",
                {
                    "title": title,
                    "summary": "Single-stage BJT amplifier.",
                    "netlist": bjt,
                    "config": {
                        "source": "V1",
                        "output": "out",
                        "frequency": 2000,
                        "amplitude": 0.005,
                    },
                    "readings": [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                    "questions": [],
                    "mode": mode,
                    "policy": {
                        "ai_mode": "hints_only",
                        "max_hints": 1,
                        "max_attempts": 2,
                        "hide_expected": True,
                        "allow_photo_metrics": False,
                        "allow_exploration": False,
                    },
                    "published": True,
                    "confirmed": True,
                },
                format="json",
            )
            self.assertEqual(r.status_code, 200, r.data)
            return r.data["id"]

        practice_id = create("BJT Practice Inspector", "practice")
        exam_id = create("BJT Exam Inspector", "exam")

        self.client.force_authenticate(self.student1)
        practice = self.client.get(f"/api/labs/{practice_id}/").data
        practice_sim = practice["simulation"]
        self.assertFalse(practice_sim.get("redacted"))
        self.assertIn("nodes", practice_sim)
        self.assertIn("ee", practice_sim)
        self.assertEqual(practice_sim["ee"]["devices"][0]["region"], "Active")
        self.assertIn('data-element="Q1"', practice["svg"])
        self.assertIn('data-nodes="c b e"', practice["svg"])

        exam_resp = self.client.get(f"/api/labs/{exam_id}/")
        exam_raw = exam_resp.content.decode()
        exam = exam_resp.data
        exam_sim = exam["simulation"]
        self.assertTrue(exam_sim.get("redacted"))
        for hidden_key in (
            "nodes",
            "ee",
            "devices",
            "region",
            "vbe",
            "vce",
            "vgs",
            "vds",
            "wave",
            "ac",
            "drive",
            "band",
            "dc",
            "vpp",
            "gain",
            "phase",
        ):
            self.assertNotIn(hidden_key, exam_sim)
        for hidden_text in (
            '"nodes"',
            '"ee"',
            '"devices"',
            "Active",
            "Cutoff",
            "Saturation",
            "Vbe",
            '"vbe"',
            '"vce"',
            "1.693",
        ):
            self.assertNotIn(hidden_text, exam_raw)
        # The schematic still carries element names and pin labels for safe Exam inspection.
        self.assertIn('data-element="Q1"', exam["svg"])
        self.assertIn('data-nodes="c b e"', exam["svg"])

        # Instructor review and released student results retain the full operating point.
        self.client.force_authenticate(self.teacher)
        teacher_sim = self.client.get(f"/api/labs/{exam_id}/").data["simulation"]
        self.assertIn("nodes", teacher_sim)
        self.assertIn("ee", teacher_sim)
        self.client.force_authenticate(self.student1)
        blocked_release = self.client.post(
            "/api/studio/release/",
            {"id": exam_id, "released": True},
            format="json",
        )
        self.assertEqual(blocked_release.status_code, 403)
        self.client.force_authenticate(self.teacher)
        rel = self.client.post(
            "/api/studio/release/",
            {"id": exam_id, "released": True},
            format="json",
        )
        self.assertEqual(rel.status_code, 200)
        self.client.force_authenticate(self.student1)
        released_sim = self.client.get(f"/api/labs/{exam_id}/").data["simulation"]
        self.assertIn("nodes", released_sim)
        self.assertIn("ee", released_sim)

    def test_exam_ai_disabled_blocks_hints_assistant_and_feedback(self):
        exam_id = self._create_standalone_lab(
            "Strict Closed-Book Exam",
            "exam",
            {"ai_mode": "disabled", "max_hints": 0},
        )
        self.client.force_authenticate(self.student1)
        self.assertEqual(
            self.client.post(f"/api/labs/{exam_id}/hint/", {"idx": 0}, format="json").status_code,
            403,
        )
        self.assertEqual(
            self.client.post(f"/api/labs/{exam_id}/ask/", {"text": "Help?"}, format="json").status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/labs/{exam_id}/feedback/", {"text": "My notes"}, format="json"
            ).status_code,
            403,
        )

    def test_multi_section_assignment_exam_mode_and_release(self):
        r = self.client.post(
            "/api/assignments/create/",
            {
                "title": "Lab Exam Assignment",
                "mode": "exam",
                "policy": {"ai_mode": "disabled", "max_attempts": 2, "hide_expected": True},
                "sections": [
                    {
                        "title": "Section A",
                        "netlist": NET,
                        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
                        "readings": [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                    },
                    {
                        "title": "Section B",
                        "netlist": "V1 in 0 5\nR1 in out 1k\nR2 out 0 2k",
                        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.5},
                        "readings": [{"metric": "dc", "label": "DC voltage", "tolerance": 5}],
                    },
                ],
            },
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.data)
        aid = r.data["id"]
        for sec in r.data["sections"]:
            self.client.post(
                f"/api/assignments/{aid}/section-approve/",
                {"section_id": sec["id"], "approved": True},
                format="json",
            )
        self.client.post(f"/api/assignments/{aid}/publish/", {}, format="json")

        self.client.force_authenticate(self.student1)
        detail_resp = self.client.get(f"/api/assignments/{aid}/")
        detail = detail_resp.data
        self.assertEqual(detail["mode"], "exam")
        self.assertEqual(detail["mini"], [])
        self.assertTrue(detail["active_section"]["simulation"]["redacted"])
        self.assertNotIn('"expected"', detail_resp.content.decode())

        # Student cannot call instructor release endpoint
        self.assertEqual(
            self.client.post(f"/api/assignments/{aid}/release/", {"released": True}, format="json").status_code,
            403,
        )

        # Unified exam PDF omits expected values
        pdf = self.client.post(f"/api/assignments/{aid}/report/", {}, format="json")
        self.assertEqual(pdf.status_code, 200)
        text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf.content)).pages)
        self.assertIn("PENDING RELEASE", text)
        self.assertNotIn("1.6933", text)
        self.assertNotIn("3.3333", text)

        # Instructor releases multi-section exam results
        self.client.force_authenticate(self.teacher)
        rel = self.client.post(f"/api/assignments/{aid}/release/", {"released": True}, format="json")
        self.assertEqual(rel.status_code, 200)
        self.assertEqual(LabAssignment.objects.get(pk=aid).policy["results_released"], True)

        self.client.force_authenticate(self.student1)
        released = self.client.get(f"/api/assignments/{aid}/").data
        self.assertAlmostEqual(released["active_section"]["readings"][0]["expected"], 1.693, places=2)
        self.assertIn("wave", released["active_section"]["simulation"])
        self.assertTrue(Experiment.objects.get(pk=released["sections"][0]["experiment_id"]).policy["results_released"])

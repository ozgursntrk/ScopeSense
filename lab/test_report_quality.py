"""Quality, layout, and zero-leak tests for single and multi-section PDF reports."""

import io

from django.contrib.auth.models import User
from pypdf import PdfReader
from rest_framework.test import APITestCase

from .tests import NET


def _pdf(content):
    reader = PdfReader(io.BytesIO(content))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    return reader, text


def _rc_config(frequency=1000, amplitude=1):
    return {
        "source": "V1",
        "output": "out",
        "frequency": frequency,
        "amplitude": amplitude,
    }


def _section_payload(title, netlist, readings, *, frequency=1000, amplitude=1, questions=None):
    return {
        "title": title,
        "figure": f"Fig. {title}",
        "page": 1,
        "summary": f"Summary for {title}",
        "netlist": netlist,
        "config": _rc_config(frequency, amplitude),
        "readings": readings,
        "questions": questions or [],
    }


class ReportQualityTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = User.objects.create_user(
            "instructor", password="Scope471!", is_staff=True
        )
        cls.student = User.objects.create_user("student", password="Scope471!")

    def setUp(self):
        self.client.force_authenticate(self.teacher)

    def _create_lab(self, title, *, mode="practice", policy=None, readings=None, questions=None):
        payload = {
            "title": title,
            "summary": "Available summary for the practice report.",
            "netlist": NET,
            "config": _rc_config(),
            "readings": readings
            or [
                {"metric": "vpp", "label": "Output swing", "tolerance": 5},
                {"metric": "gain", "label": "Small-signal gain", "tolerance": 5},
            ],
            "questions": questions or [],
            "mode": mode,
            "policy": policy or {},
            "published": True,
            "confirmed": True,
        }
        response = self.client.post("/api/studio/save/", payload, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        return response.data["id"]

    def _publish_assignment(self, title, sections, *, mode="practice", policy=None):
        response = self.client.post(
            "/api/assignments/create/",
            {
                "title": title,
                "summary": "Multi-section report quality lab.",
                "mode": mode,
                "policy": policy or {},
                "sections": sections,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        aid = response.data["id"]
        for section in response.data["sections"]:
            approved = self.client.post(
                f"/api/assignments/{aid}/section-approve/",
                {"section_id": section["id"], "approved": True},
                format="json",
            )
            self.assertEqual(approved.status_code, 200, approved.data)
        published = self.client.post(f"/api/assignments/{aid}/publish/", {}, format="json")
        self.assertEqual(published.status_code, 200, published.data)
        return aid, response.data["sections"]

    def test_practice_single_report_has_cover_summary_badges_and_charts(self):
        questions = [
            {
                "text": "What is the corner frequency?",
                "answer": 1591.5,
                "unit": "Hz",
                "hint1": "SECRET_CONCEPT_HINT",
                "hint2": "SECRET_METHOD_HINT",
                "solution": "WORKED_SECRET_SOLUTION",
            }
        ]
        lab_id = self._create_lab(
            "RC Practice Quality Report",
            readings=[
                {"metric": "vpp", "label": "Output swing", "tolerance": 5},
                {"metric": "gain", "label": "Small-signal gain", "tolerance": 5},
                {"metric": "phase", "label": "Phase shift", "tolerance": 5, "absolute": 1},
            ],
            questions=questions,
        )
        self.client.force_authenticate(self.student)
        for idx, value in enumerate(["1.69 V", "-1.53 dB", "-10 deg"]):
            measured = self.client.post(
                f"/api/labs/{lab_id}/measure/", {"idx": idx, "value": value}, format="json"
            )
            self.assertEqual(measured.status_code, 200, measured.data)
        self.assertEqual(measured.data["status"], "outside")
        notes = self.client.post(
            f"/api/labs/{lab_id}/notes/",
            {"text": "The output follows the expected low-pass response."},
            format="json",
        )
        self.assertEqual(notes.status_code, 200, notes.data)

        pdf = self.client.post(f"/api/labs/{lab_id}/report/", {}, format="json")
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        reader, text = _pdf(pdf.content)
        self.assertGreaterEqual(len(reader.pages), 1)
        self.assertIn("RC Practice Quality Report", text)
        self.assertIn("student", text)
        self.assertIn("Mode: Practice", text)
        self.assertIn("Completion", text)
        self.assertIn("Score", text)
        self.assertIn("Pass", text)
        self.assertIn("Borderline", text)
        self.assertIn("Outside", text)
        self.assertIn("Expected", text)
        self.assertIn("1.6933", text)
        self.assertIn("Output voltage (V) vs time (ms)", text)
        self.assertIn("AC gain (dB) vs frequency (Hz)", text)
        self.assertIn("The output follows the expected low-pass response.", text)

    def test_missing_measurement_renders_pending_and_reference_only(self):
        lab_id = self._create_lab(
            "Missing Reading Lab",
            readings=[
                {"metric": "vpp", "label": "Output swing", "tolerance": 5},
                {"metric": "gain", "label": "Small-signal gain", "tolerance": 5},
            ],
        )
        self.client.force_authenticate(self.student)
        measured = self.client.post(
            f"/api/labs/{lab_id}/measure/", {"idx": 0, "value": "1.70 V"}, format="json"
        )
        self.assertEqual(measured.status_code, 200, measured.data)
        pdf = self.client.post(f"/api/labs/{lab_id}/report/", {}, format="json")
        self.assertEqual(pdf.status_code, 200)
        _, text = _pdf(pdf.content)
        self.assertIn("1 / 2 (50%)", text)
        self.assertIn("Pending", text)
        self.assertIn("Reference only", text)
        self.assertIn("Small-signal gain", text)

    def test_exam_single_report_zero_leak_then_release_shows_results(self):
        questions = [
            {
                "text": "One cycle lasts 1 ms. What is the frequency?",
                "answer": 1000,
                "unit": "Hz",
                "hint1": "SECRET_CONCEPT_HINT",
                "hint2": "SECRET_METHOD_HINT",
                "solution": "WORKED_SECRET_SOLUTION",
            }
        ]
        lab_id = self._create_lab(
            "RC Midterm Exam",
            mode="exam",
            policy={"hide_expected": True, "results_released": False},
            questions=questions,
        )
        self.client.force_authenticate(self.student)
        measured = self.client.post(
            f"/api/labs/{lab_id}/measure/", {"idx": 0, "value": "2.15 V"}, format="json"
        )
        self.assertEqual(measured.status_code, 200, measured.data)
        self.assertEqual(measured.data["status"], "recorded")

        pdf = self.client.post(f"/api/labs/{lab_id}/report/", {}, format="json")
        self.assertEqual(pdf.status_code, 200)
        reader, text = _pdf(pdf.content)
        self.assertGreaterEqual(len(reader.pages), 1)
        self.assertIn("PENDING RELEASE", text)
        self.assertIn("Mode: Exam", text)
        self.assertIn("2.15 V", text)
        self.assertIn("Recorded", text)
        self.assertIn("Pending", text)
        self.assertIn("Submission", text)
        for forbidden in (
            "Expected",
            "Tolerance",
            "Error",
            "Pass",
            "Borderline",
            "Outside",
            "Score",
            "Reference",
            "1.6933",
            "-1.445",
            "SECRET_CONCEPT_HINT",
            "SECRET_METHOD_HINT",
            "WORKED_SECRET_SOLUTION",
        ):
            self.assertNotIn(forbidden, text, f"Exam PDF leaked: {forbidden}")

        self.client.force_authenticate(self.teacher)
        released = self.client.post(
            "/api/studio/release/", {"id": lab_id, "released": True}, format="json"
        )
        self.assertEqual(released.status_code, 200, released.data)
        self.client.force_authenticate(self.student)
        released_pdf = self.client.post(f"/api/labs/{lab_id}/report/", {}, format="json")
        self.assertEqual(released_pdf.status_code, 200)
        _, released_text = _pdf(released_pdf.content)
        self.assertNotIn("PENDING RELEASE", released_text)
        self.assertIn("Mode: Exam", released_text)
        self.assertIn("Expected", released_text)
        self.assertIn("1.6933", released_text)
        self.assertIn("Outside", released_text)
        self.assertIn("Score", released_text)
        self.assertNotIn("WORKED_SECRET_SOLUTION", released_text)

    def test_assignment_practice_overview_missing_and_notes(self):
        aid, _ = self._publish_assignment(
            "Two Section Practice Assignment",
            [
                _section_payload(
                    "RC Low-Pass",
                    NET,
                    [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                ),
                _section_payload(
                    "Resistive Divider",
                    "V1 in 0 5\nR1 in out 1k\nR2 out 0 2k",
                    [{"metric": "dc", "label": "DC voltage", "tolerance": 5}],
                    amplitude=0.5,
                ),
            ],
        )
        self.client.force_authenticate(self.student)
        sections = self.client.get(f"/api/assignments/{aid}/").data["sections"]
        measured = self.client.post(
            f"/api/labs/{sections[0]['experiment_id']}/measure/",
            {"idx": 0, "value": "1.70 V"},
            format="json",
        )
        self.assertEqual(measured.status_code, 200, measured.data)
        progress = self.client.post(
            f"/api/assignments/{aid}/progress/",
            {"notes": "Overall discussion across both circuits.", "submit": True},
            format="json",
        )
        self.assertEqual(progress.status_code, 200, progress.data)

        pdf = self.client.post(f"/api/assignments/{aid}/report/", {}, format="json")
        self.assertEqual(pdf.status_code, 200)
        reader, text = _pdf(pdf.content)
        self.assertGreaterEqual(len(reader.pages), 3)
        self.assertIn("Two Section Practice Assignment", text)
        self.assertIn("Mode: Practice", text)
        self.assertIn("Section overview", text)
        self.assertIn("RC Low-Pass", text)
        self.assertIn("Resistive Divider", text)
        self.assertIn("1 / 2 readings (50%)", text)
        self.assertIn("Pass", text)
        self.assertIn("Pending", text)
        self.assertIn("Overall discussion across both circuits.", text)

    def test_ee_dc_operating_region_bjt_and_mosfet_summary(self):
        bjt_net = (
            "V1 in 0 0\nVCC vcc 0 12\nRB1 vcc b 33k\nRB2 b 0 10k\n"
            "RC1 vcc c 2.2k\nRE1 e 0 470\nCE1 e 0 47u\nCIN in b 10u\nCOUT c out 10u\n"
            "RLOAD out 0 10k\nQ1 c b e Q200"
        )
        mos_net = (
            "V1 in 0 0\nVDD vdd 0 12\nR1 vdd g 1meg\nR2 g 0 500k\n"
            "RD vdd d 2.2k\nRS s 0 470\nCS s 0 47u\nCI in g 1u\nCO d out 1u\n"
            "RL out 0 22k\nM1 d g s s MN"
        )
        aid, _ = self._publish_assignment(
            "EE Operating Point Lab",
            [
                _section_payload(
                    "BJT Common Emitter",
                    bjt_net,
                    [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                    frequency=2000,
                    amplitude=0.005,
                ),
                _section_payload(
                    "MOSFET Common Source",
                    mos_net,
                    [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                    frequency=2000,
                    amplitude=0.02,
                ),
            ],
        )
        self.client.force_authenticate(self.student)
        pdf = self.client.post(f"/api/assignments/{aid}/report/", {}, format="json")
        self.assertEqual(pdf.status_code, 200)
        _, text = _pdf(pdf.content)
        self.assertIn("EE DC operating region", text)
        self.assertIn("BJT Common Emitter", text)
        self.assertIn("MOSFET Common Source", text)
        self.assertIn("Q1", text)
        self.assertIn("Active", text)
        self.assertIn("Vbe (V)", text)
        self.assertIn("Vce (V)", text)
        self.assertIn("M1", text)
        self.assertIn("Saturation", text)
        self.assertIn("Vgs (V)", text)
        self.assertIn("Vds (V)", text)

    def test_assignment_exam_zero_leak_and_release(self):
        aid, _ = self._publish_assignment(
            "Lab Exam Assignment",
            [
                _section_payload(
                    "Section A",
                    NET,
                    [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                    questions=[
                        {
                            "text": "What is the output swing?",
                            "answer": 1000,
                            "unit": "Hz",
                            "hint1": "MULTI_SECRET_HINT",
                            "solution": "MULTI_WORKED_SECRET",
                        }
                    ],
                ),
                _section_payload(
                    "Section B",
                    "V1 in 0 5\nR1 in out 1k\nR2 out 0 2k",
                    [{"metric": "dc", "label": "DC voltage", "tolerance": 5}],
                    amplitude=0.5,
                ),
            ],
            mode="exam",
            policy={"ai_mode": "disabled", "max_attempts": 2, "hide_expected": True},
        )
        self.client.force_authenticate(self.student)
        detail = self.client.get(f"/api/assignments/{aid}/").data
        exp_a = detail["sections"][0]["experiment_id"]
        measured = self.client.post(
            f"/api/labs/{exp_a}/measure/", {"idx": 0, "value": "2.25 V"}, format="json"
        )
        self.assertEqual(measured.status_code, 200, measured.data)
        progress = self.client.post(
            f"/api/assignments/{aid}/progress/",
            {"notes": "Student exam discussion.", "submit": True},
            format="json",
        )
        self.assertEqual(progress.status_code, 200, progress.data)

        pdf = self.client.post(f"/api/assignments/{aid}/report/", {}, format="json")
        self.assertEqual(pdf.status_code, 200)
        reader, text = _pdf(pdf.content)
        self.assertGreaterEqual(len(reader.pages), 3)
        self.assertIn("PENDING RELEASE", text)
        self.assertIn("Mode: Exam", text)
        self.assertIn("Section A", text)
        self.assertIn("Section B", text)
        self.assertIn("2.25 V", text)
        self.assertIn("Recorded", text)
        self.assertIn("Pending", text)
        self.assertIn("Student exam discussion.", text)
        for forbidden in (
            "Expected",
            "Tolerance",
            "Error",
            "Pass",
            "Borderline",
            "Outside",
            "Score",
            "Reference",
            "Signal check",
            "1.6933",
            "3.3333",
            "MULTI_SECRET_HINT",
            "MULTI_WORKED_SECRET",
        ):
            self.assertNotIn(forbidden, text, f"Exam assignment PDF leaked: {forbidden}")

        self.client.force_authenticate(self.teacher)
        released = self.client.post(
            f"/api/assignments/{aid}/release/", {"released": True}, format="json"
        )
        self.assertEqual(released.status_code, 200, released.data)
        self.client.force_authenticate(self.student)
        released_pdf = self.client.post(f"/api/assignments/{aid}/report/", {}, format="json")
        self.assertEqual(released_pdf.status_code, 200)
        _, released_text = _pdf(released_pdf.content)
        self.assertNotIn("PENDING RELEASE", released_text)
        self.assertIn("Mode: Exam", released_text)
        self.assertIn("Expected", released_text)
        self.assertIn("1.6933", released_text)
        self.assertIn("3.3333", released_text)
        self.assertIn("Outside", released_text)
        self.assertIn("Score", released_text)
        self.assertNotIn("MULTI_WORKED_SECRET", released_text)

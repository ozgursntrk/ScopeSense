"""Tests for single-PDF multi-section LabAssignments, revision safety, and bug fixes."""

import io
from unittest.mock import patch

import numpy as np
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from . import assistant, signals, spice, tolerances
from .models import LabAssignment
from .tests import NET


def _section_payload(idx, r_val="1k", incomplete=False):
    net = (
        f"V1 in 0 0\nR1 in out {r_val}\nC1 out 0 100n"
        if not incomplete
        else "V1 in 0 0\nR1 in out ?\nC1 out 0 100n"
    )
    return {
        "title": f"Part {idx}",
        "figure": f"Fig. {idx}",
        "page": idx,
        "summary": f"Circuit section {idx}",
        "netlist": net,
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
        "readings": [
            {"metric": "vpp", "label": "Output swing", "tolerance": 5},
            {"metric": "gain", "label": "Gain", "tolerance": 5, "absolute": 0.5},
        ],
        "questions": [
            {
                "text": "What is the output swing?",
                "metric": "vpp",
                "unit": "V",
                "hint1": "Check reactance.",
                "hint2": "Use voltage divider.",
                "solution": "Compute |H(jw)| * 2 V.",
            }
        ],
    }


class MultiSectionAssignmentTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", stdout=io.StringIO())
        cls.teacher = User.objects.get(username="instructor")
        cls.student1 = User.objects.get(username="student")
        cls.student2 = User.objects.create_user(username="student2", password="Scope471!")

    def setUp(self):
        self.client.force_authenticate(self.teacher)

    def _create_seven_section_lab(self, import_key="handout-key-1"):
        sections = [
            _section_payload(i, r_val=f"{i}k", incomplete=(i == 4)) for i in range(1, 8)
        ]
        payload = {
            "title": "EE332 Amplifier Lab",
            "summary": "Seven-part transistor and filter lab.",
            "course": "UW EE332",
            "source": "Full handout text",
            "pages": [f"Page {i} text" for i in range(1, 8)],
            "import_key": import_key,
            "sections": sections,
        }
        return self.client.post("/api/assignments/create/", payload, format="json")

    def test_first_acceptance_seven_sections_idempotent_isolation_and_revisions(self):
        # 1. Create 7-section draft (section 4 incomplete) and save twice with same import_key
        r1 = self._create_seven_section_lab("same-import-key")
        self.assertEqual(r1.status_code, 200, r1.data)
        self.assertFalse(r1.data["duplicate"])
        self.assertEqual(len(r1.data["sections"]), 7)
        self.assertEqual(r1.data["incomplete_count"], 1)

        r2 = self._create_seven_section_lab("same-import-key")
        self.assertEqual(r2.status_code, 200)
        self.assertTrue(r2.data["duplicate"])
        self.assertEqual(r2.data["id"], r1.data["id"])
        self.assertEqual(LabAssignment.objects.count(), 1)

        aid = r1.data["id"]

        # Child experiments must NOT appear as standalone items in /api/labs/
        teacher_labs = self.client.get("/api/labs/").data["items"]
        self.assertEqual(sum(1 for x in teacher_labs if x.get("kind") == "assignment"), 1)
        self.assertFalse(any(x["title"] == "Part 1" for x in teacher_labs))

        # Draft assignment is hidden from students
        self.client.force_authenticate(self.student1)
        self.assertEqual(self.client.get(f"/api/assignments/{aid}/").status_code, 404)
        self.client.force_authenticate(self.teacher)

        # Cannot publish while section 4 is incomplete or sections are unapproved
        bad_pub = self.client.post(f"/api/assignments/{aid}/publish/", {}, format="json")
        self.assertEqual(bad_pub.status_code, 400)
        self.assertIn("incomplete", bad_pub.data["detail"])

        # Fix incomplete section 4 and approve all 7 sections
        sec4 = r1.data["sections"][3]
        self.assertFalse(sec4["ready"])
        fixed = self.client.post(
            f"/api/assignments/{aid}/section-save/",
            {
                "section_id": sec4["id"],
                "title": "Part 4 (Fixed)",
                "netlist": "V1 in 0 0\nR1 in out 4k\nC1 out 0 100n",
                "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
                "readings": [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                "questions": [],
                "approved": True,
                "confirmed": True,
            },
            format="json",
        )
        self.assertEqual(fixed.status_code, 200, fixed.data)
        self.assertTrue(fixed.data["sections"][3]["ready"])
        self.assertTrue(fixed.data["sections"][3]["approved"])

        for sec in fixed.data["sections"]:
            if not sec["approved"]:
                ar = self.client.post(
                    f"/api/assignments/{aid}/section-approve/",
                    {"section_id": sec["id"], "approved": True},
                    format="json",
                )
                self.assertEqual(ar.status_code, 200, ar.data)

        pub = self.client.post(f"/api/assignments/{aid}/publish/", {}, format="json")
        self.assertEqual(pub.status_code, 200, pub.data)
        self.assertTrue(pub.data["published"])

        # 2. Student 1 opens assignment, enters readings in sections 1 and 3, reloads & resumes
        self.client.force_authenticate(self.student1)
        s_list = self.client.get("/api/labs/").data["items"]
        grouped_cards = [x for x in s_list if x.get("kind") == "assignment"]
        self.assertEqual(len(grouped_cards), 1)
        self.assertEqual(grouped_cards[0]["section_count"], 7)

        detail1 = self.client.get(f"/api/assignments/{aid}/").data
        sec1 = detail1["sections"][0]
        sec3 = detail1["sections"][2]
        exp1_id = sec1["experiment_id"]
        exp3_id = sec3["experiment_id"]
        orig_exp1_vpp = detail1["active_section"]["readings"][0]["expected"]

        m1 = self.client.post(
            f"/api/labs/{exp1_id}/measure/", {"idx": 0, "value": "1.69 V"}, format="json"
        )
        self.assertEqual(m1.status_code, 200)
        self.assertEqual(m1.data["status"], "inside")

        # Switch to section 3 (persists active_section_id)
        detail3 = self.client.get(f"/api/assignments/{aid}/section/{sec3['id']}/").data
        self.assertEqual(detail3["active_section_id"], sec3["id"])
        m3 = self.client.post(
            f"/api/labs/{exp3_id}/measure/", {"idx": 0, "value": "0.9 V"}, format="json"
        )
        self.assertEqual(m3.status_code, 200)

        # Reload assignment -> resumes on section 3 and retains both readings
        reloaded = self.client.get(f"/api/assignments/{aid}/").data
        self.assertEqual(reloaded["active_section_id"], sec3["id"])
        self.assertEqual(reloaded["sections"][0]["done"], 1)
        self.assertEqual(reloaded["sections"][2]["done"], 1)

        # Save shared discussion & submit, then download unified PDF report
        prog = self.client.post(
            f"/api/assignments/{aid}/progress/",
            {"notes": "Overall discussion across 7 circuits.", "submit": True},
            format="json",
        )
        self.assertEqual(prog.status_code, 200)
        self.assertIsNotNone(prog.data["submitted_at"])

        pdf1 = self.client.post(f"/api/assignments/{aid}/report/", {}, format="json")
        self.assertEqual(pdf1.status_code, 200)
        self.assertTrue(pdf1.content.startswith(b"%PDF"))

        # Check Student 2 isolation
        self.client.force_authenticate(self.student2)
        s2_detail = self.client.get(f"/api/assignments/{aid}/").data
        self.assertEqual(s2_detail["sections"][0]["done"], 0)
        self.assertEqual(s2_detail["sections"][2]["done"], 0)
        self.assertEqual(s2_detail["notes"], "")
        self.assertIsNone(s2_detail["submitted_at"])

        # 3. Instructor edits Section 1 after student activity -> clones into Rev 2 & republishes
        self.client.force_authenticate(self.teacher)
        edit_rev2 = self.client.post(
            f"/api/assignments/{aid}/section-save/",
            {
                "section_id": sec1["id"],
                "title": "Part 1 (Rev 2)",
                "netlist": "V1 in 0 0\nR1 in out 10k\nC1 out 0 100n",
                "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
                "readings": [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                "questions": [],
                "approved": True,
                "confirmed": True,
            },
            format="json",
        )
        self.assertEqual(edit_rev2.status_code, 200, edit_rev2.data)
        self.assertTrue(edit_rev2.data["cloned"])
        rev2_id = edit_rev2.data["id"]
        self.assertNotEqual(rev2_id, aid)
        self.assertNotAlmostEqual(
            edit_rev2.data["active_section"]["readings"][0]["expected"], orig_exp1_vpp, places=2
        )

        pub2 = self.client.post(f"/api/assignments/{rev2_id}/publish/", {}, format="json")
        self.assertEqual(pub2.status_code, 200)

        # Student 1's original revision (aid) still has original expected value and generates PDF!
        self.client.force_authenticate(self.student1)
        orig_detail = self.client.get(f"/api/assignments/{aid}/section/{sec1['id']}/").data
        self.assertAlmostEqual(
            orig_detail["active_section"]["readings"][0]["expected"], orig_exp1_vpp, places=4
        )
        orig_pdf = self.client.post(f"/api/assignments/{aid}/report/", {}, format="json")
        self.assertEqual(orig_pdf.status_code, 200)
        self.assertTrue(orig_pdf.content.startswith(b"%PDF"))

    def test_instructor_reorder_rename_merge_split_and_delete(self):
        r = self.client.post(
            "/api/assignments/create/",
            {
                "title": "Multi-circuit manual",
                "sections": [
                    _section_payload(1, "1k"),
                    _section_payload(2, "2k"),
                    _section_payload(3, "3k"),
                ],
            },
            format="json",
        )
        self.assertEqual(r.status_code, 200)
        aid = r.data["id"]
        s1, s2, s3 = [s["id"] for s in r.data["sections"]]

        # Reorder and rename
        upd = self.client.post(
            f"/api/assignments/{aid}/update/",
            {
                "title": "Renamed Lab",
                "order": [s3, s1, s2],
                "sections": [{"id": s1, "title": "First RC", "required": False}],
            },
            format="json",
        )
        self.assertEqual(upd.status_code, 200)
        self.assertEqual([s["id"] for s in upd.data["sections"]], [s3, s1, s2])
        self.assertEqual(upd.data["sections"][1]["title"], "First RC")
        self.assertFalse(upd.data["sections"][1]["required"])

        # Split s3 out into an independent lab
        spl = self.client.post(
            f"/api/assignments/{aid}/split/",
            {"section_ids": [s3], "title": "Independent Lab 2"},
            format="json",
        )
        self.assertEqual(spl.status_code, 200, spl.data)
        self.assertEqual(len(spl.data["assignment"]["sections"]), 2)
        self.assertEqual(spl.data["split_lab"]["section_count"], 1)
        self.assertEqual(spl.data["split_lab"]["title"], "Independent Lab 2")

        # Merge s2 into s1
        mrg = self.client.post(
            f"/api/assignments/{aid}/merge-sections/",
            {"target_section_id": s1, "source_section_id": s2},
            format="json",
        )
        self.assertEqual(mrg.status_code, 200, mrg.data)
        self.assertEqual(len(mrg.data["sections"]), 1)

        # Cannot delete last remaining section
        bad_del = self.client.post(
            f"/api/assignments/{aid}/update/", {"remove_ids": [s1]}, format="json"
        )
        self.assertEqual(bad_del.status_code, 400)


class ConfirmedBugFixTests(SimpleTestCase):
    def test_tolerances_with_floating_capacitor_before_bjt(self):
        # C9 appears BEFORE Q1 and causes circuit() to prepend RREFC9, shifting line indices.
        net = (
            "V1 vcc 0 12\n"
            "C9 b loose 10u\n"
            "R1 vcc b 47k\n"
            "R2 b 0 12k\n"
            "RC vcc out 3.3k\n"
            "RE e 0 820\n"
            "Q1 out b e Q200"
        )
        res = tolerances.study(
            net,
            {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.01},
            {"resistors": 5, "beta": 20, "count": 4, "seed": 42},
        )
        self.assertEqual(res["count"], 4)
        self.assertGreater(res["metrics"]["dc"]["std"], 0)

    def test_negative_rail_clipping_detected_as_clipping(self):
        ref = spice.SpiceRunner().run(NET, {})
        t = np.linspace(0, 4e-3, 1024)
        y = np.sin(2 * np.pi * 1000 * t) * 0.85
        # Clip ONLY the negative peaks (e.g., BJT saturation near 0 V)
        y_clipped = np.maximum(y, -0.35)
        m = signals.metrics(t, y_clipped)
        self.assertEqual(signals.diagnose(m, ref, y_clipped), "Clipping")

    @patch("lab.assistant.local", return_value="Check the base bias resistor.")
    def test_coach_ignores_non_component_words_matching_whatif_regex(self, mock_local):
        class FakeLab:
            netlist = NET
            config = {}
            simulation = spice.SpiceRunner().run(NET, {})
            readings = [{"label": "Output swing"}]
            pages = ["RC filter notes"]
            source = "RC filter notes"
            summary = "RC"

        class FakeEntries:
            def values(self, *args):
                return []

        class FakeSession:
            entries = FakeEntries()
            analysis = {}

        # Previously crashed with ValueError("Component not found.") -> HTTP 400
        ans = assistant.coach(FakeLab(), FakeSession(), "What if current is 2m or input is 1k?")
        self.assertIn("base bias", ans["answer"])
        mock_local.assert_called_once()

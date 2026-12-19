import math
import os
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from rest_framework.test import APITestCase

from . import handout
from .models import Experiment
from .tests import EX

SWEEP = [50, 100, 200, 400, 800, 1600, 3200, 6400, 12800]
GEMINI = {"ENABLE_GEMINI": "1", "GEMINI_API_KEY": "test-key"}


def table():
    rows = []
    for f in SWEEP:
        rows.append({"metric": "gain", "label": f"|Vout/Vin| at {f} Hz", "frequency": f})
        rows.append({"metric": "phase", "label": f"Phase at {f} Hz", "frequency": f})
    return rows


def entry(figure, net, questions=()):
    return {
        "figure": figure,
        "page": 2,
        "title": figure,
        "netlist": net,
        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
        "readings": table(),
        "questions": list(questions),
    }


# What Gemini returns for UC Davis ENG 100 Lab 2, written by hand.
DAVIS = {
    "circuits": [
        entry(
            "Fig. 1 RL low-pass",
            "V1 in 0 0\nL1 in out 100m\nR1 out 0 1k",
            [
                {"text": "Gain at the corner?", "metric": "gain", "frequency": 1592},
                {"text": "Explain why the gain falls.", "unit": ""},
            ],
        ),
        entry("Fig. 2 RC low-pass", "V1 in 0 0\nR1 in out 1k\nC1 out 0 1u"),
        entry("Fig. 2 with R and C exchanged", "V1 in 0 0\nC1 in out 1u\nR1 out 0 1k"),
    ]
}


def high_pass(f):
    x = f * 2 * math.pi * 1e3 * 1e-6
    return 20 * math.log10(x / math.hypot(1, x))


class HandoutImportTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo")
        cls.teacher = User.objects.get(username="instructor")

    def setUp(self):
        self.client.force_authenticate(self.teacher)

    def upload(self):
        pdf = SimpleUploadedFile("lab2.pdf", (EX / "RC-handout.pdf").read_bytes())
        return self.client.post("/api/studio/import/", {"file": pdf, "provider": "gemini"})

    @patch.dict(os.environ, GEMINI)
    @patch("lab.assistant.cloud", return_value=DAVIS)
    def test_three_circuits_with_simulated_tables(self, cloud):
        r = self.upload()
        self.assertEqual(r.status_code, 200, r.data)
        circuits = r.data["circuits"]
        self.assertEqual(len(circuits), 3)
        self.assertTrue(all(c["ok"] and "<svg" in c["svg"] for c in circuits))
        self.assertEqual(cloud.call_count, 1)
        for c in circuits:
            self.assertEqual(len(c["readings"]), 18)
            self.assertEqual([r["frequency"] for r in c["readings"][::2]], SWEEP)
            self.assertEqual(
                {(r["metric"], r["absolute"]) for r in c["readings"]}, {("gain", 0.5), ("phase", 3)}
            )
        rl = circuits[0]
        self.assertEqual([q["metric"] for q in rl["questions"]], ["gain"])
        self.assertNotIn("answer", rl["questions"][0])
        self.assertTrue(any("skipped" in w for w in rl["warnings"]))

        # Saving the high-pass draft fills every expected value from ngspice.
        hp = circuits[2]
        saved = self.client.post(
            "/api/studio/save/",
            {**{k: hp[k] for k in ("netlist", "config", "title", "readings", "questions")}},
            format="json",
        )
        self.assertEqual(saved.status_code, 200, saved.data)
        detail = self.client.get(f"/api/labs/{saved.data['id']}/").data
        gains = [r["expected"] for r in detail["readings"][::2]]
        for f, g in zip(SWEEP, gains, strict=True):
            self.assertAlmostEqual(g, high_pass(f), delta=0.05)
        self.assertFalse(Experiment.objects.get(pk=saved.data["id"]).published)

    @patch.dict(os.environ, GEMINI)
    def test_broken_netlist_repaired_once(self):
        broken = {"circuits": [entry("Fig. 1", "V1 in 0 0\nR1 in")]}
        fixed = {"circuits": [entry("Fig. 1", "V1 in 0 0\nR1 in out 1k\nC1 out 0 100n")]}
        with patch("lab.assistant.cloud", side_effect=[broken, fixed]) as cloud:
            r = self.upload()
        self.assertEqual(cloud.call_count, 2)
        c = r.data["circuits"][0]
        self.assertTrue(c["ok"])
        self.assertIn("C1 out 0 100n", c["netlist"])

    @patch.dict(os.environ, GEMINI)
    def test_unsolvable_circuit_is_kept_unchecked(self):
        bad = {"circuits": [entry("Fig. 9", "V1 in 0 0\nR1 in")]}
        with patch("lab.assistant.cloud", return_value=bad):
            c = self.upload().data["circuits"][0]
        self.assertFalse(c["ok"])
        self.assertTrue(any("Not simulated" in w for w in c["warnings"]))

    @patch.dict(os.environ, GEMINI)
    def test_drive_frequency_moved_to_cover_table(self):
        far = entry("Fig. 1", "V1 in 0 0\nR1 in out 1k\nC1 out 0 1u")
        far["config"]["frequency"] = 1e6
        with patch("lab.assistant.cloud", return_value={"circuits": [far]}):
            c = self.upload().data["circuits"][0]
        self.assertEqual(len(c["readings"]), 18)
        self.assertLess(c["config"]["frequency"], 1e4)

    @patch.dict(os.environ, {"ENABLE_GEMINI": "0"})
    def test_needs_gemini(self):
        r = self.upload()
        self.assertEqual(r.status_code, 400)
        self.assertIn("needs Gemini", r.data["detail"])

    @patch.dict(os.environ, GEMINI)
    @patch("lab.assistant.requests.post")
    def test_whole_pdf_sent_inline(self, post):
        post.return_value = MagicMock()
        post.return_value.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": '{"circuits": []}'}]}}]
        }
        r = self.upload()
        self.assertEqual(r.status_code, 400)
        parts = post.call_args.kwargs["json"]["contents"][0]["parts"]
        self.assertEqual(parts[-1]["inline_data"]["mime_type"], "application/pdf")
        self.assertEqual(post.call_args.kwargs["timeout"], (5, 240))

    def test_students_cannot_import(self):
        self.client.force_authenticate(User.objects.get(username="student"))
        self.assertEqual(self.upload().status_code, 403)

    def test_questions_without_answers_dropped(self):
        self.assertIsNone(handout.clean_question({"text": "Why?"}, {}))
        self.assertEqual(handout.clean_question({"text": "R?", "answer": "1e3"}, {})["answer"], 1e3)

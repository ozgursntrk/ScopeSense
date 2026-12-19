"""Offline import regression tests. Fixtures are synthetic and contain no course PDFs."""

import math
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from . import assistant
from .bjt_layout import infer
from .local_import import filters, literal_blocks
from .spice import SpiceRunner, expected
from .tests import EX


def divider(r1="47kΩ"):
    return [
        ("VCC=12V", 90, 200, 135),
        ("β=300", 115, 143, 140),
        ("R1", 50, 175, 58),
        (r1, 47, 163, 63),
        ("R2", 50, 125, 58),
        ("12kΩ", 47, 113, 62),
        ("RC", 100, 175, 110),
        ("3.3kΩ", 100, 162, 121),
        ("RE", 100, 125, 110),
        ("820Ω", 99, 113, 112),
    ]


class LayoutTests(SimpleTestCase):
    def test_values_follow_positions_not_text_order(self):
        net = infer(list(reversed(divider("68kΩ"))))["netlist"]
        self.assertIn("R1 vcc b 68k", net)
        self.assertIn("V1 vcc 0 12", net)
        self.assertIn("RC vcc out 3.3k", net)
        self.assertIn("Q1 out b e Q300", net)

    def test_with_input_and_output_coupling(self):
        runs = divider() + [
            ("RS", 5, 162, 14),
            ("100Ω", 5, 150, 16),
            ("Cci", 26, 168, 33),
            ("2.2uF", 26, 157, 40),
            ("Cco", 130, 166, 140),
            ("10uF", 130, 154, 148),
            ("RL", 150, 125, 159),
            ("18kΩ", 150, 113, 168),
        ]
        net = infer(runs)["netlist"]
        self.assertIn("CI x b 2.2u", net)
        self.assertIn("CO c out 10u", net)
        self.assertIn("RL out 0 18k", net)

    def test_missing_ambiguous_or_extra_part_abstains(self):
        self.assertIsNone(infer(divider()[:-1]))
        self.assertIsNone(infer(divider() + [("22kΩ", 52, 162, 68)]))
        self.assertIsNone(infer(divider() + [("4.7uF", 111, 116, 133)]))

    def test_sentences_around_a_netlist_do_not_hide_it(self):
        net = "Vin a 0 0\nR1 a mid 0\nL1 mid out 4.7m\nC2 out 0 ?"
        text = "Choose the feedback capacitor C2.\n" + net + "\nRecord the output values"
        self.assertEqual(list(literal_blocks(text)), [net])

    def test_netlist_blocks_stay_separate(self):
        text = "V1 in 0 0\nR1 in out 100\nC1 out 0 1u\n.end\nV2 x 0 1\nR2 x 0 10"
        nets = list(literal_blocks(text))
        self.assertEqual(len(nets), 2)
        self.assertNotIn(".end", "".join(nets))

    def test_nine_frequencies_on_three_filters(self):
        for i, item in enumerate(filters()):
            sim = SpiceRunner().run(item["netlist"], item["config"])
            self.assertEqual(len(item["readings"]), 18)
            for row in item["readings"]:
                f = row["frequency"]
                x = 2 * math.pi * f * (0.0001 if i == 0 else 0.001)
                transfer = (1j * x if i == 2 else 1) / (1 + 1j * x)
                if row["metric"] == "phase":
                    target = math.degrees(math.atan2(transfer.imag, transfer.real))
                    delta = 0.3
                else:
                    target = 20 * math.log10(abs(transfer))
                    delta = 0.05
                self.assertAlmostEqual(expected(sim, row["metric"], f), target, delta=delta)


class LocalApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = User.objects.create(username="author", is_staff=True)

    def setUp(self):
        self.client.force_authenticate(self.teacher)

    @patch("lab.assistant.cloud_enabled", return_value=True)
    @patch("lab.assistant.requests.post", side_effect=AssertionError("Unexpected network"))
    def test_default_import_is_offline_even_with_key(self, post, enabled):
        file = SimpleUploadedFile("test.pdf", (EX / "RC-handout.pdf").read_bytes())
        res = self.client.post("/api/studio/import/", {"file": file})
        self.assertEqual(res.status_code, 200, res.data)
        d = res.data["circuits"][0]
        self.assertTrue(d["ok"])
        self.assertAlmostEqual(d["simulation"]["vpp"], 1.693, delta=0.003)
        post.assert_not_called()

    @patch("lab.assistant.cloud_enabled", return_value=True)
    @patch("lab.assistant.cloud", side_effect=AssertionError("Unexpected cloud"))
    @patch("lab.assistant.local", return_value={"questions": [{"text": "Explain", "answer": ""}]})
    def test_missing_answer_shows_notice(self, local, cloud, enabled):
        d = assistant.extract((EX / "RC-handout.pdf").read_bytes(), automatic=True)
        self.assertFalse(d["questions"])
        self.assertTrue(any("Skipped a question" in w for w in d["warnings"]))
        cloud.assert_not_called()

    def test_invalid_teacher_input_names_the_field(self):
        data = {
            "title": "Test",
            "netlist": "V1 in 0 0\nR1 in out 1k\nC1 out 0 100n",
            "config": {},
            "readings": [{"label": "Voltage", "metric": "vpp"}],
            "questions": [{"text": "Time constant?", "answer": ""}],
        }
        r = self.client.post("/api/studio/save/", data, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("question 1", r.data["detail"])
        data["readings"][0]["absolute"] = ""
        r = self.client.post("/api/studio/save/", data, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Reading 1", r.data["detail"])

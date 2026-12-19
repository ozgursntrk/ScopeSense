import math

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from . import spice
from .models import Experiment
from .tests import NET

# UC Davis ENG 100 Lab 2 measures the filters at these frequencies.
SWEEP = [50, 100, 200, 400, 800, 1600, 3200, 6400, 12800]
FC = 1 / (2 * math.pi * 1e3 * 100e-9)


def rc(f):
    """Analytic first-order RC low-pass: gain in dB and phase in degrees."""
    return -10 * math.log10(1 + (f / FC) ** 2), -math.degrees(math.atan(f / FC))


class ExpectedAtFrequencyTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sim = spice.SpiceRunner().run(NET, {})

    def test_drive_frequency_unchanged(self):
        for k in ("vpp", "gain", "phase", "dc"):
            self.assertEqual(spice.expected(self.sim, k), self.sim[k])

    def test_matches_analytic_rc(self):
        for f in SWEEP:
            gain, phase = rc(f)
            self.assertAlmostEqual(spice.expected(self.sim, "gain", f), gain, delta=0.05)
            self.assertAlmostEqual(spice.expected(self.sim, "phase", f), phase, delta=0.3)

    def test_amplitude_metrics(self):
        peak = 10 ** (rc(800)[0] / 20)
        self.assertAlmostEqual(spice.expected(self.sim, "vpp", 800), 2 * peak, places=2)
        self.assertAlmostEqual(spice.expected(self.sim, "rms", 800), peak / math.sqrt(2), places=2)
        # At the drive frequency the AC estimate agrees with the transient result.
        self.assertAlmostEqual(spice.expected(self.sim, "vpp", 1000), self.sim["vpp"], places=2)

    def test_rejected(self):
        with self.assertRaises(ValueError):
            spice.expected(self.sim, "dc", 800)
        with self.assertRaises(ValueError):
            spice.expected(self.sim, "gain", 1e8)
        with self.assertRaises(ValueError):
            spice.expected({**self.sim, "waveform": "square"}, "vpp", 800)


class FrequencyReadingApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo")
        cls.student = User.objects.get(username="student")
        cls.teacher = User.objects.get(username="instructor")

    def save(self, **extra):
        self.client.force_authenticate(self.teacher)
        data = dict(
            netlist=NET,
            config={},
            title="RC sweep",
            readings=[
                {"metric": "gain", "label": f"Gain at {f} Hz", "frequency": f, "absolute": 0.5}
                for f in SWEEP
            ]
            + [{"metric": "phase", "label": "Phase at 1600 Hz", "frequency": 1600, "absolute": 3}],
            questions=[
                {"text": "Corner gain?", "metric": "gain", "frequency": 1600, "unit": ""},
                {"text": "Time constant?", "answer": "1e-4", "unit": "s"},
            ],
            **extra,
        )
        return self.client.post("/api/studio/save/", data, format="json")

    def test_expected_values_come_from_spice(self):
        r = self.save()
        self.assertEqual(r.status_code, 200, r.data)
        lab = Experiment.objects.get(pk=r.data["id"])
        self.assertEqual([f["frequency"] for f in lab.readings[:-1]], SWEEP)
        self.assertAlmostEqual(lab.questions[0]["answer"], rc(1600)[0], delta=0.05)
        self.assertEqual(lab.questions[0]["unit"], "dB")
        self.assertNotIn("metric", lab.questions[1])
        expected = [f["expected"] for f in self.client.get(f"/api/labs/{lab.pk}/").data["readings"]]
        for f, e in zip(SWEEP, expected, strict=False):
            self.assertAlmostEqual(e, rc(f)[0], delta=0.05)

    def test_student_measures_each_frequency(self):
        lab = Experiment.objects.get(pk=self.save(published=True, confirmed=True).data["id"])
        self.client.force_authenticate(self.student)
        url = f"/api/labs/{lab.pk}/measure/"
        for i, f in enumerate(SWEEP):
            good = self.client.post(url, {"idx": i, "value": f"{rc(f)[0]:.3f} dB"}, format="json")
            self.assertEqual(good.data["status"], "inside", f)
        phase = self.client.post(url, {"idx": len(SWEEP), "value": "-45"}, format="json")
        self.assertEqual(phase.data["status"], "inside")
        # The drive-frequency gain (-1.4 dB) is wrong at 12.8 kHz.
        wrong = self.client.post(url, {"idx": len(SWEEP) - 1, "value": "-1.4"}, format="json")
        self.assertEqual(wrong.data["status"], "outside")
        report = self.client.post(f"/api/labs/{lab.pk}/report/", {}, format="json")
        self.assertTrue(report.content.startswith(b"%PDF"))

    def test_invalid_frequency_rejected(self):
        self.client.force_authenticate(self.teacher)
        bad = dict(
            netlist=NET,
            config={},
            title="Bad",
            readings=[{"metric": "dc", "label": "DC at 1 kHz", "frequency": 1000}],
        )
        self.assertEqual(self.client.post("/api/studio/save/", bad, format="json").status_code, 400)
        bad["readings"] = [{"metric": "gain", "label": "Gain", "frequency": 5e7}]
        self.assertEqual(self.client.post("/api/studio/save/", bad, format="json").status_code, 400)

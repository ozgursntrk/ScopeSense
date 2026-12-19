from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from . import assistant, schematic, signals, spice
from .analytics import stats
from .models import Experiment, Session

EX = Path(__file__).resolve().parents[1] / "examples"
NET = (EX / "RC.net").read_text()


class EngineTests(SimpleTestCase):
    def test_units(self):
        for string, unit, x in [
            ("1,2 kHz", "Hz", 1200),
            ("1.3mA", "A", 0.0013),
            ("2MΩ", "Ω", 2e6),
            ("100 µs", "s", 0.0001),
            ("−3".replace("−", "-"), "dB", -3),
        ]:
            self.assertAlmostEqual(spice.quantity(string, unit), x)
        for s in ("NaN", "10Hz", "1e999", "1V out"):
            with self.assertRaises(ValueError):
                spice.quantity(s, "V")

    def test_tolerance(self):
        for v, status in [(1.05, "inside"), (1.07, "borderline"), (1.08, "outside")]:
            self.assertEqual(spice.compare(v, 1, 5)["status"], status)
        self.assertIsNone(spice.compare(0, 0, 5)["error"])

    def test_directives_rejected(self):
        for row in (
            ".control",
            ".include other",
            "R3 in 0 {a}",
            "R1 in out 10",
            "V1 x 0 SIN(0 1 1)",
        ):
            with self.assertRaises(ValueError):
                spice.parse(NET + "\n" + row)

    def test_reference(self):
        r = spice.SpiceRunner().run(NET, {})
        self.assertAlmostEqual(r["gain"], -1.445, places=2)
        self.assertAlmostEqual(r["phase"], -32.14, places=1)
        self.assertAlmostEqual(r["vpp"], 1.693, places=2)
        self.assertAlmostEqual(spice.change(NET, "R1", "2.2k", {})["vpp"], 1.172, places=2)

    def test_asc_roundtrip(self):
        for n in (NET, NET + "\nD1 out 0 D1N4148\nQ1 in out 0 QNPN\nM1 in out 0 0 MN"):
            self.assertEqual(
                spice.parse(schematic.import_asc(schematic.asc(n).encode())), spice.parse(n)
            )
        self.assertIn("2k", schematic.import_asc(schematic.asc(NET).replace("1k", "2k").encode()))

    def test_zigzag(self):
        from .wires import zigzags

        im = assistant.document((EX / "RC-handout.pdf").read_bytes())[1][0]
        extra = zigzags(im, [])
        self.assertEqual([x["class"] for x in extra], ["resistor"])
        self.assertEqual(zigzags(im, extra), [])

    def test_wire_graph(self):
        from .wires import network

        image = assistant.document((EX / "RC-handout.pdf").read_bytes())[1][0]
        candidates = [
            {"score": 0.9, "class": k, "box": b}
            for k, b in [
                ("voltage", [0.14, 0.34, 0.26, 0.44]),
                ("resistor", [0.36, 0.26, 0.54, 0.32]),
                ("capacitor", [0.63, 0.34, 0.74, 0.43]),
            ]
        ]
        self.assertEqual(network(image, candidates, NET), NET.strip())
        self.assertIsNone(network(image, candidates[:-1], NET))

    def test_photo(self):
        t, y, _ = signals.trace((EX / "scope.png").read_bytes(), {"vdiv": 0.5, "sdiv": 0.0005})
        m = signals.metrics(t, y)
        self.assertAlmostEqual(m["vpp"], 1.69, delta=0.02)
        self.assertAlmostEqual(m["frequency"], 1000, delta=4)

    def test_signals(self):
        ref = spice.SpiceRunner().run(NET, {})
        for filename, label in [
            ("normal", "Normal"),
            ("clipping", "Clipping"),
            ("offset", "DC offset"),
            ("noisy", "Excess noise"),
        ]:
            t, y = signals.read_csv((EX / (filename + ".csv")).read_bytes())
            r = signals.analyze(t, y, ref)
            self.assertEqual(r["label"], label)
            if filename == "normal":
                self.assertAlmostEqual(r["metrics"]["phase"], -32.14, delta=0.1)
                self.assertLess(r["metrics"]["thd"], 0.01)
        with self.assertRaises(ValueError):
            signals.read_csv(b"bad")

    @patch("lab.detector.detect", return_value=[])
    @patch(
        "lab.assistant.local",
        return_value={"title": "RC", "questions": [{"numeric answer": 0.0001}]},
    )
    def test_import(self, *_):
        result = assistant.extract((EX / "RC-handout.pdf").read_bytes())
        self.assertEqual(result["netlist"], NET.strip())
        self.assertEqual(result["questions"][0]["answer"], 0.0001)


class LabTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo")
        cls.student = User.objects.get(username="student")
        cls.teacher = User.objects.get(username="instructor")
        cls.lab = Experiment.objects.order_by("pk").first()
        cls.path = f"/api/labs/{cls.lab.pk}/"

    def setUp(self):
        self.client.force_authenticate(self.student)

    def post(self, action, **data):
        return self.client.post(self.path + action + "/", data, format="json")

    def test_roles(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.path).status_code, 401)
        r = self.client.post("/api/login/", {"username": "student", "password": "Scope471!"})
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + r.data["token"])
        self.assertEqual(self.client.post("/api/studio/save/", {}, format="json").status_code, 403)
        self.assertNotIn("answer", self.client.get(self.path).data["questions"][0])

    def test_hints(self):
        self.assertEqual(self.post("hint", idx=0).status_code, 400)
        self.post("answer", idx=0, value="2s")
        for i in range(1, 4):
            self.assertEqual(self.post("hint", idx=0).data["level"], i)
        self.assertTrue(self.post("answer", idx=0, value="100 us").data["correct"])
        self.assertEqual(stats(self.lab)["hints"], 3)

    def test_measure(self):
        self.assertEqual(self.post("measure", idx=0, value="1 Hz").status_code, 400)
        self.assertEqual(self.post("measure", idx=0, value="2 V").data["status"], "outside")
        self.assertEqual(self.post("measure", idx=0, value="1690 mV").data["status"], "inside")
        self.assertEqual(stats(self.lab)["fields"][0]["outside"], 0)
        self.assertEqual(len(self.client.get(self.path).data["history"]), 2)
        other = User.objects.create(username="other")
        self.client.force_authenticate(other)
        self.assertFalse(self.client.get(self.path).data["history"])

    def test_pdf_and_bode(self):
        self.post("measure", idx=0, value="1.68 V")
        self.post("bode", frequency=1000, gain=-1.4)
        self.post("notes", text="A test note.")
        f = SimpleUploadedFile("data.csv", (EX / "normal.csv").read_bytes())
        self.assertEqual(self.client.post(self.path + "csv/", {"file": f}).status_code, 200)
        response = self.post("report")
        self.assertTrue(response.content.startswith(b"%PDF"))
        path = EX.parent / "tmp/pdfs/test-report.pdf"
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(response.content)

    def test_publish(self):
        self.client.force_authenticate(self.teacher)
        data = dict(
            netlist=NET,
            config={},
            readings=self.lab.readings,
            title="Second RC",
            published=True,
        )
        url = "/api/studio/save/"
        self.assertEqual(self.client.post(url, data, format="json").status_code, 400)
        data["confirmed"] = True
        self.assertEqual(self.client.post(url, data, format="json").status_code, 200)
        from lab.catalog import LIBRARY

        self.assertEqual(Experiment.objects.count(), 4 + len(LIBRARY))

    def test_bad_scale_rejected(self):
        f = SimpleUploadedFile("shot.png", (EX / "scope.png").read_bytes())
        r = self.client.post(
            self.path + "trace/", {"file": f, "options": '{"vdiv":0.5,"sdiv":0.0005,"vpp":3.5}'}
        )
        self.assertIn("warning", r.data)
        self.assertFalse(Session.objects.get().analysis)

    def test_confirm_and_comparison(self):
        self.assertEqual(self.post("confirm", vpp=1.7, frequency=1000).data["label"], "Normal")
        r = self.post("ask", text="What if R1 = 2.2k?")
        self.assertAlmostEqual(r.data["simulation"]["vpp"], 1.172, places=2)
        self.assertEqual(Session.objects.get().analysis["origin"], "confirm")

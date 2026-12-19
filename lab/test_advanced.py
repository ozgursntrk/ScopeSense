import io
import json
from pathlib import Path
from unittest.mock import patch
from xml.etree.ElementTree import fromstring

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from . import assistant, signals, spice
from .catalog import LIBRARY
from .exchange import read_circuit
from .layouts import connected
from .models import Experiment, Session
from .scale import parse_quantity, scales
from .schematic import asc, svg

EX = Path(__file__).resolve().parents[1] / "examples"


class AdvancedTests(SimpleTestCase):
    def test_phase_wrap(self):
        r = spice.compare(179, -179, 2, phase=True)
        self.assertEqual(r["status"], "inside")
        self.assertEqual(r["value"], 179)
        self.assertEqual(spice.compare(179, -179, 2)["status"], "outside")

    def test_nonperiodic(self):
        import numpy as np

        from .trace import verify_period

        t = np.linspace(0, 1, 1000)
        with self.assertRaises(ValueError):
            verify_period(t, np.where(t < 0.6, t, 0))
        self.assertGreater(verify_period(t, np.sin(10 * np.pi * t))[1], 0.99)

    def test_page_retrieval(self):
        from PIL import Image

        from .page_match import descriptors, suggest

        self.assertEqual(len(descriptors()), 12)
        self.assertIsNone(suggest(Image.new("RGB", (500, 700), "white")))

    def test_engineering_units(self):
        for raw, u, v in [
            ("500 µs", "s", 0.0005),
            ("2.50μs", "s", 0.0000025),
            ("200.0ns/div", "s", 2e-7),
            ("20 mV", "V", 0.02),
            ("1.0MHz", "Hz", 1e6),
            ("500", "s", None),
            ("1MS/s", "s", None),
            ("50Hz", "s", None),
        ]:
            self.assertEqual(parse_quantity(raw, u), v)
        self.assertEqual(
            scales({"timebase": "0.000s", "ch1_scale": "500nV", "ch2_scale": "2V"}), {"vdiv2": 2}
        )

    def test_spice_import_models_and_waveforms(self):
        for lab in LIBRARY.values():
            net = lab["netlist"]
            ref = lab["config"]
            r = read_circuit(spice.deck(net, ref, True).encode(), ".cir")
            self.assertEqual(r["config"]["waveform"], ref["waveform"])
            for k in ("amplitude", "frequency"):
                self.assertAlmostEqual(r["config"][k], ref[k], delta=1e-4)
            self.assertEqual(
                spice.parse(read_circuit(asc(net).encode(), ".asc")["netlist"]), spice.parse(net)
            )
            self.assertIsNotNone(connected(spice.parse(net)))
            fromstring(svg(net))

    def test_unreviewed_topology_never_gets_stale_drawing(self):
        net = LIBRARY["ee7"]["netlist"]
        self.assertIn("6.8k", svg(net.replace("4.3k", "6.8k")))
        self.assertIsNone(connected(spice.parse(net.replace("b1 tail", "b2 tail"))))

    def test_reject_expressions(self):
        for line in (
            ".include other.cir",
            "V2 x 0 PWL(1 2 3 4)",
            ".model Q200 NPN(Bf=999)",
            "V2 x 0 SIN(1 3 f)",
        ):
            with self.assertRaises(ValueError):
                read_circuit(("V1 in 0 1\nR1 in 0 1k\n" + line).encode(), ".cir")
        with self.assertRaises(ValueError):
            spice.change(LIBRARY["ee7"]["netlist"], "RB1", "1k\nRZ in 0 1", {})

    def test_crop_and_channel(self):
        raw = (EX / "scope.png").read_bytes()
        for opts in ({"crop": [30, 20, 10, 20]}, {"channel": "blue"}, {"sdiv": 0}):
            with self.assertRaises(ValueError):
                signals.trace(raw, {"sdiv": 0.0005, "vdiv": 0.5, **opts})

    def test_explicit_page(self):
        raw = (EX / "RC-handout.pdf").read_bytes()
        with self.assertRaises(ValueError):
            assistant.document(raw, 0)
        with self.assertRaises(ValueError):
            assistant.document(raw, 100)
        with self.assertRaises(ValueError):
            assistant.document(b"garbage")

    @patch("lab.assistant.local", side_effect=ValueError("Model offline"))
    def test_template_and_model_failure(self, _):
        import hashlib

        raw = (EX / "RC-handout.pdf").read_bytes()
        with patch.dict("lab.catalog.EDITIONS", {"ee7": hashlib.sha256(raw).hexdigest()}):
            self.assertEqual(assistant.extract(raw)["method"], "Reviewed template")
            with patch("lab.detector.detect", return_value=[]):
                draft = assistant.extract(raw, 1, True)
                self.assertEqual(draft["method"], "Automatic draft (local)")
                self.assertIn("R1 in out 1k", draft["netlist"])


class AdvancedApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", stdout=io.StringIO())
        cls.student = User.objects.get(username="student")
        cls.teacher = User.objects.get(username="instructor")

    def setUp(self):
        self.client.force_authenticate(self.student)

    def url(self, key, action=""):
        pk = Experiment.objects.get(title=LIBRARY[key]["title"]).pk
        return f"/api/labs/{pk}/" + (action + "/" if action else "")

    def test_reference_values(self):
        def sim(key):
            return self.client.get(self.url(key)).data["simulation"]

        self.assertEqual(sim("ee2")["signal_hz"], 100)
        self.assertAlmostEqual(sim("ee5")["dc"], 9.49, places=2)
        bias = sim("ee6")["nodes"]
        self.assertAlmostEqual(bias["c"] - bias["e"], 5, delta=0.4)
        self.assertAlmostEqual(sim("ku")["band"]["high_hz"], 3288, delta=8)
        self.assertAlmostEqual(sim("ee8")["vpp"], 18.48, delta=0.15)
        self.assertEqual(len(sim("ee7")["drive"]), 1024)
        self.assertAlmostEqual(sim("cu")["gain"], 40.08, delta=0.05)

    def test_catalog_idempotent(self):
        call_command("demo", stdout=io.StringIO())
        items = self.client.get("/api/labs/").data["items"]
        self.assertEqual(len(items), len(LIBRARY) + 3)
        self.assertIn("EE315", items[0]["course"])
        self.assertNotIn("answer", self.client.get(self.url("ee7")).data["questions"][0])

    def test_common_mode(self):
        r = self.client.post(self.url("ee7", "sweep"), dict(name="", mode="common"), format="json")
        self.assertGreater(r.data["cmrr"], 65)
        self.assertAlmostEqual(r.data["cmrr"], r.data["diff"] - r.data["common"])

    def test_tolerance_distribution(self):
        url=self.url("ee7","tolerances")
        payload={"resistors":0,"beta":20,"seed":471,"count":8}
        a=self.client.post(url,payload,format='json').data
        b=self.client.post(url,payload,format='json').data
        self.assertEqual(a,b)
        self.assertEqual(a['parts'],4)
        self.assertGreater(a['metrics']['dc']['std'],.01)
        self.assertEqual(sum(a['metrics']['vpp']['hist']),8)
        self.assertEqual(self.client.post(url,{"count":65},format='json').status_code,400)
        self.assertEqual(self.client.post(url,{"resistors":0,"beta":0},format='json').status_code,400)
        self.assertFalse(Session.objects.exists())

    def test_sweep(self):
        url = self.url("ku", "sweep")
        short = self.client.post(url, {"name": "R1", "values": ["0"]}, format="json")
        self.assertEqual(short.status_code, 200)
        for bad in (["3k"] * 8, ["-1"], ["xyz"]):
            self.assertEqual(
                self.client.post(url, {"name": "R1", "values": bad}, format="json").status_code, 400
            )
        s = self.client.post(
            url, {"name": "R1", "values": ["110", "220", "440"]}, format="json"
        ).data
        self.assertGreater(s[0]["vpp"], s[2]["vpp"])
        self.assertAlmostEqual(s[0]["band"]["high_hz"] / s[1]["band"]["high_hz"], 2, delta=0.01)
        self.assertIn("R1 in plus 220", self.client.get(self.url("ku")).data["netlist"])

    def test_import_digital(self):
        for ext in ("asc", "cir"):
            file = self.client.post(self.url("ee8", ext), {}, format="json")
            result = self.client.post(
                self.url("ee8", "uploadasc"),
                {"file": SimpleUploadedFile("demo." + ext, file.content)},
            )
            self.assertEqual(result.status_code, 200)
            self.assertAlmostEqual(result.data["simulation"]["vpp"], 18.48, delta=0.15)
        self.client.force_authenticate(self.teacher)
        r = self.client.post(
            "/api/studio/asc/", {"file": SimpleUploadedFile("demo.cir", file.content)}
        )
        self.assertEqual(r.data["config"]["waveform"], "square")

    def test_phone_diagram(self):
        r = self.client.post(self.url("ee7", "diagram"), {}, format="json")
        self.assertEqual(r["Content-Type"], "image/png")
        self.assertTrue(r.content.startswith(b"\x89PNG"))

    def test_dual_capture(self):
        def request(**params):
            return self.client.post(
                self.url("ee7", "transfer"),
                {
                    "file": SimpleUploadedFile("pair.png", (EX / "two_channel.png").read_bytes()),
                    "options": json.dumps(dict(vdiv=1, vdiv2=1, sdiv=0.0005, **params)),
                },
            )

        for name, sign in [("yellow", 1), ("cyan", -1)]:
            r = request(input=name).data
            self.assertAlmostEqual(r["frequency"], 1000, delta=1)
            self.assertAlmostEqual(r["gain"], 6.0206 * sign, delta=0.04)
            self.assertAlmostEqual(r["phase"], -60 * sign, delta=0.2)
        self.assertEqual(request(vpp2=1).status_code, 400)
        self.assertFalse(Session.objects.exists())

    def test_validation(self):
        data = self.client.get("/api/validation/").data
        self.assertEqual(len(data["simulations"]), 13)
        self.assertEqual(sum(g["count"] for g in data["photos"]), 27)
        self.assertTrue(all(r["asc"] == "pass" and r["error"] < 1 for r in data["simulations"]))

    def test_scale_guard(self):
        url = self.url("ee7", "trace")

        def photo(**kw):
            return self.client.post(
                url,
                {
                    "file": SimpleUploadedFile("shot.png", (EX / "scope.png").read_bytes()),
                    "options": json.dumps(dict(vdiv=0.5, sdiv=0.0005, **kw)),
                },
            )

        self.assertIn("warning", photo(frequency=123).data)
        self.assertFalse(Session.objects.get().analysis)
        r = photo(frequency=1000)
        self.assertIsNone(r.data["metrics"]["offset"])
        self.assertIsNone(r.data["metrics"]["rms"])
        self.assertIsNotNone(photo(grounded=True).data["metrics"]["rms"])

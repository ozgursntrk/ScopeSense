import os
import time
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from .experiment_cases import fill, target
from .handout import assemble, review
from .spice import SpiceRunner, circuit, parse
from .tests import EX

POT = "V1 in 0 0\nR1 in out 1k\nR2 out 0 1k"
BASE = {"title": "Attenuator", "netlist": POT, "metrics": ["vpp"], "page": 1}


class CircuitReviewTests(SimpleTestCase):
    def test_open_capacitor_does_not_shift_bias(self):
        net = "V1 rail 0 12\nR1 rail out 2k\nR2 out 0 1k\nC9 out loose 10u"
        result = review({"netlist": net})
        self.assertTrue(result["ok"] and result["check"])
        self.assertAlmostEqual(result["simulation"]["dc"], 4, places=4)
        self.assertIn("1 TΩ", str(result["warnings"]))
        self.assertNotIn("RREF", result["netlist"])
        self.assertNotIn("RREF", circuit(net.replace("loose", "0"), {})[0])
        with self.assertRaisesRegex(ValueError, "floating"):
            circuit(net, {"output": "loose"})

    def test_sine_row_becomes_drive_before_missing_value_review(self):
        for source in ("sine(0 0.5 1k)", "SIN(0,500m,1000)", "Sin ( 0 0.5 1k )"):
            net = f"VX in 0 {source}\nR1 in out ?\nR2 out 0 1k"
            d = review({"netlist": net, "config": {"source": "VX", "output": "out"}})
            self.assertEqual(d["missing"], ["R1"])
            net, cfg = fill(d["netlist"], d["config"], {"R1": "1k"})
            self.assertEqual(cfg["frequency"], 1000)
            self.assertEqual(cfg["amplitude"], 0.5)
            self.assertAlmostEqual(
                review({"netlist": net, "config": cfg})["simulation"]["vpp"], 0.5, places=3
            )
        for source in ("sin(0 1 60 2)", "sine(0 1 40) ;run", "sin(0 1 0)"):
            self.assertFalse(
                review({"netlist": POT.replace("V1 in 0 0", "V1 in 0 " + source)})["ok"]
            )

    def test_single_stage_connections_and_unloaded_bias(self):
        from xml.etree.ElementTree import fromstring

        from .layouts import connected

        net = "VP plus 0 12\nRA plus b 33k\nRB b 0 11k\nRC plus c 3k\nRE e 0 1k\nQ7 c b e QNPN"
        for extra in (
            "",
            "\nCG b i 10u",
            "\nCG b i 10u\nCE e 0 1u",
            "\nCG b i 10u\nCE e open 10u",
            "\nCE i e 1u\nCG b 0 10u",
        ):
            rows = net + extra + ("\nV2 i 0 sin(0 10m 2k)" if extra else "")
            d = review({"netlist": rows, "config": {"output": "c", "amplitude": 0}})
            self.assertTrue(d["ok"], d["warnings"])
            self.assertIn("divider: 3 V", str(d["warnings"]))
            drawing = fromstring(connected(parse(d["netlist"])))
            self.assertIn("Q7", list(drawing.itertext()))
        self.assertIsNone(connected(parse(net + "\nRX plus e 1k")))

    def test_both_bjt_polarities_with_series_load(self):
        for kind, voltage in (("QNPN", 12), ("QPNP", -12)):
            net = (
                f"VIN x 0 sine(0 5 60)\nVCC supply 0 {voltage}\nRB x b 82k\n"
                f"RA out tap 470\nRP tap supply 2k\nQ1 out b 0 {kind}"
            )
            d = review({"netlist": net})
            self.assertTrue(d["ok"])
            self.assertIn("tap", d["svg"])
            self.assertIn(kind, d["svg"])
            self.assertEqual(d["config"]["frequency"], 60)

    def test_ideal_short_preserves_nodes_and_component(self):
        net = POT.replace("out 1k", "out 0")
        self.assertEqual(parse(net)[1][-1], "0")
        self.assertIn("VZR1 in out 0", circuit(net, {})[0])
        self.assertAlmostEqual(SpiceRunner().run(net, {})["vpp"], 2, places=3)
        self.assertIn("VZR1Z ", circuit(net + "\nVZR1 x 0 2", {})[0])
        for row in ("C1 out 0 0", "L1 out 0 0", "R3 out 0 -1"):
            with self.assertRaises(ValueError):
                parse(POT + "\n" + row)

    def test_repeated_circuit_and_settings_share_one_experiment(self):
        other = {**BASE, "netlist": POT.replace("R1 in out 1k", "R1 out in 0")}
        wrapped = [
            {
                "steps": [{"page": 1, "title": "Select tap", "circuit": 2}],
                "circuits": [BASE, other, other],
            }
        ]
        result = assemble(wrapped, [""])
        self.assertEqual(len(result["circuits"]), 1)
        self.assertEqual(result["steps"][0]["circuit"], 1)
        d = result["circuits"][0]
        self.assertEqual(len(d["comparisons"]), 1)
        self.assertEqual(d["readings"][1]["setting"], 1)
        self.assertAlmostEqual(d["comparisons"][0]["vpp"], 2, places=3)

    def test_unknown_resistance_survives_grouping_and_validation(self):
        from .local_import import literal_blocks

        row = POT.replace("1k", "?", 1)
        self.assertEqual(list(literal_blocks(row)), [row])
        with self.assertRaises(ValueError):
            parse(row)
        other = row.replace("out 0 1k", "out 0 2k")
        results = assemble({"circuits": [{"netlist": n} for n in (row, other)]}, [""])
        self.assertEqual(len(results["circuits"]), 1)
        result = results["circuits"][0]
        self.assertEqual(result["missing"], ["R1"])
        net, cfg = fill(result["netlist"], result["config"], {"R1": "1k"})
        solved = review({**result["input"], "netlist": net, "config": cfg})
        self.assertAlmostEqual(solved["comparisons"][0]["vpp"], 4 / 3, places=3)

    def test_explicit_count_mismatch_does_not_create_a_false_step_link(self):
        r = assemble(
            {
                "circuits": [BASE],
                "steps": [{"title": "Build a two-transistor pair", "circuit": 1, "page": 1}],
            },
            [""],
        )
        self.assertIsNone(r["steps"][0]["circuit"])
        self.assertTrue(r["circuits"][0]["check"])
        self.assertIn("transistor count", str(r["warnings"]))

    def test_polarity_and_probe_changes_remain_separate(self):
        net = "V1 in 0 0\nR1 in out 1k\nD1 out 0 DGEN"
        cs = [{**BASE, "netlist": s} for s in (net, net.replace("D1 out 0", "D1 0 out"))]
        cs.append({**cs[0], "config": {"output": "in"}})
        self.assertEqual(len(assemble({"circuits": cs}, [""])["circuits"]), 3)

    def test_prompt_for_missing_values_and_probe_then_resolve(self):
        raw = {
            **BASE,
            "netlist": ["V1 in 0 0", "R1 in x ?", "R2 x 0 1kΩ"],
            "config": {"frequency": "?"},
        }
        result = review(raw)
        self.assertFalse(result["ok"])
        self.assertEqual(set(result["missing"]), {"R1", "@output", "@frequency"})
        for bad in ("10k\n.end", "-4;run", "nan", ""):
            with self.assertRaises(ValueError):
                fill(
                    result["netlist"],
                    result["config"],
                    {"R1": bad, "@output": "x", "@frequency": "2k"},
                )
        net, cfg = fill(
            result["netlist"], result["config"], {"R1": "1k", "@output": "x", "@frequency": "2k"}
        )
        self.assertAlmostEqual(
            review({**raw, "netlist": net, "config": cfg})["simulation"]["vpp"], 1, places=3
        )

    def test_discussion_and_unresolved_steps_survive(self):
        raw = {**BASE, "questions": [{"text": "Why is the gain low?", "metric": "gain"}]}
        result = assemble(
            {"circuits": [raw], "steps": [{"page": 1, "title": "Explain", "circuit": 1}]},
            ["", "Procedure 2: New topology"],
        )
        self.assertEqual(result["steps"][1]["circuit"], None)
        d = result["circuits"][0]
        self.assertEqual(d["questions"], [])
        self.assertEqual(d["config"]["discussion"], ["Why is the gain low?"])

    def test_discard_unrelated_model_grading_metrics(self):
        discussion = [
            "Is it inverting?",
            "Is common mode gain high or low?",
            "What is the advantage of a capacitor?",
        ]
        questions = [{"text": s, "metric": "gain"} for s in [*discussion, "Gain in dB?"]]
        d = review({**BASE, "questions": questions})
        self.assertEqual(d["config"]["discussion"], discussion)
        self.assertEqual([q["text"] for q in d["questions"]], ["Gain in dB?"])

    def test_floating_probe_flagged_even_if_solver_succeeds(self):
        d = review({**BASE, "netlist": POT.replace("out", "n") + "\nR3 n out 1k"})
        self.assertTrue(d["check"])
        self.assertIn("out", str(d["warnings"]))

    def test_invalid_setting_does_not_discard_working_settings(self):
        d = review({**BASE, "variants": [{"values": {"R1": "-1"}}, {"values": {"R1": "2k"}}]})
        self.assertTrue(d["ok"] and d["check"])
        self.assertEqual(len(d["comparisons"]), 1)
        self.assertIn("R1=2k", d["comparisons"][0]["label"])

    def test_inferred_input_mode_requires_review(self):
        net = "VCC top 0 12\nVEE bot 0 -12\nR1 top x 3k\nR2 top out 3k\nR3 tail bot 10k\nQ1 x a tail QNPN\nQ2 out b tail QNPN"
        d = review({**BASE, "netlist": net, "config": {"source": "a,b", "amplitude": 0.002}})
        self.assertTrue(d["ok"] and d["check"])
        self.assertIn("VREFIN b 0 0", d["netlist"])
        self.assertIn("single-ended", str(d["warnings"]))


class ImportFlowTests(APITestCase):
    def setUp(self):
        self.teacher = User.objects.create(username="reviewer", is_staff=True)
        self.client.force_authenticate(self.teacher)

    def post(self, action, data):
        return self.client.post("/api/studio/" + action + "/", data, format="json")

    def submit(self):
        f = SimpleUploadedFile("example.pdf", (EX / "RC-handout.pdf").read_bytes())
        return self.client.post("/api/studio/import-start/", {"file": f, "provider": "gemini"})

    @patch.dict(os.environ, {"ENABLE_GEMINI": "1", "GEMINI_API_KEY": "test"})
    @patch("lab.assistant.cloud", return_value={"circuits": [BASE]})
    def test_progress_and_per_instructor_cache(self, cloud):
        from . import import_jobs

        self.addCleanup(import_jobs._JOBS.clear)
        r = self.submit()
        self.assertEqual(r.status_code, 202)
        key = r.data["id"]
        self.assertEqual(self.submit().data["id"], key)
        for _ in range(100):
            status = self.post("import-status", {"id": key}).data
            if "result" in status or "error" in status:
                break
            time.sleep(0.05)
        self.assertIn("result", status)
        self.assertTrue(self.submit().data["cached"])
        cloud.assert_called_once()
        self.client.force_authenticate(User.objects.create(username="other", is_staff=True))
        self.assertEqual(self.post("import-status", {"id": key}).status_code, 400)
        self.client.force_authenticate(User.objects.create(username="student"))
        self.assertEqual(self.post("import-status", {"id": key}).status_code, 403)

    def test_new_and_archived_drafts_are_distinct(self):
        d = review(BASE)
        saved = self.post("save", d).data
        self.assertFalse(saved["archived"])
        pk = saved["id"]
        self.assertEqual(self.post("archive", {"id": pk}).status_code, 200)
        self.assertTrue(self.client.get(f"/api/labs/{pk}/").data["archived"])
        edited = self.post("save", {**d, "id": pk})
        self.assertFalse(edited.data["archived"])

    def test_save_and_grade_variant_without_trusting_client_targets(self):
        d = review({**BASE, "variants": [{"values": {"R1": 0}}]})
        d["readings"][1]["expected"] = 999
        d.update(published=True, confirmed=True)
        saved = self.post("save", d)
        self.assertEqual(saved.status_code, 200, saved.data.get("detail"))
        url = f"/api/labs/{saved.data['id']}/"
        self.client.force_authenticate(User.objects.create(username="student"))
        data = self.client.get(url).data
        self.assertAlmostEqual(target(data["simulation"], data["readings"][1]), 2, places=3)
        for idx, v in enumerate((1, 2)):
            r = self.client.post(url + "measure/", {"idx": idx, "value": str(v)}, format="json")
            self.assertEqual(r.data["status"], "inside")
        self.assertTrue(
            self.client.post(url + "report/", {}, format="json").content.startswith(b"%PDF")
        )

    @patch("lab.assistant.requests.post", side_effect=AssertionError("Unexpected network"))
    def test_source_preview_and_recheck_need_no_model(self, network):
        f = SimpleUploadedFile("example.pdf", (EX / "RC-handout.pdf").read_bytes())
        res = self.client.post("/api/studio/preview/", {"file": f, "page": 1})
        self.assertTrue(res.data["preview"].startswith("iVBOR"))
        raw = {**BASE, "netlist": POT.replace("1k", "?", 1)}
        check = self.post("resolve", {"input": raw, "recheck": True})
        self.assertEqual(check.data["missing"], ["R1"])
        network.assert_not_called()

    @patch("lab.assistant.requests.post", side_effect=AssertionError("Unexpected network"))
    def test_resolve_is_local(self, network):
        raw = {**BASE, "netlist": POT.replace("1k", "?", 1)}
        result = self.post("resolve", {"input": raw, "values": {"R1": "1k"}})
        self.assertTrue(result.data["ok"])
        network.assert_not_called()

"""Sprint 1 handout catalog, reviewed-edition flow and showcase identity tests."""

import io
import math
import time
import unittest
from copy import deepcopy
from pathlib import Path

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from . import import_jobs, showcase
from .catalog import (
    EDITIONS,
    LIBRARY,
    RC_HANDOUT,
    REVIEWED,
    REVIEWED_EDITIONS,
    match_digest,
)
from .local_import import local_handout, reviewed
from .models import Experiment, Measurement, Session
from .spice import UNITS, SpiceRunner, expected

ROOT = Path(__file__).resolve().parents[1]
RC_PDF = ROOT / "examples" / "RC-handout.pdf"
INPUT = ROOT / "tmp" / "input"
DIODE_PDF = INPUT / "EE315_Exp1.pdf"
BJT_PDF = INPUT / "EE315_Exp3.pdf"
DIODE_DIGEST = EDITIONS["ee1"]
BJT_DIGEST = EDITIONS["ee3dc"]


def run_reviewed_upload(client, name, raw):
    response = client.post(
        "/api/studio/import-start/",
        {"file": SimpleUploadedFile(name, raw), "provider": "reviewed"},
    )
    return response


def wait_for_job(client, job_id):
    for _ in range(400):
        status = client.post("/api/studio/import-status/", {"id": job_id}, format="json").data
        if "result" in status or "error" in status:
            return status
        time.sleep(0.05)
    raise AssertionError("Reviewed import job did not finish in time.")


class HandoutSimulationTests(SimpleTestCase):
    def test_rc_reviewed_fields_match_ngspice_and_handout_units(self):
        item = REVIEWED["rc"]
        self.assertEqual(item["page"], 1)
        self.assertEqual(item["netlist"], "V1 in 0 0\nR1 in out 1k\nC1 out 0 100n")
        self.assertEqual(item["config"]["amplitude"], 1)
        self.assertEqual(item["config"]["frequency"], 1000)
        self.assertEqual(item["config"]["waveform"], "sine")
        self.assertEqual(item["config"]["output"], "out")
        metrics = ["vpp", "rms", "gain", "phase"]
        readings = {r["metric"]: r for r in item["readings"]}
        for metric in metrics:
            self.assertEqual(readings[metric]["tolerance"], 5)
            self.assertEqual(readings[metric]["unit"], UNITS[metric])
        self.assertEqual(readings["frequency"]["tolerance"], 2)
        self.assertEqual(item["questions"][0]["answer"], 0.0001)

        sim = SpiceRunner().run(item["netlist"], item["config"])
        self.assertEqual(sim["waveform"], "sine")
        self.assertAlmostEqual(sim["frequency"], 1000)
        drive = [point[1] for point in sim["drive"]]
        self.assertAlmostEqual(max(drive) - min(drive), 2.0, delta=0.02)
        self.assertAlmostEqual(sim["vpp"], 1.693331, delta=0.002)
        self.assertAlmostEqual(sim["rms"], 0.598677, delta=0.002)
        self.assertAlmostEqual(sim["gain"], -1.44507, delta=0.01)
        self.assertAlmostEqual(sim["phase"], -32.1419, delta=0.05)
        self.assertAlmostEqual(expected(sim, "vpp"), sim["vpp"])
        self.assertAlmostEqual(expected(sim, "rms"), sim["rms"])

    def test_diode_series_step3_topology_and_triangle_simulation(self):
        item = LIBRARY["ee1"]
        self.assertEqual(item["page"], 7)
        self.assertEqual(
            item["netlist"], "V1 in 0 0\nD1 in out DRECT\nR1 out 0 1k"
        )
        self.assertEqual(item["config"]["frequency"], 1000)
        self.assertEqual(item["config"]["amplitude"], 5)
        self.assertEqual(item["config"]["waveform"], "triangle")
        self.assertEqual([r["metric"] for r in item["readings"]], ["vpp", "rms", "offset"])
        self.assertTrue(all(r["tolerance"] == 5 for r in item["readings"]))
        self.assertEqual([r["unit"] for r in item["readings"]], ["V", "V", "V"])

        sim = SpiceRunner().run(item["netlist"], item["config"])
        self.assertEqual(sim["waveform"], "triangle")
        self.assertAlmostEqual(sim["vpp"], 4.395297, delta=0.003)
        self.assertAlmostEqual(sim["rms"], 1.695587, delta=0.002)
        self.assertAlmostEqual(sim["offset"], 0.986566, delta=0.001)

        circuit2 = "V1 in 0 0\nR1 in out 1k\nD1 out 0 DRECT"
        self.assertNotEqual(item["netlist"], circuit2)
        self.assertNotEqual(item["config"]["waveform"], "sine")

    def test_bjt_dc_adaptation_uses_collector_to_ground_not_vce(self):
        item = LIBRARY["ee3dc"]
        self.assertEqual(item["page"], 1)
        self.assertEqual(
            item["netlist"],
            "V1 vcc 0 10\nR1 vcc b 220k\nR2 b 0 51k\nRC vcc out 4.7k\nRE e 0 1k\nQ1 out b e Q300",
        )
        self.assertEqual(item["config"]["amplitude"], 0)
        self.assertEqual(item["config"]["frequency"], 1000)
        self.assertEqual(item["title"], "Voltage-divider bias")
        self.assertEqual(len(item["readings"]), 1)
        reading = item["readings"][0]
        self.assertEqual(reading["metric"], "dc")
        self.assertEqual(reading["unit"], "V")
        self.assertEqual(reading["tolerance"], 5)
        self.assertIn("Collector voltage (to ground)", reading["label"])
        self.assertNotIn("VCE", reading["label"].upper())
        self.assertEqual(item["questions"][0]["answer"], 10 * 51 / 271)
        self.assertIn("unloaded", item["questions"][0]["text"].lower())
        self.assertIn("Figure 2", item["source"])
        self.assertIn("p. 2 step 2a", item["source"])
        self.assertIn("no supply ripple", item["source"].lower())
        self.assertIn("Textbook estimate", item["source"])
        self.assertIn("SPICE operating point", item["source"])
        self.assertIn("not a physical transistor measurement", item["source"])
        discussion = " ".join(item["config"]["discussion"])
        for symbol in ("IB", "IC", "VB", "VBE", "VCE"):
            self.assertIn(symbol, discussion)
        self.assertIn("Vout - Ve", discussion)

        sim = SpiceRunner().run(item["netlist"], item["config"])
        nodes = sim["nodes"]
        self.assertAlmostEqual(nodes["vcc"], 10, delta=1e-6)
        self.assertAlmostEqual(nodes["b"], 1.737751, delta=0.002)
        self.assertAlmostEqual(nodes["out"], 4.933300, delta=0.002)
        self.assertAlmostEqual(nodes["e"], 1.081503, delta=0.002)
        vce = nodes["out"] - nodes["e"]
        self.assertAlmostEqual(vce, 3.851796, delta=0.003)
        self.assertNotAlmostEqual(nodes["out"], vce, delta=0.5)
        self.assertAlmostEqual(sim["dc"], nodes["out"], delta=1e-9)
        self.assertAlmostEqual(expected(sim, "dc"), nodes["out"], delta=1e-9)
        self.assertAlmostEqual(sim["vpp"], 0, delta=1e-9)
        self.assertAlmostEqual(sim["offset"], nodes["out"], delta=1e-4)

        # Independent divider and finite-beta sanity check (no Early effect).
        vth = 10 * 51 / 271
        rth = 220e3 * 51e3 / (220e3 + 51e3)
        self.assertAlmostEqual(vth, 1.881919, delta=1e-5)
        beta = 300
        ib = (vth - 0.7) / (rth + (beta + 1) * 1e3)
        for _ in range(30):
            ic = beta * ib
            vbe = 0.025864 * math.log(ic / 1e-14)
            ib = (vth - vbe) / (rth + (beta + 1) * 1e3)
        vb = vth - ib * rth
        ve = (beta + 1) * ib * 1e3
        vc = 10 - beta * ib * 4.7e3
        self.assertAlmostEqual(vb, nodes["b"], delta=0.01)
        self.assertAlmostEqual(ve, nodes["e"], delta=0.01)
        self.assertAlmostEqual(vc, nodes["out"], delta=0.05)
        self.assertAlmostEqual(vc - ve, vce, delta=0.05)
        # Textbook estimate ignoring base current is distinct from SPICE.
        self.assertAlmostEqual(10 * 51 / 271 - 0.7, 1.181919, delta=1e-5)
        self.assertAlmostEqual(10 - 4.7e3 * ((vth - 0.7) / 1e3), 4.44498, delta=1e-3)
        self.assertGreater(abs(nodes["out"] - 4.44498), 0.4)

    def test_legacy_bjt_ripple_catalog_entry_stays_available(self):
        legacy = LIBRARY["ee3"]
        self.assertEqual(legacy["title"], "BJT bias under supply ripple")
        self.assertEqual(legacy["config"]["amplitude"], 0.05)
        self.assertNotIn("ee3", EDITIONS)
        self.assertEqual(match_digest(BJT_DIGEST)[0]["title"], "Voltage-divider bias")
        sim = SpiceRunner().run(legacy["netlist"], legacy["config"])
        self.assertAlmostEqual(sim["vpp"], 0.023763, delta=0.0005)

    def test_edition_digests_own_identity_not_filename_or_title(self):
        self.assertEqual(EDITIONS["ee1"], DIODE_DIGEST)
        self.assertEqual(EDITIONS["ee3dc"], BJT_DIGEST)
        self.assertEqual(REVIEWED_EDITIONS["rc"], RC_HANDOUT)
        self.assertEqual(len(match_digest(RC_HANDOUT)), 1)
        self.assertEqual(match_digest(RC_HANDOUT)[0]["title"], "RC low-pass filter")
        self.assertEqual(len(match_digest(DIODE_DIGEST)), 1)
        self.assertEqual(match_digest(DIODE_DIGEST)[0]["title"], "Diode transfer curve")
        self.assertEqual(len(match_digest(BJT_DIGEST)), 1)
        self.assertEqual(match_digest(BJT_DIGEST)[0]["title"], "Voltage-divider bias")
        self.assertEqual(match_digest("0" * 64), [])

    def test_other_reviewed_imports_are_preserved(self):
        from .local_import import DAVIS, WASHINGTON

        davis = reviewed(b"%PDF-synthetic", DAVIS)
        self.assertEqual(len(davis), 3)
        self.assertEqual([c["title"] for c in davis], [
            "ENG 100 · RL low-pass",
            "ENG 100 · RC low-pass",
            "ENG 100 · RC high-pass",
        ])
        washington = reviewed(b"%PDF-synthetic", WASHINGTON)
        self.assertEqual(len(washington), 1)
        self.assertEqual(washington[0]["title"], "EE-332 · NPN common-emitter stage")
        other = reviewed(b"%PDF-synthetic", EDITIONS["ee2"])
        self.assertEqual(len(other), 1)
        self.assertEqual(other[0]["title"], "Bridge rectifier with reservoir")
        self.assertEqual(other[0]["page"], 8)

    def test_synthetic_reviewed_metadata_for_private_editions(self):
        diode = reviewed(b"%PDF-synthetic", DIODE_DIGEST)
        self.assertEqual(len(diode), 1)
        self.assertEqual(diode[0]["page"], 7)
        self.assertEqual(diode[0]["steps"][0]["page"], 7)
        self.assertIn("Series diode", diode[0]["figure"])
        self.assertTrue(
            any("not step 2" in note and "step 4" in note for note in diode[0]["uncertainties"])
        )
        bjt = reviewed(b"%PDF-synthetic", BJT_DIGEST)
        self.assertEqual(len(bjt), 1)
        self.assertEqual(bjt[0]["title"], "Voltage-divider bias")
        self.assertEqual(bjt[0]["config"]["amplitude"], 0)
        self.assertEqual([s["page"] for s in bjt[0]["steps"]], [1, 2])
        self.assertEqual(len(bjt[0]["questions"]), 6)
        self.assertTrue(all("answer" not in q for q in bjt[0]["questions"][1:]))

    def test_rc_reviewed_mode_and_printed_netlist_extraction_both_work(self):
        raw = RC_PDF.read_bytes()
        reviewed_result = local_handout(raw, reviewed_only=True)
        self.assertEqual(reviewed_result["method"], "Reviewed edition · offline")
        self.assertEqual(len(reviewed_result["circuits"]), 1)
        circuit = reviewed_result["circuits"][0]
        self.assertEqual(circuit["title"], "RC low-pass filter")
        self.assertEqual(circuit["page"], 1)
        self.assertEqual(circuit["config"]["amplitude"], 1)
        self.assertEqual(circuit["config"]["frequency"], 1000)
        self.assertEqual(circuit["config"]["waveform"], "sine")
        self.assertTrue(circuit["ok"])
        self.assertEqual(
            [r["metric"] for r in circuit["readings"]],
            ["vpp", "rms", "gain", "phase", "frequency"],
        )
        self.assertEqual(circuit["config"]["steps"][0]["page"], 1)
        self.assertIn("not solved", reviewed_result["warnings"][0].lower())

        printed = local_handout(raw)
        self.assertEqual(len(printed["circuits"]), 1)
        self.assertIn("Printed netlist", printed["circuits"][0]["figure"])
        self.assertEqual([r["metric"] for r in printed["circuits"][0]["readings"]], ["vpp"])
        self.assertAlmostEqual(printed["circuits"][0]["simulation"]["vpp"], 1.693, delta=0.003)

    def test_changed_rc_document_is_unverified_even_with_same_name(self):
        raw = RC_PDF.read_bytes()
        changed = raw + b"\n% changed copy\n"
        with self.assertRaisesMessage(ValueError, "No reviewed edition found"):
            local_handout(changed, reviewed_only=True)

    @unittest.skipUnless(DIODE_PDF.is_file(), "Private EE315_Exp1.pdf is unavailable")
    def test_actual_diode_pdf_reviewed_mapping(self):
        result = local_handout(DIODE_PDF.read_bytes(), reviewed_only=True)
        self.assertEqual(len(result["circuits"]), 1)
        self.assertEqual(result["steps"][-1]["page"], 7)
        self.assertEqual(result["steps"][-1]["circuit"], 1)
        circuit = result["circuits"][0]
        self.assertEqual(circuit["page"], 7)
        self.assertEqual(circuit["title"], "Diode transfer curve")
        self.assertEqual(
            circuit["netlist"], "V1 in 0 0\nD1 in out DRECT\nR1 out 0 1k"
        )
        self.assertEqual(circuit["config"]["waveform"], "triangle")
        self.assertEqual(circuit["config"]["amplitude"], 5)
        self.assertEqual(circuit["config"]["frequency"], 1000)
        self.assertTrue(any("step 3" in w for w in circuit["warnings"]))
        self.assertTrue(any("not step 2" in w for w in circuit["warnings"]))
        self.assertAlmostEqual(circuit["simulation"]["vpp"], 4.395297, delta=0.003)

    @unittest.skipUnless(BJT_PDF.is_file(), "Private EE315_Exp3.pdf is unavailable")
    def test_actual_bjt_pdf_reviewed_mapping(self):
        result = local_handout(BJT_PDF.read_bytes(), reviewed_only=True)
        self.assertEqual(len(result["circuits"]), 1)
        self.assertEqual([(s["page"], s["circuit"]) for s in result["steps"]], [(1, 1), (2, 1)])
        circuit = result["circuits"][0]
        self.assertEqual(circuit["title"], "Voltage-divider bias")
        self.assertEqual(circuit["page"], 1)
        self.assertEqual(circuit["config"]["amplitude"], 0)
        self.assertEqual(len(circuit["readings"]), 1)
        self.assertEqual(circuit["readings"][0]["metric"], "dc")
        self.assertIn("Collector voltage (to ground)", circuit["readings"][0]["label"])
        self.assertEqual(circuit["questions"][0]["unit"], "V")
        self.assertEqual(len(circuit["config"]["discussion"]), 5)
        self.assertTrue(any("skipped for grading" in w for w in circuit["warnings"]))
        self.assertAlmostEqual(circuit["simulation"]["dc"], 4.933300, delta=0.002)


class ShowcaseApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", stdout=io.StringIO())
        cls.student = User.objects.get(username="student")
        cls.teacher = User.objects.get(username="instructor")

    def setUp(self):
        self.client.force_authenticate(self.student)
        self.addCleanup(import_jobs._JOBS.clear)

    def items(self, user=None):
        if user is not None:
            self.client.force_authenticate(user)
        response = self.client.get("/api/labs/")
        self.assertEqual(response.status_code, 200)
        return [item for item in response.data["items"] if item["kind"] == "experiment"]

    def keyed(self, items):
        return {item["showcase_key"]: item for item in items if item.get("showcase_key")}

    def canonical(self, key):
        items = self.items()
        matches = [item for item in items if item.get("showcase_key") == key]
        self.assertEqual(len(matches), 1)
        return Experiment.objects.get(pk=matches[0]["id"])

    def test_featured_list_and_detail_metadata_are_additive_and_unambiguous(self):
        items = self.items()
        self.assertEqual(len(items), len(LIBRARY) + 3)
        keyed = [item["showcase_key"] for item in items if item.get("showcase_key")]
        self.assertEqual(sorted(keyed), sorted(showcase.SHOWCASE_KEYS))
        self.assertEqual(len(set(keyed)), 3)
        featured = self.keyed(items)
        self.assertEqual(featured["rc-lowpass"]["title"], "RC low-pass filter")
        self.assertEqual(featured["diode-halfwave"]["title"], "Diode transfer curve")
        self.assertEqual(featured["bjt-bias"]["title"], "Voltage-divider bias")
        for key, item in featured.items():
            self.assertTrue(item["published"])
            self.assertFalse(item["archived"])
            self.assertEqual(item["mode"], "practice")
            detail = self.client.get(f"/api/labs/{item['id']}/")
            self.assertEqual(detail.status_code, 200)
            self.assertEqual(detail.data["showcase_key"], key)
            self.assertEqual(detail.data["title"], item["title"])
            record = Experiment.objects.get(pk=item["id"])
            self.assertFalse(record.grouped)
            self.assertEqual(record.mode, "practice")
            self.assertNotIn("ee1", item["title"].lower())
            self.assertNotIn("ee3dc", item["title"].lower())
            self.assertNotIn("showcase", item["title"].lower())
            self.assertNotIn("test", item["title"].lower())
        for item in items:
            if item["id"] not in {featured[k]["id"] for k in featured}:
                self.assertIsNone(item.get("showcase_key"))
                detail = self.client.get(f"/api/labs/{item['id']}/")
                self.assertIsNone(detail.data.get("showcase_key"))

        staff_items = self.items(self.teacher)
        staff_keyed = self.keyed(staff_items)
        self.assertEqual(set(staff_keyed), set(showcase.SHOWCASE_KEYS))
        for key, item in staff_keyed.items():
            detail = self.client.get(f"/api/labs/{item['id']}/").data
            self.assertEqual(detail["showcase_key"], key)

    def test_legacy_supply_ripple_record_remains_usable_and_not_featured(self):
        legacy = Experiment.objects.get(title="BJT bias under supply ripple")
        items = self.items()
        legacy_item = next(item for item in items if item["id"] == legacy.pk)
        self.assertIsNone(legacy_item.get("showcase_key"))
        detail = self.client.get(f"/api/labs/{legacy.pk}/").data
        self.assertIsNone(detail.get("showcase_key"))
        self.assertEqual(detail["title"], "BJT bias under supply ripple")
        self.assertEqual(detail["simulation"]["amplitude"], 0.05)
        self.assertEqual(len(detail["readings"]), 4)
        self.assertAlmostEqual(detail["simulation"]["vpp"], 0.023763, delta=0.0005)
        self.assertEqual(detail["readings"][0]["metric"], "dc")
        dc_bias = Experiment.objects.get(title="Voltage-divider bias")
        self.assertEqual(showcase.key_for(dc_bias), "bjt-bias")
        self.assertEqual(dc_bias.config["amplitude"], 0)
        self.assertEqual([r["metric"] for r in dc_bias.readings], ["dc"])

    def test_repeated_demo_is_idempotent_and_upgrades_already_seeded_db(self):
        before = list(Experiment.objects.order_by("pk").values_list("pk", "title"))
        new_dc = Experiment.objects.get(title="Voltage-divider bias")
        old_dc_pk = new_dc.pk
        session = Session.objects.create(student=self.student, lab_id=1, notes="keep me")
        measurement = Measurement.objects.create(
            session=session, idx=0, value=1.69, expected=1.693331, error=0.2, status="inside"
        )
        key_map = {
            item["id"]: item.get("showcase_key") for item in self.items()
        }
        call_command("demo", stdout=io.StringIO())
        self.assertEqual(
            list(Experiment.objects.order_by("pk").values_list("pk", "title")), before
        )
        self.assertTrue(Session.objects.filter(pk=session.pk, notes="keep me").exists())
        self.assertTrue(Measurement.objects.filter(pk=measurement.pk, value=1.69).exists())

        # Simulate a baseline database that predates the additive DC catalog entry.
        new_dc.delete()
        self.assertEqual(Experiment.objects.count(), len(before) - 1)
        call_command("demo", stdout=io.StringIO())
        self.assertEqual(Experiment.objects.count(), len(before))
        restored_map = {
            item["id"]: item.get("showcase_key") for item in self.items()
        }
        self.assertEqual(set(restored_map.values()), {None, *showcase.SHOWCASE_KEYS})
        for pk, key in key_map.items():
            if pk != old_dc_pk:
                self.assertEqual(restored_map[pk], key)
        self.assertNotIn(old_dc_pk, restored_map)
        call_command("demo", stdout=io.StringIO())
        self.assertEqual(Experiment.objects.count(), len(before))
        self.assertEqual(
            {item["id"]: item.get("showcase_key") for item in self.items()}, restored_map
        )

    def test_duplicates_and_same_title_changes_are_never_featured(self):
        rc = self.canonical("rc-lowpass")
        duplicate = Experiment.objects.create(
            author=self.teacher,
            title=rc.title,
            summary=rc.summary,
            netlist=rc.netlist,
            config=deepcopy(rc.config),
            questions=deepcopy(rc.questions),
            readings=deepcopy(rc.readings),
            source=rc.source,
            pages=deepcopy(rc.pages),
            simulation=deepcopy(rc.simulation),
            published=True,
        )
        changed_config = deepcopy(rc.config)
        changed_config["amplitude"] = 2
        changed = Experiment.objects.create(
            author=self.teacher,
            title=rc.title,
            summary=rc.summary,
            netlist=rc.netlist,
            config=changed_config,
            questions=deepcopy(rc.questions),
            readings=deepcopy(rc.readings),
            source=rc.source,
            pages=deepcopy(rc.pages),
            simulation=deepcopy(rc.simulation),
            published=True,
        )
        changed_topology = Experiment.objects.create(
            author=self.teacher,
            title=rc.title,
            summary=rc.summary,
            netlist=rc.netlist.replace("100n", "10n"),
            config=deepcopy(rc.config),
            questions=deepcopy(rc.questions),
            readings=deepcopy(rc.readings),
            source=rc.source,
            pages=deepcopy(rc.pages),
            simulation=deepcopy(rc.simulation),
            published=True,
        )
        items = self.items()
        keyed = self.keyed(items)
        self.assertEqual(keyed["rc-lowpass"]["id"], rc.pk)
        by_id = {item["id"]: item for item in items}
        self.assertIsNone(by_id[duplicate.pk].get("showcase_key"))
        self.assertIsNone(by_id[changed.pk].get("showcase_key"))
        self.assertIsNone(by_id[changed_topology.pk].get("showcase_key"))
        self.assertIsNone(self.client.get(f"/api/labs/{duplicate.pk}/").data.get("showcase_key"))

        count = Experiment.objects.count()
        call_command("demo", stdout=io.StringIO())
        self.assertEqual(Experiment.objects.count(), count)
        self.assertEqual(showcase.key_for(Experiment.objects.get(pk=rc.pk)), "rc-lowpass")
        self.assertIsNone(showcase.key_for(duplicate))
        self.assertIsNone(showcase.key_for(changed))

        # A missing canonical record is restored by demo without touching the altered copy.
        rc.delete()
        call_command("demo", stdout=io.StringIO())
        fresh = self.canonical("rc-lowpass")
        self.assertNotEqual(fresh.pk, changed.pk)
        self.assertIsNone(showcase.key_for(Experiment.objects.get(pk=changed.pk)))
        self.assertTrue(Experiment.objects.filter(pk=changed.pk, config__amplitude=2).exists())

    def test_hidden_archived_altered_exam_and_grouped_records_lose_keys(self):
        rc = self.canonical("rc-lowpass")
        Experiment.objects.filter(pk=rc.pk).update(published=False)
        self.client.force_authenticate(self.teacher)
        detail = self.client.get(f"/api/labs/{rc.pk}/").data
        self.assertIsNone(detail.get("showcase_key"))
        self.assertIsNone(showcase.key_for(Experiment.objects.get(pk=rc.pk)))
        self.assertNotIn(rc.pk, [item["id"] for item in self.items(self.student)])

        Experiment.objects.filter(pk=rc.pk).update(published=True)
        archived_config = {**rc.config, "archived": True}
        Experiment.objects.filter(pk=rc.pk).update(config=archived_config)
        self.assertIsNone(showcase.key_for(Experiment.objects.get(pk=rc.pk)))

        Experiment.objects.filter(pk=rc.pk).update(config=rc.config, grouped=True)
        self.assertIsNone(showcase.key_for(Experiment.objects.get(pk=rc.pk)))

        Experiment.objects.filter(pk=rc.pk).update(grouped=False, mode="exam", policy={})
        exam = Experiment.objects.get(pk=rc.pk)
        self.assertIsNone(showcase.key_for(exam))
        self.client.force_authenticate(self.student)
        exam_detail = self.client.get(f"/api/labs/{rc.pk}/").data
        self.assertEqual(exam_detail["policy"]["mode"], "exam")
        self.assertTrue(exam_detail["policy"]["hide_expected"])
        self.assertIsNone(exam_detail.get("showcase_key"))
        self.assertTrue(all("expected" not in r for r in exam_detail["readings"]))

        Experiment.objects.filter(pk=rc.pk).update(mode="practice", policy={})
        changed_config = {**rc.config, "frequency": 2000}
        Experiment.objects.filter(pk=rc.pk).update(config=changed_config)
        self.assertIsNone(showcase.key_for(Experiment.objects.get(pk=rc.pk)))
        Experiment.objects.filter(pk=rc.pk).update(config=rc.config)
        self.assertEqual(showcase.key_for(Experiment.objects.get(pk=rc.pk)), "rc-lowpass")

    def test_roles_and_client_flags_never_authorize_or_feature_drafts(self):
        before = Experiment.objects.count()
        payload = {
            "title": "Unpublished reviewed draft",
            "summary": "Draft only",
            "netlist": REVIEWED["rc"]["netlist"],
            "config": {"source": "V1", "output": "out", "amplitude": 1, "frequency": 1000},
            "readings": [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
            "questions": [],
            "published": False,
        }
        self.assertEqual(
            self.client.post("/api/studio/save/", payload, format="json").status_code, 403
        )
        self.client.force_authenticate(self.teacher)
        saved = self.client.post("/api/studio/save/", payload, format="json")
        self.assertEqual(saved.status_code, 200, saved.data)
        pk = saved.data["id"]
        self.assertEqual(Experiment.objects.count(), before + 1)
        detail = self.client.get(f"/api/labs/{pk}/").data
        self.assertIsNone(detail.get("showcase_key"))
        self.assertFalse(detail["published"])
        self.assertIsNone(self.client.get(f"/api/labs/{pk}/").data.get("showcase_key"))

        self.client.force_authenticate(self.student)
        self.assertEqual(self.client.get(f"/api/labs/{pk}/").status_code, 404)
        self.assertNotIn(pk, [item["id"] for item in self.items()])
        # A client-claimed showcase key or published flag changes nothing.
        flagged = self.client.post(
            f"/api/labs/{pk}/release/", {"released": True, "showcase_key": "rc-lowpass"},
            format="json",
        )
        self.assertEqual(flagged.status_code, 404)
        self.assertIsNone(showcase.key_for(Experiment.objects.get(pk=pk)))

    def test_reviewed_rc_upload_is_identified_by_digest_and_stays_unpublished(self):
        self.client.force_authenticate(self.teacher)
        raw = RC_PDF.read_bytes()
        before = Experiment.objects.count()
        start = run_reviewed_upload(self.client, "renamed-handout.pdf", raw)
        self.assertEqual(start.status_code, 202, start.data)
        status = wait_for_job(self.client, start.data["id"])
        self.assertIn("result", status, status)
        result = status["result"]
        self.assertEqual(result["method"], "Reviewed edition · offline")
        self.assertEqual(len(result["circuits"]), 1)
        circuit = result["circuits"][0]
        self.assertTrue(circuit["ok"])
        self.assertEqual(circuit["page"], 1)
        self.assertEqual(circuit["title"], "RC low-pass filter")
        self.assertEqual(result["steps"][0]["page"], 1)
        self.assertEqual(result["steps"][0]["circuit"], 1)
        self.assertIn("not solved", " ".join(result["warnings"]).lower())
        self.assertEqual(Experiment.objects.count(), before)
        self.assertFalse(Experiment.objects.filter(title="RC low-pass filter", published=False).exists())

        saved = self.client.post(
            "/api/studio/save/",
            {
                "title": circuit["title"],
                "summary": circuit["summary"],
                "netlist": circuit["netlist"],
                "config": circuit["config"],
                "readings": circuit["readings"],
                "questions": circuit["questions"],
                "source": result["source"],
                "pages": result["pages"],
                "published": False,
            },
            format="json",
        )
        self.assertEqual(saved.status_code, 200, saved.data)
        draft = Experiment.objects.get(pk=saved.data["id"])
        self.assertFalse(draft.published)
        self.assertIsNone(showcase.key_for(draft))
        teacher_detail = self.client.get(f"/api/labs/{draft.pk}/").data
        self.assertIsNone(teacher_detail.get("showcase_key"))
        self.assertEqual(
            [r["metric"] for r in teacher_detail["readings"]],
            ["vpp", "rms", "gain", "phase", "frequency"],
        )
        self.assertEqual(teacher_detail["config"]["steps"][0]["page"], 1)
        self.client.force_authenticate(self.student)
        self.assertEqual(self.client.get(f"/api/labs/{draft.pk}/").status_code, 404)
        self.assertNotIn(draft.pk, [item["id"] for item in self.items()])

        self.client.force_authenticate(self.teacher)
        changed = run_reviewed_upload(
            self.client, "RC-handout.pdf", raw + b"\n% altered version\n"
        )
        self.assertEqual(changed.status_code, 202)
        changed_status = wait_for_job(self.client, changed.data["id"])
        self.assertIn("error", changed_status)
        self.assertIn("No reviewed edition found", changed_status["error"])
        self.assertEqual(Experiment.objects.count(), before + 1)

    @unittest.skipUnless(DIODE_PDF.is_file(), "Private EE315_Exp1.pdf is unavailable")
    def test_reviewed_diode_upload_links_page7_step3_and_saves_as_draft(self):
        self.client.force_authenticate(self.teacher)
        raw = DIODE_PDF.read_bytes()
        before = Experiment.objects.count()
        start = run_reviewed_upload(self.client, "totally-different-name.pdf", raw)
        self.assertEqual(start.status_code, 202)
        status = wait_for_job(self.client, start.data["id"])
        self.assertIn("result", status, status)
        result = status["result"]
        self.assertEqual(len(result["circuits"]), 1)
        circuit = result["circuits"][0]
        self.assertEqual(circuit["page"], 7)
        self.assertEqual(circuit["config"]["waveform"], "triangle")
        self.assertEqual(
            circuit["netlist"], "V1 in 0 0\nD1 in out DRECT\nR1 out 0 1k"
        )
        linked = [s for s in result["steps"] if s.get("circuit") == 1]
        self.assertEqual([s["page"] for s in linked], [7])
        self.assertIn("step 3", linked[0]["title"])
        self.assertTrue(any("step 2" in w and "step 4" in w for w in circuit["warnings"]))
        self.assertEqual(Experiment.objects.count(), before)
        saved = self.client.post(
            "/api/studio/save/",
            {
                "title": circuit["title"],
                "summary": circuit["summary"],
                "netlist": circuit["netlist"],
                "config": circuit["config"],
                "readings": circuit["readings"],
                "questions": circuit["questions"],
                "source": result["source"],
                "pages": result["pages"],
                "published": False,
            },
            format="json",
        )
        self.assertEqual(saved.status_code, 200, saved.data)
        draft = Experiment.objects.get(pk=saved.data["id"])
        self.assertFalse(draft.published)
        self.assertIsNone(showcase.key_for(draft))
        self.assertEqual(draft.config["steps"][0]["page"], 7)
        self.assertEqual(draft.config["steps"][0]["title"], "Part 2 step 3 · Series diode rectifier")

    @unittest.skipUnless(BJT_PDF.is_file(), "Private EE315_Exp3.pdf is unavailable")
    def test_reviewed_bjt_upload_maps_to_dc_not_ripple_and_keeps_review(self):
        self.client.force_authenticate(self.teacher)
        raw = BJT_PDF.read_bytes()
        before = Experiment.objects.count()
        start = run_reviewed_upload(self.client, "RC-handout.pdf", raw)
        self.assertEqual(start.status_code, 202)
        status = wait_for_job(self.client, start.data["id"])
        self.assertIn("result", status, status)
        result = status["result"]
        self.assertEqual(len(result["circuits"]), 1)
        circuit = result["circuits"][0]
        self.assertEqual(circuit["title"], "Voltage-divider bias")
        self.assertEqual(circuit["page"], 1)
        self.assertEqual(circuit["config"]["amplitude"], 0)
        self.assertEqual(
            circuit["netlist"],
            "V1 vcc 0 10\nR1 vcc b 220k\nR2 b 0 51k\nRC vcc out 4.7k\nRE e 0 1k\nQ1 out b e Q300",
        )
        self.assertEqual([r["metric"] for r in circuit["readings"]], ["dc"])
        self.assertEqual([(s["page"], s["circuit"]) for s in result["steps"]], [(1, 1), (2, 1)])
        self.assertEqual(len(circuit["config"]["discussion"]), 5)
        self.assertTrue(any("skipped for grading" in w for w in circuit["warnings"]))
        self.assertIn("not VCE", " ".join(circuit["warnings"]))
        self.assertEqual(Experiment.objects.count(), before)

        saved = self.client.post(
            "/api/studio/save/",
            {
                "title": circuit["title"],
                "summary": circuit["summary"],
                "netlist": circuit["netlist"],
                "config": circuit["config"],
                "readings": circuit["readings"],
                "questions": circuit["questions"],
                "source": result["source"],
                "pages": result["pages"],
                "published": False,
            },
            format="json",
        )
        self.assertEqual(saved.status_code, 200, saved.data)
        draft = Experiment.objects.get(pk=saved.data["id"])
        self.assertFalse(draft.published)
        self.assertIsNone(showcase.key_for(draft))
        self.assertEqual([r["metric"] for r in draft.readings], ["dc"])
        self.assertEqual(draft.readings[0]["unit"], "V")
        self.assertIn("Collector voltage (to ground)", draft.readings[0]["label"])
        self.assertEqual(draft.config["amplitude"], 0)
        self.assertEqual(len(draft.config["discussion"]), 5)
        self.assertEqual([s["page"] for s in draft.config["steps"]], [1, 2])
        self.assertFalse(any("VCE" in q["text"] for q in draft.questions))
        self.assertIsNone(self.client.get(f"/api/labs/{draft.pk}/").data.get("showcase_key"))
        self.client.force_authenticate(self.student)
        self.assertEqual(self.client.get(f"/api/labs/{draft.pk}/").status_code, 404)

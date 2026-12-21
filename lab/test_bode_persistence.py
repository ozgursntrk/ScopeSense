import io
import json
import math

from django.contrib.auth.models import User
from django.core.management import call_command
from rest_framework.test import APITestCase

from .models import BodeStudioSession, Session
from .tests import NET


def _points():
    fc = 1591.5494309189535
    points = []
    for frequency in (160, 500, 1000, 1591.549, 3000, 8000, 12000):
        h = 1.0 / (1.0 + 1j * frequency / fc)
        points.append(
            {
                "frequency_hz": float(frequency),
                "gain_db": 20 * math.log10(abs(h)),
                "phase_deg": math.degrees(math.atan2(h.imag, h.real)),
                "confidence": 0.98,
                "reliable": True,
                "source": f"rc_{frequency}.csv",
                "input_channel": "Input",
                "output_channel": "Output",
                "warnings": [],
            }
        )
    points.append(
        {
            "frequency_hz": 700.0,
            "gain_db": -1.2,
            "phase_deg": -23.0,
            "confidence": 0.95,
            "reliable": True,
            "source": "Manual entry",
            "manual": True,
            "warnings": [],
        }
    )
    return points


class BodePersistenceTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", stdout=io.StringIO())
        cls.teacher = User.objects.get(username="instructor")
        cls.student = User.objects.get(username="student")
        cls.other = User.objects.create_user(username="bode_persist_other", password="Scope471!")

    def setUp(self):
        self.client.force_authenticate(self.teacher)
        self.lab_id = self._create_lab("Persistence Practice RC", "practice")
        self.client.force_authenticate(self.student)

    def _create_lab(self, title, mode="practice"):
        response = self.client.post(
            "/api/studio/save/",
            {
                "title": title,
                "summary": "RC low-pass filter.",
                "netlist": NET,
                "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
                "readings": [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                "questions": [],
                "mode": mode,
                "policy": {"hide_expected": True} if mode == "exam" else {},
                "published": True,
                "confirmed": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data["id"]

    def _state(self, notes="Initial notes"):
        return {
            "points": _points(),
            "input_channel": "Input",
            "output_channel": "Output",
            "circuit_type": "auto",
            "gain_tolerance_db": 1.2,
            "phase_tolerance_deg": 12.0,
            "notes": notes,
            "channel_metadata": [
                {
                    "name": "Input",
                    "label": "Input (mV)",
                    "samples": 375,
                    "time_unit": "ms",
                    "voltage_unit": "mV",
                },
                {"name": "Output", "samples": 375, "time_unit": "ms", "voltage_unit": "V"},
            ],
            "source_files": [
                {"name": "rc_160.csv", "size": 21000, "type": "text/csv"},
                {"name": "rc_1000.csv", "size": 21000, "type": "text/csv"},
            ],
            # These fields must never be persisted:
            "raw_csv": "CSV_RAW_SECRET_SHOULD_NOT_BE_STORED",
            "csv": "CSV_RAW_SECRET_SHOULD_NOT_BE_STORED",
            "theory": {"ac": [[1, 0, 0]]},
            "comparison": {"gain_mae_db": 999},
            "simulation": {"ac": [[1, 0, 0]]},
        }

    def _save(self, state, expected_revision, lab_id=None, **extra):
        return self.client.post(
            f"/api/labs/{lab_id or self.lab_id}/bode-save/",
            {"state": state, "expected_revision": expected_revision, **extra},
            format="json",
        )

    def _load(self, lab_id=None, **extra):
        return self.client.post(
            f"/api/labs/{lab_id or self.lab_id}/bode-load/", extra, format="json"
        )

    def test_save_load_roundtrip_and_provenance_without_raw_csv(self):
        fresh = self._load()
        self.assertEqual(fresh.status_code, 200, fresh.data)
        self.assertFalse(fresh.data["exists"])
        self.assertEqual(fresh.data["revision"], 0)
        self.assertEqual(fresh.data["state"]["points"], [])
        self.assertFalse(fresh.data["theory_hidden"])

        state = self._state()
        saved = self._save(state, 0)
        self.assertEqual(saved.status_code, 200, saved.data)
        self.assertEqual(saved.data["revision"], 1)
        self.assertTrue(saved.data["exists"])
        stored = saved.data["state"]
        self.assertEqual(len(stored["points"]), 8)
        self.assertTrue(any(point.get("manual") for point in stored["points"]))
        self.assertEqual(stored["input_channel"], "Input")
        self.assertEqual(stored["output_channel"], "Output")
        self.assertEqual(stored["notes"], "Initial notes")
        self.assertAlmostEqual(stored["gain_tolerance_db"], 1.2)
        self.assertAlmostEqual(stored["phase_tolerance_deg"], 12.0)
        self.assertEqual(len(stored["source_files"]), 2)
        self.assertEqual(len(stored["channel_metadata"]), 2)
        self.assertFalse(stored["provenance"]["raw_csv_stored"])
        self.assertEqual(stored["provenance"]["manual_point_count"], 1)
        self.assertIsNotNone(stored["experimental"])
        self.assertIsNotNone(stored["experimental"]["cutoff_frequency_hz"])
        db_row = BodeStudioSession.objects.get(user=self.student, experiment_id=self.lab_id)
        serialized = json.dumps(db_row.state)
        self.assertNotIn("CSV_RAW_SECRET_SHOULD_NOT_BE_STORED", serialized)
        self.assertNotIn('"theory"', serialized)
        self.assertNotIn('"comparison"', serialized)
        self.assertNotIn('"simulation"', serialized)
        existing_session = Session.objects.filter(student=self.student, lab_id=self.lab_id).first()
        self.assertTrue(existing_session is None or existing_session.bode == [])

        loaded = self._load()
        self.assertEqual(loaded.status_code, 200, loaded.data)
        self.assertTrue(loaded.data["exists"])
        self.assertEqual(loaded.data["revision"], 1)
        self.assertEqual(loaded.data["state"]["notes"], "Initial notes")
        self.assertEqual(len(loaded.data["state"]["points"]), 8)
        self.assertEqual(loaded.data["context"]["context_key"], "standalone")
        # Stored theory payloads are rejected; theory_hidden is policy-driven.
        self.assertNotIn("theory", loaded.data["state"])
        self.assertNotIn("comparison", loaded.data["state"])

    def test_revision_conflict_detection_and_no_silent_overwrite(self):
        first = self._save(self._state("Revision one"), 0)
        self.assertEqual(first.status_code, 200, first.data)
        second = self._save(self._state("Revision two"), 1)
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(second.data["revision"], 2)

        # A stale tab tries to overwrite revision 1 with different data.
        stale = self._save(self._state("Stale tab changes"), 1)
        self.assertEqual(stale.status_code, 409, stale.data)
        self.assertTrue(stale.data["conflict"])
        self.assertEqual(stale.data["current_revision"], 2)
        self.assertEqual(stale.data["current_state"]["notes"], "Revision two")
        row = BodeStudioSession.objects.get(user=self.student, experiment_id=self.lab_id)
        self.assertEqual(row.revision, 2)
        self.assertEqual(row.state["notes"], "Revision two")

        # Invalid or oversized states fail atomically and preserve revision/data.
        before = json.dumps(row.state, sort_keys=True)
        bad_notes = self._state("x" * 6000)
        self.assertEqual(self._save(bad_notes, 2).status_code, 400)
        bad_points = self._state()
        bad_points["points"] = _points() * 20
        self.assertEqual(self._save(bad_points, 2).status_code, 400)
        bad_confidence = self._state()
        bad_confidence["points"][0]["confidence"] = 2
        self.assertEqual(self._save(bad_confidence, 2).status_code, 400)
        bad_state = self._save(["not", "an", "object"], 2)
        self.assertEqual(bad_state.status_code, 400)
        row.refresh_from_db()
        self.assertEqual(row.revision, 2)
        self.assertEqual(json.dumps(row.state, sort_keys=True), before)

        # Creating a new session with a non-zero expected revision conflicts.
        other_lab = self._create_lab_as_teacher("Conflict fresh lab")
        self.client.force_authenticate(self.student)
        wrong_new = self._save(self._state(), 5, lab_id=other_lab)
        self.assertEqual(wrong_new.status_code, 409)

    def _create_lab_as_teacher(self, title):
        self.client.force_authenticate(self.teacher)
        lab_id = self._create_lab(title, "practice")
        self.client.force_authenticate(self.student)
        return lab_id

    def test_user_experiment_and_legacy_session_isolation(self):
        self.assertEqual(self._save(self._state("Student one private note"), 0).status_code, 200)
        other_lab = self._create_lab_as_teacher("Persistence second experiment")
        self.assertEqual(self._load(lab_id=other_lab).data["exists"], False)
        self.assertEqual(self._save(self._state("Other experiment"), 0, lab_id=other_lab).status_code, 200)
        self.assertEqual(self._load(lab_id=other_lab).data["state"]["notes"], "Other experiment")
        self.assertEqual(self._load().data["state"]["notes"], "Student one private note")

        # Another user sees a fresh session and saves their own independent row.
        self.client.force_authenticate(self.other)
        other_fresh = self._load()
        self.assertEqual(other_fresh.status_code, 200, other_fresh.data)
        self.assertFalse(other_fresh.data["exists"])
        self.assertEqual(other_fresh.data["revision"], 0)
        self.assertEqual(other_fresh.data["state"]["notes"], "")
        saved_other = self._save(self._state("Other user note"), 0)
        self.assertEqual(saved_other.status_code, 200, saved_other.data)
        self.assertEqual(saved_other.data["revision"], 1)
        self.assertEqual(saved_other.data["state"]["notes"], "Other user note")
        self.assertEqual(
            BodeStudioSession.objects.filter(experiment_id=self.lab_id).count(), 2
        )
        self.client.force_authenticate(self.student)
        self.assertEqual(self._load().data["state"]["notes"], "Student one private note")

        # Existing legacy Bode action remains intact and separate.
        legacy = self.client.post(
            f"/api/labs/{self.lab_id}/bode/", {"frequency": 1000, "gain": -1.4}, format="json"
        )
        self.assertEqual(legacy.status_code, 200, legacy.data)
        self.assertEqual(legacy.data, [[1000.0, -1.4]])
        self.assertEqual(self._load().data["state"]["points"][0]["source"], "rc_160.csv")
        self.assertEqual(
            Session.objects.get(student=self.student, lab_id=self.lab_id).bode, [[1000.0, -1.4]]
        )

    def test_assignment_section_isolation(self):
        self.client.force_authenticate(self.teacher)
        created = self.client.post(
            "/api/assignments/create/",
            {
                "title": "Persistence Assignment",
                "mode": "practice",
                "policy": {},
                "sections": [
                    {
                        "title": "Section A",
                        "netlist": NET,
                        "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
                        "readings": [{"metric": "vpp", "label": "Output", "tolerance": 5}],
                    },
                    {
                        "title": "Section B",
                        "netlist": NET,
                        "config": {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 1},
                        "readings": [{"metric": "gain", "label": "Gain", "tolerance": 5}],
                    },
                ],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 200, created.data)
        aid = created.data["id"]
        for section in created.data["sections"]:
            self.client.post(
                f"/api/assignments/{aid}/section-approve/",
                {"section_id": section["id"], "approved": True},
                format="json",
            )
        self.client.post(f"/api/assignments/{aid}/publish/", {}, format="json")

        self.client.force_authenticate(self.student)
        detail_a = self.client.get(f"/api/assignments/{aid}/").data
        section_a = detail_a["active_section"]
        exp_a = section_a["id"]
        with_a = self._save(self._state("Section A note"), 0, lab_id=exp_a, assignment_id=aid, section_id=section_a["section_id"])
        self.assertEqual(with_a.status_code, 200, with_a.data)
        self.assertEqual(with_a.data["context"]["assignment_id"], aid)
        self.assertEqual(with_a.data["context"]["section_id"], section_a["section_id"])
        self.assertTrue(with_a.data["context"]["context_key"].startswith("a"))

        detail_b = self.client.get(
            f"/api/assignments/{aid}/section/{detail_a['sections'][1]['id']}/"
        ).data
        section_b = detail_b["active_section"]
        exp_b = section_b["id"]
        self.assertNotEqual(exp_a, exp_b)
        loaded_b = self._load(lab_id=exp_b, assignment_id=aid, section_id=section_b["section_id"])
        self.assertFalse(loaded_b.data["exists"])
        self.assertEqual(loaded_b.data["state"]["notes"], "")
        saved_b = self._save(self._state("Section B note"), 0, lab_id=exp_b, assignment_id=aid, section_id=section_b["section_id"])
        self.assertEqual(saved_b.status_code, 200, saved_b.data)

        loaded_a = self._load(lab_id=exp_a, assignment_id=aid, section_id=section_a["section_id"])
        self.assertEqual(loaded_a.data["state"]["notes"], "Section A note")
        loaded_b_again = self._load(lab_id=exp_b, assignment_id=aid, section_id=section_b["section_id"])
        self.assertEqual(loaded_b_again.data["state"]["notes"], "Section B note")

        # Mismatched assignment/section context is rejected.
        bad_context = self._load(lab_id=exp_a, assignment_id=aid, section_id=section_b["section_id"])
        self.assertEqual(bad_context.status_code, 400)
        bad_save = self._save(self._state(), 1, lab_id=exp_a, assignment_id=999999)
        self.assertEqual(bad_save.status_code, 400)

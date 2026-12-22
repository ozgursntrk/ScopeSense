"""The exam builder: new values, simulated answers, and practice that stays open."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from rest_framework.test import APITestCase

from . import exams
from .experiment_cases import target
from .models import Experiment, LabAssignment
from .tutor import brains
from .tutor.world import World


class ExamBuilderTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", verbosity=0)
        call_command("manuals", verbosity=0)
        cls.teacher, cls.student = User.objects.get(username="instructor"), User.objects.get(username="student")

    def setUp(self):
        self.client.force_authenticate(self.teacher)
        quiet = patch.object(brains, "BRAINS", [])
        quiet.start()
        self.addCleanup(quiet.stop)

    def post(self, action, **body):
        return self.client.post(f"/api/teach/exam/{action}/", body, format="json")

    def pk(self, title):
        return next(c["id"] for lab in exams.menu(self.teacher) for c in lab["circuits"] if c["title"] == title)

    def student_view(self):
        self.client.force_authenticate(self.student)
        return self.client.get("/api/tutor/").json()

    def test_the_list_holds_every_practice_circuit_once_and_no_exam(self):
        labs = self.client.get("/api/teach/exam/").json()["labs"]
        titles = [c["title"] for lab in labs for c in lab["circuits"]]
        self.assertGreaterEqual(len(titles), 30)
        self.assertNotIn("High-pass filter", titles)
        self.assertEqual(len({c["id"] for lab in labs for c in lab["circuits"]}), len(titles))

    def test_new_values_change_labels_and_answers(self):
        r = self.post("preview", id=self.pk("Zener regulator"), values={"rl": 2200, "r1": 180}).json()
        self.assertEqual(r["expected"][0]["label"], "Output average, RL = 2.2 kΩ")
        self.assertEqual(r["expected"][2]["label"], "Output average, RL = 330 Ω")
        self.assertFalse(r["same"])
        self.assertIn(["R1", ["c", "out"], "180", 180.0], r["card"]["elements"])
        self.assertIsNone(r["card"]["sim"])

    def test_a_title_follows_its_part(self):
        r = self.post("preview", id=self.pk("Bridge with a 22 µF capacitor"), values={"c1": 47e-6}).json()
        self.assertEqual(r["title"], "Bridge with a 47 µF capacitor")

    def test_shuffled_values_are_standard_and_move_an_answer(self):
        for title in ("NMOS inverter", "Current mirror", "Common-emitter amplifier", "Zener regulator"):
            with self.subTest(title):
                pk = self.pk(title)
                old = [e["value"] for e in exams.preview(self.teacher, pk, {})["expected"]]
                got = exams.shuffle(self.teacher, pk, seed=7)
                self.assertTrue(any(abs(e["value"] - o) > 0.1 * abs(o) for e, o in zip(got["expected"], old, strict=True)))
                for p in got["parts"]:
                    self.assertTrue(p["low"] <= p["value"] <= p["high"])

    def test_a_built_exam_keeps_practice_open_and_shows_no_answers(self):
        pk = self.pk("NMOS inverter")
        values = {p["id"]: p["value"] for p in exams.shuffle(self.teacher, pk, seed=1)["parts"]}
        made = self.post("create", title="Spring exam", attempts=2, hints=1, circuits=[{"id": pk, "values": values}])
        self.assertEqual(made.status_code, 200, made.json())
        self.assertEqual(made.json()["mode"], "exam")
        home = self.student_view()
        exam = next(x for x in home["labs"] if x["title"] == "Spring exam")
        self.assertEqual(exam["policy"]["max_attempts"], 2)
        self.assertIsNone(exam["circuits"][0]["key"])
        self.assertTrue(World(self.student).code("5.1").key)  # practice on the same circuit is still open
        lab = Experiment.objects.order_by("-pk").first()
        shown = self.client.get(f"/api/labs/{lab.pk}/").content.decode()
        self.assertNotIn(str(target(lab.simulation, lab.readings[1]))[:6], shown)
        drawing = self.client.get(f"/api/tutor/drawing/{lab.pk}/").json()
        self.assertIsNone(drawing["sim"])
        self.assertIn("Generator:", drawing["generator"])
        saved = self.client.post(f"/api/labs/{lab.pk}/measure/", {"idx": 0, "value": "3"}, format="json").json()
        self.assertEqual(saved["status"], "recorded")

    def test_the_same_values_close_the_practice_circuit(self):
        self.post("create", title="Same", attempts=3, hints=1, circuits=[{"id": self.pk("Comparator"), "values": {}}])
        self.assertIsNone(World(self.student).code("8.1"))

    def test_the_answers_of_the_exam_are_simulated_here(self):
        pk = self.pk("Drain current through RS")
        self.post("create", title="Exam", circuits=[{"id": pk, "values": {"rs": 1000}}])
        lab = Experiment.objects.order_by("-pk").first()
        self.assertIn("RS out 0 1000", lab.netlist)
        self.assertEqual(lab.questions, [])  # their answers belong to the old values
        self.assertAlmostEqual(target(lab.simulation, lab.readings[1]), 2.2, delta=0.2)

    def test_mistakes_get_a_clear_answer(self):
        pk = self.pk("Comparator")
        for body, words in (
            ({"title": "", "circuits": [{"id": pk}]}, "title"),
            ({"title": "X", "circuits": []}, "Choose"),
            ({"title": "X", "circuits": [{"id": pk}, {"id": pk}]}, "twice"),
            ({"title": "X", "circuits": [{"id": 99999}]}, "from the list"),
            ({"title": "X", "circuits": [{"id": pk, "values": {"ri3": 9e9}}]}, "must be between"),
            ({"title": "X", "circuits": [{"id": pk, "values": {"r99": 5}}]}, "no part"),
        ):
            with self.subTest(words):
                r = self.post("create", **body)
                self.assertEqual(r.status_code, 400)
                self.assertIn(words, r.json()["detail"])
        self.assertFalse(LabAssignment.objects.filter(title="X").exists())

    def test_an_unused_exam_can_be_deleted_and_a_used_one_can_not(self):
        body = {"title": "Oops", "circuits": [{"id": self.pk("Comparator"), "values": {"ri3": 2000}}]}
        made = self.post("create", **body).json()
        self.assertTrue(made["built"])
        self.assertEqual(self.client.post(f"/api/teach/{made['id']}/remove/", {}, format="json").json(), {"removed": made["id"]})
        self.assertFalse(LabAssignment.objects.filter(title="Oops").exists())
        made = self.post("create", **body).json()
        lab = Experiment.objects.order_by("-pk").first()
        self.client.force_authenticate(self.student)
        self.client.post(f"/api/labs/{lab.pk}/measure/", {"idx": 0, "value": "3"}, format="json")
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self.client.post(f"/api/teach/{made['id']}/remove/", {}, format="json").status_code, 400)
        mock = LabAssignment.objects.get(config__import_key="manual:mock-exam-2")
        self.assertEqual(self.client.post(f"/api/teach/{mock.pk}/remove/", {}, format="json").status_code, 400)

    def test_one_sentence_picks_circuits_without_a_model(self):
        r = self.post("propose", text="two circuits, a zener regulator and an op-amp").json()
        titles = {c["id"]: c["title"] for lab in exams.menu(self.teacher) for c in lab["circuits"]}
        self.assertEqual(len(r["circuits"]), 2)
        self.assertIn("Zener regulator", [titles[i] for i in r["circuits"]])
        mixed = self.post("propose", text="two circuits, a zener regulator and a mosfet").json()
        self.assertEqual([titles[i] for i in mixed["circuits"]][0], "Zener regulator")
        self.assertRegex(titles[mixed["circuits"][1]], "NMOS|MOSFET")
        self.assertEqual(mixed["title"], "Zener and MOSFET exam")
        self.assertEqual(self.post("propose", text="").status_code, 400)

    def test_a_model_can_only_choose_from_the_list(self):
        pk = self.pk("Comparator")
        answer = {"circuits": [pk, 99999, pk], "title": "Op-amps", "attempts": 90, "hints": 1, "why": "One comparator."}
        with patch.object(brains, "first", return_value=(answer, "Gemini")):
            r = self.post("propose", text="something with op-amps").json()
        self.assertEqual((r["circuits"], r["attempts"], r["source"]), ([pk], 20, "Gemini"))

    def test_students_have_no_exam_builder(self):
        self.client.force_authenticate(self.student)
        self.assertEqual(self.client.get("/api/teach/exam/").status_code, 403)
        self.assertEqual(self.post("shuffle", id=1).status_code, 403)

    def test_a_new_edition_of_the_mock_exam_replaces_the_old_one(self):
        from . import manuals

        LabAssignment.objects.filter(config__import_key="manual:mock-exam-2").delete()
        old = LabAssignment.objects.create(author=self.teacher, title="Old mock", mode="exam", published=True, config={"import_key": "manual:mock-exam"})
        self.assertTrue(manuals.place(self.teacher, manuals.MOCK_EXAM))
        old.refresh_from_db()
        self.assertTrue(old.archived)
        new = LabAssignment.objects.get(config__import_key="manual:mock-exam-2")
        self.assertEqual((new.config["revision_of"], new.sections.count()), (old.pk, 4))

"""Study: written sessions checked against ngspice, and plans from a model that are checked the same way."""

import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from rest_framework.test import APITestCase

from .models import Experiment, Session, StudyNote
from .tutor import agent, brains, course, guess, oral, studies, study
from .tutor.circuits import CIRCUITS
from .tutor.world import World


class StudyCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", verbosity=0)
        call_command("manuals", verbosity=0)
        cls.student = User.objects.get(username="student")

    def setUp(self):
        self.client.force_authenticate(self.student)
        quiet = patch.object(brains, "BRAINS", [])
        quiet.start()
        self.addCleanup(quiet.stop)
        self.world = World(self.student)

    def key(self, code):
        return self.world.code(code).key

    def study(self, key, **body):
        return self.client.post(f"/api/tutor/{key}/study/", body, format="json")

    def wrong(self, key, row, value):
        pk = self.world.at(key).lab.pk
        self.assertEqual(self.client.post(f"/api/labs/{pk}/measure/", {"idx": row, "value": value}, format="json").status_code, 200)


class WrittenSessionTests(StudyCase):
    """What a teacher would check with a calculator."""

    def places(self):
        for p in self.world.places:
            if p.key:
                yield p, self.world.circuit(p)

    def test_every_circuit_of_the_course_has_a_session(self):
        for p, circuit in self.places():
            with self.subTest(p.title):
                plan = study.written(circuit, p.lab)
                self.assertTrue(plan and plan["predict"] and plan["explain"])

    def test_the_answer_to_every_question_comes_out_of_ngspice(self):
        for p, circuit in self.places():
            a = study.written(circuit, p.lab)["alone"]
            if a is None:
                continue
            with self.subTest(p.title):
                truth, unit = study._truth(circuit, p.lab, a), 1e-3 if a["unit"] == "mA" else 1
                said = [n for n, _ in agent._spoken(a["how"])]
                self.assertTrue(any(abs(n - abs(truth) * unit) <= a["tol"] / 100 * abs(truth) * unit for n in said), (truth, said))
                asked = [n for n, _ in agent._spoken(a["ask"])]
                self.assertFalse(any(abs(n - abs(truth) * unit) <= 0.01 * abs(truth) * unit for n in asked), "The question gives the answer away.")

    def test_a_prediction_is_worth_drawing(self):
        for p, circuit in self.places():
            q = study.written(circuit, p.lab)["predict"]
            with self.subTest(p.title):
                self.assertEqual({k: circuit.settings(q["set"])[k] for k in q["set"]}, q["set"], "A value is out of its range.")
                if not q.get("choices"):
                    self.assertTrue(guess.differs(guess.signals(circuit, {})[2], guess.signals(circuit, q["set"])[2]))

    def test_the_model_answer_contains_every_idea_we_listen_for(self):
        for p, circuit in self.places():
            q = study.written(circuit, p.lab)["explain"]
            with self.subTest(p.title):
                self.assertEqual(len(oral._by_words(q, q["model"])), len(q["ideas"]))

    def test_lessons_only_touch_what_is_there(self):
        for p, circuit in self.places():
            if p.key in CIRCUITS:
                continue
            for step in studies.lesson(p.lab.title):
                with self.subTest(p.title, step=step["id"]):
                    for a in step["do"]:
                        self.assertIn(a.get("point", "out"), {*circuit.parts, "in", "out"})
                        self.assertEqual({k: circuit.settings(a.get("set"))[k] for k in a.get("set", {})}, a.get("set", {}))
                    if step["ask"]:
                        self.assertLess(step["ask"]["right"], len(step["ask"]["choices"]))
                    self.assertLessEqual(len(step["say"].split()), 32)

    def test_numbers_in_a_lesson_are_the_numbers_on_screen(self):
        spoken = {"NMOS inverter transfer": ("more", "output_low", 1.0, 0.35), "Bypassed amplifier design": ("slow", "gain_times", 19, 0.05),
                  "Closed-loop gain and bandwidth": ("less", "gain_times", 11, 0.02), "Twice the capacitor": ("one", "output_vpp", 4, 0.06),
                  "Miller capacitance and bandwidth": ("fast", "gain_times", 3, 0.1), "Common-collector amplifier": ("low", "gain_times", 0.2, 0.1)}  # fmt: skip
        for p, circuit in self.places():
            if p.lab.title not in spoken:
                continue
            until, fact, said, slack = spoken[p.lab.title]
            now = {}
            for step in studies.lesson(p.lab.title):
                for a in step["do"]:
                    now = {} if a.get("reset") else {**now, **a.get("set", {})}
                if step["id"] == until:
                    break
            with self.subTest(p.title):
                self.assertAlmostEqual(circuit.run(now)["facts"][fact], said, delta=slack * said)

    def test_changed_part_values_switch_the_written_session_off(self):
        lab = Experiment.objects.filter(title="Zener regulator").first()
        self.assertTrue(studies.as_written(lab))
        lab.netlist = lab.netlist.replace("220", "330")
        self.assertFalse(studies.as_written(lab))
        plan = study.base(course.LabCircuit(lab), lab)
        self.assertIsNone(plan["alone"])
        self.assertIn("twice as big", plan["predict"]["ask"])


class SessionTests(StudyCase):
    def test_a_session_starts_with_the_students_own_mistake(self):
        key = self.key("2.4")
        self.wrong(key, 1, "0.19")
        r = self.study(key).json()
        self.assertEqual([s["id"] for s in r["steps"]], ["mistake", "predict", "explain", "alone"])
        self.assertEqual(r["steps"][0]["row"], 1)
        self.assertIn("half of the swing", r["steps"][0]["ask"])

    def test_answers_never_travel_in_the_open(self):
        key = self.key("2.4")
        r = self.study(key).json()
        token, shown = r.pop("token"), json.dumps(r)
        for secret in ("divider is left", "8.85", "Nothing is left for the zener", '"fact"', '"model"'):
            self.assertNotIn(secret, shown)
        self.assertNotIn("model", token)

    def test_predict_explain_and_alone_are_judged(self):
        key = self.key("2.4")
        r = self.study(key).json()
        circuit, token = self.world.circuit(self.world.at(key)), r["token"]
        real = guess.signals(circuit, {"rl": 100})[2].tolist()
        right = self.study(key, token=token, points=real).json()
        self.assertTrue(right["good"])
        self.assertFalse(self.study(key, token=token, points=r["steps"][0]["before"]).json()["good"])
        half = self.study(key, token=token, text="the load takes all the current that the resistor can give").json()
        self.assertEqual([i["heard"] for i in half["ideas"]], [True, False])
        self.assertEqual(self.study(key, token=token, value="8.8").json()["title"], "Right.")
        off = self.study(key, token=token, value="0.0088", tries=0).json()
        self.assertFalse(off["done"])
        self.assertIn("thousand times too small", off["say"])
        self.assertTrue(self.study(key, token=token, value="3", tries=1).json()["done"])

    def test_a_steady_circuit_asks_with_choices(self):
        key = self.key("3.1")
        r = self.study(key).json()
        step = next(s for s in r["steps"] if s["id"] == "predict")
        self.assertEqual(len(step["choices"]), 3)
        self.assertTrue(self.study(key, token=r["token"], pick=0).json()["good"])
        self.assertFalse(self.study(key, token=r["token"], pick=1).json()["good"])
        self.assertEqual(self.study(key, token=r["token"], pick=7).status_code, 400)

    def test_a_token_only_opens_its_own_circuit(self):
        r = self.study(self.key("2.4")).json()
        self.assertEqual(self.study(self.key("2.3"), token=r["token"], value="1").status_code, 400)
        self.assertEqual(self.study(self.key("2.4"), token="abc", value="1").status_code, 400)

    def test_the_tutor_remembers_the_missing_idea(self):
        key = self.key("5.1")
        done = {"predict": True, "explain": False, "alone": True, "missing": "below the threshold no current flows"}
        r = self.study(key, done=done).json()
        self.assertIn("below the threshold", r["say"])
        self.assertNotEqual(r["next"]["key"], key)
        self.assertEqual(StudyNote.objects.get().log[-1]["alone"], True)
        self.assertIn("below the threshold", self.study(key).json()["why"])
        again = next(s for s in World(self.student).sessions_to_study() if s["key"] == key)
        self.assertEqual(again["kind"], "again")
        self.study(key, done={"explain": True})
        self.assertEqual(StudyNote.objects.get().missing, "")

    def test_home_suggests_what_went_wrong_first(self):
        key = self.key("2.4")
        self.wrong(key, 1, "0.19")
        first, *rest = self.client.get("/api/tutor/").json()["study"]
        self.assertEqual((first["key"], first["kind"]), (key, "fix"))
        self.assertIn("0.19", first["why"])
        self.assertEqual({s["kind"] for s in rest}, {"new"})

    def test_study_leaves_grades_alone(self):
        key = self.key("5.1")
        self.study(key, done={"predict": False, "alone": False})
        self.assertFalse(Session.objects.filter(student=self.student, entries__isnull=False).exists())

    def test_the_lesson_of_a_course_circuit_plays(self):
        steps = self.client.post(f"/api/tutor/{self.key('5.1')}/lesson/", {}, format="json").json()["steps"]
        self.assertGreaterEqual(len(steps), 5)
        self.assertTrue(any(s["ask"] for s in steps))


class PlannedSessionTests(StudyCase):
    """A model may write the questions. ngspice still decides what is true."""

    def plan(self, **parts):
        good = {
            "why": "You mixed up the swing and its half, so we practice reading the ripple.",
            "predict": {"run": "r1", "ask": "RL is 300 ohms now. Draw the output.", "because": "The load takes the current that the zener needs."},
            "explain": {"q": "Why does a heavier load make the ripple bigger?", "model": "The zener runs out of current, so nothing holds the output any more.",
                        "ideas": [{"label": "the zener gets no current", "words": ["no current", "runs out"]}, {"label": "nothing holds the output", "words": ["holds", "lets go"]}]},
            "alone": {"run": "r1", "fact": "current_in_rl_ma", "ask": "RL is 300 ohms and the output averages 3.5 volts. What current flows through it, in milliamps?", "how": "3.5 volts divided by 300 ohms is 11.8 milliamps."},
        }  # fmt: skip
        return {**good, **parts}

    def deep(self, answer):
        with patch.object(brains, "first", return_value=(answer, "Gemini")):
            return self.study(self.key("2.4"), deep=True).json()

    def setUp(self):
        super().setUp()
        circuit = self.world.circuit(self.world.code("2.4"))
        change, words = study.runs(circuit)["r1"]
        self.assertEqual(change, {"rl": 300})
        self.assertIn("instead of", words)
        self.facts = circuit.run(change)["facts"]

    def test_a_good_plan_replaces_the_written_questions(self):
        r = self.deep(self.plan())
        self.assertEqual(r["source"], "Gemini")
        self.assertEqual([s["ask"] for s in r["steps"]][0], "RL is 300 ohms now. Draw the output.")
        self.assertIn("ripple", r["why"])
        value = self.facts["current_in_rl_ma"]
        self.assertTrue(self.study(self.key("2.4"), token=r["token"], value=str(value)).json()["good"])

    def test_a_wrong_number_or_an_unknown_run_falls_back_to_the_written_question(self):
        written = studies.STUDIES["Zener regulator"]
        r = self.deep(self.plan(alone={"run": "r1", "fact": "current_in_rl_ma", "ask": "What current flows through RL?", "how": "It is 47 milliamps."}, predict={"run": "r99", "ask": "Draw it.", "because": "Because."}))
        asks = {s["id"]: s["ask"] for s in r["steps"]}
        self.assertEqual(asks["alone"], written["alone"]["ask"])
        self.assertEqual(asks["predict"], written["predict"]["ask"])
        self.assertEqual(asks["explain"], "Why does a heavier load make the ripple bigger?")

    def test_a_question_that_gives_its_answer_away_is_dropped(self):
        truth = self.facts["current_in_rl_ma"]
        r = self.deep(self.plan(alone={"run": "r1", "fact": "current_in_rl_ma", "ask": f"RL is 300 ohms and takes {truth} milliamps. What is the current in milliamps?", "how": f"It is {truth} milliamps."}))
        self.assertNotIn(str(truth), next(s["ask"] for s in r["steps"] if s["id"] == "alone"))

    def test_the_usual_spelling_of_kilohms_counts(self):
        self.assertEqual(list(agent._spoken("RD is 2.04 kilohms and RG is 1 megohm")), [(2040.0, True), (1e6, True)])
        self.assertEqual(list(agent._spoken("4.7 kiloohms, 330 ohms")), [(4700.0, True), (330.0, True)])

    def test_an_invented_number_in_the_reason_is_not_said(self):
        self.assertEqual(self.deep(self.plan(why="You typed 88 volts yesterday, so we practice that again."))["why"], "")

    def test_every_circuit_can_ask_for_a_plan(self):
        for p in self.world.places:
            if p.key:
                with self.subTest(p.title), patch.object(brains, "first", return_value=(None, "")) as asked:
                    self.assertEqual(self.study(p.key, deep=True).json(), {"steps": []})
                    self.assertIn('"runs"', asked.call_args.args[1])

    def test_nonsense_or_silence_keeps_the_written_session(self):
        for answer in (None, {}, {"predict": 3, "explain": [], "alone": None}, {"why": "x", "predict": {}, "explain": {"q": "?"}, "alone": {}}):
            with self.subTest(answer=answer):
                self.assertEqual(self.deep(answer), {"steps": []})

    def test_the_tutor_knows_the_teachers_notes_and_what_each_part_does(self):
        place = self.world.code("5.3")
        brief = study.known(self.world.circuit(place), place)
        self.assertIn("lifts the source", brief["teacher_notes"])
        bigger = next(v for k, v in brief["a_change_does"].items() if k.startswith("RD 3.75 kΩ"))
        self.assertIn("gain_times 1.5 (was 2.99)", bigger)

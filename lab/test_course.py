"""The whole lab course in the student app: every circuit, both modes, typed readings and the instructor's switch."""

import json
import re
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from . import manuals, showcase
from .catalog import LIBRARY
from .experiment_cases import run_variants, target
from .models import Experiment, LabAssignment, Measurement
from .spice import SpiceRunner, compare
from .tutor import agent, brains, course, evidence, scope, why
from .tutor.circuits import CIRCUITS
from .tutor.tools import Context

EXAM = manuals.MOCK_EXAM


def record(item, lab, pk=1):
    """One circuit of the manuals as an unsaved, simulated lab record."""
    data = manuals.content(item, lab)
    sim = SpiceRunner().run(data["netlist"], data["config"])
    sim["variants"] = run_variants(data["netlist"], data["config"], data["config"].get("variants", []))
    return Experiment(pk=pk, simulation=sim, **data)


def everything():
    for lab in [*manuals.LABS, EXAM]:
        for n, item in enumerate(lab["circuits"], 1):
            yield f"{lab['id']}.{n} {item['title']}", item, lab


class ManualTests(SimpleTestCase):
    """The numbers students are checked against. By hand first, then ngspice."""

    def expected(self, lab_id, n):
        lab = next(x for x in [*manuals.LABS, EXAM] if x["id"] == lab_id)
        r = record(lab["circuits"][n - 1], lab)
        return [target(r.simulation, f) for f in r.readings]

    def test_the_three_first_manuals_are_complete(self):
        self.assertEqual([len(lab["circuits"]) for lab in manuals.LABS], [4, 4, 4, 3, 3, 2, 2, 3])

    def test_expected_values_agree_with_hand_calculation(self):
        by_hand = {
            ("ee315-1", 1): [2, 1, 2**0.5, 1000],
            ("ee315-2", 1): [7.6, 2 / 3.1416 * 9 - 1.1, None, None, None, None],
            ("ee315-3", 1): [10 - 270 * 0.00926],
            ("ee315-3", 4): [10, 5, 1000],
            ("ee315-5", 2): [6.2, None],
            ("ee315-7", 1): [-1500 * 0.00452, -750 * 0.00452, -2200 * 0.00452],
            ("ee315-8", 1): [24, None],
            ("ee315-8", 3): [2, 1, 500],
            ("mock-exam-2", 1): [4 / (1 + 1.0261**2) ** 0.5, None, 45.7],
        }
        for (lab, n), wanted in by_hand.items():
            for got, hand in zip(self.expected(lab, n), wanted, strict=True):
                with self.subTest(lab=lab, circuit=n, hand=hand):
                    if hand is not None:
                        self.assertAlmostEqual(got, hand, delta=0.05 * abs(hand) + 0.01)

    def test_prelab_solutions_reach_their_own_answer(self):
        """The answer key says a number. The written solution must end at the same one."""
        for name, item, _ in everything():
            for question in item.get("questions", []):
                with self.subTest(circuit=name, question=question["text"]):
                    found = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", question["solution"])]
                    sizes = [question["answer"] * k for k in (1, 1e3, 1e6, 1e-3, 1e9)]
                    self.assertTrue(any(abs(f - s) <= 0.02 * abs(s) for f in found for s in sizes), question["solution"])
                    self.assertEqual(compare(question["answer"], question["answer"], 3)["status"], "inside")

    def test_every_circuit_has_a_drawing_and_an_explanation(self):
        code = (Path(__file__).parent / "static/bench/drawings.js").read_text(encoding="utf-8")
        library = [(i["title"], {"title": i["title"], "library": k, "page": 1, "figure": ""}, manuals.LABS[0]) for k, i in LIBRARY.items()]
        for name, item, lab in [*everything(), *library]:
            r = Experiment(pk=1, simulation={}, **manuals.content(item, lab))
            if showcase.BENCH_KEYS and any(showcase.matches_identity(r, s) for s in showcase._SPECS.values()):
                continue
            with self.subTest(circuit=name):
                c = course.LabCircuit(r)
                plan = "|".join(" ".join([n, *pins]) for n, pins, *_ in c.describe()["elements"])
                self.assertIn(f"'{plan}'", code)
                if lab is not EXAM:
                    self.assertTrue(c.why[0], "no explanation")


class LabCircuitTests(SimpleTestCase):
    """What the tutor can do with a circuit nobody prepared by hand."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.circuits = {n: course.LabCircuit(record(i, lab)) for n, i, lab in everything() if "library" not in i}

    def setUp(self):
        patcher = patch.object(brains, "BRAINS", [])
        patcher.start()
        self.addCleanup(patcher.stop)

    def ask(self, name, text):
        c = next(c for n, c in self.circuits.items() if name in n)
        return agent.answer(Context(circuit=c, values=c.settings(), question=text))

    def test_every_slider_runs_from_end_to_end(self):
        for name, c in self.circuits.items():
            for p in c.params:
                for value in (p.low, p.high):
                    with self.subTest(circuit=name, slider=p.label, value=value):
                        r = c.run({p.id: value})
                        self.assertEqual(len(r["out"]), 256)
                        self.assertEqual(set(r["nodes"]), {q for _, pins, _ in c.rows for q in pins} - {"0"})

    def test_the_scope_can_be_set_up_and_read_everywhere(self):
        for name, c in self.circuits.items():
            if not scope.works(c):
                continue
            with self.subTest(circuit=name):
                self.assertEqual(scope.look(c, scope.waves(c, {}), scope.tidy(c, scope.waves(c, {}))), [])
                plan = scope.measure(c, {}, scope.state(), "output")
                self.assertAlmostEqual(plan["result"]["value"], c.run()["facts"]["output_vpp"], delta=0.03 * plan["result"]["value"])
                scope.measure(c, {}, scope.state(), "period")
                self.assertEqual(len(scope.deal(c, {}, 2)["rounds"]), 3)

    def test_a_floating_source_keeps_channel_one_empty(self):
        c = next(c for n, c in self.circuits.items() if "Zener" in n)
        self.assertIsNone(scope.waves(c, {})["1"])

    def test_orders_and_questions_without_a_model(self):
        r = self.ask("Zener", "double RL")
        self.assertEqual(r["actions"][-1], {"set": {"rl": 2400.0}})
        self.assertNotIn("1.2", r["say"])  # the old load must not be named any more
        self.assertIn("zener", self.ask("Zener", "why?")["say"])
        self.assertEqual(self.ask("Zener", "I measured 4.6 volts")["actions"], [{"mode": "measure"}])
        self.assertIn("fixed", self.ask("Zener", "set the frequency to 2 kHz")["say"])
        self.assertIn({"lesson": True}, self.ask("Zener", "teach me")["actions"])
        self.assertIn({"mode": "study", "step": "explain"}, self.ask("Zener", "quiz me")["actions"])
        self.assertIn({"mode": "study", "step": "predict"}, self.ask("Zener", "let me draw a guess")["actions"])
        self.assertEqual(self.ask("Emitter-stabilized", "measure the output")["actions"], [{"mode": "measure"}])
        self.assertIn("7.41", self.ask("Emitter-stabilized", "what is the output")["say"])

    def test_the_model_is_not_offered_tools_that_do_not_work_here(self):
        c = next(c for n, c in self.circuits.items() if "Zener" in n)
        offered = " ".join(t.name for t in agent._tools(Context(circuit=c, values=c.settings())))
        self.assertNotIn("find_the_fault", offered)
        self.assertNotIn("hand_signal", offered)  # a capacitor remembers, so a hand can't be the signal
        self.assertIn("change_part", offered)


class MeaningTests(SimpleTestCase):
    """A wrong reading should tell the student what it probably is."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        lab = {x["id"]: x for x in manuals.LABS}
        cls.zener = record(lab["ee315-2"]["circuits"][3], lab["ee315-2"])
        cls.bias = record(lab["ee315-3"]["circuits"][1], lab["ee315-3"])
        cls.amp = record(lab["ee315-4"]["circuits"][0], lab["ee315-4"])
        cls.square = record(lab["ee315-1"]["circuits"][0], lab["ee315-1"])

    def test_the_usual_mixups(self):
        for lab, index, typed, words in (
            (self.zener, 1, "0.19", "half of the swing"),
            (self.zener, 0, "46.5", "ten times"),
            (self.zener, 0, "4650", "thousand times"),
            (self.zener, 2, "9.9", "Too high"),
            (self.bias, 0, "3.85", "across the transistor"),
            (self.bias, 0, "1.74", "point b"),
            (self.amp, 0, "2.255", "decibels"),
            (self.amp, 0, "-7.06", "wrong sign"),
            (self.square, 2, "1", "half of the swing"),
            (self.square, 3, "1", "period"),
        ):
            with self.subTest(typed=typed):
                r = evidence.meaning(lab, index, typed)
                self.assertFalse(r["fits"])
                self.assertIn(words, r["say"])

    def test_a_right_reading_gets_no_lecture(self):
        for lab in (self.zener, self.bias, self.amp, self.square):
            for i, f in enumerate(lab.readings):
                self.assertTrue(evidence.meaning(lab, i, str(target(lab.simulation, f)))["fits"])

    def test_every_sentence_can_be_recorded(self):
        lines = evidence.spoken_lines()
        for lab, index, typed in ((self.zener, 1, "0.19"), (self.bias, 0, "3.85"), (self.amp, 0, "2.255"), (self.square, 2, "1")):
            self.assertIn(evidence.meaning(lab, index, typed)["say"], lines.values())
        self.assertTrue(why.spoken_lines())


class CourseTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", verbosity=0)
        with patch("sys.stdout"):
            call_command("manuals")
        cls.student = User.objects.get(username="student")
        cls.teacher = User.objects.get(username="instructor")

    def setUp(self):
        patcher = patch.object(brains, "BRAINS", [])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client.force_authenticate(self.student)

    def home(self):
        return self.client.get("/api/tutor/").json()["labs"]

    def lab(self, number):
        return next(x for x in self.home() if x["number"] == number)

    def post(self, path, **body):
        return self.client.post(f"/api/{path}/", body, format="json")

    def as_teacher(self, path, **body):
        self.client.force_authenticate(self.teacher)
        r = self.post(path, **body)
        self.client.force_authenticate(self.student)
        return r

    def test_the_first_screen_has_every_lab_and_both_modes(self):
        labs = self.home()
        self.assertEqual([x["number"] for x in labs if x["number"].startswith("Exp")], [f"Experiment {n}" for n in range(1, 9)])
        practice = [c for x in labs if x["mode"] == "practice" for c in x["circuits"]]
        self.assertEqual(len(practice), 33)
        self.assertEqual({c["key"] for c in practice if c["taught"]}, set(CIRCUITS))
        self.assertTrue(all(c["key"] and len(c["preview"]["out"]) == 64 for c in practice))
        self.assertEqual([x["title"] for x in labs if x["mode"] == "exam"], [EXAM["title"]])

    def test_a_question_is_not_taken_for_an_order(self):
        zener = next(c["key"] for x in self.home() for c in x["circuits"] if c["title"] == "Zener regulator")
        for question in (
            "In one sentence, why would a real zener get hot if I remove the load?",
            "Why is my reading lower than the expected one?",
            "Why does the scope show noise?",
            "What should I write in my report about this?",
            "Could I use a bigger capacitor instead of the zener?",
        ):
            with self.subTest(text=question, settings={}):
                r = self.post(f"tutor/{zener}/ask", text=question, settings={}).json()
                self.assertFalse(any({"mode", "set", "untaught"} & set(a) for a in r["actions"]), r["actions"])
        self.assertIn("good answer", self.post(f"tutor/{zener}/ask", settings={}, text="Is this used in phone chargers?").json()["say"])

    def test_an_older_copy_of_a_lab_keeps_its_record_but_not_a_place_of_its_own(self):
        rc = Experiment.objects.get(title="RC low-pass filter")
        rc.pk = None
        rc.save()
        self.post(f"labs/{rc.pk}/measure", idx=0, value="1.69")
        labs = self.home()
        self.assertEqual(sum(x["title"] == "RC low-pass filter" for x in labs), 1)
        copy = next(c for c in labs[-1]["circuits"] if c["id"] == rc.pk)
        self.assertEqual((labs[-1]["title"], copy["title"], copy["right"]), ("More circuits", "RC low-pass filter (2)", 1))

    def test_creating_the_course_twice_changes_nothing(self):
        before = (LabAssignment.objects.count(), Experiment.objects.count())
        self.assertFalse(manuals.place(self.teacher, manuals.LABS[0]))
        self.assertEqual((LabAssignment.objects.count(), Experiment.objects.count()), before)

    def test_every_practice_circuit_opens(self):
        for x in self.home():
            for c in x["circuits"]:
                if c["key"]:
                    r = self.post(f"tutor/{c['key']}/open").json()
                    self.assertEqual(len(r["sim"]["out"]), 256, c["title"])

    def test_type_a_reading_and_have_it_checked(self):
        c = self.lab("Experiment 2")["circuits"][3]
        wrong = self.post(f"labs/{c['id']}/measure", idx=1, value="0.19").json()
        self.assertEqual(wrong["status"], "outside")
        self.assertIn("half of the swing", self.post(f"tutor/{c['key']}/meaning", idx=1, value="0.19").json()["say"])
        self.assertEqual(self.post(f"labs/{c['id']}/measure", idx=1, value="380m").json()["status"], "inside")
        after = self.lab("Experiment 2")
        self.assertEqual((after["done"], after["circuits"][3]["right"]), (1, 1))
        for bad in ({}, {"idx": 99, "value": 1}, {"idx": 0, "value": "abc"}):
            self.assertEqual(self.post(f"tutor/{c['key']}/meaning", **bad).status_code, 400)

    def test_an_exam_gives_nothing_away(self):
        exam = next(x for x in self.home() if x["mode"] == "exam")
        self.assertTrue(all(c["key"] is None and c["preview"] is None and c["right"] is None for c in exam["circuits"]))
        for c, n in zip(exam["circuits"], range(4), strict=True):
            r = record(EXAM["circuits"][n], EXAM)
            secrets = {f"{target(r.simulation, f):.3g}" for f in r.readings if f["metric"] != "frequency"}
            shown = [self.client.get(f"/api/tutor/drawing/{c['id']}/"), self.client.get(f"/api/assignments/{exam['assignment']}/section/{c['section']}/")]
            text = json.dumps([exam, *[s.json() for s in shown]])
            self.assertEqual([s.status_code for s in shown], [200, 200])
            self.assertIsNone(shown[0].json()["sim"])
            for s in secrets:
                self.assertIsNone(re.search(rf"(?<![\d.]){re.escape(s)}", text), s)
            for action in ("open", "simulate", "ask", "scope", "meaning"):
                self.assertEqual(self.post(f"tutor/c{c['id']}/{action}", text="why", idx=0, value=1).status_code, 403)

    def test_exam_attempts_and_handing_in(self):
        exam = next(x for x in self.home() if x["mode"] == "exam")
        pk = exam["circuits"][0]["id"]
        for n in range(1, 4):
            r = self.post(f"labs/{pk}/measure", idx=0, value=n).json()
            self.assertEqual((r["status"], r["attempts"]), ("recorded", n))
            self.assertNotIn("expected", r)
        self.assertEqual(self.post(f"labs/{pk}/measure", idx=0, value=4).status_code, 400)
        self.assertTrue(self.post(f"assignments/{exam['assignment']}/progress", submit=True).json()["submitted_at"])
        self.assertEqual(self.post(f"labs/{pk}/measure", idx=1, value=1).status_code, 400)
        self.assertTrue(next(x for x in self.home() if x["mode"] == "exam")["submitted_at"])

    def test_the_same_circuit_is_closed_for_practice_during_its_exam(self):
        self.assertEqual(self.post("tutor/bjt-bias/simulate").status_code, 200)
        self.client.post(f"/api/labs/{self.lab('Experiment 3')['circuits'][1]['id']}/measure/", {"idx": 0, "value": "4.9"}, format="json")
        lab = self.lab("Experiment 3")
        r = self.as_teacher(f"teach/{lab['assignment']}/exam", max_attempts=2, max_hints=0)
        self.assertEqual((r.status_code, r.json()["mode"]), (200, "exam"))
        now = self.lab("Experiment 3")
        self.assertEqual((now["mode"], now["policy"]["max_attempts"], now["done"]), ("exam", 2, 0))
        self.assertNotEqual(now["assignment"], lab["assignment"])  # the practice record stays as it was
        self.assertEqual(Measurement.objects.count(), 1)
        for path in ("tutor/bjt-bias/simulate", "tutor/bjt-bias/ask"):
            self.assertEqual(self.post(path, text="why").status_code, 403)
        self.assertNotIn("bjt-bias", [c["key"] for x in self.home() for c in x["circuits"]])
        self.post(f"assignments/{now['assignment']}/progress", submit=True)
        self.as_teacher(f"teach/{now['assignment']}/release")
        self.assertTrue(self.lab("Experiment 3")["released"])
        self.as_teacher(f"teach/{now['assignment']}/practice")
        self.assertEqual(self.lab("Experiment 3")["mode"], "practice")
        self.assertEqual(self.post("tutor/bjt-bias/simulate").status_code, 200)

    def test_the_instructor_sees_the_class(self):
        c = self.lab("Experiment 2")["circuits"][3]
        self.post(f"labs/{c['id']}/measure", idx=0, value="9")
        self.assertEqual(self.client.get("/api/teach/").status_code, 403)
        self.assertEqual(self.post("teach/1/exam").status_code, 403)
        self.client.force_authenticate(self.teacher)
        labs = self.client.get("/api/teach/").json()["labs"]
        lab = next(x for x in labs if x["number"] == "Experiment 2")
        self.assertEqual([(s["name"], s["done"], s["right"]) for s in lab["students"]], [("student", 1, 0)])
        self.assertEqual(lab["missed"]["label"], "Output average, RL = 1.2 kΩ")
        self.assertEqual(self.post(f"teach/{lab['id']}/release").status_code, 400)
        self.assertEqual(self.post(f"teach/{lab['id']}/party").status_code, 400)
        self.assertEqual(self.client.get("/api/tutor/").status_code, 403)

    def test_one_report_for_the_whole_lab(self):
        lab = self.lab("Experiment 2")
        r = self.client.post(f"/api/assignments/{lab['assignment']}/report/", {}, format="json")
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "application/pdf"))

"""The tutor: numbers it may say, tools it may use, and who may talk to it."""

import io
import json
import wave
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from . import showcase
from .models import Experiment, Measurement, Session
from .tutor import agent, brains, evidence, lessons, oral, rules
from .tutor.circuits import CIRCUITS, solve
from .tutor.tools import Context

RC, DIODE, BJT = (CIRCUITS[k] for k in ("rc-lowpass", "diode-halfwave", "bjt-bias"))


def ctx(circuit, question, **values):
    return Context(circuit=circuit, values=circuit.settings(values), question=question)


class Silent:
    """No language model anywhere: the built-in rules must carry the demo."""

    def setUp(self):
        super().setUp()
        p = patch.object(brains, "BRAINS", [])
        p.start()
        self.addCleanup(p.stop)


class Script(brains.Brain):
    """A pretend model that plays back prepared answers."""

    name = "Script"

    def __init__(self, *answers):
        super().__init__()
        self.answers, self.seen = list(answers), []

    def ready(self):
        return True

    def think(self, system, user, schema):
        self.seen.append(json.loads(user))
        return self.answers.pop(0)


class CircuitTests(SimpleTestCase):
    def test_rc_matches_theory(self):
        for r, f in ((1000, 1000), (4700, 100), (220, 5000)):
            facts = RC.run({"r": r, "f": f})["facts"]
            ideal = 2 / (1 + (2 * 3.14159265 * f * r * 1e-7) ** 2) ** 0.5
            self.assertAlmostEqual(facts["output_vpp"], ideal, delta=0.015 * ideal)

    def test_diode_and_transistor_reference_values(self):
        self.assertAlmostEqual(DIODE.run()["facts"]["output_vpp"], 4.396, delta=0.02)
        facts = BJT.run()["facts"]
        self.assertAlmostEqual(facts["collector_v"], 4.93, delta=0.02)
        self.assertAlmostEqual(facts["vce"], 3.85, delta=0.02)
        self.assertEqual(BJT.run({"r2": 110000})["facts"]["region"], "saturated")

    def test_hand_curve_agrees_with_bias_point(self):
        t, facts = BJT.transfer(4700), BJT.run()["facts"]
        x = facts["base_v"] / t["to"] * (len(t["out"]) - 1)
        k = int(x)
        out = t["out"][k] + (t["out"][k + 1] - t["out"][k]) * (x - k)
        self.assertAlmostEqual(out, facts["collector_v"], delta=0.05)

    def test_settings_are_clamped_and_named(self):
        self.assertEqual(RC.settings({"r": 1e9})["r"], 4700)
        with self.assertRaises(ValueError):
            RC.settings({"x": 1})

    def test_solver_reaches_target_or_says_so(self):
        found = solve(RC, RC.settings(), "r", "cutoff_hz", 500)
        self.assertTrue(found["found"])
        self.assertAlmostEqual(found["result"], 500, delta=5)
        self.assertFalse(solve(RC, RC.settings(), "r", "output_vpp", 9)["found"])


class EvidenceTests(SimpleTestCase):
    def verdict(self, circuit, reading, **values):
        return evidence.check(circuit, values, reading)

    def test_right_number_that_proves_nothing(self):
        r = self.verdict(RC, 2.0, f=100)
        self.assertEqual((r["verdict"], r["next"]["value"]), ("undecided", 1000))
        self.assertEqual(self.verdict(RC, 2.0, r=4700, f=100)["next"]["value"], 200)
        r = self.verdict(BJT, 4.93)
        self.assertEqual((r["verdict"], r["next"]["param"]), ("undecided", "rc"))

    def test_next_experiment_really_separates(self):
        r = self.verdict(BJT, 4.93)
        facts = BJT.run({"rc": r["next"]["value"]})["facts"]
        self.assertEqual(self.verdict(BJT, facts["collector_v"], rc=r["next"]["value"])["verdict"], "confirmed")
        self.assertEqual(self.verdict(BJT, facts["rc_drop"], rc=r["next"]["value"])["verdict"], "elsewhere")

    def test_wrong_place_is_named(self):
        self.assertIn("input", self.verdict(RC, 2.0)["title"])
        self.assertIn("emitter", self.verdict(BJT, 3.85)["title"])
        self.assertIn("full input", self.verdict(DIODE, 10)["title"])
        self.assertEqual(self.verdict(RC, 1.69)["verdict"], "confirmed")
        self.assertIn("10x", self.verdict(RC, 16.9)["say"])

    def test_only_reviewed_settings_can_be_saved(self):
        self.assertTrue(self.verdict(RC, 1.69)["saveable"])
        self.assertFalse(self.verdict(RC, 0.6, f=5000)["saveable"])


class RulesTests(Silent, SimpleTestCase):
    def test_spoken_commands(self):
        for circuit, words, param, value in (
            (RC, "double the resistance", "r", 2000),
            (RC, "Change R1 to two point two kiloohms", "r", 2200),
            (RC, "set the frequency to two hundred hertz", "f", 200),
            (RC, "what if the frequency is 5 kHz", "f", 5000),
            (DIODE, "set the input to 8 volts", "a", 8),
            (BJT, "set RC to 2.2k", "rc", 2200),
        ):
            with self.subTest(words):
                r = agent.answer(ctx(circuit, words))
                self.assertIn({"set": {param: value}}, r["actions"])
                self.assertIn("ngspice", r["steps"][0])

    def test_goals_run_a_search(self):
        r = agent.answer(ctx(BJT, "make the output 6 volts"))
        self.assertAlmostEqual(BJT.run(r["settings"])["facts"]["collector_v"], 6, delta=0.05)

    def test_questions_are_not_commands(self):
        for q in ("why does a bigger resistor shrink the output?", "how does the capacitor work"):
            r = agent.answer(ctx(RC, q))
            self.assertFalse(any("set" in a for a in r["actions"]), q)
            self.assertTrue(r["say"])

    def test_every_built_in_topic_formats(self):
        for key, topics in rules.TOPICS.items():
            facts = {**CIRCUITS[key].run()["facts"], "lag": 32}
            for _, part, short, more in topics:
                self.assertIn(part, CIRCUITS[key].parts)
                self.assertTrue(short.format(**facts))
                more.format(**facts)

    def test_home_opens_labs(self):
        r = agent.answer(Context(question="teach me how a diode works"))
        self.assertEqual(r["actions"], [{"lab": "diode-halfwave"}, {"lesson": True}])


class AgentTests(SimpleTestCase):
    def ask(self, question, *answers, circuit=RC):
        brain = Script(*answers)
        with patch.object(brains, "BRAINS", [brain]):
            return agent.answer(ctx(circuit, question)), brain

    def test_model_uses_a_tool_then_answers(self):
        r, brain = self.ask(
            "I wonder about a narrower pipe, could you demonstrate",
            {"tool": "change_part", "param": "r", "value": 2200},
            {"tool": "answer", "say": "The output drops to 1.17 volts."},
        )
        self.assertEqual(r["source"], "Script")
        self.assertIn({"set": {"r": 2200}}, r["actions"])
        self.assertIn("tools_used", brain.seen[1])

    def test_invented_numbers_are_sent_back(self):
        r, brain = self.ask(
            "tell me something",
            {"tool": "answer", "say": "The output is 3.3 volts."},
            {"tool": "answer", "say": "The output is 1.69 volts."},
        )
        self.assertIn("1.69", r["say"])
        self.assertIn("3.3", brain.seen[1]["note"])

    def test_stubborn_model_is_replaced(self):
        r, _ = self.ask("why is it late?", *[{"tool": "answer", "say": "It is 77 volts."}] * 8)
        self.assertEqual(r["source"], agent.SOURCE_RULES)
        self.assertNotIn("77", r["say"])

    def test_bad_tool_calls_do_not_crash(self):
        r, _ = self.ask(
            "hmm",
            {"tool": "change_part", "param": "nope", "value": 1},
            {"tool": "point_at", "part": "Z9"},
            {"tool": "answer", "say": "Look at the capacitor."},
        )
        self.assertEqual(r["say"], "Look at the capacitor.")

    def test_units_in_words(self):
        allowed = agent.known_numbers(ctx(RC, ""), [])
        self.assertEqual(agent.unbacked("The cutoff is 1.59 kilohertz with 1 kΩ and 100 nF", allowed), [])
        self.assertEqual(agent.unbacked("It lags by 32 degrees", allowed), [])
        self.assertTrue(agent.unbacked("The cutoff is 3 kHz", allowed))

    def test_failing_brain_falls_through(self):
        class Broken(brains.Brain):
            name = "Broken"

            def ready(self):
                return True

            def think(self, *a):
                raise ValueError("no")

        broken = Broken()
        with patch.object(brains, "BRAINS", [broken, Script({"tool": "answer", "say": "Hello."})]):
            self.assertEqual(agent.answer(ctx(RC, "hmm"))["say"], "Hello.")
        self.assertFalse(broken.available)

    def test_gemini_request_and_daily_cap(self):
        import tempfile
        from pathlib import Path

        class Reply:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return {"candidates": [{"content": {"parts": [{"text": '{"tool":"answer","say":"Hi."}'}]}}]}

        with (
            tempfile.TemporaryDirectory() as folder,
            self.settings(DATA=Path(folder)),
            patch.dict("os.environ", {"ENABLE_GEMINI": "1", "GEMINI_API_KEY": "k", "GEMINI_DAILY_LIMIT": "2"}),
            patch.object(brains.requests, "post", return_value=Reply()) as post,
        ):
            g = brains.Gemini()
            for _ in range(2):
                self.assertTrue(g.available)
                self.assertEqual(g.ask("s", "u", agent.SCHEMA)["say"], "Hi.")
            self.assertFalse(g.available)
            body = post.call_args.kwargs["json"]
            self.assertEqual(body["generationConfig"]["responseSchema"]["type"], "OBJECT")
            self.assertNotIn("k", post.call_args.args[0].split("models/")[1])


class OralTests(Silent, SimpleTestCase):
    def test_model_answers_cover_every_idea(self):
        for key, questions in lessons.ORAL.items():
            for q in questions:
                r = oral.listen(key, q["id"], q["model"])
                self.assertTrue(r["done"], (key, q["id"], r["ideas"]))

    def test_partial_answer(self):
        r = oral.listen("diode-halfwave", "half", "the output goes to zero volts")
        self.assertEqual([i["heard"] for i in r["ideas"]], [True, False])
        self.assertFalse(r["done"])


class LessonTests(SimpleTestCase):
    def test_every_action_is_valid(self):
        known = {"build", "point", "note", "set", "reset", "ghost", "hold", "play", "wiggle"}
        for key in lessons.LESSONS:
            c = CIRCUITS[key]
            for s in lessons.lesson(key) + lessons.lesson(key, "podcast"):
                for a in s["do"]:
                    self.assertLessEqual(set(a), known)
                    if "point" in a:
                        self.assertIn(a["point"], c.parts)
                    if "set" in a:
                        self.assertEqual({**c.settings(), **a["set"]}, c.settings(a["set"]))

    def test_every_line_is_recorded_and_current(self):
        from hashlib import sha1
        from pathlib import Path

        folder = Path(__file__).parent / "static/bench/voice"
        index = json.loads((folder / "index.json").read_text())
        for name, text in lessons.spoken_lines().items():
            self.assertTrue((folder / f"{name}.mp3").exists(), name)
            self.assertEqual(index[name]["text"], sha1(text.encode()).hexdigest()[:10], name)

    def test_claims_match_the_simulator(self):
        facts = DIODE.run()["facts"]
        self.assertAlmostEqual(facts["diode_drop"], 0.6, delta=0.05)
        facts = BJT.run()["facts"]
        gain = facts["collector_current_ma"] * 1000 / facts["base_current_ua"]
        self.assertTrue(250 < gain < 350, gain)
        self.assertLess(BJT.run({"r2": 68000})["facts"]["collector_v"], facts["collector_v"] - 1)


class ApiTests(Silent, APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", verbosity=0)
        cls.student = User.objects.get(username="student")
        cls.teacher = User.objects.get(username="instructor")

    def setUp(self):
        super().setUp()
        self.client.force_authenticate(self.student)

    def post(self, path, **body):
        return self.client.post(f"/api/tutor/{path}/", body, format="json")

    def lab(self, key):
        return next(x for x in Experiment.objects.all() if showcase.key_for(x) == key)

    def test_home_lists_three_running_labs(self):
        r = self.client.get("/api/tutor/").json()
        self.assertEqual([x["key"] for x in r["labs"]], list(CIRCUITS))
        self.assertTrue(all(len(x["sim"]["out"]) == 256 for x in r["labs"]))

    def test_exploring_never_writes(self):
        self.post("rc-lowpass/simulate", settings={"r": 2200})
        self.post("rc-lowpass/check", reading=2, settings={"f": 100})
        self.post("rc-lowpass/ask", text="double the resistor", settings={})
        self.post("rc-lowpass/oral", question="why", text="the capacitor needs time to charge")
        self.assertEqual((Session.objects.count(), Measurement.objects.count()), (0, 0))

    def test_bad_input_is_explained(self):
        for path, body in (
            ("rc-lowpass/simulate", {"settings": {"r": "abc"}}),
            ("rc-lowpass/simulate", {"settings": {"nope": 1}}),
            ("rc-lowpass/simulate", {"settings": [1]}),
            ("rc-lowpass/simulate", {"settings": {"r": [1]}}),
            ("rc-lowpass/check", {"reading": "x"}),
            ("rc-lowpass/check", {"reading": float("1e9")}),
            ("rc-lowpass/oral", {"question": "zzz", "text": "a b c"}),
            ("rc-lowpass/transfer", {}),
            ("rc-lowpass/unknown", {}),
            ("rc-lowpass/ask", {"text": " "}),
        ):
            with self.subTest(path=path, body=body):
                r = self.post(path, **body)
                self.assertEqual(r.status_code, 400)
                self.assertTrue(r.json()["detail"])

    def test_closed_to_everyone_else(self):
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self.client.get("/api/tutor/").status_code, 403)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get("/api/tutor/").status_code, 401)
        self.assertEqual(self.post("rc-lowpass/simulate").status_code, 401)

    def test_exam_and_submitted_labs_are_closed(self):
        from django.utils import timezone

        Session.objects.create(student=self.student, lab=self.lab("rc-lowpass"), submitted_at=timezone.now())
        exam = self.lab("diode-halfwave")
        exam.config = {**exam.config, "mode": "exam", "policy": {"mode": "exam"}}
        exam.save()
        for key in ("rc-lowpass", "diode-halfwave"):
            for action in ("simulate", "check", "ask", "lesson", "oral"):
                r = self.post(f"{key}/{action}", text="why", reading=1)
                self.assertEqual(r.status_code, 403, (key, action))
        self.assertEqual(self.post("ask", text="open the diode lab").status_code, 403)
        self.assertEqual([x["key"] for x in self.client.get("/api/tutor/").json()["labs"]], ["bjt-bias"])

    def test_recordings_are_checked(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        def clip(seconds, rate=16000):
            b = io.BytesIO()
            with wave.open(b, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(b"\0\0" * int(rate * seconds))
            return SimpleUploadedFile("q.wav", b.getvalue())

        with patch("lab.assistant.transcribe", return_value="double the resistor"):
            r = self.client.post("/api/tutor/hear/", {"file": clip(1)})
            self.assertEqual(r.json()["text"], "double the resistor")
            for bad in (clip(0.1), clip(1, 8000), SimpleUploadedFile("q.wav", b"nope")):
                self.assertEqual(self.client.post("/api/tutor/hear/", {"file": bad}).status_code, 400)

    def test_photo_of_a_scope(self):
        from pathlib import Path

        from django.core.files.uploadedfile import SimpleUploadedFile

        def send(key="rc-lowpass", **extra):
            raw = (Path(__file__).resolve().parents[1] / "examples/scope.png").read_bytes()
            return self.client.post(
                f"/api/tutor/{key}/photo/", {"file": SimpleUploadedFile("s.png", raw), **extra}
            )

        with patch("lab.assistant.screen", side_effect=ValueError("no model")):
            seen = send()
        self.assertEqual(seen.status_code, 200, seen.data)
        self.assertTrue(seen.json()["picture"].startswith("data:image/jpeg"))
        r = send(volts="0.5", seconds="0.0005").json()
        self.assertAlmostEqual(r["vpp"], 1.69, delta=0.08)
        self.assertAlmostEqual(r["frequency"], 1000, delta=20)
        r = send(volts="0.5", seconds="0.0005", settings='{"f": 200}').json()
        self.assertIn("200 Hz", r["notes"][0])
        self.assertEqual(send(volts="x", seconds="0.0005").status_code, 400)
        self.assertEqual(send(key="bjt-bias").status_code, 400)

    def test_game_hides_the_answer_until_you_guess(self):
        from .tutor import game

        if not game.available():
            self.skipTest("PyTorch is not installed")
        deal = self.post("game", deal=True).json()
        self.assertEqual(len(deal["rounds"]), 5)
        self.assertNotIn("truth", json.dumps(deal))
        r = self.post("game", token=deal["token"], round=0, guess="Normal").json()
        self.assertEqual(r["you"], r["truth"] == "Normal")
        self.assertEqual(self.post("game", token="fake", round=0, guess="Normal").status_code, 400)
        self.assertEqual(self.post("game", token=deal["token"], round=9, guess="Normal").status_code, 400)

    def test_pages(self):
        self.assertContains(self.client.get("/"), "bench/app.js")
        self.assertContains(self.client.get("/classic/"), "rc_workspace.js")

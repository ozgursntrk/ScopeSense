"""The tutor: numbers it may say, tools it may use, and who may talk to it."""

import io
import json
import wave
from itertools import combinations
from unittest.mock import patch

import numpy as np
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from . import showcase
from .catalog import LIBRARY
from .models import Experiment, Measurement, Session
from .spice import SpiceRunner
from .tutor import (
    agent,
    brains,
    evidence,
    faults,
    guess,
    lessons,
    oral,
    rules,
    scope,
    speech,
    viva,
)
from .tutor import words as plain
from .tutor.circuits import CIRCUITS, solve
from .tutor.tools import Context

RC, DIODE, BJT = (CIRCUITS[k] for k in ("rc-lowpass", "diode-halfwave", "bjt-bias"))
BRIDGE, OPAMP = CIRCUITS["bridge-reservoir"], CIRCUITS["opamp-integrator"]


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

    def test_bridge_and_integrator_match_the_reviewed_labs(self):
        for circuit, key in ((BRIDGE, "ee2"), (OPAMP, "ee8")):
            item = LIBRARY[key]
            self.assertAlmostEqual(
                circuit.run()["facts"]["output_vpp"], SpiceRunner().run(item["netlist"], item["config"])["vpp"], places=2
            )
        self.assertLess(BRIDGE.run({"c": 100e-6})["facts"]["output_vpp"], 0.6)
        self.assertGreater(BRIDGE.run({"rl": 560})["facts"]["output_vpp"], 2.5)
        highest = OPAMP.run({"f": 400, "rf": 22000})["facts"]["output_peak"]
        self.assertLess(highest, 13)  # a real op-amp on 15 V could still do this

    def test_wire_colors_of_the_bridge_are_right(self):
        """The page works out both source wires from input and output. ngspice agrees."""
        net, cfg = BRIDGE.net(BRIDGE.settings()), {"source": "V1", "amplitude": 9, "frequency": 50}
        a, b, out = (np.array(SpiceRunner().run(net, {**cfg, "output": n})["wave"])[:, 1] for n in ("a", "b", "out"))
        self.assertLess(np.abs((out + a - b) / 2 - a).max(), 0.01)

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


class GuessTests(SimpleTestCase):
    def say(self, key, number, change):
        sim = np.array(guess.compare(key, number, [0.0] * 256)["out"])
        return guess.compare(key, number, change(sim).tolist())["verdict"]

    def test_the_mistake_is_named(self):
        for key, rounds in guess.ROUNDS.items():
            with self.subTest(key):
                self.assertEqual(self.say(key, 0, lambda t: t), "right")
                self.assertEqual(self.say(key, 0, lambda t: 2 * t.mean() - t), "upside")
                self.assertEqual(self.say(key, 0, lambda t: np.roll(t, 30)), "time")
                self.assertEqual(self.say(key, 0, lambda t: t.mean() + 3 * (t - t.mean())), "big")
            for n in range(len(rounds)):
                d = guess.deal(key, n)
                self.assertEqual(len(d["in"]), 256)

    def test_nonsense_is_refused(self):
        for bad in ([1, 2], ["x"] * 256, [float("nan")] * 256, None, "draw", [1e9] * 256):
            with self.assertRaises(ValueError):
                guess.compare("rc-lowpass", 0, bad)
        with self.assertRaises(ValueError):
            guess.deal("rc-lowpass", "1")


class FaultTests(SimpleTestCase):
    def test_every_case_can_be_solved_with_two_measurements(self):
        for key, suspects in faults.SUSPECTS.items():
            for s in suspects:
                best = min(len(faults.alike(key, s[0], p)) for p in combinations(faults.PROBES[key], faults.LIMIT))
                self.assertEqual(best, 1, (key, s[0]))

    def test_proof_is_not_luck(self):
        with patch.object(faults, "_pick", return_value=faults.SUSPECTS["rc-lowpass"][0]):
            self.assertIn("0 V", faults.probe("rc-lowpass", "t", "out")["shows"])
            lucky = faults.accuse("rc-lowpass", "t", "r_open", ["out"])
            self.assertEqual((lucky["right"], lucky["proved"]), (True, False))
            self.assertIn("C1 is shorted", lucky["say"])
            self.assertIn("current through R1", lucky["say"])
            sure = faults.accuse("rc-lowpass", "t", "r_open", ["out", "i"])
            self.assertTrue(sure["proved"])
            self.assertEqual(faults.accuse("rc-lowpass", "t", "c_short", ["out"])["title"], "It could have been.")
            self.assertEqual(faults.accuse("rc-lowpass", "t", "c_big", ["out"])["title"], "Not this one.")

    def test_the_deal_gives_nothing_away(self):
        seen = set()
        for _ in range(60):
            d = faults.deal("diode-halfwave")
            seen.add(faults._pick("diode-halfwave", d["token"])[0])
            self.assertNotIn(faults._pick("diode-halfwave", d["token"])[0], d["token"])
        self.assertGreater(len(seen), 3)


class RulesTests(Silent, SimpleTestCase):
    def test_spoken_commands(self):
        for circuit, words, param, value in (
            (RC, "double the resistance", "r", 2000),
            (RC, "Change R1 to two point two kiloohms", "r", 2200),
            (RC, "set the frequency to two hundred hertz", "f", 200),
            (RC, "what if the frequency is 5 kHz", "f", 5000),
            (DIODE, "set the input to 8 volts", "a", 8),
            (BJT, "set RC to 2.2k", "rc", 2200),
            (BRIDGE, "set the capacitor to 100 microfarads", "c", 100e-6),
            (BRIDGE, "Double the capacitor", "c", 44e-6),
            (BRIDGE, "make the load 560 ohms", "rl", 560),
            (OPAMP, "Double the frequency", "f", 1000),
            (OPAMP, "set RF to 2k", "rf", 2000),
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
            facts = {**CIRCUITS[key].run()["facts"], "lag": 32, "ratio": 4.7}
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

    def test_one_call_acts_and_answers_and_the_number_comes_from_ngspice(self):
        r, brain = self.ask(
            "I wonder about a narrower pipe, could you demonstrate",
            {"do": [{"tool": "change_part", "param": "r", "value": 2200}], "say": "Less charge gets in before the input turns around.", "next": ["Why is it late?"]},
        )
        self.assertEqual((r["source"], len(brain.seen)), ("Script", 1))
        self.assertIn({"set": {"r": 2200}}, r["actions"])
        self.assertRegex(r["say"], r"1\.17.*Less charge")
        self.assertEqual(r["chips"], ["Why is it late?"])

    def test_a_sentence_with_an_invented_number_is_dropped(self):
        r, _ = self.ask("tell me something", {"do": [], "say": "The output is 3.3 volts. It follows the input a little late."})
        self.assertEqual(r["say"], "It follows the input a little late.")

    def test_an_answer_of_only_invented_numbers_is_asked_again(self):
        r, brain = self.ask("tell me something", {"do": [], "say": "The output is 3.3 volts."}, {"do": [], "say": "The output is 1.69 volts."})
        self.assertIn("1.69", r["say"])
        self.assertIn("nobody gave you", brain.seen[1]["note"])

    def test_stubborn_model_is_replaced(self):
        r, _ = self.ask("why is it late?", *[{"do": [], "say": "It is 77 volts."}] * 8)
        self.assertEqual(r["source"], agent.SOURCE_RULES)
        self.assertNotIn("77", r["say"])

    def test_bad_tool_calls_do_not_crash(self):
        r, _ = self.ask(
            "hmm",
            {"do": [{"tool": "change_part", "param": "nope", "value": 1}, {"tool": "point_at", "part": "Z9"}, {"tool": "fly"}, "x"], "say": "Look at the capacitor."},
        )
        self.assertEqual((r["say"], r["actions"]), ("Look at the capacitor.", []))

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
        with patch.object(brains, "BRAINS", [broken, Script({"do": [], "say": "Hello."})]):
            self.assertEqual(agent.answer(ctx(RC, "hmm"))["say"], "Hello.")
        self.assertFalse(broken.available)

    def test_the_same_move_twice_runs_once(self):
        again = {"tool": "change_part", "param": "r", "value": 2200}
        r, _ = self.ask("which part here is the warm one, roughly", {"do": [again, again], "say": "The resistor."})
        self.assertEqual(len(r["steps"]), 1)

    def test_a_second_gemini_model_takes_over_when_the_first_is_out_of_quota(self):
        import requests

        def post(url, **_):
            tried.append(url.split("/models/")[1].split(":")[0])
            r = requests.Response()
            r.status_code = 429 if len(tried) == 1 else 200
            r._content = b'{"candidates":[{"content":{"parts":[{"text":"{\\"tool\\":\\"answer\\"}"}]}}]}'
            return r

        tried, g = [], brains.Gemini()
        env = {"GEMINI_API_KEY": "x", "GEMINI_TUTOR_MODEL": "one, two"}
        with patch.dict("os.environ", env), patch.object(brains.requests, "post", post), patch.object(g, "_usage", lambda add=0: 0):
            self.assertEqual(g.think("s", "u", {"type": "object"}), {"tool": "answer"})
        self.assertEqual(tried, ["one", "two"])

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


class ScopeTests(SimpleTestCase):
    def test_the_tidy_picture_is_always_clean(self):
        for c in CIRCUITS.values():
            for values in [{}] + [{p.id: v} for p in c.params for v in (p.low, p.high)]:
                with self.subTest(lab=c.key, values=values):
                    w = scope.waves(c, c.settings(values))
                    self.assertEqual(scope.look(c, w, scope.tidy(c, w)), [])

    def test_cursor_readings_agree_with_ngspice(self):
        cases = [
            (RC, "output", "output_vpp"), (RC, "delay", "delay_us"), (DIODE, "peak", "output_peak"),
            (DIODE, "drop", "diode_drop"), (BRIDGE, "ripple", "output_vpp"), (BRIDGE, "peak", "output_peak"),
            (BJT, "rest", "collector_v"), (OPAMP, "output", "output_vpp"),
        ]  # fmt: skip
        for c, which, fact in cases:
            for values in [{}] + [{p.id: (p.low * p.high) ** 0.5} for p in c.params]:
                with self.subTest(lab=c.key, which=which, values=values):
                    v = c.settings(values)
                    got = scope.measure(c, v, scope.state(), which)["result"]["value"]
                    self.assertAlmostEqual(got / c.run(v)["facts"][fact], 1, delta=0.015)

    def test_every_measurement_ends_with_both_cursors_on_the_screen(self):
        for c in CIRCUITS.values():
            for which, *_ in scope.MEASURES[c.key]:
                end = scope.measure(c, c.settings(), scope.state(), which)["end"]
                limit = 5 if end["cur"] == "time" else 4
                with self.subTest(lab=c.key, which=which):
                    self.assertNotEqual(end["cur"], "off")
                    self.assertTrue(abs(end["a"]) <= limit and abs(end["b"]) <= limit)

    def test_a_puzzle_shows_exactly_the_faults_it_claims(self):
        for c in CIRCUITS.values():
            w = scope.waves(c, c.settings())
            for number in range(12):
                rounds = scope.deal(c, c.settings(), number)["rounds"]
                self.assertEqual([len(r["kinds"]) for r in rounds], [1, 1, 2])
                for r in rounds:
                    with self.subTest(lab=c.key, number=number, kinds=r["kinds"]):
                        self.assertEqual({p["id"] for p in scope.look(c, w, r["state"])}, set(r["kinds"]))

    def test_a_wrong_probe_menu_makes_every_number_ten_times_bigger(self):
        s = {**scope.measure(RC, RC.settings(), scope.state(), "output")["end"]}
        right = scope.cursors(s)["volts"]
        self.assertAlmostEqual(scope.cursors({**s, "x2": 10})["volts"], 10 * right)

    def test_the_floating_source_is_never_connected(self):
        w = scope.waves(BRIDGE, BRIDGE.settings())
        self.assertIsNone(w["1"])
        self.assertFalse(scope.tidy(BRIDGE, w)["on1"])

    def test_bad_settings_are_refused(self):
        for bad in ({"zoom": 1}, {"c1": "GND"}, {"t": float("nan")}, {"v1": "x"}, []):
            with self.subTest(bad=bad), self.assertRaises((ValueError, TypeError)):
                scope.state(bad or [1])

    def test_orders(self):
        s = scope.state(scope.tidy(RC, scope.waves(RC, RC.settings())))
        for text, tool, wanted in (
            ("measure the delay", "scope_measure", {"query": "delay"}),
            ("how late is it? measure it", "scope_measure", {"query": "delay"}),
            ("set channel two to 200 millivolts per division", "scope_set", {"v2": 0.2}),
            ("half a volt per division on channel 1", "scope_set", {"v1": 0.5}),
            ("set the time per division to 50 microseconds", "scope_set", {"t": 5e-05}),
            ("zoom in", "scope_set", {"t": 1e-4}),
            ("AC couple channel 2", "scope_set", {"c2": "AC"}),
            ("trigger on channel 2", "scope_set", {"src": 2}),
            ("trigger on the falling edge", "scope_set", {"slope": -1}),
            ("turn off channel 1", "scope_set", {"on1": False}),
            ("set it up for me", "scope_measure", {"query": "setup"}),
            ("mess it up, I'll fix it", "scope_break", {}),
            ("what's wrong with my picture?", "scope_look", {}),
        ):
            with self.subTest(text=text):
                got = scope.order(RC, rules.digits(text), s)
                self.assertEqual(got[0], tool)
                self.assertEqual(got[1].get("do", got[1]), wanted)

    def test_circuit_orders_and_questions_still_reach_the_circuit(self):
        s = scope.state()
        for text in ("double the resistor", "why is the output late?", "what does the trigger do?", "what is ac coupling?"):
            with self.subTest(text=text):
                self.assertIsNone(scope.order(RC, rules.digits(text), s))
        self.assertIsNone(scope.order(RC, "make it bigger", None))


class VivaTests(Silent, SimpleTestCase):
    def ask(self, c, qid, text, have=(), readings=()):
        ev = viva.evidence_of(c, list(readings), c.settings())
        return viva.listen(c, ev, qid, text, list(have), ["Ada", "Bob"])

    def test_the_model_answers_contain_their_own_ideas(self):
        for c in CIRCUITS.values():
            for values in [{}] + [{p.id: v} for p in c.params for v in (p.low, p.high)]:
                ev = viva.evidence_of(c, [], c.settings(values))
                for q in viva.questions(c, ev):
                    with self.subTest(lab=c.key, q=q["id"], values=values):
                        r = viva.listen(c, ev, q["id"], q["model"])
                        self.assertEqual(r["missing"], [])

    def test_ordinary_student_sentences_are_understood_without_a_model(self):
        for c, qid, text, wanted in (
            (RC, "number", "because it takes a while until the capacitor is full", {"time"}),
            (RC, "number", "the resistor eats some of the voltage", set()),
            (RC, "number", "before it can fill up the signal already goes the other way", {"time", "turn"}),
            (RC, "number", "capacitor cannot follow the input quickly enough", {"turn"}),
            (RC, "number", "some voltage drops on the resistor because there is current", set()),
            (RC, "proof", "we can look at both channels at the same time", {"test"}),
            (RC, "proof", "if I go to a higher frequency the output will be lower but input is the same", {"test", "tell"}),
            (RC, "proof", "the output is delayed compared to the input", {"tell"}),
            (RC, "proof", "I just know it", set()),
            (RC, "predict", "it goes down since there is hardly any time left for charging", {"way", "why"}),
            (RC, "predict", "it stays the same I think", set()),
            (RC, "predict", "amplitude decreases", {"way"}),
            (RC, "predict", "it will become bigger because frequency is higher", set()),
            (RC, "late", "the resistor and the capacitor together", {"parts"}),
            (RC, "late", "R times C, if I increase it the delay increases", {"parts", "more"}),
            (DIODE, "number", "the diode takes it, it needs that to open", {"diode", "open"}),
            (DIODE, "number", "diode has zero point seven volts drop", {"diode", "open"}),
            (DIODE, "number", "the resistor", set()),
            (DIODE, "flat", "the diode does not let anything through in that direction", {"block"}),
            (DIODE, "flat", "diode is reverse biased so there is no current", {"block", "zero"}),
            (DIODE, "flat", "because the resistor is too small", set()),
            (DIODE, "predict", "output becomes smaller but the diode still needs its half volt", {"way", "same"}),
            (DIODE, "steady", "a capacitor parallel to the resistor, it keeps the voltage", {"cap", "hold"}),
            (BRIDGE, "number", "the diodes are off and the capacitor is discharging over the load", {"shut", "drain"}),
            (BRIDGE, "number", "the capacitor is losing its charge", {"drain"}),
            (BRIDGE, "twice", "one hundred times because the bridge uses the negative half too", {"hundred", "both"}),
            (BRIDGE, "twice", "fifty times", set()),
            (BRIDGE, "predict", "more ripple since the load pulls more current", {"way", "why"}),
            (BRIDGE, "clip", "grounds are connected to each other inside so we make a short circuit", {"same", "short"}),
            (BJT, "number", "the rest is on RC because current flows through it", {"rc", "current"}),
            (BJT, "partner", "they are both right, it depends on where you put the black wire", {"both", "ground"}),
            (BJT, "partner", "we are right", set()),
            (BJT, "predict", "it falls because more current means more drop over the collector resistor", {"way", "why"}),
            (BJT, "middle", "so that the signal can go up and also down", {"room"}),
            (BJT, "middle", "otherwise it will be clipped", {"clip"}),
            (OPAMP, "number", "constant current charges the capacitor linearly", {"steady", "fill"}),
            (OPAMP, "down", "because we use the inverting input", {"minus"}),
            (OPAMP, "down", "op amp wants to keep virtual ground at zero so it pulls the output", {"hold"}),
            (OPAMP, "predict", "it becomes half because it has less time to rise", {"way", "time"}),
            (OPAMP, "leak", "offset would accumulate and it saturates", {"drift", "rail"}),
        ):  # fmt: skip
            with self.subTest(lab=c.key, q=qid, text=text):
                self.assertEqual({h["id"] for h in self.ask(c, qid, text)["heard"]}, wanted)

    def test_it_asks_about_the_reading_they_took(self):
        ev = viva.evidence_of(RC, [{"value": 0.61, "settings": {"f": 5000}}], RC.settings())
        first = viva.questions(RC, ev)[0]
        self.assertIn("0.61", first["q"])
        self.assertEqual(first["values"]["f"], 5000)

    def test_a_corrected_mistake_becomes_a_question(self):
        reads = [{"value": 2.0, "settings": {"f": 5000}}, {"value": 0.61, "settings": {"f": 5000}}]
        qs = viva.questions(RC, viva.evidence_of(RC, reads, RC.settings()))
        self.assertIn("mistake", [q["id"] for q in qs])
        self.assertIn("What did you do differently", next(q["q"] for q in qs if q["id"] == "mistake"))

    def test_a_missing_idea_goes_to_the_partner_with_a_nudge(self):
        r = self.ask(RC, "number", "well, it takes time to fill the capacitor")
        self.assertEqual([h["id"] for h in r["heard"]], ["time"])
        self.assertEqual(r["reply"], r["missing"][0]["nudge"])
        r = self.ask(RC, "number", "the input turns around too early", have=["time"])
        self.assertEqual((r["missing"], r["reply"]), ([], viva.ACKS["rest"]))

    def test_the_opposite_prediction_is_questioned_and_then_shown(self):
        r = self.ask(RC, "predict", "I think it gets bigger")
        self.assertEqual((r["heard"], r["reply"]), ([], viva.ACKS["agree"]))
        self.assertIn("0.61", r["reveal"]["say"])
        self.assertEqual(self.ask(RC, "predict", "it does not get smaller")["heard"], [])
        r = self.ask(RC, "predict", "there is less time to charge")
        self.assertEqual([h["id"] for h in r["heard"]], ["why"])

    def test_quotes_are_the_words_of_the_student(self):
        text = "hmm, the capacitor needs time to charge, and the input goes back before that"
        for h in self.ask(RC, "number", text)["heard"]:
            self.assertIn(h["quote"], text)

    def test_a_model_cannot_invent_a_quote_or_a_number(self):
        script = Script({"heard": [{"id": "time", "quote": "tau equals RC"}, {"id": "nope", "quote": "x"}], "wrong": "",
                         "reply": "Right, it lags by 77 degrees. What does the input do?"})  # fmt: skip
        with patch.object(brains, "BRAINS", [script]):
            r = self.ask(RC, "number", "the capacitor needs time to charge")
        self.assertEqual([(h["id"], h["quote"]) for h in r["heard"]], [("time", "the capacitor needs time to charge")])
        self.assertEqual(r["reply"], r["missing"][0]["nudge"])
        self.assertEqual(r["source"], "Script")

    def test_garbage_readings_are_ignored(self):
        ev = viva.evidence_of(RC, [None, {"value": "x"}, {"value": 1e9}, {"value": 1, "settings": {"no": 1}}], RC.settings())
        self.assertEqual(ev["readings"], [])
        with self.assertRaises(ValueError):
            self.ask(RC, "number", "yes")


class WordsTests(Silent, SimpleTestCase):
    def test_ordinary_questions_get_an_answer_without_a_model(self):
        for text, part in (
            ("What is impedance?", "moving signal"),
            ("explain it differently", "Think of"),
            ("why do we need filters in real life?", "Tone knobs"),
            ("is this the same as in my lab sheet?", "course lab"),
            ("how is this different from the diode circuit?", "direction"),
            ("does the capacitor block DC?", "in full"),
            ("how much is the output?", "1.69"),
            ("what did I get wrong last time?", "nothing on record"),
        ):
            with self.subTest(text=text):
                self.assertIn(part, agent.answer(ctx(RC, text))["say"])

    def test_a_second_i_dont_get_it_gets_another_picture(self):
        first = agent.answer(ctx(RC, "I don't get it"))["say"]
        again = ctx(RC, "I still don't get it")
        again.turns = [f"Tutor: {first}"]
        self.assertNotEqual(agent.answer(again)["say"], first)

    def test_units_are_read_as_words(self):
        self.assertEqual(speech.aloud("1.69 V at 1 kHz, R1 1 kΩ, AC"), "1.69 volts at 1 kilohertz, R 1 1 kiloohms, A C")
        self.assertTrue(plain.spoken_lines())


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
        return next(x for x in Experiment.objects.all() if showcase.key_for(x, showcase.BENCH_KEYS) == key)

    def cards(self):
        """The five taught circuits on the first screen, opened."""
        found = [c for x in self.client.get("/api/tutor/").json()["labs"] for c in x["circuits"] if c["taught"]]
        return [self.post(f"{c['key']}/open").json() for c in found]

    def test_the_five_taught_circuits_run(self):
        cards = self.cards()
        self.assertEqual({x["key"] for x in cards}, set(CIRCUITS))
        self.assertTrue(all(len(x["sim"]["out"]) == 256 for x in cards))

    def test_exploring_never_writes(self):
        self.post("rc-lowpass/simulate", settings={"r": 2200})
        self.post("rc-lowpass/check", reading=2, settings={"f": 100})
        self.post("rc-lowpass/ask", text="double the resistor", settings={})
        self.post("rc-lowpass/oral", question="why", text="the capacitor needs time to charge")
        self.assertEqual((Session.objects.count(), Measurement.objects.count()), (0, 0))

    def test_the_scope_and_the_viva_answer(self):
        r = self.post("rc-lowpass/scope", settings={}).json()
        self.assertEqual([m["id"] for m in r["measures"]], ["output", "delay", "period"])
        self.assertEqual(self.post("rc-lowpass/scope", settings={}, state=r["tidy"]).json(), {"wrong": []})
        plan = self.post("rc-lowpass/scope", settings={}, state=r["power_on"], measure="delay").json()
        self.assertTrue(all(s["clips"]["say"] for s in plan["steps"] if s["say"]))
        self.assertEqual(len(self.post("rc-lowpass/scope", settings={}, deal=3).json()["rounds"]), 3)
        qs = self.post("bjt-bias/viva", settings={}, readings=[{"value": 3.85, "settings": {}}]).json()["questions"]
        self.assertEqual(len(qs), 4)
        r = self.post("bjt-bias/viva", settings={}, question="partner", text="both are right, one used the emitter").json()
        self.assertEqual(len(r["heard"]), 2)
        self.assertEqual((Session.objects.count(), Measurement.objects.count()), (0, 0))

    def test_the_tutor_drives_the_scope_on_request(self):
        r = self.post("rc-lowpass/ask", text="measure the delay", settings={}).json()
        self.assertEqual(r["actions"], [{"scope": "delay"}])
        r = self.post("rc-lowpass/ask", text="put channel 2 at 200 millivolts", settings={}, scope={"v2": 0.5}).json()
        self.assertEqual(r["actions"], [{"turn": {"v2": 0.2}, "at": "v2"}])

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
            ("rc-lowpass/scope", {"state": {"zoom": 2}}),
            ("rc-lowpass/scope", {"measure": "nothing"}),
            ("rc-lowpass/scope", {"deal": "x"}),
            ("rc-lowpass/viva", {"question": "zzz", "text": "a b c"}),
            ("rc-lowpass/ask", {"text": " "}),
        ):
            with self.subTest(path=path, body=body):
                r = self.post(path, **body)
                self.assertEqual(r.status_code, 400)
                self.assertTrue(r.json()["detail"])

    def test_games_over_the_api(self):
        d = self.post("bridge-reservoir/guess", number=1).json()
        r = self.post("bridge-reservoir/guess", number=1, points=d["in"]).json()
        self.assertFalse(r["good"])
        f = self.post("bjt-bias/fault").json()
        self.assertNotIn("truth", json.dumps(f))
        m = self.post("bjt-bias/fault", token=f["token"], probe="in").json()
        self.assertEqual(len(m["wave"]), 256)
        self.assertIn("truth", self.post("bjt-bias/fault", token=f["token"], suspect="none", done=["in"]).json())
        for body in ({"token": "x", "probe": "in"}, {"token": f["token"], "probe": "zz"}, {"token": f["token"], "suspect": "zz"}):
            self.assertEqual(self.post("bjt-bias/fault", **body).status_code, 400)
        self.assertEqual(self.post("rc-lowpass/fault", token=f["token"], probe="in").status_code, 400)
        self.assertEqual((Session.objects.count(), Measurement.objects.count()), (0, 0))

    def test_new_labs_save_to_the_right_reading(self):
        for key, value in (("bridge-reservoir", 1.86), ("opamp-integrator", 18.4)):
            card = next(x for x in self.cards() if x["key"] == key)
            self.assertTrue(self.post(f"{key}/check", reading=value).json()["saveable"])
            r = self.client.post(f"/api/labs/{card['id']}/measure/", {"idx": card["reading"], "value": str(value)}, format="json")
            self.assertEqual(r.status_code, 200, r.data)
            self.assertEqual(Measurement.objects.latest("pk").status, "inside", key)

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
        self.assertNotIn("diode-halfwave", json.dumps(self.post("ask", text="open the diode lab").json()["actions"]))
        self.assertEqual({x["key"] for x in self.cards()}, {"bridge-reservoir", "bjt-bias", "opamp-integrator"})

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
        self.assertEqual(self.client.post("/api/tutor/bjt-bias/photo/", {}).status_code, 400)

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

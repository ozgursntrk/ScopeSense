"""Can the language models follow a student? 30 sentences with a known right action, and
12 answers in a lab viva with a known set of ideas.

    python tools/test_brain.py            every brain that is switched on
    python tools/test_brain.py qwen       only the local one

The app itself runs clear orders without a model. Here that shortcut is off, to test the model.
Uses about 75 Gemini calls from the daily limit.
"""

import sys
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bench  # noqa: E402

RC, DIODE, BJT = "rc-lowpass", "diode-halfwave", "bjt-bias"
CASES = [
    (RC, "Make the resistor twice as big", {"set": {"r": 2000}}),
    (RC, "Could you put a 2.2 kiloohm resistor in there", {"set": {"r": 2200}}),
    (RC, "What happens at five kilohertz?", {"set": {"f": 5000}}),
    (RC, "Slow the signal down to 100 hertz", {"set": {"f": 100}}),
    (RC, "I want exactly one volt peak to peak at the output, which resistor do I need?", "find"),
    (RC, "Give me a filter that cuts off at 500 hertz", "find"),
    (RC, "Why is the orange line late?", "talk"),
    (RC, "I don't get what the capacitor is doing", "talk"),
    (RC, "My scope shows two volts, is that right?", "check"),
    (RC, "Can I try it with my hand?", {"source": "hand"}),
    (RC, "Test me on this", {"oral": True}),
    (RC, "Show me the equations", {"math": True}),
    (DIODE, "Turn the input up to eight volts", {"set": {"a": 8}}),
    (DIODE, "Use a tiny half volt signal", {"set": {"a": 0.5}}),
    (DIODE, "Where did the bottom half go?", "talk"),
    (DIODE, "Why doesn't it reach five volts?", "talk"),
    (DIODE, "I measured ten volts peak to peak", "check"),
    (DIODE, "Swap the load for ten kiloohms", {"set": {"r": 10000}}),
    (DIODE, "Teach me from the beginning", {"lesson": True}),
    (DIODE, "Put everything back", {"reset": True}),
    (DIODE, "Let me hear a voice through this", {"source": "voice"}),
    (BJT, "Set R C to 2.2 k", {"set": {"rc": 2200}}),
    (BJT, "Get the collector to six volts", "find"),
    (BJT, "Why does the output drop when I push the base?", "talk"),
    (BJT, "My meter says 3.85 volts", "check"),
    (BJT, "What does saturated mean?", "talk"),
    (BJT, "Which part is the emitter resistor?", {"point": "RE"}),
    (BJT, "Make R2 sixty eight kiloohms", {"set": {"r2": 68000}}),
    (None, "I want to learn about diodes", {"lab": DIODE}),
    (None, "Open the transistor one", {"lab": BJT}),
]

# (lab, question, what the student says, the ideas that are really in it)
VIVA = [
    (RC, "number", "because it takes a while until the capacitor is full", {"time"}),
    (RC, "number", "the resistor eats some of the voltage", set()),
    (RC, "number", "before it can fill up the signal already goes the other way", {"time", "turn"}),
    (RC, "predict", "it goes down since there is hardly any time left for charging", {"way", "why"}),
    (RC, "predict", "it stays the same I think", set()),
    (RC, "late", "the resistor and the capacitor together", {"parts"}),
    (DIODE, "number", "the diode takes it, it needs that to open", {"diode", "open"}),
    (DIODE, "flat", "the diode does not let anything through in that direction", {"block"}),
    (DIODE, "flat", "because the resistor is too small", set()),
    (BJT, "partner", "they are both right, it depends on where you put the black wire", {"both", "ground"}),
    (BJT, "predict", "it falls because more current means more drop over the collector resistor", {"way", "why"}),
    (BJT, "middle", "so that the signal can go up and also down", {"room"}),
]


def passed(want, r):
    steps = " ".join(r["steps"])
    if r["source"] == "Built in":
        return False
    if want == "talk":
        return bool(r["say"]) and not any("set" in a for a in r["actions"])
    if want == "find":
        return "times to find" in steps
    if want == "check":
        return "Compared the reading" in steps
    if "set" in want:
        k, v = next(iter(want["set"].items()))
        return any(abs(a["set"].get(k, 1e99) - v) <= 0.03 * v for a in r["actions"] if "set" in a)
    return want in r["actions"]


def main():
    bench.prepare()
    from lab.tutor import agent, brains, rules, viva
    from lab.tutor.circuits import CIRCUITS
    from lab.tutor.tools import Context

    only = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    for brain in (b for b in brains.BRAINS if only in b.name.lower()):
        if not brain.ready():
            print(f"\n{brain.name} is switched off.")
            continue
        print(f"\n{brain.name}")
        good, times = 0, []
        with patch.object(brains, "BRAINS", [brain]), patch.object(rules, "command", lambda ctx: None):
            for key, text, want in CASES:
                brain.down_until = 0
                c = CIRCUITS[key] if key else None
                t = time.perf_counter()
                r = agent.answer(Context(circuit=c, values=c.settings() if c else {}, question=text))
                times.append(time.perf_counter() - t)
                ok = passed(want, r)
                good += ok
                print(f"  {'ok ' if ok else 'NO '} {times[-1]:5.1f} s  {text}\n              {r['say'][:110]}")
                if "Gemini" in brain.name:
                    time.sleep(4)  # stay under the free per-minute limit
            heard = 0
            for key, qid, text, want in VIVA:
                brain.down_until = 0
                c = CIRCUITS[key]
                r = viva.listen(c, viva.evidence_of(c, [], c.settings()), qid, text, [], ["Ada", "Bob"])
                got = {h["id"] for h in r["heard"]}
                ok = got == want and r["source"] != agent.SOURCE_RULES
                heard += ok
                print(f"  {'ok ' if ok else 'NO '} viva   {text}\n              {r['reply'][:110]}")
                if "Gemini" in brain.name:
                    time.sleep(4)
        times.sort()
        print(f"\n  {good} of {len(CASES)} right. Typical answer {times[len(times) // 2]:.1f} s, slowest {times[-1]:.1f} s.")
        print(f"  {heard} of {len(VIVA)} viva answers understood exactly.")
        print("  27 or more: trust it in the demo. Fewer: lean on the buttons and clear orders.")


if __name__ == "__main__":
    main()

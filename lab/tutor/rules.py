"""The built-in brain. No model, no network. It knows commands and the common questions."""

import re

from .tools import nice

NUMBER = r"(\d+(?:[.,]\d+)?)\s*(k|m|kilo|mega|milli)?\s*-?\s*(ohms?|Ω|hertz|hz|volts?|v|percent|%)?(?![a-z0-9])"
SCALE = {"k": 1e3, "kilo": 1e3, "mega": 1e6, "milli": 1e-3}
WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "twenty": 20, "fifty": 50, "hundred": 100,
}  # fmt: skip
PARAMS = {
    "rc-lowpass": {"r": r"resist|\br ?1\b|\br one\b|pipe", "f": r"frequen|hertz|\bhz\b|signal|input|\bit\b"},
    "diode-halfwave": {"r": r"resist|\br ?1\b|load", "a": r"input|amplitude|peak|signal|volt|\bit\b"},
    "bjt-bias": {
        "rc": r"\br ?c\b|collector resist|top resist",
        "r2": r"\br ?2\b|\br two\b|resist|base|push|handle|\bit\b",
    },
}
GOALS = {
    "rc-lowpass": [(r"cut.?off|corner", "r", "cutoff_hz"), (r"output|out\b", "r", "output_vpp")],
    "diode-halfwave": [(r"output|out\b|peak", "a", "output_peak"), (r"current", "r", "peak_current_ma")],
    "bjt-bias": [(r"current", "r2", "collector_current_ma"), (r"collector|output|out\b", "r2", "collector_v")],
}

# (pattern, part to point at, simple answer, deeper answer)
TOPICS = {
    "rc-lowpass": [
        (r"prov|both|same|which (one|wire)|ambig", "in", "At low frequency the input and the output look the same, so one number can't tell you which wire you touched.",
         "Raise the frequency until the two separate, then measure again."),
        (r"(remove|without|unplug|take out).*(capacit|c1)", "C1", "Without the capacitor nothing slows the signal down. The output would copy the input.", ""),
        (r"(how much|what is|how many).*(phase|late|delay|lag)", "C1", "It arrives about {delay_us:.0f} microseconds late. That is {lag:.0f} degrees.", ""),
        (r"cut.?off|corner|3 ?db", "R1", "The cutoff is {cutoff_hz:.0f} Hz. Below it signals pass, above it they shrink.",
         "At the cutoff the output is 0.707 of the input and lags by 45 degrees."),
        (r"late|lag|delay|phase|shift|behind", "C1", "The capacitor needs time to charge, so the output always runs late.",
         "Right now it lags by {lag:.0f} degrees, about {delay_us:.0f} microseconds."),
        (r"resist|r1|pipe", "R1", "R1 limits how fast charge reaches the capacitor. Bigger R1, slower output.",
         "The time constant is R1 times C1."),
        (r"capacit|c1|bucket", "C1", "C1 stores charge. Its voltage is the output, and it can't jump.",
         "The current into it sets how fast its voltage changes."),
        (r"probe|where.*(measure|connect)|which (node|point)", "out", "Measure at the output, across C1, with the black lead on ground.",
         "At low frequency the input looks the same, so check at 1 kHz or higher."),
        (r"why|small|shrink|keep up|less|lower|happen", "C1", "The input turns around before the capacitor can fill, so the output never gets all the way.",
         "At this setting {passed_percent:.0f}% of the signal gets through."),
        (r"use|real|life|where", "out", "Tone knobs, noise filters and sensor inputs all use this circuit.", ""),
    ],
    "diode-halfwave": [
        (r"revers|backward|flip|turn.*around", "D1", "Turn the diode around and you keep the bottom half. The output would go negative.", ""),
        (r"current|amp", "R1", "The current peaks at {peak_current_ma:.2f} mA, at the top of each bump.", "It is the output voltage divided by R1."),
        (r"drop|gap|0\.6|0\.7|less than|lower|lost|missing volt", "D1", "Opening the diode costs {diode_drop:.2f} V, so the output peaks at {output_peak:.2f} V.",
         "The drop grows slowly with current. It is not a fixed number."),
        (r"negative|half|below|flat|zero|other", "D1", "When the input goes negative the diode shuts. No current, no voltage.",
         "The diode is reverse biased, so the resistor pulls the output to zero."),
        (r"diode|d1|valve|arrow", "D1", "The diode lets current through in the direction of its arrow, and blocks it the other way.", ""),
        (r"capacit|smooth|steady|ripple", "R1", "Put a capacitor across R1. It fills on each bump and holds the voltage up in between.", ""),
        (r"probe|where.*(measure|connect)", "out", "Measure across R1, on the far side of the diode, with the black lead on ground.", ""),
        (r"why|happen|clip|distort|shape", "D1", "The diode passes only the positive half, so half of the signal is missing.",
         "It conducts for about {conducting_percent:.0f}% of each cycle."),
        (r"use|real|life|charger|where", "out", "Chargers and power supplies start with a step like this.", ""),
    ],
    "bjt-bias": [
        (r"gain|how much bigger|amplif.*much", "RC", "Roughly RC divided by RE, so about {ratio:.1f} times, and upside down.",
         "That rule of thumb ignores the small resistance inside the emitter."),
        (r"\bv ?c ?e\b|3\.85|emitter", "Q1", "Collector to emitter is {vce:.2f} V. Collector to ground is {collector_v:.2f} V. The lab wants the second one.",
         "The difference is the {emitter_v:.2f} V across RE."),
        (r"satur|stuck|fully open|bottom", "Q1", "Saturated means the transistor is fully open. The output can't fall any further.",
         "It happens when collector and emitter are almost at the same voltage."),
        (r"base|handle|small|tiny|control", "in", "The base takes {base_current_ua:.1f} µA and steers {collector_current_ma:.2f} mA.",
         "That ratio is the current gain."),
        (r"bias|divider|r1|r2|rest", "R2", "R1 and R2 hold the base at {base_v:.2f} V. That sets where the output rests.", ""),
        (r"\bre\b|stead|temperature|drift", "RE", "RE pushes back. If the current grows, the emitter rises and closes the transistor a little.", ""),
        (r"probe|where.*(measure|connect)", "out", "Red lead on the collector, black lead on ground. Not on the emitter.", ""),
        (r"why|fall|drop|upside|invert|opposite|happen", "RC", "More current loses more voltage in RC, so less is left at the output.",
         "RC drops {rc_drop:.2f} V right now."),
        (r"use|real|life|amplif|where", "out", "This is the heart of a microphone amplifier.", ""),
    ],
}  # fmt: skip

LABS = (
    ("rc-lowpass", r"\brc\b|filter|low.?pass|capacitor|frequenc"),
    ("diode-halfwave", r"diode|rectif|charger|half.?wave"),
    ("bjt-bias", r"transistor|\bbjt\b|bias|amplif|collector"),
)


def digits(text):
    """'two point two kilo ohms' -> '2.2 kilo ohms'. Good enough for spoken values."""
    text = text.lower().replace("μ", "u").replace("kiloohm", "kilo ohm").replace("kilohertz", "kilo hertz")
    text = re.sub(r"\b(" + "|".join(WORDS) + r")\b", lambda m: str(WORDS[m[1]]), text)
    text = re.sub(r"(\d+)\s+point\s+(\d+)", r"\1.\2", text)
    text = re.sub(r"(\d+) 100\b", lambda m: str(int(m[1]) * 100), text)
    return re.sub(r"(\d+) thousand\b", lambda m: str(int(m[1]) * 1000), text)


def quantity(text):
    found = None
    for m in re.finditer(NUMBER, text):
        if re.search(r"[a-z]$", text[: m.start()]):  # the 1 in R1
            continue
        prefix = m[2] or ""
        value = float(m[1].replace(",", ".")) * SCALE.get(prefix, 1e-3 if prefix == "m" else 1)
        found = value, (m[3] or "")
    return found


def param_for(ctx, text, unit=""):
    options = PARAMS[ctx.circuit.key]
    if unit in ("hz", "hertz") and "f" in options:
        return "f"
    if unit.startswith("v") and "a" in options:
        return "a"
    return next((p for p, words in options.items() if re.search(words, text)), None)


def command(ctx):
    """A plan for a clear order, or None. These never need a language model."""
    t = digits(ctx.question)
    call = lambda tool, **k: {"tool": tool, **k}  # noqa: E731
    yes_no = re.match(r"\s*(is|are|does|do|did|was|will|isn't|doesn't)\b", t)
    if ctx.circuit is None:
        for key, words in LABS:
            if re.search(words, t):
                plan = [call("open_lab", query=key)]
                if re.search(r"teach|explain|lesson|learn|how|why|what", t):
                    plan.append(call("play_lesson"))
                return plan
        return None
    got = quantity(t)
    if got and re.search(r"\b(measured?|read|reading|got|get|see|scope (says|shows))\b", t) and re.search(r"\bi\b|scope|my", t):
        return [call("check_reading", value=got[0])]
    if got and yes_no and re.search(r"right|correct|ok\b|okay|normal|expected|good", t):
        return [call("check_reading", value=got[0])]
    if got and re.search(r"find|which|what (value|resist)|need|want|so that|give|make|set|get", t):
        for words, param, fact in GOALS[ctx.circuit.key]:
            if re.search(words, t):
                target = got[0] * (1000 if fact.endswith("_ma") and got[0] < 0.1 else 1)
                return [call("find_value", param=param, query=fact, value=target)]
    param = param_for(ctx, t, got[1] if got else "")
    if param and not yes_no and not re.match(r"\s*(why|how (does|do|is|much|many))", t):
        now = ctx.values[param]
        percent = re.search(r"by (\d+) ?(%|percent)", t)
        if percent:
            less = re.search(r"smaller|lower|decreas|reduc|\bdown\b|less", t)
            return [call("change_part", param=param, value=now * (1 + (-1 if less else 1) * int(percent[1]) / 100))]
        for words, factor in (
            (r"\bdoubl|twice", 2), (r"\bhal(f|ve)", 0.5), (r"tripl", 3),
            (r"\b(5|10) times", None), (r"bigger|larger|higher|increase|raise|\bup\b|faster|more", 2),
            (r"smaller|lower|decrease|reduce|\bdown\b|slower|less", 0.5),
        ):  # fmt: skip
            if re.search(words, t):
                if got and not re.search(r"times", t) and got[0]:
                    break
                factor = factor or float(re.search(r"\b(5|10) times", t)[1])
                if param == "r2" and factor in (2, 0.5) and not re.search(r"doubl|twice|hal", t):
                    factor = 1.3 if factor == 2 else 0.75  # the base is a sensitive handle
                return [call("change_part", param=param, value=now * factor)]
        if got and re.search(r"=|\bto\b|\bset\b|\bmake\b|\bat\b|what if|try|chang|use|with|\bis\b", t):
            return [call("change_part", param=param, value=got[0])]
    for words, tool in (
        (r"\breset|start over|go back|undo|original", "reset"),
        (r"freeze|pause|hold on|^stop\b|stop (it|the signal)", "freeze"),
        (r"(continue|resume|back to|go on with)( the lesson)?$|^(continue|go on|next)$", "resume_lesson"),
        (r"\b(play|run|resume|unfreeze)\b(?!.*lesson)|keep going", "run"),
        (r"\bmath|formula|equation|derive|calculat", "show_math"),
        (r"quiz|test me|exam|ask me|question me", "quiz_me"),
        (r"neural|beat|game|challenge", "beat_the_net"),
        (r"\bhear|listen|sound|my voice", "hear_it"),
        (r"\bhand\b|mouse|be the signal|camera", "hand_signal"),
        (r"teach me|lesson|explain (this|the) (circuit|lab)|how does (this|it) work|from the (start|beginning)", "play_lesson"),
    ):  # fmt: skip
        if re.search(words, t):
            return [call(tool)]
    return None


def after(ctx, steps):
    """One spoken sentence for a finished plan, built from its numbers."""
    f = {}
    for s in steps:
        f.update(s.facts)
    if not f:
        last = steps[-1].actions[0] if steps and steps[-1].actions else {}
        if last.get("lesson") == "resume":
            return "Where were we."
        if "lab" in last:
            return f"Here is the {ctx.circuit.title}. It is already running."
        return {
            "lesson": "Let's walk through it.",
            "math": "Here is the math, with your numbers in it.",
            "oral": "Say it in your own words. Three questions.",
            "net": "You against the neural network. Five waveforms.",
            "reset": "Back to where we started.",
            "hold": "Frozen. Drag the paper to look around.",
            "play": "And it moves again.",
        }.get(next(iter(last), ""), "") or {
            "hand": "You are the signal now. Move up and down.",
            "voice": "Let's hear what this circuit does to a voice.",
        }.get(last.get("source"), "Done.")
    if "verdict" in f:
        return f["meaning"]
    if "reachable_low" in f:
        return f"I can't get there with that part alone. It reaches from {f['reachable_low']:.3g} to {f['reachable_high']:.3g}."
    if "handout" in f:
        return f["handout"][:220]
    k = ctx.circuit.key
    p = next((p for p in ctx.circuit.params if p.label == f.get("part")), None)
    label = p and (p.label if p.label[1:2].isupper() or p.label[-1].isdigit() else f"the {p.label.lower()}")
    start = f"With {label} at {nice(f['part_now'], p.unit)}, " if p else ""
    limit = " " + f["note"] if f.get("note") else ""
    if k == "rc-lowpass":
        was = f.get("output_vpp_before")
        if f.get("runs"):
            return f"{start}the cutoff is {f['cutoff_hz']:.0f} Hz and the output is {f['output_vpp']:.2f} Vpp."
        verb = "stays at" if was is None else "shrinks to" if f["output_vpp"] < was else "grows to"
        return f"{start}the output {verb} {f['output_vpp']:.2f} Vpp.{limit}"
    if k == "diode-halfwave":
        return f"{start}the output peaks at {f['output_peak']:.2f} V.{limit}"
    tail = " The transistor is saturated." if f.get("region") == "saturated" else ""
    return f"{start}the collector rests at {f['collector_v']:.2f} V.{tail}{limit}"


def topic(ctx):
    """An answer to a question, or None."""
    if ctx.circuit is None:
        return None
    t, facts = digits(ctx.question), ctx.facts
    values = {**facts, "lag": -facts.get("phase_deg", 0), "ratio": ctx.values.get("rc", 0) / 1000}
    asked = re.match(r"what (does|do|is) (the )?(.+?)( do here| do| for)?[?.!]*$", ctx.question.strip().lower())
    if asked:  # a click on "Ask about it" names the part exactly
        for part, info in ctx.circuit.parts.items():
            if info["name"].lower() == asked[3]:
                return part, info["is"], ""
    for words, part, short, more in TOPICS[ctx.circuit.key]:
        if re.search(words, t):
            return part, short.format(**values), more.format(**values)
    return None


FIXED = {
    "rc-lowpass": (r"capacit|\bc ?1\b", "C1 stays at 100 nF in this lab. Changing R1 does the same job."),
    "diode-halfwave": (r"diode|\bd ?1\b|frequen", "That part is fixed in this lab. You can change the input and R1."),
    "bjt-bias": (r"\br ?1\b|\br ?e\b|supply|transistor", "That part is fixed in this lab. You can change R2 and RC."),
}


def small_talk(ctx):
    """Short human answers that need neither a model nor a circuit."""
    t = digits(ctx.question).strip(" ?.!")
    if re.search(r"^(thanks|thank you|thx|cool|great|nice|ok|okay|got it)\b", t) and len(t.split()) < 6:
        return "Any time. What do you want to try next?"
    if re.search(r"\b(again|repeat|say that|what did you say)\b", t) and len(t.split()) < 7:
        last = next((x[7:] for x in reversed(ctx.turns) if x.startswith("Tutor: ")), "")
        return last or "Press play and I'll start from the beginning."
    if re.search(r"^(hi|hello|hey)\b|what can you do|who are you|^help", t):
        if ctx.circuit is None:
            return "I teach circuits by running them. Ask about a filter, a diode or a transistor."
        return "Ask me why something happens, tell me to change a part, or give me a reading to judge."
    if ctx.circuit and re.search(r"\b(set|change|make|increase|decrease|raise|lower|double|halve|swap|replace)\b", t):
        words, answer = FIXED[ctx.circuit.key]
        if re.search(words, t) and not param_for(ctx, re.sub(words, "", t)):
            return answer
    return None

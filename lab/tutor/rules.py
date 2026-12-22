"""The built-in brain. No model, no network. It knows commands and the common questions."""

import re

from . import scope
from . import words as plain
from .tools import nice

NUMBER = r"(\d+(?:[.,]\d+)?)\s*(k|m|kilo|mega|milli|micro|u)?\s*-?\s*(ohms?|farads?|f\b|Ω|hertz|hz|volts?|v|percent|%)?(?![a-z0-9])"
SCALE = {"u": 1e-6, "micro": 1e-6, "k": 1e3, "kilo": 1e3, "mega": 1e6, "milli": 1e-3}
WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "twenty": 20, "fifty": 50, "hundred": 100,
}  # fmt: skip
PARAMS = {
    "rc-lowpass": {"r": r"resist|\br ?1?\b|\br one\b|pipe", "f": r"frequen|hertz|\bhz\b|signal|input|\bit\b"},
    "diode-halfwave": {"r": r"resist|\br ?1?\b|load", "a": r"input|amplitude|peak|signal|volt|\bit\b"},
    "bridge-reservoir": {
        "c": r"capacit|\bc ?1\b|reservoir|tank|farad",
        "rl": r"\br ?l\b|load|resist|\bit\b",
    },
    "opamp-integrator": {
        "rf": r"\br ?f\b|resist|feedback|leak",
        "f": r"frequen|hertz|\bhz\b|signal|input|\bit\b",
    },
    "bjt-bias": {
        "rc": r"\br ?c\b|collector resist|top resist",
        "r2": r"\br ?2\b|\br two\b|resist|base|push|handle|\bit\b",
    },
}
GOALS = {
    "rc-lowpass": [(r"cut.?off|corner", "r", "cutoff_hz"), (r"output|out\b", "r", "output_vpp")],
    "diode-halfwave": [(r"output|out\b|peak", "a", "output_peak"), (r"current", "r", "peak_current_ma")],
    "bridge-reservoir": [(r"ripple|output|out\b", "c", "output_vpp"), (r"current", "rl", "load_current_ma")],
    "opamp-integrator": [(r"output|out\b|ramp|swing", "f", "output_vpp")],
    "bjt-bias": [(r"current", "r2", "collector_current_ma"), (r"collector|output|out\b", "r2", "collector_v")],
}

# (pattern, part to point at, simple answer, deeper answer)
TOPICS = {
    "rc-lowpass": [
        (r"prov|both|same|which (one|wire)|ambig", "in", "At low frequency the input and the output look the same, so one number can't tell you which wire you touched.",
         "Raise the frequency until the two separate, then measure again."),
        (r"block|\bdc\b|steady|constant", "C1", "A steady voltage fills the capacitor once, and then no more current flows. So it arrives at the output in full.", ""),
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
    "bridge-reservoir": [
        (r"why.*four|4 diodes|bridge|which diode|pair|both half|full.?wave", "D1", "The diodes work in pairs. Whichever side is high, two of them send it to the same output.",
         "D1 and D4 carry one half, D2 and D3 carry the other."),
        (r"drop|gap|lost|less than|lower than|missing volt", "D1", "The current passes two diodes on every trip, so the peak loses {two_diode_drops:.2f} V.", "A single diode would lose only half of that."),
        (r"why.*(100|twice|double)|how often|hundred", "out", "Both halves of the wave refill the tank, so it is topped up twice in every cycle.", "At 50 Hz that means one refill every 10 milliseconds."),
        (r"(remove|without|unplug|take out).*(capacit|c ?1|reservoir)", "C1", "Without the reservoir the output falls to zero between the bumps.", ""),
        (r"ripple|smooth|steady|flat|sag|dip|bump", "C1", "The ripple is {output_vpp:.2f} Vpp. It is how far the tank drains before the next refill.",
         "A bigger capacitor or a lighter load makes it smaller."),
        (r"current|pulse|amp", "RL", "The load takes about {load_current_ma:.1f} mA all the time. The diodes refill the tank in short pulses.", "They conduct for only {charging_percent:.0f}% of the time."),
        (r"capacit|c ?1|reservoir|tank", "C1", "C1 is a tank. It fills at every peak and feeds the load in between.", ""),
        (r"load|\br ?l\b|resist", "RL", "RL stands for whatever you power. A smaller resistor drains the tank faster.", ""),
        (r"probe|where.*(measure|connect)|ac coupl", "out", "Measure across the load. Use AC coupling if you only want the ripple.", ""),
        (r"why|happen|shape", "C1", "Between two peaks the diodes are shut, and the tank alone feeds the load. So the output sags a little.", ""),
        (r"use|real|life|charger|where", "out", "This is inside almost every simple power supply.", ""),
    ],
    "opamp-integrator": [
        (r"virtual|zero volts|same voltage|minus|inverting|ground", "inv", "The op-amp moves its output until this point sits at zero. So it acts like ground, without being connected to it.", ""),
        (r"why.*(ramp|triangle|straight|line)|ramp|triangle|slope", "CF", "A steady input gives a steady current. A steady current fills the capacitor at a steady rate. That is a straight ramp.",
         "The steepest part climbs {steepest_v_per_ms:.0f} volts every millisecond."),
        (r"upside|invert|opposite|down when", "out", "Current flows in, so the output must pull the other side of the capacitor down. That turns the ramp upside down.", ""),
        (r"(remove|without|unplug|take out).*(resist|r ?f)|drift|leak|r ?f\b|feedback resist", "RF", "RF lets the sum leak away slowly. Without it, the smallest offset would push the output to the supply.",
         "It leaks with a time constant of {leak_time_ms:.2g} milliseconds."),
        (r"curve|bent|round|not straight", "RF", "The leak through RF bends the ramp. The higher the output, the faster it leaks.", ""),
        (r"smaller|shrink|frequen|fast|high", "CF", "A faster square wave leaves less time to climb, so the ramp stays smaller.", ""),
        (r"capacit|c ?f", "CF", "CF collects the input current. The voltage across it is the sum so far.", ""),
        (r"resist|r ?i|current", "RI", "RI turns 2 V into a steady 2 mA, because its other end sits at zero volts.", ""),
        (r"op.?amp|amplif|triangle symbol|u ?1", "U1", "The op-amp pushes its output wherever it must, to keep its two inputs equal.", ""),
        (r"probe|where.*(measure|connect)", "out", "Measure at the output of the op-amp, with the black lead on ground.", ""),
        (r"why|happen|shape|add|sum|integra", "CF", "The capacitor adds up the input over time. High input, the output keeps moving. That is an integral.", ""),
        (r"use|real|life|where", "out", "Integrators turn acceleration into speed, and they measure charge and light.", ""),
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
    ("bridge-reservoir", r"bridge|reservoir|ripple|smooth|full.?wave|power suppl|charger"),
    ("opamp-integrator", r"op.?amp|integrat|ramp|virtual ground"),
    ("rc-lowpass", r"\brc\b|filter|low.?pass|capacitor|frequenc"),
    ("diode-halfwave", r"diode|rectif|half.?wave"),
    ("bjt-bias", r"transistor|\bbjt\b|bias|amplif|collector"),
)


# "In one sentence, why does it get hot?" has a number, but nobody measured it.
COUNTED = r"\b(in |give me |tell me )?(just |only |about )?(\d+|a|one|two|three|a few) (short |simple |more )?(sentences?|words?|lines?|things?|steps?|reasons?|examples?|minutes?|questions?|time)\b"


# "Lower than the expected one" has no number either.
PRONOUN = r"(?<!\bto )(?<!\bat )(?<!\bis )(?<!\bgot )(?<!\bread )(?<!\bchannel )(?<!\br )(?<!\bby )(?<!\bmeasured )\bone\b(?! (point|kilo|mega|milli|micro|volt|ohm|hertz|hz|k|v|hundred|thousand|farad|percent|period|wave))"


def digits(text):
    """'two point two kilo ohms' -> '2.2 kilo ohms'. Good enough for spoken values."""
    text = text.lower().replace("μ", "u").replace("µ", "u").replace("microfarad", "micro farad").replace("kiloohm", "kilo ohm").replace("kilohertz", "kilo hertz")
    text = re.sub(COUNTED, "", text)
    text = re.sub(PRONOUN, "it", text)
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


def measured(text):
    """The reading in "I got 0.19 volts at 1.2k": the first number with volts, or the first number."""
    all_of = [m for m in re.finditer(NUMBER, text) if not re.search(r"[a-z]$", text[: m.start()])]
    m = next((m for m in all_of if (m[3] or "").startswith("v")), all_of[0] if all_of else None)
    return float(m[1].replace(",", ".")) * SCALE.get(m[2] or "", 1e-3 if m[2] == "m" else 1) if m else None


def general(ctx):
    """A circuit without a hand-made lesson. Its words come from its own parts."""
    return ctx.circuit is not None and getattr(ctx.circuit, "generic", False)


def param_for(ctx, text, unit=""):
    options = PARAMS.get(ctx.circuit.key) or ctx.circuit.words
    for start, names in (("h", ("f", "frequency")), ("v", ("a", "amplitude")), ("f", ("c",))):
        if unit.startswith(start):
            hit = next((n for n in names if n in options), None)
            if hit:
                return hit
    return next((p for p, words in options.items() if re.search(words, text)), None)


# "Open experiment 5", "take me to the comparator", "I want to learn about diodes", "next circuit".
GO = (
    r"^\W*(?:please |ok(?:ay)? |so |now |hey |can you |could you |would you |can we |let'?s |i(?: want| need| would like|'d like) to |just )*"
    r"(open|go(?: back)?(?: to)?|take me(?: back)?(?: to)?|bring me|bring up|switch to|jump to|move (?:on )?to|start|show me|see|do|try|"
    r"learn|study|practi[cs]e|work on|teach me|next|previous)\b"
)
STUDY = r"learn|study|teach|practi[cs]e"
PAGE_WORDS = (("prelab", r"pre.?lab"), ("scope", r"\bscope\b|oscilloscope"), ("report", r"\breport\b"), ("measure", r"\breadings?\b|\bmeasure"))


def travel(ctx, t):
    """A plan if the sentence is an order to open another lab or circuit. A question is not an order."""
    go = re.match(GO, t)
    if not go or re.search(r"\bwhy\b|\bcompar|differen|\bwhen\b|\bif\b", t) or (re.search(r"\bhow\b|\bwhat\b", t) and not re.search(r"teach me|learn", t)):
        return None
    if ctx.world is None:  # only the five taught circuits exist
        key = next((key for key, words in LABS if re.search(words, t)), None)
        here = getattr(ctx.circuit, "key", None)
        if key is None or key == here or (here and not general(ctx)) or (here and not re.search(STUDY, go[1])):
            return None
        plan = [{"tool": "go_to", "query": key}]
        return [*plan, {"tool": "play_lesson"}] if re.search(STUDY, go[1]) else plan
    here = getattr(ctx.circuit, "key", None)
    place, whole = ctx.world.find(t, here)
    if place is None or (place.key == here and here):
        return None
    if here and whole and not re.search(r"\b(experiment|lab|exp)s?\b", t) and not re.search(STUDY + r"|open|go|take|switch", go[1]):
        return None  # "show me the transistor" means the one on this paper
    page = next((name for name, words in PAGE_WORDS if re.search(words, t)), "study" if re.search(STUDY, go[1]) else "")
    trip = {"tool": "go_to", "query": place.code, "page": page, "whole": whole}
    return [trip, {"tool": "play_lesson"}] if page == "study" and place.lesson else [trip]


def command(ctx):
    """A plan for a clear order, or None. These never need a language model."""
    t = digits(ctx.question)
    call = lambda tool, **k: {"tool": tool, **k}  # noqa: E731
    yes_no = re.match(r"\s*(is|are|does|do|did|was|will|isn't|doesn't)\b", t)
    trip = travel(ctx, t)
    if trip or ctx.circuit is None:
        return trip
    if re.search(r"\bviva\b|both of us|(question|examine|ask|test) (us|me and|both)|oral exam", t):
        return [call("no_lesson_yet" if general(ctx) else "start_viva")]
    if not scope.works(ctx.circuit) and re.search(r"\b(scope|oscilloscope|measure)\b", t):
        return [call("enter_reading")]  # nothing moves here, so a meter is enough
    turn = scope.order(ctx.circuit, t, ctx.scope)
    if turn and not (turn[0] == "scope_open" and re.match(r"\s*(why|how|does|do|is|are)\b", t)):
        tool, details = turn
        return [call("scope_turn", **details) if tool == "scope_set" else call(tool, **details)]
    got = quantity(t)
    if got and re.search(r"\b(measured?|read|reading|got|get|see|scope (says|shows))\b", t) and re.search(r"\bi\b|scope|my", t):
        return [call("enter_reading" if general(ctx) and ctx.world is None else "check_reading", value=measured(t))]
    if got and yes_no and re.search(r"right|correct|ok\b|okay|normal|expected|good", t):
        return [call("enter_reading" if general(ctx) and ctx.world is None else "check_reading", value=measured(t))]
    if got and re.search(r"find|which|what (value|resist)|need|want|so that|give|make|set|get", t):
        for words, param, fact in GOALS.get(ctx.circuit.key, ()):
            if re.search(words, t):
                target = got[0] * (1000 if fact.endswith("_ma") and got[0] < 0.1 else 1)
                return [call("find_value", param=param, query=fact, value=target)]
    param = param_for(ctx, t, got[1] if got else "")
    if param and not yes_no and not re.match(r"\s*(why|how (does|do|is|much|many))", t) and "instead" not in t:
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
        if got and param == "c" and got[0] >= 1:
            got = (got[0] * 1e-6, "f")  # "make it 100" can only mean microfarads here
        if got and re.search(r"=|\bto\b|\bset\b|\bmake\b|\bat\b|what if|try|chang|use|with|\bis\b", t):
            return [call("change_part", param=param, value=got[0])]
    wonders = re.match(r"\s*(why|what|who|which|when|does|do|did|is|are|should|how(?! (do|can) i))\b", t)
    for words, tool in (
        (r"(open|go to|show|back to|fill in|enter|type).*(my |the )?(readings?|measurements?|table)", "enter_reading"),
        (r"pre.?lab|preliminary|warm.?up questions?", "open_prelab"),
        (r"(open|go to|show|write|finish|download).*report|hand (it )?in", "open_report"),
        (r"\breset|start over|go back|undo|original", "reset"),
        (r"freeze|pause|hold on|^stop\b|stop (it|the signal)", "freeze"),
        (r"(continue|resume|back to|go on with)( the lesson)?$|^(continue|go on|next)$", "resume_lesson"),
        (r"\b(play|run|resume|unfreeze)\b(?!.*lesson)|keep going", "run"),
        (r"\bmath|formula|equation|derive|calculat", "show_math"),
        (r"quiz|test me|exam|ask me|question me", "quiz_me"),
        (r"\b(draw|sketch|guess|predict)", "draw_a_guess"),
        (r"\bfault|broken|detective|trouble.?shoot|debug", "find_the_fault"),
        (r"neural|beat|game|challenge", "beat_the_net"),
        (r"\bhear|listen|sound|my voice", "hear_it"),
        (r"\bhand\b|mouse|be the signal|camera", "hand_signal"),
        (r"teach me|lesson|explain (this|the) (circuit|lab)|how does (this|it) work|from the (start|beginning)", "play_lesson"),
    ):  # fmt: skip
        if re.search(words, t) and not (wonders and tool not in ("play_lesson", "show_math")):
            if general(ctx):
                tool = STUDY_INSTEAD.get(tool, tool) if tool != "hand_signal" or ctx.circuit.handy else "no_lesson_yet"
                tool = "no_lesson_yet" if tool in TAUGHT else tool
            return [call(tool)]
    return None


STUDY_INSTEAD = {"quiz_me": "study_explain", "draw_a_guess": "study_predict"}  # outside the five, these are steps of Study
TAUGHT = {"show_math", "hear_it", "quiz_me", "draw_a_guess", "find_the_fault", "start_viva"}  # only the five bench circuits have these
NO_ANSWER = "I don't have a good answer to that. Ask me what a part does, or why the output looks like this."
NOT_YET = "Only the five bench circuits have that. Here you can study with me, move a slider, or open the scope."
STEP_SAYS = {"predict": "Here is the pen. Draw the output you expect.", "explain": "Say it in your own words."}
PAGES = {
    "study": "Let's work through it together.",
    "try": "Move a slider, and watch what happens.",
    "scope": "Here is a scope, wired to this circuit.",
    "play": "Three ways to find out if you really get it.",
    "measure": "Type what you measured. I'll tell you if it fits.",
    "prelab": "These questions come before you build anything.",
    "report": "Write down what you found. The report collects your numbers.",
}
SCOPE_SAYS = {
    "open": "Here is a scope, wired to this circuit.",
    "break": "I turned something it shouldn't be. Find it.",
}


def after(ctx, steps):
    """One spoken sentence for a finished plan, built from its numbers."""
    f = {}
    for s in steps:
        f.update(s.facts)
    if not f:
        last = steps[-1].actions[0] if steps and steps[-1].actions else {}
        if "scope" in last:
            return SCOPE_SAYS[last["scope"]]
        if "step" in last:
            return STEP_SAYS[last["step"]]
        if "mode" in last:
            return PAGES[last["mode"]]
        if "untaught" in last:
            return NOT_YET
        if "viva" in last:
            return "Both of you, then. I'll ask about your own numbers."
        if last.get("lesson") == "resume":
            return "Where were we."
        if "lab" in last:
            return ctx.world.welcome(*ctx.arrived) if ctx.world and ctx.arrived else f"Here is the {ctx.circuit.title}. It is already running."
        return {
            "lesson": "Let's walk through it.",
            "math": "Here is the math, with your numbers in it.",
            "oral": "Say it in your own words. Three questions.",
            "guess": "Here is the pen. Draw the output you expect.",
            "fault": "One part of this circuit is lying. Two measurements to catch it.",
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
    if "scope_said" in f:
        return f["scope_said"]
    if "reachable_low" in f:
        return f"I can't get there with that part alone. It reaches from {f['reachable_low']:.3g} to {f['reachable_high']:.3g}."
    if "handout" in f:
        return f["handout"][:220]
    if general(ctx):
        return changed(ctx, f)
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
    if k == "bridge-reservoir":
        return f"{start}the ripple is {f['output_vpp']:.2f} Vpp around {f['output_mean']:.1f} V.{limit}"
    if k == "opamp-integrator":
        return f"{start}the output swings {f['output_vpp']:.2f} Vpp.{limit}"
    tail = " The transistor is saturated." if f.get("region") == "saturated" else ""
    return f"{start}the collector rests at {f['collector_v']:.2f} V.{tail}{limit}"


def changed(ctx, f):
    """What a changed part did to the thing this lab measures first."""
    p = next((p for p in ctx.circuit.params if p.label == f.get("part")), None)
    start = f"With {p.label if p.label[-1].isdigit() or p.label.isupper() else 'the ' + p.label.lower()} at {nice(f['part_now'], p.unit)}, " if p else ""
    h, was = ctx.circuit.run(ctx.values)["headline"], None
    say = f"{start}{h['label'][0].lower() + h['label'][1:]} is {h['value']:g} {UNIT[h['unit']]}."
    if h["unit"] == "Vpp":
        was = f.get("output_vpp_before")
        verb = "stays at" if was is None else "shrinks to" if f["output_vpp"] < was else "grows to"
        say = f"{start}the output {verb} {f['output_vpp']:.3g} volts, peak to peak."
    return say + (" " + f["note"] if f.get("note") else "")


UNIT = {"Vpp": "volts, peak to peak", "V": "volts", "dB": "decibels", "°": "degrees", "Hz": "hertz"}


def about(ctx):
    """The fallback for a circuit without its own topics: what it is for, and what it does right now."""
    h, name = ctx.circuit.run(ctx.values)["headline"], ctx.circuit.run(ctx.values)["headline"]["label"]
    return ctx.circuit.why[0] or f"{ctx.circuit.summary} Right now, {name[0].lower() + name[1:]} is {h['value']:g} {UNIT[h['unit']]}."


def _measured(ctx, t):
    """Currents, gain and the state of a transistor, straight from the last ngspice run."""
    f = ctx.facts
    part = re.search(r"current.*\b(r[a-z0-9]{0,4})\b", t)
    if part and f"current_in_{part[1]}_ma" in f:
        return f"On average, {f[f'current_in_{part[1]}_ma']:.3g} milliamps flow through {part[1].upper()}."
    if re.search(r"how (big|much|large|high) is the gain|what('s| is) the gain", t) and "gain_db" in f:
        return f"The gain is {f['gain_db']:g} decibels. That makes the output {f['gain_times']:g} times the input."
    if re.search(r"saturat|region|triode|cut.?off|active", t) and re.search(r"\bis\b|which|right now", t):
        state = next(((k[:-7].upper(), v) for k, v in f.items() if k.endswith("_region")), None)
        if state:
            return f"{state[0]} rests in {str(state[1]).lower()} right now. That is what ngspice says for these values."
    return None


def topic(ctx):
    """An answer to a question, or None."""
    if ctx.circuit is None:
        say = plain.meaning(digits(ctx.question))
        return say and ({}, say, "")
    t, facts = digits(ctx.question), ctx.facts
    key = ctx.circuit.key
    if ctx.scope is not None or re.search(scope.OPEN, t):
        found = scope.topic(t)
        if found:
            return {"glow": found[0]}, found[1], ""
    if re.search(r"last time|i (get|got|miss|missed|do|did) wrong|my (mistake|weak)|did i miss", t):
        if ctx.missing:
            return {}, f"Last time one idea was missing: {ctx.missing}. Say quiz me, and we try it again.", ""
        return {}, "I have nothing on record yet. Say quiz me, and I'll remember what was missing.", ""
    if re.search(r"(lab|hand|work).?(sheet|out|book)|manual|same as in (class|the lab|my lab)|course lab", t):
        return {}, plain.START, ""
    say = None if general(ctx) else plain.compared(key, LABS, t) or plain.another_way(key, ctx.turns, t)
    if say:
        return {}, say, ""
    values = {**facts, "lag": -facts.get("phase_deg", 0), "ratio": ctx.values.get("rc", 0) / 1000}
    asked = re.match(r"what (does|do|is) (the )?(.+?)( do here| do| for)?[?.!]*$", ctx.question.strip().lower())
    if asked:  # a click on "Ask about it" names the part exactly
        for part, info in ctx.circuit.parts.items():
            if asked[3] in (info["name"].lower(), part.lower()) and not (general(ctx) and part == "out"):
                return part, info["is"], ""
    if re.match(
        r"(how (much|big|high|large|tall)|what('s| is)) (is )?(the |my )?(output|ripple|collector|voltage)"
        r"( voltage| peak| now| right now| at the moment)*[?.! ]*$", t,
    ) and (general(ctx) or not t.startswith(("what is the output", "what is the collector"))):  # fmt: skip
        h = ctx.circuit.run(ctx.values)["headline"]
        return "out", f"The {h['label'].lower()} is {h['value']:g} {UNIT[h['unit']]}.", ""
    if general(ctx):
        say = _measured(ctx, t) or plain.meaning(t)
        if say:
            return {}, say, ""
        here = r"\b(this|it|output|load|circuit|wave|swing|gain|flat|clip|drops?|falls?|rises?|changes?|stays?|bend|cut|late|shift)\b"
        if re.search(r"what (does|is) (this|it|the circuit)|what.*(for|do)\b.*(circuit|lab)|explain (this|it)|(don't|do not) (get|understand)", t) or (
            re.search(r"\bwhy\b|how does", t) and (len(t.split()) < 5 or re.search(here, t)) and not re.search(r"\b(scope|report|exam|reading|you)\b", t)
        ):
            return "out", about(ctx), ctx.circuit.why[1]
        return None
    own = next((q for q in TOPICS[key] if re.search(q[0], t)), None)
    if re.search(r"real (life|world)|used for|useful|application|why (do|would) (we|i|you|anyone|people) (need|use|want)", t):
        own = next((q for q in TOPICS[key] if "real" in q[0]), own)
    vague = own is not None and re.match(r"why|r?\(?why", own[0])
    say = plain.meaning(t) if own is None or vague or re.match(r"what('s| is| are) (an? |the )?\w+[?.! ]*$", t) else None
    if say:
        return {}, say, ""
    if own:
        _, part, short, more = own
        return part, short.format(**values), more.format(**values)
    return None


FIXED = {
    "rc-lowpass": (r"capacit|\bc ?1\b", "C1 stays at 100 nF in this lab. Changing R1 does the same job."),
    "diode-halfwave": (r"diode|\bd ?1\b|frequen", "That part is fixed in this lab. You can change the input and R1."),
    "bridge-reservoir": (r"diode|\bd ?[1-4]\b|frequen|input", "That part is fixed in this lab. You can change C1 and RL."),
    "opamp-integrator": (r"capacit|\bc ?f\b|\br ?i\b|input resist|op.?amp", "That part is fixed in this lab. You can change RF and the frequency."),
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
    if re.search(r"who (made|built|wrote|created) (you|this)", t):
        return "Özgür and Berkay built me for EE 471."
    if re.search(r"^(hi|hello|hey)\b|what can you do|who are you|^help", t):
        if ctx.circuit is None:
            return "I teach circuits by running them. Ask about a filter, a diode, a power supply, a transistor or an op-amp."
        return "Ask me why something happens, tell me to change a part, or give me a reading to judge."
    wonders = re.search(r"lower than|^(why|how|does|do|is|are)\b", t)
    if ctx.circuit and not wonders and re.search(r"\b(set|change|make|increase|decrease|raise|lower|double|halve|swap|replace)\b", t):
        if general(ctx) and not param_for(ctx, t) and quantity(t):
            names = [p.label if p.label.isupper() or p.label[-1].isdigit() else f"the {p.label.lower()}" for p in ctx.circuit.params]
            return f"That part is fixed in this lab. You can change {' and '.join([', '.join(names[:-1]), names[-1]] if len(names) > 1 else names)}."
        words, answer = FIXED.get(ctx.circuit.key, (r"(?!)", ""))
        if re.search(words, t) and not param_for(ctx, re.sub(words, "", t)):
            return answer
    return None

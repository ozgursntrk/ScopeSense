"""Narrated lessons and spoken-exam questions.

A lesson is a list of steps. Each step says one thing and does something on the paper:
  build       draw the circuit, part by part
  point       run the highlighter over a part
  set         change settings (a real simulation follows)
  reset       back to the reviewed settings
  ghost       keep the previous output on the paper to compare with
  hold        stop the paper at an instant: "up" or "down"
  play        let the paper run again
  wiggle      put a small signal on the base (transistor lab)
  ask         wait for the student's answer
"""

LESSONS = {
    "rc-lowpass": [
        {"id": "build", "do": [{"build": True}],
         "simple": "One resistor, one capacitor. That is the whole circuit.",
         "engineer": "A first order low-pass filter. A series resistor, then a capacitor to ground."},
        {"id": "bucket", "do": [{"point": "C1", "note": "bucket"}],
         "simple": "Think of the capacitor as a bucket, and the resistor as the pipe that fills it.",
         "engineer": "The output is the capacitor voltage. It can only change when current flows through the resistor."},
        {"id": "slow", "do": [{"set": {"f": 150}}, {"point": "out"}],
         "simple": "When the input moves slowly, the bucket keeps up. The output copies the input.",
         "engineer": "At one hundred and fifty hertz, the capacitor has time to charge, so the output follows the input."},
        {"id": "fast", "do": [{"set": {"f": 3000}}, {"point": "C1"}],
         "simple": "Now it moves fast. The bucket never fills before it has to empty again.",
         "engineer": "At three kilohertz, the input turns around before the capacitor can charge. The output shrinks, and it arrives late."},
        {"id": "ask", "do": [{"reset": True}, {"point": "R1", "note": "pipe"}],
         "simple": "Your turn. If I make the pipe narrower, with a bigger resistor, what happens to the output?",
         "engineer": "Your turn. If I raise the resistor, what happens to the output amplitude?",
         "ask": {"choices": ["It shrinks", "It grows", "Nothing changes"], "right": 0,
                 "yes": "Exactly. A narrower pipe fills the bucket more slowly.",
                 "no": "Watch closely. A narrower pipe fills the bucket more slowly."}},
        {"id": "bigger", "do": [{"ghost": True}, {"set": {"r": 4700}}],
         "simple": "There it is. Same input, bigger resistor, smaller output.",
         "engineer": "Same input, but the cutoff frequency dropped, so less of the signal gets through."},
        {"id": "life", "do": [{"reset": True}],
         "simple": "This is how a tone knob softens music. Quick wiggles shrink, slow ones pass. Now move the signal with your own hand.",
         "engineer": "Tone controls, noise filters and sensor inputs all start here. Now drive it with your own hand."},
    ],
    "diode-halfwave": [
        {"id": "build", "do": [{"build": True}],
         "simple": "A diode, a resistor, and a signal that swings both ways.",
         "engineer": "A half-wave rectifier. A diode in series with a one kiloohm load."},
        {"id": "valve", "do": [{"point": "D1", "note": "one way"}],
         "simple": "The diode is a one-way valve. Current can go forward, never back.",
         "engineer": "The diode conducts only when its anode is a few tenths of a volt above its cathode."},
        {"id": "open", "do": [{"hold": "up"}, {"point": "D1", "note": "open"}],
         "simple": "Freeze it here. The input is pushing up, so the valve is open and current flows.",
         "engineer": "Freeze it here. The input is positive, the diode conducts, and the output rides just below the input."},
        {"id": "shut", "do": [{"hold": "down"}, {"point": "D1", "note": "shut"}],
         "simple": "Now the input pulls down. The valve is shut. No current, so the output rests at zero.",
         "engineer": "Now the input is negative. The diode is reverse biased, no current flows, and the output sits at zero."},
        {"id": "ask", "do": [{"play": True}, {"point": "out"}],
         "simple": "Your turn. The input climbs to five volts. How high does the output climb?",
         "engineer": "Your turn. The input peaks at five volts. Where does the output peak?",
         "ask": {"choices": ["Exactly 5 V", "A little below 5 V", "0 V"], "right": 1,
                 "yes": "Yes. Opening the valve costs a little voltage.",
                 "no": "Look at the gap between the two peaks. Opening the valve costs a little voltage."}},
        {"id": "gap", "do": [{"hold": "up"}, {"point": "D1"}],
         "simple": "That gap is the price of opening the diode. About six tenths of a volt.",
         "engineer": "The gap is the forward drop, about six tenths of a volt at this current."},
        {"id": "life", "do": [{"play": True}, {"reset": True}],
         "simple": "Every phone charger begins with a step like this. It turns a signal that swings both ways into one that only pushes forward. Now try it with your own hand.",
         "engineer": "Most power supplies start with a step like this. Add a capacitor, and the bumps begin to fill in. Now drive it with your own hand."},
    ],
    "bjt-bias": [
        {"id": "build", "do": [{"build": True}],
         "simple": "One transistor, four resistors, and a ten volt supply.",
         "engineer": "An N P N transistor with voltage divider bias, running from ten volts."},
        {"id": "handle", "do": [{"point": "in", "note": "handle"}],
         "simple": "Think of a water tap. The base is the handle. It takes only a tiny push.",
         "engineer": "The base current is only a few microamps."},
        {"id": "flow", "do": [{"point": "Q1", "note": "big flow"}],
         "simple": "And that tiny push controls the big flow running down through here.",
         "engineer": "The collector current is about one milliamp, roughly three hundred times larger."},
        {"id": "bias", "do": [{"point": "R2"}],
         "simple": "These two resistors hold the handle at one steady spot. That is called bias.",
         "engineer": "The divider sets the base voltage, and the emitter resistor steadies the current. That is the bias point."},
        {"id": "ask", "do": [{"point": "out"}],
         "simple": "Your turn. If I push the handle further, what does the output voltage do?",
         "engineer": "Your turn. If the base voltage rises, what happens to the collector voltage?",
         "ask": {"choices": ["It rises", "It falls", "It stays put"], "right": 1,
                 "yes": "Right, it falls. More flow loses more voltage in the top resistor.",
                 "no": "It falls. More flow loses more voltage in the top resistor. Watch."}},
        {"id": "push", "do": [{"ghost": True}, {"set": {"r2": 68000}}, {"point": "RC"}],
         "simple": "I push a little. The output drops a lot.",
         "engineer": "A small rise at the base becomes a much larger drop at the collector. That is voltage gain, upside down."},
        {"id": "stuck", "do": [{"set": {"r2": 110000}}, {"point": "Q1"}],
         "simple": "Push too far and the tap is fully open. Nothing more can happen. It is saturated.",
         "engineer": "Push further and the transistor saturates. Collector and emitter are almost at the same voltage."},
        {"id": "life", "do": [{"reset": True}, {"wiggle": True}],
         "simple": "In the middle it can move both ways. That is how a whisper becomes a loudspeaker. Now steer it with your own hand.",
         "engineer": "Bias it near the middle and it can swing both ways. That is the heart of every amplifier stage. Now steer it with your own hand."},
    ],
}  # fmt: skip

# The same circuits as a conversation, for listening on the way to the lab.
PODCAST = {
    "rc-lowpass": [
        ("Mia", "Okay, quick question. Why would anyone want a circuit that loses part of the signal?", [{"build": True}]),
        ("Leo", "Because the part it loses is usually the part you hate. Hiss. Buzz. Noise.", []),
        ("Mia", "And it does that with one resistor and one capacitor?", [{"point": "R1"}]),
        ("Leo", "That's all. The capacitor is the lazy one. It hates changing its voltage quickly.", [{"point": "C1", "note": "lazy"}]),
        ("Mia", "So if the input moves slowly, it has time to follow.", [{"set": {"f": 150}}]),
        ("Leo", "Right. And if the input moves fast, it gives up halfway. Every single time.", [{"set": {"f": 3000}}]),
        ("Mia", "Poor thing. What if I want it even lazier?", [{"reset": True}]),
        ("Leo", "Bigger resistor. It gets less charge every second, so it moves even less.", [{"ghost": True}, {"set": {"r": 4700}}, {"point": "R1"}]),
        ("Mia", "Here is what gets people in the lab, though. At a low frequency, the input and the output look the same.", [{"set": {"r": 1000, "f": 100}}]),
        ("Leo", "Yes! So you can measure the wrong wire, write down the right number, and never know.", [{"point": "in"}]),
        ("Mia", "So before you unplug anything, turn the frequency up and look again.", [{"set": {"f": 1000}}, {"point": "out"}]),
    ],
    "diode-halfwave": [
        ("Mia", "Your wall socket swings back and forth. Your phone wants a steady push. Who fixes that?", [{"build": True}]),
        ("Leo", "The first person on the job is a diode. A one-way street for current.", [{"point": "D1", "note": "one way"}]),
        ("Mia", "So on the way up, current goes through.", [{"hold": "up"}, {"point": "D1"}]),
        ("Leo", "And on the way down, road closed. The output just sits at zero and waits.", [{"hold": "down"}, {"point": "D1"}]),
        ("Mia", "Wait. The input reaches five volts. The output doesn't. Did we lose some?", [{"play": True}, {"point": "out"}]),
        ("Leo", "Think of it as a toll. The diode keeps about six tenths of a volt every time you pass.", [{"hold": "up"}, {"point": "D1", "note": "toll"}]),
        ("Mia", "And if my signal is smaller than the toll?", [{"play": True}, {"set": {"a": 0.5}}]),
        ("Leo", "Then almost nothing gets through. Watch what a half volt signal does.", []),
        ("Mia", "Ouch. So in the lab, if I read exactly five volts, I should be suspicious.", [{"reset": True}]),
        ("Leo", "Very. That's the input. You're on the wrong side of the diode.", [{"point": "in"}]),
    ],
    "bjt-bias": [
        ("Mia", "A transistor. Three legs, and everybody is scared of it.", [{"build": True}]),
        ("Leo", "Then don't call it a transistor. Call it a tap. The base is the handle.", [{"point": "in", "note": "handle"}]),
        ("Mia", "And the water runs down here?", [{"point": "Q1"}]),
        ("Leo", "Right. A few microamps on the handle, about a milliamp in the pipe. That's the whole trick.", []),
        ("Mia", "So why do we need four resistors around it?", []),
        ("Leo", "Two of them hold the handle in place. If you let go, the tap drifts.", [{"point": "R2"}]),
        ("Mia", "Okay, I push the handle. More flow. So the output goes up?", [{"point": "out"}]),
        ("Leo", "Everybody says that. It goes down! More flow, more voltage lost in the top resistor.", [{"ghost": True}, {"set": {"r2": 68000}}, {"point": "RC"}]),
        ("Mia", "And if I keep pushing?", [{"set": {"r2": 110000}}]),
        ("Leo", "Fully open. Saturated. The output is stuck, and your music sounds terrible.", [{"point": "Q1", "note": "stuck"}]),
        ("Mia", "So park it in the middle, and let it swing.", [{"reset": True}, {"wiggle": True}]),
    ],
}  # fmt: skip

# Each idea: what the examiner listens for, and the words that count when no language model is on.
ORAL = {
    "rc-lowpass": [
        {"id": "why", "q": "Why does the output get smaller when the frequency goes up?",
         "ideas": [
             {"id": "time", "label": "The capacitor needs time to charge", "words": ["time", "slow", "fast", "keep up", "catch up", "before"]},
             {"id": "charge", "label": "The output is the voltage on the capacitor", "words": ["charg", "fill", "bucket", "store", "capacitor voltage", "across the capacitor"]}],
         "model": "The output is the voltage on the capacitor. At high frequency the input turns around before the capacitor has time to charge, so its voltage barely moves."},
        {"id": "probe", "q": "At one hundred hertz you read two volts. Does that prove your probe is on the output?",
         "ideas": [
             {"id": "no", "label": "No, it does not prove it", "words": ["no", "not", "doesn't", "cannot", "can't"]},
             {"id": "same", "label": "Input and output look the same there", "words": ["same", "equal", "both", "identical", "similar", "almost"]},
             {"id": "raise", "label": "Raise the frequency to tell them apart", "words": ["higher", "raise", "increase", "kilohertz", "khz", "1000", "another frequency", "faster"]}],
         "model": "No. At one hundred hertz the input and the output are almost the same size. Raise the frequency until they separate, then measure again."},
        {"id": "bigger", "q": "You need to block more high frequency noise. Which part do you change, and which way?",
         "ideas": [
             {"id": "part", "label": "Raise the resistor or the capacitor", "words": ["resist", "r1", "capacit", "c1"]},
             {"id": "way", "label": "Bigger, not smaller", "words": ["bigger", "larger", "increase", "raise", "higher", "more"]}],
         "model": "Make the resistor or the capacitor bigger. That lowers the cutoff frequency, so more of the high frequencies are lost."},
    ],
    "diode-halfwave": [
        {"id": "half", "q": "What happens to the output while the input is negative, and why?",
         "ideas": [
             {"id": "zero", "label": "The output stays at zero", "words": ["zero", "nothing", "flat", "no output", "no voltage"]},
             {"id": "block", "label": "The diode blocks the current", "words": ["block", "reverse", "one way", "one-way", "no current", "off", "shut", "closed", "not conduct", "doesn't conduct"]}],
         "model": "The diode is reverse biased and blocks the current. With no current through the resistor, the output stays at zero."},
        {"id": "gap", "q": "The input peaks at five volts but the output does not. Where did the rest go?",
         "ideas": [
             {"id": "drop", "label": "It is dropped across the diode", "words": ["diode", "drop", "forward", "across"]},
             {"id": "size", "label": "It is a few tenths of a volt", "words": ["0.6", "0.7", "point six", "point seven", "tenths", "600", "700", "small"]}],
         "model": "It is lost across the diode. A silicon diode needs roughly six tenths of a volt to conduct."},
        {"id": "smooth", "q": "A phone needs a steady voltage. What would you add after this circuit, and why?",
         "ideas": [
             {"id": "cap", "label": "A capacitor", "words": ["capacit"]},
             {"id": "fill", "label": "It holds the voltage up between the bumps", "words": ["hold", "store", "smooth", "fill", "ripple", "between", "gap", "discharge", "steady"]}],
         "model": "Add a capacitor across the load. It charges on each bump and holds the voltage up in between."},
    ],
    "bjt-bias": [
        {"id": "falls", "q": "Why does the collector voltage fall when the base voltage rises?",
         "ideas": [
             {"id": "current", "label": "The collector current grows", "words": ["current", "flow", "conducts more"]},
             {"id": "drop", "label": "More voltage is lost across RC", "words": ["drop", "rc", "resistor", "lost", "across"]}],
         "model": "A higher base voltage lets more collector current flow. That current drops more voltage across RC, so less is left at the collector."},
        {"id": "ground", "q": "You read three point eight five volts, but the lab expects four point nine three. What did you probably do?",
         "ideas": [
             {"id": "emitter", "label": "Measured collector to emitter", "words": ["emitter", "vce", "v c e"]},
             {"id": "ref", "label": "The black lead belongs on ground", "words": ["ground", "gnd", "reference", "black", "zero"]}],
         "model": "I measured from collector to emitter. The lab asks for collector to ground, so the black lead belongs on ground."},
        {"id": "middle", "q": "Why do we rest the output near the middle, not near ten volts or near zero?",
         "ideas": [
             {"id": "swing", "label": "It needs room to swing both ways", "words": ["swing", "room", "both", "up and down", "move"]},
             {"id": "clip", "label": "Otherwise the signal clips", "words": ["clip", "satur", "cut", "distort", "flat", "stuck"]}],
         "model": "In the middle it can swing up and down. Too close to either end and the signal gets clipped."},
    ],
}  # fmt: skip

EXTRA = {
    "rc-lowpass-hand": "You are the signal now. Move slowly, then shake it. Watch what gets through.",
    "diode-halfwave-hand": "You are the signal now. Try to pull the output below zero.",
    "bjt-bias-hand": "Your hand holds the base now. Find the spot where the output gets stuck.",
    "rc-lowpass-voice": "Let's send a voice through the filter. Listen to the letter S.",
    "diode-halfwave-voice": "Let's send a voice through the diode. Half of it goes missing.",
    "bjt-bias-voice": "Let's send a voice through the transistor. Move the bias and hear it break.",
    "check": "Type what your scope shows. I'll tell you what it proves.",
    "oral": "Say it in your own words. I'm listening for ideas, not perfect English.",
    "game": "You against the neural network. Which fault do you see?",
}

SAMPLE_LINE = "She sells sea shells by the sea shore. Can you still hear every S?"


def lesson(key, level="simple"):
    """Steps for one level. The same drawings, different words."""
    if level == "podcast":
        return [
            {"id": f"talk{n}", "who": who, "say": text, "do": do, "ask": None, "voice": f"{key}-talk{n}"}
            for n, (who, text, do) in enumerate(PODCAST[key])
        ]
    level = level if level in ("simple", "engineer") else "simple"
    return [
        {"id": s["id"], "say": s[level], "do": s["do"], "ask": s.get("ask"),
         "voice": f"{key}-{s['id']}-{level}"}
        for s in LESSONS[key]
    ]  # fmt: skip


def spoken_lines():
    """Every fixed line, by audio file name. tools/make_voice.py records them."""
    lines = {"sample": SAMPLE_LINE, **EXTRA}
    for key, steps in LESSONS.items():
        for s in steps:
            for level in ("simple", "engineer"):
                lines[f"{key}-{s['id']}-{level}"] = s[level]
            if s.get("ask"):
                lines[f"{key}-{s['id']}-yes"] = s["ask"]["yes"]
                lines[f"{key}-{s['id']}-no"] = s["ask"]["no"]
    for key, talk in PODCAST.items():
        for n, (_, text, _) in enumerate(talk):
            lines[f"{key}-talk{n}"] = text
    for key, questions in ORAL.items():
        for q in questions:
            lines[f"{key}-oral-{q['id']}"] = q["q"]
    return lines


def speakers():
    """Who reads each line. Everything not listed is the tutor."""
    return {
        f"{key}-talk{n}": who for key, talk in PODCAST.items() for n, (who, _, _) in enumerate(talk)
    }

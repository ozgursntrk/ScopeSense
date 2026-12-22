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

from .guess import ROUNDS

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
    "bridge-reservoir": [
        {"id": "build", "do": [{"build": True}],
         "simple": "Four diodes, one capacitor, and something to power.",
         "engineer": "A full-wave bridge rectifier, a reservoir capacitor, and a load."},
        {"id": "right", "do": [{"hold": "up"}, {"point": "D1", "note": "open"}],
         "simple": "When the left side is high, the current leaves through this diode.",
         "engineer": "On the positive half cycle, D 1 and D 4 conduct."},
        {"id": "left", "do": [{"hold": "down"}, {"point": "D2", "note": "open"}],
         "simple": "When it flips, the other pair takes over. The output still gets pushed the same way.",
         "engineer": "On the negative half cycle, D 2 and D 3 conduct. The load current keeps its direction."},
        {"id": "bumps", "do": [{"play": True}, {"set": {"c": 2.2e-6}}, {"point": "C1"}],
         "simple": "With a tiny capacitor you can see the bumps. Both halves count now, but it is not steady.",
         "engineer": "With only two microfarads, the rectified half cycles are still visible."},
        {"id": "tank", "do": [{"ghost": True}, {"set": {"c": 2.2e-5}}, {"point": "C1", "note": "tank"}],
         "simple": "Now a bigger one. It is a water tank. It fills at every peak and feeds the load in between.",
         "engineer": "Ten times more capacitance. It charges near the peaks and discharges into the load in between."},
        {"id": "ask", "do": [{"point": "RL"}],
         "simple": "Your turn. If the load takes more current, what happens to the ripple?",
         "engineer": "Your turn. If I lower the load resistance, what happens to the ripple?",
         "ask": {"choices": ["It grows", "It shrinks", "Nothing changes"], "right": 0,
                 "yes": "Right. A thirsty load drains the tank faster.",
                 "no": "Think of the tank. A thirsty load drains it faster. Watch."}},
        {"id": "heavy", "do": [{"ghost": True}, {"set": {"rl": 560}}, {"point": "out"}],
         "simple": "There. More current out, deeper dips.",
         "engineer": "At five hundred and sixty ohms the discharge is steeper, so the ripple grows."},
        {"id": "life", "do": [{"reset": True}],
         "simple": "This is the inside of a simple power supply. Now pump the tank with your own hand.",
         "engineer": "Pick the capacitor from the ripple you can accept. Now pump it with your own hand."},
    ],
    "opamp-integrator": [
        {"id": "build", "do": [{"build": True}],
         "simple": "One op-amp, two resistors, one capacitor. Together they can add.",
         "engineer": "An inverting integrator. The capacitor sits in the feedback path."},
        {"id": "ground", "do": [{"point": "inv", "note": "stays at 0 V"}],
         "simple": "Look at this point. The op-amp works all the time to keep it at zero volts.",
         "engineer": "This is the virtual ground. Feedback keeps the two inputs at the same voltage."},
        {"id": "current", "do": [{"hold": "up"}, {"point": "RI", "note": "steady flow"}],
         "simple": "So while the input is high, the same current flows through here. Not more, not less.",
         "engineer": "So the current through the input resistor depends only on the input. Here it is two milliamps."},
        {"id": "ramp", "do": [{"play": True}, {"point": "CF", "note": "adds it up"}],
         "simple": "All of it lands on the capacitor. It fills at a steady pace, and that draws a ramp.",
         "engineer": "That current has nowhere to go but the capacitor, so the output changes at a constant rate."},
        {"id": "ask", "do": [{"point": "V1"}],
         "simple": "Your turn. If the square wave switches faster, what happens to the ramps?",
         "engineer": "Your turn. If I raise the frequency, what happens to the output swing?",
         "ask": {"choices": ["They shrink", "They grow", "Nothing changes"], "right": 0,
                 "yes": "Yes. Less time to climb before it has to turn around.",
                 "no": "Watch. There is less time to climb before it has to turn around."}},
        {"id": "faster", "do": [{"ghost": True}, {"set": {"f": 1500}}, {"point": "out"}],
         "simple": "Same speed of climbing, less time. So the ramps are smaller.",
         "engineer": "Same slope, a third of the time, so roughly a third of the swing."},
        {"id": "leak", "do": [{"reset": True}, {"ghost": True}, {"set": {"rf": 1500}}, {"point": "RF", "note": "leak"}],
         "simple": "This resistor is a small leak. Make the leak bigger, and the circuit forgets faster than it adds.",
         "engineer": "R F gives the capacitor a discharge path. Make it small, and the output settles instead of ramping."},
        {"id": "life", "do": [{"reset": True}],
         "simple": "Phones use this idea to turn shaking into speed. Now hold your hand above zero, and watch it add up.",
         "engineer": "Integrators sit inside filters, converters and motion sensors. Now hold your hand above zero, and watch it add up."},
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
    "bridge-reservoir": [
        ("Mia", "One diode throws away half of the wave. That feels like a waste.", [{"build": True}]),
        ("Leo", "It is. So use four, and catch both halves.", [{"point": "D1"}]),
        ("Mia", "Four diodes for one little current?", []),
        ("Leo", "They work in pairs. When the left side is high, these two open.", [{"hold": "up"}, {"point": "D1", "note": "open"}]),
        ("Mia", "And when it flips, the other two take over.", [{"hold": "down"}, {"point": "D2", "note": "open"}]),
        ("Leo", "Exactly. The load never notices. It always gets pushed the same way.", [{"play": True}, {"point": "RL"}]),
        ("Mia", "But it is still bumpy. My phone would hate that.", [{"set": {"c": 2.2e-6}}]),
        ("Leo", "So add a tank. It fills at every peak, and feeds the load in between.", [{"ghost": True}, {"set": {"c": 2.2e-5}}, {"point": "C1", "note": "tank"}]),
        ("Mia", "Then why not a giant one, every time?", [{"set": {"c": 2.2e-4}}]),
        ("Leo", "Because it refills in one short, violent gulp. The diodes have to survive that.", [{"point": "D1"}]),
        ("Mia", "And in the lab? What do people get wrong?", [{"reset": True}]),
        ("Leo", "They read the steady voltage and call it ripple. The ripple is only the wobble on top.", [{"point": "out"}]),
    ],
    "opamp-integrator": [
        ("Mia", "Okay, this one scares me. A circuit that does calculus?", [{"build": True}]),
        ("Leo", "It does one thing. It adds up whatever you feed it. Like a bathtub.", [{"point": "CF", "note": "bathtub"}]),
        ("Mia", "So the input is the tap.", [{"point": "RI", "note": "tap"}]),
        ("Leo", "And the op-amp makes sure the tap never feels the water level. That's its whole job.", [{"point": "inv", "note": "always 0 V"}]),
        ("Mia", "Wait, so while the input is steady, the output keeps moving?", [{"hold": "up"}, {"point": "out"}]),
        ("Leo", "Yes! Steady tap, rising water. That's why a square wave turns into ramps.", [{"play": True}]),
        ("Mia", "Upside down, though.", []),
        ("Leo", "Always. Push the input up, and the output slides down.", []),
        ("Mia", "What's this extra resistor for?", [{"point": "RF"}]),
        ("Leo", "A tiny leak. Without it, one small error keeps adding up until the output hits the ceiling.", [{"point": "RF", "note": "leak"}]),
        ("Mia", "And if the leak is too big?", [{"ghost": True}, {"set": {"rf": 1500}}]),
        ("Leo", "Then the tub empties faster than it fills, and it forgets how to add.", []),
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
    "bridge-reservoir": [
        {"id": "pairs", "q": "Why does the output never go negative, even when the input does?",
         "ideas": [
             {"id": "pair", "label": "Two diodes conduct at a time, and the pairs take turns", "words": ["two", "pair", "other", "turn", "switch", "swap"]},
             {"id": "same", "label": "The load current always flows the same way", "words": ["same way", "same direction", "one direction", "one way", "direction", "never reverse"]}],
         "model": "The diodes conduct in pairs. When the input flips, the other pair takes over, so the current through the load always flows in the same direction."},
        {"id": "ripple", "q": "What makes the ripple smaller, and why does that work?",
         "ideas": [
             {"id": "cap", "label": "A bigger capacitor or a lighter load", "words": ["capacit", "bigger", "larger", "less current", "light", "higher resist"]},
             {"id": "drain", "label": "It loses less voltage before the next refill", "words": ["drain", "discharg", "empt", "store", "hold", "refill", "between", "slower", "less voltage"]}],
         "model": "A bigger capacitor, or a load that takes less current. Then the capacitor loses less voltage before the next peak refills it."},
        {"id": "reading", "q": "Your meter shows almost seven volts, and you write it down as the ripple. What went wrong?",
         "ideas": [
             {"id": "dc", "label": "That is the steady voltage, not the ripple", "words": ["dc", "steady", "average", "mean", "constant", "level"]},
             {"id": "ac", "label": "Ripple is the peak-to-peak wobble, so use AC coupling", "words": ["ac", "peak to peak", "peak-to-peak", "wobble", "variation", "lowest", "highest", "coupling"]}],
         "model": "I measured the steady part of the output. The ripple is only the change from the lowest to the highest point. AC coupling on the scope shows just that."},
    ],
    "opamp-integrator": [
        {"id": "ramp", "q": "Why does a square wave turn into ramps?",
         "ideas": [
             {"id": "steady", "label": "A steady input gives a steady current", "words": ["steady current", "constant current", "same current", "current is constant", "current stays", "current"]},
             {"id": "fill", "label": "So the capacitor voltage changes at a steady rate", "words": ["steady rate", "constant rate", "charg", "fill", "linear", "straight", "adds up", "accumulat"]}],
         "model": "While the input is steady, the current through the input resistor is steady too. That current charges the capacitor at a constant rate, and that is a straight ramp."},
        {"id": "ground", "q": "What is special about the minus input of the op-amp here?",
         "ideas": [
             {"id": "zero", "label": "It stays at zero volts", "words": ["zero", "ground", "0 v", "same voltage", "equal"]},
             {"id": "why", "label": "Because the op-amp moves its output to keep it there", "words": ["feedback", "output", "op-amp", "op amp", "opamp", "keeps", "adjust", "corrects", "holds"]}],
         "model": "It stays at zero volts, without being wired to ground. Through the feedback, the op-amp moves its output until both inputs match."},
        {"id": "leak", "q": "What would happen without the resistor RF?",
         "ideas": [
             {"id": "drift", "label": "Small errors would keep adding up", "words": ["error", "offset", "drift", "add", "accumulat", "build"]},
             {"id": "rail", "label": "The output would run into the supply", "words": ["satur", "supply", "rail", "limit", "maximum", "stuck", "ceiling", "clip"]}],
         "model": "Every small offset would keep adding up, and the output would drift until it hits the supply. RF lets the old charge leak away."},
    ],
}  # fmt: skip

EXTRA = {
    "any-hand": "You are the signal now. Move up and down, and watch the output.",
    "rc-lowpass-hand": "You are the signal now. Move slowly, then a little faster. Watch what gets through.",
    "diode-halfwave-hand": "You are the signal now. Try to pull the output below zero.",
    "bjt-bias-hand": "Your hand holds the base now. Find the spot where the output gets stuck.",
    "rc-lowpass-voice": "Let's send a voice through the filter. Listen to the letter S.",
    "diode-halfwave-voice": "Let's send a voice through the diode. Half of it goes missing.",
    "bjt-bias-voice": "Let's send a voice through the transistor. Move the bias and hear it break.",
    "bridge-reservoir-hand": "You are the signal now. Pump it up and down. Every push tops up the tank.",
    "opamp-integrator-hand": "You are the signal now. Hold still above zero, and watch the output run away.",
    "opamp-integrator-voice": "Let's send a voice through the integrator. It keeps the hum and loses the hiss.",
    "play": "Three ways to find out if you really get it.",
    "fault": "One part of this circuit may be lying. You get two measurements. Choose well.",
    "check": "Type what your scope shows. I'll tell you what it proves.",
    "scope-open": "This is how a scope wakes up. Should I set it up, or will you?",
    "scope-fix-one": "I turned one thing it should not be. Get the picture back.",
    "scope-fix-two": "Now two things at once. Get the picture back.",
    "scope-fix-all": "Three out of three. You can drive a scope.",
    "scope-fix-some": "Good practice. The next one will be easier.",
    "viva-empty": "You haven't measured anything yet. I'll ask about the circuit on the screen.",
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
    for key, rounds in ROUNDS.items():
        for n, (_, ask, _) in enumerate(rounds):
            lines[f"{key}-guess{n}"] = ask
    for key, questions in ORAL.items():
        for q in questions:
            lines[f"{key}-oral-{q['id']}"] = q["q"]
    from . import evidence, rules, scope, studies, viva, why, words

    lines.update(studies.spoken_lines())
    lines.update({f"desk-{page}": say for page, say in rules.PAGES.items()}, **{"desk-no-lesson": rules.NOT_YET, "desk-no-answer": rules.NO_ANSWER})
    return {**lines, **scope.spoken_lines(), **viva.spoken_lines(), **words.spoken_lines(), **why.spoken_lines(), **evidence.spoken_lines()}


def starting_lines():
    """Answers with numbers in them, as they sound for the reviewed starting values. Recorded too, but
    a different ngspice may round the last digit differently, and then a live voice reads them."""
    from . import rules, scope, viva
    from .circuits import CIRCUITS

    lines = {}
    for key, circuit in CIRCUITS.items():
        start, facts = circuit.settings(), circuit.run()["facts"]
        values = {**facts, "lag": -facts.get("phase_deg", 0), "ratio": start.get("rc", 0) / 1000}
        for n, (_, _, short, _) in enumerate(rules.TOPICS[key]):
            lines[f"{key}-topic{n}"] = short.format(**values)
        for which, *_ in scope.MEASURES[key]:
            lines[f"{key}-scope-{which}"] = scope.measure(circuit, start, scope.state(), which)["say"]
        for q in viva.questions(circuit, viva.evidence_of(circuit, [], start)):
            if q["reveal"]:
                after = circuit.run({**q["values"], **q["reveal"]["set"]})["facts"]
                lines[f"{key}-viva-{q['id']}-shown"] = q["reveal"]["say"].format(**after)
    return lines


def speakers():
    """Who reads each line. Everything not listed is the tutor."""
    return {
        f"{key}-talk{n}": who for key, talk in PODCAST.items() for n, (who, _, _) in enumerate(talk)
    }

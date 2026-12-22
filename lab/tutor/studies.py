"""A lesson and a study session for every circuit of the course, written by hand, checked against ngspice.

lesson   short narrated steps, in the format of lessons.py
predict  what changes, what the tutor asks, why the answer is what it is. The student draws the output,
         or picks a choice where there is no wave to draw
explain  one question to answer in your own words, and the ideas a good answer contains
alone    new values and a number to find without help. `fact` names the ngspice result that decides

test_study.py runs every number in here through ngspice.
"""

from hashlib import sha1


def _ask(choices, right, yes, no=None):
    return {"choices": choices, "right": right, "yes": yes, "no": no or yes.split(". ", 1)[-1]}


def _ideas(*rows):
    return [{"id": i, "label": label, "words": words.split("|")} for i, label, words in rows]


STUDIES = {
    # ---- Experiment 1
    "Square wave with an offset": {
        "lesson": [
            ("build", [{"build": True}], "A source, and a wave that jumps between zero and two volts."),
            ("high", [{"hold": "up"}, {"point": "out"}], "Half of the time the output sits at two volts."),
            ("low", [{"hold": "down"}, {"point": "out"}], "The other half it sits at zero. So the average is one volt. That is what a DC meter shows."),
            ("heat", [{"play": True}, {"point": "RL", "note": "gets warm"}], "RMS asks something else. Which steady voltage would heat this resistor just as much?"),
            ("ask", [{"point": "out"}], "Your turn. The average is one volt. Is the RMS value higher, lower, or the same?",
             _ask(["Higher", "Lower", "The same"], 0, "Yes, higher. Heat goes with the square of the voltage, so the time at two volts counts four times.",
                  "It is higher. Heat goes with the square of the voltage, so the time at two volts counts four times.")),
            ("life", [], "The total RMS is about one point four volts. Cheap meters that only know sine waves get this one wrong."),
        ],
        "predict": {"set": {"rs": 1000}, "ask": "RS grows from 50 ohms to 1 kiloohm. What happens to the output?",
                    "choices": ["It gets much smaller", "Almost nothing", "It loses its steady part"], "right": 1,
                    "why": "RL is one megaohm, so almost no current flows, and RS has nothing to take away."},
        "explain": {"q": "Why is the total RMS value bigger than the average here?",
                    "ideas": _ideas(("heat", "RMS is about heat, or power", "heat|warm|power|energy|square of|squared"),
                                    ("both", "the jumping part counts too, not only the steady part", "both|jump|swing|ac part|the ac|alternating|plus|adds|as well|too")),
                    "model": "RMS counts heat, and heat goes with the square of the voltage. The steady part and the jumping part both heat the resistor, so together they give more than the average alone."},
        "alone": {"set": {"v1": 3, "amplitude": 3}, "ask": "The wave now jumps between 0 and 6 volts. What is the total RMS value?", "fact": "output_rms", "unit": "V", "tol": 5,
                  "how": "The average is 3 volts, the jumping part is 3 volts. The root of 9 plus 9 is 4.24 volts."},
    },
    "Diode across the output": {
        "lesson": [
            ("build", [{"build": True}], "One resistor, and a diode from the output down to ground."),
            ("shut", [{"hold": "down"}, {"point": "D1", "note": "shut"}], "When the input goes negative, the diode is shut. So the output follows the input all the way down."),
            ("open", [{"hold": "up"}, {"point": "D1", "note": "open"}], "On the way up it opens at about half a volt. From there it holds the output down."),
            ("rest", [{"point": "R1"}], "The rest of the voltage has to go somewhere. R 1 takes it."),
            ("ask", [{"play": True}, {"point": "out"}], "Your turn. If the input climbs to ten volts, how high does the output get?",
             _ask(["About 10 V", "About 5 V", "Still about 0.6 V"], 2, "Yes. The diode hardly moves.", "Watch. The diode hardly moves.")),
            ("big", [{"ghost": True}, {"set": {"amplitude": 10}}, {"point": "D1"}], "Twice the input. The bottom follows, the top stays where it was."),
            ("life", [{"reset": True}], "This is how a sensitive input is protected. Whatever comes in, the diode keeps the top low."),
        ],
        "predict": {"set": {"amplitude": 1}, "ask": "The input is only one volt high now. Draw the output.", "why": "The bottom half comes through whole. The top is cut at half a volt."},
        "explain": {"q": "The input climbs to 5 volts, but the output stops near 0.6. Where does the rest go, and why?",
                    "ideas": _ideas(("open", "the diode conducts above its own voltage and holds the output", "conduct|opens|turns on|forward|lets current|short|holds|clamps"),
                                    ("rest", "the rest of the voltage is across R1", "resistor|r1|r 1|across the")),
                    "model": "Above about 0.6 volts the diode conducts and holds the output there. The rest of the voltage is across R1, which also limits the current."},
        "alone": {"set": {"amplitude": 8}, "ask": "The input is a triangle with an 8 volt peak now. How far is it from the lowest to the highest point of the output?", "fact": "output_vpp", "unit": "V", "tol": 6,
                  "how": "The bottom goes to minus 8. The top stops at about 0.6. Together that is 8.6 volts."},
    },
    "Two diodes, back to back": {
        "lesson": [
            ("build", [{"build": True}], "Two diodes, side by side, pointing in opposite directions."),
            ("up", [{"hold": "up"}, {"point": "D2", "note": "this one"}], "When the output goes up, this one can open."),
            ("down", [{"hold": "down"}, {"point": "D1", "note": "that one"}], "When it goes down, the other one can. One of them is always ready."),
            ("small", [{"play": True}, {"set": {"amplitude": 0.2}}, {"point": "out"}], "With a tiny input neither of them opens, and the wave passes untouched."),
            ("ask", [{"set": {"amplitude": 2}}], "Your turn. I raise the input to eight volts. How far does the output move?",
             _ask(["8 V each way", "About 0.6 V each way", "Not at all"], 1, "Exactly. One diode drop in each direction, and no further.", "Look. One diode drop in each direction, and no further.")),
            ("big", [{"ghost": True}, {"set": {"amplitude": 8}}], "Eight volts go in, and the output stays between two diode drops."),
            ("life", [{"reset": True}], "Radios and headphones use this. Quiet signals pass, and a sudden bang does not get through."),
        ],
        "predict": {"set": {"amplitude": 5}, "ask": "The input is five volts now, ten times more than before. Draw the output.", "why": "Ten times more goes in, and the output grows only a little. Each side stops at one diode drop."},
        "explain": {"q": "Why can the output never get much further than 0.6 volts in either direction?",
                    "ideas": _ideas(("two", "there is one diode for each direction", "each direction|both directions|other diode|other one|one for|opposite|two diodes|either way|each way"),
                                    ("hold", "a diode that conducts holds its voltage", "conduct|opens|turns on|clamp|hold|forward|limit|drop")),
                    "model": "There is one diode for each direction. As soon as the voltage reaches the drop of a diode, that one conducts and holds the output there."},
        "alone": {"set": {"amplitude": 8}, "ask": "The square wave is 8 volts high now. What is the RMS value of the output?", "fact": "output_rms", "unit": "V", "tol": 12,
                  "how": "The output is a square wave of one diode drop, about 0.63 volts. For a square wave the RMS value is the same as the peak."},
    },
    # ---- Experiment 2
    "Bridge rectifier": {
        "lesson": [
            ("build", [{"build": True}], "Four diodes and a load. No capacitor yet."),
            ("left", [{"hold": "up"}, {"point": "D1", "note": "open"}], "The left side is high. The current leaves through this diode, crosses the load, and comes back through D 4."),
            ("right", [{"hold": "down"}, {"point": "D2", "note": "open"}], "Now the right side is high. The other two take over, and the load still sees the same direction."),
            ("drops", [{"play": True}, {"point": "out"}], "The current always passes two diodes. So the output stays more than a volt below the input."),
            ("ask", [{"point": "RL"}], "Your turn. The input runs at fifty hertz. How many bumps does the output have in one second?",
             _ask(["50", "100", "25"], 1, "Yes. Both halves of the wave make a bump.", "Count them. Both halves of the wave make a bump.")),
            ("small", [{"ghost": True}, {"set": {"amplitude": 2}}, {"point": "D1"}], "With only two volts at the input, the two diodes eat more than half of it."),
            ("life", [{"reset": True}], "Many power adapters begin with these four diodes. The next step is a capacitor that fills the gaps."),
        ],
        "predict": {"set": {"amplitude": 4}, "ask": "The input peak is only four volts now. Draw the output.", "why": "Both halves still count, but the two diodes keep more than a volt of it."},
        "explain": {"q": "Why is the output positive during both halves of the input wave?",
                    "ideas": _ideas(("pair", "a different pair of diodes conducts in each half", "pair|other two|two diodes|different diodes|d1|d2|other diodes"),
                                    ("same", "the current crosses the load in the same direction", "same direction|same way|one direction|same side|same end|one way")),
                    "model": "In each half of the wave a different pair of diodes conducts. Both pairs send the current through the load in the same direction."},
        "alone": {"set": {"amplitude": 12}, "ask": "The input peak is 12 volts now. How high does the output climb?", "fact": "output_peak", "unit": "V", "tol": 5,
                  "how": "Two diode drops come off. 12 minus about 1.3 is 10.7 volts."},
    },
    "Twice the capacitor": {
        "lesson": [
            ("build", [{"build": True}], "The same bridge, now with two capacitors side by side and a heavy load."),
            ("one", [{"set": {"c2": 1e-6}}, {"point": "C1"}], "First with the second one almost gone. The output sags by about four volts between two peaks."),
            ("two", [{"ghost": True}, {"set": {"c2": 2.2e-5}}, {"point": "C2", "note": "back again"}], "Now C 2 is back. Side by side, the two work as one capacitor of twice the size."),
            ("less", [{"point": "out"}], "The sag is under three volts now. The bigger tank takes longer to empty."),
            ("ask", [{"point": "C2"}], "Your turn. If C 2 gets ten times bigger, what happens to the average voltage?",
             _ask(["It rises", "It falls", "It stays"], 0, "Right. Less sag means the average moves up, toward the peak.", "It rises. Less sag means the average moves up, toward the peak.")),
            ("huge", [{"ghost": True}, {"set": {"c2": 2.2e-4}}], "Almost flat. The ripple is well under a volt."),
            ("life", [{"reset": True}], "Bigger is not free. A big capacitor pulls short, hard bursts of current through the diodes."),
        ],
        "predict": {"set": {"rl": 1200}, "ask": "RL is almost four times bigger now, so the load takes much less current. Draw the output.", "why": "Less current drains the capacitors, so they sag only about one volt."},
        "explain": {"q": "Why does a second capacitor make the ripple smaller?",
                    "ideas": _ideas(("store", "together they store more charge", "more charge|stores more|store more|bigger|twice|double|larger|more capacit"),
                                    ("slow", "so the voltage falls more slowly between two peaks", "slow|half as fast|less drop|drain|discharg|sag|falls less|longer|empties")),
                    "model": "Two capacitors side by side store twice the charge. The load takes the same current, so the voltage falls only half as fast between two peaks."},
        "alone": {"set": {"rl": 560}, "ask": "RL is 560 ohms now, so the load takes about 12 milliamps. The capacitors have 44 microfarads together and feed it for about 7 milliseconds. How big is the ripple, roughly?",
                  "fact": "output_vpp", "unit": "V", "tol": 25, "how": "12 milliamps times 7 milliseconds is 84 microcoulombs. Divided by 44 microfarads, that is about 1.9 volts."},
    },
    "Zener regulator": {
        "lesson": [
            ("build", [{"build": True}], "A bridge, a capacitor, and at the end a zener diode that should hold the output still."),
            ("zener", [{"point": "D5", "note": "4.7 V"}], "A zener runs backwards on purpose. At about four point seven volts it lets current through, and holds that voltage."),
            ("r", [{"point": "R1"}], "R 1 stands between the capacitor and the output. It takes whatever voltage is left over."),
            ("share", [{"point": "RL"}], "The current through R 1 is shared. The load takes what it needs, the zener takes the rest."),
            ("ask", [{"point": "D5"}], "Your turn. What happens if the load wants more than R 1 can deliver?",
             _ask(["The output falls", "The zener gives more", "Nothing"], 0, "Yes. Then nothing is left for the zener, and it lets go.", "The output falls. Nothing is left for the zener, and it lets go.")),
            ("heavy", [{"ghost": True}, {"set": {"rl": 330}}, {"point": "D5", "note": "no current left"}], "At three hundred thirty ohms it happens. The average drops below four volts, and the ripple is back."),
            ("life", [{"reset": True}], "Every zener regulator has this limit. You choose R 1 for the heaviest load you expect."),
        ],
        "predict": {"set": {"rl": 100}, "ask": "The load is down to 100 ohms. Draw the output.", "why": "The load takes everything R1 can give. The zener is out, and only a divider is left."},
        "explain": {"q": "At 330 ohms the output falls below 4.7 volts. Why can't the zener stop that?",
                    "ideas": _ideas(("take", "the load takes all the current that R1 can deliver", "load takes|load needs|load wants|all the current|more current|too much current|load draws|load uses"),
                                    ("none", "so no current is left for the zener", "no current|nothing left|none left|zener is off|stops conducting|not enough|zener gets|left for the zener")),
                    "model": "At 330 ohms the load takes all the current that R1 can deliver. Nothing is left for the zener, and without current it cannot hold its voltage."},
        "alone": {"set": {"rl": 470}, "ask": "RL is 470 ohms now, and the output averages 4.16 volts. How much current does the load take, in milliamps?", "fact": "current_in_rl_ma", "unit": "mA", "tol": 5,
                  "how": "4.16 volts divided by 470 ohms is 8.85 milliamps."},
    },
    # ---- Experiment 3
    "Emitter-stabilized bias": {
        "lesson": [
            ("build", [{"build": True}], "One transistor, and a resistor in its emitter that keeps it honest."),
            ("base", [{"point": "RB"}], "A tiny current comes in through these two resistors. About thirty microamps."),
            ("times", [{"point": "Q1", "note": "times 300"}], "The transistor multiplies it. Almost ten milliamps run from the supply down through the collector."),
            ("re", [{"point": "RE"}], "Now the trick. If that current grows, the voltage across R E grows too, and that pushes the base current back."),
            ("ask", [{"point": "RC"}], "Your turn. If R C gets bigger, where does the output go?",
             _ask(["Up", "Down", "It stays"], 1, "Down. The same current loses more voltage in a bigger resistor.")),
            ("middle", [{"set": {"rc": 560}}, {"point": "out"}], "Same current, bigger resistor, and the output rests near the middle."),
            ("life", [{"reset": True}, {"point": "RADJ"}], "In the middle a signal can go up and down equally far. That is why this resistor is adjustable."),
        ],
        "predict": {"set": {"rc": 1000}, "ask": "RC is one kiloohm now. The current would need almost ten volts across it. What happens?",
                    "choices": ["The transistor saturates", "The output climbs to 10 volts", "Nothing changes"], "right": 0,
                    "why": "No voltage is left for the transistor. It is fully open, and the current can't grow any more."},
        "explain": {"q": "How does RE keep the collector current steady?",
                    "ideas": _ideas(("rise", "more current raises the voltage across RE", "voltage across|emitter voltage|emitter goes up|rises|more voltage|higher|drop across|goes up"),
                                    ("back", "that leaves less for the base, so the current falls back", "less base|base current|pushes back|reduces|feedback|less current|smaller|falls back")),
                    "model": "If the current grows, the voltage across RE grows too. That leaves less voltage to push current into the base, so the collector current falls back."},
        "alone": {"set": {"rc": 470}, "ask": "RC is 470 ohms now, and the collector current is still about 9.5 milliamps. What is the collector voltage?", "fact": "output_at_rest_v", "unit": "V", "tol": 5,
                  "how": "9.5 milliamps times 470 ohms is about 4.5 volts. 10 minus 4.5 is 5.5 volts."},
    },
    "Transistor as a switch": {
        "lesson": [
            ("build", [{"build": True}], "One transistor, used as a switch. It should be on or off, nothing in between."),
            ("off", [{"hold": "down"}, {"point": "Q1", "note": "off"}], "Input low. No base current, no collector current. The output sits at ten volts."),
            ("on", [{"hold": "up"}, {"point": "Q1", "note": "on"}], "Input high. The base current opens it fully, and the output drops to almost zero."),
            ("between", [{"play": True}, {"point": "out"}], "On the way it passes a range where it is neither. There it is an amplifier, and there it gets warm."),
            ("ask", [{"point": "RB"}], "Your turn. I make R B smaller, so more base current flows. What happens to that range?",
             _ask(["It gets narrower", "It gets wider", "Nothing"], 0, "Right. Now a little input voltage is enough to go from off to on.", "It gets narrower. A little input voltage is enough to go from off to on.")),
            ("snap", [{"ghost": True}, {"set": {"rb": 10000}}, {"point": "Q1"}], "Now it snaps. Just above the threshold it is already fully open."),
            ("life", [{"reset": True}], "This is how a small computer turns on a lamp or a motor. A small current commands a large one."),
        ],
        "predict": {"set": {"rb": 470000}, "ask": "RB is almost five times bigger now. Draw the output.", "why": "Too little base current. The transistor never opens fully, so the output stays above seven volts."},
        "explain": {"q": "What must happen for the output to reach almost zero volts?",
                    "ideas": _ideas(("base", "enough base current has to flow", "base current|enough current|current into the base|current in the base|high input|input is high|input high"),
                                    ("full", "then the transistor is fully open, or saturated", "saturat|fully|completely|all the way|closed switch|wide open")),
                    "model": "Enough current has to flow into the base. Then the transistor is fully open, which is called saturated, and hardly any voltage is left across it."},
        "alone": {"set": {"rb": 200000}, "ask": "RB is 200 kiloohms now and the input peaks at 5 volts. The base needs 0.7 volts, the transistor multiplies by 300, and RC is 1 kiloohm. What is the lowest output voltage?", "fact": "output_low", "unit": "V", "tol": 10,
                  "how": "4.3 volts across 200 kiloohms is 21.5 microamps. Times 300 is 6.5 milliamps, which takes 6.5 volts across RC. That leaves 3.5 volts."},
    },
    "Switching a square wave": {
        "lesson": [
            ("build", [{"build": True}], "The same switch, now driven by a square wave, a thousand times per second."),
            ("on", [{"hold": "up"}, {"point": "Q1", "note": "on"}], "The input is at ten volts. The transistor is open, and the output is down."),
            ("off", [{"hold": "down"}, {"point": "RC"}], "The input is at zero. The transistor shuts, and R C pulls the output up again."),
            ("flip", [{"play": True}, {"point": "out"}], "So the wave comes out upside down. High becomes low, low becomes high."),
            ("ask", [{"point": "Q1"}], "Your turn. I make the input a hundred times faster. What goes wrong first?",
             _ask(["It turns off too late", "It turns on too late", "The output gets bigger"], 0, "Right. The charge in the base needs time to leave.", "It turns off too late. The charge in the base needs time to leave.")),
            ("fast", [{"set": {"frequency": 100000}}, {"point": "Q1", "note": "still emptying"}], "At one hundred kilohertz the low part is already longer than the high part."),
            ("life", [{"reset": True}], "Every logic chip fights this delay. It limits how fast a computer can count."),
        ],
        "predict": {"set": {"rb": 1000000}, "ask": "RB is ten times bigger now, so the base gets ten times less current. What happens to the output?",
                    "choices": ["It still switches fully", "It stops halfway", "It stays at 10 volts"], "right": 0,
                    "why": "Ten microamps times 300 is still enough to pull the output to the bottom."},
        "explain": {"q": "Why does the output come out upside down?",
                    "ideas": _ideas(("on", "a high input opens the transistor, and it pulls the output low", "turns on|opens|conducts|pulls|to ground|saturat|goes low"),
                                    ("off", "a low input shuts it, and RC pulls the output up", "turns off|shuts|closes|off|rc|pulled up|supply|goes high")),
                    "model": "A high input opens the transistor, and it pulls the output down. A low input shuts it, and RC pulls the output up to the supply."},
        "alone": {"set": {"rc": 2200}, "ask": "The transistor is on for half of the time, and off for the other half. What is the average output voltage?", "fact": "output_mean", "unit": "V", "tol": 6,
                  "how": "Half of the time 10 volts, half of the time almost zero. That makes 5 volts."},
    },
    # ---- Experiment 4
    "Loaded common-emitter stage": {
        "lesson": [
            ("build", [{"build": True}], "An amplifier with a single transistor. Fifteen volts feed it, a tiny wave drives it."),
            ("bias", [{"point": "R1"}], "Two resistors hold the base at a resting point. The wave rides on top of it."),
            ("up", [{"hold": "up"}, {"point": "Q1", "note": "more current"}], "The input goes up, and the transistor lets more current through."),
            ("drop", [{"point": "RC"}], "More current loses more voltage in R C. So the output goes down while the input goes up."),
            ("ask", [{"play": True}, {"point": "RE"}], "Your turn. If R E gets smaller, what happens to the gain?",
             _ask(["It grows", "It shrinks", "Nothing changes"], 0, "Right. R E holds the current back. Less of it, more gain.", "It grows. R E holds the current back. Less of it, more gain.")),
            ("half", [{"ghost": True}, {"set": {"re": 600}}, {"point": "RE"}], "Half the resistor, and the output is twice as big."),
            ("life", [{"reset": True}], "The gain is about the collector load divided by R E. Two resistors decide it, not the transistor."),
        ],
        "predict": {"set": {"rl": 1000}, "ask": "The load is only one kiloohm now. Draw the output.", "why": "For the signal the load sits next to RC. Together they are small, so less than a third of the swing is left."},
        "explain": {"q": "Why does the output go down when the input goes up?",
                    "ideas": _ideas(("more", "a higher input lets more current through the transistor", "more current|current grows|current increases|current goes up|current rises|bigger current"),
                                    ("lose", "more current loses more voltage across RC", "rc|r c|collector resistor|voltage drop|drops more|loses|across the resistor")),
                    "model": "A higher input lets more current through the transistor. That current loses more voltage across RC, so the collector goes down."},
        "alone": {"set": {"re": 2400}, "ask": "RE is 2.4 kiloohms now. For the signal, RC and RL together are about 2.77 kiloohms. How many times bigger is the output than the input?", "fact": "gain_times", "unit": "times", "tol": 8,
                  "how": "2.77 divided by 2.4 is about 1.15."},
    },
    "Emitter capacitor added": {
        "lesson": [
            ("build", [{"build": True}], "The same amplifier, with one more capacitor."),
            ("wire", [{"point": "CE", "note": "a wire for the signal"}], "For the signal this capacitor is almost a wire. It takes R E out of the way."),
            ("bias", [{"point": "RE"}], "For the resting point nothing changed. A capacitor blocks steady current, so R E still does its job."),
            ("gain", [{"point": "out"}], "Five millivolts of peak go in. About seven hundred millivolts come out, from top to bottom."),
            ("ask", [{"point": "CE"}], "Your turn. What if this capacitor is much too small?",
             _ask(["The gain drops", "The gain grows", "The resting point moves"], 0, "Yes. At this frequency a small capacitor is no wire.", "The gain drops. At this frequency a small capacitor is no wire.")),
            ("tiny", [{"ghost": True}, {"set": {"ce": 1e-7}}, {"point": "RE", "note": "back in the way"}], "Almost all of the gain is gone. The signal has to cross R E again."),
            ("life", [{"reset": True}], "One cheap capacitor, about thirty times more gain. The price is that the gain now depends on the transistor and its temperature."),
        ],
        "predict": {"set": {"amplitude": 0.05}, "ask": "The input is ten times bigger now. Draw the output.", "why": "The top and the bottom are no longer the same. The gain changes along the wave, and that is distortion."},
        "explain": {"q": "How can one capacitor raise the gain without moving the resting point?",
                    "ideas": _ideas(("ac", "the signal passes RE through the capacitor", "signal|bypass|around|short|wire|ac"),
                                    ("dc", "steady current can't pass it, so the resting point stays", "blocks|dc|steady|bias|resting|open for")),
                    "model": "For the signal the capacitor is a short around RE, so the gain is no longer held back. For steady current it is open, so RE still sets the resting point."},
        "alone": {"set": {"rl": 3600}, "ask": "RL drops from 12 to 3.6 kiloohms, the same as RC. For the signal, RC and RL together go from 2.77 to 1.8 kiloohms. The gain was 72. What is it now?", "fact": "gain_times", "unit": "times", "tol": 8,
                  "how": "The gain follows the collector load. 72 times 1.8 divided by 2.77 is about 47."},
    },
    "Emitter follower": {
        "lesson": [
            ("build", [{"build": True}], "An amplifier that doesn't amplify. The output is taken at the emitter."),
            ("copy", [{"point": "Q1"}], "The emitter follows the base, always one small step below. So the output copies the input."),
            ("load", [{"point": "RL"}], "The load is only one hundred ohms. A weak source could never drive it."),
            ("from", [{"point": "VCC", "note": "from here"}], "But the current for it comes from the supply. The source only has to say how much."),
            ("ask", [{"point": "RL"}], "Your turn. The load gets much lighter, ten kiloohms. What happens to the gain?",
             _ask(["It gets close to one", "It goes to ten", "It falls"], 0, "Right. Almost nothing is lost on the way any more.", "It gets close to one. Almost nothing is lost on the way any more.")),
            ("light", [{"ghost": True}, {"set": {"rl": 10000}}, {"point": "out"}], "Now input and output are almost the same wave."),
            ("life", [{"reset": True}], "You find it right before a loudspeaker or a long cable. The signal is not bigger, but stronger."),
        ],
        "predict": {"set": {"amplitude": 1.5}, "ask": "The input is three times bigger now. Draw the output.", "why": "The bottom is cut. On the way down the transistor shuts, and RE alone is too weak to pull the load."},
        "explain": {"q": "The follower has no voltage gain. What is it good for?",
                    "ideas": _ideas(("load", "it can drive a heavy load", "drive|heavy|load|speaker|low resist|cable"),
                                    ("current", "the current comes from the supply, not from the source", "supply|more current|current gain|from the source|power|buffer|impedance|current comes")),
                    "model": "It can drive a heavy load that the source could not. The voltage stays the same, but the current for the load comes from the supply."},
        "alone": {"set": {"amplitude": 0.2, "rl": 10000}, "ask": "The input peak is 0.2 volts, and the load is light. How big is the output, from the lowest to the highest point?", "fact": "output_vpp", "unit": "V", "tol": 5,
                  "how": "The gain is almost one, so the swing is twice the peak. That is 0.4 volts."},
    },
    # ---- Experiment 5
    "NMOS inverter transfer": {
        "lesson": [
            ("build", [{"build": True}], "One MOSFET and one resistor. The gate takes no current at all."),
            ("off", [{"hold": "down"}, {"point": "M1", "note": "off"}], "The gate is low. Below about two volts nothing flows, and the output sits at the supply."),
            ("on", [{"hold": "up"}, {"point": "M1", "note": "on"}], "The gate is high. Now current flows, and R D turns it into a lower output."),
            ("curve", [{"play": True}, {"point": "out"}], "Look at the shape. The current grows with the square of the voltage, so the output falls in a curve, not in a line."),
            ("ask", [{"point": "RD"}], "Your turn. If R D gets bigger, how far down does the output go?",
             _ask(["Further down", "Not as far", "No change"], 0, "Yes. The same current loses more voltage in a bigger resistor.", "Further down. The same current loses more voltage in a bigger resistor.")),
            ("more", [{"ghost": True}, {"set": {"rd": 1000}}, {"point": "RD"}], "With one kiloohm it comes close to one volt."),
            ("life", [{"reset": True}], "Billions of these sit in your phone. High in, low out. That is a logic gate. Now drive it with your own hand."),
        ],
        "predict": {"set": {"rd": 4700}, "ask": "RD is nine times bigger now. Draw the output.", "why": "A little current is enough now. The output falls early, and stays flat near zero."},
        "explain": {"q": "The output sits at 10 volts for a while. Why there, and why not higher?",
                    "ideas": _ideas(("off", "below the threshold no current flows", "threshold|no current|off|not conduct|shut|below two|below 2|closed"),
                                    ("supply", "without current RD loses nothing, so the output is at the supply", "supply|vdd|no drop|no voltage drop|loses nothing|nothing across|highest")),
                    "model": "Below the threshold no current flows. Without current nothing is lost across RD, so the output sits at the supply, and there is no higher voltage in this circuit."},
        "alone": {"set": {"rd": 1000}, "ask": "RD is 1 kiloohm now. At rest the gate is at 3 volts, and 1 milliamp flows. Where does the output rest?", "fact": "output_at_rest_v", "unit": "V", "tol": 3,
                  "how": "1 milliamp through 1 kiloohm is 1 volt. 10 minus 1 is 9 volts."},
    },
    "Drain current through RS": {
        "lesson": [
            ("build", [{"build": True}], "The MOSFET again, now with the resistor below it. The voltage across it shows the current."),
            ("sleep", [{"hold": "down"}, {"point": "M1", "note": "asleep"}], "At first nothing happens. The gate must be about two volts above the source."),
            ("wake", [{"hold": "up"}, {"point": "RS"}], "Now it is awake. Every milliamp through R S shows up as two volts."),
            ("back", [{"play": True}, {"point": "M1"}], "But R S pushes back. More current lifts the source, and that closes the gate a little."),
            ("ask", [{"point": "RS"}], "Your turn. With a smaller R S, does more or less current flow?",
             _ask(["More", "Less", "The same"], 0, "More. There is less to push back.")),
            ("small", [{"ghost": True}, {"set": {"rs": 200}}, {"point": "RS"}], "The voltage is smaller, but the current is about five times higher."),
            ("life", [{"reset": True}], "Put this on a scope in X Y mode, and you see the curve of the transistor itself."),
        ],
        "predict": {"set": {"rs": 500}, "ask": "RS is four times smaller now. Draw the voltage across it.", "why": "Three times more current flows, but through a resistor four times smaller. So the voltage drops a little, not to a quarter."},
        "explain": {"q": "Why is there no current at the bottom of the wave?",
                    "ideas": _ideas(("threshold", "the gate is below the threshold", "threshold|two volts|2 volts|enough voltage|high enough|too low|not enough"),
                                    ("channel", "so there is no channel for the current", "channel|open|conduct|turn on|turned on|shut|off|path")),
                    "model": "The gate has to be about two volts above the source. Below that there is no channel in the MOSFET, so no current can flow."},
        "alone": {"set": {"rs": 1000}, "ask": "RS is 1 kiloohm now and shows 1.7 volts at rest. What is the drain current, in milliamps?", "fact": "output_at_rest_v", "unit": "mA", "tol": 4,
                  "how": "1.7 volts divided by 1 kiloohm is 1.7 milliamps."},
    },
    "MOSFET amplifier": {
        "lesson": [
            ("build", [{"build": True}], "A MOSFET amplifier, running from plus ten and minus ten volts."),
            ("gate", [{"point": "CI"}], "The signal enters through a capacitor. The gate takes no current, so the source hardly notices it."),
            ("turn", [{"point": "RD"}], "The gate steers about one milliamp. R D turns every change of it into a bigger voltage."),
            ("ask", [{"point": "RS"}], "Your turn. What does R S do to the gain?",
             _ask(["It lowers it", "It raises it", "Nothing"], 0, "Right. It works against every change, so the gain stays small but steady.", "It lowers it. It works against every change, so the gain stays small but steady.")),
            ("half", [{"ghost": True}, {"set": {"rs": 1000}}, {"point": "RS"}], "Half of R S, and the gain almost doubles."),
            ("life", [{"reset": True}], "The gain is only three. But it hardly depends on the transistor, and that is often worth more."),
        ],
        "predict": {"set": {"rd": 3000}, "ask": "RD is less than half as big now. Draw the output.", "why": "The same changing current makes less voltage in a smaller resistor."},
        "explain": {"q": "Why does RS make the gain smaller?",
                    "ideas": _ideas(("lift", "more current lifts the source", "source goes up|source voltage|lifts|rises|raises|voltage across rs|source follows"),
                                    ("less", "so less of the input is left between gate and source", "less|gate to source|vgs|between gate|pushes back|feedback|smaller|works against")),
                    "model": "When the current grows, the voltage across RS grows and lifts the source. So less of the input is left between gate and source, and the current changes less."},
        "alone": {"set": {"rd": 3750}, "ask": "RD is half as big now, 3.75 kiloohms. The gain was 3. How many times bigger is the output than the input now?", "fact": "gain_times", "unit": "times", "tol": 6,
                  "how": "The gain follows RD. Half of it leaves 1.5."},
    },
    # ---- Experiment 6
    "Bypassed amplifier design": {
        "lesson": [
            ("build", [{"build": True}], "The strong amplifier again. This time we ask how slow a signal it can still amplify."),
            ("mid", [{"point": "CE", "note": "like a wire"}], "At ten kilohertz all three capacitors behave like wires. The gain is over one hundred."),
            ("slow", [{"ghost": True}, {"set": {"frequency": 100}}, {"point": "out"}], "Now a slow signal, one hundred hertz. The gain is down to nineteen."),
            ("blame", [{"point": "CE", "note": "no wire any more"}], "This capacitor is to blame. For a slow signal it is no wire any more, so R E is back in the way."),
            ("ask", [{"point": "CE"}], "Your turn. How do you get the slow signals back?",
             _ask(["A bigger capacitor", "A smaller capacitor", "A bigger RE"], 0, "Yes. Ten times the capacitance reaches ten times lower.", "With a bigger capacitor. Ten times the capacitance reaches ten times lower.")),
            ("big", [{"ghost": True}, {"set": {"ce": 0.00047}}, {"point": "CE", "note": "ten times bigger"}], "There it is. The same slow signal, and the gain is back at one hundred."),
            ("life", [{"reset": True}], "That is why a small radio sounds thin. The bass never gets through its small capacitors."),
        ],
        "predict": {"set": {"rl": 100}, "ask": "The load is only 100 ohms now. Draw the output.", "why": "For the signal the load sits next to RC. Together they are small, so only about a seventh of the gain is left."},
        "explain": {"q": "Why does the gain drop at low frequencies?",
                    "ideas": _ideas(("cap", "a slow signal can't pass the capacitor easily", "capacitor|slow|impedance|reactance|not a short|no wire|blocks"),
                                    ("re", "so RE holds the current back again", "re |r e|emitter resistor|holds|back in|feedback|less gain|not bypassed")),
                    "model": "For slow signals the emitter capacitor is no longer a short. So RE is back in the path, it holds the current back, and the gain drops."},
        "alone": {"set": {"frequency": 100}, "ask": "At 100 hertz the gain is 25.6 decibels. How many times bigger is the output than the input?", "fact": "gain_times", "unit": "times", "tol": 6,
                  "how": "25.6 divided by 20 is 1.28. Ten to the power of 1.28 is 19."},
    },
    "Common-collector amplifier": {
        "lesson": [
            ("build", [{"build": True}], "The follower again. Now we look for the lowest note it can still play."),
            ("mid", [{"point": "out"}], "In the middle of the band the gain is one. What goes in comes out."),
            ("speaker", [{"ghost": True}, {"set": {"rl": 8}}, {"point": "RL", "note": "a loudspeaker"}], "Now the load is a loudspeaker with only eight ohms. The output already gets smaller."),
            ("ask", [{"point": "CO"}], "Your turn. Now I play a low note, one hundred hertz. What happens?",
             _ask(["It gets much quieter", "It gets louder", "No change"], 0, "Right. The capacitor runs empty before the wave turns around.", "It gets much quieter. The capacitor runs empty before the wave turns around.")),
            ("low", [{"ghost": True}, {"set": {"frequency": 100}}, {"point": "CO", "note": "runs empty"}], "Only about a fifth is left. With eight ohms this capacitor empties very fast."),
            ("life", [{"reset": True}], "Small load, big capacitor. That is why loudspeaker outputs carry such fat ones."),
        ],
        "predict": {"set": {"rl": 8}, "ask": "The load is an 8 ohm loudspeaker now. Draw the output.", "why": "The wave is smaller, and the bottom is flat. On the way down the transistor shuts and can't push any more."},
        "explain": {"q": "Why does a smaller load resistor cut off the low notes?",
                    "ideas": _ideas(("fast", "the output capacitor empties faster through a small resistor", "faster|empties|empty|discharg|drain|quick"),
                                    ("slow", "a slow wave takes longer than the capacitor lasts", "slow|long|time constant|r times c|rc|before|low frequency takes")),
                    "model": "The output capacitor empties faster through a small resistor. A slow wave takes longer than the charge lasts, so it no longer reaches the load."},
        "alone": {"set": {"rl": 100}, "ask": "With 100 ohms the gain is 0.947. The input peak is 0.1 volts. How big is the output, from the lowest to the highest point?", "fact": "output_vpp", "unit": "V", "tol": 4,
                  "how": "The input swings 0.2 volts. Times 0.947 that is 0.189 volts."},
    },
    # ---- Experiment 7
    "Current mirror": {
        "lesson": [
            ("build", [{"build": True}], "Two transistors that share one idea. What the left one does, the right one copies."),
            ("ref", [{"point": "RREF"}], "This resistor sets the current through the left one. About four and a half milliamps."),
            ("copy", [{"point": "Q4", "note": "the copy"}], "Both bases are tied together, so the right one opens just as far. It carries the same current."),
            ("load", [{"point": "RL"}], "Whatever hangs here gets the same four and a half milliamps."),
            ("ask", [{"point": "RL"}], "Your turn. I cut the load resistor in half. What happens to its current?",
             _ask(["It stays", "It doubles", "It halves"], 0, "It stays. Only the voltage changes.")),
            ("half", [{"ghost": True}, {"set": {"rl": 750}}, {"point": "out"}], "Half the resistor, half the voltage, the same current."),
            ("limit", [{"set": {"rl": 3300}}, {"point": "Q4", "note": "no room left"}], "But there is a limit. With a big load no voltage is left for the transistor, and the copy fails."),
            ("life", [{"reset": True}], "Chips are full of these. One good current, copied wherever it is needed."),
        ],
        "predict": {"set": {"rref": 4800}, "ask": "RREF is twice as big now. Draw the output.", "why": "Half the current, so half the voltage across the load. The output moves up, to about minus three and a half volts."},
        "explain": {"q": "Why does the right transistor carry the same current as the left one?",
                    "ideas": _ideas(("same", "both bases sit at the same voltage", "same base|bases|same voltage|tied|connected|share"),
                                    ("equal", "equal transistors then open equally far", "same transistor|identical|equal|matched|alike|same current|open the same|same size")),
                    "model": "Both bases sit at the same voltage. The transistors are alike, so they open equally far and carry the same current."},
        "alone": {"set": {"rl": 1000}, "ask": "The current is 4.5 milliamps and RL is 1 kiloohm now. What is the voltage at the output? Mind the sign.", "fact": "output_at_rest_v", "unit": "V", "tol": 4,
                  "how": "4.5 milliamps through 1 kiloohm is 4.5 volts. The current flows down from ground, so the output is at minus 4.5 volts."},
    },
    "Differential pair with current mirror": {
        "lesson": [
            ("build", [{"build": True}], "Two transistors share one current. A mirror below makes sure it never changes."),
            ("share", [{"point": "Q4", "note": "always 4.5 mA"}], "The mirror pulls four and a half milliamps, no matter what."),
            ("rest", [{"point": "RC2"}], "At rest each side gets half of it."),
            ("tilt", [{"hold": "up"}, {"point": "Q1", "note": "takes more"}], "Now the left input goes up, by only ten millivolts. The left side takes more, so the right side gets less."),
            ("out", [{"point": "out"}], "Less current in R C 2 lets our output rise, by about one volt."),
            ("ask", [{"play": True}], "Your turn. Both inputs go up together. What does the output do?",
             _ask(["Almost nothing", "It rises", "It falls"], 0, "Right. Nobody gains, because the shared current is fixed.", "Almost nothing. Nobody gains, because the shared current is fixed.")),
            ("life", [{"reset": True}], "That is how a heart monitor finds one millivolt in a room full of mains hum. The hum hits both inputs, the heart only one."),
        ],
        "predict": {"set": {"amplitude": 0.2}, "ask": "The input is twenty times bigger now. Draw the output.", "why": "Soon one side has all the current, and the output can't move any further. So the wave is cut flat at the top and the bottom."},
        "explain": {"q": "What happens when both inputs move together, and why?",
                    "ideas": _ideas(("fixed", "the shared current is fixed", "fixed|constant|same total|mirror|current source|shared|never changes"),
                                    ("none", "neither side gets more, so the output stays", "neither|no difference|nothing|stays|cancel|same on both|doesn't change|does not change|barely|hardly")),
                    "model": "Almost nothing happens. The mirror keeps the shared current fixed, and neither side gets more than the other, so the output stays."},
        "alone": {"set": {"rc2": 2150}, "ask": "RC2 is half as big now. The gain was 104. How many times bigger is the output than the input now?", "fact": "gain_times", "unit": "times", "tol": 8,
                  "how": "The gain follows RC2. Half of 104 is 52."},
    },
    # ---- Experiment 8
    "Comparator": {
        "lesson": [
            ("build", [{"build": True}], "An op-amp without feedback. It can only say yes or no."),
            ("line", [{"point": "RI3"}], "These two resistors draw the line. Is the input above one point one volts?"),
            ("no", [{"hold": "down"}, {"point": "EU1", "note": "no"}], "Below the line the answer is no. The output sits at minus twelve volts."),
            ("yes", [{"hold": "up"}, {"point": "EU1", "note": "yes"}], "Above it the answer is yes. The output jumps to plus twelve."),
            ("ask", [{"play": True}, {"point": "RI3"}], "Your turn. I make R I 3 smaller, so the line moves down. Is the output high for longer, or shorter?",
             _ask(["Longer", "Shorter", "The same"], 0, "Longer. The input stays above the line for more of the time.")),
            ("lower", [{"ghost": True}, {"set": {"ri3": 100}}, {"point": "out"}], "The line is near zero now, so the output is high for almost half of the time."),
            ("life", [{"reset": True}], "A thermostat works like this. One line, two answers. Try it with your own hand."),
        ],
        "predict": {"set": {"amplitude": 5}, "ask": "The input is a 5 volt triangle now. Draw the output.", "why": "It crosses the line earlier and comes back later, so the output stays high longer. The height does not change."},
        "explain": {"q": "Why does the output only have two levels?",
                    "ideas": _ideas(("gain", "without feedback the gain is huge", "feedback|huge|gain|open loop|amplif|very big"),
                                    ("rail", "so the output runs into one of the supplies", "supply|supplies|12|twelve|rail|limit|maximum|as far as")),
                    "model": "Without feedback the gain is huge. The smallest difference at the inputs drives the output into the plus supply or the minus supply."},
        "alone": {"set": {"ri3": 2000}, "ask": "RI2 is 10 kiloohms and RI3 is 2 kiloohms now, on a 12 volt supply. At which input voltage does the output switch?", "fact": "rest_thr_v", "unit": "V", "tol": 4,
                  "how": "The divider gives 12 volts times 2 divided by 12. That is 2 volts."},
    },
    "Differentiator": {
        "lesson": [
            ("build", [{"build": True}], "An op-amp again, but now the capacitor comes first."),
            ("change", [{"point": "CI"}], "Current only flows through a capacitor while its voltage changes. The faster it changes, the more flows."),
            ("turn", [{"point": "RF"}], "That current has to pass R F, and there it becomes the output."),
            ("two", [{"point": "out"}], "A triangle has only two slopes, up and down. So the output has only two levels."),
            ("ask", [{"point": "CI"}], "Your turn. I double the frequency. What happens to the output?",
             _ask(["It doubles", "It halves", "It stays"], 0, "Right. Twice as fast means twice as steep.", "It doubles. Twice as fast means twice as steep.")),
            ("steep", [{"ghost": True}, {"set": {"frequency": 1000}}, {"point": "out"}], "Steeper sides, and twice the output."),
            ("life", [{"reset": True}], "Position goes in, speed comes out. Many sensors use exactly this."),
        ],
        "predict": {"set": {"rf": 20000}, "ask": "RF is twice as big now. Draw the output.", "why": "The same current through twice the resistor makes twice the output."},
        "explain": {"q": "A triangle goes in. Why does a square wave come out?",
                    "ideas": _ideas(("slope", "a triangle has only two steady slopes", "slope|steady|constant|same speed|steep|rate|straight"),
                                    ("follow", "the output follows the slope, not the height", "follows|depends on|derivative|how fast|change|proportional|speed of")),
                    "model": "The output follows how fast the input changes, not how high it is. A triangle has two steady slopes, so the output has two steady levels."},
        "alone": {"set": {"ci": 2e-8}, "ask": "CI is 20 nanofarads now. The input climbs 10 volts in 1 millisecond, and RF is 10 kiloohms. How high is the output?", "fact": "output_peak", "unit": "V", "tol": 5,
                  "how": "20 nanofarads times 10 volts per millisecond is 0.2 milliamps. Times 10 kiloohms is 2 volts."},
    },
    # ---- The basics, and labs from other courses
    "Resistive divider": {
        "lesson": [
            ("build", [{"build": True}], "Two resistors share one voltage."),
            ("share", [{"point": "R2"}], "The same current runs through both. The bigger one keeps the bigger share."),
            ("ask", [{"point": "R2"}], "Your turn. If R 2 gets smaller, what happens to the output?",
             _ask(["It falls", "It rises", "Nothing"], 0, "Right. A smaller resistor keeps a smaller share.", "It falls. A smaller resistor keeps a smaller share.")),
            ("equal", [{"ghost": True}, {"set": {"r2": 1000}}, {"point": "out"}], "Two equal resistors now, so exactly half of the voltage."),
            ("life", [{"reset": True}], "Every volume knob is a divider that you turn with your hand."),
        ],
        "predict": {"set": {"r2": 300}, "ask": "R2 is only 300 ohms now. Draw the output.", "why": "Most of the voltage stays across R1, so the output is low and hardly moves."},
        "explain": {"q": "Why does the output drop when R2 gets smaller?",
                    "ideas": _ideas(("same", "the same current flows through both resistors", "same current|both resistors|series|one current"),
                                    ("share", "the smaller resistor keeps the smaller share of the voltage", "share|smaller part|less voltage|ratio|proportion|r1 takes|more across r1")),
                    "model": "The same current flows through both resistors. So the voltage is shared in proportion, and a smaller R2 keeps a smaller part."},
        "alone": {"set": {"r2": 4000}, "ask": "R1 is 1 kiloohm, R2 is 4 kiloohms now, and the source rests at 5 volts. What is the output at rest?", "fact": "output_at_rest_v", "unit": "V", "tol": 3,
                  "how": "R2 keeps 4 of 5 parts. 5 volts times 4 divided by 5 is 4 volts."},
    },
    "Diode limiter": {
        "lesson": [
            ("build", [{"build": True}], "A resistor, and a diode that draws a line."),
            ("line", [{"hold": "up"}, {"point": "D1", "note": "open"}], "Above about six tenths of a volt the diode opens. The output can't go higher."),
            ("free", [{"hold": "down"}, {"point": "D1", "note": "shut"}], "Below zero it is shut, so that half passes whole."),
            ("ask", [{"play": True}, {"point": "D1"}], "Your turn. The input goes up to ten volts. Does the line move?",
             _ask(["Hardly", "It goes five times higher", "It disappears"], 0, "Right. R 1 takes the rest.", "It hardly moves. R 1 takes the rest.")),
            ("big", [{"ghost": True}, {"set": {"amplitude": 10}}, {"point": "R1"}], "Ten volts in, and the top is still below one volt."),
            ("life", [{"reset": True}], "Guitar pedals do this on purpose. A wave with cut tops sounds rough."),
        ],
        "predict": {"set": {"amplitude": 0.2}, "ask": "The input is only 0.2 volts now. Draw the output.", "why": "Too small to open the diode, so nothing is cut."},
        "explain": {"q": "Why is only the top of the wave cut?",
                    "ideas": _ideas(("open", "the diode opens when the output is positive enough", "opens|conducts|positive|forward|turns on|above"),
                                    ("shut", "it stays shut for the negative half", "negative|shut|blocks|reverse|closed|off|below zero")),
                    "model": "The diode opens when the output gets positive enough, and holds it there. In the negative half it is shut, so nothing is cut."},
        "alone": {"set": {"amplitude": 5}, "ask": "The input is a sine with a 5 volt peak now. How far is it from the lowest to the highest point of the output?", "fact": "output_vpp", "unit": "V", "tol": 6,
                  "how": "The bottom goes to minus 5. The top stops near 0.7. Together that is 5.7 volts."},
    },
    "MOSFET switching and clipping": {
        "lesson": [
            ("build", [{"build": True}], "A small MOSFET, driven right through its threshold."),
            ("off", [{"hold": "down"}, {"point": "M1", "note": "off"}], "The gate is low. No current, so the output sits at five volts."),
            ("on", [{"hold": "up"}, {"point": "M1", "note": "on"}], "The gate is high. The output is pulled down to almost nothing."),
            ("ask", [{"play": True}, {"point": "out"}], "Your turn. The input gets much smaller, only two tenths of a volt. What does the output do?",
             _ask(["It stays at 5 volts", "It swings a little", "It goes to zero"], 0, "Yes. The gate never reaches the threshold.", "It stays at five volts. The gate never reaches the threshold.")),
            ("tiny", [{"ghost": True}, {"set": {"amplitude": 0.2}}, {"point": "M1", "note": "asleep"}], "Nothing moves. The MOSFET sleeps through it."),
            ("life", [{"reset": True}], "A switch should ignore small noise. That is what a threshold is for."),
        ],
        "predict": {"set": {"rd": 100}, "ask": "RD is ten times smaller now. Draw the output.", "why": "The MOSFET has to carry ten times the current, so it can't pull the output all the way down."},
        "explain": {"q": "Why is the top of the output flat?",
                    "ideas": _ideas(("off", "the MOSFET is off below the threshold", "off|threshold|no current|shut|not conduct"),
                                    ("supply", "so the output rests at the supply", "supply|5 volts|five volts|vdd|rd|maximum")),
                    "model": "Below the threshold the MOSFET is off. No current flows through RD, so the output rests at the supply and can't go higher."},
        "alone": None,
    },
    "Long-tailed pair with degeneration": {
        "lesson": [
            ("build", [{"build": True}], "Two transistors, tied together at the emitters."),
            ("tail", [{"point": "RX"}], "One resistor at the bottom feeds both. About one milliamp, and they have to share it."),
            ("gentle", [{"point": "RE1"}], "These two resistors make the steering gentler, so the wave stays clean."),
            ("ask", [{"point": "RE2"}], "Your turn. I make both of them ten times smaller. More gain, or less?",
             _ask(["More", "Less", "The same"], 0, "More. There is less to hold the current back.")),
            ("hard", [{"ghost": True}, {"set": {"re1": 47, "re2": 47}}, {"point": "out"}], "The gain goes from eleven to more than fifty."),
            ("life", [{"reset": True}], "The first stage of most op-amps looks like this."),
        ],
        "predict": {"set": {"amplitude": 2}, "ask": "The input is twenty times bigger now. Draw the output.", "why": "Once one side has all the current, the output can't go further. The top and the bottom are flat."},
        "explain": {"q": "What do the two emitter resistors do to the gain, and why?",
                    "ideas": _ideas(("less", "they make the gain smaller", "smaller|less gain|lower|reduce|decrease"),
                                    ("back", "each one works against a change of its current", "against|feedback|holds|back|voltage across|limit|steady|linear")),
                    "model": "They make the gain smaller. When the current on one side grows, the voltage across its resistor grows too and works against the change."},
        "alone": None,
    },
    "Closed-loop gain and bandwidth": {
        "lesson": [
            ("build", [{"build": True}], "An op-amp, and two resistors that tell it how it is doing."),
            ("part", [{"point": "RG"}], "Only about one percent of the output comes back to the input."),
            ("match", [{"point": "U1"}], "To make its two inputs match, the op-amp has to make the output a hundred times bigger."),
            ("ask", [{"point": "RG"}], "Your turn. R G gets ten times bigger, so more comes back. What happens to the gain?",
             _ask(["It drops", "It grows", "It stays"], 0, "Right. The op-amp has less to do.", "It drops. The op-amp has less to do.")),
            ("less", [{"ghost": True}, {"set": {"rg": 1000}}, {"point": "out"}], "A gain of eleven instead of one hundred."),
            ("fast", [{"reset": True}, {"set": {"frequency": 100000}}, {"point": "U1", "note": "too slow"}], "And there is a price for a high gain. At one hundred kilohertz less than half of it is left."),
            ("life", [{"reset": True}], "Gain or speed. An op-amp can trade one for the other."),
        ],
        "predict": {"set": {"rg": 200}, "ask": "RG is twice as big now. Draw the output.", "why": "Twice as much comes back, so the op-amp has to do half as much."},
        "explain": {"q": "Why is the gain about 100 here?",
                    "ideas": _ideas(("part", "only one hundredth of the output comes back", "one percent|1 percent|hundredth|small part|divider|comes back|fed back|feedback|rf|rg"),
                                    ("match", "the op-amp raises the output until its inputs match", "match|equal|same voltage|until|inputs")),
                    "model": "The divider sends only one hundredth of the output back. The op-amp raises the output until its two inputs match, so the output must be a hundred times the input."},
        "alone": {"set": {"rg": 500}, "ask": "RF is 10 kiloohms and RG is 500 ohms now. How many times bigger is the output than the input?", "fact": "gain_times", "unit": "times", "tol": 3,
                  "how": "The gain is 1 plus RF divided by RG. That is 1 plus 20, so 21."},
    },
    "Active low-pass synthesis": {
        "lesson": [
            ("build", [{"build": True}], "A filter first, and an amplifier right behind it."),
            ("filter", [{"point": "C1"}], "Fast signals don't get past this capacitor. They run to ground."),
            ("push", [{"point": "RF"}], "Then the op-amp makes what is left ten times bigger."),
            ("ask", [{"point": "out"}], "Your turn. The signal gets ten times faster. What happens to the output?",
             _ask(["It shrinks", "It grows", "Nothing changes"], 0, "Right. The filter takes it away before the op-amp sees it.", "It shrinks. The filter takes it away before the op-amp sees it.")),
            ("fast", [{"ghost": True}, {"set": {"frequency": 33000}}, {"point": "C1"}], "Only about a seventh is left."),
            ("life", [{"reset": True}], "The filter chooses, the op-amp pushes. And the load never bothers the filter."),
        ],
        "predict": {"set": {"frequency": 330}, "ask": "The signal is ten times slower now. Draw the output.", "why": "Slow enough for the capacitor. The full gain of ten comes through, and on time."},
        "explain": {"q": "What does the op-amp do that the filter alone could not?",
                    "ideas": _ideas(("gain", "it makes the signal bigger", "bigger|amplif|gain|larger|ten times"),
                                    ("load", "it drives the load, so the load doesn't disturb the filter", "load|drive|disturb|buffer|separate|impedance|isolat")),
                    "model": "It makes the signal ten times bigger, and it drives the load itself, so the load can't disturb the filter."},
        "alone": {"set": {"frequency": 330, "rf": 19000}, "ask": "The signal is slow, RF is 19 kiloohms now, and RG is 1 kiloohm. How many times bigger is the output than the input?", "fact": "gain_times", "unit": "times", "tol": 3,
                  "how": "The gain is 1 plus RF divided by RG. That is 1 plus 19, so 20."},
    },
    "Miller capacitance and bandwidth": {
        "lesson": [
            ("build", [{"build": True}], "A transistor, and a tiny capacitor between its output and its input."),
            ("ends", [{"point": "CM"}], "One end goes up a little while the other end goes down a lot. So it has to be charged many times over."),
            ("ask", [{"point": "CM"}], "Your turn. The signal gets a hundred times faster. What happens to the gain?",
             _ask(["It drops", "It grows", "It stays"], 0, "Right. The source can't charge that capacitor in time.", "It drops. The source can't charge that capacitor in time.")),
            ("fast", [{"ghost": True}, {"set": {"frequency": 100000}}, {"point": "CM", "note": "too slow to charge"}], "At one hundred kilohertz the gain falls from about twenty to about three."),
            ("gone", [{"ghost": True}, {"set": {"cm": 1e-12}}, {"point": "CM", "note": "almost gone"}], "I take the capacitor away, and all of the gain is back."),
            ("life", [{"reset": True}], "Every transistor has a tiny one of these inside. It decides how fast an amplifier can be."),
        ],
        "predict": {"set": {"frequency": 100000}, "ask": "The signal is a hundred times faster now. Draw the output.", "why": "The source can't charge the capacitor in time, so most of the swing is gone, and what is left comes late."},
        "explain": {"q": "Why does such a small capacitor act so big here?",
                    "ideas": _ideas(("ends", "its two ends move in opposite directions", "opposite|other end|both ends|one end|output moves|other side|up and down"),
                                    ("more", "so it takes much more charge, as if multiplied by the gain", "more charge|multipl|times|gain|bigger|looks like")),
                    "model": "Its two ends move in opposite directions, and the output end moves much further. So it needs as much charge as a capacitor that is bigger by the gain."},
        "alone": None,
    },
}  # fmt: skip

# The five circuits with a long lesson have their rounds and questions in guess.py and lessons.py.
ALONE = {
    "rc-lowpass": {"set": {"f": 1592}, "ask": "The frequency is 1.59 kilohertz now, exactly the cutoff of this filter. The input swings 2 volts peak to peak. How much is left at the output?", "fact": "output_vpp", "unit": "Vpp", "tol": 5,
                   "how": "At the cutoff 70.7 percent is left. 2 volts times 0.707 is 1.41 volts."},
    "diode-halfwave": {"set": {"a": 8}, "ask": "The input peak is 8 volts now. How high does the output climb?", "fact": "output_peak", "unit": "V", "tol": 4,
                       "how": "One diode drop comes off. 8 minus about 0.6 is 7.4 volts."},
    "bridge-reservoir": {"set": {"c": 4.4e-5}, "ask": "With 22 microfarads the ripple was 1.86 volts. Now the capacitor is twice as big. About how much ripple is left?", "fact": "output_vpp", "unit": "Vpp", "tol": 15,
                         "how": "Twice the tank sags about half as much. That is a little more than 0.9 volts."},
    "bjt-bias": {"set": {"rc": 3300}, "ask": "RC is 3.3 kiloohms now, and the collector current stays at 1.08 milliamps. Where does the collector rest?", "fact": "collector_v", "unit": "V", "tol": 4,
                 "how": "1.08 milliamps times 3.3 kiloohms is 3.56 volts. 10 minus 3.56 is 6.44 volts."},
    "opamp-integrator": {"set": {"f": 1000}, "ask": "At 500 hertz the output swings 18.4 volts. The square wave is twice as fast now. About how much does the output swing?", "fact": "output_vpp", "unit": "Vpp", "tol": 10,
                         "how": "Half the time to climb, so about half the swing. That is a little more than 9 volts."},
}  # fmt: skip


# The exact circuit each session was written for. With other part values the words would be wrong.
NETS = {
    "Resistive divider": "bbf24f91",
    "Diode limiter": "7744a899",
    "Loaded common-emitter stage": "148e8d44",
    "NMOS inverter transfer": "5ea31d9a",
    "Bypassed amplifier design": "a0f3fab8",
    "Differential pair with current mirror": "896ddc7e",
    "MOSFET switching and clipping": "6f1975da",
    "Long-tailed pair with degeneration": "71af9199",
    "Closed-loop gain and bandwidth": "43107f47",
    "Active low-pass synthesis": "40149888",
    "Miller capacitance and bandwidth": "c39c2007",
    "Square wave with an offset": "e200d96f",
    "Diode across the output": "35db5ff4",
    "Two diodes, back to back": "c7fa5b87",
    "Bridge rectifier": "770c026b",
    "Twice the capacitor": "ba04001d",
    "Zener regulator": "3e4193b0",
    "Emitter-stabilized bias": "b9d98602",
    "Transistor as a switch": "08b8133b",
    "Switching a square wave": "46f4cd7e",
    "Emitter capacitor added": "19308caa",
    "Emitter follower": "4fad5e8a",
    "Drain current through RS": "fa9ae4f3",
    "MOSFET amplifier": "e8698f7b",
    "Common-collector amplifier": "d2064297",
    "Current mirror": "2fbe3851",
    "Comparator": "a807e4a4",
    "Differentiator": "f2122f72",
}  # fmt: skip


def fingerprint(lab):
    """Changes as soon as one part value or the signal is not what the written session is about."""
    from ..showcase import _canonical_netlist

    drive = [lab.config.get(k) for k in ("source", "output", "amplitude", "frequency", "waveform")]
    return sha1(repr((_canonical_netlist(lab.netlist), drive)).encode()).hexdigest()[:8]


def as_written(lab):
    return lab.title in STUDIES and NETS.get(lab.title) == fingerprint(lab)


def lesson(title):
    """The steps in the format of lessons.py. Recorded lines are found by their words, not by name."""
    return [{"id": step[0], "do": step[1], "say": step[2], "ask": step[3] if len(step) > 3 else None} for step in STUDIES[title]["lesson"]]


def slug(title):
    return title.lower().replace(",", "").replace(" ", "-")[:28].strip("-")


def spoken_lines():
    """Every sentence in here that is read aloud, by the name of its recording."""
    lines = {}
    for title, s in STUDIES.items():
        name = slug(title)
        for step in s["lesson"]:
            lines[f"{name}-{step[0]}"] = step[2]
            if len(step) > 3:
                lines[f"{name}-{step[0]}-yes"], lines[f"{name}-{step[0]}-no"] = step[3]["yes"], step[3]["no"]
        lines |= {f"{name}-predict": s["predict"]["ask"], f"{name}-why": s["predict"]["why"], f"{name}-explain": s["explain"]["q"], f"{name}-model": s["explain"]["model"]}
        if s["alone"]:
            lines[f"{name}-alone"] = s["alone"]["ask"]
    lines |= {f"{key}-alone": a["ask"] for key, a in ALONE.items()}
    return lines

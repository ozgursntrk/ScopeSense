"""The whole lab course: every circuit of the EE315 manuals, one lab per experiment.

The values are the ones in the manuals, the words are ours. The five circuits the tutor can draw
and explain come from the reviewed library (`catalog.LIBRARY`), so both share one source.
Every expected number is simulated when the labs are created. Nothing here is typed in by hand.
"""

from .catalog import LIBRARY
from .spice import UNITS

COURSE = "İYTE EE315"
OPAMP_SUPPLY = "VPOS vpos 0 12\nVNEG vneg 0 -12\n"


def q(text, answer, unit, hint1, hint2, solution):
    return dict(text=text, answer=answer, unit=unit, hint1=hint1, hint2=hint2, solution=solution)


def reading(metric, label, setting=0, tolerance=5, absolute=0, frequency=None):
    row = dict(metric=metric, label=label, unit=UNITS[metric], tolerance=tolerance, absolute=absolute)
    if setting:
        row["setting"] = setting
    if frequency:
        row["frequency"] = frequency
    return row


def circuit(title, hook, aim, net, peak, hertz, readings, questions, *, page, figure="", wave="sine",
            output="out", source="V1", tune=(), settings=(), think=()):  # fmt: skip
    return dict(
        title=title, summary=aim, netlist=net.strip(), page=page, figure=figure,
        readings=readings, questions=questions,
        config=dict(
            source=source, output=output, amplitude=peak, frequency=hertz, waveform=wave, hook=hook,
            tune=[list(t) for t in tune], variants=[{"label": n, "values": v} for n, v in settings],
            discussion=list(think),
        ),
    )  # fmt: skip


def reviewed(key, title, figure="", page=None):
    """A circuit from the reviewed library, under the name the manual gives it."""
    return dict(library=key, title=title, figure=figure, page=page or LIBRARY[key]["page"])


LOADS = [("RL = 330 Ω", {"RL": "330"}), ("RL = 560 Ω", {"RL": "560"})]
BRIDGE = "V1 a b 0\nD1 a {top} DRECT\nD2 b {top} DRECT\nD3 0 a DRECT\nD4 0 b DRECT\n"

LABS = [
    dict(
        id="ee315-1",
        title="AC signals and half-wave rectifiers",
        number="Experiment 1",
        summary="What peak, RMS and average really mean, and what one diode does to a wave.",
        circuits=[
            circuit(
                "Square wave with an offset",
                "Which number does your meter show?",
                "Compare peak-to-peak, average and total RMS of one signal.",
                "V1 in 0 1\nRS in out 50\nRL out 0 1meg",
                1, 1000,
                [reading("vpp", "Peak-to-peak"), reading("offset", "Average (DC)", absolute=0.02),
                 reading("rms", "Total RMS"), reading("frequency", "Frequency", tolerance=2)],
                [
                    q("A sine wave has a peak of 1 V. What is its RMS value?", 0.7071, "V",
                      "RMS is the steady voltage that would heat a resistor just as much.",
                      "For a sine, divide the peak by the square root of 2.", "1 / √2 = 0.707 V."),
                    q("A signal is 1 V DC plus a square wave of ±1 V. What is its total RMS value?", 1.4142, "V",
                      "Add the squares, not the voltages.", "Use √(DC² + AC²).", "√(1² + 1²) = 1.414 V."),
                ],
                page=6, figure="Part 1", wave="square", tune=[("RS", 10, 1000)],
                think=["Your multimeter has an AC and a DC setting. Which of them sees the offset?"],
            ),
            circuit(
                "Diode across the output",
                "What does a diode do to the top of a wave?",
                "Clip a triangle wave with one diode, and read the voltage it stops at.",
                "V1 in 0 0\nR1 in out 1k\nD1 out 0 DRECT",
                5, 1000,
                [reading("vpp", "Output, peak-to-peak"), reading("offset", "Output average", absolute=0.05),
                 reading("rms", "Output RMS")],
                [q("The input is at +5 V and the diode holds the output at 0.7 V. What current flows, in amps?", 0.0043, "A",
                   "The rest of the voltage is across R1.", "Divide 5 − 0.7 by 1 kΩ.", "4.3 V / 1 kΩ = 4.3 mA.")],
                page=7, figure="Step 2", wave="triangle", tune=[("R1", 100, 10000), ("@amplitude", 0.5, 10)],
                think=["The scope only measures voltage. How can you see the current with two probes?"],
            ),
            reviewed("ee1", "Half-wave rectifier", "Steps 3 to 5"),
            circuit(
                "Two diodes, back to back",
                "How little voltage opens a diode?",
                "Trace the diode curve with nothing but two AC voltage readings.",
                "V1 in 0 0\nR1 in out 1k\nD1 0 out DRECT\nD2 out 0 DRECT",
                0.5, 100,
                [reading("rms", "Output RMS", absolute=0.005), reading("vpp", "Output, peak-to-peak", absolute=0.01)],
                [q("The output reads 0.45 V RMS on this square wave. What is the voltage across one diode when it conducts?", 0.45, "V",
                   "What is the peak of a square wave, compared with its RMS value?", "They are equal.",
                   "A square wave sits at its peak all the time, so the peak is 0.45 V.")],
                page=8, figure="Step 4", wave="square", tune=[("@amplitude", 0.2, 8), ("R1", 100, 10000)],
                think=["Raise the input until the output reaches 0.7 V. How much current does that take?"],
            ),
        ],
    ),
    dict(
        id="ee315-2",
        title="Rectifiers and regulators",
        number="Experiment 2",
        summary="Build a small power supply in four steps, from a bare bridge to a regulated output.",
        circuits=[
            circuit(
                "Bridge rectifier",
                "Where did the negative half go?",
                "Rectify both halves of the wave, and see how the load changes the output.",
                BRIDGE.format(top="out") + "RL out 0 1.2k",
                9, 50,
                [reading("vpp", "Output peak, RL = 1.2 kΩ"), reading("offset", "Output average, RL = 1.2 kΩ"),
                 reading("vpp", "Output peak, RL = 330 Ω", 1), reading("offset", "Output average, RL = 330 Ω", 1),
                 reading("vpp", "Output peak, RL = 560 Ω", 2), reading("offset", "Output average, RL = 560 Ω", 2)],
                [q("The source runs at 50 Hz. What is the frequency of the rectified output?", 100, "Hz",
                   "Count the bumps in one input period.", "Both halves make a bump.", "Two bumps per period: 100 Hz."),
                 q("With two 0.7 V drops, how high does the output climb for a 9 V peak?", 7.6, "V",
                   "How many diodes does the current pass?", "Subtract two drops from the peak.", "9 − 1.4 = 7.6 V.")],
                page=7, figure="Step 1 and 2", tune=[("RL", 100, 10000), ("@amplitude", 2, 15)], settings=LOADS,
                think=["Why must you not clip the scope ground to RL while the generator is grounded?"],
            ),
            reviewed("ee2", "Bridge with a 22 µF capacitor", "Step 3"),
            circuit(
                "Twice the capacitor",
                "What does a second capacitor buy you?",
                "Put a second 22 µF next to the first, with the heaviest load.",
                BRIDGE.format(top="out") + "RL out 0 330\nC1 out 0 22u\nC2 out 0 22u",
                9, 50,
                [reading("vpp", "Ripple, both capacitors"), reading("offset", "Output average, both capacitors"),
                 reading("vpp", "Ripple, C2 removed", 1), reading("offset", "Output average, C2 removed", 1)],
                [q("Two 22 µF capacitors sit side by side. What is the total, in farads?", 44e-6, "F",
                   "Side by side means parallel.", "Parallel capacitors add up.", "22 µF + 22 µF = 44 µF.")],
                page=8, figure="Step 4", tune=[("C2", 1e-6, 220e-6), ("RL", 100, 10000)],
                settings=[("C2 removed", {"C2": "1p"})],
                think=["Load regulation compares the output with a light and a heavy load. Did C2 improve it?"],
            ),
            circuit(
                "Zener regulator",
                "Can a diode hold a voltage still?",
                "Let a 4.7 V zener hold the output, and find the load where it gives up.",
                BRIDGE.format(top="c") + "C1 c 0 22u\nR1 c out 220\nD5 0 out DZ4V7\nRL out 0 1.2k",
                9, 50,
                [reading("offset", "Output average, RL = 1.2 kΩ"), reading("vpp", "Ripple, RL = 1.2 kΩ", absolute=0.03),
                 reading("offset", "Output average, RL = 330 Ω", 1), reading("vpp", "Ripple, RL = 330 Ω", 1),
                 reading("offset", "Output average, RL = 560 Ω", 2), reading("vpp", "Ripple, RL = 560 Ω", 2)],
                [q("8 V sits before R1 and the zener holds 4.7 V behind it. What current flows through R1, in amps?", 0.015, "A",
                   "Find the voltage across R1 first.", "Divide 3.3 V by 220 Ω.", "3.3 / 220 = 15 mA.")],
                page=9, figure="Step 5", tune=[("RL", 100, 10000), ("R1", 50, 1000), ("C1", 2.2e-6, 220e-6)], settings=LOADS,
                think=["How can you see on the scope whether the zener conducts?",
                       "Compare this output with the capacitor alone. What did the zener cost you?"],
            ),
        ],
    ),
    dict(
        id="ee315-3",
        title="BJT transistor and DC biasing",
        number="Experiment 3",
        summary="Set a transistor's resting point two ways, then use it as a switch.",
        circuits=[
            circuit(
                "Emitter-stabilized bias",
                "Which resistor puts the transistor in the middle?",
                "Turn RADJ until collector and emitter are 5 V apart.",
                "V1 vcc 0 10\nRADJ vcc x 68k\nRB x b 150k\nRC vcc out 270\nRE e 0 270\nQ1 out b e Q300",
                0, 1000,
                [reading("dc", "Collector voltage (to ground)")],
                [q("VCE should be 5 V. RC and RE are both 270 Ω and carry about the same current. What current is that, in amps?", 0.009259, "A",
                   "What voltage is left for the two resistors?", "Divide 5 V by 540 Ω.", "5 / 540 = 9.26 mA."),
                 q("With β = 300, what base current goes with 9.26 mA, in amps?", 3.087e-5, "A",
                   "The base current is much smaller.", "Divide the collector current by β.", "9.26 mA / 300 = 31 µA.")],
                page=1, figure="Figure 1", tune=[("RADJ", 1000, 100000), ("RC", 100, 1000)],
                think=["Measure VBE and the voltage across RB. Work out IB, IC and β from them.",
                       "Which part value moves the resting point the most?"],
            ),
            reviewed("ee3dc", "Voltage-divider bias", "Figure 2"),
            circuit(
                "Transistor as a switch",
                "How far must you push before it opens?",
                "Sweep the drive from 0 to 5 V and watch the output fall.",
                "V1 drv 0 2.5\nVCC vcc 0 10\nRB drv b 100k\nRC vcc out 1k\nQ1 out b 0 Q300",
                2.5, 100,
                [reading("vpp", "Output swing"), reading("offset", "Output average")],
                [q("How much base current does saturation need, in amps? Take IC = 10 mA and β = 300.", 3.333e-5, "A",
                   "Saturation starts when β times the base current reaches the collector current.", "Divide 10 mA by 300.", "33 µA."),
                 q("At which drive voltage does that happen? Take VBE = 0.7 V.", 4.033, "V",
                   "The base current flows through RB.", "Add 0.7 V to 33 µA × 100 kΩ.", "0.7 + 3.33 = 4.03 V.")],
                page=1, figure="Figure 3", wave="triangle", tune=[("RB", 10000, 470000), ("RC", 220, 4700), ("@amplitude", 0.5, 2.5)],
                think=["Below which drive voltage is the output above 9 V? Above which one is it below 1 V?"],
            ),
            circuit(
                "Switching a square wave",
                "Does the output keep up with the input?",
                "Drive the switch with a square wave and check both levels.",
                "V1 drv 0 5\nVCC vcc 0 10\nRB drv b 100k\nRC vcc out 4.7k\nQ1 out b 0 Q300",
                5, 1000,
                [reading("vpp", "Output swing"), reading("offset", "Output average"), reading("frequency", "Frequency", tolerance=2)],
                [q("The transistor should carry 2 mA when it is fully open. What RC does a 10 V supply need?", 5000, "Ω",
                   "Fully open means almost no voltage across the transistor.", "Divide 10 V by 2 mA.", "5 kΩ. The nearest standard part is 4.7 kΩ.")],
                page=1, figure="Figure 4", wave="square", tune=[("RB", 10000, 1e6), ("RC", 1000, 10000), ("@frequency", 100, 100000)],
                think=["Raise the frequency until the output shrinks by 20 percent. What limits it?"],
            ),
        ],
    ),
    dict(
        id="ee315-4",
        title="BJT small signal analysis",
        number="Experiment 4",
        summary="One amplifier for voltage, one for current.",
        circuits=[
            reviewed("ee4", "Common-emitter amplifier", "Figure 1"),
            circuit(
                "Emitter capacitor added",
                "Why does one capacitor raise the gain so much?",
                "Put 4.7 µF across RE and measure the gain again.",
                "V1 in 0 0\nVCC vcc 0 15\nRS in x 100\nCI x b 4.7u\nR1 vcc b 110k\nR2 b 0 27k\nRC vcc c 3.6k\nQ1 c b e Q200\nRE e 0 1.2k\nCE e 0 4.7u\nCO c out 4.7u\nRL out 0 12k",
                0.005, 1000,
                [reading("gain", "Voltage gain"), reading("vpp", "Output swing"), reading("phase", "Phase shift", absolute=2)],
                [q("The bias current is 1.8 mA. What is the small resistance inside the emitter, 26 mV / IE?", 14.44, "Ω",
                   "This is re, not RE.", "Divide 26 mV by 1.8 mA.", "0.026 / 0.0018 = 14.4 Ω.")],
                page=2, figure="Step 1f", tune=[("CE", 1e-7, 1e-4), ("RL", 1000, 100000), ("@amplitude", 0.001, 0.05)],
                think=["Draw the small signal model with the capacitor in place. What happened to RE?"],
            ),
            circuit(
                "Emitter follower",
                "What use is an amplifier with a gain of one?",
                "Drive a 100 Ω load without losing the signal.",
                "V1 in 0 0\nVCC vcc 0 15\nRS in x 100\nCI x b 4.7u\nR1 vcc b 220k\nQ1 vcc b e Q200\nRE e 0 1.2k\nCO e out 4.7u\nRL out 0 100",
                0.5, 1000,
                [reading("gain", "Voltage gain", absolute=0.2), reading("vpp", "Output swing"), reading("rms", "Output RMS")],
                [q("The output swings 0.9 V peak-to-peak across 100 Ω. What current swing is that, in amps?", 0.009, "A",
                   "Ohm's law works for swings too.", "Divide 0.9 V by 100 Ω.", "9 mA peak-to-peak.")],
                page=1, figure="Figure 2", tune=[("RL", 47, 10000), ("@amplitude", 0.05, 1.5), ("CO", 1e-6, 1e-4)],
                think=["Turn the input up to 2 V peak-to-peak. Why does the bottom of the output go flat?",
                       "Which part would you change to repair the wave?"],
            ),
        ],
    ),
    dict(
        id="ee315-5",
        title="MOSFET characteristics and amplifier",
        number="Experiment 5",
        summary="A transistor that is steered by voltage alone.",
        circuits=[
            reviewed("ee5", "NMOS inverter", "Figure 1"),
            circuit(
                "Drain current through RS",
                "At which voltage does it wake up?",
                "Read the drain current as a voltage across RS.",
                "V1 in 0 5\nVDD vdd 0 15\nM1 vdd in out out MEE\nRS out 0 2k",
                5, 1000,
                [reading("vpp", "Voltage across RS, peak-to-peak"), reading("offset", "Voltage across RS, average")],
                [q("RS shows 6 V. What is the drain current, in amps?", 0.003, "A",
                   "The same current flows through RS.", "Divide 6 V by 2 kΩ.", "3 mA."),
                 q("With Kn = 1 mA/V² and a threshold of 2 V, what VGS gives 1 mA?", 3, "V",
                   "The current is Kn times the overdrive squared.", "The overdrive must be 1 V.", "2 + 1 = 3 V.")],
                page=2, figure="Figure 3", tune=[("RS", 200, 10000), ("@amplitude", 0.5, 5)],
                think=["Put the scope in X-Y mode. Why is the curve upside down on the screen?"],
            ),
            circuit(
                "MOSFET amplifier",
                "How much gain do you get without a base current?",
                "Bias the MOSFET at about 1 mA and measure its gain.",
                "V1 in 0 0\nVDD vdd 0 10\nVSS vss 0 -10\nCI in g 4.7u\nR1 vdd g 150k\nR2 g vss 51k\nRD vdd d 7.5k\nM1 d g s s MEE\nRS s vss 2k\nCO d out 4.7u\nRL out 0 1meg",
                0.1, 10000,
                [reading("gain", "Voltage gain", absolute=0.3), reading("vpp", "Output swing"), reading("phase", "Phase shift", absolute=3)],
                [q("What is gm at 1 mA, for Kn = 1 mA/V²? Use gm = 2√(Kn·ID).", 0.002, "S",
                   "Put both values in amps.", "2 × √(0.001 × 0.001).", "2 mA/V, or 0.002 S.")],
                page=2, figure="Figure 4", tune=[("RD", 1000, 12000), ("RS", 1000, 10000), ("@amplitude", 0.01, 2)],
                think=["Put 100 kΩ between the source and CI. What does the smaller gain tell you about the input resistance?"],
            ),
        ],
    ),
    dict(
        id="ee315-6",
        title="BJT amplifier frequency response",
        number="Experiment 6",
        summary="Good for audio, or not? The capacitors decide.",
        circuits=[
            reviewed("ee6", "Common-emitter amplifier, bypassed", "Figure 1"),
            circuit(
                "Common-collector amplifier",
                "How low can it go?",
                "Measure the gain in the middle, then look for the low end of the band.",
                "V1 in 0 0\nVCC vcc 0 10\nCI in b 10u\nR1 vcc b 6.8k\nR2 b 0 10k\nQ1 vcc b e Q200\nRE e 0 1k\nCO e out 47u\nRL out 0 3.9k",
                0.1, 10000,
                [reading("gain", "Gain at 10 kHz", absolute=0.1), reading("gain", "Gain at 50 Hz", absolute=0.1, frequency=50),
                 reading("vpp", "Output swing at 10 kHz")],
                [q("IC should be 5 mA and VCE 5 V, from a 10 V supply. What RE is that?", 1000, "Ω",
                   "The rest of the supply sits across RE.", "Divide 5 V by 5 mA.", "1 kΩ.")],
                page=1, figure="Figure 2", tune=[("CI", 1e-8, 1e-4), ("RL", 8, 10000), ("@frequency", 20, 100000)],
                think=["Set RL to 8 Ω, like a loudspeaker. What happens to the gain and to the low end?"],
            ),
        ],
    ),
    dict(
        id="ee315-7",
        title="BJT differential amplifier",
        number="Experiment 7",
        summary="Amplify the difference. Ignore what both sides share.",
        circuits=[
            circuit(
                "Current mirror",
                "Can one transistor copy another?",
                "Set a current on the left and read its copy on the right.",
                "V1 tst 0 0\nVEE vee 0 -12\nRREF 0 ref 2.4k\nQ3 ref ref e3 Q200\nQ4 out ref e4 Q200\nRE1 e3 vee 100\nRE2 e4 vee 100\nRL tst out 1.5k",
                2, 3000,
                [reading("dc", "DC voltage at the output"), reading("dc", "DC voltage, RL = 750 Ω", 1), reading("dc", "DC voltage, RL = 2.2 kΩ", 2)],
                [q("What current does the left side set? Take VBE = 0.7 V, and give amps.", 0.00452, "A",
                   "Start at ground and walk down to −12 V.", "Divide 11.3 V by 2.4 kΩ + 100 Ω.", "11.3 / 2500 = 4.52 mA.")],
                page=1, figure="Figure 1", tune=[("RL", 470, 3300), ("RREF", 1000, 10000)],
                settings=[("RL = 750 Ω", {"RL": "750"}), ("RL = 2.2 kΩ", {"RL": "2.2k"})],
                think=["At RL = 3.3 kΩ the copy fails. What ran out?"],
            ),
            reviewed("ee7", "Differential pair on the mirror", "Figure 2"),
        ],
    ),
    dict(
        id="ee315-8",
        title="Operational amplifier applications",
        number="Experiment 8",
        summary="One chip that compares, adds up, and measures slopes.",
        circuits=[
            circuit(
                "Comparator",
                "Yes or no?",
                "Turn a triangle into a clear decision at 1.1 V.",
                "V1 in 0 0\n" + OPAMP_SUPPLY + "RI1 in plus 1k\nRI2 vpos thr 10k\nRI3 thr 0 1k\nEU1 out 0 plus thr 200k",
                2, 1000,
                [reading("vpp", "Output swing"), reading("offset", "Output average", tolerance=8)],
                [q("12 V, 10 kΩ and 1 kΩ set the threshold. What voltage is it?", 1.0909, "V",
                   "This is a voltage divider.", "12 V × 1 / 11.", "1.09 V.")],
                page=5, figure="Step 1", wave="triangle", tune=[("RI3", 100, 10000), ("@amplitude", 0.5, 5)],
                think=["At which input voltage does the output flip? Compare it with the threshold."],
            ),
            reviewed("ee8", "Integrator", "Step 2"),
            circuit(
                "Differentiator",
                "Can a circuit feel how steep a wave is?",
                "Feed it a triangle. The output shows the slope.",
                "V1 in 0 0\n" + OPAMP_SUPPLY + "RI in x 1k\nCI x inv 10n\nRF out inv 10k\nEU1 out 0 0 inv 100k",
                5, 500,
                [reading("vpp", "Output swing"), reading("rms", "Output RMS"), reading("frequency", "Frequency", tolerance=2)],
                [q("A 10 V peak-to-peak triangle at 500 Hz climbs 10 V in 1 ms. What is its slope in volts per second?", 10000, "V/s",
                   "Slope is volts divided by seconds.", "10 V / 0.001 s.", "10,000 V/s."),
                 q("The output is RF·CI times that slope. How high is it?", 1, "V",
                   "RF·CI is a time.", "10 kΩ × 10 nF = 0.1 ms.", "0.1 ms × 10,000 V/s = 1 V.")],
                page=6, figure="Step 3", wave="triangle", tune=[("CI", 1e-9, 1e-7), ("RF", 1000, 47000), ("@frequency", 100, 5000)],
                think=["What does RI do when the input suddenly jumps?"],
            ),
        ],
    ),
]  # fmt: skip

# A ready exam, so Practice and Exam can both be tried. Its circuits are not in the practice labs.
MOCK_EXAM = dict(
    id="mock-exam-2",
    replaces="mock-exam",
    title="Mock exam: from filters to amplifiers",
    number="Mock exam",
    summary="Four circuits. No expected values, three attempts per reading, one hint.",
    mode="exam",
    circuits=[
        circuit(
            "High-pass filter",
            "Which signals get through?",
            "Measure what a series capacitor lets through at 1 kHz.",
            "V1 in 0 0\nC1 in out 47n\nR1 out 0 3.3k",
            2, 1000,
            [reading("vpp", "Output swing"), reading("rms", "Output RMS"), reading("phase", "Phase shift", absolute=2)],
            [q("What is the cutoff frequency of this filter?", 1026.1, "Hz", "Compare the capacitor with the resistor.",
               "Use 1 / (2πRC).", "1 / (2π × 3.3 kΩ × 47 nF) = 1026 Hz.")],
            page=1, figure="Question 1",
        ),
        circuit(
            "Rectifier with a small capacitor",
            "How steady is it?",
            "Measure the ripple and the average of a half-wave supply.",
            "V1 in 0 0\nD1 in out DRECT\nR1 out 0 2.2k\nC1 out 0 1u",
            6, 1000,
            [reading("vpp", "Ripple"), reading("offset", "Output average")],
            [q("How long is one period of a 1 kHz wave, in seconds?", 0.001, "s", "Period and frequency are opposites.",
               "1 / 1000.", "1 ms.")],
            page=1, figure="Question 2",
        ),
        circuit(
            "Regulated supply",
            "Does the output hold still under load?",
            "Measure the regulated output with a light and with a heavy load.",
            BRIDGE.format(top="c") + "C1 c 0 47u\nR1 c out 150\nD5 0 out DZ4V7\nRL out 0 1k",
            9, 50,
            [reading("offset", "Output average, RL = 1 kΩ"), reading("vpp", "Ripple, RL = 1 kΩ", absolute=0.03),
             reading("offset", "Output average, RL = 180 Ω", 1), reading("vpp", "Ripple, RL = 180 Ω", 1)],
            [q("7.7 V sits before R1 and the zener holds 4.7 V behind it. What current flows through R1, in amps?", 0.02, "A",
               "Find the voltage across R1 first.", "Divide 3 V by 150 Ω.", "3 / 150 = 20 mA.")],
            page=2, figure="Question 3", settings=[("RL = 180 Ω", {"RL": "180"})],
        ),
        circuit(
            "One-transistor amplifier",
            "How much bigger does it get?",
            "Measure what this stage makes of a 100 mV sine.",
            "V1 in 0 0\nVCC vcc 0 15\nRS in x 100\nCI x b 4.7u\nR1 vcc b 110k\nR2 b 0 27k\nRC vcc c 2.7k\nQ1 c b e Q200\nRE e 0 820\nCO c out 4.7u\nRL out 0 10k",
            0.1, 1000,
            [reading("gain", "Voltage gain", absolute=0.2), reading("vpp", "Output swing"), reading("phase", "Phase shift", absolute=2)],
            [q("RC and RL work side by side for the signal. What is their total, in ohms?", 2126, "Ω",
               "Side by side means parallel.", "RC × RL / (RC + RL).", "2.7 kΩ × 10 kΩ / 12.7 kΩ = 2126 Ω.")],
            page=2, figure="Question 4",
        ),
    ],
)  # fmt: skip


def content(item, lab):
    """What one circuit stores: the reviewed library entry as it is, or the one written above."""
    if "library" in item:
        entry = LIBRARY[item["library"]]
        return {
            **{k: entry[k] for k in ("title", "summary", "netlist", "source", "pages", "questions", "readings")},
            "config": {**entry["config"], "course": entry["course"]},
        }
    c = item["config"]
    source = (
        f"{COURSE if lab['id'].startswith('ee315') else 'ScopeSense'} · {lab['number']} · p. {item['page']} · {item['figure']}. "
        f"{item['summary']} Drive {c['source']} with {c['amplitude']:g} V peak at {c['frequency']:g} Hz ({c['waveform']}). "
        "Probe out relative to node 0. Simulated with teaching models, not a measurement of a real part."
    )
    return {
        **{k: item[k] for k in ("title", "summary", "netlist", "questions", "readings", "config")},
        "source": source,
        "pages": [source],
    }


def place(teacher, lab):
    """Create one lab once, simulated, approved and open to students. True if it is new."""
    from .experiment_cases import run_variants
    from .models import LabAssignment
    from .policy import normalize_policy
    from .spice import SpiceRunner

    key = f"manual:{lab['id']}"
    if any(a.config.get("import_key") == key for a in LabAssignment.objects.filter(author=teacher)):
        return False
    old = next((a for a in LabAssignment.objects.filter(author=teacher) if lab.get("replaces") and a.config.get("import_key") == f"manual:{lab['replaces']}"), None)
    policy = normalize_policy(lab.get("mode", "practice"))
    ready = []
    for item in lab["circuits"]:
        data = content(item, lab)
        simulation = SpiceRunner().run(data["netlist"], data["config"])
        if data["config"].get("variants"):
            simulation["variants"] = run_variants(data["netlist"], data["config"], data["config"]["variants"])
        ready.append((item, data, simulation))
    extra = {"course": COURSE if lab["id"].startswith("ee315") else "", **({"revision_of": old.pk} if old else {})}
    store(teacher, lab, key, policy, ready, extra)
    if old:  # an earlier edition closes, its record stays with the instructor
        old.archived, old.published = True, False
        old.save(update_fields=["archived", "published", "updated"])
    return True


def store(teacher, lab, key, policy, ready, extra=None):
    """One published lab from circuits that are already simulated. Built exams come through here too."""
    from .models import Experiment, LabAssignment, LabSection

    assignment = LabAssignment.objects.create(
        author=teacher, title=lab["title"], summary=lab["summary"], mode=policy["mode"], policy=policy, published=True,
        config={"import_key": key, "number": lab["number"], **(extra or {"course": ""})},
    )  # fmt: skip
    for order, (item, data, simulation) in enumerate(ready):
        lab_circuit = Experiment.objects.create(
            author=teacher, published=True, grouped=True, mode=policy["mode"], policy=policy, simulation=simulation, **data
        )
        LabSection.objects.create(
            assignment=assignment, experiment=lab_circuit, order=order, title=item["title"], figure=item["figure"],
            source_page=item["page"], approved=True,
        )  # fmt: skip
    return assignment

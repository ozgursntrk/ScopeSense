"""Reviewed teaching circuits. Fingerprints identify editions, never inference scores."""

from copy import deepcopy
from hashlib import sha256

from .spice import UNITS

EDITIONS = {
    "ee1": "3d039a443cbc4991c19e1a1ac2b2c7b60adf6a4f88ac88da7990a375029a4d61",
    "ee2": "92ee2314905536c9203b26561465c6d3d213d1fc55d45337c3aa61a18f285a50",
    # EE315 Experiment 3 maps to the additive DC adaptation, not the legacy ripple record.
    "ee3dc": "7a17f174d0e280ab0d991a412e94259117855d6229d3f48111cfe1565b96e9be",
    "ee4": "4ded2351334e73d56ee3758995ea0da73a5dfa5ceb079609ee5cbbcee71aaa00",
    "ee5": "8ef1015ce3c6993a6e9dcdbff072408dc4ea7e0e2ccf285e7c93098ca4fa3139",
    "ee6": "63a7cbb97bbde56999309c132659907c1910e90b38a5d174ea714f319ad6e03d",
    "ee7": "c07b8165d4a294e6a5879f6310491ef2b38d764cc6ddfb5043862144c015f8d8",
    "ee8": "7f6fa105cf310ad0d81135e8b260b76ea26d46579f978b1c28d586b00b9469aa",
    "cu": "d9d5ac2ac62a70bcd969249f05b27ecf14851a58399249e0019c4eb687c5e767",
    "ku": "7a524cdca1f081f758b0c92456ab7efb40596f8a05781096155971e001d93e60",
    "mit2": "b946d16822782b620492090d987c4698ecb4130055e270f81a8eaa98b54c41d6",
    "mit5": "ca7723cd6070b37026f33122486f65e50302a859404ca1710e27bdf6fdb221f2",
}
RC_HANDOUT = "8d13e6b68925cfe7b74f43a386e085c164130f66e011bff1dc4c5893d3edd381"
# The same file after Git on Windows rewrote its line endings. See .gitattributes.
RC_HANDOUT_CRLF = "45f843342273d4fa3e929618e3165ce6721bd246a7e9e6c8ad8ff11641081d32"
# RC is supported by the reviewed edition flow without joining the seeded LIBRARY count.
REVIEWED_EDITIONS = {"rc": RC_HANDOUT}
REPORT = "8bc7ecd60e1e3bb63540fc0b197b4c879e0841bc6097d3cb1b3d45d9c7350aaa"
LABELS = {
    "dc": "Quiescent voltage",
    "vpp": "Output swing",
    "offset": "Mean output",
    "rms": "Total RMS",
    "gain": "Small-signal gain",
    "phase": "Small-signal phase",
}
LIBRARY = {}
REVIEWED = {}


def lesson(
    key,
    course,
    page,
    title,
    aim,
    notes,
    net,
    amplitude,
    frequency,
    q,
    metrics="dc gain phase vpp",
    waveform="sine",
    *,
    source=None,
    labels=None,
    discussion=None,
    steps=None,
):
    text, answer, unit, hint1, hint2, solution = q
    cfg = {
        "source": "V1",
        "output": "out",
        "amplitude": amplitude,
        "frequency": frequency,
        "waveform": waveform,
    }
    if discussion:
        cfg["discussion"] = list(discussion)
    if source is None:
        source = f"{course} · p. {page} · Reviewed adaptation. {aim} {notes} Drive V1 with {amplitude:g} V peak at {frequency:g} Hz ({waveform}). Probe out relative to node 0."
    item = dict(
        title=title,
        summary=aim,
        config=cfg,
        netlist=net.strip(),
        source=source,
        pages=[source],
        questions=[
            dict(text=text, answer=answer, unit=unit, hint1=hint1, hint2=hint2, solution=solution)
        ],
        readings=[
            dict(
                metric=k,
                label=(labels or LABELS)[k],
                unit=UNITS[k],
                tolerance=5,
                absolute=0.015 if k in ("offset", "dc") else 0.5 if k == "phase" else 0,
            )
            for k in metrics.split()
        ],
        page=page,
        course=course,
        notes=notes,
    )
    if steps:
        item["steps"] = list(steps)
    LIBRARY[key] = item


def match_digest(digest):
    found = [
        deepcopy(LIBRARY[key])
        for key, h in EDITIONS.items()
        if h == digest and key in LIBRARY
    ]
    if not found:
        found = [
            deepcopy(REVIEWED[key])
            for key, h in REVIEWED_EDITIONS.items()
            if h == digest and key in REVIEWED
        ]
    return found


def match(raw):
    return match_digest(sha256(raw).hexdigest())


def opamp(plus, minus, pole):
    return f"""EGAIN raw 0 {plus} {minus} 100k
RP raw pole 1k
CP pole 0 {pole}
EBUF out 0 pole 0 1"""


OPA = "Single-pole voltage amplifier with ideal buffer. Rail clipping, input bias and slew rate are omitted."
BJT = "Q200 approximates an NPN with forward beta 200. Bias and bandwidth depend on the actual device."
lesson(
    "ee1",
    "İYTE EE315 · 01",
    7,
    "Diode transfer curve",
    "Drive a silicon diode with a triangle and inspect conduction over one period.",
    "R1 limits current. DRECT approximates the specified rectifier. Compare the V1 versus out plot with the turn-on region.",
    """V1 in 0 0
D1 in out DRECT
R1 out 0 1k""",
    5,
    1000,
    (
        "With a fixed 0.7 V forward drop, what is the peak resistor current?",
        0.0043,
        "A",
        "Consider the positive peak.",
        "Divide the remaining voltage by 1 kΩ.",
        "(5 − 0.7) / 1000 = 4.3 mA.",
    ),
    "vpp rms offset",
    "triangle",
)

lesson(
    "ee2",
    "İYTE EE315 · 02",
    8,
    "Bridge rectifier with reservoir",
    "Explore ripple and load regulation in a four-diode bridge. Try 330 Ω and 560 Ω loads.",
    "The isolated source floats across the bridge AC inputs. Node 0 is the bridge return in this simulation. DRECT is a teaching model. The drive is 50 Hz and charging peaks recur at 100 Hz.",
    """V1 a b 0
D1 a out DRECT
D2 b out DRECT
D3 0 a DRECT
D4 0 b DRECT
RL out 0 1.2k
C1 out 0 22u""",
    9,
    50,
    (
        "What is the ideal time between charging peaks at 50 Hz?",
        0.01,
        "s",
        "Both half cycles charge C1.",
        "Divide one input period by two.",
        "1 / (2 × 50) = 10 ms.",
    ),
    "vpp offset rms",
)

lesson(
    "ee3",
    "İYTE EE315 · 03",
    1,
    "BJT bias under supply ripple",
    "Compare loaded and unloaded divider bias. Watch how supply ripple reaches the collector.",
    "Figure 2 with an added 50 mV supply perturbation. Q300 approximates beta 300. VCE equals the voltage at out minus the voltage at e.",
    """V1 vcc 0 10
R1 vcc b 220k
R2 b 0 51k
RC vcc out 4.7k
RE e 0 1k
Q1 out b e Q300""",
    0.05,
    1000,
    (
        "What is the unloaded base divider voltage?",
        10 * 51 / 271,
        "V",
        "Open the base connection.",
        "Use the lower divider resistance in the numerator.",
        "10 × 51 / 271 = 1.882 V.",
    ),
)

lesson(
    "ee4",
    "İYTE EE315 · 04",
    1,
    "Loaded common-emitter stage",
    "Quantify the effect of a finite load and emitter degeneration on voltage gain.",
    "Figure 1. A 100 Ω generator drives two coupling capacitors through the stage. " + BJT,
    """V1 in 0 0
VCC vcc 0 15
RS in x 100
CI x b 4.7u
R1 vcc b 110k
R2 b 0 27k
RC vcc c 3.6k
Q1 c b e Q200
RE e 0 1.2k
CO c out 4.7u
RL out 0 12k""",
    0.10,
    1000,
    (
        "Ignoring transistor output resistance, what AC load does the collector see at midband?",
        3600 * 12000 / 15600,
        "Ω",
        "Treat CO as a short.",
        "Combine RC and RL in parallel.",
        "3600 × 12000 / 15600 ≈ 2769 Ω.",
    ),
    "gain phase vpp rms",
)

lesson(
    "ee5",
    "İYTE EE315 · 05",
    1,
    "NMOS inverter transfer",
    "Trace the voltage transfer curve across cutoff, saturation and the ohmic region.",
    "Figure 1. The gate spans 0 to 6 V. MEE uses Vth = 2 V and a saturation coefficient of 1 mA/V² with W/L = 1. The model omits body effect.",
    """V1 in 0 3
VDD vdd 0 10
RD vdd out 510
M1 out in 0 0 MEE""",
    3,
    1000,
    (
        "Using ID = 0.001(VGS − 2)² in saturation, what is VD at VGS = 3 V?",
        9.49,
        "V",
        "Find the overdrive.",
        "Subtract ID × 510 Ω from 10 V.",
        "ID = 1 mA, so VD = 9.49 V.",
    ),
    "dc vpp rms offset",
    "triangle",
)

lesson(
    "ee6",
    "İYTE EE315 · 06",
    1,
    "Bypassed amplifier design",
    "Design for a 5 mA collector current and 5 V VCE. Change the bypass capacitor to test low-frequency gain.",
    "One design choice uses 820 Ω and 200 Ω with 42 kΩ and 10 kΩ bias resistors. " + BJT,
    """V1 in 0 0
VCC vcc 0 10
CI in b 10u
R1 vcc b 42k
R2 b 0 10k
RC vcc c 820
Q1 c b e Q200
RE e 0 200
CE e 0 47u
CO c out 10u
RL out 0 3.9k""",
    0.02,
    10000,
    (
        "For IC ≈ IE = 5 mA and VCE = 5 V, what total RC + RE is required?",
        1000,
        "Ω",
        "Apply the DC loop equation.",
        "Divide the available 5 V by the bias current.",
        "5 / 0.005 = 1000 Ω.",
    ),
    "gain phase vpp rms",
)

lesson(
    "ee7",
    "İYTE EE315 · 07",
    1,
    "Differential pair with current mirror",
    "Follow a four-transistor signal path. Compare differential and common-mode gain, then unbalance the collector loads.",
    "Figures 1 and 2 combined. V1 drives the differential port. VCM drives both bases together. Probe the second collector. "
    + BJT,
    """V1 in cm 0
VCM cm 0 0
VCC vcc 0 12
VEE vee 0 -12
RB1 in b1 1.5k
RB2 cm b2 1.5k
RC1 vcc c1 4.3k
RC2 vcc out 4.3k
Q1 c1 b1 tail Q200
Q2 out b2 tail Q200
RREF 0 ref 2.4k
Q3 ref ref e3 Q200
Q4 tail ref e4 Q200
RE3 e3 vee 100
RE4 e4 vee 100""",
    0.01,
    1000,
    (
        "With VBE = 0.7 V and negligible base currents, what is the reference branch current?",
        0.00452,
        "A",
        "Trace the path from ground to −12 V.",
        "Use RREF plus RE3.",
        "11.3 V / 2500 Ω = 4.52 mA.",
    ),
)

lesson(
    "ee8",
    "İYTE EE315 · 08",
    5,
    "Leaky op-amp integrator",
    "Turn a square wave into a rounded ramp and measure the effect of the feedback resistor.",
    "Step 2 with a nominal 1 MHz unity-gain model in place of the LM741. " + OPA,
    """V1 in 0 0
RI in inv 1k
RF out inv 10k
CF out inv 100n
"""
    + opamp("0", "inv", "15.915u"),
    2,
    500,
    (
        "What is the feedback decay time constant?",
        0.001,
        "s",
        "Look at components across the feedback path.",
        "Use RF × CF.",
        "10 kΩ × 100 nF = 1 ms.",
    ),
    "gain phase vpp rms",
    "square",
)

lesson(
    "mit2",
    "MIT 6.002 · Lab 2",
    3,
    "MOSFET switching and clipping",
    "Compare the gate drive and drain response of a resistively loaded MOSFET at 1 kHz.",
    "Figure 3. The gate swings from 0 to 3 V. MSW is an approximate level-1 model in place of a measured 2N7000.",
    """V1 in 0 1.5
VDD vdd 0 5
RD vdd out 1k
M1 out in 0 0 MSW""",
    1.5,
    1000,
    (
        "With an ideal short from drain to source, what is the maximum drain current?",
        0.005,
        "A",
        "Consider only the load resistor.",
        "Divide the supply by RD.",
        "5 V / 1 kΩ = 5 mA.",
    ),
    "dc vpp offset rms",
)

lesson(
    "mit5",
    "MIT 6.101 · Lab 5",
    5,
    "Long-tailed pair with degeneration",
    "Compare a resistive tail against the mirror-biased pair. Explore linearity by changing both emitter resistors.",
    "Figure 2 with an ideal single-ended drive and grounded second input. The two 10 kΩ returns are retained. Q200 substitutes for the 2N3904.",
    """V1 in 0 0
V2 neg 0 0
VCC vcc 0 15
VEE vee 0 -15
RB1 in 0 10k
RB2 neg 0 10k
RC1 vcc c1 12k
RC2 vcc out 12k
Q1 c1 in e1 Q200
Q2 out neg e2 Q200
RE1 e1 tail 470
RE2 e2 tail 470
RX tail vee 15k""",
    0.1,
    1000,
    (
        "Ignoring base current and taking VBE = 0.7 V, estimate total tail current at balance.",
        14.3 / 15235,
        "A",
        "Each emitter carries half the total.",
        "Use an effective resistance of RX + RE1/2.",
        "14.3 V / 15235 Ω ≈ 939 µA.",
    ),
)

lesson(
    "cu",
    "CU Boulder PHYS 3330 · 04",
    18,
    "Closed-loop gain and bandwidth",
    "Explore finite gain-bandwidth in a high-gain non-inverting amplifier.",
    "Figure 16. A nominal 5 MHz unity-gain model approximates the LF356. " + OPA,
    """V1 in 0 0
RF out inv 10k
RG inv 0 100
"""
    + opamp("in", "inv", "3.1831u"),
    0.02,
    432,
    (
        "What ideal non-inverting voltage gain does the feedback pair set?",
        101,
        "",
        "Find the fraction of output fed back.",
        "Use 1 + RF / RG.",
        "1 + 10000 / 100 = 101 V/V.",
    ),
    "gain phase vpp rms",
)

lesson(
    "ku",
    "Kansas EECS 212 · 06",
    2,
    "Active low-pass synthesis",
    "Meet a gain of 10 with a 0.22 µF capacitor. Sweep the transition band around 3.3 kHz.",
    "One design with R = 220 Ω and a nominal 15 MHz unity-gain approximation for the LM318. " + OPA,
    """V1 in 0 0
R1 in plus 220
C1 plus 0 220n
RF out inv 9k
RG inv 0 1k
"""
    + opamp("plus", "inv", "1.061u"),
    0.1,
    3300,
    (
        "What is the input RC time constant?",
        0.0000484,
        "s",
        "Ignore loading by the op-amp input.",
        "Multiply 220 Ω by 0.22 µF.",
        "RC = 48.4 µs.",
    ),
    "gain phase vpp rms",
)

lesson(
    "ucb",
    "UC Berkeley EE105 · 07",
    1,
    "Miller capacitance and bandwidth",
    "Compare the upper cutoff with a 1 nF collector-base capacitor and with only device parasitics.",
    "Figure 1 plus a Miller capacitor. Try CM = 1f for the baseline. Q200 approximates a 2N4401. The input is biased at 580 mV.",
    """V1 in 0 .58
VCC vcc 0 5
RS in b 51
RC vcc out 10k
Q1 out b 0 Q200
CM out b 1n""",
    0.0125,
    1000,
    (
        "For an inverting gain of −40, what input capacitance does a 1 nF feedback capacitor contribute?",
        41e-9,
        "F",
        "Use the voltage change across the capacitor.",
        "Multiply CM by (1 − Av).",
        "1 nF × (1 + 40) = 41 nF.",
    ),
)

DC_BIAS_NOTES = (
    "DC reviewed adaptation, p. 1 Fig. 2 and p. 2 step 2a only. 10 V DC supply, no ripple; "
    "Q300 approximates beta 300. Graded reading is collector voltage to ground, not VCE. "
    "Manual prompts cover IB, IC, VB, VBE and VCE = Vout - Ve. Textbook and SPICE differ. "
    "Other pages are not solved."
)
DC_BIAS_DETAIL = (
    "V1 is a 10 V DC supply with zero transient amplitude; no supply ripple is modeled. "
    "Q300 approximates beta 300, and SPICE includes finite beta and Early effect. "
    "The only graded reading is the collector voltage to ground (out), not VCE. "
    "Manual prompts, not auto-graded: measure IB, IC, VB, VBE and VCE; "
    "compute VCE = Vout - Ve, and never label collector-to-ground as VCE. "
    "Textbook estimate ignoring base current with VBE = 0.7 V: VB = 1.882 V, VE = 1.182 V, "
    "IC ≈ 1.182 mA, VC ≈ 4.445 V, VCE ≈ 3.263 V. "
    "SPICE operating point: Vout ≈ 4.933 V, VB ≈ 1.738 V, VE ≈ 1.082 V, VCE ≈ 3.852 V. "
    "DC only. The AC probe uses 1 kHz and the transient input amplitude is zero. "
    "This is a simulation teaching adaptation, not a physical transistor measurement. "
    "Other figures and pages are not solved."
)
DC_BIAS_DISCUSSION = [
    "Measure IB in the laboratory and compare it with the simulated base current.",
    "Measure IC in the laboratory and compare it with (10 V - Vout) / 4.7 kΩ.",
    "Measure VB at the base and compare it with the unloaded divider estimate.",
    "Measure VE at the emitter and check VBE = VB - VE.",
    "Measure VCE from collector to emitter (Vout - Ve), not Vout to ground.",
]
DC_BIAS_STEPS = [
    {"page": 1, "title": "Figure 2 · Voltage-divider bias"},
    {"page": 2, "title": "Step 2a · Measure IB, IC, VB, VBE and VCE"},
]
lesson(
    "ee3dc",
    "İYTE EE315 · Experiment 3",
    1,
    "Voltage-divider bias",
    "Find the DC operating point of the voltage-divider biased NPN stage in Figure 2.",
    DC_BIAS_NOTES,
    """V1 vcc 0 10
R1 vcc b 220k
R2 b 0 51k
RC vcc out 4.7k
RE e 0 1k
Q1 out b e Q300""",
    0,
    1000,
    (
        "Textbook estimate ignoring base current: what is the unloaded base-divider voltage VB, in volts?",
        10 * 51 / 271,
        "V",
        "Open the base connection.",
        "Use the lower divider resistance in the numerator.",
        "10 × 51 / 271 = 1.882 V.",
    ),
    "dc",
    "sine",
    source=(
        "İYTE EE315 · Experiment 3 · p. 1 Figure 2 and p. 2 step 2a · "
        "Reviewed DC teaching adaptation. " + DC_BIAS_DETAIL
    ),
    labels={"dc": "Collector voltage (to ground)"},
    discussion=DC_BIAS_DISCUSSION,
    steps=DC_BIAS_STEPS,
)

RC_REVIEWED_NOTES = (
    "Reviewed adaptation, page 1 only: R1 = 1 kΩ in series, C1 = 100 nF from out to 0, "
    "OUT across C1. 1 kHz sine, 1 V peak (2 Vpp), zero offset. Vpp, RMS, gain and phase use "
    "5% tolerance; RC = 100 µs. Other pages are not solved."
)
REVIEWED["rc"] = {
    "title": "RC low-pass filter",
    "summary": "Compare gain and phase at 1 kHz. Explore the cutoff by changing the capacitor.",
    "config": {
        "source": "V1",
        "output": "out",
        "amplitude": 1,
        "frequency": 1000,
        "waveform": "sine",
    },
    "netlist": "V1 in 0 0\nR1 in out 1k\nC1 out 0 100n",
    "source": "SCOPESENSE · p. 1 · Reviewed adaptation. " + RC_REVIEWED_NOTES,
    "pages": ["SCOPESENSE · p. 1 · Reviewed adaptation. " + RC_REVIEWED_NOTES],
    "questions": [
        dict(
            text="What is the time constant of R1 and C1, in seconds?",
            answer=0.0001,
            unit="s",
            hint1="A capacitor stores charge through the series resistor.",
            hint2="Multiply resistance in ohms by capacitance in farads.",
            solution="τ = RC = 1000 × 100 × 10⁻⁹ = 0.0001 s.",
        ),
        dict(
            text="What is the −3 dB cutoff frequency?",
            answer=1591.55,
            unit="Hz",
            hint1="Find the point where the reactance equals the resistance.",
            hint2="Use fc = 1 / (2πRC).",
            solution="RC = 100 µs. Divide 1 by 2π × 0.0001 to get 1591.55 Hz.",
        ),
    ],
    "readings": [
        dict(metric="vpp", label="Output swing", unit="V", tolerance=5, absolute=0),
        dict(metric="rms", label="Output RMS", unit="V", tolerance=5, absolute=0),
        dict(metric="gain", label="Small-signal gain", unit="dB", tolerance=5, absolute=0),
        dict(metric="phase", label="Phase shift", unit="°", tolerance=5, absolute=0),
        dict(metric="frequency", label="Drive frequency", unit="Hz", tolerance=2, absolute=0),
    ],
    "page": 1,
    "course": "SCOPESENSE · Analog Lab",
    "notes": RC_REVIEWED_NOTES,
    "steps": [{"page": 1, "title": "Page 1 · RC low-pass filter"}],
}

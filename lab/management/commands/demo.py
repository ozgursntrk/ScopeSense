import os

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from lab.models import Experiment
from lab.spice import SpiceRunner


def question(text, answer, unit, hint1, hint2, solution):
    return dict(text=text, answer=answer, unit=unit, hint1=hint1, hint2=hint2, solution=solution)


EXAMPLES = [
    (
        "RC low-pass filter",
        "Compare gain and phase at 1 kHz. Explore the cutoff by changing the capacitor.",
        "V1 in 0 0\nR1 in out 1k\nC1 out 0 100n",
        1,
        [
            ("vpp", "Output swing"),
            ("rms", "Output RMS"),
            ("gain", "Small-signal gain"),
            ("phase", "Phase shift"),
            ("frequency", "Drive frequency"),
        ],
        [
            question(
                "What is the time constant of R1 and C1, in seconds?",
                0.0001,
                "s",
                "A capacitor stores charge through the series resistor.",
                "Multiply resistance in ohms by capacitance in farads.",
                "τ = RC = 1000 × 100 × 10⁻⁹ = 0.0001 s.",
            ),
            question(
                "What is the −3 dB cutoff frequency?",
                1591.55,
                "Hz",
                "Find the point where the reactance equals the resistance.",
                "Use fc = 1 / (2πRC).",
                "RC = 100 µs. Divide 1 by 2π × 0.0001 to get 1591.55 Hz.",
            ),
        ],
        "Probe out across C1. R1 is in series with the input. At the cutoff the magnitude is 1/√2 of the passband gain. The capacitor shunts high frequencies to ground. Use a 2 Vpp sine at 1 kHz, zero offset.",
    ),
    (
        "Resistive divider",
        "Check the DC operating point and measure the effect of a smaller load.",
        "V1 in 0 5\nR1 in out 1k\nR2 out 0 2k",
        0.5,
        [
            ("dc", "DC operating point"),
            ("vpp", "Output swing"),
            ("gain", "Voltage gain"),
        ],
        [
            question(
                "What is the DC current through the unloaded divider?",
                0.001666667,
                "A",
                "The same current flows through both resistors.",
                "Divide the DC source voltage by R1 + R2.",
                "I = 5 V / 3000 Ω = 1.667 mA.",
            )
        ],
        "The output is taken across R2. Connect the probe in parallel with R2. The source has a 5 V DC offset and 0.5 V peak ripple. A finite input impedance reduces the effective lower resistance.",
    ),
    (
        "Diode limiter",
        "Locate the positive clipping level and distinguish intentional limiting from a fault.",
        "V1 in 0 0\nR1 in out 1k\nD1 out 0 D1N4148",
        2,
        [
            ("vpp", "Limited output swing"),
            ("offset", "Mean voltage"),
            ("rms", "Output RMS"),
            ("frequency", "Drive frequency"),
        ],
        [
            question(
                "With a 2 V peak and an assumed 0.7 V diode drop, what is the peak resistor current?",
                0.0013,
                "A",
                "The resistor drops the voltage above the diode threshold.",
                "Use I = (Vpeak − Vf) / R.",
                "Subtract 0.7 V from 2 V, then divide by 1 kΩ. The result is 1.3 mA.",
            )
        ],
        "Connect the anode to out and the cathode to ground. Positive peaks forward bias D1. The diode is a nonlinear load, so the small-signal AC result does not describe the full 4 Vpp swing.",
    ),
]


def same_canonical_content(record, desired):
    """Match seeded content without requiring mutable flags or extra config keys."""
    if any(
        getattr(record, field) != desired[field]
        for field in ("title", "summary", "netlist", "readings", "questions", "source", "pages")
    ):
        return False
    if not isinstance(record.config, dict):
        return False
    return all(record.config.get(key) == value for key, value in desired["config"].items())


def find_canonical(teacher, desired):
    records = Experiment.objects.filter(author=teacher, title=desired["title"]).order_by("pk")
    for record in records:
        if same_canonical_content(record, desired):
            return record
    return None


class Command(BaseCommand):
    help = "Create local demo accounts and simulate the reviewed examples once."

    def handle(self, **kwargs):
        for name in ("instructor", "student"):
            u, created = User.objects.get_or_create(
                username=name, defaults={"is_staff": name == "instructor"}
            )
            if created:
                u.set_password(os.getenv("DEMO_PASSWORD", "Scope471!"))
                u.save()
        teacher = User.objects.get(username="instructor")
        for title, summary, net, amp, fields, questions, source in EXAMPLES:
            cfg = {"amplitude": amp, "frequency": 1000, "source": "V1", "output": "out"}
            readings = [
                dict(
                    metric=k,
                    label=v,
                    tolerance=5 if k != "frequency" else 2,
                    absolute=0.02 if k in ("offset", "dc") else 0,
                )
                for k, v in fields
            ]
            desired = dict(
                title=title,
                summary=summary,
                netlist=net,
                config=cfg,
                readings=readings,
                questions=questions,
                source=source,
                pages=[source],
            )
            existing = find_canonical(teacher, desired)
            if existing:
                # Add display data without changing any previously approved scalar or trace.
                if (
                    existing.netlist == net
                    and existing.config == cfg
                    and "drive" not in existing.simulation
                ):
                    fresh = SpiceRunner().run(net, cfg)
                    existing.simulation.update(
                        {k: fresh[k] for k in ("nodes", "drive", "band", "waveform", "signal_hz")}
                    )
                    existing.save(update_fields=["simulation"])
                continue
            Experiment.objects.create(
                author=teacher,
                title=title,
                summary=summary,
                netlist=net,
                config=cfg,
                source=source,
                pages=[source],
                questions=questions,
                readings=readings,
                simulation=SpiceRunner().run(net, cfg),
                published=True,
            )
            self.stdout.write("Simulated " + title)
        from lab.catalog import LIBRARY

        for item in LIBRARY.values():
            cfg = {**item["config"], "course": item["course"]}
            desired = {
                "title": item["title"],
                "summary": item["summary"],
                "netlist": item["netlist"],
                "config": cfg,
                "readings": item["readings"],
                "questions": item["questions"],
                "source": item["source"],
                "pages": item["pages"],
            }
            if find_canonical(teacher, desired):
                continue
            Experiment.objects.create(
                author=teacher,
                published=True,
                **{
                    k: item[k]
                    for k in (
                        "title",
                        "summary",
                        "netlist",
                        "source",
                        "pages",
                        "questions",
                        "readings",
                    )
                },
                config=cfg,
                simulation=SpiceRunner().run(item["netlist"], cfg),
            )
            self.stdout.write("Simulated " + item["title"])

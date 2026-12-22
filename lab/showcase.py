"""Deterministic server-side identities for the featured student catalog entries.

Showcase keys are metadata only. They never grant access, bypass role checks or
authorize a mutation. A key is attached only to the canonical seeded Practice
record whose full content identity matches the reviewed seed exactly.
"""

from . import policy
from .catalog import LIBRARY
from .spice import parse, scalar

SHOWCASE_KEYS = ("rc-lowpass", "diode-halfwave", "bjt-bias")
# The student bench runs two more labs from the same reviewed EE315 manuals.
BENCH_KEYS = (*SHOWCASE_KEYS, "bridge-reservoir", "opamp-integrator")

_RC_SOURCE = (
    "Probe out across C1. R1 is in series with the input. At the cutoff the magnitude is "
    "1/√2 of the passband gain. The capacitor shunts high frequencies to ground. Use a 2 Vpp "
    "sine at 1 kHz, zero offset."
)


def _canonical_netlist(netlist):
    if not isinstance(netlist, str) or not netlist.strip():
        return None
    try:
        rows = parse(netlist)
    except (TypeError, ValueError):
        return None
    signature = []
    for name, nodes, val in rows:
        if name[0] in "RLCVIE":
            try:
                val = float(scalar(val))
            except (TypeError, ValueError):
                return None
        signature.append((name, tuple(nodes), val))
    return tuple(signature)


def _library_spec(key):
    item = LIBRARY[key]
    return {
        "title": item["title"],
        "summary": item["summary"],
        "netlist": _canonical_netlist(item["netlist"]),
        "config": {**item["config"], "course": item["course"]},
        "readings": item["readings"],
        "questions": item["questions"],
        "source": item["source"],
        "pages": item["pages"],
    }


def _rc_spec():
    questions = [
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
    ]
    return {
        "title": "RC low-pass filter",
        "summary": "Compare gain and phase at 1 kHz. Explore the cutoff by changing the capacitor.",
        "netlist": _canonical_netlist("V1 in 0 0\nR1 in out 1k\nC1 out 0 100n"),
        "config": {"amplitude": 1, "frequency": 1000, "source": "V1", "output": "out"},
        "readings": [
            {"metric": "vpp", "label": "Output swing", "tolerance": 5, "absolute": 0},
            {"metric": "rms", "label": "Output RMS", "tolerance": 5, "absolute": 0},
            {"metric": "gain", "label": "Small-signal gain", "tolerance": 5, "absolute": 0},
            {"metric": "phase", "label": "Phase shift", "tolerance": 5, "absolute": 0},
            {"metric": "frequency", "label": "Drive frequency", "tolerance": 2, "absolute": 0},
        ],
        "questions": questions,
        "source": _RC_SOURCE,
        "pages": [_RC_SOURCE],
    }


_SPECS = {
    "rc-lowpass": _rc_spec(),
    "diode-halfwave": _library_spec("ee1"),
    "bjt-bias": _library_spec("ee3dc"),
    "bridge-reservoir": _library_spec("ee2"),
    "opamp-integrator": _library_spec("ee8"),
}


def matches_identity(lab, spec):
    """Return True when a lab carries the exact canonical seeded content."""
    if (
        getattr(lab, "title", None) != spec["title"]
        or getattr(lab, "summary", None) != spec["summary"]
        or getattr(lab, "source", None) != spec["source"]
        or getattr(lab, "pages", None) != spec["pages"]
        or getattr(lab, "readings", None) != spec["readings"]
        or getattr(lab, "questions", None) != spec["questions"]
    ):
        return False
    if getattr(lab, "config", None) != spec["config"]:
        return False
    return _canonical_netlist(getattr(lab, "netlist", None)) == spec["netlist"]


def is_eligible(lab):
    """Published, unarchived, ungrouped canonical Practice record only."""
    if not getattr(lab, "published", False) or getattr(lab, "grouped", False):
        return False
    author = getattr(lab, "author", None)
    if author is None or not getattr(author, "is_staff", False):
        return False
    config = getattr(lab, "config", None)
    if not isinstance(config, dict) or config.get("archived"):
        return False
    try:
        return policy.effective_policy(lab).get("mode") == "practice"
    except (TypeError, ValueError):
        return False


def key_for(lab, keys=SHOWCASE_KEYS):
    """Return the showcase key for the single deterministic canonical record."""
    if getattr(lab, "pk", None) is None or not is_eligible(lab):
        return None
    for key in keys:
        spec = _SPECS[key]
        if not matches_identity(lab, spec):
            continue
        from .models import Experiment

        earlier = Experiment.objects.filter(
            pk__lt=lab.pk,
            published=True,
            grouped=False,
            title=spec["title"],
            author__is_staff=True,
        ).order_by("pk")
        for other in earlier:
            if is_eligible(other) and matches_identity(other, spec):
                return None
        return key
    return None


def bench_key(lab):
    """The taught circuit this approved lab contains, alone or as part of a larger lab, or None.

    It only names the content. Whether a student may explore it is up to the policy of the lab.
    """
    config = getattr(lab, "config", None)
    if not lab.published or not lab.author.is_staff or not isinstance(config, dict) or config.get("archived"):
        return None
    return next((key for key in BENCH_KEYS if matches_identity(lab, _SPECS[key])), None)

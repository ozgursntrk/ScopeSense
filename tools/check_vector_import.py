"""Offline acceptance checks. Supply the three public PDFs listed in docs/vector-review.md."""

import argparse
import math
import os
from pathlib import Path

import django

from lab.experiment_cases import fill
from lab.local_import import local_handout
from lab.netcompare import compare
from lab.spice import SpiceRunner

# Independent reference graphs used only after extraction. All probes are single-ended.
refs = [
    """VREF a 0 8
VLOAD b 0 8
VNEG n 0 -8
RA a x 10k
RB b y 10k
MA x x n n MN
MB y x n n MN""",
    """VDD a 0 8
VSS n 0 -8
VA l 0 0
VB r 0 0
RSET a x 10k
RDL a d1 5k
RDR a d2 5k
MREF x x n n MN
MTAIL t x n n MN
ML d1 l t n MN
MR d2 r t n MN""",
    """VGEN input 0 0
RA input mid 10k
RB mid p 10k
CA mid z 10n
CB p 0 10n
EGAIN z 0 p z 100k""",
]

for branches in [
    ["RA in x 1k", "RB y x 10k"],
    ["RA in x 1k", "CF y x .22u"],
    ["RA in x 1k", "CF y x .22u", "RB y x 20k"],
    ["CA in x .22u", "RF y x 1k"],
    ["RA in x 1k", "CF y x .01u", "RB y x 10k", "RL y 0 10k"],
]:
    refs.append("\n".join(["VGEN in 0 0", *branches, "EAMP y 0 0 x 100k"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", nargs=3, type=Path, metavar="PDF")
    args = parser.parse_args()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
    django.setup()
    cases = []
    for path, pages in zip(args.pdf, [[2, 4], [3], [6, 7, 7, 8, 9]], strict=True):
        items = local_handout(path.read_bytes())["circuits"]
        cases.extend(c for c in items if c["page"] in pages)
        if [c["page"] for c in items if c["page"] in pages] != pages:
            raise ValueError(f"Unexpected extraction coverage in {path}")

    # Level-1 NMOS with matched geometry, no channel length modulation.
    # Solve 50 * Vov**2 + Vov = 16 - Vth for the diode-connected reference.
    vref = (math.sqrt(1 + 200 * 14.6) - 1) / 100 - 6.6
    tail = (8 - vref) / 10000
    s = 2j * math.pi * 1000
    gains = [
        None,
        -2500 * math.sqrt(0.01 * tail),
        1 / (1 + s * 1e-4) ** 2,
        -10,
        -1 / (s * 0.00022),
        -20 / (1 + s * 0.0044),
        -s * 0.00022,
        -10 / (1 + s * 0.0001),
    ]
    for i, (c, ref, gain) in enumerate(zip(cases, refs, gains, strict=True)):
        answers = {"@output": "tap4", "@frequency": "1k", "@amplitude": "0.01"}
        if i == 2:
            answers.update(R1="10k", R2="10k", C1="10n", C2="10n")
        if i == 3:
            answers.update(R1="1k", R2="10k")
        if i in (4, 6):
            answers.update(R1="1k", C1=".22u")
        net, cfg = fill(c["netlist"], c["config"], answers)
        match = compare(net, ref)
        if match.get("edits") != 0:
            raise ValueError(f"Reference {i + 1} mismatch: {match}")
        actual = SpiceRunner().run(net, cfg)
        if gain is None:
            delta = abs(actual["dc"] - vref)
            print(f"{i + 1} NED 0, DC error {delta:.6g} V")
            good = delta < 0.001
        else:
            dg = abs(actual["gain"] - 20 * math.log10(abs(gain)))
            dp = abs(
                (actual["phase"] - math.degrees(math.atan2(gain.imag, gain.real)) + 180) % 360 - 180
            )
            print(f"{i + 1} NED 0, gain error {dg:.5g} dB, phase error {dp:.5g} deg")
            good = dg < 0.02 and dp < 0.1
        if not good:
            raise ValueError(f"Reference {i + 1} outside numerical tolerance")


if __name__ == "__main__":
    main()

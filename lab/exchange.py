"""Read a narrow LTspice subset as data. Uploaded text is never run."""

import math
import re

from .schematic import import_asc
from .spice import MODELS, parse, scalar


def read_circuit(raw, extension):
    if extension == ".asc":
        return {"netlist": import_asc(raw), "config": {}}
    if extension not in (".net", ".cir") or len(raw) > 100_000:
        raise ValueError("Choose a small ASC, CIR or NET file.")
    lines = raw.decode("utf-8-sig").splitlines()
    config = {}
    net = []
    warnings = []
    for i, line in enumerate(lines):
        line = line.strip()
        if not line or line.startswith("*"):
            continue
        if i == 0 and line.lower() == "scopesense":
            continue
        if line.startswith("."):
            if any(line == f".model {key} {model}" for key, model in MODELS.items()):
                continue
            if line.lower() == ".end":
                break
            if line.lower() == ".options plotwinsize=0":
                continue
            if line.split()[0].lower() in (".tran", ".ac", ".op"):
                warnings.append("Analysis commands were discarded. Review the new sweep settings.")
                continue
            raise ValueError("Unsupported model or directive on line " + str(i + 1) + ".")
        m = re.fullmatch(
            r"(V\w*)\s+(\w+)\s+(\w+)\s+(SIN[E]?|PULSE)\s*\(([^()]+)\)(?:\s+AC\s+1)?", line, re.I
        )
        if m:
            if config:
                raise ValueError("Select a single transient source.")
            args = [scalar(x) for x in m[5].replace(",", " ").split()]
            if m[4].upper() == "PULSE" and len(args) == 7:
                lo, hi, delay, tr, tf, hold, period = args
                if (
                    period <= 0
                    or delay != 0
                    or not math.isclose(tr, tf)
                    or not math.isclose((tr + hold) * 2, period, rel_tol=1e-6)
                ):
                    raise ValueError("Use a symmetric square or triangle wave.")
                shape = next(
                    (
                        s
                        for s, p in [("square", 0.001), ("triangle", 0.49999)]
                        if math.isclose(tr / period, p, rel_tol=1e-6)
                    ),
                    None,
                )
                if shape is None:
                    raise ValueError("Unsupported pulse rise time.")
                dc, amp, hz = (lo + hi) / 2, (hi - lo) / 2, 1 / period
            elif m[4].upper().startswith("SIN") and len(args) == 3:
                dc, amp, hz = args
                shape = "sine"
            else:
                raise ValueError("Use SINE(offset amplitude frequency) or a ScopeSense pulse.")
            config = dict(source=m[1].upper(), amplitude=amp, frequency=hz, waveform=shape)
            line = f"{m[1]} {m[2]} {m[3]} {dc:.12g}"
        net.append(line)
    result = "\n".join(net)
    parse(result)
    return {"netlist": result, "config": config, "warnings": warnings}

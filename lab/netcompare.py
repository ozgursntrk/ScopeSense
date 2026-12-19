"""Score an extracted netlist against a hand-written reference.

Node and component names are free, so the comparison searches for the node mapping that
needs the fewest edits. One edit is a missing part, an extra part, a wrong value or a part
connected to the wrong nodes. The result is the Netlist Edit Distance (NED) used in the
handout benchmark: the number of fixes an instructor would make before approving the draft.
"""

from itertools import permutations
from math import perm

import numpy as np
from scipy.optimize import linear_sum_assignment

from .spice import MODELS, parse, scalar

ORDERED = set("VIDQME")  # polarity or pin order matters
EXACT_SEARCH = 5040  # try every node mapping when there are at most this many


def parts(net):
    out = []
    for name, nodes, value in parse(net):
        kind = name[0]
        try:
            number = scalar(value)
        except ValueError:
            number = value.upper()  # a model name such as QNPN
        out.append((kind, tuple(nodes), number))
    return out


def same_value(a, b):
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) <= 0.01 * max(abs(a), abs(b), 1e-15)
    # Transistor and diode models only need the same device type, not the same name.
    return (
        isinstance(a, str)
        and isinstance(b, str)
        and MODELS[a].split("(")[0] == MODELS[b].split("(")[0]
    )


def pins(kind, nodes, mapping):
    # An unmapped node gets a private name, so it can never match a reference node.
    mapped = tuple(mapping.get(n) or "?" + n for n in nodes)
    return mapped if kind in ORDERED else tuple(sorted(mapped))


def cost(found, ref, mapping):
    """Edits for one node mapping, and the per-part mistakes behind them."""
    total, wrong_values, wrong_links = 0, 0, 0
    for kind in {p[0] for p in found} | {p[0] for p in ref}:
        a = [p for p in found if p[0] == kind]
        b = [p for p in ref if p[0] == kind]
        if a and b:
            m = np.zeros((len(a), len(b)))
            for i, (_, na, va) in enumerate(a):
                for j, (_, nb, vb) in enumerate(b):
                    m[i, j] = (pins(kind, na, mapping) != pins(kind, nb, {n: n for n in nb})) + (
                        not same_value(va, vb)
                    )
            rows, cols = linear_sum_assignment(m)
            for i, j in zip(rows, cols, strict=True):
                total += m[i, j]
                wrong_links += pins(kind, a[i][1], mapping) != pins(
                    kind, b[j][1], {n: n for n in b[j][1]}
                )
                wrong_values += not same_value(a[i][2], b[j][2])
        total += abs(len(a) - len(b))
    return int(total), wrong_values, wrong_links


def compare(found_net, ref_net):
    """NED and three yes/no checks for the benchmark table."""
    ref = parts(ref_net)
    try:
        found = parts(found_net)
    except ValueError as ex:
        return {
            "parsed": False,
            "error": str(ex),
            "edits": len(ref),
            "count_ok": False,
            "values_ok": False,
            "connections_ok": False,
            "parts_found": 0,
            "parts_expected": len(ref),
        }
    ours = sorted({n for _, nodes, _ in found for n in nodes} - {"0"})
    theirs = sorted({n for _, nodes, _ in ref for n in nodes} - {"0"})
    best = None
    for mapping in mappings(ours, theirs, found, ref):
        mapping["0"] = "0"
        score = cost(found, ref, mapping)
        if best is None or score[0] < best[0]:
            best = score
        if best[0] == 0:
            break
    edits, wrong_values, wrong_links = best
    counts = sorted(p[0] for p in found) == sorted(p[0] for p in ref)
    return {
        "parsed": True,
        "error": "",
        "edits": edits,
        "count_ok": counts,
        "values_ok": counts and wrong_values == 0,
        "connections_ok": counts and wrong_links == 0,
        "parts_found": len(found),
        "parts_expected": len(ref),
    }


def mappings(ours, theirs, found, ref):
    """Candidate node mappings: exhaustive for small circuits, hill climbing otherwise."""
    pad = theirs + [None] * max(0, len(ours) - len(theirs))
    if perm(len(pad), len(ours)) <= EXACT_SEARCH:
        for choice in permutations(pad, len(ours)):
            yield {a: b for a, b in zip(ours, choice, strict=True) if b is not None}
        return
    # Start from equal names, then keep any pairwise swap that lowers the cost.
    order = (
        [n for n in theirs if n in ours] + [n for n in theirs if n not in ours] + pad[len(theirs) :]
    )
    current = dict(zip(ours, order, strict=False))
    score = cost(found, ref, {**current, "0": "0"})[0]
    improved = True
    while improved:
        improved = False
        for i in range(len(ours)):
            for j in range(i + 1, len(ours)):
                trial = dict(current)
                trial[ours[i]], trial[ours[j]] = current.get(ours[j]), current.get(ours[i])
                s = cost(found, ref, {**{k: v for k, v in trial.items() if v}, "0": "0"})[0]
                if s < score:
                    current, score, improved = trial, s, True
    yield {k: v for k, v in current.items() if v}

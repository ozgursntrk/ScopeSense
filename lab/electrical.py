"""Electrical checks on terminal connectivity before trusting a numerical solve."""

from collections import defaultdict


def reachable(edges, start):
    seen = {start}
    queue = [start]
    while queue:
        for node in edges.get(queue.pop(), ()):
            if node not in seen:
                seen.add(node)
                queue.append(node)
    return seen


def check_rows(rows, scalar):
    """Return definite circuit errors and review notes, including for partial netlists."""
    shorts = defaultdict(set)
    dc = defaultdict(set)
    inputs = defaultdict(list)
    errors, notes = [], []
    for name, pins, value in rows:
        k = name[0]
        a, b = pins[:2]
        if k in "RVL" or (k == "E" and a != b):
            dc[a].add(b)
            dc[b].add(a)
        if k == "R" and value != "?" and scalar(value) == 0:
            shorts[a].add(b)
            shorts[b].add(a)
        if k == "E":
            for n in pins[2:]:
                inputs[n].append(name)
        if k == "M":
            inputs[b].append(name)
        if k in "QMD":
            # Conservatively allow junctions to supply a bias path. Never
            # treat an insulated gate or an ideal op-amp input as conducting.
            for n in pins[1:] if k != "M" else pins[2:]:
                dc[n].add(a)
                dc[a].add(n)
        if k in "RCLDI" and a == b:
            notes.append(f"{name} has both terminals on {a}. Check for an unintended bypass.")

    for name, pins, _ in rows:
        k = name[0]
        a, b = pins[:2]
        if k == "V" and b in reachable(shorts, a):
            errors.append(f"{name} is shorted between {a} and {b}. Check wires and zero-ohm links.")
        if k in "QM" and pins[2] in reachable(shorts, a):
            notes.append(f"{name} has its outer terminals tied together. Check the pin order.")
        if k == "E" and pins[2] != pins[3] and pins[3] in reachable(shorts, pins[2]):
            notes.append(f"{name} has its two inputs shorted through zero-ohm links.")
    grounded = reachable(dc, "0")
    for node, parts in inputs.items():
        if node not in grounded:
            notes.append(
                f"Check {', '.join(parts)} at {node}. No DC return path to ground or a bias source."
            )
    return errors, notes

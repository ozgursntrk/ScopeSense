import xml.etree.ElementTree as ET

from django.test import SimpleTestCase

from . import ladder, schematic
from .spice import parse

NS = "{http://www.w3.org/2000/svg}"
CASES = {
    "RL low-pass": "V1 in 0 0\nL1 in out 100m\nR1 out 0 1k",
    "RC low-pass": "V1 in 0 0\nR1 in out 1k\nC1 out 0 1u",
    "RC high-pass": "V1 in 0 0\nC1 in out 1u\nR1 out 0 1k",
    "Two-stage RC": "V1 in 0 0\nR1 in a 1k\nC1 a 0 100n\nR2 a out 10k\nC2 out 0 10n",
    "Divider": "V1 in 0 0\nR1 in out 10k\nR2 out 0 10k",
    "Reversed nodes": "V1 0 in 0\nR1 out in 1k\nC1 0 out 100n\nR2 out 0 10k",
    "Shunt at source": "V1 in 0 0\nR3 in 0 50\nR1 in out 1k\nC1 out 0 1u",
}


def on_segment(p, a, b):
    """True if point p lies on the axis-aligned segment a-b."""
    (x, y), (x1, y1), (x2, y2) = p, a, b
    return (
        min(x1, x2) - 0.01 <= x <= max(x1, x2) + 0.01
        and min(y1, y2) - 0.01 <= y <= max(y1, y2) + 0.01
        and (abs(x1 - x2) < 0.01 or abs(y1 - y2) < 0.01)
    )


def wired_nodes(drawing):
    """Rebuild the netlist from the picture: which terminals the drawn wires join."""
    root = ET.fromstring(drawing)
    top = root.find(NS + "g")
    segments = []
    for line in top.findall(NS + "polyline"):
        pts = [tuple(map(float, p.split(","))) for p in line.get("points").split()]
        segments += list(zip(pts, pts[1:], strict=False))
    terminals = []
    for g in top.findall(NS + "g"):
        x1, y1, x2, y2 = map(float, g.get("data-ends").split())
        first, second = g.get("data-nodes").split()
        terminals += [
            (g.get("data-element"), first, (x1, y1)),
            (g.get("data-element"), second, (x2, y2)),
        ]
    parent = list(range(len(segments) + len(terminals)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(i, j):
        parent[find(i)] = find(j)

    for i, (a, b) in enumerate(segments):
        for j, (c, d) in enumerate(segments[:i]):
            if any(on_segment(p, c, d) for p in (a, b)) or any(on_segment(p, a, b) for p in (c, d)):
                join(i, j)
    n = len(segments)
    for t, (_, _, p) in enumerate(terminals):
        for i, (a, b) in enumerate(segments):
            if on_segment(p, a, b):
                join(n + t, i)
        for u, (_, _, q) in enumerate(terminals[:t]):
            if abs(p[0] - q[0]) < 0.01 and abs(p[1] - q[1]) < 0.01:
                join(n + t, n + u)
    groups = {}
    for t, (_, node, _) in enumerate(terminals):
        groups.setdefault(node, set()).add(find(n + t))
    return groups, {(name, node) for name, node, _ in terminals}


class LadderDrawingTests(SimpleTestCase):
    def test_every_terminal_on_the_right_wire(self):
        for title, net in CASES.items():
            with self.subTest(title):
                drawing = schematic.svg(net)
                self.assertIn("data-element", drawing, "fell back to the labelled drawing")
                groups, ends = wired_nodes(drawing)
                rows = parse(net)
                self.assertEqual(ends, {(k, node) for k, nodes, _ in rows for node in nodes})
                for node, parts in groups.items():
                    self.assertEqual(len(parts), 1, f"node {node} is split")
                roots = [next(iter(p)) for p in groups.values()]
                self.assertEqual(len(roots), len(set(roots)), "two nodes are shorted")
                for k, _, v in rows:
                    self.assertRegex(drawing, f">{k}(  {v})?<")
                    self.assertRegex(drawing, f">({k}  )?{v}( V DC)?<")

    def test_plan(self):
        source, chain, links, shunts = ladder.plan(parse(CASES["Two-stage RC"]))
        self.assertEqual((source, chain, links), ("V1", ["in", "a", "out"], ["R1", "R2"]))
        self.assertEqual(shunts, {"a": ["C1"], "out": ["C2"]})

    def test_not_a_ladder(self):
        for net in (
            "V1 in 0 0\nR1 in out 1k\nR2 in out 2k\nC1 out 0 1u",  # parallel series
            "V1 in 0 0\nR1 in a 1k\nR2 in b 1k\nR3 a 0 1k\nR4 b 0 1k",  # branch
            "V1 in 0 0\nV2 b 0 5\nR1 in b 1k",  # two sources
            "V1 in 0 0\nR1 in out 1k\nD1 out 0 D1N4148",  # diode
            "V1 in 0 0\nR1 in c 1k\nQ1 c b 0 QNPN\nR2 b 0 1k",  # transistor
            "V1 in 0 0\nR1 x y 1k\nR2 in 0 1k",  # floating element
        ):
            with self.subTest(net):
                self.assertIsNone(ladder.plan(parse(net)))
                self.assertTrue(schematic.svg(net).startswith("<svg"))

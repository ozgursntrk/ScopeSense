"""Parametric vector paths exercise net reconstruction without any handout assets."""

from django.test import SimpleTestCase

from .local_diagram import proposal
from .vector_trace import Wires, mos_network, printed_parts, trace, trace_groups


class GraphTests(SimpleTestCase):
    def test_crossing_needs_a_junction(self):
        layout = [((0, 1), (8, 1)), ((4, 0), (4, 5)), ((3, 1), (3, 5))]
        wires = Wires(layout)
        self.assertNotEqual(wires.at((0, 1)), wires.at((4, 0)))
        self.assertEqual(wires.at((0, 1)), wires.at((3, 5)))
        self.assertIsNone(wires.at((4, 1)))

    def test_amplifier_polarity_comes_from_symbol(self):
        for scale, y in [(1, 90), (2, 110)]:
            strokes = [
                [(100, 80), (100, 120), (140, 100), (100, 80)],
                [(104, y), (112, y)],
                [(108, y - 4), (108, y + 4)],
                [(60, 110), (100, 110)],
                [(100, 90), (86, 90), (86, 60)],
                [(77, 60), (95, 60)],
                [(80, 57), (92, 57)],
                [(83, 54), (89, 54)],
                [(140, 100), (180, 100), (180, 150), (110, 150)],
                [(80, 150), (70, 150), (70, 110)],
                [(15, 110), (30, 110)],
            ]
            for x, h in [(30, 110), (80, 150)]:
                strokes.append(
                    [
                        (x, h),
                        (x + 5, h + 5),
                        (x + 10, h - 5),
                        (x + 20, h + 5),
                        (x + 25, h - 5),
                        (x + 30, h),
                    ]
                )
            geometry = [
                (None, tuple((x * scale, z * scale) for x, z in points))
                for points in reversed(strokes)
            ]
            result = trace(geometry)
            row = result["netlist"][-1].split()
            self.assertEqual(row[2], "0")
            self.assertEqual(row[3 if y == 90 else 4], "0")
            self.assertEqual(sum(r.endswith("?") for r in result["netlist"]), 2)
            self.assertIsNone(trace(geometry[:-1]))
            second = [(None, tuple((x, y + 300 * scale) for x, y in pts)) for _, pts in geometry]
            self.assertEqual(len(trace_groups(geometry + second + [geometry[-1]], [])), 2)
            bridge = (None, ((70 * scale, 110 * scale), (70 * scale, 410 * scale)))
            self.assertFalse(trace_groups(geometry + second + [bridge], []))

    def test_unique_printed_parts(self):
        parts = [("R", 0, 1, (0, 0), (20, 0)), ("C", 1, 2, (20, 40), (20, 46))]
        labels = [("R8", 5, 7, 15), ("C3", 26, 41, 32), ("2MΩ", 4, -12, 16), (".047µF", 10, 56, 30)]
        self.assertEqual(printed_parts(parts, labels, 40), {0: ("R8", "2meg"), 1: ("C3", ".047u")})
        self.assertFalse(printed_parts(parts, labels[1:], 40))
        self.assertEqual(printed_parts(parts, labels + [("2kΩ", 4, -18, 16)], 40)[0][1], "?")

    def test_reject_invalid_generated_wiring(self):
        for rows in [["V1 rail 0 3", "..."], ["V1 a 0 0", "V2 b 0 1"], ["V1 s 0 0", "Q1 c b e 0"]]:
            self.assertIsNone(proposal({"netlist": rows}, 2))

    def test_layer_colors_are_not_fixed(self):
        for scale in (1, 2):
            paths = []

            def add(color, *pts):
                paths.append((color, tuple((x * scale, y * scale) for x, y in pts)))

            for x in (50, 150):
                add("pin", (x, 90), (x, 100))
                add("pin", (x, 70), (x, 60))
                add("pin", (x - 20, 80), (x - 30, 80))
                add("body", (x - 15, 75), (x - 15, 85))
                add("body", (x - 10, 72), (x - 10, 88))
                add("wire", (x, 60), (x, 40))
                add("wire", (x, 100), (x, 120))
                add("wire", (x - 30, 80), (x - 40, 80))
                add("pin", (x, 130), (x, 120))
                add("pin", (x, 160), (x, 170))
                add(
                    "body",
                    (x, 130),
                    (x + 4, 135),
                    (x - 4, 140),
                    (x + 4, 150),
                    (x - 4, 155),
                    (x, 160),
                )
                add("wire", (x, 170), (x, 190))
            add("wire", (50, 40), (150, 40))
            add("wire", (50, 190), (150, 190))
            add("wire", (110, 80), (110, 100))
            add("wire", (110, 100), (50, 100))
            add("wire", (10, 80), (10, 100))
            add("wire", (10, 100), (50, 100))
            labels = [
                (s, x * scale, y * scale, x * scale)
                for s, x, y in [("5V", 50, 190), ("-5V", 50, 40), ("3k", 54, 145), ("7k", 154, 145)]
            ]
            item = mos_network(paths, labels)
            self.assertEqual(len(item["netlist"]), 6)
            self.assertTrue(any(r.endswith(" 7k") for r in item["netlist"]))
            self.assertFalse(mos_network(paths, []))
            self.assertFalse(mos_network(paths, labels + [("PMOS", 0, 0, 0)]))

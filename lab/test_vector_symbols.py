"""Synthetic geometry tests for robust vector symbol recognition."""

from django.test import SimpleTestCase

from . import vector_engine as ve


def stroke(sid, points, *, closed=False, filled=False, stroked=True, width=1.0, curved=False):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return {
        "id": sid,
        "points": tuple((float(x), float(y)) for x, y in points),
        "closed": closed,
        "curved": curved,
        "filled": filled,
        "stroked": stroked,
        "stroke": (0, 0, 0, 255) if stroked else None,
        "fill": (0, 0, 0, 255) if filled else None,
        "width": width,
        "bbox": (min(xs), min(ys), max(xs), max(ys)),
    }


class RectAndDiodeRootCauseTests(SimpleTestCase):
    def test_rect_corners_and_box_resistor_ignore_path_winding(self):
        corners = [(0.0, 0.0), (30.0, 0.0), (30.0, 10.0), (0.0, 10.0)]
        orders = [
            corners,
            list(reversed(corners)),
            corners[1:] + corners[:1],
            list(reversed(corners[1:] + corners[:1])),
        ]
        for index, order in enumerate(orders):
            active = [
                stroke(0, order + [order[0]], closed=True),
                stroke(1, [(0.0, 5.0), (-10.0, 5.0)]),
                stroke(2, [(30.0, 5.0), (40.0, 5.0)]),
            ]
            rect = ve._rect_corners(active[0])
            self.assertIsNotNone(rect, f"order {index}")
            self.assertEqual({tuple(rect["mid_a"]), tuple(rect["mid_b"])}, {(0.0, 5.0), (30.0, 5.0)})
            self.assertEqual(rect["axis"], ve._unit(ve._sub(rect["mid_b"], rect["mid_a"])))
            resistors, used, _ = ve._find_resistors(active, set())
            self.assertEqual(len(resistors), 1, f"order {index}")
            self.assertEqual(resistors[0]["subtype"], "box")
            self.assertEqual(used, {0})

    def test_vertical_box_resistor_reversed_path_and_both_lead_directions(self):
        corners = [(0.0, 0.0), (8.0, 0.0), (8.0, 28.0), (0.0, 28.0)]
        for order in (corners, list(reversed(corners))):
            active = [
                stroke(0, list(order) + [order[0]], closed=True),
                stroke(1, [(4.0, 0.0), (4.0, -12.0)]),
                stroke(2, [(4.0, 28.0), (4.0, 40.0)]),
            ]
            resistors, used, _ = ve._find_resistors(active, set())
            self.assertEqual(len(resistors), 1)
            pins = {tuple(pin["point"]) for pin in resistors[0]["pins"]}
            self.assertEqual(pins, {(4.0, 0.0), (4.0, 28.0)})
            self.assertEqual(used, {0})

    def test_horizontal_diode_is_not_consumed_as_open_triangle_ground(self):
        active = [
            stroke(0, [(0.0, -6.0), (0.0, 6.0), (8.0, 0.0), (0.0, -6.0)], closed=True),
            stroke(1, [(8.0, -7.0), (8.0, 7.0)]),
            stroke(2, [(-10.0, 0.0), (0.0, 0.0)]),
            stroke(3, [(8.0, 0.0), (18.0, 0.0)]),
        ]
        grounds, _ = ve._find_grounds(active, [])
        self.assertEqual(grounds, [])
        diodes, used, leftovers = ve._find_diodes(active, [], [], set())
        self.assertEqual(len(diodes), 1)
        pins = {pin["name"]: tuple(pin["point"]) for pin in diodes[0]["pins"]}
        self.assertEqual(pins["a"], (0.0, 0.0))
        self.assertEqual(pins["b"], (8.0, 0.0))
        self.assertIn(0, used)
        self.assertIn(1, used)
        del leftovers

    def test_open_triangle_ground_still_recognized_without_apex_contact(self):
        active = [
            stroke(0, [(-8.0, 0.0), (8.0, 0.0), (0.0, -10.0), (-8.0, 0.0)], closed=True),
            stroke(1, [(0.0, 0.0), (0.0, 14.0)]),
        ]
        grounds, used = ve._find_grounds(active, [])
        self.assertEqual(len(grounds), 1)
        self.assertEqual(grounds[0]["pin"], (0.0, 0.0))
        self.assertEqual(used, {0})

    def test_opamp_triangle_is_not_ground_or_diode(self):
        active = [
            stroke(0, [(0.0, -14.0), (0.0, 14.0), (26.0, 0.0), (0.0, -14.0)], closed=True),
            stroke(1, [(-12.0, 7.0), (0.0, 7.0)]),
            stroke(2, [(-12.0, -7.0), (0.0, -7.0)]),
            stroke(3, [(26.0, 0.0), (40.0, 0.0)]),
            stroke(4, [(5.0, 6.0), (8.0, 6.0)]),
            stroke(5, [(6.5, 4.5), (6.5, 7.5)]),
            stroke(6, [(5.0, -6.0), (8.0, -6.0)]),
        ]
        grounds, _ = ve._find_grounds(active, [])
        self.assertEqual(grounds, [])
        diodes, _, _ = ve._find_diodes(active, [], [], set())
        self.assertEqual(diodes, [])
        opamps, _ = ve._find_opamps(active, [], [], set())
        self.assertEqual(len(opamps), 1)
        signs = {pin["name"]: tuple(pin["point"]) for pin in opamps[0]["pins"]}
        self.assertEqual(signs["plus"], (0.0, 7.0))
        self.assertEqual(signs["minus"], (0.0, -7.0))
        self.assertEqual(signs["out"], (26.0, 0.0))


class UniversalSymbolRecognitionTests(SimpleTestCase):
    @staticmethod
    def _box_edges(x0, y0, x1, y1, start_id):
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        return [
            stroke(start_id + index, [corners[index], corners[(index + 1) % 4]])
            for index in range(4)
        ]

    @staticmethod
    def _split_zigzag_points(x=0.0, y=0.0, scale=1.0, vertical=False):
        base = [
            (-13.0, 0.0),
            (-7.8, 5.0),
            (-2.6, -5.0),
            (2.6, 5.0),
            (7.8, -5.0),
            (13.0, 0.0),
        ]
        points = []
        for bx, by in base:
            if vertical:
                x_new, y_new = x + by * scale, y + bx * scale
            else:
                x_new, y_new = x + bx * scale, y + by * scale
            points.append((x_new, y_new))
        return points

    def test_split_rectangle_edges_rotated_scaled_and_reversed(self):
        for reversed_order in (False, True):
            active = self._box_edges(0.0, 0.0, 36.0, 12.0, 0)
            if reversed_order:
                active = [
                    stroke(item["id"], list(reversed(item["points"])))
                    for item in active
                ]
            active.append(stroke(4, [(0.0, 6.0), (-14.0, 6.0)]))
            active.append(stroke(5, [(36.0, 6.0), (50.0, 6.0)]))
            resistors, used, _ = ve._find_resistors(active, set())
            self.assertEqual(len(resistors), 1)
            pins = {tuple(pin["point"]) for pin in resistors[0]["pins"]}
            self.assertEqual(pins, {(0.0, 6.0), (36.0, 6.0)})
            self.assertEqual(used, {0, 1, 2, 3})

        # Scaled/rotated box edges, plus a short side split around its lead.
        active = [
            stroke(0, [(0.0, 0.0), (36.0, 0.0)]),
            stroke(1, [(36.0, 0.0), (36.0, 12.0)]),
            stroke(2, [(36.0, 12.0), (18.0, 12.0)]),
            stroke(3, [(18.0, 12.0), (0.0, 12.0)]),
            stroke(4, [(0.0, 12.0), (0.0, 0.0)]),
            stroke(5, [(0.0, 6.0), (-12.0, 6.0)]),
            stroke(6, [(36.0, 6.0), (48.0, 6.0)]),
        ]
        resistors, used, _ = ve._find_resistors(active, set())
        self.assertEqual(len(resistors), 1)
        self.assertEqual(used, {0, 1, 2, 3, 4})

    def test_split_zigzag_chains_mirrored_vertical_and_terminal_evidence(self):
        for vertical in (False, True):
            for mirror in (False, True):
                points = self._split_zigzag_points(50.0, 50.0, 0.9, vertical=vertical)
                if mirror:
                    if vertical:
                        points = [(2 * 50.0 - x, y) for x, y in points]
                    else:
                        points = [(x, 2 * 50.0 - y) for x, y in points]
                active = [
                    stroke(index, [a, b])
                    for index, (a, b) in enumerate(zip(points, points[1:]))
                ]
                start, end = points[0], points[-1]
                if vertical:
                    active.append(stroke(20, [start, (start[0], start[1] - 14.0)]))
                    active.append(stroke(21, [end, (end[0], end[1] + 14.0)]))
                else:
                    active.append(stroke(20, [start, (start[0] - 14.0, start[1])]))
                    active.append(stroke(21, [end, (end[0] + 14.0, end[1])]))
                resistors, used, _ = ve._find_resistors(active, set())
                self.assertEqual(len(resistors), 1, (vertical, mirror))
                self.assertIn("zigzag", resistors[0]["subtype"])
                self.assertEqual(len(used), 5)
                self.assertEqual(
                    {tuple(pin["point"]) for pin in resistors[0]["pins"]},
                    {start, end},
                )

        # Isolated zigzag with no terminal wire is not a confident part.
        points = self._split_zigzag_points(10.0, 10.0)
        isolated = [
            stroke(index, [a, b]) for index, (a, b) in enumerate(zip(points, points[1:]))
        ]
        resistors, _, _ = ve._find_resistors(isolated, set())
        self.assertEqual(resistors, [])

    def test_split_and_reversed_zigzag_path_is_rotation_invariant(self):
        import math as _math

        base = self._split_zigzag_points(0.0, 0.0)
        angle = _math.radians(63)
        ca, sa = _math.cos(angle), _math.sin(angle)

        def rotate(point):
            return (point[0] * ca - point[1] * sa, point[0] * sa + point[1] * ca)

        points = [rotate(point) for point in reversed(base)]
        active = [stroke(0, points)]
        active.append(stroke(1, [points[0], (points[0][0] - 14.0, points[0][1])]))
        active.append(stroke(2, [points[-1], (points[-1][0] + 14.0, points[-1][1])]))
        resistors, _, _ = ve._find_resistors(active, set())
        self.assertEqual(len(resistors), 1)
        self.assertEqual(resistors[0]["subtype"], "zigzag")

    def test_ground_symbol_variants_and_false_positive_context(self):
        # Rotated stacked bars: vertical bars with horizontal stem.
        active = [
            stroke(0, [(10.0, 30.0), (10.0, 50.0)]),
            stroke(1, [(8.0, 34.0), (8.0, 46.0)]),
            stroke(2, [(6.0, 37.0), (6.0, 43.0)]),
            stroke(3, [(10.0, 40.0), (24.0, 40.0)]),
        ]
        grounds, used = ve._find_grounds(active, [])
        self.assertEqual(len(grounds), 1)
        self.assertEqual(grounds[0]["pin"], (10.0, 40.0))
        self.assertEqual(used, {0, 1, 2})

        # Triangle ground split into three edge strokes.
        active = [
            stroke(0, [(-8.0, 0.0), (8.0, 0.0)]),
            stroke(1, [(8.0, 0.0), (0.0, -10.0)]),
            stroke(2, [(0.0, -10.0), (-8.0, 0.0)]),
            stroke(3, [(0.0, 0.0), (0.0, 14.0)]),
        ]
        grounds, used = ve._find_grounds(active, [])
        self.assertEqual(len(grounds), 1)
        self.assertEqual(grounds[0]["pin"], (0.0, 0.0))
        self.assertEqual(used, {0, 1, 2})

        # Fork/chassis ground: bar + stem + three free teeth.
        active = [
            stroke(0, [(-10.0, 0.0), (10.0, 0.0)]),
            stroke(1, [(0.0, 0.0), (0.0, 14.0)]),
            stroke(2, [(-5.0, 0.0), (-5.0, -5.0)]),
            stroke(3, [(0.0, 0.0), (0.0, -5.0)]),
            stroke(4, [(5.0, 0.0), (5.0, -5.0)]),
        ]
        grounds, used = ve._find_grounds(active, [])
        self.assertEqual(len(grounds), 1)
        self.assertEqual(grounds[0]["subtype"], "fork")
        self.assertEqual(grounds[0]["pin"], (0.0, 0.0))
        self.assertEqual(used, {0, 2, 3, 4})

        # A triangle with stem plus apex connection is not a ground symbol.
        active = [
            stroke(0, [(-8.0, 0.0), (8.0, 0.0), (0.0, -10.0), (-8.0, 0.0)], closed=True),
            stroke(1, [(0.0, 0.0), (0.0, 14.0)]),
            stroke(2, [(0.0, -10.0), (0.0, -20.0)]),
        ]
        grounds, _ = ve._find_grounds(active, [])
        self.assertEqual(grounds, [])

        # Decorative closed triangle with three vertex wires is not ground.
        active = [
            stroke(0, [(-10.0, 0.0), (10.0, 0.0), (0.0, 12.0), (-10.0, 0.0)], closed=True),
            stroke(1, [(-10.0, 0.0), (-20.0, 0.0)]),
            stroke(2, [(10.0, 0.0), (20.0, 0.0)]),
            stroke(3, [(0.0, 12.0), (0.0, 22.0)]),
        ]
        grounds, _ = ve._find_grounds(active, [])
        self.assertEqual(grounds, [])

    def test_diode_variants_split_paths_and_polarity(self):
        # Horizontal diode split into three triangle edges, two bar segments
        # and segmented anodes/cathode leads.
        active = [
            stroke(0, [(0.0, -6.0), (0.0, 6.0)]),
            stroke(1, [(0.0, 6.0), (8.0, 0.0)]),
            stroke(2, [(8.0, 0.0), (0.0, -6.0)]),
            stroke(3, [(8.0, -7.0), (8.0, 0.0)]),
            stroke(4, [(8.0, 0.0), (8.0, 7.0)]),
            stroke(5, [(-14.0, 0.0), (-7.0, 0.0)]),
            stroke(6, [(-7.0, 0.0), (0.0, 0.0)]),
            stroke(7, [(8.0, 0.0), (15.0, 0.0)]),
            stroke(8, [(15.0, 0.0), (22.0, 0.0)]),
        ]
        grounds, _ = ve._find_grounds(active, [])
        self.assertEqual(grounds, [])
        diodes, used, leftovers = ve._find_diodes(active, [], [], set())
        self.assertEqual(len(diodes), 1)
        pins = {pin["name"]: tuple(pin["point"]) for pin in diodes[0]["pins"]}
        self.assertEqual(pins, {"a": (0.0, 0.0), "b": (8.0, 0.0)})
        self.assertTrue({0, 1, 2, 3, 4}.issubset(used))
        self.assertTrue(leftovers)

        # Mirrored vertical diode pointing down.
        active = [
            stroke(0, [(-6.0, 20.0), (6.0, 20.0), (0.0, 12.0), (-6.0, 20.0)], closed=True),
            stroke(1, [(-7.0, 12.0), (7.0, 12.0)]),
            stroke(2, [(0.0, 20.0), (0.0, 30.0)]),
            stroke(3, [(0.0, 12.0), (0.0, 2.0)]),
        ]
        grounds, _ = ve._find_grounds(active, [])
        self.assertEqual(grounds, [])
        diodes, _, _ = ve._find_diodes(active, [], [], set())
        self.assertEqual(len(diodes), 1)
        pins = {pin["name"]: tuple(pin["point"]) for pin in diodes[0]["pins"]}
        self.assertEqual(pins, {"a": (0.0, 20.0), "b": (0.0, 12.0)})

        # Triangle with a bar but no terminal evidence stays unclaimed.
        active = [
            stroke(0, [(0.0, -6.0), (0.0, 6.0), (8.0, 0.0), (0.0, -6.0)], closed=True),
            stroke(1, [(8.0, -7.0), (8.0, 7.0)]),
        ]
        diodes, _, _ = ve._find_diodes(active, [], [], set())
        self.assertEqual(diodes, [])

    def test_bjt_branch_paths_work_when_reversed(self):
        active = [
            stroke(0, [(0.0, -8.0), (0.0, 8.0)]),
            stroke(1, [(-10.0, 0.0), (0.0, 0.0)]),
            stroke(2, [(8.0, 15.0), (8.0, 7.0), (0.0, 4.0)]),
            stroke(3, [(8.0, -15.0), (8.0, -7.0), (0.0, -4.0)]),
        ]
        fills = [
            stroke(
                10,
                [(5.0, -7.0), (8.0, -5.0), (5.0, -3.0), (5.0, -7.0)],
                closed=True,
                filled=True,
                stroked=False,
            )
        ]
        labels = [{"id": 0, "text": "Q1", "bbox": (1.0, 0.0, 7.0, 5.0)}]
        transistors, used = ve._find_bjts(active, fills, labels, set())
        self.assertEqual(len(transistors), 1)
        self.assertEqual(transistors[0]["subtype"], "npn")
        pins = {pin["name"]: tuple(pin["point"]) for pin in transistors[0]["pins"]}
        self.assertEqual(pins, {"c": (8.0, 15.0), "b": (-10.0, 0.0), "e": (8.0, -15.0)})
        self.assertEqual(used, {0, 2, 3})

    def test_false_positive_shapes_are_rejected(self):
        # Isolated rectangles/boxes without leads on both short sides.
        isolated = self._box_edges(0.0, 0.0, 32.0, 10.0, 0)
        resistors, _, _ = ve._find_resistors(isolated, set())
        self.assertEqual(resistors, [])
        # Leads on the long sides instead of short sides are not a resistor.
        wrong_leads = self._box_edges(0.0, 0.0, 32.0, 10.0, 0)
        wrong_leads.append(stroke(4, [(16.0, 0.0), (16.0, -10.0)]))
        wrong_leads.append(stroke(5, [(16.0, 10.0), (16.0, 20.0)]))
        resistors, _, _ = ve._find_resistors(wrong_leads, set())
        self.assertEqual(resistors, [])
        # Isolated zigzag stroke without terminal leads is not a resistor.
        points = self._split_zigzag_points()
        resistors, _, _ = ve._find_resistors([stroke(0, points)], set())
        self.assertEqual(resistors, [])
        # Parallel bars without a stem are not a ground.
        bars = [
            stroke(0, [(0.0, 0.0), (20.0, 0.0)]),
            stroke(1, [(4.0, -2.0), (16.0, -2.0)]),
            stroke(2, [(7.0, -4.0), (13.0, -4.0)]),
        ]
        grounds, _ = ve._find_grounds(bars, [])
        self.assertEqual(grounds, [])

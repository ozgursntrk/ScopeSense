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

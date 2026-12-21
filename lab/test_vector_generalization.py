"""Independent generalization tests for real-world vector schematic idioms.

Covers positive and negative contrast pairs (where similar shapes carry different
electrical meanings) across rotations, reflections, scales, stroke shuffling,
and reversed path directions.  None of these tests read external PDF fixtures
or depend on N05/N10 coordinates or labels.
"""

from __future__ import annotations

import math

from django.test import SimpleTestCase

from lab import vector_engine


def _transform_pt(pt, *, scale=1.0, rot_deg=0.0, mirror_x=False, origin=(300.0, 300.0)):
    x, y = pt[0] * scale, pt[1] * scale
    if mirror_x:
        x = -x
    rad = math.radians(rot_deg)
    c, s = math.cos(rad), math.sin(rad)
    rx = c * x - s * y + origin[0]
    ry = s * x + c * y + origin[1]
    return (rx, ry)


def _circle_points(center, radius, n=32):
    cx, cy = center
    pts = []
    for i in range(n + 1):
        ang = 2.0 * math.pi * i / n
        pts.append((cx + radius * math.cos(ang), cy + radius * math.sin(ang)))
    return pts


def _bbox(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


class _GeomBuilder:
    """Minimal pure-geometry vector page builder for controlled positive/negative tests."""

    def __init__(self, *, scale=1.0, rot_deg=0.0, mirror_x=False, origin=(300.0, 300.0), reverse_strokes=False):
        self.scale = scale
        self.rot_deg = rot_deg
        self.mirror_x = mirror_x
        self.origin = origin
        self.reverse_strokes = reverse_strokes
        self.strokes = []
        self.labels = []

    def pt(self, x, y):
        return _transform_pt(
            (x, y),
            scale=self.scale,
            rot_deg=self.rot_deg,
            mirror_x=self.mirror_x,
            origin=self.origin,
        )

    def add_stroke(self, pts, *, closed=False, curved=False, filled=False, stroked=True, fill=None, width=1.0):
        tpts = [self.pt(x, y) for x, y in pts]
        if self.reverse_strokes and not closed:
            tpts = list(reversed(tpts))
        if closed and tpts and tpts[0] != tpts[-1]:
            tpts.append(tpts[0])
        self.strokes.append({
            "id": len(self.strokes),
            "points": tpts,
            "closed": closed,
            "curved": curved,
            "filled": filled,
            "stroked": stroked,
            "stroke": (0, 0, 0, 255) if stroked else None,
            "fill": fill if fill is not None else ((0, 0, 0, 255) if filled else None),
            "width": width * self.scale,
            "bbox": _bbox(tpts),
        })

    def add_wire(self, *pts):
        self.add_stroke(list(pts), closed=False, stroked=True, filled=False)

    def add_circle(self, center, radius, *, filled=False, stroked=True, fill=None):
        pts = _circle_points(center, radius)
        self.add_stroke(pts, closed=True, curved=True, filled=filled, stroked=stroked, fill=fill)

    def add_label(self, text, center, w=18.0, h=8.0):
        cx, cy = self.pt(*center)
        hw, hh = (w * self.scale) / 2.0, (h * self.scale) / 2.0
        self.labels.append({
            "text": text,
            "bbox": (cx - hw, cy - hh, cx + hw, cy + hh),
            "x": cx - hw,
            "y": cy - hh,
            "size": 8.0 * self.scale,
        })

    def add_resistor_h(self, x1, x2, y, *, label=None, value=None):
        # Zigzag resistor from (x1, y) to (x2, y)
        span = x2 - x1
        step = span / 6.0
        amp = 4.2
        pts = [(x1, y)]
        for i in range(6):
            mx = x1 + (i + 0.5) * step
            pts.append((mx, y + (amp if i % 2 == 0 else -amp)))
        pts.append((x2, y))
        self.add_stroke(pts)
        if label:
            self.add_label(label, ((x1 + x2) / 2, y + 11))
        if value:
            self.add_label(value, ((x1 + x2) / 2, y - 11))

    def add_resistor_v(self, x, y1, y2, *, label=None, value=None):
        span = y2 - y1
        step = span / 6.0
        amp = 4.2
        pts = [(x, y1)]
        for i in range(6):
            my = y1 + (i + 0.5) * step
            pts.append((x + (amp if i % 2 == 0 else -amp), my))
        pts.append((x, y2))
        self.add_stroke(pts)
        if label:
            self.add_label(label, (x + 14, (y1 + y2) / 2 + 4))
        if value:
            self.add_label(value, (x + 14, (y1 + y2) / 2 - 6))

    def add_cap_v(self, x, y_bot, y_top, *, label=None):
        ym = (y_bot + y_top) / 2.0
        gap = 3.6
        self.add_wire((x, y_bot), (x, ym - gap / 2))
        self.add_wire((x, ym + gap / 2), (x, y_top))
        self.add_wire((x - 8, ym - gap / 2), (x + 8, ym - gap / 2))
        self.add_wire((x - 8, ym + gap / 2), (x + 8, ym + gap / 2))
        if label:
            self.add_label(label, (x + 15, ym))

    def add_ground_bars(self, x, y, stem_dy=12.0):
        # Stem from (x, y + stem_dy) down to (x, y), 3 bars below y
        self.add_wire((x, y + stem_dy), (x, y))
        self.add_wire((x - 9, y), (x + 9, y))
        self.add_wire((x - 6, y - 3.5), (x + 6, y - 3.5))
        self.add_wire((x - 3, y - 7.0), (x + 3, y - 7.0))

    def add_open_triangle(self, x, y, *, pointing_up=True, stem_len=14.0, label=None):
        # Triangle base at y, apex at y +/- 7, stem extending opposite to apex
        s = 1.0 if pointing_up else -1.0
        tri = [(x - 6.5, y), (x + 6.5, y), (x, y + 7.0 * s)]
        self.add_stroke(tri, closed=True, filled=True, stroked=False, fill=(255, 255, 255, 255))
        self.add_stroke(tri, closed=True, filled=False, stroked=True)
        self.add_wire((x, y), (x, y - stem_len * s))
        if label:
            self.add_label(label, (x + 14, y + 4.0 * s))

    def add_ac_source_v(self, x, y_bot, y_top, radius=10.0, *, label=None):
        ym = (y_bot + y_top) / 2.0
        self.add_circle((x, ym), radius, filled=False, stroked=True)
        # Internal sine curve (2 smooth curved arcs)
        sine_pts = [
            (x - radius * 0.55 + radius * 1.1 * i / 12.0, ym + radius * 0.35 * math.sin(2 * math.pi * i / 12.0))
            for i in range(13)
        ]
        self.add_stroke(sine_pts, closed=False, curved=True, stroked=True)
        self.add_wire((x, y_bot), (x, ym - radius))
        self.add_wire((x, ym + radius), (x, y_top))
        if label:
            self.add_label(label, (x - 18, ym))

    def add_diode(self, p_anode, p_cathode, *, filled=True, half_w=7.5, body_len=14.0):
        # Oriented diode from p_anode toward p_cathode with collinear leads at ANY angle
        dx = p_cathode[0] - p_anode[0]
        dy = p_cathode[1] - p_anode[1]
        total = math.hypot(dx, dy)
        ux, uy = dx / total, dy / total
        nx, ny = -uy, ux
        mid = ((p_anode[0] + p_cathode[0]) / 2.0, (p_anode[1] + p_cathode[1]) / 2.0)
        base = (mid[0] - ux * body_len / 2.0, mid[1] - uy * body_len / 2.0)
        apex = (mid[0] + ux * body_len / 2.0, mid[1] + uy * body_len / 2.0)
        tri = [
            (base[0] + nx * half_w, base[1] + ny * half_w),
            (base[0] - nx * half_w, base[1] - ny * half_w),
            apex,
        ]
        if filled:
            self.add_stroke(tri, closed=True, filled=True, stroked=False, fill=(0, 0, 0, 255))
        self.add_stroke(tri, closed=True, filled=False, stroked=True)
        # Cathode bar perpendicular to axis at apex
        self.add_wire(
            (apex[0] + nx * half_w, apex[1] + ny * half_w),
            (apex[0] - nx * half_w, apex[1] - ny * half_w),
        )
        # Leads
        self.add_wire(p_anode, base)
        self.add_wire(apex, p_cathode)

    def add_broken_channel_mosfet(
        self,
        cx,
        cy,
        *,
        is_pmos=False,
        tie_bulk_to_source=True,
        l_gate=True,
        gate_gap=1.6,
        label=None,
    ):
        """Draw IEEE 3-segment broken-channel enhancement MOSFET centered around (cx, cy).

        Returns local coords dict: {'g': ..., 'd': ..., 's': ..., 'b': ...}.
        Gate bar at x = cx - gate_gap, 3 channel islands at x = cx,
        Drain lead up from top island, Source lead down from bottom island.
        """
        ch_x = cx
        gx = cx - gate_gap
        # 3 collinear short channel bars: top (drain), middle (bulk), bottom (source)
        y_d, y_b, y_s = cy + 6.0, cy, cy - 6.0
        for yc in (y_d, y_b, y_s):
            self.add_wire((ch_x, yc - 1.8), (ch_x, yc + 1.8))
        # Gate bar + gate lead
        g_pin = (cx - 16.0, y_s if l_gate else cy)
        if l_gate:
            self.add_wire(g_pin, (gx, y_s), (gx, y_d))
        else:
            self.add_wire((gx, y_s), (gx, y_d))
            self.add_wire(g_pin, (gx, cy))
        # Drain & Source L-leads
        out_x = cx + 7.5
        d_pin = (out_x, cy + 16.0)
        s_pin = (out_x, cy - 16.0)
        self.add_wire((ch_x, y_d), (out_x, y_d), d_pin)
        self.add_wire((ch_x, y_s), (out_x, y_s), s_pin)
        # Bulk lead
        if tie_bulk_to_source:
            self.add_wire((out_x, y_s), (out_x, y_b), (ch_x, y_b))
            b_pin = s_pin
        else:
            b_pin = (cx + 16.0, y_b)
            self.add_wire((ch_x, y_b), b_pin)
        # Bulk arrow: NMOS points TOWARD channel (left), PMOS points AWAY (right)
        if not is_pmos:
            tri = [(ch_x + 5.8, y_b - 1.6), (ch_x + 2.6, y_b), (ch_x + 5.8, y_b + 1.6)]
        else:
            tri = [(ch_x + 2.6, y_b - 1.6), (ch_x + 5.8, y_b), (ch_x + 2.6, y_b + 1.6)]
        self.add_stroke(tri, closed=True, filled=True, stroked=False, fill=(0, 0, 0, 255))
        self.add_stroke(tri, closed=True, filled=False, stroked=True)
        if label:
            self.add_label(label, (cx - 14.0, cy + 12.0))
        return {"g": g_pin, "d": d_pin, "s": s_pin, "b": b_pin}

    def add_annotation_arrow(self, start, tip, *, elbow=None):
        """Draw a detached narrow measurement arrow (e.g., Vout ↑ or Rin ↳)."""
        pts = [start, elbow, tip] if elbow is not None else [start, tip]
        prev = pts[-2]
        dx, dy = tip[0] - prev[0], tip[1] - prev[1]
        dist = math.hypot(dx, dy)
        ux, uy = dx / dist, dy / dist
        nx, ny = -uy, ux
        # Skinny acute filled arrowhead: height=9.0, base=6.0 -> ratio=1.5
        base = (tip[0] - ux * 9.0, tip[1] - uy * 9.0)
        self.add_wire(*pts[:-1], base)
        tri = [
            (base[0] + nx * 3.0, base[1] + ny * 3.0),
            tip,
            (base[0] - nx * 3.0, base[1] - ny * 3.0),
        ]
        self.add_stroke(tri, closed=True, filled=True, stroked=False, fill=(0, 0, 0, 255))

    def build(self):
        return {
            "width": 612.0,
            "height": 792.0,
            "strokes": list(self.strokes),
            "labels": list(self.labels),
            "images": [],
        }


def _trace_single(builder, *, shuffle=False):
    geom = builder.build()
    if shuffle:
        geom["strokes"] = list(reversed(geom["strokes"]))
        for i, s in enumerate(geom["strokes"]):
            s["id"] = i
    traced, _ = vector_engine.trace_geometry(geom, 1)
    return traced


def _pin_map(graph):
    return {
        c["id"]: {p["name"]: p["net"] for p in c["pins"]}
        for c in graph["components"]
    }


class VectorGeneralizationTests(SimpleTestCase):
    """Independent positive/negative contrast pairs targeting real vector CAD idioms."""

    def test_inline_node_circle_bridges_wire_but_open_gap_and_twin_terminals_stay_open(self):
        # POSITIVE: AC source + resistor loop with a small inline terminal circle (r=1.8)
        # creating a 6.4 pt gap mid-wire on top and bottom rails (tested across transforms).
        for rot, scale, rev in [(0, 1.0, False), (90, 0.85, True), (180, 1.25, False)]:
            with self.subTest(case="inline_circle", rot=rot, scale=scale, rev=rev):
                b = _GeomBuilder(scale=scale, rot_deg=rot, reverse_strokes=rev)
                b.add_ac_source_v(0, 0, 60)
                # Top rail split by inline circle at (45, 60): ends at 41.8 and 48.2 (gap 6.4 pt)
                b.add_wire((0, 60), (41.8, 60))
                b.add_circle((45, 60), 1.8, filled=True, stroked=True)
                b.add_wire((48.2, 60), (100, 60))
                # Resistor on right
                b.add_resistor_v(100, 0, 60, label="R1", value="2.2k")
                # Bottom rail continuous + ground
                b.add_wire((0, 0), (100, 0))
                b.add_ground_bars(100, -12, stem_dy=12)
                traced = _trace_single(b, shuffle=rev)
                self.assertEqual(len(traced), 1)
                g = traced[0]["graph"]
                by_kind = {c["kind"]: c for c in g["components"]}
                self.assertEqual(set(by_kind), {"V", "R"})
                v_nets = {p["net"] for p in by_kind["V"]["pins"]}
                r_nets = {p["net"] for p in by_kind["R"]["pins"]}
                self.assertEqual(v_nets, r_nets)
                self.assertIn("0", v_nets)

        # NEGATIVE A: Identical 6.4 pt gap with NO circle (intentional open switch/break)
        b_open = _GeomBuilder()
        b_open.add_ac_source_v(0, 0, 60)
        b_open.add_wire((0, 60), (41.8, 60))
        b_open.add_wire((48.2, 60), (100, 60))
        b_open.add_resistor_v(100, 0, 60, label="R1", value="2.2k")
        b_open.add_wire((0, 0), (100, 0))
        b_open.add_ground_bars(100, -12, stem_dy=12)
        g_open = _trace_single(b_open)[0]["graph"]
        v_top = next(p["net"] for c in g_open["components"] if c["kind"] == "V" for p in c["pins"] if p["net"] != "0")
        r_top = next(p["net"] for c in g_open["components"] if c["kind"] == "R" for p in c["pins"] if p["net"] != "0")
        self.assertNotEqual(v_top, r_top, "Bare 6.4pt open gap must NEVER be bridged")

        # NEGATIVE B: Two SEPARATE terminal circles facing each other across 6.4 pt gap
        b_twin = _GeomBuilder()
        b_twin.add_ac_source_v(0, 0, 60)
        b_twin.add_wire((0, 60), (40.5, 60))
        b_twin.add_circle((41.8, 60), 1.5, filled=False, stroked=True)
        b_twin.add_circle((48.2, 60), 1.5, filled=False, stroked=True)
        b_twin.add_wire((49.5, 60), (100, 60))
        b_twin.add_resistor_v(100, 0, 60, label="R1", value="2.2k")
        b_twin.add_wire((0, 0), (100, 0))
        b_twin.add_ground_bars(100, -12, stem_dy=12)
        g_twin = _trace_single(b_twin)[0]["graph"]
        v_top2 = next(p["net"] for c in g_twin["components"] if c["kind"] == "V" for p in c["pins"] if p["net"] != "0")
        r_top2 = next(p["net"] for c in g_twin["components"] if c["kind"] == "R" for p in c["pins"] if p["net"] != "0")
        self.assertNotEqual(v_top2, r_top2, "Two distinct open terminal circles must stay open")

    def test_diagonal_diode_bridge_with_thick_vertex_dots_and_undotted_crossing(self):
        # POSITIVE: 45-degree diamond diode bridge driven by floating AC source;
        # diagonal leads stop 1.6 pt inside r=2.6 pt filled vertex dots;
        # ground return crosses bottom AC wire at 90 deg WITHOUT a dot.
        for rot, mirror, rev in [(0, False, False), (90, False, True), (0, True, True)]:
            with self.subTest(rot=rot, mirror=mirror, rev=rev):
                b = _GeomBuilder(rot_deg=rot, mirror_x=mirror, reverse_strokes=rev)
                # Floating AC source on left
                b.add_ac_source_v(-90, -20, 20)
                b.add_wire((-90, 20), (-90, 65), (0, 65), (0, 50))
                b.add_wire((-90, -20), (-90, -65), (0, -65), (0, -50))
                # Diamond vertices: L=(-50,0), T=(0,50), R=(50,0), B=(0,-50)
                # Diagonal diode leads stop 1.4 pt short of exact vertex center (inside r=2.6 dot)
                b.add_diode((-48.8, 1.2), (-1.2, 48.8))    # L -> T
                b.add_diode((1.2, 48.8), (48.8, 1.2))      # T -> R
                b.add_diode((-48.8, -1.2), (-1.2, -48.8))  # L -> B
                b.add_diode((1.2, -48.8), (48.8, -1.2))    # B -> R
                for vx, vy in [(-50, 0), (0, 50), (50, 0), (0, -50)]:
                    b.add_circle((vx, vy), 2.6, filled=True, stroked=True)
                # Left vertex drops down CROSSING y=-65 wire WITHOUT a dot, then goes right to ground
                b.add_wire((-50, 0), (-64, 0), (-64, -82), (95, -82))
                b.add_ground_bars(80, -94, stem_dy=12)
                # Right vertex goes right to load resistor to ground
                b.add_wire((50, 0), (95, 0))
                b.add_resistor_v(95, -82, 0, label="RL", value="1k")

                traced = _trace_single(b, shuffle=rev)
                self.assertEqual(len(traced), 1)
                g = traced[0]["graph"]
                diodes = [c for c in g["components"] if c["kind"] == "D"]
                self.assertEqual(len(diodes), 4)
                v_src = next(c for c in g["components"] if c["kind"] == "V")
                r_load = next(c for c in g["components"] if c["kind"] == "R")
                v_nets = {p["net"] for p in v_src["pins"]}
                # Floating AC source MUST NOT short to ground at the undotted crossing!
                self.assertNotIn("0", v_nets)
                self.assertEqual(len(v_nets), 2)
                # Exactly 2 diodes have anode on ground '0', 2 have cathode on RL's output net
                out_net = next(p["net"] for p in r_load["pins"] if p["net"] != "0")
                anodes = [next(p["net"] for p in d["pins"] if p["name"] == "a") for d in diodes]
                cathodes = [next(p["net"] for p in d["pins"] if p["name"] == "b") for d in diodes]
                self.assertEqual(anodes.count("0"), 2)
                self.assertEqual(cathodes.count(out_net), 2)
                self.assertEqual(set(anodes) - {"0"}, v_nets)
                self.assertEqual(set(cathodes) - {out_net}, v_nets)

    def test_broken_channel_mosfet_nmos_pmos_and_four_terminal_across_transforms(self):
        # POSITIVE A & B: 3-segment broken-channel NMOS vs PMOS (differing ONLY in arrow direction!)
        for is_pmos, rot, mirror, scale in [
            (False, 0, False, 1.0),
            (False, 90, False, 0.85),
            (False, 0, True, 1.2),
            (True, 0, False, 1.0),
            (True, 180, False, 0.9),
        ]:
            with self.subTest(is_pmos=is_pmos, rot=rot, mirror=mirror, scale=scale):
                b = _GeomBuilder(scale=scale, rot_deg=rot, mirror_x=mirror, reverse_strokes=is_pmos)
                pins = b.add_broken_channel_mosfet(0, 0, is_pmos=is_pmos, tie_bulk_to_source=True, l_gate=True, gate_gap=1.6)
                # Wire gate to AC source, drain to resistor+VDD, source to ground
                gx, gy = pins["g"]
                dx, dy = pins["d"]
                sx, sy = pins["s"]
                b.add_wire((gx - 30, gy), (gx, gy))
                b.add_ac_source_v(gx - 30, gy - 45, gy)
                b.add_ground_bars(gx - 30, gy - 57, stem_dy=12)
                b.add_resistor_v(dx, dy, dy + 35, label="R1", value="4.7k")
                b.add_open_triangle(dx, dy + 50, pointing_up=True, stem_len=15, label="VDD")
                b.add_ground_bars(sx, sy - 12, stem_dy=12)

                traced = _trace_single(b, shuffle=mirror)
                self.assertEqual(len(traced), 1)
                g = traced[0]["graph"]
                mos = [c for c in g["components"] if c["kind"] == "M"]
                self.assertEqual(len(mos), 1, f"Broken-channel MOSFET missed (is_pmos={is_pmos})")
                m = mos[0]
                self.assertEqual(m.get("model"), "MP" if is_pmos else "MN")
                mp = {p["name"]: p["net"] for p in m["pins"]}
                # Drain, gate, source MUST be three distinct nets (no internal short!)
                self.assertEqual(len({mp["d"], mp["g"], mp["s"]}), 3)
                self.assertEqual(mp["s"], "0")
                self.assertEqual(mp["b"], mp["s"])
                # VDD open triangle MUST NOT ground the resistor!
                r1 = next(c for c in g["components"] if c["kind"] == "R")
                r_nets = {p["net"] for p in r1["pins"]}
                self.assertIn("vdd", r_nets)
                self.assertIn(mp["d"], r_nets)
                self.assertNotIn("0", r_nets)

        # POSITIVE C: 4-terminal broken-channel NMOS with untied bulk connected to separate bias rail
        b4 = _GeomBuilder()
        pins4 = b4.add_broken_channel_mosfet(0, 0, is_pmos=False, tie_bulk_to_source=False, l_gate=True)
        gx, gy = pins4["g"]
        dx, dy = pins4["d"]
        sx, sy = pins4["s"]
        bx, by = pins4["b"]
        b4.add_ac_source_v(gx - 25, gy - 40, gy)
        b4.add_wire((gx - 25, gy), (gx, gy))
        b4.add_ground_bars(gx - 25, gy - 52, stem_dy=12)
        b4.add_resistor_v(dx, dy, dy + 32, label="RD", value="2k")
        b4.add_open_triangle(dx, dy + 46, pointing_up=True, stem_len=14, label="VDD")
        b4.add_resistor_v(sx, sy - 32, sy, label="RS", value="500")
        b4.add_ground_bars(sx, sy - 44, stem_dy=12)
        b4.add_wire((bx, by), (bx + 20, by))
        b4.add_ground_bars(bx + 20, by - 12, stem_dy=12)
        g4 = _trace_single(b4)[0]["graph"]
        m4 = next(c for c in g4["components"] if c["kind"] == "M")
        mp4 = {p["name"]: p["net"] for p in m4["pins"]}
        self.assertEqual(mp4["b"], "0")
        self.assertNotEqual(mp4["s"], "0")

    def test_supply_triangle_and_measurement_arrows_not_misclassified_as_ground(self):
        # Circuit with: open-triangle VDD supply, detached narrow measurement arrows
        # (Vin ↑, Vout ↑, Rin ↳), real bar grounds, AND a real unlabeled open-triangle ground!
        b = _GeomBuilder()
        b.add_ac_source_v(0, 0, 40)
        b.add_open_triangle(0, -14, pointing_up=False, stem_len=14)  # unlabeled open-triangle ground!
        b.add_wire((0, 40), (0, 60), (20, 60))
        b.add_resistor_h(20, 60, 60, label="R1", value="1k")
        b.add_wire((60, 60), (95, 60))
        b.add_resistor_v(95, 60, 100, label="R2", value="2k")
        b.add_open_triangle(95, 114, pointing_up=True, stem_len=14, label="VCC")
        b.add_resistor_v(95, 0, 60, label="R3", value="3k")
        b.add_ground_bars(95, -12, stem_dy=12)
        # Add 3 floating measurement annotation arrows that MUST NOT become ground!
        b.add_annotation_arrow((10, 68), (10, 92))                      # Vin ↑
        b.add_annotation_arrow((115, 68), (115, 92))                    # Vout ↑
        b.add_annotation_arrow((-24, 52), (-10, 32), elbow=(-24, 32))   # Rin ↳

        traced = _trace_single(b)
        self.assertEqual(len(traced), 1)
        g = traced[0]["graph"]
        # Ground symbols should ONLY be the 2 real grounds (bar + unlabeled triangle), NOT VCC or arrows!
        ground_juncs = [j for j in g["junctions"] if j.get("kind") == "ground-symbol"]
        self.assertEqual(len(ground_juncs), 2)
        by_id = {c["id"]: {p["net"] for p in c["pins"]} for c in g["components"]}
        self.assertIn("vcc", by_id["R2"])
        self.assertNotIn("0", by_id["R2"])
        # Unmarked AC source grounded at bottom must canonicalize to a=signal, b=0
        v1 = next(c for c in g["components"] if c["kind"] == "V" and not c.get("inferred"))
        vp = {p["name"]: p["net"] for p in v1["pins"]}
        self.assertEqual(vp["b"], "0")
        self.assertNotEqual(vp["a"], "0")

    def test_t_overshoot_connects_while_true_crossing_stays_disconnected_and_tilted_wire_connects(self):
        # POSITIVE A: Vertical shunt capacitor lead overshoots horizontal signal wire by 0.9 pt
        # POSITIVE B: Slightly tilted (3.7 deg) connecting wire joins capacitor bottom to ground stem
        # NEGATIVE: Another vertical wire crosses the horizontal wire with 15 pt overhang on both sides (NO dot)
        b = _GeomBuilder()
        b.add_ac_source_v(0, 0, 60)
        b.add_ground_bars(0, -12, stem_dy=12)
        b.add_resistor_h(0, 40, 60, label="R1", value="1k")
        # Horizontal signal bus at y=60 from x=40 to x=120
        b.add_wire((40, 60), (120, 60))
        # Shunt capacitor at x=75 whose top lead overshoots y=60 by 0.9 pt (ends at 60.9)
        b.add_cap_v(75, 22, 46, label="C1")
        b.add_wire((75, 46), (75, 60.9))
        # Slightly tilted (dx=0.8, dy=12.0 -> 3.8 deg) wire from C1 bottom (75, 22) to ground stem (75.8, 10)
        b.add_wire((75, 22), (75.8, 10))
        b.add_ground_bars(75.8, -2, stem_dy=12)
        # Load resistor at x=120 to ground
        b.add_resistor_v(120, 0, 60, label="R2", value="2k")
        b.add_ground_bars(120, -12, stem_dy=12)
        # Separate circuit branch crossing y=60 at x=98 with 18 pt overhang above & below (NO dot!)
        b.add_resistor_v(98, 78, 110, label="R3", value="5k")
        b.add_wire((98, 42), (98, 78))
        b.add_ground_bars(98, 30, stem_dy=12)

        traced = _trace_single(b)
        self.assertEqual(len(traced), 1)
        g = traced[0]["graph"]
        by_id = {c["id"]: {p["net"] for p in c["pins"]} for c in g["components"]}
        out_net = next(n for n in by_id["R2"] if n != "0")
        # C1 MUST connect to out_net (via 0.9 pt T-overshoot) AND to ground '0' (via 3.8 deg tilted wire)
        self.assertEqual(by_id["C1"], {out_net, "0"})
        # R3 crosses y=60 without a dot (18 pt overhang both sides) -> MUST NOT merge into out_net!
        self.assertNotIn(out_net, by_id["R3"])

    def test_adversarial_tight_parallel_bus_near_dot_and_dot_between_same_component_pins(self):
        # ADVERSARIAL A: Unrelated parallel wire passing 0.3 pt OUTSIDE a r=2.5 filled dot rim
        # (center at (50, 60), rim at y=62.5, parallel wire at y=62.8 -> MUST NOT merge!)
        b = _GeomBuilder()
        b.add_ac_source_v(0, 0, 60)
        b.add_ground_bars(0, -12, stem_dy=12)
        b.add_wire((0, 60), (100, 60))
        b.add_circle((50, 60), 2.5, filled=True, stroked=True)
        b.add_resistor_v(50, 0, 58.6, label="R1", value="1k")  # ends inside dot at y=58.6
        b.add_ground_bars(50, -12, stem_dy=12)
        b.add_resistor_v(100, 0, 60, label="R2", value="2k")
        b.add_ground_bars(100, -12, stem_dy=12)
        # Separate parallel bus passing at y=62.8 (0.3 pt outside the r=2.5 dot rim!)
        b.add_resistor_v(20, 62.8, 98, label="R3", value="3k")
        b.add_wire((20, 62.8), (85, 62.8))
        b.add_resistor_v(85, 62.8, 98, label="R4", value="4k")
        b.add_ground_bars(20, 110, stem_dy=-12)  # tie top of R3 to ground? Wait: use open triangle at top
        # Cleanly ground top of R3 and connect R4 top to VCC so the upper bus is a separate valid net
        b.strokes = b.strokes[:-4]  # undo negative stem_dy ground bars
        b.add_open_triangle(20, 112, pointing_up=True, stem_len=14, label="VCC")
        b.add_open_triangle(85, 112, pointing_up=True, stem_len=14, label="VDD")
        # ADVERSARIAL B: Decorative small circle sitting right between C1's two plates (must NEVER short C1!)
        b.add_cap_v(130, 0, 60, label="C1")
        b.add_wire((100, 60), (130, 60))
        b.add_ground_bars(130, -12, stem_dy=12)
        b.add_circle((130, 30), 2.0, filled=True, stroked=True)

        traced = _trace_single(b)
        self.assertEqual(len(traced), 1)
        g = traced[0]["graph"]
        by_id = {c["id"]: {p["net"] for p in c["pins"]} for c in g["components"]}
        sig_net = next(n for n in by_id["R2"] if n != "0")
        # R1 must connect to sig_net via the dot
        self.assertEqual(by_id["R1"], {sig_net, "0"})
        # R3/R4 parallel bus at y=62.8 (0.3 pt outside dot) MUST NOT merge into sig_net!
        self.assertNotIn(sig_net, by_id["R3"], "Parallel wire outside dot rim must never merge")
        self.assertNotIn(sig_net, by_id["R4"], "Parallel wire outside dot rim must never merge")
        # C1 MUST NOT be shorted across its own plates by the dot between them!
        c1_pins = [p["net"] for c in g["components"] if c["id"] == "C1" for p in c["pins"]]
        self.assertNotEqual(c1_pins[0], c1_pins[1], "Node circle must never short two pins of same component")

    def test_adversarial_t_overshoot_boundary_and_mitered_l_corner(self):
        # ADVERSARIAL A: Near-miss crossing with 2.3 pt overhang -> MUST STAY DISCONNECTED!
        # ADVERSARIAL B: Mitered L-corner with 0.8 pt overshoot on BOTH arms -> MUST CONNECT!
        b = _GeomBuilder()
        b.add_ac_source_v(0, 0, 60)
        b.add_ground_bars(0, -12, stem_dy=12)
        # Mitered L-corner at (0, 60): vertical overshoots to 60.8, horizontal overshoots left to -0.8
        b.add_wire((0, 60), (0, 60.8))
        b.add_wire((-0.8, 60), (110, 60))
        b.add_resistor_v(110, 0, 60, label="R1", value="1k")
        b.add_ground_bars(110, -12, stem_dy=12)
        # Near-miss branch crossing y=60 at x=55 with 2.3 pt overhang (> 1.6 pt threshold -> stay OPEN!)
        b.add_resistor_v(55, 10, 48, label="R2", value="2k")
        b.add_wire((55, 48), (55, 62.3))
        b.add_ground_bars(55, -2, stem_dy=12)

        traced = _trace_single(b)
        self.assertEqual(len(traced), 1)
        g = traced[0]["graph"]
        by_id = {c["id"]: {p["net"] for p in c["pins"]} for c in g["components"]}
        sig_net = next(n for n in by_id["R1"] if n != "0")
        v1 = next(c for c in g["components"] if c["kind"] == "V")
        self.assertEqual({p["net"] for p in v1["pins"]}, {sig_net, "0"})
        self.assertNotIn(sig_net, by_id["R2"], "2.3 pt crossing overhang must NOT connect as T-overshoot")

    def test_adversarial_open_triangle_gnd_vs_vdd_conflict_and_broad_filled_ground(self):
        # ADVERSARIAL A: Open triangle with GND label closer than VDD -> stays GROUND!
        # ADVERSARIAL B: Broad filled black ground triangle (height/base = 0.77 <= 1.15) -> GROUND!
        # ADVERSARIAL C: Attached narrow measurement arrow (tail wired to output + Vout label) -> NOT ground, keeps out!
        b = _GeomBuilder()
        b.add_ac_source_v(0, 0, 50)
        # Broad filled black ground triangle at (0, -14): base=13, height=10 -> ratio=0.77
        tri_gnd = [(-6.5, -14), (6.5, -14), (0, -24)]
        b.add_stroke(tri_gnd, closed=True, filled=True, stroked=False, fill=(0, 0, 0, 255))
        b.add_wire((0, 0), (0, -14))
        b.add_resistor_h(0, 50, 50, label="R1", value="1k")
        b.add_wire((50, 50), (95, 50))
        b.add_resistor_v(95, 0, 50, label="R2", value="2k")
        # Open triangle pointing UP (180-deg rotated!) with GND closer (4 pt) than VDD (14 pt) -> MUST BE GROUND!
        b.add_open_triangle(95, -14, pointing_up=False, stem_len=14, label="GND")
        b.add_label("VDD", (118, -18))
        # Attached narrow arrow branching off (95, 50) upward to Vout label (tail TOUCHES wire!)
        b.add_annotation_arrow((95, 50), (95, 76))
        b.add_label("Vout", (95, 83))

        traced = _trace_single(b)
        self.assertEqual(len(traced), 1)
        g = traced[0]["graph"]
        by_id = {c["id"]: {p["net"] for p in c["pins"]} for c in g["components"]}
        # Both grounds recognized (broad filled + GND-labeled open triangle); narrow Vout arrow NOT ground!
        ground_juncs = [j for j in g["junctions"] if j.get("kind") == "ground-symbol"]
        self.assertEqual(len(ground_juncs), 2)
        self.assertIn("0", by_id["R2"])
        self.assertIn("out", by_id["R2"])
        self.assertNotIn("vdd", by_id["R2"])

    def test_adversarial_mosfet_long_merged_leads_mid_gate_tap_and_four_dash_decoy(self):
        # ADVERSARIAL A: Broken-channel NMOS with:
        #   - a 3-pt L-gate arm whose MIDPOINT is T-tapped by an external bias resistor RG,
        #   - a 4-pt 110 pt merged drain routing polyline reaching a remote load resistor RD!
        # ADVERSARIAL B: Decorative 4-dash line next to a parallel bar + triangle (MUST NOT create a 2nd MOSFET!)
        b = _GeomBuilder()
        # Draw broken-channel NMOS manually with custom merged drain route
        cx = 0.0
        for yc in (6.0, 0.0, -6.0):
            b.add_wire((cx, yc - 1.8), (cx, yc + 1.8))
        # L-gate arm extending left to (-26, -6); RG T-taps its midpoint at (-14, -6)!
        b.add_wire((-26.0, -6.0), (-1.7, -6.0), (-1.7, 6.0))
        b.add_ac_source_v(-26.0, -46.0, -6.0)
        b.add_ground_bars(-26.0, -58.0, stem_dy=12.0)
        b.add_resistor_v(-14.0, -46.0, -6.0, label="RG", value="100k")
        b.add_ground_bars(-14.0, -58.0, stem_dy=12.0)
        # 4-pt merged drain routing stroke: channel -> (7.5, 6) -> (7.5, 45) -> (95, 45)
        b.add_wire((0.0, 6.0), (7.5, 6.0), (7.5, 45.0), (95.0, 45.0))
        b.add_resistor_v(95.0, 45.0, 82.0, label="RD", value="2k")
        b.add_open_triangle(95.0, 96.0, pointing_up=True, stem_len=14.0, label="VDD")
        # Source + tied bulk
        b.add_wire((0.0, -6.0), (7.5, -6.0), (7.5, -22.0))
        b.add_wire((7.5, -6.0), (7.5, 0.0), (0.0, 0.0))
        b.add_ground_bars(7.5, -34.0, stem_dy=12.0)
        tri = [(5.8, -1.6), (2.4, 0.0), (5.8, 1.6)]
        b.add_stroke(tri, closed=True, filled=True, stroked=False, fill=(0, 0, 0, 255))
        b.add_stroke(tri, closed=True, filled=False, stroked=True)
        # Decorative 4-dash decoy beside a parallel bar and small triangle (must NOT produce a 2nd MOSFET!)
        for k in range(4):
            yk = -50.0 + k * 5.8
            b.add_wire((50.0, yk), (50.0, yk + 3.5))
        b.add_wire((48.3, -50.0), (48.3, -29.0))
        b.add_wire((36.0, -50.0), (48.3, -50.0))
        decoy_tri = [(55.8, -44.0), (52.4, -42.4), (55.8, -40.8)]
        b.add_stroke(decoy_tri, closed=True, filled=True, stroked=False, fill=(0, 0, 0, 255))

        traced = _trace_single(b)
        self.assertEqual(len(traced), 1)
        g = traced[0]["graph"]
        mos = [c for c in g["components"] if c["kind"] == "M"]
        self.assertEqual(len(mos), 1, "4-dash decorative pattern must NOT hallucinate a second MOSFET")
        mp = {p["name"]: p["net"] for p in mos[0]["pins"]}
        by_id = {c["id"]: {p["net"] for p in c["pins"]} for c in g["components"]}
        # RG tapped at midpoint of L-gate arm MUST share M1's gate net!
        self.assertEqual(by_id["RG"], {mp["g"], "0"})
        # Remote RD at end of 110pt merged drain polyline MUST share M1's drain net!
        self.assertEqual(by_id["RD"], {mp["d"], "vdd"})
        self.assertEqual(mp["s"], "0")

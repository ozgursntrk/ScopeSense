"""Professional connected SVG schematic renderer for general analog circuits.

Handles circuits beyond the narrow catalog templates and passive ladders:
- Extended single-stage BJT (CE with CO/RL, Common Collector / emitter follower, Common Base, PNP)
- Single-stage MOSFET (Common Source, Common Drain, NMOS/PMOS)
- Operational amplifier & active filter circuits (ideal E or EGAIN/RP/CP/EBUF macro)
- General multi-stage, differential, diode, oscillator and feedback circuits with real symbols
  (never plain rectangles) and explicit node/bus routing.

Every rendered component carries `data-element` and `data-nodes` attributes matching the parsed
SPICE netlist so tests can verify schematic-to-netlist consistency automatically.
"""

from collections import defaultdict, deque
from html import escape
from math import atan2, degrees, hypot

from .spice import scalar

INK = "#15364b"
TEAL = "#00796d"
ACCENT = "#a24b19"
RAIL = "#34657f"
BG_SYM = "#f4fafb"


class Canvas:
    def __init__(self, width=880, height=500):
        self.width = width
        self.height = height
        self.parts = []
        self.boxes = []
        self.labels = []
        self.local = False

    def put(self, s):
        if s.startswith('<g ') and 'transform=' in s:
            self.local = True
        elif s == '</g>':
            self.local = False
        self.parts.append(s)

    def wire(self, *points, color=INK, width=None):
        if not self.local:
            for (x, y), (u, v) in zip(points, points[1:]):
                self.boxes.append((min(x,u)-2, min(y,v)-2, max(x,u)+2, max(y,v)+2))
        pts = " ".join(f"{x:g},{y:g}" for x, y in points)
        extra = ""
        if color != INK:
            extra += f' stroke="{color}"'
        if width is not None:
            extra += f' stroke-width="{width:g}"'
        self.put(f'<polyline points="{pts}"{extra}/>')

    def dot(self, x, y, color=TEAL):
        self.put(f'<circle cx="{x:g}" cy="{y:g}" r="3.8" fill="{color}" stroke="none"/>')

    def text(self, x, y, s, anchor="middle", color=INK, size=14, weight="normal"):
        size = max(16, size + 3)
        self.labels.append((x,y,str(s),anchor,color,size,weight))

    def _label(self, x, y, s, anchor, color, size, weight):
        w = f' font-weight="{weight}"' if weight != "normal" else ""
        self.put(
            f'<text x="{x:g}" y="{y:g}" fill="{color}" stroke="none" text-anchor="{anchor}" '
            f'font-family="Arial" font-size="{size}"{w}>{escape(str(s))}</text>'
        )

    def node_label(self, x, y, name, dx=8, dy=-9, anchor="start"):
        self.dot(x, y)
        self.text(x + dx, y + dy, name, anchor, color=TEAL, size=13, weight="bold")

    def ground(self, x, y):
        self.wire((x, y), (x, y + 10))
        for i in range(3):
            a = 12 - 4 * i
            self.wire((x - a, y + 10 + i * 4.5), (x + a, y + 10 + i * 4.5))

    def two_pin(self, name, nodes, val, x1, y1, x2, y2, *, side=1, ac_source=False):
        """Draw a 2-terminal element (R, C, L, D, V, I) from nodes[0] at (x1,y1) to nodes[1] at (x2,y2)."""
        d = hypot(x2 - x1, y2 - y1) / 2
        u, v = (x1 + x2) / 2, (y1 + y2) / 2
        horizontal = abs(x1-x2) > abs(y1-y2)
        self.boxes.append((min(x1,x2)-2,min(y1,y2)-2,max(x1,x2)+2,max(y1,y2)+2))
        w, h = (24,21) if horizontal else (21,24)
        self.boxes.append((u-w,v-h,u+w,v+h))
        ang = degrees(atan2(y2 - y1, x2 - x1))
        k = name[0]
        lead = {"V": 20, "I": 20, "R": 24, "C": 5, "L": 24, "D": 12}.get(k, 20)
        self.put(
            f'<g data-element="{escape(name)}" data-nodes="{escape(" ".join(nodes))}" '
            f'transform="translate({u:g} {v:g}) rotate({ang:g})">'
        )
        if d > lead:
            self.wire((-d, 0), (-lead, 0))
            self.wire((lead, 0), (d, 0))
        if k == "R":
            self.wire((-24, 0), (-19, -8), (-11, 8), (-4, -8), (4, 8), (11, -8), (19, 8), (24, 0))
        elif k == "C":
            self.wire((-5, -14), (-5, 14))
            self.wire((5, -14), (5, 14))
        elif k == "L":
            self.put(
                '<path d="M -24 0 a 6 6 0 0 1 12 0 a 6 6 0 0 1 12 0 a 6 6 0 0 1 12 0 a 6 6 0 0 1 12 0"/>'
            )
        elif k == "D":
            self.put(f'<path d="M-12 -11 L12 0 L-12 11 Z" fill="{INK}"/>')
            self.wire((12, -12), (12, 12))
        elif k == "V":
            self.put(f'<circle r="20" fill="{BG_SYM}"/>')
            if ac_source:
                self.put(f'<path d="M -12 0 Q -6 -13 0 0 T 12 0" stroke="{TEAL}"/>')
            else:
                # + near nodes[0] (-x), - near nodes[1] (+x)
                self.wire((-11, 0), (-5, 0))
                self.wire((-8, -3.5), (-8, 3.5))
                self.wire((6, -3.5), (6, 3.5))
        elif k == "I":
            self.put(f'<circle r="20" fill="{BG_SYM}"/>')
            self.wire((-10, 0), (8, 0))
            self.put(f'<path d="M 3 -5 L 11 0 L 3 5 Z" fill="{INK}"/>')
        self.put("</g>")

        disp_val = f"{val} V" if (k == "V" and not ac_source) else val
        if abs(x1 - x2) < 1:
            anchor = "start" if side > 0 else "end"
            self.text(x1 + side * 25, v - 3, name, anchor, INK, 13, "bold")
            self.text(x1 + side * 25, v + 16, disp_val, anchor, ACCENT, 12)
        else:
            self.text(u, min(y1, y2) + (-18 if side > 0 else 30), f"{name}  {disp_val}", "middle", ACCENT, 13)

    def bjt(self, name, nodes, model, x, y, *, mirror=False, invert=False):
        """Draw NPN/PNP BJT centered at (x, y). Pins: C=(x,y-48), B=(x-70*s,y), E=(x,y+48)."""
        self.boxes.append((x-35 if mirror else x-70,y-48,x+70 if mirror else x+35,y+48))
        s = -1 if mirror else 1
        pnp = model == "QPNP"
        self.put(
            f'<g data-element="{escape(name)}" data-nodes="{escape(" ".join(nodes))}" '
            f'transform="translate({x:g} {y:g}) scale({s} {-1 if invert else 1})">'
        )
        self.put(f'<circle cx="-12" r="35" fill="{BG_SYM}" stroke="#9eb6bc" stroke-width="1.3"/>')
        self.wire((-70, 0), (-26, 0))
        self.wire((-26, -20), (-26, 20))
        self.wire((0, -48), (0, -26), (-26, -8))
        self.wire((-26, 8), (0, 26), (0, 48))
        arrow = "M-24 9 L-10 13 L-16 21 Z" if pnp else "M-2 25 L-16 21 L-10 13 Z"
        self.put(f'<path d="{arrow}" fill="{INK}"/>')
        self.put("</g>")
        anchor = "end" if mirror else "start"
        self.text(x + 42 * s, y - 4, name, anchor, INK, 14, "bold")
        self.text(x + 42 * s, y + 16, model, anchor, ACCENT, 12)

    def mosfet(self, name, nodes, model, x, y, *, mirror=False):
        """Draw NMOS/PMOS centered at (x, y). Pins: D=(x,y-48), G=(x-70*s,y), S=(x,y+48)."""
        self.boxes.append((x-35 if mirror else x-70,y-48,x+70 if mirror else x+35,y+48))
        s = -1 if mirror else 1
        pmos = model == "MP"
        self.put(
            f'<g data-element="{escape(name)}" data-nodes="{escape(" ".join(nodes))}" '
            f'transform="translate({x:g} {y:g}) scale({s} 1)">'
        )
        self.put(f'<circle cx="-12" r="35" fill="{BG_SYM}" stroke="#9eb6bc" stroke-width="1.3"/>')
        self.wire((-70, 0), (-34, 0))
        self.wire((-34, -24), (-34, 24))
        self.wire((0, -48), (0, -18), (-25, -18), (-25, 18), (0, 18), (0, 48))
        if nodes[3] == nodes[2]:
            self.wire((-25, 0), (0, 0), (0, 18))
        else:
            self.wire((-25, 0), (32, 0))
        arrow = "M-10 0 L-21 -5 V5 Z" if pmos else "M-22 0 L-11 -5 V5 Z"
        self.put(f'<path d="{arrow}" fill="{INK}"/>')
        self.put("</g>")
        anchor = "end" if mirror else "start"
        self.text(x + 42 * s, y - 4, name, anchor, INK, 14, "bold")
        if nodes[3] != nodes[2]:
            self.node_label(x + 32*s, y, "B:"+nodes[3], dx=10*s, dy=-23, anchor=anchor)
        self.text(x + 42 * s, y + 16, model, anchor, ACCENT, 12)

    def opamp(self, name, nodes, val, x, y):
        """Draw Op-Amp triangle centered at (x, y).

        Pins: minus=(x-65, y-26), plus=(x-65, y+26), out=(x+65, y).
        """
        self.put(
            f'<g data-element="{escape(name)}" data-nodes="{escape(" ".join(nodes))}" '
            f'transform="translate({x:g} {y:g})">'
        )
        self.put(f'<path d="M -52 -56 L -52 56 L 56 0 Z" fill="{BG_SYM}"/>')
        self.wire((-65, -26), (-52, -26))
        self.wire((-65, 26), (-52, 26))
        self.wire((56, 0), (65, 0))
        # Crisp vector minus & plus glyphs (never font/charset-dependent)
        self.wire((-43, -26), (-33, -26), width=2.2)
        self.wire((-43, 26), (-33, 26), width=2.2)
        self.wire((-38, 21), (-38, 31), width=2.2)
        self.put("</g>")
        self.boxes.append((x-65,y-56,x+65,y+56))
        self._label(x-10,y+5,name,"middle",TEAL,15,"bold")
        self.text(x+40, y+49, f"A={val}", "start", ACCENT, 12)

    def render(self):
        # Lay out labels after wires. Keep untransformed bounds in diagram coordinates.
        boxes = self.boxes
        for x,y,s,anchor,color,size,weight in self.labels:
            width = sum(0.32 if ch in " .il1:" else 0.92 if ch in "MW@" else
                        0.74 if ch.isupper() else 0.59 for ch in s) * size
            x0 = x - {"start":0, "middle":width/2, "end":width}[anchor]
            def place(dx, dy):
                return (x0+dx-2,y+dy-size,x0+dx+width+2,y+dy+4)
            shifts = [(0,0)] + [(dx*r,dy*r) for r in (5,10,16,23,33,46,64,85,110)
                                for dx,dy in ((0,-1),(0,1),(1,0),(-1,0),(1,1),(-1,1),(1,-1),(-1,-1))]
            for dx,dy in shifts:
                left_edge,u,r,b = place(dx,dy)
                if not any(left_edge < right and r > left and u < bottom and b > top
                           for left,top,right,bottom in boxes):
                    break
            boxes.append(place(dx,dy))
            self._label(x+dx,y+dy,s,anchor,color,size,weight)
        left = min((b[0] for b in boxes),default=0)-20
        top = min((b[1] for b in boxes),default=0)-20
        w = max((b[2] for b in boxes),default=self.width)-left+20
        h = max((b[3] for b in boxes),default=self.height)-top+20
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:g}" height="{h:g}" '
            f'viewBox="{left:g} {top:g} {w:g} {h:g}">'
            f'<g fill="none" stroke="{INK}" stroke-width="2.5" '
            f'stroke-linejoin="round" stroke-linecap="round">{"".join(self.parts)}</g></svg>'
        )


def _single_transistor_current_source(rows):
    """Draw a connected single-BJT or single-MOSFET current source/sink (open collector/drain)."""
    qs = [r for r in rows if r[0][0] in ("Q", "M")]
    if len(qs) != 1 or any(r[0][0] not in "QMRV" for r in rows):
        return None
    qname, qpins, qmodel = qs[0]
    is_mos = qname.startswith("M")
    c, b, e = qpins[:3]
    if len({c, b, e}) != 3 or "0" in (c, b):
        return None
    others = [r for r in rows if r[0] != qname]
    # Collector/drain must be the open output port (no resistor/supply directly on c)
    if any(c in r[1] for r in others):
        return None
    vs = [r for r in others if r[0].startswith("V") and "0" in r[1]]
    if len(vs) != 1:
        return None
    supply = vs[0]
    rail = supply[1][0] if supply[1][1] == "0" else supply[1][1]
    rs = [r for r in others if r[0].startswith("R")]
    if len(rs) + 1 != len(others):
        return None

    re_part = next((r for r in rs if {r[1][0], r[1][1]} == {e, rail} or {r[1][0], r[1][1]} == {e, "0"}), None)
    if e != "0" and not re_part:
        return None
    rem_r = [r for r in rs if r is not re_part]
    r_rail = next((r for r in rem_r if {r[1][0], r[1][1]} == {b, rail}), None)
    r_gnd = next((r for r in rem_r if {r[1][0], r[1][1]} == {b, "0"}), None)
    used_r = [r for r in (re_part, r_rail, r_gnd) if r is not None]
    if len(used_r) != len(rs):
        return None

    cv = Canvas(760, 480)
    qx, qy = 500, 235
    div_x = 320
    bot_y = 425

    # Bottom supply rail bus + supply source on the left
    cv.wire((120, bot_y), (qx, bot_y), color=RAIL)
    cv.text(qx + 12, bot_y + 4, f"{rail} ({supply[2]} V)", "start", RAIL, 13, "bold")
    cv.two_pin(supply[0], supply[1], supply[2], 120, bot_y, 120, 315, side=-1)
    cv.wire((120, 315), (85, 315))
    cv.ground(85, 315)

    # Transistor + open collector/drain output port at top
    if is_mos:
        cv.mosfet(qname, qpins, qmodel, qx, qy)
    else:
        cv.bjt(qname, qpins, qmodel, qx, qy)
    cv.wire((qx, qy - 48), (qx, 95))
    cv.node_label(qx, 95, f"{c} (to load)", dx=10, dy=4)

    # Emitter/source resistor to bottom rail
    if re_part:
        cv.node_label(qx, qy + 48, e, dx=10, dy=4)
        cv.two_pin(re_part[0], re_part[1], re_part[2], qx, qy + 48, qx, bot_y, side=1)
        if rail in re_part[1]:
            cv.dot(qx, bot_y, color=RAIL)
        else:
            cv.ground(qx, bot_y)
    else:
        cv.ground(qx, qy + 48)

    # Base/gate bias divider wired cleanly into transistor base/gate
    bx = qx - 70
    cv.node_label(bx, qy, b, dx=-8, dy=-12, anchor="end")
    if r_rail or r_gnd:
        cv.wire((div_x, qy), (bx, qy))
        cv.dot(div_x, qy)
    if r_rail:
        cv.two_pin(r_rail[0], r_rail[1], r_rail[2], div_x, qy, div_x, bot_y, side=-1)
        cv.dot(div_x, bot_y, color=RAIL)
    if r_gnd:
        cv.two_pin(r_gnd[0], r_gnd[1], r_gnd[2], div_x, 105, div_x, qy, side=-1)
        cv.wire((div_x, 105), (div_x - 32, 105))
        cv.ground(div_x - 32, 105)

    return cv.render()


def _single_transistor_extended(rows):
    """Draw connected single BJT (CE with CO/RL, CC/emitter follower, CB) or single MOSFET (CS/CD)."""
    qs = [r for r in rows if r[0][0] in ("Q", "M")]
    if len(qs) != 1 or any(r[0][0] not in "QMRCV" for r in rows):
        return None
    qname, qpins, qmodel = qs[0]
    is_mos = qname.startswith("M")
    c, b, e = qpins[:3]
    if len({c, b, e}) != 3 or "0" in (c, b):
        return None
    used = {qname}
    vals = {k: v for k, _, v in rows}
    pinmap = {k: p for k, p, _ in rows}

    def pick(kind, n1, n2=None):
        for name, pins, _ in rows:
            if name in used or name[0] != kind or n1 not in pins:
                continue
            far = pins[1] if pins[0] == n1 else pins[0]
            if far == n1 or (n2 is not None and far != n2):
                continue
            used.add(name)
            return name, far
        return None, None

    # Identify supply rail: either directly on collector/drain (Common Collector / Common Drain)
    # or via a collector/drain resistor
    supply, _ = pick("V", c, "0")
    load = None
    rail = c
    if not supply:
        load, rail = pick("R", c)
        if load:
            supply, _ = pick("V", rail, "0")
    if not supply:
        return None

    top, _ = pick("R", b, rail)
    bottom, _ = pick("R", b, "0")
    re_part, _ = pick("R", e, "0")
    if e != "0" and not re_part:
        return None
    bypass, _ = pick("C", e, "0") if e != "0" else (None, None)
    basecap, _ = pick("C", b, "0")

    # Optional input coupling (C or R) and source resistance RS -> drive V
    cin, src_mid = pick("C", b)
    at = b
    if not cin:
        cin, src_mid = pick("R", b)
    if not cin and e != "0":
        cin, src_mid = pick("C", e)
        at = e
    rs_in = None
    src = src_mid
    drive = None
    if cin:
        drive, _ = pick("V", src_mid, "0")
        if not drive:
            rs_in, src = pick("R", src_mid)
            if rs_in:
                drive, _ = pick("V", src, "0")
        if not drive:
            return None

    # Optional output coupling capacitor CO + load RL from collector (CE/CS) OR emitter (CC/CD)
    out_tap = e if (load is None and e != "0") else c
    cout, out_node = pick("C", out_tap)
    rload = None
    if cout:
        rload, _ = pick("R", out_node, "0")
    if len(used) != len(rows):
        return None

    cv = Canvas(920, 520)
    # Top supply rail
    cv.wire((68, 48), (520, 48), color=RAIL)
    cv.two_pin(supply, pinmap[supply], vals[supply], 68, 48, 68, 170)
    cv.ground(68, 170)
    cv.node_label(68, 48, rail)

    # Collector/drain path
    if load:
        cv.two_pin(load, pinmap[load], vals[load], 520, 48, 520, 200)
        cv.node_label(520, 200, c)
    else:
        cv.wire((520, 48), (520, 200))
        cv.dot(520, 48)

    if is_mos:
        cv.mosfet(qname, qpins, qmodel, 520, 248)
    else:
        cv.bjt(qname, qpins, qmodel, 520, 248)

    # Base/gate bias divider
    cv.wire((340, 248), (450, 248))
    cv.node_label(340, 248, b)
    if top:
        cv.dot(340, 48)
        cv.two_pin(top, pinmap[top], vals[top], 340, 48, 340, 248, side=-1)
    if bottom:
        cv.two_pin(bottom, pinmap[bottom], vals[bottom], 340, 248, 340, 440, side=-1)
        cv.ground(340, 440)
    if basecap:
        cv.wire((340, 248), (245, 248))
        cv.two_pin(basecap, pinmap[basecap], vals[basecap], 245, 248, 245, 440, side=-1)
        cv.ground(245, 440)

    # Emitter/source path
    if re_part:
        cv.node_label(520, 296, e, dx=-10, dy=16, anchor="end")
        cv.two_pin(re_part, pinmap[re_part], vals[re_part], 520, 296, 520, 440, side=-1)
        cv.ground(520, 440)
    else:
        cv.ground(520, 296)

    if bypass:
        cv.wire((520, 296), (620, 296))
        cv.two_pin(bypass, pinmap[bypass], vals[bypass], 620, 296, 620, 440, side=1)
        cv.ground(620, 440)

    # Input drive branch
    if drive:
        y_in = 248 if at == b else 296
        x_drv = 75 if at == b else 845
        cv.two_pin(drive, pinmap[drive], vals[drive], x_drv, y_in, x_drv, 440, ac_source=True)
        cv.ground(x_drv, 440)
        cv.node_label(x_drv, y_in, src)
        if at == b:
            if rs_in:
                cv.two_pin(rs_in, pinmap[rs_in], vals[rs_in], x_drv, y_in, 205, y_in)
                cv.node_label(205, y_in, src_mid)
                cv.two_pin(cin, pinmap[cin], vals[cin], 205, y_in, 340, y_in)
            else:
                cv.two_pin(cin, pinmap[cin], vals[cin], x_drv, y_in, 340, y_in)
        else:
            cv.two_pin(cin, pinmap[cin], vals[cin], x_drv, y_in, 520, y_in, side=-1)

    # Output coupling & load
    if cout:
        y_out = 200 if out_tap == c else 296
        cv.wire((520, y_out), (665, y_out))
        cv.two_pin(cout, pinmap[cout], vals[cout], 665, y_out, 810, y_out)
        cv.node_label(810, y_out, out_node)
        if rload:
            cv.two_pin(rload, pinmap[rload], vals[rload], 810, y_out, 810, 440, side=1)
            cv.ground(810, 440)

    return cv.render()


def _opamp_circuit(rows):
    """Draw connected schematic for single ideal op-amp (E) or single-pole op-amp (EGAIN+RP+CP+EBUF)."""
    es = [r for r in rows if r[0].startswith("E")]
    if not es or len(es) > 2:
        return None
    if len(es) == 2:
        # Check for ScopeSense single-pole macro: EGAIN raw 0 plus minus A + RP + CP + EBUF out 0 pole 0 1
        by_name = {r[0]: r for r in rows}
        if not {"EGAIN", "RP", "CP", "EBUF"} <= set(by_name):
            return None
        egain = by_name["EGAIN"]
        ebuf = by_name["EBUF"]
        out_n, _, plus_n, minus_n = ebuf[1][0], ebuf[1][1], egain[1][2], egain[1][3]
        op_name, op_val = "A(s)", f"Av={egain[2]}"
        op_nodes = [out_n, "0", plus_n, minus_n]
        external = [r for r in rows if r[0] not in ("EGAIN", "RP", "CP", "EBUF")]
    else:
        op_name, op_nodes, op_val = es[0]
        out_n, ref_n, plus_n, minus_n = op_nodes
        if ref_n != "0":
            return None
        external = [r for r in rows if r[0] != op_name]

    if any(r[0][0] not in "RCLVD" for r in external) or len(external) > 14:
        return None

    from collections import Counter

    pin_counts = Counter(n for _, pins, _ in rows for n in pins)
    # Separate standalone DC power-rail sources (only connected to their own rail node + 0,
    # including 0 V single-supply negative rails like V_OP_NEG) from active signal sources.
    rail_sources = []
    sources = []
    for r in external:
        if r[0].startswith("V"):
            sp = r[1]
            other = sp[0] if sp[1] == "0" else (sp[1] if sp[0] == "0" else None)
            try:
                rv = scalar(r[2]) * (1 if sp[1] == "0" else -1)
            except ValueError:
                rv = 0
            if other and (pin_counts[other] == 1 or (
                rv and other not in (minus_n,plus_n,out_n)
                and any(out_n in p and other in p for _,p,_ in external)
            )):
                rail_sources.append((r, rv))
                continue
            sources.append(r)

    passives = [r for r in external if not r[0].startswith("V")]

    # Detect a series output element between E's output pin and an outer feedback/load node
    # (e.g. improved precision rectifier D2: n_6 -> out with R2/D1 feedback, OR simple precision
    # rectifier D1: n_out -> out where out feeds directly back to minus_n with load R1 -> 0).
    rails = {next(n for n in r[1] if n != "0"): v for r,v in rail_sources}
    out_series_idx = None
    eff_out = out_n
    direct_fb = any(
        {p[1][0], p[1][1]} == {out_n, minus_n} and not p[0].startswith("D") for p in passives
    )
    if not direct_fb and minus_n != out_n:
        for idx, (pname, pp, _) in enumerate(passives):
            if out_n in pp and "0" not in pp:
                cand = pp[0] if pp[1] == out_n else pp[1]
                if cand not in rails and cand != plus_n and (
                    (cand == minus_n and any(j != idx and {passives[j][1][0], passives[j][1][1]} == {cand, "0"} for j in range(len(passives))))
                    or (
                        cand != minus_n
                        and any(
                            j != idx
                            and (
                                {passives[j][1][0], passives[j][1][1]} == {cand, minus_n}
                                or {passives[j][1][0], passives[j][1][1]} == {cand, "0"}
                            )
                            for j in range(len(passives))
                        )
                    )
                ):
                    out_series_idx = idx
                    eff_out = cand
                    break

    # Pre-scan which passives will land in the auxiliary band so we size the canvas cleanly
    src_set = {r[1][0] if r[1][1] == "0" else r[1][0] for r in sources}
    drawn = set()
    node_map = defaultdict(list)
    for idx, (_, pp, _) in enumerate(passives):
        for n in pp:
            if n != "0":
                node_map[n].append(idx)

    series_in_pairs = []
    mid_branches = []  # (branch_idx, mid, dest) for Sallen-Key / MFB feedback or ground shunt at mid
    for idx, (_, pp, _) in enumerate(passives):
        if idx in drawn or idx == out_series_idx:
            continue
        a, b = pp
        sn = a if a in src_set else (b if b in src_set else None)
        mid = b if sn == a else a
        if sn and mid not in ("0", minus_n, plus_n, out_n, eff_out) and 2 <= len(node_map[mid]) <= 4:
            siblings = [j for j in node_map[mid] if j != idx and j not in drawn and j != out_series_idx]
            to_input = next(
                (j for j in siblings if (passives[j][1][0] if passives[j][1][1] == mid else passives[j][1][1]) in (minus_n, plus_n)),
                None,
            )
            if to_input is not None:
                opp = passives[to_input][1]
                target = opp[0] if opp[1] == mid else opp[1]
                extra_s = [j for j in siblings if j != to_input]
                valid_extra = []
                ok_extra = True
                for j in extra_s:
                    dest = passives[j][1][0] if passives[j][1][1] == mid else passives[j][1][1]
                    if dest in (eff_out, out_n, "0"):
                        valid_extra.append((j, mid, dest))
                    else:
                        ok_extra = False
                        break
                if ok_extra:
                    series_in_pairs.append((idx, to_input, sn, mid, target))
                    drawn.add(idx)
                    drawn.add(to_input)
                    for item_b in valid_extra:
                        mid_branches.append(item_b)
                        drawn.add(item_b[0])

    if out_series_idx is not None:
        drawn.add(out_series_idx)

    rail_parts = []
    for idx, (_, pins, _) in enumerate(passives):
        if idx in drawn:
            continue
        for rail in rails:
            if rail in pins:
                node = pins[1] if pins[0] == rail else pins[0]
                if node in (out_n,plus_n,minus_n) and node != "0":
                    rail_parts.append((idx,rail,node))
                    drawn.add(idx)
                    break
    handled_roles = set(drawn)
    aux_indices = []
    for idx, (_, pp, _) in enumerate(passives):
        if idx in handled_roles:
            continue
        a, b = pp
        s = {a, b}
        if (
            s == {eff_out, minus_n}
            or s == {eff_out, plus_n}
            or s == {out_n, minus_n}
            or s == {out_n, plus_n}
            or s == {minus_n, "0"}
            or s == {plus_n, "0"}
            or s == {eff_out, "0"}
            or (minus_n in s and (a in src_set or b in src_set))
            or (plus_n in s and (a in src_set or b in src_set))
        ):
            continue
        aux_indices.append(idx)

    aux_rows = (len(aux_indices) + 2) // 3
    canvas_h = 520 + (aux_rows * 125 if aux_rows else 0)
    cv = Canvas(980, canvas_h)
    ox, oy = 500, 275
    cv.opamp(op_name, op_nodes, op_val, ox, oy)
    min_x, min_y = ox - 65, oy - 26
    pls_x, pls_y = ox - 65, oy + 26
    out_x, out_y = ox + 65, oy

    # Render standalone op-amp supply rails (+V top, -V / 0 V bottom) directly on the op-amp symbol
    pos_rail_n = neg_rail_n = 0
    for (rname, rpins, _), rv in rail_sources:
        is_pos = rv > 0
        dx = -6 + (pos_rail_n * 18 if is_pos else neg_rail_n * 18)
        if is_pos:
            pos_rail_n += 1
        else:
            neg_rail_n += 1
        ry = oy - 74 if is_pos else oy + 74
        stem_y = oy - 32 if is_pos else oy + 32
        cv.put(f'<g data-element="{escape(rname)}" data-nodes="{escape(" ".join(rpins))}">')
        cv.wire((ox + dx, stem_y), (ox + dx, ry), color=RAIL)
        cv.dot(ox + dx, ry, color=RAIL)
        lbl = f"{rname} (GND)" if rv == 0 else f"{rname} ({'+' if rv > 0 else ''}{rv:g} V)"
        cv.text(ox + dx + 10, ry + 4, lbl, "start", RAIL, 12, "bold")
        cv.put("</g>")

    eff_out_x = 790 if out_series_idx is not None else 665
    if out_series_idx is not None:
        sname_o, spp_o, sval_o = passives[out_series_idx]
        cv.wire((out_x, out_y), (out_x + 35, out_y))
        cv.node_label(out_x + 25, out_y, out_n, dx=-4, dy=18, anchor="middle")
        # Respect exact pin orientation (especially diode anode -> cathode!)
        if spp_o[0] == out_n:
            cv.two_pin(sname_o, spp_o, sval_o, out_x + 35, out_y, eff_out_x, out_y)
        else:
            cv.two_pin(sname_o, spp_o, sval_o, eff_out_x, out_y, out_x + 35, out_y)
        cv.node_label(eff_out_x, out_y, eff_out)
    else:
        cv.wire((out_x, out_y), (eff_out_x, out_y))
        cv.node_label(eff_out_x, out_y, out_n)

    if minus_n != "0":
        cv.wire((min_x, min_y), (360, min_y))
        cv.node_label(360, min_y, minus_n, dx=-10, dy=-12, anchor="end")
    else:
        cv.wire((min_x,min_y),(min_x-30,min_y))
        cv.ground(min_x-30,min_y)
    if plus_n != "0":
        cv.wire((pls_x, pls_y), (360, pls_y))
        cv.node_label(360, pls_y, plus_n, dx=-10, dy=18, anchor="end")
    else:
        cv.wire((pls_x, pls_y), (pls_x - 30, pls_y))
        cv.ground(pls_x - 30, pls_y)

    fb_level = 0
    pos_fb_level = 0
    out_load = 0
    src_nodes = {}
    anchor_pts = defaultdict(list)
    if minus_n != "0":
        anchor_pts[minus_n].append((360, min_y))
    if plus_n != "0":
        anchor_pts[plus_n].append((360, pls_y))
    anchor_pts[eff_out].append((eff_out_x, out_y))

    # Keep summing inputs in branch order even when source definitions are shuffled.
    order = [n for _,pins,_ in passives if minus_n in pins for n in pins if n in src_set]
    sources.sort(key=lambda r:order.index(r[1][0]) if r[1][0] in order else len(order))
    for idx, (sname, sp, sval) in enumerate(sources):
        # Put the source terminal on its actual input row. Higher summing
        # branches start further left so they do not pass through each other.
        sn = sp[0]
        targets = {n for _,pins,_ in passives if sn in pins for n in pins}
        target = next((dest for _,_,src,_,dest in series_in_pairs if src == sn), None)
        upper = sn == minus_n or (sn != plus_n and (minus_n in targets or target == minus_n))
        sx = 135 - idx * 120
        sy = min_y - idx * 88 if upper and sn != minus_n else min_y if upper else pls_y
        if sn in (plus_n,minus_n) and idx:
            sx = 105
        if len(sources)>1 and sn == minus_n:
            sx = 135 - 120 * len(sources)
        if sp[1] == "0":
            cv.two_pin(sname, sp, sval, sx, sy, sx, 425, ac_source=(sval == "0"))
            cv.ground(sx, 425)
            cv.node_label(sx, sy, sp[0])
            src_nodes[sp[0]] = (sx, sy)
            anchor_pts[sp[0]].append((sx, sy))
        else:
            cv.two_pin(sname, sp, sval, sx, sy, sx, 425, ac_source=(sval == "0"))
            cv.node_label(sx, sy, sp[0])
            cv.node_label(sx, 425, sp[1])
            src_nodes[sp[0]] = (sx, sy)
            anchor_pts[sp[0]].append((sx, sy))

    def _oriented_two_pin(pname, pp, pval, x_left, y_left, left_node, x_right, y_right, side=1):
        if pp[0] == left_node:
            cv.two_pin(pname, pp, pval, x_left, y_left, x_right, y_right, side=side)
        else:
            cv.two_pin(pname, pp, pval, x_right, y_right, x_left, y_left, side=side)

    for idx,rail,node in rail_parts:
        x,y = (eff_out_x,out_y) if node == out_n else (360,min_y if node==minus_n else pls_y)
        rx = x + 78 if node == out_n else x - 85
        ry = y - 116 if rails[rail]>0 else y+116
        cv.wire((x,y),(rx,y))
        _oriented_two_pin(*passives[idx],rx,y,node,rx,ry)
        cv.wire((rx-10,ry),(rx+10,ry),color=RAIL)
        cv.text(rx,ry-9 if ry<y else ry+20,f"{rail} ({rails[rail]:+g} V)",color=RAIL)
    mid_coords = {}
    for idx, other_idx, sn, mid, target in series_in_pairs:
        pname, pp, pval = passives[idx]
        oname, opp, oval = passives[other_idx]
        ty = min_y if target == minus_n else pls_y
        sx, sy = src_nodes[sn]
        mx = (sx + 360) / 2
        cv.wire((sx, sy), (sx, ty))
        _oriented_two_pin(pname, pp, pval, sx, ty, sn, mx, ty)
        cv.node_label(mx, ty, mid)
        mid_coords[mid] = (mx, ty)
        _oriented_two_pin(oname, opp, oval, mx, ty, mid, 360, ty)

    mid_fb_level = 0
    for b_idx, mid, dest in mid_branches:
        bname, bpp, bval = passives[b_idx]
        mx, ty = mid_coords[mid]
        if dest == "0":
            _oriented_two_pin(bname, bpp, bval, mx, ty, mid, mx, 425, side=-1)
            cv.ground(mx, 425)
        else:
            fy = 78 - mid_fb_level * 44
            mid_fb_level += 1
            rx = eff_out_x if dest == eff_out else out_x + 25
            cv.wire((mx, ty), (mx, fy))
            cv.wire((rx, out_y), (rx, fy))
            _oriented_two_pin(bname, bpp, bval, mx, fy, mid, rx, fy)

    min_branch = 0
    min_shunt = 0
    has_minus_src = any(
        idx not in handled_roles
        and idx not in aux_indices
        and minus_n in passives[idx][1]
        and (passives[idx][1][0] in src_nodes or passives[idx][1][1] in src_nodes)
        for idx in range(len(passives))
    )
    min_shunt_count = sum(
        1
        for idx in range(len(passives))
        if idx not in handled_roles
        and idx not in aux_indices
        and {passives[idx][1][0], passives[idx][1][1]} == {minus_n, "0"}
        and {passives[idx][1][0], passives[idx][1][1]} != {eff_out, "0"}
    )
    # When shunts drop vertically from min_y (plus_n == "0"), end horizontal source resistors
    # cleanly to the left of the shunt columns so resistors/diodes NEVER overlap each other.
    min_src_end_x = max(195, 360 - min_shunt_count * 84) if (plus_n == "0" and min_shunt_count) else 360
    if has_minus_src and min_src_end_x < 360:
        cv.wire((min_src_end_x, min_y), (360, min_y))

    plus_shunts = 0
    for idx, (pname, pp, pval) in enumerate(passives):
        if idx in handled_roles or idx in aux_indices:
            continue
        a, b = pp
        s = {a, b}
        if minus_n != "0" and (s == {eff_out, minus_n} or s == {out_n, minus_n}):
            fy = 140 - fb_level * 68
            fb_level += 1
            rx = eff_out_x if eff_out in s else out_x + 25
            cv.wire((360, min_y), (360, fy))
            cv.wire((rx, out_y), (rx, fy))
            _oriented_two_pin(pname, pp, pval, 360, fy, minus_n, rx, fy)
        elif plus_n != "0" and (s == {eff_out, plus_n} or s == {out_n, plus_n}):
            fy = 482 + pos_fb_level * 56
            pos_fb_level += 1
            rx = eff_out_x if eff_out in s else out_x + 25
            cv.dot(398,pls_y)
            cv.wire((398, pls_y), (398, fy))
            cv.wire((rx, out_y), (rx, fy))
            _oriented_two_pin(pname, pp, pval, 398, fy, plus_n, rx, fy, side=-1)
        elif s == {eff_out, "0"}:
            lx = eff_out_x + out_load * 82
            out_load += 1
            if lx > eff_out_x:
                cv.wire((eff_out_x, out_y), (lx, out_y))
            if any(set(p[1]) == {eff_out,plus_n} for p in passives) and plus_n != "0":
                lx += 115
                cv.wire((eff_out_x,out_y),(lx,out_y))
            _oriented_two_pin(pname, pp, pval, lx, out_y, eff_out, lx, 425)
            cv.ground(lx, 425)
        elif s == {minus_n, "0"}:
            if plus_n == "0":
                # Area below min_y is clear because + input grounds near the triangle:
                # place each parallel shunt element in its own vertical column (zero overlaps!).
                sx_sh = 360 - min_shunt * 84
                sh_side = 1 if min_shunt == 0 else -1
                min_shunt += 1
                cv.dot(sx_sh, min_y)
                _oriented_two_pin(pname, pp, pval, sx_sh, min_y, minus_n, sx_sh, 425, side=sh_side)
                cv.ground(sx_sh, 425)
            elif not has_minus_src and min_shunt == 0:
                min_shunt += 1
                _oriented_two_pin(pname, pp, pval, 215, min_y, "0", 360, min_y)
                cv.ground(215, min_y)
            else:
                # Additional shunts step cleanly upward above min_y with zero collisions
                sy_sh = min_y - 52 - min_shunt * 48
                min_shunt += 1
                cv.wire((360, min_y), (360, sy_sh))
                _oriented_two_pin(pname, pp, pval, 215, sy_sh, "0", 360, sy_sh)
                cv.ground(215, sy_sh)
        elif s == {plus_n, "0"}:
            px = 360 - plus_shunts*110
            plus_shunts += 1
            if px != 360:
                cv.wire((px,pls_y),(360,pls_y))
                cv.dot(px,pls_y)
            _oriented_two_pin(pname, pp, pval, px, pls_y, plus_n, px, 425, side=-1)
            cv.ground(px, 425)
        elif minus_n in s and (a in src_nodes or b in src_nodes):
            sn = a if a in src_nodes else b
            sx, sy = src_nodes[sn]
            by = min_y - min_branch * 88
            min_branch += 1
            cv.wire((sx, sy), (sx, by))
            _oriented_two_pin(pname, pp, pval, sx, by, sn, min_src_end_x, by)
            cv.wire((min_src_end_x, by), (min_src_end_x, min_y), (360, min_y))
        elif plus_n in s and (a in src_nodes or b in src_nodes):
            sn = a if a in src_nodes else b
            sx, sy = src_nodes[sn]
            cv.wire((sx, sy), (sx, pls_y))
            _oriented_two_pin(pname, pp, pval, sx, pls_y, sn, 360, pls_y)

    # Render auxiliary components cleanly in a dedicated bottom band (never overlapping feedback!)
    # and connect shared nets with orthogonal wires.
    if aux_indices:
        cv.text(65, 482, "Auxiliary / bias network", "start", RAIL, 12, "bold")
        aux_net_pins = defaultdict(list)
        for slot, idx in enumerate(aux_indices):
            pname, pp, pval = passives[idx]
            a, b = pp
            col = slot % 3
            row = slot // 3
            x1 = 100 + col * 285
            y1 = 540 + row * 115
            cv.two_pin(pname, pp, pval, x1, y1, x1 + 150, y1)
            for node_n, px in ((a, x1), (b, x1 + 150)):
                if node_n == "0":
                    cv.ground(px, y1)
                else:
                    cv.node_label(px, y1, node_n)
                    aux_net_pins[node_n].append((px, y1, row))
        wire_palette = ("#00796d", "#2a6f97", "#7f4f24", "#5c4d7d", "#2d6a4f")
        for n_i, (net_n, pts) in enumerate(sorted(aux_net_pins.items())):
            if len(pts) < 2:
                continue
            color = wire_palette[n_i % len(wire_palette)]
            avg_r = round(sum(p[2] for p in pts) / len(pts))
            lane_y = 500 + avg_r * 115 + (n_i % 3) * 7
            xs = [p[0] for p in pts]
            cv.wire((min(xs), lane_y), (max(xs), lane_y), color=color, width=1.4)
            for px, py, _ in pts:
                cv.wire((px, py), (px, lane_y), color=color, width=1.4)
                cv.dot(px, lane_y, color=color)

    # Close direct unity-gain feedback wire when minus_n == eff_out (voltage follower / simple precision rectifier)
    if minus_n == eff_out and minus_n != "0":
        fy = 140 - fb_level * 56
        cv.wire((360, min_y), (360, fy), (eff_out_x, fy), (eff_out_x, out_y))

    # Connect direct wire whenever a source node IS plus_n or minus_n (even if a shunt to 0 exists on that pin!)
    if plus_n in src_nodes:
        sx, sy = src_nodes[plus_n]
        cv.wire((sx, sy), (sx, pls_y), (360, pls_y))
    if minus_n in src_nodes:
        sx, sy = src_nodes[minus_n]
        cv.wire((sx, sy), (sx, min_y), (360, min_y))

    return cv.render()


def _opamp_push_pull(rows):
    """Connected textbook schematic for an Op-Amp driving a complementary NPN/PNP push-pull stage."""
    es = [r for r in rows if r[0].startswith("E")]
    qs = [r for r in rows if r[0].startswith("Q")]
    if len(es) != 1 or len(qs) != 2 or any(r[0][0] not in "EQRCVD" for r in rows):
        return None
    op_name, op_nodes, op_val = es[0]
    op_out, ref_n, plus_n, minus_n = op_nodes
    if ref_n != "0":
        return None
    npn = next((q for q in qs if q[2] != "QPNP"), None)
    pnp = next((q for q in qs if q[2] == "QPNP"), None)
    if not npn or not pnp:
        return None
    nc, nb, ne = npn[1]
    pc, pb, pe = pnp[1]
    # Complementary emitter-follower push-pull: shared bases driven by op_out and shared emitters at stage_out
    # A shared collector may be an extraction error. Draw it literally.
    joined = nc == pc and nc != "0" and ne == pe == "0"
    if nb != op_out or pb != op_out or ne != pe:
        return None
    if not joined and (nc == pc or ne == "0"):
        return None
    stage_out = nc if joined else ne
    others = [r for r in rows if r[0] not in (op_name, npn[0], pnp[0])]

    pos_v = next((r for r in others if r[0].startswith("V") and nc != "0" and set(r[1]) == {nc,"0"}), None)
    neg_v = next((r for r in others if r[0].startswith("V") and pc != "0" and set(r[1]) == {pc,"0"}), None)
    sig_vs = [r for r in others if r[0].startswith("V") and r not in (pos_v, neg_v)]
    passives = [r for r in others if not r[0].startswith("V")]
    if (joined and (pos_v or neg_v)) or len(sig_vs)>1 or any(pins[1]!="0" for _,pins,_ in sig_vs):
        return None

    cv = Canvas(1020, 560)
    top_y, bot_y = 60, 500
    ox, oy = 420, 275
    qx = 735
    out_x = 845
    min_y, pls_y = oy - 26, oy + 26

    for node, y, supply in ((nc, top_y, pos_v), (pc, bot_y, neg_v)):
        if joined or node == "0":
            cv.wire((qx, y), (qx-52, y))
            cv.ground(qx-52, y)
            continue
        cv.wire((580, y), (qx, y), color=RAIL)
        label = node
        if supply:
            name, pins, value = supply
            cv.put(f'<g data-element="{escape(name)}" data-nodes="{escape(" ".join(pins))}">')
            cv.dot(580, y, color=RAIL)
            cv.put("</g>")
            label += f" ({value} V)" if pins[0] == node else f" (-({value}) V)"
        cv.text(585, y-10 if y==top_y else y+22, label, "start", RAIL, 14, "bold")

    cv.opamp(op_name, op_nodes, op_val, ox, oy)
    cv.bjt(*npn, qx, 175, invert=joined)
    cv.bjt(*pnp, qx, 385, invert=not joined)

    cv.wire((qx, top_y), (qx, 127), color=RAIL)
    cv.dot(qx, top_y, color=RAIL)
    cv.wire((qx, 433), (qx, bot_y), color=RAIL)
    cv.dot(qx, bot_y, color=RAIL)
    cv.wire((qx, 223), (qx, 337))
    cv.dot(qx,oy)
    cv.wire((qx, oy), (out_x, oy))
    cv.node_label(out_x, oy, stage_out)

    # Op-amp output to shared bases
    bx = qx - 70
    cv.wire((ox + 65, oy), (bx - 20, oy))
    cv.wire((bx - 20, 175), (bx, 175))
    cv.wire((bx - 20, 385), (bx, 385))
    cv.wire((bx - 20, 175), (bx - 20, 385))
    cv.node_label(bx - 20, oy, op_out, dx=-10, dy=-12, anchor="end")

    # Op-amp input stubs
    if minus_n != "0":
        cv.wire((ox - 65, min_y), (275, min_y))
        cv.node_label(275, min_y, minus_n, dx=-10, dy=-12, anchor="end")
    else:
        cv.ground(ox - 65, min_y)
    if plus_n != "0":
        cv.wire((ox - 65, pls_y), (275, pls_y))
        cv.node_label(275, pls_y, plus_n, dx=-10, dy=18, anchor="end")
    else:
        cv.ground(ox - 65, pls_y)

    # Signal source(s)
    src_nodes = {}
    for idx, (sname, sp, sval) in enumerate(sig_vs):
        sx = 85 + idx * 70
        sy = min_y if sp[0]==minus_n or any(set(p[1])=={sp[0],minus_n} for p in passives) else pls_y
        cv.two_pin(sname, sp, sval, sx, sy, sx, 430, ac_source=(sval == "0"))
        cv.ground(sx, 430)
        cv.node_label(sx, sy, sp[0])
        src_nodes[sp[0]] = (sx, sy)

    fb_n = 0
    load_n = 0
    for pname, pp, pval in passives:
        s = set(pp)
        if not joined and s == {minus_n, nc} and minus_n != "0" and nc != "0":
            cv.wire((120,top_y),(580,top_y),color=RAIL)
            cv.wire((120,min_y),(275,min_y))
            # Put the bias resistor in the vertical leg; keep feedback separate.
            if pp[0] == nc:
                cv.two_pin(pname,pp,pval,120,top_y,120,min_y)
            else:
                cv.two_pin(pname,pp,pval,120,min_y,120,top_y)
        elif s == {stage_out, "0"}:
            lx = out_x + load_n * 75
            load_n += 1
            if lx > out_x:
                cv.wire((out_x, oy), (lx, oy))
            cv.two_pin(pname, pp, pval, lx, oy, lx, 430)
            cv.ground(lx, 430)
        elif s == {stage_out, minus_n}:
            fy = 22 - fb_n * 46
            fb_n += 1
            cv.wire((275, min_y), (275, fy))
            cv.wire((out_x, oy), (out_x, fy))
            cv.two_pin(pname, pp, pval, 275, fy, out_x, fy)
        elif s == {op_out, minus_n}:
            fy = 105 - fb_n * 46
            fb_n += 1
            cv.wire((275, min_y), (275, fy))
            cv.wire((bx - 20, oy), (bx - 20, fy))
            cv.two_pin(pname, pp, pval, 275, fy, bx - 20, fy)
        elif s == {minus_n, "0"}:
            # Draw minus-to-ground horizontally to the left so it never crosses the + input wire below
            bias = any(set(p[1]) == {minus_n,nc} for p in passives) and nc != "0"
            if any(minus_n in row[1] and set(row[1]) & src_nodes.keys() for row in passives):
                cv.wire((275,min_y),(275,148))
                cv.two_pin(pname,pp,pval,148,148,275,148)
                cv.ground(148,148)
            elif bias:
                cv.two_pin(pname, pp, pval, 120, min_y, 0, min_y)
                cv.ground(0,min_y)
            else:
                cv.two_pin(pname, pp, pval, 145, min_y, 275, min_y)
                cv.ground(145, min_y)
        elif s == {plus_n, "0"}:
            cv.two_pin(pname, pp, pval, 275, pls_y, 275, 430, side=-1)
            cv.ground(275, 430)
        elif plus_n in s and (pp[0] in src_nodes or pp[1] in src_nodes):
            sn = pp[0] if pp[0] in src_nodes else pp[1]
            sx, sy = src_nodes[sn]
            cv.wire((sx, sy), (sx, pls_y))
            cv.two_pin(pname, pp, pval, sx, pls_y, 275, pls_y)
        elif minus_n in s and (pp[0] in src_nodes or pp[1] in src_nodes):
            sn = pp[0] if pp[0] in src_nodes else pp[1]
            sx, sy = src_nodes[sn]
            cv.wire((sx, sy), (sx, min_y))
            cv.two_pin(pname, pp, pval, sx, min_y, 275, min_y)
        else:
            # Auxiliary passive (e.g. pull-up to rail): place cleanly at left bottom without overlap
            cv.two_pin(pname, pp, pval, 150, 145, 275, 145)
            cv.node_label(150, 145, pp[0])
            cv.node_label(275, 145, pp[1])

    for node, y in ((plus_n,pls_y),(minus_n,min_y)):
        if node in src_nodes:
            sx, sy = src_nodes[node]
            cv.wire((sx, sy), (sx, y), (275, y))

    return cv.render()


def _differential_pair(rows):
    """Symmetrical textbook schematic for BJT/MOSFET differential pairs (with resistive,
    single-transistor active current source, or 2-transistor current-mirror tail)."""
    qs = [r for r in rows if r[0].startswith("Q")]
    ms = [r for r in rows if r[0].startswith("M")]
    if any(r[0].startswith("E") for r in rows):
        return None
    if 2 <= len(qs) <= 4 and not ms:
        devs = qs
        is_mos = False
    elif 2 <= len(ms) <= 4 and not qs:
        devs = ms
        is_mos = True
    else:
        return None

    # Find the matched differential input pair (q1, q2) sharing a tail node (directly or via Re1/Re2)
    q1 = q2 = None
    tail_node = None
    re1 = re2 = None
    for i in range(len(devs)):
        for j in range(i + 1, len(devs)):
            da, db = devs[i], devs[j]
            if da[2] != db[2]:
                continue
            ea, eb = da[1][2], db[1][2]
            ca, cb = da[1][0], db[1][0]
            ba, bb = da[1][1], db[1][1]
            # Skip diode-connected mirror reference devices as diff-pair halves
            if ba == ca or bb == cb or ba == bb:
                continue
            rem = [r for r in rows if r[0] not in (da[0], db[0])]
            if ea == eb and ea != "0":
                q1, q2, tail_node = da, db, ea
                break
            r_ea = [r for r in rem if r[0].startswith("R") and ea in r[1]]
            r_eb = [r for r in rem if r[0].startswith("R") and eb in r[1]]
            for ra in r_ea:
                na = ra[1][0] if ra[1][1] == ea else ra[1][1]
                for rb in r_eb:
                    nb = rb[1][0] if rb[1][1] == eb else rb[1][1]
                    if na == nb and na != "0":
                        q1, q2, tail_node, re1, re2 = da, db, na, ra, rb
                        break
                if tail_node:
                    break
            if tail_node:
                break
        if tail_node:
            break
    if not (q1 and q2 and tail_node):
        return None

    c1, b1, e1 = q1[1][:3]
    c2, b2, e2 = q2[1][:3]
    others = [r for r in rows if r[0] not in (q1[0], q2[0])]
    extra_devs = [d for d in devs if d[0] not in (q1[0], q2[0])]

    # Identify active tail transistor Q3 (collector/drain connected to tail_node) & optional mirror Q4
    tail_q = next((d for d in extra_devs if d[1][0] == tail_node), None)
    mirror_q = None
    if tail_q and len(extra_devs) == 2:
        cand_m = next(d for d in extra_devs if d[0] != tail_q[0])
        if cand_m[1][1] == tail_q[1][1]:
            mirror_q = cand_m
    if len(extra_devs) > (1 if tail_q and not mirror_q else (2 if mirror_q else 0)):
        return None

    # Identify positive / negative supply sources
    pos_v = neg_v = None
    pos_rail = neg_rail = None
    for r in others:
        if r[0].startswith("V") and "0" in r[1]:
            node = r[1][0] if r[1][1] == "0" else r[1][1]
            try:
                val = scalar(r[2]) * (1 if r[1][1] == "0" else -1)
            except ValueError:
                val = 0
            if val > 0 and pos_v is None and node not in (b1, b2):
                pos_v, pos_rail = r, node
            elif val < 0 and neg_v is None and node not in (b1, b2):
                neg_v, neg_rail = r, node

    drawn = {q1[0], q2[0]}
    for elem in (re1, re2, tail_q, mirror_q):
        if elem:
            drawn.add(elem[0])

    rc1 = next(
        (r for r in others if r[0] not in drawn and r[0][0] in "RL" and {r[1][0], r[1][1]} == {c1, pos_rail}),
        None,
    )
    rc2 = next(
        (r for r in others if r[0] not in drawn and r[0][0] in "RL" and {r[1][0], r[1][1]} == {c2, pos_rail}),
        None,
    )
    tail_elem = None
    tail_re = tail_rb_hi = tail_rb_lo = mirror_re = mirror_rref = None
    if tail_q:
        tq_b, tq_e = tail_q[1][1], tail_q[1][2]
        tail_re = next(
            (r for r in others if r[0] not in drawn and r[0].startswith("R") and tq_e in r[1] and ({r[1][0], r[1][1]} == {tq_e, neg_rail} or {r[1][0], r[1][1]} == {tq_e, "0"})),
            None,
        )
        if mirror_q:
            mq_c, mq_e = mirror_q[1][0], mirror_q[1][2]
            mirror_re = next(
                (r for r in others if r[0] not in drawn and r[0].startswith("R") and mq_e in r[1] and ({r[1][0], r[1][1]} == {mq_e, neg_rail} or {r[1][0], r[1][1]} == {mq_e, "0"})),
                None,
            )
            mirror_rref = next(
                (r for r in others if r[0] not in drawn and r[0].startswith("R") and mq_c in r[1] and ({r[1][0], r[1][1]} == {mq_c, pos_rail} or {r[1][0], r[1][1]} == {mq_c, "0"})),
                None,
            )
        else:
            tail_rb_lo = next(
                (r for r in others if r[0] not in drawn and r[0].startswith("R") and tq_b in r[1] and ({r[1][0], r[1][1]} == {tq_b, neg_rail} or (neg_rail is None and {r[1][0], r[1][1]} == {tq_b, "0"}))),
                None,
            )
            tail_rb_hi = next(
                (r for r in others if r[0] not in drawn and r[0].startswith("R") and tq_b in r[1] and r is not tail_rb_lo and ({r[1][0], r[1][1]} == {tq_b, "0"} or {r[1][0], r[1][1]} == {tq_b, pos_rail})),
                None,
            )
    else:
        tail_elem = next(
            (
                r
                for r in others
                if r[0] not in drawn
                and r[0][0] in "RI"
                and tail_node in r[1]
                and ({r[1][0], r[1][1]} == {tail_node, neg_rail} or {r[1][0], r[1][1]} == {tail_node, "0"})
            ),
            None,
        )

    for elem in (rc1, rc2, tail_elem, tail_re, tail_rb_hi, tail_rb_lo, mirror_re, mirror_rref):
        if elem:
            drawn.add(elem[0])

    rb1 = next(
        (r for r in others if r[0] not in drawn and r[0].startswith("R") and {r[1][0], r[1][1]} == {b1, "0"}),
        None,
    )
    rb2 = next(
        (r for r in others if r[0] not in drawn and r[0].startswith("R") and {r[1][0], r[1][1]} == {b2, "0"}),
        None,
    )
    vin1 = next(
        (r for r in others if r[0] not in drawn and r[0].startswith("V") and b1 in r[1]),
        None,
    )
    vin2 = next(
        (r for r in others if r[0] not in drawn and r[0].startswith("V") and b2 in r[1]),
        None,
    )
    for elem in (rb1, rb2, vin1, vin2, pos_v, neg_v):
        if elem:
            drawn.add(elem[0])

    leftovers = [r for r in others if r[0] not in drawn]
    if len(leftovers) > 4:
        return None

    has_active_tail = tail_q is not None
    top_y = 60
    q_y = 245
    q1_x, q2_x = 370, 630
    mid_x = 500
    tail_y = 395 if (re1 or re2) else 320
    bot_y = (675 if tail_re else 595) if has_active_tail else 545
    canvas_h = bot_y + (95 if leftovers else 55)
    cv = Canvas(1000, canvas_h)

    # Top supply rail
    if pos_rail:
        cv.wire((95, top_y), (q2_x, top_y), color=RAIL)
        cv.text(mid_x, top_y - 12, f"{pos_rail} ({pos_v[2]} V)" if pos_v else pos_rail, "middle", RAIL, 13, "bold")
    if pos_v:
        cv.two_pin(pos_v[0], pos_v[1], pos_v[2], 95, top_y, 95, 175, side=-1)
        cv.ground(95, 175)

    # Bottom negative rail
    if neg_rail:
        rail_end_x = max(mid_x, 560)
        cv.wire((95, bot_y), (rail_end_x, bot_y), color=RAIL)
        cv.text(rail_end_x + 12, bot_y + 4, f"{neg_rail} ({neg_v[2]} V)" if neg_v else neg_rail, "start", RAIL, 13, "bold")
    if neg_v:
        cv.two_pin(neg_v[0], neg_v[1], neg_v[2], 95, bot_y, 95, bot_y - 105, side=-1)
        cv.wire((95, bot_y - 105), (60, bot_y - 105))
        cv.ground(60, bot_y - 105)

    # Draw matched differential pair (Q2 mirrored facing Q1)
    if is_mos:
        cv.mosfet(q1[0], q1[1], q1[2], q1_x, q_y, mirror=False)
        cv.mosfet(q2[0], q2[1], q2[2], q2_x, q_y, mirror=True)
    else:
        cv.bjt(q1[0], q1[1], q1[2], q1_x, q_y, mirror=False)
        cv.bjt(q2[0], q2[1], q2[2], q2_x, q_y, mirror=True)

    # Collector / drain loads
    if rc1:
        cv.two_pin(rc1[0], rc1[1], rc1[2], q1_x, top_y, q1_x, q_y - 48, side=-1)
        cv.dot(q1_x, top_y, color=RAIL)
    elif c1 == pos_rail:
        cv.wire((q1_x, top_y), (q1_x, q_y - 48), color=RAIL)
    cv.node_label(q1_x, q_y - 48, c1, dx=-10, dy=6, anchor="end")

    if rc2:
        cv.two_pin(rc2[0], rc2[1], rc2[2], q2_x, top_y, q2_x, q_y - 48, side=1)
        cv.dot(q2_x, top_y, color=RAIL)
    elif c2 == pos_rail:
        cv.wire((q2_x, top_y), (q2_x, q_y - 48), color=RAIL)
    cv.node_label(q2_x, q_y - 48, c2, dx=10, dy=6, anchor="start")

    # Emitter / source degeneration and common tail bar
    if re1:
        cv.node_label(q1_x, q_y + 48, e1, dx=-10, dy=4, anchor="end")
        cv.two_pin(re1[0], re1[1], re1[2], q1_x, q_y + 48, q1_x, tail_y, side=-1)
    else:
        cv.wire((q1_x, q_y + 48), (q1_x, tail_y))
    if re2:
        cv.node_label(q2_x, q_y + 48, e2, dx=10, dy=4, anchor="start")
        cv.two_pin(re2[0], re2[1], re2[2], q2_x, q_y + 48, q2_x, tail_y, side=1)
    else:
        cv.wire((q2_x, q_y + 48), (q2_x, tail_y))
    cv.wire((q1_x, tail_y), (q2_x, tail_y))
    cv.node_label(mid_x, tail_y, tail_node, dx=8, dy=-10)

    # Tail stage: active transistor current source (+ optional bias divider or mirror Q4) OR tail resistor/I
    if tail_q:
        tq_y = tail_y + 100
        if is_mos:
            cv.mosfet(tail_q[0], tail_q[1], tail_q[2], mid_x, tq_y, mirror=False)
        else:
            cv.bjt(tail_q[0], tail_q[1], tail_q[2], mid_x, tq_y, mirror=False)
        cv.wire((mid_x, tail_y), (mid_x, tq_y - 48))
        if tail_re:
            cv.node_label(mid_x, tq_y + 48, tail_q[1][2], dx=10, dy=4)
            cv.two_pin(tail_re[0], tail_re[1], tail_re[2], mid_x, tq_y + 48, mid_x, bot_y, side=1)
            if "0" in tail_re[1]:
                cv.ground(mid_x, bot_y)
            else:
                cv.dot(mid_x, bot_y, color=RAIL)
        else:
            cv.wire((mid_x, tq_y + 48), (mid_x, bot_y), color=RAIL if neg_rail else INK)
            if neg_rail:
                cv.dot(mid_x, bot_y, color=RAIL)
            else:
                cv.ground(mid_x, bot_y)

        tq_bx = mid_x - 70
        cv.node_label(tq_bx, tq_y, tail_q[1][1], dx=-8, dy=-10, anchor="end")
        if mirror_q:
            mq_x = 320
            if is_mos:
                cv.mosfet(mirror_q[0], mirror_q[1], mirror_q[2], mq_x, tq_y, mirror=True)
            else:
                cv.bjt(mirror_q[0], mirror_q[1], mirror_q[2], mq_x, tq_y, mirror=True)
            cv.wire((mq_x + 70, tq_y), (tq_bx, tq_y))
            cv.wire((mq_x, tq_y - 48), (mq_x, tq_y - 68), (mq_x + 70, tq_y - 68), (mq_x + 70, tq_y))
            if mirror_re:
                cv.two_pin(mirror_re[0], mirror_re[1], mirror_re[2], mq_x, tq_y + 48, mq_x, bot_y, side=-1)
                cv.dot(mq_x, bot_y, color=RAIL)
            else:
                cv.wire((mq_x, tq_y + 48), (mq_x, bot_y), color=RAIL)
                cv.dot(mq_x, bot_y, color=RAIL)
            if mirror_rref:
                cv.two_pin(mirror_rref[0], mirror_rref[1], mirror_rref[2], mq_x, tq_y - 48, mq_x, tq_y - 140, side=-1)
                if "0" in mirror_rref[1]:
                    cv.ground(mq_x, tq_y - 140)
                else:
                    cv.text(mq_x, tq_y - 150, f"+{pos_rail}", "middle", RAIL, 12, "bold")
        else:
            div_x = 340
            if tail_rb_lo or tail_rb_hi:
                cv.wire((div_x, tq_y), (tq_bx, tq_y))
                cv.dot(div_x, tq_y)
            if tail_rb_lo:
                cv.two_pin(tail_rb_lo[0], tail_rb_lo[1], tail_rb_lo[2], div_x, tq_y, div_x, bot_y, side=-1)
                if neg_rail and neg_rail in tail_rb_lo[1]:
                    cv.dot(div_x, bot_y, color=RAIL)
                else:
                    cv.ground(div_x, bot_y)
            if tail_rb_hi:
                top_b = tq_y - 90
                cv.two_pin(tail_rb_hi[0], tail_rb_hi[1], tail_rb_hi[2], div_x, top_b, div_x, tq_y, side=-1)
                if "0" in tail_rb_hi[1]:
                    cv.wire((div_x, top_b), (div_x - 32, top_b))
                    cv.ground(div_x - 32, top_b)
                elif pos_rail in tail_rb_hi[1]:
                    cv.text(div_x, top_b - 10, f"+{pos_rail}", "middle", RAIL, 12, "bold")
    elif tail_elem:
        cv.two_pin(tail_elem[0], tail_elem[1], tail_elem[2], mid_x, tail_y, mid_x, bot_y, side=1)
        if "0" in tail_elem[1]:
            cv.ground(mid_x, bot_y)
        else:
            cv.dot(mid_x, bot_y, color=RAIL)

    # Left input (b1)
    b1_x = q1_x - 70
    cv.node_label(b1_x, q_y, b1, dx=-8, dy=-12, anchor="end")
    if rb1:
        cv.wire((b1_x, q_y), (255, q_y))
        cv.two_pin(rb1[0], rb1[1], rb1[2], 255, q_y, 255, 370, side=1)
        cv.ground(255, 370)
    if vin1:
        cv.wire((255 if rb1 else b1_x, q_y), (175, q_y))
        cv.two_pin(vin1[0], vin1[1], vin1[2], 175, q_y, 175, 370, side=-1, ac_source=(vin1[2] == "0"))
        cv.ground(175, 370)

    # Right input (b2)
    b2_x = q2_x + 70
    cv.node_label(b2_x, q_y, b2, dx=8, dy=-12, anchor="start")
    if rb2:
        cv.wire((b2_x, q_y), (745, q_y))
        cv.two_pin(rb2[0], rb2[1], rb2[2], 745, q_y, 745, 370, side=-1)
        cv.ground(745, 370)
    if vin2:
        cv.wire((745 if rb2 else b2_x, q_y), (825, q_y))
        cv.two_pin(vin2[0], vin2[1], vin2[2], 825, q_y, 825, 370, side=1, ac_source=(vin2[2] == "0"))
        cv.ground(825, 370)

    # Render any auxiliary elements below the main schematic without collisions
    for idx, (ename, ep, eval_) in enumerate(leftovers):
        lx = 160 + idx * 215
        ly = bot_y + 52
        cv.two_pin(ename, ep, eval_, lx, ly, lx + 140, ly)
        cv.node_label(lx, ly, ep[0])
        cv.node_label(lx + 140, ly, ep[1])

    return cv.render()


def general_svg(rows):
    """Render any valid SPICE netlist with real electronic symbols and true channel-routed wires.

    Dedicated empty vertical gutters between columns and dedicated empty horizontal routing
    channels between rows ensure EVERY shared signal net is physically wired WITHOUT ever
    slicing through a component symbol.
    """
    from .feedback_layout import buffered_network, mirror_bank
    from .stage_layout import cascade

    specialized = (
        buffered_network(rows, Canvas())
        or mirror_bank(rows, Canvas())
        or _single_transistor_extended(rows)
        or _single_transistor_current_source(rows)
        or cascade(rows, Canvas())
        or _differential_pair(rows)
        or _opamp_push_pull(rows)
        or _opamp_circuit(rows)
    )
    if specialized:
        return specialized

    pos_rails, neg_rails = {}, {}
    rail_v_names = set()
    for name, pins, val in rows:
        if name.startswith("V") and "0" in pins:
            node = pins[0] if pins[1] == "0" else pins[1]
            try:
                v = scalar(val) * (1 if pins[0] == node else -1)
            except ValueError:
                v = 0
            if v > 0 and node.lower() not in ("in", "vin", "sig"):
                pos_rails[node] = f"+{v:g} V"
                rail_v_names.add(name)
            elif v < 0:
                neg_rails[node] = f"{v:g} V"
                rail_v_names.add(name)

    adj = defaultdict(list)
    for idx, (name, pins, _) in enumerate(rows):
        for n in pins:
            if n != "0" and n not in pos_rails and n not in neg_rails:
                adj[n].append(idx)

    dist = {}
    q = deque()
    for idx, (name, pins, _) in enumerate(rows):
        if name[0] in ("V", "I") and name not in rail_v_names:
            dist[idx] = 0
            q.append(idx)
    if not q:
        for idx, (name, _, _) in enumerate(rows):
            if name[0] in ("V", "I"):
                dist[idx] = 0
                q.append(idx)
    while q:
        cur = q.popleft()
        for n in rows[cur][1]:
            for nxt in adj.get(n, ()):
                if nxt not in dist:
                    dist[nxt] = dist[cur] + 1
                    q.append(nxt)
    ordered = sorted(
        range(len(rows)),
        key=lambda i: (rows[i][0] in rail_v_names, dist.get(i, 99), rows[i][0][0] not in "VI", rows[i][0]),
    )

    cols = min(4, max(2, len(rows)))
    # Wide cell pitch reserves clear empty vertical gutters (x_gutter) between columns and
    # clear empty horizontal routing channels (y_channel) between rows so wires NEVER cross symbols.
    col_w, row_h = 265, 255
    x0, y0 = 145, 130
    n_rows = (len(ordered) + cols - 1) // cols
    width = max(620, x0 + (cols - 1) * col_w + 175)
    height = max(360, y0 + (n_rows - 1) * row_h + 175)
    cv = Canvas(width, height)

    net_palette = ("#00796d", "#1d5b8c", "#9a4a1a", "#664085", "#2b6e3f", "#8c3b5b", "#3d5a80")
    signal_nets = sorted(
        {n for _, pins, _ in rows for n in pins if n != "0" and n not in pos_rails and n not in neg_rails}
    )
    net_color = {n: net_palette[i % len(net_palette)] for i, n in enumerate(signal_nets)}
    # Store (px, py, col, row, exit_dir) for each pin on every signal net
    net_pins = defaultdict(list)

    def _port(node, px, py, col, row, *, exit_dir="right", align="start", dx=8, dy=0, prefix="", top_pin=False):
        if node == "0":
            if top_pin:
                cv.wire((px, py), (px + 44, py))
                cv.ground(px + 44, py)
            else:
                cv.ground(px, py)
            return
        if node in pos_rails:
            cv.wire((px, py), (px, py - 14), color=RAIL)
            cv.wire((px - 10, py - 14), (px + 10, py - 14), color=RAIL, width=2.4)
            cv.text(px, py - 20, f"{node} ({pos_rails[node]})", "middle", RAIL, 11, "bold")
            return
        if node in neg_rails:
            cv.wire((px, py), (px, py + 14), color=RAIL)
            cv.wire((px - 10, py + 14), (px + 10, py + 14), color=RAIL, width=2.4)
            cv.text(px, py + 28, f"{node} ({neg_rails[node]})", "middle", RAIL, 11, "bold")
            return
        col_hex = net_color.get(node, TEAL)
        cv.dot(px, py, color=col_hex)
        cv.text(px + dx, py + dy, f"{prefix}{node}", align, col_hex, 12, "bold")
        net_pins[node].append((px, py, col, row, exit_dir))

    for slot, ridx in enumerate(ordered):
        name, pins, val = rows[ridx]
        col = slot % cols
        row = slot // cols
        cx = x0 + col * col_w
        cy = y0 + row * row_h
        k = name[0]

        if k == "Q":
            cv.bjt(name, pins, val, cx + 12, cy)
            c, b, e = pins
            _port(c, cx + 12, cy - 48, col, row, exit_dir="right", dx=8, dy=-6, prefix="C:", top_pin=True)
            _port(b, cx - 58, cy, col, row, exit_dir="left", align="end", dx=4, dy=-17, prefix="B:")
            _port(e, cx + 12, cy + 48, col, row, exit_dir="right", dx=8, dy=14, prefix="E:")
        elif k == "M":
            cv.mosfet(name, pins, val, cx + 12, cy)
            d_n, g_n, s_n, b_n = pins
            _port(d_n, cx + 12, cy - 48, col, row, exit_dir="right", dx=8, dy=-6, prefix="D:", top_pin=True)
            _port(g_n, cx - 58, cy, col, row, exit_dir="left", align="end", dx=4, dy=-17, prefix="G:")
            _port(s_n, cx + 12, cy + 48, col, row, exit_dir="right", dx=8, dy=14, prefix="S:")
        elif k == "E":
            cv.opamp(name, pins, val, cx, cy)
            out_n, ref_n, plus_n, minus_n = pins
            _port(minus_n, cx - 65, cy - 26, col, row, exit_dir="left", align="end", dx=-8, dy=-6, prefix="-:")
            _port(plus_n, cx - 65, cy + 26, col, row, exit_dir="left", align="end", dx=-8, dy=14, prefix="+:")
            _port(out_n, cx + 65, cy, col, row, exit_dir="right", dx=8, dy=-6, prefix="out:")
            if ref_n != "0":
                cv.text(cx, cy + 72, f"ref:{ref_n}", "middle", TEAL, 11)
        else:
            y1, y2 = cy - 42, cy + 42
            is_ac = k == "V" and val == "0"
            cv.two_pin(name, pins, val, cx, y1, cx, y2, ac_source=is_ac)
            _port(pins[0], cx, y1, col, row, exit_dir="right", dx=8, dy=-6, top_pin=True)
            _port(pins[1], cx, y2, col, row, exit_dir="right", dx=8, dy=14)

    # Channel-and-gutter orthogonal router: every vertical wire runs strictly inside empty
    # inter-column gutters (cx + 108..148) and every horizontal trunk runs strictly inside
    # empty inter-row channels (cy + 88..150), guaranteeing ZERO wires slice through symbols.
    gutter_use = defaultdict(int)
    channel_use = defaultdict(int)
    for net_name in signal_nets:
        pts = net_pins.get(net_name, [])
        if len(pts) < 2:
            continue
        col_hex = net_color[net_name]
        # Pick the empty horizontal channel directly below the lowest-index row touched by this net
        base_row = min(p[3] for p in pts)
        ch_slot = channel_use[base_row]
        channel_use[base_row] += 1
        lane_y = y0 + base_row * row_h + 90 + (ch_slot % 7) * 9

        trunk_xs = []
        for px, py, col, row, exit_dir in pts:
            # Choose clear vertical gutter on the pin's exit side (never crossing component body!)
            g_col = col if exit_dir == "right" else (col - 1)
            g_slot = gutter_use[g_col]
            gutter_use[g_col] += 1
            if g_col < 0:
                gx = 24 + (g_slot % 5) * 8
            else:
                gx = x0 + g_col * col_w + 105 + (g_slot % 6) * 8
            cv.wire((px, py), (gx, py), (gx, lane_y), color=col_hex, width=1.6)
            cv.dot(gx, lane_y, color=col_hex)
            trunk_xs.append(gx)
        if trunk_xs:
            cv.wire((min(trunk_xs), lane_y), (max(trunk_xs), lane_y), color=col_hex, width=1.6)

    return cv.render()

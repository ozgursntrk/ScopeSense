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

    def put(self, s):
        self.parts.append(s)

    def wire(self, *points, color=INK, width=None):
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
            self.text(x1 + side * 25, v + 13, disp_val, anchor, ACCENT, 12)
        else:
            self.text(u, min(y1, y2) - 18 * side, f"{name}  {disp_val}", "middle", ACCENT, 13)

    def bjt(self, name, nodes, model, x, y, *, mirror=False):
        """Draw NPN/PNP BJT centered at (x, y). Pins: C=(x,y-48), B=(x-70*s,y), E=(x,y+48)."""
        s = -1 if mirror else 1
        pnp = model == "QPNP"
        self.put(
            f'<g data-element="{escape(name)}" data-nodes="{escape(" ".join(nodes))}" '
            f'transform="translate({x:g} {y:g}) scale({s} 1)">'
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
        self.text(x + 30 * s, y - 4, name, anchor, INK, 14, "bold")
        self.text(x + 30 * s, y + 13, model, anchor, ACCENT, 12)

    def mosfet(self, name, nodes, model, x, y, *, mirror=False):
        """Draw NMOS/PMOS centered at (x, y). Pins: D=(x,y-48), G=(x-70*s,y), S=(x,y+48)."""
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
        self.wire((-25, 0), (0, 0), (0, 18))
        arrow = "M-10 0 L-21 -5 V5 Z" if pmos else "M-22 0 L-11 -5 V5 Z"
        self.put(f'<path d="{arrow}" fill="{INK}"/>')
        self.put("</g>")
        anchor = "end" if mirror else "start"
        self.text(x + 30 * s, y - 4, name, anchor, INK, 14, "bold")
        self.text(x + 30 * s, y + 13, model, anchor, ACCENT, 12)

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
        self.put("</g>")
        self.text(x - 40, y - 20, "−", "middle", INK, 20, "bold")
        self.text(x - 40, y + 33, "+", "middle", INK, 18, "bold")
        self.text(x - 4, y - 2, name, "middle", TEAL, 13, "bold")
        self.text(x - 4, y + 15, val, "middle", ACCENT, 11)

    def render(self):
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width:g}" height="{self.height:g}" '
            f'viewBox="0 0 {self.width:g} {self.height:g}">'
            f'<g fill="none" stroke="{INK}" stroke-width="2.2" '
            f'stroke-linejoin="round" stroke-linecap="round">{"".join(self.parts)}</g></svg>'
        )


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

    if any(r[0][0] not in "RCLV" for r in external) or len(external) > 10:
        return None

    cv = Canvas(920, 480)
    ox, oy = 530, 260
    cv.opamp(op_name, op_nodes, op_val, ox, oy)
    min_x, min_y = ox - 65, oy - 26
    pls_x, pls_y = ox - 65, oy + 26
    out_x, out_y = ox + 65, oy

    cv.wire((out_x, out_y), (740, out_y))
    cv.node_label(740, out_y, out_n)
    if minus_n != "0":
        cv.wire((min_x, min_y), (370, min_y))
        cv.node_label(370, min_y, minus_n, dx=-10, dy=-12, anchor="end")
    else:
        cv.ground(min_x, min_y)
    if plus_n != "0":
        cv.wire((pls_x, pls_y), (370, pls_y))
        cv.node_label(370, pls_y, plus_n, dx=-10, dy=18, anchor="end")
    else:
        cv.wire((pls_x, pls_y), (pls_x - 30, pls_y))
        cv.ground(pls_x - 30, pls_y)

    fb_level = 0
    in_slot = 0
    out_load = 0
    other_y = 400
    sources = [r for r in external if r[0].startswith("V")]
    passives = [r for r in external if not r[0].startswith("V")]
    src_nodes = {}
    for idx, (sname, sp, sval) in enumerate(sources):
        sx = 85 + idx * 80
        sy = 234 + idx * 52
        if sp[1] == "0":
            cv.two_pin(sname, sp, sval, sx, sy, sx, 385, ac_source=True)
            cv.ground(sx, 385)
            cv.node_label(sx, sy, sp[0])
            src_nodes[sp[0]] = (sx, sy)
        else:
            cv.two_pin(sname, sp, sval, sx, sy, sx, 385, ac_source=True)
            cv.node_label(sx, sy, sp[0])
            cv.node_label(sx, 385, sp[1])
            src_nodes[sp[0]] = (sx, sy)

    for pname, pp, pval in passives:
        a, b = pp
        s = {a, b}
        if s == {out_n, minus_n}:
            fy = 135 - fb_level * 58
            fb_level += 1
            cv.wire((370, min_y), (370, fy))
            cv.wire((740, out_y), (740, fy))
            cv.two_pin(pname, pp, pval, 370, fy, 740, fy)
        elif s == {minus_n, "0"}:
            cv.two_pin(pname, pp, pval, 370, min_y, 370, 385, side=-1)
            cv.ground(370, 385)
        elif s == {plus_n, "0"}:
            cv.two_pin(pname, pp, pval, 370, pls_y, 370, 385, side=-1)
            cv.ground(370, 385)
        elif s == {out_n, "0"}:
            lx = 740 + out_load * 85
            out_load += 1
            if lx > 740:
                cv.wire((740, out_y), (lx, out_y))
            cv.two_pin(pname, pp, pval, lx, out_y, lx, 385)
            cv.ground(lx, 385)
        elif minus_n in s and (a in src_nodes or b in src_nodes):
            sn = a if a in src_nodes else b
            sx, sy = src_nodes[sn]
            cv.wire((sx, sy), (sx, min_y))
            cv.two_pin(pname, pp, pval, sx, min_y, 370, min_y)
        elif plus_n in s and (a in src_nodes or b in src_nodes):
            sn = a if a in src_nodes else b
            sx, sy = src_nodes[sn]
            cv.wire((sx, sy), (sx, pls_y))
            cv.two_pin(pname, pp, pval, sx, pls_y, 370, pls_y)
        else:
            # Draw remaining RC filter / feedback elements cleanly with explicit node labels
            x1 = 150 + (in_slot % 3) * 210
            y1 = other_y if in_slot >= 3 else 75 + in_slot * 48
            in_slot += 1
            cv.two_pin(pname, pp, pval, x1, y1, x1 + 140, y1)
            if a == "0":
                cv.ground(x1, y1)
            else:
                cv.node_label(x1, y1, a)
            if b == "0":
                cv.ground(x1 + 140, y1)
            else:
                cv.node_label(x1 + 140, y1, b)

    # Connect direct wire if a source directly drives plus_n or minus_n
    if plus_n in src_nodes and not any(plus_n in p[1] for p in passives):
        sx, sy = src_nodes[plus_n]
        cv.wire((sx, sy), (sx, pls_y), (370, pls_y))
    if minus_n in src_nodes and not any(minus_n in p[1] for p in passives):
        sx, sy = src_nodes[minus_n]
        cv.wire((sx, sy), (sx, min_y), (370, min_y))

    return cv.render()


def general_svg(rows):
    """Render any valid SPICE netlist with real electronic symbols and rail/ground bus wiring."""
    # Try specialized topological renderers first
    specialized = _single_transistor_extended(rows) or _opamp_circuit(rows)
    if specialized:
        return specialized

    # General topological left-to-right layout with real symbols (no plain rectangles!)
    # Identify positive/negative DC supply rails vs signal sources
    pos_rails, neg_rails = set(), set()
    for name, pins, val in rows:
        if name.startswith("V") and "0" in pins:
            node = pins[0] if pins[1] == "0" else pins[1]
            try:
                v = scalar(val) * (1 if pins[0] == node else -1)
            except ValueError:
                v = 0
            if v > 0 and node.lower() not in ("in", "vin", "sig"):
                pos_rails.add(node)
            elif v < 0:
                neg_rails.add(node)

    # Order components by BFS distance from voltage sources for left-to-right signal flow
    adj = defaultdict(list)
    for idx, (name, pins, _) in enumerate(rows):
        for n in pins:
            if n != "0" and n not in pos_rails and n not in neg_rails:
                adj[n].append(idx)

    dist = {}
    q = deque()
    for idx, (name, pins, _) in enumerate(rows):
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
        key=lambda i: (dist.get(i, 99), rows[i][0][0] not in "VI", rows[i][0]),
    )

    cols = min(5, max(2, (len(rows) + 2) // 2))
    col_w, row_h = 200, 175
    n_rows = (len(ordered) + cols - 1) // cols
    width = max(720, 100 + cols * col_w)
    height = max(360, 130 + n_rows * row_h)
    cv = Canvas(width, height)

    # Top supply rail bus & bottom ground bus
    top_y = 42
    bot_y = height - 48
    if pos_rails:
        cv.wire((50, top_y), (width - 50, top_y), color=RAIL)
        cv.text(56, top_y - 10, "Supply rail: " + ", ".join(sorted(pos_rails)), "start", RAIL, 12, "bold")
    cv.wire((50, bot_y), (width - 50, bot_y), color=INK)
    cv.ground(width / 2, bot_y)

    for slot, ridx in enumerate(ordered):
        name, pins, val = rows[ridx]
        col = slot % cols
        row = slot // cols
        cx = 120 + col * col_w
        cy = 125 + row * row_h
        k = name[0]

        if k == "Q":
            cv.bjt(name, pins, val, cx + 25, cy)
            c, b, e = pins
            cv.node_label(cx + 25, cy - 48, f"C:{c}")
            cv.node_label(cx - 45, cy, f"B:{b}", dx=-6, dy=-10, anchor="end")
            if e == "0":
                cv.ground(cx + 25, cy + 48)
            else:
                cv.node_label(cx + 25, cy + 48, f"E:{e}", dx=8, dy=14)
        elif k == "M":
            cv.mosfet(name, pins, val, cx + 25, cy)
            d_n, g_n, s_n, b_n = pins
            cv.node_label(cx + 25, cy - 48, f"D:{d_n}")
            cv.node_label(cx - 45, cy, f"G:{g_n}", dx=-6, dy=-10, anchor="end")
            if s_n == "0":
                cv.ground(cx + 25, cy + 48)
            else:
                cv.node_label(cx + 25, cy + 48, f"S:{s_n}", dx=8, dy=14)
            if b_n != s_n:
                cv.text(cx + 25, cy + 68, f"B:{b_n}", "middle", TEAL, 11)
        elif k == "E":
            cv.opamp(name, pins, val, cx + 10, cy)
            out_n, ref_n, plus_n, minus_n = pins
            cv.node_label(cx - 55, cy - 26, f"−:{minus_n}", dx=-6, dy=-8, anchor="end")
            cv.node_label(cx - 55, cy + 26, f"+:{plus_n}", dx=-6, dy=14, anchor="end")
            cv.node_label(cx + 75, cy, f"out:{out_n}", dx=6, dy=-6)
            if ref_n != "0":
                cv.text(cx + 10, cy + 72, f"ref:{ref_n}", "middle", TEAL, 11)
        else:
            y1, y2 = cy - 46, cy + 46
            is_ac = k == "V" and val == "0"
            cv.two_pin(name, pins, val, cx, y1, cx, y2, ac_source=is_ac)
            if pins[0] in pos_rails and row == 0:
                cv.wire((cx, y1), (cx, top_y), color=RAIL)
                cv.dot(cx, top_y, color=RAIL)
                cv.text(cx + 6, y1 - 6, pins[0], "start", RAIL, 12, "bold")
            elif pins[0] == "0":
                cv.ground(cx, y1)
            else:
                cv.node_label(cx, y1, pins[0])

            if pins[1] == "0":
                if row == n_rows - 1:
                    cv.wire((cx, y2), (cx, bot_y))
                    cv.dot(cx, bot_y, color=INK)
                else:
                    cv.ground(cx, y2)
            else:
                cv.node_label(cx, y2, pins[1], dx=8, dy=14)

    return cv.render()

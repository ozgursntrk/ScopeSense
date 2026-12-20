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
        # Crisp vector minus & plus glyphs (never font/charset-dependent)
        self.wire((-43, -26), (-33, -26), width=2.2)
        self.wire((-43, 26), (-33, 26), width=2.2)
        self.wire((-38, 21), (-38, 31), width=2.2)
        self.put("</g>")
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
            if other and pin_counts[other] == 1:
                rail_sources.append((r, rv))
                continue
            sources.append(r)

    passives = [r for r in external if not r[0].startswith("V")]

    # Detect a series output element between E's output pin and an outer feedback/load node
    # (e.g. improved precision rectifier D2: n_6 -> out with R2/D1 feedback, OR simple precision
    # rectifier D1: n_out -> out where out feeds directly back to minus_n with load R1 -> 0).
    out_series_idx = None
    eff_out = out_n
    direct_fb = any(
        {p[1][0], p[1][1]} == {out_n, minus_n} and not p[0].startswith("D") for p in passives
    )
    if not direct_fb:
        for idx, (pname, pp, _) in enumerate(passives):
            if out_n in pp and "0" not in pp:
                cand = pp[0] if pp[1] == out_n else pp[1]
                if cand != plus_n and (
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
    for idx, (_, pp, _) in enumerate(passives):
        if idx in drawn or idx == out_series_idx:
            continue
        a, b = pp
        sn = a if a in src_set else (b if b in src_set else None)
        mid = b if sn == a else a
        if sn and mid not in ("0", minus_n, plus_n, out_n, eff_out) and len(node_map[mid]) == 2:
            other_idx = next(j for j in node_map[mid] if j != idx)
            if other_idx not in drawn and other_idx != out_series_idx:
                opp = passives[other_idx][1]
                target = opp[0] if opp[1] == mid else opp[1]
                if target in (minus_n, plus_n):
                    series_in_pairs.append((idx, other_idx, sn, mid, target))
                    drawn.add(idx)
                    drawn.add(other_idx)

    if out_series_idx is not None:
        drawn.add(out_series_idx)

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
    ox, oy = 520, 275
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
        stem_y = oy - 34 if is_pos else oy + 34
        cv.put(f'<g data-element="{escape(rname)}" data-nodes="{escape(" ".join(rpins))}">')
        cv.wire((ox + dx, stem_y), (ox + dx, ry), color=RAIL)
        cv.dot(ox + dx, ry, color=RAIL)
        lbl = f"{rname} (GND)" if rv == 0 else f"{rname} ({'+' if rv > 0 else ''}{rv:g} V)"
        cv.text(ox + dx + 10, ry + 4, lbl, "start", RAIL, 12, "bold")
        cv.put("</g>")

    eff_out_x = 795 if out_series_idx is not None else 750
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
        cv.ground(min_x, min_y)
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

    for idx, (sname, sp, sval) in enumerate(sources):
        sx = 85 + idx * 82
        sy = 215 + idx * 58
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

    for idx, other_idx, sn, mid, target in series_in_pairs:
        pname, pp, pval = passives[idx]
        oname, opp, oval = passives[other_idx]
        ty = min_y if target == minus_n else pls_y
        sx, sy = src_nodes[sn]
        mx = (sx + 360) / 2
        cv.wire((sx, sy), (sx, ty))
        _oriented_two_pin(pname, pp, pval, sx, ty, sn, mx, ty)
        cv.node_label(mx, ty, mid)
        _oriented_two_pin(oname, opp, oval, mx, ty, mid, 360, ty)

    min_branch = 0
    for idx, (pname, pp, pval) in enumerate(passives):
        if idx in handled_roles or idx in aux_indices:
            continue
        a, b = pp
        s = {a, b}
        if s == {eff_out, minus_n} or s == {out_n, minus_n}:
            fy = 140 - fb_level * 56
            fb_level += 1
            rx = eff_out_x if eff_out in s else out_x + 25
            cv.wire((360, min_y), (360, fy))
            cv.wire((rx, out_y), (rx, fy))
            _oriented_two_pin(pname, pp, pval, 360, fy, minus_n, rx, fy)
        elif s == {eff_out, plus_n} or s == {out_n, plus_n}:
            fy = 385 + pos_fb_level * 52
            pos_fb_level += 1
            rx = eff_out_x if eff_out in s else out_x + 25
            cv.wire((360, pls_y), (360, fy))
            cv.wire((rx, out_y), (rx, fy))
            _oriented_two_pin(pname, pp, pval, 360, fy, plus_n, rx, fy, side=-1)
        elif s == {eff_out, "0"}:
            lx = eff_out_x + out_load * 82
            out_load += 1
            if lx > eff_out_x:
                cv.wire((eff_out_x, out_y), (lx, out_y))
            _oriented_two_pin(pname, pp, pval, lx, out_y, eff_out, lx, 425)
            cv.ground(lx, 425)
        elif s == {minus_n, "0"}:
            # Draw minus-to-ground horizontally to the left so it never crosses the + input line below
            _oriented_two_pin(pname, pp, pval, 215, min_y, "0", 360, min_y)
            cv.ground(215, min_y)
        elif s == {plus_n, "0"}:
            px = 385 if any({p[1][0], p[1][1]} == {minus_n, "0"} for p in passives) else 360
            if px != 360:
                cv.wire((360, pls_y), (px, pls_y))
            _oriented_two_pin(pname, pp, pval, px, pls_y, plus_n, px, 425, side=-1)
            cv.ground(px, 425)
        elif minus_n in s and (a in src_nodes or b in src_nodes):
            sn = a if a in src_nodes else b
            sx, sy = src_nodes[sn]
            by = min_y - min_branch * 46
            min_branch += 1
            cv.wire((sx, sy), (sx, by))
            _oriented_two_pin(pname, pp, pval, sx, by, sn, 345, by)
            cv.wire((345, by), (345, min_y), (360, min_y))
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

    # Connect direct wire if a source directly drives plus_n or minus_n
    if plus_n in src_nodes and not any(plus_n in p[1] for p in passives):
        sx, sy = src_nodes[plus_n]
        cv.wire((sx, sy), (sx, pls_y), (360, pls_y))
    if minus_n in src_nodes and not any(minus_n in p[1] for p in passives):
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
    if nb != op_out or pb != op_out or ne != pe or ne == "0":
        return None
    stage_out = ne
    others = [r for r in rows if r[0] not in (op_name, npn[0], pnp[0])]

    pos_v = next((r for r in others if r[0].startswith("V") and nc in r[1] and "0" in r[1]), None)
    neg_v = next((r for r in others if r[0].startswith("V") and pc in r[1] and "0" in r[1]), None)
    sig_vs = [r for r in others if r[0].startswith("V") and r not in (pos_v, neg_v)]
    passives = [r for r in others if not r[0].startswith("V")]

    cv = Canvas(1020, 560)
    top_y, bot_y = 60, 500
    ox, oy = 420, 275
    qx = 735
    out_x = 845
    min_y, pls_y = oy - 26, oy + 26

    # Supply rails
    cv.wire((580, top_y), (qx, top_y), color=RAIL)
    cv.text(585, top_y - 10, f"+{nc}" + (f" ({pos_v[2]} V)" if pos_v else ""), "start", RAIL, 12, "bold")
    cv.wire((580, bot_y), (qx, bot_y), color=RAIL)
    cv.text(585, bot_y + 18, f"-{pc}" + (f" ({neg_v[2]} V)" if neg_v else ""), "start", RAIL, 12, "bold")
    if pos_v:
        cv.put(f'<g data-element="{escape(pos_v[0])}" data-nodes="{escape(" ".join(pos_v[1]))}">')
        cv.dot(580, top_y, color=RAIL)
        cv.put("</g>")
    if neg_v:
        cv.put(f'<g data-element="{escape(neg_v[0])}" data-nodes="{escape(" ".join(neg_v[1]))}">')
        cv.dot(580, bot_y, color=RAIL)
        cv.put("</g>")

    # Op-Amp & complementary push-pull pair
    cv.opamp(op_name, op_nodes, op_val, ox, oy)
    cv.bjt(npn[0], npn[1], npn[2], qx, 175)
    cv.bjt(pnp[0], pnp[1], pnp[2], qx, 385)

    # Collectors to rails, emitters joined at stage_out, bases driven by op_out
    cv.wire((qx, top_y), (qx, 127), color=RAIL)
    cv.dot(qx, top_y, color=RAIL)
    cv.wire((qx, 433), (qx, bot_y), color=RAIL)
    cv.dot(qx, bot_y, color=RAIL)
    cv.wire((qx, 223), (qx, 337))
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
        sy = 301
        cv.two_pin(sname, sp, sval, sx, sy, sx, 430, ac_source=(sval == "0"))
        cv.ground(sx, 430)
        cv.node_label(sx, sy, sp[0])
        src_nodes[sp[0]] = (sx, sy)

    fb_n = 0
    load_n = 0
    for pname, pp, pval in passives:
        s = set(pp)
        if s == {stage_out, "0"}:
            lx = out_x + load_n * 75
            load_n += 1
            if lx > out_x:
                cv.wire((out_x, oy), (lx, oy))
            cv.two_pin(pname, pp, pval, lx, oy, lx, 430)
            cv.ground(lx, 430)
        elif s == {stage_out, minus_n}:
            fy = 105 - fb_n * 42
            fb_n += 1
            cv.wire((275, min_y), (275, fy))
            cv.wire((out_x, oy), (out_x, fy))
            cv.two_pin(pname, pp, pval, 275, fy, out_x, fy)
        elif s == {op_out, minus_n}:
            fy = 145 - fb_n * 42
            fb_n += 1
            cv.wire((275, min_y), (275, fy))
            cv.wire((bx - 20, oy), (bx - 20, fy))
            cv.two_pin(pname, pp, pval, 275, fy, bx - 20, fy)
        elif s == {minus_n, "0"}:
            # Draw minus-to-ground horizontally to the left so it never crosses the + input wire below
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

    if plus_n in src_nodes and not any(plus_n in p[1] for p in passives):
        sx, sy = src_nodes[plus_n]
        cv.wire((sx, sy), (sx, pls_y), (275, pls_y))

    return cv.render()


def _differential_pair(rows):
    """Symmetrical textbook schematic for 2-BJT or 2-MOSFET differential (long-tailed) pairs."""
    qs = [r for r in rows if r[0].startswith("Q")]
    ms = [r for r in rows if r[0].startswith("M")]
    if len(qs) == 2 and not ms and not any(r[0].startswith("E") for r in rows):
        q1, q2 = qs[0], qs[1]
        is_mos = False
        if q1[2] != q2[2]:
            return None
        c1, b1, e1 = q1[1]
        c2, b2, e2 = q2[1]
    elif len(ms) == 2 and not qs and not any(r[0].startswith("E") for r in rows):
        q1, q2 = ms[0], ms[1]
        is_mos = True
        if q1[2] != q2[2]:
            return None
        c1, b1, e1, _ = q1[1]
        c2, b2, e2, _ = q2[1]
    else:
        return None

    others = [r for r in rows if r[0] not in (q1[0], q2[0])]
    # Find shared tail node directly (e1 == e2 != "0") or via matched emitter/source resistors
    tail_node = None
    re1 = re2 = None
    if e1 == e2 and e1 != "0":
        tail_node = e1
    else:
        r_e1 = [r for r in others if r[0].startswith("R") and e1 in r[1]]
        r_e2 = [r for r in others if r[0].startswith("R") and e2 in r[1]]
        for ra in r_e1:
            na = ra[1][0] if ra[1][1] == e1 else ra[1][1]
            for rb in r_e2:
                nb = rb[1][0] if rb[1][1] == e2 else rb[1][1]
                if na == nb and na != "0":
                    tail_node = na
                    re1, re2 = ra, rb
                    break
            if tail_node:
                break
    if not tail_node:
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
    if re1:
        drawn.add(re1[0])
    if re2:
        drawn.add(re2[0])

    rc1 = next(
        (r for r in others if r[0] not in drawn and r[0][0] in "RL" and {r[1][0], r[1][1]} == {c1, pos_rail}),
        None,
    )
    rc2 = next(
        (r for r in others if r[0] not in drawn and r[0][0] in "RL" and {r[1][0], r[1][1]} == {c2, pos_rail}),
        None,
    )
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
    for elem in (rc1, rc2, tail_elem):
        if elem:
            drawn.add(elem[0])

    # Input sources & base pull-down resistors for left (b1) and right (b2)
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

    cv = Canvas(1000, 620 if not leftovers else 700)
    top_y = 62
    q_y = 255
    q1_x, q2_x = 370, 630
    mid_x = 500
    tail_y = 405 if (re1 or re2) else 325
    bot_y = 550

    # Top supply rail
    if pos_rail:
        cv.wire((95, top_y), (q2_x, top_y), color=RAIL)
        cv.text(mid_x, top_y - 12, f"{pos_rail} ({pos_v[2]} V)" if pos_v else pos_rail, "middle", RAIL, 13, "bold")
    if pos_v:
        cv.two_pin(pos_v[0], pos_v[1], pos_v[2], 95, top_y, 95, 175, side=-1)
        cv.ground(95, 175)

    # Bottom negative rail
    if neg_rail:
        cv.wire((95, bot_y), (mid_x, bot_y), color=RAIL)
        cv.text(mid_x + 12, bot_y + 4, f"{neg_rail} ({neg_v[2]} V)" if neg_v else neg_rail, "start", RAIL, 13, "bold")
    if neg_v:
        cv.two_pin(neg_v[0], neg_v[1], neg_v[2], 95, bot_y, 95, 445, side=-1)
        cv.wire((95, 445), (60, 445))
        cv.ground(60, 445)

    # Draw matched transistor pair (Q2 mirrored facing Q1)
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

    # Tail resistor / current source to -Vee or ground
    if tail_elem:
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
        cv.two_pin(rb1[0], rb1[1], rb1[2], 255, q_y, 255, 390, side=1)
        cv.ground(255, 390)
    if vin1:
        cv.wire((255 if rb1 else b1_x, q_y), (175, q_y))
        cv.two_pin(vin1[0], vin1[1], vin1[2], 175, q_y, 175, 390, side=-1, ac_source=(vin1[2] == "0"))
        cv.ground(175, 390)

    # Right input (b2)
    b2_x = q2_x + 70
    cv.node_label(b2_x, q_y, b2, dx=8, dy=-12, anchor="start")
    if rb2:
        cv.wire((b2_x, q_y), (745, q_y))
        cv.two_pin(rb2[0], rb2[1], rb2[2], 745, q_y, 745, 390, side=-1)
        cv.ground(745, 390)
    if vin2:
        cv.wire((745 if rb2 else b2_x, q_y), (825, q_y))
        cv.two_pin(vin2[0], vin2[1], vin2[2], 825, q_y, 825, 390, side=1, ac_source=(vin2[2] == "0"))
        cv.ground(825, 390)

    # Render any auxiliary elements (e.g. collector bypass or load resistors)
    for idx, (ename, ep, eval_) in enumerate(leftovers):
        lx = 180 + idx * 210
        ly = 635
        cv.two_pin(ename, ep, eval_, lx, ly, lx + 140, ly)
        cv.node_label(lx, ly, ep[0])
        cv.node_label(lx + 140, ly, ep[1])

    return cv.render()


def general_svg(rows):
    """Render any valid SPICE netlist with real electronic symbols and wired signal/rail nets."""
    specialized = (
        _single_transistor_extended(rows)
        or _differential_pair(rows)
        or _opamp_push_pull(rows)
        or _opamp_circuit(rows)
    )
    if specialized:
        return specialized

    # General topological left-to-right layout with real vector symbols AND orthogonal net wires.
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

    cols = min(5, max(2, (len(rows) + 1) // 2))
    col_w, row_h = 215, 200
    n_rows = (len(ordered) + cols - 1) // cols
    width = max(760, 120 + cols * col_w)
    height = max(400, 175 + n_rows * row_h)
    cv = Canvas(width, height)

    top_y = 42
    neg_y = height - 86 if neg_rails else None
    bot_y = height - 42
    if pos_rails:
        cv.wire((50, top_y), (width - 50, top_y), color=RAIL)
        cv.text(56, top_y - 10, "+Rail: " + ", ".join(sorted(pos_rails)), "start", RAIL, 12, "bold")
    if neg_rails:
        cv.wire((50, neg_y), (width - 50, neg_y), color=RAIL)
        cv.text(56, neg_y - 8, "-Rail: " + ", ".join(sorted(neg_rails)), "start", RAIL, 12, "bold")
    cv.wire((50, bot_y), (width - 50, bot_y), color=INK)
    cv.ground(width / 2, bot_y)

    # Record pin coordinates per signal net so we can route orthogonal connecting wires
    net_pins = defaultdict(list)

    def _attach_pin(node, px, py, row_idx, label_dx=8, label_dy=-9, anchor="start", prefix=""):
        if node == "0":
            if row_idx == n_rows - 1 and not neg_rails:
                cv.wire((px, py), (px, bot_y))
                cv.dot(px, bot_y, color=INK)
            else:
                cv.ground(px, py)
        elif node in pos_rails:
            if row_idx == 0:
                cv.wire((px, py), (px, top_y), color=RAIL)
                cv.dot(px, top_y, color=RAIL)
            cv.text(px + 6, py - 6, f"+{node}", "start", RAIL, 12, "bold")
        elif node in neg_rails:
            if row_idx == n_rows - 1:
                cv.wire((px, py), (px, neg_y), color=RAIL)
                cv.dot(px, neg_y, color=RAIL)
            cv.text(px + 6, py + 12, f"-{node}", "start", RAIL, 12, "bold")
        else:
            cv.node_label(px, py, f"{prefix}{node}", dx=label_dx, dy=label_dy, anchor=anchor)
            net_pins[node].append((px, py, row_idx))

    for slot, ridx in enumerate(ordered):
        name, pins, val = rows[ridx]
        col = slot % cols
        row = slot // cols
        cx = 125 + col * col_w
        cy = 140 + row * row_h
        k = name[0]

        if k == "Q":
            cv.bjt(name, pins, val, cx + 25, cy)
            c, b, e = pins
            _attach_pin(c, cx + 25, cy - 48, row, prefix="C:")
            _attach_pin(b, cx - 45, cy, row, label_dx=-6, label_dy=-10, anchor="end", prefix="B:")
            _attach_pin(e, cx + 25, cy + 48, row, label_dx=8, label_dy=14, prefix="E:")
        elif k == "M":
            cv.mosfet(name, pins, val, cx + 25, cy)
            d_n, g_n, s_n, b_n = pins
            _attach_pin(d_n, cx + 25, cy - 48, row, prefix="D:")
            _attach_pin(g_n, cx - 45, cy, row, label_dx=-6, label_dy=-10, anchor="end", prefix="G:")
            _attach_pin(s_n, cx + 25, cy + 48, row, label_dx=8, label_dy=14, prefix="S:")
            if b_n != s_n:
                cv.text(cx + 25, cy + 68, f"B:{b_n}", "middle", TEAL, 11)
        elif k == "E":
            cv.opamp(name, pins, val, cx + 10, cy)
            out_n, ref_n, plus_n, minus_n = pins
            _attach_pin(minus_n, cx - 55, cy - 26, row, label_dx=-6, label_dy=-8, anchor="end", prefix="-:")
            _attach_pin(plus_n, cx - 55, cy + 26, row, label_dx=-6, label_dy=14, anchor="end", prefix="+:")
            _attach_pin(out_n, cx + 75, cy, row, label_dx=6, label_dy=-6, prefix="out:")
            if ref_n != "0":
                cv.text(cx + 10, cy + 72, f"ref:{ref_n}", "middle", TEAL, 11)
        else:
            y1, y2 = cy - 46, cy + 46
            is_ac = k == "V" and val == "0"
            cv.two_pin(name, pins, val, cx, y1, cx, y2, ac_source=is_ac)
            _attach_pin(pins[0], cx, y1, row)
            _attach_pin(pins[1], cx, y2, row, label_dx=8, label_dy=14)

    # Route orthogonal horizontal channel buses between pins that share a signal net
    wire_palette = ("#00796d", "#2a6f97", "#7f4f24", "#5c4d7d", "#2d6a4f", "#9c6644")
    for net_idx, (net_name, pts) in enumerate(sorted(net_pins.items())):
        if len(pts) < 2:
            continue
        color = wire_palette[net_idx % len(wire_palette)]
        # Pick a clean horizontal routing bus lane in the inter-row gap
        avg_row = round(sum(p[2] for p in pts) / len(pts))
        lane_y = 68 + avg_row * row_h + (net_idx % 4) * 7
        xs = [p[0] for p in pts]
        cv.wire((min(xs), lane_y), (max(xs), lane_y), color=color, width=1.4)
        for px, py, _ in pts:
            cv.wire((px, py), (px, lane_y), color=color, width=1.4)
            cv.dot(px, lane_y, color=color)

    return cv.render()

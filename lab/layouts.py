"""Connected SVG layouts for reviewed topologies. Only the component values may vary."""

from functools import lru_cache
from html import escape
from math import atan2, degrees, hypot

from .catalog import LIBRARY
from .spice import parse

INK = "#15364b"
TEAL = "#00796d"
ACCENT = "#a24b19"


def fingerprint(rows):
    return sorted((k, tuple(p), v if k[0] in "QMD" else "") for k, p, v in rows)


@lru_cache
def templates():
    return {k: fingerprint(parse(d["netlist"])) for k, d in LIBRARY.items()}


def single_stage(rows):
    """Identify a resistor-loaded BJT from its pin connections, independent of labels."""
    qs = [(name, nodes) for name, nodes, _ in rows if name.startswith("Q")]
    if len(qs) != 1 or any(name[0] not in "QRCV" for name, _, _ in rows):
        return None
    q, (c, b, e) = qs[0]
    if len({c, b, e}) != 3 or "0" in (c, b):
        return None
    used = {q}

    def edge(k, node, other=None):
        for name, pins, _ in rows:
            if name in used or name[0] != k or node not in pins:
                continue
            far = pins[1] if pins[0] == node else pins[0]
            if far == node or (other is not None and far != other):
                continue
            if k == "V" and pins[0] != node:
                continue
            used.add(name)
            return name, far
        return None, None

    load, mid = edge("R", c)
    supply, _ = edge("V", mid, "0")
    extra = None
    rail = mid
    if not supply:
        extra, rail = edge("R", mid)
        supply, _ = edge("V", rail, "0")
    if not supply or rail in (b, c, e, "0") or (extra and mid in (b, c, e, "0", rail)):
        return None
    top, _ = edge("R", b, rail)
    bottom, _ = edge("R", b, "0")
    re, _ = edge("R", e, "0")
    if e != "0" and not re:
        return None
    bypass, _ = edge("C", e, "0")
    basecap, _ = edge("C", b, "0")
    coupling, src = edge("R", b)
    at = b
    if not coupling:
        coupling, src = edge("C", b)
    if not coupling and e != "0":
        coupling, src = edge("C", e)
        at = e
    drive, _ = edge("V", src, "0")
    if coupling and (not drive or src in (b, c, e, rail, mid, "0")):
        return None
    floating, tip = edge("C", e) if e != "0" else (None, None)
    if floating and tip in (b, c, e, rail, mid, src, "0"):
        return None
    if len(used) != len(rows) or (not top and not drive):
        return None
    return dict(
        q=q,
        c=c,
        b=b,
        e=e,
        load=load,
        extra=extra,
        rail=rail,
        mid=mid,
        supply=supply,
        top=top,
        bottom=bottom,
        re=re,
        bypass=bypass,
        basecap=basecap,
        coupling=coupling,
        src=src,
        drive=drive,
        at=at,
        floating=floating,
        tip=tip,
    )


def connected(rows):
    signature = fingerprint(rows)
    key = next((k for k, pattern in templates().items() if pattern == signature), None)
    stage = single_stage(rows) if not key else None
    if not key and not stage:
        return None
    values = {k: v for k, p, v in rows}
    nodes_by_name = {k: p for k, p, _ in rows}
    width, height = 820, 440
    parts = []
    put = parts.append

    def wire(*points):
        put('<polyline points="' + " ".join(f"{x},{y}" for x, y in points) + '"/>')

    def dot(x, y):
        put(f'<circle cx="{x}" cy="{y}" r="4" fill="{TEAL}" stroke="none"/>')

    def label(x, y, text, anchor="middle", color=INK, size=17):
        put(
            f'<text x="{x}" y="{y}" fill="{color}" stroke="none" text-anchor="{anchor}" font-family="Arial" font-size="{size}">{text}</text>'
        )

    def node(x, y, name):
        dot(x, y)
        label(x + 9, y - 10, name, "start", color=TEAL)

    def ground(x, y):
        wire((x, y), (x, y + 9))
        for i in range(3):
            a = 13 - 5 * i
            wire((x - a, y + 9 + i * 5), (x + a, y + 9 + i * 5))

    def el(k, x, y, a, b, side=1):
        d = hypot(a - x, b - y) / 2
        u = (x + a) / 2
        v = (y + b) / 2
        nodes = nodes_by_name.get(k, [])
        attrs = (
            f' data-element="{escape(k)}" data-nodes="{escape(" ".join(nodes))}"'
            if nodes
            else ""
        )
        put(f'<g{attrs} transform="translate({u} {v}) rotate({degrees(atan2(b - y, a - x))})">')
        lead = {"V": 21, "R": 25, "C": 5, "D": 13}[k[0]]
        wire((-d, 0), (-lead, 0))
        wire((lead, 0), (d, 0))
        if k[0] == "V":
            put('<circle r="21" fill="#f2fbfa"/>')
            if (stage and k == stage["drive"]) or (not stage and k == "V1"):
                put(f'<path d="M -13 0 Q -6 -15 0 0 T 13 0" stroke="{TEAL}"/>')
            else:
                wire((-12, 0), (-5, 0))
                wire((-8.5, -4), (-8.5, 4))
                wire((8.5, -4), (8.5, 4))
        if k[0] == "R":
            wire((-25, 0), (-20, -9), (-12, 9), (-4, -9), (4, 9), (12, -9), (20, 9), (25, 0))
        if k[0] == "C":
            for z in (-5, 5):
                wire((z, -14), (z, 14))
        if k[0] == "D":
            put(f'<path d="M-13 -12 L13 0 L-13 12 Z" fill="{INK}"/>')
            wire((13, -13), (13, 13))
        put("</g>")
        value = values[k]
        if stage and k == stage["drive"]:
            value = "AC input"
        elif k[0] == "V":
            value += " V DC"
        if key == "mit5" and k in ("V1", "V2"):
            label(x, y + 104, k + "  " + value, color=ACCENT, size=13)
        elif x == a:
            anchor = "start" if side > 0 else "end"
            label(x + side * 27, v - 3, k, anchor)
            label(x + side * 27, v + 16, value, anchor, ACCENT, 15)
        else:
            label(u, y - 20 * side, k + "  " + value, color=ACCENT, size=16)

    def transistor(k, x, y, mirror=False, mos=False):
        # Pins C/D=(x,y-50), B/G=(x±80,y), E/S=(x,y+50)
        s = -1 if mirror else 1
        nodes = nodes_by_name.get(k, [])
        attrs = (
            f' data-element="{escape(k)}" data-nodes="{escape(" ".join(nodes))}"'
            if nodes
            else ""
        )
        put(f'<g{attrs} transform="translate({x} {y}) scale({s} 1)">')
        put('<circle cx="-13" r="38" fill="#f5fafb" stroke="#9eb6bc" stroke-width="1.3"/>')
        if mos:
            wire((-80, 0), (-36, 0))
            wire((-36, -26), (-36, 26))
            wire((0, -50), (0, -20), (-27, -20), (-27, 20), (0, 20), (0, 50))
            wire((-27, 0), (0, 0), (0, 20))
            put(f'<path d="M-23 0 L-12 -5 V5 Z" fill="{INK}"/>')
        else:
            wire((-80, 0), (-28, 0))
            wire((-28, -22), (-28, 22))
            wire((0, -50), (0, -28), (-28, -9))
            wire((-28, 9), (0, 28), (0, 50))
            arrow = (
                "M-27 10 L-12 14 L-18 23 Z" if values[k] == "QPNP" else "M-1 27 L-16 23 L-10 14 Z"
            )
            put(f'<path d="{arrow}" fill="{INK}"/>')
        put("</g>")
        anchor = "end" if mirror else "start"
        label(x + 36 * s, y - 3, k, anchor)
        label(x + 36 * s, y + 16, values[k], anchor, ACCENT, 15)

    if stage:
        t = stage
        width, height = 860, 540
        wire((60, 45), (540, 45))
        el(t["supply"], 60, 45, 60, 165)
        ground(60, 165)
        node(60, 45, t["rail"])
        if t["extra"]:
            el(t["extra"], 540, 45, 540, 130)
            node(540, 130, t["mid"])
        el(t["load"], 540, 130 if t["extra"] else 45, 540, 220)
        node(540, 220, t["c"])
        transistor(t["q"], 540, 270)
        wire((355, 270), (460, 270))
        node(355, 270, t["b"])
        if t["top"]:
            dot(355, 45)
            el(t["top"], 355, 45, 355, 270)
        if t["bottom"]:
            el(t["bottom"], 355, 270, 355, 470)
            ground(355, 470)
        if t["basecap"]:
            wire((355, 270), (230, 270))
            el(t["basecap"], 230, 270, 230, 470)
            ground(230, 470)
        if t["re"]:
            node(540, 320, t["e"])
            el(t["re"], 540, 320, 540, 470)
            ground(540, 470)
        else:
            ground(540, 320)
        if t["drive"]:
            left = t["at"] == t["b"]
            x, y = (95, 270) if left else (750, 320)
            el(t["drive"], x, y, x, 470)
            ground(x, 470)
            node(x, y, t["src"])
            el(t["coupling"], x, y, 355 if left else 540, y, 1 if left else -1)
        if t["bypass"] or t["floating"]:
            wire((540, 320), (715, 320))
            el(t["bypass"] or t["floating"], 715, 320, 715, 470)
            if t["bypass"]:
                ground(715, 470)
            else:
                node(715, 470, t["tip"])
        if (
            (t["at"] == t["e"] and t["drive"] and (t["bypass"] or t["floating"]))
            or (t["bypass"] and t["floating"])
            or (t["basecap"] and t["at"] == t["b"] and t["drive"])
        ):
            return None
    elif key in ("ee7", "mit5"):
        height = 715 if key == "ee7" else 552
        mirror = key == "ee7"
        for x, k in [(285, 1), (535, 2)]:
            el(f"RC{k}", x, 51, x, 176)
            transistor(f"Q{k}", x, 226, k == 2)
            node(x, 176, "c1" if k == 1 else "out")
            if not mirror:
                el(f"RE{k}", x, 276, x, 370)
            else:
                wire((x, 276), (x, 326))
            dot(x, 51)
        wire((285, 51), (535, 51))
        label(410, 36, "vcc", color=TEAL)
        el("VCC", 104, 51, 104, 155)
        wire((104, 51), (285, 51))
        ground(104, 155)
        y = 326 if mirror else 370
        wire((285, y), (535, y))
        node(410, y, "tail")
        if mirror:
            el("RB1", 104, 226, 205, 226)
            el("RB2", 690, 226, 615, 226)
            el("V1", 104, 226, 104, 366)
            node(104, 226, "in")
            wire((104, 366), (104, 414), (105, 414))
            node(104, 414, "cm")
            el("VCM", 104, 414, 104, 532)
            ground(104, 532)
            wire((690, 226), (690, 374))
            node(690, 374, "cm")
            wire((410, 326), (410, 383), (516, 383), (516, 457))
            transistor("Q4", 516, 507)
            transistor("Q3", 286, 507, True)
            wire((366, 507), (436, 507))
            wire((286, 457), (286, 434), (400, 434), (400, 507))
            dot(286, 434)
            node(400, 507, "ref")
            el("RREF", 286, 351, 286, 434)
            ground(255, 351)
            wire((255, 351), (286, 351))
            el("RE3", 286, 557, 286, 650)
            el("RE4", 516, 557, 516, 650)
            wire((286, 650), (688, 650))
            dot(516, 650)
            node(410, 650, "vee")
            el("VEE", 688, 650, 688, 514, -1)
            wire((688, 514), (743, 514))
            ground(743, 514)
        else:
            for x, z, k, n in [(122, 205, 1, "in"), (697, 615, 2, "neg")]:
                wire((z, 226), (x, 226))
                node(x, 226, n)
                el("RB" + str(k), x, 226, x, 350, 1 if k == 1 else -1)
                ground(x, 350)
                vx = 40 if k == 1 else 775
                wire((x, 226), (vx, 226))
                el("V" + str(k), vx, 226, vx, 350, 1 if k == 1 else -1)
                ground(vx, 350)
            el("RX", 410, 370, 410, 478)
            node(410, 478, "vee")
            wire((410, 478), (632, 478))
            el("VEE", 632, 478, 632, 393, -1)
            wire((632, 393), (680, 393))
            ground(680, 393)
    elif key in ("ee3", "ee4", "ee6"):
        bias = key == "ee3"
        wire((100, 53), (482, 53))
        node(295, 53, "vcc")
        el("V1" if bias else "VCC", 100, 53, 100, 135)
        ground(100, 135)
        el("R1", 295, 53, 295, 222)
        el("R2", 295, 222, 295, 377)
        ground(295, 377)
        node(295, 222, "b")
        wire((295, 222), (402, 222))
        el("RC", 482, 53, 482, 172)
        node(482, 172, "out" if bias else "c")
        transistor("Q1", 482, 222)
        el("RE", 482, 272, 482, 377, -1)
        dot(482, 272)
        label(458, 285, "e", color=TEAL)
        ground(482, 377)
        if key == "ee6":
            wire((482, 272), (600, 272))
            el("CE", 600, 272, 600, 377)
            ground(600, 377)
        if not bias:
            el("V1", 65, 222, 65, 377)
            ground(65, 377)
            node(65, 222, "in")
            if key == "ee4":
                el("RS", 65, 222, 180, 222)
                el("CI", 180, 222, 295, 222)
            else:
                el("CI", 65, 222, 295, 222)
            el("CO", 482, 172, 710, 172)
            node(710, 172, "out")
            el("RL", 710, 172, 710, 377)
            ground(710, 377)
    elif key in ("ee1", "ee2"):
        if key == "ee1":
            el("V1", 163, 90, 163, 323)
            el("D1", 163, 90, 585, 90)
            el("R1", 585, 90, 585, 323)
            wire((163, 323), (585, 323))
            node(163, 90, "in")
            node(585, 90, "out")
            ground(370, 323)
        else:
            el("V1", 67, 122, 67, 282)
            for x, y, n, k, j in [(258, 122, "a", "D1", "D3"), (423, 282, "b", "D2", "D4")]:
                el(k, x, y, x, 44)
                el(j, x, 363, x, y)
                node(x, y, n)
                wire((67, y), (x, y))
                dot(x, 44)
                dot(x, 363)
            wire((258, 44), (701, 44))
            wire((258, 363), (701, 363))
            el("C1", 571, 44, 571, 363)
            el("RL", 701, 44, 701, 363)
            node(701, 44, "out")
            dot(571, 44)
            dot(571, 363)
            ground(571, 363)
    elif key in ("ee5", "mit2", "ucb"):
        mos = key != "ucb"
        el("V1", 118, 235, 118, 345)
        node(118, 235, "in")
        ground(118, 345)
        el("VDD" if mos else "VCC", 118, 55, 118, 150)
        ground(118, 150)
        wire((118, 55), (502, 55))
        node(502, 55, "vdd" if mos else "vcc")
        el("RD" if mos else "RC", 502, 55, 502, 185)
        node(502, 185, "out")
        transistor("M1" if mos else "Q1", 502, 235, mos=mos)
        ground(502, 285)
        if mos:
            wire((118, 235), (422, 235))
        else:
            el("RS", 118, 235, 303, 235)
            wire((303, 235), (422, 235))
            wire((303, 235), (303, 185))
            el("CM", 502, 185, 303, 185)
            dot(303, 235)
    else:
        # The gain block symbol represents EGAIN → RP/CP → EBUF.
        inv = key == "ee8"
        put('<path d="M425 153 L425 313 L575 233 Z" fill="#f1f8f8"/>')
        label(440, 206, "−", size=24)
        label(440, 278, "+", size=24)
        label(485, 239, "A(s)", color=TEAL)
        wire((347, 199), (425, 199))
        wire((347, 199), (347, 100))
        wire((575, 233), (696, 233), (696, 100))
        el("RF", 696, 100, 347, 100)
        node(696, 233, "out")
        if inv:
            wire((347, 100), (347, 42))
            wire((696, 100), (696, 42))
            el("CF", 696, 42, 347, 42)
            dot(347, 100)
            dot(696, 100)
            wire((425, 267), (380, 267))
            ground(380, 267)
            el("RI", 88, 199, 347, 199)
            dot(347, 199)
        else:
            el("RG", 347, 100, 148, 100)
            dot(347, 100)
            ground(148, 100)
            if key == "ku":
                el("R1", 88, 267, 287, 267)
                el("C1", 287, 267, 287, 348)
                ground(287, 348)
                dot(287, 267)
                wire((287, 267), (425, 267))
            else:
                wire((88, 267), (425, 267))
        y = 199 if inv else 267
        el("V1", 88, y, 88, 348)
        node(88, y, "in")
        ground(88, 348)
        label(
            420,
            406,
            f"A(s)   ·   EGAIN {values['EGAIN']}    /    RP {values['RP']}    /    CP {values['CP']}    /    EBUF {values['EBUF']}",
            color=TEAL,
            size=16,
        )
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}"><g fill="none" stroke="{INK}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round">{"".join(parts)}</g></svg>'

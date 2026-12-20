"""Render a node-labelled schematic and exchange LTspice drawings."""

import re
from threading import Lock

from .spice import MODELS, parse

LOCK = Lock()
LIB = {
    "e": ("E", [(0, 16), (0, 96), (-48, 32), (-48, 80)]),
    "res": ("R", [(16, 16), (16, 96)]),
    "cap": ("C", [(16, 0), (16, 64)]),
    "ind": ("L", [(16, 16), (16, 96)]),
    "voltage": ("V", [(0, 16), (0, 96)]),
    "current": ("I", [(0, 0), (0, 80)]),
    "diode": ("D", [(16, 0), (16, 64)]),
    "npn": ("Q", [(64, 0), (0, 48), (64, 96)]),
    "pnp": ("Q", [(64, 0), (0, 48), (64, 96)]),
    "nmos4": ("M", [(48, 0), (0, 80), (48, 96), (48, 48)]),
    "pmos4": ("M", [(48, 0), (0, 80), (48, 96), (48, 48)]),
}


def ladder(rows):
    if len(rows) != 3:
        return False
    (source, a, _), (series, b, _), (shunt, c, _) = rows
    return (
        source.startswith("V")
        and series.startswith("R")
        and shunt[0] in "RCLD"
        and a[1] == c[1] == "0"
        and a[0] == b[0]
        and b[1] == c[0]
    )


def svg(net):
    import schemdraw
    import schemdraw.elements as elm

    rows = parse(net)
    from .ladder import svg as wired
    from .layouts import connected
    from .schematics_general import general_svg

    drawing = connected(rows) or wired(rows)
    if drawing:
        return drawing
    if not ladder(rows):
        return general_svg(rows)
    with LOCK:
        d = schemdraw.Drawing(
            canvas="svg", show=False, unit=2.4, fontsize=11, lw=1.6, color="#15334b"
        )
        if ladder(rows):
            (v, nv, v0), (r, nr, rv), (z, nz, zv) = rows
            d += elm.SourceSin().up().length(3).label(f"{v}  {v0} V DC", loc="top")
            d += elm.Dot().label(nv[0], color="#007966")
            d += elm.Resistor().right().length(4.8).label(f"{r}  {rv}")
            d += elm.Dot().label(nz[0], color="#007966")
            load = {"R": elm.Resistor, "C": elm.Capacitor, "L": elm.Inductor, "D": elm.Diode}[z[0]]
            d += load().down().length(3).label(f"{z}  {zv}", loc="top")
            d += elm.Line().left().length(2.4)
            d += elm.Ground()
            d += elm.Line().left().length(2.4)
            return "<svg" + d.get_imagedata("svg").decode().split("<svg", 1)[1]
        for i, (name, nodes, val) in enumerate(rows):
            x = (i % 3) * 5.0
            y = -(i // 3) * 4.5
            sym = {
                "R": elm.Resistor,
                "C": elm.Capacitor,
                "L": elm.Inductor,
                "D": elm.Diode,
                "V": elm.SourceSin,
                "I": elm.SourceI,
            }.get(name[0])
            if sym:
                d += sym().at((x, y)).down().label(name + "  " + val, loc="top", rotate=False)
                for yp, n in ((y, nodes[0]), (y - 2.4, nodes[1])):
                    d += elm.Dot().at((x, yp)).label(n, loc="left", color="#007966")
                    if n == "0":
                        d += elm.Ground().at((x, yp))
            else:
                d += elm.Rect((-0.6, 0), (2.8, -2.6)).at((x, y)).right()
                d += elm.Label().at((x + 1.1, y - 0.75)).label(name + " " + val)
                d += elm.Label().at((x + 1.1, y - 1.7)).label(" · ".join(nodes), color="#007966")
        return "<svg" + d.get_imagedata("svg").decode().split("<svg", 1)[1]


def asc(net, positions=None):
    lines = ["Version 4", "SHEET 1 1280 880"]
    rows = parse(net)
    if ladder(rows):
        (v, nv, v0), (r, nr, rv), (z, nz, zv) = rows
        sym = {"R": "res", "C": "cap", "L": "ind", "D": "diode"}[z[0]]
        start = 128 if z[0] in "RL" else 144
        end = start + (96 if z[0] in "RL" else 64)
        lines.extend(
            [
                "WIRE 80 80 160 80",
                "WIRE 240 80 352 80",
                "WIRE 80 80 80 144",
                "WIRE 80 224 80 288",
                "WIRE 80 288 352 288",
                "WIRE 352 80 352 144",
                f"WIRE 352 {end} 352 288",
                f"FLAG 80 80 {nv[0]}",
                f"FLAG 352 80 {nz[0]}",
                "FLAG 80 288 0",
                "SYMBOL voltage 80 128 R0",
                f"SYMATTR InstName {v}",
                f"SYMATTR Value {v0}",
                "SYMBOL res 144 96 R270",
                f"SYMATTR InstName {r}",
                f"SYMATTR Value {rv}",
                f"SYMBOL {sym} 336 {start} R0",
                f"SYMATTR InstName {z}",
                f"SYMATTR Value {zv}",
            ]
        )
        if zv in MODELS:
            lines.append(f"TEXT 64 352 Left 2 !.model {zv} {MODELS[zv]}")
        return "\n".join(lines) + "\n"
    flags = []
    taken = set()
    for i, (name, nodes, val) in enumerate(parse(net)):
        k = name[0]
        symbol = next((s for s, (typ, p) in LIB.items() if typ == k), None)
        if not symbol:
            raise ValueError("ASC export does not support dependent sources.")
        symbol = {"QPNP": "pnp", "MP": "pmos4"}.get(val, symbol)
        x = 96 + i % 4 * 256
        y = 80 + i // 4 * 224
        pos = (positions or {}).get(name)
        if isinstance(pos, list) and len(pos) == 2:
            x = 96 + 256 * round(max(0, min(1, float(pos[0]))) * 4)
            y = 80 + 224 * round(max(0, min(1, float(pos[1]))) * 3)
        while (x, y) in taken:
            y += 224
        taken.add((x, y))
        lines.extend(
            [
                f"SYMBOL {symbol} {x} {y} R0",
                f"SYMATTR InstName {name}",
                f"SYMATTR Value {val}",
            ]
        )
        for n, (dx, dy) in zip(nodes, LIB[symbol][1]):
            flags.append(f"FLAG {x + dx} {y + dy} {n}")
    lines += flags
    for i, v in enumerate(sorted({v for _, _, v in parse(net) if v in MODELS})):
        lines.append(
            f"TEXT 32 {max(y for x, y in taken) + 176 + i * 32} Left 2 !.model {v} {MODELS[v]}"
        )
    return "\n".join(lines) + "\n"


def import_asc(raw):
    text = raw.decode(
        "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig",
        errors="replace",
    )
    symbols = []
    labels = {}
    wires = []
    points = set()
    if len(text) > 150000:
        raise ValueError("Drawing too large.")
    for row in text.splitlines():
        p = row.split()
        if not p:
            continue
        if p[0] == "SYMBOL":
            kind, x, y, rot = p[1:]
            if kind.lower() not in LIB or not re.fullmatch("[RM](0|90|180|270)", rot):
                raise ValueError(f"Unsupported symbol: {kind}.")
            pins = []
            for a, b in LIB[kind.lower()][1]:
                if rot.startswith("M"):
                    a = -a
                for _ in range(int(rot[1:]) // 90):
                    a, b = -b, a
                pins.append((int(x) + a, int(y) + b))
            symbols.append({"pins": pins})
            points.update(pins)
        if p[0] == "SYMATTR" and symbols and p[1] in ("InstName", "Value"):
            symbols[-1][p[1]] = p[2]
        if p[0] == "FLAG":
            pt = tuple(map(int, p[1:3]))
            labels[pt] = p[3]
            points.add(pt)
        if p[0] == "WIRE":
            x, y, a, b = map(int, p[1:])
            wires.append(((x, y), (a, b)))
            points.update([(x, y), (a, b)])
    if len(points) > 1600 or len(wires) > 1200:
        raise ValueError("Too many drawing objects.")
    parent = {p: p for p in points}

    def root(p):
        while parent[p] != p:
            parent[p] = parent[parent[p]]
            p = parent[p]
        return p

    for (x, y), (a, b) in wires:
        for u, v in points:
            if (
                (a - x) * (v - y) == (b - y) * (u - x)
                and min(x, a) <= u <= max(x, a)
                and min(y, b) <= v <= max(y, b)
            ):
                parent[root((u, v))] = root((x, y))
    names = {}
    for p, n in labels.items():
        if root(p) in names and names[root(p)] != n:
            raise ValueError("Conflicting labels on the same wire.")
        names[root(p)] = n
    rows = []
    for s in symbols:
        pins = [names.setdefault(root(pt), f"wire{len(names)}") for pt in s["pins"]]
        rows.append(" ".join([s["InstName"], *pins, s["Value"]]))
    result = "\n".join(rows)
    parse(result)
    return result

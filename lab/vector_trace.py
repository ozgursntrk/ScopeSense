"""Trace simple vector schematics from strokes, without a document or circuit catalog."""

import ctypes
import re
from collections import Counter, defaultdict
from math import dist

import pypdfium2 as pdf

from .assistant import PDF_LOCK


def paths(raw, number):
    # Only top-level paths have page-space matrices. Skip nested form coordinates.
    with PDF_LOCK, pdf.PdfDocument(raw) as doc:
        page = doc[number - 1]
        result = []
        for obj in page.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_PATH], max_depth=1):
            if len(result) >= 800:
                return []
            n = pdf.raw.FPDFPath_CountSegments(obj)
            if not 2 <= n <= 40:
                continue
            m = obj.get_matrix()
            pts = []
            for i in range(n):
                seg = pdf.raw.FPDFPath_GetPathSegment(obj, i)
                if i and pdf.raw.FPDFPathSegment_GetType(seg) != pdf.raw.FPDF_SEGMENT_LINETO:
                    break
                x, y = ctypes.c_float(), ctypes.c_float()
                if not pdf.raw.FPDFPathSegment_GetPoint(seg, x, y):
                    break
                pt = tuple(round(v, 1) for v in m.on_point(x.value, y.value))
                if not pts or pts[-1] != pt:
                    pts.append(pt)
            else:
                if len(pts) > 1:
                    color = [ctypes.c_uint() for _ in range(4)]
                    pdf.raw.FPDFPageObj_GetStrokeColor(obj, *color)
                    result.append((tuple(c.value for c in color[:3]), tuple(pts)))
        return result


class Wires:
    """Join endpoints and T junctions. A bare crossing does not make a junction."""

    def __init__(self, segments):
        self.seg = list(segments)
        self.parent = list(range(len(self.seg)))
        for i, (a, b) in enumerate(self.seg):
            for j in range(i):
                c, d = self.seg[j]
                if self.on(a, c, d) or self.on(b, c, d) or self.on(c, a, b) or self.on(d, a, b):
                    self.parent[self.root(i)] = self.root(j)

    @staticmethod
    def on(p, a, b):
        return (
            min(a[0], b[0]) - 0.35 <= p[0] <= max(a[0], b[0]) + 0.35
            and min(a[1], b[1]) - 0.35 <= p[1] <= max(a[1], b[1]) + 0.35
        )

    def root(self, i):
        while i != self.parent[i]:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def at(self, p):
        nets = {self.root(i) for i, (a, b) in enumerate(self.seg) if self.on(p, a, b)}
        return next(iter(nets)) if len(nets) == 1 else None


def straight(a, b):
    return a != b and (a[0] == b[0] or a[1] == b[1])


def zigzag(pts):
    if not 6 <= len(pts) <= 18 or not straight(pts[0], pts[-1]):
        return False
    axis = int(pts[0][0] == pts[-1][0])
    delta = [b[axis] - a[axis] for a, b in zip(pts, pts[1:])]
    bends = [p[1 - axis] - pts[0][1 - axis] for p in pts[1:-1]]
    bends = [v for v in bends if abs(v) > 0.35]
    return (
        len(bends) >= 4
        and all(d * delta[0] > 0 for d in delta)
        and all(a * b < 0 for a, b in zip(bends, bends[1:]))
    )


def bars(segments):
    """Map centered parallel bars with perpendicular stubs to capacitors or ground."""
    result = []
    for vertical in (False, True):
        lines = defaultdict(list)
        axis = int(vertical)
        ends = {p for line in segments if line[0][axis] == line[1][axis] for p in line}
        for a, b in segments:
            if a[1 - axis] == b[1 - axis]:
                mid = tuple((u + v) / 2 for u, v in zip(a, b))
                result_len = abs(a[axis] - b[axis])
                if result_len >= 4:
                    lines[round(mid[axis] * 2)].append((mid[1 - axis], result_len, mid))
        for group in lines.values():
            group.sort()
            for i, (y, w, p) in enumerate(group[:-1]):
                z, v, q = group[i + 1]
                if not 0.05 * w < z - y < 0.55 * w:
                    continue
                if abs(w - v) < 0.05 * w and all(
                    any(dist(pt, t) < 0.4 for t in ends) for pt in (p, q)
                ):
                    result.append(("C", p, q))
                if i + 2 < len(group) and not vertical:
                    h, u, _ = group[i + 2]
                    if w < v < u and h - z < 0.6 * u:
                        result.append(("G", group[i + 2][2], None))
    return result


def trace_groups(strokes, labels):
    """Split only across wide empty bands with an amplifier on both sides."""

    def tips(group):
        for _, pts in group:
            if len(pts) == 4 and pts[0] == pts[-1]:
                a, b, t = sorted(pts[:3])
                if a[0] == b[0] and t[0] - a[0] > 12 and abs((a[1] + b[1]) / 2 - t[1]) < 1:
                    yield t, t[0] - a[0]

    def split(group):
        centers = set(tips(group))
        if not centers or len(centers) > 12:
            return
        if len(centers) == 1:
            if item := trace(group, labels):
                yield item
            return
        width = max(w for _, w in centers)
        for axis in (1, 0):
            bounds = sorted(
                (min(p[axis] for p in pts), max(p[axis] for p in pts)) for _, pts in group
            )
            end = bounds[0][1]
            for lo, hi in bounds[1:]:
                if lo - end > width and min(t[axis] for t, _ in centers) < lo <= max(
                    t[axis] for t, _ in centers
                ):
                    first = [s for s in group if s[1][0][axis] < lo]
                    second = [s for s in group if s[1][0][axis] >= lo]
                    if axis == 1:
                        first, second = second, first
                    yield from split(first)
                    yield from split(second)
                    return
                end = max(end, hi)

    results = list(split(strokes))
    if len(results) > 1:
        for i, item in enumerate(results, 1):
            item["figure"] = f"Traced wiring {i}"
            item["title"] += f" ({i})"
    return results


def printed_parts(parts, labels, width):
    """Use a unique nearby designator and unit-bearing value. Never reuse a label."""
    positions = [((p[0] + q[0]) / 2, (p[1] + q[1]) / 2) for _, _, _, p, q in parts]
    ids = defaultdict(list)
    values = defaultdict(list)
    for s, x, y, right in labels:
        name = re.fullmatch(r"([RC])\d{1,4}", s)
        value = re.fullmatch(r"(\d*\.?\d+)([kKMGmunpµμ]?)(Ω|Ω|F)", s)
        if not name and not value:
            continue
        kind = name[1] if name else ("C" if value[3] == "F" else "R")
        near = sorted(
            (dist(((x + right) / 2, y), p), i)
            for i, p in enumerate(positions)
            if parts[i][0] == kind
        )
        if (
            not near
            or near[0][0] > width * 0.60
            or (len(near) > 1 and near[1][0] - near[0][0] < width * 0.12)
        ):
            continue
        i = near[0][1]
        if name:
            ids[i].append(s)
        else:
            prefix = {"M": "meg", "µ": "u", "μ": "u", "K": "k"}.get(value[2], value[2])
            values[i].append(value[1] + prefix)
    names = [v[0] for v in ids.values() if len(v) == 1]
    if len(set(names)) != len(parts) or len(names) != len(parts):
        return {}
    return {i: (v[0], values[i][0] if len(values[i]) == 1 else "?") for i, v in ids.items()}


def trace(strokes, labels=()):
    triangles = []
    segments = set()
    parts = []
    for pts in dict.fromkeys(p for _, p in strokes):
        if len(pts) == 4 and pts[0] == pts[-1]:
            tri = sorted(pts[:3])
            a, b, tip = tri
            if a[0] == b[0] and tip[0] - a[0] > 12 and abs((a[1] + b[1]) / 2 - tip[1]) < 1:
                triangles.append(tri)
        elif zigzag(pts):
            parts.append(("R", pts[0], pts[-1]))
        else:
            segments.update(tuple(sorted((a, b))) for a, b in zip(pts, pts[1:]) if straight(a, b))
    if len(triangles) != 1 or not parts or len(segments) > 350:
        return
    a, b, tip = triangles[0]
    # Read the polarity glyph inside the triangle instead of assuming pin order.
    plus_lines = [
        (c, d)
        for c, d in segments
        if c[0] == d[0]
        and a[0] < c[0] < tip[0]
        and a[1] < c[1] < d[1] < b[1]
        and any(e[1] == f[1] and e[0] < c[0] < f[0] and c[1] < e[1] < d[1] for e, f in segments)
    ]
    if len(plus_lines) != 1:
        return
    wires = Wires(segments)
    inputs = sorted(
        {p for line in segments for p in line if abs(p[0] - a[0]) < 0.4 and a[1] < p[1] < b[1]}
    )
    if len(inputs) != 2:
        return
    if plus_lines[0][0][1] > tip[1]:
        inputs.reverse()
    out, plus, minus = map(wires.at, [tip, *inputs])
    if None in (out, plus, minus) or plus == minus:
        return
    marks = bars(segments)
    grounds = {wires.at(p) for k, p, _ in marks if k == "G"} - {None}
    if not grounds or out in grounds:
        return
    parts.extend(row for row in marks if row[0] == "C")
    net = []
    counts = Counter([out, plus, minus])
    for kind, p, q in parts:
        left, right = wires.at(p), wires.at(q)
        if left is None or right is None or left == right:
            return
        net.append((kind, left, right, p, q))
        counts.update((left, right))
    opened = set(n for n, c in counts.items() if c == 1) - grounds - {out}
    if len(opened) != 1:
        return
    src = opened.pop()
    if src in (plus, minus) and not any(src in (i, j) for _, i, j, _, _ in net):
        return
    # Generated IDs are positional. Do not assume they match printed labels.
    names = {n: "0" for n in grounds}
    names.update({src: "vin", out: "out"})
    for node in counts:
        names.setdefault(node, f"tap{len(names)}")
    serial = Counter()
    rows = ["V1 vin 0 0"]
    ordered = sorted(net, key=lambda r: (r[0], min(r[3][0], r[4][0]), -max(r[3][1], r[4][1])))
    printed = printed_parts(ordered, labels, tip[0] - a[0])
    for index, (kind, i, j, p, q) in enumerate(ordered):
        serial[kind] += 1
        name, value = printed.get(index, (f"{kind}{serial[kind]}", "?"))
        rows.append(f"{name} {names[i]} {names[j]} {value}")
    rows.append(f"E1 out 0 {names[plus]} {names[minus]} 100k")
    return {
        "title": "Active circuit from vector paths",
        "figure": "Traced wiring",
        "netlist": rows,
        "config": {"source": "V1", "output": "out", "frequency": "?", "amplitude": "?"},
        "uncertainties": [
            ("Check printed IDs and values. " if printed else "IDs are positional. ")
            + "Check input, ground and polarity. Enter missing values and drive settings. Generic op-amp assumed."
        ],
    }


def cad_layers(strokes):
    # Many CAD exports assign separate stroke styles to pins and nets.
    groups = defaultdict(list)
    for color, points in strokes:
        if len(points) == 2 and straight(*points):
            groups[color].append(points)
    if len(groups) < 3:
        return
    candidates = []
    for style, leads in groups.items():
        sizes = Counter(round(dist(a, b)) for a, b in leads)
        for length, count in sizes.most_common(2):
            if length < 3 or count < 6:
                continue
            for wire_style, lines in groups.items():
                if style == wire_style:
                    continue
                tips = {p for line in lines for p in line}
                exits = [
                    (a, b) if b in tips else (b, a)
                    for a, b in leads
                    if abs(dist(a, b) - length) < 0.9 and ((a in tips) != (b in tips))
                ]
                if len(exits) >= 6:
                    candidates.append((len(exits), exits, style, wire_style, length))
    if candidates:
        _, exits, style, wire_style, length = max(candidates, key=lambda v: v[0])
        return exits, groups[wire_style], length, style, wire_style


def mos_network(strokes, labels):
    """Recover CAD outlines with a separate pin layer. No page identifiers are used."""
    if any(re.search("PMOS|P-channel|CMOS", s, re.I) for s, *_ in labels):
        return
    layers = cad_layers(strokes)
    if not layers:
        return
    leads, lines, u, pin_style, wire_style = layers
    if len(lines) > 300 or len(leads) > 80:
        return
    wires = Wires(lines)
    # Recognize a vertical FET from opposing leads and a lateral gate plus insulated bars.
    symbols = [pts for color, pts in strokes if color not in (pin_style, wire_style)]
    channels = [p for p in symbols if len(p) == 2 and p[0][0] == p[1][0]]
    vertical = [r for r in leads if r[0][0] == r[1][0]]
    active = []
    used = set()
    for gate, contact in leads:
        if gate[1] != contact[1]:
            continue
        x, y = gate
        sign = 1 if contact[0] < x else -1
        bars = [
            a
            for a, b in channels
            if 0 < (a[0] - x) * sign < u * 1.6 and min(a[1], b[1]) < y < max(a[1], b[1])
        ]
        if len({p[0] for p in bars}) < 2:
            continue
        for a, b in vertical:
            if not (a[1] > y and b[1] > a[1] and u * 1.5 < (a[0] - x) * sign < u * 2.5):
                continue
            lower = [
                (c, d)
                for c, d in vertical
                if abs(c[0] - a[0]) < 0.4 and d[1] < c[1] and abs(c[1] + a[1] - 2 * y) < 0.5
            ]
            if len(lower) != 1:
                continue
            c, d = lower[0]
            drain, control, source = map(wires.at, [b, contact, d])
            if None in (drain, control, source) or drain == source:
                return
            bulk = wires.at((a[0], y))
            active.append((drain, control, source, bulk))
            used.update([a, c, gate])
    if not active:
        return

    # Follow diagonal runs independently of path segmentation. Match their two lead tips.
    links = defaultdict(set)
    for pts in symbols:
        for a, b in zip(pts, pts[1:]):
            if not straight(a, b):
                links[a].add(b)
                links[b].add(a)
    resistors = []
    stimuli = []
    for a, b in leads:
        if a in used:
            continue
        chain = [a]
        while len(chain) < 18:
            nxt = links[chain[-1]] - set(chain)
            if len(nxt) != 1:
                break
            chain.append(nxt.pop())
        if zigzag(chain):
            other = next((d for c, d in leads if c == chain[-1]), None)
            if not other:
                return
            mid = tuple((s + t) / 2 for s, t in zip(a, chain[-1]))
            near = sorted(
                (dist(mid, (x, y)), v) for v, x, y, _ in labels if re.fullmatch(r"[0-9.]+[kmM]", v)
            )
            value = near[0][1] if near and near[0][0] < 6 * u else "?"
            resistors.append((wires.at(b), wires.at(other), value))
            used.update([a, chain[-1]])
    # Unclassified vertical pairs can be grounded drives only with a ground symbol.
    unused = [(a, b) for a, b in leads if a not in used]
    ground_marks = [p for k, p, _ in bars_for_pins(strokes, pin_style) if k == "G"]
    for a, b in unused:
        if a in used:
            continue
        other = [
            (c, d)
            for c, d in unused
            if c[0] == a[0] and c[1] < a[1] and abs(a[1] - c[1] - 2 * u) < u * 0.4
        ]
        if (
            not other
            and any(wires.at(p) == wires.at(b) for p in ground_marks)
            and any(
                re.fullmatch(r"[+-]?[0-9.]+Vdc", v, re.I) and dist((x, y), a) < 4 * u
                for v, x, y, _ in labels
            )
        ):
            # A battery may have its opposite terminal in the symbol layer.
            continue
        if len(other) != 1:
            return
        c, d = other[0]
        if not any(wires.at(p) == wires.at(d) for p in ground_marks):
            return
        stimuli.append(wires.at(b))
        used.update([a, c])

    # Label a rail only if its printed voltage is close to an endpoint of that net.
    supply = {}
    for label, x, y, _ in labels:
        m = re.fullmatch(r"=?([-+]?\d+(?:\.\d+)?)V(?:dc)?", label, re.I)
        if not m:
            continue
        distance, net = min(
            (dist((x, y), p), wires.root(i)) for i, line in enumerate(lines) for p in line
        )
        if distance < 4 * u and net not in stimuli:
            supply[net] = float(m[1])
    if not supply or min(supply.values()) >= 0 or max(supply.values()) <= 0:
        return
    bottom = min(supply, key=supply.get)
    names = {n: f"rail{i}" for i, n in enumerate(supply, 1)}
    rows = [f"VS{i} {names[n]} 0 {value:g}" for i, (n, value) in enumerate(supply.items(), 1)]
    for i, node in enumerate(stimuli, 1):
        if node in names:
            return
        names[node] = f"input{i}"
        rows.append(f"VIN{i} {names[node]} 0 0")

    def label(n):
        return names.setdefault(n, f"tap{len(names)}")

    for i, (d, g, s, b) in enumerate(active, 1):
        if b is not None and b != bottom:
            # Detached bulk labels must explicitly name the negative substrate supply.
            def negative_label(net):
                return any(
                    s.lower() in ("vss", "-vss", "ss")
                    and min(dist((x, y), p), dist((right, y), p)) < 4 * u
                    for s, x, y, right in labels
                    for j, line in enumerate(lines)
                    if wires.root(j) == net
                    for p in line
                )

            if not negative_label(bottom) or not negative_label(b):
                return
            b = bottom
        rows.append(f"M{i} {label(d)} {label(g)} {label(s)} {label(s if b is None else b)} MN")
    for i, (a, b, v) in enumerate(resistors, 1):
        if a == b:
            return
        rows.append(f"R{i} {label(a)} {label(b)} {v}")
    if not resistors:
        return
    return {
        "netlist": rows,
        "title": "MOS network from CAD paths",
        "figure": "Traced MOS wiring",
        "config": {
            "source": "VIN1" if stimuli else "VS1",
            "output": "?",
            "frequency": "?" if stimuli else 1000,
            "amplitude": "?" if stimuli else 0,
        },
        "uncertainties": [
            "Check the traced pins and printed values. Assumes upright NMOS symbols, source below drain and implicit bulk tied to source. Select an output. Source offsets are assumed zero."
        ],
    }


def bars_for_pins(strokes, style):
    return bars(
        {pts for color, pts in strokes if color == style and len(pts) == 2 and straight(*pts)}
    )

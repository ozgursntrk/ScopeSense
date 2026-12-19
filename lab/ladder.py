"""Wired drawings for ladder networks: the shape of most first- and second-order lab circuits.

A ladder has one voltage source from ground to the first node, series R/L/C elements that
form a single chain from that node to the output, and shunt R/L/C elements from chain nodes
to ground. Anything else returns None so the caller can fall back to the labelled drawing.
"""

from html import escape

INK = "#15364b"
TEAL = "#00796d"
ACCENT = "#a24b19"

TOP, BOTTOM = 90, 290
STEP = 170  # horizontal room for one series element
SHUNT_GAP = 95  # room between two shunts on the same node
LEFT = 90


def plan(rows):
    """Return (source, chain, series, shunts) for a ladder, or None.

    chain lists the node names from the source to the far end; series[i] joins chain[i] and
    chain[i + 1]; shunts maps a chain node to the elements that drop from it to ground.
    """
    sources = [r for r in rows if r[0][0] == "V"]
    passive = [r for r in rows if r[0][0] in "RLC"]
    if len(sources) != 1 or len(sources) + len(passive) != len(rows) or not passive:
        return None
    source = sources[0]
    a, b = source[1]
    if "0" not in (a, b) or a == b:
        return None
    start = b if a == "0" else a
    series, shunts = [], {}
    for name, (p, q), _ in passive:
        if p == q:
            return None
        if "0" in (p, q):
            shunts.setdefault(q if p == "0" else p, []).append(name)
        else:
            series.append((name, p, q))
    chain = [start]
    links = []
    left = list(series)
    while left:
        here = chain[-1]
        nxt = [s for s in left if here in s[1:]]
        if len(nxt) != 1:
            return None
        name, p, q = nxt[0]
        other = q if p == here else p
        if other in chain:
            return None
        chain.append(other)
        links.append(name)
        left.remove(nxt[0])
    if set(shunts) - set(chain):
        return None
    return source[0], chain, links, shunts


def svg(rows):
    """A wired SVG for a ladder network, or None if the netlist is not one."""
    p = plan(rows)
    if not p:
        return None
    source, chain, links, shunts = p
    values = {k: v for k, _, v in rows}
    nodes = {k: n for k, n, _ in rows}
    parts = []
    put = parts.append

    def wire(*points):
        put('<polyline points="' + " ".join(f"{x:g},{y:g}" for x, y in points) + '"/>')

    def text(x, y, s, anchor="middle", color=INK, size=16):
        put(
            f'<text x="{x:g}" y="{y:g}" fill="{color}" stroke="none" text-anchor="{anchor}" '
            f'font-family="Arial" font-size="{size}">{escape(s)}</text>'
        )

    def dot(x, y):
        put(f'<circle cx="{x:g}" cy="{y:g}" r="4" fill="{TEAL}" stroke="none"/>')

    def element(k, x1, y1, x2, y2, first):
        """Draw k from node first at (x1, y1) to its other node at (x2, y2)."""
        horizontal = y1 == y2
        u, v = (x1 + x2) / 2, (y1 + y2) / 2
        half = (abs(x2 - x1) if horizontal else abs(y2 - y1)) / 2
        a, b = nodes[k]
        second = b if a == first else a
        # data-* attributes let tests check every terminal against the netlist.
        put(
            f'<g data-element="{escape(k)}" data-nodes="{escape(first)} {escape(second)}" '
            f'data-ends="{x1:g} {y1:g} {x2:g} {y2:g}" '
            f'transform="translate({u:g} {v:g}) rotate({0 if horizontal else 90})">'
        )
        body = {"V": 24, "R": 26, "L": 28, "C": 6}[k[0]]
        wire((-half, 0), (-body, 0))
        wire((body, 0), (half, 0))
        if k[0] == "V":
            put('<circle r="24" fill="#f2fbfa"/>')
            put(f'<path d="M -14 0 Q -7 -15 0 0 T 14 0" stroke="{TEAL}"/>')
        elif k[0] == "R":
            wire((-26, 0), (-21, -9), (-13, 9), (-4, -9), (4, 9), (13, -9), (21, 9), (26, 0))
        elif k[0] == "L":
            put(
                '<path d="M -28 0 a 7 7 0 0 1 14 0 a 7 7 0 0 1 14 0 a 7 7 0 0 1 14 0 a 7 7 0 0 1 14 0"/>'
            )
        else:
            for z in (-6, 6):
                wire((z, -15), (z, 15))
        put("</g>")
        value = values[k] + (" V DC" if k[0] == "V" else "")
        if horizontal:
            text(u, y1 - 24, f"{k}  {value}", color=ACCENT, size=15)
        else:
            text(x1 + 34, v - 3, k, "start")
            text(x1 + 34, v + 16, value, "start", ACCENT, 15)

    # Column of every chain node, with extra room where several shunts hang.
    # The first node sits on the source unless a shunt also hangs there.
    xs, x = [], LEFT + (110 if shunts.get(chain[0]) else 0)
    for i, n in enumerate(chain):
        if i:
            x += STEP
        xs.append(x)
        x += SHUNT_GAP * max(0, len(shunts.get(n, [])) - 1)
    out_x = xs[-1] + (80 if shunts.get(chain[-1]) else 0)
    right = max(out_x, xs[-1]) + 60
    width = right + 70

    element(source, LEFT, BOTTOM, LEFT, TOP, "0")
    if xs[0] > LEFT:
        wire((LEFT, TOP), (xs[0], TOP))
    for i, k in enumerate(links):
        start = xs[i] + SHUNT_GAP * max(0, len(shunts.get(chain[i], [])) - 1)
        element(k, start, TOP, xs[i + 1], TOP, chain[i])
    for i, n in enumerate(chain):
        hang = shunts.get(n, [])
        for j, k in enumerate(hang):
            sx = xs[i] + SHUNT_GAP * j
            if j:
                wire((sx - SHUNT_GAP, TOP), (sx, TOP))
                dot(sx - SHUNT_GAP, TOP)
            element(k, sx, TOP, sx, BOTTOM, n)
        dot(xs[i], TOP)
        if i < len(chain) - 1:
            text(xs[i] - 8, TOP - 12, n, "end", TEAL, 15)
    last = xs[-1] + SHUNT_GAP * max(0, len(shunts.get(chain[-1], [])) - 1)
    wire((last, TOP), (right, TOP))
    put(f'<circle cx="{right:g}" cy="{TOP}" r="5" fill="white"/>')
    text(right + 12, TOP + 5, chain[-1], "start", TEAL, 16)
    # Ground rail under the source and every shunt, with one ground symbol.
    lowest = max(
        [
            xs[i] + SHUNT_GAP * (len(shunts.get(n, [])) - 1)
            for i, n in enumerate(chain)
            if shunts.get(n)
        ]
        or [LEFT]
    )
    wire((LEFT, BOTTOM), (max(lowest, LEFT), BOTTOM))
    for i, n in enumerate(chain):
        for j in range(len(shunts.get(n, []))):
            sx = xs[i] + SHUNT_GAP * j
            if sx not in (LEFT, lowest):
                dot(sx, BOTTOM)
    gx = (LEFT + max(lowest, LEFT)) / 2 if lowest > LEFT else LEFT
    wire((gx, BOTTOM), (gx, BOTTOM + 12))
    for i in range(3):
        a = 14 - 5 * i
        wire((gx - a, BOTTOM + 12 + 5 * i), (gx + a, BOTTOM + 12 + 5 * i))
    height = BOTTOM + 60
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:g}" height="{height}" '
        f'viewBox="0 0 {width:g} {height}"><g fill="none" stroke="{INK}" stroke-width="2.5" '
        f'stroke-linejoin="round" stroke-linecap="round">{"".join(parts)}</g></svg>'
    )

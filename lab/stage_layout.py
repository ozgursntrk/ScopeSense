"""Place cascaded amplifier stages from signal connectivity, independent of row order."""

from .spice import scalar


def cascade(rows, cv):
    """Route unambiguous base-driven chains. Decline if any branch lacks a role."""
    transistors = [r for r in rows if r[0][0] == "Q"]
    if not 1 <= len(transistors) <= 6 or any(r[0][0] not in "QVRCL" for r in rows):
        return None
    rails = {"0": 0}
    drives = []
    supply = {}
    for row in rows:
        name, pins, value = row
        if name.startswith("V"):
            if pins[1] != "0" or value == "?":
                return None
            v = scalar(value)
            if v:
                rails[pins[0]] = v
                supply[pins[0]] = row
            else:
                drives.append(row)
    if (
        len(drives) != 1
        or not supply
        or len(supply) != len([r for r in rows if r[0][0] == "V"]) - 1
    ):
        return None
    top, bottom = max(rails, key=rails.get), min(rails, key=rails.get)
    if len(rails) > 3 or set(supply) - {top, bottom}:
        return None
    # Do not fold distinct pins onto the same stage coordinates.
    if any(len(set(q[1])) < 3 for q in transistors):
        return None
    remaining = [r for r in rows if r[0][0] in "RCL"]
    stages = []
    node = drives[0][1][0]
    todo = list(transistors)
    # Follow a drive through coupling elements, then collector or emitter taps.
    while todo:
        group = [q for q in todo if q[1][1] == node]
        if not group:
            links = [r for r in remaining if node in r[1] and not set(r[1]) & rails.keys()]
            if len(links) != 1:
                return None
            link = links[0]
            remaining.remove(link)
            dest = next((n for n in link[1] if n != node), None)
            if not dest:
                return None
            stages.append(("link", node, link, dest))
            node = dest
            continue
        for q in group:
            todo.remove(q)
        if len(group) == 2:
            group.sort(key=lambda r: r[2])
            a, b = group
            if (
                (a[2], b[2]) != ("QNPN", "QPNP")
                or a[1][2] != b[1][2]
                or (a[1][0], b[1][0]) != (top, bottom)
            ):
                return None
            stages.append(("pair", node, group, a[1][2]))
            node = a[1][2]
        elif len(group) == 1:
            q = group[0]
            c, base, e = q[1]
            upper = [u for u in todo if u[1][2] == c and c not in rails and u[2] == q[2] == "QNPN"]
            if len(upper) == 1 and len(transistors) == 2:
                todo.remove(upper[0])
                stages.append(("stack", base, [q, upper[0]], upper[0][1][0]))
                node = upper[0][1][0]
                continue
            target = {u[1][1] for u in todo}
            node = e if e in target or c in rails else c
            stages.append(("stage", base, q, node))
        else:
            return None
        if node in rails and todo:
            return None

    def branch(r, n, a, b):
        if r[1][0] != n:
            a, b = b, a
        cv.two_pin(*r, *a, *b)

    rail_y = {top: -245, bottom: 245}
    rail_x = {top: [], bottom: []}

    def terminate(n, x, y):
        if n == "0":
            cv.ground(x, y)
        else:
            cv.wire((x, y), (x, rail_y[n]))
            rail_x[n].append(x)

    taps = {}

    def tap(n, x, y):
        if n in rails:
            terminate(n, x, y)
        else:
            taps[n] = (x, y)
            cv.node_label(x, y, n)

    x = 0
    src = drives[0]
    cv.two_pin(*src, 0, 0, 0, 140, ac_source=True)
    cv.ground(0, 140)
    tap(src[1][0], 0, 0)
    for kind, base, part, dest in stages:
        if base not in taps:
            return None
        bx, by = taps[base]
        if kind == "link":
            if dest in taps:
                return None
            x += 155
            branch(part, base, (bx, by), (x, by))
            tap(dest, x, by)
            continue
        if kind == "stack":
            if bx == 0 or by != 0:
                return None
            x += 165
            low, high = part
            cv.bjt(*low, x, 90)
            cv.bjt(*high, x, -90)
            cv.wire((x, -42), (x, 42))
            tap(low[1][0], x, 0)
            tap(low[1][2], x, 138)
            tap(dest, x, -138)
            cv.wire((bx, by), (bx, 90), (x - 70, 90))
            cv.wire((bx, -90), (x - 70, -90))
            tap(high[1][1], bx, -90)
            continue
        x += 205
        j = x - 105
        cv.wire((bx, by), (j, by), (j, 0))
        if kind == "pair":
            for q, sign in zip(part, (-1, 1)):
                cv.bjt(*q, x, sign * 100, invert=sign > 0)
                terminate(q[1][0], x, sign * 148)
                cv.wire((j, 0), (j, sign * 100), (x - 70, sign * 100))
            cv.dot(j, 0)
            cv.wire((x, -52), (x, 52))
            cv.dot(x, 0)
            x += 110
            cv.wire((x - 110, 0), (x, 0))
            tap(dest, x, 0)
        else:
            cv.wire((j, 0), (x - 70, 0))
            inv = part[2] == "QPNP"
            cv.bjt(*part, x, 0, invert=inv)
            for leg, y in zip((part[1][0], part[1][2]), (78, -78) if inv else (-78, 78)):
                cv.wire((x, 48 if y > 0 else -48), (x, y))
                tap(leg, x, y)

    occupied = set()
    feedback = False
    for r in remaining:
        a, b = r[1]
        if b in taps and a in rails:
            a, b = b, a
        if a not in taps or taps[a][0] == 0 and b == "0":
            return None
        x1, y1 = taps[a]
        if b in rails:
            sign = -1 if b == top else 1
            if (x1, sign) in occupied or sign * y1 < 0:
                return None
            occupied.add((x1, sign))
            end = sign * (185 if b == "0" and bottom != "0" else 245)
            if abs(end - y1) < 55:
                return None
            branch(r, a, (x1, y1), (x1, end))
            terminate(b, x1, end)
        elif b in taps:
            x2, y2 = taps[b]
            if x1 == x2 and abs(y1 - y2) >= 70:
                branch(r, a, (x1, y1), (x2, y2))
            elif not feedback and abs(x1 - x2) > 200 and min(y1, y2) >= 0:
                feedback = True
                # Global feedback goes below the supply, with explicit junctions only at taps.
                cv.wire((x1, y1), (x1 + 62, y1), (x1 + 62, 315))
                cv.wire((x2, y2), (x2 + 62, y2), (x2 + 62, 315))
                branch(r, a, (x1 + 62, 315), (x2 + 62, 315))
            else:
                return None
        else:
            return None
    for n, r in supply.items():
        y = rail_y[n]
        if not rail_x[n]:
            return None
        cv.wire((-75, y), (max(rail_x[n]), y))
        for sx in rail_x[n]:
            cv.dot(sx, y)
        cv.node_label(-75, y, n)
        cv.two_pin(*r, -75, y, -75, y + 110, side=-1)
        cv.ground(-75, y + 110)
    return cv.render()

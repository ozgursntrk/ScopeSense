"""Place cascaded BJT/MOSFET amplifier stages from signal connectivity, independent of row order."""

from .spice import scalar


def _is_n_type(row):
    return row[2] in ("QNPN", "Q200", "Q300", "MN", "MEE", "MSW")


def _is_p_type(row):
    return row[2] in ("QPNP", "MP")


def _draw_device(cv, row, x, y, *, mirror=False, invert=False):
    if row[0].startswith("M"):
        cv.mosfet(*row, x, y, mirror=mirror, invert=invert)
    else:
        cv.bjt(*row, x, y, mirror=mirror, invert=invert)


def cascade(rows, cv):
    """Route unambiguous base/gate-driven BJT & MOSFET chains (including cascode, active-load,
    bypass capacitors, AC-coupled multi-stage amplifiers, and complementary push-pull outputs).
    Decline if any branch lacks an unambiguous electrical role.
    """
    transistors = [r for r in rows if r[0][0] in ("Q", "M")]
    if not 1 <= len(transistors) <= 6 or any(r[0][0] not in "QMVRCL" for r in rows):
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
    # Allow at most 2 non-ground supply rails (e.g. +Vcc/-Vee) plus an optional single DC bias voltage
    # (e.g. VB on an active PMOS load gate), or standard 1–2 supply rails.
    non_gnd_supplies = set(supply) - {top, bottom}
    if len(non_gnd_supplies) > 1:
        return None
    # Do not fold distinct primary pins (C/B/E or D/G/S) onto the same stage coordinates.
    if any(len(set(q[1][:3])) < 3 for q in transistors):
        return None

    remaining = [r for r in rows if r[0][0] in "RCL"]
    stages = []
    node = drives[0][1][0]
    todo = list(transistors)
    # Follow a drive through coupling elements, then collector/drain or emitter/source taps.
    while todo:
        group = [q for q in todo if q[1][1] == node]
        if not group:
            links = [
                r
                for r in remaining
                if node in r[1] and not (set(r[1]) & (set(rails) | non_gnd_supplies))
            ]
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
            group.sort(key=lambda r: (0 if _is_n_type(r) else 1, r[2]))
            a, b = group
            if (
                not (_is_n_type(a) and _is_p_type(b))
                or a[1][2] != b[1][2]
                or (a[1][0], b[1][0]) != (top, bottom)
            ):
                return None
            stages.append(("pair", node, group, a[1][2]))
            node = a[1][2]
        elif len(group) == 1:
            q = group[0]
            c, base, e = q[1][:3]
            # Vertical cascode stack (N-type on N-type: Q2/M2 source/emitter == Q1/M1 collector/drain)
            upper = [
                u
                for u in todo
                if u[1][2] == c and c not in rails and _is_n_type(u) and _is_n_type(q)
            ]
            if len(upper) == 1 and len(transistors) == 2:
                todo.remove(upper[0])
                stages.append(("stack", base, [q, upper[0]], upper[0][1][0]))
                node = upper[0][1][0]
                continue
            # Active-loaded inverter / CS stage (N-type below, P-type active load above sharing drain/collector)
            pload = [
                u
                for u in todo
                if u[1][0] == c
                and c not in rails
                and _is_n_type(q)
                and _is_p_type(u)
                and u[1][2] == top
            ]
            if len(pload) == 1 and len(transistors) == 2:
                todo.remove(pload[0])
                stages.append(("active_load", base, [q, pload[0]], c))
                node = c
                continue
            target = {u[1][1] for u in todo}
            node = e if e in target or c in rails else c
            stages.append(("stage", base, q, node))
        else:
            return None
        if node in rails and todo:
            return None

    # Allow a trailing output coupling element (e.g. CO from last collector/emitter to out -> RL)
    tx_nodes = {p for q in transistors for p in q[1][:3]}
    while True:
        tail_links = [
            r
            for r in remaining
            if node in r[1] and not (set(r[1]) & (set(rails) | non_gnd_supplies))
        ]
        if len(tail_links) != 1:
            break
        link = tail_links[0]
        dest = next((n for n in link[1] if n != node), None)
        if not dest or dest in tx_nodes or dest in {s[1] for s in stages}:
            break
        # Only follow as an output coupling link if dest has a shunt load to ground/rail
        if not any(dest in r[1] and (set(r[1]) & rails.keys()) for r in remaining if r is not link):
            break
        remaining.remove(link)
        stages.append(("link", node, link, dest))
        node = dest

    def branch(r, n, a, b, **kwargs):
        if r[1][0] != n:
            a, b = b, a
        cv.two_pin(*r, *a, *b, **kwargs)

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
    first_is_active_load = bool(stages and stages[0][0] == "active_load")
    src_y = 95 if first_is_active_load else 0
    cv.two_pin(*src, 0, src_y, 0, src_y + 125, ac_source=True)
    cv.ground(0, src_y + 125)
    tap(src[1][0], 0, src_y)
    bias_pins = {}

    for idx_s, (kind, base, part, dest) in enumerate(stages):
        if base not in taps:
            return None
        bx, by = taps[base]
        if kind == "link":
            if dest in taps:
                return None
            # Step cleanly back to the midline y=0 for inter-stage coupling OR trailing output coupling
            # so bias dividers and output load resistors always have full vertical clearance!
            is_trailing = idx_s == len(stages) - 1
            next_is_stage = (
                idx_s + 1 < len(stages)
                and stages[idx_s + 1][0] in ("stage", "stack", "pair", "active_load")
                and stages[idx_s + 1][1] == dest
            )
            if (next_is_stage or is_trailing) and by != 0:
                step_x = max(x, bx) + 36
                cv.wire((bx, by), (step_x, by), (step_x, 0))
                x = step_x + 155
                branch(part, base, (step_x, 0), (x, 0))
                tap(dest, x, 0)
            else:
                x = max(x, bx) + 155
                branch(part, base, (bx, by), (x, by))
                tap(dest, x, by)
            continue
        if kind == "stack":
            if bx == 0 or by != 0:
                return None
            x += 165
            low, high = part
            _draw_device(cv, low, x, 90)
            _draw_device(cv, high, x, -90)
            cv.wire((x, -42), (x, 42))
            tap(low[1][0], x, 0)
            tap(low[1][2], x, 138)
            tap(dest, x, -138)
            cv.wire((bx, by), (bx, 90), (x - 70, 90))
            cv.wire((bx, -90), (x - 70, -90))
            tap(high[1][1], bx, -90)
            continue
        if kind == "active_load":
            x += 205
            low, high = part
            _draw_device(cv, low, x, 95)
            _draw_device(cv, high, x, -95, invert=True)
            # Connect input to low gate/base
            cv.wire((bx, by), (x - 105, by), (x - 105, 95), (x - 70, 95))
            # Shared output drain/collector between low and high
            cv.wire((x, -47), (x, 47))
            cv.wire((x, 0), (x + 75, 0))
            tap(dest, x + 75, 0)
            # Top source/emitter to +rail, bottom source/emitter to 0/tail
            terminate(high[1][2], x, -143)
            tap(low[1][2], x, 143)
            # Active load gate/base bias node
            bg = high[1][1]
            if bg in non_gnd_supplies:
                bias_pins[bg] = (x - 70, -95)
            elif bg == dest:
                cv.wire((x - 70, -95), (x - 95, -95), (x - 95, 0), (x, 0))
                cv.dot(x, 0)
            else:
                cv.wire((x - 70, -95), (x - 105, -95))
                tap(bg, x - 105, -95)
            continue
        x += 205
        j = x - 105
        cv.wire((bx, by), (j, by), (j, 0))
        if kind == "pair":
            for q, sign in zip(part, (-1, 1)):
                _draw_device(cv, q, x, sign * 100, invert=sign > 0)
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
            inv = _is_p_type(part)
            _draw_device(cv, part, x, 0, invert=inv)
            for leg, y in zip((part[1][0], part[1][2]), (78, -78) if inv else (-78, 78)):
                cv.wire((x, 48 if y > 0 else -48), (x, y))
                tap(leg, x, y)

    occupied = {}
    feedback = False
    for r in remaining:
        a, b = r[1]
        if b in taps and a in rails:
            a, b = b, a
        if a not in taps or (taps[a][0] == 0 and b == "0"):
            return None
        x1, y1 = taps[a]
        if b in rails:
            sign = -1 if b == top else 1
            if sign * y1 < 0:
                return None
            slot = occupied.get((x1, sign), 0)
            if slot >= 2:
                return None
            occupied[(x1, sign)] = slot + 1
            rx = x1 + slot * 72
            if slot:
                cv.wire((x1, y1), (rx, y1))
                cv.dot(x1, y1)
            end = sign * (185 if b == "0" and bottom != "0" else 245)
            if abs(end - y1) < 55:
                return None
            branch(r, a, (rx, y1), (rx, end), side=(1 if slot else -1))
            terminate(b, rx, end)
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

    # Render any dedicated DC gate/base bias source cleanly on its pin
    for bn in non_gnd_supplies:
        if bn not in bias_pins:
            return None
        px, py = bias_pins[bn]
        bx_s = px - 55
        cv.wire((px, py), (bx_s, py))
        cv.node_label(bx_s, py, bn, dx=-8, dy=-10, anchor="end")
        cv.two_pin(*supply[bn], bx_s, py, bx_s, py + 88, side=-1)
        cv.ground(bx_s, py + 88)

    for n, r in supply.items():
        if n in non_gnd_supplies:
            continue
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

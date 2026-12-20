"""Graph layouts for buffered passive networks and matched current sinks."""


def branch(cv, row, first, a, b, **kwargs):
    if row[1][0] != first:
        a, b = b, a
    cv.two_pin(*row, *a, *b, **kwargs)


def buffered_network(rows, cv):
    amps = [r for r in rows if r[0][0] == "E"]
    drives = [r for r in rows if r[0][0] == "V"]
    passive = [r for r in rows if r[0][0] in "RCL"]
    if len(amps) != 1 or len(drives) != 1 or len(passive) != 4 or len(rows) != 6:
        return
    out, ref, plus, minus = amps[0][1]
    vin, gnd = drives[0][1]
    if out != minus or ref != "0" or gnd != "0":
        return
    internal = {p for r in passive for p in r[1]} - {vin, plus, out, "0"}
    if len(internal) != 1 or len({vin, plus, out, "0"}) != 4:
        return
    mid = internal.pop()
    edges = {frozenset(r[1]): r for r in passive}
    locations = [
        (vin, mid, (60, 210), (205, 210)),
        (mid, plus, (205, 210), (350, 210)),
        (plus, "0", (350, 210), (350, 335)),
        (mid, out, (205, 48), (615, 48)),
    ]
    for a, b, start, end in locations:
        row = edges.get(frozenset((a, b)))
        if not row:
            return
        branch(cv, row, a, start, end)
    cv.two_pin(*drives[0], 60, 210, 60, 335, ac_source=True)
    cv.ground(60, 335)
    cv.ground(350, 335)
    cv.opamp(*amps[0], 500, 184)
    cv.wire((350, 210), (435, 210))
    cv.wire((205, 210), (205, 48))
    cv.wire((435, 158), (397, 158), (397, 96), (615, 96))
    cv.wire((565, 184), (615, 184), (615, 48))
    cv.dot(615, 96)
    for x, y, name in [(60, 210, vin), (205, 210, mid), (350, 210, plus), (615, 184, out)]:
        cv.node_label(x, y, name, dy=22 if name == mid else -10)
    return cv.render()


def mirror_bank(rows, cv):
    devices = [r for r in rows if r[0][0] == "M" and r[2] == "MN"]
    loads = [r for r in rows if r[0][0] == "R"]
    bias = [r for r in rows if r[0][0] == "V" and r[1][1] == "0"]
    if len(devices) < 2 or len(loads) != len(devices) or len(rows) != len(devices) * 2 + len(bias):
        return
    _, gate, source, _ = devices[0][1]
    if any(list(p[1:]) != [gate, source, source] for _, p, _ in devices):
        return
    drains = {r[1][0] for r in devices}
    if gate not in drains or len(drains) != len(devices) or source in drains or "0" in drains:
        return
    rails = {r[1][0]: r for r in bias}
    if len(rails) != len(bias) or drains.intersection(rails) or "0" in rails:
        return
    devices.sort(key=lambda r: r[1][0] != gate)
    taps = {}
    for i, device in enumerate(devices):
        drain = device[1][0]
        matches = [r for r in loads if drain in r[1]]
        if len(matches) != 1:
            return
        load = matches[0]
        rail = next((p for p in load[1] if p != drain), None)
        if rail not in rails or rail == source:
            return
        x = 160 + 240 * i
        taps.setdefault(rail, []).append(x)
        cv.mosfet(*device, x, 255, mirror=i == 0)
        branch(cv, load, rail, (x, 60), (x, 185))
        cv.wire((x, 185), (x, 207))
        cv.node_label(x, 185, drain, dx=-12, anchor="end")
        cv.wire((x, 303), (x, 355))
        cv.dot(x, 355)
        if i > 0:
            cv.wire((x - 70, 255), (x - 95, 255), (x - 95, 285))
            cv.dot(x - 95, 285)
    if set(rails) - set(taps) != (set() if source == "0" else {source}):
        return
    last = 160 + 240 * (len(devices) - 1)
    cv.wire((160, 185), (255, 185), (255, 285), (last - 95, 285))
    cv.wire((230, 255), (255, 255))
    cv.dot(255, 255)
    cv.wire((160, 355), (last, 355))
    if source == "0":
        cv.ground(160, 355)
    else:
        cv.wire((160, 355), (55, 355))
        cv.two_pin(*rails[source], 55, 355, 55, 465)
        cv.ground(55, 465)
        cv.node_label(160, 355, source, dy=22)
    for rail, xs in taps.items():
        if xs[-1] - xs[0] != 240 * (len(xs) - 1):
            return
        x = xs[0] - 120
        cv.wire((x, 60), (xs[-1], 60))
        cv.two_pin(*rails[rail], x, 60, x, 160, side=-1)
        cv.ground(x, 160)
        for x in xs:
            cv.node_label(x, 60, rail)
    return cv.render()

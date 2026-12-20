"""Universal topological schematic layouts powered by graph connectivity.

Provides clean textbook layouts for circuit families beyond single-stage/cascade templates:
- Full-wave diode bridge rectifiers (planar zero-crossing diamond)
- Diode-biased Class-AB complementary push-pull stages
- Multi-op-amp chains & instrumentation amplifiers (2–4 op-amps ordered by signal flow)
- Layered signal-flow + electrical-potential general fallback router (using networkx)
"""

from collections import defaultdict, deque
from html import escape

from .spice import scalar

INK = "#15364b"
TEAL = "#00796d"
ACCENT = "#a24b19"
RAIL = "#34657f"


def _branch(cv, row, first, a, b, **kwargs):
    if row[1][0] != first:
        a, b = b, a
    cv.two_pin(*row, *a, *b, **kwargs)


def bridge_rectifier(rows, cv):
    """Planar textbook diamond schematic for any 4-diode full-wave bridge rectifier."""
    diodes = [r for r in rows if r[0].startswith("D")]
    if len(diodes) != 4 or any(r[0][0] not in "DVRLC" for r in rows):
        return None
    # Identify dc_pos (shared cathode of 2 diodes) and dc_neg (shared anode of 2 diodes)
    by_cathode = defaultdict(list)
    by_anode = defaultdict(list)
    for d in diodes:
        a, k = d[1]
        by_anode[a].append(d)
        by_cathode[k].append(d)
    pos_cands = [n for n, ds in by_cathode.items() if len(ds) == 2]
    neg_cands = [n for n, ds in by_anode.items() if len(ds) == 2]
    if len(pos_cands) != 1 or len(neg_cands) != 1:
        return None
    dc_pos, dc_neg = pos_cands[0], neg_cands[0]
    if dc_pos == dc_neg:
        return None
    pos_ds = by_cathode[dc_pos]
    neg_ds = by_anode[dc_neg]
    if set(d[0] for d in pos_ds) & set(d[0] for d in neg_ds):
        return None
    ac_nodes = {d[1][0] for d in pos_ds}
    if ac_nodes != {d[1][1] for d in neg_ds} or len(ac_nodes) != 2:
        return None
    ac1, ac2 = sorted(ac_nodes)

    others = [r for r in rows if r not in diodes]
    vs = [r for r in others if r[0].startswith("V")]
    if len(vs) != 1:
        return None
    vsrc = vs[0]
    passives = [r for r in others if r is not vsrc]

    # Check source connects across (ac1, ac2) directly or via one series resistor on ac1/ac2
    v_set = set(vsrc[1])
    rs_in = None
    src_a, src_b = vsrc[1]
    if v_set == {ac1, ac2}:
        ac1, ac2 = src_a, src_b
    else:
        for p in passives:
            if p[0][0] in "RL" and (ac1 in p[1] or ac2 in p[1]):
                end_ac = ac1 if ac1 in p[1] else ac2
                far = p[1][1] if p[1][0] == end_ac else p[1][0]
                other_ac = ac2 if end_ac == ac1 else ac1
                if v_set == {far, other_ac}:
                    rs_in = p
                    ac1, ac2 = end_ac, other_ac
                    break
        if rs_in is None:
            return None

    loads = [p for p in passives if p is not rs_in]
    if any(set(p[1]) != {dc_pos, dc_neg} for p in loads):
        return None

    # Planar diamond geometry: ZERO wire crossings!
    # ac1=(360, 80) top, ac2=(360, 340) bottom, dc_neg=(230, 210) left, dc_pos=(490, 210) right
    top_pt = (360, 80)
    bot_pt = (360, 340)
    left_pt = (230, 210)
    right_pt = (490, 210)

    # AC source on the left
    vx = 80
    cv.two_pin(vsrc[0], vsrc[1], vsrc[2], vx, 80, vx, 340, side=-1, ac_source=(vsrc[2] == "0"))
    if rs_in is not None:
        far_n = rs_in[1][1] if rs_in[1][0] == ac1 else rs_in[1][0]
        cv.node_label(vx, 80, far_n, dx=-8, dy=-10, anchor="end")
        _branch(cv, rs_in, far_n, (vx, 80), (260, 80))
        cv.wire((260, 80), top_pt)
    else:
        cv.wire((vx, 80), top_pt)
    cv.wire((vx, 340), bot_pt)
    cv.node_label(*top_pt, ac1, dx=0, dy=-14, anchor="middle")
    cv.node_label(*bot_pt, ac2, dx=0, dy=24, anchor="middle")

    # Four diamond diodes with exact anode -> cathode orientation
    d_map = {
        (ac1, dc_pos): (top_pt, right_pt, 1),
        (ac2, dc_pos): (bot_pt, right_pt, -1),
        (dc_neg, ac1): (left_pt, top_pt, 1),
        (dc_neg, ac2): (left_pt, bot_pt, -1),
    }
    for d in diodes:
        a, k = d[1]
        p1, p2, side = d_map[(a, k)]
        cv.two_pin(d[0], d[1], d[2], p1[0], p1[1], p2[0], p2[1], side=side)

    # DC negative return (clean short stub left so ground is never squeezed inside acute corner)
    if dc_neg == "0":
        cv.dot(*left_pt)
        cv.wire(left_pt, (left_pt[0] - 28, left_pt[1]))
        cv.ground(left_pt[0] - 28, left_pt[1])
    else:
        cv.node_label(*left_pt, dc_neg, dx=-10, dy=-10, anchor="end")

    # DC positive output bus and parallel loads/reservoir caps
    out_x0 = 610
    cv.wire(right_pt, (out_x0, 210))
    cv.node_label(*right_pt, dc_pos, dx=10, dy=-14)
    load_bot_y = 340 if dc_neg == "0" else 400
    for i, ld in enumerate(loads):
        lx = out_x0 + i * 115
        if i:
            cv.wire((lx - 115, 210), (lx, 210))
            cv.dot(lx - 115, 210)
        _branch(cv, ld, dc_pos, (lx, 210), (lx, load_bot_y), side=1)
        if dc_neg == "0":
            cv.ground(lx, load_bot_y)
    if dc_neg != "0" and loads:
        last_x = out_x0 + (len(loads) - 1) * 115
        cv.wire(left_pt, (left_pt[0], load_bot_y), (last_x, load_bot_y))
        for i in range(len(loads)):
            cv.dot(out_x0 + i * 115, load_bot_y)
    return cv.render()


def class_ab_push_pull(rows, cv):
    """Textbook schematic for a diode-biased Class-AB complementary BJT push-pull stage."""
    qs = [r for r in rows if r[0].startswith("Q")]
    ds = [r for r in rows if r[0].startswith("D")]
    if len(qs) != 2 or not (1 <= len(ds) <= 3) or any(r[0][0] not in "QDRCVL" for r in rows):
        return None
    npn = next((q for q in qs if q[2] != "QPNP"), None)
    pnp = next((q for q in qs if q[2] == "QPNP"), None)
    if not npn or not pnp:
        return None
    nc, nb, ne = npn[1]
    pc, pb, pe = pnp[1]
    if ne != pe or ne == "0" or nb == pb or nc == pc:
        return None
    stage_out = ne

    others = [r for r in rows if r not in qs and r not in ds]
    pos_v = next((r for r in others if r[0].startswith("V") and nc in r[1] and "0" in r[1]), None)
    neg_v = next((r for r in others if r[0].startswith("V") and pc in r[1] and "0" in r[1]), None)
    sig_vs = [r for r in others if r[0].startswith("V") and r not in (pos_v, neg_v)]
    if len(sig_vs) != 1:
        return None
    vsrc = sig_vs[0]
    vin = vsrc[1][0] if vsrc[1][1] == "0" else vsrc[1][1]
    passives = [r for r in others if not r[0].startswith("V")]

    # Trace diode chain from nb down to pb (anode -> cathode)
    chain = []
    cur = nb
    rem_d = list(ds)
    while cur != pb and rem_d:
        nxt = next((d for d in rem_d if d[1][0] == cur), None)
        if not nxt:
            return None
        chain.append(nxt)
        rem_d.remove(nxt)
        cur = nxt[1][1]
    if cur != pb or rem_d:
        return None
    chain_nodes = [nb] + [d[1][1] for d in chain]

    r_top = next((p for p in passives if p[0].startswith("R") and set(p[1]) == {nc, nb}), None)
    r_bot = next((p for p in passives if p[0].startswith("R") and set(p[1]) == {pb, pc}), None)
    loads = [p for p in passives if set(p[1]) == {stage_out, "0"}]
    used_p = {p[0] for p in (r_top, r_bot) if p} | {p[0] for p in loads}
    rem_p = [p for p in passives if p[0] not in used_p]

    # Optional input coupling cap/resistor from vin to a node in chain_nodes
    cin = None
    in_tap = vin if vin in chain_nodes else None
    if in_tap is None and len(rem_p) == 1:
        p = rem_p[0]
        if vin in p[1]:
            far = p[1][1] if p[1][0] == vin else p[1][0]
            if far in chain_nodes:
                cin = p
                in_tap = far
                rem_p = []
    if in_tap is None or rem_p:
        return None

    # Layout coordinates
    top_y, bot_y = 60, 560
    mid_y = (top_y + bot_y) / 2  # 310
    col_x = 340
    qx = 540
    out_x = 660

    # Vertical positions along the bias column
    n_d = len(chain)
    nb_y = mid_y - 65 * n_d / 2
    pb_y = mid_y + 65 * n_d / 2
    nb_y = min(nb_y, 200)
    pb_y = max(pb_y, 420)
    step_y = (pb_y - nb_y) / n_d

    # Supply rails
    cv.wire((120, top_y), (qx, top_y), color=RAIL)
    cv.text(125, top_y - 10, f"{nc} ({pos_v[2]} V)" if pos_v else nc, "start", RAIL, 13, "bold")
    if pos_v:
        cv.two_pin(pos_v[0], pos_v[1], pos_v[2], 120, top_y, 120, top_y + 95, side=-1)
        cv.ground(120, top_y + 95)

    cv.wire((120, bot_y), (qx, bot_y), color=RAIL)
    cv.text(125, bot_y + 22, f"{pc} ({neg_v[2]} V)" if neg_v else pc, "start", RAIL, 13, "bold")
    if neg_v:
        cv.two_pin(neg_v[0], neg_v[1], neg_v[2], 120, bot_y, 120, bot_y - 95, side=-1)
        cv.wire((120, bot_y - 95), (85, bot_y - 95))
        cv.ground(85, bot_y - 95)

    # Bias resistors & diode string
    if r_top:
        _branch(cv, r_top, nc, (col_x, top_y), (col_x, nb_y), side=-1)
        cv.dot(col_x, top_y, color=RAIL)
    if r_bot:
        _branch(cv, r_bot, pb, (col_x, pb_y), (col_x, bot_y), side=-1)
        cv.dot(col_x, bot_y, color=RAIL)

    node_y = {nb: nb_y}
    for i, d in enumerate(chain):
        y1 = nb_y + i * step_y
        y2 = nb_y + (i + 1) * step_y
        cv.two_pin(d[0], d[1], d[2], col_x, y1, col_x, y2, side=1)
        node_y[d[1][1]] = y2
    for cn, cy in node_y.items():
        cv.node_label(col_x, cy, cn, dx=-10, dy=-10, anchor="end")

    # Input source + optional coupling element
    tap_y = node_y[in_tap]
    vx = 140
    if cin:
        cv.two_pin(vsrc[0], vsrc[1], vsrc[2], vx, tap_y, vx, tap_y + 115, side=-1, ac_source=(vsrc[2] == "0"))
        cv.ground(vx, tap_y + 115)
        cv.node_label(vx, tap_y, vin, dx=-8, dy=-10, anchor="end")
        _branch(cv, cin, vin, (vx, tap_y), (col_x, tap_y))
    else:
        cv.two_pin(vsrc[0], vsrc[1], vsrc[2], vx + 40, tap_y, vx + 40, tap_y + 115, side=-1, ac_source=(vsrc[2] == "0"))
        cv.ground(vx + 40, tap_y + 115)
        cv.wire((vx + 40, tap_y), (col_x, tap_y))

    # Complementary output pair Q1 (NPN) over Q2 (PNP inverted)
    cv.bjt(npn[0], npn[1], npn[2], qx, nb_y)
    cv.bjt(pnp[0], pnp[1], pnp[2], qx, pb_y, invert=True)
    cv.wire((col_x, nb_y), (qx - 70, nb_y))
    cv.wire((col_x, pb_y), (qx - 70, pb_y))
    cv.wire((qx, top_y), (qx, nb_y - 48), color=RAIL)
    cv.dot(qx, top_y, color=RAIL)
    cv.wire((qx, pb_y + 48), (qx, bot_y), color=RAIL)
    cv.dot(qx, bot_y, color=RAIL)
    cv.wire((qx, nb_y + 48), (qx, pb_y - 48))
    cv.dot(qx, mid_y)
    cv.wire((qx, mid_y), (out_x, mid_y))
    cv.node_label(out_x, mid_y, stage_out, dx=8, dy=-12)

    for i, ld in enumerate(loads):
        lx = out_x + i * 95
        if i:
            cv.wire((lx - 95, mid_y), (lx, mid_y))
            cv.dot(lx - 95, mid_y)
        _branch(cv, ld, stage_out, (lx, mid_y), (lx, mid_y + 135), side=1)
        cv.ground(lx, mid_y + 135)
    return cv.render()


def multi_opamp_layout(rows, cv):
    """Signal-flow schematic for 2–4 op-amp chains & instrumentation amplifiers."""
    es = [r for r in rows if r[0].startswith("E")]
    if not (2 <= len(es) <= 4) or any(r[0][0] not in "ERCLVD" for r in rows):
        return None
    # Skip single-pole macro (EGAIN + RP + CP + EBUF) handled by _opamp_circuit
    names = {r[0] for r in rows}
    if {"EGAIN", "RP", "CP", "EBUF"} <= names:
        return None
    if any(e[1][1] != "0" for e in es):
        return None

    from collections import Counter

    pin_counts = Counter(n for _, pins, _ in rows for n in pins)
    rail_sources = []
    sources = []
    for r in rows:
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
    passives = [r for r in rows if r[0][0] in "RCLD"]

    # Build directed signal graph between op-amps to assign columns (layers)
    node_to_passives = defaultdict(list)
    for idx, p in enumerate(passives):
        for n in p[1]:
            if n != "0":
                node_to_passives[n].append(idx)

    # Op-amp i feeds op-amp j if out_i reaches plus_j or minus_j via <=2 forward passives
    # without traversing back through op-amp i's own input pins (avoids instrumentation-amp RG cycles!).
    out_nodes = {e[1][0]: i for i, e in enumerate(es)}
    adj_dir = {i: set() for i in range(len(es))}
    indeg = {i: 0 for i in range(len(es))}
    preds_map = {i: set() for i in range(len(es))}
    for i, e in enumerate(es):
        out_i, _, plus_i, minus_i = e[1]
        own_inputs = {plus_i, minus_i} - {"0"}
        vis = {out_i: 0}
        dq = deque([out_i])
        while dq:
            cur = dq.popleft()
            d = vis[cur]
            if d >= 2:
                continue
            for pidx in node_to_passives[cur]:
                a, b = passives[pidx][1]
                nxt = b if a == cur else a
                if nxt == "0" or nxt in vis or nxt in own_inputs:
                    continue
                if nxt in out_nodes and out_nodes[nxt] != i:
                    continue
                vis[nxt] = d + 1
                dq.append(nxt)
        for j, ej in enumerate(es):
            if i == j:
                continue
            if (ej[1][2] in vis or ej[1][3] in vis) and j not in adj_dir[i]:
                adj_dir[i].add(j)
                preds_map[j].add(i)
                indeg[j] += 1

    # Longest path depth from sources in DAG via Kahn's topological sort
    q_topo = deque(i for i in range(len(es)) if indeg[i] == 0)
    topo = []
    while q_topo:
        u = q_topo.popleft()
        topo.append(u)
        for w in sorted(adj_dir[u]):
            indeg[w] -= 1
            if indeg[w] == 0:
                q_topo.append(w)

    layer = {}
    if len(topo) == len(es):
        for node in topo:
            preds = preds_map[node]
            layer[node] = (max(layer[p] for p in preds) + 1) if preds else 0
    else:
        for i in range(len(es)):
            layer[i] = i

    by_layer = defaultdict(list)
    for i in range(len(es)):
        by_layer[layer[i]].append(i)
    n_layers = max(by_layer) + 1

    # Position op-amps cleanly in columns, centering each column vertically
    col_step = 440
    row_step = 320
    max_per_col = max(len(v) for v in by_layer.values())
    total_h = max(1, max_per_col) * row_step
    op_pos = {}
    pin_pos = {}  # node -> (x, y) anchor
    for c in range(n_layers):
        group = by_layer[c]
        ox = 360 + c * col_step
        start_y = (total_h - (len(group) - 1) * row_step) / 2
        for k_i, idx in enumerate(group):
            oy = start_y + k_i * row_step
            op_pos[idx] = (ox, oy)
            e = es[idx]
            out_n, _, plus_n, minus_n = e[1]
            cv.opamp(e[0], e[1], e[2], ox, oy)
            # Local stubs
            min_stub = (ox - 125, oy - 26)
            pls_stub = (ox - 125, oy + 26)
            out_stub = (ox + 115, oy)
            if minus_n != "0":
                cv.wire((ox - 65, oy - 26), min_stub)
                cv.node_label(*min_stub, minus_n, dx=-8, dy=-10, anchor="end")
                pin_pos.setdefault(minus_n, min_stub)
            else:
                cv.wire((ox - 65, oy - 26), (ox - 92, oy - 26))
                cv.ground(ox - 92, oy - 26)
            if plus_n != "0":
                cv.wire((ox - 65, oy + 26), pls_stub)
                cv.node_label(*pls_stub, plus_n, dx=-8, dy=18, anchor="end")
                pin_pos.setdefault(plus_n, pls_stub)
            else:
                cv.wire((ox - 65, oy + 26), (ox - 92, oy + 26))
                cv.ground(ox - 92, oy + 26)
            cv.wire((ox + 65, oy), out_stub)
            cv.node_label(*out_stub, out_n, dx=-10, dy=20, anchor="end")
            pin_pos[out_n] = out_stub

    # Standalone rail badges on the first op-amp
    if rail_sources and 0 in op_pos:
        ox0, oy0 = op_pos[0]
        pos_n = neg_n = 0
        for (rname, rpins, _), rv in rail_sources:
            is_pos = rv > 0
            dx = -6 + (pos_n * 18 if is_pos else neg_n * 18)
            if is_pos:
                pos_n += 1
            else:
                neg_n += 1
            ry = oy0 - 74 if is_pos else oy0 + 74
            stem_y = oy0 - 32 if is_pos else oy0 + 32
            cv.put(f'<g data-element="{escape(rname)}" data-nodes="{escape(" ".join(rpins))}">')
            cv.wire((ox0 + dx, stem_y), (ox0 + dx, ry), color=RAIL)
            cv.dot(ox0 + dx, ry, color=RAIL)
            lbl = f"{rname} (GND)" if rv == 0 else f"{rname} ({'+' if rv > 0 else ''}{rv:g} V)"
            cv.text(ox0 + dx + 10, ry + 4, lbl, "start", RAIL, 12, "bold")
            cv.put("</g>")

    # Place signal sources on the far left aligned with their target op-amp input
    src_nodes = {}
    for s_i, (sname, sp, sval) in enumerate(sources):
        sn = sp[0]
        # Find target y from direct connection or 1-hop passive to an op-amp input
        ty = None
        if sn in pin_pos:
            ty = pin_pos[sn][1]
        else:
            for p in passives:
                if sn in p[1]:
                    far = p[1][1] if p[1][0] == sn else p[1][0]
                    if far in pin_pos:
                        ty = pin_pos[far][1]
                        break
        if ty is None:
            ty = 160 + s_i * 180
        sx = 80
        cv.two_pin(sname, sp, sval, sx, ty, sx, ty + 105, side=-1, ac_source=(sval == "0"))
        if sp[1] == "0":
            cv.ground(sx, ty + 105)
        cv.node_label(sx, ty, sn, dx=-8, dy=-10, anchor="end")
        src_nodes[sn] = (sx, ty)
        pin_pos[sn] = (sx, ty)

    # Route passives cleanly by role:
    # 1) Local feedback on one op-amp ({out_i, minus_i} or {out_i, plus_i})
    # 2) Ground shunts ({n, 0})
    # 3) Direct 2-anchor connections (inter-stage, source-to-input, or vertical RG between E1.minus & E2.minus)
    fb_count = defaultdict(int)
    shunt_count = defaultdict(int)
    remaining_p = []
    for p in passives:
        a, b = p[1]
        s = {a, b}
        matched = False
        for idx, e in enumerate(es):
            out_n, _, plus_n, minus_n = e[1]
            ox, oy = op_pos[idx]
            if minus_n != "0" and s == {out_n, minus_n}:
                lvl = fb_count[(idx, "m")]
                fb_count[(idx, "m")] += 1
                fy = oy - 108 - lvl * 56
                mx, my = ox - 125, oy - 26
                rx, ry = ox + 115, oy
                cv.wire((mx, my), (mx, fy))
                cv.wire((rx, ry), (rx, fy))
                _branch(cv, p, minus_n, (mx, fy), (rx, fy))
                matched = True
                break
            if plus_n != "0" and s == {out_n, plus_n}:
                lvl = fb_count[(idx, "p")]
                fb_count[(idx, "p")] += 1
                fy = oy + 115 + lvl * 54
                px, py = ox - 125, oy + 26
                rx, ry = ox + 115, oy
                cv.wire((px, py), (px, fy))
                cv.wire((rx, ry), (rx, fy))
                _branch(cv, p, plus_n, (px, fy), (rx, fy), side=-1)
                matched = True
                break
        if matched:
            continue
        if "0" in s:
            n = a if b == "0" else b
            if n in pin_pos:
                px, py = pin_pos[n]
                sc = shunt_count[n]
                shunt_count[n] += 1
                sx = px - sc * 75
                if sc:
                    cv.wire((px, py), (sx, py))
                _branch(cv, p, n, (sx, py), (sx, py + 115), side=-1)
                cv.ground(sx, py + 115)
                continue
        if a in pin_pos and b in pin_pos:
            ax, ay = pin_pos[a]
            bx, by = pin_pos[b]
            if abs(ax - bx) < 5 and abs(ay - by) >= 60:
                # Vertical bridge (e.g. Instrumentation Amp RG between E1.minus & E2.minus!)
                _branch(cv, p, a, (ax, ay), (bx, by), side=-1)
            elif abs(ay - by) < 5 and abs(ax - bx) >= 60:
                _branch(cv, p, a, (ax, ay), (bx, by))
            else:
                # Orthogonal L-step: draw horizontal passive on destination y!
                if ax > bx:
                    a, b = b, a
                    ax, ay, bx, by = bx, by, ax, ay
                step_x = ax + 32
                cv.wire((ax, ay), (step_x, ay), (step_x, by))
                _branch(cv, p, a, (step_x, by), (bx, by))
            continue
        remaining_p.append(p)

    # Connect direct source-to-opamp-input wires (when a source node IS an opamp input pin)
    for sn, (sx, sy) in src_nodes.items():
        for idx, e in enumerate(es):
            ox, oy = op_pos[idx]
            if sn == e[1][2]:
                cv.wire((sx, sy), (ox - 125, oy + 26))
            elif sn == e[1][3]:
                cv.wire((sx, sy), (ox - 125, oy - 26))

    if remaining_p:
        # Decline cleanly to general layered fallback if unplaced auxiliary passives remain
        return None
    return cv.render()


def layered_general_svg(rows, cv):
    """Universal networkx signal-flow + electrical-potential orthogonal schematic router.

    Replaces row-wrapping grids with true left-to-right signal layers and top-to-bottom
    potential ordering (+rail at top, active/signal devices in middle, GND/-rail at bottom),
    orienting series signal elements horizontally and rail/ground elements vertically.
    """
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

    # Build signal connectivity graph (excluding ground and DC power rails)
    neighbors = {idx: set() for idx in range(len(rows))}
    node_elems = defaultdict(list)
    for idx, (_, pins, _) in enumerate(rows):
        for n in pins:
            if n != "0" and n not in pos_rails and n not in neg_rails:
                node_elems[n].append(idx)
    for idxs in node_elems.values():
        for i in range(len(idxs)):
            for j in range(i + 1, len(idxs)):
                neighbors[idxs[i]].add(idxs[j])
                neighbors[idxs[j]].add(idxs[i])

    # Compute shortest-path signal depth from non-rail sources
    seeds = [
        idx
        for idx, (name, _, _) in enumerate(rows)
        if name[0] in ("V", "I") and name not in rail_v_names
    ]
    if not seeds:
        seeds = [idx for idx, (name, _, _) in enumerate(rows) if name[0] in ("V", "I")]
    if not seeds:
        seeds = [0]

    depth = {}
    dq = deque()
    for s in seeds:
        depth[s] = 0
        dq.append(s)
    while dq:
        u = dq.popleft()
        for w in sorted(neighbors[u]):
            if w not in depth:
                depth[w] = depth[u] + 1
                dq.append(w)

    max_sig_d = max((d for i, d in depth.items() if rows[i][0] not in rail_v_names), default=0)
    # Stack standalone DC rail sources cleanly in column 0 alongside input sources (instead of
    # wasting a full 270px column!) and assign unreachable elements after the rightmost signal column.
    raw_col = {}
    for idx, (name, pins, _) in enumerate(rows):
        if name in rail_v_names:
            raw_col[idx] = 0
        elif idx in depth:
            raw_col[idx] = depth[idx]
        else:
            raw_col[idx] = max_sig_d + 1

    # Shift columns so min column is 0
    min_c = min(raw_col.values())
    by_col = defaultdict(list)
    for idx, c in raw_col.items():
        by_col[c - min_c].append(idx)

    # Split any overcrowded column (>3 items) into adjacent columns so NOTHING wraps back to col 0!
    final_cols = []
    for c in sorted(by_col):
        items = by_col[c]
        # Sort vertically by electrical potential tier:
        # 0 = touches +rail, 1 = active device or signal passive, 2 = touches 0 or -rail
        def _tier(i):
            name, pins, _ = rows[i]
            pset = set(pins)
            if name in rail_v_names:
                return 2 if any(n in neg_rails for n in pset) else 0
            if pset & pos_rails.keys() and name[0] not in ("Q", "M", "E"):
                return 0
            if name[0] in ("Q", "M", "E"):
                return 1
            if "0" in pset or (pset & neg_rails.keys()):
                return 2
            return 1

        items.sort(key=lambda i: (_tier(i), rows[i][0]))
        max_rows_per_col = 3 if len(rows) <= 12 else 4
        for start in range(0, len(items), max_rows_per_col):
            final_cols.append(items[start : start + max_rows_per_col])

    # Precompute placed (col, row) for every element so horizontal orientation respects signal flow
    elem_pos = {}
    for c_i, col_items in enumerate(final_cols):
        for r_i, idx in enumerate(col_items):
            elem_pos[idx] = (c_i, r_i)

    col_w, row_h = 225, 220
    x0, y0 = 135, 130
    net_palette = ("#00796d", "#1d5b8c", "#9a4a1a", "#664085", "#2b6e3f", "#8c3b5b", "#3d5a80")
    signal_nets = sorted(
        {n for _, pins, _ in rows for n in pins if n != "0" and n not in pos_rails and n not in neg_rails}
    )
    net_color = {n: net_palette[i % len(net_palette)] for i, n in enumerate(signal_nets)}
    net_pins = defaultdict(list)

    # Average column of each signal net (for orienting horizontal passives left -> right)
    net_avg_col = {
        n: sum(elem_pos[i][0] for i in idxs) / len(idxs)
        for n, idxs in node_elems.items()
        if idxs
    }

    def _port(node, px, py, col, row, *, exit_dir="right", align="start", dx=8, dy=0, prefix="", top_pin=False):
        if node == "0":
            if top_pin:
                cv.wire((px, py), (px + 42, py))
                cv.ground(px + 42, py)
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

    for c_i, col_items in enumerate(final_cols):
        for r_i, idx in enumerate(col_items):
            name, pins, val = rows[idx]
            cx = x0 + c_i * col_w
            cy = y0 + r_i * row_h
            k = name[0]
            if k == "Q":
                cv.bjt(name, pins, val, cx + 12, cy)
                c_n, b_n, e_n = pins
                _port(c_n, cx + 12, cy - 48, c_i, r_i, exit_dir="right", dx=8, dy=-6, prefix="C:", top_pin=True)
                _port(b_n, cx - 58, cy, c_i, r_i, exit_dir="left", align="end", dx=4, dy=-17, prefix="B:")
                _port(e_n, cx + 12, cy + 48, c_i, r_i, exit_dir="right", dx=8, dy=14, prefix="E:")
            elif k == "M":
                cv.mosfet(name, pins, val, cx + 12, cy)
                d_n, g_n, s_n, _ = pins
                _port(d_n, cx + 12, cy - 48, c_i, r_i, exit_dir="right", dx=8, dy=-6, prefix="D:", top_pin=True)
                _port(g_n, cx - 58, cy, c_i, r_i, exit_dir="left", align="end", dx=4, dy=-17, prefix="G:")
                _port(s_n, cx + 12, cy + 48, c_i, r_i, exit_dir="right", dx=8, dy=14, prefix="S:")
            elif k == "E":
                cv.opamp(name, pins, val, cx, cy)
                out_n, ref_n, plus_n, minus_n = pins
                _port(minus_n, cx - 65, cy - 26, c_i, r_i, exit_dir="left", align="end", dx=4, dy=-17, prefix="-:")
                _port(plus_n, cx - 65, cy + 26, c_i, r_i, exit_dir="left", align="end", dx=4, dy=20, prefix="+:")
                _port(out_n, cx + 65, cy, c_i, r_i, exit_dir="right", dx=8, dy=-6, prefix="out:")
                if ref_n != "0":
                    cv.text(cx, cy + 72, f"ref:{ref_n}", "middle", TEAL, 11)
            else:
                # Series signal-path passives (neither pin on 0 or supply rail) draw horizontally!
                is_series_passive = (
                    k in "RCLD"
                    and "0" not in pins
                    and not (set(pins) & (pos_rails.keys() | neg_rails.keys()))
                )
                if is_series_passive:
                    p0, p1 = pins
                    x1, x2 = cx - 48, cx + 48
                    if net_avg_col.get(p0, c_i) <= net_avg_col.get(p1, c_i):
                        cv.two_pin(name, pins, val, x1, cy, x2, cy)
                        _port(p0, x1, cy, c_i, r_i, exit_dir="left", align="end", dx=4, dy=-16)
                        _port(p1, x2, cy, c_i, r_i, exit_dir="right", dx=6, dy=-16)
                    else:
                        cv.two_pin(name, pins, val, x2, cy, x1, cy)
                        _port(p1, x1, cy, c_i, r_i, exit_dir="left", align="end", dx=4, dy=-16)
                        _port(p0, x2, cy, c_i, r_i, exit_dir="right", dx=6, dy=-16)
                else:
                    # Vertical orientation: put +rail at top and 0/-rail at bottom
                    p0, p1 = pins
                    y1, y2 = cy - 42, cy + 42
                    is_ac = k == "V" and val == "0"
                    flip = (
                        k in "RCL"
                        and (p1 in pos_rails or p0 == "0" or p0 in neg_rails)
                        and p0 not in pos_rails
                    )
                    if flip:
                        cv.two_pin(name, pins, val, cx, y2, cx, y1, ac_source=is_ac)
                        _port(p1, cx, y1, c_i, r_i, exit_dir="right", dx=8, dy=-6, top_pin=True)
                        _port(p0, cx, y2, c_i, r_i, exit_dir="right", dx=8, dy=14)
                    else:
                        cv.two_pin(name, pins, val, cx, y1, cx, y2, ac_source=is_ac)
                        _port(p0, cx, y1, c_i, r_i, exit_dir="right", dx=8, dy=-6, top_pin=True)
                        _port(p1, cx, y2, c_i, r_i, exit_dir="right", dx=8, dy=14)

    # Clean channel-and-gutter orthogonal router (strictly outside component bounding boxes)
    gutter_use = defaultdict(int)
    channel_use = defaultdict(int)
    for net_name in signal_nets:
        pts = net_pins.get(net_name, [])
        if len(pts) < 2:
            continue
        col_hex = net_color[net_name]
        # Direct clean L-step connection if 2 pins sit in adjacent columns (eliminates pointless U-loops!)
        if len(pts) == 2:
            (x1, y1, c1, r1, d1), (x2, y2, c2, r2, d2) = sorted(pts, key=lambda p: p[0])
            if c2 == c1 + 1 and d1 == "right" and d2 == "left":
                if abs(y1 - y2) < 2:
                    cv.wire((x1, y1), (x2, y2), color=col_hex, width=1.8)
                else:
                    g_slot = gutter_use[c1]
                    gutter_use[c1] += 1
                    gx = x0 + c1 * col_w + 92 + (g_slot % 5) * 9
                    cv.wire((x1, y1), (gx, y1), (gx, y2), (x2, y2), color=col_hex, width=1.8)
                continue

        base_row = min(p[3] for p in pts)
        ch_slot = channel_use[base_row]
        channel_use[base_row] += 1
        lane_y = y0 + base_row * row_h + 86 + (ch_slot % 7) * 9

        trunk_xs = []
        for px, py, col, row, exit_dir in pts:
            g_col = col if exit_dir == "right" else (col - 1)
            g_slot = gutter_use[g_col]
            gutter_use[g_col] += 1
            if g_col < 0:
                gx = 24 + (g_slot % 5) * 9
            else:
                gx = x0 + g_col * col_w + 92 + (g_slot % 5) * 9
            cv.wire((px, py), (gx, py), (gx, lane_y), color=col_hex, width=1.6)
            cv.dot(gx, lane_y, color=col_hex)
            trunk_xs.append(gx)
        if trunk_xs:
            cv.wire((min(trunk_xs), lane_y), (max(trunk_xs), lane_y), color=col_hex, width=1.6)

    return cv.render()

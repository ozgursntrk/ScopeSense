"""Permutation-independent comparison of two shared circuit graphs.

The comparison ignores component IDs, net names, component order and the
orientation of symmetric two-terminal parts (resistors, capacitors and
inductors).  It returns a report with component precision/recall, pin and net
accuracy, and a flat list of yellow warning dictionaries for every pin that
cannot be aligned with the reference connectivity.
"""

from itertools import permutations
from math import perm

from scipy.optimize import linear_sum_assignment

from .spice import MODELS, scalar

SCHEMA = "scopesense.circuit_graph/1"
SYMMETRIC = {"R", "C", "L", "J", "S", "P"}
ORDERED = {"D", "V", "I", "Q", "M", "E"}
EXACT_ASSIGNMENTS = 5040
EXACT_NET_ASSIGNMENTS = 20000


def _pin_names(component):
    return [str(pin.get("name")) for pin in component.get("pins") or []]


def _components(graph):
    items = graph.get("components") if isinstance(graph, dict) else None
    return [c for c in (items or []) if isinstance(c, dict)]


def _norm_value(value):
    if value is None:
        return ""
    return str(value).strip()


def _same_value(a, b):
    a_text, b_text = _norm_value(a), _norm_value(b)
    if a_text in ("", "?") or b_text in ("", "?"):
        return True
    try:
        x, y = scalar(a_text), scalar(b_text)
    except (TypeError, ValueError):
        x = y = None
    if x is not None and y is not None:
        return abs(x - y) <= 0.01 * max(abs(x), abs(y), 1e-15)
    upper_a, upper_b = a_text.upper(), b_text.upper()
    if upper_a in MODELS and upper_b in MODELS:
        return MODELS[upper_a].split("(")[0] == MODELS[upper_b].split("(")[0]
    return upper_a == upper_b


def _value_similarity(ref, cand):
    return 1.0 if _same_value(ref.get("value"), cand.get("value")) else 0.0


def _component_box(component):
    points = [pin.get("point") for pin in component.get("pins") or [] if pin.get("point")]
    if not points:
        return None
    xs = [float(p[0]) for p in points if len(p) >= 2]
    ys = [float(p[1]) for p in points if len(p) >= 2]
    if not xs or not ys:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _geometry_score(ref, cand):
    """Small tie-breaker when both graphs preserve source boxes/points."""
    rbox, cbox = ref.get("bbox"), cand.get("bbox")
    if not (isinstance(rbox, (list, tuple)) and len(rbox) == 4):
        rbox = _component_box(ref)
    if not (isinstance(cbox, (list, tuple)) and len(cbox) == 4):
        cbox = _component_box(cand)
    if not rbox or not cbox:
        return 0.0
    centers_r = ((rbox[0] + rbox[2]) / 2, (rbox[1] + rbox[3]) / 2)
    centers_c = ((cbox[0] + cbox[2]) / 2, (cbox[1] + cbox[3]) / 2)
    diag_r = max(1.0, ((rbox[2] - rbox[0]) ** 2 + (rbox[3] - rbox[1]) ** 2) ** 0.5)
    diag_c = max(1.0, ((cbox[2] - cbox[0]) ** 2 + (cbox[3] - cbox[1]) ** 2) ** 0.5)
    distance = ((centers_r[0] - centers_c[0]) ** 2 + (centers_r[1] - centers_c[1]) ** 2) ** 0.5
    # Only reward close geometry, never enough to override pin connectivity.
    return max(0.0, 1.0 - distance / (diag_r + diag_c))


def _pin_map_names(ref, cand, flip=False):
    """Return ``(reference_pin_name, candidate_pin_name)`` pairs."""
    rnames = _pin_names(ref)
    cnames = _pin_names(cand)
    if len(rnames) != len(cnames):
        return [(name, name) for name in rnames if name in cnames]
    if ref.get("kind") in SYMMETRIC and len(rnames) == 2:
        pairs = list(zip(rnames, cnames, strict=True))
        return list(reversed(pairs)) if flip else pairs
    if rnames == cnames:
        return list(zip(rnames, cnames, strict=True))
    if len(set(rnames) & set(cnames)) == len(rnames):
        return [(name, name) for name in rnames]
    # Role names are authoritative when both graphs use them; otherwise fall
    # back to the stored pin order.
    return list(zip(rnames, cnames, strict=True))


def _explicit_net(net):
    if net is None:
        return None
    text = str(net).strip()
    return text or None


def _pin_match(ref_net, cand_net, net_map):
    rn, cn = _explicit_net(ref_net), _explicit_net(cand_net)
    if rn is None or cn is None:
        return rn is None and cn is None
    return net_map.get(rn) == cn


def _collect_constraints(pairs, ref_by_id, cand_by_id):
    ordered = []
    edges = []
    ref_nets, cand_nets = set(), set()
    for rid, cid in pairs:
        ref, cand = ref_by_id[rid], cand_by_id[cid]
        rpins = {pin.get("name"): pin for pin in ref.get("pins") or []}
        cpins = {pin.get("name"): pin for pin in cand.get("pins") or []}
        names = _pin_map_names(ref, cand, False)
        if (
            ref.get("kind") in SYMMETRIC
            and len(names) == 2
            and all(rpins.get(r) and cpins.get(c) for r, c in names)
        ):
            (r0, c0), (r1, c1) = names
            rn = (
                _explicit_net(rpins[r0].get("net")),
                _explicit_net(rpins[r1].get("net")),
            )
            cn = (
                _explicit_net(cpins[c0].get("net")),
                _explicit_net(cpins[c1].get("net")),
            )
            edges.append((rid, r0, r1, cid, c0, c1, rn, cn))
            ref_nets.update(n for n in rn if n is not None)
            cand_nets.update(n for n in cn if n is not None)
            continue
        for rname, cname in names:
            rpin, cpin = rpins.get(rname), cpins.get(cname)
            if rpin is None or cpin is None:
                continue
            rn = _explicit_net(rpin.get("net"))
            cn = _explicit_net(cpin.get("net"))
            ordered.append((rid, rname, cid, cname, rn, cn))
            if rn is not None:
                ref_nets.add(rn)
            if cn is not None:
                cand_nets.add(cn)
    return ordered, edges, ref_nets, cand_nets


def _score_map(net_map, ordered, edges):
    matches = sum(_pin_match(rn, cn, net_map) for _, _, _, _, rn, cn in ordered)
    for _, _, _, _, _, _, (r0, r1), (c0, c1) in edges:
        normal = _pin_match(r0, c0, net_map) + _pin_match(r1, c1, net_map)
        flipped = _pin_match(r0, c1, net_map) + _pin_match(r1, c0, net_map)
        matches += max(normal, flipped)
    return matches


def _search_net_map(ordered, edges, ref_nets, cand_nets):
    fixed = {}
    if "0" in ref_nets and "0" in cand_nets:
        fixed["0"] = "0"
    ref_keys = sorted(n for n in ref_nets if n not in fixed)
    cand_pool = sorted(n for n in cand_nets if n not in fixed.values())
    pool = cand_pool + [None] * max(0, len(ref_keys) - len(cand_pool))
    if not ref_keys:
        return fixed

    if perm(len(pool), len(ref_keys)) <= EXACT_NET_ASSIGNMENTS:
        best_score = -1
        best_map = dict(fixed)
        for choice in permutations(pool, len(ref_keys)):
            mapping = {**fixed, **dict(zip(ref_keys, choice, strict=True))}
            score = _score_map(mapping, ordered, edges)
            if score > best_score:
                best_score, best_map = score, mapping
                if best_score == sum(len(item[4:]) for item in ordered) + 2 * len(edges):
                    break
        return best_map

    # Larger circuits: start from an incidence-count assignment and hill-climb.
    counts = {}
    for _, _, _, _, rn, cn in ordered:
        if rn is not None and cn is not None and rn not in fixed and cn not in fixed.values():
            counts[(rn, cn)] = counts.get((rn, cn), 0) + 1
    for _, _, _, _, _, _, (r0, r1), (c0, c1) in edges:
        for rn in (r0, r1):
            for cn in (c0, c1):
                if rn and cn and rn not in fixed and cn not in fixed.values():
                    counts[(rn, cn)] = counts.get((rn, cn), 0) + 0.5
    starts = []
    if cand_pool:
        matrix = [[counts.get((rn, cn), 0) for cn in cand_pool] for rn in ref_keys]
        rows, cols = linear_sum_assignment([[-v for v in row] for row in matrix])
        assigned = {}
        for i, j in zip(rows, cols, strict=True):
            if matrix[i][j] > 0:
                assigned[ref_keys[i]] = cand_pool[j]
        starts.append({**fixed, **assigned})
    starts.append({**fixed, **{k: k for k in ref_keys if k in cand_pool}})
    starts.append({**fixed, **dict(zip(ref_keys, pool, strict=True))})
    best_score = -1
    best_vals = None
    for start in starts:
        vals = [start.get(k) for k in ref_keys]
        while True:
            mapping = {**fixed, **dict(zip(ref_keys, vals, strict=True))}
            current = _score_map(mapping, ordered, edges)
            better = None
            for i in range(len(ref_keys)):
                for j in range(i + 1, len(ref_keys)):
                    trial = list(vals)
                    trial[i], trial[j] = trial[j], trial[i]
                    score = _score_map(
                        {**fixed, **dict(zip(ref_keys, trial, strict=True))}, ordered, edges
                    )
                    if score > current:
                        better = trial
                        current = score
            unused = [v for v in pool if v not in vals]
            for i in range(len(ref_keys)):
                for value in unused:
                    trial = list(vals)
                    trial[i] = value
                    score = _score_map(
                        {**fixed, **dict(zip(ref_keys, trial, strict=True))}, ordered, edges
                    )
                    if score > current:
                        better = trial
                        current = score
            if better is None:
                break
            vals = better
        if current > best_score:
            best_score, best_vals = current, list(vals)
    return {**fixed, **dict(zip(ref_keys, best_vals or pool, strict=True))}


def _solve_alignment(pairs, ref_by_id, cand_by_id):
    ordered, edges, ref_nets, cand_nets = _collect_constraints(
        pairs, ref_by_id, cand_by_id
    )
    net_map = _search_net_map(ordered, edges, ref_nets, cand_nets)
    flat = []
    for rid, rname, cid, cname, rn, cn in ordered:
        flat.append((rn, cn, rid, rname, cid, cname))
    for rid, r0, r1, cid, c0, c1, rnets, cnets in edges:
        normal = _pin_match(rnets[0], cnets[0], net_map) + _pin_match(
            rnets[1], cnets[1], net_map
        )
        flipped = _pin_match(rnets[0], cnets[1], net_map) + _pin_match(
            rnets[1], cnets[0], net_map
        )
        if flipped > normal:
            flat.append((rnets[0], cnets[1], rid, r0, cid, c1))
            flat.append((rnets[1], cnets[0], rid, r1, cid, c0))
        else:
            flat.append((rnets[0], cnets[0], rid, r0, cid, c0))
            flat.append((rnets[1], cnets[1], rid, r1, cid, c1))
    matches = sum(_pin_match(rn, cn, net_map) for rn, cn, *_ in flat)
    return matches, net_map, flat


def _evaluate_mapping(mapping, ref_by_id, cand_by_id):
    pairs = sorted((rid, cid) for rid, cid in mapping.items() if cid)
    matches, net_map, _ = _solve_alignment(pairs, ref_by_id, cand_by_id)
    value_score = sum(
        _value_similarity(ref_by_id[rid], cand_by_id[cid]) for rid, cid in pairs
    )
    geometry = sum(_geometry_score(ref_by_id[rid], cand_by_id[cid]) for rid, cid in pairs)
    return (matches, value_score, geometry), net_map


def _candidate_mappings(ref_comps, cand_comps):
    """Generate component alignment candidates grouped by kind."""
    kinds = sorted({c.get("kind") for c in ref_comps} | {c.get("kind") for c in cand_comps})
    groups = []
    total = 1
    for kind in kinds:
        refs = [c["id"] for c in ref_comps if c.get("kind") == kind]
        if not refs:
            continue
        cands = [c["id"] for c in cand_comps if c.get("kind") == kind]
        slots = cands + [None] * max(0, len(refs) - len(cands))
        perms = list(dict.fromkeys(permutations(slots, len(refs))))
        total *= max(1, len(perms))
        groups.append((refs, perms))
    if total <= EXACT_ASSIGNMENTS:
        def exact(index, current):
            if index == len(groups):
                yield dict(current)
                return
            refs, perms = groups[index]
            for choice in perms:
                for ref_id, cand_id in zip(refs, choice, strict=True):
                    current[ref_id] = cand_id
                yield from exact(index + 1, current)
                for ref_id in refs:
                    current.pop(ref_id, None)

        yield from exact(0, {})
        return

    # Large groups: deterministic initial alignment by geometry/value, then
    # pairwise swaps within each kind until no swap improves the score.
    ref_by_id = {c["id"]: c for c in ref_comps}
    cand_by_id = {c["id"]: c for c in cand_comps}
    mapping = {}
    for kind in kinds:
        refs = [c["id"] for c in ref_comps if c.get("kind") == kind]
        cands = [c["id"] for c in cand_comps if c.get("kind") == kind]
        if not refs or not cands:
            for rid in refs:
                mapping[rid] = None
            continue
        matrix = [
            [
                _geometry_score(ref_by_id[rid], cand_by_id[cid])
                + 0.001 * _value_similarity(ref_by_id[rid], cand_by_id[cid])
                for cid in cands
            ]
            for rid in refs
        ]
        rows, cols = linear_sum_assignment([[-v for v in row] for row in matrix])
        used = {}
        for i, j in zip(rows, cols, strict=True):
            used[refs[i]] = cands[j]
        for rid in refs:
            mapping[rid] = used.get(rid)

    best_score = _evaluate_mapping(mapping, ref_by_id, cand_by_id)[0]
    improved = True
    while improved:
        improved = False
        for kind in kinds:
            refs = [c["id"] for c in ref_comps if c.get("kind") == kind]
            used = {mapping.get(rid) for rid in refs}
            for cand_id in [c["id"] for c in cand_comps if c.get("kind") == kind]:
                if cand_id in used:
                    continue
                for rid in refs:
                    trial = dict(mapping)
                    trial[rid] = cand_id
                    score = _evaluate_mapping(trial, ref_by_id, cand_by_id)[0]
                    if score > best_score:
                        mapping, best_score, improved = trial, score, True
                        used = {mapping.get(r) for r in refs}
                        break
            for i in range(len(refs)):
                for j in range(i + 1, len(refs)):
                    trial = dict(mapping)
                    trial[refs[i]], trial[refs[j]] = mapping[refs[j]], mapping[refs[i]]
                    score = _evaluate_mapping(trial, ref_by_id, cand_by_id)[0]
                    if score > best_score:
                        mapping, best_score, improved = trial, score, True
    yield mapping


def compare_graphs(reference, candidate, *, ignore_values=False):
    """Compare two ``circuit_graph`` objects ignoring IDs, order and net names.

    Returns a report dictionary.  ``warnings`` is the flat yellow warning list:
    every item includes ``severity: "warning"``, ``color: "yellow"`` and, for
    wiring problems, the offending component/pin with expected/actual nets.
    """
    ref_comps = _components(reference)
    cand_comps = _components(candidate)
    ref_by_id = {c.get("id"): c for c in ref_comps}
    cand_by_id = {c.get("id"): c for c in cand_comps}
    ref_pin_count = sum(len(c.get("pins") or []) for c in ref_comps)

    if not ref_comps and not cand_comps:
        return _report(ref_comps, cand_comps, {}, {}, [], 0, 0)
    if not ref_comps:
        warnings = _unmatched_warnings(cand_comps, "extra_component")
        return _report(ref_comps, cand_comps, {}, {}, warnings, 0, 0)
    if not cand_comps:
        warnings = _unmatched_warnings(ref_comps, "missing_component")
        return _report(
            ref_comps, cand_comps, {}, {}, warnings, 0, ref_pin_count
        )

    best = None
    for mapping in _candidate_mappings(ref_comps, cand_comps):
        score, net_map = _evaluate_mapping(mapping, ref_by_id, cand_by_id)
        if best is None or score > best[0]:
            best = (score, mapping, net_map)
        matched_count = sum(1 for value in mapping.values() if value is not None)
        if score[0] == ref_pin_count and score[1] == matched_count:
            break
    _, mapping, _ = best

    pairs = sorted((rid, cid) for rid, cid in mapping.items() if cid)
    _, net_map, flat = _solve_alignment(pairs, ref_by_id, cand_by_id)
    warnings = []
    matched_pins = 0
    for rn, cn, ref_id, rname, cand_id, cname in flat:
        if _pin_match(rn, cn, net_map):
            matched_pins += 1
        else:
            warnings.append(
                {
                    "code": "pin_net_mismatch",
                    "severity": "warning",
                    "color": "yellow",
                    "component": ref_id,
                    "pin": rname,
                    "candidate": cand_id,
                    "candidate_pin": cname,
                    "expected": rn,
                    "actual": cn,
                    "message": f"{ref_id}.{rname}: expected net {rn!r}, got {cn!r}.",
                }
            )
    for rid in mapping:
        cand_id = mapping.get(rid)
        if cand_id is None:
            ref = ref_by_id[rid]
            for pin in ref.get("pins") or []:
                pname, pnet = pin.get("name"), _explicit_net(pin.get("net"))
                warnings.append(
                    {
                        "code": "missing_component",
                        "severity": "warning",
                        "color": "yellow",
                        "component": rid,
                        "pin": pname,
                        "expected": pnet,
                        "actual": None,
                        "message": f"{rid}.{pname}: component is missing (expected net {pnet!r}).",
                    }
                )
        elif not ignore_values:
            ref, cand = ref_by_id[rid], cand_by_id[cand_id]
            if not _same_value(ref.get("value"), cand.get("value")):
                warnings.append(
                    {
                        "code": "value_mismatch",
                        "severity": "warning",
                        "color": "yellow",
                        "component": rid,
                        "pin": None,
                        "candidate": cand_id,
                        "expected": ref.get("value"),
                        "actual": cand.get("value"),
                        "message": (
                            f"{rid}: expected value {ref.get('value')!r}, "
                            f"got {cand.get('value')!r}."
                        ),
                    }
                )
    matched_cand = {cid for cid in mapping.values() if cid is not None}
    for cand in cand_comps:
        if cand.get("id") in matched_cand:
            continue
        for pin in cand.get("pins") or []:
            pname, pnet = pin.get("name"), _explicit_net(pin.get("net"))
            warnings.append(
                {
                    "code": "extra_component",
                    "severity": "warning",
                    "color": "yellow",
                    "component": cand.get("id"),
                    "pin": pname,
                    "expected": None,
                    "actual": pnet,
                    "message": (
                        f"{cand.get('id')}.{pname}: unexpected component on net {pnet!r}."
                    ),
                }
            )
    # A matched component with a missing candidate pin is not present in
    # ``flat``; report those pins explicitly as well.
    for rid, cid in pairs:
        ref_names = _pin_names(ref_by_id[rid])
        cand_names = set(_pin_names(cand_by_id[cid]))
        mapped_names = {item[3] for item in flat if item[2] == rid}
        for rname in ref_names:
            if rname in mapped_names or rname in cand_names:
                continue
            rpin = next(
                (p for p in ref_by_id[rid].get("pins") or [] if p.get("name") == rname),
                {},
            )
            pnet = _explicit_net(rpin.get("net"))
            warnings.append(
                {
                    "code": "missing_pin",
                    "severity": "warning",
                    "color": "yellow",
                    "component": rid,
                    "pin": rname,
                    "expected": pnet,
                    "actual": None,
                    "message": f"{rid}.{rname}: pin is missing (expected net {pnet!r}).",
                }
            )
    warnings.sort(key=lambda w: (str(w.get("component")), str(w.get("pin")), w["code"]))
    return _report(
        ref_comps,
        cand_comps,
        mapping,
        net_map,
        warnings,
        matched_pins,
        ref_pin_count,
        flat=flat,
    )


def warning_list(reference, candidate, **kwargs):
    """Convenience wrapper returning only the yellow warning list."""
    return compare_graphs(reference, candidate, **kwargs)["warnings"]


def _unmatched_warnings(comps, code):
    warnings = []
    for comp in comps:
        for pin in comp.get("pins") or []:
            pnet = _explicit_net(pin.get("net"))
            expected = pnet if code == "missing_component" else None
            actual = None if code == "missing_component" else pnet
            message = (
                f"{comp.get('id')}.{pin.get('name')}: component is missing."
                if code == "missing_component"
                else f"{comp.get('id')}.{pin.get('name')}: unexpected component."
            )
            warnings.append(
                {
                    "code": code,
                    "severity": "warning",
                    "color": "yellow",
                    "component": comp.get("id"),
                    "pin": pin.get("name"),
                    "expected": expected,
                    "actual": actual,
                    "message": message,
                }
            )
    return warnings


def _report(
    ref_comps,
    cand_comps,
    mapping,
    net_map,
    warnings,
    matched_pins,
    ref_pin_total,
    *,
    flat=None,
):
    matched = sum(1 for value in mapping.values() if value is not None)
    cand_total = len(cand_comps)
    ref_total = len(ref_comps)
    precision = matched / cand_total if cand_total else 0.0
    recall = matched / ref_total if ref_total else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    ref_nets = sorted(
        {
            _explicit_net(pin.get("net"))
            for comp in ref_comps
            for pin in comp.get("pins") or []
            if _explicit_net(pin.get("net")) is not None
        }
    )
    flat_lookup = (
        {(item[2], item[3]): (item[4], item[5]) for item in flat} if flat else {}
    )
    cand_by_id = {c.get("id"): c for c in cand_comps}
    net_matches = 0
    for net in ref_nets:
        mapped_nets = []
        complete = True
        for comp in ref_comps:
            for pin in comp.get("pins") or []:
                if _explicit_net(pin.get("net")) != net:
                    continue
                target = flat_lookup.get((comp.get("id"), pin.get("name")))
                if target is None:
                    complete = False
                    break
                cid, cname = target
                cand = cand_by_id.get(cid)
                cpin = (
                    next((p for p in cand.get("pins") or [] if p.get("name") == cname), None)
                    if cand
                    else None
                )
                if cpin is None:
                    complete = False
                    break
                mapped_nets.append(_explicit_net(cpin.get("net")))
            if not complete:
                break
        if complete and mapped_nets and len(set(mapped_nets)) == 1:
            net_matches += 1
    return {
        "exact": not warnings and ref_total == cand_total and matched_pins == ref_pin_total,
        "mapping": {k: v for k, v in mapping.items() if v is not None},
        "net_mapping": {k: v for k, v in net_map.items() if v is not None},
        "component_matched": matched,
        "component_expected": ref_total,
        "component_found": cand_total,
        "component_precision": round(precision, 6),
        "component_recall": round(recall, 6),
        "component_f1": round(f1, 6),
        "pin_matches": matched_pins,
        "pin_total": ref_pin_total,
        "pin_accuracy": round(matched_pins / ref_pin_total, 6) if ref_pin_total else 1.0,
        "net_matches": net_matches,
        "net_total": len(ref_nets),
        "net_accuracy": round(net_matches / len(ref_nets), 6) if ref_nets else 1.0,
        "warnings": warnings,
    }

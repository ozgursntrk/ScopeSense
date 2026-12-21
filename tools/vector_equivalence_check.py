"""Exact, ID-independent circuit topology equivalence verifier.

Verifies pin-level electrical equivalence between two ``scopesense.circuit_graph/1``
graphs without modifying ``lab/graph_diff.py`` and without ever materializing
factorial ``n!`` permutation lists in memory.

Electrical semantics strictly enforced:
- Component IDs, net names, and component list order are ignored.
- Ground net ``"0"`` must map to ``"0"`` (never remapped to a signal net).
- Model family / device polarity is strictly matched:
  * BJT (``Q``): ``NPN`` vs ``PNP``, ordered pins ``(c, b, e)`` — swapping C/E fails.
  * MOSFET (``M``): ``NMOS`` vs ``PMOS``, ordered pins ``(d, g, s[, b])`` — swapping G/D/S fails.
  * Diode (``D``): ordered pins ``(a, b)`` — reversing anode/cathode fails.
  * Op-amp (``E``): ordered pins ``(out, plus, minus[, ref])`` — swapping +/- fails.
  * Voltage/Current sources (``V``, ``I``): ordered pins ``(a, b)`` — reversing polarity fails
    (preserving VDD vs VEE supply polarities).
  * Passive two-terminal parts (``R``, ``C``, ``L``, ``J``, ``S``, ``P``): symmetric
    unordered pin pair ``{a, b}``.

Algorithm:
1. Bipartite Weisfeiler-Lehman (1-WL) color refinement over (components, nets, pin roles)
   prunes non-isomorphic graphs in O((|C| + |N|) log(|C| + |N|)) time and splits almost
   all distinct circuit nodes into singleton classes.
2. Minimum-Remaining-Values (MRV) incremental backtracking with immediate constraint
   propagation verifies exact bijection without ever pre-allocating permutations.

CLI usage (includes independent proof on N05 p3 1.00x vs 2.00x vs manual references):
    . .\\tmp\\env.ps1
    & $py -m tools.vector_equivalence_check
"""

from __future__ import annotations

import json
import os
import time
from collections import Counter, defaultdict
from io import BytesIO
from pathlib import Path

SYMMETRIC_KINDS = frozenset({"R", "C", "L", "J", "S", "P"})
ORDERED_KINDS = frozenset({"D", "V", "I", "Q", "M", "E"})


def _model_family(comp: dict) -> str:
    """Return canonical electrical device family (polarity/channel type)."""
    kind = str(comp.get("kind") or "").upper()
    raw = " ".join(
        str(comp.get(k) or "")
        for k in ("model", "subtype", "value")
    ).upper()
    if kind == "Q":
        if "PNP" in raw:
            return "PNP"
        if "NPN" in raw:
            return "NPN"
        return "Q_UNK"
    if kind == "M":
        if "PMOS" in raw or "MP" in raw.split() or raw.startswith("MP"):
            return "PMOS"
        if "NMOS" in raw or "MN" in raw.split() or raw.startswith("MN"):
            return "NMOS"
        # Check exact model token
        m_tok = str(comp.get("model") or "").upper().strip()
        if m_tok.startswith("MP"):
            return "PMOS"
        if m_tok.startswith("MN"):
            return "NMOS"
        return "M_UNK"
    if kind == "V":
        # Distinguish supply vs signal only via pin connectivity; polarity is enforced
        # strictly by ordered (a, b) pins (VDD: a=vdd, b=0; VEE: a=0, b=vee).
        return "V"
    if kind == "I":
        return "I"
    if kind == "D":
        return "D"
    if kind == "E":
        return "E"
    return kind


def _canonical_pins(comp: dict) -> list[tuple[str, str]]:
    """Return normalized ``(role, net)`` pairs for one component."""
    kind = str(comp.get("kind") or "").upper()
    raw_pins = comp.get("pins") or []
    pins: list[tuple[str, str]] = []
    for idx, p in enumerate(raw_pins):
        role = str(p.get("name") or f"p{idx}").strip().lower()
        net = str(p.get("net") if p.get("net") is not None else f"__open_{comp.get('id')}_{idx}").strip()
        if not net:
            net = f"__open_{comp.get('id')}_{idx}"
        pins.append((role, net))
    if kind in SYMMETRIC_KINDS and len(pins) == 2:
        # Role names for symmetric passives are interchangeable.
        return [("sym", pins[0][1]), ("sym", pins[1][1])]
    # Preserve canonical role order so pin comparison is invariant to pin list order.
    pins.sort(key=lambda item: item[0])
    return pins


def _extract_model(graph: dict) -> dict:
    """Compile a circuit graph into an indexed bipartite structure."""
    comps_raw = [c for c in (graph.get("components") or []) if isinstance(c, dict)]
    comps = []
    nets: set[str] = set()
    net_to_comps: dict[str, list[tuple[int, str]]] = defaultdict(list)

    for idx, c in enumerate(comps_raw):
        kind = str(c.get("kind") or "").upper()
        fam = _model_family(c)
        pins = _canonical_pins(c)
        is_sym = kind in SYMMETRIC_KINDS and len(pins) == 2
        roles = tuple(r for r, _ in pins)
        pin_nets = tuple(n for _, n in pins)
        comps.append(
            {
                "idx": idx,
                "id": str(c.get("id") or f"c{idx}"),
                "kind": kind,
                "family": fam,
                "is_sym": is_sym,
                "roles": roles,
                "nets": pin_nets,
                "sig": (kind, fam, roles),
            }
        )
        for role, net in pins:
            nets.add(net)
            net_to_comps[net].append((idx, role))

    return {
        "comps": comps,
        "nets": sorted(nets),
        "net_to_comps": dict(net_to_comps),
    }


def _wl_refine(model: dict, rounds: int = 8) -> tuple[list[int], dict[str, int]]:
    """Run deterministic bipartite 1-WL color refinement on components and nets.

    Returns integer color IDs that are strictly canonical under any relabeling
    of component IDs, net names (except ground ``"0"``), and component ordering.
    """
    comps = model["comps"]
    nets = model["nets"]
    net_to_comps = model["net_to_comps"]

    # Initial canonical tokens (ground "0" is pinned separately from all other nets).
    comp_tokens: list = [
        (c["sig"], tuple(sorted(n == "0" for n in c["nets"])) if c["is_sym"] else tuple(n == "0" for n in c["nets"]))
        for c in comps
    ]
    net_tokens: dict[str, object] = {
        n: (n == "0", len(net_to_comps.get(n, ())))
        for n in nets
    }

    for _ in range(rounds):
        # Update component tokens from incident net tokens.
        new_comp_tokens = []
        for idx, c in enumerate(comps):
            if c["is_sym"]:
                n0, n1 = c["nets"]
                inc = tuple(sorted((repr(net_tokens[n0]), repr(net_tokens[n1]))))
            else:
                inc = tuple((r, repr(net_tokens[n])) for r, n in zip(c["roles"], c["nets"]))
            new_comp_tokens.append((comp_tokens[idx], inc))

        # Update net tokens from incident component tokens + pin roles.
        new_net_tokens = {}
        for n in nets:
            inc = tuple(
                sorted((role, repr(new_comp_tokens[cidx])) for cidx, role in net_to_comps.get(n, ()))
            )
            new_net_tokens[n] = (n == "0", inc)

        # Compress tokens via hashable canonical ranks? Keep exact structural tuples
        # compressed to sorted-unique strings so colors match across two separate graphs!
        comp_tokens = new_comp_tokens
        net_tokens = new_net_tokens

    return comp_tokens, net_tokens


def _refine_joint(m_ref: dict, m_cand: dict, rounds: int = 8):
    """Run synchronized bipartite 1-WL color refinement across both graphs.

    Using a shared palette guarantees identical integer colors for structurally
    indistinguishable nodes across ``m_ref`` and ``m_cand`` with O(N log N) work.
    """
    def _init_colors(model):
        c_init = [
            (
                c["sig"],
                tuple(sorted(n == "0" for n in c["nets"]))
                if c["is_sym"]
                else tuple(n == "0" for n in c["nets"]),
            )
            for c in model["comps"]
        ]
        n_init = {
            n: (n == "0", len(model["net_to_comps"].get(n, ())))
            for n in model["nets"]
        }
        return c_init, n_init

    rc, rn = _init_colors(m_ref)
    cc, cn = _init_colors(m_cand)

    def _compress(ref_vals, cand_vals):
        palette: dict = {}
        for v in sorted(set(ref_vals) | set(cand_vals), key=repr):
            palette[v] = len(palette)
        return [palette[v] for v in ref_vals], [palette[v] for v in cand_vals]

    rc, cc = _compress(rc, cc)
    rn_keys = m_ref["nets"]
    cn_keys = m_cand["nets"]
    rn_list, cn_list = _compress([rn[k] for k in rn_keys], [cn[k] for k in cn_keys])
    rn = dict(zip(rn_keys, rn_list))
    cn = dict(zip(cn_keys, cn_list))

    for _ in range(rounds):
        def _step_comp(model, comp_col, net_col):
            out = []
            for idx, c in enumerate(model["comps"]):
                if c["is_sym"]:
                    a, b = c["nets"]
                    inc = tuple(sorted((net_col[a], net_col[b])))
                else:
                    inc = tuple((r, net_col[n]) for r, n in zip(c["roles"], c["nets"]))
                out.append((comp_col[idx], inc))
            return out

        rc_raw = _step_comp(m_ref, rc, rn)
        cc_raw = _step_comp(m_cand, cc, cn)
        new_rc, new_cc = _compress(rc_raw, cc_raw)

        def _step_net(model, comp_col, net_col):
            out = []
            for n in model["nets"]:
                inc = tuple(sorted((role, comp_col[cidx]) for cidx, role in model["net_to_comps"].get(n, ())))
                out.append((net_col[n], n == "0", inc))
            return out

        rn_raw = _step_net(m_ref, new_rc, rn)
        cn_raw = _step_net(m_cand, new_cc, cn)
        new_rn_list, new_cn_list = _compress(rn_raw, cn_raw)
        new_rn = dict(zip(rn_keys, new_rn_list))
        new_cn = dict(zip(cn_keys, new_cn_list))

        if new_rc == rc and new_cc == cc and new_rn == rn and new_cn == cn:
            break
        rc, cc, rn, cn = new_rc, new_cc, new_rn, new_cn

    return rc, cc, rn, cn


def verify_exact_equivalence(reference: dict, candidate: dict, *, max_nodes: int = 250000) -> dict:
    """Verify exact pin-level topological equivalence between two circuit graphs.

    Never materializes ``n!`` permutations. Returns a dict with:
    - ``equivalent`` (bool): True iff an exact bijection of components & nets exists.
    - ``reason`` (str): Exact diagnostic reason when ``equivalent`` is False.
    - ``component_map`` (dict[str, str]): Bijection ``ref_comp_id -> cand_comp_id`` if equivalent.
    - ``net_map`` (dict[str, str]): Bijection ``ref_net -> cand_net`` if equivalent.
    - ``stats`` (dict): Component/pin/net counts, WL color classes, search nodes, runtime.
    """
    t0 = time.perf_counter()
    m_ref = _extract_model(reference)
    m_cand = _extract_model(candidate)

    n_rc = len(m_ref["comps"])
    n_cc = len(m_cand["comps"])
    n_rn = len(m_ref["nets"])
    n_cn = len(m_cand["nets"])
    n_rp = sum(len(c["nets"]) for c in m_ref["comps"])
    n_cp = sum(len(c["nets"]) for c in m_cand["comps"])

    base_stats = {
        "ref_components": n_rc,
        "cand_components": n_cc,
        "ref_pins": n_rp,
        "cand_pins": n_cp,
        "ref_nets": n_rn,
        "cand_nets": n_cn,
        "search_nodes": 0,
        "wl_comp_classes": 0,
        "wl_net_classes": 0,
    }

    if n_rc != n_cc:
        base_stats["runtime_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "equivalent": False,
            "reason": f"component_count_mismatch ({n_rc} vs {n_cc})",
            "component_map": {},
            "net_map": {},
            "stats": base_stats,
        }
    if n_rp != n_cp:
        base_stats["runtime_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "equivalent": False,
            "reason": f"pin_count_mismatch ({n_rp} vs {n_cp})",
            "component_map": {},
            "net_map": {},
            "stats": base_stats,
        }
    if n_rn != n_cn:
        base_stats["runtime_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "equivalent": False,
            "reason": f"net_count_mismatch ({n_rn} vs {n_cn})",
            "component_map": {},
            "net_map": {},
            "stats": base_stats,
        }
    if ("0" in m_ref["nets"]) != ("0" in m_cand["nets"]):
        base_stats["runtime_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "equivalent": False,
            "reason": "ground_presence_mismatch",
            "component_map": {},
            "net_map": {},
            "stats": base_stats,
        }
    if Counter(c["sig"] for c in m_ref["comps"]) != Counter(c["sig"] for c in m_cand["comps"]):
        base_stats["runtime_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "equivalent": False,
            "reason": "component_signature_or_polarity_mismatch",
            "component_map": {},
            "net_map": {},
            "stats": base_stats,
        }
    if n_rc == 0:
        base_stats["runtime_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "equivalent": True,
            "reason": "empty_graphs",
            "component_map": {},
            "net_map": {},
            "stats": base_stats,
        }

    # Joint 1-WL color refinement (fast canonical partition).
    rc_col, cc_col, rn_col, cn_col = _refine_joint(m_ref, m_cand)
    base_stats["wl_comp_classes"] = len(set(rc_col))
    base_stats["wl_net_classes"] = len(set(rn_col.values()))

    if Counter(rc_col) != Counter(cc_col):
        base_stats["runtime_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "equivalent": False,
            "reason": "wl_component_color_mismatch",
            "component_map": {},
            "net_map": {},
            "stats": base_stats,
        }
    if Counter(rn_col.values()) != Counter(cn_col.values()):
        base_stats["runtime_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "equivalent": False,
            "reason": "wl_net_color_mismatch",
            "component_map": {},
            "net_map": {},
            "stats": base_stats,
        }

    # Group candidate components and nets by their WL color.
    cand_by_col: dict[int, list[int]] = defaultdict(list)
    for cidx, col in enumerate(cc_col):
        cand_by_col[col].append(cidx)

    # Incremental MRV backtracking over components + nets.
    comp_map: dict[int, int] = {}
    used_cand_comps: set[int] = set()
    net_map: dict[str, str] = {}
    inv_net_map: dict[str, str] = {}
    if "0" in m_ref["nets"]:
        net_map["0"] = "0"
        inv_net_map["0"] = "0"

    search_nodes = 0
    aborted = False

    def _bind_net(rnet: str, cnet: str, trail: list[tuple[str, str]]) -> bool:
        if rn_col[rnet] != cn_col[cnet]:
            return False
        if rnet in net_map:
            return net_map[rnet] == cnet
        if cnet in inv_net_map:
            return False
        net_map[rnet] = cnet
        inv_net_map[cnet] = rnet
        trail.append((rnet, cnet))
        return True

    def _unbind_nets(trail: list[tuple[str, str]]) -> None:
        for rnet, cnet in trail:
            del net_map[rnet]
            del inv_net_map[cnet]

    def _compatible_orientations(r_idx: int, c_idx: int) -> list[list[tuple[str, str]]]:
        """Return valid pin-to-pin net bindings for pairing component r_idx -> c_idx."""
        rc = m_ref["comps"][r_idx]
        cc = m_cand["comps"][c_idx]
        if rc["sig"] != cc["sig"]:
            return []
        if not rc["is_sym"]:
            pairs = list(zip(rc["nets"], cc["nets"]))
            for rnet, cnet in pairs:
                if rn_col[rnet] != cn_col[cnet]:
                    return []
                if rnet in net_map and net_map[rnet] != cnet:
                    return []
                if cnet in inv_net_map and inv_net_map[cnet] != rnet:
                    return []
            return [pairs]
        # Symmetric 2-pin passive component: try normal and flipped orientations.
        r0, r1 = rc["nets"]
        c0, c1 = cc["nets"]
        options = []
        seen_opts = set()
        for pair in (((r0, c0), (r1, c1)), ((r0, c1), (r1, c0))):
            if pair in seen_opts:
                continue
            seen_opts.add(pair)
            ok = True
            for rnet, cnet in pair:
                if rn_col[rnet] != cn_col[cnet]:
                    ok = False
                    break
                if rnet in net_map and net_map[rnet] != cnet:
                    ok = False
                    break
                if cnet in inv_net_map and inv_net_map[cnet] != rnet:
                    ok = False
                    break
            # Check internal self-consistency when r0 == r1 or c0 == c1.
            if ok and (r0 == r1) != (c0 == c1):
                ok = False
            if ok:
                options.append(list(pair))
        return options

    def _choose_next_component() -> tuple[int, list[tuple[int, list[list[tuple[str, str]]]]]] | None:
        """Pick unmapped reference component with Minimum Remaining Values (MRV)."""
        best_r = None
        best_cands = None
        best_key = None
        for r_idx in range(n_rc):
            if r_idx in comp_map:
                continue
            col = rc_col[r_idx]
            rc = m_ref["comps"][r_idx]
            bound_pins = sum(1 for n in rc["nets"] if n in net_map)
            feasible = []
            for c_idx in cand_by_col[col]:
                if c_idx in used_cand_comps:
                    continue
                orients = _compatible_orientations(r_idx, c_idx)
                if orients:
                    feasible.append((c_idx, orients))
            if not feasible:
                return (r_idx, [])
            # Prefer fewest feasible candidates, then most already-bound pins,
            # then ordered active components before symmetric passives.
            key = (len(feasible), -bound_pins, 1 if rc["is_sym"] else 0, r_idx)
            if best_key is None or key < best_key:
                best_key = key
                best_r = r_idx
                best_cands = feasible
                if len(feasible) == 1 and len(feasible[0][1]) == 1:
                    break
        if best_r is None:
            return None
        return (best_r, best_cands)

    def _backtrack() -> bool:
        nonlocal search_nodes, aborted
        if len(comp_map) == n_rc:
            return len(net_map) == n_rn
        search_nodes += 1
        if search_nodes > max_nodes:
            aborted = True
            return False
        choice = _choose_next_component()
        if choice is None:
            return len(net_map) == n_rn
        r_idx, feasible = choice
        if not feasible:
            return False
        for c_idx, orients in feasible:
            comp_map[r_idx] = c_idx
            used_cand_comps.add(c_idx)
            for pairs in orients:
                trail: list[tuple[str, str]] = []
                ok = True
                for rnet, cnet in pairs:
                    if not _bind_net(rnet, cnet, trail):
                        ok = False
                        break
                if ok and _backtrack():
                    return True
                _unbind_nets(trail)
                if aborted:
                    break
            del comp_map[r_idx]
            used_cand_comps.remove(c_idx)
            if aborted:
                break
        return False

    ok = _backtrack()
    base_stats["search_nodes"] = search_nodes
    base_stats["runtime_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)

    if ok:
        return {
            "equivalent": True,
            "reason": "exact_isomorphism",
            "component_map": {
                m_ref["comps"][ri]["id"]: m_cand["comps"][ci]["id"]
                for ri, ci in sorted(comp_map.items())
            },
            "net_map": dict(sorted(net_map.items())),
            "stats": base_stats,
        }
    return {
        "equivalent": False,
        "reason": "search_limit_exceeded" if aborted else "no_valid_isomorphism",
        "component_map": {},
        "net_map": {},
        "stats": base_stats,
    }


def diagnose_n05_double_scale() -> dict:
    """Independently prove whether 2.00x N05 failure is extractor or graph_diff."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
    import django

    django.setup()
    from pypdf import PdfReader, PdfWriter

    from lab import graph_diff, vector_engine
    from tools import vector_complex_bench as vcb

    pdf_path = Path("tmp/input/extra/N05.pdf")
    raw = pdf_path.read_bytes()
    case = [c for c in vcb.manual_extra_cases() if c["pdf"] == "N05.pdf"][0]
    refs = case["reference_graphs"]

    def _trace_at(scale: float):
        w = PdfWriter()
        p = w.add_page(PdfReader(BytesIO(raw)).pages[2])
        if scale != 1.0:
            p.scale_by(scale)
        buf = BytesIO()
        w.write(buf)
        traced, _ = vector_engine.trace_page(buf.getvalue(), 1)
        return traced

    t1 = _trace_at(1.0)
    t2 = _trace_at(2.0)
    report = {"figures": []}
    for fi in range(len(refs)):
        ref_g = refs[fi]
        g1 = t1[fi]["graph"]
        g2 = t2[fi]["graph"]
        eq_1x_ref = verify_exact_equivalence(ref_g, g1)
        eq_2x_ref = verify_exact_equivalence(ref_g, g2)
        eq_1x_2x = verify_exact_equivalence(g1, g2)
        gd_1x = graph_diff.compare_graphs(ref_g, g1, ignore_values=True)
        gd_2x = graph_diff.compare_graphs(ref_g, g2, ignore_values=True)
        report["figures"].append(
            {
                "figure": fi,
                "netlist_identical_1x_vs_2x": t1[fi]["netlist"] == t2[fi]["netlist"],
                "exact_equiv_1x_vs_ref": eq_1x_ref["equivalent"],
                "exact_equiv_2x_vs_ref": eq_2x_ref["equivalent"],
                "exact_equiv_1x_vs_2x": eq_1x_2x["equivalent"],
                "exact_2x_stats": eq_2x_ref["stats"],
                "graph_diff_1x_pin_acc": round(gd_1x["pin_accuracy"], 6),
                "graph_diff_1x_net_acc": round(gd_1x["net_accuracy"], 6),
                "graph_diff_2x_pin_acc": round(gd_2x["pin_accuracy"], 6),
                "graph_diff_2x_net_acc": round(gd_2x["net_accuracy"], 6),
                "comp_order_1x": [c["id"] for c in g1["components"]],
                "comp_order_2x": [c["id"] for c in g2["components"]],
            }
        )
    return report


if __name__ == "__main__":
    rep = diagnose_n05_double_scale()
    print(json.dumps(rep, indent=2))

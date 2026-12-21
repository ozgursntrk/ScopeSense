"""Independent linear DC Modified Nodal Analysis (MNA) verifier.

This is a cross-check / diagnostic solver, not the main ScopeSense simulator
(ngspice remains authoritative).  It supports linear DC elements:

* resistors R (including zero-ohm links treated as 0 V constraints);
* independent voltage sources V;
* independent current sources I;
* ideal inductors L treated as 0 V DC shorts (transient behavior differs);
* capacitors C treated as DC-open;
* ideal linear voltage-controlled voltage sources E.

Nonlinear semiconductors (D/Q/M) are explicitly reported as unsupported and
are never silently linearized.  The solver reports conductance/constraint
matrices, rank, consistency/underdetermination, node voltages, branch
currents, KCL residuals and power balance.
"""

from __future__ import annotations

import math

import numpy as np

from .spice import parse, scalar

GROUND = "0"
SUPPORTED_KINDS = {"R", "V", "I", "L", "C", "E"}
NONLINEAR_KINDS = {"D", "Q", "M"}


def _numeric(value):
    if value is None or str(value).strip() in ("", "?"):
        return None
    try:
        number = scalar(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _kind(name):
    return name[0].upper()


def _pin_nodes(name, nodes):
    kind = _kind(name)
    if kind in ("R", "C", "L", "V", "I"):
        return list(nodes[:2])
    if kind == "E":
        return list(nodes[:4])
    return list(nodes)


def _parse_rows(net, rows):
    if rows is not None:
        parsed = []
        for row in rows:
            if isinstance(row, (list, tuple)) and len(row) == 3:
                name, nodes, value = row
                parsed.append(
                    (
                        str(name).upper(),
                        [str(n).lower() for n in nodes],
                        str(value),
                    )
                )
        return parsed
    if isinstance(net, (list, tuple)):
        text = "\n".join(str(line) for line in net)
    else:
        text = "" if net is None else str(net)
    if not text.strip():
        return []
    return parse(text, allow_missing=True)


def _issue(code, message, severity="error", category="voltage_constraint", **extra):
    item = {
        "code": code,
        "message": str(message),
        "severity": severity,
        "category": category,
    }
    for key, value in extra.items():
        if value is not None:
            item[key] = value
    return item


def _base_result(**updates):
    result = {
        "analysis": "linear_dc_mna",
        "status": "invalid",
        "supported": False,
        "consistent": False,
        "inconsistent": False,
        "unique": False,
        "underdetermined": False,
        "singular": False,
        "matrix_rank": None,
        "augmented_rank": None,
        "rank": None,
        "rank_augmented": None,
        "unknown_count": 0,
        "equation_count": 0,
        "node_count": 0,
        "branch_count": 0,
        "unknowns": [],
        "G": [],
        "B": [],
        "C": [],
        "A": [],
        "z": [],
        "node_voltages": {},
        "branch_currents": {},
        "unconstrained_unknowns": [],
        "kcl_residuals": {},
        "kcl_max_residual": None,
        "element_powers": {},
        "power_supplied": None,
        "power_absorbed": None,
        "power_balance": None,
        "power_balance_error": None,
        "power_residual": None,
        "residual_norm": None,
        "unsupported_components": [],
        "ignored_dc_components": [],
        "dc_inductor_shorts": [],
        "zero_ohm_resistors": [],
        "reasons": [],
        "notes": [],
        "issues": [],
        "warnings": [],
    }
    result.update(updates)
    return result


def _matrix_rank(matrix):
    array = np.asarray(matrix, dtype=float)
    if array.size == 0 or array.shape[0] == 0 or array.shape[1] == 0:
        return 0
    singular_values = np.linalg.svd(array, compute_uv=False)
    largest = float(singular_values[0]) if len(singular_values) else 0.0
    if largest <= 0.0:
        return 0
    tol = max(array.shape) * np.finfo(float).eps * largest
    return int(np.sum(singular_values > tol))


def solve_linear_dc(net="", *, rows=None, rank_tolerance=1e-8):
    """Solve/verify the DC operating point of a supported linear circuit.

    The returned dictionary is JSON-serialisable (matrices are nested lists).
    Branch currents use the sign convention "current leaving the first node of
    the element into that element"; for a resistor that is ``(Vp - Vn) / R``.
    """
    try:
        parsed_rows = _parse_rows(net, rows)
    except (TypeError, ValueError) as ex:
        issue = _issue(
            "parse_error",
            f"Netlist could not be parsed for linear MNA: {ex}",
            "error",
            "parse",
        )
        return _base_result(status="invalid", issues=[issue], warnings=[issue["message"]], reasons=[str(ex)])
    if not parsed_rows:
        issue = _issue(
            "empty_circuit",
            "Netlist has no components for linear MNA.",
            "error",
            "parse",
        )
        return _base_result(status="invalid", issues=[issue], warnings=[issue["message"]], reasons=["empty netlist"])

    unsupported = []
    reasons = []
    rows_by_name = {}
    for name, nodes, value in parsed_rows:
        name = name.upper()
        kind = _kind(name)
        rows_by_name[name] = (name, nodes, value)
        if kind in NONLINEAR_KINDS:
            unsupported.append(name)
            reasons.append(
                f"Nonlinear component {name} ({kind}) is not supported by linear DC MNA."
            )
            continue
        if kind not in SUPPORTED_KINDS:
            unsupported.append(name)
            reasons.append(f"Unsupported component {name} ({kind}) for linear DC MNA.")
            continue
        number = _numeric(value)
        if number is None:
            unsupported.append(name)
            reasons.append(
                f"Component {name} has a missing or invalid value {value!r}; "
                "linear DC MNA requires numeric values."
            )
            continue
        if kind == "R" and number < 0:
            unsupported.append(name)
            reasons.append(f"Resistor {name} has negative resistance {number:g} ohm.")
        if kind in ("C", "L") and number <= 0:
            unsupported.append(name)
            reasons.append(
                f"Component {name} requires a positive value for linear MNA (got {value!r})."
            )
    if unsupported:
        return _base_result(
            status="unsupported",
            supported=False,
            unsupported_components=sorted(set(unsupported)),
            reasons=reasons,
            notes=[
                "Nonlinear devices are never treated as linear elements; "
                "unsupported circuits are left to ngspice and the heuristic audit."
            ],
        )

    all_nodes = set()
    for name, nodes, _value in parsed_rows:
        all_nodes.update(_pin_nodes(name.upper(), nodes))
    all_nodes.add(GROUND)
    non_ground = sorted(node for node in all_nodes if node != GROUND)
    node_index = {node: i for i, node in enumerate(non_ground)}
    node_count = len(non_ground)

    branch_names = []
    branch_meta = {}
    for name, nodes, value in parsed_rows:
        name = name.upper()
        kind = _kind(name)
        if kind == "V":
            branch_meta[name] = {
                "kind": "V",
                "p": nodes[0],
                "n": nodes[1],
                "value": _numeric(value),
            }
            branch_names.append(name)
        elif kind == "L":
            branch_meta[name] = {
                "kind": "L",
                "p": nodes[0],
                "n": nodes[1],
                "value": 0.0,
                "original_value": _numeric(value),
            }
            branch_names.append(name)
        elif kind == "R" and _numeric(value) == 0.0:
            branch_meta[name] = {
                "kind": "R0",
                "p": nodes[0],
                "n": nodes[1],
                "value": 0.0,
            }
            branch_names.append(name)
        elif kind == "E":
            branch_meta[name] = {
                "kind": "E",
                "out": nodes[0],
                "ref": nodes[1],
                "plus": nodes[2],
                "minus": nodes[3],
                "gain": _numeric(value),
            }
            branch_names.append(name)
    branch_count = len(branch_names)
    unknown_count = node_count + branch_count

    G = np.zeros((node_count, node_count), dtype=float)
    B = np.zeros((node_count, branch_count), dtype=float)
    C = np.zeros((branch_count, node_count), dtype=float)
    D = np.zeros((branch_count, branch_count), dtype=float)
    J = np.zeros(node_count, dtype=float)
    e_rhs = np.zeros(branch_count, dtype=float)

    def idx(node):
        return node_index.get(node)

    def stamp_g(a, b, conductance):
        ia, ib = idx(a), idx(b)
        if ia is not None:
            G[ia, ia] += conductance
        if ib is not None:
            G[ib, ib] += conductance
        if ia is not None and ib is not None:
            G[ia, ib] -= conductance
            G[ib, ia] -= conductance

    branch_pos = {name: i for i, name in enumerate(branch_names)}
    ignored_dc = []
    inductors = []
    zero_resistors = []
    for name, nodes, value in parsed_rows:
        name = name.upper()
        kind = _kind(name)
        number = _numeric(value)
        if kind == "R" and number != 0.0:
            stamp_g(nodes[0], nodes[1], 1.0 / number)
        elif kind == "C":
            ignored_dc.append(name)
        elif kind == "I":
            p, n = nodes[0], nodes[1]
            ip, inode = idx(p), idx(n)
            if ip is not None:
                J[ip] -= number
            if inode is not None:
                J[inode] += number
        elif kind in ("V", "L") or (kind == "R" and number == 0.0):
            if kind == "R":
                zero_resistors.append(name)
            k = branch_pos[name]
            p, n = nodes[0], nodes[1]
            ip, inode = idx(p), idx(n)
            if ip is not None:
                B[ip, k] += 1.0
                C[k, ip] += 1.0
            if inode is not None:
                B[inode, k] -= 1.0
                C[k, inode] -= 1.0
            if kind == "V":
                e_rhs[k] = number
            else:
                e_rhs[k] = 0.0
                if kind == "L":
                    inductors.append(name)
        elif kind == "E":
            meta = branch_meta[name]
            k = branch_pos[name]
            out, ref = meta["out"], meta["ref"]
            plus, minus = meta["plus"], meta["minus"]
            gain = meta["gain"]
            io, ir = idx(out), idx(ref)
            if io is not None:
                B[io, k] += 1.0
                C[k, io] += 1.0
            if ir is not None:
                B[ir, k] -= 1.0
                C[k, ir] -= 1.0
            for node, coefficient in (
                (plus, -gain),
                (minus, gain),
            ):
                node_i = idx(node)
                if node_i is not None:
                    C[k, node_i] += coefficient
            e_rhs[k] = 0.0

    A = np.zeros((unknown_count, unknown_count), dtype=float)
    if node_count:
        A[:node_count, :node_count] = G
        A[:node_count, node_count:] = B
    if branch_count:
        A[node_count:, :node_count] = C
        A[node_count:, node_count:] = D
    z = np.concatenate([J, e_rhs]) if unknown_count else np.zeros(0, dtype=float)
    unknown_labels = [f"v({node})" for node in non_ground] + [
        f"i({name})" for name in branch_names
    ]
    notes = []
    if ignored_dc:
        notes.append(
            "Capacitors ("
            + ", ".join(sorted(ignored_dc))
            + ") are open circuits at DC."
        )
    if inductors:
        notes.append(
            "Ideal inductors ("
            + ", ".join(sorted(inductors))
            + ") are treated as 0 V shorts at DC; transient/AC behavior is different."
        )
    if zero_resistors:
        notes.append(
            "Zero-ohm resistors ("
            + ", ".join(sorted(zero_resistors))
            + ") are treated as exact 0 V constraints at DC."
        )

    if unknown_count == 0:
        return _base_result(
            status="solved",
            supported=True,
            consistent=True,
            unique=True,
            matrix_rank=0,
            augmented_rank=0,
            rank=0,
            rank_augmented=0,
            node_voltages={GROUND: 0.0},
            branch_currents={},
            kcl_residuals={GROUND: 0.0},
            kcl_max_residual=0.0,
            element_powers={},
            power_supplied=0.0,
            power_absorbed=0.0,
            power_balance=0.0,
            power_balance_error=0.0,
            power_residual=0.0,
            residual_norm=0.0,
            ignored_dc_components=sorted(ignored_dc),
            dc_inductor_shorts=sorted(inductors),
            zero_ohm_resistors=sorted(zero_resistors),
            notes=notes,
        )

    rank_a = _matrix_rank(A)
    augmented = np.hstack([A, z.reshape(-1, 1)]) if A.shape[0] else z.reshape(1, -1)
    rank_aug = _matrix_rank(augmented)
    try:
        lstsq_solution, _residuals, _lstsq_rank, _svals = np.linalg.lstsq(A, z, rcond=None)
    except np.linalg.LinAlgError:
        lstsq_solution = np.zeros(unknown_count, dtype=float)
    residual_vector = A @ lstsq_solution - z
    residual_norm = float(np.linalg.norm(residual_vector))
    scale = max(
        float(np.linalg.norm(z)),
        float(np.linalg.norm(A, 2)) * max(1.0, float(np.linalg.norm(lstsq_solution))),
        1e-12,
    )
    consistent = (
        rank_aug == rank_a
        and residual_norm <= rank_tolerance * scale
        and (rank_aug <= rank_a)
    )
    # A nonzero residual on a rank-deficient system is decisive even if SVD
    # rank thresholds are borderline.
    if residual_norm > max(rank_tolerance * scale, 1e-12):
        consistent = False
    singular = rank_a < unknown_count
    unique = consistent and rank_a == unknown_count
    underdetermined = consistent and singular

    issues = []
    warnings = []
    node_voltages = {GROUND: 0.0}
    branch_currents = {}
    kcl_residuals = {}
    kcl_max = None
    element_powers = {}
    power_supplied = None
    power_absorbed = None
    power_balance = None
    power_balance_error = None
    power_residual = None
    unconstrained = []
    solution_estimates_only = False
    if consistent:
        if unique:
            try:
                x = np.linalg.solve(A, z)
            except np.linalg.LinAlgError:
                x = lstsq_solution
                solution_estimates_only = True
        else:
            x = lstsq_solution
            solution_estimates_only = True
            try:
                _u, _s, vh = np.linalg.svd(A, full_matrices=True)
            except np.linalg.LinAlgError:
                vh = np.zeros((0, unknown_count))
            if vh.shape[0] > rank_a:
                null_basis = vh[rank_a:]
                tolerance = 1e-8 * max(1.0, float(np.max(np.abs(null_basis))) if null_basis.size else 1.0)
                for column, label in enumerate(unknown_labels):
                    if np.max(np.abs(null_basis[:, column])) > tolerance:
                        unconstrained.append(label)
        for node in non_ground:
            node_voltages[node] = float(x[node_index[node]])
        for name in branch_names:
            branch_currents[name] = float(x[node_count + branch_pos[name]])

        # Compute all branch currents in node-p -> node-n sign convention.
        element_currents = {}
        for name, nodes, value in parsed_rows:
            name = name.upper()
            kind = _kind(name)
            number = _numeric(value)
            if kind == "R":
                if number == 0.0:
                    current = branch_currents[name]
                else:
                    current = (node_voltages[nodes[0]] - node_voltages[nodes[1]]) / number
                element_currents[name] = current
                branch_currents[name] = current
            elif kind in ("V", "L", "E"):
                element_currents[name] = branch_currents[name]
            elif kind == "I":
                element_currents[name] = number
                branch_currents[name] = number
            elif kind == "C":
                element_currents[name] = 0.0
                branch_currents[name] = 0.0

        # KCL residual per node: sum of currents leaving that node.
        residual = {node: 0.0 for node in sorted(all_nodes)}
        for name, nodes, value in parsed_rows:
            name = name.upper()
            kind = _kind(name)
            current = element_currents[name]
            if kind == "E":
                p, n = nodes[0], nodes[1]
            else:
                p, n = nodes[0], nodes[1]
            residual[p] += current
            residual[n] -= current
        kcl_residuals = {node: float(value) for node, value in sorted(residual.items())}
        kcl_max = max((abs(value) for value in kcl_residuals.values()), default=0.0)

        # Element powers and network power balance.
        total_absorbed_signed = 0.0
        supplied = 0.0
        absorbed = 0.0
        for name, nodes, value in parsed_rows:
            name = name.upper()
            kind = _kind(name)
            if kind == "E":
                p, n = nodes[0], nodes[1]
            else:
                p, n = nodes[0], nodes[1]
            voltage_drop = node_voltages[p] - node_voltages[n]
            power = voltage_drop * element_currents[name]
            element_powers[name] = float(power)
            total_absorbed_signed += power
            if power < 0:
                supplied += -power
            else:
                absorbed += power
        power_supplied = float(supplied)
        power_absorbed = float(absorbed)
        power_balance = float(supplied - absorbed)
        power_balance_error = float(abs(power_balance))
        power_residual = float(total_absorbed_signed)
    else:
        issue = _issue(
            "inconsistent_linear_system",
            "Linear DC MNA system is inconsistent: the element constraints "
            f"cannot be satisfied simultaneously (matrix rank {rank_a}, "
            f"augmented rank {rank_aug}, residual {residual_norm:.3g}).",
            "error",
            "voltage_constraint",
            matrix_rank=rank_a,
            augmented_rank=rank_aug,
            residual_norm=residual_norm,
        )
        issues.append(issue)
        warnings.append(issue["message"])

    if unique:
        status = "solved"
    elif underdetermined:
        status = "underdetermined"
    else:
        status = "inconsistent"

    return _base_result(
        status=status,
        supported=True,
        consistent=consistent,
        inconsistent=not consistent,
        unique=unique,
        underdetermined=underdetermined,
        singular=singular,
        matrix_rank=rank_a,
        augmented_rank=rank_aug,
        rank=rank_a,
        rank_augmented=rank_aug,
        unknown_count=unknown_count,
        equation_count=unknown_count,
        node_count=node_count,
        branch_count=branch_count,
        unknowns=unknown_labels,
        G=G.tolist(),
        B=B.tolist(),
        C=C.tolist(),
        A=A.tolist(),
        z=z.tolist(),
        node_voltages=node_voltages,
        branch_currents=branch_currents,
        unconstrained_unknowns=unconstrained,
        solution_estimates_only=solution_estimates_only,
        kcl_residuals=kcl_residuals,
        kcl_max_residual=kcl_max,
        element_powers=element_powers,
        power_supplied=power_supplied,
        power_absorbed=power_absorbed,
        power_balance=power_balance,
        power_balance_error=power_balance_error,
        power_residual=power_residual,
        residual_norm=residual_norm,
        ignored_dc_components=sorted(ignored_dc),
        dc_inductor_shorts=sorted(inductors),
        zero_ohm_resistors=sorted(zero_resistors),
        reasons=[],
        notes=notes,
        issues=issues,
        warnings=warnings,
    )


# Public aliases.
solve_mna = solve_linear_dc
solve_linear_mna = solve_linear_dc
analyze_mna = solve_linear_dc
analyze_linear_dc = solve_linear_dc
solve = solve_linear_dc
mna = solve_linear_dc
analyze = solve_linear_dc

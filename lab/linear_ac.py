"""Independent complex AC MNA solver for supported linear circuits.

This is a frequency-domain cross-check engine; ngspice remains the primary
simulator.  Supported elements are R, C, L, independent V/I sources and linear
VCVS E.  Nonlinear devices (D/Q/M) are explicitly unsupported and never
linearized.  Output is JSON-serialisable (phasors are
``{"real","imag","magnitude","phase_deg"}`` dictionaries).

Sign convention matches ``lab.linear_mna``: branch current leaves the first
node of an element into that element; resistor current is (Vp - Vn) / R.
Complex power uses peak phasors: S = 0.5 * V * conj(I).
"""

from __future__ import annotations

import cmath
import math

import numpy as np

from .linear_mna import GROUND, _validate_value, validate_linear_input

SCHEMA = "scopesense.ac_mna/1"
DEFAULT_PHASE_FLOOR = 1e-12
DEFAULT_CONDITION_THRESHOLD = 1e12
DEFAULT_SWEEP_POINTS_PER_DECADE = 20


def _safe_float(value):
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _phasor(value, *, phase_floor=0.0):
    """Return a JSON-safe phasor dictionary."""
    try:
        z = complex(value)
    except (TypeError, ValueError, OverflowError):
        return {"real": None, "imag": None, "magnitude": None, "phase_deg": None}
    real = _safe_float(z.real)
    imag = _safe_float(z.imag)
    if real is None or imag is None:
        return {"real": None, "imag": None, "magnitude": None, "phase_deg": None}
    magnitude = math.hypot(real, imag)
    if not math.isfinite(magnitude):
        return {"real": None, "imag": None, "magnitude": None, "phase_deg": None}
    phase = None
    if magnitude > 0.0 and magnitude > phase_floor:
        phase = _safe_float(math.degrees(math.atan2(imag, real)))
    return {
        "real": real,
        "imag": imag,
        "magnitude": _safe_float(magnitude),
        "phase_deg": phase,
    }


def phasor_to_complex(value):
    """Convert a JSON-safe phasor dictionary (or tuple/number) to complex."""
    if isinstance(value, dict):
        if value.get("real") is None or value.get("imag") is None:
            return None
        return complex(float(value["real"]), float(value["imag"]))
    if isinstance(value, complex):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return complex(float(value), 0.0)
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return complex(float(value[0]), float(value[1]))
    return None


def _db(magnitude):
    if magnitude is None or not math.isfinite(magnitude) or magnitude <= 0.0:
        return None
    db = 20.0 * math.log10(magnitude)
    return _safe_float(db)


def _issue(code, message, severity="error", category="ac_analysis", **extra):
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
        "schema": SCHEMA,
        "analysis": "ac_phasor_mna",
        "status": "invalid",
        "supported": False,
        "consistent": False,
        "frequency_hz": None,
        "frequency_valid": False,
        "dc_fallback_used": False,
        "power_convention": "peak_phasor_0.5",
        "conditions": {
            "matrix_rank": None,
            "augmented_rank": None,
            "unknown_count": 0,
            "singular": False,
            "condition_number": None,
            "scaled_condition_number": None,
            "ill_conditioned": False,
            "numerical_status": "invalid",
            "singular_values": [],
            "scaled_singular_values": [],
        },
        "node_voltages": {},
        "branch_currents": {},
        "transfer_function": None,
        "output_voltage": None,
        "magnitude": None,
        "gain_db": None,
        "phase_deg": None,
        "input_impedance": None,
        "complex_powers": {},
        "total_complex_power": _phasor(0j),
        "power_balance_residual": _phasor(0j),
        "power_balance_error": None,
        "kcl_residuals": {},
        "kcl_max_residual": None,
        "residual_norm": None,
        "relative_residual": None,
        "source_phasors": {},
        "source_names": [],
        "output_specification": None,
        "input_source": None,
        "unsupported_components": [],
        "reasons": [],
        "notes": [],
        "warnings": [],
        "errors": [],
        "issues": [],
    }
    result.update(updates)
    return result


def _parse_phasor_spec(spec):
    if isinstance(spec, complex):
        z = complex(spec)
    elif isinstance(spec, bool):
        raise ValueError("boolean is not a valid phasor")
    elif isinstance(spec, (int, float)):
        z = complex(float(spec), 0.0)
    elif isinstance(spec, str):
        text = spec.strip()
        if not text:
            raise ValueError("empty phasor string")
        if "<" in text:
            mag_text, phase_text = text.split("<", 1)
            magnitude = float(mag_text)
            phase = math.radians(float(phase_text))
            z = cmath.rect(magnitude, phase)
        else:
            z = complex(text)
    elif isinstance(spec, dict):
        if "real" in spec or "imag" in spec:
            z = complex(float(spec.get("real", 0.0)), float(spec.get("imag", 0.0)))
        elif "magnitude" in spec or "mag" in spec:
            magnitude = float(spec.get("magnitude", spec.get("mag", 0.0)))
            phase = math.radians(
                float(spec.get("phase_deg", spec.get("phase", 0.0)))
            )
            z = cmath.rect(magnitude, phase)
        else:
            raise ValueError("phasor dict needs real/imag or magnitude/phase_deg")
    elif isinstance(spec, (list, tuple)) and len(spec) == 2:
        z = complex(float(spec[0]), float(spec[1]))
    else:
        raise ValueError(f"unsupported phasor specification {spec!r}")
    if not (math.isfinite(z.real) and math.isfinite(z.imag)):
        raise ValueError("phasor has a non-finite real or imaginary part")
    return z


def _parse_node_spec(spec, all_nodes, *, default_minus=GROUND):
    error = None
    if isinstance(spec, str):
        plus, minus = spec.strip().lower(), default_minus
    elif isinstance(spec, dict):
        plus = str(spec.get("plus", spec.get("node", ""))).strip().lower()
        minus = str(
            spec.get("minus", spec.get("reference", default_minus))
        ).strip().lower()
    elif isinstance(spec, (list, tuple)) and len(spec) == 2:
        plus = str(spec[0]).strip().lower()
        minus = str(spec[1]).strip().lower()
    else:
        return None, f"invalid node specification {spec!r}"
    if not plus:
        error = "empty positive node in specification"
    elif plus not in all_nodes:
        error = f"node '{plus}' is not present in the netlist"
    if minus not in all_nodes:
        error = error or f"node '{minus}' is not present in the netlist"
    if error:
        return None, error
    return (plus, minus), None


def _validate_frequency(value):
    if isinstance(value, bool) or value is None:
        return None, "Frequency is required and must be a finite positive number."
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None, f"Frequency {value!r} is not numeric."
    if not math.isfinite(number) or number <= 0.0:
        return (
            None,
            "AC frequency must be finite and strictly positive; the DC operating "
            "point is never substituted for an AC result.",
        )
    return number, None


class _Context:
    def __init__(self, parsed_rows):
        self.parsed_rows = parsed_rows
        self.rows_by_name = {name.upper(): (name.upper(), nodes, value) for name, nodes, value in parsed_rows}
        self.all_nodes = {GROUND}
        for name, nodes, _value in parsed_rows:
            self.all_nodes.update(nodes)
        self.independent_sources = {
            name.upper(): (name.upper(), nodes, value)
            for name, nodes, value in parsed_rows
            if name.upper()[0] in ("V", "I")
        }
        self.nodes = sorted(node for node in self.all_nodes if node != GROUND)


def _build_context(net, rows, config, source, output, source_phasors):
    parsed_rows, classification, input_issues, unsupported, reasons = validate_linear_input(
        net, rows=rows, allow_complex_sources=True
    )
    if classification == "invalid":
        return None, _base_result(
            status="invalid",
            supported=False,
            issues=input_issues,
            errors=[issue for issue in input_issues if issue.get("severity") == "error"],
            warnings=[issue["message"] for issue in input_issues],
            reasons=list(reasons),
        )
    if classification == "unsupported":
        return None, _base_result(
            status="unsupported",
            supported=False,
            unsupported_components=unsupported,
            reasons=reasons,
            notes=[
                "Nonlinear or unsupported elements are never treated as linear AC components; "
                "ngspice remains the reference simulator."
            ],
        )
    ctx = _Context(parsed_rows)
    cfg = config if isinstance(config, dict) else {}
    drive_name = source
    if not drive_name and isinstance(cfg.get("source"), str):
        drive_name = cfg.get("source")
    if isinstance(drive_name, str) and drive_name.strip():
        drive_name = drive_name.strip().upper()
    else:
        drive_name = None
    issues = []
    if drive_name and drive_name not in ctx.independent_sources:
        issues.append(
            _issue(
                "invalid_source",
                f"Selected input source {drive_name!r} is not an independent V or I source in the netlist.",
                "error",
                "ac_analysis",
                component=drive_name,
            )
        )
    phasors = {name: 0j for name in ctx.independent_sources}
    notes = []
    if source_phasors is not None:
        if not isinstance(source_phasors, dict):
            issues.append(
                _issue(
                    "invalid_source_phasors",
                    "source_phasors must be a mapping of source name to phasor.",
                    "error",
                    "ac_analysis",
                )
            )
        else:
            explicit_keys = set()
            for raw_name, spec in source_phasors.items():
                name = str(raw_name).strip().upper()
                if name not in ctx.independent_sources:
                    issues.append(
                        _issue(
                            "unknown_source",
                            f"source_phasors references unknown independent source {name!r}.",
                            "error",
                            "ac_analysis",
                            component=name,
                        )
                    )
                    continue
                try:
                    phasors[name] = _parse_phasor_spec(spec)
                    explicit_keys.add(name)
                except (TypeError, ValueError, OverflowError) as ex:
                    issues.append(
                        _issue(
                            "invalid_phasor",
                            f"Invalid phasor for source {name}: {ex}",
                            "error",
                            "ac_analysis",
                            component=name,
                        )
                    )
            if drive_name and drive_name in ctx.independent_sources and drive_name not in explicit_keys:
                amplitude = None
                if "amplitude" in cfg:
                    try:
                        amplitude = float(cfg.get("amplitude"))
                    except (TypeError, ValueError):
                        amplitude = None
                if amplitude is None or not math.isfinite(amplitude):
                    amplitude = 1.0
                phasors[drive_name] = complex(amplitude, 0.0)
    elif drive_name:
        amplitude = None
        if "amplitude" in cfg:
            try:
                candidate = float(cfg.get("amplitude"))
            except (TypeError, ValueError):
                candidate = None
            if candidate is not None and math.isfinite(candidate):
                amplitude = candidate
        phasors = {name: 0j for name in ctx.independent_sources}
        if drive_name in ctx.independent_sources:
            if amplitude is not None:
                drive_value = complex(amplitude, 0.0)
            else:
                _unused, _nodes, raw_value = ctx.independent_sources[drive_name]
                status, row_value = _validate_value(raw_value, allow_complex=True)
                if status == "ok" and (
                    isinstance(row_value, complex) or abs(float(row_value)) > 0.0
                ):
                    drive_value = complex(row_value)
                else:
                    drive_value = 1.0 + 0.0j
            phasors[drive_name] = drive_value
            amplitude = abs(drive_value)
        amplitude_text = f"{amplitude:g}" if amplitude is not None else "unresolved"
        notes.append(
            f"Small-signal AC excitation applied to {drive_name} (amplitude {amplitude_text}); "
            "other independent sources are zeroed (DC supplies are AC ground/open)."
        )
    else:
        for name, (_uname, _nodes, value) in ctx.independent_sources.items():
            status, number = _validate_value(value, allow_complex=True)
            if status == "ok":
                phasors[name] = complex(number)
            else:
                issues.append(
                    _issue(
                        "invalid_source_value",
                        f"Independent source {name} has invalid AC value {value!r}: {number}",
                        "error",
                        "ac_analysis",
                        component=name,
                    )
                )
    if not ctx.independent_sources:
        notes.append(
            "Passive linear AC network with no independent excitation source; "
            "node voltages are zero unless a test impulse is requested."
        )
        drive_name = None
    transfer_source = drive_name
    if transfer_source is None and len(ctx.independent_sources) == 1:
        transfer_source = next(iter(ctx.independent_sources))
    output_spec = output if output is not None else cfg.get("output")
    output_nodes = None
    if output_spec is not None:
        output_nodes, error = _parse_node_spec(output_spec, ctx.all_nodes)
        if error:
            issues.append(
                _issue(
                    "invalid_output",
                    f"AC output specification is invalid: {error}",
                    "error",
                    "ac_analysis",
                )
            )
    if issues:
        return None, _base_result(
            status="invalid",
            supported=False,
            issues=issues,
            errors=[issue for issue in issues if issue.get("severity") == "error"],
            warnings=[issue["message"] for issue in issues],
            reasons=[issue["message"] for issue in issues],
            source_phasors={name: _phasor(value) for name, value in phasors.items()},
            source_names=sorted(ctx.independent_sources),
        )
    ctx.drive_name = drive_name
    ctx.transfer_source = transfer_source
    ctx.output_nodes = output_nodes
    ctx.output_specification = (
        {"plus": output_nodes[0], "minus": output_nodes[1]} if output_nodes else None
    )
    ctx.source_phasors = phasors
    ctx.notes = notes
    return ctx, None


def _adm_stamp(matrix, ia, ib, admittance):
    if ia is not None:
        matrix[ia, ia] += admittance
    if ib is not None:
        matrix[ib, ib] += admittance
    if ia is not None and ib is not None:
        matrix[ia, ib] -= admittance
        matrix[ib, ia] -= admittance


def _solve_matrix_rows(parsed_rows, frequency, source_phasors, *, rank_tolerance=1e-8):
    """Core complex MNA solve returning raw complex internal values."""
    omega = 2.0 * math.pi * frequency
    if not math.isfinite(omega) or omega <= 0.0:
        return {
            "status": "invalid",
            "reasons": ["Angular frequency overflowed or is not positive."],
            "warnings": ["Angular frequency overflowed or is not positive."],
            "issues": [
                _issue(
                    "invalid_frequency",
                    "Angular frequency overflowed or is not positive.",
                    "error",
                    "ac_analysis",
                )
            ],
        }
    all_nodes = {GROUND}
    for _name, nodes, _value in parsed_rows:
        all_nodes.update(nodes)
    non_ground = sorted(node for node in all_nodes if node != GROUND)
    node_index = {node: i for i, node in enumerate(non_ground)}
    node_count = len(non_ground)

    branch_names = []
    branch_meta = {}
    for name, nodes, value in parsed_rows:
        name = name.upper()
        kind = name[0]
        if kind == "V":
            branch_meta[name] = {"kind": "V", "p": nodes[0], "n": nodes[1]}
            branch_names.append(name)
        elif kind == "R" and _numeric_float(value) == 0.0:
            branch_meta[name] = {"kind": "R0", "p": nodes[0], "n": nodes[1]}
            branch_names.append(name)
        elif kind == "E":
            gain_status, gain = _validate_value(value)
            if gain_status != "ok":
                return {
                    "status": "unsupported",
                    "reasons": [f"VCVS {name} requires a real numeric gain."],
                    "warnings": [f"VCVS {name} requires a real numeric gain."],
                    "issues": [],
                }
            branch_meta[name] = {
                "kind": "E",
                "out": nodes[0],
                "ref": nodes[1],
                "plus": nodes[2],
                "minus": nodes[3],
                "gain": float(gain),
            }
            branch_names.append(name)
    branch_count = len(branch_names)
    unknown_count = node_count + branch_count

    G = np.zeros((node_count, node_count), dtype=complex)
    B = np.zeros((node_count, branch_count), dtype=complex)
    C = np.zeros((branch_count, node_count), dtype=complex)
    J = np.zeros(node_count, dtype=complex)
    e_rhs = np.zeros(branch_count, dtype=complex)
    branch_pos = {name: i for i, name in enumerate(branch_names)}

    def idx(node):
        return node_index.get(node)

    numeric_warnings = []
    issues = []
    for name, nodes, value in parsed_rows:
        name = name.upper()
        kind = name[0]
        if kind == "R":
            status, number = _validate_value(value)
            if status != "ok" or isinstance(number, complex):
                return _error_internal(
                    "invalid_value",
                    f"Resistor {name} requires a real numeric value.",
                )
            if number == 0.0:
                k = branch_pos[name]
                ip, inode = idx(nodes[0]), idx(nodes[1])
                if ip is not None:
                    B[ip, k] += 1.0
                    C[k, ip] += 1.0
                if inode is not None:
                    B[inode, k] -= 1.0
                    C[k, inode] -= 1.0
                e_rhs[k] = 0j
                continue
            admittance = 1.0 / number
            if not math.isfinite(admittance):
                return _error_internal(
                    "numerical_overflow",
                    f"Resistor {name} admittance overflowed at {frequency:g} Hz.",
                )
            _adm_stamp(G, idx(nodes[0]), idx(nodes[1]), complex(admittance))
        elif kind == "C":
            status, number = _validate_value(value)
            if status != "ok" or isinstance(number, complex) or number <= 0:
                return _error_internal(
                    "invalid_value",
                    f"Capacitor {name} requires a positive real value.",
                )
            susceptance = omega * number
            if not math.isfinite(susceptance):
                return _error_internal(
                    "numerical_overflow",
                    f"Capacitor {name} susceptance overflowed at {frequency:g} Hz.",
                )
            if susceptance == 0.0:
                numeric_warnings.append(
                    f"Capacitor {name} susceptance underflowed to zero at {frequency:g} Hz."
                )
            _adm_stamp(G, idx(nodes[0]), idx(nodes[1]), complex(0.0, susceptance))
        elif kind == "L":
            status, number = _validate_value(value)
            if status != "ok" or isinstance(number, complex) or number <= 0:
                return _error_internal(
                    "invalid_value",
                    f"Inductor {name} requires a positive real value.",
                )
            reactance = omega * number
            if not math.isfinite(reactance) or reactance == 0.0:
                return _error_internal(
                    "numerical_underflow_overflow",
                    f"Inductor {name} reactance overflowed/underflowed at {frequency:g} Hz.",
                )
            admittance = complex(0.0, -1.0 / reactance)
            if not (math.isfinite(admittance.real) and math.isfinite(admittance.imag)):
                return _error_internal(
                    "numerical_overflow",
                    f"Inductor {name} admittance overflowed at {frequency:g} Hz.",
                )
            _adm_stamp(G, idx(nodes[0]), idx(nodes[1]), admittance)
        elif kind == "I":
            phasor = source_phasors.get(name, 0j)
            if not math.isfinite(phasor.real) or not math.isfinite(phasor.imag):
                return _error_internal(
                    "invalid_phasor", f"Current source {name} phasor is non-finite."
                )
            ip, inode = idx(nodes[0]), idx(nodes[1])
            if ip is not None:
                J[ip] -= phasor
            if inode is not None:
                J[inode] += phasor
        elif kind == "V":
            phasor = source_phasors.get(name, 0j)
            if not math.isfinite(phasor.real) or not math.isfinite(phasor.imag):
                return _error_internal(
                    "invalid_phasor", f"Voltage source {name} phasor is non-finite."
                )
            k = branch_pos[name]
            p, n = nodes[0], nodes[1]
            ip, inode = idx(p), idx(n)
            if ip is not None:
                B[ip, k] += 1.0
                C[k, ip] += 1.0
            if inode is not None:
                B[inode, k] -= 1.0
                C[k, inode] -= 1.0
            e_rhs[k] = phasor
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
            for node, coefficient in ((plus, -gain), (minus, gain)):
                node_i = idx(node)
                if node_i is not None:
                    C[k, node_i] += coefficient
            e_rhs[k] = 0.0
    if issues:
        return {"status": "invalid", "reasons": [i["message"] for i in issues], "warnings": [i["message"] for i in issues], "issues": issues}

    A = np.zeros((unknown_count, unknown_count), dtype=complex)
    if node_count:
        A[:node_count, :node_count] = G
        A[:node_count, node_count:] = B
    if branch_count:
        A[node_count:, :node_count] = C
    z = np.concatenate([J, e_rhs]) if unknown_count else np.zeros(0, dtype=complex)
    unknown_labels = [f"v({node})" for node in non_ground] + [
        f"i({name})" for name in branch_names
    ]
    conditions = {
        "matrix_rank": None,
        "augmented_rank": None,
        "unknown_count": unknown_count,
        "singular": False,
        "condition_number": None,
        "scaled_condition_number": None,
        "ill_conditioned": False,
        "numerical_status": "ok",
        "singular_values": [],
        "scaled_singular_values": [],
    }
    raw = {
        "status": "solved",
        "supported": True,
        "consistent": True,
        "frequency_hz": frequency,
        "omega_rad_s": omega,
        "node_index": node_index,
        "non_ground": non_ground,
        "branch_names": branch_names,
        "unknown_labels": unknown_labels,
        "G": G,
        "B": B,
        "C": C,
        "A": A,
        "z": z,
        "conditions": conditions,
        "numeric_warnings": numeric_warnings,
        "issues": issues,
        "notes": [],
        "unconstrained_unknowns": [],
    }
    if unknown_count == 0:
        raw.update(
            node_voltages_complex={GROUND: 0j},
            branch_currents_complex={},
            kcl_residuals_complex={GROUND: 0j},
            kcl_max_residual=0.0,
            residual_norm=0.0,
            relative_residual=0.0,
            complex_powers={},
            total_complex_power=0j,
            power_balance_residual=0j,
            element_currents={},
        )
        return raw
    if not (np.all(np.isfinite(A.real)) and np.all(np.isfinite(A.imag)) and np.all(np.isfinite(z.real)) and np.all(np.isfinite(z.imag))):
        return _error_internal(
            "numerical_overflow",
            "Complex MNA matrix contains non-finite coefficients.",
        )
    try:
        sv = np.linalg.svd(A, compute_uv=False)
    except np.linalg.LinAlgError as ex:
        return _error_internal("numerical_error", f"SVD failed: {ex}")
    largest = float(sv[0]) if len(sv) else 0.0
    smallest = float(sv[-1]) if len(sv) else 0.0
    raw_cond = (largest / smallest) if smallest > 0 and largest > 0 else None
    if raw_cond is not None and not math.isfinite(raw_cond):
        raw_cond = None

    row_scale = np.max(np.abs(A), axis=1)
    row_scale[row_scale == 0] = 1.0
    A1 = A / row_scale[:, None]
    z1 = z / row_scale
    col_scale = np.max(np.abs(A1), axis=0)
    col_scale[col_scale == 0] = 1.0
    As = A1 / col_scale[None, :]
    zs = z1
    try:
        sv_s = np.linalg.svd(As, compute_uv=False)
    except np.linalg.LinAlgError as ex:
        return _error_internal("numerical_error", f"Scaled SVD failed: {ex}")
    largest_s = float(sv_s[0]) if len(sv_s) else 0.0
    smallest_s = float(sv_s[-1]) if len(sv_s) else 0.0
    tol_s = max(As.shape) * np.finfo(float).eps * largest_s if largest_s > 0 else 0.0
    rank_s = int(np.sum(sv_s > tol_s)) if largest_s > 0 else 0
    scaled_cond = (largest_s / smallest_s) if smallest_s > 0 and largest_s > 0 else None
    if scaled_cond is not None and not math.isfinite(scaled_cond):
        scaled_cond = None
    effective_rank = rank_s
    try:
        if effective_rank == unknown_count:
            ys = np.linalg.solve(As, zs)
        else:
            ys = np.linalg.lstsq(As, zs, rcond=None)[0]
        x = ys / col_scale
        # One step of iterative refinement on the original (unscaled) system.
        residual = z - A @ x
        residual_norm = float(np.linalg.norm(residual))
        scale = max(
            float(np.linalg.norm(z)),
            float(np.linalg.norm(A, 2)) * max(1.0, float(np.linalg.norm(x))),
            1e-300,
        )
        if math.isfinite(residual_norm) and residual_norm > 0:
            try:
                if effective_rank == unknown_count:
                    dys = np.linalg.solve(As, residual / row_scale)
                else:
                    dys = np.linalg.lstsq(As, residual / row_scale, rcond=None)[0]
                x = x + dys / col_scale
            except np.linalg.LinAlgError:
                pass
    except np.linalg.LinAlgError as ex:
        return _error_internal("numerical_error", f"Linear solve failed: {ex}")
    if not (np.all(np.isfinite(x.real)) and np.all(np.isfinite(x.imag))):
        return _error_internal(
            "numerical_overflow",
            "Solved node voltages/branch currents contain non-finite values.",
        )
    residual = z - A @ x
    residual_norm = float(np.linalg.norm(residual))
    scale = max(
        float(np.linalg.norm(z)),
        float(np.linalg.norm(A, 2)) * max(1.0, float(np.linalg.norm(x))),
        1e-300,
    )
    relative_residual = residual_norm / scale if scale > 0 else None
    consistent = relative_residual is not None and relative_residual <= rank_tolerance
    if effective_rank < unknown_count:
        if not consistent:
            status = "inconsistent"
            issue = _issue(
                "ac_inconsistent_system",
                f"AC MNA system is inconsistent at {frequency:g} Hz "
                f"(rank {effective_rank}/{unknown_count}, relative residual {relative_residual:.3g}).",
                "error",
                "ac_analysis",
                frequency_hz=frequency,
            )
            issues.append(issue)
        else:
            status = "underdetermined"
            issue = _issue(
                "ac_singular_system",
                f"AC MNA matrix is singular/underdetermined at {frequency:g} Hz "
                f"(rank {effective_rank}/{unknown_count}); a floating AC subnetwork or "
                "missing AC reference path prevents a unique solution.",
                "warning",
                "ac_analysis",
                frequency_hz=frequency,
            )
            issues.append(issue)
    elif not consistent:
        status = "numerical_error"
        issue = _issue(
            "ac_numerical_instability",
            f"Scaled AC solve has a large residual at {frequency:g} Hz "
            f"(relative residual {relative_residual:.3g}); numerical result is unreliable.",
            "error",
            "ac_analysis",
            frequency_hz=frequency,
        )
        issues.append(issue)
    else:
        status = "solved"
    # Augmented rank for reporting.
    try:
        aug = np.hstack([A, z.reshape(-1, 1)])
        sv_aug = np.linalg.svd(aug, compute_uv=False)
        largest_aug = float(sv_aug[0]) if len(sv_aug) else 0.0
        tol_aug = max(aug.shape) * np.finfo(float).eps * largest_aug if largest_aug > 0 else 0.0
        rank_aug = int(np.sum(sv_aug > tol_aug)) if largest_aug > 0 else 0
    except np.linalg.LinAlgError:
        rank_aug = None
    conditions.update(
        matrix_rank=effective_rank,
        augmented_rank=rank_aug,
        singular=effective_rank < unknown_count,
        condition_number=raw_cond,
        scaled_condition_number=scaled_cond,
        ill_conditioned=bool(
            (scaled_cond is not None and scaled_cond > 1e12)
            or (raw_cond is not None and raw_cond > 1e12 and (scaled_cond is None or scaled_cond > 1e9))
        ),
        numerical_status=(
            "singular"
            if effective_rank < unknown_count
            else "ill_conditioned"
            if (scaled_cond is not None and scaled_cond > 1e12)
            else status
        ),
        singular_values=[_safe_float(sv[0]), _safe_float(sv[-1])] if len(sv) else [],
        scaled_singular_values=(
            [_safe_float(sv_s[0]), _safe_float(sv_s[-1])] if len(sv_s) else []
        ),
    )
    if status == "underdetermined":
        try:
            _u, _s, vh = np.linalg.svd(As, full_matrices=True)
            unconstrained = []
            if vh.shape[0] > effective_rank:
                null_basis = vh[effective_rank:]
                for column, label in enumerate(unknown_labels):
                    if np.max(np.abs(null_basis[:, column])) > 1e-8:
                        unconstrained.append(label)
            raw["unconstrained_unknowns"] = unconstrained
        except np.linalg.LinAlgError:
            pass
    if status != "solved":
        raw.update(
            status=status,
            consistent=status != "inconsistent",
            conditions=conditions,
            issues=issues,
            warnings=[issue["message"] for issue in issues] + numeric_warnings,
            residual_norm=residual_norm,
            relative_residual=relative_residual,
            node_voltages_complex={GROUND: 0j},
            branch_currents_complex={},
            kcl_residuals_complex={},
            kcl_max_residual=None,
            complex_powers={},
            total_complex_power=0j,
            power_balance_residual=0j,
            element_currents={},
        )
        return raw

    node_voltages_complex = {GROUND: 0j}
    for node in non_ground:
        node_voltages_complex[node] = complex(x[node_index[node]])
    branch_currents_complex = {}
    for name in branch_names:
        branch_currents_complex[name] = complex(x[node_count + branch_pos[name]])
    element_currents = {}
    for name, nodes, value in parsed_rows:
        uname = name.upper()
        kind = uname[0]
        if kind == "R":
            status_v, number = _validate_value(value)
            if number == 0.0:
                current = branch_currents_complex[uname]
            else:
                current = (node_voltages_complex[nodes[0]] - node_voltages_complex[nodes[1]]) / float(number)
            element_currents[uname] = complex(current)
            branch_currents_complex[uname] = complex(current)
        elif kind == "C":
            _s, number = _validate_value(value)
            admittance = complex(0.0, omega * float(number))
            current = (node_voltages_complex[nodes[0]] - node_voltages_complex[nodes[1]]) * admittance
            element_currents[uname] = complex(current)
            branch_currents_complex[uname] = complex(current)
        elif kind == "L":
            _s, number = _validate_value(value)
            admittance = complex(0.0, -1.0 / (omega * float(number)))
            current = (node_voltages_complex[nodes[0]] - node_voltages_complex[nodes[1]]) * admittance
            element_currents[uname] = complex(current)
            branch_currents_complex[uname] = complex(current)
        elif kind in ("V", "E"):
            element_currents[uname] = branch_currents_complex[uname]
        elif kind == "I":
            current = source_phasors.get(uname, 0j)
            element_currents[uname] = complex(current)
            branch_currents_complex[uname] = complex(current)
    kcl_residuals_complex = {node: 0j for node in sorted(all_nodes)}
    complex_powers = {}
    total_complex_power = 0j
    for name, nodes, value in parsed_rows:
        uname = name.upper()
        kind = uname[0]
        current = element_currents[uname]
        if kind == "E":
            p, n = nodes[0], nodes[1]
        else:
            p, n = nodes[0], nodes[1]
        kcl_residuals_complex[p] += current
        kcl_residuals_complex[n] -= current
        voltage_drop = node_voltages_complex[p] - node_voltages_complex[n]
        power = 0.5 * voltage_drop * np.conj(current)
        complex_powers[uname] = complex(power)
        total_complex_power += power
    kcl_max = max(
        (abs(current) for current in kcl_residuals_complex.values()), default=0.0
    )
    raw.update(
        status=status,
        consistent=True,
        conditions=conditions,
        issues=issues,
        warnings=[issue["message"] for issue in issues] + numeric_warnings,
        node_voltages_complex=node_voltages_complex,
        branch_currents_complex=branch_currents_complex,
        element_currents=element_currents,
        kcl_residuals_complex=kcl_residuals_complex,
        kcl_max_residual=float(kcl_max),
        residual_norm=residual_norm,
        relative_residual=relative_residual,
        complex_powers=complex_powers,
        total_complex_power=complex(total_complex_power),
        power_balance_residual=complex(total_complex_power),
    )
    return raw


def _numeric_float(value):
    if isinstance(value, complex):
        return None
    status, number = _validate_value(value)
    if status != "ok" or isinstance(number, complex):
        return None
    return float(number)


def _error_internal(code, message):
    issue = _issue(code, message, "error", "ac_analysis")
    status = (
        "numerical_error"
        if "numerical" in code or "overflow" in code or "underflow" in code
        else "invalid"
    )
    return {
        "status": status,
        "supported": status not in ("invalid", "unsupported"),
        "consistent": False,
        "reasons": [message],
        "warnings": [message],
        "issues": [issue],
        "conditions": _base_result()["conditions"],
    }


def _compute_input_impedance(ctx, frequency, source_name, input_port):
    port = None
    if input_port is not None:
        port, error = _parse_node_spec(input_port, ctx.all_nodes)
        if error:
            return None, None, f"Input port specification is invalid: {error}"
    elif source_name and source_name in ctx.independent_sources:
        _name, nodes, _value = ctx.independent_sources[source_name]
        port = (nodes[0], nodes[1])
    if port is None:
        return None, None, "Input impedance unavailable: no input source or port selected."
    plus, minus = port
    if plus == minus:
        return None, None, "Input impedance unavailable: input port nodes are identical."
    removed = source_name.upper() if isinstance(source_name, str) else None
    modified_rows = []
    for name, nodes, value in ctx.parsed_rows:
        uname = name.upper()
        if uname == removed:
            continue
        kind = uname[0]
        if kind == "V":
            modified_rows.append((uname, list(nodes), "0"))
        elif kind == "I":
            modified_rows.append((uname, list(nodes), "0"))
        else:
            modified_rows.append((uname, list(nodes), value))
    existing_names = {row[0].upper() for row in modified_rows}
    test_name = "IZIN"
    serial = 1
    while test_name in existing_names:
        serial += 1
        test_name = f"IZIN{serial}"
    modified_rows.append((test_name, [minus, plus], "1"))
    phasors = {name.upper(): 0j for name, _nodes, _value in ctx.parsed_rows if name.upper()[0] in ("V", "I")}
    phasors[test_name] = 1 + 0j
    internal = _solve_matrix_rows(modified_rows, frequency, phasors)
    if internal.get("status") != "solved":
        return (
            None,
            internal.get("status"),
            f"Input impedance could not be computed ({internal.get('status')}): "
            + "; ".join(internal.get("warnings") or internal.get("reasons") or []),
        )
    node_voltages = internal["node_voltages_complex"]
    zin = node_voltages.get(plus, 0j) - node_voltages.get(minus, 0j)
    result = _phasor(zin, phase_floor=0.0)
    result["resistance"] = result["real"]
    result["reactance"] = result["imag"]
    return result, "solved", None


def _solve_single(ctx, frequency, *, rank_tolerance=1e-8, phase_magnitude_floor=DEFAULT_PHASE_FLOOR, condition_threshold=DEFAULT_CONDITION_THRESHOLD, include_input_impedance=True):
    internal = _solve_matrix_rows(
        ctx.parsed_rows, frequency, ctx.source_phasors, rank_tolerance=rank_tolerance
    )
    status = internal.get("status", "invalid")
    conditions = internal.get("conditions") or _base_result()["conditions"]
    # Threshold is configurable; recompute ill_conditioned flag accordingly.
    cond_number = conditions.get("condition_number")
    scaled_cond = conditions.get("scaled_condition_number")
    conditions = dict(conditions)
    conditions["ill_conditioned"] = bool(
        (scaled_cond is not None and scaled_cond > condition_threshold)
        or (
            cond_number is not None
            and cond_number > condition_threshold
            and (scaled_cond is None or scaled_cond > condition_threshold * 1e-3)
        )
    )
    issues = list(internal.get("issues") or [])
    warnings = list(internal.get("warnings") or [])
    if conditions.get("ill_conditioned") and status == "solved":
        warnings.append(
            f"AC MNA matrix is ill-conditioned at {frequency:g} Hz "
            f"(condition numbers: raw={cond_number}, scaled={scaled_cond}); "
            "results may have reduced numerical precision."
        )
        conditions["numerical_status"] = "ill_conditioned"
    elif status == "solved" and conditions.get("numerical_status") not in (
        "singular",
        "ill_conditioned",
    ):
        conditions["numerical_status"] = "ok"
    base = _base_result(
        status=status,
        supported=bool(internal.get("supported", status not in ("invalid", "unsupported"))),
        consistent=bool(internal.get("consistent", status == "solved")),
        frequency_hz=frequency,
        frequency_valid=True,
        conditions=conditions,
        source_phasors={
            name: _phasor(value) for name, value in ctx.source_phasors.items()
        },
        source_names=sorted(ctx.independent_sources),
        output_specification=ctx.output_specification,
        input_source=ctx.transfer_source,
        issues=issues,
        errors=[issue for issue in issues if issue.get("severity") == "error"],
        warnings=warnings,
        notes=list(ctx.notes) + list(internal.get("notes") or []),
        unsupported_components=[],
        reasons=list(internal.get("reasons") or []),
    )
    if status != "solved":
        base["residual_norm"] = _safe_float(internal.get("residual_norm"))
        base["relative_residual"] = _safe_float(internal.get("relative_residual"))
        if internal.get("unconstrained_unknowns"):
            base["unconstrained_unknowns"] = internal["unconstrained_unknowns"]
        return base
    node_complex = internal["node_voltages_complex"]
    branch_complex = internal["branch_currents_complex"]
    base["node_voltages"] = {
        node: _phasor(value, phase_floor=phase_magnitude_floor)
        for node, value in sorted(node_complex.items())
        if node != GROUND
    }
    base["node_voltages"][GROUND] = _phasor(0j)
    base["branch_currents"] = {
        name: _phasor(value, phase_floor=phase_magnitude_floor)
        for name, value in sorted(branch_complex.items())
    }
    base["kcl_residuals"] = {
        node: _phasor(value, phase_floor=phase_magnitude_floor)
        for node, value in sorted(internal["kcl_residuals_complex"].items())
    }
    base["kcl_max_residual"] = _safe_float(internal.get("kcl_max_residual"))
    base["residual_norm"] = _safe_float(internal.get("residual_norm"))
    base["relative_residual"] = _safe_float(internal.get("relative_residual"))
    base["complex_powers"] = {
        name: _phasor(value, phase_floor=phase_magnitude_floor)
        for name, value in sorted(internal["complex_powers"].items())
    }
    total_power = internal["total_complex_power"]
    balance = internal["power_balance_residual"]
    base["total_complex_power"] = _phasor(total_power, phase_floor=phase_magnitude_floor)
    base["power_balance_residual"] = _phasor(balance, phase_floor=phase_magnitude_floor)
    base["power_balance_error"] = _safe_float(abs(balance))
    # Output voltage/transfer function.
    output_nodes = ctx.output_nodes
    if output_nodes is not None:
        plus, minus = output_nodes
        output_complex = node_complex.get(plus, 0j) - node_complex.get(minus, 0j)
        base["output_voltage"] = _phasor(output_complex, phase_floor=phase_magnitude_floor)
        base["magnitude"] = _safe_float(abs(output_complex))
        transfer_source = ctx.transfer_source
        if transfer_source and transfer_source in ctx.source_phasors:
            source_value = ctx.source_phasors[transfer_source]
            if abs(source_value) > 0.0:
                transfer = output_complex / source_value
                transfer_mag = abs(transfer)
                phase = (
                    _safe_float(math.degrees(math.atan2(transfer.imag, transfer.real)))
                    if transfer_mag > phase_magnitude_floor
                    else None
                )
                transfer_dict = _phasor(transfer, phase_floor=phase_magnitude_floor)
                transfer_dict.update(
                    input_source=transfer_source,
                    output=ctx.output_specification,
                    gain_db=_db(transfer_mag),
                    phase_valid=phase is not None,
                )
                # Preserve phase None near zero per policy.
                transfer_dict["phase_deg"] = phase
                base["transfer_function"] = transfer_dict
                base["gain_db"] = transfer_dict["gain_db"]
                base["phase_deg"] = transfer_dict["phase_deg"]
            else:
                base["notes"].append(
                    f"Input source {transfer_source} phasor is zero; transfer function/phase undefined."
                )
    # Input impedance.
    if include_input_impedance:
        impedance, zstatus, zerror = _compute_input_impedance(
            ctx, frequency, ctx.transfer_source or ctx.drive_name, None
        )
        base["input_impedance"] = impedance
        if zstatus:
            base["input_impedance_status"] = zstatus
        if zerror:
            base["notes"].append(zerror)
    return base


def solve_ac_linear(
    net="",
    frequency=None,
    *,
    rows=None,
    config=None,
    source=None,
    output=None,
    source_phasors=None,
    frequencies=None,
    f_start=None,
    f_stop=None,
    points=None,
    points_per_decade=DEFAULT_SWEEP_POINTS_PER_DECADE,
    rank_tolerance=1e-8,
    phase_magnitude_floor=DEFAULT_PHASE_FLOOR,
    condition_threshold=DEFAULT_CONDITION_THRESHOLD,
    include_input_impedance=True,
):
    """Solve one AC frequency, or dispatch to a sweep if requested."""
    if frequency is None and (
        frequencies is not None or f_start is not None or f_stop is not None
    ):
        return sweep_ac_linear(
            net,
            frequencies=frequencies,
            f_start=f_start,
            f_stop=f_stop,
            points=points,
            points_per_decade=points_per_decade,
            rows=rows,
            config=config,
            source=source,
            output=output,
            source_phasors=source_phasors,
            rank_tolerance=rank_tolerance,
            phase_magnitude_floor=phase_magnitude_floor,
            condition_threshold=condition_threshold,
            include_input_impedance=include_input_impedance,
        )
    freq_value = frequency
    if freq_value is None and isinstance(config, dict):
        freq_value = config.get("frequency")
    freq, freq_error = _validate_frequency(freq_value)
    if freq_error:
        issue = _issue("invalid_frequency", freq_error, "error", "ac_analysis")
        return _base_result(
            status="invalid",
            supported=False,
            frequency_hz=_safe_float(freq_value),
            frequency_valid=False,
            issues=[issue],
            errors=[issue],
            warnings=[freq_error],
            reasons=[freq_error],
        )
    ctx, context_error = _build_context(
        net, rows, config, source, output, source_phasors
    )
    if context_error is not None:
        return context_error
    return _solve_single(
        ctx,
        freq,
        rank_tolerance=rank_tolerance,
        phase_magnitude_floor=phase_magnitude_floor,
        condition_threshold=condition_threshold,
        include_input_impedance=include_input_impedance,
    )


def sweep_ac_linear(
    net="",
    *,
    frequencies=None,
    f_start=None,
    f_stop=None,
    points=None,
    points_per_decade=DEFAULT_SWEEP_POINTS_PER_DECADE,
    rows=None,
    config=None,
    source=None,
    output=None,
    source_phasors=None,
    rank_tolerance=1e-8,
    phase_magnitude_floor=DEFAULT_PHASE_FLOOR,
    condition_threshold=DEFAULT_CONDITION_THRESHOLD,
    include_input_impedance=True,
):
    """Run a logarithmic AC frequency sweep and return JSON-safe results."""
    if frequencies is not None:
        try:
            explicit = [float(value) for value in frequencies]
        except (TypeError, ValueError):
            issue = _issue(
                "invalid_frequencies",
                "frequencies must be an iterable of finite positive numbers.",
                "error",
                "ac_analysis",
            )
            return _base_result(
                status="invalid",
                supported=False,
                issues=[issue],
                errors=[issue],
                warnings=[issue["message"]],
                reasons=[issue["message"]],
                sweep_type="explicit",
                points=[],
            )
        if not explicit:
            issue = _issue(
                "empty_frequencies",
                "Frequency sweep list is empty.",
                "error",
                "ac_analysis",
            )
            return _base_result(
                status="invalid",
                supported=False,
                issues=[issue],
                errors=[issue],
                warnings=[issue["message"]],
                reasons=[issue["message"]],
                sweep_type="explicit",
                points=[],
            )
        for value in explicit:
            _v, error = _validate_frequency(value)
            if error:
                issue = _issue("invalid_frequency", error, "error", "ac_analysis")
                return _base_result(
                    status="invalid",
                    supported=False,
                    issues=[issue],
                    errors=[issue],
                    warnings=[error],
                    reasons=[error],
                    sweep_type="explicit",
                    points=[],
                )
        freqs = explicit
        sweep_type = "explicit"
    else:
        cfg = config if isinstance(config, dict) else {}
        start_value = f_start if f_start is not None else cfg.get("f_start", 1.0)
        stop_value = f_stop if f_stop is not None else cfg.get("f_stop", 1e6)
        start, err = _validate_frequency(start_value)
        stop, err2 = _validate_frequency(stop_value)
        if err or err2:
            message = err or err2
            issue = _issue("invalid_frequency", message, "error", "ac_analysis")
            return _base_result(
                status="invalid",
                supported=False,
                issues=[issue],
                errors=[issue],
                warnings=[message],
                reasons=[message],
                sweep_type="logarithmic",
                points=[],
            )
        if stop < start:
            issue = _issue(
                "invalid_frequency_range",
                f"f_stop ({stop:g} Hz) must be >= f_start ({start:g} Hz).",
                "error",
                "ac_analysis",
            )
            return _base_result(
                status="invalid",
                supported=False,
                issues=[issue],
                errors=[issue],
                warnings=[issue["message"]],
                reasons=[issue["message"]],
                sweep_type="logarithmic",
                points=[],
            )
        if points is not None:
            try:
                count = int(points)
            except (TypeError, ValueError):
                count = 0
            if count < 1:
                issue = _issue(
                    "invalid_sweep_points",
                    "points must be a positive integer.",
                    "error",
                    "ac_analysis",
                )
                return _base_result(
                    status="invalid",
                    supported=False,
                    issues=[issue],
                    errors=[issue],
                    warnings=[issue["message"]],
                    reasons=[issue["message"]],
                    sweep_type="logarithmic",
                    points=[],
                )
        elif stop == start:
            count = 1
        else:
            try:
                ppd = float(points_per_decade)
            except (TypeError, ValueError):
                ppd = DEFAULT_SWEEP_POINTS_PER_DECADE
            if not math.isfinite(ppd) or ppd <= 0:
                ppd = DEFAULT_SWEEP_POINTS_PER_DECADE
            count = max(2, int(math.ceil(ppd * math.log10(stop / start))) + 1)
        if count == 1 or stop == start:
            freqs = [start]
        else:
            ratio = stop / start
            freqs = [start * (ratio ** (i / (count - 1))) for i in range(count)]
            if any((not math.isfinite(f)) or f <= 0 for f in freqs):
                issue = _issue(
                    "invalid_frequency_sweep",
                    "Frequency sweep overflowed or produced non-finite frequencies.",
                    "error",
                    "ac_analysis",
                )
                return _base_result(
                    status="invalid",
                    supported=False,
                    issues=[issue],
                    errors=[issue],
                    warnings=[issue["message"]],
                    reasons=[issue["message"]],
                    sweep_type="logarithmic",
                    points=[],
                )
        sweep_type = "logarithmic"
    ctx, context_error = _build_context(
        net, rows, config, source, output, source_phasors
    )
    if context_error is not None:
        context_error["sweep_type"] = sweep_type
        context_error["frequencies_hz"] = freqs
        context_error["points"] = []
        return context_error
    point_results = []
    for freq in freqs:
        point_results.append(
            _solve_single(
                ctx,
                freq,
                rank_tolerance=rank_tolerance,
                phase_magnitude_floor=phase_magnitude_floor,
                condition_threshold=condition_threshold,
                include_input_impedance=include_input_impedance,
            )
        )
    statuses = [point["status"] for point in point_results]
    if all(status == "solved" for status in statuses):
        overall_status = "solved"
    elif any(status == "solved" for status in statuses):
        overall_status = "partial"
    else:
        overall_status = "failed"
    warnings = []
    errors = []
    for point in point_results:
        for warning in point.get("warnings", []):
            if warning not in warnings:
                warnings.append(warning)
        for error in point.get("errors", []):
            errors.append(error)
    return _base_result(
        schema=SCHEMA,
        analysis="ac_frequency_sweep",
        status=overall_status,
        supported=True,
        sweep_type=sweep_type,
        frequencies_hz=freqs,
        frequency_count=len(freqs),
        frequency_hz=None,
        frequency_valid=True,
        points=point_results,
        magnitudes=[point.get("magnitude") for point in point_results],
        gains_db=[point.get("gain_db") for point in point_results],
        phases_deg=[point.get("phase_deg") for point in point_results],
        failed_frequencies=[
            point["frequency_hz"]
            for point in point_results
            if point["status"] != "solved"
        ],
        ill_conditioned_frequencies=[
            point["frequency_hz"]
            for point in point_results
            if point.get("conditions", {}).get("ill_conditioned")
        ],
        warnings=warnings,
        errors=errors,
        issues=errors,
        source_phasors=point_results[0].get("source_phasors", {}) if point_results else {},
        source_names=point_results[0].get("source_names", []) if point_results else [],
        notes=point_results[0].get("notes", []) if point_results else [],
        output_specification=ctx.output_specification,
        input_source=ctx.transfer_source,
        dc_fallback_used=False,
    )


# Bode integration bridge (separate from the existing AC API contract).
def ac_sweep_to_bode(sweep, **kwargs):
    """Convert an AC sweep to a conservative Bode-engine payload/rows.

    See :func:`lab.solver_bridge.ac_sweep_to_bode`; the existing sweep API is
    unchanged.  Incomplete sweeps are reported explicitly and never silently
    interpolated.
    """
    from .solver_bridge import ac_sweep_to_bode as _convert

    return _convert(sweep, **kwargs)


def bode_from_ac_sweep(sweep, **kwargs):
    from .solver_bridge import bode_from_ac_sweep as _convert

    return _convert(sweep, **kwargs)


def bode_simulation_from_ac_sweep(sweep, **kwargs):
    from .solver_bridge import bode_simulation_from_ac_sweep as _convert

    return _convert(sweep, **kwargs)


# Public aliases.
solve_ac = solve_ac_linear
ac_solve = solve_ac_linear
solve_linear_ac = solve_ac_linear
sweep_ac = sweep_ac_linear
ac_sweep = sweep_ac_linear

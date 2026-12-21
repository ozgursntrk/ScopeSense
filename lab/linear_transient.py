"""Independent linear time-domain (transient) MNA solver.

Supported elements: linear R (including zero-ohm links), C, L, independent
V/I sources, linear VCVS E and ideal short constraints.  Independent source
waveforms: DC, STEP, PULSE, SIN/SINE and PWL.  Numerical integrators:
backward Euler and trapezoidal (with optional step-doubling adaptive timestep
control and DC operating-point / explicit initial-condition initialization).

Nonlinear D/Q/M devices and unsupported source functions are rejected
explicitly; they are never linearized.  Capacitor voltages and inductor
currents are the dynamic state and are preserved by the companion models.
"""

from __future__ import annotations

import math
import re

import numpy as np

from .spice import scalar

SCHEMA = "scopesense.transient_mna/1"
GROUND = "0"
SUPPORTED_KINDS = {"R", "C", "L", "V", "I", "E"}
NONLINEAR_KINDS = {"D", "Q", "M"}
PIN_COUNTS = {"R": 2, "C": 2, "L": 2, "V": 2, "I": 2, "D": 2, "Q": 3, "M": 4, "E": 4}
COMPONENT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,19}$")
NODE_RE = re.compile(r"^[A-Za-z0-9_]{1,20}$")
DEFAULT_MAX_STEPS = 5000
DEFAULT_MAX_POINTS = 5001
DEFAULT_RTOL = 1e-4
DEFAULT_ATOL = 1e-7
DEFAULT_OUTPUT_LIMIT = 4000


class _UnsupportedWaveform(ValueError):
    pass


def _issue(code, message, severity="error", category="transient_analysis", **extra):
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
        "analysis": "linear_transient_mna",
        "status": "invalid",
        "supported": False,
        "consistent": False,
        "method": None,
        "integration_method": None,
        "adaptive": False,
        "time_points": [],
        "time_step": None,
        "time_start": 0.0,
        "time_stop": None,
        "point_count": 0,
        "frequency_hz": None,
        "dc_fallback_used": False,
        "dc_operating_point_initialized": False,
        "node_voltages": {},
        "branch_currents": {},
        "element_currents": {},
        "capacitor_voltages": {},
        "capacitor_currents": {},
        "inductor_currents": {},
        "inductor_voltages": {},
        "instantaneous_power": {},
        "total_power": [],
        "stored_energy": [],
        "output_voltage": None,
        "output_specification": None,
        "input_source": None,
        "energy": {},
        "kcl_residuals": {},
        "kcl_max_residual_by_time": [],
        "kvl_max_residual_by_time": [],
        "kcl_max_residual": None,
        "kvl_max_residual": None,
        "state_continuity": {},
        "initial_conditions": {},
        "initial_state": {},
        "source_waveforms": {},
        "source_summary": {},
        "circuit_summary": {},
        "conditions": {},
        "unsupported_components": [],
        "reasons": [],
        "notes": [],
        "warnings": [],
        "errors": [],
        "issues": [],
    }
    result.update(updates)
    return result


def _safe_float(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _parse_number(value, *, name="value"):
    if isinstance(value, bool) or isinstance(value, complex):
        raise ValueError(f"{name} must be a finite real number.")
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text or text == "?":
            raise ValueError(f"{name} is missing.")
        if text != value and text == "":
            raise ValueError(f"{name} is empty.")
        number = scalar(text)
    else:
        raise ValueError(f"{name} must be a finite real number.")
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite.")
    return number


def _split_args(text):
    cleaned = str(text).replace("µ", "u").replace("μ", "u").replace(",", " ")
    return [token for token in cleaned.split() if token]


class _Waveform:
    def __init__(self, kind, params, points=None, raw=None):
        self.kind = str(kind).lower()
        self.params = dict(params)
        self.points = list(points) if points is not None else None
        self.raw = raw

    def value(self, t):
        t = float(t)
        kind = self.kind
        p = self.params
        if kind == "dc":
            return float(p["value"])
        if kind == "step":
            initial, final = p["initial"], p["final"]
            delay, rise = p["delay"], p["rise"]
            if t < delay:
                return initial
            if rise <= 0.0:
                return final
            if t < delay + rise:
                return initial + (final - initial) * (t - delay) / rise
            return final
        if kind == "pulse":
            v1, v2 = p["initial"], p["final"]
            delay, rise, fall = p["delay"], p["rise"], p["fall"]
            width, period = p["width"], p["period"]
            if t < delay:
                return v1
            elapsed = t - delay
            if period is not None and period > 0.0:
                cycle_t = elapsed % period
            else:
                cycle_t = elapsed
            if rise > 0.0 and cycle_t < rise:
                return v1 + (v2 - v1) * cycle_t / rise
            if cycle_t < rise + width:
                return v2
            if fall > 0.0 and cycle_t < rise + width + fall:
                return v2 + (v1 - v2) * (cycle_t - rise - width) / fall
            return v1
        if kind == "sine":
            offset, amp = p["offset"], p["amplitude"]
            freq, delay = p["frequency"], p["delay"]
            damping, phase = p["damping"], p["phase_deg"]
            if t < delay:
                return offset
            tau = t - delay
            arg = 2.0 * math.pi * freq * tau + math.radians(phase)
            return offset + amp * math.exp(-damping * tau) * math.sin(arg)
        if kind == "pwl":
            pts = self.points
            if not pts:
                return 0.0
            if t <= pts[0][0]:
                return pts[0][1]
            if t >= pts[-1][0]:
                return pts[-1][1]
            for k in range(len(pts) - 1):
                t0, v0 = pts[k]
                t1, v1 = pts[k + 1]
                if t0 <= t <= t1:
                    if t1 == t0:
                        return v1
                    return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
            return pts[-1][1]
        raise ValueError(f"unknown waveform kind {self.kind!r}")

    def initial_value(self):
        if self.kind in ("step", "pulse"):
            return float(self.params["initial"])
        return self.value(0.0)

    def breakpoints(self, t_stop, limit=5000):
        points = []
        kind = self.kind
        p = self.params
        if kind == "step":
            for candidate in (p["delay"], p["delay"] + p["rise"]):
                if 0.0 < candidate < t_stop:
                    points.append(candidate)
        elif kind == "pulse":
            delay, rise, fall = p["delay"], p["rise"], p["fall"]
            width, period = p["width"], p["period"]
            if period is not None and period > 0.0:
                cycle = 0
                while True:
                    base = delay + cycle * period
                    if base > t_stop and cycle > 0:
                        break
                    if base > t_stop:
                        break
                    edges = [base, base + rise, base + rise + width, base + rise + width + fall]
                    for edge in edges:
                        if 0.0 < edge < t_stop and len(points) < limit:
                            points.append(edge)
                    cycle += 1
                    if cycle > limit // 4 + 2:
                        break
            else:
                for edge in (delay, delay + rise, delay + rise + width, delay + rise + width + fall):
                    if 0.0 < edge < t_stop:
                        points.append(edge)
        elif kind == "sine":
            if 0.0 < p["delay"] < t_stop:
                points.append(p["delay"])
        elif kind == "pwl":
            for time_value, _val in self.points or []:
                if 0.0 < time_value < t_stop:
                    points.append(time_value)
        return sorted(set(points))[:limit]

    def feature_timescales(self):
        p = self.params
        kind = self.kind
        scales = []
        if kind == "step":
            if p["rise"] > 0:
                scales.append(p["rise"])
        elif kind == "pulse":
            for key in ("rise", "fall", "width"):
                value = p[key]
                if value is not None and math.isfinite(value) and value > 0:
                    scales.append(value)
            if p["period"] is not None and p["period"] > 0:
                scales.append(p["period"])
        elif kind == "sine":
            if p["frequency"] > 0:
                scales.append(1.0 / p["frequency"])
            if p["damping"] > 0:
                scales.append(1.0 / p["damping"])
        elif kind == "pwl":
            pts = self.points or []
            for k in range(len(pts) - 1):
                delta = pts[k + 1][0] - pts[k][0]
                if delta > 0:
                    scales.append(delta)
        return [float(v) for v in scales if v > 0 and math.isfinite(v)]

    def to_dict(self):
        result = {
            "kind": self.kind,
            "params": {
                key: (
                    value
                    if value is None or not isinstance(value, float) or math.isfinite(value)
                    else None
                )
                for key, value in self.params.items()
            },
            "initial_value": _safe_float(self.initial_value()),
        }
        if self.points is not None:
            result["points"] = [[float(t), float(v)] for t, v in self.points]
        return result


def _parse_waveform(spec, raw=None):
    """Parse a DC/STEP/PULSE/SIN/PWL source value or structured mapping."""
    if isinstance(spec, _Waveform):
        return spec
    if isinstance(spec, bool):
        raise ValueError("boolean is not a valid source waveform")
    if isinstance(spec, complex):
        raise ValueError("complex source value is not valid in transient analysis")
    if isinstance(spec, (int, float)):
        number = float(spec)
        if not math.isfinite(number):
            raise ValueError("non-finite source value")
        return _Waveform("dc", {"value": number}, raw=raw)
    if isinstance(spec, dict):
        kind = str(spec.get("type", spec.get("kind", "dc"))).strip().lower()
        aliases = {
            "constant": "dc",
            "sin": "sine",
            "sine": "sine",
            "piecewise_linear": "pwl",
            "piecewise-linear": "pwl",
            "pwl": "pwl",
        }
        kind = aliases.get(kind, kind)
        if kind not in ("dc", "step", "pulse", "sine", "pwl"):
            raise _UnsupportedWaveform(f"source waveform type {kind!r} is not supported")
        raw_spec = dict(spec)
        if kind == "dc":
            value = _parse_number(spec.get("value", 0.0), name="DC source value")
            return _Waveform("dc", {"value": value}, raw=raw_spec)
        if kind == "step":
            initial = _parse_number(spec.get("initial", spec.get("v1", 0.0)), name="step initial value")
            final = _parse_number(spec.get("final", spec.get("v2", 1.0)), name="step final value")
            delay = _parse_number(spec.get("delay", spec.get("td", 0.0)), name="step delay")
            rise = _parse_number(spec.get("rise", spec.get("tr", 0.0)), name="step rise time")
            if delay < 0 or rise < 0:
                raise ValueError("step delay and rise time must be nonnegative")
            return _Waveform(
                "step",
                {"initial": initial, "final": final, "delay": delay, "rise": rise},
                raw=raw_spec,
            )
        if kind == "pulse":
            initial = _parse_number(spec.get("initial", spec.get("v1", 0.0)), name="pulse initial value")
            final = _parse_number(spec.get("final", spec.get("v2", 1.0)), name="pulse final value")
            delay = _parse_number(spec.get("delay", spec.get("td", 0.0)), name="pulse delay")
            rise = _parse_number(spec.get("rise", spec.get("tr", 0.0)), name="pulse rise time")
            fall = _parse_number(spec.get("fall", spec.get("tf", 0.0)), name="pulse fall time")
            width_value = spec.get("width", spec.get("pw", None))
            width = (
                math.inf
                if width_value is None
                or (isinstance(width_value, float) and math.isinf(width_value))
                else _parse_number(width_value, name="pulse width")
            )
            period_value = spec.get("period", spec.get("per", None))
            period = None if period_value is None or (
                isinstance(period_value, float) and math.isinf(period_value)
            ) else _parse_number(period_value, name="pulse period")
            if delay < 0 or rise < 0 or fall < 0 or width < 0:
                raise ValueError("pulse times must be nonnegative")
            if period is not None and period <= 0:
                raise ValueError("pulse period must be positive")
            if width == math.inf and period is not None:
                width = period
            if width == math.inf and period is None:
                return _Waveform(
                    "pulse",
                    {
                        "initial": initial,
                        "final": final,
                        "delay": delay,
                        "rise": rise,
                        "fall": fall,
                        "width": math.inf,
                        "period": None,
                    },
                    raw=raw_spec,
                )
            return _Waveform(
                "pulse",
                {
                    "initial": initial,
                    "final": final,
                    "delay": delay,
                    "rise": rise,
                    "fall": fall,
                    "width": width,
                    "period": period,
                },
                raw=raw_spec,
            )
        if kind == "sine":
            offset = _parse_number(spec.get("offset", spec.get("vo", 0.0)), name="sine offset")
            amplitude = _parse_number(spec.get("amplitude", spec.get("va", 1.0)), name="sine amplitude")
            frequency = _parse_number(spec.get("frequency", spec.get("freq", 1.0)), name="sine frequency")
            delay = _parse_number(spec.get("delay", spec.get("td", 0.0)), name="sine delay")
            damping = _parse_number(spec.get("damping", spec.get("theta", 0.0)), name="sine damping")
            phase = _parse_number(spec.get("phase_deg", spec.get("phase", 0.0)), name="sine phase")
            if frequency < 0 or delay < 0 or damping < 0:
                raise ValueError("sine frequency, delay and damping must be nonnegative")
            return _Waveform(
                "sine",
                {
                    "offset": offset,
                    "amplitude": amplitude,
                    "frequency": frequency,
                    "delay": delay,
                    "damping": damping,
                    "phase_deg": phase,
                },
                raw=raw_spec,
            )
        points_raw = spec.get("points")
        if not isinstance(points_raw, (list, tuple)) or len(points_raw) < 2:
            raise ValueError("PWL waveform needs at least two [time, value] points")
        points = []
        previous = None
        for item in points_raw:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise ValueError("PWL point must be a [time, value] pair")
            time_value = _parse_number(item[0], name="PWL time")
            value = _parse_number(item[1], name="PWL value")
            if previous is not None and time_value <= previous:
                raise ValueError("PWL times must be strictly increasing")
            previous = time_value
            points.append((time_value, value))
        return _Waveform("pwl", {}, points=points, raw=raw_spec)
    if not isinstance(spec, str):
        raise ValueError(f"unsupported source value type {type(spec).__name__}")
    text = spec.strip()
    if not text or text == "?":
        raise LookupError("source value is missing")
    upper = text.upper()
    if re.match(r"^DC(?:\s|$)", upper):
        rest = _split_args(text[2:])
        if not rest:
            raise ValueError("DC source value is missing")
        value = _parse_number(rest[0], name="DC source value")
        if len(rest) > 1 and rest[1].upper() != "AC":
            raise ValueError(f"unexpected tokens after DC value: {text!r}")
        return _Waveform("dc", {"value": value}, raw=text)
    match = re.match(r"^([A-Za-z][A-Za-z0-9_]*)\s*\((.*)\)\s*$", text, flags=re.S)
    if match:
        function = match.group(1).upper()
        args = _split_args(match.group(2))
        if function == "STEP":
            if not (2 <= len(args) <= 4):
                raise ValueError("STEP expects STEP(v1 v2 [delay [rise]])")
            initial = _parse_number(args[0], name="STEP v1")
            final = _parse_number(args[1], name="STEP v2")
            delay = _parse_number(args[2], name="STEP delay") if len(args) >= 3 else 0.0
            rise = _parse_number(args[3], name="STEP rise") if len(args) >= 4 else 0.0
            if delay < 0 or rise < 0:
                raise ValueError("STEP delay and rise must be nonnegative")
            return _Waveform(
                "step",
                {"initial": initial, "final": final, "delay": delay, "rise": rise},
                raw=text,
            )
        if function == "PULSE":
            if not (2 <= len(args) <= 7):
                raise ValueError("PULSE expects PULSE(v1 v2 [td [tr [tf [pw [per]]]]])")
            vals = [_parse_number(args[k], name=f"PULSE arg {k + 1}") for k in range(len(args))]
            while len(vals) < 7:
                vals.append(None)
            v1, v2 = vals[0], vals[1]
            delay = 0.0 if vals[2] is None else vals[2]
            rise = 0.0 if vals[3] is None else vals[3]
            fall = 0.0 if vals[4] is None else vals[4]
            width = math.inf if vals[5] is None else vals[5]
            period = vals[6]
            if delay < 0 or rise < 0 or fall < 0 or width < 0:
                raise ValueError("PULSE times must be nonnegative")
            if period is not None and period <= 0:
                raise ValueError("PULSE period must be positive")
            if width == math.inf and period is not None:
                width = period
            return _Waveform(
                "pulse",
                {
                    "initial": v1,
                    "final": v2,
                    "delay": delay,
                    "rise": rise,
                    "fall": fall,
                    "width": width,
                    "period": period,
                },
                raw=text,
            )
        if function in ("SIN", "SINE"):
            if not (1 <= len(args) <= 6):
                raise ValueError("SIN expects SIN(vo va freq [delay [theta [phase_deg]]])")
            vals = [_parse_number(args[k], name=f"SIN arg {k + 1}") for k in range(len(args))]
            while len(vals) < 6:
                vals.append(0.0)
            offset, amplitude, frequency = vals[0], vals[1], vals[2]
            delay, damping, phase = vals[3], vals[4], vals[5]
            if frequency < 0 or delay < 0 or damping < 0:
                raise ValueError("SIN frequency, delay and damping must be nonnegative")
            return _Waveform(
                "sine",
                {
                    "offset": offset,
                    "amplitude": amplitude,
                    "frequency": frequency,
                    "delay": delay,
                    "damping": damping,
                    "phase_deg": phase,
                },
                raw=text,
            )
        if function == "PWL":
            if len(args) < 4 or len(args) % 2 != 0:
                raise ValueError("PWL expects PWL(t0 v0 t1 v1 ...) with pairs of values")
            points = []
            previous = None
            for index in range(0, len(args), 2):
                time_value = _parse_number(args[index], name="PWL time")
                value = _parse_number(args[index + 1], name="PWL value")
                if previous is not None and time_value <= previous:
                    raise ValueError("PWL times must be strictly increasing")
                previous = time_value
                points.append((time_value, value))
            return _Waveform("pwl", {}, points=points, raw=text)
        raise _UnsupportedWaveform(f"source function {function!r} is not supported")
    try:
        value = _parse_number(text, name="source value")
    except ValueError:
        raise ValueError(f"unrecognized source waveform syntax: {text!r}")
    return _Waveform("dc", {"value": value}, raw=text)


def _validate_transient_rows(raw_rows):
    issues = []
    unsupported = []
    reasons = []
    parsed_rows = []
    seen = set()
    all_nodes = set()
    for index, row in enumerate(raw_rows):
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            issues.append(
                _issue(
                    "invalid_row",
                    f"Row {index} is malformed: expected exactly (name, nodes, value), got {row!r}.",
                    category="parse",
                    row=index,
                )
            )
            continue
        name, nodes, value = row
        if not isinstance(name, str) or not COMPONENT_RE.fullmatch(name):
            issues.append(
                _issue(
                    "invalid_component_id",
                    f"Row {index} has invalid component id {name!r}.",
                    category="parse",
                    row=index,
                )
            )
            continue
        uname = name.upper()
        if uname in seen:
            issues.append(
                _issue(
                    "duplicate_component",
                    f"Row {index} duplicates component id {uname!r} (IDs are case-insensitive).",
                    category="parse",
                    component=uname,
                    row=index,
                )
            )
            continue
        seen.add(uname)
        if isinstance(nodes, (str, bytes)) or not isinstance(nodes, (list, tuple)):
            issues.append(
                _issue(
                    "invalid_nodes",
                    f"Component {uname} nodes must be a list/tuple of node names.",
                    category="parse",
                    component=uname,
                    row=index,
                )
            )
            continue
        normalized_nodes = []
        bad_node = False
        for node in nodes:
            if (
                not isinstance(node, str)
                or not node
                or node != node.strip()
                or not NODE_RE.fullmatch(node)
            ):
                issues.append(
                    _issue(
                        "invalid_node",
                        f"Component {uname} has invalid or empty node name {node!r}.",
                        category="parse",
                        component=uname,
                        row=index,
                    )
                )
                bad_node = True
                break
            normalized_nodes.append(node.lower())
        if bad_node:
            continue
        if not normalized_nodes:
            issues.append(
                _issue(
                    "invalid_pin_count",
                    f"Component {uname} has no nodes.",
                    category="parse",
                    component=uname,
                    row=index,
                )
            )
            continue
        kind = uname[0]
        expected = PIN_COUNTS.get(kind)
        if expected is not None and len(normalized_nodes) != expected:
            issues.append(
                _issue(
                    "invalid_pin_count",
                    f"Component {uname} ({kind}) expects {expected} nodes, got {len(normalized_nodes)}.",
                    category="parse",
                    component=uname,
                    row=index,
                )
            )
            continue
        if expected is None:
            unsupported.append(uname)
            reasons.append(f"Unsupported component {uname} ({kind}) for linear transient MNA.")
            parsed_rows.append(
                {"name": uname, "kind": kind, "nodes": normalized_nodes, "value": value, "raw": row}
            )
            all_nodes.update(normalized_nodes)
            continue
        if kind in NONLINEAR_KINDS:
            if value is None or (isinstance(value, str) and value.strip() in ("", "?")):
                issues.append(
                    _issue(
                        "missing_value",
                        f"Row {index} ({uname}) has a missing value/model.",
                        category="parse",
                        component=uname,
                        row=index,
                    )
                )
                continue
            parsed_rows.append(
                {"name": uname, "kind": kind, "nodes": normalized_nodes, "value": value, "raw": row}
            )
            all_nodes.update(normalized_nodes)
            unsupported.append(uname)
            reasons.append(
                f"Nonlinear component {uname} ({kind}) is not supported by linear transient MNA."
            )
            continue
        if kind in ("V", "I"):
            if value is None or (isinstance(value, str) and value.strip() in ("", "?")):
                unsupported.append(uname)
                reasons.append(
                    f"Source {uname} has a missing value; linear transient MNA requires a DC/STEP/PULSE/SIN/PWL source."
                )
                parsed_rows.append(
                    {"name": uname, "kind": kind, "nodes": normalized_nodes, "value": value, "raw": row}
                )
                all_nodes.update(normalized_nodes)
                continue
            try:
                waveform = _parse_waveform(value)
            except _UnsupportedWaveform as ex:
                unsupported.append(uname)
                reasons.append(f"Source {uname} uses unsupported waveform: {ex}")
                parsed_rows.append(
                    {"name": uname, "kind": kind, "nodes": normalized_nodes, "value": value, "raw": row}
                )
                all_nodes.update(normalized_nodes)
                continue
            except LookupError as ex:
                unsupported.append(uname)
                reasons.append(f"Source {uname} has missing value: {ex}")
                parsed_rows.append(
                    {"name": uname, "kind": kind, "nodes": normalized_nodes, "value": value, "raw": row}
                )
                all_nodes.update(normalized_nodes)
                continue
            except (TypeError, ValueError) as ex:
                issues.append(
                    _issue(
                        "invalid_source_waveform",
                        f"Source {uname} waveform is invalid: {ex}",
                        category="parse",
                        component=uname,
                        row=index,
                    )
                )
                continue
            parsed_rows.append(
                {
                    "name": uname,
                    "kind": kind,
                    "nodes": normalized_nodes,
                    "value": value,
                    "waveform": waveform,
                    "raw": row,
                }
            )
            all_nodes.update(normalized_nodes)
            continue
        # Linear numeric element: R, C, L, E.
        if value is None or (isinstance(value, str) and value.strip() in ("", "?")):
            unsupported.append(uname)
            reasons.append(
                f"Component {uname} has a missing value; linear transient MNA requires numeric values."
            )
            parsed_rows.append(
                {"name": uname, "kind": kind, "nodes": normalized_nodes, "value": value, "raw": row}
            )
            all_nodes.update(normalized_nodes)
            continue
        if isinstance(value, complex) or isinstance(value, bool):
            issues.append(
                _issue(
                    "invalid_value",
                    f"Component {uname} has an invalid value: complex/boolean value is not allowed.",
                    category="parse",
                    component=uname,
                    row=index,
                )
            )
            continue
        if isinstance(value, float) and not math.isfinite(value):
            issues.append(
                _issue(
                    "invalid_value",
                    f"Component {uname} has a non-finite value {value!r}.",
                    category="parse",
                    component=uname,
                    row=index,
                )
            )
            continue
        if isinstance(value, str) and value.strip().lower() in (
            "nan",
            "+nan",
            "-nan",
            "inf",
            "+inf",
            "-inf",
            "infinity",
            "+infinity",
            "-infinity",
        ):
            issues.append(
                _issue(
                    "invalid_value",
                    f"Component {uname} has a non-finite value {value!r}.",
                    category="parse",
                    component=uname,
                    row=index,
                )
            )
            continue
        try:
            number = _parse_number(value, name=f"{uname} value")
        except ValueError as ex:
            issues.append(
                _issue(
                    "invalid_value",
                    f"Component {uname} has an invalid numeric value: {ex}",
                    category="parse",
                    component=uname,
                    row=index,
                )
            )
            continue
        if kind == "R" and number < 0:
            unsupported.append(uname)
            reasons.append(f"Resistor {uname} has negative resistance {number:g} ohm.")
        elif kind in ("C", "L") and number <= 0:
            unsupported.append(uname)
            reasons.append(f"Component {uname} requires a positive value (got {value!r}).")
        parsed_rows.append(
            {
                "name": uname,
                "kind": kind,
                "nodes": normalized_nodes,
                "value": number,
                "raw": row,
            }
        )
        all_nodes.update(normalized_nodes)
    if issues:
        return parsed_rows, "invalid", issues, sorted(set(unsupported)), reasons, all_nodes
    if not parsed_rows:
        issue = _issue("empty_circuit", "Netlist has no components for transient MNA.", category="parse")
        return [], "invalid", [issue], [], ["empty netlist"], all_nodes
    if len(parsed_rows) > 45:
        issue = _issue(
            "too_many_components",
            "Use 1-45 components for transient linear MNA.",
            category="parse",
        )
        return [], "invalid", [issue], [], ["rows exceed the parser limit"], all_nodes
    if GROUND not in all_nodes:
        issue = _issue(
            "missing_ground",
            "Circuit must include ground node '0'.",
            category="parse",
        )
        return [], "invalid", [issue], [], ["missing ground"], all_nodes
    if unsupported:
        return parsed_rows, "unsupported", [], sorted(set(unsupported)), reasons, all_nodes
    return parsed_rows, "ok", [], [], [], all_nodes


def _parse_input(net="", rows=None):
    if rows is not None:
        if isinstance(rows, (str, bytes, dict)):
            issue = _issue(
                "invalid_rows",
                "rows must be an iterable of (name, nodes, value) triples.",
                category="parse",
            )
            return None, _base_result(
                status="invalid",
                issues=[issue],
                errors=[issue],
                warnings=[issue["message"]],
                reasons=[issue["message"]],
            )
        try:
            raw_rows = list(rows)
        except TypeError:
            issue = _issue(
                "invalid_rows",
                "rows must be an iterable of (name, nodes, value) triples.",
                category="parse",
            )
            return None, _base_result(
                status="invalid",
                issues=[issue],
                errors=[issue],
                warnings=[issue["message"]],
                reasons=[issue["message"]],
            )
    else:
        if isinstance(net, (list, tuple)):
            lines = [str(line) for line in net]
        else:
            lines = ("" if net is None else str(net)).splitlines()
        raw_rows = []
        for line_number, line in enumerate(lines):
            stripped = line.strip()
            if not stripped or stripped.startswith("*"):
                continue
            tokens = stripped.replace("µ", "u").replace("μ", "u").split()
            name = tokens[0]
            if not COMPONENT_RE.fullmatch(name):
                issue = _issue(
                    "invalid_component_id",
                    f"Line {line_number + 1} has invalid component id {name!r}.",
                    category="parse",
                )
                return None, _base_result(
                    status="invalid",
                    issues=[issue],
                    errors=[issue],
                    warnings=[issue["message"]],
                    reasons=[issue["message"]],
                )
            kind = name[0].upper()
            expected = PIN_COUNTS.get(kind)
            if expected is None:
                raw_rows.append((name, [], " ".join(tokens[1:])))
                continue
            if len(tokens) < 1 + expected + 1:
                raw_rows.append((name, tokens[1:], ""))
                continue
            nodes = tokens[1 : 1 + expected]
            rest = tokens[1 + expected :]
            if kind in ("V", "I"):
                value = " ".join(rest)
            else:
                value = " ".join(rest) if len(rest) > 1 else rest[0]
            raw_rows.append((name, nodes, value))
        if not raw_rows:
            issue = _issue("empty_circuit", "Netlist has no components for transient MNA.", category="parse")
            return None, _base_result(
                status="invalid",
                issues=[issue],
                errors=[issue],
                warnings=[issue["message"]],
                reasons=[issue["message"]],
            )
    parsed_rows, classification, issues, unsupported, reasons, all_nodes = _validate_transient_rows(raw_rows)
    if classification == "invalid":
        return None, _base_result(
            status="invalid",
            supported=False,
            issues=issues,
            errors=[i for i in issues if i.get("severity") == "error"],
            warnings=[i["message"] for i in issues],
            reasons=list(reasons) or [i["message"] for i in issues],
        )
    if classification == "unsupported":
        return None, _base_result(
            status="unsupported",
            supported=False,
            unsupported_components=unsupported,
            reasons=reasons,
            warnings=list(reasons),
            notes=[
                "Nonlinear/unsupported devices or source functions are never linearized; "
                "use ngspice for those circuits."
            ],
        )

    class _Context:
        pass

    ctx = _Context()
    ctx.parsed_rows = parsed_rows
    ctx.all_nodes = set(all_nodes) | {GROUND}
    ctx.nodes = sorted(n for n in ctx.all_nodes if n != GROUND)
    ctx.node_index = {n: i for i, n in enumerate(ctx.nodes)}
    ctx.n_nodes = len(ctx.nodes)
    ctx.elements = []
    ctx.by_name = {}
    ctx.waveforms = {}
    branch_names = []
    branch_meta = []
    caps = []
    inductors = []
    resistors = []
    sources = []
    controlled = []
    zero_links = []
    for row in parsed_rows:
        name = row["name"]
        kind = row["kind"]
        nodes = row["nodes"]
        element = {
            "name": name,
            "kind": kind,
            "nodes": nodes,
            "value": row.get("value"),
            "raw": row.get("raw"),
        }
        if kind == "R":
            number = float(row["value"])
            if number == 0.0:
                element["kind"] = "R0"
                zero_links.append(name)
                branch_names.append(name)
                branch_meta.append(element)
            else:
                element["conductance"] = 1.0 / number
                resistors.append(name)
        elif kind == "C":
            element["capacitance"] = float(row["value"])
            element["state_index"] = len(caps)
            caps.append(name)
        elif kind == "L":
            element["inductance"] = float(row["value"])
            element["state_index"] = len(inductors)
            inductors.append(name)
            branch_names.append(name)
            branch_meta.append(element)
        elif kind == "V":
            element["waveform"] = row["waveform"]
            ctx.waveforms[name] = row["waveform"]
            sources.append(name)
            branch_names.append(name)
            branch_meta.append(element)
        elif kind == "I":
            element["waveform"] = row["waveform"]
            ctx.waveforms[name] = row["waveform"]
            sources.append(name)
        elif kind == "E":
            element["gain"] = float(row["value"])
            element["out"] = nodes[0]
            element["ref"] = nodes[1]
            element["plus"] = nodes[2]
            element["minus"] = nodes[3]
            controlled.append(name)
            branch_names.append(name)
            branch_meta.append(element)
        ctx.elements.append(element)
        ctx.by_name[name] = element
    ctx.branch_names = branch_names
    ctx.branch_index = {name: i for i, name in enumerate(branch_names)}
    ctx.caps = caps
    ctx.inductors = inductors
    ctx.resistors = resistors
    ctx.sources = sources
    ctx.controlled = controlled
    ctx.zero_links = zero_links
    ctx.n_branches = len(branch_names)
    ctx.n_unknowns = ctx.n_nodes + ctx.n_branches
    ctx.cap_index = {name: i for i, name in enumerate(caps)}
    ctx.inductor_index = {name: i for i, name in enumerate(inductors)}
    ctx.component_counts = {
        "R": len(resistors),
        "C": len(caps),
        "L": len(inductors),
        "V": sum(1 for r in parsed_rows if r["kind"] == "V"),
        "I": sum(1 for r in parsed_rows if r["kind"] == "I"),
        "E": len(controlled),
        "R0": len(zero_links),
    }
    ctx.circuit_summary = {
        "node_count": ctx.n_nodes,
        "component_counts": dict(ctx.component_counts),
        "resistors": list(resistors),
        "capacitors": list(caps),
        "inductors": list(inductors),
        "voltage_sources": [n for n in sources if ctx.by_name[n]["kind"] == "V"],
        "current_sources": [n for n in sources if ctx.by_name[n]["kind"] == "I"],
        "controlled_sources": list(controlled),
        "zero_ohm_links": list(zero_links),
        "unknown_count": ctx.n_unknowns,
    }
    ctx.source_waveforms = {name: waveform.to_dict() for name, waveform in ctx.waveforms.items()}
    return ctx, None


def _idx(ctx, node):
    if node == GROUND:
        return None
    return ctx.node_index.get(node)


def _waveform_jump_times(waveform, t_stop, limit=64):
    """Times where a source waveform has an instantaneous value jump."""
    p = waveform.params
    kind = waveform.kind
    jumps = []
    if kind == "step":
        if p.get("rise", 0.0) <= 0.0 and abs(p["final"] - p["initial"]) > 1e-15:
            if 0.0 <= p["delay"] <= t_stop:
                jumps.append(float(p["delay"]))
    elif kind == "pulse":
        v1, v2 = p["initial"], p["final"]
        if abs(v2 - v1) > 1e-15:
            delay, rise, fall = p["delay"], p["rise"], p["fall"]
            width, period = p["width"], p["period"]
            candidates = []
            if rise <= 0.0:
                candidates.append(delay)
            if fall <= 0.0 and math.isfinite(width):
                candidates.append(delay + rise + width)
            if period is not None and period > 0.0 and math.isfinite(period):
                cycles = min(limit, int(math.ceil((t_stop - delay) / period)) + 1)
                for cycle in range(max(0, cycles)):
                    base = delay + cycle * period
                    for candidate in candidates:
                        shifted = base + (candidate - delay)
                        if 0.0 <= shifted <= t_stop:
                            jumps.append(float(shifted))
            else:
                for candidate in candidates:
                    if 0.0 <= candidate <= t_stop:
                        jumps.append(float(candidate))
    return sorted(set(jumps))[:limit]


def _detect_impulsive_state_conflicts(ctx, t_stop):
    """Reject ideal-source discontinuities that would violate state continuity."""
    # Union-find over ideal voltage constraints (independent V and zero-ohm R).
    parent = {node: node for node in ctx.all_nodes}

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for element in ctx.elements:
        if element["kind"] in ("V", "R0"):
            a, b = element["nodes"][0], element["nodes"][1]
            union(a, b)
    component_jump = {}
    for element in ctx.elements:
        if element["kind"] != "V":
            continue
        jumps = _waveform_jump_times(element["waveform"], t_stop)
        if not jumps:
            continue
        root = find(element["nodes"][0])
        component_jump.setdefault(root, []).extend(jumps)
    issues = []
    for element in ctx.elements:
        if element["kind"] != "C":
            continue
        p, q = element["nodes"]
        root = find(p)
        if find(q) != root:
            continue
        jumps = sorted(set(component_jump.get(root, [])))
        if jumps:
            issues.append(
                _issue(
                    "ideal_source_capacitor_conflict",
                    f"Capacitor {element['name']} is connected across ideal voltage "
                    f"constraint(s) with an instantaneous jump at t={jumps[0]:g} s; "
                    "this would require impulsive capacitor current and a voltage "
                    "discontinuity. Add series resistance or a finite rise time.",
                    category="transient_topology",
                    component=element["name"],
                    jump_time_s=jumps[0],
                )
            )
    return issues


def _stamp_admittance(matrix, ip, inode, admittance):
    if ip is not None:
        matrix[ip, ip] += admittance
    if inode is not None:
        matrix[inode, inode] += admittance
    if ip is not None and inode is not None:
        matrix[ip, inode] -= admittance
        matrix[inode, ip] -= admittance


def _solve_real_system(matrix, rhs, *, relative_tolerance=1e-8):
    n = matrix.shape[0]
    if n == 0:
        return {
            "status": "solved",
            "x": np.zeros(0),
            "rank": 0,
            "augmented_rank": 0,
            "residual_norm": 0.0,
            "relative_residual": 0.0,
        }
    if not (np.all(np.isfinite(matrix)) and np.all(np.isfinite(rhs))):
        return {"status": "numerical_error", "reason": "non-finite matrix or right-hand side"}
    try:
        sv = np.linalg.svd(matrix, compute_uv=False)
    except np.linalg.LinAlgError as ex:
        return {"status": "numerical_error", "reason": f"SVD failed: {ex}"}
    largest = float(sv[0]) if len(sv) else 0.0
    smallest = float(sv[-1]) if len(sv) else 0.0
    tolerance = max(matrix.shape) * np.finfo(float).eps * largest if largest > 0 else 0.0
    rank = int(np.sum(sv > tolerance)) if largest > 0 else 0
    try:
        if rank == n:
            x = np.linalg.solve(matrix, rhs)
        else:
            x = np.linalg.lstsq(matrix, rhs, rcond=None)[0]
    except np.linalg.LinAlgError as ex:
        return {"status": "numerical_error", "reason": f"linear solve failed: {ex}"}
    if not np.all(np.isfinite(x)):
        return {"status": "numerical_error", "reason": "solved values are non-finite"}
    residual = rhs - matrix @ x
    residual_norm = float(np.linalg.norm(residual))
    scale = max(
        float(np.linalg.norm(rhs)),
        float(np.linalg.norm(matrix, 2)) * max(1.0, float(np.linalg.norm(x))),
        1e-300,
    )
    relative = residual_norm / scale
    try:
        augmented = np.hstack([matrix, rhs.reshape(-1, 1)])
        sv_aug = np.linalg.svd(augmented, compute_uv=False)
        largest_aug = float(sv_aug[0]) if len(sv_aug) else 0.0
        tol_aug = max(augmented.shape) * np.finfo(float).eps * largest_aug if largest_aug > 0 else 0.0
        augmented_rank = int(np.sum(sv_aug > tol_aug)) if largest_aug > 0 else 0
    except np.linalg.LinAlgError:
        augmented_rank = None
    consistent = relative <= relative_tolerance
    if rank < n:
        status = "inconsistent" if not consistent else "underdetermined"
    else:
        status = "solved" if consistent else "numerical_error"
    return {
        "status": status,
        "x": x,
        "rank": rank,
        "augmented_rank": augmented_rank,
        "residual_norm": residual_norm,
        "relative_residual": relative,
        "singular_values": [largest, smallest],
        "condition_number": (largest / smallest) if smallest > 0 and largest > 0 else None,
    }


def _source_initial_values(ctx):
    return {
        name: waveform.initial_value()
        for name, waveform in ctx.waveforms.items()
    }


def _accept_underdetermined_initial(solved, matrix, rhs, node_count):
    """Allow consistent rank deficiency only when all node voltages are unique.

    Redundant ideal constraints (for example a capacitor directly across a
    finite-rise voltage source during initial-condition checking) can make
    auxiliary branch currents non-unique while node voltages are still fully
    determined.  A floating node makes the node-voltage nullspace nonzero and
    remains underdetermined.
    """
    if solved.get("status") != "underdetermined":
        return solved
    try:
        _u, _sv, vh = np.linalg.svd(matrix, full_matrices=True)
    except np.linalg.LinAlgError as ex:
        return {**solved, "status": "numerical_error", "reason": f"SVD failed: {ex}"}
    rank = int(solved.get("rank", 0))
    null_basis = vh[rank:]
    if null_basis.size and node_count > 0:
        if float(np.max(np.abs(null_basis[:, :node_count]))) > 1e-8:
            return solved
    try:
        x = np.linalg.lstsq(matrix, rhs, rcond=None)[0]
    except np.linalg.LinAlgError as ex:
        return {**solved, "status": "numerical_error", "reason": f"linear solve failed: {ex}"}
    updated = dict(solved)
    updated["status"] = "solved"
    updated["x"] = x
    updated["auxiliary_currents_nonunique"] = True
    return updated


def _build_algebraic_initial_matrix(ctx, source_values, cap_voltages, inductor_currents, node_constraints, *, dc_mode=False):
    """Build/select the real MNA system for initialization.

    In ``dc_mode`` capacitors are open and inductors are 0 V branches.  In
    constrained mode capacitors are voltage constraints at their state values,
    inductors are fixed current sources, and optional node voltage constraints
    are applied.
    """
    if dc_mode:
        branch_names = list(ctx.branch_names)
    else:
        branch_names = [
            name for name in ctx.branch_names if ctx.by_name[name]["kind"] != "L"
        ]
    branch_index = {name: k for k, name in enumerate(branch_names)}
    if not dc_mode:
        for name in ctx.caps:
            key = f"__IC_{name}"
            branch_index[key] = len(branch_names)
            branch_names.append(key)
    if node_constraints:
        node_constraint_items = [
            (node, value)
            for node, value in sorted(node_constraints.items())
            if node != GROUND
        ]
    else:
        node_constraint_items = []
    for node, _value in node_constraint_items:
        key = f"__NODE_{node}"
        branch_index[key] = len(branch_names)
        branch_names.append(key)
    n = ctx.n_nodes + len(branch_names)
    matrix = np.zeros((n, n), dtype=float)
    rhs = np.zeros(n, dtype=float)
    # Passive resistors.
    for name in ctx.resistors:
        element = ctx.by_name[name]
        p, q = element["nodes"]
        _stamp_admittance(matrix, _idx(ctx, p), _idx(ctx, q), element["conductance"])
    # Independent current sources.
    for name in ctx.sources:
        element = ctx.by_name[name]
        if element["kind"] != "I":
            continue
        p, q = element["nodes"]
        current = source_values[name]
        ip, inode = _idx(ctx, p), _idx(ctx, q)
        if ip is not None:
            rhs[ip] -= current
        if inode is not None:
            rhs[inode] += current
    # Normal branch elements.
    for name in ctx.branch_names:
        element = ctx.by_name[name]
        if name not in branch_index:
            # Non-DC constrained initial solve: inductors carry fixed state
            # currents, represented as current sources in the nodal equations.
            if element["kind"] == "L" and not dc_mode:
                p, q = element["nodes"]
                current = inductor_currents[ctx.inductor_index[name]]
                ip, inode = _idx(ctx, p), _idx(ctx, q)
                if ip is not None:
                    rhs[ip] -= current
                if inode is not None:
                    rhs[inode] += current
            continue
        k = branch_index[name]
        row = ctx.n_nodes + k
        if element["kind"] in ("R0", "V", "L"):
            p, q = element["nodes"]
            ip, inode = _idx(ctx, p), _idx(ctx, q)
            if ip is not None:
                matrix[ip, row] += 1.0
                matrix[row, ip] += 1.0
            if inode is not None:
                matrix[inode, row] -= 1.0
                matrix[row, inode] -= 1.0
            if element["kind"] == "V":
                rhs[row] = source_values[name]
            else:
                rhs[row] = 0.0
        elif element["kind"] == "E":
            out, ref = element["out"], element["ref"]
            plus, minus = element["plus"], element["minus"]
            io, ir = _idx(ctx, out), _idx(ctx, ref)
            if io is not None:
                matrix[io, row] += 1.0
                matrix[row, io] += 1.0
            if ir is not None:
                matrix[ir, row] -= 1.0
                matrix[row, ir] -= 1.0
            gain = element["gain"]
            for node, coeff in ((plus, -gain), (minus, gain)):
                ni = _idx(ctx, node)
                if ni is not None:
                    matrix[row, ni] += coeff
            rhs[row] = 0.0
    if not dc_mode:
        # Capacitors as voltage constraints at initial state.
        for k, name in enumerate(ctx.caps):
            element = ctx.by_name[name]
            p, q = element["nodes"]
            row = ctx.n_nodes + branch_index[f"__IC_{name}"]
            ip, inode = _idx(ctx, p), _idx(ctx, q)
            if ip is not None:
                matrix[ip, row] += 1.0
                matrix[row, ip] += 1.0
            if inode is not None:
                matrix[inode, row] -= 1.0
                matrix[row, inode] -= 1.0
            rhs[row] = float(cap_voltages[k])
    # Optional node voltage constraints (ideal source to ground).
    for node, value in node_constraint_items:
        row = ctx.n_nodes + branch_index[f"__NODE_{node}"]
        ni = _idx(ctx, node)
        matrix[ni, row] += 1.0
        matrix[row, ni] += 1.0
        rhs[row] = float(value)
    return matrix, rhs, branch_names, branch_index


def _element_currents_from_solution(ctx, node_voltages, branch_currents, cap_currents=None, source_values=None):
    currents = {}
    cap_currents = cap_currents or {}
    source_values = source_values or {}
    for element in ctx.elements:
        name = element["name"]
        kind = element["kind"]
        p, q = element["nodes"][0], element["nodes"][1]
        vp, vn = node_voltages.get(p, 0.0), node_voltages.get(q, 0.0)
        if kind == "R":
            current = (vp - vn) * element["conductance"]
        elif kind == "R0":
            current = branch_currents.get(name, 0.0)
        elif kind == "C":
            current = cap_currents.get(name, 0.0)
        elif kind == "L":
            current = branch_currents.get(name, 0.0)
        elif kind in ("V", "E"):
            current = branch_currents.get(name, 0.0)
        elif kind == "I":
            current = source_values.get(name, 0.0)
        else:
            current = 0.0
        currents[name] = float(current)
    return currents


def _analyze_initial_solution(ctx, x, branch_names, branch_index, source_values, *, cap_current_mode=False, fixed_inductor_currents=None):
    node_voltages = {GROUND: 0.0}
    for node, i in ctx.node_index.items():
        node_voltages[node] = float(x[i])
    branch_currents = {}
    for name in ctx.branch_names:
        if name in branch_index:
            branch_currents[name] = float(x[ctx.n_nodes + branch_index[name]])
    cap_voltages = []
    cap_currents = {}
    for k, name in enumerate(ctx.caps):
        element = ctx.by_name[name]
        p, q = element["nodes"]
        cap_voltages.append(node_voltages[p] - node_voltages[q])
        if cap_current_mode:
            key = f"__IC_{name}"
            cap_currents[name] = float(x[ctx.n_nodes + branch_index[key]]) if key in branch_index else 0.0
        else:
            cap_currents[name] = 0.0
    inductor_currents = []
    inductor_voltages = []
    for name in ctx.inductors:
        element = ctx.by_name[name]
        p, q = element["nodes"]
        if fixed_inductor_currents is not None and name in fixed_inductor_currents:
            current = float(fixed_inductor_currents[name])
        else:
            current = branch_currents.get(name, 0.0)
        inductor_currents.append(current)
        inductor_voltages.append(node_voltages[p] - node_voltages[q])
        branch_currents[name] = current
    # For initial algebraic mode branch currents contain C constraint currents
    # in addition to V/E/R0/L; keep them in element currents too if needed.
    currents = _element_currents_from_solution(
        ctx,
        node_voltages,
        branch_currents,
        cap_currents=cap_currents,
        source_values=source_values,
    )
    return {
        "node_voltages": node_voltages,
        "branch_currents": branch_currents,
        "element_currents": currents,
        "cap_voltages": np.asarray(cap_voltages, dtype=float),
        "cap_currents": np.asarray([cap_currents[name] for name in ctx.caps], dtype=float),
        "inductor_currents": np.asarray(inductor_currents, dtype=float),
        "inductor_voltages": np.asarray(inductor_voltages, dtype=float),
        "branch_vector": np.asarray([branch_currents.get(n, 0.0) for n in ctx.branch_names], dtype=float),
    }


def _compute_power_and_residuals(ctx, node_voltages, element_currents, extra_voltages=None, extra_currents=None, method_info=None):
    def get_v(node):
        return node_voltages.get(node, 0.0)

    powers = {}
    kcl = {node: 0.0 for node in sorted(ctx.all_nodes)}
    total = 0.0
    for element in ctx.elements:
        name = element["name"]
        nodes = element["nodes"]
        p, q = nodes[0], nodes[1]
        current = element_currents[name]
        voltage = get_v(p) - get_v(q)
        power = voltage * current
        powers[name] = float(power)
        total += power
        kcl[p] = kcl.get(p, 0.0) + current
        kcl[q] = kcl.get(q, 0.0) - current
    kcl_max = max((abs(v) for v in kcl.values()), default=0.0)
    kvl_residuals = {}
    if method_info is not None:
        for name, expected_voltage in method_info.get("branch_expected_voltages", {}).items():
            element = ctx.by_name[name]
            p, q = element["nodes"][0], element["nodes"][1]
            kvl_residuals[name] = (get_v(p) - get_v(q)) - expected_voltage
        kvl_max = max((abs(v) for v in kvl_residuals.values()), default=0.0)
    else:
        kvl_max = None
    stored = 0.0
    for name in ctx.caps:
        element = ctx.by_name[name]
        c = element["capacitance"]
        p, q = element["nodes"]
        vc = get_v(p) - get_v(q)
        stored += 0.5 * c * vc * vc
    for name in ctx.inductors:
        element = ctx.by_name[name]
        lval = element["inductance"]
        current = element_currents[name]
        stored += 0.5 * lval * current * current
    return {
        "powers": powers,
        "total_power": float(total),
        "stored_energy": float(stored),
        "kcl_residuals": kcl,
        "kcl_max": float(kcl_max),
        "kvl_max": float(kvl_max) if kvl_max is not None else None,
        "kvl_residuals": kvl_residuals,
    }


def _parse_initial_conditions(ctx, initial_conditions):
    node_constraints = {}
    cap_overrides = {}
    inductor_overrides = {}
    warnings = []
    if initial_conditions is None:
        return {
            "nodes": node_constraints,
            "capacitors": cap_overrides,
            "inductors": inductor_overrides,
            "raw": {},
            "warnings": warnings,
        }, None
    if not isinstance(initial_conditions, dict):
        issue = _issue(
            "invalid_initial_conditions",
            "initial_conditions must be a mapping.",
            category="initial_conditions",
        )
        return None, [issue]
    sections = {"nodes", "node_voltages", "capacitors", "capacitor_voltages", "inductors", "inductor_currents"}
    if any(key in initial_conditions for key in sections):
        def take(keys):
            merged = {}
            for key in keys:
                value = initial_conditions.get(key)
                if value is None:
                    continue
                if not isinstance(value, dict):
                    raise ValueError(f"initial_conditions[{key!r}] must be a mapping")
                merged.update(value)
            return merged

        try:
            node_items = take(("nodes", "node_voltages"))
            cap_items = take(("capacitors", "capacitor_voltages"))
            ind_items = take(("inductors", "inductor_currents"))
        except ValueError as ex:
            issue = _issue("invalid_initial_conditions", str(ex), category="initial_conditions")
            return None, [issue]
        extra = set(initial_conditions) - sections
        if extra:
            issue = _issue(
                "invalid_initial_conditions",
                f"Unknown initial_conditions section(s): {sorted(extra)}.",
                category="initial_conditions",
            )
            return None, [issue]
    else:
        node_items = {}
        cap_items = {}
        ind_items = {}
        for raw_key, value in initial_conditions.items():
            key = str(raw_key).strip()
            upper = key.upper()
            if upper in ctx.cap_index:
                cap_items[upper] = value
            elif upper in ctx.inductor_index:
                ind_items[upper] = value
            elif key.lower() in ctx.all_nodes:
                node_items[key.lower()] = value
            else:
                issue = _issue(
                    "invalid_initial_conditions",
                    f"Unknown initial condition target {raw_key!r} (not a node, capacitor or inductor).",
                    category="initial_conditions",
                )
                return None, [issue]
    try:
        for raw_node, value in node_items.items():
            node = str(raw_node).strip().lower()
            if node not in ctx.all_nodes:
                raise ValueError(f"unknown node {raw_node!r} in initial_conditions")
            number = _parse_number(value, name=f"initial node voltage {raw_node!r}")
            if node == GROUND:
                if abs(number) > 1e-15:
                    raise ValueError("ground node initial voltage must be zero")
                continue
            node_constraints[node] = number
        for raw_name, value in cap_items.items():
            name = str(raw_name).strip().upper()
            if name not in ctx.cap_index:
                raise ValueError(f"unknown capacitor {raw_name!r} in initial_conditions")
            cap_overrides[name] = _parse_number(value, name=f"initial capacitor voltage {raw_name!r}")
        for raw_name, value in ind_items.items():
            name = str(raw_name).strip().upper()
            if name not in ctx.inductor_index:
                raise ValueError(f"unknown inductor {raw_name!r} in initial_conditions")
            inductor_overrides[name] = _parse_number(value, name=f"initial inductor current {raw_name!r}")
    except ValueError as ex:
        issue = _issue("invalid_initial_conditions", str(ex), category="initial_conditions")
        return None, [issue]
    return {
        "nodes": node_constraints,
        "capacitors": cap_overrides,
        "inductors": inductor_overrides,
        "raw": dict(initial_conditions),
        "warnings": warnings,
    }, None


def _prepare_initial_state(ctx, initialization, initial_conditions_spec, source_values):
    initialization = str(initialization or "dc").strip().lower()
    if initialization in ("dc", "dc_operating_point", "operating_point"):
        initialization = "dc"
    elif initialization in ("zero", "zeros", "uic_zero"):
        initialization = "zero"
    elif initialization in ("ic", "uic", "initial_conditions"):
        initialization = "ic"
    else:
        issue = _issue(
            "invalid_initialization",
            "initialization must be 'dc', 'ic' or 'zero'.",
            category="initial_conditions",
        )
        return None, None, [issue]
    # Parse IC spec can happen outside; here spec dict.
    if initialization == "dc":
        matrix, rhs, branch_names, branch_index = _build_algebraic_initial_matrix(
            ctx,
            source_values,
            np.zeros(len(ctx.caps)),
            np.zeros(len(ctx.inductors)),
            {},
            dc_mode=True,
        )
        solved = _accept_underdetermined_initial(
            _solve_real_system(matrix, rhs), matrix, rhs, ctx.n_nodes
        )
        if solved["status"] != "solved":
            issue = _issue(
                "inconsistent_initial_dc" if solved["status"] == "inconsistent" else "singular_initial_dc",
                f"DC operating-point initialization failed ({solved['status']}): "
                + str(solved.get("reason", f"rank {solved.get('rank')}")),
                category="initial_conditions",
                status=solved["status"],
            )
            return None, None, [issue]
        dc_auxiliary_nonunique = bool(solved.get("auxiliary_currents_nonunique"))
        dc_state = _analyze_initial_solution(
            ctx, solved["x"], branch_names, branch_index, source_values, cap_current_mode=False
        )
        cap_values = {name: dc_state["cap_voltages"][k] for k, name in enumerate(ctx.caps)}
        ind_values = {name: dc_state["inductor_currents"][k] for k, name in enumerate(ctx.inductors)}
        for name, value in initial_conditions_spec["capacitors"].items():
            cap_values[name] = value
        for name, value in initial_conditions_spec["inductors"].items():
            ind_values[name] = value
    else:
        dc_auxiliary_nonunique = False
        cap_values = {name: 0.0 for name in ctx.caps}
        ind_values = {name: 0.0 for name in ctx.inductors}
        for name, value in initial_conditions_spec["capacitors"].items():
            cap_values[name] = value
        for name, value in initial_conditions_spec["inductors"].items():
            ind_values[name] = value
    # When a node initial voltage is supplied for both terminals of a
    # capacitor (ground counts as 0 V), derive that capacitor's state from the
    # node voltage constraints unless an explicit capacitor override exists.
    # This makes the common ``initial_conditions={"out": 1.0}`` form for a
    # capacitor to ground work without introducing a hidden conflict.
    for name in ctx.caps:
        if name in initial_conditions_spec["capacitors"]:
            continue
        element = ctx.by_name[name]
        p, q = element["nodes"]
        node_values = initial_conditions_spec["nodes"]
        vp = 0.0 if p == GROUND else node_values.get(p)
        vq = 0.0 if q == GROUND else node_values.get(q)
        if vp is not None and vq is not None:
            cap_values[name] = float(vp) - float(vq)
    cap_array = np.asarray([cap_values[name] for name in ctx.caps], dtype=float)
    ind_array = np.asarray([ind_values[name] for name in ctx.inductors], dtype=float)
    # Constrained initial algebraic solve enforces capacitor voltages, fixed
    # inductor currents, node ICs, source initial values and all ideal voltage
    # constraints.  Conflicts are reported instead of returning a fake state.
    matrix, rhs, branch_names, branch_index = _build_algebraic_initial_matrix(
        ctx,
        source_values,
        cap_array,
        ind_array,
        initial_conditions_spec["nodes"],
        dc_mode=False,
    )
    solved = _accept_underdetermined_initial(
        _solve_real_system(matrix, rhs), matrix, rhs, ctx.n_nodes
    )
    if solved["status"] != "solved":
        issue = _issue(
            "inconsistent_initial_conditions"
            if solved["status"] == "inconsistent"
            else "singular_initial_conditions",
            "Initial conditions are incompatible with ideal source/topology constraints "
            f"({solved['status']}, rank {solved.get('rank')}/{ctx.n_unknowns + len(ctx.caps) + len(initial_conditions_spec['nodes'])}).",
            category="initial_conditions",
            status=solved["status"],
            residual_norm=solved.get("residual_norm"),
            relative_residual=solved.get("relative_residual"),
        )
        return None, None, [issue]
    state = _analyze_initial_solution(
        ctx,
        solved["x"],
        branch_names,
        branch_index,
        source_values,
        cap_current_mode=True,
        fixed_inductor_currents=ind_values,
    )
    state["initialization"] = initialization
    state["initialization_matrix_rank"] = solved.get("rank")
    state["initialization_relative_residual"] = solved.get("relative_residual")
    state["auxiliary_currents_nonunique"] = bool(
        dc_auxiliary_nonunique or solved.get("auxiliary_currents_nonunique")
    )
    return state, initialization, []


def _method_name(method):
    key = str(method or "trapezoidal").strip().lower().replace("-", "_")
    if key in ("be", "backward_euler", "backwardeuler", "euler", "implicit_euler"):
        return "backward_euler"
    if key in ("trap", "trapezoidal", "trapezoid", "cn", "crank_nicolson"):
        return "trapezoidal"
    return None


def _assemble_step_matrix(ctx, h, method, *, force_be=False):
    n = ctx.n_unknowns
    matrix = np.zeros((n, n), dtype=float)
    for name in ctx.resistors:
        element = ctx.by_name[name]
        p, q = element["nodes"]
        _stamp_admittance(matrix, _idx(ctx, p), _idx(ctx, q), element["conductance"])
    use_method = "backward_euler" if force_be else method
    for name in ctx.caps:
        element = ctx.by_name[name]
        c = element["capacitance"]
        g_c = c / h if use_method == "backward_euler" else 2.0 * c / h
        p, q = element["nodes"]
        _stamp_admittance(matrix, _idx(ctx, p), _idx(ctx, q), g_c)
    for name in ctx.branch_names:
        element = ctx.by_name[name]
        k = ctx.branch_index[name]
        row = ctx.n_nodes + k
        kind = element["kind"]
        if kind in ("R0", "V"):
            p, q = element["nodes"]
            ip, inode = _idx(ctx, p), _idx(ctx, q)
            if ip is not None:
                matrix[ip, row] += 1.0
                matrix[row, ip] += 1.0
            if inode is not None:
                matrix[inode, row] -= 1.0
                matrix[row, inode] -= 1.0
        elif kind == "L":
            p, q = element["nodes"]
            ip, inode = _idx(ctx, p), _idx(ctx, q)
            if ip is not None:
                matrix[ip, row] += 1.0
                matrix[row, ip] += 1.0
            if inode is not None:
                matrix[inode, row] -= 1.0
                matrix[row, inode] -= 1.0
            lval = element["inductance"]
            r_l = lval / h if use_method == "backward_euler" else 2.0 * lval / h
            matrix[row, row] -= r_l
        elif kind == "E":
            out, ref = element["out"], element["ref"]
            plus, minus = element["plus"], element["minus"]
            io, ir = _idx(ctx, out), _idx(ctx, ref)
            if io is not None:
                matrix[io, row] += 1.0
                matrix[row, io] += 1.0
            if ir is not None:
                matrix[ir, row] -= 1.0
                matrix[row, ir] -= 1.0
            gain = element["gain"]
            for node, coeff in ((plus, -gain), (minus, gain)):
                ni = _idx(ctx, node)
                if ni is not None:
                    matrix[row, ni] += coeff
    return matrix


def _empty_initial_solution_for_step(ctx, state, source_values):
    # Used only for the t=0 frame if initial state lacks some keys.
    return state


def _assemble_rhs_and_history(ctx, t_end, h, method, state, source_values_prev=None):
    n = ctx.n_unknowns
    rhs = np.zeros(n, dtype=float)
    use_method = method
    # State arrays are indexed by capacitor/inductor order in ctx.
    for name in ctx.sources:
        element = ctx.by_name[name]
        value = float(element["waveform"].value(t_end))
        p, q = element["nodes"]
        ip, inode = _idx(ctx, p), _idx(ctx, q)
        if element["kind"] == "I":
            if ip is not None:
                rhs[ip] -= value
            if inode is not None:
                rhs[inode] += value
    history = {"cap_g": {}, "cap_i_eq": {}, "ind_r": {}, "ind_rhs": {}, "source_values": {}}
    for name in ctx.sources:
        history["source_values"][name] = float(ctx.by_name[name]["waveform"].value(t_end))
    for k, name in enumerate(ctx.caps):
        element = ctx.by_name[name]
        c = element["capacitance"]
        g_c = c / h if use_method == "backward_euler" else 2.0 * c / h
        v_prev = float(state["cap_voltages"][k])
        i_prev = float(state["cap_currents"][k])
        if use_method == "backward_euler":
            i_eq = g_c * v_prev
        else:
            i_eq = g_c * v_prev + i_prev
        history["cap_g"][name] = g_c
        history["cap_i_eq"][name] = i_eq
        p, q = element["nodes"]
        ip, inode = _idx(ctx, p), _idx(ctx, q)
        if ip is not None:
            rhs[ip] += i_eq
        if inode is not None:
            rhs[inode] -= i_eq
    for name in ctx.branch_names:
        element = ctx.by_name[name]
        k = ctx.branch_index[name]
        row = ctx.n_nodes + k
        if element["kind"] == "V":
            rhs[row] = float(element["waveform"].value(t_end))
        elif element["kind"] == "R0":
            rhs[row] = 0.0
        elif element["kind"] == "E":
            rhs[row] = 0.0
        elif element["kind"] == "L":
            state_index = ctx.inductor_index[name]
            lval = element["inductance"]
            i_prev = float(state["inductor_currents"][state_index])
            v_prev = float(state["inductor_voltages"][state_index])
            r_l = lval / h if use_method == "backward_euler" else 2.0 * lval / h
            history["ind_r"][name] = r_l
            if use_method == "backward_euler":
                rhs[row] = -r_l * i_prev
            else:
                rhs[row] = -r_l * i_prev - v_prev
    return rhs, history, use_method


def _solve_step(ctx, t_end, h, method, state, *, force_be=False, prepared=None):
    use_method = "backward_euler" if force_be else method
    if prepared is not None and prepared.get("method") == use_method and abs(prepared.get("h", h) - h) <= 1e-15 * max(1.0, h):
        matrix = prepared["matrix"]
    else:
        matrix = _assemble_step_matrix(ctx, h, method, force_be=force_be)
    rhs, history, use_method = _assemble_rhs_and_history(ctx, t_end, h, method if not force_be else "backward_euler", state)
    if force_be:
        history["use_method"] = "backward_euler"
    if prepared is not None and prepared.get("method") == use_method:
        matrix = prepared["matrix"]
    try:
        x = np.linalg.solve(matrix, rhs)
    except np.linalg.LinAlgError:
        solved = _solve_real_system(matrix, rhs)
        if solved["status"] != "solved":
            return {"status": "numerical_error", "reason": solved.get("reason", "singular transient step")}
        x = solved["x"]
    if not np.all(np.isfinite(x)):
        return {"status": "numerical_error", "reason": "non-finite transient step solution"}
    node_voltages = {GROUND: 0.0}
    for node, i in ctx.node_index.items():
        node_voltages[node] = float(x[i])
    branch_currents = {}
    for name in ctx.branch_names:
        branch_currents[name] = float(x[ctx.n_nodes + ctx.branch_index[name]])
    cap_voltages = np.zeros(len(ctx.caps), dtype=float)
    cap_currents = np.zeros(len(ctx.caps), dtype=float)
    for k, name in enumerate(ctx.caps):
        element = ctx.by_name[name]
        p, q = element["nodes"]
        v_new = node_voltages[p] - node_voltages[q]
        g_c = history["cap_g"][name]
        if use_method == "backward_euler":
            i_new = g_c * (v_new - float(state["cap_voltages"][k]))
        else:
            i_new = g_c * (v_new - float(state["cap_voltages"][k])) - float(state["cap_currents"][k])
        cap_voltages[k] = v_new
        cap_currents[k] = i_new
    inductor_currents = np.zeros(len(ctx.inductors), dtype=float)
    inductor_voltages = np.zeros(len(ctx.inductors), dtype=float)
    for k, name in enumerate(ctx.inductors):
        element = ctx.by_name[name]
        p, q = element["nodes"]
        inductor_currents[k] = branch_currents[name]
        inductor_voltages[k] = node_voltages[p] - node_voltages[q]
    cap_current_map = {name: float(cap_currents[k]) for k, name in enumerate(ctx.caps)}
    currents = _element_currents_from_solution(
        ctx,
        node_voltages,
        branch_currents,
        cap_currents=cap_current_map,
        source_values=history["source_values"],
    )
    # Expected voltage relations for KVL residuals.
    method_info = {"branch_expected_voltages": {}}
    for name in ctx.branch_names:
        element = ctx.by_name[name]
        kind = element["kind"]
        if kind == "V":
            method_info["branch_expected_voltages"][name] = float(history["source_values"][name])
        elif kind == "R0":
            method_info["branch_expected_voltages"][name] = 0.0
        elif kind == "E":
            plus, minus = element["plus"], element["minus"]
            method_info["branch_expected_voltages"][name] = element["gain"] * (
                node_voltages[plus] - node_voltages[minus]
            )
        elif kind == "L":
            k = ctx.inductor_index[name]
            lval = element["inductance"]
            i_prev = float(state["inductor_currents"][k])
            i_new = float(inductor_currents[k])
            if use_method == "backward_euler":
                expected = lval / h * (i_new - i_prev)
            else:
                v_prev = float(state["inductor_voltages"][k])
                expected = 2.0 * lval / h * (i_new - i_prev) - v_prev
            method_info["branch_expected_voltages"][name] = expected
    analysis = _compute_power_and_residuals(
        ctx, node_voltages, currents, method_info=method_info
    )
    return {
        "status": "solved",
        "node_voltages": node_voltages,
        "branch_currents": branch_currents,
        "element_currents": currents,
        "cap_voltages": cap_voltages,
        "cap_currents": cap_currents,
        "inductor_currents": inductor_currents,
        "inductor_voltages": inductor_voltages,
        "powers": analysis["powers"],
        "total_power": analysis["total_power"],
        "stored_energy": analysis["stored_energy"],
        "kcl_residuals": analysis["kcl_residuals"],
        "kcl_max": analysis["kcl_max"],
        "kvl_max": analysis["kvl_max"],
        "kvl_residuals": analysis["kvl_residuals"],
        "method_used": use_method,
        "source_values": history["source_values"],
    }


def _frame_from_solution(ctx, t, solution):
    return {
        "time": float(t),
        "node_voltages": {n: float(v) for n, v in solution["node_voltages"].items()},
        "element_currents": {n: float(v) for n, v in solution["element_currents"].items()},
        "powers": {n: float(v) for n, v in solution["powers"].items()},
        "stored_energy": float(solution["stored_energy"]),
        "total_power": float(solution["total_power"]),
        "kcl_residuals": {n: float(v) for n, v in solution["kcl_residuals"].items()},
        "kcl_max": float(solution["kcl_max"]),
        "kvl_max": float(solution["kvl_max"]) if solution["kvl_max"] is not None else 0.0,
        "cap_voltages": [float(v) for v in solution["cap_voltages"]],
        "cap_currents": [float(v) for v in solution["cap_currents"]],
        "inductor_currents": [float(v) for v in solution["inductor_currents"]],
        "inductor_voltages": [float(v) for v in solution["inductor_voltages"]],
    }


def _initial_frame(ctx, state, source_values):
    node_voltages = {n: float(v) for n, v in state["node_voltages"].items()}
    currents = {n: float(v) for n, v in state["element_currents"].items()}
    method_info = {"branch_expected_voltages": {}}
    for name in ctx.branch_names:
        element = ctx.by_name[name]
        kind = element["kind"]
        if kind == "V":
            method_info["branch_expected_voltages"][name] = float(source_values[name])
        elif kind == "R0":
            method_info["branch_expected_voltages"][name] = 0.0
        elif kind == "E":
            plus, minus = element["plus"], element["minus"]
            method_info["branch_expected_voltages"][name] = element["gain"] * (
                node_voltages[plus] - node_voltages[minus]
            )
        elif kind == "L":
            # At the initial algebraic point the inductor voltage is free; it
            # is not a KVL constraint residual until the first integration step.
            continue
    analysis = _compute_power_and_residuals(
        ctx, node_voltages, currents, method_info=method_info
    )
    solution = {
        "node_voltages": node_voltages,
        "element_currents": currents,
        "powers": analysis["powers"],
        "stored_energy": analysis["stored_energy"],
        "total_power": analysis["total_power"],
        "kcl_residuals": analysis["kcl_residuals"],
        "kcl_max": analysis["kcl_max"],
        "kvl_max": analysis["kvl_max"],
        "cap_voltages": state["cap_voltages"],
        "cap_currents": state["cap_currents"],
        "inductor_currents": state["inductor_currents"],
        "inductor_voltages": state["inductor_voltages"],
    }
    return _frame_from_solution(ctx, 0.0, solution)


def _estimate_thevenin_resistance(ctx, target_nodes, exclude_name):
    """Estimate network resistance seen across two nodes with sources zeroed."""
    p, q = target_nodes
    if p == q:
        return None
    # Build passive matrix with all capacitors open, other inductors open,
    # voltage sources and E outputs constrained with zeroed independent drive.
    branch_names = []
    branch_index = {}
    for name in ctx.branch_names:
        element = ctx.by_name[name]
        if name == exclude_name:
            continue
        if element["kind"] == "L":
            # Other inductors open for local capacitor estimate; for an
            # inductor target the target itself is excluded above and other
            # inductors are treated as open too.
            continue
        branch_names.append(name)
    branch_index = {name: k for k, name in enumerate(branch_names)}
    # Add an auxiliary test current source between p and q as a branchless
    # RHS injection.  Use tiny 1 A current.
    n = ctx.n_nodes + len(branch_names)
    if n == 0:
        return None
    matrix = np.zeros((n, n), dtype=float)
    rhs = np.zeros(n, dtype=float)
    for name in ctx.resistors:
        element = ctx.by_name[name]
        a, b = element["nodes"]
        _stamp_admittance(matrix, _idx(ctx, a), _idx(ctx, b), element["conductance"])
    for name in ctx.branch_names:
        if name not in branch_index:
            continue
        element = ctx.by_name[name]
        k = branch_index[name]
        row = ctx.n_nodes + k
        if element["kind"] in ("V", "R0"):
            a, b = element["nodes"]
            ia, ib = _idx(ctx, a), _idx(ctx, b)
            if ia is not None:
                matrix[ia, row] += 1.0
                matrix[row, ia] += 1.0
            if ib is not None:
                matrix[ib, row] -= 1.0
                matrix[row, ib] -= 1.0
            # V source is zeroed -> rhs 0; R0 also 0.
        elif element["kind"] == "E":
            out, ref = element["out"], element["ref"]
            plus, minus = element["plus"], element["minus"]
            io, ir = _idx(ctx, out), _idx(ctx, ref)
            if io is not None:
                matrix[io, row] += 1.0
                matrix[row, io] += 1.0
            if ir is not None:
                matrix[ir, row] -= 1.0
                matrix[row, ir] -= 1.0
            gain = element["gain"]
            for node, coeff in ((plus, -gain), (minus, gain)):
                ni = _idx(ctx, node)
                if ni is not None:
                    matrix[row, ni] += coeff
    ip, iq = _idx(ctx, p), _idx(ctx, q)
    if ip is not None:
        rhs[ip] -= 1.0
    if iq is not None:
        rhs[iq] += 1.0
    solved = _solve_real_system(matrix, rhs)
    if solved["status"] not in ("solved", "underdetermined"):
        return None
    x = solved["x"]
    vp = 0.0 if ip is None else float(x[ip])
    vq = 0.0 if iq is None else float(x[iq])
    resistance = abs(vp - vq)
    return resistance if math.isfinite(resistance) and resistance > 1e-15 else None


def _estimate_auto_dt(ctx, t_stop, method):
    scales = []
    for waveform in ctx.waveforms.values():
        for scale in waveform.feature_timescales():
            scales.append(scale)
    for name in ctx.caps:
        element = ctx.by_name[name]
        r_th = _estimate_thevenin_resistance(ctx, element["nodes"], name)
        if r_th is not None:
            tau = r_th * element["capacitance"]
            if tau > 0 and math.isfinite(tau):
                scales.append(tau)
    for name in ctx.inductors:
        element = ctx.by_name[name]
        r_th = _estimate_thevenin_resistance(ctx, element["nodes"], name)
        if r_th is not None:
            tau = element["inductance"] / r_th
            if tau > 0 and math.isfinite(tau):
                scales.append(tau)
    if ctx.caps and ctx.inductors:
        # Include a conservative resonance scale for LC pairs.
        l_min = min(ctx.by_name[n]["inductance"] for n in ctx.inductors)
        c_min = min(ctx.by_name[n]["capacitance"] for n in ctx.caps)
        if l_min > 0 and c_min > 0:
            scales.append(math.sqrt(l_min * c_min))
    positive_scales = sorted(v for v in scales if v > 0 and math.isfinite(v))
    if not positive_scales:
        return t_stop / 100.0 if t_stop > 0 else None, False
    # Tighter safety factor for backward Euler; source scales already include
    # one period, so scale them further for accuracy.
    smallest = positive_scales[0]
    if method == "backward_euler":
        dt = smallest / 80.0
    else:
        dt = smallest / 40.0
    return dt, False


def _validate_time_grid(times, max_points):
    values = []
    try:
        raw = list(times)
    except TypeError:
        return None, "time_points must be iterable."
    if len(raw) < 2:
        return None, "time_points must contain at least two points."
    if len(raw) > max_points:
        return None, f"time_points has {len(raw)} points, exceeding max_points={max_points}."
    for k, item in enumerate(raw):
        try:
            value = _parse_number(item, name="time point")
        except ValueError as ex:
            return None, f"time_points[{k}] invalid: {ex}"
        if k == 0 and abs(value) > 1e-15:
            return None, "time_points must start at t=0."
        if k > 0 and value <= values[-1]:
            return None, "time_points must be strictly increasing."
        values.append(value)
    return values, None


def _integrate_periods(ctx, frames):
    if len(frames) < 2:
        return {name: 0.0 for name in ctx.by_name}
    totals = {name: 0.0 for name in ctx.by_name}
    for k in range(1, len(frames)):
        h = frames[k]["time"] - frames[k - 1]["time"]
        p0 = frames[k - 1]["powers"]
        p1 = frames[k]["powers"]
        for name in totals:
            totals[name] += 0.5 * (p0.get(name, 0.0) + p1.get(name, 0.0)) * h
    return totals


def _energy_summary(ctx, frames):
    integrals = _integrate_periods(ctx, frames)
    source_names = set(ctx.sources) | set(ctx.controlled)
    resistor_names = set(ctx.resistors)
    reactive_names = set(ctx.caps) | set(ctx.inductors)
    zero_names = set(ctx.zero_links)

    def total(names):
        return float(sum(integrals.get(n, 0.0) for n in names))

    source_absorbed = total(source_names)
    source_delivered = -source_absorbed
    resistor_energy = total(resistor_names)
    zero_energy = total(zero_names)
    reactive_integral = total(reactive_names)
    stored_initial = float(frames[0]["stored_energy"]) if frames else 0.0
    stored_final = float(frames[-1]["stored_energy"]) if frames else 0.0
    stored_change = stored_final - stored_initial
    # Balance: delivered sources + absorbed reactive? total absorbed sums zero.
    balance_residual = source_delivered - resistor_energy - zero_energy - stored_change
    scale = max(
        abs(source_delivered),
        abs(resistor_energy) + abs(stored_change) + abs(zero_energy),
        1e-30,
    )
    return {
        "source_absorbed_energy_j": float(source_absorbed),
        "source_delivered_energy_j": float(source_delivered),
        "resistor_energy_j": float(resistor_energy),
        "zero_link_energy_j": float(zero_energy),
        "reactive_absorbed_integral_j": float(reactive_integral),
        "stored_energy_initial_j": float(stored_initial),
        "stored_energy_final_j": float(stored_final),
        "stored_energy_change_j": float(stored_change),
        "energy_balance_residual_j": float(balance_residual),
        "energy_balance_relative_error": float(abs(balance_residual) / scale),
        "energy_conservation_relative_error": float(abs(balance_residual) / scale),
        "power_integrals_by_element_j": {k: float(v) for k, v in integrals.items()},
    }


def _output_specification(ctx, output):
    if output is None:
        return None, None
    if isinstance(output, str):
        plus, minus = output.strip().lower(), GROUND
    elif isinstance(output, dict):
        plus = str(output.get("plus", output.get("node", ""))).strip().lower()
        minus = str(output.get("minus", output.get("reference", GROUND))).strip().lower()
    elif isinstance(output, (list, tuple)) and len(output) == 2:
        plus, minus = str(output[0]).strip().lower(), str(output[1]).strip().lower()
    else:
        return None, f"invalid output specification {output!r}"
    if not plus or plus not in ctx.all_nodes:
        return None, f"output node {plus!r} is not present in the netlist"
    if minus not in ctx.all_nodes:
        return None, f"output reference node {minus!r} is not present in the netlist"
    return {"plus": plus, "minus": minus}, None


def _build_result_from_frames(ctx, frames, initial_state_snapshot, method, requested_method, adaptive, times, dt_info, output_spec, initialization, initial_conditions_spec, conditions, warnings, notes, issues):
    time_points = [float(f["time"]) for f in frames]
    node_voltages = {
        node: [float(f["node_voltages"].get(node, 0.0)) for f in frames]
        for node in sorted(ctx.all_nodes)
    }
    branch_currents = {
        name: [float(f["element_currents"].get(name, 0.0)) for f in frames]
        for name in ctx.by_name
    }
    cap_voltages = {
        name: [float(f["cap_voltages"][k]) for f in frames]
        for k, name in enumerate(ctx.caps)
    }
    cap_currents = {
        name: [float(f["cap_currents"][k]) for f in frames]
        for k, name in enumerate(ctx.caps)
    }
    ind_currents = {
        name: [float(f["inductor_currents"][k]) for f in frames]
        for k, name in enumerate(ctx.inductors)
    }
    ind_voltages = {
        name: [float(f["inductor_voltages"][k]) for f in frames]
        for k, name in enumerate(ctx.inductors)
    }
    powers = {
        name: [float(f["powers"].get(name, 0.0)) for f in frames]
        for name in ctx.by_name
    }
    total_power = [float(f["total_power"]) for f in frames]
    stored_energy = [float(f["stored_energy"]) for f in frames]
    kcl_residuals = {
        node: [float(f["kcl_residuals"].get(node, 0.0)) for f in frames]
        for node in sorted(ctx.all_nodes)
    }
    kcl_max_series = [float(f["kcl_max"]) for f in frames]
    kvl_max_series = [float(f["kvl_max"]) for f in frames]
    output_voltage = None
    if output_spec is not None:
        plus, minus = output_spec["plus"], output_spec["minus"]
        output_voltage = [
            float(f["node_voltages"].get(plus, 0.0) - f["node_voltages"].get(minus, 0.0))
            for f in frames
        ]
    state_continuity = {}
    for k, name in enumerate(ctx.caps):
        series = cap_voltages[name]
        jumps = [abs(series[i] - series[i - 1]) for i in range(1, len(series))]
        state_continuity[f"capacitor:{name}:max_voltage_step"] = max(jumps, default=0.0)
    for k, name in enumerate(ctx.inductors):
        series = ind_currents[name]
        jumps = [abs(series[i] - series[i - 1]) for i in range(1, len(series))]
        state_continuity[f"inductor:{name}:max_current_step"] = max(jumps, default=0.0)
    energy = _energy_summary(ctx, frames)
    result = _base_result(
        status="solved",
        supported=True,
        consistent=True,
        method=requested_method,
        integration_method=method,
        adaptive=bool(adaptive),
        time_points=time_points,
        time_step=dt_info.get("dt_actual"),
        time_start=time_points[0] if time_points else 0.0,
        time_stop=time_points[-1] if time_points else None,
        point_count=len(time_points),
        dc_operating_point_initialized=bool(initialization == "dc"),
        node_voltages=node_voltages,
        branch_currents=branch_currents,
        element_currents={k: list(v) for k, v in branch_currents.items()},
        capacitor_voltages=cap_voltages,
        capacitor_currents=cap_currents,
        inductor_currents=ind_currents,
        inductor_voltages=ind_voltages,
        instantaneous_power=powers,
        total_power=total_power,
        stored_energy=stored_energy,
        output_voltage=output_voltage,
        output_specification=output_spec,
        energy=energy,
        kcl_residuals=kcl_residuals,
        kcl_max_residual_by_time=kcl_max_series,
        kvl_max_residual_by_time=kvl_max_series,
        kcl_max_residual=max(kcl_max_series, default=0.0),
        kvl_max_residual=max(kvl_max_series, default=0.0),
        state_continuity=state_continuity,
        initial_conditions=dict(initial_conditions_spec.get("raw", {})),
        initial_state=initial_state_snapshot,
        source_waveforms=dict(ctx.source_waveforms),
        source_summary={
            name: waveform.to_dict() for name, waveform in ctx.waveforms.items()
        },
        circuit_summary=dict(ctx.circuit_summary),
        conditions=conditions,
        warnings=list(warnings),
        notes=list(notes),
        issues=list(issues),
        errors=[i for i in issues if i.get("severity") == "error"],
        reasons=[i["message"] for i in issues],
    )
    return result


def solve_linear_transient(
    net="",
    *,
    rows=None,
    t_stop=None,
    duration=None,
    dt=None,
    time_step=None,
    t_step=None,
    time_points=None,
    method="trapezoidal",
    adaptive=False,
    initial_conditions=None,
    initialization="dc",
    config=None,
    source=None,
    output=None,
    max_steps=DEFAULT_MAX_STEPS,
    max_points=DEFAULT_MAX_POINTS,
    rtol=DEFAULT_RTOL,
    atol=DEFAULT_ATOL,
    min_step=None,
    max_step=None,
):
    """Solve a linear circuit in the time domain.

    Parameters accept a SPICE-like netlist or strict ``rows`` triples.  The
    returned dictionary contains time-domain node voltages, element/branch
    currents, capacitor voltages, inductor currents, instantaneous power,
    stored energy, energy balance, KCL/KVL residuals and diagnostics.
    """
    cfg = config if isinstance(config, dict) else {}
    if t_stop is None:
        t_stop = cfg.get("t_stop", cfg.get("duration"))
    if duration is not None and t_stop is None:
        t_stop = duration
    if dt is None:
        dt = time_step if time_step is not None else t_step
    if dt is None:
        dt = cfg.get("dt", cfg.get("time_step", cfg.get("t_step")))
    if method == "trapezoidal" and cfg.get("method") is not None:
        method = cfg.get("method")
    if not adaptive and cfg.get("adaptive") is not None:
        adaptive = cfg.get("adaptive")
    if initial_conditions is None and cfg.get("initial_conditions") is not None:
        initial_conditions = cfg.get("initial_conditions")
    if initialization == "dc" and cfg.get("initialization") is not None:
        initialization = cfg.get("initialization")
    if output is None:
        output = cfg.get("output")
    if source is None:
        source = cfg.get("source")
    if time_points is None and cfg.get("time_points") is not None:
        time_points = cfg.get("time_points")
    if max_steps == DEFAULT_MAX_STEPS and cfg.get("max_steps") is not None:
        max_steps = cfg.get("max_steps")
    if max_points == DEFAULT_MAX_POINTS and cfg.get("max_points") is not None:
        max_points = cfg.get("max_points")
    try:
        max_steps_limit = int(max_steps)
        max_points_limit = int(max_points)
    except (TypeError, ValueError):
        issue = _issue("invalid_limits", "max_steps and max_points must be positive integers.")
        return _base_result(
            status="invalid",
            issues=[issue],
            errors=[issue],
            warnings=[issue["message"]],
            reasons=[issue["message"]],
        )
    if max_steps_limit < 2 or max_points_limit < 2:
        issue = _issue("invalid_limits", "max_steps and max_points must be at least 2.")
        return _base_result(
            status="invalid",
            issues=[issue],
            errors=[issue],
            warnings=[issue["message"]],
            reasons=[issue["message"]],
        )
    requested_method = _method_name(method)
    if requested_method is None:
        issue = _issue(
            "invalid_method",
            "method must be backward Euler ('be') or trapezoidal ('trap').",
        )
        return _base_result(
            status="invalid",
            issues=[issue],
            errors=[issue],
            warnings=[issue["message"]],
            reasons=[issue["message"]],
        )
    try:
        adaptive_flag = bool(adaptive)
    except Exception:
        adaptive_flag = False

    ctx, input_error = _parse_input(net, rows=rows)
    if input_error is not None:
        return input_error

    output_spec, output_error = _output_specification(ctx, output)
    if output_error:
        issue = _issue("invalid_output", output_error)
        return _base_result(
            status="invalid",
            issues=[issue],
            errors=[issue],
            warnings=[issue["message"]],
            reasons=[issue["message"]],
            circuit_summary=dict(ctx.circuit_summary),
        )

    ic_spec, ic_issues = _parse_initial_conditions(ctx, initial_conditions)
    if ic_issues:
        return _base_result(
            status="invalid",
            supported=True,
            issues=ic_issues,
            errors=list(ic_issues),
            warnings=[i["message"] for i in ic_issues],
            reasons=[i["message"] for i in ic_issues],
            circuit_summary=dict(ctx.circuit_summary),
            source_waveforms=dict(ctx.source_waveforms),
        )

    # Resolve time grid.
    dt_requested = None
    auto_limited = False
    warnings = list(ic_spec.get("warnings", []))
    notes = []
    if time_points is not None:
        if adaptive_flag:
            issue = _issue(
                "incompatible_options",
                "adaptive=True is not supported together with an explicit time_points grid; "
                "use dt/t_stop for adaptive integration.",
            )
            return _base_result(
                status="invalid",
                issues=[issue],
                errors=[issue],
                warnings=[issue["message"]],
                reasons=[issue["message"]],
                circuit_summary=dict(ctx.circuit_summary),
            )
        times, grid_error = _validate_time_grid(time_points, max_points_limit)
        if grid_error:
            issue = _issue("invalid_time_points", grid_error)
            return _base_result(
                status="invalid",
                issues=[issue],
                errors=[issue],
                warnings=[issue["message"]],
                reasons=[issue["message"]],
                circuit_summary=dict(ctx.circuit_summary),
            )
        if t_stop is not None:
            try:
                requested_stop = _parse_number(t_stop, name="t_stop")
            except ValueError as ex:
                issue = _issue("invalid_time", str(ex))
                return _base_result(
                    status="invalid",
                    issues=[issue],
                    errors=[issue],
                    warnings=[issue["message"]],
                    reasons=[issue["message"]],
                    circuit_summary=dict(ctx.circuit_summary),
                )
            if abs(times[-1] - requested_stop) > 1e-12 * max(1.0, abs(requested_stop)):
                issue = _issue(
                    "inconsistent_time_grid",
                    f"time_points ends at {times[-1]:g}, which differs from t_stop={requested_stop:g}.",
                )
                return _base_result(
                    status="invalid",
                    issues=[issue],
                    errors=[issue],
                    warnings=[issue["message"]],
                    reasons=[issue["message"]],
                    circuit_summary=dict(ctx.circuit_summary),
                )
        t_stop_value = times[-1]
        if len(times) - 1 > max_steps_limit:
            issue = _issue(
                "resource_limit_exceeded",
                f"Requested grid needs {len(times) - 1} steps, exceeding max_steps={max_steps_limit}.",
            )
            return _base_result(
                status="resource_limit",
                supported=True,
                issues=[issue],
                errors=[issue],
                warnings=[issue["message"]],
                reasons=[issue["message"]],
                circuit_summary=dict(ctx.circuit_summary),
            )
        uniform = True
        base_h = times[1] - times[0]
        for k in range(2, len(times)):
            if abs((times[k] - times[k - 1]) - base_h) > 1e-10 * max(1.0, base_h):
                uniform = False
                break
        grid_meta = {
            "time_mode": "explicit",
            "dt_requested": None,
            "dt_actual": base_h if uniform else None,
            "uniform": uniform,
            "auto_limited": False,
        }
    else:
        if t_stop is None:
            issue = _issue("missing_time_stop", "t_stop (or time_points) is required for transient analysis.")
            return _base_result(
                status="invalid",
                issues=[issue],
                errors=[issue],
                warnings=[issue["message"]],
                reasons=[issue["message"]],
                circuit_summary=dict(ctx.circuit_summary),
            )
        try:
            t_stop_value = _parse_number(t_stop, name="t_stop")
        except ValueError as ex:
            issue = _issue("invalid_time", str(ex))
            return _base_result(
                status="invalid",
                issues=[issue],
                errors=[issue],
                warnings=[issue["message"]],
                reasons=[issue["message"]],
                circuit_summary=dict(ctx.circuit_summary),
            )
        if t_stop_value <= 0 or not math.isfinite(t_stop_value):
            issue = _issue("invalid_time", "t_stop must be finite and strictly positive.")
            return _base_result(
                status="invalid",
                issues=[issue],
                errors=[issue],
                warnings=[issue["message"]],
                reasons=[issue["message"]],
                circuit_summary=dict(ctx.circuit_summary),
            )
        if not adaptive_flag:
            if dt is not None:
                try:
                    dt_requested = _parse_number(dt, name="dt")
                except ValueError as ex:
                    issue = _issue("invalid_time_step", str(ex))
                    return _base_result(
                        status="invalid",
                        issues=[issue],
                        errors=[issue],
                        warnings=[issue["message"]],
                        reasons=[issue["message"]],
                        circuit_summary=dict(ctx.circuit_summary),
                    )
                if dt_requested <= 0 or not math.isfinite(dt_requested):
                    issue = _issue("invalid_time_step", "dt must be finite and strictly positive.")
                    return _base_result(
                        status="invalid",
                        issues=[issue],
                        errors=[issue],
                        warnings=[issue["message"]],
                        reasons=[issue["message"]],
                        circuit_summary=dict(ctx.circuit_summary),
                    )
            else:
                candidate, _ = _estimate_auto_dt(ctx, t_stop_value, requested_method)
                if candidate is None or candidate <= 0 or not math.isfinite(candidate):
                    candidate = t_stop_value / 100.0
                dt_requested = candidate
                auto_limited = True
                notes.append("Automatic timestep selected from circuit/source timescales.")
            count = max(1, int(math.ceil(t_stop_value / dt_requested - 1e-12)))
            if count > max_steps_limit or count + 1 > max_points_limit:
                if auto_limited:
                    count = min(max_steps_limit, max_points_limit - 1)
                    auto_limited = True
                    warnings.append(
                        f"Automatic timestep was limited to {count} steps by memory/step limits; "
                        "accuracy may be reduced for stiff/high-frequency circuits."
                    )
                else:
                    issue = _issue(
                        "resource_limit_exceeded",
                        f"Requested dt={dt_requested:g} over t_stop={t_stop_value:g} needs "
                        f"{count} steps, exceeding max_steps={max_steps_limit} / "
                        f"max_points={max_points_limit}.",
                    )
                    return _base_result(
                        status="resource_limit",
                        supported=True,
                        issues=[issue],
                        errors=[issue],
                        warnings=[issue["message"]],
                        reasons=[issue["message"]],
                        circuit_summary=dict(ctx.circuit_summary),
                    )
            actual_dt = t_stop_value / count
            times = [actual_dt * k for k in range(count)] + [t_stop_value]
            uniform = True
            grid_meta = {
                "time_mode": "uniform",
                "dt_requested": dt_requested,
                "dt_actual": actual_dt,
                "uniform": True,
                "auto_limited": auto_limited,
            }
        else:
            if dt is not None:
                try:
                    dt_requested = _parse_number(dt, name="dt")
                except ValueError as ex:
                    issue = _issue("invalid_time_step", str(ex))
                    return _base_result(
                        status="invalid",
                        issues=[issue],
                        errors=[issue],
                        warnings=[issue["message"]],
                        reasons=[issue["message"]],
                        circuit_summary=dict(ctx.circuit_summary),
                    )
                if dt_requested <= 0 or not math.isfinite(dt_requested):
                    issue = _issue("invalid_time_step", "dt must be finite and strictly positive.")
                    return _base_result(
                        status="invalid",
                        issues=[issue],
                        errors=[issue],
                        warnings=[issue["message"]],
                        reasons=[issue["message"]],
                        circuit_summary=dict(ctx.circuit_summary),
                    )
            else:
                candidate, _ = _estimate_auto_dt(ctx, t_stop_value, requested_method)
                if candidate is None or candidate <= 0 or not math.isfinite(candidate):
                    candidate = t_stop_value / 100.0
                dt_requested = min(candidate, t_stop_value)
                notes.append("Automatic initial adaptive timestep selected.")
            if max_step is not None:
                try:
                    max_step_value = _parse_number(max_step, name="max_step")
                except ValueError as ex:
                    issue = _issue("invalid_time_step", str(ex))
                    return _base_result(
                        status="invalid",
                        issues=[issue],
                        errors=[issue],
                        warnings=[issue["message"]],
                        reasons=[issue["message"]],
                        circuit_summary=dict(ctx.circuit_summary),
                    )
                if max_step_value <= 0 or not math.isfinite(max_step_value):
                    issue = _issue("invalid_time_step", "max_step must be finite and positive.")
                    return _base_result(
                        status="invalid",
                        issues=[issue],
                        errors=[issue],
                        warnings=[issue["message"]],
                        reasons=[issue["message"]],
                        circuit_summary=dict(ctx.circuit_summary),
                    )
            else:
                max_step_value = t_stop_value
            if min_step is not None:
                try:
                    min_step_value = _parse_number(min_step, name="min_step")
                except ValueError as ex:
                    issue = _issue("invalid_time_step", str(ex))
                    return _base_result(
                        status="invalid",
                        issues=[issue],
                        errors=[issue],
                        warnings=[issue["message"]],
                        reasons=[issue["message"]],
                        circuit_summary=dict(ctx.circuit_summary),
                    )
                if min_step_value <= 0 or not math.isfinite(min_step_value):
                    issue = _issue("invalid_time_step", "min_step must be finite and positive.")
                    return _base_result(
                        status="invalid",
                        issues=[issue],
                        errors=[issue],
                        warnings=[issue["message"]],
                        reasons=[issue["message"]],
                        circuit_summary=dict(ctx.circuit_summary),
                    )
            else:
                min_step_value = max(t_stop_value * 1e-12, 1e-15)
            try:
                rtol_value = float(rtol)
                atol_value = float(atol)
            except (TypeError, ValueError):
                rtol_value, atol_value = DEFAULT_RTOL, DEFAULT_ATOL
            if not (math.isfinite(rtol_value) and rtol_value > 0):
                rtol_value = DEFAULT_RTOL
            if not (math.isfinite(atol_value) and atol_value > 0):
                atol_value = DEFAULT_ATOL
            times = [0.0]
            grid_meta = {
                "time_mode": "adaptive",
                "dt_requested": dt_requested,
                "dt_actual": None,
                "uniform": False,
                "auto_limited": False,
                "max_step": max_step_value,
                "min_step": min_step_value,
                "rtol": rtol_value,
                "atol": atol_value,
            }

    topology_issues = _detect_impulsive_state_conflicts(ctx, t_stop_value)
    if topology_issues:
        return _base_result(
            status="inconsistent",
            supported=True,
            consistent=False,
            issues=topology_issues,
            errors=[i for i in topology_issues if i.get("severity") == "error"],
            warnings=[i["message"] for i in topology_issues],
            reasons=[i["message"] for i in topology_issues],
            circuit_summary=dict(ctx.circuit_summary),
            source_waveforms=dict(ctx.source_waveforms),
            source_summary={n: w.to_dict() for n, w in ctx.waveforms.items()},
            output_specification=output_spec,
        )
    source_values_initial = _source_initial_values(ctx)
    state, resolved_initialization, initial_issues = _prepare_initial_state(
        ctx, initialization, ic_spec, source_values_initial
    )
    if initial_issues:
        return _base_result(
            status="inconsistent" if any("inconsistent" in i["code"] for i in initial_issues) else "underdetermined",
            supported=True,
            consistent=False,
            issues=initial_issues,
            errors=[i for i in initial_issues if i.get("severity") == "error"],
            warnings=[i["message"] for i in initial_issues],
            reasons=[i["message"] for i in initial_issues],
            circuit_summary=dict(ctx.circuit_summary),
            source_waveforms=dict(ctx.source_waveforms),
            source_summary={n: w.to_dict() for n, w in ctx.waveforms.items()},
            output_specification=output_spec,
        )
    if state.get("auxiliary_currents_nonunique"):
        warnings.append(
            "Initial ideal-constraint system has non-unique auxiliary branch "
            "currents (node voltages and dynamic states are unique); first-step "
            "state history is initialized from the unique dynamic state."
        )
    initial_state_snapshot = {
        "node_voltages": {n: float(v) for n, v in state["node_voltages"].items()},
        "capacitor_voltages": {
            name: float(state["cap_voltages"][k]) for k, name in enumerate(ctx.caps)
        },
        "inductor_currents": {
            name: float(state["inductor_currents"][k]) for k, name in enumerate(ctx.inductors)
        },
        "initialization": resolved_initialization,
    }
    frames = [_initial_frame(ctx, state, source_values_initial)]
    steps_accepted = 0
    steps_rejected = 0
    attempts = 0
    actual_h_values = []
    min_h_seen = None
    max_h_seen = None

    def record_h(h):
        nonlocal min_h_seen, max_h_seen
        actual_h_values.append(float(h))
        min_h_seen = h if min_h_seen is None else min(min_h_seen, h)
        max_h_seen = h if max_h_seen is None else max(max_h_seen, h)

    if not adaptive_flag:
        # Prepare reusable matrices for uniform-grid fixed steps.
        prepared_regular = None
        prepared_first = None
        if grid_meta.get("uniform"):
            h = times[1] - times[0]
            prepared_regular = {
                "method": requested_method,
                "h": h,
                "matrix": _assemble_step_matrix(ctx, h, requested_method, force_be=False),
            }
            if requested_method == "trapezoidal":
                prepared_first = {
                    "method": "backward_euler",
                    "h": h,
                    "matrix": _assemble_step_matrix(ctx, h, "backward_euler", force_be=True),
                }
        for k in range(1, len(times)):
            h = times[k] - times[k - 1]
            if h <= 0:
                issue = _issue("invalid_time_grid", f"Non-positive timestep at index {k}.")
                return _base_result(
                    status="invalid",
                    issues=[issue],
                    errors=[issue],
                    warnings=[issue["message"]],
                    reasons=[issue["message"]],
                    circuit_summary=dict(ctx.circuit_summary),
                )
            attempts += 1
            first_step = k == 1
            if requested_method == "trapezoidal" and first_step:
                force_be = True
                prepared = prepared_first
            else:
                force_be = False
                prepared = prepared_regular if grid_meta.get("uniform") else None
            try:
                solution = _solve_step(
                    ctx,
                    times[k],
                    h,
                    requested_method,
                    state,
                    force_be=force_be,
                    prepared=prepared,
                )
            except Exception as ex:  # defensive: never return partial fake data
                issue = _issue("numerical_error", f"Transient step failed at t={times[k]:g}: {ex}")
                return _base_result(
                    status="numerical_error",
                    supported=True,
                    issues=[issue],
                    errors=[issue],
                    warnings=[issue["message"]],
                    reasons=[issue["message"]],
                    circuit_summary=dict(ctx.circuit_summary),
                )
            if solution["status"] != "solved":
                issue = _issue(
                    "numerical_error",
                    f"Transient step failed at t={times[k]:g}: {solution.get('reason')}",
                )
                return _base_result(
                    status="numerical_error",
                    supported=True,
                    issues=[issue],
                    errors=[issue],
                    warnings=[issue["message"]],
                    reasons=[issue["message"]],
                    circuit_summary=dict(ctx.circuit_summary),
                )
            state = {
                "cap_voltages": solution["cap_voltages"],
                "cap_currents": solution["cap_currents"],
                "inductor_currents": solution["inductor_currents"],
                "inductor_voltages": solution["inductor_voltages"],
            }
            frames.append(_frame_from_solution(ctx, times[k], solution))
            steps_accepted += 1
            record_h(h)
    else:
        # Adaptive step-doubling integration on [0, t_stop].
        h_prop = min(grid_meta["dt_requested"], grid_meta["max_step"])
        h_prop = max(h_prop, grid_meta["min_step"])
        t = 0.0
        max_step_value = grid_meta["max_step"]
        min_step_value = grid_meta["min_step"]
        rtol_value = grid_meta["rtol"]
        atol_value = grid_meta["atol"]
        breakpoints = []
        for waveform in ctx.waveforms.values():
            breakpoints.extend(waveform.breakpoints(t_stop_value, limit=2000))
        breakpoints = sorted(set(v for v in breakpoints if 0.0 < v < t_stop_value))
        bp_index = 0
        startup_done = False
        # Limit rejected+accepted attempts to bound runtime/memory.
        max_attempts = max(20, max_steps_limit * 4)
        while t < t_stop_value - 1e-15 * max(1.0, t_stop_value):
            if attempts >= max_attempts or len(frames) >= max_points_limit:
                issue = _issue(
                    "resource_limit_exceeded",
                    f"Adaptive transient exceeded resource limits at t={t:g}: "
                    f"attempts={attempts}, points={len(frames)}, max_steps={max_steps_limit}, "
                    f"max_points={max_points_limit}.",
                )
                return _base_result(
                    status="resource_limit",
                    supported=True,
                    issues=[issue],
                    errors=[issue],
                    warnings=issue["message"] and [issue["message"]],
                    reasons=[issue["message"]],
                    circuit_summary=dict(ctx.circuit_summary),
                )
            while bp_index < len(breakpoints) and breakpoints[bp_index] <= t + 1e-15 * max(1.0, t_stop_value):
                bp_index += 1
            next_limit = t_stop_value
            if bp_index < len(breakpoints):
                next_limit = min(next_limit, breakpoints[bp_index])
            remaining = next_limit - t
            if remaining <= 0:
                t = next_limit
                continue
            h_candidate = min(h_prop, remaining, max_step_value)
            h_candidate = max(h_candidate, min_step_value) if remaining >= min_step_value else remaining
            if h_candidate <= 0:
                break
            at_stop = abs((t + h_candidate) - t_stop_value) <= 1e-15 * max(1.0, t_stop_value)
            t_end = t_stop_value if at_stop else t + h_candidate
            h_candidate = t_end - t
            attempts += 1
            first_step = not startup_done
            use_be = requested_method == "backward_euler" or first_step
            # Full step.
            try:
                full = _solve_step(
                    ctx,
                    t_end,
                    h_candidate,
                    requested_method,
                    state,
                    force_be=use_be,
                )
            except Exception as ex:
                full = {"status": "numerical_error", "reason": str(ex)}
            if full["status"] != "solved":
                issue = _issue(
                    "numerical_error",
                    f"Adaptive transient full step failed at t={t_end:g}: {full.get('reason')}",
                )
                return _base_result(
                    status="numerical_error",
                    supported=True,
                    issues=[issue],
                    errors=[issue],
                    warnings=[issue["message"]],
                    reasons=[issue["message"]],
                    circuit_summary=dict(ctx.circuit_summary),
                )
            # Two half steps.
            half = h_candidate / 2.0
            t_mid = t + half
            half1 = _solve_step(
                ctx, t_mid, half, requested_method, state, force_be=use_be
            )
            if half1["status"] != "solved":
                issue = _issue(
                    "numerical_error",
                    f"Adaptive transient half step failed at t={t_mid:g}: {half1.get('reason')}",
                )
                return _base_result(
                    status="numerical_error",
                    supported=True,
                    issues=[issue],
                    errors=[issue],
                    warnings=[issue["message"]],
                    reasons=[issue["message"]],
                    circuit_summary=dict(ctx.circuit_summary),
                )
            state_mid = {
                "cap_voltages": half1["cap_voltages"],
                "cap_currents": half1["cap_currents"],
                "inductor_currents": half1["inductor_currents"],
                "inductor_voltages": half1["inductor_voltages"],
            }
            half2 = _solve_step(
                ctx, t_end, half, requested_method, state_mid, force_be=use_be
            )
            if half2["status"] != "solved":
                issue = _issue(
                    "numerical_error",
                    f"Adaptive transient half step failed at t={t_end:g}: {half2.get('reason')}",
                )
                return _base_result(
                    status="numerical_error",
                    supported=True,
                    issues=[issue],
                    errors=[issue],
                    warnings=[issue["message"]],
                    reasons=[issue["message"]],
                    circuit_summary=dict(ctx.circuit_summary),
                )
            # Error estimate on node voltages and branch currents.
            err = 0.0
            for node in ctx.nodes:
                vf = full["node_voltages"][node]
                vh = half2["node_voltages"][node]
                scale = atol_value + rtol_value * max(abs(vf), abs(vh), 1.0)
                err = max(err, abs(vf - vh) / scale)
            for name in ctx.branch_names:
                cf = full["branch_currents"][name]
                ch = half2["branch_currents"][name]
                scale = atol_value + rtol_value * max(abs(cf), abs(ch), 1.0)
                err = max(err, abs(cf - ch) / scale)
            order = 1 if (use_be or requested_method == "backward_euler") else 2
            if err <= 1.0 or h_candidate <= min_step_value * (1.0 + 1e-12):
                # Accept refined solution (two half steps).
                state = {
                    "cap_voltages": half2["cap_voltages"],
                    "cap_currents": half2["cap_currents"],
                    "inductor_currents": half2["inductor_currents"],
                    "inductor_voltages": half2["inductor_voltages"],
                }
                frames.append(_frame_from_solution(ctx, t_end, half2))
                t = t_end
                steps_accepted += 2
                record_h(half)
                startup_done = True
                if err <= 0.0:
                    factor = 2.0
                else:
                    factor = min(2.0, max(0.5, 0.9 * (err ** (-1.0 / (order + 1)))))
                h_prop = min(max_step_value, max(min_step_value, h_candidate * factor))
                if h_candidate < min_step_value * (1.0 + 1e-12) and err > 1.0:
                    warnings.append(
                        f"Adaptive timestep reached min_step={min_step_value:g} at t={t:g} "
                        f"with normalized error {err:.3g}; continued with the minimum step."
                    )
            else:
                steps_rejected += 1
                factor = max(0.1, min(0.5, 0.9 * (err ** (-1.0 / (order + 1)))))
                new_h = h_candidate * factor
                if new_h < min_step_value:
                    if h_candidate <= min_step_value * (1.0 + 1e-12):
                        # Accept at minimum step rather than looping forever,
                        # but record the honesty warning explicitly.
                        state = {
                            "cap_voltages": half2["cap_voltages"],
                            "cap_currents": half2["cap_currents"],
                            "inductor_currents": half2["inductor_currents"],
                            "inductor_voltages": half2["inductor_voltages"],
                        }
                        frames.append(_frame_from_solution(ctx, t_end, half2))
                        t = t_end
                        steps_accepted += 2
                        record_h(half)
                        startup_done = True
                        warnings.append(
                            f"Adaptive timestep below min_step at t={t:g} accepted with normalized error {err:.3g}."
                        )
                    else:
                        h_prop = min_step_value
                else:
                    h_prop = new_h

    conditions = {
        "time_mode": grid_meta.get("time_mode"),
        "dt_requested": grid_meta.get("dt_requested"),
        "dt_actual": grid_meta.get("dt_actual"),
        "uniform_grid": grid_meta.get("uniform"),
        "auto_timestep_limited": bool(grid_meta.get("auto_limited")),
        "steps_accepted": int(steps_accepted),
        "steps_rejected": int(steps_rejected),
        "attempts": int(attempts),
        "point_count": len(frames),
        "min_step_used": _safe_float(min_h_seen),
        "max_step_used": _safe_float(max_h_seen),
        "max_steps_allowed": max_steps_limit,
        "max_points_allowed": max_points_limit,
        "max_step_requested": _safe_float(grid_meta.get("max_step")),
        "min_step_requested": _safe_float(grid_meta.get("min_step")),
        "rtol": _safe_float(grid_meta.get("rtol")),
        "atol": _safe_float(grid_meta.get("atol")),
        "initialization": resolved_initialization,
        "source_selected": source.upper() if isinstance(source, str) else None,
    }
    if adaptive_flag:
        conditions["adaptive_startup_be_first_step"] = requested_method == "trapezoidal"
    if grid_meta.get("uniform"):
        conditions["dt_actual"] = min_h_seen
    result = _build_result_from_frames(
        ctx,
        frames,
        initial_state_snapshot,
        requested_method,
        requested_method,
        adaptive_flag,
        times if not adaptive_flag else [f["time"] for f in frames],
        {"dt_actual": min_h_seen if adaptive_flag else grid_meta.get("dt_actual")},
        output_spec,
        resolved_initialization,
        ic_spec,
        conditions,
        warnings,
        notes,
        [],
    )
    return result


# Public aliases.
solve_transient = solve_linear_transient
transient_solve = solve_linear_transient
solve_transient_linear = solve_linear_transient
transient_analysis = solve_linear_transient

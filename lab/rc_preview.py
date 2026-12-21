"""Authenticated, read-only server preview for the single-pole RC low-pass lab."""

import math
import os
import shutil

from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import policy, rc_analysis, views
from .models import Session
from .spice import SpiceRunner, parse, scalar

REQUEST_FIELDS = frozenset({"resistance_ohm", "frequency_hz", "reading_vpp"})
RESISTANCE_RANGE_OHM = (220.0, 4700.0)
FREQUENCY_RANGE_HZ = (50.0, 5000.0)
READING_RANGE_VPP = (0.0, 100.0)
NOMINAL_RESISTANCE_OHM = 1000.0
NOMINAL_CAPACITANCE_F = 1e-7
NOMINAL_FREQUENCY_HZ = 1000.0
NOMINAL_AMPLITUDE_V = 1.0
READING_TOLERANCE_PERCENT = 5.0
FREQUENCY_TOLERANCE_PERCENT = 2.0
REQUIRED_READINGS = frozenset({"vpp", "rms", "gain", "phase"})
ALLOWED_READING_METRICS = REQUIRED_READINGS | {"frequency"}

UNSUPPORTED_DETAIL = (
    "This preview supports only the reviewed single-pole RC low-pass practice lab."
)
SIMULATOR_MISSING_DETAIL = "The circuit simulator (ngspice) is not available on this server."
SIMULATOR_FAILED_DETAIL = "The circuit simulator could not complete this preview. Try again."


class TopologyError(ValueError):
    """The lab is not the supported single-pole RC low-pass scope."""


class PayloadError(ValueError):
    """The preview request body is malformed or outside the allowed ranges."""


def _error(detail, status):
    return Response({"detail": detail}, status=status)


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def _validated_scope(lab):
    """Check the authoritative netlist, config and readings of the RC lab."""
    if not isinstance(lab.config, dict) or not isinstance(lab.netlist, str):
        raise TopologyError
    try:
        rows = parse(lab.netlist)
    except (ValueError, TypeError, AttributeError) as exc:
        raise TopologyError from exc
    if len(rows) != 3:
        raise TopologyError
    by_kind = {}
    for name, pins, value in rows:
        kind = name[0]
        if kind not in "VRC" or kind in by_kind:
            raise TopologyError
        by_kind[kind] = (name, pins, value)
    if set(by_kind) != {"V", "R", "C"}:
        raise TopologyError
    v_name, v_pins, v_value = by_kind["V"]
    r_name, r_pins, r_value = by_kind["R"]
    _, c_pins, c_value = by_kind["C"]
    input_node, v_minus = v_pins
    if v_minus != "0" or input_node == "0":
        raise TopologyError
    try:
        v_dc = scalar(v_value)
        r_ohm = scalar(r_value)
        c_farads = scalar(c_value)
    except (ValueError, OverflowError) as exc:
        raise TopologyError from exc
    if v_dc != 0.0:
        raise TopologyError
    if not math.isclose(r_ohm, NOMINAL_RESISTANCE_OHM, rel_tol=1e-9, abs_tol=1e-9):
        raise TopologyError
    if not math.isclose(c_farads, NOMINAL_CAPACITANCE_F, rel_tol=1e-9, abs_tol=1e-18):
        raise TopologyError
    r_a, r_b = r_pins
    if input_node not in (r_a, r_b):
        raise TopologyError
    output_node = r_b if r_a == input_node else r_a
    if output_node in ("0", input_node):
        raise TopologyError
    if set(c_pins) != {output_node, "0"}:
        raise TopologyError

    cfg = lab.config
    source = cfg.get("source", "V1")
    output = cfg.get("output", "out")
    if not isinstance(source, str) or source.strip().upper() != v_name:
        raise TopologyError
    if not isinstance(output, str) or output.strip().lower() != output_node:
        raise TopologyError
    frequency = cfg.get("frequency", NOMINAL_FREQUENCY_HZ)
    amplitude = cfg.get("amplitude", NOMINAL_AMPLITUDE_V)
    waveform = cfg.get("waveform", "sine")
    if not _finite_number(frequency) or not math.isclose(
        float(frequency), NOMINAL_FREQUENCY_HZ, rel_tol=1e-9
    ):
        raise TopologyError
    if not _finite_number(amplitude) or not math.isclose(
        float(amplitude), NOMINAL_AMPLITUDE_V, rel_tol=1e-9
    ):
        raise TopologyError
    if not isinstance(waveform, str) or waveform.strip().lower() != "sine":
        raise TopologyError
    if cfg.get("variants"):
        raise TopologyError

    readings = lab.readings
    if not isinstance(readings, list) or not readings:
        raise TopologyError
    seen = set()
    for item in readings:
        if not isinstance(item, dict):
            raise TopologyError
        metric = item.get("metric")
        if not isinstance(metric, str) or metric not in ALLOWED_READING_METRICS:
            raise TopologyError
        if metric in seen:
            raise TopologyError
        seen.add(metric)
        tolerance = item.get("tolerance")
        if not _finite_number(tolerance):
            raise TopologyError
        expected_tolerance = (
            FREQUENCY_TOLERANCE_PERCENT
            if metric == "frequency"
            else READING_TOLERANCE_PERCENT
        )
        if not math.isclose(
            float(tolerance), expected_tolerance, rel_tol=0.0, abs_tol=1e-9
        ):
            raise TopologyError
        absolute = item.get("absolute", 0)
        if not _finite_number(absolute) or not math.isclose(
            float(absolute), 0.0, rel_tol=0.0, abs_tol=1e-12
        ):
            raise TopologyError
        if item.get("frequency") not in (None, ""):
            raise TopologyError
        if item.get("setting") not in (None, 0):
            raise TopologyError
    if not REQUIRED_READINGS <= seen:
        raise TopologyError

    return {
        "rows": rows,
        "resistance_name": r_name,
        "source": v_name,
        "output": output_node,
    }


def _clean_payload(data):
    if not isinstance(data, dict):
        raise PayloadError("Send a JSON object with resistance_ohm and frequency_hz.")
    if set(data.keys()) - REQUEST_FIELDS:
        raise PayloadError(
            "Only resistance_ohm, frequency_hz and reading_vpp are accepted."
        )
    if "resistance_ohm" not in data or "frequency_hz" not in data:
        raise PayloadError("resistance_ohm and frequency_hz are required.")
    resistance_raw = data["resistance_ohm"]
    frequency_raw = data["frequency_hz"]
    if not _finite_number(resistance_raw):
        raise PayloadError("resistance_ohm must be a finite JSON number.")
    if not _finite_number(frequency_raw):
        raise PayloadError("frequency_hz must be a finite JSON number.")
    resistance = float(resistance_raw)
    frequency = float(frequency_raw)
    if not RESISTANCE_RANGE_OHM[0] <= resistance <= RESISTANCE_RANGE_OHM[1]:
        raise PayloadError("resistance_ohm must be between 220 and 4700 ohms.")
    if not FREQUENCY_RANGE_HZ[0] <= frequency <= FREQUENCY_RANGE_HZ[1]:
        raise PayloadError("frequency_hz must be between 50 and 5000 Hz.")
    reading_raw = data.get("reading_vpp")
    if reading_raw is not None:
        if not _finite_number(reading_raw):
            raise PayloadError("reading_vpp must be null or a finite JSON number.")
        reading_value = float(reading_raw)
        if not READING_RANGE_VPP[0] <= reading_value <= READING_RANGE_VPP[1]:
            raise PayloadError("reading_vpp must be between 0 and 100 volts.")
    return resistance_raw, frequency_raw, reading_raw


@api_view(["POST"])
def preview(request, pk):
    user = request.user
    if user.is_staff:
        return _error("RC preview is available to student accounts only.", 403)
    lab = get_object_or_404(views.allowed(user), pk=pk)
    cfg = lab.config if isinstance(lab.config, dict) else {}
    if (
        lab.grouped
        or lab.section_links.exists()
        or not lab.published
        or bool(cfg.get("archived", False))
    ):
        return _error("This lab is not available for RC preview.", 404)
    if Session.objects.filter(
        student=user, lab=lab, submitted_at__isnull=False
    ).exists():
        return _error("This lab has already been submitted; RC preview is closed.", 403)
    try:
        pol = policy.effective_policy(lab)
    except ValueError:
        return _error("This lab is not available for RC preview.", 403)
    if pol["mode"] != "practice":
        return _error("RC preview is available only for Practice labs.", 403)
    if not pol["allow_exploration"]:
        return _error("Simulator exploration is disabled for this lab.", 403)
    if not pol["results_released"]:
        return _error("RC preview is not released for this lab.", 403)
    try:
        scope = _validated_scope(lab)
    except TopologyError:
        return _error(UNSUPPORTED_DETAIL, 400)
    try:
        resistance_raw, frequency_raw, reading_raw = _clean_payload(request.data)
    except PayloadError as exc:
        return _error(str(exc), 400)
    resistance = float(resistance_raw)
    frequency = float(frequency_raw)
    reading = None if reading_raw is None else float(reading_raw)

    temporary_netlist = "\n".join(
        " ".join(
            [
                name,
                *pins,
                repr(resistance) if name == scope["resistance_name"] else value,
            ]
        )
        for name, pins, value in scope["rows"]
    )
    run_config = {
        "source": scope["source"],
        "output": scope["output"],
        "amplitude": NOMINAL_AMPLITUDE_V,
        "frequency": frequency,
        "waveform": "sine",
    }
    try:
        runner = SpiceRunner()
    except Exception:
        return _error(SIMULATOR_MISSING_DETAIL, 503)
    executable = getattr(runner, "exe", None)
    if isinstance(executable, str) and not (
        os.path.isfile(executable) or shutil.which(executable)
    ):
        return _error(SIMULATOR_MISSING_DETAIL, 503)
    try:
        simulation = runner.run(temporary_netlist, run_config)
    except FileNotFoundError:
        return _error(SIMULATOR_MISSING_DETAIL, 503)
    except Exception:
        return _error(SIMULATOR_FAILED_DETAIL, 503)
    try:
        payload = rc_analysis.build_preview(
            simulation,
            resistance,
            NOMINAL_CAPACITANCE_F,
            frequency,
            reading,
        )
    except rc_analysis.SimulationError as exc:
        return _error(str(exc), 503)
    payload["resistance_ohm"] = resistance_raw
    payload["frequency_hz"] = frequency_raw
    payload["reading_vpp"] = reading_raw
    return Response(payload)

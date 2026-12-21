"""Engineering report generation for Experimental Bode Studio.

Exports include JSON, CSV, printable HTML and server-generated PDF.  The
report is built from server-validated state and the authoritative experiment
simulation when policy permits theory comparison; theoretical data is omitted
from every format when ``hide_theory`` is true.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import math
from html import escape as html_escape
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from django.utils import timezone

from . import bode_service

METRIC_FIELDS = (
    "cutoff_frequency_hz",
    "lower_cutoff_hz",
    "upper_cutoff_hz",
    "bandwidth_hz",
    "center_frequency_hz",
    "passband_gain_db",
    "passband_plateau_points",
    "passband_ripple_db",
    "stopband_attenuation_db",
    "stopband_max_attenuation_db",
    "rolloff_db_per_decade",
    "low_frequency_rolloff_db_per_decade",
    "high_frequency_rolloff_db_per_decade",
    "gain_slope_db_per_decade",
    "gain_slope_db_per_octave",
    "resonant_frequency_hz",
    "peak_frequency_hz",
    "peak_gain_db",
    "notch_frequency_hz",
    "notch_gain_db",
    "quality_factor_q",
    "group_delay_s",
    "filter_order_estimate",
    "phase_margin_deg",
    "gain_margin_db",
    "validated_loop_gain",
    "confidence",
    "reliable_point_count",
    "point_count",
    "anomalous_point_count",
    "measurement_uncertainty",
)

METRIC_LABELS = {
    "cutoff_frequency_hz": ("Cutoff frequency", "Hz"),
    "lower_cutoff_hz": ("Lower cutoff", "Hz"),
    "upper_cutoff_hz": ("Upper cutoff", "Hz"),
    "bandwidth_hz": ("Bandwidth", "Hz"),
    "center_frequency_hz": ("Center frequency", "Hz"),
    "passband_gain_db": ("Passband gain", "dB"),
    "passband_plateau_points": ("Passband plateau points", ""),
    "passband_ripple_db": ("Passband ripple", "dB"),
    "stopband_attenuation_db": ("Stopband attenuation", "dB"),
    "stopband_max_attenuation_db": ("Maximum stopband attenuation", "dB"),
    "rolloff_db_per_decade": ("Roll-off", "dB/decade"),
    "low_frequency_rolloff_db_per_decade": ("Low-side roll-off", "dB/decade"),
    "high_frequency_rolloff_db_per_decade": ("High-side roll-off", "dB/decade"),
    "gain_slope_db_per_decade": ("Gain slope", "dB/decade"),
    "gain_slope_db_per_octave": ("Gain slope", "dB/octave"),
    "resonant_frequency_hz": ("Resonant frequency", "Hz"),
    "peak_frequency_hz": ("Peak frequency", "Hz"),
    "peak_gain_db": ("Peak gain", "dB"),
    "notch_frequency_hz": ("Notch frequency", "Hz"),
    "notch_gain_db": ("Notch gain", "dB"),
    "quality_factor_q": ("Quality factor Q", ""),
    "group_delay_s": ("Group delay (median)", "s"),
    "filter_order_estimate": ("Filter order estimate", ""),
    "phase_margin_deg": ("Phase margin", "°"),
    "gain_margin_db": ("Gain margin", "dB"),
    "validated_loop_gain": ("Validated loop-gain data", ""),
    "confidence": ("Measurement confidence", ""),
    "reliable_point_count": ("Reliable points used", ""),
    "point_count": ("Total points", ""),
    "anomalous_point_count": ("Anomalous points", ""),
}


def format_frequency(value):
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(number) or number <= 0:
        return "—"
    if number >= 1e9:
        return f"{_fmt_number(number / 1e9)} GHz"
    if number >= 1e6:
        return f"{_fmt_number(number / 1e6)} MHz"
    if number >= 1e3:
        return f"{_fmt_number(number / 1e3)} kHz"
    return f"{_fmt_number(number)} Hz"


def _fmt_number(value, digits=4):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(number):
        return "—"
    if number == 0:
        return "0"
    if abs(number) >= 10000 or abs(number) < 0.001:
        return f"{number:.{digits}g}"
    return f"{number:.{digits}g}"


def format_metric_value(key, value):
    if value is None:
        return "Not estimated"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if key in ("cutoff_frequency_hz", "lower_cutoff_hz", "upper_cutoff_hz", "bandwidth_hz", "center_frequency_hz", "resonant_frequency_hz", "peak_frequency_hz", "notch_frequency_hz"):
        return format_frequency(value)
    if isinstance(value, dict):
        return "See measurement uncertainty section"
    unit = METRIC_LABELS.get(key, ("", ""))[1]
    formatted = _fmt_number(value, 5)
    if key in ("confidence",):
        try:
            return f"{100.0 * float(value):.1f}%"
        except (TypeError, ValueError):
            return formatted
    return f"{formatted} {unit}".strip()


def _measurement_row(point, index):
    frequency = float(point.get("frequency_hz", 0.0))
    reliable = bool(point.get("reliable", True))
    anomalous = bool(point.get("anomalous", False))
    status = "Anomalous" if anomalous else ("Reliable" if reliable else "Unreliable")
    warnings = point.get("warnings") or []
    return {
        "index": index,
        "frequency_hz": frequency,
        "frequency_display": format_frequency(frequency),
        "gain_db": point.get("gain_db"),
        "phase_deg": point.get(
            "phase_unwrapped_deg", point.get("phase_deg")
        ),
        "phase_wrapped_deg": point.get("phase_wrapped_deg"),
        "confidence": point.get("confidence", 1.0),
        "reliable": reliable,
        "anomalous": anomalous,
        "status": status,
        "source": point.get("source") or "—",
        "manual": bool(point.get("manual", False)),
        "input_channel": point.get("input_channel") or "",
        "output_channel": point.get("output_channel") or "",
        "warnings": "; ".join(str(item) for item in warnings[:5]),
    }


def build_report(
    lab,
    user,
    state,
    *,
    context=None,
    hide_theory=False,
    theory_ac=None,
    policy_info=None,
):
    """Build a JSON-safe engineering report dictionary."""
    state = state if isinstance(state, dict) else {}
    points = state.get("points") if isinstance(state.get("points"), list) else []
    tolerances = state.get("tolerances") if isinstance(state.get("tolerances"), dict) else {}
    analysis_payload = {
        "points": points,
        "circuit_type": state.get("circuit_type", "auto"),
        "duplicate_tolerance": tolerances.get(
            "duplicate_tolerance", state.get("duplicate_tolerance", 1e-3)
        ),
        "min_confidence": tolerances.get("min_confidence", state.get("min_confidence", 0.35)),
        "gain_tolerance_db": tolerances.get(
            "gain_tolerance_db", state.get("gain_tolerance_db", 1.0)
        ),
        "phase_tolerance_deg": tolerances.get(
            "phase_tolerance_deg", state.get("phase_tolerance_deg", 10.0)
        ),
        "cutoff_tolerance_percent": tolerances.get(
            "cutoff_tolerance_percent", state.get("cutoff_tolerance_percent")
        ),
        "bandwidth_tolerance_percent": tolerances.get(
            "bandwidth_tolerance_percent", state.get("bandwidth_tolerance_percent")
        ),
        "validated_loop_gain": bool(
            state.get("validated_loop_gain", state.get("loop_gain_validated", False))
        ),
    }
    experimental = None
    theory = None
    comparison = None
    theory_message = ""
    if points:
        response = bode_service.analyze_measurements(
            analysis_payload,
            theory_ac=None if hide_theory else theory_ac,
            hide_theory=bool(hide_theory),
            compare=True,
        )
        experimental = response.get("experimental")
        theory = None if hide_theory else response.get("theory")
        comparison = None if hide_theory else response.get("comparison")
        theory_message = response.get("theory_message") or ""
    elif hide_theory:
        theory_message = "Theory comparison is hidden in Exam mode until results are released."
    else:
        theory_message = "No measurements are recorded, so no theoretical comparison was produced."

    if experimental and experimental.get("points"):
        measurement_table = [
            _measurement_row(point, index)
            for index, point in enumerate(experimental["points"], 1)
        ]
    else:
        measurement_table = [
            _measurement_row(point, index)
            for index, point in enumerate(points, 1)
        ]

    metrics = {}
    if isinstance(experimental, dict):
        for key in METRIC_FIELDS:
            metrics[key] = experimental.get(key)
        metrics["measurement_uncertainty"] = experimental.get("measurement_uncertainty")
    else:
        for key in METRIC_FIELDS:
            metrics[key] = None
    warnings = []
    required = []
    if isinstance(experimental, dict):
        warnings.extend(experimental.get("warnings") or [])
        required.extend(experimental.get("required_measurements") or [])
    if not points:
        warnings.append("No measurements are recorded in this Bode Studio session.")
    if hide_theory:
        warnings.append(
            "Theory comparison is hidden in Exam mode until results are released."
        )
    elif theory_message:
        warnings.append(theory_message)
    warnings = list(dict.fromkeys(str(item) for item in warnings if str(item).strip()))
    required = list(dict.fromkeys(str(item) for item in required if str(item).strip()))
    missing_data_warnings = list(dict.fromkeys(warnings + required))
    suggestions = (
        experimental.get("next_measurement_suggestions", [])
        if isinstance(experimental, dict)
        else []
    )
    provenance_state = state.get("provenance") if isinstance(state.get("provenance"), dict) else {}
    provenance = {
        "source_files": state.get("source_files", provenance_state.get("source_files", [])),
        "channels": state.get("channel_metadata", provenance_state.get("channels", [])),
        "point_count": len(points),
        "manual_point_count": sum(1 for point in points if point.get("manual")),
        "derived_point_count": sum(1 for point in points if not point.get("manual")),
        "raw_csv_stored": False,
        "note": "Raw CSV files are not stored; only normalized measurements and metadata are retained.",
    }
    generated_at = timezone.now().isoformat()
    report = {
        "schema": "scopesense.bode.report.v1",
        "generated_at": generated_at,
        "experiment_title": lab.title,
        "experiment": {
            "id": lab.pk,
            "title": lab.title,
            "summary": lab.summary,
            "course": (lab.config or {}).get("course", ""),
        },
        "student": getattr(user, "username", ""),
        "context": context or {},
        "policy": {
            **(policy_info or {}),
            "theory_hidden": bool(hide_theory),
        },
        "theory_hidden": bool(hide_theory),
        "theory_message": theory_message,
        "channel_selection": {
            "input_channel": state.get("input_channel", ""),
            "output_channel": state.get("output_channel", ""),
        },
        "tolerances": tolerances
        or {
            "gain_tolerance_db": analysis_payload["gain_tolerance_db"],
            "phase_tolerance_deg": analysis_payload["phase_tolerance_deg"],
            "duplicate_tolerance": analysis_payload["duplicate_tolerance"],
            "min_confidence": analysis_payload["min_confidence"],
        },
        "notes": state.get("notes", ""),
        "provenance": provenance,
        "measurement_table": measurement_table,
        "engineering_metrics": metrics,
        "cutoff_and_bandwidth": {
            "cutoff_frequency_hz": metrics.get("cutoff_frequency_hz"),
            "lower_cutoff_hz": metrics.get("lower_cutoff_hz"),
            "upper_cutoff_hz": metrics.get("upper_cutoff_hz"),
            "bandwidth_hz": metrics.get("bandwidth_hz"),
            "center_frequency_hz": metrics.get("center_frequency_hz"),
            "cutoff_bracket_hz": (experimental or {}).get("cutoff_bracket_hz"),
        },
        "experimental": experimental,
        "theory": theory,
        "theory_comparison": comparison,
        "warnings": warnings,
        "required_measurements": required,
        "missing_data_warnings": missing_data_warnings,
        "next_measurement_suggestions": suggestions,
    }
    return bode_service._json_safe(report)


def _plot_png(report):
    experimental = report.get("experimental") or {}
    points = experimental.get("points") or []
    theory = report.get("theory") if not report.get("theory_hidden") else None
    if not points:
        return None
    try:
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        from matplotlib.ticker import FuncFormatter
    except ImportError:
        return None
    frequencies = []
    gains = []
    phases = []
    for point in points:
        try:
            frequency = float(point["frequency_hz"])
            gain = float(point["gain_db"])
            phase = float(point.get("phase_unwrapped_deg", point.get("phase_deg", 0.0)))
        except (KeyError, TypeError, ValueError):
            continue
        if frequency > 0 and math.isfinite(gain) and math.isfinite(phase):
            frequencies.append(frequency)
            gains.append(gain)
            phases.append(phase)
    if not frequencies:
        return None
    theory_freq = []
    theory_gain = []
    theory_phase = []
    if isinstance(theory, dict) and theory.get("available") and theory.get("frequency_hz"):
        theory_freq = [float(value) for value in theory.get("frequency_hz", [])]
        theory_gain = [float(value) for value in theory.get("gain_db", [])]
        theory_phase = [float(value) for value in theory.get("phase_deg", [])]
    figure = Figure(figsize=(9.0, 6.2), dpi=140)
    canvas = FigureCanvasAgg(figure)
    mag_axis, phase_axis = figure.subplots(2, 1, sharex=True)
    mag_axis.set_xscale("log")
    phase_axis.set_xscale("log")
    mag_axis.plot(frequencies, gains, color="#007569", linewidth=1.8, label="Experimental")
    phase_axis.plot(frequencies, phases, color="#007569", linewidth=1.8, label="Experimental")
    if theory_freq and len(theory_freq) == len(theory_gain):
        mag_axis.plot(
            theory_freq, theory_gain, color="#d97706", linestyle="--", linewidth=1.5, label="Theory"
        )
    if theory_freq and len(theory_freq) == len(theory_phase):
        phase_axis.plot(
            theory_freq, theory_phase, color="#d97706", linestyle="--", linewidth=1.5, label="Theory"
        )
    anomalous_f = [p["frequency_hz"] for p in points if p.get("anomalous")]
    anomalous_g = [p["gain_db"] for p in points if p.get("anomalous")]
    anomalous_p = [p.get("phase_unwrapped_deg", p.get("phase_deg", 0.0)) for p in points if p.get("anomalous")]
    if anomalous_f:
        mag_axis.scatter(anomalous_f, anomalous_g, color="#bd3f34", marker="x", s=55, label="Anomalous", zorder=5)
        phase_axis.scatter(anomalous_f, anomalous_p, color="#bd3f34", marker="x", s=55, label="Anomalous", zorder=5)
    cutoff = experimental.get("cutoff_frequency_hz")
    if cutoff is not None:
        for axis in (mag_axis, phase_axis):
            axis.axvline(float(cutoff), color="#4b6b7c", linestyle=":", linewidth=1.2)
    lower = experimental.get("lower_cutoff_hz")
    upper = experimental.get("upper_cutoff_hz")
    for value in (lower, upper):
        if value is not None and value != cutoff:
            for axis in (mag_axis, phase_axis):
                axis.axvline(float(value), color="#4b6b7c", linestyle=":", linewidth=1.0)
    passband = experimental.get("passband_gain_db")
    if passband is not None:
        mag_axis.axhline(float(passband) - 3.01029995664, color="#b2750c", linestyle="--", linewidth=1.1, label="-3 dB reference")
    mag_axis.set_ylabel("Gain (dB)")
    phase_axis.set_ylabel("Phase (deg)")
    phase_axis.set_xlabel("Frequency (Hz)")
    mag_axis.set_title("Experimental Bode magnitude")
    phase_axis.set_title("Experimental Bode phase")
    mag_axis.grid(True, which="both", alpha=0.25)
    phase_axis.grid(True, which="both", alpha=0.25)

    def fmt_tick(value, _position):
        if value <= 0:
            return ""
        if value >= 1e9:
            return f"{value / 1e9:g}G"
        if value >= 1e6:
            return f"{value / 1e6:g}M"
        if value >= 1e3:
            return f"{value / 1e3:g}k"
        return f"{value:g}"

    phase_axis.xaxis.set_major_formatter(FuncFormatter(fmt_tick))
    mag_axis.legend(loc="best", fontsize=8)
    figure.tight_layout()
    buffer = io.BytesIO()
    canvas.print_png(buffer)
    return buffer.getvalue()


def report_csv(report):
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["ScopeSense Experimental Bode Report"])
    writer.writerow(["Experiment", report.get("experiment_title", "")])
    writer.writerow(["Generated", report.get("generated_at", "")])
    writer.writerow(["Student", report.get("student", "")])
    writer.writerow(["Theory hidden", "yes" if report.get("theory_hidden") else "no"])
    writer.writerow(["Input channel", report.get("channel_selection", {}).get("input_channel", "")])
    writer.writerow(["Output channel", report.get("channel_selection", {}).get("output_channel", "")])
    writer.writerow(["Student notes", report.get("notes", "")])
    writer.writerow([])
    writer.writerow(["Engineering metrics"])
    writer.writerow(["Metric", "Value", "Unit", "Raw"])
    for key in METRIC_FIELDS:
        if key not in METRIC_LABELS:
            continue
        label, unit = METRIC_LABELS[key]
        value = report.get("engineering_metrics", {}).get(key)
        writer.writerow([label, format_metric_value(key, value), unit, "" if value is None else value])
    uncertainty = report.get("engineering_metrics", {}).get("measurement_uncertainty")
    if isinstance(uncertainty, dict):
        for key, value in uncertainty.items():
            if isinstance(value, (str, int, float, bool)) or value is None:
                writer.writerow([f"Uncertainty: {key}", value, "", ""])
    writer.writerow([])
    if not report.get("theory_hidden") and report.get("theory_comparison"):
        comparison = report["theory_comparison"]
        writer.writerow(["Theory comparison"])
        for key in (
            "overall_status",
            "gain_mae_db",
            "gain_rmse_db",
            "phase_mae_deg",
            "phase_rmse_deg",
            "cutoff_deviation_hz",
            "cutoff_deviation_percent",
            "bandwidth_deviation_hz",
            "bandwidth_deviation_percent",
        ):
            writer.writerow([key, comparison.get(key)])
        engineering = comparison.get("engineering_deviations") or {}
        for key, entry in engineering.items():
            if isinstance(entry, dict):
                writer.writerow([f"deviation:{key}", entry.get("deviation"), entry.get("deviation_percent")])
        writer.writerow([])
    writer.writerow(["Measurement table"])
    writer.writerow([
        "Frequency Hz",
        "Frequency",
        "Gain dB",
        "Phase deg",
        "Confidence",
        "Reliable",
        "Anomalous",
        "Status",
        "Source",
        "Input channel",
        "Output channel",
        "Warnings",
    ])
    for row in report.get("measurement_table", []):
        writer.writerow([
            row.get("frequency_hz"),
            row.get("frequency_display"),
            row.get("gain_db"),
            row.get("phase_deg"),
            row.get("confidence"),
            "yes" if row.get("reliable") else "no",
            "yes" if row.get("anomalous") else "no",
            row.get("status"),
            row.get("source"),
            row.get("input_channel"),
            row.get("output_channel"),
            row.get("warnings"),
        ])
    writer.writerow([])
    writer.writerow(["Missing data warnings"])
    for warning in report.get("missing_data_warnings", []):
        writer.writerow(["Warning", warning])
    writer.writerow(["Next measurement suggestions"])
    writer.writerow(["Priority", "Kind", "Frequency Hz", "Frequency", "Basis", "Reason"])
    for item in report.get("next_measurement_suggestions", []):
        writer.writerow([
            item.get("priority"),
            item.get("kind"),
            item.get("frequency_hz"),
            format_frequency(item.get("frequency_hz")),
            item.get("basis"),
            item.get("reason"),
        ])
    writer.writerow([])
    writer.writerow(["Provenance"])
    writer.writerow(["Raw CSV stored", "no"])
    for source in report.get("provenance", {}).get("source_files", []):
        writer.writerow(["Source file", source.get("name"), source.get("size_bytes", ""), source.get("type", "")])
    for channel in report.get("provenance", {}).get("channels", []):
        writer.writerow(["Channel", channel.get("name"), channel.get("time_unit", ""), channel.get("voltage_unit", "")])
    return buffer.getvalue().encode("utf-8")


def _metric_rows(report):
    rows = []
    for key in METRIC_FIELDS:
        if key not in METRIC_LABELS:
            continue
        label, unit = METRIC_LABELS[key]
        value = report.get("engineering_metrics", {}).get(key)
        rows.append((label, format_metric_value(key, value), unit, "Not estimated" if value is None else ""))
    return rows


def report_html(report, png_bytes=None):
    title = html_escape(str(report.get("experiment_title", "Bode Report")))
    notes = html_escape(str(report.get("notes", ""))).replace("\n", "<br>")
    rows_html = "".join(
        f"<tr><td>{html_escape(label)}</td><td>{html_escape(value)}</td><td>{html_escape(unit)}</td><td>{html_escape(note)}</td></tr>"
        for label, value, unit, note in _metric_rows(report)
    )
    measurements_html = "".join(
        "<tr>"
        f"<td>{html_escape(str(row.get('frequency_display', '')))}</td>"
        f"<td>{html_escape(_fmt_number(row.get('gain_db')))}</td>"
        f"<td>{html_escape(_fmt_number(row.get('phase_deg')))}</td>"
        f"<td>{html_escape(str(round(100 * float(row.get('confidence', 0)))) + '%')}</td>"
        f"<td>{html_escape(str(row.get('status', '')))}</td>"
        f"<td>{html_escape(str(row.get('source', '')))}</td>"
        "</tr>"
        for row in report.get("measurement_table", [])
    )
    uncertainty = report.get("engineering_metrics", {}).get("measurement_uncertainty")
    uncertainty_html = ""
    if isinstance(uncertainty, dict):
        uncertainty_html = "".join(
            f"<tr><td>{html_escape(str(key))}</td><td>{html_escape(_fmt_number(value) if isinstance(value, (int, float)) else str(value))}</td></tr>"
            for key, value in uncertainty.items()
            if isinstance(value, (str, int, float, bool)) or value is None
        )
        uncertainty_html = (
            "<h2>Measurement uncertainty</h2><table><thead><tr><th>Quantity</th><th>Value</th></tr></thead>"
            f"<tbody>{uncertainty_html}</tbody></table>"
        )
    comparison_html = ""
    if not report.get("theory_hidden") and isinstance(report.get("theory_comparison"), dict):
        comparison = report["theory_comparison"]
        comparison_rows = [
            ("Overall status", comparison.get("overall_status", "—")),
            ("Gain MAE", f"{_fmt_number(comparison.get('gain_mae_db'))} dB"),
            ("Gain RMSE", f"{_fmt_number(comparison.get('gain_rmse_db'))} dB"),
            ("Phase MAE", f"{_fmt_number(comparison.get('phase_mae_deg'))}°"),
            ("Phase RMSE", f"{_fmt_number(comparison.get('phase_rmse_deg'))}°"),
            ("Cutoff deviation", f"{_fmt_number(comparison.get('cutoff_deviation_percent'))} %"),
            ("Bandwidth deviation", f"{_fmt_number(comparison.get('bandwidth_deviation_percent'))} %"),
        ]
        engineering_deviations = comparison.get("engineering_deviations") or {}
        for key, entry in engineering_deviations.items():
            if isinstance(entry, dict):
                comparison_rows.append(
                    (f"Deviation · {key}", f"{_fmt_number(entry.get('deviation'))} ({_fmt_number(entry.get('deviation_percent'))} %)")
                )
        comparison_html = (
            "<h2>Theory comparison</h2><table><thead><tr><th>Metric</th><th>Value</th></tr></thead><tbody>"
            + "".join(
                f"<tr><td>{html_escape(str(label))}</td><td>{html_escape(str(value))}</td></tr>"
                for label, value in comparison_rows
            )
            + "</tbody></table>"
        )
    warnings_html = "".join(
        f"<li>{html_escape(str(item))}</li>" for item in report.get("missing_data_warnings", [])
    )
    suggestions_html = "".join(
        f"<li><b>{html_escape(str(item.get('priority', '')).title())}</b> — "
        f"{html_escape(format_frequency(item.get('frequency_hz')))} · "
        f"{html_escape(str(item.get('reason', '')))} "
        f"<small>({html_escape(str(item.get('basis', '')))})</small></li>"
        for item in report.get("next_measurement_suggestions", [])
    )
    plot_html = ""
    if png_bytes:
        encoded = base64.b64encode(png_bytes).decode("ascii")
        plot_html = (
            "<h2>Magnitude and phase plots</h2>"
            f'<img class="plot" alt="Bode magnitude and phase plots" src="data:image/png;base64,{encoded}">'
        )
    theory_notice = (
        "<div class=\"notice\">Theory comparison is hidden in Exam mode until results are released.</div>"
        if report.get("theory_hidden")
        else ""
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>ScopeSense Bode Report — {title}</title>
<style>
body{{font:14px/1.5 Arial,Helvetica,sans-serif;color:#132f40;margin:32px auto;max-width:1050px;padding:0 24px}}
h1{{font-size:28px;margin:0 0 4px}}h2{{font-size:18px;border-bottom:2px solid #007569;padding-bottom:4px;margin-top:28px}}
table{{border-collapse:collapse;width:100%;margin:10px 0 18px}}th,td{{border:1px solid #d5e1e7;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#eef5f6;font-size:12px;text-transform:uppercase;letter-spacing:.5px}}small,.meta{{color:#536b7b}}
.notice{{background:#fff5de;color:#784407;border-radius:8px;padding:12px;margin:14px 0}}
.plot{{width:100%;max-width:980px;border:1px solid #d5e1e7;border-radius:8px}}
.toolbar{{margin:16px 0}}button{{background:#007569;color:white;border:0;border-radius:8px;padding:10px 16px;font-weight:600;cursor:pointer}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:16px}}@media(max-width:700px){{.grid{{grid-template-columns:1fr}}}}
@media print{{.toolbar{{display:none}}body{{margin:12mm;max-width:none}}h2{{page-break-after:avoid}}table{{page-break-inside:auto}}tr{{page-break-inside:avoid}}}}
</style></head><body>
<div class="toolbar"><button type="button" onclick="window.print()">Print / Save as PDF</button></div>
<h1>ScopeSense Experimental Bode Report</h1>
<p class="meta"><b>{title}</b> · Student {html_escape(str(report.get('student', '')))} · Generated {html_escape(str(report.get('generated_at', '')))}</p>
<p class="meta">Mode: {html_escape(str(report.get('policy', {}).get('mode', 'practice')))} · Input: {html_escape(str(report.get('channel_selection', {}).get('input_channel', '—')))} · Output: {html_escape(str(report.get('channel_selection', {}).get('output_channel', '—')))}</p>
{theory_notice}
<h2>Engineering metrics</h2>
<table><thead><tr><th>Metric</th><th>Value</th><th>Unit</th><th>Note</th></tr></thead><tbody>{rows_html}</tbody></table>
{uncertainty_html}
{plot_html}
{comparison_html}
<h2>Measurement table</h2>
<table><thead><tr><th>Frequency</th><th>Gain (dB)</th><th>Phase (°)</th><th>Confidence</th><th>Status</th><th>Source</th></tr></thead><tbody>{measurements_html}</tbody></table>
<h2>Student notes</h2><p>{notes or '<small>No notes recorded.</small>'}</p>
<h2>Missing data warnings and next measurements</h2>
<ul>{warnings_html or '<li>None.</li>'}</ul>
<ul>{suggestions_html or '<li>No additional measurement suggestions.</li>'}</ul>
<h2>Provenance</h2>
<p class="meta">Raw CSV files are not stored. Source files: {html_escape(', '.join(str(item.get('name', '')) for item in report.get('provenance', {}).get('source_files', [])) or 'none recorded')}.</p>
</body></html>"""


def _register_pdf_fonts():
    try:
        from matplotlib import get_data_path
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        if "BodeDeja" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(
                TTFont("BodeDeja", str(Path(get_data_path()) / "fonts/ttf/DejaVuSans.ttf"))
            )
            pdfmetrics.registerFont(
                TTFont("BodeDejaBold", str(Path(get_data_path()) / "fonts/ttf/DejaVuSans-Bold.ttf"))
            )
        return "BodeDeja", "BodeDejaBold"
    except Exception:
        return "Helvetica", "Helvetica-Bold"


def report_pdf(report, png_bytes=None):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    regular, bold = _register_pdf_fonts()

    def style(size=9.5, *, bold_font=False, color="#163345", space_after=4):
        return ParagraphStyle(
            "bode",
            fontName=bold if bold_font else regular,
            fontSize=size,
            leading=size * 1.35,
            textColor=colors.HexColor(color),
            spaceAfter=space_after,
        )

    def esc(value):
        return xml_escape(str(value if value is not None else "—")).replace("\n", "<br/>")

    title_style = style(19, bold_font=True, color="#10354a", space_after=3)
    heading_style = style(12.5, bold_font=True, color="#007569", space_after=6)
    body_style = style(9.5)
    small_style = style(8.5, color="#536b7b")
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=26,
        rightMargin=26,
        topMargin=26,
        bottomMargin=26,
        title="ScopeSense Experimental Bode Report",
        author="ScopeSense",
    )
    story = [
        Paragraph("ScopeSense Experimental Bode Report", title_style),
        Paragraph(esc(report.get("experiment_title", "")), style(12, bold_font=True)),
        Paragraph(
            esc(
                f"Student: {report.get('student', '')} · Generated: {report.get('generated_at', '')} · "
                f"Mode: {report.get('policy', {}).get('mode', 'practice')} · "
                f"Input: {report.get('channel_selection', {}).get('input_channel', '—')} · "
                f"Output: {report.get('channel_selection', {}).get('output_channel', '—')}"
            ),
            small_style,
        ),
        Spacer(1, 8),
    ]
    if report.get("theory_hidden"):
        story.append(
            Paragraph(
                "Theory comparison is hidden in Exam mode until results are released.",
                style(9.5, color="#784407"),
            )
        )
    story.append(Paragraph("Engineering metrics", heading_style))
    metric_data = [["Metric", "Value", "Unit", "Note"]]
    for label, value, unit, note in _metric_rows(report):
        metric_data.append([esc(label), esc(value), esc(unit), esc(note)])
    metric_table = Table(metric_data, repeatRows=1, colWidths=[210, 170, 90, 240])
    metric_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef5f6")),
        ("FONTNAME", (0, 0), (-1, 0), bold),
        ("FONTNAME", (0, 1), (-1, -1), regular),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d5e1e7")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.append(metric_table)
    story.append(Spacer(1, 8))
    uncertainty = report.get("engineering_metrics", {}).get("measurement_uncertainty")
    if isinstance(uncertainty, dict):
        lines = [
            f"{key}: {(_fmt_number(value) if isinstance(value, (int, float)) else value)}"
            for key, value in uncertainty.items()
            if isinstance(value, (str, int, float, bool)) or value is None
        ]
        story.append(Paragraph("Measurement uncertainty", heading_style))
        story.append(Paragraph(esc(" · ".join(lines)), small_style))
        story.append(Spacer(1, 8))
    if png_bytes:
        story.append(Paragraph("Magnitude and phase plots", heading_style))
        try:
            image = Image(ImageReader(io.BytesIO(png_bytes)), width=700, height=482)
            story.append(image)
            story.append(Spacer(1, 8))
        except Exception:
            pass
    if not report.get("theory_hidden") and isinstance(report.get("theory_comparison"), dict):
        comparison = report["theory_comparison"]
        story.append(Paragraph("Theory comparison", heading_style))
        rows = [
            ("Overall status", comparison.get("overall_status", "—")),
            ("Gain MAE / RMSE", f"{_fmt_number(comparison.get('gain_mae_db'))} / {_fmt_number(comparison.get('gain_rmse_db'))} dB"),
            ("Phase MAE / RMSE", f"{_fmt_number(comparison.get('phase_mae_deg'))} / {_fmt_number(comparison.get('phase_rmse_deg'))}°"),
            ("Cutoff deviation", f"{_fmt_number(comparison.get('cutoff_deviation_percent'))} %"),
            ("Bandwidth deviation", f"{_fmt_number(comparison.get('bandwidth_deviation_percent'))} %"),
        ]
        for key, entry in (comparison.get("engineering_deviations") or {}).items():
            if isinstance(entry, dict):
                rows.append((f"Deviation · {key}", f"{_fmt_number(entry.get('deviation'))} ({_fmt_number(entry.get('deviation_percent'))} %)"))
        comparison_table = Table(
            [[esc("Metric"), esc("Value")]] + [[esc(a), esc(b)] for a, b in rows],
            repeatRows=1,
            colWidths=[240, 470],
        )
        comparison_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef5f6")),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d5e1e7")),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        story.append(comparison_table)
        story.append(Spacer(1, 8))
    story.append(Paragraph("Measurement table", heading_style))
    measure_rows = [["Frequency", "Gain (dB)", "Phase (°)", "Confidence", "Status", "Source"]]
    for row in report.get("measurement_table", []):
        measure_rows.append([
            esc(row.get("frequency_display", "")),
            esc(_fmt_number(row.get("gain_db"))),
            esc(_fmt_number(row.get("phase_deg"))),
            esc(f"{round(100 * float(row.get('confidence', 0)))}%"),
            esc(row.get("status", "")),
            esc(row.get("source", "")),
        ])
    measure_table = Table(measure_rows, repeatRows=1, colWidths=[120, 100, 100, 90, 100, 260])
    measure_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef5f6")),
        ("FONTNAME", (0, 0), (-1, -1), regular),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d5e1e7")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(measure_table)
    story.append(Spacer(1, 8))
    story.append(Paragraph("Student notes", heading_style))
    story.append(Paragraph(esc(report.get("notes", "") or "No notes recorded."), body_style))
    story.append(Paragraph("Missing data warnings and next measurements", heading_style))
    for item in report.get("missing_data_warnings", []):
        story.append(Paragraph(f"• {esc(item)}", small_style))
    for item in report.get("next_measurement_suggestions", []):
        story.append(
            Paragraph(
                f"• {esc(str(item.get('priority', '')).title())}: {esc(format_frequency(item.get('frequency_hz')))} — {esc(item.get('reason', ''))}",
                small_style,
            )
        )
    story.append(Paragraph("Provenance", heading_style))
    sources = ", ".join(str(item.get("name", "")) for item in report.get("provenance", {}).get("source_files", []))
    story.append(
        Paragraph(
            f"Raw CSV files are not stored. Source files: {esc(sources or 'none recorded')}.",
            small_style,
        )
    )
    doc.build(story)
    return buffer.getvalue()


def render_report(report, export_format):
    """Return ``(content_bytes, content_type, extension, inline)``."""
    export_format = str(export_format or "json").strip().lower()
    if export_format == "json":
        return (
            json.dumps(report, indent=2, ensure_ascii=False).encode("utf-8"),
            "application/json",
            "json",
            False,
        )
    if export_format == "csv":
        return report_csv(report), "text/csv", "csv", False
    if export_format in ("html", "print", "pdf"):
        png = _plot_png(report)
        if export_format == "html" or export_format == "print":
            html = report_html(report, png)
            return html.encode("utf-8"), "text/html; charset=utf-8", "html", True
        return report_pdf(report, png), "application/pdf", "pdf", False
    raise ValueError("Report format must be json, csv, html or pdf.")

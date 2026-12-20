import math
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .analytics import latest
from .experiment_cases import target
from .policy import effective_policy
from .spice import UNITS

NAVY = "#10354a"
TEAL = "#00796e"
INK = "#163345"
MUTED = "#536b7b"
GRID = "#d5e1e7"
ALT_ROW = "#f2f7f8"
PAPER_TINT = "#f7fafb"

STATUS_STYLES = {
    "inside": ("Pass", "#1d7a5c"),
    "borderline": ("Borderline", "#b2750c"),
    "outside": ("Outside", "#bd3f34"),
    "pending": ("Pending", "#e7edf1"),
    "recorded": ("Recorded", "#2b6f94"),
}
STATUS_TEXT = {
    "pending": "#536b7b",
    "recorded": "#ffffff",
}


def font():
    from matplotlib import get_data_path

    if "Deja" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(
            TTFont("Deja", str(Path(get_data_path()) / "fonts/ttf/DejaVuSans.ttf"))
        )
    return "Deja"


def bold_font():
    from matplotlib import get_data_path

    if "DejaBold" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(
            TTFont("DejaBold", str(Path(get_data_path()) / "fonts/ttf/DejaVuSans-Bold.ttf"))
        )
    return "DejaBold"


def _style(size=10, color=INK, *, bold=False, leading=None, space_after=7, align=TA_LEFT):
    return ParagraphStyle(
        "report-text",
        fontName=bold_font() if bold else font(),
        fontSize=size,
        leading=leading or size * 1.36,
        textColor=colors.HexColor(color),
        spaceAfter=space_after,
        alignment=align,
    )


def p(txt, size=10, color=INK, *, bold=False, leading=None, space_after=7, align=TA_LEFT):
    return Paragraph(
        escape(str(txt)).replace("\n", "<br/>"),
        _style(size, color, bold=bold, leading=leading, space_after=space_after, align=align),
    )


def _table_base_style(header_bg=NAVY):
    return [
        ("FONTNAME", (0, 0), (-1, -1), font()),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(header_bg)),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), bold_font()),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.HexColor(ALT_ROW), colors.white]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.HexColor(NAVY)),
        ("LINEBELOW", (0, 1), (-1, -1), 0.35, colors.HexColor(GRID)),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor(GRID)),
    ]


def _fmt_number(value, unit="", precision=5):
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    text = f"{number:.{precision}g}"
    return f"{text} {unit}".strip()


def _fmt_voltage(value):
    if value is None:
        return "—"
    try:
        return f"{float(value):+.3f} V"
    except (TypeError, ValueError):
        return "—"


def _expected_value(sim, field):
    try:
        return target(sim, field)
    except (KeyError, TypeError, ValueError):
        return None


def _status_counts(readings, data):
    total = len(readings)
    recorded = 0
    passed = borderline = outside = 0
    for index in range(total):
        row = data.get(str(index))
        if not row:
            continue
        recorded += 1
        status = row.get("status")
        if status == "inside":
            passed += 1
        elif status == "borderline":
            borderline += 1
        elif status == "outside":
            outside += 1
    percent = round(100 * recorded / total) if total else 0
    score = round(100 * passed / total) if total else 0
    return {
        "total": total,
        "recorded": recorded,
        "passed": passed,
        "borderline": borderline,
        "outside": outside,
        "percent": percent,
        "score": score,
    }


def _mode_details(obj):
    try:
        pol = effective_policy(obj)
    except Exception:
        mode = str(getattr(obj, "mode", "practice") or "practice").lower()
        raw = getattr(obj, "policy", None) or {}
        pol = {
            "mode": mode,
            "results_released": bool(raw.get("results_released", mode != "exam")),
        }
    mode = "exam" if pol.get("mode") == "exam" else "practice"
    released = bool(pol.get("results_released", mode != "exam"))
    return mode, released


def _submission_label(dt):
    if not dt:
        return "Draft"
    try:
        local = timezone.localtime(dt)
    except (AttributeError, ValueError):
        local = dt
    return f"Submitted {local.strftime('%Y-%m-%d %H:%M')}"


def _report_date():
    return timezone.localdate().strftime("%Y-%m-%d")


def _add_footer(mode_label):
    def footer(canvas, doc):
        canvas.saveState()
        width, height = doc.pagesize
        canvas.setStrokeColor(colors.HexColor(GRID))
        canvas.setLineWidth(0.5)
        canvas.line(doc.leftMargin, 34, width - doc.rightMargin, 34)
        canvas.setFont(font(), 7.5)
        canvas.setFillColor(colors.HexColor(MUTED))
        canvas.drawString(doc.leftMargin, 23, f"ScopeSense · {mode_label} report")
        canvas.drawRightString(width - doc.rightMargin, 23, f"Page {doc.page}")
        canvas.restoreState()

    return footer


def _graph_points(series, log):
    points = []
    for item in series or []:
        try:
            x = float(item[0])
            y = float(item[1])
        except (IndexError, TypeError, ValueError):
            continue
        if not (math.isfinite(x) and math.isfinite(y)):
            continue
        if log:
            if x <= 0:
                continue
            x = math.log10(x)
        points.append((x, y))
    return points


def graph(sim, measured, log=False):
    """Draw a readable waveform or Bode chart with a reference/measured overlay."""
    width, height = 495, 152
    drawing = Drawing(width, height)
    reference = _graph_points(sim, log)
    recording = _graph_points(measured, log)
    all_points = reference + recording

    drawing.add(
        Rect(
            0,
            0,
            width,
            height,
            fillColor=colors.white,
            strokeColor=colors.HexColor(GRID),
            strokeWidth=0.6,
        )
    )
    if not all_points:
        drawing.add(
            String(
                width / 2,
                height / 2,
                "No recorded data",
                fontName=font(),
                fontSize=9,
                fillColor=colors.HexColor(MUTED),
                textAnchor="middle",
            )
        )
        return drawing

    xs = [point[0] for point in all_points]
    ys = [point[1] for point in all_points]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    if xmax - xmin < 1e-12:
        xmax = xmin + 1.0
    if ymax - ymin < 1e-12:
        pad = max(abs(ymax) * 0.1, 0.1)
        ymin -= pad
        ymax += pad
    else:
        pad = (ymax - ymin) * 0.08
        ymin -= pad
        ymax += pad

    left, right, bottom, top = 52, 478, 27, 137
    plot_w = right - left
    plot_h = top - bottom

    def sx(value):
        return left + (value - xmin) * plot_w / (xmax - xmin)

    def sy(value):
        return bottom + (value - ymin) * plot_h / (ymax - ymin)

    drawing.add(
        Rect(
            left,
            bottom,
            plot_w,
            plot_h,
            fillColor=colors.HexColor("#fbfdfd"),
            strokeColor=colors.HexColor(GRID),
            strokeWidth=0.6,
        )
    )
    for i in range(5):
        y = bottom + i * plot_h / 4
        drawing.add(Line(left, y, right, y, strokeColor=colors.HexColor(GRID), strokeWidth=0.35))
        label = ymin + (ymax - ymin) * i / 4
        drawing.add(
            String(
                left - 6,
                y - 2.5,
                f"{label:.3g}",
                fontName=font(),
                fontSize=7.2,
                fillColor=colors.HexColor(MUTED),
                textAnchor="end",
            )
        )
        x = left + i * plot_w / 4
        drawing.add(
            Line(x, bottom, x, top, strokeColor=colors.HexColor("#e8eff2"), strokeWidth=0.35)
        )
        value = xmin + (xmax - xmin) * i / 4
        if log:
            tick = f"{10**value:.3g}"
        else:
            tick = f"{value * 1000:.3g}"
        drawing.add(
            String(
                x,
                10,
                tick,
                fontName=font(),
                fontSize=7.2,
                fillColor=colors.HexColor(MUTED),
                textAnchor="middle",
            )
        )

    if ymin < 0 < ymax:
        zero_y = sy(0)
        drawing.add(
            Line(
                left,
                zero_y,
                right,
                zero_y,
                strokeColor=colors.HexColor("#9fb3bd"),
                strokeWidth=0.6,
            )
        )

    if len(reference) > 1:
        drawing.add(
            PolyLine(
                [coord for x_value, y_value in reference for coord in (sx(x_value), sy(y_value))],
                strokeColor=colors.HexColor(TEAL),
                strokeWidth=1.7,
                strokeLineJoin=1,
            )
        )
    if len(recording) > 1:
        drawing.add(
            PolyLine(
                [coord for x_value, y_value in recording for coord in (sx(x_value), sy(y_value))],
                strokeColor=colors.HexColor("#df7a22"),
                strokeWidth=1.7,
                strokeLineJoin=1,
            )
        )
    if len(recording) <= 120:
        for x_value, y_value in recording:
            drawing.add(
                Circle(
                    sx(x_value),
                    sy(y_value),
                    2.2,
                    fillColor=colors.HexColor("#df7a22"),
                    strokeColor=colors.white,
                    strokeWidth=0.4,
                )
            )

    legend = []
    if reference:
        legend.append(("Reference", TEAL))
    if recording:
        legend.append(("Recorded" if not reference else "Measured", "#df7a22"))
    if legend:
        box_h = 8 + 11 * len(legend)
        box_w = 78
        box_x = right - box_w - 6
        box_y = top - box_h - 5
        drawing.add(
            Rect(
                box_x,
                box_y,
                box_w,
                box_h,
                fillColor=colors.white,
                strokeColor=colors.HexColor(GRID),
                strokeWidth=0.5,
            )
        )
        for index, (label, color) in enumerate(legend):
            row_y = box_y + box_h - 9 - index * 11
            drawing.add(
                Line(
                    box_x + 6,
                    row_y,
                    box_x + 17,
                    row_y,
                    strokeColor=colors.HexColor(color),
                    strokeWidth=1.8,
                )
            )
            drawing.add(
                String(
                    box_x + 21,
                    row_y - 2.5,
                    label,
                    fontName=font(),
                    fontSize=7,
                    fillColor=colors.HexColor(INK),
                )
            )
    return drawing


def _measurement_table(lab_or_exp, data, hide):
    rows = (
        [["Measurement", "Measured", "Status"]]
        if hide
        else [["Measurement", "Expected", "Measured", "Error", "Status"]]
    )
    status_rows = []
    for index, field in enumerate(lab_or_exp.readings):
        metric = field["metric"]
        unit = UNITS.get(metric, field.get("unit", ""))
        label = field["label"] + (
            f" at {field['frequency']:g} Hz" if field.get("frequency") else ""
        )
        value = data.get(str(index))
        if hide:
            status = "recorded" if value else "pending"
            rows.append(
                [
                    p(label, 9, space_after=0),
                    _fmt_number(value.get("value"), unit) if value else "—",
                    STATUS_STYLES[status][0],
                ]
            )
            status_rows.append((len(rows) - 1, status))
        else:
            expected = _expected_value(lab_or_exp.simulation or {}, field)
            raw_status = value.get("status") if value else "pending"
            if raw_status not in STATUS_STYLES:
                raw_status = "pending"
            rows.append(
                [
                    p(label, 9, space_after=0),
                    _fmt_number(expected, unit),
                    _fmt_number(value.get("value"), unit) if value else "—",
                    f"{value['error']:.2f}%"
                    if value and value.get("error") is not None
                    else "—",
                    STATUS_STYLES[raw_status][0],
                ]
            )
            status_rows.append((len(rows) - 1, raw_status))

    col_widths = [265, 138, 104] if hide else [158, 104, 100, 68, 77]
    status_col = 2 if hide else 4
    table = Table(rows, colWidths=col_widths, repeatRows=1, hAlign="LEFT")
    commands = _table_base_style()
    numeric_start = 1
    commands.extend(
        [
            ("ALIGN", (numeric_start, 1), (status_col - 1, -1), "CENTER"),
            ("ALIGN", (status_col, 0), (status_col, -1), "CENTER"),
            ("FONTNAME", (status_col, 1), (status_col, -1), bold_font()),
            ("FONTSIZE", (status_col, 1), (status_col, -1), 8),
            ("LEFTPADDING", (0, 1), (0, -1), 7),
        ]
    )
    for row_index, raw_status in status_rows:
        background = STATUS_STYLES[raw_status][1]
        commands.extend(
            [
                ("BACKGROUND", (status_col, row_index), (status_col, row_index), colors.HexColor(background)),
                (
                    "TEXTCOLOR",
                    (status_col, row_index),
                    (status_col, row_index),
                    colors.HexColor(STATUS_TEXT.get(raw_status, "#ffffff")),
                ),
            ]
        )
    table.setStyle(TableStyle(commands))
    return table


def _device_region_style(rows, region_col):
    commands = _table_base_style(header_bg="#2b5c6f")
    commands.extend(
        [
            ("ALIGN", (3, 1), (-1, -1), "CENTER"),
            ("ALIGN", (region_col, 0), (region_col, -1), "CENTER"),
        ]
    )
    region_tints = {
        "Active": "#dff3e8",
        "Saturation": "#fff0cf",
        "Cutoff": "#f6e3e1",
        "Triode": "#fff0cf",
        "Reverse": "#f6e3e1",
        "Reverse-active": "#f6e3e1",
    }
    for index, row in enumerate(rows[1:], 1):
        region = row[2]
        tint = region_tints.get(region)
        if tint:
            commands.extend(
                [
                    ("BACKGROUND", (region_col, index), (region_col, index), colors.HexColor(tint)),
                    ("FONTNAME", (region_col, index), (region_col, index), bold_font()),
                ]
            )
    return TableStyle(commands)


def _ee_summary(sim):
    ee = (sim or {}).get("ee") or {}
    devices = ee.get("devices") or []
    notes = [str(note) for note in (ee.get("notes") or []) if str(note).strip()]
    if not devices and not notes:
        return []
    bjt = [d for d in devices if "vbe" in d or "vce" in d]
    mos = [d for d in devices if "vgs" in d or "vds" in d]

    blocks = [p("EE DC operating region", 11, TEAL, bold=True, space_after=5)]
    if bjt:
        rows = [["Device", "Model", "Region", "Vbe (V)", "Vce (V)"]]
        for device in bjt:
            rows.append(
                [
                    str(device.get("name", "—")),
                    str(device.get("model", "—")),
                    str(device.get("region", "—")),
                    _fmt_voltage(device.get("vbe")),
                    _fmt_voltage(device.get("vce")),
                ]
            )
        table = Table(rows, colWidths=[105, 112, 120, 85, 85], repeatRows=1, hAlign="LEFT")
        table.setStyle(_device_region_style(rows, 2))
        blocks.append(table)
        blocks.append(Spacer(1, 5))
    if mos:
        rows = [["Device", "Model", "Region", "Vgs (V)", "Vds (V)"]]
        for device in mos:
            rows.append(
                [
                    str(device.get("name", "—")),
                    str(device.get("model", "—")),
                    str(device.get("region", "—")),
                    _fmt_voltage(device.get("vgs")),
                    _fmt_voltage(device.get("vds")),
                ]
            )
        table = Table(rows, colWidths=[105, 112, 120, 85, 85], repeatRows=1, hAlign="LEFT")
        table.setStyle(_device_region_style(rows, 2))
        blocks.append(table)
        blocks.append(Spacer(1, 5))
    if notes:
        blocks.append(p("Operating-point notes: " + " ".join(notes), 8.5, MUTED, space_after=0))
    return [KeepTogether(blocks), Spacer(1, 8)]


def _cover_metadata(rows):
    data = []
    for label, value, label2, value2 in rows:
        data.append(
            [
                p(label, 7.5, MUTED, bold=True, space_after=0),
                p(value, 9.5, INK, bold=True, space_after=0),
                p(label2, 7.5, MUTED, bold=True, space_after=0),
                p(value2, 9.5, INK, bold=True, space_after=0),
            ]
        )
    table = Table(data, colWidths=[80, 173, 84, 170], hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), font()),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#eef4f6")),
                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#eef4f6")),
                ("BACKGROUND", (1, 0), (1, -1), colors.white),
                ("BACKGROUND", (3, 0), (3, -1), colors.white),
                ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor(GRID)),
                ("INNERGRID", (0, 0), (-1, -1), 0.35, colors.HexColor(GRID)),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return table


def _cover_banner(tag, hide):
    banner_text = (
        "SCOPESENSE / EXAM SUBMISSION (RESULTS PENDING RELEASE)"
        if hide
        else f"SCOPESENSE / {tag}"
    )
    banner = Table(
        [[p(banner_text, 9, "#ffffff", bold=True, space_after=0)]],
        colWidths=[507],
        hAlign="LEFT",
    )
    banner.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(NAVY)),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return banner


def _chart_block(title, reference, measured, log):
    parts = [p(title, 9.5, INK, bold=True, space_after=4), graph(reference, measured, log)]
    parts.append(Spacer(1, 9))
    return KeepTogether(parts)


def _signal_check(analysis):
    if not analysis or not analysis.get("label"):
        return []
    advice = " ".join(str(item) for item in (analysis.get("advice") or []))
    text = "Signal check · " + str(analysis["label"])
    if advice:
        text += "  —  " + advice
    metrics = "    ".join(
        f"{key}: {value:.4g}"
        for key, value in (analysis.get("metrics") or {}).items()
        if value is not None
    )
    items = [p(text, 9.5)]
    if metrics:
        items.append(p(metrics, 8.5, MUTED))
    return [KeepTogether(items), Spacer(1, 4)]


def report(lab, s, *, hide_expected=False):
    mode, released = _mode_details(lab)
    hide = bool(hide_expected) or (mode == "exam" and not released)
    mode_label = "Exam" if mode == "exam" else "Practice"
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=(595, 842),
        leftMargin=44,
        rightMargin=44,
        topMargin=48,
        bottomMargin=48,
        title=lab.title,
    )

    data = latest(s)
    counts = _status_counts(lab.readings, data)
    submission = _submission_label(getattr(s, "submitted_at", None))
    if hide:
        summary_row = (
            "Progress",
            f"{counts['percent']}%",
            "Submission",
            submission,
        )
    else:
        summary_row = (
            "Score",
            f"{counts['passed']} / {counts['total']} Pass ({counts['score']}%)",
            "Submission",
            submission,
        )


    items = [
        KeepTogether(
            [
                _cover_banner("LAB REPORT", hide),
                Spacer(1, 8),
                p(lab.title, 22, NAVY, bold=True, leading=27, space_after=5),
                p(
                    (
                        f"Single experiment report  ·  Mode: {mode_label}"
                        if not hide
                        else f"Single experiment submission  ·  Mode: {mode_label}"
                    ),
                    10,
                    MUTED,
                    space_after=12,
                ),
                _cover_metadata(
                    [
                        (
                            "Student",
                            s.student.username,
                            "Date",
                            _report_date(),
                        ),
                        (
                            "Mode",
                            mode_label,
                            "Completion",
                            f"{counts['recorded']} / {counts['total']} "
                            f"({counts['percent']}%)",
                        ),
                        summary_row,
                    ]
                ),
                Spacer(1, 12),
            ]
        )
    ]

    if not hide and getattr(lab, "summary", ""):
        items.append(p(lab.summary, 9.5, MUTED, space_after=10))

    measurement_heading = p("Measurement results", 12, TEAL, bold=True, space_after=5)
    measurement_table = _measurement_table(lab, data, hide)
    if counts["total"] <= 18:
        items.append(KeepTogether([measurement_heading, measurement_table, Spacer(1, 10)]))
    else:
        items.extend([measurement_heading, measurement_table, Spacer(1, 10)])

    sim = lab.simulation or {}
    analysis = s.analysis or {}
    bode = s.bode or []
    if hide:
        for title, measured, log in [
            ("Recorded waveform (V vs time)", analysis.get("wave", []), False),
            ("Recorded Bode points (dB vs Hz)", bode, True),
        ]:
            if len(measured) > 1:
                items.append(_chart_block(title, [], measured, log))
    else:
        wave = sim.get("wave") or []
        ac = sim.get("ac") or []
        measured_wave = analysis.get("wave", [])
        if wave or len(measured_wave) > 1:
            note = "Teal reference, orange measured" if measured_wave else "Reference only"
            items.append(
                _chart_block(
                    f"Output voltage (V) vs time (ms)  /  {note}",
                    wave,
                    measured_wave,
                    False,
                )
            )
        if ac:
            note = "Teal reference, orange measured" if bode else "Reference only"
            items.append(
                _chart_block(
                    f"AC gain (dB) vs frequency (Hz)  /  {note}",
                    ac,
                    bode,
                    True,
                )
            )
        items.extend(_ee_summary(sim))
        items.extend(_signal_check(analysis))

    items.extend(
        [
            KeepTogether(
                [
                    p("Student interpretation", 12, TEAL, bold=True, space_after=5),
                    p(s.notes or "No interpretation entered."),
                ]
            )
        ]
    )
    footer = _add_footer(mode_label)
    doc.build(items, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def assignment_report(assignment, user, *, hide_expected=False):
    """Generate one unified PDF report covering every section of a multi-section lab."""
    from .models import AssignmentProgress, Session

    mode, released = _mode_details(assignment)
    hide = bool(hide_expected) or (mode == "exam" and not released)
    mode_label = "Exam" if mode == "exam" else "Practice"
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=(595, 842),
        leftMargin=44,
        rightMargin=44,
        topMargin=48,
        bottomMargin=48,
        title=assignment.title,
    )

    progress = AssignmentProgress.objects.filter(assignment=assignment, student=user).first()
    sections = [
        sec
        for sec in assignment.sections.select_related("experiment").order_by("order", "id")
        if sec.experiment.simulation and not sec.incomplete_reason
    ]

    section_sessions = []
    total_recorded = total_readings = total_passed = total_borderline = total_outside = 0
    for idx, sec in enumerate(sections, 1):
        exp = sec.experiment
        sess = Session.objects.filter(lab=exp, student=user).first()
        data = latest(sess) if sess else {}
        counts = _status_counts(exp.readings, data)
        total_recorded += counts["recorded"]
        total_readings += counts["total"]
        total_passed += counts["passed"]
        total_borderline += counts["borderline"]
        total_outside += counts["outside"]
        section_sessions.append((idx, sec, exp, sess, data, counts))

    completion_pct = round(100 * total_recorded / total_readings) if total_readings else 0
    score_pct = round(100 * total_passed / total_readings) if total_readings else 0
    submission = _submission_label(progress.submitted_at if progress else None)

    completion_label = (
        "Completion",
        f"{total_recorded} / {total_readings} readings ({completion_pct}%)",
    )
    if hide:
        cover_rows = [
            ("Student", user.username, "Date", _report_date()),
            ("Mode", mode_label, "Sections", str(len(sections))),
            (*completion_label, "Submission", submission),
        ]
    else:
        cover_rows = [
            ("Student", user.username, "Date", _report_date()),
            ("Mode", mode_label, "Sections", str(len(sections))),
            (*completion_label, "Submission", submission),
            (
                "Score",
                f"{total_passed} / {total_readings} Pass ({score_pct}%)",
                "Recorded",
                f"{total_recorded} / {total_readings}",
            ),
        ]

    cover = [
        _cover_banner("MULTI-SECTION LAB REPORT", hide),
        Spacer(1, 8),
        p(assignment.title, 22, NAVY, bold=True, leading=27, space_after=5),
        p(
            (
                f"{len(sections)} section{'s' if len(sections) != 1 else ''} report"
                f"  ·  Mode: {mode_label}"
            )
            if not hide
            else (
                f"{len(sections)} section{'s' if len(sections) != 1 else ''} submission"
                f"  ·  Mode: {mode_label}"
            ),
            10,
            MUTED,
            space_after=12,
        ),
        _cover_metadata(cover_rows),
        Spacer(1, 12),
    ]
    if not hide and assignment.summary:
        cover.append(p(assignment.summary, 9.5, MUTED, space_after=10))

    overview_heading = p("Section overview", 12, TEAL, bold=True, space_after=5)
    if hide:
        overview = [["Section", "Source", "Recorded"]]
        for idx, sec, exp, sess, data, counts in section_sessions:
            ref_loc = " · ".join(
                part
                for part in (
                    sec.figure,
                    f"p. {sec.source_page}" if sec.source_page else "",
                )
                if part
            )
            overview.append(
                [
                    p(f"{idx}. {sec.title}", 8.5, space_after=0),
                    p(ref_loc or "—", 8, space_after=0),
                    f"{counts['recorded']} / {counts['total']}",
                ]
            )
        ov_widths = [265, 140, 102]
    else:
        overview = [
            ["Section", "Source", "Completed", "Pass", "Borderline", "Outside", "Signal check"]
        ]
        for idx, sec, exp, sess, data, counts in section_sessions:
            ref_loc = " · ".join(
                part
                for part in (
                    sec.figure,
                    f"p. {sec.source_page}" if sec.source_page else "",
                )
                if part
            )
            overview.append(
                [
                    p(f"{idx}. {sec.title}", 8.5, space_after=0),
                    p(ref_loc or "—", 8, space_after=0),
                    f"{counts['recorded']} / {counts['total']}",
                    str(counts["passed"]),
                    str(counts["borderline"]),
                    str(counts["outside"]),
                    (sess.analysis.get("label", "—") if sess and sess.analysis else "—"),
                ]
            )
        ov_widths = [149, 96, 52, 32, 58, 51, 69]
    ov_table = Table(overview, colWidths=ov_widths, repeatRows=1, hAlign="LEFT")
    ov_commands = _table_base_style()
    ov_commands.extend(
        [
            ("ALIGN", (2, 1), (-1, -1), "CENTER"),
            ("FONTSIZE", (0, 0), (-1, -1), 7.5),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]
    )
    if not hide:
        ov_commands.extend(
            [
                ("TEXTCOLOR", (3, 1), (3, -1), colors.HexColor(STATUS_STYLES["inside"][1])),
                ("TEXTCOLOR", (4, 1), (4, -1), colors.HexColor(STATUS_STYLES["borderline"][1])),
                ("TEXTCOLOR", (5, 1), (5, -1), colors.HexColor(STATUS_STYLES["outside"][1])),
                ("FONTNAME", (3, 1), (5, -1), bold_font()),
            ]
        )
    ov_table.setStyle(TableStyle(ov_commands))
    if len(sections) <= 12:
        cover.extend([KeepTogether([overview_heading, ov_table]), Spacer(1, 10)])
    else:
        cover.extend([overview_heading, ov_table, Spacer(1, 10)])
    items = [KeepTogether(cover)]

    for idx, sec, exp, sess, data, counts in section_sessions:
        items.append(PageBreak())
        meta_parts = [f"Section {idx}"]
        if sec.figure:
            meta_parts.append(sec.figure)
        if sec.source_page:
            meta_parts.append(f"p. {sec.source_page}")
        section_header = [
            p("  ·  ".join(meta_parts).upper(), 8.5, TEAL, bold=True, space_after=3),
            p(sec.title, 16, NAVY, bold=True, leading=20, space_after=5),
        ]
        if not hide and exp.summary:
            section_header.append(p(exp.summary, 9, MUTED, space_after=5))
        if hide:
            section_header.append(
                p(
                    f"Recorded {counts['recorded']} / {counts['total']} measurements · {submission}",
                    8.5,
                    MUTED,
                    space_after=8,
                )
            )
        else:
            section_header.append(
                p(
                    f"{counts['passed']} Pass · {counts['borderline']} Borderline · "
                    f"{counts['outside']} Outside · {counts['recorded']} / {counts['total']} "
                    f"recorded",
                    8.5,
                    MUTED,
                    space_after=8,
                )
            )

        measurement_table = _measurement_table(exp, data, hide)
        if counts["total"] <= 14:
            items.append(KeepTogether([*section_header, measurement_table, Spacer(1, 10)]))
        else:
            items.extend(section_header)
            items.extend([measurement_table, Spacer(1, 10)])

        sim = exp.simulation or {}
        analysis = (sess.analysis if sess else {}) or {}
        bode = (sess.bode or []) if sess else []
        if hide:
            for title, measured, log in [
                ("Recorded waveform (V vs time)", analysis.get("wave", []), False),
                ("Recorded Bode points (dB vs Hz)", bode, True),
            ]:
                if len(measured) > 1:
                    items.append(_chart_block(title, [], measured, log))
        else:
            wave = sim.get("wave") or []
            ac = sim.get("ac") or []
            measured_wave = analysis.get("wave", [])
            if wave or len(measured_wave) > 1:
                note = "Teal reference, orange measured" if measured_wave else "Reference only"
                items.append(
                    _chart_block(
                        f"Output voltage (V) vs time (ms)  /  {note}",
                        wave,
                        measured_wave,
                        False,
                    )
                )
            if ac:
                note = "Teal reference, orange measured" if bode else "Reference only"
                items.append(
                    _chart_block(
                        f"AC gain (dB) vs frequency (Hz)  /  {note}",
                        ac,
                        bode,
                        True,
                    )
                )
            items.extend(_ee_summary(sim))
            items.extend(_signal_check(analysis))

        if sess and (sess.notes or "").strip():
            items.append(
                KeepTogether(
                    [
                        p("Section notes", 10, TEAL, bold=True, space_after=3),
                        p(sess.notes.strip(), 9),
                    ]
                )
            )
        items.append(Spacer(1, 10))

    notes_text = (progress.notes if progress and progress.notes else "") or (
        "No overall discussion entered."
    )
    items.append(
        KeepTogether(
            [
                p("Overall lab discussion & interpretation", 13, TEAL, bold=True, space_after=5),
                p(notes_text),
            ]
        )
    )
    footer = _add_footer(mode_label)
    doc.build(items, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()

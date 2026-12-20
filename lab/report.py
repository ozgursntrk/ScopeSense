import math
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.graphics.shapes import Drawing, Line, PolyLine, String
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .analytics import latest
from .experiment_cases import target
from .spice import UNITS


def font():
    from matplotlib import get_data_path

    if "Deja" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(
            TTFont("Deja", str(Path(get_data_path()) / "fonts/ttf/DejaVuSans.ttf"))
        )
    return "Deja"


def graph(sim, measured, log=False):
    d = Drawing(495, 124)
    points = [[((math.log10(x) if log else x), y) for x, y, *_ in arr] for arr in (sim, measured)]
    xs, ys = zip(*(points[0] + points[1]))
    xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)

    def x(a):
        return 48 + (a - xmin) * 425 / max(xmax - xmin, 1e-12)

    def y(a):
        return 21 + (a - ymin) * 89 / max(ymax - ymin, 1e-12)

    for i in range(5):
        z = 21 + i * 89 / 4
        d.add(Line(48, z, 473, z, strokeColor=colors.HexColor("#dae4e9")))
        d.add(
            String(
                42,
                z - 3,
                f"{min(ys) + (max(ys) - min(ys)) * i / 4:.3g}",
                fontName=font(),
                fontSize=8,
                textAnchor="end",
            )
        )
    for arr, col in zip(points, ("#008275", "#e58225")):
        if len(arr) > 1:
            d.add(
                PolyLine(
                    [v for a, b in arr for v in (x(a), y(b))],
                    strokeColor=colors.HexColor(col),
                    strokeWidth=1.5,
                )
            )
        if log and col == "#e58225":
            from reportlab.graphics.shapes import Circle

            for a, b in arr:
                d.add(
                    Circle(
                        x(a),
                        y(b),
                        2.6,
                        fillColor=colors.HexColor(col),
                        strokeColor=None,
                    )
                )
    for i in range(5):
        v = min(xs) + (max(xs) - min(xs)) * i / 4
        d.add(
            String(
                x(v),
                6,
                f"{10**v:.3g}" if log else f"{v * 1000:.3g}",
                fontName=font(),
                fontSize=8,
                textAnchor="middle",
            )
        )
    return d


def report(lab, s, *, hide_expected=False):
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

    def p(txt, size=10, color="#163345"):
        return Paragraph(
            escape(str(txt)).replace("\n", "<br/>"),
            ParagraphStyle(
                "text",
                fontName=font(),
                fontSize=size,
                leading=size * 1.36,
                textColor=colors.HexColor(color),
                spaceAfter=7,
            ),
        )

    data = latest(s)
    if hide_expected:
        rows = [["Measurement", "Measured", "Status"]]
        for i, f in enumerate(lab.readings):
            key = f["metric"]
            v = data.get(str(i))
            unit = " " + UNITS[key]
            rows.append(
                [
                    p(f["label"] + (f" at {f['frequency']:g} Hz" if f.get("frequency") else ""), 9),
                    f"{v['value']:.5g}" + unit if v else "—",
                    "recorded" if v else "pending",
                ]
            )
        col_widths = [260, 141, 100]
    else:
        rows = [["Measurement", "Expected", "Measured", "Error", "Status"]]
        for i, f in enumerate(lab.readings):
            key = f["metric"]
            v = data.get(str(i))
            unit = " " + UNITS[key]
            rows.append(
                [
                    p(f["label"] + (f" at {f['frequency']:g} Hz" if f.get("frequency") else ""), 9),
                    f"{target(lab.simulation, f):.5g}" + unit,
                    f"{v['value']:.5g}" + unit if v else "—",
                    f"{v['error']:.2f}%" if v and v["error"] is not None else "—",
                    v["status"] if v else "pending",
                ]
            )
        col_widths = [154, 104, 100, 66, 77]
    table = Table(rows, colWidths=col_widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), font()),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#10354a")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, -1),
                    [colors.HexColor("#eff6f6"), colors.white],
                ),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    header_tag = (
        "SCOPESENSE     /     EXAM SUBMISSION (RESULTS PENDING RELEASE)"
        if hide_expected
        else "SCOPESENSE     /     LAB REPORT DRAFT"
    )
    subtitle = (
        f"{s.student.username}    ·    {timezone.localdate()}    ·    Exam mode"
        if hide_expected
        else f"{s.student.username}    ·    {timezone.localdate()}    ·    ngspice reference"
    )
    items = [
        p(header_tag, 10, "#00796e"),
        p(lab.title, 21),
        p(subtitle),
        table,
        Spacer(1, 14),
    ]
    sim = lab.simulation
    if hide_expected:
        # Never include simulated reference curves in an unreleased exam report.
        for title, measured, log in [
            ("Recorded waveform (V vs ms)", s.analysis.get("wave", []), False),
            ("Recorded Bode points (dB vs Hz)", s.bode, True),
        ]:
            if len(measured) > 1:
                items.append(KeepTogether([p(title, 10), graph([], measured, log), Spacer(1, 10)]))
    else:
        for title, a, b, log in [
            (
                "Output voltage (V) vs time (ms)",
                sim["wave"],
                s.analysis.get("wave", []),
                False,
            ),
            ("AC gain (dB) vs frequency (Hz)", sim["ac"], s.bode, True),
        ]:
            items.append(
                KeepTogether(
                    [
                        p(
                            title
                            + (
                                "    /    Teal reference, orange measured"
                                if b
                                else "    /    Reference only"
                            ),
                            10,
                        ),
                        graph(a, b, log),
                        Spacer(1, 10),
                    ]
                )
            )
        if s.analysis and s.analysis.get("label"):
            items.append(
                p("Signal check · " + s.analysis["label"] + "  —  " + " ".join(s.analysis["advice"]))
            )
            items.append(
                p(
                    "    ".join(
                        f"{key}: {v:.4g}"
                        for key, v in (s.analysis.get("metrics") or {}).items()
                        if v is not None
                    ),
                    9,
                )
            )
    items.extend(
        [
            p("Student interpretation", 13, "#00796e"),
            p(s.notes or "No interpretation entered."),
        ]
    )
    doc.build(items)
    return buf.getvalue()


def assignment_report(assignment, user, *, hide_expected=False):
    """Generate one unified PDF report covering every section of a multi-section lab."""
    from .models import AssignmentProgress, Session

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

    def p(txt, size=10, color="#163345"):
        return Paragraph(
            escape(str(txt)).replace("\n", "<br/>"),
            ParagraphStyle(
                "text",
                fontName=font(),
                fontSize=size,
                leading=size * 1.36,
                textColor=colors.HexColor(color),
                spaceAfter=7,
            ),
        )

    progress = AssignmentProgress.objects.filter(assignment=assignment, student=user).first()
    sections = [
        sec
        for sec in assignment.sections.select_related("experiment").order_by("order", "id")
        if sec.experiment.simulation and not sec.incomplete_reason
    ]

    status_tag = (
        f"Submitted {timezone.localtime(progress.submitted_at).strftime('%Y-%m-%d %H:%M')}"
        if progress and progress.submitted_at
        else "Draft"
    )
    items = [
        p(
            "SCOPESENSE     /     EXAM MULTI-SECTION SUBMISSION (RESULTS PENDING RELEASE)"
            if hide_expected
            else "SCOPESENSE     /     MULTI-SECTION LAB REPORT",
            10,
            "#00796e",
        ),
        p(assignment.title, 21),
        p(
            f"{user.username}    ·    {timezone.localdate()}    ·    "
            f"{len(sections)} section{'s' if len(sections) != 1 else ''}    ·    {status_tag}"
        ),
    ]

    # Overview table across all sections
    overview = (
        [["Section", "Source", "Recorded"]]
        if hide_expected
        else [["Section", "Source", "Completed", "Outside", "Signal check"]]
    )
    section_sessions = []
    for idx, sec in enumerate(sections, 1):
        exp = sec.experiment
        sess = Session.objects.filter(lab=exp, student=user).first()
        data = latest(sess) if sess else {}
        outside = sum(1 for v in data.values() if v["status"] == "outside")
        ref_loc = " · ".join(
            part for part in (sec.figure, f"p. {sec.source_page}" if sec.source_page else "") if part
        )
        if hide_expected:
            overview.append(
                [p(f"{idx}. {sec.title}", 9), ref_loc or "—", f"{len(data)} / {len(exp.readings)}"]
            )
        else:
            overview.append(
                [
                    p(f"{idx}. {sec.title}", 9),
                    ref_loc or "—",
                    f"{len(data)} / {len(exp.readings)}",
                    str(outside),
                    sess.analysis.get("label", "—") if sess and sess.analysis else "—",
                ]
            )
        section_sessions.append((idx, sec, exp, sess, data))

    ov_table = Table(
        overview,
        colWidths=[275, 130, 96] if hide_expected else [185, 86, 70, 58, 102],
        repeatRows=1,
    )
    ov_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), font()),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#10354a")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, -1),
                    [colors.HexColor("#eff6f6"), colors.white],
                ),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    items.extend([ov_table, Spacer(1, 14)])

    for idx, sec, exp, sess, data in section_sessions:
        meta_parts = [f"Section {idx}"]
        if sec.figure:
            meta_parts.append(sec.figure)
        if sec.source_page:
            meta_parts.append(f"p. {sec.source_page}")
        items.append(p("  ·  ".join(meta_parts).upper(), 9, "#00796e"))
        items.append(p(sec.title, 15, "#10354a"))
        if exp.summary:
            items.append(p(exp.summary, 9, "#536b7b"))

        if hide_expected:
            rows = [["Measurement", "Measured", "Status"]]
            for i, f in enumerate(exp.readings):
                key = f["metric"]
                v = data.get(str(i))
                unit = " " + UNITS[key]
                rows.append(
                    [
                        p(
                            f["label"] + (f" at {f['frequency']:g} Hz" if f.get("frequency") else ""),
                            9,
                        ),
                        f"{v['value']:.5g}" + unit if v else "—",
                        "recorded" if v else "pending",
                    ]
                )
            table = Table(rows, colWidths=[260, 141, 100], repeatRows=1)
        else:
            rows = [["Measurement", "Expected", "Measured", "Error", "Status"]]
            for i, f in enumerate(exp.readings):
                key = f["metric"]
                v = data.get(str(i))
                unit = " " + UNITS[key]
                rows.append(
                    [
                        p(
                            f["label"] + (f" at {f['frequency']:g} Hz" if f.get("frequency") else ""),
                            9,
                        ),
                        f"{target(exp.simulation, f):.5g}" + unit,
                        f"{v['value']:.5g}" + unit if v else "—",
                        f"{v['error']:.2f}%" if v and v["error"] is not None else "—",
                        v["status"] if v else "pending",
                    ]
                )
            table = Table(rows, colWidths=[154, 104, 100, 66, 77], repeatRows=1)
        table.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, -1), font()),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#10354a")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    (
                        "ROWBACKGROUNDS",
                        (0, 1),
                        (-1, -1),
                        [colors.HexColor("#eff6f6"), colors.white],
                    ),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        items.extend([table, Spacer(1, 10)])

        sim = exp.simulation
        analysis = sess.analysis if sess else {}
        bode = sess.bode if sess else []
        if hide_expected:
            for title, measured, log in [
                ("Recorded waveform (V vs ms)", analysis.get("wave", []), False),
                ("Recorded Bode points (dB vs Hz)", bode, True),
            ]:
                if len(measured) > 1:
                    items.append(
                        KeepTogether([p(title, 9), graph([], measured, log), Spacer(1, 8)])
                    )
        else:
            for title, a, b, log in [
                (
                    "Output voltage (V) vs time (ms)",
                    sim.get("wave", []),
                    analysis.get("wave", []),
                    False,
                ),
                ("AC gain (dB) vs frequency (Hz)", sim.get("ac", []), bode, True),
            ]:
                if a:
                    items.append(
                        KeepTogether(
                            [
                                p(
                                    title
                                    + (
                                        "    /    Teal reference, orange measured"
                                        if b
                                        else "    /    Reference only"
                                    ),
                                    9,
                                ),
                                graph(a, b, log),
                                Spacer(1, 8),
                            ]
                        )
                    )
            if analysis and analysis.get("label"):
                items.append(
                    p(
                        "Signal check · "
                        + analysis["label"]
                        + "  —  "
                        + " ".join(analysis.get("advice", [])),
                        9,
                    )
                )
        if sess and sess.notes.strip():
            items.append(p("Section notes: " + sess.notes.strip(), 9))
        items.append(Spacer(1, 12))

    items.extend(
        [
            p("Overall lab discussion & interpretation", 13, "#00796e"),
            p((progress.notes if progress and progress.notes else "") or "No overall discussion entered."),
        ]
    )
    doc.build(items)
    return buf.getvalue()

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


def report(lab, s):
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
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    items = [
        p("SCOPESENSE     /     LAB REPORT DRAFT", 10, "#00796e"),
        p(lab.title, 21),
        p(f"{s.student.username}    ·    {timezone.localdate()}    ·    ngspice reference"),
        table,
        Spacer(1, 14),
    ]
    sim = lab.simulation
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
    if s.analysis:
        items.append(
            p("Signal check · " + s.analysis["label"] + "  —  " + " ".join(s.analysis["advice"]))
        )
        items.append(
            p(
                "    ".join(
                    f"{key}: {v:.4g}" for key, v in s.analysis["metrics"].items() if v is not None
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

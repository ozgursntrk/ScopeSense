"""Infer two common BJT topologies from the positions of printed PDF labels.

This is a circuit-family hypothesis. It does not trace wires, consult a handout
catalog, read scans or infer unknown component values.
"""

import ctypes
import re
from math import hypot

import pypdfium2 as pdf

from .assistant import PDF_LOCK
from .spice import scalar


def tokens(raw, number):
    """Preserve individual text objects including subscript labels and unit glyphs."""
    result = []
    with PDF_LOCK, pdf.PdfDocument(raw) as doc:
        page = doc[number - 1]
        tp = page.get_textpage()
        for obj in page.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_TEXT]):
            if len(result) >= 1200:
                return []
            size = pdf.raw.FPDFTextObj_GetText(obj, tp, None, 0)
            if not 2 < size <= 64:
                continue
            buf = ctypes.create_string_buffer(size)
            pdf.raw.FPDFTextObj_GetText(
                obj, tp, ctypes.cast(buf, ctypes.POINTER(ctypes.c_ushort)), size
            )
            s = re.sub(r"[\x00\s]", "", buf.raw.decode("utf-16-le", "replace"))
            s = s.replace("Ω", "Ω").replace("μ", "u").replace("µ", "u")
            if s:
                x, y, right, _ = obj.get_bounds()
                result.append((s, x, y, right))
    return result


def labels(parts):
    """Rejoin adjacent runs, e.g. R + subscript C or 4.7 + µ + F."""
    for text, x, y, right in parts:
        if not re.match(r"^(R|C|V|β|\d)", text):
            continue
        for _ in range(4):
            nearby = [
                p
                for p in parts
                if right - 1.3 <= p[1] <= right + 3 and abs(p[2] - y) < 4.5 and p[3] > right + 0.4
            ]
            if not nearby:
                break
            next_text, _, _, right = min(nearby, key=lambda p: abs(right - p[1]))
            text += next_text
        yield text, x, y


def infer(runs):
    printed = list(labels(runs))
    for supply, x, y in printed:
        v = re.fullmatch(r"VCC=\+?(\d+(?:\.\d+)?)V", supply, re.I)
        if not v or not 0 < float(v[1]) < 100:
            continue
        # Work in a local region below the positive rail and above the next supply.
        bottom = max([y - 130] + [b for s, _, b in printed if s.startswith("VCC=") and b < y - 8])
        region = [(s, a, b) for s, a, b in printed if abs(a - x) < 140 and bottom < b <= y + 5]
        names = {}
        values = []
        models = []
        for s, a, b in region:
            if re.fullmatch(r"R[12CESL]|CC[IO]", s.upper()):
                names.setdefault(s.upper(), []).append((a, b))
            m = re.fullmatch(r"(\d+(?:\.\d+)?[pnumk]?)(Ω|F)", s)
            if m and scalar(m[1]) > 0:
                values.append((m[1], m[2], a, b))
            if s in ("β=200", "β=300"):
                models.append("Q" + s[2:])
        bias = {"RC", "RE", "R1", "R2"}
        stage = bias | {"RS", "RL", "CCI", "CCO"}
        keys = set(names)
        if keys not in (bias, stage) or any(len(points) != 1 for points in names.values()):
            continue
        # Require the two vertical divider and collector-emitter pairs.
        pos = {k: points[0] for k, points in names.items()}
        if (
            any(
                abs(pos[u][0] - pos[d][0]) > 18 or pos[u][1] - pos[d][1] < 18
                for u, d in (("R1", "R2"), ("RC", "RE"))
            )
            or pos["RC"][0] <= pos["R1"][0]
        ):
            continue
        found = {}
        used = set()
        for key, (a, b) in pos.items():
            unit = "Ω" if key[0] == "R" else "F"
            choices = sorted(
                (hypot(a - c, b - d), idx)
                for idx, (_, u, c, d) in enumerate(values)
                if u == unit and 5 <= b - d <= 23 and abs(a - c) <= 15
            )
            if not choices or (len(choices) > 1 and choices[1][0] - choices[0][0] < 3):
                break
            idx = choices[0][1]
            if idx in used:
                break
            used.add(idx)
            found[key] = values[idx][0]
        if set(found) != keys or len(used) != len(values):
            continue
        ac = keys == stage
        collector = "c" if ac else "out"
        model = models[0] if len(models) == 1 else "QNPN"
        net = ["V1 in 0 0", f"VCC vcc 0 {v[1]}"] if ac else [f"V1 vcc 0 {v[1]}"]
        net.extend(
            [
                f"R1 vcc b {found['R1']}",
                f"R2 b 0 {found['R2']}",
                f"RC vcc {collector} {found['RC']}",
                f"RE e 0 {found['RE']}",
                f"Q1 {collector} b e {model}",
            ]
        )
        if ac:
            net.extend(
                [
                    f"RS in x {found['RS']}",
                    f"CI x b {found['CCI']}",
                    f"CO c out {found['CCO']}",
                    f"RL out 0 {found['RL']}",
                ]
            )
        note = (
            "Assumed a divider-biased NPN stage from printed label positions. "
            "Verify every wire, transistor model, drive and probe position. "
            + (
                "The 1 kHz, 10 mV peak drive is a demo setting."
                if ac
                else "V1 perturbs the supply by 10 mV peak at 1 kHz for a sensitivity check."
            )
        )
        return {
            "title": "AC-coupled common emitter" if ac else "Voltage-divider BJT bias",
            "summary": note,
            "netlist": "\n".join(net),
            "config": {
                "source": "V1",
                "output": "out",
                "waveform": "sine",
                "frequency": 1000,
                "amplitude": 0.01,
            },
            "readings": [
                {"metric": m, "label": label}
                for m, label in (
                    [("gain", "Small-signal gain"), ("vpp", "Output swing")]
                    if ac
                    else [("dc", "Quiescent collector voltage")]
                )
            ],
            "uncertainties": [note],
        }


def from_page(raw, number, text):
    if not re.search(r"\bBJT\b|common.emitter|voltage.divider bias", text, re.I):
        return None
    try:
        return infer(tokens(raw, number))
    except (pdf.PdfiumError, ValueError, IndexError, AttributeError):
        return None

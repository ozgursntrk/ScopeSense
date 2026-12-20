"""Page geometry from PDF paths, images and text, including nested Form XObjects.

PDF viewers flatten figures through Form XObjects, clip paths, curve operators and
shared drawing layers.  Reading only top-level path objects misses a large share
of real university handouts, so this module composes ancestor matrices, splits
subpaths and flattens cubic Beziers into page-space polylines.  Coordinates stay
in PDF points (origin bottom-left) to match the rest of the offline tracer.
"""

import ctypes
import re
from math import hypot

import pypdfium2 as pdf

from .assistant import PDF_LOCK

RAW = pdf.raw
_MAX_DEPTH = 12
_MAX_STROKES = 6000
_CURVE_STEPS = 8


def _matrix(obj):
    """Compose an object's matrix with every enclosing Form XObject."""
    m = obj.get_matrix()
    container = getattr(obj, "container", None)
    while container is not None and getattr(container, "type", None) == RAW.FPDF_PAGEOBJ_FORM:
        m = m.multiply(container.get_matrix())
        container = getattr(container, "container", None)
    return m


def _ancestor_matrix(obj):
    container = getattr(obj, "container", None)
    matrix = None
    while container is not None and getattr(container, "type", None) == RAW.FPDF_PAGEOBJ_FORM:
        fm = container.get_matrix()
        matrix = fm if matrix is None else matrix.multiply(fm)
        container = getattr(container, "container", None)
    return matrix


def _color(obj, stroke=True):
    getter = RAW.FPDFPageObj_GetStrokeColor if stroke else RAW.FPDFPageObj_GetFillColor
    r, g, b, a = (ctypes.c_uint() for _ in range(4))
    try:
        if getter(obj, r, g, b, a):
            return (r.value, g.value, b.value, a.value)
    except (AttributeError, OSError):
        pass
    return None


def _bezier(p0, p1, p2, p3, steps=_CURVE_STEPS):
    points = []
    for i in range(1, steps + 1):
        t = i / steps
        u = 1 - t
        points.append(
            (
                u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
                u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1],
            )
        )
    return points


def _path_strokes(obj):
    n = RAW.FPDFPath_CountSegments(obj)
    if n < 2:
        return []
    matrix = _matrix(obj)
    segments = []
    for i in range(n):
        seg = RAW.FPDFPath_GetPathSegment(obj, i)
        x, y = ctypes.c_float(), ctypes.c_float()
        if not RAW.FPDFPathSegment_GetPoint(seg, x, y):
            break
        kind = RAW.FPDFPathSegment_GetType(seg)
        close = bool(RAW.FPDFPathSegment_GetClose(seg))
        control = None
        if kind == RAW.FPDF_SEGMENT_BEZIERTO:
            c1, c2 = RAW.FS_POINTF(), RAW.FS_POINTF()
            if RAW.FPDFPath_GetBezierControlPoints(obj, i, ctypes.byref(c1), ctypes.byref(c2)):
                control = (
                    matrix.on_point(c1.x, c1.y),
                    matrix.on_point(c2.x, c2.y),
                )
        segments.append((kind, matrix.on_point(x.value, y.value), close, control))
    fill_mode, stroke_mode = ctypes.c_int(), ctypes.c_int()
    try:
        RAW.FPDFPath_GetDrawMode(obj, ctypes.byref(fill_mode), ctypes.byref(stroke_mode))
    except (AttributeError, OSError):
        fill_mode, stroke_mode = ctypes.c_int(1), ctypes.c_int(1)
    width = ctypes.c_float()
    try:
        RAW.FPDFPageObj_GetStrokeWidth(obj, ctypes.byref(width))
    except (AttributeError, OSError):
        pass
    stroke_color = _color(obj, True) if stroke_mode.value else None
    fill_color = _color(obj, False) if fill_mode.value else None
    strokes = []
    current, closed, curved, start = [], False, False, None
    for kind, point, close, control in segments:
        if kind == RAW.FPDF_SEGMENT_MOVETO:
            if len(current) >= 2:
                strokes.append((current, closed, curved))
            current, closed, curved = [point], False, False
            start = point
        elif kind == RAW.FPDF_SEGMENT_LINETO:
            if not current:
                current, start = [point], point
            current.append(point)
        elif kind == RAW.FPDF_SEGMENT_BEZIERTO:
            if control is None:
                # The first two BezierTo records only carry the control points.
                continue
            if not current:
                continue
            current.extend(_bezier(current[-1], *control, point))
            curved = True
        if close:
            closed = True
            if current and start is not None and hypot(current[-1][0] - start[0], current[-1][1] - start[1]) > 0.05:
                current.append(start)
    if len(current) >= 2:
        strokes.append((current, closed, curved))
    result = []
    for points, closed, curved in strokes:
        # Rounding to 0.05 pt keeps endpoints of separately drawn wires aligned.
        rounded = []
        for x, y in points:
            p = (round(x, 2), round(y, 2))
            if not rounded or rounded[-1] != p:
                rounded.append(p)
        if len(rounded) < 2:
            continue
        xs = [p[0] for p in rounded]
        ys = [p[1] for p in rounded]
        result.append(
            {
                "points": tuple(rounded),
                "closed": closed,
                "curved": curved,
                "filled": fill_mode.value != 0,
                "stroked": stroke_mode.value != 0,
                "stroke": stroke_color,
                "fill": fill_color,
                "width": round(width.value, 2),
                "bbox": (min(xs), min(ys), max(xs), max(ys)),
            }
        )
    return result


def _transform_rect(matrix, rect):
    if matrix is None:
        return rect
    x0, y0, x1, y1 = rect
    corners = (
        matrix.on_point(x0, y0),
        matrix.on_point(x0, y1),
        matrix.on_point(x1, y0),
        matrix.on_point(x1, y1),
    )
    return (
        min(p[0] for p in corners),
        min(p[1] for p in corners),
        max(p[0] for p in corners),
        max(p[1] for p in corners),
    )


def _text_runs(page):
    textpage = page.get_textpage()
    runs = []
    for obj in page.get_objects(max_depth=_MAX_DEPTH, filter=[RAW.FPDF_PAGEOBJ_TEXT]):
        if len(runs) >= 4000:
            break
        size = RAW.FPDFTextObj_GetText(obj, textpage, None, 0)
        if not 2 < size <= 256:
            continue
        buf = ctypes.create_string_buffer(size)
        RAW.FPDFTextObj_GetText(
            obj, textpage, ctypes.cast(buf, ctypes.POINTER(ctypes.c_ushort)), size
        )
        text = re.sub(r"[\x00\s]", "", buf.raw.decode("utf-16-le", "replace"))
        text = text.replace("Ω", "Ω").replace("μ", "u").replace("µ", "u")
        if not text:
            continue
        rect = _transform_rect(_ancestor_matrix(obj), obj.get_bounds())
        if rect[2] - rect[0] <= 0 and rect[3] - rect[1] <= 0:
            continue
        runs.append(
            {
                "text": text,
                "bbox": rect,
                "size": round(rect[3] - rect[1], 2),
                "level": getattr(obj, "level", 0),
            }
        )
    return runs


def _image_entries(page):
    images = []
    for obj in page.get_objects(max_depth=_MAX_DEPTH, filter=[RAW.FPDF_PAGEOBJ_IMAGE]):
        try:
            rect = _transform_rect(_ancestor_matrix(obj), obj.get_bounds())
        except (AttributeError, ValueError, pdf.PdfiumError):
            continue
        if rect[2] <= rect[0] or rect[3] <= rect[1]:
            continue
        images.append({"bbox": rect, "area": (rect[2] - rect[0]) * (rect[3] - rect[1])})
    images.sort(key=lambda entry: entry["area"], reverse=True)
    return images


def extract(raw, number):
    """Return page geometry dictionaries; never raises for empty pages."""
    if not isinstance(number, int) or number < 1:
        return {"width": 0.0, "height": 0.0, "strokes": [], "labels": [], "images": []}
    with PDF_LOCK, pdf.PdfDocument(raw) as doc:
        if number > len(doc):
            return {"width": 0.0, "height": 0.0, "strokes": [], "labels": [], "images": []}
        page = doc[number - 1]
        width, height = page.get_size()
        strokes = []
        for obj in page.get_objects(max_depth=_MAX_DEPTH, filter=[RAW.FPDF_PAGEOBJ_PATH]):
            if len(strokes) >= _MAX_STROKES:
                break
            try:
                strokes.extend(_path_strokes(obj))
            except (ValueError, RuntimeError, OSError, pdf.PdfiumError):
                continue
        labels = _text_runs(page)
        images = _image_entries(page)
    return {
        "width": round(width, 2),
        "height": round(height, 2),
        "strokes": strokes,
        "labels": labels,
        "images": images,
    }

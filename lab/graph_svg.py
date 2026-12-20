"""Graph-driven schematic views.

The reconstructed view keeps the exact source page coordinates from the shared
Circuit Graph while drawing clean vector symbols, wires, junctions and printed
labels.  The optimized view delegates to the general auto-layout renderer using
the same graph's exported SPICE rows.
"""

import math
from html import escape

from .spice import parse as parse_spice

INK = "#15364b"
TEAL = "#00796d"
ACCENT = "#a24b19"


def _stroke_points(stroke):
    return [(float(p[0]), float(p[1])) for p in stroke.get("points", [])]


def _polyline(points, *, closed=False, color=INK, width=1.6, fill="none"):
    if not points:
        return ""
    pts = list(points)
    if closed and pts[0] != pts[-1]:
        pts.append(pts[0])
    attr = " ".join(f"{x:g},{y:g}" for x, y in pts)
    fill_attr = f' fill="{fill}"' if fill and fill != "none" else ' fill="none"'
    return (
        f'<polyline points="{attr}" stroke="{color}" stroke-width="{width:g}" '
        f'stroke-linecap="round" stroke-linejoin="round"{fill_attr}/>'
    )


def _component_stroke_ids(component):
    ids = []
    for evidence in component.get("evidence", []):
        if not isinstance(evidence, dict):
            continue
        for key in ("stroke", "gate", "channel", "cathode_bar"):
            value = evidence.get(key)
            if isinstance(value, int) and value >= 0 and value not in ids:
                ids.append(value)
        if evidence.get("kind") == "stroke-id":
            value = evidence.get("id")
            if isinstance(value, int) and value >= 0 and value not in ids:
                ids.append(value)
    return ids


def _label_size(box):
    height = max(1.0, box[3] - box[1])
    return max(6.5, min(16.0, round(height * 1.05, 2)))


def reconstructed_svg(graph, *, margin=16.0):
    """Render a source-layout-preserving SVG from one Circuit Graph."""
    figure = graph.get("figure", {})
    bbox = figure.get("bbox") or [0.0, 0.0, 400.0, 300.0]
    x0, y0, x1, y1 = (float(v) for v in bbox)
    width = max(1.0, x1 - x0) + 2 * margin
    height = max(1.0, y1 - y0) + 2 * margin

    def transform(point):
        return (
            round(float(point[0]) - x0 + margin, 2),
            round(y1 - float(point[1]) + margin, 2),
        )

    def transform_box(box):
        left, top = transform((box[0], box[3]))
        right, bottom = transform((box[2], box[1]))
        return left, top, right, bottom

    source = graph.get("source", {})
    strokes = source.get("strokes", [])
    wire_stroke_ids = set()
    for wire in graph.get("wires", []):
        for evidence in wire.get("evidence", []):
            if evidence.get("kind") == "wire-segment":
                value = evidence.get("stroke")
                if isinstance(value, int) and value >= 0:
                    wire_stroke_ids.add(value)

    claimed = set()
    for component in graph.get("components", []):
        claimed.update(_component_stroke_ids(component))
    parts = []
    # Unclaimed source strokes: ground bars, supply marks, connector outlines...
    for index, stroke in enumerate(strokes):
        if index in claimed or index in wire_stroke_ids:
            continue
        pts = [transform(p) for p in _stroke_points(stroke)]
        if not pts:
            continue
        parts.append(
            _polyline(
                pts,
                closed=bool(stroke.get("closed")),
                color=INK,
                width=1.5,
            )
        )

    # Wires from the shared graph, colored as electrical nets.
    for wire in graph.get("wires", []):
        pts = [transform(p) for p in wire.get("points", [])]
        parts.append(_polyline(pts, color=TEAL, width=1.6))

    # Semantic component groups with stable data attributes.
    for component in graph.get("components", []):
        ident = str(component.get("id", ""))
        kind = str(component.get("kind", ""))
        pins = component.get("pins", [])
        nodes = [str(pin.get("net") or "?") for pin in pins]
        ids = _component_stroke_ids(component)
        claimed.update(ids)
        group_parts = []
        for stroke_id in ids:
            if not 0 <= stroke_id < len(strokes):
                continue
            stroke = strokes[stroke_id]
            pts = [transform(p) for p in _stroke_points(stroke)]
            if not pts:
                continue
            group_parts.append(
                _polyline(
                    pts,
                    closed=bool(stroke.get("closed")),
                    color=INK,
                    width=max(1.2, min(2.4, float(stroke.get("width") or 1.5))),
                    fill="#f4fafb" if stroke.get("filled") and stroke.get("closed") else "none",
                )
            )
        if not group_parts:
            # Fallback symbol if a recognizer did not preserve source strokes.
            points = [transform(pin["point"]) for pin in pins if pin.get("point")]
            if kind in ("V", "I") and len(points) >= 2:
                cx = (points[0][0] + points[1][0]) / 2
                cy = (points[0][1] + points[1][1]) / 2
                rr = max(6.0, min(15.0, math.dist(points[0], points[1]) / 3.0))
                group_parts.append(
                    f'<circle cx="{cx:g}" cy="{cy:g}" r="{rr:g}" fill="#f4fafb" '
                    f'stroke="{INK}" stroke-width="1.6"/>'
                )
            elif len(points) >= 2:
                group_parts.append(_polyline(points, color=INK, width=1.6))
        if group_parts:
            parts.append(
                f'<g data-element="{escape(ident)}" data-kind="{escape(kind)}" '
                f'data-nodes="{escape(" ".join(nodes))}">'
                + "".join(group_parts)
                + "</g>"
            )

    # Verified junction dots.
    for junction in graph.get("junctions", []):
        if junction.get("kind") not in ("dot", "inferred-crossing", "ground-symbol"):
            continue
        point = transform(junction["point"])
        parts.append(
            f'<circle cx="{point[0]:g}" cy="{point[1]:g}" r="2.6" fill="{TEAL}" stroke="none"/>'
        )

    # Printed labels and values at their source positions.
    for label in graph.get("labels", []):
        box = label.get("bbox")
        text = str(label.get("text") or "")
        if not box or not text:
            continue
        left, top, _, _ = transform_box(box)
        size = _label_size(box)
        parts.append(
            f'<text x="{left:g}" y="{top + size:g}" fill="{INK}" stroke="none" '
            f'font-family="Arial" font-size="{size:g}" text-anchor="start">'
            f"{escape(text)}</text>"
        )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:g}" height="{height:g}" '
        f'viewBox="0 0 {width:g} {height:g}">'
        f'<g fill="none" stroke-linejoin="round" stroke-linecap="round">'
        + "".join(parts)
        + "</g></svg>"
    )


def optimized_svg(graph):
    """Render an auto-routed view from the same graph's exported rows."""
    from .schematics_general import general_svg

    rows = graph.get("rows") or []
    if not rows:
        return reconstructed_svg(graph)
    try:
        parsed = parse_spice("\n".join(rows), allow_missing=True)
    except ValueError:
        return reconstructed_svg(graph)
    try:
        return general_svg(parsed)
    except (ValueError, KeyError, ZeroDivisionError):
        return reconstructed_svg(graph)


def graph_views(graph):
    return {
        "reconstructed": reconstructed_svg(graph),
        "optimized": optimized_svg(graph),
    }

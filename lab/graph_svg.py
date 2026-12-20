"""Graph-driven schematic views.

The reconstructed view keeps the exact source page coordinates from the shared
Circuit Graph while drawing clean vector symbols, wires, junctions and printed
labels.  The optimized view delegates to the general auto-layout renderer using
the same graph's exported SPICE rows.

Both the shared graph and the review screen keep low-confidence or inferred
connections explicit: `graph_issues` turns unknowns, inferred crossings,
healed wire gaps and warnings into a short list that is also highlighted in
yellow on the reconstructed SVG.
"""

import math
import re
from html import escape

from .spice import parse as parse_spice

INK = "#15364b"
TEAL = "#00796d"
ACCENT = "#a24b19"
WARN_INK = "#8a5a00"
WARN_STROKE = "#c98a00"
WARN_FILL = "#ffd84d"
LOW_COMPONENT_CONFIDENCE = 0.75
LOW_WIRE_CONFIDENCE = 0.75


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


def _point_list(value):
    points = []
    for point in value or []:
        try:
            if len(point) < 2:
                continue
            x, y = float(point[0]), float(point[1])
        except (TypeError, ValueError):
            continue
        if math.isfinite(x) and math.isfinite(y):
            points.append([round(x, 2), round(y, 2)])
    return points


def _component_box(component):
    box = component.get("bbox")
    if isinstance(box, (list, tuple)) and len(box) == 4:
        try:
            x0, y0, x1, y1 = (float(v) for v in box)
            if all(math.isfinite(v) for v in (x0, y0, x1, y1)):
                return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
        except (TypeError, ValueError):
            pass
    points = [
        pin.get("point")
        for pin in component.get("pins", [])
        if isinstance(pin, dict) and pin.get("point")
    ]
    if not points:
        return None
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return [min(xs), min(ys), max(xs), max(ys)]


def _components_near_points(graph, points, *, tol=4.0):
    if not points:
        return []
    found = []
    for component in graph.get("components", []):
        ident = str(component.get("id") or "")
        if not ident:
            continue
        near = False
        for pin in component.get("pins", []):
            point = pin.get("point") if isinstance(pin, dict) else None
            if not point:
                continue
            try:
                if any(
                    math.hypot(float(point[0]) - p[0], float(point[1]) - p[1]) <= tol
                    for p in points
                ):
                    near = True
                    break
            except (TypeError, ValueError, IndexError):
                continue
        if not near:
            box = _component_box(component)
            if box:
                for px, py in points:
                    if box[0] - tol <= px <= box[2] + tol and box[1] - tol <= py <= box[3] + tol:
                        near = True
                        break
        if near:
            found.append(ident)
    return found


def graph_issues(graph):
    """Short, structured review warnings derived from one Circuit Graph.

    Includes unknown values/connections, inferred feedback crossings, healed
    wire gaps, low-confidence symbols and graph-level warnings.  The result is
    JSON-serialisable and doubles as the highlight list for the reconstructed
    and optimized SVG views.
    """
    if not isinstance(graph, dict):
        return []
    issues = []
    seen = set()
    components = {
        str(component.get("id")): component
        for component in graph.get("components", [])
        if isinstance(component, dict) and component.get("id")
    }

    def push(issue):
        message = str(issue.get("message") or "").strip()
        if not message:
            return
        points = _point_list(issue.get("points"))
        component = str(issue.get("component") or "").strip()
        related = [str(c) for c in issue.get("components") or [] if str(c).strip()]
        if component and component not in related:
            related.insert(0, component)

        def rounded(points_value):
            return tuple(tuple(round(float(v), 1) for v in p) for p in points_value or [])

        key = (
            str(issue.get("kind") or "review"),
            message,
            component,
            rounded(points),
        )
        if key in seen:
            return
        seen.add(key)
        item = {
            "kind": str(issue.get("kind") or "review"),
            "message": message,
            "severity": "warn",
        }
        if component:
            item["component"] = component
        if related:
            item["components"] = related
        if points:
            item["points"] = points
        issues.append(item)

    covered_components = set()
    unknown_points = []

    def mention_component(message):
        matches = [
            ident
            for ident in components
            if re.search(rf"\b{re.escape(ident)}\b", message)
        ]
        return matches[0] if len(matches) == 1 else ""

    for unknown in graph.get("unknowns", []):
        if not isinstance(unknown, dict):
            continue
        message = str(unknown.get("message") or "").strip()
        if not message:
            continue
        points = _point_list(unknown.get("points"))
        component = str(unknown.get("component") or "").strip()
        if not component and not points:
            component = mention_component(message)
        related = _components_near_points(graph, points)
        if component and component not in related:
            related.insert(0, component)
        push(
            {
                "kind": unknown.get("kind") or "unknown",
                "message": message,
                "component": component,
                "components": related,
                "points": points,
            }
        )
        if component:
            covered_components.add(component)
        related_set = set(related)
        covered_components.update(related_set)
        unknown_points.extend(points)

    def near_known_point(point):
        try:
            px, py = float(point[0]), float(point[1])
        except (TypeError, ValueError, IndexError):
            return False
        return any(
            math.hypot(px - q[0], py - q[1]) <= 1.5
            for q in unknown_points
        )

    for junction in graph.get("junctions", []):
        if not isinstance(junction, dict):
            continue
        kind = str(junction.get("kind") or "")
        verified = junction.get("verified", True)
        if kind != "inferred-crossing" and verified:
            continue
        point = _point_list([junction.get("point")]) if junction.get("point") else []
        if kind == "inferred-crossing" and point and near_known_point(point[0]):
            # The graph already records this crossing as an explicit unknown.
            continue
        point_text = (
            f" at ({point[0][0]:.1f}, {point[0][1]:.1f})" if point else ""
        )
        message = junction.get("message") or (
            f"Bare wire crossing{point_text} was inferred as a connection; "
            "verify the missing junction dot."
        )
        related = _components_near_points(graph, point)
        push(
            {
                "kind": "inferred_crossing" if kind == "inferred-crossing" else "unverified_junction",
                "message": str(message),
                "components": related,
                "points": point,
            }
        )
        if related:
            covered_components.update(related)
        unknown_points.extend(point)

    wire_gaps = []
    gap_points = []
    gap_components = []
    for index, wire in enumerate(graph.get("wires", []), 1):
        if not isinstance(wire, dict):
            continue
        evidence = wire.get("evidence") or []
        inferred_gap = any(
            isinstance(item, dict) and item.get("kind") == "inferred-wire-gap"
            for item in evidence
        )
        try:
            confidence = float(wire.get("confidence", 1.0))
        except (TypeError, ValueError):
            confidence = 1.0
        if not inferred_gap and confidence >= LOW_WIRE_CONFIDENCE:
            continue
        points = _point_list(wire.get("points"))
        related = _components_near_points(graph, points)
        if related:
            covered_components.update(related)
        if inferred_gap:
            wire_gaps.append(index)
            gap_components.extend(related)
            if points:
                gap_points.append(
                    [
                        round((points[0][0] + points[-1][0]) / 2, 2),
                        round((points[0][1] + points[-1][1]) / 2, 2),
                    ]
                )
            continue
        push(
            {
                "kind": "low_confidence_wire",
                "message": f"Wire segment {index} was traced with {confidence:.0%} confidence; verify the route.",
                "components": related,
                "points": points,
            }
        )
    if wire_gaps:
        push(
            {
                "kind": "inferred_wire_gap",
                "message": (
                    "A small wire gap was bridged automatically; verify this connection."
                    if len(wire_gaps) == 1
                    else f"{len(wire_gaps)} small wire gaps were bridged automatically; verify these connections."
                ),
                "components": sorted(set(gap_components)),
                "points": gap_points,
            }
        )

    for component in graph.get("components", []):
        if not isinstance(component, dict) or not component.get("id"):
            continue
        ident = str(component["id"])
        if ident in covered_components:
            continue
        try:
            confidence = float(component.get("confidence", 1.0))
        except (TypeError, ValueError):
            confidence = 1.0
        inferred = bool(component.get("inferred"))
        if confidence >= LOW_COMPONENT_CONFIDENCE and not inferred:
            continue
        kind = str(component.get("kind") or "component")
        message = (
            f"{ident} ({kind}) was inferred from the drawing; verify its pins, value and polarity."
            if inferred
            else f"{ident} ({kind}) was recognized with {confidence:.0%} confidence; verify its pins, value and polarity."
        )
        push(
            {
                "kind": "inferred_component" if inferred else "low_confidence_component",
                "message": message,
                "component": ident,
                "components": [ident],
            }
        )
        covered_components.add(ident)

    for warning in graph.get("warnings", []):
        text = str(warning or "").strip()
        if text:
            push({"kind": "warning", "message": text})

    return issues


def reconstructed_svg(graph, *, margin=16.0):
    """Render a source-layout-preserving SVG from one Circuit Graph."""
    figure = graph.get("figure", {})
    bbox = figure.get("bbox") or [0.0, 0.0, 400.0, 300.0]
    x0, y0, x1, y1 = (float(v) for v in bbox)
    width = max(1.0, x1 - x0) + 2 * margin
    height = max(1.0, y1 - y0) + 2 * margin
    issues = graph_issues(graph)

    flagged_components = set()
    flagged_points = {}
    for issue in issues:
        if issue.get("component"):
            flagged_components.add(issue["component"])
        for ident in issue.get("components") or []:
            flagged_components.add(ident)
        if issue.get("points"):
            for point in issue["points"]:
                key = (round(point[0], 1), round(point[1], 1))
                flagged_points.setdefault(key, issue)

    def transform(point):
        return (
            round(float(point[0]) - x0 + margin, 2),
            round(y1 - float(point[1]) + margin, 2),
        )

    def transform_box(box):
        left, top = transform((box[0], box[3]))
        right, bottom = transform((box[2], box[1]))
        return left, top, right, bottom

    def title(text):
        return f"<title>{escape(str(text or ''))}</title>"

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
        if not pts:
            continue
        evidence = wire.get("evidence") or []
        inferred_gap = any(
            isinstance(item, dict) and item.get("kind") == "inferred-wire-gap"
            for item in evidence
        )
        try:
            confidence = float(wire.get("confidence", 1.0))
        except (TypeError, ValueError):
            confidence = 1.0
        if inferred_gap or confidence < LOW_WIRE_CONFIDENCE:
            parts.append(
                f'<g class="graph-issue" data-issue-kind="'
                f'{escape("inferred_wire_gap" if inferred_gap else "low_confidence_wire")}">'
                + title(
                    "A small wire gap was bridged automatically; verify this connection."
                    if inferred_gap
                    else f"Wire traced with {confidence:.0%} confidence; verify the route."
                )
                + _polyline(pts, color=WARN_FILL, width=6.0)
                + _polyline(pts, color=WARN_STROKE, width=2.4)
                + "</g>"
            )
        else:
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
            cls = ' class="graph-flagged"' if ident in flagged_components else ""
            parts.append(
                f'<g{cls} data-element="{escape(ident)}" data-kind="{escape(kind)}" '
                f'data-nodes="{escape(" ".join(nodes))}">'
                + "".join(group_parts)
                + "</g>"
            )

    # Yellow highlight boxes around low-confidence / flagged components.
    for component in graph.get("components", []):
        ident = str(component.get("id", ""))
        if ident not in flagged_components:
            continue
        box = _component_box(component)
        if not box:
            continue
        left, top, right, bottom = transform_box(box)
        pad = 5.0
        corners = [
            (round(left - pad, 2), round(top - pad, 2)),
            (round(right + pad, 2), round(top - pad, 2)),
            (round(right + pad, 2), round(bottom + pad, 2)),
            (round(left - pad, 2), round(bottom + pad, 2)),
        ]
        related = next(
            (
                issue.get("message", "")
                for issue in issues
                if ident in ([issue.get("component")] + (issue.get("components") or []))
            ),
            "",
        )
        parts.append(
            f'<g class="graph-issue graph-issue-component" data-component="{escape(ident)}">'
            + title(related or f"Verify {ident}.")
            + _polyline(
                corners,
                closed=True,
                color=WARN_STROKE,
                width=1.4,
                fill="#ffd84d29",
            )
            + "</g>"
        )

    # Verified junction dots.  Inferred / unverified crossings stay yellow.
    for junction in graph.get("junctions", []):
        kind = junction.get("kind")
        if kind not in ("dot", "inferred-crossing", "ground-symbol"):
            continue
        point = transform(junction["point"])
        if kind == "inferred-crossing" or not junction.get("verified", True):
            message = junction.get("message") or (
                "Bare wire crossing was inferred as connected; verify the junction dot."
            )
            parts.append(
                '<g class="graph-issue graph-issue-junction" data-issue-kind="inferred_crossing">'
                + title(message)
                + f'<circle cx="{point[0]:g}" cy="{point[1]:g}" r="6.2" '
                f'fill="{WARN_FILL}" fill-opacity="0.45" stroke="{WARN_STROKE}" '
                'stroke-width="1.5" stroke-dasharray="3 2"/>'
                + f'<circle cx="{point[0]:g}" cy="{point[1]:g}" r="2.6" fill="{WARN_STROKE}" stroke="none"/>'
                + "</g>"
            )
        else:
            parts.append(
                f'<circle cx="{point[0]:g}" cy="{point[1]:g}" r="2.6" fill="{TEAL}" stroke="none"/>'
            )

    # Yellow rings around unknown / suspect points (inferred junctions, pins...).
    drawn_points = set()
    for issue in issues:
        if issue.get("kind") in ("inferred_crossing", "unverified_junction"):
            continue
        for point in issue.get("points") or []:
            key = (round(point[0], 1), round(point[1], 1))
            if key in drawn_points:
                continue
            drawn_points.add(key)
            px, py = transform(point)
            parts.append(
                f'<g class="graph-issue graph-issue-point" data-issue-kind="{escape(issue.get("kind", "review"))}">'
                + title(issue.get("message", ""))
                + f'<circle cx="{px:g}" cy="{py:g}" r="8.2" fill="{WARN_FILL}" '
                f'fill-opacity="0.28" stroke="{WARN_STROKE}" stroke-width="1.5" '
                'stroke-dasharray="3.5 2.5"/>'
                + "</g>"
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
        f'viewBox="0 0 {width:g} {height:g}" data-graph-issues="{len(issues)}">'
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

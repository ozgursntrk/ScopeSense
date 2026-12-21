"""Vector net-label, terminal and global-port recognition.

The importer treats printed net names as electrical evidence only when they are
anchored to a drawn wire terminal, an open-circle terminal or a connector tag.
This module owns that recognition so supply rails, ground aliases, differential
ports, off-page connectors and test points are handled consistently and remain
scoped to one schematic figure.
"""

from __future__ import annotations

import math
import re

from .circuit_graph import point_segment_distance

GROUND_ALIASES = {
    "gnd",
    "ground",
    "agnd",
    "dgnd",
    "sgnd",
    "gndd",
    "gnda",
    "earth",
    "chassis",
}

NON_NET_WORDS = {
    "npn",
    "pnp",
    "nmos",
    "pmos",
    "dgen",
    "qn",
    "qp",
    "vdc",
    "vac",
    "dc",
    "ac",
    "figure",
    "fig",
    "table",
    "page",
    "note",
    "notes",
    "test",
    "input",
    "output",
    "source",
    "load",
    "circuit",
    "ground",
    "power",
    "signal",
    "stage",
    "error",
    "report",
    "name",
    "date",
    "lab",
    "part",
}

DESIGNATOR_RE = re.compile(
    r"^(?:R|C|L|D|Q|M|V|I|E|U|J|S|SW|IC|OP|CN|CON|X|Y)\d{1,4}[A-Za-z]?$"
)

_SUPPLY_WORD_RE = re.compile(
    r"^(?:a|d)?(?:vcc|vdd|vee|vss)(?:[0-9]{1,3}|[a-z]){0,2}$"
)
_NUMERIC_RAIL_RE = re.compile(
    r"^([+-]?)(\d+(?:\.\d+)?)v(dc)?$"
)
_SPLIT_RAIL_RE = re.compile(r"^(\d+)v(\d+)$")
_NET_IDENT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+-]{0,17}$")
_OFFPAGE_RE = re.compile(
    r"^(?:offpage|offpageconnector|offsheet|sheetport|hierarchicalport)"
    r"[_:-]?([a-z][a-z0-9_+-]{0,15})?$"
)
_TESTPOINT_RE = re.compile(r"^(?:tp|testpoint)(\d{0,3}[a-z]?)$")


def _clean(text):
    value = re.sub(r"\s+", "", str(text or ""))
    return (
        value.replace("−", "-")
        .replace("–", "-")
        .replace("—", "-")
        .replace("Ω", "")
        .replace("Ω", "")
    )


def _signed_name(low, bases):
    for base in bases:
        for suffix in ("+", "p", "_p", "_plus"):
            if low == base + suffix:
                return base + "+"
        for suffix in ("-", "m", "_m", "_minus"):
            if low == base + suffix:
                return base + "-"
    return None


def _parse_identifier(low):
    """Return a canonical net name for a tag-enclosed identifier."""
    if not low or len(low) > 18 or low in NON_NET_WORDS:
        return None
    if DESIGNATOR_RE.fullmatch(low.upper()):
        return None
    raw = low
    if not _NET_IDENT_RE.fullmatch(raw):
        return None
    # Generic differential suffixes retain their sign as a distinct net.
    if raw.endswith("_plus"):
        raw = raw[: -len("_plus")] + "+"
    elif raw.endswith("_minus"):
        raw = raw[: -len("_minus")] + "-"
    elif raw.endswith("_p") and len(raw) > 2:
        raw = raw[:-2] + "+"
    elif raw.endswith("_m") and len(raw) > 2:
        raw = raw[:-2] + "-"
    return raw


def parse_port_label(text, *, tagged=False, near_circle=False):
    """Parse one printed label into normalized port semantics.

    ``tagged`` means the label sits inside a connector/tag outline; only then
    are arbitrary identifier-shaped names accepted as off-page net labels.
    Plain text near a wire is limited to known supply, ground, signal and
    differential vocabulary so values, prose and symbol names are not ports.
    """
    cleaned = _clean(text)
    if not cleaned:
        return None
    low = cleaned.lower()

    # Explicit off-page syntax is meaningful even without an outline.
    match = _OFFPAGE_RE.fullmatch(low)
    if match:
        remainder = match[1] or ""
        if remainder in ("", "connector", "port"):
            return None
        inner = _parse_identifier(remainder)
        if inner is None:
            return None
        return {
            "name": inner,
            "kind": "offpage",
            "role": "offpage_connector",
            "display": str(text),
            "polarity": None,
        }

    match = _TESTPOINT_RE.fullmatch(low)
    if match and (near_circle or tagged or match[1]):
        return {
            "name": low,
            "kind": "testpoint",
            "role": "test_point",
            "display": str(text),
            "polarity": None,
        }

    if low in GROUND_ALIASES or re.fullmatch(
        r"(?:a|d|s)?gnd[a-z0-9]{0,2}", low
    ):
        return {
            "name": "0",
            "kind": "ground",
            "role": "ground_reference",
            "display": str(text),
            "polarity": None,
        }

    # Positive/negative named supply rails.
    if low in ("v+", "+v", "vp", "vpos", "positive"):
        return {
            "name": "vpos" if low in ("positive", "vpos") else "v+",
            "kind": "supply",
            "role": "supply_positive",
            "display": str(text),
            "polarity": "positive",
        }
    if low in ("v-", "-v", "vn", "vneg", "negative"):
        return {
            "name": "vneg" if low in ("negative", "vneg") else "v-",
            "kind": "supply",
            "role": "supply_negative",
            "display": str(text),
            "polarity": "negative",
        }
    if _SUPPLY_WORD_RE.fullmatch(low):
        polarity = (
            "negative" if ("vee" in low or "vss" in low) else "positive"
        )
        # A/D prefixes mark analog/digital domains but remain distinct names.
        name = low
        if name in ("avcc", "dvcc"):
            polarity = "positive"
        return {
            "name": name,
            "kind": "supply",
            "role": f"supply_{polarity}",
            "display": str(text),
            "polarity": polarity,
        }

    numeric = _NUMERIC_RAIL_RE.fullmatch(low)
    if numeric and (numeric[1] or numeric[3]):
        sign = "p" if numeric[1] != "-" else "n"
        number = numeric[2].replace(".", "_")
        return {
            "name": f"rail_{sign}{number}",
            "kind": "numeric_rail",
            "role": f"supply_{'negative' if sign == 'n' else 'positive'}",
            "display": str(text),
            "polarity": "negative" if sign == "n" else "positive",
        }
    split_rail = _SPLIT_RAIL_RE.fullmatch(low)
    if split_rail:
        number = f"{split_rail[1]}_{split_rail[2]}"
        return {
            "name": f"rail_p{number}",
            "kind": "numeric_rail",
            "role": "supply_positive",
            "display": str(text),
            "polarity": "positive",
        }

    # Differential signal labels (input and output sides stay distinct).
    signed = _signed_name(low, ("vin", "vi", "in", "v_in", "v_i"))
    if signed:
        base = "vin" if signed.startswith(("vin", "vi", "in")) else "in"
        name = base + signed[-1]
        return {
            "name": name,
            "kind": "signal",
            "role": (
                "differential_input_positive"
                if signed.endswith("+")
                else "differential_input_negative"
            ),
            "display": str(text),
            "polarity": "positive" if signed.endswith("+") else "negative",
        }
    signed = _signed_name(low, ("vout", "vo", "out", "v_out", "v_o"))
    if signed:
        base = "out" if signed.startswith(("vout", "vo", "out")) else "out"
        name = base + signed[-1]
        return {
            "name": name,
            "kind": "signal",
            "role": (
                "differential_output_positive"
                if signed.endswith("+")
                else "differential_output_negative"
            ),
            "display": str(text),
            "polarity": "positive" if signed.endswith("+") else "negative",
        }

    if low in ("vin", "vi", "v_in", "v_i"):
        return {
            "name": "vin",
            "kind": "signal",
            "role": "signal_input",
            "display": str(text),
            "polarity": None,
        }
    if low in ("vout", "vo", "v_out", "v_o"):
        return {
            "name": "out",
            "kind": "signal",
            "role": "signal_output",
            "display": str(text),
            "polarity": None,
        }
    if re.fullmatch(
        r"v(?:s|sig|sign|b|b1|b2|d|g|ref|fb|ccout|cout)(?:\d+)?", low
    ):
        return {
            "name": low,
            "kind": "signal",
            "role": "signal",
            "display": str(text),
            "polarity": None,
        }

    if tagged or near_circle:
        identifier = _parse_identifier(low)
        if identifier is not None:
            role = "signal"
            polarity = None
            if identifier.endswith("+"):
                role = "differential_signal_positive"
                polarity = "positive"
            elif identifier.endswith("-"):
                role = "differential_signal_negative"
                polarity = "negative"
            return {
                "name": identifier,
                "kind": "signal",
                "role": role,
                "display": str(text),
                "polarity": polarity,
            }
    return None


def _point_bbox_distance(point, box):
    dx = max(box[0] - point[0], 0.0, point[0] - box[2])
    dy = max(box[1] - point[1], 0.0, point[1] - box[3])
    return math.hypot(dx, dy)


def _bbox_center(box):
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def _bbox_size(box):
    return max(box[2] - box[0], box[3] - box[1])


def _contains(outer, inner, margin=0.5):
    return (
        outer[0] - margin <= inner[0]
        and outer[1] - margin <= inner[1]
        and outer[2] + margin >= inner[2]
        and outer[3] + margin >= inner[3]
    )


def _polygon_contains(point, points):
    # Even-odd ray casting works for rectangles, diamonds and connector tags.
    x, y = point
    inside = False
    count = len(points)
    for index in range(count):
        x1, y1 = points[index]
        x2, y2 = points[(index + 1) % count]
        if (y1 > y) != (y2 > y):
            at_x = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if at_x > x:
                inside = not inside
    return inside


def _closed_shapes(active, fills):
    shapes = []
    for stroke in [*active, *fills]:
        if not stroke.get("closed"):
            continue
        points = [tuple(point) for point in stroke.get("points", ())]
        if len(points) < 3:
            continue
        box = stroke["bbox"]
        if max(box[2] - box[0], box[3] - box[1]) > 130.0:
            continue
        shapes.append({"bbox": tuple(box), "points": points})
    return shapes


def _terminal_circles(active, fills):
    circles = []

    def add(box, *, curved=False, source="fill", points=()):
        width, height = box[2] - box[0], box[3] - box[1]
        if not (3.0 <= width <= 14.0 and 3.0 <= height <= 14.0):
            return
        if not 0.68 <= width / max(height, 0.1) <= 1.45:
            return
        center = _bbox_center(box)
        radius = max(width, height) / 2.0
        if source == "fill":
            # A filled arrowhead or small polygon is not a circular terminal.
            if len(points) < 8:
                return
            distances = [
                math.hypot(point[0] - center[0], point[1] - center[1])
                for point in points
            ]
            if not distances:
                return
            if min(distances) < 0.55 * radius or max(distances) > 1.18 * radius:
                return
        for existing in circles:
            if math.hypot(
                existing["center"][0] - center[0],
                existing["center"][1] - center[1],
            ) <= 1.8:
                if curved:
                    existing["curved"] = True
                existing["source"] = source
                return
        circles.append(
            {
                "center": center,
                "bbox": tuple(box),
                "radius": radius,
                "curved": curved,
                "source": source,
            }
        )

    for fill in fills:
        if not fill.get("closed"):
            continue
        add(
            fill["bbox"],
            source="fill",
            points=[tuple(p) for p in fill.get("points", ())],
        )
    for stroke in active:
        if not stroke.get("curved"):
            continue
        points = stroke.get("points") or ()
        is_closed = bool(stroke.get("closed"))
        if not is_closed and len(points) >= 3:
            # ReportLab and some exporters draw a circle as an open Bézier
            # subpath whose first and last points coincide.
            first, last = points[0], points[-1]
            is_closed = math.hypot(first[0] - last[0], first[1] - last[1]) <= 0.8
        if is_closed:
            add(stroke["bbox"], curved=True, source="stroke")
    return circles


def connector_tag_ids(active, labels):
    """Return stroke ids that are connector/tag outlines around port text.

    These outlines are annotation shapes, not wires or component bodies, so
    the engine can consume them before wire extraction.
    """
    shapes = []
    for stroke in active:
        if not stroke.get("closed"):
            continue
        points = [tuple(point) for point in stroke.get("points", ())]
        if len(points) < 3:
            continue
        box = stroke["bbox"]
        if max(box[2] - box[0], box[3] - box[1]) > 130.0:
            continue
        shapes.append((stroke["id"], tuple(box), points))
    tagged = set()
    for item in labels:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        box = tuple(float(v) for v in item["bbox"])
        center = _bbox_center(box)
        for sid, shape_box, points in shapes:
            if not _polygon_contains(center, points):
                continue
            if parse_port_label(text, tagged=True) is not None:
                tagged.add(sid)
            break
    return tagged


def _wire_endpoints(wire_segments):
    endpoints = []
    for _, a, b in wire_segments:
        endpoints.append(tuple(a))
        endpoints.append(tuple(b))
    return endpoints


def _label_anchor(
    box,
    *,
    circles,
    endpoints,
    wire_segments,
    allow_interior,
):
    size = max(box[3] - box[1], 4.0)
    best = None
    anchor = None
    circle_anchor = False
    for circle in circles:
        distance = _point_bbox_distance(circle["center"], box)
        # Open-circle terminals may stand a little away from text.
        limit = max(9.0, min(24.0, 2.4 * size + circle["radius"]))
        if distance <= limit and (best is None or distance < best):
            best = distance
            anchor = circle["center"]
            circle_anchor = True

    endpoint_limit = max(
        10.0,
        min(28.0, (3.0 if allow_interior else 2.1) * size),
    )
    for point in endpoints:
        distance = _point_bbox_distance(point, box)
        if distance <= endpoint_limit and (best is None or distance < best - 1e-6):
            best = distance
            anchor = point
            circle_anchor = False

    if allow_interior and (best is None or best > 4.0):
        for _, a, b in wire_segments:
            # Label normally sits next to the end of a stub; allow an interior
            # tagged connector only for a short touching tap.
            nearest = _nearest_on_segment(_bbox_center(box), a, b)
            distance = _point_bbox_distance(nearest, box)
            if distance <= 5.0 and (best is None or distance < best - 1e-6):
                best = distance
                anchor = nearest
                circle_anchor = False
    return anchor, best, circle_anchor


def _nearest_on_segment(point, a, b):
    vx, vy = b[0] - a[0], b[1] - a[1]
    length2 = vx * vx + vy * vy
    if length2 <= 1e-9:
        return tuple(a)
    t = max(
        0.0,
        min(1.0, ((point[0] - a[0]) * vx + (point[1] - a[1]) * vy) / length2),
    )
    return (a[0] + t * vx, a[1] + t * vy)


def find_ports(
    active,
    fills,
    labels,
    wire_segments,
    resolver,
    *,
    component_boxes=(),
    component_names=(),
    supply_triangles=(),
):
    """Return grouped port entries keyed by ``(canonical_name, kind)``.

    ``labels`` should be consolidated label runs (``join_component_labels`` in
    the engine).  Only labels passed in this call are considered, which keeps
    equal global names on separate figures electrically isolated.  Labels
    sitting directly on a component footprint are designators/values, not net
    ports, and are excluded.
    """
    shapes = _closed_shapes(active, fills)
    circles = _terminal_circles(active, fills)
    endpoints = _wire_endpoints(wire_segments)
    boxes = [tuple(float(v) for v in box) for box in component_boxes if box]
    names = {
        str(name).strip().upper()
        for name in component_names
        if str(name).strip()
    }
    named = []
    for item in labels:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        box = tuple(float(v) for v in item["bbox"])
        center = _bbox_center(box)
        base_parsed = parse_port_label(text)
        if base_parsed is None and text.upper() in names:
            # Printed component designators (QA, CIN, RB, Cbyp...) are not
            # generic net labels even when they sit beside an open circle.
            continue
        if boxes and base_parsed is None:
            box_width = max(box[2] - box[0], 1.0)
            box_height = max(box[3] - box[1], 1.0)
            self_box = (box[0], box[1], box[2], box[3])
            near_component = False
            for component_box in boxes:
                dx = max(
                    component_box[0] - self_box[2],
                    self_box[0] - component_box[2],
                    0.0,
                )
                dy = max(
                    component_box[1] - self_box[3],
                    self_box[1] - component_box[3],
                    0.0,
                )
                # Generic component designators (CIN, CF, RB...) sit directly
                # beside the symbol body; real known rail/signal labels are
                # handled through base_parsed and are never discarded here.
                if math.hypot(dx, dy) <= max(7.5, min(9.0, 0.8 * box_height)):
                    near_component = True
                    break
            if near_component and box_width <= 45.0 and box_height <= 20.0:
                continue
        tagged_shape = None
        for shape in shapes:
            if _polygon_contains(center, shape["points"]):
                tagged_shape = shape
                break
        near_circle = any(
            _point_bbox_distance(circle["center"], box)
            <= max(8.0, 2.2 * max(box[3] - box[1], 4.0) + circle["radius"])
            for circle in circles
        )
        parsed = parse_port_label(
            text,
            tagged=tagged_shape is not None,
            near_circle=near_circle,
        )
        if parsed is None:
            continue
        allow_interior = tagged_shape is not None
        anchor = None
        best = None
        circle_anchor = False
        if supply_triangles and parsed["kind"] in ("supply", "numeric_rail"):
            best_tri = None
            for tri in supply_triangles:
                tbox = tri.get("bbox")
                if not tbox or len(tbox) != 4:
                    continue
                dx = max(tbox[0] - box[2], box[0] - tbox[2], 0.0)
                dy = max(tbox[1] - box[3], box[1] - tbox[3], 0.0)
                tdist = math.hypot(dx, dy)
                limit = max(18.0, 1.5 * float(tri.get("base_len", 10.0)))
                if tdist <= limit and (best_tri is None or tdist < best_tri[0]):
                    best_tri = (tdist, tri)
            if best_tri is not None:
                anchor = tuple(best_tri[1]["pin"])
                best = best_tri[0]
        if anchor is None:
            anchor, best, circle_anchor = _label_anchor(
                box,
                circles=circles,
                endpoints=endpoints,
                wire_segments=wire_segments,
                allow_interior=allow_interior,
            )
        if anchor is None:
            continue
        if tagged_shape is not None and not circle_anchor:
            # A tag label only counts when its connector touches/points at a
            # wire.  The nearest endpoint may be outside the outline itself.
            nearest_endpoint = min(
                (math.hypot(anchor[0] - p[0], anchor[1] - p[1]) for p in endpoints),
                default=0.0,
            )
            if best > max(16.0, 2.9 * (box[3] - box[1])) and nearest_endpoint > 16.0:
                continue
        roots = resolver.roots_at(
            anchor,
            tol=max(resolver.tol, 6.0 if circle_anchor else 3.0),
        )
        if not roots:
            continue
        named.append(
            {
                "name": parsed["name"],
                "kind": parsed["kind"],
                "role": parsed["role"],
                "polarity": parsed["polarity"],
                "text": text,
                "point": anchor,
                "roots": set(roots),
                "label_center": center,
                "tagged": tagged_shape is not None,
                "near_circle": circle_anchor,
            }
        )

    grouped = {}
    for entry in named:
        key = (entry["name"], entry["kind"])
        if key not in grouped:
            grouped[key] = {
                **entry,
                "labels": [entry["text"]],
                "roots": set(entry["roots"]),
                "occurrences": 1,
            }
        else:
            existing = grouped[key]
            existing["roots"].update(entry["roots"])
            existing["labels"].append(entry["text"])
            existing["occurrences"] += 1
            # Prefer a concrete terminal/tag representation for evidence while
            # retaining every merged wire root.
            if entry["tagged"]:
                existing["tagged"] = True
            if entry["near_circle"]:
                existing["near_circle"] = True
    return grouped


def port_records(ports):
    """Serialize port entries for the graph without sets or internal resolver data."""
    records = []
    for entry in sorted(
        ports.values(), key=lambda item: (item["name"], item["kind"])
    ):
        records.append(
            {
                "name": entry["name"],
                "kind": entry["kind"],
                "role": entry.get("role", "signal"),
                "polarity": entry.get("polarity"),
                "label": entry.get("text", ""),
                "labels": list(dict.fromkeys(entry.get("labels", []))),
                "point": [
                    round(float(entry["point"][0]), 2),
                    round(float(entry["point"][1]), 2),
                ],
                "occurrences": int(entry.get("occurrences", 1)),
                "tagged": bool(entry.get("tagged")),
                "global": int(entry.get("occurrences", 1)) > 1,
                "confidence": 0.9 if entry.get("tagged") else 0.82,
            }
        )
    return records


def nearest_net_anchor(entry, segments, resolver, connected_roots, *, limit=14.0):
    """Snap an otherwise floating signal label stub onto a nearby wire node."""
    roots = set(entry.get("roots", ()))
    points = []
    for index, (a, b) in enumerate(segments):
        if resolver.root(index) in roots:
            points.extend([tuple(a), tuple(b)])
    if not points:
        points = [tuple(entry["point"])]
    best = None
    for index, (a, b) in enumerate(segments):
        root = resolver.root(index)
        if root not in connected_roots:
            continue
        for point in points:
            distance = point_segment_distance(point, a, b)
            if best is None or distance < best[0]:
                best = (distance, root)
    if best is not None and best[0] <= limit:
        return best[1]
    return None

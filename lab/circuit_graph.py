"""Shared circuit graph for vector/raster extraction, SVG and SPICE.

Every importer writes the same graph shape.  A graph keeps the source page
geometry (in PDF points), named component pins, explicit wire evidence and
junction proofs so a netlist is never disconnected from what was seen.
Unknown values, unverified junctions and ambiguous polarity stay explicit.
"""

import math
import re
from collections import defaultdict

SCHEMA = "scopesense.circuit_graph/1"
KINDS = {"R", "C", "L", "D", "Q", "M", "E", "V", "I", "J", "S", "P"}
TWO_PIN = {"R", "C", "L", "D", "V", "I"}
GROUND_NAMES = {"0", "gnd", "ground", "vss", "vee"}


def new_graph(page, width, height, bbox, *, figure=None, source=None):
    """Create an empty graph with source geometry preserved."""
    return {
        "schema": SCHEMA,
        "page": page,
        "source": {
            "width": round(float(width), 2),
            "height": round(float(height), 2),
            "coordinate_system": "pdf-points-bottom-left",
            **(source or {}),
        },
        "figure": {
            "id": figure or "figure-1",
            "bbox": [round(float(v), 2) for v in bbox],
        },
        "components": [],
        "wires": [],
        "junctions": [],
        "labels": [],
        "ports": [],
        "nets": [],
        "unknowns": [],
        "confidence": 0.0,
        "warnings": [],
    }


def add_component(
    graph,
    component_id,
    kind,
    pins,
    *,
    value="?",
    model=None,
    subtype=None,
    orientation=0.0,
    bbox=None,
    confidence=0.8,
    evidence=None,
    role=None,
    extra=None,
):
    """Append one component. ``pins`` is a list of {name, point} dictionaries."""
    if kind not in KINDS:
        raise ValueError(f"Unsupported component kind {kind!r}")
    if not component_id or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", component_id):
        raise ValueError("Component id must be a valid SPICE name")
    normalized = []
    for idx, pin in enumerate(pins):
        if isinstance(pin, dict):
            name = str(pin.get("name") or idx)
            point = pin["point"]
        else:
            name, point = ("a" if idx == 0 else "b"), pin
        normalized.append(
            {
                "name": name,
                "point": [round(float(point[0]), 2), round(float(point[1]), 2)],
                "net": pin.get("net") if isinstance(pin, dict) else None,
            }
        )
    component = {
        "id": component_id,
        "kind": kind,
        "type": subtype or {"R": "resistor", "C": "capacitor", "L": "inductor",
                            "D": "diode", "Q": "bjt", "M": "mosfet",
                            "E": "opamp", "V": "voltage_source",
                            "I": "current_source", "J": "connector",
                            "S": "switch", "P": "port"}.get(kind, kind.lower()),
        "value": value if value not in (None, "") else "?",
        "model": model,
        "orientation": round(float(orientation or 0.0), 2),
        "bbox": [round(float(v), 2) for v in bbox] if bbox else None,
        "pins": normalized,
        "confidence": max(0.0, min(1.0, float(confidence))),
        "evidence": list(evidence or []),
    }
    if role:
        component["role"] = role
    if extra:
        component.update(extra)
    graph["components"].append(component)
    return component


def add_wire(graph, points, *, confidence=0.95, evidence=None):
    """Record a source-geometry wire polyline in PDF points."""
    pts = [[round(float(x), 2), round(float(y), 2)] for x, y in points]
    if len(pts) < 2:
        return None
    wire = {
        "points": pts,
        "confidence": float(confidence),
        "evidence": list(evidence or [{"kind": "stroked-path"}]),
    }
    graph["wires"].append(wire)
    return wire


def add_junction(graph, point, *, kind="dot", verified=True, evidence=None):
    junction = {
        "point": [round(float(point[0]), 2), round(float(point[1]), 2)],
        "kind": kind,
        "verified": bool(verified),
        "evidence": list(evidence or [{"kind": kind}]),
    }
    graph["junctions"].append(junction)
    return junction


def add_label(graph, text, bbox, *, role="other", confidence=0.9):
    label = {
        "text": str(text),
        "bbox": [round(float(v), 2) for v in bbox],
        "role": role,
        "confidence": float(confidence),
    }
    graph["labels"].append(label)
    return label


def add_unknown(graph, kind, message, *, component=None, points=None):
    item = {"kind": kind, "message": str(message)}
    if component:
        item["component"] = component
    if points:
        item["points"] = [[round(float(x), 2), round(float(y), 2)] for x, y in points]
    graph["unknowns"].append(item)
    return item


# ---------------------------------------------------------------------------
# Net resolution


def point_segment_distance(point, a, b):
    """Euclidean distance from a point to a finite segment."""
    px, py = point
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


class NetResolver:
    """Union wire segments into electrical nets.

    Endpoints touching a segment (T junction) always join.  Interior crossings
    only join at an explicit junction dot (or at a verified component pin that
    geometrically lands on both).  This is intentionally independent of the
    legacy axis-aligned wire helper so rotated/thin geometry still behaves.
    """

    def __init__(self, segments=(), junctions=(), *, tol=0.45):
        self.tol = max(0.25, float(tol))
        self.segments = [
            ((float(a[0]), float(a[1])), (float(b[0]), float(b[1])))
            for a, b in segments
            if math.hypot(a[0] - b[0], a[1] - b[1]) > 1e-6
        ]
        self.parent = list(range(len(self.segments)))
        self.junctions = [(float(p[0]), float(p[1])) for p in junctions]
        self._merge_touching()
        for point in self.junctions:
            self._merge_at(point, self.tol * 1.8)

    def root(self, index):
        parent = self.parent
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def _union(self, i, j):
        ri, rj = self.root(i), self.root(j)
        if ri != rj:
            self.parent[rj] = ri

    def _merge_touching(self):
        # Spatial buckets keep large CAD pages near-linear while preserving
        # endpoint-touch semantics for segments much smaller than the bucket.
        cell = 48.0
        buckets = defaultdict(set)
        bounds = []
        for i, (a, b) in enumerate(self.segments):
            x0, x1 = sorted((a[0], b[0]))
            y0, y1 = sorted((a[1], b[1]))
            bounds.append((x0, y0, x1, y1))
            pad = self.tol + 0.05
            for gx in range(int(math.floor((x0 - pad) / cell)), int(math.floor((x1 + pad) / cell)) + 1):
                for gy in range(int(math.floor((y0 - pad) / cell)), int(math.floor((y1 + pad) / cell)) + 1):
                    buckets[(gx, gy)].add(i)
        for i, (a, b) in enumerate(self.segments):
            x0, y0, x1, y1 = bounds[i]
            pad = self.tol + 0.05
            neighbours = set()
            for gx in range(int(math.floor((x0 - pad) / cell)), int(math.floor((x1 + pad) / cell)) + 1):
                for gy in range(int(math.floor((y0 - pad) / cell)), int(math.floor((y1 + pad) / cell)) + 1):
                    neighbours.update(buckets[(gx, gy)])
            neighbours.discard(i)
            for j in neighbours:
                if j <= i or self.root(i) == self.root(j):
                    continue
                c, d = self.segments[j]
                if (
                    self._on(a, c, d)
                    or self._on(b, c, d)
                    or self._on(c, a, b)
                    or self._on(d, a, b)
                ):
                    self._union(i, j)

    def _merge_at(self, point, tol):
        roots = set()
        for i, (a, b) in enumerate(self.segments):
            if point_segment_distance(point, a, b) <= tol:
                roots.add(self.root(i))
        if len(roots) > 1:
            first = min(roots)
            for r in roots:
                if r != first:
                    self._union(first, r)

    def _on(self, point, a, b):
        if (
            min(a[0], b[0]) - self.tol <= point[0] <= max(a[0], b[0]) + self.tol
            and min(a[1], b[1]) - self.tol <= point[1] <= max(a[1], b[1]) + self.tol
        ):
            return point_segment_distance(point, a, b) <= self.tol
        return False

    def roots_at(self, point, *, tol=None):
        tolerance = self.tol if tol is None else tol
        roots = set()
        for i, (a, b) in enumerate(self.segments):
            if point_segment_distance(point, a, b) <= tolerance:
                roots.add(self.root(i))
        return roots


def resolve_pin_nets(graph, segments, junctions=(), grounds=(), *, tol=0.6):
    """Attach concrete SPICE node names to every component pin.

    Returns ``(mapping, conflicts)`` where mapping is
    ``{(component_index, pin_index): net_key}`` and conflicts lists pins that
    touch multiple disconnected nets without a junction proof.
    """
    resolver = NetResolver(segments, junctions, tol=min(tol, 0.45))
    pins = []
    for ci, component in enumerate(graph["components"]):
        for pi, pin in enumerate(component["pins"]):
            pins.append((ci, pi, tuple(pin["point"])))
    # Coincident pins with no wire still connect to each other.
    point_groups = defaultdict(list)
    for ci, pi, point in pins:
        point_groups[(round(point[0] * 2) / 2, round(point[1] * 2) / 2)].append((ci, pi, point))
    conflicts = []
    raw_net = {}
    ground_roots = set()
    for anchor in grounds:
        roots = resolver.roots_at(anchor, tol=max(resolver.tol, 0.8))
        if roots:
            ground_roots.update(roots)
    for ci, pi, point in pins:
        roots = resolver.roots_at(point, tol=tol)
        if len(roots) > 1:
            # A pin at a crossing is ambiguous unless an explicit junction was
            # passed to the resolver (which already merged those roots).
            conflicts.append({"component": graph["components"][ci]["id"], "pin": pi, "point": point})
        if len(roots) == 1:
            raw_net[(ci, pi)] = ("wire", next(iter(roots)))
        elif roots:
            raw_net[(ci, pi)] = ("wire", min(roots))
        else:
            raw_net[(ci, pi)] = None
    # Merge un-wired coincident pins into one local node key.
    for point, group in point_groups.items():
        if len(group) > 1:
            key = ("pin", point)
            for ci, pi, _ in group:
                if raw_net.get((ci, pi)) is None:
                    raw_net[(ci, pi)] = key
    # Attach any pin sitting on a ground anchor even without an attached wire.
    for ci, pi, point in pins:
        if any(math.hypot(point[0] - g[0], point[1] - g[1]) <= tol for g in grounds):
            raw_net[(ci, pi)] = ("ground", "0")
    # Any remaining unconnected pin becomes its own open node.
    for ci, pi, point in pins:
        if raw_net.get((ci, pi)) is None:
            raw_net[(ci, pi)] = ("open", f"{graph['components'][ci]['id']}.{graph['components'][ci]['pins'][pi]['name']}")
    return resolver, raw_net, conflicts


def assign_net_names(
    graph,
    raw_net,
    *,
    ground_roots=(),
    preferred_names=None,
    name_prefix="tap",
    reserved=(),
):
    """Turn resolver keys into stable SPICE node names and name the graph nets.

    ``preferred_names`` maps a raw key to a suggested name (for example an
    external printed port label).  Names are sanitized and kept unique except
    for "0", which intentionally merges every ground symbol.
    """
    used = set(reserved)
    used.update({"0"})
    useful_names = {}

    def sanitize(value):
        value = str(value or "").strip().lower()
        value = value.replace("+", "_p").replace("-", "_m")
        value = re.sub(r"[^a-z0-9_]+", "_", value)
        value = re.sub(r"_+", "_", value).strip("_")
        if not value or value[0].isdigit():
            value = "n" + value
        return value[:24]

    preferred_names = preferred_names or {}
    for key, wanted in preferred_names.items():
        if key is None or wanted in (None, ""):
            continue
        candidate = sanitize(wanted)
        if candidate in GROUND_NAMES:
            candidate = "0"
        if candidate == "0":
            useful_names[key] = "0"
        elif candidate not in used:
            useful_names[key] = candidate
            used.add(candidate)
    for key in list(dict.fromkeys(raw_net.values())):
        if key in useful_names:
            continue
        if key in ground_roots or (isinstance(key, tuple) and key[0] == "ground"):
            useful_names[key] = "0"
        elif isinstance(key, tuple) and key[0] == "open":
            candidate = sanitize(key[1].replace(".", "_"))
            if candidate and candidate not in used:
                useful_names[key] = candidate
                used.add(candidate)
    serial = 0
    for ci, component in enumerate(graph["components"]):
        for pi, pin in enumerate(component["pins"]):
            key = raw_net[(ci, pi)]
            if key in useful_names:
                name = useful_names[key]
            else:
                while True:
                    serial += 1
                    name = f"{name_prefix}{serial}"
                    if name not in used:
                        break
                useful_names[key] = name
                used.add(name)
            pin["net"] = name
    # Deduplicated net table: electrical names are authoritative for SPICE,
    # while multiple geometric islands can share the "0" ground name.
    nets = {}
    for ci, component in enumerate(graph["components"]):
        for pi, pin in enumerate(component["pins"]):
            key = raw_net[(ci, pi)]
            name = pin["net"]
            net = nets.setdefault(
                key,
                {"name": name, "pins": [], "geometric_keys": repr(key), "ground": name == "0"},
            )
            net["pins"].append({"component": component["id"], "pin": pin["name"]})
    graph["nets"] = sorted(nets.values(), key=lambda n: (n["name"] != "0", n["name"]))
    return useful_names


# ---------------------------------------------------------------------------
# Validation and SPICE export


def pin_map(component):
    return {pin["name"]: pin for pin in component.get("pins", [])}


def graph_to_rows(graph):
    """Convert a finalized graph into SPICE rows (no simulation side effects)."""
    rows = []

    def ordered(component):
        kind = component["kind"]
        order = {"V": 0, "I": 1, "E": 2, "R": 3, "C": 4, "L": 5, "D": 6, "Q": 7, "M": 8}
        return (order.get(kind, 9), component["id"])

    for component in sorted(graph.get("components", []), key=ordered):
        kind = component["kind"]
        pins = {p["name"]: p.get("net") or "?" for p in component["pins"]}
        ident = component["id"]
        value = component.get("value") or "?"
        if kind in ("R", "C", "L"):
            rows.append(f"{ident} {pins.get('a', '?')} {pins.get('b', '?')} {value}")
        elif kind == "D":
            rows.append(f"{ident} {pins.get('a', '?')} {pins.get('b', '?')} {component.get('model') or value or 'DGEN'}")
        elif kind == "V":
            rows.append(f"{ident} {pins.get('a', '?')} {pins.get('b', '?')} {value}")
        elif kind == "I":
            rows.append(f"{ident} {pins.get('a', '?')} {pins.get('b', '?')} {value}")
        elif kind == "Q":
            rows.append(
                f"{ident} {pins.get('c', '?')} {pins.get('b', '?')} {pins.get('e', '?')} "
                f"{component.get('model') or 'QNPN'}"
            )
        elif kind == "M":
            rows.append(
                f"{ident} {pins.get('d', '?')} {pins.get('g', '?')} {pins.get('s', '?')} "
                f"{pins.get('b', pins.get('s', '?'))} {component.get('model') or 'MN'}"
            )
        elif kind == "E":
            rows.append(
                f"{ident} {pins.get('out', '?')} 0 {pins.get('plus', '?')} {pins.get('minus', '?')} "
                f"{component.get('value') or '100k'}"
            )
    return rows


def graph_to_netlist(graph):
    return "\n".join(graph_to_rows(graph))


def validate_graph(graph):
    """Structural audit: every pin and every junction has explicit evidence."""
    issues = []
    if not isinstance(graph, dict) or graph.get("schema") != SCHEMA:
        issues.append("Graph schema is missing or unsupported.")
        return issues
    seen = set()
    for component in graph.get("components", []):
        ident = component.get("id")
        if not ident or ident in seen:
            issues.append(f"Component id {ident!r} is missing or duplicated.")
        seen.add(ident)
        pins = component.get("pins") or []
        expected = {"R": 2, "C": 2, "L": 2, "D": 2, "V": 2, "I": 2, "Q": 3, "M": 4, "E": 3}.get(component.get("kind"))
        if expected is not None and len(pins) != expected:
            issues.append(f"{ident}: expected {expected} pins, got {len(pins)}.")
        names = set()
        for pin in pins:
            name = pin.get("name")
            if not name or name in names:
                issues.append(f"{ident}: pin name {name!r} is missing or duplicated.")
            names.add(name)
            if not pin.get("net"):
                issues.append(f"{ident}.{name}: pin has no net.")
            point = pin.get("point")
            if not (isinstance(point, list) and len(point) == 2 and all(isinstance(v, (int, float)) for v in point)):
                issues.append(f"{ident}.{name}: pin has no source coordinate.")
        if not component.get("evidence"):
            issues.append(f"{ident}: no extraction evidence recorded.")
    for index, junction in enumerate(graph.get("junctions", []), 1):
        if not junction.get("point") or not junction.get("verified"):
            issues.append(f"Junction {index} is not verified.")
    for unknown in graph.get("unknowns", []):
        if not unknown.get("message"):
            issues.append("Unknown entry missing message.")
    return issues


def graph_confidence(graph):
    components = graph.get("components", [])
    if not components:
        return 0.0
    values = [float(c.get("confidence", 0.0)) for c in components]
    base = sum(values) / len(values)
    penalty = min(0.35, 0.05 * len(graph.get("unknowns", [])))
    return round(max(0.0, min(1.0, base - penalty)), 3)


def finalize_graph(graph, *, warnings=(), unknowns=()):
    for warning in warnings:
        if warning not in graph["warnings"]:
            graph["warnings"].append(str(warning))
    for item in unknowns:
        if isinstance(item, dict):
            if item not in graph["unknowns"]:
                graph["unknowns"].append(item)
        elif not any(u.get("message") == str(item) for u in graph["unknowns"]):
            graph["unknowns"].append({"kind": "review", "message": str(item)})
    graph["confidence"] = graph_confidence(graph)
    return graph

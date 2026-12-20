"""Conservative wire tracing for raster schematic crops.

The input is a small RGB crop and a list of detected symbol boxes.  The
output is purely geometric: pixel-space wire segments, junction candidates
and symbol-side contacts.  It never assigns electrical pin names and never
connects a bare wire crossing that has no filled junction dot.
"""

import math

import cv2
import numpy as np

from .detector import SINA_CLASSES

SIDES = ("left", "right", "top", "bottom")
VALID_CLASSES = set(SINA_CLASSES.values())


def _empty(warnings=None):
    return {
        "segments": [],
        "junctions": [],
        "contacts": [],
        "warnings": list(warnings or []),
    }


def _clean_detections(detections, width, height):
    cleaned = []
    warnings = []
    seen_ids = set()
    if not isinstance(detections, (list, tuple)):
        return cleaned, ["Detections must be a list."]
    for index, item in enumerate(detections):
        if not isinstance(item, dict):
            warnings.append(f"Skipped detection {index + 1}: not an object.")
            continue
        ident = item.get("id")
        if not isinstance(ident, str) or not ident.strip():
            warnings.append(f"Skipped detection {index + 1}: missing id.")
            continue
        ident = ident.strip()
        if ident in seen_ids:
            warnings.append(f"Skipped detection {index + 1}: duplicate id {ident!r}.")
            continue
        cls = item.get("class")
        if cls not in VALID_CLASSES:
            warnings.append(f"Skipped detection {ident}: unsupported class {cls!r}.")
            continue
        box = item.get("box")
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            warnings.append(f"Skipped detection {ident}: malformed box.")
            continue
        try:
            x1, y1, x2, y2 = (float(v) for v in box)
        except (TypeError, ValueError):
            warnings.append(f"Skipped detection {ident}: malformed box.")
            continue
        if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
            warnings.append(f"Skipped detection {ident}: non-finite box.")
            continue
        if x2 <= x1 or y2 <= y1:
            warnings.append(f"Skipped detection {ident}: reversed or empty box.")
            continue
        if x1 < -1e-6 or y1 < -1e-6 or x2 > 1 + 1e-6 or y2 > 1 + 1e-6:
            warnings.append(f"Skipped detection {ident}: box outside normalized bounds.")
            continue
        x1, y1 = max(0.0, x1), max(0.0, y1)
        x2, y2 = min(1.0, x2), min(1.0, y2)
        if x2 - x1 <= 1e-4 or y2 - y1 <= 1e-4:
            warnings.append(f"Skipped detection {ident}: box has zero area.")
            continue
        try:
            score = float(item.get("score", 0.0))
        except (TypeError, ValueError):
            score = 0.0
        if not math.isfinite(score):
            score = 0.0
        seen_ids.add(ident)
        cleaned.append(
            {
                "id": ident,
                "class": cls,
                "score": max(0.0, min(1.0, score)),
                "box": [x1, y1, x2, y2],
                "pixels": [x1 * width, y1 * height, x2 * width, y2 * height],
            }
        )
    return cleaned, warnings


def _thin(mask):
    """Zhang-Suen thinning for a binary uint8 mask (0/1)."""
    img = (mask > 0).astype(np.uint8)
    if not np.any(img):
        return img
    changed = True
    guard = 0
    while changed and guard < 80:
        changed = False
        guard += 1
        for step in (0, 1):
            p = np.pad(img, 1, mode="constant")
            p2 = p[:-2, 1:-1]
            p3 = p[:-2, 2:]
            p4 = p[1:-1, 2:]
            p5 = p[2:, 2:]
            p6 = p[2:, 1:-1]
            p7 = p[2:, :-2]
            p8 = p[1:-1, :-2]
            p9 = p[:-2, :-2]
            neighbors = [p2, p3, p4, p5, p6, p7, p8, p9]
            count = np.zeros_like(img, dtype=np.uint8)
            transitions = np.zeros_like(img, dtype=np.uint8)
            for index, neighbor in enumerate(neighbors):
                count += neighbor
                transitions += (
                    (neighbor == 0) & (neighbors[(index + 1) % 8] == 1)
                ).astype(np.uint8)
            if step == 0:
                side1 = (p2 * p4 * p6) == 0
                side2 = (p4 * p6 * p8) == 0
            else:
                side1 = (p2 * p4 * p8) == 0
                side2 = (p2 * p6 * p8) == 0
            remove = (img == 1) & (count >= 2) & (count <= 6) & (transitions == 1) & side1 & side2
            if np.any(remove):
                img[remove] = 0
                changed = True
    return img


def _rdp(points, epsilon):
    """Ramer-Douglas-Peucker polyline simplification."""
    if len(points) <= 2:
        return list(points)
    start, end = points[0], points[-1]
    dx, dy = end[0] - start[0], end[1] - start[1]
    denom = math.hypot(dx, dy)
    best_dist = -1.0
    best_index = 0
    for index in range(1, len(points) - 1):
        px, py = points[index]
        if denom <= 1e-9:
            dist = math.hypot(px - start[0], py - start[1])
        else:
            dist = abs(dy * px - dx * py + end[0] * start[1] - end[1] * start[0]) / denom
        if dist > best_dist:
            best_dist = dist
            best_index = index
    if best_dist > epsilon:
        left = _rdp(points[: best_index + 1], epsilon)
        right = _rdp(points[best_index:], epsilon)
        return left[:-1] + right
    return [start, end]


def _neighbor_offsets():
    return ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))


def _skeleton_graph(sk):
    """Return path-pixel clusters and degree-2 chains of a thinned mask."""
    height, width = sk.shape
    if not np.any(sk):
        return [], [], {}, np.zeros_like(sk, dtype=np.int16)
    padded = np.pad(sk, 1, mode="constant")
    degree = np.zeros((height, width), dtype=np.uint8)
    for dy, dx in _neighbor_offsets():
        degree += padded[1 + dy : 1 + dy + height, 1 + dx : 1 + dx + width]
    degree = degree * sk
    node_mask = ((sk > 0) & (degree != 2)).astype(np.uint8)
    node_labels = np.zeros((height, width), dtype=np.int32)
    clusters = []
    ys, xs = np.where(node_mask > 0)
    next_id = 0
    offsets = _neighbor_offsets()
    for y0, x0 in zip(ys.tolist(), xs.tolist()):
        if node_labels[y0, x0]:
            continue
        next_id += 1
        stack = [(y0, x0)]
        node_labels[y0, x0] = next_id
        pixels = []
        while stack:
            y, x = stack.pop()
            pixels.append((x, y))
            for dy, dx in offsets:
                ny, nx = y + dy, x + dx
                if 0 <= ny < height and 0 <= nx < width:
                    if node_mask[ny, nx] and not node_labels[ny, nx]:
                        node_labels[ny, nx] = next_id
                        stack.append((ny, nx))
        cx = sum(p[0] for p in pixels) / len(pixels)
        cy = sum(p[1] for p in pixels) / len(pixels)
        is_junction = any(degree[y, x] >= 3 for x, y in pixels)
        clusters.append(
            {
                "id": next_id - 1,
                "pixels": pixels,
                "pixel_set": set(pixels),
                "center": (cx, cy),
                "junction": is_junction,
                "arms": [],
            }
        )
    nodes = {cluster["id"]: cluster for cluster in clusters}
    node_of = {}
    for cluster in clusters:
        for pixel in cluster["pixels"]:
            node_of[pixel] = cluster["id"]

    def neighbors(x, y):
        for dy, dx in offsets:
            nx, ny = x + dx, y + dy
            if 0 <= nx < width and 0 <= ny < height and sk[ny, nx]:
                yield nx, ny

    visited_edges = set()
    edges = []
    for cluster in clusters:
        for px, py in cluster["pixels"]:
            for nx, ny in neighbors(px, py):
                if node_of.get((nx, ny)) == cluster["id"]:
                    continue
                # Start tracing a chain from this boundary.
                key = (px, py, nx, ny)
                if key in visited_edges:
                    continue
                path = [(px, py)]
                prev = (px, py)
                cur = (nx, ny)
                valid = True
                steps = 0
                while True:
                    steps += 1
                    if steps > height * width + 10:
                        valid = False
                        break
                    path.append(cur)
                    if cur in node_of and node_of[cur] != cluster["id"]:
                        visited_edges.add((prev[0], prev[1], cur[0], cur[1]))
                        visited_edges.add((cur[0], cur[1], prev[0], prev[1]))
                        end_cluster = node_of[cur]
                        edges.append(
                            {
                                "u": cluster["id"],
                                "v": end_cluster,
                                "points": path,
                                "length": _polyline_length(path),
                            }
                        )
                        break
                    if cur in node_of and node_of[cur] == cluster["id"]:
                        # Loops back into the same cluster; ignore tiny self loops.
                        if len(path) > 2:
                            edges.append(
                                {
                                    "u": cluster["id"],
                                    "v": cluster["id"],
                                    "points": path,
                                    "length": _polyline_length(path),
                                }
                            )
                        break
                    nxt = []
                    for ax, ay in neighbors(cur[0], cur[1]):
                        if (ax, ay) == prev:
                            continue
                        if node_of.get((ax, ay)) is not None and node_of.get((ax, ay)) == cluster["id"]:
                            continue
                        nxt.append((ax, ay))
                    if not nxt:
                        # Dead end without node cluster: end as an implicit endpoint.
                        endpoint_id = len(nodes) + 100000
                        nodes[endpoint_id] = {
                            "id": endpoint_id,
                            "pixels": [cur],
                            "pixel_set": {cur},
                            "center": (float(cur[0]), float(cur[1])),
                            "junction": False,
                            "arms": [],
                        }
                        edges.append(
                            {
                                "u": cluster["id"],
                                "v": endpoint_id,
                                "points": path,
                                "length": _polyline_length(path),
                            }
                        )
                        break
                    if len(nxt) > 1:
                        # Diagonal skeleton ambiguity; choose the continuation farthest from prev.
                        nxt.sort(
                            key=lambda p: -((p[0] - prev[0]) ** 2 + (p[1] - prev[1]) ** 2)
                        )
                    prev, cur = cur, nxt[0]
                    if (prev[0], prev[1], cur[0], cur[1]) in visited_edges:
                        valid = False
                        break
                    visited_edges.add((prev[0], prev[1], cur[0], cur[1]))
                if not valid:
                    continue
    # Deduplicate chains by unordered endpoint pixels.
    unique = []
    seen = set()
    for edge in edges:
        pts = edge["points"]
        sig = (edge["u"], edge["v"], tuple(sorted((pts[0], pts[-1]))), len(pts))
        if sig in seen:
            continue
        seen.add(sig)
        unique.append(edge)
    for edge in unique:
        nodes[edge["u"]]["arms"].append(edge)
        if edge["v"] != edge["u"]:
            nodes[edge["v"]]["arms"].append(edge)
    return nodes, unique, node_of, degree


def _polyline_length(points):
    return sum(
        math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:])
    )


def _edge_points_from(edge, start_node):
    if edge["u"] == start_node:
        return list(edge["points"])
    return list(reversed(edge["points"]))


def _arm_direction(edge, start_node, center):
    points = _edge_points_from(edge, start_node)
    if len(points) < 2:
        return (0.0, 0.0)
    # Skip the node center pixel and look a few pixels down the arm.
    max_index = min(len(points) - 1, 6)
    for index in range(max_index, 0, -1):
        px, py = points[index]
        dx, dy = px - center[0], py - center[1]
        length = math.hypot(dx, dy)
        if length >= 2.0:
            return (dx / length, dy / length)
    px, py = points[-1]
    dx, dy = px - center[0], py - center[1]
    length = math.hypot(dx, dy)
    if length <= 1e-9:
        return (0.0, 0.0)
    return (dx / length, dy / length)


def _angle_between(a, b):
    dot = max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1]))
    return math.degrees(math.acos(dot))


def _trace(rgb, detections):
    height, width = rgb.shape[:2]
    cleaned, warnings = _clean_detections(detections, width, height)
    if width < 4 or height < 4:
        return _empty(["Crop is too small for wire tracing."])
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    if float(gray.mean()) < 110:
        gray = 255 - gray
    try:
        _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    except cv2.error:
        binary = np.where(gray < 180, 255, 0).astype(np.uint8)
    ink = (binary > 0).astype(np.uint8)
    if int(ink.sum()) < 4:
        return _empty(warnings + ["No dark ink found in crop."])

    # Remove tiny isolated specks before symbol masking.
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    clean = np.zeros_like(ink)
    for label in range(1, count):
        if stats[label, cv2.CC_STAT_AREA] >= 3:
            clean[labels == label] = 1
    ink = clean

    # Blank symbol interiors so only wires outside symbols are traced.
    for det in cleaned:
        x1, y1, x2, y2 = det["pixels"]
        ix1 = max(0, int(math.floor(x1)) - 1)
        iy1 = max(0, int(math.floor(y1)) - 1)
        ix2 = min(width - 1, int(math.ceil(x2)) + 1)
        iy2 = min(height - 1, int(math.ceil(y2)) + 1)
        if ix2 >= ix1 and iy2 >= iy1:
            ink[iy1 : iy2 + 1, ix1 : ix2 + 1] = 0

    if int(ink.sum()) < 6:
        return _empty(warnings + ["No wire ink outside symbol boxes."])

    distance = cv2.distanceTransform(ink, cv2.DIST_L2, 5)
    skeleton = _thin(ink)
    if int(skeleton.sum()) == 0:
        return _empty(warnings + ["No traceable wire skeleton."])

    min_wire = max(9.0, round(0.018 * max(width, height), 2))
    min_spur = max(3.0, min_wire * 0.45)
    nodes, edges, node_of, degree = _skeleton_graph(skeleton)
    if not edges:
        return _empty(warnings + ["No wire segments found."])

    # Typical wire half-width for junction dot detection.
    sk_ys, sk_xs = np.where(skeleton > 0)
    if len(sk_ys):
        widths = distance[sk_ys, sk_xs]
        typical = float(np.median(widths))
    else:
        typical = 1.0
    typical = max(typical, 0.75)

    # Drop tiny components / paths and junction spurs.
    def edge_alive(edge):
        u, v = nodes.get(edge["u"]), nodes.get(edge["v"])
        if u is None or v is None:
            return False
        if edge["u"] == edge["v"]:
            return False
        if edge["length"] < min_wire and not (u["junction"] and v["junction"]):
            return False
        return True

    alive = [edge for edge in edges if edge_alive(edge)]
    # Prune short leaf spurs hanging off junctions.
    changed = True
    while changed:
        changed = False
        for edge in list(alive):
            u, v = nodes[edge["u"]], nodes[edge["v"]]
            if edge["length"] < min_spur and (u["junction"] != v["junction"]):
                leaf = v if u["junction"] else u
                other = u if leaf is v else v
                if other["junction"] and not leaf["junction"]:
                    if len([a for a in alive if a is not edge and leaf in (nodes[a["u"]], nodes[a["v"]])]) == 0:
                        alive.remove(edge)
                        changed = True
                        break
    # Drop isolated short paths and leaf-only fragments.
    alive = [
        edge
        for edge in alive
        if edge["length"] >= min_wire
        or (nodes[edge["u"]]["junction"] and nodes[edge["v"]]["junction"])
    ]

    # Rebuild arms on the live graph.
    for cluster in nodes.values():
        cluster["arms"] = []
    for edge in alive:
        nodes[edge["u"]]["arms"].append(edge)
        nodes[edge["v"]]["arms"].append(edge)

    # Junction analysis.  Bare 4-way crossings are merged straight through.
    junction_records = []
    removed_edges = set()
    removed_nodes = set()
    merged_edges = []
    for node_id, node in list(nodes.items()):
        if not node["junction"] or node_id in removed_nodes:
            continue
        arms = [a for a in node["arms"] if id(a) not in removed_edges]
        if len(arms) < 3:
            continue
        center = node["center"]
        cx, cy = int(round(center[0])), int(round(center[1]))
        radius = max(2, int(math.ceil(typical * 2.5 + 2)))
        y0, y1 = max(0, cy - radius), min(height, cy + radius + 1)
        x0, x1 = max(0, cx - radius), min(width, cx + radius + 1)
        local_max = float(distance[y0:y1, x0:x1].max()) if y1 > y0 and x1 > x0 else 0.0
        has_dot = local_max >= max(typical * 1.75, typical + 0.85)
        directions = [_arm_direction(edge, node_id, center) for edge in arms]

        if len(arms) == 4 and not has_dot:
            # Pair arms that continue straight through the crossing.
            best_pairs = None
            best_score = -1.0
            candidates = [(0, 1, 2, 3), (0, 2, 1, 3), (0, 3, 1, 2)]
            for a, b, c, d in candidates:
                opposite1 = _angle_between(directions[a], directions[b])
                opposite2 = _angle_between(directions[c], directions[d])
                score = min(opposite1, opposite2)
                if score > best_score:
                    best_score = score
                    best_pairs = ((a, b), (c, d))
            if best_pairs and best_score >= 135.0:
                for a_index, b_index in best_pairs:
                    e1, e2 = arms[a_index], arms[b_index]
                    p1 = _edge_points_from(e1, node_id)
                    p2 = list(reversed(_edge_points_from(e2, node_id)))
                    combined = p1 + [tuple(center)] + p2
                    other_u = e1["v"] if e1["u"] == node_id else e1["u"]
                    other_v = e2["v"] if e2["u"] == node_id else e2["u"]
                    merged = {
                        "u": other_u,
                        "v": other_v,
                        "points": combined,
                        "length": _polyline_length(combined),
                    }
                    merged_edges.append(merged)
                    if other_u in nodes and other_u != node_id:
                        nodes[other_u]["arms"].append(merged)
                    if other_v in nodes and other_v not in (node_id, other_u):
                        nodes[other_v]["arms"].append(merged)
                    removed_edges.add(id(e1))
                    removed_edges.add(id(e2))
                removed_nodes.add(node_id)
                continue
            # Ambiguous multi-arm junction without a dot: record unverified evidence.
            junction_records.append(
                {
                    "point": [round(center[0], 2), round(center[1], 2)],
                    "kind": "tee",
                    "verified": False,
                }
            )
            warnings.append(
                f"Ambiguous unverified junction near pixel ({round(center[0])}, {round(center[1])})."
            )
            continue

        if has_dot:
            kind, verified = "dot", True
        elif len(arms) == 3:
            best_opposite = max(
                _angle_between(directions[i], directions[j])
                for i in range(3)
                for j in range(i + 1, 3)
            )
            kind, verified = "tee", best_opposite >= 135.0
            if not verified:
                warnings.append(
                    f"Tee junction near pixel ({round(center[0])}, {round(center[1])}) is unverified."
                )
        else:
            kind, verified = "tee", False
            warnings.append(
                f"Unverified junction near pixel ({round(center[0])}, {round(center[1])})."
            )
        junction_records.append(
            {
                "point": [round(center[0], 2), round(center[1], 2)],
                "kind": kind,
                "verified": bool(verified),
            }
        )

    final_edges = [edge for edge in alive if id(edge) not in removed_edges] + merged_edges

    # Convert polylines to straight segments.
    segments = []
    seen_segments = set()
    simplified_edges = []
    for edge in final_edges:
        node_u, node_v = nodes.get(edge["u"]), nodes.get(edge["v"])
        if node_u is None or node_v is None:
            continue
        points = _edge_points_from(edge, edge["u"])
        if edge["u"] not in removed_nodes:
            points = [tuple(node_u["center"])] + points
        if edge["v"] not in removed_nodes and edge["v"] != edge["u"]:
            points = points + [tuple(node_v["center"])]
        if len(points) < 2:
            continue
        # Remove consecutive duplicates.
        clean_points = []
        for point in points:
            point = (float(point[0]), float(point[1]))
            if not clean_points or math.hypot(
                point[0] - clean_points[-1][0], point[1] - clean_points[-1][1]
            ) > 1e-6:
                clean_points.append(point)
        if len(clean_points) < 2:
            continue
        approx = _rdp(clean_points, 1.35)
        simplified_edges.append((edge, approx))
        for a, b in zip(approx, approx[1:]):
            if math.hypot(b[0] - a[0], b[1] - a[1]) < 0.75:
                continue
            seg = (
                (round(a[0], 2), round(a[1], 2)),
                (round(b[0], 2), round(b[1], 2)),
            )
            key = tuple(sorted(seg))
            if key in seen_segments:
                continue
            seen_segments.add(key)
            segments.append([[seg[0][0], seg[0][1]], [seg[1][0], seg[1][1]]])

    # Contacts: wire segment ends near a symbol box side.
    contacts = []
    snaps = {}
    for det in cleaned:
        bx1, by1, bx2, by2 = det["pixels"]
        bw, bh = bx2 - bx1, by2 - by1
        tol = max(4.0, min(10.0, 0.07 * min(bw, bh) + 2.0))
        best = {}
        for seg_index, seg in enumerate(segments):
            for end_index in (0, 1):
                px, py = seg[end_index]
                ox, oy = seg[1 - end_index]
                seg_len = math.hypot(px - ox, py - oy)
                if seg_len < 2.5:
                    continue
                # The other end must leave the symbol box (not run inside it).
                if bx1 - 1.0 <= ox <= bx2 + 1.0 and by1 - 1.0 <= oy <= by2 + 1.0:
                    if bx1 < ox < bx2 and by1 < oy < by2:
                        continue
                distances = []
                if by1 - tol <= py <= by2 + tol:
                    distances.append(("left", abs(px - bx1), (bx1, min(by2, max(by1, py)))))
                    distances.append(("right", abs(px - bx2), (bx2, min(by2, max(by1, py)))))
                if bx1 - tol <= px <= bx2 + tol:
                    distances.append(("top", abs(py - by1), (min(bx2, max(bx1, px)), by1)))
                    distances.append(("bottom", abs(py - by2), (min(bx2, max(bx1, px)), by2)))
                if not distances:
                    continue
                side, dist, point = min(distances, key=lambda item: item[1])
                if dist > tol:
                    continue
                # Require the segment to point away from the box side.
                vx, vy = ox - point[0], oy - point[1]
                if side in ("left", "right") and abs(vx) < 1.0:
                    continue
                if side in ("top", "bottom") and abs(vy) < 1.0:
                    continue
                confidence = 0.94 - 0.055 * dist - 0.10 * max(0.0, 1.0 - seg_len / (min_wire * 2.0))
                confidence = round(max(0.45, min(0.98, confidence)), 2)
                candidate = {
                    "id": det["id"],
                    "point": [round(float(point[0]), 2), round(float(point[1]), 2)],
                    "side": side,
                    "confidence": confidence,
                    "_dist": dist,
                    "_len": seg_len,
                    "_seg": seg_index,
                    "_end": end_index,
                }
                previous = best.get(side)
                if previous is None or (candidate["_dist"], -candidate["_len"]) < (
                    previous["_dist"],
                    -previous["_len"],
                ):
                    best[side] = candidate
        for side in SIDES:
            if side in best:
                item = best[side]
                key = (item["_seg"], item["_end"])
                if key not in snaps or item["_dist"] < snaps[key][0]:
                    snaps[key] = (item["_dist"], item["point"])
                contacts.append(
                    {
                        "id": item["id"],
                        "point": item["point"],
                        "side": item["side"],
                        "confidence": item["confidence"],
                    }
                )
    # Snap a confirmed wire end to the symbol-side contact point it terminates on.
    for (seg_index, end_index), (_, point) in snaps.items():
        segments[seg_index][end_index] = [point[0], point[1]]

    if not segments:
        warnings.append("No wire segments passed length filtering.")
    if not contacts:
        warnings.append("No symbol contacts found along traced wires.")
    warnings = list(dict.fromkeys(warnings))
    junction_records.sort(key=lambda j: (j["point"][1], j["point"][0], j["kind"]))
    segments.sort(key=lambda s: (round(s[0][1], 2), round(s[0][0], 2), round(s[1][1], 2), round(s[1][0], 2)))
    return {
        "segments": segments,
        "junctions": junction_records,
        "contacts": contacts,
        "warnings": warnings,
    }


def trace_wires(rgb, detections):
    """Trace wires, junctions and symbol-side contacts in a crop.

    Args:
        rgb: HxWx3 uint8 RGB NumPy array in top-left pixel coordinates.
        detections: list of ``{id, class, box, score}`` dictionaries where
            boxes are normalized top-left ``[x1, y1, x2, y2]`` and classes use
            ``lab.detector.SINA_CLASSES`` values.

    Returns:
        JSON-safe dict with ``segments``, ``junctions``, ``contacts`` and
        ``warnings``.  All points are crop pixels from the top left.  Contact
        sides are geometric only; no electrical pin names are assigned.
    """
    if not isinstance(rgb, np.ndarray) or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("rgb must be an HxWx3 RGB NumPy array.")
    if rgb.dtype != np.uint8:
        raise ValueError("rgb must have dtype uint8.")
    height, width = rgb.shape[:2]
    if height < 4 or width < 4:
        return _empty(["Crop is too small for wire tracing."])
    try:
        return _trace(np.ascontiguousarray(rgb), detections)
    except cv2.error as exc:
        return _empty([f"Wire tracing failed: {exc}"])

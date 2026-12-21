"""Pure OpenCV/NumPy raster wire, junction and pin-contact tracer.

The public entry point is :func:`trace_wires`.  It takes an RGB crop and the
detector boxes in normalized top-left ``xyxy`` coordinates and returns
geometric wire segments, junctions and component contacts in crop pixels.

The implementation deliberately avoids component-class-specific wiring
rules: component interiors are masked, visible strokes outside the boxes are
skeletonised and converted to a geometric graph, and connections are decided
from ink evidence (junction dots, T junction geometry, endpoint contacts)
rather than from symbol semantics.  Ordinary line crossings therefore remain
unconnected while filled junction dots and T junctions merge nets.
"""

from __future__ import annotations

import heapq
import math
from collections import defaultdict

import cv2
import numpy as np

from .raster_wire_confidence import (
    clean_contact_evidence,
    junction_confidence,
    sanitize_evidence,
    segment_evidence_and_confidence,
)
from .raster_wire_geometry import (
    clean_polyline as _clean_polyline,
)
from .raster_wire_geometry import (
    polyline_length as _edge_length,
)
from .raster_wire_geometry import (
    polyline_point_at as _polyline_point_at,
)

# Input images larger than this are traced at a reduced working resolution and
# mapped back to original crop pixels.  This bounds memory and runtime for
# unusually large scans while preserving sub-pixel accuracy at normal sizes.
_MAX_WORK_DIM = 2200
_MAX_WORK_PIXELS = 3_200_000
_MAX_SKELETON_ITERATIONS = 80


def _empty_result(warnings=None):
    return {
        "segments": [],
        "junctions": [],
        "contacts": [],
        "warnings": list(warnings or []),
    }


def _as_float(value):
    return round(float(value), 2)


def _validate_inputs(rgb, detections):
    warnings = []
    if not isinstance(rgb, np.ndarray):
        raise ValueError("rgb input must be a NumPy array with shape HxWx3 and dtype uint8.")
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("rgb input must have shape HxWx3 (RGB channel order).")
    if rgb.dtype != np.uint8:
        raise ValueError("rgb input must have dtype uint8.")
    height, width = rgb.shape[:2]
    if height < 8 or width < 8:
        return None, None, ["Image is too small to trace wires."], []
    if height < 1 or width < 1:
        return None, None, ["Image is empty."], []

    if detections is None:
        detections = []
    boxes = []
    if not isinstance(detections, (list, tuple)):
        warnings.append("detections is not a list; ignored.")
        detections = []
    for index, item in enumerate(detections):
        if not isinstance(item, dict):
            warnings.append(f"Detection {index} is not a dict; ignored.")
            continue
        ident = item.get("id")
        if not isinstance(ident, str) or not ident.strip():
            warnings.append(f"Detection {index} has a missing or empty id; ignored.")
            continue
        box = item.get("box")
        try:
            if box is None or len(box) != 4:
                raise ValueError
            x1, y1, x2, y2 = (float(v) for v in box)
        except (TypeError, ValueError):
            warnings.append(f"Detection {index} has an invalid box; ignored.")
            continue
        if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
            warnings.append(f"Detection {index} has a non-finite box; ignored.")
            continue
        if x2 > x1 + 1e-5 and y2 > y1 + 1e-5:
            try:
                score = float(item.get("score", 0.0) or 0.0)
            except (TypeError, ValueError):
                score = 0.0
            if not math.isfinite(score):
                score = 0.0
            boxes.append(
                {
                    "index": index,
                    "id": ident,
                    "class": str(item.get("class", "")),
                    "box": [x1, y1, x2, y2],
                    "score": score,
                }
            )
        else:
            warnings.append(f"Detection {index} has a degenerate box; ignored.")
    return rgb, boxes, warnings, []


def _working_copy(rgb):
    height, width = rgb.shape[:2]
    scale = 1.0
    max_dim = max(height, width)
    if max_dim > _MAX_WORK_DIM:
        scale = _MAX_WORK_DIM / float(max_dim)
    if height * width * scale * scale > _MAX_WORK_PIXELS:
        scale = min(scale, math.sqrt(_MAX_WORK_PIXELS / float(height * width)))
    if scale < 1.0:
        new_w = max(8, int(round(width * scale)))
        new_h = max(8, int(round(height * scale)))
        resized = cv2.resize(rgb, (new_w, new_h), interpolation=cv2.INTER_AREA)
        return resized, new_w / float(width), new_h / float(height)
    return rgb, 1.0, 1.0


def _estimate_stroke_width(mask, boxes):
    """Estimate the dominant stroke width in pixels from the ink mask."""
    height, width = mask.shape
    work = mask.copy()
    for box in boxes:
        x1, y1, x2, y2 = box["px"]
        ix1, iy1 = max(0, int(math.floor(x1))), max(0, int(math.floor(y1)))
        ix2, iy2 = min(width, int(math.ceil(x2)) + 1), min(height, int(math.ceil(y2)) + 1)
        if ix2 > ix1 and iy2 > iy1:
            work[iy1:iy2, ix1:ix2] = False
    source = work if int(work.sum()) >= 80 else mask
    if not source.any():
        return 2.0
    # The distance transform along thin strokes peaks at about half the width.
    dist = cv2.distanceTransform(source.astype(np.uint8), cv2.DIST_L2, 3)
    values = dist[dist > 0]
    if values.size == 0:
        return 2.0
    # Use a high percentile of local ridge values; diagonal lines and crossings
    # inflate small samples, so only take the upper part of the thin-stroke
    # distance distribution rather than the maximum.
    peak = float(np.percentile(values, 90))
    width_est = 2.0 * peak
    # Horizontal/vertical run-length mode provides a second, robust estimate
    # for crisp axis-aligned scans and corrects the DT bias on anti-aliased ink.
    runs = []
    step_y = max(1, height // 160)
    step_x = max(1, width // 160)
    for row in source[::step_y, :]:
        padded = np.concatenate(([0], row.astype(np.uint8), [0]))
        changes = np.flatnonzero(np.diff(padded.astype(np.int8)))
        if changes.size >= 2:
            lengths = changes[1::2] - changes[::2]
            runs.extend(lengths[(lengths >= 1) & (lengths <= 24)].tolist())
    for col in source[:, ::step_x].T:
        padded = np.concatenate(([0], col.astype(np.uint8), [0]))
        changes = np.flatnonzero(np.diff(padded.astype(np.int8)))
        if changes.size >= 2:
            lengths = changes[1::2] - changes[::2]
            runs.extend(lengths[(lengths >= 1) & (lengths <= 24)].tolist())
    if len(runs) >= 30:
        hist = np.bincount(np.asarray(runs, dtype=np.int32), minlength=25)
        # Weight neighbouring bins to avoid parity flipping for 2-3 px strokes.
        smooth = hist.astype(np.float32).copy()
        smooth[1:-1] = hist[1:-1] + 0.35 * (hist[:-2] + hist[2:])
        smooth[0] = 0
        mode = int(np.argmax(smooth[1:]) + 1)
        if 1 <= mode <= 24:
            run_est = float(mode)
            # Distance-transform peaks include junction blobs and blur; blend
            # with the run-length mode for a stable stroke-width estimate.
            width_est = 0.55 * run_est + 0.45 * width_est
    return float(np.clip(width_est, 1.2, 24.0))


def _binarize(rgb, boxes, *, return_flat=False):
    """Flatten uneven paper illumination and threshold dark ink."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    if float(np.median(gray)) < 127.5:
        # Inverted (light-on-dark) schematic or negative scan.
        gray = (255 - gray).astype(np.uint8)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    # Rough stroke width from a global Otsu pass determines the background
    # closing radius so thick strokes are filled without swallowing large art.
    _, rough = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    rough_bool = rough > 0
    if rough_bool.any():
        dist = cv2.distanceTransform(rough_bool.astype(np.uint8), cv2.DIST_L2, 3)
        rough_lw = float(np.clip(2.0 * float(np.percentile(dist[dist > 0], 92)), 1.5, 20.0))
    else:
        rough_lw = 3.0
    kernel_size = int(max(7, min(51, round(4.0 * rough_lw) + 3)))
    if kernel_size % 2 == 0:
        kernel_size += 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
    background = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, kernel)
    background = np.maximum(background, 1).astype(np.float32)
    flat = np.clip(gray.astype(np.float32) * 255.0 / background, 0, 255).astype(np.uint8)
    threshold, ink = cv2.threshold(flat, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    def _finish(mask):
        if return_flat:
            return mask, flat, float(threshold)
        return mask

    # Avoid thresholding almost blank paper into noise.
    frac = float((ink > 0).mean())
    if frac > 0.55 or threshold >= 254:
        # Fall back to a local adaptive threshold for unusual gradients.
        ink = cv2.adaptiveThreshold(
            flat, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 11
        )
        return _finish(ink > 0)
    strong = ink > 0
    if frac > 0.15 or not strong.any():
        return _finish(strong)
    # Recover faded lines that global Otsu grouped with paper.  Weak pixels are
    # only accepted when they form an elongated component away from the strong
    # stroke halo (so JPEG ringing / antialiasing does not thicken every line).
    values = flat.astype(np.float32)
    background_pixels = values[~strong]
    if background_pixels.size:
        background_median = float(np.median(background_pixels))
        noise_mad = float(
            np.median(np.abs(background_pixels - background_median))
        ) * 1.4826
    else:
        background_median = float(np.median(values))
        noise_mad = 0.0
    weak_threshold = max(
        float(threshold), background_median - max(7.0, 2.5 * noise_mad)
    )
    weak = values <= weak_threshold
    if np.array_equal(weak, strong) or not weak.any():
        return _finish(strong)
    guard_radius = max(2, int(round(0.85 * rough_lw)))
    guard_kernel = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (2 * guard_radius + 1, 2 * guard_radius + 1)
    )
    near_strong = cv2.dilate(strong.astype(np.uint8), guard_kernel) > 0
    outer = (weak & ~strong & ~near_strong).astype(np.uint8)
    if not outer.any():
        return _finish(strong)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(outer, connectivity=8)
    min_length = max(4.0 * rough_lw, 12.0)
    min_area = max(16.0, 4.0 * rough_lw * rough_lw)
    kept_labels = []
    for label in range(1, count):
        _x, _y, bw, bh, area = stats[label]
        if max(float(bw), float(bh)) >= min_length or float(area) >= min_area:
            kept_labels.append(label)
    if not kept_labels:
        return _finish(strong)
    kept_seeds = np.isin(labels, kept_labels)
    grown = cv2.dilate(kept_seeds.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    extra = kept_seeds | (grown & weak & ~near_strong)
    if float(extra.mean()) > 0.08:
        return _finish(strong)
    return _finish(strong | extra)


def _erase_decorative_circles(rgb, ink, masked, lw, boxes):
    """Suppress circular decoration/ring ink (pin bubbles, symbol circles)."""
    cuts = []
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    if float(np.median(gray)) < 127.5:
        gray = (255 - gray).astype(np.uint8)
    height, width = gray.shape[:2]
    if min(height, width) < 24:
        return cuts
    hough_scale = min(1.0, 700.0 / float(max(height, width)))
    if hough_scale < 1.0:
        small = cv2.resize(
            gray,
            (
                max(8, int(round(width * hough_scale))),
                max(8, int(round(height * hough_scale))),
            ),
            interpolation=cv2.INTER_AREA,
        )
    else:
        small = gray
    blur = cv2.GaussianBlur(small, (3, 3), 0)
    min_radius = max(2, int(round(1.2 * lw * hough_scale)))
    max_radius = max(
        min_radius + 2, int(round(min(small.shape[:2]) * 0.35))
    )
    min_dist = max(6, int(round(2.5 * lw * hough_scale)))
    try:
        circles = cv2.HoughCircles(
            blur,
            cv2.HOUGH_GRADIENT,
            dp=1,
            minDist=min_dist,
            param1=100,
            param2=42,
            minRadius=min_radius,
            maxRadius=max_radius,
        )
    except cv2.error:
        return cuts
    if circles is None:
        return cuts
    yy, xx = np.mgrid[0:height, 0:width]
    band = max(2.5, 0.85 * lw)
    angles = np.linspace(0.0, 2.0 * math.pi, 72, endpoint=False)
    for cx_s, cy_s, r_s in circles[0]:
        cx = float(cx_s) / hough_scale
        cy = float(cy_s) / hough_scale
        radius = float(r_s) / hough_scale
        if radius < max(2.0, 1.1 * lw) or radius > min(height, width) * 0.4:
            continue
        # Circles enclosed by, or centred on, a detected component box are
        # symbol artwork masked later; erasing their spill-over would cut pin
        # leads.  A transistor symbol circle, for instance, is routinely
        # centred inside its annotation box while protruding slightly beyond
        # it.
        skip_circle = False
        for box in boxes:
            bx1, by1, bx2, by2 = box["px"]
            margin = band + 2.0
            if (
                cx - radius >= bx1 - margin
                and cx + radius <= bx2 + margin
                and cy - radius >= by1 - margin
                and cy + radius <= by2 + margin
            ):
                skip_circle = True
                break
        if skip_circle:
            continue
        # Verify that the circumference is actually a (near-)closed ring.
        # Semicircular jumper arcs only cover about half the angles and must
        # not be mistaken for decorative circles.
        good = 0
        for angle in angles:
            hit = False
            for rr in np.linspace(radius - band, radius + band, 9):
                x = int(round(cx + rr * math.cos(angle)))
                y = int(round(cy + rr * math.sin(angle)))
                if 0 <= x < width and 0 <= y < height and ink[y, x]:
                    hit = True
                    break
            if hit:
                good += 1
        if good < 56:  # >= 78% angular coverage (closed ring)
            continue
        x0 = max(0, int(math.floor(cx - radius - band - 1)))
        x1 = min(width, int(math.ceil(cx + radius + band + 2)))
        y0 = max(0, int(math.floor(cy - radius - band - 1)))
        y1 = min(height, int(math.ceil(cy + radius + band + 2)))
        if x1 <= x0 or y1 <= y0:
            continue
        local_x = xx[y0:y1, x0:x1] - cx
        local_y = yy[y0:y1, x0:x1] - cy
        dist = np.hypot(local_x, local_y)
        ring = np.abs(dist - radius) <= band
        sub = masked[y0:y1, x0:x1]
        if ring.any():
            sub[ring] = False
            cuts.append((cx, cy, radius, band))
    return cuts


def _zhang_suen(mask):
    """Vectorised Zhang-Suen thinning of a boolean mask."""
    img = mask.astype(np.uint8)
    if not img.any():
        return img
    initial_pixels = int(img.sum())
    residual_tolerance = max(2, initial_pixels // 4000)
    for iteration in range(_MAX_SKELETON_ITERATIONS):
        changed = False
        removed = 0
        for sub in (0, 1):
            p = np.pad(img, 1)
            p2 = p[:-2, 1:-1]
            p3 = p[:-2, 2:]
            p4 = p[1:-1, 2:]
            p5 = p[2:, 2:]
            p6 = p[2:, 1:-1]
            p7 = p[2:, :-2]
            p8 = p[1:-1, :-2]
            p9 = p[:-2, :-2]
            count = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
            transitions = (
                ((p2 == 0) & (p3 == 1)).astype(np.uint8)
                + ((p3 == 0) & (p4 == 1))
                + ((p4 == 0) & (p5 == 1))
                + ((p5 == 0) & (p6 == 1))
                + ((p6 == 0) & (p7 == 1))
                + ((p7 == 0) & (p8 == 1))
                + ((p8 == 0) & (p9 == 1))
                + ((p9 == 0) & (p2 == 1))
            )
            base = (img == 1) & (count >= 2) & (count <= 6) & (transitions == 1)
            if sub == 0:
                cond = base & ((p2 * p4 * p6) == 0) & ((p4 * p6 * p8) == 0)
            else:
                cond = base & ((p2 * p4 * p8) == 0) & ((p2 * p6 * p8) == 0)
            if cond.any():
                removed += int(cond.sum())
                img[cond] = 0
                changed = True
        if not changed:
            break
        # A handful of stubborn pixels can otherwise keep parallel thinning
        # looping for dozens of extra passes on large antialiased figures.
        if iteration >= 3 and removed <= residual_tolerance:
            break
    return img


def _clean_skeleton(skel):
    """Remove redundant staircase/elbow pixels that create false junctions.

    Zhang-Suen leaves occasional 2x2 elbows on diagonal strokes; in raw
    8-connectivity those pixels look like branches and merge long diagonal
    segments into spurious node clusters.  Sequentially deleting simple
    non-endpoint pixels preserves the 8-connected path while producing a
    minimal one-pixel skeleton.
    """
    ys, xs = np.nonzero(skel)
    if len(ys) == 0:
        return skel.astype(bool)
    pixels = set(zip(ys.tolist(), xs.tolist(), strict=True))
    arr = skel.astype(np.uint8).copy()
    changed = True
    passes = 0
    while changed and passes < 12:
        changed = False
        passes += 1
        for point in sorted(pixels):
            if point not in pixels:
                continue
            y, x = point
            neighbors = []
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dy == 0 and dx == 0:
                        continue
                    q = (y + dy, x + dx)
                    if q in pixels:
                        neighbors.append(q)
            count = len(neighbors)
            if count < 2:
                continue
            in_block = False
            if count == 2:
                for dy in (-1, 0):
                    for dx in (-1, 0):
                        if all(
                            (y + dy + oy, x + dx + ox) in pixels
                            for oy in (0, 1)
                            for ox in (0, 1)
                        ):
                            in_block = True
                            break
                    if in_block:
                        break
                if not in_block:
                    continue
            nset = set(neighbors)
            first = next(iter(nset))
            stack = [first]
            seen = {first}
            while stack:
                cy, cx = stack.pop()
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        if dy == 0 and dx == 0:
                            continue
                        q = (cy + dy, cx + dx)
                        if q in nset and q not in seen:
                            seen.add(q)
                            stack.append(q)
            if len(seen) == len(nset):
                pixels.remove(point)
                arr[y, x] = 0
                changed = True
    return arr.astype(bool)


def _neighbor_count(mask):
    p = np.pad(mask.astype(np.uint8), 1)
    total = np.zeros(mask.shape, dtype=np.uint8)
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            if dy == 1 and dx == 1:
                continue
            total += p[dy : dy + mask.shape[0], dx : dx + mask.shape[1]]
    return total


class _Graph:
    """Mutable geometric graph with node clusters and polyline edges."""

    def __init__(self):
        self.nodes = {}  # node_id -> {"point": [x,y], "edges": set()}
        self.edges = {}  # edge_id -> {"a": int|None, "b": int|None, "points": ndarray}
        self._next_node = 0
        self._next_edge = 0

    def add_node(self, point):
        node_id = self._next_node
        self._next_node += 1
        self.nodes[node_id] = {"point": np.asarray(point, dtype=np.float64), "edges": set()}
        return node_id

    def remove_node(self, node_id):
        node = self.nodes.pop(node_id, None)
        if node is None:
            return
        for edge_id in list(node["edges"]):
            self.remove_edge(edge_id)

    def add_edge(self, a, b, points):
        edge_id = self._next_edge
        self._next_edge += 1
        pts = np.asarray(points, dtype=np.float64)
        if len(pts) < 2:
            return None
        self.edges[edge_id] = {"a": a, "b": b, "points": pts}
        if a is not None:
            self.nodes[a]["edges"].add(edge_id)
        if b is not None and b != a:
            self.nodes[b]["edges"].add(edge_id)
        elif b is not None:
            self.nodes[b]["edges"].add(edge_id)
        return edge_id

    def remove_edge(self, edge_id):
        edge = self.edges.pop(edge_id, None)
        if edge is None:
            return
        for node_id in (edge["a"], edge["b"]):
            if node_id in self.nodes:
                self.nodes[node_id]["edges"].discard(edge_id)

    def degree(self, node_id):
        return len(self.nodes[node_id]["edges"])

    def edge_length(self, edge_id):
        return _edge_length(self.edges[edge_id]["points"])

    def other(self, edge_id, node_id):
        edge = self.edges[edge_id]
        if edge["a"] == node_id:
            return edge["b"]
        return edge["a"]

    def oriented_points(self, edge_id, from_node):
        edge = self.edges[edge_id]
        pts = edge["points"]
        if edge["a"] == from_node:
            return pts.copy()
        return pts[::-1].copy()


def _skeleton_to_graph(skel):
    """Build a clean geometric graph from a binary skeleton."""
    graph = _Graph()
    height, width = skel.shape
    counts = _neighbor_count(skel)
    node_mask = skel & ((counts == 1) | (counts >= 3))
    regular = skel & ~node_mask & (counts >= 1)

    node_lut = np.zeros((height, width), dtype=np.int32)
    if node_mask.any():
        count, labels = cv2.connectedComponents(node_mask.astype(np.uint8), connectivity=8)
        ys_all, xs_all = np.nonzero(node_mask)
        lab_values = labels[ys_all, xs_all]
        order = np.argsort(lab_values, kind="stable")
        sorted_labels = lab_values[order]
        ys_sorted = ys_all[order]
        xs_sorted = xs_all[order]
        unique_labels, starts = np.unique(sorted_labels, return_index=True)
        ends = np.r_[starts[1:], len(sorted_labels)]
        for label, start, end in zip(unique_labels.tolist(), starts.tolist(), ends.tolist(), strict=True):
            if label == 0:
                continue
            ys = ys_sorted[start:end]
            xs = xs_sorted[start:end]
            point = [float(xs.mean()), float(ys.mean())]
            node_id = graph.add_node(point)
            node_lut[ys, xs] = node_id + 1
        del count

    # Trace connected regular chains.
    if regular.any():
        count, labels = cv2.connectedComponents(regular.astype(np.uint8), connectivity=8)
        ys_all, xs_all = np.nonzero(regular)
        lab_values = labels[ys_all, xs_all]
        order = np.argsort(lab_values, kind="stable")
        sorted_labels = lab_values[order]
        ys_sorted = ys_all[order]
        xs_sorted = xs_all[order]
        unique_labels, starts = np.unique(sorted_labels, return_index=True)
        ends = np.r_[starts[1:], len(sorted_labels)]
        for label, start, end in zip(unique_labels.tolist(), starts.tolist(), ends.tolist(), strict=True):
            if label == 0:
                continue
            ys = ys_sorted[start:end]
            xs = xs_sorted[start:end]
            pixels = set(zip(ys.tolist(), xs.tolist(), strict=True))
            if not pixels:
                continue
            # Local adjacency inside this regular component.
            local_adj = {}
            for y, x in pixels:
                neigh = []
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        if dy == 0 and dx == 0:
                            continue
                        q = (y + dy, x + dx)
                        if q in pixels:
                            neigh.append(q)
                local_adj[(y, x)] = neigh
            ends = [p for p in pixels if len(local_adj[p]) <= 1]
            ordered = []
            is_path = len(ends) >= 2 or len(pixels) == 1 or len(ends) == 1
            if is_path and len(pixels) == 1:
                ordered = [min(pixels)]
            elif len(ends) >= 2:
                start = min(ends)
                prev = None
                cur = start
                visited = set()
                while cur is not None and cur not in visited:
                    visited.add(cur)
                    ordered.append(cur)
                    nxt = None
                    for q in sorted(local_adj[cur]):
                        if q != prev and q not in visited:
                            nxt = q
                            break
                    prev, cur = cur, nxt
                # Attach an unvisited tail if a chord unexpectedly branched.
                if len(visited) < len(pixels):
                    for leftover in sorted(pixels - visited):
                        if any(q in visited for q in local_adj[leftover]):
                            ordered.append(leftover)
            else:
                # Closed loop of regular pixels.
                ordered = sorted(pixels)
            coords = np.array([[x, y] for y, x in ordered], dtype=np.float64)

            def adjacent_nodes(pixel):
                py, px = pixel
                found = []
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        if dy == 0 and dx == 0:
                            continue
                        yy, xx = py + dy, px + dx
                        if 0 <= yy < height and 0 <= xx < width:
                            lut = int(node_lut[yy, xx])
                            if lut:
                                found.append(lut - 1)
                return found

            if is_path:
                start_nodes = adjacent_nodes(ordered[0])
                end_nodes = adjacent_nodes(ordered[-1])

                def nearest_node(nodes, coord, exclude=None):
                    pool = [nid for nid in nodes if nid != exclude]
                    if not pool:
                        pool = list(nodes)
                    if not pool:
                        return None
                    return min(
                        pool,
                        key=lambda nid: float(
                            np.hypot(
                                graph.nodes[nid]["point"][0] - coord[0],
                                graph.nodes[nid]["point"][1] - coord[1],
                            )
                        ),
                    )

                if len(ordered) == 1:
                    # A single bridge pixel may touch two node clusters.
                    unique_nodes = sorted(set(start_nodes))
                    start_nodes = unique_nodes
                    end_nodes = unique_nodes
                    a = nearest_node(start_nodes, coords[0])
                    b = nearest_node(end_nodes, coords[0], exclude=a)
                else:
                    a = nearest_node(start_nodes, coords[0])
                    b = nearest_node(end_nodes, coords[-1], exclude=a)
                if a is None:
                    a = graph.add_node(coords[0])
                if b is None:
                    b = graph.add_node(coords[-1])
                pts = coords
                if a is not None:
                    pts = np.vstack((graph.nodes[a]["point"][None, :], pts))
                if b is not None:
                    pts = np.vstack((pts, graph.nodes[b]["point"][None, :]))
                if len(pts) >= 2:
                    graph.add_edge(a, b, pts)
            else:
                # Pure closed loop without junction pixels (ring, letter O).
                if len(coords) >= 2:
                    loop_pts = np.vstack((coords[::-1], coords[-1][None, :]))
                    # Store closed loop as a special edge with polyline points.
                    edge_id = graph._next_edge
                    graph._next_edge += 1
                    graph.edges[edge_id] = {"a": None, "b": None, "points": loop_pts}
    # Drop regular chains that merely connect a node to itself inside a blob
    # when they are tiny (handled later with topology).
    return graph


def _prune_spurs(graph, spur_length, protected_nodes, *, prune_loops=True):
    """Iteratively remove short leaf branches and dissolve degree-2 nodes."""
    # Hollow terminal rings skeletonise into a small loop attached to one node.
    # They are not electrical junctions; drop small self-loop edges first.
    if prune_loops:
        for edge_id in list(graph.edges):
            edge = graph.edges[edge_id]
            # A self-loop returns to the same junction node and cannot change
            # connectivity between contacts; it is a decorative ring/bubble.
            if edge["a"] is not None and edge["a"] == edge["b"]:
                graph.remove_edge(edge_id)
    changed = True
    guard = 0
    while changed and guard < 500:
        guard += 1
        changed = False
        # Merge degree-2 nodes into continuous edges.
        for node_id in list(graph.nodes):
            if node_id not in graph.nodes:
                continue
            if graph.degree(node_id) != 2:
                continue
            edge_ids = sorted(graph.nodes[node_id]["edges"])
            if len(edge_ids) != 2:
                continue
            e1, e2 = edge_ids
            if e1 == e2:
                # A small loop attached to a single node; collapse it away.
                edge = graph.edges[e1]
                pts = edge["points"]
                if _edge_length(pts) <= max(12.0 * spur_length, 24.0):
                    graph.remove_edge(e1)
                    continue
            other1 = graph.other(e1, node_id)
            other2 = graph.other(e2, node_id)
            if other1 == node_id or other2 == node_id:
                continue
            pts1 = graph.oriented_points(e1, node_id)  # node -> other1
            pts2 = graph.oriented_points(e2, node_id)  # node -> other2
            # Concatenate other1 -> node -> other2, dropping duplicate join.
            merged = np.vstack((pts1[::-1], pts2[1:]))
            a, b = other1, other2
            graph.remove_edge(e1)
            graph.remove_edge(e2)
            if node_id in graph.nodes and not graph.nodes[node_id]["edges"]:
                graph.nodes.pop(node_id, None)
            if a is None and b is None:
                edge_id = graph._next_edge
                graph._next_edge += 1
                graph.edges[edge_id] = {"a": None, "b": None, "points": merged}
            else:
                graph.add_edge(a, b, merged)
            changed = True
        # Remove short leaf spurs.
        for node_id in list(graph.nodes):
            if node_id not in graph.nodes:
                continue
            if graph.degree(node_id) != 1:
                continue
            edge_id = next(iter(graph.nodes[node_id]["edges"]))
            other = graph.other(edge_id, node_id)
            if other == node_id:
                continue
            if _edge_length(graph.edges[edge_id]["points"]) < spur_length:
                if node_id in protected_nodes:
                    continue
                graph.remove_edge(edge_id)
                if node_id in graph.nodes and not graph.nodes[node_id]["edges"]:
                    graph.nodes.pop(node_id, None)
                if other in graph.nodes and not graph.nodes[other]["edges"]:
                    graph.nodes.pop(other, None)
                changed = True
    # Remove isolated nodes.
    for node_id in list(graph.nodes):
        if not graph.nodes[node_id]["edges"]:
            graph.nodes.pop(node_id, None)


def _near_any_box(point, boxes, margin):
    px, py = float(point[0]), float(point[1])
    for box in boxes:
        x1, y1, x2, y2 = box["px"]
        if x1 - margin <= px <= x2 + margin and y1 - margin <= py <= y2 + margin:
            return True
    return False


def _bridge_leaf_gaps(graph, boxes, lw, circle_cuts, gap_tolerance, max_rounds=64):
    """Bridge collinear leaf endpoints separated by tiny scan gaps.

    Leaves whose tip lies within ``lw`` of a detection box are excluded so a
    real contact stub is never short-circuited past its pin.  Gaps created by
    erasing a decorative circle are allowed a wider tolerance when both leaves
    sit on the erased ring and the chord midpoint also lies on the ring.
    """
    bridges = 0
    for _ in range(max_rounds):
        leaves = []
        for node_id in graph.nodes:
            if graph.degree(node_id) != 1:
                continue
            edge_id = next(iter(graph.nodes[node_id]["edges"]))
            other = graph.other(edge_id, node_id)
            if other == node_id:
                continue
            pts = graph.oriented_points(edge_id, node_id)
            if len(pts) < 2:
                continue
            probe, _ = _polyline_point_at(pts, max(2.0, 1.8 * lw))
            vec = pts[0] - probe
            norm = float(np.hypot(vec[0], vec[1]))
            if norm <= 1e-9:
                continue
            direction = vec / norm
            leaves.append((node_id, edge_id, pts[0].copy(), direction))
        best = None
        for i in range(len(leaves)):
            n_i, e_i, p_i, d_i = leaves[i]
            if _near_any_box(p_i, boxes, max(2.0, lw)):
                continue
            for j in range(i + 1, len(leaves)):
                n_j, e_j, p_j, d_j = leaves[j]
                if _near_any_box(p_j, boxes, max(2.0, lw)):
                    continue
                delta = p_j - p_i
                gap = float(np.hypot(delta[0], delta[1]))
                if gap < 1e-6:
                    continue
                allowed_gap = gap_tolerance
                circle_bridge = False
                if circle_cuts:
                    mid = (p_i + p_j) * 0.5
                    for cut_cx, cut_cy, cut_r, cut_band in circle_cuts:
                        special_gap = max(gap_tolerance, 2.5 * lw + 2.0 * cut_band)
                        if gap > special_gap:
                            continue
                        mid_dist = math.hypot(mid[0] - cut_cx, mid[1] - cut_cy)
                        if abs(mid_dist - cut_r) > cut_band + lw:
                            continue
                        dist_i = abs(
                            math.hypot(p_i[0] - cut_cx, p_i[1] - cut_cy) - cut_r
                        )
                        dist_j = abs(
                            math.hypot(p_j[0] - cut_cx, p_j[1] - cut_cy) - cut_r
                        )
                        if dist_i <= cut_band + lw and dist_j <= cut_band + lw:
                            allowed_gap = special_gap
                            circle_bridge = True
                            break
                if gap > allowed_gap:
                    continue
                # A circular cut meets a wire obliquely and leaves slightly
                # rotated stub tips; keep the spatial ring check strict while
                # allowing more tangent tolerance across a ring cut.
                min_opposite_dot = -0.25 if circle_bridge else -0.85
                if np.dot(d_i, d_j) > min_opposite_dot:
                    continue
                direction = delta / gap
                align_i = float(np.dot(d_i, direction))
                align_j = float(np.dot(-d_j, direction))
                min_align = 0.55 if circle_bridge else 0.86
                if align_i < min_align or align_j < min_align:
                    continue
                lateral = abs(d_i[0] * delta[1] - d_i[1] * delta[0])
                lateral_limit = max(1.5, 0.8 * lw)
                if circle_bridge:
                    lateral_limit = max(lateral_limit, 1.6 * lw)
                if lateral > lateral_limit:
                    continue
                mid = (p_i + p_j) * 0.5
                if _near_any_box(mid, boxes, 0.0):
                    continue
                score = gap + lateral * 2.0 + (2.0 - align_i - align_j) * lw * 4.0
                if best is None or score < best[0]:
                    best = (score, n_i, e_i, n_j, e_j)
        if best is None:
            break
        _, n_i, e_i, n_j, e_j = best
        if e_i == e_j:
            break
        other_i = graph.other(e_i, n_i)
        other_j = graph.other(e_j, n_j)
        pts_i = graph.oriented_points(e_i, n_i)  # n_i -> other_i
        pts_j = graph.oriented_points(e_j, n_j)  # n_j -> other_j
        merged = np.vstack((pts_i[::-1], pts_j[1:]))
        graph.remove_edge(e_i)
        graph.remove_edge(e_j)
        for nid in (n_i, n_j):
            if nid in graph.nodes and not graph.nodes[nid]["edges"]:
                graph.nodes.pop(nid, None)
        graph.add_edge(other_i, other_j, merged)
        bridges += 1
    return bridges


def _trace(image_rgb, boxes, scale_x, scale_y, original_size):
    height, width = image_rgb.shape[:2]
    warnings = []
    ink, flat_gray, ink_threshold = _binarize(image_rgb, boxes, return_flat=True)
    if not ink.any():
        warnings.append("No dark ink strokes were detected in the image.")
        return {
            "segments": [],
            "junctions": [],
            "contacts": [],
            "warnings": warnings,
        }
    if float(ink.mean()) > 0.18:
        warnings.append(
            "Too much dark ink detected (possible heavy noise or inverted scan); tracing skipped."
        )
        return {
            "segments": [],
            "junctions": [],
            "contacts": [],
            "warnings": warnings,
        }

    # Convert normalized boxes into working pixel coordinates.
    for box in boxes:
        x1, y1, x2, y2 = box["box"]
        box["px"] = [
            np.clip(x1 * width, 0, width - 1),
            np.clip(y1 * height, 0, height - 1),
            np.clip(x2 * width, 0, width - 1),
            np.clip(y2 * height, 0, height - 1),
        ]
    # Recompute px from original normalized scale: boxes were computed on the
    # resized width/height above, which already reflects working coordinates.
    lw = _estimate_stroke_width(ink, boxes)
    spur_length = max(3.0, 2.0 * lw)
    contact_search = max(3.5, 1.6 * lw)

    masked = ink.copy()
    for box in boxes:
        x1, y1, x2, y2 = box["px"]
        ix1 = max(0, int(math.floor(x1)))
        iy1 = max(0, int(math.floor(y1)))
        ix2 = min(width, int(math.ceil(x2)) + 1)
        iy2 = min(height, int(math.ceil(y2)) + 1)
        if ix2 > ix1 and iy2 > iy1:
            masked[iy1:iy2, ix1:ix2] = False

    # Detector boxes can follow symbol stroke centre lines, leaving a long
    # glyph-outline fringe just outside a box side.  Erase only long runs
    # parallel to a side (not short perpendicular leads or squeezed leads next
    # to a nearby box).
    if boxes:
        fringe = max(1, int(round(0.45 * lw)))
        expanded = []
        for box in boxes:
            x1, y1, x2, y2 = box["px"]
            ix1 = max(0, int(math.floor(x1)))
            iy1 = max(0, int(math.floor(y1)))
            ix2 = min(width, int(math.ceil(x2)) + 1)
            iy2 = min(height, int(math.ceil(y2)) + 1)
            expanded.append(
                (
                    max(0, ix1 - fringe),
                    max(0, iy1 - fringe),
                    min(width, ix2 + fringe),
                    min(height, iy2 + fringe),
                )
            )
        for index, box in enumerate(boxes):
            ex1, ey1, ex2, ey2 = expanded[index]
            if ex2 <= ex1 or ey2 <= ey1:
                continue
            x1, y1, x2, y2 = box["px"]
            ix1 = max(0, int(math.floor(x1)))
            iy1 = max(0, int(math.floor(y1)))
            ix2 = min(width, int(math.ceil(x2)) + 1)
            iy2 = min(height, int(math.ceil(y2)) + 1)
            allowed = np.ones((ey2 - ey1, ex2 - ex1), dtype=bool)
            for other_index in range(len(boxes)):
                if other_index == index:
                    continue
                ox1, oy1, ox2, oy2 = expanded[other_index]
                sx0, sy0 = max(ex1, ox1), max(ey1, oy1)
                sx1, sy1 = min(ex2, ox2), min(ey2, oy2)
                if sx1 > sx0 and sy1 > sy0:
                    allowed[sy0 - ey1 : sy1 - ey1, sx0 - ex1 : sx1 - ex1] = False
            if not allowed.any():
                continue

            def _erase_long_runs(side_region, allow_region, axis, min_len):
                if side_region.size == 0:
                    return
                occupied = np.any(side_region & allow_region, axis=axis)
                if not occupied.any():
                    return
                padded = np.concatenate(([False], occupied, [False]))
                changes = np.flatnonzero(padded[1:] != padded[:-1])
                for start, end in zip(changes[0::2], changes[1::2]):
                    if end - start < min_len:
                        continue
                    if axis == 1:
                        side_region[start:end, :] &= ~allow_region[start:end, :]
                    else:
                        side_region[:, start:end] &= ~allow_region[:, start:end]

            side_len_v = max(1, iy2 - iy1)
            side_len_h = max(1, ix2 - ix1)
            min_v = max(4.0 * lw, 0.65 * side_len_v)
            min_h = max(4.0 * lw, 0.65 * side_len_h)
            # Left/right vertical side bands.
            for c0, c1 in (
                (max(0, ix1 - fringe - ex1), max(0, ix1 - ex1)),
                (max(0, ix2 - ex1), min(ex2 - ex1, ix2 + fringe - ex1)),
            ):
                if c1 <= c0:
                    continue
                r0 = max(0, iy1 - ey1)
                r1 = min(ey2 - ey1, iy2 - ey1)
                if r1 <= r0:
                    continue
                region = masked[ey1 + r0 : ey1 + r1, ex1 + c0 : ex1 + c1]
                allow_region = allowed[r0:r1, c0:c1]
                _erase_long_runs(region, allow_region, axis=1, min_len=min_v)
            # Top/bottom horizontal side bands.
            for r0, r1 in (
                (max(0, iy1 - fringe - ey1), max(0, iy1 - ey1)),
                (max(0, iy2 - ey1), min(ey2 - ey1, iy2 + fringe - ey1)),
            ):
                if r1 <= r0:
                    continue
                c0 = max(0, ix1 - ex1)
                c1 = min(ex2 - ex1, ix2 - ex1)
                if c1 <= c0:
                    continue
                region = masked[ey1 + r0 : ey1 + r1, ex1 + c0 : ex1 + c1]
                allow_region = allowed[r0:r1, c0:c1]
                _erase_long_runs(region, allow_region, axis=0, min_len=min_h)

    circle_cuts = _erase_decorative_circles(image_rgb, ink, masked, lw, boxes)

    # Remove tiny isolated noise specks but keep junction dots attached to lines.
    num, labels, stats, _ = cv2.connectedComponentsWithStats(masked.astype(np.uint8), 8)
    min_area = max(2, int(round(0.35 * lw * lw)))
    for label in range(1, num):
        area = int(stats[label, cv2.CC_STAT_AREA])
        w_box = int(stats[label, cv2.CC_STAT_WIDTH])
        h_box = int(stats[label, cv2.CC_STAT_HEIGHT])
        if area < min_area and max(w_box, h_box) <= max(3, int(round(lw * 1.5))):
            masked[labels == label] = False

    ink_cc_count, ink_cc_labels, ink_cc_stats, _ = cv2.connectedComponentsWithStats(
        masked.astype(np.uint8), 8
    )

    # Small enclosed background regions identify hollow terminal rings and
    # letter bowls.  They are used later to tell a real wire ending in a
    # terminal circle from a detached glyph next to a component box.
    inv = (~masked).astype(np.uint8)
    hole_count, hole_labels, hole_stats, hole_centroids = cv2.connectedComponentsWithStats(
        inv, connectivity=4
    )
    del hole_labels
    holes = []
    max_hole_area = max(180.0, 14.0 * lw * lw)
    for label in range(1, hole_count):
        hx, hy, hw, hh, harea = hole_stats[label]
        if hx == 0 or hy == 0 or hx + hw >= width or hy + hh >= height:
            continue
        if harea < 4 or harea > max_hole_area:
            continue
        if max(hw, hh) / max(1, min(hw, hh)) > 2.2:
            continue
        holes.append(
            {
                "center": (float(hole_centroids[label][0]), float(hole_centroids[label][1])),
                "r_eq": math.sqrt(float(harea) / math.pi),
            }
        )

    skeleton = _clean_skeleton(_zhang_suen(masked) > 0)
    graph = _skeleton_to_graph(skeleton)

    # Protect endpoints near component boxes from short-spur pruning.
    protected = set()
    prune_box_margin = max(contact_search, 2.5 * lw)
    for node_id, node in graph.nodes.items():
        if graph.degree(node_id) == 1:
            point = node["point"]
            near_box = _near_any_box(point, boxes, prune_box_margin)
            near_cut = False
            for cut_cx, cut_cy, cut_r, cut_band in circle_cuts:
                if (
                    abs(
                        math.hypot(point[0] - cut_cx, point[1] - cut_cy) - cut_r
                    )
                    <= cut_band + lw + 1.0
                ):
                    near_cut = True
                    break
            if near_box or near_cut:
                protected.add(node_id)
    _prune_spurs(graph, spur_length, protected)

    # Identify leaf endpoints and extend them to the full ink extent (Zhang-Suen
    # shrinks a stroke end by roughly half a stroke width).
    def ink_at(x, y, radius=1):
        ix, iy = int(round(x)), int(round(y))
        x0, x1 = max(0, ix - radius), min(width, ix + radius + 1)
        y0, y1 = max(0, iy - radius), min(height, iy + radius + 1)
        if x1 <= x0 or y1 <= y0:
            return False
        return bool(masked[y0:y1, x0:x1].any())

    for node_id in list(graph.nodes):
        if node_id not in graph.nodes or graph.degree(node_id) != 1:
            continue
        edge_id = next(iter(graph.nodes[node_id]["edges"]))
        pts = graph.oriented_points(edge_id, node_id)  # node -> other end
        if len(pts) < 2:
            continue
        # Use the regular probe distance unless the edge bends sharply inside
        # it (short stub meeting a long perpendicular run); in that case use a
        # very local tangent so extension follows the stub, not the corner.
        total_len = _edge_length(pts)
        far_probe, _ = _polyline_point_at(pts, max(2.0, 1.8 * lw))
        chord = far_probe - pts[0]
        chord_len = float(np.hypot(chord[0], chord[1]))
        max_dev = 0.0
        if chord_len > 1e-9:
            chord_dir = chord / chord_len
            for k in range(1, 8):
                sample, _ = _polyline_point_at(
                    pts, min(total_len, max(2.0, 1.8 * lw)) * k / 8.0
                )
                rel = sample - pts[0]
                dev = abs(rel[0] * chord_dir[1] - rel[1] * chord_dir[0])
                max_dev = max(max_dev, dev)
        straight_limit = max(1.0, 0.30 * lw)
        if chord_len > 1e-9 and max_dev <= straight_limit:
            direction = pts[0] - far_probe
        else:
            window = min(total_len, max(2.0, 0.35 * lw))
            local_samples = []
            for k in range(7):
                d = window * k / 6.0
                p, _ = _polyline_point_at(pts, d)
                local_samples.append(p)
            local_arr = np.asarray(local_samples, dtype=np.float64)
            local_mean = local_arr.mean(axis=0)
            centered_local = local_arr - local_mean
            cov_local = centered_local.T @ centered_local
            try:
                evals, evecs = np.linalg.eigh(cov_local)
                direction = evecs[:, int(np.argmax(evals))]
            except np.linalg.LinAlgError:
                direction = pts[0] - local_arr[-1]
            if float(np.dot(direction, pts[0] - local_mean)) < 0:
                direction = -direction
        norm = float(np.hypot(direction[0], direction[1]))
        if norm <= 1e-9:
            continue
        direction = direction / norm
        # Determine the forward direction away from the wire interior.
        p0 = pts[0].copy()
        step = 0.75
        travelled = 0.0
        misses = 0
        last_good = 0.0
        max_extend = max(2.5, 2.0 * lw)
        while travelled < max_extend:
            probe = travelled + step
            nxt = p0 + direction * probe
            if ink_at(nxt[0], nxt[1], radius=1):
                travelled = probe
                last_good = probe
                misses = 0
            else:
                misses += 1
                if misses >= 2:
                    break
                travelled = probe
        if last_good > 0:
            new_point = p0 + direction * last_good
            graph.nodes[node_id]["point"] = new_point
            edge = graph.edges[edge_id]
            if edge["a"] == node_id:
                edge["points"][0] = new_point
            else:
                edge["points"][-1] = new_point

    # Bridge collinear leaf endpoints separated by tiny scan gaps.
    gap_tolerance = max(3.0, 1.25 * lw)
    _bridge_leaf_gaps(graph, boxes, lw, circle_cuts, gap_tolerance)

    _prune_spurs(graph, max(2.0, 1.1 * lw), protected)

    # Glyph stroke thickness can spill a few pixels out of a component box and
    # merge with the real lead right at a box corner, creating a tiny two-prong
    # fork on the wire.  Remove such fork prongs before contact detection so
    # the genuine lead becomes a leaf endpoint again.
    fork_guard = 0
    fork_changed = True
    while fork_changed and fork_guard < 16:
        fork_guard += 1
        fork_changed = False
        for node_id in list(graph.nodes):
            if node_id not in graph.nodes or graph.degree(node_id) < 3:
                continue
            node_point = graph.nodes[node_id]["point"]
            for box in boxes:
                bx1, by1, bx2, by2 = box["px"]
                box_margin = max(2.5 * lw, 12.0)
                if not (
                    bx1 - box_margin <= node_point[0] <= bx2 + box_margin
                    and by1 - box_margin <= node_point[1] <= by2 + box_margin
                ):
                    continue
                leaf_edges = []
                for eid in list(graph.nodes[node_id]["edges"]):
                    other = graph.other(eid, node_id)
                    if (
                        other is None
                        or other == node_id
                        or other not in graph.nodes
                        or graph.degree(other) != 1
                    ):
                        continue
                    leaf = graph.nodes[other]["point"]
                    if not (
                        bx1 - contact_search <= leaf[0] <= bx2 + contact_search
                        and by1 - contact_search <= leaf[1] <= by2 + contact_search
                    ):
                        continue
                    short_limit = max(3.5 * lw, 0.4 * min(bx2 - bx1, by2 - by1))
                    if graph.edge_length(eid) <= short_limit:
                        leaf_edges.append((eid, other))
                if len(leaf_edges) >= 2:
                    for eid, other in leaf_edges:
                        if eid in graph.edges:
                            graph.remove_edge(eid)
                        if other in graph.nodes and not graph.nodes[other]["edges"]:
                            graph.nodes.pop(other, None)
                    fork_changed = True
                    break
            if fork_changed:
                break

    # --- Contact detection for leaf endpoints ---------------------------------
    contacts = []
    contact_endpoints = {}  # node_id -> contact dict
    for node_id in list(graph.nodes):
        if node_id not in graph.nodes or graph.degree(node_id) != 1:
            continue
        edge_id = next(iter(graph.nodes[node_id]["edges"]))
        other = graph.other(edge_id, node_id)
        if other == node_id:
            continue
        pts = graph.oriented_points(edge_id, node_id)  # node -> other
        if len(pts) < 2:
            continue
        point = pts[0]
        probe, _ = _polyline_point_at(pts, max(2.0, 1.8 * lw))
        vec = point - probe
        norm = float(np.hypot(vec[0], vec[1]))
        direction = vec / norm if norm > 1e-9 else np.array([0.0, 0.0])
        candidate_boxes = []
        for box in boxes:
            x1, y1, x2, y2 = box["px"]
            # Ray from endpoint further along the outward wire direction.
            candidates = []
            if abs(direction[0]) > 1e-6:
                for side, xx in (("left", x1), ("right", x2)):
                    t = (xx - point[0]) / direction[0]
                    yy = point[1] + t * direction[1]
                    if y1 - 1e-6 <= yy <= y2 + 1e-6 and -1 <= t <= contact_search:
                        candidates.append((abs(t), side, (xx, yy)))
            if abs(direction[1]) > 1e-6:
                for side, yy in (("top", y1), ("bottom", y2)):
                    t = (yy - point[1]) / direction[1]
                    xx = point[0] + t * direction[0]
                    if x1 - 1e-6 <= xx <= x2 + 1e-6 and -1 <= t <= contact_search:
                        candidates.append((abs(t), side, (xx, yy)))
            if candidates:
                dist_t, side, hit = min(candidates, key=lambda c: c[0])
                box_dist = float(min(dist_t, math.hypot(point[0] - hit[0], point[1] - hit[1])))
                candidate_boxes.append((box_dist, box, side, hit))
        candidate_boxes.sort(key=lambda item: (item[0], item[1]["id"]))
        best_candidate = candidate_boxes[0] if candidate_boxes else None
        multiple_box_ambiguous = (
            len(candidate_boxes) >= 2
            and candidate_boxes[1][1]["id"] != candidate_boxes[0][1]["id"]
            and candidate_boxes[1][0] - candidate_boxes[0][0] <= max(1.5 * lw, 3.0)
        )
        if best_candidate is not None:
            box_dist, box, side, hit = best_candidate
            cx1, cy1, cx2, cy2 = box["px"]
            corner_margin = max(2.5, 0.8 * lw)
            near_corner = (
                abs(hit[0] - cx1) <= corner_margin or abs(hit[0] - cx2) <= corner_margin
            ) and (abs(hit[1] - cy1) <= corner_margin or abs(hit[1] - cy2) <= corner_margin)
            # A contact near a corner is only ambiguous when the approach
            # direction is diagonal enough to plausibly belong to either side.
            inward_normals = {
                "left": np.array([1.0, 0.0]),
                "right": np.array([-1.0, 0.0]),
                "top": np.array([0.0, 1.0]),
                "bottom": np.array([0.0, -1.0]),
            }
            ambiguous_corner = False
            if near_corner:
                near_horizontal = min(abs(hit[0] - cx1), abs(hit[0] - cx2)) <= corner_margin
                near_vertical = min(abs(hit[1] - cy1), abs(hit[1] - cy2)) <= corner_margin
                adjacent_sides = []
                if side in ("top", "bottom") and near_horizontal:
                    adjacent_sides.append("left" if abs(hit[0] - cx1) <= abs(hit[0] - cx2) else "right")
                if side in ("left", "right") and near_vertical:
                    adjacent_sides.append("top" if abs(hit[1] - cy1) <= abs(hit[1] - cy2) else "bottom")
                if adjacent_sides:
                    main_align = abs(float(np.dot(direction, inward_normals[side])))
                    alt_align = abs(float(np.dot(direction, inward_normals[adjacent_sides[0]])))
                    ambiguous_corner = main_align > 0.55 and alt_align > 0.55
            # Confirm ink evidence just outside the box along the wire ray;
            # lettering separated from the box must not become a fake contact.
            evidence = 0
            evidence_span = max(2, int(round(1.1 * lw)))
            for k in range(1, evidence_span + 1):
                sample = hit - direction * k
                if ink_at(sample[0], sample[1], radius=0):
                    evidence += 1
            if evidence == 0:
                # No ink reaches the box side at this ray: leave the endpoint free.
                continue
            confidence = 0.94 - 0.04 * max(0, evidence_span - evidence)
            if box_dist > max(2.0, 0.7 * lw):
                confidence -= 0.16
            if ambiguous_corner:
                confidence -= 0.12
                warnings.append(
                    f"Ambiguous contact near corner of {box['id']} ({side})."
                )
            elif near_corner:
                confidence -= 0.02
            if multiple_box_ambiguous:
                confidence -= 0.10
                warnings.append(
                    f"Ambiguous contact near multiple component boxes for {box['id']} ({side})."
                )
            confidence = float(np.clip(confidence, 0.05, 0.99))
            contact = {
                "id": box["id"],
                "point": [float(hit[0]), float(hit[1])],
                "side": side,
                "confidence": round(confidence, 3),
                "_evidence": {
                    "method": "skeleton_endpoint",
                    "box_distance_px": box_dist,
                    "ink_evidence_steps": evidence,
                    "ink_evidence_span": evidence_span,
                    "ink_evidence_ratio": evidence / max(1, evidence_span),
                    "near_corner": bool(near_corner),
                    "ambiguous_corner": bool(ambiguous_corner),
                    "multiple_boxes_ambiguous": bool(multiple_box_ambiguous),
                },
                "_box": box,
                "_node": node_id,
                "_edge": edge_id,
            }
            contacts.append(contact)
            contact_endpoints[node_id] = contact
            # Snap edge endpoint to the geometric contact point.
            graph.nodes[node_id]["point"] = np.asarray(hit, dtype=np.float64)
            edge = graph.edges[edge_id]
            if edge["a"] == node_id:
                edge["points"][0] = graph.nodes[node_id]["point"]
            else:
                edge["points"][-1] = graph.nodes[node_id]["point"]

    # Suppress contacts produced by lettering sitting next to a component box.
    # Compact glyph components that form text-like clusters are not pins; a
    # short compact wire connecting two boxes or a clearly straight single
    # lead is still accepted.
    comp_list = _graph_components(graph)
    edge_to_comp = {}
    comp_info = []
    for comp_index, (edge_ids, node_ids) in enumerate(comp_list):
        live_edges = [eid for eid in edge_ids if eid in graph.edges]
        if not live_edges:
            comp_info.append(None)
            continue
        pts_all = np.vstack([graph.edges[eid]["points"] for eid in live_edges])
        bx1 = float(pts_all[:, 0].min())
        by1 = float(pts_all[:, 1].min())
        bx2 = float(pts_all[:, 0].max())
        by2 = float(pts_all[:, 1].max())
        lengths = [graph.edge_length(eid) for eid in live_edges]
        total_len = float(sum(lengths))
        max_edge = float(max(lengths))
        longest_eid = live_edges[int(np.argmax(lengths))]
        lpts = graph.edges[longest_eid]["points"]
        chord = float(np.hypot(lpts[-1, 0] - lpts[0, 0], lpts[-1, 1] - lpts[0, 1]))
        comp_info.append(
            {
                "bbox": (bx1, by1, bx2, by2),
                "max_dim": max(bx2 - bx1, by2 - by1),
                "total_len": total_len,
                "max_edge": max_edge,
                "straightness": chord / max_edge if max_edge > 1e-9 else 0.0,
                "edge_count": len(live_edges),
                "edges": live_edges,
                "nodes": node_ids,
            }
        )
        for eid in live_edges:
            edge_to_comp[eid] = comp_index

    if boxes:
        box_short_now = _median_box_short(boxes)
        compact_limit = max(9.0 * lw, 0.90 * box_short_now)
    else:
        compact_limit = max(7.0 * lw, 0.025 * min(height, width))
    compact_indices = [
        ci
        for ci, info in enumerate(comp_info)
        if info is not None and info["max_dim"] <= compact_limit
    ]

    def _edge_is_straight(points):
        simp = _clean_polyline(points, lw)
        if len(simp) < 2:
            return False
        arc = _edge_length(simp)
        chord = float(np.hypot(simp[-1, 0] - simp[0, 0], simp[-1, 1] - simp[0, 1]))
        if arc <= 1e-9 or chord / arc < 0.97:
            return False
        max_turn = 0.0
        for idx in range(1, len(simp) - 1):
            v1 = simp[idx] - simp[idx - 1]
            v2 = simp[idx + 1] - simp[idx]
            n1 = float(np.hypot(v1[0], v1[1]))
            n2 = float(np.hypot(v2[0], v2[1]))
            if n1 <= 1e-9 or n2 <= 1e-9:
                continue
            dot = float(np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0))
            max_turn = max(max_turn, math.degrees(math.acos(dot)))
        return max_turn <= 12.0

    def _has_collinear_junction(info):
        nodes = info["nodes"]
        for nid in nodes:
            if nid not in graph.nodes:
                continue
            eids = sorted(graph.nodes[nid]["edges"])
            if len(eids) < 3:
                continue
            dirs = []
            for eid in eids:
                pts = graph.oriented_points(eid, nid)
                if len(pts) < 2:
                    continue
                probe, _ = _polyline_point_at(pts, max(2.0, 2.0 * lw))
                vec = probe - pts[0]
                norm = float(np.hypot(vec[0], vec[1]))
                if norm > 1e-9:
                    dirs.append(vec / norm)
            for i in range(len(dirs)):
                for j in range(i + 1, len(dirs)):
                    if float(np.dot(dirs[i], dirs[j])) <= -0.80:
                        return True
        return False

    def _component_has_terminal_ring(info, comp_contacts):
        if not holes or not comp_contacts:
            return False
        bx1, by1, bx2, by2 = info["bbox"]
        pts_all = np.vstack([graph.edges[eid]["points"] for eid in info["edges"]])
        for hole in holes:
            hx, hy = hole["center"]
            r_eq = hole["r_eq"]
            pad = r_eq + 1.2 * lw
            if not (bx1 - pad <= hx <= bx2 + pad and by1 - pad <= hy <= by2 + pad):
                continue
            # The surrounding stroke skeleton lies about one hole radius plus
            # half a stroke width away from the hole centre.
            dists = np.hypot(pts_all[:, 0] - hx, pts_all[:, 1] - hy)
            if float(dists.min()) > r_eq + 0.95 * lw:
                continue
            far_contact = any(
                math.hypot(c["point"][0] - hx, c["point"][1] - hy)
                >= 2.0 * (r_eq + 0.6 * lw)
                for c in comp_contacts
            )
            if far_contact:
                return True
        return False

    contacts_by_comp = defaultdict(list)
    for contact in contacts:
        ci = edge_to_comp.get(contact["_edge"])
        if ci is not None:
            contacts_by_comp[ci].append(contact)

    glyph_like = {}
    wire_network = {}
    terminal_ring = {}
    for ci in compact_indices:
        info = comp_info[ci]
        bx1, by1, bx2, by2 = info["bbox"]
        bw, bh = bx2 - bx1, by2 - by1
        min_dim = min(bw, bh)
        max_dim = max(bw, bh)
        all_straight = all(_edge_is_straight(graph.edges[eid]["points"]) for eid in info["edges"])
        has_collinear = _has_collinear_junction(info)
        network = all_straight and (info["edge_count"] >= 2 and has_collinear)
        aspect = max_dim / max(1.0, min_dim)
        # A real terminal ring sits at the end of a lead, so its component is
        # elongated; letter bowls with stems are more compact.
        ring = aspect >= 1.5 and _component_has_terminal_ring(
            info, contacts_by_comp.get(ci, [])
        )
        looks_like_glyph = (
            not network
            and not ring
            and min_dim >= max(2.0, 0.35 * lw)
            and aspect <= 8.5
        )
        wire_network[ci] = network
        terminal_ring[ci] = ring
        glyph_like[ci] = looks_like_glyph

    def _aligned_glyphs(a, b):
        ax1, ay1, ax2, ay2 = a
        bx1, by1, bx2, by2 = b
        aw, ah = ax2 - ax1, ay2 - ay1
        bw, bh = bx2 - bx1, by2 - by1
        hgap = max(bx1 - ax2, ax1 - bx2, 0.0)
        vgap = max(by1 - ay2, ay1 - by2, 0.0)
        v_overlap = max(0.0, min(ay2, by2) - max(ay1, by1))
        h_overlap = max(0.0, min(ax2, bx2) - max(ax1, bx1))
        height_similar = min(ah, bh) >= 0.32 * max(ah, bh, 1.0)
        width_similar = min(aw, bw) >= 0.32 * max(aw, bw, 1.0)
        horizontal = (
            height_similar
            and v_overlap >= 0.30 * max(1.0, min(ah, bh))
            and hgap <= 1.35 * max(ah, bh, 1.0)
        )
        vertical = (
            width_similar
            and h_overlap >= 0.30 * max(1.0, min(aw, bw))
            and vgap <= 1.20 * max(aw, bw, 1.0)
        )
        return horizontal or vertical

    glyph_indices = [ci for ci in compact_indices if glyph_like.get(ci)]
    text_comp_indices = set()
    for pos, ci in enumerate(glyph_indices):
        bbox_i = comp_info[ci]["bbox"]
        for cj in glyph_indices[pos + 1 :]:
            if _aligned_glyphs(bbox_i, comp_info[cj]["bbox"]):
                text_comp_indices.add(ci)
                text_comp_indices.add(cj)

    dropped_contact_nodes = set()
    for ci in compact_indices:
        info = comp_info[ci]
        comp_contacts = contacts_by_comp.get(ci, [])
        if not comp_contacts:
            continue
        distinct_boxes = len({c["_box"]["id"] for c in comp_contacts})
        if distinct_boxes >= 2:
            continue
        if wire_network.get(ci) or terminal_ring.get(ci):
            continue
        min_single_len = max(3.5 * lw, 8.0)
        if boxes:
            min_single_len = max(min_single_len, 0.35 * box_short_now)
        single_straight = (
            info["edge_count"] == 1
            and info["straightness"] >= 0.97
            and info["total_len"] >= min_single_len
            and _edge_is_straight(graph.edges[info["edges"][0]]["points"])
        )
        is_text = ci in text_comp_indices or not (len(comp_contacts) == 1 and single_straight)
        if is_text:
            for contact in comp_contacts:
                dropped_contact_nodes.add(contact["_node"])
                if contact_endpoints.get(contact["_node"]) is contact:
                    contact_endpoints.pop(contact["_node"], None)
    if dropped_contact_nodes:
        contacts = [c for c in contacts if c["_node"] not in dropped_contact_nodes]

    # --- Boundary-based fallback contacts ------------------------------------
    # Filled arrowheads, very short visible leads and leads squeezed between
    # nearly touching boxes can be eroded away by thinning.  Scan the ink
    # touching each box side directly; only keep runs whose ink component is
    # wire-like (connects boxes or is part of a larger stroke network).
    band_depth = max(1, min(2, int(round(0.5 * lw))))
    raw_side_runs = []
    label_boxes = defaultdict(set)
    for box in boxes:
        x1, y1, x2, y2 = box["px"]
        ix1 = max(0, int(math.floor(x1)))
        iy1 = max(0, int(math.floor(y1)))
        ix2 = min(width, int(math.ceil(x2)) + 1)
        iy2 = min(height, int(math.ceil(y2)) + 1)
        side_specs = []
        if ix1 - 1 >= 0:
            lo, hi = ix1 - band_depth, ix1 - 1
            side_specs.append(
                ("left", x1, range(iy1, min(iy2, height)), lo, hi, False)
            )
        if ix2 < width:
            lo, hi = ix2, min(width - 1, ix2 + band_depth - 1)
            side_specs.append(
                ("right", x2, range(iy1, min(iy2, height)), lo, hi, False)
            )
        if iy1 - 1 >= 0:
            lo, hi = iy1 - band_depth, iy1 - 1
            side_specs.append(
                ("top", y1, range(ix1, min(ix2, width)), lo, hi, True)
            )
        if iy2 < height:
            lo, hi = iy2, min(height - 1, iy2 + band_depth - 1)
            side_specs.append(
                ("bottom", y2, range(ix1, min(ix2, width)), lo, hi, True)
            )
        for side, boundary, along_range, b0, b1, horizontal in side_specs:
            labels_along = []
            for t in along_range:
                if horizontal:
                    strip = ink_cc_labels[b0 : b1 + 1, t]
                else:
                    strip = ink_cc_labels[t, b0 : b1 + 1]
                nz = strip[strip > 0]
                labels_along.append(int(nz[0]) if nz.size else 0)
            # Contiguous runs of the same ink component along the side.
            idx = 0
            while idx < len(labels_along):
                lab = labels_along[idx]
                if lab == 0:
                    idx += 1
                    continue
                end = idx
                while end + 1 < len(labels_along) and labels_along[end + 1] == lab:
                    end += 1
                t0 = along_range.start + idx
                t1 = along_range.start + end
                raw_side_runs.append(
                    {
                        "box": box,
                        "side": side,
                        "boundary": float(boundary),
                        "t0": t0,
                        "t1": t1,
                        "width": t1 - t0 + 1,
                        "mid": (t0 + t1) / 2.0,
                        "label": lab,
                    }
                )
                label_boxes[lab].add(box["id"])
                idx = end + 1

    existing_keys = defaultdict(list)
    for contact in contacts:
        box = next(b for b in boxes if b["id"] == contact["id"])
        along = contact["point"][1] if contact["side"] in ("left", "right") else contact["point"][0]
        existing_keys[(contact["id"], contact["side"])].append(along)
    merge_tol = max(3.0, 1.5 * lw)
    fallback_candidates = []
    corner_dedupe_radius = max(1.6 * lw, 6.0)
    for run in raw_side_runs:
        box = run["box"]
        side = run["side"]
        if any(abs(run["mid"] - a) <= merge_tol for a in existing_keys.get((box["id"], side), [])):
            continue
        max_run_width = max(4.0 * lw, 10.0)
        if run["width"] > max_run_width:
            continue
        # Reject compact glyph components that only touch one box.
        lab = run["label"]
        lx, ly, lw_box, lh_box, larea = ink_cc_stats[lab]
        max_dim_comp = max(float(lw_box), float(lh_box))
        if len(label_boxes[lab]) < 2 and max_dim_comp <= compact_limit * 1.10:
            cut_related = False
            comp_cx = float(lx) + 0.5 * float(lw_box)
            comp_cy = float(ly) + 0.5 * float(lh_box)
            for cut_cx, cut_cy, cut_r, cut_band in circle_cuts:
                if (
                    abs(
                        math.hypot(comp_cx - cut_cx, comp_cy - cut_cy) - cut_r
                    )
                    <= cut_band + max(lw, max_dim_comp)
                ):
                    cut_related = True
                    break
            if not cut_related:
                continue
        x1, y1, x2, y2 = box["px"]
        if side == "left":
            cp = np.array([x1, min(max(run["mid"], y1), y2)])
            normal = np.array([-1.0, 0.0])
            side_len = y2 - y1
        elif side == "right":
            cp = np.array([x2, min(max(run["mid"], y1), y2)])
            normal = np.array([1.0, 0.0])
            side_len = y2 - y1
        elif side == "top":
            cp = np.array([min(max(run["mid"], x1), x2), y1])
            normal = np.array([0.0, -1.0])
            side_len = x2 - x1
        else:
            cp = np.array([min(max(run["mid"], x1), x2), y2])
            normal = np.array([0.0, 1.0])
            side_len = x2 - x1
        if run["width"] > max(max_run_width, 0.55 * side_len):
            continue
        # Do not duplicate a skeleton contact when both land in the same box
        # corner zone (one physical lead touching two sides of the corner).
        bx1, by1, bx2, by2 = box["px"]

        def _corner_distance(point):
            return min(
                math.hypot(point[0] - cx, point[1] - cy)
                for cx, cy in ((bx1, by1), (bx2, by1), (bx2, by2), (bx1, by2))
            )

        duplicate_corner = False
        for contact in contacts:
            if contact["id"] != box["id"]:
                continue
            if math.hypot(cp[0] - contact["point"][0], cp[1] - contact["point"][1]) > max(
                2.2 * lw, 7.0
            ):
                continue
            if (
                _corner_distance((float(cp[0]), float(cp[1]))) <= corner_dedupe_radius
                and _corner_distance(contact["point"]) <= corner_dedupe_radius
            ):
                duplicate_corner = True
                break
        if duplicate_corner:
            continue
        # Verify ink actually leaves the box outward from this point.
        outward_ok = False
        probe = max(1.2, 0.75 * lw)
        lateral = max(1.5, 0.7 * lw)
        tangent = np.array([-normal[1], normal[0]])
        for d in (probe, probe + 0.7):
            for off in (0.0, -0.5 * lateral, 0.5 * lateral):
                sample = cp + normal * d + tangent * off
                sx, sy = int(round(sample[0])), int(round(sample[1]))
                if 0 <= sx < width and 0 <= sy < height and masked[sy, sx]:
                    outward_ok = True
                    break
            if outward_ok:
                break
        if not outward_ok and len(label_boxes[lab]) < 2:
            continue
        confidence = 0.88
        if run["width"] > 2.5 * lw:
            confidence -= 0.12
        if not outward_ok:
            confidence -= 0.12
        fallback_candidates.append(
            {
                "id": box["id"],
                "box": box,
                "side": side,
                "point": [float(cp[0]), float(cp[1])],
                "confidence": float(np.clip(confidence, 0.05, 0.95)),
                "label": lab,
                "normal": normal,
                "run_width": run["width"],
                "outward_ink": bool(outward_ok),
                "label_touches_boxes": len(label_boxes[lab]),
            }
        )

    # Merge fallback candidates that are duplicates on the same side/label.
    fallback_candidates.sort(key=lambda c: (c["id"], c["side"], c["point"][0], c["point"][1]))
    deduped_candidates = []
    for cand in fallback_candidates:
        if any(
            other["id"] == cand["id"]
            and other["side"] == cand["side"]
            and abs(
                (other["point"][1] if cand["side"] in ("left", "right") else other["point"][0])
                - (cand["point"][1] if cand["side"] in ("left", "right") else cand["point"][0])
            )
            <= merge_tol
            for other in deduped_candidates
        ):
            continue
        deduped_candidates.append(cand)
    fallback_candidates = deduped_candidates
    fallback_points = [np.asarray(c["point"], dtype=np.float64) for c in fallback_candidates]

    if fallback_candidates:
        # Cache a representative ink label for every graph edge.
        edge_label_cache = {}

        def edge_ink_label(eid):
            if eid in edge_label_cache:
                return edge_label_cache[eid]
            pts = graph.edges[eid]["points"]
            counts = defaultdict(int)
            samples = pts if len(pts) <= 12 else pts[:: max(1, len(pts) // 12)]
            for pt in samples:
                px, py = int(round(pt[0])), int(round(pt[1]))
                if 0 <= px < width and 0 <= py < height:
                    lab = int(ink_cc_labels[py, px])
                    if lab > 0:
                        counts[lab] += 1
            result = max(counts, key=counts.get) if counts else 0
            edge_label_cache[eid] = result
            return result

        def nearest_on_edge(point, eid):
            pts = graph.edges[eid]["points"]
            best = None
            for i in range(len(pts) - 1):
                a, b = pts[i], pts[i + 1]
                ab = b - a
                denom = float(ab[0] * ab[0] + ab[1] * ab[1])
                if denom <= 1e-12:
                    proj = a
                    t = 0.0
                else:
                    t = float(np.clip(np.dot(point - a, ab) / denom, 0.0, 1.0))
                    proj = a + t * ab
                dist = float(np.hypot(point[0] - proj[0], point[1] - proj[1]))
                if best is None or dist < best[0]:
                    best = (dist, i, t, proj)
            return best

        def split_edge_at_projection(eid, seg_index, proj):
            edge = graph.edges[eid]
            pts = edge["points"]
            if float(np.hypot(proj[0] - pts[0][0], proj[1] - pts[0][1])) <= 0.75:
                return edge["a"]
            if float(np.hypot(proj[0] - pts[-1][0], proj[1] - pts[-1][1])) <= 0.75:
                return edge["b"]
            mid_node = graph.add_node(proj)
            prefix = np.vstack((pts[: seg_index + 1], proj[None, :]))
            suffix = np.vstack((proj[None, :], pts[seg_index + 1 :]))
            a, b = edge["a"], edge["b"]
            graph.remove_edge(eid)
            if a is not None:
                graph.add_edge(a, mid_node, prefix)
            if b is not None:
                graph.add_edge(mid_node, b, suffix)
            return mid_node

        # Small ink components touching two boxes are short visible leads
        # squeezed between nearby boxes; connect them directly.
        by_label = defaultdict(list)
        for cand in fallback_candidates:
            by_label[cand["label"]].append(cand)
        attached_nodes = {}
        for lab, group in by_label.items():
            box_ids = {c["id"] for c in group}
            lx, ly, lw_box, lh_box, _ = ink_cc_stats[lab]
            compact_comp = max(float(lw_box), float(lh_box)) <= compact_limit
            if len(group) >= 2 and len(box_ids) >= 2 and compact_comp:
                to_remove = [
                    eid for eid in list(graph.edges) if edge_ink_label(eid) == lab
                ]
                for eid in to_remove:
                    graph.remove_edge(eid)
                ordered = sorted(group, key=lambda c: (c["point"][0], c["point"][1]))
                prev_node = None
                for cand in ordered:
                    node = graph.add_node(np.asarray(cand["point"], dtype=np.float64))
                    attached_nodes[id(cand)] = node
                    contact = {
                        "id": cand["id"],
                        "point": list(cand["point"]),
                        "side": cand["side"],
                        "confidence": round(cand["confidence"], 3),
                        "_evidence": {
                            "method": "boundary_ink_run",
                            "run_width_px": cand.get("run_width", 0.0),
                            "outward_ink": bool(cand.get("outward_ink", False)),
                            "label_touches_boxes": int(
                                cand.get("label_touches_boxes", 1)
                            ),
                            "attached_to_network": True,
                        },
                        "_box": cand["box"],
                        "_node": node,
                        "_edge": None,
                    }
                    contacts.append(contact)
                    contact_endpoints[node] = contact
                    if prev_node is not None:
                        graph.add_edge(
                            prev_node,
                            node,
                            np.array(
                                [graph.nodes[prev_node]["point"], cand["point"]],
                                dtype=np.float64,
                            ),
                        )
                    prev_node = node
                continue
            for cand in group:
                if id(cand) in attached_nodes:
                    continue
                cp = np.asarray(cand["point"], dtype=np.float64)
                lab_c = cand["label"]
                matching_edges = [
                    eid
                    for eid in graph.edges
                    if graph.edges[eid]["a"] is not None
                    and graph.edges[eid]["b"] is not None
                    and edge_ink_label(eid) == lab_c
                ]
                best = None
                for eid in matching_edges:
                    res = nearest_on_edge(cp, eid)
                    if res is not None and (best is None or res[0] < best[0]):
                        best = (res[0], eid, res[1], res[2], res[3])
                attach_search = max(4.0 * lw, 9.0)
                new_node = None
                network_attached = False
                if best is not None and best[0] <= attach_search:
                    network_attached = True
                    _, eid, seg_index, _t, proj = best
                    attach_node = split_edge_at_projection(eid, seg_index, proj)
                    if attach_node is None:
                        attach_node = graph.add_node(proj)
                    if float(np.hypot(cp[0] - graph.nodes[attach_node]["point"][0], cp[1] - graph.nodes[attach_node]["point"][1])) > 0.6:
                        new_node = graph.add_node(cp)
                        graph.add_edge(
                            new_node,
                            attach_node,
                            np.array([cp, graph.nodes[attach_node]["point"]], dtype=np.float64),
                        )
                    else:
                        new_node = attach_node
                        graph.nodes[new_node]["point"] = cp
                else:
                    # Isolated contact lead: emit a short stub through the ink
                    # along the outward normal instead of inventing a net.
                    new_node = graph.add_node(cp)
                    normal = cand["normal"]
                    tip = cp.copy()
                    for step in range(1, max(3, int(round(3.0 * lw))) + 1):
                        probe = cp + normal * step
                        sx, sy = int(round(probe[0])), int(round(probe[1]))
                        if 0 <= sx < width and 0 <= sy < height and masked[sy, sx]:
                            tip = probe
                        elif step > 1:
                            break
                    if float(np.hypot(tip[0] - cp[0], tip[1] - cp[1])) > 0.6:
                        tip_node = graph.add_node(tip)
                        graph.add_edge(
                            new_node,
                            tip_node,
                            np.array([cp, tip], dtype=np.float64),
                        )
                attached_nodes[id(cand)] = new_node
                contact = {
                    "id": cand["id"],
                    "point": list(cand["point"]),
                    "side": cand["side"],
                    "confidence": round(cand["confidence"], 3),
                    "_evidence": {
                        "method": "boundary_ink_run",
                        "run_width_px": cand.get("run_width", 0.0),
                        "outward_ink": bool(cand.get("outward_ink", False)),
                        "label_touches_boxes": int(
                            cand.get("label_touches_boxes", 1)
                        ),
                        "attached_to_network": bool(network_attached),
                    },
                    "_box": cand["box"],
                    "_node": new_node,
                    "_edge": None,
                }
                contacts.append(contact)
                contact_endpoints[new_node] = contact

    if circle_cuts and contacts:
        _bridge_leaf_gaps(
            graph, boxes, lw, circle_cuts, gap_tolerance, max_rounds=16
        )

    # --- Deduplicate contacts produced by a forked skeleton / corner fringe --
    # Thick or antialiased leads can split just outside a box side and yield
    # two contacts for one physical pin; a lead touching a box corner may also
    # touch both adjacent sides.  Merge only contacts that are locally joined
    # through the skeleton graph or lie in the same corner zone, so genuinely
    # distinct close pins on a long side are preserved.
    def _local_graph_distance(start_node, goal_node, max_length):
        if start_node is None or goal_node is None:
            return None
        if start_node not in graph.nodes or goal_node not in graph.nodes:
            return None
        if start_node == goal_node:
            return 0.0
        best = {start_node: 0.0}
        heap = [(0.0, start_node)]
        while heap:
            dist, node_id = heapq.heappop(heap)
            if dist > best.get(node_id, float("inf")) or dist > max_length:
                continue
            if node_id == goal_node:
                return dist
            for eid in graph.nodes[node_id]["edges"]:
                if eid not in graph.edges:
                    continue
                other = graph.other(eid, node_id)
                if other is None or other not in graph.nodes:
                    continue
                step = float(graph.edge_length(eid))
                nd = dist + step
                if nd <= max_length and nd < best.get(other, float("inf")):
                    best[other] = nd
                    heapq.heappush(heap, (nd, other))
        return None

    side_outward_normals = {
        "left": np.array([-1.0, 0.0]),
        "right": np.array([1.0, 0.0]),
        "top": np.array([0.0, -1.0]),
        "bottom": np.array([0.0, 1.0]),
    }

    def _contact_side_score(contact):
        normal = side_outward_normals.get(contact.get("side"), None)
        if normal is None:
            return 0.0
        node_id = contact.get("_node")
        score = 0.0
        if node_id in graph.nodes:
            edge_ids = list(graph.nodes[node_id]["edges"])
            if edge_ids:
                pts = graph.oriented_points(edge_ids[0], node_id)
                if len(pts) >= 2:
                    probe, _ = _polyline_point_at(pts, min(_edge_length(pts), max(2.0 * lw, 4.0)))
                    vec = probe - np.asarray(contact["point"], dtype=np.float64)
                    norm = float(np.hypot(vec[0], vec[1]))
                    if norm > 1e-9:
                        score = float(np.dot(vec / norm, normal))
        # Prefer vertical side labels on exact corner ties (matches box-exit
        # ray conventions where left/right sides are checked first).
        if contact.get("side") in ("left", "right"):
            score += 0.02
        return score

    def _merge_contact_cluster(cluster):
        sides = {c["side"] for c in cluster}
        if len(sides) == 1:
            score = max(
                cluster,
                key=lambda c: (
                    float(c.get("confidence", 0.0)),
                    len(c.get("_evidence", {})),
                ),
            )
            if len(cluster) > 1:
                mean_x = float(np.mean([c["point"][0] for c in cluster]))
                mean_y = float(np.mean([c["point"][1] for c in cluster]))
                score = {**score, "point": [mean_x, mean_y]}
            return score
        return max(
            cluster,
            key=lambda c: (
                _contact_side_score(c),
                float(c.get("confidence", 0.0)),
            ),
        )

    if contacts:
        by_id = defaultdict(list)
        for contact in contacts:
            by_id[contact["id"]].append(contact)
        kept_contacts = []
        dropped_nodes = set()
        for det_id, items in by_id.items():
            count = len(items)
            parent = list(range(count))

            def find(a):
                while parent[a] != a:
                    parent[a] = parent[parent[a]]
                    a = parent[a]
                return a

            def union(a, b):
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[rb] = ra

            local_limit = max(3.0 * lw, 10.0)
            wide_same_limit = max(4.0 * lw, 20.0)
            same_side_radius = max(1.75 * lw, 5.5)
            corner_merge_radius = max(1.8 * lw, 6.0)
            for i in range(count):
                ci = items[i]
                p_i = np.asarray(ci["point"], dtype=np.float64)
                for j in range(i + 1, count):
                    cj = items[j]
                    p_j = np.asarray(cj["point"], dtype=np.float64)
                    dist = float(np.hypot(p_i[0] - p_j[0], p_i[1] - p_j[1]))
                    if dist > max(corner_merge_radius + 1.0, wide_same_limit):
                        continue
                    same_side = ci["side"] == cj["side"]
                    if same_side:
                        if dist <= same_side_radius:
                            local_dist = _local_graph_distance(
                                ci.get("_node"), cj.get("_node"), local_limit
                            )
                            if local_dist is not None or dist <= max(1.05 * lw, 3.0):
                                union(i, j)
                            continue
                        if dist <= wide_same_limit and (
                            ci.get("_evidence", {}).get("method") == "boundary_ink_run"
                            or cj.get("_evidence", {}).get("method") == "boundary_ink_run"
                        ):
                            local_dist = _local_graph_distance(
                                ci.get("_node"), cj.get("_node"), max(4.0 * lw, 22.0)
                            )
                            if local_dist is not None:
                                union(i, j)
                        continue
                    if dist > corner_merge_radius:
                        continue
                    bx1, by1, bx2, by2 = ci["_box"]["px"]
                    cm = max(1.8 * lw, 6.0)
                    near_corner = all(
                        min(
                            abs(p[0] - bx1),
                            abs(p[0] - bx2),
                            abs(p[1] - by1),
                            abs(p[1] - by2),
                        )
                        <= cm
                        for p in (p_i, p_j)
                    )
                    if not near_corner:
                        continue
                    local_dist = _local_graph_distance(
                        ci.get("_node"), cj.get("_node"), local_limit
                    )
                    if local_dist is not None or dist <= corner_merge_radius:
                        union(i, j)
            clusters = defaultdict(list)
            for index, contact in enumerate(items):
                clusters[find(index)].append(contact)
            for cluster in clusters.values():
                chosen = _merge_contact_cluster(cluster)
                kept_contacts.append(chosen)
                for other in cluster:
                    if other is chosen:
                        continue
                    node_id = other.get("_node")
                    if contact_endpoints.get(node_id) is other:
                        contact_endpoints.pop(node_id, None)
                    if node_id is not None:
                        dropped_nodes.add(node_id)
        contacts = kept_contacts
        if dropped_nodes:
            protected_now = set(contact_endpoints.keys())
            _prune_spurs(
                graph,
                max(1.5 * lw, 4.0),
                protected_now,
                prune_loops=False,
            )

    for contact in contacts:
        if float(contact.get("confidence", 1.0)) < 0.62:
            warnings.append(
                f"Low-confidence contact on {contact['id']} ({contact['side']})."
            )

    # Detect close but distinct contacts on the same side and warn instead of
    # silently merging them.
    grouped = defaultdict(list)
    for contact in contacts:
        box = contact["_box"]
        grouped[(box["id"], contact["side"])].append(contact)
    for (det_id, side), items in grouped.items():
        items.sort(key=lambda c: (c["point"][0], c["point"][1]))
        for first, second in zip(items, items[1:], strict=False):
            if math.hypot(
                first["point"][0] - second["point"][0],
                first["point"][1] - second["point"][1],
            ) < max(2.0, 1.2 * lw):
                message = (
                    f"Close contacts on {det_id} {side} side may belong to distinct pins."
                )
                if message not in warnings:
                    warnings.append(message)

    # --- Simplify and analyse junctions --------------------------------------
    # Straighten free-ended wires onto their best-fit centreline while raw
    # skeleton points are still available; contacts and junctions stay pinned.
    def _is_free_tip(nid):
        return (
            nid is not None
            and nid in graph.nodes
            and graph.degree(nid) == 1
            and nid not in contact_endpoints
        )

    for edge_id in list(graph.edges):
        edge = graph.edges.get(edge_id)
        if edge is None:
            continue
        pts = edge["points"]
        if len(pts) < 4:
            continue
        free_a = _is_free_tip(edge["a"])
        free_b = _is_free_tip(edge["b"])
        if not (free_a or free_b):
            continue
        arr = np.asarray(pts, dtype=np.float64)
        mean = arr.mean(axis=0)
        centered = arr - mean
        cov = centered.T @ centered
        try:
            evals, evecs = np.linalg.eigh(cov)
            direction = evecs[:, int(np.argmax(evals))]
        except np.linalg.LinAlgError:
            continue
        normal = np.array([-direction[1], direction[0]])
        deviation = np.abs(centered @ normal)
        if float(deviation.max()) > max(1.8 * lw, 3.0):
            continue
        if free_a and edge["a"] in graph.nodes:
            proj = mean + direction * float(np.dot(arr[0] - mean, direction))
            edge["points"][0] = proj
            graph.nodes[edge["a"]]["point"] = proj
        if free_b and edge["b"] in graph.nodes:
            proj = mean + direction * float(np.dot(arr[-1] - mean, direction))
            edge["points"][-1] = proj
            graph.nodes[edge["b"]]["point"] = proj

    # First simplify every edge polyline so that direction estimates are stable.
    for edge_id in list(graph.edges):
        if edge_id not in graph.edges:
            continue
        edge = graph.edges[edge_id]
        edge["points"] = _clean_polyline(edge["points"], lw)

    # Connected-component filtering for lettering/decoration.  Wires that
    # touch a component box are always kept.  Free components are kept only
    # when they contain a genuinely long straight run; compact glyphs, curved
    # characters, punctuation and small arrow/leader marks are removed.
    comp_edges = _graph_components(graph)
    if boxes:
        box_short = _median_box_short(boxes)
        text_limit = max(12.0 * lw, 1.15 * box_short)
        free_wire_min = max(15.0 * lw, 2.3 * box_short)
    else:
        text_limit = max(7.0 * lw, 0.025 * min(height, width))
        free_wire_min = max(9.0 * lw, 0.035 * min(height, width))
    drop_edges = set()
    for edge_ids, node_ids in comp_edges:
        live_edges = [eid for eid in edge_ids if eid in graph.edges]
        if not live_edges:
            continue
        has_contact = any(nid in contact_endpoints for nid in node_ids) or any(
            graph.edges[eid]["a"] in contact_endpoints
            or graph.edges[eid]["b"] in contact_endpoints
            for eid in live_edges
        )
        if has_contact:
            continue
        all_loops = all(
            graph.edges[eid]["a"] is None and graph.edges[eid]["b"] is None
            for eid in live_edges
        )
        if all_loops:
            pts_all = np.vstack([graph.edges[eid]["points"] for eid in live_edges])
            span = float(
                np.hypot(
                    pts_all[:, 0].max() - pts_all[:, 0].min(),
                    pts_all[:, 1].max() - pts_all[:, 1].min(),
                )
            )
            if boxes or span < 0.25 * min(height, width):
                drop_edges.update(live_edges)
            continue
        pts_all = np.vstack([graph.edges[eid]["points"] for eid in live_edges])
        box_w = float(pts_all[:, 0].max() - pts_all[:, 0].min())
        box_h = float(pts_all[:, 1].max() - pts_all[:, 1].min())
        max_dim = max(box_w, box_h)
        max_edge = max(graph.edge_length(eid) for eid in live_edges)
        total_len = sum(graph.edge_length(eid) for eid in live_edges)
        is_compact_text = max_dim <= text_limit and not (
            len(live_edges) == 1 and total_len >= 1.8 * free_wire_min
        )
        is_short_stroke = max_edge < free_wire_min
        is_curved_squiggle = max_edge < 0.55 * total_len and max_edge < 1.3 * free_wire_min
        if is_compact_text or is_short_stroke or is_curved_squiggle:
            drop_edges.update(live_edges)
    for eid in drop_edges:
        if eid in graph.edges:
            graph.remove_edge(eid)
    for nid in list(graph.nodes):
        if not graph.nodes[nid]["edges"]:
            graph.nodes.pop(nid, None)

    # Remove decorative arrowheads / label fragments that touch a wire: a
    # terminal V-shape has two or more short free leaf arms while only one arm
    # continues into the wire network.
    def _is_free_leaf(node_id):
        return (
            node_id in graph.nodes
            and graph.degree(node_id) == 1
            and node_id not in contact_endpoints
        )

    if boxes:
        decor_branch_limit = max(5.5 * lw, 0.60 * _median_box_short(boxes))
        decor_protected = set(contact_endpoints.keys())
        for node_id, node in graph.nodes.items():
            if node_id in decor_protected:
                continue
            if graph.degree(node_id) == 1 and _near_any_box(
                node["point"], boxes, contact_search
            ):
                decor_protected.add(node_id)
        # Keep free arms that are collinear continuations of a straight trunk
        # (for example supply-bar T rails), while still allowing short text /
        # arrow branches to be pruned.
        for node_id in list(graph.nodes):
            if node_id in decor_protected or graph.degree(node_id) != 1:
                continue
            eid = next(iter(graph.nodes[node_id]["edges"]))
            other = graph.other(eid, node_id)
            if other is None or other == node_id or other not in graph.nodes:
                continue
            if graph.degree(other) < 2:
                # An isolated lead with a verified contact is an open terminal,
                # not a spur. Keep both ends so the contact stays on a wire.
                if other in contact_endpoints:
                    decor_protected.add(node_id)
                continue
            own_pts = graph.oriented_points(eid, other)
            probe_own, _ = _polyline_point_at(
                own_pts, min(_edge_length(own_pts) * 0.9, max(2.5, 2.5 * lw))
            )
            vec_own = probe_own - graph.nodes[other]["point"]
            n_own = float(np.hypot(vec_own[0], vec_own[1]))
            if n_own <= 1e-9:
                continue
            vec_own = vec_own / n_own
            for other_eid in graph.nodes[other]["edges"]:
                if other_eid == eid:
                    continue
                pts = graph.oriented_points(other_eid, other)
                probe, _ = _polyline_point_at(
                    pts, min(_edge_length(pts) * 0.9, max(2.5, 2.5 * lw))
                )
                vec = probe - graph.nodes[other]["point"]
                n_vec = float(np.hypot(vec[0], vec[1]))
                if n_vec <= 1e-9:
                    continue
                if float(np.dot(vec_own, vec / n_vec)) <= -0.94:
                    decor_protected.add(node_id)
                    break
        _prune_spurs(
            graph, decor_branch_limit, decor_protected, prune_loops=False
        )

    decor_changed = True
    decor_guard = 0
    while decor_changed and decor_guard < 32:
        decor_guard += 1
        decor_changed = False
        for node_id in list(graph.nodes):
            if node_id not in graph.nodes:
                continue
            degree = graph.degree(node_id)
            if degree < 3:
                continue
            edge_ids = sorted(graph.nodes[node_id]["edges"])
            leaf_edges = []
            for eid in edge_ids:
                other = graph.other(eid, node_id)
                if other is not None and other != node_id and _is_free_leaf(other):
                    leaf_edges.append((eid, other))
            if len(leaf_edges) >= 2 and len(leaf_edges) == degree - 1:
                # Only prune a V/arrowhead whose free arms point the same way,
                # opposite the continuing wire (a collinear T trunk is kept).
                leaf_dirs = []
                for eid, other in leaf_edges:
                    pts = graph.oriented_points(eid, node_id)
                    probe, _ = _polyline_point_at(pts, min(_edge_length(pts) * 0.9, max(2.5, 2.5 * lw)))
                    vec = probe - graph.nodes[node_id]["point"]
                    norm = float(np.hypot(vec[0], vec[1]))
                    if norm > 1e-9:
                        leaf_dirs.append(vec / norm)
                if len(leaf_dirs) < 2:
                    continue
                max_pair_angle = 0.0
                for i in range(len(leaf_dirs)):
                    for j in range(i + 1, len(leaf_dirs)):
                        max_pair_angle = max(
                            max_pair_angle,
                            math.degrees(
                                math.acos(
                                    float(np.clip(np.dot(leaf_dirs[i], leaf_dirs[j]), -1.0, 1.0))
                                )
                            ),
                        )
                continuing_id = next(
                    e for e in edge_ids if e not in {le for le, _ in leaf_edges}
                )
                pts_c = graph.oriented_points(continuing_id, node_id)
                probe_c, _ = _polyline_point_at(pts_c, min(_edge_length(pts_c) * 0.9, max(2.5, 2.5 * lw)))
                vec_c = probe_c - graph.nodes[node_id]["point"]
                norm_c = float(np.hypot(vec_c[0], vec_c[1]))
                mean_leaf = np.sum(leaf_dirs, axis=0)
                norm_m = float(np.hypot(mean_leaf[0], mean_leaf[1]))
                opposite_continue = False
                if norm_c > 1e-9 and norm_m > 1e-9:
                    opposite_continue = (
                        float(np.dot(mean_leaf / norm_m, vec_c / norm_c)) < -0.15
                    )
                longest_leaf = max(
                    graph.edge_length(e) for e, _ in leaf_edges
                )
                continuing_len = graph.edge_length(continuing_id)
                leaf_shorter_than_trunk = longest_leaf <= 3.0 * max(continuing_len, lw)
                if max_pair_angle <= 125.0 and opposite_continue and leaf_shorter_than_trunk:
                    for eid, other in leaf_edges:
                        graph.remove_edge(eid)
                        if other in graph.nodes and not graph.nodes[other]["edges"]:
                            graph.nodes.pop(other, None)
                    decor_changed = True
                    break

    # Distance transform on a stricter dark-core mask for junction verification.
    # The binary ink mask includes an antialiasing/JPEG halo that inflates thin
    # strokes; a real junction dot still stands out as a compact dark disk while
    # a tee elbow or shallow stroke crossing nearly vanishes in the core mask.
    if masked.any():
        foreground_level = float(np.percentile(flat_gray[masked], 20))
        core_threshold = foreground_level + 0.55 * max(
            0.0, float(ink_threshold) - foreground_level
        )
        core_masked = masked & (flat_gray < core_threshold)
        if int(core_masked.sum()) < max(8, int(0.02 * int(masked.sum()))):
            core_masked = masked
    else:
        core_masked = masked
    ink_dist = cv2.distanceTransform(core_masked.astype(np.uint8), cv2.DIST_L2, 3)

    def _local_dt_max(point):
        px, py = int(round(point[0])), int(round(point[1]))
        x0, x1 = max(0, px - 1), min(width, px + 2)
        y0, y1 = max(0, py - 1), min(height, py + 2)
        if x1 <= x0 or y1 <= y0:
            return 0.0
        return float(ink_dist[y0:y1, x0:x1].max())

    def measure_arm_radius(edge_ids, node_id):
        values = []
        for eid in edge_ids:
            pts = graph.oriented_points(eid, node_id)
            total = _edge_length(pts)
            if total <= 1e-6:
                continue
            distances = sorted(
                {
                    min(total * 0.85, max(2.5, 3.0 * lw)),
                    min(total * 0.85, max(4.0, 4.5 * lw)),
                    min(total * 0.85, max(5.5, 6.0 * lw)),
                }
            )
            for d in distances:
                if d <= 0.5:
                    continue
                probe, _ = _polyline_point_at(pts, d)
                value = _local_dt_max(probe)
                if value > 0:
                    values.append(value)
        radius = float(np.percentile(values, 90)) if values else max(0.35 * lw, lw / 2.0)
        return max(radius, 0.35 * lw)

    def local_ink_radius(point):
        px, py = int(round(point[0])), int(round(point[1]))
        r = max(2, int(math.ceil(2.4 * lw)))
        x0, x1 = max(0, px - r), min(width, px + r + 1)
        y0, y1 = max(0, py - r), min(height, py + r + 1)
        if x1 <= x0 or y1 <= y0:
            return 0.0
        return float(ink_dist[y0:y1, x0:x1].max())

    def arm_direction(edge_id, node_id, ref_dist):
        pts = graph.oriented_points(edge_id, node_id)  # node -> other
        if len(pts) < 2:
            return np.array([0.0, 0.0])
        target, _ = _polyline_point_at(pts, ref_dist)
        vec = target - pts[0]
        norm = float(np.hypot(vec[0], vec[1]))
        if norm <= 1e-9:
            vec = pts[-1] - pts[0]
            norm = float(np.hypot(vec[0], vec[1]))
        return vec / norm if norm > 1e-9 else np.zeros(2)

    def angle_between(u, v):
        dot = float(np.clip(np.dot(u, v), -1.0, 1.0))
        return math.degrees(math.acos(dot))

    junctions = []
    preclassified_junctions = set()
    node_roles = {}
    crossing_pairs = {}

    def _fit_arm_line(eid, nid, bridge_len):
        pts = graph.oriented_points(eid, nid)
        total = _edge_length(pts)
        if total <= 1e-6:
            return None
        start = max(1.5 * lw, 1.5)
        end = min(total, start + max(4.0 * lw, 0.8 * bridge_len))
        if end <= start + 1e-6:
            end = total
            start = 0.0
        samples = []
        for k in range(12):
            d = start + (end - start) * k / 11.0
            p, _ = _polyline_point_at(pts, d)
            samples.append(p)
        arr = np.asarray(samples, dtype=np.float64)
        mean = arr.mean(axis=0)
        centered = arr - mean
        cov = centered.T @ centered
        try:
            evals, evecs = np.linalg.eigh(cov)
            vec = evecs[:, int(np.argmax(evals))]
        except np.linalg.LinAlgError:
            vec = arr[-1] - arr[0]
        far, _ = _polyline_point_at(pts, min(total, max(3.0 * lw, 0.5 * bridge_len)))
        if float(np.dot(vec, far - pts[0])) < 0:
            vec = -vec
        norm = float(np.hypot(vec[0], vec[1]))
        if norm <= 1e-9:
            return None
        return mean, vec / norm

    def _arm_alignment(arm_a, arm_b):
        mean_a, dir_a = arm_a
        mean_b, dir_b = arm_b
        dot = float(np.clip(np.dot(dir_a, -dir_b), -1.0, 1.0))
        angle = math.degrees(math.acos(dot))
        lateral = abs(float((mean_b[0] - mean_a[0]) * dir_a[1] - (mean_b[1] - mean_a[1]) * dir_a[0]))
        return angle, lateral

    def _cluster_dot_metrics(point_a, point_b, bridge_len, outer_edges):
        center = (point_a + point_b) * 0.5
        arm_samples = []
        for eid, nid in outer_edges:
            arm_samples.append(measure_arm_radius([eid], nid))
        arm_radius = float(np.max(arm_samples)) if arm_samples else max(0.35 * lw, lw / 2.0)
        arm_radius = max(arm_radius, 0.35 * lw)
        search_r = max(2.4 * lw, 0.5 * bridge_len + 2.0)
        cx, cy = int(round(center[0])), int(round(center[1]))
        r = int(math.ceil(search_r))
        x0, x1 = max(0, cx - r), min(width, cx + r + 1)
        y0, y1 = max(0, cy - r), min(height, cy + r + 1)
        if x1 <= x0 or y1 <= y0:
            return False, center, {}
        window = ink_dist[y0:y1, x0:x1]
        peak = float(window.max())
        ratio = peak / arm_radius
        thick_core = int((window > 1.35 * arm_radius).sum())
        required_core = max(5, int(round(1.6 * arm_radius * arm_radius)))
        # On the dark-core transform a filled dot is clearly thicker than the
        # overlap of two crossing strokes (true dots >= ~2.1, crossings <= 2.0).
        is_dot = ratio >= 2.04 and peak >= max(1.5, 0.35 * lw)
        metrics = {
            "method": "crossing_pair_dot",
            "arm_radius_px": arm_radius,
            "dot_radius_px": peak,
            "dot_ratio": ratio,
            "thick_core_px": thick_core,
            "thick_core_required": required_core,
            "bridge_length_px": bridge_len,
            "arm_count": 4,
        }
        if not is_dot:
            return False, center, metrics
        ys, xs = np.nonzero(window >= 0.86 * peak)
        if ys.size:
            center = np.array([x0 + float(xs.mean()), y0 + float(ys.mean())])
        return True, center, metrics

    def _collapse_crossing_pairs():
        guard = 0
        changed = True
        while changed and guard < 64:
            guard += 1
            changed = False
            for eid, edge in list(graph.edges.items()):
                if eid not in graph.edges:
                    continue
                a, b = edge["a"], edge["b"]
                if a is None or b is None or a == b:
                    continue
                if a not in graph.nodes or b not in graph.nodes:
                    continue
                if a in preclassified_junctions or b in preclassified_junctions:
                    continue
                if graph.degree(a) != 3 or graph.degree(b) != 3:
                    continue
                if any(
                    math.hypot(p[0] - graph.nodes[n]["point"][0], p[1] - graph.nodes[n]["point"][1])
                    <= max(2.8 * lw, 10.0)
                    for n in (a, b)
                    for p in fallback_points
                ):
                    continue
                bridge_len = _edge_length(edge["points"])
                outer_a = [e for e in sorted(graph.nodes[a]["edges"]) if e != eid]
                outer_b = [e for e in sorted(graph.nodes[b]["edges"]) if e != eid]
                if len(outer_a) != 2 or len(outer_b) != 2:
                    continue
                outer_ids = outer_a + outer_b
                if any(
                    graph.edges[e]["a"] is None
                    or graph.edges[e]["b"] is None
                    or graph.edges[e]["a"] == graph.edges[e]["b"]
                    for e in outer_ids
                ):
                    continue
                outer_lengths = [graph.edge_length(e) for e in outer_ids]
                if bridge_len > 14.0 * lw or bridge_len > 0.75 * min(outer_lengths):
                    continue
                arms_a = [(_fit_arm_line(e, a, bridge_len), e, a) for e in outer_a]
                arms_b = [(_fit_arm_line(e, b, bridge_len), e, b) for e in outer_b]
                if any(arm[0] is None for arm in arms_a + arms_b):
                    continue
                # If the two outer arms at a node are opposite, the bridge is a
                # real connection between collinear wires (H/T shape), not an X.
                node_a_dot = float(np.dot(arms_a[0][0][1], arms_a[1][0][1]))
                node_b_dot = float(np.dot(arms_b[0][0][1], arms_b[1][0][1]))
                if node_a_dot <= -0.80 or node_b_dot <= -0.80:
                    continue
                pairings = [
                    ((arms_a[0], arms_b[0]), (arms_a[1], arms_b[1])),
                    ((arms_a[0], arms_b[1]), (arms_a[1], arms_b[0])),
                ]
                best = None
                for pairing in pairings:
                    alignments = [
                        _arm_alignment(pairing[0][0][0], pairing[0][1][0]),
                        _arm_alignment(pairing[1][0][0], pairing[1][1][0]),
                    ]
                    cost = (
                        alignments[0][0]
                        + alignments[1][0]
                        + 4.0 * (alignments[0][1] + alignments[1][1]) / lw
                    )
                    if best is None or cost < best[0]:
                        best = (cost, pairing, alignments)
                _, pairing, alignments = best
                max_angle = max(al[0] for al in alignments)
                max_lateral = max(al[1] for al in alignments)
                if max_angle > 18.0 or max_lateral > max(2.0 * lw, 0.25 * bridge_len):
                    continue
                # This short bridge is the thinned overlap of two straight wires
                # crossing at a non-right angle.  Collapse it into one crossing.
                center = (graph.nodes[a]["point"] + graph.nodes[b]["point"]) * 0.5
                is_dot, dot_center, dot_metrics = _cluster_dot_metrics(
                    graph.nodes[a]["point"],
                    graph.nodes[b]["point"],
                    bridge_len,
                    [(e, n) for arm in arms_a + arms_b for (_, e, n) in [arm]],
                )
                all_edges = [eid] + outer_ids
                outer_data = []
                for arm in arms_a + arms_b:
                    _, e, n = arm
                    other = graph.other(e, n)
                    pts = graph.oriented_points(e, n)
                    outer_data.append((e, n, other, pts))
                for e in all_edges:
                    if e in graph.edges:
                        graph.remove_edge(e)
                for nid in (a, b):
                    if nid in graph.nodes and not graph.nodes[nid]["edges"]:
                        graph.nodes.pop(nid, None)
                if is_dot:
                    jnode = graph.add_node(dot_center)
                    for e, n, other, pts in outer_data:
                        if other is None or other not in graph.nodes:
                            continue
                        new_pts = pts.copy()
                        new_pts[0] = dot_center
                        graph.add_edge(jnode, other, new_pts)
                    junctions.append(
                        {
                            "point": [float(dot_center[0]), float(dot_center[1])],
                            "kind": "dot",
                            "verified": True,
                            "_node": jnode,
                            "_evidence": dot_metrics,
                        }
                    )
                    preclassified_junctions.add(jnode)
                else:
                    r_remove = max(2.2 * lw, 0.65 * bridge_len + 1.5)
                    for pair in pairing:
                        (_, e1, n1), (_, e2, n2) = pair
                        d1 = next(d for d in outer_data if d[0] == e1)
                        d2 = next(d for d in outer_data if d[0] == e2)
                        other1, pts1 = d1[2], d1[3]
                        other2, pts2 = d2[2], d2[3]
                        if other1 is None or other2 is None:
                            continue
                        merged = np.vstack((pts1[::-1], pts2))
                        distances = np.hypot(
                            merged[:, 0] - center[0], merged[:, 1] - center[1]
                        )
                        interior = [
                            idx
                            for idx in range(1, len(merged) - 1)
                            if distances[idx] > r_remove
                        ]
                        if len(merged) >= 2:
                            merged = merged[[0] + interior + [len(merged) - 1]]
                        graph.add_edge(other1, other2, merged)
                changed = True
                break

    # Decorative circles/rings crossing a wire create curved parallel edges
    # between the same pair of intersection nodes.  Drop those curved loop
    # arcs when a straight wire edge also joins the same pair.
    parallel_groups = defaultdict(list)
    for eid, edge in graph.edges.items():
        a, b = edge["a"], edge["b"]
        if a is None or b is None or a == b:
            continue
        if a not in graph.nodes or b not in graph.nodes:
            continue
        parallel_groups[(min(a, b), max(a, b))].append(eid)
    removed_parallel = False
    for edge_ids in parallel_groups.values():
        if len(edge_ids) < 2:
            continue
        edge_geometry = {}
        for eid in edge_ids:
            pts = np.asarray(graph.edges[eid]["points"], dtype=np.float64)
            chord = float(
                np.hypot(pts[-1, 0] - pts[0, 0], pts[-1, 1] - pts[0, 1])
            )
            arc = _edge_length(pts)
            ratio = chord / arc if arc > 1e-9 else 0.0
            if len(pts) >= 2:
                direction = pts[-1] - pts[0]
                dlen = float(np.hypot(direction[0], direction[1]))
                if dlen > 1e-9:
                    normal = np.array([-direction[1], direction[0]]) / dlen
                    deviation = float(
                        np.abs((pts - pts[0]) @ normal).max()
                    )
                else:
                    deviation = 0.0
            else:
                deviation = 0.0
            straight = ratio >= 0.93 and deviation <= max(1.2 * lw, 2.0)
            edge_geometry[eid] = (straight, arc)
        if not any(info[0] for info in edge_geometry.values()):
            continue
        for eid in edge_ids:
            straight, arc = edge_geometry[eid]
            if straight:
                continue
            if arc <= max(40.0 * lw, 160.0):
                graph.remove_edge(eid)
                removed_parallel = True
    if removed_parallel:
        _prune_spurs(
            graph,
            0.01,
            set(graph.nodes.keys()),
            prune_loops=False,
        )

    _collapse_crossing_pairs()
    for node_id in list(graph.nodes):
        if node_id not in graph.nodes:
            continue
        if node_id in preclassified_junctions:
            continue
        degree = graph.degree(node_id)
        if degree < 3:
            continue
        point = graph.nodes[node_id]["point"]
        if fallback_points and any(
            math.hypot(point[0] - fp[0], point[1] - fp[1]) <= max(2.8 * lw, 10.0)
            for fp in fallback_points
        ):
            # Attachment node for a filled arrowhead / squeezed lead; all arms
            # meet at the same contact-adjacent junction, not a new dot.
            continue
        edge_ids = sorted(graph.nodes[node_id]["edges"])
        ref = max(2.5, 2.0 * lw)
        directions = [arm_direction(eid, node_id, ref) for eid in edge_ids]
        # Local line radius measured on the arms.
        arm_radius = measure_arm_radius(edge_ids, node_id)
        dot_radius = local_ink_radius(point)
        # A crossing of two thick strokes also raises the local distance
        # transform (up to ~1.4-1.8x the arm radius on antialiased ink), while
        # a filled junction dot has both a larger peak and a compact thick core.
        px0, py0 = int(round(point[0])), int(round(point[1]))
        r_dot = max(2, int(math.ceil(2.4 * lw)))
        dx0, dx1 = max(0, px0 - r_dot), min(width, px0 + r_dot + 1)
        dy0, dy1 = max(0, py0 - r_dot), min(height, py0 + r_dot + 1)
        if dx1 > dx0 and dy1 > dy0:
            thick_core = int((ink_dist[dy0:dy1, dx0:dx1] > 1.35 * arm_radius).sum())
        else:
            thick_core = 0
        thick_core_required = max(5, int(round(1.6 * arm_radius * arm_radius)))
        dot_ratio = dot_radius / max(arm_radius, 1e-9)
        is_dot = (
            dot_ratio >= 2.04
            and dot_radius >= max(1.5, 0.35 * lw)
            and thick_core >= 2
        )
        base_evidence = {
            "arm_radius_px": arm_radius,
            "dot_radius_px": dot_radius,
            "dot_ratio": dot_ratio,
            "thick_core_px": thick_core,
            "thick_core_required": thick_core_required,
            "arm_count": degree,
        }

        if degree == 3:
            # T intersection when two arms are roughly opposite.
            best_pair = None
            for i in range(3):
                for j in range(i + 1, 3):
                    ang = angle_between(directions[i], directions[j])
                    if best_pair is None or ang > best_pair[0]:
                        best_pair = (ang, i, j)
            is_tee = best_pair[0] >= 130.0
            if is_dot:
                junction_kind = "dot"
                verified = True
            elif is_tee:
                junction_kind = "tee"
                verified = True
            else:
                junction_kind = "tee"
                verified = False
                warnings.append(
                    f"Ambiguous three-way junction near ({point[0]:.1f}, {point[1]:.1f}); marked unverified."
                )
            junction_point = point
            if is_dot:
                # Centre the junction on the local maximum of the ink disc.
                px, py = int(round(point[0])), int(round(point[1]))
                r = max(2, int(math.ceil(2.0 * lw)))
                x0, x1 = max(0, px - r), min(width, px + r + 1)
                y0, y1 = max(0, py - r), min(height, py + r + 1)
                if x1 > x0 and y1 > y0:
                    window = ink_dist[y0:y1, x0:x1]
                    peak = float(window.max())
                    ys, xs = np.nonzero(window >= 0.86 * peak)
                    if ys.size:
                        junction_point = np.array(
                            [x0 + float(xs.mean()), y0 + float(ys.mean())]
                        )
            junction_evidence = {
                **base_evidence,
                "method": (
                    "dot_thickness"
                    if is_dot
                    else ("tee_geometry" if verified else "ambiguous_three_way")
                ),
                "opposite_angle_deg": best_pair[0],
            }
            if is_dot or verified:
                node_roles[node_id] = "junction"
                for eid in edge_ids:
                    _set_edge_node_point(graph, eid, node_id, junction_point)
                graph.nodes[node_id]["point"] = junction_point
                junctions.append(
                    {
                        "point": [float(junction_point[0]), float(junction_point[1])],
                        "kind": junction_kind,
                        "verified": bool(verified),
                        "_node": node_id,
                        "_evidence": junction_evidence,
                    }
                )
            else:
                # Keep only the most collinear pair as a through wire and trim
                # the ambiguous third arm back slightly so topology is not invented.
                crossing_pairs[node_id] = [(best_pair[1], best_pair[2])]
        elif degree == 4:
            # Pair arms by best opposite direction.
            best_pairing = None
            pairings = [((0, 1), (2, 3)), ((0, 2), (1, 3)), ((0, 3), (1, 2))]
            for pairing in pairings:
                score = 0.0
                for i, j in pairing:
                    score += angle_between(directions[i], directions[j])
                if best_pairing is None or score > best_pairing[0]:
                    best_pairing = (score, pairing)
            pairing = best_pairing[1]
            straightness = min(
                angle_between(directions[i], directions[j]) for i, j in pairing
            )
            if is_dot:
                junction_point = point
                px, py = int(round(point[0])), int(round(point[1]))
                r = max(2, int(math.ceil(2.0 * lw)))
                x0, x1 = max(0, px - r), min(width, px + r + 1)
                y0, y1 = max(0, py - r), min(height, py + r + 1)
                if x1 > x0 and y1 > y0:
                    window = ink_dist[y0:y1, x0:x1]
                    peak = float(window.max())
                    ys, xs = np.nonzero(window >= 0.86 * peak)
                    if ys.size:
                        junction_point = np.array(
                            [x0 + float(xs.mean()), y0 + float(ys.mean())]
                        )
                node_roles[node_id] = "junction"
                for eid in edge_ids:
                    _set_edge_node_point(graph, eid, node_id, junction_point)
                graph.nodes[node_id]["point"] = junction_point
                junctions.append(
                    {
                        "point": [float(junction_point[0]), float(junction_point[1])],
                        "kind": "dot",
                        "verified": True,
                        "_node": node_id,
                        "_evidence": {
                            **base_evidence,
                            "method": "dot_thickness",
                            "opposite_angle_deg": straightness,
                        },
                    }
                )
            else:
                if straightness < 120.0:
                    warnings.append(
                        f"Ambiguous four-way crossing near ({point[0]:.1f}, {point[1]:.1f}) treated as unconnected."
                    )
                node_roles[node_id] = "crossing"
                crossing_pairs[node_id] = [
                    (
                        edge_ids[pairing[0][0]],
                        edge_ids[pairing[0][1]],
                    ),
                    (
                        edge_ids[pairing[1][0]],
                        edge_ids[pairing[1][1]],
                    ),
                ]
        else:
            # Higher-degree blob, usually a junction dot with noisy skeleton.
            if is_dot:
                node_roles[node_id] = "junction"
                for eid in edge_ids:
                    _set_edge_node_point(graph, eid, node_id, point)
                junctions.append(
                    {
                        "point": [float(point[0]), float(point[1])],
                        "kind": "dot",
                        "verified": True,
                        "_node": node_id,
                        "_evidence": {
                            **base_evidence,
                            "method": "dot_thickness",
                        },
                    }
                )
            else:
                # Pair greedily by opposite direction, leave unmatched arms trimmed.
                remaining = list(range(degree))
                pair_list = []
                while len(remaining) >= 2:
                    best = None
                    for ii in range(len(remaining)):
                        for jj in range(ii + 1, len(remaining)):
                            a, b = remaining[ii], remaining[jj]
                            ang = angle_between(directions[a], directions[b])
                            if best is None or ang > best[0]:
                                best = (ang, a, b)
                    if best is None or best[0] < 115.0:
                        break
                    pair_list.append((edge_ids[best[1]], edge_ids[best[2]]))
                    remaining.remove(best[1])
                    remaining.remove(best[2])
                node_roles[node_id] = "crossing"
                crossing_pairs[node_id] = pair_list
                if remaining:
                    warnings.append(
                        f"Ambiguous multi-way junction near ({point[0]:.1f}, {point[1]:.1f})."
                    )

    # Dissolve crossing nodes: merge each paired arm into one continuous wire.
    for node_id, pairs in crossing_pairs.items():
        if node_id not in graph.nodes:
            continue
        point = graph.nodes[node_id]["point"].copy()
        for e_a, e_b in pairs:
            if e_a not in graph.edges or e_b not in graph.edges:
                continue
            if e_a == e_b:
                continue
            other_a = graph.other(e_a, node_id)
            other_b = graph.other(e_b, node_id)
            pts_a = graph.oriented_points(e_a, node_id)  # node -> other_a
            pts_b = graph.oriented_points(e_b, node_id)  # node -> other_b
            # Remove the crossing node point itself from the middle so that no
            # endpoint sits at an unconnected crossing.
            if len(pts_a) >= 2:
                pts_a = pts_a[1:]
            if len(pts_b) >= 2:
                pts_b = pts_b[1:]
            merged = np.vstack((pts_a[::-1], pts_b))
            if len(merged) < 2:
                merged = np.vstack((pts_a[::-1], pts_b))
            graph.remove_edge(e_a)
            graph.remove_edge(e_b)
            if other_a is not None and other_a == other_b:
                edge_id = graph.add_edge(other_a, other_b, merged)
            else:
                graph.add_edge(other_a, other_b, merged)
        # Remove leftover unpaired arms by trimming them back slightly so their
        # endpoints do not coincide at the crossing.
        if node_id in graph.nodes:
            for eid in list(graph.nodes[node_id]["edges"]):
                pts = graph.oriented_points(eid, node_id)
                other = graph.other(eid, node_id)
                graph.remove_edge(eid)
                if len(pts) > 2:
                    trim_index = min(len(pts) - 1, 2)
                    new_pts = pts[trim_index:]
                    graph.add_edge(other, graph.add_node(new_pts[0]), new_pts)
                elif len(pts) == 2:
                    vec = pts[1] - pts[0]
                    norm = float(np.hypot(vec[0], vec[1]))
                    if norm > 1e-9:
                        trimmed = pts[0] + vec / norm * max(2.0, lw)
                        graph.add_edge(other, graph.add_node(trimmed), np.vstack((trimmed, pts[1])))
            if node_id in graph.nodes and not graph.nodes[node_id]["edges"]:
                graph.nodes.pop(node_id, None)

    # Clean merged edges / remove duplicate junction node refs.
    for edge_id in list(graph.edges):
        if edge_id not in graph.edges:
            continue
        edge = graph.edges[edge_id]
        edge["points"] = _clean_polyline(edge["points"], lw)

    # Remove tiny edge fragments that do not connect meaningful endpoints.
    for edge_id in list(graph.edges):
        if edge_id not in graph.edges:
            continue
        edge = graph.edges[edge_id]
        if edge["a"] is None and edge["b"] is None:
            # Free closed loop: suppress small rings (hollow terminal circles,
            # letter bowls) and keep larger loops.
            pts = edge["points"]
            span = float(
                np.hypot(pts[:, 0].max() - pts[:, 0].min(), pts[:, 1].max() - pts[:, 1].min())
            )
            if span < max(8.0, 4.5 * lw):
                graph.remove_edge(edge_id)
            continue
        if _edge_length(edge["points"]) < max(1.4, 0.45 * lw):
            a, b = edge["a"], edge["b"]
            if a in contact_endpoints or b in contact_endpoints:
                continue
            if node_roles.get(a) == "junction" or node_roles.get(b) == "junction":
                continue
            graph.remove_edge(edge_id)

    # Trim curled terminal-circle hooks from free wire ends using the small
    # enclosed holes detected earlier.  The straight lead and any pinned
    # contact remain intact while decorative ring arcs stop polluting output.
    if holes:
        for edge_id in list(graph.edges):
            edge = graph.edges.get(edge_id)
            if edge is None or edge["a"] is None or edge["b"] is None:
                continue
            if edge["a"] == edge["b"]:
                continue
            for side, node_id in ((0, edge["a"]), (1, edge["b"])):
                if not (
                    node_id in graph.nodes
                    and graph.degree(node_id) == 1
                    and node_id not in contact_endpoints
                ):
                    continue
                pts = edge["points"]
                if side == 1:
                    oriented = pts[::-1]
                else:
                    oriented = pts
                leaf = oriented[0]
                for hole in holes:
                    hx, hy = hole["center"]
                    r_eq = hole["r_eq"]
                    cut_radius = r_eq + 1.7 * lw
                    if math.hypot(leaf[0] - hx, leaf[1] - hy) > cut_radius:
                        continue
                    keep_from = 0
                    for idx in range(len(oriented)):
                        if math.hypot(oriented[idx][0] - hx, oriented[idx][1] - hy) > cut_radius:
                            keep_from = idx
                            break
                    else:
                        keep_from = len(oriented) - 1
                    if keep_from <= 0 or keep_from >= len(oriented) - 1:
                        continue
                    trimmed = oriented[keep_from:]
                    if len(trimmed) < 2:
                        continue
                    if side == 1:
                        trimmed = trimmed[::-1]
                    edge["points"] = trimmed
                    graph.nodes[node_id]["point"] = trimmed[0] if side == 0 else trimmed[-1]
                    break

    # --- Assemble output segments ---------------------------------------------
    raw_segments = []
    contact_points_now = [np.asarray(c["point"], dtype=np.float64) for c in contacts]
    for edge_id, edge in graph.edges.items():
        pts = edge["points"]
        if len(pts) < 2:
            continue
        simplified = _clean_polyline(pts, lw)
        for idx in range(len(simplified) - 1):
            a = simplified[idx]
            b = simplified[idx + 1]
            length = float(np.hypot(b[0] - a[0], b[1] - a[1]))
            if length < 0.6:
                continue
            if holes and not any(
                np.hypot(a[0] - cp[0], a[1] - cp[1]) <= max(2.0 * lw, 6.0)
                or np.hypot(b[0] - cp[0], b[1] - cp[1]) <= max(2.0 * lw, 6.0)
                for cp in contact_points_now
            ):
                in_ring_gap = False
                for hole in holes:
                    cut_r = hole["r_eq"] + 1.9 * lw
                    if (
                        math.hypot(a[0] - hole["center"][0], a[1] - hole["center"][1]) <= cut_r
                        and math.hypot(b[0] - hole["center"][0], b[1] - hole["center"][1]) <= cut_r
                    ):
                        in_ring_gap = True
                        break
                if in_ring_gap:
                    continue
            raw_segments.append((a, b))

    # Deduplicate practically identical segments.
    deduped = []
    seen = set()
    for a, b in raw_segments:
        key_ab = (round(float(a[0]), 1), round(float(a[1]), 1), round(float(b[0]), 1), round(float(b[1]), 1))
        key_ba = (key_ab[2], key_ab[3], key_ab[0], key_ab[1])
        if key_ab in seen or key_ba in seen:
            continue
        seen.add(key_ab)
        deduped.append((a, b))

    # Scale coordinates back to original crop pixels.
    inv_sx = 1.0 / scale_x if scale_x else 1.0
    inv_sy = 1.0 / scale_y if scale_y else 1.0
    max_x = max(0, original_size[0] - 1)
    max_y = max(0, original_size[1] - 1)

    def map_point(point):
        return [
            _as_float(np.clip(float(point[0]) * inv_sx, 0, max_x)),
            _as_float(np.clip(float(point[1]) * inv_sy, 0, max_y)),
        ]

    coordinate_scale = 0.5 * (inv_sx + inv_sy)
    seg_conf, seg_evid, segment_review = segment_evidence_and_confidence(
        deduped,
        masked,
        lw,
        contacts,
        junctions,
        coordinate_scale=coordinate_scale,
    )
    segment_records = []
    for index, (a, b) in enumerate(deduped):
        pa = map_point(a)
        pb = map_point(b)
        if math.hypot(pa[0] - pb[0], pa[1] - pb[1]) < 0.5:
            continue
        segment_records.append(
            {
                "segment": [pa, pb],
                "confidence": seg_conf[index],
                "evidence": seg_evid[index],
            }
        )
    segment_records.sort(
        key=lambda item: (
            item["segment"][0][0],
            item["segment"][0][1],
            item["segment"][1][0],
            item["segment"][1][1],
        )
    )
    segments = [item["segment"] for item in segment_records]
    segment_confidence = [item["confidence"] for item in segment_records]
    segment_evidence = [item["evidence"] for item in segment_records]

    out_contacts = []
    for contact in contacts:
        confidence = float(round(contact["confidence"], 3))
        evidence = clean_contact_evidence(contact.get("_evidence", {}), confidence)
        out_contacts.append(
            {
                "id": contact["id"],
                "point": map_point(contact["point"]),
                "side": contact["side"],
                "confidence": confidence,
                "evidence": evidence,
                "status": evidence["status"],
            }
        )

    out_junctions = []
    for junction in junctions:
        evidence = sanitize_evidence(junction.get("_evidence", {}))
        confidence = junction_confidence(
            junction["kind"], bool(junction["verified"]), evidence
        )
        out_junctions.append(
            {
                "point": map_point(junction["point"]),
                "kind": junction["kind"],
                "verified": bool(junction["verified"]),
                "confidence": confidence,
                "evidence": evidence,
            }
        )

    out_contacts.sort(key=lambda c: (c["id"], c["side"], c["point"][0], c["point"][1]))
    out_junctions.sort(key=lambda j: (j["point"][0], j["point"][1], j["kind"]))
    review_items = list(segment_review)
    for item in segment_review:
        warnings.append(f"{item['message']} At {item['point']}.")
    for contact in out_contacts:
        if contact["status"] == "review":
            review_items.append(
                {
                    "kind": "contact",
                    "point": list(contact["point"]),
                    "message": (
                        f"Review contact on {contact['id']} ({contact['side']}); "
                        f"confidence {contact['confidence']}."
                    ),
                    "evidence": contact["evidence"],
                }
            )
    for junction in out_junctions:
        if not junction["verified"] or junction["confidence"] < 0.55:
            review_items.append(
                {
                    "kind": "junction",
                    "point": list(junction["point"]),
                    "message": (
                        f"Review {junction['kind']} junction near "
                        f"({junction['point'][0]:.1f}, {junction['point'][1]:.1f}); "
                        f"confidence {junction['confidence']}."
                    ),
                    "evidence": junction["evidence"],
                }
            )
    if not segments and not out_contacts:
        warnings.append("No wire segments or component contacts were detected.")
    # Deduplicate warnings preserving order.
    unique_warnings = list(dict.fromkeys(warnings))
    return {
        "segments": segments,
        "junctions": out_junctions,
        "contacts": out_contacts,
        "warnings": unique_warnings,
        "segment_confidence": segment_confidence,
        "segment_evidence": segment_evidence,
        "review_items": review_items,
    }


def _set_edge_node_point(graph, edge_id, node_id, point):
    edge = graph.edges.get(edge_id)
    if edge is None:
        return
    if edge["a"] == node_id:
        edge["points"][0] = point
    if edge["b"] == node_id:
        edge["points"][-1] = point


def _graph_components(graph):
    """Return list of (edge_ids, node_ids) connected components."""
    seen_edges = set()
    seen_nodes = set()
    components = []
    for edge_id in list(graph.edges):
        if edge_id in seen_edges:
            continue
        stack = [edge_id]
        edges = []
        nodes = set()
        while stack:
            eid = stack.pop()
            if eid in seen_edges or eid not in graph.edges:
                continue
            seen_edges.add(eid)
            edges.append(eid)
            for nid in (graph.edges[eid]["a"], graph.edges[eid]["b"]):
                if nid is not None and nid in graph.nodes:
                    nodes.add(nid)
                    if nid not in seen_nodes:
                        seen_nodes.add(nid)
                        for other in graph.nodes[nid]["edges"]:
                            if other not in seen_edges:
                                stack.append(other)
        components.append((edges, nodes))
    return components


def _median_box_short(boxes):
    dims = []
    for box in boxes:
        x1, y1, x2, y2 = box["px"]
        dims.append(min(x2 - x1, y2 - y1))
    return float(np.median(dims)) if dims else 20.0


def trace_wires(rgb, detections):
    """Trace wires, junctions and geometric component contacts in an RGB crop.

    Parameters
    ----------
    rgb:
        ``HxWx3`` uint8 NumPy array in RGB channel order.
    detections:
        List of dicts with ``id``, ``class``, normalized top-left
        ``box=[x1, y1, x2, y2]`` and ``score``.

    Returns
    -------
    dict
        JSON-safe dictionary with ``segments`` (pixel-coordinate endpoint
        pairs), ``junctions`` (``dot``/``tee`` with ``verified`` flag),
        ``contacts`` (component id, pixel point, box side, confidence) and
        ``warnings``.
    """
    rgb_checked, boxes, warnings, errors = _validate_inputs(rgb, detections)
    if errors:
        return _empty_result(errors)
    if rgb_checked is None:
        return _empty_result(warnings if warnings else ["Invalid input."])

    work_rgb, scale_x, scale_y = _working_copy(rgb_checked)
    result = _trace(
        work_rgb,
        boxes,
        scale_x,
        scale_y,
        (rgb_checked.shape[1], rgb_checked.shape[0]),
    )
    if warnings:
        result["warnings"] = list(dict.fromkeys(warnings + result["warnings"]))
    return result

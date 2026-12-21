"""Pure NumPy geometry helpers shared by the raster wire modules.

These routines contain no knowledge of wire tracing heuristics; they provide
polyline simplification, arc-length sampling, distances and small shape
descriptors used for evidence and confidence reporting.
"""

from __future__ import annotations

import math

import numpy as np


def polyline_length(points):
    """Euclidean arc length of an ordered polyline."""
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) < 2:
        return 0.0
    diffs = np.diff(pts, axis=0)
    return float(np.hypot(diffs[:, 0], diffs[:, 1]).sum())


def polyline_point_at(points, distance):
    """Return ``(point, tangent)`` at arc length ``distance`` along a polyline."""
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) < 2:
        return pts[0].copy(), np.zeros(2, dtype=np.float64)
    remaining = float(distance)
    for index in range(len(pts) - 1):
        a, b = pts[index], pts[index + 1]
        seg = b - a
        length = float(np.hypot(seg[0], seg[1]))
        if length <= 1e-9:
            continue
        if remaining <= length:
            t = remaining / length
            return a + t * seg, seg / length
        remaining -= length
    seg = pts[-1] - pts[-2]
    length = float(np.hypot(seg[0], seg[1]))
    if length <= 1e-9:
        return pts[-1].copy(), np.zeros(2, dtype=np.float64)
    return pts[-1].copy(), seg / length


def rdp(points, epsilon):
    """Iterative Ramer-Douglas-Peucker simplification."""
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) <= 2:
        return pts.copy()
    keep = np.zeros(len(pts), dtype=bool)
    keep[0] = True
    keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        start, end = stack.pop()
        if end <= start + 1:
            continue
        a = pts[start]
        b = pts[end]
        ab = b - a
        denom = float(ab[0] * ab[0] + ab[1] * ab[1])
        seg = pts[start + 1 : end]
        if denom <= 1e-12:
            dist = np.hypot(seg[:, 0] - a[0], seg[:, 1] - a[1])
        else:
            cross = np.abs(ab[0] * (seg[:, 1] - a[1]) - ab[1] * (seg[:, 0] - a[0]))
            dist = cross / math.sqrt(denom)
        idx = int(np.argmax(dist))
        if float(dist[idx]) > epsilon:
            split = start + 1 + idx
            keep[split] = True
            stack.append((start, split))
            stack.append((split, end))
    return pts[keep]


def clean_polyline(points, lw):
    """Simplify a raw skeleton polyline and remove pixel-level jitter."""
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) <= 2:
        return pts
    diffs = np.hypot(np.diff(pts[:, 0]), np.diff(pts[:, 1]))
    keep = np.concatenate(([True], diffs > 1e-6))
    pts = pts[keep]
    if len(pts) <= 2:
        return pts
    epsilon = max(0.85, 0.42 * lw)
    simplified = rdp(pts, epsilon)
    if len(simplified) >= 3:
        result = [simplified[0]]
        for i in range(1, len(simplified) - 1):
            prev = result[-1]
            cur = simplified[i]
            nxt = simplified[i + 1]
            v1 = cur - prev
            v2 = nxt - cur
            n1 = float(np.hypot(v1[0], v1[1]))
            n2 = float(np.hypot(v2[0], v2[1]))
            if n1 <= 1e-9 or n2 <= 1e-9:
                continue
            cross = abs(v1[0] * v2[1] - v1[1] * v2[0]) / (n1 * n2)
            angle = math.degrees(math.asin(min(1.0, cross)))
            chord = nxt - prev
            clen = float(np.hypot(chord[0], chord[1]))
            if clen <= 1e-9:
                continue
            dev = abs(
                chord[0] * (cur[1] - prev[1]) - chord[1] * (cur[0] - prev[0])
            ) / clen
            if angle < 7.0 and dev <= max(0.75, 0.32 * lw):
                continue
            result.append(cur)
        result.append(simplified[-1])
        simplified = np.asarray(result, dtype=np.float64)
    return simplified


def point_segment_distance(point, a, b):
    """Euclidean distance from point to finite segment a-b."""
    px, py = float(point[0]), float(point[1])
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def nearest_point_on_polyline(point, points):
    """Return ``(distance, segment_index, t, projection)`` nearest a polyline."""
    p = np.asarray(point, dtype=np.float64)
    pts = np.asarray(points, dtype=np.float64)
    best = None
    for index in range(len(pts) - 1):
        a, b = pts[index], pts[index + 1]
        ab = b - a
        denom = float(ab[0] * ab[0] + ab[1] * ab[1])
        if denom <= 1e-12:
            proj = a
            t = 0.0
        else:
            t = float(np.clip(np.dot(p - a, ab) / denom, 0.0, 1.0))
            proj = a + t * ab
        dist = float(np.hypot(p[0] - proj[0], p[1] - proj[1]))
        if best is None or dist < best[0]:
            best = (dist, index, t, proj)
    if best is None:
        return (float("inf"), 0, 0.0, p.copy())
    return best


def polyline_max_deviation(points):
    """Maximum perpendicular deviation of points from the end-to-end chord."""
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) < 3:
        return 0.0
    chord = pts[-1] - pts[0]
    length = float(np.hypot(chord[0], chord[1]))
    if length <= 1e-9:
        return float(np.hypot(pts[:, 0] - pts[0, 0], pts[:, 1] - pts[0, 1]).max())
    cross = np.abs(
        chord[0] * (pts[:, 1] - pts[0, 1]) - chord[1] * (pts[:, 0] - pts[0, 0])
    )
    return float((cross / length).max())


def angle_between_vectors(u, v):
    """Undirected angle in degrees between two vectors (0..180)."""
    un = float(np.hypot(u[0], u[1]))
    vn = float(np.hypot(v[0], v[1]))
    if un <= 1e-9 or vn <= 1e-9:
        return 0.0
    dot = float(np.clip(np.dot(u, v) / (un * vn), -1.0, 1.0))
    return math.degrees(math.acos(dot))


def circle_fit(points):
    """Algebraic least-squares circle fit; returns ``(cx, cy, r, residual)``."""
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) < 3:
        return None
    x = pts[:, 0]
    y = pts[:, 1]
    a = np.column_stack((2.0 * x, 2.0 * y, np.ones(len(x))))
    b = x * x + y * y
    try:
        sol, *_ = np.linalg.lstsq(a, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx, cy = float(sol[0]), float(sol[1])
    radius_sq = float(sol[2] + cx * cx + cy * cy)
    if radius_sq <= 0:
        return None
    radius = math.sqrt(radius_sq)
    residual = float(
        np.mean(np.abs(np.hypot(x - cx, y - cy) - radius))
    )
    return cx, cy, radius, residual

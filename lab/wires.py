"""Experimental two-terminal topology reconstruction on clean, axis-aligned diagrams.

Remove YOLO symbol regions, then group the wire fragments touching opposite sides.
Only component names/values are borrowed from the handout or vision transcription.
Return nothing when terminals cannot be resolved without guessing.
"""

from collections import Counter, defaultdict

import cv2
import numpy as np

from .spice import parse

PREFIX = {"voltage": "V", "resistor": "R", "capacitor": "C", "inductor": "L", "diode": "D"}


def zigzags(image, detections):
    """Fill gaps in YOLO coverage using zigzags bounded by two collinear wires."""
    from scipy.signal import find_peaks

    gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    extra = []
    for rotated, img in enumerate((mask, mask.T.copy())):
        h, w = img.shape
        line = cv2.morphologyEx(img, cv2.MORPH_OPEN, np.ones((1, max(12, w // 24)), np.uint8))
        boxes = [
            cv2.boundingRect(c)
            for c in cv2.findContours(line, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
        ]
        for x, y, length, height in boxes[:100]:
            if height > h * 0.02:
                continue
            mid = y + height // 2
            for a, b, c, d in boxes[:100]:
                left = x + length
                gap = a - left
                if abs(mid - (b + d // 2)) > max(2, h * 0.004) or not w * 0.035 < gap < w * 0.32:
                    continue
                radius = min(gap // 3, mid, h - mid)
                if radius < 6:
                    continue
                strip = img[mid - radius : mid + radius, left:a]
                # Track the closest connected ink in each column, ignoring labels.
                path = []
                last = radius
                for column in strip.T:
                    idx = np.flatnonzero(column)
                    if not idx.size:
                        break
                    group = idx[np.abs(idx - last) < max(7, gap * 0.09)]
                    if not group.size:
                        break
                    last = float(np.median(group))
                    path.append(last - radius)
                if len(path) < gap * 0.95 or abs(path[-1]) > radius * 0.45:
                    continue
                track = np.asarray(path)
                threshold = max(3, gap * 0.055)
                highs = find_peaks(
                    track, height=threshold, prominence=threshold, distance=max(2, gap // 14)
                )[0]
                lows = find_peaks(
                    -track, height=threshold, prominence=threshold, distance=max(2, gap // 14)
                )[0]
                if min(len(highs), len(lows)) < 2:
                    continue
                spacing = np.diff(np.sort(np.r_[highs, lows]))
                if np.std(spacing) > 0.32 * np.mean(spacing):
                    continue
                rect = [
                    (left - 3) / w,
                    (mid + track.min() - 4) / h,
                    (a + 3) / w,
                    (mid + track.max() + 4) / h,
                ]
                if rotated:
                    rect = [rect[i] for i in (1, 0, 3, 2)]
                u, v = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
                if any(
                    i["box"][0] <= u <= i["box"][2] and i["box"][1] <= v <= i["box"][3]
                    for i in detections + extra
                ):
                    continue
                extra.append({"class": "resistor", "box": rect, "method": "OpenCV", "score": None})
    return extra


def network(image, detections, transcript):
    try:
        rows = parse(transcript)
    except (ValueError, TypeError, AttributeError):
        return None
    components = defaultdict(list)
    for name, nodes, value in rows:
        components[name[0]].append((name, value))
    if any(len(items) != 1 for items in components.values()) or "V" not in components:
        return None
    boxes = [
        d for d in detections if (d["score"] is None or d["score"] >= 0.4) and d["class"] in PREFIX
    ]
    if Counter(PREFIX[d["class"]] for d in boxes) != Counter(n[0] for n, _, _ in rows):
        return None
    gray = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    regions = []
    for d in boxes:
        left, top, right, bottom = np.round(np.array(d["box"]) * [w, h, w, h]).astype(int)
        margin = max(2, int((right - left + bottom - top) * 0.045))
        x1, y1, x2, y2 = left - margin, top - margin, right + margin, bottom + margin
        if x1 < 3 or y1 < 3 or x2 >= w - 3 or y2 >= h - 3:
            return None
        mask[y1:y2, x1:x2] = 0
        regions.append((x1, y1, x2, y2))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)

    def terminal(area):
        ids, freq = np.unique(area, return_counts=True)
        options = [
            (count, idx)
            for idx, count in zip(ids, freq)
            if idx and stats[idx, cv2.CC_STAT_AREA] > min(h, w) * 0.05
        ]
        return max(options, default=(0, 0))

    parts = []
    for d, (x1, y1, x2, y2) in zip(boxes, regions):
        xm, ym = (x1 + x2) // 2, (y1 + y2) // 2
        a, b = max(3, (x2 - x1) // 4), max(3, (y2 - y1) // 4)
        k = PREFIX[d["class"]]
        vertical = (
            terminal(labels[y1 - 3 : y1, xm - a : xm + a]),
            terminal(labels[y2 : y2 + 3, xm - a : xm + a]),
        )
        horizontal = (
            terminal(labels[ym - b : ym + b, x1 - 3 : x1]),
            terminal(labels[ym - b : ym + b, x2 : x2 + 3]),
        )
        best = max([vertical, horizontal], key=lambda pair: min(pair[0][0], pair[1][0]))
        u, v = best[0][1], best[1][1]
        if not u or not v or u == v:
            return None
        name, value = components[k][0]
        parts.append((name, u, v, value))
    degrees = Counter(n for _, a, b, _ in parts for n in (a, b))
    if min(degrees.values()) < 2:
        return None
    src = next(p for p in parts if p[0].startswith("V"))
    names = {src[1]: "in", src[2]: "0"}
    for n in degrees:
        if n not in names:
            names[n] = "out" if len(names) == 2 else f"n{len(names) - 2}"
    return "\n".join(
        f"{name} {names[u]} {names[v]} {val}"
        for name, u, v, val in sorted(parts, key=lambda p: (p[0][0] != "V", p[0][0] != "R", p[0]))
    )

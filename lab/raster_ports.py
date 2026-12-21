"""Supply rail, ground label, port and terminal recognition for raster crops.

The recognizer is deliberately conservative: a printed label only becomes a
net/supply/port attachment when it is classified as a known schematic label
and is anchored geometrically to a wire, pin, ground symbol or open-circle
terminal.  Repeated explicit net labels may merge nets; numeric voltage labels
are kept separate when independent source symbols are present.
"""

from __future__ import annotations

import math
import os
import re
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

_GROUND_RE = re.compile(r"^(?:A|D|P|S)?GND$|^GND(?:A|D|P|S)?$|^GROUND$|^0$")
_SYMBOLIC_RAIL_RE = re.compile(r"^(?:A|D)?V(?:CC|DD|EE|SS)(?:[0-9A-Z_+\-]*)?$")
_NUMERIC_VOLTAGE_RE = re.compile(r"^([+-])?(\d+V\d+|\d+(?:\.\d+)?V)$")
_INPUT_PORT_RE = re.compile(r"^(?:VI|VIN|IN|UI|UIN|I[PN])([+-])?$")
_OUTPUT_PORT_RE = re.compile(r"^(?:VO|VOUT|OUT|UO|UOUT)([+-])?$")
_BIDIR_PORT_RE = re.compile(r"^(?:VIO|IO|INOUT|PORT)([+-])?$")
_TEST_POINT_RE = re.compile(r"^(?:TP|TESTPOINT|TEST)\d*([+-])?$")
_GENERIC_NET_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+\-]{0,13}$")

_FONT_CANDIDATES = (
    Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arial.ttf",
    Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "segoeui.ttf",
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
)


def normalize_label_text(text):
    if not isinstance(text, str):
        return ""
    value = text.strip()
    value = value.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    value = value.replace("\uff0b", "+").replace("\uff0d", "-")
    value = re.sub(r"\s+", "", value)
    return value


def classify_label(text, *, near_source=False):
    """Classify one schematic label token without attaching it to geometry."""
    cleaned = normalize_label_text(text)
    if not cleaned:
        return None
    if near_source:
        return {
            "kind": "component_value",
            "label": cleaned,
            "net_name": None,
            "polarity": None,
            "merge_policy": "none",
            "confidence": 0.7,
        }
    upper = cleaned.upper()
    if _GROUND_RE.match(upper):
        if upper in ("0", "GND", "GROUND"):
            net_name = "0"
        else:
            net_name = upper.lower()
        return {
            "kind": "ground",
            "label": cleaned,
            "net_name": net_name,
            "polarity": "ground",
            "merge_policy": "global_ground",
            "confidence": 0.95,
        }
    if _SYMBOLIC_RAIL_RE.match(upper):
        if "VEE" in upper or "VSS" in upper:
            polarity = "negative"
        else:
            polarity = "positive"
        return {
            "kind": "supply",
            "label": cleaned,
            "net_name": upper.lower(),
            "polarity": polarity,
            "merge_policy": "symbolic_rail",
            "confidence": 0.95,
        }
    numeric = _NUMERIC_VOLTAGE_RE.match(upper)
    if numeric:
        sign, value = numeric.groups()
        sign = sign or ""
        value = value[:-1] if value.endswith("V") else value
        if "V" in value:
            parts = value.split("V")
            value = f"{parts[0]}.{parts[1]}"
        canonical = f"{sign}{value}V"
        polarity = "negative" if sign == "-" else "positive"
        return {
            "kind": "supply",
            "label": cleaned,
            "net_name": canonical.lower(),
            "polarity": polarity,
            "merge_policy": "numeric_supply",
            "confidence": 0.85,
        }
    input_match = _INPUT_PORT_RE.match(upper)
    if input_match:
        suffix = input_match.group(1) or ""
        canonical = upper.replace("VIN", "VI").replace("UIN", "VI")
        if canonical.endswith(("+", "-")):
            canonical = canonical[:-1] + suffix
        net_name = canonical.lower()
        return {
            "kind": "port",
            "role": "input",
            "label": cleaned,
            "net_name": net_name,
            "polarity": "positive" if suffix == "+" else ("negative" if suffix == "-" else None),
            "merge_policy": "explicit_net",
            "confidence": 0.92,
        }
    output_match = _OUTPUT_PORT_RE.match(upper)
    if output_match:
        suffix = output_match.group(1) or ""
        canonical = upper.replace("VOUT", "VO").replace("UOUT", "VO")
        if canonical.endswith(("+", "-")):
            canonical = canonical[:-1] + suffix
        net_name = canonical.lower()
        return {
            "kind": "port",
            "role": "output",
            "label": cleaned,
            "net_name": net_name,
            "polarity": "positive" if suffix == "+" else ("negative" if suffix == "-" else None),
            "merge_policy": "explicit_net",
            "confidence": 0.92,
        }
    if _BIDIR_PORT_RE.match(upper):
        return {
            "kind": "port",
            "role": "bidirectional",
            "label": cleaned,
            "net_name": cleaned.lower(),
            "polarity": None,
            "merge_policy": "explicit_net",
            "confidence": 0.9,
        }
    if _TEST_POINT_RE.match(upper):
        return {
            "kind": "test_point",
            "role": "test_point",
            "label": cleaned,
            "net_name": cleaned.lower(),
            "polarity": None,
            "merge_policy": "explicit_net",
            "confidence": 0.9,
        }
    if _GENERIC_NET_RE.match(cleaned) and any(ch.isupper() for ch in cleaned):
        if cleaned.lower() in ("k", "v", "a", "s", "r"):
            return None
        return {
            "kind": "net_label",
            "role": "net",
            "label": cleaned,
            "net_name": cleaned.lower(),
            "polarity": None,
            "merge_policy": "explicit_net",
            "confidence": 0.68,
        }
    return None


@lru_cache(maxsize=1)
def _font_path():
    for path in _FONT_CANDIDATES:
        try:
            if path.is_file():
                return str(path)
        except OSError:
            continue
    return None


def local_ocr_available():
    return _font_path() is not None


def _ocr_vocabulary():
    tokens = {
        "GND",
        "GROUND",
        "AGND",
        "DGND",
        "PGND",
        "SGND",
        "VCC",
        "VDD",
        "VEE",
        "VSS",
        "AVDD",
        "DVDD",
        "AVCC",
        "DVCC",
        "V+",
        "V-",
        "Vi+",
        "Vi-",
        "Vi",
        "Vo+",
        "Vo-",
        "Vo",
        "VIN",
        "VOUT",
        "VIN+",
        "VIN-",
        "VOUT+",
        "VOUT-",
        "IN",
        "OUT",
        "IN+",
        "IN-",
        "OUT+",
        "OUT-",
        "IO",
        "VIO",
        "TP",
        "TESTPOINT",
    }
    for index in range(1, 11):
        tokens.add(f"TP{index}")
    voltages = (1, 1.8, 2.5, 3, 3.3, 5, 9, 12, 15, 18, 24, 28, 36, 48)
    for value in voltages:
        shown = f"{value:g}"
        tokens.add(f"{shown}V")
        tokens.add(f"+{shown}V")
        tokens.add(f"-{shown}V")
    tokens.update({"3V3", "5V0", "+3V3", "-3V3", "+5V0"})
    return tuple(sorted(tokens))


@lru_cache(maxsize=4096)
def _render_templates(token, target_height):
    font_path = _font_path()
    if font_path is None:
        return ()
    target_height = max(4, int(target_height))
    # Render near the native pixel size so hinted raster glyphs match scanned
    # schematic lettering.  Keep all sizes whose ink height is within one pixel
    # of the patch; tiny font hinting differences matter at 12-19 px heights.
    low_size = max(6, int(target_height * 0.75))
    high_size = max(low_size + 1, int(target_height * 2.4))
    close = []
    nearest = None
    for size in range(low_size, high_size + 1):
        try:
            font = ImageFont.truetype(font_path, size)
        except OSError:
            return ()
        image = Image.new("L", (1400, 180), 255)
        draw = ImageDraw.Draw(image)
        draw.text((20, 20), token, fill=0, font=font)
        array = np.asarray(image, dtype=np.uint8)
        ys, xs = np.where(array < 200)
        if len(xs) == 0:
            continue
        crop = array[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
        height = crop.shape[0]
        delta = abs(height - target_height)
        if delta <= 1:
            close.append((255 - crop).astype(np.float32))
        if nearest is None or delta < nearest[0]:
            nearest = (delta, crop)
    if close:
        return tuple(close)
    if nearest is None:
        return ()
    crop = nearest[1]
    height, width = crop.shape
    ink = (255 - crop).astype(np.float32)
    new_width = max(1, int(round(width * float(target_height) / max(height, 1))))
    resized = cv2.resize(
        ink,
        (new_width, int(target_height)),
        interpolation=cv2.INTER_AREA,
    )
    return (np.clip(resized, 0.0, 255.0),)


def _render_token(token, target_height):
    templates = _render_templates(token, target_height)
    return templates[0] if templates else None


def _slide_score(patch, template):
    ph, pw = patch.shape
    th, tw = template.shape
    width = max(pw, tw) + 8
    canvas_a = np.zeros((ph + 4, width), dtype=np.float32)
    canvas_b = np.zeros((ph + 4, width), dtype=np.float32)
    canvas_a[2 : 2 + ph, 3 : 3 + pw] = patch
    norm_a = float(np.linalg.norm(canvas_a)) + 1e-6
    width_factor = 0.75 + 0.25 * min(pw, tw) / max(pw, tw, 1)
    best = -1.0
    for dx in range(0, width - tw + 1):
        canvas_b[:] = 0.0
        canvas_b[2 : 2 + th, dx : dx + tw] = template
        score = float((canvas_a * canvas_b).sum() / (norm_a * (np.linalg.norm(canvas_b) + 1e-6)))
        score *= width_factor
        if score > best:
            best = score
    return best


@lru_cache(maxsize=2048)
def _match_token_cached(patch_bytes, ph, pw):
    patch = np.frombuffer(patch_bytes, dtype=np.float32).reshape(ph, pw)
    scores = []
    for token in _ocr_vocabulary():
        templates = _render_templates(token, ph)
        if not templates:
            continue
        best = max(_slide_score(patch, template) for template in templates)
        scores.append((best, token))
    scores.sort(key=lambda item: (-item[0], item[1]))
    if not scores:
        return None
    best_score, best_token = scores[0]
    second = scores[1][0] if len(scores) > 1 else 0.0
    return best_token, float(best_score), float(best_score - second)


def _match_label_patch(patch):
    if patch.size == 0:
        return None
    ys, xs = np.where(patch > 60)
    if len(xs) == 0:
        return None
    cropped = patch[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    ph, pw = cropped.shape
    if ph < 6 or pw < 4:
        return None
    contiguous = np.ascontiguousarray(cropped, dtype=np.float32)
    return _match_token_cached(contiguous.tobytes(), ph, pw)


def _label_confidence(score, margin):
    coverage = max(0.0, min(1.0, (score - 0.55) / 0.40))
    margin_factor = max(0.0, min(1.0, 0.55 + margin / 0.08))
    return round(min(0.97, coverage * margin_factor), 3)


def _gray_ink(rgb):
    if not isinstance(rgb, np.ndarray) or rgb.ndim != 3 or rgb.shape[2] != 3:
        return None
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY) if rgb.dtype == np.uint8 else None
    if gray is None:
        gray = cv2.cvtColor(np.clip(rgb, 0, 255).astype(np.uint8), cv2.COLOR_RGB2GRAY)
    if float(gray.mean()) < 110:
        gray = 255 - gray
    try:
        threshold, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        threshold = max(110.0, min(205.0, float(threshold)))
    except cv2.error:
        threshold = 175.0
    ink = (gray < threshold).astype(np.uint8)
    return gray, ink


def ocr_raster_labels(rgb, detections=(), *, min_score=0.82, min_margin=0.05, max_labels=60):
    """Recognize short schematic labels in a raster crop with local templates."""
    if not local_ocr_available():
        return [], ["No local font is available for raster label OCR."]
    prepared = _gray_ink(rgb)
    if prepared is None:
        return [], ["Raster label OCR requires an HxWx3 RGB array."]
    gray, ink = prepared
    height, width = gray.shape
    if min(height, width) < 8 or not ink.any():
        return [], []
    boxes = []
    for det in detections or []:
        box = det.get("box") if isinstance(det, dict) else None
        if isinstance(box, (list, tuple)) and len(box) == 4:
            try:
                boxes.append(
                    (
                        max(0.0, float(box[0]) * width - 1.0),
                        max(0.0, float(box[1]) * height - 1.0),
                        min(float(width), float(box[2]) * width + 1.0),
                        min(float(height), float(box[3]) * height + 1.0),
                    )
                )
            except (TypeError, ValueError):
                continue
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    if count <= 1:
        return [], []
    main = max(range(1, count), key=lambda index: int(stats[index, cv2.CC_STAT_AREA]))
    components = []
    for label in range(1, count):
        if label == main:
            continue
        x, y, w, h, area = (int(v) for v in stats[label])
        if area < 3 or h < 2 or h > max(34, int(0.12 * height)) or w > max(120, int(0.5 * width)):
            continue
        if area > 0.08 * height * width:
            continue
        cx, cy = x + w / 2.0, y + h / 2.0
        if any(x1 <= cx <= x2 and y1 <= cy <= y2 for x1, y1, x2, y2 in boxes):
            continue
        components.append([x, y, w, h, area])
    components.sort(key=lambda item: (item[1], item[0]))
    used = [False] * len(components)
    lines = []
    for index, component in enumerate(components):
        if used[index]:
            continue
        group = [component]
        used[index] = True
        changed = True
        while changed:
            changed = False
            gx1 = min(g[0] for g in group)
            gx2 = max(g[0] + g[2] for g in group)
            gy1 = min(g[1] for g in group)
            gy2 = max(g[1] + g[3] for g in group)
            group_h = max(1, gy2 - gy1)
            for other_index, other in enumerate(components):
                if used[other_index]:
                    continue
                dx, dy, dw, dh, _ = other
                overlap = min(gy2, dy + dh) - max(gy1, dy)
                gap = max(gx1 - (dx + dw), dx - gx2, 0)
                if overlap >= 0.4 * min(group_h, dh) and gap <= max(4, 0.45 * group_h):
                    group.append(other)
                    used[other_index] = True
                    changed = True
        x1 = min(g[0] for g in group)
        x2 = max(g[0] + g[2] for g in group)
        y1 = min(g[1] for g in group)
        y2 = max(g[1] + g[3] for g in group)
        lines.append((x1, y1, x2 - x1, y2 - y1))
    results = []
    warnings = []
    for x, y, w, h in lines:
        if len(results) >= max_labels:
            break
        patch = (255 - gray[y : y + h, x : x + w]).astype(np.float32)
        matched = _match_label_patch(patch)
        if matched is None:
            continue
        token, score, margin = matched
        if score < min_score or margin < min_margin:
            continue
        classified = classify_label(token)
        if classified is None or classified["kind"] == "component_value":
            continue
        confidence = _label_confidence(score, margin)
        results.append(
            {
                "text": token,
                "bbox": [float(x), float(y), float(x + w), float(y + h)],
                "center": [float(x + w / 2.0), float(y + h / 2.0)],
                "confidence": confidence,
                "score": round(score, 4),
                "margin": round(margin, 4),
                "source": "raster_ocr",
                "classification": classified,
            }
        )
    results.sort(key=lambda item: (item["center"][1], item["center"][0], item["text"]))
    if not results and components:
        warnings.append("Raster label OCR found no confident schematic net label.")
    return results, warnings


def detect_open_circles(rgb, detections=(), *, max_count=40):
    """Detect small hollow ring terminals attached to wire ink."""
    prepared = _gray_ink(rgb)
    if prepared is None:
        return []
    gray, ink = prepared
    height, width = gray.shape
    if min(height, width) < 12 or not ink.any():
        return []
    boxes = []
    for det in detections or []:
        box = det.get("box") if isinstance(det, dict) else None
        if isinstance(box, (list, tuple)) and len(box) == 4:
            try:
                boxes.append(
                    (
                        float(box[0]) * width,
                        float(box[1]) * height,
                        float(box[2]) * width,
                        float(box[3]) * height,
                    )
                )
            except (TypeError, ValueError):
                continue
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    if count <= 1:
        return []
    main = max(range(1, count), key=lambda index: int(stats[index, cv2.CC_STAT_AREA]))
    contours, hierarchy = cv2.findContours(
        ink * 255, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE
    )
    if hierarchy is None:
        return []
    hierarchy = hierarchy[0]
    circles = []
    for index, contour in enumerate(contours):
        parent = int(hierarchy[index][3])
        if parent < 0:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        if w < 4 or h < 4 or w > 18 or h > 18 or not (0.55 <= w / max(h, 1) <= 1.8):
            continue
        area = cv2.contourArea(contour)
        perimeter = cv2.arcLength(contour, True)
        if perimeter <= 0:
            continue
        circularity = 4.0 * math.pi * area / (perimeter * perimeter)
        if circularity < 0.55:
            continue
        cx, cy = x + w / 2.0, y + h / 2.0
        if any(x1 <= cx <= x2 and y1 <= cy <= y2 for x1, y1, x2, y2 in boxes):
            continue
        # The circled hole must belong to a substantial wire component, not the
        # counter of an 'o' or '9' glyph in a nearby text label.
        ring_pixels = np.zeros_like(ink)
        cv2.drawContours(ring_pixels, [contours[parent]], -1, 1, 1)
        ring_labels = np.unique(labels[ring_pixels > 0])
        ring_labels = [int(v) for v in ring_labels if v > 0]
        if not ring_labels:
            continue
        parent_label = main if main in ring_labels else max(
            ring_labels, key=lambda value: int(stats[value, cv2.CC_STAT_AREA])
        )
        parent_area = int(stats[parent_label, cv2.CC_STAT_AREA])
        parent_w = int(stats[parent_label, cv2.CC_STAT_WIDTH])
        parent_h = int(stats[parent_label, cv2.CC_STAT_HEIGHT])
        if max(parent_w, parent_h) < max(24, 2.6 * max(w, h)):
            continue
        if parent_area < max(60, 2.2 * max(area, 1.0)):
            continue
        # Require a bright hole and dark ink around it.  Probe a few radii
        # because glyphs with slightly different stroke widths shift the ring.
        inner_radius = max(1.5, (w + h) / 4.0)
        samples = 24
        best_dark_fraction = 0.0
        for delta in (0.5, 1.0, 1.5, 2.0, 2.5):
            ring_radius = inner_radius + delta
            dark = 0
            for sample_index in range(samples):
                angle = 2.0 * math.pi * sample_index / samples
                px = int(round(cx + ring_radius * math.cos(angle)))
                py = int(round(cy + ring_radius * math.sin(angle)))
                if 0 <= px < width and 0 <= py < height and ink[py, px]:
                    dark += 1
            best_dark_fraction = max(best_dark_fraction, dark / samples)
        if best_dark_fraction < 0.65:
            continue
        if any(
            math.hypot(cx - old["center"][0], cy - old["center"][1]) < 5.0
            for old in circles
        ):
            continue
        circles.append(
            {
                "center": [round(float(cx), 2), round(float(cy), 2)],
                "radius": round(float(inner_radius + 1.5), 2),
                "bbox": [float(x), float(y), float(x + w), float(y + h)],
                "confidence": 0.82,
            }
        )
    circles.sort(key=lambda item: (item["center"][1], item["center"][0]))
    circles = circles[:max_count]
    for index, circle in enumerate(circles, 1):
        circle["id"] = f"P{index}"
    return circles


def page_point_to_crop(point, transform):
    if not isinstance(transform, dict):
        return None
    try:
        page_h = float(transform["page_size"][1])
        sx, sy = (float(v) for v in transform["render_scale"])
        ix0, iy0, _, _ = (float(v) for v in transform["crop_pixels"])
        dsx, dsy = (float(v) for v in transform["detector_scale"])
        px, py = float(point[0]), float(point[1])
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    u = (px * sx - ix0) * dsx
    v = ((page_h - py) * sy - iy0) * dsy
    return [u, v]


def geometry_labels_to_crop(geometry, transform):
    """Map PDF vector text labels that fall inside the raster crop."""
    if not isinstance(geometry, dict) or not isinstance(transform, dict):
        return []
    working_w, working_h = (float(v) for v in transform.get("working_size", (0, 0)))
    if working_w <= 0 or working_h <= 0:
        return []
    mapped = []
    for run in geometry.get("labels") or []:
        if not isinstance(run, dict):
            continue
        text = normalize_label_text(run.get("text", ""))
        bbox = run.get("bbox")
        if not text or not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            continue
        try:
            x1, y1, x2, y2 = (float(v) for v in bbox)
        except (TypeError, ValueError):
            continue
        corners = [
            page_point_to_crop((x1, y1), transform),
            page_point_to_crop((x2, y1), transform),
            page_point_to_crop((x1, y2), transform),
            page_point_to_crop((x2, y2), transform),
        ]
        if any(corner is None for corner in corners):
            continue
        xs = [corner[0] for corner in corners]
        ys = [corner[1] for corner in corners]
        cb = [min(xs), min(ys), max(xs), max(ys)]
        cx, cy = (cb[0] + cb[2]) / 2.0, (cb[1] + cb[3]) / 2.0
        if not (-0.1 * working_w <= cx <= 1.1 * working_w and -0.1 * working_h <= cy <= 1.1 * working_h):
            continue
        if cb[2] - cb[0] < 0.5 and cb[3] - cb[1] < 0.5:
            continue
        # Reject labels that mostly lie outside the crop.
        if cb[2] < 0 or cb[0] > working_w or cb[3] < 0 or cb[1] > working_h:
            continue
        mapped.append(
            {
                "text": text,
                "bbox": [round(v, 2) for v in cb],
                "center": [round(cx, 2), round(cy, 2)],
                "confidence": 0.96,
                "source": "pdf_text_layer",
                "classification": classify_label(text),
                "page_bbox": [x1, y1, x2, y2],
            }
        )
    # Merge runs on the same baseline into one token when they are adjacent.
    mapped.sort(key=lambda item: (item["center"][1], item["center"][0]))
    merged = []
    for item in mapped:
        if merged:
            last = merged[-1]
            lb = last["bbox"]
            ib = item["bbox"]
            lh = max(1.0, lb[3] - lb[1])
            ih = max(1.0, ib[3] - ib[1])
            overlap = min(lb[3], ib[3]) - max(lb[1], ib[1])
            gap = ib[0] - lb[2]
            if overlap >= 0.55 * min(lh, ih) and -1.0 <= gap <= 0.45 * max(lh, ih):
                text = normalize_label_text(last["text"] + item["text"])
                new_bbox = [
                    min(lb[0], ib[0]),
                    min(lb[1], ib[1]),
                    max(lb[2], ib[2]),
                    max(lb[3], ib[3]),
                ]
                last["text"] = text
                last["bbox"] = [round(v, 2) for v in new_bbox]
                last["center"] = [
                    round((new_bbox[0] + new_bbox[2]) / 2.0, 2),
                    round((new_bbox[1] + new_bbox[3]) / 2.0, 2),
                ]
                last["classification"] = classify_label(text)
                last["source"] = "pdf_text_layer"
                continue
        merged.append(dict(item))
    return [item for item in merged if item.get("classification") is not None]


def _bbox_distance(point, bbox):
    x, y = float(point[0]), float(point[1])
    x1, y1, x2, y2 = (float(v) for v in bbox)
    dx = max(x1 - x, 0.0, x - x2)
    dy = max(y1 - y, 0.0, y - y2)
    return math.hypot(dx, dy)


def _sample_segment_points(segments, min_length=8.0):
    points = []
    for segment in segments or []:
        if not isinstance(segment, (list, tuple)) or len(segment) != 2:
            continue
        try:
            ax, ay = float(segment[0][0]), float(segment[0][1])
            bx, by = float(segment[1][0]), float(segment[1][1])
        except (TypeError, ValueError, IndexError):
            continue
        length = math.hypot(bx - ax, by - ay)
        if length < min_length:
            continue
        steps = max(1, int(math.ceil(length / 3.0)))
        for index in range(steps + 1):
            t = index / steps
            points.append((ax + (bx - ax) * t, ay + (by - ay) * t))
    return points


def _nearest_anchor(label_bbox, anchors, max_distance):
    best = None
    x1, y1, x2, y2 = (float(v) for v in label_bbox)
    for anchor in anchors:
        px, py = float(anchor["point"][0]), float(anchor["point"][1])
        if anchor["kind"] == "wire" and x1 - 0.5 <= px <= x2 + 0.5 and y1 - 0.5 <= py <= y2 + 0.5:
            # Trace fragments generated from the label's own glyph strokes
            # must never anchor the label electrically.
            continue
        distance = _bbox_distance(anchor["point"], label_bbox)
        if distance > max_distance:
            continue
        key = (distance, 0 if anchor["kind"] == "open_circle" else 1, anchor["point"][1], anchor["point"][0])
        if best is None or key < best[0]:
            best = (key, anchor)
    return None if best is None else best[1]


def recognize_ports(
    rgb,
    detections,
    pin_result=None,
    *,
    trace=None,
    geometry=None,
    transform=None,
    labels=None,
    page_text="",
    use_ocr=True,
    ocr_labels=None,
):
    """Recognize supplies, ground labels, ports and open-circle terminals."""
    warnings = []
    height, width = (rgb.shape[:2] if isinstance(rgb, np.ndarray) and rgb.ndim >= 2 else (0, 0))
    ready_pins = {}
    if isinstance(pin_result, dict) and isinstance(pin_result.get("symbols"), dict):
        for ident, entry in pin_result["symbols"].items():
            if not isinstance(entry, dict) or entry.get("status") != "ok":
                continue
            for name, data in (entry.get("pins") or {}).items():
                if not isinstance(data, dict):
                    continue
                point = data.get("point")
                if isinstance(point, (list, tuple)) and len(point) >= 2:
                    try:
                        ready_pins.setdefault(ident, {})[name] = [
                            float(point[0]),
                            float(point[1]),
                        ]
                    except (TypeError, ValueError):
                        continue
    open_circles = detect_open_circles(rgb, detections) if width and height else []
    label_items = []
    seen_labels = set()
    geometry_mapped = geometry_labels_to_crop(geometry, transform) if geometry and transform else []
    for item in geometry_mapped:
        key = (
            round(item["center"][0] / 6.0),
            round(item["center"][1] / 6.0),
            item["text"].upper(),
        )
        if key in seen_labels:
            continue
        seen_labels.add(key)
        label_items.append(item)
    ocr_provider = ocr_labels
    if ocr_provider is None and not geometry_mapped and use_ocr and width and height:
        if local_ocr_available():
            ocr_results, ocr_warnings = ocr_raster_labels(rgb, detections)
            warnings.extend(ocr_warnings)
            ocr_provider = ocr_results
        else:
            warnings.append("Local OCR is unavailable; raster-only labels were not read.")
    if isinstance(ocr_provider, (list, tuple)):
        for item in ocr_provider:
            if not isinstance(item, dict):
                continue
            text = normalize_label_text(item.get("text", ""))
            if not text:
                continue
            try:
                bbox = [float(v) for v in item.get("bbox", [])[:4]]
            except (TypeError, ValueError):
                continue
            if len(bbox) != 4:
                center = item.get("center")
                if not (isinstance(center, (list, tuple)) and len(center) >= 2):
                    continue
                cx, cy = float(center[0]), float(center[1])
                bbox = [cx - 8.0, cy - 6.0, cx + 8.0, cy + 6.0]
            key = (
                round(((bbox[0] + bbox[2]) / 2.0) / 6.0),
                round(((bbox[1] + bbox[3]) / 2.0) / 6.0),
                text.upper(),
            )
            if key in seen_labels:
                continue
            seen_labels.add(key)
            classification = item.get("classification") or classify_label(text)
            if classification is None:
                continue
            label_items.append(
                {
                    "text": text,
                    "bbox": bbox,
                    "center": [(bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0],
                    "confidence": float(item.get("confidence", classification.get("confidence", 0.7))),
                    "source": item.get("source", "provided_ocr"),
                    "classification": classification,
                    "score": item.get("score"),
                    "margin": item.get("margin"),
                }
            )
    for item in labels or []:
        if not isinstance(item, dict):
            continue
        text = normalize_label_text(item.get("text", ""))
        if not text:
            continue
        try:
            bbox = [float(v) for v in item.get("bbox", [])[:4]]
        except (TypeError, ValueError):
            continue
        if len(bbox) != 4:
            center = item.get("center") or item.get("point")
            if not (isinstance(center, (list, tuple)) and len(center) >= 2):
                continue
            cx, cy = float(center[0]), float(center[1])
            bbox = [cx - 8.0, cy - 6.0, cx + 8.0, cy + 6.0]
        classification = classify_label(text)
        if classification is None:
            continue
        label_items.append(
            {
                "text": text,
                "bbox": bbox,
                "center": [(bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0],
                "confidence": float(item.get("confidence", classification.get("confidence", 0.75))),
                "source": item.get("source", "provided_label"),
                "classification": classification,
            }
        )
    label_items.sort(key=lambda item: (item["center"][1], item["center"][0], item["text"]))
    # Build geometric anchors for label attachment.
    segments = []
    if isinstance(trace, dict):
        segments = trace.get("segments") or []
    wire_points = _sample_segment_points(segments)
    anchors = []
    for circle in open_circles:
        anchors.append(
            {
                "kind": "open_circle",
                "point": list(circle["center"]),
                "port_id": circle["id"],
                "bbox": circle["bbox"],
            }
        )
    for x, y in wire_points:
        anchors.append({"kind": "wire", "point": [float(x), float(y)], "bbox": None})
    for ident, pins in ready_pins.items():
        for name, point in pins.items():
            anchors.append(
                {
                    "kind": "pin",
                    "point": [float(point[0]), float(point[1])],
                    "id": ident,
                    "pin": name,
                    "bbox": None,
                }
            )
    detection_by_id = {}
    for det in detections or []:
        if isinstance(det, dict) and isinstance(det.get("id"), str):
            detection_by_id[det["id"]] = det
    source_boxes = []
    for det in detections or []:
        if not isinstance(det, dict) or det.get("class") not in ("voltage", "current"):
            continue
        box = det.get("box")
        if isinstance(box, (list, tuple)) and len(box) == 4:
            try:
                source_boxes.append(
                    (
                        float(box[0]) * width,
                        float(box[1]) * height,
                        float(box[2]) * width,
                        float(box[3]) * height,
                    )
                )
            except (TypeError, ValueError):
                continue
    entities = []
    ports = []
    supplies = []
    grounds = []
    port_by_id = {}
    for circle in open_circles:
        entry = {
            "id": circle["id"],
            "kind": "port",
            "role": "unknown",
            "label": None,
            "net_name": None,
            "polarity": None,
            "merge_policy": "explicit_net",
            "point": list(circle["center"]),
            "anchor_kind": "open_circle",
            "bbox": list(circle["bbox"]),
            "radius": circle["radius"],
            "confidence": float(circle["confidence"]),
            "evidence": [
                {
                    "kind": "open-circle-terminal",
                    "point": list(circle["center"]),
                    "radius": circle["radius"],
                }
            ],
        }
        port_by_id[circle["id"]] = entry
        ports.append(entry)
        entities.append(entry)
    # Ground symbols are explicit geometric ground entities.
    for ident, det in detection_by_id.items():
        if det.get("class") != "ground":
            continue
        pins = ready_pins.get(ident) or {}
        point = pins.get("gnd")
        if point is None:
            box = det.get("box") or [0, 0, 0, 0]
            point = [
                (float(box[0]) + float(box[2])) * width / 2.0,
                (float(box[1]) + float(box[3])) * height / 2.0,
            ]
        entity = {
            "id": f"GNDSYM_{ident}",
            "kind": "ground",
            "role": "ground_symbol",
            "label": "GND",
            "net_name": "0",
            "polarity": "ground",
            "merge_policy": "global_ground",
            "point": [float(point[0]), float(point[1])],
            "anchor_kind": "ground_symbol",
            "symbol_id": ident,
            "bbox": [float(v) for v in det.get("box", [])],
            "confidence": 0.9,
            "evidence": [{"kind": "ground-symbol", "symbol": ident}],
        }
        grounds.append(entity)
        entities.append(entity)
    unattached = []
    ignored = []
    for item in label_items:
        classification = dict(item.get("classification") or {})
        if not classification:
            continue
        bbox = item["bbox"]
        label_h = max(4.0, float(bbox[3] - bbox[1]))
        center = item["center"]
        near_source = any(
            _bbox_distance(center, source_box) <= max(4.0, 0.35 * label_h)
            or (
                source_box[0] - 2 <= center[0] <= source_box[2] + 2
                and source_box[1] - 2 <= center[1] <= source_box[3] + 2
            )
            for source_box in source_boxes
        )
        if near_source and classification.get("kind") in ("supply", "net_label"):
            ignored.append(
                {
                    "text": item["text"],
                    "bbox": bbox,
                    "reason": "label is adjacent to an independent source symbol (component value, not a global net).",
                }
            )
            continue
        max_distance = max(10.0, 1.8 * label_h)
        anchor = _nearest_anchor(bbox, anchors, max_distance)
        if anchor is None:
            unattached.append(
                {
                    "text": item["text"],
                    "bbox": bbox,
                    "kind": classification.get("kind"),
                    "reason": "no wire, pin, ground or open-circle anchor within tolerance.",
                }
            )
            continue
        if anchor["kind"] == "open_circle":
            port = port_by_id[anchor["port_id"]]
            port["label"] = item["text"]
            port["role"] = classification.get("role") or (
                "supply" if classification.get("kind") == "supply" else "unknown"
            )
            port["net_name"] = classification.get("net_name")
            port["polarity"] = classification.get("polarity")
            port["merge_policy"] = classification.get("merge_policy")
            port["confidence"] = round(
                min(0.97, 0.55 * float(port["confidence"]) + 0.45 * float(item["confidence"])),
                3,
            )
            port["label_confidence"] = float(item["confidence"])
            port["label_source"] = item["source"]
            port["evidence"].append(
                {
                    "kind": "label-attachment",
                    "text": item["text"],
                    "classification": classification.get("kind"),
                    "source": item["source"],
                    "confidence": float(item["confidence"]),
                }
            )
            continue
        kind = classification.get("kind")
        if kind == "ground":
            entity_kind = "ground"
            prefix = "GL"
        elif kind == "supply":
            entity_kind = "supply"
            prefix = "S"
        elif kind == "test_point":
            entity_kind = "test_point"
            prefix = "TP"
        elif kind in ("port", "net_label"):
            entity_kind = "port"
            prefix = "P"
        else:
            continue
        entity = {
            "id": f"{prefix}{len(entities) + 1}",
            "kind": entity_kind,
            "role": classification.get("role") or kind,
            "label": item["text"],
            "net_name": classification.get("net_name"),
            "polarity": classification.get("polarity"),
            "merge_policy": classification.get("merge_policy"),
            "point": list(anchor["point"]),
            "anchor_kind": anchor["kind"],
            "anchor_pin": anchor.get("pin"),
            "anchor_symbol": anchor.get("id"),
            "bbox": bbox,
            "confidence": float(item["confidence"]),
            "evidence": [
                {
                    "kind": "label-attachment",
                    "text": item["text"],
                    "classification": kind,
                    "source": item["source"],
                    "confidence": float(item["confidence"]),
                    "anchor_distance": round(_bbox_distance(anchor["point"], bbox), 2),
                }
            ],
        }
        entities.append(entity)
        if entity_kind == "ground":
            grounds.append(entity)
        elif entity_kind == "supply":
            supplies.append(entity)
        else:
            ports.append(entity)
    # Group repeated labels into net aliases with conservative merge policy.
    source_count = sum(
        1 for det in detections or [] if isinstance(det, dict) and det.get("class") == "voltage"
    )
    groups = {}
    for entity in entities:
        net_name = entity.get("net_name")
        if not net_name:
            continue
        key = str(net_name).lower()
        groups.setdefault(key, []).append(entity)
    net_aliases = []
    for net_name, group in sorted(groups.items()):
        kinds = {entity["kind"] for entity in group}
        policies = {entity.get("merge_policy") for entity in group}
        merge = True
        merge_policy = "explicit_net"
        warning = None
        if "ground" in kinds:
            merge_policy = "global_ground"
        elif policies == {"numeric_supply"} or policies == {"numeric_supply", None}:
            merge_policy = "numeric_supply"
            if len(group) > 1 and source_count >= 2:
                merge = False
                warning = (
                    "Repeated numeric voltage labels may belong to independent sources; "
                    "left as separate nets for review."
                )
        elif "symbolic_rail" in policies:
            merge_policy = "symbolic_rail"
        attachments = []
        for entity in group:
            if entity.get("point") is None:
                continue
            attachments.append(
                {
                    "entity_id": entity["id"],
                    "point": [float(entity["point"][0]), float(entity["point"][1])],
                    "anchor_kind": entity.get("anchor_kind"),
                    "label": entity.get("label"),
                    "kind": entity.get("kind"),
                    "role": entity.get("role"),
                    "confidence": float(entity.get("confidence", 0.0)),
                }
            )
        group_confidence = (
            sum(float(entity.get("confidence", 0.0)) for entity in group) / max(len(group), 1)
        )
        net_aliases.append(
            {
                "net_name": net_name,
                "kind": "ground" if "ground" in kinds else ("supply" if "supply" in kinds else "port"),
                "merge": bool(merge),
                "merge_policy": merge_policy,
                "labels": sorted({str(entity.get("label")) for entity in group if entity.get("label")}),
                "polarity": next(
                    (entity.get("polarity") for entity in group if entity.get("polarity")),
                    None,
                ),
                "attachments": attachments,
                "confidence": round(float(group_confidence), 3),
                "warning": warning,
            }
        )
        if warning:
            warnings.append(warning)
    if unattached:
        warnings.append(
            f"{len(unattached)} schematic label(s) had no geometric anchor and were not connected."
        )
    if ignored:
        warnings.append(
            f"{len(ignored)} numeric/supply label(s) next to source symbols were treated as values."
        )
    result = {
        "ports": ports,
        "supplies": supplies,
        "grounds": grounds,
        "entities": entities,
        "open_circles": open_circles,
        "labels": [
            {
                "text": item["text"],
                "bbox": item["bbox"],
                "center": item["center"],
                "source": item["source"],
                "confidence": float(item["confidence"]),
                "classification": item["classification"],
            }
            for item in label_items
        ],
        "net_aliases": net_aliases,
        "unattached_labels": unattached,
        "ignored_value_labels": ignored,
        "warnings": list(dict.fromkeys(str(w)[:240] for w in warnings if str(w).strip())),
        "diagnostics": {
            "labels": len(label_items),
            "open_circles": len(open_circles),
            "ports": len(ports),
            "supplies": len(supplies),
            "grounds": len(grounds),
            "net_aliases": len(net_aliases),
            "ocr_available": local_ocr_available(),
            "page_text_chars": len(page_text or ""),
        },
    }
    return result

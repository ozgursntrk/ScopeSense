"""Bounded opt-in raster schematic path for ``local_handout``.

The path is enabled only when ``SCOPESENSE_SINA_MODEL`` points at an existing
local ONNX checkpoint.  It renders unsupported image regions with diagram
evidence, detects symbols with the existing SINA detector, calls the optional
local wire tracer, and builds the shared ``circuit_graph`` schema in PDF page
points (bottom-left origin).  Unknowns stay explicit: normal review drafts are
emitted only for structurally valid passive graphs, while incomplete figures
return staff-only review metadata with no invented source and no grading.
"""

import math
import os
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from . import assistant, detector
from .circuit_graph import (
    add_component,
    add_junction,
    add_unknown,
    add_wire,
    assign_net_names,
    finalize_graph,
    graph_to_rows,
    new_graph,
    resolve_pin_nets,
    validate_graph,
)
from .pdf_geometry import extract as extract_geometry
from .raster_connectivity import (
    audit_electrical_completeness,
    reconstruct_connectivity,
)

SINA_ENV = detector.SINA_ENV
RENDER_SIZE = 1550
MAX_CROP_SIDE = 1200
MAX_CROP_PIXELS = 1_200_000
MAX_REGIONS_PER_PAGE = 6
MAX_REGIONS_TOTAL = 12
CONTACT_MIN_CONFIDENCE = 0.5
SIDES = ("left", "right", "top", "bottom")
OPPOSITE_PAIRS = ({"left", "right"}, {"top", "bottom"})
PASSIVE_KINDS = {"resistor": "R", "capacitor": "C", "inductor": "L"}
CLASS_KINDS = {
    "resistor": "R",
    "capacitor": "C",
    "inductor": "L",
    "diode": "D",
    "bjt": "Q",
    "mosfet": "M",
    "voltage": "V",
    "current": "I",
    "opamp": "E",
    "ground": None,
}
CLASS_PREFIX = {
    "resistor": "R",
    "capacitor": "C",
    "inductor": "L",
    "diode": "D",
    "bjt": "Q",
    "mosfet": "M",
    "voltage": "V",
    "current": "I",
    "opamp": "E",
    "ground": "G",
}
VALID_CLASSES = set(CLASS_KINDS)
POLARIZED_CLASSES = {"diode", "voltage", "current", "bjt", "mosfet", "opamp"}


def _call_trace_wires(rgb, detections):
    """Call the optional local tracer, allowing a test-time fake injection."""
    tracer = trace_wires
    if tracer is _DEFAULT_TRACE_WIRES:
        try:
            from . import raster_wires

            tracer = getattr(raster_wires, "trace_wires", None)
        except ImportError:
            tracer = None
    if not callable(tracer):
        return {
            "segments": [],
            "junctions": [],
            "contacts": [],
            "warnings": ["Wire tracing module is unavailable; no contacts mapped."],
        }
    try:
        result = tracer(rgb, detections)
    except Exception as exc:  # A broken optional tracer must not crash import.
        return {
            "segments": [],
            "junctions": [],
            "contacts": [],
            "warnings": [f"Wire tracing failed: {type(exc).__name__}: {exc}"],
        }
    if not isinstance(result, dict):
        return {
            "segments": [],
            "junctions": [],
            "contacts": [],
            "warnings": ["Wire tracing returned an invalid result."],
        }
    return result


try:  # Optional module: guarded so the importer still works when it is absent.
    from .raster_wires import trace_wires as _DEFAULT_TRACE_WIRES
except ImportError:  # pragma: no cover - exercised only when the module is removed.
    _DEFAULT_TRACE_WIRES = None
trace_wires = _DEFAULT_TRACE_WIRES

try:  # Optional pin recognizer; tests may inject a fake here as well.
    from .raster_pins import recognize_pins as _DEFAULT_RECOGNIZE_PINS
except ImportError:  # pragma: no cover
    _DEFAULT_RECOGNIZE_PINS = None
recognize_pins = _DEFAULT_RECOGNIZE_PINS

try:  # Optional supply/port recognizer; tests may inject a fake here too.
    from .raster_ports import recognize_ports as _DEFAULT_RECOGNIZE_PORTS
except ImportError:  # pragma: no cover
    _DEFAULT_RECOGNIZE_PORTS = None
recognize_ports = _DEFAULT_RECOGNIZE_PORTS

PIN_MIN_CONFIDENCE = 0.5


def _call_recognize_ports(rgb, detections, **kwargs):
    recognizer = recognize_ports
    if recognizer is _DEFAULT_RECOGNIZE_PORTS:
        try:
            from . import raster_ports

            recognizer = getattr(raster_ports, "recognize_ports", None)
        except ImportError:
            recognizer = None
    if not callable(recognizer):
        return {}
    try:
        result = recognizer(rgb, detections, **kwargs)
    except Exception as exc:
        return {"warnings": [f"Port/supply recognition failed: {type(exc).__name__}: {exc}"]}
    if not isinstance(result, dict):
        return {}
    return result


def _call_recognize_pins(rgb, detections):
    recognizer = recognize_pins
    if recognizer is _DEFAULT_RECOGNIZE_PINS:
        try:
            from . import raster_pins

            recognizer = getattr(raster_pins, "recognize_pins", None)
        except ImportError:
            recognizer = None
    if not callable(recognizer):
        return {}
    try:
        result = recognizer(rgb, detections)
    except Exception as exc:
        return {"symbols": {}, "warnings": [f"Pin recognition failed: {type(exc).__name__}: {exc}"]}
    if not isinstance(result, dict):
        return {}
    return result


def configured_model():
    """Return (Path | None, warnings) for the opt-in local ONNX model."""
    value = str(os.getenv(SINA_ENV) or "").strip()
    if not value:
        return None, []
    path = Path(value)
    if path.suffix.lower() != ".onnx":
        return None, [
            "Raster import is disabled: SCOPESENSE_SINA_MODEL must point at a local ONNX file."
        ]
    if not path.is_file():
        return None, [
            "Raster import is skipped: the configured local SINA ONNX model was not found."
        ]
    return path, []


def raster_enabled():
    path, _ = configured_model()
    return path is not None


def page_box_pixels(bbox, page_size, render_size):
    """Map a PDF bottom-left point bbox into top-left rendered page pixels."""
    try:
        x0, y0, x1, y1 = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        return None
    page_w, page_h = (float(v) for v in page_size)
    render_w, render_h = (int(v) for v in render_size)
    if page_w <= 0 or page_h <= 0 or render_w <= 0 or render_h <= 0:
        return None
    x0, x1 = sorted((max(0.0, min(page_w, x0)), max(0.0, min(page_w, x1))))
    y0, y1 = sorted((max(0.0, min(page_h, y0)), max(0.0, min(page_h, y1))))
    if x1 - x0 < 0.25 or y1 - y0 < 0.25:
        return None
    sx, sy = render_w / page_w, render_h / page_h
    ix0 = max(0, int(round(x0 * sx)))
    ix1 = min(render_w, int(round(x1 * sx)))
    iy0 = max(0, int(round((page_h - y1) * sy)))
    iy1 = min(render_h, int(round((page_h - y0) * sy)))
    if ix1 <= ix0 or iy1 <= iy0:
        return None
    return [ix0, iy0, ix1, iy1]


def make_transform(bbox, page_size, render_size):
    """Build and preserve the crop-to-page coordinate transform."""
    pixels = page_box_pixels(bbox, page_size, render_size)
    if pixels is None:
        return None
    page_w, page_h = (float(v) for v in page_size)
    render_w, render_h = (int(v) for v in render_size)
    sx, sy = render_w / page_w, render_h / page_h
    ix0, iy0, ix1, iy1 = pixels
    top_left = crop_point_to_page((0.0, 0.0), {
        "page_size": [page_w, page_h],
        "render_size": [render_w, render_h],
        "render_scale": [sx, sy],
        "crop_pixels": pixels,
        "crop_size": [ix1 - ix0, iy1 - iy0],
        "working_size": [ix1 - ix0, iy1 - iy0],
        "detector_scale": [1.0, 1.0],
    })
    bottom_right = crop_point_to_page((ix1 - ix0, iy1 - iy0), {
        "page_size": [page_w, page_h],
        "render_size": [render_w, render_h],
        "render_scale": [sx, sy],
        "crop_pixels": pixels,
        "crop_size": [ix1 - ix0, iy1 - iy0],
        "working_size": [ix1 - ix0, iy1 - iy0],
        "detector_scale": [1.0, 1.0],
    })
    return {
        "page_size": [page_w, page_h],
        "render_size": [render_w, render_h],
        "render_scale": [round(sx, 8), round(sy, 8)],
        "crop_pixels": pixels,
        "crop_size": [ix1 - ix0, iy1 - iy0],
        "working_size": [ix1 - ix0, iy1 - iy0],
        "detector_scale": [1.0, 1.0],
        "bbox_points": [
            round(min(top_left[0], bottom_right[0]), 4),
            round(min(top_left[1], bottom_right[1]), 4),
            round(max(top_left[0], bottom_right[0]), 4),
            round(max(top_left[1], bottom_right[1]), 4),
        ],
    }


def crop_point_to_page(point, transform):
    """Map a crop pixel (top-left) to a PDF page point (bottom-left)."""
    u, v = float(point[0]), float(point[1])
    dsx, dsy = (float(v) for v in transform["detector_scale"])
    ix0, iy0, _, _ = (float(v) for v in transform["crop_pixels"])
    sx, sy = (float(v) for v in transform["render_scale"])
    page_h = float(transform["page_size"][1])
    # Invert Y: top-left crop pixel maps to the larger PDF Y coordinate.
    px = (ix0 + u / max(dsx, 1e-9)) / max(sx, 1e-9)
    py = page_h - (iy0 + v / max(dsy, 1e-9)) / max(sy, 1e-9)
    return [round(px, 4), round(py, 4)]


def _page_point_in_pixels(point, transform):
    page_w, page_h = transform["page_size"]
    sx, sy = transform["render_scale"]
    ix0, iy0, _, _ = transform["crop_pixels"]
    dsx, dsy = transform["detector_scale"]
    # Inverse of crop_point_to_page (used for tests/diagnostics).
    u = (float(point[0]) * sx - ix0) * dsx
    v = ((page_h - float(point[1])) * sy - iy0) * dsy
    return [round(u, 4), round(v, 4)]


def _fit_working_crop(image):
    """Downscale an overlarge crop while returning its working scale."""
    width, height = image.size
    scale = 1.0
    if max(width, height) > MAX_CROP_SIDE:
        scale = min(scale, MAX_CROP_SIDE / max(width, height))
    if width * height * scale * scale > MAX_CROP_PIXELS:
        scale = min(scale, math.sqrt(MAX_CROP_PIXELS / max(1, width * height)))
    if scale >= 0.999:
        return image, [1.0, 1.0]
    new_w = max(1, int(round(width * scale)))
    new_h = max(1, int(round(height * scale)))
    return image.resize((new_w, new_h), Image.Resampling.LANCZOS), [
        new_w / width,
        new_h / height,
    ]


def diagram_evidence(rgb):
    """Return (has_evidence, metrics) for orthogonal line structure in a crop."""
    if not isinstance(rgb, np.ndarray) or rgb.ndim != 3 or rgb.shape[2] != 3:
        return False, {"reason": "invalid-crop"}
    height, width = rgb.shape[:2]
    if min(width, height) < 12:
        return False, {"reason": "too-small"}
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    ink = (gray < 175).astype(np.uint8)
    ink_ratio = float(ink.mean())
    length = max(12, min(width, height) // 45)
    vertical = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((length, 1), np.uint8))
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, length), np.uint8))
    v_sum, h_sum = int(vertical.sum()), int(horizontal.sum())
    v_count, h_count = 0, 0
    for mask in (vertical, horizontal):
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        pieces = sum(
            1 for label in range(1, count) if stats[label, cv2.CC_STAT_AREA] >= length
        )
        if mask is vertical:
            v_count = pieces
        else:
            h_count = pieces
    has_evidence = (
        0.0015 <= ink_ratio <= 0.55
        and v_sum >= length * 2
        and h_sum >= length * 2
        and v_count >= 1
        and h_count >= 1
    )
    return has_evidence, {
        "length": length,
        "vertical_ink": int(v_sum),
        "horizontal_ink": int(h_sum),
        "vertical_lines": v_count,
        "horizontal_lines": h_count,
        "ink_ratio": round(ink_ratio, 5),
    }


def prepare_detections(raw, width=None, height=None):
    """Validate detector output and assign deterministic SPICE-like IDs."""
    detections = []
    warnings = []
    if not isinstance(raw, (list, tuple)):
        return detections, ["Detector output is not a list."]
    counters = {}
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            warnings.append(f"Skipped detection {index + 1}: not an object.")
            continue
        raw_class = item.get("class")
        if not isinstance(raw_class, str) or not raw_class.strip():
            warnings.append(f"Skipped detection {index + 1}: missing class.")
            continue
        raw_class = raw_class.strip()
        if raw_class in detector.SINA_CLASSES:
            cls = detector._sina_class(raw_class)
        elif raw_class in VALID_CLASSES:
            cls = raw_class
        elif raw_class.lower() in VALID_CLASSES:
            cls = raw_class.lower()
        else:
            warnings.append(f"Skipped detection {index + 1}: unsupported class {raw_class!r}.")
            continue
        box = item.get("box")
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            warnings.append(f"Skipped detection {index + 1}: malformed box.")
            continue
        try:
            x1, y1, x2, y2 = (float(v) for v in box)
        except (TypeError, ValueError):
            warnings.append(f"Skipped detection {index + 1}: malformed box.")
            continue
        if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
            warnings.append(f"Skipped detection {index + 1}: non-finite box.")
            continue
        if x2 <= x1 or y2 <= y1:
            warnings.append(f"Skipped detection {index + 1}: reversed or empty box.")
            continue
        if x1 < -1e-4 or y1 < -1e-4 or x2 > 1 + 1e-4 or y2 > 1 + 1e-4:
            warnings.append(f"Skipped detection {index + 1}: box outside normalized bounds.")
            continue
        x1, y1 = max(0.0, x1), max(0.0, y1)
        x2, y2 = min(1.0, x2), min(1.0, y2)
        if x2 - x1 <= 1e-4 or y2 - y1 <= 1e-4:
            warnings.append(f"Skipped detection {index + 1}: zero-area box.")
            continue
        try:
            score = float(item.get("score", 0.0))
        except (TypeError, ValueError):
            score = 0.0
        if not math.isfinite(score):
            score = 0.0
        score = max(0.0, min(1.0, score))
        prefix = CLASS_PREFIX[cls]
        counters[prefix] = counters.get(prefix, 0) + 1
        ident = f"{prefix}{counters[prefix]}"
        detections.append(
            {
                "id": ident,
                "class": cls,
                "box": [round(x1, 6), round(y1, 6), round(x2, 6), round(y2, 6)],
                "score": round(score, 4),
            }
        )
    return detections, warnings


def sanitize_trace(result, width, height, detections):
    """Validate tracer output and keep points inside crop pixels."""
    valid_ids = {det["id"] for det in detections}
    warnings = []
    segments = []
    junctions = []
    contacts = []
    if not isinstance(result, dict):
        return {
            "segments": [],
            "junctions": [],
            "contacts": [],
            "warnings": ["Wire tracer returned a non-object result."],
        }

    def point(value, label):
        if not isinstance(value, (list, tuple)) or len(value) < 2:
            warnings.append(f"Ignored malformed {label} point.")
            return None
        try:
            x, y = float(value[0]), float(value[1])
        except (TypeError, ValueError):
            warnings.append(f"Ignored malformed {label} point.")
            return None
        if not (math.isfinite(x) and math.isfinite(y)):
            warnings.append(f"Ignored non-finite {label} point.")
            return None
        x = max(0.0, min(float(width), x))
        y = max(0.0, min(float(height), y))
        return [round(x, 2), round(y, 2)]

    raw_segments = result.get("segments")
    if isinstance(raw_segments, (list, tuple)):
        for entry in raw_segments:
            if not isinstance(entry, (list, tuple)) or len(entry) != 2:
                warnings.append("Ignored malformed wire segment.")
                continue
            a = point(entry[0], "segment")
            b = point(entry[1], "segment")
            if a is None or b is None:
                continue
            if math.hypot(a[0] - b[0], a[1] - b[1]) <= 0.25:
                continue
            segments.append([a, b])
    elif raw_segments is not None:
        warnings.append("Ignored malformed segments list.")

    raw_junctions = result.get("junctions")
    if isinstance(raw_junctions, (list, tuple)):
        for entry in raw_junctions:
            if not isinstance(entry, dict):
                warnings.append("Ignored malformed junction.")
                continue
            p = point(entry.get("point"), "junction")
            kind = entry.get("kind")
            if p is None or kind not in ("dot", "tee"):
                warnings.append("Ignored junction with unknown kind or point.")
                continue
            junctions.append(
                {"point": p, "kind": kind, "verified": bool(entry.get("verified"))}
            )
    elif raw_junctions is not None:
        warnings.append("Ignored malformed junctions list.")

    raw_contacts = result.get("contacts")
    if isinstance(raw_contacts, (list, tuple)):
        for entry in raw_contacts:
            if not isinstance(entry, dict):
                warnings.append("Ignored malformed contact.")
                continue
            ident = entry.get("id")
            side = entry.get("side")
            p = point(entry.get("point"), "contact")
            if not isinstance(ident, str) or ident not in valid_ids:
                warnings.append("Ignored contact for unknown symbol id.")
                continue
            if side not in SIDES or p is None:
                warnings.append(f"Ignored contact with invalid side for {ident}.")
                continue
            try:
                confidence = float(entry.get("confidence", 0.0))
            except (TypeError, ValueError):
                confidence = 0.0
            if not math.isfinite(confidence):
                confidence = 0.0
            contacts.append(
                {
                    "id": ident,
                    "point": p,
                    "side": side,
                    "confidence": round(max(0.0, min(1.0, confidence)), 3),
                }
            )
    elif raw_contacts is not None:
        warnings.append("Ignored malformed contacts list.")

    raw_warnings = result.get("warnings")
    if isinstance(raw_warnings, (list, tuple)):
        warnings.extend(str(item)[:240] for item in raw_warnings[:30] if str(item).strip())
    return {
        "segments": segments,
        "junctions": junctions,
        "contacts": contacts,
        "warnings": list(dict.fromkeys(warnings)),
    }


def _empty_trace(warning):
    return {
        "segments": [],
        "junctions": [],
        "contacts": [],
        "warnings": [warning] if warning else [],
    }


def _page_bbox(box, transform):
    width, height = transform["working_size"]
    x1, y1, x2, y2 = box
    top_left = crop_point_to_page((x1 * width, y1 * height), transform)
    bottom_right = crop_point_to_page((x2 * width, y2 * height), transform)
    return [
        round(min(top_left[0], bottom_right[0]), 2),
        round(min(top_left[1], bottom_right[1]), 2),
        round(max(top_left[0], bottom_right[0]), 2),
        round(max(top_left[1], bottom_right[1]), 2),
    ]


def _incomplete_record(
    page,
    figure_index,
    status,
    reason,
    warnings,
    detections,
    trace,
    transform,
    graph=None,
    issues=None,
):
    symbols = []
    for det in detections:
        symbols.append(
            {
                "id": det["id"],
                "class": det["class"],
                "box": list(det["box"]),
                "score": det["score"],
                "page_bbox": _page_bbox(det["box"], transform),
            }
        )
    record = {
        "page": page,
        "figure": f"Raster figure {figure_index}",
        "title": f"Raster review · page {page} · figure {figure_index}",
        "staff_only": True,
        "review_only": True,
        "auto_grade": False,
        "draft_emitted": False,
        "status": status,
        "reason": reason,
        "warnings": list(dict.fromkeys(str(w)[:300] for w in warnings if str(w).strip())),
        "symbols": symbols,
        "wiring": trace,
        "crop": {
            "crop_pixels": list(transform["crop_pixels"]),
            "crop_size": list(transform["crop_size"]),
            "working_size": list(transform["working_size"]),
            "render_scale": list(transform["render_scale"]),
            "detector_scale": list(transform["detector_scale"]),
            "bbox_points": list(transform["bbox_points"]),
        },
    }
    if graph is not None:
        record["graph"] = graph
        record["graph_issues"] = list(issues or [])
    return record


def _build_figure(
    page,
    figure_index,
    detections,
    trace,
    transform,
    warnings,
    pin_result=None,
    ports_result=None,
    connectivity=None,
):
    """Build a shared graph and decide draft versus staff-only metadata."""
    page_w, page_h = transform["page_size"]
    width, height = transform["working_size"]
    bbox = transform["bbox_points"]
    graph = new_graph(
        page,
        page_w,
        page_h,
        bbox,
        figure=f"page-{page}-raster-{figure_index}",
        source={
            "raster": {
                "model": "local-sina-onnx",
                "crop_pixels": list(transform["crop_pixels"]),
                "crop_size": list(transform["crop_size"]),
                "working_size": list(transform["working_size"]),
                "render_size": list(transform["render_size"]),
                "render_scale": list(transform["render_scale"]),
                "detector_scale": list(transform["detector_scale"]),
                "bbox_points": list(bbox),
                "coordinate_system": "pdf-points-bottom-left",
                "mapping": "invert_y_after_crop_scale",
            },
            "crop_pixels": list(transform["crop_pixels"]),
            "render_scale": list(transform["render_scale"]),
            "working_scale": list(transform["detector_scale"]),
        },
    )
    graph["figure_count_on_page"] = 1
    figure_warnings = list(warnings)
    blockers = []
    pin_entries = {}
    if isinstance(pin_result, dict):
        if isinstance(pin_result.get("symbols"), dict):
            pin_entries = pin_result["symbols"]
        for note in pin_result.get("warnings") or []:
            text = str(note)[:240]
            if text and text not in figure_warnings:
                figure_warnings.append(text)

    if isinstance(ports_result, dict):
        for note in ports_result.get("warnings") or []:
            text = str(note)[:240]
            if text and text not in figure_warnings:
                figure_warnings.append(text)
    if isinstance(connectivity, dict):
        for note in connectivity.get("warnings") or []:
            text = str(note)[:240]
            if text and text not in figure_warnings:
                figure_warnings.append(text)
        for item in connectivity.get("ambiguities") or []:
            if (
                isinstance(item, dict)
                and item.get("kind") == "ambiguous_contact"
                and item.get("reason")
            ):
                text = str(item["reason"])[:240]
                if text not in figure_warnings:
                    figure_warnings.append(text)

    det_by_id = {det["id"]: det for det in detections}
    contacts_by_id = {det_id: [] for det_id in det_by_id}
    for contact in trace["contacts"]:
        if contact["confidence"] < CONTACT_MIN_CONFIDENCE:
            figure_warnings.append(
                f"Ignored low-confidence contact on {contact['id']} ({contact['side']})."
            )
            continue
        contacts_by_id[contact["id"]].append(contact)

    def contact_page(contact):
        return crop_point_to_page(contact["point"], transform)

    ground_anchors = []
    missing_contact_ids = []
    for det in detections:
        ident, cls, score = det["id"], det["class"], det["score"]
        contacts = sorted(
            contacts_by_id.get(ident, []),
            key=lambda c: (SIDES.index(c["side"]), c["point"][1], c["point"][0]),
        )
        page_box = _page_bbox(det["box"], transform)
        evidence = [
            {
                "kind": "raster-symbol",
                "class": cls,
                "box": list(det["box"]),
                "score": score,
            }
        ]
        for contact in contacts:
            evidence.append(
                {
                    "kind": "raster-contact",
                    "side": contact["side"],
                    "point": list(contact["point"]),
                    "confidence": contact["confidence"],
                }
            )
        rec = pin_entries.get(ident) if isinstance(pin_entries, dict) else None
        rec_conf = 0.0
        rec_pins = {}
        if (
            isinstance(rec, dict)
            and rec.get("status") == "ok"
            and float(rec.get("confidence", 0.0)) >= PIN_MIN_CONFIDENCE
        ):
            rec_conf = float(rec.get("confidence", 0.0))
            for pname, pdata in (rec.get("pins") or {}).items():
                if not isinstance(pdata, dict):
                    continue
                pconf = float(pdata.get("confidence", 0.0))
                point = pdata.get("point")
                if pconf < PIN_MIN_CONFIDENCE or not (
                    isinstance(point, (list, tuple)) and len(point) >= 2
                ):
                    continue
                rec_pins[pname] = ([float(point[0]), float(point[1])], pconf)
            for pname, (crop_point, pconf) in rec_pins.items():
                evidence.append(
                    {
                        "kind": "raster-pin",
                        "role": pname,
                        "point": list(crop_point),
                        "confidence": round(pconf, 3),
                        "source": "raster_pins_geometry",
                    }
                )
        if isinstance(rec, dict):
            for note in rec.get("warnings") or []:
                text = str(note)[:240]
                if text and text not in figure_warnings:
                    figure_warnings.append(text)

        def rec_point(name):
            return crop_point_to_page(rec_pins[name][0], transform)

        def rec_meta():
            return {
                "orientation_deg": rec.get("orientation_deg"),
                "mirrored": rec.get("mirrored"),
                "polarity": rec.get("polarity"),
                "pin_source": "raster_pins_geometry",
                "pin_confidences": {
                    name: round(data[1], 3) for name, data in rec_pins.items()
                },
                "raster_symbol_confidence": round(rec_conf, 3),
            }

        if cls == "ground":
            if "gnd" in rec_pins:
                gnd_crop, gnd_conf = rec_pins["gnd"]
                # Prefer a nearby traced wire endpoint as the anchor proof when
                # it lies within a few pixels of the recognized stem tip.
                anchor_crop = gnd_crop
                best_dist = 6.0
                for seg in trace["segments"]:
                    for point in seg:
                        dist = math.hypot(point[0] - gnd_crop[0], point[1] - gnd_crop[1])
                        if dist <= best_dist:
                            best_dist = dist
                            anchor_crop = [point[0], point[1]]
                ground_anchors.append(crop_point_to_page(anchor_crop, transform))
                graph["labels"].append(
                    {
                        "text": "GND",
                        "bbox": page_box,
                        "role": "ground",
                        "confidence": round(float(gnd_conf), 3),
                    }
                )
                continue
            if contacts:
                # A ground symbol's reliable contact anchors the ground net.
                best = max(contacts, key=lambda c: c["confidence"])
                ground_anchors.append(contact_page(best))
                graph["labels"].append(
                    {
                        "text": "GND",
                        "bbox": page_box,
                        "role": "ground",
                        "confidence": round(float(score), 2),
                    }
                )
            else:
                missing_contact_ids.append(ident)
                blockers.append("ground symbol without a reliable contact")
                add_unknown(
                    graph,
                    "ground_contact",
                    f"{ident} (ground): no reliable contact found; ground net is not anchored.",
                )
            continue

        if cls in PASSIVE_KINDS:
            kind = PASSIVE_KINDS[cls]
            if "a" in rec_pins and "b" in rec_pins:
                extras = rec_meta()
                extras.update(
                    {
                        "orientation_uncertain": True,
                        "pin_order_uncertain": True,
                        "value_source": None,
                    }
                )
                add_component(
                    graph,
                    ident,
                    kind,
                    [
                        {"name": "a", "point": rec_point("a"), "net": None},
                        {"name": "b", "point": rec_point("b"), "net": None},
                    ],
                    value="?",
                    subtype={"R": "resistor", "C": "capacitor", "L": "inductor"}[kind],
                    orientation=float(rec.get("orientation_deg") or 0.0),
                    bbox=page_box,
                    confidence=rec_conf,
                    evidence=evidence,
                    extra=extras,
                )
                add_unknown(
                    graph,
                    "missing_value",
                    f"{ident}: value is not read from the raster image; enter it before simulation.",
                    component=ident,
                )
                add_unknown(
                    graph,
                    "uncertain_orientation",
                    f"{ident}: symbol orientation and pin labels come from raster pin geometry; verify rotation.",
                    component=ident,
                    points=[rec_point("a"), rec_point("b")],
                )
                continue
            sides = {c["side"] for c in contacts}
            opposite = len(contacts) == 2 and any(sides == pair for pair in OPPOSITE_PAIRS)
            if opposite:
                order = ("left", "right") if sides == {"left", "right"} else ("top", "bottom")
                by_side = {c["side"]: c for c in contacts}
                pin_a, pin_b = by_side[order[0]], by_side[order[1]]
                orientation = 0.0 if sides == {"left", "right"} else 90.0
                add_component(
                    graph,
                    ident,
                    kind,
                    [
                        {"name": "a", "point": contact_page(pin_a), "net": None},
                        {"name": "b", "point": contact_page(pin_b), "net": None},
                    ],
                    value="?",
                    subtype={
                        "R": "resistor",
                        "C": "capacitor",
                        "L": "inductor",
                    }[kind],
                    orientation=orientation,
                    bbox=page_box,
                    confidence=score,
                    evidence=evidence,
                    extra={
                        "orientation_uncertain": True,
                        "pin_order_uncertain": True,
                        "value_source": None,
                        "contacts": [
                            {
                                "side": pin_a["side"],
                                "confidence": pin_a["confidence"],
                                "crop_point": list(pin_a["point"]),
                            },
                            {
                                "side": pin_b["side"],
                                "confidence": pin_b["confidence"],
                                "crop_point": list(pin_b["point"]),
                            },
                        ],
                    },
                )
                add_unknown(
                    graph,
                    "missing_value",
                    f"{ident}: value is not read from the raster image; enter it before simulation.",
                    component=ident,
                )
                add_unknown(
                    graph,
                    "uncertain_orientation",
                    f"{ident}: symbol orientation and pin labels come from geometric contacts; verify rotation.",
                    component=ident,
                    points=[contact_page(pin_a), contact_page(pin_b)],
                )
            else:
                missing_contact_ids.append(ident)
                blockers.append(f"{ident} lacks two reliable opposite contacts")
                add_unknown(
                    graph,
                    "missing_contact",
                    f"{ident}: expected two reliable opposite contacts, found {len(contacts)} "
                    f"({', '.join(sorted(sides)) or 'none'}).",
                )
                # Preserve partial contact evidence for staff review without guessing pins.
                partial_pins = [
                    {"name": f"p{index}", "point": contact_page(c), "net": None}
                    for index, c in enumerate(contacts[:2], 1)
                ]
                if partial_pins:
                    add_component(
                        graph,
                        ident,
                        kind,
                        partial_pins,
                        value="?",
                        orientation=0.0,
                        bbox=page_box,
                        confidence=score,
                        evidence=evidence,
                        extra={
                            "orientation_uncertain": True,
                            "pin_order_uncertain": True,
                            "partial_contacts": True,
                        },
                    )
            continue

        # Recognized active/polarized symbols use only reliable geometric pins.
        if cls == "diode" and {"anode", "cathode"} <= set(rec_pins):
            add_component(
                graph,
                ident,
                "D",
                [
                    {"name": "a", "point": rec_point("anode"), "net": None},
                    {"name": "b", "point": rec_point("cathode"), "net": None},
                ],
                value="?",
                model="DGEN",
                subtype="diode",
                orientation=float(rec.get("orientation_deg") or 0.0),
                bbox=page_box,
                confidence=rec_conf,
                evidence=evidence,
                extra=rec_meta(),
            )
            add_unknown(
                graph,
                "missing_value",
                f"{ident}: value/model is not read from the raster image; verify before simulation.",
                component=ident,
            )
            if rec_conf < 0.8:
                add_unknown(
                    graph,
                    "uncertain_orientation",
                    f"{ident}: diode polarity was recognized with moderate confidence; verify orientation.",
                    component=ident,
                )
            continue
        if cls == "bjt" and {"base", "collector", "emitter"} <= set(rec_pins):
            polarity = str(rec.get("polarity") or "").lower()
            if polarity not in ("npn", "pnp"):
                blockers.append(f"{ident} BJT polarity is not reliable")
            else:
                add_component(
                    graph,
                    ident,
                    "Q",
                    [
                        {"name": "c", "point": rec_point("collector"), "net": None},
                        {"name": "b", "point": rec_point("base"), "net": None},
                        {"name": "e", "point": rec_point("emitter"), "net": None},
                    ],
                    value="?",
                    model="QNPN" if polarity == "npn" else "QPNP",
                    subtype="bjt",
                    orientation=float(rec.get("orientation_deg") or 0.0),
                    bbox=page_box,
                    confidence=rec_conf,
                    evidence=evidence,
                    extra={**rec_meta(), "polarity": polarity},
                )
                add_unknown(
                    graph,
                    "missing_value",
                    f"{ident}: value is not read from the raster image; enter it before simulation.",
                    component=ident,
                )
                if rec_conf < 0.8:
                    add_unknown(
                        graph,
                        "uncertain_orientation",
                        f"{ident}: BJT pin roles/polarity recognized with moderate confidence; verify orientation.",
                        component=ident,
                    )
                continue
        if cls == "mosfet" and {"gate", "drain", "source"} <= set(rec_pins):
            polarity = str(rec.get("polarity") or "").lower()
            if polarity not in ("n", "p"):
                blockers.append(f"{ident} MOSFET polarity is not reliable")
            else:
                bulk_name = "bulk" if "bulk" in rec_pins else "source"
                if "bulk" not in rec_pins:
                    add_unknown(
                        graph,
                        "bulk_internal_to_source",
                        f"{ident}: 3-pin MOSFET symbol; bulk is internally tied to source.",
                        component=ident,
                    )
                add_component(
                    graph,
                    ident,
                    "M",
                    [
                        {"name": "d", "point": rec_point("drain"), "net": None},
                        {"name": "g", "point": rec_point("gate"), "net": None},
                        {"name": "s", "point": rec_point("source"), "net": None},
                        {"name": "b", "point": rec_point(bulk_name), "net": None},
                    ],
                    value="?",
                    model="MN" if polarity == "n" else "MP",
                    subtype="mosfet",
                    orientation=float(rec.get("orientation_deg") or 0.0),
                    bbox=page_box,
                    confidence=rec_conf,
                    evidence=evidence,
                    extra={**rec_meta(), "polarity": polarity},
                )
                add_unknown(
                    graph,
                    "missing_value",
                    f"{ident}: value is not read from the raster image; enter it before simulation.",
                    component=ident,
                )
                if rec_conf < 0.8:
                    add_unknown(
                        graph,
                        "uncertain_orientation",
                        f"{ident}: MOSFET pin roles/polarity recognized with moderate confidence; verify orientation.",
                        component=ident,
                    )
                continue
        if cls == "opamp" and {"plus", "minus", "out"} <= set(rec_pins):
            add_component(
                graph,
                ident,
                "E",
                [
                    {"name": "out", "point": rec_point("out"), "net": None},
                    {"name": "plus", "point": rec_point("plus"), "net": None},
                    {"name": "minus", "point": rec_point("minus"), "net": None},
                ],
                value="?",
                subtype="opamp",
                orientation=float(rec.get("orientation_deg") or 0.0),
                bbox=page_box,
                confidence=rec_conf,
                evidence=evidence,
                extra=rec_meta(),
            )
            add_unknown(
                graph,
                "missing_value",
                f"{ident}: op-amp gain is not read from the raster image; enter it before simulation.",
                component=ident,
            )
            continue
        if cls in ("voltage", "current") and {"pos", "neg"} <= set(rec_pins):
            kind = "V" if cls == "voltage" else "I"
            add_component(
                graph,
                ident,
                kind,
                [
                    {"name": "a", "point": rec_point("pos"), "net": None},
                    {"name": "b", "point": rec_point("neg"), "net": None},
                ],
                value="?",
                subtype="voltage_source" if kind == "V" else "current_source",
                orientation=float(rec.get("orientation_deg") or 0.0),
                bbox=page_box,
                confidence=rec_conf,
                evidence=evidence,
                extra={**rec_meta(), "terminal_roles": {"a": "pos", "b": "neg"}},
            )
            add_unknown(
                graph,
                "missing_value",
                f"{ident}: source value is not read from the raster image; enter it before simulation.",
                component=ident,
            )
            continue

        # Unrecognized active, polarized or source symbols: never guess pins.
        kind = CLASS_KINDS.get(cls)
        if kind is None:
            blockers.append(f"unsupported symbol class {cls}")
            continue
        blockers.append(f"{ident} ({cls}) polarity/pin order is not assumed")
        add_unknown(
            graph,
            "unsupported_active_symbol",
            f"{ident} ({cls}): transistor/source/diode polarity and pin order are not assumed "
            "from raster geometry; verify manually.",
            component=ident,
        )
        add_unknown(
            graph,
            "missing_value",
            f"{ident}: value is not read from the raster image; enter it before simulation.",
            component=ident,
        )
        add_unknown(
            graph,
            "uncertain_orientation",
            f"{ident}: symbol orientation and pin order are uncertain.",
            component=ident,
        )
        partial_pins = [
            {"name": f"p{index}", "point": contact_page(c), "net": None}
            for index, c in enumerate(contacts, 1)
        ]
        add_component(
            graph,
            ident,
            kind,
            partial_pins,
            value="?",
            orientation=0.0,
            bbox=page_box,
            confidence=score,
            evidence=evidence,
            extra={
                "orientation_uncertain": True,
                "pin_order_uncertain": True,
                "polarity_uncertain": cls in POLARIZED_CLASSES,
                "partial_contacts": True,
            },
        )

    # Wires and junctions are mapped through the preserved crop transform.
    mapped_segments = []
    inferred_by_index = {
        int(item["segment_index"]): item
        for item in trace.get("inferred_segments") or []
        if isinstance(item, dict) and isinstance(item.get("segment_index"), int)
    }
    for segment_index, segment in enumerate(trace["segments"]):
        a = crop_point_to_page(segment[0], transform)
        b = crop_point_to_page(segment[1], transform)
        if math.hypot(a[0] - b[0], a[1] - b[1]) <= 0.05:
            continue
        mapped_segments.append(((a[0], a[1]), (b[0], b[1])))
        inferred = inferred_by_index.get(segment_index)
        if inferred is not None:
            evidence = [
                {
                    "kind": "raster-inferred-link",
                    "method": inferred.get("method"),
                    "confidence": inferred.get("confidence"),
                    "crop_points": [list(segment[0]), list(segment[1])],
                    "details": inferred.get("evidence"),
                }
            ]
            wire_confidence = max(
                0.55, min(0.85, float(inferred.get("confidence", 0.7)))
            )
        else:
            evidence = [
                {
                    "kind": "raster-wire-segment",
                    "crop_points": [list(segment[0]), list(segment[1])],
                }
            ]
            wire_confidence = 0.75
        add_wire(
            graph,
            [a, b],
            confidence=wire_confidence,
            evidence=evidence,
        )
    verified_junction_points = []
    for junction in trace["junctions"]:
        mapped = crop_point_to_page(junction["point"], transform)
        add_junction(
            graph,
            mapped,
            kind=junction["kind"],
            verified=bool(junction["verified"]),
            evidence=[
                {
                    "kind": f"raster-{junction['kind']}",
                    "crop_point": list(junction["point"]),
                    "verified": bool(junction["verified"]),
                }
            ],
        )
        if junction["verified"]:
            verified_junction_points.append(tuple(mapped))
        else:
            blockers.append("unverified junction")
            figure_warnings.append("Unverified junction requires manual review.")

    # Ground *labels* attached to wires are ground anchors too; ground-symbol
    # entities are already anchored through the ground detections above.
    port_ground_entities = []
    if isinstance(ports_result, dict):
        for entity in ports_result.get("grounds") or []:
            if not isinstance(entity, dict):
                continue
            if entity.get("anchor_kind") == "ground_symbol":
                continue
            if str(entity.get("net_name") or "0").lower() not in ("0", "gnd", "ground"):
                continue
            point = entity.get("point")
            if not (isinstance(point, (list, tuple)) and len(point) >= 2):
                continue
            try:
                confidence = float(entity.get("confidence", 0.0))
            except (TypeError, ValueError):
                confidence = 0.0
            if confidence < 0.6:
                figure_warnings.append(
                    f"Low-confidence ground label {entity.get('label')!r} was not used as an anchor."
                )
                continue
            ground_anchors.append(crop_point_to_page(point, transform))
            port_ground_entities.append(entity)

    # Resolve wires into nets using only verified junction proofs.
    page_px = max(
        (bbox[2] - bbox[0]) / max(width, 1),
        (bbox[3] - bbox[1]) / max(height, 1),
    )
    tolerance = max(0.75, min(3.5, page_px * 6.0))
    resolver, raw_net, conflicts = resolve_pin_nets(
        graph,
        mapped_segments,
        verified_junction_points,
        ground_anchors,
        tol=tolerance,
    )
    if conflicts:
        # Do not guess which disconnected wire belongs to an ambiguous pin:
        # leave that pin on its own open/unresolved net and record a warning.
        conflict_names = ", ".join(
            f"{item.get('component')}.{item.get('pin')}" for item in conflicts[:6]
        )
        for item in conflicts:
            component_id = item.get("component")
            pin_index = item.get("pin")
            for ci, component in enumerate(graph["components"]):
                if component["id"] != component_id:
                    continue
                if isinstance(pin_index, int) and 0 <= pin_index < len(component["pins"]):
                    pin_name = component["pins"][pin_index]["name"]
                    raw_net[(ci, pin_index)] = ("open", f"ambiguous_{component_id}_{pin_name}")
                break
        add_unknown(
            graph,
            "ambiguous_pin_junction",
            f"{len(conflicts)} pin(s) touch multiple disconnected wires without a verified junction; "
            "left unconnected instead of guessing"
            + (f": {conflict_names}." if conflict_names else "."),
            points=[item.get("point") for item in conflicts[:6] if item.get("point")],
        )
    preferred = {}
    ground_anchor_keys = set()
    for anchor in ground_anchors:
        for root in resolver.roots_at(anchor, tol=max(resolver.tol, tolerance)):
            key = ("wire", root)
            preferred[key] = "0"
            ground_anchor_keys.add(key)
    # ``assign_net_names`` sanitizes preferred names, so "0" must be passed
    # through the dedicated ground_roots channel; otherwise it becomes "n0".
    ground_roots = {key for key, name in preferred.items() if name == "0"}
    preferred_names = {key: name for key, name in preferred.items() if name != "0"}
    key_remap = {}
    alias_conflicts = []

    def attachment_keys(attachment):
        point = attachment.get("point")
        if not (isinstance(point, (list, tuple)) and len(point) >= 2):
            return set()
        page_pt = crop_point_to_page(point, transform)
        keys = set()
        for root in resolver.roots_at(page_pt, tol=max(resolver.tol, tolerance)):
            keys.add(("wire", root))
        for (ci, pi), key in raw_net.items():
            if key is None:
                continue
            pin_point = graph["components"][ci]["pins"][pi]["point"]
            if (
                math.hypot(pin_point[0] - page_pt[0], pin_point[1] - page_pt[1])
                <= max(tolerance * 1.5, 1.5)
            ):
                keys.add(key)
        return {
            key
            for key in keys
            if not (
                isinstance(key, tuple)
                and key
                and key[0] == "open"
                and str(key[1] if len(key) > 1 else "").startswith("ambiguous_")
            )
        }

    alias_groups = (
        list(ports_result.get("net_aliases") or [])
        if isinstance(ports_result, dict)
        else []
    )
    claimed_by = {}
    for group in alias_groups:
        if not isinstance(group, dict):
            continue
        net_name = str(group.get("net_name") or "").strip()
        kind = group.get("kind")
        merge = bool(group.get("merge", True))
        attachments = [item for item in (group.get("attachments") or []) if isinstance(item, dict)]
        att_keys = [(attachment, attachment_keys(attachment)) for attachment in attachments]
        if kind == "ground" and net_name.lower() == "0":
            for _attachment, keys in att_keys:
                for key in keys:
                    ground_roots.add(key)
                    ground_anchor_keys.add(key)
            continue
        if not net_name:
            continue
        if merge:
            all_keys = set()
            for _attachment, keys in att_keys:
                all_keys.update(keys)
            all_keys = {key for key in all_keys if key not in ground_roots}
            if not all_keys:
                continue
            if len(all_keys) == 1:
                key = next(iter(all_keys))
                if key in claimed_by and claimed_by[key] != net_name:
                    alias_conflicts.append(
                        {"net_name": net_name, "previous": claimed_by[key], "key": repr(key)}
                    )
                else:
                    claimed_by[key] = net_name
                    preferred_names[key] = net_name
            else:
                alias_key = ("alias", net_name.lower())
                for key in all_keys:
                    if key in claimed_by and claimed_by[key] != net_name:
                        alias_conflicts.append(
                            {"net_name": net_name, "previous": claimed_by[key], "key": repr(key)}
                        )
                        continue
                    claimed_by[key] = net_name
                    for (ci, pi), old_key in list(raw_net.items()):
                        if old_key == key:
                            raw_net[(ci, pi)] = alias_key
                    key_remap[key] = alias_key
                preferred_names[alias_key] = net_name
        else:
            used_keys = set()
            attachment_index = 0
            for attachment, keys in att_keys:
                fresh = sorted(
                    (key for key in keys if key not in ground_roots and key not in used_keys),
                    key=repr,
                )
                if not fresh:
                    continue
                for key in fresh:
                    used_keys.add(key)
                    suffix = f"_{attachment_index + 1}" if attachment_index > 0 else ""
                    preferred_names[key] = f"{net_name}{suffix}"
                    claimed_by[key] = net_name
                attachment_index += 1
    if alias_conflicts:
        unknown = {
            "kind": "ambiguous_net_label",
            "message": (
                f"{len(alias_conflicts)} geometric net(s) carry conflicting net/supply labels; "
                "first label kept, others require review."
            ),
            "points": [],
        }
        if unknown not in graph["unknowns"]:
            graph["unknowns"].append(unknown)
        figure_warnings.append(str(unknown["message"]))
    useful_names = assign_net_names(
        graph,
        raw_net,
        ground_roots=ground_roots,
        preferred_names=preferred_names,
        name_prefix="rn",
    )

    def resolve_net_at_crop(point):
        if not (isinstance(point, (list, tuple)) and len(point) >= 2):
            return None
        page_pt = crop_point_to_page(point, transform)
        roots = resolver.roots_at(page_pt, tol=max(resolver.tol, tolerance))
        for root in sorted(roots):
            old_key = ("wire", root)
            new_key = key_remap.get(old_key, old_key)
            if new_key in useful_names:
                return useful_names[new_key]
            if old_key in useful_names:
                return useful_names[old_key]
        best = None
        for (ci, pi), key in raw_net.items():
            pin_point = graph["components"][ci]["pins"][pi]["point"]
            distance = math.hypot(pin_point[0] - page_pt[0], pin_point[1] - page_pt[1])
            if distance > max(tolerance * 1.5, 1.5):
                continue
            new_key = key_remap.get(key, key)
            if new_key in useful_names:
                if best is None or distance < best[0]:
                    best = (distance, useful_names[new_key])
        return None if best is None else best[1]

    def _graph_port_metadata(entity):
        point = entity.get("point")
        page_point = crop_point_to_page(point, transform) if isinstance(point, (list, tuple)) and len(point) >= 2 else None
        return {
            "id": entity.get("id"),
            "kind": entity.get("kind"),
            "role": entity.get("role"),
            "label": entity.get("label"),
            "net_name": entity.get("net_name"),
            "polarity": entity.get("polarity"),
            "net": resolve_net_at_crop(point),
            "point": list(point) if isinstance(point, (list, tuple)) else None,
            "page_point": page_point,
            "anchor_kind": entity.get("anchor_kind"),
            "confidence": entity.get("confidence"),
            "evidence": list(entity.get("evidence") or []),
        }

    if isinstance(ports_result, dict):
        graph["ports"] = [
            _graph_port_metadata(entity)
            for entity in (ports_result.get("ports") or [])
            if isinstance(entity, dict)
        ]
        graph["supplies"] = [
            _graph_port_metadata(entity)
            for entity in (ports_result.get("supplies") or [])
            if isinstance(entity, dict)
        ]
        graph["ground_labels"] = [
            _graph_port_metadata(entity)
            for entity in (ports_result.get("grounds") or [])
            if isinstance(entity, dict) and entity.get("anchor_kind") != "ground_symbol"
        ]
        graph["net_aliases"] = [
            {
                "net_name": group.get("net_name"),
                "kind": group.get("kind"),
                "merge": bool(group.get("merge", True)),
                "merge_policy": group.get("merge_policy"),
                "labels": list(group.get("labels") or []),
                "confidence": group.get("confidence"),
                "attachment_count": len(group.get("attachments") or []),
                "net": resolve_net_at_crop(
                    (group.get("attachments") or [{}])[0].get("point")
                )
                if group.get("attachments")
                else None,
            }
            for group in alias_groups
            if isinstance(group, dict)
        ]
    else:
        graph["ports"] = []
        graph["supplies"] = []
        graph["ground_labels"] = []
        graph["net_aliases"] = []
    if alias_conflicts:
        graph["net_alias_conflicts"] = alias_conflicts
    ground_anchor_names = []
    for key in sorted(ground_anchor_keys, key=repr):
        new_key = key_remap.get(key, key)
        name = useful_names.get(new_key, useful_names.get(key))
        if name is not None:
            ground_anchor_names.append(name)
    expected_grounds = sum(
        1 for det in detections if isinstance(det, dict) and det.get("class") == "ground"
    ) + len(port_ground_entities)

    for (ci, pi), key in raw_net.items():
        if not (isinstance(key, tuple) and key and key[0] == "open"):
            continue
        if str(key[1] if len(key) > 1 else "").startswith("ambiguous_"):
            continue
        component = graph["components"][ci]
        pin = component["pins"][pi]
        add_unknown(
            graph,
            "unconnected_pin",
            f"{component['id']}.{pin['name']}: no verified wire contact found; pin left open.",
            component=component["id"],
            points=[pin["point"]],
        )
    graph["rows"] = graph_to_rows(graph)
    graph["arrows"] = []
    graph["figure_count_on_page"] = 1
    finalize_graph(graph, warnings=figure_warnings)
    issues = validate_graph(graph)
    graph["graph_issues"] = issues
    audit = audit_electrical_completeness(
        graph,
        schema_issues=issues,
        detections=detections,
        pin_result=pin_result,
        ports_result=ports_result,
        connectivity=connectivity,
        ground_expected=expected_grounds,
        ground_anchor_names=ground_anchor_names,
        trace=trace,
    )
    graph["electrical_audit"] = audit
    graph["electrically_complete"] = bool(audit["electrically_complete"])
    graph["auto_grade_ready"] = bool(audit["auto_grade_ready"])
    for finding in audit["findings"]:
        if finding.get("severity") not in ("blocker", "warning"):
            continue
        message = str(finding.get("message") or "")[:300]
        if message and message not in figure_warnings:
            figure_warnings.append(message)
        add_unknown(
            graph,
            str(finding.get("kind") or "electrical_audit"),
            message,
            component=finding.get("component"),
            points=finding.get("points"),
        )
    for message in [*audit.get("warnings", []), *audit.get("blockers", [])]:
        text = str(message)[:300]
        if text and text not in graph.get("warnings", []):
            graph["warnings"].append(text)
        if text and text not in figure_warnings:
            figure_warnings.append(text)

    complete = (
        bool(graph["components"])
        and not blockers
        and not missing_contact_ids
        and not issues
    )
    diagnostics = {
        "page": page,
        "figure": figure_index,
        "detections": len(detections),
        "symbols": [det["class"] for det in detections],
        "segments": len(trace["segments"]),
        "inferred_segments": len(trace.get("inferred_segments") or []),
        "junctions": len(trace["junctions"]),
        "verified_junctions": len(verified_junction_points),
        "contacts": len(trace["contacts"]),
        "components": len(graph["components"]),
        "nets": len(graph.get("nets", [])),
        "ports": len(graph.get("ports", [])),
        "supplies": len(graph.get("supplies", [])),
        "graph_issues": len(issues),
        "electrically_complete": bool(audit["electrically_complete"]),
        "auto_grade_ready": bool(audit["auto_grade_ready"]),
        "audit_counts": dict(audit.get("counts") or {}),
        "draft": bool(complete),
        "incomplete": not complete,
        "reason": "; ".join(dict.fromkeys(blockers)) or ("; ".join(issues[:2]) if issues else ""),
    }
    if complete:
        uncertainties = [
            "Raster draft from local SINA ONNX detections. Values, sources and probes are not read; verify every symbol, orientation and connection."
        ]
        uncertainties.extend(
            str(item.get("message"))[:300]
            for item in graph.get("unknowns", [])
            if item.get("kind") in ("missing_value", "uncertain_orientation")
        )
        uncertainties.extend(str(w)[:240] for w in figure_warnings[:6])
        uncertainties.extend(str(message)[:300] for message in audit.get("blockers", []))
        uncertainties.extend(str(message)[:300] for message in audit.get("warnings", []))
        draft = {
            "graph": graph,
            "netlist": "\n".join(graph["rows"]),
            "config": {
                "source": "?",
                "output": "?",
                "frequency": "?",
                "amplitude": "?",
            },
            "page": page,
            "figure": f"Raster figure {figure_index}",
            "title": f"Raster schematic · page {page} · figure {figure_index}",
            "uncertainties": list(dict.fromkeys(uncertainties)),
            "electrical_audit": audit,
            "electrically_complete": bool(audit["electrically_complete"]),
            "auto_grade_ready": bool(audit["auto_grade_ready"]),
        }
        return draft, None, diagnostics

    reason = diagnostics["reason"] or "incomplete raster figure"
    all_warnings = [
        *figure_warnings,
        *[f"Graph issue: {issue}" for issue in issues],
        *([f"Blocked: {', '.join(dict.fromkeys(blockers))}"] if blockers else []),
    ]
    record = _incomplete_record(
        page,
        figure_index,
        "incomplete",
        reason,
        all_warnings,
        detections,
        trace,
        transform,
        graph=graph,
        issues=issues,
    )
    return None, record, diagnostics


def _model_failure_record(page, figure_index, reason, transform=None):
    trace = _empty_trace(reason)
    crop = {}
    if transform:
        crop = {
            "crop_pixels": list(transform.get("crop_pixels", [])),
            "crop_size": list(transform.get("crop_size", [])),
            "working_size": list(transform.get("working_size", [])),
            "render_scale": list(transform.get("render_scale", [])),
            "detector_scale": list(transform.get("detector_scale", [])),
            "bbox_points": list(transform.get("bbox_points", [])),
        }
    return {
        "page": page,
        "figure": f"Raster figure {figure_index}",
        "title": f"Raster review · page {page} · figure {figure_index}",
        "staff_only": True,
        "review_only": True,
        "auto_grade": False,
        "draft_emitted": False,
        "status": "model_failed",
        "reason": reason,
        "warnings": [reason],
        "symbols": [],
        "wiring": trace,
        "crop": crop,
    }


def extract_raster(raw, number, *, model=None, page_text="", progress=None, geometry=None):
    """Process one page's unsupported image regions.

    Returns ``{"drafts", "incomplete", "diagnostics", "attempted", "warnings",
    "model_failed"}``.  It never calls the legacy detector and never downloads
    anything.
    """
    result = {
        "drafts": [],
        "incomplete": [],
        "diagnostics": [],
        "attempted": False,
        "warnings": [],
        "model_failed": False,
    }
    if model is None:
        model, model_warnings = configured_model()
        result["warnings"].extend(model_warnings)
        if model is None:
            return result
    model = Path(model)
    if model.suffix.lower() != ".onnx" or not model.is_file():
        result["warnings"].append("Raster model is unavailable; raster import skipped.")
        return result

    if geometry is None:
        try:
            geometry = extract_geometry(raw, number)
        except (ValueError, RuntimeError, OSError) as exc:
            result["warnings"].append(f"Could not extract raster geometry: {exc}")
            return result
    page_w, page_h = float(geometry.get("width") or 0), float(geometry.get("height") or 0)
    if page_w <= 0 or page_h <= 0:
        return result
    images = geometry.get("images") or []
    candidates = []
    seen_boxes = []
    for image in images:
        if not isinstance(image, dict):
            continue
        bbox = image.get("bbox")
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            result["warnings"].append("Ignored image region with malformed bbox.")
            continue
        try:
            coords = [float(v) for v in bbox]
        except (TypeError, ValueError):
            result["warnings"].append("Ignored image region with malformed bbox.")
            continue
        if not all(math.isfinite(v) for v in coords):
            result["warnings"].append("Ignored image region with non-finite bbox.")
            continue
        if coords[2] <= coords[0] or coords[3] <= coords[1]:
            result["warnings"].append("Ignored image region with empty bbox.")
            continue
        # Skip tiny decorative images; clamp all bounds to the page.
        x0, x1 = sorted((max(0.0, min(page_w, coords[0])), max(0.0, min(page_w, coords[2]))))
        y0, y1 = sorted((max(0.0, min(page_h, coords[1])), max(0.0, min(page_h, coords[3]))))
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        if any(
            abs(x0 - prev[0]) < 2
            and abs(y0 - prev[1]) < 2
            and abs(x1 - prev[2]) < 2
            and abs(y1 - prev[3]) < 2
            for prev in seen_boxes
        ):
            continue
        seen_boxes.append([x0, y0, x1, y1])
        candidates.append([x0, y0, x1, y1])
    if not candidates:
        return result
    if len(candidates) > MAX_REGIONS_PER_PAGE:
        result["warnings"].append(
            f"Only the first {MAX_REGIONS_PER_PAGE} image regions on page {number} are checked."
        )
        candidates = candidates[:MAX_REGIONS_PER_PAGE]
    try:
        rendered = assistant.render_page(raw, number, size=RENDER_SIZE)
    except (ValueError, RuntimeError, OSError) as exc:
        result["warnings"].append(f"Could not render page {number} for raster import: {exc}")
        return result
    if not isinstance(rendered, Image.Image):
        result["warnings"].append(f"Page {number} render returned no image.")
        return result
    rendered = rendered.convert("RGB")
    render_size = rendered.size
    if render_size[0] * render_size[1] > 4_000_000:
        result["warnings"].append("Rendered page was unusually large and was bounded.")
        ratio = math.sqrt(4_000_000 / (render_size[0] * render_size[1]))
        rendered = rendered.resize(
            (max(1, int(render_size[0] * ratio)), max(1, int(render_size[1] * ratio))),
            Image.Resampling.LANCZOS,
        )
        render_size = rendered.size

    figure_index = 0
    skipped_regions = []
    for bbox in candidates:
        if result["model_failed"]:
            break
        transform = make_transform(bbox, (page_w, page_h), render_size)
        if transform is None:
            continue
        ix0, iy0, ix1, iy1 = transform["crop_pixels"]
        crop_image = rendered.crop((ix0, iy0, ix1, iy1))
        crop_rgb = np.asarray(crop_image, dtype=np.uint8)
        evidence, metrics = diagram_evidence(crop_rgb)
        if not evidence:
            result["warnings"].append(
                f"Skipped image region on page {number} without diagram evidence."
            )
            skipped_regions.append(transform)
            continue
        result["attempted"] = True
        figure_index += 1
        crop_image, detector_scale = _fit_working_crop(crop_image)
        work_w, work_h = crop_image.size
        transform["working_size"] = [work_w, work_h]
        transform["detector_scale"] = [
            round(detector_scale[0], 6),
            round(detector_scale[1], 6),
        ]
        working_rgb = np.asarray(crop_image, dtype=np.uint8)
        if progress:
            try:
                progress(f"Raster symbols · page {number} · figure {figure_index}")
            except Exception:
                pass
        try:
            raw_detections = detector._sina_detect(crop_image, str(model))
        except Exception as exc:
            reason = (
                "Configured local SINA raster model failed "
                f"({type(exc).__name__}: {str(exc)[:140]}); no legacy fallback was used."
            )
            result["warnings"].append(reason)
            result["model_failed"] = True
            result["incomplete"].append(
                _model_failure_record(number, figure_index, reason, transform)
            )
            result["diagnostics"].append(
                {
                    "page": number,
                    "figure": figure_index,
                    "detections": 0,
                    "draft": False,
                    "incomplete": True,
                    "status": "model_failed",
                    "reason": reason,
                }
            )
            break
        detections, det_warnings = prepare_detections(raw_detections)
        if not detections:
            reason = "No symbols detected in the raster figure."
            trace = _empty_trace(reason)
            result["incomplete"].append(
                _incomplete_record(
                    number,
                    figure_index,
                    "no_detections",
                    reason,
                    [reason, *det_warnings],
                    [],
                    trace,
                    transform,
                )
            )
            result["diagnostics"].append(
                {
                    "page": number,
                    "figure": figure_index,
                    "detections": 0,
                    "draft": False,
                    "incomplete": True,
                    "status": "no_detections",
                    "reason": reason,
                }
            )
            continue
        trace_input = [
            {key: det[key] for key in ("id", "class", "box", "score")}
            for det in detections
        ]
        raw_trace = _call_trace_wires(working_rgb, trace_input)
        trace = sanitize_trace(raw_trace, work_w, work_h, detections)
        pin_result = _call_recognize_pins(working_rgb, trace_input)
        ports_result = _call_recognize_ports(
            working_rgb,
            trace_input,
            pin_result=pin_result,
            trace=trace,
            geometry=geometry,
            transform=transform,
            page_text=page_text,
        )
        try:
            connectivity = reconstruct_connectivity(
                working_rgb,
                trace_input,
                pin_result,
                trace,
                ports_result=ports_result,
            )
        except Exception as exc:
            connectivity = {
                "warnings": [
                    f"Connectivity reconstruction failed: {type(exc).__name__}: {exc}"
                ],
                "trace": trace,
                "inferred_segments": [],
                "ambiguities": [],
                "diagnostics": {},
            }
        trace_for_build = (
            connectivity.get("trace", trace) if isinstance(connectivity, dict) else trace
        )
        draft, incomplete, diagnostics = _build_figure(
            number,
            figure_index,
            detections,
            trace_for_build,
            transform,
            list(det_warnings),
            pin_result=pin_result,
            ports_result=ports_result,
            connectivity=connectivity,
        )
        if draft is not None:
            result["drafts"].append(draft)
        if incomplete is not None:
            result["incomplete"].append(incomplete)
        result["diagnostics"].append(diagnostics)
    if figure_index == 0 and skipped_regions and not result["diagnostics"]:
        reason = "Image region lacks orthogonal diagram evidence; it was not sent to the symbol detector."
        transform = skipped_regions[0]
        result["attempted"] = True
        result["incomplete"].append(
            _incomplete_record(
                number,
                1,
                "no_diagram_evidence",
                reason,
                [reason],
                [],
                _empty_trace(reason),
                transform,
            )
        )
        result["diagnostics"].append(
            {
                "page": number,
                "figure": 1,
                "detections": 0,
                "draft": False,
                "incomplete": True,
                "status": "no_diagram_evidence",
                "reason": reason,
            }
        )
    return result


def process_raster_pages(
    raw,
    pages,
    *,
    model_path,
    progress=None,
    max_total=MAX_REGIONS_TOTAL,
    geometry_for=None,
    skip_pages=(),
):
    """Run bounded raster extraction over pages that still need support."""
    output = {
        "drafts": [],
        "incomplete": [],
        "diagnostics": [],
        "attempted_pages": set(),
        "warnings": [],
        "model_failed": False,
        "regions_used": 0,
    }
    if model_path is None:
        return output
    skipped = {int(p) for p in skip_pages if isinstance(p, int)}
    for number, text in enumerate(pages, 1):
        if number in skipped:
            continue
        if output["regions_used"] >= max_total or output["model_failed"]:
            break
        geometry = geometry_for(number) if geometry_for else None
        page_result = extract_raster(
            raw,
            number,
            model=model_path,
            page_text=text,
            progress=progress,
            geometry=geometry,
        )
        output["warnings"].extend(page_result["warnings"])
        if page_result["diagnostics"] or page_result["attempted"]:
            output["attempted_pages"].add(number)
        for diag in page_result["diagnostics"]:
            output["diagnostics"].append(diag)
            output["regions_used"] += 1
            if output["regions_used"] >= max_total:
                output["warnings"].append(
                    f"Raster processing stopped after {max_total} figure region(s)."
                )
                break
        output["drafts"].extend(page_result["drafts"])
        output["incomplete"].extend(page_result["incomplete"])
        if page_result["model_failed"]:
            output["model_failed"] = True
            break
    return output

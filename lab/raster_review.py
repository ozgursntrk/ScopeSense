"""Persistent teacher-owned raster review drafts, validation, revisions and approval.

This module consumes the existing incomplete_figures payload contract without
modifying the raster importer. Original detected graphs are kept immutable and
separate from the instructor's edited graph.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from copy import deepcopy

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from . import spice
from .models import RasterReviewDraft, RasterReviewRevision

STATUS_VALUES = [
    RasterReviewDraft.STATUS_INCOMPLETE,
    RasterReviewDraft.STATUS_EDITING,
    RasterReviewDraft.STATUS_VALIDATION_REQUIRED,
    RasterReviewDraft.STATUS_READY_FOR_REVIEW,
    RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED,
]

KIND_INFO = {
    "R": {"label": "Resistor", "pins": ["Terminal A", "Terminal B"]},
    "C": {"label": "Capacitor", "pins": ["Plate A", "Plate B"]},
    "L": {"label": "Inductor", "pins": ["Terminal A", "Terminal B"]},
    "D": {"label": "Diode", "pins": ["Anode", "Cathode"]},
    "V": {"label": "Voltage source", "pins": ["Positive (+)", "Negative (-)"]},
    "I": {"label": "Current source", "pins": ["Source", "Return"]},
    "Q": {"label": "Bipolar transistor", "pins": ["Collector", "Base", "Emitter"]},
    "M": {"label": "MOSFET", "pins": ["Drain", "Gate", "Source", "Body"]},
    "E": {
        "label": "Op-amp / controlled source",
        "pins": ["Output", "Reference", "Non-inverting (+)", "Inverting (-)"],
    },
}

KIND_TO_CLASS = {
    "R": "resistor",
    "C": "capacitor",
    "L": "inductor",
    "D": "diode",
    "V": "voltage_source",
    "I": "current_source",
    "Q": "bjt",
    "M": "mosfet",
    "E": "op-amp",
}

CLASS_TO_KIND = {
    "resistor": "R",
    "capacitor": "C",
    "capacitance": "C",
    "inductor": "L",
    "diode": "D",
    "bjt": "Q",
    "transistor": "Q",
    "npn": "Q",
    "pnp": "Q",
    "mosfet": "M",
    "fet": "M",
    "voltage_source": "V",
    "source": "V",
    "current_source": "I",
    "opamp": "E",
    "op-amp": "E",
    "controlled_source": "E",
    "ground": "G",
}

VALID_KINDS = tuple(KIND_INFO)

MAX_GRAPH_BYTES = 500_000
MAX_FIGURE_BYTES = 1_500_000
MAX_COMPONENTS = 45
MAX_PINS = 8
NET_RE = re.compile(r"^[A-Za-z0-9_]{1,20}$")
COMPONENT_ID_RE = re.compile(r"^[RCLVIDQME][A-Z0-9_]{1,18}$")
FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")

DISCLAIMER = (
    "Simulation success does not verify electrical correctness by itself; "
    "the instructor must review the corrected graph and explicitly approve it."
)


class DraftConflict(Exception):
    """The client tried to save against a stale revision."""

    def __init__(self, draft):
        super().__init__(
            "This draft changed since it was opened. Reload the latest revision "
            "before saving; your local edits were not overwritten."
        )
        self.draft = draft


class DraftStateError(Exception):
    """The requested workflow transition is not allowed in the current state."""


def canonical_json(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def digest_json(value):
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def fingerprint_bytes(raw):
    if not isinstance(raw, (bytes, bytearray)):
        raise ValueError("Select a PDF file to fingerprint.")
    return hashlib.sha256(bytes(raw)).hexdigest()


def json_copy(value, *, label="Payload"):
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError) as ex:
        raise ValueError(f"{label} must contain valid JSON data.") from ex


def text_value(value, limit):
    return str(value if value is not None else "").strip()[:limit]


def finite_or_none(value):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def normalize_source_fingerprint(value):
    fp = str(value or "").strip().lower()
    if not FINGERPRINT_RE.match(fp):
        raise ValueError("source_fingerprint must be a 64-character lowercase SHA-256 hex digest.")
    return fp


def normalize_kind(kind, class_name=""):
    key = str(kind or "").strip().upper()[:1]
    if key in KIND_INFO:
        return key
    cls = str(class_name or "").strip().lower().replace(" ", "_")
    if cls == "ground":
        return "G"
    return CLASS_TO_KIND.get(cls, "R")


def normalize_page(value):
    try:
        page = int(value)
    except (TypeError, ValueError) as ex:
        raise ValueError("Source page must be a positive integer.") from ex
    if isinstance(value, bool) or not 1 <= page <= 500:
        raise ValueError("Source page must be between 1 and 500.")
    return page


def normalize_figure_payload(raw):
    if not isinstance(raw, dict):
        raise ValueError("An incomplete figure payload object is required.")
    figure = json_copy(raw, label="Figure payload")
    if len(canonical_json(figure)) > MAX_FIGURE_BYTES:
        raise ValueError("This figure payload is too large to store.")
    return figure


def build_figure_identity(figure, provided=""):
    explicit = text_value(provided, 200)
    if explicit:
        return explicit
    graph = figure.get("graph") if isinstance(figure.get("graph"), dict) else {}
    graph_figure = graph.get("figure") if isinstance(graph.get("figure"), dict) else {}
    crop = figure.get("crop") if isinstance(figure.get("crop"), dict) else {}
    symbols = []
    for symbol in figure.get("symbols") or []:
        if isinstance(symbol, dict) and symbol.get("id"):
            symbols.append(
                [
                    str(symbol.get("id")),
                    symbol.get("class"),
                    symbol.get("box"),
                    symbol.get("page_bbox"),
                ]
            )
    parts = {
        "page": figure.get("page"),
        "figure": figure.get("figure"),
        "title": figure.get("title"),
        "graph_figure_id": graph_figure.get("id"),
        "graph_figure_bbox": graph_figure.get("bbox"),
        "crop_pixels": crop.get("crop_pixels"),
        "bbox_points": crop.get("bbox_points"),
        "symbols": symbols,
    }
    return "fig-" + digest_json(parts)[:32]


def expected_pin_labels(kind):
    return list((KIND_INFO.get(kind) or {}).get("pins") or [])


def original_component_metadata(figure):
    """Map detected component IDs to their original flags and uncertainty needs."""
    graph = figure.get("graph") if isinstance(figure.get("graph"), dict) else {}
    components = [
        comp
        for comp in (graph.get("components") or [])
        if isinstance(comp, dict) and comp.get("id")
    ]
    ids = []
    symbols = [
        sym for sym in (figure.get("symbols") or []) if isinstance(sym, dict) and sym.get("id")
    ]
    for sym in symbols:
        ids.append(str(sym.get("id")))
    for comp in components:
        ident = str(comp.get("id"))
        if ident not in ids:
            ids.append(ident)
    meta = {}
    for comp in components:
        ident = str(comp.get("id"))
        if str(comp.get("kind") or "").upper() == "G":
            continue
        flags = {
            "orientation": bool(comp.get("orientation_uncertain")),
            "pin_order": bool(comp.get("pin_order_uncertain")),
            "polarity": bool(comp.get("polarity_uncertain")),
        }
        meta[ident.upper()] = {
            "id": ident,
            "kind": normalize_kind(comp.get("kind"), comp.get("type")),
            "flags": flags,
            "required": dict(flags),
            "unknown_kinds": [],
        }
    # Symbols without a matching graph component still count as detected parts.
    for sym in symbols:
        ident = str(sym.get("id"))
        cls = str(sym.get("class") or "").lower()
        if cls == "ground" or ident.upper() in meta:
            continue
        meta[ident.upper()] = {
            "id": ident,
            "kind": normalize_kind("", cls),
            "flags": {"orientation": False, "pin_order": False, "polarity": False},
            "required": {"orientation": False, "pin_order": False, "polarity": False},
            "unknown_kinds": [],
        }

    ground_required = False
    junction_required = False
    generic_required = False
    graph_issues = figure.get("graph_issues")
    if not isinstance(graph_issues, list):
        graph_issues = graph.get("graph_issues") if isinstance(graph.get("graph_issues"), list) else []
    unknowns = graph.get("unknowns") if isinstance(graph.get("unknowns"), list) else []
    covered_kinds = {
        "missing_contact",
        "missing_value",
        "unsupported_active_symbol",
        "uncertain_orientation",
        "ground_contact",
        "ambiguous_pin_junction",
    }
    for unknown in unknowns:
        if not isinstance(unknown, dict):
            continue
        kind = str(unknown.get("kind") or "unknown")
        message = str(unknown.get("message") or "")
        component = str(unknown.get("component") or "").strip()
        if not component:
            for ident in ids:
                escaped = re.escape(ident)
                if re.search(rf"(^|[^A-Za-z0-9_]){escaped}([^A-Za-z0-9_]|$)", message):
                    component = ident
                    break
        if kind == "ground_contact":
            ground_required = True
            continue
        if kind == "ambiguous_pin_junction":
            junction_required = True
            continue
        if kind not in covered_kinds:
            generic_required = True
        if component and component.upper() in meta:
            entry = meta[component.upper()]
            entry["unknown_kinds"].append(kind)
            if kind == "unsupported_active_symbol":
                entry["required"]["orientation"] = True
                entry["required"]["pin_order"] = True
                entry["required"]["polarity"] = True
            elif kind == "uncertain_orientation":
                entry["required"]["orientation"] = True
                entry["required"]["pin_order"] = True
    # Ground symbols with reliability warnings require explicit ground confirmation.
    for sym in symbols:
        if str(sym.get("class") or "").lower() == "ground":
            if any(
                isinstance(u, dict)
                and str(u.get("kind") or "") == "ground_contact"
                and str(sym.get("id") or "") in str(u.get("message") or "")
                for u in unknowns
            ):
                ground_required = True
    # If graph issues explicitly report missing contacts on a ground symbol, require review too.
    for issue in graph_issues:
        if isinstance(issue, str) and "ground" in issue.lower() and "contact" in issue.lower():
            ground_required = True
    return {
        "components": meta,
        "ground_required": ground_required,
        "junction_required": junction_required,
        "generic_required": generic_required,
    }


def default_edited_graph(figure):
    """Build the unedited correction graph from the detected figure payload."""
    graph = figure.get("graph") if isinstance(figure.get("graph"), dict) else {}
    graph_components = {
        str(comp.get("id")).upper(): comp
        for comp in (graph.get("components") or [])
        if isinstance(comp, dict) and comp.get("id")
    }
    entries = []
    seen = set()
    for symbol in figure.get("symbols") or []:
        if not isinstance(symbol, dict) or not symbol.get("id"):
            continue
        ident = str(symbol.get("id"))
        key = ident.upper()
        if key in seen:
            continue
        cls = str(symbol.get("class") or "").lower()
        comp = graph_components.get(key)
        if cls == "ground" or (comp and str(comp.get("kind") or "").upper() == "G"):
            seen.add(key)
            continue
        seen.add(key)
        entries.append((ident, symbol, comp))
    for comp in graph.get("components") or []:
        if not isinstance(comp, dict) or not comp.get("id"):
            continue
        ident = str(comp.get("id"))
        key = ident.upper()
        if key in seen or str(comp.get("kind") or "").upper() == "G":
            continue
        seen.add(key)
        entries.append((ident, None, comp))

    components = []
    used_nets = []
    for index, (ident, symbol, comp) in enumerate(entries):
        detected_class = str(
            (symbol or {}).get("class") or (comp or {}).get("type") or ""
        ).strip()
        kind = normalize_kind((comp or {}).get("kind"), detected_class)
        labels = expected_pin_labels(kind)
        detected_pins = []
        if comp and isinstance(comp.get("pins"), list):
            detected_pins = [pin for pin in comp["pins"] if isinstance(pin, dict)]
        pins = []
        for pin_index, label in enumerate(labels):
            pin = detected_pins[pin_index] if pin_index < len(detected_pins) else None
            raw_net = text_value((pin or {}).get("net"), 40)
            if raw_net.lower() in ("gnd", "ground"):
                raw_net = "0"
            if raw_net and raw_net != "0" and raw_net not in used_nets:
                used_nets.append(raw_net)
            point = (pin or {}).get("point")
            pins.append(
                {
                    "label": label,
                    "net": raw_net,
                    "detected": bool(pin),
                    "point": point if isinstance(point, list) else None,
                    "side": "",
                    "contact_confidence": None,
                }
            )
        raw_value = text_value((comp or {}).get("value"), 40) or "?"
        components.append(
            {
                "original_id": ident,
                "symbol_index": index,
                "added": False,
                "id": ident.upper(),
                "kind": kind,
                "type": detected_class or KIND_TO_CLASS.get(kind, ""),
                "value": raw_value,
                "pins": pins,
                "confirmations": {
                    "orientation": False,
                    "pin_order": False,
                    "polarity": False,
                },
            }
        )
    sources = [comp["id"] for comp in components if comp["kind"] == "V"]
    return normalize_edited_graph(
        {
            "components": components,
            "checkConfig": {
                "source": sources[0] if sources else "",
                "output": used_nets[0] if used_nets else "",
                "frequency": "1000",
                "amplitude": "1",
                "waveform": "sine",
            },
            "confirmations": {"ground": False, "junction": False, "reviewed": False},
            "notes": "",
        },
        figure,
    )


def normalize_edited_graph(raw, figure=None):
    """Validate and sanitize an edited graph while keeping it separate from the original."""
    if raw is None:
        if figure is None:
            raise ValueError("An edited graph object is required.")
        return default_edited_graph(figure)
    if not isinstance(raw, dict):
        raise ValueError("edited_graph must be an object.")
    try:
        raw_size = len(canonical_json(raw))
    except (TypeError, ValueError) as ex:
        raise ValueError("edited_graph must contain valid JSON data.") from ex
    if raw_size > MAX_GRAPH_BYTES:
        raise ValueError("This edited graph is too large to store.")
    raw_components = raw.get("components")
    if not isinstance(raw_components, list):
        raise ValueError("edited_graph.components must be a list.")
    if len(raw_components) > 80:
        raise ValueError("edited_graph has too many components.")
    components = []
    for index, item in enumerate(raw_components):
        if not isinstance(item, dict):
            raise ValueError(f"Component {index + 1} must be an object.")
        original_id_raw = item.get("original_id")
        original_id = text_value(original_id_raw, 20).upper() or None
        added = bool(item.get("added")) or original_id is None
        kind = text_value(item.get("kind"), 1).upper()
        ident = text_value(item.get("id"), 20).upper()
        pins_raw = item.get("pins")
        if not isinstance(pins_raw, list):
            pins_raw = []
        pins = []
        for pin in pins_raw[:MAX_PINS + 2]:
            if not isinstance(pin, dict):
                continue
            net = text_value(pin.get("net"), 40)
            if net.lower() in ("gnd", "ground"):
                net = "0"
            point = pin.get("point")
            pin_point = None
            if isinstance(point, list) and len(point) >= 2:
                px, py = finite_or_none(point[0]), finite_or_none(point[1])
                if px is not None and py is not None:
                    pin_point = [px, py]
            pins.append(
                {
                    "label": text_value(pin.get("label"), 60),
                    "net": net,
                    "detected": bool(pin.get("detected")),
                    "point": pin_point,
                    "side": text_value(pin.get("side"), 20),
                    "contact_confidence": finite_or_none(pin.get("contact_confidence")),
                }
            )
        confirmations_raw = item.get("confirmations")
        if not isinstance(confirmations_raw, dict):
            confirmations_raw = {}
        confirmations = {
            key: bool(confirmations_raw.get(key))
            for key in ("orientation", "pin_order", "polarity")
        }
        symbol_index = item.get("symbol_index")
        if isinstance(symbol_index, bool) or not isinstance(symbol_index, int):
            symbol_index = None
        synthetic_box = item.get("synthetic_box")
        clean_box = None
        if isinstance(synthetic_box, list) and len(synthetic_box) >= 4:
            values = [finite_or_none(v) for v in synthetic_box[:4]]
            if all(v is not None for v in values):
                clean_box = values
        components.append(
            {
                "original_id": original_id,
                "symbol_index": symbol_index,
                "added": added,
                "id": ident,
                "kind": kind,
                "type": text_value(item.get("type"), 40),
                "value": text_value(item.get("value"), 40) or "?",
                "pins": pins,
                "confirmations": confirmations,
                "synthetic_box": clean_box,
            }
        )
    config_raw = raw.get("checkConfig") if isinstance(raw.get("checkConfig"), dict) else {}
    if not config_raw and isinstance(raw.get("config"), dict):
        config_raw = raw["config"]
    check_config = {}
    for key, default in (
        ("source", ""),
        ("output", ""),
        ("frequency", "1000"),
        ("amplitude", "1"),
        ("waveform", "sine"),
    ):
        value = config_raw.get(key, default)
        check_config[key] = text_value(value, 40) if value not in (None, "") else default
    confirmations_raw = raw.get("confirmations")
    if not isinstance(confirmations_raw, dict):
        confirmations_raw = {}
    confirmations = {
        key: bool(confirmations_raw.get(key))
        for key in ("ground", "junction", "reviewed")
    }
    graph = {
        "schema": "scopesense.raster_edit/1",
        "components": components,
        "checkConfig": check_config,
        "confirmations": confirmations,
        "notes": text_value(raw.get("notes"), 2000),
    }
    if len(canonical_json(graph)) > MAX_GRAPH_BYTES:
        raise ValueError("This edited graph is too large to store.")
    return graph


def graph_semantic_signature(graph):
    components = []
    for comp in graph.get("components") or []:
        components.append(
            {
                "original_id": comp.get("original_id"),
                "added": bool(comp.get("added")),
                "id": comp.get("id"),
                "kind": comp.get("kind"),
                "value": comp.get("value"),
                "pins": [(pin.get("label"), pin.get("net")) for pin in comp.get("pins") or []],
                "confirmations": {
                    k: bool((comp.get("confirmations") or {}).get(k))
                    for k in ("orientation", "pin_order", "polarity")
                },
            }
        )
    components.sort(key=lambda c: (str(c.get("original_id") or ""), str(c.get("id") or "")))
    config = graph.get("checkConfig") or {}
    confirmations = graph.get("confirmations") or {}
    return canonical_json(
        {
            "components": components,
            "checkConfig": {
                k: str(config.get(k, "")).strip()
                for k in ("source", "output", "frequency", "amplitude", "waveform")
            },
            "confirmations": {
                k: bool(confirmations.get(k)) for k in ("ground", "junction", "reviewed")
            },
            "notes": str(graph.get("notes") or ""),
        }
    )


def _error(code, message, **extra):
    item = {"code": code, "message": message}
    for key, value in extra.items():
        if value is not None:
            item[key] = value
    return item


def validate_edited_graph(original_figure, edited_graph, *, simulate=True):
    """Run mandatory backend graph/config/electrical validation and local simulation."""
    figure = normalize_figure_payload(original_figure)
    graph = normalize_edited_graph(edited_graph, figure)
    original = original_component_metadata(figure)
    meta_by_id = original["components"]
    errors = []
    warnings = []
    checks = {
        "components": 0,
        "pins_assigned": 0,
        "pins_expected": 0,
        "confirmations_complete": True,
        "simulation_ran": False,
        "simulation_ok": False,
    }
    components = graph.get("components") or []
    checks["components"] = len(components)
    if not components:
        errors.append(_error("no_components", "Add or keep at least one component in the corrected graph."))
    if len(components) > MAX_COMPONENTS:
        errors.append(
            _error(
                "too_many_components",
                f"SPICE decks support at most {MAX_COMPONENTS} components.",
            )
        )
    seen_ids = set()
    seen_originals = set()
    rows = []
    all_nodes = set()
    voltage_sources = []
    for comp in components:
        ident = str(comp.get("id") or "")
        kind = str(comp.get("kind") or "")
        original_id = comp.get("original_id")
        if kind not in KIND_INFO:
            errors.append(
                _error(
                    "invalid_component",
                    f"{ident or 'Component'}: choose a supported type (R, C, L, D, V, I, Q, M or E).",
                    component=ident or None,
                )
            )
        if not COMPONENT_ID_RE.match(ident):
            errors.append(
                _error(
                    "invalid_component",
                    f"{ident or 'Component'}: use a valid SPICE ID (letter R/C/L/V/I/D/Q/M/E plus 1-18 letters or digits).",
                    component=ident or None,
                )
            )
        elif kind and ident[0] != kind:
            errors.append(
                _error(
                    "invalid_component",
                    f"{ident}: the component ID must start with {kind} for its selected type.",
                    component=ident,
                )
            )
        if ident in seen_ids:
            errors.append(_error("duplicate_component", f"{ident}: duplicate component ID.", component=ident))
        seen_ids.add(ident)
        meta = None
        if original_id:
            if original_id not in meta_by_id:
                errors.append(
                    _error(
                        "invalid_component",
                        f"{ident}: original component {original_id} was not detected in this figure.",
                        component=ident,
                    )
                )
            elif original_id in seen_originals:
                errors.append(
                    _error(
                        "duplicate_component",
                        f"{original_id}: mapped to more than one edited component.",
                        component=ident,
                    )
                )
            else:
                meta = meta_by_id[original_id]
            seen_originals.add(original_id)
        if kind not in KIND_INFO:
            continue
        expected_labels = expected_pin_labels(kind)
        checks["pins_expected"] += len(expected_labels)
        pins = comp.get("pins") or []
        if len(pins) > len(expected_labels):
            errors.append(
                _error(
                    "invalid_connection",
                    f"{ident}: expected {len(expected_labels)} pin(s), found {len(pins)}.",
                    component=ident,
                )
            )
        nodes = []
        for pin_index, label in enumerate(expected_labels):
            pin = pins[pin_index] if pin_index < len(pins) else None
            net = str((pin or {}).get("net") or "").strip()
            if net.lower() in ("gnd", "ground"):
                net = "0"
            if not net:
                errors.append(
                    _error(
                        "missing_pin",
                        f"{ident} {label}: missing pin or unassigned net.",
                        component=ident,
                        pin=label,
                    )
                )
                nodes.append("?")
                continue
            if not NET_RE.match(net):
                errors.append(
                    _error(
                        "invalid_connection",
                        f"{ident} {label}: invalid net name '{net}' (use 1-20 letters, digits or underscores).",
                        component=ident,
                        pin=label,
                    )
                )
                nodes.append("?")
                continue
            checks["pins_assigned"] += 1
            all_nodes.add(net.lower())
            nodes.append(net)
        value = str(comp.get("value") or "").strip()
        if not value or value == "?":
            errors.append(
                _error(
                    "missing_value",
                    f"{ident}: enter a value{'' if kind in 'RCLVIE' else ' or supported model'}.",
                    component=ident,
                )
            )
        else:
            if kind in "DQM":
                if not spice.resolve_model(kind, value):
                    supported = ", ".join(
                        k for k in spice.MODELS if k.startswith(kind)
                    )
                    errors.append(
                        _error(
                            "invalid_model",
                            f"{ident}: use a supported model ({supported}).",
                            component=ident,
                        )
                    )
            else:
                try:
                    number = spice.scalar(value)
                    if not math.isfinite(number):
                        raise ValueError("not finite")
                    if kind in "RCL" and ((kind == "R" and number < 0) or (kind in "LC" and number <= 0)):
                        raise ValueError("out of range")
                except (TypeError, ValueError):
                    errors.append(
                        _error(
                            "invalid_value",
                            f"{ident}: enter a valid SPICE numeric value.",
                            component=ident,
                        )
                    )
        if kind == "V":
            voltage_sources.append(ident.upper())
        if meta:
            required = meta.get("required") or {}
            comp_conf = comp.get("confirmations") or {}
            missing_flags = [flag for flag in ("orientation", "pin_order", "polarity") if required.get(flag) and not comp_conf.get(flag)]
            if missing_flags:
                checks["confirmations_complete"] = False
                errors.append(
                    _error(
                        "ambiguous_pin",
                        f"{ident}: confirm {', '.join(missing_flags)} against the handout before approval.",
                        component=ident,
                    )
                )
        rows.append(f"{ident or '?'} {' '.join(nodes) if nodes else '?'} {value or '?'}")

    if original["ground_required"] and not (graph.get("confirmations") or {}).get("ground"):
        checks["confirmations_complete"] = False
        errors.append(
            _error(
                "ambiguous_ground",
                "Ground symbol contacts were not reliable in the raster pass; confirm ground connections against the handout.",
            )
        )
    if original["junction_required"] and not (graph.get("confirmations") or {}).get("junction"):
        checks["confirmations_complete"] = False
        errors.append(
            _error(
                "ambiguous_junction",
                "A pin touches multiple disconnected wires; confirm the junction/pin assignment against the handout.",
            )
        )
    if original["generic_required"] and not (graph.get("confirmations") or {}).get("reviewed"):
        checks["confirmations_complete"] = False
        errors.append(
            _error(
                "missing_confirmation",
                "Review and confirm the remaining detection notes against the handout.",
            )
        )

    if "0" not in all_nodes:
        errors.append(
            _error(
                "no_ground",
                "Connect at least one pin to ground node 0 before validation.",
            )
        )
    config_raw = graph.get("checkConfig") or {}
    source = str(config_raw.get("source") or "").strip().upper()
    output = str(config_raw.get("output") or "").strip().lower()
    if not source:
        errors.append(_error("missing_source", "Choose a voltage source component for validation."))
    elif source not in voltage_sources:
        errors.append(
            _error(
                "missing_source",
                f"Drive source {source} is not a voltage-source component in this draft.",
            )
        )
    if not output:
        errors.append(_error("invalid_output", "Choose an output node for validation."))
    elif output == "0" or output not in all_nodes:
        errors.append(
            _error(
                "invalid_output",
                f"Output node {output} is not connected in this draft.",
            )
        )
    frequency = finite_or_none(config_raw.get("frequency"))
    if frequency is None or frequency <= 0:
        errors.append(
            _error("invalid_config", "Drive frequency must be a positive number in Hz.")
        )
        frequency = 1000.0
    amplitude = finite_or_none(config_raw.get("amplitude"))
    if amplitude is None or amplitude < 0:
        errors.append(
            _error("invalid_config", "Peak amplitude must be zero or a positive number in volts.")
        )
        amplitude = 0.0
    waveform = str(config_raw.get("waveform") or "sine").strip().lower()
    if waveform not in ("sine", "triangle", "square"):
        errors.append(_error("invalid_config", "Waveform must be sine, triangle or square."))
        waveform = "sine"
    config = {
        "source": source or "V1",
        "output": output or "out",
        "frequency": frequency,
        "amplitude": amplitude,
        "waveform": waveform,
    }
    netlist = "\n".join(rows)
    simulation_summary = None
    if not errors:
        try:
            spice.parse(netlist)
        except ValueError as ex:
            errors.append(_error("invalid_netlist", f"SPICE rejected the corrected netlist: {str(ex)[:250]}"))
    if not errors and simulate:
        checks["simulation_ran"] = True
        try:
            sim = spice.SpiceRunner().run(netlist, config)
            checks["simulation_ok"] = True
            simulation_summary = {
                key: sim.get(key)
                for key in ("dc", "vpp", "gain", "phase", "frequency", "settled")
                if key in sim
            }
            ee = sim.get("ee") if isinstance(sim.get("ee"), dict) else {}
            for note in ee.get("notes") or []:
                if str(note).strip():
                    warnings.append(str(note)[:300])
        except (ValueError, TypeError, KeyError, IndexError, OverflowError, OSError) as ex:
            errors.append(
                _error(
                    "simulation_failed",
                    f"Backend simulation failed: {str(ex)[:280]}",
                )
            )
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "netlist": netlist,
        "config": config,
        "simulation_summary": simulation_summary,
        "checks": checks,
        "graph_digest": digest_json(graph),
        "disclaimer": DISCLAIMER,
        "validated_at": timezone.now().isoformat(),
    }


def _original_issues(figure):
    graph = figure.get("graph") if isinstance(figure.get("graph"), dict) else {}
    unknowns = graph.get("unknowns") if isinstance(graph.get("unknowns"), list) else []
    ids = []
    for sym in figure.get("symbols") or []:
        if isinstance(sym, dict) and sym.get("id"):
            ids.append(str(sym["id"]))
    for comp in graph.get("components") or []:
        if isinstance(comp, dict) and comp.get("id") and str(comp["id"]) not in ids:
            ids.append(str(comp["id"]))
    issues = []
    for index, unknown in enumerate(unknowns):
        if not isinstance(unknown, dict) or not unknown.get("message"):
            continue
        kind = str(unknown.get("kind") or "unknown")
        message = str(unknown.get("message"))
        component = str(unknown.get("component") or "").strip()
        if not component:
            for ident in ids:
                escaped = re.escape(ident)
                if re.search(rf"(^|[^A-Za-z0-9_]){escaped}([^A-Za-z0-9_]|$)", message):
                    component = ident
                    break
        issues.append(
            {
                "key": f"{kind}:{component}:{index}",
                "kind": kind,
                "message": message,
                "component": component,
            }
        )
    return issues


def _component_pin_nets(component):
    return [
        {
            "label": str((pin or {}).get("label") or f"Pin {index + 1}"),
            "net": str((pin or {}).get("net") or "").strip(),
        }
        for index, pin in enumerate(component.get("pins") or [])
    ]


def _all_pins_assigned(component, expected_count):
    pins = component.get("pins") or []
    if len(pins) < expected_count:
        return False
    return all(str(pin.get("net") or "").strip() for pin in pins[:expected_count])


def build_diff(original_figure, edited_graph, validation=None):
    """Compare the immutable detected graph with the current edited graph."""
    figure = normalize_figure_payload(original_figure)
    original = default_edited_graph(figure)
    edited = normalize_edited_graph(edited_graph, figure)
    meta = original_component_metadata(figure)
    orig_by = {comp["original_id"]: comp for comp in original["components"]}
    edit_by = {}
    added = []
    for comp in edited["components"]:
        oid = comp.get("original_id")
        if not oid or oid not in orig_by:
            added.append(
                {
                    "id": comp.get("id"),
                    "kind": comp.get("kind"),
                    "value": comp.get("value"),
                    "pins": _component_pin_nets(comp),
                }
            )
        else:
            edit_by[oid] = comp
    deleted = [
        {"id": comp["id"], "kind": comp["kind"], "value": comp["value"]}
        for oid, comp in orig_by.items()
        if oid not in edit_by
    ]
    changed_values = []
    changed_pins = []
    changed_types = []
    for oid, orig_comp in orig_by.items():
        new_comp = edit_by.get(oid)
        if not new_comp:
            continue
        if str(orig_comp.get("value")) != str(new_comp.get("value")):
            changed_values.append(
                {
                    "component": oid,
                    "from": orig_comp.get("value"),
                    "to": new_comp.get("value"),
                }
            )
        if str(orig_comp.get("kind")) != str(new_comp.get("kind")) or str(orig_comp.get("id")) != str(new_comp.get("id")):
            changed_types.append(
                {
                    "component": oid,
                    "from": f"{orig_comp.get('id')} ({orig_comp.get('kind')})",
                    "to": f"{new_comp.get('id')} ({new_comp.get('kind')})",
                }
            )
        old_pins = orig_comp.get("pins") or []
        new_pins = new_comp.get("pins") or []
        max_len = max(len(old_pins), len(new_pins))
        for index in range(max_len):
            old_pin = old_pins[index] if index < len(old_pins) else {}
            new_pin = new_pins[index] if index < len(new_pins) else {}
            old_net = str(old_pin.get("net") or "").strip()
            new_net = str(new_pin.get("net") or "").strip()
            if old_net != new_net:
                changed_pins.append(
                    {
                        "component": oid,
                        "pin": str(new_pin.get("label") or old_pin.get("label") or f"Pin {index + 1}"),
                        "from": old_net,
                        "to": new_net,
                    }
                )
    issues = _original_issues(figure)
    confirmations = edited.get("confirmations") or {}
    resolved = []
    remaining = []
    for issue in issues:
        comp = edit_by.get(str(issue.get("component") or "").upper())
        comp_meta = meta["components"].get(str(issue.get("component") or "").upper())
        kind = issue.get("kind")
        resolved_flag = False
        reason = ""
        if issue.get("component") and not comp:
            resolved_flag = True
            reason = "Component removed from the corrected graph."
        elif kind == "missing_value":
            resolved_flag = bool(comp and str(comp.get("value") or "").strip() not in ("", "?"))
            reason = "Value entered." if resolved_flag else "Value is still missing."
        elif kind == "missing_contact":
            resolved_flag = bool(
                comp
                and comp_meta
                and _all_pins_assigned(comp, len(expected_pin_labels(comp.get("kind"))))
            )
            reason = "All expected pins are connected." if resolved_flag else "A pin or net is still unassigned."
        elif kind == "ground_contact":
            resolved_flag = bool(confirmations.get("ground"))
            reason = "Ground connections confirmed." if resolved_flag else "Ground connection confirmation is still required."
        elif kind == "ambiguous_pin_junction":
            resolved_flag = bool(confirmations.get("junction"))
            reason = "Junction/pin ambiguity confirmed." if resolved_flag else "Junction/pin ambiguity confirmation is still required."
        elif kind in ("unsupported_active_symbol", "uncertain_orientation"):
            conf = (comp or {}).get("confirmations") or {}
            required = (comp_meta or {}).get("required") or {}
            needed = [flag for flag in ("orientation", "pin_order", "polarity") if required.get(flag)]
            resolved_flag = bool(comp and all(conf.get(flag) for flag in needed))
            reason = "Pin orientation/polarity confirmed." if resolved_flag else "Pin orientation/polarity confirmation is still required."
        else:
            resolved_flag = bool(confirmations.get("reviewed"))
            reason = "Reviewed and confirmed." if resolved_flag else "Review confirmation is still required."
        entry = {**issue, "resolution": reason}
        if resolved_flag:
            resolved.append(entry)
        else:
            remaining.append(entry)
    if validation:
        for error in validation.get("errors") or []:
            remaining.append(
                {
                    "key": f"validation:{error.get('code')}:{error.get('component') or ''}:{error.get('pin') or ''}",
                    "kind": error.get("code"),
                    "message": error.get("message"),
                    "component": error.get("component") or "",
                    "source": "validation",
                }
            )
    return {
        "added_components": added,
        "deleted_components": deleted,
        "changed_values": changed_values,
        "changed_connections": changed_pins,
        "changed_types": changed_types,
        "resolved_uncertainties": resolved,
        "remaining_issues": remaining,
        "counts": {
            "added": len(added),
            "deleted": len(deleted),
            "changed_values": len(changed_values),
            "changed_connections": len(changed_pins),
            "changed_types": len(changed_types),
            "resolved_uncertainties": len(resolved),
            "remaining_issues": len(remaining),
        },
    }


def _validation_summary(validation):
    validation = validation if isinstance(validation, dict) else {}
    errors = validation.get("errors") if isinstance(validation.get("errors"), list) else []
    warnings = validation.get("warnings") if isinstance(validation.get("warnings"), list) else []
    return {
        "ok": bool(validation.get("ok")),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "first_error": str(errors[0].get("message"))[:240] if errors else "",
    }


def build_review_payload(draft, validation=None):
    validation = validation if isinstance(validation, dict) else validate_edited_graph(
        draft.original_figure, draft.edited_graph, simulate=True
    )
    figure = draft.original_figure if isinstance(draft.original_figure, dict) else {}
    figure_label = str(figure.get("figure") or "")
    approved_at = draft.approved_at.isoformat() if draft.approved_at else timezone.now().isoformat()
    approval = {
        "draft_id": draft.pk,
        "revision": draft.revision,
        "approved_by": draft.approved_by.username if draft.approved_by_id else draft.author.username,
        "approved_at": approved_at,
        "source_fingerprint": draft.source_fingerprint,
        "figure_identity": draft.figure_identity,
        "confirmed_reviewed": True,
    }
    section = {
        "title": draft.title[:160],
        "figure": figure_label[:120],
        "page": draft.page,
        "summary": (
            f"Manually corrected raster figure approved by {approval['approved_by']} "
            f"(revision {draft.revision}, source {draft.source_name or 'handout'})."
        )[:1200],
        "netlist": validation.get("netlist") or "",
        "config": deepcopy(validation.get("config") or {}),
        "readings": [{"metric": "vpp", "label": "Output swing", "tolerance": 5, "absolute": 0}],
        "questions": [],
        "source": "",
        "pages": [],
        "incomplete_reason": "",
        "approval": approval,
    }
    assignment_payload = {
        "title": draft.title[:160] or "Approved raster review",
        "summary": (
            f"Lab draft created from instructor-approved raster review draft #{draft.pk} "
            f"(revision {draft.revision}). Review and publish explicitly in the normal lab flow."
        )[:1200],
        "source": "",
        "pages": [],
        "steps": [],
        "import_key": f"raster-review-{draft.pk}-r{draft.revision}",
        "sections": [deepcopy(section)],
    }
    return {
        "schema": "scopesense.raster_review_payload/1",
        "draft_id": draft.pk,
        "revision": draft.revision,
        "status": RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED,
        "source_fingerprint": draft.source_fingerprint,
        "figure_identity": draft.figure_identity,
        "page": draft.page,
        "title": draft.title,
        "figure": figure_label,
        "summary": section["summary"],
        "netlist": section["netlist"],
        "config": section["config"],
        "readings": section["readings"],
        "questions": [],
        "approval": approval,
        "review_payload": section,
        "assignment_payload": assignment_payload,
        "disclaimer": DISCLAIMER,
    }


def revision_summary(revision):
    validation = revision.validation if isinstance(revision.validation, dict) else {}
    return {
        "number": revision.number,
        "kind": revision.kind,
        "status": revision.status,
        "approved": revision.approved,
        "note": revision.note,
        "created": revision.created.isoformat() if revision.created else None,
        "component_count": len((revision.edited_graph or {}).get("components") or []),
        "validation": _validation_summary(validation),
    }


def revision_detail(revision):
    return {
        **revision_summary(revision),
        "edited_graph": deepcopy(revision.edited_graph or {}),
        "validation": deepcopy(revision.validation or {}),
    }


def draft_summary(draft):
    validation = draft.validation if isinstance(draft.validation, dict) else {}
    fresh = bool(draft.validated_revision == draft.revision and validation)
    return {
        "id": draft.pk,
        "title": draft.title,
        "source_name": draft.source_name,
        "source_fingerprint": draft.source_fingerprint,
        "page": draft.page,
        "figure_identity": draft.figure_identity,
        "status": draft.status,
        "status_label": draft.get_status_display(),
        "revision": draft.revision,
        "validation": {**_validation_summary(validation), "fresh": fresh},
        "revision_count": draft.revisions.count(),
        "approved_at": draft.approved_at.isoformat() if draft.approved_at else None,
        "approved_by": draft.approved_by.username if draft.approved_by_id else None,
        "approved_revision": draft.approved_revision,
        "created": draft.created.isoformat() if draft.created else None,
        "updated": draft.updated.isoformat() if draft.updated else None,
        "needs_attention": draft.status != RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED,
    }


def draft_detail(draft):
    validation = deepcopy(draft.validation or {})
    fresh = bool(draft.validated_revision == draft.revision and validation)
    detail = {
        **draft_summary(draft),
        "original_figure": deepcopy(draft.original_figure or {}),
        "original_graph": deepcopy(draft.original_graph or {}),
        "original_digest": draft.original_digest,
        "edited_graph": deepcopy(draft.edited_graph or {}),
        "validation": validation,
        "validation_fresh": fresh,
        "validated_revision": draft.validated_revision,
        "approved_by": draft.approved_by.username if draft.approved_by_id else None,
        "approved_at": draft.approved_at.isoformat() if draft.approved_at else None,
        "approved_revision": draft.approved_revision,
        "review_payload": deepcopy(draft.approved_payload or {})
        if draft.status == RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED
        else {},
        "can_approve": bool(
            draft.status == RasterReviewDraft.STATUS_READY_FOR_REVIEW
            and fresh
            and validation.get("ok")
        ),
        "disclaimer": DISCLAIMER,
        "revisions": [revision_summary(rev) for rev in draft.revisions.all()[:50]],
    }
    detail["diff"] = build_diff(draft.original_figure, draft.edited_graph, validation if fresh else None)
    return detail


def _require_revision(data, draft):
    if "base_revision" not in data:
        raise ValueError("base_revision is required for this operation.")
    raw = data.get("base_revision")
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError("base_revision must be an integer.")
    if raw != draft.revision:
        raise DraftConflict(draft)
    return raw


@transaction.atomic
def register_draft(user, data):
    if not getattr(user, "is_staff", False):
        raise PermissionError("Instructor access is required.")
    if not isinstance(data, dict):
        raise ValueError("Draft payload must be an object.")
    figure = normalize_figure_payload(data.get("figure"))
    source_fingerprint = normalize_source_fingerprint(data.get("source_fingerprint"))
    page = normalize_page(data.get("page", figure.get("page", 1)))
    figure_identity = build_figure_identity(figure, data.get("figure_identity", ""))
    title = text_value(
        data.get("title") or figure.get("title") or figure.get("figure") or "Raster figure",
        200,
    ) or "Raster figure"
    source_name = text_value(data.get("source_name"), 255)
    original_graph = json_copy(
        figure.get("graph") if isinstance(figure.get("graph"), dict) else {},
        label="Original graph",
    )
    original_digest = digest_json(figure)
    default_graph = default_edited_graph(figure)
    if data.get("edited_graph") is not None:
        edited_graph = normalize_edited_graph(data.get("edited_graph"), figure)
    else:
        edited_graph = default_graph
    has_edits = graph_semantic_signature(edited_graph) != graph_semantic_signature(default_graph)
    initial_status = (
        RasterReviewDraft.STATUS_EDITING if has_edits else RasterReviewDraft.STATUS_INCOMPLETE
    )
    existing = RasterReviewDraft.objects.filter(
        author=user,
        source_fingerprint=source_fingerprint,
        page=page,
        figure_identity=figure_identity,
    ).first()
    if existing:
        return existing, False
    try:
        draft = RasterReviewDraft.objects.create(
            author=user,
            title=title,
            source_name=source_name,
            source_fingerprint=source_fingerprint,
            page=page,
            figure_identity=figure_identity,
            original_figure=figure,
            original_graph=original_graph,
            original_digest=original_digest,
            edited_graph=edited_graph,
            status=initial_status,
            revision=1,
            validation={},
            validated_revision=0,
        )
        RasterReviewRevision.objects.create(
            draft=draft,
            number=1,
            kind="detected" if not has_edits else "manual",
            status=initial_status,
            edited_graph=deepcopy(edited_graph),
            validation={},
            approved=False,
            note="Initial detected graph" if not has_edits else "Initial draft with local edits",
        )
    except IntegrityError:
        existing = RasterReviewDraft.objects.filter(
            author=user,
            source_fingerprint=source_fingerprint,
            page=page,
            figure_identity=figure_identity,
        ).first()
        if not existing:
            raise
        return existing, False
    return draft, True


def list_drafts(user, params=None):
    if not getattr(user, "is_staff", False):
        raise PermissionError("Instructor access is required.")
    params = params or {}
    qs = RasterReviewDraft.objects.filter(author=user)
    status = text_value(params.get("status"), 40).lower()
    if status:
        if status not in STATUS_VALUES:
            raise ValueError("Unknown draft status filter.")
        qs = qs.filter(status=status)
    page_raw = text_value(params.get("page"), 10)
    if page_raw:
        try:
            page_number = int(page_raw)
            if page_number < 1:
                raise ValueError
        except ValueError as ex:
            raise ValueError("Page filter must be a positive integer.") from ex
        qs = qs.filter(page=page_number)
    query = text_value(params.get("q"), 120)
    if query:
        qs = qs.filter(
            Q(title__icontains=query)
            | Q(source_name__icontains=query)
            | Q(figure_identity__icontains=query)
            | Q(source_fingerprint__icontains=query)
        )
    only_attention = text_value(params.get("needs_attention"), 10).lower() in (
        "1",
        "true",
        "yes",
    )
    if only_attention:
        qs = qs.exclude(status=RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED)
    items = [draft_summary(draft) for draft in qs.order_by("page", "figure_identity", "id")[:200]]
    all_counts = {value: 0 for value in STATUS_VALUES}
    for draft in RasterReviewDraft.objects.filter(author=user).only("status"):
        all_counts[draft.status] = all_counts.get(draft.status, 0) + 1
    total = sum(all_counts.values())
    approved = all_counts.get(RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED, 0)
    return {
        "items": items,
        "total": total,
        "filtered": len(items),
        "counts": all_counts,
        "completion": {
            "approved": approved,
            "total": total,
            "percent": round(100 * approved / total) if total else 0,
            "needs_attention": total - approved,
        },
    }


def get_owned_draft(user, pk):
    if not getattr(user, "is_staff", False):
        raise PermissionError("Instructor access is required.")
    return RasterReviewDraft.objects.filter(author=user, pk=pk).first()


def conflict_payload(draft):
    return {
        "detail": str(DraftConflict(draft)),
        "conflict": True,
        "current_revision": draft.revision,
        "current_status": draft.status,
        "current_updated": draft.updated.isoformat() if draft.updated else None,
        "current": draft_detail(draft),
    }


@transaction.atomic
def save_draft(user, pk, data):
    if not getattr(user, "is_staff", False):
        raise PermissionError("Instructor access is required.")
    draft = get_owned_draft(user, pk)
    if not draft:
        return None
    if not isinstance(data, dict):
        raise ValueError("Save payload must be an object.")
    _require_revision(data, draft)
    kind = text_value(data.get("kind") or "manual", 16).lower()
    if kind not in ("auto", "manual"):
        raise ValueError("kind must be 'auto' or 'manual'.")
    edited_graph = normalize_edited_graph(data.get("edited_graph"), draft.original_figure)
    note = text_value(data.get("note"), 300)
    current_graph = normalize_edited_graph(draft.edited_graph, draft.original_figure)
    if graph_semantic_signature(edited_graph) == graph_semantic_signature(current_graph):
        return {
            "draft": draft_detail(draft),
            "saved": False,
            "unchanged": True,
            "revision": draft.revision,
        }
    new_revision = draft.revision + 1
    default_graph = default_edited_graph(draft.original_figure)
    new_status = RasterReviewDraft.STATUS_EDITING
    if graph_semantic_signature(edited_graph) == graph_semantic_signature(default_graph):
        new_status = RasterReviewDraft.STATUS_INCOMPLETE
    draft.edited_graph = edited_graph
    draft.status = new_status
    draft.revision = new_revision
    draft.validated_revision = 0
    draft.validation = {}
    draft.approved_by = None
    draft.approved_at = None
    draft.approved_revision = None
    draft.approved_payload = {}
    draft.save()
    RasterReviewRevision.objects.create(
        draft=draft,
        number=new_revision,
        kind=kind,
        status=new_status,
        edited_graph=deepcopy(edited_graph),
        validation={},
        approved=False,
        note=note or ("Auto save" if kind == "auto" else "Manual save"),
    )
    return {
        "draft": draft_detail(draft),
        "saved": True,
        "unchanged": False,
        "revision": new_revision,
    }


@transaction.atomic
def validate_draft(user, pk, data):
    if not getattr(user, "is_staff", False):
        raise PermissionError("Instructor access is required.")
    draft = get_owned_draft(user, pk)
    if not draft:
        return None
    data = data if isinstance(data, dict) else {}
    if "base_revision" in data:
        _require_revision(data, draft)
    validation = validate_edited_graph(draft.original_figure, draft.edited_graph, simulate=True)
    ok = bool(validation.get("ok"))
    if draft.status == RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED and draft.approved_revision == draft.revision and ok:
        new_status = RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED
    else:
        new_status = (
            RasterReviewDraft.STATUS_READY_FOR_REVIEW
            if ok
            else RasterReviewDraft.STATUS_VALIDATION_REQUIRED
        )
        if draft.status == RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED:
            draft.approved_by = None
            draft.approved_at = None
            draft.approved_revision = None
            draft.approved_payload = {}
    draft.validation = validation
    draft.validated_revision = draft.revision
    draft.status = new_status
    draft.save()
    RasterReviewRevision.objects.filter(draft=draft, number=draft.revision).update(
        status=new_status,
        validation=deepcopy(validation),
        approved=new_status == RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED,
    )
    return draft_detail(draft)


def approve_draft(user, pk, data):
    if not getattr(user, "is_staff", False):
        raise PermissionError("Instructor access is required.")
    draft = get_owned_draft(user, pk)
    if not draft:
        return None
    data = data if isinstance(data, dict) else {}
    if data.get("approve") is not True:
        raise ValueError("Explicit instructor approval is required (approve: true).")
    if data.get("confirm_reviewed") is not True:
        raise ValueError(
            "Confirm that you reviewed the corrected graph and its limitations against the handout (confirm_reviewed: true)."
        )
    if "base_revision" in data:
        _require_revision(data, draft)
    if draft.status == RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED and draft.approved_revision == draft.revision:
        return {
            "draft": draft_detail(draft),
            "approved": True,
            "already_approved": True,
        }
    if draft.status != RasterReviewDraft.STATUS_READY_FOR_REVIEW:
        raise DraftStateError(
            f"Draft must be validated and in 'Ready for review' status before approval (current: {draft.status})."
        )
    if draft.validated_revision != draft.revision:
        raise DraftStateError("Run backend validation again for the current revision before approval.")
    validation = validate_edited_graph(draft.original_figure, draft.edited_graph, simulate=True)
    if not validation.get("ok"):
        with transaction.atomic():
            draft.validation = validation
            draft.validated_revision = draft.revision
            draft.status = RasterReviewDraft.STATUS_VALIDATION_REQUIRED
            draft.approved_by = None
            draft.approved_at = None
            draft.approved_revision = None
            draft.approved_payload = {}
            draft.save()
            RasterReviewRevision.objects.filter(draft=draft, number=draft.revision).update(
                status=draft.status, validation=deepcopy(validation), approved=False
            )
        raise DraftStateError(
            "Backend validation failed for the current draft; approval was not granted."
        )
    with transaction.atomic():
        now = timezone.now()
        draft.validation = validation
        draft.validated_revision = draft.revision
        draft.status = RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED
        draft.approved_by = user
        draft.approved_at = now
        draft.approved_revision = draft.revision
        payload = build_review_payload(draft, validation)
        draft.approved_payload = payload
        draft.save()
        RasterReviewRevision.objects.filter(draft=draft, number=draft.revision).update(
            status=draft.status, validation=deepcopy(validation), approved=True
        )
    return {
        "draft": draft_detail(draft),
        "approved": True,
        "already_approved": False,
        "review_payload": payload,
    }


@transaction.atomic
def revert_draft(user, pk, data):
    if not getattr(user, "is_staff", False):
        raise PermissionError("Instructor access is required.")
    draft = get_owned_draft(user, pk)
    if not draft:
        return None
    if not isinstance(data, dict):
        raise ValueError("Revert payload must be an object.")
    _require_revision(data, draft)
    raw_target = data.get("revision")
    if isinstance(raw_target, bool) or not isinstance(raw_target, int) or raw_target < 1:
        raise ValueError("revision must be a positive integer.")
    target = draft.revisions.filter(number=raw_target).first()
    if not target:
        raise ValueError(f"Revision {raw_target} was not found for this draft.")
    if raw_target == draft.revision:
        return {
            "draft": draft_detail(draft),
            "reverted": False,
            "unchanged": True,
            "revision": draft.revision,
        }
    default_graph = default_edited_graph(draft.original_figure)
    new_status = (
        RasterReviewDraft.STATUS_INCOMPLETE
        if graph_semantic_signature(target.edited_graph) == graph_semantic_signature(default_graph)
        else RasterReviewDraft.STATUS_EDITING
    )
    new_revision = draft.revision + 1
    draft.edited_graph = deepcopy(target.edited_graph)
    draft.status = new_status
    draft.revision = new_revision
    draft.validated_revision = 0
    draft.validation = {}
    draft.approved_by = None
    draft.approved_at = None
    draft.approved_revision = None
    draft.approved_payload = {}
    draft.save()
    RasterReviewRevision.objects.create(
        draft=draft,
        number=new_revision,
        kind="revert",
        status=new_status,
        edited_graph=deepcopy(target.edited_graph),
        validation={},
        approved=False,
        note=f"Reverted to revision {raw_target}",
    )
    return {
        "draft": draft_detail(draft),
        "reverted": True,
        "unchanged": False,
        "revision": new_revision,
        "source_revision": raw_target,
    }


def list_revisions(user, pk):
    if not getattr(user, "is_staff", False):
        raise PermissionError("Instructor access is required.")
    draft = get_owned_draft(user, pk)
    if not draft:
        return None
    return {
        "draft_id": draft.pk,
        "current_revision": draft.revision,
        "items": [revision_summary(rev) for rev in draft.revisions.all()[:200]],
    }


def get_revision(user, pk, number):
    if not getattr(user, "is_staff", False):
        raise PermissionError("Instructor access is required.")
    draft = get_owned_draft(user, pk)
    if not draft:
        return None
    revision = draft.revisions.filter(number=number).first()
    if not revision:
        return None
    return {"draft_id": draft.pk, "revision": revision_detail(revision)}


def get_diff(user, pk, params=None):
    if not getattr(user, "is_staff", False):
        raise PermissionError("Instructor access is required.")
    draft = get_owned_draft(user, pk)
    if not draft:
        return None
    params = params or {}
    target_raw = text_value(params.get("revision"), 20)
    if target_raw:
        try:
            number = int(target_raw)
        except ValueError as ex:
            raise ValueError("revision must be an integer.") from ex
        rev = draft.revisions.filter(number=number).first()
        if not rev:
            raise ValueError(f"Revision {number} was not found for this draft.")
        graph = rev.edited_graph
        validation = rev.validation
    else:
        graph = draft.edited_graph
        validation = draft.validation if draft.validated_revision == draft.revision else None
    return {
        "draft_id": draft.pk,
        "revision": int(target_raw) if target_raw else draft.revision,
        **build_diff(draft.original_figure, graph, validation),
    }


def get_review_payload(user, pk):
    if not getattr(user, "is_staff", False):
        raise PermissionError("Instructor access is required.")
    draft = get_owned_draft(user, pk)
    if not draft:
        return None
    if draft.status != RasterReviewDraft.STATUS_INSTRUCTOR_APPROVED or not draft.approved_payload:
        raise DraftStateError(
            "An approved review payload is only available after explicit instructor approval."
        )
    return deepcopy(draft.approved_payload)

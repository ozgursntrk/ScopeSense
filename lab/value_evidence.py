"""Evidence-based printed designator and component value attribution.

The vector engine draws symbols from paths.  Printed values and designators are
separate PDF text runs, often split into fragments, placed beside a rotated
symbol, or collected in a small component/value table.  This module keeps the
attribution conservative:

* values require an explicit unit, SI prefix, decimal point or R notation;
* a label must have one unambiguous nearby compatible component;
* conflicting nearby labels leave the component unknown and mark it ambiguous;
* tables are parsed only when an explicit designator/value header exists, a
  local row pairs a printed designator with one explicit value, and the table
  belongs to the local figure region;
* original text fragments and bounding boxes are preserved as evidence.

Nothing here guesses nominal values, fills from example/answer tables, or borrows
values from another figure/section.
"""

import math
import re
from collections import defaultdict

VALUE_KINDS = ("R", "C", "L")

ID_PATTERNS = {
    "R": r"R(?:[A-Za-z]{1,4}\d{0,3}|\d{1,3}[A-Za-z]?)",
    "C": r"C(?:[A-Za-z]{1,4}\d{0,3}|\d{1,3}[A-Za-z]?)",
    "L": r"L(?:[A-Za-z]{1,4}\d{0,3}|\d{1,3}[A-Za-z]?)",
    "D": r"D(?:[A-Za-z]{1,4}\d{0,3}|\d{1,3}[A-Za-z]?)",
    "Q": r"Q(?:[A-Za-z]{1,3}\d{0,3}|\d{1,3}[A-Za-z]?)",
    "M": r"M(?:[A-Za-z]{1,3}\d{0,3}|\d{1,3}[A-Za-z]?)",
    "E": r"(?:U|E|IC|OP)(?:\d{1,3})",
}
_DESIGNATOR_PATTERNS = tuple(re.compile(pattern) for pattern in ID_PATTERNS.values())
_DESIGNATOR_PREFIXES = set("RCLDQMUVIGB")


def _bbox_union(boxes):
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _bbox_center(box):
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def _bbox_gap(a, b):
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def _bbox_area(box):
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _bbox_overlap_area(a, b):
    dx = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    dy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return dx * dy


def _round_bbox(box, digits=2):
    return [round(float(v), digits) for v in box]


def _component_bbox(component):
    box = component.get("bbox")
    if box:
        return tuple(float(v) for v in box)
    points = [
        pin.get("point")
        for pin in component.get("pins") or []
        if isinstance(pin, dict) and pin.get("point")
    ]
    if not points:
        return None
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


# ---------------------------------------------------------------------------
# Value text normalization
# ---------------------------------------------------------------------------


_OMEGA = "\u03a9"
_OHM_SIGN = "\u2126"
_MICRO_SIGNS = ("\u00b5", "\u03bc")
_MISSING_GLYPH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")


def clean_value_text(text):
    """Normalize PDF glyph variants without discarding case semantics."""
    s = str(text or "").strip()
    if not s:
        return ""
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    s = s.replace(_OHM_SIGN, _OMEGA)
    for glyph in _MICRO_SIGNS:
        s = s.replace(glyph, "u")
    s = _MISSING_GLYPH_RE.sub("", s)
    s = re.sub(r"\s+", "", s)
    return s


def _prefix_scale(prefix):
    """Return canonical SPICE prefix; keep printed M (mega) vs m (milli)."""
    if prefix is None:
        return ""
    if prefix.lower() == "meg":
        return "meg"
    if len(prefix) != 1:
        return None
    ch = prefix
    if ch in "pP":
        return "p"
    if ch in "nN":
        return "n"
    if ch in "uU":
        return "u"
    if ch == "m":
        return "m"
    if ch in "kK":
        return "k"
    if ch == "M":
        return "meg"
    if ch in "Gg":
        return "g"
    if ch in "Tt":
        return "t"
    return None


def _strip_unit_suffix(clean, kind):
    if kind == "R":
        if clean.endswith(_OMEGA):
            return clean[:-1], True
        low = clean.lower()
        if low.endswith("ohms"):
            return clean[:-4], True
        if low.endswith("ohm"):
            return clean[:-3], True
        return clean, False
    if kind == "C":
        if clean.endswith("F") or clean.endswith("f"):
            return clean[:-1], True
        return clean, False
    if kind == "L":
        if clean.endswith("H") or clean.endswith("h"):
            return clean[:-1], True
        return clean, False
    return clean, False


_R_NOTATION_RE = re.compile(r"^([+-]?)(\d+)([A-Za-z])(\d{1,3})$")
_STANDARD_VALUE_RE = re.compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+))([A-Za-z]*)$")


def parse_component_value(text, kind):
    """Parse one printed value for a component kind.

    Returns a dictionary with ``value`` in SPICE-friendly canonical form and
    explicit-evidence flags, or ``None`` when the entire string is not a value
    for ``kind``.  ``M`` is mega and is emitted as ``meg``; lowercase ``m`` stays
    milli.  ``4k7`` / ``4R7`` notation becomes ``4.7k`` / ``4.7``.
    """
    if kind not in VALUE_KINDS:
        return None
    clean = clean_value_text(text)
    if not clean or len(clean) > 32:
        return None
    if any(ch in clean for ch in ",;:=?/%()[]{}"):
        return None
    if re.fullmatch(r"(?i)\d{1,2}[np]\d{3,4}", clean):
        # Semiconductor part numbers such as 2N7000, 1N4001 or 2N3904.
        return None
    body, has_unit = _strip_unit_suffix(clean, kind)
    if not body:
        return None
    # A unit character from another quantity must not survive inside the body.
    if any(ch in body for ch in (_OMEGA, _OHM_SIGN)):
        return None
    if kind != "C" and re.search(r"[Ff]$", body):
        return None
    if kind != "L" and re.search(r"[Hh]$", body):
        return None

    r_notation = False
    forced_kind = None
    match = _R_NOTATION_RE.fullmatch(body)
    if match:
        sign, whole, letter, fraction = match.groups()
        r_notation = True
        if letter in "Rr":
            if kind != "R":
                return None
            prefix = ""
            forced_kind = "R"
        else:
            prefix = _prefix_scale(letter)
            if prefix is None:
                return None
        fraction = fraction.rstrip("0")
        number = sign + (whole if not fraction else f"{whole}.{fraction}")
        value = number + prefix
        prefix_text = prefix
        has_prefix = bool(prefix)
        forced_kind = "R" if letter in "Rr" else None
    else:
        match = _STANDARD_VALUE_RE.fullmatch(body)
        if not match:
            return None
        number, tail = match.groups()
        prefix_text = ""
        if tail:
            prefix_text = _prefix_scale(tail)
            if prefix_text is None:
                return None
        value = number + prefix_text
        has_prefix = bool(prefix_text)
        # A bare single digit is a pin/table number, not a component value.
        if not (has_unit or has_prefix or r_notation or "." in number):
            digits = number.lstrip("+-")
            if digits.isdigit() and len(digits) == 1:
                return None
        explicit = bool(has_unit or has_prefix or r_notation or "." in number)
        return {
            "value": value,
            "kind": kind,
            "text": clean,
            "explicit": explicit,
            "has_unit": has_unit,
            "has_prefix": has_prefix,
            "r_notation": False,
            "forced_kind": None,
            "prefix": prefix_text,
            "number": number,
        }

    explicit = True
    return {
        "value": value,
        "kind": kind,
        "text": clean,
        "explicit": explicit,
        "has_unit": has_unit,
        "has_prefix": has_prefix,
        "r_notation": r_notation,
        "forced_kind": forced_kind,
        "prefix": prefix_text,
        "number": number,
    }


def normalize_value(text, kind):
    """Canonical SPICE value or ``None`` (mirrors the old vector helper)."""
    parsed = parse_component_value(text, kind)
    return parsed["value"] if parsed else None


def describe_value_token(text):
    """Describe a free-standing label as a possible component value.

    A token without a unit can be compatible with several passive kinds; the
    caller resolves the kind from the unique nearby component.  Explicit units
    (ohm, F, H) or R notation narrow the compatible kind.
    """
    parsed_by_kind = {}
    for kind in VALUE_KINDS:
        parsed = parse_component_value(text, kind)
        if parsed is not None:
            parsed_by_kind[kind] = parsed
    if not parsed_by_kind:
        return None
    values = {parsed["value"] for parsed in parsed_by_kind.values()}
    if len(values) != 1:
        return None
    canonical = next(iter(values))
    compatible = tuple(kind for kind in VALUE_KINDS if kind in parsed_by_kind)
    explicit = any(parsed["explicit"] for parsed in parsed_by_kind.values())
    forced_kind = compatible[0] if len(compatible) == 1 else None
    sample = next(iter(parsed_by_kind.values()))
    if any(p["forced_kind"] for p in parsed_by_kind.values()):
        forced_kind = next(p["forced_kind"] for p in parsed_by_kind.values())
    return {
        "raw": str(text or "").strip(),
        "clean": sample["text"],
        "value": canonical,
        "compatible_kinds": compatible,
        "forced_kind": forced_kind,
        "explicit": explicit,
        "has_unit": any(p["has_unit"] for p in parsed_by_kind.values()),
        "has_prefix": any(p["has_prefix"] for p in parsed_by_kind.values()),
        "r_notation": any(p["r_notation"] for p in parsed_by_kind.values()),
    }


# ---------------------------------------------------------------------------
# Fragment joining
# ---------------------------------------------------------------------------


def _start_matches(text):
    if not text:
        return False
    first = text[0]
    if first in _DESIGNATOR_PREFIXES or first in "OP":
        return True
    if first in (_OMEGA, "\u00b5", "\u03bc") or first.isdigit() or first in ".+-":
        return True
    if len(text) == 1 and text.islower():
        return True
    return False


def _designator_ish(text):
    if not text or len(text) > 7:
        return False
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,6}", text):
        return False
    if text[:2].upper() in ("IC", "OP"):
        return bool(re.fullmatch(r"(?:IC|OP)\d{0,3}", text.upper()))
    if text[0] not in _DESIGNATOR_PREFIXES:
        return False
    suffix = text[1:]
    letters = sum(ch.isalpha() for ch in suffix)
    digits = sum(ch.isdigit() for ch in suffix)
    return letters <= 4 and digits <= 3


def _has_digit_designator(text):
    return bool(
        text
        and (
            re.fullmatch(r"[A-Za-z]{1,3}\d{1,4}", text)
            or any(
                re.fullmatch(pattern, text)
                for pattern in _DESIGNATOR_PATTERNS
            )
        )
        and any(ch.isdigit() for ch in text)
    )


def _letter_only_designator(text):
    return bool(text and re.fullmatch(r"[A-Za-z]{1,5}", text))


def _complete_designator(text):
    if not text:
        return False
    if re.fullmatch(r"[A-Za-z]{1,3}\d{1,4}", text):
        return True
    return any(re.fullmatch(pattern, text) for pattern in _DESIGNATOR_PATTERNS)


def _value_prefix_token(text):
    cleaned = clean_value_text(text)
    if not cleaned:
        return False
    if cleaned.lower() == "meg" and len(cleaned) == 3:
        return True
    return len(cleaned) == 1 and _prefix_scale(cleaned) is not None


def _value_unit_token(text):
    if not text:
        return False
    t = clean_value_text(text)
    if not t:
        return False
    if t == _OMEGA or t.lower() in ("ohm", "ohms"):
        return True
    if t in ("F", "f", "H", "h"):
        return True
    # SI prefix followed by a unit glyph/letter, or a source/rail quantity.
    m = re.fullmatch(r"([A-Za-z]{1,3})([A-Za-z\u03a9]+)", t)
    if m:
        prefix, unit = m.groups()
        prefix_ok = _value_prefix_token(prefix)
        unit_ok = (
            unit in (_OMEGA, "F", "H")
            or unit.lower() in ("ohm", "ohms")
            or unit.lower() in ("v", "vdc", "vac", "vpp", "vrms", "a", "w", "hz")
        )
        if prefix_ok and unit_ok:
            return True
    # Source values such as 5V, +5Vdc, 10mA, 1kHz, 2.5W.
    if re.fullmatch(
        r"(?i)(?:[pnumkgt]?)(?:v(?:dc|ac|pp|rms)?|a|w|hz)(?:dc|ac|pp|rms)?",
        t,
    ):
        return True
    return False


def _starts_number(text):
    return bool(re.match(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)", text))


def _can_merge_tokens(current, other):
    """Semantic continuation check: true only for fragments of one token."""
    if not current or not other:
        return False
    combined_len = len(current) + len(other)
    if combined_len > 34:
        return False
    # Sign prefix, e.g. "+" + "5" -> "+5".
    if current in ("+", "-") and re.match(r"^\d", other):
        return True
    # Unit/prefix fragment chains: k + Ω, µ + F, u + F (including micro
    # glyphs whose isalpha() is true in Python).
    cleaned_current = clean_value_text(current)
    if _value_prefix_token(cleaned_current) and _value_unit_token(other):
        return True
    if cleaned_current in ("u",) and _value_unit_token(other):
        return True
    # Designator fragments (R + REF, R + b + 1, Q + A, V + CC, ...).
    if current.isalpha():
        if current in _DESIGNATOR_PREFIXES and other.isalpha():
            # Only chain single-letter fragments after a genuine one-letter
            # prefix; do not merge ordinary words like "In" + "the".
            if len(current) == 1 and len(other) <= 4 and other.isalpha():
                if _designator_ish(current + other):
                    return True
            if len(current) == 1 and len(other) == 1 and other.isalpha():
                if _designator_ish(current + other):
                    return True
        if other.isdigit() and len(other) <= 2:
            candidate = current + other
            if _letter_only_designator(current) and _complete_designator(candidate):
                if current[:1] in _DESIGNATOR_PREFIXES or current.upper().startswith(
                    ("IC", "OP")
                ):
                    return True
            if len(current) == 1 and current in _DESIGNATOR_PREFIXES and _complete_designator(
                candidate
            ):
                return True
        # Sequential one-character designator pieces, e.g. R+E+F.
        if len(other) == 1 and other.isalpha() and current[:1] in _DESIGNATOR_PREFIXES:
            if _designator_ish(current + other) and not _has_digit_designator(current):
                if len(current) <= 2:
                    return True
        # A one-letter value prefix followed by its unit: k + Ω, u + F.
        if current == "u" and other in ("F", "H"):
            return True
        if current == _OMEGA:
            return False
        return False
    # Source values or plain values with unit fragments.
    if _starts_number(current):
        prefix_tail = current[-1:] in "Rr" or (
            current[-1:].isalpha() and _value_prefix_token(current[-1:])
        )
        if other.isdigit():
            # 4 + k 7 / 4k + 7 / 4 + R + 7 / 2 + N + 7000: only when the
            # current text ends in a prefix letter or decimal point, never two
            # adjacent values ("10" + "20").  Longer digit runs after letters
            # are joined so model numbers become one rejected token (2N7000).
            if current.endswith(".") and len(other) <= 2:
                return True
            if prefix_tail and len(other) <= 4:
                return True
        digits_with_unit = re.fullmatch(r"(\d{1,4})(?:\u03a9|\u2126|ohms?|[FH])?", other)
        if digits_with_unit and prefix_tail:
            return True
        if other in ("R", "r") and re.fullmatch(r"[+-]?\d+", current):
            return True
        if (
            re.fullmatch(r"[pnumkKMGTmMrR]\d{1,3}", other)
            and re.fullmatch(r"[+-]?\d+", current)
            and _R_NOTATION_RE.fullmatch(current + other)
        ):
            return True
        if other and not other[0].isdigit():
            if _value_unit_token(other):
                return True
            if _value_prefix_token(other):
                return True
        if prefix_tail and re.fullmatch(r"[pnumkKMGTmM]?\d{1,2}", other):
            candidate = current + other
            if _R_NOTATION_RE.fullmatch(candidate):
                return True
        return False
    # Unit/prefix fragment chains: k + Ω, µ + F, u + F.
    if _value_prefix_token(clean_value_text(current)) and _value_unit_token(other):
        return True
    if current in (_MICRO_SIGNS + ("u",)) and _value_unit_token(other):
        return True
    return False


def join_component_labels(labels):
    """Join split designators and value/unit fragments, preserving evidence."""
    runs = []
    for position, label in enumerate(labels or []):
        text = str(label.get("text", "")).strip()
        if not text or len(text) > 30:
            continue
        bbox = tuple(float(v) for v in label["bbox"])
        source_id = label.get("id", position)
        if isinstance(label.get("fragments"), list) and label["fragments"]:
            raw_sources = [dict(fragment) for fragment in label["fragments"]]
            for fragment in raw_sources:
                fragment.setdefault("id", source_id)
                fragment.setdefault("text", text)
                fragment.setdefault("bbox", [float(v) for v in bbox])
            source_id = raw_sources[0].get("id", source_id)
        else:
            raw_sources = [
                {
                    "id": source_id,
                    "text": text,
                    "bbox": [float(v) for v in bbox],
                }
            ]
        run = {
            "id": source_id,
            "text": text,
            "x": bbox[0],
            "y": bbox[1],
            "right": bbox[2],
            "top": bbox[3],
            "sources": raw_sources,
        }
        runs.append(run)
    runs.sort(key=lambda run: (run["x"], -run["top"]))
    used = set()
    merged = []
    for i, run in enumerate(runs):
        if i in used or not _start_matches(run["text"]):
            continue
        used.add(i)
        text = run["text"]
        x, y, right, top = run["x"], run["y"], run["right"], run["top"]
        sources = list(run["sources"])
        height = max(1.0, run["top"] - run["y"])
        for _ in range(6):
            if _has_digit_designator(text):
                break
            candidates = []
            for j, other in enumerate(runs):
                if j in used or j == i:
                    continue
                other_height = max(1.0, other["top"] - other["y"])
                max_height = max(height, other_height)
                gap_limit = min(10.0, max(6.0, 0.9 * max_height))
                if not (right - 2.5 <= other["x"] <= right + gap_limit):
                    continue
                if abs(other["right"] - other["x"]) <= 0.05:
                    continue
                if _bbox_overlap_vertical(run, other) is False:
                    continue
                if abs(other["y"] - y) > max(4.6, 0.6 * max_height) and abs(
                    other["y"] - run["y"]
                ) > max(4.6, 0.6 * max_height):
                    # Allow sub/superscript pieces whose vertical intervals
                    # still overlap strongly with the current token.
                    if not _vertical_overlap(run, other, 0.35):
                        continue
                if len(other["text"]) > 4:
                    continue
                if other["right"] - x > max(44.0, 5.5 * max_height):
                    continue
                if not _can_merge_tokens(text, other["text"]):
                    continue
                vertical = min(abs(other["y"] - y), abs(other["y"] - run["y"]))
                candidates.append((abs(right - other["x"]) + vertical * 0.25, j))
            if not candidates:
                break
            _, j = min(candidates)
            other = runs[j]
            text += other["text"]
            right = max(right, other["right"])
            top = max(top, other["top"])
            y = min(y, other["y"])
            height = max(height, max(1.0, other["top"] - other["y"]))
            used.add(j)
            sources.extend(other["sources"])
        merged.append(
            {
                "id": sources[0]["id"],
                "text": text,
                "bbox": (x, y, right, top),
                "source_ids": [item["id"] for item in sources],
                "source_texts": [item["text"] for item in sources],
                "fragments": sources,
            }
        )
    for i, run in enumerate(runs):
        if i not in used:
            merged.append(
                {
                    "id": run["id"],
                    "text": run["text"],
                    "bbox": (run["x"], run["y"], run["right"], run["top"]),
                    "source_ids": [run["id"]],
                    "source_texts": [run["text"]],
                    "fragments": run["sources"],
                }
            )
    result = []
    seen = {}
    for item in merged:
        key = (item["text"], tuple(round(v, 1) for v in item["bbox"]))
        if key in seen:
            # Preserve duplicate source ids on the first occurrence.
            target = result[seen[key]]
            known = set(target["source_ids"])
            for frag in item["fragments"]:
                if frag["id"] not in known:
                    target["fragments"].append(frag)
                    target["source_ids"].append(frag["id"])
                    target["source_texts"].append(frag["text"])
                    known.add(frag["id"])
            continue
        seen[key] = len(result)
        result.append(item)
    return result


def _vertical_overlap(a, b, ratio=0.35):
    top = min(a["top"], b["top"])
    bottom = max(a["y"], b["y"])
    overlap = top - bottom
    if overlap <= 0:
        return False
    min_height = max(1.0, min(a["top"] - a["y"], b["top"] - b["y"]))
    return overlap / min_height >= ratio


def _bbox_overlap_vertical(run, other):
    # Cheap pre-check used before the exact vertical overlap test.
    if other["top"] < run["y"] - 6.0 or run["top"] < other["y"] - 6.0:
        return False
    return None


# ---------------------------------------------------------------------------
# Local component/value tables
# ---------------------------------------------------------------------------


_DESIGNATOR_HEADER = {
    "component",
    "components",
    "designator",
    "designators",
    "refdes",
    "ref",
    "reference",
    "part",
    "parts",
    "device",
    "devices",
    "element",
    "elements",
    "symbol",
    "name",
}
_VALUE_HEADER = {
    "value",
    "values",
    "val",
    "nominal",
    "rating",
    "ratings",
    "resistance",
    "resistances",
    "capacitance",
    "capacitances",
    "inductance",
    "inductances",
    "ohms",
    "ohm",
    "farads",
    "henries",
}
_FORBIDDEN_CONTEXT_RE = re.compile(
    r"(?i)(?<![a-z])(?:"
    r"example|examples|answer|answers|solution|solutions|key|expected|"
    r"measured|report|tutorial|sample|demo|worksheet|student|students|"
    r"calculate|calculated|design|designed|choose|choose one|select|selection|"
    r"optional|varies|variable|your"
    r")(?![a-z])"
)
_UNCERTAIN_ROW_RE = re.compile(
    r"(?i)(?<![a-z])(?:"
    r"or|and/or|either|between|to|range|approx|approximately|about|around|"
    r"typical|nominal|select|choose|calculate|calculated|design|student|"
    r"example|answer|solution|optional|varies|variable|as needed"
    r")(?![a-z])"
)


def _compact_letters(text):
    return re.sub(r"[^a-z]", "", str(text or "").lower())


def _header_unit_suffix(text):
    raw = str(text or "")
    if not raw:
        return None
    normalized = raw.replace("Ω", "Ω").replace("µ", "u").replace("μ", "u")
    m = re.search(r"(?i)(meg|[pnumkKMGT]?)\s*(?:\u03a9|ohms?)(?![a-z])", normalized)
    if m:
        prefix = m.group(1) or ""
        return prefix + "\u03a9"
    m = re.search(r"(meg|[pnumkKMGT]?)\s*F(?![A-Za-z])", normalized, re.I)
    if not m:
        m = re.search(r"(?<=[pnumkKMGT])f(?![A-Za-z])", normalized)
    if m:
        prefix = m.group(1) if m.lastindex else ""
        return (prefix or "") + "F"
    m = re.search(r"(meg|[pnumkKMGT]?)\s*H(?![A-Za-z])", normalized, re.I)
    if not m:
        m = re.search(r"(?<=[pnumkKMGT])h(?![A-Za-z])", normalized)
    if m:
        prefix = m.group(1) if m.lastindex else ""
        return (prefix or "") + "H"
    if re.search(r"(?i)farad", normalized):
        return "F"
    if re.search(r"(?i)henr", normalized):
        return "H"
    return None


def _header_roles(text):
    """Return (is_designator_header, is_value_header, combined, unit_hint)."""
    raw = str(text or "")
    compact = _compact_letters(raw)
    if not compact or len(compact) > 28:
        return False, False, False, None
    suffix = _header_unit_suffix(raw)
    if suffix:
        suffix_letters = _compact_letters(suffix)
        for cut in (suffix_letters, suffix_letters[-1:] if suffix_letters else ""):
            if cut and compact.endswith(cut):
                base_compact = compact[: -len(cut)]
                if base_compact in _DESIGNATOR_HEADER or base_compact in _VALUE_HEADER:
                    compact = base_compact
                    break
    is_designator = compact in _DESIGNATOR_HEADER
    is_value = compact in _VALUE_HEADER
    combined = False
    if (
        not is_designator
        and not is_value
        and "component" in compact
        and ("value" in compact or "rating" in compact)
        and len(compact) <= 22
    ):
        is_designator = is_value = combined = True
    if not is_value:
        for suffix in ("value", "values", "rating", "ratings"):
            if compact.endswith(suffix) and any(
                compact.startswith(prefix)
                for prefix in ("component", "designator", "ref", "part", "device")
            ):
                is_designator = is_value = combined = True
                break
    unit_hint = None
    if suffix:
        if suffix.endswith("\u03a9"):
            unit_hint = "R"
        elif suffix.upper().endswith("F"):
            unit_hint = "C"
        elif suffix.upper().endswith("H"):
            unit_hint = "L"
    return is_designator, is_value, combined, unit_hint


def _group_lines(tokens):
    lines = []
    for token in sorted(tokens, key=lambda t: (-_bbox_center(t["bbox"])[1], t["bbox"][0])):
        if not str(token.get("text", "")).strip():
            continue
        center = _bbox_center(token["bbox"])
        height = max(1.0, token["bbox"][3] - token["bbox"][1])
        placed = False
        for line in lines:
            line_center = line["center"]
            line_height = max(1.0, line["height"])
            tolerance = max(3.0, 0.55 * max(height, line_height))
            if abs(center[1] - line_center) <= tolerance:
                line["tokens"].append(token)
                line["tokens"].sort(key=lambda t: t["bbox"][0])
                count = len(line["tokens"])
                line["center"] = (
                    sum(_bbox_center(t["bbox"])[1] for t in line["tokens"]) / count
                )
                line["bbox"] = _bbox_union([t["bbox"] for t in line["tokens"]])
                line["height"] = max(line_height, height)
                placed = True
                break
        if not placed:
            lines.append(
                {
                    "tokens": [token],
                    "center": center[1],
                    "bbox": tuple(token["bbox"]),
                    "height": height,
                }
            )
    lines.sort(key=lambda line: -line["center"])
    return lines


def _token_text(token):
    return str(token.get("text", "")).strip()


def _generic_designator(text):
    text = str(text or "").strip()
    if not text or len(text) > 10:
        return False
    return any(pattern.fullmatch(text) for pattern in _DESIGNATOR_PATTERNS)


def _line_has_forbidden_context(line):
    text = " ".join(_token_text(t) for t in line["tokens"])
    return bool(_FORBIDDEN_CONTEXT_RE.search(text))


def _strip_value_annotations(text):
    """Strip harmless tolerance/power annotations from a table cell."""
    t = str(text or "").strip()
    t = re.sub(r"(?i)[,\s]*(?:±|\+/-|\+-)?\s*\d+(?:\.\d+)?\s*%$", "", t)
    t = re.sub(r"(?i)\s*\d+(?:/\d+)?(?:\.\d+)?\s*(?:w|mw|v|a)\s*$", "", t)
    t = re.sub(r"\s*\((?:[0-9]{2,4}|±?\s*\d+(?:\.\d+)?\s*%)\)\s*$", "", t)
    return t.strip()


_VALUE_LIKE_RE = re.compile(
    r"(?i)[+-]?(?:\d+[a-z]\d{1,3}|\d+(?:\.\d+)?)"
    r"(?:\s*(?:meg|[pnumkKMGT])?)?\s*(?:\u03a9|\u2126|ohms?|[fh])?"
)


def _count_value_like(text):
    return len(_VALUE_LIKE_RE.findall(str(text or "")))


def _unit_suffix(kind):
    return "\u03a9" if kind == "R" else ("F" if kind == "C" else "H")


def _parse_row_value_cell(tokens, kind_hint=None, unit_hint=None, unit_suffix_hint=None):
    """Parse one or more row tokens as a single explicit value cell."""
    if not tokens:
        return None, None
    texts = [_token_text(t) for t in tokens if _token_text(t)]
    if not texts:
        return None, None
    joined = "".join(texts)
    stripped = _strip_value_annotations(joined)
    candidates = []
    if stripped and unit_hint and unit_hint in VALUE_KINDS:
        if kind_hint is None or kind_hint == unit_hint:
            if re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", stripped):
                candidates.append(
                    stripped + (unit_suffix_hint or _unit_suffix(unit_hint))
                )
    candidates.extend([joined, stripped])
    for candidate in candidates:
        if not candidate:
            continue
        desc = describe_value_token(candidate)
        if desc and desc["explicit"]:
            if kind_hint and kind_hint not in desc["compatible_kinds"]:
                continue
            return (joined if candidate != joined else candidate), desc
    # Exactly one token may be an explicit value while the other tokens are
    # non-numeric annotations such as "(bothsupplies)" or parenthetical notes.
    value_candidates = []
    for token in tokens:
        text = _token_text(token)
        if not text:
            continue
        desc = describe_value_token(text)
        if desc and desc["explicit"]:
            if kind_hint and kind_hint not in desc["compatible_kinds"]:
                continue
            value_candidates.append((text, desc))
    if len(value_candidates) == 1:
        other_texts = [t for t in texts if t != value_candidates[0][0]]
        if any(re.search(r"\d", t) for t in other_texts):
            return None, None
        if any(_UNCERTAIN_ROW_RE.search(t) for t in other_texts):
            return None, None
        return value_candidates[0]
    return None, None


def _row_kind_hint(designator):
    text = str(designator or "").strip().upper()
    if text.startswith("R"):
        return "R"
    if text.startswith("C"):
        return "C"
    if text.startswith("L"):
        return "L"
    return None


def _parse_table_row_tokens(tokens, unit_hint=None, unit_suffix_hint=None):
    """Parse one table line into (designator, raw_value, desc) pairs or none."""
    tokens = sorted(tokens, key=lambda t: t["bbox"][0])
    if not tokens:
        return []
    texts = [_token_text(t) for t in tokens]
    # Single-cell explicit row such as "R1 = 10k" or "R1 10k".
    if len(tokens) == 1:
        text = texts[0]
        match = re.fullmatch(
            r"\s*([A-Za-z][A-Za-z0-9]{0,8})\s*(?:=|:|\s)\s*(.+?)\s*", text
        )
        if match and _generic_designator(match[1]):
            designator, value_text = match.groups()
            kind_hint = _row_kind_hint(designator)
            raw, desc = _parse_row_value_cell(
                [{"text": value_text, "bbox": tokens[0]["bbox"]}],
                kind_hint,
                unit_hint,
                unit_suffix_hint,
            )
            if desc:
                return [(designator, raw, desc)]
        return []
    # Join cell text for uncertainty checks.
    row_text = " ".join(texts)
    if _UNCERTAIN_ROW_RE.search(row_text):
        return []
    designator_indices = [
        idx for idx, text in enumerate(texts) if _generic_designator(text)
    ]
    if not designator_indices:
        return []
    pairs = []
    for pos, idx in enumerate(designator_indices):
        designator = texts[idx]
        next_idx = designator_indices[pos + 1] if pos + 1 < len(designator_indices) else len(tokens)
        value_tokens = [
            tokens[k]
            for k in range(idx + 1, next_idx)
            if _token_text(tokens[k]) and _token_text(tokens[k]) != designator
        ]
        # Also allow columns where a value token is left of the designator if
        # no value follows it (some tables use Value | Component ordering).
        if not value_tokens and idx > 0:
            prev_idx = designator_indices[pos - 1] if pos > 0 else -1
            value_tokens = [
                tokens[k]
                for k in range(prev_idx + 1, idx)
                if _token_text(tokens[k]) and _token_text(tokens[k]) != designator
            ]
        if not value_tokens:
            continue
        kind_hint = _row_kind_hint(designator)
        raw, desc = _parse_row_value_cell(
            value_tokens, kind_hint, unit_hint, unit_suffix_hint
        )
        if not desc:
            continue
        # Reject rows that contain more than one explicit value anywhere in
        # their value cell (alternatives, ranges, multiple columns).
        combined_value_text = " ".join(_token_text(t) for t in value_tokens)
        if _count_value_like(combined_value_text) > 1:
            stripped = _strip_value_annotations(combined_value_text)
            if _count_value_like(stripped) > 1:
                continue
        pairs.append((designator, raw, desc))
    return pairs


def extract_value_tables(labels, *, context_labels=None, join_labels=True):
    """Extract local explicit Component/Value tables from printed labels.

    Returns a list of table dicts with ``bbox``, ``rows`` (accepted pairings),
    ``ambiguous_designators`` (conflicting rows) and ``source_ids``.
    """
    if not labels:
        return []
    tokens = join_component_labels(labels) if join_labels else list(labels)
    # Work with normalized token dicts (bbox tuple, text).
    normalized = []
    for position, token in enumerate(tokens):
        text = str(token.get("text", "")).strip()
        if not text:
            continue
        normalized.append(
            {
                **token,
                "text": text,
                "bbox": tuple(float(v) for v in token["bbox"]),
                "id": token.get("id", position),
            }
        )
    lines = _group_lines(normalized)
    tables = []
    used_header_indices = set()
    for header_index, header_line in enumerate(lines):
        if header_index in used_header_indices:
            continue
        if _line_has_forbidden_context(header_line):
            continue
        designator_headers = []
        value_headers = []
        unit_hint = None
        unit_suffix_hint = None
        for token in header_line["tokens"]:
            token_text = _token_text(token)
            is_des, is_val, combined, hint = _header_roles(token_text)
            suffix_hint = _header_unit_suffix(token_text)
            if is_des and is_val and combined:
                designator_headers.append(token)
                value_headers.append(token)
                unit_hint = unit_hint or hint
                unit_suffix_hint = unit_suffix_hint or suffix_hint
            elif is_des:
                designator_headers.append(token)
                unit_hint = unit_hint or hint
            elif is_val:
                value_headers.append(token)
                unit_hint = unit_hint or hint
                unit_suffix_hint = unit_suffix_hint or suffix_hint
        if not designator_headers or not value_headers:
            continue
        # Header must not look like an ordinary prose sentence.
        header_text = " ".join(_token_text(t) for t in header_line["tokens"])
        if len(header_line["tokens"]) > 8 or len(header_text) > 80:
            continue
        header_bbox = header_line["bbox"]
        x_min = min(t["bbox"][0] for t in designator_headers + value_headers) - 45.0
        x_max = max(t["bbox"][2] for t in designator_headers + value_headers) + 240.0
        rows = []
        ambiguous = {}
        rejected_rows = []
        table_tokens = list(header_line["tokens"])
        block_boxes = [header_bbox]
        last_center = header_line["center"]
        line_height = max(6.0, header_line["height"])
        data_lines = []
        for line in lines[header_index + 1 :]:
            vertical_gap = last_center - line["center"]
            if vertical_gap <= 0:
                continue
            if vertical_gap > max(30.0, 3.4 * line_height):
                break
            line_text = " ".join(_token_text(t) for t in line["tokens"])
            if re.match(r"(?i)^\s*(?:table|figure|fig\.)\s*\d", line_text):
                break
            line_tokens = [
                t for t in line["tokens"] if x_min <= _bbox_center(t["bbox"])[0] <= x_max
            ]
            if not line_tokens:
                last_center = line["center"]
                continue
            if _line_has_forbidden_context(line):
                rejected_rows.append({"reason": "forbidden_context", "text": line_text})
                break
            block_boxes.append(line["bbox"])
            table_tokens.extend(line_tokens)
            pairs = _parse_table_row_tokens(line_tokens, unit_hint, unit_suffix_hint)
            if pairs:
                data_lines.append(line)
                for designator, raw, desc in pairs:
                    key = designator.replace(" ", "").upper()
                    record = {
                        "designator": designator,
                        "value_text": raw,
                        "value": desc["value"],
                        "descriptor": desc,
                        "kind_hint": _row_kind_hint(designator),
                        "unit_hint": unit_hint,
                        "unit_suffix_hint": unit_suffix_hint,
                        "bbox": _round_bbox(line["bbox"]),
                        "token_bbox": _round_bbox(
                            next(
                                t["bbox"]
                                for t in line_tokens
                                if designator in _token_text(t)
                            )
                        ),
                        "source_ids": sorted(
                            {
                                sid
                                for token in line_tokens
                                for sid in token.get("source_ids", [token.get("id")])
                                if sid is not None
                            }
                        ),
                        "fragments": [
                            frag
                            for token in line_tokens
                            for frag in token.get("fragments", [])
                        ],
                    }
                    previous = next(
                        (
                            row
                            for row in rows
                            if row["designator"].replace(" ", "").upper() == key
                        ),
                        None,
                    )
                    if previous is not None:
                        if previous["value"] != record["value"]:
                            ambiguous[key] = {
                                "designator": designator,
                                "values": [previous["value"], record["value"]],
                            }
                            rows = [
                                row
                                for row in rows
                                if row["designator"].replace(" ", "").upper() != key
                            ]
                        continue
                    if key in ambiguous:
                        ambiguous[key]["values"].append(record["value"])
                        continue
                    rows.append(record)
            elif line_tokens:
                # Keep scanning short annotation/blank rows below the header;
                # stop on a clear section heading.  Do not extend the table
                # bbox over unrelated prose.
                if len(line_text) > 80 and not re.search(r"\d", line_text):
                    break
            last_center = line["center"]
        if not rows and not ambiguous:
            continue
        # Table bbox includes header and every scanned row/cell (including
        # option rows that were rejected), but not the caption below it.
        table_bbox = tuple(_bbox_union(block_boxes))
        # Context labels near the table are checked for example/answer/student
        # wording, which must never become grounded printed values.
        all_context = list(context_labels or [])
        if context_labels is None:
            all_context = [ln for ln in normalized if ln not in header_line["tokens"]]
            # Only inspect labels close to the table box.
            all_context = [
                token
                for token in all_context
                if _bbox_gap(tuple(token["bbox"]), table_bbox) <= 42.0
            ]
        context_banned = False
        context_texts = []
        for token in all_context:
            text = _token_text(token)
            if not text:
                continue
            if _bbox_gap(tuple(token["bbox"]), table_bbox) <= 42.0:
                context_texts.append(text)
                if _FORBIDDEN_CONTEXT_RE.search(text):
                    context_banned = True
                    break
        if context_banned:
            continue
        source_ids = sorted(
            {
                sid
                for token in table_tokens
                for sid in token.get("source_ids", [token.get("id")])
                if sid is not None
            }
        )
        tables.append(
            {
                "bbox": _round_bbox(table_bbox),
                "rows": rows,
                "ambiguous_designators": ambiguous,
                "rejected_rows": rejected_rows,
                "header": header_text,
                "unit_hint": unit_hint,
                "unit_suffix_hint": unit_suffix_hint,
                "context": context_texts[:12],
                "source_ids": source_ids,
            }
        )
        used_header_indices.add(header_index)
    return tables


# ---------------------------------------------------------------------------
# Component attribution
# ---------------------------------------------------------------------------


def _nearest_component(item, components, kinds, *, tie_margin=2.5):
    """Return (distance, index) only when one compatible component is closest."""
    label_box = tuple(float(v) for v in item["bbox"])
    scored = []
    for ci, component in enumerate(components):
        if component.get("kind") not in kinds:
            continue
        box = _component_bbox(component)
        if box is None:
            continue
        dx = max(0.0, box[0] - label_box[2], label_box[0] - box[2])
        dy = max(0.0, box[1] - label_box[3], label_box[1] - box[3])
        dist = math.hypot(dx, dy)
        limit = max(36.0, 1.8 * max(box[2] - box[0], box[3] - box[1]))
        if dist <= limit:
            scored.append((dist, ci))
    if not scored:
        return None
    scored.sort(key=lambda row: row[0])
    if len(scored) > 1:
        margin = max(tie_margin, 0.12 * scored[0][0])
        if scored[1][0] - scored[0][0] < margin:
            return None
    return scored[0][0], scored[0][1]


def _designator_evidence(item, text):
    return {
        "kind": "printed_designator",
        "text": text,
        "label": text,
        "bbox": _round_bbox(item["bbox"]),
        "source_ids": list(item.get("source_ids", [])),
        "fragments": list(item.get("fragments", [])),
    }


def _value_evidence(item, value, *, method="adjacent", extra=None):
    record = {
        "kind": "printed_value",
        "text": item.get("text", ""),
        "label": item.get("text", ""),
        "value": value,
        "bbox": _round_bbox(item["bbox"]),
        "source_ids": list(item.get("source_ids", [])),
        "fragments": list(item.get("fragments", [])),
        "method": method,
    }
    if extra:
        record.update(extra)
    return record


def _table_row_evidence(row, table, designator):
    fragments = row.get("fragments") or []
    return {
        "kind": "printed_value",
        "text": row.get("value_text", ""),
        "label": row.get("value_text", ""),
        "value": row.get("value"),
        "bbox": row.get("bbox"),
        "source_ids": list(row.get("source_ids", [])),
        "fragments": fragments,
        "method": "table",
        "designator": designator,
        "table_header": table.get("header", ""),
        "table_bbox": table.get("bbox"),
    }


def _box_locality_limit(box):
    if not box:
        return 150.0
    w = max(0.0, box[2] - box[0])
    h = max(0.0, box[3] - box[1])
    return max(150.0, 0.5 * max(w, h))


def attach_printed_labels(
    components,
    labels,
    *,
    tables=None,
    context_labels=None,
    figure_bbox=None,
):
    """Attach unique printed designators and evidence-backed values.

    Components are updated in place and the claimed designator mapping is
    returned (same shape as the vector engine helper).
    """
    for component in components:
        component.pop("_value_claims", None)
        component.pop("_ambiguous_value", None)
        component.pop("_value_conflict", None)
        component["_printed_id"] = (
            component.get("_printed_id") or component.get("designator")
        )
        component["_printed_value"] = None
        component["_value_evidence"] = []
        component["_designator_evidence"] = None
        component["_printed_evidence"] = []

    joined = join_component_labels(labels)
    label_ids = {item.get("id") for item in joined}
    del label_ids
    auto_tables = extract_value_tables(labels, context_labels=context_labels)
    if tables is None:
        local_tables = auto_tables
    else:
        local_tables = list(tables) + auto_tables
    # Deduplicate tables produced both by the page mapping and local labels.
    deduped_tables = []
    seen_tables = set()
    for table in local_tables:
        key = (
            tuple(round(v, 1) for v in table.get("bbox") or ()),
            tuple(
                (row.get("designator"), row.get("value"))
                for row in table.get("rows", [])
            ),
        )
        if key in seen_tables:
            continue
        seen_tables.add(key)
        deduped_tables.append(table)
    local_tables = deduped_tables

    # --- Printed designators -------------------------------------------------
    id_hits = []
    for label_index, item in enumerate(joined):
        text = str(item.get("text", "")).strip()
        if not text or len(text) > 10:
            continue
        for kind, pattern in ID_PATTERNS.items():
            if re.fullmatch(pattern, text):
                near = _nearest_component(item, components, (kind,))
                if near is not None:
                    dist, ci = near
                    id_hits.append((dist, ci, text, kind, label_index))
                break
    id_hits.sort(key=lambda row: row[0])
    claimed_components = {}
    used_labels = set()
    for dist, ci, text, kind, label_index in id_hits:
        del dist, kind
        if label_index in used_labels or ci in claimed_components:
            continue
        used_labels.add(label_index)
        claimed_components[ci] = (text, joined[label_index])
    for ci, (text, item) in claimed_components.items():
        if not components[ci].get("_printed_id"):
            components[ci]["_printed_id"] = text
        components[ci]["_designator_evidence"] = _designator_evidence(item, text)
    claimed_id_map = {ci: text for ci, (text, _) in claimed_components.items()}
    for ci, component in enumerate(components):
        if component.get("_designator_evidence"):
            component["_printed_evidence"].append(component["_designator_evidence"])

    # --- Adjacent printed values --------------------------------------------
    # component index -> list of claim dicts
    claims = defaultdict(list)
    accepted_values = {}
    evidence_by_component = defaultdict(list)
    ambiguous_components = set()
    conflict_components = set()
    for item in joined:
        text = str(item.get("text", "")).strip()
        if not text or not re.search(r"\d", text):
            continue
        desc = describe_value_token(text)
        if desc is None or not desc["explicit"]:
            continue
        if desc["forced_kind"]:
            kinds = (desc["forced_kind"],)
        else:
            kinds = tuple(k for k in desc["compatible_kinds"] if k in VALUE_KINDS)
        if not kinds:
            continue
        near = _nearest_component(item, components, kinds)
        if near is None:
            continue
        dist, ci = near
        value = desc["value"]
        if value.startswith("-"):
            continue
        claim = {
            "component_index": ci,
            "component_kind": components[ci].get("kind"),
            "value": value,
            "text": text,
            "method": "adjacent",
            "distance": round(float(dist), 3),
            "bbox": _round_bbox(item["bbox"]),
            "source_ids": list(item.get("source_ids", [])),
            "accepted": False,
        }
        claims[ci].append(claim)
        item["_claimed_value"] = True
        # Resolve multiple hits for the same component conservatively.
        distinct = {entry["value"] for entry in claims[ci]}
        if len(distinct) > 1:
            ambiguous_components.add(ci)
            conflict_components.add(ci)
            accepted_values.pop(ci, None)
            evidence_by_component.pop(ci, None)
            continue
        if ci in ambiguous_components:
            continue
        accepted_values[ci] = value
        evidence_by_component[ci] = [
            _value_evidence(item, value, method="adjacent")
        ]
        claim["accepted"] = True

    # --- Local table associations -------------------------------------------
    if components:
        if figure_bbox is not None:
            locality_box = tuple(float(v) for v in figure_bbox)
        else:
            locality_box = _bbox_union(
                [_component_bbox(c) for c in components if _component_bbox(c)]
            )
        locality_limit = _box_locality_limit(locality_box)
    else:
        locality_box = None
        locality_limit = 0.0
    for table in local_tables:
        table_box = table.get("bbox")
        if not table_box or not components:
            continue
        table_box = tuple(float(v) for v in table_box)
        if locality_box is not None and _bbox_gap(table_box, locality_box) > locality_limit:
            continue
        table_header = str(table.get("header", "") or "")
        # Designators listed as ambiguous/conflicting rows mark their matching
        # local component ambiguous instead of choosing an arbitrary value.
        for key, conflict in (table.get("ambiguous_designators") or {}).items():
            del key
            designator = str(conflict.get("designator", "")).strip()
            if not designator:
                continue
            targets = [
                ci
                for ci, component in enumerate(components)
                if component.get("kind") in VALUE_KINDS
                and str(component.get("_printed_id") or "").replace(" ", "").upper()
                == designator.replace(" ", "").upper()
            ]
            if len(targets) == 1:
                ci = targets[0]
                ambiguous_components.add(ci)
                conflict_components.add(ci)
                accepted_values.pop(ci, None)
                evidence_by_component.pop(ci, None)
                claims[ci].append(
                    {
                        "component_index": ci,
                        "value": None,
                        "text": "/".join(conflict.get("values", [])),
                        "method": "table",
                        "accepted": False,
                        "conflict": True,
                    }
                )
        for row in table.get("rows", []):
            designator = str(row.get("designator", "")).strip()
            if not designator:
                continue
            targets = [
                ci
                for ci, component in enumerate(components)
                if component.get("kind") in VALUE_KINDS
                and str(component.get("_printed_id") or "").replace(" ", "").upper()
                == designator.replace(" ", "").upper()
            ]
            if len(targets) != 1:
                # Unknown or shared designator across diagrams: never borrow.
                continue
            ci = targets[0]
            component = components[ci]
            kind = component.get("kind")
            parsed = None
            row_descriptor = row.get("descriptor") or {}
            if (
                row_descriptor.get("explicit")
                and row_descriptor.get("value")
                and kind in row_descriptor.get("compatible_kinds", ())
            ):
                parsed = {"value": row_descriptor["value"], "explicit": True}
            if parsed is None:
                raw_text = str(row.get("value_text", ""))
                unit_hint_row = row.get("unit_hint") or table.get("unit_hint")
                suffix_row = row.get("unit_suffix_hint") or table.get("unit_suffix_hint")
                stripped_raw = _strip_value_annotations(raw_text)
                attempts = []
                if (
                    unit_hint_row == kind
                    and suffix_row
                    and re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", stripped_raw)
                ):
                    attempts.append(stripped_raw + suffix_row)
                attempts.extend([raw_text, stripped_raw])
                for candidate in attempts:
                    if not candidate:
                        continue
                    attempt = parse_component_value(candidate, kind)
                    if attempt is not None and attempt["explicit"]:
                        parsed = attempt
                        break
            if parsed is None:
                # A table column header carrying a unit can make a bare number
                # explicit, but only for a single unambiguous row value.
                unit_hint = row.get("unit_hint") or table.get("unit_hint")
                raw_text = str(row.get("value_text", "")).strip()
                suffix_hint = row.get("unit_suffix_hint") or table.get("unit_suffix_hint")
                if unit_hint == kind and re.fullmatch(
                    r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", raw_text
                ):
                    candidate = f"{raw_text}{suffix_hint or _unit_suffix(kind)}"
                    parsed = parse_component_value(candidate, kind)
                if parsed is None or not parsed["explicit"]:
                    continue
            value = parsed["value"]
            if value.startswith("-"):
                continue
            claim = {
                "component_index": ci,
                "component_kind": kind,
                "value": value,
                "text": row.get("value_text", ""),
                "method": "table",
                "designator": designator,
                "table_header": table_header,
                "bbox": row.get("bbox"),
                "source_ids": list(row.get("source_ids", [])),
                "accepted": False,
            }
            claims[ci].append(claim)
            if ci in ambiguous_components:
                continue
            if ci in accepted_values and accepted_values[ci] != value:
                ambiguous_components.add(ci)
                conflict_components.add(ci)
                accepted_values.pop(ci, None)
                evidence_by_component.pop(ci, None)
                continue
            if ci not in accepted_values:
                accepted_values[ci] = value
            evidence_by_component[ci].append(
                _table_row_evidence(row, table, designator)
            )
            claim["accepted"] = True

    # --- Commit final values and evidence -----------------------------------
    for ci, component in enumerate(components):
        component["_value_claims"] = claims.get(ci, [])
        if ci in ambiguous_components:
            component["_ambiguous_value"] = True
            if ci in conflict_components:
                component["_value_conflict"] = True
            component["_printed_value"] = None
            component["_value_evidence"] = []
        elif ci in accepted_values:
            component["_printed_value"] = accepted_values[ci]
            component["_value_evidence"] = list(evidence_by_component.get(ci, []))
        else:
            component["_printed_value"] = None
            component["_value_evidence"] = []
        component["_printed_evidence"] = list(
            component.get("_value_evidence") or []
        ) + (
            [component["_designator_evidence"]]
            if component.get("_designator_evidence")
            else []
        )
    return claimed_id_map


# ---------------------------------------------------------------------------
# Figure/table locality hook
# ---------------------------------------------------------------------------


def map_tables_to_figures(tables, figures, *, radius=150.0, tie_margin=10.0):
    """Map each local table to at most one nearby figure (unique nearest).

    ``figures`` is a sequence of bboxes (or dicts with ``bbox``).  Figures
    whose bbox is essentially the table's own bordered grid are skipped as
    recipients while still acting as the table's evidence source.
    """
    figure_boxes = []
    for figure in figures:
        if isinstance(figure, dict):
            box = figure.get("bbox")
        else:
            box = figure
        figure_boxes.append(tuple(float(v) for v in box) if box else None)
    mapping = defaultdict(list)
    for table in tables:
        if not table.get("rows") and not table.get("ambiguous_designators"):
            continue
        table_box = tuple(float(v) for v in table.get("bbox") or ())
        if len(table_box) != 4:
            continue
        table_area = max(1.0, _bbox_area(table_box))
        candidates = []
        for index, figure_box in enumerate(figure_boxes):
            if figure_box is None:
                continue
            overlap = _bbox_overlap_area(table_box, figure_box)
            containing = overlap / table_area >= 0.55
            gap = _bbox_gap(table_box, figure_box)
            if gap <= radius:
                candidates.append((gap, index, containing))
        if not candidates:
            continue
        # If the table grid itself became a (non-electrical) figure, prefer a
        # nearby schematic figure over that container.  If the only candidate
        # is a schematic containing the table, keep it.
        non_containing = [row for row in candidates if not row[2]]
        if non_containing:
            candidates = non_containing
        candidates.sort(key=lambda row: row[0])
        if len(candidates) > 1 and candidates[1][0] - candidates[0][0] < tie_margin:
            continue
        mapping[candidates[0][1]].append(table)
    return mapping


# Conventional aliases for callers/tests.
normalize_component_value = normalize_value
parse_value_token = describe_value_token
join_fragments = join_component_labels
attach_component_labels = attach_printed_labels

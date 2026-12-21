"""Evidence-grounded document context and cross-page component values.

This module is deliberately independent from the PDF geometry tracer.  It works
on page text (a list of page strings or raw PDF bytes) and optionally merges
circuit metadata supplied by an extractor.  Every extracted item carries the
shared evidence fields:

    source_page, source_text, figure_ref, evidence_type, confidence,
    ambiguity_reason, requires_instructor_confirmation

The main entry point is :func:`resolve_component_values`.  It links explicit
component/value tables to circuits across pages using figure references, table
references, qualification rows, section/experiment headings, and inheritance
instructions.  Proximity alone never enables a fill: uncertain links remain
suggestions and conflicts stay unresolved.

Usage example::

    from lab.document_context import resolve_component_values
    result = resolve_component_values(pdf_bytes)
    safe = result["component_values"]   # {circuit_key: {designator: value}}
    for suggestion in result["suggestions"]:
        print(suggestion["status"], suggestion["evidence"])
"""

from __future__ import annotations

import re
from collections import defaultdict

from . import value_evidence

EVIDENCE_FIELDS = (
    "source_page",
    "source_text",
    "figure_ref",
    "evidence_type",
    "confidence",
    "ambiguity_reason",
    "requires_instructor_confirmation",
)

FIGURE_WORD = r"(?:Figures?|Figs?\.?|Şekiller?|Şekil|Şek\.?)"
TABLE_WORD = r"(?:Table|Tablo)"
EXPERIMENT_WORD = r"(?:Experiment|Lab(?:oratory)?|Deney|Laboratuvar)"

_DESIGNATOR_RE = re.compile(
    r"^(?:(?:R|C|L|D|Q|M|U|E|V|I|J|P)(?:[A-Za-z]{1,4}\d{0,3}|[A-Za-z]{0,4}\d{1,3}|[A-Za-z]{1,4})"
    r"|(?:IC|OP)\d{1,3})$"
)
_DESIGNATOR_LOOSE_RE = re.compile(r"^[A-Za-z]{1,5}\d{0,3}[A-Za-z]?$")


def _fold(text):
    """Case-fold ASCII/Turkish text for matching while keeping source text."""
    table = str.maketrans(
        {
            "İ": "i",
            "I": "i",
            "ı": "i",
            "Ç": "c",
            "ç": "c",
            "Ğ": "g",
            "ğ": "g",
            "Ö": "o",
            "ö": "o",
            "Ş": "s",
            "ş": "s",
            "Ü": "u",
            "ü": "u",
        }
    )
    return str(text or "").translate(table).lower()


def make_evidence(
    source_page,
    source_text,
    figure_ref=None,
    evidence_type="explicit_instruction",
    confidence=0.5,
    ambiguity_reason=None,
    requires_instructor_confirmation=False,
    **extra,
):
    """Build one JSON-serialisable evidence record with the shared fields."""
    try:
        page = int(source_page) if source_page is not None else None
    except (TypeError, ValueError):
        page = None
    try:
        conf = round(max(0.0, min(1.0, float(confidence))), 3)
    except (TypeError, ValueError):
        conf = 0.0
    item = {
        "source_page": page,
        "source_text": str(source_text or "").strip(),
        "figure_ref": str(figure_ref).strip() if figure_ref else None,
        "evidence_type": str(evidence_type or "explicit_instruction"),
        "confidence": conf,
        "ambiguity_reason": str(ambiguity_reason) if ambiguity_reason else None,
        "requires_instructor_confirmation": bool(requires_instructor_confirmation),
    }
    item.update({k: v for k, v in extra.items() if k not in item})
    return item


CONFIDENCE_CATEGORIES = ("explicit", "derived", "ambiguous", "conflicting")


def _clamp_confidence(value):
    try:
        return round(max(0.0, min(1.0, float(value))), 3)
    except (TypeError, ValueError):
        return None


def make_confidence_profile(
    *,
    explicit=None,
    derived=None,
    ambiguous=None,
    conflicting=None,
    overall=None,
    method="primary_evidence",
):
    """Keep explicit, derived, ambiguous and conflicting confidence separate.

    ``overall`` is the value exposed in top-level/evidence ``confidence``.
    When omitted it falls back to the minimum available component so derived,
    ambiguous or conflicting information never looks more certain than the
    parsing categories that produced it.
    """
    profile = {
        "explicit": _clamp_confidence(explicit),
        "derived": _clamp_confidence(derived),
        "ambiguous": _clamp_confidence(ambiguous),
        "conflicting": _clamp_confidence(conflicting),
        "method": str(method or "primary_evidence"),
    }
    resolved_overall = _clamp_confidence(overall)
    if resolved_overall is None:
        available = [
            profile[name]
            for name in CONFIDENCE_CATEGORIES
            if profile.get(name) is not None
        ]
        resolved_overall = min(available) if available else 0.5
    profile["overall"] = resolved_overall
    return profile


def _default_confidence_profile(record):
    confidence = _clamp_confidence(record.get("confidence"))
    if confidence is None:
        confidence = 0.5
    evidence_type = str(record.get("evidence_type") or "").lower()
    has_conflict = "conflict" in evidence_type or bool(record.get("conflicts"))
    has_ambiguity = any(
        token in evidence_type
        for token in (
            "ambiguous",
            "suggestion",
            "proximity",
            "unverified",
            "rejected",
            "example",
            "negated",
            "conditional",
            "warning",
        )
    ) or bool(record.get("requires_instructor_confirmation"))
    derived = "derived" in evidence_type or "inherited" in evidence_type or bool(
        record.get("derived_fields")
    )
    return make_confidence_profile(
        explicit=confidence if not (has_conflict or has_ambiguity) else None,
        derived=confidence if derived else None,
        ambiguous=confidence if has_ambiguity else None,
        conflicting=confidence if has_conflict else None,
        overall=confidence,
        method="default_primary_evidence",
    )


def ensure_evidence_fields(record, evidence=None, *, default_type="explicit_instruction", sync=True):
    """Fill missing top-level evidence fields and keep confidence consistent.

    Other top-level evidence fields may legitimately carry a more specific
    summary (for example a suggestion ambiguity reason) than the primary table
    evidence, so only missing fields are filled from the primary evidence.
    Confidence, however, must agree with the primary evidence item: the old
    implementation only filled missing keys, which let records initialized
    with ``confidence=0.0`` expose 0.0 while their evidence reported 0.9.
    """
    if not isinstance(record, dict):
        return record
    evidence_list = evidence
    if evidence_list is None:
        evidence_list = record.get("evidence") if isinstance(record.get("evidence"), list) else []
    if evidence and "evidence" not in record:
        record["evidence"] = list(evidence)
    primary = evidence_list[0] if evidence_list and isinstance(evidence_list[0], dict) else {}
    for field in EVIDENCE_FIELDS:
        if field not in record:
            if field in primary:
                record[field] = primary[field]
            elif field == "evidence_type":
                record[field] = default_type
            elif field == "confidence":
                record[field] = 0.5
            elif field == "requires_instructor_confirmation":
                record[field] = False
            else:
                record[field] = None
    if primary and sync and "confidence" in primary and primary["confidence"] is not None:
        record_conf = _clamp_confidence(record.get("confidence"))
        primary_conf = _clamp_confidence(primary["confidence"])
        if record_conf is None or (record_conf == 0.0 and primary_conf):
            record["confidence"] = primary_conf
        elif record_conf != primary_conf:
            # Record-level aggregation (e.g. a proximity suggestion with its
            # own lower confidence) is authoritative; reflect the same value
            # in the primary evidence item so both views agree.
            primary["confidence"] = record_conf
    if not isinstance(record.get("confidence_profile"), dict):
        record["confidence_profile"] = _default_confidence_profile(record)
    else:
        profile = dict(record["confidence_profile"])
        overall = _clamp_confidence(profile.get("overall"))
        if overall is None:
            overall = _clamp_confidence(record.get("confidence"))
        if overall is not None:
            profile["overall"] = overall
            record["confidence"] = overall
        for category in CONFIDENCE_CATEGORIES:
            if category in profile and profile[category] is not None:
                profile[category] = _clamp_confidence(profile[category])
        profile.setdefault("method", "primary_evidence")
        final_conf = _clamp_confidence(record.get("confidence"))
        if final_conf is not None:
            profile["overall"] = final_conf
        record["confidence_profile"] = profile
    return record


def normalize_pages(source):
    """Return a list of page text strings from PDF bytes, str, or page objects."""
    if isinstance(source, (bytes, bytearray)):
        from .assistant import page_text

        return list(page_text(bytes(source)))
    if isinstance(source, str):
        if "\f" in source:
            return source.split("\f")
        return [source]
    if isinstance(source, dict):
        if isinstance(source.get("pages"), (list, tuple)):
            return normalize_pages(list(source["pages"]))
        if "text" in source:
            return [str(source.get("text") or "")]
        return [str(source)]
    pages = []
    for page in source or []:
        if isinstance(page, str):
            pages.append(page)
        elif isinstance(page, dict):
            pages.append(str(page.get("text") or page.get("content") or ""))
        else:
            pages.append(str(page))
    return pages


# ---------------------------------------------------------------------------
# Reference helpers
# ---------------------------------------------------------------------------


def canonical_figure_ref(number, suffix=None):
    number = str(number or "").strip()
    suffix = str(suffix or "").strip().lower()
    if suffix.startswith("(") and suffix.endswith(")"):
        suffix = suffix[1:-1]
    return f"Figure {number}" + (f"({suffix})" if suffix else "")


def figure_parts(ref):
    """Return (number, suffix) from a figure ref like 'Fig. 2(a)'."""
    match = re.search(r"(?i)\b" + FIGURE_WORD + r"\s*(\d+)\s*(?:([A-Za-z])\b|\(([A-Za-z0-9]+)\))?", str(ref or ""))
    if not match:
        return None, None
    number = match.group(1)
    suffix = (match.group(2) or match.group(3) or "").lower()
    return number, suffix


def find_figure_refs(text):
    """Find figure references, including plural lists and ranges."""
    if not text:
        return []
    src = str(text)
    pattern = re.compile(
        r"(?i)(?<![A-Za-z])" + FIGURE_WORD + r"\s*(\d+)\s*(?:([A-Za-z])\b|\(([A-Za-z0-9]+)\))?"
    )
    refs = []
    occupied = []
    for match in pattern.finditer(src):
        start, end = match.span()
        if any(not (end <= a or start >= b) for a, b in occupied):
            continue
        number = match.group(1)
        suffix = (match.group(2) or match.group(3) or "").lower()
        refs.append(
            {
                "ref": canonical_figure_ref(number, suffix),
                "number": number,
                "suffix": suffix,
                "text": match.group(0),
                "start": start,
                "end": end,
            }
        )
        occupied.append((start, end))
        # Plural continuation: Figures 1 and 2, Figs. 1, 2, Figure 1-3.
        rest = src[end:]
        cont = re.match(
            r"(?i)^((?:\s*(?:,|and|&|ve|to)\s*(?:" + FIGURE_WORD + r")?\s*\d+[A-Za-z]?(?:\([A-Za-z0-9]+\))?)+)",
            rest,
        )
        if not cont:
            continue
        offset = end
        for piece in re.finditer(
            r"(?i)(?:,|and|&|ve|to)\s*(?:" + FIGURE_WORD + r")?\s*(\d+)([A-Za-z])?(?:\(([A-Za-z0-9]+)\))?",
            cont.group(1),
        ):
            number2 = piece.group(1)
            suffix2 = (piece.group(2) or piece.group(3) or "").lower()
            piece_start = offset + piece.start()
            piece_end = offset + piece.end()
            refs.append(
                {
                    "ref": canonical_figure_ref(number2, suffix2),
                    "number": number2,
                    "suffix": suffix2,
                    "text": piece.group(0).strip(),
                    "start": piece_start,
                    "end": piece_end,
                }
            )
            occupied.append((piece_start, piece_end))
        del offset
    # Preserve document order and remove duplicate spans.
    refs.sort(key=lambda item: item["start"])
    seen = set()
    unique = []
    for ref in refs:
        key = (ref["start"], ref["end"], ref["ref"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(ref)
    return unique


def find_table_refs(text):
    if not text:
        return []
    src = str(text)
    refs = []
    seen = set()
    for match in re.finditer(
        r"(?i)(?<![A-Za-z])" + TABLE_WORD
        + r"\s*(?P<number>\d+[A-Za-z]?|[IVXLC]+)(?![A-Za-z0-9])",
        src,
    ):
        number = match.group("number").upper()
        key = (number, match.start())
        if key in seen:
            continue
        seen.add(key)
        refs.append(
            {
                "ref": f"Table {number}",
                "number": number,
                "text": match.group(0),
                "start": match.start(),
                "end": match.end(),
            }
        )
    return refs


def find_experiment_refs(text):
    if not text:
        return []
    refs = []
    for match in re.finditer(
        r"(?i)(?<![A-Za-z])" + EXPERIMENT_WORD + r"\s*[#:]?\s*(\d+[A-Za-z]?)?", str(text)
    ):
        number = match.group(1)
        if not number:
            continue
        refs.append(
            {
                "ref": f"{match.group(0).split()[0]} {number}",
                "number": number.upper(),
                "text": match.group(0),
            }
        )
    return refs


def find_value_mentions(text):
    """Yield (start, end, raw, normalized) explicit values in text."""
    src = str(text or "")
    pattern = re.compile(
        r"(?i)(?<![A-Za-z0-9.])"
        r"([+-]?(?:\d+[A-Za-z]\d{1,3}|\d+(?:\.\d+)?|\.\d+)"
        r"(?:\s*(?:meg|[pnumkKMGT\u00b5\u03bcu])?)?"
        r"\s*(?:\u03a9|\u2126|ohms?|[FH]|Vpp|Vrms|Vp|V)?)"
        r"(?![A-Za-z0-9])"
    )
    for match in pattern.finditer(src):
        raw = match.group(1)
        desc = value_evidence.describe_value_token(raw)
        yield match.start(1), match.end(1), raw, desc["value"] if desc else None


# ---------------------------------------------------------------------------
# Line, heading, and sentence preparation
# ---------------------------------------------------------------------------


_RUNNING_HEADER_RES = (
    re.compile(r"(?i)^\s*Page\s+\d+\s+of\s+\d+\s*$"),
    re.compile(r"(?i)^\s*\d+\s+of\s+\d+\s*$"),
    re.compile(r"^\s*[A-Za-z0-9_]+\s+\d{1,2}/\d{1,2}/\d{2,4}\s+\d{1,2}:\d{2}\s*$"),
)

_KNOWN_HEADING_WORDS = {
    "abstract",
    "objective",
    "objectives",
    "introduction",
    "theoretical background",
    "theory",
    "background",
    "requirements",
    "components",
    "equipment",
    "materials",
    "procedure",
    "experimental procedure",
    "prelab",
    "prelab design project",
    "pre-lab",
    "design project",
    "measurements",
    "measurement",
    "observations",
    "discussion",
    "questions",
    "conclusion",
    "conclusions",
    "references",
    "appendix",
    "analysis",
    "setup",
    "simulation",
    "results",
    "report",
    "homework",
    "step",
    "steps",
    "amac",
    "giris",
    "teori",
    "gereksinimler",
    "bilesenler",
    "malzemeler",
    "prosedur",
    "deneysel prosedur",
    "on hazirlik",
    "tasarim",
    "olcumler",
    "olcum",
    "tartisma",
    "sorular",
    "sonuc",
    "ek",
    "deney",
    "bolum",
    "kisim",
    "adim",
    "odev",
}


def _is_running_header(text):
    return any(pattern.match(str(text or "")) for pattern in _RUNNING_HEADER_RES)


_IMPERATIVE_STARTS = {
    "apply", "set", "change", "replace", "remove", "measure", "record", "observe",
    "connect", "calculate", "determine", "short", "disconnect", "repeat", "use", "plot",
    "capture", "save", "design", "choose", "select", "increase", "reduce", "decrease",
    "find", "build", "construct", "explain", "compare", "discuss", "adjust", "tune",
    "apply", "uygula", "ayarla", "değiştir", "degistir", "kaldır", "kaldir", "ölç", "olc",
    "hesapla", "tasarla", "seç", "sec", "artır", "artir", "azalt", "bul", "kur", "çiz", "ciz",
}


def _title_like_heading(title, *, use_known=True):
    text = str(title or "").strip(" .:-–—")
    if not text:
        return False
    folded_title = re.sub(r"[^a-z ]+", " ", _fold(text))
    folded_title = re.sub(r"\s+", " ", folded_title).strip()
    if use_known and any(
        folded_title == keyword or folded_title.startswith(keyword + " ")
        for keyword in _KNOWN_HEADING_WORDS
        if len(keyword) > 2
    ):
        return True
    words = re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü0-9][A-Za-zÇĞİÖŞÜçğıöşü0-9\-–—/()]*", text)
    if not words or len(words) > 12:
        return False
    first = _fold(words[0]).strip(".,:;")
    if first in _IMPERATIVE_STARTS:
        return False
    minor = {
        "a", "an", "the", "of", "and", "or", "for", "to", "in", "on", "with", "by",
        "from", "vs", "ve", "ile", "için", "icin", "de", "da",
    }
    significant = [w for w in words if _fold(w) not in minor]
    if not significant:
        return False
    title_case = all(
        (w[:1].isupper() or w.isupper()) for w in significant if any(ch.isalpha() for ch in w)
    )
    all_caps = all(
        w.isupper() for w in significant if any(ch.isalpha() for ch in w)
    )
    return bool(title_case or all_caps)


def _heading_info(text):
    raw = str(text or "").strip()
    if not raw or len(raw) > 120:
        return None
    folded = _fold(raw)
    # Numbered headings: 1. Objective, 5.1 DC Bias
    match = re.match(r"^(\d+(?:\.\d+)*)\.?\s+(.{2,90})$", raw)
    if match and ("." in match.group(1) or "." in raw[: len(match.group(1)) + 2] or ")" in raw[:8]):
        number, title = match.groups()
        if not re.search(r"\b(?:Hz|kHz|MHz|V|mV|Ω|ohm|µF|uF|nF|pF)\b", title):
            if (
                not re.search(r"[=|]", title)
                and len(title.split()) <= 14
                and _title_like_heading(title)
            ):
                return {
                    "number": number,
                    "title": title.strip(" .:-"),
                    "kind": "section",
                    "level": 1 + number.count("."),
                }
    match = re.match(r"^(\d+(?:\.\d+)*)\)\s+(.{2,90})$", raw)
    if match:
        number, title = match.groups()
        if (
            not re.search(r"[=|]", title)
            and len(title.split()) <= 14
            and _title_like_heading(title)
        ):
            return {
                "number": number,
                "title": title.strip(" .:-"),
                "kind": "section",
                "level": 1 + number.count("."),
            }
    # Named experiment/lab headings.
    match = re.match(
        r"(?i)^(Experiment|Lab(?:oratory)?|Deney|Laboratuvar)\s*"
        r"(?:(?:No\.?\s*)?(\d+[A-Za-z]?)\s*[:\-–—.]?|[:\-–—.])\s*(.*)$",
        raw,
    )
    if match:
        prefix, number, title = match.groups()
        if not re.search(r"(?i)\bPage\s+\d+", raw) and len(raw.split()) <= 14:
            return {
                "number": number,
                "title": (title or prefix).strip(" .:-"),
                "kind": "experiment",
                "level": 0,
            }
    # Lettered subsections.
    match = re.match(r"^([A-Z])[.)]\s+(.{2,90})$", raw)
    if match:
        letter, title = match.groups()
        if (
            len(title.split()) <= 12
            and not re.search(r"[=|]", title)
            and _title_like_heading(title)
        ):
            return {
                "number": letter,
                "title": title.strip(" .:-"),
                "kind": "section",
                "level": 2,
            }
    # Part / Section / Bölüm / Adım headings.
    match = re.match(
        r"(?i)^(Part|Section|Bölüm|Bolum|Kısım|Kisim|Step|Adım|Adim)\s+([A-Za-z0-9]+)\s*[:\-–—.]?\s*(.*)$",
        raw,
    )
    if match:
        prefix, number, title = match.groups()
        if len(raw.split()) <= 14 and (not title.strip() or _title_like_heading(title)):
            return {
                "number": number,
                "title": (title or f"{prefix} {number}").strip(" .:-"),
                "kind": "section",
                "level": 1 if prefix.lower() in ("step", "adim", "adım") else 2,
            }
    # Known keyword headings at line start.
    folded_words = re.sub(r"[^a-z ]+", " ", folded)
    folded_words = re.sub(r"\s+", " ", folded_words).strip()
    for keyword in sorted(_KNOWN_HEADING_WORDS, key=len, reverse=True):
        if folded_words == keyword:
            return {"number": None, "title": raw.strip(" .:-"), "kind": "section", "level": 1}
        if folded_words.startswith(keyword + " "):
            remainder = folded_words[len(keyword) :].strip()
            if remainder and not re.match(
                r"^(?:are|is|were|was|can|should|must|will|be|to|of|in|on|with|and|or)\b", remainder
            ):
                # A sentence that merely starts with a keyword such as
                # "Giriş empedansını ... hesaplayın." is body text, not a
                # section heading.  Multi-word keyword headings still need a
                # title-like remainder (Title Case / ALL CAPS).
                if len(remainder.split()) <= 8 and _title_like_heading(
                    raw, use_known=False
                ):
                    return {
                        "number": None,
                        "title": raw.strip(" .:-"),
                        "kind": "section",
                        "level": 1,
                    }
    return None


def _section_summary(heading):
    return {
        "id": heading["id"],
        "title": heading["title"],
        "number": heading.get("number"),
        "kind": heading.get("kind"),
        "level": heading.get("level"),
        "page": heading["page"],
        "text": heading["source_text"],
    }


def _experiment_identity(section_path):
    for heading in reversed(section_path or []):
        if heading.get("kind") == "experiment":
            title = heading.get("title") or ""
            number = heading.get("number")
            key = f"{_fold(title)}|{str(number or '').upper()}"
            return {
                "id": f"experiment:{heading.get('page')}:{heading.get('number')}:{title}",
                "key": key,
                "title": title,
                "number": number,
            }
    return None


def _prepare_lines(pages):
    lines = []
    for page_index, page_text in enumerate(pages, 1):
        raw_lines = str(page_text or "").splitlines()
        for line_index, raw in enumerate(raw_lines):
            text = raw.strip()
            lines.append(
                {
                    "page": page_index,
                    "line": line_index,
                    "text": text,
                    "raw": raw,
                    "blank": not bool(text),
                    "running_header": bool(text and _is_running_header(text)),
                    "order": len(lines),
                }
            )
    stack = []
    headings = []
    next_heading_id = 1
    for record in lines:
        heading = (
            None
            if record["blank"] or record["running_header"]
            else _heading_info(record["text"])
        )
        if heading:
            level = int(heading.get("level") or 1)
            while stack and int(stack[-1].get("level") or 1) >= level:
                stack.pop()
            heading_record = {
                "id": next_heading_id,
                "number": heading.get("number"),
                "title": heading.get("title") or record["text"].strip(" .:-"),
                "kind": heading.get("kind") or "section",
                "level": level,
                "page": record["page"],
                "line": record["line"],
                "order": record["order"],
                "source_page": record["page"],
                "source_text": record["text"],
                "figure_ref": None,
                "evidence_type": "heading",
                "confidence": 0.9,
                "ambiguity_reason": None,
                "requires_instructor_confirmation": False,
            }
            next_heading_id += 1
            stack.append(heading_record)
            headings.append(heading_record)
            record["heading"] = heading_record
        section_path = [_section_summary(item) for item in stack]
        record["section_path"] = section_path
        record["section_id"] = section_path[-1]["id"] if section_path else None
        record["experiment"] = _experiment_identity(section_path)
    return lines, headings


_ABBREVIATIONS = {
    "fig",
    "figs",
    "table",
    "tab",
    "eq",
    "eqs",
    "no",
    "vol",
    "approx",
    "about",
    "ca",
    "e.g",
    "i.e",
    "vs",
    "dr",
    "mr",
    "mrs",
    "ms",
    "prof",
    "sec",
    "ch",
    "p",
    "pp",
    "vb",
    "örn",
    "ör",
    "yak",
    "şek",
    "tab",
    "den",
    "no",
}


def split_sentences(text):
    """Split a paragraph into sentences without breaking decimals or Fig. 2."""
    src = re.sub(r"\s+", " ", str(text or "")).strip()
    if not src:
        return []
    pieces = []
    start = 0
    for match in re.finditer(r"[.!?]+\s+", src):
        boundary_start, boundary_end = match.span()
        prefix = src[start:boundary_start]
        # Decimal numbers: 0.5, 3.14
        if boundary_start > 0 and src[boundary_start - 1].isdigit() and boundary_end < len(src) and src[boundary_end].isdigit():
            continue
        token_match = re.search(r"([A-Za-zÇĞİÖŞÜçğıöşü.]+)$", prefix)
        token = (token_match.group(1) if token_match else "").strip(".").lower()
        if token in _ABBREVIATIONS:
            continue
        if len(token) == 1 and token.isalpha():
            continue
        piece = src[start:boundary_end].strip()
        if piece:
            pieces.append(piece)
        start = boundary_end
    tail = src[start:].strip()
    if tail:
        pieces.append(tail)
    return pieces


_BULLET_RE = re.compile(
    r"^(?:[•●▪◦*\-–—]\s+|\(?[a-zA-Z0-9]{1,3}[.)]\s+|\d+[.)]\s+|Step\s+\d+[.:]\s*|Adım\s+\d+[.:]\s*)"
)


def extract_units(source, *, skip_table_rows=True):
    """Return sentence/instruction units with page, order and section metadata."""
    pages = normalize_pages(source)
    lines, headings = _prepare_lines(pages)
    tables = _extract_tables_from_prepared(lines, headings)
    consumed = set()
    if skip_table_rows:
        for table in tables:
            consumed.update(range(table.get("_start_order", -1), table.get("_end_order", -1) + 1))
        # Table metadata contains internal orders; clean these private fields later.
    figure_lines = _figure_definition_line_orders(lines)
    units = []
    page_texts = {}
    for record in lines:
        page_texts[record["page"]] = page_texts.get(record["page"], "")
    # Work page by page to avoid joining text across page breaks.
    by_page = defaultdict(list)
    for record in lines:
        by_page[record["page"]].append(record)
    for page_number in sorted(by_page):
        page_lines = by_page[page_number]
        buffer = []
        buffer_meta = None
        buffer_kind = "prose"

        def flush():
            nonlocal buffer, buffer_meta, buffer_kind
            if not buffer:
                return
            block_text = " ".join(part for part in buffer if part).strip()
            if block_text:
                sentences = split_sentences(block_text)
                for sentence in sentences:
                    units.append(
                        {
                            "page": page_number,
                            "order": buffer_meta["order"],
                            "line": buffer_meta["line"],
                            "text": sentence,
                            "raw_text": block_text,
                            "kind": buffer_kind,
                            "section_path": buffer_meta["section_path"],
                            "section_id": buffer_meta["section_id"],
                            "experiment": buffer_meta["experiment"],
                            "figure_refs": find_figure_refs(sentence),
                            "table_refs": find_table_refs(sentence),
                            "experiment_refs": find_experiment_refs(sentence),
                        }
                    )
            buffer = []
            buffer_meta = None
            buffer_kind = "prose"

        for record in page_lines:
            if record["blank"]:
                flush()
                continue
            if record["running_header"]:
                flush()
                continue
            if record.get("heading"):
                flush()
                continue
            if record["order"] in consumed:
                flush()
                continue
            if record["order"] in figure_lines and _is_caption_line(record["text"]):
                flush()
                continue
            text = record["text"]
            bullet_match = _BULLET_RE.match(text)
            if bullet_match:
                flush()
                buffer_kind = "bullet"
                buffer_meta = record
                buffer.append(text)
                continue
            if not buffer:
                buffer_meta = record
                buffer_kind = "prose"
            buffer.append(text)
            # Single-line captions and short imperative lines usually end with
            # punctuation; if so flush now to preserve source page/line ties.
            if text.endswith((".", "!", "?", ":")):
                flush()
        flush()
    for unit in units:
        ensure_evidence_fields(
            unit,
            [
                make_evidence(
                    unit["page"],
                    unit["text"],
                    unit["figure_refs"][0]["ref"] if len(unit.get("figure_refs") or []) == 1 else None,
                    "source_text",
                    0.9,
                )
            ],
        )
        unit.pop("evidence", None)
    return units, headings, tables, lines


def _clean_table_internal_fields(tables):
    for table in tables:
        for key in list(table):
            if key.startswith("_"):
                table.pop(key, None)
    return tables


# ---------------------------------------------------------------------------
# Figure definitions
# ---------------------------------------------------------------------------


_CAPTION_RE = re.compile(
    r"^(?:Figure|Fig\.?|Şekil|Şek\.?)\s*(\d+)\s*(?:([A-Za-z])\b|\(([A-Za-z0-9]+)\))?\s*[:.\-–—]?\s*(.*)$",
    re.I,
)
_CAPTION_REFERENCE_VERBS = re.compile(
    r"(?i)^(?:shows?|illustrates?|depicts?|presents?|compares?|is|are|was|were|can\s+be|"
    r"gives?|contains?|lists?|summarizes?|below|above|following)\b"
)
_TABLE_SCOPE_WORDS = re.compile(
    r"(?i)\b(?:component\s+values?|values?\s+for|table|tablo|bileşen\s+değerleri|değerleri|"
    r"değerler|fixed\s+values?|nominal\s+values?)\b"
)
_CIRCUIT_WORDS = re.compile(
    r"(?i)\b(?:circuit|schematic|amplifier|filter|stage|network|rectifier|oscillator|"
    r"regulator|devre|şema|yükselteç|filtre|kat|ağ|doğrultucu|oslatör)\b"
)


def _is_caption_line(text):
    match = _CAPTION_RE.match(str(text or "").strip())
    if not match:
        return False
    rest = (match.group(4) or "").strip()
    if rest and _CAPTION_REFERENCE_VERBS.match(rest):
        return False
    if rest and _TABLE_SCOPE_WORDS.search(rest) and not _CIRCUIT_WORDS.search(rest):
        return False
    return True


def _figure_definition_line_orders(lines):
    orders = set()
    for record in lines:
        if record["blank"] or record["running_header"]:
            continue
        if _is_caption_line(record["text"]):
            orders.add(record["order"])
    return orders


def extract_figure_definitions(source):
    """Extract circuit candidates from figure caption/definition lines."""
    pages = normalize_pages(source)
    lines, _headings = _prepare_lines(pages)
    circuits = []
    for record in lines:
        if record["blank"] or record["running_header"]:
            continue
        if not _is_caption_line(record["text"]):
            continue
        match = _CAPTION_RE.match(record["text"])
        if not match:
            continue
        number = match.group(1)
        suffix = (match.group(2) or match.group(3) or "").lower()
        title = (match.group(4) or "").strip(" .:-–—")
        if not title:
            # A caption split over two lines: use the next short description.
            for later in lines[record["order"] + 1 : record["order"] + 4]:
                if later["blank"] or later["page"] != record["page"]:
                    continue
                candidate = later["text"]
                if (
                    candidate
                    and len(candidate) <= 100
                    and not _CAPTION_RE.match(candidate)
                    and not re.match(r"(?i)^(?:Table|Tablo)\b", candidate)
                    and not _heading_info(candidate)
                    and not _looks_like_table_row(candidate)
                ):
                    title = candidate.strip(" .:-–—")
                break
        canonical = canonical_figure_ref(number, suffix)
        evidence = make_evidence(
            record["page"],
            record["text"],
            canonical,
            "figure_caption",
            0.92,
        )
        circuit = {
            "key": f"figure:{canonical}@p{record['page']}l{record['line']}",
            "id": f"figure:{canonical}@p{record['page']}l{record['line']}",
            "figure_ref": canonical,
            "figure_number": number,
            "figure_suffix": suffix,
            "page": record["page"],
            "line": record["line"],
            "order": record["order"],
            "title": title,
            "caption_text": record["text"],
            "source_page": evidence["source_page"],
            "source_text": evidence["source_text"],
            "evidence_type": evidence["evidence_type"],
            "confidence": evidence["confidence"],
            "ambiguity_reason": None,
            "requires_instructor_confirmation": False,
            "section_path": record["section_path"],
            "section_id": record["section_id"],
            "experiment": record.get("experiment"),
            "evidence": [evidence],
        }
        circuits.append(circuit)
    circuits.sort(key=lambda item: (item["page"], item["line"]))
    return circuits


# ---------------------------------------------------------------------------
# Component/value table extraction from page text
# ---------------------------------------------------------------------------


_DESIGNATOR_HEADER_WORDS = {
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
    "bilesen",
    "bilesenler",
    "eleman",
    "elemanlar",
    "parca",
    "parcalar",
    "gosterim",
    "isim",
    "ad",
}
_VALUE_HEADER_WORDS = {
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
    "deger",
    "degerler",
    "degerleri",
    "degerini",
    "degeri",
    "anma",
    "direnc",
    "kapasitans",
    "enduktans",
}
_TABLE_CAPTION_RE = re.compile(
    r"^(?:Table|Tablo)\s*(\d+[A-Za-z]?|[IVXLC]+)(?![A-Za-z0-9])\s*[.:\-–—]?\s*(.*)$",
    re.I,
)
_TABLE_SCOPE_RE = re.compile(
    r"(?i)(?:^|\b)(?:component\s+values?|values?\s+for|fixed\s+values?|nominal\s+values?|"
    r"bileşen\s+değerleri|değerleri|değerler)(?:\s|$|:)"
)


def _header_roles(text):
    raw = str(text or "").strip()
    if not raw or len(raw) > 90:
        return False
    if _TABLE_CAPTION_RE.match(raw) or _CAPTION_RE.match(raw):
        return False
    if find_figure_refs(raw) or find_table_refs(raw):
        return False
    if raw.rstrip().endswith(":"):
        return False
    folded = _fold(raw)
    tokens = re.findall(r"[a-z]+", folded)
    if not tokens or len(tokens) > 6:
        return False
    if any(token in {"for", "of", "the", "circuit", "circuits", "figure", "figures", "devre", "sekil", "şekil"} for token in tokens):
        return False
    has_des = any(token in _DESIGNATOR_HEADER_WORDS for token in tokens)
    has_val = any(token in _VALUE_HEADER_WORDS for token in tokens)
    # "Component Values Device Parameters..." is a worksheet header, not a
    # two-column component table.
    if has_des and has_val and any(
        token in {"parameters", "voltages", "currents", "amplifier"} for token in tokens
    ):
        return False
    return has_des and has_val


def _is_table_header_text(text):
    return _header_roles(text)


def _is_designator_token(text):
    token = str(text or "").strip()
    if not token or len(token) < 2:
        return False
    if _DESIGNATOR_RE.fullmatch(token):
        return True
    # Table-only labels such as Cbyp, Rload, Ri, RREF, Q1.  Require an uppercase
    # leading kind letter (or an embedded digit, e.g. r1) so ordinary words like
    # "den" or "rekans" are not treated as component designators.
    if token[0] not in "RCLDQMUEIJP" and not (
        token[0].upper() in "RCLDQMUEIJP" and any(ch.isdigit() for ch in token)
    ):
        return False
    if any(ch.isdigit() for ch in token):
        return bool(re.fullmatch(r"(?i)[RCLDQMUEIJP][A-Za-z0-9]{1,7}", token))
    if token[0] in "VIJP":
        return False
    return bool(re.fullmatch(r"[RCLDQMUE][A-Za-z]{1,4}", token))


def _looks_like_table_row(text):
    return _parse_text_table_row(text) is not None


def _parse_value_cell(raw):
    text = str(raw or "").strip()
    if not text:
        return None
    # Remove a leading parenthetical note such as "(both supplies)".
    cleaned = re.sub(r"^\([^)]*\)\s*", "", text).strip()
    # Strip harmless trailing tolerance/power/package annotations.
    cleaned = re.sub(r"(?i)\s*(?:±|\+/-)?\s*\d+(?:\.\d+)?\s*%\s*$", "", cleaned).strip()
    cleaned = re.sub(r"\s*\(\d{2,4}\)\s*$", "", cleaned).strip()
    cleaned = cleaned.rstrip(".,;")
    desc = value_evidence.describe_value_token(cleaned)
    if desc is None:
        return None
    return desc


def _parse_text_table_row(text):
    raw = str(text or "").strip()
    if not raw or len(raw) > 120:
        return None
    if _is_table_header_text(raw):
        return None
    if _TABLE_CAPTION_RE.match(raw) or _CAPTION_RE.match(raw):
        return None
    folded = _fold(raw)
    # Reject obvious prose sentences.
    if len(raw.split()) > 9 or raw.endswith((".", "?", "!")) and len(raw.split()) > 5:
        return None
    condition = None
    match_for = re.match(
        r"(?i)^For\s+(.+?)\s+([A-Za-z][A-Za-z0-9]{1,8})\s*[:=]\s*(.+)$", raw
    )
    if match_for:
        condition, designator, rest = match_for.groups()
    else:
        match = re.match(
            r"^([A-Za-z][A-Za-z0-9]{1,8})(?:\s*\([^)]*\))?\s*(?:=|:|-|–|—|\s)\s*(.+)$",
            raw,
        )
        if not match:
            return None
        designator, rest = match.groups()
    if not _is_designator_token(designator):
        return None
    # Skip lines that are mostly prose (e.g., "Figure 2 shows ...").
    rest_clean = rest.strip()
    if not rest_clean:
        return None
    if not re.search(r"[\d?]", rest_clean) and not re.search(
        r"(?i)choose|select|design|student|seç|belirle|tasar|belirtilmemiş|unspecified|not specified",
        rest_clean,
    ):
        return None
    # Also reject if designator is actually an English word like "In" / "For".
    if designator[:1].islower() and len(designator) > 2:
        return None
    del folded
    value_text = rest_clean
    status = "value"
    ambiguity_reason = None
    canonical = None
    kind_hint = designator[0].upper() if designator[0].upper() in "RCL" else None
    lower_val = _fold(value_text)
    if re.search(r"(?i)\?|not\s+specified|unspecified|tbd|n/a|belirtilmemiş|belirtilmedi", value_text):
        status = "student_choice"
        ambiguity_reason = "value_not_specified"
    elif re.search(
        r"(?i)\b(?:choose|select|design|student|to\s+be\s+chosen|your\s+choice|calculate|"
        r"compute|determine|suitable|seç|seçin|belirle|belirleyin|tasar|tasarla|öğrenci|hesapla|uygun)\b",
        lower_val,
    ):
        status = "student_choice"
        ambiguity_reason = "student_must_choose_value"
    elif re.search(
        r"(?i)(?:\bor\b|\bveya\b|[,;/]|\bbetween\b|\bto\b|\bfrom\b.*\bto\b|\baralığında\b|"
        r"±|\+/-|\d+[A-Za-z\u00b5\u03bc\u03a9]*\s*[-–—]\s*\d+)",
        lower_val,
    ):
        status = "choice"
        ambiguity_reason = "multiple_or_range_values"
    elif re.search(
        r"(?i)(?:~|≈|approx|approximately|about|around|roughly|typical|suggested|recommended|"
        r"starting|e\.g\.|for\s+example|yaklaşık|yaklasik|örnek|ornek)",
        lower_val,
    ):
        status = "suggestion"
        ambiguity_reason = "approximate_or_suggested_value"
    parsed = _parse_value_cell(value_text)
    if status == "value":
        if parsed is None:
            return None
        canonical = parsed["value"]
        if kind_hint and kind_hint not in parsed["compatible_kinds"]:
            status = "ambiguous"
            ambiguity_reason = "value_kind_conflicts_with_designator"
            canonical = None
        elif canonical.startswith("-"):
            status = "ambiguous"
            ambiguity_reason = "negative_printed_component_value"
            canonical = None
    elif parsed is not None and status == "suggestion":
        canonical = None  # never auto-apply suggested values
    return {
        "designator": designator,
        "raw_value": value_text,
        "value": canonical,
        "suggested_value": parsed["value"] if parsed is not None and status != "value" else None,
        "status": status,
        "ambiguity_reason": ambiguity_reason,
        "condition": condition.strip() if condition else None,
    }


def _is_scope_or_caption_line(text):
    raw = str(text or "").strip()
    if not raw or len(raw) > 180:
        return False
    if _TABLE_CAPTION_RE.match(raw):
        return True
    folded = _fold(raw)
    if not _TABLE_SCOPE_RE.search(raw) and not re.search(r"(?i)values?|değer", folded):
        return False
    return bool(find_figure_refs(raw) or raw.endswith(":") or "for " in folded or "için" in folded or "icin" in folded)


def _context_is_example_or_answer(texts):
    joined = " ".join(str(t or "").strip() for t in texts if str(t or "").strip())
    if not joined:
        return False
    patterns = (
        r"(?i)\bexample\s+(?:values?|answers?|table|circuit|solution)\b",
        r"(?i)\bexamples?\s*:",
        r"(?i)\banswer\s+key\b",
        r"(?i)\banswers?\s*:",
        r"(?i)\bsolutions?\s*:",
        r"(?i)\bworked\s+(?:example|solution)\b",
        r"(?i)\breference\s+answers?\b",
        r"(?i)\börnek\s+(?:değer|çözüm|cevap)\b",
        r"(?i)\bcevap\s+anahtarı\b",
        r"(?i)\bçözüm(?:ler)?\s*:",
        r"(?i)^\s*(?:example|örnek|answers?|cevaplar?|solution|çözüm)\b",
    )
    for line in join_texts_lines(texts):
        if any(re.search(pattern, line) for pattern in patterns):
            return True
    return False


def join_texts_lines(texts):
    return [str(t or "").strip() for t in texts if str(t or "").strip()]


def _extract_tables_from_prepared(lines, headings):
    tables = []
    line_count = len(lines)
    consumed = set()

    def next_nonblank(index, limit=3):
        for offset in range(1, limit + 1):
            j = index + offset
            if j >= line_count:
                return None
            if lines[j]["blank"]:
                continue
            if lines[j]["running_header"]:
                continue
            return j
        return None

    for i, record in enumerate(lines):
        if i in consumed or record["blank"] or record["running_header"]:
            continue
        if record.get("heading"):
            continue
        text = record["text"]
        scope_line_indexes=[]
        header_index=None
        mode=None
        if _is_table_header_text(text):
            header_index=i
            mode="header"
            # An immediately preceding scope/caption line (no blank between) is
            # part of the same table block if it explicitly refers to values.
            for j in range(i-1, max(-1,i-4), -1):
                prev=lines[j]
                if prev["blank"] or prev.get("heading") or prev["page"]!=record["page"]:
                    if prev["blank"]:
                        break
                    continue
                if j in consumed:
                    break
                if _TABLE_CAPTION_RE.match(prev["text"]) or _is_scope_or_caption_line(prev["text"]):
                    scope_line_indexes.append(j)
                break
        else:
            nxt=next_nonblank(i,2)
            if nxt is not None and not lines[nxt].get("heading"):
                nxt_is_header=_is_table_header_text(lines[nxt]["text"])
                nxt_is_row=_looks_like_table_row(lines[nxt]["text"])
                if (_TABLE_CAPTION_RE.match(text) or _is_scope_or_caption_line(text)) and (nxt_is_header or nxt_is_row):
                    mode="scope"
                    scope_line_indexes.append(i)
                    if nxt_is_header:
                        header_index=nxt
                elif _is_table_header_text(text):
                    header_index=i
                    mode="header"
        if mode is None:
            continue
        # Preceding adjacent scope/caption line for a header started table.
        if mode=="header" and scope_line_indexes:
            scope_line_indexes.sort()
        header_text = lines[header_index]["text"] if header_index is not None else None
        parse_start = (header_index if header_index is not None else scope_line_indexes[-1]) + 1
        rows = []
        row_line_indexes=[]
        last_row=None
        caption_after=None
        j=parse_start
        blanks=0
        pending_caption_indexes=[]
        while j < line_count:
            current=lines[j]
            if current["page"] != record["page"] and current["page"] > record["page"] + 1:
                break
            if current["blank"]:
                blanks+=1
                if blanks>1 and rows:
                    # Peek for a caption directly following one blank.
                    peek=next_nonblank(j,1)
                    if peek is not None and _TABLE_CAPTION_RE.match(lines[peek]["text"]):
                        j=peek
                        continue
                    break
                j+=1
                continue
            if current["running_header"]:
                j+=1
                continue
            if current.get("heading"):
                break
            caption_match=_TABLE_CAPTION_RE.match(current["text"])
            if caption_match:
                if rows:
                    caption_after=current["text"]
                    pending_caption_indexes.append(j)
                    j+=1
                    break
                break
            if _is_table_header_text(current["text"]):
                if rows:
                    break
                j+=1
                continue
            if current["page"] != record["page"]:
                break
            row=_parse_text_table_row(current["text"])
            if row is not None:
                if _context_is_example_or_answer([current["text"]]):
                    # Keep row info but mark context; whole table rejected later.
                    row["_row_example_context"]=True
                rows.append(row)
                row_line_indexes.append(j)
                last_row=row
                blanks=0
                j+=1
                continue
            # Continuation of a choice row ("or 0.047uF", "veya 10k").
            if last_row is not None and re.match(r"(?i)^\s*(?:or|veya|and|ve|/|,)\b", current["text"]):
                last_row["raw_value"] = (last_row["raw_value"]+" "+current["text"]).strip()
                last_row["status"]="choice"
                last_row["value"]=None
                last_row["ambiguity_reason"]="multiple_or_range_values"
                row_line_indexes.append(j)
                j+=1
                continue
            if rows:
                # Non-row trailing note before caption: stop scanning.
                break
            # Header/scope followed by unrelated text: not a table.
            rows=[]
            break
        if not rows:
            continue
        # Use a caption immediately after the rows if present; also allow a
        # table caption before the header.
        scope_texts=[]
        for idx in scope_line_indexes:
            scope_texts.append(lines[idx]["text"])
        if caption_after:
            scope_texts.append(caption_after)
        if header_text:
            scope_texts.append(header_text)
        # Preceding scope line without blank before a header may be at i-1;
        # collect direct caption/scope line if not included already.
        if mode=="header":
            prev_idx=i-1
            if prev_idx>=0 and not lines[prev_idx]["blank"] and prev_idx not in scope_line_indexes:
                prev_text=lines[prev_idx]["text"]
                if _TABLE_CAPTION_RE.match(prev_text) or _is_scope_or_caption_line(prev_text):
                    scope_line_indexes.append(prev_idx)
                    scope_texts.insert(0,prev_text)
        table_caption=None
        table_number=None
        caption_title=""
        for text_piece in scope_texts:
            cap=_TABLE_CAPTION_RE.match(text_piece)
            if cap:
                table_caption=text_piece
                table_number=cap.group(1).upper()
                caption_title=cap.group(2).strip()
                break
        # Figure/experiment references in the table scope/caption only.
        scope_figure_refs=[]
        for text_piece in scope_texts:
            if header_text and text_piece==header_text:
                continue
            for ref in find_figure_refs(text_piece):
                if ref["ref"] not in scope_figure_refs:
                    scope_figure_refs.append(ref["ref"])
        scope_experiment_refs=[]
        for text_piece in scope_texts:
            for ref in find_experiment_refs(text_piece):
                if ref["ref"] not in scope_experiment_refs:
                    scope_experiment_refs.append(ref["ref"])
        # Context lines near the table block for example/answer/student checks.
        context_lines=list(scope_texts)
        context_lines.extend(lines[idx]["text"] for idx in row_line_indexes[:2])
        start_order=min([lines[idx]["order"] for idx in scope_line_indexes+([header_index] if header_index is not None else [])+row_line_indexes] or [record["order"]])
        end_order=max([lines[idx]["order"] for idx in scope_line_indexes+([header_index] if header_index is not None else [])+row_line_indexes] or [record["order"]])
        for offset in range(-2,3):
            for anchor in (start_order,end_order):
                idx=anchor+offset
                if 0<=idx<line_count and not lines[idx]["blank"] and lines[idx]["page"]==record["page"]:
                    if lines[idx]["text"] not in context_lines:
                        context_lines.append(lines[idx]["text"])
        hidden_context=_context_is_example_or_answer(context_lines)
        for heading in record["section_path"]:
            if _context_is_example_or_answer([heading.get("title") or ""]):
                hidden_context=True
        # Table-level evidence: prefer a line with an explicit figure ref.
        primary_text=rows[0]["designator"]+" "+rows[0]["raw_value"]
        primary_type="table_header"
        primary_conf=0.9
        for text_piece in scope_texts:
            if header_text and text_piece==header_text:
                continue
            if find_figure_refs(text_piece):
                primary_text=text_piece
                primary_type="explicit_figure_reference"
                primary_conf=0.94
                break
            if _TABLE_CAPTION_RE.match(text_piece):
                primary_text=text_piece
                primary_type="table_caption"
                primary_conf=0.88
        if hidden_context:
            primary_type="rejected_example_or_answer_context"
            primary_conf=0.2
        figure_ref_primary=scope_figure_refs[0] if len(scope_figure_refs)==1 else None
        evidence=make_evidence(
            record["page"],
            primary_text,
            figure_ref_primary,
            primary_type,
            primary_conf,
            "example_or_answer_context" if hidden_context else (None if len(scope_figure_refs)<=1 else "multiple_scope_figure_references"),
            bool(hidden_context or len(scope_figure_refs)>1),
        )
        # Attach row evidence fields.
        row_confidence = 0.92 if not hidden_context else 0.2
        for row in rows:
            row_status=row["status"]
            row_requires=row_status in ("ambiguous","suggestion") or len(scope_figure_refs) > 1
            row_evidence=make_evidence(
                record["page"],
                f"{row['designator']} {row['raw_value']}",
                figure_ref_primary,
                "explicit_table_value" if row_status=="value" else f"table_{row_status}",
                row_confidence if row_status=="value" else min(0.6,row_confidence),
                (None if figure_ref_primary else ("multiple_scope_figure_references" if len(scope_figure_refs)>1 else None))
                if row_status=="value"
                else row.get("ambiguity_reason"),
                row_requires or hidden_context,
            )
            row.update(
                {
                    "source_page": row_evidence["source_page"],
                    "source_text": row_evidence["source_text"],
                    "figure_ref": row_evidence["figure_ref"],
                    "evidence_type": row_evidence["evidence_type"],
                    "confidence": row_evidence["confidence"],
                    "ambiguity_reason": row_evidence["ambiguity_reason"],
                    "requires_instructor_confirmation": row_evidence["requires_instructor_confirmation"],
                    "evidence": [row_evidence],
                }
            )
        table_record={
            "id": f"table:p{record['page']}:l{record['line']}:{len(tables)+1}",
            "key": f"table:p{record['page']}:l{record['line']}:{len(tables)+1}",
            "page": record["page"],
            "line": record["line"],
            "order": min(lines[idx]["order"] for idx in row_line_indexes),
            "header": header_text,
            "table_ref": f"Table {table_number}" if table_number else None,
            "table_number": table_number,
            "caption": table_caption,
            "title": caption_title,
            "scope_text": " ".join(scope_texts),
            "scope_figure_refs": scope_figure_refs,
            "scope_experiment_refs": scope_experiment_refs,
            "section_path": record["section_path"],
            "section_id": record["section_id"],
            "experiment": record.get("experiment"),
            "rows": rows,
            "rejected_example_or_answer": hidden_context,
            "rejected": bool(hidden_context),
            "source_page": evidence["source_page"],
            "source_text": evidence["source_text"],
            "figure_ref": evidence["figure_ref"],
            "evidence_type": evidence["evidence_type"],
            "confidence": evidence["confidence"],
            "ambiguity_reason": evidence["ambiguity_reason"],
            "requires_instructor_confirmation": evidence["requires_instructor_confirmation"],
            "evidence": [evidence],
            "_start_order": start_order,
            "_end_order": end_order,
            "_consumed_indexes": sorted(
                set(scope_line_indexes + row_line_indexes + pending_caption_indexes + ([header_index] if header_index is not None else []))
            ),
        }
        tables.append(table_record)
        for idx in table_record["_consumed_indexes"]:
            consumed.add(idx)
    tables.sort(key=lambda item: (item["page"], item["line"]))
    return tables


# ---------------------------------------------------------------------------
# Change / inheritance instruction parsing
# ---------------------------------------------------------------------------


_CHANGE_VALUE_RE = (
    r"([+-]?(?:\d+[A-Za-z]\d{1,3}|\d+(?:\.\d+)?|\.\d+)"
    r"(?:\s*(?:meg|[pnumkKMGT\u00b5\u03bcu])?)?"
    r"\s*(?:\u03a9|\u2126|ohms?|[FH])?)(?![A-Za-z0-9])"
)
_DESIGNATOR_CAPTURE = r"([A-Za-z]{1,5}\d{0,3}[A-Za-z]?)"


def _normalize_component_change_value(raw, designator):
    desc = value_evidence.describe_value_token(raw)
    if desc is not None and desc["explicit"]:
        return desc["value"]
    kind = str(designator or "")[:1].upper()
    if kind in value_evidence.VALUE_KINDS:
        parsed = value_evidence.parse_component_value(raw, kind)
        if parsed is not None and parsed["explicit"]:
            return parsed["value"]
    return None


def parse_component_changes(text):
    """Parse explicit component replacement/value changes (EN/TR)."""
    sentence = str(text or "")
    if not sentence:
        return []
    results = []

    def add_change(designator, raw_value, phrase, change_type="set_value", *, matched_text=None, old_value=None):
        if not _is_designator_token(designator):
            return
        value = _normalize_component_change_value(raw_value, designator)
        if value is None:
            return
        if value.startswith("-"):
            return
        results.append(
            {
                "type": change_type,
                "component": designator,
                "value": value,
                "raw_value": raw_value.strip(),
                "old_value": old_value,
                "phrase": phrase.strip() if phrase else sentence.strip(),
                "matched_text": matched_text or sentence.strip(),
            }
        )

    # Replace/change X from old to new.
    for match in re.finditer(
        r"(?i)\b(?:replace|change|swap|update)\s+" + _DESIGNATOR_CAPTURE + r"\s+from\s+"
        + _CHANGE_VALUE_RE + r"\s+to\s+" + _CHANGE_VALUE_RE,
        sentence,
    ):
        designator, old_raw, new_raw = match.groups()
        add_change(designator, new_raw, sentence, matched_text=match.group(0), old_value=old_raw.strip())

    # Replace/change X with/to Y.
    for match in re.finditer(
        r"(?i)\b(?:replace|change|swap|update|set|convert)\s+" + _DESIGNATOR_CAPTURE
        + r"\s+(?:with|to|by|for|as)\s+" + _CHANGE_VALUE_RE,
        sentence,
    ):
        designator, raw_value = match.groups()
        add_change(designator, raw_value, sentence, matched_text=match.group(0))

    # X is now / becomes / has been changed to Y.
    for match in re.finditer(
        r"(?i)\b" + _DESIGNATOR_CAPTURE
        + r"\s+(?:is|has\s+been|will\s+be|should\s+be)?\s*"
        r"(?:now|changed|updated|replaced|set|reduced|increased|becomes?|equals?)?\s*"
        r"(?:to|with|by|=)\s*" + _CHANGE_VALUE_RE,
        sentence,
    ):
        designator, raw_value = match.groups()
        add_change(designator, raw_value, sentence, matched_text=match.group(0))

    # X = Y / Use X = Y (bounded to designator-like names).
    for match in re.finditer(
        r"(?i)(?:^|[;,(]|\b(?:use|set|with|and|but|except)\s+)" + _DESIGNATOR_CAPTURE
        + r"\s*=\s*" + _CHANGE_VALUE_RE,
        sentence,
    ):
        designator, raw_value = match.groups()
        add_change(designator, raw_value, sentence, matched_text=match.group(0))

    # Turkish: R1'i 4.7k ile değiştir / R1 yerine 4.7k kullan / R1 değerini 4.7k yap.
    for match in re.finditer(
        r"(?i)(?<![A-Za-z0-9])" + _DESIGNATOR_CAPTURE
        + r"(?:'?y?[iıuü]|’?y?[ıiuü])?\s+" + _CHANGE_VALUE_RE
        + r"\s+(?:ile|yerine)\s*(?:değiştir\w*|kullan\w*|koy\w*|yap\w*|değiş\w*)?",
        sentence,
    ):
        designator, raw_value = match.groups()
        add_change(designator, raw_value, sentence, matched_text=match.group(0))
    for match in re.finditer(
        r"(?i)(?<![A-Za-z0-9])" + _DESIGNATOR_CAPTURE
        + r"(?:'?y?[iıuü]|’?y?[ıiuü])?\s+(?:değerini|degeri)?\s*" + _CHANGE_VALUE_RE
        + r"\s*(?:olarak|yap\w*|değiştir\w*|kullan\w*)?",
        sentence,
    ):
        designator, raw_value = match.groups()
        if re.search(r"(?i)\b(?:değiştir|kullan|yap|olarak)", sentence):
            add_change(designator, raw_value, sentence, matched_text=match.group(0))

    # Deduplicate by (component, value, matched_text).
    unique = []
    seen = set()
    for item in results:
        key = (item["component"].upper(), item["value"], item.get("old_value"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def _role_to_component(role_text, component_names):
    role = _fold(role_text)
    names = [str(name) for name in component_names or [] if str(name).strip()]
    if not names:
        return None
    if re.search(r"\b(?:bypass|decoupling|köprü|kopru|bypass)\b", role):
        matches = [n for n in names if re.search(r"(?i)(?:byp|bypass|dec)", n)]
        if len(matches) == 1:
            return matches[0]
        caps = [n for n in names if n[:1].upper() == "C"]
        if len(caps) == 1:
            return caps[0]
    if re.search(r"\b(?:load|yük|yuk)\b", role):
        matches = [n for n in names if re.search(r"(?i)(?:load|rl\b|r_l)", n)]
        if len(matches) == 1:
            return matches[0]
    if re.search(r"\b(?:input|giriş|giris)\b", role) and re.search(r"\b(?:cap|capacitor|kondansat|kondansatör)\b", role):
        matches = [n for n in names if re.search(r"(?i)(?:^cin|cci|c_in|input)", n)]
        if len(matches) == 1:
            return matches[0]
    if re.search(r"\b(?:output|çıkış|cikis)\b", role) and re.search(r"\b(?:cap|capacitor|kondansat|kondansatör)\b", role):
        matches = [n for n in names if re.search(r"(?i)(?:^cout|cco|c_out|output)", n)]
        if len(matches) == 1:
            return matches[0]
    if re.search(r"\b(?:feedback|geri\s+besleme)\b", role) and re.search(r"\b(?:resistor|direnç|direnc)\b", role):
        matches = [n for n in names if re.search(r"(?i)(?:^rf|feedback|r_f)", n)]
        if len(matches) == 1:
            return matches[0]
    return None


def _parse_component_actions(text, component_names=None):
    """Parse remove/short/disconnect/load actions from a sentence."""
    sentence = str(text or "")
    actions = []
    if not sentence:
        return actions
    # Explicit load disconnection.
    if re.search(r"(?i)\b(?:disconnect|remove|open(?:\s+circuit)?|detach)\s+(?:the\s+)?load\b", sentence) or re.search(
        r"(?i)\b(?:yükü|yuku)\s+(?:ayır|kaldır|çıkar|açık)", sentence
    ):
        mapped = _role_to_component("load", component_names)
        actions.append(
            {
                "type": "disconnect_load",
                "component": mapped,
                "role": "load",
                "value": None,
                "condition_changes": {"load_connected": False, "load_resistance_ohm": None},
                "phrase": sentence.strip(),
            }
        )
        return actions

    # Short circuit designator or role.
    for match in re.finditer(
        r"(?i)\b(?:short(?:\s+circuit)?|shorting|bypass)\s+(?:the\s+)?([A-Za-z][A-Za-z0-9_]{0,15})\b",
        sentence,
    ):
        token = match.group(1)
        if _is_designator_token(token):
            actions.append(
                {
                    "type": "short_component",
                    "component": token,
                    "value": "0",
                    "phrase": match.group(0).strip(),
                }
            )
    for match in re.finditer(
        r"(?i)\b(?:replace|change)\s+([A-Za-z][A-Za-z0-9_]{0,15})\s+with\s+(?:a\s+)?(?:wire|short)\b",
        sentence,
    ):
        token = match.group(1)
        if _is_designator_token(token):
            actions.append(
                {
                    "type": "short_component",
                    "component": token,
                    "value": "0",
                    "phrase": match.group(0).strip(),
                }
            )
    for match in re.finditer(
        r"(?i)" + _DESIGNATOR_CAPTURE + r"(?:'?[iıuü]|’?[iıuü])?\s+(?:kısa\s+devre|kisa devre)\s*(?:yap\w*|et\w*)?",
        sentence,
    ):
        token = match.group(1)
        if _is_designator_token(token):
            actions.append(
                {
                    "type": "short_component",
                    "component": token,
                    "value": "0",
                    "phrase": sentence.strip(),
                }
            )
    # Remove / delete / open / disconnect a designator.
    for match in re.finditer(
        r"(?i)\b(?:remove|delete|omit|open(?:\s+circuit)?|disconnect)\s+" + _DESIGNATOR_CAPTURE + r"\b",
        sentence,
    ):
        token = match.group(1)
        if _is_designator_token(token):
            actions.append(
                {
                    "type": "remove_component",
                    "component": token,
                    "value": None,
                    "phrase": match.group(0).strip(),
                }
            )
    for match in re.finditer(
        r"(?i)" + _DESIGNATOR_CAPTURE + r"(?:'?[iıuü]|’?[iıuü])?\s+(?:kaldır\w*|çıkar\w*|cikar\w*|ayır\w*|ayir\w*|açık\s+devre|acik devre)",
        sentence,
    ):
        token = match.group(1)
        if _is_designator_token(token):
            actions.append(
                {
                    "type": "remove_component",
                    "component": token,
                    "value": None,
                    "phrase": sentence.strip(),
                }
            )
    # Remove/bypass a role phrase ("Remove the bypass capacitor").
    role_match = re.search(
        r"(?i)\b(?:remove|delete|omit|disconnect|open(?:\s+circuit)?)\s+(?:the\s+)?"
        r"((?:bypass|decoupling|input|output|feedback|load)\s+"
        r"(?:capacitor|cap|resistor|resistance|network)?)\b",
        sentence,
    )
    if role_match:
        role = role_match.group(1)
        mapped = _role_to_component(role, component_names)
        if not any(action.get("component") == mapped and mapped for action in actions):
            actions.append(
                {
                    "type": "remove_component",
                    "component": mapped,
                    "role": role,
                    "value": None,
                    "phrase": role_match.group(0).strip(),
                }
            )
    role_match_tr = re.search(
        r"(?i)(?:bypass|köprü|kopru|giriş|giris|çıkış|cikis|geri\s+besleme)?\s*"
        r"(kondansat(?:ör|or)|diren(?:ç|c)|yük)\w*\s*(?:kaldır|çıkar|ayır|açık)",
        sentence,
    )
    if role_match_tr:
        phrase = role_match_tr.group(0)
        mapped = _role_to_component(phrase, component_names)
        if not any((action.get("component") == mapped and mapped) for action in actions):
            actions.append(
                {
                    "type": "remove_component",
                    "component": mapped,
                    "role": phrase,
                    "value": None,
                    "phrase": phrase.strip(),
                }
            )
    # Remove a role-like phrase with explicit article but unknown role name.
    if not actions:
        match = re.search(
            r"(?i)\b(?:remove|delete|disconnect)\s+(?:the\s+)?([a-zçğıöşü ]{3,35}?\b(?:capacitor|resistor|load|diode|transistor))\b",
            sentence,
        )
        if match:
            role = match.group(1).strip()
            mapped = _role_to_component(role, component_names)
            actions.append(
                {
                    "type": "remove_component",
                    "component": mapped,
                    "role": role,
                    "value": None,
                    "phrase": match.group(0).strip(),
                }
            )
    # Deduplicate.
    unique = []
    seen = set()
    for action in actions:
        key = (action.get("type"), action.get("component"), action.get("role"), action.get("value"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(action)
    return unique


def _parse_number_factor(text):
    words = {
        "one": 1,
        "two": 2,
        "three": 3,
        "four": 4,
        "five": 5,
        "six": 6,
        "seven": 7,
        "eight": 8,
        "nine": 9,
        "ten": 10,
        "half": 0.5,
        "bir": 1,
        "iki": 2,
        "üç": 3,
        "uc": 3,
        "dört": 4,
        "dort": 4,
        "beş": 5,
        "bes": 5,
        "altı": 6,
        "alti": 6,
        "yedi": 7,
        "sekiz": 8,
        "dokuz": 9,
        "on": 10,
        "yarı": 0.5,
        "yari": 0.5,
    }
    folded = _fold(text)
    match = re.search(r"(\d+(?:\.\d+)?)", folded)
    if match:
        return float(match.group(1))
    for word, value in words.items():
        if re.search(r"\b" + re.escape(word) + r"\b", folded):
            return float(value)
    return None


def parse_condition_actions(text):
    """Parse condition changes (frequency, load, amplitude factor, clipping)."""
    sentence = str(text or "")
    if not sentence:
        return []
    folded = _fold(sentence)
    actions = []

    # Frequency changes.
    freq_match = re.finditer(
        r"(?i)(\d+(?:\.\d+)?)\s*(GHz|MHz|kHz|Hz)\b", sentence
    )
    freq_tokens = []
    for match in freq_match:
        value = float(match.group(1))
        scale = {"ghz": 1e9, "mhz": 1e6, "khz": 1e3, "hz": 1.0}[match.group(2).lower()]
        freq_tokens.append((match.start(), round(value * scale, 6), match.group(0)))
    explicit_freq_verb = bool(
        re.search(
            r"(?i)\b(?:change|set|adjust|tune|switch|increase|decrease|reduce|raise|lower|sweep|vary|repeat)\b",
            sentence,
        )
    )
    if freq_tokens and (explicit_freq_verb or re.search(r"(?i)\bfrequency\b|frekans", sentence)):
        if re.search(r"(?i)\bfrom\s+\S+\s+to\s+\S+", sentence) or re.search(
            r"(?i)\bfrom\s+[\d.]+\s*(?:GHz|MHz|kHz|Hz)\s+to\s+[\d.]+\s*(?:GHz|MHz|kHz|Hz)", sentence
        ):
            if len(freq_tokens) >= 2:
                actions.append(
                    {
                        "type": "set_condition",
                        "condition": "frequency_hz",
                        "value": freq_tokens[-1][1],
                        "from": freq_tokens[0][1],
                        "to": freq_tokens[-1][1],
                        "phrase": sentence.strip(),
                    }
                )
        elif len(freq_tokens) > 1 and re.search(r"(?i)\brepeat|sweep|vary|multiple|several|\bve\b|,", sentence):
            actions.append(
                {
                    "type": "set_condition_sweep",
                    "condition": "frequency_hz",
                    "values": [item[1] for item in freq_tokens],
                    "phrase": sentence.strip(),
                }
            )
        elif re.search(r"(?i)\b(?:change|set|adjust|tune|switch|increase|decrease|reduce|raise|lower|repeat)\b", sentence) or re.search(
            r"(?i)(?:frekans\w*).*(?:yap|ayarla|değiştir|çıkar|indir|artır)", folded
        ):
            actions.append(
                {
                    "type": "set_condition",
                    "condition": "frequency_hz",
                    "value": freq_tokens[-1][1],
                    "from": None,
                    "to": freq_tokens[-1][1],
                    "phrase": sentence.strip(),
                }
            )
    elif freq_tokens and len(freq_tokens) >= 2 and re.search(r"(?i)\bfrom\b.*\bto\b", sentence):
        actions.append(
            {
                "type": "set_condition",
                "condition": "frequency_hz",
                "value": freq_tokens[-1][1],
                "from": freq_tokens[0][1],
                "to": freq_tokens[-1][1],
                "phrase": sentence.strip(),
            }
        )

    # Load resistance changes: "with a 10k load", "use 10kΩ load", "load becomes 10k".
    load_match = re.search(
        r"(?i)(?:with\s+(?:a\s+)?|use\s+(?:a\s+)?|using\s+(?:a\s+)?|connect\s+(?:a\s+)?|"
        r"drive\s+(?:a\s+)?|into\s+(?:a\s+)?|load\s+(?:resistance\s+)?(?:of|=|is|to)?\s*)"
        + _CHANGE_VALUE_RE
        + r"\s*(?:Ω|ohm|ohms)?\s*(?:load|yük|yuk)\b",
        sentence,
    )
    if load_match:
        raw = load_match.group(1)
        value = _normalize_component_change_value(raw if re.search(r"[A-Za-zΩµμ]", raw) else raw + "Ω", "R")
        if value:
            actions.append(
                {
                    "type": "set_condition",
                    "condition": "load_resistance_ohm",
                    "raw_value": raw,
                    "value": value,
                    "phrase": load_match.group(0).strip(),
                }
            )
    load_match2 = re.search(
        r"(?i)(?:load\s+(?:resistance|resistor)?\s*(?:=|is|of|to)|yük\s+(?:direnci)?\s*(?:=|olacak|değiş|olsun)?)\s*"
        + _CHANGE_VALUE_RE
        + r"(?:\s*(?:Ω|ohm|ohms|yük|yuk))?",
        sentence,
    )
    if load_match2 and not any(a.get("condition") == "load_resistance_ohm" for a in actions):
        raw = load_match2.group(1)
        value = _normalize_component_change_value(raw if re.search(r"[A-Za-zΩµμ]", raw) else raw + "Ω", "R")
        if value:
            actions.append(
                {
                    "type": "set_condition",
                    "condition": "load_resistance_ohm",
                    "raw_value": raw,
                    "value": value,
                    "phrase": load_match2.group(0).strip(),
                }
            )
    # Explicit load resistance value in a variant context without "load" after
    # the number ("10k load" handled above; "with R_L = 10k").
    if not any(a.get("condition") == "load_resistance_ohm" for a in actions):
        match_rl = re.search(
            r"(?i)\b(?:R_?L|Rload|yük\s+direnci)\s*=\s*" + _CHANGE_VALUE_RE, sentence
        )
        if match_rl:
            raw = match_rl.group(1)
            value = _normalize_component_change_value(raw, "R")
            if value:
                actions.append(
                    {
                        "type": "set_condition",
                        "condition": "load_resistance_ohm",
                        "raw_value": raw,
                        "value": value,
                        "phrase": match_rl.group(0).strip(),
                    }
                )

    # Relative amplitude change.
    rel_match = re.search(
        r"(?i)\b(reduce|decrease|lower|drop|increase|raise|multiply|divide|scale)\b.*?"
        r"(?:amplitude|input|signal|vin|v_in|genlik|giriş|giris).*?"
        r"(?:by\s+a\s+factor\s+of\s+|by\s+|to\s+)?([a-z0-9.]+(?:\s+[a-z]+)?)",
        sentence,
    )
    if rel_match:
        verb = rel_match.group(1).lower()
        factor_text = rel_match.group(2)
        factor = _parse_number_factor(factor_text)
        if factor:
            if verb in ("reduce", "decrease", "lower", "drop") and "kat" not in _fold(factor_text):
                factor = 1.0 / factor if factor != 0 else factor
            if verb == "divide":
                factor = 1.0 / factor if factor else factor
            actions.append(
                {
                    "type": "relative_change",
                    "condition": "input_amplitude",
                    "operation": "multiply",
                    "factor": round(factor, 9),
                    "phrase": sentence.strip(),
                }
            )
    elif re.search(r"(?i)\bhalve\s+(?:the\s+)?(?:input|amplitude|signal|vin)", sentence):
        actions.append(
            {
                "type": "relative_change",
                "condition": "input_amplitude",
                "operation": "multiply",
                "factor": 0.5,
                "phrase": sentence.strip(),
            }
        )
    # Percent change.
    pct_match = re.search(
        r"(?i)\b(reduce|decrease|lower|increase|raise)\b.*?(?:by\s+)?(\d+(?:\.\d+)?)\s*%",
        sentence,
    )
    if pct_match and not any(a["type"] == "relative_change" for a in actions):
        percent = float(pct_match.group(2)) / 100.0
        verb = pct_match.group(1).lower()
        factor = 1.0 - percent if verb in ("reduce", "decrease", "lower") else 1.0 + percent
        actions.append(
            {
                "type": "relative_change",
                "condition": "input_amplitude",
                "operation": "multiply",
                "factor": round(factor, 9),
                "phrase": sentence.strip(),
            }
        )
    # Turkish relative amplitude.
    if not any(a["type"] == "relative_change" for a in actions):
        tr_match = re.search(
            r"(?i)(amplitüd|genlik|giriş|giris).*?(?:(\d+(?:\.\d+)?|iki|üç|uc|yarı|yari|on|bir)\s*kat(?:ına|ina)?\s*(azalt|düşür|artır|çıkar)|yarıya\s*(?:indir|düşür)|onda\s+birine\s*(?:indir|düşür))",
            sentence,
        )
        if tr_match:
            phrase = tr_match.group(0).lower()
            factor = _parse_number_factor(tr_match.group(2) or phrase)
            if factor:
                if re.search(r"(?:azalt|düşür|indir)", phrase):
                    factor = 1.0 / factor if factor >= 1 else factor
                actions.append(
                    {
                        "type": "relative_change",
                        "condition": "input_amplitude",
                        "operation": "multiply",
                        "factor": round(factor, 9),
                        "phrase": sentence.strip(),
                    }
                )

    # Increase Vin until clipping.
    if re.search(r"(?i)\b(?:increase|raise|sweep|vary)\b.*?\b(?:vin|v_in|input|amplitude|signal|giriş|giris|genlik)\b.*?\b(?:until|till|to)\b.*?\b(?:clip|clipping|distort|saturat|kesim|kırp|kirp)", sentence) or re.search(
        r"(?i)\b(?:kesim|kırpıl|kirpil).*?\b(?:kadar|olana)\b", sentence
    ):
        actions.append(
            {
                "type": "increase_until",
                "condition": "input_amplitude",
                "direction": "increase",
                "stop_condition": "clipping",
                "phrase": sentence.strip(),
            }
        )

    return actions


# ---------------------------------------------------------------------------
# Inheritance directives and main resolver
# ---------------------------------------------------------------------------


def _circuit_search_text(circuit):
    parts = [
        circuit.get("figure_ref"),
        circuit.get("title"),
        circuit.get("caption_text"),
    ]
    for heading in circuit.get("section_path") or []:
        parts.append(heading.get("title"))
        parts.append(heading.get("number"))
    exp = circuit.get("experiment")
    if isinstance(exp, dict):
        parts.extend([exp.get("title"), exp.get("number")])
    return _fold(" ".join(str(part or "") for part in parts))


def _resolve_figure_ref_circuits(refs, circuits, context_section=None, context_experiment=None):
    if not refs:
        return []
    numbers = {(ref.get("number"), ref.get("suffix") or "") for ref in refs}
    base_numbers = {number for number, _suffix in numbers}
    matches = []
    for circuit in circuits:
        c_number = str(circuit.get("figure_number") or "")
        c_suffix = str(circuit.get("figure_suffix") or "").lower()
        if not c_number:
            continue
        if c_number not in base_numbers:
            continue
        if any(
            number == c_number
            and (not suffix or not c_suffix or suffix == c_suffix)
            for number, suffix in numbers
        ):
            matches.append(circuit)
    if len(matches) <= 1:
        return matches
    # Context disambiguates repeated figure numbers; it must not drop an
    # explicitly referenced different figure number (e.g. "Figure 1 and Figure 2").
    match_numbers = [str(circuit.get("figure_number") or "") for circuit in matches]
    if len(set(match_numbers)) == len(match_numbers):
        return matches
    # Disambiguate repeated figure numbers by section/experiment scope.
    if context_section is not None:
        same_section = [
            c for c in matches if c.get("section_id") == context_section
        ]
        if len(same_section) == 1:
            return same_section
    if isinstance(context_experiment, dict):
        exp_key = context_experiment.get("key")
        same_exp = [
            c
            for c in matches
            if isinstance(c.get("experiment"), dict) and c["experiment"].get("key") == exp_key
        ]
        if len(same_exp) == 1:
            return same_exp
    return matches


def _qualifier_matches_circuit(qualifier, circuit):
    text = str(qualifier or "").strip()
    if not text:
        return True
    refs = find_figure_refs(text)
    if refs:
        return any(
            str(circuit.get("figure_number") or "") == ref["number"]
            and (
                not ref.get("suffix")
                or not circuit.get("figure_suffix")
                or ref["suffix"] == str(circuit.get("figure_suffix") or "").lower()
            )
            for ref in refs
        )
    folded = _fold(text)
    searchable = _circuit_search_text(circuit)
    aliases = {
        "cs": ("common source", "common-source", "cs"),
        "cd": ("common drain", "common-drain", "cd"),
        "common source": ("common source", "common-source"),
        "common drain": ("common drain", "common-drain"),
        "common-source": ("common source", "common-source"),
        "common-drain": ("common drain", "common-drain"),
        "ortak kaynak": ("common source", "common-source"),
        "ortak akaç": ("common drain", "common-drain"),
    }
    tokens = [re.sub(r"[^a-z0-9]+", "", token) for token in folded.split()]
    tokens = [token for token in tokens if token]
    if not tokens:
        return True
    for token in tokens:
        expanded = aliases.get(token)
        if expanded:
            if any(variant in searchable for variant in expanded):
                return True
            return False
    # Single-letter subfigure qualifiers A/B/C.
    if len(tokens) == 1 and len(tokens[0]) == 1 and tokens[0].isalpha():
        for alias in (("circuit " + tokens[0]), ("fig " + tokens[0]), ("part " + tokens[0])):
            if alias in searchable or ("figure " + tokens[0]) in searchable:
                return True
    return all(token in re.sub(r"[^a-z0-9]+", "", searchable) for token in tokens) or all(
        token in searchable for token in tokens
    )


def _extract_inheritance_directives(units, circuits):
    """Find inheritance/change sentences and map them to target/source circuits."""
    directives = []
    value_cue_re = re.compile(
        r"(?i)\b(?:values?|components?|parameters?|resistances?|capacitances?|"
        r"değer\w*|deger\w*|bileşen\w*|bilesen\w*|eleman\w*|direnç\w*|direnc\w*|kapasite\w*)\b"
    )
    inherit_verb_re = re.compile(
        r"(?i)\b(?:same|identical|use|using|keep|retain|preserve|reuse|re-use|copy|"
        r"inherit|shares?|as\s+in|from|of|as|kullan|koru|aynı|ayni|değerlerini|"
        r"degerlerini|devral)\b"
    )
    prev_cue_re = re.compile(
        r"(?i)\b(?:previous|earlier|prior|above|preceding|önceki|onceki|"
        r"yukarıdaki|yukaridaki)\b"
    )
    for unit in units:
        text = unit["text"]
        refs = unit.get("figure_refs") or []
        has_refs = bool(refs)
        has_prev = bool(prev_cue_re.search(text))
        if not (value_cue_re.search(text) or re.search(r"(?i)\b(?:same|identical|except)\b", text)):
            continue
        if not inherit_verb_re.search(text):
            if not (has_prev and value_cue_re.search(text)):
                continue
        if not has_refs and not has_prev:
            continue
        # Parse target/source from common English/Turkish ordering patterns.
        target_ref = None
        source_ref = None
        m = re.search(
            r"(?i)(?:Figure|Fig\.?|Şekil|Şek\.?)\s*(\d+[A-Za-z]?)\s+"
            r"(?:uses?|keeps?|retains?|preserves?|shares?|has|is|remains?)\b"
            r".*?(?:same|identical|values?|components?|değer\w*|deger\w*)"
            r".*?(?:as|from|of|with)\s+(?:Figure|Fig\.?|Şekil|Şek\.?)\s*(\d+[A-Za-z]?)",
            text,
        )
        if m:
            target_ref = canonical_figure_ref(m.group(1))
            source_ref = canonical_figure_ref(m.group(2))
        if not source_ref:
            m = re.search(
                r"(?i)(?:values?|components?|değerlerini|degerlerini|değerler|degerler)"
                r".*?(?:from|of|as)\s+(?:Figure|Fig\.?|Şekil|Şek\.?)\s*(\d+[A-Za-z]?)"
                r".*?(?:for|in|to)\s+(?:Figure|Fig\.?|Şekil|Şek\.?)\s*(\d+[A-Za-z]?)",
                text,
            )
            if m:
                source_ref = canonical_figure_ref(m.group(1))
                target_ref = canonical_figure_ref(m.group(2))
        if not source_ref:
            m = re.search(
                r"(?i)(?:Figure|Fig\.?|Şekil|Şek\.?)\s*(\d+[A-Za-z]?).*?"
                r"(?:same|identical|values?|components?|değer\w*|deger\w*)"
                r".*?(?:as|from|of)\s+(?:Figure|Fig\.?|Şekil|Şek\.?)\s*(\d+[A-Za-z]?)",
                text,
            )
            if m:
                target_ref = canonical_figure_ref(m.group(1))
                source_ref = canonical_figure_ref(m.group(2))
        if not source_ref and not target_ref and len(refs) >= 2:
            first_ref, second_ref = refs[0], refs[1]
            before_first = text[max(0, first_ref["start"] - 20) : first_ref["start"]]
            if re.search(r"(?i)\b(?:from|of|as)\s*$", before_first):
                source_ref = first_ref["ref"]
                target_ref = second_ref["ref"]
            else:
                target_ref = first_ref["ref"]
                source_ref = second_ref["ref"]
        if not source_ref and refs:
            if has_prev:
                target_ref = target_ref or refs[0]["ref"]
            else:
                source_ref = refs[0]["ref"]
        if not target_ref:
            m = re.search(
                r"(?i)\b(?:for|in|to|için|icin)\s+(?:the\s+)?(?:Figure|Fig\.?|Şekil|Şek\.?)\s*(\d+[A-Za-z]?)",
                text,
            )
            if m:
                target_ref = canonical_figure_ref(m.group(1))

        prior = [
            c for c in circuits if int(c.get("order", 0)) <= int(unit.get("order", 0))
        ]
        active = max(prior, key=lambda c: int(c.get("order", 0))) if prior else None
        target_matches = []
        if target_ref:
            target_matches = _resolve_figure_ref_circuits(
                find_figure_refs(target_ref), circuits, unit.get("section_id"), unit.get("experiment")
            )
        source_matches = []
        source_phrase = "previous" if has_prev and not source_ref else None
        if source_ref:
            source_matches = _resolve_figure_ref_circuits(
                find_figure_refs(source_ref), circuits, unit.get("section_id"), unit.get("experiment")
            )
        if not target_ref:
            if active is not None and (
                not source_matches or active.get("figure_ref") != source_matches[0].get("figure_ref")
            ):
                target_matches = [active]
            elif active is not None and source_matches and active.get("figure_ref") == source_matches[0].get("figure_ref"):
                # The instruction may describe the next circuit before its caption.
                upcoming = [
                    c
                    for c in circuits
                    if int(c.get("order", 0)) > int(unit.get("order", 0))
                    and c.get("figure_ref") != active.get("figure_ref")
                ]
                if upcoming:
                    nxt = min(upcoming, key=lambda c: int(c.get("order", 0)))
                    if not unit.get("experiment") or not nxt.get("experiment") or unit["experiment"].get("key") == nxt["experiment"].get("key"):
                        target_matches = [nxt]
        if source_phrase == "previous" and not source_matches:
            target_candidate = target_matches[0] if len(target_matches) == 1 else active
            if target_candidate is not None:
                before = [
                    c
                    for c in circuits
                    if int(c.get("order", 0)) < int(target_candidate.get("order", 0))
                ]
                if before:
                    source_matches = [max(before, key=lambda c: int(c.get("order", 0)))]
            else:
                before = [
                    c for c in circuits if int(c.get("order", 0)) < int(unit.get("order", 0))
                ]
                if before:
                    source_matches = [max(before, key=lambda c: int(c.get("order", 0)))]
        # If the only candidate is the same circuit, this is a variant or a note,
        # not a cross-circuit inheritance link.
        if len(target_matches) == 1 and len(source_matches) == 1:
            if target_matches[0].get("key") == source_matches[0].get("key"):
                continue
        if not target_matches and not source_matches:
            continue
        if len(target_matches) > 1 or len(source_matches) > 1:
            target_c = target_matches[0] if len(target_matches) == 1 else None
            source_c = source_matches[0] if len(source_matches) == 1 else None
            confidence = 0.45
            ambiguity = "ambiguous_inheritance_circuit_reference"
            requires = True
            target_ref_out = target_c.get("figure_ref") if target_c else target_ref
            source_ref_out = source_c.get("figure_ref") if source_c else source_ref
        elif not target_matches:
            target_c = None
            source_c = source_matches[0]
            confidence = 0.55
            ambiguity = "inheritance_target_not_identified"
            requires = True
            target_ref_out = target_ref
            source_ref_out = source_c.get("figure_ref")
        elif not source_matches:
            target_c = target_matches[0]
            source_c = None
            confidence = 0.55
            ambiguity = "inheritance_source_not_identified"
            requires = True
            target_ref_out = target_c.get("figure_ref")
            source_ref_out = source_ref
        else:
            target_c = target_matches[0]
            source_c = source_matches[0]
            confidence = 0.9
            ambiguity = None
            requires = False
            target_ref_out = target_c.get("figure_ref")
            source_ref_out = source_c.get("figure_ref")
        evidence = make_evidence(
            unit["page"],
            text,
            target_ref_out or source_ref_out,
            "inheritance_reference",
            confidence,
            ambiguity,
            requires,
        )
        changes = parse_component_changes(text)
        directives.append(
            {
                "kind": "inherit_values",
                "target_circuit": target_c.get("key") if target_c else None,
                "source_circuit": source_c.get("key") if source_c else None,
                "target_figure_ref": target_ref_out,
                "source_figure_ref": source_ref_out,
                "source_phrase": source_phrase,
                "overrides": changes,
                "source_page": evidence["source_page"],
                "source_text": evidence["source_text"],
                "figure_ref": evidence["figure_ref"],
                "evidence_type": evidence["evidence_type"],
                "confidence": evidence["confidence"],
                "ambiguity_reason": evidence["ambiguity_reason"],
                "requires_instructor_confirmation": evidence["requires_instructor_confirmation"],
                "evidence": [evidence],
                "order": unit.get("order", 0),
            }
        )
    deduped = []
    seen = set()
    for item in directives:
        key = (
            item.get("target_circuit"),
            item.get("source_circuit"),
            item.get("source_figure_ref"),
            item.get("source_text"),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def analyze_document(source, *, circuits=None):
    """Extract headings, circuits, tables and evidence without resolving values."""
    pages = normalize_pages(source)
    lines, headings = _prepare_lines(pages)
    figure_circuits = extract_figure_definitions_from_prepared(lines, headings)
    merged_circuits = _merge_provided_circuits(figure_circuits, circuits, pages, lines)
    tables = _extract_tables_from_prepared(lines, headings)
    units, _headings, _tables, _lines = extract_units(pages)
    directives = _extract_inheritance_directives(units, merged_circuits)
    return {
        "pages": len(pages),
        "headings": headings,
        "circuits": [
            {k: v for k, v in c.items() if not k.startswith("_")} for c in merged_circuits
        ],
        "tables": [clean_table_for_output(table) for table in tables],
        "inheritance": directives,
        "units": units,
        "evidence_fields": list(EVIDENCE_FIELDS),
    }


def extract_figure_definitions_from_prepared(lines, _headings=None):
    # Same caption extraction as extract_figure_definitions but reusing the
    # already section-annotated lines.
    circuits = []
    for record in lines:
        if record["blank"] or record["running_header"]:
            continue
        if not _is_caption_line(record["text"]):
            continue
        match = _CAPTION_RE.match(record["text"])
        if not match:
            continue
        number = match.group(1)
        suffix = (match.group(2) or match.group(3) or "").lower()
        title = (match.group(4) or "").strip(" .:-–—")
        if not title:
            for later in lines[record["order"] + 1 : record["order"] + 4]:
                if later["blank"] or later["page"] != record["page"]:
                    continue
                candidate = later["text"]
                if (
                    candidate
                    and len(candidate) <= 100
                    and not _CAPTION_RE.match(candidate)
                    and not re.match(r"(?i)^(?:Table|Tablo)\b", candidate)
                    and not _heading_info(candidate)
                    and not _looks_like_table_row(candidate)
                ):
                    title = candidate.strip(" .:-–—")
                break
        canonical = canonical_figure_ref(number, suffix)
        evidence = make_evidence(record["page"], record["text"], canonical, "figure_caption", 0.92)
        circuits.append(
            {
                "key": f"figure:{canonical}@p{record['page']}l{record['line']}",
                "id": f"figure:{canonical}@p{record['page']}l{record['line']}",
                "figure_ref": canonical,
                "figure_number": number,
                "figure_suffix": suffix,
                "page": record["page"],
                "line": record["line"],
                "order": record["order"],
                "title": title,
                "caption_text": record["text"],
                "source_page": evidence["source_page"],
                "source_text": evidence["source_text"],
                "evidence_type": evidence["evidence_type"],
                "confidence": evidence["confidence"],
                "ambiguity_reason": None,
                "requires_instructor_confirmation": False,
                "section_path": record["section_path"],
                "section_id": record["section_id"],
                "experiment": record.get("experiment"),
                "evidence": [evidence],
            }
        )
    circuits.sort(key=lambda item: (item["page"], item["line"]))
    return circuits


def _merge_provided_circuits(circuits, provided, pages, lines):
    if not provided:
        return circuits
    result = [dict(item) for item in circuits]
    for index, raw in enumerate(provided):
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        page = item.get("page")
        if page is None:
            page = item.get("source_page")
        if page is None:
            continue
        try:
            page = int(page)
        except (TypeError, ValueError):
            page = 1
        figure_ref = item.get("figure_ref") or item.get("figure")
        if not figure_ref and item.get("title"):
            refs = find_figure_refs(item.get("title"))
            if refs:
                figure_ref = refs[0]["ref"]
        canonical = None
        number = None
        suffix = ""
        if figure_ref:
            refs = find_figure_refs(str(figure_ref))
            if refs:
                canonical = refs[0]["ref"]
                number = refs[0]["number"]
                suffix = refs[0]["suffix"]
            else:
                match = re.match(r"(?i)^(?:figure|fig\.?|şekil|şek\.?)?\s*(\d+)\s*([a-z])?$", str(figure_ref).strip())
                if match:
                    canonical = canonical_figure_ref(match.group(1), match.group(2))
                    number = match.group(1)
                    suffix = (match.group(2) or "").lower()
        matched = None
        if canonical:
            for existing in result:
                if existing.get("figure_ref") == canonical and existing.get("page") == page:
                    matched = existing
                    break
        if matched is not None:
            for key, value in item.items():
                if key not in ("evidence",) and value is not None:
                    matched[key] = value
            if item.get("evidence"):
                matched["evidence"] = list(item["evidence"]) + list(matched.get("evidence") or [])
            ensure_evidence_fields(matched)
            continue
        # Add a new provided circuit, finding section context from page lines.
        page_line = next(
            (line for line in lines if line["page"] == page and not line["blank"]),
            None,
        )
        section_path = item.get("section_path") or (page_line["section_path"] if page_line else [])
        section_id = item.get("section_id") if "section_id" in item else (page_line["section_id"] if page_line else None)
        experiment = item.get("experiment") if "experiment" in item else (page_line.get("experiment") if page_line else None)
        evidence = item.get("evidence") or [
            make_evidence(
                page,
                item.get("source_text") or item.get("title") or canonical or f"Circuit {index+1}",
                canonical,
                "provided_circuit_metadata",
                0.9,
            )
        ]
        key = item.get("key") or item.get("id") or f"provided:{index+1}:p{page}:{canonical or 'circuit'}"
        new_item = {
            **item,
            "key": key,
            "id": key,
            "figure_ref": canonical,
            "figure_number": number,
            "figure_suffix": suffix,
            "page": page,
            "order": item.get("order", min((line["order"] for line in lines if line["page"] == page), default=999999)),
            "title": item.get("title") or "",
            "section_path": section_path,
            "section_id": section_id,
            "experiment": experiment,
            "evidence": list(evidence),
        }
        ensure_evidence_fields(new_item)
        result.append(new_item)
    result.sort(key=lambda item: (int(item.get("page") or 0), int(item.get("order") or 0)))
    return result


def _association_targets(table, circuits, units):
    """Return candidate circuits and evidence for one table."""
    rows = table.get("rows") or []
    explicit_refs = [r for r in (table.get("scope_figure_refs") or []) if r]
    ref_objects = [{"ref": ref, "number": figure_parts(ref)[0], "suffix": figure_parts(ref)[1] or ""} for ref in explicit_refs]
    scope_candidates = _resolve_figure_ref_circuits(
        ref_objects, circuits, table.get("section_id"), table.get("experiment")
    )
    evidence = []
    if explicit_refs:
        evidence.append(
            make_evidence(
                table["page"],
                table.get("source_text") or table.get("caption") or table.get("header") or "",
                explicit_refs[0] if len(explicit_refs) == 1 else None,
                "explicit_figure_reference",
                0.96 if len(explicit_refs) == 1 else 0.82,
                None if scope_candidates else "referenced_figure_not_found",
                not bool(scope_candidates),
            )
        )
        if not scope_candidates:
            return [], evidence, "ambiguous" if len(explicit_refs) > 1 else "unassociated"
        unmatched_refs = []
        for ref in ref_objects:
            if not any(
                str(circuit.get("figure_number") or "") == ref["number"]
                and (
                    not ref.get("suffix")
                    or not circuit.get("figure_suffix")
                    or ref["suffix"] == str(circuit.get("figure_suffix") or "").lower()
                )
                for circuit in scope_candidates
            ):
                unmatched_refs.append(ref["ref"])
        if unmatched_refs:
            evidence.append(
                make_evidence(
                    table["page"],
                    table.get("source_text") or table.get("header") or "",
                    None,
                    "explicit_figure_reference",
                    0.45,
                    "referenced_figure_not_found:" + ",".join(unmatched_refs[:3]),
                    True,
                )
            )
            if len(scope_candidates) > 1:
                return scope_candidates, evidence, "ambiguous"
            return scope_candidates, evidence, "explicit_ref_partial"
        if len(scope_candidates) > 1:
            return scope_candidates, evidence, "ambiguous"
        return scope_candidates, evidence, "explicit_ref"

    # Qualified rows: For CS Chi2: 100pF / For CD Chi2: ...
    qualified = defaultdict(list)
    unqualified = []
    for row in rows:
        condition = row.get("condition")
        if condition:
            qualified[condition].append(row)
        else:
            unqualified.append(row)
    if qualified:
        targets = []
        unmatched = []
        for condition in qualified:
            matched = [c for c in circuits if _qualifier_matches_circuit(condition, c)]
            # Prefer circuits in the same section/experiment when duplicates exist.
            if len(matched) > 1:
                same_section = [c for c in matched if c.get("section_id") == table.get("section_id")]
                if len(same_section) == 1:
                    matched = same_section
            if not matched:
                unmatched.append(condition)
            for circuit in matched:
                if circuit not in targets:
                    targets.append(circuit)
        if targets and not unmatched:
            # Require that qualified rows target at least one circuit; unqualified
            # rows propagate to every covered circuit.
            evidence.append(
                make_evidence(
                    table["page"],
                    table.get("source_text") or table.get("caption") or table.get("header") or "",
                    targets[0].get("figure_ref") if len(targets) == 1 else None,
                    "row_qualification",
                    0.88 if len(targets) == 1 else 0.9,
                    None if len(targets) == 1 else "rows_qualify_multiple_circuits",
                    False,
                )
            )
            if len(targets) == 1:
                return targets, evidence, "qualified_rows"
            # A single table explicitly qualifying rows for multiple circuits is
            # covered per-circuit with moderate-high confidence only when the
            # table lives under a common section/experiment.
            sections = {c.get("section_id") for c in targets}
            if table.get("section_id") is not None and table.get("section_id") in sections and len(sections) == 1:
                return targets, evidence, "qualified_rows_multi"
            return targets, evidence, "ambiguous"
        if unmatched:
            evidence.append(
                make_evidence(
                    table["page"],
                    table.get("source_text") or table.get("header") or "",
                    None,
                    "row_qualification",
                    0.4,
                    "unmatched_row_qualifier:" + ",".join(unmatched[:3]),
                    True,
                )
            )
            return [], evidence, "ambiguous"

    # Explicit table reference from circuit text or a document sentence:
    # "Figure 3 uses Table 2", "Table 2 values apply to Figure 3".
    table_refs = []
    seen_table_ref_keys = set()
    if table.get("table_number"):
        table_number = str(table["table_number"]).upper()
        for circuit in circuits:
            context_text = _circuit_context_text(circuit)
            for ref in find_table_refs(context_text):
                if str(ref.get("number", "")).upper() == table_number:
                    key = (circuit.get("key"), context_text)
                    if key not in seen_table_ref_keys:
                        seen_table_ref_keys.add(key)
                        table_refs.append((circuit, ref, context_text))
                    break
        for unit in units or []:
            unit_refs = [
                ref
                for ref in (unit.get("table_refs") or [])
                if str(ref.get("number", "")).upper() == table_number
            ]
            if not unit_refs:
                continue
            figure_refs = unit.get("figure_refs") or []
            matched_circuits = []
            if figure_refs:
                matched_circuits = _resolve_figure_ref_circuits(
                    figure_refs, circuits, unit.get("section_id"), unit.get("experiment")
                )
            elif len(circuits) == 1:
                matched_circuits = list(circuits)
            for circuit in matched_circuits:
                key = (circuit.get("key"), unit.get("text"))
                if key in seen_table_ref_keys:
                    continue
                seen_table_ref_keys.add(key)
                table_refs.append((circuit, unit_refs[0], unit.get("text")))
    if table_refs:
        targets = []
        for circuit, ref, context_text in table_refs:
            if circuit not in targets:
                targets.append(circuit)
            evidence.append(
                make_evidence(
                    circuit.get("page") or table["page"],
                    context_text,
                    circuit.get("figure_ref"),
                    "explicit_table_reference",
                    0.94,
                    None,
                    False,
                    table_ref=ref["ref"],
                )
            )
        if len(targets) == 1:
            return targets, evidence, "explicit_table_ref"
        return targets, evidence, "explicit_table_ref_multi"

    # Heading/section/experiment matching.
    section_matches = []
    if table.get("section_id") is not None:
        section_matches = [c for c in circuits if c.get("section_id") == table.get("section_id")]
    experiment_matches = []
    if isinstance(table.get("experiment"), dict):
        exp_key = table["experiment"].get("key")
        experiment_matches = [
            c
            for c in circuits
            if isinstance(c.get("experiment"), dict) and c["experiment"].get("key") == exp_key
        ]
    if not section_matches and table.get("scope_experiment_refs"):
        wanted = {
            str(ref.split()[-1]).upper()
            for ref in table["scope_experiment_refs"]
            if str(ref).strip()
        }
        for circuit in circuits:
            exp = circuit.get("experiment")
            if not isinstance(exp, dict):
                # Also inspect heading titles for experiment numbers.
                heading_text = " ".join(h.get("title") or "" for h in circuit.get("section_path") or [])
                for ref in find_experiment_refs(heading_text):
                    if ref.get("number") in wanted:
                        experiment_matches.append(circuit)
                        break
            elif str(exp.get("number") or "").upper() in wanted:
                experiment_matches.append(circuit)
    same_page = [c for c in circuits if c.get("page") == table.get("page")]
    same_section_page = [c for c in same_page if c.get("section_id") == table.get("section_id")]
    if len(section_matches) == 1 and table.get("section_id") is not None:
        # Prefer the same page circuit if multiple occurrences share section id
        # only theoretical; section id is unique per heading occurrence.
        conf = 0.86 if same_page and section_matches[0] in same_page else 0.82
        evidence.append(
            make_evidence(
                table["page"],
                table.get("source_text") or table.get("caption") or table.get("header") or "",
                section_matches[0].get("figure_ref"),
                "section_heading_match",
                conf,
                None,
                False,
            )
        )
        return section_matches, evidence, "heading_match"
    if (
        table.get("section_id") is not None
        and len(same_section_page) == 1
        and same_page
    ):
        evidence.append(
            make_evidence(
                table["page"],
                table.get("source_text") or table.get("header") or "",
                same_section_page[0].get("figure_ref"),
                "same_page_unique_figure_in_section",
                0.86,
                None,
                False,
            )
        )
        return same_section_page, evidence, "heading_match"
    if len(experiment_matches) == 1 and not section_matches:
        evidence.append(
            make_evidence(
                table["page"],
                table.get("source_text") or table.get("caption") or table.get("header") or "",
                experiment_matches[0].get("figure_ref"),
                "experiment_heading_match",
                0.74,
                "experiment_heading_only_requires_confirmation",
                True,
            )
        )
        return experiment_matches, evidence, "experiment_heading_suggestion"
    if len(section_matches) > 1 or len(same_section_page) > 1:
        evidence.append(
            make_evidence(
                table["page"],
                table.get("source_text") or table.get("header") or "",
                None,
                "section_heading_match",
                0.48,
                "multiple_circuits_in_section",
                True,
            )
        )
        return section_matches or same_section_page, evidence, "ambiguous"
    if len(same_page) == 1:
        # Same page proximity only: keep as suggestion, never auto-apply.
        evidence.append(
            make_evidence(
                table["page"],
                table.get("source_text") or table.get("header") or "",
                same_page[0].get("figure_ref"),
                "local_page_proximity_only",
                0.55,
                "page_proximity_is_not_enough_evidence",
                True,
            )
        )
        return same_page, evidence, "proximity_suggestion"
    evidence.append(
        make_evidence(
            table["page"],
            table.get("source_text") or table.get("header") or "",
            None,
            "unassociated_table",
            0.3,
            "no_figure_or_heading_anchor",
            True,
        )
    )
    return [], evidence, "unassociated"


def _circuit_context_text(circuit):
    texts = [circuit.get("caption_text") or "", circuit.get("title") or ""]
    # Nearby lines around the caption carry references such as "use Table 2".
    page = circuit.get("page")
    line = circuit.get("line")
    for item in circuit.get("_nearby_lines") or []:
        if isinstance(item, str):
            texts.append(item)
    del page, line
    return " ".join(t for t in texts if t)


def _apply_nearby_context(circuits, lines):
    for circuit in circuits:
        page = circuit.get("page")
        line = circuit.get("line")
        if page is None or line is None:
            circuit["_nearby_lines"] = []
            continue
        nearby = []
        target = next(
            (rec for rec in lines if rec["page"] == page and rec["line"] == line),
            None,
        )
        if target is None:
            circuit["_nearby_lines"] = []
            continue
        for offset in range(-2, 3):
            idx = target["order"] + offset
            if 0 <= idx < len(lines):
                rec = lines[idx]
                if rec["page"] == page and not rec["blank"] and rec["running_header"]:
                    continue
                if rec["page"] == page and rec["text"] and rec["order"] != target["order"]:
                    if _CAPTION_RE.match(rec["text"]) or _is_table_header_text(rec["text"]):
                        continue
                    nearby.append(rec["text"])
        circuit["_nearby_lines"] = nearby
    return circuits


def resolve_component_values(source, *, circuits=None, tables=None):
    """Resolve printed component values for circuits across pages.

    Parameters
    ----------
    source:
        PDF bytes, a string, or a list of page text strings.
    circuits:
        Optional circuit metadata from a caller (page, figure, title, ...).
    tables:
        Optional pre-extracted table records; otherwise parsed from text.

    Returns
    -------
    dict
        JSON-serialisable document context with ``circuits``, ``associations``,
        ``suggestions``, ``conflicts``, ``component_values`` and evidence.
    """
    pages = normalize_pages(source)
    lines, headings = _prepare_lines(pages)
    figure_circuits = extract_figure_definitions_from_prepared(lines, headings)
    merged_circuits = _merge_provided_circuits(figure_circuits, circuits, pages, lines)
    merged_circuits = _apply_nearby_context(merged_circuits, lines)
    extracted_tables = _extract_tables_from_prepared(lines, headings)
    unit_list, _headings, _tables, _lines = extract_units(pages)
    inheritance_directives = _extract_inheritance_directives(unit_list, merged_circuits)
    all_tables = list(extracted_tables)
    if tables:
        seen_keys = {
            (
                t.get("page"),
                t.get("line"),
                t.get("table_ref"),
                tuple((r.get("designator"), r.get("raw_value")) for r in t.get("rows") or []),
            )
            for t in all_tables
        }
        for table in tables:
            if not isinstance(table, dict):
                continue
            key = (
                table.get("page"),
                table.get("line"),
                table.get("table_ref"),
                tuple((r.get("designator"), r.get("raw_value")) for r in table.get("rows") or []),
            )
            if key in seen_keys:
                continue
            seen_keys.add(key)
            normalized_table = dict(table)
            normalized_table.setdefault("key", normalized_table.get("id") or f"external:{len(all_tables)+1}")
            normalized_table.setdefault("id", normalized_table["key"])
            normalized_table.setdefault("rows", [])
            normalized_table.setdefault("scope_figure_refs", [])
            normalized_table.setdefault("evidence", [])
            ensure_evidence_fields(normalized_table)
            all_tables.append(normalized_table)

    associations = []
    suggestions = []
    for table in all_tables:
        if table.get("rejected_example_or_answer"):
            evidence = list(table.get("evidence") or [])
            evidence.append(
                make_evidence(
                    table.get("page"),
                    table.get("source_text"),
                    table.get("figure_ref"),
                    "rejected_example_or_answer_context",
                    0.2,
                    "example_or_answer_context",
                    True,
                )
            )
            assoc = {
                "table_key": table.get("key"),
                "table_ref": table.get("table_ref"),
                "table_page": table.get("page"),
                "status": "rejected",
                "auto_applied": False,
                "target_circuits": [],
                "target_figure_refs": [],
                "candidate_circuits": [c["key"] for c in merged_circuits
                                       if c.get("page") == table.get("page")],
                "component_values": {},
                "proposed_values": {},
                "component_assignments": {},
                "source_page": evidence[0]["source_page"],
                "source_text": evidence[0]["source_text"],
                "figure_ref": evidence[0]["figure_ref"],
                "evidence_type": evidence[0]["evidence_type"],
                "confidence": 0.2,
                "ambiguity_reason": "example_or_answer_context",
                "requires_instructor_confirmation": True,
                "evidence": evidence,
            }
            associations.append(assoc)
            continue
        targets, ev, target_kind = _association_targets(table, merged_circuits, unit_list)
        table_evidence = list(table.get("evidence") or []) + ev
        if not targets:
            assoc = {
                "table_key": table.get("key"),
                "table_ref": table.get("table_ref"),
                "table_page": table.get("page"),
                "status": "unassociated",
                "auto_applied": False,
                "target_circuits": [],
                "target_figure_refs": [],
                "candidate_circuits": [],
                "component_values": {},
                "proposed_values": {},
                "component_assignments": {},
                "source_page": (table_evidence[0] if table_evidence else {}).get("source_page", table.get("page")),
                "source_text": (table_evidence[0] if table_evidence else {}).get("source_text", table.get("source_text")),
                "figure_ref": None,
                "evidence_type": (table_evidence[0] if table_evidence else {}).get("evidence_type", "unassociated_table"),
                "confidence": 0.3,
                "ambiguity_reason": "no_confident_circuit_target",
                "requires_instructor_confirmation": True,
                "evidence": table_evidence,
            }
            associations.append(assoc)
            continue
        # Decide status/confidence from target kind and evidence.
        if target_kind in ("explicit_ref",):
            confidence = 0.96 if len(targets) == 1 else 0.86
            status = "applied" if len(targets) == 1 else ("ambiguous" if len(targets) > 1 else "suggestion")
            if len(targets) > 1:
                status = "ambiguous"
            elif targets[0].get("requires_instructor_confirmation"):
                status = "suggestion"
            requires = status != "applied"
            ambiguity = None if status == "applied" else "multiple_or_unconfirmed_targets"
        elif target_kind in ("explicit_ref_partial",):
            confidence = 0.65
            status = "suggestion"
            requires = True
            ambiguity = "referenced_figure_not_found"
        elif target_kind in ("explicit_table_ref", "explicit_table_ref_multi"):
            confidence = 0.94
            status = "applied" if len(targets) == 1 else "applied"
            if len(targets) > 1:
                # Explicit table references from multiple circuits: apply to each
                # only if all are in one section/experiment and table values are
                # unqualified; otherwise keep suggestion.
                sections = {c.get("section_id") for c in targets}
                status = "applied" if len(sections) == 1 else "ambiguous"
            requires = status != "applied"
            ambiguity = None if status == "applied" else "table_referenced_by_multiple_circuits"
        elif target_kind in ("qualified_rows",):
            confidence = 0.88
            status = "applied" if len(targets) == 1 else "suggestion"
            requires = status != "applied"
            ambiguity = None if status == "applied" else "multiple_qualified_targets"
        elif target_kind in ("qualified_rows_multi",):
            confidence = 0.88
            status = "applied"
            requires = False
            ambiguity = None
        elif target_kind in ("heading_match",):
            confidence = 0.86 if targets[0].get("page") == table.get("page") else 0.82
            # Only one circuit in the section; auto apply.
            status = "applied" if len(targets) == 1 else "ambiguous"
            requires = status != "applied"
            ambiguity = None if status == "applied" else "multiple_circuits_in_section"
        elif target_kind in ("experiment_heading_suggestion",):
            confidence = 0.74
            status = "suggestion"
            requires = True
            ambiguity = "experiment_heading_only_requires_confirmation"
        elif target_kind in ("proximity_suggestion",):
            confidence = 0.55
            status = "suggestion"
            requires = True
            ambiguity = "page_proximity_is_not_enough_evidence"
        else:
            confidence = 0.5
            status = "suggestion"
            requires = True
            ambiguity = "ambiguous_table_reference"
        # If row-level condition mismatches target(s), skip those rows; if
        # unqualified rows exist and targets were selected by explicit ref, fine.
        component_values = {}
        proposed_values = {}
        component_assignments = {}
        row_evidence_list = []
        for circuit in targets:
            cv = {}
            proposed = {}
            ca = {}
            rows_by_designator = {}
            for row in table.get("rows") or []:
                condition = row.get("condition")
                if condition and not _qualifier_matches_circuit(condition, circuit):
                    if len(targets) == 1 and status == "applied":
                        # An explicit target does not match this row's qualifier;
                        # leave the row unassigned and mark ambiguity.
                        status = "suggestion"
                        requires = True
                        ambiguity = "row_qualifier_conflicts_with_target"
                    continue
                designator = row.get("designator")
                if not designator:
                    continue
                rows_by_designator.setdefault(designator, []).append(row)
            for designator, group in rows_by_designator.items():
                value_rows = [row for row in group if row.get("status") == "value"]
                non_value_rows = [row for row in group if row.get("status") != "value"]
                distinct_values = sorted(
                    {
                        row.get("value")
                        for row in value_rows
                        if row.get("value") is not None
                    }
                )
                group_evidence = [
                    ev for row in group for ev in (row.get("evidence") or [])
                ]
                row_evidence_list.extend(group_evidence)
                group_source_text = "; ".join(
                    dict.fromkeys(str(row.get("source_text") or "") for row in group)
                )
                if len(distinct_values) > 1:
                    # Duplicate rows with different fixed values inside one
                    # table are a conflict, not last-row-wins.
                    if status == "applied":
                        status = "suggestion"
                        requires = True
                        ambiguity = "conflicting_values_inside_table"
                    ca[designator] = {
                        "designator": designator,
                        "value": None,
                        "status": "conflict",
                        "candidates": distinct_values,
                        "raw_value": "; ".join(
                            str(row.get("raw_value")) for row in value_rows
                        ),
                        "ambiguity_reason": "conflicting_values:"
                        + ",".join(distinct_values),
                        "source_page": value_rows[0].get("source_page"),
                        "source_text": group_source_text,
                        "evidence": group_evidence,
                    }
                    continue
                if non_value_rows:
                    row = non_value_rows[0]
                    row_status = row.get("status")
                    if value_rows and status == "applied":
                        # A fixed value plus a choose/range row for the same
                        # component contradicts itself; keep it unresolved.
                        status = "suggestion"
                        requires = True
                        ambiguity = "conflicting_values_inside_table"
                    assigned = {
                        "designator": designator,
                        "value": None,
                        "status": (
                            "conflict"
                            if value_rows and row_status == "student_choice"
                            else row_status
                        ),
                        "candidates": distinct_values if value_rows else None,
                        "raw_value": row.get("raw_value"),
                        "ambiguity_reason": (
                            "conflicting_fixed_value_and_choice"
                            if value_rows
                            else row.get("ambiguity_reason")
                        ),
                        "source_page": row.get("source_page"),
                        "source_text": group_source_text,
                        "evidence": group_evidence,
                    }
                    ca[designator] = assigned
                    continue
                if not value_rows:
                    continue
                row = value_rows[0]
                assigned = {
                    "designator": designator,
                    "value": row.get("value"),
                    "status": "applied" if status == "applied" else "value",
                    "raw_value": row.get("raw_value"),
                    "ambiguity_reason": row.get("ambiguity_reason"),
                    "source_page": row.get("source_page"),
                    "source_text": group_source_text,
                    "evidence": group_evidence,
                }
                ca[designator] = assigned
                proposed[designator] = row.get("value")
                if status == "applied":
                    cv[designator] = row.get("value")
            component_values[circuit["key"]] = cv
            proposed_values[circuit["key"]] = proposed
            component_assignments[circuit["key"]] = ca
        all_evidence = table_evidence + row_evidence_list
        primary = table_evidence[0] if table_evidence else {}
        assoc = {
            "table_key": table.get("key"),
            "table_ref": table.get("table_ref"),
            "table_page": table.get("page"),
            "status": status,
            "auto_applied": bool(status == "applied" and not requires),
            "target_circuits": [c["key"] for c in targets],
            "target_figure_refs": [c.get("figure_ref") for c in targets if c.get("figure_ref")],
            "candidate_circuits": [c["key"] for c in targets],
            "component_values": component_values,
            "proposed_values": proposed_values,
            "component_assignments": component_assignments,
            "source_page": primary.get("source_page", table.get("page")),
            "source_text": primary.get("source_text", table.get("source_text")),
            "figure_ref": primary.get("figure_ref") or (targets[0].get("figure_ref") if len(targets) == 1 else None),
            "evidence_type": primary.get("evidence_type", "table_association"),
            "confidence": round(float(confidence), 3),
            "ambiguity_reason": ambiguity,
            "requires_instructor_confirmation": bool(requires or status != "applied"),
            "evidence": all_evidence,
            "targets": [c.get("key") for c in targets],
        }
        associations.append(assoc)
        if not assoc["auto_applied"]:
            suggestions.append(assoc)

    # Merge inheritance directives in document order, copying resolved values
    # and applying explicit overrides from the inheritance sentence.
    direct_claims = defaultdict(list)
    for assoc in associations:
        if not assoc.get("auto_applied"):
            continue
        for ck, cv in (assoc.get("component_values") or {}).items():
            for designator, value in cv.items():
                direct_claims[(ck, designator)].append(
                    {
                        "value": value,
                        "source_type": "direct_table",
                        "source_key": assoc.get("table_key"),
                        "source_text": assoc.get("source_text"),
                        "source_page": assoc.get("source_page"),
                        "evidence": assoc.get("evidence") or [],
                    }
                )
    inherited_claims = defaultdict(list)
    inheritance_outputs = []
    for directive in sorted(inheritance_directives, key=lambda item: item.get("order", 0)):
        target_key = directive.get("target_circuit")
        source_key = directive.get("source_circuit")
        applied = False
        ambiguity = directive.get("ambiguity_reason")
        confidence = directive.get("confidence", 0.5)
        requires = directive.get("requires_instructor_confirmation", True)
        if not target_key or not source_key:
            status = "suggestion"
        else:
            override_designators = {
                str(change.get("component") or "").upper()
                for change in (directive.get("overrides") or [])
            }
            # Copy source values from direct tables or earlier inherited results.
            source_values = {}
            for (ck, designator), claims in list(direct_claims.items()):
                if ck == source_key and claims:
                    source_values[designator] = claims[-1]["value"]
            for (ck, designator), claims in list(inherited_claims.items()):
                if ck == source_key and claims:
                    source_values[designator] = claims[-1]["value"]
            for designator, value in source_values.items():
                if str(designator).upper() in override_designators:
                    continue
                claim_evidence = make_evidence(
                    directive.get("source_page"),
                    directive.get("source_text"),
                    directive.get("figure_ref"),
                    "inheritance_reference",
                    confidence,
                    ambiguity if status != "applied" else None,
                    requires,
                )
                inherited_claims[(target_key, designator)].append(
                    {
                        "value": value,
                        "source_type": "inherited",
                        "source_key": source_key,
                        "source_text": directive.get("source_text"),
                        "source_page": directive.get("source_page"),
                        "evidence": [claim_evidence],
                    }
                )
            for change in directive.get("overrides") or []:
                designator = change.get("component")
                value = change.get("value")
                if not designator or not value:
                    continue
                override_evidence = make_evidence(
                    directive.get("source_page"),
                    directive.get("source_text"),
                    directive.get("figure_ref"),
                    "explicit_component_change",
                    confidence,
                    None,
                    False,
                )
                inherited_claims[(target_key, designator)].append(
                    {
                        "value": value,
                        "source_type": "override",
                        "source_key": source_key,
                        "source_text": directive.get("source_text"),
                        "source_page": directive.get("source_page"),
                        "evidence": [override_evidence],
                    }
                )
            status = "applied" if source_values or directive.get("overrides") else "suggestion"
            applied = status == "applied"
            requires = not applied
        out = {
            **directive,
            "status": "applied" if applied else "suggestion",
            "auto_applied": applied,
            "requires_instructor_confirmation": requires,
            "ambiguity_reason": None if applied else (ambiguity or "inheritance_not_resolved"),
        }
        ensure_evidence_fields(out, directive.get("evidence") or [])
        inheritance_outputs.append(out)
        if not applied:
            suggestions.append(out)

    # Combine direct and inherited claims; any different values are conflicts.
    all_claim_groups = defaultdict(list)
    for key, claims in direct_claims.items():
        all_claim_groups[key].extend(claims)
    for key, claims in inherited_claims.items():
        all_claim_groups[key].extend(claims)

    conflicts = []
    circuit_component_assignments = {}
    circuit_component_values = {}
    for circuit in merged_circuits:
        ck = circuit["key"]
        assignments = {}
        values = {}
        # Include choice/ambiguous rows from every definite association target
        # even if association was not auto-applied? Only definite applied ones
        # plus explicitly targeted suggestions are informative; keep applied
        # for automatic state and choices from applied tables.
        for assoc in associations:
            if ck not in (assoc.get("component_assignments") or {}):
                continue
            if not assoc.get("auto_applied"):
                continue
            for designator, assigned in (assoc.get("component_assignments") or {}).get(ck, {}).items():
                if designator not in assignments:
                    assignments[designator] = dict(assigned)
                elif assigned.get("status") == "student_choice":
                    assignments[designator] = dict(assigned)
        for (claim_ck, designator), claims in sorted(all_claim_groups.items()):
            if claim_ck != ck or not claims:
                continue
            distinct = {claim["value"] for claim in claims}
            evidence_items = [
                ev for claim in claims for ev in claim.get("evidence") or []
            ]
            if len(distinct) > 1:
                conflict_evidence = [
                    make_evidence(
                        claim.get("source_page"),
                        claim.get("source_text"),
                        circuit.get("figure_ref"),
                        "conflicting_component_values",
                        0.25,
                        "conflicting_values:" + ",".join(sorted(distinct)),
                        True,
                    )
                    for claim in claims
                ]
                assignments[designator] = {
                    "designator": designator,
                    "value": None,
                    "status": "conflict",
                    "candidates": sorted(distinct),
                    "ambiguity_reason": "conflicting_values:" + ",".join(sorted(distinct)),
                    "source_page": claims[0].get("source_page"),
                    "source_text": "; ".join(
                        dict.fromkeys(str(c.get("source_text") or "") for c in claims)
                    ),
                    "evidence": conflict_evidence,
                    "claims": claims,
                }
                conflicts.append(
                    {
                        "circuit": ck,
                        "figure_ref": circuit.get("figure_ref"),
                        "designator": designator,
                        "candidates": sorted(distinct),
                        "status": "conflict",
                        "auto_applied": False,
                        "source_page": conflict_evidence[0]["source_page"],
                        "source_text": conflict_evidence[0]["source_text"],
                        "evidence_type": "conflicting_component_values",
                        "confidence": 0.25,
                        "ambiguity_reason": "conflicting_values:" + ",".join(sorted(distinct)),
                        "requires_instructor_confirmation": True,
                        "evidence": conflict_evidence,
                    }
                )
                continue
            value = claims[0]["value"]
            if designator in assignments and assignments[designator].get("status") == "student_choice":
                # An explicit fixed value plus a student-choice row for the same
                # component is contradictory; keep it unresolved for review.
                conflict_evidence = [
                    make_evidence(
                        circuit.get("page"),
                        circuit.get("caption_text") or circuit.get("title") or "",
                        circuit.get("figure_ref"),
                        "fixed_value_and_student_choice_conflict",
                        0.35,
                        "fixed_value_conflicts_with_student_choice",
                        True,
                    )
                ]
                assignments[designator] = {
                    "designator": designator,
                    "value": None,
                    "status": "conflict",
                    "candidates": [value],
                    "ambiguity_reason": "fixed_value_conflicts_with_student_choice",
                    "source_page": conflict_evidence[0]["source_page"],
                    "source_text": conflict_evidence[0]["source_text"],
                    "evidence": conflict_evidence,
                }
                conflicts.append(
                    {
                        "circuit": ck,
                        "figure_ref": circuit.get("figure_ref"),
                        "designator": designator,
                        "candidates": [value],
                        "status": "conflict",
                        "auto_applied": False,
                        "source_page": conflict_evidence[0]["source_page"],
                        "source_text": conflict_evidence[0]["source_text"],
                        "evidence_type": "fixed_value_and_student_choice_conflict",
                        "confidence": 0.35,
                        "ambiguity_reason": "fixed_value_conflicts_with_student_choice",
                        "requires_instructor_confirmation": True,
                        "evidence": conflict_evidence,
                    }
                )
                continue
            assignments[designator] = {
                "designator": designator,
                "value": value,
                "status": "applied",
                "source_page": claims[0].get("source_page"),
                "source_text": "; ".join(
                    dict.fromkeys(str(c.get("source_text") or "") for c in claims)
                ),
                "evidence": evidence_items,
            }
            values[designator] = value
        circuit_component_assignments[ck] = assignments
        circuit_component_values[ck] = values

    # Reflect component conflicts back onto the source associations so UI and
    # auto-application flags never disagree with the safe component map.
    conflict_targets = {
        (item.get("circuit"), item.get("designator")) for item in conflicts
    }
    for assoc in associations:
        if not assoc.get("auto_applied"):
            continue
        involved = False
        for ck, cv in (assoc.get("component_values") or {}).items():
            if any((ck, designator) in conflict_targets for designator in cv):
                involved = True
                break
        if involved:
            assoc["status"] = "conflict"
            assoc["auto_applied"] = False
            assoc["requires_instructor_confirmation"] = True
            assoc["ambiguity_reason"] = "conflicting_values_with_another_source"
    applied_now = [assoc for assoc in associations if assoc.get("auto_applied")]
    for assoc in associations:
        ensure_evidence_fields(assoc, assoc.get("evidence") or [])

    # Attach resolved view to circuits (without private keys).
    output_circuits = []
    for circuit in merged_circuits:
        clean = {k: v for k, v in circuit.items() if not k.startswith("_")}
        ck = circuit["key"]
        clean["component_values"] = circuit_component_values.get(ck, {})
        clean["component_assignments"] = circuit_component_assignments.get(ck, {})
        clean["component_designators"] = sorted(
            set(clean["component_assignments"].keys())
            | {d for (claim_ck, d) in all_claim_groups if claim_ck == ck}
        )
        ensure_evidence_fields(clean, clean.get("evidence") or [])
        output_circuits.append(clean)

    # Strip private nearby context from association evidence source tables.
    for assoc in associations:
        assoc.pop("targets", None)
    # Suggestions may contain earlier references; keep JSON-safe copies.
    suggestions_out = []
    suggestion_keys = {id(item) for item in suggestions}
    for item in suggestions:
        copy_item = dict(item)
        copy_item["auto_applied"] = False
        copy_item["requires_instructor_confirmation"] = True
        ensure_evidence_fields(copy_item, copy_item.get("evidence") or [])
        suggestions_out.append(copy_item)
    for assoc in associations:
        if assoc.get("status") in ("conflict", "ambiguous", "suggestion") and id(assoc) not in suggestion_keys:
            suggestions_out.append(assoc)

    result = {
        "pages": len(pages),
        "headings": headings,
        "circuits": output_circuits,
        "tables": [clean_table_for_output(table) for table in all_tables],
        "associations": associations,
        "applied_associations": applied_now,
        "suggestions": suggestions_out,
        "inheritance": inheritance_outputs,
        "conflicts": conflicts,
        "component_values": circuit_component_values,
        "component_assignments": circuit_component_assignments,
        "rejected_tables": [
            clean_table_for_output(t) for t in all_tables if t.get("rejected")
        ],
        "evidence_fields": list(EVIDENCE_FIELDS),
    }
    return result


# Public aliases used by integration callers.
extract_document_context = analyze_document
resolve_cross_page_values = resolve_component_values


def extract_component_tables(source):
    pages = normalize_pages(source)
    lines, headings = _prepare_lines(pages)
    return _clean_table_internal_fields(_extract_tables_from_prepared(lines, headings))


def extract_inheritance_directives(source, circuits=None):
    pages = normalize_pages(source)
    return _extract_inheritance_directives(
        extract_units(pages)[0],
        circuits or extract_figure_definitions(pages),
    )


def clean_table_for_output(table):
    return {key: value for key, value in table.items() if not key.startswith("_")}

"""Signal generator settings and experiment variant extraction.

The module is intentionally deterministic and works on raw PDF bytes, page
text lists, or individual instruction strings.  It never computes or returns
expected measurement answers.

Signal records contain explicit parsed fields plus derived voltage equivalents
when the waveform is known.  When the waveform is absent, no peak/Vpp/RMS
conversion is invented; the ambiguity is reported on the record.  Generator
50-ohm output and High-Z settings are represented by separate fields.

Variant extraction returns a base-circuit + variant structure.  Each variant
records the base circuit, structured component/condition changes, preserved
conditions/components, and evidence metadata.  Variants are not emitted as
duplicate base circuits.

Usage example::

    from lab.experiment_semantics import (
        extract_signal_settings,
        extract_experiment_variants,
    )
    settings = extract_signal_settings("Apply a 1 kHz sine input of 200 mVpp.")
    result = extract_experiment_variants(
        "Figure 1. RC filter.\\nReplace R1 with 4.7k and repeat at 2 kHz."
    )
"""

from __future__ import annotations

import math
import re
from collections import defaultdict

from . import document_context as dc
from . import instruction_scope as scope_engine
from . import value_evidence

SIGNAL_FIELDS = (
    "waveform",
    "frequency_hz",
    "peak_voltage_v",
    "vpp_v",
    "rms_voltage_v",
    "dc_offset_v",
    "duty_cycle_percent",
    "phase_deg",
    "positive_supply_v",
    "negative_supply_v",
    "source_resistance_ohm",
    "load_resistance_ohm",
    "source_high_impedance",
)

_NUMBER = r"[+-]?(?:\d+(?:[.,]\d+)?|\.\d+)"
_VOLT_UNIT = r"(?:mV|uV|µV|μV|kV|V)"
_VOLTAGE_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9.])"
    r"(?P<sign>[+-]?)(?P<num>(?:\d+(?:[.,]\d+)?|\.\d+))"
    r"[\s-]*(?P<scale>mV|uV|µV|μV|kV|V)?"
    r"[\s-]*(?P<mod>\(?pp\)?|\(?p-p\)?|\(?peak[\s-]*to[\s-]*peak\)?|"
    r"\(?peak\)?|\(?pk\)?|\(?rms\)?|\(?dc\)?|\(?ac\)?)?"
    r"(?![A-Za-z])"
)
_SUPPLY_VOLT_RE = re.compile(
    r"(?i)(?P<sign>[+-]?)(?P<num>(?:\d+(?:[.,]\d+)?|\.\d+))\s*"
    r"(?P<scale>mV|uV|µV|μV|kV|V)\b"
)
_SUPPLY_VOLT_PATTERN = _SUPPLY_VOLT_RE.pattern.replace("(?i)", "", 1)
_FREQ_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9.])([+-]?(?:\d+(?:[.,]\d+)?|\.\d+))[\s-]*"
    r"(GHz|MHz|kHz|Hz)\b"
)
_R_VALUE = (
    r"(?P<value>[+-]?(?:\d+[A-Za-z]\d{1,3}|\d+(?:[.,]\d+)?|\.\d+)"
    r"\s*(?:meg|[pnumkKMGT])?\s*(?:\u03a9|\u2126|ohms?)?)"
)
_FREQ_SCALE = {"ghz": 1e9, "mhz": 1e6, "khz": 1e3, "hz": 1.0}
_VOLT_SCALE = {
    "mv": 1e-3,
    "uv": 1e-6,
    "µv": 1e-6,
    "μv": 1e-6,
    "kv": 1e3,
    "v": 1.0,
    "": 1.0,
}
_RES_PREFIX = {
    "": 1.0,
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "µ": 1e-6,
    "μ": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    "K": 1e3,
    "M": 1e6,
    "meg": 1e6,
    "MEG": 1e6,
    "Meg": 1e6,
    "G": 1e9,
    "T": 1e12,
}


def _fold(text):
    return dc._fold(text)


def _to_float(text):
    s = str(text or "").strip().replace(",", ".")
    return float(s)


def _clean_text(text):
    s = str(text or "")
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    s = s.replace("\u2126", "\u03a9")
    for glyph in ("\u00b5", "\u03bc"):
        s = s.replace(glyph, "u")
    return re.sub(r"\s+", " ", s).strip()


def _span_overlaps(a, b):
    return not (a[1] <= b[0] or a[0] >= b[1])


def _clause_for_span(text, start, end):
    """Return (clause_text, clause_start, clause_end) around one match."""
    separators = list(
        re.finditer(
            r"(?i)[,;]|\b(?:and|then|but|while|ve|ancak|fakat)\s+(?="
            r"(?:then\s+)?(?:measure|observe|record|plot|capture|compare|determine|"
            r"calculate|output|the\s+output|ölç|gözlem|kaydet|çiz|çıkış)\b)",
            text,
        )
    )
    left = 0
    right = len(text)
    for sep in separators:
        if sep.end() <= start:
            left = sep.end()
        elif sep.start() >= end:
            right = sep.start()
            break
    clause = text[left:right].strip()
    return clause, left, right


def _has_output_or_measurement_context(clause):
    return bool(
        re.search(
            r"(?i)\b(?:measure|measured|measurement|observe|observed|record|output|vout|"
            r"v_o|load\s+voltage|gain|phase\s+shift|cutoff|corner|bandwidth|plot|graph|"
            r"capture|screenshot|determine|calculate|compute|find|expected|theoretical|"
            r"compare|discuss|explain|design|choose|verify|check|simulate|response|"
            r"ölç|olc|ölçülen|olculen|gözlem|kaydet|çıkış|cikis|kazanç|kazanc|kesim|bant|"
            r"çiz|ciz|hesapla|bul|beklenen|teorik|karşılaştır|tartış|açıkla|tasarla|seç|"
            r"doğrula|benzet|yanıt)\b",
            clause,
        )
    )


def _has_input_or_source_context(clause):
    return bool(
        re.search(
            r"(?i)\b(?:input|apply|applied|drive|driven|driving|feed|fed|excite|excitation|"
            r"stimulus|source|signal|generator|function\s+generator|signal\s+generator|"
            r"waveform|sine|sinusoidal|square|triangle|sawtooth|pulse|amplitude|vin|v_in|"
            r"supply|supplies|rail|vcc|vdd|vee|vss|load|y[uü]k\w*|giri[şs]\w*|sinya?l\w*|"
            r"uygula\w*|s[uü]r\w*|besle\w*|kaynak\w*|jenerat[oö]r\w*|uretec\w*|u[ü]rete[cç]\w*|"
            r"genlik\w*|dalga\w*|fonksiyon\w*)\b",
            clause,
        )
    )


def _signal_setting_sentence(text):
    raw = _clean_text(text)
    if not raw:
        return False
    # Explanatory prose that describes a circuit is not a generator setting.
    if re.match(
        r"(?i)^\s*(?:when|if|while|because|although|since|it\s+is\s+important)\b",
        raw,
    ):
        return False
    if re.search(
        r"(?i)\b(?:do\s+not\s+conduct|begins?\s+to\s+conduct|turns?\s+on\s+and|"
        r"information\s+is\s+lost|crossover\s+region|quiescent\s+point)\b",
        raw,
    ):
        return False
    if re.search(
        r"(?i)\b(?:curve\s+trace|curve\s+tracer|oscilloscope|scope\s+(?:to|for)|"
        r"cursor|probe\s+compensation|Vg/step|Vds\s+max|Is\s+max)\b",
        raw,
    ) and not re.search(
        r"(?i)\b(?:function\s+generator|signal\s+generator|apply|input\s+signal|"
        r"stimulus)\b",
        raw,
    ):
        return False
    # Exclude pure requirement/specification lines.
    if re.search(
        r"(?i)\b(?:requirement|specification|must\s+meet|should\s+meet|greater\s+than|"
        r"less\s+than|between\s+\S+\s+and\s+\S+|within\s+\S+\s+of|at\s+least|at\s+most)\b",
        raw,
    ):
        if not re.search(
            r"(?i)\b(?:apply|set|drive|feed|use|connect|adjust|change|repeat)\b", raw
        ):
            return False
    source = re.search(
        r"(?i)\b(?:input|apply|applied|drive|driven|driving|feed|stimulus|function\s+generator|"
        r"signal\s+generator|generator|source|waveform|sine|sinusoidal|sinusoid|square|"
        r"triangle|sawtooth|pulse|amplitude|vin|v_in|supply|supplies|rail|vcc|vdd|vee|vss|"
        r"load|y[uü]k\w*|giri[şs]\w*|sinya?l\w*|uygula\w*|s[uü]r\w*|besle\w*|kaynak\w*|"
        r"jenerat[oö]r\w*|u[ü]rete[cç]\w*|uretec\w*|genlik\w*|dalga\w*|fonksiyon\w*)\b",
        raw,
    )
    setting_verb = re.search(
        r"(?i)\b(?:set|change|adjust|configure|tune|switch|reduce|decrease|lower|raise|"
        r"increase|halve|divide|multiply|apply|drive|feed|use|give|present|"
        r"ayarla\w*|de[ğg]i[şs]tir\w*|azalt\w*|art[ıi]r\w*|d[uü][şs][uü]r\w*|kullan\w*)\b",
        raw,
    )
    measurement_only = _has_output_or_measurement_context(raw) and not source
    if measurement_only:
        return False
    if re.search(
        r"(?i)\b(?:measure|measured|measurement|record|observe|plot|capture|determine|"
        r"calculate|compute|find|compare|discuss|explain|design|choose|verify|check)\b",
        raw,
    ) and not source:
        return False
    if not source and not setting_verb:
        return False
    # Sentences about a parameter change need an explicit parameter keyword and
    # should not be a request to calculate a result.
    if setting_verb and not source:
        if _has_output_or_measurement_context(raw) and not re.search(
            r"(?i)\b(?:frequency|frekans|amplitude|offset|duty|phase|waveform|supply|besleme)\b",
            raw,
        ):
            return False
        if re.search(r"(?i)\b(?:gain|kazanç|kazanc|cutoff|kesim|bandwidth|bant)\b", raw):
            return False
    return True


def _record_evidence(record, page, text, evidence_type="explicit_instruction", confidence=0.95, ambiguity=None, requires=False):
    evidence = dc.make_evidence(page, text, record.get("figure_ref"), evidence_type, confidence, ambiguity, requires)
    record["evidence"] = [evidence]
    # Keep the exposed top-level confidence and the primary evidence item in
    # lockstep (the old code left the pre-initialised 0.0 value in place).
    for field in dc.EVIDENCE_FIELDS:
        record[field] = evidence[field]
    dc.ensure_evidence_fields(record, [evidence])
    return record


def _empty_signal_record(page):
    return {
        "source_page": page,
        "source_text": "",
        "figure_ref": None,
        "evidence_type": "explicit_instruction",
        "confidence": 0.0,
        "ambiguity_reason": None,
        "requires_instructor_confirmation": False,
        "waveform": None,
        "frequency_hz": None,
        "frequency_change": None,
        "frequency_range_hz": None,
        "frequency_sweep_hz": None,
        "peak_voltage_v": None,
        "vpp_v": None,
        "rms_voltage_v": None,
        "unqualified_voltage_v": None,
        "dc_offset_v": None,
        "duty_cycle_percent": None,
        "phase_deg": None,
        "positive_supply_v": None,
        "negative_supply_v": None,
        "supply_type": None,
        "source_resistance_ohm": None,
        "source_resistance": None,
        "source_high_impedance": None,
        "load_resistance_ohm": None,
        "load_resistance": None,
        "relative_change": None,
        "explicit_fields": [],
        "derived_fields": [],
        "inherited_fields": [],
        "conversion": None,
        "ambiguity_reasons": [],
        "conflicts": {},
    }


def _add_field_candidate(store, field, value, span, raw):
    store[field].append({"value": value, "span": span, "raw": raw})


def _resolve_candidates(record, store, fields, *, allow_same=True):
    conflicts = record["conflicts"]
    for field in fields:
        candidates = store.get(field) or []
        if not candidates:
            continue
        values = []
        for candidate in candidates:
            value = candidate["value"]
            if isinstance(value, float):
                if not any(math.isclose(value, existing, rel_tol=1e-12, abs_tol=1e-15) for existing in values):
                    values.append(value)
            elif value not in values:
                values.append(value)
        if len(values) == 1:
            record[field] = values[0]
            record["explicit_fields"].append(field)
        elif len(values) > 1 and allow_same:
            conflicts[field] = values
            record[field] = None
            record["ambiguity_reasons"].append(f"conflicting_{field}_values")
        elif values:
            record[field] = values[0]
            record["explicit_fields"].append(field)


def _parse_supply_settings(text, record, used_spans):
    supply_context = bool(
        re.search(
            r"(?i)\b(?:supply|supplies|rails?|besleme|kaynak(?:lar[ıi])?|vcc|vdd|vee|vss|"
            r"vpos|vneg|dual|bipolar|split|çift|simetrik|pozitif|negatif|positive|negative)\b",
            text,
        )
    )
    pos_candidates = []
    neg_candidates = []
    # Explicit ±V.
    for match in re.finditer(r"(?i)±\s*" + _SUPPLY_VOLT_PATTERN, text):
        inner = _SUPPLY_VOLT_RE.search(match.group(0).replace("±", " "))
        if not inner:
            continue
        value = abs(_to_float(inner.group("num"))) * _VOLT_SCALE.get(inner.group("scale").lower(), 1.0)
        if supply_context or re.search(r"(?i)\b(?:dual|bipolar|split|çift)\b", text):
            pos_candidates.append((value, (match.start(), match.end()), match.group(0)))
            neg_candidates.append((-value, (match.start(), match.end()), match.group(0)))
            used_spans.append((match.start(), match.end()))
    # "Positive and negative 15 V supplies" / "12 V positive and negative rails".
    if supply_context and not pos_candidates and not neg_candidates:
        for pattern in (
            r"(?i)\b(?:positive\s+and\s+negative|negative\s+and\s+positive|"
            r"positive/negative|po?zitif\s+ve\s+negatif|negatif\s+ve\s+pozitif|"
            r"art[ıi]\s+ve\s+eksi|eksi\s+ve\s+art[ıi])\b[^.;]{0,25}?"
            + _SUPPLY_VOLT_PATTERN,
            r"(?i)" + _SUPPLY_VOLT_PATTERN
            + r"\s+(?:positive\s+and\s+negative|negative\s+and\s+positive|"
            r"po?zitif\s+ve\s+negatif|negatif\s+ve\s+pozitif|"
            r"art[ıi]\s+ve\s+eksi|eksi\s+ve\s+art[ıi])\b[^.;]{0,25}?"
            r"(?:supplies?|rails?|besleme\w*|kaynak\w*)?",
        ):
            match = re.search(pattern, text)
            if not match:
                continue
            inner = _SUPPLY_VOLT_RE.search(match.group(0))
            if not inner:
                continue
            value = abs(_to_float(inner.group("num"))) * _VOLT_SCALE.get(
                inner.group("scale").lower(), 1.0
            )
            pos_candidates.append((value, (match.start(), match.end()), match.group(0)))
            neg_candidates.append((-value, (match.start(), match.end()), match.group(0)))
            used_spans.append((match.start(), match.end()))
            break
    # Named positive/negative rails.
    rail_pattern = re.compile(
        r"(?i)\b(?P<label>V(?:cc|dd|pos|plus)|V(?:ee|ss|neg|minus)|positive\s+(?:supply|rail)|"
        r"negative\s+(?:supply|rail)|pozitif\s+besleme|negatif\s+besleme|pozitif\s+kaynak|"
        r"negatif\s+kaynak)\b\s*(?:voltage\s+|gerilimi\s+)?(?:=|:|is|of|to)?\s*"
        + _SUPPLY_VOLT_PATTERN
    )
    for match in rail_pattern.finditer(text):
        label = _fold(match.group("label"))
        sign = match.group("sign") or ""
        if label.startswith("vee") or "negative" in label or "negatif" in label or label.startswith("vss") or label.startswith("vneg") or label.startswith("vminus"):
            value = _to_float(match.group("num")) * _VOLT_SCALE.get(match.group("scale").lower(), 1.0)
            # Negative-named rails are negative unless a sign already says so.
            if sign not in ("-",):
                value = -abs(value)
            else:
                value = -abs(value)
            neg_candidates.append((value, (match.start(), match.end()), match.group(0)))
        else:
            value = _to_float(match.group("num")) * _VOLT_SCALE.get(match.group("scale").lower(), 1.0)
            if sign == "-":
                value = -abs(value)
            pos_candidates.append((value, (match.start(), match.end()), match.group(0)))
        used_spans.append((match.start(), match.end()))
    # Positive/negative sign pairs near supply words.
    if supply_context and not (pos_candidates and neg_candidates):
        signed = []
        for match in re.finditer(r"(?<![A-Za-z0-9])([+-])\s*" + _SUPPLY_VOLT_PATTERN, text):
            sign = match.group(1)
            # Reconstruct groups from the full match via inner search.
            inner = _SUPPLY_VOLT_RE.search(match.group(0)[1:])
            if not inner:
                continue
            value = _to_float(inner.group("num")) * _VOLT_SCALE.get(inner.group("scale").lower(), 1.0)
            signed.append((sign, value, (match.start(), match.end()), match.group(0)))
        if signed:
            positives = [item for item in signed if item[0] == "+"]
            negatives = [item for item in signed if item[0] == "-"]
            if positives and not pos_candidates:
                pos_candidates.append((abs(positives[0][1]), positives[0][2], positives[0][3]))
                used_spans.append(positives[0][2])
            if negatives and not neg_candidates:
                neg_candidates.append((-abs(negatives[0][1]), negatives[0][2], negatives[0][3]))
                used_spans.append(negatives[0][2])
    # A single unnamed supply voltage.
    if supply_context and not pos_candidates and not neg_candidates:
        for match in _SUPPLY_VOLT_RE.finditer(text):
            span = (match.start(), match.end())
            if any(_span_overlaps(span, used) for used in used_spans):
                continue
            before = text[max(0, match.start() - 45) : match.start()]
            after = text[match.end() : match.end() + 25]
            if re.search(r"(?i)\b(?:offset|bias|ofset|load|yük|source\s+resistance|internal)\b", before + " " + after):
                continue
            if re.search(r"(?i)\b(?:supply|supplies|rail|besleme|kaynak)\b", before + " " + after):
                value = _to_float(match.group("num")) * _VOLT_SCALE.get(match.group("scale").lower(), 1.0)
                sign = match.group("sign")
                if sign == "-":
                    neg_candidates.append((-abs(value), span, match.group(0)))
                    used_spans.append(span)
                else:
                    pos_candidates.append((abs(value), span, match.group(0)))
                    used_spans.append(span)
                break
    if pos_candidates:
        values = sorted({round(item[0], 9) for item in pos_candidates})
        if len(values) == 1:
            record["positive_supply_v"] = values[0]
            record["explicit_fields"].append("positive_supply_v")
        else:
            record["conflicts"]["positive_supply_v"] = values
            record["ambiguity_reasons"].append("conflicting_positive_supply_values")
    if neg_candidates:
        values = sorted({round(item[0], 9) for item in neg_candidates})
        values = [value for value in values if value <= 0]
        if len(values) == 1:
            record["negative_supply_v"] = values[0]
            record["explicit_fields"].append("negative_supply_v")
        elif values:
            record["conflicts"]["negative_supply_v"] = values
            record["ambiguity_reasons"].append("conflicting_negative_supply_values")
    if record["positive_supply_v"] is not None or record["negative_supply_v"] is not None:
        record["supply_type"] = "dual" if record["negative_supply_v"] is not None else "single"


def _parse_resistance_phrase(raw):
    text = str(raw or "").strip()
    if not text:
        return None, None
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    text = re.sub(r"\s+", "", text)
    if not re.search(r"[A-Za-z\u03a9\u00b5\u03bc]", text):
        text += "\u03a9"
    canonical = value_evidence.normalize_value(text, "R")
    if canonical is None or canonical.startswith("-"):
        return None, None
    match = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))(meg|[pnumkgt])?", canonical)
    if not match:
        return canonical, None
    number, suffix = match.groups()
    factor = {
        "": 1.0,
        "p": 1e-12,
        "n": 1e-9,
        "u": 1e-6,
        "m": 1e-3,
        "k": 1e3,
        "meg": 1e6,
        "g": 1e9,
        "t": 1e12,
    }.get(suffix or "", 1.0)
    return canonical, float(number) * factor


def _parse_resistance_settings(text, record, used_spans):
    source_matches = []
    load_matches = []
    # Explicit source/generator/internal resistance patterns.
    source_patterns = [
        r"(?i)\b(?:source|internal|output)\s+(?:resistance|impedance)\s*"
        r"(?:of|is|are|=|:|to)?\s*" + _R_VALUE,
        r"(?i)\b(?:function\s+generator|signal\s+generator|generator|sinyal\s+[uü]reteci|jenerat[oö]r)\b"
        r"[^.;]{0,55}?(?:resistance|impedance|diren[çc]i|empedans[ıi])\s*"
        r"(?:of|is|are|=|:|to)?\s*" + _R_VALUE,
        r"(?i)\b(?:R_?gen|R_?s|R_?S|source\s+resistance|i[çc]\s+diren[çc]|kaynak\s+diren[çc])\b"
        r"\s*(?:=|:|is|of)?\s*" + _R_VALUE,
        r"(?i)\b(?:function\s+generator|signal\s+generator|generator|sinyal\s+[uü]reteci)\b"
        r"[^.;,]{0,35}?\b(?:with|has|having|of|is|at)\s+(?:a\s+)?"
        r"(?P<value>[+-]?(?:\d+(?:[.,]\d+)?|\.\d+)\s*(?:meg|[pnumkKMGT])?\s*(?:\u03a9|\u2126|ohms?))"
        r"(?!\s*(?:load|y[uü]k))\b",
        r"(?i)(?P<value>[+-]?(?:\d+(?:[.,]\d+)?|\.\d+)\s*(?:meg|[pnumkKMGT])?\s*(?:\u03a9|\u2126|ohms?))\s+"
        r"(?:source|internal|generator|output)\s+(?:resistance|impedance|diren[çc]i|empedans[ıi])\b",
        r"(?i)(?P<value>[+-]?(?:\d+(?:[.,]\d+)?|\.\d+)\s*(?:meg|[pnumkKMGT])?\s*(?:\u03a9|\u2126|ohms?))\s+"
        r"(?:resistor|resistance)\s+(?:is\s+)?internal\s+to\s+(?:the\s+)?(?:function\s+)?generator\b",
        r"(?i)\b(?:the\s+)?(?P<value>[+-]?(?:\d+(?:[.,]\d+)?|\.\d+)\s*(?:meg|[pnumkKMGT])?\s*(?:\u03a9|\u2126|ohms?))\s+"
        r"(?:function|signal)\s+generator\b",
        r"(?i)\b(?:function|signal)\s+generator\b[^.;,]{0,25}?"
        r"(?P<value>[+-]?(?:\d+(?:[.,]\d+)?|\.\d+)\s*(?:meg|[pnumkKMGT])?\s*(?:\u03a9|\u2126|ohms?))"
        r"(?!\s*(?:load|y[uü]k))\b",
    ]
    # Require resistance keyword for the first loose source pattern.
    for idx, pattern in enumerate(source_patterns):
        for match in re.finditer(pattern, text):
            value_text = match.groupdict().get("value")
            if not value_text:
                # First pattern has no named group; extract trailing value.
                seg = match.group(0)
                vm = re.search(
                    _R_VALUE, seg, re.I
                )
                if not vm:
                    continue
                value_text = vm.group("value")
            if idx == 0 and not re.search(
                r"(?i)\b(?:resistance|impedance|diren[çc]|empedans)\b", match.group(0)
            ):
                continue
            # Ignore negated "not 50 Ω / instead of 50 Ω".
            prefix = text[max(0, match.start() - 18) : match.start()]
            if re.search(r"(?i)\b(?:not|no|instead\s+of|rather\s+than|değil|degil)\s*$", prefix):
                continue
            span = (match.start(), match.end())
            if any(_span_overlaps(span, used) for used in used_spans):
                continue
            if re.search(r"(?i)\b(?:load|yük|yuk)\b", text[max(0, match.start() - 12) : match.end() + 12]) and not re.search(
                r"(?i)\b(?:source|internal|generator)\b", match.group(0)
            ):
                # The 50 ohm resistor may be described as internal; otherwise avoid
                # treating an adjacent load value as source resistance.
                if not re.search(r"(?i)\binternal\b", text[max(0, match.start() - 30) : match.end() + 30]):
                    continue
            canonical, numeric = _parse_resistance_phrase(value_text)
            if canonical is not None:
                source_matches.append((numeric, canonical, span, match.group(0)))
                break
    # High impedance setting.
    if re.search(
        r"(?i)\b(?:(?:high|hi)[\s-]*(?:z|impedance)|high\s+impedance|high-impedance|"
        r"yüksek\s+empedans)\b",
        text,
    ):
        context = _clause_for_span(text, 0, len(text))[0]
        if re.search(
            r"(?i)\b(?:generator|function\s+generator|signal\s+generator|source|signal|"
            r"set|configure|switch|mode|setting|ayar|ayarla|jeneratör|jemeratör)\b",
            text,
        ) or re.search(r"(?i)\b(?:high|hi)\s*z\b", text):
            record["source_high_impedance"] = True
            record["explicit_fields"].append("source_high_impedance")
        del context
    # Load resistance patterns.
    load_patterns = [
        r"(?i)\b(?:load|yük|yuk)\s+(?:resistance|resistor|direnci|diren[çc])?\s*"
        r"(?:of|is|are|=|:|to)?\s*" + _R_VALUE,
        r"(?i)\b(?:R_?L|Rload|R_?load)\s*(?:=|:|is|of)?\s*" + _R_VALUE,
        r"(?i)\b(?:with|using|into|driv(?:e|es|ing|en)|connected\s+to|"
        r"terminated\s+(?:in|with)|across|feeds?|connected\s+across)\s+(?:a\s+|an\s+)?"
        + _R_VALUE
        + r"\s*(?:\u03a9|\u2126|ohms?)?\s*(?:load|yük|yuk)\b",
        r"(?i)" + _R_VALUE + r"\s*(?:\u03a9|\u2126|ohms?)?\s*(?:load|yük|yuk)\b",
        r"(?i)\b(?:yük|yuk)\s+(?:direnci|olarak|için)?\s*(?:=|:|of|is)?\s*" + _R_VALUE,
    ]
    for idx, pattern in enumerate(load_patterns):
        for match in re.finditer(pattern, text):
            value_text = match.groupdict().get("value")
            if not value_text:
                continue
            if idx == 0 and not re.search(r"(?i)\b(?:load|yük|yuk)\b", match.group(0)):
                continue
            prefix = text[max(0, match.start() - 18) : match.start()]
            if re.search(r"(?i)\b(?:not|no|instead\s+of|rather\s+than|değil|degil)\s*$", prefix):
                continue
            span = (match.start(), match.end())
            if any(_span_overlaps(span, used) for used in used_spans):
                continue
            canonical, numeric = _parse_resistance_phrase(value_text)
            if canonical is None:
                continue
            load_matches.append((numeric, canonical, span, match.group(0)))
            used_spans.append(span)
            break
    if source_matches:
        # Prefer explicit source resistance unless high-Z is stated in the same sentence
        # without explicit source wording.
        values = []
        for numeric, canonical, span, raw in source_matches:
            if numeric is not None and not any(math.isclose(numeric, v, rel_tol=1e-12, abs_tol=1e-15) for v in values):
                values.append(numeric)
            used_spans.append(span)
        if len(values) == 1:
            record["source_resistance_ohm"] = round(values[0], 9)
            record["source_resistance"] = source_matches[0][1]
            record["explicit_fields"].append("source_resistance_ohm")
        elif len(values) > 1:
            record["conflicts"]["source_resistance_ohm"] = values
            record["ambiguity_reasons"].append("conflicting_source_resistance_values")
    if load_matches:
        values = []
        for numeric, canonical, span, raw in load_matches:
            if numeric is not None and not any(math.isclose(numeric, v, rel_tol=1e-12, abs_tol=1e-15) for v in values):
                values.append(numeric)
        if len(values) == 1:
            record["load_resistance_ohm"] = round(values[0], 9)
            record["load_resistance"] = load_matches[0][1]
            record["explicit_fields"].append("load_resistance_ohm")
        elif len(values) > 1:
            record["conflicts"]["load_resistance_ohm"] = values
            record["ambiguity_reasons"].append("conflicting_load_resistance_values")


def _parse_voltage_settings(text, record, used_spans):
    # DC offset first so its span is excluded from signal amplitude parsing.
    offset_patterns = [
        r"(?i)\b(?:dc\s+offset|offset(?:\s+voltage)?|dc\s+bias|bias(?:\s+voltage)?|"
        r"dc\s+seviye|ofset|dc\s+ofset|sapma)\b\s*(?:of|is|=|:|to)?\s*"
        + _SUPPLY_VOLT_PATTERN,
        r"(?i)(?P<sign>[+-]?)(?P<num>(?:\d+(?:[.,]\d+)?|\.\d+))\s*"
        r"(?P<scale>mV|uV|µV|μV|kV|V)\s*(?:dc\s+offset|offset|dc\s+bias|ofset)\b",
        r"(?i)\bcenter(?:ed)?\s+at\s+" + _SUPPLY_VOLT_PATTERN,
    ]
    offset_candidates = []
    for idx, pattern in enumerate(offset_patterns):
        for match in re.finditer(pattern, text):
            span = (match.start(), match.end())
            if any(_span_overlaps(span, used) for used in used_spans):
                continue
            num_match = re.search(
                r"(?i)([+-]?)(?P<num>(?:\d+(?:[.,]\d+)?|\.\d+))\s*(?P<scale>mV|uV|µV|μV|kV|V)\b",
                match.group(0),
            )
            if not num_match:
                continue
            value = _to_float(num_match.group("num")) * _VOLT_SCALE.get(num_match.group("scale").lower(), 1.0)
            if num_match.group(1) == "-":
                value = -abs(value)
            offset_candidates.append(value)
            used_spans.append(span)
        if offset_candidates:
            break
    if offset_candidates:
        values = sorted({round(v, 9) for v in offset_candidates})
        if len(values) == 1:
            record["dc_offset_v"] = values[0]
            record["explicit_fields"].append("dc_offset_v")
        else:
            record["conflicts"]["dc_offset_v"] = values
            record["ambiguity_reasons"].append("conflicting_dc_offset_values")

    # Duty cycle.
    duty_candidates = []
    for pattern in (
        r"(?i)(\d+(?:[.,]\d+)?)\s*%\s*(?:duty\s*cycle|görev\s*döngüsü|gorev\s*dongusu|duty)\b",
        r"(?i)\b(?:duty\s*cycle|görev\s*döngüsü|gorev\s*dongusu|duty)\b\s*"
        r"(?:of|is|=|:)?\s*(\d+(?:[.,]\d+)?)\s*%",
    ):
        for match in re.finditer(pattern, text):
            duty_candidates.append(round(_to_float(match.group(1)), 6))
            used_spans.append((match.start(), match.end()))
    if duty_candidates:
        values = sorted(set(duty_candidates))
        if len(values) == 1:
            record["duty_cycle_percent"] = values[0]
            record["explicit_fields"].append("duty_cycle_percent")
        else:
            record["conflicts"]["duty_cycle_percent"] = values
            record["ambiguity_reasons"].append("conflicting_duty_cycle_values")

    # Phase.
    phase_candidates = []
    for pattern in (
        r"(?i)\bphase(?:\s+shift|\s+angle)?\s*(?:of|is|=|:)?\s*"
        r"([+-]?\d+(?:[.,]\d+)?)\s*(?:°|deg(?:rees?)?)\b",
        r"(?i)\b([+-]?\d+(?:[.,]\d+)?)\s*(?:°|deg(?:rees?)?)\s*phase(?:\s+shift|\s+angle)?\b",
        r"(?i)\bfaz(?:\s+kaymas[ıi]|\s+aç[ıi]s[ıi])?\s*(?:=|:|of|is)?\s*"
        r"([+-]?\d+(?:[.,]\d+)?)\s*(?:°|derece|deg(?:rees?)?)\b",
    ):
        for match in re.finditer(pattern, text):
            phase_candidates.append(round(_to_float(match.group(1)), 6))
            used_spans.append((match.start(), match.end()))
    if phase_candidates:
        values = sorted(set(phase_candidates))
        if len(values) == 1:
            record["phase_deg"] = values[0]
            record["explicit_fields"].append("phase_deg")
        else:
            record["conflicts"]["phase_deg"] = values
            record["ambiguity_reasons"].append("conflicting_phase_values")

    # Waveform aliases (do not treat "DC offset" as a waveform).
    waveform_hits = []
    waveform_patterns = (
        ("sine", r"(?i)\b(?:sine|sinusoidal|sinusoid|sinüzoidal|sinuzoidal|sinüs|sinus)\b"),
        ("square", r"(?i)\b(?:square(?:\s+wave)?|kare(?:\s+dalga)?|dikdörtgen|dikdortgen)\b"),
        ("triangle", r"(?i)\b(?:triangle(?:\s+wave)?|triangular|üçgen|ucgen)\b"),
        ("sawtooth", r"(?i)\b(?:sawtooth|saw\s+tooth|ramp|testere(?:\s+di[şs]li)?|di[şs]li)\b"),
        ("pulse", r"(?i)\b(?:pulse(?:\s+train|\s+wave)?|darbeli|darbe)\b"),
    )
    for name, pattern in waveform_patterns:
        if re.search(pattern, text):
            waveform_hits.append(name)
    if re.search(r"(?i)\bDC\s+(?:input|signal|level|source)\b", text) or re.search(
        r"(?i)\b(?:apply|set|use|connect|drive|feed|inject|provide)\b[^.;]{0,40}"
        r"\bDC\s+(?:voltage|bias|supply)\b",
        text,
    ):
        waveform_hits.append("dc")
    waveform_hits = list(dict.fromkeys(waveform_hits))
    if len(waveform_hits) == 1:
        record["waveform"] = waveform_hits[0]
        record["explicit_fields"].append("waveform")
    elif len(waveform_hits) > 1:
        record["conflicts"]["waveform"] = waveform_hits
        record["ambiguity_reasons"].append("conflicting_waveform_values")

    # Voltage quantities.
    voltage_store = defaultdict(list)
    for match in _VOLTAGE_RE.finditer(text):
        scale = (match.group("scale") or "").strip()
        mod = (
            (match.group("mod") or "")
            .strip()
            .lower()
            .replace(" ", "-")
            .strip("()")
        )
        if not scale and not mod:
            continue
        span = (match.start(), match.end())
        if any(_span_overlaps(span, used) for used in used_spans):
            continue
        before_char = text[max(0, match.start() - 4) : match.start()]
        if "±" in before_char:
            continue
        value = _to_float(match.group("num")) * _VOLT_SCALE.get(scale.lower(), 1.0)
        if match.group("sign") == "-":
            value = -abs(value)
        clause, c_start, c_end = _clause_for_span(text, span[0], span[1])
        local = text[max(c_start, span[0] - 35) : min(c_end, span[1] + 35)]
        if _has_output_or_measurement_context(clause) and not _has_input_or_source_context(clause):
            continue
        if _has_output_or_measurement_context(local) and not re.search(
            r"(?i)\b(?:input|apply|applied|generator|source|signal|drive|feed|stimulus|supply|load|"
            r"giriş|giris|uygula|sinyal|jeneratör|kaynak)\b",
            local,
        ):
            continue
        explicit_modifier = mod in ("pp", "p-p", "rms", "peak", "pk")
        if not explicit_modifier:
            if re.search(r"(?i)\b(?:offset|bias|ofset)\b", local) and not re.search(
                r"(?i)\b(?:amplitude|pp|rms|peak)\b", local
            ):
                continue
            if re.search(r"(?i)\b(?:supply|supplies|rail|besleme|vcc|vdd|vee|vss)\b", local) and not re.search(
                r"(?i)\b(?:input|signal|applied|apply|amplitude)\b", local
            ):
                continue
        if mod in ("pp", "p-p"):
            field = "vpp_v"
        elif mod == "rms":
            field = "rms_voltage_v"
        elif mod in ("peak", "pk"):
            field = "peak_voltage_v"
        elif mod in ("dc", "ac"):
            continue
        else:
            if re.search(r"(?i)\b(?:peak|amplitude|genlik|tepe)\b", local):
                field = "peak_voltage_v"
            elif re.search(r"(?i)\b(?:rms|effective|etkin)\b", local):
                field = "rms_voltage_v"
            elif re.search(r"(?i)\b(?:pp|peak-to-peak|tepe-tepe)\b", local):
                field = "vpp_v"
            else:
                field = "unqualified_voltage_v"
        _add_field_candidate(voltage_store, field, round(value, 9), span, match.group(0))
    _resolve_candidates(
        record,
        voltage_store,
        ("vpp_v", "peak_voltage_v", "rms_voltage_v", "unqualified_voltage_v"),
    )
    if record["unqualified_voltage_v"] is not None:
        record["ambiguity_reasons"].append("voltage_qualifier_peak_vpp_rms_unspecified")
    # Check consistency of multiple explicit voltage quantities when waveform is known.
    explicit_voltages = [
        field
        for field in ("peak_voltage_v", "vpp_v", "rms_voltage_v")
        if record.get(field) is not None
    ]
    if len(explicit_voltages) >= 2:
        waveform = record.get("waveform")
        if waveform == "sine":
            peaks = []
            for field in explicit_voltages:
                value = record[field]
                if field == "peak_voltage_v":
                    peaks.append(value)
                elif field == "vpp_v":
                    peaks.append(value / 2.0)
                elif field == "rms_voltage_v":
                    peaks.append(value * math.sqrt(2.0))
            if peaks and (max(peaks) - min(peaks)) / max(max(peaks), 1e-15) > 0.02:
                record["conflicts"]["voltage_quantities"] = {
                    field: record[field] for field in explicit_voltages
                }
                record["ambiguity_reasons"].append("inconsistent_voltage_quantities")
                record["requires_instructor_confirmation"] = True


def _convert_voltage_record(record):
    waveform = record.get("waveform")
    peak = record.get("peak_voltage_v")
    vpp = record.get("vpp_v")
    rms = record.get("rms_voltage_v")
    explicit = {
        field
        for field in ("peak_voltage_v", "vpp_v", "rms_voltage_v")
        if record.get(field) is not None
    }
    if "voltage_quantities" in (record.get("conflicts") or {}):
        return
    if not explicit:
        return
    if not waveform:
        record["ambiguity_reasons"].append("waveform_unknown_no_crest_factor_conversion")
        record["requires_instructor_confirmation"] = True
        return
    if waveform not in ("sine", "square", "triangle"):
        record["ambiguity_reasons"].append(
            f"waveform_{waveform}_crest_factor_not_assumed"
        )
        record["requires_instructor_confirmation"] = True
        return
    sqrt2 = math.sqrt(2.0)
    sqrt3 = math.sqrt(3.0)
    crest_rms = {"sine": sqrt2, "square": 1.0, "triangle": sqrt3}[waveform]
    derived = []
    if vpp is not None and peak is None:
        peak = vpp / 2.0
        record["peak_voltage_v"] = round(peak, 9)
        derived.append("peak_voltage_v")
    if peak is not None and vpp is None:
        vpp = 2.0 * peak
        record["vpp_v"] = round(vpp, 9)
        derived.append("vpp_v")
    if peak is not None and rms is None:
        rms = peak / crest_rms
        record["rms_voltage_v"] = round(rms, 9)
        derived.append("rms_voltage_v")
    if rms is not None and peak is None:
        peak = rms * crest_rms
        record["peak_voltage_v"] = round(peak, 9)
        derived.append("peak_voltage_v")
        if vpp is None:
            vpp = 2.0 * peak
            record["vpp_v"] = round(vpp, 9)
            derived.append("vpp_v")
    if vpp is not None and rms is None:
        rms = (vpp / 2.0) / crest_rms
        record["rms_voltage_v"] = round(rms, 9)
        derived.append("rms_voltage_v")
    record["derived_fields"] = [field for field in derived if field not in record["explicit_fields"]]
    if record["derived_fields"]:
        context_note = {"sine": "sine_vpeak_vpp_over_2_rms_over_sqrt2",
                        "square": "square_symmetric_vrms_vpeak",
                        "triangle": "triangle_vrms_vpeak_over_sqrt3"}[waveform]
        record["conversion"] = {
            "waveform": waveform,
            "relation": context_note,
            "assumes_symmetric_zero_mean_waveform": True,
            "note": "DC offset, if present, is stored separately and not folded into AC RMS.",
        }


def _parse_initial_amplitude_factor(text):
    sentence = str(text or "")
    folded = _fold(sentence)
    if re.match(
        r"(?i)^\s*(?:when|if|while|because|although|since|it\s+is\s+important)\b",
        sentence,
    ):
        return None
    # English factor phrases.
    match = re.search(
        r"(?i)\b(reduce|decrease|lower|drop|increase|raise|multiply|divide|scale|halve|double)\b"
        r"[^.;]{0,80}?\b(?:amplitude|input|signal|vin|v_in|amplitude)\b[^.;]{0,40}?",
        sentence,
    )
    factor = None
    verb = None
    explicit_from_to = None
    if match:
        verb = match.group(1).lower()
        tail = sentence[match.start() :]
        if re.search(r"(?i)\bhalve\b", sentence):
            factor = 0.5
        elif re.search(r"(?i)\bdouble\b", sentence):
            factor = 2.0
        else:
            factor_match = re.search(
                r"(?i)(?:by\s+a\s+factor\s+of\s+|by\s+|of\s+|to\s+)?"
                r"(\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|half|[a-z]+(?=\s+times?))",
                tail,
            )
            if factor_match:
                raw_factor = factor_match.group(1)
                word_map = {
                    "one": 1.0, "two": 2.0, "three": 3.0, "four": 4.0, "five": 5.0,
                    "six": 6.0, "seven": 7.0, "eight": 8.0, "nine": 9.0, "ten": 10.0,
                    "half": 0.5,
                }
                if raw_factor.lower() in word_map:
                    factor = word_map[raw_factor.lower()]
                elif re.fullmatch(r"\d+(?:\.\d+)?", raw_factor):
                    factor = float(raw_factor)
            pct = re.search(r"(?i)\b(\d+(?:\.\d+)?)\s*%", sentence)
            if pct:
                percent = float(pct.group(1)) / 100.0
                factor = 1.0 - percent if verb in ("reduce", "decrease", "lower", "drop") else 1.0 + percent
        if verb in ("reduce", "decrease", "lower", "drop") and factor and factor > 1.0 and not re.search(r"(?i)\bby\s+\d+(?:\.\d+)?\s*%", sentence):
            factor = 1.0 / factor
        if verb == "divide" and factor:
            factor = 1.0 / factor
        if verb in ("increase", "raise") and factor and factor < 1.0:
            factor = 1.0 / factor
    # Turkish phrases.
    if factor is None and re.search(r"(?i)(?:amplit[uü]d|genlik|giri[şs]|sinyal).*?(?:azalt|d[uü][şs][uü]r|indir|art[ıi]r|[çc][ıi]kar)", folded):
        tr_verb = "decrease" if re.search(r"(?:azalt|d[uü][şs][uü]r|indir)", folded) else "increase"
        word_factor = re.search(
            r"(?i)(\d+(?:\.\d+)?|iki|[uü][çc]|d[oö]rt|be[şs]|alt[ıi]|yedi|sekiz|dokuz|on|yar[ıi]|bir)\s*kat",
            sentence,
        )
        if word_factor:
            raw_factor = word_factor.group(1).lower()
            mapping = {
                "iki": 2.0, "üç": 3.0, "uc": 3.0, "dört": 4.0, "dort": 4.0, "beş": 5.0,
                "bes": 5.0, "altı": 6.0, "alti": 6.0, "yedi": 7.0, "sekiz": 8.0,
                "dokuz": 9.0, "on": 10.0, "yarı": 0.5, "yari": 0.5, "bir": 1.0,
            }
            factor = mapping.get(raw_factor) or (float(raw_factor) if re.fullmatch(r"\d+(?:\.\d+)?", raw_factor) else None)
            verb = tr_verb
        elif re.search(r"(?i)yar[ıi]ya\s*(?:indir|d[uü][şs][uü]r)", sentence):
            factor = 0.5
            verb = "decrease"
        elif re.search(r"(?i)onda\s+bir(?:ine)?\s*(?:indir|d[uü][şs][uü]r|azalt)", sentence):
            factor = 0.1
            verb = "decrease"
        elif re.search(r"(?i)y[uü]zde\s+bir(?:ine)?\s*(?:indir|d[uü][şs][uü]r|azalt)", sentence):
            factor = 0.01
            verb = "decrease"
        pct = re.search(r"(?i)%\s*(\d+(?:\.\d+)?)", sentence)
        if pct:
            percent = float(pct.group(1)) / 100.0
            factor = 1.0 - percent if tr_verb == "decrease" else 1.0 + percent
            verb = tr_verb
    if factor is None:
        if re.search(r"(?i)\bhalve\b", sentence) and re.search(r"(?i)\b(?:amplitude|input|signal|vin)\b", sentence):
            factor, verb = 0.5, "halve"
        elif re.search(r"(?i)\bdouble\b", sentence) and re.search(r"(?i)\b(?:amplitude|input|signal|vin)\b", sentence):
            factor, verb = 2.0, "double"
    # Explicit from X to Y amplitude range in the same sentence.
    values = list(re.finditer(_VOLTAGE_RE, sentence))
    if values and re.search(r"(?i)\bfrom\b.*\bto\b", sentence) and len(values) >= 2:
        parsed = []
        for vm in values:
            scale = (vm.group("scale") or "").strip()
            if not scale:
                continue
            val = _to_float(vm.group("num")) * _VOLT_SCALE.get(scale.lower(), 1.0)
            if vm.group("sign") == "-":
                val = -abs(val)
            parsed.append(val)
        amplitude_instruction = bool(
            re.search(
                r"(?i)\b(?:reduce|decrease|lower|drop|increase|raise|multiply|divide|"
                r"scale|halve|double|change|set|adjust|vary|sweep|azalt|art[ıi]r|"
                r"d[uü][şs][uü]r|de[ğg]i[şs]tir|ayarla)\b",
                sentence,
            )
            and re.search(
                r"(?i)\b(?:amplitude|genlik|input|signal|giri[şs]|vin|v_in)\b",
                sentence,
            )
        )
        if (
            amplitude_instruction
            and len(parsed) >= 2
            and parsed[0] != 0
            and not math.isclose(parsed[0], parsed[-1], rel_tol=1e-12, abs_tol=1e-15)
        ):
            explicit_from_to = {"from": parsed[0], "to": parsed[-1], "factor": parsed[-1] / parsed[0]}
            if factor is None:
                factor = explicit_from_to["factor"]
                verb = "change"
    if factor is None:
        return None
    return {
        "field": "input_amplitude",
        "operation": "multiply",
        "factor": round(float(factor), 9),
        "verb": verb or "change",
        "from_to": explicit_from_to,
        "text": sentence.strip(),
    }


def _apply_relative_to_previous(record, relative, previous):
    record["relative_change"] = {
        "field": relative["field"],
        "operation": relative["operation"],
        "factor": relative["factor"],
        "verb": relative.get("verb"),
    }
    if relative.get("from_to"):
        record["relative_change"]["from_to"] = relative["from_to"]
    record["explicit_fields"].append("relative_change")
    if not previous:
        record["ambiguity_reasons"].append("relative_change_without_previous_amplitude")
        record["requires_instructor_confirmation"] = True
        return record
    amplitude_fields = (
        "peak_voltage_v",
        "vpp_v",
        "rms_voltage_v",
        "unqualified_voltage_v",
    )
    has_amplitude = any(previous.get(field) is not None for field in amplitude_fields)
    # Carry non-amplitude context so the resulting setting snapshot is coherent.
    for field in (
        "waveform",
        "frequency_hz",
        "frequency_change",
        "frequency_range_hz",
        "frequency_sweep_hz",
        "dc_offset_v",
        "duty_cycle_percent",
        "phase_deg",
        "positive_supply_v",
        "negative_supply_v",
        "supply_type",
        "source_resistance_ohm",
        "source_resistance",
        "source_high_impedance",
        "load_resistance_ohm",
        "load_resistance",
    ):
        if previous.get(field) is not None and record.get(field) is None:
            record[field] = previous[field]
            record["inherited_fields"].append(field)
    if not has_amplitude:
        record["ambiguity_reasons"].append("relative_change_without_previous_amplitude")
        record["requires_instructor_confirmation"] = True
        return record
    factor = relative["factor"]
    scaled = []
    for field in amplitude_fields:
        if previous.get(field) is None:
            continue
        record[field] = round(previous[field] * factor, 9)
        scaled.append(field)
    record["derived_fields"] = list(scaled)
    # If the previous record had derived voltage fields, keep all three consistent.
    if previous.get("waveform") in ("sine", "square", "triangle") and any(
        previous.get(field) is not None for field in ("peak_voltage_v", "vpp_v", "rms_voltage_v")
    ):
        for field in ("peak_voltage_v", "vpp_v", "rms_voltage_v"):
            if previous.get(field) is not None:
                record[field] = round(previous[field] * factor, 9)
            elif record.get(field) is not None and field not in record["derived_fields"]:
                record["derived_fields"].append(field)
    record["conversion"] = {
        "relative_scale_applied": factor,
        "previous_source_text": previous.get("source_text"),
        "previous_source_page": previous.get("source_page"),
    }
    record["ambiguity_reasons"] = list(
        dict.fromkeys(record["ambiguity_reasons"] + list(previous.get("ambiguity_reasons") or []))
    )
    record["requires_instructor_confirmation"] = bool(
        record.get("requires_instructor_confirmation")
        or previous.get("requires_instructor_confirmation")
        and any(reason.startswith("waveform_unknown") for reason in previous.get("ambiguity_reasons") or [])
    )
    return record


def _parse_frequency_settings(text, record, used_spans):
    matches = []
    for match in _FREQ_RE.finditer(text):
        value = round(_to_float(match.group(1)) * _FREQ_SCALE[match.group(2).lower()], 6)
        span = (match.start(), match.end())
        clause, c_start, c_end = _clause_for_span(text, span[0], span[1])
        local = text[max(c_start, span[0] - 40) : min(c_end, span[1] + 40)]
        # Skip measurement/cutoff/response conditions unless the clause is an
        # explicit signal generator setting.
        if _has_output_or_measurement_context(clause):
            explicit_setting = bool(
                re.search(
                    r"(?i)\b(?:input|apply|applied|generator|source|signal|drive|feed|"
                    r"change|set|adjust|configure|tune|sweep|vary|frequency\s+to|"
                    r"giriş|giris|uygula|jeneratör|ayarla|değiştir|degistir)\b",
                    clause,
                )
            )
            if not explicit_setting or re.search(
                r"(?i)\b(?:cutoff|corner|bandwidth|response|gain|phase|output|measured|"
                r"expected|plot|capture|determine|calculate|compare|kesim|bant|kazanç|"
                r"çıkış|ölçülen|beklenen|hesapla)\b",
                local,
            ) and not re.search(r"(?i)\b(?:input|apply|applied|generator|source|drive)\b", local):
                continue
        if re.search(
            r"(?i)\b(?:cutoff|corner|bandwidth|resonant|-3\s*dB|kesim|bant)\b",
            local,
        ) and not re.search(
            r"(?i)\b(?:input|apply|generator|source|signal)\b", local
        ):
            continue
        if re.search(
            r"(?i)\b(?:wall\s+outlet|mains|transformer|stepped\s+(?:up|down)|"
            r"utility|power\s+line|line\s+frequency|bridge)\b",
            local,
        ) and not re.search(
            r"(?i)\b(?:function\s+generator|signal\s+generator|oscillator|"
            r"generator\s+output|input\s+signal|apply)\b",
            local,
        ):
            continue
        if re.search(
            r"(?i)\b(?:frequency\s+response|frequency\s+sweep|bode|plots?|graphs?|"
            r"transient|found|measured|response)\b",
            local,
        ) and not re.search(
            r"(?i)\b(?:change|set|adjust|tune|switch|increase|decrease|reduce|raise|lower)"
            r"\s+(?:the\s+)?(?:input\s+|generator\s+|signal\s+)?frequency\b|"
            r"frequency\s*(?:to|from|=|is\s+set)\b",
            local,
        ):
            continue
        delta_match = re.search(r"(?i)\b(?:change|increase|decrease|reduce|raise|lower)\b", local)
        if re.search(r"(?i)\b(?:from|to)\b", local) and re.search(
            r"(?i)\b(?:change|set|adjust|sweep|vary|increase|decrease|reduce|raise|lower)\b",
            local,
        ):
            pass
        del delta_match
        matches.append((value, span, match.group(0), local))
    if not matches:
        return
    # Detect update "from A to B".
    from_to = re.search(
        r"(?i)\bfrom\s+[\d.,]+\s*(?:GHz|MHz|kHz|Hz)\s+to\s+[\d.,]+\s*(?:GHz|MHz|kHz|Hz)",
        text,
    )
    values = []
    for value, span, raw, local in matches:
        if not any(math.isclose(value, existing, rel_tol=1e-12, abs_tol=1e-15) for existing in values):
            values.append(value)
        used_spans.append(span)
    if len(values) == 1:
        record["frequency_hz"] = values[0]
        record["explicit_fields"].append("frequency_hz")
    elif from_to and len(values) >= 2:
        record["frequency_hz"] = values[-1]
        record["frequency_change"] = {"from": values[0], "to": values[-1]}
        record["explicit_fields"].append("frequency_hz")
    elif re.search(r"(?i)\b(?:sweep|range|repeat|vary|multiple)\b", text) or len(values) > 2:
        record["frequency_sweep_hz"] = values
        record["frequency_range_hz"] = [min(values), max(values)]
        record["explicit_fields"].append("frequency_sweep_hz")
    else:
        record["conflicts"]["frequency_hz"] = values
        record["ambiguity_reasons"].append("conflicting_frequency_values")


def _parse_signal_sentence(text, page=1, previous=None, scope=None):
    raw = _clean_text(text)
    record = _empty_signal_record(page)
    record["source_text"] = raw
    if not raw:
        return None
    if scope is None:
        scope = scope_engine.analyze_instruction_scope(raw, page=page)
    auto_clauses = scope.get("auto_applicable_clauses") or []
    if not auto_clauses:
        # Prohibitions, conditionals, hypothetical examples, optional actions,
        # warnings, historical observations and restrictions are not active
        # signal-generator settings.
        return None
    action_text = (scope.get("operative_text") or "").strip()
    if not action_text:
        return None
    relative = _parse_initial_amplitude_factor(action_text)
    if not _signal_setting_sentence(action_text) and not relative:
        return None
    used_spans = []
    # Parse supplies/offsets/resistances before amplitude voltages so their
    # number spans are excluded from signal amplitude matching.
    _parse_supply_settings(action_text, record, used_spans)
    _parse_resistance_settings(action_text, record, used_spans)
    _parse_voltage_settings(action_text, record, used_spans)
    _parse_frequency_settings(action_text, record, used_spans)
    _convert_voltage_record(record)
    # Apply relative amplitude change, if any.
    if relative:
        if not any(
            record.get(field) is not None
            for field in ("peak_voltage_v", "vpp_v", "rms_voltage_v", "unqualified_voltage_v")
        ):
            record = _apply_relative_to_previous(record, relative, previous)
        else:
            record["relative_change"] = {
                "field": relative["field"],
                "operation": relative["operation"],
                "factor": relative["factor"],
                "verb": relative.get("verb"),
            }
            record["explicit_fields"].append("relative_change")
            if relative.get("from_to"):
                record["relative_change"]["from_to"] = relative["from_to"]
    # If no meaningful field was found, do not emit a record.
    meaningful = [
        field
        for field in (
            "waveform", "frequency_hz", "frequency_change", "frequency_sweep_hz",
            "peak_voltage_v", "vpp_v", "rms_voltage_v", "unqualified_voltage_v",
            "dc_offset_v", "duty_cycle_percent", "phase_deg", "positive_supply_v",
            "negative_supply_v", "source_resistance_ohm", "source_high_impedance",
            "load_resistance_ohm", "relative_change",
        )
        if record.get(field) not in (None, [], {})
    ]
    if not meaningful:
        return None
    record["ambiguity_reasons"] = list(dict.fromkeys(record["ambiguity_reasons"]))
    ambiguity = "; ".join(record["ambiguity_reasons"]) if record["ambiguity_reasons"] else None
    requires = bool(
        record["requires_instructor_confirmation"]
        or record["conflicts"]
        or "waveform_unknown_no_crest_factor_conversion" in record["ambiguity_reasons"]
        or "relative_change_without_previous_amplitude" in record["ambiguity_reasons"]
        or "voltage_qualifier_peak_vpp_rms_unspecified" in record["ambiguity_reasons"]
    )
    record["requires_instructor_confirmation"] = requires
    record["scope_kind"] = scope.get("scope_kind")
    record["scope_kinds"] = list(scope.get("scope_kinds") or [])
    record["operative"] = True
    record["auto_applicable"] = True
    record["preserved_targets"] = list(scope.get("preserved_targets") or [])
    record["negated_targets"] = list(scope.get("negated_targets") or [])
    record["restrictions"] = list(scope.get("restrictions") or [])
    record["scope_conditions"] = list(scope.get("conditions") or [])
    record["scope_warnings"] = list(scope.get("warnings") or [])
    evidence_type = "relative_change" if relative and "relative_change" in record["explicit_fields"] else "explicit_instruction"
    conflicts_present = bool(record.get("conflicts"))
    explicit_confidence = 0.95 if record.get("explicit_fields") else None
    derived_confidence = 0.9 if record.get("derived_fields") else None
    ambiguous_confidence = 0.6 if requires and not conflicts_present else None
    conflicting_confidence = 0.4 if conflicts_present else None
    if conflicts_present:
        confidence = 0.4
    elif record.get("derived_fields"):
        confidence = 0.9 if not requires else 0.6
    else:
        confidence = 0.95 if not requires else 0.6
    record["confidence_profile"] = dc.make_confidence_profile(
        explicit=explicit_confidence,
        derived=derived_confidence,
        ambiguous=ambiguous_confidence,
        conflicting=conflicting_confidence,
        overall=confidence,
        method="signal_settings",
    )
    figure_ref = None
    refs = dc.find_figure_refs(raw)
    if len(refs) == 1:
        figure_ref = refs[0]["ref"]
        record["figure_ref"] = figure_ref
    _record_evidence(
        record,
        page,
        raw,
        evidence_type,
        confidence,
        ambiguity,
        requires,
    )
    return record


def _extract_from_units(units, *, start_page=None):
    settings = []
    state = {
        "waveform": None,
        "frequency_hz": None,
        "frequency_change": None,
        "frequency_range_hz": None,
        "frequency_sweep_hz": None,
        "peak_voltage_v": None,
        "vpp_v": None,
        "rms_voltage_v": None,
        "unqualified_voltage_v": None,
        "dc_offset_v": None,
        "duty_cycle_percent": None,
        "phase_deg": None,
        "positive_supply_v": None,
        "negative_supply_v": None,
        "supply_type": None,
        "source_resistance_ohm": None,
        "source_resistance": None,
        "source_high_impedance": None,
        "load_resistance_ohm": None,
        "load_resistance": None,
        "source_text": None,
        "source_page": None,
        "ambiguity_reasons": [],
        "requires_instructor_confirmation": False,
    }
    for unit in units:
        page = int(start_page if start_page is not None else unit.get("page", 1))
        text = unit.get("text", "")
        scope = scope_engine.analyze_instruction_scope(text, page=page)
        action_text = (scope.get("operative_text") or "").strip()
        relative_only = bool(action_text and _parse_initial_amplitude_factor(action_text))
        record = _parse_signal_sentence(
            text,
            page=page,
            previous=state if relative_only else None,
            scope=scope,
        )
        if record is None:
            continue
        settings.append(record)
        # Update running state for relative instructions and future merges.
        for key in state:
            if key in ("source_text", "source_page", "ambiguity_reasons", "requires_instructor_confirmation"):
                continue
            if record.get(key) not in (None, [], {}):
                state[key] = record[key]
        state["source_text"] = record.get("source_text")
        state["source_page"] = record.get("source_page")
        state["ambiguity_reasons"] = list(record.get("ambiguity_reasons") or [])
        state["requires_instructor_confirmation"] = bool(record.get("requires_instructor_confirmation"))
    return settings


def extract_signal_settings(source, *, page=None):
    """Extract signal-generator settings from PDF bytes, pages, or text."""
    pages = dc.normalize_pages(source)
    units, _headings, _tables, _lines = dc.extract_units(pages)
    if isinstance(source, str) and page is not None:
        for unit in units:
            unit["page"] = int(page)
    return _extract_from_units(units, start_page=page)


def extract_signal_settings_from_text(text, *, page=1):
    """Convenience wrapper for a single instruction string or paragraph."""
    units, _headings, _tables, _lines = dc.extract_units([str(text or "")])
    for unit in units:
        unit["page"] = int(page)
    return _extract_from_units(units, start_page=int(page))


def merge_signal_settings(records):
    """Merge a sequence of setting events into one latest-known settings dict."""
    merged = {field: None for field in SIGNAL_FIELDS}
    merged.update(
        {
            "frequency_change": None,
            "frequency_range_hz": None,
            "frequency_sweep_hz": None,
            "unqualified_voltage_v": None,
            "supply_type": None,
            "source_resistance": None,
            "load_resistance": None,
            "source_text": None,
            "source_page": None,
            "evidence": [],
        }
    )
    for record in records or []:
        if not isinstance(record, dict):
            continue
        for key in list(merged):
            if key in ("evidence",):
                continue
            value = record.get(key)
            if value not in (None, [], {}):
                merged[key] = value
        if record.get("evidence"):
            merged["evidence"] = list(merged["evidence"]) + list(record["evidence"])
        if record.get("source_text"):
            merged["source_text"] = record["source_text"]
        if record.get("source_page") is not None:
            merged["source_page"] = record["source_page"]
    dc.ensure_evidence_fields(merged, merged.get("evidence") or [])
    return merged


# ---------------------------------------------------------------------------
# Experiment variant extraction (base circuit + variants)
# ---------------------------------------------------------------------------

_CONDITION_METADATA_KEYS = {
    "source_page",
    "source_text",
    "figure_ref",
    "evidence_type",
    "confidence",
    "ambiguity_reason",
    "requires_instructor_confirmation",
    "evidence",
    "explicit_fields",
    "derived_fields",
    "inherited_fields",
    "conversion",
    "ambiguity_reasons",
    "conflicts",
    "relative_change",
}
_AMPLITUDE_KEYS = {
    "peak_voltage_v",
    "vpp_v",
    "rms_voltage_v",
    "unqualified_voltage_v",
}
_VARIANT_TRIGGER_RE = re.compile(
    r"(?i)\b(?:replace|change|swap|update|set|remove|delete|omit|disconnect|open(?:\s+circuit)?|"
    r"short(?:\s+circuit)?|connect|repeat|again|measure|record|observe|test|evaluate|vary|"
    r"sweep|adjust|tune|increase|reduce|decrease|raise|lower|halve|double|instead|"
    r"from\b.{0,40}\bto|with\s+(?:a\s+|an\s+)?\d|using\s+(?:a\s+)?\d|at\s+\d|"
    r"is\s+now|becomes?|are\s+now|will\s+be|should\s+be|now\s+uses?|"
    r"kullan\w*|de[ğg]i[şs]tir\w*|ayarla\w*|kald[ıi]r\w*|[çc][ıi]kar\w*|"
    r"k[ıi]sa\s+devre|ay[ıi]r\w*|tekrarla\w*|[oö]l[çc]\w*|kaydet\w*|"
    r"g[oö]zlem\w*|art[ıi]r\w*|azalt\w*|d[uü][şs][uü]r\w*|yerine)"
)


def json_safe_key(value):
    """Return a deterministic hashable representation for nested JSON values."""
    if isinstance(value, dict):
        return tuple(sorted((str(k), json_safe_key(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(json_safe_key(v) for v in value)
    if isinstance(value, set):
        return tuple(sorted(json_safe_key(v) for v in value))
    return value


def _signal_events_for_units(units, *, start_page=None):
    """Return (unit, signal_record) pairs with the same stateful relative logic."""
    events = []
    state = {
        "waveform": None,
        "frequency_hz": None,
        "frequency_change": None,
        "frequency_range_hz": None,
        "frequency_sweep_hz": None,
        "peak_voltage_v": None,
        "vpp_v": None,
        "rms_voltage_v": None,
        "unqualified_voltage_v": None,
        "dc_offset_v": None,
        "duty_cycle_percent": None,
        "phase_deg": None,
        "positive_supply_v": None,
        "negative_supply_v": None,
        "supply_type": None,
        "source_resistance_ohm": None,
        "source_resistance": None,
        "source_high_impedance": None,
        "load_resistance_ohm": None,
        "load_resistance": None,
        "source_text": None,
        "source_page": None,
        "ambiguity_reasons": [],
        "requires_instructor_confirmation": False,
    }
    for unit in units:
        page = int(start_page if start_page is not None else unit.get("page", 1))
        text = unit.get("text", "")
        relative_only = bool(_parse_initial_amplitude_factor(text))
        record = _parse_signal_sentence(text, page=page, previous=state if relative_only else None)
        if record is None:
            continue
        events.append((unit, record))
        for key in state:
            if key in (
                "source_text",
                "source_page",
                "ambiguity_reasons",
                "requires_instructor_confirmation",
            ):
                continue
            if record.get(key) not in (None, [], {}):
                state[key] = record[key]
        state["source_text"] = record.get("source_text")
        state["source_page"] = record.get("source_page")
        state["ambiguity_reasons"] = list(record.get("ambiguity_reasons") or [])
        state["requires_instructor_confirmation"] = bool(
            record.get("requires_instructor_confirmation")
        )
    return events


def _circuit_lookup_key(circuit):
    return (
        circuit.get("key")
        or circuit.get("id")
        or circuit.get("figure_ref")
        or f"circuit:{circuit.get('page')}"
    )


def _variant_anchor_circuit(unit, circuits):
    """Return the circuit explicitly anchored by a construction/procedure line."""
    text = unit.get("text", "")
    refs = unit.get("figure_refs") or dc.find_figure_refs(text)
    if len(refs) != 1:
        return None
    if not re.search(
        r"(?i)\b(?:construct|build|assemble|connect|wire|breadboard|shown\s+in|"
        r"for\s+the\s+.{0,40}(?:amplifier|circuit|configuration|stage)|"
        r"refer\s+to|setup\s+the|set\s+up\s+the)\b",
        text,
    ):
        return None
    matches = dc._resolve_figure_ref_circuits(
        refs, circuits, unit.get("section_id"), unit.get("experiment")
    )
    if len(matches) == 1:
        return matches[0]
    return None


def _active_circuit_map(units, circuits):
    """Track the active base circuit through figure definitions and anchors."""
    ordered = sorted(circuits, key=lambda c: int(c.get("order", 0) or 0))
    active = None
    previous_definition = None
    mapping = {}
    for unit in units:
        order = int(unit.get("order", 0) or 0)
        latest = None
        for circuit in ordered:
            if int(circuit.get("order", 0) or 0) <= order:
                latest = circuit
        if latest is not None and latest is not previous_definition:
            previous_definition = latest
            active = latest
        anchor = _variant_anchor_circuit(unit, circuits)
        if anchor is not None:
            active = anchor
        mapping[id(unit)] = active
    return mapping


def _resolve_variant_base_circuits(unit, circuits, active_circuit=None):
    text = unit.get("text", "")
    refs = unit.get("figure_refs") or dc.find_figure_refs(text)
    if refs:
        matches = dc._resolve_figure_ref_circuits(
            refs, circuits, unit.get("section_id"), unit.get("experiment")
        )
        if len(matches) == 1:
            return matches, "explicit_reference", None
        if len(matches) > 1:
            target_matches = list(
                re.finditer(
                    r"(?i)\b(?:for|in|to|on|için|icin)\s+(?:the\s+)?"
                    r"(?:Figure|Fig\.?|Şekil|Şek\.?)\s*(\d+[A-Za-z]?)",
                    text,
                )
            )
            # "Compared to Figure 1, replace ... in Figure 2": the final
            # directive phrase identifies the target circuit.
            if target_matches:
                target_ref = dc.canonical_figure_ref(target_matches[-1].group(1))
                narrowed = [c for c in matches if c.get("figure_ref") == target_ref]
                if len(narrowed) == 1:
                    return narrowed, "explicit_reference", None
            return matches, "ambiguous_reference", "ambiguous_variant_figure_reference"
        return [], "unresolved_reference", "referenced_circuit_not_found"
    if active_circuit is not None:
        return [active_circuit], "active_circuit_context", None
    unit_order = int(unit.get("order", 0))
    prior = [c for c in circuits if int(c.get("order", 0)) <= unit_order]
    exp = unit.get("experiment") if isinstance(unit.get("experiment"), dict) else None
    if prior:
        active = max(prior, key=lambda c: int(c.get("order", 0)))
        active_exp = (
            active.get("experiment") if isinstance(active.get("experiment"), dict) else None
        )
        if exp and active_exp and exp.get("key") != active_exp.get("key"):
            same_exp = [
                c
                for c in circuits
                if isinstance(c.get("experiment"), dict)
                and c["experiment"].get("key") == exp.get("key")
                and int(c.get("order", 0)) <= unit_order
            ]
            if same_exp:
                active = max(same_exp, key=lambda c: int(c.get("order", 0)))
            else:
                upcoming = [
                    c
                    for c in circuits
                    if isinstance(c.get("experiment"), dict)
                    and c["experiment"].get("key") == exp.get("key")
                    and int(c.get("order", 0)) > unit_order
                ]
                if upcoming:
                    return (
                        [min(upcoming, key=lambda c: int(c.get("order", 0)))],
                        "section_context",
                        None,
                    )
                return [], "unresolved_reference", "no_circuit_in_current_experiment"
        return [active], "active_circuit_context", None
    upcoming = [c for c in circuits if int(c.get("order", 0)) > unit_order]
    if exp:
        same = [
            c
            for c in upcoming
            if isinstance(c.get("experiment"), dict)
            and c["experiment"].get("key") == exp.get("key")
        ]
        if len(same) == 1:
            return same, "upcoming_circuit_context", None
    if upcoming and len(circuits) == 1:
        return [upcoming[0]], "upcoming_circuit_context", None
    if not circuits:
        return [], "unresolved_reference", "no_base_circuit"
    return [], "unresolved_reference", "base_circuit_not_identified"


def _base_component_names(circuit, extra_names=None):
    circuit = circuit or {}
    names = set()
    for source in (
        circuit.get("component_values") or {},
        circuit.get("component_assignments") or {},
        circuit.get("component_designators") or [],
    ):
        if isinstance(source, dict):
            names.update(str(k) for k in source)
        elif isinstance(source, (list, tuple, set)):
            names.update(str(k) for k in source)
    for name in extra_names or []:
        names.add(str(name))
    return sorted(name for name in names if str(name).strip())


def _variant_condition_actions(text, record, base_conditions):
    """Parse variant condition changes (frequency/load/amplitude/clipping)."""
    sentence = str(text or "")
    actions = []
    conflicts = {}
    freq_matches = []
    for match in _FREQ_RE.finditer(sentence):
        freq_matches.append(
            (
                round(_to_float(match.group(1)) * _FREQ_SCALE[match.group(2).lower()], 6),
                match.group(0),
                match.start(),
            )
        )
    freq_word = bool(re.search(r"(?i)\b(?:frequency|frekans\w*)\b", sentence))
    change_verb = bool(
        _VARIANT_TRIGGER_RE.search(sentence)
        and re.search(
            r"(?i)(?:\b(?:change|set|adjust|tune|switch|increase|decrease|reduce|raise|lower|"
            r"sweep|vary|repeat|now)\b|from\b.{0,30}\bto|de[ğg]i[şs]tir\w*|ayarla\w*|"
            r"art[ıi]r\w*|azalt\w*|d[uü][şs][uü]r\w*)",
            sentence,
        )
    )
    freq_change_phrase = bool(
        re.search(
            r"(?i)(?:\b(?:change|set|adjust|tune|switch|increase|decrease|reduce|raise|lower|"
            r"repeat|vary|sweep)\s+(?:the\s+)?(?:input\s+|generator\s+|signal\s+)?frequency\b|"
            r"frequency\s*(?:is\s+)?(?:changed|set|adjusted|tuned|increased|decreased|"
            r"reduced|raised|lowered|now|to|from|=)|"
            r"(?:de[ğg]i[şs]tir\w*|ayarla\w*|art[ıi]r\w*|azalt\w*|d[uü][şs][uü]r\w*)"
            r".*?frekans\w*|frekans\w*.*?(?:de[ğg]i[şs]tir\w*|ayarla\w*|"
            r"art[ıi]r\w*|azalt\w*|d[uü][şs][uü]r\w*))",
            sentence,
        )
    )
    if (
        freq_matches
        and freq_word
        and change_verb
        and freq_change_phrase
    ):
        values = []
        for value, _raw, _pos in freq_matches:
            if not any(
                math.isclose(value, existing, rel_tol=1e-12, abs_tol=1e-15)
                for existing in values
            ):
                values.append(value)
        sweep_cue = bool(
            re.search(r"(?i)\b(?:repeat|sweep|vary|multiple|several)\b", sentence)
        )
        if len(freq_matches) >= 2 and freq_change_phrase and not sweep_cue:
            frm = freq_matches[0][0]
            to = freq_matches[-1][0]
            actions.append(
                {
                    "type": "set_condition",
                    "condition": "frequency_hz",
                    "from": frm,
                    "to": to,
                    "value": to,
                    "phrase": sentence.strip(),
                }
            )
            actions.append(
                {
                    "type": "condition_change",
                    "condition": "frequency_hz",
                    "from": frm,
                    "to": to,
                    "value": to,
                    "phrase": sentence.strip(),
                }
            )
        elif len(values) == 1:
            value = values[0]
            frm = None
            if isinstance(base_conditions, dict) and base_conditions.get("frequency_hz") is not None:
                frm = base_conditions.get("frequency_hz")
            actions.append(
                {
                    "type": "set_condition",
                    "condition": "frequency_hz",
                    "from": frm,
                    "to": value,
                    "value": value,
                    "phrase": sentence.strip(),
                }
            )
            actions.append(
                {
                    "type": "condition_change",
                    "condition": "frequency_hz",
                    "from": frm,
                    "to": value,
                    "value": value,
                    "phrase": sentence.strip(),
                }
            )
        elif len(values) > 1:
            actions.append(
                {
                    "type": "set_condition_sweep",
                    "condition": "frequency_hz",
                    "values": values,
                    "phrase": sentence.strip(),
                }
            )
    elif (
        len(freq_matches) > 1
        and freq_change_phrase
        and re.search(r"(?i)\b(?:repeat|sweep|vary)\b", sentence)
        and not re.search(r"(?i)\b(?:frequency\s+response|response|plot|graph)\b", sentence)
    ):
        actions.append(
            {
                "type": "set_condition_sweep",
                "condition": "frequency_hz",
                "values": [item[0] for item in freq_matches],
                "phrase": sentence.strip(),
            }
        )
    if record.get("load_resistance_ohm") is not None and _VARIANT_TRIGGER_RE.search(sentence):
        value = record["load_resistance_ohm"]
        frm = (
            base_conditions.get("load_resistance_ohm")
            if isinstance(base_conditions, dict)
            else None
        )
        actions.append(
            {
                "type": "set_condition",
                "condition": "load_resistance_ohm",
                "from": frm,
                "to": value,
                "value": value,
                "canonical": record.get("load_resistance"),
                "phrase": sentence.strip(),
            }
        )
        actions.append(
            {
                "type": "condition_change",
                "condition": "load_resistance_ohm",
                "from": frm,
                "to": value,
                "value": value,
                "canonical": record.get("load_resistance"),
                "phrase": sentence.strip(),
            }
        )
    relative = _parse_initial_amplitude_factor(sentence)
    if relative:
        actions.append(
            {
                "type": "relative_change",
                "condition": "input_amplitude",
                "operation": "multiply",
                "factor": relative["factor"],
                "from_to": relative.get("from_to"),
                "phrase": sentence.strip(),
            }
        )
        actions.append(
            {
                "type": "condition_change",
                "condition": "input_amplitude",
                "operation": "multiply",
                "factor": relative["factor"],
                "from_to": relative.get("from_to"),
                "phrase": sentence.strip(),
            }
        )
    if re.search(
        r"(?i)\b(?:increase|raise|sweep|vary|adjust)\b.*?\b(?:vin|v_in|input|amplitude|signal|"
        r"giri[şs]|genlik)\b.*?\b(?:until|till|to)\b.*?\b(?:clip|clipping|distort|saturat|k[ıi]rp|kesim)",
        sentence,
    ) or re.search(r"(?i)\bkesim\b.*?\b(?:kadar|olana)\b", sentence):
        actions.append(
            {
                "type": "increase_until",
                "condition": "input_amplitude",
                "direction": "increase",
                "stop_condition": "clipping",
                "phrase": sentence.strip(),
            }
        )
        actions.append(
            {
                "type": "condition_change",
                "condition": "input_amplitude",
                "direction": "increase",
                "stop_condition": "clipping",
                "phrase": sentence.strip(),
            }
        )
    return actions, conflicts


def _unspecified_change_action(sentence, component_names=None):
    """Recognize a replace/change instruction without a numeric value."""
    text = str(sentence or "")
    match = re.search(
        r"(?i)\b(?:replace|change|swap|update)\s+(?:the\s+)?([A-Za-z][A-Za-z0-9_]{1,10})\b",
        text,
    )
    token = match.group(1) if match else None
    if token and dc._is_designator_token(token):
        return {
            "type": "replace_component_unspecified",
            "component": token,
            "role": None,
            "value": None,
            "ambiguity_reason": "replacement_value_not_explicit",
            "phrase": text.strip(),
        }
    role_match = re.search(
        r"(?i)\b(?:replace|change|swap|update)\s+(?:the\s+)?([a-zçğıöşü ]{2,35}?"
        r"\b(?:capacitor|resistor|load|diode|transistor))\b",
        text,
    )
    if role_match:
        return {
            "type": "replace_component_unspecified",
            "component": None,
            "role": role_match.group(1).strip(),
            "value": None,
            "ambiguity_reason": "replacement_value_not_explicit",
            "phrase": text.strip(),
        }
    return None


def _unit_is_variant_like(sentence, record, component_names=None):
    if dc.parse_component_changes(sentence):
        return True
    if dc._parse_component_actions(sentence, component_names or []):
        return True
    if _unspecified_change_action(sentence, component_names or []):
        return True
    actions, _ = _variant_condition_actions(sentence, record or {}, {})
    return bool(actions)


def _parse_variant_core(
    text,
    unit,
    circuit,
    base_values,
    base_conditions,
    component_names,
    *,
    parse_text=None,
    scope=None,
    extra_preserved=None,
    forced_scope=None,
    scope_clause=None,
):
    """Build one variant record from already-scoped action text."""
    sentence = str(text or "").strip()
    if not sentence:
        return []
    parse_sentence = str(parse_text if parse_text is not None else sentence).strip()
    if not parse_sentence:
        return []
    # Pure inheritance definitions belong to cross-page value resolution.
    if re.search(
        r"(?i)\b(?:same|identical|previous|component\s+values?|values?)\b.*?"
        r"(?:from|of|as)\b.*?(?:Figure|Fig\.?|Şekil|Şek\.?|previous|circuit)",
        sentence,
    ) and not re.search(r"(?i)\b(?:repeat|measure|record|test|then)\b", sentence):
        return []
    component_names = component_names or _base_component_names(circuit, base_values)
    base_values = dict(base_values or (circuit or {}).get("component_values") or {})
    base_conditions = dict(base_conditions or {})
    signal_record = _parse_signal_sentence(parse_sentence, page=unit.get("page", 1)) or {}
    actions = []
    component_overrides = {}
    component_removals = []
    preserved_constraints = list(extra_preserved or [])
    conflicts = {}
    explicit_preserve_re = re.compile(
        r"(?i)\b(?:without\s+changing|do\s+not\s+change|don't\s+change|keep|leave|retain|"
        r"preserve|unchanged)\s+([A-Za-z][A-Za-z0-9]{1,8})\b|"
        r"\b([A-Za-z][A-Za-z0-9]{1,8})\s+(?:unchanged|remains?\s+unchanged|"
        r"stays?\s+unchanged|is\s+not\s+changed|de[ğg]i[şs]meden|sabit\s+kal\w*)\b"
    )
    for match in explicit_preserve_re.finditer(parse_sentence):
        name = match.group(1) or match.group(2)
        if dc._is_designator_token(name):
            preserved_constraints.append(name)
    component_changes = dc.parse_component_changes(parse_sentence)
    if component_changes and not re.search(
        r"(?i)\b(?:replace|change|swap|update|set|use|now|becomes?|is\s+changed|"
        r"is\s+replaced|will\s+be|should\s+be|reduce|increase|decrease|raise|lower|"
        r"de[ğg]i[şs]tir\w*|ayarla\w*|kullan\w*|yap\w*|art[ıi]r\w*|azalt\w*|"
        r"d[uü][şş][uü]r\w*)\b",
        parse_sentence,
    ):
        component_changes = [
            change
            for change in component_changes
            if change.get("component") in base_values
            and re.fullmatch(
                r"(?i)\s*"
                + re.escape(str(change.get("component")))
                + r"\s*=\s*\S+\s*[.,;]?\s*",
                parse_sentence,
            )
        ]
    set_values = defaultdict(list)
    for change in component_changes:
        designator = change.get("component")
        value = change.get("value")
        if not designator or not value:
            continue
        set_values[designator.upper()].append(change)
    for _key, entries in set_values.items():
        values = list(dict.fromkeys(entry["value"] for entry in entries))
        designator = entries[0]["component"]
        if len(values) > 1:
            conflicts[designator] = values
            actions.append(
                {
                    "type": "conflicting_component_values",
                    "component": designator,
                    "candidates": values,
                    "value": None,
                    "phrase": sentence,
                }
            )
            continue
        value = values[0]
        old_value = entries[0].get("old_value")
        previous_value = base_values.get(designator)
        if old_value:
            previous_value = value_evidence.normalize_value(old_value, "R") or previous_value
        actions.append(
            {
                "type": "set_component_value",
                "component": designator,
                "value": value,
                "raw_value": entries[0].get("raw_value"),
                "previous_value": previous_value,
                "from": previous_value,
                "to": value,
                "phrase": entries[0].get("phrase") or sentence,
            }
        )
        component_overrides[designator] = value
    structural_actions = dc._parse_component_actions(parse_sentence, component_names)
    for action in structural_actions:
        action_type = action.get("type")
        if action_type == "short_component":
            designator = action.get("component")
            if designator:
                actions.append(
                    {
                        "type": "short_component",
                        "component": designator,
                        "value": "0",
                        "replacement": "0",
                        "previous_value": base_values.get(designator),
                        "from": base_values.get(designator),
                        "to": "0",
                        "phrase": action.get("phrase") or sentence,
                    }
                )
                component_overrides[designator] = "0"
            else:
                actions.append({**action, "type": "short_component", "value": None})
        elif action_type == "remove_component":
            designator = action.get("component")
            actions.append(
                {
                    "type": "remove_component",
                    "component": designator,
                    "role": action.get("role"),
                    "value": None,
                    "previous_value": base_values.get(designator) if designator else None,
                    "phrase": action.get("phrase") or sentence,
                }
            )
            if designator:
                component_removals.append(designator)
                component_overrides.pop(designator, None)
        elif action_type == "disconnect_load":
            designator = action.get("component")
            actions.append(
                {
                    "type": "disconnect_load",
                    "component": designator,
                    "role": action.get("role") or "load",
                    "value": None,
                    "previous_value": (
                        base_values.get(designator)
                        if designator
                        else base_conditions.get("load_resistance_ohm")
                    ),
                    "phrase": action.get("phrase") or sentence,
                }
            )
            if designator:
                component_removals.append(designator)
                component_overrides.pop(designator, None)
    condition_actions, _condition_conflicts = _variant_condition_actions(
        parse_sentence, signal_record, base_conditions
    )
    conditions = {}
    condition_changes = {}
    seen_action_keys = set()
    for action in condition_actions:
        if action.get("type") == "condition_change":
            continue
        key = (
            action.get("type"),
            action.get("condition"),
            action.get("value"),
            action.get("to"),
            tuple(action.get("values") or []),
        )
        if key in seen_action_keys:
            continue
        seen_action_keys.add(key)
        actions.append(action)
    for action in condition_actions:
        if action.get("type") != "condition_change":
            continue
        condition = action.get("condition")
        if condition == "frequency_hz":
            if (
                "frequency_hz" in condition_changes
                and condition_changes["frequency_hz"].get("to") != action.get("to")
            ):
                conflicts["frequency_hz"] = [
                    condition_changes["frequency_hz"].get("to"),
                    action.get("to"),
                ]
                continue
            condition_changes["frequency_hz"] = {
                "from": action.get("from"),
                "to": action.get("to"),
                "value": action.get("to"),
            }
            conditions["frequency_hz"] = action.get("to")
        elif condition == "load_resistance_ohm":
            value = action.get("to")
            if (
                "load_resistance_ohm" in condition_changes
                and condition_changes["load_resistance_ohm"].get("to") != value
            ):
                conflicts["load_resistance_ohm"] = [
                    condition_changes["load_resistance_ohm"].get("to"),
                    value,
                ]
                continue
            frm = action.get("from")
            load_components = [
                name
                for name in component_names
                if re.fullmatch(r"(?i)(?:R_?L|Rload|R_?load)", str(name))
            ]
            if frm is None and len(load_components) == 1:
                _, base_load_numeric = _parse_resistance_phrase(
                    base_values.get(load_components[0]) or ""
                )
                if base_load_numeric is not None:
                    frm = base_load_numeric
            condition_changes["load_resistance_ohm"] = {
                "from": frm,
                "to": value,
                "value": value,
                "canonical": action.get("canonical"),
            }
            for existing_action in actions:
                if (
                    existing_action.get("type") == "set_condition"
                    and existing_action.get("condition") == "load_resistance_ohm"
                ):
                    existing_action["from"] = frm
                    break
            conditions["load_resistance_ohm"] = value
            conditions["load_resistance"] = action.get("canonical")
            load_components = [
                name
                for name in component_names
                if re.fullmatch(r"(?i)(?:R_?L|Rload|R_?load)", str(name))
            ]
            if len(load_components) == 1:
                load_name = load_components[0]
                canonical = action.get("canonical") or value_evidence.normalize_value(
                    str(action.get("to")), "R"
                )
                if canonical:
                    component_overrides[load_name] = canonical
        elif condition == "input_amplitude":
            if action.get("operation") == "multiply":
                condition_changes["input_amplitude"] = {
                    "operation": "multiply",
                    "factor": action.get("factor"),
                    "from_to": action.get("from_to"),
                }
                conditions["input_amplitude_factor"] = action.get("factor")
                resolved = {}
                for field in (
                    "peak_voltage_v",
                    "vpp_v",
                    "rms_voltage_v",
                    "unqualified_voltage_v",
                ):
                    if base_conditions.get(field) is not None:
                        old = base_conditions[field]
                        new = round(float(old) * float(action.get("factor")), 9)
                        resolved[field] = {"from": old, "to": new}
                        conditions[field] = new
                if resolved:
                    condition_changes["input_amplitude"]["resolved_fields"] = resolved
            elif action.get("direction") == "increase":
                condition_changes["input_amplitude"] = {
                    "direction": "increase",
                    "stop_condition": action.get("stop_condition", "clipping"),
                }
                conditions["input_sweep"] = "increase_until_clipping"
    for action in condition_actions:
        if (
            action.get("type") == "set_condition_sweep"
            and action.get("condition") == "frequency_hz"
        ):
            values = action.get("values") or []
            condition_changes["frequency_hz"] = {
                "from": base_conditions.get("frequency_hz"),
                "to": values[-1] if values else None,
                "sweep": values,
                "value": values[-1] if values else None,
            }
            conditions["frequency_sweep_hz"] = values
    if (
        not conflicts
        and not any(
            action.get("type")
            in (
                "set_component_value",
                "short_component",
                "remove_component",
                "disconnect_load",
                "replace_component_unspecified",
            )
            for action in actions
        )
    ):
        unspecified = _unspecified_change_action(parse_sentence, component_names)
        if unspecified:
            actions.append(unspecified)
    unresolved_actions = [
        action
        for action in actions
        if action.get("type") == "replace_component_unspecified"
        or (
            action.get("type") in ("remove_component", "disconnect_load", "short_component")
            and not action.get("component")
        )
    ]
    changed_keys = set(condition_changes)
    affected_condition_fields = set()
    if "frequency_hz" in changed_keys:
        affected_condition_fields.update(
            {"frequency_hz", "frequency_change", "frequency_range_hz", "frequency_sweep_hz"}
        )
    if "load_resistance_ohm" in changed_keys:
        affected_condition_fields.update({"load_resistance_ohm", "load_resistance"})
    if "input_amplitude" in changed_keys:
        affected_condition_fields.update(_AMPLITUDE_KEYS)
    preserved_conditions = {}
    for key, value in base_conditions.items():
        if (
            key in _CONDITION_METADATA_KEYS
            or key in changed_keys
            or key in affected_condition_fields
            or value is None
        ):
            continue
        preserved_conditions[key] = value
    preserved_fields = sorted(
        key
        for key in set(SIGNAL_FIELDS)
        | {
            "unqualified_voltage_v",
            "frequency_change",
            "frequency_range_hz",
            "frequency_sweep_hz",
            "supply_type",
            "source_resistance",
            "load_resistance",
        }
        if key not in changed_keys and key not in affected_condition_fields
    )
    modified_components = set(component_overrides) | set(component_removals) | {
        action.get("component")
        for action in actions
        if action.get("component") and action.get("type") != "set_condition"
    }
    preserved_components = {
        name: value
        for name, value in base_values.items()
        if name not in modified_components
    }
    for name in preserved_constraints:
        if name in modified_components:
            conflicts[f"preserved_{name}"] = ["modified", "preserved"]
    if not actions:
        return []
    if unresolved_actions:
        status = "suggestion"
        requires = True
        if any(
            action.get("type") == "replace_component_unspecified"
            for action in unresolved_actions
        ):
            ambiguity = "replacement_value_not_explicit"
        else:
            ambiguity = "unresolved_component_role_or_designator"
    elif conflicts:
        status = "ambiguous"
        requires = True
        ambiguity = "conflicting_actions:" + ",".join(sorted(conflicts))
    else:
        status = "explicit"
        requires = False
        ambiguity = None
    auto_applicable = bool(
        status == "explicit"
        and not unresolved_actions
        and not conflicts
        and circuit is not None
        and all(
            action.get("type")
            in (
                "set_component_value",
                "short_component",
                "set_condition",
                "set_condition_sweep",
                "relative_change",
            )
            for action in actions
        )
        and not any(
            action.get("type") == "set_condition"
            and action.get("condition") == "load_resistance_ohm"
            and not action.get("to")
            for action in actions
        )
    )
    if (
        "input_amplitude" in condition_changes
        and condition_changes["input_amplitude"].get("operation") == "multiply"
    ):
        if not condition_changes["input_amplitude"].get("resolved_fields"):
            auto_applicable = False
            requires = True
            ambiguity = (
                "relative_amplitude_requires_base_setting" if not ambiguity else ambiguity
            )
            status = "suggestion"
    structural_only = bool(actions) and all(
        action.get("type") in ("remove_component", "disconnect_load") for action in actions
    )
    applies_to_simulation = bool(
        not structural_only
        and not conflicts
        and not unresolved_actions
        and all(
            action.get("type") not in ("increase_until", "remove_component", "disconnect_load")
            for action in actions
        )
    )
    if forced_scope == "conditional":
        status = "conditional"
        auto_applicable = False
        applies_to_simulation = False
        requires = True
        ambiguity = "conditional_instruction"
    elif forced_scope == "alternative":
        status = "alternative"
        auto_applicable = False
        applies_to_simulation = False
        requires = True
        ambiguity = "alternative_configuration"
    elif forced_scope == "student_selected":
        status = "suggestion"
        auto_applicable = False
        applies_to_simulation = False
        requires = True
        ambiguity = ambiguity or "student_selected_value"
    label_parts = []
    for name, value in component_overrides.items():
        label_parts.append(f"{name}={value}")
    for name in component_removals:
        label_parts.append(f"remove {name}")
    for action in actions:
        atype = action.get("type")
        if atype == "set_condition" and action.get("condition") == "frequency_hz":
            if action.get("from") is not None:
                label_parts.append(f"freq {action.get('from')}->{action.get('to')}")
            else:
                label_parts.append(f"freq={action.get('to')}")
        elif atype == "set_condition" and action.get("condition") == "load_resistance_ohm":
            label_parts.append(f"load={action.get('canonical') or action.get('to')}")
        elif atype == "relative_change":
            label_parts.append(f"amplitude*{action.get('factor')}")
        elif atype == "increase_until":
            label_parts.append("increase until clipping")
        elif atype == "remove_component":
            if action.get("component"):
                label_parts.append(f"remove {action.get('component')}")
            elif action.get("role"):
                label_parts.append(f"remove {action.get('role')}")
        elif atype == "disconnect_load":
            label_parts.append("disconnect load")
    label = "; ".join(dict.fromkeys(part for part in label_parts if part)) or sentence[:120]
    if status == "explicit" and not requires:
        confidence = 0.92
    elif status in ("suggestion", "explicit"):
        confidence = 0.6
    elif status in ("conditional", "alternative"):
        confidence = 0.55
    else:
        confidence = 0.42
    if status == "explicit":
        evidence_type = "explicit_variant_instruction"
    elif status == "conditional":
        evidence_type = "conditional_variant_instruction"
    elif status == "alternative":
        evidence_type = "alternative_variant_instruction"
    else:
        evidence_type = "ambiguous_variant_instruction"
    clause_info = scope_clause or {}
    conditional_flag = bool(
        forced_scope == "conditional" or clause_info.get("conditional")
    )
    alternative_flag = bool(
        forced_scope == "alternative" or clause_info.get("alternative")
    )
    explicit_confidence = 0.92 if status == "explicit" and not requires else None
    if status in ("suggestion", "conditional", "alternative") and not conflicts:
        explicit_confidence = 0.9 if actions else None
    ambiguous_confidence = (
        0.6
        if status in ("suggestion", "conditional", "alternative", "student_selected")
        or (requires and not conflicts)
        else None
    )
    conflicting_confidence = 0.42 if conflicts or status == "ambiguous" else None
    derived_confidence = (
        0.9
        if (condition_changes.get("input_amplitude") or {}).get("resolved_fields")
        else None
    )
    confidence_profile = dc.make_confidence_profile(
        explicit=explicit_confidence,
        derived=derived_confidence,
        ambiguous=ambiguous_confidence,
        conflicting=conflicting_confidence,
        overall=confidence,
        method="experiment_variant",
    )
    variant = {
        "id": f"variant:p{unit.get('page', 1)}:o{unit.get('order', 0)}:{len(label)}",
        "kind": "experiment_variant",
        "base_circuit": _circuit_lookup_key(circuit) if circuit else None,
        "base_figure_ref": circuit.get("figure_ref") if circuit else None,
        "base_page": circuit.get("page") if circuit else None,
        "label": label[:160],
        "source_phrase": sentence,
        "actions": actions,
        "changes": actions,
        "component_overrides": component_overrides,
        "component_removals": sorted(set(component_removals)),
        "condition_changes": condition_changes,
        "conditions": conditions,
        "preserved_conditions": preserved_conditions,
        "preserved_fields": preserved_fields,
        "preserved_components": preserved_components,
        "preserved_component_constraints": sorted(set(preserved_constraints)),
        "preserved_targets": list((scope or {}).get("preserved_targets") or []),
        "conflicts": conflicts,
        "status": status,
        "auto_applicable": auto_applicable,
        "applies_to_simulation": applies_to_simulation,
        "scope_kind": forced_scope or "operative",
        "scope_kinds": list((scope or {}).get("scope_kinds") or []),
        "sentence_scope_kind": (scope or {}).get("scope_kind"),
        "operative": forced_scope is None,
        "conditional": conditional_flag,
        "condition_text": clause_info.get("condition_text") if conditional_flag else None,
        "condition_polarity": clause_info.get("condition_polarity") if conditional_flag else None,
        "condition_marker": clause_info.get("condition_marker") if conditional_flag else None,
        "alternative": alternative_flag,
        "optional": bool(clause_info.get("optional")),
        "restriction_bounds": list(
            clause_info.get("restriction_bounds") or []
        ),
        "source_page": unit.get("page", 1),
        "source_text": sentence,
        "figure_ref": circuit.get("figure_ref") if circuit else None,
        "evidence_type": evidence_type,
        "confidence": confidence,
        "confidence_profile": confidence_profile,
        "ambiguity_reason": ambiguity,
        "requires_instructor_confirmation": bool(requires or conflicts),
        "evidence": [],
    }
    evidence = dc.make_evidence(
        unit.get("page", 1),
        sentence,
        circuit.get("figure_ref") if circuit else None,
        variant["evidence_type"],
        variant["confidence"],
        ambiguity,
        variant["requires_instructor_confirmation"],
    )
    variant["evidence"] = [evidence]
    dc.ensure_evidence_fields(variant, [evidence])
    return [variant]


def _parse_variant_instruction(
    text, unit, circuit, base_values, base_conditions, component_names
):
    """Scope-aware variant extraction for one instruction sentence."""
    sentence = str(text or "").strip()
    if not sentence:
        return []
    page = unit.get("page", 1) if isinstance(unit, dict) else 1
    figure_ref = (circuit or {}).get("figure_ref")
    scope = scope_engine.analyze_instruction_scope(
        sentence, page=page, figure_ref=figure_ref
    )
    clauses = scope.get("clauses") or []
    operative = [
        clause
        for clause in clauses
        if clause.get("scope_kind") == "operative"
        and clause.get("operative")
        and clause.get("auto_applicable")
    ]
    preserved = list(scope.get("preserved_targets") or [])
    results = []
    if operative:
        parse_text = " ; ".join(
            (clause.get("action_text") or clause.get("text") or "").strip()
            for clause in operative
            if (clause.get("action_text") or clause.get("text"))
        ).strip()
        parsed = _parse_variant_core(
            sentence,
            unit,
            circuit,
            base_values,
            base_conditions,
            component_names,
            parse_text=parse_text,
            scope=scope,
            extra_preserved=preserved,
        )
        for item in parsed:
            item["preserved_targets"] = list(
                dict.fromkeys(
                    list(item.get("preserved_targets") or []) + preserved
                )
            )
            results.extend([item])
    candidate_kinds = {"conditional", "alternative", "student_selected"}
    for clause in clauses:
        kind = clause.get("scope_kind")
        if kind not in candidate_kinds:
            continue
        action_text = (
            clause.get("action_text") or clause.get("text") or ""
        ).strip()
        if not action_text:
            continue
        parsed = _parse_variant_core(
            sentence,
            unit,
            circuit,
            base_values,
            base_conditions,
            component_names,
            parse_text=action_text,
            scope=scope,
            extra_preserved=preserved,
            forced_scope=kind,
            scope_clause=clause,
        )
        for item in parsed:
            item["preserved_targets"] = list(
                dict.fromkeys(
                    list(item.get("preserved_targets") or []) + preserved
                )
            )
            results.extend([item])
    return results




def _extract_variants_from_units(
    units, circuits, *, base_conditions_map=None, extra_component_names=None
):
    base_conditions_map = base_conditions_map or {}
    variants = []
    active_map = _active_circuit_map(units, circuits)
    signal_events = _signal_events_for_units(units)
    auto_base_conditions = defaultdict(dict)
    base_condition_fields = SIGNAL_FIELDS + (
        "unqualified_voltage_v",
        "frequency_change",
        "frequency_range_hz",
        "frequency_sweep_hz",
        "supply_type",
        "source_resistance",
        "load_resistance",
    )
    for unit, record in signal_events:
        if record.get("evidence_type") == "relative_change":
            continue
        if _unit_is_variant_like(unit.get("text", ""), record, extra_component_names):
            continue
        matches, _kind, _ambiguity = _resolve_variant_base_circuits(
            unit, circuits, active_circuit=active_map.get(id(unit))
        )
        if len(matches) != 1:
            continue
        target = matches[0]
        target_key = _circuit_lookup_key(target)
        for field in base_condition_fields:
            if record.get(field) not in (None, [], {}):
                auto_base_conditions[target_key][field] = record[field]
    base_conditions_by_key = {}
    for circuit in circuits:
        key = _circuit_lookup_key(circuit)
        base = dict(auto_base_conditions.get(key, {}))
        for alias in (key, circuit.get("figure_ref"), circuit.get("id"), "default"):
            if alias and isinstance(base_conditions_map.get(alias), dict):
                base.update(
                    {
                        k: v
                        for k, v in base_conditions_map[alias].items()
                        if k not in _CONDITION_METADATA_KEYS
                    }
                )
        circuit["_variants_base_conditions"] = base
        base_conditions_by_key[key] = dict(base)
    for unit in units:
        sentence = unit.get("text", "")
        if not sentence:
            continue
        probe_signal = _parse_signal_sentence(sentence, page=unit.get("page", 1)) or {}
        has_component_change = bool(dc.parse_component_changes(sentence))
        has_structural_action = bool(
            dc._parse_component_actions(sentence, extra_component_names or [])
        )
        has_unspecified = bool(
            _unspecified_change_action(sentence, extra_component_names or [])
        )
        condition_actions, _ = _variant_condition_actions(sentence, probe_signal, {})
        if not (
            has_component_change
            or has_structural_action
            or has_unspecified
            or condition_actions
        ):
            continue
        if not (
            has_component_change
            or has_structural_action
            or has_unspecified
            or _VARIANT_TRIGGER_RE.search(sentence)
        ):
            continue
        matches, _match_kind, match_ambiguity = _resolve_variant_base_circuits(
            unit, circuits, active_circuit=active_map.get(id(unit))
        )
        if not matches or len(matches) > 1:
            ambiguous_variant = _parse_variant_instruction(
                sentence, unit, None, {}, {}, extra_component_names
            )
            for item in ambiguous_variant:
                item["status"] = "ambiguous" if len(matches) > 1 else "suggestion"
                item["auto_applicable"] = False
                item["applies_to_simulation"] = False
                item["requires_instructor_confirmation"] = True
                item["ambiguity_reason"] = (
                    match_ambiguity
                    or (
                        "ambiguous_variant_figure_reference"
                        if len(matches) > 1
                        else "base_circuit_not_identified"
                    )
                )
                item["evidence_type"] = "ambiguous_variant_instruction"
                item["confidence"] = 0.42 if len(matches) > 1 else 0.55
                if item.get("evidence"):
                    item["evidence"][0]["ambiguity_reason"] = item["ambiguity_reason"]
                    item["evidence"][0]["requires_instructor_confirmation"] = True
                    item["evidence"][0]["confidence"] = item["confidence"]
                profile = dict(item.get("confidence_profile") or {})
                item["confidence_profile"] = dc.make_confidence_profile(
                    explicit=profile.get("explicit"),
                    derived=profile.get("derived"),
                    ambiguous=item["confidence"],
                    conflicting=(
                        item["confidence"]
                        if len(matches) > 1
                        else profile.get("conflicting")
                    ),
                    overall=item["confidence"],
                    method=profile.get("method") or "experiment_variant",
                )
                dc.ensure_evidence_fields(item, item.get("evidence") or [])
            variants.extend(ambiguous_variant)
            continue
        target = matches[0]
        key = _circuit_lookup_key(target)
        base_conditions = dict(target.get("_variants_base_conditions") or {})
        names = _base_component_names(target, extra_component_names)
        base_values = dict(target.get("component_values") or {})
        parsed_variants = _parse_variant_instruction(
            sentence, unit, target, base_values, base_conditions, names
        )
        for item in parsed_variants:
            if (
                item.get("status") == "suggestion"
                and "relative_amplitude_requires_base_setting"
                in (item.get("ambiguity_reason") or "")
            ):
                rel = (item.get("condition_changes") or {}).get("input_amplitude") or {}
                resolved = {}
                for field in (
                    "peak_voltage_v",
                    "vpp_v",
                    "rms_voltage_v",
                    "unqualified_voltage_v",
                ):
                    if (
                        base_conditions.get(field) is not None
                        and rel.get("factor") is not None
                    ):
                        old = base_conditions[field]
                        new = round(float(old) * float(rel["factor"]), 9)
                        resolved[field] = {"from": old, "to": new}
                        item.setdefault("conditions", {})[field] = new
                if resolved:
                    rel["resolved_fields"] = resolved
                    item["status"] = "explicit"
                    item["auto_applicable"] = True
                    item["requires_instructor_confirmation"] = False
                    item["ambiguity_reason"] = None
                    item["confidence"] = 0.9
                    if item.get("evidence"):
                        item["evidence"][0]["requires_instructor_confirmation"] = False
                        item["evidence"][0]["ambiguity_reason"] = None
                        item["evidence"][0]["confidence"] = 0.9
            item["base_circuit"] = key
            item["base_figure_ref"] = target.get("figure_ref")
            item["base_page"] = target.get("page")
            item["figure_ref"] = target.get("figure_ref")
            item["source_page"] = unit.get("page", 1)
            item["source_text"] = sentence
            if item.get("evidence"):
                item["evidence"][0]["figure_ref"] = target.get("figure_ref")
            dc.ensure_evidence_fields(item, item.get("evidence") or [])
        variants.extend(parsed_variants)
    unique = []
    seen = set()
    for item in variants:
        key = (
            item.get("base_circuit"),
            item.get("source_page"),
            item.get("source_text"),
            tuple(
                sorted(
                    (k, str(v))
                    for k, v in (item.get("component_overrides") or {}).items()
                )
            ),
            json_safe_key(item.get("condition_changes")),
            tuple(sorted(item.get("component_removals") or [])),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    for index, item in enumerate(unique, 1):
        item["id"] = (
            f"variant:{index}:p{item.get('source_page')}:{item.get('base_circuit') or 'unassigned'}"
        )
    for circuit in circuits:
        circuit.pop("_variants_base_conditions", None)
    return unique, base_conditions_by_key


def extract_experiment_variants(
    source,
    *,
    document_result=None,
    circuits=None,
    base_conditions=None,
    component_names=None,
):
    """Extract base circuits and structured experiment variants from a handout."""
    pages = dc.normalize_pages(source)
    if document_result is None:
        document_result = dc.resolve_component_values(pages, circuits=circuits)
    circuits_list = [
        {k: v for k, v in circuit.items() if not k.startswith("_")}
        for circuit in (document_result.get("circuits") or [])
        if isinstance(circuit, dict)
    ]
    unit_list, _headings, _tables, _lines = dc.extract_units(pages)
    extra_names = set(component_names or [])
    for circuit in circuits_list:
        extra_names.update(_base_component_names(circuit))
    variants, base_conditions_by_key = _extract_variants_from_units(
        unit_list,
        circuits_list,
        base_conditions_map=base_conditions or {},
        extra_component_names=sorted(extra_names),
    )
    base_circuits = []
    for circuit in circuits_list:
        key = _circuit_lookup_key(circuit)
        base = dict(circuit)
        base["key"] = key
        base["base_values"] = dict(circuit.get("component_values") or {})
        base["base_conditions"] = dict(base_conditions_by_key.get(key, {}))
        dc.ensure_evidence_fields(base, base.get("evidence") or [])
        base_circuits.append(base)
    grouped = defaultdict(list)
    for variant in variants:
        grouped[variant.get("base_circuit")].append(variant)
    return {
        "base_circuits": base_circuits,
        "base_circuit": base_circuits[0] if len(base_circuits) == 1 else None,
        "variants": variants,
        "explicit_variants": [v for v in variants if v.get("status") == "explicit"],
        "ambiguous_variants": [v for v in variants if v.get("status") != "explicit"],
        "variants_by_base": {str(key): value for key, value in grouped.items()},
        "document_context": document_result,
        "evidence_fields": list(dc.EVIDENCE_FIELDS),
    }


def extract_variants_from_text(
    text,
    *,
    base_circuit="Figure 1",
    base_values=None,
    base_conditions=None,
    component_names=None,
    page=1,
):
    """Convenience wrapper for one base circuit and a block of instructions."""
    pages = [str(text or "")]
    circuits_list = []
    if base_circuit is not None:
        refs = dc.find_figure_refs(str(base_circuit))
        figure_ref = refs[0]["ref"] if refs else str(base_circuit)
        circuits_list.append(
            {
                "key": "base-circuit",
                "id": "base-circuit",
                "figure_ref": figure_ref,
                "figure_number": refs[0]["number"] if refs else None,
                "figure_suffix": refs[0]["suffix"] if refs else "",
                "page": page,
                "order": 0,
                "title": "Base circuit",
                "component_values": dict(base_values or {}),
                "component_assignments": {},
                "component_designators": sorted((base_values or {}).keys()),
                "source_page": page,
                "source_text": figure_ref,
                "evidence_type": "provided_base_circuit",
                "confidence": 0.95,
                "ambiguity_reason": None,
                "requires_instructor_confirmation": False,
                "evidence": [
                    dc.make_evidence(
                        page, figure_ref, figure_ref, "provided_base_circuit", 0.95
                    )
                ],
            }
        )
    unit_list, _headings, _tables, _lines = dc.extract_units(pages)
    names = set(component_names or [])
    if base_values:
        names.update(base_values.keys())
    for circuit in circuits_list:
        names.update(_base_component_names(circuit))
    base_conditions_map = {}
    if isinstance(base_conditions, dict) and base_conditions:
        base_conditions_map["default"] = dict(base_conditions)
    variants, base_conditions_by_key = _extract_variants_from_units(
        unit_list,
        circuits_list,
        base_conditions_map=base_conditions_map,
        extra_component_names=sorted(names),
    )
    base_circuits = []
    for circuit in circuits_list:
        item = dict(circuit)
        item["base_values"] = dict(base_values or {})
        item["base_conditions"] = dict(
            base_conditions_by_key.get(circuit.get("key"), {})
        )
        dc.ensure_evidence_fields(item, item.get("evidence") or [])
        base_circuits.append(item)
    return {
        "base_circuits": base_circuits,
        "base_circuit": base_circuits[0] if base_circuits else None,
        "variants": variants,
        "explicit_variants": [v for v in variants if v.get("status") == "explicit"],
        "ambiguous_variants": [v for v in variants if v.get("status") != "explicit"],
        "variants_by_base": {"base-circuit": variants} if base_circuits else {},
        "document_context": None,
        "evidence_fields": list(dc.EVIDENCE_FIELDS),
    }

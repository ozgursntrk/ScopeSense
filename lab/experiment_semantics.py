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
    r"\s*(?P<scale>mV|uV|µV|μV|kV|V)?"
    r"\s*(?P<mod>\(?pp\)?|\(?p-p\)?|\(?peak[\s-]*to[\s-]*peak\)?|"
    r"\(?peak\)?|\(?pk\)?|\(?rms\)?|\(?dc\)?|\(?ac\)?)?"
    r"(?![A-Za-z])"
)
_SUPPLY_VOLT_RE = re.compile(
    r"(?i)(?P<sign>[+-]?)(?P<num>(?:\d+(?:[.,]\d+)?|\.\d+))\s*"
    r"(?P<scale>mV|uV|µV|μV|kV|V)\b"
)
_SUPPLY_VOLT_PATTERN = _SUPPLY_VOLT_RE.pattern.replace("(?i)", "", 1)
_FREQ_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9.])([+-]?(?:\d+(?:[.,]\d+)?|\.\d+))\s*"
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
            r"waveforms?|transient|found|measured|response)\b",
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


def _parse_signal_sentence(text, page=1, previous=None):
    raw = _clean_text(text)
    record = _empty_signal_record(page)
    record["source_text"] = raw
    if not raw:
        return None
    relative = _parse_initial_amplitude_factor(raw)
    if not _signal_setting_sentence(raw) and not relative:
        return None
    used_spans = []
    # Parse supplies/offsets/resistances before amplitude voltages so their
    # number spans are excluded from signal amplitude matching.
    _parse_supply_settings(raw, record, used_spans)
    _parse_resistance_settings(raw, record, used_spans)
    _parse_voltage_settings(raw, record, used_spans)
    _parse_frequency_settings(raw, record, used_spans)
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
    evidence_type = "relative_change" if relative and "relative_change" in record["explicit_fields"] else "explicit_instruction"
    if record.get("derived_fields"):
        confidence = 0.9 if not requires else 0.6
    else:
        confidence = 0.95 if not requires else 0.6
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
        relative_only = bool(_parse_initial_amplitude_factor(text))
        record = _parse_signal_sentence(text, page=page, previous=state if relative_only else None)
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

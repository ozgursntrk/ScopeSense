"""Deterministic measurement-requirement and non-numeric task extraction.

The module turns lab-handout instructions into structured *requirements*:
which quantity/node/unit is requested, under which conditions, for which
figure, and with what evidence.  It also separates numeric measurement or
calculation tasks from discussion, comparison and design prompts.

It never computes, predicts or stores an expected numerical answer.  Records
only describe the prompt (what the student is asked to do), not the result.

Public entry points::

    extract_measurement_requirements(source)
    extract_requirements_from_text(text)
    classify_requirement_text(text)

``source`` may be raw PDF bytes, a list of page texts, or a single string.
All records carry the evidence fields from :mod:`lab.document_context` both at
the top level and inside ``evidence``.
"""

from __future__ import annotations

import re
from collections import defaultdict

from . import document_context as dc
from . import experiment_semantics as es
from . import instruction_scope as scope_engine
from . import value_evidence

# ---------------------------------------------------------------------------
# Category schema (13 numeric measurement categories)
# ---------------------------------------------------------------------------

REQUIREMENT_CATEGORIES = (
    "dc_operating_point",
    "voltage_gain",
    "current_gain",
    "power_gain",
    "input_impedance",
    "output_impedance",
    "frequency_response",
    "output_voltage_swing",
    "node_voltage",
    "branch_current",
    "power",
    "distortion",
    "phase",
)

MEASUREMENT_CATEGORIES = REQUIREMENT_CATEGORIES

CATEGORY_DEFINITIONS = {
    "dc_operating_point": {
        "label": "DC operating point / Q-point",
        "default_unit": "V/A",
        "default_node": None,
        "description": "Quiescent bias voltages and currents (Q-point).",
    },
    "voltage_gain": {
        "label": "Voltage gain",
        "default_unit": "V/V",
        "default_node": "output",
        "description": "Voltage gain Av = Vout/Vin (dimensionless or dB).",
    },
    "current_gain": {
        "label": "Current gain",
        "default_unit": "A/A",
        "default_node": "output",
        "description": "Current gain Ai = Iout/Iin.",
    },
    "power_gain": {
        "label": "Power gain",
        "default_unit": "W/W",
        "default_node": "output",
        "description": "Power gain Ap = Pout/Pin.",
    },
    "input_impedance": {
        "label": "Input impedance",
        "default_unit": "Ω",
        "default_node": "input",
        "description": "Input impedance / resistance seen at the input port.",
    },
    "output_impedance": {
        "label": "Output impedance",
        "default_unit": "Ω",
        "default_node": "output",
        "description": "Output impedance / resistance seen at the output port.",
    },
    "frequency_response": {
        "label": "Frequency response",
        "default_unit": "Hz",
        "default_node": None,
        "description": "Frequency response, cutoff, bandwidth, sweep or spectrum.",
    },
    "output_voltage_swing": {
        "label": "Output voltage swing",
        "default_unit": "V",
        "default_node": "output",
        "description": "Maximum undistorted output voltage swing / clipping level.",
    },
    "node_voltage": {
        "label": "Node / output voltage",
        "default_unit": "V",
        "default_node": None,
        "description": "Voltage at a node, output, input or component.",
    },
    "branch_current": {
        "label": "Branch current",
        "default_unit": "A",
        "default_node": None,
        "description": "Current in a branch, terminal or load.",
    },
    "power": {
        "label": "Power",
        "default_unit": "W",
        "default_node": None,
        "description": "Load power, supplied power or device power dissipation.",
    },
    "distortion": {
        "label": "Distortion",
        "default_unit": "%",
        "default_node": None,
        "description": "Total harmonic distortion or related distortion figure.",
    },
    "phase": {
        "label": "Phase",
        "default_unit": "deg",
        "default_node": None,
        "description": "Phase shift or phase response.",
    },
}

# Extractor output categories in priority order (specific before generic).
_CATEGORY_DEFINITIONS = {
    "current_gain": (
        r"\bcurrent\s+gains?\b",
        r"\bcurrent\b(?=[^.;]{0,40}\bgains?\b)",
        r"\bak[ıi]m\s+kazan[çc]\w*\b",
        r"\|\s*a_?i\s*\|",
        r"\ba_?i\b",
        r"\biout\s*/\s*iin\b",
    ),
    "power_gain": (
        r"\bpower\s+gains?\b",
        r"\bpower\b(?=[^.;]{0,40}\bgains?\b)",
        r"\bg[üu][çc]\s+kazan[çc]\w*\b",
        r"\|\s*a_?p\s*\|",
        r"\ba_?p\b",
        r"\bpout\s*/\s*pin\b",
    ),
    "input_impedance": (
        r"\binput\s+(?:impedance|resistance)\b",
        r"\b(?:r_?in|z_?in|rin|zin)\b",
        r"\b(?:giri[şs])\s+(?:empedans\w*|diren[çc]\w*)\b",
    ),
    "output_impedance": (
        r"\boutput\s+(?:impedance|resistance)\b",
        r"\b(?:r_?out|z_?out|rout|zout)\b",
        r"\b(?:ç[ıi]k[ıi][şs])\s+(?:empedans\w*|diren[çc]\w*)\b",
    ),
    "dc_operating_point": (
        r"\b(?:dc\s+)?(?:operating|quiescent|bias)\s+point\b",
        r"\bq[-\s]?point\b",
        r"\bdc\s+(?:bias|analysis|operating\s+conditions?)\b",
        r"\b(?:q\s*noktas\w*|çal[ıi][şs]ma\s+noktas\w*|dc\s+çal[ıi][şs]ma\w*|"
        r"kutuplama\s+noktas\w*|kutuplama\w*|ön\s+gerilim\w*)\b",
    ),
    "output_voltage_swing": (
        r"\b(?:maximum\s+|max\.?\s+|largest\s+)?(?:undistorted\s+)?"
        r"output\s+(?:voltage\s+)?swing\b",
        r"\b(?:maximum\s+|max\.?\s+)?(?:undistorted\s+)?(?:output\s+)?swing\b",
        r"\bclipping\s+(?:level|point|voltage)\b",
        r"\bvsw\b",
        r"\b(?:ç[ıi]k[ıi][şs]\s+)?(?:gerilim\s+)?sal[ıi]n[ıi]m\w*\b",
        r"\bmaksimum\s+(?:ç[ıi]k[ıi][şs]\s+)?(?:gerilim\s+)?sal[ıi]n[ıi]m\w*\b",
    ),
    "frequency_response": (
        r"\bfrequency\s+response\b",
        r"\bfrequency\s+sweep\b",
        r"\bac\s+sweep\b",
        r"\bbode\b",
        r"\bpower\s+spectrum\b",
        r"\bcut[-\s]?off(?:\s+frequenc(?:y|ies))?\b",
        r"\bcorner\s+frequenc(?:y|ies)\b",
        r"\bbandwidth\b",
        r"\b(?:f_?l|f_?h|f_?low|f_?high|fc|fl|fh)\b",
        r"-3\s*dB\b",
        r"\b(?:frekans\s+yan[ıi]t\w*|frekans\s+tarama\w*|kesim\s+frekans\w*|"
        r"k[öo][şs]e\s+frekans\w*|bant\s+geni[şs]li[ğg]\w*)\b",
    ),
    "distortion": (
        r"\b(?:thd|total\s+harmonic\s+distortion)\b",
        r"\bharmonic\s+distortion\b",
        r"\bdistortion\b",
        r"\b(?:bozulma\w*|harmonik\s+bozulma\w*|distorsiyon\w*)\b",
    ),
    "phase": (
        r"\bphase\s+(?:shift|response|angle|measurement|plot)\b",
        r"\bphase\b",
        r"\bfaz\s+(?:kaymas\w*|a[çc][ıi]s\w*|yan[ıi]t\w*)\b",
        r"\bfaz\b",
    ),
    "voltage_gain": (
        r"\b(?:open[-\s]?circuit\s+|loaded\s+|small[-\s]?signal\s+|"
        r"mid[-\s]?band\s+|midband\s+|overall\s+|closed[-\s]?loop\s+)?"
        r"voltage\s+gains?\b",
        r"\bvoltage\b(?=[^.;]{0,40}\bgains?\b)",
        r"\bvoltage\s+amplification\b",
        r"\bmid[-\s]?band\s+gains?\b",
        r"\bmidband\s+gains?\b",
        r"\b(?:vout\s*/\s*vin|v_o\s*/\s*v_i)\b",
        r"\|\s*a_?v\s*\|",
        r"\ba_?v\b",
        r"\b(?:gerilim\s+kazan[çc]\w*|kazan[çc]\s*(?:av)?|kazan[çc])\b",
        r"\bgains?\b",
    ),
    "node_voltage": (
        r"\b(?:output|input|node|collector|drain|base|gate|emitter|source|"
        r"load|signal)\s+(?:ac\s+|dc\s+)?voltage\b",
        r"\bvoltage\s+(?:at|across|of|on)\b",
        r"\b(?:v_?out|vout|v_?in|vin|v_?ce|vce|v_?ds|vds|v_?gs|vgs|"
        r"v_?be|vbe|v_?bc|vbc|v_?r\d+)\b",
        r"\b(?:ç[ıi]k[ıi][şs]|giri[şs]|d[üu][ğg][üu]m|kollekt[oö]r|drain|kaynak|"
        r"gate|base|emitter|y[üu]k)\s+gerilim\w*\b",
        r"\bgerilim\s+(?:de[ğg]eri|öl[çc][üu]m[üu])\b",
    ),
    "branch_current": (
        r"\b(?:output|input|collector|drain|base|gate|emitter|source|load|"
        r"bias|supply|zener|diode|branch)\s+current\b",
        r"\bcurrent\s+(?:through|in|at|of)\b",
        r"(?-i:\bI_?[CDBGESL]\b|\bi_[cdbgesl]\b)|"
        r"\b(?:i_load|i_out|i_in|i_r\d+|i_\d+)\b",
        r"\b(?:ç[ıi]k[ıi][şs]|giri[şs]|kollekt[oö]r|kolekt[oö]r|drain|base|gate|"
        r"emitter|kaynak|y[üu]k|kol|diyot|zener)\s+ak[ıi]m\w*\b",
        r"\bak[ıi]m\s+(?:öl[çc][üu]m[üu]|de[ğg]eri)\b",
    ),
    "power": (
        r"\b(?:load\s+|output\s+|input\s+|dc\s+|ac\s+|average\s+|quiescent\s+)?"
        r"power\s+(?:dissipation|consumption|delivered|supplied|output|input|"
        r"loss)\b",
        r"\b(?:p_?out|p_?in|p_?d|p_?l|p_?diss|p_?load|p_?z)\b",
        r"\bpower\b(?!\s+(?:supply|supplies|rails?|lines?|spectrum|gain|source|"
        r"amplifier|transistor|diode|stage|switch|connection|socket|outlet|"
        r"requirements?|specifications?))\b",
        r"\bg[üu][çc]\s+t[üu]ketim\w*\b",
        r"\bg[üu][çc]\w*\b(?!\s*(?:kayna|besleme|kazan))",
    ),
}

_CATEGORY_PRIORITY = (
    "current_gain",
    "power_gain",
    "input_impedance",
    "output_impedance",
    "dc_operating_point",
    "output_voltage_swing",
    "frequency_response",
    "distortion",
    "phase",
    "voltage_gain",
    "node_voltage",
    "branch_current",
    "power",
)

_CATEGORY_PATTERNS = {
    category: tuple(
        re.compile(pattern, re.IGNORECASE) for pattern in patterns
    )
    for category, patterns in _CATEGORY_DEFINITIONS.items()
}

_GENERIC_CATEGORY_PATTERNS = (
    ("node_voltage", re.compile(r"\b(?:voltage|gerilim)\b", re.IGNORECASE)),
    ("branch_current", re.compile(r"\b(?:current|ak[ıi]m)\b", re.IGNORECASE)),
    (
        "power",
        re.compile(
            r"\bpower\b(?!\s+(?:supply|supplies|rails?|lines?|spectrum|gain|"
            r"source|amplifier|transistor|diode|stage|switch|connection|socket|"
            r"outlet|requirements?|specifications?))\b",
            re.IGNORECASE,
        ),
    ),
    # Note: generic fallback patterns only run when explicit categories
    # did not claim the span; overlapping spans are rejected below.
)

# ---------------------------------------------------------------------------
# Requirement actions and non-numeric task kinds
# ---------------------------------------------------------------------------

_NUMERIC_ACTION_PATTERNS = (
    (
        "measure",
        re.compile(
            r"\b(?:measure|record|observe|obtain|read|log|take)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "plot",
        re.compile(
            r"\b(?:plot|graph|sketch|draw|capture|display|screenshot)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "calculate",
        re.compile(
            r"\b(?:calculate|compute|determine|derive|estimate|evaluate|find)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "report",
        re.compile(
            r"\b(?:report|print|tabulate|list|save|submit|include)\b",
            re.IGNORECASE,
        ),
    ),
)

_TURKISH_NUMERIC_ACTION_PATTERNS = (
    (
        "measure",
        re.compile(
            r"öl[çc](?:ün(?:üz)?|elim)?\b|"
            r"\bkaydet(?:in(?:iz)?)?\b|\bkayded(?:in(?:iz)?)?\b|"
            r"\bg[oö]zlemle(?:yin(?:iz)?)?\b|"
            r"\boku(?:yun(?:uz)?)?\b|"
            r"\belde\s+et(?:in(?:iz)?)?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "plot",
        re.compile(
            r"\bçiz(?:in(?:iz)?)?\b|"
            r"\byakala(?:y[ıi]n(?:[ıi]z)?)?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "calculate",
        re.compile(
            r"\bhesapla(?:y[ıi]n(?:[ıi]z)?)?\b|"
            r"\bbul(?:un(?:uz)?)?\b|"
            r"\bt[üu]ret(?:in(?:iz)?)?\b|"
            r"\bde[ğg]erlendir(?:in(?:iz)?)?\b|"
            r"\bbelirle(?:yin(?:iz)?)?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "report",
        re.compile(
            r"\braporla(?:y[ıi]n(?:[ıi]z)?)?\b|"
            r"\byazd[ıi]r(?:[ıi]n(?:[ıi]z)?)?\b|"
            r"\blistele(?:yin(?:iz)?)?\b|"
            r"\btablola[şs]t[ıi]r(?:[ıi]n(?:[ıi]z)?)?\b",
            re.IGNORECASE,
        ),
    ),
)

_TASK_KIND_PATTERNS = {
    "design": tuple(
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"\bdesign\b(?!\s+(?:project|procedure|specification|requirements?|"
            r"criteria|goal|objectives?|stage|problem|report|technique|method))",
            r"\b(?:choose|select|pick|size|specify)\b[^.;]{0,60}"
            r"\b(?:component|resistor|capacitor|inductor|diode|transistor|values?|"
            r"r\d+|c\d+|l\d+|diren[çc]|kondansat[oö]r|bile[şs]en|de[ğg]er)\b",
            r"\b(?:find|determine|calculate)\b[^.;]{0,50}\b(?:values?\s+of\s+)?"
            r"(?:r\d+|c\d+|l\d+|resistor|capacitor|component\s+values?)\b[^.;]{0,50}"
            r"\b(?:to\s+(?:achieve|meet|satisfy|obtain|get|have)|such\s+that|"
            r"so\s+that|for\s+a\s+[^.;]{0,35}\b(?:gain|cutoff|frequency|"
            r"impedance|bandwidth)\b)",
            r"\b(?:choose|select|determine|find)\b[^.;]{0,50}"
            r"\b(?:to\s+(?:achieve|meet|satisfy)|such\s+that|so\s+that)\b",
        )
    ),
    "comparison": tuple(
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"\bcompare\b",
            r"\bcomparison\b",
            r"\bcontrast\b",
            r"\bversus\b",
            r"(?-i:\bvs\.?\b)",
            r"\bdifference\s+between\b",
            r"\b(?:percent|percentage|relative)\s+error\b",
            r"\bdiscrepanc(?:y|ies)\b",
        )
    ),
    "discussion": tuple(
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"\bdiscuss\b",
            r"\bexplain\b",
            r"\bcomment\b(?!\s+(?:section|line|block))",
            r"\bdescribe\b",
            r"\binterpret\b",
            r"\bjustify\b",
            r"\bsummarize\b",
            r"\bwhy\b",
            r"\bwhat\s+(?:is|are)\b",
            r"\bhow\s+(?:does|do|is|are)\b",
        )
    ),
}

_TURKISH_TASK_KIND_PATTERNS = {
    "design": tuple(
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"\btasarla(?:y[ıi]n(?:[ıi]z)?)?\b",
            r"\bse[çc](?:in(?:iz)?)?\b[^.;]{0,60}"
            r"\b(?:diren[çc]\w*|kondansat[oö]r\w*|de[ğg]er\w*|bile[şs]en\w*|"
            r"r\d+|c\d+|l\d+)\b",
        )
    ),
    "comparison": tuple(
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"\bkar[şs][ıi]la[şs]t[ıi]r(?:[ıi]n(?:[ıi]z)?|ma(?:y[ıi]n(?:[ıi]z)?)?)?\b",
            r"\bk[ıi]yasla(?:y[ıi]n(?:[ıi]z)?)?\b",
            r"\bfark[ıi]\b",
            r"\bhata\s+y[üu]zdesi\b",
            r"\bsapma\b",
        )
    ),
    "discussion": tuple(
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"\btart[ıi][şs](?:[ıi]n(?:[ıi]z)?|[ıi]n)?\b",
            r"\ba[çc][ıi]kla(?:y[ıi]n(?:[ıi]z)?|y[ıi]n)?\b",
            r"\byorumla(?:y[ıi]n(?:[ıi]z)?|y[ıi]n)?\b",
            r"\bneden\b",
            r"\bni[çc]in\b",
            r"\bnas[ıi]l\b",
        )
    ),
}

_ALLOWED_PREFIX_RE = re.compile(
    r"(?i)^(?:please|then|and|also|to|now|next|first|finally|should|must|"
    r"will|so|you\s+(?:should|must|will|need\s+to)|we\s+(?:will|should|must)|"
    r"i\s+(?:should|must|will)|daha\s+sonra|sonra|l[uü]tfen|ve|ayr[ıi]ca|"
    r"ilk|son|[şs]imdi|a[şs]a[ğg][ıi]dakileri|a[şs]a[ğg][ıi]da|"
    r"a[şs]a[ğg][ıi]daki)\s*$"
)
_PREP_PREFIX_RE = re.compile(
    r"(?i)^(?:in|for|on|using|with|from|at|to|by|after|before|per|için|icin|"
    r"ile|kullanarak)\b[^,;:]{0,55}$"
)
_TRAILING_CONNECTOR_RE = re.compile(r"(?i)\b(?:and|ve|then|sonra)\s*$")


def _prefix_allows_action(text, start):
    """Allow imperative/instruction verbs, not noun uses in prose."""
    prefix = text[:start]
    if not prefix.strip():
        return True
    last = re.split(r"[,;:.!?\n]", prefix)[-1].strip()
    if not last:
        return True
    if _TRAILING_CONNECTOR_RE.search(last):
        return True
    if _ALLOWED_PREFIX_RE.match(last):
        return True
    if _PREP_PREFIX_RE.match(last):
        return True
    return False

_NUMERIC_SIGNAL_FIELDS = (
    "waveform",
    "frequency_hz",
    "frequency_sweep_hz",
    "frequency_range_hz",
    "peak_voltage_v",
    "vpp_v",
    "rms_voltage_v",
    "unqualified_voltage_v",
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
)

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

# The extractor must never add any of these keys to extracted records.
RESULT_LEAK_KEYS = frozenset(
    {
        "answer",
        "answer_value",
        "expected",
        "expected_answer",
        "expected_numeric",
        "expected_result",
        "expected_value",
        "numeric_answer",
        "numeric_result",
        "numeric_value",
        "result_value",
        "solution",
        "solution_value",
        "correct_value",
        "grading_value",
    }
)

_LIST_MARKER_RE = re.compile(r"^\s*(?:\(?\d+[.)]|[-*•])\s*$")
_PARENT_COLON_RE = re.compile(r"[:：]\s*$")
_FOLLOWING_RE = re.compile(
    r"\b(?:following|as\s+follows|below|a[şs]a[ğg][ıi]daki|a[şs]a[ğg][ıi]da)\b|"
    r"a[şs]a[ğg][ıi]dakileri",
    re.IGNORECASE,
)
_MEASUREMENT_HEADING_RE = re.compile(
    r"^\s*(?:measurements?|requirements?|öl[çc][üu]mler?)\s*[:：]\s*$",
    re.IGNORECASE,
)

_REQ_FREQ_RE = re.compile(
    r"(?i)(?<![\w.])(\d+(?:[.,]\d+)?)\s*(GHz|MHz|kHz|Hz)\b"
)
_REQ_FREQ_SCALE = {"ghz": 1e9, "mhz": 1e6, "khz": 1e3, "hz": 1.0}
_REQ_RANGE_RE = re.compile(
    r"(?i)\b(?:between|from)\s+(\d+(?:[.,]\d+)?)\s*(GHz|MHz|kHz|Hz)\s+"
    r"(?:and|to|[-–—])\s+(\d+(?:[.,]\d+)?)\s*(GHz|MHz|kHz|Hz)\b"
)

_RES_NUM = r"(\d+(?:[.,]\d+)?)"
_RES_PREFIX = r"([kKmM])?"
_RES_UNIT = r"(?:Ω|Ω|ohms?|ohm)"
_LOAD_PATTERNS = (
    re.compile(
        rf"(?i)\b(?:with|into|for|using|driving)\s+(?:a\s+|an\s+)?"
        rf"{_RES_NUM}\s*{_RES_PREFIX}\s*{_RES_UNIT}\s*(?:load|resistor|R_?L)\b"
    ),
    re.compile(
        rf"(?i)\b(?:load|R_?L)\s*(?:resistance|resistor)?\s*"
        rf"(?:of|is|=|:|to)?\s*{_RES_NUM}\s*{_RES_PREFIX}\s*{_RES_UNIT}\b"
    ),
    re.compile(
        rf"(?i)\b{_RES_NUM}\s*{_RES_PREFIX}\s*{_RES_UNIT}\s+"
        rf"(?:load|resistor)\b"
    ),
    re.compile(
        rf"(?i)\b(?:with|into|using|driving|for)\s+(?:a\s+|an\s+)?"
        rf"{_RES_NUM}\s*{_RES_PREFIX}\s*(?:load|resistor|R_?L)\b"
    ),
    re.compile(
        rf"(?i)\b{_RES_NUM}\s*{_RES_PREFIX}\s*{_RES_UNIT}\s*"
        rf"(?:y[üu]k|y[üu]k\s+diren[çc]\w*|diren[çc]\w*)\b"
    ),
)
_RES_PREFIX_SCALE = {"": 1.0, "k": 1e3, "m": 1e6}

_EXPLICIT_UNIT_RE = re.compile(
    r"(?i)\b(?:in|as|expressed\s+in|biriminde|cinsinden)\s+"
    r"(?:a\s+)?(dB|degrees?|deg|radians?|rad|Hz|kHz|MHz|GHz|mV|Vpp|mVpp|"
    r"V|mA|µA|uA|A|mW|W|kΩ|kohm|MΩ|megohm|Ω|ohms?|%|percent|V/V|A/A|W/W)\b"
)
_POST_UNIT_RE = re.compile(
    r"(?i)\b(dB|degrees?|deg|radians?|rad|Hz|kHz|MHz|GHz|mV|Vpp|mVpp|"
    r"V|mA|µA|uA|A|mW|W|kΩ|kohm|MΩ|megohm|Ω|ohms?|%|percent|V/V|A/A|W/W)"
    r"\s+(?:cinsinden|olarak)\b"
)
_UNIT_ALIASES = {
    "degree": "deg",
    "degrees": "deg",
    "radian": "rad",
    "radians": "rad",
    "rad": "rad",
    "ohm": "Ω",
    "ohms": "Ω",
    "kohm": "kΩ",
    "megohm": "MΩ",
    "percent": "%",
    "percentage": "%",
}

_NODE_SYMBOL_PATTERNS = (
    (r"(?i)\bv_?out\b|\bvout\b", "Vout"),
    (r"(?i)\bv_?in\b|\bvin\b", "Vin"),
    (r"(?i)\bv_?ce\b|\bvce\b", "VCE"),
    (r"(?i)\bv_?ds\b|\bvds\b", "VDS"),
    (r"(?i)\bv_?gs\b|\bvgs\b", "VGS"),
    (r"(?i)\bv_?be\b|\bvbe\b", "VBE"),
    (r"(?i)\bv_?bc\b|\bvbc\b", "VBC"),
    (r"(?i)\bv_?r\d+\b", None),
)
_ROLE_NODE_RE = re.compile(
    r"(?i)\b(collector|drain|base|gate|emitter|source|output|input|load|"
    r"zener|diode|branch)\s+(?:ac\s+|dc\s+)?(?:voltage|current|power|swing|"
    r"terminal|node)\b|"
    r"\b(?:voltage|current|power|swing)\s+(?:at|of|in|through|across)\s+"
    r"(?:the\s+)?(collector|drain|base|gate|emitter|source|output|input|load|"
    r"zener|diode|branch)\b"
)
_CURRENT_SYMBOL_RE = re.compile(r"\b(?:I_?[CDBGESL]|i_[cdbgesl])\b")
_RATIO_NODE_RE = re.compile(r"(?i)\bv_?out\s*/\s*v_?in\b|\bvout\s*/\s*vin\b")


def _unique_ordered(values):
    return list(dict.fromkeys(value for value in values if value is not None))


def _overlaps(span, other):
    return span[0] < other[1] and other[0] < span[1]


def _normalize_match_label(text):
    return re.sub(r"\s+", " ", str(text or "").strip())


def _parse_frequency_value(number_text, unit_text):
    return round(
        float(str(number_text).replace(",", "."))
        * _REQ_FREQ_SCALE[str(unit_text).lower()],
        6,
    )


def _parse_frequency_conditions(text):
    """Parse test frequencies mentioned in a requirement sentence."""
    raw = str(text or "")
    conditions = {}
    range_match = _REQ_RANGE_RE.search(raw)
    values = []
    for match in _REQ_FREQ_RE.finditer(raw):
        value = _parse_frequency_value(match.group(1), match.group(2))
        if not any(abs(value - existing) < 1e-9 for existing in values):
            values.append(value)
    if not values:
        return conditions
    if range_match:
        first = _parse_frequency_value(range_match.group(1), range_match.group(2))
        second = _parse_frequency_value(range_match.group(3), range_match.group(4))
        conditions["frequency_range_hz"] = [min(first, second), max(first, second)]
    elif len(values) == 1:
        conditions["frequency_hz"] = values[0]
    else:
        conditions["frequency_sweep_hz"] = values
    return conditions


def _parse_load_conditions(text):
    raw = str(text or "")
    for pattern in _LOAD_PATTERNS:
        match = pattern.search(raw)
        if not match:
            continue
        number = float(match.group(1).replace(",", "."))
        prefix = (match.group(2) or "").lower()
        value = round(number * _RES_PREFIX_SCALE.get(prefix, 1.0), 6)
        raw_token = f"{match.group(1)}{prefix}"
        canonical = value_evidence.normalize_value(raw_token, "R")
        if not canonical:
            canonical = f"{match.group(1)}{match.group(2) or ''}".strip()
        return {
            "load_resistance_ohm": value,
            "load_resistance": canonical,
        }
    return {}


def _parse_explicit_unit(text):
    raw = str(text or "")
    match = _EXPLICIT_UNIT_RE.search(raw) or _POST_UNIT_RE.search(raw)
    if match:
        token = match.group(1)
        lowered = token.lower()
        if lowered in _UNIT_ALIASES:
            return _UNIT_ALIASES[lowered]
        if lowered in ("vpp", "mvpp"):
            return lowered.replace("v", "V")
        return token
    if re.search(r"%\s*(?:thd|distortion|error)\b|\b(?:thd|distortion)\s*%", raw, re.I):
        return "%"
    return None


def _local_conditions(text):
    """Parse explicit conditions written inside one instruction line."""
    raw = str(text or "")
    conditions = {}
    explicit_fields = []
    try:
        records = es.extract_signal_settings_from_text(raw, page=1)
    except Exception:  # pragma: no cover - defensive against unusual layout text
        records = []
    if records:
        record = records[0]
        for field in _NUMERIC_SIGNAL_FIELDS:
            value = record.get(field)
            if value not in (None, [], {}):
                conditions[field] = value
                explicit_fields.append(field)
    freq = _parse_frequency_conditions(raw)
    if freq:
        for key in ("frequency_hz", "frequency_sweep_hz", "frequency_range_hz"):
            conditions.pop(key, None)
            if key in explicit_fields:
                explicit_fields.remove(key)
        conditions.update(freq)
        explicit_fields.extend(freq.keys())
    load = _parse_load_conditions(raw)
    if load:
        conditions.update(load)
        explicit_fields.extend(load.keys())
    return conditions, sorted(set(explicit_fields))


_SETTING_VERB_RE = re.compile(
    r"(?i)\b(?:set|change|adjust|configure|tune|switch|apply|applied|drive|"
    r"driven|feed|use|using|connect|supply|provide|reduce|decrease|lower|"
    r"increase|raise|multiply|divide|halve|double|sweep|vary|repeat|"
    r"ayarla\w*|de[ğg]i[şs]tir\w*|uygula\w*|kullan\w*|azalt\w*|art[ıi]r\w*|"
    r"d[uü][şs][uü]r\w*)\b"
)


def _is_measurement_only_unit(text):
    """True for a measurement prompt that only mentions local conditions.

    Local conditions written inside "Measure the gain at 1 kHz with a 10kΩ
    load" must not leak into the next, independent requirement.  A sentence
    that also contains an explicit setup verb (Apply/Set/Use/Repeat) updates
    the running signal context.
    """
    raw = str(text or "")
    if _SETTING_VERB_RE.search(raw):
        return False
    return bool(_find_numeric_actions(raw) or _find_task_kinds(raw))


def _signal_state_by_unit(units):
    """Build cumulative signal-setting context per instruction unit."""
    events = es._signal_events_for_units(units)
    events_by_unit = {id(unit): record for unit, record in events}
    state = {}
    snapshots = {}
    for unit in units:
        record = events_by_unit.get(id(unit))
        if record and _is_measurement_only_unit(unit.get("text", "")):
            record = None
        if record:
            if any(
                record.get(field) not in (None, [], {})
                for field in ("frequency_hz", "frequency_sweep_hz", "frequency_range_hz")
            ):
                for key in ("frequency_hz", "frequency_sweep_hz", "frequency_range_hz"):
                    state.pop(key, None)
            if any(
                record.get(field) is not None
                for field in (
                    "peak_voltage_v",
                    "vpp_v",
                    "rms_voltage_v",
                    "unqualified_voltage_v",
                )
            ):
                for key in (
                    "peak_voltage_v",
                    "vpp_v",
                    "rms_voltage_v",
                    "unqualified_voltage_v",
                ):
                    state.pop(key, None)
            for field in _NUMERIC_SIGNAL_FIELDS:
                value = record.get(field)
                if value not in (None, [], {}, []) and field not in _CONDITION_METADATA_KEYS:
                    state[field] = value
        snapshots[id(unit)] = dict(state)
    return snapshots


def _merge_conditions(global_state, parent_conditions, local_conditions, local_explicit):
    conditions = {
        key: value
        for key, value in (global_state or {}).items()
        if key in _NUMERIC_SIGNAL_FIELDS and value not in (None, [], {})
    }
    inherited = set(conditions)
    if parent_conditions:
        # Parent requirements such as "Measure the following at 1 kHz:"
        for key in (
            "frequency_hz",
            "frequency_sweep_hz",
            "frequency_range_hz",
        ):
            if key in parent_conditions:
                conditions.pop(key, None)
                inherited.discard(key)
        conditions.update(parent_conditions)
        inherited.difference_update(parent_conditions.keys())
    if local_conditions:
        for key in ("frequency_hz", "frequency_sweep_hz", "frequency_range_hz"):
            if key in local_conditions:
                conditions.pop(key, None)
                inherited.discard(key)
        conditions.update(local_conditions)
        inherited.difference_update(local_conditions.keys())
    inherited = sorted(
        key
        for key in inherited
        if key in conditions and key not in set(local_conditions or {})
    )
    return conditions, inherited


def _find_numeric_action_matches(text):
    found = {}
    for action, pattern in _NUMERIC_ACTION_PATTERNS:
        for match in pattern.finditer(text):
            if _prefix_allows_action(text, match.start()):
                found[action] = min(match.start(), found.get(action, match.start()))
                break
    for action, pattern in _TURKISH_NUMERIC_ACTION_PATTERNS:
        match = pattern.search(text)
        if match:
            found[action] = min(match.start(), found.get(action, match.start()))
    ordered = sorted(found.items(), key=lambda item: item[1])
    return [(position, action) for action, position in ordered]


def _find_numeric_actions(text):
    return [action for _position, action in _find_numeric_action_matches(text)]


def _find_task_kind_matches(text):
    found = {}
    for kind, patterns in _TASK_KIND_PATTERNS.items():
        for pattern in patterns:
            for match in pattern.finditer(text):
                if _prefix_allows_action(text, match.start()):
                    found[kind] = min(match.start(), found.get(kind, match.start()))
                    break
    for kind, patterns in _TURKISH_TASK_KIND_PATTERNS.items():
        for pattern in patterns:
            match = pattern.search(text)
            if match:
                found[kind] = min(match.start(), found.get(kind, match.start()))
                break
    ordered = sorted(found.items(), key=lambda item: item[1])
    return [(position, kind) for kind, position in ordered]


def _find_task_kinds(text):
    return [kind for _position, kind in _find_task_kind_matches(text)]


def _detect_category_matches(text):
    raw = str(text or "")
    claimed = []
    found = []
    for category in _CATEGORY_PRIORITY:
        for pattern in _CATEGORY_PATTERNS[category]:
            match = pattern.search(raw)
            if not match:
                continue
            span = (match.start(), match.end())
            if any(_overlaps(span, other) for other in claimed):
                continue
            claimed.append(span)
            found.append(
                {
                    "category": category,
                    "start": match.start(),
                    "end": match.end(),
                    "label": _normalize_match_label(match.group(0)),
                    "generic": False,
                }
            )
            break
    for category, pattern in _GENERIC_CATEGORY_PATTERNS:
        for match in pattern.finditer(raw):
            span = (match.start(), match.end())
            if any(_overlaps(span, other) for other in claimed):
                continue
            if category == "power" and re.search(
                r"(?i)\bsuppl(?:y|ies|ied|ying)\b", raw[max(0, match.start() - 8) : match.end() + 12]
            ):
                continue
            claimed.append(span)
            found.append(
                {
                    "category": category,
                    "start": match.start(),
                    "end": match.end(),
                    "label": _normalize_match_label(match.group(0)),
                    "generic": True,
                }
            )
            break
    found.sort(key=lambda item: (item["start"], item["end"]))
    return found


def _detect_categories(text):
    return [match["category"] for match in _detect_category_matches(text)]


def classify_requirement_text(text, *, inherited_actions=None):
    """Classify one sentence without creating an extraction record."""
    raw = _normalize_match_label(text)
    if not raw:
        return {"intent": "none", "task_kind": None, "task_kinds": [], "action": None, "actions": [], "categories": [], "action_spans": []}
    action_matches = _find_numeric_action_matches(raw)
    actions = [action for _position, action in action_matches]
    task_matches = _find_task_kind_matches(raw)
    task_kinds = [kind for _position, kind in task_matches]
    category_matches = _detect_category_matches(raw)
    categories = [item["category"] for item in category_matches]
    own_actions = list(actions)
    effective_actions = own_actions or list(inherited_actions or [])
    inherited = not own_actions and bool(effective_actions)

    # Non-numeric prompts win when they start no later than a numeric verb.
    if task_kinds:
        first_numeric = action_matches[0][0] if action_matches else None
        first_task = task_matches[0][0] if task_matches else None
        if not own_actions or (
            first_task is not None
            and (first_numeric is None or first_task <= first_numeric)
        ):
            return {
                "intent": "non_numeric",
                "task_kind": task_kinds[0],
                "task_kinds": task_kinds,
                "action": None,
                "actions": own_actions,
                "categories": categories,
                "category_matches": category_matches,
                "inherited_action": False,
            }

    if effective_actions:
        primary = effective_actions[0]
        if primary == "calculate":
            task_kind = "numeric_calculation"
        else:
            task_kind = "numeric_measurement"
        if categories:
            return {
                "intent": "numeric",
                "task_kind": task_kind,
                "task_kinds": [task_kind],
                "action": primary,
                "actions": effective_actions,
                "categories": categories,
                "category_matches": category_matches,
                "inherited_action": inherited,
            }
        if primary in ("plot", "report"):
            return {
                "intent": "non_numeric",
                "task_kind": "report",
                "task_kinds": ["report"],
                "action": primary,
                "actions": effective_actions,
                "categories": [],
                "category_matches": [],
                "inherited_action": inherited,
            }
        return {
            "intent": "none",
            "task_kind": None,
            "task_kinds": [],
            "action": primary,
            "actions": effective_actions,
            "categories": [],
            "category_matches": [],
            "inherited_action": inherited,
        }
    return {
        "intent": "none",
        "task_kind": None,
        "task_kinds": [],
        "action": None,
        "actions": [],
        "categories": categories,
        "category_matches": category_matches,
        "inherited_action": False,
    }


def _extract_node(text, category, category_matches):
    raw = str(text or "")
    symbols = []
    for pattern, node in _NODE_SYMBOL_PATTERNS:
        for match in re.finditer(pattern, raw):
            token = _normalize_match_label(match.group(0))
            if node:
                symbols.append(node)
            else:
                symbols.append(token)
    if category == "voltage_gain" and _RATIO_NODE_RE.search(raw):
        return "Vout/Vin"
    if symbols:
        return symbols[0]
    if category in (
        "branch_current",
        "dc_operating_point",
        "power",
        "node_voltage",
    ):
        current_match = _CURRENT_SYMBOL_RE.search(raw)
        if current_match and category != "node_voltage":
            return current_match.group(0)
    for match in _ROLE_NODE_RE.finditer(raw):
        role = (match.group(1) or match.group(2) or "").lower()
        if not role:
            continue
        phrase = match.group(0)
        if category == "power" and not re.search(r"(?i)\bpower\b", phrase):
            continue
        if category in ("node_voltage", "output_voltage_swing") and re.search(
            r"(?i)\bcurrent\b", phrase
        ):
            continue
        # Avoid treating the circuit name in "common-source amplifier" as a node.
        if re.search(
            r"(?i)\bcommon[- ]" + re.escape(role), raw[max(0, match.start() - 8) : match.end()]
        ):
            continue
        return role
    if category_matches and category_matches[0].get("generic"):
        return CATEGORY_DEFINITIONS[category].get("default_node")
    return CATEGORY_DEFINITIONS[category].get("default_node")


def _resolve_unit(text, category):
    explicit = _parse_explicit_unit(text)
    if explicit:
        return explicit
    return CATEGORY_DEFINITIONS[category]["default_unit"]


def _circuit_ref_for_requirement(unit, text, circuits, active_circuit):
    """Return (figure_ref, figure_key, ambiguity_reason, new_active_circuit)."""
    refs = dc.find_figure_refs(text)
    unique_refs = []
    seen = set()
    for ref in refs:
        ref_key = (str(ref.get("number") or ""), str(ref.get("suffix") or "").lower())
        if ref_key in seen:
            continue
        seen.add(ref_key)
        unique_refs.append(ref)
    if len(unique_refs) > 1:
        return None, None, "ambiguous_figure_reference", active_circuit
    if len(unique_refs) == 1:
        matches = (
            dc._resolve_figure_ref_circuits(
                unique_refs,
                circuits,
                unit.get("section_id"),
                unit.get("experiment"),
            )
            if circuits
            else []
        )
        if len(matches) > 1:
            return None, None, "ambiguous_figure_reference", active_circuit
        if len(matches) == 1:
            circuit = matches[0]
            return (
                circuit.get("figure_ref") or unique_refs[0]["ref"],
                es._circuit_lookup_key(circuit),
                None,
                circuit,
            )
        return unique_refs[0]["ref"], None, None, active_circuit
    if active_circuit is not None:
        return (
            active_circuit.get("figure_ref"),
            es._circuit_lookup_key(active_circuit),
            None,
            active_circuit,
        )
    return None, None, None, active_circuit


def _record_id_factory():
    counts = defaultdict(int)

    def next_id(prefix, page, order, suffix):
        base = f"{prefix}:p{page}:o{order}:{suffix}"
        counts[base] += 1
        if counts[base] == 1:
            return base
        return f"{base}:{counts[base]}"
    return next_id


def _make_record_evidence(
    page,
    text,
    figure_ref,
    evidence_type,
    confidence,
    ambiguity_reason,
    requires_confirmation,
):
    return dc.make_evidence(
        page,
        text,
        figure_ref,
        evidence_type,
        confidence,
        ambiguity_reason,
        requires_confirmation,
    )


def _scope_record_fields(scope, scope_clause, clause_text, *, task_record=False):
    clause = scope_clause or {}
    kind = clause.get("scope_kind") or "operative"
    conditional = bool(clause.get("conditional") or kind == "conditional")
    if task_record:
        operative = bool(clause.get("operative", True)) and not conditional
        auto_applicable = False
    else:
        operative = bool(
            clause.get("operative", True)
            if kind in ("operative", "restriction")
            else False
        ) and not conditional
        auto_applicable = bool(
            kind == "operative"
            and not conditional
            and not clause.get("negated")
            and not clause.get("restriction")
        )
    fields = {
        "scope_kind": kind,
        "scope_kinds": list((scope or {}).get("scope_kinds") or []),
        "sentence_scope_kind": (scope or {}).get("scope_kind"),
        "scope_clause_text": clause_text,
        "operative": operative,
        "auto_applicable": auto_applicable,
        "conditional": conditional,
        "condition_text": clause.get("condition_text") if conditional else None,
        "condition_polarity": clause.get("condition_polarity") if conditional else None,
        "condition_marker": clause.get("condition_marker") if conditional else None,
        "optional": bool(clause.get("optional")),
        "restriction": bool(clause.get("restriction")),
        "restriction_bounds": list(clause.get("restriction_bounds") or []),
        "preserved_targets": list((scope or {}).get("preserved_targets") or []),
        "negated_targets": list((scope or {}).get("negated_targets") or []),
        "scope_warnings": list((scope or {}).get("warnings") or []),
        "scope_restrictions": list((scope or {}).get("restrictions") or []),
    }
    return fields, conditional, kind


def _build_numeric_record(
    *,
    unit,
    text,
    category_match,
    classification,
    figure_ref,
    figure_key,
    figure_ambiguity,
    conditions,
    conditions_explicit,
    conditions_inherited,
    parent_context,
    pending_local,
    next_id,
    clause_text=None,
    scope=None,
    scope_clause=None,
):
    category = category_match["category"]
    node = _extract_node(clause_text or text, category, [category_match])
    unit_label = _resolve_unit(clause_text or text, category)
    inherited = bool(classification.get("inherited_action"))
    multiple_categories = len(classification.get("categories") or []) > 1
    generic = bool(category_match.get("generic"))
    scope_fields, conditional, clause_scope_kind = _scope_record_fields(
        scope, scope_clause, clause_text or text, task_record=False
    )
    if figure_ambiguity:
        ambiguity_reason = figure_ambiguity
    elif conditional:
        ambiguity_reason = "conditional_instruction"
    elif generic:
        ambiguity_reason = None
    else:
        ambiguity_reason = None
    requires = bool(ambiguity_reason)
    if conditional:
        requires = True
    if inherited:
        evidence_type = "context_propagated_requirement"
        confidence = 0.86
        base_explicit = 0.86
    elif classification.get("task_kind") == "numeric_calculation":
        evidence_type = "explicit_calculation_requirement"
        confidence = 0.9
        base_explicit = 0.9
    else:
        evidence_type = "explicit_measurement_requirement"
        confidence = 0.9 if multiple_categories else 0.94
        base_explicit = 0.9 if multiple_categories else 0.94
    if generic:
        confidence = min(confidence, 0.84)
    if figure_ambiguity:
        confidence = 0.55
    if conditional:
        evidence_type = "conditional_measurement_requirement"
        confidence = min(confidence, 0.55)
    if clause_scope_kind == "restriction":
        evidence_type = "restricted_measurement_requirement"
        confidence = min(confidence, 0.78)
    evidence = _make_record_evidence(
        unit.get("page", 1),
        text,
        figure_ref,
        evidence_type,
        confidence,
        ambiguity_reason,
        requires,
    )
    profile = dc.make_confidence_profile(
        explicit=base_explicit,
        derived=0.86 if conditions_inherited else None,
        ambiguous=0.55 if (requires or conditional or figure_ambiguity) else None,
        conflicting=None,
        overall=confidence,
        method="measurement_requirement",
    )
    record = {
        "id": next_id(
            "requirement",
            unit.get("page", 1),
            unit.get("order", 0),
            category,
        ),
        "record_type": "measurement_requirement",
        "intent": "numeric",
        "task_kind": classification.get("task_kind")
        or ("numeric_calculation" if classification.get("action") == "calculate" else "numeric_measurement"),
        "task_kinds": list(classification.get("task_kinds") or []),
        "category": category,
        "quantity": category,
        "quantity_label": category_match.get("label")
        or CATEGORY_DEFINITIONS[category]["label"],
        "node": node,
        "unit": unit_label,
        "action": classification.get("action"),
        "actions": list(classification.get("actions") or []),
        "conditions": dict(conditions),
        "conditions_explicit": list(conditions_explicit),
        "conditions_inherited": list(conditions_inherited),
        "condition_source_text": parent_context.get("text") if parent_context else None,
        "numeric_result_required": True,
        "inferred_from_generic_word": generic,
        "figure_ref": figure_ref,
        "figure_key": figure_key,
        "source_page": unit.get("page", 1),
        "source_text": text,
        "context_source_page": parent_context.get("page") if parent_context else None,
        "context_source_text": parent_context.get("text") if parent_context else None,
        "evidence_type": evidence_type,
        "confidence": confidence,
        "confidence_profile": profile,
        "ambiguity_reason": ambiguity_reason,
        "requires_instructor_confirmation": requires,
        "evidence": [evidence],
    }
    record.update(scope_fields)
    dc.ensure_evidence_fields(record, [evidence])
    return record


def _build_non_numeric_record(
    *,
    unit,
    text,
    classification,
    figure_ref,
    figure_key,
    figure_ambiguity,
    conditions,
    conditions_explicit,
    conditions_inherited,
    parent_context,
    next_id,
    clause_text=None,
    scope=None,
    scope_clause=None,
):
    task_kind = classification.get("task_kind") or "report"
    related = list(dict.fromkeys(classification.get("categories") or []))
    scope_fields, conditional, clause_scope_kind = _scope_record_fields(
        scope, scope_clause, clause_text or text, task_record=True
    )
    if conditional:
        ambiguity_reason = "conditional_instruction"
    else:
        ambiguity_reason = figure_ambiguity
    requires = bool(ambiguity_reason)
    if conditional:
        requires = True
    inherited = bool(classification.get("inherited_action"))
    if inherited:
        evidence_type = "context_propagated_task"
        confidence = 0.84
        base_explicit = 0.84
    else:
        evidence_type = f"explicit_{task_kind}_task"
        confidence = 0.9
        base_explicit = 0.9
    if figure_ambiguity:
        confidence = 0.55
    if conditional:
        evidence_type = f"conditional_{task_kind}_task"
        confidence = min(confidence, 0.55)
    evidence = _make_record_evidence(
        unit.get("page", 1),
        text,
        figure_ref,
        evidence_type,
        confidence,
        ambiguity_reason,
        requires,
    )
    profile = dc.make_confidence_profile(
        explicit=base_explicit,
        derived=0.84 if conditions_inherited else None,
        ambiguous=0.55 if (requires or conditional or figure_ambiguity) else None,
        conflicting=None,
        overall=confidence,
        method="non_numeric_task",
    )
    record = {
        "id": next_id(
            "task",
            unit.get("page", 1),
            unit.get("order", 0),
            task_kind,
        ),
        "record_type": "non_numeric_task",
        "intent": "non_numeric",
        "task_kind": task_kind,
        "task_kinds": list(classification.get("task_kinds") or [task_kind]),
        "category": None,
        "quantity": None,
        "quantity_label": None,
        "related_categories": related,
        "node": None,
        "unit": None,
        "action": classification.get("action"),
        "actions": list(classification.get("actions") or []),
        "conditions": dict(conditions),
        "conditions_explicit": list(conditions_explicit),
        "conditions_inherited": list(conditions_inherited),
        "condition_source_text": parent_context.get("text") if parent_context else None,
        "numeric_result_required": False,
        "figure_ref": figure_ref,
        "figure_key": figure_key,
        "source_page": unit.get("page", 1),
        "source_text": text,
        "context_source_page": parent_context.get("page") if parent_context else None,
        "context_source_text": parent_context.get("text") if parent_context else None,
        "evidence_type": evidence_type,
        "confidence": confidence,
        "confidence_profile": profile,
        "ambiguity_reason": ambiguity_reason,
        "requires_instructor_confirmation": requires,
        "evidence": [evidence],
    }
    record.update(scope_fields)
    dc.ensure_evidence_fields(record, [evidence])
    return record


def _is_list_marker(text):
    return bool(_LIST_MARKER_RE.fullmatch(str(text or "")))


def _is_colon_parent(text):
    raw = str(text or "").strip()
    if not _PARENT_COLON_RE.search(raw):
        return False
    if _MEASUREMENT_HEADING_RE.match(raw):
        return True
    if _FOLLOWING_RE.search(raw):
        return True
    return bool(_find_numeric_actions(raw))


def _parent_actions(text):
    actions = _find_numeric_actions(text)
    if actions:
        return actions
    if _MEASUREMENT_HEADING_RE.match(str(text or "")):
        return ["measure"]
    return ["measure"]


def extract_measurement_requirements(
    source,
    *,
    document_result=None,
    page=None,
):
    """Extract measurement requirements and non-numeric tasks from a handout."""
    pages = dc.normalize_pages(source)
    if document_result is None:
        document_result = dc.resolve_component_values(pages)
    circuits = [
        circuit
        for circuit in (document_result.get("circuits") or [])
        if isinstance(circuit, dict)
    ]
    units, _headings, _tables, _lines = dc.extract_units(pages)
    if isinstance(source, str) and page is not None:
        for unit in units:
            unit["page"] = int(page)
    signal_state = _signal_state_by_unit(units)
    next_id = _record_id_factory()

    numeric_records = []
    non_numeric_records = []
    scope_findings = []
    warnings_out = []
    pending = None
    active_circuit = None
    previous_definition = None
    ordered_circuits = sorted(
        circuits, key=lambda item: int(item.get("order", 0) or 0)
    )

    for unit in units:
        text = str(unit.get("text") or "").strip()
        if not text:
            continue
        if unit.get("kind") == "bullet":
            text = re.sub(r"^[-*•]\s+", "", text).strip()
        if not text:
            continue
        if _is_list_marker(text):
            continue
        page_number = int(unit.get("page", 1))
        order = int(unit.get("order", 0) or 0)
        # Figure definitions determine the default active circuit.
        latest = None
        for circuit in ordered_circuits:
            if int(circuit.get("order", 0) or 0) <= order:
                latest = circuit
        if latest is not None and latest is not previous_definition:
            previous_definition = latest
            active_circuit = latest
        anchor = es._variant_anchor_circuit(unit, circuits) if circuits else None
        if anchor is not None:
            active_circuit = anchor

        if unit.get("kind") != "bullet" and pending is not None:
            pending = None

        figure_ref, figure_key, figure_ambiguity, active_after = (
            _circuit_ref_for_requirement(unit, text, circuits, active_circuit)
        )
        if active_after is not None:
            active_circuit = active_after
        if figure_ref and figure_key and active_circuit is None:
            active_circuit = next(
                (
                    circuit
                    for circuit in circuits
                    if es._circuit_lookup_key(circuit) == figure_key
                ),
                None,
            )

        local_conditions, local_explicit = _local_conditions(text)

        if _is_colon_parent(text):
            # Start a propagated list context; the parent line itself is not a
            # measurement record because it names no quantity.
            inherited_conditions, _inherited = _merge_conditions(
                signal_state.get(id(unit), {}),
                None,
                local_conditions,
                local_explicit,
            )
            pending = {
                "actions": _parent_actions(text),
                "page": page_number,
                "text": text,
                "figure_ref": figure_ref,
                "figure_key": figure_key,
                "figure_ambiguity": figure_ambiguity,
                "conditions": local_conditions,
                "merged_conditions": inherited_conditions,
            }
            continue

        inherited_actions = None
        parent_context = None
        parent_conditions = {}
        if pending is not None and unit.get("kind") == "bullet":
            inherited_actions = pending["actions"]
            parent_context = {
                "page": pending["page"],
                "text": pending["text"],
            }
            parent_conditions = dict(pending.get("conditions") or {})
            if not figure_ref and not figure_ambiguity:
                figure_ref = pending.get("figure_ref")
                figure_key = pending.get("figure_key")
                figure_ambiguity = pending.get("figure_ambiguity")

        scope = scope_engine.analyze_instruction_scope(
            text, page=page_number, figure_ref=figure_ref
        )
        for warning in scope.get("warnings") or []:
            warnings_out.append(
                {
                    **warning,
                    "source_page": page_number,
                    "source_text": text,
                    "figure_ref": figure_ref,
                }
            )

        def record_scope_finding(clause):
            finding = dict(clause)
            finding["source_page"] = page_number
            finding["source_text"] = text
            finding["figure_ref"] = figure_ref
            finding_ambiguity = clause.get("reason")
            finding_requires = bool(clause.get("requires_instructor_confirmation"))
            finding_evidence = dc.make_evidence(
                page_number,
                text,
                figure_ref,
                "instruction_scope",
                clause.get("confidence", 0.9),
                finding_ambiguity,
                finding_requires,
            )
            finding["evidence"] = [finding_evidence]
            finding["evidence_type"] = finding_evidence["evidence_type"]
            finding["confidence"] = finding_evidence["confidence"]
            finding["ambiguity_reason"] = finding_evidence["ambiguity_reason"]
            finding["requires_instructor_confirmation"] = finding_evidence[
                "requires_instructor_confirmation"
            ]
            dc.ensure_evidence_fields(finding, [finding_evidence])
            scope_findings.append(finding)

        entries = []
        for clause in scope.get("clauses") or []:
            kind = clause.get("scope_kind")
            if kind in (
                "operative",
                "comparison",
                "design",
                "discussion",
                "conditional",
            ):
                entries.append((clause, kind))
            elif kind == "restriction":
                trial_text = (
                    clause.get("action_text") or clause.get("text") or text
                ).strip()
                trial = classify_requirement_text(
                    trial_text, inherited_actions=inherited_actions
                )
                if not clause.get("negated") and trial.get("intent") != "none":
                    entries.append((clause, kind))
                else:
                    record_scope_finding(clause)
            else:
                record_scope_finding(clause)
        if not entries:
            if pending is not None and unit.get("kind") != "bullet":
                pending = None
            continue

        for clause, kind in entries:
            clause_text = (
                clause.get("action_text") or clause.get("text") or text
            ).strip()
            if not clause_text:
                continue
            classification = classify_requirement_text(
                clause_text, inherited_actions=inherited_actions
            )
            intent = classification.get("intent")
            if intent == "none":
                continue
            clause_conditions, clause_explicit = _local_conditions(clause_text)
            conditions, inherited_condition_keys = _merge_conditions(
                signal_state.get(id(unit), {}),
                parent_conditions,
                clause_conditions,
                clause_explicit,
            )
            inherited_condition_keys = sorted(
                set(inherited_condition_keys)
                | {key for key in parent_conditions if key in conditions}
            )
            if intent == "numeric":
                category_matches = classification.get("category_matches") or []
                for category_match in category_matches:
                    numeric_records.append(
                        _build_numeric_record(
                            unit=unit,
                            text=text,
                            category_match=category_match,
                            classification=classification,
                            figure_ref=figure_ref,
                            figure_key=figure_key,
                            figure_ambiguity=figure_ambiguity,
                            conditions=conditions,
                            conditions_explicit=clause_explicit,
                            conditions_inherited=inherited_condition_keys,
                            parent_context=parent_context,
                            pending_local=parent_conditions,
                            next_id=next_id,
                            clause_text=clause_text,
                            scope=scope,
                            scope_clause=clause,
                        )
                    )
            else:
                non_numeric_records.append(
                    _build_non_numeric_record(
                        unit=unit,
                        text=text,
                        classification=classification,
                        figure_ref=figure_ref,
                        figure_key=figure_key,
                        figure_ambiguity=figure_ambiguity,
                        conditions=conditions,
                        conditions_explicit=clause_explicit,
                        conditions_inherited=inherited_condition_keys,
                        parent_context=parent_context,
                        next_id=next_id,
                        clause_text=clause_text,
                        scope=scope,
                        scope_clause=clause,
                    )
                )
        # A non-bullet line consumes any pending bullet context.
        if unit.get("kind") != "bullet":
            pending = None

    by_category = {category: [] for category in REQUIREMENT_CATEGORIES}
    for record in numeric_records:
        by_category.setdefault(record["category"], []).append(record)
    discussion_tasks = [
        record
        for record in non_numeric_records
        if record["task_kind"] == "discussion"
    ]
    comparison_tasks = [
        record
        for record in non_numeric_records
        if record["task_kind"] == "comparison"
    ]
    design_tasks = [
        record
        for record in non_numeric_records
        if record["task_kind"] == "design"
    ]
    other_tasks = [
        record
        for record in non_numeric_records
        if record["task_kind"] not in ("discussion", "comparison", "design")
    ]
    return {
        "measurement_requirements": numeric_records,
        "requirements": numeric_records,
        "requirements_by_category": by_category,
        "discussion_tasks": discussion_tasks,
        "comparison_tasks": comparison_tasks,
        "design_tasks": design_tasks,
        "non_numeric_tasks": non_numeric_records,
        "report_tasks": other_tasks,
        "counts": {
            "numeric_requirements": len(numeric_records),
            "by_category": {
                category: len(items) for category, items in by_category.items()
            },
            "discussion_tasks": len(discussion_tasks),
            "comparison_tasks": len(comparison_tasks),
            "design_tasks": len(design_tasks),
            "report_tasks": len(other_tasks),
            "non_numeric_tasks": len(non_numeric_records),
        },
        "categories": list(REQUIREMENT_CATEGORIES),
        "scope_findings": scope_findings,
        "warnings": warnings_out,
        "restrictions": [
            {
                **bound,
                "source_page": finding.get("source_page"),
                "source_text": finding.get("source_text"),
                "figure_ref": finding.get("figure_ref"),
            }
            for finding in scope_findings
            for bound in (finding.get("restriction_bounds") or [])
        ],
        "category_definitions": {
            key: dict(value) for key, value in CATEGORY_DEFINITIONS.items()
        },
        "evidence_fields": list(dc.EVIDENCE_FIELDS),
        "result_leak_keys_forbidden": sorted(RESULT_LEAK_KEYS),
        "document_context": document_result,
    }


def extract_requirements_from_text(
    text,
    *,
    page=1,
    base_conditions=None,
):
    """Convenience wrapper for a single text block (no document figures)."""
    result = extract_measurement_requirements(
        [str(text or "")], page=page, document_result={"circuits": []}
    )
    if base_conditions:
        filtered = {
            key: value
            for key, value in base_conditions.items()
            if key not in _CONDITION_METADATA_KEYS
        }
        for record in (
            result["measurement_requirements"] + result["non_numeric_tasks"]
        ):
            for key, value in filtered.items():
                record["conditions"].setdefault(key, value)
    if page is not None:
        for record in (
            result["measurement_requirements"] + result["non_numeric_tasks"]
        ):
            evidence = record["evidence"][0]
            evidence["source_page"] = int(page)
            record["source_page"] = int(page)
            dc.ensure_evidence_fields(record, record["evidence"])
    return result


def analyze_measurement_requirements(source, **kwargs):
    return extract_measurement_requirements(source, **kwargs)


extract_requirements = extract_measurement_requirements

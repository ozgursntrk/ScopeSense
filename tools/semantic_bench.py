#!/usr/bin/env python
"""Deterministic Phase 2 semantic benchmark for ScopeSense.

The benchmark contains 150+ unique English/Turkish instruction cases plus
multi-page synthetic handout scenarios.  It evaluates four extraction layers:

* signal generator settings and unit conversions
* experiment variants (component/condition changes, abstention, figures)
* measurement requirements and non-numeric task separation
* document component values (auto-fill precision/recall, wrong auto-fill)

Metrics are reported separately for precision, recall, wrong auto-fill rate,
correct figure association and abstention.  Local real PDFs under ``tmp/input``
are executed as a smoke/coverage check without embedding handout-specific
answers in this tool.

Usage::

    python tools/semantic_bench.py
    python tools/semantic_bench.py --json tmp/semantic_bench.json --md tmp/semantic_bench.md
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lab import document_context as dc  # noqa: E402
from lab import experiment_semantics as es  # noqa: E402
from lab import measurement_requirements as mr  # noqa: E402

# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _fmt_num(value):
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "true" if value else "false"
    try:
        return f"{round(float(value), 6):g}"
    except (TypeError, ValueError):
        return str(value)


def _claim_value(field, value):
    if field == "relative_change" and isinstance(value, dict):
        return f"factor:{_fmt_num(value.get('factor'))}"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _fmt_num(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, ensure_ascii=True)
    return str(value)


def _value_matches(actual, expected):
    if expected is None:
        return actual is None
    if isinstance(expected, bool):
        return actual is expected
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        if isinstance(actual, bool) or not isinstance(actual, (int, float)):
            return False
        return math.isclose(float(actual), float(expected), rel_tol=1e-5, abs_tol=1e-6)
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        return all(
            key in actual and _value_matches(actual[key], value)
            for key, value in expected.items()
        )
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            return False
        return all(
            _value_matches(left, right) for left, right in zip(actual, expected)
        )
    return actual == expected


def _claim_counter(keys):
    return Counter(keys)


def _counts_diff(expected, predicted):
    return (
        sum((expected & predicted).values()),
        sum((predicted - expected).values()),
        sum((expected - predicted).values()),
    )


def _signal_claim_keys(records):
    fields = (
        "waveform",
        "frequency_hz",
        "peak_voltage_v",
        "vpp_v",
        "rms_voltage_v",
        "unqualified_voltage_v",
        "dc_offset_v",
        "duty_cycle_percent",
        "phase_deg",
        "positive_supply_v",
        "negative_supply_v",
        "source_resistance_ohm",
        "source_high_impedance",
        "load_resistance_ohm",
        "relative_change",
    )
    keys = []
    for index, record in enumerate(records or []):
        for field in fields:
            value = record.get(field)
            if value in (None, [], {}):
                continue
            if field == "source_high_impedance" and not value:
                continue
            keys.append(f"r{index}:{field}={_claim_value(field, value)}")
    return _claim_counter(keys)


def _expected_signal_claim_keys(expected_records):
    keys = []
    for index, expected_record in enumerate(expected_records or []):
        fields = expected_record.get("fields") or {}
        for field, value in fields.items():
            if value is None:
                continue
            if isinstance(value, bool) and not value:
                continue
            keys.append(f"r{index}:{field}={_claim_value(field, value)}")
    return _claim_counter(keys)


def _variant_action_keys(variant):
    keys = []
    for component, value in sorted((variant.get("component_overrides") or {}).items()):
        keys.append(f"override:{component}={value}")
    for component in sorted(set(variant.get("component_removals") or [])):
        keys.append(f"remove:{component}")
    condition_changes = variant.get("condition_changes") or {}
    for key, value in sorted(condition_changes.items()):
        if key == "frequency_hz" and isinstance(value, dict):
            if value.get("sweep") is not None:
                sweep = ",".join(_fmt_num(item) for item in value.get("sweep") or [])
                keys.append(f"cond:frequency_sweep={sweep}")
            else:
                start = value.get("from")
                end = value.get("to")
                if start is not None:
                    keys.append(f"cond:frequency_hz={_fmt_num(start)}->{_fmt_num(end)}")
                else:
                    keys.append(f"cond:frequency_hz={_fmt_num(end)}")
        elif key == "load_resistance_ohm" and isinstance(value, dict):
            keys.append(f"cond:load_resistance_ohm={_fmt_num(value.get('to'))}")
        elif key == "input_amplitude" and isinstance(value, dict):
            if value.get("factor") is not None:
                keys.append(
                    f"cond:input_amplitude_factor={_fmt_num(value.get('factor'))}"
                )
            else:
                keys.append(
                    "cond:input_amplitude="
                    f"{value.get('direction')}:{value.get('stop_condition')}"
                )
        else:
            keys.append(f"cond:{key}={_claim_value(key, value)}")
    return sorted(keys)


def _variant_claim_keys(variants):
    keys = []
    for variant in variants or []:
        keys.extend(_variant_action_keys(variant))
    return _claim_counter(keys)


def _variant_auto_claim_keys(variants):
    keys = []
    for variant in variants or []:
        if not variant.get("auto_applicable"):
            continue
        figure = variant.get("base_figure_ref") or "None"
        for key in _variant_action_keys(variant):
            keys.append(f"{figure}|{key}")
    return _claim_counter(keys)


def _expected_variant_claim_keys(variants):
    keys = []
    for variant in variants or []:
        keys.extend(_variant_action_keys(variant))
    return _claim_counter(keys)


def _expected_variant_auto_claim_keys(variants):
    keys = []
    for variant in variants or []:
        if not variant.get("auto_applicable"):
            continue
        figure = variant.get("base_figure_ref") or "None"
        for key in _variant_action_keys(variant):
            keys.append(f"{figure}|{key}")
    return _claim_counter(keys)


def _requirement_tokens(categories=None, task_kind=None, task_kinds=None, related_categories=None):
    tokens = []
    for category in categories or []:
        tokens.append(f"num:{category}")
    kinds = []
    if task_kind:
        kinds.append(task_kind)
    for kind in task_kinds or []:
        if kind not in kinds:
            kinds.append(kind)
    for kind in kinds:
        tokens.append(f"task:{kind}")
    return _claim_counter(tokens)


def _predicted_requirement_tokens(result):
    tokens = []
    for record in result.get("measurement_requirements") or []:
        tokens.append(f"num:{record.get('category')}")
    for record in result.get("non_numeric_tasks") or []:
        tokens.append(f"task:{record.get('task_kind')}")
    return _claim_counter(tokens)


# ---------------------------------------------------------------------------
# Signal-setting cases
# ---------------------------------------------------------------------------

_WAVEFORM_SPECS = {
    "sine": ("sine", "sinüzoidal", math.sqrt(2.0)),
    "square": ("square", "kare", 1.0),
    "triangle": ("triangle", "üçgen", math.sqrt(3.0)),
}


def _expected_waveform_record(waveform, frequency_hz, vpp):
    crest_rms = {"sine": math.sqrt(2.0), "square": 1.0, "triangle": math.sqrt(3.0)}[
        waveform
    ]
    peak = vpp / 2.0
    rms = peak / crest_rms
    return {
        "fields": {
            "waveform": waveform,
            "frequency_hz": frequency_hz,
            "vpp_v": round(vpp, 9),
            "peak_voltage_v": round(peak, 9),
            "rms_voltage_v": round(rms, 9),
        },
        "requires": False,
    }


def build_signal_cases():
    cases = []
    used = set()

    def add(case_id, language, text, expected_records, tags, **extra):
        if text in used:
            return
        used.add(text)
        expected = {
            "records_count": len(expected_records),
            "records": expected_records,
        }
        expected.update(extra.pop("expected_extra", {}))
        case = {
            "id": case_id,
            "suite": "signal",
            "language": language,
            "tags": tags,
            "text": text,
            "expected": expected,
        }
        case.update(extra)
        cases.append(case)

    en_waveforms = [
        ("sine", "sine"),
        ("sine", "sinusoidal"),
        ("square", "square"),
        ("triangle", "triangle"),
    ]
    frequencies = [("100 Hz", 100.0), ("1 kHz", 1000.0), ("2.5 kHz", 2500.0)]
    amplitudes = [("10 mVpp", 0.01), ("200 mVpp", 0.2), ("2 Vpp", 2.0)]
    en_templates = [
        "Apply a {freq} {wave} input of {amp}.",
        "Set the function generator to a {freq} {wave} signal with {amp} amplitude.",
        "Drive the circuit with a {freq} {wave} waveform at {amp}.",
    ]
    index = 0
    for waveform, word in en_waveforms:
        for freq_text, freq_value in frequencies:
            for amp_text, amp_value in amplitudes:
                template = en_templates[index % len(en_templates)]
                index += 1
                text = template.format(freq=freq_text, wave=word, amp=amp_text)
                expected = _expected_waveform_record(
                    waveform, freq_value, amp_value
                )
                add(
                    f"signal-en-wave-{index:03d}",
                    "en",
                    text,
                    [expected],
                    ["waveform", "conversion", "frequency", "amplitude"],
                )

    tr_waveforms = [
        ("sine", "sinüzoidal"),
        ("square", "kare"),
        ("triangle", "üçgen"),
    ]
    tr_frequencies = [("500 Hz", 500.0), ("2 kHz", 2000.0)]
    tr_amplitudes = [("100 mVpp", 0.1), ("1 Vpp", 1.0)]
    index = 0
    for waveform, word in tr_waveforms:
        for freq_text, freq_value in tr_frequencies:
            for amp_text, amp_value in tr_amplitudes:
                index += 1
                text = f"Bir {freq_text} {word} giriş {amp_text} uygulayın."
                expected = _expected_waveform_record(
                    waveform, freq_value, amp_value
                )
                add(
                    f"signal-tr-wave-{index:03d}",
                    "tr",
                    text,
                    [expected],
                    ["waveform", "conversion", "frequency", "amplitude"],
                )

    rms_cases = [
        ("Set the function generator to 2 Vrms at 500 Hz.", 2.0, 500.0),
        ("Apply 1 Vrms at 1 kHz.", 1.0, 1000.0),
        ("Set the generator to 0.5 Vrms at 250 Hz.", 0.5, 250.0),
        ("Apply 3 Vrms at 2 kHz.", 3.0, 2000.0),
        ("Jeneratörü 500 Hz'de 2 Vrms'e ayarlayın.", 2.0, 500.0),
    ]
    for idx, (text, rms, frequency_hz) in enumerate(rms_cases, 1):
        expected_record = {
            "fields": {
                "waveform": None,
                "frequency_hz": frequency_hz,
                "rms_voltage_v": rms,
                "peak_voltage_v": None,
                "vpp_v": None,
            },
            "requires": True,
            "ambiguity_contains": ["waveform_unknown_no_crest_factor_conversion"],
        }
        add(
            f"signal-rms-no-waveform-{idx}",
            "tr" if "Jeneratörü" in text else "en",
            text,
            [expected_record],
            ["unit_conversion", "abstention", "waveform_unknown"],
        )

    supply_cases = [
        ("Use a dual supply of ±15 V.", 15.0, -15.0),
        ("Use a dual supply of ±5 V.", 5.0, -5.0),
        ("Use positive and negative 12 V power supplies.", 12.0, -12.0),
        ("Remember that you are using a bipolar (±5V) power supply.", 5.0, -5.0),
        ("±9 V çift besleme kullanın.", 9.0, -9.0),
        ("Use +15 V and -15 V supplies.", 15.0, -15.0),
    ]
    for idx, (text, positive, negative) in enumerate(supply_cases, 1):
        record = {
            "fields": {
                "positive_supply_v": positive,
                "negative_supply_v": negative,
            },
            "requires": False,
        }
        add(
            f"signal-supply-{idx}",
            "tr" if "besleme" in text else "en",
            text,
            [record],
            ["supply", "unit_conversion"],
        )

    resistance_cases = [
        (
            "Function generator set to high impedance, source resistance 600 Ω, with a 10 kΩ load.",
            {
                "source_resistance_ohm": 600.0,
                "source_high_impedance": True,
                "load_resistance_ohm": 10000.0,
            },
        ),
        (
            "Use a 50 Ω function generator driving a 10kΩ load.",
            {
                "source_resistance_ohm": 50.0,
                "load_resistance_ohm": 10000.0,
            },
        ),
        (
            "Set generator to high-Z (not 50 ohm).",
            {"source_high_impedance": True, "source_resistance_ohm": None},
        ),
        (
            "Remember that the 50 Ω resistor is internal to the function generator and is not in your circuit.",
            {"source_resistance_ohm": 50.0, "source_high_impedance": None},
        ),
    ]
    for idx, (text, fields) in enumerate(resistance_cases, 1):
        add(
            f"signal-resistance-{idx}",
            "en",
            text,
            [{"fields": fields, "requires": False}],
            ["resistance", "high_impedance", "unit_conversion"],
        )

    relative_sequences = [
        (
            "Apply a 1 kHz sinusoidal input of 200 mVpp. Reduce the input amplitude by a factor of ten.",
            1000.0,
            0.2,
            0.02,
            0.1,
        ),
        (
            "Apply a 500 Hz sinusoidal input of 1 Vpp. Reduce the input amplitude by half.",
            500.0,
            1.0,
            0.5,
            0.5,
        ),
        (
            "Apply a 1 kHz sinusoidal input of 500 mVpp. Reduce the input amplitude by 50%.",
            1000.0,
            0.5,
            0.25,
            0.5,
        ),
        (
            "Apply a 1 kHz sinusoidal input of 200 mVpp. Increase the input amplitude by a factor of two.",
            1000.0,
            0.2,
            0.4,
            2.0,
        ),
        (
            "Bir 1 kHz sinüzoidal giriş 200 mVpp uygulayın. Amplitüdü onda birine düşürün.",
            1000.0,
            0.2,
            0.02,
            0.1,
        ),
    ]
    for idx, (text, frequency_hz, first_vpp, second_vpp, factor) in enumerate(
        relative_sequences, 1
    ):
        first = _expected_waveform_record("sine", frequency_hz, first_vpp)
        second = _expected_waveform_record("sine", frequency_hz, second_vpp)
        second["fields"]["relative_change"] = {"factor": factor}
        add(
            f"signal-relative-sequence-{idx}",
            "tr" if "Amplitüdü" in text else "en",
            text,
            [first, second],
            ["relative_amplitude", "stateful_context", "conversion"],
        )

    standalone_relative = [
        ("Reduce the input amplitude by a factor of ten.", 0.1, "reduce"),
        ("Reduce the input amplitude by half.", 0.5, "reduce"),
        ("Amplitüdü onda birine düşürün.", 0.1, "decrease"),
        ("Increase the input amplitude by a factor of two.", 2.0, "increase"),
    ]
    for idx, (text, factor, verb) in enumerate(standalone_relative, 1):
        add(
            f"signal-relative-standalone-{idx}",
            "tr" if "Amplitüdü" in text else "en",
            text,
            [
                {
                    "fields": {
                        "vpp_v": None,
                        "relative_change": {"factor": factor, "verb": verb},
                    },
                    "requires": True,
                    "ambiguity_contains": [
                        "relative_change_without_previous_amplitude"
                    ],
                }
            ],
            ["relative_amplitude", "abstention"],
        )

    ignored_cases = [
        "The measured output is 3.2 Vpp at 1 kHz. Measure the output voltage.",
        "Low Frequency Cutoff Between 100 Hz and 300 Hz",
        "When the input signal either raises the base to approximately 0.7V or falls below - 0.7V from the quiescent point, then the upper or lower transistor turns on and begins to conduct.",
        "This voltage divider supplies the MOSFET gate with a constant dc voltage.",
        "The 120 V AC at 60 Hz from the wall outlet is stepped up (or down) with a transformer to provide the AC input to the bridge.",
    ]
    for idx, text in enumerate(ignored_cases, 1):
        add(
            f"signal-ignored-prose-{idx}",
            "en",
            text,
            [],
            ["ignored", "abstention", "no_answer_leak"],
        )

    return cases


# ---------------------------------------------------------------------------
# Document component-value cases
# ---------------------------------------------------------------------------


def _doc_case(case_id, language, tags, pages, slots, note=None):
    return {
        "id": case_id,
        "suite": "document_values",
        "language": language,
        "tags": list(tags),
        "pages": pages,
        "expected": {"slots": slots},
        "note": note,
    }


def _slot(figure_ref, designator, value):
    return {"figure_ref": figure_ref, "designator": designator, "value": value}


def build_document_cases():
    cases = [
        _doc_case(
            "doc-en-basic-table",
            "en",
            ["table", "unit_conversion"],
            [
                "Experiment 1: RC filter\nFigure 1. RC low-pass filter.\n"
                "Component values for Figure 1\nComponent Value\n"
                "R1 10kΩ\nC1 100nF\nR2 2.2kΩ\n"
            ],
            [
                _slot("Figure 1", "R1", "10k"),
                _slot("Figure 1", "C1", "100n"),
                _slot("Figure 1", "R2", "2.2k"),
            ],
        ),
        _doc_case(
            "doc-tr-basic-table",
            "tr",
            ["table", "turkish", "unit_conversion"],
            [
                "Deney 1: RC filtre\nŞekil 1. RC alçak geçiren filtre.\n"
                "Şekil 1 için bileşen değerleri\nBileşen Değer\n"
                "R1 10 kΩ\nC1 100 nF\n"
            ],
            [
                _slot("Figure 1", "R1", "10k"),
                _slot("Figure 1", "C1", "100n"),
            ],
        ),
        _doc_case(
            "doc-unit-prefixes",
            "en",
            ["table", "unit_conversion"],
            [
                "Experiment 1: Filter\nFigure 1. Filter.\n"
                "Component values for Figure 1\nComponent Value\n"
                "R1 4.7 kΩ\nR2 4700Ω\nC1 0.1uF\nC2 220pF\nR3 1MΩ\n"
            ],
            [
                _slot("Figure 1", "R1", "4.7k"),
                _slot("Figure 1", "R2", "4700"),
                _slot("Figure 1", "C1", "0.1u"),
                _slot("Figure 1", "C2", "220p"),
                _slot("Figure 1", "R3", "1meg"),
            ],
        ),
        _doc_case(
            "doc-unit-header-columns",
            "en",
            ["table", "unit_conversion"],
            [
                "Experiment 1: Filter\nFigure 1. Filter.\n"
                "Component values for Figure 1\nComponent Value Unit\n"
                "R1 4.7 kΩ\nC1 100 nF\n"
            ],
            [
                _slot("Figure 1", "R1", "4.7k"),
                _slot("Figure 1", "C1", "100n"),
            ],
        ),
        _doc_case(
            "doc-cross-page-explicit-ref",
            "en",
            ["cross_page", "table", "explicit_reference"],
            [
                "Experiment 4: Amplifiers\nComponent values for Figure 3\n"
                "Component Value\nR1 2.2kΩ\nC1 10nF\n"
                "Table 2. Component values for Figure 3.\n",
                "Experiment 4: Amplifiers\nFigure 3. Common-source amplifier circuit.\n",
            ],
            [
                _slot("Figure 3", "R1", "2.2k"),
                _slot("Figure 3", "C1", "10n"),
            ],
        ),
        _doc_case(
            "doc-tr-cross-page-explicit-ref",
            "tr",
            ["cross_page", "turkish", "explicit_reference"],
            [
                "Deney 5: Filtre\nŞekil 2 için bileşen değerleri\n"
                "Bileşen Değerleri\nR1 10kΩ\n",
                "Deney 5: Filtre\nŞekil 2. Alçak geçiren filtre devresi.\n",
            ],
            [_slot("Figure 2", "R1", "10k")],
        ),
        _doc_case(
            "doc-inheritance-override",
            "en",
            ["inheritance", "cross_page", "table"],
            [
                "Experiment 1: A\nFigure 1. Base circuit.\n"
                "Component values for Figure 1\nComponent Value\n"
                "R1 10kΩ\nC1 100nF\nR2 2.2kΩ\n",
                "Experiment 2: B\nFigure 2. Modified circuit.\n"
                "Use the component values from Figure 1 except replace R1 with 22kΩ.\n",
            ],
            [
                _slot("Figure 1", "R1", "10k"),
                _slot("Figure 1", "C1", "100n"),
                _slot("Figure 1", "R2", "2.2k"),
                _slot("Figure 2", "R1", "22k"),
                _slot("Figure 2", "C1", "100n"),
                _slot("Figure 2", "R2", "2.2k"),
            ],
        ),
        _doc_case(
            "doc-options-ranges-student-choice",
            "en",
            ["abstention", "choice", "range", "wrong_auto_fill"],
            [
                "Experiment 2: Design\nFigure 1. RC circuit.\n"
                "Component values for Figure 1\nComponent Value\n"
                "R1 10kΩ\nCbyp 10uF or 100uF\n"
                "R2 1kΩ - 10kΩ\nR3 choose a value\n"
            ],
            [
                _slot("Figure 1", "R1", "10k"),
                _slot("Figure 1", "Cbyp", None),
                _slot("Figure 1", "R2", None),
                _slot("Figure 1", "R3", None),
            ],
        ),
        _doc_case(
            "doc-example-banner-rejected",
            "en",
            ["abstention", "example_answer", "wrong_auto_fill"],
            [
                "Experiment 1: Test\nExample answers\nFigure 1. RC circuit.\n"
                "Component values for Figure 1\nComponent Value\n"
                "R1 10kΩ\nC1 100nF\n"
            ],
            [
                _slot("Figure 1", "R1", None),
                _slot("Figure 1", "C1", None),
            ],
        ),
        _doc_case(
            "doc-answer-key-turkish",
            "tr",
            ["abstention", "example_answer", "wrong_auto_fill", "turkish"],
            [
                "Deney 1: Test\nCevaplar:\nŞekil 1. RC devresi.\n"
                "Şekil 1 için bileşen değerleri\nBileşen Değer\n"
                "R1 10kΩ\nC1 100nF\n"
            ],
            [
                _slot("Figure 1", "R1", None),
                _slot("Figure 1", "C1", None),
            ],
        ),
        _doc_case(
            "doc-blank-student-choice",
            "en",
            ["abstention", "student_choice", "wrong_auto_fill"],
            [
                "Experiment 1: Filter\nFigure 1. Filter.\n"
                "Component values for Figure 1\nComponent Value\n"
                "R1 choose a value\nC1 100nF\n"
            ],
            [
                _slot("Figure 1", "R1", None),
                _slot("Figure 1", "C1", "100n"),
            ],
        ),
        _doc_case(
            "doc-duplicate-row-conflict",
            "en",
            ["conflict", "abstention", "wrong_auto_fill"],
            [
                "Experiment 1: Filter\nFigure 1. Filter.\n"
                "Component values for Figure 1\nComponent Value\n"
                "R1 10kΩ\nR1 22kΩ\n"
            ],
            [_slot("Figure 1", "R1", None)],
        ),
        _doc_case(
            "doc-cross-page-conflict-with-valid-component",
            "en",
            ["conflict", "cross_page", "abstention", "wrong_auto_fill"],
            [
                "Experiment 1: Test\nFigure 1. RC circuit.\n"
                "Component values for Figure 1\nComponent Value\n"
                "R1 10kΩ\nC1 100nF\n",
                "Component values for Figure 1\nComponent Value\n"
                "R1 22kΩ\nC1 100nF\n",
            ],
            [
                _slot("Figure 1", "R1", None),
                _slot("Figure 1", "C1", "100n"),
            ],
        ),
        _doc_case(
            "doc-unheaded-proximity-abstains",
            "en",
            ["abstention", "proximity", "wrong_auto_fill"],
            ["Figure 1. RC circuit.\nComponent Value\nR1 10kΩ\n"],
            [_slot("Figure 1", "R1", None)],
        ),
        _doc_case(
            "doc-two-circuits-in-section-abstains",
            "en",
            ["abstention", "ambiguity", "wrong_auto_fill"],
            [
                "Experiment 1: Two filters\nFigure 1. Low-pass filter.\n"
                "Figure 2. High-pass filter.\nComponent Value\nR1 10kΩ\n"
            ],
            [
                _slot("Figure 1", "R1", None),
                _slot("Figure 2", "R1", None),
            ],
        ),
        _doc_case(
            "doc-missing-referenced-figure-abstains",
            "en",
            ["abstention", "missing_figure", "wrong_auto_fill"],
            [
                "Experiment 1: Test\nComponent values for Figure 3 and Figure 9\n"
                "Component Value\nR1 10kΩ\n",
                "Figure 3. Filter circuit.\n",
            ],
            [_slot("Figure 3", "R1", None)],
        ),
        _doc_case(
            "doc-qualified-rows",
            "en",
            ["qualified_rows", "table", "cross_page"],
            [
                "Experiment 6: MOSFETs\n5. Prelab Design Project\n"
                "Component Value\nRi 150Ω\nFor CS Chi2: 100pF\n"
                "For CD Chi2: 0.022uf\nCbyp 0.1uF or 0.047uF\n"
                "Table 3. Fixed component values.\n",
                "Figure 1. Common-source amplifier circuit.\n"
                "Figure 2. Common-drain amplifier circuit.\n",
            ],
            [
                _slot("Figure 1", "Ri", "150"),
                _slot("Figure 1", "Chi2", "100p"),
                _slot("Figure 1", "Cbyp", None),
                _slot("Figure 2", "Ri", "150"),
                _slot("Figure 2", "Chi2", "0.022u"),
                _slot("Figure 2", "Cbyp", None),
            ],
        ),
        _doc_case(
            "doc-same-designator-two-figures",
            "en",
            ["same_designator", "cross_page", "table"],
            [
                "Experiment 1: Pair\nFigure 1. First amplifier.\n"
                "Component values for Figure 1\nComponent Value\n"
                "R1 10kΩ\nC1 100nF\n",
                "Figure 2. Second amplifier.\n"
                "Component values for Figure 2\nComponent Value\n"
                "R1 47kΩ\nC1 220nF\n",
            ],
            [
                _slot("Figure 1", "R1", "10k"),
                _slot("Figure 1", "C1", "100n"),
                _slot("Figure 2", "R1", "47k"),
                _slot("Figure 2", "C1", "220n"),
            ],
        ),
        _doc_case(
            "doc-explicit-table-reference",
            "en",
            ["table", "explicit_reference", "cross_page"],
            [
                "Experiment 2: Filter\nFigure 2. Sallen-Key filter. "
                "Use the values in Table 4.\n",
                "Table 4. Component values.\nComponent Value\n"
                "R1 10kΩ\nC1 10nF\n",
            ],
            [
                _slot("Figure 2", "R1", "10k"),
                _slot("Figure 2", "C1", "10n"),
            ],
        ),
    ]
    return cases


# ---------------------------------------------------------------------------
# Experiment variant cases
# ---------------------------------------------------------------------------

_DEFAULT_BASE_VALUES = {
    "R1": "10k",
    "C1": "100n",
    "Cbyp": "10u",
    "Rload": "1k",
    "R2": "2k",
    "R3": "1k",
}
_DEFAULT_BASE_CONDITIONS = {
    "waveform": "sine",
    "frequency_hz": 1000.0,
    "vpp_v": 0.2,
    "load_resistance_ohm": 1000.0,
}


def _expected_variant(
    status,
    auto_applicable,
    *,
    component_overrides=None,
    component_removals=None,
    condition_changes=None,
    base_figure_ref="Figure 1",
    requires_instructor_confirmation=None,
    ambiguity_contains=None,
):
    item = {
        "status": status,
        "auto_applicable": bool(auto_applicable),
        "component_overrides": dict(component_overrides or {}),
        "component_removals": list(component_removals or []),
        "condition_changes": dict(condition_changes or {}),
        "base_figure_ref": base_figure_ref,
    }
    if requires_instructor_confirmation is not None:
        item["requires_instructor_confirmation"] = bool(
            requires_instructor_confirmation
        )
    if ambiguity_contains:
        item["ambiguity_contains"] = list(ambiguity_contains)
    return item


def _variant_case(
    case_id,
    language,
    tags,
    *,
    text=None,
    document=None,
    expected_variants,
    base_circuit="Figure 1",
    base_values=None,
    base_conditions=None,
):
    case = {
        "id": case_id,
        "suite": "variant",
        "language": language,
        "tags": list(tags),
        "expected": {"variants": expected_variants},
    }
    if document is not None:
        case["document"] = document
    else:
        case["text"] = text
        case["base_circuit"] = base_circuit
        case["base_values"] = dict(
            base_values if base_values is not None else _DEFAULT_BASE_VALUES
        )
        case["base_conditions"] = dict(
            base_conditions
            if base_conditions is not None
            else _DEFAULT_BASE_CONDITIONS
        )
    return case


def build_variant_cases():
    cases = []

    # Explicit component replacements (EN + TR).
    replacements = [
        ("Replace R1 with 4.7k.", "4.7k", "4.7k"),
        ("Replace R1 with 22k.", "22k", "22k"),
        ("Replace R2 with 3.3k.", "3.3k", "3.3k"),
        ("Replace C1 with 220nF.", "220nF", "220n"),
        ("Replace Cbyp with 1uF.", "1uF", "1u"),
        ("Replace Rload with 560Ω.", "560Ω", "560"),
        ("Replace R1 with 1k.", "1k", "1k"),
        ("Replace R2 with 470Ω.", "470Ω", "470"),
        ("Replace C1 with 10nF.", "10nF", "10n"),
    ]
    for idx, (text, _raw, canonical) in enumerate(replacements, 1):
        designator = next(
            token
            for token in ("Cbyp", "R1", "R2", "Rload", "C1")
            if f" {token} " in text
        )
        cases.append(
            _variant_case(
                f"variant-en-replace-{idx}",
                "en",
                ["component", "explicit", "auto_apply"],
                text=text,
                expected_variants=[
                    _expected_variant(
                        "explicit",
                        True,
                        component_overrides={designator: canonical},
                    )
                ],
            )
        )

    tr_replacements = [
        ("R1'i 4.7k ile değiştirin.", "4.7k"),
        ("R1'i 22k ile değiştirin.", "22k"),
        ("R1'i 1k ile değiştirin.", "1k"),
        ("R1'i 470Ω ile değiştirin.", "470"),
        ("C1'i 220nF ile değiştirin.", "220n"),
    ]
    for idx, (text, canonical) in enumerate(tr_replacements, 1):
        designator = "C1" if text.startswith("C1") else "R1"
        cases.append(
            _variant_case(
                f"variant-tr-replace-{idx}",
                "tr",
                ["component", "explicit", "auto_apply", "turkish"],
                text=text,
                expected_variants=[
                    _expected_variant(
                        "explicit",
                        True,
                        component_overrides={designator: canonical},
                    )
                ],
            )
        )

    # Structural changes.
    structural_cases = [
        (
            "Remove the bypass capacitor.",
            _expected_variant("explicit", False, component_removals=["Cbyp"]),
        ),
        (
            "Short circuit R3.",
            _expected_variant(
                "explicit", True, component_overrides={"R3": "0"}
            ),
        ),
        (
            "Disconnect the load.",
            _expected_variant("explicit", False, component_removals=["Rload"]),
        ),
        (
            "Open circuit R3.",
            _expected_variant("explicit", False, component_removals=["R3"]),
        ),
    ]
    for idx, (text, expected_variant) in enumerate(structural_cases, 1):
        cases.append(
            _variant_case(
                f"variant-structural-{idx}",
                "en",
                ["structural", "preserved", "abstention"],
                text=text,
                expected_variants=[expected_variant],
            )
        )

    # Frequency condition changes, sweeps and Turkish.
    frequency_cases = [
        ("Change frequency to 500 Hz.", {"frequency_hz": {"from": 1000.0, "to": 500.0}}),
        ("Change frequency to 2 kHz.", {"frequency_hz": {"from": 1000.0, "to": 2000.0}}),
        ("Change frequency to 10 kHz.", {"frequency_hz": {"from": 1000.0, "to": 10000.0}}),
        ("Set frequency to 250 Hz.", {"frequency_hz": {"from": 1000.0, "to": 250.0}}),
        (
            "Change frequency from 100 Hz to 10 kHz.",
            {"frequency_hz": {"from": 100.0, "to": 10000.0}},
        ),
        (
            "Change the frequency from 500 Hz to 5 kHz.",
            {"frequency_hz": {"from": 500.0, "to": 5000.0}},
        ),
        (
            "Sweep the input frequency at 100 Hz, 1 kHz and 10 kHz.",
            {"frequency_hz": {"sweep": [100.0, 1000.0, 10000.0]}},
        ),
        (
            "Sweep the input frequency from 50 Hz to 20 kHz.",
            {"frequency_hz": {"sweep": [50.0, 20000.0]}},
        ),
        (
            "Frekansı 100 Hz'den 10 kHz'e değiştirin.",
            {"frequency_hz": {"from": 100.0, "to": 10000.0}},
        ),
    ]
    for idx, (text, condition_changes) in enumerate(frequency_cases, 1):
        cases.append(
            _variant_case(
                f"variant-frequency-{idx}",
                "tr" if "Frekansı" in text else "en",
                ["condition_change", "frequency", "preserved", "auto_apply"],
                text=text,
                expected_variants=[
                    _expected_variant(
                        "explicit",
                        True,
                        condition_changes=condition_changes,
                    )
                ],
            )
        )

    # Load changes.
    load_cases = [
        ("Repeat the measurements with a 10kΩ load.", 10000.0, "10k"),
        ("Measure the gain with a 560Ω load.", 560.0, "560"),
        ("Repeat the measurements with a 2.2kΩ load.", 2200.0, "2.2k"),
        ("Measure the output with a 470Ω load.", 470.0, "470"),
        ("Repeat the gain measurement with a 330Ω load.", 330.0, "330"),
    ]
    for idx, (text, load_value, canonical) in enumerate(load_cases, 1):
        cases.append(
            _variant_case(
                f"variant-load-{idx}",
                "en",
                ["condition_change", "load", "preserved", "auto_apply"],
                text=text,
                expected_variants=[
                    _expected_variant(
                        "explicit",
                        True,
                        component_overrides={"Rload": canonical},
                        condition_changes={
                            "load_resistance_ohm": {
                                "from": 1000.0,
                                "to": load_value,
                            }
                        },
                    )
                ],
            )
        )

    # Relative amplitude variants.
    relative_cases = [
        ("Reduce the input amplitude by half.", 0.5),
        ("Reduce the input amplitude by a factor of ten.", 0.1),
        ("Reduce the input amplitude by 20%.", 0.8),
        ("Increase the input amplitude by a factor of two.", 2.0),
        ("Amplitüdü onda birine düşürün.", 0.1),
    ]
    for idx, (text, factor) in enumerate(relative_cases, 1):
        cases.append(
            _variant_case(
                f"variant-relative-{idx}",
                "tr" if "Amplitüdü" in text else "en",
                ["relative_amplitude", "condition_change", "preserved", "auto_apply"],
                text=text,
                expected_variants=[
                    _expected_variant(
                        "explicit",
                        True,
                        condition_changes={
                            "input_amplitude": {
                                "operation": "multiply",
                                "factor": factor,
                            }
                        },
                    )
                ],
            )
        )

    # Preserved constraints and clipping.
    cases.append(
        _variant_case(
            "variant-preserve-constraint",
            "en",
            ["preserved", "condition_change", "auto_apply"],
            text="Change frequency to 2 kHz without changing R1.",
            expected_variants=[
                _expected_variant(
                    "explicit",
                    True,
                    condition_changes={
                        "frequency_hz": {"from": 1000.0, "to": 2000.0}
                    },
                )
            ],
        )
    )
    cases.append(
        _variant_case(
            "variant-preserve-comment",
            "en",
            ["preserved", "component", "auto_apply"],
            text="Replace R1 with 4.7k and keep C1 unchanged.",
            expected_variants=[
                _expected_variant(
                    "explicit",
                    True,
                    component_overrides={"R1": "4.7k"},
                )
            ],
        )
    )
    cases.append(
        _variant_case(
            "variant-clipping-ramp",
            "en",
            ["clipping", "abstention", "preserved"],
            text="Increase Vin until clipping occurs.",
            expected_variants=[
                _expected_variant(
                    "explicit",
                    False,
                    condition_changes={
                        "input_amplitude": {
                            "direction": "increase",
                            "stop_condition": "clipping",
                        }
                    },
                )
            ],
        )
    )

    # Ambiguity / conflict / abstention cases.
    conflict_cases = [
        (
            "variant-conflict-values",
            "Replace R1 with 4.7k and replace R1 with 10k.",
            _expected_variant(
                "ambiguous",
                False,
                requires_instructor_confirmation=True,
                ambiguity_contains=["conflicting_actions:R1"],
            ),
        ),
        (
            "variant-unspecified-value",
            "Replace R1 with a suitable resistor.",
            _expected_variant(
                "suggestion",
                False,
                requires_instructor_confirmation=True,
                ambiguity_contains=["replacement_value_not_explicit"],
            ),
        ),
        (
            "variant-unresolved-remove",
            "Remove the component.",
            None,
        ),
        (
            "variant-keep-conflict",
            "Replace R1 with 4.7k without changing R1.",
            _expected_variant(
                "ambiguous",
                False,
                component_overrides={"R1": "4.7k"},
                requires_instructor_confirmation=True,
                ambiguity_contains=["preserved_R1"],
            ),
        ),
        (
            "variant-load-bank-ambiguous",
            "Replace the load resistor, RL, with a 560Ω and a 27kΩ resistor, and measure the maximum output swing without clipping.",
            _expected_variant(
                "suggestion",
                False,
                requires_instructor_confirmation=True,
                ambiguity_contains=["replacement_value_not_explicit"],
            ),
        ),
    ]
    for case_id, text, expected_variant in conflict_cases:
        cases.append(
            _variant_case(
                case_id,
                "en",
                ["ambiguity", "conflict", "abstention", "wrong_auto_fill"],
                text=text,
                expected_variants=[expected_variant] if expected_variant else [],
            )
        )

    # No variant should be invented for measurement/design instructions.
    for idx, text in enumerate(
        [
            "Measure the voltage gain at 1 kHz.",
            "Design an amplifier with a voltage gain of at least 50.",
        ],
        1,
    ):
        cases.append(
            _variant_case(
                f"variant-ignored-instruction-{idx}",
                "en",
                ["ignored", "abstention", "wrong_auto_fill"],
                text=text,
                expected_variants=[],
            )
        )

    # Multi-page synthetic documents.
    simple_two_figure_pages = [
        "Experiment 1: A\nFigure 1. First circuit.\n"
        "Component values for Figure 1\nComponent Value\nR1 10kΩ\n",
        "Experiment 2: B\nFigure 2. Second circuit.\n"
        "Component values for Figure 2\nComponent Value\nR1 22kΩ\n",
    ]
    cases.append(
        _variant_case(
            "variant-doc-active-from-definition",
            "en",
            ["document", "multi_page", "component", "auto_apply"],
            document=[
                "Experiment 1: RC filter\nFigure 1. RC circuit.\n"
                "Component values for Figure 1\nComponent Value\n"
                "R1 10kΩ\nC1 100nF\n",
                "Replace R1 with 4.7k.\n",
            ],
            expected_variants=[
                _expected_variant(
                    "explicit",
                    True,
                    component_overrides={"R1": "4.7k"},
                    base_figure_ref="Figure 1",
                )
            ],
        )
    )
    cases.append(
        _variant_case(
            "variant-doc-active-anchor-two-experiments",
            "en",
            ["document", "multi_page", "same_designator", "figure_association"],
            document=[
                "Experiment 1: CS amplifier\nFigure 1. Common-source amplifier.\n"
                "Component values for Figure 1\nComponent Value\nR1 10kΩ\nC1 100nF\n"
                "Apply a 1 kHz sinusoidal input of 200 mVpp.\n",
                "Experiment 2: CD amplifier\nFigure 2. Common-drain amplifier.\n"
                "Component values for Figure 2\nComponent Value\nR1 22kΩ\nC1 220nF\n"
                "Apply a 1 kHz sinusoidal input of 200 mVpp.\n",
                "Construct the CS amplifier shown in Figure 1.\nReplace R1 with 4.7k.\n"
                "Construct the CD amplifier shown in Figure 2.\nReplace R1 with 47k.\n",
            ],
            expected_variants=[
                _expected_variant(
                    "explicit",
                    True,
                    component_overrides={"R1": "4.7k"},
                    base_figure_ref="Figure 1",
                ),
                _expected_variant(
                    "explicit",
                    True,
                    component_overrides={"R1": "47k"},
                    base_figure_ref="Figure 2",
                ),
            ],
        )
    )
    cases.append(
        _variant_case(
            "variant-doc-explicit-target-multiref",
            "en",
            ["document", "multi_page", "figure_association", "auto_apply"],
            document=simple_two_figure_pages
            + ["Compared to Figure 1, replace R1 with 4.7k in Figure 2.\n"],
            expected_variants=[
                _expected_variant(
                    "explicit",
                    True,
                    component_overrides={"R1": "4.7k"},
                    base_figure_ref="Figure 2",
                )
            ],
        )
    )
    cases.append(
        _variant_case(
            "variant-doc-ambiguous-two-figures",
            "en",
            ["document", "multi_page", "ambiguity", "abstention", "wrong_auto_fill"],
            document=simple_two_figure_pages
            + ["Replace R1 with 4.7k on both Figure 1 and Figure 2.\n"],
            expected_variants=[
                _expected_variant(
                    "ambiguous",
                    False,
                    component_overrides={"R1": "4.7k"},
                    base_figure_ref=None,
                    requires_instructor_confirmation=True,
                    ambiguity_contains=["ambiguous_variant_figure_reference"],
                )
            ],
        )
    )
    cases.append(
        _variant_case(
            "variant-doc-missing-base-circuit",
            "en",
            ["document", "ambiguity", "abstention", "wrong_auto_fill"],
            document=["The circuit uses R1 10kΩ.\nReplace R1 with 4.7k.\n"],
            expected_variants=[
                _expected_variant(
                    "suggestion",
                    False,
                    component_overrides={"R1": "4.7k"},
                    base_figure_ref=None,
                    requires_instructor_confirmation=True,
                    ambiguity_contains=["no_base_circuit"],
                )
            ],
        )
    )
    cases.append(
        _variant_case(
            "variant-doc-turkish-active",
            "tr",
            ["document", "multi_page", "turkish", "component", "auto_apply"],
            document=[
                "Deney 1: Filtre\nŞekil 1. RC devresi.\n"
                "Şekil 1 için bileşen değerleri\nBileşen Değer\nR1 10kΩ\n",
                "R1'i 4.7k ile değiştirin.\n",
            ],
            expected_variants=[
                _expected_variant(
                    "explicit",
                    True,
                    component_overrides={"R1": "4.7k"},
                    base_figure_ref="Figure 1",
                )
            ],
        )
    )
    cases.append(
        _variant_case(
            "variant-doc-same-designator-two-figures",
            "en",
            ["document", "multi_page", "same_designator", "figure_association"],
            document=[
                "Experiment 1: A\nFigure 1. First circuit.\n"
                "Component values for Figure 1\nComponent Value\nR1 10kΩ\n",
                "Experiment 2: B\nFigure 2. Second circuit.\n"
                "Component values for Figure 2\nComponent Value\nR1 22kΩ\n",
                "Construct the first circuit shown in Figure 1.\nReplace R1 with 4.7k.\n"
                "Construct the second circuit shown in Figure 2.\nReplace R1 with 47k.\n",
            ],
            expected_variants=[
                _expected_variant(
                    "explicit",
                    True,
                    component_overrides={"R1": "4.7k"},
                    base_figure_ref="Figure 1",
                ),
                _expected_variant(
                    "explicit",
                    True,
                    component_overrides={"R1": "47k"},
                    base_figure_ref="Figure 2",
                ),
            ],
        )
    )
    cases.append(
        _variant_case(
            "variant-doc-multipage-parent-signal-context",
            "en",
            ["document", "multi_page", "preserved", "auto_apply"],
            document=[
                "Experiment 1: RC filter\nFigure 1. RC low-pass filter.\n"
                "Component values for Figure 1\nComponent Value\nR1 10kΩ\n"
                "Apply a 1 kHz sinusoidal input of 200 mVpp.\n",
                "Replace R1 with 4.7k and change frequency to 2 kHz.\n",
            ],
            expected_variants=[
                _expected_variant(
                    "explicit",
                    True,
                    component_overrides={"R1": "4.7k"},
                    condition_changes={
                        "frequency_hz": {"from": 1000.0, "to": 2000.0}
                    },
                    base_figure_ref="Figure 1",
                )
            ],
        )
    )
    return cases


# ---------------------------------------------------------------------------
# Measurement requirement cases
# ---------------------------------------------------------------------------


def _req_case(case_id, language, tags, text=None, *, document=None, expected):
    case = {
        "id": case_id,
        "suite": "requirement",
        "language": language,
        "tags": list(tags),
        "expected": expected,
    }
    if document is not None:
        case["document"] = document
    else:
        case["text"] = text
    return case


def build_requirement_cases():
    cases = []

    en_phrases = [
        ("Measure the DC operating point (Q-point).", "dc_operating_point", "V/A", "measure", None),
        ("Calculate the Q-point of the circuit.", "dc_operating_point", "V/A", "calculate", None),
        ("Measure the voltage gain Av.", "voltage_gain", "V/V", "measure", None),
        ("Calculate the midband gain in dB.", "voltage_gain", "dB", "calculate", None),
        ("Measure the current gain Ai.", "current_gain", "A/A", "measure", None),
        ("Calculate the current gain at 1 kHz.", "current_gain", "A/A", "calculate", {"frequency_hz": 1000.0}),
        ("Measure the power gain Ap.", "power_gain", "W/W", "measure", None),
        ("Calculate the power gain in dB.", "power_gain", "dB", "calculate", None),
        ("Measure the input impedance Rin.", "input_impedance", "Ω", "measure", None),
        ("Calculate the input impedance in kΩ.", "input_impedance", "kΩ", "calculate", None),
        ("Measure the output impedance Rout.", "output_impedance", "Ω", "measure", None),
        ("Calculate the output impedance in kΩ.", "output_impedance", "kΩ", "calculate", None),
        ("Measure the cutoff frequency.", "frequency_response", "Hz", "measure", None),
        ("Plot the frequency response from 10 Hz to 1 MHz.", "frequency_response", "Hz", "plot", {"frequency_range_hz": [10.0, 1000000.0]}),
        ("Measure the maximum output voltage swing.", "output_voltage_swing", "V", "measure", None),
        ("Determine the maximum undistorted output swing in V.", "output_voltage_swing", "V", "calculate", None),
        ("Measure the collector voltage.", "node_voltage", "V", "measure", None),
        ("Measure the output voltage in mV.", "node_voltage", "mV", "measure", None),
        ("Measure the collector current.", "branch_current", "A", "measure", None),
        ("Measure the load current in mA.", "branch_current", "mA", "measure", None),
        ("Measure the load power.", "power", "W", "measure", None),
        ("Calculate the power dissipation in mW.", "power", "mW", "calculate", None),
        ("Measure the total harmonic distortion in %.", "distortion", "%", "measure", None),
        ("Calculate the THD in %.", "distortion", "%", "calculate", None),
        ("Measure the phase shift at 1 kHz.", "phase", "deg", "measure", {"frequency_hz": 1000.0}),
        ("Measure the phase response at 2 kHz.", "phase", "deg", "measure", {"frequency_hz": 2000.0}),
    ]
    for idx, (text, category, unit, action, conditions) in enumerate(en_phrases, 1):
        expected = {
            "categories": [category],
            "units": [unit],
            "actions": [action],
        }
        if conditions is not None:
            expected["conditions"] = [conditions]
        cases.append(
            _req_case(
                f"req-en-category-{idx}",
                "en",
                ["category", "unit", "action"],
                text,
                expected=expected,
            )
        )

    tr_phrases = [
        ("DC çalışma noktasını ölçün.", "dc_operating_point", "V/A", "measure", None),
        ("Gerilim kazancını 1 kHz'de ölçün.", "voltage_gain", "V/V", "measure", {"frequency_hz": 1000.0}),
        ("Akım kazancını ölçün.", "current_gain", "A/A", "measure", None),
        ("Güç kazancını hesaplayın.", "power_gain", "W/W", "calculate", None),
        ("Giriş empedansını kΩ cinsinden hesaplayın.", "input_impedance", "kΩ", "calculate", None),
        ("Çıkış empedansını ölçün.", "output_impedance", "Ω", "measure", None),
        ("Kesim frekansını ölçün.", "frequency_response", "Hz", "measure", None),
        ("Çıkış gerilim salınımını ölçün.", "output_voltage_swing", "V", "measure", None),
        ("Yük gerilimini ölçün.", "node_voltage", "V", "measure", None),
        ("Kolektör akımını ölçün.", "branch_current", "A", "measure", None),
        ("Yük gücünü ölçün.", "power", "W", "measure", None),
        ("Toplam harmonik bozulmayı ölçün.", "distortion", "%", "measure", None),
        ("Faz kaymasını 2 kHz'de ölçün.", "phase", "deg", "measure", {"frequency_hz": 2000.0}),
    ]
    for idx, (text, category, unit, action, conditions) in enumerate(tr_phrases, 1):
        expected = {
            "categories": [category],
            "units": [unit],
            "actions": [action],
        }
        if conditions is not None:
            expected["conditions"] = [conditions]
        cases.append(
            _req_case(
                f"req-tr-category-{idx}",
                "tr",
                ["category", "unit", "action", "turkish"],
                text,
                expected=expected,
            )
        )

    condition_cases = [
        (
            "Measure the voltage gain at 500 Hz with a 2.2kΩ load.",
            ["voltage_gain"],
            ["V/V"],
            ["measure"],
            [{"frequency_hz": 500.0, "load_resistance_ohm": 2200.0}],
        ),
        (
            "Measure the voltage gain at 1 kHz and 10 kHz.",
            ["voltage_gain"],
            ["V/V"],
            ["measure"],
            [{"frequency_sweep_hz": [1000.0, 10000.0]}],
        ),
        (
            "Measure the input impedance in kΩ at 100 Hz.",
            ["input_impedance"],
            ["kΩ"],
            ["measure"],
            [{"frequency_hz": 100.0}],
        ),
        (
            "Measure the lower cutoff frequency between 100 Hz and 300 Hz.",
            ["frequency_response"],
            ["Hz"],
            ["measure"],
            [{"frequency_range_hz": [100.0, 300.0]}],
        ),
        (
            "Measure the output voltage in mV.",
            ["node_voltage"],
            ["mV"],
            ["measure"],
            None,
        ),
        (
            "Measure the collector current in mA.",
            ["branch_current"],
            ["mA"],
            ["measure"],
            None,
        ),
        (
            "Measure the current gain and voltage gain.",
            ["current_gain", "voltage_gain"],
            ["A/A", "V/V"],
            ["measure", "measure"],
            None,
        ),
        (
            "Measure the output voltage and current.",
            ["node_voltage", "branch_current"],
            ["V", "A"],
            ["measure", "measure"],
            None,
        ),
    ]
    for idx, (text, categories, units, actions, conditions) in enumerate(
        condition_cases, 1
    ):
        expected = {
            "categories": categories,
            "units": units,
            "actions": actions,
        }
        if conditions:
            expected["conditions"] = conditions
        cases.append(
            _req_case(
                f"req-conditions-{idx}",
                "en",
                ["conditions", "unit", "multi_category"],
                text,
                expected=expected,
            )
        )

    task_cases = [
        ("Discuss the loading effect.", "discussion", [], "en"),
        (
            "Explain why the output voltage swing is limited.",
            "discussion",
            ["output_voltage_swing"],
            "en",
        ),
        ("What is the voltage gain?", "discussion", ["voltage_gain"], "en"),
        (
            "Compare the measured and calculated voltage gain.",
            "comparison",
            ["voltage_gain"],
            "en",
        ),
        (
            "Compare the percent error between the measured and simulated results.",
            "comparison",
            [],
            "en",
        ),
        (
            "Design an amplifier with a voltage gain of at least 50.",
            "design",
            ["voltage_gain"],
            "en",
        ),
        (
            "Choose R1 and C1 to achieve a cutoff frequency of 1 kHz.",
            "design",
            ["frequency_response"],
            "en",
        ),
        (
            "Determine R1 and C1 values to achieve a cutoff frequency of 1 kHz.",
            "design",
            ["frequency_response"],
            "en",
        ),
        (
            "Comment on the distortion at maximum output.",
            "discussion",
            ["distortion"],
            "en",
        ),
        (
            "Why does the output voltage swing decrease?",
            "discussion",
            ["output_voltage_swing"],
            "en",
        ),
        (
            "Ölçülen ve hesaplanan gerilim kazancını karşılaştırın.",
            "comparison",
            ["voltage_gain"],
            "tr",
        ),
        ("Yükleme etkisini tartışın.", "discussion", [], "tr"),
        (
            "Gerilim kazancı en az 50 olan bir yükselteç tasarlayın.",
            "design",
            ["voltage_gain"],
            "tr",
        ),
        (
            "Giriş empedansını neden ölçüyoruz?",
            "discussion",
            ["input_impedance"],
            "tr",
        ),
    ]
    for idx, (text, task_kind, related, language) in enumerate(task_cases, 1):
        cases.append(
            _req_case(
                f"req-task-{idx}",
                language,
                ["non_numeric", "task_separation", task_kind],
                text,
                expected={
                    "task_kind": task_kind,
                    "related_categories": related,
                },
            )
        )

    report_cases = [
        "Plot the output waveform.",
        "Capture the output waveform.",
    ]
    for idx, text in enumerate(report_cases, 1):
        cases.append(
            _req_case(
                f"req-report-{idx}",
                "en",
                ["non_numeric", "report", "task_separation"],
                text,
                expected={"task_kind": "report"},
            )
        )

    none_cases = [
        "The design project is intended as a guide.",
        "This plot shows the voltage gain at 1 kHz.",
        "The measured output voltage is proportional to the input.",
        "Requirement Specification Voltage Gain |Av| > 6.0 V/V",
    ]
    for idx, text in enumerate(none_cases, 1):
        cases.append(
            _req_case(
                f"req-none-prose-{idx}",
                "en",
                ["none", "abstention", "prose"],
                text,
                expected={"none": True},
            )
        )

    # Context propagation and figure scoping documents.
    cases.append(
        _req_case(
            "req-doc-colon-list-context",
            "en",
            ["document", "multi_page", "context_propagation", "figure_association"],
            document=[
                "Experiment 1: CE amplifier\n"
                "Figure 1. Common-emitter amplifier.\n"
                "Apply a 1 kHz sinusoidal input of 200 mVpp with a 10kΩ load.\n"
                "For the circuit in Figure 1, measure and record the following:\n"
                "1. Voltage gain\n2. Input impedance\n3. Output voltage swing\n\n"
                "Plot the following:\n- Frequency response\n- Phase response\n\n"
                "Discuss the loading effect.\n"
            ],
            expected={
                "categories": [
                    "voltage_gain",
                    "input_impedance",
                    "output_voltage_swing",
                    "frequency_response",
                    "phase",
                ],
                "units": ["V/V", "Ω", "V", "Hz", "deg"],
                "actions": ["measure", "measure", "measure", "plot", "plot"],
                "conditions": [
                    {
                        "waveform": "sine",
                        "frequency_hz": 1000.0,
                        "vpp_v": 0.2,
                        "load_resistance_ohm": 10000.0,
                    },
                    {
                        "waveform": "sine",
                        "frequency_hz": 1000.0,
                        "vpp_v": 0.2,
                        "load_resistance_ohm": 10000.0,
                    },
                    {
                        "waveform": "sine",
                        "frequency_hz": 1000.0,
                        "vpp_v": 0.2,
                        "load_resistance_ohm": 10000.0,
                    },
                ],
                "task_kind": "discussion",
                "expected_figures": [
                    "Figure 1",
                    "Figure 1",
                    "Figure 1",
                    "Figure 1",
                    "Figure 1",
                ],
            },
        )
    )
    cases.append(
        _req_case(
            "req-doc-multipage-parent-conditions",
            "en",
            ["document", "multi_page", "context_propagation", "figure_association"],
            document=[
                "Experiment 2: Common-drain amplifier\n"
                "Figure 2. Common-drain amplifier.\n"
                "For the circuit in Figure 2, measure at 500 Hz:\n",
                "1. Voltage gain\n2. Output impedance\n",
            ],
            expected={
                "categories": ["voltage_gain", "output_impedance"],
                "units": ["V/V", "Ω"],
                "actions": ["measure", "measure"],
                "conditions": [
                    {"frequency_hz": 500.0},
                    {"frequency_hz": 500.0},
                ],
                "expected_figures": ["Figure 2", "Figure 2"],
            },
        )
    )
    cases.append(
        _req_case(
            "req-doc-turkish-context",
            "tr",
            ["document", "turkish", "context_propagation", "figure_association"],
            document=[
                "Deney 1: Kuvvetlendirici\n"
                "Şekil 1. Ortak emetör kuvvetlendirici.\n"
                "1 kHz sinüzoidal 200 mVpp giriş uygulayın.\n"
                "Aşağıdakileri ölçün:\n- Gerilim kazancı\n- Giriş empedansı\n\n"
                "Ölçülen ve hesaplanan gerilim kazancını karşılaştırın.\n"
                "Giriş empedansını kΩ cinsinden hesaplayın.\n"
            ],
            expected={
                "categories": ["voltage_gain", "input_impedance", "input_impedance"],
                "units": ["V/V", "Ω", "kΩ"],
                "actions": ["measure", "measure", "calculate"],
                "conditions": [
                    {
                        "waveform": "sine",
                        "frequency_hz": 1000.0,
                        "vpp_v": 0.2,
                    },
                    {
                        "waveform": "sine",
                        "frequency_hz": 1000.0,
                        "vpp_v": 0.2,
                    },
                ],
                "task_kind": "comparison",
                "expected_figures": ["Figure 1", "Figure 1", "Figure 1"],
            },
        )
    )
    cases.append(
        _req_case(
            "req-doc-ambiguous-figure",
            "en",
            ["document", "multi_page", "ambiguity", "abstention", "figure_association"],
            document=[
                "Experiment 1: A\nFigure 1. First circuit.\n",
                "Experiment 2: B\nFigure 2. Second circuit.\n",
                "Measure the voltage gain in Figure 1 and Figure 2.\n",
            ],
            expected={
                "categories": ["voltage_gain"],
                "units": ["V/V"],
                "actions": ["measure"],
                "requires_confirmation": True,
                "expected_figures": [None],
            },
        )
    )
    cases.append(
        _req_case(
            "req-doc-figure-scoped-measurements",
            "en",
            ["document", "multi_page", "figure_association", "context_propagation"],
            document=[
                "Experiment 1: A\nFigure 1. First circuit.\n"
                "For the circuit in Figure 1, measure:\n- Voltage gain\n",
                "Experiment 2: B\nFigure 2. Second circuit.\n"
                "For the circuit in Figure 2, measure:\n- Output impedance\n",
            ],
            expected={
                "categories": ["voltage_gain", "output_impedance"],
                "units": ["V/V", "Ω"],
                "actions": ["measure", "measure"],
                "expected_figures": ["Figure 1", "Figure 2"],
            },
        )
    )
    return cases


# ---------------------------------------------------------------------------
# Metrics collection and evaluation
# ---------------------------------------------------------------------------


def _ratio(numerator, denominator, default=1.0):
    if not denominator:
        return default
    return round(float(numerator) / float(denominator), 4)


class SuiteStats:
    def __init__(self, name, *, auto_fill_suite=True):
        self.name = name
        self.auto_fill_suite = auto_fill_suite
        self.cases = 0
        self.tp = 0
        self.fp = 0
        self.fn = 0
        self.auto_tp = 0
        self.auto_fp = 0
        self.auto_fn = 0
        self.auto_fill_attempts = 0
        self.wrong_auto_fills = 0
        self.abstention_expected = 0
        self.abstention_correct = 0
        self.figure_total = 0
        self.figure_correct = 0
        self.attribute_total = 0
        self.attribute_correct = 0
        self.failures = []

    def add_claims(self, expected, predicted):
        tp, fp, fn = _counts_diff(expected, predicted)
        self.tp += tp
        self.fp += fp
        self.fn += fn

    def add_auto_claims(self, expected, predicted):
        tp, fp, fn = _counts_diff(expected, predicted)
        self.auto_tp += tp
        self.auto_fp += fp
        self.auto_fn += fn
        self.auto_fill_attempts += sum(predicted.values())
        self.wrong_auto_fills += fp

    def add_abstention(self, expected, correct):
        if not expected:
            return
        self.abstention_expected += 1
        if correct:
            self.abstention_correct += 1

    def add_figures(self, expected, predicted):
        expected = list(expected or [])
        predicted = list(predicted or [])
        total = max(len(expected), len(predicted))
        if not total:
            return
        correct = sum(
            1
            for left, right in zip(expected, predicted)
            if left == right
        )
        self.figure_total += total
        self.figure_correct += correct

    def check(self, ok, case_id, message):
        self.attribute_total += 1
        if ok:
            self.attribute_correct += 1
        else:
            self.fail(case_id, message)

    def fail(self, case_id, message):
        if len(self.failures) < 40:
            self.failures.append(f"{case_id}: {message}")

    def metrics(self):
        precision = _ratio(self.tp, self.tp + self.fp)
        recall = _ratio(self.tp, self.tp + self.fn)
        f1 = round(
            (2.0 * precision * recall / (precision + recall))
            if (precision + recall)
            else 1.0,
            4,
        )
        if self.auto_fill_suite:
            auto_precision = _ratio(self.auto_tp, self.auto_tp + self.auto_fp)
            auto_recall = _ratio(self.auto_tp, self.auto_tp + self.auto_fn)
            wrong_rate = round(
                self.wrong_auto_fills / self.auto_fill_attempts, 4
            ) if self.auto_fill_attempts else 0.0
        else:
            auto_precision = None
            auto_recall = None
            wrong_rate = None
        figure_accuracy = (
            _ratio(self.figure_correct, self.figure_total)
            if self.figure_total
            else None
        )
        return {
            "cases": self.cases,
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "tp": self.tp,
            "fp": self.fp,
            "fn": self.fn,
            "auto_fill_suite": self.auto_fill_suite,
            "auto_precision": auto_precision,
            "auto_recall": auto_recall,
            "auto_tp": self.auto_tp,
            "auto_fp": self.auto_fp,
            "auto_fn": self.auto_fn,
            "auto_fill_attempts": self.auto_fill_attempts,
            "wrong_auto_fills": self.wrong_auto_fills,
            "wrong_auto_fill_rate": wrong_rate,
            "abstention_expected": self.abstention_expected,
            "abstention_correct": self.abstention_correct,
            "abstention_accuracy": _ratio(
                self.abstention_correct, self.abstention_expected
            ),
            "figure_total": self.figure_total,
            "figure_correct": self.figure_correct,
            "figure_association_accuracy": figure_accuracy,
            "attribute_total": self.attribute_total,
            "attribute_correct": self.attribute_correct,
            "attribute_accuracy": (
                _ratio(self.attribute_correct, self.attribute_total)
                if self.attribute_total
                else None
            ),
            "failure_count": len(self.failures),
        }


def _combine_stats(name, stats_list):
    combined = SuiteStats(name, auto_fill_suite=True)
    for stats in stats_list:
        combined.cases += stats.cases
        combined.tp += stats.tp
        combined.fp += stats.fp
        combined.fn += stats.fn
        combined.auto_tp += stats.auto_tp
        combined.auto_fp += stats.auto_fp
        combined.auto_fn += stats.auto_fn
        combined.auto_fill_attempts += stats.auto_fill_attempts
        combined.wrong_auto_fills += stats.wrong_auto_fills
        combined.abstention_expected += stats.abstention_expected
        combined.abstention_correct += stats.abstention_correct
        combined.figure_total += stats.figure_total
        combined.figure_correct += stats.figure_correct
        combined.attribute_total += stats.attribute_total
        combined.attribute_correct += stats.attribute_correct
        combined.failures.extend(stats.failures[:10])
    combined.failures = combined.failures[:40]
    return combined


def _evaluate_signal_case(case, stats):
    records = es.extract_signal_settings_from_text(case["text"], page=1)
    expected = case["expected"]
    expected_records = expected.get("records") or []
    expected_count = expected.get("records_count", len(expected_records))
    expected_claims = _expected_signal_claim_keys(expected_records)
    predicted_claims = _signal_claim_keys(records)
    stats.add_claims(expected_claims, predicted_claims)
    stats.add_auto_claims(expected_claims, predicted_claims)
    stats.check(
        len(records) == expected_count,
        case["id"],
        f"record count {len(records)} != {expected_count}",
    )
    for index, expected_record in enumerate(expected_records):
        if index >= len(records):
            stats.check(False, case["id"], f"missing record {index}")
            continue
        record = records[index]
        for field, expected_value in (expected_record.get("fields") or {}).items():
            actual = record.get(field)
            stats.check(
                _value_matches(actual, expected_value),
                case["id"],
                f"r{index}.{field}={actual!r} != {expected_value!r}",
            )
        if "requires" in expected_record:
            actual_requires = bool(record.get("requires_instructor_confirmation"))
            stats.check(
                actual_requires == bool(expected_record["requires"]),
                case["id"],
                f"r{index}.requires={actual_requires} != {expected_record['requires']}",
            )
        for needle in expected_record.get("ambiguity_contains") or []:
            haystack = " ".join(
                [str(record.get("ambiguity_reason") or "")]
                + [str(item) for item in (record.get("ambiguity_reasons") or [])]
            )
            stats.check(
                needle in haystack,
                case["id"],
                f"r{index} ambiguity missing {needle!r}: {haystack!r}",
            )
    if expected_count == 0:
        stats.add_abstention(expected=True, correct=len(records) == 0)
    elif any(item.get("requires") for item in expected_records):
        ok = True
        for index, expected_record in enumerate(expected_records):
            if not expected_record.get("requires"):
                continue
            if index >= len(records) or not records[index].get(
                "requires_instructor_confirmation"
            ):
                ok = False
        stats.add_abstention(expected=True, correct=ok)


def _condition_change_matches(actual, expected):
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        return all(
            key in actual and _value_matches(actual[key], value)
            for key, value in expected.items()
        )
    return _value_matches(actual, expected)


def _evaluate_variant_case(case, stats):
    if case.get("document"):
        result = es.extract_experiment_variants(case["document"])
    else:
        result = es.extract_variants_from_text(
            case["text"],
            base_circuit=case.get("base_circuit", "Figure 1"),
            base_values=case.get("base_values"),
            base_conditions=case.get("base_conditions"),
        )
    predicted = result.get("variants") or []
    expected = case["expected"].get("variants") or []
    expected_claims = _expected_variant_claim_keys(expected)
    predicted_claims = _variant_claim_keys(predicted)
    stats.add_claims(expected_claims, predicted_claims)
    expected_auto = _expected_variant_auto_claim_keys(expected)
    predicted_auto = _variant_auto_claim_keys(predicted)
    stats.add_auto_claims(expected_auto, predicted_auto)
    stats.check(
        len(predicted) == len(expected),
        case["id"],
        f"variant count {len(predicted)} != {len(expected)}",
    )
    for index, expected_variant in enumerate(expected):
        if index >= len(predicted):
            stats.check(False, case["id"], f"missing variant {index}")
            continue
        variant = predicted[index]
        stats.check(
            variant.get("status") == expected_variant.get("status"),
            case["id"],
            f"v{index}.status={variant.get('status')!r} != {expected_variant.get('status')!r}",
        )
        stats.check(
            bool(variant.get("auto_applicable"))
            == bool(expected_variant.get("auto_applicable")),
            case["id"],
            f"v{index}.auto_applicable={variant.get('auto_applicable')!r} != {expected_variant.get('auto_applicable')!r}",
        )
        if "requires_instructor_confirmation" in expected_variant:
            actual_requires = bool(variant.get("requires_instructor_confirmation"))
            stats.check(
                actual_requires
                == bool(expected_variant["requires_instructor_confirmation"]),
                case["id"],
                f"v{index}.requires={actual_requires} != {expected_variant['requires_instructor_confirmation']}",
            )
        for needle in expected_variant.get("ambiguity_contains") or []:
            stats.check(
                needle in str(variant.get("ambiguity_reason") or ""),
                case["id"],
                f"v{index} ambiguity missing {needle!r}: {variant.get('ambiguity_reason')!r}",
            )
        for key, value in (expected_variant.get("component_overrides") or {}).items():
            actual = (variant.get("component_overrides") or {}).get(key)
            stats.check(
                actual == value,
                case["id"],
                f"v{index}.override[{key}]={actual!r} != {value!r}",
            )
        for component in expected_variant.get("component_removals") or []:
            actual = component in (variant.get("component_removals") or [])
            stats.check(
                actual,
                case["id"],
                f"v{index} missing removal {component}",
            )
        for key, value in (expected_variant.get("condition_changes") or {}).items():
            actual = (variant.get("condition_changes") or {}).get(key)
            stats.check(
                _condition_change_matches(actual, value),
                case["id"],
                f"v{index}.condition[{key}]={actual!r} != {value!r}",
            )
    expected_figures = [
        variant.get("base_figure_ref") for variant in expected
    ]
    predicted_figures = [
        variant.get("base_figure_ref") for variant in predicted
    ]
    stats.add_figures(expected_figures, predicted_figures)
    if not any(variant.get("auto_applicable") for variant in expected):
        stats.add_abstention(
            expected=True,
            correct=not any(
                variant.get("auto_applicable") for variant in predicted
            ),
        )


def _evaluate_requirement_case(case, stats):
    if case.get("document"):
        result = mr.extract_measurement_requirements(case["document"])
    else:
        result = mr.extract_requirements_from_text(case["text"])
    expected = case["expected"]
    numeric = result.get("measurement_requirements") or []
    tasks = result.get("non_numeric_tasks") or []
    if expected.get("none"):
        expected_tokens = Counter()
    else:
        expected_tokens = _requirement_tokens(
            expected.get("categories"),
            expected.get("task_kind"),
            expected.get("task_kinds"),
        )
    predicted_tokens = _predicted_requirement_tokens(result)
    stats.add_claims(expected_tokens, predicted_tokens)
    if expected.get("none"):
        ok = not numeric and not tasks
        stats.check(ok, case["id"], f"expected no records, got {predicted_tokens}")
        stats.add_abstention(expected=True, correct=ok)
    if "categories" in expected:
        predicted_categories = [item.get("category") for item in numeric]
        stats.check(
            predicted_categories == expected["categories"],
            case["id"],
            f"categories {predicted_categories} != {expected['categories']}",
        )
    if "units" in expected:
        predicted_units = [item.get("unit") for item in numeric]
        stats.check(
            predicted_units == expected["units"],
            case["id"],
            f"units {predicted_units} != {expected['units']}",
        )
    if "actions" in expected:
        predicted_actions = [item.get("action") for item in numeric]
        stats.check(
            predicted_actions == expected["actions"],
            case["id"],
            f"actions {predicted_actions} != {expected['actions']}",
        )
    if "conditions" in expected:
        for index, condition in enumerate(expected["conditions"]):
            actual = numeric[index].get("conditions") if index < len(numeric) else None
            stats.check(
                isinstance(actual, dict) and _value_matches(actual, condition),
                case["id"],
                f"record {index} conditions {actual!r} != subset {condition!r}",
            )
    if "task_kind" in expected:
        predicted_kinds = [item.get("task_kind") for item in tasks]
        if "categories" in expected:
            ok = expected["task_kind"] in predicted_kinds
        else:
            ok = (
                not numeric
                and bool(predicted_kinds)
                and all(kind == expected["task_kind"] for kind in predicted_kinds)
            )
        stats.check(
            ok,
            case["id"],
            f"task_kinds {predicted_kinds} did not match {expected['task_kind']!r}",
        )
        if "related_categories" in expected and "categories" not in expected:
            actual_related = (
                tasks[0].get("related_categories") if len(tasks) == 1 else None
            )
            ok = (
                len(tasks) == 1
                and tasks[0].get("task_kind") == expected["task_kind"]
                and actual_related == expected["related_categories"]
            )
            stats.check(
                ok,
                case["id"],
                f"related_categories {actual_related!r} != {expected['related_categories']!r}",
            )
    if "requires_confirmation" in expected:
        expected_flag = bool(expected["requires_confirmation"])
        ok = bool(numeric) and all(
            bool(item.get("requires_instructor_confirmation")) == expected_flag
            for item in numeric
        )
        if expected_flag:
            ok = ok and all(item.get("figure_ref") is None for item in numeric)
            stats.add_abstention(expected=True, correct=ok)
        stats.check(
            ok,
            case["id"],
            f"requires_confirmation mismatch: {expected_flag}",
        )
    if "expected_figures" in expected:
        predicted_figures = [item.get("figure_ref") for item in numeric]
        stats.add_figures(expected["expected_figures"], predicted_figures)


def _evaluate_document_case(case, stats):
    result = dc.resolve_component_values(case["pages"])
    by_figure = {}
    for circuit in result.get("circuits") or []:
        figure_ref = circuit.get("figure_ref") or circuit.get("key")
        values = (result.get("component_values") or {}).get(circuit.get("key"), {})
        by_figure.setdefault(figure_ref, {}).update(values)
    expected_claims = Counter()
    for slot in (case["expected"].get("slots") or []):
        figure_ref = slot["figure_ref"]
        designator = slot["designator"]
        expected_value = slot["value"]
        actual_value = (by_figure.get(figure_ref) or {}).get(designator)
        if actual_value != expected_value:
            stats.fail(
                case["id"],
                f"{figure_ref}.{designator}={actual_value!r} != {expected_value!r}",
            )
        if expected_value is not None:
            expected_claims[f"{figure_ref}|{designator}={expected_value}"] += 1
        else:
            actual_values = by_figure.get(figure_ref) or {}
            stats.add_abstention(
                expected=True,
                correct=designator not in actual_values,
            )
    predicted_claims = Counter()
    for figure_ref, values in by_figure.items():
        for designator, value in values.items():
            if value is None:
                continue
            predicted_claims[f"{figure_ref}|{designator}={value}"] += 1
    stats.add_claims(expected_claims, predicted_claims)
    stats.add_auto_claims(expected_claims, predicted_claims)


# ---------------------------------------------------------------------------
# Real local PDF smoke checks
# ---------------------------------------------------------------------------


def _evidence_fields_compliant(record):
    if not isinstance(record, dict):
        return False
    required = set(dc.EVIDENCE_FIELDS)
    if not required.issubset(record.keys()):
        return False
    evidence = record.get("evidence")
    return (
        isinstance(evidence, list)
        and len(evidence) > 0
        and all(
            isinstance(item, dict) and required.issubset(item.keys())
            for item in evidence
        )
    )


def _walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _walk_keys(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk_keys(item)


def run_real_pdf_checks(root=None):
    base = Path(root) if root else (ROOT / "tmp" / "input")
    paths = sorted(base.rglob("*.pdf")) if base.exists() else []
    records = []
    if not paths:
        return {
            "available": False,
            "directory": str(base),
            "pdf_count": 0,
            "summary": {},
            "pdfs": [],
        }
    for path in paths:
        relative = str(path.relative_to(base)).replace("\\", "/")
        entry = {
            "path": relative,
            "status": "ok",
            "pages": 0,
            "characters": 0,
            "circuits": 0,
            "filled_component_values": 0,
            "component_suggestions": 0,
            "component_conflicts": 0,
            "rejected_tables": 0,
            "signal_records": 0,
            "variants": 0,
            "explicit_variants": 0,
            "ambiguous_variants": 0,
            "auto_applicable_variants": 0,
            "numeric_requirements": 0,
            "non_numeric_tasks": 0,
            "confirmation_required_records": 0,
            "evidence_compliant": False,
            "leak_free": False,
            "json_serializable": False,
        }
        try:
            raw = path.read_bytes()
            pages = dc.normalize_pages(raw)
            document_result = dc.resolve_component_values(pages)
            signal_records = es.extract_signal_settings(pages)
            variant_result = es.extract_experiment_variants(
                pages, document_result=document_result
            )
            requirement_result = mr.extract_measurement_requirements(
                pages, document_result=document_result
            )
            variants = variant_result.get("variants") or []
            numeric_requirements = (
                requirement_result.get("measurement_requirements") or []
            )
            non_numeric_tasks = requirement_result.get("non_numeric_tasks") or []
            all_records = []
            all_records.extend(document_result.get("circuits") or [])
            all_records.extend(document_result.get("applied_associations") or [])
            all_records.extend(document_result.get("conflicts") or [])
            all_records.extend(document_result.get("suggestions") or [])
            all_records.extend(signal_records or [])
            all_records.extend(variant_result.get("base_circuits") or [])
            all_records.extend(variants)
            all_records.extend(numeric_requirements)
            all_records.extend(non_numeric_tasks)
            entry.update(
                {
                    "pages": len(pages),
                    "characters": sum(len(str(page or "")) for page in pages),
                    "circuits": len(document_result.get("circuits") or []),
                    "filled_component_values": sum(
                        len(values)
                        for values in (document_result.get("component_values") or {}).values()
                    ),
                    "component_suggestions": len(
                        document_result.get("suggestions") or []
                    ),
                    "component_conflicts": len(
                        document_result.get("conflicts") or []
                    ),
                    "rejected_tables": len(
                        document_result.get("rejected_tables") or []
                    ),
                    "signal_records": len(signal_records or []),
                    "variants": len(variants),
                    "explicit_variants": len(
                        variant_result.get("explicit_variants") or []
                    ),
                    "ambiguous_variants": len(
                        variant_result.get("ambiguous_variants") or []
                    ),
                    "auto_applicable_variants": sum(
                        1 for item in variants if item.get("auto_applicable")
                    ),
                    "numeric_requirements": len(numeric_requirements),
                    "non_numeric_tasks": len(non_numeric_tasks),
                    "confirmation_required_records": sum(
                        1
                        for item in all_records
                        if isinstance(item, dict)
                        and item.get("requires_instructor_confirmation")
                    ),
                    "evidence_compliant": all(
                        _evidence_fields_compliant(item)
                        for item in all_records
                        if isinstance(item, dict)
                    ),
                    "leak_free": not any(
                        set(_walk_keys(item)) & mr.RESULT_LEAK_KEYS
                        for item in all_records
                        if isinstance(item, dict)
                    ),
                }
            )
            json.dumps(
                {
                    "document": document_result,
                    "signals": signal_records,
                    "variants": variant_result,
                    "requirements": {
                        key: value
                        for key, value in requirement_result.items()
                        if key != "document_context"
                    },
                },
                ensure_ascii=False,
            )
            entry["json_serializable"] = True
        except Exception as error:  # pragma: no cover - local asset dependent
            entry["status"] = "error"
            entry["error"] = f"{type(error).__name__}: {error}"
        records.append(entry)
    summary = {
        "total_pdfs": len(records),
        "ok_pdfs": sum(1 for item in records if item["status"] == "ok"),
        "error_pdfs": sum(1 for item in records if item["status"] != "ok"),
        "pdfs_with_evidence_compliance": sum(
            1 for item in records if item.get("evidence_compliant")
        ),
        "pdfs_leak_free": sum(1 for item in records if item.get("leak_free")),
        "pdfs_json_serializable": sum(
            1 for item in records if item.get("json_serializable")
        ),
        "total_pages": sum(item.get("pages", 0) for item in records),
        "total_circuits": sum(item.get("circuits", 0) for item in records),
        "total_filled_component_values": sum(
            item.get("filled_component_values", 0) for item in records
        ),
        "total_component_suggestions": sum(
            item.get("component_suggestions", 0) for item in records
        ),
        "total_component_conflicts": sum(
            item.get("component_conflicts", 0) for item in records
        ),
        "total_signal_records": sum(
            item.get("signal_records", 0) for item in records
        ),
        "total_variants": sum(item.get("variants", 0) for item in records),
        "total_numeric_requirements": sum(
            item.get("numeric_requirements", 0) for item in records
        ),
        "total_non_numeric_tasks": sum(
            item.get("non_numeric_tasks", 0) for item in records
        ),
        "total_confirmation_required_records": sum(
            item.get("confirmation_required_records", 0) for item in records
        ),
    }
    return {
        "available": True,
        "directory": str(base),
        "pdf_count": len(records),
        "summary": summary,
        "pdfs": records,
    }


# ---------------------------------------------------------------------------
# Orchestration and report formatting
# ---------------------------------------------------------------------------


def build_benchmark_cases():
    return {
        "signal": build_signal_cases(),
        "variant": build_variant_cases(),
        "requirement": build_requirement_cases(),
        "document_values": build_document_cases(),
    }


def run_benchmark(include_real_pdfs=True):
    suites = build_benchmark_cases()
    evaluators = {
        "signal": _evaluate_signal_case,
        "variant": _evaluate_variant_case,
        "requirement": _evaluate_requirement_case,
        "document_values": _evaluate_document_case,
    }
    stats_by_suite = {}
    for suite, cases in suites.items():
        stats = SuiteStats(
            suite, auto_fill_suite=suite in ("signal", "variant", "document_values")
        )
        evaluator = evaluators[suite]
        for case in cases:
            stats.cases += 1
            try:
                evaluator(case, stats)
            except Exception as error:  # pragma: no cover - defensive
                stats.fail(
                    case.get("id", "?"),
                    f"evaluation error {type(error).__name__}: {error}",
                )
        stats_by_suite[suite] = stats
    overall_stats = _combine_stats(
        "overall", [stats_by_suite[key] for key in suites]
    )
    single_instruction_cases = []
    synthetic_document_cases = 0
    for suite, cases in suites.items():
        for case in cases:
            if case.get("document") is not None or case.get("pages") is not None:
                synthetic_document_cases += 1
            elif case.get("text"):
                single_instruction_cases.append(case)
    unique_instruction_texts = {
        " ".join(str(case["text"]).split()) for case in single_instruction_cases
    }
    language_counts = Counter()
    for cases in suites.values():
        for case in cases:
            language_counts[case.get("language", "unknown")] += 1
    tag_counts = Counter()
    for cases in suites.values():
        for case in cases:
            for tag in case.get("tags") or []:
                tag_counts[tag] += 1
    real_pdfs = (
        run_real_pdf_checks()
        if include_real_pdfs
        else {
            "available": False,
            "directory": str(ROOT / "tmp" / "input"),
            "pdf_count": 0,
            "summary": {},
            "pdfs": [],
        }
    )
    overall_metrics = overall_stats.metrics()
    thresholds = {
        "unique_instructions_min": 150,
        "precision_min": 0.95,
        "recall_min": 0.95,
        "wrong_auto_fill_rate_max": 0.05,
        "abstention_accuracy_min": 0.95,
        "figure_association_accuracy_min": 0.95,
    }
    checks = {
        "at_least_150_unique_instructions": len(unique_instruction_texts)
        >= thresholds["unique_instructions_min"],
        "precision_threshold": overall_metrics["precision"]
        >= thresholds["precision_min"],
        "recall_threshold": overall_metrics["recall"]
        >= thresholds["recall_min"],
        "wrong_auto_fill_threshold": (
            (overall_metrics["wrong_auto_fill_rate"] or 0.0)
            <= thresholds["wrong_auto_fill_rate_max"]
        ),
        "abstention_threshold": overall_metrics["abstention_accuracy"]
        >= thresholds["abstention_accuracy_min"],
        "figure_association_threshold": (
            (overall_metrics["figure_association_accuracy"] or 0.0)
            >= thresholds["figure_association_accuracy_min"]
        ),
        "real_pdfs_ok": (
            not real_pdfs.get("available")
            or real_pdfs.get("summary", {}).get("error_pdfs", 0) == 0
        ),
    }
    return {
        "benchmark": "scopesense-semantic-phase2",
        "version": 1,
        "item_counts": {
            "total_cases": sum(len(cases) for cases in suites.values()),
            "single_instruction_cases": len(single_instruction_cases),
            "synthetic_document_cases": synthetic_document_cases,
            "unique_instruction_strings": len(unique_instruction_texts),
            "by_suite": {
                suite: len(cases) for suite, cases in suites.items()
            },
            "by_language": dict(sorted(language_counts.items())),
            "tags": dict(sorted(tag_counts.items())),
        },
        "metrics": {
            "overall": overall_metrics,
            "by_suite": {
                suite: stats.metrics()
                for suite, stats in stats_by_suite.items()
            },
        },
        "raw_counts": {
            suite: {
                "cases": stats.cases,
                "tp": stats.tp,
                "fp": stats.fp,
                "fn": stats.fn,
                "auto_tp": stats.auto_tp,
                "auto_fp": stats.auto_fp,
                "auto_fn": stats.auto_fn,
                "auto_fill_attempts": stats.auto_fill_attempts,
                "wrong_auto_fills": stats.wrong_auto_fills,
                "abstention_expected": stats.abstention_expected,
                "abstention_correct": stats.abstention_correct,
                "figure_total": stats.figure_total,
                "figure_correct": stats.figure_correct,
                "attribute_total": stats.attribute_total,
                "attribute_correct": stats.attribute_correct,
            }
            for suite, stats in stats_by_suite.items()
        },
        "thresholds": thresholds,
        "checks": checks,
        "all_checks_passed": all(checks.values()),
        "real_pdfs": real_pdfs,
        "failures": {
            suite: list(stats.failures)
            for suite, stats in stats_by_suite.items()
            if stats.failures
        },
    }


def format_markdown(result):
    lines = []
    counts = result["item_counts"]
    lines.append("# Semantic Phase 2 Benchmark")
    lines.append("")
    lines.append(
        f"- Total cases: {counts['total_cases']} "
        f"({counts['single_instruction_cases']} single-instruction, "
        f"{counts['synthetic_document_cases']} synthetic document cases)"
    )
    lines.append(
        f"- Unique instruction strings: {counts['unique_instruction_strings']}"
    )
    lines.append(f"- Languages: {counts['by_language']}")
    lines.append(f"- Suites: {counts['by_suite']}")
    lines.append("")
    lines.append("## Metrics by suite")
    lines.append("")
    lines.append(
        "| Suite | Cases | Precision | Recall | F1 | Wrong auto-fill rate | "
        "Abstention accuracy | Figure association | Attribute accuracy |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")

    def fmt(value, as_percent=True):
        if value is None:
            return "n/a"
        if as_percent:
            return f"{value * 100:.2f}%"
        return str(value)

    for suite, metrics in list(result["metrics"]["by_suite"].items()) + [
        ("overall", result["metrics"]["overall"])
    ]:
        lines.append(
            f"| {suite} | {metrics['cases']} | {fmt(metrics['precision'])} | "
            f"{fmt(metrics['recall'])} | {fmt(metrics['f1'])} | "
            f"{fmt(metrics['wrong_auto_fill_rate'])} | "
            f"{fmt(metrics['abstention_accuracy'])} | "
            f"{fmt(metrics['figure_association_accuracy'])} | "
            f"{fmt(metrics['attribute_accuracy'])} |"
        )
    lines.append("")
    lines.append("## Thresholds")
    lines.append("")
    lines.append(f"- Thresholds: {result['thresholds']}")
    lines.append(f"- All checks passed: {result['all_checks_passed']}")
    lines.append(f"- Checks: {result['checks']}")
    lines.append("")
    real = result.get("real_pdfs") or {}
    lines.append("## Real local PDFs")
    lines.append("")
    if not real.get("available"):
        lines.append("- No local PDFs were executed in this run.")
    else:
        summary = real.get("summary") or {}
        lines.append(f"- Summary: {summary}")
        lines.append("")
        lines.append(
            "| PDF | Pages | Circuits | Filled values | Suggestions | Conflicts | "
            "Signals | Variants (auto) | Numeric reqs | Non-numeric tasks | "
            "Evidence | Leak-free | JSON |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|")
        for pdf in real.get("pdfs") or []:
            lines.append(
                f"| {pdf['path']} | {pdf.get('pages', 0)} | "
                f"{pdf.get('circuits', 0)} | {pdf.get('filled_component_values', 0)} | "
                f"{pdf.get('component_suggestions', 0)} | "
                f"{pdf.get('component_conflicts', 0)} | "
                f"{pdf.get('signal_records', 0)} | "
                f"{pdf.get('variants', 0)} ({pdf.get('auto_applicable_variants', 0)}) | "
                f"{pdf.get('numeric_requirements', 0)} | "
                f"{pdf.get('non_numeric_tasks', 0)} | "
                f"{pdf.get('evidence_compliant', False)} | "
                f"{pdf.get('leak_free', False)} | {pdf.get('json_serializable', False)} |"
            )
    lines.append("")
    failures = result.get("failures") or {}
    if failures:
        lines.append("## Failures")
        lines.append("")
        for suite, items in failures.items():
            lines.append(f"### {suite}")
            for item in items:
                lines.append(f"- {item}")
            lines.append("")
    else:
        lines.append("## Failures")
        lines.append("")
        lines.append("- None")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", dest="json_path", help="Write JSON result to this path")
    parser.add_argument("--md", dest="md_path", help="Write Markdown report to this path")
    parser.add_argument(
        "--skip-real-pdfs",
        action="store_true",
        help="Skip local PDF smoke checks",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero when checks fail",
    )
    args = parser.parse_args(argv)
    result = run_benchmark(include_real_pdfs=not args.skip_real_pdfs)
    markdown = format_markdown(result)
    if args.json_path:
        path = Path(args.json_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    if args.md_path:
        path = Path(args.md_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(markdown, encoding="utf-8")
    print(markdown)
    if args.strict and not result["all_checks_passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

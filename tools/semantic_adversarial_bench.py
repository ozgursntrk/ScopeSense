#!/usr/bin/env python
"""Deterministic adversarial benchmark for Phase 3 semantic understanding.

The benchmark is independent, deterministic and offline.  It contains:

* over 1000 synthetic adversarial cases built from more than 300 distinct
  instruction texts across English, Turkish and mixed-language patterns;
* development/validation splits assigned by whole pattern family (members of
  one family are never split across sets);
* explicit minimal-pair families covering all required semantic contrasts;
* a manually labelled reference set of real instructions extracted from the
  local PDFs under ``tmp/input``;
* a separate real-PDF smoke/compliance evaluation.

Metrics are reported separately for the development split, the validation
split, the overall synthetic suite, the minimal-pair groups, the real labelled
reference set and the real-PDF smoke checks.  Synthetic ground truth is
generated from explicit semantic annotations, not from model output.  Real-PDF
reference labels are evaluation-only annotations and never used by the
extraction modules.

Usage::

    python tools/semantic_adversarial_bench.py
    python tools/semantic_adversarial_bench.py --json tmp/adversarial_bench.json --md tmp/adversarial_bench.md
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lab import document_context as dc  # noqa: E402
from lab import experiment_semantics as es  # noqa: E402
from lab import experiment_sequence as seq  # noqa: E402
from lab import instruction_scope as scope_engine  # noqa: E402
from lab import measurement_requirements as mr  # noqa: E402
from lab import semantic_bridge as bridge  # noqa: E402

_OMIT = object()

STANDARD_COMPONENTS = [
    "R1",
    "R2",
    "R3",
    "R4",
    "C1",
    "C2",
    "C3",
    "L1",
    "D1",
    "Q1",
    "Cbyp",
    "RL",
    "Rload",
    "Rin",
    "Rout",
    "Cin",
    "Cout",
]

# ---------------------------------------------------------------------------
# Claim normalization helpers
# ---------------------------------------------------------------------------

_ACTION_SIG_KEYS = (
    "component",
    "value",
    "operation",
    "factor",
    "percent",
    "to",
    "delta_hz",
    "delta_v",
    "from_type",
    "to_type",
    "with_component",
    "parameter",
    "physical",
    "short_circuit",
)


def _fmt_num(value):
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "true" if value else "false"
    try:
        return f"{round(float(value), 6):g}"
    except (TypeError, ValueError):
        return str(value)


def _canon(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _fmt_num(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)
    return str(value)


def _action_signature(action):
    if not isinstance(action, dict):
        return ""
    auto = (
        "auto"
        if action.get("auto_applicable") and action.get("operative", True)
        else "nonauto"
    )
    parts = []
    for key in _ACTION_SIG_KEYS:
        if key not in action:
            continue
        value = action.get(key)
        if value is None:
            continue
        if key == "short_circuit" and not value:
            continue
        parts.append(f"{key}={_canon(value)}")
    return f"{action.get('action_type')}:{auto}:" + ",".join(parts)


def _electrical_claims(actions):
    return Counter(_action_signature(action) for action in actions or [])


def _expected_electrical_claims(actions):
    return Counter(_action_signature(action) for action in actions or [])


_SIGNAL_CLAIM_FIELDS = (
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
    "requires_instructor_confirmation",
)


def _substantive_signal_records(records):
    substantive = set(_SIGNAL_CLAIM_FIELDS) - {"requires_instructor_confirmation"}
    result = []
    for record in records or []:
        if not isinstance(record, dict):
            continue
        if any(
            record.get(field) not in (None, [], {}, False)
            for field in substantive
        ):
            result.append(record)
    return result


def _signal_record_claims(record, index):
    claims = []
    for field in _SIGNAL_CLAIM_FIELDS:
        value = record.get(field)
        if value in (None, [], {}):
            if field == "requires_instructor_confirmation":
                claims.append(f"s{index}:{field}=false")
            continue
        if field == "source_high_impedance":
            if value:
                claims.append(f"s{index}:{field}=true")
            continue
        if isinstance(value, bool):
            claims.append(f"s{index}:{field}={'true' if value else 'false'}")
        else:
            claims.append(f"s{index}:{field}={_canon(value)}")
    return claims


def _signal_claims(records):
    claims = []
    for index, record in enumerate(_substantive_signal_records(records)):
        claims.extend(_signal_record_claims(record, index))
    return Counter(claims)


def _expected_signal_claims(expected_records):
    claims = []
    for index, expected in enumerate(expected_records or []):
        if not isinstance(expected, dict):
            continue
        fields = expected.get("fields") if isinstance(expected.get("fields"), dict) else expected
        requires = expected.get(
            "_requires",
            fields.get("requires_instructor_confirmation", False),
        )
        for field in _SIGNAL_CLAIM_FIELDS:
            if field == "requires_instructor_confirmation":
                claims.append(
                    f"s{index}:{field}={'true' if requires else 'false'}"
                )
                continue
            value = fields.get(field)
            if value in (None, [], {}):
                continue
            if field == "source_high_impedance":
                if value:
                    claims.append(f"s{index}:{field}=true")
                continue
            if isinstance(value, bool):
                claims.append(
                    f"s{index}:{field}={'true' if value else 'false'}"
                )
            else:
                claims.append(f"s{index}:{field}={_canon(value)}")
    return Counter(claims)


def _requirements_claims(requirement_result):
    claims = []
    for record in requirement_result.get("measurement_requirements") or []:
        claims.append(f"req:{record.get('category')}")
    for record in requirement_result.get("non_numeric_tasks") or []:
        claims.append(f"task:{record.get('task_kind')}")
    numeric_records = requirement_result.get("measurement_requirements") or []
    figures = [
        str(record.get("figure_ref")) if record.get("figure_ref") else "None"
        for record in numeric_records
    ]
    return Counter(claims), figures


def _expected_requirements_claims(expected):
    claims = []
    for category in expected.get("requirement_categories") or []:
        claims.append(f"req:{category}")
    for task_kind in expected.get("non_numeric_task_kinds") or []:
        claims.append(f"task:{task_kind}")
    return Counter(claims)


def _sine_fields(frequency_hz, vpp):
    crest = math.sqrt(2.0)
    peak = vpp / 2.0
    return {
        "waveform": "sine",
        "frequency_hz": frequency_hz,
        "vpp_v": round(vpp, 9),
        "peak_voltage_v": round(peak, 9),
        "rms_voltage_v": round(peak / crest, 9),
    }


def _peak_sine_fields(frequency_hz, peak):
    return {
        "waveform": "sine",
        "frequency_hz": frequency_hz,
        "peak_voltage_v": round(peak, 9),
        "vpp_v": round(2.0 * peak, 9),
        "rms_voltage_v": round(peak / math.sqrt(2.0), 9),
    }


def _rms_sine_fields(frequency_hz, rms):
    peak = rms * math.sqrt(2.0)
    return {
        "waveform": "sine",
        "frequency_hz": frequency_hz,
        "rms_voltage_v": round(rms, 9),
        "peak_voltage_v": round(peak, 9),
        "vpp_v": round(2.0 * peak, 9),
    }


def _square_fields(frequency_hz, vpp):
    peak = vpp / 2.0
    return {
        "waveform": "square",
        "frequency_hz": frequency_hz,
        "vpp_v": round(vpp, 9),
        "peak_voltage_v": round(peak, 9),
        "rms_voltage_v": round(peak, 9),
    }


def _triangle_fields(frequency_hz, vpp):
    peak = vpp / 2.0
    return {
        "waveform": "triangle",
        "frequency_hz": frequency_hz,
        "vpp_v": round(vpp, 9),
        "peak_voltage_v": round(peak, 9),
        "rms_voltage_v": round(peak / math.sqrt(3.0), 9),
    }


def _unknown_rms_fields(frequency_hz, rms):
    return {
        "frequency_hz": frequency_hz,
        "rms_voltage_v": round(rms, 9),
        "_requires": True,
    }


def A(action_type, *, physical=False, auto=True, operative=True, **fields):
    """Construct an expected electrical-modification action annotation."""
    item = {
        "action_type": action_type,
        "physical": bool(physical),
        "auto_applicable": bool(auto),
        "operative": bool(operative),
    }
    for key, value in fields.items():
        if value is not None:
            item[key] = value
    return item


def spec(
    text,
    *,
    scope_kind,
    auto,
    actions=None,
    reqs=None,
    tasks=None,
    signals=_OMIT,
    figures=_OMIT,
    negated=None,
    conditional=None,
    condition_polarity=None,
    lang="en",
    tags=(),
    minimal_pair=None,
):
    if negated is None:
        negated = scope_kind in ("prohibition", "negation") or bool(
            [item for item in actions or [] if item.get("nonauto_negated")]
        )
    if conditional is None:
        conditional = scope_kind == "conditional" or bool(condition_polarity)
    expected = {
        "scope_kind": scope_kind,
        "auto_applicable": bool(auto),
        "negated": bool(negated),
        "conditional": bool(conditional),
        "electrical_actions": list(actions or []),
        "requirement_categories": sorted(reqs or []),
        "non_numeric_task_kinds": sorted(tasks or []),
    }
    if signals is not _OMIT:
        expected["signals"] = list(signals)
    if figures is not _OMIT:
        expected["figure_refs"] = list(figures)
    if condition_polarity is not None:
        expected["condition_polarity"] = condition_polarity
    return {
        "text": str(text),
        "language": lang,
        "tags": list(tags),
        "minimal_pair": minimal_pair,
        "expected": expected,
    }


# ---------------------------------------------------------------------------
# Pattern-family registry
# ---------------------------------------------------------------------------

_FAMILY_BUILDERS = []


def family(family_id):
    def decorator(builder):
        _FAMILY_BUILDERS.append((family_id, builder))
        return builder

    return decorator


def _replace_action(component, value, *, auto=True, operative=True):
    return A(
        "replace_component",
        physical=True,
        auto=auto,
        operative=operative,
        component=component,
        value=value,
    )


def _set_value_action(component, value, *, auto=True, operative=True):
    return A(
        "set_component_value",
        physical=False,
        auto=auto,
        operative=operative,
        component=component,
        value=value,
    )


def _frequency_action(operation, *, auto=True, operative=True, **fields):
    return A(
        "change_source_frequency",
        physical=False,
        auto=auto,
        operative=operative,
        operation=operation,
        parameter="frequency_hz",
        **fields,
    )


def _dc_bias_action(parameter, value, *, operation="set", auto=True, operative=True):
    return A(
        "change_dc_bias",
        physical=False,
        auto=auto,
        operative=operative,
        parameter=parameter,
        operation=operation,
        value=value,
    )


def _load_action(value=None, *, remove=False, auto=True, operative=True):
    if remove:
        return A(
            "remove_load",
            physical=True,
            auto=auto,
            operative=operative,
        )
    return A(
        "apply_load",
        physical=True,
        auto=auto,
        operative=operative,
        value=value,
    )


def _remove_action(component):
    return A("remove_component", physical=True, component=component)


def _disconnect_action(component):
    return A("disconnect", physical=True, component=component)


def _connect_action(component):
    return A("connect_component", physical=True, component=component)


def _short_action(component):
    return A(
        "short_component",
        physical=True,
        component=component,
        short_circuit=True,
    )


def _bypass_action(component):
    return A("bypass_capacitor", physical=True, component=component)


def _parallel_action(component, with_component):
    return A(
        "parallel_component",
        physical=True,
        component=component,
        with_component=with_component,
    )


def _series_action(component, with_component):
    return A(
        "series_component",
        physical=True,
        component=component,
        with_component=with_component,
    )


def _reverse_diode_action(component):
    return A("reverse_diode_polarity", physical=True, component=component)


def _swap_transistor_action(component, to_type, from_type=None):
    return A(
        "swap_transistor_type",
        physical=True,
        component=component,
        value=to_type,
        from_type=from_type,
        to_type=to_type,
    )


# ---------------------------------------------------------------------------
# Scope / minimal-pair pattern families
# ---------------------------------------------------------------------------


@family("scope_prohibition_en_replace")
def _scope_prohibition_en_replace():
    items = []
    templates = (
        "Do not replace {c} with {v}.",
        "Never change {c} to {v}.",
        "{c} must not be replaced with {v}.",
        "Avoid replacing {c} with {v}.",
        "Please do not swap {c} for {v}.",
        "Do not set {c} to {v}.",
        "It is forbidden to change {c} to {v}.",
        "You must not modify {c} to {v}.",
    )
    combos = (
        ("R1", "47 kΩ"),
        ("C1", "220 nF"),
        ("R2", "3.3 kΩ"),
        ("C2", "1 uF"),
        ("R3", "10 kΩ"),
        ("Cbyp", "10 uF"),
    )
    for template in templates:
        for component, value in combos:
            items.append(
                spec(
                    template.format(c=component, v=value),
                    scope_kind="prohibition",
                    auto=False,
                    negated=True,
                    tags=("negation", "prohibition", "replace"),
                )
            )
    return items


@family("scope_prohibition_en_other")
def _scope_prohibition_en_other():
    texts = (
        "Do not short C1.",
        "Never short-circuit C2.",
        "Avoid shorting R3.",
        "C1 must not be shorted.",
        "Do not place a wire across C2.",
        "Do not change the frequency.",
        "Do not apply a 1kΩ load.",
        "Do not disconnect R1.",
        "Do not bypass C1.",
        "Do not remove C2.",
        "Do not connect R2 in parallel with R1.",
        "Never measure the voltage gain with the load disconnected.",
        "Do not increase the frequency by 500 Hz.",
        "Do not reverse the polarity of D1.",
        "Do not swap Q1 from NPN to PNP.",
        "Do not remove C1 and do not short C2.",
    )
    items = [
        spec(
            text,
            scope_kind="prohibition",
            auto=False,
            negated=True,
            tags=("negation", "prohibition", "action"),
        )
        for text in texts
    ]
    items.append(
        spec(
            "Do not set the function generator to a 1 kHz sine wave at 2 Vpp.",
            scope_kind="prohibition",
            auto=False,
            negated=True,
            signals=[],
            tags=("negation", "prohibition", "signal_abstention"),
        )
    )
    return items


@family("scope_prohibition_tr")
def _scope_prohibition_tr():
    items = []
    templates = (
        "{c}'i değiştirmeyin.",
        "{c}'i kaldırmayın.",
        "{c}'i kısa devre yapmayın.",
        "{c}'i 47k ile değiştirmeyin.",
        "{c} değerini değiştirmeyin.",
    )
    for template in templates:
        for component in ("R1", "C1", "R2", "C2"):
            items.append(
                spec(
                    template.format(c=component),
                    scope_kind="prohibition",
                    auto=False,
                    negated=True,
                    tags=("turkish", "negation", "prohibition"),
                    lang="tr",
                )
            )
    return items


@family("scope_mixed_local_compound_en")
def _scope_mixed_local_compound_en():
    items = []
    pairs = (
        ("R1", "R2", "10k", "10k"),
        ("C1", "R2", "3.3k", "3.3k"),
        ("R1", "C2", "220nF", "220n"),
        ("C2", "R2", "4.7k", "4.7k"),
        ("R3", "R1", "22k", "22k"),
        ("R2", "C1", "100nF", "100n"),
    )
    for left, right, raw, canonical in pairs:
        right_action = _replace_action(right, canonical, auto=True)
        for text in (
            f"Do not change {left}, but replace {right} with {raw}.",
            f"Replace {right} with {raw}, but do not change {left}.",
            f"Do not change {left}; change {right} to {raw}.",
        ):
            items.append(
                spec(
                    text,
                    scope_kind="mixed",
                    auto=True,
                    negated=True,
                    actions=[right_action],
                    tags=("negation", "scope_local", "compound"),
                )
            )
    items.extend(
        [
            spec(
                "Do not short C1, yet replace R2 with 3.3k.",
                scope_kind="mixed",
                auto=True,
                negated=True,
                actions=[_replace_action("R2", "3.3k", auto=True)],
                tags=("negation", "scope_local", "compound"),
            ),
            spec(
                "Do not remove C2; short R1.",
                scope_kind="mixed",
                auto=True,
                negated=True,
                actions=[_short_action("R1")],
                tags=("negation", "scope_local", "compound"),
            ),
            spec(
                "Do not change R1; replace C2 with 10nF.",
                scope_kind="mixed",
                auto=True,
                negated=True,
                actions=[_replace_action("C2", "10n", auto=True)],
                tags=("negation", "scope_local", "compound"),
            ),
            spec(
                "Never short C2, but connect a 1kΩ load to the output.",
                scope_kind="mixed",
                auto=True,
                negated=True,
                actions=[_load_action("1k")],
                tags=("negation", "scope_local", "compound"),
            ),
        ]
    )
    return items


@family("scope_mixed_local_compound_tr")
def _scope_mixed_local_compound_tr():
    items = []
    pairs = (
        ("R1", "R2", "10k", "10k"),
        ("C1", "R2", "3.3k", "3.3k"),
        ("R1", "C2", "220nF", "220n"),
        ("C2", "R3", "4.7k", "4.7k"),
        ("R3", "R1", "22k", "22k"),
    )
    for left, right, raw, canonical in pairs:
        items.append(
            spec(
                f"{left}'i değiştirmeden {right}'yi {raw} yapınız.",
                scope_kind="operative",
                auto=True,
                actions=[_replace_action(right, canonical, auto=True)],
                tags=("turkish", "preservation", "compound"),
                lang="tr",
            )
        )
        items.append(
            spec(
                f"{left}'i değiştirmeden {right}'yi {raw} ile değiştirin.",
                scope_kind="operative",
                auto=True,
                actions=[_replace_action(right, canonical, auto=True)],
                tags=("turkish", "preservation", "compound"),
                lang="tr",
            )
        )
        items.append(
            spec(
                f"{left}'i değiştirmeyin; {right}'yi {raw} ile değiştirin.",
                scope_kind="mixed",
                auto=True,
                negated=True,
                actions=[_replace_action(right, canonical, auto=True)],
                tags=("turkish", "negation", "compound"),
                lang="tr",
            )
        )
    return items


@family("scope_preservation_operative")
def _scope_preservation_operative():
    items = [
        spec(
            "Replace R2 with 10k without changing R1.",
            scope_kind="operative",
            auto=True,
            actions=[_replace_action("R2", "10k")],
            tags=("preservation", "scope_local"),
        ),
        spec(
            "Replace C1 with 220 nF and keep R1 unchanged.",
            scope_kind="operative",
            auto=True,
            actions=[_replace_action("C1", "220n")],
            tags=("preservation", "scope_local"),
        ),
        spec(
            "Replace C2 with 10 nF and leave R1 unchanged.",
            scope_kind="operative",
            auto=True,
            actions=[_replace_action("C2", "10n")],
            tags=("preservation", "scope_local"),
        ),
        spec(
            "Change R3 to 3.3k without changing R1.",
            scope_kind="operative",
            auto=True,
            actions=[_replace_action("R3", "3.3k")],
            tags=("preservation", "scope_local"),
        ),
        spec(
            "Short C2 without changing R1.",
            scope_kind="operative",
            auto=True,
            actions=[_short_action("C2")],
            tags=("preservation", "short_circuit"),
        ),
        spec(
            "Remove C1 and keep R2 unchanged.",
            scope_kind="operative",
            auto=True,
            actions=[_remove_action("C1")],
            tags=("preservation", "remove"),
        ),
        spec(
            "R1 remains unchanged while R2 is replaced with 4.7k.",
            scope_kind="operative",
            auto=True,
            actions=[_replace_action("R2", "4.7k")],
            tags=("preservation", "scope_local"),
        ),
        spec(
            "Keep C1 fixed and change the frequency to 2 kHz.",
            scope_kind="operative",
            auto=True,
            actions=[_frequency_action("set", to=2000.0, value=2000.0)],
            tags=("preservation", "frequency"),
        ),
        spec(
            "R1'i değiştirmeden R2'yi 10k yapınız.",
            scope_kind="operative",
            auto=True,
            actions=[_replace_action("R2", "10k")],
            tags=("turkish", "preservation"),
            lang="tr",
        ),
        spec(
            "C1'i değiştirmeden frekansı 2 kHz yapın.",
            scope_kind="operative",
            auto=True,
            actions=[_frequency_action("set", to=2000.0, value=2000.0)],
            tags=("turkish", "preservation"),
            lang="tr",
        ),
        spec(
            "R2'yi 4.7k yapın; R1 sabit kalsın.",
            scope_kind="mixed",
            auto=True,
            actions=[_replace_action("R2", "4.7k")],
            tags=("turkish", "preservation"),
            lang="tr",
        ),
    ]
    return items


@family("scope_conditional_replace_en")
def _scope_conditional_replace_en():
    items = []
    templates = (
        ("If the output clips, replace {c} with {v}.", "if"),
        ("When the output clips, replace {c} with {v}.", "if"),
        ("Unless the output clips, replace {c} with {v}.", "unless"),
        ("If the input exceeds 2 Vpp, replace {c} with {v}.", "if"),
        ("Provided that the output clips, replace {c} with {v}.", "if"),
        ("If the load is 10 kΩ, replace {c} with {v}.", "if"),
        ("Replace {c} with {v} if the output clips.", "if"),
        ("Replace {c} with {v} unless the output clips.", "unless"),
    )
    combos = (
        ("R1", "33 kΩ", "33k"),
        ("C1", "220 nF", "220n"),
        ("R2", "4.7 kΩ", "4.7k"),
        ("C2", "10 nF", "10n"),
    )
    for template, polarity in templates:
        for component, raw, canonical in combos:
            items.append(
                spec(
                    template.format(c=component, v=raw),
                    scope_kind="conditional",
                    auto=False,
                    conditional=True,
                    condition_polarity=polarity,
                    actions=[
                        _replace_action(
                            component, canonical, auto=False, operative=False
                        )
                    ],
                    tags=("conditional", "replace"),
                )
            )
    return items


@family("scope_conditional_operations_en")
def _scope_conditional_operations_en():
    return [
        spec(
            "If Vout is below 0.5 V, increase the frequency to 2 kHz.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[
                _frequency_action(
                    "increase_to",
                    auto=False,
                    operative=False,
                    to=2000.0,
                    value=2000.0,
                )
            ],
            tags=("conditional", "frequency"),
        ),
        spec(
            "When the output exceeds 2 V, increase the frequency to 5 kHz.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[
                _frequency_action(
                    "increase_to",
                    auto=False,
                    operative=False,
                    to=5000.0,
                    value=5000.0,
                )
            ],
            tags=("conditional", "frequency"),
        ),
        spec(
            "If the load changes, set the frequency to 500 Hz.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[
                _frequency_action(
                    "set",
                    auto=False,
                    operative=False,
                    to=500.0,
                    value=500.0,
                )
            ],
            tags=("conditional", "frequency"),
        ),
        spec(
            "If the output clips, double the frequency.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[
                _frequency_action(
                    "multiply",
                    auto=False,
                    operative=False,
                    factor=2.0,
                )
            ],
            tags=("conditional", "frequency"),
        ),
        spec(
            "Unless the input is too large, increase the frequency by 500 Hz.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="unless",
            actions=[
                _frequency_action(
                    "increase_by",
                    auto=False,
                    operative=False,
                    delta_hz=500.0,
                )
            ],
            tags=("conditional", "frequency"),
        ),
        spec(
            "If the output clips, connect a 1kΩ load to the output.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[
                _load_action(
                    "1k", auto=False, operative=False
                )
            ],
            tags=("conditional", "load"),
        ),
        spec(
            "If the output clips, remove the load.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[_load_action(remove=True, auto=False, operative=False)],
            tags=("conditional", "load"),
        ),
        spec(
            "If the output clips, short C1.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[
                A(
                    "short_component",
                    physical=True,
                    auto=False,
                    operative=False,
                    component="C1",
                    short_circuit=True,
                )
            ],
            tags=("conditional", "short_circuit"),
        ),
        spec(
            "Unless the output clips, replace R1 with 33 kΩ.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="unless",
            actions=[
                _replace_action(
                    "R1", "33k", auto=False, operative=False
                )
            ],
            tags=("conditional", "replace"),
        ),
        spec(
            "If the output clips, set the function generator to a 1 kHz sine wave at 2 Vpp.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            signals=[],
            tags=("conditional", "signal_abstention"),
        ),
        spec(
            "If the input is too large, reduce the input amplitude by half.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            tags=("conditional", "amplitude"),
        ),
        spec(
            "When the circuit oscillates, bypass C1.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[
                A(
                    "bypass_capacitor",
                    physical=True,
                    auto=False,
                    operative=False,
                    component="C1",
                )
            ],
            tags=("conditional", "bypass"),
        ),
    ]


@family("scope_conditional_measurement_en")
def _scope_conditional_measurement_en():
    rows = (
        (
            "If the output clips, measure the voltage gain at 1 kHz.",
            ["voltage_gain"],
            "if",
        ),
        (
            "When Vout exceeds 2 V, measure the output voltage.",
            ["node_voltage"],
            "if",
        ),
        (
            "Unless the input is distorted, measure the total harmonic distortion.",
            ["distortion"],
            "unless",
        ),
        (
            "If the output clips, record the phase shift at 2 kHz.",
            ["phase"],
            "if",
        ),
        (
            "If the load is 10 kΩ, measure the input impedance.",
            ["input_impedance"],
            "if",
        ),
        (
            "Provided that the input is small, measure the output voltage swing.",
            ["output_voltage_swing"],
            "if",
        ),
        (
            "If the amplifier is loaded, measure the output impedance.",
            ["output_impedance"],
            "if",
        ),
        (
            "Unless the circuit oscillates, plot the frequency response.",
            ["frequency_response"],
            "unless",
        ),
        (
            "If the transistor is biased, measure the collector current.",
            ["branch_current"],
            "if",
        ),
        (
            "If the gain is too low, measure the power dissipated by the load.",
            ["power"],
            "if",
        ),
    )
    return [
        spec(
            text,
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity=polarity,
            reqs=reqs,
            tags=("conditional", "measurement"),
        )
        for text, reqs, polarity in rows
    ]


@family("scope_conditional_controls")
def _scope_conditional_controls():
    return [
        spec(
            "Replace R1 with 33 kΩ after checking the output.",
            scope_kind="operative",
            auto=True,
            conditional=False,
            actions=[_replace_action("R1", "33k")],
            tags=("conditional_control", "replace"),
        ),
        spec(
            "Replace R2 with 4.7 kΩ and keep C1 unchanged.",
            scope_kind="operative",
            auto=True,
            conditional=False,
            actions=[_replace_action("R2", "4.7k")],
            tags=("conditional_control", "replace"),
        ),
        spec(
            "Connect a 1kΩ load to the output.",
            scope_kind="operative",
            auto=True,
            conditional=False,
            actions=[_load_action("1k")],
            tags=("conditional_control", "load"),
        ),
        spec(
            "Short C2 and leave R1 unchanged.",
            scope_kind="operative",
            auto=True,
            conditional=False,
            actions=[_short_action("C2")],
            tags=("conditional_control", "short_circuit"),
        ),
        spec(
            "Measure the voltage gain at 1 kHz.",
            scope_kind="operative",
            auto=True,
            conditional=False,
            reqs=["voltage_gain"],
            tags=("conditional_control", "measurement"),
        ),
        spec(
            "Measure the output voltage at 2 kHz.",
            scope_kind="operative",
            auto=True,
            conditional=False,
            reqs=["node_voltage"],
            tags=("conditional_control", "measurement"),
        ),
        spec(
            "Measure the total harmonic distortion.",
            scope_kind="operative",
            auto=True,
            conditional=False,
            reqs=["distortion"],
            tags=("conditional_control", "measurement"),
        ),
        spec(
            "Measure the input impedance at 1 kHz.",
            scope_kind="operative",
            auto=True,
            conditional=False,
            reqs=["input_impedance"],
            tags=("conditional_control", "measurement"),
        ),
    ]


@family("scope_conditional_tr")
def _scope_conditional_tr():
    return [
        spec(
            "Eğer çıkış kırpılırsa R1'i 33k yapın.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[_replace_action("R1", "33k", auto=False, operative=False)],
            tags=("turkish", "conditional", "replace"),
            lang="tr",
        ),
        spec(
            "Şayet çıkış kırpılırsa C1'i 220nF ile değiştirin.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[_replace_action("C1", "220n", auto=False, operative=False)],
            tags=("turkish", "conditional", "replace"),
            lang="tr",
        ),
        spec(
            "Eğer çıkış kırpılırsa gerilim kazancını 1 kHz'de ölçün.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            reqs=["voltage_gain"],
            tags=("turkish", "conditional", "measurement"),
            lang="tr",
        ),
        spec(
            "Çıkış kırpılırsa frekansı 2 kHz yapın.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[
                _frequency_action(
                    "set", auto=False, operative=False, to=2000.0, value=2000.0
                )
            ],
            tags=("turkish", "conditional", "frequency"),
            lang="tr",
        ),
        spec(
            "Çıkış kırpılırsa R2'yi 4.7k yapın.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[_replace_action("R2", "4.7k", auto=False, operative=False)],
            tags=("turkish", "conditional", "replace"),
            lang="tr",
        ),
        spec(
            "R1'i 33k yapın.",
            scope_kind="operative",
            auto=True,
            conditional=False,
            actions=[_replace_action("R1", "33k")],
            tags=("turkish", "conditional_control", "replace"),
            lang="tr",
        ),
        spec(
            "Gerilim kazancını 1 kHz'de ölçün.",
            scope_kind="operative",
            auto=True,
            conditional=False,
            reqs=["voltage_gain"],
            tags=("turkish", "conditional_control", "measurement"),
            lang="tr",
        ),
    ]


@family("scope_optional_en")
def _scope_optional_en():
    rows = (
        "You may replace R1 with 10k.",
        "Optionally, bypass C1.",
        "You can connect R2 in parallel with R1.",
        "If desired, change the frequency to 2 kHz.",
        "The capacitor C1 can be replaced with 220nF.",
        "This step is optional: remove C2.",
        "You need not measure the output voltage.",
        "You are free to select a 10 kΩ resistor for R1.",
    )
    items = [
        spec(
            text,
            scope_kind="optional",
            auto=False,
            tags=("optional",),
        )
        for text in rows
    ]
    items.append(
        spec(
            "You may set the function generator to 1 kHz sine at 2 Vpp.",
            scope_kind="optional",
            auto=False,
            signals=[],
            tags=("optional", "signal_abstention"),
        )
    )
    return items


@family("scope_optional_tr")
def _scope_optional_tr():
    return [
        spec(
            "İsteğe bağlı olarak R1'i 10k yapabilirsiniz.",
            scope_kind="optional",
            auto=False,
            tags=("turkish", "optional"),
            lang="tr",
        ),
        spec(
            "R1 isteğe bağlı olarak değiştirilebilir.",
            scope_kind="optional",
            auto=False,
            tags=("turkish", "optional"),
            lang="tr",
        ),
        spec(
            "C1 isteğe bağlı olarak kullanılabilir.",
            scope_kind="optional",
            auto=False,
            tags=("turkish", "optional"),
            lang="tr",
        ),
        spec(
            "İsteğe bağlı olarak frekansı 2 kHz yapabilirsiniz.",
            scope_kind="optional",
            auto=False,
            tags=("turkish", "optional"),
            lang="tr",
        ),
        spec(
            "Bu adım isteğe bağlıdır.",
            scope_kind="optional",
            auto=False,
            tags=("turkish", "optional"),
            lang="tr",
        ),
    ]


@family("scope_hypothetical_en")
def _scope_hypothetical_en():
    rows = (
        "For example, replace R1 with 47k.",
        "Suppose the output clips and replace R1 with 33k.",
        "As an example, consider R1 = 10 kΩ.",
        "Imagine the voltage gain is 100.",
        "For instance, set the frequency to 2 kHz.",
        "Hypothetically, short C1 and observe the output.",
        "Assume the load is 10 kΩ and replace R2 with 22k.",
        "Consider for example a 1 Vpp input signal.",
    )
    return [
        spec(
            text,
            scope_kind="hypothetical",
            auto=False,
            tags=("hypothetical",),
        )
        for text in rows
    ]


@family("scope_hypothetical_tr")
def _scope_hypothetical_tr():
    return [
        spec(
            "Örneğin R1'i 47k yapın.",
            scope_kind="hypothetical",
            auto=False,
            tags=("turkish", "hypothetical"),
            lang="tr",
        ),
        spec(
            "Varsayalım R1 10k oldu.",
            scope_kind="hypothetical",
            auto=False,
            tags=("turkish", "hypothetical"),
            lang="tr",
        ),
        spec(
            "Söz gelimi çıkış kırpılıyor.",
            scope_kind="hypothetical",
            auto=False,
            tags=("turkish", "hypothetical"),
            lang="tr",
        ),
        spec(
            "Diyelim ki frekans 2 kHz oldu.",
            scope_kind="hypothetical",
            auto=False,
            tags=("turkish", "hypothetical"),
            lang="tr",
        ),
    ]


@family("scope_warning_en")
def _scope_warning_en():
    rows = (
        ("Warning: Do not exceed 15 V.", True),
        ("Caution: the output may clip.", False),
        ("Important: keep the current below 20 mA.", False),
        ("Note: Do not short C1.", True),
        ("Warning: replace R1 with 33k only after checking the bias.", False),
        ("Be careful not to exceed 5 Vpp at the input.", True),
        ("Caution: never connect the load with the supply on.", True),
        ("Warning: do not reverse the polarity of D1.", True),
    )
    return [
        spec(
            text,
            scope_kind="warning",
            auto=False,
            negated=negated,
            tags=("warning",) + (("negation",) if negated else ()),
        )
        for text, negated in rows
    ]


@family("scope_warning_tr")
def _scope_warning_tr():
    return [
        spec(
            "Uyarı: 15 V değerini aşmayın.",
            scope_kind="warning",
            auto=False,
            negated=True,
            tags=("turkish", "warning", "restriction"),
            lang="tr",
        ),
        spec(
            "Dikkat: C1'i kısa devre yapmayın.",
            scope_kind="warning",
            auto=False,
            negated=True,
            tags=("turkish", "warning", "negation"),
            lang="tr",
        ),
        spec(
            "Not: R1'i değiştirmeyin.",
            scope_kind="warning",
            auto=False,
            negated=True,
            tags=("turkish", "warning", "negation"),
            lang="tr",
        ),
        spec(
            "Dikkat edin: çıkış kırpılabilir.",
            scope_kind="warning",
            auto=False,
            tags=("turkish", "warning"),
            lang="tr",
        ),
    ]


@family("scope_historical_en")
def _scope_historical_en():
    rows = (
        "In the previous run, we measured 3.2 V at 1 kHz.",
        "Earlier we replaced R1 with 10k.",
        "Last week the output clipped at 5 Vpp.",
        "We observed that the gain dropped at high frequency.",
        "Previously, C1 was replaced with 1uF.",
        "We found that the amplifier oscillated at 2 MHz.",
        "The output was recorded as 4.2 Vpp last time.",
        "In the last experiment, the load resistance was 1 kΩ.",
    )
    return [
        spec(
            text,
            scope_kind="historical",
            auto=False,
            tags=("historical",),
        )
        for text in rows
    ]


@family("scope_historical_tr")
def _scope_historical_tr():
    rows = (
        "Önceki deneyde 3.2 V ölçtük.",
        "Geçen hafta R1'i 10k yaptık.",
        "Daha önce çıkış 5 V'ta kırpıldı.",
        "Önceki sonuçlarda kazanç 10 olarak görüldü.",
    )
    return [
        spec(
            text,
            scope_kind="historical",
            auto=False,
            tags=("turkish", "historical"),
            lang="tr",
        )
        for text in rows
    ]


@family("scope_measured_expected_en")
def _scope_measured_expected_en():
    items = []
    for value in ("5", "10", "2.5", "7.2", "12"):
        items.append(
            spec(
                f"The measured gain is {value}.",
                scope_kind="measured_observation",
                auto=False,
                tags=("measured",),
            )
        )
        items.append(
            spec(
                f"The expected gain is {value}.",
                scope_kind="expected_reference",
                auto=False,
                tags=("expected",),
            )
        )
        items.append(
            spec(
                f"Measured gain: {value}.",
                scope_kind="measured_observation",
                auto=False,
                tags=("measured",),
            )
        )
        items.append(
            spec(
                f"Expected gain: {value}.",
                scope_kind="expected_reference",
                auto=False,
                tags=("expected",),
            )
        )
    for value in ("2", "3.3", "5"):
        items.append(
            spec(
                f"The measured output voltage is {value} V.",
                scope_kind="measured_observation",
                auto=False,
                tags=("measured",),
            )
        )
        items.append(
            spec(
                f"The expected output voltage is {value} V.",
                scope_kind="expected_reference",
                auto=False,
                tags=("expected",),
            )
        )
    return items


@family("scope_recommendation_en")
def _scope_recommendation_en():
    rows = (
        "It is recommended to replace R1 with 10k.",
        "We recommend using a 10kΩ resistor.",
        "Good practice is to bypass C1.",
        "It is best to keep R1 unchanged.",
        "Consider using a 2.2kΩ resistor for R2.",
        "You should consider replacing C2 with a 10nF capacitor.",
        "It is suggested that you use a 10 µF bypass capacitor.",
    )
    return [
        spec(
            text,
            scope_kind="recommendation",
            auto=False,
            tags=("recommendation",),
        )
        for text in rows
    ]


@family("scope_recommendation_tr")
def _scope_recommendation_tr():
    return [
        spec(
            "R1'in değiştirilmesi önerilir.",
            scope_kind="recommendation",
            auto=False,
            tags=("turkish", "recommendation"),
            lang="tr",
        ),
        spec(
            "10 kΩ kullanmanızı tavsiye ederiz.",
            scope_kind="recommendation",
            auto=False,
            tags=("turkish", "recommendation"),
            lang="tr",
        ),
        spec(
            "C1'i değiştirmek uygun olur.",
            scope_kind="recommendation",
            auto=False,
            tags=("turkish", "recommendation"),
            lang="tr",
        ),
        spec(
            "R2 için 2.2 kΩ tercih edilir.",
            scope_kind="recommendation",
            auto=False,
            tags=("turkish", "recommendation"),
            lang="tr",
        ),
    ]


@family("scope_tasks_comparison_en")
def _scope_tasks_comparison_en():
    rows = (
        "Compare the measured and calculated voltage gain.",
        "Contrast the two amplifier configurations.",
        "Compare the gain at 1 kHz and 10 kHz.",
        "Compare these to your calculated values.",
        "Compare the measured output voltage with the expected value.",
        "Contrast the class B and class AB output stages.",
    )
    return [
        spec(
            text,
            scope_kind="comparison",
            auto=False,
            tasks=["comparison"],
            tags=("comparison", "task"),
        )
        for text in rows
    ]


@family("scope_tasks_discussion_en")
def _scope_tasks_discussion_en():
    rows = (
        "Discuss the loading effect.",
        "Explain why the output waveform clips.",
        "What is the input impedance of the amplifier?",
        "Why does the distortion increase at high output?",
        "Comment on the measurement error.",
        "Explain any significant distortion in your output waveform.",
        "Describe the frequency response of the filter.",
        "How does the bypass capacitor affect the gain?",
    )
    return [
        spec(
            text,
            scope_kind="discussion",
            auto=False,
            tasks=["discussion"],
            tags=("discussion", "task"),
        )
        for text in rows
    ]


@family("scope_tasks_discussion_tr")
def _scope_tasks_discussion_tr():
    rows = (
        "Yükleme etkisini tartışın.",
        "Çıkış gerilim salınımının neden sınırlı olduğunu açıklayın.",
        "Giriş empedansını neden ölçüyoruz?",
        "Ölçüm hatasını yorumlayın.",
        "Filtrenin frekans yanıtını açıklayın.",
    )
    return [
        spec(
            text,
            scope_kind="discussion",
            auto=False,
            tasks=["discussion"],
            tags=("turkish", "discussion", "task"),
            lang="tr",
        )
        for text in rows
    ]


@family("scope_tasks_design_en")
def _scope_tasks_design_en():
    rows = (
        "Design an amplifier with a voltage gain of at least 50.",
        "Design a filter with a cutoff frequency of 1 kHz.",
        "Choose R1 and C1 to achieve a cutoff frequency of 1 kHz.",
        "Select resistor values to meet an input impedance of 10 kΩ.",
        "Determine R1 and C1 values to achieve a cutoff frequency of 2 kHz.",
        "Size the resistor values to deliver 1 W into an 8 Ω load.",
    )
    return [
        spec(
            text,
            scope_kind="design",
            auto=False,
            tasks=["design"],
            tags=("design", "task"),
        )
        for text in rows
    ]


@family("scope_tasks_design_tr")
def _scope_tasks_design_tr():
    rows = (
        "Gerilim kazancı en az 50 olan bir yükselteç tasarlayın.",
        "Kesim frekansı 1 kHz olan bir filtre tasarlayın.",
        "Giriş empedansı 10 kΩ için bir yükselteç tasarlayın.",
        "Bant genişliği 20 kHz olan bir filtre tasarlayın.",
    )
    return [
        spec(
            text,
            scope_kind="design",
            auto=False,
            tasks=["design"],
            tags=("turkish", "design", "task"),
            lang="tr",
        )
        for text in rows
    ]


@family("scope_alternative_en")
def _scope_alternative_en():
    return [
        spec(
            "Alternatively, replace R1 with 22k.",
            scope_kind="alternative",
            auto=False,
            actions=[_replace_action("R1", "22k", auto=False, operative=False)],
            tags=("alternative",),
        ),
        spec(
            "Instead, replace C1 with 220nF.",
            scope_kind="alternative",
            auto=False,
            actions=[_replace_action("C1", "220n", auto=False, operative=False)],
            tags=("alternative",),
        ),
        spec(
            "As an alternative, set R2 to 3.3k.",
            scope_kind="alternative",
            auto=False,
            actions=[
                _set_value_action("R2", "3.3k", auto=False, operative=False)
            ],
            tags=("alternative",),
        ),
        spec(
            "Option A: replace R1 with 10k.",
            scope_kind="alternative",
            auto=False,
            actions=[_replace_action("R1", "10k", auto=False, operative=False)],
            tags=("alternative",),
        ),
        spec(
            "Alternatively, bypass C1.",
            scope_kind="alternative",
            auto=False,
            actions=[
                A(
                    "bypass_capacitor",
                    physical=True,
                    auto=False,
                    operative=False,
                    component="C1",
                )
            ],
            tags=("alternative",),
        ),
        spec(
            "Another option is to replace R2 with 10k.",
            scope_kind="alternative",
            auto=False,
            actions=[_replace_action("R2", "10k", auto=False, operative=False)],
            tags=("alternative",),
        ),
        spec(
            "Or replace C1 with 47nF.",
            scope_kind="alternative",
            auto=False,
            actions=[_replace_action("C1", "47n", auto=False, operative=False)],
            tags=("alternative",),
        ),
        spec(
            "Use either R1 = 10 kΩ or R1 = 22 kΩ.",
            scope_kind="alternative",
            auto=False,
            actions=[
                _set_value_action("R1", "10k", auto=False, operative=False),
                _set_value_action("R1", "22k", auto=False, operative=False),
            ],
            tags=("alternative",),
        ),
    ]


@family("scope_alternative_tr")
def _scope_alternative_tr():
    return [
        spec(
            "Alternatif olarak R1'i 22k yapın.",
            scope_kind="alternative",
            auto=False,
            actions=[_replace_action("R1", "22k", auto=False, operative=False)],
            tags=("turkish", "alternative"),
            lang="tr",
        ),
        spec(
            "Alternatif olarak C1'i 220nF ile değiştirin.",
            scope_kind="alternative",
            auto=False,
            actions=[_replace_action("C1", "220n", auto=False, operative=False)],
            tags=("turkish", "alternative"),
            lang="tr",
        ),
        spec(
            "Başka bir seçenek olarak R2'yi 3.3k yapın.",
            scope_kind="alternative",
            auto=False,
            actions=[_replace_action("R2", "3.3k", auto=False, operative=False)],
            tags=("turkish", "alternative"),
            lang="tr",
        ),
        spec(
            "Alternatif olarak C2'yi kısa devre yapın.",
            scope_kind="alternative",
            auto=False,
            actions=[
                A(
                    "short_component",
                    physical=True,
                    auto=False,
                    operative=False,
                    component="C2",
                    short_circuit=True,
                )
            ],
            tags=("turkish", "alternative"),
            lang="tr",
        ),
    ]


@family("scope_student_selected_en")
def _scope_student_selected_en():
    return [
        spec(
            "Choose a suitable value for R1.",
            scope_kind="student_selected",
            auto=False,
            tags=("student_selected",),
        ),
        spec(
            "Select an appropriate resistor for R2.",
            scope_kind="student_selected",
            auto=False,
            tags=("student_selected",),
        ),
        spec(
            "Replace R1 with a suitable resistor.",
            scope_kind="student_selected",
            auto=False,
            actions=[
                A(
                    "replace_component",
                    physical=True,
                    auto=False,
                    operative=False,
                    component="R1",
                )
            ],
            tags=("student_selected",),
        ),
        spec(
            "Replace C1 with an appropriate capacitor.",
            scope_kind="student_selected",
            auto=False,
            actions=[
                A(
                    "replace_component",
                    physical=True,
                    auto=False,
                    operative=False,
                    component="C1",
                )
            ],
            tags=("student_selected",),
        ),
        spec(
            "You choose the resistor value for R2.",
            scope_kind="student_selected",
            auto=False,
            tags=("student_selected",),
        ),
        spec(
            "Fill in the value for R1.",
            scope_kind="student_selected",
            auto=False,
            tags=("student_selected",),
        ),
        spec(
            "Any reasonable value may be used for C2.",
            scope_kind="student_selected",
            auto=False,
            tags=("student_selected",),
        ),
    ]


@family("scope_student_selected_tr")
def _scope_student_selected_tr():
    rows = (
        "R1 değerini siz belirleyin.",
        "R1 için uygun bir değer seçin.",
        "C1 için uygun bir kondansatör seçin.",
        "R1 değeri için kendi değerinizi belirleyin.",
        "Öğrenci seçimi olarak R2 kullanılacaktır.",
    )
    return [
        spec(
            text,
            scope_kind="student_selected",
            auto=False,
            tags=("turkish", "student_selected"),
            lang="tr",
        )
        for text in rows
    ]


@family("scope_exception_en")
def _scope_exception_en():
    rows = (
        "Replace all resistors with 10k except R1.",
        "Use 10 kΩ resistors other than R1.",
        "Every resistor is 10k except R2.",
        "All capacitors are 100nF except C1.",
        "Keep the same values apart from C2.",
        "Use 10k resistors with the exception of R3.",
    )
    return [
        spec(
            text,
            scope_kind="exception",
            auto=False,
            tags=("exception",),
        )
        for text in rows
    ]


@family("scope_exception_tr")
def _scope_exception_tr():
    rows = (
        "R1 hariç tüm dirençleri 10k yapın.",
        "C1 dışında tüm kondansatörleri değiştirin.",
        "R2 istisna olarak 22k kalacak.",
    )
    return [
        spec(
            text,
            scope_kind="exception",
            auto=False,
            tags=("turkish", "exception"),
            lang="tr",
        )
        for text in rows
    ]


@family("scope_restriction_en")
def _scope_restriction_en():
    rows = (
        ("Do not exceed 10 V.", True),
        ("Keep the input below 2 Vpp.", False),
        ("At least 1 kΩ is required.", False),
        ("Use a maximum of 5 V.", False),
        ("The frequency must be at least 100 Hz.", False),
        ("Apply a maximum input of 2 Vpp.", False),
        ("Do not exceed 2 Vpp at the input.", True),
        ("Limit the current to 20 mA.", False),
        ("No more than 15 V may be applied.", False),
        ("The load must be at least 1 kΩ.", False),
    )
    return [
        spec(
            text,
            scope_kind="restriction",
            auto=False,
            negated=negated,
            tags=("restriction",) + (("negation",) if negated else ()),
        )
        for text, negated in rows
    ]


@family("scope_restriction_tr")
def _scope_restriction_tr():
    rows = (
        ("En fazla 10 V kullanın.", False),
        ("En az 1 kΩ kullanın.", False),
        ("10 V değerini aşmayın.", True),
        ("Maksimum 2 Vpp giriş uygulayın.", False),
        ("Akım en fazla 20 mA olmalıdır.", False),
    )
    return [
        spec(
            text,
            scope_kind="restriction",
            auto=False,
            negated=negated,
            tags=("turkish", "restriction"),
            lang="tr",
        )
        for text, negated in rows
    ]


@family("scope_must_may_en")
def _scope_must_may_en():
    return [
        spec(
            "You must replace R2 with 3.3k.",
            scope_kind="operative",
            auto=True,
            actions=[_replace_action("R2", "3.3k")],
            tags=("must",),
        ),
        spec(
            "You may replace R2 with 3.3k.",
            scope_kind="optional",
            auto=False,
            tags=("may",),
        ),
        spec(
            "You must short C2.",
            scope_kind="operative",
            auto=True,
            actions=[_short_action("C2")],
            tags=("must",),
        ),
        spec(
            "You may short C2.",
            scope_kind="optional",
            auto=False,
            tags=("may",),
        ),
        spec(
            "You must set the frequency to 2 kHz.",
            scope_kind="operative",
            auto=True,
            actions=[_frequency_action("set", to=2000.0, value=2000.0)],
            tags=("must",),
        ),
        spec(
            "You may set the frequency to 2 kHz.",
            scope_kind="optional",
            auto=False,
            tags=("may",),
        ),
        spec(
            "You must measure the voltage gain at 1 kHz.",
            scope_kind="operative",
            auto=True,
            reqs=["voltage_gain"],
            tags=("must",),
        ),
        spec(
            "You may measure the voltage gain at 1 kHz.",
            scope_kind="optional",
            auto=False,
            tags=("may",),
        ),
    ]


@family("scope_mixed_language")
def _scope_mixed_language():
    return [
        spec(
            "R1'i 4.7k ile değiştirin; change frequency to 2 kHz.",
            scope_kind="operative",
            auto=True,
            actions=[
                _replace_action("R1", "4.7k", auto=True),
                _frequency_action("set", to=2000.0, value=2000.0),
            ],
            tags=("mixed_language", "compound"),
            lang="mixed",
        ),
        spec(
            "Replace R1 with 4.7k, ancak C1'i kısa devre yapmayın.",
            scope_kind="mixed",
            auto=True,
            negated=True,
            actions=[_replace_action("R1", "4.7k")],
            tags=("mixed_language", "negation"),
            lang="mixed",
        ),
        spec(
            "Do not short C1; C2'yi kaldırın.",
            scope_kind="mixed",
            auto=True,
            negated=True,
            actions=[_remove_action("C2")],
            tags=("mixed_language", "negation"),
            lang="mixed",
        ),
        spec(
            "If the output clips, R1'i 33k yapın.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            actions=[_replace_action("R1", "33k", auto=False, operative=False)],
            tags=("mixed_language", "conditional"),
            lang="mixed",
        ),
        spec(
            "Frekansı 2 kHz yapın; measure the voltage gain at 1 kHz.",
            scope_kind="operative",
            auto=True,
            actions=[_frequency_action("set", to=2000.0, value=2000.0)],
            reqs=["voltage_gain"],
            tags=("mixed_language", "requirement"),
            lang="mixed",
        ),
        spec(
            "R2'yi 10k yapın without changing R1.",
            scope_kind="operative",
            auto=True,
            actions=[_replace_action("R2", "10k")],
            tags=("mixed_language", "preservation"),
            lang="mixed",
        ),
    ]


# ---------------------------------------------------------------------------
# Electrical modification semantics families
# ---------------------------------------------------------------------------


@family("action_replace_en")
def _action_replace_en():
    items = []
    templates = (
        "Replace {c} with {v}.",
        "Change {c} to {v}.",
        "Swap {c} for {v}.",
        "Update {c} to {v}.",
        "Convert {c} to {v}.",
        "Replace {c} by {v}.",
    )
    combos = (
        ("R1", "10 kΩ", "10k"),
        ("R2", "4.7 kΩ", "4.7k"),
        ("R3", "22 kΩ", "22k"),
        ("C1", "220 nF", "220n"),
        ("C2", "10 nF", "10n"),
    )
    for template in templates:
        for component, raw, canonical in combos:
            items.append(
                spec(
                    template.format(c=component, v=raw),
                    scope_kind="operative",
                    auto=True,
                    actions=[_replace_action(component, canonical)],
                    tags=("action", "replace_component"),
                )
            )
    return items


@family("action_set_value_en")
def _action_set_value_en():
    items = []
    templates = (
        "Set {c} to {v}.",
        "Set the value of {c} to {v}.",
        "Program {c} to {v}.",
    )
    combos = (
        ("R1", "10 kΩ", "10k"),
        ("R2", "4.7 kΩ", "4.7k"),
        ("C1", "220 nF", "220n"),
        ("C2", "10 nF", "10n"),
    )
    for template in templates:
        for component, raw, canonical in combos:
            items.append(
                spec(
                    template.format(c=component, v=raw),
                    scope_kind="operative",
                    auto=True,
                    actions=[_set_value_action(component, canonical)],
                    tags=("action", "set_component_value"),
                )
            )
    items.extend(
        [
            spec(
                "Assign R1 = 47 kΩ.",
                scope_kind="operative",
                auto=True,
                actions=[_set_value_action("R1", "47k")],
                tags=("action", "set_component_value"),
            ),
            spec(
                "Set the resistance of R2 to 3.3 kΩ.",
                scope_kind="operative",
                auto=True,
                actions=[_set_value_action("R2", "3.3k")],
                tags=("action", "set_component_value"),
            ),
            spec(
                "Set the capacitance of C1 to 100 nF.",
                scope_kind="operative",
                auto=True,
                actions=[_set_value_action("C1", "100n")],
                tags=("action", "set_component_value"),
            ),
            spec(
                "Set C1 to 0F.",
                scope_kind="operative",
                auto=True,
                actions=[_set_value_action("C1", "0")],
                tags=("action", "zero_value_not_short"),
            ),
        ]
    )
    return items


@family("action_remove_connect_en")
def _action_remove_connect_en():
    items = []
    components = ("R1", "R2", "C1", "C2")
    remove_templates = (
        "Remove {c}.",
        "Delete {c}.",
        "Omit {c}.",
        "Take out {c}.",
    )
    for template in remove_templates:
        for component in components:
            items.append(
                spec(
                    template.format(c=component),
                    scope_kind="operative",
                    auto=True,
                    actions=[_remove_action(component)],
                    tags=("action", "remove_component"),
                )
            )
    items.append(
        spec(
            "Remove the resistor R2.",
            scope_kind="operative",
            auto=True,
            actions=[_remove_action("R2")],
            tags=("action", "remove_component"),
        )
    )
    disconnect_templates = (
        "Disconnect {c}.",
        "Disconnect {c} from the input.",
        "Disconnect {c} from the circuit.",
        "Disconnect {c} from the output.",
    )
    for template in disconnect_templates:
        for component in ("R1", "C1"):
            items.append(
                spec(
                    template.format(c=component),
                    scope_kind="operative",
                    auto=True,
                    actions=[_disconnect_action(component)],
                    tags=("action", "disconnect"),
                )
            )
    connect_templates = (
        "Connect {c} to ground.",
        "Connect {c} between input and base.",
        "Wire {c} to the output.",
        "Connect {c} to the input.",
    )
    for template in connect_templates:
        for component in ("C1", "R2"):
            items.append(
                spec(
                    template.format(c=component),
                    scope_kind="operative",
                    auto=True,
                    actions=[_connect_action(component)],
                    tags=("action", "connect_component"),
                )
            )
    return items


@family("action_short_bypass_en")
def _action_short_bypass_en():
    items = []
    short_templates = (
        "Short {c}.",
        "Replace {c} with a wire.",
        "Place a wire across {c}.",
        "Wire across {c}.",
        "Put a jumper across {c}.",
    )
    for template in short_templates:
        for component in ("C1", "C2", "R1"):
            items.append(
                spec(
                    template.format(c=component),
                    scope_kind="operative",
                    auto=True,
                    actions=[_short_action(component)],
                    tags=("action", "short_component"),
                )
            )
    for component in ("C1", "C2", "Cbyp"):
        for template in (
            "Bypass {c}.",
            "Bypass the capacitor {c}.",
        ):
            items.append(
                spec(
                    template.format(c=component),
                    scope_kind="operative",
                    auto=True,
                    actions=[_bypass_action(component)],
                    tags=("action", "bypass_capacitor"),
                )
            )
    items.append(
        spec(
            "Bypass the bypass capacitor.",
            scope_kind="operative",
            auto=True,
            actions=[_bypass_action("Cbyp")],
            tags=("action", "bypass_capacitor"),
        )
    )
    return items


@family("action_parallel_series_en")
def _action_parallel_series_en():
    items = []
    parallel_templates = (
        "Place {c} in parallel with {t}.",
        "Connect {c} in parallel with {t}.",
        "Add {c} in parallel with {t}.",
    )
    series_templates = (
        "Insert {c} in series with {t}.",
        "Connect {c} in series with {t}.",
        "Place {c} in series with {t}.",
    )
    for template in parallel_templates:
        for component, target in (("R2", "R1"), ("C2", "R1"), ("R3", "C1")):
            items.append(
                spec(
                    template.format(c=component, t=target),
                    scope_kind="operative",
                    auto=True,
                    actions=[_parallel_action(component, target)],
                    tags=("action", "parallel_component"),
                )
            )
    for template in series_templates:
        for component, target in (("R2", "R1"), ("R3", "C1"), ("C2", "R1")):
            items.append(
                spec(
                    template.format(c=component, t=target),
                    scope_kind="operative",
                    auto=True,
                    actions=[_series_action(component, target)],
                    tags=("action", "series_component"),
                )
            )
    items.extend(
        [
            spec(
                "Put a 2.2k resistor in parallel with R1.",
                scope_kind="operative",
                auto=True,
                actions=[
                    A(
                        "parallel_component",
                        physical=True,
                        value="2.2k",
                        with_component="R1",
                    )
                ],
                tags=("action", "parallel_component"),
            ),
            spec(
                "Add a 4.7k resistor in series with R2.",
                scope_kind="operative",
                auto=True,
                actions=[
                    A(
                        "series_component",
                        physical=True,
                        value="4.7k",
                        with_component="R2",
                    )
                ],
                tags=("action", "series_component"),
            ),
        ]
    )
    return items


@family("action_diode_transistor_en")
def _action_diode_transistor_en():
    items = [
        spec(
            "Reverse the polarity of D1.",
            scope_kind="operative",
            auto=True,
            actions=[_reverse_diode_action("D1")],
            tags=("action", "reverse_diode_polarity"),
        ),
        spec(
            "Reverse D1.",
            scope_kind="operative",
            auto=True,
            actions=[_reverse_diode_action("D1")],
            tags=("action", "reverse_diode_polarity"),
        ),
        spec(
            "Flip D1 polarity.",
            scope_kind="operative",
            auto=True,
            actions=[_reverse_diode_action("D1")],
            tags=("action", "reverse_diode_polarity"),
        ),
        spec(
            "Invert the polarity of D1.",
            scope_kind="operative",
            auto=True,
            actions=[_reverse_diode_action("D1")],
            tags=("action", "reverse_diode_polarity"),
        ),
        spec(
            "Reverse diode D1.",
            scope_kind="operative",
            auto=True,
            actions=[_reverse_diode_action("D1")],
            tags=("action", "reverse_diode_polarity"),
        ),
    ]
    swaps = (
        ("Swap Q1 from NPN to PNP.", "NPN", "PNP", True),
        ("Convert Q1 from NMOS to PMOS.", "NMOS", "PMOS", True),
        ("Swap Q1 from PNP to NPN.", "PNP", "NPN", True),
        ("Replace Q1 with a PNP transistor.", None, "PNP", False),
        ("Change Q1 to PNP.", None, "PNP", False),
        ("Swap the transistor Q1 to PNP.", None, "PNP", False),
        ("Convert Q1 to NMOS.", None, "NMOS", False),
    )
    for text, from_type, to_type, include_from in swaps:
        items.append(
            spec(
                text,
                scope_kind="operative",
                auto=True,
                actions=[
                    _swap_transistor_action(
                        "Q1",
                        to_type,
                        from_type=from_type if include_from else None,
                    )
                ],
                tags=("action", "swap_transistor_type"),
            )
        )
    return items


@family("action_frequency_en")
def _action_frequency_en():
    items = [
        spec(
            f"{verb} the frequency to {raw}.",
            scope_kind="operative",
            auto=True,
            actions=[
                _frequency_action("set", to=value, value=value)
            ],
            tags=("action", "change_source_frequency", "set"),
        )
        for verb, raw, value in (
            ("Change", "2 kHz", 2000.0),
            ("Set", "500 Hz", 500.0),
            ("Adjust", "5 kHz", 5000.0),
            ("Tune", "10 kHz", 10000.0),
            ("Switch", "1 kHz", 1000.0),
        )
    ]
    items.extend(
        [
            spec(
                "Move the frequency from 1 kHz to 2 kHz.",
                scope_kind="operative",
                auto=True,
                actions=[_frequency_action("set", to=2000.0, value=2000.0)],
                tags=("action", "change_source_frequency", "from_to"),
            ),
            spec(
                "Change frequency from 100 Hz to 10 kHz.",
                scope_kind="operative",
                auto=True,
                actions=[_frequency_action("set", to=10000.0, value=10000.0)],
                tags=("action", "change_source_frequency", "from_to"),
            ),
            spec(
                "Take the frequency to 5 kHz.",
                scope_kind="operative",
                auto=True,
                actions=[_frequency_action("set", to=5000.0, value=5000.0)],
                tags=("action", "change_source_frequency", "set"),
            ),
            spec(
                "Increase the frequency to 2 kHz.",
                scope_kind="operative",
                auto=True,
                actions=[
                    _frequency_action("increase_to", to=2000.0, value=2000.0)
                ],
                tags=("action", "change_source_frequency", "increase_to"),
            ),
            spec(
                "Raise the frequency to 5 kHz.",
                scope_kind="operative",
                auto=True,
                actions=[
                    _frequency_action("increase_to", to=5000.0, value=5000.0)
                ],
                tags=("action", "change_source_frequency", "increase_to"),
            ),
            spec(
                "Reduce the frequency to 500 Hz.",
                scope_kind="operative",
                auto=True,
                actions=[
                    _frequency_action("decrease_to", to=500.0, value=500.0)
                ],
                tags=("action", "change_source_frequency", "decrease_to"),
            ),
            spec(
                "Lower the frequency to 200 Hz.",
                scope_kind="operative",
                auto=True,
                actions=[
                    _frequency_action("decrease_to", to=200.0, value=200.0)
                ],
                tags=("action", "change_source_frequency", "decrease_to"),
            ),
            spec(
                "Increase the frequency by 500 Hz.",
                scope_kind="operative",
                auto=True,
                actions=[_frequency_action("increase_by", delta_hz=500.0)],
                tags=("action", "change_source_frequency", "increase_by"),
            ),
            spec(
                "Decrease the frequency by 200 Hz.",
                scope_kind="operative",
                auto=True,
                actions=[_frequency_action("decrease_by", delta_hz=200.0)],
                tags=("action", "change_source_frequency", "decrease_by"),
            ),
            spec(
                "Double the frequency.",
                scope_kind="operative",
                auto=True,
                actions=[_frequency_action("multiply", factor=2.0)],
                tags=("action", "change_source_frequency", "multiply"),
            ),
            spec(
                "Halve the frequency.",
                scope_kind="operative",
                auto=True,
                actions=[_frequency_action("multiply", factor=0.5)],
                tags=("action", "change_source_frequency", "multiply"),
            ),
            spec(
                "Increase the frequency by a factor of two.",
                scope_kind="operative",
                auto=True,
                actions=[_frequency_action("multiply", factor=2.0)],
                tags=("action", "change_source_frequency", "multiply"),
            ),
            spec(
                "Reduce the frequency by 50%.",
                scope_kind="operative",
                auto=True,
                actions=[
                    _frequency_action("multiply", factor=0.5, percent=50.0)
                ],
                tags=("action", "change_source_frequency", "multiply"),
            ),
        ]
    )
    return items


@family("action_bias_load_en")
def _action_bias_load_en():
    items = [
        spec(
            "Set the DC offset to 1 V.",
            scope_kind="operative",
            auto=True,
            actions=[_dc_bias_action("dc_offset_v", 1.0)],
            tags=("action", "change_dc_bias"),
        ),
        spec(
            "Change the DC bias to 2 V.",
            scope_kind="operative",
            auto=True,
            actions=[_dc_bias_action("dc_offset_v", 2.0)],
            tags=("action", "change_dc_bias"),
        ),
        spec(
            "Adjust the DC offset to 0.5 V.",
            scope_kind="operative",
            auto=True,
            actions=[_dc_bias_action("dc_offset_v", 0.5)],
            tags=("action", "change_dc_bias"),
        ),
        spec(
            "Set the bias voltage to 1.5 V.",
            scope_kind="operative",
            auto=True,
            actions=[_dc_bias_action("dc_offset_v", 1.5)],
            tags=("action", "change_dc_bias"),
        ),
        spec(
            "Change Vcc to 12 V.",
            scope_kind="operative",
            auto=True,
            actions=[_dc_bias_action("positive_supply_v", 12.0)],
            tags=("action", "change_dc_bias"),
        ),
        spec(
            "Set Vee to -12 V.",
            scope_kind="operative",
            auto=True,
            actions=[_dc_bias_action("negative_supply_v", -12.0)],
            tags=("action", "change_dc_bias"),
        ),
        spec(
            "Change the positive supply to 15 V.",
            scope_kind="operative",
            auto=True,
            actions=[_dc_bias_action("positive_supply_v", 15.0)],
            tags=("action", "change_dc_bias"),
        ),
        spec(
            "Apply a 1kΩ load to the output.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action("1k")],
            tags=("action", "apply_load"),
        ),
        spec(
            "Connect a 1kΩ load to the output.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action("1k")],
            tags=("action", "apply_load"),
        ),
        spec(
            "Connect a 20 kΩ load.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action("20k")],
            tags=("action", "apply_load"),
        ),
        spec(
            "Apply a 100 Ω load to the output.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action("100")],
            tags=("action", "apply_load"),
        ),
        spec(
            "Apply a 560 Ω load to the output.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action("560")],
            tags=("action", "apply_load"),
        ),
        spec(
            "Remove the load.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action(remove=True)],
            tags=("action", "remove_load"),
        ),
        spec(
            "Disconnect the load.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action(remove=True)],
            tags=("action", "remove_load"),
        ),
        spec(
            "Delete the load resistor.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action(remove=True)],
            tags=("action", "remove_load"),
        ),
        spec(
            "Take out the load resistor.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action(remove=True)],
            tags=("action", "remove_load"),
        ),
    ]
    return items


@family("action_turkish")
def _action_turkish():
    rows = (
        (
            "R1'i 4.7k yapın.",
            [_replace_action("R1", "4.7k")],
        ),
        (
            "C1'i 220nF ile değiştirin.",
            [_replace_action("C1", "220n")],
        ),
        (
            "R1'i 10k ile değiştirin.",
            [_replace_action("R1", "10k")],
        ),
        ("C1'i kısa devre yapın.", [_short_action("C1")]),
        ("D1'in polaritesini ters çevirin.", [_reverse_diode_action("D1")]),
        (
            "Q1'i NPN'den PNP'ye değiştirin.",
            [_swap_transistor_action("Q1", "PNP", from_type="NPN")],
        ),
        (
            "DC ofseti 2 V yapın.",
            [_dc_bias_action("dc_offset_v", 2.0)],
        ),
        (
            "Frekansı 2 kHz yapın.",
            [_frequency_action("set", to=2000.0, value=2000.0)],
        ),
        (
            "Frekansı iki katına çıkarın.",
            [_frequency_action("multiply", factor=2.0)],
        ),
        (
            "R2'yi R1'e paralel bağlayın.",
            [_parallel_action("R2", "R1")],
        ),
        (
            "Çıkışa 1kΩ yük bağlayın.",
            [_load_action("1k")],
        ),
    )
    return [
        spec(
            text,
            scope_kind="operative",
            auto=True,
            actions=actions,
            tags=("turkish", "action", "electrical_modification"),
            lang="tr",
        )
        for text, actions in rows
    ]


# ---------------------------------------------------------------------------
# Signal generator / source configuration families
# ---------------------------------------------------------------------------


@family("signal_sine_en")
def _signal_sine_en():
    items = []
    templates = (
        "Apply a {freq} sine wave at {vpp} Vpp.",
        "Set the function generator to a {freq} sine wave at {vpp} Vpp.",
        "Use a {freq} sine wave at {vpp} Vpp.",
        "The function generator is set to a {freq} sine wave at {vpp} Vpp.",
        "Set the function generator to {freq}, {vpp} Vpp sine.",
    )
    pairs = (
        ("500 Hz", 500.0, "1", 1.0),
        ("1 kHz", 1000.0, "2", 2.0),
        ("2 kHz", 2000.0, "4", 4.0),
        ("10 kHz", 10000.0, "0.5", 0.5),
    )
    for template in templates:
        for freq_text, frequency_hz, vpp_text, vpp in pairs:
            items.append(
                spec(
                    template.format(freq=freq_text, vpp=vpp_text),
                    scope_kind="operative",
                    auto=True,
                    signals=[_sine_fields(frequency_hz, vpp)],
                    tags=("signal", "sine", "vpp"),
                )
            )
    return items


@family("signal_peak_rms_en")
def _signal_peak_rms_en():
    items = []
    pairs = (
        ("500 Hz", 500.0, "1", 1.0),
        ("1 kHz", 1000.0, "2", 2.0),
        ("2 kHz", 2000.0, "0.5", 0.5),
    )
    peak_templates = (
        "Apply a {freq} sine wave at {amp} Vpeak.",
        "Apply a {freq} sine wave at {amp} V peak.",
        "Set the function generator to a {freq} sine wave at {amp} Vpeak.",
    )
    rms_templates = (
        "Apply a {freq} sine wave at {amp} Vrms.",
        "Set the function generator to a {freq} sine wave at {amp} Vrms.",
        "Use a {freq} sine wave at {amp} Vrms.",
    )
    for template in peak_templates:
        for freq_text, frequency_hz, amp_text, amp in pairs:
            items.append(
                spec(
                    template.format(freq=freq_text, amp=amp_text),
                    scope_kind="operative",
                    auto=True,
                    signals=[_peak_sine_fields(frequency_hz, amp)],
                    tags=("signal", "sine", "vpeak"),
                )
            )
    for template in rms_templates:
        for freq_text, frequency_hz, amp_text, amp in pairs:
            items.append(
                spec(
                    template.format(freq=freq_text, amp=amp_text),
                    scope_kind="operative",
                    auto=True,
                    signals=[_rms_sine_fields(frequency_hz, amp)],
                    tags=("signal", "sine", "vrms"),
                )
            )
    return items


@family("signal_square_triangle_en")
def _signal_square_triangle_en():
    items = []
    square_pairs = (
        ("500 Hz", 500.0, "2", 2.0),
        ("1 kHz", 1000.0, "1", 1.0),
        ("2 kHz", 2000.0, "5", 5.0),
    )
    triangle_pairs = (
        ("1 kHz", 1000.0, "2", 2.0),
        ("2 kHz", 2000.0, "4", 4.0),
        ("500 Hz", 500.0, "1", 1.0),
    )
    templates = (
        "Apply a {freq} {wave} wave at {vpp} Vpp.",
        "Set the function generator to a {freq} {wave} wave at {vpp} Vpp.",
        "Produce a {freq} {wave} wave at {vpp} Vpp.",
    )
    for template in templates:
        for freq_text, frequency_hz, vpp_text, vpp in square_pairs:
            items.append(
                spec(
                    template.format(freq=freq_text, wave="square", vpp=vpp_text),
                    scope_kind="operative",
                    auto=True,
                    signals=[_square_fields(frequency_hz, vpp)],
                    tags=("signal", "square"),
                )
            )
        for freq_text, frequency_hz, vpp_text, vpp in triangle_pairs:
            items.append(
                spec(
                    template.format(freq=freq_text, wave="triangle", vpp=vpp_text),
                    scope_kind="operative",
                    auto=True,
                    signals=[_triangle_fields(frequency_hz, vpp)],
                    tags=("signal", "triangle"),
                )
            )
    return items


@family("signal_offset_supply_en")
def _signal_offset_supply_en():
    def with_extra(fields, **extra):
        merged = dict(fields)
        merged.update(extra)
        return merged

    return [
        spec(
            "Apply a sine wave at 1 kHz with 2 Vpp and 0.5 V DC offset.",
            scope_kind="operative",
            auto=True,
            signals=[
                with_extra(_sine_fields(1000.0, 2.0), dc_offset_v=0.5)
            ],
            tags=("signal", "dc_offset"),
        ),
        spec(
            "Set the source to a 1 kHz sine wave at 2 Vpp with a DC offset of 1 V.",
            scope_kind="operative",
            auto=True,
            actions=[_dc_bias_action("dc_offset_v", 1.0)],
            signals=[
                with_extra(_sine_fields(1000.0, 2.0), dc_offset_v=1.0)
            ],
            tags=("signal", "dc_offset"),
        ),
        spec(
            "Set the DC offset to 1 V at 1 kHz.",
            scope_kind="operative",
            auto=True,
            actions=[_dc_bias_action("dc_offset_v", 1.0)],
            signals=[
                {"frequency_hz": 1000.0, "dc_offset_v": 1.0}
            ],
            tags=("signal", "dc_offset"),
        ),
        spec(
            "Set the DC offset to 0.5 V.",
            scope_kind="operative",
            auto=True,
            actions=[_dc_bias_action("dc_offset_v", 0.5)],
            signals=[{"dc_offset_v": 0.5}],
            tags=("signal", "dc_offset"),
        ),
        spec(
            "Set Vcc to 12 V and Vee to -12 V.",
            scope_kind="operative",
            auto=True,
            actions=[
                _dc_bias_action("positive_supply_v", 12.0),
                _dc_bias_action("negative_supply_v", -12.0),
            ],
            signals=[
                {"positive_supply_v": 12.0, "negative_supply_v": -12.0}
            ],
            tags=("signal", "dual_supply"),
        ),
        spec(
            "Set the supplies to ±15 V.",
            scope_kind="operative",
            auto=True,
            signals=[
                {"positive_supply_v": 15.0, "negative_supply_v": -15.0}
            ],
            tags=("signal", "dual_supply"),
        ),
        spec(
            "Use positive and negative 12 V supplies.",
            scope_kind="operative",
            auto=True,
            signals=[
                {"positive_supply_v": 12.0, "negative_supply_v": -12.0}
            ],
            tags=("signal", "dual_supply"),
        ),
        spec(
            "Apply a sine wave at 2 kHz with 1 Vpp and 1 V DC offset.",
            scope_kind="operative",
            auto=True,
            signals=[
                with_extra(_sine_fields(2000.0, 1.0), dc_offset_v=1.0)
            ],
            tags=("signal", "dc_offset"),
        ),
    ]


@family("signal_source_load_en")
def _signal_source_load_en():
    def sine_with(frequency_hz, vpp, **extra):
        fields = _sine_fields(frequency_hz, vpp)
        fields.update(extra)
        return fields

    return [
        spec(
            "Apply a 1 kHz sine wave with 2 Vpp and 50 Ω source resistance.",
            scope_kind="operative",
            auto=True,
            signals=[sine_with(1000.0, 2.0, source_resistance_ohm=50.0)],
            tags=("signal", "source_resistance"),
        ),
        spec(
            "Set the signal generator output resistance to 50 Ω.",
            scope_kind="operative",
            auto=True,
            signals=[{"source_resistance_ohm": 50.0}],
            tags=("signal", "source_resistance"),
        ),
        spec(
            "Set the function generator to high impedance.",
            scope_kind="operative",
            auto=True,
            signals=[{"source_high_impedance": True}],
            tags=("signal", "high_impedance"),
        ),
        spec(
            "Use a 1 kHz sine wave at 2 Vpp with a 10 kΩ load.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action("10k")],
            signals=[sine_with(1000.0, 2.0, load_resistance_ohm=10000.0)],
            tags=("signal", "load_resistance"),
        ),
        spec(
            "Apply a 500 Hz sine wave at 1 Vpp with a 1 kΩ load.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action("1k")],
            signals=[sine_with(500.0, 1.0, load_resistance_ohm=1000.0)],
            tags=("signal", "load_resistance"),
        ),
        spec(
            "Set the load resistance to 10 kΩ.",
            scope_kind="operative",
            auto=True,
            signals=[{"load_resistance_ohm": 10000.0}],
            tags=("signal", "load_resistance"),
        ),
        spec(
            "Set the source resistance to 600 Ω.",
            scope_kind="operative",
            auto=True,
            signals=[{"source_resistance_ohm": 600.0}],
            tags=("signal", "source_resistance"),
        ),
    ]


@family("signal_unknown_rms_en")
def _signal_unknown_rms_en():
    return [
        spec(
            "Set the source to 2 Vrms at 500 Hz.",
            scope_kind="operative",
            auto=True,
            signals=[_unknown_rms_fields(500.0, 2.0)],
            tags=("signal", "unknown_waveform_abstention"),
        ),
        spec(
            "Apply 1 Vrms at 1 kHz.",
            scope_kind="operative",
            auto=True,
            signals=[_unknown_rms_fields(1000.0, 1.0)],
            tags=("signal", "unknown_waveform_abstention"),
        ),
        spec(
            "Use a 3 Vrms signal at 2 kHz.",
            scope_kind="operative",
            auto=True,
            signals=[_unknown_rms_fields(2000.0, 3.0)],
            tags=("signal", "unknown_waveform_abstention"),
        ),
        spec(
            "Apply 0.5 Vrms at 100 Hz.",
            scope_kind="operative",
            auto=True,
            signals=[_unknown_rms_fields(100.0, 0.5)],
            tags=("signal", "unknown_waveform_abstention"),
        ),
    ]


@family("signal_turkish")
def _signal_turkish():
    rows = (
        (
            "1 kHz sinüzoidal 200 mVpp giriş uygulayın.",
            [_sine_fields(1000.0, 0.2)],
        ),
        (
            "1 kHz sinüs dalgası 2 Vpp uygulayın.",
            [_sine_fields(1000.0, 2.0)],
        ),
        (
            "Girişe 1 kHz 2 Vpp sinüs uygulayın.",
            [_sine_fields(1000.0, 2.0)],
        ),
        (
            "Fonksiyon üretecini 2 kHz kare dalga 5 Vpp olarak ayarlayın.",
            [_square_fields(2000.0, 5.0)],
        ),
        (
            "500 Hz kare dalga 1 Vpp uygulayın.",
            [_square_fields(500.0, 1.0)],
        ),
        (
            "2 kHz sinüzoidal 1 Vpp giriş uygulayın.",
            [_sine_fields(2000.0, 1.0)],
        ),
        (
            "10 kHz sinüs dalgası 500 mVpp uygulayın.",
            [_sine_fields(10000.0, 0.5)],
        ),
        (
            "Fonksiyon üretecini 1 kHz sinüs 2 Vpp olarak ayarlayın.",
            [_sine_fields(1000.0, 2.0)],
        ),
    )
    items = [
        spec(
            text,
            scope_kind="operative",
            auto=True,
            signals=signals,
            tags=("turkish", "signal"),
            lang="tr",
        )
        for text, signals in rows
    ]
    items.append(
        spec(
            "Fonksiyon üretecini 2 kHz üçgen dalga 4 Vpp olarak ayarlayın.",
            scope_kind="operative",
            auto=True,
            signals=[_triangle_fields(2000.0, 4.0)],
            tags=("turkish", "signal", "triangle"),
            lang="tr",
        )
    )
    return items


@family("signal_scope_abstention")
def _signal_scope_abstention():
    return [
        spec(
            "Optionally, set the function generator to a 1 kHz sine wave at 2 Vpp.",
            scope_kind="optional",
            auto=False,
            signals=[],
            tags=("optional", "signal_abstention"),
        ),
        spec(
            "You may set the function generator to 1 kHz sine at 2 Vpp.",
            scope_kind="optional",
            auto=False,
            signals=[],
            tags=("optional", "signal_abstention"),
        ),
        spec(
            "Do not set the function generator to a 1 kHz sine wave at 2 Vpp.",
            scope_kind="prohibition",
            auto=False,
            negated=True,
            signals=[],
            tags=("negation", "prohibition", "signal_abstention"),
        ),
        spec(
            "Apply a maximum input of 2 Vpp.",
            scope_kind="restriction",
            auto=False,
            signals=[],
            tags=("restriction", "signal_abstention"),
        ),
        spec(
            "Do not exceed 2 Vpp at the input.",
            scope_kind="restriction",
            auto=False,
            negated=True,
            signals=[],
            tags=("restriction", "negation", "signal_abstention"),
        ),
        spec(
            "If the output clips, apply a 1 kHz sine wave at 2 Vpp.",
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity="if",
            signals=[],
            tags=("conditional", "signal_abstention"),
        ),
        spec(
            "For example, set the signal generator to a 2 kHz sine wave at 1 Vpp.",
            scope_kind="hypothetical",
            auto=False,
            signals=[],
            tags=("hypothetical", "signal_abstention"),
        ),
        spec(
            "Warning: Do not apply more than 2 Vpp from the generator.",
            scope_kind="warning",
            auto=False,
            negated=True,
            signals=[],
            tags=("warning", "negation", "signal_abstention"),
        ),
    ]


# ---------------------------------------------------------------------------
# Measurement requirement and task-separation families
# ---------------------------------------------------------------------------


@family("req_category_en")
def _req_category_en():
    rows = (
        ("Measure the DC operating point.", "dc_operating_point"),
        ("Determine the Q-point of the transistor.", "dc_operating_point"),
        ("Record the Q-point of the amplifier.", "dc_operating_point"),
        ("Measure the quiescent operating point.", "dc_operating_point"),
        ("Measure the voltage gain at 1 kHz.", "voltage_gain"),
        ("Calculate the voltage gain.", "voltage_gain"),
        ("Record the midband gain.", "voltage_gain"),
        ("Determine the small-signal voltage gain.", "voltage_gain"),
        ("Measure the current gain.", "current_gain"),
        ("Calculate the current gain at 1 kHz.", "current_gain"),
        ("Record the small-signal current gain.", "current_gain"),
        ("Measure the power gain.", "power_gain"),
        ("Calculate the power gain at 2 kHz.", "power_gain"),
        ("Record the small-signal power gain.", "power_gain"),
        ("Measure the input impedance.", "input_impedance"),
        ("Measure the input resistance at 1 kHz.", "input_impedance"),
        ("Calculate the input impedance in kΩ.", "input_impedance"),
        ("Record the input resistance.", "input_impedance"),
        ("Measure the output impedance.", "output_impedance"),
        ("Measure the output resistance at 1 kHz.", "output_impedance"),
        ("Calculate the output impedance in kΩ.", "output_impedance"),
        ("Record the output resistance.", "output_impedance"),
        ("Plot the frequency response from 10 Hz to 1 MHz.", "frequency_response"),
        ("Measure the cutoff frequency.", "frequency_response"),
        ("Measure the bandwidth.", "frequency_response"),
        ("Plot the Bode response from 100 Hz to 10 kHz.", "frequency_response"),
        ("Determine the corner frequency.", "frequency_response"),
        ("Measure the maximum output voltage swing without clipping.", "output_voltage_swing"),
        ("Measure the output voltage swing.", "output_voltage_swing"),
        ("Determine the clipping level.", "output_voltage_swing"),
        ("Record the maximum undistorted swing.", "output_voltage_swing"),
        ("Measure the output voltage.", "node_voltage"),
        ("Measure the voltage across R1.", "node_voltage"),
        ("Record Vout at 1 kHz.", "node_voltage"),
        ("Measure the collector voltage.", "node_voltage"),
        ("Determine the input voltage at 2 kHz.", "node_voltage"),
        ("Measure the collector current.", "branch_current"),
        ("Measure the current through R2.", "branch_current"),
        ("Record the load current.", "branch_current"),
        ("Determine the diode current.", "branch_current"),
        ("Measure the power dissipated by Q1.", "power"),
        ("Calculate the load power.", "power"),
        ("Record the power delivered to the load.", "power"),
        ("Measure the DC power consumption.", "power"),
        ("Measure the total harmonic distortion.", "distortion"),
        ("Measure the distortion at 2 kHz.", "distortion"),
        ("Record the harmonic distortion in percent.", "distortion"),
        ("Measure the phase shift at 2 kHz.", "phase"),
        ("Plot the phase response.", "phase"),
        ("Record the phase angle at 1 kHz.", "phase"),
    )
    return [
        spec(
            text,
            scope_kind="operative",
            auto=True,
            reqs=[category],
            tags=("requirement", category),
        )
        for text, category in rows
    ]


@family("req_category_tr")
def _req_category_tr():
    rows = (
        ("Çıkış gerilimini ölçün.", "node_voltage"),
        ("Giriş empedansını ölçün.", "input_impedance"),
        ("Gerilim kazancını hesaplayın.", "voltage_gain"),
        ("Kesim frekansını ölçün.", "frequency_response"),
        ("Faz kaymasını ölçün.", "phase"),
        ("Çıkış salınımını ölçün.", "output_voltage_swing"),
        ("Q noktasını belirleyin.", "dc_operating_point"),
        ("Giriş direncini 1 kHz'de ölçün.", "input_impedance"),
        ("Çıkış gerilimini 2 kHz'de ölçün.", "node_voltage"),
        ("Çıkış empedansını ölçün.", "output_impedance"),
        ("Kollektör akımını ölçün.", "branch_current"),
        ("Akım kazancını hesaplayın.", "current_gain"),
        ("Güç kazancını hesaplayın.", "power_gain"),
        ("Toplam harmonik bozulmayı ölçün.", "distortion"),
        ("Frekans yanıtını çizin.", "frequency_response"),
    )
    return [
        spec(
            text,
            scope_kind="operative",
            auto=True,
            reqs=[category],
            tags=("turkish", "requirement", category),
            lang="tr",
        )
        for text, category in rows
    ]


@family("req_measurement_conditions_en")
def _req_measurement_conditions_en():
    rows = (
        ("Measure the voltage gain at 1 kHz with a 10kΩ load.", ["voltage_gain"]),
        ("Measure the output voltage at 1 kHz and 2 kHz.", ["node_voltage"]),
        ("Measure the gain in dB.", ["voltage_gain"]),
        ("Measure the input impedance in kΩ.", ["input_impedance"]),
        ("Measure the output current in mA.", ["branch_current"]),
        ("Measure the output voltage at 500 Hz with a 1 kΩ load.", ["node_voltage"]),
        ("Measure the phase shift at 2 kHz with a 10 kΩ load.", ["phase"]),
        ("Measure the voltage gain at 2 kHz into a 10 kΩ load.", ["voltage_gain"]),
        ("Measure the output voltage and record the phase shift.", ["node_voltage", "phase"]),
        (
            "Determine the bias point and measure the voltage gain.",
            ["dc_operating_point", "voltage_gain"],
        ),
        ("Measure the current gain and voltage gain.", ["current_gain", "voltage_gain"]),
        ("Calculate the power gain and measure the output power.", ["power_gain", "power"]),
    )
    return [
        spec(
            text,
            scope_kind="operative",
            auto=True,
            reqs=reqs,
            tags=("requirement", "conditions"),
        )
        for text, reqs in rows
    ]


@family("req_tasks_more_en")
def _req_tasks_more_en():
    rows = (
        ("Design a common-source amplifier with a voltage gain of at least 20.", ["design"]),
        ("Design a band-pass filter with a bandwidth of 2 kHz.", ["design"]),
        ("Choose resistor values to achieve an input impedance of 10 kΩ.", ["design"]),
        ("Compare the calculated and measured gain.", ["comparison"]),
        ("Compare the efficiency of the two output stages.", ["comparison"]),
        ("Contrast the distortion of class A and class B amplifiers.", ["comparison"]),
        ("Explain why the output impedance changes with frequency.", ["discussion"]),
        ("Describe how the load affects the voltage gain.", ["discussion"]),
        ("Discuss the effect of the bypass capacitor on gain.", ["discussion"]),
        ("What is the purpose of the emitter resistor?", ["discussion"]),
        ("Summarize the differences between the two circuits.", ["discussion"]),
        ("Comment on the linearity of the amplifier.", ["discussion"]),
    )
    return [
        spec(
            text,
            scope_kind=("design" if tasks == ["design"] else tasks[0]),
            auto=False,
            tasks=tasks,
            tags=("task", tasks[0]),
        )
        for text, tasks in rows
    ]


@family("req_tasks_more_tr")
def _req_tasks_more_tr():
    rows = (
        ("Ölçüm sonucunu karşılaştırın.", ["comparison"]),
        ("Ölçülen kazancı beklenen değerle karşılaştırın.", ["comparison"]),
        ("İki yükseltecin verimini karşılaştırın.", ["comparison"]),
        ("Yükleme etkisini tartışın.", ["discussion"]),
        ("Çıkış geriliminin neden sınırlı olduğunu açıklayın.", ["discussion"]),
        ("Gerilim kazancı en az 20 olan bir yükselteç tasarlayın.", ["design"]),
        ("Bant genişliği 2 kHz olan bir filtre tasarlayın.", ["design"]),
    )
    return [
        spec(
            text,
            scope_kind=("design" if tasks == ["design"] else tasks[0]),
            auto=False,
            tasks=tasks,
            tags=("turkish", "task", tasks[0]),
            lang="tr",
        )
        for text, tasks in rows
    ]


@family("req_scope_abstention")
def _req_scope_abstention():
    rows = (
        (
            "Do not measure the voltage gain with the load disconnected.",
            "prohibition",
            True,
        ),
        ("Optionally, measure the total harmonic distortion.", "optional", False),
        ("Warning: Do not exceed 15 V.", "warning", True),
        ("For example, measure the voltage gain at 1 kHz.", "hypothetical", False),
        ("You may measure the output voltage.", "optional", False),
        ("Never measure the output current directly.", "prohibition", True),
        ("Avoid measuring the phase shift at low frequency.", "prohibition", True),
        ("The measured gain is 5.", "measured_observation", False),
        ("The expected gain is 5.", "expected_reference", False),
    )
    return [
        spec(
            text,
            scope_kind=scope_kind,
            auto=False,
            negated=negated,
            reqs=[],
            tags=("requirement_abstention", scope_kind)
            + (("negation",) if negated else ()),
        )
        for text, scope_kind, negated in rows
    ]


# ---------------------------------------------------------------------------
# Explicit minimal-pair families
# ---------------------------------------------------------------------------


def _pair(pair_type, pair_id, side, **kwargs):
    pair = {"pair_type": pair_type, "pair_id": pair_id, "side": side}
    return spec(minimal_pair=pair, **kwargs)


@family("mp_replace_vs_do_not_replace")
def _mp_replace_vs_do_not_replace():
    items = []
    pairs = (
        ("R1", "47 kΩ", "47k"),
        ("C1", "220 nF", "220n"),
        ("R2", "3.3 kΩ", "3.3k"),
        ("C2", "1 uF", "1u"),
    )
    for component, raw, canonical in pairs:
        pair_id = f"replace_do_not_replace_{component}"
        items.append(
            _pair(
                "replace/do_not_replace",
                pair_id,
                "replace",
                text=f"Replace {component} with {raw}.",
                scope_kind="operative",
                auto=True,
                actions=[_replace_action(component, canonical)],
                tags=("minimal_pair", "replace", "negation_control"),
            )
        )
        items.append(
            _pair(
                "replace/do_not_replace",
                pair_id,
                "do_not_replace",
                text=f"Do not replace {component} with {raw}.",
                scope_kind="prohibition",
                auto=False,
                negated=True,
                tags=("minimal_pair", "do_not_replace", "negation", "prohibition"),
            )
        )
    return items


@family("mp_connect_vs_disconnect")
def _mp_connect_vs_disconnect():
    return [
        _pair(
            "connect/disconnect",
            "load_connection",
            "connect",
            text="Connect a 1kΩ load to the output.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action("1k")],
            tags=("minimal_pair", "connect"),
        ),
        _pair(
            "connect/disconnect",
            "load_connection",
            "disconnect",
            text="Disconnect the load from the output.",
            scope_kind="operative",
            auto=True,
            actions=[_load_action(remove=True)],
            tags=("minimal_pair", "disconnect"),
        ),
        _pair(
            "connect/disconnect",
            "parallel_connection",
            "connect",
            text="Connect R1 in parallel with R2.",
            scope_kind="operative",
            auto=True,
            actions=[_parallel_action("R1", "R2")],
            tags=("minimal_pair", "connect"),
        ),
        _pair(
            "connect/disconnect",
            "parallel_connection",
            "disconnect",
            text="Disconnect R1 from R2.",
            scope_kind="operative",
            auto=True,
            actions=[_disconnect_action("R1")],
            tags=("minimal_pair", "disconnect"),
        ),
        _pair(
            "connect/disconnect",
            "component_connection",
            "connect",
            text="Connect R1 between input and base.",
            scope_kind="operative",
            auto=True,
            actions=[_connect_action("R1")],
            tags=("minimal_pair", "connect"),
        ),
        _pair(
            "connect/disconnect",
            "component_connection",
            "disconnect",
            text="Disconnect R1 from the input.",
            scope_kind="operative",
            auto=True,
            actions=[_disconnect_action("R1")],
            tags=("minimal_pair", "disconnect"),
        ),
    ]


@family("mp_increase_by_vs_to")
def _mp_increase_by_vs_to():
    items = []
    pairs = (
        ("500 Hz", 500.0, "2 kHz", 2000.0),
        ("1 kHz", 1000.0, "5 kHz", 5000.0),
        ("200 Hz", 200.0, "10 kHz", 10000.0),
    )
    for delta_text, delta, target_text, target in pairs:
        pair_id = f"frequency_{int(delta)}_to_{int(target)}"
        items.append(
            _pair(
                "increase_by/increase_to",
                pair_id,
                "increase_by",
                text=f"Increase the frequency by {delta_text}.",
                scope_kind="operative",
                auto=True,
                actions=[_frequency_action("increase_by", delta_hz=delta)],
                tags=("minimal_pair", "increase_by"),
            )
        )
        items.append(
            _pair(
                "increase_by/increase_to",
                pair_id,
                "increase_to",
                text=f"Increase the frequency to {target_text}.",
                scope_kind="operative",
                auto=True,
                actions=[
                    _frequency_action("increase_to", to=target, value=target)
                ],
                tags=("minimal_pair", "increase_to"),
            )
        )
    return items


@family("mp_vpeak_vpp_vrms")
def _mp_vpeak_vpp_vrms():
    items = []
    pairs = (
        (1000.0, "1 kHz", 2.0),
        (500.0, "500 Hz", 1.0),
        (2000.0, "2 kHz", 4.0),
    )
    for frequency_hz, freq_text, amplitude in pairs:
        pair_id = f"amplitude_{int(frequency_hz)}"
        items.append(
            _pair(
                "Vpeak/Vpp/Vrms",
                pair_id,
                "vpeak",
                text=f"Apply a {freq_text} sine wave at {amplitude:g} Vpeak.",
                scope_kind="operative",
                auto=True,
                signals=[_peak_sine_fields(frequency_hz, amplitude)],
                tags=("minimal_pair", "Vpeak", "signal"),
            )
        )
        items.append(
            _pair(
                "Vpeak/Vpp/Vrms",
                pair_id,
                "vpp",
                text=f"Apply a {freq_text} sine wave at {amplitude:g} Vpp.",
                scope_kind="operative",
                auto=True,
                signals=[_sine_fields(frequency_hz, amplitude)],
                tags=("minimal_pair", "Vpp", "signal"),
            )
        )
        items.append(
            _pair(
                "Vpeak/Vpp/Vrms",
                pair_id,
                "vrms",
                text=f"Apply a {freq_text} sine wave at {amplitude:g} Vrms.",
                scope_kind="operative",
                auto=True,
                signals=[_rms_sine_fields(frequency_hz, amplitude)],
                tags=("minimal_pair", "Vrms", "signal"),
            )
        )
    return items


@family("mp_input_vs_output")
def _mp_input_vs_output():
    items = []
    pairs = (
        ("input impedance", "output impedance", "at 1 kHz", "at 1 kHz"),
        ("input impedance", "output impedance", "in kΩ", "in kΩ"),
        ("input resistance", "output resistance", "at 500 Hz", "at 500 Hz"),
    )
    for idx, (input_phrase, output_phrase, suffix_in, suffix_out) in enumerate(pairs):
        pair_id = f"impedance_{idx + 1}"
        items.append(
            _pair(
                "input/output",
                pair_id,
                "input",
                text=f"Measure the {input_phrase} {suffix_in}.",
                scope_kind="operative",
                auto=True,
                reqs=["input_impedance"],
                tags=("minimal_pair", "input", "requirement"),
            )
        )
        items.append(
            _pair(
                "input/output",
                pair_id,
                "output",
                text=f"Measure the {output_phrase} {suffix_out}.",
                scope_kind="operative",
                auto=True,
                reqs=["output_impedance"],
                tags=("minimal_pair", "output", "requirement"),
            )
        )
    return items


@family("mp_must_vs_may")
def _mp_must_vs_may():
    return [
        _pair(
            "must/may",
            "replace_action",
            "must",
            text="You must replace R1 with 10k.",
            scope_kind="operative",
            auto=True,
            actions=[_replace_action("R1", "10k")],
            tags=("minimal_pair", "must"),
        ),
        _pair(
            "must/may",
            "replace_action",
            "may",
            text="You may replace R1 with 10k.",
            scope_kind="optional",
            auto=False,
            tags=("minimal_pair", "may"),
        ),
        _pair(
            "must/may",
            "set_generator",
            "must",
            text="You must set the function generator to 1 kHz sine at 2 Vpp.",
            scope_kind="operative",
            auto=True,
            signals=[_sine_fields(1000.0, 2.0)],
            tags=("minimal_pair", "must", "signal"),
        ),
        _pair(
            "must/may",
            "set_generator",
            "may",
            text="You may set the function generator to 1 kHz sine at 2 Vpp.",
            scope_kind="optional",
            auto=False,
            signals=[],
            tags=("minimal_pair", "may", "signal"),
        ),
    ]


@family("mp_measured_vs_expected")
def _mp_measured_vs_expected():
    items = []
    for value in ("5", "10", "2.5"):
        pair_id = f"gain_{value}"
        items.append(
            _pair(
                "measured/expected",
                pair_id,
                "measured",
                text=f"The measured gain is {value}.",
                scope_kind="measured_observation",
                auto=False,
                tags=("minimal_pair", "measured"),
            )
        )
        items.append(
            _pair(
                "measured/expected",
                pair_id,
                "expected",
                text=f"The expected gain is {value}.",
                scope_kind="expected_reference",
                auto=False,
                tags=("minimal_pair", "expected"),
            )
        )
    return items


@family("mp_if_vs_unless")
def _mp_if_vs_unless():
    items = []
    pairs = (
        (
            "conditional_replace_r1",
            "replace R1 with 33kΩ",
            [_replace_action("R1", "33k", auto=False, operative=False)],
            None,
        ),
        (
            "conditional_replace_r2",
            "replace R2 with 4.7kΩ",
            [_replace_action("R2", "4.7k", auto=False, operative=False)],
            None,
        ),
        (
            "conditional_measure_gain",
            "measure the voltage gain",
            None,
            ["voltage_gain"],
        ),
        (
            "conditional_measure_impedance",
            "measure the input impedance",
            None,
            ["input_impedance"],
        ),
    )
    for pair_id, action_text, actions, reqs in pairs:
        for side, marker in (("if", "If"), ("unless", "Unless")):
            items.append(
                _pair(
                    "if/unless",
                    pair_id,
                    side,
                    text=f"{marker} the output clips, {action_text}.",
                    scope_kind="conditional",
                    auto=False,
                    conditional=True,
                    condition_polarity=side,
                    actions=actions,
                    reqs=reqs,
                    tags=("minimal_pair", "conditional", side),
                )
            )
    return items


# ---------------------------------------------------------------------------
# Synthetic document / figure-association families
# ---------------------------------------------------------------------------


def _doc_case(pages, expected_records, *, tags=(), lang="en"):
    normalized = sorted(
        (str(category), str(figure_ref) if figure_ref else "None")
        for category, figure_ref in expected_records
    )
    return {
        "kind": "document",
        "pages": [str(page) for page in pages],
        "language": lang,
        "tags": list(tags),
        "minimal_pair": None,
        "expected": {
            "figure_records": [list(item) for item in normalized],
            "requirement_categories": sorted(item[0] for item in normalized),
            "non_numeric_task_kinds": [],
        },
    }


def _rc_doc_pages(statements, *, topic="RC filter", fig1="Figure 1", fig2="Figure 2", lang="en"):
    if lang == "tr":
        page1 = (
            f"Deney 1: {topic}\n"
            f"Şekil 1. {topic} birinci devre.\n"
            "Şekil 1 için bileşen değerleri\n"
            "Bileşen Değer\n"
            "R1 10kΩ\n"
            "C1 100nF\n"
            "1. Şekil 1'deki devreyi kurun.\n"
            f"2. {statements[0]}\n"
        )
        page2 = (
            f"Şekil 2. {topic} ikinci devre.\n"
            "Şekil 2 için bileşen değerleri\n"
            "Bileşen Değer\n"
            "R1 4.7kΩ\n"
            "C1 22nF\n"
            f"3. {statements[1]}\n"
            f"4. {statements[2]}\n"
        )
        return [page1, page2]
    page1 = (
        f"Experiment 1: {topic} measurements\n"
        f"{fig1}. {topic} low-pass circuit.\n"
        f"Component values for {fig1}\n"
        "Component Value\n"
        "R1 10kΩ\n"
        "C1 100nF\n"
        f"1. Construct the circuit in {fig1}.\n"
        f"2. {statements[0]}\n"
    )
    page2 = (
        f"{fig2}. {topic} high-pass circuit.\n"
        f"Component values for {fig2}\n"
        "Component Value\n"
        "R1 4.7kΩ\n"
        "C1 22nF\n"
        f"3. {statements[1]}\n"
        f"4. {statements[2]}\n"
    )
    return [page1, page2]


@family("figure_doc_explicit_crosspage")
def _figure_doc_explicit_crosspage():
    rows = (
        (
            "RC filter A",
            "Measure the voltage gain of the circuit in Figure 1 at 1 kHz.",
            "voltage_gain",
            "Figure 1",
            "Measure the output voltage in Figure 2 at 500 Hz.",
            "node_voltage",
            "Figure 2",
            "Measure the output voltage at 2 kHz.",
            "node_voltage",
            "Figure 2",
        ),
        (
            "RC filter B",
            "Measure the input impedance of Figure 1.",
            "input_impedance",
            "Figure 1",
            "Measure the output impedance of Figure 2.",
            "output_impedance",
            "Figure 2",
            "Measure the voltage gain for the circuit in Figure 1 at 2 kHz.",
            "voltage_gain",
            "Figure 1",
        ),
        (
            "RL filter C",
            "Plot the frequency response of Figure 1 from 10 Hz to 1 MHz.",
            "frequency_response",
            "Figure 1",
            "Measure the cutoff frequency of Figure 2.",
            "frequency_response",
            "Figure 2",
            "Measure the phase shift in Figure 2 at 2 kHz.",
            "phase",
            "Figure 2",
        ),
        (
            "RLC filter D",
            "Measure the phase shift of Figure 1 at 500 Hz.",
            "phase",
            "Figure 1",
            "Measure the output voltage swing of Figure 2.",
            "output_voltage_swing",
            "Figure 2",
            "Determine the Q-point of the circuit in Figure 1.",
            "dc_operating_point",
            "Figure 1",
        ),
        (
            "diode network E",
            "Measure the diode current in Figure 1.",
            "branch_current",
            "Figure 1",
            "Measure the total harmonic distortion in Figure 2.",
            "distortion",
            "Figure 2",
            "Measure the load current at 1 kHz.",
            "branch_current",
            "Figure 2",
        ),
        (
            "transistor stage F",
            "Measure the collector current in Figure 1.",
            "branch_current",
            "Figure 1",
            "Measure the power dissipated by the load in Figure 2.",
            "power",
            "Figure 2",
            "Measure the phase angle at 2 kHz.",
            "phase",
            "Figure 2",
        ),
        (
            "active filter G",
            "Measure the bandwidth of Figure 1.",
            "frequency_response",
            "Figure 1",
            "Measure the input resistance in Figure 2.",
            "input_impedance",
            "Figure 2",
            "Calculate the voltage gain in Figure 2 at 1 kHz.",
            "voltage_gain",
            "Figure 2",
        ),
        (
            "power stage H",
            "Measure the output voltage in Figure 1 at 1 kHz.",
            "node_voltage",
            "Figure 1",
            "Measure the power gain of Figure 2.",
            "power_gain",
            "Figure 2",
            "Record the output voltage of Figure 1 at 500 Hz.",
            "node_voltage",
            "Figure 1",
        ),
    )
    items = []
    for topic, s1, c1, f1, s2, c2, f2, s3, c3, f3 in rows:
        items.append(
            _doc_case(
                _rc_doc_pages((s1, s2, s3), topic=topic),
                [(c1, f1), (c2, f2), (c3, f3)],
                tags=("figure", "document", "explicit_reference"),
            )
        )
    return items


@family("figure_doc_inherited_active")
def _figure_doc_inherited_active():
    rows = (
        (
            "RC active A",
            "Construct the circuit in Figure 1 and measure the input impedance.",
            "input_impedance",
            "Figure 1",
            "Construct the circuit in Figure 2 and measure the output impedance.",
            "output_impedance",
            "Figure 2",
            "Measure the output voltage at 2 kHz.",
            "node_voltage",
            "Figure 2",
        ),
        (
            "RC active B",
            "For the circuit in Figure 1, measure the voltage gain at 1 kHz.",
            "voltage_gain",
            "Figure 1",
            "For the circuit in Figure 2, measure the voltage gain at 2 kHz.",
            "voltage_gain",
            "Figure 2",
            "Measure the phase shift at 1 kHz.",
            "phase",
            "Figure 2",
        ),
        (
            "RC active C",
            "Measure the input impedance of the circuit in Figure 1 at 1 kHz.",
            "input_impedance",
            "Figure 1",
            "Measure the output voltage of the circuit in Figure 2 at 500 Hz.",
            "node_voltage",
            "Figure 2",
            "Measure the input impedance at 2 kHz.",
            "input_impedance",
            "Figure 2",
        ),
        (
            "RC active D",
            "Use Figure 1 and measure the output voltage.",
            "node_voltage",
            "Figure 1",
            "Use Figure 2 and measure the output voltage swing.",
            "output_voltage_swing",
            "Figure 2",
            "Measure the total harmonic distortion.",
            "distortion",
            "Figure 2",
        ),
    )
    return [
        _doc_case(
            _rc_doc_pages((s1, s2, s3), topic=topic),
            [(c1, f1), (c2, f2), (c3, f3)],
            tags=("figure", "document", "active_circuit_context"),
        )
        for topic, s1, c1, f1, s2, c2, f2, s3, c3, f3 in rows
    ]


@family("figure_doc_aliases")
def _figure_doc_aliases():
    rows = (
        (
            "RC alias A",
            "Measure the voltage gain of the circuit shown in Fig. 1 at 1 kHz.",
            "voltage_gain",
            "Figure 1",
            "Measure the output voltage in Fig. 2 at 500 Hz.",
            "node_voltage",
            "Figure 2",
            "Measure the phase shift in Fig. 1 at 2 kHz.",
            "phase",
            "Figure 1",
        ),
        (
            "RC alias B",
            "Plot the frequency response of the circuit in Fig. 1.",
            "frequency_response",
            "Figure 1",
            "Measure the cutoff frequency in Fig. 2.",
            "frequency_response",
            "Figure 2",
            "Measure the input impedance in Fig. 2.",
            "input_impedance",
            "Figure 2",
        ),
        (
            "RC alias C",
            "For Fig. 1, measure the output impedance.",
            "output_impedance",
            "Figure 1",
            "For Fig. 2, measure the voltage gain at 2 kHz.",
            "voltage_gain",
            "Figure 2",
            "Record the output voltage for Fig. 1 at 1 kHz.",
            "node_voltage",
            "Figure 1",
        ),
        (
            "RC alias D",
            "Using Fig. 1, measure the voltage gain at 1 kHz.",
            "voltage_gain",
            "Figure 1",
            "Using Fig. 2, measure the output voltage at 2 kHz.",
            "node_voltage",
            "Figure 2",
            "Measure the output impedance of Fig. 1.",
            "output_impedance",
            "Figure 1",
        ),
    )
    return [
        _doc_case(
            _rc_doc_pages((s1, s2, s3), topic=topic),
            [(c1, f1), (c2, f2), (c3, f3)],
            tags=("figure", "document", "alias_reference"),
        )
        for topic, s1, c1, f1, s2, c2, f2, s3, c3, f3 in rows
    ]


@family("figure_doc_ambiguous")
def _figure_doc_ambiguous():
    rows = (
        (
            "RC ambiguous A",
            "Measure the voltage gain for Figures 1 and 2.",
            "voltage_gain",
            "Measure the output voltage for both Figure 1 and Figure 2.",
            "node_voltage",
        ),
        (
            "RC ambiguous B",
            "Measure the input impedance of Figures 1 and 2.",
            "input_impedance",
            "Measure the output impedance for both Figure 1 and Figure 2.",
            "output_impedance",
        ),
        (
            "RC ambiguous C",
            "Measure the voltage gain of Figures 1 and 2.",
            "voltage_gain",
            "Measure the output voltage swing for both Figure 1 and Figure 2.",
            "output_voltage_swing",
        ),
    )
    items = []
    for topic, s1, c1, s2, c2 in rows:
        s3 = "Measure the output voltage at 2 kHz."
        # The ambiguous lines are deliberately placed on separate documents
        # because the first two statements carry ambiguous figure references.
        pages = _rc_doc_pages((s1, s2, s3), topic=topic)
        items.append(
            _doc_case(
                pages,
                [(c1, None), (c2, None), ("node_voltage", "Figure 2")],
                tags=("figure", "document", "ambiguous_reference"),
            )
        )
    return items


@family("figure_doc_turkish")
def _figure_doc_turkish():
    rows = (
        (
            "RC filtre A",
            "Şekil 1 devresinin gerilim kazancını 1 kHz'de ölçün.",
            "voltage_gain",
            "Figure 1",
            "Şekil 2 devresinin çıkış gerilimini 500 Hz'de ölçün.",
            "node_voltage",
            "Figure 2",
            "Çıkış gerilimini 2 kHz'de ölçün.",
            "node_voltage",
            "Figure 2",
        ),
        (
            "RC filtre B",
            "Şekil 1'in giriş empedansını ölçün.",
            "input_impedance",
            "Figure 1",
            "Şekil 2'nin çıkış empedansını ölçün.",
            "output_impedance",
            "Figure 2",
            "Gerilim kazancını 1 kHz'de hesaplayın.",
            "voltage_gain",
            "Figure 2",
        ),
        (
            "RC filtre C",
            "Şekil 1'in faz kaymasını 500 Hz'de ölçün.",
            "phase",
            "Figure 1",
            "Şekil 2'nin çıkış salınımını ölçün.",
            "output_voltage_swing",
            "Figure 2",
            "Kesim frekansını ölçün.",
            "frequency_response",
            "Figure 2",
        ),
    )
    return [
        _doc_case(
            _rc_doc_pages((s1, s2, s3), topic=topic, lang="tr"),
            [(c1, f1), (c2, f2), (c3, f3)],
            tags=("figure", "document", "turkish"),
            lang="tr",
        )
        for topic, s1, c1, f1, s2, c2, f2, s3, c3, f3 in rows
    ]


# ---------------------------------------------------------------------------
# Extended adversarial pattern families
# ---------------------------------------------------------------------------


def _nonauto_action(action):
    item = copy.deepcopy(action)
    item["auto_applicable"] = False
    item["operative"] = False
    return item


@family("scope_prohibition_more_en")
def _scope_prohibition_more_en():
    rows = (
        "Never alter R1 to 47k.",
        "You must not disconnect C1.",
        "C2 must not be removed.",
        "It is prohibited to bypass C1.",
        "Avoid changing R2 to 10k.",
        "Do not open C2.",
        "Do not measure the voltage gain at 1 kHz.",
        "Never record the output voltage.",
        "Do not short-circuit C1.",
        "Do not bypass the bypass capacitor.",
        "Do not apply a 10 kΩ load.",
        "Never reverse D1 polarity.",
        "Do not swap Q1 to PNP.",
        "Do not set Vcc to 15 V.",
        "Do not increase the frequency to 5 kHz.",
        "Avoid using a 1 kΩ load.",
        "It is forbidden to remove C1.",
        "You must not modify R3.",
        "Do not connect R2 in series with R1.",
        "Avoid shorting C2.",
    )
    return [
        spec(
            text,
            scope_kind="prohibition",
            auto=False,
            negated=True,
            tags=("negation", "prohibition", "extended"),
        )
        for text in rows
    ]


@family("scope_conditional_more_en")
def _scope_conditional_more_en():
    items = []
    templates = (
        "Only if the output clips, replace {c} with {v}.",
        "Whenever the output clips, replace {c} with {v}.",
        "In case the output clips, replace {c} with {v}.",
        "Assuming that the output clips, replace {c} with {v}.",
    )
    combos = (
        ("R1", "33 kΩ", "33k"),
        ("C1", "220 nF", "220n"),
        ("R2", "4.7 kΩ", "4.7k"),
        ("C2", "10 nF", "10n"),
    )
    for template in templates:
        for component, raw, canonical in combos:
            items.append(
                spec(
                    template.format(c=component, v=raw),
                    scope_kind="conditional",
                    auto=False,
                    conditional=True,
                    condition_polarity="if",
                    actions=[
                        _replace_action(
                            component, canonical, auto=False, operative=False
                        )
                    ],
                    tags=("conditional", "replace", "extended"),
                )
            )
    items.extend(
        [
            spec(
                "Whenever the output clips, measure the voltage gain at 1 kHz.",
                scope_kind="conditional",
                auto=False,
                conditional=True,
                condition_polarity="if",
                reqs=["voltage_gain"],
                tags=("conditional", "measurement", "extended"),
            ),
            spec(
                "Only if the load is 10 kΩ, measure the input impedance.",
                scope_kind="conditional",
                auto=False,
                conditional=True,
                condition_polarity="if",
                reqs=["input_impedance"],
                tags=("conditional", "measurement", "extended"),
            ),
            spec(
                "In case the circuit oscillates, measure the total harmonic distortion.",
                scope_kind="conditional",
                auto=False,
                conditional=True,
                condition_polarity="if",
                reqs=["distortion"],
                tags=("conditional", "measurement", "extended"),
            ),
            spec(
                "Assuming that the input is small, measure the output voltage swing.",
                scope_kind="conditional",
                auto=False,
                conditional=True,
                condition_polarity="if",
                reqs=["output_voltage_swing"],
                tags=("conditional", "measurement", "extended"),
            ),
        ]
    )
    return items


@family("scope_restriction_more_en")
def _scope_restriction_more_en():
    rows = (
        ("Do not exceed 12 V.", True),
        ("The voltage must not exceed 12 V.", True),
        ("The output should not exceed 5 Vpp.", True),
        ("The input must not exceed 3.3 V.", True),
        ("No more than 20 mA may flow.", False),
        ("Use at most 10 V.", False),
        ("Apply up to 2 Vpp at the input.", False),
        ("The current is limited to 50 mA.", False),
        ("The output should not be greater than 4 V.", True),
        ("Use a maximum output of 5 V.", False),
        ("Keep the output under 5 V.", False),
        ("Maintain the current within 20 mA.", False),
        ("Hold the frequency below 10 kHz.", False),
        ("At least 2 kΩ is required.", False),
        ("No less than 1 kΩ may be used.", False),
        ("Use a minimum of 1 kΩ.", False),
        ("The resistance must be at least 1 kΩ.", False),
        ("The load must be at least 2 kΩ.", False),
    )
    return [
        spec(
            text,
            scope_kind="restriction",
            auto=False,
            negated=negated,
            tags=("restriction", "extended")
            + (("negation",) if negated else ()),
        )
        for text, negated in rows
    ]


@family("scope_alternative_more_en_tr")
def _scope_alternative_more_en_tr():
    items = [
        spec(
            "Alternatively, remove C2.",
            scope_kind="alternative",
            auto=False,
            actions=[_nonauto_action(_remove_action("C2"))],
            tags=("alternative", "extended"),
        ),
        spec(
            "On the other hand, short C1.",
            scope_kind="alternative",
            auto=False,
            actions=[_nonauto_action(_short_action("C1"))],
            tags=("alternative", "extended"),
        ),
        spec(
            "Option 2: bypass C2.",
            scope_kind="alternative",
            auto=False,
            actions=[_nonauto_action(_bypass_action("C2"))],
            tags=("alternative", "extended"),
        ),
        spec(
            "Alternatively, connect R1 in parallel with R2.",
            scope_kind="alternative",
            auto=False,
            actions=[_nonauto_action(_parallel_action("R1", "R2"))],
            tags=("alternative", "extended"),
        ),
        spec(
            "Another option is to swap Q1 from NPN to PNP.",
            scope_kind="alternative",
            auto=False,
            actions=[
                _nonauto_action(
                    _swap_transistor_action("Q1", "PNP", from_type="NPN")
                )
            ],
            tags=("alternative", "extended"),
        ),
        spec(
            "Otherwise, set the frequency to 2 kHz.",
            scope_kind="alternative",
            auto=False,
            actions=[
                _nonauto_action(
                    _frequency_action("set", to=2000.0, value=2000.0)
                )
            ],
            tags=("alternative", "extended"),
        ),
        spec(
            "As an alternative, replace R3 with 22k.",
            scope_kind="alternative",
            auto=False,
            actions=[
                _nonauto_action(_replace_action("R3", "22k"))
            ],
            tags=("alternative", "extended"),
        ),
        spec(
            "Alternatively, change the DC offset to 1 V.",
            scope_kind="alternative",
            auto=False,
            actions=[
                _nonauto_action(_dc_bias_action("dc_offset_v", 1.0))
            ],
            tags=("alternative", "extended"),
        ),
        spec(
            "Alternatif olarak C2'yi kaldırın.",
            scope_kind="alternative",
            auto=False,
            actions=[_nonauto_action(_remove_action("C2"))],
            tags=("turkish", "alternative", "extended"),
            lang="tr",
        ),
        spec(
            "Alternatif olarak C1'i kısa devre yapın.",
            scope_kind="alternative",
            auto=False,
            actions=[_nonauto_action(_short_action("C1"))],
            tags=("turkish", "alternative", "extended"),
            lang="tr",
        ),
        spec(
            "Başka bir seçenek olarak frekansı 2 kHz yapın.",
            scope_kind="alternative",
            auto=False,
            actions=[
                _nonauto_action(
                    _frequency_action("set", to=2000.0, value=2000.0)
                )
            ],
            tags=("turkish", "alternative", "extended"),
            lang="tr",
        ),
        spec(
            "Diğer bir seçenek olarak R1'i 22k yapın.",
            scope_kind="alternative",
            auto=False,
            actions=[_nonauto_action(_replace_action("R1", "22k"))],
            tags=("turkish", "alternative", "extended"),
            lang="tr",
        ),
    ]
    return items


@family("action_conditional_more_en")
def _action_conditional_more_en():
    rows = (
        (
            "When the output clips, short C1.",
            "if",
            _nonauto_action(_short_action("C1")),
        ),
        (
            "If the output clips, bypass C1.",
            "if",
            _nonauto_action(_bypass_action("C1")),
        ),
        (
            "Unless the output is clipped, remove C2.",
            "unless",
            _nonauto_action(_remove_action("C2")),
        ),
        (
            "If the load changes, disconnect R1.",
            "if",
            _nonauto_action(_disconnect_action("R1")),
        ),
        (
            "When the circuit oscillates, connect C1 to ground.",
            "if",
            _nonauto_action(_connect_action("C1")),
        ),
        (
            "If the output clips, place R2 in parallel with R1.",
            "if",
            _nonauto_action(_parallel_action("R2", "R1")),
        ),
        (
            "Unless the input is small, insert R2 in series with R1.",
            "unless",
            _nonauto_action(_series_action("R2", "R1")),
        ),
        (
            "If the output clips, reverse the polarity of D1.",
            "if",
            _nonauto_action(_reverse_diode_action("D1")),
        ),
        (
            "If the transistor overheats, swap Q1 from NPN to PNP.",
            "if",
            _nonauto_action(
                _swap_transistor_action("Q1", "PNP", from_type="NPN")
            ),
        ),
        (
            "If Vout drops, change the frequency to 2 kHz.",
            "if",
            _nonauto_action(
                _frequency_action("set", to=2000.0, value=2000.0)
            ),
        ),
        (
            "Unless the load is matched, increase the frequency by 500 Hz.",
            "unless",
            _nonauto_action(_frequency_action("increase_by", delta_hz=500.0)),
        ),
        (
            "If the output clips, double the frequency.",
            "if",
            _nonauto_action(_frequency_action("multiply", factor=2.0)),
        ),
        (
            "If the bias drifts, set the DC offset to 1 V.",
            "if",
            _nonauto_action(_dc_bias_action("dc_offset_v", 1.0)),
        ),
        (
            "If the supply sags, change Vcc to 15 V.",
            "if",
            _nonauto_action(_dc_bias_action("positive_supply_v", 15.0)),
        ),
        (
            "If the output clips, apply a 1kΩ load to the output.",
            "if",
            _nonauto_action(_load_action("1k")),
        ),
        (
            "Unless the output is loaded, remove the load.",
            "unless",
            _nonauto_action(_load_action(remove=True)),
        ),
        (
            "If the measurement fails, set R1 to 4.7k.",
            "if",
            _nonauto_action(_set_value_action("R1", "4.7k")),
        ),
        (
            "When the output clips, replace R1 with 33kΩ.",
            "if",
            _nonauto_action(_replace_action("R1", "33k")),
        ),
        (
            "If the output clips, bypass the bypass capacitor.",
            "if",
            _nonauto_action(_bypass_action("Cbyp")),
        ),
        (
            "When the input surges, increase the frequency to 5 kHz.",
            "if",
            _nonauto_action(
                _frequency_action("increase_to", to=5000.0, value=5000.0)
            ),
        ),
    )
    return [
        spec(
            text,
            scope_kind="conditional",
            auto=False,
            conditional=True,
            condition_polarity=polarity,
            actions=[action],
            tags=("conditional", "action", "extended"),
        )
        for text, polarity, action in rows
    ]


@family("signal_amplitude_phrases_en")
def _signal_amplitude_phrases_en():
    items = []
    pairs = (
        ("500 Hz", 500.0, "1", 1.0),
        ("1 kHz", 1000.0, "2", 2.0),
        ("2 kHz", 2000.0, "0.5", 0.5),
        ("10 kHz", 10000.0, "4", 4.0),
    )
    templates = (
        "Apply a sine wave at {freq} with {vpp} Vpp.",
        "Use a sine wave at {freq} with {vpp} Vpp.",
        "Set the function generator to a sine wave at {freq} with {vpp} Vpp.",
    )
    for template in templates:
        for freq_text, frequency_hz, vpp_text, vpp in pairs:
            items.append(
                spec(
                    template.format(freq=freq_text, vpp=vpp_text),
                    scope_kind="operative",
                    auto=True,
                    signals=[_sine_fields(frequency_hz, vpp)],
                    tags=("signal", "sine", "vpp", "extended"),
                )
            )
    for freq_text, frequency_hz, amp_text, amp in pairs:
        items.append(
            spec(
                f"Produce a {freq_text} sine wave with a {amp_text} V amplitude.",
                scope_kind="operative",
                auto=True,
                signals=[_peak_sine_fields(frequency_hz, amp)],
                tags=("signal", "sine", "amplitude_peak", "extended"),
            )
        )
    return items


@family("req_category_extra_en")
def _req_category_extra_en():
    rows = (
        ("Find the Q-point of the BJT.", "dc_operating_point"),
        ("Determine the quiescent point.", "dc_operating_point"),
        ("Measure the loaded voltage gain at 1 kHz.", "voltage_gain"),
        ("Find the overall voltage gain.", "voltage_gain"),
        ("Determine the current gain in dB.", "current_gain"),
        ("Measure the input-to-output current gain.", "current_gain"),
        ("Determine the power gain in dB.", "power_gain"),
        ("Measure the overall power gain.", "power_gain"),
        ("Determine the input impedance of the amplifier.", "input_impedance"),
        ("Measure the input resistance at several frequencies.", "input_impedance"),
        ("Determine the output impedance at 1 kHz.", "output_impedance"),
        ("Measure the output resistance at several frequencies.", "output_impedance"),
        ("Measure the -3 dB frequency.", "frequency_response"),
        ("Determine the upper cutoff frequency.", "frequency_response"),
        (
            "Plot the frequency response from 100 Hz to 100 kHz.",
            "frequency_response",
        ),
        ("Measure the largest output voltage swing.", "output_voltage_swing"),
        ("Determine the maximum undistorted output swing.", "output_voltage_swing"),
        ("Record the voltage at the output node.", "node_voltage"),
        ("Measure the drain voltage.", "node_voltage"),
        ("Measure the base voltage.", "node_voltage"),
        ("Record the current through the load.", "branch_current"),
        ("Measure the supply current.", "branch_current"),
        ("Measure the drain current.", "branch_current"),
        ("Determine the power delivered to the load.", "power"),
        ("Measure the power dissipation of the transistor.", "power"),
        ("Calculate the output power.", "power"),
        ("Determine the total harmonic distortion at 1 kHz.", "distortion"),
        ("Measure the distortion in percent.", "distortion"),
        ("Determine the phase angle at 2 kHz.", "phase"),
        ("Measure the phase response from 100 Hz to 10 kHz.", "phase"),
    )
    return [
        spec(
            text,
            scope_kind="operative",
            auto=True,
            reqs=[category],
            tags=("requirement", category, "extended"),
        )
        for text, category in rows
    ]


@family("req_category_extra_tr")
def _req_category_extra_tr():
    rows = (
        ("Çıkış gerilimini 1 kHz'de kaydedin.", "node_voltage"),
        ("Giriş gerilimini ölçün.", "node_voltage"),
        ("Kollektör gerilimini ölçün.", "node_voltage"),
        ("Yük akımını ölçün.", "branch_current"),
        ("Giriş akımını ölçün.", "branch_current"),
        ("Çıkış direncini 2 kHz'de ölçün.", "output_impedance"),
        ("Kutuplama noktasını belirleyin.", "dc_operating_point"),
        ("Bant genişliğini ölçün.", "frequency_response"),
        ("Harmonik bozulmayı hesaplayın.", "distortion"),
        ("Güç tüketimini hesaplayın.", "power"),
        ("Faz açısını ölçün.", "phase"),
        ("Maksimum çıkış salınımını ölçün.", "output_voltage_swing"),
        ("Gerilim kazancını 2 kHz'de ölçün.", "voltage_gain"),
        ("Çıkış empedansını hesaplayın.", "output_impedance"),
        ("Giriş direncini ölçün.", "input_impedance"),
    )
    return [
        spec(
            text,
            scope_kind="operative",
            auto=True,
            reqs=[category],
            tags=("turkish", "requirement", category, "extended"),
            lang="tr",
        )
        for text, category in rows
    ]


@family("req_conditions_more_en")
def _req_conditions_more_en():
    rows = (
        ("Measure the voltage gain at 500 Hz with a 1 kΩ load.", ["voltage_gain"]),
        ("Measure the output voltage at 2 kHz with a 10 kΩ load.", ["node_voltage"]),
        ("Measure the phase shift at 1 kHz with a 10 kΩ load.", ["phase"]),
        ("Measure the voltage gain at 10 kHz in dB.", ["voltage_gain"]),
        ("Measure the output impedance at 1 kHz in kΩ.", ["output_impedance"]),
        ("Measure the input resistance at 500 Hz in kΩ.", ["input_impedance"]),
        ("Measure the output voltage swing at 1 kHz.", ["output_voltage_swing"]),
        ("Measure the distortion at 1 kHz in percent.", ["distortion"]),
        ("Measure the power gain at 2 kHz in dB.", ["power_gain"]),
        ("Measure the input impedance at 2 kHz and 10 kHz.", ["input_impedance"]),
        ("Measure the output voltage at 100 Hz and 1 kHz.", ["node_voltage"]),
        ("Calculate the voltage gain at 1 kHz and 2 kHz.", ["voltage_gain"]),
        ("Plot the frequency response from 20 Hz to 20 kHz.", ["frequency_response"]),
        ("Record the DC operating point with Vcc = 12 V.", ["dc_operating_point"]),
        ("Measure the current gain at 1 kHz with a 1 kΩ load.", ["current_gain"]),
        ("Measure the output current at 500 Hz with a 10 kΩ load.", ["branch_current"]),
    )
    return [
        spec(
            text,
            scope_kind="operative",
            auto=True,
            reqs=reqs,
            tags=("requirement", "conditions", "extended"),
        )
        for text, reqs in rows
    ]


@family("scope_measured_expected_more")
def _scope_measured_expected_more():
    items = []
    for value in ("3.5", "8", "11"):
        items.append(
            spec(
                f"The observed output voltage is {value} V.",
                scope_kind="measured_observation",
                auto=False,
                tags=("measured", "extended"),
            )
        )
        items.append(
            spec(
                f"The recorded gain is {value}.",
                scope_kind="measured_observation",
                auto=False,
                tags=("measured", "extended"),
            )
        )
        items.append(
            spec(
                f"Observed frequency: {value} kHz.",
                scope_kind="measured_observation",
                auto=False,
                tags=("measured", "extended"),
            )
        )
        items.append(
            spec(
                f"The expected current is {value} mA.",
                scope_kind="expected_reference",
                auto=False,
                tags=("expected", "extended"),
            )
        )
        items.append(
            spec(
                f"Expected result: {value}.",
                scope_kind="expected_reference",
                auto=False,
                tags=("expected", "extended"),
            )
        )
        items.append(
            spec(
                f"Expected phase: {value} degrees.",
                scope_kind="expected_reference",
                auto=False,
                tags=("expected", "extended"),
            )
        )
    return items


@family("scope_recommendation_more")
def _scope_recommendation_more():
    rows_en = (
        "It is recommended to use a 10kΩ resistor for R1.",
        "We recommend a 220nF capacitor for C1.",
        "It is suggested to bypass C2.",
        "We advise to keep C1 unchanged.",
        "Good practice is to use a 10 µF bypass capacitor.",
        "It is best to measure the output voltage first.",
        "Consider replacing R2 with a 4.7kΩ resistor.",
        "Consider using a 100 nF capacitor for C1.",
        "Recommended configuration: R1 = 10 kΩ.",
        "Recommended value: 10 kΩ for R1.",
        "It is advisable to use a 1kΩ load.",
        "We suggest using a 2.2kΩ resistor.",
        "It is suggested that you bypass C1.",
        "Advise to keep the load at 1 kΩ.",
    )
    items = [
        spec(
            text,
            scope_kind="recommendation",
            auto=False,
            tags=("recommendation", "extended"),
        )
        for text in rows_en
    ]
    items.extend(
        [
            spec(
                "R1 için 10 kΩ kullanmanız önerilir.",
                scope_kind="recommendation",
                auto=False,
                tags=("turkish", "recommendation", "extended"),
                lang="tr",
            ),
            spec(
                "C1'i bypass etmeniz tavsiye edilir.",
                scope_kind="recommendation",
                auto=False,
                tags=("turkish", "recommendation", "extended"),
                lang="tr",
            ),
        ]
    )
    return items


@family("scope_historical_more")
def _scope_historical_more():
    rows_en = (
        "In the previous experiment, the gain was 12.",
        "Earlier we observed clipping at 4 Vpp.",
        "Last lab the circuit drew 20 mA.",
        "We recorded a gain of 8 last week.",
        "Previously, R2 was changed to 33k.",
    )
    rows_tr = (
        "Geçen laboratuvarda çıkış 2 V'ta kırpıldı.",
        "Önceki denemede frekans 1 kHz idi.",
        "Daha önce R2 10k olarak kullanıldı.",
        "Az önce ölçtüğümüz kazanç 5 idi.",
    )
    items = [
        spec(
            text,
            scope_kind="historical",
            auto=False,
            tags=("historical", "extended"),
        )
        for text in rows_en
    ]
    items.extend(
        [
            spec(
                text,
                scope_kind="historical",
                auto=False,
                tags=("turkish", "historical", "extended"),
                lang="tr",
            )
            for text in rows_tr
        ]
    )
    return items


@family("scope_optional_more")
def _scope_optional_more():
    rows = (
        "You may choose to bypass C1.",
        "The resistor R1 can be omitted.",
        "You can leave C2 open.",
        "This measurement is optional.",
        "You are free to keep R1 unchanged.",
        "Optionally, replace R2 with 10k.",
    )
    return [
        spec(
            text,
            scope_kind="optional",
            auto=False,
            tags=("optional", "extended"),
        )
        for text in rows
    ]


# ---------------------------------------------------------------------------
# Evaluation helpers and metrics
# ---------------------------------------------------------------------------

_REQUIRED_EVIDENCE_FIELDS = tuple(dc.EVIDENCE_FIELDS)
_CONFIDENCE_PROFILE_KEYS = {"explicit", "derived", "ambiguous", "conflicting", "overall"}


def _norm_text(text):
    return " ".join(str(text or "").split())


def _ratio(numerator, denominator, default=1.0):
    if not denominator:
        return default
    return numerator / denominator


class SuiteStats:
    def __init__(self, name):
        self.name = name
        self.cases = 0
        self.tp = 0
        self.fp = 0
        self.fn = 0
        self.auto_attempts = 0
        self.wrong_auto = 0
        self.abstention_expected = 0
        self.abstention_correct = 0
        self.conditional_total = 0
        self.conditional_correct = 0
        self.negation_total = 0
        self.negation_correct = 0
        self.figure_total = 0
        self.figure_correct = 0
        self.figure_case_total = 0
        self.figure_case_correct = 0
        self.evidence_total = 0
        self.evidence_correct = 0
        self.evidence_case_total = 0
        self.evidence_case_correct = 0
        self.exact_total = 0
        self.exact_correct = 0
        self.failures = []
        self.missing_claims = Counter()
        self.extra_claims = Counter()

    def add_claims(self, expected, predicted):
        expected = Counter(expected)
        predicted = Counter(predicted)
        self.tp += sum((expected & predicted).values())
        self.fp += sum((predicted - expected).values())
        self.fn += sum((expected - predicted).values())
        self.missing_claims.update(expected - predicted)
        self.extra_claims.update(predicted - expected)
        return expected == predicted

    def fail(self, case_id, message):
        if len(self.failures) < 200:
            self.failures.append(f"{case_id}: {message}")

    def metrics(self):
        precision = _ratio(self.tp, self.tp + self.fp)
        recall = _ratio(self.tp, self.tp + self.fn)
        f1 = _ratio(2 * precision * recall, precision + recall)
        return {
            "cases": self.cases,
            "tp": self.tp,
            "fp": self.fp,
            "fn": self.fn,
            "precision": round(precision, 6),
            "recall": round(recall, 6),
            "f1": round(f1, 6),
            "auto_attempts": self.auto_attempts,
            "wrong_auto_applications": self.wrong_auto,
            "wrong_auto_application_rate": round(
                _ratio(self.wrong_auto, self.auto_attempts, 0.0), 6
            ),
            "abstention_expected": self.abstention_expected,
            "abstention_correct": self.abstention_correct,
            "abstention_accuracy": (
                round(_ratio(self.abstention_correct, self.abstention_expected), 6)
                if self.abstention_expected
                else None
            ),
            "conditional_total": self.conditional_total,
            "conditional_correct": self.conditional_correct,
            "conditional_accuracy": (
                round(_ratio(self.conditional_correct, self.conditional_total), 6)
                if self.conditional_total
                else None
            ),
            "negation_total": self.negation_total,
            "negation_correct": self.negation_correct,
            "negation_accuracy": (
                round(_ratio(self.negation_correct, self.negation_total), 6)
                if self.negation_total
                else None
            ),
            "figure_total": self.figure_total,
            "figure_correct": self.figure_correct,
            "figure_association_accuracy": (
                round(_ratio(self.figure_correct, self.figure_total), 6)
                if self.figure_total
                else None
            ),
            "figure_case_total": self.figure_case_total,
            "figure_case_correct": self.figure_case_correct,
            "figure_case_accuracy": (
                round(_ratio(self.figure_case_correct, self.figure_case_total), 6)
                if self.figure_case_total
                else None
            ),
            "evidence_records_total": self.evidence_total,
            "evidence_records_correct": self.evidence_correct,
            "evidence_correctness": (
                round(_ratio(self.evidence_correct, self.evidence_total), 6)
                if self.evidence_total
                else None
            ),
            "evidence_case_total": self.evidence_case_total,
            "evidence_case_correct": self.evidence_case_correct,
            "evidence_case_accuracy": (
                round(_ratio(self.evidence_case_correct, self.evidence_case_total), 6)
                if self.evidence_case_total
                else None
            ),
            "exact_cases": self.exact_total,
            "exact_cases_correct": self.exact_correct,
            "exact_case_accuracy": round(
                _ratio(self.exact_correct, self.exact_total), 6
            ),
        }


def _combine_stats(name, stats_list):
    combined = SuiteStats(name)
    for stats in stats_list:
        combined.cases += stats.cases
        combined.tp += stats.tp
        combined.fp += stats.fp
        combined.fn += stats.fn
        combined.auto_attempts += stats.auto_attempts
        combined.wrong_auto += stats.wrong_auto
        combined.abstention_expected += stats.abstention_expected
        combined.abstention_correct += stats.abstention_correct
        combined.conditional_total += stats.conditional_total
        combined.conditional_correct += stats.conditional_correct
        combined.negation_total += stats.negation_total
        combined.negation_correct += stats.negation_correct
        combined.figure_total += stats.figure_total
        combined.figure_correct += stats.figure_correct
        combined.figure_case_total += stats.figure_case_total
        combined.figure_case_correct += stats.figure_case_correct
        combined.evidence_total += stats.evidence_total
        combined.evidence_correct += stats.evidence_correct
        combined.evidence_case_total += stats.evidence_case_total
        combined.evidence_case_correct += stats.evidence_case_correct
        combined.exact_total += stats.exact_total
        combined.exact_correct += stats.exact_correct
        combined.failures.extend(stats.failures)
        combined.missing_claims.update(stats.missing_claims)
        combined.extra_claims.update(stats.extra_claims)
    return combined


def _evidence_text_key(text):
    cleaned = re.sub(r"[^0-9A-Za-zÇĞİÖŞÜçğıöşü]+", " ", str(text or "").casefold())
    return " ".join(cleaned.split())


def _evidence_text_matches(record_text, expected_text):
    record_key = _evidence_text_key(record_text)
    expected_key = _evidence_text_key(expected_text)
    if not record_key or not expected_key:
        return False
    return record_key == expected_key or record_key in expected_key


def _record_evidence_ok(
    record,
    *,
    expected_page=None,
    expected_text=None,
    expected_figure=_OMIT,
    check_source_text=True,
):
    if not isinstance(record, dict):
        return False
    required = set(_REQUIRED_EVIDENCE_FIELDS)
    if not required.issubset(record.keys()):
        return False
    evidence = record.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        return False
    if not all(
        isinstance(item, dict) and required.issubset(item.keys())
        for item in evidence
    ):
        return False
    primary = evidence[0]
    top_conf = record.get("confidence")
    if top_conf != primary.get("confidence"):
        return False
    profile = record.get("confidence_profile")
    if not isinstance(profile, dict):
        return False
    if not _CONFIDENCE_PROFILE_KEYS.issubset(profile.keys()):
        return False
    if profile.get("overall") != top_conf:
        return False
    if expected_page is not None:
        if record.get("source_page") != expected_page or primary.get("source_page") != expected_page:
            return False
    if expected_figure is not _OMIT:
        if record.get("figure_ref") != expected_figure:
            return False
        if primary.get("figure_ref") != expected_figure:
            return False
    if check_source_text and expected_text is not None:
        if not _evidence_text_matches(record.get("source_text"), expected_text):
            return False
        if not _evidence_text_matches(primary.get("source_text"), expected_text):
            return False
    return True


def _add_evidence_checks(stats, records, **kwargs):
    """Check evidence contract for records; return case-level boolean."""
    if not isinstance(records, list):
        records = [records]
    all_ok = True
    for record in records:
        stats.evidence_total += 1
        ok = _record_evidence_ok(record, **kwargs)
        if ok:
            stats.evidence_correct += 1
        else:
            all_ok = False
    return all_ok


def _evaluate_text_case(case, stats, *, page_base=2, include_claims=True):
    text = case["text"]
    if case.get("real_pdf"):
        # Mirror the document pipeline's bullet-unit normalization while the
        # real-reference verifier still checks the exact raw unit text.
        text = re.sub(r"^[-*•]\s+", "", str(text)).strip()
    expected = case["expected"]
    tags = set(case.get("tags") or [])
    page = int(case.get("page", page_base))
    figure_ref = case.get("figure_ref", "Figure 1")
    expected_claims = Counter()
    predicted_claims = Counter()
    scope_result = None
    actions = []
    signal_records = None
    requirement_result = None
    try:
        scope_result = scope_engine.analyze_instruction_scope(
            text, page=page, figure_ref=figure_ref
        )
        actions = seq.classify_electrical_modification(
            text,
            page=page,
            figure_ref=figure_ref,
            component_names=STANDARD_COMPONENTS,
        )
        requirement_result = mr.extract_requirements_from_text(text, page=5)
        if "signals" in expected:
            signal_records = es.extract_signal_settings_from_text(text, page=3)
    except Exception as error:  # pragma: no cover - defensive
        stats.fail(case.get("id", "?"), f"evaluation error {type(error).__name__}: {error}")
        stats.cases += 1
        stats.exact_total += 1
        stats.evidence_case_total += 1
        stats.evidence_case_correct += 0
        return None

    clauses = scope_result.get("clauses") or []
    actual_scope_kind = scope_result.get("scope_kind")
    actual_auto = bool(scope_result.get("auto_applicable"))
    actual_negated = any(bool(clause.get("negated")) for clause in clauses) or (
        actual_scope_kind in ("prohibition", "negation")
    )
    actual_conditional = any(bool(clause.get("conditional")) for clause in clauses) or (
        actual_scope_kind == "conditional"
    )
    actual_polarities = [
        clause.get("condition_polarity")
        for clause in clauses
        if clause.get("condition_polarity")
    ]

    expected_scope_kind = expected.get("scope_kind")
    expected_auto = bool(expected.get("auto_applicable"))
    expected_negated = bool(expected.get("negated"))
    expected_conditional = bool(expected.get("conditional"))
    expected_claims[f"scope_kind:{expected_scope_kind}"] += 1
    expected_claims[f"scope_auto:{str(expected_auto).lower()}"] += 1
    expected_claims[f"scope_negated:{str(expected_negated).lower()}"] += 1
    expected_claims[f"scope_conditional:{str(expected_conditional).lower()}"] += 1
    if "condition_polarity" in expected:
        expected_claims[
            f"condition_polarity:{expected['condition_polarity']}"
        ] += 1

    predicted_claims[f"scope_kind:{actual_scope_kind}"] += 1
    predicted_claims[f"scope_auto:{str(actual_auto).lower()}"] += 1
    predicted_claims[f"scope_negated:{str(actual_negated).lower()}"] += 1
    predicted_claims[f"scope_conditional:{str(actual_conditional).lower()}"] += 1
    if "condition_polarity" in expected:
        predicted_claims[
            f"condition_polarity:{actual_polarities[0] if actual_polarities else 'none'}"
        ] += 1

    expected_action_claims = _expected_electrical_claims(
        expected.get("electrical_actions") or []
    )
    expected_claims.update(expected_action_claims)
    predicted_action_claims = _electrical_claims(actions)
    predicted_claims.update(predicted_action_claims)

    expected_requirement_claims = _expected_requirements_claims(expected)
    expected_claims.update(expected_requirement_claims)
    predicted_requirement_claims, _predicted_figures = _requirements_claims(
        requirement_result
    )
    predicted_claims.update(predicted_requirement_claims)

    if "signals" in expected:
        expected_claims.update(_expected_signal_claims(expected.get("signals") or []))
        predicted_claims.update(_signal_claims(signal_records or []))

    claims_equal = expected_claims == predicted_claims
    if include_claims:
        stats.add_claims(expected_claims, predicted_claims)
    stats.cases += 1
    stats.exact_total += 1
    if claims_equal:
        stats.exact_correct += 1

    # Wrong auto-application and abstention.
    predicted_auto = bool(actual_auto)
    if any(
        action.get("auto_applicable") and action.get("operative", True)
        for action in actions
    ):
        predicted_auto = True
    if signal_records is not None:
        substantive = _substantive_signal_records(signal_records)
        if substantive and any(
            record.get("auto_applicable", True)
            and not record.get("requires_instructor_confirmation")
            for record in substantive
        ):
            predicted_auto = True
    if predicted_auto:
        stats.auto_attempts += 1
        if not expected_auto:
            stats.wrong_auto += 1
    if not expected_auto:
        stats.abstention_expected += 1
        if not predicted_auto:
            stats.abstention_correct += 1

    # Conditional accuracy (including explicit non-conditional controls).
    if tags & {"conditional", "conditional_control"}:
        stats.conditional_total += 1
        cond_ok = actual_conditional == expected_conditional
        if cond_ok and expected.get("condition_polarity") is not None:
            cond_ok = bool(actual_polarities) and (
                actual_polarities[0] == expected.get("condition_polarity")
            )
        if cond_ok and expected_conditional:
            cond_ok = not bool(actual_auto)
        if cond_ok:
            stats.conditional_correct += 1

    # Negation accuracy (including positive controls from minimal pairs).
    if tags & {"negation", "negation_control"}:
        stats.negation_total += 1
        if actual_negated == expected_negated:
            stats.negation_correct += 1

    # Evidence contract.
    stats.evidence_case_total += 1
    evidence_ok = _add_evidence_checks(
        stats,
        [scope_result],
        expected_page=page,
        expected_text=text,
        expected_figure=figure_ref,
    )
    if actions:
        evidence_ok = (
            _add_evidence_checks(
                stats,
                actions,
                expected_page=page,
                expected_text=text,
                expected_figure=figure_ref,
            )
            and evidence_ok
        )
    if signal_records is not None and _substantive_signal_records(signal_records):
        evidence_ok = (
            _add_evidence_checks(
                stats,
                _substantive_signal_records(signal_records),
                expected_page=3,
                expected_text=text,
                expected_figure=None,
            )
            and evidence_ok
        )
    req_records = (
        list(requirement_result.get("measurement_requirements") or [])
        + list(requirement_result.get("non_numeric_tasks") or [])
    )
    if req_records:
        evidence_ok = (
            _add_evidence_checks(
                stats,
                req_records,
                expected_page=5,
                expected_text=text,
                expected_figure=_OMIT,
            )
            and evidence_ok
        )
    if evidence_ok:
        stats.evidence_case_correct += 1

    if not claims_equal:
        missing = expected_claims - predicted_claims
        extra = predicted_claims - expected_claims
        stats.fail(
            case.get("id", "?"),
            f"missing={dict(missing)} extra={dict(extra)}",
        )
    if not evidence_ok:
        stats.fail(case.get("id", "?"), "evidence contract check failed")

    return {
        "case_id": case.get("id"),
        "family": case.get("family"),
        "split": case.get("split"),
        "language": case.get("language"),
        "tags": sorted(tags),
        "minimal_pair": case.get("minimal_pair"),
        "expected_claims": expected_claims,
        "predicted_claims": predicted_claims,
        "claims_equal": claims_equal,
        "expected_auto": expected_auto,
        "predicted_auto": predicted_auto,
        "expected_scope_kind": expected_scope_kind,
        "actual_scope_kind": actual_scope_kind,
        "evidence_ok": evidence_ok,
        "real_pdf": case.get("real_pdf"),
    }


def _evaluate_document_case(case, stats):
    pages = case["pages"]
    expected = case["expected"]
    tags = set(case.get("tags") or [])
    stats.cases += 1
    stats.exact_total += 1
    stats.evidence_case_total += 1
    try:
        result = mr.extract_measurement_requirements(pages, page=1)
    except Exception as error:  # pragma: no cover - defensive
        stats.fail(case.get("id", "?"), f"document error {type(error).__name__}: {error}")
        return None
    expected_counter = Counter(
        f"figure:{category}@{figure_ref}"
        for category, figure_ref in expected.get("figure_records") or []
    )
    predicted_records = [
        (
            record.get("category"),
            str(record.get("figure_ref")) if record.get("figure_ref") else "None",
        )
        for record in result.get("measurement_requirements") or []
    ]
    predicted_counter = Counter(
        f"figure:{category}@{figure_ref}"
        for category, figure_ref in predicted_records
    )
    expected_claims = expected_counter
    predicted_claims = predicted_counter
    claims_equal = stats.add_claims(expected_claims, predicted_claims)
    if claims_equal:
        stats.exact_correct += 1
    stats.figure_case_total += 1
    if claims_equal:
        stats.figure_case_correct += 1
    overlap = sum((expected_counter & predicted_counter).values())
    stats.figure_total += max(
        sum(expected_counter.values()), sum(predicted_counter.values())
    )
    stats.figure_correct += overlap
    # Ambiguous figure references must require confirmation and carry None.
    for record in result.get("measurement_requirements") or []:
        if record.get("category") in {
            category for category, figure_ref in expected.get("figure_records") or [] if figure_ref == "None"
        } and record.get("figure_ref") is None:
            if not record.get("requires_instructor_confirmation"):
                stats.fail(
                    case.get("id", "?"),
                    "ambiguous figure record did not require confirmation",
                )
    records = list(result.get("measurement_requirements") or []) + list(
        result.get("non_numeric_tasks") or []
    )
    evidence_ok = _add_evidence_checks(
        stats,
        records,
        check_source_text=True,
    ) if records else True
    # Also validate document context circuits have evidence fields.
    circuits = result.get("document_context", {}).get("circuits") or []
    if circuits:
        evidence_ok = (
            _add_evidence_checks(stats, circuits, check_source_text=False)
            and evidence_ok
        )
    if evidence_ok:
        stats.evidence_case_correct += 1
    else:
        stats.fail(case.get("id", "?"), "document evidence contract check failed")
    if not claims_equal:
        stats.fail(
            case.get("id", "?"),
            f"missing={dict(expected_counter - predicted_counter)} "
            f"extra={dict(predicted_counter - expected_counter)}",
        )
    return {
        "case_id": case.get("id"),
        "family": case.get("family"),
        "split": case.get("split"),
        "language": case.get("language"),
        "tags": sorted(tags),
        "expected_claims": expected_claims,
        "predicted_claims": predicted_claims,
        "claims_equal": claims_equal,
        "evidence_ok": evidence_ok,
    }


# ---------------------------------------------------------------------------
# Real local PDF labelled reference set
# ---------------------------------------------------------------------------


def _real_case(
    pdf,
    page,
    text,
    scope_kind,
    auto,
    *,
    negated=None,
    condition_polarity=None,
    reqs=None,
    tasks=None,
    signals=None,
):
    tags = ["real_pdf", "manually_labelled", scope_kind]
    if scope_kind in ("prohibition", "negation"):
        tags.append("negation")
    case = spec(
        text,
        scope_kind=scope_kind,
        auto=auto,
        negated=negated,
        condition_polarity=condition_polarity,
        reqs=list(reqs or []),
        tasks=list(tasks or []),
        signals=list(signals or []),
        lang="en",
        tags=tuple(tags),
    )
    case["real_pdf"] = pdf
    case["page"] = int(page)
    case["family"] = "real_pdf_reference"
    case["split"] = "real_reference"
    case["id"] = f"real:{pdf}:p{int(page)}:{len(str(text))}"
    return case


def build_real_reference_cases():
    """Return manually labelled real-PDF instruction cases.

    Labels are evaluation-only annotations.  They are never imported by the
    extraction modules and do not encode experiment answers.
    """
    return [
        _real_case('extra/N02.pdf', 3, 'DO NOT remove them.', 'prohibition', False, negated=True, reqs=[], tasks=[], signals=[]),
        _real_case('extra/N02.pdf', 4, 'Why or why not?', 'discussion', False, reqs=[], tasks=['discussion'], signals=[]),
        _real_case('extra/N02.pdf', 4, 'Finally, explain why you built the triangle wave generator.', 'discussion', False, reqs=[], tasks=['discussion'], signals=[]),
        _real_case('extra/N02.pdf', 4, 'Observe these two waveforms together using the scope’s dual trace ability.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('extra/N02.pdf', 5, 'Disconnect the power supply and reset it to produce a single 12V output.', 'operative', True, reqs=[], tasks=[], signals=[{'positive_supply_v': 12.0}]),
        _real_case('extra/N02.pdf', 5, 'Compare what you see to what you expected to see.', 'comparison', False, reqs=[], tasks=['comparison'], signals=[]),
        _real_case('extra/N05.pdf', 4, 'Design the ac characteristics of the amplifier.', 'design', False, reqs=[], tasks=['design'], signals=[]),
        _real_case('extra/N05.pdf', 5, 'Construct the CS amplifier shown in Figure 1.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('extra/N05.pdf', 5, 'Compare this to your calculated values.', 'comparison', False, reqs=[], tasks=['comparison'], signals=[]),
        _real_case('extra/N05.pdf', 5, 'You must test your 2N7000 MOSFET with the curve tracer before build your', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('extra/N05.pdf', 5, 'Record the values of the bias network resistors and the capacitors you used in the circuit.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('extra/N08.pdf', 1, '2 Resistively Loaded Common Source Ampliﬁer Build the common source ampliﬁer picture in Figure 1 using the TN2106 N-channel MOSFET.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('extra/N08.pdf', 1, 'Measure rin, rout, gm, av, and VSW for this design.', 'operative', True, reqs=['input_impedance', 'output_impedance', 'voltage_gain', 'output_voltage_swing'], tasks=[], signals=[]),
        _real_case('extra/N08.pdf', 1, 'Comment on diﬀerences in your results as compared to the resistively loaded common source ampliﬁer.', 'discussion', False, reqs=[], tasks=['discussion'], signals=[]),
        _real_case('extra/N10.pdf', 1, 'Proceed to construct the circuit shown in Fig. 1.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('extra/N10.pdf', 2, 'Set the scope to its XY display mode.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('extra/N10.pdf', 2, 'Set the oscillator to 30 Hz with its amplitude knob turned all the way down.', 'operative', True, reqs=[], tasks=[], signals=[{'frequency_hz': 30.0}]),
        _real_case('extra/N10.pdf', 2, 'Why is the orientation of this curve different from the usual form sketched in lecture?', 'discussion', False, reqs=[], tasks=['discussion'], signals=[]),
        _real_case('extra/N10.pdf', 3, 'Replace the 1N4001 with a 1N4730 Si Zener diode and repeat the measurements you made above.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('extra/N10.pdf', 4, 'Observe the magnitude of the ripple.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/0.pdf', 1, 'Compare this to a differential voltage that is defined between two floating (ungrounded) nodes.', 'comparison', False, reqs=[], tasks=['comparison'], signals=[]),
        _real_case('newlab/0.pdf', 2, 'Record a wide range of values of the load current IL as you vary the resistance Rtest.', 'operative', True, reqs=['branch_current'], tasks=[], signals=[]),
        _real_case('newlab/0.pdf', 4, 'Important Note #2: Two of the BJTs on the IC are closely matched and are intended for use as a differential pair; consult the data sheet.', 'warning', False, negated=False, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/0.pdf', 4, 'Important Note #3: Select reasonable component values that satisfy the specifications yet do not exceed the various device ratings and other practical limits.', 'warning', False, negated=True, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/0.pdf', 4, 'Observe the common- mode range of the diff amp (i.e., keep Q1 and Q2 within the active region).', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/0.pdf', 3, 'Explain how you used the plot and/or measured data to determine the Norton equivalent circuit of the current mirror.', 'discussion', False, reqs=[], tasks=['discussion'], signals=[]),
        _real_case('newlab/0.pdf', 5, 'Record your measurements; you will need them later.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/0.pdf', 5, 'If the positive half-cycle and negative half-cycle of the output waveform do not have the same magnitudes, then the amplifier is probably operating nonlinearly.', 'conditional', False, condition_polarity='if', reqs=[], tasks=[], signals=[]),
        _real_case('newlab/1.pdf', 1, 'Use ID1 = 1 mA and VDD = 5 V.', 'operative', True, reqs=[], tasks=[], signals=[{'positive_supply_v': 5.0}]),
        _real_case('newlab/1.pdf', 1, 'For the cascoded current mirror, set VB2 wisely to maximize the output swing while keeping the transistors in saturation.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/1.pdf', 3, 'Determine the input bias point for maximum singnal swing.', 'operative', True, reqs=['dc_operating_point', 'output_voltage_swing'], tasks=[], signals=[]),
        _real_case('newlab/1.pdf', 3, 'Current mirrors Repeat the following for the normal current mirror and cascoded current mirror.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/1.pdf', 4, 'Apply a 1-kHz 10-mVpp sinusoid and find the small-signal gain of the amplifier.', 'operative', True, reqs=['voltage_gain'], tasks=[], signals=[_sine_fields(1000.0, 0.01)]),
        _real_case('newlab/2.pdf', 2, 'For example, an 8-pole filter would use 4 op-amps.', 'hypothetical', False, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/2.pdf', 2, 'The gain can be set to any convenient value.', 'optional', False, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/2.pdf', 5, 'Calculate the gain of the filter at 0.5, 1, 2, 4, and 10 times cf .', 'operative', True, reqs=['voltage_gain'], tasks=[], signals=[]),
        _real_case('newlab/2.pdf', 5, 'You are not required to build and test this circuit.', 'optional', False, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/2.pdf', 5, 'Use a 10V(p-p) input signal.', 'operative', True, reqs=[], tasks=[], signals=[{'vpp_v': 10.0, '_requires': True}]),
        _real_case('newlab/3.pdf', 2, 'Measure the output impedance.', 'operative', True, reqs=['output_impedance'], tasks=[], signals=[]),
        _real_case('newlab/3.pdf', 2, 'Explain any signiﬁcant distortion in your output waveform.', 'discussion', False, reqs=[], tasks=['discussion'], signals=[]),
        _real_case('newlab/3.pdf', 2, 'What is the maximum eﬃciency you can achieve?', 'discussion', False, reqs=[], tasks=['discussion'], signals=[]),
        _real_case('newlab/3.pdf', 2, 'The class AB ampliﬁer should be built to the design in Figure 1.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/4.pdf', 6, 'Construct the Class-B amplifier shown in Figure 1.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/4.pdf', 8, 'Do Not connect the load resistor until you verify the Q-point and the output voltage is ≈ 0Vdc.', 'prohibition', False, negated=True, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/4.pdf', 5, 'Design the ac characteristics of the amplifiers.', 'design', False, reqs=[], tasks=['design'], signals=[]),
        _real_case('newlab/4.pdf', 5, 'Compare this to your calculated values.', 'comparison', False, reqs=[], tasks=['comparison'], signals=[]),
        _real_case('newlab/4.pdf', 5, 'Use the 1N4002 diodes.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/5.pdf', 1, 'Build the circuit pictured in Figure 1.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/5.pdf', 1, 'Measure the oﬀset voltage of your constructed ampliﬁer.', 'operative', True, reqs=['node_voltage'], tasks=[], signals=[]),
        _real_case('newlab/5.pdf', 1, 'You can make the diﬀerential inputs by using two op-amps, one conﬁgured as an inverting ampliﬁer and the other as non-inverting.', 'optional', False, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/5.pdf', 1, 'Please keep it on your breadboard for use in future labs.', 'operative', True, reqs=[], tasks=[], signals=[]),
        _real_case('newlab/5.pdf', 1, 'Be sure to adjust your test inputs so that the current in each of the diﬀerential transistors is the same.', 'operative', True, reqs=[], tasks=[], signals=[]),
    ]


def _real_reference_page_units(pdf_path):
    pages = dc.normalize_pages(pdf_path.read_bytes())
    units, _headings, _tables, _lines = dc.extract_units(pages)
    by_page = defaultdict(list)
    for unit in units:
        by_page[int(unit.get("page", 1))].append(_norm_text(unit.get("text")))
    return pages, by_page


def _evaluate_real_reference_cases(cases, input_root=None):
    stats = SuiteStats("real_reference")
    base = Path(input_root) if input_root else (ROOT / "tmp" / "input")
    pdf_cache = {}
    verified = 0
    details = []
    for raw_case in cases:
        case = copy.deepcopy(raw_case)
        pdf_rel = case.get("real_pdf")
        if not pdf_rel:
            stats.cases += 1
            stats.exact_total += 1
            stats.fail(case.get("id", "?"), "missing real_pdf metadata")
            continue
        pdf_path = base / pdf_rel
        if pdf_rel not in pdf_cache:
            if not pdf_path.exists():
                pdf_cache[pdf_rel] = (False, {})
            else:
                try:
                    _pages, by_page = _real_reference_page_units(pdf_path)
                    pdf_cache[pdf_rel] = (True, by_page)
                except Exception as error:  # pragma: no cover - local asset dependent
                    pdf_cache[pdf_rel] = (False, {"error": str(error)})
        exists, by_page = pdf_cache[pdf_rel]
        page = int(case.get("page", 1))
        text_norm = _norm_text(case.get("text"))
        if exists and text_norm in by_page.get(page, []):
            case["real_text_verified"] = True
            verified += 1
        else:
            case["real_text_verified"] = False
            stats.fail(
                case.get("id", "?"),
                f"labelled text not found on {pdf_rel} page {page}",
            )
        case.setdefault("figure_ref", None)
        result = _evaluate_text_case(case, stats, page_base=page)
        if result is not None:
            result["real_text_verified"] = case["real_text_verified"]
            result["real_pdf"] = pdf_rel
            result["page"] = page
            details.append(result)
    return stats, details, verified


# ---------------------------------------------------------------------------
# Real local PDF smoke / compliance checks
# ---------------------------------------------------------------------------


def _walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _walk_keys(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk_keys(item)


def _all_auto_applied_false(value):
    if isinstance(value, dict):
        if "auto_applied" in value and value.get("auto_applied") is not False:
            return False
        return all(_all_auto_applied_false(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return all(_all_auto_applied_false(item) for item in value)
    return True


def _all_conditional_branches_unapplied(sequence_result):
    for step in sequence_result.get("steps") or []:
        if not isinstance(step, dict):
            continue
        for branch in step.get("conditional_branches") or []:
            if not isinstance(branch, dict):
                continue
            if branch.get("applied") not in (False, None):
                return False
            if branch.get("auto_applicable") not in (False, None):
                return False
    for warning in sequence_result.get("explicit_warnings") or []:
        if isinstance(warning, dict) and warning.get("auto_applicable") is True:
            return False
    return True


def run_real_smoke_checks(root=None):
    base = Path(root) if root else (ROOT / "tmp" / "input")
    paths = sorted(base.rglob("*.pdf")) if base.exists() else []
    if not paths:
        return {
            "available": False,
            "directory": str(base),
            "pdf_count": 0,
            "summary": {"smoke_accuracy": None, "checks_passed": 0, "checks_total": 0},
            "pdfs": [],
        }
    records = []
    for path in paths:
        relative = path.relative_to(base).as_posix()
        checks = {
            "load_pages": False,
            "document_layer": False,
            "semantic_layers": False,
            "sequence_layer": False,
            "bridge_layer": False,
            "evidence_contract": False,
            "scope_safety": False,
            "leak_free": False,
            "json_serializable": False,
        }
        entry = {
            "path": relative,
            "status": "ok",
            "pages": 0,
            "characters": 2000,
            "circuits": 0,
            "filled_component_values": 0,
            "component_suggestions": 685,
            "component_conflicts": 0,
            "signal_records": 0,
            "variants": 0,
            "auto_applicable_variants": 0,
            "numeric_requirements": 0,
            "non_numeric_tasks": 0,
            "sequence_steps": 0,
            "conditional_branches": 0,
            "unresolved_actions": 0,
            "checks": checks,
        }
        try:
            pages = dc.normalize_pages(path.read_bytes())
            entry["pages"] = len(pages)
            entry["characters"] = sum(len(str(page or "")) for page in pages)
            checks["load_pages"] = bool(pages) and entry["characters"] > 0

            document_result = dc.resolve_component_values(pages)
            checks["document_layer"] = isinstance(document_result, dict) and isinstance(
                document_result.get("circuits"), list
            )

            signal_records = es.extract_signal_settings(pages)
            variant_result = es.extract_experiment_variants(
                pages, document_result=document_result
            )
            requirement_result = mr.extract_measurement_requirements(
                pages, document_result=document_result
            )
            sequence_result = seq.analyze_experiment_sequence(
                pages, document_result=document_result
            )
            bridge_payload = bridge.build_semantic_payload(
                pages, document_result=document_result
            )
            checks["semantic_layers"] = all(
                isinstance(item, (list, dict))
                for item in (
                    signal_records,
                    variant_result,
                    requirement_result,
                )
            )
            checks["sequence_layer"] = isinstance(sequence_result, dict) and isinstance(
                sequence_result.get("steps"), list
            )
            checks["bridge_layer"] = isinstance(bridge_payload, dict) and (
                bridge_payload.get("expected_answers_included") is False
            )

            variants = variant_result.get("variants") or []
            numeric_requirements = requirement_result.get("measurement_requirements") or []
            non_numeric_tasks = requirement_result.get("non_numeric_tasks") or []
            steps = sequence_result.get("steps") or []
            entry.update(
                {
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
                    "signal_records": len(signal_records or []),
                    "variants": len(variants),
                    "auto_applicable_variants": sum(
                        1 for item in variants if item.get("auto_applicable")
                    ),
                    "numeric_requirements": len(numeric_requirements),
                    "non_numeric_tasks": len(non_numeric_tasks),
                    "sequence_steps": len(steps),
                    "conditional_branches": sum(
                        len(step.get("conditional_branches") or [])
                        for step in steps
                        if isinstance(step, dict)
                    ),
                    "unresolved_actions": sum(
                        len(step.get("unresolved_actions") or [])
                        for step in steps
                        if isinstance(step, dict)
                    ),
                }
            )

            all_outputs = {
                "document": document_result,
                "signals": signal_records,
                "variants": variant_result,
                "requirements": {
                    key: value
                    for key, value in requirement_result.items()
                    if key != "document_context"
                },
                "sequence": sequence_result,
                "bridge": bridge_payload,
            }
            core_records = []
            for collection in (
                document_result.get("circuits") or [],
                document_result.get("applied_associations") or [],
                document_result.get("suggestions") or [],
                document_result.get("conflicts") or [],
                signal_records or [],
                variant_result.get("base_circuits") or [],
                variants,
                numeric_requirements,
                non_numeric_tasks,
                steps,
                sequence_result.get("measurement_requirements") or [],
            ):
                core_records.extend(
                    item for item in collection if isinstance(item, dict)
                )
            checks["evidence_contract"] = all(
                _record_evidence_ok(item, check_source_text=False)
                for item in core_records
            )
            checks["scope_safety"] = (
                _all_conditional_branches_unapplied(sequence_result)
                and _all_auto_applied_false(bridge_payload)
            )
            checks["leak_free"] = not any(
                set(_walk_keys(all_outputs)) & mr.RESULT_LEAK_KEYS
            )
            json.dumps(all_outputs, ensure_ascii=False)
            checks["json_serializable"] = True
        except Exception as error:  # pragma: no cover - local asset dependent
            entry["status"] = "error"
            entry["error"] = f"{type(error).__name__}: {error}"
        entry["checks_passed"] = sum(1 for value in checks.values() if value)
        entry["checks_total"] = len(checks)
        records.append(entry)
    checks_passed = sum(item["checks_passed"] for item in records)
    checks_total = sum(item["checks_total"] for item in records)
    summary = {
        "total_pdfs": len(records),
        "ok_pdfs": sum(1 for item in records if item["status"] == "ok"),
        "error_pdfs": sum(1 for item in records if item["status"] != "ok"),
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
        "total_signal_records": sum(item.get("signal_records", 0) for item in records),
        "total_variants": sum(item.get("variants", 0) for item in records),
        "total_numeric_requirements": sum(
            item.get("numeric_requirements", 0) for item in records
        ),
        "total_non_numeric_tasks": sum(
            item.get("non_numeric_tasks", 0) for item in records
        ),
        "total_sequence_steps": sum(item.get("sequence_steps", 0) for item in records),
        "checks_passed": checks_passed,
        "checks_total": checks_total,
        "smoke_accuracy": round(_ratio(checks_passed, checks_total, 0.0), 6),
        "all_checks_passed": checks_passed == checks_total,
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


def _stable_split(family_id):
    digest = hashlib.sha256(family_id.encode("utf-8")).hexdigest()
    return "validation" if int(digest[:8], 16) % 5 in (0, 1) else "development"


def build_synthetic_cases():
    cases = []
    for family_id, builder in _FAMILY_BUILDERS:
        items = builder()
        split = _stable_split(family_id)
        for index, item in enumerate(items, 1):
            item = copy.deepcopy(item)
            item["id"] = f"{family_id}:{index:03d}"
            item["family"] = family_id
            item["split"] = split
            cases.append(item)
    return cases


def _pair_metrics(case_results):
    pair_groups = defaultdict(list)
    for result in case_results:
        pair = result.get("minimal_pair") if isinstance(result, dict) else None
        if not pair:
            continue
        key = (pair.get("pair_type"), pair.get("pair_id"), result.get("split"))
        pair_groups[key].append(result)
    by_type = defaultdict(lambda: {"pairs": 0, "pairs_correct": 0, "cases": 0, "cases_correct": 0})
    for (pair_type, _pair_id, _split), results in sorted(pair_groups.items()):
        by_type[pair_type]["pairs"] += 1
        by_type[pair_type]["cases"] += len(results)
        cases_correct = sum(1 for item in results if item.get("claims_equal"))
        by_type[pair_type]["cases_correct"] += cases_correct
        if results and cases_correct == len(results):
            by_type[pair_type]["pairs_correct"] += 1
    report = {}
    total_pairs = 0
    correct_pairs = 0
    total_cases = 0
    correct_cases = 0
    for pair_type, counts in sorted(by_type.items()):
        total_pairs += counts["pairs"]
        correct_pairs += counts["pairs_correct"]
        total_cases += counts["cases"]
        correct_cases += counts["cases_correct"]
        report[pair_type] = {
            **counts,
            "pair_accuracy": round(
                _ratio(counts["pairs_correct"], counts["pairs"]), 6
            ),
            "case_accuracy": round(
                _ratio(counts["cases_correct"], counts["cases"]), 6
            ),
        }
    return {
        "by_type": report,
        "pairs_total": total_pairs,
        "pairs_correct": correct_pairs,
        "pair_accuracy": round(_ratio(correct_pairs, total_pairs), 6),
        "cases_total": total_cases,
        "cases_correct": correct_cases,
        "case_accuracy": round(_ratio(correct_cases, total_cases), 6),
    }


def run_benchmark(include_real_pdfs=True):
    synthetic_cases = build_synthetic_cases()
    split_stats = {
        "development": SuiteStats("development"),
        "validation": SuiteStats("validation"),
    }
    document_stats = SuiteStats("document_figure")
    case_results = []
    family_counts = Counter()
    family_split = {}
    language_counts = Counter()
    tag_counts = Counter()
    unique_texts = set()
    unique_numeric_normalized = set()
    synthetic_text_cases = 0
    synthetic_document_cases = 0
    for case in synthetic_cases:
        family_counts[case["family"]] += 1
        family_split[case["family"]] = case["split"]
        language_counts[case.get("language", "unknown")] += 1
        for tag in case.get("tags") or []:
            tag_counts[tag] += 1
        if case.get("kind") == "document":
            synthetic_document_cases += 1
            result = _evaluate_document_case(case, split_stats[case["split"]])
            if result is not None:
                case_results.append(result)
            # Separate aggregate stats for the document/figure suite.
            _evaluate_document_case(case, document_stats)
        else:
            synthetic_text_cases += 1
            normalized_text = _norm_text(case.get("text"))
            unique_texts.add(normalized_text)
            unique_numeric_normalized.add(
                re.sub(r"\d+(?:[.,]\d+)?", "#", normalized_text)
            )
            result = _evaluate_text_case(case, split_stats[case["split"]])
            if result is not None:
                case_results.append(result)

    overall_synthetic = _combine_stats(
        "synthetic",
        [split_stats["development"], split_stats["validation"]],
    )
    pair_metrics = _pair_metrics(case_results)

    real_cases = build_real_reference_cases()
    real_stats, real_details, real_verified = _evaluate_real_reference_cases(real_cases)
    real_pdfs = (
        run_real_smoke_checks()
        if include_real_pdfs
        else {
            "available": False,
            "directory": str(ROOT / "tmp" / "input"),
            "pdf_count": 0,
            "summary": {"smoke_accuracy": None, "checks_passed": 0, "checks_total": 0},
            "pdfs": [],
        }
    )

    thresholds = {
        "synthetic_cases_min": 1000,
        "unique_instruction_texts_min": 300,
        "unique_numeric_normalized_texts_min": 300,
        "precision_min": 0.95,
        "recall_min": 0.95,
        "wrong_auto_application_rate_max": 0.02,
        "conditional_accuracy_min": 0.95,
        "negation_accuracy_min": 0.95,
        "figure_association_accuracy_min": 0.95,
        "evidence_correctness_min": 1.0,
        "pair_accuracy_min": 0.95,
        "real_reference_cases_min": 30,
        "real_reference_precision_min": 0.85,
        "real_reference_recall_min": 0.85,
        "real_smoke_accuracy_min": 1.0,
    }
    synthetic_metrics = overall_synthetic.metrics()
    real_metrics = real_stats.metrics()
    smoke_summary = real_pdfs.get("summary") or {}
    checks = {
        "synthetic_cases_min": synthetic_metrics["cases"]
        >= thresholds["synthetic_cases_min"],
        "unique_instruction_texts_min": len(unique_texts)
        >= thresholds["unique_instruction_texts_min"],
        "unique_numeric_normalized_texts_min": len(unique_numeric_normalized)
        >= thresholds["unique_numeric_normalized_texts_min"],
        "precision_threshold": synthetic_metrics["precision"]
        >= thresholds["precision_min"],
        "recall_threshold": synthetic_metrics["recall"]
        >= thresholds["recall_min"],
        "wrong_auto_application_threshold": synthetic_metrics[
            "wrong_auto_application_rate"
        ]
        <= thresholds["wrong_auto_application_rate_max"],
        "conditional_accuracy_threshold": synthetic_metrics["conditional_accuracy"]
        >= thresholds["conditional_accuracy_min"],
        "negation_accuracy_threshold": synthetic_metrics["negation_accuracy"]
        >= thresholds["negation_accuracy_min"],
        "figure_association_threshold": synthetic_metrics[
            "figure_association_accuracy"
        ]
        >= thresholds["figure_association_accuracy_min"],
        "evidence_correctness_threshold": synthetic_metrics["evidence_correctness"]
        >= thresholds["evidence_correctness_min"],
        "pair_accuracy_threshold": pair_metrics["pair_accuracy"]
        >= thresholds["pair_accuracy_min"],
        "all_required_pair_types_present": {
            "replace/do_not_replace",
            "connect/disconnect",
            "increase_by/increase_to",
            "Vpeak/Vpp/Vrms",
            "input/output",
            "must/may",
            "measured/expected",
            "if/unless",
        }.issubset(set(pair_metrics["by_type"])),
        "split_families_not_broken": all(
            {
                result.get("split")
                for result in case_results
                if result.get("family") == family
            }
            <= {family_split[family]}
            for family in family_counts
        ),
        "real_reference_count": len(real_cases)
        >= thresholds["real_reference_cases_min"],
        "real_reference_text_verified": real_verified == len(real_cases),
        "real_reference_precision_threshold": real_metrics["precision"]
        >= thresholds["real_reference_precision_min"],
        "real_reference_recall_threshold": real_metrics["recall"]
        >= thresholds["real_reference_recall_min"],
        "real_smoke_accuracy_threshold": (
            not real_pdfs.get("available")
            or (
                smoke_summary.get("smoke_accuracy") or 0.0
            )
            >= thresholds["real_smoke_accuracy_min"]
        ),
    }
    return {
        "benchmark": "scopesense-adversarial-phase3",
        "version": 1,
        "item_counts": {
            "synthetic_cases": len(synthetic_cases),
            "synthetic_text_cases": synthetic_text_cases,
            "synthetic_document_cases": synthetic_document_cases,
            "unique_instruction_texts": len(unique_texts),
            "unique_numeric_normalized_texts": len(unique_numeric_normalized),
            "pattern_families": len(family_counts),
            "by_family": dict(sorted(family_counts.items())),
            "by_split": {
                split: sum(
                    1 for case in synthetic_cases if case.get("split") == split
                )
                for split in ("development", "validation")
            },
            "by_language": dict(sorted(language_counts.items())),
            "by_tag": dict(sorted(tag_counts.items())),
            "minimal_pair_cases": pair_metrics["cases_total"],
            "minimal_pair_groups": pair_metrics["pairs_total"],
            "real_reference_cases": len(real_cases),
            "real_reference_verified_texts": real_verified,
        },
        "metrics": {
            "synthetic_overall": synthetic_metrics,
            "synthetic_by_split": {
                split: stats.metrics()
                for split, stats in split_stats.items()
            },
            "document_figure": document_stats.metrics(),
            "minimal_pairs": pair_metrics,
            "real_reference": real_metrics,
            "real_smoke": smoke_summary,
        },
        "raw_counts": {
            "synthetic_overall": {
                "tp": overall_synthetic.tp,
                "fp": overall_synthetic.fp,
                "fn": overall_synthetic.fn,
                "auto_attempts": overall_synthetic.auto_attempts,
                "wrong_auto": overall_synthetic.wrong_auto,
                "abstention_expected": overall_synthetic.abstention_expected,
                "abstention_correct": overall_synthetic.abstention_correct,
                "conditional_total": overall_synthetic.conditional_total,
                "conditional_correct": overall_synthetic.conditional_correct,
                "negation_total": overall_synthetic.negation_total,
                "negation_correct": overall_synthetic.negation_correct,
                "figure_total": overall_synthetic.figure_total,
                "figure_correct": overall_synthetic.figure_correct,
                "evidence_total": overall_synthetic.evidence_total,
                "evidence_correct": overall_synthetic.evidence_correct,
            },
            "missing_claim_examples": dict(
                overall_synthetic.missing_claims.most_common(30)
            ),
            "extra_claim_examples": dict(
                overall_synthetic.extra_claims.most_common(30)
            ),
        },
        "thresholds": thresholds,
        "checks": checks,
        "all_checks_passed": all(checks.values()),
        "failures": {
            "development": list(split_stats["development"].failures[:80]),
            "validation": list(split_stats["validation"].failures[:80]),
            "real_reference": list(real_stats.failures[:80]),
        },
        "real_pdfs": real_pdfs,
        "real_reference_details": real_details,
    }


def format_markdown(result):
    lines = ["# Semantic Phase 3 Adversarial Benchmark", ""]
    counts = result["item_counts"]
    lines.append(
        f"- Synthetic cases: {counts['synthetic_cases']} "
        f"({counts['synthetic_text_cases']} text, "
        f"{counts['synthetic_document_cases']} document/figure)"
    )
    lines.append(f"- Unique instruction texts: {counts['unique_instruction_texts']}")
    lines.append(
        "- Unique numeric-normalized instruction texts: "
        f"{counts['unique_numeric_normalized_texts']}"
    )
    lines.append(f"- Pattern families: {counts['pattern_families']}")
    lines.append(f"- Splits: {counts['by_split']}")
    lines.append(f"- Languages: {counts['by_language']}")
    lines.append(
        f"- Minimal pairs: {counts['minimal_pair_groups']} groups / "
        f"{counts['minimal_pair_cases']} cases"
    )
    lines.append(
        f"- Real labelled references: {counts['real_reference_cases']} "
        f"({counts['real_reference_verified_texts']} verified against local PDFs)"
    )
    lines.append("")
    lines.append("## Synthetic metrics")
    lines.append("")
    lines.append(
        "| Split | Cases | Precision | Recall | F1 | Wrong auto-app | "
        "Conditional acc. | Negation acc. | Figure assoc. | Evidence | Exact |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")

    def pct(value):
        if value is None:
            return "n/a"
        return f"{value * 100:.2f}%"

    rows = [
        ("development", result["metrics"]["synthetic_by_split"]["development"]),
        ("validation", result["metrics"]["synthetic_by_split"]["validation"]),
        ("overall", result["metrics"]["synthetic_overall"]),
        ("real_reference", result["metrics"]["real_reference"]),
    ]
    for name, metrics in rows:
        lines.append(
            f"| {name} | {metrics['cases']} | {pct(metrics['precision'])} | "
            f"{pct(metrics['recall'])} | {pct(metrics['f1'])} | "
            f"{pct(metrics['wrong_auto_application_rate'])} "
            f"({metrics['wrong_auto_applications']}/{metrics['auto_attempts']}) | "
            f"{pct(metrics['conditional_accuracy'])} | "
            f"{pct(metrics['negation_accuracy'])} | "
            f"{pct(metrics['figure_association_accuracy'])} | "
            f"{pct(metrics['evidence_correctness'])} | "
            f"{pct(metrics['exact_case_accuracy'])} |"
        )
    lines.append("")
    lines.append("## Minimal pairs")
    lines.append("")
    lines.append(
        "| Contrast | Groups | Pair accuracy | Cases | Case accuracy |"
    )
    lines.append("|---|---:|---:|---:|---:|")
    for pair_type, metrics in result["metrics"]["minimal_pairs"]["by_type"].items():
        lines.append(
            f"| {pair_type} | {metrics['pairs']} | {pct(metrics['pair_accuracy'])} | "
            f"{metrics['cases']} | {pct(metrics['case_accuracy'])} |"
        )
    lines.append("")
    lines.append(
        f"- Overall minimal-pair accuracy: "
        f"{pct(result['metrics']['minimal_pairs']['pair_accuracy'])}"
    )
    lines.append("")
    lines.append("## Real-PDF smoke/compliance")
    lines.append("")
    smoke = result.get("real_pdfs") or {}
    summary = smoke.get("summary") or {}
    lines.append(
        f"- Smoke accuracy: {pct(summary.get('smoke_accuracy'))} "
        f"({summary.get('checks_passed', 0)}/{summary.get('checks_total', 0)} checks, "
        f"{summary.get('ok_pdfs', 0)}/{summary.get('total_pdfs', 0)} PDFs ok)"
    )
    lines.append(
        "Smoke accuracy measures deterministic load/evidence/safety/leak-free/JSON "
        "compliance checks over the local PDFs, not labelled semantic accuracy."
    )
    lines.append("")
    lines.append("| PDF | Pages | Circuits | Signals | Variants | Reqs | Tasks | Steps | Checks |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for pdf in smoke.get("pdfs") or []:
        lines.append(
            f"| {pdf['path']} | {pdf.get('pages', 0)} | {pdf.get('circuits', 0)} | "
            f"{pdf.get('signal_records', 0)} | {pdf.get('variants', 0)} | "
            f"{pdf.get('numeric_requirements', 0)} | {pdf.get('non_numeric_tasks', 0)} | "
            f"{pdf.get('sequence_steps', 0)} | "
            f"{pdf.get('checks_passed', 0)}/{pdf.get('checks_total', 0)} |"
        )
    lines.append("")
    lines.append("## Checks and thresholds")
    lines.append("")
    lines.append(f"- Thresholds: {result['thresholds']}")
    lines.append(f"- All checks passed: {result['all_checks_passed']}")
    for name, passed in result["checks"].items():
        lines.append(f"- {name}: {'PASS' if passed else 'FAIL'}")
    lines.append("")
    lines.append("## Failure examples")
    lines.append("")
    any_failure = False
    for suite, items in (result.get("failures") or {}).items():
        if not items:
            continue
        any_failure = True
        lines.append(f"### {suite}")
        for item in items[:20]:
            lines.append(f"- {item}")
        lines.append("")
    if not any_failure:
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

"""Electrical modification semantics and sequential experiment understanding.

This module models laboratory procedures as ordered steps with explicit state:
base circuit, active component state, source parameters, inherited/changed/
restored settings, measurement requirements, dependencies, conditional
branches, evidence and instructor-confirmation flags.

The original circuit is kept in an immutable snapshot.  Each step works on a
copy of the previous state, so removing/shorting/replacing a component in one
step never destructively mutates the original circuit or earlier step
snapshots.
"""

from __future__ import annotations

import copy
import re

from . import document_context as dc
from . import experiment_semantics as es
from . import instruction_scope as scope_engine
from . import measurement_requirements as mr
from . import value_evidence


def _re_compile(pattern, flags=0):
    return re.compile(pattern, flags | re.IGNORECASE)


def _re_search(pattern, string, flags=0):
    return re.search(pattern, string, flags | re.IGNORECASE)


def _re_finditer(pattern, string, flags=0):
    return re.finditer(pattern, string, flags | re.IGNORECASE)


def _re_fullmatch(pattern, string, flags=0):
    return re.fullmatch(pattern, string, flags | re.IGNORECASE)


def _re_sub(pattern, repl, string, count=0, flags=0):
    return re.sub(pattern, repl, string, count=count, flags=flags | re.IGNORECASE)


# ---------------------------------------------------------------------------
# Electrical modification schema
# ---------------------------------------------------------------------------

ELECTRICAL_MODIFICATION_TYPES = (
    "remove_component",
    "disconnect",
    "short_component",
    "bypass_capacitor",
    "replace_component",
    "parallel_component",
    "series_component",
    "reverse_diode_polarity",
    "swap_transistor_type",
    "change_source_frequency",
    "change_dc_bias",
    "apply_load",
    "remove_load",
)

SUPPORTING_MODIFICATION_TYPES = (
    "set_component_value",
    "connect_component",
)

ALL_MODIFICATION_TYPES = ELECTRICAL_MODIFICATION_TYPES + SUPPORTING_MODIFICATION_TYPES

_DESIGNATOR = (
    r"(?:[RCLDQMUJ](?:_?[0-9]+[A-Za-z]?)|"
    r"RL|Rin|Rout|Rgen|Rload|RREF|Ri|Cin|Cout|Cbyp|Chi2?|Rf|Cf|Rs|Rd|Rg1|Rg2)"
)
_DESIGNATOR_RE = _re_compile(r"(?<![A-Za-z0-9])" + _DESIGNATOR + r"(?![A-Za-z0-9])")
_ROLE_TEXT_RE = _re_compile(
    r"\b(?:the\s+)?((?:bypass|decoupling|input|output|feedback|load|emitter|"
    r"source|base|collector|drain|gate)\s+(?:capacitor|cap|resistor|resistance|"
    r"network|diode|transistor)|load\s+resistor|bypass\s+capacitor|"
    r"capacitor|resistor|inductor|diode|transistor|load)\b"
)
_CONTEXT_METADATA_KEYS = {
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
    "confidence_profile",
}
_SIGNAL_FIELDS_FOR_STATE = (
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
    "supply_type",
    "source_resistance_ohm",
    "source_resistance",
    "source_high_impedance",
    "load_resistance_ohm",
    "load_resistance",
    "load_connected",
)
_FREQ_SCALE = {"ghz": 1e9, "mhz": 1e6, "khz": 1e3, "hz": 1.0}
_RES_SCALE = {"": 1.0, "k": 1e3, "m": 1e6, "meg": 1e6, "g": 1e9}
_TYPE_TOKENS = {
    "npn": "NPN",
    "pnp": "PNP",
    "nmos": "NMOS",
    "pmos": "PMOS",
    "n-channel": "NMOS",
    "p-channel": "PMOS",
    "n channel": "NMOS",
    "p channel": "PMOS",
}
_TRANSISTOR_TYPE_RE = _re_compile(
    r"\b(NPN|PNP|NMOS|PMOS|n[\s-]?channel|p[\s-]?channel)\b"
)
_FREQ_TOKEN_RE = _re_compile(
    r"(?<![A-Za-z0-9.])([+-]?\d+(?:[.,]\d+)?)\s*(GHz|MHz|kHz|Hz)\b"
)
_RES_TOKEN_RE = _re_compile(
    r"(?<![A-Za-z0-9.])(\d+(?:[.,]\d+)?)\s*(meg|[kKmM])?\s*(?:Ω|Ω|ohms?|ohm)\b"
)
_RES_LOAD_TOKEN_RE = _re_compile(
    r"(?<![A-Za-z0-9.])(\d+(?:[.,]\d+)?)\s*(meg|[kKmM])?\s*"
    r"(?=(?:load|resistor|y[üu]k|diren[çc])\b)"
)
_VOLTAGE_TOKEN_RE = _re_compile(
    r"(?<![A-Za-z0-9.])([+-]?\d+(?:[.,]\d+)?)\s*(mV|uV|µV|μV|kV|V)\b"
)
_STEP_MARKER_RE = _re_compile(r"^\s*(\d+)[.)]\s*$")
_STEP_TEXT_PREFIX_RE = _re_compile(r"^\s*(\d+)[.)]\s+(.*)$")


def _clean(text):
    return _re_sub(r"\s+", " ", str(text or "").strip())


def _first_designator(text):
    match = _DESIGNATOR_RE.search(str(text or ""))
    return match.group(0) if match else None


def _component_type(designator, text=""):
    prefix = str(designator or "").strip()[:1].upper()
    mapping = {
        "R": "resistor",
        "C": "capacitor",
        "L": "inductor",
        "D": "diode",
        "Q": "transistor",
        "M": "transistor",
    }
    if prefix in mapping:
        return mapping[prefix]
    folded = str(text or "").lower()
    for word, kind in (
        ("capacitor", "capacitor"),
        ("condansat", "capacitor"),
        ("kondansat", "capacitor"),
        ("resistor", "resistor"),
        ("direnç", "resistor"),
        ("direnc", "resistor"),
        ("inductor", "inductor"),
        ("bobin", "inductor"),
        ("diode", "diode"),
        ("diyot", "diode"),
        ("transistor", "transistor"),
        ("transistör", "transistor"),
        ("load", "load"),
        ("yük", "load"),
        ("yuk", "load"),
    ):
        if word in folded:
            return kind
    return None


def _normalize_value(raw, kind="R"):
    raw_text = str(raw or "").strip()
    if not raw_text:
        return None
    try:
        value = value_evidence.normalize_value(raw_text, kind)
    except (TypeError, ValueError):
        value = None
    if value:
        return value
    designator = "R1" if kind == "R" else ("C1" if kind == "C" else "L1")
    try:
        return dc._normalize_component_change_value(raw_text, designator)
    except (TypeError, ValueError):
        return raw_text.replace(" ", "")


def _resistance_info(text):
    raw = str(text or "")
    match = _RES_TOKEN_RE.search(raw)
    if not match:
        load_match = _RES_LOAD_TOKEN_RE.search(raw)
        if load_match and _re_search(r"\b(?:load|resistor|y[üu]k|diren[çc])\b", raw):
            match = load_match
    if not match:
        return None
    number = float(match.group(1).replace(",", "."))
    prefix = (match.group(2) or "").lower()
    numeric = round(number * _RES_SCALE.get(prefix, 1.0), 6)
    raw_token = (match.group(1) + (match.group(2) or "")).replace(",", ".")
    canonical = _normalize_value(raw_token, "R") or raw_token
    return {
        "value": canonical,
        "numeric": numeric,
        "raw": match.group(0).strip(),
    }


def _frequency_tokens(text):
    tokens = []
    for match in _FREQ_TOKEN_RE.finditer(str(text or "")):
        value = float(match.group(1).replace(",", ".")) * _FREQ_SCALE[
            match.group(2).lower()
        ]
        tokens.append(
            {
                "value": round(value, 6),
                "raw": match.group(0),
                "start": match.start(),
                "end": match.end(),
            }
        )
    return tokens


def _voltage_tokens(text):
    tokens = []
    scale = {"mv": 1e-3, "uv": 1e-6, "µv": 1e-6, "μv": 1e-6, "kv": 1e3, "v": 1.0}
    for match in _VOLTAGE_TOKEN_RE.finditer(str(text or "")):
        value = float(match.group(1).replace(",", ".")) * scale.get(
            match.group(2).lower(), 1.0
        )
        tokens.append({"value": round(value, 6), "raw": match.group(0)})
    return tokens


def _factor_from_text(text):
    raw = str(text or "")
    if _re_search(r"\b(?:double|twice|two\s+times|iki\s+kat\w*|2\s+kat\w*)\b", raw):
        return 2.0, "multiply"
    if _re_search(r"\b(?:halve|half|halfway|yar[ıi]ya|yar[ıi]s[ıi]|0\.5\s+times)\b", raw):
        return 0.5, "multiply"
    word_map = {
        "one": 1.0,
        "two": 2.0,
        "three": 3.0,
        "four": 4.0,
        "five": 5.0,
        "six": 6.0,
        "seven": 7.0,
        "eight": 8.0,
        "nine": 9.0,
        "ten": 10.0,
        "bir": 1.0,
        "iki": 2.0,
        "üç": 3.0,
        "uc": 3.0,
        "dört": 4.0,
        "dort": 4.0,
        "beş": 5.0,
        "bes": 5.0,
        "on": 10.0,
    }
    factor_words = {
        "one": 1.0, "two": 2.0, "three": 3.0, "four": 4.0, "five": 5.0,
        "six": 6.0, "seven": 7.0, "eight": 8.0, "nine": 9.0, "ten": 10.0,
        "half": 0.5, "bir": 1.0, "iki": 2.0, "üç": 3.0, "uc": 3.0,
        "dört": 4.0, "dort": 4.0, "beş": 5.0, "bes": 5.0, "altı": 6.0,
        "alti": 6.0, "yedi": 7.0, "sekiz": 8.0, "dokuz": 9.0, "on": 10.0,
        "yarı": 0.5, "yari": 0.5,
    }
    match = _re_search(
        r"\b(?:by\s+a\s+factor\s+of|factor\s+of)\s+"
        r"(?P<factor>\d+(?:[.,]\d+)?|one|two|three|four|five|six|seven|eight|"
        r"nine|ten|half|bir|iki|[üu][çc]|d[oö]rt|be[şs]|alt[ıi]|yedi|sekiz|"
        r"dokuz|on|yar[ıi])\b",
        raw,
    )
    if match:
        token = match.group("factor").lower()
        if token in factor_words:
            return factor_words[token], "multiply"
        return float(token.replace(",", ".")), "multiply"
    match = _re_search(
        r"\b(\d+(?:[.,]\d+)?)\s*(?:times|kat\w*)\b", raw
    )
    if match:
        return float(match.group(1).replace(",", ".")), "multiply"
    for word, value in word_map.items():
        if _re_search(
            r"\b" + re.escape(word) + r"\s*(?:times|kat\w*)\b", raw
        ):
            return value, "multiply"
    pct = _re_search(r"(?:%\s*(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)\s*%|y[üu]zde\s+(\d+))", raw)
    if pct:
        return float(next(group for group in pct.groups() if group).replace(",", ".")), "percent"
    return None, None


def _action_evidence_fields(
    action,
    *,
    page,
    figure_ref,
    evidence_type="electrical_modification",
    confidence=None,
    ambiguity=None,
    requires=False,
):
    resolved = bool(action.get("resolved", True))
    if confidence is None:
        confidence = 0.94 if resolved else 0.55
    if ambiguity is None and not resolved:
        ambiguity = action.get("ambiguity_reason") or "unresolved_modification_fields"
    evidence = dc.make_evidence(
        page,
        action.get("source_text") or "",
        figure_ref,
        evidence_type,
        confidence,
        ambiguity,
        requires,
    )
    profile = dc.make_confidence_profile(
        explicit=0.94 if resolved else None,
        derived=None,
        ambiguous=0.55 if (not resolved or requires) else None,
        conflicting=None,
        overall=evidence["confidence"],
        method="electrical_modification",
    )
    action.update(
        {
            "source_page": page,
            "source_text": action.get("source_text") or "",
            "figure_ref": figure_ref,
            "evidence_type": evidence["evidence_type"],
            "confidence": evidence["confidence"],
            "confidence_profile": profile,
            "ambiguity_reason": evidence["ambiguity_reason"],
            "requires_instructor_confirmation": evidence[
                "requires_instructor_confirmation"
            ],
            "evidence": [evidence],
        }
    )
    dc.ensure_evidence_fields(action, [evidence])
    return action


def _base_action(action_type, text, **fields):
    action = {
        "action_type": action_type,
        "kind": None,
        "physical": False,
        "value_kind": None,
        "component": None,
        "role": None,
        "component_type": None,
        "value": None,
        "raw_value": None,
        "resolved": True,
        "ambiguity_reason": None,
        "requires_instructor_confirmation": False,
        "source_text": _clean(text),
    }
    action.update(fields)
    if action.get("component") and not action.get("component_type"):
        action["component_type"] = _component_type(
            action.get("component"), action.get("source_text") or text
        )
    if action.get("physical") and action.get("kind") is None:
        action["kind"] = "physical"
    elif action_type in ("change_source_frequency", "change_dc_bias"):
        action["kind"] = "source_parameter"
        action["value_kind"] = "source_parameter"
    elif action_type == "set_component_value":
        action["kind"] = "numeric_value"
        action["value_kind"] = "numeric"
    elif action_type in ("apply_load", "remove_load"):
        action["kind"] = "load"
    elif action_type == "replace_component":
        action["kind"] = "physical_replacement"
        action["physical"] = True
        action["value_kind"] = "component_value"
    elif action.get("kind") is None:
        action["kind"] = "physical"
    return action


def _role_component(text, component_names):
    role_match = _ROLE_TEXT_RE.search(str(text or ""))
    if not role_match:
        return None, None
    role = role_match.group(1).strip()
    names = [str(name) for name in (component_names or []) if str(name).strip()]
    mapped = dc._role_to_component(role, names)
    if mapped:
        return mapped, role
    direct = _first_designator(str(text or ""))
    return direct, role


def _load_target_node(text):
    raw = str(text or "")
    match = _re_search(
        r"\b(?:across|to|at|into|between)\s+(?:the\s+)?"
        r"(?P<node>Vout|Vin|output|input|[A-Za-z][A-Za-z0-9_]{0,12})\b",
        raw,
    )
    if match:
        node = match.group("node")
        if node.lower() in {"a", "an", "the"}:
            return None
        return node
    return None


def _classify_single_action(text, *, component_names=None):
    sentence = _clean(text)
    if not sentence:
        return []
    names = [str(n) for n in (component_names or []) if str(n).strip()]
    actions = []
    consumed_parallel = False
    consumed_short = False

    def add(action_type, **fields):
        actions.append(_base_action(action_type, sentence, **fields))

    # ---- Loads: remove / disconnect load (before generic remove/disconnect) ----
    if _re_search(
        r"\b(?:remove|delete|omit|take\s+out)\s+(?:the\s+)?load(?:\s+resistor)?\b",
        sentence,
    ) or _re_search(
        r"\b(?:y[üu]k(?:ü|u)?\s+(?:kald[ıi]r|ç[ıi]kar|iptal\s+et)|"
        r"y[üu]k\s+direnc\w*\s+(?:kald[ıi]r|ç[ıi]kar))",
        sentence,
    ):
        add(
            "remove_load",
            physical=True,
            kind="load",
            verb="remove",
            load_state="removed",
            resolved=True,
        )
        return actions
    if _re_search(
        r"\bdisconnect\s+(?:the\s+)?load(?:\s+resistor)?\b",
        sentence,
    ) or _re_search(
        r"\b(?:y[üu]k(?:ü|u)?|y[üu]k\s+direnc\w*)\s*(?:'?[iıuü])?\s*"
        r"(?:ay[ıi]r|ba[ğg]lant[ıi]s[ıi]n[ıi]\s+kes|devre\s+d[ıi][şs][ıi]\s+b[ıi]rak)",
        sentence,
    ):
        add(
            "remove_load",
            physical=True,
            kind="load",
            verb="disconnect",
            legacy_action="disconnect_load",
            load_state="disconnected",
            resolved=True,
        )
        return actions

    # ---- Short circuit / wire across / replace with wire ----
    short_component = None
    short_phrase = False
    for pattern in (
        r"\bshort(?:\s+circuit)?\s+(?:the\s+)?(" + _DESIGNATOR + r")\b",
        r"\bshorting\s+(?:the\s+)?(" + _DESIGNATOR + r")\b",
        r"\b(?:replace|change)\s+(?:the\s+)?(" + _DESIGNATOR
        + r")\s+with\s+(?:a\s+)?(?:wire|short|jumper|short\s+circuit)\b",
        r"\b(?:place|put|add|connect|wire|attach)\s+(?:a\s+)?"
        r"(?:wire|jumper|short)\s+(?:across|between)\s+(?:the\s+)?("
        + _DESIGNATOR + r")\b",
        r"\bwire\s+(?:across|over)\s+(?:the\s+)?(" + _DESIGNATOR + r")\b",
        r"(?<![A-Za-z0-9])(" + _DESIGNATOR + r")"
        r"(?:'?y?[iıuü]|’?y?[ıiuü])?\s+k[ıi]sa\s+devre\s*"
        r"(?:yap\w*|et\w*|ba[ğg]la\w*)?",
        r"\bk[ıi]sa\s+devre\s*(?:yap\w*|et\w*)?\s*(?:the\s+)?("
        + _DESIGNATOR + r")\b",
    ):
        match = _re_search(pattern, sentence)
        if match:
            short_component = match.group(1)
            short_phrase = True
            break
    if short_phrase and not _re_search(
        r"\b(?:do\s+not|don't|never|must\s+not|should\s+not|avoid)\b",
        sentence,
    ):
        add(
            "short_component",
            physical=True,
            component=short_component,
            component_type=_component_type(short_component, sentence),
            kind="topology",
            value_kind="topology",
            value=None,
            short_circuit=True,
            topology_effect="short",
            equivalent_value_is_numeric=False,
            resolved=bool(short_component),
            ambiguity_reason=None if short_component else "component_not_identified",
        )
        consumed_short = True

    # ---- Bypass capacitor ----
    bypass_comp = None
    bypass_role = None
    if not consumed_short and not _re_search(
        r"\b(?:remove|delete|omit)\s+(?:the\s+)?bypass\s+capacitor\b",
        sentence,
    ):
        bypass_match = _re_search(
            r"\bbypass\s+(?:the\s+)?(?:bypass\s+)?(?:capacitor\s+)?("
            + _DESIGNATOR + r")\b",
            sentence,
        )
        if bypass_match:
            bypass_comp = bypass_match.group(1)
        elif _re_search(
            r"(?:^|\b(?:then|and|please)\s+)bypass\s+(?:the\s+)?"
            r"(?:bypass\s+)?capacitor\b",
            sentence,
        ):
            bypass_role = "bypass capacitor"
            bypass_comp, _ = _role_component(sentence, names)
        elif _re_search(r"\bbypass\s+(?:the\s+)?bypass\s+capacitor\b", sentence):
            bypass_role = "bypass capacitor"
            bypass_comp, _ = _role_component(sentence, names)
        else:
            tr_bypass = _re_search(
                r"(" + _DESIGNATOR + r")(?:'?y?[iıuü]|’?y?[ıiuü])?\s+"
                r"(?:bypass\s+(?:et|yap)|k[öo]pr[üu]le)\w*",
                sentence,
            )
            if not tr_bypass:
                tr_bypass = _re_search(
                    r"\b(?:bypass\s+(?:et|yap)|k[öo]pr[üu]le)\w*\s+("
                    + _DESIGNATOR + r")\b",
                    sentence,
                )
            if tr_bypass:
                bypass_comp = tr_bypass.group(1)
        if bypass_comp or bypass_role:
            add(
                "bypass_capacitor",
                physical=True,
                component=bypass_comp,
                role=bypass_role,
                component_type="capacitor",
                kind="topology",
                value_kind="topology",
                value=None,
                bypassed=True,
                topology_effect="bypass_capacitor",
                equivalent_value_is_numeric=False,
                resolved=bool(bypass_comp),
                ambiguity_reason=None
                if bypass_comp
                else "component_role_unresolved",
            )
            consumed_parallel = True

    # ---- Parallel / series component attachment ----
    if not consumed_short and not consumed_parallel:
        mode = None
        added_des = None
        target_des = None
        added_role = None
        target_role = None
        added_info = None
        en_match = _re_search(
            r"\b(?:place|put|connect|add|insert|attach|mount|wire)\s+"
            r"(?P<added>[^;\n]{0,60}?)\s+(?:in\s+(?P<mode>parallel|series)\s+with|"
            r"across)\s+(?:the\s+)?(?P<target>" + _DESIGNATOR
            + r"|load(?:\s+resistor)?|circuit\s+output|output|input)\b",
            sentence,
        )
        if en_match:
            mode = "parallel" if (
                en_match.group("mode") and en_match.group("mode").lower() == "parallel"
            ) or "across" in en_match.group(0).lower() else "series"
            added_text = en_match.group("added").strip()
            added_des = _first_designator(added_text)
            added_info = _resistance_info(added_text)
            if not added_des and _re_search(
                r"\b(?:capacitor|resistor|inductor|diode|transistor)\b",
                added_text,
            ):
                added_role = added_text
            target_text = en_match.group("target").strip()
            target_des = _first_designator(target_text)
            if not target_des and _re_search(r"\bload\b", target_text):
                target_role = "load"
                target_des, _ = _role_component(sentence, names)
        if not mode:
            tr_match = _re_search(
                r"(?P<new>" + _DESIGNATOR + r")(?:'?y?[iıuü])?\s+"
                r"(?P<target>" + _DESIGNATOR + r")(?:'?[eae])?\s+"
                r"(?P<mode>paralel|seri)\s+(?:olarak\s+)?"
                r"(?:ba[ğg]la\w*|ekle\w*|yerle[şs]tir\w*)",
                sentence,
            )
            if tr_match:
                mode = "parallel" if tr_match.group("mode").lower() == "paralel" else "series"
                added_des = tr_match.group("new")
                target_des = tr_match.group("target")
            if not mode:
                tr_alt = _re_search(
                    r"(?P<target>" + _DESIGNATOR + r")(?:'?[eae])?\s+"
                    r"(?P<mode>paralel|seri)\s+"
                    r"(?P<val>[^;\n]{0,40}?)\s*(?:diren[çc]|kondansat[oö]r)?\s*"
                    r"(?:ba[ğg]la\w*|ekle\w*)",
                    sentence,
                )
                if tr_alt:
                    mode = "parallel" if tr_alt.group("mode").lower() == "paralel" else "series"
                    target_des = tr_alt.group("target")
                    added_text = tr_alt.group("val").strip()
                    added_des = _first_designator(added_text)
                    added_info = _resistance_info(added_text)
        if mode:
            valid = bool(added_des or added_role or added_info) and bool(
                target_des or target_role
            )
            add(
                "parallel_component" if mode == "parallel" else "series_component",
                physical=True,
                kind="topology",
                value_kind="topology",
                component=added_des,
                role=added_role,
                component_type=_component_type(
                    added_des, added_role or sentence
                ),
                value=added_info["value"] if added_info else None,
                raw_value=added_info["raw"] if added_info else None,
                with_component=target_des,
                with_role=target_role,
                target_component=target_des or target_role,
                topology_effect=mode,
                attached_value=added_info["numeric"] if added_info else None,
                resolved=valid,
                ambiguity_reason=None
                if valid
                else "parallel_or_series_target_unresolved",
            )
            consumed_parallel = True

    # ---- Reverse diode polarity ----
    diode_comp = None
    diode_role = None
    if _re_search(
        r"\b(?:reverse|flip|invert)\s+(?:the\s+)?(?:polarity\s+of\s+)?"
        r"(?:the\s+)?(?:diode\s+)?(" + _DESIGNATOR + r")\b",
        sentence,
    ):
        match = _re_search(
            r"\b(?:reverse|flip|invert)\s+(?:the\s+)?(?:polarity\s+of\s+)?"
            r"(?:the\s+)?(?:diode\s+)?(" + _DESIGNATOR + r")\b",
            sentence,
        )
        candidate = match.group(1) if match else None
        if candidate and (_component_type(candidate, sentence) == "diode" or candidate.upper().startswith("D")):
            diode_comp = candidate
        else:
            diode_role = "diode"
    if not diode_comp and _re_search(
        r"\b(?:reverse|flip|invert)\s+(?:the\s+)?(?:polarity\s+of\s+)?"
        r"(?:the\s+)?diode\b",
        sentence,
    ):
        diode_comp, _ = _role_component(sentence, names)
        diode_role = "diode"
    tr_reverse = _re_search(
        r"(" + _DESIGNATOR + r")(?:'?y?[iıuü]n?)?\s*"
        r"(?:polaritesini\s+ters\s+[çc]evir\w*|ters\s+[çc]evir\w*|"
        r"polaritesini\s+de[ğg]i[şs]tir\w*)",
        sentence,
    )
    if tr_reverse:
        diode_comp = tr_reverse.group(1)
    if diode_comp or diode_role:
        add(
            "reverse_diode_polarity",
            physical=True,
            component=diode_comp,
            role=diode_role,
            component_type="diode",
            kind="device",
            value_kind="device_polarity",
            polarity="reversed",
            topology_effect="reversed_polarity",
            resolved=bool(diode_comp),
            ambiguity_reason=None if diode_comp else "component_role_unresolved",
        )

    # ---- Swap transistor type ----
    swap_match = None
    swap_from = None
    swap_to = None
    swap_comp = None
    swap_role = None
    type_patterns = (
        r"\b(?:swap|change|replace|convert)\s+(?:the\s+)?(?:transistor\s+)?"
        r"(" + _DESIGNATOR + r"|transistor)\b[^.;]{0,55}?\b"
        r"(?:(?P<from>NPN|PNP|NMOS|PMOS|n[\s-]?channel|p[\s-]?channel)\s+)?"
        r"(?:to|with|for)\s+(?:a\s+|an\s+)?"
        r"(?P<to>NPN|PNP|NMOS|PMOS|n[\s-]?channel|p[\s-]?channel)\b",
        r"\b(?:swap|change|replace|convert)\s+(?:the\s+)?(?:transistor\s+)?"
        r"(" + _DESIGNATOR + r"|transistor)\s+from\s+"
        r"(?P<from>NPN|PNP|NMOS|PMOS|n[\s-]?channel|p[\s-]?channel)\s+"
        r"(?:to|with)\s+(?P<to>NPN|PNP|NMOS|PMOS|n[\s-]?channel|p[\s-]?channel)\b",
        r"(" + _DESIGNATOR + r")(?:'?y?[iıuü])?\s*(?:transist[oö]r[uü]n[üu]?)?\s*"
        r"(?:(?P<from>NPN|PNP|NMOS|PMOS))(?:\s*(?:'?[dt][eae]n|'?den|'?dan|'?ten|'?tan)\s*)?"
        r"(?P<to>NPN|PNP|NMOS|PMOS)(?:\s*(?:'?y?[eae]|'?[eae])?\s*(?:ile\s+)?)?\s*"
        r"(?:de[ğg]i[şs]tir\w*|yap\w*|[çc]evir\w*)",
    )
    for pattern in type_patterns:
        match = _re_search(pattern, sentence)
        if match:
            swap_match = match
            groups = match.groupdict()
            swap_from = groups.get("from")
            swap_to = groups.get("to")
            comp_group = match.group(1)
            if comp_group and comp_group.lower() == "transistor":
                swap_comp, _ = _role_component(sentence, names)
                swap_role = "transistor"
            elif comp_group:
                swap_comp = comp_group
            break
    if not swap_match:
        # "Q1 transistörünü PNP ile değiştirin."
        tr_swap = _re_search(
            r"(" + _DESIGNATOR + r")\s*(?:transist[oö]r[uü]n[üu]?)?\s*"
            r"(?:'?y?[iıuü])?\s*(NPN|PNP|NMOS|PMOS)\s*(?:'?[iıuü])?\s*"
            r"(?:ile\s+)?(?:de[ğg]i[şs]tir\w*|yap\w*|[çc]evir\w*)",
            sentence,
        )
        if tr_swap:
            swap_match = tr_swap
            swap_comp = tr_swap.group(1)
            swap_to = tr_swap.group(2)
    if swap_match and swap_to:
        def norm_type(token):
            if not token:
                return None
            return _TYPE_TOKENS.get(
                _re_sub(r"\s+", " ", token.strip().lower()), token.strip().upper()
            )
        norm_from = norm_type(swap_from)
        norm_to = norm_type(swap_to)
        comp_is_transistor = bool(
            swap_comp and (
                swap_comp.upper().startswith("Q")
                or _component_type(swap_comp, sentence) == "transistor"
            )
        ) or bool(swap_role)
        if comp_is_transistor and norm_to:
            add(
                "swap_transistor_type",
                physical=True,
                component=swap_comp,
                role=swap_role,
                component_type="transistor",
                kind="device",
                value_kind="device_type",
                from_type=norm_from,
                to_type=norm_to,
                value=norm_to,
                topology_effect="transistor_type_swap",
                resolved=bool(swap_comp and norm_to),
                ambiguity_reason=None
                if swap_comp
                else "component_role_unresolved",
            )

    # ---- Change source frequency ----
    if _re_search(r"\b(?:frequency|frekans\w*)\b", sentence) and not _re_search(
        r"\b(?:cutoff|corner|bandwidth|frequency\s+response|frequency\s+sweep|"
        r"kesim|bant)\b",
        sentence,
    ) and not _re_search(
        r"\b(?:restore|reset|return\s+to|original|initial|default|"
        r"orijinal|ba[şs]lang[ıi][çc]|eski)\b",
        sentence,
    ):
        f_tokens = _frequency_tokens(sentence)
        change_verb = _re_search(
            r"\b(?:change|set|adjust|tune|switch|increase|decrease|reduce|"
            r"raise|lower|double|halve|vary|sweep|take|move|convert|"
            r"de[ğg]i[şs]tir|ayarla|art[ıi]r|azalt|d[uü][şs][uü]r|[çc][ıi]kar|"
            r"indir|iki\s+kat|yar[ıi]ya|yap)\w*\b",
            sentence,
        )
        measure_only = _re_search(
            r"^\s*(?:measure|record|plot|observe|calculate|compare|discuss|"
            r"explain|design|[öo]l[çc]|kaydet|[çc]iz|hesapla|kar[şs][ıi]la[şs]t[ıi]r|"
            r"tart[ıi][şs])\b",
            sentence,
        ) and not change_verb
        if change_verb and not measure_only:
            op_info = _parse_parameter_change(
                sentence,
                tokens=f_tokens,
                value_kind="frequency",
                keyword_regex=r"\b(?:frequency|frekans\w*)\b",
            )
            if op_info is not None:
                op_info.pop("keyword_regex", None)
                add(
                    "change_source_frequency",
                    physical=False,
                    parameter="frequency_hz",
                    kind="source_parameter",
                    value_kind="source_parameter",
                    value=op_info.get("frequency_hz"),
                    frequency_hz=op_info.get("frequency_hz"),
                    raw_value=op_info.get("raw_value"),
                    resolved=op_info.get("resolved", True),
                    ambiguity_reason=op_info.get("ambiguity_reason"),
                    requires_instructor_confirmation=bool(
                        op_info.get("requires_instructor_confirmation", False)
                    ),
                    **{
                        key: value
                        for key, value in op_info.items()
                        if key
                        not in {
                            "frequency_hz",
                            "raw_value",
                            "resolved",
                            "ambiguity_reason",
                            "requires_instructor_confirmation",
                        }
                    },
                )

    # ---- Change DC bias / supplies ----
    bias_handled = False
    pos_supply_match = _re_search(
        r"\b(?:vcc|vdd|vpos|positive\s+supply|positive\s+rail)\b[^.;]{0,25}?"
        r"(?:to|at|=|:)?\s*[+-]?\d+(?:[.,]\d+)?\s*(?:mV|uV|µV|μV|kV|V)\b",
        sentence,
    )
    neg_supply_match = _re_search(
        r"\b(?:vee|vss|vneg|negative\s+supply|negative\s+rail)\b[^.;]{0,25}?"
        r"(?:to|at|=|:)?\s*[+-]?\d+(?:[.,]\d+)?\s*(?:mV|uV|µV|μV|kV|V)\b",
        sentence,
    )
    if pos_supply_match and neg_supply_match:
        pos_tokens = _voltage_tokens(pos_supply_match.group(0))
        neg_tokens = _voltage_tokens(neg_supply_match.group(0))
        if pos_tokens and neg_tokens:
            for target, match, tokens in (
                ("positive_supply_v", pos_supply_match, pos_tokens),
                ("negative_supply_v", neg_supply_match, neg_tokens),
            ):
                value = tokens[-1]["value"]
                add(
                    "change_dc_bias",
                    physical=False,
                    parameter=target,
                    bias_quantity=target,
                    operation="set",
                    kind="source_parameter",
                    value_kind="source_parameter",
                    value=value,
                    voltage_v=value,
                    raw_value=match.group(0),
                    resolved=True,
                )
            bias_handled = True
    bias_target = None
    if _re_search(
        r"\b(?:dc\s+offset|offset(?:\s+voltage)?|dc\s+bias|bias\s+voltage|"
        r"dc\s+level|dc\s+seviye\w*|dc\s+ofset\w*|ofset\w*|"
        r"dc\s+ön\s+gerilim\w*|kutuplama\s+gerilim\w*)\b",
        sentence,
    ):
        bias_target = "dc_offset_v"
    elif _re_search(
        r"\b(?:vcc|vdd|vpos|positive\s+supply|positive\s+rail|"
        r"pozitif\s+besleme|art[ıi]\s+besleme)\b", sentence
    ):
        bias_target = "positive_supply_v"
    elif _re_search(
        r"\b(?:vee|vss|vneg|negative\s+supply|negative\s+rail|"
        r"negatif\s+besleme|eksi\s+besleme)\b", sentence
    ):
        bias_target = "negative_supply_v"
    if bias_target and not bias_handled:
        v_tokens = _voltage_tokens(sentence)
        bias_verbs = _re_search(
            r"\b(?:change|set|adjust|increase|decrease|reduce|raise|lower|"
            r"drop|double|halve|de[ğg]i[şs]tir|ayarla|art[ıi]r|azalt|"
            r"d[uü][şs][uü]r|yap)\w*\b",
            sentence,
        )
        if bias_verbs and v_tokens:
            op_info = _parse_parameter_change(
                sentence,
                tokens=v_tokens,
                value_kind="voltage",
                keyword_regex=r"\b(?:dc\s+offset|offset|dc\s+bias|bias|"
                r"vcc|vdd|vee|vss|supply|ofset|besleme|ön\s+gerilim)\b",
            )
            if op_info is not None:
                op_info.pop("keyword_regex", None)
                to_value = op_info.get("to")
                if to_value is None:
                    to_value = op_info.get("voltage_v")
                add(
                    "change_dc_bias",
                    physical=False,
                    parameter=bias_target,
                    bias_quantity=(
                        "dc_bias" if bias_target == "dc_offset_v" else bias_target
                    ),
                    kind="source_parameter",
                    value_kind="source_parameter",
                    value=to_value,
                    raw_value=op_info.get("raw_value"),
                    resolved=op_info.get("resolved", to_value is not None),
                    ambiguity_reason=op_info.get("ambiguity_reason"),
                    requires_instructor_confirmation=bool(
                        op_info.get("requires_instructor_confirmation", False)
                    ),
                    **{
                        key: value
                        for key, value in op_info.items()
                        if key
                        not in {
                            "voltage_v",
                            "raw_value",
                            "resolved",
                            "ambiguity_reason",
                            "requires_instructor_confirmation",
                            "to",
                        }
                    },
                )

    # ---- Replace / set component value ----
    changes = dc.parse_component_changes(sentence)
    if changes:
        short_swap_already = any(
            action.get("action_type") == "short_component" for action in actions
        )
        swap_already = any(
            action.get("action_type") == "swap_transistor_type" for action in actions
        )
        for change in changes:
            component = change.get("component")
            if not component:
                continue
            if short_swap_already and component == short_component:
                continue
            if swap_already and component == swap_comp:
                continue
            matched = str(change.get("matched_text") or sentence)
            physical_replace = bool(
                _re_search(
                    r"(?:\b(?:replac(?:e|es|ed|ing)|chang(?:e|es|ed|ing)|"
                    r"swap(?:s|ped|ping)?|convert(?:s|ed|ing)?|"
                    r"updat(?:e|es|ed|ing)|de[ğg]i[şs]tir\w*|yap\w*|"
                    r"d[öo]n[üu][şs]t[üu]r\w*)\b|\byerine\b)",
                    sentence,
                )
            ) and not _re_search(
                r"\b(?:set|assign|program|capacitance|de[ğg]eri\w*)\b",
                sentence,
            )
            action_type = "replace_component" if physical_replace else "set_component_value"
            old_value = change.get("old_value")
            old_canonical = _normalize_value(old_value, _component_type(component, sentence) or "R") if old_value else None
            add(
                action_type,
                physical=physical_replace,
                component=component,
                component_type=_component_type(component, sentence),
                kind="physical_replacement" if physical_replace else "numeric_value",
                value_kind="component_value" if physical_replace else "numeric",
                value=change.get("value"),
                raw_value=change.get("raw_value"),
                from_value=old_canonical,
                to_value=change.get("value"),
                matched_text=matched,
                topology_effect="replace" if physical_replace else "value_change",
                short_circuit=False,
                equivalent_value_is_numeric=False,
                resolved=bool(change.get("value")),
            )
    elif _re_search(
        r"\b(?:replace|change|swap|update|de[ğg]i[şs]tir|ayarla)\b", sentence
    ) and any(
        action.get("action_type")
        in (
            "short_component",
            "swap_transistor_type",
            "parallel_component",
            "series_component",
            "bypass_capacitor",
        )
        for action in actions
    ) is False:
        # Recognise unresolved replacement (e.g. prelab value / suitable part)
        # so the sequence engine abstains instead of inventing a value.
        comp = _first_designator(sentence)
        role = None
        if not comp:
            comp, role = _role_component(sentence, names)
        has_dependency = bool(
            _re_search(
                r"\b(?:prelab|calculated|computed|determined|suitable|"
                r"appropriate|value\s+from|ön\s+haz[ıi]rl[ıi]k|hesaplanan)\b",
                sentence,
            )
        )
        explicit_value = bool(
            _re_search(
                r"\b(?:replace|change|swap)\s+(?:the\s+)?\w+\s+(?:with|to)\s+"
                r"(?:a\s+|an\s+)?\d",
                sentence,
            )
        )
        if (comp or role) and not explicit_value and not any(
            action.get("action_type") == "replace_component"
            for action in actions
        ):
            add(
                "replace_component",
                physical=True,
                component=comp,
                role=role,
                component_type=_component_type(comp, role or sentence),
                kind="physical_replacement",
                value_kind="component_value",
                value=None,
                resolved=False,
                ambiguity_reason=(
                    "prelab_value_dependency"
                    if has_dependency
                    else "replacement_value_not_explicit"
                ),
                requires_instructor_confirmation=True,
            )

    # ---- Apply load ----
    if not consumed_parallel and not any(
        action.get("action_type") == "remove_load" for action in actions
    ):
        load_match = _re_search(
            r"\b(?:apply|connect|attach|add|place|insert|use|mount|put)\s+"
            r"(?:a\s+|an\s+)?(?P<rest>[^.;]{0,70}?\bload(?:\s+resistor)?\b[^.;]{0,40})",
            sentence,
        ) or _re_search(
            r"\b(?P<trverb>y[üu]k\s+(?:uygula|ba[ğg]la|ekle)\w*|"
            r"(?:[çc][ıi]k[ıi][şs]a\s+)?y[üu]k\s+direnci\s+(?:ba[ğg]la|ekle)\w*)",
            sentence,
        )
        if load_match and not _re_search(
            r"\b(?:without|no|not|do\s+not|never)\s+(?:a\s+|an\s+|the\s+)?load\b",
            sentence,
        ):
            info = _resistance_info(sentence)
            node = _load_target_node(sentence)
            add(
                "apply_load",
                physical=True,
                kind="load",
                value_kind="load_resistance",
                value=info["value"] if info else None,
                raw_value=info["raw"] if info else None,
                load_resistance_ohm=info["numeric"] if info else None,
                load_node=node,
                load_state="applied",
                topology_effect="apply_load",
                resolved=True,
                ambiguity_reason=None
                if info
                else "load_value_not_explicit",
                requires_instructor_confirmation=not bool(info),
            )

    # ---- Remove component / disconnect (non-load) ----
    remove_match = _re_search(
        r"\b(?:remove|delete|omit|take\s+out|unmount|desolder)\s+"
        r"(?:the\s+)?(?P<obj>[^.;]{1,45})",
        sentence,
    )
    if remove_match and not _re_search(
        r"\bdisconnect\s+(?:the\s+)?load\b", sentence
    ):
        obj_text = remove_match.group("obj")
        if not _re_search(r"\bload\b", obj_text):
            comp = _first_designator(obj_text)
            role = None
            if not comp:
                comp, role = _role_component(obj_text, names)
            if comp or role:
                if not any(
                    action.get("action_type") == "bypass_capacitor"
                    and (action.get("component") == comp or not comp)
                    for action in actions
                ):
                    add(
                        "remove_component",
                        physical=True,
                        component=comp,
                        role=role,
                        component_type=_component_type(comp, role or obj_text),
                        kind="physical",
                        topology_effect="remove",
                        resolved=bool(comp),
                        ambiguity_reason=None
                        if comp
                        else "component_role_unresolved",
                    )
    tr_remove = _re_search(
        r"(" + _DESIGNATOR + r"|kondansat[oö]r\w*|diren[çc]\w*|bobin\w*)"
        r"(?:'?y?[iıuü])?\s+(?:kald[ıi]r|ç[ıi]kar|iptal\s+et)\w*",
        sentence,
    )
    if tr_remove and not any(
        action.get("action_type") == "remove_component" for action in actions
    ):
        token = tr_remove.group(1)
        comp = token if _DESIGNATOR_RE.fullmatch(token) else None
        role = None
        if not comp:
            comp, role = _role_component(sentence, names)
        if comp or role:
            if not any(
                action.get("action_type") == "remove_load" for action in actions
            ):
                add(
                    "remove_component",
                    physical=True,
                    component=comp,
                    role=role,
                    component_type=_component_type(comp, role or sentence),
                    kind="physical",
                    topology_effect="remove",
                    resolved=bool(comp),
                    ambiguity_reason=None if comp else "component_role_unresolved",
                )

    disconnect_match = _re_search(
        r"\b(?:disconnect|detach|isolate|open(?:\s+circuit)?)\s+"
        r"(?:the\s+)?(?P<obj>" + _DESIGNATOR + r"|[^.;]{1,40})",
        sentence,
    )
    if disconnect_match and not _re_search(
        r"\bdisconnect\s+(?:the\s+)?load\b", sentence
    ):
        obj_text = disconnect_match.group("obj")
        if not _re_search(r"\bload\b", obj_text):
            comp = _first_designator(obj_text)
            role = None
            if not comp:
                comp, role = _role_component(obj_text, names)
            if comp or role:
                from_match = _re_search(
                    r"\bfrom\s+(?:the\s+)?(?P<node>[A-Za-z][A-Za-z0-9_]{0,15})\b",
                    sentence,
                )
                add(
                    "disconnect",
                    physical=True,
                    component=comp,
                    role=role,
                    component_type=_component_type(comp, role or obj_text),
                    kind="topology",
                    value_kind="topology",
                    topology_effect="disconnect",
                    disconnected_from=from_match.group("node")
                    if from_match
                    else None,
                    resolved=bool(comp),
                    ambiguity_reason=None
                    if comp
                    else "component_role_unresolved",
                )
    tr_disconnect = _re_search(
        r"(" + _DESIGNATOR + r"|kondansat[oö]r\w*|diren[çc]\w*|bobin\w*)"
        r"(?:'?y?[iıuü])?\s+(?:ay[ıi]r|ba[ğg]lant[ıi]s[ıi]n[ıi]\s+kes|"
        r"devre\s+d[ıi][şs][ıi]\s+b[ıi]rak)\w*",
        sentence,
    )
    if tr_disconnect and not any(
        action.get("action_type") in ("disconnect", "remove_load")
        for action in actions
    ):
        token = tr_disconnect.group(1)
        if _re_search(r"y[üu]k", sentence):
            add(
                "remove_load",
                physical=True,
                kind="load",
                verb="disconnect",
                legacy_action="disconnect_load",
                load_state="disconnected",
                resolved=True,
            )
        else:
            comp = token if _DESIGNATOR_RE.fullmatch(token) else None
            role = None
            if not comp:
                comp, role = _role_component(sentence, names)
            if comp or role:
                add(
                    "disconnect",
                    physical=True,
                    component=comp,
                    role=role,
                    component_type=_component_type(comp, role or sentence),
                    kind="topology",
                    value_kind="topology",
                    topology_effect="disconnect",
                    resolved=bool(comp),
                    ambiguity_reason=None if comp else "component_role_unresolved",
                )

    # ---- Generic connect component (not the construction sentence or load) ----
    if not actions or not any(
        action.get("action_type")
        in (
            "apply_load",
            "parallel_component",
            "series_component",
            "short_component",
            "bypass_capacitor",
            "connect_component",
        )
        for action in actions
    ):
        if not _re_search(r"\b(?:construct|build|connected\s+circuit|the\s+circuit)\b", sentence):
            connect_match = _re_search(
                r"\b(?:connect|attach|wire)\s+(?:the\s+)?(" + _DESIGNATOR + r")\b",
                sentence,
            ) or _re_search(
                r"(" + _DESIGNATOR + r")(?:'?y?[iıuü])?\s+(?:ba[ğg]la|ula[şs]t[ıi]r)\w*",
                sentence,
            )
            if connect_match and not _re_search(r"\bload\b", sentence):
                comp = connect_match.group(1)
                between = _re_search(
                    r"\bbetween\s+(?:the\s+)?(?P<a>[A-Za-z][A-Za-z0-9_]{0,15})\s+"
                    r"(?:and|to)\s+(?:the\s+)?(?P<b>[A-Za-z][A-Za-z0-9_]{0,15})\b",
                    sentence,
                )
                add(
                    "connect_component",
                    physical=True,
                    component=comp,
                    component_type=_component_type(comp, sentence),
                    kind="topology",
                    value_kind="topology",
                    topology_effect="connect",
                    from_node=between.group("a") if between else None,
                    to_node=between.group("b") if between else None,
                    resolved=bool(comp),
                )
    return actions


def _parse_parameter_change(text, *, tokens, value_kind, keyword_regex):
    """Parse absolute/relative source-parameter changes.

    Distinguishes increase/decrease **by** (delta/percent/factor) from
    increase/decrease **to** (absolute target) and explicit from-to ranges.
    """
    raw = _clean(text)
    token_values = [token["value"] for token in tokens]
    raw_value = tokens[0].get("raw") if tokens else None
    # Percentage takes precedence over a numeric token only when it is the
    # amount phrase in the clause.
    pct_match = _re_search(
        r"(?:%\s*(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)\s*%|y[üü]zde\s+(\d+))",
        raw,
    )
    percent = None
    if pct_match:
        percent = float(next(group for group in pct_match.groups() if group).replace(",", "."))
    factor, factor_kind = _factor_from_text(raw)
    has_from = bool(_re_search(r"\bfrom\b", raw))
    has_to = bool(_re_search(r"\bto\b", raw))
    has_by = bool(_re_search(r"\bby\b", raw))
    tr_artir = bool(_re_search(r"\b(?:art[ıi]r|y[üu]kselt|[çc][ıi]kar)\w*", raw))
    tr_azalt = bool(_re_search(r"\b(?:azalt|d[uü][şs][uü]r|indir|eksilt)\w*", raw))
    increase_verb = bool(
        _re_search(
            r"\b(?:increase|raise|double|grow|boost|up)\b", raw
        )
        or tr_artir
    )
    decrease_verb = bool(
        _re_search(
            r"\b(?:decrease|reduce|lower|drop|halve|cut|down)\b", raw
        )
        or tr_azalt
    )
    set_verb = bool(
        _re_search(
            r"\b(?:set|change|adjust|tune|switch|make|program|move|convert|"
            r"de[ğg]i[şs]tir|ayarla|yap|getir|d[öo]n[üu][şs]t[üu]r)\w*\b",
            raw,
        )
    )
    from_to = None
    if has_from and has_to and len(token_values) >= 2:
        from_to = {"from": token_values[0], "to": token_values[-1]}
    # Factor operations ("double", "by a factor of 2", "iki katına").
    if factor_kind == "multiply" and factor is not None:
        if decrease_verb and not increase_verb and factor > 1.0:
            factor = round(1.0 / factor, 9)
        return {
            "operation": "multiply",
            "factor": factor,
            "to": None,
            "delta": None,
            "from": None,
            "resolved": True,
        }
    if from_to:
        return {
            "operation": "set",
            "from": from_to["from"],
            "to": from_to["to"],
            "frequency_hz": from_to["to"] if value_kind == "frequency" else None,
            "voltage_v": from_to["to"] if value_kind == "voltage" else None,
            "raw_value": raw_value,
            "resolved": True,
        }
    # Increase / decrease with by vs to.
    if increase_verb or decrease_verb:
        direction = "increase" if increase_verb and not decrease_verb else (
            "decrease" if decrease_verb and not increase_verb else None
        )
        if direction is None:
            direction = "change"
        if has_by:
            if percent is not None:
                factor_value = (1.0 + percent / 100.0) if direction == "increase" else (1.0 - percent / 100.0)
                return {
                    "operation": "multiply",
                    "factor": round(factor_value, 9),
                    "percent": percent,
                    "direction": direction,
                    "to": None,
                    "delta": None,
                    "from": None,
                    "resolved": True,
                }
            if token_values:
                return {
                    "operation": f"{direction}_by",
                    "delta": token_values[0],
                    "delta_hz": token_values[0] if value_kind == "frequency" else None,
                    "delta_v": token_values[0] if value_kind == "voltage" else None,
                    "factor": None,
                    "to": None,
                    "from": None,
                    "raw_value": raw_value,
                    "resolved": True,
                }
            return {
                "operation": f"{direction}_by",
                "factor": None,
                "to": None,
                "delta": None,
                "resolved": False,
                "ambiguity_reason": "relative_change_amount_not_explicit",
                "requires_instructor_confirmation": True,
            }
        if has_to or token_values:
            target = token_values[-1] if token_values else None
            if target is not None:
                return {
                    "operation": f"{direction}_to" if has_to else "set",
                    "to": target,
                    "frequency_hz": target if value_kind == "frequency" else None,
                    "voltage_v": target if value_kind == "voltage" else None,
                    "raw_value": raw_value,
                    "resolved": True,
                }
        return {
            "operation": f"{direction}_to",
            "to": None,
            "resolved": False,
            "ambiguity_reason": "target_value_not_explicit",
            "requires_instructor_confirmation": True,
        }
    if percent is not None and (set_verb or has_to):
        return {
            "operation": "set",
            "factor": round(percent / 100.0, 9),
            "to": None,
            "resolved": True,
        }
    if token_values:
        # Turkish frequency value + action suffix/verb.
        target = token_values[-1]
        if tr_artir:
            operation = "increase_to"
        elif tr_azalt:
            operation = "decrease_to"
        elif set_verb or _re_search(r"(?:to|olarak|de[ğg]erini|yap)", raw):
            operation = "set"
        else:
            operation = "set"
        return {
            "operation": operation,
            "to": target,
            "frequency_hz": target if value_kind == "frequency" else None,
            "voltage_v": target if value_kind == "voltage" else None,
            "raw_value": raw_value,
            "resolved": True,
        }
    if _re_search(r"\b(?:change|set|adjust|tune|de[ğg]i[şs]tir|ayarla)\b", raw):
        return {
            "operation": "set",
            "to": None,
            "resolved": False,
            "ambiguity_reason": "target_value_not_explicit",
            "requires_instructor_confirmation": True,
        }
    return None


def classify_electrical_modification(
    text,
    *,
    page=1,
    figure_ref=None,
    component_names=None,
    include_non_operative=False,
):
    """Classify physical/electrical modification actions in instruction text.

    Returns structured actions with distinct ``action_type`` values.  Physical
    topology actions (short, bypass, remove, disconnect, parallel/series,
    polarity/transistor swaps, apply/remove load) are kept distinct from
    numeric parameter changes (set component value, source frequency, DC bias).
    """
    raw = _clean(text)
    if not raw:
        return []
    scope = scope_engine.analyze_instruction_scope(
        raw, page=page, figure_ref=figure_ref
    )
    clause_groups = []
    auto_clauses = scope.get("auto_applicable_clauses") or []
    if auto_clauses:
        for clause in auto_clauses:
            clause_groups.append(
                (
                    (clause.get("action_text") or clause.get("text") or raw).strip(),
                    clause,
                    {
                        "operative": True,
                        "auto_applicable": True,
                        "scope_kind": "operative",
                        "conditional": False,
                        "condition_text": None,
                        "condition_polarity": None,
                        "alternative": False,
                    },
                )
            )
    elif include_non_operative:
        for clause in scope.get("clauses") or []:
            clause_groups.append(
                (
                    (clause.get("action_text") or clause.get("text") or raw).strip(),
                    clause,
                    {
                        "operative": bool(clause.get("operative")),
                        "auto_applicable": bool(clause.get("auto_applicable")),
                        "scope_kind": clause.get("scope_kind"),
                        "conditional": bool(clause.get("conditional")),
                        "condition_text": clause.get("condition_text"),
                        "condition_polarity": clause.get("condition_polarity"),
                        "alternative": bool(clause.get("alternative")),
                    },
                )
            )
    else:
        # Conditional/alternative/student-selected candidates are still
        # modelled, but explicitly marked non-operative/non-auto-applicable.
        for clause in scope.get("clauses") or []:
            if clause.get("scope_kind") not in (
                "conditional",
                "alternative",
                "student_selected",
            ):
                continue
            clause_groups.append(
                (
                    (clause.get("action_text") or clause.get("text") or raw).strip(),
                    clause,
                    {
                        "operative": False,
                        "auto_applicable": False,
                        "scope_kind": clause.get("scope_kind"),
                        "conditional": bool(clause.get("conditional")),
                        "condition_text": clause.get("condition_text"),
                        "condition_polarity": clause.get("condition_polarity"),
                        "alternative": bool(clause.get("alternative")),
                        "student_selected": bool(clause.get("student_selected")),
                    },
                )
            )
    if not clause_groups and include_non_operative:
        clause_groups.append((raw, {}, {"operative": False, "auto_applicable": False, "scope_kind": scope.get("scope_kind")}))
    results = []
    for action_text, clause, meta in clause_groups:
        parsed = _classify_single_action(action_text, component_names=component_names)
        for action in parsed:
            action["scope_kind"] = meta.get("scope_kind") or "operative"
            action["operative"] = bool(meta.get("operative", True))
            action["auto_applicable"] = bool(meta.get("auto_applicable", True))
            action["conditional"] = bool(meta.get("conditional"))
            action["condition_text"] = meta.get("condition_text")
            action["condition_polarity"] = (
                meta.get("condition_polarity")
                if action["conditional"]
                else None
            )
            action["alternative"] = bool(meta.get("alternative"))
            action["student_selected"] = bool(meta.get("student_selected"))
            action["preserved_targets"] = list(scope.get("preserved_targets") or [])
            requires = bool(
                action.get("requires_instructor_confirmation")
                or not action.get("resolved", True)
                or action["conditional"]
                or action["alternative"]
                or action["student_selected"]
            )
            ambiguity = action.get("ambiguity_reason")
            if action["conditional"] and not ambiguity:
                ambiguity = "conditional_instruction"
            if action["alternative"] and not ambiguity:
                ambiguity = "alternative_configuration"
            if action["student_selected"] and not ambiguity:
                ambiguity = "student_selected_value"
            if requires:
                action["requires_instructor_confirmation"] = True
                action["ambiguity_reason"] = ambiguity or "unresolved_modification_fields"
                action["auto_applicable"] = False
                if not (
                    action["conditional"]
                    or action["alternative"]
                    or action["student_selected"]
                ):
                    action["operative"] = False
            _action_evidence_fields(
                action,
                page=page,
                figure_ref=figure_ref,
                evidence_type="electrical_modification",
                confidence=(
                    0.55
                    if not action.get("resolved", True)
                    or action["conditional"]
                    or action["alternative"]
                    or action["student_selected"]
                    else 0.94
                ),
                ambiguity=action.get("ambiguity_reason"),
                requires=requires,
            )
            results.append(action)
    return results


def parse_electrical_modifications(text, **kwargs):
    return classify_electrical_modification(text, **kwargs)


# ---------------------------------------------------------------------------
# Sequential experiment understanding
# ---------------------------------------------------------------------------

_STEP_NUMBER_PREFIX_RE = _re_compile(r"^\s*(?:step|ad[ıi]m)\s*(\d+)\s*[:.\-–—]\s*(.+)$", re.I)
_REPEAT_CUE_RE = _re_compile(
    r"\b(?:repeat|redo|re-run|rerun|do\s+again|again|tekrarla\w*|"
    r"yinele\w*|tekrar\s+et\w*)\b"
)
_REPEAT_TARGETS_RE = _re_compile(
    r"\b(?:repeat|redo|re-run|rerun)\s+(?:(?:the\s+)?(?:steps?|"
    r"measurements?|readings?|parts?|items?)\s+)?"
    r"(?P<targets>\d+(?:\s*(?:,|and|&|to|through|-|–|—|ile|kadar)\s*\d+)*)"
)
_REPEAT_TARGETS_TR_RE = _re_compile(
    r"(?P<targets>\d+(?:\s*(?:,|ve|and|ile|to|kadar|-|–|—)\s*\d+)*)"
    r"\s*\.?\s*(?:ad[ıi]mlar[ıi]?|basamaklar[ıi]?|[öo]l[çc][üu]mler?i?)\s*"
    r"(?:tekrarla\w*|yinele\w*|tekrar\s+et\w*)"
)
_REPEAT_TARGETS_TR_PREFIX_RE = _re_compile(
    r"\b(?:ad[ıi]mlar[ıi]?|basamaklar[ıi]?|[öo]l[çc][üu]mler?i?)\s+"
    r"(?P<targets>\d+(?:\s*(?:,|ve|and|ile|-|–|—)\s*\d+)*)\s*"
    r"(?:tekrarla\w*|yinele\w*|tekrar\s+et\w*)"
)
_SAME_CIRCUIT_RE = _re_compile(
    r"\b(?:same\s+circuit\s+as\s+before|same\s+circuit|use\s+the\s+same\s+"
    r"circuit|previous\s+circuit|circuit\s+from\s+(?:the\s+)?previous\s+step|"
    r"keep\s+the\s+same\s+circuit)\b|"
    r"\b(?:önceki\s+devre|ayn[ıi]\s+devre|devreyi\s+de[ğg]i[şs]tirmeden|"
    r"önceki\s+ba[ğg]lant[ıi]y[ıi]|ayn[ıi]\s+ba[ğg]lant[ıi])\b"
)
_PRELAB_VALUE_RE = _re_compile(
    r"\b(?:values?\s+(?:calculated|computed|obtained|determined|found)\s+"
    r"in\s+(?:the\s+)?prelab|prelab\s+(?:values?|calculations?|results?|"
    r"design)|calculated\s+in\s+(?:the\s+)?prelab|from\s+(?:the\s+)?prelab|"
    r"pre-?lab\s+values?)\b|"
    r"\b(?:ön\s+haz[ıi]rl[ıi]kta|prelabde|prelab'de|ön\s+çal[ıi][şs]mada)\s+"
    r"(?:hesaplanan|bulunan|elde\s+edilen)\s+(?:de[ğg]er|sonu[çc]|sonu[çc]lar|"
    r"b[üü]y[üü]kl[üü]k)\w*"
)
_FOR_EACH_RE = _re_compile(
    r"\b(?:repeat|do\s+this|redo|measure)\b[^.;]{0,50}\bfor\s+each\s+"
    r"(?P<param>resistance|resistor|value|frequency|component|load|capacitor|"
    r"voltage|r\d+)\b|"
    r"\bfor\s+each\s+(?P<param2>resistance|resistor|value|frequency|"
    r"component|load|capacitor|voltage|r\d+)\b[^.;]{0,50}\b(?:repeat|measure|"
    r"record)\b|"
    r"\bher\s+(?P<param3>diren[çc]|de[ğg]er|frekans|bile[şs]en|"
    r"kondansat[oö]r|gerilim|y[üu]k)\w*\s+(?:i[çc]in|de)\s+(?:tekrarla|"
    r"tekrarlay[ıi]n|yinele|[öo]l[çc])"
)
_KEEP_OTHERS_RE = _re_compile(
    r"\bkeeping\s+all\s+other\s+(?:parameters?|settings?|conditions?|"
    r"components?)\s+(?:constant|unchanged|fixed)\b|"
    r"\b(?:di[ğg]er\s+)?t[üu]m\s+di[ğg]er\s+(?:parametre|ayar|ko[şs]ul|"
    r"bile[şs]en)\w*\s+(?:sabit|de[ğg]i[şs]meden|ayn[ıi])\w*"
)
_RESTORE_RE = _re_compile(
    r"\b(?:restore|reset|return\s+to|set\s+back\s+to|change\s+back\s+to|"
    r"revert\s+to)\b[^.;]{0,60}\b(?:original|initial|default|starting|"
    r"previous)\b|"
    r"\b(?:restore|reset|return\s+to|set\s+back\s+to|change\s+back\s+to)\s+"
    r"(?:the\s+)?(?:original\s+)?(?:configuration|state|setup|settings?|"
    r"circuit|frequency|amplitude|level|input|load|bias|offset|voltage)\b|"
    r"\b(?:orijinal|ba[şs]lang[ıi][çc]|ilk|eski)\s*(?:ayar|durum|"
    r"yap[ıi]land[ıi]rma|frekans|devre|de[ğg]er)?\w*\s*(?:geri\s+y[üu]kle|"
    r"geri\s+d[öo]n|d[öo]n|getir|eski\s+haline)\w*|"
    r"\bfrekans[ıi]\s+(?:eski|orijinal|ba[şs]lang[ıi][çc])\s*haline\s+getir\w*"
)
_RESTORE_FREQUENCY_RE = _re_compile(
    r"\b(?:original|initial|default|starting)\s+frequency\b|"
    r"\bfrequency\s+(?:back|restored|reset)|"
    r"\b(?:orijinal|ba[şs]lang[ıi][çc]|ilk|eski)\s+frekans\w*|"
    r"\bfrekans[ıi]\s+(?:eski|orijinal|ba[şs]lang[ıi][çc])\s*haline"
)
_RESTORE_AMPLITUDE_RE = _re_compile(
    r"\b(?:original|initial|default|starting)\s+(?:amplitude|level|input)\b|"
    r"\b(?:orijinal|ba[şs]lang[ıi][çc]|ilk|eski)\s+(?:genlik|amplit[üu]d|"
    r"seviye|giri[şs])\w*"
)
_RESTORE_CONFIG_RE = _re_compile(
    r"\b(?:original|initial|default|starting)\s+(?:configuration|state|"
    r"setup|settings?|circuit)\b|"
    r"\b(?:orijinal|ba[şs]lang[ıi][çc]|ilk)\s+(?:yap[ıi]land[ıi]rma|durum|"
    r"ayar|devre)\w*"
)
_CONSTRUCT_CUE_RE = _re_compile(
    r"\b(?:construct|build|assemble|breadboard|connect|wire|setup|set\s+up|"
    r"show(?:n)?\s+in|use\s+the\s+circuit|refer\s+to|see)\b|"
    r"\b(?:kur|olu[şs]tur|ba[ğg]la|haz[ıi]rla)\w*"
)


def _evidence_profile_for_step(confidence, requires=False, scope_kind="operative"):
    return dc.make_confidence_profile(
        explicit=0.94 if scope_kind == "operative" else None,
        ambiguous=0.6 if requires else None,
        overall=confidence,
        method="experiment_step",
    )


def _expand_step_targets(text):
    """Parse step reference numbers/ranges from a repeat instruction."""
    raw = _clean(text)
    if not raw or not _REPEAT_CUE_RE.search(raw):
        return []
    candidates = []
    for pattern in (
        _REPEAT_TARGETS_RE,
        _REPEAT_TARGETS_TR_RE,
        _REPEAT_TARGETS_TR_PREFIX_RE,
    ):
        for match in pattern.finditer(raw):
            token_text = match.group("targets")
            if token_text:
                candidates.append((match.start(), token_text))
    if not candidates:
        # "Repeat steps 2-5." with punctuation/labels between words.
        match = _re_search(
            r"\b(?:repeat|redo|re-run|rerun)\b[^.;]{0,50}?"
            r"(?P<targets>\d+(?:\s*(?:,|and|&|to|through|-|–|—)\s*\d+)*)",
            raw,
        )
        if match:
            candidates.append((match.start(), match.group("targets")))
    if not candidates:
        # Turkish "2-5. adımları tekrarlayın" or "3 ve 4 ölçümlerini yineleyin".
        match = _re_search(
            r"(?P<targets>\d+(?:\s*(?:,|ve|and|ile|to|kadar|-|–|—)\s*\d+)*)"
            r"\s*\.?\s*(?:ad[ıi]m|basamak|[öo]l[çc][üu]m)",
            raw,
        )
        if match:
            candidates.append((match.start(), match.group("targets")))
    if not candidates:
        return []
    candidates.sort(key=lambda item: item[0])
    target_text = candidates[0][1]
    numbers = [int(item.group(0)) for item in _re_finditer(r"\d+", target_text)]
    if len(numbers) < 2:
        return numbers
    # Expand ranges expressed with dash/to/through/kadar when contiguous.
    expanded = []
    numbers_raw = list(_re_finditer(r"\d+", target_text))
    if not numbers_raw:
        return []
    current = int(numbers_raw[0].group(0))
    expanded.append(current)
    for idx in range(1, len(numbers_raw)):
        prev_match = numbers_raw[idx - 1]
        curr_match = numbers_raw[idx]
        delimiter = target_text[prev_match.end() : curr_match.start()]
        next_value = int(curr_match.group(0))
        if _re_search(r"(?:-|–|—|\bto\b|\bthrough\b|\bkadar\b)", delimiter):
            step = 1 if next_value >= current else -1
            for value in range(current + step, next_value + step, step):
                expanded.append(value)
            current = next_value
        else:
            expanded.append(next_value)
            current = next_value
    return expanded


def _extract_dependencies(text, *, document_result, step_number):
    raw = _clean(text)
    dependencies = []
    refs = _expand_step_targets(raw)
    if refs:
        dependencies.append(
            {
                "type": "repeat_steps",
                "steps": refs,
                "target_steps": list(refs),
                "source_text": raw,
                "resolved": True,
                "requires_instructor_confirmation": False,
            }
        )
    elif _REPEAT_CUE_RE.search(raw):
        dependencies.append(
            {
                "type": "repeat_previous_measurement",
                "steps": None,
                "target_steps": [],
                "source_text": raw,
                "resolved": True,
                "requires_instructor_confirmation": False,
            }
        )
    if _SAME_CIRCUIT_RE.search(raw):
        dependencies.append(
            {
                "type": "same_circuit_as_before",
                "source_text": raw,
                "resolved": True,
                "requires_instructor_confirmation": False,
            }
        )
    if _PRELAB_VALUE_RE.search(raw):
        dependencies.append(
            {
                "type": "prelab_value_dependency",
                "source_text": raw,
                "resolved": False,
                "value_available": False,
                "requires_instructor_confirmation": True,
                "reason": "prelab_value_must_be_calculated_by_student",
            }
        )
    for_each = _FOR_EACH_RE.search(raw)
    if for_each:
        param = (
            for_each.group("param")
            or for_each.group("param2")
            or for_each.group("param3")
            or "parameter"
        )
        param = param.strip().lower()
        dependencies.append(
            {
                "type": "repeat_for_each",
                "parameter": param,
                "source_text": raw,
                "resolved": False,
                "values_provided": False,
                "requires_instructor_confirmation": True,
                "reason": "sweep_values_not_explicit",
            }
        )
    if _KEEP_OTHERS_RE.search(raw) or _re_search(
        r"\b(?:without\s+changing|do\s+not\s+change|keep)\b[^.;]{0,30}"
        r"\b(?:unchanged|constant)\b",
        raw,
    ):
        dependencies.append(
            {
                "type": "keep_other_parameters_constant",
                "source_text": raw,
                "resolved": True,
                "requires_instructor_confirmation": False,
            }
        )
    if _RESTORE_RE.search(raw):
        dependencies.append(
            {
                "type": "restore_original_state",
                "source_text": raw,
                "resolved": True,
                "requires_instructor_confirmation": False,
            }
        )
    # Figure/table references (construction references are handled as base
    # circuit selection too, but still expose the explicit reference).
    circuits = document_result.get("circuits") or []
    fig_refs = dc.find_figure_refs(raw)
    for ref in fig_refs:
        matches = dc._resolve_figure_ref_circuits(refs=[ref], circuits=circuits)
        resolved = bool(matches)
        dependencies.append(
            {
                "type": "figure_reference",
                "figure_ref": ref["ref"],
                "source_text": raw,
                "resolved": resolved,
                "target_circuits": [
                    circuit.get("key") for circuit in matches
                ],
                "requires_instructor_confirmation": not resolved,
            }
        )
    tables = document_result.get("tables") or []
    for ref in dc.find_table_refs(raw):
        table_ref = ref.get("ref") or f"Table {ref.get('number')}"
        number = str(ref.get("number") or "").upper()
        resolved = any(
            str(table.get("table_ref") or "").upper() == table_ref.upper()
            or (
                table.get("table_number") is not None
                and str(table.get("table_number")).upper() == number
            )
            for table in tables
        )
        dependencies.append(
            {
                "type": "table_reference",
                "table_ref": table_ref,
                "source_text": raw,
                "resolved": resolved,
                "requires_instructor_confirmation": not resolved,
            }
        )
    return dependencies


def _resolve_base_from_text(text, document_result):
    circuits = [
        circuit
        for circuit in (document_result.get("circuits") or [])
        if isinstance(circuit, dict)
    ]
    refs = dc.find_figure_refs(text)
    matches = []
    if refs:
        matches = dc._resolve_figure_ref_circuits(refs=refs, circuits=circuits)
    if not matches:
        # Fallback: match by figure string token.
        for ref in refs:
            ref_key = (ref.get("ref") or "").lower().replace(" ", "")
            for circuit in circuits:
                ckey = str(circuit.get("figure_ref") or "").lower().replace(" ", "")
                if ref_key and ref_key == ckey:
                    matches.append(circuit)
    unique = []
    seen = set()
    for circuit in matches:
        key = circuit.get("key")
        if key not in seen:
            seen.add(key)
            unique.append(circuit)
    return (unique[0] if len(unique) == 1 else None), refs


def _extract_steps_from_pages(pages):
    """Build numbered/ordered step records from handout units.

    Tables and headings are skipped.  Explicit list markers (1., 2., ...) are
    preserved as step numbers; paragraphs without a marker are accepted only
    when they look like an instruction or sequence reference.
    """
    units, _headings, _tables, _lines = dc.extract_units(pages)
    steps = []
    pending_marker = None
    marker_numbers = {}
    last_step = None
    sequential = 0
    for unit in units:
        text = str(unit.get("text") or "").strip()
        if not text:
            continue
        kind = unit.get("kind")
        page = int(unit.get("page", 1))
        line = unit.get("line", 0)
        order = int(unit.get("order", 0) or 0)
        if kind == "bullet":
            text = _re_sub(r"^[-*•]\s+", "", text).strip()
            if not text:
                continue
        marker = _STEP_MARKER_RE.match(text)
        if marker:
            pending_marker = int(marker.group(1))
            marker_numbers[(page, line, order)] = pending_marker
            continue
        if not text or _re_fullmatch(r"(?:\(?\d+[.)]|[-*•])", text):
            continue
        step_number = None
        prefix_match = _STEP_TEXT_PREFIX_RE.match(text)
        if prefix_match:
            step_number = int(prefix_match.group(1))
            text = prefix_match.group(2).strip()
        step_heading = _STEP_NUMBER_PREFIX_RE.match(text)
        if step_heading:
            step_number = int(step_heading.group(1))
            text = step_heading.group(2).strip()
        if step_number is None and pending_marker is not None:
            step_number = pending_marker
            pending_marker = None
        # Merge consecutive sentences belonging to the same numbered line.
        same_line_continuation = bool(
            last_step is not None
            and last_step.get("page") == page
            and last_step.get("line") == line
            and last_step.get("order") == order
            and step_number is None
        )
        if (
            last_step is not None
            and step_number is not None
            and last_step.get("step") == step_number
            and last_step.get("page") == page
            and last_step.get("line") == line
        ) or same_line_continuation:
            last_step["text"] = (last_step["text"] + " " + text).strip()
            last_step["source_text"] = last_step["text"]
            continue
        scope = scope_engine.analyze_instruction_scope(text)
        seq_cue = bool(
            _REPEAT_CUE_RE.search(text)
            or _RESTORE_RE.search(text)
            or _SAME_CIRCUIT_RE.search(text)
            or _PRELAB_VALUE_RE.search(text)
            or _FOR_EACH_RE.search(text)
            or _KEEP_OTHERS_RE.search(text)
            or _CONSTRUCT_CUE_RE.search(text)
        )
        classification = mr.classify_requirement_text(text)
        electrical = classify_electrical_modification(text)
        signal_like = bool(es._parse_signal_sentence(text))
        action_like = bool(
            scope.get("operative")
            or scope.get("auto_applicable")
            or classification.get("intent") != "none"
            or seq_cue
            or electrical
            or signal_like
            or _re_search(
                r"\b(?:apply|set|change|adjust|measure|record|observe|"
                r"plot|compare|discuss|explain|design|increase|reduce|double|"
                r"halve|restore|repeat|remove|short|connect|replace|build|"
                r"construct|use|uygula|ayarla|de[ğg]i[şs]tir|[öo]l[çc]|art[ıi]r|"
                r"azalt|tekrarla|kald[ıi]r|k[ıi]sa\s+devre|kur|ba[ğla])\w*\b",
                text,
            )
        )
        if not action_like and step_number is None:
            continue
        if step_number is None:
            sequential += 1
            step_number = sequential
        else:
            sequential = max(sequential, step_number)
        step = {
            "step": step_number,
            "number": step_number,
            "text": text,
            "source_text": text,
            "source_page": page,
            "page": page,
            "line": line,
            "order": order,
            "kind": kind,
            "section_id": unit.get("section_id"),
            "experiment": copy.deepcopy(unit.get("experiment")),
        }
        steps.append(step)
        last_step = step
    # If a single line contained explicit multi-sentence numbered steps, split
    # unnumbered multi-sentence blocks only when markers/prefixes are absent.
    if not steps:
        # fallback: simple sentence split of non-empty page texts
        for page_index, page_text in enumerate(pages, 1):
            for sentence in dc.split_sentences(str(page_text or "")):
                sentence = _clean(sentence)
                if sentence and _re_search(
                    r"\b(?:apply|set|measure|record|repeat|restore|remove|"
                    r"replace|increase|reduce|double|compare|construct|build)\b",
                    sentence,
                ):
                    sequential += 1
                    steps.append(
                        {
                            "step": sequential,
                            "number": sequential,
                            "text": sentence,
                            "source_text": sentence,
                            "source_page": page_index,
                            "page": page_index,
                            "line": 0,
                            "order": sequential,
                            "kind": "prose",
                            "section_id": None,
                            "experiment": None,
                        }
                    )
    return steps


def _apply_frequency_action(action, current_params):
    """Apply a change_source_frequency action to current source params."""
    key = "frequency_hz"
    previous = current_params.get(key)
    operation = str(action.get("operation") or "set").lower()
    factor = action.get("factor")
    to_value = action.get("to")
    delta = action.get("delta")
    if to_value is None:
        to_value = action.get("frequency_hz")
    new_value = None
    if operation == "multiply" and factor is not None:
        if previous is None:
            return None, None, "relative_change_without_current_frequency"
        new_value = round(float(previous) * float(factor), 6)
    elif operation in ("increase_by", "decrease_by"):
        if previous is None:
            return None, None, "relative_change_without_current_frequency"
        if delta is None:
            delta = action.get("delta_hz")
        if delta is None:
            return None, None, "relative_change_amount_not_explicit"
        if operation == "increase_by":
            new_value = round(float(previous) + float(delta), 6)
        else:
            new_value = round(float(previous) - float(delta), 6)
    elif to_value is not None:
        new_value = float(to_value)
    if new_value is None:
        return None, None, "target_frequency_not_explicit"
    detail = {
        "from": previous,
        "to": new_value,
        "operation": operation,
    }
    if action.get("from") is not None:
        detail["declared_from"] = action.get("from")
    return new_value, detail, None


def _apply_dc_bias_action(action, current_params):
    parameter = action.get("parameter") or "dc_offset_v"
    previous = current_params.get(parameter)
    operation = str(action.get("operation") or "set").lower()
    factor = action.get("factor")
    to_value = action.get("to")
    if to_value is None:
        to_value = action.get("value")
    delta = action.get("delta")
    if delta is None:
        delta = action.get("delta_v")
    new_value = None
    if operation == "multiply" and factor is not None:
        base = previous if previous is not None else 0.0
        new_value = round(float(base) * float(factor), 6)
    elif operation in ("increase_by", "decrease_by") and delta is not None:
        base = previous if previous is not None else 0.0
        new_value = round(
            float(base) + float(delta)
            if operation == "increase_by"
            else float(base) - float(delta),
            6,
        )
    elif to_value is not None:
        new_value = float(to_value)
    if new_value is None:
        return None, None, "target_bias_not_explicit"
    return new_value, {"from": previous, "to": new_value, "operation": operation}, None


def _restore_targets(step_text):
    targets = set()
    if not _RESTORE_RE.search(step_text) and not _RESTORE_CONFIG_RE.search(step_text):
        return targets
    if _RESTORE_CONFIG_RE.search(step_text):
        targets.update({"source", "components"})
    if _RESTORE_FREQUENCY_RE.search(step_text) or re.search(
        r"(?i)\bfrequency\b.*\b(?:original|initial|default)\b", step_text
    ):
        targets.add("frequency")
    if _RESTORE_AMPLITUDE_RE.search(step_text):
        targets.add("amplitude")
    if _RESTORE_RE.search(step_text) and not targets:
        # Generic restore => original configuration.
        targets.update({"source", "components"})
    return targets


def _component_state_for_base(circuit):
    if not circuit:
        return {}, {}
    values = dict(circuit.get("component_values") or {})
    active = copy.deepcopy(values)
    states = {}
    for designator, value in values.items():
        states[designator] = {
            "designator": designator,
            "value": value,
            "original_value": value,
            "status": "present",
            "component_type": _component_type(designator),
            "modifications": [],
        }
    return active, states


def _ensure_component_state(states, designator, original_value=None):
    if designator not in states:
        states[designator] = {
            "designator": designator,
            "value": original_value,
            "original_value": original_value,
            "status": "present",
            "component_type": _component_type(designator),
            "modifications": [],
        }
    return states[designator]


def _apply_electrical_actions(
    actions,
    *,
    active_components,
    component_states,
    source_parameters,
    baseline_source,
    original_components,
    current_step,
):
    """Apply operative electrical modifications to working state copies."""
    applied_actions = []
    changed_components = {}
    changed_source = {}
    restoration_details = {}
    unresolved_actions = []
    for action in actions:
        action_type = action.get("action_type")
        if not action.get("auto_applicable", True) or not action.get("operative", True):
            if not action.get("resolved", True) or action.get(
                "requires_instructor_confirmation"
            ):
                unresolved_actions.append(
                    {
                        **copy.deepcopy(action),
                        "applied": False,
                        "reason": action.get("ambiguity_reason")
                        or "unresolved_modification",
                    }
                )
            continue
        if not action.get("resolved", True) or action.get(
            "requires_instructor_confirmation"
        ):
            unresolved_actions.append(
                {
                    **copy.deepcopy(action),
                    "applied": False,
                    "reason": action.get("ambiguity_reason")
                    or "unresolved_modification",
                }
            )
            continue
        applied = copy.deepcopy(action)
        applied["applied"] = True
        component = action.get("component")
        component_state = None
        if component:
            original_value = original_components.get(component)
            component_state = _ensure_component_state(
                component_states, component, original_value
            )
            previous_state_value = active_components.get(component, component_state.get("value"))
        else:
            previous_state_value = None
        if action_type == "remove_component":
            if component:
                component_state["status"] = "removed"
                component_state["value"] = None
                component_state["modifications"].append(
                    {"action_type": action_type, "step": current_step}
                )
                active_components.pop(component, None)
                changed_components[component] = {
                    "from": previous_state_value,
                    "to": None,
                    "status": "removed",
                    "action_type": action_type,
                    "physical": True,
                }
        elif action_type == "disconnect":
            if component:
                component_state["status"] = "disconnected"
                component_state["modifications"].append(
                    {
                        "action_type": action_type,
                        "step": current_step,
                        "from_node": action.get("disconnected_from"),
                    }
                )
                active_components.pop(component, None)
                changed_components[component] = {
                    "from": previous_state_value,
                    "to": None,
                    "status": "disconnected",
                    "action_type": action_type,
                    "physical": True,
                }
        elif action_type == "short_component":
            if component:
                component_state["status"] = "shorted"
                component_state["shorted"] = True
                component_state["topology_effect"] = "short"
                component_state["modifications"].append(
                    {
                        "action_type": action_type,
                        "step": current_step,
                        "physical": True,
                        "value": None,
                    }
                )
                # A short is a topology action; do not overwrite the numeric
                # component value with 0.
                changed_components[component] = {
                    "from": previous_state_value,
                    "to": previous_state_value,
                    "status": "shorted",
                    "topology_effect": "short",
                    "action_type": action_type,
                    "physical": True,
                    "numeric_value_changed": False,
                }
        elif action_type == "bypass_capacitor":
            if component:
                component_state["status"] = "bypassed"
                component_state["bypassed"] = True
                component_state["topology_effect"] = "bypass_capacitor"
                component_state["modifications"].append(
                    {
                        "action_type": action_type,
                        "step": current_step,
                        "physical": True,
                        "value": None,
                    }
                )
                changed_components[component] = {
                    "from": previous_state_value,
                    "to": previous_state_value,
                    "status": "bypassed",
                    "topology_effect": "bypass_capacitor",
                    "action_type": action_type,
                    "physical": True,
                    "numeric_value_changed": False,
                }
        elif action_type == "replace_component":
            if component:
                new_value = action.get("value")
                component_state["value"] = new_value
                component_state["status"] = "replaced"
                component_state["modifications"].append(
                    {
                        "action_type": action_type,
                        "step": current_step,
                        "from": previous_state_value,
                        "to": new_value,
                        "physical": True,
                    }
                )
                active_components[component] = new_value
                changed_components[component] = {
                    "from": previous_state_value,
                    "to": new_value,
                    "status": "replaced",
                    "action_type": action_type,
                    "physical": True,
                }
        elif action_type == "set_component_value":
            if component:
                new_value = action.get("value")
                component_state["value"] = new_value
                component_state["status"] = "value_changed"
                component_state["modifications"].append(
                    {
                        "action_type": action_type,
                        "step": current_step,
                        "from": previous_state_value,
                        "to": new_value,
                        "physical": False,
                    }
                )
                active_components[component] = new_value
                changed_components[component] = {
                    "from": previous_state_value,
                    "to": new_value,
                    "status": "value_changed",
                    "action_type": action_type,
                    "physical": False,
                }
        elif action_type in ("parallel_component", "series_component"):
            new_component = action.get("component")
            target = action.get("with_component") or action.get("target_component")
            topology_effect = action_type.split("_")[0]
            if new_component:
                new_state = _ensure_component_state(
                    component_states,
                    new_component,
                    original_components.get(new_component),
                )
                new_state["status"] = f"{topology_effect}_added"
                if action.get("value") is not None:
                    new_state["value"] = action.get("value")
                    active_components[new_component] = action.get("value")
                new_state.setdefault("attachments", []).append(
                    {
                        "mode": topology_effect,
                        "target": target,
                        "step": current_step,
                    }
                )
                new_state["modifications"].append(
                    {
                        "action_type": action_type,
                        "step": current_step,
                        "target": target,
                        "value": action.get("value"),
                        "physical": True,
                    }
                )
                changed_components[new_component] = {
                    "from": original_components.get(new_component),
                    "to": action.get("value"),
                    "status": f"{topology_effect}_added",
                    "target": target,
                    "action_type": action_type,
                    "physical": True,
                }
        elif action_type == "reverse_diode_polarity":
            if component:
                component_state["status"] = "polarity_reversed"
                component_state["polarity"] = "reversed"
                component_state["modifications"].append(
                    {
                        "action_type": action_type,
                        "step": current_step,
                        "physical": True,
                    }
                )
                changed_components[component] = {
                    "from": "original_polarity",
                    "to": "reversed",
                    "status": "polarity_reversed",
                    "action_type": action_type,
                    "physical": True,
                }
        elif action_type == "swap_transistor_type":
            if component:
                previous_type = component_state.get("transistor_type")
                component_state["transistor_type"] = action.get("to_type")
                component_state["status"] = "type_swapped"
                component_state["modifications"].append(
                    {
                        "action_type": action_type,
                        "step": current_step,
                        "from": action.get("from_type"),
                        "to": action.get("to_type"),
                        "physical": True,
                    }
                )
                changed_components[component] = {
                    "from": previous_type or action.get("from_type"),
                    "to": action.get("to_type"),
                    "status": "type_swapped",
                    "action_type": action_type,
                    "physical": True,
                }
        elif action_type == "change_source_frequency":
            new_value, detail, error = _apply_frequency_action(
                action, source_parameters
            )
            if error:
                unresolved_actions.append({**applied, "applied": False, "reason": error})
            else:
                source_parameters["frequency_hz"] = new_value
                changed_source["frequency_hz"] = new_value
                restoration_details["frequency_hz"] = detail
                applied["from"] = detail.get("from")
                applied["to"] = new_value
                applied["frequency_hz"] = new_value
        elif action_type == "change_dc_bias":
            new_value, detail, error = _apply_dc_bias_action(
                action, source_parameters
            )
            if error:
                unresolved_actions.append({**applied, "applied": False, "reason": error})
            else:
                parameter = action.get("parameter") or "dc_offset_v"
                source_parameters[parameter] = new_value
                changed_source[parameter] = new_value
                restoration_details[parameter] = detail
                applied["from"] = detail.get("from")
                applied["to"] = new_value
        elif action_type == "apply_load":
            if action.get("load_resistance_ohm") is not None:
                source_parameters["load_resistance_ohm"] = action[
                    "load_resistance_ohm"
                ]
                source_parameters["load_resistance"] = action.get("value")
                changed_source["load_resistance_ohm"] = action[
                    "load_resistance_ohm"
                ]
                changed_source["load_resistance"] = action.get("value")
            source_parameters["load_connected"] = True
            changed_source["load_connected"] = True
        elif action_type == "remove_load":
            if "load_resistance_ohm" in source_parameters:
                changed_source["load_resistance_ohm"] = None
            previous_load = source_parameters.pop("load_resistance_ohm", None)
            source_parameters.pop("load_resistance", None)
            source_parameters["load_connected"] = False
            changed_source["load_connected"] = False
            applied["previous_load_ohm"] = previous_load
        elif action_type == "connect_component":
            if component:
                original_value = original_components.get(component)
                component_state["status"] = "present"
                if component_state.get("value") is None and original_value is not None:
                    component_state["value"] = original_value
                    active_components[component] = original_value
                component_state["modifications"].append(
                    {
                        "action_type": action_type,
                        "step": current_step,
                        "physical": True,
                    }
                )
                changed_components[component] = {
                    "from": None,
                    "to": active_components.get(component),
                    "status": "connected",
                    "action_type": action_type,
                    "physical": True,
                }
        applied_actions.append(applied)
    # Record original baseline values only for absolute settings introduced for
    # the first time by this step (e.g. the initial 1 kHz drive in step 2).
    for key in list(changed_source):
        if key in baseline_source:
            continue
        if key == "frequency_hz":
            detail = restoration_details.get("frequency_hz") or {}
            operation = detail.get("operation")
            if operation in ("set", "change", None) and changed_source[key] is not None:
                baseline_source[key] = changed_source[key]
    return {
        "applied_actions": applied_actions,
        "changed_components": changed_components,
        "changed_source": changed_source,
        "restoration_details": restoration_details,
        "unresolved_actions": unresolved_actions,
    }


def _clone_requirement_for_repeat(record, *, current_step, current_text, page, parent_step=None, repeat_for_each=None):
    clone = copy.deepcopy(record)
    clone["repeated"] = True
    clone["repeated_from_step"] = parent_step
    clone["execution_step"] = current_step
    clone["repeated_for_each"] = repeat_for_each
    if parent_step is not None:
        clone["original_source_text"] = record.get("source_text")
        clone["original_source_page"] = record.get("source_page")
    clone["source_page"] = page
    clone["execution_source_text"] = current_text
    return clone


def analyze_experiment_sequence(
    source,
    *,
    document_result=None,
    base_conditions=None,
    component_names=None,
):
    """Understand a handout as an ordered experiment sequence with state."""
    pages = dc.normalize_pages(source)
    if document_result is None:
        document_result = dc.resolve_component_values(pages)
    if not isinstance(document_result, dict):
        document_result = {"circuits": [], "tables": []}
    document_result = copy.deepcopy(document_result)
    steps_raw = _extract_steps_from_pages(pages)

    base_conditions = {
        key: value
        for key, value in (base_conditions or {}).items()
        if key not in _CONTEXT_METADATA_KEYS and key not in dc.EVIDENCE_FIELDS
    }
    initial_baseline = copy.deepcopy(base_conditions)

    original_circuits = {}
    current_base_ref = None
    current_base_key = None
    original_components = {}
    baseline_source = copy.deepcopy(initial_baseline)
    active_components = {}
    component_states = {}
    source_parameters = copy.deepcopy(initial_baseline)
    previous_step_state = {
        "active_components": {},
        "component_states": {},
        "source_parameters": copy.deepcopy(source_parameters),
        "measurement_requirements": [],
        "non_numeric_tasks": [],
        "base_circuit": None,
    }
    processed_steps = {}
    steps_output = []
    all_numeric_requirements = []
    all_non_numeric_tasks = []
    all_dependencies = []
    all_conditional_branches = []
    all_warnings = []
    all_unresolved = []
    all_modifications = []

    def base_snapshot():
        return {
            "base_circuit": current_base_ref,
            "base_circuit_key": current_base_key,
            "components": copy.deepcopy(original_components),
            "source_parameters": copy.deepcopy(initial_baseline),
            "immutable": True,
        }

    for step in steps_raw:
        step_number = step["step"]
        text = step["text"]
        page = step.get("source_page", 1)
        scope = scope_engine.analyze_instruction_scope(text, page=page)

        # Decide base circuit update from construction/anchor text.
        construct_match = bool(_CONSTRUCT_CUE_RE.search(text)) and bool(
            dc.find_figure_refs(text)
        )
        selected_base, refs = _resolve_base_from_text(text, document_result)
        base_changed = False
        if selected_base is not None and (construct_match or current_base_key is None):
            key = selected_base.get("key")
            if key != current_base_key or construct_match:
                current_base_key = key
                current_base_ref = selected_base.get("figure_ref") or (
                    refs[0]["ref"] if refs else None
                )
                if key not in original_circuits:
                    active, states = _component_state_for_base(selected_base)
                    original_circuits[key] = {
                        "base_circuit": current_base_ref,
                        "base_circuit_key": key,
                        "components": copy.deepcopy(active),
                        "source_state": copy.deepcopy(baseline_source),
                        "source_parameters": copy.deepcopy(baseline_source),
                        "immutable": True,
                    }
                    original_components = copy.deepcopy(active)
                    active_components = copy.deepcopy(active)
                    component_states = copy.deepcopy(states)
                    previous_step_state["active_components"] = copy.deepcopy(active)
                    previous_step_state["component_states"] = copy.deepcopy(states)
                    previous_step_state["base_circuit"] = current_base_ref
                else:
                    snapshot = original_circuits[key]
                    original_components = copy.deepcopy(snapshot["components"])
                    active_components = copy.deepcopy(original_components)
                    component_states = {}
                    for designator, value in original_components.items():
                        component_states[designator] = {
                            "designator": designator,
                            "value": value,
                            "original_value": value,
                            "status": "present",
                            "component_type": _component_type(designator),
                            "modifications": [],
                        }
                baseline_source = copy.deepcopy(
                    original_circuits[key].get("source_state")
                    if original_circuits[key].get("source_state")
                    else initial_baseline
                )
                source_parameters = copy.deepcopy(baseline_source)
                base_changed = True
        elif current_base_key is None and selected_base is None and refs:
            # A construction step may reference a figure absent from extracted
            # circuits; keep the reference as base label and record dependency.
            if construct_match:
                current_base_ref = refs[0]["ref"]
                base_changed = True
        elif current_base_ref is None and selected_base is None and len(
            document_result.get("circuits") or []
        ) == 1 and not base_changed and step_number == 1:
            # Single-circuit handout without an explicit construct sentence.
            only = document_result["circuits"][0]
            current_base_key = only.get("key")
            current_base_ref = only.get("figure_ref") or only.get("key")
            active, states = _component_state_for_base(only)
            original_circuits[current_base_key] = {
                "base_circuit": current_base_ref,
                "base_circuit_key": current_base_key,
                "components": copy.deepcopy(active),
                "source_state": copy.deepcopy(baseline_source),
                "source_parameters": copy.deepcopy(baseline_source),
                "immutable": True,
            }
            original_components = copy.deepcopy(active)
            active_components = copy.deepcopy(active)
            component_states = copy.deepcopy(states)
            # Preserve already-applied first-step updates below by not resetting
            # destructive modifications; source is still initial at step start.
            previous_step_state["active_components"] = copy.deepcopy(active)
            previous_step_state["component_states"] = copy.deepcopy(states)
            previous_step_state["base_circuit"] = current_base_ref
            base_changed = True

        if base_changed and not construct_match and current_base_key in original_circuits:
            pass

        # Work from copies of the previous step state.
        working_components = copy.deepcopy(previous_step_state["active_components"])
        working_component_states = copy.deepcopy(previous_step_state["component_states"])
        working_source = copy.deepcopy(previous_step_state["source_parameters"])
        # On a base-circuit switch/reset, use the selected circuit's original
        # component state rather than the previous circuit's copy.
        if base_changed and selected_base is not None and construct_match:
            working_components = copy.deepcopy(active_components)
            working_component_states = copy.deepcopy(component_states)
            working_source = copy.deepcopy(source_parameters)
        elif base_changed and selected_base is not None and current_base_key in original_circuits and step_number == 1:
            # Initial base selection: keep any first-step modifications to be
            # applied below on top of the original copy.
            working_components = copy.deepcopy(previous_step_state["active_components"])
            working_component_states = copy.deepcopy(previous_step_state["component_states"])
            working_source = copy.deepcopy(previous_step_state["source_parameters"])

        dependencies = _extract_dependencies(
            text, document_result=document_result, step_number=step_number
        )
        for dependency in dependencies:
            dep_figure_ref = dependency.get("figure_ref") or current_base_ref
            dep_evidence = dc.make_evidence(
                page,
                text,
                dep_figure_ref,
                "step_dependency",
                0.9 if dependency.get("resolved", True) else 0.55,
                None
                if dependency.get("resolved", True)
                else dependency.get("reason") or dependency.get("type"),
                bool(dependency.get("requires_instructor_confirmation")),
            )
            dependency.update(
                {
                    "source_page": page,
                    "source_text": text,
                    "figure_ref": dependency.get("figure_ref") or current_base_ref,
                    "evidence_type": dep_evidence["evidence_type"],
                    "confidence": dep_evidence["confidence"],
                    "ambiguity_reason": dep_evidence["ambiguity_reason"],
                    "requires_instructor_confirmation": dep_evidence[
                        "requires_instructor_confirmation"
                    ],
                    "confidence_profile": dc.make_confidence_profile(
                        explicit=0.9 if dependency.get("resolved", True) else None,
                        ambiguous=0.55
                        if dependency.get("requires_instructor_confirmation")
                        else None,
                        overall=dep_evidence["confidence"],
                        method="step_dependency",
                    ),
                    "evidence": [dep_evidence],
                }
            )
            dc.ensure_evidence_fields(dependency, [dep_evidence])
            all_dependencies.append(dependency)
        # Comparison/discussion steps depend on earlier measured results.
        if any(
            clause.get("scope_kind") in ("comparison", "discussion")
            for clause in (scope.get("clauses") or [])
        ) and not any(dep.get("type") == "repeat_steps" for dep in dependencies):
            prior_result_steps = sorted(
                number
                for number, state_info in processed_steps.items()
                if state_info.get("measurement_requirements")
            )
            if prior_result_steps:
                dependencies.append(
                    {
                        "type": "previous_results",
                        "steps": prior_result_steps,
                        "target_steps": list(prior_result_steps),
                        "source_text": text,
                        "resolved": True,
                        "requires_instructor_confirmation": False,
                    }
                )
        for dependency in dependencies:
            if dependency.get("requires_instructor_confirmation") or not dependency.get(
                "resolved", True
            ):
                if dependency.get("type") in (
                    "prelab_value_dependency",
                    "repeat_for_each",
                    "figure_reference",
                    "table_reference",
                ):
                    all_unresolved.append(dependency)

        # Conditional branches are extracted and kept separate; they do not
        # mutate the main state.
        conditional_branches = []
        branch_index = 0
        branch_texts = []
        for clause in scope.get("clauses") or []:
            if clause.get("scope_kind") not in ("conditional", "alternative"):
                continue
            branch_index += 1
            action_text = (
                clause.get("action_text") or clause.get("text") or text
            ).strip()
            branch_texts.append(action_text)
            candidate_electrical = classify_electrical_modification(
                action_text,
                page=page,
                figure_ref=current_base_ref,
                component_names=component_names,
            )
            is_conditional_candidate = bool(clause.get("conditional")) or clause.get(
                "scope_kind"
            ) == "conditional"
            for candidate in candidate_electrical:
                candidate["auto_applicable"] = False
                candidate["operative"] = False
                candidate["conditional"] = is_conditional_candidate
                candidate["alternative"] = not is_conditional_candidate
                candidate["condition_text"] = (
                    clause.get("condition_text") if is_conditional_candidate else None
                )
                candidate["condition_polarity"] = (
                    clause.get("condition_polarity")
                    if is_conditional_candidate
                    else None
                )
                candidate["requires_instructor_confirmation"] = True
                if not candidate.get("ambiguity_reason"):
                    candidate["ambiguity_reason"] = (
                        "conditional_instruction"
                        if is_conditional_candidate
                        else "alternative_configuration"
                    )
            candidate_requests = mr.extract_requirements_from_text(
                action_text, page=page
            )
            candidate_settings = es.extract_signal_settings_from_text(
                action_text, page=page
            )
            is_conditional = bool(clause.get("conditional")) or clause.get(
                "scope_kind"
            ) == "conditional"
            branch_confidence = 0.55 if is_conditional else 0.6
            branch_requires = True
            branch_ambiguity = (
                "conditional_instruction"
                if is_conditional
                else "alternative_configuration"
            )
            branch_evidence = dc.make_evidence(
                page,
                text,
                current_base_ref,
                "conditional_branch" if is_conditional else "alternative_branch",
                branch_confidence,
                branch_ambiguity,
                branch_requires,
            )
            branch = {
                "id": f"branch:s{step_number}:{branch_index}",
                "step": step_number,
                "kind": "conditional_branch" if is_conditional else "alternative_branch",
                "condition_text": clause.get("condition_text"),
                "condition_polarity": clause.get("condition_polarity"),
                "condition_marker": clause.get("condition_marker"),
                "action_text": action_text,
                "conditional": is_conditional,
                "alternative": not is_conditional,
                "applied": False,
                "auto_applicable": False,
                "operative": False,
                "electrical_modifications": candidate_electrical,
                "source_settings": candidate_settings,
                "measurement_requirements": candidate_requests.get(
                    "measurement_requirements"
                )
                or [],
                "non_numeric_tasks": candidate_requests.get("non_numeric_tasks")
                or [],
                "source_page": page,
                "source_text": text,
                "figure_ref": current_base_ref,
                "evidence_type": branch_evidence["evidence_type"],
                "confidence": branch_evidence["confidence"],
                "confidence_profile": dc.make_confidence_profile(
                    explicit=None,
                    ambiguous=0.55,
                    overall=branch_evidence["confidence"],
                    method="conditional_branch",
                ),
                "ambiguity_reason": branch_evidence["ambiguity_reason"],
                "requires_instructor_confirmation": True,
                "evidence": [branch_evidence],
            }
            dc.ensure_evidence_fields(branch, [branch_evidence])
            conditional_branches.append(branch)
        all_conditional_branches.extend(conditional_branches)

        # Restore original configuration/frequency/amplitude before other
        # operative changes in the same step.
        restore_targets = _restore_targets(text)
        restored_settings = {}
        restored_components = {}
        restore_details = {}
        restore_unresolved = []
        if restore_targets:
            if "components" in restore_targets:
                restored_components = {
                    designator: {
                        "from": working_component_states.get(designator, {}).get("value"),
                        "to": original_components.get(designator),
                        "status": "restored",
                    }
                    for designator in sorted(
                        set(original_components) | set(working_component_states)
                    )
                    if working_component_states.get(designator, {}).get("status")
                    not in (None, "present")
                    or working_components.get(designator)
                    != original_components.get(designator)
                }
                working_components = copy.deepcopy(original_components)
                working_component_states = {}
                for designator, value in original_components.items():
                    working_component_states[designator] = {
                        "designator": designator,
                        "value": value,
                        "original_value": value,
                        "status": "present",
                        "component_type": _component_type(designator),
                        "modifications": [],
                    }
            if "source" in restore_targets:
                source_keys = set(working_source) | set(baseline_source)
                for key in sorted(source_keys):
                    if key in baseline_source:
                        if working_source.get(key) != baseline_source.get(key):
                            restored_settings[key] = copy.deepcopy(
                                baseline_source[key]
                            )
                            restore_details[key] = {
                                "from": working_source.get(key),
                                "to": baseline_source[key],
                                "original": baseline_source[key],
                            }
                        working_source[key] = copy.deepcopy(baseline_source[key])
            if "frequency" in restore_targets:
                if "frequency_hz" in baseline_source:
                    previous = working_source.get("frequency_hz")
                    target = baseline_source["frequency_hz"]
                    working_source["frequency_hz"] = target
                    if previous != target:
                        restored_settings["frequency_hz"] = target
                        restore_details["frequency_hz"] = {
                            "from": previous,
                            "to": target,
                            "original": target,
                        }
                elif working_source.get("frequency_hz") is not None:
                    restore_unresolved.append(
                        {
                            "type": "restore_original_frequency",
                            "reason": "original_frequency_not_recorded",
                            "source_text": text,
                        }
                    )
            if "amplitude" in restore_targets:
                amp_keys = [
                    key
                    for key in (
                        "vpp_v",
                        "peak_voltage_v",
                        "rms_voltage_v",
                        "unqualified_voltage_v",
                    )
                    if key in baseline_source
                ]
                for key in amp_keys:
                    previous = working_source.get(key)
                    target = baseline_source[key]
                    working_source[key] = target
                    if previous != target:
                        restored_settings[key] = target
                        restore_details[key] = {
                            "from": previous,
                            "to": target,
                            "original": target,
                        }
                if not amp_keys and any(
                    working_source.get(key) is not None
                    for key in (
                        "vpp_v",
                        "peak_voltage_v",
                        "rms_voltage_v",
                        "unqualified_voltage_v",
                    )
                ):
                    restore_unresolved.append(
                        {
                            "type": "restore_original_amplitude",
                            "reason": "original_amplitude_not_recorded",
                            "source_text": text,
                        }
                    )

        # Operative scope text and electrical modifications.
        operative_clauses = [
            clause
            for clause in (scope.get("auto_applicable_clauses") or [])
        ]
        operative_text = scope.get("operative_text") or ""
        if scope.get("scope_kind") == "restriction":
            operative_text = ""
        # Remove restore phrases from action text for electrical parsing when
        # the sentence only restores settings.
        action_text_for_mods = operative_text
        if restore_targets and not _re_search(
            r"\b(?:remove|replace|short|bypass|connect|disconnect|apply|"
            r"increase|decrease|double|halve|change|set|measure|record|"
            r"plot|compare|repeat)\b",
            _re_sub(
                r"\b(?:restore|reset|return\s+to|set\s+back\s+to|"
                r"change\s+back\s+to|original|initial|default|configuration|"
                r"state|setup|settings?|frequency|amplitude|level)\b",
                " ",
                operative_text,
            ),
        ):
            action_text_for_mods = ""
        electrical_actions = classify_electrical_modification(
            action_text_for_mods,
            page=page,
            figure_ref=current_base_ref,
            component_names=component_names or list(working_component_states),
        ) if action_text_for_mods else []
        applied_electrical = _apply_electrical_actions(
            electrical_actions,
            active_components=working_components,
            component_states=working_component_states,
            source_parameters=working_source,
            baseline_source=baseline_source,
            original_components=original_components,
            current_step=step_number,
        )
        unresolved_actions = list(applied_electrical["unresolved_actions"])
        for unresolved in unresolved_actions:
            unresolved["step"] = step_number
            unresolved.setdefault("source_page", page)
            unresolved.setdefault("source_text", text)
            all_unresolved.append(unresolved)

        # Signal-generator settings from operative clauses.
        signal_changes = {}
        signal_records = []
        if action_text_for_mods:
            signal_records = es.extract_signal_settings_from_text(
                action_text_for_mods, page=page
            )
        for signal_record in signal_records:
            if not isinstance(signal_record, dict):
                continue
            fields_to_update = {}
            relative = signal_record.get("relative_change")
            if relative and relative.get("factor") is not None:
                factor = float(relative["factor"])
                amp_keys = (
                    "peak_voltage_v",
                    "vpp_v",
                    "rms_voltage_v",
                    "unqualified_voltage_v",
                )
                for key in amp_keys:
                    if working_source.get(key) is not None:
                        fields_to_update[key] = round(
                            float(working_source[key]) * factor, 9
                        )
            for field in _SIGNAL_FIELDS_FOR_STATE:
                value = signal_record.get(field)
                if value not in (None, [], {}):
                    fields_to_update[field] = value
            # Remove reset waveform/amplitude key confusion if a new setting is
            # explicitly absolute in this step.
            if signal_record.get("frequency_hz") is not None:
                fields_to_update["frequency_hz"] = signal_record["frequency_hz"]
            for key, value in fields_to_update.items():
                # Keep baseline for first absolute source setting per key.
                if (
                    key not in baseline_source
                    and key
                    not in (
                        "load_resistance_ohm",
                        "load_resistance",
                        "load_connected",
                    )
                    and not relative
                ):
                    baseline_source[key] = value
                if key in baseline_source or key not in restored_settings:
                    if key in restored_settings and value == restored_settings[key]:
                        continue
                    if working_source.get(key) != value:
                        signal_changes[key] = value
                    working_source[key] = value
        # Merge changed source metadata from electrical actions.
        for key, value in applied_electrical["changed_source"].items():
            if key in restored_settings and restored_settings[key] == value:
                continue
            if previous_step_state["source_parameters"].get(key) != value:
                signal_changes[key] = value
        # Handle restored keys so they are not repeated in changed settings.
        for key in list(signal_changes):
            if key in restored_settings and signal_changes[key] == restored_settings[key]:
                signal_changes.pop(key, None)

        # Build inherited/changed/restored settings partitions.
        previous_source = previous_step_state["source_parameters"]
        changed_settings = {}
        inherited_settings = {}
        restored_final = {}
        for key, value in restored_settings.items():
            if previous_source.get(key) != value:
                restored_final[key] = value
                restore_details.setdefault(
                    key,
                    {
                        "from": previous_source.get(key),
                        "to": value,
                        "original": value,
                    },
                )
        for key, value in signal_changes.items():
            if key in restored_final:
                continue
            if previous_source.get(key) != value:
                changed_settings[key] = value
        # Any working_source key not changed/restored is inherited if unchanged.
        for key, value in working_source.items():
            if key in changed_settings or key in restored_final:
                continue
            if key in previous_source and previous_source.get(key) == value:
                inherited_settings[key] = value
            elif key not in previous_source and base_changed:
                continue
            elif key in previous_source:
                inherited_settings[key] = value
        # Also retain inherited keys that were present in previous step but
        # somehow were not in working_source (should not happen).
        for key, value in previous_source.items():
            if key in working_source or key in changed_settings or key in restored_final:
                continue
            working_source[key] = value
            inherited_settings[key] = value
        # Keep preserve-all dependency explicit in state as well.
        if any(dep.get("type") == "keep_other_parameters_constant" for dep in dependencies):
            # preserving all other settings means inherited values stay as-is;
            # we also expose the explicit preserved keys.
            pass

        # Measurement requirements and non-numeric tasks for the operative
        # portion of this step.  Conditional/alternative branches are kept in
        # their branch records rather than the main step list.
        requirement_clauses = [
            clause
            for clause in (scope.get("clauses") or [])
            if clause.get("operative")
            and clause.get("scope_kind")
            in ("operative", "comparison", "design", "discussion")
            and not clause.get("conditional")
        ]
        main_text = " ; ".join(
            (clause.get("action_text") or clause.get("text") or "").strip()
            for clause in requirement_clauses
            if (clause.get("action_text") or clause.get("text"))
        ).strip()
        if not main_text and not conditional_branches:
            main_text = operative_text or ""
        step_requirements = []
        step_non_numeric = []
        if main_text:
            req_result = mr.extract_requirements_from_text(main_text, page=page)
            for record in req_result.get("measurement_requirements") or []:
                if (
                    record.get("conditional")
                    and conditional_branches
                    and record.get("scope_kind") == "conditional"
                ):
                    # Already represented by the branch; keep main requirements
                    # clean if the sentence was purely conditional.
                    continue
                record = copy.deepcopy(record)
                record["step_number"] = step_number
                record["execution_step"] = step_number
                record["base_circuit"] = current_base_ref
                record["source_parameters_at_step"] = copy.deepcopy(working_source)
                record["active_components_at_step"] = copy.deepcopy(working_components)
                step_requirements.append(record)
            for record in req_result.get("non_numeric_tasks") or []:
                record = copy.deepcopy(record)
                record["step_number"] = step_number
                record["execution_step"] = step_number
                record["base_circuit"] = current_base_ref
                step_non_numeric.append(record)
        # Repeat references: clone measurement requirements from referenced
        # steps (or previous measurement step).
        repeat_dependency = next(
            (dep for dep in dependencies if dep.get("type") in ("repeat_steps", "repeat_previous_measurement")),
            None,
        )
        repeated_requirements = []
        if repeat_dependency and (
            repeat_dependency.get("type") == "repeat_steps"
            and repeat_dependency.get("steps")
            or repeat_dependency.get("type") == "repeat_previous_measurement"
        ):
            target_steps = repeat_dependency.get("steps")
            if not target_steps:
                # most recent prior step with measurement requirements
                prior_measurement_steps = [
                    number
                    for number, state_info in processed_steps.items()
                    if state_info.get("measurement_requirements")
                ]
                target_steps = (
                    [max(prior_measurement_steps)]
                    if prior_measurement_steps
                    else []
                )
            if repeat_dependency.get("type") == "repeat_previous_measurement":
                repeat_dependency["steps"] = list(target_steps)
                repeat_dependency["target_steps"] = list(target_steps)
            for target_step in target_steps:
                referenced = processed_steps.get(int(target_step))
                if not referenced:
                    continue
                repeat_for_each = None
                for_each_dep = next(
                    (dep for dep in dependencies if dep.get("type") == "repeat_for_each"),
                    None,
                )
                if for_each_dep:
                    repeat_for_each = for_each_dep.get("parameter")
                for requirement in referenced.get("measurement_requirements") or []:
                    if requirement.get("repeated_for_each") is not None and repeat_for_each is None:
                        # Keep original repeated records clean.
                        pass
                    clone = _clone_requirement_for_repeat(
                        requirement,
                        current_step=step_number,
                        current_text=text,
                        page=page,
                        parent_step=int(target_step),
                        repeat_for_each=repeat_for_each,
                    )
                    clone["source_parameters_at_step"] = copy.deepcopy(working_source)
                    clone["active_components_at_step"] = copy.deepcopy(working_components)
                    clone["base_circuit"] = current_base_ref
                    repeated_requirements.append(clone)
        # Repeat for each without explicit step numbers: repeat the previous
        # measurement requirement(s) in a not-yet-enumerated sweep.
        for_each_dependency = next(
            (dep for dep in dependencies if dep.get("type") == "repeat_for_each"),
            None,
        )
        if for_each_dependency and not repeated_requirements:
            prior_measurement_steps = [
                number
                for number, state_info in processed_steps.items()
                if state_info.get("measurement_requirements")
            ]
            target_steps = (
                [max(prior_measurement_steps)] if prior_measurement_steps else []
            )
            for target_step in target_steps:
                referenced = processed_steps.get(target_step)
                for requirement in referenced.get("measurement_requirements") or []:
                    clone = _clone_requirement_for_repeat(
                        requirement,
                        current_step=step_number,
                        current_text=text,
                        page=page,
                        parent_step=int(target_step),
                        repeat_for_each=for_each_dependency.get("parameter"),
                    )
                    clone["requires_instructor_confirmation"] = True
                    clone["repeated_for_each"] = for_each_dependency.get("parameter")
                    clone["source_parameters_at_step"] = copy.deepcopy(working_source)
                    clone["active_components_at_step"] = copy.deepcopy(working_components)
                    clone["base_circuit"] = current_base_ref
                    repeated_requirements.append(clone)
        step_requirements.extend(repeated_requirements)

        # Preserve previous non-numeric tasks? No: tasks belong to their step;
        # each step records only tasks requested in that step (repeat steps
        # clone measurement requirements, comparisons remain explicit).
        # Compute component changed info from working states relative to
        # previous step for restored state reporting.
        if restored_settings or restored_components:
            pass
        # Determine step warnings/constraints from scope.
        step_warnings = []
        for warning in scope.get("warnings") or []:
            step_warnings.append(
                {
                    **warning,
                    "source_page": page,
                    "source_text": text,
                    "figure_ref": current_base_ref,
                }
            )
        all_warnings.extend(step_warnings)
        # Step-level unresolved dependencies.
        step_unresolved = [
            dep
            for dep in dependencies
            if dep.get("requires_instructor_confirmation")
            or not dep.get("resolved", True)
        ]
        # Conditional branch requirement confirmation also means the step
        # requires instructor review, but no branch is auto-applied.
        requires_confirmation = bool(
            step_unresolved
            or unresolved_actions
            or restore_unresolved
            or conditional_branches
            or any(
                clause.get("requires_instructor_confirmation")
                for clause in (scope.get("clauses") or [])
                if clause.get("scope_kind") not in ("operative",)
            )
            and scope.get("scope_kind") not in ("comparative",)
        )
        # Avoid marking pure task/design/discussion steps as instructor
        # confirmation unless they carry unresolved scope markers.
        if scope.get("scope_kind") in ("comparison", "design", "discussion"):
            requires_confirmation = bool(step_unresolved or unresolved_actions)
        step_ambiguity = None
        if step_unresolved:
            step_ambiguity = step_unresolved[0].get("reason") or step_unresolved[0].get(
                "type"
            )
        elif unresolved_actions:
            step_ambiguity = unresolved_actions[0].get("ambiguity_reason") or "unresolved_modification"
        elif conditional_branches:
            step_ambiguity = conditional_branches[0].get("ambiguity_reason")
        elif restore_unresolved:
            step_ambiguity = restore_unresolved[0].get("reason")
        step_confidence = (
            0.6
            if requires_confirmation
            else 0.92
        )
        scope_kind_for_step = (
            "conditional"
            if conditional_branches and not operative_clauses
            else scope.get("scope_kind") or "operative"
        )
        step_evidence = dc.make_evidence(
            page,
            text,
            current_base_ref,
            "experiment_step",
            step_confidence,
            step_ambiguity,
            requires_confirmation,
        )
        step_confidence_profile = dc.make_confidence_profile(
            explicit=0.92 if not requires_confirmation else 0.9,
            derived=0.86 if inherited_settings else None,
            ambiguous=0.6 if requires_confirmation else None,
            conflicting=None,
            overall=step_confidence,
            method="experiment_step",
        )
        # Assemble step state and top-level mirrors.
        preserved_components = {}
        for target in scope.get("preserved_targets") or []:
            if target in working_components:
                preserved_components[target] = working_components[target]
            elif target in previous_step_state.get("active_components", {}):
                preserved_components[target] = previous_step_state[
                    "active_components"
                ][target]
        step_record = {
            "step": step_number,
            "number": step_number,
            "id": f"step:{step_number}",
            "text": text,
            "source_page": page,
            "source_text": text,
            "page": page,
            "line": step.get("line"),
            "order": step.get("order"),
            "kind": "experiment_step",
            "base_circuit": current_base_ref,
            "base_circuit_key": current_base_key,
            "base_circuit_changed": bool(base_changed),
            "active_components": copy.deepcopy(working_components),
            "component_states": copy.deepcopy(working_component_states),
            "source_parameters": copy.deepcopy(working_source),
            "inherited_settings": copy.deepcopy(inherited_settings),
            "changed_settings": copy.deepcopy(changed_settings),
            "restored_settings": copy.deepcopy(restored_final),
            "restoration_details": copy.deepcopy(restore_details),
            "restored_components": copy.deepcopy(restored_components),
            "changed_components": copy.deepcopy(applied_electrical["changed_components"]),
            "modifications": copy.deepcopy(applied_electrical["applied_actions"]),
            "electrical_modifications": copy.deepcopy(electrical_actions),
            "unresolved_actions": copy.deepcopy(unresolved_actions),
            "measurement_requirements": copy.deepcopy(step_requirements),
            "non_numeric_tasks": copy.deepcopy(step_non_numeric),
            "dependencies": copy.deepcopy(dependencies),
            "conditional_branches": copy.deepcopy(conditional_branches),
            "scope_kind": scope_kind_for_step,
            "scope_kinds": list(scope.get("scope_kinds") or []),
            "preserved_targets": list(scope.get("preserved_targets") or []),
            "preserved_components": copy.deepcopy(preserved_components),
            "preserved_settings": (
                copy.deepcopy(inherited_settings)
                if any(dep.get("type") == "keep_other_parameters_constant" for dep in dependencies)
                else {}
            ),
            "warnings": copy.deepcopy(step_warnings),
            "unresolved_dependencies": copy.deepcopy(step_unresolved),
            "restore_unresolved": copy.deepcopy(restore_unresolved),
            "instructor_confirmation": bool(requires_confirmation),
            "requires_instructor_confirmation": bool(requires_confirmation),
            "ambiguity_reason": step_ambiguity,
            "confidence": step_confidence,
            "confidence_profile": step_confidence_profile,
            "evidence_type": step_evidence["evidence_type"],
            "figure_ref": current_base_ref,
            "evidence": [step_evidence],
        }
        dc.ensure_evidence_fields(step_record, [step_evidence])
        # Also expose the full state under ``state`` for callers that prefer
        # the explicit state container.
        step_record["state"] = {
            "step": step_number,
            "base_circuit": step_record["base_circuit"],
            "active_components": copy.deepcopy(working_components),
            "component_states": copy.deepcopy(working_component_states),
            "source_parameters": copy.deepcopy(working_source),
            "inherited_settings": copy.deepcopy(inherited_settings),
            "changed_settings": copy.deepcopy(changed_settings),
            "restored_settings": copy.deepcopy(restored_final),
            "measurement_requirements": copy.deepcopy(step_requirements),
            "non_numeric_tasks": copy.deepcopy(step_non_numeric),
            "dependencies": copy.deepcopy(dependencies),
            "conditional_branches": copy.deepcopy(conditional_branches),
            "warnings": copy.deepcopy(step_warnings),
            "instructor_confirmation": bool(requires_confirmation),
            "requires_instructor_confirmation": bool(requires_confirmation),
            "evidence": [copy.deepcopy(step_evidence)],
        }
        steps_output.append(step_record)
        processed_steps[step_number] = {
            "measurement_requirements": copy.deepcopy(step_requirements),
            "non_numeric_tasks": copy.deepcopy(step_non_numeric),
            "source_parameters": copy.deepcopy(working_source),
            "active_components": copy.deepcopy(working_components),
        }
        all_numeric_requirements.extend(step_requirements)
        all_non_numeric_tasks.extend(step_non_numeric)
        all_modifications.extend(applied_electrical["applied_actions"])
        all_warnings.extend(step_warnings)
        # Prepare state for next step (all copies; original untouched).
        previous_step_state = {
            "active_components": copy.deepcopy(working_components),
            "component_states": copy.deepcopy(working_component_states),
            "source_parameters": copy.deepcopy(working_source),
            "measurement_requirements": copy.deepcopy(step_requirements),
            "non_numeric_tasks": copy.deepcopy(step_non_numeric),
            "base_circuit": current_base_ref,
        }
        # Keep original snapshot's source_state immutable.
        if base_changed and current_base_key in original_circuits:
            if not original_circuits[current_base_key].get("source_state"):
                original_circuits[current_base_key]["source_state"] = copy.deepcopy(
                    initial_baseline
                )

    # If a base circuit was constructed and later source baseline is captured
    # from the first drive step, expose the original source baseline snapshot
    # separately from the final state.
    original_base = {
        "base_circuit": current_base_ref,
        "base_circuit_key": current_base_key,
        "components": copy.deepcopy(
            original_circuits.get(current_base_key, {}).get("components")
            or original_components
        ),
        "source_parameters": copy.deepcopy(initial_baseline),
        "immutable": True,
    }
    final_state = (
        copy.deepcopy(steps_output[-1]["state"]) if steps_output else {
            "base_circuit": current_base_ref,
            "active_components": copy.deepcopy(active_components),
            "source_parameters": copy.deepcopy(source_parameters),
            "measurement_requirements": [],
            "non_numeric_tasks": [],
            "dependencies": [],
            "conditional_branches": [],
            "inherited_settings": {},
            "changed_settings": {},
            "restored_settings": {},
            "instructor_confirmation": False,
            "evidence": [],
        }
    )
    # Ensure step state evidence copies keep full fields (already complete).
    discussion_tasks = [
        task for task in all_non_numeric_tasks if task.get("task_kind") == "discussion"
    ]
    comparison_tasks = [
        task for task in all_non_numeric_tasks if task.get("task_kind") == "comparison"
    ]
    design_tasks = [
        task for task in all_non_numeric_tasks if task.get("task_kind") == "design"
    ]
    return {
        "kind": "experiment_sequence",
        "steps": steps_output,
        "original_circuit": original_base,
        "original_circuits": copy.deepcopy(original_circuits),
        "final_state": final_state,
        "measurement_requirements": copy.deepcopy(all_numeric_requirements),
        "non_numeric_tasks": copy.deepcopy(all_non_numeric_tasks),
        "discussion_tasks": copy.deepcopy(discussion_tasks),
        "comparison_tasks": copy.deepcopy(comparison_tasks),
        "design_tasks": copy.deepcopy(design_tasks),
        "dependencies": copy.deepcopy(all_dependencies),
        "conditional_branches": copy.deepcopy(all_conditional_branches),
        "electrical_modifications": copy.deepcopy(all_modifications),
        "explicit_warnings": copy.deepcopy(all_warnings),
        "unresolved_dependencies": copy.deepcopy(all_unresolved),
        "counts": {
            "steps": len(steps_output),
            "measurement_requirements": len(all_numeric_requirements),
            "non_numeric_tasks": len(all_non_numeric_tasks),
            "dependencies": len(all_dependencies),
            "conditional_branches": len(all_conditional_branches),
            "modifications": len(all_modifications),
            "warnings": len(all_warnings),
            "unresolved_dependencies": len(all_unresolved),
        },
        "evidence_fields": list(dc.EVIDENCE_FIELDS),
        "document_context": document_result,
    }


def extract_experiment_sequence(source, **kwargs):
    return analyze_experiment_sequence(source, **kwargs)


analyze_sequence = analyze_experiment_sequence
extract_sequence_steps = extract_experiment_sequence

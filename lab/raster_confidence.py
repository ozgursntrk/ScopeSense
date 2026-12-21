"""Raw recognition confidence calibration and separate automatic-use policy.

Raw recognition confidence stays on each pin/symbol entry.  Automatic-use
decisions are deliberately stored in separate fields so a benchmark cannot
claim high-confidence wrong pins were absent merely by lowering a cap or
changing an acceptance threshold.
"""

from __future__ import annotations

from collections import Counter, defaultdict

POLICY_VERSION = "phase3-conservative-v1"
DEFAULT_POLICY = {
    "version": POLICY_VERSION,
    "min_symbol_confidence": 0.55,
    "min_pin_confidence": 0.55,
    "require_status_ok": True,
    "reject_uncertain_symbol": True,
}
DEFAULT_THRESHOLDS = (0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95)


def policy_decision(symbol_entry, pin_name=None, policy=None):
    """Return a policy decision while leaving raw confidence untouched."""
    rules = dict(DEFAULT_POLICY)
    if isinstance(policy, dict):
        rules.update(policy)
    reasons = []
    if not isinstance(symbol_entry, dict):
        return {
            "accepted": False,
            "policy_version": rules["version"],
            "reasons": ["symbol entry missing"],
            "raw_confidence": None,
        }
    status = symbol_entry.get("status")
    if rules.get("require_status_ok", True) and status != "ok":
        reasons.append(f"symbol status is {status!r}")
    symbol_conf = float(symbol_entry.get("confidence", 0.0) or 0.0)
    if symbol_conf < float(rules["min_symbol_confidence"]):
        reasons.append(
            f"symbol confidence {symbol_conf:.3f} < {float(rules['min_symbol_confidence']):.3f}"
        )
    raw_conf = symbol_conf
    pin_ok = True
    if pin_name is not None:
        pin = (symbol_entry.get("pins") or {}).get(pin_name)
        if not isinstance(pin, dict):
            pin_ok = False
            reasons.append(f"pin {pin_name!r} missing")
        else:
            raw_conf = float(pin.get("confidence", 0.0) or 0.0)
            if raw_conf < float(rules["min_pin_confidence"]):
                reasons.append(
                    f"pin confidence {raw_conf:.3f} < {float(rules['min_pin_confidence']):.3f}"
                )
    accepted = not reasons and pin_ok
    return {
        "accepted": bool(accepted),
        "policy_version": rules["version"],
        "reasons": reasons,
        "raw_confidence": round(float(raw_conf), 4),
    }


def annotate_pin_result(result, policy=None):
    """Attach separate auto-use fields to a recognize_pins() result."""
    if not isinstance(result, dict):
        return result
    rules = dict(DEFAULT_POLICY)
    if isinstance(policy, dict):
        rules.update(policy)
    result["policy_version"] = rules["version"]
    result["auto_use_policy"] = {
        "version": rules["version"],
        "min_symbol_confidence": float(rules["min_symbol_confidence"]),
        "min_pin_confidence": float(rules["min_pin_confidence"]),
        "require_status_ok": bool(rules.get("require_status_ok", True)),
    }
    symbols = result.get("symbols")
    if not isinstance(symbols, dict):
        return result
    for entry in symbols.values():
        if not isinstance(entry, dict):
            continue
        symbol_decision = policy_decision(entry, None, rules)
        entry["policy_accepted"] = symbol_decision["accepted"]
        entry["policy_reasons"] = list(symbol_decision["reasons"])
        for pin_name, pin in (entry.get("pins") or {}).items():
            if not isinstance(pin, dict):
                continue
            pin_decision = policy_decision(entry, pin_name, rules)
            pin["raw_confidence"] = pin_decision["raw_confidence"]
            pin["policy_accepted"] = pin_decision["accepted"]
            if pin_decision["reasons"]:
                pin["policy_reasons"] = list(pin_decision["reasons"])
            else:
                pin.pop("policy_reasons", None)
    return result


def _bin_index(confidence, bins):
    if confidence >= 1.0:
        return bins - 1
    if confidence < 0.0:
        return 0
    return min(bins - 1, max(0, int(confidence * bins)))


def calibration_report(
    pin_records,
    polarity_records=None,
    *,
    bins=10,
    thresholds=DEFAULT_THRESHOLDS,
    policy=None,
):
    """Compute distribution, reliability, Brier/ECE and coverage metrics.

    ``pin_records`` items carry at least ``confidence`` and ``correct``; an
    optional ``accepted`` boolean records the separate policy decision.  If it
    is absent, acceptance is derived with ``policy_decision`` thresholds from
    the supplied threshold.  ``polarity_records`` items carry ``actual`` and
    ``predicted`` labels (``None`` for missing).
    """
    rules = dict(DEFAULT_POLICY)
    if isinstance(policy, dict):
        rules.update(policy)
    records = [record for record in (pin_records or []) if isinstance(record, dict)]
    n = len(records)
    if n == 0:
        return {
            "n": 0,
            "accuracy": 0.0,
            "mean_confidence": 0.0,
            "brier_score": 0.0,
            "expected_calibration_error": 0.0,
            "max_calibration_error": 0.0,
            "reliability_bins": [],
            "confidence_distribution": [],
            "coverage_accuracy": [],
            "accepted": {
                "n": 0,
                "coverage": 0.0,
                "accuracy": 0.0,
                "wrong_accepted": 0,
                "correct_accepted": 0,
                "false_accept_rate": 0.0,
            },
            "raw_high_confidence_wrong": 0,
            "polarity_confusion": {},
            "polarity_missing": 0,
            "polarity_wrong": 0,
        }
    confidences = [max(0.0, min(1.0, float(record.get("confidence", 0.0) or 0.0))) for record in records]
    corrects = [1 if record.get("correct") else 0 for record in records]
    accuracy = sum(corrects) / n
    mean_conf = sum(confidences) / n
    brier = sum((conf - correct) ** 2 for conf, correct in zip(confidences, corrects)) / n
    bins = max(2, int(bins))
    bin_records = [[] for _ in range(bins)]
    for conf, correct in zip(confidences, corrects):
        bin_records[_bin_index(conf, bins)].append((conf, correct))
    reliability = []
    ece = 0.0
    mce = 0.0
    for index, items in enumerate(bin_records):
        low = index / bins
        high = (index + 1) / bins
        count = len(items)
        if count:
            bin_conf = sum(item[0] for item in items) / count
            bin_acc = sum(item[1] for item in items) / count
            gap = abs(bin_conf - bin_acc)
            ece += (count / n) * gap
            mce = max(mce, gap)
        else:
            bin_conf = 0.0
            bin_acc = 0.0
        reliability.append(
            {
                "low": round(low, 3),
                "high": round(high, 3),
                "count": count,
                "coverage": round(count / n, 4),
                "mean_confidence": round(bin_conf, 4),
                "accuracy": round(bin_acc, 4),
                "gap": round(abs(bin_conf - bin_acc), 4),
            }
        )
    distribution = []
    for index in range(bins):
        low, high = index / bins, (index + 1) / bins
        count = sum(1 for conf in confidences if _bin_index(conf, bins) == index)
        distribution.append(
            {
                "low": round(low, 3),
                "high": round(high, 3),
                "count": count,
                "fraction": round(count / n, 4),
            }
        )
    coverage_curve = []
    for threshold in thresholds:
        accepted = [
            (conf, correct)
            for conf, correct in zip(confidences, corrects)
            if conf >= float(threshold)
        ]
        count = len(accepted)
        accuracy_t = sum(item[1] for item in accepted) / count if count else 0.0
        coverage_curve.append(
            {
                "threshold": round(float(threshold), 3),
                "accepted": count,
                "coverage": round(count / n, 4),
                "accuracy": round(accuracy_t, 4),
                "wrong_accepted": sum(1 for _, correct in accepted if not correct),
            }
        )
    accepted_flags = []
    for record, conf in zip(records, confidences):
        if "accepted" in record:
            accepted_flags.append(bool(record["accepted"]))
        else:
            accepted_flags.append(conf >= float(rules["min_pin_confidence"]))
    accepted_count = sum(1 for flag in accepted_flags if flag)
    accepted_correct = sum(
        1 for flag, correct in zip(accepted_flags, corrects) if flag and correct
    )
    accepted_wrong = sum(
        1 for flag, correct in zip(accepted_flags, corrects) if flag and not correct
    )
    raw_high_conf_wrong = sum(
        1
        for conf, correct in zip(confidences, corrects)
        if conf >= 0.8 and not correct
    )
    polarity_records = [item for item in (polarity_records or []) if isinstance(item, dict)]
    confusion = defaultdict(Counter)
    missing = 0
    wrong_polarity = 0
    for item in polarity_records:
        actual = item.get("actual")
        predicted = item.get("predicted")
        actual_key = "missing" if actual is None else str(actual)
        predicted_key = "missing" if predicted is None else str(predicted)
        confusion[actual_key][predicted_key] += 1
        if actual is not None:
            if predicted is None:
                missing += 1
            elif predicted != actual:
                wrong_polarity += 1
    confusion_json = {
        actual: dict(sorted(predicted.items()))
        for actual, predicted in sorted(confusion.items())
    }
    return {
        "n": n,
        "accuracy": round(accuracy, 4),
        "mean_confidence": round(mean_conf, 4),
        "brier_score": round(brier, 5),
        "expected_calibration_error": round(ece, 5),
        "max_calibration_error": round(mce, 5),
        "reliability_bins": reliability,
        "confidence_distribution": distribution,
        "coverage_accuracy": coverage_curve,
        "accepted": {
            "n": accepted_count,
            "coverage": round(accepted_count / n, 4),
            "accuracy": round(accepted_correct / accepted_count, 4) if accepted_count else 0.0,
            "wrong_accepted": accepted_wrong,
            "correct_accepted": accepted_correct,
            "false_accept_rate": round(accepted_wrong / accepted_count, 4) if accepted_count else 0.0,
            "policy_version": rules["version"],
            "min_pin_confidence": float(rules["min_pin_confidence"]),
        },
        "raw_high_confidence_wrong": raw_high_conf_wrong,
        "polarity_confusion": confusion_json,
        "polarity_missing": missing,
        "polarity_wrong": wrong_polarity,
        "polarity_n": len(polarity_records),
    }


def policy_accepts_pin(symbol_entry, pin_name, policy=None):
    return policy_decision(symbol_entry, pin_name, policy)["accepted"]

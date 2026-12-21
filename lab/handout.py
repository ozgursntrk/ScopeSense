"""Whole-handout import: every circuit, measurement table and pre-lab question in one pass.

Gemini reads the handout and proposes circuits. It never supplies an expected value:
readings and questions that name a metric are answered by SPICE when the draft is saved.
"""

import math

from . import assistant
from .schematic import svg
from .spice import AT_FREQUENCY, UNITS, SpiceRunner, circuit, expected

MAX_CIRCUITS = 28
MAX_BYTES = 12 * 1024 * 1024


def import_handout(raw, progress=None, *, quality="accurate", provider="gemini"):
    from .handout_reader import read

    if provider == "openai_compat":
        if not assistant.openai_compat_enabled():
            raise ValueError(
                "External vision provider is not configured. Set ENABLE_OPENAI_COMPAT=1, "
                "OPENAI_COMPAT_URL, OPENAI_COMPAT_KEY and OPENAI_COMPAT_MODEL."
            )
    elif not assistant.cloud_enabled():
        raise ValueError("This option needs Gemini. Choose offline import or configure Gemini.")
    if len(raw) > MAX_BYTES:
        raise ValueError("Upload a handout of 12 MB or less.")
    pages = assistant.page_text(raw) if raw.startswith(b"%PDF") else []
    model_label = (
        "external vision"
        if provider == "openai_compat"
        else {"pro": "Gemini Pro", "fast": "Gemini Flash Lite"}.get(quality, "Gemini Flash")
    )
    if progress:
        progress(
            f"Reading {len(pages)} pages with {model_label}"
            if pages
            else f"Reading image with {model_label}"
        )
    data = read(raw, pages, progress=progress, quality=quality, provider=provider)
    method = (
        "Whole handout (External Vision)"
        if provider == "openai_compat"
        else f"Whole handout ({model_label})"
    )
    out = assemble(data, pages, progress, method=method)
    from .handout_reader import needs_visual_repair, repair_failed

    if out.get("circuits") and any(needs_visual_repair(c) for c in out["circuits"]):
        out["circuits"] = repair_failed(
            raw, pages, out["circuits"], progress=progress, quality=quality, provider=provider
        )
    return out


def assemble(data, pages, progress=None, method="Whole handout (Gemini)"):
    from concurrent.futures import ThreadPoolExecutor

    from .experiment_cases import group, seq
    from .handout_reader import count_mismatch, outline

    if isinstance(data, list):
        # Some models wrap one or more sections in an array.
        merged = {"steps": [], "circuits": []}
        for block in data:
            if not isinstance(block, dict):
                continue
            offset = len(merged["circuits"])
            for step in seq(block.get("steps")):
                if isinstance(step, dict):
                    ref = step.get("circuit")
                    merged["steps"].append(
                        {**step, "circuit": offset + ref if type(ref) is int and ref > 0 else 0}
                    )
            merged["circuits"].extend([block] if "netlist" in block else seq(block.get("circuits")))
        data = merged
    if not isinstance(data, dict):
        raise ValueError("No readable response. Try a smaller page range.")
    found = seq(data.get("circuits"))
    groups, indices = group(found[:MAX_CIRCUITS])
    warnings = []
    if len(found) > MAX_CIRCUITS:
        warnings.append(
            f"Review the first {MAX_CIRCUITS} results and use a page range for later circuits."
        )
    steps = []
    for task in seq(data.get("steps"))[:80]:
        if not isinstance(task, dict):
            continue
        n = task.get("page")
        idx = indices.get(task.get("circuit")) if type(task.get("circuit")) is int else None
        title = text(task.get("title"), 160)
        if idx and count_mismatch(title, groups[idx - 1]["netlist"]):
            msg = f"Check the transistor count for “{title}”. The proposed circuit does not match."
            warnings.append(msg)
            groups[idx - 1]["uncertainties"].insert(0, msg)
            idx = None
        steps.append(
            {
                "title": title,
                "page": n if type(n) is int and 1 <= n <= len(pages) else None,
                "circuit": idx,
            }
        )
    if not groups and not steps:
        raise ValueError(
            "No complete circuit found. Read a smaller range or enter a netlist manually."
        )
    headings = outline(pages)
    for heading in headings:
        if heading["title"].startswith("Experiment ") and any(
            s["title"].startswith("Procedure ") for s in headings
        ):
            continue
        if not any(s["page"] == heading["page"] for s in steps):
            steps.append({**heading, "circuit": None})
    steps.sort(key=lambda s: s.get("page") or 999)
    for i, c in enumerate(groups, 1):
        c["steps"] = [s for s in steps if s.get("circuit") == i]
    drafts = []
    if progress:
        progress(f"Checking {len(groups)} circuits with ngspice")
    if groups:
        with ThreadPoolExecutor(max_workers=3) as pool:
            for item in pool.map(review, groups):
                drafts.append(item)
                if progress:
                    progress(f"Checked {len(drafts)} of {len(groups)} circuits")
    return {
        "method": method,
        "circuits": drafts,
        "steps": steps,
        "pages": pages,
        "source": "\n".join(pages)[:60000],
        "warnings": warnings,
    }


def _merge_graph_issues(*groups):
    merged = []
    seen = set()
    for group in groups:
        if not isinstance(group, list):
            continue
        for issue in group:
            if not isinstance(issue, dict):
                continue
            message = str(issue.get("message") or "").strip()
            if not message:
                continue
            key = (
                str(issue.get("kind") or ""),
                message,
                str(issue.get("component") or ""),
            )
            if key in seen:
                continue
            seen.add(key)
            merged.append(issue)
    return merged


def _add_warnings(result, messages):
    warnings = result.get("warnings")
    if not isinstance(warnings, list):
        if isinstance(warnings, (tuple, set)):
            warnings = list(warnings)
        elif warnings in (None, ""):
            warnings = []
        else:
            warnings = [str(warnings)]
    for message in messages or []:
        text_message = str(message or "").strip()
        if text_message and text_message not in warnings:
            warnings.append(text_message)
    result["warnings"] = warnings


def _render_netlist_svg(netlist):
    """Safe netlist-driven fallback drawing that never depends on the graph."""
    if isinstance(netlist, (list, tuple)):
        netlist = "\n".join(str(row) for row in netlist)
    if not isinstance(netlist, str) or not netlist.strip():
        return ""
    try:
        from .ladder import svg as ladder_svg
        from .schematics_general import general_svg
        from .spice import parse

        try:
            rows = parse(netlist)
            from .schematic import svg as netlist_svg

            drawing = netlist_svg(netlist)
            if drawing:
                return drawing
        except (TypeError, ValueError):
            rows = parse(netlist, allow_missing=True)
        return ladder_svg(rows) or general_svg(rows) or ""
    except Exception:
        return ""


def _existing_safe_svg(result):
    existing = result.get("svg")
    if not isinstance(existing, str) or not existing.strip():
        return ""
    old_views = result.get("views")
    if isinstance(old_views, dict) and any(
        isinstance(value, str) and existing == value for value in old_views.values()
    ):
        return ""
    return existing


def _apply_graph_views(item, result):
    graph = item.get("graph") if isinstance(item, dict) else None
    if graph is None and (not isinstance(item, dict) or "graph" not in item):
        return result
    if graph is None:
        return result
    from .graph_audit import audit_graph

    try:
        audit = audit_graph(graph, result.get("netlist"))
    except Exception as ex:  # Never let a malformed graph crash review or look verified.
        audit = {
            "status": "invalid",
            "usable": False,
            "graph": None,
            "issues": [
                {
                    "kind": "invalid_graph",
                    "message": f"Graph data is malformed and could not be audited: {str(ex)[:160]}",
                    "severity": "warn",
                }
            ],
            "warnings": [f"Graph data is malformed and could not be audited: {str(ex)[:160]}"],
            "report": None,
        }
    if audit.get("status") == "absent":
        return result
    if audit.get("usable"):
        effective = audit.get("graph")
        try:
            from .graph_svg import graph_issues, graph_views

            rendered_issues = graph_issues(effective)
            views = graph_views(effective)
            if not isinstance(views, dict):
                raise ValueError("Graph views could not be rendered.")
        except Exception:
            issue = {
                "kind": "invalid_graph",
                "message": "Graph geometry could not be rendered safely; the source view was withheld.",
                "severity": "warn",
            }
            audit = {
                "status": "invalid",
                "usable": False,
                "graph": None,
                "issues": [issue],
                "warnings": [issue["message"]],
                "report": audit.get("report"),
            }
        else:
            result["graph"] = effective
            if isinstance(result.get("input"), dict):
                # Keep the original extracted graph in the review input so a
                # later recheck continues comparing edits against the source.
                result["input"]["graph"] = graph
            combined_issues = _merge_graph_issues(rendered_issues, audit.get("issues"))
            result["graph_issues"] = combined_issues
            if audit.get("issues"):
                result["check"] = True
                _add_warnings(
                    result,
                    [issue.get("message") for issue in combined_issues if isinstance(issue, dict)],
                )
            result["views"] = views
            result["svg"] = (
                views.get("reconstructed") or views.get("optimized") or result.get("svg")
            )
            return result
    # Mismatch or invalid graph: never keep stale graph-derived pin data or the
    # reconstructed source view.  The manually edited netlist stays untouched
    # and a safe netlist-driven optimized view is retained when available.
    if isinstance(result.get("input"), dict) and "graph" not in result["input"]:
        result["input"]["graph"] = graph
    result.pop("graph", None)
    issues = audit.get("issues") if isinstance(audit.get("issues"), list) else []
    result["graph_issues"] = _merge_graph_issues(issues)
    result["check"] = True
    _add_warnings(result, audit.get("warnings") or [])
    safe_svg = _existing_safe_svg(result) or _render_netlist_svg(result.get("netlist"))
    if safe_svg:
        result["views"] = {"optimized": safe_svg}
        result["svg"] = safe_svg
    else:
        result.pop("views", None)
        result.pop("svg", None)
    result.setdefault("graph_issues", [])
    return result


def review(item):
    from .experiment_cases import prepare, probe_choices, run_variants, seq, unknowns

    item = prepare(item)
    missing = unknowns(item["netlist"], item["config"])
    try:
        result = draft(item, "", [], [], repair=False)
    except (TypeError, ValueError, KeyError, AttributeError, IndexError, OverflowError):
        result = {
            "title": text(item.get("title"), 120),
            "figure": text(item.get("figure"), 80),
            "page": item.get("page"),
            "netlist": item["netlist"],
            "config": item["config"],
            "ok": False,
            "summary": "",
            "questions": [],
            "readings": default(),
            "warnings": ["Incomplete model output. Review the component rows."],
        }
    result["missing"] = missing
    result["choices"] = probe_choices(item["netlist"])
    result["input"] = {
        k: item[k]
        for k in (
            "title",
            "summary",
            "netlist",
            "config",
            "readings",
            "questions",
            "uncertainties",
            "figure",
            "page",
            "variants",
            "steps",
            "graph",
        )
        if k in item
    }
    if missing:
        result["ok"] = False
        result["config"] = item["config"]
        result.pop("simulation", None)
        result.pop("svg", None)
        result["warnings"] = [
            "Not simulated. Enter missing values and verify the probes.",
            *item["uncertainties"],
        ]
    from .experiment_cases import wiring_warnings

    try:
        checks = wiring_warnings(result["netlist"])
        if not result["ok"]:
            from .ladder import svg as ladder_svg
            from .schematics_general import general_svg
            from .spice import parse

            rows = parse(result["netlist"], allow_missing=True)
            result["svg"] = ladder_svg(rows) or general_svg(rows)
    except ValueError:
        checks = []
    if checks:
        result["check"] = True
        result["wiring_issues"] = checks
        result["warnings"] = checks + result["warnings"]
    try:
        from .electrical_audit import audit_circuit

        electrical = audit_circuit(
            result["netlist"], result.get("config"), result.get("simulation")
        )
        electrical_warnings = [
            message
            for message in (electrical.get("warnings") or [])
            if isinstance(message, str) and message.strip()
        ]
    except Exception:
        electrical_warnings = []
    if electrical_warnings:
        result["check"] = True
        _add_warnings(result, electrical_warnings)
    if not result["ok"]:
        return _apply_graph_views(item, result)
    cfg = result["config"]
    from .experiment_cases import diagnostics

    issues = diagnostics(result["netlist"], cfg)
    sim_ee = (result.get("simulation") or {}).get("ee") or {}
    issues.extend(sim_ee.get("notes") or [])
    if issues or result["warnings"]:
        result["check"] = True
        result["warnings"].extend(issues)
    cfg["steps"] = [
        {"page": s.get("page"), "title": text(s.get("title"), 160)}
        for s in seq(item.get("steps"))
        if isinstance(s, dict)
    ]
    graded = {q["text"] for q in result["questions"]}
    cfg["discussion"] = [
        text(q.get("text"), 500)
        for q in item["questions"]
        if isinstance(q, dict) and q.get("text") and q.get("text") not in graded
    ][:25]
    if item["variants"]:
        try:
            prior = len(result["warnings"])
            variants = run_variants(
                result["netlist"], cfg, item["variants"], warnings=result["warnings"]
            )
            if len(result["warnings"]) != prior:
                result["check"] = True
            cfg["variants"] = [{"label": v["label"], "values": v["values"]} for v in variants]
            result["comparisons"] = [
                {
                    "label": v["label"],
                    **{k: v["simulation"][k] for k in ("dc", "vpp", "gain", "phase")},
                }
                for v in variants
            ]
            initial = list(result["readings"])
            for i, variant in enumerate(variants, 1):
                for row in initial:
                    if len(result["readings"]) >= 30:
                        result["warnings"].append(
                            "Measurement form limited to 30 entries. Additional settings are retained."
                        )
                        return _apply_graph_views(item, result)
                    result["readings"].append(
                        {**row, "setting": i, "label": f"{variant['label']} · {row['label']}"[:90]}
                    )
        except (ValueError, TypeError, KeyError) as ex:
            result["warnings"].append(f"Review extra settings: {ex}")
            result["check"] = True
    return _apply_graph_views(item, result)


def text(value, limit):
    if isinstance(value, list):
        value = "\n".join(map(str, value))
    return str(value or "")[:limit]


def number(value):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


def draft(item, prompt, images, files, *, repair=True):
    """Clean one proposed circuit, repair it once if SPICE rejects it, then simulate it."""
    notes = []
    if repair:
        item = assistant.self_check(
            prompt + f"\n\nOnly return the entry for {text(item.get('figure'), 80)!r}.",
            images,
            item,
            notes,
            files,
        )
    if isinstance(item.get("circuits"), list) and item["circuits"]:
        # A repair answer may come back wrapped like the first reply.
        item = item["circuits"][0] if isinstance(item["circuits"][0], dict) else {}
    net = text(item.get("netlist"), 6000)
    raw_cfg = item.get("config") if isinstance(item.get("config"), dict) else {}
    cfg = {
        k: raw_cfg[k]
        for k in ("source", "output", "frequency", "amplitude", "waveform")
        if raw_cfg.get(k) is not None
    }
    if cfg.get("waveform") not in ("sine", "triangle", "square"):
        cfg["waveform"] = "sine"
    readings = [
        r for r in (item.get("readings") or []) if isinstance(r, dict) and r.get("metric") in UNITS
    ]
    freqs = [f for f in (number(r.get("frequency")) for r in readings) if f]
    drive = number(cfg.get("frequency")) or 1000
    if freqs and not all(drive / 900 <= f <= drive * 900 for f in freqs):
        # The AC sweep spans three decades either side of the drive frequency.
        drive = math.sqrt(min(freqs) * max(freqs))
        notes.append(f"Drive frequency moved to {drive:.4g} Hz so the sweep covers every reading.")
    cfg["frequency"] = drive
    result = {
        "figure": text(item.get("figure"), 80),
        "page": item.get("page") if isinstance(item.get("page"), int) else None,
        "title": text(item.get("title"), 120),
        "summary": text(item.get("summary"), 1200),
        "netlist": net,
        "config": cfg,
        "readings": [],
        "questions": [],
        "warnings": notes,
        "ok": False,
    }
    try:
        circuit(net, cfg)
        sim = SpiceRunner().run(net, cfg)
    except (TypeError, ValueError) as ex:
        notes.append("Not simulated: " + str(ex))
        result["readings"] = [clean_reading(r) for r in readings[:30]] or default()
        return result
    result.update(
        ok=True,
        svg=svg(net),
        simulation={k: sim[k] for k in ("dc", "vpp", "gain", "phase", "ee", "settled") if k in sim},
    )
    for r in readings:
        reading = clean_reading(r)
        try:
            expected(sim, reading["metric"], reading.get("frequency"))
        except (TypeError, ValueError) as ex:
            notes.append(f"Dropped {reading['label']!r}: {ex}")
            continue
        result["readings"].append(reading)
    if len(result["readings"]) > 30:
        notes.append("Kept the first 30 readings.")
        result["readings"] = result["readings"][:30]
    result["readings"] = result["readings"] or default()
    dropped = 0
    for q in item.get("questions") or []:
        question = clean_question(q, sim)
        if question:
            result["questions"].append(question)
        else:
            dropped += 1
    if len(result["questions"]) > 25:
        result["questions"] = result["questions"][:25]
        notes.append("Kept the first 25 questions.")
    if dropped:
        notes.append(
            f"{dropped} question(s) without a numeric target were skipped for grading and kept for discussion."
        )
    notes.extend(text(u, 300) for u in (item.get("uncertainties") or [])[:6])
    return result


def default():
    return [{"metric": "vpp", "label": "Output swing", "tolerance": 5}]


# Near 0 dB or 0° a relative tolerance is far too tight, so these get an absolute floor.
FLOOR = {"gain": 0.5, "phase": 3}


def clean_reading(r):
    reading = {
        "metric": r["metric"],
        "label": text(r.get("label") or r["metric"], 90),
        "tolerance": min(100, max(0.01, number(r.get("tolerance")) or 5)),
        "absolute": min(1e6, number(r.get("absolute")) or FLOOR.get(r["metric"], 0)),
    }
    f = number(r.get("frequency"))
    if f and r["metric"] in AT_FREQUENCY:
        reading["frequency"] = f
    return reading


def clean_question(q, sim):
    """Keep a question only if SPICE can answer it or the handout printed the answer."""
    if not isinstance(q, dict) or not text(q.get("text"), 900).strip():
        return None
    item = {k: text(q.get(k), 900) for k in ("text", "unit", "hint1", "hint2", "solution")}
    import re

    if re.search(
        r"(?i)\b(why|compare|describe|explain|discuss|qualitatively|higher|lower|sketch|derive|how does|how would|"
        r"advantage|disadvantage|effect|happens|proportionality|inverting|redesign|clipping|high or low|"
        r"is it|does it|what happens)\b",
        item["text"],
    ):
        return None
    if isinstance(q.get("metric"), str) and q.get("metric") in UNITS:
        # The model sometimes labels a qualitative question with an unrelated metric.
        # Restrict automatic grading to questions that actually name the measured quantity.
        subjects = {
            "gain": r"gain|db|vout\s*/\s*vin|attenuation",
            "phase": r"phase|shift|delay",
            "vpp": r"vpp|peak[ -]to[ -]peak|swing|amplitude",
            "dc": r"dc|bias|quiescent|operating point",
            "offset": r"offset|average|mean",
            "rms": r"rms",
            "frequency": r"frequency|hz|cutoff|corner|resonant|bandwidth",
        }
        subject = subjects.get(q["metric"])
        if not subject or not re.search(rf"(?i)\b({subject})\b", item["text"]):
            return None
        item["metric"] = q["metric"]
        f = number(q.get("frequency"))
        if f:
            item["frequency"] = f
        try:
            expected(sim, item["metric"], item.get("frequency"))
        except (TypeError, ValueError):
            return None
        item["unit"] = item["unit"] or UNITS[item["metric"]]
        return item
    try:
        item["answer"] = float(q["answer"])
        if not -1e12 <= item["answer"] <= 1e12:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return item

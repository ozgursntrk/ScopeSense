"""Offline handout import. Keep reviewed editions distinct from page inference."""

import re
from hashlib import sha256

from . import assistant
from .bjt_layout import from_page
from .catalog import EDITIONS, RC_HANDOUT, RC_HANDOUT_CRLF, REPORT, match_digest
from .handout import MAX_BYTES, MAX_CIRCUITS
from .spice import MODELS, NUMBER, parse

DAVIS = "ad9568239054f643001367d3958083b0bb23d5bb76949bbc72000cfc907206b1"
WASHINGTON = "05e67d3afbf52b8c5cad2b9611f525581689f5219318c65f0a2fe64026db57df"
SWEEP = (50, 100, 200, 400, 800, 1600, 3200, 6400, 12800)


def filters():
    """UC Davis ENG 100 Lab 2. The final variation is specified in prose."""
    for figure, name, pair in [
        ("Fig. 1", "RL low-pass", "L1 in out 100m\nR1 out 0 1k"),
        ("Fig. 2", "RC low-pass", "R1 in out 1k\nC1 out 0 1u"),
        ("Part C · swapped R and C", "RC high-pass", "C1 in out 1u\nR1 out 0 1k"),
    ]:
        yield {
            "title": f"ENG 100 · {name}",
            "figure": figure,
            "page": 2,
            "summary": "Measure gain in dB and phase in degrees at nine frequencies. The simulated drive is 1 V peak.",
            "netlist": "V1 in 0 0\n" + pair,
            "config": {"frequency": 1000, "amplitude": 1},
            "readings": [
                {"metric": metric, "frequency": f, "label": metric.title()}
                for f in SWEEP
                for metric in ("gain", "phase")
            ],
        }


DIODE_HANDOUT = EDITIONS["ee1"]
BJT_DC_HANDOUT = EDITIONS["ee3dc"]
DIODE_REVIEW_NOTE = (
    "Scoped to page 7 Part 2 step 3: series diode D1 from IN to OUT feeding R1 = 1 kΩ to ground, "
    "driven by a 1 kHz triangle with 5 V peak. DRECT approximates the rectifier. "
    "This is not step 2 (voltage across the diode) or step 4 (sine drive). Other pages are not solved."
)


def reviewed(raw, digest):
    if digest == DAVIS:
        return list(filters())
    if digest == WASHINGTON:
        return [
            {
                "title": "EE-332 · NPN common-emitter stage",
                "page": 2,
                "figure": "Fig. E2.1",
                "summary": "Sweep the collector resistance and inspect the output swing.",
                "netlist": "V1 in 0 0\nVDD vcc 0 15\nR1 in b 100k\nR3 vcc w 5k\nR2 w out 330\nQ1 out b 0 QNPN",
                "config": {"frequency": 60, "amplitude": 3},
                "uncertainties": [
                    "R3 is at its 5 kΩ endpoint. QNPN approximates a 2N3904. The 3 V peak, 60 Hz input is a demo setting."
                ],
            }
        ]
    adapted = []
    for c in match_digest(digest):
        if digest == RC_HANDOUT:
            adapted.append(
                {
                    **c,
                    "figure": "Page 1 · RC low-pass filter",
                    "uncertainties": [c["notes"]],
                    "steps": list(c.get("steps") or []),
                }
            )
        elif digest == DIODE_HANDOUT:
            adapted.append(
                {
                    **c,
                    "figure": "Page 7 · Part 2 step 3 · Series diode",
                    "uncertainties": [DIODE_REVIEW_NOTE, c["notes"]],
                    "steps": [
                        {"page": 7, "title": "Part 2 step 3 · Series diode rectifier"}
                    ],
                }
            )
        elif digest == BJT_DC_HANDOUT:
            manual = list((c.get("config") or {}).get("discussion") or [])
            adapted.append(
                {
                    **c,
                    "figure": "Page 1 Figure 2 · Voltage-divider bias",
                    "uncertainties": [c["notes"]],
                    "steps": list(c.get("steps") or []),
                    "questions": [
                        *c.get("questions", []),
                        *({"text": prompt} for prompt in manual),
                    ],
                }
            )
        else:
            adapted.append(
                {
                    **c,
                    "figure": c.get("figure") or c["course"],
                    "uncertainties": [c["notes"]],
                }
            )
    return adapted


def literal_blocks(text):
    """Only accept contiguous, parser-validated SPICE rows. Never execute directives."""
    group = []
    for line in [*text.splitlines(), ""]:
        fields = line.split()
        # A sentence like "Choose the feedback capacitor ..." also starts with C.
        # Check pin count and the final token before attaching a row to a block.
        if fields and re.fullmatch(r"(?i)[VRCLIDQME]\w+", fields[0]):
            kind = fields[0][0].upper()
            size = {"Q": 5, "M": 6, "E": 6}.get(kind, 4)
            value = fields[-1].replace("µ", "u").replace("μ", "u")
            if len(fields) == size and (
                value.upper() in MODELS
                if kind in "DQM"
                else value == "?" or re.fullmatch(NUMBER, value, re.I)
            ):
                group.append(line.strip())
                continue
        if len(group) >= 2:
            net = "\n".join(group)
            try:
                parts = parse(net, allow_missing=True)
            except ValueError:
                pass
            else:
                if any(k.startswith("V") for k, _, _ in parts):
                    yield net
        group = []


def local_handout(raw, *, vision=False, progress=None, reviewed_only=False):
    if len(raw) > MAX_BYTES or not raw.startswith(b"%PDF"):
        raise ValueError("Choose a PDF of 12 MB or less. Use the single-page reader for images.")
    digest = sha256(raw).hexdigest()
    if digest == RC_HANDOUT_CRLF:
        digest = RC_HANDOUT
    if digest == REPORT:
        raise ValueError("Choose a circuit handout instead of a solution report.")
    if reviewed_only:
        found = reviewed(raw, digest)
        if not found:
            raise ValueError("No reviewed edition found. Choose offline extraction or Gemini.")
        pages = assistant.page_text(raw)
    else:
        found = []
        pages = assistant.page_text(raw)
    method = "Reviewed edition · offline"
    warnings = [
        "Only the listed teaching adaptations are included. Check each circuit and its drive settings. "
        "Only the named page and section are covered; other pages and figures are not solved."
    ]
    raster_pages = []
    incomplete_figures = []
    raster_active = False
    if not found:
        method = "Printed netlists, vector geometry and BJT label layout · offline"
        warnings = [
            "Vector circuits are review drafts. Check each symbol's polarity, printed values, sources and probes."
        ]
        from .bjt_layout import tokens
        from .pdf_geometry import extract as extract_geometry
        from .raster_import import MAX_REGIONS_TOTAL, configured_model, process_raster_pages
        from .vector_engine import trace_geometry
        from .vector_trace import mos_network, paths, trace_groups

        raster_model, raster_model_warnings = configured_model()
        raster_active = raster_model is not None
        warnings.extend(raster_model_warnings)

        for number, text in enumerate(pages, 1):
            for net in literal_blocks(text):
                found.append(
                    {
                        "netlist": net,
                        "page": number,
                        "figure": "Printed netlist",
                        "title": f"Netlist · page {number} · {len(found) + 1}",
                    }
                )
            if item := from_page(raw, number, text):
                found.append({**item, "page": number, "figure": "BJT label layout"})
            elif not any(c["page"] == number for c in found):
                graph_traced = []
                try:
                    geometry = extract_geometry(raw, number)
                    page_area = geometry["width"] * geometry["height"]
                    if page_area and any(
                        image["area"] >= 0.05 * page_area for image in geometry["images"]
                    ):
                        raster_pages.append(number)
                    graph_traced, _ = trace_geometry(geometry, number)
                except (ValueError, RuntimeError, OSError):
                    graph_traced = []
                legacy_traced = []
                try:
                    strokes = paths(raw, number)
                    labels = tokens(raw, number) if strokes else []
                    legacy_traced = trace_groups(strokes, labels)
                    if not legacy_traced and strokes and re.search(
                        r"(?i)MOSFET|NMOS|MOS array", " ".join(pages)
                    ):
                        if item := mos_network(strokes, labels):
                            legacy_traced = [item]
                except (ValueError, RuntimeError, OSError):
                    legacy_traced = []

                def device_rows(items):
                    total = 0
                    for entry in items:
                        rows = entry.get("netlist") or []
                        if isinstance(rows, str):
                            rows = rows.splitlines()
                        for row in rows:
                            fields = str(row).split()
                            if fields and fields[0][:1].upper() in "RCLDQME":
                                total += 1
                    return total

                graph_score = device_rows(graph_traced)
                legacy_score = device_rows(legacy_traced)
                if legacy_traced and legacy_score > graph_score:
                    traced = legacy_traced
                    method = "Vector wiring and printed netlists · offline"
                    warnings = [
                        "Vector traces are review drafts. Verify all pins, drives and printed values."
                    ]
                else:
                    traced = graph_traced
                    if traced:
                        method = "Vector circuit graphs and printed netlists · offline"
                        warnings = [
                            "Vector traces are review drafts. Check symbol polarity, printed values, sources and probes."
                        ]
                if traced:
                    found.extend({**entry, "page": number} for entry in traced)
            if len(found) > MAX_CIRCUITS:
                warnings.append(f"Only the first {MAX_CIRCUITS} circuits are shown.")
                break
        for message in raster_model_warnings:
            if message not in warnings:
                warnings.append(message)
        if raster_active:
            found_pages = {
                item.get("page")
                for item in found
                if isinstance(item, dict) and isinstance(item.get("page"), int)
            }
            prior_found = bool(found)
            raster_result = process_raster_pages(
                raw,
                pages,
                model_path=raster_model,
                progress=progress,
                max_total=max(0, min(MAX_REGIONS_TOTAL, MAX_CIRCUITS - len(found))),
                skip_pages=found_pages,
            )
            if raster_result["drafts"]:
                found.extend(raster_result["drafts"])
                if not prior_found:
                    method = "Local raster symbols and wire geometry · offline review drafts"
                    base_warning = "Vector circuits are review drafts. Check each symbol's polarity, printed values, sources and probes."
                    if base_warning in warnings:
                        warnings.remove(base_warning)
                    warnings.insert(
                        0,
                        "Raster circuits are review drafts. Check each detected symbol, orientation, value, source and wire.",
                    )
            incomplete_figures = raster_result["incomplete"]
            for message in raster_result["warnings"]:
                if message not in warnings:
                    warnings.append(message)
            if raster_result["attempted_pages"]:
                raster_pages = [
                    page for page in raster_pages if page not in raster_result["attempted_pages"]
                ]
        if found:
            # Repeated example/procedure figures share one wiring signature.
            # Keep the later page occurrence (usually the procedure with its
            # test settings) and discard earlier duplicates.
            from .experiment_cases import prepare, signature

            unique = {}
            for item in found:
                graph = item.get("graph") if isinstance(item, dict) else None
                source = graph.get("source") if isinstance(graph, dict) else None
                if isinstance(source, dict) and "raster" in source:
                    # Distinct raster pictures on one page must stay separate
                    # even when their simple passive wiring happens to match.
                    key = ("raster", item.get("page"), item.get("figure"), item.get("title"))
                else:
                    try:
                        key = signature(prepare(item))
                    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
                        key = (
                            "incomplete",
                            item.get("page"),
                            item.get("figure"),
                            item.get("title"),
                        )
                previous = unique.get(key)
                if previous is None or (item.get("page") or 0) >= (previous.get("page") or 0):
                    unique[key] = item
            if len(unique) < len(found):
                warnings.append(
                    f"Merged {len(found) - len(unique)} repeated figure(s) with identical wiring; "
                    "the later page occurrence is kept."
                )

            def figure_number(entry):
                match = re.search(r"(\d+)", str(entry.get("figure") or ""))
                return int(match[1]) if match else 0

            found = sorted(
                unique.values(), key=lambda c: (c.get("page") or 0, figure_number(c))
            )
        if raster_pages:
            warnings.append(
                "Large raster or scanned diagram(s) on page(s) "
                + ", ".join(map(str, raster_pages))
                + " cannot be traced as vectors; open them in the single-page reader or enable vision."
            )
    if vision:
        method = "Local vision, vector wiring and printed netlists · no catalog"
        from .experiment_cases import seq
        from .local_diagram import PROMPT, SCHEMA, diagram_image, proposal

        matched = {item["page"] for item in found}
        candidates = [i for i in range(1, len(pages) + 1) if i not in matched]
        candidates.sort(
            key=lambda i: len(
                re.findall(r"(?i)fig(?:ure)?\.?\s*\d|schematic|\b[RCLQ]\d+\b|[ΩΩ]", pages[i - 1])
            ),
            reverse=True,
        )
        if len(candidates) > 6:
            warnings.append(
                "Vision checks up to six likely pages. Use the single-page reader for other diagrams."
            )
        for i, n in enumerate(candidates[:6]):
            if progress:
                progress(f"Reading page {n} locally · {i + 1} of {min(6, len(candidates))}")
            try:
                img=diagram_image(raw,n)
                if img is None:
                    continue
                data=assistant.local(PROMPT, [img], SCHEMA)
                if isinstance(data,dict):
                    for entry in seq(data.get("circuits"))[:2]:
                        if item:=proposal(entry,n):
                            found.append(item)
            except ValueError:
                warnings.append(f"Vision unavailable on page {n}.")
                break
        found.sort(key=lambda c: c["page"])
    if not found:
        if raster_active and incomplete_figures:
            from .handout_reader import outline

            steps = outline(pages)
            warnings.append(
                f"Raster review only: {len(incomplete_figures)} incomplete figure(s); "
                "no reviewable draft was emitted."
            )
            return {
                "method": "Local raster symbols and wire geometry · staff review only",
                "circuits": [],
                "steps": steps,
                "pages": pages,
                "source": "\n".join(pages)[:60000],
                "warnings": warnings,
                "incomplete_figures": incomplete_figures,
            }
        if raster_pages:
            raise ValueError(
                "Only raster or scanned diagrams were found on page(s) "
                + ", ".join(map(str, raster_pages))
                + ". Choose a figure in the local single-page reader, enable vision, or enter its netlist."
            )
        raise ValueError(
            "No supported circuit found offline. Choose a figure in the local single-page reader or enter its netlist."
        )
    from .handout import assemble
    from .handout_reader import outline

    steps = outline(pages)
    if reviewed_only:
        scoped = []
        for idx, circuit in enumerate(found, 1):
            for entry in circuit.get("steps") or []:
                if isinstance(entry, dict) and entry.get("title"):
                    scoped.append(
                        {
                            "title": str(entry["title"])[:160],
                            "page": entry.get("page")
                            if isinstance(entry.get("page"), int)
                            else None,
                            "circuit": idx,
                        }
                    )
        if scoped:
            steps = scoped
    # Link a step to a circuit by explicit unique figure reference first, then unique same-page match.
    fig_re = re.compile(r"(?i)\b(?:fig(?:ure)?\.?\s*[A-Z]?\d+(?:\.\d+)*|circuit\s*[A-Z0-9]+)\b")
    for step in steps:
        refs = {m.group(0).lower().replace("figure", "fig").replace(" ", "") for m in fig_re.finditer(step["title"])}
        if refs:
            fig_ids = [
                i
                for i, c in enumerate(found, 1)
                if any(
                    r in str(c.get("figure", "")).lower().replace("figure", "fig").replace(" ", "")
                    for r in refs
                )
            ]
            if len(fig_ids) == 1:
                step["circuit"] = fig_ids[0]
                continue
        ids = [i for i, c in enumerate(found, 1) if c.get("page") == step["page"]]
        if len(ids) == 1:
            step["circuit"] = ids[0]
    result = assemble({"circuits": found, "steps": steps}, pages, progress, method)
    result["warnings"].extend(warnings)
    if raster_active:
        result["incomplete_figures"] = incomplete_figures
    return result

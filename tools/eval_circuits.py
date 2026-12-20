"""Offline circuit-extraction evaluation against reference circuit graphs.

Run from the project root:

    python -m tools.eval_circuits
    python -m tools.eval_circuits --pdf-root "C:/path/to/cached/handouts"

The default manifest lives in ``docs/circuit_reference/cases.json`` and points
to PDFs under the local cached handout directory.  Nothing is downloaded and no
cloud or local vision API is called: every page goes through the pure offline
``lab.local_import.local_handout`` path.  Results are written only to
``tmp/eval_circuits/`` (git ignored) unless explicit output paths are supplied.

Reported per case and in aggregate:
  * figure capture and abstention rate (abstentions stay in the denominator)
  * component precision / recall
  * pin accuracy and net accuracy (permutation independent via lab.graph_diff)
  * Netlist Edit Distance (NED) via lab.netcompare
  * whether the returned netlist runs in ngspice without edits
  * elapsed extraction time
"""

import argparse
import csv
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REFERENCES = ROOT / "docs/circuit_reference/cases.json"
DEFAULT_OUT = ROOT / "tmp/eval_circuits"

COLUMNS = [
    "case",
    "group",
    "pdf",
    "page",
    "figure",
    "captured",
    "abstained",
    "seconds",
    "components_expected",
    "components_found",
    "component_matched",
    "component_precision",
    "component_recall",
    "pin_matches",
    "pin_total",
    "pin_accuracy",
    "net_matches",
    "net_total",
    "net_accuracy",
    "ned",
    "simulates",
    "sim_error",
    "simulates_nominal",
    "sim_error_nominal",
    "warnings",
    "error",
]

NOMINAL_VALUES = {
    "R": "1k",
    "C": "1u",
    "L": "1m",
    "V": "5",
    "I": "1m",
    "D": "DGEN",
    "Q": "QNPN",
    "M": "MN",
    "E": "100k",
}


def default_pdf_root():
    env = os.getenv("SCOPESENSE_EVAL_PDF_ROOT") or os.getenv("SCOPESENSE_PDF_ROOT")
    if env:
        return Path(env)
    cached = Path.home() / "OneDrive" / "Belgeler" / "ChatGPT" / "EE471" / "tmp"
    if cached.is_dir():
        return cached
    return ROOT / "examples"


def load_cases(path=DEFAULT_REFERENCES, only=None):
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data.get("cases", data) if isinstance(data, dict) else data
    out = []
    for case in cases:
        if only and case.get("id") not in only:
            continue
        case = dict(case)
        ref = case.get("reference")
        if ref and "reference_graph" not in case:
            ref_path = Path(ref)
            if not ref_path.is_absolute():
                ref_path = path.parent / ref_path
            case["reference_graph"] = json.loads(ref_path.read_text(encoding="utf-8"))
        elif "reference_graph" not in case and "graph" in case:
            case["reference_graph"] = case["graph"]
        out.append(case)
    return out


def sanitize_netlist(net):
    """Make missing ``?`` values parser-safe without hiding missing parts."""
    rows = []
    defaults = {"Q": "QNPN", "M": "MN", "D": "DGEN", "E": "100k", "V": "0", "I": "0"}
    for raw in str(net or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        fields = line.split()
        if fields and fields[-1] == "?":
            kind = fields[0][0].upper()
            fields[-1] = defaults.get(kind, "1")
        rows.append(" ".join(fields))
    return "\n".join(rows)


def graph_from_netlist(net):
    """Build a minimal comparison graph for extractors that only return rows."""
    components = []
    for row in str(net or "").splitlines():
        fields = row.split()
        if len(fields) < 3:
            continue
        name = fields[0]
        kind = name[0].upper()
        if kind in "RCL":
            pins = [("a", fields[1]), ("b", fields[2])]
            value = fields[3] if len(fields) > 3 else "?"
        elif kind in "VI":
            pins = [("a", fields[1]), ("b", fields[2])]
            value = fields[3] if len(fields) > 3 else "?"
        elif kind == "D":
            pins = [("a", fields[1]), ("b", fields[2])]
            value = fields[3] if len(fields) > 3 else "?"
        elif kind == "Q" and len(fields) >= 5:
            pins = [("c", fields[1]), ("b", fields[2]), ("e", fields[3])]
            value = fields[4]
        elif kind == "M" and len(fields) >= 6:
            pins = [("d", fields[1]), ("g", fields[2]), ("s", fields[3]), ("b", fields[4])]
            value = fields[5]
        elif kind == "E" and len(fields) >= 6:
            pins = [("out", fields[1]), ("plus", fields[3]), ("minus", fields[4])]
            value = fields[5]
        else:
            continue
        components.append(
            {
                "id": name,
                "kind": kind,
                "value": value,
                "model": value if kind in "DQM" else None,
                "pins": [
                    {"name": pin_name, "net": pin_net} for pin_name, pin_net in pins
                ],
            }
        )
    return {
        "schema": "scopesense.circuit_graph/1",
        "components": components,
    }


def figure_token(value):
    """Normalise captions such as ``Fig. 1`` and ``Vector schematic - figure 1``."""
    import re

    text = str(value or "").lower()
    numbers = re.findall(r"\d+", text)
    return numbers[-1] if numbers else text.strip()


def _component_score(reference, candidate):
    from lab.graph_diff import compare_graphs

    report = compare_graphs(reference, candidate)
    return (report["pin_matches"], report["component_matched"], report["component_f1"])


def _candidate_for(case, circuits):
    page = int(case.get("page") or 1)
    candidates = [
        circuit
        for circuit in circuits
        if int(circuit.get("page") or 0) == page and isinstance(circuit, dict)
    ]
    figure = case.get("figure")
    if figure:
        token = figure_token(figure)
        matching = [c for c in candidates if figure_token(c.get("figure")) == token]
        if len(matching) == 1:
            return matching[0]
        if matching:
            candidates = matching
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        return None
    reference = case.get("reference_graph") or {}
    best = None
    for circuit in candidates:
        graph = circuit.get("graph") or graph_from_netlist(circuit.get("netlist"))
        score = _component_score(reference, graph)
        if best is None or score > best[0]:
            best = (score, circuit)
    return best[1] if best else None


def _ned(candidate_netlist, reference_netlist):
    from lab.netcompare import compare

    try:
        result = compare(
            sanitize_netlist(candidate_netlist),
            sanitize_netlist(reference_netlist),
        )
        return int(result["edits"])
    except Exception:
        # An unparsable draft costs one edit per reference part.
        rows = [line for line in str(reference_netlist or "").splitlines() if line.strip()]
        return len(rows)


def _simulates(candidate):
    if not candidate:
        return False, "abstained"
    netlist = candidate.get("netlist") or ""
    if not netlist.strip():
        return False, "empty netlist"
    if "?" in netlist.split():
        return False, "missing values"
    from lab.spice import SpiceRunner

    try:
        SpiceRunner().run(netlist, candidate.get("config") or {})
        return True, ""
    except Exception as exc:  # ngspice or parser rejected the draft
        return False, str(exc).splitlines()[0][:180]


def _nominal_candidate(candidate, graph, reference, mapping):
    """Fill unknown values with reference values or nominal test values.

    This separate check answers whether the extracted topology is solvable in
    ngspice once an instructor supplies values; it never changes the raw
    ``simulates`` result, which is scored exactly as returned.
    """
    import copy

    from lab.circuit_graph import graph_to_netlist

    filled = copy.deepcopy(graph)
    inverse = {cand_id: ref_id for ref_id, cand_id in (mapping or {}).items()}
    ref_by_id = {comp.get("id"): comp for comp in reference.get("components") or []}
    for component in filled.get("components") or []:
        kind = component.get("kind")
        value = str(component.get("value") or "").strip()
        ref = ref_by_id.get(inverse.get(component.get("id")), {})
        ref_value = str(ref.get("value") or "").strip()
        if value in ("", "?"):
            value = ref_value if ref_value not in ("", "?") else NOMINAL_VALUES.get(kind, "1")
            component["value"] = value
        if kind in "DQM":
            component["model"] = component.get("model") or value
            if component["model"] in ("", "?", None):
                component["model"] = value
    netlist = graph_to_netlist(filled)
    cfg = dict(candidate.get("config") or {})
    net_names = {
        pin.get("net")
        for component in filled.get("components") or []
        for pin in component.get("pins") or []
        if pin.get("net") not in (None, "", "0")
    }
    source_names = [
        component.get("id")
        for component in filled.get("components") or []
        if component.get("kind") == "V"
    ]
    source = str(cfg.get("source") or "")
    if source not in source_names:
        source = source_names[0] if source_names else ""
    output = str(cfg.get("output") or "")
    if output not in net_names:
        output = sorted(net_names)[0] if net_names else ""
    cfg.update(source=source, output=output, frequency=1000, amplitude=1)
    return netlist, cfg


def _simulates_nominal(candidate, graph, reference, mapping):
    if not candidate:
        return False, "abstained"
    from lab.spice import SpiceRunner

    try:
        netlist, cfg = _nominal_candidate(candidate, graph, reference, mapping)
        if not netlist.strip() or not cfg.get("source") or not cfg.get("output"):
            return False, "no drive or output node"
        SpiceRunner().run(netlist, cfg)
        return True, ""
    except Exception as exc:
        return False, str(exc).splitlines()[0][:180]


def evaluate_case(case, *, pdf_root=None, extractor=None):
    from lab.circuit_graph import graph_to_netlist

    reference = case.get("reference_graph") or {}
    reference_netlist = case.get("reference_netlist") or graph_to_netlist(reference)
    row = {
        "case": case.get("id", ""),
        "group": case.get("group", ""),
        "title": case.get("title", ""),
        "pdf": case.get("pdf", ""),
        "page": int(case.get("page") or 1),
        "figure": case.get("figure", ""),
        "captured": False,
        "abstained": False,
        "seconds": 0.0,
        "components_expected": len(reference.get("components") or []),
        "components_found": 0,
        "component_matched": 0,
        "component_precision": 0.0,
        "component_recall": 0.0,
        "pin_matches": 0,
        "pin_total": sum(
            len(component.get("pins") or [])
            for component in reference.get("components") or []
        ),
        "pin_accuracy": 0.0,
        "net_matches": 0,
        "net_total": len(reference.get("nets") or []),
        "net_accuracy": 0.0,
        "ned": len(reference.get("components") or []),
        "simulates": False,
        "sim_error": "abstained",
        "simulates_nominal": False,
        "sim_error_nominal": "abstained",
        "warnings": 0,
        "error": "",
        "skipped": False,
    }
    source = Path(case.get("pdf") or "")
    if not source.is_absolute():
        source = Path(pdf_root or default_pdf_root()) / source
    if not source.exists():
        row["skipped"] = True
        row["error"] = f"PDF not found: {source}"
        return row

    start = time.perf_counter()
    try:
        if extractor is None:
            from lab.local_import import local_handout

            extractor = local_handout
        result = extractor(source.read_bytes())
        circuits = result.get("circuits", []) if isinstance(result, dict) else []
        extraction_error = ""
    except Exception as exc:
        circuits = []
        extraction_error = f"{type(exc).__name__}: {exc}"
    elapsed = time.perf_counter() - start
    row["seconds"] = round(elapsed, 4)
    candidate = _candidate_for(case, circuits)
    if candidate is None:
        row["abstained"] = True
        if extraction_error:
            row["error"] = extraction_error[:240]
        return row

    graph = candidate.get("graph") or graph_from_netlist(candidate.get("netlist"))
    if not graph.get("components"):
        row["abstained"] = True
        row["error"] = "extracted circuit has no components"
        return row
    row["captured"] = True
    from lab.graph_diff import compare_graphs

    diff = compare_graphs(reference, graph)
    netlist = candidate.get("netlist") or graph_to_netlist(graph)
    simulates, sim_error = _simulates(candidate)
    nominal, nominal_error = _simulates_nominal(
        candidate, graph, reference, diff.get("mapping") or {}
    )
    row.update(
        components_found=diff["component_found"],
        component_matched=diff["component_matched"],
        component_precision=diff["component_precision"],
        component_recall=diff["component_recall"],
        pin_matches=diff["pin_matches"],
        pin_total=diff["pin_total"],
        pin_accuracy=diff["pin_accuracy"],
        net_matches=diff["net_matches"],
        net_total=diff["net_total"],
        net_accuracy=diff["net_accuracy"],
        ned=_ned(netlist, reference_netlist),
        simulates=simulates,
        sim_error=sim_error,
        simulates_nominal=nominal,
        sim_error_nominal=nominal_error,
        warnings=len(diff["warnings"]),
        error=extraction_error[:240],
    )
    return row


def evaluate_cases(cases, *, pdf_root=None, extractor=None):
    return [
        evaluate_case(case, pdf_root=pdf_root, extractor=extractor)
        for case in cases
    ]


def summarize(rows):
    rows = [row for row in rows if not row.get("skipped")]
    count = len(rows)
    if not count:
        return {
            "cases": 0,
            "figure_capture_rate": 0.0,
            "abstention_rate": 0.0,
            "component_precision": 0.0,
            "component_recall": 0.0,
            "component_precision_macro": 0.0,
            "component_recall_macro": 0.0,
            "pin_accuracy": 0.0,
            "net_accuracy": 0.0,
            "mean_ned": 0.0,
            "median_ned": 0.0,
            "simulation_rate": 0.0,
            "simulation_rate_nominal": 0.0,
            "mean_seconds": 0.0,
            "total_seconds": 0.0,
        }
    matched = sum(r["component_matched"] for r in rows)
    found = sum(r["components_found"] for r in rows)
    expected = sum(r["components_expected"] for r in rows)
    pin_matches = sum(r["pin_matches"] for r in rows)
    pin_total = sum(r["pin_total"] for r in rows)
    net_matches = sum(r["net_matches"] for r in rows)
    net_total = sum(r["net_total"] for r in rows)
    seconds = [float(r["seconds"]) for r in rows]
    return {
        "cases": count,
        "captured": sum(bool(r["captured"]) for r in rows),
        "abstained": sum(bool(r["abstained"]) for r in rows),
        "figure_capture_rate": round(sum(bool(r["captured"]) for r in rows) / count, 4),
        "abstention_rate": round(sum(bool(r["abstained"]) for r in rows) / count, 4),
        "component_precision": round(matched / found, 4) if found else 0.0,
        "component_recall": round(matched / expected, 4) if expected else 0.0,
        "component_precision_macro": round(
            statistics.mean(float(r["component_precision"]) for r in rows), 4
        ),
        "component_recall_macro": round(
            statistics.mean(float(r["component_recall"]) for r in rows), 4
        ),
        "pin_accuracy": round(pin_matches / pin_total, 4) if pin_total else 1.0,
        "net_accuracy": round(net_matches / net_total, 4) if net_total else 1.0,
        "mean_ned": round(statistics.mean(float(r["ned"]) for r in rows), 3),
        "median_ned": round(statistics.median(float(r["ned"]) for r in rows), 3),
        "simulation_rate": round(sum(bool(r["simulates"]) for r in rows) / count, 4),
        "simulation_rate_nominal": round(
            sum(bool(r.get("simulates_nominal")) for r in rows) / count, 4
        ),
        "mean_seconds": round(statistics.mean(seconds), 4),
        "total_seconds": round(sum(seconds), 4),
    }


def markdown(rows, summary):
    lines = [
        "| Case | Group | Captured | Parts ref/found | Precision | Recall | "
        "Pin acc | Net acc | NED | Simulates | Seconds |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |",
    ]
    for row in rows:
        if row.get("skipped"):
            lines.append(f"| {row['case']} | skipped | - | - | - | - | - | - | - | - | - |")
            continue
        lines.append(
            f"| {row['case']} | {row['group']} | {'yes' if row['captured'] else 'no'} "
            f"| {row['components_expected']}/{row['components_found']} "
            f"| {row['component_precision']:.3f} | {row['component_recall']:.3f} "
            f"| {row['pin_accuracy']:.3f} | {row['net_accuracy']:.3f} "
            f"| {row['ned']} | {'yes' if row['simulates'] else 'no'} "
            f"| {row['seconds']:.3f} |"
        )
    lines.extend(
        [
            "",
            "| Metric | Value |",
            "| --- | ---: |",
            f"| Cases | {summary['cases']} |",
            f"| Figure capture | {summary['figure_capture_rate'] * 100:.1f}% "
            f"({summary.get('captured', 0)}/{summary['cases']}) |",
            f"| Abstention rate | {summary['abstention_rate'] * 100:.1f}% "
            f"({summary.get('abstained', 0)}/{summary['cases']}) |",
            f"| Component precision (micro / macro) | "
            f"{summary['component_precision']:.3f} / {summary['component_precision_macro']:.3f} |",
            f"| Component recall (micro / macro) | "
            f"{summary['component_recall']:.3f} / {summary['component_recall_macro']:.3f} |",
            f"| Pin accuracy | {summary['pin_accuracy']:.3f} |",
            f"| Net accuracy | {summary['net_accuracy']:.3f} |",
            f"| Mean / median NED | {summary['mean_ned']:.2f} / {summary['median_ned']:.2f} |",
            f"| Simulation convergence (as returned) | "
            f"{summary['simulation_rate'] * 100:.1f}% |",
            f"| Simulation convergence (reference/nominal fill) | "
            f"{summary['simulation_rate_nominal'] * 100:.1f}% |",
            f"| Mean extraction time | {summary['mean_seconds']:.3f} s |",
            f"| Total extraction time | {summary['total_seconds']:.3f} s |",
        ]
    )
    return "\n".join(lines)


def write_outputs(rows, summary, *, out_dir=DEFAULT_OUT, json_path=None, csv_path=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = Path(json_path) if json_path else out_dir / "results.json"
    csv_path = Path(csv_path) if csv_path else out_dir / "results.csv"
    md_path = out_dir / "summary.md"
    json_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps({"summary": summary, "rows": rows}, indent=2) + "\n",
        encoding="utf-8",
    )
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in COLUMNS})
    text = markdown(rows, summary)
    md_path.write_text(text + "\n", encoding="utf-8")
    return json_path, csv_path, md_path


def main(argv=None):
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
    os.environ["ENABLE_GEMINI"] = "0"
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    django.setup()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--references", type=Path, default=DEFAULT_REFERENCES)
    parser.add_argument("--pdf-root", type=Path, default=default_pdf_root())
    parser.add_argument("--only", nargs="+", help="case ids to evaluate")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--json", type=Path, help="optional explicit JSON path")
    parser.add_argument("--csv", type=Path, help="optional explicit CSV path")
    args = parser.parse_args(argv)
    cases = load_cases(args.references, only=args.only)
    rows = evaluate_cases(cases, pdf_root=args.pdf_root)
    summary = summarize(rows)
    paths = write_outputs(
        rows, summary, out_dir=args.out_dir, json_path=args.json, csv_path=args.csv
    )
    print(markdown(rows, summary))
    print(f"\nWrote {paths[0]}, {paths[1]}, {paths[2]}")
    skipped = [row for row in rows if row.get("skipped")]
    if skipped:
        print(f"Skipped {len(skipped)} case(s) whose PDF was not found under {args.pdf_root}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

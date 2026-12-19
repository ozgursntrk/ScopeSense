"""Benchmark automatic handout reading against hand-written reference netlists.

Each case in docs/handout_reference/cases.json names a PDF page and the correct netlist.
Every selected mode reads that page with the automatic extractor (reference matching off)
and the result is scored with lab.netcompare. Results go to docs/handout_benchmark.csv and
a Markdown summary is printed for docs/validation.md.

Modes
  local  Ollama with the local 4B vision model (ENABLE_GEMINI=0)
  flash  Gemini Flash (GEMINI_MODEL=gemini-flash-latest)
  pro    Gemini Pro (paid; a few cents per page)

Examples
  python -m tools.benchmark_handouts --modes flash
  python -m tools.benchmark_handouts --modes local flash pro --archive lab.zip --folder tmp/bench
"""

import argparse
import csv
import json
import os
import re
import statistics
import sys
import time
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "docs/handout_reference/cases.json"
CACHE = ROOT / "tmp/handouts"
MODES = {
    "local": {"ENABLE_GEMINI": "0"},
    "flash": {"ENABLE_GEMINI": "1", "GEMINI_MODEL": "gemini-flash-latest"},
    "pro": {"ENABLE_GEMINI": "1", "GEMINI_MODEL": "gemini-3.1-pro-preview"},
}
COLUMNS = [
    "case",
    "difficulty",
    "page",
    "figure",
    "mode",
    "model",
    "method",
    "seconds",
    "parts_expected",
    "parts_found",
    "count_ok",
    "values_ok",
    "connections_ok",
    "edits",
    "simulates",
    "error",
]


def load_cases(only=None):
    from lab.catalog import LIBRARY

    cases = []
    for case in json.loads(CASES.read_text(encoding="utf-8")):
        if only and case["id"] not in only:
            continue
        key = case["source"].get("catalog")
        if key:
            d = LIBRARY[key]
            case = {
                **case,
                "page": d["page"],
                "netlist": d["netlist"],
                "figure": d.get("figure", ""),
            }
            case["note"] = "Reference is the reviewed catalog adaptation."
        else:
            case = {**case, "page": case["source"]["page"]}
        cases.append(case)
    return cases


def catalog_pdfs(archive, folder):
    """Map catalog keys to PDF bytes from the school archive and the public folder."""
    if not archive or not folder:
        return {}
    from lab.catalog import EDITIONS
    from tools.verify_handouts import cases

    by_digest = {h: k for k, h in EDITIONS.items()}
    found = {}
    for raw in cases(archive, folder):
        key = by_digest.get(sha256(raw).hexdigest())
        if key:
            found[key] = raw
    return found


def pdf_bytes(case, catalog):
    source = case["source"]
    if "catalog" in source:
        return catalog.get(source["catalog"])
    if "file" in source:
        return (ROOT / source["file"]).read_bytes()
    path = CACHE / (case["id"] + ".pdf")
    if not path.exists():
        import requests

        r = requests.get(source["url"], timeout=60)
        r.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
    return path.read_bytes()


def candidates(draft):
    """The main draft netlist plus any other circuit Gemini listed on the same page."""
    nets = [draft.get("netlist") or ""]
    for note in draft.get("warnings") or []:
        m = re.match(r"Also on this page, (.*?): (.*)$", note)
        if m:
            nets.append("\n".join(p.strip() for p in m.group(2).split("|")))
    return nets


def run_case(case, raw, mode):
    from lab.assistant import extract
    from lab.netcompare import compare
    from lab.spice import SpiceRunner

    row = {
        "case": case["id"],
        "difficulty": case.get("difficulty", ""),
        "page": case["page"],
        "figure": case.get("figure", ""),
        "mode": mode,
        "model": os.getenv("GEMINI_MODEL", "")
        if mode != "local"
        else os.getenv("SCOPE_MODEL", "qwen3-vl:4b-instruct"),
    }
    start = time.time()
    try:
        draft = extract(raw, case["page"], True, use_cloud=mode != "local")
    except ValueError as ex:
        draft = {"netlist": "", "warnings": [str(ex)]}
    row["seconds"] = round(time.time() - start, 1)
    row["method"] = draft.get("method", "")
    if "BJT label" in row["method"]:
        row["model"] = "PDF label layout"
    elif "Used explicit component rows from this page." in draft.get("warnings", []):
        row["method"] = "Literal component list"
    scores = [compare(net, case["netlist"]) for net in candidates(draft)]
    best = min(scores, key=lambda s: s["edits"])
    row.update({k: best[k] for k in COLUMNS if k in best})
    row["error"] = best["error"] or (
        "" if best["parsed"] else "; ".join(map(str, draft.get("warnings", [])))[:200]
    )
    try:
        SpiceRunner().run(draft.get("netlist") or "", draft.get("config") or {})
        row["simulates"] = True
    except (TypeError, ValueError):
        row["simulates"] = False
    return row


def summary(rows):
    lines = [
        "| Mode | Cases | Correct connections | Correct values | Simulates | Median NED | Mean time |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for mode in dict.fromkeys(r["mode"] for r in rows):
        rs = [r for r in rows if r["mode"] == mode]
        n = len(rs)
        lines.append(
            f"| {mode} | {n} "
            f"| {sum(r['connections_ok'] for r in rs)}/{n} "
            f"| {sum(r['values_ok'] for r in rs)}/{n} "
            f"| {sum(r['simulates'] for r in rs)}/{n} "
            f"| {statistics.median(r['edits'] for r in rs):g} "
            f"| {statistics.mean(r['seconds'] for r in rs):.0f} s |"
        )
    return "\n".join(lines)


def benchmark(modes, archive=None, folder=None, only=None, out=ROOT / "docs/handout_benchmark.csv"):
    catalog = catalog_pdfs(archive, folder)
    rows = []
    saved = dict(os.environ)
    try:
        run_all(load_cases(only), modes, catalog, rows)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    if rows:
        with open(out, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        print("\n" + summary(rows))
    return rows


def run_all(cases, modes, catalog, rows):
    for case in cases:
        if case.get("pending_review"):
            print(f"skip {case['id']}: reference pending review.")
            continue
        if not case.get("netlist"):
            print(f"skip {case['id']}: no reference netlist yet. {case.get('todo', '')}")
            continue
        try:
            raw = pdf_bytes(case, catalog)
        except OSError as ex:
            print(f"skip {case['id']}: PDF unavailable ({type(ex).__name__}).")
            continue
        if raw is None:
            print(f"skip {case['id']}: PDF not found. Pass --archive and --folder.")
            continue
        for mode in modes:
            os.environ.update(MODES[mode])
            if mode != "local" and not os.getenv("GEMINI_API_KEY"):
                print(f"skip {mode}: GEMINI_API_KEY is not set")
                continue
            row = run_case(case, raw, mode)
            rows.append(row)
            print(
                f"{case['id']:<18} {mode:<6} NED {row['edits']:>3}  "
                f"connections {'ok' if row['connections_ok'] else '--'}  {row['seconds']} s",
                flush=True,
            )


if __name__ == "__main__":
    import django

    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
    django.setup()
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--modes", nargs="+", choices=list(MODES), default=["local"])
    parser.add_argument("--archive", type=Path, help="EE315 archive zip, as in verify_handouts")
    parser.add_argument(
        "--folder", type=Path, help="folder with mit002.pdf, mit101.pdf, colorado.pdf, kansas.pdf"
    )
    parser.add_argument("--only", nargs="+", help="case ids to run")
    benchmark(**vars(parser.parse_args()))

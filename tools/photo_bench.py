"""Local-only photo evaluation. Inputs and model caches stay outside the deliverable."""

import argparse
import csv
import json
import sys
import zipfile
from pathlib import Path

from lab import assistant, signals
from lab.trace import trace_image

REF = Path(__file__).resolve().parents[1] / "docs/photo_reference.csv"
FIELDS = ("vdiv", "sdiv", "vpp", "frequency")


def images(archive, folder):
    with zipfile.ZipFile(archive) as z, REF.open() as f:
        photos = [n for n in sorted(z.namelist()) if n.lower().endswith((".jpeg", ".jpg", ".png"))]
        for r in csv.DictReader(f):
            name = r.pop("sample")
            if name.startswith("school"):
                raw = z.read(photos[int(name[-2:])])
            else:
                raw = (folder / (name + ".jpg")).read_bytes()
            yield name, raw, {k: float(v) if v else None for k, v in r.items()}


def within(a, b, tol):
    return a is not None and b is not None and abs(a / b - 1) <= tol + 1e-8


def evaluate(raw, labels, ref):
    stats = {}
    for mode, inputs in [("trace", ref), ("auto", labels)]:
        fields = {}
        try:
            t, y, _, info = trace_image(raw, {k: inputs.get(k) for k in ("sdiv", "vdiv")})
            m = signals.metrics(t, y)
            fields.update({k: m[k] for k in ("vpp", "frequency")})
            status = "review"
            if not m["frequency"]:
                status = "no period"
            elif mode == "auto" and any(
                labels.get(k) and not within(m[k], labels[k], eps)
                for k, eps in [("frequency", 0.08), ("vpp", 0.12)]
            ):
                status = "label conflict"
            elif mode == "auto":
                status = "eligible"
        except ValueError as e:
            status = str(e).split(".")[0]
        stats[mode + "_status"] = status
        stats[mode + "_vpp"] = fields.get("vpp")
        stats[mode + "_frequency"] = fields.get("frequency")
    stats.update({"ocr_" + k: labels.get(k) for k in FIELDS})
    return stats


def summarize(rows):
    for group in ("school", "rigol", "holdout", "public"):
        sample = [
            r for r in rows if group == r["group"] or (group == "public" and r["group"] != "school")
        ]
        for mode in ("ocr", "trace", "auto"):
            metrics = {}
            for key in FIELDS if mode == "ocr" else FIELDS[2:]:
                mask = [r for r in sample if r[key] is not None]
                eps = 0.02 if mode == "ocr" else 0.1 if key == "vpp" else 0.05
                n = sum(within(r[mode + "_" + key], r[key], eps) for r in mask)
                metrics[key] = f"{n}/{len(mask)}"
            print(group, mode, metrics, file=sys.stderr)
        mask = [r for r in sample if r["vpp"] and r["frequency"]]
        saved = [r for r in mask if r["auto_status"] == "eligible"]
        correct = sum(
            within(r["auto_vpp"], r["vpp"], 0.1)
            and within(r["auto_frequency"], r["frequency"], 0.05)
            for r in saved
        )
        print(
            group,
            "both within tolerance / eligible / labeled",
            correct,
            len(saved),
            len(mask),
            file=sys.stderr,
        )


def run(archive, folder, cache=None):
    rows = []
    writer = None
    for name, raw, ref in images(archive, folder):
        if cache:
            cache.mkdir(parents=True, exist_ok=True)
        file = cache / (name + ".json") if cache else None
        if file and file.exists():
            d = json.loads(file.read_text(encoding="utf8"))
        else:
            d = assistant.screen(raw)
            d.pop("preview", None)
            if file:
                file.write_text(json.dumps(d), encoding="utf8")
        row = {
            "sample": name,
            "group": "school"
            if name.startswith("school")
            else "holdout"
            if name.startswith("hold")
            else "rigol",
            "style": d.get("style"),
            **ref,
            **evaluate(raw, d, ref),
        }
        if not writer:
            writer = csv.DictWriter(sys.stdout, fieldnames=list(row), lineterminator="\n")
            writer.writeheader()
        writer.writerow(row)
        sys.stdout.flush()
        rows.append(row)
    summarize(rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("archive", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--cache", type=Path)
    run(**vars(p.parse_args()))

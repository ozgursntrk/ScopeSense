"""Assess template matching, near-duplicate retrieval, and optional raw model output."""

import argparse
import io
import os
import zipfile
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from lab.assistant import extract
from lab.catalog import EDITIONS, LIBRARY, REPORT
from lab.page_match import suggest
from lab.spice import SpiceRunner


def cases(archive, folder):
    with zipfile.ZipFile(archive) as bag:
        for name in bag.namelist():
            if name.lower().endswith(".pdf") and "Exp" in name and "BSS" not in name:
                yield bag.read(name)
    for name in ("mit002", "mit101", "colorado", "kansas", "berkeleyRef"):
        yield (folder / (name + ".pdf")).read_bytes()


def verify(archive, folder, automatic=False):
    totals = Counter()
    seen = set()
    for raw in cases(archive, folder):
        digest = sha256(raw).hexdigest()
        key = next((k for k, h in EDITIONS.items() if h == digest), None)
        page = 0
        if key:
            seen.add(key)
            r = extract(raw)
            assert r["method"] == "Reviewed template"
            page = r["page"]
            assert r["netlist"] == LIBRARY[key]["netlist"]
            assert r["questions"] and r["readings"]
            vpp = SpiceRunner().run(r["netlist"], r["config"])["vpp"]
            totals["reviewed"] += 1
            print(key, "page", page, round(vpp, 6), "Vpp", flush=True)
            if automatic:
                totals["automatic_tests"] += 1
                try:
                    d = extract(raw, page, True)
                    v = SpiceRunner().run(d["netlist"], d["config"])["vpp"]
                    totals["automatic_executable"] += 1
                    print("Requires visual verification", d["netlist"], v, flush=True)
                except ValueError as e:
                    print("Draft failed", str(e)[:96], flush=True)
        elif digest == REPORT:
            try:
                extract(raw)
            except ValueError:
                totals["recognized_report"] += 1
            else:
                raise AssertionError("Report used as a circuit")
        else:
            raise ValueError("Unexpected edition. Review it separately.")
        with pdfium.PdfDocument(raw) as pdf:
            for i in range(len(pdf)):
                p = pdf[i]
                im = p.render(scale=1100 / max(p.get_size())).to_pil().convert("RGB")
                if i + 1 != page:
                    totals["other_pages"] += 1
                    totals["false_matches"] += int(suggest(im) is not None)
                    continue
                for angle in (0, 1.5, -2.5):
                    buf = io.BytesIO()
                    im.rotate(angle, fillcolor="white", resample=Image.Resampling.BICUBIC).resize(
                        (540, 720)
                    ).save(buf, "JPEG", quality=58)
                    guess = suggest(Image.open(io.BytesIO(buf.getvalue())))
                    totals["perturbed"] += 1
                    if guess == key:
                        totals["correct"] += 1
                        assert extract(buf.getvalue())["method"] == "Similar page"
                    elif guess is not None:
                        totals["wrong"] += 1
                    else:
                        totals["abstained"] += 1
    assert seen == set(EDITIONS)
    print(dict(totals))


if __name__ == "__main__":
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
    django.setup()
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--automatic", action="store_true")
    verify(**vars(parser.parse_args()))

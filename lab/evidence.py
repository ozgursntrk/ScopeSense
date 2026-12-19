"""Summarize archived numeric measurements. No images or student records are served."""

import csv
from pathlib import Path

from .catalog import LIBRARY


def records(name):
    with (Path(__file__).resolve().parents[1] / "docs" / name).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def check(r, prefix, k, tol):
    return bool(
        r[prefix + k] and r[k] and abs(float(r[prefix + k]) / float(r[k]) - 1) <= tol + 1e-8
    )


def evidence():
    photos = records("photos.csv")
    groups = []
    for group, title in [("school", "EE315"), ("public", "Public photos")]:
        subset = [r for r in photos if (r["group"] == "school") == (group == "school")]
        scores = []
        for label, prefix, key, tol in [
            ("Read voltage scale", "ocr_", "vdiv", 0.02),
            ("Read time scale", "ocr_", "sdiv", 0.02),
            ("Read printed Vpp", "ocr_", "vpp", 0.02),
            ("Read frequency", "ocr_", "frequency", 0.02),
            ("Recover Vpp", "auto_", "vpp", 0.10),
            ("Recover frequency", "auto_", "frequency", 0.05),
        ]:
            tested = [r for r in subset if r[key]]
            scores.append(
                {
                    "name": label,
                    "ok": sum(check(r, prefix, key, tol) for r in tested),
                    "total": len(tested),
                }
            )
        eligible = [r for r in subset if r["frequency"] and r["vpp"]]
        accepted = sum(
            r["auto_status"] == "eligible"
            and check(r, "auto_", "vpp", 0.1)
            and check(r, "auto_", "frequency", 0.05)
            for r in eligible
        )
        groups.append(
            dict(
                title=title,
                count=len(subset),
                scores=scores,
                eligible=len(eligible),
                accepted=accepted,
            )
        )
    sims = [
        dict(
            title=LIBRARY[r["case"]]["title"],
            course=LIBRARY[r["case"]]["course"],
            ng=float(r["vpp_V"]),
            lt=float(r["lt_vpp_V"]),
            error=float(r["rmse_pct"]),
            asc=r["lt_asc"],
        )
        for r in records("circuits.csv")
    ]
    return {"photos": groups, "simulations": sims}

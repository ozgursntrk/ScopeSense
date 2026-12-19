"""Run from the project root with python -m tools.verify_circuits [--lt]."""

import argparse
import csv
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from lab.catalog import LIBRARY
from lab.exchange import read_circuit
from lab.ltspice import simulate
from lab.schematic import asc, svg
from lab.spice import SpiceRunner, deck, parse, scalar


def check_drawing(net, path):
    # Exported ASC only. No third-party schematic or directive reaches LTspice.
    with tempfile.TemporaryDirectory() as folder:
        p = Path(folder) / "export.asc"
        p.write_text(asc(net), encoding="ascii")
        subprocess.run(
            [str(path), "-netlist", "export.asc"],
            cwd=folder,
            timeout=45,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        rows = (
            p.with_suffix(".net")
            .read_text(encoding="utf-8-sig")
            .replace("µ", "u")
            .replace("μ", "u")
            .splitlines()
        )
        by_name = {r.split()[0].upper(): r.split()[1:] for r in rows if r and r[0] not in "*.;"}
        for name, nodes, value in parse(net):
            terms = by_name[name]
            if name.startswith("Q") and len(terms) == 5:
                # LTspice emits an explicit grounded substrate on a 3-pin BJT.
                assert terms[3] == "0"
                terms = terms[:3] + terms[4:]
            assert [a.lower() for a in terms[: len(nodes)]] == nodes, (name, terms, nodes)
            assert terms[len(nodes)].lower() == value.lower(), (name, terms, value)


def evaluate(lt=False, netlist=False):
    for k, d in LIBRARY.items():
        net = d["netlist"]
        cfg = d["config"]
        assert parse(read_circuit(asc(net).encode(), ".asc")["netlist"]) == parse(net)
        reimport = read_circuit(deck(net, cfg, True).encode(), ".cir")
        for a, b in zip(parse(net), parse(reimport["netlist"]), strict=True):
            assert a[:2] == b[:2] and (a[2] == b[2] or abs(scalar(a[2]) - scalar(b[2])) < 1e-8)
        assert reimport["config"]["waveform"] == cfg["waveform"]
        ET.fromstring(svg(net))
        r = SpiceRunner().run(net, cfg)
        result = dict(
            case=k, components=len(parse(net)), dc_V=r["dc"], vpp_V=r["vpp"], asc="pass", cir="pass"
        )
        if lt:
            other = simulate(net, cfg)
            result.update(
                lt_vpp_V=other["vpp"],
                rmse_V=other["difference"],
                rmse_pct=100 * other["difference"] / r["vpp"],
            )
        if netlist:
            exe = Path(
                os.getenv("LTSPICE", Path.home() / "AppData/Local/Programs/ADI/LTspice/LTspice.exe")
            )
            try:
                check_drawing(net, exe)
                result.update(lt_asc="pass")
            except Exception as e:
                print(k, str(e)[:120], file=sys.stderr, flush=True)
                result.update(lt_asc="fail")
        yield result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--lt", action="store_true")
    parser.add_argument("--netlist", action="store_true")
    args = parser.parse_args()
    writer = None
    failed = False
    for row in evaluate(args.lt, args.netlist):
        if writer is None:
            writer = csv.DictWriter(sys.stdout, fieldnames=list(row), lineterminator="\n")
            writer.writeheader()
        writer.writerow(row)
        sys.stdout.flush()
        failed |= row.get("lt_asc") == "fail" or row.get("rmse_pct", 0) > 1
    sys.exit(1 if failed else 0)

"""Compare with the installed Windows LTspice engine using a rebuilt, validated deck."""

import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from .schematic import import_asc
from .spice import SpiceRunner, circuit, deck


def simulate(net, config):
    from spicelib import RawRead

    exe = Path(os.getenv("LTSPICE", Path.home() / "AppData/Local/Programs/ADI/LTspice/LTspice.exe"))
    if not exe.exists():
        raise ValueError("LTspice not installed on the server computer.")
    _, output, _, _ = circuit(net, config)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "run.cir").write_text(deck(net, config, True), encoding="ascii")
        subprocess.run(
            [str(exe), "-b", "run.cir"],
            cwd=td,
            check=False,
            timeout=40,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if not (root / "run.raw").is_file():
            raise ValueError("LTspice could not simulate this circuit. Check the source and model.")
        raw = RawRead(root / "run.raw")
        t = np.abs(np.array(raw.get_trace("time").get_wave()))
        v = np.array(raw.get_trace("V(" + output + ")").get_wave())
        sim = SpiceRunner().run(net, config)
        x, y = np.array(sim["wave"]).T
        start = 8 / sim["frequency"]
        if len(t) < 128 or t[0] > start + 2e-3 / sim["frequency"] or t[-1] < start + x[-1]:
            raise ValueError("LTspice did not capture a complete comparison interval.")
        wave = np.interp(x + start, t, v)
        return {
            "wave": np.column_stack([x, wave]).tolist(),
            "vpp": float(np.ptp(wave)),
            "difference": float(np.sqrt(np.mean((wave - y) ** 2))),
        }


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("file", type=Path, help="A ScopeSense ASC or a components-only netlist")
    p.add_argument("--frequency", type=float, default=1000)
    p.add_argument("--amplitude", type=float, default=1)
    p.add_argument("--output", default="out")
    args = p.parse_args()
    net = (
        import_asc(args.file.read_bytes())
        if args.file.suffix.lower() == ".asc"
        else args.file.read_text()
    )
    result = simulate(net, vars(args))
    dest = args.file.with_suffix(".lt.csv")
    np.savetxt(dest, result["wave"], delimiter=",", header="time,voltage", comments="")
    print(
        f"Vpp {result['vpp']:.6g} V | LTspice to ngspice RMS difference {result['difference']:.6g} V | {dest}"
    )

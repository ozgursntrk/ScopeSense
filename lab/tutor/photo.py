"""A photo of a real scope becomes a reading. The student confirms the scales first."""

import base64
import io

import numpy as np
from PIL import Image

from .. import assistant
from ..signals import metrics
from ..trace import trace_image
from ..vision import locate


def look(raw):
    """Find the screen, and read the printed scales if the local vision model is running."""
    screen = locate(raw)
    try:
        read = assistant.screen(raw)
    except ValueError:
        read = {}
    picture = Image.fromarray(screen.panel).convert("RGB")
    picture.thumbnail((900, 640))
    out = io.BytesIO()
    picture.save(out, format="JPEG", quality=82)
    return {
        "picture": "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode(),
        "vdiv": read.get("vdiv"),
        "sdiv": read.get("sdiv"),
        "found_screen": screen.style not in ("grid", "split-spectrum"),
    }


def measure(raw, volts, seconds, channel, circuit, values):
    if channel not in ("yellow", "cyan"):
        raise ValueError("Choose the yellow or the cyan trace.")
    t, y, _, info = trace_image(raw, {"vdiv": volts, "sdiv": seconds, "channel": channel})
    m = metrics(t, y)
    if not m.get("frequency"):
        raise ValueError("I can't find a repeating wave. Show at least two full cycles.")
    sim = circuit.run(values)
    drive = 1 / sim["period"]
    cycles = min(3, (t[-1] - t[0]) * m["frequency"])
    grid = np.linspace(0, cycles / m["frequency"], 240)
    start = t[0]
    middle = (y.max() + y.min()) / 2
    rising = np.flatnonzero((y[:-1] < middle) & (y[1:] >= middle))
    if len(rising) and t[-1] - t[rising[0]] >= grid[-1]:
        start = t[rising[0]]
    reference = np.array(sim["out"])
    ref_middle = (reference.max() + reference.min()) / 2
    first = int(np.argmax((reference < ref_middle) & (np.roll(reference, -1) >= ref_middle)))
    phase = (grid * drive * len(reference) + first).astype(int) % len(reference)
    off = m["frequency"] / drive
    notes = []
    if not 0.92 < off < 1.08:
        notes.append(f"Your scope shows {m['frequency']:.0f} Hz, but this circuit is set to {drive:.0f} Hz.")
    if info.get("quality") == "Low":
        notes.append("The photo is hard to read. Retake it straight on, without glare.")
    elif not info.get("auto_evaluation_eligible"):
        notes.append("Compare the number with the scope before you trust it.")
    return {
        "vpp": float(f"{m['vpp']:.3g}"),
        "frequency": float(f"{m['frequency']:.4g}"),
        "wave": np.interp(start + grid, t, y - middle).round(4).tolist(),
        "expected": (reference[phase] - ref_middle).round(4).tolist(),
        "span_ms": float(f"{grid[-1] * 1000:.3g}"),
        "notes": notes,
    }

import csv
import math
from io import StringIO

import numpy as np
from scipy.optimize import minimize_scalar


def read_csv(raw):
    text = raw.decode("utf-8-sig", errors="replace")
    pairs = []
    for line in text.splitlines():
        p = next(csv.reader(StringIO(line), delimiter=";" if ";" in line else ","), [])
        try:
            pairs.append([float(v.strip().replace(",", ".")) for v in (p[0], p[1])])
        except (ValueError, IndexError):
            continue
        if len(pairs) > 300000:
            raise ValueError("Use at most 300,000 samples.")
    if len(pairs) < 32:
        raise ValueError("CSV needs at least 32 numeric time,voltage rows.")
    t, y = np.array(pairs).T
    if (
        not np.isfinite([t, y]).all()
        or not np.all(np.diff(t) > 0)
        or t[-1] - t[0] < 1e-10
        or np.max(abs(y)) > 1e7
    ):
        raise ValueError("Use finite volts and strictly increasing time in seconds.")
    x = np.linspace(0, t[-1] - t[0], min(65536, len(t)))
    return x, np.interp(x, t - t[0], y)


def metrics(t, y):
    dt = (t[-1] - t[0]) / (len(t) - 1)
    t = t - t[0]
    vpp = float(np.ptp(y))
    result = {
        "vpp": vpp,
        "rms": float(np.sqrt(np.mean(y * y))),
        "offset": float(y.mean()),
        "frequency": None,
        "phase": None,
        "thd": None,
        "noise": None,
    }
    if vpp < 1e-9:
        return result
    spectrum = abs(np.fft.rfft((y - y.mean()) * np.hanning(len(t))))
    idx = np.argmax(spectrum[1:]) + 1
    if idx < 2 or idx > len(t) // 4:
        return result
    df = 1 / (len(t) * dt)

    def score(f):
        w = 2 * np.pi * t * f
        mat = np.column_stack([np.ones(len(t)), np.sin(w), np.cos(w)])
        a = np.linalg.lstsq(mat, y, rcond=None)[0]
        return np.mean((mat @ a - y) ** 2)

    f = float(
        minimize_scalar(score, bounds=((idx - 0.65) * df, (idx + 0.65) * df), method="bounded").x
    )
    w = 2 * np.pi * f * t
    harmonics = min(10, int(0.49 / dt / f))
    columns = [np.ones(len(t))]
    for k in range(1, harmonics + 1):
        columns.extend([np.sin(k * w), np.cos(k * w)])
    mat = np.column_stack(columns)
    a = np.linalg.lstsq(mat, y, rcond=None)[0]
    result.update(
        frequency=f,
        period=1.0 / f,
        phase=math.degrees(math.atan2(a[2], a[1])),
        thd=100 * float(np.linalg.norm(a[3:]) / max(1e-12, np.linalg.norm(a[1:3]))),
        noise=float(np.sqrt(np.mean((y - mat @ a) ** 2))),
    )
    return result


ADVICE = {
    "Clipping": [
        "Check the peaks against the supply rails.",
        "Reduce the source amplitude, then check the bias point.",
    ],
    "DC offset": [
        "Check the scope coupling and the ground marker.",
        "Measure the DC bias before reconnecting the input.",
    ],
    "Excess noise": [
        "Shorten the probe ground lead.",
        "Compare with bandwidth limiting enabled.",
    ],
    "Distortion": [
        "Check device orientation and bias.",
        "Inspect the output at a lower drive level.",
    ],
    "Wrong frequency": [
        "Confirm generator units and time per division.",
        "Capture at least four full cycles.",
    ],
    "Amplitude mismatch": [
        "Match the probe attenuation to the channel setting.",
        "Check the source load setting and component values.",
    ],
    "Normal": ["Compare the measured and predicted values in the table."],
    "Uncertain": [
        "Review the channel scale and trigger.",
        "Capture at least four periods as CSV.",
    ],
}


def diagnose(m, ref, y=None):
    amp = max(ref["vpp"], 0.001)
    f = m.get("frequency")
    if f and abs(f / ref.get("signal_hz", ref["frequency"]) - 1) > 0.08:
        return "Wrong frequency"
    if m.get("offset") is not None and abs(m["offset"] - ref["offset"]) > max(0.08 * amp, 0.03):
        return "DC offset"
    if (m.get("noise") or 0) > 0.03 * amp:
        return "Excess noise"
    if (m.get("thd") or 0) > 6:
        base = np.array(ref["wave"])[:, 1]
        if y is not None and (
            (
                np.mean(np.isclose(y, np.max(y), atol=amp * 0.004)) > 0.13
                and np.mean(np.isclose(base, np.max(base), atol=amp * 0.004)) < 0.13
            )
            or (
                np.mean(np.isclose(y, np.min(y), atol=amp * 0.004)) > 0.13
                and np.mean(np.isclose(base, np.min(base), atol=amp * 0.004)) < 0.13
            )
        ):
            return "Clipping"
        if (metrics(np.array(ref["wave"])[:, 0], base)["thd"] or 0) + 5 < m["thd"]:
            return "Distortion"
    if m.get("vpp") is not None and abs(m["vpp"] - ref["vpp"]) > amp * 0.13:
        return "Amplitude mismatch"
    return "Normal" if f and m.get("vpp") is not None else "Uncertain"


def analyze(t, y, ref, known_zero=True):
    m = metrics(t, y)
    if not known_zero:
        m["offset"] = m["rms"] = None
    model = None
    if known_zero and ref["vpp"] > 1e-4 and (metrics(*np.array(ref["wave"]).T)["thd"] or 0) < 5:
        try:
            from .classifier import classify

            model = classify(t, y, ref)
        except (ImportError, OSError):
            pass
    label = diagnose(m, ref, y)
    if (
        model
        and label in ("Normal", "Distortion", "Amplitude mismatch")
        and model["label"] in ("Clipping", "Distortion", "Excess noise")
        and model["confidence"] > 0.95
        and (m["thd"] or 0) > 3
    ):
        label = model["label"]
    n = min(len(t), max(1, np.searchsorted(t, 4 / ref["frequency"]) + 1))
    ix = np.linspace(0, n - 1, min(n, 1024), dtype=int)
    return {
        "metrics": m,
        "label": label,
        "advice": ADVICE[label],
        "model": model,
        "wave": np.column_stack([t[ix], y[ix]]).tolist(),
    }


def trace(raw, options):
    from .trace import trace_image

    return trace_image(raw, options)[:3]

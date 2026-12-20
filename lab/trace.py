"""Recover one colour channel from a photographed scope grid."""

import cv2
import numpy as np
from scipy.ndimage import median_filter
from scipy.signal import find_peaks

from .spice import bounded
from .vision import locate


def centerline(img, channel, style="grid"):
    # Saturation alone responds to blue menu backgrounds. Require a local colour contrast.
    h, w = img.shape[:2]
    r, g, b = cv2.split(img.astype(np.float32))
    if channel == "yellow":
        score = np.minimum(r, g) - b
    elif channel == "cyan":
        score = np.minimum(g, b) - r
    elif channel == "green":
        score = g - np.maximum(r, b)
    elif channel == "magenta":
        score = np.minimum(r, b) - g
    else:
        raise ValueError("Select a supported trace colour.")
    score -= np.maximum(0, np.median(score, axis=0))
    peak = np.max(score, axis=0)
    threshold = np.clip(np.percentile(peak, 67) * 0.30, 13, 54)
    mask = (score > threshold) & (np.maximum.reduce([r, g, b]) > 75)
    # Reject lettering in the outer instrument legends and full-height cursor lines.
    if mask[: int(0.14 * h)].mean(1).max(initial=0) > 0.45:
        mask[: int(0.035 * h)] = False
    if style != "grid":
        mask[: round(0.022 * h)] = False
        mask[: round(0.08 * h), round(0.46 * w) : round(0.54 * w)] = False
        mask[round(0.975 * h) :] = False
        mask[:, : round(0.01 * w)] = False
        mask[:, round(0.991 * w) :] = False
        if style == "side-menu":
            mask[round(0.89 * h) :, round(0.63 * w) :] = False
            mask[: round(0.16 * h), : round(0.36 * w)] = False
    mask[:, mask.mean(0) > 0.45] = False
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype("uint8"))
    good = (stats[:, 4] >= max(3, w // 230)) & (stats[:, 2] >= max(2, w // 320))
    if style != "grid":
        # Thin horizontal reference cursors are not a signal.
        good &= ~((stats[:, 2] > w * 0.62) & (stats[:, 3] < h * 0.022))
    good[0] = False
    mask = good[labels]
    cols = np.flatnonzero(mask.any(axis=0))
    coverage = len(cols) / w
    if coverage < 0.52:
        raise ValueError(
            "Trace obscured or too faint. Select the other channel, adjust the crop or use CSV."
        )
    # Median prevents a few bright pixels from deciding the centre of a thick trace.
    yy = np.array([np.median(np.flatnonzero(mask[:, x])) for x in cols])
    span = np.ptp(np.percentile(yy, [2, 98]))
    if span < h * 0.025:
        raise ValueError("Too little vertical excursion to resolve a waveform.")
    line = median_filter(
        np.interp(np.arange(w), cols, yy), size=max(3, (w // 170) | 1), mode="nearest"
    )
    return line, coverage


def verify_period(t, y):
    from .signals import metrics

    m = metrics(t, y)
    cycles = (m["frequency"] or 0) * (t[-1] - t[0])
    if cycles < 1.9:
        raise ValueError(
            "No reliable period. Include at least two full cycles or confirm printed readings."
        )
    lag = round((len(t) - 1) / cycles)
    a, b = y[:-lag], y[lag:]
    a, b = a - a.mean(), b - b.mean()
    similarity = float(np.dot(a, b) / max(np.linalg.norm(a) * np.linalg.norm(b), 1e-30))
    if similarity < 0.65:
        raise ValueError(
            "The waveform does not repeat consistently. Check for a single transition, cursors or interference."
        )
    return m, similarity


def _spike_guard(line, height):
    """Clamp isolated extreme spike outliers without attenuating sharp triangle/rectifier peaks."""
    lo, hi = np.percentile(line, [0.2, 99.8])
    smooth = median_filter(line, size=max(5, (len(line) // 80) | 1), mode="nearest")
    spike = np.abs(line - smooth) > max(4.0, height * 0.05)
    return np.where(spike, np.clip(line, lo, hi), line)


def assess_capture_quality(img, coverage, similarity, estimate, dx):
    """Estimate capture reliability (0-1) and concrete user tips for low-quality photos."""
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    glare = float(np.mean((img[:, :, 0] > 245) & (img[:, :, 1] > 245) & (img[:, :, 2] > 245)))
    suggestions = []
    if coverage < 0.78:
        suggestions.append(
            "Part of the trace was obscured or faint. Increase trace intensity, avoid menus, or use manual crop."
        )
    if similarity < 0.85:
        suggestions.append(
            "Waveform repeatability is moderate. Adjust time/div to display 3 to 5 stable cycles."
        )
    if glare > 0.04:
        suggestions.append(
            "Screen glare detected. Tilt the camera slightly or dim overhead lights to reduce reflections."
        )
    if sharpness < 35.0:
        suggestions.append("Image appears slightly soft. Tap to focus on the oscilloscope graticule.")
    if estimate is not None and abs(estimate - dx) > 1:
        suggestions.append(
            f"Detected roughly {estimate} horizontal divisions instead of {dx:g}. Verify division counts."
        )

    score = (
        0.45 * min(1.0, max(0.0, (coverage - 0.50) / 0.45))
        + 0.40 * min(1.0, max(0.0, (similarity - 0.65) / 0.33))
        + 0.15 * (1.0 - min(1.0, glare / 0.08))
    )
    score = round(float(np.clip(score, 0.0, 1.0)), 3)
    quality = "High" if score >= 0.80 else "Medium" if score >= 0.55 else "Low"
    return {
        "confidence": score,
        "quality": quality,
        "glare": round(glare, 4),
        "sharpness": round(sharpness, 1),
        "suggestions": suggestions,
    }


def trace_image(raw, options, screen=None):
    screen = screen or locate(raw)
    crop = options.get("crop")
    if crop:
        left, t, r, b = [bounded(i, 0, 100) / 100 for i in crop]
        h, w = screen.image.shape[:2]
        img = screen.image[int(t * h) : int(b * h), int(left * w) : int(r * w)]
    elif screen.style == "split-spectrum":
        raise ValueError(
            "Split time/FFT display. Crop just the time trace and enter its division count."
        )
    else:
        img = screen.grid() if screen.style != "grid" else screen.image
    h, w = img.shape[:2]
    if min(h, w) < 50:
        raise ValueError("Select a larger grid.")
    dy = bounded(options.get("divy", screen.divisions[1]), 2, 24)
    dx = bounded(options.get("divx", screen.divisions[0]), 2, 24)
    ch = options.get("channel", "yellow")
    line, coverage = centerline(img, ch, "grid" if crop else screen.style)
    if not crop and screen.style != "grid":
        line = _spike_guard(line, h)
    if not options.get("vdiv") or not options.get("sdiv"):
        raise ValueError("Check volts/div and seconds/div before extracting.")
    zero = bounded(options.get("zero", 50), 0, 100) / 100
    y = (zero - line / (h - 1)) * dy * bounded(options["vdiv"], 1e-9, 1e5)
    t = np.arange(w) / (w - 1) * dx * bounded(options["sdiv"], 1e-12, 100)
    _, similarity = verify_period(t, y)
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    peaks = find_peaks(gray.mean(0), distance=max(2, w // 25), prominence=13)[0]
    estimate = None
    if len(peaks) > 4 and np.std(np.diff(peaks)) < 0.12 * np.mean(np.diff(peaks)):
        estimate = round(w / np.median(np.diff(peaks)))
    qual = assess_capture_quality(img, coverage, similarity, estimate, dx)
    return (
        t,
        y,
        estimate,
        {
            "coverage": round(coverage, 3),
            "period_correlation": round(similarity, 3),
            "style": screen.style,
            "channel": ch,
            "divx": dx,
            "divy": dy,
            "zero": 100 * zero,
            **qual,
        },
    )


def transfer(raw, opt):
    """Use one camera time axis for two channels of any supported colours. No absolute ground needed."""
    from .signals import metrics

    screen = locate(raw)
    in_ch = str(opt.get("input", "yellow")).lower()
    if opt.get("output"):
        out_ch = str(opt["output"]).lower()
        ch_pairs = [(in_ch, "vdiv", "vpp"), (out_ch, "vdiv2", "vpp2")]
        if in_ch == out_ch:
            raise ValueError("Select two different trace colours for input and output.")
        reverse = False
    else:
        # Backward-compatible yellow/cyan toggle
        reverse = in_ch == "cyan"
        ch_pairs = [("yellow", "vdiv", "vpp"), ("cyan", "vdiv2", "vpp2")]

    samples = []
    for color, vkey, ppkey in ch_pairs:
        t, y, _, info = trace_image(raw, {**opt, "channel": color, "vdiv": opt.get(vkey)}, screen)
        y = y - y.mean()
        m = metrics(t, y)
        label = opt.get(ppkey)
        if label and abs(m["vpp"] / bounded(label, 1e-10, 1e9) - 1) > 0.12:
            raise ValueError(
                f"Check {color} Vpp. Curve reads {m['vpp']:.4g} V. Verify the label, scale and crop."
            )
        samples.append((y, m, info))
    (x, mx, ix), (y, my, iy) = samples[::-1] if reverse else samples
    f = mx["frequency"]
    if abs(my["frequency"] / f - 1) > 0.06:
        raise ValueError(
            "Channels have different fundamental frequencies. Verify the probe selection."
        )
    omega = t * 2 * np.pi * f
    basis = np.column_stack((np.ones_like(t), np.sin(omega), np.cos(omega)))

    def fundamental(v):
        _, s, c = np.linalg.lstsq(basis, v, rcond=None)[0]
        amp = float(np.hypot(s, c))
        if amp < 0.10 * np.ptp(v):
            raise ValueError("Weak shared fundamental. Try a cleaner capture.")
        return complex(s, c)

    h = fundamental(y) / fundamental(x)
    return {
        "gain": float(20 * np.log10(abs(h))),
        "phase": float(np.angle(h, deg=True)),
        "frequency": f,
        "period": 1.0 / f,
        "confidence": round(min(ix["confidence"], iy["confidence"]), 3),
        "input": ix,
        "output": iy,
        "input_vpp": mx["vpp"],
        "output_vpp": my["vpp"],
        "samples": np.column_stack((t, x, y)).tolist(),
        "warning": "Compare the fundamental only. Inspect distortion or clipping before interpreting the gain."
        if max(mx["thd"] or 0, my["thd"] or 0) > 10
        else "",
    }

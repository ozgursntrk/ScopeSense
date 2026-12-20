"""Recover one colour channel from a photographed scope grid."""

import math

import cv2
import numpy as np
from scipy.ndimage import median_filter
from scipy.signal import find_peaks

from .spice import bounded
from .vision import locate, perspective_strength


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
    # Bridge tiny one or two pixel gaps from grid crossings/JPEG artefacts without
    # inventing long segments across a glare reflection.
    bridged = cv2.morphologyEx(
        mask.astype("uint8"), cv2.MORPH_CLOSE, np.ones((1, max(3, w // 120)), np.uint8)
    ).astype(bool)
    if bridged.any():
        mask = bridged
    cols = np.flatnonzero(mask.any(axis=0))
    coverage = len(cols) / w
    if coverage < 0.52:
        raise ValueError(
            "Trace obscured or too faint. Keep menus/cursors off the waveform, raise trace "
            "intensity, crop just the graticule or use CSV."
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
    frequency = m.get("frequency")
    duration = float(t[-1] - t[0])
    cycles = (frequency or 0) * duration
    if not frequency or cycles < 1.9:
        raise ValueError(
            "No reliable period. Include at least three stable cycles (about 3-5) or confirm "
            "the printed frequency and timebase."
        )
    period = 1.0 / frequency
    # Compare one period apart with interpolation so fractional cycle counts do not
    # introduce a phase shift that falsely lowers repeatability.
    valid = t <= t[-1] - period
    if valid.sum() < max(32, len(t) // 5):
        raise ValueError(
            "Not enough repeated cycles. Adjust time/div to show 3 to 5 full cycles between "
            "the screen edges."
        )
    tv = t[valid]
    shifted = np.interp(tv + period, t, y)
    a = y[valid] - float(np.mean(y[valid]))
    b = shifted - float(np.mean(shifted))
    similarity = float(np.dot(a, b) / max(np.linalg.norm(a) * np.linalg.norm(b), 1e-30))
    if similarity < 0.65:
        raise ValueError(
            "The waveform does not repeat consistently. Show 3-5 stable cycles with a stable "
            "trigger; avoid a single edge, cursor lines or glare across the trace."
        )
    return m, similarity


def _spike_guard(line, height):
    """Clamp isolated extreme spike outliers without attenuating sharp triangle/rectifier peaks."""
    lo, hi = np.percentile(line, [0.2, 99.8])
    smooth = median_filter(line, size=max(5, (len(line) // 80) | 1), mode="nearest")
    spike = np.abs(line - smooth) > max(4.0, height * 0.05)
    return np.where(spike, np.clip(line, lo, hi), line)


def assess_capture_quality(
    img,
    coverage,
    similarity,
    estimate,
    dx,
    *,
    perspective=0.0,
    noise_ratio=0.0,
    clipped=False,
):
    """Estimate capture reliability (0-1) and concrete user tips for low-quality photos."""
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    # Normalize the sharpness measure on a common scale so high-resolution phone
    # photos and scope screenshots get comparable scores.
    h, w = gray.shape[:2]
    if max(h, w) > 1000:
        scale = 1000.0 / max(h, w)
        sharp_gray = cv2.resize(
            gray, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA
        )
    else:
        sharp_gray = gray
    sharpness = float(cv2.Laplacian(sharp_gray, cv2.CV_64F).var())
    glare = float(np.mean((img[:, :, 0] > 245) & (img[:, :, 1] > 245) & (img[:, :, 2] > 245)))
    sharp_score = float(np.clip((math.sqrt(max(sharpness, 0.0)) - 1.5) / 14.0, 0.0, 1.0))
    glare_score = 1.0 - min(1.0, glare / 0.08)
    perspective = float(np.clip(perspective, 0.0, 1.0))
    perspective_score = 1.0 - min(1.0, perspective / 0.8)
    noise_ratio = float(max(0.0, noise_ratio))
    noise_score = 1.0 - min(1.0, max(0.0, noise_ratio - 0.03) / 0.15)
    suggestions = []
    if coverage < 0.78:
        suggestions.append(
            "Part of the trace was obscured or faint. Keep the channel menu off the waveform, "
            "increase trace intensity, or use manual crop."
        )
    if similarity < 0.85:
        suggestions.append(
            "Waveform repeatability is moderate. Trigger on the signal and adjust time/div to "
            "display 3 to 5 stable cycles."
        )
    if glare > 0.04:
        suggestions.append(
            "Screen glare detected. Tilt the camera slightly, dim overhead lights or shade the "
            "reflection to reduce washed-out trace segments."
        )
    if sharpness < 70.0:
        suggestions.append(
            "Image appears soft or out of focus. Tap to focus on the oscilloscope graticule, "
            "hold the phone steady and avoid digital zoom."
        )
    if perspective > 0.18:
        suggestions.append(
            "The screen is photographed at an angle. Hold the phone parallel to the display "
            "(keep the grid rectangular) to avoid scale errors."
        )
    if noise_ratio > 0.04:
        suggestions.append(
            "The extracted trace is noisy. Enable scope averaging/bandwidth limit or retake the "
            "photo with more light and less motion blur."
        )
    if clipped:
        suggestions.append(
            "The trace reaches the top/bottom of the grid. Increase volts/div or re-center the "
            "zero line so peaks are not clipped."
        )
    if min(h, w) < 160:
        suggestions.append(
            "The selected grid is small. Move closer or select a higher-resolution capture."
        )
    if estimate is not None and abs(estimate - dx) > 1:
        suggestions.append(
            f"Detected roughly {estimate} horizontal divisions instead of {dx:g}. Verify "
            "horizontal division counts against the graticule."
        )

    score = (
        0.28 * min(1.0, max(0.0, (coverage - 0.50) / 0.45))
        + 0.25 * min(1.0, max(0.0, (similarity - 0.60) / 0.38))
        + 0.22 * glare_score
        + 0.13 * sharp_score
        + 0.06 * perspective_score
        + 0.06 * noise_score
    )
    if sharpness < 70.0:
        score -= 0.12
    if sharpness < 10.0:
        score -= 0.18
    if clipped:
        score -= 0.12
    score = round(float(np.clip(score, 0.0, 1.0)), 3)
    quality = "High" if score >= 0.80 else "Medium" if score >= 0.55 else "Low"
    return {
        "confidence": score,
        "quality": quality,
        "glare": round(glare, 4),
        "sharpness": round(sharpness, 1),
        "perspective": round(perspective, 3),
        "noise_ratio": round(noise_ratio, 4),
        "clipped": bool(clipped),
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
        img = screen.grid()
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
    m, similarity = verify_period(t, y)
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    peaks = find_peaks(gray.mean(0), distance=max(2, w // 25), prominence=13)[0]
    estimate = None
    if len(peaks) > 4 and np.std(np.diff(peaks)) < 0.12 * np.mean(np.diff(peaks)):
        estimate = round(w / np.median(np.diff(peaks)))
    clipped = bool(np.mean(line <= 1.5) > 0.01 or np.mean(line >= h - 2.5) > 0.01)
    noise_ratio = (m.get("noise") or 0.0) / max(m.get("vpp") or 0.0, 1e-9)
    qual = assess_capture_quality(
        img,
        coverage,
        similarity,
        estimate,
        dx,
        perspective=perspective_strength(screen.corners),
        noise_ratio=noise_ratio,
        clipped=clipped,
    )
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
    f = 0.5 * (mx["frequency"] + my["frequency"])
    if abs(my["frequency"] / mx["frequency"] - 1) > 0.06:
        raise ValueError(
            "Channels have different fundamental frequencies. Verify both probes use the same "
            "signal and timebase."
        )
    omega = t * 2 * np.pi * f
    basis = np.column_stack((np.ones_like(t), np.sin(omega), np.cos(omega)))

    def fundamental(v):
        _, s, c = np.linalg.lstsq(basis, v, rcond=None)[0]
        amp = float(np.hypot(s, c))
        if amp < 0.10 * np.ptp(v):
            raise ValueError(
                "Weak shared fundamental. Select the matching trace colour and retake the capture."
            )
        return complex(s, c)

    h = fundamental(y) / fundamental(x)
    distorted = max(mx["thd"] or 0, my["thd"] or 0) > 10
    suggestions = list(
        dict.fromkeys(
            [
                *ix.get("suggestions", []),
                *iy.get("suggestions", []),
                *(
                    [
                        "Distortion/harmonics exceed 10%, so gain and phase may be biased. "
                        "Reduce drive or retake a cleaner capture."
                    ]
                    if distorted
                    else []
                ),
            ]
        )
    )
    confidence = min(ix["confidence"], iy["confidence"])
    if distorted:
        confidence = max(0.0, confidence - 0.12)
    return {
        "gain": float(20 * np.log10(abs(h))),
        "phase": float(np.angle(h, deg=True)),
        "frequency": f,
        "period": 1.0 / f,
        "confidence": round(confidence, 3),
        "input": ix,
        "output": iy,
        "input_vpp": mx["vpp"],
        "output_vpp": my["vpp"],
        "suggestions": suggestions,
        "samples": np.column_stack((t, x, y)).tolist(),
        "warning": "Compare the fundamental only. Inspect distortion or clipping before interpreting the gain."
        if distorted
        else "",
    }

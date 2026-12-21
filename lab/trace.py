"""Recover one colour channel from a photographed scope grid."""

import math

import cv2
import numpy as np
from scipy.ndimage import median_filter
from scipy.signal import find_peaks

from .spice import bounded
from .vision import locate, perspective_strength


def _missing_run(valid):
    """Return the longest run of invalid columns, including leading/trailing gaps."""
    invalid = ~np.asarray(valid, dtype=bool)
    if not invalid.any():
        return 0
    padded = np.concatenate(([False], invalid, [False]))
    edges = np.diff(padded.astype(np.int8))
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1)
    return int(np.max(ends - starts)) if len(starts) else 0


def _extract_centerline(img, channel, style="grid", min_span_ratio=0.025):
    # Saturation alone responds to blue menu backgrounds. Require a local colour contrast.
    h, w = img.shape[:2]
    r, g, b = cv2.split(img.astype(np.float32))
    scores = {
        "yellow": np.minimum(r, g) - b,
        "cyan": np.minimum(g, b) - r,
        "green": g - np.maximum(r, b),
        "magenta": np.minimum(r, b) - g,
    }
    if channel not in scores:
        raise ValueError("Select a supported trace colour.")
    for key in scores:
        scores[key] -= np.maximum(0, np.median(scores[key], axis=0))
    score = scores[channel]
    peak = np.max(score, axis=0)
    threshold = np.clip(np.percentile(peak, 67) * 0.30, 13, 54)
    # Assign blended/crossing pixels to their strongest colour so an additive green
    # trace over a blue graticule cannot masquerade as a second cyan component.
    other = np.maximum.reduce([value for key, value in scores.items() if key != channel])
    mask = (score > threshold) & (score >= other) & (np.maximum.reduce([r, g, b]) > 75)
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
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype("uint8"))
    good = (stats[:, 4] >= max(3, w // 230)) & (stats[:, 2] >= max(2, w // 320))
    # Only reject very thin full-width horizontal cursor rules; a thick horizontal
    # trace can be a legitimate DC waveform.
    good &= ~((stats[:, 2] > w * 0.85) & (stats[:, 3] < max(2, h * 0.004)))
    if style != "grid":
        good &= ~((stats[:, 2] > w * 0.62) & (stats[:, 3] < h * 0.022))
    good[0] = False
    # Coloured graticule text/legend fragments sit inside the same horizontal columns as
    # the waveform. Drop a compact component whose columns are already occupied by the
    # main trace so lettering cannot pull the column median away from the signal.
    min_span = max(6, round(0.01 * w))
    candidates = [i for i in range(1, count) if good[i] and stats[i, 2] >= min_span]
    keep = []
    for i in candidates:
        x0, wi = int(stats[i, 0]), int(stats[i, 2])
        x1 = x0 + wi
        covered = np.zeros(wi, dtype=bool)
        for j in candidates:
            if j == i or stats[j, 2] <= wi:
                continue
            xj0, wj = int(stats[j, 0]), int(stats[j, 2])
            lo = max(x0, xj0)
            hi = min(x1, xj0 + wj)
            if lo < hi:
                covered[lo - x0 : hi - x0] = True
        if float(covered.mean()) < 0.5:
            keep.append(i)
    filtered = np.zeros(count, dtype=bool)
    filtered[keep] = True
    mask = filtered[labels]
    raw_valid = mask.any(axis=0)
    cols = np.flatnonzero(raw_valid)
    # Bridge only short missing runs at column level. Morphological closing of the
    # bitmap would erode the thin tips of sharp triangle/sawtooth/rectified peaks.
    valid = raw_valid.copy()
    bridge_len = max(3, w // 120)
    if len(cols) >= 2:
        padded = np.concatenate(([False], ~raw_valid, [False]))
        edges = np.diff(padded.astype(np.int8))
        starts = np.flatnonzero(edges == 1)
        ends = np.flatnonzero(edges == -1)
        for start, end in zip(starts, ends, strict=False):
            if start > 0 and end < w and (end - start) <= bridge_len:
                valid[start:end] = True
    coverage = float(np.mean(valid))
    if coverage < 0.52:
        raise ValueError(
            "Trace obscured or too faint. Keep menus/cursors off the waveform, raise trace "
            "intensity, crop just the graticule or use CSV."
        )
    # Median prevents a few bright pixels from deciding the centre of a thick trace.
    yy = np.array([np.median(np.flatnonzero(mask[:, x])) for x in cols])
    span = np.ptp(np.percentile(yy, [2, 98]))
    if min_span_ratio > 0 and span < h * min_span_ratio:
        raise ValueError("Too little vertical excursion to resolve a waveform.")
    line = np.interp(np.arange(w), cols, yy)
    diagnostics = {
        "max_gap_fraction": _missing_run(valid) / w,
        "missing_fraction": 1.0 - coverage,
        "coverage": coverage,
    }
    return line, coverage, diagnostics


def centerline(img, channel, style="grid"):
    line, coverage, _ = _extract_centerline(img, channel, style)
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


def _flat_top_evidence(line):
    """Detect flat-topped clipping from edge dwell relative to an ideal sine wave."""
    size = max(5, (len(line) // 80) | 1)
    smooth = median_filter(np.asarray(line, dtype=float), size=size, mode="nearest")
    span = float(np.percentile(smooth, 99.0) - np.percentile(smooth, 1.0))
    if span <= 1e-6:
        return False, 0.0
    tol = max(1.0, 0.015 * span)
    top = float(np.mean(np.abs(smooth - np.max(smooth)) <= tol))
    bottom = float(np.mean(np.abs(smooth - np.min(smooth)) <= tol))
    flat = max(top, bottom)
    c = float(np.clip(1.0 - 2.0 * tol / span, -1.0, 1.0))
    sine_fraction = (math.pi - 2.0 * math.asin(c)) / (2.0 * math.pi)
    threshold = max(0.13, 1.4 * sine_fraction + 0.03)
    return bool(flat > threshold), flat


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
    flat_top=False,
    gap_cycles=0.0,
    distortion=0.0,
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
    gap_cycles = float(max(0.0, gap_cycles))
    distortion = float(max(0.0, distortion))
    noise_score = 1.0 - min(1.0, max(0.0, noise_ratio - 0.006) / 0.12)
    suggestions = []
    if coverage < 0.78:
        suggestions.append(
            "Part of the trace was obscured or faint. Keep the channel menu off the waveform, "
            "increase trace intensity, or use manual crop."
        )
    if gap_cycles > 0.15:
        suggestions.append(
            "A section of the trace is missing across part of a cycle. Keep the waveform "
            "continuous on screen, avoid glare across the trace, or request a retake."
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
    if noise_ratio > 0.006:
        suggestions.append(
            "The extracted trace is noisy. Enable scope averaging/bandwidth limit or retake the "
            "photo with more light and less motion blur."
        )
    if clipped:
        suggestions.append(
            "The trace reaches the top/bottom of the grid. Increase volts/div or re-center the "
            "zero line so peaks are not clipped."
        )
    if flat_top and not clipped:
        suggestions.append(
            "The waveform peaks appear flattened, so the signal may be clipped or strongly "
            "distorted. Reduce the drive or increase volts/div before trusting amplitude or gain."
        )
    if distortion > 10.0:
        suggestions.append(
            "Waveform distortion/harmonics exceed 10%. Amplitude, gain and phase may be biased; "
            "reduce the drive or inspect the circuit for clipping."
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
        0.26 * min(1.0, max(0.0, (coverage - 0.50) / 0.45))
        + 0.24 * min(1.0, max(0.0, (similarity - 0.60) / 0.38))
        + 0.20 * glare_score
        + 0.12 * sharp_score
        + 0.06 * perspective_score
        + 0.12 * noise_score
    )
    if sharpness < 70.0:
        score -= 0.12
    if sharpness < 10.0:
        score -= 0.18
    if noise_ratio > 0.006:
        score -= min(0.30, (noise_ratio - 0.006) * 22.0)
    if noise_ratio > 0.04:
        score = min(score, 0.50)
    if gap_cycles > 0.10:
        score -= 0.18 * min(1.0, (gap_cycles - 0.10) / 0.35)
    if distortion > 10.0:
        score -= 0.10 * min(1.0, (distortion - 10.0) / 30.0)
    if clipped or flat_top:
        score = min(score, 0.50)
    score = round(float(np.clip(score, 0.0, 1.0)), 3)
    quality = "High" if score >= 0.80 else "Medium" if score >= 0.55 else "Low"
    return {
        "confidence": score,
        "quality": quality,
        "glare": round(glare, 4),
        "sharpness": round(sharpness, 1),
        "perspective": round(perspective, 3),
        "noise_ratio": round(noise_ratio, 4),
        "clipped": bool(clipped or flat_top),
        "flat_top": bool(flat_top),
        "max_gap": round(gap_cycles, 3),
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
    line, coverage, diagnostics = _extract_centerline(img, ch, "grid" if crop else screen.style)
    if not crop and screen.style != "grid":
        line = _spike_guard(line, h)
    if not options.get("vdiv") or not options.get("sdiv"):
        raise ValueError("Check volts/div and seconds/div before extracting.")
    zero = bounded(options.get("zero", 50), 0, 100) / 100
    vdiv_value = bounded(options["vdiv"], 1e-9, 1e5)
    sdiv_value = bounded(options["sdiv"], 1e-12, 100)
    y = (zero - line / (h - 1)) * dy * vdiv_value
    t = np.arange(w) / (w - 1) * dx * sdiv_value
    gap_message = (
        "A long section of the trace is missing or obscured. Avoid interpolation across the "
        "gap: keep the full 3-5 cycle waveform visible, remove glare or retake the capture."
    )
    try:
        m, similarity = verify_period(t, y)
    except ValueError as exc:
        if diagnostics["max_gap_fraction"] > 0.10:
            raise ValueError(gap_message) from exc
        raise
    duration = float(t[-1] - t[0])
    frequency = float(m.get("frequency") or 0.0)
    gap_cycles = diagnostics["max_gap_fraction"] * frequency * duration
    if gap_cycles > 0.45:
        raise ValueError(gap_message)
    # A thin median prefilter already removes isolated pixels. When the fitted
    # near-sinusoidal trace is visibly noisy, a wider short-window median filter removes
    # outlier centreline jitter without rounding non-sinusoidal harmonics.
    noise_ratio = (m.get("noise") or 0.0) / max(m.get("vpp") or 0.0, 1e-9)
    if (
        noise_ratio > 0.008
        and (m.get("thd") or 0.0) < 8.0
        and gap_cycles <= 0.10
        and frequency > 0
    ):
        period_columns = (1.0 / frequency) / (dx * sdiv_value) * (w - 1)
        window = int(round(0.10 * period_columns))
        window = max(5, min(window, max(5, int(0.04 * w))))
        if window % 2 == 0:
            window += 1
        if window > 5:
            smooth_line = median_filter(line, size=window, mode="nearest")
            smooth_y = (zero - smooth_line / (h - 1)) * dy * vdiv_value
            try:
                smooth_m, smooth_similarity = verify_period(t, smooth_y)
            except ValueError:
                pass
            else:
                if smooth_m.get("frequency") and smooth_similarity >= 0.75:
                    line, y = smooth_line, smooth_y
                    m, similarity = smooth_m, smooth_similarity
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    peaks = find_peaks(gray.mean(0), distance=max(2, w // 25), prominence=13)[0]
    estimate = None
    if len(peaks) > 4 and np.std(np.diff(peaks)) < 0.12 * np.mean(np.diff(peaks)):
        estimate = round(w / np.median(np.diff(peaks)))
    clipped = bool(np.mean(line <= 1.5) > 0.01 or np.mean(line >= h - 2.5) > 0.01)
    flat_top, _ = _flat_top_evidence(line)
    qual = assess_capture_quality(
        img,
        coverage,
        similarity,
        estimate,
        dx,
        perspective=perspective_strength(screen.corners),
        noise_ratio=noise_ratio,
        clipped=clipped,
        flat_top=flat_top,
        gap_cycles=gap_cycles,
        distortion=float(m.get("thd") or 0.0),
    )
    from .measurement_quality import auto_eligible, clipping_assessment, reliability
    from .waveform_analysis import analyze_waveform

    interior_flat_top = bool(flat_top and not clipped)
    try:
        analysis = analyze_waveform(
            t,
            y,
            known_zero=("zero" in options),
            meta={
                "pixel_volts": vdiv_value * dy / (h - 1),
                "screen_clipped": clipped,
                "interior_flat_top": interior_flat_top,
            },
        )
        waveform_type = analysis["type"]
        waveform_type_confidence = analysis["type_confidence"]
        waveform_ambiguous = analysis["ambiguous"]
        clipping_info = analysis["clipping"]
        measurement_reliability = dict(analysis["reliability"])
        measurement_reliability.setdefault("amplitude", measurement_reliability.get("vpp"))
        eligible = bool(analysis["auto_evaluation_eligible"])
        blockers = list(analysis.get("auto_evaluation_blockers", []))
    except Exception:
        waveform_type = "unknown"
        waveform_type_confidence = 0.0
        waveform_ambiguous = True
        clipping_info = clipping_assessment(
            screen_clipped=clipped,
            flat_top=interior_flat_top,
            signal_clip_fraction=None,
        )
        freq_ok = bool(similarity >= 0.65 and qual["quality"] != "Low")
        amp_ok = bool(not clipped and not flat_top and qual["quality"] != "Low")
        frequency_rel = reliability(
            freq_ok,
            qual["confidence"] if freq_ok else 0.2,
            "" if freq_ok else "weak_periodic_extraction",
        )
        amplitude_rel = reliability(
            amp_ok,
            qual["confidence"] if amp_ok else 0.2,
            "" if amp_ok else "clipped_or_unstable_amplitude",
        )
        measurement_reliability = {
            "frequency": frequency_rel,
            "period": dict(frequency_rel),
            "vpp": amplitude_rel,
            "amplitude": dict(amplitude_rel),
        }
        eligible, blockers = auto_eligible(
            measurement_reliability, ["frequency", "period", "vpp"]
        )
        blockers.append("waveform_analysis_unavailable")
    if gap_cycles > 0.10:
        eligible = False
        if "missing_trace_section" not in blockers:
            blockers.append("missing_trace_section")
        for key in ("vmax", "vmin", "vpp", "amplitude", "rms", "rms_ac", "dc_offset", "duty_cycle"):
            entry = measurement_reliability.get(key)
            if not entry:
                continue
            if not entry.get("reliable", False) and not entry.get("auto_usable", False):
                continue
            updated = dict(entry)
            updated["reliable"] = False
            updated["auto_usable"] = False
            updated["reason"] = "partial_trace_gap_interpolated"
            updated["confidence"] = round(min(float(updated.get("confidence", 0.0)), 0.35), 3)
            measurement_reliability[key] = updated
    if qual["quality"] == "Low":
        eligible = False
        if "low_capture_quality" not in blockers:
            blockers.append("low_capture_quality")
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
            "waveform_type": waveform_type,
            "waveform_type_confidence": round(float(waveform_type_confidence), 3),
            "waveform_ambiguous": bool(waveform_ambiguous),
            "clipping": clipping_info,
            "measurement_reliability": measurement_reliability,
            "auto_evaluation_eligible": bool(eligible),
            "auto_evaluation_blockers": blockers,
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
    distorted = (
        max(mx["thd"] or 0, my["thd"] or 0) > 10
        or bool(ix.get("clipped") or iy.get("clipped") or ix.get("flat_top") or iy.get("flat_top"))
    )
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
    from .measurement_quality import (
        auto_eligible,
        clipping_assessment,
        combine_reliability,
        reliability,
    )

    in_map = ix.get("measurement_reliability", {})
    out_map = iy.get("measurement_reliability", {})
    fallback = reliability(False, 0.2, "missing_measurement_reliability")
    frequency_rel = combine_reliability(
        in_map.get("frequency", fallback), out_map.get("frequency", fallback)
    )
    period_rel = dict(frequency_rel)
    in_vpp_rel = in_map.get("vpp") or in_map.get("amplitude") or fallback
    out_vpp_rel = out_map.get("vpp") or out_map.get("amplitude") or fallback
    in_clip = ix.get("clipping") or clipping_assessment()
    out_clip = iy.get("clipping") or clipping_assessment()
    combined_clip = clipping_assessment(
        screen_clipped=bool(in_clip.get("screen_overflow") or out_clip.get("screen_overflow")),
        flat_top=bool(in_clip.get("signal_clipped") or out_clip.get("signal_clipped")),
        flat_fraction=max(
            float(in_clip.get("flat_fraction", 0.0)),
            float(out_clip.get("flat_fraction", 0.0)),
        ),
        signal_clip_fraction=in_clip.get("signal_clip_fraction")
        or out_clip.get("signal_clip_fraction"),
    )
    clipped_channels = [
        name
        for name, entry in (("input", in_clip), ("output", out_clip))
        if entry.get("detected")
    ]
    gain_rel = None
    if combined_clip["detected"]:
        gain_rel = reliability(
            False,
            0.12,
            f"{'/'.join(clipped_channels)}_{combined_clip['kind']}_clipping_gain_not_recoverable",
            auto_usable=False,
            clipping=combined_clip["kind"],
        )
    elif distorted:
        gain_rel = reliability(
            False,
            0.35,
            "harmonic_distortion_above_10pct_gain_biased",
            auto_usable=False,
        )
    else:
        gain_rel = combine_reliability(in_vpp_rel, out_vpp_rel)
    if combined_clip["screen_overflow"]:
        phase_rel = reliability(
            False,
            0.18,
            "screen_overflow_truncates_fundamental_phase",
            auto_usable=False,
            clipping=combined_clip["kind"],
        )
    elif distorted:
        phase_rel = reliability(
            bool(frequency_rel.get("reliable", False)),
            max(0.2, 0.8 * float(frequency_rel.get("confidence", 0.0))),
            "distortion_or_signal_clipping_fundamental_phase_only",
            auto_usable=False,
            clipping=combined_clip["kind"],
        )
    else:
        phase_rel = combine_reliability(frequency_rel)
    measurement_reliability = {
        "frequency": frequency_rel,
        "period": period_rel,
        "gain": gain_rel,
        "phase": phase_rel,
        "input_vpp": in_vpp_rel,
        "output_vpp": out_vpp_rel,
    }
    eligible, blockers = auto_eligible(
        measurement_reliability, ["frequency", "period", "gain", "phase", "input_vpp", "output_vpp"]
    )
    if distorted and "clipping_or_distortion_detected" not in blockers:
        blockers.append("clipping_or_distortion_detected")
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
        "clipping": combined_clip,
        "input_clipping": in_clip,
        "output_clipping": out_clip,
        "measurement_reliability": measurement_reliability,
        "auto_evaluation_eligible": bool(eligible),
        "auto_evaluation_blockers": blockers,
        "warning": "Compare the fundamental only. Inspect distortion or clipping before interpreting the gain."
        if distorted
        else "",
    }

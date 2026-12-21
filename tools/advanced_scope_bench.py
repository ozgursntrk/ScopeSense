"""Large deterministic synthetic stress benchmark for Phase 2 waveform analysis.

All references are derived from the generated waveform parameters with closed-form
or high-resolution analytic quadrature formulas. The measurement/classification code
is never used as ground truth. Results are synthetic evidence only, not physical scope
accuracy claims.
"""

import argparse
import io
import json
import math
import sys
import time
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lab.trace import transfer  # noqa: E402
from lab.waveform_analysis import WAVEFORM_TYPES, analyze_scope_image  # noqa: E402
from tools.night_scope_bench import COLORS, make_photo, wrap_deg  # noqa: E402

TWO_PI = 2.0 * math.pi
_FOURIER_CACHE = {}


def shape(kind, theta, duty=0.5, clip=0.7):
    theta = np.asarray(theta, dtype=float)
    if kind in ("sine", "clipped_sine", "noisy_unknown"):
        base = np.sin(theta)
        return base if kind == "sine" else np.clip(base, -clip, clip)
    if kind == "square":
        return np.where(np.mod(theta / TWO_PI, 1.0) < 0.5, 1.0, -1.0)
    if kind == "pwm":
        return np.where(np.mod(theta / TWO_PI, 1.0) < duty, 1.0, -1.0)
    if kind == "triangle":
        return (2.0 / math.pi) * np.arcsin(np.sin(theta))
    if kind == "sawtooth":
        return 2.0 * np.mod(theta / TWO_PI, 1.0) - 1.0
    if kind == "half_wave_rectified":
        return np.maximum(np.sin(theta), 0.0)
    if kind == "full_wave_rectified":
        return np.abs(np.sin(theta / 2.0))
    if kind == "dc":
        return np.zeros_like(theta)
    raise ValueError(f"Unknown waveform kind: {kind}")


def _analytic_fourier(kind, duty, clip):
    key = (kind, round(float(duty), 4), round(float(clip), 4))
    if key in _FOURIER_CACHE:
        return _FOURIER_CACHE[key]
    n = 16384
    grid = np.linspace(0.0, TWO_PI, n, endpoint=False)
    vals = shape(kind, grid, duty=duty, clip=clip)
    spectrum = np.fft.rfft(vals)
    mags = 2.0 * np.abs(spectrum) / n
    mags[0] = 0.0
    _FOURIER_CACHE[key] = mags
    return mags


def _analytic_thd(kind, duty, clip, harmonics):
    mags = _analytic_fourier(kind, duty, clip)
    fundamental = float(mags[1]) if len(mags) > 1 else 0.0
    if fundamental <= 1e-12:
        return None
    top = min(len(mags) - 1, harmonics)
    if top < 2:
        return 0.0
    energy = float(np.sum(mags[2 : top + 1] ** 2))
    return 100.0 * math.sqrt(energy) / fundamental


def analytic_reference(kind, *, amp, offset, freq, duty=0.5, clip=0.7, harmonics=25):
    """Closed-form / analytic-quadrature references independent of measurement code."""
    if kind == "dc":
        return {
            "type": "dc",
            "frequency": None,
            "period": None,
            "vmax": offset,
            "vmin": offset,
            "vpp": 0.0,
            "rms": abs(offset),
            "rms_ac": 0.0,
            "dc_offset": offset,
            "duty_cycle": None,
            "rise_time": None,
            "fall_time": None,
            "crest_factor": None,
            "thd_percent": None,
            "overshoot_percent": None,
        }
    if kind == "noisy_unknown":
        return {"type": "noisy_unknown"}
    if kind in ("sine", "triangle", "sawtooth", "square", "pwm"):
        mean, mean_sq, lo, hi = {
            "sine": (0.0, 0.5, -1.0, 1.0),
            "triangle": (0.0, 1.0 / 3.0, -1.0, 1.0),
            "sawtooth": (0.0, 1.0 / 3.0, -1.0, 1.0),
            "square": (0.0, 1.0, -1.0, 1.0),
            "pwm": (2.0 * duty - 1.0, 1.0, -1.0, 1.0),
        }[kind]
    elif kind == "half_wave_rectified":
        mean, mean_sq, lo, hi = 1.0 / math.pi, 0.25, 0.0, 1.0
    elif kind == "full_wave_rectified":
        mean, mean_sq, lo, hi = 2.0 / math.pi, 0.5, 0.0, 1.0
    elif kind == "clipped_sine":
        theta0 = math.asin(clip)
        integral = (theta0 / 2.0 - math.sin(2.0 * theta0) / 4.0) + clip**2 * (
            math.pi / 2.0 - theta0
        )
        mean, mean_sq, lo, hi = 0.0, (2.0 / math.pi) * integral, -clip, clip
    else:
        raise ValueError(f"Unknown waveform kind: {kind}")
    rms_ac = amp * math.sqrt(max(0.0, mean_sq - mean * mean))
    dc = offset + amp * mean
    rms = math.hypot(dc, rms_ac)
    vmax = offset + amp * hi
    vmin = offset + amp * lo
    vpp = vmax - vmin
    if kind == "sine":
        rise = fall = math.asin(0.8) / (math.pi * freq)
    elif kind == "triangle":
        rise = fall = 0.4 / freq
    elif kind == "sawtooth":
        rise, fall = 0.8 / freq, 0.0
    elif kind in ("square", "pwm"):
        rise = fall = 0.0
    elif kind == "half_wave_rectified":
        rise = fall = (math.asin(0.9) - math.asin(0.1)) / (TWO_PI * freq)
    elif kind == "full_wave_rectified":
        rise = fall = (math.asin(0.9) - math.asin(0.1)) / (math.pi * freq)
    else:
        rise = fall = math.asin(0.8 * clip) / (math.pi * freq)
    duty_map = {
        "sine": 0.5,
        "triangle": 0.5,
        "sawtooth": 0.5,
        "square": 0.5,
        "pwm": duty,
        "half_wave_rectified": 1.0 / 3.0,
        "full_wave_rectified": 2.0 / 3.0,
        "clipped_sine": 0.5,
    }
    peak_dev = max(abs(vmax - dc), abs(vmin - dc))
    crest = peak_dev / rms_ac if rms_ac > 1e-15 else None
    thd = _analytic_thd(kind, duty, clip, harmonics)
    return {
        "type": kind,
        "frequency": freq,
        "period": 1.0 / freq,
        "vmax": vmax,
        "vmin": vmin,
        "vpp": vpp,
        "rms": rms,
        "rms_ac": rms_ac,
        "dc_offset": dc,
        "duty_cycle": duty_map[kind],
        "rise_time": rise,
        "fall_time": fall,
        "crest_factor": crest,
        "thd_percent": thd,
        "overshoot_percent": 0.0 if kind in ("square", "pwm") else None,
    }


def _draw_trace(pen, xs, ys, color, width=4):
    if len(xs) >= 2:
        pen.line(list(zip(xs, ys)), fill=color, width=width, joint="curve")


def render_png(
    channels,
    *,
    width,
    height,
    divx=10,
    divy=8,
    freq=1000.0,
    sdiv=0.0005,
    labels=(),
    glare=None,
    missing=(),
    blur=0.0,
    pixel_noise=0.0,
    seed=1,
):
    """Render one or two synthetic waveform traces on a scope-like graticule."""
    img = Image.new("RGB", (width, height), "#0a1d30")
    pen = ImageDraw.Draw(img)
    for i in range(divx + 1):
        x = round(i * (width - 1) / divx)
        pen.line((x, 0, x, height - 1), fill="#465c70", width=1)
    for j in range(divy + 1):
        y = round(j * (height - 1) / divy)
        pen.line((0, y, width - 1, y), fill="#465c70", width=1)
    duration = divx * sdiv
    rng = np.random.default_rng(seed)
    for index, ch in enumerate(channels):
        color = COLORS[ch["color"]]
        kind = ch["kind"]
        amp = float(ch["amp"])
        offset = float(ch.get("offset", 0.0))
        vdiv = float(ch.get("vdiv", 1.0))
        phase = float(ch.get("phase", 0.0))
        duty = float(ch.get("duty", 0.5))
        clip = float(ch.get("clip", 0.7))
        jitter = float(ch.get("jitter_px", 0.0))
        noise_series = None
        if kind == "noisy_unknown":
            local_rng = np.random.default_rng(seed * 31 + index + 7)
            raw_noise = local_rng.normal(size=width)
            kernel = np.ones(5) / 5.0
            noise_series = np.convolve(raw_noise, kernel, mode="same")
        runs = []
        xs, ys = [], []
        for x in range(width):
            if missing and any(a <= x < b for a, b in missing):
                if xs:
                    runs.append((xs, ys))
                    xs, ys = [], []
                continue
            t = x / (width - 1) * duration
            theta = TWO_PI * freq * t + phase
            if kind == "noisy_unknown":
                v = offset + amp * (
                    0.42 * math.sin(theta)
                    + 0.30 * math.sin(1.618034 * theta + 0.7)
                    + 0.26 * noise_series[x] * 3.0
                )
            else:
                v = offset + amp * float(shape(kind, theta, duty=duty, clip=clip))
            y = (height - 1) * 0.5 - (v / (vdiv * divy)) * (height - 1)
            if jitter > 0:
                y += float(rng.normal(0.0, jitter))
            xs.append(x)
            ys.append(round(y))
            if abs(v) > 3.95 * vdiv * divy:
                # Coordinates outside the raster are clipped naturally by PIL; retain
                # the sample because the trace may re-enter the graticule.
                pass
        if xs:
            runs.append((xs, ys))
        pen = ImageDraw.Draw(img)
        for run_x, run_y in runs:
            _draw_trace(pen, run_x, run_y, color)
    pen = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=18)
    for xf, yf, text, color in labels:
        fill = COLORS.get(color, color) if isinstance(color, str) else color
        pen.text((round(xf * width), round(yf * height)), text, fill=fill, font=font)
    if glare:
        pen.rectangle(tuple(glare), fill="#ffffff")
    if blur > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur))
    if pixel_noise > 0:
        arr = np.array(img, dtype=np.float32)
        arr += rng.normal(0.0, pixel_noise, arr.shape)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def jpeg_recompress(raw, quality):
    arr = np.array(Image.open(io.BytesIO(raw)))
    bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
    ok, encoded = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not ok:
        raise RuntimeError("JPEG encoding failed")
    return encoded.tobytes()


def _freq_choices(split):
    return (
        [250.0, 450.0, 700.0, 1000.0, 1400.0, 2000.0, 2800.0, 3600.0]
        if split == "dev"
        else [300.0, 550.0, 800.0, 1200.0, 1700.0, 2300.0, 3100.0, 4000.0]
    )


def _sizes(split):
    return (
        [(480, 384), (640, 512), (800, 640), (960, 768)]
        if split == "dev"
        else [(560, 448), (720, 576), (880, 704), (1001, 801)]
    )


def build_waveform_scenarios(split):
    rng = np.random.default_rng(2026021 if split == "dev" else 2026022)
    freqs = _freq_choices(split)
    sizes = _sizes(split)
    vdivs = [0.2, 0.5, 1.0, 2.0] if split == "dev" else [0.1, 0.25, 0.5, 1.0, 2.0]
    colors = list(COLORS)
    scenarios = []
    for kind_index, kind in enumerate(WAVEFORM_TYPES):
        for index in range(16):
            width, height = sizes[(index + kind_index) % len(sizes)]
            freq = float(freqs[(index * 3 + kind_index) % len(freqs)])
            cycles = float([3.0, 4.0, 5.0, 6.0][(index + kind_index) % 4])
            sdiv = cycles / (freq * 10.0)
            vdiv = float(vdivs[(index * 2 + kind_index) % len(vdivs)])
            color = colors[(index + kind_index * 2) % len(colors)]
            duty_values = (
                [0.15, 0.25, 0.35, 0.65, 0.75, 0.85]
                if split == "dev"
                else [0.20, 0.30, 0.40, 0.60, 0.70, 0.80]
            )
            duty = float(duty_values[(index + kind_index) % len(duty_values)])
            clip_values = (
                [0.45, 0.55, 0.65, 0.75, 0.85]
                if split == "dev"
                else [0.50, 0.60, 0.70, 0.80]
            )
            clip = float(clip_values[(index + kind_index) % len(clip_values)])
            screen_overflow = bool(kind == "clipped_sine" and index % 2 == 1)
            if kind == "dc":
                amp = 0.0
                offset = float(rng.uniform(-2.2, 2.2)) * vdiv
                freq_effective = 0.0
                sdiv = 0.0005
                kind_clip = 0.7
            elif kind == "noisy_unknown":
                amp = float(rng.uniform(0.9, 2.0)) * vdiv
                offset = float(rng.uniform(-0.8, 0.8)) * vdiv
                freq_effective = freq
                kind_clip = 0.7
                screen_overflow = False
            elif screen_overflow:
                # Both boundaries are reached so the displayed waveform is bounded by
                # the graticule rather than by an interior circuit clip plateau.
                offset = 0.0
                peak_div = float(rng.uniform(4.6, 5.6))
                amp = peak_div * vdiv
                kind_clip = 4.0 / peak_div
                freq_effective = freq
                clip = kind_clip
            else:
                peak_div = float(rng.uniform(1.0, 2.6))
                if kind == "clipped_sine":
                    peak_div = float(rng.uniform(1.5, 3.0))
                    amp = peak_div * vdiv / clip
                else:
                    amp = peak_div * vdiv
                available_offset = max(0.0, 3.3 - peak_div)
                offset = float(rng.uniform(-1.0, 1.0)) * min(1.4, available_offset) * vdiv
                freq_effective = freq
                kind_clip = clip
            # Deterministic variation factors; both splits cover the same factor classes
            # with different parameter ranges and seeds.
            jitter = 0.0
            pixel_noise = 0.0
            blur = 0.0
            labels = []
            missing = ()
            glare = None
            photo = False
            jpeg_quality = None
            if index % 5 == 1:
                jitter = float(1.5 + 0.6 * ((index + kind_index) % 4))
            if index % 6 == 2:
                pixel_noise = float(5.0 + 3.0 * ((index + kind_index) % 3))
            if index % 7 == 3 and kind != "dc":
                blur = float(0.6 + 0.35 * ((index + kind_index) % 3))
            if index % 5 == 4 and width >= 640:
                labels = [
                    (
                        0.02,
                        0.01,
                        f"CH1 {vdiv:g}V/div",
                        color,
                    )
                ]
            if index % 9 == 5 and kind != "dc":
                glare = (
                    round(0.58 * width),
                    round(0.05 * height),
                    round(0.70 * width),
                    round(0.28 * height),
                )
            if index % 11 == 6:
                x0 = round(0.36 * width)
                x1 = min(width - 1, x0 + max(8, round(0.045 * width)))
                missing = ((x0, x1),)
            if index % 4 == 3 and kind != "dc":
                photo = True
                jpeg_quality = int([62, 72, 82, 90][(index + kind_index) % 4])
            if index % 4 == 2 and kind != "dc":
                jpeg_quality = int(60 + 8 * ((index + kind_index) % 4))
            channel = {
                "kind": kind,
                "color": color,
                "amp": amp,
                "offset": offset,
                "vdiv": vdiv,
                "phase": float(rng.uniform(-math.pi, math.pi)),
                "duty": duty,
                "clip": kind_clip,
                "jitter_px": jitter,
            }
            raw = render_png(
                [channel],
                width=width,
                height=height,
                freq=freq,
                sdiv=sdiv,
                labels=labels,
                glare=glare,
                missing=missing,
                blur=blur,
                pixel_noise=pixel_noise,
                seed=1000 + kind_index * 101 + index + (0 if split == "dev" else 50000),
            )
            if photo:
                dst = np.float32(
                    [
                        [180 + (index % 3) * 20, 130 + (index % 2) * 15],
                        [width * 0.98 + 160, 110 + (index % 3) * 18],
                        [width * 0.98 + 190, height * 0.98 + 100],
                        [145 + (index % 2) * 22, height * 0.98 + 125],
                    ]
                )
                canvas = 12 if (index % 8 == 1) else 186
                raw = make_photo(
                    raw,
                    dst=dst,
                    size=(max(900, width + 350), max(720, height + 260)),
                    jpeg=jpeg_quality or 82,
                    canvas=canvas,
                )
            elif jpeg_quality is not None:
                raw = jpeg_recompress(raw, jpeg_quality)
            # Analytic measurement reference uses the displayed waveform. For display
            # overflow, the equivalent clipped shape is bounded by the graticule limit.
            ref_clip = kind_clip if kind == "clipped_sine" else clip
            ref = analytic_reference(
                kind,
                amp=amp,
                offset=offset,
                freq=freq_effective,
                duty=duty,
                clip=ref_clip,
                harmonics=min(25, max(1, int(0.45 / max(freq * (sdiv * 10.0 / (width - 1)), 1e-15)))),
            )
            scenarios.append(
                {
                    "name": f"{split}_{kind}_{index:02d}",
                    "split": split,
                    "kind": kind,
                    "raw": raw,
                    "options": {
                        "channel": color,
                        "vdiv": vdiv,
                        "sdiv": sdiv,
                        "divx": 10,
                        "divy": 8,
                        "zero": 50,
                    },
                    "truth": ref,
                    "meta": {
                        "width": width,
                        "height": height,
                        "frequency": freq_effective,
                        "amp": amp,
                        "offset": offset,
                        "vdiv": vdiv,
                        "color": color,
                        "duty": duty,
                        "clip": ref_clip,
                        "screen_overflow": screen_overflow,
                        "photo": photo,
                        "jpeg_quality": jpeg_quality,
                        "blur": blur,
                        "jitter_px": jitter,
                        "pixel_noise": pixel_noise,
                        "missing": bool(missing),
                        "glare": bool(glare),
                        "labels": bool(labels),
                    },
                }
            )
    return scenarios


def build_transfer_scenarios(split):
    rng = np.random.default_rng(2026031 if split == "dev" else 2026032)
    freqs = _freq_choices(split)
    colors = list(COLORS)
    scenarios = []
    for index in range(20):
        clipped = bool(index % 2 == 0)
        c1, c2 = rng.choice(colors, 2, replace=False)
        freq = float(freqs[(index + 2) % len(freqs)])
        sdiv = 5.0 / (freq * 10.0)
        v1 = float(rng.choice([0.5, 1.0, 2.0]))
        v2 = float(rng.choice([0.5, 1.0, 2.0]))
        p1 = float(rng.uniform(0.7, 2.0))
        p2 = float(rng.uniform(0.5, 2.0))
        a1 = p1 * v1
        a2 = p2 * v2
        ph1 = float(rng.uniform(-180, 180))
        ph2 = float(rng.uniform(-180, 180))
        off1 = float(rng.uniform(-0.7, 0.7)) * v1
        off2 = float(rng.uniform(-0.7, 0.7)) * v2
        clip1 = 0.55 * a1 if clipped else None
        if clipped:
            a1 = min(a1, 2.8 * v1)
            off1 = 0.0
            clip1 = 0.6 * a1
        channel1 = {
            "kind": "sine",
            "color": c1,
            "amp": a1,
            "offset": off1,
            "vdiv": v1,
            "phase": math.radians(ph1),
            "clip": clip1 / a1 if clipped else 0.7,
        }
        # Use the clipping limit by rendering clipped_sine shape with equivalent clip.
        if clipped:
            channel1["kind"] = "clipped_sine"
            channel1["clip"] = clip1 / a1
        channel2 = {
            "kind": "sine",
            "color": c2,
            "amp": a2,
            "offset": off2,
            "vdiv": v2,
            "phase": math.radians(ph2),
            "clip": 0.7,
        }
        width, height = (801, 641) if split == "dev" else (901, 721)
        raw = render_png(
            [channel1, channel2],
            width=width,
            height=height,
            freq=freq,
            sdiv=sdiv,
            seed=7000 + index + (0 if split == "dev" else 9000),
        )
        scenarios.append(
            {
                "name": f"{split}_{'transfer_clipped_signal' if clipped else 'transfer_clean'}_{index:02d}",
                "split": split,
                "kind": "transfer_clipped_signal" if clipped else "transfer_clean",
                "raw": raw,
                "options": {
                    "input": c1,
                    "output": c2,
                    "vdiv": v1,
                    "vdiv2": v2,
                    "sdiv": sdiv,
                    "divx": 10,
                    "divy": 8,
                    "zero": 50,
                },
                "truth": {
                    "frequency": freq,
                    "gain_db": 20.0 * math.log10(a2 / a1),
                    "phase_deg": wrap_deg(ph2 - ph1),
                    "clipped_input": clipped,
                },
            }
        )
    return scenarios


def build_scenarios(split="all"):
    scenarios = []
    if split in ("all", "dev"):
        scenarios.extend(build_waveform_scenarios("dev"))
        scenarios.extend(build_transfer_scenarios("dev"))
    if split in ("all", "validation"):
        scenarios.extend(build_waveform_scenarios("validation"))
        scenarios.extend(build_transfer_scenarios("validation"))
    return scenarios


def _stats(values):
    if not values:
        return {"n": 0, "mean": None, "median": None, "p95": None, "max": None}
    arr = np.asarray(values, dtype=float)
    return {
        "n": int(len(arr)),
        "mean": round(float(np.mean(arr)), 5),
        "median": round(float(np.median(arr)), 5),
        "p95": round(float(np.percentile(arr, 95)), 5),
        "max": round(float(np.max(arr)), 5),
    }


def _err_pct(measured, reference):
    if measured is None or reference is None:
        return None
    if abs(float(reference)) <= 1e-15:
        return None
    return abs(float(measured) / float(reference) - 1.0) * 100.0


def evaluate_scenario(scenario):
    start = time.perf_counter()
    row = {
        "name": scenario["name"],
        "split": scenario["split"],
        "kind": scenario["kind"],
        "meta": scenario.get("meta", {}),
    }
    try:
        if scenario["kind"].startswith("transfer"):
            result = transfer(scenario["raw"], scenario["options"])
            elapsed = (time.perf_counter() - start) * 1000.0
            truth = scenario["truth"]
            errors = {
                "frequency_abs_pct": _err_pct(result["frequency"], truth["frequency"]),
                "gain_abs_db": abs(result["gain"] - truth["gain_db"]),
                "phase_circular_abs_deg": abs(
                    wrap_deg(result["phase"] - truth["phase_deg"])
                ),
            }
            unreliable = not result.get("auto_evaluation_eligible", True)
            row.update(
                {
                    "status": "accepted",
                    "runtime_ms": round(elapsed, 2),
                    "errors": {
                        k: round(v, 4) for k, v in errors.items() if v is not None
                    },
                    "confidence": result["confidence"],
                    "auto_evaluation_eligible": result.get("auto_evaluation_eligible"),
                    "blockers": result.get("auto_evaluation_blockers", []),
                    "clipping_kind": result.get("clipping", {}).get("kind"),
                    "measurement_reliability": {
                        k: v.get("reliable")
                        for k, v in result.get("measurement_reliability", {}).items()
                    },
                    "result_summary": {
                        "frequency": result["frequency"],
                        "gain": result["gain"],
                        "phase": result["phase"],
                        "input_vpp": result["input_vpp"],
                        "output_vpp": result["output_vpp"],
                    },
                }
            )
            if truth["clipped_input"]:
                row["unreliable_expected"] = bool(
                    unreliable
                    and not row["measurement_reliability"].get("gain", True)
                    and not row["measurement_reliability"].get("input_vpp", True)
                    and row["measurement_reliability"].get("frequency", False)
                )
                row["false_high_confidence"] = bool(
                    result.get("auto_evaluation_eligible")
                    or (
                        result["confidence"] >= 0.65
                        and row["measurement_reliability"].get("gain", False)
                    )
                )
            else:
                bad = (
                    errors["frequency_abs_pct"] is not None
                    and errors["frequency_abs_pct"] > 2.0
                ) or errors["gain_abs_db"] > 0.6 or errors["phase_circular_abs_deg"] > 3.0
                row["false_high_confidence"] = bool(
                    bad
                    and (
                        result.get("auto_evaluation_eligible")
                        or result["confidence"] >= 0.65
                    )
                )
            row["classification_correct"] = None
            return row
        result = analyze_scope_image(scenario["raw"], scenario["options"])
        elapsed = (time.perf_counter() - start) * 1000.0
        truth = scenario["truth"]
        kind = scenario["kind"]
        classification_correct = result["type"] == kind
        errors = {}
        if kind not in ("dc", "noisy_unknown"):
            errors["frequency_abs_pct"] = _err_pct(result["frequency"], truth["frequency"])
            errors["period_abs_pct"] = _err_pct(result["period"], truth["period"])
            errors["vpp_abs_pct"] = _err_pct(result["vpp"], truth["vpp"])
            if truth["vpp"] > 1e-12:
                errors["vmax_abs_pct_vpp"] = (
                    abs(result["vmax"] - truth["vmax"]) / truth["vpp"] * 100.0
                )
                errors["vmin_abs_pct_vpp"] = (
                    abs(result["vmin"] - truth["vmin"]) / truth["vpp"] * 100.0
                )
                errors["dc_offset_abs_pct_vpp"] = (
                    abs(result["dc_offset"] - truth["dc_offset"]) / truth["vpp"] * 100.0
                    if result["dc_offset"] is not None
                    else None
                )
            errors["rms_abs_pct"] = _err_pct(result["rms"], truth["rms"])
            errors["rms_ac_abs_pct"] = _err_pct(result["rms_ac"], truth["rms_ac"])
            if result["duty_cycle"] is not None and truth["duty_cycle"] is not None:
                errors["duty_cycle_abs_pp"] = (
                    abs(result["duty_cycle"] - truth["duty_cycle"]) * 100.0
                )
            if result["crest_factor"] is not None and truth["crest_factor"] is not None:
                errors["crest_factor_abs_pct"] = _err_pct(
                    result["crest_factor"], truth["crest_factor"]
                )
            if result["thd_percent"] is not None and truth["thd_percent"] is not None:
                errors["thd_percent_abs_pp"] = abs(
                    result["thd_percent"] - truth["thd_percent"]
                )
            if truth["rise_time"] and truth["rise_time"] > 0:
                errors["rise_time_abs_pct"] = _err_pct(
                    result["rise_time"], truth["rise_time"]
                )
                errors["fall_time_abs_pct"] = _err_pct(
                    result["fall_time"], truth["fall_time"]
                )
            if truth.get("overshoot_percent") is not None and result["overshoot"] is not None:
                errors["overshoot_abs_pp"] = abs(
                    result["overshoot"] - truth["overshoot_percent"]
                )
        else:
            if kind == "dc":
                errors["vpp_abs_pct"] = None
                errors["dc_offset_abs_v"] = (
                    None
                    if result["dc_offset"] is None
                    else abs(result["dc_offset"] - truth["dc_offset"])
                )
                errors["vmax_abs_v"] = abs(result["vmax"] - truth["vmax"])
                errors["vmin_abs_v"] = abs(result["vmin"] - truth["vmin"])
        clipping_ok = None
        if kind == "clipped_sine":
            expected_kind = (
                "screen_overflow"
                if scenario.get("meta", {}).get("screen_overflow")
                else "signal_flat_top"
            )
            clipping_ok = result.get("clipping", {}).get("kind") == expected_kind
        # Bad reading uses generous tolerances; intended to expose confident failures.
        # A measurement explicitly flagged non-auto-usable is reported in error stats
        # but is not counted as a false high-confidence reading.
        reliability_map = {
            "frequency_abs_pct": "frequency",
            "period_abs_pct": "period",
            "vpp_abs_pct": "vpp",
            "vmax_abs_pct_vpp": "vmax",
            "vmin_abs_pct_vpp": "vmin",
            "rms_abs_pct": "rms",
            "rms_ac_abs_pct": "rms_ac",
            "dc_offset_abs_pct_vpp": "dc_offset",
            "duty_cycle_abs_pp": "duty_cycle",
            "crest_factor_abs_pct": "crest_factor",
            "thd_percent_abs_pp": "thd_percent",
            "rise_time_abs_pct": "rise_time",
            "fall_time_abs_pct": "fall_time",
            "overshoot_abs_pp": "overshoot",
            "dc_offset_abs_v": "dc_offset",
            "vmax_abs_v": "vmax",
            "vmin_abs_v": "vmin",
        }

        def measured_value_bad(metric, threshold):
            value = errors.get(metric)
            if value is None or value <= threshold:
                return False
            rel_key = reliability_map.get(metric)
            rel = result.get("reliability", {}).get(rel_key, {}) if rel_key else {}
            return bool(rel.get("auto_usable", True))

        bad = False
        if not classification_correct:
            bad = True
        if kind not in ("dc", "noisy_unknown"):
            bad = bad or measured_value_bad("frequency_abs_pct", 2.0)
            bad = bad or measured_value_bad("vpp_abs_pct", 5.0)
            bad = bad or measured_value_bad("rms_abs_pct", 5.0)
            bad = bad or measured_value_bad("dc_offset_abs_pct_vpp", 5.0)
            bad = bad or measured_value_bad("duty_cycle_abs_pp", 4.0)
            bad = bad or measured_value_bad("thd_percent_abs_pp", 12.0)
        elif kind == "dc":
            bad = bad or measured_value_bad("vmax_abs_v", 0.05)
        false_high = bool(
            bad
            and (
                result.get("auto_evaluation_eligible")
                or (
                    result.get("type_confidence", 0.0) >= 0.75
                    and not result.get("ambiguous", False)
                )
            )
        )
        row.update(
            {
                "status": "accepted",
                "runtime_ms": round(elapsed, 2),
                "predicted_type": result["type"],
                "classification_correct": bool(classification_correct),
                "type_confidence": result.get("type_confidence"),
                "ambiguous": result.get("ambiguous"),
                "auto_evaluation_eligible": result.get("auto_evaluation_eligible"),
                "blockers": result.get("auto_evaluation_blockers", []),
                "errors": {
                    k: round(v, 4) for k, v in errors.items() if v is not None
                },
                "missing_measurements": [
                    k for k, v in errors.items() if v is None and k in (
                        "frequency_abs_pct",
                        "vpp_abs_pct",
                        "rms_abs_pct",
                        "dc_offset_abs_pct_vpp",
                        "duty_cycle_abs_pp",
                        "rise_time_abs_pct",
                        "fall_time_abs_pct",
                        "thd_percent_abs_pp",
                    )
                ],
                "clipping_kind": result.get("clipping", {}).get("kind"),
                "clipping_kind_correct": clipping_ok,
                "measurement_reliability": {
                    k: {
                        "reliable": v.get("reliable"),
                        "auto_usable": v.get("auto_usable"),
                        "resolution_limited": v.get("resolution_limited"),
                        "reason": v.get("reason", ""),
                    }
                    for k, v in result.get("reliability", {}).items()
                },
                "false_high_confidence": false_high,
            }
        )
        return row
    except Exception as exc:  # noqa: BLE001 - benchmark must report every failure
        elapsed = (time.perf_counter() - start) * 1000.0
        row.update(
            {
                "status": "rejected",
                "runtime_ms": round(elapsed, 2),
                "error": f"{type(exc).__name__}: {exc}",
                "false_high_confidence": False,
                "classification_correct": False,
                "errors": {},
            }
        )
        return row


def summarize(rows):
    metrics = [
        "frequency_abs_pct",
        "period_abs_pct",
        "vpp_abs_pct",
        "vmax_abs_pct_vpp",
        "vmin_abs_pct_vpp",
        "rms_abs_pct",
        "rms_ac_abs_pct",
        "dc_offset_abs_pct_vpp",
        "duty_cycle_abs_pp",
        "crest_factor_abs_pct",
        "thd_percent_abs_pp",
        "rise_time_abs_pct",
        "fall_time_abs_pct",
        "overshoot_abs_pp",
        "dc_offset_abs_v",
        "vmax_abs_v",
        "vmin_abs_v",
        "gain_abs_db",
        "phase_circular_abs_deg",
    ]
    groups = defaultdict(list)
    for row in rows:
        groups[(row["split"], row["kind"])].append(row)
    summary = {}
    for (split, kind), sample in sorted(groups.items()):
        accepted = [r for r in sample if r["status"] == "accepted"]
        rejected = [r for r in sample if r["status"] == "rejected"]
        type_summary = {
            "split": split,
            "type": kind,
            "n": len(sample),
            "accepted": len(accepted),
            "rejected": len(rejected),
            "rejection_rate": round(len(rejected) / max(len(sample), 1), 4),
            "classification_accuracy": (
                round(
                    sum(bool(r.get("classification_correct")) for r in accepted)
                    / max(len(accepted), 1),
                    4,
                )
                if accepted and not kind.startswith("transfer")
                else None
            ),
            "auto_eligible_rate": round(
                sum(bool(r.get("auto_evaluation_eligible")) for r in accepted)
                / max(len(accepted), 1),
                4,
            ),
            "false_high_confidence_rate": round(
                sum(bool(r.get("false_high_confidence")) for r in sample)
                / max(len(sample), 1),
                4,
            ),
            "runtime_ms": _stats([r["runtime_ms"] for r in sample]),
            "metrics": {},
        }
        for metric in metrics:
            values = [
                r["errors"][metric]
                for r in accepted
                if metric in r.get("errors", {}) and r["errors"][metric] is not None
            ]
            expected_count = 0
            for r in accepted:
                if metric in r.get("errors", {}):
                    expected_count += 1
            if values or expected_count:
                stat = _stats(values)
                stat["present_rate"] = round(
                    len(values) / max(len(accepted), 1), 4
                )
                type_summary["metrics"][metric] = stat
        if kind == "clipped_sine":
            checks = [r for r in accepted if r.get("clipping_kind_correct") is not None]
            type_summary["clipping_kind_accuracy"] = (
                round(
                    sum(bool(r["clipping_kind_correct"]) for r in checks)
                    / max(len(checks), 1),
                    4,
                )
                if checks
                else None
            )
        if kind == "transfer_clipped_signal":
            type_summary["flagged_unreliable_rate"] = round(
                sum(bool(r.get("unreliable_expected")) for r in accepted)
                / max(len(accepted), 1),
                4,
            )
        failures = [
            {
                "name": r["name"],
                "predicted_type": r.get("predicted_type"),
                "errors": r.get("errors", {}),
                "false_high_confidence": r.get("false_high_confidence"),
                "error": r.get("error"),
            }
            for r in sample
            if r["status"] == "rejected"
            or r.get("false_high_confidence")
            or (
                not r["kind"].startswith("transfer")
                and r.get("classification_correct") is False
            )
        ]
        type_summary["failures"] = failures[:20]
        type_summary["failure_count"] = len(failures)
        summary[f"{split}:{kind}"] = type_summary
    return summary


def _print_summary(summary):
    print(
        f"{'split:type':<38} {'n':>3} {'rej':>5} {'acc':>5} {'auto':>5} "
        f"{'falseHi':>7} {'ms':>7}  freq%,vpp%,duty_pp"
    )
    for key, item in summary.items():
        metrics = item["metrics"]
        def mstat(name, field="median"):
            metric = metrics.get(name)
            return "-" if not metric or metric.get(field) is None else f"{metric[field]:.3g}"
        auto = item["auto_eligible_rate"]
        print(
            f"{key:<38} {item['n']:>3} {item['rejection_rate']:>5.2f} "
            f"{item['classification_accuracy'] if item['classification_accuracy'] is not None else '-':>5} "
            f"{auto:>5.2f} {item['false_high_confidence_rate']:>7.3f} "
            f"{item['runtime_ms']['median']:>7.1f}  "
            f"{mstat('frequency_abs_pct')},{mstat('vpp_abs_pct')},"
            f"{mstat('duty_cycle_abs_pp')}"
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=["all", "dev", "validation"], default="all")
    parser.add_argument("--json", dest="json_path", type=Path)
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args(argv)
    scenarios = build_scenarios(args.split)
    if args.limit:
        scenarios = scenarios[: args.limit]
    rows = []
    for scenario in scenarios:
        rows.append(evaluate_scenario(scenario))
    summary = summarize(rows)
    _print_summary(summary)
    totals = {
        "scenarios": len(rows),
        "accepted": sum(r["status"] == "accepted" for r in rows),
        "rejected": sum(r["status"] == "rejected" for r in rows),
        "false_high_confidence": sum(bool(r.get("false_high_confidence")) for r in rows),
        "total_runtime_s": round(sum(r["runtime_ms"] for r in rows) / 1000.0, 2),
        "by_split": {
            split: sum(r["split"] == split for r in rows)
            for split in ("dev", "validation")
        },
    }
    output = {"totals": totals, "summary": summary, "rows": rows}
    print(json.dumps(totals, indent=2))
    if args.json_path:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        args.json_path.write_text(json.dumps(output, indent=2), encoding="utf8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

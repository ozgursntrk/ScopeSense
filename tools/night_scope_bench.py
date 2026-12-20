"""Deterministic local synthetic oscilloscope benchmark with analytical references.

The frames are drawn locally from known sine parameters. References come from those
parameters, never from extracted measurements or image geometry. This tool is only
evidence for algorithmic regressions; it makes no claim about physical scope photos.
"""

import argparse
import io
import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lab import signals  # noqa: E402
from lab.trace import trace_image, transfer  # noqa: E402

COLORS = {
    "yellow": (255, 221, 40),
    "cyan": (53, 215, 240),
    "green": (52, 245, 100),
    "magenta": (245, 66, 230),
}


def wrap_deg(angle):
    return (float(angle) + 180.0) % 360.0 - 180.0


def _draw_trace(pen, xs, ys, color, width=4):
    if len(xs) < 2:
        return
    pen.line(list(zip(xs, ys)), fill=color, width=width, joint="curve")


def make_scope_png(
    channels,
    *,
    width=1001,
    height=801,
    divx=10,
    divy=8,
    freq=1000.0,
    sdiv=0.0005,
    vdiv=1.0,
    glare=None,
    missing=None,
    blur=0.0,
    noise=0.0,
    seed=3,
    labels=(),
    blend="overwrite",
    clip_limit=None,
    jitter_px=0.0,
    grid=True,
):
    """Render a deterministic RGB oscilloscope frame from known channel parameters."""
    img = Image.new("RGB", (width, height), "#0a1d30")
    pen = ImageDraw.Draw(img)
    if grid:
        for i in range(divx + 1):
            x = round(i * (width - 1) / divx)
            pen.line((x, 0, x, height - 1), fill="#465c70", width=1)
        for j in range(divy + 1):
            y = round(j * (height - 1) / divy)
            pen.line((0, y, width - 1, y), fill="#465c70", width=1)
    duration = divx * sdiv
    rng = np.random.default_rng(seed)
    base = np.array(img, dtype=np.float32)
    additive = np.zeros((height, width, 3), dtype=np.float32)
    for ch in channels:
        color = COLORS[ch["color"]] if isinstance(ch["color"], str) else tuple(ch["color"])
        amp = float(ch.get("amp", 1.0))
        phase = math.radians(float(ch.get("phase", 0.0)))
        offset = float(ch.get("offset", 0.0))
        vd = float(ch.get("vdiv", vdiv))
        ch_clip = ch.get("clip_limit", clip_limit)
        ch_jitter = float(ch.get("jitter_px", jitter_px))
        runs = []
        xs, ys = [], []
        for x in range(width):
            if missing and any(a <= x < b for a, b in missing):
                if xs:
                    runs.append((xs, ys))
                    xs, ys = [], []
                continue
            t = x / (width - 1) * duration
            v = offset + amp * math.sin(2 * math.pi * freq * t + phase)
            if ch_clip is not None:
                v = max(-ch_clip, min(ch_clip, v))
            y = (height - 1) * 0.5 - (v / (vd * divy)) * (height - 1)
            if ch_jitter > 0:
                y += float(rng.normal(0.0, ch_jitter))
            xs.append(x)
            ys.append(round(y))
        if xs:
            runs.append((xs, ys))
        if blend == "additive":
            layer = Image.new("RGB", (width, height), (0, 0, 0))
            lp = ImageDraw.Draw(layer)
            for run_x, run_y in runs:
                _draw_trace(lp, run_x, run_y, color)
            additive += np.array(layer, dtype=np.float32)
        else:
            pen = ImageDraw.Draw(img)
            for run_x, run_y in runs:
                _draw_trace(pen, run_x, run_y, color)
    if blend == "additive":
        img = Image.fromarray(np.clip(base + additive, 0, 255).astype(np.uint8))
    pen = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=18)
    for xf, yf, text, color in labels:
        fill = COLORS.get(color, color) if isinstance(color, str) else color
        pen.text((round(xf * width), round(yf * height)), text, fill=fill, font=font)
    if glare:
        x0, y0, x1, y1 = glare
        pen.rectangle((x0, y0, x1, y1), fill="#ffffff")
    if blur > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur))
    if noise > 0:
        arr = np.array(img, dtype=np.float32)
        arr += rng.normal(0.0, noise, arr.shape)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def make_photo(
    raw_png,
    *,
    dst=None,
    size=(1400, 1100),
    jpeg=82,
    canvas=186,
):
    """Place a rendered panel into a lightly perspective-warped JPEG phone frame."""
    panel = cv2.cvtColor(np.array(Image.open(io.BytesIO(raw_png))), cv2.COLOR_RGB2BGR)
    h, w = panel.shape[:2]
    if dst is None:
        dst = np.float32([[230, 170], [1190, 120], [1290, 930], [160, 970]])
    else:
        dst = np.asarray(dst, dtype=np.float32)
    src = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    mat = cv2.getPerspectiveTransform(src, dst)
    frame = np.full((size[1], size[0], 3), canvas, dtype=np.uint8)
    warped = cv2.warpPerspective(panel, mat, size)
    mask = cv2.warpPerspective(np.full((h, w), 255, dtype=np.uint8), mat, size)
    frame[mask > 0] = warped[mask > 0]
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, jpeg])
    if not ok:
        raise RuntimeError("Could not encode synthetic photo")
    return encoded.tobytes()


def _channel(
    color,
    amp,
    phase=0.0,
    *,
    offset=0.0,
    vdiv=1.0,
    clip_limit=None,
    jitter_px=0.0,
):
    return {
        "color": color,
        "amp": amp,
        "phase": phase,
        "offset": offset,
        "vdiv": vdiv,
        "clip_limit": clip_limit,
        "jitter_px": jitter_px,
    }


def build_scenarios():
    """Return compact deterministic scenarios with independent analytical references."""
    scenarios = []

    def single(name, raw, color, vdiv, sdiv, expected_vpp, freq, **extra):
        scenario = {
            "name": name,
            "kind": "trace",
            "mode": extra.pop("mode", "measure"),
            "raw": raw,
            "options": {"channel": color, "vdiv": vdiv, "sdiv": sdiv, **extra},
            "expected": {"frequency": freq, "amplitude": expected_vpp},
            "tolerance": {"frequency_pct": 2.0, "amplitude_pct": 5.0},
            "max_confidence": extra.pop("max_confidence", 0.80),
        }
        scenario["options"].pop("max_confidence", None)
        scenarios.append(scenario)

    def pair(
        name,
        raw,
        opt,
        *,
        freq,
        gain_amp,
        phase,
        mode="measure",
        tol=None,
        max_confidence=0.55,
    ):
        gain_db = 20.0 * math.log10(gain_amp)
        scenarios.append(
            {
                "name": name,
                "kind": "transfer",
                "mode": mode,
                "raw": raw,
                "options": opt,
                "expected": {
                    "frequency": freq,
                    "gain": gain_db,
                    "phase": wrap_deg(phase),
                    "input_amplitude": opt["_input_vpp"],
                    "output_amplitude": opt["_output_vpp"],
                },
                "tolerance": tol
                or {
                    "frequency_pct": 2.0,
                    "gain_db": 0.6,
                    "phase_deg": 3.0,
                    "amplitude_pct": 6.0,
                },
                "max_confidence": max_confidence,
            }
        )
        scenarios[-1]["options"].pop("_input_vpp")
        scenarios[-1]["options"].pop("_output_vpp")

    # Clean single-channel examples across all four colours and several divisions.
    raw = make_scope_png([_channel("yellow", 1.0, 35.0, offset=0.25)])
    single("clean_yellow", raw, "yellow", 1.0, 0.0005, 2.0, 1000.0)
    raw = make_scope_png(
        [_channel("cyan", 0.4, -20.0, offset=-0.15, vdiv=0.2)],
        freq=2500.0,
        sdiv=0.0002,
        vdiv=0.2,
    )
    single("clean_cyan_vdiv", raw, "cyan", 0.2, 0.0002, 0.8, 2500.0)
    raw = make_scope_png(
        [_channel("green", 1.1, 110.0, offset=-0.4, vdiv=0.5)],
        freq=800.0,
        sdiv=0.000625,
        vdiv=0.5,
    )
    single("clean_green_vdiv", raw, "green", 0.5, 0.000625, 2.2, 800.0)
    raw = make_scope_png([_channel("magenta", 0.8, -140.0, offset=0.7)])
    single("clean_magenta_offset", raw, "magenta", 1.0, 0.0005, 1.6, 1000.0)

    # Coloured graticule text is common on scope screenshots.
    raw = make_scope_png(
        [_channel("yellow", 1.0)],
        labels=[(0.02, 0.01, "CH1", "yellow")],
    )
    single("grid_text_short_label", raw, "yellow", 1.0, 0.0005, 2.0, 1000.0)
    raw = make_scope_png(
        [_channel("yellow", 1.0)],
        labels=[
            (0.02, 0.01, "CH1 1.00V/div", "yellow"),
            (0.58, 0.01, "Freq 1.000kHz  Vpp 2.00V", "yellow"),
        ],
    )
    single("grid_text_yellow", raw, "yellow", 1.0, 0.0005, 2.0, 1000.0)
    raw = make_scope_png(
        [_channel("magenta", 0.9, 70.0)],
        labels=[
            (0.02, 0.94, "CH2 1.00V/div", "magenta"),
            (0.60, 0.94, "M 500us/div", "magenta"),
        ],
    )
    single("grid_text_magenta_bottom", raw, "magenta", 1.0, 0.0005, 1.8, 1000.0)

    # Optical blur and noisy pixel / centreline cases.
    raw = make_scope_png([_channel("yellow", 1.5)], blur=2.5)
    single("blur_2_5", raw, "yellow", 1.0, 0.0005, 3.0, 1000.0)
    raw = make_scope_png([_channel("yellow", 1.0)], noise=25.0, seed=5)
    single("pixel_noise_25", raw, "yellow", 1.0, 0.0005, 2.0, 1000.0)
    raw = make_scope_png([_channel("yellow", 1.0, jitter_px=7.0)], seed=7, blur=0.6)
    single("trace_jitter_7px", raw, "yellow", 1.0, 0.0005, 2.0, 1000.0, mode="downgrade")

    # Clipping: flat tops inside the grid, and peaks cut by the grid boundary.
    raw = make_scope_png([_channel("yellow", 1.2, clip_limit=0.8)])
    single(
        "clip_flat_top",
        raw,
        "yellow",
        1.0,
        0.0005,
        2.4,
        1000.0,
        mode="downgrade",
        max_confidence=0.55,
    )
    raw = make_scope_png([_channel("yellow", 4.5)])
    single(
        "clip_grid_edge",
        raw,
        "yellow",
        1.0,
        0.0005,
        9.0,
        1000.0,
        mode="downgrade",
        max_confidence=0.55,
    )

    # Partial glare reduces some peaks but leaves enough trace to measure.
    raw = make_scope_png([_channel("yellow", 1.5)], glare=(200, 100, 520, 320))
    single("glare_partial", raw, "yellow", 1.0, 0.0005, 3.0, 1000.0)

    # Missing columns: a short gap is harmless, long gaps must not be bridged.
    raw = make_scope_png([_channel("yellow", 1.0)], missing=[(420, 455)])
    single("missing_short_4pct", raw, "yellow", 1.0, 0.0005, 2.0, 1000.0)
    raw = make_scope_png([_channel("yellow", 1.0)], missing=[(340, 560)])
    single("missing_long_22pct", raw, "yellow", 1.0, 0.0005, 2.0, 1000.0, mode="reject")
    raw = make_scope_png([_channel("yellow", 1.0)], glare=(300, 0, 500, 801))
    single("glare_full_gap_20pct", raw, "yellow", 1.0, 0.0005, 2.0, 1000.0, mode="reject")

    # Perspective phone photos, including a single magenta channel.
    raw_photo = make_photo(make_scope_png([_channel("magenta", 1.0, 25.0)]))
    single("perspective_magenta", raw_photo, "magenta", 1.0, 0.0005, 2.0, 1000.0)
    raw_photo = make_photo(
        make_scope_png([_channel("magenta", 1.0, 25.0)]),
        canvas=10,
    )
    single("perspective_dark_room_magenta", raw_photo, "magenta", 1.0, 0.0005, 2.0, 1000.0)
    raw_photo = make_photo(
        make_scope_png(
            [_channel("yellow", 1.2, -30.0, offset=0.3)],
            glare=(650, 80, 860, 250),
            blur=0.8,
            noise=8.0,
        )
    )
    single("perspective_yellow_hard", raw_photo, "yellow", 1.0, 0.0005, 2.4, 1000.0)

    # Clean two-channel transfers with distinct Volt/div, offsets and phase wrap.
    raw = make_scope_png(
        [
            _channel("yellow", 1.0, 0.0, offset=0.4, vdiv=1.0),
            _channel("cyan", 0.8, 90.0, offset=-0.5, vdiv=1.0),
        ]
    )
    pair(
        "transfer_yellow_cyan",
        raw,
        {
            "input": "yellow",
            "output": "cyan",
            "vdiv": 1.0,
            "vdiv2": 1.0,
            "sdiv": 0.0005,
            "_input_vpp": 2.0,
            "_output_vpp": 1.6,
        },
        freq=1000.0,
        gain_amp=0.8,
        phase=90.0,
    )
    raw = make_scope_png(
        [
            _channel("green", 1.0, 0.0, offset=-0.2, vdiv=0.5),
            _channel("magenta", 1.5, 120.0, offset=-0.6, vdiv=1.0),
        ],
        freq=800.0,
        sdiv=0.000625,
        vdiv=1.0,
    )
    pair(
        "transfer_green_magenta_divs",
        raw,
        {
            "input": "green",
            "output": "magenta",
            "vdiv": 0.5,
            "vdiv2": 1.0,
            "sdiv": 0.000625,
            "_input_vpp": 2.0,
            "_output_vpp": 3.0,
        },
        freq=800.0,
        gain_amp=1.5,
        phase=120.0,
    )
    raw = make_scope_png(
        [
            _channel("magenta", 0.9, -175.0, offset=0.3),
            _channel("green", 0.45, 175.0, offset=-0.4),
        ]
    )
    pair(
        "transfer_phase_wrap",
        raw,
        {
            "input": "magenta",
            "output": "green",
            "vdiv": 1.0,
            "vdiv2": 1.0,
            "sdiv": 0.0005,
            "_input_vpp": 1.8,
            "_output_vpp": 0.9,
        },
        freq=1000.0,
        gain_amp=0.5,
        phase=350.0,
    )
    raw = make_scope_png(
        [
            _channel("cyan", 1.0, 150.0, offset=-0.4, vdiv=1.0),
            _channel("magenta", 0.7, -150.0, offset=0.5, vdiv=0.5),
        ]
    )
    pair(
        "transfer_phase_wrap_negative",
        raw,
        {
            "input": "cyan",
            "output": "magenta",
            "vdiv": 1.0,
            "vdiv2": 0.5,
            "sdiv": 0.0005,
            "_input_vpp": 2.0,
            "_output_vpp": 1.4,
        },
        freq=1000.0,
        gain_amp=0.7,
        phase=-300.0,
    )
    raw = make_scope_png(
        [
            _channel("yellow", 1.0, 0.0, offset=0.5),
            _channel("cyan", 0.75, 60.0, offset=-0.5),
        ]
    )
    pair(
        "transfer_crossing_overwrite",
        raw,
        {
            "input": "yellow",
            "output": "cyan",
            "vdiv": 1.0,
            "vdiv2": 1.0,
            "sdiv": 0.0005,
            "_input_vpp": 2.0,
            "_output_vpp": 1.5,
        },
        freq=1000.0,
        gain_amp=0.75,
        phase=60.0,
    )
    raw = make_scope_png(
        [
            _channel("green", 0.9, -40.0, offset=0.2),
            _channel("magenta", 0.9, 110.0, offset=-0.2),
        ],
        blend="additive",
    )
    pair(
        "transfer_crossing_additive",
        raw,
        {
            "input": "green",
            "output": "magenta",
            "vdiv": 1.0,
            "vdiv2": 1.0,
            "sdiv": 0.0005,
            "_input_vpp": 1.8,
            "_output_vpp": 1.8,
        },
        freq=1000.0,
        gain_amp=1.0,
        phase=150.0,
    )
    raw = make_scope_png(
        [
            _channel("cyan", 1.0, 0.0, offset=0.3),
            _channel("green", 1.0, 90.0, offset=-0.3),
        ],
        blend="additive",
    )
    pair(
        "transfer_crossing_additive_green_cyan",
        raw,
        {
            "input": "cyan",
            "output": "green",
            "vdiv": 1.0,
            "vdiv2": 1.0,
            "sdiv": 0.0005,
            "_input_vpp": 2.0,
            "_output_vpp": 2.0,
        },
        freq=1000.0,
        gain_amp=1.0,
        phase=90.0,
    )
    raw = make_scope_png(
        [
            _channel("yellow", 1.0, 0.0, jitter_px=5.0),
            _channel("cyan", 0.8, -75.0, jitter_px=5.0),
        ],
        seed=13,
        blur=0.8,
    )
    pair(
        "transfer_noisy",
        raw,
        {
            "input": "yellow",
            "output": "cyan",
            "vdiv": 1.0,
            "vdiv2": 1.0,
            "sdiv": 0.0005,
            "_input_vpp": 2.0,
            "_output_vpp": 1.6,
        },
        freq=1000.0,
        gain_amp=0.8,
        phase=-75.0,
        tol={
            "frequency_pct": 2.0,
            "gain_db": 0.8,
            "phase_deg": 4.0,
            "amplitude_pct": 10.0,
        },
    )
    raw = make_scope_png(
        [
            _channel("green", 1.2, 0.0, clip_limit=0.7),
            _channel("magenta", 0.8, 40.0),
        ]
    )
    pair(
        "transfer_clipped_input",
        raw,
        {
            "input": "green",
            "output": "magenta",
            "vdiv": 1.0,
            "vdiv2": 1.0,
            "sdiv": 0.0005,
            "_input_vpp": 2.4,
            "_output_vpp": 1.6,
        },
        freq=1000.0,
        gain_amp=0.8 / 1.2,
        phase=40.0,
        mode="downgrade",
        max_confidence=0.55,
    )
    raw = make_scope_png([_channel("yellow", 1.0)])
    pair(
        "transfer_channel_loss",
        raw,
        {
            "input": "yellow",
            "output": "cyan",
            "vdiv": 1.0,
            "vdiv2": 1.0,
            "sdiv": 0.0005,
            "_input_vpp": 2.0,
            "_output_vpp": 1.6,
        },
        freq=1000.0,
        gain_amp=0.8,
        phase=90.0,
        mode="reject",
    )
    return scenarios


def _run_scenario(scenario):
    raw = scenario["raw"]
    expected = scenario["expected"]
    out = {"name": scenario["name"], "kind": scenario["kind"], "mode": scenario["mode"]}
    try:
        if scenario["kind"] == "trace":
            t, y, _, info = trace_image(raw, scenario["options"])
            m = signals.metrics(t, y)
            measured = {
                "frequency": m.get("frequency"),
                "amplitude": m.get("vpp"),
                "offset": m.get("offset"),
            }
            out["confidence"] = info.get("confidence")
            out["quality"] = info.get("quality")
            out["suggestions"] = len(info.get("suggestions", []))
            out["clipped"] = bool(info.get("clipped"))
            out["flat_top"] = bool(info.get("flat_top", False))
            out["gaps"] = info.get("max_gap", 0.0)
            out["details"] = info
        else:
            res = transfer(raw, scenario["options"])
            measured = {
                "frequency": res.get("frequency"),
                "gain": res.get("gain"),
                "phase": res.get("phase"),
                "input_amplitude": res.get("input_vpp"),
                "output_amplitude": res.get("output_vpp"),
                "warning": res.get("warning", ""),
            }
            out["confidence"] = res.get("confidence")
            out["quality"] = "High"
            out["suggestions"] = len(res.get("suggestions", []))
            out["warning"] = res.get("warning", "")
            out["details"] = {
                "input": res.get("input", {}),
                "output": res.get("output", {}),
            }
        out["status"] = "accepted"
        out["measured"] = {
            k: (round(v, 6) if isinstance(v, (int, float)) else v) for k, v in measured.items()
        }
        errors = {}
        if measured.get("frequency") and expected.get("frequency"):
            errors["frequency_abs_pct"] = 100.0 * abs(
                measured["frequency"] / expected["frequency"] - 1.0
            )
        for key, err_key in (
            ("amplitude", "amplitude_abs_pct"),
            ("input_amplitude", "amplitude_abs_pct"),
            ("output_amplitude", "amplitude_abs_pct"),
        ):
            if measured.get(key) is not None and expected.get(key):
                err = 100.0 * abs(measured[key] / expected[key] - 1.0)
                errors[err_key] = max(errors.get(err_key, 0.0), err)
        if measured.get("phase") is not None and expected.get("phase") is not None:
            errors["phase_circular_abs_deg"] = abs(
                wrap_deg(measured["phase"] - expected["phase"])
            )
        if measured.get("gain") is not None and expected.get("gain") is not None:
            errors["gain_abs_db"] = abs(measured["gain"] - expected["gain"])
        out["errors"] = {k: round(v, 4) for k, v in errors.items()}
    except Exception as exc:  # noqa: BLE001 - benchmark records every failure status
        out["status"] = "rejected"
        out["error"] = f"{type(exc).__name__}: {exc}"
        out["errors"] = {}
        out["confidence"] = None
        out["quality"] = None
        out["suggestions"] = 0
    out["verdict"] = _verdict(scenario, out)
    return out


def _verdict(scenario, out):
    mode = scenario["mode"]
    if out["status"] == "rejected":
        return "expected_reject" if mode == "reject" else "unexpected_reject"
    confidence = out.get("confidence") or 0.0
    if mode == "reject":
        return "false_accept"
    if mode == "downgrade":
        limit = scenario.get("max_confidence", 0.80)
        downgraded = confidence <= limit and (
            out.get("suggestions", 0) > 0 or bool(out.get("warning"))
        )
        return "downgraded" if downgraded else "confident_wrong"
    tol = scenario["tolerance"]
    errors = out.get("errors", {})
    bad = (
        errors.get("frequency_abs_pct", 0.0) > tol.get("frequency_pct", 2.0)
        or errors.get("amplitude_abs_pct", 0.0) > tol.get("amplitude_pct", 5.0)
        or errors.get("phase_circular_abs_deg", 0.0) > tol.get("phase_deg", 3.0)
        or errors.get("gain_abs_db", 0.0) > tol.get("gain_db", 0.6)
    )
    if bad:
        return "confident_wrong" if confidence >= 0.65 else "wrong_low_confidence"
    return "ok"


def _summary(rows):
    accepted = [r for r in rows if r["status"] == "accepted"]
    rejected = [r for r in rows if r["status"] == "rejected"]

    def collect(key):
        return [r["errors"][key] for r in accepted if key in r.get("errors", {})]

    def stats(values):
        if not values:
            return {"mean": None, "max": None, "n": 0}
        return {
            "mean": round(float(np.mean(values)), 4),
            "max": round(float(np.max(values)), 4),
            "n": len(values),
        }

    failures = [r["name"] for r in rows if r["verdict"] not in ("ok", "expected_reject", "downgraded")]
    downgraded = [r["name"] for r in rows if r["verdict"] == "downgraded"]
    wrong_confident = [
        r["name"]
        for r in accepted
        if r["verdict"] in ("confident_wrong", "false_accept")
    ]
    return {
        "total": len(rows),
        "accepted": len(accepted),
        "rejected": len(rejected),
        "frequency_abs_pct": stats(collect("frequency_abs_pct")),
        "amplitude_abs_pct": stats(collect("amplitude_abs_pct")),
        "phase_circular_abs_deg": stats(collect("phase_circular_abs_deg")),
        "gain_abs_db": stats(collect("gain_abs_db")),
        "failures": failures,
        "downgraded": downgraded,
        "confident_wrong": wrong_confident,
    }


def run(selected=None):
    rows = []
    for scenario in build_scenarios():
        if selected and scenario["name"] not in selected:
            continue
        rows.append(_run_scenario(scenario))
    return rows, _summary(rows)


def _print_table(rows):
    width = max(len(r["name"]) for r in rows)
    print(f"{'scenario':<{width}}  {'status':<10} {'verdict':<20} {'conf':>5}  errors")
    for row in rows:
        conf = "-" if row.get("confidence") is None else f"{row['confidence']:.3f}"
        errors = ", ".join(f"{k}={v:g}" for k, v in row.get("errors", {}).items()) or "-"
        print(f"{row['name']:<{width}}  {row['status']:<10} {row['verdict']:<20} {conf:>5}  {errors}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", dest="json_path", type=Path)
    parser.add_argument("--compare", type=Path, help="Earlier JSON report to compare against")
    parser.add_argument("--only", action="append", help="Run only named scenario(s)")
    args = parser.parse_args(argv)
    rows, summary = run(set(args.only) if args.only else None)
    _print_table(rows)
    print(json.dumps({"summary": summary, "rows": rows}, indent=2))
    if args.json_path:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        args.json_path.write_text(
            json.dumps({"summary": summary, "rows": rows}, indent=2), encoding="utf8"
        )
    if args.compare:
        old = json.loads(args.compare.read_text(encoding="utf8"))
        old_summary = old["summary"]
        print("comparison")
        for key in (
            "accepted",
            "rejected",
            "frequency_abs_pct",
            "amplitude_abs_pct",
            "phase_circular_abs_deg",
            "gain_abs_db",
            "confident_wrong",
        ):
            print(f"  {key}: {old_summary.get(key)} -> {summary.get(key)}")
        old_rows = {r["name"]: r for r in old["rows"]}
        for row in rows:
            prev = old_rows.get(row["name"])
            if prev and (
                prev.get("verdict") != row.get("verdict")
                or prev.get("confidence") != row.get("confidence")
            ):
                print(
                    f"  {row['name']}: {prev.get('verdict')} ({prev.get('confidence')}) -> "
                    f"{row.get('verdict')} ({row.get('confidence')})"
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())

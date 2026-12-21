"""Independent adversarial benchmark for Phase 3 scope signal intelligence.

Deterministic scenarios are generated from parametric waveform definitions. Analytical
references come from those parameters and high-resolution analytic quadrature, never
from the measurement pipeline. Both direct sampled signals and rendered scope images
are exercised with separate development and validation splits.
"""

import argparse
import io
import json
import math
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lab.waveform_analysis import (  # noqa: E402
    EXTENDED_WAVEFORM_TYPES,
    analyze_scope_image,
    analyze_waveform,
)

COLORS = {
    "yellow": (255, 221, 40),
    "cyan": (53, 215, 240),
    "green": (52, 245, 100),
    "magenta": (245, 66, 230),
}
TWO_PI = 2.0 * math.pi

# 10 base classes + 15 advanced classes = 25 classes.
CLASSES = list(EXTENDED_WAVEFORM_TYPES)
PERIODIC_CLASSES = {
    "sine",
    "square",
    "triangle",
    "sawtooth",
    "pwm",
    "half_wave_rectified",
    "full_wave_rectified",
    "clipped_sine",
    "narrow_duty_pwm",
    "asymmetric_triangle",
    "switching_ripple",
    "sine_with_harmonic_distortion",
    "crossover_distortion",
    "slew_rate_limited",
    "dc_with_ripple",
}

TOLERANCES = {
    "frequency": ("rel", 0.03),
    "vpp": ("rel", 0.05),
    "vmax": ("rel_vpp", 0.04),
    "vmin": ("rel_vpp", 0.04),
    "rms": ("rel", 0.05),
    "rms_ac": ("rel", 0.05),
    "dc_offset": ("rel_vpp", 0.05),
    "duty_cycle": ("abs_pp", 4.0),
    "rise_time": ("rel", 0.15),
    "fall_time": ("rel", 0.15),
    "thd_percent": ("abs_pp", 6.0),
    "thd_plus_n_percent": ("abs_pp", 6.0),
    "spectral_purity": ("abs", 0.08),
    "crest_factor": ("rel", 0.10),
    "ripple_rms": ("rel", 0.05),
    "ripple_vpp": ("rel", 0.05),
    "rc_time_constant": ("rel", 0.10),
    "damping_coefficient": ("rel", 0.15),
    "ringing_frequency": ("rel", 0.05),
    "settling_time": ("rel", 0.15),
    "pulse_width": ("rel", 0.12),
    "duty_cycle_jitter": ("abs_pp", 1.5),
    "frequency_drift": ("rel", 0.15),
    "frequency_range": ("rel", 0.15),
    "frequency_deviation": ("rel", 0.15),
    "modulation_frequency": ("rel", 0.10),
    "modulation_depth": ("abs", 0.06),
    "slew_rate": ("rel", 0.15),
    "slew_rate_positive": ("rel", 0.15),
    "slew_rate_negative": ("rel", 0.15),
    "overshoot": ("abs_pp", 2.0),
    "undershoot": ("abs_pp", 2.0),
}
RELIABILITY_KEY = {
    "vmax": "vmax",
    "vmin": "vmin",
    "vpp": "vpp",
    "rms": "rms",
    "rms_ac": "rms_ac",
    "dc_offset": "dc_offset",
    "frequency": "frequency",
    "period": "period",
    "duty_cycle": "duty_cycle",
    "rise_time": "rise_time",
    "fall_time": "fall_time",
    "crest_factor": "crest_factor",
    "thd_percent": "thd_percent",
    "thd_plus_n_percent": "thd_plus_n_percent",
    "spectral_purity": "spectral_purity",
    "ripple_rms": "ripple_rms",
    "ripple_vpp": "ripple_vpp",
    "rc_time_constant": "rc_time_constant",
    "damping_coefficient": "damping_coefficient",
    "ringing_frequency": "ringing_frequency",
    "settling_time": "settling_time",
    "pulse_width": "pulse_width",
    "duty_cycle_jitter": "duty_cycle_jitter",
    "frequency_drift": "frequency_drift",
    "frequency_range": "frequency_range",
    "frequency_deviation": "frequency_deviation",
    "modulation_frequency": "modulation_frequency",
    "modulation_depth": "modulation_depth",
    "slew_rate": "slew_rate",
    "slew_rate_positive": "slew_rate_positive",
    "slew_rate_negative": "slew_rate_negative",
    "overshoot": "overshoot",
    "undershoot": "undershoot",
}


def _shape_periodic(kind, phase, p):
    phase = np.asarray(phase, dtype=float)
    if kind == "sine":
        return np.sin(phase)
    if kind == "square":
        return np.where(np.mod(phase / TWO_PI, 1.0) < 0.5, 1.0, -1.0)
    if kind == "pwm":
        return np.where(np.mod(phase / TWO_PI, 1.0) < p["duty"], 1.0, -1.0)
    if kind == "triangle":
        return (2.0 / math.pi) * np.arcsin(np.sin(phase))
    if kind == "sawtooth":
        return 2.0 * np.mod(phase / TWO_PI, 1.0) - 1.0
    if kind == "half_wave_rectified":
        return np.maximum(np.sin(phase), 0.0)
    if kind == "full_wave_rectified":
        return np.abs(np.sin(phase / 2.0))
    if kind == "clipped_sine":
        level = p["clip"]
        return np.clip(np.sin(phase), -level, level)
    if kind == "narrow_duty_pwm":
        return np.where(np.mod(phase / TWO_PI, 1.0) < p["duty"], 1.0, -1.0)
    if kind == "asymmetric_triangle":
        r = p["rise_fraction"]
        frac = np.mod(phase / TWO_PI, 1.0)
        rise = -1.0 + 2.0 * frac / r
        fall = 1.0 - 2.0 * (frac - r) / (1.0 - r)
        return np.where(frac < r, rise, fall)
    if kind == "slew_rate_limited":
        return _soft_rectangle(phase, 0.5, p["edge"])
    if kind in ("switching_ripple", "dc_with_ripple"):
        if kind == "dc_with_ripple" or p.get("ripple_shape") == "sine":
            return np.sin(phase)
        if p.get("ripple_shape") == "sawtooth":
            return 2.0 * np.mod(phase / TWO_PI, 1.0) - 1.0
        if p.get("ripple_shape") == "pwm":
            return np.where(
                np.mod(phase / TWO_PI, 1.0) < p.get("ripple_duty", 0.3), 1.0, -1.0
            )
        return (2.0 / math.pi) * np.arcsin(np.sin(phase))
    if kind == "sine_with_harmonic_distortion":
        return (
            np.sin(phase)
            + p["h3"] * np.sin(3.0 * phase + p["h3_phase"])
            + p["h5"] * np.sin(5.0 * phase + p["h5_phase"])
        )
    if kind == "crossover_distortion":
        sine = np.sin(phase)
        return np.sign(sine) * np.maximum(np.abs(sine) - p["deadzone"], 0.0)
    raise ValueError(f"Unknown periodic kind: {kind}")


def _soft_rectangle(phase, duty, edge):
    phase = np.asarray(phase, dtype=float)
    frac = np.mod(phase / TWO_PI, 1.0)
    out = np.full_like(frac, -1.0)
    high = (frac >= edge / 2.0) & (frac <= duty - edge / 2.0)
    out[high] = 1.0
    mask = (frac >= 0.0) & (frac < edge / 2.0)
    out[mask] = -1.0 + 2.0 * (frac[mask] + edge / 2.0) / edge
    mask = frac > 1.0 - edge / 2.0
    out[mask] = -1.0 + 2.0 * (frac[mask] - (1.0 - edge / 2.0)) / edge
    mask = np.abs(frac - duty) <= edge / 2.0
    if np.any(mask):
        out[mask] = 1.0 - 2.0 * (frac[mask] - (duty - edge / 2.0)) / edge
    return out


def evaluate(kind, p, t):
    """Evaluate the analytic waveform at arbitrary times t."""
    t = np.asarray(t, dtype=float)
    offset = float(p.get("offset", 0.0))
    amp = float(p.get("amp", 1.0))
    if kind == "dc":
        return np.full_like(t, offset)
    if kind == "noisy_unknown":
        value = np.zeros_like(t)
        for freq, a, phase in p["noise_tones"]:
            value += a * np.sin(TWO_PI * freq * t + phase)
        return offset + amp * value
    if kind == "multi_tone":
        return offset + amp * (
            np.sin(TWO_PI * p["f1"] * t + p["phase1"])
            + p["ratio"] * np.sin(TWO_PI * p["f2"] * t + p["phase2"])
        )
    if kind == "amplitude_modulation":
        carrier = np.sin(TWO_PI * p["carrier"] * t + p["phase"])
        envelope = 1.0 + p["mod_depth"] * np.sin(TWO_PI * p["mod_freq"] * t + p["mod_phase"])
        return offset + amp * envelope * carrier
    if kind == "frequency_modulation":
        phase = TWO_PI * p["carrier"] * t + (
            p["deviation"] / max(p["mod_freq"], 1e-12)
        ) * np.sin(TWO_PI * p["mod_freq"] * t + p["mod_phase"]) + p["phase"]
        return offset + amp * np.sin(phase)
    if kind == "chirp":
        k_rate = (p["f1"] - p["f0"]) / p["duration"]
        phase = TWO_PI * (p["f0"] * t + 0.5 * k_rate * t * t) + p["phase"]
        return offset + amp * np.sin(phase)
    if kind == "burst":
        carrier = np.sin(TWO_PI * p["carrier"] * t + p["phase"])
        mask = (t >= p["start"]) & (t <= p["start"] + p["burst_width"])
        return offset + amp * carrier * mask
    if kind == "damped_oscillation":
        return offset + amp * np.exp(-p["alpha"] * t) * np.sin(
            TWO_PI * p["ringing"] * t + p["phase"]
        )
    if kind == "exponential_rc":
        return p["final"] + (p["initial"] - p["final"]) * np.exp(-t / p["tau"])
    if kind == "non_periodic_transient":
        if p["transient_kind"] == "pulse":
            mask = (t >= p["start"]) & (t <= p["start"] + p["width"])
            return offset + amp * mask
        return offset + amp * (t >= p["start"])
    if kind in PERIODIC_CLASSES:
        phase = TWO_PI * p["freq"] * t + p.get("phase", 0.0)
        return offset + amp * _shape_periodic(kind, phase, p)
    raise ValueError(f"Unknown waveform kind: {kind}")


def _make_params(kind, rng, split, index):
    freqs = (
        [80.0, 130.0, 200.0, 320.0, 500.0, 760.0, 1100.0, 1650.0]
        if split == "dev"
        else [95.0, 160.0, 250.0, 380.0, 610.0, 880.0, 1250.0, 1900.0]
    )
    fs_choices = (
        [8000.0, 12000.0, 16000.0, 24000.0]
        if split == "dev"
        else [9000.0, 14000.0, 20000.0, 30000.0]
    )
    sizes = (
        [(520, 416), (640, 512), (800, 640)]
        if split == "dev"
        else [(560, 448), (720, 576), (880, 704)]
    )
    p = {}
    freq = float(freqs[int(rng.integers(0, len(freqs)))])
    cycles = float(rng.uniform(2.35, 5.75))
    if abs(cycles - round(cycles)) < 0.12:
        cycles += 0.37
    amp = float(rng.uniform(0.55, 2.0))
    offset = float(rng.uniform(-0.45, 0.45))
    phase = float(rng.uniform(0.0, TWO_PI))
    p.update({"amp": amp, "offset": offset, "phase": phase})
    if kind == "noisy_unknown":
        tones = []
        base_f = float(rng.uniform(40.0, 180.0))
        for k in range(9):
            ratio = 1.0 + 0.37 * k + 0.071 * k * k
            tones.append(
                (
                    base_f * ratio,
                    float(rng.uniform(0.3, 1.0)),
                    float(rng.uniform(0.0, TWO_PI)),
                )
            )
        scale = sum(abs(a) for _, a, _ in tones)
        p["noise_tones"] = [(f, a / scale, ph) for f, a, ph in tones]
        p["duration"] = float(rng.uniform(0.03, 0.08))
        p["freq"] = None
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * p["duration"]))
        p["expected_frequency"] = None
    elif kind == "dc":
        p["offset"] = float(rng.uniform(-2.2, 2.2))
        p["amp"] = 0.0
        p["duration"] = 0.05
        p["freq"] = None
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * p["duration"]))
        p["expected_frequency"] = None
    elif kind == "multi_tone":
        ratio = float(rng.choice([1.55, 2.45, 2.70, 3.15, 3.40]))
        p["f1"] = freq
        p["f2"] = freq * ratio
        p["ratio"] = float(rng.uniform(0.08, 0.32))
        p["phase1"] = phase
        p["phase2"] = float(rng.uniform(0.0, TWO_PI))
        p["duration"] = cycles / freq
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * p["duration"]))
        p["freq"] = freq
        p["expected_frequency"] = freq
    elif kind == "amplitude_modulation":
        carriers = [340.0, 460.0, 620.0, 810.0] if split == "dev" else [390.0, 540.0, 700.0, 920.0]
        carrier = float(rng.choice(carriers))
        carrier_cycles = float(rng.uniform(6.0, 9.5))
        duration = carrier_cycles / carrier
        mod_cycles = float(rng.uniform(1.5, 2.8))
        p.update(
            {
                "carrier": carrier,
                "duration": duration,
                "mod_freq": mod_cycles / duration,
                "mod_depth": float(rng.uniform(0.22, 0.68)),
                "mod_phase": float(rng.uniform(0.0, TWO_PI)),
                "freq": carrier,
                "expected_frequency": carrier,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * duration))
    elif kind == "frequency_modulation":
        carriers = [360.0, 480.0, 640.0, 820.0] if split == "dev" else [410.0, 560.0, 730.0, 940.0]
        carrier = float(rng.choice(carriers))
        carrier_cycles = float(rng.uniform(7.0, 10.5))
        duration = carrier_cycles / carrier
        mod_cycles = float(rng.uniform(1.5, 2.6))
        p.update(
            {
                "carrier": carrier,
                "duration": duration,
                "mod_freq": mod_cycles / duration,
                "deviation": carrier * float(rng.uniform(0.08, 0.18)),
                "mod_phase": float(rng.uniform(0.0, TWO_PI)),
                "freq": carrier,
                "expected_frequency": carrier,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * duration))
    elif kind == "chirp":
        f0 = float(rng.uniform(70.0, 350.0))
        f1 = f0 * float(rng.uniform(1.7, 3.2))
        avg_cycles = float(rng.uniform(3.5, 6.2))
        duration = avg_cycles / (0.5 * (f0 + f1))
        p.update(
            {
                "f0": f0,
                "f1": f1,
                "duration": duration,
                "freq": 0.5 * (f0 + f1),
                "expected_frequency": None,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * duration))
    elif kind == "burst":
        carrier = float(rng.uniform(260.0, 900.0))
        active_cycles = float(rng.uniform(2.8, 5.5))
        burst_width = active_cycles / carrier
        active_fraction = float(rng.uniform(0.24, 0.55))
        duration = burst_width / active_fraction
        start = (duration - burst_width) * float(rng.uniform(0.25, 0.75))
        p.update(
            {
                "carrier": carrier,
                "duration": duration,
                "burst_width": burst_width,
                "start": start,
                "freq": carrier,
                "expected_frequency": carrier,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * duration))
    elif kind == "damped_oscillation":
        ringing = float(rng.uniform(140.0, 760.0))
        rings = float(rng.uniform(4.0, 6.5))
        duration = rings / ringing
        decay_rate = float(rng.uniform(1.4, 2.8))
        p.update(
            {
                "ringing": ringing,
                "alpha": decay_rate / duration,
                "duration": duration,
                "freq": ringing,
                "expected_frequency": ringing,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * duration))
    elif kind == "exponential_rc":
        duration = float(rng.uniform(0.025, 0.08))
        tau = duration / float(rng.uniform(1.8, 5.2))
        direction = "charge" if index % 2 == 0 else "discharge"
        initial = float(rng.uniform(-1.0, 1.0))
        step = float(rng.uniform(1.0, 2.8)) * (1.0 if direction == "charge" else -1.0)
        p.update(
            {
                "duration": duration,
                "tau": tau,
                "initial": initial,
                "final": initial + step,
                "freq": None,
                "expected_frequency": None,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * duration))
    elif kind == "narrow_duty_pwm":
        freq = float(rng.choice([80.0, 120.0, 160.0, 220.0, 300.0]))
        cycles = float(rng.uniform(2.7, 4.6))
        p.update(
            {
                "freq": freq,
                "duty": float(rng.choice([0.03, 0.04, 0.05, 0.06, 0.075, 0.085])),
                "duration": cycles / freq,
                "expected_frequency": freq,
            }
        )
        p["fs"] = float(rng.choice([12000.0, 16000.0, 24000.0, 30000.0]))
        # Resolve narrow pulses cleanly for direct sampling while preserving duration.
        p["fs"] = max(p["fs"], 8.0 * p["freq"] / max(p["duty"], 1e-6))
        p["n"] = int(round(p["fs"] * p["duration"]))
    elif kind == "asymmetric_triangle":
        p.update(
            {
                "freq": freq,
                "rise_fraction": float(
                    rng.choice([0.15, 0.20, 0.25, 0.30, 0.35, 0.65, 0.70, 0.75, 0.80, 0.85])
                ),
                "duration": cycles / freq,
                "expected_frequency": freq,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * p["duration"]))
    elif kind == "switching_ripple":
        dc_level = float(rng.uniform(1.5, 4.5))
        if rng.random() < 0.5:
            dc_level = -dc_level
        ripple_freq = float(rng.uniform(110.0, 900.0))
        ripple_amp = float(rng.uniform(0.05, min(0.28, abs(dc_level) * 0.16)))
        ripple_shape = str(rng.choice(["triangle", "sawtooth", "pwm"]))
        p.update(
            {
                "offset": dc_level,
                "ripple_amp": ripple_amp,
                "ripple_shape": ripple_shape,
                "ripple_duty": float(rng.uniform(0.2, 0.45)),
                "freq": ripple_freq,
                "duration": cycles / ripple_freq,
                "amp": ripple_amp,
                "expected_frequency": ripple_freq,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * p["duration"]))
    elif kind == "sine_with_harmonic_distortion":
        h3 = float(rng.uniform(0.06, 0.22))
        h5 = float(rng.uniform(0.02, 0.07))
        p.update(
            {
                "freq": freq,
                "h3": h3,
                "h5": h5,
                "h3_phase": float(rng.uniform(0.0, TWO_PI)),
                "h5_phase": float(rng.uniform(0.0, TWO_PI)),
                "duration": cycles / freq,
                "expected_frequency": freq,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * p["duration"]))
    elif kind == "crossover_distortion":
        p.update(
            {
                "freq": freq,
                "deadzone": float(rng.uniform(0.12, 0.35)),
                "duration": cycles / freq,
                "expected_frequency": freq,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * p["duration"]))
    elif kind == "slew_rate_limited":
        p.update(
            {
                "freq": freq,
                "edge": float(rng.choice([0.15, 0.20, 0.25, 0.30, 0.35])),
                "duration": cycles / freq,
                "expected_frequency": freq,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * p["duration"]))
    elif kind == "dc_with_ripple":
        dc_level = float(rng.uniform(1.5, 4.5)) * float(rng.choice([-1.0, 1.0]))
        ripple_freq = float(rng.uniform(80.0, 700.0))
        ripple_amp = float(rng.uniform(0.04, min(0.24, abs(dc_level) * 0.14)))
        p.update(
            {
                "offset": dc_level,
                "amp": ripple_amp,
                "freq": ripple_freq,
                "duration": cycles / ripple_freq,
                "expected_frequency": ripple_freq,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * p["duration"]))
    elif kind == "non_periodic_transient":
        duration = float(rng.uniform(0.025, 0.06))
        p["amp"] = float(rng.uniform(0.8, 2.4))
        p["offset"] = float(rng.uniform(-0.35, 0.35))
        kind_t = "pulse" if index % 3 != 2 else "step"
        p["transient_kind"] = kind_t
        if kind_t == "pulse":
            width = duration * float(rng.uniform(0.08, 0.24))
            start = (duration - width) * float(rng.uniform(0.25, 0.75))
            p["width"] = width
            p["start"] = start
        else:
            p["width"] = None
            p["start"] = duration * float(rng.uniform(0.32, 0.68))
        p.update({"duration": duration, "freq": None, "expected_frequency": None})
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * duration))
    else:
        # Base periodic families and clipped sine.
        p.update(
            {
                "freq": freq,
                "duration": cycles / freq,
                "expected_frequency": freq,
            }
        )
        p["fs"] = float(rng.choice(fs_choices))
        p["n"] = int(round(p["fs"] * p["duration"]))
        if kind == "pwm":
            duty = float(rng.uniform(0.16, 0.42))
            if rng.random() < 0.5:
                duty = 1.0 - duty
            p["duty"] = duty
        elif kind == "clipped_sine":
            p["clip"] = float(rng.uniform(0.42, 0.86))
            p["screen_overflow"] = False
            if index % 5 == 4:
                p["screen_overflow"] = True
                peak_div = float(rng.uniform(4.5, 5.2))
                p["clip"] = 4.0 / peak_div
                p["screen_peak_div"] = peak_div
    # Non-stress captures need enough samples for a meaningful analysis. Sampling
    # stress cases below deliberately override fs/n for their specific slice.
    if kind != "narrow_duty_pwm" and p.get("duration") and p.get("fs"):
        needed_fs = 48.0 / p["duration"]
        if p["fs"] < needed_fs:
            p["fs"] = float(math.ceil(needed_fs))
            p["n"] = int(round(p["fs"] * p["duration"]))

    # Sampling stress cases (few, deterministic, applied only to simple periodic families).
    if (
        kind in ("sine", "square", "triangle", "pwm", "dc_with_ripple")
        and index == 12
    ):
        if p.get("freq"):
            p["fs"] = max(4.0 * p["freq"], 300.0)
            if kind == "dc_with_ripple":
                p["fs"] = max(12.0 * p["freq"], 600.0)
            p["n"] = max(64, int(round(p["fs"] * p["duration"])))
    if kind == "sine" and index == 13:
        p["fs"] = 8000.0
        p["freq"] = 0.42 * p["fs"]
        p["duration"] = 4.3 / p["freq"]
        p["n"] = int(round(p["fs"] * p["duration"]))
        p["expected_frequency"] = p["freq"]

    # Mode and capture modifiers.
    mode = "image" if index in (3, 8, 13, 18, 21) else "direct"
    if index == 11:
        mode = "direct_glitch"
    p["kind"] = kind
    p["mode"] = mode
    width, height = sizes[int(rng.integers(0, len(sizes)))]
    p["width"] = int(width)
    p["height"] = int(height)
    p["color"] = str(rng.choice(list(COLORS)))
    p["noise_sigma"] = float(rng.uniform(0.0, 0.035)) * max(abs(p["offset"]) + p["amp"], 0.4)
    if index % 6 == 5:
        p["noise_sigma"] *= 1.8
    if kind == "dc":
        p["noise_sigma"] = 0.0
    p["jitter_px"] = float(rng.uniform(0.0, 2.4)) if index % 5 == 2 else 0.0
    p["blur"] = float(rng.uniform(0.4, 1.5)) if (mode == "image" and index % 4 == 0) else 0.0
    p["pixel_noise"] = float(rng.uniform(2.0, 12.0)) if (mode == "image" and index % 5 == 1) else 0.0
    p["perspective"] = bool(mode == "image" and index % 3 == 0)
    p["jpeg_quality"] = int(rng.integers(64, 93)) if mode == "image" else None
    p["labels"] = bool(mode == "image" and index % 4 == 2)
    p["glare"] = (
        (
            round(width * rng.uniform(0.50, 0.62)),
            round(height * rng.uniform(0.04, 0.12)),
            round(width * rng.uniform(0.68, 0.78)),
            round(height * rng.uniform(0.18, 0.30)),
        )
        if mode == "image" and index % 7 == 6
        else None
    )
    p["missing"] = (
        (
            round(width * rng.uniform(0.35, 0.45)),
            round(width * rng.uniform(0.48, 0.53)),
        )
        if mode == "image" and index % 9 == 4
        else None
    )
    if mode == "direct_glitch":
        p["glitch_fraction"] = float(rng.uniform(0.25, 0.75))
        p["glitch_amplitude"] = float(rng.uniform(1.2, 2.6)) * max(
            abs(p["offset"]) + p["amp"], 0.5
        )
        p["glitch_sign"] = float(rng.choice([-1.0, 1.0]))
    if kind == "clipped_sine" and p.get("screen_overflow"):
        p["vdiv_override"] = abs(p["amp"]) * p["clip"] / 4.0
    return p


def build_scenarios(split="all"):
    scenarios = []
    for split_name in (["dev", "validation"] if split == "all" else [split]):
        seed_base = 90210 if split_name == "dev" else 90210 + len(CLASSES) * 1009
        for class_index, kind in enumerate(CLASSES):
            for index in range(22):
                scen_seed = seed_base + class_index * 1009 + index
                rng_i = np.random.default_rng(scen_seed)
                p = _make_params(kind, rng_i, split_name, index)
                p["seed"] = scen_seed
                scenarios.append(
                    {
                        "name": f"{split_name}_{kind}_{index:02d}",
                        "split": split_name,
                        "kind": kind,
                        "params": p,
                    }
                )
    return scenarios


def make_direct_signal(p):
    kind = p["kind"]
    t = np.arange(p["n"], dtype=float) / p["fs"]
    if kind == "exponential_rc":
        t = (np.arange(p["n"]) / max(p["n"] - 1, 1)) * p["duration"]
    elif kind == "dc":
        t = np.arange(p["n"], dtype=float) / p["fs"]
    y = evaluate(kind, p, t)
    if p.get("noise_sigma", 0.0) > 0:
        rng = np.random.default_rng(p["seed"] + 77)
        y = y + rng.normal(0.0, p["noise_sigma"], len(y))
    if p["mode"] == "direct_glitch":
        idx = int(round(p["glitch_fraction"] * (len(y) - 1)))
        idx = min(max(idx, 1), len(y) - 2)
        y[idx] += p["glitch_sign"] * p["glitch_amplitude"]
        p["glitch_index"] = idx
    return t, y


def _render_image(p):
    kind = p["kind"]
    width = p["width"]
    height = p["height"]
    duration = p["duration"]
    t_dense = np.linspace(0.0, duration, 4096)
    dense_values = evaluate(kind, p, t_dense)
    peak_span = max(abs(float(np.max(dense_values))), abs(float(np.min(dense_values))), 1e-6)
    vdiv_options = [0.1, 0.2, 0.5, 1.0, 2.0, 5.0]
    vdiv = None
    for candidate in vdiv_options:
        div = peak_span / candidate
        if 0.8 <= div <= 3.4:
            vdiv = candidate
            break
    if p.get("vdiv_override"):
        vdiv = p["vdiv_override"]
    if vdiv is None:
        vdiv = max(peak_span / 2.5, 1e-3)
    sdiv = duration / 10.0
    img = Image.new("RGB", (width, height), "#0a1d30")
    pen = ImageDraw.Draw(img)
    for i in range(11):
        x = round(i * (width - 1) / 10)
        pen.line((x, 0, x, height - 1), fill="#465c70", width=1)
    for j in range(9):
        y = round(j * (height - 1) / 8)
        pen.line((0, y, width - 1, y), fill="#465c70", width=1)
    color = COLORS[p["color"]]
    xs = np.arange(width)
    t_pix = xs / max(width - 1, 1) * duration
    values = evaluate(kind, p, t_pix)
    if p.get("noise_sigma", 0.0) > 0:
        rng = np.random.default_rng(p["seed"] + 123)
        values = values + rng.normal(0.0, p["noise_sigma"], len(values))
    ys = (height - 1) * 0.5 - (values / (vdiv * 8.0)) * (height - 1)
    if p.get("jitter_px", 0.0) > 0:
        rng = np.random.default_rng(p["seed"] + 321)
        ys = ys + rng.normal(0.0, p["jitter_px"], len(ys))
    ys = np.round(ys).astype(int)
    if p.get("missing"):
        x0, x1 = p["missing"]
        runs = [(xs[:x0], ys[:x0]), (xs[x1:], ys[x1:])]
    else:
        runs = [(xs, ys)]
    for rx, ry in runs:
        if len(rx) >= 2:
            pen.line(list(zip(rx.tolist(), ry.tolist())), fill=color, width=4, joint="curve")
    if p.get("labels"):
        font = ImageFont.load_default(size=16)
        pen.text((round(0.02 * width), round(0.01 * height)), "CH1 1.00V/div", fill=color, font=font)
    if p.get("glare"):
        pen.rectangle(tuple(p["glare"]), fill="#ffffff")
    if p.get("blur", 0.0) > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=p["blur"]))
    if p.get("pixel_noise", 0.0) > 0:
        rng = np.random.default_rng(p["seed"] + 999)
        arr = np.array(img, dtype=np.float32)
        arr += rng.normal(0.0, p["pixel_noise"], arr.shape)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    raw = buf.getvalue()
    if p.get("perspective"):
        panel = cv2.cvtColor(np.array(Image.open(io.BytesIO(raw))), cv2.COLOR_RGB2BGR)
        h, w = panel.shape[:2]
        canvas_size = (max(900, w + 320), max(700, h + 250))
        canvas_value = 186 if p["seed"] % 2 == 0 else 18
        canvas = np.full((canvas_size[1], canvas_size[0], 3), canvas_value, dtype=np.uint8)
        dst = np.float32(
            [
                [170 + (p["seed"] % 3) * 20, 125 + (p["seed"] % 2) * 15],
                [w * 0.98 + 150, 108 + (p["seed"] % 3) * 16],
                [w * 0.98 + 180, h * 0.98 + 90],
                [140 + (p["seed"] % 2) * 20, h * 0.98 + 112],
            ]
        )
        src = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
        mat = cv2.getPerspectiveTransform(src, dst)
        warped = cv2.warpPerspective(panel, mat, canvas_size)
        mask = cv2.warpPerspective(np.full((h, w), 255, dtype=np.uint8), mat, canvas_size)
        canvas[mask > 0] = warped[mask > 0]
        ok, encoded = cv2.imencode(
            ".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, int(p.get("jpeg_quality", 82))]
        )
        if not ok:
            raise RuntimeError("Could not encode synthetic perspective frame")
        raw = encoded.tobytes()
    elif p.get("jpeg_quality"):
        arr = np.array(Image.open(io.BytesIO(raw)))
        bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
        ok, encoded = cv2.imencode(
            ".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, int(p["jpeg_quality"])]
        )
        if not ok:
            raise RuntimeError("Could not encode synthetic JPEG frame")
        raw = encoded.tobytes()
    p["_pixel_volts"] = float(vdiv) * 8.0 / max(height - 1, 1)
    options = {
        "channel": p["color"],
        "vdiv": float(vdiv),
        "sdiv": float(sdiv),
        "divx": 10,
        "divy": 8,
        "zero": 50,
    }
    return raw, options


def _dense_reference_periodic(kind, p):
    phase = np.linspace(0.0, TWO_PI, 32768, endpoint=False)
    shape = _shape_periodic(kind, phase, p)
    amp = float(p["amp"])
    offset = float(p["offset"])
    y = offset + amp * shape
    vmax = float(np.max(y))
    vmin = float(np.min(y))
    vpp = vmax - vmin
    dc = float(np.mean(y))
    rms_ac = float(np.std(y))
    rms = math.hypot(dc, rms_ac)
    peak_dev = max(abs(vmax - dc), abs(vmin - dc))
    crest = peak_dev / max(rms_ac, 1e-15)
    threshold = 0.5 * (vmax + vmin)
    duty = float(np.mean(y > threshold))
    spectrum = np.abs(np.fft.rfft(shape - np.mean(shape)))
    fundamental = float(spectrum[1]) if len(spectrum) > 1 else 0.0
    if fundamental > 1e-12:
        harmonic_energy = float(np.sum(spectrum[2:65] ** 2))
        thd = 100.0 * math.sqrt(harmonic_energy) / fundamental
    else:
        thd = None
    fundamental_rms = abs(amp) * math.sqrt(2.0) * fundamental / len(phase)
    return {
        "vmax": vmax,
        "vmin": vmin,
        "vpp": vpp,
        "rms": rms,
        "rms_ac": rms_ac,
        "dc_offset": dc,
        "crest_factor": crest,
        "duty_cycle": duty,
        "thd_percent": thd,
        "_fundamental_rms": fundamental_rms,
    }


def reference(kind, p):
    """Analytic/high-resolution references derived only from generator parameters."""
    if kind == "noisy_unknown":
        return {}
    if kind == "dc":
        offset = float(p["offset"])
        return {
            "vmax": offset,
            "vmin": offset,
            "vpp": 0.0,
            "rms": abs(offset),
            "rms_ac": 0.0,
            "dc_offset": offset,
            "ripple_rms": 0.0,
            "ripple_vpp": 0.0,
        }
    ref = {}
    if kind in PERIODIC_CLASSES and kind not in ("switching_ripple", "dc_with_ripple"):
        ref.update(_dense_reference_periodic(kind, p))
        fundamental_rms = float(ref.pop("_fundamental_rms", 0.0))
        noise_sigma = float(p.get("noise_sigma", 0.0))
        ref["frequency"] = float(p["expected_frequency"])
        if kind in (
            "sine",
            "triangle",
            "square",
            "sawtooth",
            "pwm",
            "half_wave_rectified",
            "full_wave_rectified",
        ):
            thd = float(ref.get("thd_percent") or 0.0)
            noise_component = (
                100.0 * noise_sigma / fundamental_rms if fundamental_rms > 1e-15 else 0.0
            )
            thd_n = math.hypot(thd, noise_component)
            ref["thd_plus_n_percent"] = thd_n
            ref["spectral_purity"] = max(0.0, 1.0 - thd_n / 100.0)
        if kind == "sine":
            f = p["freq"]
            ref.update(
                {
                    "rise_time": math.asin(0.8) / (math.pi * f),
                    "fall_time": math.asin(0.8) / (math.pi * f),
                    "slew_rate": TWO_PI * f * abs(p["amp"]),
                }
            )
        elif kind == "triangle":
            ref.update({"rise_time": 0.4 / p["freq"], "fall_time": 0.4 / p["freq"]})
        elif kind == "sawtooth":
            ref["rise_time"] = 0.8 / p["freq"]
            ref["fall_time"] = None
        elif kind == "asymmetric_triangle":
            r = p["rise_fraction"]
            t_period = 1.0 / p["freq"]
            ref.update(
                {
                    "rise_time": 0.8 * r * t_period,
                    "fall_time": 0.8 * (1.0 - r) * t_period,
                }
            )
        elif kind in ("pwm", "narrow_duty_pwm"):
            ref["pulse_width"] = p["duty"] / p["freq"]
            ref["duty_cycle_jitter"] = 0.0
        elif kind == "square":
            ref["pulse_width"] = 0.5 / p["freq"]
            ref["duty_cycle_jitter"] = 0.0
        elif kind == "clipped_sine":
            ref.update(
                {
                    "rise_time": math.asin(0.8 * p["clip"]) / (math.pi * p["freq"]),
                    "fall_time": math.asin(0.8 * p["clip"]) / (math.pi * p["freq"]),
                }
            )
        elif kind == "slew_rate_limited":
            period = 1.0 / p["freq"]
            ref.update(
                {
                    "slew_rate": 2.0 * abs(p["amp"]) / (p["edge"] * period),
                    "rise_time": 0.8 * p["edge"] * period,
                    "fall_time": 0.8 * p["edge"] * period,
                }
            )
            ref["pulse_width"] = ref["duty_cycle"] * period
        return {k: v for k, v in ref.items() if v is not None or k in ("fall_time",)}

    if kind in ("switching_ripple", "dc_with_ripple"):
        freq = float(p["freq"])
        if kind == "dc_with_ripple":
            amplitude = float(p["amp"])
            offset = float(p["offset"])
            shape = np.sin(np.linspace(0, TWO_PI, 4096, endpoint=False))
            ripple_rms = amplitude / math.sqrt(2.0)
            ripple_vpp = 2.0 * amplitude
        else:
            amplitude = float(p["ripple_amp"])
            offset = float(p["offset"])
            phase = np.linspace(0, TWO_PI, 4096, endpoint=False)
            shape = _shape_periodic(kind, phase, p)
            shape = shape - np.mean(shape)
            ripple_rms = amplitude * float(np.std(shape))
            ripple_vpp = amplitude * float(np.ptp(shape))
        ymax = offset + amplitude * float(np.max(shape))
        ymin = offset + amplitude * float(np.min(shape))
        dc_mean = offset + amplitude * float(np.mean(shape))
        rms = math.hypot(dc_mean, ripple_rms)
        peak_dev = max(abs(ymax - dc_mean), abs(ymin - dc_mean))
        return {
            "frequency": freq,
            "vmax": ymax,
            "vmin": ymin,
            "vpp": ymax - ymin,
            "rms": rms,
            "rms_ac": ripple_rms,
            "dc_offset": dc_mean,
            "ripple_rms": ripple_rms,
            "ripple_vpp": ripple_vpp,
            "crest_factor": peak_dev / max(ripple_rms, 1e-15),
        }

    duration = float(p["duration"])
    if kind == "multi_tone":
        t = np.linspace(0.0, duration, 32768, endpoint=False)
        y = evaluate(kind, p, t)
        f1 = float(p["f1"])
        ratio = float(p["ratio"])
        thd_n = 100.0 * ratio
        return {
            "frequency": f1,
            "vmax": float(np.max(y)),
            "vmin": float(np.min(y)),
            "vpp": float(np.ptp(y)),
            "rms": float(np.sqrt(np.mean(y * y))),
            "rms_ac": float(np.std(y)),
            "dc_offset": float(np.mean(y)),
            "non_harmonic_ratio": ratio,
            "thd_plus_n_percent": thd_n,
            "spectral_purity": max(0.0, 1.0 - thd_n / 100.0),
        }
    if kind == "amplitude_modulation":
        t = np.linspace(0.0, duration, 32768, endpoint=False)
        y = evaluate(kind, p, t)
        return {
            "frequency": float(p["carrier"]),
            "vmax": float(np.max(y)),
            "vmin": float(np.min(y)),
            "vpp": float(np.ptp(y)),
            "rms": float(np.sqrt(np.mean(y * y))),
            "rms_ac": float(np.std(y)),
            "dc_offset": float(np.mean(y)),
            "modulation_frequency": float(p["mod_freq"]),
            "modulation_depth": float(p["mod_depth"]),
        }
    if kind == "frequency_modulation":
        t = np.linspace(0.0, duration, 32768, endpoint=False)
        y = evaluate(kind, p, t)
        return {
            "frequency": float(p["carrier"]),
            "frequency_deviation": float(p["deviation"]),
            "frequency_range": 2.0 * float(p["deviation"]),
            "modulation_frequency": float(p["mod_freq"]),
            "vmax": float(np.max(y)),
            "vmin": float(np.min(y)),
            "vpp": float(np.ptp(y)),
            "rms": float(np.sqrt(np.mean(y * y))),
            "rms_ac": float(np.std(y)),
            "dc_offset": float(np.mean(y)),
        }
    if kind == "chirp":
        t = np.linspace(0.0, duration, 32768, endpoint=False)
        y = evaluate(kind, p, t)
        return {
            "frequency_drift": float((p["f1"] - p["f0"]) / duration),
            "frequency_range": abs(float(p["f1"] - p["f0"])),
            "vmax": float(np.max(y)),
            "vmin": float(np.min(y)),
            "vpp": float(np.ptp(y)),
            "rms": float(np.sqrt(np.mean(y * y))),
            "rms_ac": float(np.std(y)),
            "dc_offset": float(np.mean(y)),
        }
    if kind == "burst":
        t = np.linspace(0.0, duration, 32768, endpoint=False)
        y = evaluate(kind, p, t)
        dense_rms = float(np.sqrt(np.mean(y * y)))
        return {
            "frequency": float(p["carrier"]),
            "pulse_width": float(p["burst_width"]),
            "burst_width": float(p["burst_width"]),
            "vmax": float(np.max(y)),
            "vmin": float(np.min(y)),
            "vpp": float(np.ptp(y)),
            "rms": dense_rms,
            "rms_ac": float(np.std(y)),
            "dc_offset": float(np.mean(y)),
        }
    if kind == "damped_oscillation":
        t = np.linspace(0.0, duration, 32768, endpoint=False)
        y = evaluate(kind, p, t)
        alpha = float(p["alpha"])
        settle = math.log(50.0) / alpha
        return {
            "frequency": float(p["ringing"]),
            "ringing_frequency": float(p["ringing"]),
            "damping_coefficient": alpha,
            "settling_time": settle if settle <= duration else None,
            "vmax": float(np.max(y)),
            "vmin": float(np.min(y)),
            "vpp": float(np.ptp(y)),
            "rms": float(np.sqrt(np.mean(y * y))),
            "rms_ac": float(np.std(y)),
            "dc_offset": float(np.mean(y)),
        }
    if kind == "exponential_rc":
        t = np.linspace(0.0, duration, 32768, endpoint=False)
        y = evaluate(kind, p, t)
        tau = float(p["tau"])
        settle = tau * math.log(50.0)
        return {
            "rc_time_constant": tau,
            "settling_time": settle if settle <= duration else None,
            "vmax": float(np.max(y)),
            "vmin": float(np.min(y)),
            "vpp": float(np.ptp(y)),
            "rms": float(np.sqrt(np.mean(y * y))),
            "rms_ac": float(np.std(y)),
            "dc_offset": float(np.mean(y)),
        }
    if kind == "sine_with_harmonic_distortion":
        t = np.linspace(0.0, duration, 32768, endpoint=False)
        y = evaluate(kind, p, t)
        thd = 100.0 * math.hypot(p["h3"], p["h5"])
        return {
            "frequency": float(p["freq"]),
            "vmax": float(np.max(y)),
            "vmin": float(np.min(y)),
            "vpp": float(np.ptp(y)),
            "rms": float(np.sqrt(np.mean(y * y))),
            "rms_ac": float(np.std(y)),
            "dc_offset": float(np.mean(y)),
            "thd_percent": thd,
            "thd_plus_n_percent": thd,
            "spectral_purity": max(0.0, 1.0 - thd / 100.0),
        }
    if kind == "crossover_distortion":
        t = np.linspace(0.0, duration, 32768, endpoint=False)
        y = evaluate(kind, p, t)
        thd = _dense_reference_periodic(kind, p)["thd_percent"]
        return {
            "frequency": float(p["freq"]),
            "vmax": float(np.max(y)),
            "vmin": float(np.min(y)),
            "vpp": float(np.ptp(y)),
            "rms": float(np.sqrt(np.mean(y * y))),
            "rms_ac": float(np.std(y)),
            "dc_offset": float(np.mean(y)),
            "spectral_purity": max(0.0, 1.0 - (thd or 0.0) / 100.0),
            "thd_percent": thd,
        }
    if kind == "non_periodic_transient":
        t = np.linspace(0.0, duration, 32768, endpoint=False)
        y = evaluate(kind, p, t)
        return {
            "pulse_width": p.get("width"),
            "vmax": float(np.max(y)),
            "vmin": float(np.min(y)),
            "vpp": float(np.ptp(y)),
            "rms": float(np.sqrt(np.mean(y * y))),
            "rms_ac": float(np.std(y)),
            "dc_offset": float(np.mean(y)),
        }
    return ref


RESOLUTION_METRICS = {
    "vmax",
    "vmin",
    "vpp",
    "rms",
    "rms_ac",
    "dc_offset",
    "ripple_rms",
    "ripple_vpp",
}


def _error(metric, measured, expected):
    if measured is None or expected is None:
        return None
    measured = float(measured)
    expected = float(expected)
    mode, tol = TOLERANCES.get(metric, ("rel", 0.1))
    diff = abs(measured - expected)
    if mode in ("abs_pp", "abs", "rel_vpp"):
        return diff
    if abs(expected) <= 1e-12:
        return None if diff <= 1e-9 else float("inf")
    return diff / abs(expected)


def _error_with_tolerance(metric, measured, expected, p, ref):
    """Return (error_for_summary, within_tolerance) with image pixel floor."""
    if measured is None or expected is None:
        return None, False
    measured = float(measured)
    expected = float(expected)
    mode, tol = TOLERANCES.get(metric, ("rel", 0.1))
    diff = abs(measured - expected)
    floor = 0.0
    if p.get("mode") not in ("direct", "direct_glitch") and metric in RESOLUTION_METRICS:
        floor = 1.25 * float(p.get("_pixel_volts", 0.0) or 0.0)
    if mode == "rel":
        if abs(expected) <= 1e-12:
            return diff, diff <= floor + 1e-9
        return diff / abs(expected), diff <= tol * abs(expected) + floor + 1e-9
    if mode == "rel_vpp":
        vpp = abs(float(ref.get("vpp", 0.0)))
        return diff, diff <= tol * vpp + floor + 1e-9
    if mode == "abs_pp":
        if metric == "duty_cycle":
            value = diff * 100.0
            return value, value <= tol
        return diff, diff <= tol + floor
    if mode == "abs":
        return diff, diff <= tol + floor
    return diff, False


def _within_tolerance(metric, error, expected, p, ref):
    if error is None or not math.isfinite(error):
        return False
    mode, tol = TOLERANCES.get(metric, ("rel", 0.1))
    if mode == "rel":
        return error <= tol
    if mode == "rel_vpp":
        vpp = abs(float(ref.get("vpp", 0.0)))
        return error <= tol * max(vpp, 1e-12)
    if mode == "abs_pp":
        return error * 100.0 <= tol if metric == "duty_cycle" else error <= tol
    if mode == "abs":
        return error <= tol
    return False


def evaluate_scenario(scenario):
    kind = scenario["kind"]
    p = scenario["params"]
    mode = p["mode"]
    row = {"name": scenario["name"], "split": scenario["split"], "kind": kind, "mode": mode}
    start = time.perf_counter()
    try:
        if mode in ("direct", "direct_glitch"):
            t, y = make_direct_signal(p)
            result = analyze_waveform(t, y, known_zero=True)
            row["detected_glitch"] = bool(result.get("impulse_detected", False))
            row["robust_vpp"] = result.get("robust_vpp")
        else:
            raw, options = _render_image(p)
            result = analyze_scope_image(raw, options)
            row["detected_glitch"] = bool(result.get("impulse_detected", False))
            row["robust_vpp"] = result.get("robust_vpp")
        elapsed = (time.perf_counter() - start) * 1000.0
        row["status"] = "accepted"
        row["runtime_ms"] = round(elapsed, 2)
        row["predicted_type"] = result["type"]
        row["measurement_reliability"] = {
            key: {
                "reliable": bool(entry.get("reliable", False)),
                "auto_usable": bool(entry.get("auto_usable", False)),
                "reason": entry.get("reason", ""),
            }
            for key, entry in result.get("reliability", {}).items()
        }
        row["clipping_kind_correct"] = None
        if kind == "clipped_sine":
            expected_clip = (
                "screen_overflow"
                if mode == "image" and p.get("screen_overflow")
                else "signal_flat_top"
            )
            row["clipping_kind_correct"] = (
                result.get("clipping", {}).get("kind") == expected_clip
            )
        row["classification_correct"] = result["type"] == kind
        row["dominant_waveform_correct"] = result.get("dominant_waveform") == (
            "sine" if kind == "sine_with_harmonic_distortion" or kind == "multi_tone"
            else "square" if kind == "slew_rate_limited"
            else "triangle" if kind == "asymmetric_triangle"
            else "pwm" if kind == "narrow_duty_pwm"
            else "ripple" if kind == "switching_ripple"
            else "dc" if kind in ("dc", "dc_with_ripple")
            else "transient" if kind == "non_periodic_transient"
            else "exponential" if kind == "exponential_rc"
            else "sine" if kind in (
                "amplitude_modulation",
                "frequency_modulation",
                "chirp",
                "burst",
                "damped_oscillation",
                "sine",
                "clipped_sine",
            )
            else kind
        )
        row["type_confidence"] = result.get("type_confidence")
        row["ambiguous"] = bool(result.get("ambiguous", False))
        row["auto_evaluation_eligible"] = bool(result.get("auto_evaluation_eligible", False))
        row["blockers"] = list(result.get("auto_evaluation_blockers", []))
        row["clipping_kind"] = result.get("clipping", {}).get("kind")
        ref = reference(kind, p)
        errors = {}
        present = 0
        auto_usable_count = 0
        applicable = 0
        false_auto_metrics = []
        for metric, expected in ref.items():
            if metric not in RELIABILITY_KEY and metric not in (
                "vmax",
                "vmin",
                "vpp",
                "rms",
                "rms_ac",
                "dc_offset",
                "frequency",
                "duty_cycle",
                "rise_time",
                "fall_time",
                "thd_percent",
                "thd_plus_n_percent",
                "spectral_purity",
                "crest_factor",
                "ripple_rms",
                "ripple_vpp",
                "rc_time_constant",
                "damping_coefficient",
                "ringing_frequency",
                "settling_time",
                "pulse_width",
                "duty_cycle_jitter",
                "frequency_drift",
                "frequency_range",
                "frequency_deviation",
                "modulation_frequency",
                "modulation_depth",
                "slew_rate",
            ):
                continue
            if mode == "direct_glitch" and metric in (
                "vmax",
                "vmin",
                "vpp",
                "rms",
                "rms_ac",
                "crest_factor",
                "dc_offset",
                "ripple_rms",
                "ripple_vpp",
            ):
                continue
            applicable += 1
            measured = (
                row["robust_vpp"]
                if (mode == "direct_glitch" and metric == "robust_vpp")
                else result.get(metric)
            )
            if measured is not None:
                present += 1
            rel_key = RELIABILITY_KEY.get(metric, metric)
            rel = result.get("reliability", {}).get(rel_key, {})
            is_auto = bool(rel.get("auto_usable", False))
            if is_auto:
                auto_usable_count += 1
            if expected is None:
                # Applicable metric where the requested reference is intentionally
                # absent (e.g. settling time beyond capture). Auto-usable numeric
                # fabrication is flagged.
                if is_auto and measured is not None:
                    false_auto_metrics.append(metric)
                continue
            err, within = _error_with_tolerance(metric, measured, expected, p, ref)
            if err is None:
                row.setdefault("missing_metrics", []).append(metric)
                continue
            errors[metric] = err
            if is_auto and not within:
                false_auto_metrics.append(metric)
        row["errors"] = {
            k: round(float(v), 5) for k, v in errors.items() if math.isfinite(v)
        }
        row["nonfinite_errors"] = [k for k, v in errors.items() if not math.isfinite(v)]
        row["applicable_metrics"] = applicable
        row["present_metrics"] = present
        row["auto_usable_metrics"] = auto_usable_count
        row["false_auto_usable_metrics"] = false_auto_metrics
        if mode == "direct_glitch":
            row["glitch_detection_correct"] = bool(result.get("impulse_detected"))
            base_ref = reference(kind, p)
            robust_err = _error("vpp", result.get("robust_vpp"), base_ref.get("vpp"))
            row["robust_vpp_error"] = robust_err
        else:
            row["glitch_detection_correct"] = None
            row["robust_vpp_error"] = None
        bad_class = not row["classification_correct"]
        confident_bad = bool(
            bad_class
            and not row["ambiguous"]
            and float(row.get("type_confidence") or 0.0) >= 0.75
        )
        row["false_high_confidence"] = confident_bad
        row["coverage"] = 1.0 if applicable == 0 else present / applicable
        row["auto_coverage"] = 1.0 if applicable == 0 else auto_usable_count / applicable
        return row
    except Exception as exc:  # noqa: BLE001 - benchmark records all failures
        elapsed = (time.perf_counter() - start) * 1000.0
        row.update(
            {
                "status": "rejected",
                "runtime_ms": round(elapsed, 2),
                "error": f"{type(exc).__name__}: {exc}",
                "classification_correct": False,
                "predicted_type": None,
                "false_high_confidence": False,
                "errors": {},
                "false_auto_usable_metrics": [],
                "applicable_metrics": 0,
                "present_metrics": 0,
                "auto_usable_metrics": 0,
                "coverage": 0.0,
                "auto_coverage": 0.0,
            }
        )
        return row


def summarize(rows):
    classes = CLASSES
    confusion = {truth: Counter() for truth in classes}
    class_stats = {}
    for truth in classes:
        sample = [r for r in rows if r["kind"] == truth]
        accepted = [r for r in sample if r["status"] == "accepted"]
        for row in accepted:
            confusing = row.get("predicted_type") or "REJECTED"
            confusion[truth][confusing] += 1
        metrics = defaultdict(list)
        false_auto = Counter()
        auto_counts = Counter()
        for row in accepted:
            for metric, err in row.get("errors", {}).items():
                metrics[metric].append(float(err))
            for metric in row.get("false_auto_usable_metrics", []):
                false_auto[metric] += 1
            for metric, rel in row.get("measurement_reliability", {}).items():
                if isinstance(rel, dict) and rel.get("auto_usable"):
                    auto_counts[metric] += 1
        class_stats[truth] = {
            "n": len(sample),
            "accepted": len(accepted),
            "rejected": len(sample) - len(accepted),
            "rejection_rate": round((len(sample) - len(accepted)) / max(len(sample), 1), 4),
            "classification_accuracy": round(
                sum(bool(r.get("classification_correct")) for r in accepted)
                / max(len(accepted), 1),
                4,
            ),
            "false_high_confidence_rate": round(
                sum(bool(r.get("false_high_confidence")) for r in sample)
                / max(len(sample), 1),
                4,
            ),
            "auto_eligible_rate": round(
                sum(bool(r.get("auto_evaluation_eligible")) for r in accepted)
                / max(len(accepted), 1),
                4,
            ),
            "mean_coverage": round(
                float(np.mean([r.get("coverage", 0.0) for r in accepted]))
                if accepted
                else 0.0,
                4,
            ),
            "mean_auto_coverage": round(
                float(np.mean([r.get("auto_coverage", 0.0) for r in accepted]))
                if accepted
                else 0.0,
                4,
            ),
            "runtime_ms": {
                "mean": round(float(np.mean([r["runtime_ms"] for r in sample])), 2)
                if sample
                else None,
                "p95": round(float(np.percentile([r["runtime_ms"] for r in sample], 95)), 2)
                if sample
                else None,
                "max": round(float(np.max([r["runtime_ms"] for r in sample])), 2)
                if sample
                else None,
            },
            "false_auto_usable_metrics": dict(false_auto),
            "measurement_errors": {
                metric: {
                    "n": len(values),
                    "mae": round(float(np.mean(values)), 5),
                    "rmse": round(float(np.sqrt(np.mean(np.square(values)))), 5),
                    "p95": round(float(np.percentile(values, 95)), 5),
                    "max": round(float(np.max(values)), 5),
                }
                for metric, values in sorted(metrics.items())
            },
        }
    overall_metrics = defaultdict(list)
    false_auto_total = Counter()
    auto_total = Counter()
    for row in rows:
        if row["status"] != "accepted":
            continue
        for metric, err in row.get("errors", {}).items():
            overall_metrics[metric].append(float(err))
        for metric in row.get("false_auto_usable_metrics", []):
            false_auto_total[metric] += 1
        for metric, rel in row.get("measurement_reliability", {}).items():
            if isinstance(rel, dict) and rel.get("auto_usable"):
                auto_total[metric] += 1
    accepted_rows = [r for r in rows if r["status"] == "accepted"]
    glitch_rows = [r for r in rows if r["mode"] == "direct_glitch" and r["status"] == "accepted"]
    overall = {
        "total": len(rows),
        "accepted": len(accepted_rows),
        "rejected": len(rows) - len(accepted_rows),
        "rejection_rate": round((len(rows) - len(accepted_rows)) / max(len(rows), 1), 4),
        "classification_accuracy": round(
            sum(bool(r.get("classification_correct")) for r in accepted_rows)
            / max(len(accepted_rows), 1),
            4,
        ),
        "false_high_confidence_rate": round(
            sum(bool(r.get("false_high_confidence")) for r in rows) / max(len(rows), 1),
            4,
        ),
        "false_high_confidence_count": sum(
            bool(r.get("false_high_confidence")) for r in rows
        ),
        "false_auto_usable_total": sum(false_auto_total.values()),
        "auto_usable_total": sum(auto_total.values()),
        "false_auto_usable_rate": round(
            sum(false_auto_total.values()) / max(sum(auto_total.values()), 1), 5
        ),
        "false_auto_usable_by_metric": dict(false_auto_total),
        "automatic_usable_by_metric": dict(auto_total),
        "mean_coverage": round(
            float(np.mean([r.get("coverage", 0.0) for r in accepted_rows]))
            if accepted_rows
            else 0.0,
            4,
        ),
        "mean_auto_coverage": round(
            float(np.mean([r.get("auto_coverage", 0.0) for r in accepted_rows]))
            if accepted_rows
            else 0.0,
            4,
        ),
        "runtime_ms": {
            "mean": round(float(np.mean([r["runtime_ms"] for r in rows])), 2)
            if rows
            else None,
            "median": round(float(np.median([r["runtime_ms"] for r in rows])), 2)
            if rows
            else None,
            "p95": round(float(np.percentile([r["runtime_ms"] for r in rows], 95)), 2)
            if rows
            else None,
            "max": round(float(np.max([r["runtime_ms"] for r in rows])), 2)
            if rows
            else None,
        },
        "glitch_scenarios": len(glitch_rows),
        "glitch_detection_accuracy": round(
            sum(bool(r.get("glitch_detection_correct")) for r in glitch_rows)
            / max(len(glitch_rows), 1),
            4,
        )
        if glitch_rows
        else None,
        "glitch_robust_vpp_mae": round(
            float(
                np.mean(
                    [
                        r.get("robust_vpp_error")
                        for r in glitch_rows
                        if r.get("robust_vpp_error") is not None
                        and math.isfinite(r.get("robust_vpp_error"))
                    ]
                )
            ),
            5,
        )
        if glitch_rows
        else None,
    }
    overall_metrics_summary = {
        metric: {
            "n": len(values),
            "mae": round(float(np.mean(values)), 5),
            "rmse": round(float(np.sqrt(np.mean(np.square(values)))), 5),
            "p95": round(float(np.percentile(values, 95)), 5),
            "max": round(float(np.max(values)), 5),
        }
        for metric, values in sorted(overall_metrics.items())
    }
    failures = [
        {
            "name": r["name"],
            "mode": r["mode"],
            "predicted_type": r.get("predicted_type"),
            "classification_correct": r.get("classification_correct"),
            "type_confidence": r.get("type_confidence"),
            "ambiguous": r.get("ambiguous"),
            "false_high_confidence": r.get("false_high_confidence"),
            "false_auto_usable_metrics": r.get("false_auto_usable_metrics"),
            "error": r.get("error"),
        }
        for r in rows
        if r["status"] == "rejected"
        or (not r.get("classification_correct", True) and r.get("false_high_confidence"))
        or r.get("false_auto_usable_metrics")
    ]
    return {
        "overall": overall,
        "overall_measurement_errors": overall_metrics_summary,
        "per_class": class_stats,
        "confusion_matrix": {
            truth: dict(counter) for truth, counter in confusion.items()
        },
        "failures": failures[:80],
        "failure_count": len(failures),
    }


def _print_summary(summary):
    overall = summary["overall"]
    print(
        f"scenarios={overall['total']} accepted={overall['accepted']} "
        f"rejected={overall['rejected']} reject_rate={overall['rejection_rate']:.3f} "
        f"cls_acc={overall['classification_accuracy']:.3f} "
        f"falseHi={overall['false_high_confidence_rate']:.3f} "
        f"falseAuto={overall['false_auto_usable_rate']:.4f} "
        f"coverage={overall['mean_coverage']:.3f} autoCov={overall['mean_auto_coverage']:.3f} "
        f"runtime_ms(med/p95)={overall['runtime_ms']['median']}/{overall['runtime_ms']['p95']}"
    )
    print(
        f"glitch detection={overall['glitch_detection_accuracy']} "
        f"robust_vpp_MAE={overall['glitch_robust_vpp_mae']} "
        f"failures={summary['failure_count']}"
    )
    print(f"{'class':<30} {'n':>3} {'rej':>5} {'clsAcc':>7} {'auto':>6} {'falseHi':>7} {'cov':>5} {'ms>':>6}")
    for kind, item in summary["per_class"].items():
        p95 = item["runtime_ms"]["p95"]
        p95_text = "-" if p95 is None else f"{p95:>6.1f}"
        print(
            f"{kind:<30} {item['n']:>3} {item['rejection_rate']:>5.2f} "
            f"{item['classification_accuracy']:>7.3f} {item['auto_eligible_rate']:>6.2f} "
            f"{item['false_high_confidence_rate']:>7.3f} {item['mean_coverage']:>5.2f} "
            f"{p95_text}"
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
        row = evaluate_scenario(scenario)
        # Attach reliability for false auto-usable audit columns.
        if row["status"] == "accepted":
            # Re-evaluation would be expensive; collect reliability structurally.
            # The result itself is recomputed only for audit metadata below.
            pass
        rows.append(row)
        if len(rows) % 100 == 0:
            print(f"processed {len(rows)}/{len(scenarios)}", file=sys.stderr)
    summary = summarize(rows)
    _print_summary(summary)
    output = {
        "overall": summary["overall"],
        "overall_measurement_errors": summary["overall_measurement_errors"],
        "per_class": summary["per_class"],
        "confusion_matrix": summary["confusion_matrix"],
        "failures": summary["failures"],
        "failure_count": summary["failure_count"],
        "rows": rows,
    }
    if args.json_path:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        args.json_path.write_text(json.dumps(output, indent=2), encoding="utf8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

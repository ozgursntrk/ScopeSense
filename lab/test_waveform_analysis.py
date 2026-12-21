"""Unit tests for waveform recognition and Phase 2 scope measurements."""

import math

import numpy as np
from django.test import SimpleTestCase

from tools.advanced_scope_bench import render_png

from .waveform_analysis import analyze_scope_image, analyze_waveform

TWO_PI = 2.0 * math.pi


def _grid(freq=1000.0, duration=0.005, count=1001):
    t = np.linspace(0.0, duration, count)
    return t, TWO_PI * freq * t


class WaveformAnalysisTests(SimpleTestCase):
    def test_clean_waveform_types_are_recognized_and_measured(self):
        t, u = _grid()
        f = 1000.0
        cases = [
            (
                "sine",
                np.sin(u + 0.3),
                0.0,
                1.2,
                {
                    "vpp": 2.4,
                    "rms": 1.2 / math.sqrt(2.0),
                    "dc_offset": 0.0,
                    "duty_cycle": 0.5,
                    "rise_time": math.asin(0.8) / (math.pi * f),
                    "fall_time": math.asin(0.8) / (math.pi * f),
                    "crest_factor": math.sqrt(2.0),
                },
            ),
            (
                "triangle",
                (2.0 / math.pi) * np.arcsin(np.sin(u + 0.2)),
                0.25,
                1.0,
                {
                    "vpp": 2.0,
                    "rms": math.hypot(0.25, 1.0 / math.sqrt(3.0)),
                    "dc_offset": 0.25,
                    "duty_cycle": 0.5,
                    "rise_time": 0.4 / f,
                    "fall_time": 0.4 / f,
                    "crest_factor": math.sqrt(3.0),
                },
            ),
            (
                "square",
                np.where(np.mod(u / TWO_PI, 1.0) < 0.5, 1.0, -1.0),
                -0.4,
                1.5,
                {
                    "vpp": 3.0,
                    "rms": math.hypot(-0.4, 1.5),
                    "dc_offset": -0.4,
                    "duty_cycle": 0.5,
                    "rise_time": None,
                    "fall_time": None,
                    "crest_factor": 1.0,
                },
            ),
            (
                "pwm",
                np.where(np.mod(u / TWO_PI, 1.0) < 0.3, 1.0, -1.0),
                0.1,
                1.2,
                {
                    "vpp": 2.4,
                    "rms": math.sqrt(
                        (0.1 + 1.2 * (2 * 0.3 - 1)) ** 2
                        + (1.2 * 2 * math.sqrt(0.3 * 0.7)) ** 2
                    ),
                    "dc_offset": 0.1 + 1.2 * (2 * 0.3 - 1),
                    "duty_cycle": 0.3,
                    "rise_time": None,
                    "fall_time": None,
                },
            ),
            (
                "sawtooth",
                2.0 * np.mod(u / TWO_PI, 1.0) - 1.0,
                0.0,
                1.1,
                {
                    "vpp": 2.2,
                    "rms": 1.1 / math.sqrt(3.0),
                    "dc_offset": 0.0,
                    "duty_cycle": 0.5,
                    "rise_time": 0.8 / f,
                    "fall_time": None,
                },
            ),
            (
                "half_wave_rectified",
                np.maximum(np.sin(u + 0.1), 0.0),
                0.3,
                1.0,
                {
                    "vpp": 1.0,
                    "rms": math.sqrt(
                        (0.3 + 1.0 / math.pi) ** 2 + (0.25 - 1.0 / math.pi**2)
                    ),
                    "dc_offset": 0.3 + 1.0 / math.pi,
                    "duty_cycle": 1.0 / 3.0,
                    "rise_time": (math.asin(0.9) - math.asin(0.1)) / (TWO_PI * f),
                    "fall_time": (math.asin(0.9) - math.asin(0.1)) / (TWO_PI * f),
                },
            ),
            (
                "full_wave_rectified",
                np.abs(np.sin(u / 2.0 + 0.1)),
                0.2,
                1.0,
                {
                    "vpp": 1.0,
                    "rms": math.sqrt((0.2 + 2.0 / math.pi) ** 2 + (0.5 - (2.0 / math.pi) ** 2)),
                    "dc_offset": 0.2 + 2.0 / math.pi,
                    "duty_cycle": 2.0 / 3.0,
                    "rise_time": (math.asin(0.9) - math.asin(0.1)) / (math.pi * f),
                    "fall_time": (math.asin(0.9) - math.asin(0.1)) / (math.pi * f),
                },
            ),
        ]
        for kind, shape, offset, amp, expected in cases:
            with self.subTest(kind=kind):
                y = offset + amp * shape
                result = analyze_waveform(t, y, known_zero=True)
                self.assertEqual(result["type"], kind)
                self.assertFalse(result["ambiguous"])
                self.assertGreater(result["type_confidence"], 0.85)
                self.assertAlmostEqual(result["frequency"], f, delta=3.0)
                self.assertAlmostEqual(result["period"], 1.0 / f, delta=3e-6)
                self.assertAlmostEqual(result["vpp"], expected["vpp"], delta=expected["vpp"] * 0.03)
                self.assertAlmostEqual(
                    result["rms"], expected["rms"], delta=max(0.03, expected["rms"] * 0.03)
                )
                self.assertAlmostEqual(result["dc_offset"], expected["dc_offset"], delta=0.03)
                if expected["duty_cycle"] is not None:
                    self.assertAlmostEqual(
                        result["duty_cycle"], expected["duty_cycle"], delta=0.025
                    )
                if expected.get("rise_time") is None:
                    self.assertIsNone(result["rise_time"])
                    self.assertIsNone(result["fall_time"])
                    self.assertFalse(result["reliability"]["rise_time"]["auto_usable"])
                    self.assertTrue(
                        result["reliability"]["rise_time"]["resolution_limited"]
                    )
                else:
                    self.assertAlmostEqual(
                        result["rise_time"], expected["rise_time"], delta=expected["rise_time"] * 0.08
                    )
                    self.assertTrue(result["reliability"]["rise_time"]["reliable"])
                if "fall_time" in expected:
                    if expected["fall_time"] is None:
                        self.assertIsNone(result["fall_time"])
                    else:
                        self.assertAlmostEqual(
                            result["fall_time"],
                            expected["fall_time"],
                            delta=expected["fall_time"] * 0.08,
                        )
                if "crest_factor" in expected:
                    self.assertAlmostEqual(
                        result["crest_factor"], expected["crest_factor"], delta=0.12
                    )
                self.assertTrue(result["auto_evaluation_eligible"])
                self.assertEqual(result["auto_evaluation_blockers"], [])
        # Rectangular waveforms cannot resolve high harmonics from this sampled trace.
        for kind in ("square", "pwm", "sawtooth"):
            shape = {
                "square": np.where(np.mod(u / TWO_PI, 1.0) < 0.5, 1.0, -1.0),
                "pwm": np.where(np.mod(u / TWO_PI, 1.0) < 0.3, 1.0, -1.0),
                "sawtooth": 2.0 * np.mod(u / TWO_PI, 1.0) - 1.0,
            }[kind]
            result = analyze_waveform(t, shape, known_zero=True)
            thd = result["reliability"]["thd_percent"]
            self.assertTrue(thd["band_limited"])
            self.assertTrue(thd["resolution_limited"])
            self.assertFalse(thd["auto_usable"])
            self.assertIsNotNone(result["thd_percent"])

    def test_clipped_sine_marks_source_amplitude_unreliable_but_keeps_frequency(self):
        t, u = _grid()
        amp = 1.2
        clip = 0.6
        y = np.clip(amp * np.sin(u + 0.2), -amp * clip, amp * clip)
        result = analyze_waveform(t, y, known_zero=True)
        self.assertEqual(result["type"], "clipped_sine")
        self.assertEqual(result["clipping"]["kind"], "signal_flat_top")
        self.assertAlmostEqual(result["frequency"], 1000.0, delta=3.0)
        self.assertAlmostEqual(result["vpp"], 2.0 * amp * clip, delta=0.05)
        self.assertTrue(result["reliability"]["frequency"]["reliable"])
        self.assertFalse(result["reliability"]["vpp"]["reliable"])
        self.assertFalse(result["reliability"]["vpp"]["auto_usable"])
        self.assertIn("clipped", result["reliability"]["vpp"]["reason"])
        self.assertFalse(result["auto_evaluation_eligible"])
        self.assertIn("clipping_limits_source_measurement", result["auto_evaluation_blockers"])

        overflow = analyze_waveform(
            t, y, known_zero=True, meta={"screen_clipped": True}
        )
        self.assertEqual(overflow["clipping"]["kind"], "screen_overflow")
        self.assertIsNotNone(overflow["reliability"]["frequency"].get("auto_usable"))
        self.assertFalse(overflow["reliability"]["vpp"]["reliable"])
        self.assertFalse(overflow["auto_evaluation_eligible"])

    def test_dc_requires_ground_reference_and_noisy_dc_is_not_auto_usable(self):
        t, _ = _grid(duration=0.002)
        y = np.full_like(t, 0.75)
        result = analyze_waveform(t, y, known_zero=True)
        self.assertEqual(result["type"], "dc")
        self.assertIsNone(result["frequency"])
        self.assertIsNone(result["period"])
        self.assertAlmostEqual(result["vpp"], 0.0, delta=1e-9)
        self.assertAlmostEqual(result["rms"], 0.75, delta=1e-9)
        self.assertAlmostEqual(result["dc_offset"], 0.75, delta=1e-9)
        self.assertTrue(result["auto_evaluation_eligible"])
        self.assertTrue(result["reliability"]["dc_offset"]["reliable"])

        unknown_ground = analyze_waveform(t, y, known_zero=False)
        self.assertIsNone(unknown_ground["dc_offset"])
        self.assertIsNone(unknown_ground["rms"])
        self.assertEqual(
            unknown_ground["reliability"]["dc_offset"]["reason"], "ground_reference_required"
        )
        self.assertFalse(unknown_ground["auto_evaluation_eligible"])

        rng = np.random.default_rng(4)
        noisy_dc = y + rng.normal(0.0, 0.08, len(y))
        noisy = analyze_waveform(t, noisy_dc, known_zero=True)
        self.assertIn(noisy["type"], ("dc", "noisy_unknown"))
        self.assertFalse(noisy["auto_evaluation_eligible"])
        if noisy["type"] == "dc":
            self.assertFalse(noisy["reliability"]["vpp"]["auto_usable"])

    def test_noisy_unknown_and_ambiguous_mixture_report_uncertainty(self):
        t, u = _grid()
        rng = np.random.default_rng(11)
        random_noise = 0.6 + rng.normal(0.0, 1.0, len(t))
        unknown = analyze_waveform(t, random_noise, known_zero=True)
        self.assertEqual(unknown["type"], "noisy_unknown")
        self.assertTrue(unknown["ambiguous"])
        self.assertFalse(unknown["auto_evaluation_eligible"])
        self.assertLess(unknown["type_confidence"], 0.5)
        self.assertIsNone(unknown["frequency"])
        self.assertFalse(unknown["reliability"]["frequency"]["reliable"])
        self.assertTrue(unknown["auto_evaluation_blockers"])

        triangle = (2.0 / math.pi) * np.arcsin(np.sin(u + 0.2))
        mixture = 0.5 * np.sin(u + 0.2) + 0.5 * triangle
        ambiguous = analyze_waveform(t, mixture, known_zero=True)
        self.assertTrue(ambiguous["ambiguous"])
        self.assertFalse(ambiguous["auto_evaluation_eligible"])
        self.assertLessEqual(ambiguous["type_confidence"], 0.64)
        alternative_types = {item["type"] for item in ambiguous["alternatives"]}
        self.assertTrue({"sine", "triangle"} & alternative_types)
        self.assertIn("ambiguous_classification", ambiguous["auto_evaluation_blockers"])

    def test_resolution_limited_scope_images_and_dc_frame(self):
        dc_raw = render_png(
            [
                {
                    "kind": "dc",
                    "color": "yellow",
                    "amp": 0.0,
                    "offset": 0.6,
                    "vdiv": 1.0,
                }
            ],
            width=640,
            height=512,
            sdiv=0.0005,
            seed=5,
        )
        dc = analyze_scope_image(
            dc_raw,
            {"channel": "yellow", "vdiv": 1.0, "sdiv": 0.0005, "zero": 50},
        )
        self.assertEqual(dc["type"], "dc")
        self.assertAlmostEqual(dc["dc_offset"], 0.6, delta=0.08)
        self.assertIsInstance(dc["auto_evaluation_eligible"], bool)

        pwm_raw = render_png(
            [
                {
                    "kind": "pwm",
                    "color": "cyan",
                    "amp": 1.0,
                    "offset": 0.0,
                    "vdiv": 1.0,
                    "phase": 0.2,
                    "duty": 0.35,
                }
            ],
            width=801,
            height=641,
            freq=1000.0,
            sdiv=0.0005,
            seed=6,
        )
        pwm = analyze_scope_image(
            pwm_raw,
            {"channel": "cyan", "vdiv": 1.0, "sdiv": 0.0005, "zero": 50},
        )
        self.assertEqual(pwm["type"], "pwm")
        self.assertAlmostEqual(pwm["frequency"], 1000.0, delta=20.0)
        self.assertAlmostEqual(pwm["duty_cycle"], 0.35, delta=0.03)
        self.assertAlmostEqual(pwm["vpp"], 2.0, delta=0.12)
        self.assertIsNone(pwm["rise_time"])
        self.assertIsNone(pwm["fall_time"])
        self.assertFalse(pwm["reliability"]["rise_time"]["reliable"])
        self.assertFalse(pwm["reliability"]["thd_percent"]["auto_usable"])
        self.assertIsNotNone(pwm["resolution"]["sample_rate_note"])

    def test_phase3_impulse_example_and_multi_tone_example(self):
        t = np.arange(1600) / 16000.0
        glitch = np.sin(2.0 * np.pi * 100.0 * t)
        glitch[400] = 4.0
        impulse = analyze_waveform(t, glitch, known_zero=True)
        self.assertEqual(impulse["type"], "sine")
        self.assertAlmostEqual(impulse["vpp"], 5.0, delta=0.05)
        self.assertAlmostEqual(impulse["raw_vpp"], 5.0, delta=0.05)
        self.assertTrue(impulse["impulse_detected"])
        self.assertEqual(impulse["transient_evidence"]["support_samples"], 1)
        self.assertEqual(impulse["artifact_vs_physical"], "ambiguous")
        self.assertLess(impulse["robust_vpp"], 2.3)
        self.assertGreater(impulse["robust_vpp"], 1.7)
        self.assertFalse(impulse["auto_evaluation_eligible"])
        self.assertTrue(impulse["reliability"]["frequency"]["reliable"])
        self.assertFalse(impulse["reliability"]["vpp"]["auto_usable"])

        multi = analyze_waveform(
            t,
            np.sin(2.0 * np.pi * 100.0 * t)
            + 0.15 * np.sin(2.0 * np.pi * 310.0 * t),
            known_zero=True,
        )
        self.assertEqual(multi["type"], "multi_tone")
        self.assertEqual(multi["dominant_waveform"], "sine")
        self.assertAlmostEqual(multi["frequency"], 100.0, delta=1.0)
        self.assertAlmostEqual(multi["non_harmonic_amplitude_ratio"], 0.15, delta=0.02)
        self.assertAlmostEqual(multi["thd_plus_n_percent"], 15.0, delta=2.0)
        self.assertLess(multi["spectral_purity"], 0.92)
        self.assertFalse(multi["auto_evaluation_eligible"])
        self.assertIn("multi_tone_spectral_impurity", multi["auto_evaluation_blockers"])
        self.assertFalse(multi["reliability"]["frequency"]["auto_usable"])

    def test_phase3_per_measurement_auto_policy_paths(self):
        t = np.arange(160) / 8000.0
        aliased = analyze_waveform(
            t, np.sin(2.0 * np.pi * 3360.0 * t), known_zero=True
        )
        self.assertTrue(aliased["aliasing_risk"])
        self.assertFalse(aliased["auto_evaluation_eligible"])
        self.assertFalse(aliased["reliability"]["frequency"]["auto_usable"])

        clipped_t = np.arange(1001) / 200000.0
        clipped_u = TWO_PI * 1000.0 * clipped_t
        clipped = analyze_waveform(
            clipped_t,
            np.clip(1.2 * np.sin(clipped_u + 0.2), -0.72, 0.72),
            known_zero=True,
        )
        self.assertEqual(clipped["type"], "clipped_sine")
        self.assertTrue(clipped["reliability"]["frequency"]["auto_usable"])
        self.assertFalse(clipped["reliability"]["vpp"]["auto_usable"])
        self.assertFalse(clipped["auto_evaluation_eligible"])
        self.assertIn(
            "clipping_limits_source_measurement",
            clipped["auto_evaluation_blockers"],
        )
        self.assertIn("auto_evaluation_policy", clipped)
        self.assertIn("per_measurement", clipped["auto_evaluation_policy"])

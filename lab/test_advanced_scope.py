"""Phase 3 tests: advanced waveform families, measurements and benchmark integrity."""

import math

import numpy as np
from django.test import SimpleTestCase

from tools.scope_adversarial_bench import (
    _render_image,
    build_scenarios,
    evaluate_scenario,
    make_direct_signal,
    reference,
)

from .spectral_analysis import dominant_peaks, harmonic_spectrum
from .transient_analysis import (
    analytic_features,
    burst_features,
    detect_impulses,
    fit_damped,
    fit_exponential,
    fit_residual_tone,
    pulse_train_analysis,
    trend_monotonic_fraction,
)
from .waveform_analysis import (
    EXTENDED_WAVEFORM_TYPES,
    WAVEFORM_TYPES,
    _template,
    analyze_scope_image,
    analyze_waveform,
)

TWO_PI = 2.0 * math.pi


def _grid(count=1600, fs=16000.0):
    t = np.arange(count, dtype=float) / fs
    return t, TWO_PI * t


class AdvancedTransientTests(SimpleTestCase):
    def test_impulse_preserves_raw_vpp_and_blocks_auto_evaluation(self):
        t, base = _grid()
        y = np.sin(100.0 * base)
        y[400] = 4.0
        result = analyze_waveform(t, y, known_zero=True)
        self.assertEqual(result["type"], "sine")
        self.assertAlmostEqual(result["vpp"], 5.0, delta=0.05)
        self.assertAlmostEqual(result["raw_vpp"], 5.0, delta=0.05)
        self.assertTrue(result["impulse_detected"])
        self.assertTrue(result["transient_evidence"]["detected"])
        self.assertEqual(result["transient_evidence"]["support_samples"], 1)
        self.assertEqual(result["artifact_vs_physical"], "ambiguous")
        self.assertLess(result["robust_vpp"], 2.3)
        self.assertGreater(result["robust_vpp"], 1.7)
        self.assertTrue(result["ambiguous"])
        self.assertFalse(result["auto_evaluation_eligible"])
        self.assertIn(
            "impulse_or_transient_ambiguous", result["auto_evaluation_blockers"]
        )
        self.assertTrue(result["reliability"]["frequency"]["reliable"])
        self.assertFalse(result["reliability"]["vpp"]["auto_usable"])
        self.assertFalse(result["reliability"]["vpp"]["reliable"])
        self.assertIn("impulse", result["reliability"]["vpp"]["reason"])

        # A one-sample physical pulse is not silently deleted: raw Vpp is kept
        # and the result must remain auto-ineligible and ambiguous.
        pulse = np.zeros(200)
        pulse[80] = 1.0
        pulse_result = analyze_waveform(
            np.arange(200) / 2000.0, pulse, known_zero=True
        )
        self.assertTrue(pulse_result["impulse_detected"])
        self.assertAlmostEqual(pulse_result["vpp"], 1.0, delta=1e-9)
        self.assertAlmostEqual(pulse_result["raw_vpp"], 1.0, delta=1e-9)
        self.assertEqual(pulse_result["artifact_vs_physical"], "ambiguous")
        self.assertFalse(pulse_result["auto_evaluation_eligible"])

    def test_multi_tone_keeps_dominant_shape_separate_from_spectral_purity(self):
        t, base = _grid()
        y = np.sin(100.0 * base) + 0.15 * np.sin(310.0 * base)
        result = analyze_waveform(t, y, known_zero=True)
        self.assertEqual(result["type"], "multi_tone")
        self.assertEqual(result["dominant_waveform"], "sine")
        self.assertAlmostEqual(result["frequency"], 100.0, delta=1.0)
        self.assertAlmostEqual(result["dominant_frequency"], 100.0, delta=1.0)
        self.assertGreater(result["non_harmonic_amplitude_ratio"], 0.10)
        self.assertLess(result["non_harmonic_amplitude_ratio"], 0.20)
        self.assertTrue(result["non_harmonic_components"])
        self.assertAlmostEqual(
            result["non_harmonic_components"][0]["frequency"], 310.0, delta=4.0
        )
        self.assertGreater(result["thd_plus_n_percent"], 10.0)
        self.assertLess(result["thd_plus_n_percent"], 20.0)
        self.assertGreater(result["spectral_purity"], 0.75)
        self.assertLess(result["spectral_purity"], 0.92)
        self.assertFalse(result["auto_evaluation_eligible"])
        self.assertIn(
            "multi_tone_spectral_impurity", result["auto_evaluation_blockers"]
        )
        self.assertTrue(result["reliability"]["frequency"]["reliable"])
        self.assertFalse(result["reliability"]["frequency"]["auto_usable"])
        self.assertEqual(
            result["reliability"]["frequency"]["reason"],
            "dominant_spectral_peak_only_multi_tone",
        )
        self.assertFalse(result["reliability"]["thd_plus_n_percent"]["auto_usable"])
        self.assertFalse(result["reliability"]["spectral_purity"]["auto_usable"])

    def test_residual_tone_and_spectral_helpers(self):
        t, base = _grid()
        y = np.sin(100.0 * base) + 0.2 * np.sin(270.0 * base + 0.4)
        residual = fit_residual_tone(t, y, 100.0)
        self.assertIsNotNone(residual)
        self.assertFalse(residual["is_harmonic"])
        self.assertAlmostEqual(residual["fundamental_frequency"], 100.0, delta=1.0)
        self.assertAlmostEqual(residual["extra_frequency"], 270.0, delta=3.0)
        self.assertAlmostEqual(residual["amplitude_ratio"], 0.2, delta=0.03)
        self.assertGreater(residual["residual_reduction_fraction"], 0.8)
        peaks = dominant_peaks(t, y)
        self.assertGreaterEqual(len(peaks), 2)
        spectrum = harmonic_spectrum(t, y, 100.0)
        self.assertTrue(spectrum["non_harmonic_components"])
        self.assertAlmostEqual(spectrum["fundamental_rms_fraction"], 1.0, delta=0.08)


class AdvancedWaveformClassificationTests(SimpleTestCase):
    def test_modulated_swept_and_gated_waveforms(self):
        t, base = _grid()
        cases = {}
        cases["amplitude_modulation"] = (
            (1.0 + 0.5 * np.sin(2.0 * np.pi * 20.0 * t))
            * np.sin(2.0 * np.pi * 500.0 * t),
            {
                "frequency": 500.0,
                "modulation_frequency": 20.0,
                "modulation_depth": 0.5,
            },
        )
        cases["frequency_modulation"] = (
            np.sin(
                2.0 * np.pi * 500.0 * t
                + (80.0 / 20.0) * np.sin(2.0 * np.pi * 20.0 * t)
            ),
            {
                "frequency": 500.0,
                "modulation_frequency": 20.0,
                "frequency_deviation": 80.0,
                "frequency_range": 160.0,
            },
        )
        cases["chirp"] = (
            np.sin(2.0 * np.pi * (200.0 * t + 0.5 * 6000.0 * t * t)),
            {"frequency_drift": 6000.0},
        )
        active = (t >= 0.03) & (t <= 0.07)
        cases["burst"] = (
            np.sin(2.0 * np.pi * 500.0 * t) * active,
            {"frequency": 500.0, "pulse_width": 0.04},
        )
        damped = np.exp(-15.0 * t) * np.sin(2.0 * np.pi * 400.0 * t)
        cases["damped_oscillation"] = (
            damped,
            {
                "damping_coefficient": 15.0,
                "ringing_frequency": 400.0,
                "frequency": 400.0,
            },
        )
        for kind, (waveform, expected) in cases.items():
            with self.subTest(kind=kind):
                result = analyze_waveform(t, waveform, known_zero=True)
                self.assertEqual(result["type"], kind)
                for key, value in expected.items():
                    tolerance = 0.15 * abs(value)
                    if key in ("pulse_width", "modulation_depth"):
                        tolerance = 0.01
                    self.assertAlmostEqual(result[key], value, delta=tolerance)
                self.assertFalse(result["auto_evaluation_eligible"])
                if kind == "damped_oscillation":
                    self.assertIsNone(result["settling_time"])
                if kind == "chirp":
                    self.assertGreater(result["frequency_range"], 450.0)

        fit = fit_damped(t, damped, 400.0)
        self.assertTrue(fit["applicable"])
        self.assertAlmostEqual(fit["damping_coefficient"], 15.0, delta=0.8)
        self.assertAlmostEqual(fit["ringing_frequency"], 400.0, delta=4.0)
        self.assertLess(fit["waveform_r2"], 1.0)
        self.assertGreater(fit["waveform_r2"], 0.95)

        burst = burst_features(
            t, np.sin(2.0 * np.pi * 500.0 * t) * active, 500.0
        )
        self.assertTrue(burst["applicable"])
        self.assertAlmostEqual(burst["burst_width"], 0.04, delta=0.006)
        self.assertGreater(burst["quiet_fraction"], 0.2)
        self.assertGreater(burst["active_cv"], 0.0)
        self.assertLessEqual(burst["active_cv"], 0.35)

    def test_shape_and_transient_families_and_advanced_measurements(self):
        t, base = _grid()
        u = base
        cases = [
            (
                "narrow_duty_pwm",
                np.where(np.mod(150.0 * t, 1.0) < 0.05, 1.0, -1.0),
                {
                    "frequency": 150.0,
                    "duty_cycle": 0.05,
                    "pulse_width": 1.0 / 3000.0,
                },
            ),
            (
                "asymmetric_triangle",
                _template("asymmetric_triangle", 200.0 * u, 0.25),
                {"frequency": 200.0, "triangle_rise_fraction": 0.25},
            ),
            (
                "slew_rate_limited",
                _template("square_soft", 200.0 * u, 0.2),
                {
                    "frequency": 200.0,
                    "slew_rate": 2000.0,
                    "rise_time": 0.0008,
                    "fall_time": 0.0008,
                    "vpp": 2.0,
                },
            ),
            (
                "sine_with_harmonic_distortion",
                np.sin(100.0 * u)
                + 0.12 * np.sin(300.0 * u + 0.4)
                + 0.05 * np.sin(500.0 * u + 0.2),
                {"frequency": 100.0, "thd_percent": 13.0},
            ),
            (
                "crossover_distortion",
                np.sign(np.sin(100.0 * u))
                * np.maximum(np.abs(np.sin(100.0 * u)) - 0.2, 0.0),
                {"frequency": 100.0, "vpp": 1.6},
            ),
            (
                "switching_ripple",
                2.0 + 0.15 * _template("triangle", 400.0 * u),
                {
                    "frequency": 400.0,
                    "ripple_rms": 0.15 / math.sqrt(3.0),
                    "ripple_vpp": 0.3,
                },
            ),
            (
                "dc_with_ripple",
                2.0 + 0.15 * np.sin(300.0 * u),
                {
                    "frequency": 300.0,
                    "ripple_rms": 0.15 / math.sqrt(2.0),
                    "ripple_vpp": 0.3,
                },
            ),
            (
                "exponential_rc",
                2.0 * (1.0 - np.exp(-t / 0.02)),
                {
                    "rc_time_constant": 0.02,
                    "settling_time": math.log(50.0) * 0.02,
                },
            ),
            (
                "non_periodic_transient",
                np.where((t >= 0.04) & (t <= 0.052), 1.0, 0.0),
                {"pulse_width": 0.012},
            ),
        ]
        for kind, waveform, expected in cases:
            with self.subTest(kind=kind):
                result = analyze_waveform(t, waveform, known_zero=True)
                self.assertEqual(result["type"], kind)
                for key, value in expected.items():
                    tolerance = max(0.02, 0.10 * abs(value))
                    if key == "pulse_width" and result["type"] == "narrow_duty_pwm":
                        tolerance = 0.00015
                    self.assertAlmostEqual(result[key], value, delta=tolerance)
                if kind in (
                    "narrow_duty_pwm",
                    "sine_with_harmonic_distortion",
                    "crossover_distortion",
                    "exponential_rc",
                    "non_periodic_transient",
                ):
                    self.assertFalse(result["auto_evaluation_eligible"])
                if kind == "narrow_duty_pwm":
                    self.assertGreater(result["thd_percent"], 200.0)
                    pulse = pulse_train_analysis(t, waveform)
                    self.assertTrue(pulse["narrow"])
                if kind == "exponential_rc":
                    self.assertIsNone(result["frequency"])
                    self.assertTrue(
                        result["reliability"]["rc_time_constant"]["reliable"]
                    )
                    self.assertTrue(
                        result["reliability"]["rc_time_constant"]["auto_usable"]
                    )
                    fit = fit_exponential(t, waveform)
                    self.assertTrue(fit["applicable"])
                    self.assertAlmostEqual(fit["tau"], 0.02, delta=0.002)
                self.assertIn("dominant_peaks", result)
                self.assertIn("harmonic_amplitudes", result)
                self.assertIn("auto_evaluation_policy", result)
                self.assertIn("per_measurement", result["auto_evaluation_policy"])
                if kind != "exponential_rc":
                    self.assertGreater(len(result["harmonic_amplitudes"]), 0)
                    self.assertGreater(len(result["dominant_peaks"]), 0)

    def test_policy_alias_sampling_and_per_measurement_auto_reliability(self):
        self.assertEqual(len(WAVEFORM_TYPES), 10)
        self.assertEqual(len(EXTENDED_WAVEFORM_TYPES), 25)
        self.assertTrue(set(WAVEFORM_TYPES).issubset(set(EXTENDED_WAVEFORM_TYPES)))

        t = np.arange(160) / 8000.0
        aliased = analyze_waveform(
            t, np.sin(2.0 * np.pi * 3360.0 * t), known_zero=True
        )
        self.assertTrue(aliased["aliasing_risk"])
        self.assertTrue(aliased["ambiguous"])
        self.assertFalse(aliased["auto_evaluation_eligible"])
        self.assertFalse(aliased["reliability"]["frequency"]["auto_usable"])
        self.assertFalse(aliased["reliability"]["period"]["auto_usable"])

        low_rate_t = np.arange(64) / 4000.0
        undersampled = analyze_waveform(
            low_rate_t,
            np.sin(2.0 * np.pi * 1000.0 * low_rate_t),
            known_zero=True,
        )
        self.assertTrue(undersampled["insufficient_sampling"])
        self.assertFalse(undersampled["auto_evaluation_eligible"])
        self.assertFalse(undersampled["reliability"]["frequency"]["auto_usable"])

        # Per-measurement policy: clipping keeps frequency usable while blocking
        # amplitude and global auto-evaluation; transients keep carrier frequency
        # usable but block auto-evaluation globally.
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

    def test_analytic_helpers_extract_trends_and_crossings(self):
        t, base = _grid()
        rc = 2.0 * (1.0 - np.exp(-t / 0.02))
        self.assertGreater(trend_monotonic_fraction(rc), 0.9)
        self.assertLess(trend_monotonic_fraction(np.sin(100.0 * base)), 0.7)
        analytic = analytic_features(t, 2.0 + 0.2 * np.sin(100.0 * base))
        self.assertTrue(analytic["inst_freq_median"] is not None)
        self.assertAlmostEqual(analytic["inst_freq_median"], 100.0, delta=3.0)
        glitch = np.sin(100.0 * base) + np.where(
            np.arange(len(t)) == 400, 3.0, 0.0
        )
        detections = detect_impulses(t, glitch)
        self.assertTrue(detections["detected"])
        self.assertEqual(detections["support_samples"], 1)
        self.assertEqual(detections["indices"], [400])


class AdversarialBenchmarkTests(SimpleTestCase):
    def test_benchmark_has_deterministic_separate_splits_and_modes(self):
        scenarios = build_scenarios("all")
        self.assertGreaterEqual(len(scenarios), 1000)
        self.assertEqual(len(scenarios), 1100)
        dev = [s for s in scenarios if s["split"] == "dev"]
        validation = [s for s in scenarios if s["split"] == "validation"]
        self.assertEqual(len(dev), 550)
        self.assertEqual(len(validation), 550)
        self.assertEqual(len({s["name"] for s in scenarios}), len(scenarios))
        self.assertEqual(
            {s["kind"] for s in scenarios}, set(EXTENDED_WAVEFORM_TYPES)
        )
        modes = {s["params"]["mode"] for s in scenarios}
        self.assertIn("direct", modes)
        self.assertIn("direct_glitch", modes)
        self.assertIn("image", modes)
        self.assertEqual(
            {s["params"]["seed"] for s in dev}
            & {s["params"]["seed"] for s in validation},
            set(),
        )
        again = build_scenarios("all")
        self.assertEqual(
            [s["params"] for s in scenarios[:10]],
            [s["params"] for s in again[:10]],
        )

        # Analytic reference is computed from parameters, independent of analysis.
        sine_scenario = next(
            s
            for s in dev
            if s["kind"] == "sine" and s["params"]["mode"] == "direct"
        )
        ref = reference("sine", sine_scenario["params"])
        self.assertAlmostEqual(
            ref["frequency"], sine_scenario["params"]["freq"], delta=1e-9
        )
        self.assertAlmostEqual(
            ref["vpp"], 2.0 * sine_scenario["params"]["amp"], delta=0.02
        )
        self.assertGreater(ref["vpp"], 0.0)

        direct_row = evaluate_scenario(sine_scenario)
        self.assertEqual(direct_row["status"], "accepted")
        self.assertTrue(direct_row["classification_correct"])
        image_scenario = next(
            s
            for s in dev
            if s["kind"] == "sine" and s["params"]["mode"] == "image"
        )
        image_row = evaluate_scenario(image_scenario)
        self.assertEqual(image_row["status"], "accepted")
        self.assertTrue(image_row["classification_correct"])
        t, y = make_direct_signal(sine_scenario["params"])
        self.assertEqual(len(t), len(y))

        # Rendered scope image path is exercised and reports extraction metadata.
        raw, options = _render_image(image_scenario["params"])
        result = analyze_scope_image(raw, options)
        self.assertEqual(result["type"], "sine")
        self.assertIn("extraction", result)
        self.assertGreater(result["extraction"]["coverage"], 0.8)

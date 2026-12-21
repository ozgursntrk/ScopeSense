import math

import numpy as np
from django.test import SimpleTestCase

from . import bode_engineering
from . import experimental_bode as bode


def _wrap(angle):
    return (angle + 180.0) % 360.0 - 180.0


def _lp_h(f, fc):
    h = 1.0 / (1.0 + 1j * f / fc)
    return 20.0 * math.log10(abs(h)), math.degrees(math.atan2(h.imag, h.real))


def _hp_h(f, fc):
    s = 1j * f / fc
    h = s / (1.0 + s)
    return 20.0 * math.log10(abs(h)), math.degrees(math.atan2(h.imag, h.real))


def _bp_h(f, f0, q):
    x = f / f0
    h = (1j * x / q) / (1.0 - x * x + 1j * x / q)
    return 20.0 * math.log10(abs(h)), math.degrees(math.atan2(h.imag, h.real))


def _bs_h(f, f0, q):
    x = f / f0
    h = (1.0 - x * x) / (1.0 - x * x + 1j * x / q)
    return 20.0 * math.log10(max(abs(h), 1e-9)), math.degrees(math.atan2(h.imag, h.real))


def _points(frequencies, func, confidence=0.99):
    points = []
    for frequency in frequencies:
        gain, phase = func(float(frequency))
        points.append(
            {
                "frequency_hz": float(frequency),
                "gain_db": gain,
                "phase_deg": _wrap(phase),
                "confidence": confidence,
            }
        )
    return points


class BodeEngineeringTests(SimpleTestCase):
    def test_lowpass_engineering_features_and_uncertainty(self):
        fc = 1000.0
        frequencies = np.logspace(math.log10(fc / 30), math.log10(fc * 30), 31)
        result = bode.analyze_bode(_points(frequencies, lambda f: _lp_h(f, fc)))
        self.assertEqual(result["circuit_type"], "lowpass")
        self.assertAlmostEqual(result["cutoff_frequency_hz"], fc, delta=fc * 0.04)
        self.assertIsNotNone(result["gain_slope_db_per_decade"])
        self.assertAlmostEqual(
            result["gain_slope_db_per_octave"],
            result["gain_slope_db_per_decade"] * math.log10(2.0),
            places=9,
        )
        self.assertIsNotNone(result["filter_order_estimate"])
        self.assertAlmostEqual(result["filter_order_estimate"], 1.0, delta=0.35)
        self.assertEqual(result["filter_order"]["filter_order_rounded"], 1)
        self.assertIsNotNone(result["group_delay_s"])
        self.assertGreater(result["group_delay_s"], 0.0)
        self.assertIsNotNone(result["passband_ripple_db"])
        self.assertIsNotNone(result["stopband_attenuation_db"])
        self.assertIsNotNone(result["measurement_uncertainty"]["cutoff_uncertainty_hz"])
        self.assertIsNone(result["phase_margin_deg"])
        self.assertIsNone(result["gain_margin_db"])
        self.assertFalse(result["validated_loop_gain"])
        self.assertIn("validated loop-gain", result["loop_margins"]["reason"].lower())
        self.assertIsNone(result["resonant_frequency_hz"])
        self.assertNotEqual(result["circuit_type"], "bandpass")
        self.assertIsInstance(result["next_measurement_suggestions"], list)
        sparse_result = bode.analyze_bode(
            _points([160.0, 1000.0, 12000.0], lambda f: _lp_h(f, fc)),
            circuit_type="lowpass",
        )
        self.assertTrue(sparse_result["next_measurement_suggestions"])
        for suggestion in sparse_result["next_measurement_suggestions"]:
            self.assertGreater(suggestion["frequency_hz"], 0)
            self.assertEqual(suggestion["basis"], "experimental_data")

    def test_highpass_slope_and_order(self):
        fc = 1000.0
        frequencies = np.logspace(math.log10(fc / 30), math.log10(fc * 30), 33)
        result = bode.analyze_bode(_points(frequencies, lambda f: _hp_h(f, fc)))
        self.assertEqual(result["circuit_type"], "highpass")
        self.assertAlmostEqual(result["rolloff_db_per_decade"], 20.0, delta=3.0)
        self.assertAlmostEqual(result["filter_order_estimate"], 1.0, delta=0.35)
        self.assertGreater(result["gain_slope_db_per_decade"], 0)
        self.assertGreater(result["low_frequency_rolloff_db_per_decade"], 0)
        self.assertIsNone(result["bandwidth_hz"])

    def test_bandpass_resonance_q_bandwidth_and_high_q(self):
        f0, q = 2000.0, 2.0
        frequencies = np.logspace(math.log10(f0 / 40), math.log10(f0 * 40), 81)
        result = bode.analyze_bode(_points(frequencies, lambda f: _bp_h(f, f0, q)))
        self.assertEqual(result["circuit_type"], "bandpass")
        self.assertAlmostEqual(result["resonant_frequency_hz"], f0, delta=f0 * 0.04)
        self.assertAlmostEqual(result["quality_factor_q"], q, delta=0.4)
        self.assertAlmostEqual(result["bandwidth_hz"], f0 / q, delta=(f0 / q) * 0.15)
        self.assertAlmostEqual(result["peak_gain_db"], 0.0, delta=0.2)
        self.assertIsNotNone(result["passband_ripple_db"])
        self.assertIsNotNone(result["stopband_attenuation_db"])
        self.assertIsNotNone(result["filter_order_estimate"])
        self.assertAlmostEqual(result["filter_order_estimate"], 2.0, delta=0.6)

        # High-Q resonant peak needs and receives dense measurements near f0.
        high_q = 20.0
        f0_high = 5000.0
        dense = np.geomspace(f0_high / 1.5, f0_high * 1.5, 241)
        high = bode.analyze_bode(_points(dense, lambda f: _bp_h(f, f0_high, high_q)))
        self.assertEqual(high["circuit_type"], "bandpass")
        self.assertAlmostEqual(high["resonant_frequency_hz"], f0_high, delta=f0_high * 0.01)
        self.assertAlmostEqual(high["quality_factor_q"], high_q, delta=3.0)

    def test_bandstop_detection_and_notch_features(self):
        f0, q = 1000.0, 2.0
        frequencies = np.logspace(1, 5, 61)
        result = bode.analyze_bode(_points(frequencies, lambda f: _bs_h(f, f0, q)), circuit_type="auto")
        self.assertEqual(result["circuit_type"], "bandstop")
        self.assertIsNotNone(result["notch_frequency_hz"])
        self.assertAlmostEqual(result["notch_frequency_hz"], f0, delta=f0 * 0.08)
        self.assertIsNotNone(result["lower_cutoff_hz"])
        self.assertIsNotNone(result["upper_cutoff_hz"])
        self.assertAlmostEqual(result["bandwidth_hz"], result["upper_cutoff_hz"] - result["lower_cutoff_hz"])
        self.assertIsNotNone(result["quality_factor_q"])
        self.assertAlmostEqual(result["quality_factor_q"], f0 / result["bandwidth_hz"], delta=0.2)
        self.assertIsNotNone(result["stopband_attenuation_db"])
        self.assertGreater(result["stopband_attenuation_db"], 0.0)
        self.assertIsNone(result["resonant_frequency_hz"])

    def test_group_delay_linear_phase_and_phase_unwrapping(self):
        delay = 250e-6
        frequencies = np.linspace(100.0, 5000.0, 16)
        points = []
        for frequency in frequencies:
            true_phase = -360.0 * frequency * delay
            points.append(
                {
                    "frequency_hz": float(frequency),
                    "gain_db": 0.0,
                    "phase_deg": _wrap(true_phase),
                    "confidence": 1.0,
                }
            )
        result = bode.analyze_bode(points, circuit_type="lowpass")
        unwrapped = np.array([point["phase_unwrapped_deg"] for point in result["points"]])
        expected = -360.0 * frequencies * delay
        self.assertTrue(np.allclose(unwrapped, expected, atol=1e-6))
        self.assertAlmostEqual(result["group_delay_s"], delay, delta=delay * 0.02)
        self.assertEqual(result["group_delay"]["available"], True)

    def test_gain_slope_db_per_decade_and_octave(self):
        frequencies = np.geomspace(10.0, 10000.0, 12)
        points = [
            {"frequency_hz": float(f), "gain_db": -30.0 * math.log10(f / 10.0) + 5.0, "phase_deg": 0.0}
            for f in frequencies
        ]
        result = bode.analyze_bode(points, circuit_type="lowpass")
        self.assertAlmostEqual(result["gain_slope_db_per_decade"], -30.0, places=6)
        self.assertAlmostEqual(
            result["gain_slope_db_per_octave"], -30.0 * math.log10(2.0), places=6
        )

    def test_anomaly_detection_excludes_outlier_and_suggests_recheck(self):
        fc = 1000.0
        frequencies = np.logspace(math.log10(fc / 30), math.log10(fc * 30), 25)
        points = _points(frequencies, lambda f: _lp_h(f, fc))
        outlier_frequency = float(frequencies[12])
        points[12]["gain_db"] += 18.0
        points[12]["phase_deg"] += 75.0
        result = bode.analyze_bode(points)
        self.assertEqual(result["anomalous_point_count"], 1)
        self.assertEqual(result["anomalies"][0]["frequency_hz"], outlier_frequency)
        flagged = [p for p in result["points"] if p.get("anomalous")]
        self.assertEqual(len(flagged), 1)
        self.assertTrue(any(item["kind"] == "outlier_recheck" for item in result["next_measurement_suggestions"]))
        # The clean underlying cutoff is still recovered despite the outlier.
        self.assertAlmostEqual(result["cutoff_frequency_hz"], fc, delta=fc * 0.08)

    def test_loop_gain_margins_only_with_validated_loop_gain_data(self):
        frequencies = [100.0, 300.0, 1000.0, 2000.0, 3000.0, 5000.0, 10000.0]
        gains = [20.0, 10.0, 0.0, -5.0, -10.0, -20.0, -30.0]
        phases = [-90.0, -110.0, -135.0, -160.0, -180.0, -210.0, -240.0]
        points = [
            {"frequency_hz": f, "gain_db": g, "phase_deg": p}
            for f, g, p in zip(frequencies, gains, phases, strict=True)
        ]
        closed = bode.analyze_bode(points, circuit_type="lowpass")
        self.assertIsNone(closed["phase_margin_deg"])
        self.assertIsNone(closed["gain_margin_db"])
        self.assertFalse(closed["validated_loop_gain"])
        validated = bode.analyze_bode(points, circuit_type="lowpass", validated_loop_gain=True)
        self.assertTrue(validated["validated_loop_gain"])
        self.assertAlmostEqual(validated["phase_margin_deg"], 45.0, delta=2.0)
        self.assertAlmostEqual(validated["gain_margin_db"], 10.0, delta=1.0)
        margin = bode_engineering.analyze_loop_margins(
            np.array(frequencies), np.array(gains), np.array(phases), validated_loop_gain=False
        )
        self.assertIsNone(margin["phase_margin_deg"])
        self.assertIn("validated", margin["reason"].lower())

    def test_sparse_and_missing_data_do_not_fabricate_features(self):
        sparse = bode.analyze_bode(
            [
                {"frequency_hz": 100.0, "gain_db": 0.0, "phase_deg": 0.0},
                {"frequency_hz": 10000.0, "gain_db": -40.0, "phase_deg": -90.0},
            ],
            circuit_type="lowpass",
        )
        self.assertIsNone(sparse["cutoff_frequency_hz"])
        self.assertIsNone(sparse["passband_ripple_db"])
        self.assertIsNone(sparse["stopband_attenuation_db"])
        self.assertIsNone(sparse["filter_order_estimate"])
        self.assertFalse(sparse["anomaly_detection"]["available"])
        self.assertTrue(sparse["required_measurements"])
        self.assertTrue(sparse["next_measurement_suggestions"])

        band_missing = bode.analyze_bode(
            _points(np.geomspace(100, 1000, 10), lambda f: _bp_h(f, 1000.0, 2.0)),
            circuit_type="bandpass",
        )
        # The high-side cutoff/resonance bracket is missing and must not be invented.
        self.assertIsNone(band_missing["upper_cutoff_hz"])
        self.assertIsNone(band_missing["bandwidth_hz"])
        self.assertTrue(band_missing["required_measurements"])
        self.assertTrue(band_missing["next_measurement_suggestions"])

    def test_suggestions_use_theory_only_when_explicitly_authorized(self):
        fc = 1000.0
        frequencies = [160.0, 1000.0, 12000.0]
        result = bode.analyze_bode(_points(frequencies, lambda f: _lp_h(f, fc)), circuit_type="lowpass")
        without = bode_engineering.suggest_measurements(result["points"], result)
        self.assertTrue(all(item["basis"] == "experimental_data" for item in without))
        self.assertFalse(any(abs(item["frequency_hz"] - 1591.55) < 1 for item in without))
        with_theory = bode_engineering.suggest_measurements(
            result["points"],
            result,
            theory={"available": True, "cutoff_frequency_hz": 1591.55},
        )
        self.assertTrue(any(item["basis"] == "approved_theory" for item in with_theory))

    def test_theory_comparison_includes_engineering_deviations(self):
        fc = 1000.0
        sim_freq = np.logspace(1, 5, 121)
        sim_ac = np.column_stack(
            [
                sim_freq,
                [_lp_h(float(f), fc)[0] for f in sim_freq],
                [_lp_h(float(f), fc)[1] for f in sim_freq],
            ]
        )
        measured_freq = np.logspace(1.5, 4.5, 25)
        measured = bode.analyze_bode(_points(measured_freq, lambda f: _lp_h(f, fc)))
        comparison = bode.compare_theory(measured, sim_ac)
        self.assertIn("engineering_deviations", comparison)
        self.assertGreaterEqual(len(comparison["engineering_deviations"]), 3)
        self.assertIn("passband_gain_db", comparison["engineering_deviations"])

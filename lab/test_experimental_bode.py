import json
import math

import numpy as np
from django.test import SimpleTestCase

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


def _measure(frequencies, func, **kwargs):
    points = []
    for index, frequency in enumerate(frequencies):
        gain, phase = func(float(frequency))
        points.append(
            {
                "frequency_hz": float(frequency),
                "gain_db": gain,
                "phase_deg": _wrap(phase),
                "confidence": 0.98,
                "warnings": [],
                "source": f"point-{index}",
            }
        )
    return points


class ExperimentalBodeTests(SimpleTestCase):
    def test_lowpass_features_and_json(self):
        fc = 1591.549
        frequencies = np.logspace(math.log10(fc * 0.02), math.log10(fc * 80), 31)
        result = bode.analyze_bode(_measure(frequencies, lambda f: _lp_h(f, fc)))
        self.assertEqual(result["circuit_type"], "lowpass")
        self.assertAlmostEqual(result["passband_gain_db"], 0.0, delta=0.5)
        self.assertAlmostEqual(result["cutoff_frequency_hz"], fc, delta=fc * 0.04)
        self.assertAlmostEqual(result["bandwidth_hz"], result["cutoff_frequency_hz"], delta=1e-9)
        self.assertIsNone(result["lower_cutoff_hz"])
        self.assertAlmostEqual(result["upper_cutoff_hz"], result["cutoff_frequency_hz"], delta=1e-9)
        self.assertAlmostEqual(result["rolloff_db_per_decade"], -20.0, delta=3.0)
        self.assertIsNotNone(result["cutoff_bracket_hz"])
        lo, hi = result["cutoff_bracket_hz"]
        self.assertLessEqual(lo, result["cutoff_frequency_hz"])
        self.assertGreaterEqual(hi, result["cutoff_frequency_hz"])
        self.assertEqual(result["chart"]["x_scale"], "log")
        json.dumps(result)

    def test_highpass_features_and_bandwidth_not_fabricated(self):
        fc = 1000.0
        frequencies = np.logspace(math.log10(fc * 0.01), math.log10(fc * 100), 33)
        result = bode.analyze_bode(_measure(frequencies, lambda f: _hp_h(f, fc)))
        self.assertEqual(result["circuit_type"], "highpass")
        self.assertAlmostEqual(result["cutoff_frequency_hz"], fc, delta=fc * 0.05)
        self.assertAlmostEqual(result["lower_cutoff_hz"], result["cutoff_frequency_hz"], delta=1e-9)
        self.assertIsNone(result["upper_cutoff_hz"])
        self.assertIsNone(result["bandwidth_hz"])
        self.assertAlmostEqual(result["rolloff_db_per_decade"], 20.0, delta=3.0)
        self.assertTrue(any("bandwidth" in warning.lower() for warning in result["warnings"]))

    def test_bandpass_cutoffs_bandwidth_and_rolloff_sides(self):
        f0 = 2000.0
        q = 2.0
        root = math.sqrt(1.0 + 1.0 / (4.0 * q * q))
        f_low = f0 * (root - 1.0 / (2.0 * q))
        f_high = f0 * (root + 1.0 / (2.0 * q))
        bandwidth = f0 / q
        frequencies = np.logspace(math.log10(f0 / 100.0), math.log10(f0 * 100.0), 41)
        result = bode.analyze_bode(_measure(frequencies, lambda f: _bp_h(f, f0, q)))
        self.assertEqual(result["circuit_type"], "bandpass")
        self.assertAlmostEqual(result["lower_cutoff_hz"], f_low, delta=f_low * 0.06)
        self.assertAlmostEqual(result["upper_cutoff_hz"], f_high, delta=f_high * 0.06)
        self.assertAlmostEqual(result["bandwidth_hz"], bandwidth, delta=bandwidth * 0.08)
        self.assertAlmostEqual(result["center_frequency_hz"], f0, delta=f0 * 0.05)
        self.assertAlmostEqual(result["passband_gain_db"], 0.0, delta=0.3)
        self.assertAlmostEqual(result["low_frequency_rolloff_db_per_decade"], 20.0, delta=3.0)
        self.assertAlmostEqual(result["high_frequency_rolloff_db_per_decade"], -20.0, delta=3.0)

    def test_phase_unwrapping_and_duplicate_handling(self):
        points = [
            {"frequency_hz": f, "gain_db": g, "phase_deg": _wrap(p), "confidence": 1.0}
            for f, g, p in zip(
                [10, 20, 40, 80, 160, 320],
                [0, -0.1, -0.5, -2, -8, -20],
                [-10, -60, -120, -175, -230, -280],
                strict=True,
            )
        ]
        result = bode.analyze_bode(points, circuit_type="lowpass")
        unwrapped = [point["phase_unwrapped_deg"] for point in result["points"]]
        np.testing.assert_allclose(unwrapped, [-10, -60, -120, -175, -230, -280], atol=1e-9)
        self.assertEqual(result["curve"]["phase_deg"], unwrapped)

        duplicates = [
            {"frequency_hz": 100.0, "gain_db": 0.0, "phase_deg": 10.0, "confidence": 0.9},
            {"frequency_hz": 100.02, "gain_db": 0.5, "phase_deg": 20.0, "confidence": 0.1},
        ]
        merged = bode.analyze_bode(duplicates, circuit_type="lowpass")
        self.assertEqual(merged["point_count"], 1)
        self.assertEqual(len(merged["duplicates_merged"]), 1)
        self.assertEqual(merged["duplicates_merged"][0]["count"], 2)
        point = merged["points"][0]
        self.assertTrue(0.0 < point["gain_db"] < 0.5)
        self.assertTrue(10.0 < point["phase_deg"] < 20.0)
        self.assertAlmostEqual(point["frequency_hz"], 100.002, delta=0.01)
        self.assertLessEqual(abs(point["gain_db"]), 0.2)

    def test_insufficient_or_unreliable_measurements_do_not_fabricate_features(self):
        fc = 1000.0
        only_passband = np.logspace(1, math.log10(fc * 0.5), 8)
        result = bode.analyze_bode(
            _measure(only_passband, lambda f: _lp_h(f, fc)), circuit_type="lowpass"
        )
        self.assertIsNone(result["cutoff_frequency_hz"])
        self.assertIsNone(result["bandwidth_hz"])
        self.assertTrue(result["warnings"])
        self.assertTrue(result["required_measurements"])
        self.assertTrue(any("above" in item.lower() for item in result["required_measurements"]))

        two_points = [
            {"frequency_hz": 100.0, "gain_db": 0.0, "phase_deg": 0.0},
            {"frequency_hz": 10000.0, "gain_db": -40.0, "phase_deg": -90.0},
        ]
        sparse = bode.analyze_bode(two_points, circuit_type="lowpass")
        self.assertIsNone(sparse["cutoff_frequency_hz"])
        self.assertIsNone(sparse["bandwidth_hz"])
        self.assertTrue(sparse["required_measurements"])

        three_sparse = [
            {"frequency_hz": 100.0, "gain_db": 0.0, "phase_deg": 0.0},
            {"frequency_hz": 1000.0, "gain_db": -3.0, "phase_deg": -45.0},
            {"frequency_hz": 10000.0, "gain_db": -40.0, "phase_deg": -90.0},
        ]
        sparse_plateau = bode.analyze_bode(three_sparse, circuit_type="lowpass")
        self.assertIsNone(sparse_plateau["cutoff_frequency_hz"])
        self.assertTrue(sparse_plateau["required_measurements"])

        f0, q = 1000.0, 2.0
        partial = np.logspace(1, math.log10(f0 * 1.2), 15)
        band = bode.analyze_bode(
            _measure(partial, lambda f: _bp_h(f, f0, q)), circuit_type="bandpass"
        )
        self.assertIsNotNone(band["lower_cutoff_hz"])
        self.assertIsNone(band["upper_cutoff_hz"])
        self.assertIsNone(band["bandwidth_hz"])
        self.assertTrue(band["required_measurements"])

        low_confidence = [
            {"frequency_hz": f, "gain_db": g, "phase_deg": p, "confidence": 0.1}
            for f, (g, p) in (
                (f, _lp_h(f, fc))
                for f in np.logspace(1, 5, 10)
            )
        ]
        unreliable = bode.analyze_bode(low_confidence, circuit_type="lowpass")
        self.assertEqual(unreliable["reliable_point_count"], 0)
        self.assertIsNone(unreliable["cutoff_frequency_hz"])
        self.assertIsNone(unreliable["bandwidth_hz"])
        self.assertTrue(unreliable["warnings"])

    def test_analyze_bode_csv_accepts_measurement_pairs(self):
        fc = 1000.0
        measurements = []
        for frequency in (200.0, 400.0, 700.0, 1000.0, 2000.0, 5000.0, 10000.0):
            gain_db, phase_deg = _lp_h(frequency, fc)
            # Analytic output relative to unit input sine at this frequency.
            amplitude = 10.0 ** (gain_db / 20.0)
            phase = math.radians(phase_deg)
            t = np.arange(0.0, 0.0223, 1.0 / 50000.0)
            v_in = np.sin(2 * math.pi * frequency * t)
            v_out = amplitude * np.sin(2 * math.pi * frequency * t + phase)
            lines = ["Time (s),Input (V),Output (V)"]
            for ti, vi, vo in zip(t, v_in, v_out, strict=True):
                lines.append(f"{ti:.12e},{vi:.12e},{vo:.12e}")
            raw = ("\n".join(lines) + "\n").encode()
            measurements.append((frequency, raw))
        result = bode.analyze_bode_csv(measurements, "Input", "Output", circuit_type="auto")
        self.assertEqual(result["point_count"], 7)
        self.assertEqual(result["circuit_type"], "lowpass")
        self.assertAlmostEqual(result["cutoff_frequency_hz"], fc, delta=fc * 0.1)
        self.assertLess(result["passband_gain_db"], 0.1)
        json.dumps(result)

    def test_unknown_circuit_type_is_not_guessed(self):
        flat = [
            {"frequency_hz": f, "gain_db": 0.0, "phase_deg": 0.0}
            for f in [10, 100, 1000, 10000]
        ]
        result = bode.analyze_bode(flat)
        self.assertEqual(result["circuit_type"], "unknown")
        self.assertIsNone(result["cutoff_frequency_hz"])
        self.assertTrue(result["required_measurements"])

    def test_compare_theory_interpolation_range_flags_and_metrics(self):
        fc = 1000.0
        sim_freq = np.logspace(1, 5, 121)
        sim_ac = np.column_stack(
            [
                sim_freq,
                [_lp_h(f, fc)[0] for f in sim_freq],
                [_lp_h(f, fc)[1] for f in sim_freq],
            ]
        )
        measured_freq = np.logspace(math.log10(20.0), math.log10(80000.0), 29)
        measured_points = _measure(measured_freq, lambda f: _lp_h(f, fc))
        measured_points[0]["frequency_hz"] = 500000.0  # outside simulation range
        measured_points[0]["gain_db"] = -100.0
        measured_points[1]["confidence"] = 0.05  # unreliable point
        measured = bode.analyze_bode(measured_points)
        comparison = bode.compare_theory(measured, {"ac": sim_ac.tolist()})
        self.assertEqual(comparison["out_of_range_point_count"], 1)
        self.assertTrue(comparison["unreliable_points"])
        self.assertEqual(comparison["overall_status"], "pass")
        self.assertTrue(comparison["within_tolerance"])
        self.assertLess(comparison["gain_mae_db"], 0.15)
        self.assertLess(comparison["phase_mae_deg"], 0.5)
        self.assertLess(comparison["gain_rmse_db"], 0.2)
        self.assertLess(comparison["phase_rmse_deg"], 0.8)
        self.assertIsNotNone(comparison["cutoff_deviation_percent"])
        self.assertLess(abs(comparison["cutoff_deviation_percent"]), 2.0)
        self.assertIsNotNone(comparison["bandwidth_deviation_percent"])
        outside = [
            point
            for point in comparison["points"]
            if point["frequency_hz"] == 500000.0
        ][0]
        self.assertFalse(outside["inside_simulation_range"])
        self.assertIsNone(outside["gain_deviation_db"])
        self.assertIsNone(outside["phase_deviation_deg"])
        json.dumps(comparison)

    def test_compare_theory_flags_tolerance_failures_and_unreliable_points(self):
        fc = 1000.0
        sim_freq = np.logspace(1, 5, 121)
        sim_ac = np.column_stack(
            [
                sim_freq,
                [_lp_h(f, fc)[0] for f in sim_freq],
                [_lp_h(f, fc)[1] for f in sim_freq],
            ]
        )
        measured_freq = np.logspace(1.5, 4.5, 15)
        points = _measure(measured_freq, lambda f: _lp_h(f, fc))
        for point in points:
            point["gain_db"] += 2.5
            point["phase_deg"] = _wrap(point["phase_deg"] + 20.0)
        points[3]["confidence"] = 0.1
        measured = bode.analyze_bode(points)
        comparison = bode.compare_theory(
            measured, sim_ac, gain_tolerance_db=1.0, phase_tolerance_deg=10.0
        )
        self.assertEqual(comparison["overall_status"], "fail")
        self.assertFalse(comparison["within_tolerance"])
        self.assertAlmostEqual(comparison["gain_mae_db"], 2.5, delta=0.3)
        self.assertAlmostEqual(comparison["phase_mae_deg"], 20.0, delta=2.0)
        tolerance = comparison["measurement_tolerance"]
        self.assertGreater(tolerance["gain_outside"], 0)
        self.assertGreater(tolerance["phase_outside"], 0)
        self.assertTrue(comparison["unreliable_points"])

    def test_compare_theory_handles_bandpass_and_phase_wrap(self):
        f0, q = 2000.0, 2.0
        sim_freq = np.logspace(0, 5, 301)
        sim_ac = np.column_stack(
            [
                sim_freq,
                [_bp_h(f, f0, q)[0] for f in sim_freq],
                [_bp_h(f, f0, q)[1] for f in sim_freq],
            ]
        )
        measured_freq = np.logspace(math.log10(50.0), math.log10(80000.0), 35)
        measured = bode.analyze_bode(_measure(measured_freq, lambda f: _bp_h(f, f0, q)))
        self.assertEqual(measured["circuit_type"], "bandpass")
        comparison = bode.compare_theory(measured, sim_ac, gain_tolerance_db=1.5, phase_tolerance_deg=5.0)
        self.assertEqual(comparison["usable_point_count"], len(measured["points"]))
        self.assertIsNotNone(comparison["cutoff_deviation_percent"])
        self.assertIsNotNone(comparison["bandwidth_deviation_percent"])
        self.assertLess(abs(comparison["bandwidth_deviation_percent"]), 8.0)
        self.assertLess(comparison["gain_mae_db"], 0.5)
        self.assertLess(comparison["phase_mae_deg"], 5.0)

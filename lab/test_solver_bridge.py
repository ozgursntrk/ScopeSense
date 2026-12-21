"""Tests for Bode bridge conversion and cross-engine consistency helpers."""

import json
import math

from django.test import SimpleTestCase

from .linear_ac import ac_sweep_to_bode as ac_wrapper
from .linear_ac import bode_from_ac_sweep as ac_bode_wrapper
from .linear_ac import solve_ac_linear, sweep_ac_linear
from .linear_mna import solve_linear_dc
from .linear_transient import solve_linear_transient
from .solver_bridge import (
    ac_result_to_bode_point,
    ac_sweep_to_bode,
    bode_from_ac_sweep,
    bode_rows_from_ac_sweep,
    bode_simulation_from_ac_sweep,
    compare_ac_transient_sine,
    compare_dc_transient_steady_state,
    measure_sine_phasor,
    source_sine_phasor,
)


def extract_simulation_contract(simulated):
    """Independent copy of the experimental_bode._extract_simulation contract."""
    if isinstance(simulated, dict):
        if {"frequency_hz", "gain_db", "phase_deg"} <= set(simulated):
            f = list(simulated["frequency_hz"])
            g = list(simulated["gain_db"])
            p = list(simulated["phase_deg"])
            assert len(f) == len(g) == len(p)
            rows = [[f[k], g[k], p[k]] for k in range(len(f))]
        else:
            raise ValueError("mapping lacks frequency_hz/gain_db/phase_deg")
    else:
        rows = [list(row) for row in simulated]
    if len(rows) < 2:
        raise ValueError("at least two rows required")
    for row in rows:
        if len(row) < 3:
            raise ValueError("row needs three columns")
        values = [float(row[k]) for k in range(3)]
        if not all(math.isfinite(v) for v in values) or values[0] <= 0:
            raise ValueError("finite values and positive frequency required")
    for k in range(1, len(rows)):
        if rows[k][0] <= rows[k - 1][0]:
            raise ValueError("frequencies must be unique and increasing")
    return rows


class BodeBridgeTests(SimpleTestCase):
    def test_complete_sweep_conversion_contract_and_aliases(self):
        sweep = sweep_ac_linear(
            "V1 in 0 1\nR1 in out 1k\nC1 out 0 1u",
            frequencies=[10.0, 100.0, 1000.0, 10000.0],
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        self.assertEqual(sweep["status"], "solved")
        conversion = ac_sweep_to_bode(sweep)
        self.assertTrue(conversion["ok"])
        self.assertTrue(conversion["complete"])
        self.assertEqual(conversion["status"], "ok")
        self.assertEqual(conversion["valid_point_count"], 4)
        self.assertEqual(conversion["excluded_points"], [])
        self.assertEqual(conversion["missing_indices"], [])
        self.assertIsNotNone(conversion["simulation"])
        rows = extract_simulation_contract(conversion["simulation"])
        self.assertEqual(len(rows), 4)
        self.assertEqual(extract_simulation_contract(conversion["rows"]), rows)
        self.assertEqual(conversion["frequency_hz"], sweep["frequencies_hz"])
        self.assertEqual(conversion["gain_db"], sweep["gains_db"])
        self.assertEqual(conversion["phase_deg"], sweep["phases_deg"])
        self.assertEqual(bode_rows_from_ac_sweep(sweep), rows)
        self.assertEqual(bode_from_ac_sweep(sweep)["status"], "ok")
        self.assertEqual(bode_simulation_from_ac_sweep(sweep)["status"], "ok")
        self.assertEqual(ac_wrapper(sweep)["status"], "ok")
        self.assertEqual(ac_bode_wrapper(sweep)["status"], "ok")
        json.dumps(conversion, allow_nan=False)
        # Existing AC API remains unchanged.
        self.assertIn("frequency_hz", sweep)
        self.assertIn("gains_db", sweep)
        self.assertIn("phases_deg", sweep)

    def test_incomplete_sweep_explicitly_reports_reasons_without_interpolation(self):
        sweep = {
            "analysis": "ac_frequency_sweep",
            "status": "partial",
            "frequencies_hz": [100.0, 200.0, 300.0, 400.0, 500.0, 600.0, 700.0],
            "gains_db": [0.0, None, -3.0, -10.0, -6.0, 0.0, -1.0],
            "phases_deg": [0.0, None, -45.0, None, -90.0, 10.0, -5.0],
            "points": [
                {
                    "status": "solved",
                    "magnitude": 1.0,
                    "conditions": {"numerical_status": "ok"},
                },
                {
                    "status": "numerical_error",
                    "magnitude": 0.0,
                    "conditions": {"numerical_status": "numerical_error"},
                },
                {
                    "status": "solved",
                    "magnitude": 0.707,
                    "conditions": {"numerical_status": "ok"},
                },
                {
                    "status": "solved",
                    "magnitude": 0.316,
                    "transfer_function": {"phase_valid": False, "phase_deg": None},
                    "conditions": {"numerical_status": "ok"},
                },
                {
                    "status": "solved",
                    "magnitude": 10.0,
                    "conditions": {
                        "numerical_status": "ill_conditioned",
                        "ill_conditioned": True,
                    },
                },
                {
                    "status": "solved",
                    "magnitude": 1.0,
                    "conditions": {"numerical_status": "ok"},
                },
                {
                    "status": "solved",
                    "magnitude": 0.891,
                    "conditions": {"numerical_status": "ok"},
                },
            ],
        }
        conversion = ac_sweep_to_bode(sweep)
        self.assertFalse(conversion["ok"])
        self.assertFalse(conversion["complete"])
        self.assertEqual(conversion["status"], "incomplete")
        self.assertIsNone(conversion["simulation"])
        self.assertNotIn("frequency_hz", conversion)
        self.assertNotIn("gain_db", conversion)
        self.assertEqual(conversion["excluded_point_count"], 3)
        self.assertEqual(conversion["missing_indices"], [1, 3, 4])
        reasons_by_index = {
            item["index"]: set(item["reasons"])
            for item in conversion["excluded_points"]
        }
        self.assertIn("failed_frequency_point", reasons_by_index[1])
        self.assertIn("numerical_instability", reasons_by_index[1])
        self.assertIn("zero_magnitude", reasons_by_index[1])
        self.assertIn("undefined_phase", reasons_by_index[3])
        self.assertIn("ill_conditioned", reasons_by_index[4])
        self.assertEqual(
            [p["index"] for p in conversion["valid_points"]], [0, 2, 5, 6]
        )
        self.assertEqual(len(conversion["partial_rows"]), 4)
        with self.assertRaises(ValueError):
            bode_rows_from_ac_sweep(sweep)
        json.dumps(conversion, allow_nan=False)
        # Explicit opt-in can include ill-conditioned finite points with warnings,
        # but other failures still keep the conversion incomplete.
        opt_in = ac_sweep_to_bode(sweep, allow_ill_conditioned=True)
        self.assertFalse(opt_in["complete"])
        self.assertEqual(opt_in["excluded_point_count"], 2)
        self.assertTrue(opt_in["warnings"])

    def test_allow_ill_conditioned_complete_and_real_notch_undefined_phase(self):
        sweep = sweep_ac_linear(
            "V1 in 0 1\nR1 in out 1k\nC1 out 0 1u",
            frequencies=[100.0, 300.0],
            source="V1",
            output="out",
            include_input_impedance=False,
            condition_threshold=1.0,
        )
        self.assertTrue(all(p["conditions"]["ill_conditioned"] for p in sweep["points"]))
        blocked = ac_sweep_to_bode(sweep)
        self.assertFalse(blocked["complete"])
        self.assertEqual(blocked["excluded_point_count"], 2)
        allowed = ac_sweep_to_bode(sweep, allow_ill_conditioned=True)
        self.assertTrue(allowed["complete"])
        self.assertTrue(allowed["ok"])
        self.assertTrue(allowed["warnings"])
        extract_simulation_contract(allowed["simulation"])

        notch_f0 = 1.0 / (2.0 * math.pi * math.sqrt(1e-3 * 1e-6))
        notch_sweep = sweep_ac_linear(
            "V1 in 0 1\nR1 in out 100\nL1 out n1 1e-3\nC1 n1 0 1e-6",
            frequencies=[notch_f0 / 10.0, notch_f0, notch_f0 * 10.0],
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        detail = ac_result_to_bode_point(
            notch_sweep["points"][1], index=1
        )
        self.assertFalse(detail["valid"])
        self.assertIsNone(detail["phase_deg"])
        conversion = ac_sweep_to_bode(notch_sweep)
        self.assertFalse(conversion["complete"])
        self.assertIsNone(conversion["simulation"])
        self.assertIn("undefined_phase", conversion["excluded_points"][0]["reasons"])

    def test_invalid_sweep_inputs_are_json_safe_and_never_fabricated(self):
        cases = [
            None,
            [],
            {"analysis": "ac_phasor_mna", "status": "solved"},
            {"analysis": "ac_frequency_sweep", "status": "solved"},
            {
                "analysis": "ac_frequency_sweep",
                "status": "solved",
                "frequencies_hz": [1.0, 2.0],
                "gains_db": [0.0],
                "phases_deg": [0.0, 0.0],
            },
            {
                "analysis": "ac_frequency_sweep",
                "status": "solved",
                "frequencies_hz": [],
                "gains_db": [],
                "phases_deg": [],
            },
            {
                "analysis": "ac_frequency_sweep",
                "status": "solved",
                "frequencies_hz": [100.0],
                "gains_db": [0.0],
                "phases_deg": [0.0],
            },
            {
                "analysis": "ac_frequency_sweep",
                "status": "solved",
                "frequencies_hz": [200.0, 100.0],
                "gains_db": [0.0, 0.0],
                "phases_deg": [0.0, 0.0],
            },
            {
                "analysis": "ac_frequency_sweep",
                "status": "solved",
                "frequencies_hz": [100.0, 100.0],
                "gains_db": [0.0, 0.0],
                "phases_deg": [0.0, 0.0],
            },
            {
                "analysis": "ac_frequency_sweep",
                "status": "invalid",
                "frequencies_hz": [],
                "gains_db": [],
                "phases_deg": [],
            },
        ]
        for sweep in cases:
            with self.subTest(sweep=repr(sweep)[:100]):
                result = ac_sweep_to_bode(sweep)
                self.assertFalse(result["ok"])
                self.assertFalse(result["complete"])
                self.assertIsNone(result["simulation"])
                self.assertNotIn("frequency_hz", result)
                json.dumps(result, allow_nan=False)


class CrossEngineHelperTests(SimpleTestCase):
    def test_sine_phasor_measurement_convention_and_validation(self):
        frequency = 500.0
        omega = 2.0 * math.pi * frequency
        amplitude = 2.5
        phase = math.radians(30.0)
        times = [4e-3 * k / 200 for k in range(201)]
        values = [
            0.7 + amplitude * math.cos(omega * t + phase) for t in times
        ]
        measured = measure_sine_phasor(times, values, frequency)
        self.assertTrue(measured["valid"])
        self.assertAlmostEqual(measured["magnitude"], amplitude, places=9)
        self.assertAlmostEqual(measured["phase_deg"], 30.0, places=7)
        self.assertAlmostEqual(measured["dc_offset"], 0.7, places=9)
        self.assertLess(measured["relative_fit_error"], 1e-9)
        self.assertEqual(measured["phasor"]["real"], measured["real"])
        json.dumps(measured, allow_nan=False)

        shorter = measure_sine_phasor(times[:2], values[:2], frequency)
        self.assertFalse(shorter["valid"])
        self.assertEqual(shorter["status"], "insufficient_samples")
        bad_freq = measure_sine_phasor(times, values, 0)
        self.assertEqual(bad_freq["status"], "invalid")
        # Window selection stays inside range.
        windowed = measure_sine_phasor(
            times, values, frequency, start_time=2e-3, end_time=3e-3
        )
        self.assertTrue(windowed["valid"])
        self.assertGreaterEqual(windowed["time_start"], 2e-3)
        self.assertLessEqual(windowed["time_end"], 3e-3)

    def test_source_sine_phasor_matches_spice_sin_convention(self):
        summary = {
            "V1": {
                "kind": "sine",
                "params": {
                    "offset": 1.0,
                    "amplitude": 2.0,
                    "frequency": 1000.0,
                    "delay": 0.0,
                    "damping": 0.0,
                    "phase_deg": 0.0,
                },
            }
        }
        result = source_sine_phasor(summary, 1000.0, source="V1")
        self.assertTrue(result["valid"])
        self.assertAlmostEqual(result["real"], 0.0, places=12)
        self.assertAlmostEqual(result["imag"], -2.0, places=12)
        self.assertAlmostEqual(result["phase_deg"], -90.0, places=10)
        summary["V1"]["params"]["phase_deg"] = 90.0
        rotated = source_sine_phasor(summary, 1000.0, source="V1")
        self.assertAlmostEqual(rotated["real"], 2.0, places=12)
        self.assertAlmostEqual(rotated["imag"], 0.0, places=12)
        summary["V1"]["params"]["damping"] = 10.0
        damped = source_sine_phasor(summary, 1000.0, source="V1")
        self.assertFalse(damped["valid"])
        self.assertEqual(damped["status"], "not_periodic")
        summary["V1"]["params"]["damping"] = 0.0
        mismatch = source_sine_phasor(summary, 2000.0, source="V1")
        self.assertEqual(mismatch["status"], "frequency_mismatch")

    def test_dc_ac_transient_cross_engine_consistency_with_ngspice(self):
        # DC step final result.
        dc = solve_linear_dc(
            rows=[
                ("V1", ["in", "0"], "5"),
                ("R1", ["in", "out"], "1k"),
                ("C1", ["out", "0"], "1u"),
            ]
        )
        self.assertEqual(dc["status"], "solved")
        self.assertAlmostEqual(dc["node_voltages"]["out"], 5.0, places=10)
        # Transient step response final steady state must match DC.
        step_rows = [
            ("V1", ["in", "0"], "STEP(0 5 0 0)"),
            ("R1", ["in", "out"], "1k"),
            ("C1", ["out", "0"], "1u"),
        ]
        tau = 1e-3
        step_times = [8e-3 * k / 240 for k in range(241)]
        transient = solve_linear_transient(
            rows=step_rows,
            time_points=step_times,
            method="trapezoidal",
            output="out",
        )
        self.assertEqual(transient["status"], "solved")
        step_cmp = compare_dc_transient_steady_state(
            dc, transient, output="out", window_fraction=0.1
        )
        self.assertTrue(step_cmp["valid"])
        self.assertLess(step_cmp["absolute_error"], 1e-2)
        self.assertLess(step_cmp["relative_error"], 5e-3)
        # Analytic transient error is small.
        analytic_v = [
            5.0 * (1.0 - math.exp(-t / tau)) for t in step_times
        ]
        self.assertLess(
            max(abs(a - b) for a, b in zip(transient["output_voltage"], analytic_v)),
            0.02,
        )
        # AC sine steady-state transient must match complex AC gain/phase.
        f = 500.0
        ac_rows = [
            ("V1", ["in", "0"], 1.0 + 0.0j),
            ("R1", ["in", "out"], "1k"),
            ("C1", ["out", "0"], "1u"),
        ]
        ac = solve_ac_linear(
            rows=ac_rows,
            frequency=f,
            source="V1",
            output="out",
            source_phasors={"V1": 1.0 + 0.0j},
            include_input_impedance=False,
        )
        self.assertEqual(ac["status"], "solved")
        sine_rows = [
            ("V1", ["in", "0"], "SIN(0 1 500 0 0 30)"),
            ("R1", ["in", "out"], "1k"),
            ("C1", ["out", "0"], "1u"),
        ]
        period = 1.0 / f
        sine_tstop = 5.0 * tau + 3.0 * period
        sine_n = 401
        sine_times = [sine_tstop * k / (sine_n - 1) for k in range(sine_n)]
        sine_transient = solve_linear_transient(
            rows=sine_rows,
            time_points=sine_times,
            method="trapezoidal",
            output="out",
        )
        self.assertEqual(sine_transient["status"], "solved")
        sine_cmp = compare_ac_transient_sine(
            ac,
            sine_transient,
            frequency=f,
            output="out",
            source="V1",
            start_time=max(5.0 * tau, sine_tstop - 2.5 * period),
        )
        self.assertTrue(sine_cmp["valid"])
        self.assertLess(sine_cmp["magnitude_abs_error"], 5e-3)
        self.assertLess(sine_cmp["phase_deg_error"], 0.2)
        self.assertLess(sine_cmp["measurement"]["relative_fit_error"], 5e-3)
        json.dumps(sine_cmp, allow_nan=False)
        # Past-sine AC transient vs local ngspice on the same RC step circuit.
        from tools.transient_validation_bench import (
            _ngspice_compare,
            _ngspice_transient_run,
        )

        variation = {
            "id": "cross-engine-rc-step",
            "rows": step_rows,
            "source": "V1",
            "output": "out",
            "probe_current": "R1",
            "t_stop": step_times[-1],
        }
        ng = _ngspice_transient_run(variation, transient)
        self.assertTrue(ng.get("ok"), ng)
        analytic_current = [
            (5.0 if t > 0.0 else 0.0) - v / 1e3
            for t, v in zip(step_times, analytic_v)
        ]
        comparison = _ngspice_compare(
            variation,
            transient,
            {"voltage": analytic_v, "current": analytic_current},
            ng,
        )
        self.assertTrue(comparison.get("ok"), comparison)
        cm = comparison["metrics"]
        self.assertLess(cm["solver_voltage_normalized_max"], 2e-2)
        self.assertLess(cm["solver_voltage_max"], 0.1)
        self.assertLess(cm["solver_current_max"], 1e-4)

    def test_cross_engine_helpers_invalid_inputs_reported(self):
        invalid = {"status": "invalid"}
        self.assertFalse(
            compare_dc_transient_steady_state(invalid, invalid, output="out")["valid"]
        )
        self.assertFalse(
            compare_ac_transient_sine(invalid, invalid, frequency=1000)["valid"]
        )
        self.assertFalse(
            compare_dc_transient_steady_state(
                {"status": "solved", "node_voltages": {"out": 1.0}},
                {"status": "solved", "time_points": [0, 1], "output_voltage": [0, 1], "output_specification": {"plus": "out", "minus": "0"}},
                output="out",
                window_fraction=0,
            )["valid"]
        )

"""Tests for the independent linear transient solver and engineering metrics."""

import json
import math

from django.test import SimpleTestCase

from .linear_transient import (
    solve_linear_transient,
    solve_transient,
    solve_transient_linear,
    transient_analysis,
    transient_solve,
)
from .transient_metrics import (
    analyze_waveform,
    compute_transient_metrics,
    estimate_damping_ratio,
    estimate_fall_time,
    estimate_peak_overshoot,
    estimate_ringing_frequency,
    estimate_rise_time,
    estimate_settling_time,
    estimate_steady_state_error,
    estimate_time_constant,
)


def assert_finite_series(testcase, values):
    for value in values:
        testcase.assertIsNotNone(value)
        testcase.assertTrue(math.isfinite(float(value)))


class LinearTransientSolverTests(SimpleTestCase):
    def test_rc_charge_and_discharge_analytic_both_methods(self):
        r, c = 1000.0, 1e-6
        tau = r * c
        times = [6.0 * tau * k / 180 for k in range(181)]
        for mode, v_initial, v_final in (
            ("charge", 0.0, 5.0),
            ("discharge", 5.0, 0.0),
        ):
            for method in ("backward_euler", "trapezoidal"):
                with self.subTest(mode=mode, method=method):
                    rows = [
                        ("V1", ["in", "0"], f"STEP({v_initial} {v_final} 0 0)"),
                        ("R1", ["in", "out"], str(r)),
                        ("C1", ["out", "0"], str(c)),
                    ]
                    result = solve_linear_transient(
                        rows=rows,
                        time_points=times,
                        method=method,
                        output="out",
                    )
                    self.assertEqual(result["status"], "solved")
                    self.assertTrue(result["supported"])
                    self.assertTrue(result["consistent"])
                    self.assertFalse(result["dc_fallback_used"])
                    self.assertEqual(result["point_count"], len(times))
                    self.assertAlmostEqual(result["output_voltage"][0], v_initial, places=9)
                    analytic = [
                        v_final + (v_initial - v_final) * math.exp(-t / tau)
                        for t in times
                    ]
                    max_error = max(
                        abs(a - b)
                        for a, b in zip(result["output_voltage"], analytic)
                    )
                    tolerance = 0.08 if method == "backward_euler" else 0.02
                    self.assertLess(max_error, tolerance)
                    self.assertLess(result["kcl_max_residual"], 1e-9)
                    self.assertLess(result["kvl_max_residual"], 1e-9)
                    capacitor = result["capacitor_voltages"]["C1"]
                    assert_finite_series(self, capacitor)
                    # State starts at the exact DC state and ends near final.
                    self.assertAlmostEqual(capacitor[0], v_initial, places=9)
                    self.assertAlmostEqual(capacitor[-1], v_final, delta=0.1)
                    # Stored energy: 0.5*C*v^2.
                    self.assertAlmostEqual(
                        result["stored_energy"][0], 0.5 * c * v_initial * v_initial, places=12
                    )
                    self.assertAlmostEqual(
                        result["stored_energy"][-1],
                        0.5 * c * capacitor[-1] ** 2,
                        places=12,
                    )
                    energy = result["energy"]
                    self.assertIn("energy_balance_residual_j", energy)
                    self.assertLess(energy["energy_balance_relative_error"], 0.05)
                    self.assertIn("instantaneous_power", result)
                    self.assertIn("R1", result["instantaneous_power"])
                    self.assertIn("C1", result["instantaneous_power"])
                    self.assertIn("state_continuity", result)
                    self.assertIn("capacitor:C1:max_voltage_step", result["state_continuity"])
                    json.dumps(result, allow_nan=False)
        self.assertEqual(solve_transient, solve_linear_transient)
        self.assertEqual(transient_solve, solve_linear_transient)
        self.assertEqual(solve_transient_linear, solve_linear_transient)
        self.assertEqual(transient_analysis, solve_linear_transient)

    def test_rl_step_current_continuity_and_analytic(self):
        r, lval = 100.0, 10e-3
        tau = lval / r
        times = [6.0 * tau * k / 180 for k in range(181)]
        rows = [
            ("V1", ["in", "0"], "STEP(0 1 0 0)"),
            ("L1", ["in", "out"], str(lval)),
            ("R1", ["out", "0"], str(r)),
        ]
        for method in ("backward_euler", "trapezoidal"):
            with self.subTest(method=method):
                result = solve_linear_transient(
                    rows=rows, time_points=times, method=method, output="out"
                )
                self.assertEqual(result["status"], "solved")
                self.assertAlmostEqual(result["inductor_currents"]["L1"][0], 0.0, places=12)
                self.assertAlmostEqual(result["output_voltage"][0], 0.0, places=12)
                analytic_v = [1.0 - math.exp(-t / tau) for t in times]
                analytic_i = [v / r for v in analytic_v]
                self.assertLess(
                    max(abs(a - b) for a, b in zip(result["output_voltage"], analytic_v)),
                    0.02 if method == "trapezoidal" else 0.08,
                )
                self.assertLess(
                    max(abs(a - b) for a, b in zip(result["inductor_currents"]["L1"], analytic_i)),
                    0.002,
                )
                self.assertLess(result["kcl_max_residual"], 1e-10)
                self.assertLess(result["kvl_max_residual"], 1e-9)
                self.assertIn("inductor:L1:max_current_step", result["state_continuity"])
                energy = result["energy"]
                self.assertLess(energy["energy_balance_relative_error"], 0.05)
                json.dumps(result, allow_nan=False)

    def test_rlc_under_over_critical_analytic_and_metrics(self):
        lval, c = 1e-3, 1e-6
        omega0 = 1.0 / math.sqrt(lval * c)
        for zeta in (0.3, 2.0, 1.0):
            with self.subTest(zeta=zeta):
                r = 2.0 * zeta * math.sqrt(lval / c)
                if zeta < 1:
                    t_stop = 8.0 / (zeta * omega0)
                    points = 401
                elif zeta > 1:
                    t_stop = 6.0 / (omega0 * (zeta - math.sqrt(zeta * zeta - 1.0)))
                    points = 401
                else:
                    t_stop = 8.0 / omega0
                    points = 301
                times = [t_stop * k / (points - 1) for k in range(points)]
                rows = [
                    ("V1", ["in", "0"], "STEP(0 1 0 0)"),
                    ("R1", ["in", "n1"], str(r)),
                    ("L1", ["n1", "out"], str(lval)),
                    ("C1", ["out", "0"], str(c)),
                ]
                result = solve_linear_transient(
                    rows=rows,
                    time_points=times,
                    method="trapezoidal",
                    output="out",
                )
                self.assertEqual(result["status"], "solved")
                if zeta < 1:
                    alpha = zeta * omega0
                    wd = omega0 * math.sqrt(1 - zeta * zeta)
                    analytic = [
                        1.0
                        - math.exp(-alpha * t)
                        * (math.cos(wd * t) + (alpha / wd) * math.sin(wd * t))
                        for t in times
                    ]
                    analytic_os = 100.0 * math.exp(
                        -math.pi * zeta / math.sqrt(1 - zeta * zeta)
                    )
                elif zeta > 1:
                    alpha = zeta * omega0
                    beta = omega0 * math.sqrt(zeta * zeta - 1)
                    s1, s2 = -alpha + beta, -alpha - beta
                    analytic = [
                        1.0 + (s2 * math.exp(s1 * t) - s1 * math.exp(s2 * t)) / (s1 - s2)
                        for t in times
                    ]
                    analytic_os = 0.0
                else:
                    analytic = [
                        1.0 - (1.0 + omega0 * t) * math.exp(-omega0 * t)
                        for t in times
                    ]
                    analytic_os = 0.0
                self.assertLess(
                    max(abs(a - b) for a, b in zip(result["output_voltage"], analytic)),
                    0.01,
                )
                self.assertLess(result["kcl_max_residual"], 1e-9)
                self.assertLess(result["kvl_max_residual"], 1e-8)
                self.assertLess(result["energy"]["energy_balance_relative_error"], 0.02)
                metrics = compute_transient_metrics(result, reference_final=1.0)
                self.assertEqual(metrics["circuit_kind"], "rlc")
                if zeta < 1:
                    self.assertIsNotNone(metrics["peak_overshoot_percent"])
                    self.assertLess(
                        abs(metrics["peak_overshoot_percent"] - analytic_os), 1.0
                    )
                    self.assertIsNotNone(metrics["damping_ratio"])
                    self.assertLess(abs(metrics["damping_ratio"] - zeta), 0.01)
                    self.assertIsNotNone(metrics["ringing_frequency_hz"])
                    self.assertLess(
                        abs(
                            metrics["ringing_frequency_hz"]
                            - wd / (2 * math.pi)
                        )
                        / (wd / (2 * math.pi)),
                        0.01,
                    )
                    self.assertIsNone(metrics["time_constant_s"])
                else:
                    self.assertLessEqual(metrics["peak_overshoot_percent"], 0.5)
                    self.assertIsNone(metrics["damping_ratio"])
                    self.assertIsNone(metrics["ringing_frequency_hz"])
                self.assertLess(metrics["steady_state_error"], 0.05)
                json.dumps(metrics, allow_nan=False)

    def test_source_waveforms_dc_step_pulse_sine_pwl_and_dict_specs(self):
        rows = [
            ("V1", ["in", "0"], "DC 2"),
            ("R1", ["in", "0"], "1k"),
        ]
        dc = solve_linear_transient(rows=rows, t_stop=1e-3, dt=1e-4, output="in")
        self.assertEqual(dc["status"], "solved")
        self.assertAlmostEqual(dc["output_voltage"][-1], 2.0, places=9)

        # STEP with finite rise.
        step = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], "STEP(0 4 1e-4 2e-4)"),
                ("R1", ["in", "0"], "1k"),
            ],
            time_points=[0.0, 1e-4, 2e-4, 3e-4],
            output="in",
        )
        self.assertEqual(step["status"], "solved")
        self.assertEqual(step["output_voltage"][:3], [0.0, 0.0, 2.0])

        # PULSE one-shot with finite edges and plateau.
        pulse = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], "PULSE(0 5 1e-4 1e-4 1e-4 4e-4)"),
                ("R1", ["in", "0"], "1k"),
            ],
            time_points=[0.0, 5e-5, 1.5e-4, 2.5e-4, 6.5e-4, 8e-4, 1e-3],
            output="in",
        )
        self.assertEqual(pulse["status"], "solved")
        self.assertEqual(pulse["output_voltage"][0], 0.0)
        self.assertAlmostEqual(pulse["output_voltage"][2], 2.5, places=9)
        self.assertAlmostEqual(pulse["output_voltage"][3], 5.0, places=9)
        self.assertAlmostEqual(pulse["output_voltage"][4], 2.5, places=9)
        self.assertAlmostEqual(pulse["output_voltage"][-1], 0.0, places=9)

        # SIN with offset, amplitude, frequency, phase and delay.
        sine = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], {"type": "sine", "offset": 1.0, "amplitude": 2.0, "frequency": 1000.0, "phase_deg": 90.0}),
                ("R1", ["in", "0"], "1k"),
            ],
            time_points=[0.0, 1.25e-4, 2.5e-4],
            output="in",
        )
        self.assertEqual(sine["status"], "solved")
        self.assertAlmostEqual(sine["output_voltage"][0], 3.0, places=9)
        self.assertAlmostEqual(
            sine["output_voltage"][1], 1.0 + math.sqrt(2.0), places=9
        )
        self.assertAlmostEqual(sine["output_voltage"][2], 1.0, places=9)
        self.assertEqual(sine["source_summary"]["V1"]["kind"], "sine")

        pwl = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], "PWL(0 0 1e-4 2 2e-4 2 3e-4 0)"),
                ("R1", ["in", "0"], "1k"),
            ],
            time_points=[0.0, 5e-5, 1e-4, 2e-4, 3e-4],
            output="in",
        )
        self.assertEqual(pwl["status"], "solved")
        self.assertAlmostEqual(pwl["output_voltage"][1], 1.0, places=9)
        self.assertAlmostEqual(pwl["output_voltage"][2], 2.0, places=9)
        self.assertAlmostEqual(pwl["output_voltage"][4], 0.0, places=9)

        # Dict PULSE with omitted optional period.
        dict_pulse = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], {"type": "pulse", "initial": 0, "final": 2, "delay": 0, "rise": 1e-5, "fall": 1e-5, "width": 5e-5}),
                ("R1", ["in", "0"], "1k"),
            ],
            t_stop=2e-4,
            dt=1e-5,
            output="in",
        )
        self.assertEqual(dict_pulse["status"], "solved")
        json.dumps(dict_pulse, allow_nan=False)

    def test_zero_ohm_and_vcvs_controlled_source(self):
        zero = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], "STEP(0 1 0 0)"),
                ("R0", ["in", "out"], "0"),
                ("R1", ["out", "0"], "1k"),
            ],
            t_stop=1e-5,
            dt=1e-6,
            output="out",
        )
        self.assertEqual(zero["status"], "solved")
        self.assertAlmostEqual(zero["output_voltage"][-1], 1.0, places=9)
        self.assertLess(zero["kcl_max_residual"], 1e-12)

        a, rg, rf, rl, cl = 10.0, 1e3, 9e3, 2e3, 100e-9
        gain = a / (1.0 + a * rg / (rg + rf))
        tau = rl * cl
        t_stop = 6 * tau
        times = [t_stop * k / 180 for k in range(181)]
        rows = [
            ("V1", ["in", "0"], "STEP(0 1 0 0)"),
            ("E1", ["out1", "0", "in", "n1"], str(a)),
            ("RG", ["n1", "0"], str(rg)),
            ("RF", ["out1", "n1"], str(rf)),
            ("RL", ["out1", "out"], str(rl)),
            ("CL", ["out", "0"], str(cl)),
        ]
        vcvs = solve_linear_transient(
            rows=rows, time_points=times, method="trapezoidal", output="out"
        )
        self.assertEqual(vcvs["status"], "solved")
        analytic = [gain * (1.0 - math.exp(-t / tau)) for t in times]
        self.assertLess(
            max(abs(a - b) for a, b in zip(vcvs["output_voltage"], analytic)),
            5e-3,
        )
        self.assertLess(vcvs["kcl_max_residual"], 1e-10)
        self.assertLess(vcvs["kvl_max_residual"], 1e-9)
        self.assertLess(vcvs["energy"]["energy_balance_relative_error"], 0.01)

    def test_initial_conditions_and_conflicting_ideal_sources(self):
        tau = 1e-3
        times = [5 * tau * k / 100 for k in range(101)]
        # Explicit capacitor state (discharge through resistor).
        cap_ic = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], "0"),
                ("R1", ["in", "out"], "1k"),
                ("C1", ["out", "0"], "1u"),
            ],
            time_points=times,
            output="out",
            initial_conditions={"C1": 2.0},
        )
        self.assertEqual(cap_ic["status"], "solved")
        self.assertAlmostEqual(cap_ic["output_voltage"][0], 2.0, places=9)
        analytic = [2.0 * math.exp(-t / tau) for t in times]
        self.assertLess(
            max(abs(a - b) for a, b in zip(cap_ic["output_voltage"], analytic)),
            0.02,
        )
        # Node IC on a capacitor-to-ground node derives the same state.
        node_ic = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], "0"),
                ("R1", ["in", "out"], "1k"),
                ("C1", ["out", "0"], "1u"),
            ],
            time_points=times,
            output="out",
            initial_conditions={"out": 2.0},
        )
        self.assertEqual(node_ic["status"], "solved")
        self.assertAlmostEqual(node_ic["output_voltage"][0], 2.0, places=9)
        # Explicit inductor current.
        ind_ic = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], "0"),
                ("L1", ["in", "out"], "1m"),
                ("R1", ["out", "0"], "100"),
            ],
            t_stop=5e-5,
            dt=1e-6,
            output="out",
            initial_conditions={"L1": 0.01},
        )
        self.assertEqual(ind_ic["status"], "solved")
        self.assertAlmostEqual(ind_ic["initial_state"]["inductor_currents"]["L1"], 0.01)
        self.assertAlmostEqual(ind_ic["output_voltage"][0], 1.0, places=9)

        # Ideal 5 V source directly across a capacitor with a conflicting 0 V
        # initial state must be inconsistent, with no fabricated waveform.
        conflict = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], "5"),
                ("C1", ["in", "0"], "1u"),
            ],
            t_stop=1e-3,
            dt=1e-5,
            initial_conditions={"C1": 0.0},
        )
        self.assertEqual(conflict["status"], "inconsistent")
        self.assertTrue(conflict["supported"])
        self.assertFalse(conflict["consistent"])
        self.assertEqual(conflict["time_points"], [])
        self.assertEqual(conflict["node_voltages"], {})
        self.assertTrue(conflict["errors"])
        self.assertTrue(any("initial" in r.lower() for r in conflict["reasons"]))

        # Two conflicting ideal voltage sources.
        source_conflict = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], "5"),
                ("V2", ["in", "0"], "3"),
                ("R1", ["in", "0"], "1k"),
            ],
            t_stop=1e-3,
            dt=1e-5,
        )
        self.assertEqual(source_conflict["status"], "inconsistent")
        self.assertEqual(source_conflict["time_points"], [])

        # Ideal step across an ideal capacitor demands an impulse; reject it
        # instead of returning a discontinuous voltage with fake precision.
        impulsive = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], "STEP(0 5 0 0)"),
                ("C1", ["in", "0"], "1u"),
            ],
            t_stop=1e-3,
            dt=1e-5,
        )
        self.assertEqual(impulsive["status"], "inconsistent")
        self.assertEqual(impulsive["node_voltages"], {})
        self.assertIn(
            "ideal_source_capacitor_conflict",
            {issue["code"] for issue in impulsive["issues"]},
        )
        json.dumps(impulsive, allow_nan=False)

        # Finite-rise ideal source across a capacitor is continuous and valid.
        ramp = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], "STEP(0 5 0 1e-6)"),
                ("C1", ["in", "0"], "1u"),
            ],
            t_stop=10e-6,
            dt=1e-6,
            output="in",
        )
        self.assertEqual(ramp["status"], "solved")
        self.assertAlmostEqual(ramp["output_voltage"][-1], 5.0, places=6)

        invalid_ic = solve_linear_transient(
            rows=[("V1", ["in", "0"], "1"), ("R1", ["in", "0"], "1k")],
            t_stop=1e-3,
            dt=1e-5,
            initial_conditions={"unknown": 1.0},
        )
        self.assertEqual(invalid_ic["status"], "invalid")

    def test_adaptive_timestep_respects_accuracy_and_resource_limits(self):
        tau = 1e-3
        rows = [
            ("V1", ["in", "0"], "STEP(0 5 0 0)"),
            ("R1", ["in", "out"], "1k"),
            ("C1", ["out", "0"], "1u"),
        ]
        fixed = solve_linear_transient(
            rows=rows, t_stop=5 * tau, dt=tau / 200, output="out"
        )
        adaptive = solve_linear_transient(
            rows=rows,
            t_stop=5 * tau,
            dt=tau / 20,
            output="out",
            adaptive=True,
            method="trapezoidal",
            rtol=1e-4,
            atol=1e-7,
        )
        self.assertEqual(adaptive["status"], "solved")
        self.assertTrue(adaptive["adaptive"])
        self.assertLess(adaptive["conditions"]["steps_rejected"], 50)
        self.assertLess(adaptive["point_count"], 200)
        analytic = [5.0 * (1.0 - math.exp(-t / tau)) for t in adaptive["time_points"]]
        self.assertLess(
            max(abs(a - b) for a, b in zip(adaptive["output_voltage"], analytic)),
            0.05,
        )
        self.assertAlmostEqual(adaptive["output_voltage"][-1], fixed["output_voltage"][-1], delta=0.05)
        json.dumps(adaptive, allow_nan=False)

        # Uncontrolled sample counts are refused explicitly.
        limited = solve_linear_transient(
            rows=rows, t_stop=1.0, dt=1e-6, output="out", max_steps=500
        )
        self.assertEqual(limited["status"], "resource_limit")
        self.assertEqual(limited["time_points"], [])
        self.assertTrue(limited["issues"])
        # Auto timestep still bounded when limits are small.
        auto_limited = solve_linear_transient(
            rows=rows, t_stop=1.0, output="out", max_points=51, max_steps=50
        )
        self.assertEqual(auto_limited["status"], "solved")
        self.assertLessEqual(auto_limited["point_count"], 51)
        self.assertTrue(any("timestep" in w.lower() for w in auto_limited["warnings"]))

        # Adaptive with explicit grid is explicitly rejected, not silently mixed.
        incompatible = solve_linear_transient(
            rows=rows,
            time_points=[0.0, 1e-4, 2e-4],
            adaptive=True,
            output="out",
        )
        self.assertEqual(incompatible["status"], "invalid")

    def test_unsupported_nonlinear_and_validation_errors(self):
        for device in (
            ("D1", ["in", "0"], "D1N4148"),
            ("Q1", ["in", "b", "0"], "QNPN"),
            ("M1", ["in", "g", "0", "0"], "MNMOS"),
        ):
            with self.subTest(device=device[0]):
                result = solve_linear_transient(
                    rows=[("V1", ["in", "0"], "1"), device],
                    t_stop=1e-3,
                    dt=1e-5,
                )
                self.assertEqual(result["status"], "unsupported")
                self.assertFalse(result["supported"])
                self.assertFalse(result["consistent"])
                self.assertIn(device[0], result["unsupported_components"])
                self.assertEqual(result["time_points"], [])
                self.assertEqual(result["node_voltages"], {})
                json.dumps(result, allow_nan=False)
        unsupported_waveform = solve_linear_transient(
            rows=[
                ("V1", ["in", "0"], "EXP(0 1 1m 1m)"),
                ("R1", ["in", "0"], "1k"),
            ],
            t_stop=1e-3,
            dt=1e-5,
        )
        self.assertEqual(unsupported_waveform["status"], "unsupported")
        self.assertIn("V1", unsupported_waveform["unsupported_components"])

        malformed_cases = [
            [("V1", ["in", "0"], "1"), None],
            [("V1", ["in"], "1")],
            [("V1", ["in", "0"], "1"), ("v1", ["in", "0"], "2")],
            [("V1", ["in", ""], "1")],
            [("V1", ["in", "0"], float("nan"))],
            [("V1", ["in", "0"], "1"), ("R1", ["in", "0"], "inf")],
            [("V1", ["in", "0"], "PULSE(0 1 0 1 2 3 4 5)")],
            [("V1", ["in", "n"], "1"), ("R1", ["in", "n"], "1k")],
        ]
        for rows in malformed_cases:
            with self.subTest(rows=repr(rows)[:80]):
                result = solve_linear_transient(
                    rows=rows, t_stop=1e-3, dt=1e-5
                )
                self.assertEqual(result["status"], "invalid")
                self.assertFalse(result["supported"])
                self.assertEqual(result["time_points"], [])
                self.assertTrue(result["issues"])
                json.dumps(result, allow_nan=False)

        invalid_method = solve_linear_transient(
            rows=[("V1", ["in", "0"], "1"), ("R1", ["in", "0"], "1k")],
            t_stop=1e-3,
            dt=1e-5,
            method="explicit_rk4",
        )
        self.assertEqual(invalid_method["status"], "invalid")
        missing_time = solve_linear_transient(
            rows=[("V1", ["in", "0"], "1"), ("R1", ["in", "0"], "1k")]
        )
        self.assertEqual(missing_time["status"], "invalid")


class TransientMetricsTests(SimpleTestCase):
    def test_direct_metric_helpers_on_synthetic_waveforms(self):
        tau = 1e-3
        final = 4.0
        times = [5 * tau * k / 400 for k in range(401)]
        values = [final * (1 - math.exp(-t / tau)) for t in times]
        tc = estimate_time_constant(times, values, final=final)
        self.assertAlmostEqual(tc, tau, delta=tau * 0.02)
        rise = estimate_rise_time(times, values, final=final)
        self.assertAlmostEqual(rise, tau * math.log(9.0), delta=tau * 0.05)
        settle = estimate_settling_time(times, values, final=final, tolerance=0.02)
        self.assertAlmostEqual(settle, tau * math.log(50.0), delta=tau * 0.05)
        overshoot = estimate_peak_overshoot(times, values, final=final)
        self.assertAlmostEqual(overshoot, 0.0, places=9)
        self.assertIsNone(estimate_damping_ratio(times, values, final=final))
        self.assertIsNone(estimate_ringing_frequency(times, values, final=final))
        tail_count = max(1, int(math.ceil(len(values) * 0.1)))
        expected_error = abs(sum(values[-tail_count:]) / tail_count - final)
        self.assertAlmostEqual(
            estimate_steady_state_error(times, values, final),
            expected_error,
            places=12,
        )
        # Downward step fall time.
        fall_values = [final * math.exp(-t / tau) for t in times]
        fall = estimate_fall_time(times, fall_values, final=0.0)
        self.assertAlmostEqual(fall, tau * math.log(9.0), delta=tau * 0.05)

    def test_metrics_gating_for_sine_dc_and_pulse(self):
        time_points = [1e-3 * k / 200 for k in range(201)]
        sine_values = [math.sin(2 * math.pi * 100 * t) for t in time_points]
        sine_metrics = analyze_waveform(
            time_points,
            sine_values,
            excitation={"source_kinds": {"V1": {"kind": "sine"}}},
        )
        self.assertFalse(sine_metrics["step_like"])
        self.assertIsNone(sine_metrics["rise_time_s"])
        self.assertIsNone(sine_metrics["damping_ratio"])
        self.assertIsNone(sine_metrics["ringing_frequency_hz"])
        self.assertIn("step_metrics", sine_metrics["reasons"])

        dc_metrics = analyze_waveform(
            time_points,
            [2.0 for _ in time_points],
            excitation={"source_kinds": {"V1": {"kind": "dc"}}},
        )
        self.assertFalse(dc_metrics["applicable"])
        self.assertIsNone(dc_metrics["rise_time_s"])

        # Pulse metrics compute rise/fall only when edges are resolvable.
        pulse_times = [10e-3 * k / 1000 for k in range(1001)]
        pulse_values = [
            2.0
            * (
                1.0 if 1e-3 <= t < 4e-3 else 0.0
            )
            for t in pulse_times
        ]
        pulse_metrics = analyze_waveform(
            pulse_times,
            pulse_values,
            excitation={"source_kinds": {"V1": {"kind": "pulse"}}},
        )
        self.assertTrue(pulse_metrics["applicable"])
        self.assertIsNotNone(pulse_metrics["rise_time_s"])
        self.assertIsNotNone(pulse_metrics["fall_time_s"])
        self.assertIsNone(pulse_metrics["damping_ratio"])
        json.dumps(pulse_metrics, allow_nan=False)

    def test_metrics_on_full_transient_results_and_invalid(self):
        tau = 1e-3
        rows = [
            ("V1", ["in", "0"], "STEP(0 5 0 0)"),
            ("R1", ["in", "out"], "1k"),
            ("C1", ["out", "0"], "1u"),
        ]
        result = solve_linear_transient(
            rows=rows,
            t_stop=7 * tau,
            dt=tau / 100,
            output="out",
        )
        metrics = compute_transient_metrics(result, reference_final=5.0)
        self.assertEqual(metrics["circuit_kind"], "rc")
        self.assertAlmostEqual(metrics["rc_time_constant_s"], tau, delta=tau * 0.02)
        self.assertAlmostEqual(metrics["time_constant_s"], metrics["rc_time_constant_s"])
        self.assertIsNone(metrics["rl_time_constant_s"])
        self.assertIsNotNone(metrics["rise_time_s"])
        self.assertIsNotNone(metrics["settling_time_s"])
        self.assertLess(metrics["steady_state_error"], 0.1)
        self.assertGreaterEqual(metrics["energy_conservation_relative_error"], 0.0)
        json.dumps(metrics, allow_nan=False)
        invalid = compute_transient_metrics({"status": "unsupported"})
        self.assertEqual(invalid["status"], "invalid")
        self.assertFalse(invalid["applicable"])
        missing_output = compute_transient_metrics(result, output="not_a_node")
        self.assertEqual(missing_output["status"], "invalid")


class TransientBenchmarkSmokeTests(SimpleTestCase):
    def test_benchmark_deterministic_and_ngspice_smoke(self):
        from tools import transient_validation_bench as bench

        first = bench.generate_variations(count=1000, seed=5)
        second = bench.generate_variations(count=1000, seed=5)
        self.assertGreaterEqual(len(first), 1000)
        self.assertEqual(
            [(v["id"], v["netlist"], v["time_points"]) for v in first],
            [(v["id"], v["netlist"], v["time_points"]) for v in second],
        )
        self.assertEqual(set(v["family"] for v in first), set(bench.FAMILIES))
        subset = []
        for family in bench.FAMILIES:
            subset.extend([v for v in first if v["family"] == family][:2])
        report = bench.evaluate(
            subset,
            seed=5,
            count=len(subset),
            ngspice_samples=3,
            chunk_size=8,
        )
        analytic = report["analytic_comparison"]
        self.assertEqual(analytic["failed_variations"], 0)
        self.assertGreater(analytic["solved_variations"], 0)
        self.assertLess(analytic["voltage_error"]["normalized_pooled"]["max"], 0.1)
        self.assertLess(analytic["current_error"]["normalized_pooled"]["max"], 0.2)
        self.assertLess(analytic["kcl_max_residual"]["max"], 1e-8)
        self.assertLess(analytic["kvl_max_residual"]["max"], 1e-7)
        self.assertGreater(
            analytic["time_constant_relative_error"]["all"]["count"], 0
        )
        self.assertLess(
            analytic["time_constant_relative_error"]["all"]["max"], 0.05
        )
        self.assertLess(
            analytic["overshoot"]["underdamped_absolute_percent_error"]["max"],
            2.0,
        )
        self.assertGreater(analytic["sine"]["magnitude_abs_error"]["count"], 0)
        self.assertLess(analytic["sine"]["magnitude_abs_error"]["max"], 0.01)
        self.assertLess(analytic["sine"]["phase_deg_error"]["max"], 0.5)
        ng = report["ngspice_comparison"]
        self.assertGreaterEqual(ng["representative_successful"], 3)
        self.assertEqual(ng["representative_failed"], 0)
        self.assertGreater(ng["metrics"]["solver_voltage_mae"]["count"], 0)
        self.assertLess(ng["metrics"]["solver_voltage_normalized_max"]["max"], 0.05)
        self.assertLess(ng["metrics"]["solver_current_normalized_max"]["max"], 0.15)
        text = bench.format_report(report)
        self.assertIn("Independent transient validation benchmark", text)
        self.assertIn("stiff single-pole ringing probe", text)
        self.assertIn("RLC numerical damping probe", text)
        json.dumps(report, allow_nan=False)

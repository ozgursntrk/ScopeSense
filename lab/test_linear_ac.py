"""Tests for the independent complex AC MNA solver and AC validation bench."""

import json
import math

from django.test import SimpleTestCase

from .linear_ac import (
    ac_solve,
    ac_sweep,
    phasor_to_complex,
    solve_ac,
    solve_ac_linear,
    sweep_ac_linear,
)


def mag_phase(phasor):
    return phasor["magnitude"], phasor["phase_deg"]


def angle_diff(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


class LinearACTests(SimpleTestCase):
    def test_rc_low_pass_transfer_impedance_power_and_kcl(self):
        r, c = 1000.0, 1e-6
        fc = 1.0 / (2.0 * math.pi * r * c)
        net = f"V1 in 0 1\nR1 in out {r}\nC1 out 0 {c}"
        result = solve_ac_linear(net, fc, source="V1", output="out")
        self.assertEqual(result["status"], "solved")
        self.assertTrue(result["supported"])
        self.assertTrue(result["consistent"])
        self.assertEqual(result["schema"], "scopesense.ac_mna/1")
        self.assertFalse(result["dc_fallback_used"])
        self.assertAlmostEqual(result["frequency_hz"], fc)
        # Source node voltage is 1 V phasor.
        self.assertAlmostEqual(result["node_voltages"]["in"]["magnitude"], 1.0, places=12)
        self.assertAlmostEqual(result["node_voltages"]["in"]["phase_deg"], 0.0, places=10)
        # At cutoff |H| = 1/sqrt(2), phase = -45 deg, gain = -3.0103 dB.
        self.assertAlmostEqual(result["magnitude"], 1.0 / math.sqrt(2.0), places=12)
        self.assertAlmostEqual(result["gain_db"], -3.0102999566, places=6)
        self.assertAlmostEqual(result["phase_deg"], -45.0, places=6)
        tf = result["transfer_function"]
        self.assertEqual(tf["input_source"], "V1")
        self.assertTrue(tf["phase_valid"])
        self.assertAlmostEqual(tf["magnitude"], 1.0 / math.sqrt(2.0), places=12)
        self.assertAlmostEqual(tf["phase_deg"], -45.0, places=6)
        # Input impedance is R + 1/(j w C) = R - j R at cutoff.
        zin = result["input_impedance"]
        self.assertAlmostEqual(zin["resistance"], r, places=6)
        self.assertAlmostEqual(zin["reactance"], -r, places=6)
        self.assertAlmostEqual(zin["magnitude"], r * math.sqrt(2.0), places=5)
        self.assertAlmostEqual(zin["phase_deg"], -45.0, places=5)
        # Branch currents, complex power balance, KCL.
        vin = phasor_to_complex(result["node_voltages"]["in"])
        vout = phasor_to_complex(result["node_voltages"]["out"])
        self.assertAlmostEqual(
            abs(phasor_to_complex(result["branch_currents"]["R1"]) - (vin - vout) / r),
            0.0,
            places=12,
        )
        self.assertLess(result["kcl_max_residual"], 1e-10)
        self.assertLess(result["power_balance_error"], 1e-10)
        resistor_power = result["complex_powers"]["R1"]
        self.assertGreater(resistor_power["real"], 0.0)
        self.assertAlmostEqual(resistor_power["imag"], 0.0, places=12)
        expected_pr = 0.5 * (abs(vin - vout) ** 2) / r
        self.assertAlmostEqual(resistor_power["real"], expected_pr, places=10)
        self.assertEqual(set(result["complex_powers"]), {"V1", "R1", "C1"})
        json.dumps(result, allow_nan=False)

    def test_parallel_rlc_resonance_and_input_impedance(self):
        r, lval, c = 1000.0, 1e-3, 1e-6
        f0 = 1.0 / (2.0 * math.pi * math.sqrt(lval * c))
        net = f"I1 0 out 1\nR1 out 0 {r}\nL1 out 0 {lval}\nC1 out 0 {c}"
        result = solve_ac_linear(net, f0, source="I1", output="out")
        self.assertEqual(result["status"], "solved")
        # At parallel resonance the LC susceptances cancel and Z = R.
        self.assertAlmostEqual(result["magnitude"], r, places=5)
        self.assertAlmostEqual(result["phase_deg"], 0.0, places=5)
        self.assertAlmostEqual(
            result["branch_currents"]["R1"]["magnitude"], 1.0, places=9
        )
        self.assertAlmostEqual(result["input_impedance"]["resistance"], r, places=5)
        self.assertAlmostEqual(result["input_impedance"]["reactance"], 0.0, places=4)
        self.assertLess(result["kcl_max_residual"], 1e-9)
        self.assertLess(result["power_balance_error"], 1e-9)
        # Inductor and capacitor complex powers are reactive and cancel.
        s_l = result["complex_powers"]["L1"]
        s_c = result["complex_powers"]["C1"]
        self.assertGreater(s_l["imag"], 0.0)
        self.assertLess(s_c["imag"], 0.0)
        self.assertAlmostEqual(s_l["imag"] + s_c["imag"], 0.0, places=5)

    def test_series_rlc_notch_wien_and_twin_t(self):
        r, lval, c = 100.0, 1e-3, 1e-6
        f0 = 1.0 / (2.0 * math.pi * math.sqrt(lval * c))
        series = solve_ac_linear(
            f"V1 in 0 1\nL1 in n1 {lval}\nC1 n1 out {c}\nR1 out 0 {r}",
            f0,
            source="V1",
            output="out",
        )
        self.assertEqual(series["status"], "solved")
        # Series resonance: Z = R, output across R equals input.
        self.assertAlmostEqual(series["output_voltage"]["magnitude"], 1.0, places=9)
        self.assertAlmostEqual(series["output_voltage"]["phase_deg"], 0.0, places=6)

        notch = solve_ac_linear(
            f"V1 in 0 2\nR1 in out {r}\nL1 out n1 {lval}\nC1 n1 0 {c}",
            f0,
            source="V1",
            output="out",
        )
        self.assertEqual(notch["status"], "solved")
        self.assertLess(notch["output_voltage"]["magnitude"], 1e-9)
        self.assertIsNone(notch["transfer_function"]["phase_deg"])
        self.assertFalse(notch["transfer_function"]["phase_valid"])

        wien_r, wien_c = 10e3, 10e-9
        wien_f = 1.0 / (2.0 * math.pi * wien_r * wien_c)
        wien = solve_ac_linear(
            f"V1 in 0 1\nR1 in n1 {wien_r}\nC1 n1 out {wien_c}\n"
            f"R2 out 0 {wien_r}\nC2 out 0 {wien_c}",
            wien_f,
            source="V1",
            output="out",
        )
        self.assertEqual(wien["status"], "solved")
        self.assertAlmostEqual(wien["magnitude"], 1.0 / 3.0, places=9)
        self.assertAlmostEqual(wien["phase_deg"], 0.0, places=5)

        twin = solve_ac_linear(
            f"V1 in 0 1\nR1 in a {wien_r}\nR2 a out {wien_r}\nC3 a 0 {2 * wien_c}\n"
            f"C1 in b {wien_c}\nC2 b out {wien_c}\nR3 b 0 {wien_r / 2}",
            wien_f,
            source="V1",
            output="out",
        )
        self.assertEqual(twin["status"], "solved")
        self.assertLess(twin["output_voltage"]["magnitude"], 1e-9)
        self.assertIsNone(twin["phase_deg"])

    def test_zero_ohm_resistor_link_is_linear_ac_short(self):
        net = "V1 in 0 1\nR0 in out 0\nR1 out 0 1k"
        result = solve_ac_linear(net, 1000, source="V1", output="out")
        self.assertEqual(result["status"], "solved")
        self.assertAlmostEqual(result["output_voltage"]["magnitude"], 1.0, places=9)
        self.assertAlmostEqual(result["branch_currents"]["R0"]["magnitude"], 1e-3, places=9)
        self.assertAlmostEqual(result["branch_currents"]["R1"]["magnitude"], 1e-3, places=9)
        self.assertLess(result["kcl_max_residual"], 1e-10)
        json.dumps(result, allow_nan=False)

    def test_controlled_sources_and_coupled_feedback(self):
        # Non-inverting VCVS amplifier with finite gain and feedback divider.
        a, rg, rf, rl = 10.0, 1e3, 9e3, 2e3
        net = (
            f"V1 in 0 1\nE1 out 0 in fb {a}\nRG fb 0 {rg}\n"
            f"RF out fb {rf}\nRL out 0 {rl}"
        )
        result = solve_ac_linear(net, 1000, source="V1", output="out")
        self.assertEqual(result["status"], "solved")
        beta = rg / (rg + rf)
        expected = a / (1.0 + a * beta)
        self.assertAlmostEqual(result["transfer_function"]["magnitude"], expected, places=9)
        self.assertAlmostEqual(result["branch_currents"]["RL"]["magnitude"], expected / rl, places=9)
        self.assertEqual(result["transfer_function"]["phase_deg"], 0.0)

        # Inverting VCVS amplifier.
        a, rin, rf, rl = 20.0, 1e3, 10e3, 2e3
        inv = (
            f"V1 in 0 1\nE1 out 0 0 minus {a}\nR1 in minus {rin}\n"
            f"RF out minus {rf}\nRL out 0 {rl}"
        )
        inv_res = solve_ac_linear(inv, 1000, source="V1", output="out")
        self.assertEqual(inv_res["status"], "solved")
        expected_inv = -a * rf / (rin + rf + a * rin)
        self.assertAlmostEqual(inv_res["transfer_function"]["real"], expected_inv, places=9)
        self.assertAlmostEqual(abs(inv_res["phase_deg"]), 180.0, places=5)
        self.assertLess(inv_res["kcl_max_residual"], 1e-9)

        # Coupled feedback network with two VCVS blocks and RC feedback.
        r_in, r_f, c_f, a1, a2 = 2e3, 5e3, 10e-9, 5.0, -4.0
        coupled = (
            f"V1 in 0 1\nRIN in e {r_in}\nRF out2 e {r_f}\nCF out2 e {c_f}\n"
            f"E1 out1 0 e 0 {a1}\nE2 out2 0 out1 0 {a2}\nRL out2 0 1k"
        )
        freq = 20e3
        c_res = solve_ac_linear(coupled, freq, source="V1", output="out2")
        self.assertEqual(c_res["status"], "solved")
        w = 2 * math.pi * freq
        h_open = a1 * a2
        denom = 1 + (r_in / r_f) * (1 - h_open) + 1j * w * r_in * c_f * (1 - h_open)
        expected_h = h_open / denom
        self.assertAlmostEqual(
            abs(phasor_to_complex(c_res["transfer_function"]) - expected_h), 0.0, places=8
        )
        self.assertLess(c_res["kcl_max_residual"], 1e-9)
        self.assertLess(c_res["power_balance_error"], 1e-9)

    def test_sweep_logarithmic_explicit_and_phase_near_zero_policy(self):
        net = "V1 in 0 1\nR1 in out 1k\nC1 out 0 1u"
        sweep = sweep_ac_linear(
            net,
            f_start=10.0,
            f_stop=1e5,
            points_per_decade=10,
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        self.assertEqual(sweep["status"], "solved")
        self.assertEqual(sweep["analysis"], "ac_frequency_sweep")
        self.assertEqual(sweep["sweep_type"], "logarithmic")
        freqs = sweep["frequencies_hz"]
        self.assertEqual(len(freqs), 41)
        self.assertAlmostEqual(freqs[0], 10.0, places=9)
        self.assertAlmostEqual(freqs[-1], 1e5, places=6)
        self.assertAlmostEqual(freqs[1] / freqs[0], 10 ** 0.1, places=6)
        self.assertTrue(all(p["status"] == "solved" for p in sweep["points"]))
        self.assertEqual(len(sweep["magnitudes"]), len(freqs))
        self.assertEqual(len(sweep["gains_db"]), len(freqs))
        self.assertEqual(len(sweep["phases_deg"]), len(freqs))
        self.assertGreater(sweep["gains_db"][0], sweep["gains_db"][-1])
        self.assertIn("sweep", json.dumps(sweep, allow_nan=False).lower())

        explicit = sweep_ac_linear(
            net,
            frequencies=[100.0, 159.154943, 1000.0],
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        self.assertEqual(explicit["sweep_type"], "explicit")
        self.assertEqual(explicit["frequency_count"], 3)
        self.assertEqual(len(explicit["points"]), 3)
        cutoff_point = explicit["points"][1]
        self.assertAlmostEqual(cutoff_point["phase_deg"], -45.0, places=4)
        self.assertEqual(ac_sweep, sweep_ac_linear)
        self.assertEqual(ac_solve, solve_ac_linear)
        self.assertEqual(solve_ac, solve_ac_linear)

        # Notch magnitude near zero yields undefined phase, not arbitrary noise.
        notch_net = (
            "V1 in 0 1\nR1 in out 100\nL1 out n1 1e-3\nC1 n1 0 1e-6"
        )
        f0 = 1.0 / (2.0 * math.pi * math.sqrt(1e-3 * 1e-6))
        notch = solve_ac_linear(notch_net, f0, source="V1", output="out")
        self.assertLess(notch["magnitude"], 1e-9)
        self.assertIsNone(notch["phase_deg"])
        self.assertIsNone(notch["output_voltage"]["phase_deg"])

    def test_source_phasor_override_small_signal_and_polarity(self):
        net = "V1 in 0 0\nVCC vcc 0 12\nR1 in out 1k\nC1 out 0 1u"
        # Small-signal config: only V1 is driven with amplitude/phase; VCC is AC ground.
        result = solve_ac_linear(
            net,
            1000,
            config={"source": "V1", "output": "out", "amplitude": 2.0},
        )
        self.assertEqual(result["status"], "solved")
        # Input amplitude 2 instead of 1 scales output magnitude by 2.
        baseline = solve_ac_linear(
            "V1 in 0 0\nVCC vcc 0 12\nR1 in out 1k\nC1 out 0 1u",
            1000,
            config={"source": "V1", "output": "out"},
        )
        self.assertAlmostEqual(result["magnitude"], 2.0 * baseline["magnitude"], places=9)
        self.assertEqual(mag_phase(result["source_phasors"]["VCC"])[0], 0.0)
        self.assertAlmostEqual(result["source_phasors"]["V1"]["real"], 2.0)
        # Explicit phase override rotates the output phasor.
        rotated = solve_ac_linear(
            net,
            1000,
            source="V1",
            output="out",
            source_phasors={"V1": {"magnitude": 1.0, "phase_deg": 90.0}},
        )
        self.assertEqual(rotated["status"], "solved")
        self.assertAlmostEqual(rotated["output_voltage"]["phase_deg"], 90.0 + baseline["phase_deg"], places=6)
        self.assertAlmostEqual(rotated["source_phasors"]["V1"]["real"], 0.0, places=12)
        self.assertAlmostEqual(rotated["source_phasors"]["V1"]["imag"], 1.0, places=12)
        # Reversed voltage source orientation flips the output phase by 180 degrees.
        reversed_net = "V1 0 in 1\nR1 in out 1k\nC1 out 0 1u"
        reversed_result = solve_ac_linear(
            reversed_net, 1000, source="V1", output="out"
        )
        self.assertEqual(reversed_result["status"], "solved")
        normal = solve_ac_linear(
            "V1 in 0 1\nR1 in out 1k\nC1 out 0 1u",
            1000,
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        self.assertAlmostEqual(
            angle_diff(reversed_result["phase_deg"], normal["phase_deg"]),
            180.0,
            places=5,
        )
        # Input impedance is independent of source-row terminal orientation.
        self.assertAlmostEqual(
            reversed_result["input_impedance"]["resistance"], 1000.0, places=6
        )
        self.assertAlmostEqual(
            reversed_result["input_impedance"]["reactance"],
            -1.0 / (2.0 * math.pi * 1000.0 * 1e-6),
            places=3,
        )
        # Complex source values are accepted on V/I rows only.
        complex_rows = solve_ac_linear(
            rows=[
                ("V1", ["in", "0"], 1 + 1j),
                ("R1", ["in", "out"], "1k"),
                ("C1", ["out", "0"], "1u"),
            ],
            frequency=1000,
            source="V1",
            output="out",
            include_input_impedance=False,
            source_phasors={"V1": 1 + 1j},
        )
        self.assertEqual(complex_rows["status"], "solved")

    def test_ac_benchmark_independent_math_and_ngspice_smoke(self):
        from tools import ac_validation_bench as bench

        first = bench.generate_variations(count=1000, seed=7)
        second = bench.generate_variations(count=1000, seed=7)
        self.assertGreaterEqual(len(first), 1000)
        self.assertEqual(
            [(v["id"], v["netlist"], v["frequencies"]) for v in first],
            [(v["id"], v["netlist"], v["frequencies"]) for v in second],
        )
        self.assertEqual(set(v["family"] for v in first), set(bench.FAMILIES))
        report = bench.evaluate(first, seed=7, count=1000, ngspice_samples=3)
        self.assertEqual(report["total"], 1000)
        analytic = report["analytic_comparison"]
        self.assertGreaterEqual(analytic["solver_points"], 1000)
        self.assertEqual(analytic["failed_points"], [])
        self.assertLess(analytic["magnitude_abs_error"]["max"], 1e-6)
        self.assertLess(analytic["phase_deg_error"]["max"], 1e-4)
        self.assertLess(analytic["current_abs_error"]["max"], 1e-6)
        self.assertLess(analytic["kcl_max_residual"]["max"], 1e-6)
        ng = report["ngspice_comparison"]
        self.assertEqual(ng["representative_successful"], 3)
        self.assertEqual(ng["failures"], [])
        self.assertLess(ng["solver_vs_ngspice"]["magnitude_abs_error"]["max"], 1e-5)
        self.assertLess(ng["solver_vs_ngspice"]["current_abs_error"]["max"], 1e-5)
        self.assertLess(ng["solver_vs_ngspice"]["kcl_max_residual"]["max"], 1e-5)
        text = bench.format_report(report)
        self.assertIn("ngspice representative sweep comparison", text)
        self.assertIn("Feature frequency relative errors", text)
        self.assertIn("resonance peak", text)
        self.assertIn("-3 dB cutoff", text)

    def test_phasor_conversion_helper(self):
        self.assertEqual(phasor_to_complex({"real": 1.0, "imag": -2.0}), 1 - 2j)
        self.assertEqual(phasor_to_complex([3.0, 4.0]), 3 + 4j)
        self.assertEqual(phasor_to_complex(2.5), 2.5 + 0j)
        self.assertIsNone(phasor_to_complex({"real": None, "imag": 0.0}))

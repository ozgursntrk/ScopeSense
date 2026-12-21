"""Solver input validation, numerical stability and JSON-contract tests."""

import json
import math

from django.test import SimpleTestCase

from .linear_ac import phasor_to_complex, solve_ac_linear, sweep_ac_linear
from .linear_mna import solve_linear_dc

BASE_ROWS = [("V1", ["a", "0"], "5"), ("R1", ["a", "0"], "1k")]


class SolverInputValidationTests(SimpleTestCase):
    def test_reported_rows_validation_cases_are_rejected(self):
        cases = [
            ("None row", BASE_ROWS + [None], "invalid_row"),
            ("short pin list", BASE_ROWS + [("R2", ["a"], "1k")], "invalid_pin_count"),
            ("duplicate id", BASE_ROWS + [("R1", ["a", "0"], "2k")], "duplicate_component"),
            ("duplicate case id", BASE_ROWS + [("r1", ["a", "0"], "2k")], "duplicate_component"),
            ("extra pins", BASE_ROWS + [("R2", ["a", "0", "b"], "1k")], "invalid_pin_count"),
            ("missing value field", BASE_ROWS + [("R2", ["a", "0"])], "invalid_row"),
        ]
        for label, rows, expected_code in cases:
            with self.subTest(label=label):
                result = solve_linear_dc(rows=rows)
                self.assertEqual(result["status"], "invalid")
                self.assertFalse(result["supported"])
                self.assertFalse(result["consistent"])
                self.assertEqual(result["node_voltages"], {})
                self.assertTrue(result["issues"])
                self.assertIn(expected_code, {i["code"] for i in result["issues"]})
                self.assertTrue(result["warnings"])

    def test_malformed_rows_collection_errors_do_not_crash(self):
        malformed_inputs = [
            "not-a-rows-list",
            {"V1": ["a", "0", "5"]},
            [],
            [("V1", "a0", "5")],
            [("V1", ["a", ""], "5")],
            [("V1", ["a", " "], "5")],
            [("V1", ["a", "node with space"], "5")],
            [("V1", ["a", "x" * 21], "5")],
            [("V1", ["a", "bad-node"], "5")],
            [("1V", ["a", "0"], "5")],
            [("R", ["a", "0"], "1k")],
            [("X1", [], "1")],
            [("R1", ["a", "b"], "1k")],  # no ground
            [("Q1", ["a", "b"], "QNPN"), ("R1", ["a", "0"], "1k")],
            [("M1", ["a", "b", "0"], "MN"), ("R1", ["a", "0"], "1k")],
            [("E1", ["a", "0", "b"], "2"), ("R1", ["a", "0"], "1k")],
            [("D1", ["a", "0", "b"], "DGEN"), ("R1", ["a", "0"], "1k")],
            [("R1", ["a", "0"], "1k", "extra")],
        ]
        for rows in malformed_inputs:
            with self.subTest(rows=repr(rows)[:70]):
                result = solve_linear_dc(rows=rows)
                self.assertIn(result["status"], {"invalid", "unsupported"})
                self.assertFalse(result["supported"])
                self.assertEqual(result["node_voltages"], {})
                self.assertTrue(result["issues"] or result["reasons"])

    def test_nonfinite_missing_and_unsupported_values(self):
        nonfinite = [
            ("nan float", ("R2", ["a", "0"], float("nan"))),
            ("inf float", ("R2", ["a", "0"], float("inf"))),
            ("-inf float", ("R2", ["a", "0"], float("-inf"))),
            ("nan string", ("R2", ["a", "0"], "nan")),
            ("inf string", ("R2", ["a", "0"], "inf")),
            ("Infinity string", ("R2", ["a", "0"], "Infinity")),
        ]
        for label, row in nonfinite:
            with self.subTest(label=label):
                result = solve_linear_dc(rows=BASE_ROWS + [row])
                self.assertEqual(result["status"], "invalid")
                self.assertFalse(result["supported"])
                self.assertIn("invalid_value", {i["code"] for i in result["issues"]})

        for value in ("?", "", None):
            result = solve_linear_dc(rows=BASE_ROWS + [("R2", ["a", "0"], value)])
            self.assertEqual(result["status"], "unsupported")
            self.assertFalse(result["supported"])
            self.assertEqual(result["node_voltages"], {})
            self.assertTrue(any("missing or invalid value" in r for r in result["reasons"]))

        complex_dc = solve_linear_dc(rows=BASE_ROWS + [("R2", ["a", "0"], 1 + 2j)])
        self.assertEqual(complex_dc["status"], "invalid")
        self.assertIn("invalid_value", {i["code"] for i in complex_dc["issues"]})

        for name, kind, pins, value in [
            ("D1", "D", ["a", "0"], "DGEN"),
            ("Q1", "Q", ["a", "b", "0"], "QNPN"),
            ("M1", "M", ["a", "b", "0", "0"], "MN"),
            ("X1", "X", ["a", "0"], "1"),
        ]:
            with self.subTest(name=name):
                result = solve_linear_dc(rows=BASE_ROWS + [(name, pins, value)])
                self.assertEqual(result["status"], "unsupported")
                self.assertFalse(result["supported"])
                self.assertIn(name, result["unsupported_components"])
                self.assertEqual(result["node_voltages"], {})

        missing_nonlinear = solve_linear_dc(rows=BASE_ROWS + [("Q1", ["a", "b", "0"], "?")])
        self.assertEqual(missing_nonlinear["status"], "invalid")
        self.assertIn("missing_value", {i["code"] for i in missing_nonlinear["issues"]})

        for label, row in [
            ("negative resistor", ("R2", ["a", "0"], "-1k")),
            ("zero capacitor", ("C1", ["a", "0"], "0")),
            ("negative inductor", ("L1", ["a", "0"], "-1m")),
            ("missing VCVS gain", ("E1", ["b", "0", "a", "0"], "?")),
        ]:
            with self.subTest(label=label):
                result = solve_linear_dc(rows=BASE_ROWS + [row])
                self.assertEqual(result["status"], "unsupported")
                self.assertFalse(result["supported"])
                self.assertEqual(result["node_voltages"], {})
                self.assertTrue(result["reasons"])

        too_many = BASE_ROWS + [(f"R{i}", ["a", "0"], "1k") for i in range(2, 46)]
        self.assertEqual(solve_linear_dc(rows=too_many)["status"], "invalid")

    def test_valid_rows_case_normalization_and_no_silent_fix(self):
        result = solve_linear_dc(rows=[("v1", ["A", "0"], "5"), ("r1", ["A", "0"], "1k")])
        self.assertEqual(result["status"], "solved")
        self.assertAlmostEqual(result["node_voltages"]["a"], 5.0, places=9)
        self.assertAlmostEqual(result["branch_currents"]["R1"], 5e-3, places=12)
        # Extra pin fields that were previously ignored must not solve.
        bad = solve_linear_dc(rows=BASE_ROWS + [("R2", ["a", "0", "b"], "1k")])
        self.assertEqual(bad["status"], "invalid")
        self.assertNotIn("R2", [k for k in bad["branch_currents"]])

    def test_linear_ac_uses_same_strict_rows_validation(self):
        probes = [
            BASE_ROWS + [None],
            BASE_ROWS + [("R1", ["a", "0"], "2k")],
            BASE_ROWS + [("R2", ["a"], "1k")],
            BASE_ROWS + [("R2", ["a", "0", "b"], "1k")],
            BASE_ROWS + [("R2", ["a", "0"], float("nan"))],
            BASE_ROWS + [("R2", ["a", "0"], "inf")],
            BASE_ROWS + [("R2", ["a", "0"], 1 + 1j)],
        ]
        for rows in probes:
            with self.subTest(rows=repr(rows)[:80]):
                result = solve_ac_linear(rows=rows, frequency=1000)
                self.assertEqual(result["status"], "invalid")
                self.assertFalse(result["supported"])
                self.assertEqual(result["node_voltages"], {})
                json.dumps(result, allow_nan=False)
        nonlinear = solve_ac_linear(
            rows=BASE_ROWS + [("D1", ["a", "0"], "DGEN")], frequency=1000
        )
        self.assertEqual(nonlinear["status"], "unsupported")
        self.assertFalse(nonlinear["supported"])
        self.assertEqual(nonlinear["source_names"], [])


class SolverNumericalReliabilityTests(SimpleTestCase):
    def assert_json_safe(self, result):
        encoded = json.dumps(result, allow_nan=False)
        self.assertNotIn("NaN", encoded)
        self.assertNotIn("Infinity", encoded)

    def test_dc_never_substituted_for_ac_and_invalid_frequencies(self):
        net = "V1 in 0 1\nR1 in out 1k\nC1 out 0 1u"
        for frequency in (0, -1, float("nan"), float("inf"), None, "bogus"):
            with self.subTest(frequency=repr(frequency)):
                result = solve_ac_linear(net, frequency=frequency, output="out")
                self.assertEqual(result["status"], "invalid")
                self.assertFalse(result["frequency_valid"])
                self.assertFalse(result["dc_fallback_used"])
                self.assertEqual(result["node_voltages"], {})
                self.assertTrue(result["issues"])
                self.assert_json_safe(result)
        # No frequency at all is also invalid, not a DC fallback.
        missing_frequency = solve_ac_linear(net, output="out")
        self.assertEqual(missing_frequency["status"], "invalid")
        self.assertFalse(missing_frequency["dc_fallback_used"])
        self.assert_json_safe(missing_frequency)

    def test_extreme_values_scaling_high_q_and_resonance_accuracy(self):
        # Huge impedance ratio should be solved accurately after scaling.
        divider = solve_ac_linear(
            "V1 in 0 1\nR1 in out 1e-6\nR2 out 0 1e9",
            1000,
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        self.assertEqual(divider["status"], "solved")
        self.assertTrue(divider["conditions"]["matrix_rank"] == divider["conditions"]["unknown_count"])
        expected = 1e9 / (1e9 + 1e-6)
        self.assertAlmostEqual(divider["node_voltages"]["out"]["real"], expected, places=6)
        self.assertIsNotNone(divider["conditions"]["condition_number"])
        self.assertIsNotNone(divider["conditions"]["scaled_condition_number"])
        self.assert_json_safe(divider)

        tiny = solve_ac_linear(
            "V1 in 0 1\nR1 in out 1e9\nC1 out 0 1e-12",
            1e6,
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        self.assertEqual(tiny["status"], "solved")
        zc = 1 / (1j * 2 * math.pi * 1e6 * 1e-12)
        h = zc / (1e9 + zc)
        self.assertAlmostEqual(tiny["output_voltage"]["magnitude"], abs(h), places=9)
        self.assert_json_safe(tiny)

        # High-Q series RLC near resonance.
        r, lval, c = 1e-3, 1e-3, 1e-6
        f0 = 1 / (2 * math.pi * math.sqrt(lval * c))
        net = f"V1 in 0 1\nR1 in n1 {r}\nL1 n1 out {lval}\nC1 out 0 {c}"
        for factor in (1.0, 1 - 1e-6, 1 + 1e-6):
            freq = f0 * factor
            result = solve_ac_linear(
                net, freq, source="V1", output="out", include_input_impedance=False
            )
            self.assertEqual(result["status"], "solved")
            w = 2 * math.pi * freq
            reference = 1 / (1 - w * w * lval * c + 1j * w * r * c)
            got = phasor_to_complex(result["output_voltage"])
            self.assertLess(abs(got - reference) / abs(reference), 1e-8)
            self.assertLess(result["relative_residual"], 1e-10)
            self.assert_json_safe(result)

    def test_numerical_overflow_and_underflow_are_reported_not_crashed(self):
        overflow = solve_ac_linear(
            "V1 in 0 1\nR1 in out 1k\nC1 out 0 1e12",
            1e300,
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        self.assertEqual(overflow["status"], "numerical_error")
        self.assertTrue(overflow["supported"])
        self.assertIn("overflow", " ".join(overflow["warnings"]).lower())
        self.assertEqual(overflow["node_voltages"], {})
        self.assert_json_safe(overflow)

        inductor_overflow = solve_ac_linear(
            "V1 in 0 1\nR1 in out 1k\nL1 out 0 1e-300",
            1e-300,
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        self.assertEqual(inductor_overflow["status"], "numerical_error")
        self.assert_json_safe(inductor_overflow)

        # Tiny capacitor at low frequency remains finite and JSON safe.
        tiny_cap = solve_ac_linear(
            "V1 in 0 1\nR1 in out 1k\nC1 out 0 1e-300",
            1e-6,
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        self.assertEqual(tiny_cap["status"], "solved")
        self.assert_json_safe(tiny_cap)

    def test_floating_ac_subnetwork_and_weak_reference_path(self):
        floating = solve_ac_linear(
            "V1 in 0 1\nR1 in 0 1k\nR2 c d 1k\nC1 d c 1u",
            1000,
            source="V1",
            output="in",
            include_input_impedance=False,
        )
        self.assertIn(floating["status"], {"underdetermined", "inconsistent"})
        self.assertNotEqual(floating["status"], "solved")
        self.assertTrue(floating["warnings"])
        self.assertTrue(
            any("singular" in w.lower() or "floating" in w.lower() or "inconsistent" in w.lower() for w in floating["warnings"])
        )
        self.assert_json_safe(floating)

        weak = solve_ac_linear(
            "V1 in 0 1\nC1 in out 1u\nR1 out 0 1e12",
            1000,
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        self.assertEqual(weak["status"], "solved")
        self.assertGreater(weak["output_voltage"]["magnitude"], 0.999)
        self.assertTrue(math.isfinite(weak["conditions"]["scaled_condition_number"]))
        self.assert_json_safe(weak)

    def test_ill_conditioned_is_numerical_warning_not_physical_error(self):
        result = solve_ac_linear(
            "V1 in 0 1\nR1 in out 1k\nC1 out 0 1u",
            159.154943,
            source="V1",
            output="out",
            include_input_impedance=False,
            condition_threshold=1.0,
        )
        self.assertEqual(result["status"], "solved")
        self.assertTrue(result["consistent"])
        self.assertTrue(result["conditions"]["ill_conditioned"])
        self.assertEqual(result["conditions"]["numerical_status"], "ill_conditioned")
        self.assertEqual(result["errors"], [])
        self.assertTrue(any("ill-conditioned" in w.lower() for w in result["warnings"]))

        # Physically inconsistent constraints remain errors at AC too.
        conflicting = solve_ac_linear(
            rows=[
                ("V1", ["a", "0"], "1"),
                ("V2", ["a", "0"], "2"),
                ("R1", ["a", "0"], "1k"),
            ],
            frequency=1000,
            include_input_impedance=False,
        )
        self.assertEqual(conflicting["status"], "inconsistent")
        self.assertTrue(conflicting["errors"])
        self.assertIn(
            "ac_inconsistent_system", {i["code"] for i in conflicting["issues"]}
        )
        self.assert_json_safe(conflicting)

        cutset = solve_ac_linear(
            "I1 0 a 1", frequency=1000, include_input_impedance=False
        )
        self.assertEqual(cutset["status"], "inconsistent")
        self.assertIn("ac_inconsistent_system", {i["code"] for i in cutset["issues"]})
        self.assert_json_safe(cutset)

    def test_json_contract_for_all_statuses_and_sweeps(self):
        statuses = {
            "solved": solve_ac_linear(
                "V1 in 0 1\nR1 in out 1k\nC1 out 0 1u",
                1000,
                source="V1",
                output="out",
            ),
            "unsupported": solve_ac_linear(
                "V1 in 0 1\nR1 in out 1k\nD1 out 0 DGEN",
                1000,
                source="V1",
                output="out",
            ),
            "invalid_frequency": solve_ac_linear(
                "V1 in 0 1\nR1 in out 1k", 0, source="V1", output="out"
            ),
            "underdetermined": solve_ac_linear(
                "V1 in 0 1\nR1 in 0 1k\nR2 c d 1k",
                1000,
                source="V1",
                output="in",
                include_input_impedance=False,
            ),
            "sweep": sweep_ac_linear(
                "V1 in 0 1\nR1 in out 1k\nC1 out 0 1u",
                f_start=10,
                f_stop=1e5,
                points=9,
                source="V1",
                output="out",
                include_input_impedance=False,
            ),
        }
        for name, result in statuses.items():
            with self.subTest(name=name):
                encoded = json.dumps(result, allow_nan=False)
                self.assertIn(result["schema"], encoded)
                self.assertFalse(result["dc_fallback_used"])
        self.assertIn("ac_frequency_sweep", json.dumps(statuses["sweep"]))
        self.assertEqual(
            len(statuses["sweep"]["magnitudes"]),
            len(statuses["sweep"]["frequencies_hz"]),
        )
        self.assertEqual(
            len(statuses["sweep"]["gains_db"]),
            len(statuses["sweep"]["frequencies_hz"]),
        )

"""Solver input validation tests."""

from django.test import SimpleTestCase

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

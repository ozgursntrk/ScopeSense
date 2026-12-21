"""Tests for the independent linear DC MNA verifier and validation bench."""

from django.test import SimpleTestCase

from .linear_mna import solve_linear_dc, solve_mna


class LinearMNATests(SimpleTestCase):
    def assertBalanced(self, result, *, tolerance=1e-8):
        self.assertTrue(result["consistent"], result.get("notes"))
        self.assertIsNotNone(result["kcl_max_residual"])
        self.assertLess(result["kcl_max_residual"], tolerance)
        self.assertIsNotNone(result["power_balance_error"])
        self.assertLess(result["power_balance_error"], tolerance)
        self.assertAlmostEqual(result["power_supplied"], result["power_absorbed"], delta=tolerance)
        self.assertAlmostEqual(result["power_residual"], 0.0, delta=tolerance)

    def test_voltage_divider_matrices_solution_kcl_and_power(self):
        net = "V1 in 0 10\nR1 in out 1k\nR2 out 0 3k"
        result = solve_linear_dc(net)
        self.assertEqual(result["status"], "solved")
        self.assertTrue(result["supported"])
        self.assertTrue(result["consistent"])
        self.assertTrue(result["unique"])
        self.assertFalse(result["singular"])
        self.assertFalse(result["inconsistent"])
        self.assertFalse(result["underdetermined"])
        self.assertAlmostEqual(result["node_voltages"]["in"], 10.0, places=9)
        self.assertAlmostEqual(result["node_voltages"]["out"], 7.5, places=9)
        self.assertAlmostEqual(result["node_voltages"]["0"], 0.0)
        self.assertAlmostEqual(result["branch_currents"]["R1"], 2.5e-3, places=12)
        self.assertAlmostEqual(result["branch_currents"]["R2"], 2.5e-3, places=12)
        self.assertAlmostEqual(result["branch_currents"]["V1"], -2.5e-3, places=12)
        self.assertEqual(result["unknown_count"], 3)
        self.assertEqual(result["node_count"], 2)
        self.assertEqual(result["branch_count"], 1)
        self.assertEqual(len(result["A"]), 3)
        self.assertEqual(len(result["G"]), 2)
        self.assertEqual(len(result["B"]), 2)
        self.assertEqual(len(result["C"]), 1)
        self.assertAlmostEqual(result["G"][0][0], 1e-3, places=12)
        self.assertEqual(result["matrix_rank"], 3)
        self.assertEqual(result["augmented_rank"], 3)
        self.assertBalanced(result)
        self.assertEqual(result["issues"], [])

    def test_current_source_polarity_and_aliases(self):
        # I 0 -> a injects 1 mA into a through 1 k to ground => +1 V.
        positive = solve_linear_dc("I1 0 a 1m\nR1 a 0 1k")
        self.assertEqual(positive["status"], "solved")
        self.assertAlmostEqual(positive["node_voltages"]["a"], 1.0, places=9)
        self.assertAlmostEqual(positive["branch_currents"]["I1"], 1e-3, places=12)
        self.assertAlmostEqual(positive["branch_currents"]["R1"], 1e-3, places=12)
        self.assertBalanced(positive)
        # Reverse orientation draws current out of a => -1 V.
        negative = solve_mna("I1 a 0 1m\nR1 a 0 1k")
        self.assertAlmostEqual(negative["node_voltages"]["a"], -1.0, places=9)
        self.assertAlmostEqual(negative["branch_currents"]["I1"], 1e-3, places=12)
        self.assertAlmostEqual(negative["branch_currents"]["R1"], -1e-3, places=12)
        self.assertBalanced(negative)

    def test_zero_ohm_resistor_and_inductor_dc_short(self):
        zero = solve_linear_dc("V1 a 0 5\nR0 a b 0\nR1 b 0 1k")
        self.assertEqual(zero["status"], "solved")
        self.assertAlmostEqual(zero["node_voltages"]["b"], 5.0, places=9)
        self.assertAlmostEqual(zero["branch_currents"]["R0"], 5e-3, places=12)
        self.assertEqual(zero["zero_ohm_resistors"], ["R0"])
        self.assertBalanced(zero)

        inductor = solve_linear_dc("V1 a 0 5\nL1 a b 1m\nR1 b 0 1k")
        self.assertEqual(inductor["status"], "solved")
        self.assertAlmostEqual(inductor["node_voltages"]["b"], 5.0, places=9)
        self.assertAlmostEqual(inductor["branch_currents"]["L1"], 5e-3, places=12)
        self.assertEqual(inductor["dc_inductor_shorts"], ["L1"])
        self.assertTrue(any("DC" in note and "transient" in note.lower() for note in inductor["notes"]))
        self.assertBalanced(inductor)

        conflict = solve_linear_dc("V1 s 0 5\nL1 s 0 1m\nR1 s 0 1k")
        self.assertEqual(conflict["status"], "inconsistent")
        self.assertTrue(conflict["inconsistent"])
        self.assertFalse(conflict["consistent"])
        self.assertEqual(conflict["node_voltages"], {"0": 0.0})
        self.assertTrue(conflict["issues"])
        self.assertEqual(conflict["issues"][0]["code"], "inconsistent_linear_system")

    def test_capacitor_is_dc_open_and_isolated_node_underdetermined(self):
        coupled = solve_linear_dc("V1 a 0 5\nC1 a b 1u\nR1 b 0 1k")
        self.assertEqual(coupled["status"], "solved")
        self.assertAlmostEqual(coupled["node_voltages"]["a"], 5.0, places=9)
        self.assertAlmostEqual(coupled["node_voltages"]["b"], 0.0, places=9)
        self.assertAlmostEqual(coupled["branch_currents"]["C1"], 0.0)
        self.assertEqual(coupled["ignored_dc_components"], ["C1"])
        self.assertTrue(any("open" in note.lower() and "dc" in note.lower() for note in coupled["notes"]))
        self.assertBalanced(coupled)

        floating_node = solve_linear_dc("V1 a 0 5\nR1 a 0 1k\nC1 a b 1u")
        self.assertEqual(floating_node["status"], "underdetermined")
        self.assertTrue(floating_node["consistent"])
        self.assertTrue(floating_node["singular"])
        self.assertFalse(floating_node["unique"])
        self.assertTrue(floating_node["underdetermined"])
        self.assertIn("v(b)", floating_node["unconstrained_unknowns"])

    def test_linear_vcvs_is_supported_and_balanced(self):
        net = "V1 in 0 2\nE1 out 0 in 0 3\nRL out 0 1k"
        result = solve_linear_dc(net)
        self.assertEqual(result["status"], "solved")
        self.assertAlmostEqual(result["node_voltages"]["in"], 2.0, places=9)
        self.assertAlmostEqual(result["node_voltages"]["out"], 6.0, places=9)
        self.assertAlmostEqual(result["branch_currents"]["E1"], -6e-3, places=12)
        self.assertAlmostEqual(result["branch_currents"]["RL"], 6e-3, places=12)
        self.assertBalanced(result)

    def test_nonlinear_devices_and_missing_values_are_unsupported(self):
        nonlinear = [
            ("diode", "V1 a 0 5\nR1 a b 1k\nD1 b 0 DGEN"),
            ("bjt", "V1 vcc 0 5\nR1 vcc b 10k\nQ1 vcc b 0 QNPN"),
            ("mosfet", "V1 vcc 0 5\nR1 vcc g 1k\nR2 g 0 1k\nM1 d g 0 0 MN\nRD vcc d 1k"),
        ]
        for label, net in nonlinear:
            with self.subTest(label=label):
                result = solve_linear_dc(net)
                self.assertEqual(result["status"], "unsupported")
                self.assertFalse(result["supported"])
                self.assertTrue(result["unsupported_components"])
                self.assertEqual(result["node_voltages"], {})
                self.assertTrue(any("Nonlinear" in reason for reason in result["reasons"]))
        missing = solve_linear_dc("V1 a 0 5\nR1 a b ?\nR2 b 0 1k")
        self.assertEqual(missing["status"], "unsupported")
        self.assertFalse(missing["supported"])
        self.assertTrue(any("missing or invalid value" in reason for reason in missing["reasons"]))

    def test_inconsistent_voltage_loops_and_transitive_zero_ohm(self):
        loop = solve_linear_dc("V1 a 0 5\nV2 b a 2\nV3 b 0 6\nR1 b 0 1k")
        self.assertEqual(loop["status"], "inconsistent")
        self.assertTrue(loop["inconsistent"])
        self.assertLess(loop["matrix_rank"], loop["augmented_rank"])
        self.assertGreater(loop["residual_norm"], 0.1)
        self.assertEqual(loop["node_voltages"], {"0": 0.0})

        zero = solve_linear_dc("V1 a 0 5\nV2 b 0 3\nRA a c 0\nRB c b 0\nR1 b 0 1k")
        self.assertEqual(zero["status"], "inconsistent")
        self.assertTrue(zero["inconsistent"])
        self.assertLess(zero["matrix_rank"], zero["augmented_rank"])
        self.assertEqual(zero["zero_ohm_resistors"], ["RA", "RB"])

        current_cutset = solve_linear_dc("I1 0 a 1m")
        self.assertEqual(current_cutset["status"], "inconsistent")
        self.assertEqual(current_cutset["matrix_rank"], 0)
        self.assertEqual(current_cutset["augmented_rank"], 1)

    def test_redundant_consistent_constraints_are_underdetermined_not_false_error(self):
        parallel = solve_linear_dc("V1 a 0 5\nV2 a 0 5\nR1 a 0 1k")
        self.assertEqual(parallel["status"], "underdetermined")
        self.assertTrue(parallel["consistent"])
        self.assertFalse(parallel["inconsistent"])
        self.assertTrue(parallel["singular"])
        self.assertFalse(parallel["unique"])
        self.assertAlmostEqual(parallel["node_voltages"]["a"], 5.0, places=9)
        self.assertEqual(parallel["issues"], [])
        self.assertBalanced(parallel)
        self.assertTrue(
            any(label.startswith("i(V") for label in parallel["unconstrained_unknowns"])
        )
        # The voltage sum is 5 => the three-source loop is consistent but has
        # a free circulating branch current.
        loop = solve_linear_dc("V1 a 0 5\nV2 b a 2\nV3 b 0 7\nR1 b 0 1k")
        self.assertEqual(loop["status"], "underdetermined")
        self.assertTrue(loop["consistent"])
        self.assertAlmostEqual(loop["node_voltages"]["a"], 5.0, places=9)
        self.assertAlmostEqual(loop["node_voltages"]["b"], 7.0, places=9)
        self.assertBalanced(loop)

    def test_floating_subnetwork_and_rows_input(self):
        floating = solve_linear_dc(
            "V1 a 0 5\nR1 a 0 1k\nR2 c d 2k\nR3 d e 3k\nR4 e c 1k"
        )
        self.assertEqual(floating["status"], "underdetermined")
        self.assertTrue(floating["consistent"])
        self.assertTrue(floating["singular"])
        self.assertIn("v(c)", floating["unconstrained_unknowns"])
        self.assertIn("v(d)", floating["unconstrained_unknowns"])

        rows = [
            ("V1", ["in", "0"], "2"),
            ("R1", ["in", "out"], "1k"),
            ("R2", ["out", "0"], "1k"),
        ]
        by_rows = solve_linear_dc("", rows=rows)
        self.assertEqual(by_rows["status"], "solved")
        self.assertAlmostEqual(by_rows["node_voltages"]["out"], 1.0, places=9)
        self.assertBalanced(by_rows)

    def test_malformed_and_inconsistent_vcvs(self):
        broken = solve_linear_dc("not a netlist")
        self.assertEqual(broken["status"], "invalid")
        self.assertFalse(broken["supported"])
        self.assertTrue(broken["issues"])

        # Two linear dependent sources constrain the same node differently.
        conflict = solve_linear_dc(
            "V1 in 0 2\nE1 out 0 in 0 3\nE2 out 0 in 0 4\nRL out 0 1k"
        )
        self.assertEqual(conflict["status"], "inconsistent")
        self.assertFalse(conflict["consistent"])
        self.assertTrue(conflict["issues"])

    def test_validation_bench_generation_covers_valid_and_faulty_circuits(self):
        from tools import linear_validation_bench as bench

        first = bench.generate_variations(count=500, seed=bench.DEFAULT_SEED)
        second = bench.generate_variations(count=500, seed=bench.DEFAULT_SEED)
        self.assertGreaterEqual(len(first), 500)
        self.assertEqual(
            [(v["id"], v["netlist"], v["expected_fault"]) for v in first],
            [(v["id"], v["netlist"], v["expected_fault"]) for v in second],
        )
        self.assertTrue(any(not v["expected_fault"] for v in first))
        self.assertTrue(any(v["expected_fault"] for v in first))
        self.assertEqual(
            set(v["mutation_type"] for v in first if v["expected_fault"]),
            set(bench.FAULT_KINDS),
        )
        # Different node names, values and source polarities are generated.
        self.assertGreater(len({v["netlist"] for v in first}), 450)

    def test_validation_bench_classification_and_ngspice_comparison(self):
        from tools import linear_validation_bench as bench

        variations = bench.generate_variations(count=500, seed=bench.DEFAULT_SEED)
        report = bench.evaluate(variations, ngspice_samples=3)
        self.assertGreaterEqual(report["total"], 500)
        self.assertGreater(report["valid_total"], 200)
        self.assertGreater(report["faulty_total"], 200)
        self.assertGreaterEqual(
            report["classification"]["overall"]["accuracy"], 0.95
        )
        ng = report["ngspice"]
        self.assertEqual(ng["requested_samples"], 3)
        self.assertEqual(ng["successful_samples"], 3)
        self.assertEqual(ng["failed_samples"], [])
        self.assertLess(ng["max_node_voltage_error"], 1e-6)
        self.assertLess(ng["max_branch_current_error"], 1e-6)
        self.assertLess(ng["max_kcl_residual_mna"], 1e-6)
        self.assertLess(ng["max_power_balance_error_mna"], 1e-6)
        self.assertLess(ng["max_kcl_residual_ngspice"], 1e-6)
        self.assertLess(ng["max_power_balance_error_ngspice"], 1e-6)
        text = bench.format_report(report)
        self.assertIn("ngspice comparison", text)
        self.assertIn("Overall classification accuracy", text)

"""Tests for the general DC electrical constraint solver."""

from django.test import SimpleTestCase

from .electrical_constraints import (
    WeightedUnionFind,
    analyze_constraints,
    solve_constraints,
)


def codes(result):
    return {issue.get("code") for issue in result["issues"]}


class ElectricalConstraintSolverTests(SimpleTestCase):
    def test_inconsistent_voltage_loop_reports_kvl_conflict(self):
        net = "V1 a 0 5\nV2 b a 2\nV3 b 0 6\nR1 b 0 1k"
        result = analyze_constraints(net)
        self.assertEqual(result["status"], "inconsistent")
        self.assertTrue(result["inconsistent"])
        self.assertIn("inconsistent_voltage_loop", codes(result))
        issue = next(i for i in result["issues"] if i["code"] == "inconsistent_voltage_loop")
        self.assertEqual(issue["severity"], "error")
        self.assertEqual(issue["category"], "voltage_constraint")
        self.assertEqual(set(["V1", "V2", "V3"]).issubset(set(issue["components"])), True)
        self.assertIn("7", issue["message"])
        self.assertIn("6", issue["message"])
        self.assertAlmostEqual(issue["implied_value"], 7.0, places=9)
        self.assertAlmostEqual(issue["required_value"], 6.0, places=9)

    def test_arbitrary_length_voltage_loops_and_polarity(self):
        # Consistent arbitrary-length loop: 1 + 2 + 3 - 4 - 2 = 0 around loop.
        consistent = (
            "V1 n1 0 1\nV2 n2 n1 2\nV3 n3 n2 3\n"
            "V4 n3 0 6\nV5 n4 0 2\nR1 n4 0 1k"
        )
        ok = analyze_constraints(consistent)
        self.assertEqual(ok["status"], "consistent")
        self.assertEqual(ok["issues"], [])
        self.assertFalse(ok["inconsistent"])
        self.assertEqual(
            set(ok["estimated_node_potentials"]),
            {"0", "n1", "n2", "n3", "n4"},
        )
        self.assertAlmostEqual(ok["estimated_node_potentials"]["n3"], 6.0, places=9)
        self.assertAlmostEqual(ok["estimated_node_potentials"]["n4"], 2.0, places=9)
        for length in range(2, 11):
            lines = []
            previous = "0"
            for i in range(length - 1):
                node = f"v{i}"
                lines.append(f"V{i + 1} {node} {previous} {i + 1}")
                previous = node
            # Closing edge returns to ground with a deliberately wrong value.
            lines.append(f"V{length} 0 {previous} 1")
            lines.append("R1 v0 0 1k")
            result = analyze_constraints("\n".join(lines))
            self.assertEqual(result["status"], "inconsistent", length)
            self.assertIn("inconsistent_voltage_loop", codes(result))
        # Reversing a source orientation and negating its value is equivalent.
        self.assertEqual(
            analyze_constraints("V1 a 0 5\nV2 0 a -5\nR1 a 0 1k")["issues"], []
        )
        self.assertIn(
            "inconsistent_voltage_loop",
            codes(analyze_constraints("V1 a 0 5\nV2 0 a 5\nR1 a 0 1k")),
        )

    def test_floating_subnetwork_missing_reference_and_capacitor_isolation(self):
        net = (
            "V1 a 0 5\nR1 a 0 1k\nR2 c d 2k\nR3 d e 3k\nR4 e c 1k"
        )
        result = analyze_constraints(net)
        self.assertEqual(result["status"], "underdetermined")
        self.assertTrue(result["underdetermined"])
        self.assertIn("floating_subnetwork", codes(result))
        issue = result["issues"][0]
        self.assertEqual(issue["severity"], "error")
        self.assertEqual(issue["category"], "floating_network")
        self.assertEqual(set(issue["nodes"]), {"c", "d", "e"})
        self.assertEqual(set(issue["components"]), {"R2", "R3", "R4"})

        # The same island separated from the grounded circuit only by a
        # capacitor is still DC-floating.
        isolated_by_c = (
            "V1 a 0 5\nC1 a b 1u\nR2 b c 2k\nR3 c d 3k\nR4 d b 1k"
        )
        result_c = analyze_constraints(isolated_by_c)
        self.assertIn("floating_subnetwork", codes(result_c))
        issue_c = result_c["issues"][0]
        self.assertIn("C1", issue_c["message"])
        self.assertEqual(set(issue_c["nodes"]), {"b", "c", "d"})

        # A grounded circuit with an AC coupling capacitor on both referenced
        # sides is valid at DC (capacitor is open, not a fault).
        valid_c = "V1 a 0 5\nC1 a b 1u\nR1 b 0 1k"
        self.assertEqual(analyze_constraints(valid_c)["issues"], [])

        # A floating voltage-source loop with no ground reference is flagged
        # even when another part of the netlist references ground.
        floating_source = "V1 x y 5\nR1 x y 1k\nV2 z 0 1\nR2 z 0 1k"
        floating_result = analyze_constraints(floating_source)
        self.assertIn("floating_subnetwork", codes(floating_result))
        floating_issue = next(
            i for i in floating_result["issues"] if i["code"] == "floating_subnetwork"
        )
        self.assertTrue({"x", "y"}.issubset(set(floating_issue["nodes"])))
        # Open-collector active stage must not be judged as floating.
        open_collector = "V1 in 0 0\nQ1 out in 0 QNPN"
        self.assertEqual(analyze_constraints(open_collector)["issues"], [])

    def test_ideal_inductor_dc_short_and_transient_distinction(self):
        conflict = analyze_constraints("V1 s 0 5\nL1 s 0 1m\nR1 s 0 1k")
        self.assertEqual(conflict["status"], "inconsistent")
        issue = next(i for i in conflict["issues"] if i["code"] == "inconsistent_voltage_loop")
        self.assertEqual(issue.get("cause"), "inductor_dc_short")
        self.assertIn("inductor", issue["message"].lower())
        self.assertIn("dc operating point", issue["message"].lower())
        self.assertIn("transient", issue["message"].lower())
        self.assertEqual(set(issue["components"]), {"V1", "L1"})
        self.assertTrue(any("DC" in note and "inductor" in note.lower() for note in conflict["notes"]))
        self.assertIn("L1", conflict["inductor_dc_shorts"])

        # A non-conflicting DC inductor short is valid and not reported as a fault.
        series = "V1 a 0 5\nL1 a b 1m\nR1 b 0 1k"
        ok = analyze_constraints(series)
        self.assertEqual(ok["issues"], [])
        self.assertIn("L1", ok["inductor_dc_shorts"])

    def test_transitive_zero_ohm_connections_and_conflicts(self):
        conflict = analyze_constraints(
            "V1 a 0 5\nV2 b 0 3\nRA a c 0\nRB c b 0\nR1 b 0 1k"
        )
        self.assertEqual(conflict["status"], "inconsistent")
        issue = next(i for i in conflict["issues"] if i["code"] == "inconsistent_voltage_loop")
        self.assertEqual(issue["cause"], "zero_ohm_path")
        self.assertEqual(issue["severity"], "error")
        self.assertTrue({"V1", "V2", "RA", "RB"}.issubset(set(issue["components"])))
        self.assertTrue({"a", "b", "c", "0"}.issubset(set(issue["nodes"])))
        self.assertIn("zero-ohm", issue["message"].lower())
        self.assertEqual(set(conflict["zero_ohm_resistors"]), {"RA", "RB"})

        ok = analyze_constraints("V1 a 0 5\nRA a c 0\nRB c b 0\nR1 b 0 1k")
        self.assertEqual(ok["issues"], [])
        p = ok["estimated_node_potentials"]
        self.assertAlmostEqual(p["a"], 5.0)
        self.assertAlmostEqual(p["b"], 5.0)
        self.assertAlmostEqual(p["c"], 5.0)

        # Longer transitive chain with a conflicting second source.
        chain = [f"R{i} n{i - 1} n{i} 0" for i in range(1, 5)]
        long_conflict = "\n".join(
            ["V1 n0 0 4", "V2 n4 0 -1", *chain, "R9 n4 0 1k"]
        )
        result = analyze_constraints(long_conflict)
        self.assertIn("inconsistent_voltage_loop", codes(result))
        issue = result["conflicts"][0]
        self.assertEqual(issue["cause"], "zero_ohm_path")
        self.assertIn("R4", issue["components"])
        self.assertIn("R1", issue["components"])

    def test_redundant_consistent_constraints_are_not_errors(self):
        parallel = analyze_constraints("V1 a 0 5\nV2 a 0 5\nR1 a 0 1k")
        self.assertEqual(parallel["status"], "consistent")
        self.assertEqual(parallel["issues"], [])
        self.assertTrue(parallel["redundant"])
        self.assertEqual(parallel["redundant_constraints"][0]["component"], "V2")

        loop = analyze_constraints(
            "V1 a 0 5\nV2 b a 2\nV3 b 0 7\nR1 b 0 1k"
        )
        self.assertEqual(loop["status"], "consistent")
        self.assertEqual(loop["issues"], [])
        self.assertTrue(loop["redundant"])
        self.assertEqual(loop["estimated_node_potentials"]["b"], 7.0)
        self.assertTrue(any("Redundant" in note for note in loop["notes"]))

        # Redundant through a zero-ohm path is consistent when values agree.
        same = analyze_constraints("V1 a 0 5\nV2 b 0 5\nRA a b 0\nR1 b 0 1k")
        self.assertEqual(same["issues"], [])
        self.assertTrue(same["redundant"])

    def test_current_source_cutsets_and_returns(self):
        bad = analyze_constraints("I1 0 a 1m")
        self.assertEqual(bad["status"], "inconsistent")
        self.assertIn("current_source_cutset", codes(bad))
        issue = next(i for i in bad["issues"] if i["code"] == "current_source_cutset")
        self.assertEqual(issue["category"], "current_constraint")
        self.assertEqual(issue["severity"], "error")
        self.assertEqual(issue["nodes"], ["a"])
        self.assertAlmostEqual(bad["current_source_cutsets"][0]["net_current"], -0.001)

        balanced = analyze_constraints("I1 0 a 1m\nI2 a 0 1m")
        self.assertNotIn("current_source_cutset", codes(balanced))
        self.assertIn("floating_subnetwork", codes(balanced))
        self.assertEqual(balanced["status"], "underdetermined")

        valid = analyze_constraints("I1 0 a 1m\nR1 a 0 1k")
        self.assertEqual(valid["status"], "consistent")
        self.assertEqual(valid["issues"], [])
        # Current source through a voltage source loop is valid (source current
        # is absorbed by the ideal voltage source).
        across = analyze_constraints("V1 a 0 5\nI1 a 0 1m")
        self.assertEqual(across["issues"], [])

    def test_weighted_union_find_potentials_and_aliases(self):
        uf = WeightedUnionFind()
        ok, _ = uf.union("a", "0", 5.0)
        self.assertTrue(ok)
        ok, _ = uf.union("b", "a", 2.0)
        self.assertTrue(ok)
        self.assertAlmostEqual(uf.implied_difference("b", "0"), 7.0)
        ok, actual = uf.union("b", "0", 6.0)
        self.assertFalse(ok)
        self.assertAlmostEqual(actual, 7.0)
        ok, _ = uf.union("b", "0", 7.0)
        self.assertTrue(ok)
        self.assertIs(analyze_constraints, solve_constraints)

    def test_malformed_and_empty_inputs(self):
        broken = analyze_constraints("not a circuit")
        self.assertIn("parse_error", codes(broken))
        self.assertEqual(broken["status"], "invalid")
        self.assertFalse(broken["consistent"])
        self.assertTrue(broken["errors"])
        empty = analyze_constraints("")
        self.assertIn("empty_circuit", codes(empty))
        self.assertEqual(empty["status"], "invalid")

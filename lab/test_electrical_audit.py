"""Regression tests for the electrical sanity audit and mutation benchmark."""

import math

from django.test import SimpleTestCase

from . import handout
from .electrical_audit import audit, audit_circuit, audit_netlist, check_circuit


def codes(result):
    return {issue.get("code") for issue in result.get("issues", [])}


def messages(result):
    return " ".join(result.get("warnings", []))


class ElectricalAuditValidControlTests(SimpleTestCase):
    def test_valid_controls_are_clean(self):
        controls = [
            (
                "RC low-pass",
                "V1 in 0 0\nR1 in out 1k\nC1 out 0 1u",
                {"source": "V1", "output": "out"},
            ),
            (
                "common-emitter amplifier",
                "V1 in 0 0\nVCC vcc 0 12\nC1 in b 10u\nR1 vcc b 47k\n"
                "R2 b 0 10k\nQ1 c b e QNPN\nRC vcc c 2.2k\nRE e 0 470\n"
                "CE e 0 100u\nCO c out 10u\nRL out 0 10k",
                {"source": "V1", "output": "out"},
            ),
            (
                "inverting op-amp",
                "V1 in 0 0\nVCC vcc 0 15\nVEE vee 0 -15\nR1 in minus 1k\n"
                "R2 minus out 2k\nE1 out 0 0 minus 100k\nRL out 0 10k",
                {"source": "V1", "output": "out"},
            ),
            (
                "comparator open-loop",
                "V1 in 0 0\nVREF ref 0 2.5\nE1 out 0 in ref 100k\nRL out 0 10k",
                {"source": "V1", "output": "out"},
            ),
            (
                "Wien bridge oscillator",
                "R1 out n1 10k\nC1 n1 p 10n\nR2 p 0 10k\nC2 p 0 10n\n"
                "R3 out m 22k\nR4 m 0 10k\nE1 out 0 p m 100k",
                {"output": "out"},
            ),
            (
                "current mirror",
                "VDD vdd 0 5\nI1 vdd ref 1m\nQ1 ref ref 0 QNPN\n"
                "Q2 out ref 0 QNPN\nRLOAD vdd out 1k",
                {"source": "VDD", "output": "out"},
            ),
            (
                "MOSFET common source",
                "V1 in 0 0\nVDD vdd 0 10\nR1 vdd g 1meg\nR2 g 0 1meg\n"
                "C1 in g 1u\nM1 d g 0 0 MN\nRD vdd d 2k\nCO d out 10u\nRL out 0 10k",
                {"source": "V1", "output": "out"},
            ),
            (
                "CMOS inverter",
                "V1 in 0 0\nVDD vdd 0 5\nMP1 out in vdd vdd MP\n"
                "MN1 out in 0 0 MN\nRL out 0 1meg",
                {"source": "V1", "output": "out"},
            ),
            (
                "diode clipper",
                "V1 in 0 0\nR1 in out 1k\nD1 out 0 DGEN\nD2 0 out DGEN",
                {"source": "V1", "output": "out"},
            ),
            (
                "open collector",
                "V1 in 0 0\nQ1 out in 0 QNPN",
                {"source": "V1", "output": "out"},
            ),
            (
                "open drain",
                "V1 in 0 0\nM1 out in 0 0 MN",
                {"source": "V1", "output": "out"},
            ),
            (
                "Sallen-Key filter",
                "V1 in 0 0\nR1 in n1 10k\nR2 n1 plus 10k\nC1 n1 out 10n\n"
                "C2 plus 0 10n\nE1 out 0 plus out 100k",
                {"source": "V1", "output": "out"},
            ),
            (
                "Class AB push-pull",
                "V1 in 0 0\nVCC vcc 0 15\nVEE vee 0 -15\nR1 vcc b1 4.7k\n"
                "D1 b1 in D1N4148\nD2 in b2 D1N4148\nR2 b2 vee 4.7k\n"
                "Q1 vcc b1 out QNPN\nQ2 vee b2 out QPNP\nRL out 0 100",
                {"source": "V1", "output": "out"},
            ),
        ]
        for label, netlist, config in controls:
            with self.subTest(label=label):
                result = audit_circuit(netlist, config)
                self.assertTrue(result["clean"], result["warnings"])
                self.assertFalse(result["has_findings"])

    def test_positive_feedback_comparator_is_suspicion_not_error(self):
        net = (
            "V1 in 0 0\nVREF ref 0 2.5\nE1 out 0 fb ref 100k\n"
            "R1 in fb 10k\nR2 out fb 100k\nRL out 0 10k"
        )
        result = audit_circuit(net, {"source": "V1", "output": "out"})
        self.assertEqual(result["errors"], [])
        self.assertFalse(result["valid"] is False)
        self.assertTrue(
            any(
                issue["code"] == "opamp_positive_feedback"
                and "comparator" in issue["message"].lower()
                for issue in result["suspicions"]
            )
        )

    def test_aliases_and_rows_input(self):
        result = audit("V1 in 0 0\nR1 in out 1k\nR2 out 0 1k", {"output": "out"})
        self.assertTrue(result["clean"])
        self.assertEqual(audit_netlist, audit_circuit)
        self.assertEqual(check_circuit, audit_circuit)
        rows = [
            ("V1", ["in", "0"], "0"),
            ("R1", ["in", "out"], "1k"),
            ("R2", ["out", "0"], "1k"),
        ]
        self.assertTrue(audit_circuit("", {"output": "out"}, rows=rows)["clean"])


class ElectricalAuditFaultTests(SimpleTestCase):
    def test_floating_nodes_and_open_transistor_controls(self):
        floating = audit_circuit(
            "V1 in 0 0\nR1 in out 1k\nR2 out 0 1k\nC1 out loose 1u"
        )
        self.assertIn("floating_node", codes(floating))
        self.assertTrue(floating["errors"])

        cases = {
            "bjt base open": "V1 in 0 0\nR1 in c 1k\nQ1 c open 0 QNPN",
            "bjt emitter open": "V1 in 0 0\nR1 in c 1k\nQ1 c in open QNPN",
            "mosfet gate open": "V1 in 0 0\nVDD vdd 0 5\nM1 d open 0 0 MN\nRD vdd d 1k",
            "mosfet source open": "V1 in 0 0\nVDD vdd 0 5\nR1 vdd g 1meg\n"
            "R2 g 0 1meg\nM1 d g open 0 MN\nRD vdd d 1k",
            "mosfet bulk open": "V1 in 0 0\nVDD vdd 0 5\nR1 vdd g 1meg\n"
            "R2 g 0 1meg\nM1 d g 0 bulk MN\nRD vdd d 1k",
        }
        for label, net in cases.items():
            with self.subTest(label=label):
                result = audit_circuit(net)
                self.assertTrue(result["errors"], label)
                self.assertIn("floating_node", codes(result))
        # Open collector is deliberately not a floating-node error.
        open_collector = audit_circuit(
            "V1 in 0 0\nQ1 out in 0 QNPN", {"source": "V1", "output": "out"}
        )
        self.assertNotIn("floating_node", codes(open_collector))

    def test_missing_dc_bias_and_return_paths(self):
        bjt_base = audit_circuit(
            "V1 in 0 0\nVCC vcc 0 12\nC1 in b 10u\nR1 vcc c 2k\nQ1 c b 0 QNPN"
        )
        self.assertIn("missing_bias_path", codes(bjt_base))
        self.assertTrue(bjt_base["errors"])

        bjt_emitter = audit_circuit(
            "V1 in 0 0\nVCC vcc 0 12\nR1 vcc b 47k\nR2 b 0 10k\n"
            "C1 in b 10u\nQ1 vcc b e QNPN\nCE e 0 100u"
        )
        self.assertIn("missing_dc_return", codes(bjt_emitter))

        mos_gate = audit_circuit(
            "V1 in 0 0\nVDD vdd 0 10\nC1 in g 1u\nM1 d g 0 0 MN\nRD vdd d 2k"
        )
        self.assertIn("missing_gate_bias", codes(mos_gate))

        mos_source = audit_circuit(
            "V1 in 0 0\nVDD vdd 0 10\nR1 vdd g 1meg\nR2 g 0 1meg\n"
            "C1 in g 1u\nM1 d g s 0 MN\nRD vdd d 2k\nCS s 0 100u"
        )
        self.assertIn("missing_dc_return", codes(mos_source))

        opamp_input = audit_circuit(
            "V1 in 0 0\nC1 in plus 1u\nR1 out minus 10k\nR2 minus 0 1k\n"
            "E1 out 0 plus minus 100k"
        )
        self.assertIn("DC return", messages(opamp_input))

    def test_shorted_elements_and_pin_connections(self):
        supply_short = audit_circuit("V1 in 0 5\nR1 in 0 0")
        self.assertTrue(supply_short["errors"])
        self.assertIn("shorted", messages(supply_short).lower())

        zero_r = audit_circuit("V1 in 0 0\nR1 in out 0\nR2 out 0 1k")
        self.assertIn("zero_ohm_resistor", codes(zero_r))
        self.assertTrue(
            any(issue["code"] == "zero_ohm_resistor" for issue in zero_r["suspicions"])
        )

        bjt_be = audit_circuit(
            "V1 in 0 0\nR1 in c 1k\nQ1 c b b QNPN"
        )
        self.assertIn("bjt_be_shorted", codes(bjt_be))
        self.assertTrue(bjt_be["errors"])

        bjt_ce = audit_circuit(
            "V1 vcc 0 12\nR1 vcc c 1k\nQ1 c b c QNPN"
        )
        self.assertTrue(any("outer terminals tied" in msg for msg in bjt_ce["warnings"]))

        mos_ds = audit_circuit(
            "V1 in 0 0\nR1 in d 1k\nM1 d in d d MN"
        )
        self.assertTrue(any("outer terminals tied" in msg for msg in mos_ds["warnings"]))

        opamp_ground = audit_circuit(
            "V1 in 0 0\nE1 0 0 in 0 100k\nR1 in 0 1k"
        )
        self.assertIn("opamp_output_shorted", codes(opamp_ground))
        self.assertTrue(opamp_ground["errors"])

    def test_bjt_orientation_suspicions_do_not_autoswap(self):
        normal = (
            "V1 in 0 0\nVCC vcc 0 12\nC1 in b 10u\nR1 vcc b 47k\n"
            "R2 b 0 10k\nQ1 c b e QNPN\nRC vcc c 2.2k\nRE e 0 470\n"
            "CO c out 10u\nRL out 0 10k"
        )
        self.assertNotIn("bjt_reversed_bias", codes(audit_circuit(normal)))
        swapped = normal.replace("Q1 c b e QNPN", "Q1 e b c QNPN")
        result = audit_circuit(swapped)
        self.assertIn("bjt_reversed_bias", codes(result))
        issue = next(i for i in result["issues"] if i["code"] == "bjt_reversed_bias")
        self.assertIn("no automatic pin swap", issue["message"])
        self.assertEqual(result["errors"], [])

        pnp = (
            "V1 in 0 0\nVCC vcc 0 15\nVEE vee 0 -15\nR1 vcc b1 4.7k\n"
            "D1 b1 in D1N4148\nD2 in b2 D1N4148\nR2 b2 vee 4.7k\n"
            "Q1 vcc b1 out QNPN\nQ2 vee b2 out QPNP\nRL out 0 100"
        )
        pnp_swapped = pnp.replace("Q2 vee b2 out QPNP", "Q2 out b2 vee QPNP")
        self.assertIn("bjt_reversed_bias", codes(audit_circuit(pnp_swapped)))

        diode_connected = audit_circuit("V1 vcc 0 5\nR1 vcc ref 1k\nQ1 ref ref 0 QNPN")
        self.assertEqual(diode_connected["issues"], [])

    def test_mosfet_gate_and_bulk_problems(self):
        gate_source = audit_circuit(
            "V1 in 0 0\nVDD vdd 0 5\nR1 vdd g 10k\nR2 g 0 10k\n"
            "M1 d g g 0 MN\nRD vdd d 1k"
        )
        self.assertIn("mosfet_gate_at_source", codes(gate_source))

        nmos_bulk_high = audit_circuit(
            "V1 in 0 0\nVCC vcc 0 5\nR1 vcc g 10k\nR2 g 0 10k\n"
            "C1 in g 1u\nM1 d g 0 vcc MN\nRD vcc d 2k"
        )
        self.assertIn("mosfet_bulk_forward_bias", codes(nmos_bulk_high))

        pmos_bulk_low = audit_circuit(
            "V1 in 0 0\nVDD vdd 0 5\nR1 vdd g 10k\nR2 g 0 10k\n"
            "C1 in g 1u\nM1 d g vdd 0 MP\nRD d 0 10k"
        )
        self.assertIn("mosfet_bulk_forward_bias", codes(pmos_bulk_low))

        bulk_gate = audit_circuit(
            "V1 in 0 0\nVDD vdd 0 5\nR1 vdd g 10k\nR2 g 0 10k\n"
            "M1 d g 0 g MN\nRD vdd d 1k"
        )
        self.assertIn("mosfet_bulk_wrong_node", codes(bulk_gate))

        swapped = audit_circuit(
            "V1 in 0 0\nVDD vdd 0 10\nR1 vdd g 1meg\nR2 g 0 1meg\n"
            "M1 0 g d 0 MN\nRD vdd d 2k"
        )
        self.assertIn("mosfet_reversed_ds", codes(swapped))

    def test_opamp_feedback_and_input_topologies(self):
        bridge = audit_circuit(
            "V1 in 0 0\nR1 in plus 1k\nC1 plus minus 1n\nRG minus 0 1k\n"
            "E1 out 0 plus minus 100k\nRL out 0 10k"
        )
        self.assertIn("opamp_input_bridge", codes(bridge))
        self.assertTrue(bridge["errors"])

        at_supply = audit_circuit(
            "V1 in 0 0\nVCC vcc 0 15\nE1 vcc 0 in 0 100k\nRL vcc 0 1k"
        )
        self.assertIn("opamp_output_at_supply", codes(at_supply))

        same_inputs = audit_circuit(
            "V1 in 0 0\nE1 out 0 in in 100k\nRL out 0 10k"
        )
        self.assertTrue(
            any(issue["code"] == "existing_warning" for issue in same_inputs["issues"])
        )
        self.assertTrue(same_inputs["errors"])

        comparator = audit_circuit(
            "V1 in 0 0\nVREF ref 0 2.5\nE1 out 0 in ref 100k\nRL out 0 10k",
            {"source": "V1", "output": "out"},
        )
        self.assertEqual(comparator["issues"], [])

    def test_supply_polarity_conflicts_and_missing_rails(self):
        reversed_rail = audit_circuit(
            "V1 in 0 0\nVCC 0 vcc 15\nR1 vcc out 1k\nR2 out 0 1k",
            {"source": "V1", "output": "out"},
        )
        self.assertIn("supply_polarity_suspicion", codes(reversed_rail))

        conflict = audit_circuit("V1 x 0 5\nV2 x 0 12\nR1 x 0 1k")
        self.assertIn("conflicting_supply", codes(conflict))
        self.assertTrue(conflict["errors"])

        diode_short = audit_circuit(
            "VCC hi 0 5\nVEE lo 0 -5\nD1 hi lo DGEN\nR1 lo 0 1k"
        )
        self.assertIn("diode_across_supply", codes(diode_short))

        unloaded = audit_circuit(
            "V1 in 0 0\nVCC vcc 0 12\nR1 in out 1k\nR2 out 0 1k",
            {"output": "out"},
        )
        self.assertIn("unloaded_supply", codes(unloaded))

        ce = (
            "V1 in 0 0\nVCC vcc 0 12\nC1 in b 10u\nR1 vcc b 47k\n"
            "R2 b 0 10k\nQ1 c b e QNPN\nRC vcc c 2.2k\nRE e 0 470"
        )
        missing_rail = audit_circuit(
            "\n".join(line for line in ce.splitlines() if not line.startswith("VCC ")),
            {"source": "V1", "output": "c"},
        )
        self.assertIn("undriven_supply_rail", codes(missing_rail))
        self.assertTrue(missing_rail["errors"])
        no_rail = audit_circuit("V1 in 0 0\nR1 in c 1k\nQ1 c in 0 QNPN")
        self.assertIn("missing_dc_supply", codes(no_rail))

    def test_wrong_measurement_and_source_configuration(self):
        base = "V1 in 0 0\nVCC vcc 0 12\nR1 in out 1k\nR2 out 0 1k"
        ground = audit_circuit(base, {"source": "V1", "output": "0"})
        self.assertIn("measurement_ground", codes(ground))
        missing_node = audit_circuit(base, {"source": "V1", "output": "nope"})
        self.assertIn("measurement_missing_node", codes(missing_node))
        at_source = audit_circuit(base, {"source": "V1", "output": "in"})
        self.assertIn("measurement_at_source", codes(at_source))
        at_supply = audit_circuit(base, {"source": "V1", "output": "vcc"})
        self.assertIn("measurement_at_supply", codes(at_supply))
        missing_source = audit_circuit(base, {"source": "V9", "output": "out"})
        self.assertIn("missing_source", codes(missing_source))
        wrong_source = audit_circuit(base, {"source": "R1", "output": "out"})
        self.assertIn("wrong_source_type", codes(wrong_source))
        control_pin = audit_circuit(
            "V1 in 0 0\nVCC vcc 0 12\nR1 vcc b 47k\nR2 b 0 10k\n"
            "C1 in b 10u\nQ1 c b e QNPN\nRC vcc c 2.2k\nRE e 0 470",
            {"source": "V1", "output": "b"},
        )
        self.assertIn("measurement_control_pin", codes(control_pin))

    def test_physically_suspicious_simulation_results(self):
        inv = (
            "V1 in 0 0\nVCC vcc 0 15\nVEE vee 0 -15\nR1 in minus 1k\n"
            "R2 minus out 2k\nE1 out 0 0 minus 100k\nRL out 0 10k"
        )
        cfg = {"source": "V1", "output": "out"}
        beyond = audit_circuit(inv, cfg, {"dc": 20, "vpp": 2, "output": "out"})
        self.assertIn("output_beyond_rails", codes(beyond))
        self.assertTrue(beyond["errors"])

        within = audit_circuit(inv, cfg, {"dc": 0, "vpp": 20, "output": "out"})
        self.assertNotIn("output_beyond_rails", codes(within))

        nan = audit_circuit(inv, cfg, {"dc": math.nan, "vpp": 1})
        self.assertIn("invalid_simulation_value", codes(nan))
        negative = audit_circuit(inv, cfg, {"dc": 0, "vpp": -1})
        self.assertIn("invalid_simulation_value", codes(negative))
        mismatch = audit_circuit(inv, cfg, {"dc": 0, "vpp": 1, "output": "other"})
        self.assertIn("measurement_mismatch", codes(mismatch))
        nodes_beyond = audit_circuit(inv, cfg, {"nodes": {"out": 25}})
        self.assertIn("output_beyond_rails", codes(nodes_beyond))
        wave_beyond = audit_circuit(inv, cfg, {"wave": [[0, 20], [1, -20]]})
        self.assertIn("output_beyond_rails", codes(wave_beyond))
        nonfinite_node = audit_circuit(inv, cfg, {"nodes": {"out": math.inf}})
        self.assertIn("invalid_simulation_value", codes(nonfinite_node))

        ce = (
            "V1 in 0 0\nVCC vcc 0 12\nC1 in b 10u\nR1 vcc b 47k\n"
            "R2 b 0 10k\nQ1 c b e QNPN\nRC vcc c 2.2k\nRE e 0 470"
        )
        reverse = audit_circuit(
            ce,
            {"source": "V1", "output": "c"},
            {"dc": 5, "vpp": 1, "ee": {"devices": [{"name": "Q1", "region": "Reverse-active"}]}},
        )
        self.assertIn("bjt_reverse_active", codes(reverse))

    def test_general_constraint_findings_are_integrated(self):
        cases = [
            (
                "voltage loop",
                "V1 a 0 5\nV2 b a 2\nV3 b 0 6\nR1 b 0 1k",
                "inconsistent_voltage_loop",
                "voltage_constraint",
                {"V1", "V2", "V3"},
                set(),
            ),
            (
                "floating subnetwork",
                "V1 a 0 5\nR1 a 0 1k\nR2 c d 2k\nR3 d e 3k\nR4 e c 1k",
                "floating_subnetwork",
                "floating_network",
                {"R2", "R3", "R4"},
                {"c", "d", "e"},
            ),
            (
                "inductor dc short",
                "V1 s 0 5\nL1 s 0 1m\nR1 s 0 1k",
                "inconsistent_voltage_loop",
                "voltage_constraint",
                {"V1", "L1"},
                set(),
            ),
            (
                "transitive zero ohm",
                "V1 a 0 5\nV2 b 0 3\nRA a c 0\nRB c b 0\nR1 b 0 1k",
                "inconsistent_voltage_loop",
                "voltage_constraint",
                {"V1", "V2", "RA", "RB"},
                set(),
            ),
        ]
        for label, net, expected_code, expected_category, comps, nodes in cases:
            with self.subTest(label=label):
                result = audit_circuit(net)
                matching = [
                    issue
                    for issue in result["issues"]
                    if issue["code"] == expected_code
                    and issue["category"] == expected_category
                ]
                self.assertTrue(matching, result["warnings"])
                self.assertTrue(result["errors"])
                issue = matching[0]
                self.assertTrue(comps.issubset(set(issue.get("components") or [])))
                if nodes:
                    self.assertTrue(nodes.issubset(set(issue.get("nodes") or [])))
                if label == "inductor dc short":
                    self.assertEqual(issue.get("cause"), "inductor_dc_short")
                    self.assertIn("transient", issue["message"].lower())
                if label == "transitive zero ohm":
                    self.assertEqual(issue.get("cause"), "zero_ohm_path")
                    # Must be more than the old zero-ohm-only warning.
                    self.assertEqual(issue["severity"], "error")

        # Consistent redundant constraints and valid LC coupling stay clean.
        redundant = audit_circuit("V1 a 0 5\nV2 a 0 5\nR1 a 0 1k")
        self.assertFalse(redundant["errors"])
        self.assertEqual(redundant["issues"], [])
        coupled = audit_circuit("V1 a 0 5\nC1 a b 1u\nR1 b 0 1k")
        self.assertEqual(coupled["issues"], [])

    def test_malformed_netlist_and_review_integration(self):
        broken = audit_circuit("not a spice circuit")
        self.assertIn("parse_error", codes(broken))
        self.assertTrue(broken["errors"])

        # A converged simulation still gets the electrical warning in review.
        converged = handout.review(
            {
                "title": "Zero-ohm divider",
                "netlist": "V1 in 0 0\nR1 in out 0\nR2 out 0 1k",
                "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
            }
        )
        self.assertTrue(converged["ok"])
        self.assertTrue(converged["check"])
        self.assertTrue(
            any("zero-ohm" in str(warning).lower() for warning in converged["warnings"])
        )

        incomplete = handout.review(
            {
                "title": "Floating capacitor",
                "netlist": "V1 in 0 0\nR1 in out 1k\nR2 out 0 1k\nC1 out loose 1u",
                "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
            }
        )
        self.assertTrue(incomplete["check"])
        self.assertTrue(
            any("floating node" in str(warning).lower() for warning in incomplete["warnings"])
        )


class MutationBenchTests(SimpleTestCase):
    def test_deterministic_mutation_benchmark_has_at_least_200_variations(self):
        from tools import electrical_mutation_bench as bench

        first = bench.generate_variations()
        second = bench.generate_variations()
        self.assertGreaterEqual(len(first), 200)
        self.assertEqual(
            [(v["id"], v["netlist"], v["config"], v["expected_fault"]) for v in first],
            [(v["id"], v["netlist"], v["config"], v["expected_fault"]) for v in second],
        )
        self.assertEqual(bench.validate_references(first), [])
        types = {v["mutation_type"] for v in first}
        self.assertTrue(
            {
                "control_valid",
                "broken_wire",
                "shorted_resistor",
                "supply_removed",
                "feedback_changed",
                "wrong_measurement",
                "missing_load",
            }.issubset(types)
        )
        self.assertGreaterEqual(sum(1 for v in first if not v["expected_fault"]), 20)
        for variation in first:
            self.assertTrue(str(variation["rationale"]).strip())

        # Ground-truth labels are explicit mutation semantics; evaluate them
        # independently from the generator's reference validator.
        report = bench.evaluate(first)
        self.assertEqual(report["reference_validation_issues"], [])
        self.assertIn("control_valid", report["by_type"])
        overall = report["overall"]
        self.assertGreaterEqual(overall["precision"], 0.95)
        self.assertGreaterEqual(overall["recall"], 0.95)
        self.assertLessEqual(overall["false_positive_rate"], 0.05)
        self.assertGreaterEqual(overall["correct_category_rate"], 0.95)
        self.assertGreaterEqual(overall["correct_localization_rate"], 0.95)
        self.assertGreaterEqual(overall["correct_severity_rate"], 0.95)
        self.assertEqual(overall["unrelated_fault_cases"], 0)
        for kind, metrics in report["by_type"].items():
            if kind == "control_valid":
                self.assertEqual(metrics["fp"], 0)
                self.assertEqual(metrics["false_positive_rate"], 0.0)
                self.assertEqual(metrics["recall"], "N/A")
                self.assertEqual(metrics["false_negative_rate"], "N/A")
                self.assertEqual(metrics["correct_category_rate"], "N/A")
                self.assertEqual(metrics["correct_localization_rate"], "N/A")
                self.assertEqual(metrics["correct_severity_rate"], "N/A")
                self.assertEqual(metrics["precision"], "N/A")
            else:
                self.assertEqual(metrics["false_positive_rate"], "N/A")
            self.assertEqual(metrics["fn"], 0, kind)
            self.assertIn("false_positive_rate", metrics)
        text = bench.format_report(report)
        self.assertIn("N/A", text)
        self.assertIn("Overall:", text)

    def test_unrelated_warning_is_not_counted_as_fault_detection(self):
        from tools import electrical_mutation_bench as bench

        variation = {
            "id": "synthetic::unrelated",
            "base": "divider",
            "mutation_type": "synthetic_type",
            "netlist": "V1 in 0 0\nR1 in out 1k\nR2 out 0 1k\nC1 out loose 1u",
            "config": {"source": "V1", "output": "out"},
            "expected_fault": True,
            "expected_category": "voltage_constraint",
            "expected_components": ["R9"],
            "expected_nodes": [],
            "expected_severity": "error",
            "rationale": "Synthetic label intentionally unrelated to the audit warning.",
            "evidence": {},
        }
        report = bench.evaluate([variation])
        row = report["rows"][0]
        self.assertTrue(row["has_findings"])
        self.assertTrue(row["unrelated_only"])
        self.assertFalse(row["detected"])
        metrics = report["overall"]
        self.assertEqual(metrics["tp"], 0)
        self.assertEqual(metrics["fn"], 1)
        self.assertEqual(metrics["unrelated_fault_cases"], 1)
        self.assertEqual(metrics["precision"], 0.0)
        self.assertEqual(metrics["recall"], 0.0)
        self.assertEqual(metrics["false_positive_rate"], "N/A")

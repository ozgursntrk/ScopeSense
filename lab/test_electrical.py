from django.test import SimpleTestCase

from .experiment_cases import group, prepare, wiring_warnings
from .spice import circuit


class ElectricalTests(SimpleTestCase):
    def test_do_not_power_a_dangling_node(self):
        case = prepare({"netlist": "V1 s 0 0\nR1 s n9 1k\nR2 s p2 10k"})
        self.assertNotIn("VRAIL", case["netlist"])
        self.assertIn("n9", case["netlist"])

    def test_shorted_drive_through_jumpers(self):
        with self.assertRaisesRegex(ValueError, "shorted"):
            circuit("V1 out 0 0\nRA out j 0\nRB 0 j 0", {})

    def test_no_dc_return_on_capacitively_coupled_input(self):
        net = "V1 sig 0 0\nC1 sig g 1u\nE1 out 0 g out 100k"
        self.assertIn("DC return", str(wiring_warnings(net)))
        self.assertNotIn("DC return", str(wiring_warnings(net + "\nR1 g 0 ?")))

    def test_junction_bias_needs_a_real_ground_path(self):
        net = "V1 sig 0 0\nC1 sig g 1u\nE1 out 0 g out 100k\nD1 g ref DGEN"
        self.assertIn("DC return", str(wiring_warnings(net)))
        self.assertNotIn("DC return", str(wiring_warnings(net + "\nR1 ref 0 1k")))

    def test_schema_echo_never_shifts_task_numbers(self):
        items, links = group(
            [{"netlist": ["V1 in 0 0", "..."]}, {"netlist": "V1 s 0 0\nR1 s 0 1k"}]
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(links, {2: 1})

"""Electrical engineering verification across 10 analog circuit families, SPICE accuracy, and SVG consistency."""

import math
from xml.etree.ElementTree import fromstring

from django.test import SimpleTestCase

from .experiment_cases import prepare
from .schematic import svg
from .spice import SpiceRunner, expected, parse


def _assert_svg_matches_netlist(testcase, net, drawing):
    """Verify SVG is valid XML and every data-element's pins match the parsed SPICE netlist."""
    root = fromstring(drawing)
    rows = {name: pins for name, pins, _ in parse(net)}
    found = {}
    for el in root.iter():
        name = el.attrib.get("data-element")
        nodes = el.attrib.get("data-nodes")
        if name and nodes is not None:
            found[name] = nodes.split()
    # General and ladder renderers tag every component; verify pin fidelity for every tagged part
    for name, pins in found.items():
        if name in rows:
            testcase.assertEqual(
                set(pins), set(rows[name]), f"Schematic pin mismatch for {name}: {pins} vs {rows[name]}"
            )
            if name[0] in "QMDE":
                testcase.assertEqual(
                    pins, rows[name], f"Ordered pin mismatch for {name}: {pins} vs {rows[name]}"
                )
    return root, found


class CircuitFamiliesTests(SimpleTestCase):
    def setUp(self):
        self.runner = SpiceRunner()

    def test_rlc_series_resonance(self):
        # f0 = 1 / (2*pi*sqrt(10mH * 1uF)) = 1591.55 Hz
        net = "V1 in 0 0\nL1 in n1 10m\nC1 n1 out 1u\nR1 out 0 100"
        sim = self.runner.run(net, {"source": "V1", "output": "out", "frequency": 1591.55, "amplitude": 1})
        self.assertAlmostEqual(sim["gain"], 0.0, delta=0.15)
        self.assertAlmostEqual(sim["phase"], 0.0, delta=2.0)
        drawing = svg(net)
        _, found = _assert_svg_matches_netlist(self, net, drawing)
        self.assertEqual(set(found), {"V1", "L1", "C1", "R1"})

    def test_bjt_common_emitter_common_collector_and_common_base(self):
        # Common Emitter with output coupling cap & load (non-catalog part names)
        ce = (
            "V1 in 0 0\nVCC vcc 0 12\nRB1 vcc b 33k\nRB2 b 0 10k\n"
            "RC1 vcc c 2.2k\nRE1 e 0 470\nCE1 e 0 47u\nCIN in b 10u\nCOUT c out 10u\nRLOAD out 0 10k\n"
            "Q1 c b e Q200"
        )
        sim_ce = self.runner.run(ce, {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 0.005})
        self.assertGreater(sim_ce["gain"], 30.0)
        self.assertEqual(sim_ce["ee"]["devices"][0]["region"], "Active")
        _, found_ce = _assert_svg_matches_netlist(self, ce, svg(ce))
        self.assertIn("Q1", found_ce)
        self.assertIn("COUT", found_ce)

        # Common Collector (Emitter Follower): gain near 0 dB (~0.95..0.99), phase near 0 deg
        cc = (
            "V1 in 0 0\nVCC vcc 0 12\nR1 vcc b 47k\nR2 b 0 47k\n"
            "RE e 0 2.2k\nCI in b 10u\nCO e out 10u\nRL out 0 10k\n"
            "Q1 vcc b e Q200"
        )
        sim_cc = self.runner.run(cc, {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1})
        self.assertGreater(sim_cc["gain"], -1.0)
        self.assertLess(sim_cc["gain"], 0.1)
        self.assertAlmostEqual(sim_cc["phase"], 0.0, delta=5.0)
        self.assertEqual(sim_cc["ee"]["devices"][0]["region"], "Active")
        _, found_cc = _assert_svg_matches_netlist(self, cc, svg(cc))
        self.assertIn("Q1", found_cc)

        # Common Base: non-inverting voltage gain > 20 dB
        cb = (
            "V1 in 0 0\nVCC vcc 0 12\nR1 vcc b 33k\nR2 b 0 10k\nCB b 0 47u\n"
            "RC vcc c 2.2k\nRE e 0 1k\nCI in e 47u\nCO c out 10u\nRL out 0 10k\n"
            "Q1 c b e Q200"
        )
        sim_cb = self.runner.run(cb, {"source": "V1", "output": "out", "frequency": 5000, "amplitude": 0.005})
        self.assertGreater(sim_cb["gain"], 25.0)
        self.assertAlmostEqual(sim_cb["phase"], 0.0, delta=10.0)
        self.assertEqual(sim_cb["ee"]["devices"][0]["region"], "Active")
        _, found_cb = _assert_svg_matches_netlist(self, cb, svg(cb))
        self.assertIn("Q1", found_cb)

    def test_mosfet_common_source_and_opamp_inverting_and_active_filter(self):
        # MOSFET Common Source amplifier
        cs = (
            "V1 in 0 0\nVDD vdd 0 12\nR1 vdd g 1meg\nR2 g 0 500k\n"
            "RD vdd d 2.2k\nRS s 0 470\nCS s 0 47u\nCI in g 1u\nCO d out 1u\nRL out 0 22k\n"
            "M1 d g s s MN"
        )
        sim_cs = self.runner.run(cs, {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 0.02})
        self.assertGreater(sim_cs["gain"], 5.0)
        self.assertEqual(sim_cs["ee"]["devices"][0]["region"], "Saturation")
        _, found_cs = _assert_svg_matches_netlist(self, cs, svg(cs))
        self.assertIn("M1", found_cs)

        # Inverting Op-Amp: Av = -Rf / Ri = -10 => 20 dB, 180 deg
        inv = "V1 in 0 0\nRI in inv 1k\nRF inv out 10k\nE1 out 0 0 inv 100k"
        sim_inv = self.runner.run(inv, {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1})
        self.assertAlmostEqual(sim_inv["gain"], 20.0, delta=0.1)
        self.assertAlmostEqual(abs(sim_inv["phase"]), 180.0, delta=1.0)
        _, found_inv = _assert_svg_matches_netlist(self, inv, svg(inv))
        self.assertIn("E1", found_inv)
        self.assertIn("RF", found_inv)

        # Active Low-Pass Filter (inverting with parallel RF || CF): fc = 1/(2*pi*10k*10n) = 1591.55 Hz
        af = "V1 in 0 0\nRI in inv 1k\nRF inv out 10k\nCF inv out 10n\nE1 out 0 0 inv 100k"
        sim_af = self.runner.run(af, {"source": "V1", "output": "out", "frequency": 1591.55, "amplitude": 0.1})
        self.assertAlmostEqual(sim_af["gain"], 17.0, delta=0.2)
        _, found_af = _assert_svg_matches_netlist(self, af, svg(af))
        self.assertIn("CF", found_af)

    def test_multistage_and_differential_render_with_real_symbols(self):
        # 2-stage direct/capacitor-coupled NPN amplifier
        multi = (
            "V1 in 0 0\nVCC vcc 0 12\n"
            "R1 vcc b1 47k\nR2 b1 0 12k\nRC1 vcc c1 3.3k\nRE1 e1 0 1k\nQ1 c1 b1 e1 Q200\n"
            "C1 in b1 10u\nC2 c1 b2 10u\n"
            "R3 vcc b2 47k\nR4 b2 0 12k\nRC2 vcc out 3.3k\nRE2 e2 0 1k\nQ2 out b2 e2 Q200"
        )
        sim = self.runner.run(multi, {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 0.005})
        self.assertEqual([d["region"] for d in sim["ee"]["devices"]], ["Active", "Active"])
        drawing = svg(multi)
        # Never falls back to plain rect boxes for transistors
        self.assertNotIn("<rect", drawing)
        _, found = _assert_svg_matches_netlist(self, multi, drawing)
        self.assertTrue({"Q1", "Q2", "VCC", "V1"} <= set(found))

    def test_ee_diagnostics_detect_cutoff_saturation_and_rail_excess(self):
        # Cutoff BJT: base grounded through resistor, large AC drive causes clipped transient while AC gain ~ 0
        cutoff_net = "V1 in 0 0\nVCC vcc 0 12\nRB in b 10k\nRC vcc out 2.2k\nQ1 out b 0 QNPN"
        sim_cut = self.runner.run(cutoff_net, {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 3})
        self.assertEqual(sim_cut["ee"]["devices"][0]["region"], "Cutoff")
        self.assertTrue(any("cutoff" in n.lower() for n in sim_cut["ee"]["notes"]))
        self.assertTrue(any("separately" in n.lower() for n in sim_cut["ee"]["notes"]))

        # Saturated BJT: huge base current into 10k collector load
        sat_net = "V1 in 0 0\nVCC vcc 0 12\nRB vcc b 10k\nRC vcc out 10k\nQ1 out b 0 Q200"
        sim_sat = self.runner.run(sat_net, {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0})
        self.assertEqual(sim_sat["ee"]["devices"][0]["region"], "Saturation")
        self.assertTrue(any("saturated" in n.lower() for n in sim_sat["ee"]["notes"]))

        # Ideal op-amp exceeding +/-15 V rail
        over_net = "V1 in 0 0\nRI in inv 1k\nRF inv out 100k\nE1 out 0 0 inv 100k"
        sim_over = self.runner.run(over_net, {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.5})
        self.assertTrue(any("supply rails" in n.lower() for n in sim_over["ee"]["notes"]))

    def test_rms_at_frequency_includes_dc_offset(self):
        # Resistive divider with 5 V DC bias and 0.5 V peak AC: Vdc = 3.3333 V, Vac_peak = 0.3333 V
        net = "V1 in 0 5\nR1 in out 1k\nR2 out 0 2k"
        sim = self.runner.run(net, {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.5})
        rms_drive = expected(sim, "rms")
        rms_at_f = expected(sim, "rms", 1000)
        analytic = math.hypot(10 / 3, (1 / 3) / math.sqrt(2))
        self.assertAlmostEqual(rms_drive, analytic, places=3)
        self.assertAlmostEqual(rms_at_f, analytic, places=3)

    def test_adaptive_settling_for_slow_rectifier_reservoir(self):
        # Half-wave rectifier with series R and large reservoir capacitor:
        # Starts at 0 V DC in .op and charges slowly over >12 cycles at 1 kHz.
        net = "V1 in 0 0\nRS in a 220\nD1 a out DRECT\nC1 out 0 47u\nRL out 0 4.7k"
        sim = self.runner.run(net, {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 5})
        self.assertEqual(sim["settling_cycles"], 40)
        self.assertGreater(sim["offset"], 2.0)

    def test_multi_sine_sources_normalized_gracefully(self):
        raw = {
            "netlist": "V1 in1 0 sine(0 1 1k)\nV2 in2 0 sine(0 0.5 1k)\nR1 in1 out 1k\nR2 in2 out 1k\nR3 out 0 1k",
            "config": {"source": "V1", "output": "out"},
        }
        prepped = prepare(raw)
        self.assertEqual(prepped["config"]["source"], "V1")
        self.assertEqual(prepped["config"]["frequency"], 1000)
        self.assertTrue(any("Multiple sine sources" in u for u in prepped["uncertainties"]))
        sim = self.runner.run(prepped["netlist"], prepped["config"])
        self.assertGreater(sim["vpp"], 0.5)

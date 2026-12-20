"""Automated SVG geometry audit: guarantees zero component overlaps, zero rect boxes,
100% netlist-to-SVG element fidelity, and real connecting wires across diverse topologies."""

import math
import re
import xml.etree.ElementTree as ET

from django.test import SimpleTestCase

from lab import experiment_cases, handout, schematic, spice


def _extract_elements(svg_text):
    """Return list of (name, nodes, cx, cy) for every positioned <g data-element=...>."""
    root = ET.fromstring(svg_text)
    items = []
    for elem in root.iter():
        name = elem.attrib.get("data-element")
        if not name:
            continue
        tf = elem.attrib.get("transform", "")
        m = re.search(r"translate\(\s*([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\s*\)", tf)
        pos = (float(m[1]), float(m[2])) if m else None
        items.append((name, elem.attrib.get("data-nodes", ""), pos))
    return items


class SchematicGeometryAuditTests(SimpleTestCase):
    TOPOLOGIES = [
        (
            "Single-BJT Current Source (negative rail, open collector)",
            "Vee vee 0 -15\nR1 vee base 1k\nR2 base 0 1k\nR3 emitter vee 1000\nQ1 x base emitter QNPN",
        ),
        (
            "PPG Transimpedance Amplifier with parallel shunts on minus",
            "V1 rail_9 0 9\nD1 0 photodiode_pins DRECT\nR1 rail_9 photodiode_pins 10k\n"
            "R2 photodiode_pins 0 1.2k\nE1 out 0 0 photodiode_pins 100k\n"
            "R3 photodiode_pins out 1.5meg\nC1 photodiode_pins out 6.8n",
        ),
        (
            "Diff Pair with Resistive Tail",
            "V1 vin_p 0 0\nV2 vin_m 0 0\nVcc vcc 0 15\nVee vee 0 -15\n"
            "R1 vcc c1 12k\nR2 vcc c2 12k\nR3 vin_p 0 10k\nR4 vin_m 0 10k\n"
            "R5 e1 x 470\nR6 e2 x 470\nRx x vee 15k\nQ1 c1 vin_p e1 QNPN\nQ2 c2 vin_m e2 QNPN",
        ),
        (
            "Diff Pair with Active Tail Current Source Q3",
            "VCC rail_15 0 15\nVEE rail_n15 0 -15\nV1 vin_p 0 0\nV2 vin_m 0 0\n"
            "R_B1 vin_p 0 10k\nR_B2 vin_m 0 10k\nQ1 c1 vin_p e1 QNPN\nQ2 out vin_m e2 QNPN\n"
            "R_C1 rail_15 c1 12k\nR_C2 rail_15 out 12k\nR_E1 e1 x 470\nR_E2 e2 x 470\n"
            "Q3 x b3 e3 QNPN\nR1 b3 rail_n15 1.8k\nR2 0 b3 15k\nRE_source e3 rail_n15 1000",
        ),
        (
            "Improved Precision Rectifier",
            "V1 vin_source 0 0\nVCC vcc 0 15\nVEE vee 0 -15\nR1 vin_source 2 10k\n"
            "R2 2 out 10k\nE1 n_6 0 0 2 100k\nD1 out 2 D1N4148\nD2 n_6 out D1N4148",
        ),
        (
            "Simple Precision Rectifier",
            "V1 vin 0 0\nVCC vcc 0 15\nVEE vee 0 -15\nE1 n_out 0 vin out 100k\n"
            "D1 n_out out D1N4148\nR1 out 0 10k",
        ),
        (
            "Op-Amp + Complementary Push-Pull Output Stage",
            "V1 vin 0 0\nVCC vcc 0 15\nVEE vee 0 -15\nR1 0 2 10k\nR2 2 out 10k\n"
            "R3 vin 3 2k\nE1 n_6 0 3 2 100k\nQ1 vcc n_6 out QNPN\nQ2 vee n_6 out QPNP\nRL out 0 2.2k",
        ),
        (
            "3-Transistor Audio Push-Pull Amp (general channel-routed engine)",
            "VCC vcc 0 12\nV1 in 0 0\nC1 in b1 10u\nR1 vcc b1 100k\nR2 b1 0 22k\n"
            "Q1 c1 b1 e1 QNPN\nRC vcc c1 4.7k\nRE e1 0 1k\nQ2 vcc c1 out QNPN\nQ3 0 c1 out QPNP\nRL out 0 100",
        ),
        (
            "2-Stage BJT Cascode Amplifier (general channel-routed engine)",
            "VCC vcc 0 15\nV1 in 0 0\nC1 in b1 10u\nR1 vcc b2 22k\nR2 b2 b1 10k\nR3 b1 0 10k\n"
            "Q1 mid b1 e1 QNPN\nQ2 out b2 mid QNPN\nRC vcc out 4.7k\nRE e1 0 1k",
        ),
        (
            "Sallen-Key Active Low-Pass Filter",
            "V1 in 0 0\nR1 in n1 10k\nR2 n1 plus 10k\nC1 n1 out 10n\nC2 plus 0 10n\nE1 out 0 plus out 100k",
        ),
    ]

    def test_all_topologies_have_zero_overlaps_zero_rects_and_connected_wires(self):
        for label, net in self.TOPOLOGIES:
            with self.subTest(label=label):
                rows = spice.parse(net)
                svg = schematic.svg(net)
                self.assertNotIn("<rect", svg, f"Plain <rect> box found in {label}")
                self.assertIn("<polyline", svg, f"No connecting wires drawn in {label}")

                # Verify every SPICE element appears in the SVG with exact pin list
                elems = _extract_elements(svg)
                found = {name: nodes for name, nodes, _ in elems}
                for name, pins, _ in rows:
                    self.assertIn(name, found, f"Missing {name} in {label}")
                    self.assertEqual(
                        found[name], " ".join(pins), f"Pin mismatch on {name} in {label}"
                    )

                # Verify NO two positioned component symbols overlap each other!
                positioned = [(name, pos) for name, _, pos in elems if pos is not None]
                for i in range(len(positioned)):
                    for j in range(i + 1, len(positioned)):
                        n1, (x1, y1) = positioned[i]
                        n2, (x2, y2) = positioned[j]
                        dist = math.hypot(x1 - x2, y1 - y2)
                        self.assertGreaterEqual(
                            dist,
                            45.0,
                            f"Overlapping components {n1}({x1:.0f},{y1:.0f}) and {n2}({x2:.0f},{y2:.0f}) in {label} (dist={dist:.1f}px)",
                        )

    def test_symbolic_passive_values_normalize_to_question_mark(self):
        # Fixes LM6132 'R1 out 2 R1' and Comparator 'R1 3 0 R1', 'R2 3 0 R2'
        self.assertEqual(experiment_cases.clean_value("R1", kind="R", name="R1"), "?")
        self.assertEqual(experiment_cases.clean_value("R2", kind="R", name="R2"), "?")
        self.assertEqual(experiment_cases.clean_value("RL", kind="R", name="RL"), "?")
        self.assertEqual(experiment_cases.clean_value("C", kind="C", name="C1"), "?")
        self.assertEqual(experiment_cases.clean_value("10k", kind="R", name="R1"), "10k")
        self.assertEqual(experiment_cases.clean_value("1.5meg", kind="R", name="R3"), "1.5meg")

        lm6132 = handout.review(
            {
                "figure": "Figure 2B",
                "page": 7,
                "title": "LM6132 non-inverting amplifier",
                "netlist": [
                    "V1 vin 0 0",
                    "R_in vin 0 15k",
                    "E1 out 0 vin 2 100k",
                    "R1 out 2 R1",
                    "R2 2 0 15k",
                ],
                "config": {
                    "source": "V1",
                    "output": "out",
                    "frequency": 1000,
                    "amplitude": 0.5,
                    "waveform": "sine",
                },
            }
        )
        self.assertEqual(lm6132["missing"], ["R1"])
        self.assertNotIn("Invalid SPICE value", " ".join(lm6132.get("warnings") or []))

    def test_unresolved_preview_does_not_invent_a_simulation(self):
        result = handout.review(
            {
                "title": "Unknown divider",
                "netlist": ["V1 a 0 0", "R1 a b ?", "R2 b 0 2k", "E1 z 0 b open 100k"],
                "config": {"source": "V1", "output": "z", "frequency": 600, "amplitude": 1},
            }
        )
        self.assertFalse(result["ok"])
        self.assertNotIn("simulation", result)
        self.assertIn("?", result["svg"])
        self.assertIn("inverting (-) pin open", " ".join(result["warnings"]))

    def test_complementary_pins_must_be_reviewed(self):
        net = "V1 a 0 0\nQ3 load a 0 QNPN\nQ4 load a 0 QPNP\nRL load 0 8"
        self.assertIn("collector and emitter", " ".join(experiment_cases.wiring_warnings(net)))
        self.assertFalse(
            experiment_cases.wiring_warnings(net.replace("load a 0 QPNP", "g a load QPNP"))
        )

    def test_output_port_past_last_parallel_load(self):
        net = "V1 vin 0 0\nRS vin sense 1k\nL1 sense 0 5m\nRP sense 0 12k\nC1 sense 0 10n"
        root = ET.fromstring(schematic.svg(net))
        port = next(e for e in root.iter() if e.get("fill") == "white" and e.get("r") == "5")
        ends = [float(e.get("data-ends").split()[0]) for e in root.iter() if e.get("data-ends")]
        self.assertGreater(float(port.get("cx")), max(ends))

    def test_emitter_arrows_and_feedback_endpoints(self):
        # Two otherwise identical circuits, feedback from the driver vs the load.
        base = """V1 vin 0 0
VCC vp 0 15
VEE vn 0 -15
RIN vin 0 2k
RG inv 0 10k
RF inv {} 10k
E1 drive 0 vin inv 100k
Q1 vp drive out QNPN
Q2 vn drive out QPNP
RL out 0 2.2k"""
        for target in ("out", "drive"):
            net = base.format(target)
            root = ET.fromstring(schematic.svg(net))
            parts = {e.get("data-element"): e for e in root.iter() if e.get("data-element")}
            self.assertIn("scale(1 -1)", parts["Q2"].get("transform"))
            top = next(e for e in root if e.tag.endswith("g"))
            positions = {n: xy for n, _, xy in _extract_elements(schematic.svg(net))}
            pos = positions.__getitem__
            x, y = pos("Q1")
            x2, y2 = pos("Q2")
            self.assertEqual(x, x2)
            self.assertIn(f"{x:g},{y + 48:g} {x:g},{y2 - 48:g}", [e.get("points") for e in top])
            xf, yf = pos("RF")
            ex, ey = pos("E1")
            self.assertIn(
                f"{2 * xf - 275:g},{ey:g} {2 * xf - 275:g},{yf:g}", [e.get("points") for e in top]
            )
            self.assertEqual(2 * xf - 275, pos("RL")[0] if target == "out" else x - 90)
            result = spice.SpiceRunner().run(
                net, dict(source="V1", amplitude=0.25, frequency=500, output="out")
            )
            if target == "out":
                self.assertAlmostEqual(result["vpp"], 1, delta=0.02)
            else:
                self.assertLess(result["vpp"], 0.05)

    def test_cascaded_stages_follow_connectivity(self):
        from .schematics_general import Canvas
        from .stage_layout import cascade

        for length in range(2, 7):
            net = ["VS s 0 0", "VP p 0 12", "CIN s b0 10u"]
            for i in range(length):
                net.extend(
                    [f"Q{i} b{i + 1} b{i} e{i} QNPN", f"RA{i} p b{i + 1} 1k", f"RB{i} e{i} 0 100"]
                )
            for ordered in (net, net[::-1]):
                rows = spice.parse("\n".join(ordered))
                drawing = cascade(rows, Canvas())
                elements = _extract_elements(drawing)
                self.assertEqual(
                    {name: nodes for name, nodes, _ in elements},
                    {n: " ".join(p) for n, p, _ in rows},
                )
                xs = {name: pos[0] for name, _, pos in elements}
                self.assertTrue(all(xs[f"Q{i}"] < xs[f"Q{i + 1}"] for i in range(length - 1)))

    def test_pullup_uses_a_vertical_branch(self):
        net = "V1 src 0 0\nVS rail 0 12\nR9 y rail 5k\nR1 ref rail 2k\nR2 ref 0 1k\nE2 y 0 src ref 100k"
        root = ET.fromstring(schematic.svg(net))
        pull = next(e for e in root.iter() if e.get("data-element") == "R9")
        self.assertIn("rotate(-90)", pull.get("transform"))
        self.assertNotIn("Auxiliary", ET.tostring(root, encoding="unicode"))

    def test_visual_repair_retains_unknowns_and_compares_original(self):
        import io
        from unittest.mock import patch

        from pypdf import PdfWriter

        from lab.handout_reader import needs_visual_repair, repair_failed

        f = io.BytesIO()
        w = PdfWriter()
        w.add_blank_page(width=200, height=200)
        w.write(f)
        draft = handout.review(
            {
                "title": "Follower",
                "page": 1,
                "netlist": ["V1 sig 0 0", "E1 out 0 sig orphan 100k", "RL out 0 ?"],
                "config": dict(source="V1", output="out", frequency=500, amplitude=1),
            }
        )
        self.assertTrue(needs_visual_repair(draft))
        for v in ("?", "1000"):
            response = {
                "fixes": [
                    dict(index=0, netlist=["V1 sig 0 0", "E1 out 0 sig out 100k", "RL out 0 " + v])
                ]
            }
            with patch("lab.assistant.cloud", return_value=response):
                result = repair_failed(f.getvalue(), [""], [draft])[0]
            self.assertIn("RL", result["missing"])
            if v == "?":
                self.assertIn("orphan", result["original_wiring"])
                self.assertNotIn("orphan", result["netlist"])
                self.assertFalse(needs_visual_repair(result))
            else:
                self.assertIs(result, draft)

    def test_macro_names_do_not_replace_user_parts(self):
        net = "V1 sig 0 0\nE1 out 0 sig out 100k\nROPE1 out 0 1k\nCOPE1 out 0 1n"
        deck, *_ = spice.circuit(net, dict(source="V1", output="out"))
        self.assertIn("ROPE1X ", deck)
        self.assertIn("COPE1X ", deck)

    def test_bulk_and_feedback_layouts(self):
        from .schematics_general import general_svg

        examples = [
            "V0 a 0 0\nCX t a 3n\nCY h t 10n\nRX 0 h 1k\nRY z t 5k\nEA z 0 h z 100k",
            "VDD a 0 9\nRX p a 2k\nRY a y 4k\nRZ z a 3k\nMB y p 0 0 MN\nMA p p 0 0 MN\nMC z p 0 0 MN",
        ]
        for net in examples:
            rows = spice.parse(net)
            drawing = general_svg(rows)
            self.assertNotIn("Auxiliary", drawing)
            self.assertNotIn("G:", drawing)
            self.assertEqual(
                sorted((n, p) for n, p, _ in _extract_elements(drawing)),
                sorted((n, " ".join(p)) for n, p, _ in rows),
            )
        bulk = "VA a 0 9\nVB sub 0 -5\nMX a a 0 sub MN"
        self.assertIn("B:sub", general_svg(spice.parse(bulk)))

    def test_additional_feedback_and_bias_networks(self):
        examples = [
            "V1 s 0 0\nR1 s n 2k\nR2 n z 1k\nR3 p 0 1k\nE1 z 0 p n 100k",
            "V1 s 0 0\nR1 s n 1k\nR2 n z 1meg\nC1 n z 10n\nE1 z 0 0 n 100k",
            "V1 s 0 0\nC1 s n 2n\nR2 n z 3k\nE1 z 0 0 n 100k",
            "V1 s 0 0\nV2 t 0 0\nRA s x 1k\nRB t x 2k\nRC x y 4k\nEA y 0 0 x 100k",
            "V1 s 0 0\nE1 y 0 s y 100k",
            "V1 s 0 0\nR1 z p 4k\nR2 p 0 1k\nE1 z 0 p s 100k",
            "V1 p 0 10\nR1 z y 10k\nR2 y 0 1k\nR3 z x 1k\nC1 x 0 1u\nE1 z 0 y x 100k",
            "V1 s 0 0\nV2 p 0 9\nRA p y 10k\nRB y 0 3k\nRPU p z 1k\nE1 z 0 s y 100k",
            "V1 s 0 0\nVP p 0 8\nQA p s b QNPN\nQB p b z QNPN\nRL z 0 1k",
            "V1 s 0 0\nVP p 0 9\nRA p n 100k\nRB n 0 10k\nC1 s x 10u\nRS x n 100\nQA p n z QNPN\nRL z 0 2k",
            "V1 s 0 0\nR1 s x 10k\nR2 x z 20k\nE1 d 0 y x 100k\nQ1 z d 0 QNPN\nQ2 z d 0 QPNP\nRL z 0 3k",
        ]
        from lab.schematics_general import general_svg

        for net in examples:
            with self.subTest(net=net):
                rows = spice.parse(net)
                drawing = general_svg(rows)
                elems = _extract_elements(drawing)
                self.assertEqual(
                    sorted((n, p) for n, p, _ in elems),
                    sorted((n, " ".join(p)) for n, p, _ in rows),
                )
                root = ET.fromstring(drawing)
                x, y, w, h = map(float, root.get("viewBox").split())
                for label in root.iter("{http://www.w3.org/2000/svg}text"):
                    self.assertTrue(x < float(label.get("x")) < x + w)
                    self.assertTrue(y < float(label.get("y")) < y + h)

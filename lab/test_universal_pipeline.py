"""Tests for universal SPICE normalization, chunked Flash PDF reading, and wired schematics."""

import io
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from lab import assistant, experiment_cases, handout, handout_reader, import_jobs, schematic, spice


class UniversalSpiceAndSchematicTests(SimpleTestCase):
    def test_sanitize_node_names_and_differential_pair_simulation(self):
        item = {
            "figure": "Figure 1",
            "page": 1,
            "title": "Long-Tailed Differential Pair",
            "netlist": [
                "V1 vin+ 0 0",
                "V2 vin- 0 0",
                "Vcc vcc 0 15",
                "Vee vee 0 -15",
                "R1 vcc c1 12k",
                "R2 vcc c2 12k",
                "R3 vin+ 0 10k",
                "R4 vin- 0 10k",
                "R5 e1 x 470",
                "R6 e2 x 470",
                "Rx x vee 15k",
                "Q1 c1 vin+ e1 2N3904",
                "Q2 c2 vin- e2 LM394",
            ],
            "config": {
                "source": "V1",
                "output": "c2",
                "frequency": 1000,
                "amplitude": 0.05,
                "waveform": "sine",
            },
            "metrics": ["dc", "vpp", "gain"],
        }
        res = handout.review(item)
        self.assertTrue(res["ok"], res.get("warnings"))
        self.assertIn("vin_p", res["netlist"])
        self.assertIn("vin_m", res["netlist"])
        # Symmetrical differential pair should bias both BJTs in Active region
        devices = {d["name"]: d for d in res["simulation"]["ee"]["devices"]}
        self.assertEqual(devices["Q1"]["region"], "Active")
        self.assertEqual(devices["Q2"]["region"], "Active")
        # Symmetrical differential pair SVG should render real BJT symbols, no rect boxes
        self.assertNotIn("<rect", res["svg"])
        for elem in ("Q1", "Q2", "RX", "R1", "R2", "R5", "R6"):
            self.assertIn(f'data-element="{elem}"', res["svg"])

    def test_jedec_model_aliases_and_specialty_diode_rejection(self):
        self.assertEqual(spice.resolve_model("D", "D1N914"), "D1N4148")
        self.assertEqual(spice.resolve_model("D", "1N4007"), "DRECT")
        self.assertEqual(spice.resolve_model("Q", "2N3904"), "QNPN")
        self.assertEqual(spice.resolve_model("Q", "BC557"), "QPNP")
        self.assertEqual(spice.resolve_model("M", "2N7000"), "MN")
        self.assertEqual(spice.resolve_model("M", "BS250"), "MP")
        # Specialty / unsupported models must never be silently mis-mapped
        self.assertIsNone(spice.resolve_model("D", "1N4733A"))
        self.assertIsNone(spice.resolve_model("Q", "BADMODEL"))
        self.assertIsNone(spice.resolve_model("D", "2N3904"))

        rows = spice.parse("V1 in 0 0\nR1 in out 1k\nD1 out 0 D1N914")
        self.assertEqual(rows[2][2], "D1N4148")

    def test_ideal_opamp_supply_rails_and_variant_isolation(self):
        item = {
            "figure": "Figure 2",
            "page": 5,
            "title": "Inverting Op-Amp",
            "netlist": [
                "V1 vin 0 0",
                "Vcc vcc 0 15",
                "Vee vee 0 -15",
                "R1 vin inv 15k",
                "R2 inv out 15k",
                "R3 plus 0 7.5k",
                "E1 out 0 plus inv 100k",
            ],
            "config": {
                "source": "V1",
                "output": "out",
                "frequency": 1000,
                "amplitude": 0.1,
                "waveform": "sine",
            },
            "variants": [
                {"label": "Gain -10 (R3 unknown)", "values": {"R2": "150k", "R3": "?"}},
                {"label": "Gain -2", "values": {"R2": "30k"}},
            ],
            "metrics": ["vpp", "gain"],
        }
        res = handout.review(item)
        # Base circuit must stay valid even though one variant has an unknown R3=?
        self.assertTrue(res["ok"], res.get("warnings"))
        self.assertAlmostEqual(res["simulation"]["gain"], 0.0, delta=0.2)
        self.assertEqual(len(res.get("comparisons") or []), 1)
        self.assertAlmostEqual(res["comparisons"][0]["gain"], 6.02, delta=0.2)
        # No false single-ended wire warnings for vcc/vee on an ideal op-amp
        joined = " ".join(res.get("warnings") or [])
        self.assertNotIn("single-ended wires", joined)
        self.assertIn("Skipped setting", joined)
        # Connected op-amp SVG renders rail pins cleanly with zero rect boxes
        self.assertNotIn("<rect", res["svg"])
        self.assertIn('data-element="E1"', res["svg"])
        self.assertIn('data-element="VCC"', res["svg"])

    def test_dynamic_single_supply_opamp_rail_warning(self):
        net = "V1 vin 0 3\nVcc vcc 0 5\nR1 vin inv 10k\nR2 inv out 30k\nE1 out 0 0 inv 100k"
        sim = spice.SpiceRunner().run(
            net, {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.1, "waveform": "sine"}
        )
        notes = " ".join(sim["ee"]["notes"])
        self.assertIn("clips/saturates", notes)
        self.assertIn("+5 V", notes)
        self.assertAlmostEqual(sim["dc"], 0.0, delta=0.05)

    def test_general_orthogonal_wired_schematic_for_opamp_push_pull(self):
        net = (
            "V1 vin 0 0\n"
            "Vcc vcc 0 15\n"
            "Vee vee 0 -15\n"
            "R1 0 2 10k\n"
            "R2 2 out 10k\n"
            "R3 vin 3 2k\n"
            "E1 n_6 0 3 2 100k\n"
            "Q1 vcc n_6 out QNPN\n"
            "Q2 vee n_6 out QPNP\n"
            "RL out 0 2.2k"
        )
        drawing = schematic.svg(net)
        self.assertNotIn("<rect", drawing)
        self.assertIn("<path", drawing)
        self.assertIn("<polyline", drawing)
        for elem in ("E1", "Q1", "Q2", "RL", "R1", "R2", "R3"):
            self.assertIn(f'data-element="{elem}"', drawing)
        # Verify Class-B push-pull inside op-amp feedback converges via relaxed solver fallback
        sim = spice.SpiceRunner().run(
            net, {"source": "V1", "output": "out", "frequency": 500, "amplitude": 0.25, "waveform": "sine"}
        )
        self.assertAlmostEqual(sim["vpp"], 1.0, delta=0.05)

    def test_floating_node_diagnostic_and_precision_rectifier_series_feedback(self):
        floating_net = (
            "V1 vin 0 0\nVCC vcc 0 15\nVEE vee 0 -15\n"
            "E1 n_out 0 vin 2 100k\nD1 n_out out D1N4148\nR1 out 0 10k"
        )
        with self.assertRaises(ValueError) as ctx:
            spice.SpiceRunner().run(
                floating_net,
                {"source": "V1", "output": "out", "frequency": 60, "amplitude": 2.5, "waveform": "sine"},
            )
        self.assertIn("Floating node '2'", str(ctx.exception))

        fixed_net = floating_net.replace("vin 2 100k", "vin out 100k")
        sim = spice.SpiceRunner().run(
            fixed_net,
            {"source": "V1", "output": "out", "frequency": 60, "amplitude": 2.5, "waveform": "sine"},
        )
        self.assertGreater(sim["vpp"], 2.3)
        drawing = schematic.svg(fixed_net)
        self.assertNotIn("<rect", drawing)
        self.assertIn('data-element="D1"', drawing)
        self.assertIn('data-element="R1"', drawing)

    def test_chunk_planning_slicing_and_merging(self):
        pages = [f"Experiment {i // 3 + 1}: Section {i}\nBody text" if i % 3 == 0 else f"Page {i + 1}" for i in range(18)]
        chunks = handout_reader.plan_chunks(pages, max_pages=6)
        self.assertGreaterEqual(len(chunks), 3)
        self.assertEqual(chunks[0][0], 1)
        self.assertEqual(chunks[-1][1], 18)
        for a, b in chunks:
            self.assertLessEqual(b - a + 1, 6)
        # Verify contiguous coverage with no gaps
        for (a1, b1), (a2, b2) in zip(chunks, chunks[1:]):
            self.assertEqual(b1 + 1, a2)

        # Verify pypdf slice_pdf on a real in-memory 8-page PDF
        from pypdf import PdfReader, PdfWriter

        writer = PdfWriter()
        for _ in range(8):
            writer.add_blank_page(width=200, height=200)
        buf = io.BytesIO()
        writer.write(buf)
        sliced = handout_reader.slice_pdf(buf.getvalue(), 4, 7)
        self.assertEqual(len(PdfReader(io.BytesIO(sliced)).pages), 4)

        # Verify merge_chunks remaps local pages & step circuit indices
        merged = handout_reader.merge_chunks(
            [
                (
                    1,
                    5,
                    {
                        "circuits": [{"figure": "Fig 1", "page": 2, "title": "Diff Pair", "netlist": ["V1 in 0 0"]}],
                        "steps": [{"page": 2, "title": "Build Fig 1", "circuit": 1}],
                    },
                ),
                (
                    6,
                    10,
                    {
                        "circuits": [
                            {"figure": "Fig 3a", "page": 3, "title": "Adder", "netlist": ["V1 in 0 0"]},
                            {"figure": "Fig 3b", "page": 3, "title": "Follower", "netlist": ["V1 in 0 0"]},
                        ],
                        "steps": [
                            {"page": 3, "title": "Build 3a", "circuit": 1},
                            {"page": 3, "title": "Build 3b", "circuit": 2},
                        ],
                    },
                ),
            ]
        )
        self.assertEqual(len(merged["circuits"]), 3)
        self.assertEqual([c["page"] for c in merged["circuits"]], [2, 8, 8])
        self.assertEqual([s["circuit"] for s in merged["steps"]], [1, 2, 3])
        self.assertEqual([s["page"] for s in merged["steps"]], [2, 8, 8])

    def test_handout_quality_preset_and_openai_compat_routing(self):
        self.assertEqual(assistant.resolve_handout_model("accurate"), "gemini-3-flash-preview")
        self.assertEqual(assistant.resolve_handout_model("pro"), "gemini-3.1-pro-preview")
        self.assertEqual(assistant.resolve_handout_model("fast"), "gemini-3.1-flash-lite")

        fake_resp = MagicMock()
        fake_resp.json.return_value = {
            "choices": [{"message": {"content": '{"circuits": [], "steps": []}'}}]
        }
        with (
            patch.dict(
                "os.environ",
                {
                    "ENABLE_OPENAI_COMPAT": "1",
                    "OPENAI_COMPAT_URL": "https://example.invalid/v1",
                    "OPENAI_COMPAT_KEY": "sk-test",
                    "OPENAI_COMPAT_MODEL": "qwen-vl-max",
                },
            ),
            patch("lab.assistant.requests.post", return_value=fake_resp) as post,
        ):
            self.assertTrue(assistant.openai_compat_enabled())
            out = assistant.openai_compat("Extract", [], structured=True)
            self.assertEqual(out, {"circuits": [], "steps": []})
            self.assertTrue(post.call_args.args[0].endswith("/v1/chat/completions"))

        # Verify cache key separates quality presets so Flash & Flash-Lite never collide
        self.assertEqual(import_jobs.CACHE_VERSION, "v5")
        # Verify single-ended m15/15 rail inference on transistor pins
        notes = []
        inferred = experiment_cases.rails(
            "V1 vin 0 0\nQ1 15 b out QNPN\nQ2 m15 b out QPNP\nRL out 0 1k", {}, notes
        )
        self.assertIn("rail_n15", inferred)
        self.assertIn("rail_p15", inferred)
        self.assertIn("-15", inferred)
        # Verify partial fill preserves remaining missing fields cleanly
        net_p, cfg_p = experiment_cases.fill(
            "V1 vin 0 0\nR1 vin out R1\nR2 out 0 10k",
            {"source": "V1", "output": "out", "frequency": 1000, "amplitude": "?"},
            {"@amplitude": "2"},
            partial=True,
        )
        self.assertEqual(cfg_p["amplitude"], 2.0)
        self.assertEqual(experiment_cases.unknowns(net_p, cfg_p), ["R1"])
        self.assertEqual(experiment_cases.sanitize_node("Vin+"), "vin_p")
        self.assertEqual(experiment_cases.sanitize_node("Vin-"), "vin_m")
        self.assertEqual(experiment_cases.sanitize_node("+15V"), "+15V")
        self.assertEqual(experiment_cases.clean_value("6.8nf"), "6.8n")
        self.assertEqual(experiment_cases.clean_value("10uf"), "10u")
        self.assertEqual(experiment_cases.clean_value("1.5Meg"), "1.5meg")
        self.assertEqual(experiment_cases.clean_value("10mv"), "10m")
        self.assertEqual(experiment_cases.clean_value("10f"), "10f")
        # Single-letter component names normalize cleanly to C1/R1 (never CAUTO6)
        cleaned = experiment_cases.normal_net(["V1 in 0 0", "R in out 1k", "C out 0 ?"])
        self.assertIn("R1 in out 1k", cleaned)
        self.assertIn("C1 out 0 ?", cleaned)
        self.assertNotIn("AUTO", cleaned)

    def test_diff_pair_with_active_tail_current_source_and_batched_repair(self):
        net = (
            "VCC rail_15 0 15\nVEE rail_n15 0 -15\nV1 vin_p 0 0\nV2 vin_m 0 0\n"
            "R_B1 vin_p 0 10k\nR_B2 vin_m 0 10k\nQ1 c1 vin_p e1 QNPN\nQ2 out vin_m e2 QNPN\n"
            "R_C1 rail_15 c1 12k\nR_C2 rail_15 out 12k\nR_E1 e1 x 470\nR_E2 e2 x 470\n"
            "Q3 x b3 e3 QNPN\nR1 b3 rail_n15 1.8k\nR2 0 b3 15k\nRE_source e3 rail_n15 1000"
        )
        sim = spice.SpiceRunner().run(
            net, {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 0.05, "waveform": "sine"}
        )
        regions = {d["name"]: d["region"] for d in sim["ee"]["devices"]}
        self.assertEqual(regions, {"Q1": "Active", "Q2": "Active", "Q3": "Active"})
        drawing = schematic.svg(net)
        self.assertNotIn("<rect", drawing)
        for el in ("Q1", "Q2", "Q3", "RE_SOURCE", "R1", "R2"):
            self.assertIn(f'data-element="{el}"', drawing)

        # Verify batched visual self-repair fixes a floating-node op-amp draft cleanly
        broken = handout.review(
            {
                "figure": "Fig 5a",
                "page": 1,
                "title": "Simple Rectifier",
                "netlist": [
                    "V1 vin 0 0",
                    "E1 n_out 0 vin 2 100k",
                    "D1 n_out out D1N4148",
                    "R1 out 0 10k",
                ],
                "config": {"source": "V1", "output": "out", "frequency": 60, "amplitude": 2.5, "waveform": "sine"},
            }
        )
        self.assertFalse(broken["ok"])
        from pypdf import PdfWriter

        w = PdfWriter()
        w.add_blank_page(width=200, height=200)
        buf = io.BytesIO()
        w.write(buf)
        fixed_reply = {
            "fixes": [
                {
                    "index": 0,
                    "netlist": ["V1 vin 0 0", "E1 n_out 0 vin out 100k", "D1 n_out out D1N4148", "R1 out 0 10k"],
                    "config": {"source": "V1", "output": "out", "frequency": 60, "amplitude": 2.5, "waveform": "sine"},
                    "note": "Connected inverting input directly to out",
                }
            ]
        }
        with patch("lab.assistant.cloud", return_value=fixed_reply):
            repaired = handout_reader.repair_failed(buf.getvalue(), ["Page 1"], [broken])
        self.assertTrue(repaired[0]["ok"])
        self.assertTrue(any("Auto-repaired" in w for w in repaired[0]["warnings"]))

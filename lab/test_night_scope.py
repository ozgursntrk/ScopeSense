"""Synthetic regression tests for reliable oscilloscope trace and transfer analysis."""

import math

import numpy as np
from django.test import SimpleTestCase

from tools.night_scope_bench import make_photo, make_scope_png, wrap_deg

from . import signals
from .trace import trace_image, transfer
from .vision import locate


def channel(color, amp, phase=0.0, *, offset=0.0, vdiv=1.0, **extra):
    return {
        "color": color,
        "amp": amp,
        "phase": phase,
        "offset": offset,
        "vdiv": vdiv,
        **extra,
    }


def trace(raw, color, *, vdiv=1.0, sdiv=0.0005, **extra):
    t, y, _, info = trace_image(
        raw, {"channel": color, "vdiv": vdiv, "sdiv": sdiv, **extra}
    )
    return t, y, info, signals.metrics(t, y)


class NightScopeTests(SimpleTestCase):
    def test_clean_colours_and_channel_divisions_remain_accurate(self):
        cases = [
            ("yellow", 1.0, 1.0, 0.0005, 1000.0, 2.0),
            ("cyan", 0.4, 0.2, 0.0002, 2500.0, 0.8),
            ("green", 1.1, 0.5, 0.000625, 800.0, 2.2),
            ("magenta", 0.8, 1.0, 0.0005, 1000.0, 1.6),
        ]
        for color, amp, vdiv, sdiv, freq, vpp in cases:
            with self.subTest(color=color):
                raw = make_scope_png(
                    [channel(color, amp, 40.0, offset=0.2, vdiv=vdiv)],
                    freq=freq,
                    sdiv=sdiv,
                    vdiv=vdiv,
                )
                _, _, info, m = trace(raw, color, vdiv=vdiv, sdiv=sdiv)
                self.assertAlmostEqual(m["frequency"], freq, delta=freq * 0.01)
                self.assertAlmostEqual(m["vpp"], vpp, delta=vpp * 0.03)
                self.assertGreater(info["confidence"], 0.90)
                self.assertEqual(info["quality"], "High")
                self.assertEqual(info["suggestions"], [])

    def test_coloured_grid_text_does_not_corrupt_waveform(self):
        short = make_scope_png(
            [channel("yellow", 1.0)],
            labels=[(0.02, 0.01, "CH1", "yellow")],
        )
        long = make_scope_png(
            [channel("yellow", 1.0)],
            labels=[
                (0.02, 0.01, "CH1 1.00V/div", "yellow"),
                (0.58, 0.01, "Freq 1.000kHz  Vpp 2.00V", "yellow"),
            ],
        )
        bottom = make_scope_png(
            [channel("magenta", 0.9, 70.0)],
            labels=[
                (0.02, 0.94, "CH2 1.00V/div", "magenta"),
                (0.60, 0.94, "M 500us/div", "magenta"),
            ],
        )
        for name, raw, color, vpp in [
            ("short", short, "yellow", 2.0),
            ("long", long, "yellow", 2.0),
            ("bottom", bottom, "magenta", 1.8),
        ]:
            with self.subTest(label=name):
                _, _, info, m = trace(raw, color)
                self.assertAlmostEqual(m["frequency"], 1000.0, delta=15.0)
                self.assertAlmostEqual(m["vpp"], vpp, delta=vpp * 0.04)
                self.assertGreater(info["confidence"], 0.85)
                self.assertLess(m["thd"], 5.0)

    def test_flat_topped_and_grid_clipped_waves_are_flagged_not_trusted(self):
        flat = make_scope_png([channel("yellow", 1.2, clip_limit=0.8)])
        _, _, flat_info, flat_m = trace(flat, "yellow")
        self.assertAlmostEqual(flat_m["vpp"], 1.6, delta=0.05)
        self.assertTrue(flat_info["clipped"])
        self.assertTrue(flat_info["flat_top"])
        self.assertEqual(flat_info["quality"], "Low")
        self.assertLessEqual(flat_info["confidence"], 0.55)
        self.assertTrue(
            any("flatten" in tip.lower() or "clip" in tip.lower() for tip in flat_info["suggestions"])
        )

        mild = make_scope_png([channel("yellow", 1.2, clip_limit=1.1)])
        _, _, mild_info, mild_m = trace(mild, "yellow")
        self.assertGreater(abs(mild_m["vpp"] - 2.4), 0.15)
        self.assertTrue(mild_info["flat_top"])
        self.assertEqual(mild_info["quality"], "Low")
        self.assertLessEqual(mild_info["confidence"], 0.55)

        edge = make_scope_png([channel("yellow", 4.5)])
        _, _, edge_info, _ = trace(edge, "yellow")
        self.assertTrue(edge_info["clipped"])
        self.assertEqual(edge_info["quality"], "Low")
        self.assertLessEqual(edge_info["confidence"], 0.55)
        self.assertTrue(any("volts/div" in tip.lower() for tip in edge_info["suggestions"]))

    def test_long_missing_span_is_rejected_and_short_gap_kept(self):
        short = make_scope_png([channel("yellow", 1.0)], missing=[(420, 455)])
        _, _, short_info, short_m = trace(short, "yellow")
        self.assertAlmostEqual(short_m["frequency"], 1000.0, delta=15.0)
        self.assertAlmostEqual(short_m["vpp"], 2.0, delta=0.08)
        self.assertLess(short_info["confidence"], 0.95)
        self.assertFalse(short_info["auto_evaluation_eligible"])
        self.assertFalse(short_info["measurement_reliability"]["amplitude"]["auto_usable"])
        self.assertEqual(
            short_info["measurement_reliability"]["amplitude"]["reason"],
            "partial_trace_gap_interpolated",
        )

        for name, raw in [
            ("missing", make_scope_png([channel("yellow", 1.0)], missing=[(340, 560)])),
            ("glare", make_scope_png([channel("yellow", 1.0)], glare=(300, 0, 500, 801))),
        ]:
            with self.subTest(case=name):
                with self.assertRaisesRegex(ValueError, "missing|obscured|gap"):
                    trace(raw, "yellow")

    def test_noisy_trace_amplitude_is_visibly_downgraded(self):
        clean = make_scope_png([channel("yellow", 1.0)])
        noisy = make_scope_png([channel("yellow", 1.0, jitter_px=7.0)], seed=7, blur=0.6)
        _, _, clean_info, _ = trace(clean, "yellow")
        _, _, noisy_info, noisy_m = trace(noisy, "yellow")
        self.assertGreater(clean_info["confidence"], 0.90)
        self.assertLess(noisy_info["confidence"], clean_info["confidence"] - 0.15)
        self.assertLess(noisy_info["confidence"], 0.80)
        self.assertTrue(any("noisy" in tip.lower() for tip in noisy_info["suggestions"]))
        self.assertAlmostEqual(noisy_m["frequency"], 1000.0, delta=15.0)

    def test_perspective_magenta_only_photo_is_located_and_measured(self):
        raw = make_photo(make_scope_png([channel("magenta", 1.0, 25.0)]))
        screen = locate(raw)
        self.assertGreater(float(np.ptp(screen.corners[:, 0])), 500)
        self.assertLess(screen.panel.shape[1], screen.image.shape[1])
        _, _, info, m = trace(raw, "magenta")
        self.assertAlmostEqual(m["frequency"], 1000.0, delta=15.0)
        self.assertAlmostEqual(m["vpp"], 2.0, delta=0.08)
        self.assertGreater(info["perspective"], 0.18)
        self.assertGreater(info["confidence"], 0.75)
        self.assertTrue(any("angle" in tip.lower() for tip in info["suggestions"]))

        dark = make_photo(make_scope_png([channel("magenta", 1.0, 25.0)]), canvas=10)
        dark_screen = locate(dark)
        self.assertLess(dark_screen.panel.shape[1], dark_screen.image.shape[1])
        _, _, dark_info, dark_m = trace(dark, "magenta")
        self.assertAlmostEqual(dark_m["frequency"], 1000.0, delta=20.0)
        self.assertAlmostEqual(dark_m["vpp"], 2.0, delta=0.12)
        self.assertGreater(dark_info["perspective"], 0.18)
        self.assertGreater(dark_info["confidence"], 0.65)

    def test_transfer_handles_different_vdiv_phase_wrap_and_crossings(self):
        wrapped = make_scope_png(
            [
                channel("magenta", 0.9, -175.0, offset=0.3),
                channel("green", 0.45, 175.0, offset=-0.4),
            ]
        )
        res = transfer(
            wrapped,
            {
                "input": "magenta",
                "output": "green",
                "vdiv": 1.0,
                "vdiv2": 1.0,
                "sdiv": 0.0005,
            },
        )
        self.assertAlmostEqual(res["frequency"], 1000.0, delta=15.0)
        self.assertAlmostEqual(res["gain"], 20 * math.log10(0.5), delta=0.25)
        self.assertLess(abs(wrap_deg(res["phase"] - (-10.0))), 1.5)
        self.assertGreater(res["confidence"], 0.85)

        divisions = make_scope_png(
            [
                channel("green", 1.0, 0.0, offset=-0.2, vdiv=0.5),
                channel("magenta", 1.5, 120.0, offset=-0.6, vdiv=1.0),
            ],
            freq=800.0,
            sdiv=0.000625,
        )
        res_div = transfer(
            divisions,
            {
                "input": "green",
                "output": "magenta",
                "vdiv": 0.5,
                "vdiv2": 1.0,
                "sdiv": 0.000625,
            },
        )
        self.assertAlmostEqual(res_div["frequency"], 800.0, delta=10.0)
        self.assertAlmostEqual(res_div["gain"], 20 * math.log10(1.5), delta=0.3)
        self.assertLess(abs(wrap_deg(res_div["phase"] - 120.0)), 2.0)
        self.assertGreater(res_div["confidence"], 0.85)

        crossing = make_scope_png(
            [
                channel("yellow", 1.0, 0.0, offset=0.5),
                channel("cyan", 0.75, 60.0, offset=-0.5),
            ]
        )
        res_cross = transfer(
            crossing,
            {
                "input": "yellow",
                "output": "cyan",
                "vdiv": 1.0,
                "vdiv2": 1.0,
                "sdiv": 0.0005,
            },
        )
        self.assertAlmostEqual(res_cross["gain"], 20 * math.log10(0.75), delta=0.3)
        self.assertLess(abs(wrap_deg(res_cross["phase"] - 60.0)), 2.0)
        self.assertGreater(res_cross["confidence"], 0.85)

        additive = make_scope_png(
            [
                channel("green", 0.9, -40.0, offset=0.2),
                channel("magenta", 0.9, 110.0, offset=-0.2),
            ],
            blend="additive",
        )
        res_add = transfer(
            additive,
            {
                "input": "green",
                "output": "magenta",
                "vdiv": 1.0,
                "vdiv2": 1.0,
                "sdiv": 0.0005,
            },
        )
        self.assertAlmostEqual(res_add["gain"], 0.0, delta=0.3)
        self.assertLess(abs(wrap_deg(res_add["phase"] - 150.0)), 2.0)
        self.assertGreater(res_add["confidence"], 0.85)

        additive_gc = make_scope_png(
            [
                channel("cyan", 1.0, 0.0, offset=0.3),
                channel("green", 1.0, 90.0, offset=-0.3),
            ],
            blend="additive",
        )
        res_gc = transfer(
            additive_gc,
            {
                "input": "cyan",
                "output": "green",
                "vdiv": 1.0,
                "vdiv2": 1.0,
                "sdiv": 0.0005,
            },
        )
        self.assertAlmostEqual(res_gc["gain"], 0.0, delta=0.3)
        self.assertLess(abs(wrap_deg(res_gc["phase"] - 90.0)), 2.0)
        self.assertGreater(res_gc["confidence"], 0.85)

    def test_clipped_transfer_and_channel_loss_are_not_confident(self):
        clipped = make_scope_png(
            [
                channel("green", 1.2, 0.0, clip_limit=0.7),
                channel("magenta", 0.8, 40.0),
            ]
        )
        res = transfer(
            clipped,
            {
                "input": "green",
                "output": "magenta",
                "vdiv": 1.0,
                "vdiv2": 1.0,
                "sdiv": 0.0005,
            },
        )
        self.assertGreater(abs(res["gain"] - 20 * math.log10(0.8 / 1.2)), 1.0)
        self.assertLessEqual(res["confidence"], 0.55)
        self.assertTrue(res["suggestions"])
        self.assertTrue(res["warning"])

        single = make_scope_png([channel("yellow", 1.0)])
        with self.assertRaisesRegex(ValueError, "Trace obscured|faint|menu|glare|CSV"):
            transfer(
                single,
                {
                    "input": "yellow",
                    "output": "cyan",
                    "vdiv": 1.0,
                    "vdiv2": 1.0,
                    "sdiv": 0.0005,
                },
            )

    def test_clipping_kind_and_per_measurement_reliability(self):
        flat = make_scope_png([channel("yellow", 1.2, clip_limit=0.8)])
        _, _, flat_info, _ = trace(flat, "yellow", zero=50)
        self.assertEqual(flat_info["waveform_type"], "clipped_sine")
        self.assertEqual(flat_info["clipping"]["kind"], "signal_flat_top")
        self.assertTrue(flat_info["clipping"]["signal_clipped"])
        self.assertFalse(flat_info["clipping"]["screen_overflow"])
        self.assertTrue(flat_info["measurement_reliability"]["frequency"]["reliable"])
        self.assertTrue(flat_info["measurement_reliability"]["frequency"]["auto_usable"])
        self.assertFalse(flat_info["measurement_reliability"]["amplitude"]["reliable"])
        self.assertFalse(flat_info["measurement_reliability"]["amplitude"]["auto_usable"])
        self.assertFalse(flat_info["auto_evaluation_eligible"])

        edge = make_scope_png([channel("yellow", 4.5)])
        _, _, edge_info, _ = trace(edge, "yellow", zero=50)
        self.assertEqual(edge_info["clipping"]["kind"], "screen_overflow")
        self.assertTrue(edge_info["clipping"]["screen_overflow"])
        self.assertFalse(edge_info["clipping"]["signal_clipped"])
        self.assertFalse(edge_info["measurement_reliability"]["vpp"]["reliable"])
        self.assertIn("screen_overflow", edge_info["measurement_reliability"]["vpp"]["reason"])
        self.assertFalse(edge_info["auto_evaluation_eligible"])

    def test_transfer_clipped_input_has_separate_measurement_reliability(self):
        clipped = make_scope_png(
            [
                channel("green", 1.2, 0.0, clip_limit=0.7),
                channel("magenta", 0.8, 40.0),
            ]
        )
        res = transfer(
            clipped,
            {
                "input": "green",
                "output": "magenta",
                "vdiv": 1.0,
                "vdiv2": 1.0,
                "sdiv": 0.0005,
            },
        )
        self.assertEqual(res["clipping"]["kind"], "signal_flat_top")
        self.assertEqual(res["input_clipping"]["kind"], "signal_flat_top")
        self.assertEqual(res["output_clipping"]["kind"], "none")
        rel = res["measurement_reliability"]
        self.assertTrue(rel["frequency"]["reliable"])
        self.assertTrue(rel["frequency"]["auto_usable"])
        self.assertTrue(rel["phase"]["reliable"])
        self.assertFalse(rel["phase"]["auto_usable"])
        self.assertFalse(rel["gain"]["reliable"])
        self.assertFalse(rel["gain"]["auto_usable"])
        self.assertIn("clip", rel["gain"]["reason"].lower())
        self.assertFalse(rel["input_vpp"]["reliable"])
        self.assertFalse(rel["input_vpp"]["auto_usable"])
        self.assertTrue(rel["output_vpp"]["reliable"])
        self.assertTrue(rel["output_vpp"]["auto_usable"])
        self.assertFalse(res["auto_evaluation_eligible"])
        self.assertIn("gain", res["auto_evaluation_blockers"])
        self.assertIn("input_vpp", res["auto_evaluation_blockers"])
        self.assertTrue(res["warning"])

        clean = make_scope_png(
            [channel("yellow", 1.0), channel("cyan", 0.8, 90.0, offset=-0.4)]
        )
        ok = transfer(
            clean,
            {
                "input": "yellow",
                "output": "cyan",
                "vdiv": 1.0,
                "vdiv2": 1.0,
                "sdiv": 0.0005,
            },
        )
        self.assertEqual(ok["clipping"]["kind"], "none")
        self.assertTrue(ok["auto_evaluation_eligible"])
        self.assertEqual(ok["auto_evaluation_blockers"], [])
        for entry in ok["measurement_reliability"].values():
            self.assertTrue(entry["reliable"])
            self.assertTrue(entry["auto_usable"])

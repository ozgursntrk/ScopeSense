"""Tests for oscilloscope vision upgrades: 4-color transfer, quality confidence, glare/blur hints, and auto-grid."""

import io
import math

from django.test import SimpleTestCase
from PIL import Image, ImageDraw, ImageFilter

from . import signals
from .trace import trace_image, transfer
from .vision import _detect_grid_box


def _make_scope_png(channels, *, width=1001, height=801, glare=False, blur=0.0):
    img = Image.new("RGB", (width, height), "#0a1d30")
    pen = ImageDraw.Draw(img)
    for x in range(0, width, width // 10):
        pen.line((x, 0, x, height), fill="#465c70")
    for y in range(0, height, height // 8):
        pen.line((0, y, width, y), fill="#465c70")
    for hex_color, peak_divs, deg in channels:
        pen.line(
            [
                (
                    x,
                    height // 2
                    - round((height / 8) * peak_divs * math.sin(math.tau * x / (width / 5) + math.radians(deg))),
                )
                for x in range(width)
            ],
            fill=hex_color,
            width=4,
        )
    if glare:
        pen.rectangle((200, 100, 520, 320), fill="#ffffff")
    if blur > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class OscilloscopeVisionPipelineTests(SimpleTestCase):
    def test_four_color_two_channel_transfer_green_and_magenta(self):
        # Green input (1 div peak = 2 Vpp) -> Magenta output (2 div peak = 4 Vpp, -45 deg phase shift)
        raw = _make_scope_png([("#34f564", 1.0, 0), ("#f542e6", 2.0, -45)])
        res = transfer(
            raw,
            {
                "input": "green",
                "output": "magenta",
                "vdiv": 1.0,
                "vdiv2": 1.0,
                "sdiv": 0.0005,
                "divx": 10,
                "divy": 8,
            },
        )
        self.assertAlmostEqual(res["frequency"], 1000.0, delta=4.0)
        self.assertAlmostEqual(res["period"], 0.001, delta=1e-5)
        self.assertAlmostEqual(res["gain"], 6.0206, delta=0.15)
        self.assertAlmostEqual(res["phase"], -45.0, delta=1.5)
        self.assertGreater(res["confidence"], 0.85)

    def test_same_input_and_output_color_rejected(self):
        raw = _make_scope_png([("#ffdd28", 1.0, 0)])
        with self.assertRaisesRegex(ValueError, "two different"):
            transfer(raw, {"input": "yellow", "output": "yellow", "vdiv": 1, "vdiv2": 1, "sdiv": 0.0005})

    def test_glare_reduces_confidence_and_offers_actionable_suggestions(self):
        clean_raw = _make_scope_png([("#ffdd28", 1.5, 0)])
        _, _, _, clean_info = trace_image(clean_raw, {"vdiv": 1.0, "sdiv": 0.0005, "channel": "yellow"})
        self.assertEqual(clean_info["quality"], "High")
        self.assertGreater(clean_info["confidence"], 0.85)
        self.assertEqual(clean_info["suggestions"], [])

        glare_raw = _make_scope_png([("#ffdd28", 1.5, 0)], glare=True, blur=1.2)
        _, _, _, glare_info = trace_image(glare_raw, {"vdiv": 1.0, "sdiv": 0.0005, "channel": "yellow"})
        self.assertLess(glare_info["confidence"], clean_info["confidence"])
        self.assertTrue(any("glare" in s.lower() for s in glare_info["suggestions"]))

    def test_detect_grid_box_trims_bright_outer_menus(self):
        import numpy as np

        # Simulate an unfamiliar scope brand with light gray top/right menu strips around a dark grid
        panel = np.full((600, 900, 3), 210, dtype=np.uint8)
        panel[60:540, 40:720] = (15, 25, 35)
        left, top, right, bottom = _detect_grid_box(panel)
        self.assertGreater(left, 0.02)
        self.assertGreater(top, 0.05)
        self.assertLess(right, 0.85)
        self.assertLess(bottom, 0.95)

    def test_metrics_includes_period(self):
        import numpy as np

        t = np.linspace(0, 0.004, 1024)
        y = np.sin(2 * np.pi * 1000 * t)
        m = signals.metrics(t, y)
        self.assertAlmostEqual(m["period"], 0.001, delta=1e-5)

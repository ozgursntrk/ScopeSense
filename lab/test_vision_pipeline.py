"""Tests for oscilloscope vision upgrades: 4-color transfer, quality confidence, glare/blur hints, and auto-grid."""

import io
import math

import cv2
import numpy as np
from django.test import SimpleTestCase
from PIL import Image, ImageDraw, ImageFilter

from . import signals
from .trace import trace_image, transfer
from .vision import _detect_grid_box, locate


def _make_scope_png(
    channels,
    *,
    width=1001,
    height=801,
    glare=False,
    blur=0.0,
    noise=0.0,
    seed=3,
):
    img = Image.new("RGB", (width, height), "#0a1d30")
    pen = ImageDraw.Draw(img)
    for x in range(0, width, width // 10):
        pen.line((x, 0, x, height), fill="#465c70")
    for y in range(0, height, height // 8):
        pen.line((0, y, width, y), fill="#465c70")
    for channel in channels:
        hex_color, peak_divs, deg = channel[:3]
        offset_divs = channel[3] if len(channel) > 3 else 0.0
        pen.line(
            [
                (
                    x,
                    height // 2
                    - round((height / 8) * offset_divs)
                    - round(
                        (height / 8)
                        * peak_divs
                        * math.sin(math.tau * x / (width / 5) + math.radians(deg))
                    ),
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
    if noise > 0:
        arr = np.array(img).astype(np.float32)
        rng = np.random.default_rng(seed)
        arr += rng.normal(0, noise, arr.shape)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_perspective_photo(raw_png):
    panel = cv2.cvtColor(np.array(Image.open(io.BytesIO(raw_png))), cv2.COLOR_RGB2BGR)
    h, w = panel.shape[:2]
    canvas = np.full((1100, 1400, 3), 186, dtype=np.uint8)
    src = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    dst = np.float32([[230, 170], [1190, 120], [1290, 930], [160, 970]])
    mat = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(panel, mat, (1400, 1100))
    mask = cv2.warpPerspective(np.full((h, w), 255, dtype=np.uint8), mat, (1400, 1100))
    canvas[mask > 0] = warped[mask > 0]
    ok, encoded = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 82])
    if not ok:
        raise RuntimeError("Could not encode synthetic perspective photo")
    return encoded.tobytes()


def _merge_ref(t, y, *, frequency=1000.0, vpp=2.0, offset=0.0, signal_hz=None):
    return {
        "frequency": frequency,
        "signal_hz": signal_hz if signal_hz is not None else frequency,
        "vpp": vpp,
        "offset": offset,
        "wave": np.column_stack([t, y]).tolist(),
    }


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
        t = np.linspace(0, 0.004, 1024)
        y = np.sin(2 * np.pi * 1000 * t)
        m = signals.metrics(t, y)
        self.assertAlmostEqual(m["period"], 0.001, delta=1e-5)

    def test_trace_dc_offset_rms_and_known_zero_policy(self):
        # 1 div peak sine centred 1.5 div above the screen centre; vdiv = 0.5 V/div.
        raw = _make_scope_png([("#ffdd28", 1.0, 0, 1.5)])
        t, y, _, info = trace_image(
            raw,
            {
                "vdiv": 0.5,
                "sdiv": 0.0005,
                "channel": "yellow",
                "divx": 10,
                "divy": 8,
                "zero": 50,
            },
        )
        m = signals.metrics(t, y)
        self.assertAlmostEqual(m["offset"], 0.75, delta=0.03)
        self.assertAlmostEqual(m["vpp"], 1.0, delta=0.05)
        self.assertAlmostEqual(m["rms"], math.sqrt(0.75**2 + 0.5**2 / 2), delta=0.04)
        self.assertAlmostEqual(m["frequency"], 1000.0, delta=12.0)
        self.assertGreater(info["confidence"], 0.75)

        ref_t = np.linspace(0, 0.004, 2000)
        ref = _merge_ref(ref_t, np.sin(2 * np.pi * 1000 * ref_t))
        known = signals.analyze(t, y, ref, known_zero=True)
        unknown = signals.analyze(t, y, ref, known_zero=False)
        self.assertAlmostEqual(known["metrics"]["offset"], m["offset"], places=5)
        self.assertAlmostEqual(known["metrics"]["rms"], m["rms"], places=5)
        self.assertIsNone(unknown["metrics"]["offset"])
        self.assertIsNone(unknown["metrics"]["rms"])

    def test_noise_thd_phase_and_frequency_accuracy(self):
        t = np.linspace(0, 0.004, 4000)
        omega = 2 * np.pi * 1000 * t
        rng = np.random.default_rng(7)
        noise = rng.normal(0, 0.025, len(t))
        phase_deg = 35.0
        y = (
            1.8
            + 1.2 * np.sin(omega + math.radians(phase_deg))
            + 0.12 * np.sin(3 * omega + 0.4)
            + noise
        )
        m = signals.metrics(t, y)
        self.assertAlmostEqual(m["offset"], 1.8, delta=0.01)
        expected_rms = math.sqrt(1.8**2 + (1.2**2 + 0.12**2) / 2)
        self.assertAlmostEqual(m["rms"], expected_rms, delta=0.01)
        self.assertAlmostEqual(m["frequency"], 1000.0, delta=0.6)
        self.assertAlmostEqual(m["phase"], phase_deg, delta=0.6)
        self.assertAlmostEqual(m["thd"], 10.0, delta=0.5)
        self.assertAlmostEqual(m["noise"], 0.025, delta=0.004)

        wrapped = signals.metrics(t, np.sin(omega - math.radians(140)))
        self.assertAlmostEqual(wrapped["phase"], -140.0, delta=0.8)

    def test_diagnose_distinguishes_signal_faults(self):
        t = np.linspace(0, 0.004, 2000)
        omega = 2 * np.pi * 1000 * t
        reference = np.sin(omega)
        ref = _merge_ref(t, reference)
        rng = np.random.default_rng(11)

        def diagnose(y):
            return signals.diagnose(signals.metrics(t, y), ref, y)

        self.assertEqual(diagnose(reference), "Normal")
        self.assertEqual(diagnose(np.sin(omega) + 0.12 * rng.normal(size=len(t))), "Excess noise")
        self.assertEqual(diagnose(np.clip(1.5 * np.sin(omega), -0.8, 0.8)), "Clipping")
        self.assertEqual(diagnose(np.sin(omega) + 0.4 * np.sin(3 * omega)), "Distortion")
        self.assertEqual(diagnose(1.3 * np.sin(omega)), "Amplitude mismatch")
        self.assertEqual(diagnose(np.sin(omega) + 0.3), "DC offset")
        self.assertEqual(diagnose(np.sin(2 * np.pi * 1300 * t)), "Wrong frequency")

    def test_blur_lowers_confidence_and_recommends_focus(self):
        clean = _make_scope_png([("#ffdd28", 1.5, 0)])
        blurred = _make_scope_png([("#ffdd28", 1.5, 0)], blur=2.2)
        opts = {"vdiv": 1.0, "sdiv": 0.0005, "channel": "yellow"}
        _, _, _, clean_info = trace_image(clean, opts)
        _, _, _, blur_info = trace_image(blurred, opts)
        self.assertEqual(clean_info["quality"], "High")
        self.assertLess(blur_info["confidence"], clean_info["confidence"] - 0.15)
        self.assertLess(blur_info["sharpness"], clean_info["sharpness"])
        self.assertTrue(any("focus" in tip.lower() for tip in blur_info["suggestions"]))

    def test_perspective_photo_recovers_waveform_and_suggests_alignment(self):
        raw = _make_perspective_photo(_make_scope_png([("#ffdd28", 1.5, 0)]))
        screen = locate(raw)
        self.assertLess(screen.panel.shape[1], 1200)
        t, y, _, info = trace_image(
            raw,
            {"vdiv": 1.0, "sdiv": 0.0005, "channel": "yellow"},
            screen,
        )
        m = signals.metrics(t, y)
        self.assertAlmostEqual(m["vpp"], 3.0, delta=0.18)
        self.assertAlmostEqual(m["frequency"], 1000.0, delta=20.0)
        self.assertGreater(info["perspective"], 0.18)
        self.assertTrue(any("angle" in tip.lower() for tip in info["suggestions"]))

    def test_transfer_removes_dc_offsets_and_measures_phase_and_gain(self):
        # Green input: 1 div peak (+0.8 div DC) -> Magenta output: 0.5 div peak
        # (-0.6 div DC), +120 degrees. Both channels share vdiv = 1 V/div.
        raw = _make_scope_png([("#34f564", 1.0, 0, 0.8), ("#f542e6", 0.5, 120, -0.6)])
        res = transfer(
            raw,
            {
                "input": "green",
                "output": "magenta",
                "vdiv": 1.0,
                "vdiv2": 1.0,
                "sdiv": 0.0005,
            },
        )
        self.assertAlmostEqual(res["frequency"], 1000.0, delta=6.0)
        self.assertAlmostEqual(res["gain"], -6.0206, delta=0.15)
        self.assertAlmostEqual(res["phase"], 120.0, delta=2.0)
        self.assertGreater(res["confidence"], 0.85)
        self.assertEqual(res["warning"], "")

        inverted = _make_scope_png([("#34f564", 1.0, 0), ("#f542e6", 1.5, -150)])
        res2 = transfer(
            inverted,
            {
                "input": "green",
                "output": "magenta",
                "vdiv": 1.0,
                "vdiv2": 1.0,
                "sdiv": 0.0005,
            },
        )
        self.assertAlmostEqual(res2["gain"], 20 * math.log10(1.5), delta=0.2)
        self.assertAlmostEqual(res2["phase"], -150.0, delta=2.5)

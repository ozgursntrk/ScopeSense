"""Positive and adversarial checks for the independent S1 acceptance helpers.

These tests cover only pure helper functions (reference mathematics, request
validation, payload/waveform validation). Product browser gates stay in
tools/s1_acceptance.js and are not discovered by Django's test runner.
"""

import copy
import importlib.util
import math
from pathlib import Path

from django.test import SimpleTestCase

HELPER_PATH = Path(__file__).resolve().parents[1] / "tools" / "s1_acceptance.py"
SPEC = importlib.util.spec_from_file_location("s1_acceptance_helper", HELPER_PATH)
HELPER = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(HELPER)

C = 100e-9


def analytic_payload(resistance, frequency, reading=None, samples=256):
    """Build an independent analytic snapshot without calling HELPER math."""
    fc = 1.0 / (2.0 * math.pi * resistance * C)
    ratio = 1.0 / math.sqrt(1.0 + (frequency / fc) ** 2)
    out_vpp = 2.0 * ratio
    phase = -math.atan(frequency / fc)
    input_band = [2.0 * 0.95, 2.0 * 1.05]
    output_band = [out_vpp * 0.95, out_vpp * 1.05]
    if reading is None:
        verdict = "preview"
    else:
        in_in = input_band[0] - 1e-9 <= reading <= input_band[1] + 1e-9
        in_out = output_band[0] - 1e-9 <= reading <= output_band[1] + 1e-9
        if in_in and in_out:
            verdict = "inconclusive"
        elif in_in:
            verdict = "possible_input"
        elif in_out:
            verdict = "consistent"
        else:
            verdict = "mismatch"
    candidates = (100, 200, 1000, 2000, 5000)
    overlap = not (output_band[1] < input_band[0] - 1e-9 or input_band[1] < output_band[0] - 1e-9)
    suggested = None
    if overlap:
        for candidate in candidates:
            c_fc = 1.0 / (2.0 * math.pi * resistance * C)
            c_out = 2.0 / math.sqrt(1.0 + (candidate / c_fc) ** 2)
            band = [c_out * 0.95, c_out * 1.05]
            if band[1] < input_band[0] - 1e-9 or band[0] > input_band[1] + 1e-9:
                suggested = candidate
                break
    period = 1.0 / frequency
    span = period * 3.0
    drive = []
    wave = []
    for index in range(samples):
        t = span * index / (samples - 1)
        value = math.sin(2.0 * math.pi * frequency * t)
        drive.append([t, value])
        wave.append(
            [
                t,
                ratio * math.sin(2.0 * math.pi * frequency * t + phase),
            ]
        )
    payload = {
        "resistance_ohm": resistance,
        "frequency_hz": frequency,
        "capacitance_f": C,
        "input_vpp": 2.0,
        "output_vpp": out_vpp,
        "rms_v": out_vpp / (2.0 * math.sqrt(2.0)),
        "gain_db": 20.0 * math.log10(ratio),
        "phase_deg": math.degrees(phase),
        "cutoff_hz": fc,
        "input_band": input_band,
        "output_band": output_band,
        "suggested_hz": suggested,
        "reading_vpp": None if reading is None else float(reading),
        "verdict": verdict,
        "drive": drive,
        "wave": wave,
    }
    return payload


class RcReferenceTests(SimpleTestCase):
    def test_independent_analytic_values(self):
        rc = HELPER.rc_reference(1000, 1000)
        fc = 1.0 / (2.0 * math.pi * 1000 * C)
        ratio = 1.0 / math.sqrt(1.0 + (1000 / fc) ** 2)
        self.assertAlmostEqual(rc["cutoff_hz"], 1591.5494309189535, places=7)
        self.assertAlmostEqual(rc["output_vpp"], 2.0 * ratio, places=10)
        # The contract's rounded ngspice snapshot is within 0.01% of analytic math.
        self.assertAlmostEqual(rc["output_vpp"], 1.6933310502891046, delta=0.001)
        self.assertAlmostEqual(rc["rms_v"], 0.5986772761499166, delta=0.0005)
        self.assertAlmostEqual(rc["gain_db"], -1.4450701210377972, places=6)
        self.assertAlmostEqual(rc["phase_deg"], -32.14190762593127, places=5)
        self.assertEqual(rc["input_band"], [1.9, 2.1])
        self.assertEqual(rc["verdict"], "preview")
        self.assertIsNone(rc["suggested_hz"])

    def test_secondary_reference_channels(self):
        low = HELPER.rc_reference(2200, 1000)
        self.assertAlmostEqual(low["output_vpp"], 1.1720776209924404, delta=0.001)
        self.assertAlmostEqual(low["phase_deg"], -54.11683577261517, places=5)
        self.assertAlmostEqual(low["cutoff_hz"], 723.4315595086151, places=5)
        off_grid = HELPER.rc_reference(1370, 1450, 1.25)
        self.assertAlmostEqual(off_grid["output_vpp"], 1.2503160076649928, delta=0.001)
        self.assertAlmostEqual(off_grid["phase_deg"], -51.29889629046026, places=5)
        self.assertAlmostEqual(off_grid["cutoff_hz"], 1161.7149130795283, places=5)
        self.assertEqual(off_grid["verdict"], "consistent")

    def test_verdict_sequence_and_inclusive_bands(self):
        self.assertEqual(HELPER.rc_reference(1000, 100, 2.0)["verdict"], "inconclusive")
        self.assertEqual(HELPER.rc_reference(1000, 200, 2.0)["verdict"], "inconclusive")
        self.assertEqual(HELPER.rc_reference(1000, 1000, 2.0)["verdict"], "possible_input")
        self.assertEqual(HELPER.rc_reference(1000, 1000, 1.69)["verdict"], "consistent")
        self.assertEqual(HELPER.rc_reference(1000, 1000, 0.50)["verdict"], "mismatch")
        ref = HELPER.rc_reference(1000, 1000)
        lower, upper = ref["output_band"]
        self.assertEqual(HELPER.rc_reference(1000, 1000, lower)["verdict"], "consistent")
        self.assertEqual(HELPER.rc_reference(1000, 1000, upper)["verdict"], "consistent")
        self.assertEqual(HELPER.rc_reference(1000, 1000, upper + 1e-6)["verdict"], "mismatch")
        self.assertEqual(HELPER.rc_reference(1000, 1000, lower - 1e-6)["verdict"], "mismatch")
        self.assertEqual(HELPER.rc_reference(1000, 100, 1.99)["verdict"], "inconclusive")

    def test_suggested_frequency_is_contract_driven(self):
        self.assertEqual(HELPER.rc_reference(1000, 100)["suggested_hz"], 1000)
        self.assertEqual(HELPER.rc_reference(1000, 200)["suggested_hz"], 1000)
        self.assertIsNone(HELPER.rc_reference(1000, 1000)["suggested_hz"])
        self.assertEqual(HELPER.rc_reference(4700, 100)["suggested_hz"], 200)
        self.assertIsNone(HELPER.rc_reference(4700, 200)["suggested_hz"])
        self.assertIsNone(HELPER.rc_reference(4700, 500)["suggested_hz"])


class RequestValidationTests(SimpleTestCase):
    def test_positive_bodies(self):
        for body in (
            {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": None},
            {"resistance_ohm": 1000, "frequency_hz": 1000},
            {"resistance_ohm": 220, "frequency_hz": 50, "reading_vpp": 0},
            {"resistance_ohm": 4700, "frequency_hz": 5000, "reading_vpp": 100},
        ):
            self.assertEqual(HELPER.validate_preview_body(body), [], body)

    def test_adversarial_bodies(self):
        cases = [
            None,
            [],
            {},
            {"resistance_ohm": 1000},
            {"resistance_ohm": "1000", "frequency_hz": 1000},
            {"resistance_ohm": True, "frequency_hz": 1000},
            {"resistance_ohm": 219.99, "frequency_hz": 1000},
            {"resistance_ohm": 4700.01, "frequency_hz": 1000},
            {"resistance_ohm": 1000, "frequency_hz": 49.99},
            {"resistance_ohm": 1000, "frequency_hz": 5000.01},
            {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": -0.01},
            {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": 100.01},
            {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": "1.69"},
            {"resistance_ohm": 1000, "frequency_hz": 1000, "netlist": "V1 in 0 0"},
            {"resistance_ohm": 1000, "frequency_hz": 1000, "role": "instructor"},
            {"resistance_ohm": float("nan"), "frequency_hz": 1000},
            {"resistance_ohm": 1000, "frequency_hz": float("inf")},
        ]
        for body in cases:
            issues = HELPER.validate_preview_body(body)
            self.assertNotEqual(issues, [], repr(body))


class PreviewPayloadTests(SimpleTestCase):
    def assert_valid(self, resistance, frequency, reading=None):
        payload = analytic_payload(resistance, frequency, reading)
        issues = HELPER.validate_preview_payload(payload, resistance, frequency, reading)
        self.assertEqual(issues, [], f"{resistance}/{frequency}/{reading}")

    def assert_invalid(self, mutate, resistance=1000, frequency=1000, reading=None):
        payload = analytic_payload(resistance, frequency, reading)
        mutate(payload)
        issues = HELPER.validate_preview_payload(payload, resistance, frequency, reading)
        self.assertNotEqual(issues, [])

    def test_positive_payloads_on_independent_channels(self):
        for resistance, frequency, reading in (
            (1000, 1000, None),
            (1000, 1000, 1.69),
            (1000, 1000, 2.0),
            (1000, 1000, 0.50),
            (1000, 100, 2.0),
            (4700, 100, None),
            (4700, 100, 2.0),
            (4700, 200, None),
            (1370, 1450, 1.25),
        ):
            self.assert_valid(resistance, frequency, reading)

    def test_feature_values_are_checked_against_analytic_math(self):
        self.assert_invalid(lambda p: p.__setitem__("output_vpp", 1.75))
        self.assert_invalid(lambda p: p.__setitem__("rms_v", 0.62))
        self.assert_invalid(lambda p: p.__setitem__("gain_db", -1.2))
        self.assert_invalid(lambda p: p.__setitem__("phase_deg", 32.1419076))
        self.assert_invalid(lambda p: p.__setitem__("cutoff_hz", 1700.0))
        self.assert_invalid(lambda p: p.__setitem__("capacitance_f", 2e-7))
        self.assert_invalid(lambda p: p.__setitem__("input_vpp", 3.0))
        self.assert_invalid(lambda p: p.__setitem__("resistance_ohm", 2200))
        self.assert_invalid(lambda p: p.__setitem__("frequency_hz", 2000))

    def test_schema_and_band_adversarial_cases(self):
        self.assert_invalid(lambda p: p.pop("wave"))
        self.assert_invalid(lambda p: p.pop("drive"))
        self.assert_invalid(lambda p: p.__setitem__("netlist", "V1 in 0 0"))
        self.assert_invalid(lambda p: p.__setitem__("expected", 1.693331))
        self.assert_invalid(lambda p: p.__setitem__("input_band", [1.8, 2.2]))
        self.assert_invalid(lambda p: p.__setitem__("output_band", [1.5, 1.9]))
        self.assert_invalid(lambda p: p.__setitem__("output_band", [1.7, 1.6]))
        self.assert_invalid(lambda p: p.__setitem__("input_band", [1.9]))
        self.assert_invalid(lambda p: p.__setitem__("input_band", [1.9, "2.1"]))
        self.assert_invalid(lambda p: p.__setitem__("reading_vpp", 1.69))
        self.assert_invalid(lambda p: p.__setitem__("verdict", "consistent"))
        self.assert_invalid(lambda p: p.__setitem__("verdict", "approved"))
        self.assert_invalid(lambda p: p.__setitem__("suggested_hz", 1000), 1000, 1000, None)
        self.assert_invalid(lambda p: p.__setitem__("suggested_hz", None), 1000, 100, None)
        self.assert_invalid(lambda p: p.__setitem__("suggested_hz", 500), 4700, 100, None)

    def test_verdict_and_reading_echo_adversarial_cases(self):
        self.assert_invalid(lambda p: p.__setitem__("verdict", "possible_input"), 1000, 100, 2.0)
        self.assert_invalid(lambda p: p.__setitem__("verdict", "consistent"), 1000, 1000, 2.0)
        self.assert_invalid(lambda p: p.__setitem__("verdict", "preview"), 1000, 1000, 1.69)
        self.assert_invalid(lambda p: p.__setitem__("verdict", "mismatch"), 1000, 1000, 1.69)
        self.assert_invalid(lambda p: p.__setitem__("reading_vpp", 1.70), 1000, 1000, 1.69)
        self.assert_invalid(lambda p: p.__setitem__("reading_vpp", "1.69"), 1000, 1000, 1.69)
        self.assert_invalid(lambda p: p.__setitem__("reading_vpp", None), 1000, 1000, 1.69)

    def test_waveform_channel_adversarial_cases(self):
        self.assert_invalid(lambda p: p.__setitem__("drive", p["drive"][0]))
        self.assert_invalid(lambda p: p.__setitem__("wave", p["wave"][:64]))
        self.assert_invalid(lambda p: p.__setitem__("wave", p["wave"][48:]))
        self.assert_invalid(
            lambda p: p["drive"].reverse()
        )
        self.assert_invalid(
            lambda p: p["wave"].__setitem__(3, [p["wave"][3][0], p["wave"][3][1] + 5.0])
        )
        self.assert_invalid(
            lambda p: p["drive"].__setitem__(1, [p["drive"][0][0], p["drive"][1][1]])
        )
        self.assert_invalid(
            lambda p: p["wave"][40].__setitem__(0, p["wave"][40][0] + 0.0001)
        )
        self.assert_invalid(lambda p: p.__setitem__("drive", p["wave"]))
        self.assert_invalid(lambda p: p.__setitem__("wave", p["drive"]))
        self.assert_invalid(
            lambda p: p.__setitem__(
                "wave",
                [[t, 2.0 * math.sin(2.0 * math.pi * 1000 * t)] for t, _ in p["drive"]],
            )
        )
        self.assert_invalid(
            lambda p: p.__setitem__(
                "wave",
                [
                    [
                        t,
                        math.sin(2.0 * math.pi * 1000 * t + 0.2)
                        * 0.84673,
                    ]
                    for t, _ in p["drive"]
                ],
            )
        )
        self.assert_invalid(
            lambda p: p["wave"].__setitem__(0, [p["wave"][0][0], float("nan")])
        )
        self.assert_invalid(
            lambda p: p["drive"].__setitem__(10, [p["drive"][10][0], "1.0"])
        )
        self.assert_invalid(
            lambda p: p["drive"].__setitem__(2, [p["drive"][2][0], p["drive"][2][1] + 0.4])
        )
        self.assert_invalid(lambda p: p.__setitem__("wave", "waves"))
        self.assert_invalid(lambda p: p.__setitem__("drive", None))
        self.assert_invalid(lambda p: p.__setitem__("wave", p["wave"][:127]))
        self.assert_invalid(lambda p: p["drive"].__setitem__(0, [-0.001, 0.0]))

    def test_malformed_payloads_do_not_raise(self):
        for bad in (None, [], "payload", 5):
            issues = HELPER.validate_preview_payload(bad, 1000, 1000)
            self.assertNotEqual(issues, [])
        payload = analytic_payload(1000, 1000)
        bad_copy = copy.deepcopy(payload)
        bad_copy["drive"][0] = [0.0]
        self.assertNotEqual(
            HELPER.validate_preview_payload(bad_copy, 1000, 1000),
            [],
        )

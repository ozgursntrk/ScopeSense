"""Tests for the read-only single-pole RC preview endpoint and analysis."""

import copy
import io
import json
import math
import os
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from . import rc_analysis
from .models import (
    BodeStudioSession,
    Experiment,
    LabAssignment,
    LabSection,
    Measurement,
    Session,
)
from .spice import SpiceRunner
from .views import allowed as allowed_labs

RC_NET = "V1 in 0 0\nR1 in out 1k\nC1 out 0 100n"
RC_CONFIG = {"amplitude": 1, "frequency": 1000, "source": "V1", "output": "out"}
RC_READINGS = [
    {"metric": "vpp", "label": "Output swing", "tolerance": 5, "absolute": 0},
    {"metric": "rms", "label": "Output RMS", "tolerance": 5, "absolute": 0},
    {"metric": "gain", "label": "Small-signal gain", "tolerance": 5, "absolute": 0},
    {"metric": "phase", "label": "Phase shift", "tolerance": 5, "absolute": 0},
    {"metric": "frequency", "label": "Drive frequency", "tolerance": 2, "absolute": 0},
]
SCHEMA_KEYS = {
    "resistance_ohm",
    "frequency_hz",
    "capacitance_f",
    "input_vpp",
    "output_vpp",
    "rms_v",
    "gain_db",
    "phase_deg",
    "cutoff_hz",
    "input_band",
    "output_band",
    "suggested_hz",
    "reading_vpp",
    "verdict",
    "drive",
    "wave",
}
# Expected snapshots for the six tmp/fixture.js samples, checked against real ngspice
# and closed-form math below.
FIXTURE_SAMPLES = [
    (
        1000,
        100,
        1.9958279262908465,
        0.7056721527024911,
        -0.017111507865177723,
        -3.5952737830201147,
        1591.5494309189537,
        1000,
    ),
    (
        1000,
        200,
        1.984269122318603,
        0.7015440976431493,
        -0.06804517165932401,
        -7.162455821039281,
        1591.5494309189537,
        1000,
    ),
    (
        1000,
        1000,
        1.6933310502891046,
        0.5986772761499166,
        -1.4450701210377972,
        -32.14190762593127,
        1591.5494309189537,
        None,
    ),
    (
        2200,
        1000,
        1.1720776209924404,
        0.4144143883118477,
        -4.64005714008093,
        -54.11683577261517,
        723.4315595086151,
        None,
    ),
    (
        4700,
        200,
        1.7219111302094996,
        0.6087909570178534,
        -1.2995763532066074,
        -30.56692370879127,
        338.62753849339435,
        None,
    ),
    (
        1370,
        1450,
        1.2503160076649928,
        0.44207664262877344,
        -4.0788191611303395,
        -51.29889629046026,
        1161.7149130795283,
        None,
    ),
]


def analytic_rc(resistance, capacitance, frequency, input_vpp=2.0):
    tau = resistance * capacitance
    fc = 1.0 / (2.0 * math.pi * tau)
    ratio = frequency / fc
    gain = -10.0 * math.log10(1.0 + ratio * ratio)
    phase = -math.degrees(math.atan(ratio))
    vpp = input_vpp / math.sqrt(1.0 + ratio * ratio)
    rms = (vpp / 2.0) / math.sqrt(2.0)
    return tau, fc, gain, phase, vpp, rms


def synthetic_rc_sim(resistance, capacitance, frequency, samples=1024, phase0=0.35):
    """Closed-form steady-state drive/wave pairs shaped like SpiceRunner output."""
    tau = resistance * capacitance
    fc = 1.0 / (2.0 * math.pi * tau)
    transfer = 1.0 / complex(1.0, frequency / fc)
    drive_phasor = complex(math.cos(phase0 - math.pi / 2.0), math.sin(phase0 - math.pi / 2.0))
    duration = 4.0 / frequency
    drive = []
    wave = []
    for i in range(samples):
        t = duration * i / samples
        rotation = complex(math.cos(2.0 * math.pi * frequency * t), math.sin(2.0 * math.pi * frequency * t))
        drive.append([t, (drive_phasor * rotation).real])
        wave.append([t, (transfer * drive_phasor * rotation).real])
    wave_values = [v for _, v in wave]
    wave_vpp = max(wave_values) - min(wave_values)
    wave_rms = math.sqrt(sum(v * v for v in wave_values) / len(wave_values))
    return {
        "settled": True,
        "drive": drive,
        "wave": wave,
        "vpp": wave_vpp,
        "rms": wave_rms,
        "gain": 20.0 * math.log10(abs(transfer)),
        "phase": math.degrees(math.atan2(transfer.imag, transfer.real)),
    }


class RcPreviewMathTests(SimpleTestCase):
    def test_closed_form_quantities_come_from_r_and_c(self):
        tau, fc, gain, phase, vpp, rms = analytic_rc(1000.0, 1e-7, 1000.0)
        self.assertAlmostEqual(rc_analysis.time_constant(1000.0, 1e-7), tau, places=15)
        self.assertAlmostEqual(rc_analysis.cutoff_hz(1000.0, 1e-7), fc, places=12)
        self.assertAlmostEqual(rc_analysis.gain_db(1000.0, 1e-7, 1000.0), gain, places=12)
        self.assertAlmostEqual(rc_analysis.phase_deg(1000.0, 1e-7, 1000.0), phase, places=12)
        self.assertAlmostEqual(
            rc_analysis.theoretical_output_vpp(1000.0, 1e-7, 1000.0), vpp, places=12
        )
        self.assertAlmostEqual(rc_analysis.theoretical_output_vpp(2200.0, 1e-7, 1000.0), 1.172268618, places=6)
        self.assertAlmostEqual(rc_analysis.cutoff_hz(4700.0, 1e-7), 338.627538493, places=6)
        self.assertAlmostEqual(rc_analysis.cutoff_hz(1000.0, 1e-6), 159.154943092, places=6)

    def test_verdict_categories_and_inclusive_epsilon(self):
        input_band = [1.9, 2.1]
        overlapping = [1.8960365, 2.0956193]
        separated = [1.6086644, 1.7779976]
        self.assertEqual(rc_analysis.classify_reading(None, input_band, separated), "preview")
        self.assertEqual(
            rc_analysis.classify_reading(2.0, input_band, overlapping), "inconclusive"
        )
        self.assertEqual(
            rc_analysis.classify_reading(2.1, input_band, overlapping), "possible_input"
        )
        self.assertEqual(
            rc_analysis.classify_reading(1.9 - 1e-10, input_band, overlapping), "inconclusive"
        )
        self.assertEqual(
            rc_analysis.classify_reading(2.0, input_band, separated), "possible_input"
        )
        self.assertEqual(
            rc_analysis.classify_reading(1.69, input_band, separated), "consistent"
        )
        self.assertEqual(
            rc_analysis.classify_reading(separated[0], input_band, separated), "consistent"
        )
        self.assertEqual(
            rc_analysis.classify_reading(separated[1], input_band, separated), "consistent"
        )
        self.assertEqual(
            rc_analysis.classify_reading(separated[1] + 1e-5, input_band, separated),
            "mismatch",
        )
        self.assertEqual(rc_analysis.classify_reading(0.5, input_band, separated), "mismatch")
        self.assertFalse(rc_analysis.bands_overlap(input_band, separated))
        self.assertTrue(rc_analysis.bands_overlap(input_band, overlapping))

    def test_suggested_frequency_uses_theoretical_bands(self):
        input_band = [1.9, 2.1]
        for resistance, frequency, expected in [
            (1000.0, 100.0, 1000),
            (1000.0, 200.0, 1000),
            (4700.0, 100.0, 200),
            (4700.0, 200.0, None),
            (1000.0, 1000.0, None),
            (220.0, 50.0, 5000),
        ]:
            _, _, _, _, vpp, _ = analytic_rc(resistance, 1e-7, frequency)
            output_band = rc_analysis.band(vpp)
            self.assertEqual(
                rc_analysis.suggested_frequency(
                    resistance, 1e-7, input_band, output_band
                ),
                expected,
                (resistance, frequency),
            )
        # Same R with a larger C must produce a different cutoff and suggestion.
        _, _, _, _, vpp_big_c, _ = analytic_rc(1000.0, 1e-6, 10.0)
        big_c_band = rc_analysis.band(vpp_big_c)
        self.assertTrue(rc_analysis.bands_overlap(input_band, big_c_band))
        suggested_big_c = rc_analysis.suggested_frequency(
            1000.0, 1e-6, input_band, big_c_band
        )
        self.assertEqual(suggested_big_c, 100)
        self.assertTrue(rc_analysis.bands_overlap([1.9, 2.1], [1.8, 1.9]))
        self.assertIsNone(
            rc_analysis.suggested_frequency(
                1000.0, 1e-6, [1.9, 2.1], [1.5, 1.7], input_vpp=2.0
            )
        )

    def test_validate_simulation_accepts_closed_form_and_rejects_bad_arrays(self):
        sim = synthetic_rc_sim(1000.0, 1e-7, 1000.0)
        metrics = rc_analysis.validate_simulation(sim, 1000.0, 1e-7, 1000.0)
        self.assertAlmostEqual(metrics["output_vpp"], sim["vpp"], places=12)
        self.assertAlmostEqual(metrics["rms_v"], sim["rms"], places=12)
        bad_cases = []
        nonsettled = dict(sim, settled=False)
        bad_cases.append(nonsettled)
        bad_cases.append(dict(sim, drive=None, wave=None))
        short = dict(sim, drive=sim["drive"][:127], wave=sim["wave"][:127])
        bad_cases.append(short)
        nan_wave = copy.deepcopy(sim)
        nan_wave["wave"][10][1] = float("nan")
        bad_cases.append(nan_wave)
        unsorted = copy.deepcopy(sim)
        unsorted["drive"][5][0] = unsorted["drive"][4][0] - 1e-9
        bad_cases.append(unsorted)
        mismatched = copy.deepcopy(sim)
        mismatched["wave"][3][0] += 1e-6
        bad_cases.append(mismatched)
        wrong_gain = dict(sim, gain=sim["gain"] + 1.0)
        bad_cases.append(wrong_gain)
        wrong_scale = copy.deepcopy(sim)
        wrong_scale["wave"] = [[t, v * 0.5] for t, v in wrong_scale["wave"]]
        wave_values = [v for _, v in wrong_scale["wave"]]
        wrong_scale["vpp"] = max(wave_values) - min(wave_values)
        wrong_scale["rms"] = math.sqrt(
            sum(v * v for v in wave_values) / len(wave_values)
        )
        bad_cases.append(wrong_scale)
        corrupted_scalar = dict(sim, vpp=sim["vpp"] * 1.2)
        bad_cases.append(corrupted_scalar)
        missing_gain = {k: v for k, v in sim.items() if k != "gain"}
        bad_cases.append(missing_gain)
        for index, bad in enumerate(bad_cases):
            with self.subTest(index=index):
                with self.assertRaises(rc_analysis.SimulationError) as caught:
                    rc_analysis.validate_simulation(bad, 1000.0, 1e-7, 1000.0)
                self.assertTrue(str(caught.exception))


class RcPreviewApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", stdout=io.StringIO())
        cls.teacher = User.objects.get(username="instructor")
        cls.student = User.objects.get(username="student")
        cls.other = User.objects.create_user(username="rc_preview_other", password="Scope471!")
        cls.rc_lab = Experiment.objects.get(
            author=cls.teacher, netlist=RC_NET, config=RC_CONFIG
        )

    def setUp(self):
        self.client.force_authenticate(self.student)

    def make_lab(self, **overrides):
        values = dict(
            author=self.teacher,
            title="RC low-pass filter",
            summary="",
            netlist=RC_NET,
            config=copy.deepcopy(RC_CONFIG),
            readings=copy.deepcopy(RC_READINGS),
            questions=[],
            simulation={},
            published=True,
            grouped=False,
            mode="practice",
            policy={},
        )
        values.update(overrides)
        return Experiment.objects.create(**values)

    def post(self, lab, body, user=None, client=None):
        api = client or self.client
        if client is None:
            api.force_authenticate(user or self.student)
        return api.post(f"/api/labs/{lab.pk}/rc-preview/", body, format="json")

    def assert_safe_error(self, response, status):
        self.assertEqual(response.status_code, status, getattr(response, "data", None))
        detail = response.data.get("detail")
        self.assertIsInstance(detail, str)
        self.assertTrue(detail.strip())

    def test_six_fixture_samples_match_ngspice_and_independent_math(self):
        for (
            resistance,
            frequency,
            expected_vpp,
            expected_rms,
            expected_gain,
            expected_phase,
            expected_cutoff,
            expected_suggestion,
        ) in FIXTURE_SAMPLES:
            with self.subTest(resistance=resistance, frequency=frequency):
                response = self.post(
                    self.rc_lab,
                    {"resistance_ohm": resistance, "frequency_hz": frequency},
                )
                self.assertEqual(response.status_code, 200, response.data)
                data = response.data
                self.assertEqual(set(data.keys()), SCHEMA_KEYS)
                self.assertEqual(data["resistance_ohm"], resistance)
                self.assertEqual(data["frequency_hz"], frequency)
                self.assertAlmostEqual(data["capacitance_f"], 1e-7, places=15)
                self.assertEqual(data["input_vpp"], 2.0)
                self.assertAlmostEqual(data["output_vpp"], expected_vpp, places=9)
                self.assertAlmostEqual(data["rms_v"], expected_rms, places=9)
                self.assertAlmostEqual(data["gain_db"], expected_gain, places=8)
                self.assertAlmostEqual(data["phase_deg"], expected_phase, places=8)
                self.assertAlmostEqual(data["cutoff_hz"], expected_cutoff, places=8)
                self.assertAlmostEqual(data["input_band"][0], 1.9, places=12)
                self.assertAlmostEqual(data["input_band"][1], 2.1, places=12)
                self.assertAlmostEqual(data["output_band"][0], expected_vpp * 0.95, places=10)
                self.assertAlmostEqual(data["output_band"][1], expected_vpp * 1.05, places=10)
                self.assertEqual(data["suggested_hz"], expected_suggestion)
                self.assertIsNone(data["reading_vpp"])
                self.assertEqual(data["verdict"], "preview")
                drive = data["drive"]
                wave = data["wave"]
                self.assertGreaterEqual(len(drive), 128)
                self.assertEqual(len(drive), len(wave))
                self.assertEqual(len(drive), 1024)
                for index in range(len(drive)):
                    self.assertEqual(drive[index][0], wave[index][0])
                    if index:
                        self.assertGreaterEqual(drive[index][0], drive[index - 1][0])
                    self.assertTrue(math.isfinite(drive[index][1]))
                    self.assertTrue(math.isfinite(wave[index][1]))
                    self.assertTrue(math.isfinite(drive[index][0]))
                wave_values = [v for _, v in wave]
                self.assertAlmostEqual(
                    max(wave_values) - min(wave_values), data["output_vpp"], places=9
                )
                self.assertAlmostEqual(
                    math.sqrt(sum(v * v for v in wave_values) / len(wave_values)),
                    data["rms_v"],
                    places=9,
                )
                tau, fc, gain, phase, vpp, rms = analytic_rc(
                    resistance, 1e-7, frequency
                )
                self.assertAlmostEqual(data["cutoff_hz"], fc, delta=1e-6)
                self.assertLessEqual(abs(data["output_vpp"] / vpp - 1.0), 0.03)
                self.assertLessEqual(abs(data["rms_v"] / rms - 1.0), 0.01)
                self.assertLessEqual(abs(data["gain_db"] - gain), 0.05)
                self.assertLessEqual(abs(data["phase_deg"] - phase), 0.25)
                times = [t for t, _ in drive]
                omega = 2.0 * math.pi * frequency
                cos_wt = [math.cos(omega * t) for t in times]
                sin_wt = [math.sin(omega * t) for t in times]
                count = len(times)
                d_re = 2.0 * sum(v * c for v, c in zip([v for _, v in drive], cos_wt, strict=True)) / count
                d_im = -2.0 * sum(v * s for v, s in zip([v for _, v in drive], sin_wt, strict=True)) / count
                w_re = 2.0 * sum(v * c for v, c in zip(wave_values, cos_wt, strict=True)) / count
                w_im = -2.0 * sum(v * s for v, s in zip(wave_values, sin_wt, strict=True)) / count
                transfer = complex(w_re, w_im) / complex(d_re, d_im)
                self.assertLessEqual(abs(abs(transfer) / (vpp / 2.0) - 1.0), 0.02)
                measured_phase = math.degrees(math.atan2(transfer.imag, transfer.real))
                wrapped = (measured_phase - phase + 180.0) % 360.0 - 180.0
                self.assertLessEqual(abs(wrapped), 1.0)

    def test_verdicts_suggestions_and_fresh_rapid_settings(self):
        lab = self.rc_lab
        response = self.post(lab, {"resistance_ohm": 1000, "frequency_hz": 100, "reading_vpp": 2.00})
        self.assertEqual(response.data["verdict"], "inconclusive")
        self.assertEqual(response.data["suggested_hz"], 1000)
        self.assertEqual(response.data["reading_vpp"], 2.0)
        response = self.post(lab, {"resistance_ohm": 1000, "frequency_hz": 200, "reading_vpp": 2.00})
        self.assertEqual(response.data["verdict"], "inconclusive")
        self.assertEqual(response.data["suggested_hz"], 1000)
        response = self.post(lab, {"resistance_ohm": 4700, "frequency_hz": 100})
        self.assertEqual(response.data["suggested_hz"], 200)
        self.assertEqual(response.data["verdict"], "preview")
        for reading, verdict in [(2.00, "possible_input"), (1.69, "consistent"), (0.50, "mismatch")]:
            response = self.post(
                lab, {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": reading}
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data["verdict"], verdict)
            self.assertEqual(response.data["reading_vpp"], reading)
            self.assertIsNone(response.data["suggested_hz"])
        for body in [
            {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": None},
            {"resistance_ohm": 1000, "frequency_hz": 1000},
        ]:
            response = self.post(lab, body)
            self.assertEqual(response.data["verdict"], "preview")
            self.assertIsNone(response.data["reading_vpp"])
        calls = []
        original_run = SpiceRunner.run

        def counting_run(runner, net, cfg):
            calls.append((cfg["frequency"], net))
            return original_run(runner, net, cfg)

        with patch.object(SpiceRunner, "run", counting_run):
            for resistance, frequency, expected_vpp, *_ in [
                FIXTURE_SAMPLES[2],
                FIXTURE_SAMPLES[3],
                FIXTURE_SAMPLES[5],
                FIXTURE_SAMPLES[4],
            ]:
                response = self.post(
                    lab, {"resistance_ohm": resistance, "frequency_hz": frequency}
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["resistance_ohm"], resistance)
                self.assertEqual(response.data["frequency_hz"], frequency)
                self.assertAlmostEqual(response.data["output_vpp"], expected_vpp, places=9)
        self.assertEqual(len(calls), 4)
        self.assertEqual([cfg_f for cfg_f, _ in calls], [1000, 1000, 1450, 200])
        self.assertIn("R1 in out 2200.0", calls[1][1])
        self.assertIn("R1 in out 1370.0", calls[2][1])
        self.assertIn("R1 in out 4700.0", calls[3][1])

    def test_inclusive_edges_and_fresh_off_grid_example(self):
        lab = self.rc_lab
        for resistance, frequency in [(220, 50), (4700, 5000), (220, 5000), (4700, 50)]:
            with self.subTest(resistance=resistance, frequency=frequency):
                response = self.post(
                    lab, {"resistance_ohm": resistance, "frequency_hz": frequency}
                )
                self.assertEqual(response.status_code, 200, response.data)
                data = response.data
                self.assertEqual(set(data.keys()), SCHEMA_KEYS)
                _, fc, gain, phase, vpp, rms = analytic_rc(resistance, 1e-7, frequency)
                self.assertAlmostEqual(data["cutoff_hz"], fc, places=8)
                self.assertLessEqual(abs(data["output_vpp"] / vpp - 1.0), 0.03)
                self.assertLessEqual(abs(data["rms_v"] / rms - 1.0), 0.01)
                self.assertLessEqual(abs(data["gain_db"] - gain), 0.05)
                self.assertLessEqual(abs(data["phase_deg"] - phase), 0.25)
        for reading in (0, 100):
            response = self.post(
                lab, {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": reading}
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data["verdict"], "mismatch")
            self.assertEqual(response.data["reading_vpp"], reading)

        # Fresh off-grid point, independently checked against closed form and a direct ngspice run.
        resistance, frequency = 3333.0, 150.0
        direct_net = RC_NET.replace("R1 in out 1k", f"R1 in out {resistance!r}")
        direct = SpiceRunner().run(
            direct_net,
            {
                "source": "V1",
                "output": "out",
                "amplitude": 1,
                "frequency": frequency,
                "waveform": "sine",
            },
        )
        response = self.post(
            lab,
            {
                "resistance_ohm": resistance,
                "frequency_hz": frequency,
                "reading_vpp": 2.0,
            },
        )
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        _, fc, gain, phase, vpp, rms = analytic_rc(resistance, 1e-7, frequency)
        self.assertAlmostEqual(data["cutoff_hz"], fc, places=8)
        self.assertAlmostEqual(data["output_vpp"], direct["vpp"], places=9)
        self.assertAlmostEqual(data["rms_v"], direct["rms"], places=9)
        self.assertAlmostEqual(data["gain_db"], direct["gain"], places=8)
        self.assertAlmostEqual(data["phase_deg"], direct["phase"], places=8)
        self.assertEqual(data["drive"], direct["drive"])
        self.assertEqual(data["wave"], direct["wave"])
        self.assertLessEqual(abs(data["output_vpp"] / vpp - 1.0), 0.03)
        self.assertLessEqual(abs(data["gain_db"] - gain), 0.05)
        self.assertLessEqual(abs(data["phase_deg"] - phase), 0.25)
        self.assertEqual(data["verdict"], "inconclusive")
        self.assertEqual(data["suggested_hz"], 1000)

        separated = self.post(lab, {"resistance_ohm": 1000, "frequency_hz": 1000}).data
        low, high = separated["output_band"]
        for reading, verdict in [
            (1.9, "possible_input"),
            (2.1, "possible_input"),
            (low, "consistent"),
            (high, "consistent"),
            (low - 1e-4, "mismatch"),
            (high + 1e-4, "mismatch"),
        ]:
            with self.subTest(reading=reading):
                check = self.post(
                    lab,
                    {
                        "resistance_ohm": 1000,
                        "frequency_hz": 1000,
                        "reading_vpp": reading,
                    },
                )
                self.assertEqual(check.status_code, 200)
                self.assertEqual(check.data["verdict"], verdict)
        overlapping = self.post(lab, {"resistance_ohm": 1000, "frequency_hz": 100}).data
        for reading, verdict in [
            (1.9, "inconclusive"),
            (overlapping["output_band"][1], "inconclusive"),
            (2.1, "possible_input"),
            (overlapping["output_band"][0], "consistent"),
        ]:
            with self.subTest(overlapping_reading=reading):
                check = self.post(
                    lab,
                    {
                        "resistance_ohm": 1000,
                        "frequency_hz": 100,
                        "reading_vpp": reading,
                    },
                )
                self.assertEqual(check.status_code, 200)
                self.assertEqual(check.data["verdict"], verdict)

    def test_invalid_payloads_rejected_before_simulation(self):
        lab = self.rc_lab
        invalid_bodies = [
            {},
            {"resistance_ohm": 1000},
            {"frequency_hz": 1000},
            {"resistance_ohm": 1000, "frequency_hz": 1000, "netlist": RC_NET},
            {"resistance_ohm": 1000, "frequency_hz": 1000, "showcase_key": "rc-lowpass"},
            {"resistance_ohm": "1000", "frequency_hz": 1000},
            {"resistance_ohm": 1000, "frequency_hz": "1000"},
            {"resistance_ohm": True, "frequency_hz": 1000},
            {"resistance_ohm": 1000, "frequency_hz": False},
            {"resistance_ohm": None, "frequency_hz": 1000},
            {"resistance_ohm": 1000, "frequency_hz": None},
            {"resistance_ohm": 219.999, "frequency_hz": 1000},
            {"resistance_ohm": 4700.001, "frequency_hz": 1000},
            {"resistance_ohm": 1000, "frequency_hz": 49.999},
            {"resistance_ohm": 1000, "frequency_hz": 5000.001},
            {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": "1.69"},
            {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": True},
            {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": -0.001},
            {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": 100.001},
            [],
        ]
        self.client.force_authenticate(self.student)
        sessions_before = Session.objects.count()
        with patch("lab.rc_preview.SpiceRunner") as runner_cls:
            for body in invalid_bodies:
                with self.subTest(body=body):
                    response = self.post(lab, body)
                    self.assert_safe_error(response, 400)
            for raw in [
                "not json",
                '"text"',
                "null",
                "[]",
                '{"resistance_ohm": NaN, "frequency_hz": 1000}',
                '{"resistance_ohm": 1000, "frequency_hz": Infinity}',
                '{"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": -Infinity}',
            ]:
                with self.subTest(raw=raw):
                    response = self.client.post(
                        f"/api/labs/{lab.pk}/rc-preview/",
                        data=raw,
                        content_type="application/json",
                    )
                    self.assert_safe_error(response, 400)
            response = self.client.get(f"/api/labs/{lab.pk}/rc-preview/")
            self.assert_safe_error(response, 405)
            runner_cls.assert_not_called()
            runner_cls.return_value.run.assert_not_called()
        self.assertEqual(Session.objects.count(), sessions_before)

    def test_authz_availability_and_policy_denials_before_simulation(self):
        lab = self.rc_lab
        with patch("lab.rc_preview.SpiceRunner") as runner_cls:
            anonymous = APIClient()
            response = anonymous.post(
                f"/api/labs/{lab.pk}/rc-preview/",
                {"resistance_ohm": 1000, "frequency_hz": 1000},
                format="json",
            )
            self.assert_safe_error(response, 401)

            response = self.post(lab, {"resistance_ohm": 1000, "frequency_hz": 1000}, user=self.teacher)
            self.assert_safe_error(response, 403)

            self.client.force_authenticate(self.student)
            response = self.client.post(
                "/api/labs/999999/rc-preview/",
                {"resistance_ohm": 1000, "frequency_hz": 1000},
                format="json",
            )
            self.assert_safe_error(response, 404)

            draft = self.make_lab(title="RC low-pass filter", published=False)
            response = self.post(draft, {"resistance_ohm": 1000, "frequency_hz": 1000})
            self.assert_safe_error(response, 404)

            archived = self.make_lab(config={**RC_CONFIG, "archived": True})
            response = self.post(archived, {"resistance_ohm": 1000, "frequency_hz": 1000})
            self.assert_safe_error(response, 404)

            grouped = self.make_lab(grouped=True)
            assignment = LabAssignment.objects.create(
                author=self.teacher,
                title="Assignment containing an RC copy",
                published=True,
                mode="practice",
                policy={},
            )
            LabSection.objects.create(
                assignment=assignment,
                experiment=grouped,
                title="Section",
                approved=True,
            )
            Session.objects.create(student=self.student, lab=grouped)
            # The child is reachable through the same queryset the API uses, yet preview denies it.
            self.assertIn(grouped, allowed_labs(self.student))
            response = self.post(grouped, {"resistance_ohm": 1000, "frequency_hz": 1000})
            self.assert_safe_error(response, 404)

            submitted = self.make_lab()
            Session.objects.create(
                student=self.student, lab=submitted, submitted_at=timezone.now()
            )
            response = self.post(submitted, {"resistance_ohm": 1000, "frequency_hz": 1000})
            self.assert_safe_error(response, 403)

            no_exploration = self.make_lab(
                policy={"allow_exploration": False, "results_released": True}
            )
            response = self.post(no_exploration, {"resistance_ohm": 1000, "frequency_hz": 1000})
            self.assert_safe_error(response, 403)

            unreleased = self.make_lab(
                policy={"allow_exploration": True, "results_released": False}
            )
            response = self.post(unreleased, {"resistance_ohm": 1000, "frequency_hz": 1000})
            self.assert_safe_error(response, 403)

            exam = self.make_lab(
                mode="exam",
                policy={"allow_exploration": True, "results_released": True},
            )
            response = self.post(exam, {"resistance_ohm": 1000, "frequency_hz": 1000})
            self.assert_safe_error(response, 403)

            locked_exam = self.make_lab(
                mode="exam",
                policy={"allow_exploration": True, "results_released": False},
            )
            response = self.post(locked_exam, {"resistance_ohm": 1000, "frequency_hz": 1000})
            self.assert_safe_error(response, 403)

            released_exam = self.make_lab(
                mode="exam",
                policy={"allow_exploration": True, "results_released": True},
            )
            response = self.post(released_exam, {"resistance_ohm": 1000, "frequency_hz": 1000})
            self.assert_safe_error(response, 403)

            runner_cls.assert_not_called()
            runner_cls.return_value.run.assert_not_called()

    def test_spoofed_metadata_and_malformed_topologies_rejected_before_simulation(self):
        bad_labs = [
            self.make_lab(
                netlist="V1 in 0 0\nC1 in out 100n\nR1 out 0 1k",
            ),
            self.make_lab(netlist="V1 in 0 0\nR1 in out 1k\nR2 out 0 1k"),
            self.make_lab(netlist="V1 in 0 0\nR1 in out 1k\nC1 out 0 100n\nR2 out 0 1meg"),
            self.make_lab(netlist="V1 in 0 0\nR1 in out 1k\nC1 out 0 1u"),
            self.make_lab(netlist="V1 in 0 0\nR1 in out 2.2k\nC1 out 0 100n"),
            self.make_lab(netlist="V1 in 0 1\nR1 in out 1k\nC1 out 0 100n"),
            self.make_lab(netlist="V1 0 in 0\nR1 in out 1k\nC1 out 0 100n"),
            self.make_lab(netlist="not a netlist"),
            self.make_lab(netlist="V1 in 0 0\nR1 in out 1k\nC1 out 0 100n\n.control\nquit"),
            self.make_lab(config={**RC_CONFIG, "amplitude": 2}),
            self.make_lab(config={**RC_CONFIG, "frequency": 2000}),
            self.make_lab(config={**RC_CONFIG, "waveform": "triangle"}),
            self.make_lab(config={**RC_CONFIG, "source": "V2"}),
            self.make_lab(config={**RC_CONFIG, "output": "in"}),
            self.make_lab(config=["not", "a", "dict"]),
            self.make_lab(
                readings=[dict(item, tolerance=50) if item["metric"] == "vpp" else item for item in RC_READINGS]
            ),
            self.make_lab(readings=[item for item in RC_READINGS if item["metric"] != "rms"]),
            self.make_lab(
                readings=[dict(item, absolute=0.5) if item["metric"] == "gain" else item for item in RC_READINGS]
            ),
            self.make_lab(readings={"metric": "vpp"}),
            self.make_lab(config={**RC_CONFIG, "variants": [{"label": "alt"}]}),
        ]
        divider = Experiment.objects.get(
            author=self.teacher,
            netlist="V1 in 0 5\nR1 in out 1k\nR2 out 0 2k",
        )
        bad_labs.append(divider)
        self.client.force_authenticate(self.student)
        with patch("lab.spice.SpiceRunner.run") as run_mock:
            for index, bad in enumerate(bad_labs):
                with self.subTest(index=index, netlist=bad.netlist[:40], config=str(bad.config)[:40]):
                    response = self.post(bad, {"resistance_ohm": 1000, "frequency_hz": 1000})
                    self.assert_safe_error(response, 400)
            run_mock.assert_not_called()

        # A valid authoritative RC lab with a misleading title is still accepted.
        renamed = self.make_lab(title="Resistive divider", summary="Not the reviewed RC title")
        response = self.post(renamed, {"resistance_ohm": 1000, "frequency_hz": 1000})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["verdict"], "preview")

    def test_no_side_effects_and_no_session_creation(self):
        lab = self.rc_lab
        other_client = APIClient()
        other_client.force_authenticate(self.other)
        before_lab = Experiment.objects.filter(pk=lab.pk).values(
            "netlist", "config", "readings", "simulation", "questions", "published",
            "grouped", "mode", "policy", "updated",
        ).get()
        counts_before = {
            model: model.objects.count()
            for model in (Experiment, Session, Measurement, LabAssignment, BodeStudioSession)
        }
        with CaptureQueriesContext(connection) as captured:
            response = other_client.post(
                f"/api/labs/{lab.pk}/rc-preview/",
                {"resistance_ohm": 1370, "frequency_hz": 1450},
                format="json",
            )
        self.assertEqual(response.status_code, 200, response.data)
        write_verbs = ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER")
        for query in captured.captured_queries:
            sql = query["sql"].lstrip().upper()
            self.assertFalse(sql.startswith(write_verbs), query["sql"])
        self.assertFalse(Session.objects.filter(student=self.other, lab=lab).exists())
        self.post(lab, {"resistance_ohm": 999999, "frequency_hz": 1000})
        self.post(lab, {"resistance_ohm": 1000, "frequency_hz": 1000}, user=self.teacher)
        after_lab = Experiment.objects.filter(pk=lab.pk).values(
            "netlist", "config", "readings", "simulation", "questions", "published",
            "grouped", "mode", "policy", "updated",
        ).get()
        self.assertEqual(before_lab, after_lab)
        for model, count in counts_before.items():
            self.assertEqual(model.objects.count(), count, model.__name__)
        self.assertFalse(Session.objects.filter(student=self.other, lab=lab).exists())

    def test_other_users_submission_does_not_block_and_no_shared_cache(self):
        lab = self.make_lab()
        Session.objects.create(student=self.other, lab=lab, submitted_at=timezone.now())
        response = self.post(
            lab,
            {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": 1.69},
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["verdict"], "consistent")
        other_client = APIClient()
        other_client.force_authenticate(self.other)
        response = other_client.post(
            f"/api/labs/{lab.pk}/rc-preview/",
            {"resistance_ohm": 1000, "frequency_hz": 1000},
            format="json",
        )
        self.assert_safe_error(response, 403)
        fresh_client = APIClient()
        fresh_client.force_authenticate(self.student)
        response = fresh_client.post(
            f"/api/labs/{lab.pk}/rc-preview/",
            {"resistance_ohm": 1000, "frequency_hz": 1000, "reading_vpp": 2.0},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["verdict"], "possible_input")
        self.assertEqual(response.data["reading_vpp"], 2.0)
        response = fresh_client.post(
            f"/api/labs/{lab.pk}/rc-preview/",
            {"resistance_ohm": 1000, "frequency_hz": 1000},
            format="json",
        )
        self.assertEqual(response.data["verdict"], "preview")
        self.assertIsNone(response.data["reading_vpp"])

    def test_simulator_failures_return_safe_service_errors(self):
        lab = self.rc_lab
        self.client.force_authenticate(self.student)
        body = {"resistance_ohm": 1000, "frequency_hz": 1000}
        missing = str(Path(__file__).resolve().parents[1] / "tmp/test-data/missing-ngspice.exe")
        with patch.dict(os.environ, {"NGSPICE": missing}):
            response = self.post(lab, body)
            self.assert_safe_error(response, 503)
            self.assertIn("simulator", response.data["detail"].lower())
        with patch("lab.rc_preview.SpiceRunner") as runner_cls:
            runner = runner_cls.return_value
            runner.exe = None
            runner.run.side_effect = FileNotFoundError("C:/secret/internal/ngspice.exe")
            response = self.post(lab, body)
            self.assert_safe_error(response, 503)
            self.assertNotIn("secret", response.data["detail"])
            runner.run.side_effect = ValueError("internal ngspice log details")
            response = self.post(lab, body)
            self.assert_safe_error(response, 503)
            self.assertNotIn("internal", response.data["detail"])
            for bad_sim in [
                {"settled": False},
                {"settled": True, "drive": None, "wave": None, "gain": 0, "phase": 0},
                {"settled": True, "drive": [], "wave": [], "gain": 0, "phase": 0},
            ]:
                with self.subTest(bad=bad_sim.get("settled")):
                    runner.run.side_effect = None
                    runner.run.return_value = bad_sim
                    response = self.post(lab, body)
                    self.assert_safe_error(response, 503)
                    self.assertNotIn("Traceback", response.data["detail"])
            sim = synthetic_rc_sim(1000.0, 1e-7, 1000.0)
            nan_wave = copy.deepcopy(sim)
            nan_wave["wave"][5][1] = float("nan")
            unsorted = copy.deepcopy(sim)
            unsorted["wave"][5][0] = unsorted["wave"][4][0] - 1e-9
            mismatched = copy.deepcopy(sim)
            mismatched["wave"][5][0] += 1e-4
            scaled = copy.deepcopy(sim)
            scaled["wave"] = [[t, v * 0.5] for t, v in scaled["wave"]]
            wave_values = [v for _, v in scaled["wave"]]
            scaled["vpp"] = max(wave_values) - min(wave_values)
            scaled["rms"] = math.sqrt(sum(v * v for v in wave_values) / len(wave_values))
            for index, bad_sim in enumerate([nan_wave, unsorted, mismatched, scaled]):
                with self.subTest(index=index):
                    runner.run.side_effect = None
                    runner.run.return_value = bad_sim
                    response = self.post(lab, body)
                    self.assert_safe_error(response, 503)
                    self.assertNotIn("Traceback", response.data["detail"])
        self.assertFalse(
            Session.objects.filter(student=self.student, lab=lab).exists()
        )

    def test_real_jwt_login_and_exact_route_bypasses_generic_action(self):
        anonymous = APIClient()
        login = anonymous.post(
            "/api/login/", {"username": "student", "password": "Scope471!"}, format="json"
        )
        self.assertEqual(login.status_code, 200, login.data)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Bearer " + login.data["token"])
        with patch("lab.views.act", side_effect=AssertionError("generic action route used")):
            response = client.post(
                f"/api/labs/{self.rc_lab.pk}/rc-preview/",
                {"resistance_ohm": 1000, "frequency_hz": 1000},
                format="json",
            )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(json.loads(response.content)["verdict"], "preview")

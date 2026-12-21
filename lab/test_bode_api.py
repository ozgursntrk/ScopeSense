import io
import json
import math
from unittest.mock import patch

import numpy as np
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from rest_framework.test import APITestCase

from .models import Experiment
from .tests import NET


def _rc_h(frequency, fc=1591.5494309189535):
    h = 1.0 / (1.0 + 1j * frequency / fc)
    return abs(h), math.degrees(math.atan2(h.imag, h.real))


def _csv_two_channel(frequency, gain, phase_deg, *, offset_in=0.1, offset_out=0.2,
                     cycles=9.37, samples_per_cycle=40, metadata=True):
    samples = int(round(cycles * samples_per_cycle))
    fs = frequency * samples_per_cycle
    t = np.arange(samples, dtype=float) / fs
    phase_in = math.radians(15.0)
    v_in = offset_in + np.sin(2 * math.pi * frequency * t + phase_in)
    v_out = offset_out + gain * np.sin(
        2 * math.pi * frequency * t + phase_in + math.radians(phase_deg)
    )
    lines = []
    if metadata:
        lines.extend(["ScopeSense API Test", "Model,SB-2", "2026,12"])
    lines.append("Time (ms),Input (mV),Output (V)")
    for ti, vi, vo in zip(t, v_in, v_out, strict=True):
        lines.append(f"{ti * 1e3:.12e},{vi * 1e3:.12e},{vo:.12e}")
    return ("\n".join(lines) + "\n").encode()


def _csv_three_channels(frequency=1000.0):
    fs = frequency * 40
    t = np.arange(400, dtype=float) / fs
    a = np.sin(2 * math.pi * frequency * t)
    b = 0.5 * np.sin(2 * math.pi * frequency * t - 0.4)
    c = 0.25 * np.sin(2 * math.pi * frequency * t + 0.2)
    lines = [
        "Device,ScopeX",
        "Time (ms),CH1 (mV),CH2 (V),CH3 (uV)",
    ]
    for ti, x, y, z in zip(t, a, b, c, strict=True):
        lines.append(f"{ti * 1e3:.12e},{x * 1e3:.12e},{y:.12e},{z * 1e6:.12e}")
    return ("\n".join(lines) + "\n").encode()


def _manual_points():
    points = []
    for frequency in np.geomspace(100.0, 10000.0, 12):
        gain, phase = _rc_h(float(frequency))
        points.append(
            {
                "frequency_hz": float(frequency),
                "gain_db": 20 * math.log10(gain),
                "phase_deg": phase,
                "confidence": 0.98,
                "source": "manual",
            }
        )
    return points


class BodeApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("demo", stdout=io.StringIO())
        cls.teacher = User.objects.get(username="instructor")
        cls.student = User.objects.get(username="student")
        cls.other = User.objects.create_user(username="bode_other", password="Scope471!")

    def setUp(self):
        self.client.force_authenticate(self.teacher)
        r = self.client.post(
            "/api/studio/save/",
            {
                "title": "Bode API Practice RC",
                "summary": "RC low-pass filter.",
                "netlist": NET,
                "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
                "readings": [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                "questions": [],
                "mode": "practice",
                "policy": {},
                "published": True,
                "confirmed": True,
            },
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.data)
        self.lab_id = r.data["id"]
        self.client.force_authenticate(self.student)

    def _url(self, action, lab_id=None):
        return f"/api/labs/{lab_id or self.lab_id}/{action}/"

    def test_channel_discovery_and_explicit_transfer(self):
        raw = _csv_three_channels()
        upload = SimpleUploadedFile("three.csv", raw)
        r = self.client.post(self._url("scope-channels"), {"file": upload})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["names"], ["CH1", "CH2", "CH3"])
        self.assertEqual(r.data["channel_count"], 3)
        self.assertTrue(r.data["shared_time"])
        self.assertEqual(r.data["channels"][0]["samples"], 400)
        self.assertEqual(r.data["channels"][1]["voltage_unit"], "V")
        self.assertNotIn("voltage", r.data["channels"][0])

        # Explicit selection is mandatory: omitting selectors is rejected.
        missing = self.client.post(
            self._url("scope-transfer"), {"file": SimpleUploadedFile("three.csv", raw)}
        )
        self.assertEqual(missing.status_code, 400)
        self.assertIn("channel", missing.data["detail"].lower())

        transfer = self.client.post(
            self._url("scope-transfer"),
            {
                "file": SimpleUploadedFile("three.csv", raw),
                "input_channel": "CH1",
                "output_channel": "CH2",
            },
        )
        self.assertEqual(transfer.status_code, 200, transfer.data)
        self.assertAlmostEqual(transfer.data["gain_linear"], 0.5, delta=0.02)
        self.assertAlmostEqual(transfer.data["phase_deg"], -22.9, delta=2.0)
        self.assertAlmostEqual(transfer.data["frequency_hz"], 1000.0, delta=1.0)
        self.assertEqual(transfer.data["input_channel"], "CH1")
        self.assertEqual(transfer.data["output_channel"], "CH2")
        self.assertNotIn("theory", transfer.data)
        self.assertNotIn("ac", transfer.data)

        wrong = self.client.post(
            self._url("scope-transfer"),
            {
                "file": SimpleUploadedFile("three.csv", raw),
                "input_channel": "CH1",
                "output_channel": "DoesNotExist",
            },
        )
        self.assertEqual(wrong.status_code, 400)
        self.assertIn("channel", wrong.data["detail"].lower())

    def test_invalid_and_oversized_uploads_are_rejected(self):
        for payload in (b"", b"bad", b"1,2,3\n4,5,6\n"):
            r = self.client.post(
                self._url("scope-channels"),
                {"file": SimpleUploadedFile("bad.csv", payload)},
            )
            self.assertEqual(r.status_code, 400, r.data)
        with patch("lab.bode_service.MAX_TOTAL_SAMPLES", 10):
            r = self.client.post(
                self._url("scope-channels"),
                {"file": SimpleUploadedFile("three.csv", _csv_three_channels())},
            )
            self.assertEqual(r.status_code, 400)
        with patch("lab.bode_service.MAX_SINGLE_BYTES", 10):
            r = self.client.post(
                self._url("scope-channels"),
                {"file": SimpleUploadedFile("three.csv", _csv_three_channels())},
            )
            self.assertEqual(r.status_code, 400)
        with patch("lab.bode_service.MAX_TOTAL_BYTES", 10):
            files = [
                SimpleUploadedFile(f"f{i}.csv", _csv_two_channel(1000, 0.5, -20))
                for i in range(2)
            ]
            r = self.client.post(
                self._url("bode-sweep"),
                {"files": files, "input_channel": "Input", "output_channel": "Output"},
            )
            self.assertEqual(r.status_code, 400)

    def test_multi_file_bode_sweep_and_authoritative_theory(self):
        files = []
        for frequency in (160.0, 500.0, 1000.0, 1591.549, 3000.0, 8000.0):
            gain, phase = _rc_h(frequency)
            files.append(
                SimpleUploadedFile(
                    f"measurement_{frequency:.0f}.csv",
                    _csv_two_channel(frequency, gain, phase),
                )
            )
        fake_simulation = [[1.0, -111.0, 77.0], [1e9, -112.0, 78.0]]
        r = self.client.post(
            self._url("bode-sweep"),
            {
                "files": files,
                "input_channel": "Input",
                "output_channel": "Output",
                "circuit_type": "auto",
                "simulated": fake_simulation,
                "ac": fake_simulation,
            },
        )
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(len(r.data["points"]), 6)
        self.assertEqual(r.data["errors"], [])
        self.assertFalse(r.data["partial"])
        bode = r.data["experimental"]
        self.assertEqual(bode["circuit_type"], "lowpass")
        self.assertEqual(bode["point_count"], 6)
        self.assertAlmostEqual(bode["cutoff_frequency_hz"], 1591.55, delta=120)
        self.assertTrue(r.data["theory"]["available"])
        # The authoritative lab simulation is used, never client-supplied theory.
        lab_sim = self.client.get(f"/api/labs/{self.lab_id}/").data["simulation"]
        self.assertEqual(r.data["theory"]["ac"], lab_sim["ac"])
        self.assertNotEqual(r.data["theory"]["ac"], fake_simulation)
        self.assertIsNotNone(r.data["comparison"])
        self.assertLess(r.data["comparison"]["gain_mae_db"], 1.0)
        self.assertIn("within_tolerance", r.data["comparison"])
        json.dumps(r.data)

    def test_bode_sweep_partial_errors_and_batch_limits(self):
        good = SimpleUploadedFile("good.csv", _csv_two_channel(1000, 0.7, -30))
        bad = SimpleUploadedFile("bad.csv", b"not a csv")
        r = self.client.post(
            self._url("bode-sweep"),
            {
                "files": [good, bad],
                "input_channel": "Input",
                "output_channel": "Output",
            },
        )
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(len(r.data["points"]), 1)
        self.assertTrue(r.data["partial"])
        self.assertEqual(r.data["errors"][0]["file"], "bad.csv")

        all_bad = self.client.post(
            self._url("bode-sweep"),
            {
                "files": [SimpleUploadedFile("bad.csv", b"bad")],
                "input_channel": "Input",
                "output_channel": "Output",
            },
        )
        self.assertEqual(all_bad.status_code, 400)

        with patch("lab.bode_service.MAX_FILES", 2):
            many = [
                SimpleUploadedFile(f"m{i}.csv", _csv_two_channel(1000, 0.5, -20))
                for i in range(3)
            ]
            r = self.client.post(
                self._url("bode-sweep"),
                {"files": many, "input_channel": "Input", "output_channel": "Output"},
            )
            self.assertEqual(r.status_code, 400)
            self.assertIn("2", r.data["detail"])

    def test_manual_bode_analysis_and_compare(self):
        points = _manual_points()
        analyze = self.client.post(
            self._url("bode-analyze"),
            {"points": points, "circuit_type": "auto"},
            format="json",
        )
        self.assertEqual(analyze.status_code, 200, analyze.data)
        self.assertTrue(analyze.data["analysis_only"])
        self.assertIsNone(analyze.data["theory"])
        self.assertIsNone(analyze.data["comparison"])
        self.assertEqual(analyze.data["experimental"]["circuit_type"], "lowpass")
        self.assertAlmostEqual(
            analyze.data["experimental"]["cutoff_frequency_hz"], 1591.55, delta=120
        )

        compare = self.client.post(
            self._url("bode-compare"),
            {
                "points": points,
                "circuit_type": "auto",
                "gain_tolerance_db": 1.0,
                "phase_tolerance_deg": 10.0,
                "simulated": [[1.0, 0.0, 0.0], [2.0, 0.0, 0.0]],
            },
            format="json",
        )
        self.assertEqual(compare.status_code, 200, compare.data)
        self.assertIsNotNone(compare.data["theory"])
        self.assertIsNotNone(compare.data["comparison"])
        comparison = compare.data["comparison"]
        self.assertAlmostEqual(comparison["gain_mae_db"], 0.0, delta=0.6)
        self.assertAlmostEqual(comparison["phase_mae_deg"], 0.0, delta=2.0)
        self.assertIn("cutoff_deviation_percent", comparison)
        lab_sim = self.client.get(f"/api/labs/{self.lab_id}/").data["simulation"]
        self.assertEqual(compare.data["theory"]["ac"], lab_sim["ac"])

        insufficient = self.client.post(
            self._url("bode-compare"),
            {
                "points": [
                    {"frequency_hz": 100.0, "gain_db": 0.0, "phase_deg": 0.0},
                    {"frequency_hz": 10000.0, "gain_db": -40.0, "phase_deg": -90.0},
                ],
                "circuit_type": "lowpass",
            },
            format="json",
        )
        self.assertEqual(insufficient.status_code, 200, insufficient.data)
        self.assertIsNone(insufficient.data["experimental"]["cutoff_frequency_hz"])
        self.assertTrue(insufficient.data["experimental"]["required_measurements"])

    def test_invalid_measurement_payloads_are_rejected(self):
        base = {"points": _manual_points()[:2], "circuit_type": "auto"}
        for payload in (
            {},
            {"points": [], "circuit_type": "auto"},
            {"points": "nope", "circuit_type": "auto"},
            {"points": [{"frequency_hz": 1000}], "circuit_type": "auto"},
            {
                "points": [
                    {"frequency_hz": "nan", "gain_db": 0, "phase_deg": 0}
                ],
                "circuit_type": "auto",
            },
            {
                "points": [
                    {"frequency_hz": 1000, "gain_db": 0, "phase_deg": 0, "confidence": 2}
                ],
                "circuit_type": "auto",
            },
            {**base, "circuit_type": "unknown"},
            {**base, "gain_tolerance_db": -1},
            {**base, "duplicate_tolerance": 0.9},
            {**base, "points": _manual_points() * 10},  # 120 > MAX_POINTS
        ):
            r = self.client.post(self._url("bode-compare"), payload, format="json")
            self.assertEqual(r.status_code, 400, (payload, r.data))

    def test_permissions_and_method_limits(self):
        points = _manual_points()[:3]
        self.client.force_authenticate(None)
        self.assertIn(
            self.client.post(self._url("bode-analyze"), {"points": points}, format="json").status_code,
            (401, 403),
        )
        Experiment.objects.filter(pk=self.lab_id).update(published=False)
        self.client.force_authenticate(self.other)
        self.assertEqual(
            self.client.post(self._url("bode-analyze"), {"points": points}, format="json").status_code,
            404,
        )
        Experiment.objects.filter(pk=self.lab_id).update(published=True)
        self.client.force_authenticate(self.student)
        self.assertEqual(self.client.get(self._url("bode-analyze")).status_code, 405)
        transfer_missing = self.client.post(
            self._url("scope-transfer"),
            {
                "file": SimpleUploadedFile("x.csv", _csv_two_channel(1000, 0.5, -20)),
                "input_channel": "Input",
            },
        )
        self.assertEqual(transfer_missing.status_code, 400)

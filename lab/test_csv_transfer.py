import json
import math

import numpy as np
from django.test import SimpleTestCase

from . import csv_transfer, scope_csv, signals


def _signal(t, amplitude=1.0, frequency=1000.0, phase_deg=0.0, offset=0.0, harmonic3=0.0):
    omega = 2.0 * math.pi * frequency
    phase = math.radians(phase_deg)
    values = offset + amplitude * np.sin(omega * t + phase)
    if harmonic3:
        values = values + harmonic3 * np.sin(3.0 * omega * t + 0.3)
    return values


class MultiChannelCsvTests(SimpleTestCase):
    def setUp(self):
        self.time_ms = np.linspace(0.0, 12.0, 64)
        self.ch1 = 1000.0 + 100.0 * np.sin(2 * math.pi * self.time_ms / 10.0)
        self.ch2 = 0.25 + 0.1 * np.sin(2 * math.pi * self.time_ms / 10.0)
        self.ch3 = 30.0 + 5.0 * np.sin(2 * math.pi * self.time_ms / 10.0)
        self.ch4 = 0.3 + 0.02 * np.sin(2 * math.pi * self.time_ms / 10.0)

    def _shared_raw(self, delimiter=",", decimal="."):
        lines = [
            "ScopeSense Demo Scope",
            "Model,SS-1000",
            "Sample Rate,1.000000e+06",
            "Record Length,64",
            "Serial Number,SN42",
        ]
        header = delimiter.join(["Time (ms)", "CH1 (mV)", "CH2 (V)", "CH3 (uV)", "CH4 (V)"])
        lines.append(header)
        for i in range(len(self.time_ms)):
            values = [self.time_ms[i], self.ch1[i], self.ch2[i], self.ch3[i], self.ch4[i]]
            if decimal == ",":
                cells = [f"{v:.12e}".replace(".", ",") for v in values]
                if delimiter == ",":
                    cells = [f'"{cell}"' for cell in cells]
            else:
                cells = [f"{v:.12e}" for v in values]
            lines.append(delimiter.join(cells))
        lines.append(header)  # trailing header
        return ("\n".join(lines) + "\n").encode()

    def test_shared_axis_four_channels_and_explicit_selection(self):
        for delimiter, decimal in ((",", "."), (";", ",")):
            with self.subTest(delimiter=delimiter):
                dataset = scope_csv.parse_channels(self._shared_raw(delimiter, decimal))
                self.assertEqual(dataset.names, ["CH1", "CH2", "CH3", "CH4"])
                self.assertTrue(dataset.shared_time)
                self.assertIsNotNone(dataset.time)
                self.assertEqual(len(dataset.channels), 4)
                self.assertEqual(len(dataset.channels["CH1"].time), 64)
                np.testing.assert_allclose(dataset.channels["CH1"].time, self.time_ms * 1e-3)
                np.testing.assert_allclose(dataset.channels["CH1"].voltage, self.ch1 * 1e-3, rtol=1e-9)
                np.testing.assert_allclose(dataset.channels["CH2"].voltage, self.ch2, rtol=1e-9)
                np.testing.assert_allclose(dataset.channels["CH3"].voltage, self.ch3 * 1e-6, rtol=1e-9)
                np.testing.assert_allclose(dataset.channels["CH4"].voltage, self.ch4, rtol=1e-9)
                self.assertEqual(dataset.channels["CH1"].voltage_unit, "mV")
                pair = dataset.select_pair("CH1", "CH3")
                self.assertIs(pair.input, dataset.channels["CH1"])
                self.assertIs(pair.output, dataset.channels["CH3"])
                self.assertTrue(pair.shared_time)
                json.dumps(dataset.to_dict())
                json.dumps(scope_csv.list_channels(self._shared_raw(delimiter, decimal)))

    def test_channel_alias_names_and_different_column_orders(self):
        raw = (
            "Output (V),Time (ms),Channel 1 (mV),Input (mV),Vin (V),Vout (V)\n"
            "0.5,0,1000,500,1,2\n"
            "0.49,0.001,1001,501,1.01,2.01\n"
            "0.48,0.002,1002,502,1.02,2.02\n"
        ).encode()
        dataset = scope_csv.parse_channels(raw)
        self.assertEqual(
            dataset.names, ["Output", "Channel 1", "Input", "Vin", "Vout"]
        )
        self.assertIs(dataset.resolve_channel("CH1"), dataset.channels["Channel 1"])
        self.assertIs(dataset.resolve_channel("ch 1"), dataset.channels["Channel 1"])
        self.assertIs(dataset.resolve_channel("output"), dataset.channels["Output"])
        self.assertIs(dataset.resolve_channel("input"), dataset.channels["Input"])
        self.assertIs(dataset.resolve_channel("VIN"), dataset.channels["Vin"])
        self.assertIs(dataset.resolve_channel("vout"), dataset.channels["Vout"])
        self.assertAlmostEqual(float(dataset.channels["Input"].voltage[-1]), 502e-3)
        self.assertAlmostEqual(float(dataset.channels["Output"].voltage[0]), 0.5)

    def test_metadata_and_unit_row_apply_once(self):
        raw = (
            "Device;ScopeX\r\n"
            "Firmware;1.2.3\r\n"
            "Time;Input;Output\r\n"
            "ms;mV;V\r\n"
            "0;1000;0.5\r\n"
            "1;1001;0.49\r\n"
            "2;1002;0.48\r\n"
        ).encode()
        dataset = scope_csv.parse_channels(raw)
        self.assertEqual(dataset.names, ["Input", "Output"])
        self.assertAlmostEqual(float(dataset.channels["Input"].time[-1]), 0.002)
        self.assertAlmostEqual(float(dataset.channels["Input"].voltage[-1]), 1.002)
        self.assertAlmostEqual(float(dataset.channels["Output"].voltage[-1]), 0.48)
        pair = dataset.select_pair("Input", "Output")
        self.assertEqual(pair.input.voltage_unit, "mV")
        self.assertEqual(pair.output.voltage_unit, "V")

    def test_explicit_separate_time_columns_different_units_and_order(self):
        raw = (
            "CH1 (V),Time 2 (us),CH2 (mV),Time 1 (ms)\n"
            "1.0,100,2000,0\n"
            "1.1,200,2100,1\n"
            "1.2,300,2200,2\n"
        ).encode()
        # Tags: Time 1 (ms) belongs to CH1, Time 2 (us) belongs to CH2.
        dataset = scope_csv.parse_channels(raw)
        self.assertFalse(dataset.shared_time)
        ch1 = dataset.channels["CH1"]
        ch2 = dataset.channels["CH2"]
        np.testing.assert_allclose(ch1.time, [0.0, 0.001, 0.002])
        np.testing.assert_allclose(ch1.voltage, [1.0, 1.1, 1.2])
        np.testing.assert_allclose(ch2.time, [100e-6, 200e-6, 300e-6])
        np.testing.assert_allclose(ch2.voltage, [2.0, 2.1, 2.2])

    def test_separate_time_columns_with_missing_interleaved_rows(self):
        raw = (
            "Time 1 (ms),CH1 (V),Time 2 (us),CH2 (V)\n"
            "0,1.0,,\n"
            ",,0,2.0\n"
            "1,1.1,,\n"
            ",,50,2.1\n"
            "2,1.2,,\n"
            ",,100,2.2\n"
        ).encode()
        dataset = scope_csv.parse_channels(raw)
        self.assertFalse(dataset.shared_time)
        self.assertEqual(len(dataset.channels["CH1"].time), 3)
        self.assertEqual(len(dataset.channels["CH2"].time), 3)
        np.testing.assert_allclose(dataset.channels["CH1"].time, [0.0, 0.001, 0.002])
        np.testing.assert_allclose(dataset.channels["CH2"].time, [0.0, 50e-6, 100e-6])

    def test_tagged_parenthesized_time_columns(self):
        raw = (
            "Time (CH1) (ms),CH1 (V),Time (CH2) (ms),CH2 (V)\n"
            "0,1,0,2\n"
            "1,1.1,2,2.2\n"
            "2,1.2,4,2.4\n"
        ).encode()
        dataset = scope_csv.parse_channels(raw)
        self.assertFalse(dataset.shared_time)
        np.testing.assert_allclose(dataset.channels["CH1"].time, [0.0, 0.001, 0.002])
        np.testing.assert_allclose(dataset.channels["CH2"].time, [0.0, 0.002, 0.004])
        named = (
            "Input Time (ms),Input (V),Output Time (us),Output (V)\n"
            "0,1,0,2\n"
            "1,1.1,500,2.2\n"
            "2,1.2,1000,2.4\n"
        ).encode()
        named_data = scope_csv.parse_channels(named)
        self.assertFalse(named_data.shared_time)
        np.testing.assert_allclose(named_data.channels["Input"].time, [0.0, 0.001, 0.002])
        np.testing.assert_allclose(named_data.channels["Output"].time, [0.0, 0.0005, 0.001])

    def test_explicit_separate_channel_blocks(self):
        raw = (
            "Time (ms),CH1 (V)\n"
            "0,1.0\n1,1.1\n2,1.2\n"
            "Device,next block\n"
            "Time (us),CH2 (mV)\n"
            "0,2000\n100,2100\n200,2200\n"
        ).encode()
        dataset = scope_csv.parse_channels(raw)
        self.assertEqual(dataset.names, ["CH1", "CH2"])
        self.assertFalse(dataset.shared_time)
        np.testing.assert_allclose(dataset.channels["CH1"].time, [0.0, 0.001, 0.002])
        np.testing.assert_allclose(dataset.channels["CH2"].time, [0.0, 100e-6, 200e-6])
        np.testing.assert_allclose(dataset.channels["CH2"].voltage, [2.0, 2.1, 2.2])

    def test_duplicate_block_for_same_channel_is_rejected_but_trailing_header_is_ok(self):
        block = "Time (ms),CH1 (V)\n0,1\n1,1.1\n2,1.2\n"
        with self.assertRaisesRegex(ValueError, "(?i)block|channel"):
            scope_csv.parse_channels((block + block).encode())
        with self.assertRaisesRegex(ValueError, "(?i)block|channel"):
            scope_csv.parse_channels((block + "Time (ms),CH1 (V)\n3,1.3\n4,1.4\n").encode())
        # A trailing repeated header with no data is tolerated.
        dataset = scope_csv.parse_channels((block + "Time (ms),CH1 (V)\n").encode())
        self.assertEqual(dataset.names, ["CH1"])

    def test_no_automatic_ambiguous_channel_selection(self):
        dataset = scope_csv.parse_channels(self._shared_raw())
        with self.assertRaises(ValueError):
            dataset.select_pair(None, "CH2")
        with self.assertRaises(ValueError):
            dataset.select_pair("CH1", None)
        with self.assertRaises(ValueError):
            dataset.select_pair("CH1", "CH1")
        with self.assertRaises(ValueError):
            dataset.resolve_channel("CH9")
        with self.assertRaises(ValueError):
            scope_csv.read_channel_pair(self._shared_raw(), "CH1", "Missing")
        with self.assertRaises(ValueError):
            scope_csv.read_channel_pair(self._shared_raw())
        self.assertEqual(scope_csv.channel_names(self._shared_raw()), ["CH1", "CH2", "CH3", "CH4"])
        pair = scope_csv.read_channel_pair(self._shared_raw(), "CH1", "CH2")
        self.assertEqual(pair.input.name, "CH1")
        self.assertEqual(pair.output.name, "CH2")

    def test_duplicate_or_incompatible_channels_are_rejected(self):
        duplicate = (
            "Time (ms),CH1 (V),Channel 1 (V)\n"
            "0,1,1\n1,1.1,1.1\n2,1.2,1.2\n"
        ).encode()
        with self.assertRaisesRegex(ValueError, "(?i)duplicate|ambiguous"):
            scope_csv.parse_channels(duplicate)
        bad_unit = (
            "Time (ms),CH1 (V),CH2 (A)\n"
            "0,1,2\n1,1.1,2.1\n2,1.2,2.2\n"
        ).encode()
        with self.assertRaisesRegex(ValueError, "(?i)unit"):
            scope_csv.parse_channels(bad_unit)
        conflict = (
            "Time (ms),CH1 (mV)\nms,V\n0,1000\n1,1001\n2,1002\n"
        ).encode()
        with self.assertRaisesRegex(ValueError, "(?i)unit"):
            scope_csv.parse_channels(conflict)

    def test_headerless_and_existing_single_channel_read_csv_preserved(self):
        raw = (
            b"0,0.0\n0.001,0.1\n0.002,0.2\n"
        )
        dataset = scope_csv.parse_channels(raw)
        self.assertEqual(dataset.names, ["CH1"])
        self.assertTrue(dataset.shared_time)
        with self.assertRaises(ValueError):
            scope_csv.parse_channels(b"0,0,0\n1,1,1\n2,2,2\n")
        with self.assertRaises(ValueError):
            signals.read_csv(
                (
                    "Time (ms),CH1 (V),CH2 (V)\n"
                    + "".join(f"{i},1,2\n" for i in range(40))
                ).encode()
            )


class CsvTransferTests(SimpleTestCase):
    def test_known_gain_phase_delay_dc_and_different_sampling_rates(self):
        duration = 0.01234  # intentionally non-integer number of 1 kHz cycles
        t_in = np.arange(0.0, duration, 1.0 / 48000.0)
        t_out = np.arange(0.0, duration, 1.0 / 32000.0)
        v_in = _signal(t_in, amplitude=1.0, frequency=1000.0, phase_deg=15.0, offset=0.3)
        v_out = _signal(
            t_out, amplitude=0.5, frequency=1000.0, phase_deg=15.0 - 45.0, offset=1.2
        )
        result = csv_transfer.analyze_transfer(t_in, v_in, t_out, v_out)
        self.assertAlmostEqual(result["input_frequency_hz"], 1000.0, delta=0.2)
        self.assertAlmostEqual(result["output_frequency_hz"], 1000.0, delta=0.2)
        self.assertAlmostEqual(result["gain_linear"], 0.5, delta=2e-3)
        self.assertAlmostEqual(result["gain_db"], 20 * math.log10(0.5), delta=0.02)
        self.assertAlmostEqual(result["phase_deg"], -45.0, delta=0.5)
        self.assertAlmostEqual(result["time_delay_s"], (45.0 / 360.0) / 1000.0, delta=2e-6)
        self.assertAlmostEqual(result["dc_offset_difference_v"], 0.9, delta=1e-6)
        self.assertAlmostEqual(result["input_dc_offset_v"], 0.3, delta=1e-6)
        self.assertAlmostEqual(result["output_dc_offset_v"], 1.2, delta=1e-6)
        self.assertAlmostEqual(result["input_fundamental_amplitude_v"], 1.0, delta=2e-3)
        self.assertAlmostEqual(result["output_fundamental_amplitude_v"], 0.5, delta=1e-3)
        self.assertAlmostEqual(result["input_vpp_v"], 2.0, delta=2e-2)
        self.assertAlmostEqual(result["output_vpp_v"], 1.0, delta=2e-2)
        self.assertAlmostEqual(
            result["input_model_rms_v"], math.sqrt(0.5 + 0.3**2), delta=1e-3
        )
        self.assertAlmostEqual(
            result["output_model_rms_v"], math.sqrt(0.5 * 0.25 + 1.2**2), delta=1e-3
        )
        self.assertAlmostEqual(result["input_rms_v"], math.sqrt(0.5 + 0.3**2), delta=0.02)
        self.assertAlmostEqual(result["output_rms_v"], math.sqrt(0.5 * 0.25 + 1.2**2), delta=0.02)
        self.assertTrue(result["time_delay_ambiguous"])
        self.assertAlmostEqual(result["time_delay_ambiguity_s"], 0.001, delta=2e-7)
        self.assertGreater(result["confidence"], 0.8)
        json.dumps(result)

    def test_phase_sign_matches_trace_transfer_convention(self):
        t = np.arange(0.0, 0.02, 1.0 / 20000.0)
        freq = 1000.0
        x = np.sin(2 * math.pi * freq * t)
        y = 0.7 * np.sin(2 * math.pi * freq * t - math.radians(35.0)) + 0.4
        result = csv_transfer.analyze_transfer(t, x, t, y)
        # Reproduce lab.trace.transfer's fundamental coefficient convention.
        omega = t * 2 * np.pi * result["frequency_hz"]
        basis = np.column_stack((np.ones_like(t), np.sin(omega), np.cos(omega)))

        def fundamental(values):
            _, s, c = np.linalg.lstsq(basis, values, rcond=None)[0]
            return complex(s, c)

        h = fundamental(y) / fundamental(x)
        self.assertAlmostEqual(result["gain_db"], float(20 * np.log10(abs(h))), delta=1e-6)
        self.assertAlmostEqual(result["phase_deg"], float(np.angle(h, deg=True)), delta=1e-6)
        self.assertLess(result["phase_deg"], 0)

    def test_phase_wrapping_and_delay_ambiguity(self):
        t = np.arange(0.0, 0.02, 1.0 / 50000.0)
        x = np.sin(2 * math.pi * 1000.0 * t)
        # +190 degrees is the same physical phase as -170 degrees.
        y = np.sin(2 * math.pi * 1000.0 * t + math.radians(190.0))
        result = csv_transfer.analyze_transfer(t, x, t, y)
        self.assertAlmostEqual(result["phase_deg"], -170.0, delta=0.5)
        self.assertGreaterEqual(result["phase_deg"], -180.0)
        self.assertLessEqual(result["phase_deg"], 180.0)
        candidates = result["time_delay_candidates_s"]
        self.assertEqual(len(candidates), 2)
        self.assertAlmostEqual(candidates[1] - candidates[0], 1.0 / 1000.0, delta=1e-9)

    def test_noise_reduces_confidence_and_preserves_frequency(self):
        rng = np.random.default_rng(12345)
        duration = 0.0137
        t = np.arange(0.0, duration, 1.0 / 40000.0)
        x = _signal(t, amplitude=1.0, frequency=1200.0, phase_deg=20.0)
        clean_y = _signal(t, amplitude=0.4, frequency=1200.0, phase_deg=-25.0, offset=0.1)
        noisy_x = x + rng.normal(0.0, 0.03, len(t))
        noisy_y = clean_y + rng.normal(0.0, 0.02, len(t))
        clean = csv_transfer.analyze_transfer(t, x, t, clean_y)
        noisy = csv_transfer.analyze_transfer(t, noisy_x, t, noisy_y)
        self.assertAlmostEqual(noisy["frequency_hz"], 1200.0, delta=1.0)
        self.assertAlmostEqual(noisy["gain_linear"], 0.4, delta=0.03)
        self.assertAlmostEqual(noisy["phase_deg"], -45.0, delta=3.0)
        self.assertLess(noisy["confidence"], clean["confidence"])
        self.assertTrue(any("noise" in warning.lower() or "signal-to-noise" in warning.lower() for warning in noisy["warnings"]) or noisy["confidence"] < 0.95)

    def test_nonuniform_timestamps_and_dropped_output_samples(self):
        duration = 0.0137
        t_in = np.arange(0.0, duration, 1.0 / 40000.0)
        t_out = np.arange(0.0, duration, 1.0 / 25000.0)
        rng = np.random.default_rng(99)
        dt = t_out[1] - t_out[0]
        t_out = t_out + rng.uniform(-0.05 * dt, 0.05 * dt, len(t_out))
        t_out[0] = 0.0
        keep = np.arange(len(t_out)) % 13 != 5
        t_out = t_out[keep]
        self.assertTrue(np.all(np.diff(t_out) > 0))
        v_in = _signal(t_in, amplitude=1.0, frequency=1000.0, phase_deg=10.0)
        v_out = _signal(
            t_out, amplitude=0.3, frequency=1000.0, phase_deg=-20.0, offset=0.4
        )
        result = csv_transfer.analyze_transfer(t_in, v_in, t_out, v_out)
        self.assertAlmostEqual(result["frequency_hz"], 1000.0, delta=0.1)
        self.assertAlmostEqual(result["gain_linear"], 0.3, delta=3e-3)
        self.assertAlmostEqual(result["phase_deg"], -30.0, delta=0.5)
        self.assertAlmostEqual(result["dc_offset_difference_v"], 0.4, delta=1e-4)

    def test_harmonic_distortion_estimate(self):
        t = np.arange(0.0, 0.03, 1.0 / 50000.0)
        x = _signal(t, amplitude=1.0, frequency=1000.0, harmonic3=0.10)
        y = _signal(t, amplitude=0.5, frequency=1000.0, phase_deg=-30.0, harmonic3=0.025)
        result = csv_transfer.analyze_transfer(t, x, t, y)
        self.assertAlmostEqual(result["input_thd_percent"], 10.0, delta=0.3)
        self.assertAlmostEqual(result["output_thd_percent"], 5.0, delta=0.3)
        self.assertAlmostEqual(result["gain_linear"], 0.5, delta=3e-3)
        self.assertAlmostEqual(result["phase_deg"], -30.0, delta=0.5)
        self.assertAlmostEqual(result["thd_percent"], max(result["input_thd_percent"], result["output_thd_percent"]))

    def test_frequency_mismatch_and_no_signal_errors(self):
        t = np.arange(0.0, 0.02, 1.0 / 50000.0)
        x = _signal(t, frequency=1000.0)
        y = _signal(t, frequency=1200.0)
        with self.assertRaisesRegex(ValueError, "(?i)frequen"):
            csv_transfer.analyze_transfer(t, x, t, y)
        with self.assertRaises(ValueError):
            csv_transfer.analyze_transfer(t, np.ones_like(t), t, y)
        with self.assertRaises(ValueError):
            csv_transfer.analyze_transfer(t[:4], x[:4], t[:4], y[:4])

    def test_analyze_csv_transfer_shared_and_separate_time_axes(self):
        duration = 0.0143
        t = np.arange(0.0, duration, 1.0 / 50000.0)
        x = _signal(t, amplitude=1.0, frequency=1000.0, offset=0.2)
        y = _signal(t, amplitude=0.25, frequency=1000.0, phase_deg=-60.0, offset=0.7)
        lines = ["Time (ms),Input (mV),Output (V)"]
        for ti, xi, yi in zip(t, x, y, strict=True):
            lines.append(
                f"{ti * 1e3:.12e},{xi * 1e3:.12e},{yi:.12e}"
            )
        raw = ("\n".join(lines) + "\n").encode()
        result = csv_transfer.analyze_csv_transfer(raw, "Input", "Output")
        self.assertEqual(result["input_channel"], "Input")
        self.assertEqual(result["output_channel"], "Output")
        self.assertTrue(result["shared_time"])
        self.assertAlmostEqual(result["gain_linear"], 0.25, delta=2e-3)
        self.assertAlmostEqual(result["phase_deg"], -60.0, delta=0.5)
        self.assertAlmostEqual(result["dc_offset_difference_v"], 0.5, delta=1e-6)

        # Separate time columns with different sample rates / units.
        t2 = np.arange(0.0, duration, 1.0 / 32000.0)
        y2 = _signal(t2, amplitude=0.25, frequency=1000.0, phase_deg=-60.0, offset=0.7)
        count = max(len(t), len(t2))
        lines = ["Time 1 (us),Input (mV),Time 2 (us),Output (V)"]
        for i in range(count):
            left = (
                f"{t[i] * 1e6:.12e},{x[i] * 1e3:.12e}"
                if i < len(t)
                else ","
            )
            right = (
                f"{t2[i] * 1e6:.12e},{y2[i]:.12e}"
                if i < len(t2)
                else ","
            )
            lines.append(f"{left},{right}")
        raw2 = ("\n".join(lines) + "\n").encode()
        pair = scope_csv.read_channel_pair(raw2, "Input", "Output")
        self.assertFalse(pair.shared_time)
        result2 = csv_transfer.analyze_channels(pair.input, pair.output)
        self.assertAlmostEqual(result2["frequency_hz"], 1000.0, delta=0.3)
        self.assertAlmostEqual(result2["gain_linear"], 0.25, delta=2e-3)
        self.assertAlmostEqual(result2["phase_deg"], -60.0, delta=0.6)

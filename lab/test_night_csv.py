import math
from pathlib import Path

from django.test import SimpleTestCase

from . import signals

EX = Path(__file__).resolve().parents[1] / "examples"


def _signal(n=2000, freq=1000.0, duration=0.02, offset=0.5, amplitude=2.0):
    """Return a deterministic sine wave with known metrics."""
    rows = []
    for i in range(n):
        t = duration * i / (n - 1)
        y = offset + amplitude * math.sin(2 * math.pi * freq * t)
        rows.append((t, y))
    return rows


def _join(header, rows, delimiter=",", decimal=".", time_scale=1.0, voltage_scale=1.0, swap=False):
    lines = []
    if header is not None:
        lines.append(header)
    for t, y in rows:
        tv = f"{t * time_scale:.12e}"
        yv = f"{y * voltage_scale:.12e}"
        if decimal == ",":
            tv = tv.replace(".", ",")
            yv = yv.replace(".", ",")
        cells = [tv, yv]
        if swap:
            cells.reverse()
        if delimiter == "," and decimal == ",":
            cells = [f'"{cell}"' for cell in cells]
        lines.append(delimiter.join(cells))
    return ("\n".join(lines) + "\n").encode()


def _baseline_raw(rows=None):
    rows = rows or _signal()
    return _join("Time (s),Voltage (V)", rows)


class CsvImportTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rows = _signal()
        cls.base_t, cls.base_y = signals.read_csv(_baseline_raw(cls.rows))
        cls.base_metrics = signals.metrics(cls.base_t, cls.base_y)

    def assertSameMetrics(self, raw, delta_rms=2e-4, delta_vpp=2e-4, delta_f=2e-2):
        t, y = signals.read_csv(raw)
        m = signals.metrics(t, y)
        self.assertAlmostEqual(m["frequency"], self.base_metrics["frequency"], delta=delta_f)
        self.assertAlmostEqual(m["vpp"], self.base_metrics["vpp"], delta=delta_vpp)
        self.assertAlmostEqual(m["rms"], self.base_metrics["rms"], delta=delta_rms)
        return t, y, m

    # --- Existing behaviour and fixtures ---------------------------------
    def test_existing_fixtures_still_load(self):
        for name in ("normal", "clipping", "offset", "noisy", "RC.lt"):
            t, y = signals.read_csv((EX / f"{name}.csv").read_bytes())
            self.assertEqual(len(t), len(y))
            self.assertGreaterEqual(len(t), 2)
            self.assertEqual(float(t[0]), 0.0)
            self.assertTrue(all(math.isfinite(v) for v in (t[0], t[-1], y[0], y[-1])))
            self.assertTrue((t[1:] > t[:-1]).all())
        # Existing header 'time,voltage' has no explicit units and means seconds/volts.
        raw = (EX / "RC.lt.csv").read_text().splitlines()
        t, _ = signals.read_csv((EX / "RC.lt.csv").read_bytes())
        first_t = float(raw[1].split(",")[0])
        last_t = float(raw[-1].split(",")[0])
        self.assertAlmostEqual(float(t[-1]), last_t - first_t, places=12)

    def test_headerless_time_voltage_defaults_to_seconds_and_volts(self):
        raw = _join(None, self.rows)
        t, y = signals.read_csv(raw)
        self.assertAlmostEqual(float(t[-1]), 0.02, places=9)
        m = signals.metrics(t, y)
        self.assertAlmostEqual(m["frequency"], 1000.0, delta=0.05)
        self.assertAlmostEqual(m["vpp"], 4.0, delta=0.01)
        self.assertAlmostEqual(m["rms"], 1.5, delta=0.01)

    # --- Column order, units and delimiters ------------------------------
    def test_swapped_columns_are_supported(self):
        raw = _join("Voltage (V),Time (s)", self.rows, swap=True)
        self.assertSameMetrics(raw)

    def test_single_letter_v_and_t_headers_default_to_base_units(self):
        raw = _join("V,T", self.rows, swap=True)
        self.assertSameMetrics(raw)

    def test_explicit_time_units_all_scale_to_seconds(self):
        for unit, scale in (("s", 1.0), ("ms", 1e3), ("us", 1e6), ("µs", 1e6), ("μs", 1e6), ("ns", 1e9)):
            with self.subTest(unit=unit):
                raw = _join(f"Time ({unit}),Voltage (V)", self.rows, time_scale=scale)
                self.assertSameMetrics(raw)

    def test_explicit_voltage_units_all_scale_to_volts(self):
        for unit, scale in (("V", 1.0), ("mV", 1e3), ("uV", 1e6), ("µV", 1e6), ("μV", 1e6)):
            with self.subTest(unit=unit):
                raw = _join(f"Time (s),Voltage ({unit})", self.rows, voltage_scale=scale)
                self.assertSameMetrics(raw)

    def test_header_unit_styles(self):
        variants = [
            "time_ms,voltage_mV",
            "Time [ms],Voltage [mV]",
            "time/ms,voltage/mV",
            "Time ms,Voltage mV",
            "T (ms),V (mV)",
            "Zaman (ms),Gerilim (mV)",
        ]
        for header in variants:
            with self.subTest(header=header):
                raw = _join(header, self.rows, time_scale=1e3, voltage_scale=1e3)
                self.assertSameMetrics(raw)

    def test_semicolon_with_decimal_comma_and_swapped_columns(self):
        raw = _join("Voltage (mV);Time (ms)", self.rows, ";", ",", 1e3, 1e3, True)
        self.assertSameMetrics(raw)

    def test_tab_delimiter_quoted_fields_and_greek_mu(self):
        header = '"Voltage (μV)"\t"Time (μs)"'
        raw = _join(header, self.rows, "\t", ".", 1e6, 1e6, True)
        self.assertSameMetrics(raw)

    def test_quoted_decimal_comma_with_comma_delimiter(self):
        header = '"Time (ns)","Voltage (V)"'
        lines = [header]
        for t, y in self.rows:
            tv = f"{t * 1e9:.12e}".replace(".", ",")
            yv = f"{y:.12e}".replace(".", ",")
            lines.append(f'"{tv}","{yv}"')
        raw = ("\n".join(lines) + "\n").encode()
        self.assertSameMetrics(raw)

    def test_utf8_bom_is_accepted(self):
        raw = b"\xef\xbb\xbf" + _join("Time (ms),Voltage (mV)", self.rows, time_scale=1e3, voltage_scale=1e3)
        self.assertSameMetrics(raw)

    def test_utf16_bom_is_accepted(self):
        text = _join("Time (ms),Voltage (mV)", self.rows, time_scale=1e3, voltage_scale=1e3).decode()
        raw = b"\xff\xfe" + text.encode("utf-16-le")
        self.assertSameMetrics(raw)

    def test_cp1252_micro_sign_header(self):
        header = "Time (µs);Voltage (mV)\n".encode("cp1252")
        body = "".join(
            f"{t * 1e6:.12e};{y * 1e3:.12e}\n" for t, y in self.rows
        ).encode("ascii")
        self.assertSameMetrics(header + body)

    def test_unit_row_below_header_applies_once(self):
        raw = _join("Time,Voltage", self.rows, time_scale=1e3, voltage_scale=1e3)
        raw = raw.replace(b"Time,Voltage\n", b"Time,Voltage\n(ms),(mV)\n", 1)
        self.assertSameMetrics(raw)

    def test_header_and_matching_unit_row_do_not_double_scale(self):
        raw = _join("Time [ms],Voltage [mV]", self.rows, time_scale=1e3, voltage_scale=1e3)
        raw = raw.replace(b"Time [ms],Voltage [mV]\n", b"Time [ms],Voltage [mV]\nms,mV\n", 1)
        self.assertSameMetrics(raw)

    def test_index_columns_are_ignored(self):
        variants = [
            ("Index,Time (ms),Voltage (mV)", ","),
            ("Index;Time (ms);Voltage (mV)", ";"),
            ("Sample Index,Time (ms),Voltage (mV)", ","),
            (",Time (ms),Voltage (mV)", ","),
            ("Index\tVoltage (mV)\tTime (ms)", "\t"),
        ]
        for header, delim in variants:
            with self.subTest(header=header):
                lines = [header]
                swap = header.startswith("Index\t")
                for i, (t, y) in enumerate(self.rows):
                    tc = f"{t * 1e3:.12e}"
                    yc = f"{y * 1e3:.12e}"
                    if swap:
                        lines.append(delim.join([str(i), yc, tc]))
                    else:
                        lines.append(delim.join([str(i), tc, yc]))
                raw = ("\n".join(lines) + "\n").encode()
                self.assertSameMetrics(raw, delta_vpp=2e-3, delta_rms=2e-3, delta_f=0.05)

    # --- Metadata, trailing headers, malformed rows ----------------------
    def test_metadata_rows_and_trailing_header_are_not_samples(self):
        preamble = [
            "ScopeSense Demo Scope",
            "Model;SS-1000",
            "Serial Number;SN-0042",
            "Date;2026-12-21",
            "Sample Rate;1.000000e+06",
            "Record Length;{n}",
            "2026;12",
            "Voltage (mV);Time (ms)",
        ]
        lines = [p.format(n=len(self.rows)) for p in preamble]
        for t, y in self.rows:
            lines.append(f"{y * 1e3:.12e};{t * 1e3:.12e}")
        lines.append("Voltage (mV);Time (ms)")  # trailing repeated header
        raw = ("\n".join(lines) + "\n").encode()
        t, y, m = self.assertSameMetrics(raw)
        self.assertAlmostEqual(float(t[-1]), 0.02, places=9)

    def test_missing_and_corrupt_rows_are_skipped(self):
        lines = _baseline_raw().decode().splitlines()
        lines.insert(100, "corrupt,row")
        lines.insert(200, "0.000100,")
        lines.insert(300, "abc,1.50000")
        lines.append("End of capture")
        t, y = signals.read_csv(("\n".join(lines) + "\n").encode())
        m = signals.metrics(t, y)
        self.assertAlmostEqual(m["frequency"], 1000.0, delta=0.05)
        self.assertAlmostEqual(m["vpp"], 4.0, delta=0.02)
        self.assertAlmostEqual(m["rms"], 1.5, delta=0.02)

    # --- Negative cases ---------------------------------------------------
    def test_rejects_bad_input_and_too_few_rows(self):
        with self.assertRaises(ValueError):
            signals.read_csv(b"bad")
        rows = self.rows[:31]
        raw = _join("Time (s),Voltage (V)", rows)
        with self.assertRaisesRegex(ValueError, "32"):
            signals.read_csv(raw)

    def test_accepts_exact_minimum_row_boundary(self):
        rows = _signal(n=32, duration=0.001)
        t, y = signals.read_csv(_join("Time (s),Voltage (V)", rows))
        self.assertEqual(len(t), 32)
        self.assertEqual(len(y), 32)

    def test_rejects_nonfinite_values(self):
        for bad in ("NaN", "nan", "inf", "1e999"):
            with self.subTest(bad=bad):
                lines = _baseline_raw().decode().splitlines()
                tval, _ = lines[10].split(",")
                lines[10] = f"{tval},{bad}"
                with self.assertRaises(ValueError):
                    signals.read_csv(("\n".join(lines) + "\n").encode())

    def test_rejects_nonmonotonic_or_duplicate_time(self):
        for t_value in ("0.000000e+00", "-1.000000e+00"):
            with self.subTest(t_value=t_value):
                lines = _baseline_raw().decode().splitlines()
                _, yval = lines[10].split(",")
                lines[10] = f"{t_value},{yval}"
                with self.assertRaises(ValueError):
                    signals.read_csv(("\n".join(lines) + "\n").encode())

    def test_rejects_too_small_time_span(self):
        lines = ["Time (s),Voltage (V)"]
        for i in range(40):
            lines.append(f"{i * 1e-12:.12e},0.0")
        with self.assertRaises(ValueError):
            signals.read_csv(("\n".join(lines) + "\n").encode())

    def test_voltage_limit_boundary(self):
        def raw_with(value):
            lines = ["Time (s),Voltage (V)"]
            for i in range(40):
                lines.append(f"{i * 1e-4:.9f},{value}")
            return ("\n".join(lines) + "\n").encode()

        signals.read_csv(raw_with("1e7"))
        with self.assertRaises(ValueError):
            signals.read_csv(raw_with("1.0000001e7"))

    def test_sample_limit_boundary(self):
        header = "Time (s),Voltage (V)\n"
        body = "".join(f"{i * 1e-6:.9f},0\n" for i in range(300_000))
        t, y = signals.read_csv((header + body).encode())
        self.assertEqual(len(t), 65536)
        self.assertEqual(len(y), 65536)
        with self.assertRaisesRegex(ValueError, "300,000"):
            signals.read_csv((header + body + "0.3,0\n").encode())

    def test_bounded_processing_for_large_malformed_input(self):
        raw = b"not,a,valid,row\n" * 400_000
        with self.assertRaises(ValueError):
            signals.read_csv(raw)

    def test_rejects_incompatible_or_unknown_units(self):
        cases = [
            "Time (s),Voltage (A)",
            "Time (V),Voltage (V)",
            "Time (Hz),Voltage (V)",
            "Time (s),Temperature (C)",
            "Time (s),Voltage (kV)",
        ]
        for header in cases:
            with self.subTest(header=header):
                raw = header.encode() + b"\n" + _join(None, self.rows)
                with self.assertRaises(ValueError):
                    signals.read_csv(raw)

    def test_rejects_conflicting_header_and_unit_row(self):
        raw = _join("Time (ms),Voltage (mV)", self.rows, time_scale=1e3, voltage_scale=1e3)
        raw = raw.replace(b"Time (ms),Voltage (mV)\n", b"Time (ms),Voltage (mV)\ns,V\n", 1)
        with self.assertRaisesRegex(ValueError, "unit"):
            signals.read_csv(raw)

    def test_rejects_unsupported_unit_row(self):
        raw = b"Time,Voltage\ns,A\n" + _join(None, self.rows)
        with self.assertRaisesRegex(ValueError, "unit"):
            signals.read_csv(raw)

    def test_rejects_ambiguous_multichannel_data(self):
        lines = ["Time (s),CH1 (V),CH2 (V)"]
        for t, y in self.rows:
            lines.append(f"{t:.12e},{y:.12e},{y / 2:.12e}")
        with self.assertRaisesRegex(ValueError, "(?i)multiple|channel"):
            signals.read_csv(("\n".join(lines) + "\n").encode())
        # Headerless three numeric columns are conservatively rejected.
        rows3 = b"0,0,0\n1,1,1\n" * 40
        with self.assertRaises(ValueError):
            signals.read_csv(rows3)
        # Multiple time columns are also ambiguous.
        lines = ["Time (s),Time (ms),Voltage (V)"]
        for t, y in self.rows:
            lines.append(f"{t:.12e},{t * 1e3:.12e},{y:.12e}")
        with self.assertRaises(ValueError):
            signals.read_csv(("\n".join(lines) + "\n").encode())

    def test_rejects_joining_independent_acquisition_blocks(self):
        block = _baseline_raw()
        with self.assertRaisesRegex(ValueError, "(?i)block"):
            signals.read_csv(block + block)
        headerless = _join(None, self.rows)
        with self.assertRaises(ValueError):
            signals.read_csv(headerless + headerless)

    def test_units_are_never_inferred_from_magnitude(self):
        lines = ["Time,Voltage"]
        for i in range(40):
            lines.append(f"{i * 1e-4:.9f},0.001")
        raw = ("\n".join(lines) + "\n").encode()
        t, y = signals.read_csv(raw)
        self.assertAlmostEqual(float(t[-1]), 39 * 1e-4, places=12)
        self.assertAlmostEqual(float(y[-1]), 0.001, places=12)

    def test_equivalent_formats_match_metrics_mathematically(self):
        equivalents = {
            "seconds_volts": _join("Time (s),Voltage (V)", self.rows),
            "milliseconds_millivolts": _join(
                "Voltage (mV);Time (ms)", self.rows, ";", ",", 1e3, 1e3, True
            ),
            "microseconds_microvolts": _join(
                "Time (us)\tVoltage (uV)", self.rows, "\t", ".", 1e6, 1e6
            ),
            "nanoseconds_volts_quoted_comma": _join(
                '"Time (ns)","Voltage (V)"', self.rows, ",", ",", 1e9, 1.0
            ),
            "headerless": _join(None, self.rows),
        }
        expected = {"frequency": 1000.0, "vpp": 4.0, "rms": 1.5}
        results = {}
        for name, raw in equivalents.items():
            with self.subTest(format=name):
                t, y = signals.read_csv(raw)
                m = signals.metrics(t, y)
                results[name] = m
                for key, value in expected.items():
                    delta = 0.05 if key == "frequency" else 0.01
                    self.assertAlmostEqual(m[key], value, delta=delta)
        for key in expected:
            values = [m[key] for m in results.values()]
            self.assertLess(max(values) - min(values), 1e-3)

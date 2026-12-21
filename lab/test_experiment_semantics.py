import json
from pathlib import Path

from django.test import SimpleTestCase

from . import document_context as dc
from . import experiment_semantics as es


def required_evidence_keys():
    return set(dc.EVIDENCE_FIELDS)


class SignalSettingTests(SimpleTestCase):
    def assert_evidence(self, record):
        self.assertTrue(required_evidence_keys().issubset(record.keys()))
        self.assertTrue(record["source_page"] is not None)
        self.assertTrue(record["source_text"])
        self.assertTrue(record["evidence"])
        for item in record["evidence"]:
            self.assertTrue(required_evidence_keys().issubset(item.keys()))
        json.dumps(record)

    def extract_one(self, text, page=1):
        records = es.extract_signal_settings_from_text(text, page=page)
        self.assertEqual(len(records), 1, records)
        return records[0]

    def test_sine_vpp_conversion_and_evidence(self):
        record = self.extract_one("Apply a 1 kHz sinusoidal input of 200 mVpp.", page=3)
        self.assertEqual(record["waveform"], "sine")
        self.assertEqual(record["frequency_hz"], 1000.0)
        self.assertAlmostEqual(record["vpp_v"], 0.2)
        self.assertAlmostEqual(record["peak_voltage_v"], 0.1)
        self.assertAlmostEqual(record["rms_voltage_v"], 0.070710678)
        self.assertFalse(record["requires_instructor_confirmation"])
        self.assertEqual(record["source_page"], 3)
        self.assertEqual(record["source_text"], "Apply a 1 kHz sinusoidal input of 200 mVpp.")
        self.assert_evidence(record)

    def test_rms_without_waveform_does_not_convert(self):
        record = self.extract_one("Set the function generator to 2 Vrms at 500 Hz.")
        self.assertEqual(record["frequency_hz"], 500.0)
        self.assertAlmostEqual(record["rms_voltage_v"], 2.0)
        self.assertIsNone(record["peak_voltage_v"])
        self.assertIsNone(record["vpp_v"])
        self.assertIn(
            "waveform_unknown_no_crest_factor_conversion",
            record["ambiguity_reasons"],
        )
        self.assertTrue(record["requires_instructor_confirmation"])
        self.assert_evidence(record)

    def test_square_and_triangle_conversions(self):
        square = self.extract_one(
            "Set the square wave generator to 10 Vpp at 2 kHz with 25% duty cycle and 1 V DC offset."
        )
        self.assertEqual(square["waveform"], "square")
        self.assertAlmostEqual(square["vpp_v"], 10.0)
        self.assertAlmostEqual(square["peak_voltage_v"], 5.0)
        self.assertAlmostEqual(square["rms_voltage_v"], 5.0)
        self.assertEqual(square["duty_cycle_percent"], 25.0)
        self.assertAlmostEqual(square["dc_offset_v"], 1.0)
        triangle = self.extract_one(
            "Apply a 500 mV peak triangle wave at 100 Hz with 90° phase shift."
        )
        self.assertEqual(triangle["waveform"], "triangle")
        self.assertAlmostEqual(triangle["peak_voltage_v"], 0.5)
        self.assertAlmostEqual(triangle["vpp_v"], 1.0)
        self.assertAlmostEqual(triangle["rms_voltage_v"], 0.288675135)
        self.assertEqual(triangle["phase_deg"], 90.0)

    def test_dual_supply_forms(self):
        record = self.extract_one("Use a dual supply of ±15 V.")
        self.assertEqual(record["positive_supply_v"], 15.0)
        self.assertEqual(record["negative_supply_v"], -15.0)
        self.assertEqual(record["supply_type"], "dual")
        combined = self.extract_one(
            "Dual supply +12V and -12V with 0.5V DC offset and 1kHz 100mVpp sine input."
        )
        self.assertEqual(combined["positive_supply_v"], 12.0)
        self.assertEqual(combined["negative_supply_v"], -12.0)
        self.assertAlmostEqual(combined["dc_offset_v"], 0.5)
        self.assertAlmostEqual(combined["vpp_v"], 0.1)
        self.assertAlmostEqual(combined["rms_voltage_v"], 0.035355339)
        wording = self.extract_one("Use positive and negative 15V power supplies.")
        self.assertEqual(wording["positive_supply_v"], 15.0)
        self.assertEqual(wording["negative_supply_v"], -15.0)

    def test_source_resistance_and_high_impedance_are_separate(self):
        record = self.extract_one(
            "Function generator set to high impedance, source resistance 600 Ω, with a 10 kΩ load."
        )
        self.assertEqual(record["source_resistance_ohm"], 600.0)
        self.assertTrue(record["source_high_impedance"])
        self.assertEqual(record["load_resistance_ohm"], 10000.0)
        normal = self.extract_one("Use a 50 Ω function generator driving a 10k load.")
        self.assertEqual(normal["source_resistance_ohm"], 50.0)
        self.assertFalse(bool(normal.get("source_high_impedance")))
        self.assertEqual(normal["load_resistance_ohm"], 10000.0)
        high_z = self.extract_one("Set generator to high-Z (not 50 ohm).")
        self.assertTrue(high_z["source_high_impedance"])
        self.assertIsNone(high_z["source_resistance_ohm"])

    def test_relative_amplitude_factor_is_stateful(self):
        records = es.extract_signal_settings_from_text(
            "Apply a 1 kHz sinusoidal input of 200 mVpp. "
            "Reduce the input amplitude by a factor of ten."
        )
        self.assertEqual(len(records), 2)
        first, second = records
        self.assertAlmostEqual(first["vpp_v"], 0.2)
        self.assertIsNone(first["relative_change"])
        self.assertAlmostEqual(second["vpp_v"], 0.02)
        self.assertAlmostEqual(second["peak_voltage_v"], 0.01)
        self.assertAlmostEqual(second["rms_voltage_v"], 0.007071068)
        self.assertEqual(second["frequency_hz"], 1000.0)
        self.assertEqual(second["waveform"], "sine")
        self.assertEqual(second["relative_change"]["factor"], 0.1)
        self.assertFalse(second["requires_instructor_confirmation"])
        self.assert_evidence(second)

    def test_relative_amplitude_without_previous_requires_confirmation(self):
        record = self.extract_one("Reduce the input amplitude by a factor of ten.")
        self.assertEqual(record["relative_change"]["factor"], 0.1)
        self.assertIsNone(record["vpp_v"])
        self.assertIn(
            "relative_change_without_previous_amplitude",
            record["ambiguity_reasons"],
        )
        self.assertTrue(record["requires_instructor_confirmation"])

    def test_turkish_signal_and_relative_instructions(self):
        records = es.extract_signal_settings_from_text(
            "Jeneratörü 500 Hz'de 2 Vrms'e ayarlayın. ±15 V çift besleme kullanın."
        )
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["frequency_hz"], 500.0)
        self.assertAlmostEqual(records[0]["rms_voltage_v"], 2.0)
        self.assertEqual(records[1]["positive_supply_v"], 15.0)
        self.assertEqual(records[1]["negative_supply_v"], -15.0)
        tr_sine = self.extract_one("Bir 1 kHz sinüzoidal giriş 200 mVpp uygulayın.")
        self.assertEqual(tr_sine["waveform"], "sine")
        self.assertEqual(tr_sine["frequency_hz"], 1000.0)
        self.assertAlmostEqual(tr_sine["vpp_v"], 0.2)
        tr_factor = self.extract_one("Amplitüdü onda birine düşürün.")
        self.assertEqual(tr_factor["relative_change"]["factor"], 0.1)

    def test_measured_output_is_not_input_setting(self):
        self.assertEqual(
            es.extract_signal_settings_from_text(
                "The measured output is 3.2 Vpp at 1 kHz. Measure the output voltage."
            ),
            [],
        )
        self.assertEqual(
            es.extract_signal_settings_from_text(
                "Low Frequency Cutoff Between 100 Hz and 300 Hz"
            ),
            [],
        )

    def test_explanatory_prose_and_mains_frequency_are_rejected(self):
        self.assertEqual(
            es.extract_signal_settings_from_text(
                "When the input signal either raises the base to approximately 0.7V "
                "or falls below - 0.7V from the quiescent point, then the upper or "
                "lower transistor turns on and begins to conduct."
            ),
            [],
        )
        self.assertEqual(
            es.extract_signal_settings_from_text(
                "This voltage divider supplies the MOSFET gate with a constant dc voltage."
            ),
            [],
        )
        self.assertEqual(
            es.extract_signal_settings_from_text(
                "The 120 V AC at 60 Hz from the wall outlet is stepped up (or down) "
                "with a transformer to provide the AC input to the bridge."
            ),
            [],
        )

    def test_frequency_change_and_multi_page_context(self):
        records = es.extract_signal_settings(
            [
                "Figure 1. RC low-pass filter.\nExperiment 1: Filter response.\n"
                "Apply a 1 kHz sinusoidal input of 200 mVpp.",
                "Change the frequency from 100 Hz to 10 kHz and reduce the input "
                "amplitude by half.",
            ]
        )
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["source_page"], 1)
        self.assertEqual(records[1]["source_page"], 2)
        second = records[1]
        self.assertEqual(second["frequency_hz"], 10000.0)
        self.assertEqual(second["frequency_change"], {"from": 100.0, "to": 10000.0})
        self.assertAlmostEqual(second["vpp_v"], 0.1)
        self.assertAlmostEqual(second["peak_voltage_v"], 0.05)
        self.assert_evidence(second)

    def test_merge_signal_settings_keeps_later_evidence(self):
        first = self.extract_one("Apply a 1 kHz sine input of 200 mVpp.", page=1)
        second = self.extract_one("Change frequency to 2 kHz.", page=2)
        merged = es.merge_signal_settings([first, second])
        self.assertEqual(merged["frequency_hz"], 2000.0)
        self.assertAlmostEqual(merged["vpp_v"], 0.2)
        self.assertEqual(merged["source_page"], 2)
        self.assertGreaterEqual(len(merged["evidence"]), 2)
        json.dumps(merged)

    def test_real_local_pdf_signal_settings_do_not_leak_answers(self):
        root = Path(__file__).resolve().parents[1] / "tmp" / "input"
        pdf = root / "newlab" / "4.pdf"
        if not pdf.exists():
            self.skipTest("optional local handout asset is not present")
        records = es.extract_signal_settings(pdf.read_bytes())
        self.assertTrue(records)
        joined = " ".join(record["source_text"] for record in records)
        self.assertNotIn("amplitude*1.0", joined)
        self.assertTrue(
            all(
                required_evidence_keys().issubset(record.keys())
                for record in records
            )
        )
        n10 = root / "extra" / "N10.pdf"
        if n10.exists():
            n10_records = es.extract_signal_settings(n10.read_bytes())
            self.assertFalse(
                any(record.get("frequency_hz") == 60.0 for record in n10_records)
            )

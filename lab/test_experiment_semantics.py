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


    def test_input_waveform_phrase_does_not_suppress_frequency(self):
        record = self.extract_one(
            "Drive the circuit with a 2.5 kHz sine waveform at 200 mVpp."
        )
        self.assertEqual(record["waveform"], "sine")
        self.assertEqual(record["frequency_hz"], 2500.0)
        self.assertAlmostEqual(record["vpp_v"], 0.2)
        self.assertAlmostEqual(record["rms_voltage_v"], 0.070710678)
        self.assert_evidence(record)


class InstructionScopeSemanticsTests(SimpleTestCase):
    BASE_VALUES = {"R1": "10k", "C1": "100n", "C2": "10n", "R2": "2k"}
    BASE_CONDITIONS = {
        "waveform": "sine",
        "frequency_hz": 1000.0,
        "vpp_v": 0.2,
        "load_resistance_ohm": 1000.0,
    }

    def variants(self, text):
        return es.extract_variants_from_text(
            text,
            base_values=dict(self.BASE_VALUES),
            base_conditions=dict(self.BASE_CONDITIONS),
        )

    def test_prohibition_and_negation_scope_never_auto_apply(self):
        from . import instruction_scope as scope

        prohibited = scope.analyze_instruction_scope("Do not replace R1 with 47 kΩ.")
        self.assertFalse(prohibited["auto_applicable"])
        self.assertEqual(prohibited["scope_kind"], "prohibition")
        self.assertIn("R1", prohibited["preserved_targets"])
        self.assertEqual(self.variants("Do not replace R1 with 47 kΩ.")["variants"], [])
        self.assertEqual(self.variants("Do not short C1.")["variants"], [])
        self.assertEqual(self.variants("R1'i değiştirmeyin.")["variants"], [])
        self.assertEqual(self.variants("C1'i kısa devre etmeyin.")["variants"], [])
        self.assertEqual(
            es.extract_signal_settings_from_text(
                "Do not set the function generator to a 1 kHz sine wave at 2 Vpp."
            ),
            [],
        )

    def test_negation_scope_is_local_in_compound_instruction(self):
        result = self.variants("Do not change R1, but replace R2 with 10k.")
        self.assertEqual(len(result["variants"]), 1)
        variant = result["variants"][0]
        self.assertEqual(variant["status"], "explicit")
        self.assertTrue(variant["auto_applicable"])
        self.assertEqual(variant["component_overrides"], {"R2": "10k"})
        self.assertNotIn("R1", variant["component_overrides"])
        self.assertIn("R1", variant["preserved_component_constraints"])
        self.assertEqual(variant["preserved_components"]["R1"], "10k")

        turkish = self.variants("R1'i değiştirmeden R2'yi 10k yapınız.")
        self.assertEqual(len(turkish["variants"]), 1)
        tvariant = turkish["variants"][0]
        self.assertEqual(tvariant["component_overrides"], {"R2": "10k"})
        self.assertIn("R1", tvariant["preserved_component_constraints"])
        self.assertEqual(tvariant["preserved_components"]["R1"], "10k")
        self.assertTrue(tvariant["auto_applicable"])

    def test_conditional_instructions_are_branches_not_auto_apply(self):
        from . import instruction_scope as scope

        conditional = scope.analyze_instruction_scope(
            "If the output clips, replace R1 with 33 kΩ."
        )
        self.assertFalse(conditional["auto_applicable"])
        self.assertEqual(conditional["scope_kind"], "conditional")
        self.assertEqual(conditional["conditions"][0]["polarity"], "if")
        self.assertTrue(conditional["requires_instructor_confirmation"])
        result = self.variants("If the output clips, replace R1 with 33 kΩ.")
        self.assertEqual(len(result["variants"]), 1)
        variant = result["variants"][0]
        self.assertEqual(variant["status"], "conditional")
        self.assertFalse(variant["auto_applicable"])
        self.assertFalse(variant["applies_to_simulation"])
        self.assertTrue(variant["conditional"])
        self.assertIn("output clips", variant["condition_text"])
        self.assertEqual(variant["condition_polarity"], "if")
        self.assertTrue(variant["requires_instructor_confirmation"])
        self.assertEqual(variant["component_overrides"], {"R1": "33k"})
        self.assertEqual(variant["confidence"], 0.55)
        self.assertEqual(variant["confidence"], variant["evidence"][0]["confidence"])

        unless = self.variants("Unless the output clips, replace R1 with 33 kΩ.")[
            "variants"
        ][0]
        self.assertEqual(unless["status"], "conditional")
        self.assertEqual(unless["condition_polarity"], "unless")
        self.assertFalse(unless["auto_applicable"])

        turkish = self.variants("Eğer çıkış kırpılırsa R1'i 33k yapın.")["variants"][0]
        self.assertEqual(turkish["status"], "conditional")
        self.assertFalse(turkish["auto_applicable"])
        self.assertEqual(turkish["component_overrides"], {"R1": "33k"})
        self.assertIn("çıkış", turkish["condition_text"])
        self.assertEqual(
            es.extract_signal_settings_from_text(
                "If the output clips, set the function generator to a 4 Vpp sine wave."
            ),
            [],
        )

    def test_scope_categories_english_and_turkish(self):
        from . import instruction_scope as scope

        cases = [
            ("Warning: Do not exceed 15 V.", "warning"),
            ("Warning: Do not exceed 15 V.", "warning"),
            ("Uyarı: 15 V değerini aşmayın.", "warning"),
            ("Do not exceed 10 V.", "restriction"),
            ("En fazla 10 V kullanın.", "restriction"),
            ("You may replace R1 with 10k.", "optional"),
            ("R1 isteğe bağlı olarak değiştirilebilir.", "optional"),
            ("For example, replace R1 with 47k.", "hypothetical"),
            ("Örneğin R1'i 47k yapın.", "hypothetical"),
            ("In the previous run, we measured 3.2 V at 1 kHz.", "historical"),
            ("Önceki deneyde 3.2 V ölçtük.", "historical"),
            ("It is recommended to replace R1 with 10k.", "recommendation"),
            ("R1'in değiştirilmesi önerilir.", "recommendation"),
            ("Alternatively, replace R1 with 22k.", "alternative"),
            ("Alternatif olarak R1'i 22k yapın.", "alternative"),
            ("Choose a suitable value for R1.", "student_selected"),
            ("R1 değerini siz belirleyin.", "student_selected"),
            ("Replace all resistors with 10k except R1.", "exception"),
            ("R1 hariç tüm dirençleri 10k yapın.", "exception"),
            ("The measured gain is 5.", "measured_observation"),
            ("The expected gain is 5.", "expected_reference"),
            ("Compare the measured and calculated voltage gain.", "comparison"),
            ("Ölçülen ve hesaplanan gerilim kazancını karşılaştırın.", "comparison"),
            ("Design an amplifier with a voltage gain of at least 50.", "design"),
            ("Gerilim kazancı en az 50 olan bir yükselteç tasarlayın.", "design"),
            ("Discuss the loading effect.", "discussion"),
            ("Yükleme etkisini tartışın.", "discussion"),
        ]
        for text, expected_kind in cases:
            with self.subTest(text=text):
                result = scope.analyze_instruction_scope(text)
                self.assertEqual(result["scope_kind"], expected_kind)
                self.assertFalse(result["auto_applicable"])
                self.assertEqual(
                    result["confidence"],
                    result["evidence"][0]["confidence"],
                )

    def test_must_vs_may_and_negated_alternative_value(self):
        must = self.variants("You must replace R1 with 10k.")["variants"][0]
        self.assertEqual(must["status"], "explicit")
        self.assertTrue(must["auto_applicable"])
        self.assertEqual(must["component_overrides"], {"R1": "10k"})
        self.assertEqual(self.variants("You may replace R1 with 10k.")["variants"], [])
        preferred = self.variants("Replace R1 with 10k, not 22k.")["variants"][0]
        self.assertEqual(preferred["component_overrides"], {"R1": "10k"})
        self.assertTrue(preferred["auto_applicable"])
        self.assertEqual(preferred["conflicts"], {})
        instead = self.variants("Use R1 = 10k instead of 22k.")["variants"][0]
        self.assertEqual(instead["component_overrides"], {"R1": "10k"})
        self.assertTrue(instead["auto_applicable"])
        self.assertEqual(
            es.extract_variants_from_text(
                "Replace R1 with 4.7k or 10k.",
                base_values=dict(self.BASE_VALUES),
                base_conditions=dict(self.BASE_CONDITIONS),
            )["variants"][0]["status"],
            "alternative",
        )
        self.assertFalse(
            es.extract_variants_from_text(
                "Replace R1 with 4.7k or 10k.",
                base_values=dict(self.BASE_VALUES),
                base_conditions=dict(self.BASE_CONDITIONS),
            )["variants"][0]["auto_applicable"]
        )

    def test_confidence_consistency_and_separate_components(self):
        explicit = es.extract_signal_settings_from_text(
            "Set the function generator to a 1 kHz sine wave at 2 Vpp."
        )[0]
        self.assertEqual(explicit["confidence"], explicit["evidence"][0]["confidence"])
        self.assertEqual(explicit["confidence"], 0.9)
        profile = explicit["confidence_profile"]
        self.assertEqual(profile["overall"], explicit["confidence"])
        self.assertEqual(profile["explicit"], 0.95)
        self.assertEqual(profile["derived"], 0.9)
        self.assertIsNone(profile["ambiguous"])
        self.assertIsNone(profile["conflicting"])

        unknown = es.extract_signal_settings_from_text(
            "Set the function generator to 2 Vrms at 500 Hz."
        )[0]
        self.assertTrue(unknown["requires_instructor_confirmation"])
        self.assertEqual(unknown["confidence"], unknown["evidence"][0]["confidence"])
        self.assertLess(unknown["confidence"], 0.95)
        self.assertIsNotNone(unknown["confidence_profile"]["ambiguous"])
        self.assertNotEqual(
            unknown["confidence_profile"]["explicit"],
            unknown["confidence_profile"]["ambiguous"],
        )

        conflict = self.variants(
            "Replace R1 with 4.7k and replace R1 with 10k."
        )["variants"][0]
        self.assertEqual(conflict["confidence"], conflict["evidence"][0]["confidence"])
        self.assertEqual(conflict["confidence_profile"]["conflicting"], 0.42)
        self.assertEqual(conflict["confidence_profile"]["overall"], 0.42)
        suggestion = self.variants("Replace R1 with a suitable resistor.")[
            "variants"
        ][0]
        self.assertEqual(
            suggestion["confidence"], suggestion["evidence"][0]["confidence"]
        )
        self.assertEqual(suggestion["confidence_profile"]["overall"], 0.6)



class ExperimentVariantTests(SimpleTestCase):
    BASE_VALUES = {"R1": "10k", "C1": "100n", "Cbyp": "10u", "Rload": "1k"}
    BASE_CONDITIONS = {
        "waveform": "sine",
        "frequency_hz": 1000.0,
        "vpp_v": 0.2,
        "load_resistance_ohm": 1000.0,
    }

    def assert_evidence(self, item):
        self.assertTrue(required_evidence_keys().issubset(item.keys()))
        self.assertTrue(item["source_page"] is not None)
        self.assertTrue(item["source_text"])
        self.assertEqual(len(item["evidence"]), 1)
        for evidence in item["evidence"]:
            self.assertTrue(required_evidence_keys().issubset(evidence.keys()))
        json.dumps(item)

    def variants_for(self, text, **overrides):
        kwargs = {
            "base_values": dict(self.BASE_VALUES),
            "base_conditions": dict(self.BASE_CONDITIONS),
        }
        kwargs.update(overrides)
        return es.extract_variants_from_text(text, **kwargs)

    def test_explicit_component_replacement_is_scoped_and_evidenced(self):
        result = self.variants_for("Replace R1 with 4.7k.")
        self.assertEqual(len(result["base_circuits"]), 1)
        self.assertEqual(len(result["variants"]), 1)
        base = result["base_circuit"]
        self.assertEqual(base["base_values"], self.BASE_VALUES)
        self.assertEqual(base["base_conditions"]["frequency_hz"], 1000.0)
        variant = result["variants"][0]
        self.assertEqual(variant["status"], "explicit")
        self.assertTrue(variant["auto_applicable"])
        self.assertTrue(variant["applies_to_simulation"])
        self.assertEqual(variant["base_circuit"], "base-circuit")
        self.assertEqual(variant["base_figure_ref"], "Figure 1")
        self.assertEqual(variant["component_overrides"], {"R1": "4.7k"})
        self.assertEqual(variant["component_removals"], [])
        self.assertEqual(variant["conflicts"], {})
        self.assertFalse(variant["requires_instructor_confirmation"])
        self.assertEqual(
            variant["preserved_components"], {"C1": "100n", "Cbyp": "10u", "Rload": "1k"}
        )
        self.assertEqual(variant["preserved_conditions"]["frequency_hz"], 1000.0)
        self.assertEqual(variant["preserved_conditions"]["vpp_v"], 0.2)
        action = variant["actions"][0]
        self.assertEqual(action["type"], "set_component_value")
        self.assertEqual(action["component"], "R1")
        self.assertEqual(action["from"], "10k")
        self.assertEqual(action["to"], "4.7k")
        self.assert_evidence(variant)
        json.dumps(result)

    def test_variants_do_not_duplicate_base_circuits(self):
        pages = [
            "Experiment 1: RC filter\nFigure 1. RC low-pass filter.\n"
            "Component values for Figure 1\nComponent Value\nR1 10kΩ\nC1 100nF\n"
            "Rload 1kΩ\nApply a 1 kHz sinusoidal input of 200 mVpp.\n",
            "Replace R1 with 4.7k.\nChange frequency from 100 Hz to 10 kHz.\n",
        ]
        result = es.extract_experiment_variants(pages)
        self.assertEqual(len(result["base_circuits"]), 1)
        self.assertEqual(len(result["variants"]), 2)
        base_key = result["base_circuits"][0]["key"]
        self.assertTrue(all(item["base_circuit"] == base_key for item in result["variants"]))
        self.assertEqual(len(result["variants_by_base"][base_key]), 2)
        self.assertEqual(result["base_circuit"]["base_values"]["R1"], "10k")
        self.assertNotIn("experiment_variant", [c["key"] for c in result["base_circuits"]])
        json.dumps(result)

    def test_remove_bypass_short_circuit_and_disconnect_load(self):
        removed = self.variants_for("Remove the bypass capacitor.")["variants"][0]
        self.assertEqual(removed["component_removals"], ["Cbyp"])
        self.assertFalse(removed["auto_applicable"])
        self.assertFalse(removed["applies_to_simulation"])
        self.assertEqual(removed["actions"][0]["type"], "remove_component")
        self.assertEqual(removed["actions"][0]["component"], "Cbyp")
        self.assertEqual(removed["preserved_components"]["R1"], "10k")
        self.assertNotIn("Cbyp", removed["preserved_components"])
        shorted = self.variants_for(
            "Short circuit R3.", base_values={"R3": "1k", "R1": "10k"}
        )["variants"][0]
        self.assertEqual(shorted["component_overrides"], {"R3": "0"})
        self.assertTrue(shorted["auto_applicable"])
        self.assertEqual(shorted["actions"][0]["type"], "short_component")
        self.assertEqual(shorted["actions"][0]["previous_value"], "1k")
        disconnected = self.variants_for("Disconnect the load.")["variants"][0]
        self.assertEqual(disconnected["component_removals"], ["Rload"])
        self.assertFalse(disconnected["auto_applicable"])
        self.assertEqual(disconnected["actions"][0]["type"], "disconnect_load")
        self.assertEqual(disconnected["actions"][0]["component"], "Rload")

    def test_frequency_and_load_changes_preserve_other_conditions(self):
        freq = self.variants_for("Change frequency to 2 kHz.")["variants"][0]
        self.assertTrue(freq["auto_applicable"])
        self.assertEqual(
            freq["condition_changes"]["frequency_hz"],
            {"from": 1000.0, "to": 2000.0, "value": 2000.0},
        )
        self.assertEqual(freq["preserved_conditions"]["waveform"], "sine")
        self.assertEqual(freq["preserved_conditions"]["load_resistance_ohm"], 1000.0)
        self.assertNotIn("frequency_hz", freq["preserved_conditions"])
        self.assertEqual(freq["preserved_components"], self.BASE_VALUES)
        indexed = self.variants_for("Change frequency from 100 Hz to 10 kHz.")[
            "variants"
        ][0]
        self.assertEqual(indexed["condition_changes"]["frequency_hz"]["from"], 100.0)
        self.assertEqual(indexed["condition_changes"]["frequency_hz"]["to"], 10000.0)
        load = self.variants_for("Repeat the measurements with a 10k load.")[
            "variants"
        ][0]
        self.assertTrue(load["auto_applicable"])
        self.assertEqual(load["component_overrides"], {"Rload": "10k"})
        self.assertEqual(load["condition_changes"]["load_resistance_ohm"]["from"], 1000.0)
        self.assertEqual(load["condition_changes"]["load_resistance_ohm"]["to"], 10000.0)
        self.assertEqual(load["condition_changes"]["load_resistance_ohm"]["canonical"], "10k")
        self.assertEqual(load["preserved_conditions"]["frequency_hz"], 1000.0)
        self.assertEqual(load["preserved_conditions"]["vpp_v"], 0.2)

    def test_without_changing_constraint_is_recorded(self):
        variant = self.variants_for("Change frequency to 2 kHz without changing R1.")[
            "variants"
        ][0]
        self.assertEqual(variant["conflicts"], {})
        self.assertEqual(variant["preserved_component_constraints"], ["R1"])
        self.assertEqual(variant["preserved_components"]["R1"], "10k")
        self.assertNotIn("R1", variant["component_overrides"])
        conflicting_constraint = self.variants_for(
            "Replace R1 with 4.7k without changing R1."
        )["variants"][0]
        self.assertFalse(conflicting_constraint["auto_applicable"])
        self.assertTrue(conflicting_constraint["requires_instructor_confirmation"])
        self.assertIn("preserved_R1", conflicting_constraint["conflicts"])

    def test_frequency_sweep_and_increase_until_clipping(self):
        sweep = self.variants_for(
            "Sweep the input frequency at 100 Hz, 1 kHz and 10 kHz."
        )["variants"][0]
        self.assertTrue(sweep["auto_applicable"])
        self.assertEqual(sweep["conditions"]["frequency_sweep_hz"], [100.0, 1000.0, 10000.0])
        self.assertEqual(sweep["condition_changes"]["frequency_hz"]["sweep"], [100.0, 1000.0, 10000.0])
        self.assertEqual(sweep["preserved_conditions"]["vpp_v"], 0.2)
        clipping = self.variants_for("Increase Vin until clipping occurs.")[
            "variants"
        ][0]
        self.assertFalse(clipping["auto_applicable"])
        self.assertFalse(clipping["applies_to_simulation"])
        self.assertEqual(
            clipping["condition_changes"]["input_amplitude"],
            {"direction": "increase", "stop_condition": "clipping"},
        )
        self.assertEqual(clipping["conditions"]["input_sweep"], "increase_until_clipping")
        self.assertEqual(clipping["actions"][0]["type"], "increase_until")
        self.assertEqual(clipping["preserved_conditions"]["frequency_hz"], 1000.0)

    def test_relative_amplitude_variant_uses_base_conditions(self):
        variant = self.variants_for("Reduce the input amplitude by half.")["variants"][0]
        self.assertEqual(variant["status"], "explicit")
        self.assertTrue(variant["auto_applicable"])
        self.assertEqual(variant["conditions"]["input_amplitude_factor"], 0.5)
        self.assertAlmostEqual(variant["conditions"]["vpp_v"], 0.1)
        resolved = variant["condition_changes"]["input_amplitude"]["resolved_fields"]
        self.assertAlmostEqual(resolved["vpp_v"]["from"], 0.2)
        self.assertAlmostEqual(resolved["vpp_v"]["to"], 0.1)
        self.assertEqual(variant["preserved_conditions"]["frequency_hz"], 1000.0)
        without_base = es.extract_variants_from_text(
            "Reduce the input amplitude by half.",
            base_values=dict(self.BASE_VALUES),
            base_conditions={"frequency_hz": 1000.0},
        )["variants"][0]
        self.assertEqual(without_base["status"], "suggestion")
        self.assertFalse(without_base["auto_applicable"])
        self.assertTrue(without_base["requires_instructor_confirmation"])
        self.assertEqual(
            without_base["ambiguity_reason"],
            "relative_amplitude_requires_base_setting",
        )
        self.assertEqual(
            without_base["condition_changes"]["input_amplitude"]["factor"], 0.5
        )

    def test_turkish_component_and_frequency_instruction(self):
        variant = self.variants_for(
            "R1'i 4.7k ile değiştirin ve frekansı 100 Hz'den 10 kHz'e değiştirin."
        )["variants"][0]
        self.assertEqual(variant["component_overrides"], {"R1": "4.7k"})
        self.assertEqual(variant["condition_changes"]["frequency_hz"]["from"], 100.0)
        self.assertEqual(variant["condition_changes"]["frequency_hz"]["to"], 10000.0)
        self.assertTrue(variant["auto_applicable"])
        self.assertFalse(
            any(
                action.get("type") == "set_component_value"
                and action.get("component") != "R1"
                for action in variant["actions"]
            )
        )
        self.assert_evidence(variant)

    def test_conflicting_replacement_and_unspecified_value_are_not_applied(self):
        conflict = self.variants_for(
            "Replace R1 with 4.7k and replace R1 with 10k."
        )["variants"][0]
        self.assertEqual(conflict["status"], "ambiguous")
        self.assertFalse(conflict["auto_applicable"])
        self.assertFalse(conflict["applies_to_simulation"])
        self.assertTrue(conflict["requires_instructor_confirmation"])
        self.assertEqual(conflict["conflicts"], {"R1": ["4.7k", "10k"]})
        self.assertEqual(conflict["component_overrides"], {})
        self.assertEqual(conflict["actions"][0]["type"], "conflicting_component_values")
        self.assertIn("conflicting_actions:R1", conflict["ambiguity_reason"])
        self.assertTrue(conflict["evidence"][0]["requires_instructor_confirmation"])
        self.assertEqual(conflict["evidence"][0]["confidence"], 0.42)
        unspecified = self.variants_for("Replace R1 with a suitable resistor.")[
            "variants"
        ][0]
        self.assertEqual(unspecified["status"], "suggestion")
        self.assertFalse(unspecified["auto_applicable"])
        self.assertTrue(unspecified["requires_instructor_confirmation"])
        self.assertEqual(unspecified["ambiguity_reason"], "replacement_value_not_explicit")
        self.assertEqual(unspecified["component_overrides"], {})
        self.assertEqual(
            unspecified["actions"][0]["type"], "replace_component_unspecified"
        )
        self.assertEqual(unspecified["actions"][0]["component"], "R1")
        self.assertEqual(unspecified["confidence"], 0.6)
        self.assert_evidence(unspecified)

    def test_active_circuit_anchor_keeps_sequential_experiments_apart(self):
        pages = [
            "Experiment 1: CS amplifier\nFigure 1. Common-source amplifier.\n"
            "Component values for Figure 1\nComponent Value\nR1 10kΩ\nC1 100nF\n"
            "Apply a 1 kHz sinusoidal input of 200 mVpp.\n",
            "Experiment 2: CD amplifier\nFigure 2. Common-drain amplifier.\n"
            "Component values for Figure 2\nComponent Value\nR1 22kΩ\nC1 220nF\n"
            "Apply a 1 kHz sinusoidal input of 200 mVpp.\n",
            "Construct the CS amplifier shown in Figure 1.\nReplace R1 with 4.7k.\n"
            "Construct the CD amplifier shown in Figure 2.\nReplace R1 with 47k.\n",
        ]
        result = es.extract_experiment_variants(pages)
        bases = {base["figure_ref"]: base for base in result["base_circuits"]}
        self.assertEqual(bases["Figure 1"]["base_values"]["R1"], "10k")
        self.assertEqual(bases["Figure 2"]["base_values"]["R1"], "22k")
        self.assertEqual(bases["Figure 1"]["base_conditions"]["frequency_hz"], 1000.0)
        self.assertEqual(bases["Figure 2"]["base_conditions"]["frequency_hz"], 1000.0)
        variants = result["variants"]
        self.assertEqual(len(variants), 2)
        self.assertEqual(variants[0]["base_figure_ref"], "Figure 1")
        self.assertEqual(variants[0]["component_overrides"], {"R1": "4.7k"})
        self.assertEqual(variants[0]["preserved_components"]["C1"], "100n")
        self.assertEqual(variants[1]["base_figure_ref"], "Figure 2")
        self.assertEqual(variants[1]["component_overrides"], {"R1": "47k"})
        self.assertEqual(variants[1]["preserved_components"]["C1"], "220n")
        self.assertTrue(all(item["auto_applicable"] for item in variants))
        self.assertTrue(all(item["source_page"] == 3 for item in variants))
        json.dumps(result)

    def test_multi_figure_reference_targets_or_abstains(self):
        pages = [
            "Experiment 1: A\nFigure 1. First circuit.\nComponent values for Figure 1\n"
            "Component Value\nR1 10kΩ\n",
            "Experiment 2: B\nFigure 2. Second circuit.\nComponent values for Figure 2\n"
            "Component Value\nR1 22kΩ\n",
            "Compared to Figure 1, replace R1 with 4.7k in Figure 2.\n",
        ]
        targeted = es.extract_experiment_variants(pages)
        self.assertEqual(len(targeted["variants"]), 1)
        variant = targeted["variants"][0]
        self.assertEqual(variant["base_figure_ref"], "Figure 2")
        self.assertEqual(variant["component_overrides"], {"R1": "4.7k"})
        self.assertTrue(variant["auto_applicable"])
        ambiguous_pages = pages[:2] + [
            "Replace R1 with 4.7k on both Figure 1 and Figure 2.\n"
        ]
        ambiguous = es.extract_experiment_variants(ambiguous_pages)
        self.assertEqual(len(ambiguous["variants"]), 1)
        item = ambiguous["variants"][0]
        self.assertEqual(item["status"], "ambiguous")
        self.assertFalse(item["auto_applicable"])
        self.assertTrue(item["requires_instructor_confirmation"])
        self.assertIsNone(item["base_figure_ref"])
        self.assertIn("ambiguous_variant_figure_reference", item["ambiguity_reason"])
        self.assertEqual(item["evidence"][0]["confidence"], 0.42)

    def test_missing_base_circuit_abstains(self):
        result = es.extract_variants_from_text("Replace R1 with 4.7k.", base_circuit=None)
        self.assertEqual(result["base_circuits"], [])
        self.assertIsNone(result["base_circuit"])
        self.assertEqual(len(result["variants"]), 1)
        variant = result["variants"][0]
        self.assertEqual(variant["status"], "suggestion")
        self.assertFalse(variant["auto_applicable"])
        self.assertTrue(variant["requires_instructor_confirmation"])
        self.assertEqual(variant["ambiguity_reason"], "no_base_circuit")
        self.assertIsNone(variant["base_circuit"])

    def test_real_local_pdf_variants_abstain_on_ambiguous_load_bank(self):
        pdf = (
            Path(__file__).resolve().parents[1]
            / "tmp"
            / "input"
            / "extra"
            / "N05.pdf"
        )
        if not pdf.exists():
            self.skipTest("optional local handout asset is not present")
        result = es.extract_experiment_variants(pdf.read_bytes())
        self.assertEqual(len(result["base_circuits"]), 2)
        variants = result["variants"]
        self.assertEqual(len(variants), 4)
        suggestions = [item for item in variants if item["status"] == "suggestion"]
        self.assertEqual(len(suggestions), 2)
        self.assertTrue(all(not item["auto_applicable"] for item in suggestions))
        self.assertTrue(
            all(item["ambiguity_reason"] == "replacement_value_not_explicit" for item in suggestions)
        )
        self.assertEqual(
            {item["base_figure_ref"] for item in suggestions}, {"Figure 1", "Figure 2"}
        )
        explicit = [item for item in variants if item["status"] == "explicit"]
        self.assertEqual(
            {(item["base_figure_ref"], item["condition_changes"]["load_resistance_ohm"]["to"]) for item in explicit},
            {("Figure 1", 5600.0), ("Figure 2", 220.0)},
        )
        self.assertTrue(all(isinstance(item["auto_applicable"], bool) for item in variants))
        for item in variants:
            self.assert_evidence(item)
        json.dumps(result)

    def test_real_local_pdf_newlab_4_has_no_invented_variants(self):
        pdf = (
            Path(__file__).resolve().parents[1]
            / "tmp"
            / "input"
            / "newlab"
            / "4.pdf"
        )
        if not pdf.exists():
            self.skipTest("optional local handout asset is not present")
        result = es.extract_experiment_variants(pdf.read_bytes())
        self.assertTrue(result["base_circuits"])
        self.assertEqual(result["variants"], [])
        json.dumps(result)

    def test_ambiguous_variant_without_base_keeps_confidence_sync(self):
        result = es.extract_experiment_variants(["Replace R1 with 10k."])
        self.assertTrue(result["variants"])
        for variant in result["variants"]:
            self.assertEqual(variant["confidence"], variant["evidence"][0]["confidence"])
            self.assertEqual(
                variant["confidence_profile"]["overall"], variant["confidence"]
            )
            self.assertFalse(variant["auto_applicable"])
            self.assertTrue(variant["requires_instructor_confirmation"])
        json.dumps(result)

    def test_hyphenated_frequency_and_voltage_units(self):
        record = es.extract_signal_settings_from_text(
            "Apply a 1-kHz 10-mVpp sinusoid and find the small-signal gain."
        )[0]
        self.assertEqual(record["waveform"], "sine")
        self.assertEqual(record["frequency_hz"], 1000.0)
        self.assertAlmostEqual(record["vpp_v"], 0.01)
        self.assertAlmostEqual(record["peak_voltage_v"], 0.005)
        self.assertAlmostEqual(record["rms_voltage_v"], 0.003535534, places=6)
        self.assertEqual(record["confidence"], record["evidence"][0]["confidence"])
        self.assertEqual(
            record["confidence_profile"]["overall"], record["confidence"]
        )

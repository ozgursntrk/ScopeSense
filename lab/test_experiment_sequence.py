import json

from django.test import SimpleTestCase

from . import document_context as dc
from . import experiment_sequence as seq


def required_evidence_keys():
    return set(dc.EVIDENCE_FIELDS)


def walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from walk_keys(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from walk_keys(item)


class ElectricalModificationSemanticsTests(SimpleTestCase):
    BASE_NAMES = ["R1", "R2", "C1", "C2", "D1", "Q1", "Cbyp", "Rload"]

    def classify(self, text, **kwargs):
        return seq.classify_electrical_modification(
            text, component_names=self.BASE_NAMES, **kwargs
        )

    def single(self, text, **kwargs):
        actions = self.classify(text, **kwargs)
        self.assertEqual(len(actions), 1, actions)
        return actions[0]

    def assert_action_evidence(self, action):
        self.assertTrue(required_evidence_keys().issubset(action.keys()))
        self.assertTrue(action["evidence"])
        for item in action["evidence"]:
            self.assertTrue(required_evidence_keys().issubset(item.keys()))
        self.assertEqual(action["confidence"], action["evidence"][0]["confidence"])
        self.assertEqual(
            action["confidence_profile"]["overall"], action["confidence"]
        )
        json.dumps(action)

    def test_thirteen_physical_and_electrical_actions_are_distinct(self):
        cases = [
            ("Remove C2.", "remove_component", True),
            ("Disconnect R1 from the input.", "disconnect", True),
            ("Short C1.", "short_component", True),
            ("Bypass C1.", "bypass_capacitor", True),
            ("Replace R1 with 4.7k.", "replace_component", True),
            ("Place R2 in parallel with R1.", "parallel_component", True),
            ("Insert R2 in series with R1.", "series_component", True),
            ("Reverse the polarity of D1.", "reverse_diode_polarity", True),
            ("Swap Q1 from NPN to PNP.", "swap_transistor_type", True),
            ("Change source frequency to 2 kHz.", "change_source_frequency", False),
            ("Change the DC bias to 2 V.", "change_dc_bias", False),
            ("Apply a 1kΩ load to the output.", "apply_load", True),
            ("Remove the load.", "remove_load", True),
        ]
        self.assertEqual(len(seq.ELECTRICAL_MODIFICATION_TYPES), 13)
        seen = set()
        for text, expected_type, expected_physical in cases:
            with self.subTest(text=text):
                action = self.single(text)
                self.assertEqual(action["action_type"], expected_type)
                self.assertEqual(action["physical"], expected_physical)
                self.assertTrue(action["resolved"])
                self.assertTrue(action["auto_applicable"])
                self.assert_action_evidence(action)
                seen.add(action["action_type"])
        self.assertEqual(seen, set(seq.ELECTRICAL_MODIFICATION_TYPES))

        parallel = self.single("Place R2 in parallel with R1.")
        self.assertEqual(parallel["component"], "R2")
        self.assertEqual(parallel["with_component"], "R1")
        self.assertEqual(parallel["topology_effect"], "parallel")
        series = self.single("Insert a 2.2k resistor in series with R1.")
        self.assertEqual(series["action_type"], "series_component")
        self.assertEqual(series["with_component"], "R1")
        self.assertEqual(series["value"], "2.2k")
        diode = self.single("Reverse D1.")
        self.assertEqual(diode["component"], "D1")
        self.assertEqual(diode["polarity"], "reversed")
        self.assertEqual(diode["component_type"], "diode")
        swap = self.single("Replace Q1 with a PNP transistor.")
        self.assertEqual(swap["action_type"], "swap_transistor_type")
        self.assertEqual(swap["to_type"], "PNP")
        freq = self.single("Change source frequency to 2 kHz.")
        self.assertEqual(freq["parameter"], "frequency_hz")
        self.assertEqual(freq["to"], 2000.0)
        bias = self.single("Change Vcc to 15 V.")
        self.assertEqual(bias["action_type"], "change_dc_bias")
        self.assertEqual(bias["parameter"], "positive_supply_v")
        self.assertEqual(bias["value"], 15.0)
        load = self.single("Apply a 1kΩ load to the output.")
        self.assertEqual(load["load_resistance_ohm"], 1000.0)
        self.assertEqual(load["value"], "1k")
        self.assertEqual(load["load_node"], "output")
        disconnected_load = self.single("Disconnect the load.")
        self.assertEqual(disconnected_load["action_type"], "remove_load")
        self.assertEqual(disconnected_load["verb"], "disconnect")
        self.assertEqual(disconnected_load["legacy_action"], "disconnect_load")
        self.assertEqual(disconnected_load["load_state"], "disconnected")

    def test_short_capacitor_is_not_zero_capacitance_value(self):
        shorted = self.single("Short C1.")
        self.assertEqual(shorted["action_type"], "short_component")
        self.assertTrue(shorted["physical"])
        self.assertTrue(shorted["short_circuit"])
        self.assertIsNone(shorted["value"])
        self.assertFalse(shorted["equivalent_value_is_numeric"])
        self.assertEqual(shorted["topology_effect"], "short")
        wire = self.single("Replace C1 with a wire.")
        self.assertEqual(wire["action_type"], "short_component")
        self.assertIsNone(wire["value"])
        numeric_zero = self.single("Set C1 to 0F.")
        self.assertEqual(numeric_zero["action_type"], "set_component_value")
        self.assertFalse(numeric_zero["physical"])
        self.assertEqual(numeric_zero["value"], "0")
        self.assertFalse(numeric_zero["short_circuit"])
        self.assertEqual(numeric_zero["component_type"], "capacitor")
        self.assertNotEqual(shorted["action_type"], numeric_zero["action_type"])
        bypassed = self.single("Bypass C1.")
        self.assertEqual(bypassed["action_type"], "bypass_capacitor")
        self.assertIsNone(bypassed["value"])
        self.assertTrue(bypassed["equivalent_value_is_numeric"] is False)
        removed_bypass_role = self.single("Remove the bypass capacitor.")
        self.assertEqual(removed_bypass_role["action_type"], "remove_component")
        self.assertEqual(removed_bypass_role["component"], "Cbyp")
        self.assertEqual(removed_bypass_role["role"], "bypass capacitor")

    def test_frequency_increase_by_and_to_and_relative_semantics(self):
        by_delta = self.single("Increase the frequency by 500 Hz.")
        self.assertEqual(by_delta["action_type"], "change_source_frequency")
        self.assertEqual(by_delta["operation"], "increase_by")
        self.assertEqual(by_delta["delta_hz"], 500.0)
        self.assertIsNone(by_delta.get("to"))
        to_target = self.single("Increase the frequency to 2 kHz.")
        self.assertEqual(to_target["operation"], "increase_to")
        self.assertEqual(to_target["to"], 2000.0)
        self.assertEqual(to_target["frequency_hz"], 2000.0)
        self.assertIsNone(to_target.get("delta_hz"))
        doubled = self.single("Double the frequency.")
        self.assertEqual(doubled["operation"], "multiply")
        self.assertEqual(doubled["factor"], 2.0)
        factor_two = self.single("Increase the frequency by a factor of two.")
        self.assertEqual(factor_two["operation"], "multiply")
        self.assertEqual(factor_two["factor"], 2.0)
        self.assertTrue(factor_two["resolved"])
        reduced_pct = self.single("Reduce the frequency by 50%.")
        self.assertEqual(reduced_pct["operation"], "multiply")
        self.assertEqual(reduced_pct["factor"], 0.5)
        self.assertEqual(reduced_pct["percent"], 50.0)
        self.assertEqual(
            self.single("Change frequency from 100 Hz to 10 kHz.")["from"], 100.0
        )
        self.assertEqual(
            self.single("Change frequency from 100 Hz to 10 kHz.")["to"], 10000.0
        )

    def test_turkish_actions_and_scope_boundaries(self):
        tr_cases = [
            ("C1'i kısa devre yapın.", "short_component"),
            ("D1'in polaritesini ters çevirin.", "reverse_diode_polarity"),
            ("Q1'i NPN'den PNP'ye değiştirin.", "swap_transistor_type"),
            ("DC ofseti 2 V yapın.", "change_dc_bias"),
            ("Çıkışa 1kΩ yük bağlayın.", "apply_load"),
            ("R2'yi R1'e paralel bağlayın.", "parallel_component"),
            ("Frekansı 2 kHz yapın.", "change_source_frequency"),
            ("Frekansı iki katına çıkarın.", "change_source_frequency"),
        ]
        for text, expected in tr_cases:
            with self.subTest(text=text):
                action = self.single(text)
                self.assertEqual(action["action_type"], expected)
                self.assertTrue(action["auto_applicable"])
        self.assertEqual(self.single("Frekansı iki katına çıkarın.")["factor"], 2.0)
        self.assertEqual(
            self.single("Q1'i NPN'den PNP'ye değiştirin.")["from_type"], "NPN"
        )
        self.assertEqual(
            self.single("Q1'i NPN'den PNP'ye değiştirin.")["to_type"], "PNP"
        )
        self.assertEqual(
            self.single("DC ofseti 2 V yapın.")["parameter"], "dc_offset_v"
        )

        self.assertEqual(self.classify("Do not short C1."), [])
        self.assertEqual(self.classify("Do not replace R1 with 47 kΩ."), [])
        conditional = self.single("If the output clips, replace R1 with 33kΩ.")
        self.assertEqual(conditional["action_type"], "replace_component")
        self.assertEqual(conditional["component"], "R1")
        self.assertEqual(conditional["value"], "33k")
        self.assertTrue(conditional["conditional"])
        self.assertFalse(conditional["auto_applicable"])
        self.assertFalse(conditional["operative"])
        self.assertTrue(conditional["requires_instructor_confirmation"])
        self.assertIn("output clips", conditional["condition_text"])
        self.assert_action_evidence(conditional)


class ExperimentSequenceSemanticsTests(SimpleTestCase):
    DEMO = (
        "Experiment 1: Sequential Test\n"
        "Figure 2. RC low-pass filter.\n"
        "Component values for Figure 2\n"
        "Component Value\n"
        "R1 10kΩ\n"
        "C1 100nF\n"
        "C2 10nF\n"
        "1. Construct the circuit in Figure 2.\n"
        "2. Apply a 1 kHz, 2 Vpp sine wave.\n"
        "3. Measure the output voltage.\n"
        "4. Double the frequency and repeat.\n"
        "5. Restore the original frequency.\n"
        "6. Remove C2 without changing R1.\n"
        "7. Repeat measurements 3 and 4.\n"
        "8. Compare the results.\n"
    )

    def test_demo_sequence_state_machine_and_immutability(self):
        result = seq.analyze_experiment_sequence([self.DEMO])
        self.assertEqual(len(result["steps"]), 8)
        self.assertEqual(result["original_circuit"]["base_circuit"], "Figure 2")
        self.assertEqual(
            result["original_circuit"]["components"],
            {"R1": "10k", "C1": "100n", "C2": "10n"},
        )
        self.assertTrue(result["original_circuit"]["immutable"])
        steps = {step["step"]: step for step in result["steps"]}
        self.assertEqual(steps[1]["base_circuit"], "Figure 2")
        self.assertEqual(
            steps[1]["active_components"],
            {"R1": "10k", "C1": "100n", "C2": "10n"},
        )
        self.assertEqual(steps[2]["changed_settings"]["frequency_hz"], 1000.0)
        self.assertEqual(steps[2]["changed_settings"]["waveform"], "sine")
        self.assertEqual(steps[2]["changed_settings"]["vpp_v"], 2.0)
        self.assertEqual(steps[3]["inherited_settings"]["frequency_hz"], 1000.0)
        self.assertEqual(len(steps[3]["measurement_requirements"]), 1)
        self.assertEqual(
            steps[3]["measurement_requirements"][0]["category"], "node_voltage"
        )
        self.assertEqual(steps[4]["changed_settings"]["frequency_hz"], 2000.0)
        self.assertEqual(steps[4]["source_parameters"]["frequency_hz"], 2000.0)
        self.assertEqual(steps[4]["inherited_settings"]["vpp_v"], 2.0)
        self.assertNotIn("frequency_hz", steps[4]["inherited_settings"])
        self.assertEqual(len(steps[4]["measurement_requirements"]), 1)
        self.assertEqual(
            steps[4]["measurement_requirements"][0]["repeated_from_step"], 3
        )
        repeat_dep = next(
            dep
            for dep in steps[4]["dependencies"]
            if dep["type"] == "repeat_previous_measurement"
        )
        self.assertEqual(repeat_dep["steps"], [3])
        self.assertEqual(steps[5]["restored_settings"], {"frequency_hz": 1000.0})
        self.assertEqual(steps[5]["changed_settings"], {})
        self.assertEqual(steps[5]["source_parameters"]["frequency_hz"], 1000.0)
        self.assertEqual(
            steps[5]["inherited_settings"]["vpp_v"], 2.0
        )
        self.assertNotIn("frequency_hz", steps[5]["inherited_settings"])
        self.assertEqual(steps[6]["active_components"]["R1"], "10k")
        self.assertNotIn("C2", steps[6]["active_components"])
        self.assertEqual(steps[6]["component_states"]["C2"]["status"], "removed")
        self.assertEqual(steps[6]["preserved_components"], {"R1": "10k"})
        self.assertIn("R1", steps[6]["preserved_targets"])
        self.assertEqual(steps[7]["dependencies"][0]["type"], "repeat_steps")
        self.assertEqual(steps[7]["dependencies"][0]["steps"], [3, 4])
        self.assertEqual(
            sorted(
                requirement["repeated_from_step"]
                for requirement in steps[7]["measurement_requirements"]
            ),
            [3, 4],
        )
        self.assertEqual(
            [task["task_kind"] for task in steps[8]["non_numeric_tasks"]],
            ["comparison"],
        )
        compare_dep = next(
            dep for dep in steps[8]["dependencies"] if dep["type"] == "previous_results"
        )
        self.assertIn(3, compare_dep["steps"])
        # Original circuit and earlier step snapshots are never mutated.
        self.assertEqual(
            result["original_circuit"]["components"],
            {"R1": "10k", "C1": "100n", "C2": "10n"},
        )
        self.assertIn("C2", steps[3]["active_components"])
        self.assertIn("C2", steps[5]["active_components"])
        self.assertEqual(result["final_state"]["source_parameters"]["frequency_hz"], 1000.0)
        self.assertNotIn("C2", result["final_state"]["active_components"])
        # State mirrors and evidence/confidence consistency.
        for step in result["steps"]:
            self.assertEqual(step["state"]["active_components"], step["active_components"])
            self.assertEqual(
                step["state"]["source_parameters"], step["source_parameters"]
            )
            self.assertEqual(
                step["state"]["conditional_branches"], step["conditional_branches"]
            )
            self.assertTrue(required_evidence_keys().issubset(step.keys()))
            self.assertTrue(step["evidence"])
            for item in step["evidence"]:
                self.assertTrue(required_evidence_keys().issubset(item.keys()))
            self.assertEqual(step["confidence"], step["evidence"][0]["confidence"])
            self.assertEqual(
                step["confidence_profile"]["overall"], step["confidence"]
            )
        json.dumps(result)

    def test_conditional_and_alternative_branches_are_not_applied(self):
        pages = [
            "Experiment 1: Conditional\n"
            "Figure 1. RC filter.\n"
            "Component values for Figure 1\n"
            "Component Value\n"
            "R1 10kΩ\n"
            "C1 100nF\n"
            "1. Construct the circuit in Figure 1.\n"
            "2. Apply a 1 kHz sine wave at 2 Vpp.\n"
            "3. If the output clips, replace R1 with 33kΩ.\n"
            "4. If the output clips, measure the output voltage at 2 kHz.\n"
            "5. Alternatively, replace C1 with 220nF.\n"
        ]
        result = seq.analyze_experiment_sequence(pages)
        steps = {step["step"]: step for step in result["steps"]}
        self.assertEqual(steps[3]["active_components"]["R1"], "10k")
        self.assertEqual(steps[3]["changed_settings"], {})
        self.assertTrue(steps[3]["instructor_confirmation"])
        self.assertTrue(steps[3]["requires_instructor_confirmation"])
        branch = steps[3]["conditional_branches"][0]
        self.assertEqual(branch["kind"], "conditional_branch")
        self.assertFalse(branch["applied"])
        self.assertFalse(branch["auto_applicable"])
        self.assertIn("output clips", branch["condition_text"])
        self.assertTrue(branch["requires_instructor_confirmation"])
        candidate = branch["electrical_modifications"][0]
        self.assertEqual(candidate["action_type"], "replace_component")
        self.assertEqual(candidate["component"], "R1")
        self.assertEqual(candidate["value"], "33k")
        self.assertFalse(candidate["auto_applicable"])
        self.assertEqual(steps[4]["measurement_requirements"], [])
        branch_req = steps[4]["conditional_branches"][0][
            "measurement_requirements"
        ][0]
        self.assertEqual(branch_req["category"], "node_voltage")
        self.assertEqual(branch_req["conditions"]["frequency_hz"], 2000.0)
        self.assertEqual(steps[5]["active_components"]["C1"], "100n")
        alt_branch = steps[5]["conditional_branches"][0]
        self.assertEqual(alt_branch["kind"], "alternative_branch")
        self.assertFalse(alt_branch["applied"])
        self.assertTrue(alt_branch["alternative"])
        self.assertEqual(
            alt_branch["electrical_modifications"][0]["action_type"],
            "replace_component",
        )
        self.assertEqual(result["original_circuit"]["components"]["R1"], "10k")
        self.assertEqual(result["original_circuit"]["components"]["C1"], "100n")

    def test_restore_original_configuration_resets_sources_and_components(self):
        pages = [
            "Experiment 1: Restore\n"
            "Figure 1. RC filter.\n"
            "Component values for Figure 1\n"
            "Component Value\n"
            "R1 10kΩ\n"
            "C1 100nF\n"
            "C2 10nF\n"
            "1. Construct the circuit in Figure 1.\n"
            "2. Apply a 1 kHz sine wave at 2 Vpp.\n"
            "3. Replace R1 with 4.7kΩ.\n"
            "4. Remove C2.\n"
            "5. Change the frequency to 2 kHz.\n"
            "6. Restore the original configuration.\n"
        ]
        result = seq.analyze_experiment_sequence(pages)
        steps = {step["step"]: step for step in result["steps"]}
        self.assertEqual(steps[3]["active_components"]["R1"], "4.7k")
        self.assertEqual(steps[3]["component_states"]["R1"]["original_value"], "10k")
        self.assertNotIn("C2", steps[4]["active_components"])
        self.assertEqual(steps[5]["source_parameters"]["frequency_hz"], 2000.0)
        restored = steps[6]
        self.assertEqual(restored["active_components"]["R1"], "10k")
        self.assertEqual(restored["active_components"]["C2"], "10n")
        self.assertEqual(
            restored["component_states"]["R1"]["status"], "present"
        )
        self.assertEqual(restored["source_parameters"]["frequency_hz"], 1000.0)
        self.assertEqual(restored["restored_settings"]["frequency_hz"], 1000.0)
        self.assertIn("R1", restored["restored_components"])
        self.assertIn("C2", restored["restored_components"])
        self.assertEqual(steps[5]["active_components"]["R1"], "4.7k")
        self.assertEqual(
            result["original_circuit"]["components"],
            {"R1": "10k", "C1": "100n", "C2": "10n"},
        )

    def test_cross_references_prelab_abstention_and_repeat_for_each(self):
        pages = [
            "Experiment 1: References\n"
            "Figure 1. RC filter.\n"
            "Component values for Figure 1\n"
            "Component Value\n"
            "R1 10kΩ\n"
            "C1 100nF\n"
            "1. Construct the circuit in Figure 1.\n"
            "2. Apply a 1 kHz sine wave at 2 Vpp.\n"
            "3. Measure the output voltage.\n"
            "4. Repeat steps 2–5.\n"
            "5. Same circuit as before; use the values calculated in prelab to replace R1.\n"
            "6. Refer to Figure 3(b) and use Table II.\n"
            "7. Repeat for each resistance.\n"
            "8. Keeping all other parameters constant, change the frequency to 2 kHz.\n"
            "9. Restore the original configuration.\n"
        ]
        result = seq.analyze_experiment_sequence(pages)
        steps = {step["step"]: step for step in result["steps"]}
        repeat_dep = next(
            dep for dep in steps[4]["dependencies"] if dep["type"] == "repeat_steps"
        )
        self.assertEqual(repeat_dep["steps"], [2, 3, 4, 5])
        self.assertEqual(
            [item["repeated_from_step"] for item in steps[4]["measurement_requirements"]],
            [3],
        )
        prelab_dep = next(
            dep
            for dep in steps[5]["dependencies"]
            if dep["type"] == "prelab_value_dependency"
        )
        self.assertFalse(prelab_dep["resolved"])
        self.assertFalse(prelab_dep["value_available"])
        self.assertTrue(prelab_dep["requires_instructor_confirmation"])
        self.assertTrue(
            any(dep["type"] == "same_circuit_as_before" for dep in steps[5]["dependencies"])
        )
        self.assertEqual(steps[5]["active_components"]["R1"], "10k")
        self.assertTrue(steps[5]["requires_instructor_confirmation"])
        unresolved = steps[5]["unresolved_actions"]
        self.assertEqual(len(unresolved), 1)
        self.assertEqual(unresolved[0]["action_type"], "replace_component")
        self.assertIsNone(unresolved[0]["value"])
        self.assertEqual(unresolved[0]["ambiguity_reason"], "prelab_value_dependency")
        self.assertFalse(unresolved[0]["applied"])
        fig_dep = next(
            dep for dep in steps[6]["dependencies"] if dep["type"] == "figure_reference"
        )
        self.assertEqual(fig_dep["figure_ref"], "Figure 3(b)")
        table_dep = next(
            dep for dep in steps[6]["dependencies"] if dep["type"] == "table_reference"
        )
        self.assertEqual(table_dep["table_ref"], "Table II")
        self.assertTrue(table_dep["requires_instructor_confirmation"])
        foreach_dep = next(
            dep for dep in steps[7]["dependencies"] if dep["type"] == "repeat_for_each"
        )
        self.assertEqual(foreach_dep["parameter"], "resistance")
        self.assertFalse(foreach_dep["values_provided"])
        self.assertTrue(foreach_dep["requires_instructor_confirmation"])
        self.assertTrue(steps[7]["measurement_requirements"])
        self.assertTrue(
            all(
                requirement.get("repeated_for_each") == "resistance"
                for requirement in steps[7]["measurement_requirements"]
            )
        )
        keep_dep = next(
            dep
            for dep in steps[8]["dependencies"]
            if dep["type"] == "keep_other_parameters_constant"
        )
        self.assertTrue(keep_dep["resolved"])
        self.assertEqual(steps[8]["changed_settings"]["frequency_hz"], 2000.0)
        self.assertIn("waveform", steps[8]["inherited_settings"])
        self.assertEqual(steps[8]["preserved_settings"], steps[8]["inherited_settings"])
        self.assertEqual(steps[9]["restored_settings"]["frequency_hz"], 1000.0)
        # No numeric prelab value was invented in any component state or source.
        self.assertNotIn(
            "prelab",
            json.dumps(
                [
                    step["active_components"]
                    for step in result["steps"]
                ]
            ).lower(),
        )
        json.dumps(result)

    def test_turkish_sequence_and_dependency_variants(self):
        pages = [
            "Deney 1: Sıralı test\n"
            "Şekil 1. RC devresi.\n"
            "Şekil 1 için bileşen değerleri\n"
            "Bileşen Değer\n"
            "R1 10kΩ\n"
            "C1 100nF\n"
            "1. Şekil 1'deki devreyi kurun.\n"
            "2. 1 kHz sinüzoidal 200 mVpp giriş uygulayın.\n"
            "3. Çıkış gerilimini ölçün.\n"
            "4. 2-3. adımları tekrarlayın.\n"
            "5. Aynı devre ile devam edin.\n"
            "6. Önceki deneyde ölçülen değerleri kullanın.\n"
        ]
        result = seq.analyze_experiment_sequence(pages)
        steps = {step["step"]: step for step in result["steps"]}
        self.assertEqual(steps[1]["base_circuit"], "Figure 1")
        self.assertEqual(steps[1]["active_components"]["R1"], "10k")
        self.assertEqual(steps[2]["changed_settings"]["frequency_hz"], 1000.0)
        self.assertAlmostEqual(steps[2]["changed_settings"]["vpp_v"], 0.2)
        self.assertTrue(steps[3]["measurement_requirements"])
        repeat = next(
            dep for dep in steps[4]["dependencies"] if dep["type"] == "repeat_steps"
        )
        self.assertEqual(repeat["steps"], [2, 3])
        self.assertTrue(
            any(dep["type"] == "same_circuit_as_before" for dep in steps[5]["dependencies"])
        )
        self.assertTrue(
            any(dep["type"] == "historical" or dep["type"] == "prelab_value_dependency" or dep["type"] == "repeat_previous_measurement" for dep in steps[6]["dependencies"])
            or steps[6]["requires_instructor_confirmation"]
            or steps[6]["scope_kind"] in ("historical", "measured_observation")
        )
        json.dumps(result)


class Phase3ElectricalRegressionTests(SimpleTestCase):
    def test_dual_supply_and_passive_replacement_actions(self):
        actions = seq.classify_electrical_modification(
            "Set Vcc to 12 V and Vee to -12 V.",
            component_names=["R1", "C1"],
        )
        self.assertEqual(len(actions), 2)
        by_parameter = {item["parameter"]: item for item in actions}
        self.assertEqual(by_parameter["positive_supply_v"]["value"], 12.0)
        self.assertEqual(by_parameter["negative_supply_v"]["value"], -12.0)
        for action in actions:
            self.assertEqual(action["action_type"], "change_dc_bias")
            self.assertTrue(action["auto_applicable"])
            self.assertEqual(action["confidence"], action["evidence"][0]["confidence"])
            self.assertEqual(
                action["confidence_profile"]["overall"], action["confidence"]
            )
        passive = seq.classify_electrical_modification(
            "R1 remains unchanged while R2 is replaced with 4.7k.",
            component_names=["R1", "R2"],
        )
        self.assertEqual(len(passive), 1)
        self.assertEqual(passive[0]["action_type"], "replace_component")
        self.assertTrue(passive[0]["physical"])
        self.assertEqual(passive[0]["component"], "R2")
        self.assertEqual(passive[0]["value"], "4.7k")

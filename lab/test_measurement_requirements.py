import json
from pathlib import Path

from django.test import SimpleTestCase

from . import document_context as dc
from . import instruction_scope as scope_engine
from . import measurement_requirements as mr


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


class MeasurementRequirementSchemaTests(SimpleTestCase):
    def assert_record_evidence(self, record):
        self.assertTrue(required_evidence_keys().issubset(record.keys()))
        self.assertTrue(record["source_page"] is not None)
        self.assertTrue(record["source_text"])
        self.assertTrue(record["evidence"])
        for item in record["evidence"]:
            self.assertTrue(required_evidence_keys().issubset(item.keys()))
        json.dumps(record)

    def test_thirteen_categories_and_metadata(self):
        self.assertEqual(len(mr.REQUIREMENT_CATEGORIES), 13)
        self.assertEqual(mr.REQUIREMENT_CATEGORIES, mr.MEASUREMENT_CATEGORIES)
        self.assertEqual(
            set(mr.CATEGORY_DEFINITIONS), set(mr.REQUIREMENT_CATEGORIES)
        )
        for category in mr.REQUIREMENT_CATEGORIES:
            definition = mr.CATEGORY_DEFINITIONS[category]
            for key in ("label", "default_unit", "default_node", "description"):
                self.assertIn(key, definition)
            self.assertTrue(definition["label"])
            self.assertTrue(definition["default_unit"])
        self.assertEqual(
            mr.REQUIREMENT_CATEGORIES,
            (
                "dc_operating_point",
                "voltage_gain",
                "current_gain",
                "power_gain",
                "input_impedance",
                "output_impedance",
                "frequency_response",
                "output_voltage_swing",
                "node_voltage",
                "branch_current",
                "power",
                "distortion",
                "phase",
            ),
        )

    def test_each_category_extracts_node_quantity_unit_conditions_figure(self):
        cases = {
            "dc_operating_point": ("Measure the DC operating point (Q-point).", None, "V/A"),
            "voltage_gain": ("Measure the voltage gain Av.", "output", "V/V"),
            "current_gain": ("Measure the current gain Ai.", "output", "A/A"),
            "power_gain": ("Measure the power gain Ap.", "output", "W/W"),
            "input_impedance": ("Measure the input impedance Rin.", "input", "Ω"),
            "output_impedance": ("Measure the output impedance Rout.", "output", "Ω"),
            "frequency_response": ("Measure the cutoff frequency.", None, "Hz"),
            "output_voltage_swing": (
                "Measure the maximum output voltage swing.",
                "output",
                "V",
            ),
            "node_voltage": ("Measure the load voltage.", "load", "V"),
            "branch_current": ("Measure the collector current.", "collector", "A"),
            "power": ("Measure the load power.", "load", "W"),
            "distortion": ("Measure the total harmonic distortion in %.", None, "%"),
            "phase": ("Measure the phase shift at 1 kHz.", None, "deg"),
        }
        for category, (text, expected_node, expected_unit) in cases.items():
            with self.subTest(category=category):
                result = mr.extract_requirements_from_text(text, page=2)
                self.assertEqual(len(result["measurement_requirements"]), 1, result)
                record = result["measurement_requirements"][0]
                self.assertEqual(record["category"], category)
                self.assertEqual(record["quantity"], category)
                self.assertEqual(record["node"], expected_node)
                self.assertEqual(record["unit"], expected_unit)
                self.assertEqual(record["action"], "measure")
                self.assertEqual(record["task_kind"], "numeric_measurement")
                self.assertTrue(record["numeric_result_required"])
                self.assertFalse(record["requires_instructor_confirmation"])
                self.assertIsNone(record["ambiguity_reason"])
                self.assertEqual(record["source_page"], 2)
                self.assertEqual(record["source_text"], text)
                self.assertIn("figure_ref", record)
                self.assertIn("conditions", record)
                self.assert_record_evidence(record)
                self.assertEqual(result["counts"]["numeric_requirements"], 1)
                self.assertEqual(
                    len(result["requirements_by_category"][category]), 1
                )
                if category == "phase":
                    self.assertEqual(record["conditions"]["frequency_hz"], 1000.0)

    def test_no_answer_or_expected_numeric_fields_are_emitted(self):
        text = (
            "Measure the voltage gain at 1 kHz with a 10kΩ load. "
            "Calculate the input impedance in kΩ. "
            "Compare the measured and calculated voltage gain. "
            "Design an amplifier with a voltage gain of at least 50."
        )
        result = mr.extract_requirements_from_text(text)
        for record in (
            result["measurement_requirements"]
            + result["non_numeric_tasks"]
            + result["discussion_tasks"]
            + result["comparison_tasks"]
            + result["design_tasks"]
        ):
            keys = set(walk_keys(record))
            self.assertFalse(keys & mr.RESULT_LEAK_KEYS, keys & mr.RESULT_LEAK_KEYS)
            json.dumps(record)
        self.assertEqual(len(result["measurement_requirements"]), 2)
        self.assertTrue(
            all(
                item["numeric_result_required"] is True
                for item in result["measurement_requirements"]
            )
        )
        self.assertTrue(
            all(
                item["numeric_result_required"] is False
                for item in result["non_numeric_tasks"]
            )
        )
        self.assertTrue(mr.RESULT_LEAK_KEYS)

    def test_units_actions_and_turkish_calculation(self):
        gain_db = mr.extract_requirements_from_text(
            "Measure the voltage gain in dB."
        )["measurement_requirements"][0]
        self.assertEqual(gain_db["unit"], "dB")
        self.assertEqual(gain_db["action"], "measure")
        calc = mr.extract_requirements_from_text(
            "Calculate the input impedance in kΩ."
        )["measurement_requirements"][0]
        self.assertEqual(calc["category"], "input_impedance")
        self.assertEqual(calc["unit"], "kΩ")
        self.assertEqual(calc["action"], "calculate")
        self.assertEqual(calc["task_kind"], "numeric_calculation")
        self.assertEqual(calc["evidence_type"], "explicit_calculation_requirement")
        self.assertTrue(calc["numeric_result_required"])
        current = mr.extract_requirements_from_text(
            "Measure the collector current in mA."
        )["measurement_requirements"][0]
        self.assertEqual(current["category"], "branch_current")
        self.assertEqual(current["node"], "collector")
        self.assertEqual(current["unit"], "mA")
        turkish = mr.extract_requirements_from_text(
            "Giriş empedansını kΩ cinsinden hesaplayın."
        )["measurement_requirements"][0]
        self.assertEqual(turkish["category"], "input_impedance")
        self.assertEqual(turkish["unit"], "kΩ")
        self.assertEqual(turkish["action"], "calculate")
        self.assertEqual(turkish["task_kind"], "numeric_calculation")
        self.assert_record_evidence(turkish)


class ConditionAndContextPropagationTests(SimpleTestCase):
    def test_local_frequency_load_and_amplitude_conditions(self):
        record = mr.extract_requirements_from_text(
            "Measure the voltage gain at 1 kHz with a 10kΩ load."
        )["measurement_requirements"][0]
        self.assertEqual(record["conditions"]["frequency_hz"], 1000.0)
        self.assertEqual(record["conditions"]["load_resistance_ohm"], 10000.0)
        self.assertEqual(record["conditions"]["load_resistance"], "10k")
        self.assertEqual(
            set(record["conditions_explicit"]),
            {"frequency_hz", "load_resistance_ohm", "load_resistance"},
        )
        self.assertEqual(record["conditions_inherited"], [])
        snake = mr.extract_requirements_from_text(
            "Measure the voltage gain with a 100 mVpp input at 500 Hz."
        )["measurement_requirements"][0]
        self.assertAlmostEqual(snake["conditions"]["vpp_v"], 0.1)
        self.assertEqual(snake["conditions"]["frequency_hz"], 500.0)
        sweep = mr.extract_requirements_from_text(
            "Measure the voltage gain at 1 kHz and 10 kHz."
        )["measurement_requirements"][0]
        self.assertEqual(sweep["conditions"]["frequency_sweep_hz"], [1000.0, 10000.0])
        self.assertNotIn("frequency_hz", sweep["conditions"])
        span = mr.extract_requirements_from_text(
            "Measure the lower cutoff frequency between 100 Hz and 300 Hz."
        )["measurement_requirements"][0]
        self.assertEqual(span["category"], "frequency_response")
        self.assertEqual(span["conditions"]["frequency_range_hz"], [100.0, 300.0])

    def test_local_conditions_do_not_leak_to_next_independent_step(self):
        result = mr.extract_requirements_from_text(
            "Measure the voltage gain at 1 kHz with a 10kΩ load. "
            "Calculate the input impedance in kΩ."
        )
        self.assertEqual(len(result["measurement_requirements"]), 2)
        first, second = result["measurement_requirements"]
        self.assertEqual(first["conditions"]["frequency_hz"], 1000.0)
        self.assertEqual(second["conditions"], {})
        self.assertEqual(second["conditions_inherited"], [])

    def test_base_conditions_and_page_wrapper(self):
        result = mr.extract_requirements_from_text(
            "Measure the voltage gain at 2 kHz.",
            page=5,
            base_conditions={
                "waveform": "sine",
                "frequency_hz": 500.0,
                "vpp_v": 0.2,
                "source_text": "metadata should be ignored",
            },
        )
        record = result["measurement_requirements"][0]
        self.assertEqual(record["conditions"]["frequency_hz"], 2000.0)
        self.assertEqual(record["conditions"]["waveform"], "sine")
        self.assertEqual(record["conditions"]["vpp_v"], 0.2)
        self.assertNotIn("source_text", record["conditions"])
        self.assertEqual(record["source_page"], 5)
        self.assertEqual(record["evidence"][0]["source_page"], 5)

    def test_colon_following_list_inherits_action_conditions_and_figure(self):
        pages = [
            "Experiment 1: CE amplifier\n"
            "Figure 1. Common-emitter amplifier.\n"
            "Apply a 1 kHz sinusoidal input of 200 mVpp with a 10kΩ load.\n"
            "For the circuit in Figure 1, measure and record the following:\n"
            "1. Voltage gain\n"
            "2. Input impedance\n"
            "3. Output voltage swing\n\n"
            "Plot the following:\n"
            "- Frequency response\n"
            "- Phase response\n\n"
            "Discuss the loading effect.\n"
        ]
        result = mr.extract_measurement_requirements(pages)
        numeric = result["measurement_requirements"]
        self.assertEqual(
            [item["category"] for item in numeric],
            [
                "voltage_gain",
                "input_impedance",
                "output_voltage_swing",
                "frequency_response",
                "phase",
            ],
        )
        first = numeric[0]
        self.assertEqual(first["action"], "measure")
        self.assertEqual(first["figure_ref"], "Figure 1")
        self.assertEqual(first["source_text"], "Voltage gain")
        self.assertEqual(first["evidence_type"], "context_propagated_requirement")
        self.assertEqual(first["confidence"], 0.86)
        self.assertEqual(
            first["context_source_text"],
            "For the circuit in Figure 1, measure and record the following:",
        )
        self.assertEqual(first["conditions"]["frequency_hz"], 1000.0)
        self.assertAlmostEqual(first["conditions"]["vpp_v"], 0.2)
        self.assertEqual(first["conditions"]["waveform"], "sine")
        self.assertEqual(first["conditions"]["load_resistance_ohm"], 10000.0)
        self.assertIn("vpp_v", first["conditions_inherited"])
        self.assertIn("frequency_hz", first["conditions_inherited"])
        self.assertEqual(first["conditions_explicit"], [])
        for item in numeric[:2]:
            self.assertEqual(item["action"], "measure")
            self.assertEqual(item["figure_ref"], "Figure 1")
        plotted = numeric[3:5]
        self.assertEqual([item["action"] for item in plotted], ["plot", "plot"])
        self.assertEqual(plotted[0]["source_text"], "Frequency response")
        self.assertEqual(plotted[0]["category"], "frequency_response")
        self.assertEqual(plotted[1]["category"], "phase")
        self.assertEqual(len(result["discussion_tasks"]), 1)
        self.assertEqual(result["discussion_tasks"][0]["task_kind"], "discussion")
        self.assertEqual(result["discussion_tasks"][0]["numeric_result_required"], False)
        self.assertNotIn(
            "Discuss the loading effect.",
            [item["source_text"] for item in numeric],
        )

    def test_parent_conditions_and_multipage_context_propagation(self):
        pages = [
            "Experiment 2: Common-drain amplifier\n"
            "Figure 2. Common-drain amplifier.\n"
            "For the circuit in Figure 2, measure at 500 Hz:\n",
            "1. Voltage gain\n"
            "2. Output impedance\n",
        ]
        result = mr.extract_measurement_requirements(pages)
        self.assertEqual(len(result["measurement_requirements"]), 2)
        for record in result["measurement_requirements"]:
            self.assertEqual(record["figure_ref"], "Figure 2")
            self.assertEqual(record["action"], "measure")
            self.assertEqual(record["source_page"], 2)
            self.assertEqual(record["context_source_page"], 1)
            self.assertEqual(record["conditions"]["frequency_hz"], 500.0)
            self.assertEqual(
                record["conditions_explicit"],
                [],
            )
            self.assertIn("frequency_hz", record["conditions_inherited"])
        self.assertEqual(
            [item["category"] for item in result["measurement_requirements"]],
            ["voltage_gain", "output_impedance"],
        )

    def test_turkish_list_propagation_and_tasks(self):
        pages = [
            "Deney 1: Kuvvetlendirici\n"
            "Şekil 1. Ortak emetör kuvvetlendirici.\n"
            "1 kHz sinüzoidal 200 mVpp giriş uygulayın.\n"
            "Aşağıdakileri ölçün:\n"
            "- Gerilim kazancı\n"
            "- Giriş empedansı\n\n"
            "Ölçülen ve hesaplanan gerilim kazancını karşılaştırın.\n"
            "Giriş empedansını kΩ cinsinden hesaplayın.\n"
        ]
        result = mr.extract_measurement_requirements(pages)
        categories = [
            item["category"] for item in result["measurement_requirements"]
        ]
        self.assertEqual(
            categories,
            ["voltage_gain", "input_impedance", "input_impedance"],
        )
        inherited = result["measurement_requirements"][:2]
        self.assertEqual(inherited[0]["source_text"], "Gerilim kazancı")
        self.assertEqual(inherited[0]["action"], "measure")
        self.assertEqual(inherited[0]["figure_ref"], "Figure 1")
        self.assertEqual(inherited[0]["conditions"]["waveform"], "sine")
        self.assertEqual(inherited[0]["conditions"]["frequency_hz"], 1000.0)
        calc = result["measurement_requirements"][2]
        self.assertEqual(calc["action"], "calculate")
        self.assertEqual(calc["unit"], "kΩ")
        self.assertEqual(len(result["comparison_tasks"]), 1)
        comparison = result["comparison_tasks"][0]
        self.assertEqual(comparison["related_categories"], ["voltage_gain"])
        self.assertFalse(comparison["numeric_result_required"])
        self.assertEqual(comparison["task_kind"], "comparison")

    def test_figures_stay_scoped_and_ambiguous_reference_abstains(self):
        pages = [
            "Experiment 1: A\nFigure 1. First circuit.\n"
            "For the circuit in Figure 1, measure:\n- Voltage gain\n",
            "Experiment 2: B\nFigure 2. Second circuit.\n"
            "For the circuit in Figure 2, measure:\n- Output impedance\n",
            "Measure the voltage gain in Figure 1 and Figure 2.\n",
        ]
        result = mr.extract_measurement_requirements(pages)
        numeric = result["measurement_requirements"]
        self.assertEqual(len(numeric), 3)
        self.assertEqual(numeric[0]["figure_ref"], "Figure 1")
        self.assertEqual(numeric[1]["figure_ref"], "Figure 2")
        ambiguous = numeric[2]
        self.assertEqual(ambiguous["category"], "voltage_gain")
        self.assertIsNone(ambiguous["figure_ref"])
        self.assertEqual(ambiguous["ambiguity_reason"], "ambiguous_figure_reference")
        self.assertTrue(ambiguous["requires_instructor_confirmation"])
        self.assertEqual(ambiguous["confidence"], 0.55)
        self.assertTrue(ambiguous["evidence"][0]["requires_instructor_confirmation"])
        self.assertEqual(ambiguous["evidence"][0]["ambiguity_reason"], "ambiguous_figure_reference")

    def test_generic_quantity_words_are_inferred_without_overlap(self):
        result = mr.extract_requirements_from_text(
            "Measure the output voltage and current."
        )
        numeric = result["measurement_requirements"]
        self.assertEqual(
            [item["category"] for item in numeric],
            ["node_voltage", "branch_current"],
        )
        self.assertFalse(numeric[0]["inferred_from_generic_word"])
        self.assertTrue(numeric[1]["inferred_from_generic_word"])
        self.assertLess(numeric[1]["confidence"], numeric[0]["confidence"])
        self.assertEqual(numeric[0]["unit"], "V")
        self.assertEqual(numeric[1]["unit"], "A")


class NonNumericTaskSeparationTests(SimpleTestCase):
    def extract(self, text, **kwargs):
        return mr.extract_requirements_from_text(text, **kwargs)

    def test_discussion_comparison_design_are_separate(self):
        cases = [
            ("Discuss the loading effect.", "discussion", []),
            ("Explain why the output voltage swing is limited.", "discussion", ["output_voltage_swing"]),
            ("What is the voltage gain?", "discussion", ["voltage_gain"]),
            ("Compare the measured and calculated voltage gain.", "comparison", ["voltage_gain"]),
            ("Compare the percent error between the measured and simulated results.", "comparison", []),
            ("Design an amplifier with a voltage gain of at least 50.", "design", ["voltage_gain"]),
            ("Choose R1 and C1 to achieve a cutoff frequency of 1 kHz.", "design", ["frequency_response"]),
            ("Determine R1 and C1 values to achieve a cutoff frequency of 1 kHz.", "design", ["frequency_response"]),
        ]
        for text, expected_kind, expected_related in cases:
            with self.subTest(text=text):
                result = self.extract(text)
                self.assertEqual(result["measurement_requirements"], [])
                self.assertEqual(len(result["non_numeric_tasks"]), 1)
                task = result["non_numeric_tasks"][0]
                self.assertEqual(task["task_kind"], expected_kind)
                self.assertIn(expected_kind, task["task_kinds"])
                self.assertEqual(task["related_categories"], expected_related)
                self.assertFalse(task["numeric_result_required"])
                self.assertIsNone(task["category"])
                self.assertIsNone(task["quantity"])
                self.assertIsNone(task["unit"])
                self.assertEqual(task["record_type"], "non_numeric_task")
                self.assertTrue(required_evidence_keys().issubset(task.keys()))
                self.assertTrue(task["evidence"])
                json.dumps(task)

    def test_turkish_tasks(self):
        result = self.extract(
            "Ölçülen ve hesaplanan gerilim kazancını karşılaştırın. "
            "Gerilim kazancını 2 kHz'de ölçün. "
            "Yükleme etkisini tartışın. "
            "Gerilim kazancı en az 50 olan bir yükselteç tasarlayın."
        )
        self.assertEqual(
            [item["category"] for item in result["measurement_requirements"]],
            ["voltage_gain"],
        )
        self.assertEqual(result["measurement_requirements"][0]["action"], "measure")
        self.assertEqual(
            result["measurement_requirements"][0]["conditions"]["frequency_hz"],
            2000.0,
        )
        self.assertEqual(len(result["comparison_tasks"]), 1)
        self.assertEqual(result["comparison_tasks"][0]["related_categories"], ["voltage_gain"])
        self.assertEqual(len(result["discussion_tasks"]), 1)
        self.assertEqual(len(result["design_tasks"]), 1)

    def test_descriptive_prose_is_ignored(self):
        for text in (
            "The design of this amplifier uses a voltage gain of 10.",
            "This plot shows the voltage gain at 1 kHz.",
            "The design project is intended as a guide.",
            "The measured output voltage is proportional to the input.",
        ):
            with self.subTest(text=text):
                result = self.extract(text)
                self.assertEqual(result["measurement_requirements"], [])
                self.assertEqual(result["non_numeric_tasks"], [])
                self.assertEqual(mr.classify_requirement_text(text)["intent"], "none")

    def test_plot_without_numeric_category_becomes_report_task(self):
        result = self.extract("Plot the output waveform.")
        self.assertEqual(result["measurement_requirements"], [])
        self.assertEqual(len(result["report_tasks"]), 1)
        task = result["report_tasks"][0]
        self.assertEqual(task["task_kind"], "report")
        self.assertEqual(task["actions"], ["plot"])
        self.assertFalse(task["numeric_result_required"])

    def test_mixed_document_counts_and_ids_are_deterministic(self):
        text = (
            "Measure the voltage gain at 1 kHz. "
            "Measure the input impedance in kΩ. "
            "Discuss the loading effect. "
            "Compare the measured and calculated voltage gain. "
            "Design an amplifier with a voltage gain of at least 50."
        )
        first = self.extract(text)
        second = self.extract(text)
        self.assertEqual(first["counts"], second["counts"])
        self.assertEqual(
            [item["id"] for item in first["measurement_requirements"]],
            [item["id"] for item in second["measurement_requirements"]],
        )
        self.assertEqual(first["counts"]["numeric_requirements"], 2)
        self.assertEqual(first["counts"]["discussion_tasks"], 1)
        self.assertEqual(first["counts"]["comparison_tasks"], 1)
        self.assertEqual(first["counts"]["design_tasks"], 1)
        self.assertEqual(first["counts"]["non_numeric_tasks"], 3)
        self.assertEqual(first["counts"]["by_category"]["voltage_gain"], 1)
        self.assertEqual(first["counts"]["by_category"]["input_impedance"], 1)


class TurkishCategoryRegressionTests(SimpleTestCase):
    def test_turkish_category_suffixes_and_postfix_units(self):
        cases = [
            ("DC çalışma noktasını ölçün.", "dc_operating_point", "V/A", "measure"),
            ("Gerilim kazancını 1 kHz'de ölçün.", "voltage_gain", "V/V", "measure"),
            ("Akım kazancını ölçün.", "current_gain", "A/A", "measure"),
            ("Güç kazancını hesaplayın.", "power_gain", "W/W", "calculate"),
            (
                "Giriş empedansını kΩ cinsinden hesaplayın.",
                "input_impedance",
                "kΩ",
                "calculate",
            ),
            ("Çıkış empedansını ölçün.", "output_impedance", "Ω", "measure"),
            ("Kesim frekansını ölçün.", "frequency_response", "Hz", "measure"),
            (
                "Çıkış gerilim salınımını ölçün.",
                "output_voltage_swing",
                "V",
                "measure",
            ),
            ("Yük gerilimini ölçün.", "node_voltage", "V", "measure"),
            ("Kolektör akımını ölçün.", "branch_current", "A", "measure"),
            ("Yük gücünü ölçün.", "power", "W", "measure"),
            ("Toplam harmonik bozulmayı ölçün.", "distortion", "%", "measure"),
            ("Faz kaymasını 2 kHz'de ölçün.", "phase", "deg", "measure"),
        ]
        for text, category, unit, action in cases:
            with self.subTest(text=text):
                result = mr.extract_requirements_from_text(text)
                self.assertEqual(len(result["measurement_requirements"]), 1)
                record = result["measurement_requirements"][0]
                self.assertEqual(record["category"], category)
                self.assertEqual(record["unit"], unit)
                self.assertEqual(record["action"], action)
                if category == "phase":
                    self.assertEqual(record["conditions"]["frequency_hz"], 2000.0)


class RequirementScopeRegressionTests(SimpleTestCase):
    def test_prohibition_recommendation_and_conditional_scope(self):
        prohibited = mr.extract_requirements_from_text(
            "Do not measure the voltage gain."
        )
        self.assertEqual(prohibited["measurement_requirements"], [])
        self.assertEqual(prohibited["scope_findings"][0]["scope_kind"], "prohibition")

        recommended = mr.extract_requirements_from_text(
            "It is recommended to measure the input impedance."
        )
        self.assertEqual(recommended["measurement_requirements"], [])
        self.assertTrue(recommended["warnings"])
        self.assertEqual(recommended["scope_findings"][0]["scope_kind"], "recommendation")

        conditional = mr.extract_requirements_from_text(
            "If the output clips, measure the output voltage."
        )
        self.assertEqual(len(conditional["measurement_requirements"]), 1)
        record = conditional["measurement_requirements"][0]
        self.assertEqual(record["category"], "node_voltage")
        self.assertTrue(record["conditional"])
        self.assertFalse(record["auto_applicable"])
        self.assertTrue(record["requires_instructor_confirmation"])
        self.assertIn("output clips", record["condition_text"])
        self.assertEqual(record["scope_kind"], "conditional")
        self.assertEqual(record["confidence"], record["evidence"][0]["confidence"])
        self.assertEqual(record["confidence"], 0.55)
        self.assertEqual(
            record["confidence_profile"]["ambiguous"], 0.55
        )

        turkish = mr.extract_requirements_from_text(
            "Eğer çıkış kırpılırsa gerilim kazancını ölçün."
        )
        self.assertEqual(len(turkish["measurement_requirements"]), 1)
        trecord = turkish["measurement_requirements"][0]
        self.assertTrue(trecord["conditional"])
        self.assertFalse(trecord["auto_applicable"])
        self.assertEqual(trecord["category"], "voltage_gain")

    def test_restriction_optional_and_task_scopes(self):
        normal = mr.extract_requirements_from_text(
            "Measure the maximum output voltage swing."
        )["measurement_requirements"][0]
        self.assertEqual(normal["category"], "output_voltage_swing")
        self.assertTrue(normal["auto_applicable"])
        self.assertFalse(normal["restriction"])

        optional = mr.extract_requirements_from_text(
            "You may replace R1 with 10k."
        )
        self.assertEqual(optional["measurement_requirements"], [])
        self.assertEqual(optional["scope_findings"][0]["scope_kind"], "optional")

        restriction = mr.extract_requirements_from_text("Do not exceed 10 V.")
        self.assertEqual(restriction["measurement_requirements"], [])
        self.assertEqual(restriction["scope_findings"][0]["scope_kind"], "restriction")

        comparison = mr.extract_requirements_from_text(
            "Compare the measured and calculated voltage gain."
        )
        self.assertEqual(comparison["measurement_requirements"], [])
        self.assertEqual(len(comparison["comparison_tasks"]), 1)
        task = comparison["comparison_tasks"][0]
        self.assertFalse(task["auto_applicable"])
        self.assertEqual(task["scope_kind"], "comparison")
        self.assertEqual(task["confidence"], task["evidence"][0]["confidence"])

    def test_all_requirement_records_have_consistent_confidence_profiles(self):
        result = mr.extract_requirements_from_text(
            "Measure the voltage gain at 1 kHz with a 10kΩ load. "
            "Compare the measured and calculated gain. "
            "If the output clips, measure the output voltage."
        )
        for record in (
            result["measurement_requirements"] + result["non_numeric_tasks"]
        ):
            self.assertEqual(
                record["confidence"], record["evidence"][0]["confidence"]
            )
            self.assertEqual(
                record["confidence_profile"]["overall"], record["confidence"]
            )



class RealHandoutRequirementSmokeTests(SimpleTestCase):
    def test_real_local_pdf_requirement_extraction_is_json_safe(self):
        root = Path(__file__).resolve().parents[1] / "tmp" / "input"
        files = [
            root / "newlab" / "4.pdf",
            root / "extra" / "N05.pdf",
            root / "extra" / "N10.pdf",
        ]
        existing = [path for path in files if path.exists()]
        if not existing:
            self.skipTest("optional local handout assets are not present")
        for path in existing:
            with self.subTest(pdf=path.name):
                result = mr.extract_measurement_requirements(path.read_bytes())
                json.dumps({
                    key: value
                    for key, value in result.items()
                    if key != "document_context"
                })
                self.assertEqual(
                    set(result["categories"]), set(mr.REQUIREMENT_CATEGORIES)
                )
                records = (
                    result["measurement_requirements"]
                    + result["non_numeric_tasks"]
                )
                for record in records:
                    self.assertTrue(required_evidence_keys().issubset(record.keys()))
                    self.assertTrue(record["source_text"])
                    self.assertFalse(set(walk_keys(record)) & mr.RESULT_LEAK_KEYS)
                self.assertTrue(
                    all(
                        category in mr.REQUIREMENT_CATEGORIES
                        for category in result["counts"]["by_category"]
                    )
                )
        n05 = root / "extra" / "N05.pdf"
        if n05.exists():
            result = mr.extract_measurement_requirements(n05.read_bytes())
            categories = {
                item["category"] for item in result["measurement_requirements"]
            }
            self.assertIn("voltage_gain", categories)
            self.assertIn("output_voltage_swing", categories)
            self.assertTrue(result["comparison_tasks"])
            self.assertTrue(result["design_tasks"])


class Phase3ScopeAndRequirementRegressionTests(SimpleTestCase):
    def test_turkish_connector_and_frequency_response_requirements(self):
        dc_result = mr.extract_requirements_from_text(
            "Kutuplama noktasını belirleyin."
        )
        self.assertEqual(
            [item["category"] for item in dc_result["measurement_requirements"]],
            ["dc_operating_point"],
        )
        plot_result = mr.extract_requirements_from_text("Frekans yanıtını çizin.")
        self.assertEqual(
            [item["category"] for item in plot_result["measurement_requirements"]],
            ["frequency_response"],
        )

    def test_multi_category_list_with_oxford_comma_and_vsw(self):
        result = mr.extract_requirements_from_text(
            "Measure rin, rout, gm, av, and VSW for this design."
        )
        self.assertEqual(
            sorted(item["category"] for item in result["measurement_requirements"]),
            [
                "input_impedance",
                "output_impedance",
                "output_voltage_swing",
                "voltage_gain",
            ],
        )

    def test_scope_boundaries_for_advice_notes_optional_and_restriction(self):
        cases = (
            ("We advise to keep C1 unchanged.", "recommendation", False),
            ("If desired, change the frequency to 2 kHz.", "optional", False),
            ("Bu adım isteğe bağlıdır.", "optional", False),
            ("You are not required to build and test this circuit.", "optional", False),
            ("No less than 1 kΩ may be used.", "restriction", False),
            (
                "Important Note #2: Two of the BJTs on the IC are matched; consult the data sheet.",
                "warning",
                False,
            ),
            ("Çıkış kırpılırsa frekansı 2 kHz yapın.", "conditional", False),
        )
        for text, expected_kind, expected_auto in cases:
            with self.subTest(text=text):
                scope = scope_engine.analyze_instruction_scope(text)
                self.assertEqual(scope["scope_kind"], expected_kind)
                self.assertEqual(scope["auto_applicable"], expected_auto)
        self.assertEqual(
            scope_engine.analyze_instruction_scope("R1'i 33k yapın.")["scope_kind"],
            "operative",
        )

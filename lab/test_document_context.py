import json
from pathlib import Path

from django.test import SimpleTestCase

from . import document_context as dc


def required_evidence_keys():
    return set(dc.EVIDENCE_FIELDS)


class EvidenceSchemaTests(SimpleTestCase):
    def test_make_evidence_is_json_safe_and_clamped(self):
        item = dc.make_evidence(2, "  Apply 1 kHz 200 mVpp input.  ", "Figure 3", "explicit_instruction", 1.7, None, False)
        self.assertEqual(
            set(dc.EVIDENCE_FIELDS).issubset(item),
            True,
        )
        self.assertEqual(item["source_page"], 2)
        self.assertEqual(item["source_text"], "Apply 1 kHz 200 mVpp input.")
        self.assertEqual(item["figure_ref"], "Figure 3")
        self.assertEqual(item["confidence"], 1.0)
        self.assertFalse(item["requires_instructor_confirmation"])
        json.dumps(item)

    def test_ensure_evidence_fields_fills_missing_top_level_keys(self):
        evidence = [dc.make_evidence(4, "Text", "Figure 2", "figure_caption", 0.8)]
        record = {"value": 10, "evidence": evidence}
        dc.ensure_evidence_fields(record)
        for key in dc.EVIDENCE_FIELDS:
            self.assertIn(key, record)
        self.assertEqual(record["source_page"], 4)
        self.assertEqual(record["figure_ref"], "Figure 2")

    def test_all_resolved_records_expose_evidence_fields(self):
        pages = [
            "Experiment 1: RC Lab\nFigure 1. RC low-pass circuit.\nComponent values for Figure 1\nComponent Value\nR1 10kΩ\nC1 100nF\n",
            "Figure 2. RC high-pass circuit.\nUse the component values from Figure 1 except replace R1 with 4.7kΩ.\n",
        ]
        result = dc.resolve_component_values(pages)
        json.dumps(result)
        for collection in ("circuits", "tables", "associations", "suggestions", "inheritance"):
            for item in result[collection]:
                for key in dc.EVIDENCE_FIELDS:
                    self.assertIn(key, item, (collection, key))
        for evidence in result["associations"][0]["evidence"]:
            for key in dc.EVIDENCE_FIELDS:
                self.assertIn(key, evidence)


class ReferenceAndHeadingTests(SimpleTestCase):
    def test_headings_english_and_turkish(self):
        pages = [
            "Experiment 3: Active Filters\n1. Objective\nText.\n5.1 DC Bias\nA. Low-Pass Filter\n",
            "Deney 4: Filtre Tasarımı\n2. Gereksinimler\nBölüm A: Ölçümler\n",
        ]
        lines, headings = dc._prepare_lines(dc.normalize_pages(pages))
        titles = [(h["number"], h["title"], h["kind"]) for h in headings]
        self.assertIn(("3", "Active Filters", "experiment"), titles)
        self.assertIn(("4", "Filtre Tasarımı", "experiment"), titles)
        self.assertTrue(any(h["kind"] == "section" and h["number"] == "1" for h in headings))
        self.assertTrue(any(h["number"] == "5.1" for h in headings))
        self.assertTrue(any(h["number"] == "A" for h in headings))

    def test_figure_refs_plural_ranges_and_turkish(self):
        refs = dc.find_figure_refs("See Figures 1 and 2, Fig. 3a and Şekil 4.")
        refs_set = {ref["ref"] for ref in refs}
        self.assertIn("Figure 1", refs_set)
        self.assertIn("Figure 2", refs_set)
        self.assertIn("Figure 3(a)", refs_set)
        self.assertIn("Figure 4", refs_set)
        self.assertEqual(dc.figure_parts("Fig. 2(a)"), ("2", "a"))
        self.assertEqual(dc.canonical_figure_ref("2", "a"), "Figure 2(a)")

    def test_figure_definitions_exclude_reference_sentences(self):
        pages = [
            "Experiment 1: Filters\nFigure 1. RC low-pass circuit.\n"
            "Figure 2 shows the output response.\nFigure 3: Sallen-Key filter\n"
            "Figure 4 Component values for Figure 3\n"
        ]
        circuits = dc.extract_figure_definitions(pages)
        refs = [circuit["figure_ref"] for circuit in circuits]
        self.assertEqual(refs, ["Figure 1", "Figure 3"])
        self.assertEqual(circuits[0]["title"], "RC low-pass circuit")
        self.assertEqual(circuits[1]["title"], "Sallen-Key filter")

    def test_caption_title_from_following_line(self):
        pages = ["Figure 2\nCommon-emitter amplifier schematic\n"]
        circuits = dc.extract_figure_definitions(pages)
        self.assertEqual(len(circuits), 1)
        self.assertEqual(circuits[0]["figure_ref"], "Figure 2")
        self.assertEqual(circuits[0]["title"], "Common-emitter amplifier schematic")


class TableExtractionTests(SimpleTestCase):
    def test_component_table_english_and_turkish(self):
        pages = [
            "Experiment 1: Test\nComponent values for Figure 1:\n"
            "Component Value\nR1 10kΩ\nC1 100 nF\nTable 1. Component values for Figure 1.\n",
            "Deney 2: Test\nŞekil 2 için bileşen değerleri:\nBileşen Değerleri\nR1 4k7\nC1 2µ2\n",
        ]
        tables = dc.extract_component_tables(pages)
        self.assertEqual(len(tables), 2)
        values = [
            {row["designator"]: row["value"] for row in table["rows"]}
            for table in tables
        ]
        self.assertEqual(values[0], {"R1": "10k", "C1": "100n"})
        self.assertEqual(values[1], {"R1": "4.7k", "C1": "2.2u"})
        self.assertEqual(tables[0]["table_ref"], "Table 1")
        self.assertEqual(tables[1]["scope_figure_refs"], ["Figure 2"])

    def test_requirement_table_not_parsed_as_component_table(self):
        pages = [
            "Experiment 1: Design\nRequirement Specification\n"
            "Load Resistance 10 Ω\nPower Supply Voltage 12 Vdc\n"
            "Voltage Gain |Av| > 6.0 V/V\n"
        ]
        self.assertEqual(dc.extract_component_tables(pages), [])

    def test_choice_range_and_unit_mismatch_rows_do_not_auto_fill(self):
        pages = [
            "Experiment 2: Design\nFigure 1. RC circuit.\nComponent values for Figure 1\n"
            "Component Value\nR1 choose a value\nC1 1kΩ\nR2 1k-10k\nR3 4.7kΩ or 10kΩ\nR4 10kΩ\n"
        ]
        result = dc.resolve_component_values(pages)
        table = result["tables"][0]
        rows = {row["designator"]: row for row in table["rows"]}
        self.assertEqual(rows["R1"]["status"], "student_choice")
        self.assertEqual(rows["C1"]["status"], "ambiguous")
        self.assertEqual(rows["R2"]["status"], "choice")
        self.assertEqual(rows["R3"]["status"], "choice")
        self.assertEqual(rows["R4"]["status"], "value")
        self.assertEqual(result["component_values"][result["circuits"][0]["key"]], {"R4": "10k"})
        assignments = result["component_assignments"][result["circuits"][0]["key"]]
        self.assertEqual(assignments["R1"]["status"], "student_choice")


class CrossPageResolutionTests(SimpleTestCase):
    def test_explicit_figure_reference_links_page_two_table_to_page_three_circuit(self):
        pages = [
            "Experiment 4: Amplifiers\nComponent values for Figure 3\n"
            "Component Value\nR1 2.2kΩ\nC1 10nF\nTable 2. Component values for Figure 3.\n",
            "Experiment 4: Amplifiers\nFigure 3. Common-source amplifier circuit.\n",
        ]
        result = dc.resolve_component_values(pages)
        key = result["circuits"][0]["key"]
        self.assertEqual(result["component_values"][key], {"R1": "2.2k", "C1": "10n"})
        applied = result["applied_associations"]
        self.assertEqual(len(applied), 1)
        self.assertTrue(applied[0]["auto_applied"])
        self.assertEqual(applied[0]["target_figure_refs"], ["Figure 3"])
        self.assertEqual(applied[0]["source_page"], 1)
        self.assertIn("explicit_figure_reference", applied[0]["evidence_type"])
        self.assertFalse(applied[0]["requires_instructor_confirmation"])

    def test_turkish_explicit_figure_reference_cross_page(self):
        pages = [
            "Deney 5: Filtre\nŞekil 2 için bileşen değerleri\nBileşen Değerleri\nR1 10kΩ\n",
            "Deney 5: Filtre\nŞekil 2. Alçak geçiren filtre devresi.\n",
        ]
        result = dc.resolve_component_values(pages)
        key = result["circuits"][0]["key"]
        self.assertEqual(result["component_values"][key], {"R1": "10k"})
        self.assertTrue(result["applied_associations"][0]["auto_applied"])

    def test_heading_only_match_with_single_circuit_and_proximity_only(self):
        headed = [
            "Experiment 1: RC Lab\nFigure 1. RC circuit.\nComponent Value\nR1 10kΩ\n"
        ]
        result = dc.resolve_component_values(headed)
        self.assertEqual(result["component_values"][result["circuits"][0]["key"]], {"R1": "10k"})
        self.assertTrue(result["applied_associations"])
        # Same page, no shared section heading and no explicit reference: suggestion only.
        unheaded = ["Figure 1. RC circuit.\nComponent Value\nR1 10kΩ\n"]
        result2 = dc.resolve_component_values(unheaded)
        self.assertEqual(result2["component_values"][result2["circuits"][0]["key"]], {})
        self.assertFalse(result2["applied_associations"])
        self.assertTrue(result2["suggestions"])
        self.assertEqual(result2["suggestions"][0]["ambiguity_reason"], "page_proximity_is_not_enough_evidence")
        self.assertLess(result2["suggestions"][0]["confidence"], 0.7)

    def test_section_with_multiple_circuits_stays_ambiguous_suggestion(self):
        pages = [
            "Experiment 1: Two filters\nFigure 1. Low-pass filter.\nFigure 2. High-pass filter.\n"
            "Component Value\nR1 10kΩ\n"
        ]
        result = dc.resolve_component_values(pages)
        self.assertEqual(result["applied_associations"], [])
        self.assertTrue(result["suggestions"])
        for circuit in result["circuits"]:
            self.assertEqual(result["component_values"][circuit["key"]], {})

    def test_repeated_figure_numbers_disambiguated_by_experiment_headings(self):
        pages = [
            "Experiment 1: First lab\nFigure 1. RC circuit.\nComponent values for Figure 1\n"
            "Component Value\nR1 10kΩ\n",
            "Experiment 2: Second lab\nComponent values for Figure 1\nComponent Value\nR1 22kΩ\n"
            "Figure 1. RL circuit.\n",
        ]
        result = dc.resolve_component_values(pages)
        by_page = {circuit["page"]: circuit for circuit in result["circuits"]}
        self.assertEqual(result["component_values"][by_page[1]["key"]], {"R1": "10k"})
        self.assertEqual(result["component_values"][by_page[2]["key"]], {"R1": "22k"})
        self.assertTrue(all(a["auto_applied"] for a in result["applied_associations"]))

    def test_same_designator_in_two_circuits_is_independent(self):
        pages = [
            "Experiment 1: Pair\nFigure 1. First amplifier.\nComponent values for Figure 1\n"
            "Component Value\nR1 10kΩ\n",
            "Figure 2. Second amplifier.\nComponent values for Figure 2\n"
            "Component Value\nR1 47kΩ\n",
        ]
        result = dc.resolve_component_values(pages)
        by_ref = {circuit["figure_ref"]: circuit for circuit in result["circuits"]}
        self.assertEqual(result["component_values"][by_ref["Figure 1"]["key"]], {"R1": "10k"})
        self.assertEqual(result["component_values"][by_ref["Figure 2"]["key"]], {"R1": "47k"})

    def test_conflicting_tables_leave_component_unfilled_and_report_conflict(self):
        pages = [
            "Experiment 1: Test\nFigure 1. RC circuit.\nComponent values for Figure 1\n"
            "Component Value\nR1 10kΩ\n",
            "Component values for Figure 1\nComponent Value\nR1 22kΩ\n",
        ]
        result = dc.resolve_component_values(pages)
        key = result["circuits"][0]["key"]
        self.assertEqual(result["component_values"][key], {})
        self.assertEqual(result["applied_associations"], [])
        self.assertEqual(len(result["conflicts"]), 1)
        conflict = result["conflicts"][0]
        self.assertEqual(set(conflict["candidates"]), {"10k", "22k"})
        self.assertTrue(conflict["requires_instructor_confirmation"])
        self.assertEqual(conflict["figure_ref"], "Figure 1")
        self.assertIn("conflicting", conflict["ambiguity_reason"])

    def test_example_and_answer_tables_are_rejected(self):
        for banner in ("Example answers", "Answer key", "Örnek çözüm", "Cevaplar:"):
            pages = [
                f"Experiment 1: Test\n{banner}\nFigure 1. RC circuit.\n"
                "Component values for Figure 1\nComponent Value\nR1 10kΩ\n"
            ]
            result = dc.resolve_component_values(pages)
            self.assertEqual(result["applied_associations"], [], banner)
            key = result["circuits"][0]["key"]
            self.assertEqual(result["component_values"][key], {}, banner)
            self.assertTrue(result["rejected_tables"], banner)

    def test_missing_referenced_figure_produces_suggestion_not_auto_fill(self):
        pages = [
            "Experiment 1: Test\nComponent values for Figure 3 and Figure 9\nComponent Value\nR1 10kΩ\n",
            "Figure 3. Filter circuit.\n",
        ]
        result = dc.resolve_component_values(pages)
        key = result["circuits"][0]["key"]
        self.assertEqual(result["component_values"][key], {})
        self.assertEqual(result["applied_associations"], [])
        self.assertTrue(result["suggestions"])
        self.assertIn("referenced_figure_not_found", result["suggestions"][0]["ambiguity_reason"])

    def test_explicit_table_reference_in_circuit_context(self):
        pages = [
            "Experiment 2: Filter\nFigure 2. Sallen-Key filter. Use the values in Table 4.\n",
            "Table 4. Component values.\nComponent Value\nR1 10kΩ\nC1 10nF\n",
        ]
        result = dc.resolve_component_values(pages)
        key = result["circuits"][0]["key"]
        self.assertEqual(result["component_values"][key], {"R1": "10k", "C1": "10n"})
        table_refs = [
            ev for ev in result["applied_associations"][0]["evidence"]
            if ev["evidence_type"] == "explicit_table_reference"
        ]
        self.assertTrue(table_refs)

    def test_qualified_rows_route_common_source_and_common_drain(self):
        pages = [
            "Experiment 6: MOSFETs\n5. Prelab Design Project\nComponent Value\n"
            "Ri 150Ω\nFor CS Chi2: 100pF\nFor CD Chi2: 0.022uf\nCbyp 0.1uF or 0.047uF\n"
            "Table 3. Fixed component values.\n",
            "Figure 1. Common-source amplifier circuit.\nFigure 2. Common-drain amplifier circuit.\n",
        ]
        result = dc.resolve_component_values(pages)
        by_ref = {circuit["figure_ref"]: circuit for circuit in result["circuits"]}
        self.assertEqual(
            result["component_values"][by_ref["Figure 1"]["key"]],
            {"Ri": "150", "Chi2": "100p"},
        )
        self.assertEqual(
            result["component_values"][by_ref["Figure 2"]["key"]],
            {"Ri": "150", "Chi2": "0.022u"},
        )
        # Cbyp options remain choice rows and are not in safe component_values.
        self.assertNotIn("Cbyp", result["component_values"][by_ref["Figure 1"]["key"]])

    def test_provided_circuit_metadata_is_merged_and_resolved(self):
        pages = [
            "Experiment 3: Test\nComponent values for Figure 3\nComponent Value\nR1 4.7kΩ\n"
        ]
        provided = [
            {
                "key": "ckt-3",
                "page": 2,
                "figure": "Figure 3",
                "title": "External extractor circuit",
            }
        ]
        result = dc.resolve_component_values(pages, circuits=provided)
        key = result["circuits"][0]["key"]
        self.assertEqual(key, "ckt-3")
        self.assertEqual(result["component_values"][key], {"R1": "4.7k"})


class InheritanceTests(SimpleTestCase):
    def test_inherit_previous_values_except_replaced_components(self):
        pages = [
            "Experiment 1: BJT amplifier\nFigure 1. Common-emitter amplifier.\n"
            "Component values for Figure 1\nComponent Value\nR1 10kΩ\nR2 4.7kΩ\nC1 100nF\n",
            "Figure 2. Modified common-emitter amplifier.\n"
            "Use the component values from Figure 1 except replace R1 with 4.7kΩ and C1 with 220nF.\n",
        ]
        result = dc.resolve_component_values(pages)
        by_ref = {circuit["figure_ref"]: circuit for circuit in result["circuits"]}
        self.assertEqual(
            result["component_values"][by_ref["Figure 2"]["key"]],
            {"R1": "4.7k", "R2": "4.7k", "C1": "220n"},
        )
        self.assertEqual(result["conflicts"], [])
        directive = result["inheritance"][0]
        self.assertTrue(directive["auto_applied"])
        self.assertEqual(directive["target_figure_ref"], "Figure 2")
        self.assertEqual(directive["source_figure_ref"], "Figure 1")
        self.assertEqual(directive["overrides"][0]["component"], "R1")

    def test_inherit_previous_circuit_phrase(self):
        pages = [
            "Experiment 2: Test\nFigure 1. Amplifier A.\nComponent values for Figure 1\n"
            "Component Value\nR1 10kΩ\nC1 100nF\n",
            "Figure 2. Amplifier B.\nUse the same component values as the previous circuit.\n",
        ]
        result = dc.resolve_component_values(pages)
        by_ref = {circuit["figure_ref"]: circuit for circuit in result["circuits"]}
        self.assertEqual(
            result["component_values"][by_ref["Figure 2"]["key"]],
            {"R1": "10k", "C1": "100n"},
        )
        self.assertTrue(result["inheritance"][0]["auto_applied"])

    def test_inheritance_conflict_with_direct_table_stays_unfilled(self):
        pages = [
            "Experiment 1: Test\nFigure 1. Base amplifier.\nComponent values for Figure 1\n"
            "Component Value\nR1 10kΩ\n",
            "Component values for Figure 2\nComponent Value\nR1 22kΩ\n"
            "Figure 2. Modified amplifier.\nUse the values from Figure 1.\n",
        ]
        result = dc.resolve_component_values(pages)
        by_ref = {circuit["figure_ref"]: circuit for circuit in result["circuits"]}
        self.assertEqual(result["component_values"][by_ref["Figure 2"]["key"]], {})
        self.assertTrue(result["conflicts"])
        self.assertEqual(set(result["conflicts"][0]["candidates"]), {"10k", "22k"})

    def test_real_local_pdf_newlab_4_fixed_table(self):
        pdf = Path(__file__).resolve().parents[1] / "tmp" / "input" / "newlab" / "4.pdf"
        if not pdf.exists():
            self.skipTest("optional local handout asset is not present")
        result = dc.resolve_component_values(pdf.read_bytes())
        self.assertTrue(result["tables"])
        values = result["component_values"]
        self.assertTrue(any(item.get("Ri") == "150" for item in values.values()))
        # The alternative Cbyp options and the cross-page Figure 2 Ri value are not auto-filled.
        for item in values.values():
            self.assertNotIn("Cbyp", item)
        self.assertFalse(any(item.get("Ri") == "150" for key, item in values.items() if "p4" in key))

    def test_real_local_pdf_extra_n05_qualified_rows(self):
        pdf = Path(__file__).resolve().parents[1] / "tmp" / "input" / "extra" / "N05.pdf"
        if not pdf.exists():
            self.skipTest("optional local handout asset is not present")
        result = dc.resolve_component_values(pdf.read_bytes())
        by_ref = {circuit["figure_ref"]: circuit for circuit in result["circuits"]}
        self.assertEqual(result["component_values"][by_ref["Figure 1"]["key"]].get("Chi2"), "100p")
        self.assertEqual(result["component_values"][by_ref["Figure 2"]["key"]].get("Chi2"), "0.022u")
        self.assertEqual(result["component_values"][by_ref["Figure 1"]["key"]].get("Ri"), "150")


class DuplicateRowConflictTests(SimpleTestCase):
    def test_duplicate_fixed_rows_in_one_table_do_not_last_row_win(self):
        pages = [
            "Experiment 1: Test\nFigure 1. RC circuit.\n"
            "Component values for Figure 1\nComponent Value\n"
            "R1 10kΩ\nR1 22kΩ\n"
        ]
        result = dc.resolve_component_values(pages)
        key = result["circuits"][0]["key"]
        self.assertEqual(result["component_values"][key], {})
        self.assertEqual(result["applied_associations"], [])
        suggestion = next(
            item
            for item in result["suggestions"]
            if item.get("ambiguity_reason") == "conflicting_values_inside_table"
        )
        assignment = suggestion["component_assignments"][key]["R1"]
        self.assertEqual(assignment["status"], "conflict")
        self.assertEqual(assignment["candidates"], ["10k", "22k"])


class StructuralHeadingTests(SimpleTestCase):
    def test_experiment_heading_requires_number_or_separator(self):
        pages = [
            "Experiment 1: BJT Amplifier\n"
            "Figure 1. Common-emitter amplifier.\n"
            "lab is intended as a design project and not as a step-by-step guide.\n"
        ]
        units, headings, _tables, _lines = dc.extract_units(pages)
        experiment_titles = [
            heading["title"] for heading in headings if heading["kind"] == "experiment"
        ]
        self.assertEqual(experiment_titles, ["BJT Amplifier"])
        self.assertFalse(
            any(
                "intended as a design project" in heading["title"]
                for heading in headings
            )
        )
        self.assertTrue(
            any("intended as a design project" in unit["text"] for unit in units)
        )


class Phase3ConfidenceConsistencyTests(SimpleTestCase):
    def test_applied_association_has_profile_and_synced_confidence(self):
        pages = [
            "Experiment 1: RC filter\n"
            "Figure 1. RC low-pass filter.\n"
            "Table 1. Component values for Figure 1\n"
            "Component Value\n"
            "R1 10kΩ\n"
            "C1 100nF\n"
        ]
        result = dc.resolve_component_values(pages)
        self.assertTrue(result["applied_associations"])
        for association in result["applied_associations"] + result["associations"]:
            evidence = association["evidence"]
            self.assertTrue(evidence)
            self.assertEqual(association["confidence"], evidence[0]["confidence"])
            self.assertIsInstance(association["confidence_profile"], dict)
            self.assertEqual(
                association["confidence_profile"]["overall"],
                association["confidence"],
            )
            for key in ("explicit", "derived", "ambiguous", "conflicting"):
                self.assertIn(key, association["confidence_profile"])
        json.dumps(result)

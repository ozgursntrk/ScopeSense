import copy
import json

from django.test import SimpleTestCase

from . import document_context as dc
from . import measurement_requirements as mr
from . import semantic_bridge as bridge


def required_evidence_keys():
    return set(dc.EVIDENCE_FIELDS)


def walk_items(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from walk_items(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_items(item)


class SemanticBridgeTests(SimpleTestCase):
    PAGES = [
        "Experiment 1: RC filter\n"
        "Figure 1. RC low-pass filter.\n"
        "Component values for Figure 1\n"
        "Component Value\n"
        "R1 10kΩ\n"
        "C1 100nF\n"
        "1. Construct the circuit in Figure 1.\n"
        "2. Apply a 1 kHz sine wave at 200 mVpp.\n"
        "3. Measure the output voltage.\n"
        "4. Discuss the loading effect.\n"
        "5. If the output clips, replace R1 with 33kΩ.\n"
        "6. Same circuit as before; use the values calculated in prelab to replace C1.\n"
    ]

    def handout(self):
        return {
            "method": "offline synthetic",
            "pages": list(self.PAGES),
            "source": "\n".join(self.PAGES),
            "warnings": ["Handout-level warning."],
            "steps": [{"title": "Construct Figure 1", "page": 1, "circuit": 1}],
            "circuits": [
                {
                    "title": "Figure 1 RC",
                    "figure": "Figure 1",
                    "page": 1,
                    "config": {
                        "frequency": 1000,
                        "amplitude": 0.2,
                        "waveform": "sine",
                    },
                    "netlist": "V1 in 0 0\nR1 in out 10k\nC1 out 0 100n",
                    "variants": [{"label": "R1 doubled", "values": {"R1": "20k"}}],
                    "warnings": ["Circuit-level warning."],
                    "questions": [
                        {
                            "text": "Compute the gain",
                            "metric": "gain",
                            "solution": "SENTINEL_SOLUTION_TEXT",
                            "hint1": "SENTINEL_HINT_TEXT",
                        }
                    ],
                    "readings": [
                        {
                            "metric": "gain",
                            "frequency": 1000,
                            "expected": "SENTINEL_EXPECTED_READING",
                        }
                    ],
                    "simulation": {
                        "gain": 98765.4321,
                        "vpp": 12345.6789,
                    },
                    "comparisons": [{"label": "x", "gain": 55555.4444}],
                    "ok": True,
                }
            ],
        }

    def graph(self):
        return {
            "nodes": [{"id": "R1", "value": "10k"}, {"id": "C1", "value": "100n"}],
            "edges": [["R1", "C1"]],
            "meta": {
                "status": "review",
                "expected_answer": "SENTINEL_GRAPH_ANSWER",
                "solution": "SENTINEL_GRAPH_SOLUTION",
                "numeric_answer": 77777.1111,
            },
        }

    def test_payload_fields_copies_and_no_answer_leak(self):
        handout = self.handout()
        graph = self.graph()
        handout_before = copy.deepcopy(handout)
        graph_before = copy.deepcopy(graph)
        payload = bridge.build_semantic_payload(
            source=self.PAGES, handout=handout, graph=graph
        )
        # Original inputs are never mutated.
        self.assertEqual(handout, handout_before)
        self.assertEqual(graph, graph_before)
        self.assertEqual(payload["kind"], "semantic_bridge_payload")
        self.assertFalse(payload["expected_answers_included"])
        self.assertFalse(payload["instructor_review"]["auto_applied_to_source"])
        self.assertTrue(payload["instructor_review"]["requires_confirmation"])
        self.assertEqual(payload["source_snapshot"]["handout"]["method"], "offline synthetic")
        self.assertFalse(payload["source_snapshot"]["graph_mutated"])
        self.assertEqual(
            payload["source_snapshot"]["graph"]["nodes"],
            graph_before["nodes"],
        )
        self.assertNotIn(
            "expected_answer", payload["source_snapshot"]["graph"].get("meta", {})
        )
        self.assertNotIn(
            "solution", payload["source_snapshot"]["graph"].get("meta", {})
        )
        # No expected answers, solutions, hints or simulation results leak.
        dumped = json.dumps(payload)
        for sentinel in (
            "SENTINEL_SOLUTION_TEXT",
            "SENTINEL_HINT_TEXT",
            "SENTINEL_EXPECTED_READING",
            "98765.4321",
            "12345.6789",
            "55555.4444",
            "SENTINEL_GRAPH_ANSWER",
            "SENTINEL_GRAPH_SOLUTION",
            "77777.1111",
        ):
            self.assertNotIn(sentinel, dumped)
        forbidden = set(mr.RESULT_LEAK_KEYS) | {
            "solution",
            "solutions",
            "answer",
            "answers",
            "expected_answer",
            "expected_answers",
            "expected_value",
            "simulation",
            "comparisons",
            "questions",
            "hint1",
            "hint2",
        }
        for item in walk_items(payload):
            for key in item:
                self.assertNotIn(str(key).lower(), forbidden)
        # Every semantic list and count is present and JSON serializable.
        required_keys = (
            "component_value_suggestions",
            "source_configuration_suggestions",
            "experiment_sections",
            "experiment_variants",
            "sequential_measurement_steps",
            "measurement_requirements",
            "non_numeric_tasks",
            "discussion_tasks",
            "explicit_warnings",
            "unresolved_dependencies",
            "evidence_references",
            "instructor_review",
            "source_snapshot",
        )
        for key in required_keys:
            self.assertIn(key, payload)
        counts = payload["counts"]
        for key in required_keys[:-2]:
            self.assertEqual(counts[key], len(payload[key]))
        self.assertTrue(payload["component_value_suggestions"])
        self.assertTrue(payload["source_configuration_suggestions"])
        self.assertTrue(payload["experiment_sections"])
        self.assertTrue(payload["experiment_variants"])
        self.assertTrue(payload["sequential_measurement_steps"])
        self.assertTrue(payload["measurement_requirements"])
        self.assertTrue(payload["discussion_tasks"])
        self.assertTrue(payload["explicit_warnings"])
        self.assertTrue(payload["unresolved_dependencies"])
        self.assertTrue(payload["evidence_references"])
        json.dumps(payload)

    def test_component_config_variant_and_section_suggestions_are_not_auto_applied(self):
        handout = self.handout()
        graph = self.graph()
        payload = bridge.build_semantic_payload(
            source=self.PAGES, handout=handout, graph=graph
        )
        components = payload["component_value_suggestions"]
        by_designator = {item["designator"]: item for item in components}
        self.assertEqual(by_designator["R1"]["value"], "10k")
        self.assertEqual(by_designator["C1"]["value"], "100n")
        self.assertEqual(by_designator["R1"]["figure_ref"], "Figure 1")
        for item in components:
            self.assertFalse(item["auto_applied"])
            self.assertTrue(required_evidence_keys().issubset(item.keys()))
            self.assertTrue(item["evidence"])
            json.dumps(item)

        configs = payload["source_configuration_suggestions"]
        origins = {item["origin"] for item in configs}
        self.assertIn("signal_setting_instruction", origins)
        self.assertIn("sequential_final_state", origins)
        self.assertIn("handout_config_snapshot", origins)
        for item in configs:
            self.assertFalse(item["auto_applied"])
            self.assertTrue(item["settings"])
            self.assertTrue(item["evidence"])
            self.assertTrue(required_evidence_keys().issubset(item.keys()))
        signal_config = next(
            item for item in configs if item["origin"] == "signal_setting_instruction"
        )
        self.assertEqual(signal_config["settings"]["frequency_hz"], 1000.0)
        handout_config = next(
            item for item in configs if item["origin"] == "handout_config_snapshot"
        )
        self.assertEqual(handout_config["figure_ref"], "Figure 1")
        self.assertEqual(handout_config["settings"]["frequency"], 1000)

        sections = payload["experiment_sections"]
        self.assertEqual(sections[0]["figure_ref"], "Figure 1")
        self.assertTrue(sections[0]["step_numbers"])
        self.assertTrue(sections[0]["steps"])
        self.assertTrue(sections[0]["component_value_suggestions"])
        self.assertTrue(sections[0]["variants"])
        self.assertTrue(required_evidence_keys().issubset(sections[0].keys()))

        variants = payload["experiment_variants"]
        self.assertTrue(variants)
        for item in variants:
            self.assertFalse(item["auto_applied"])
            self.assertFalse(item["applied_by_bridge"])
            self.assertTrue(item["evidence"])
            if item.get("status") != "explicit":
                self.assertFalse(item["auto_applicable"])
        # Conditional branch from the sequence remains a non-applied branch.
        conditional_step = next(
            step
            for step in payload["sequential_measurement_steps"]
            if step.get("conditional_branches")
        )
        self.assertTrue(conditional_step["instructor_confirmation"])
        branch = conditional_step["conditional_branches"][0]
        self.assertFalse(branch["applied"])
        self.assertFalse(branch["auto_applicable"])
        self.assertIn("output clips", branch["condition_text"])
        self.assertFalse(branch["electrical_modifications"][0]["auto_applicable"])
        # Conditional variant (if extracted) is not auto-applied.
        conditional_variants = [
            item for item in variants if item.get("status") == "conditional"
        ]
        for item in conditional_variants:
            self.assertFalse(item["auto_applicable"])
            self.assertTrue(item["conditional"])

    def test_sequential_steps_tasks_warnings_and_unresolved_dependencies(self):
        payload = bridge.build_semantic_payload(
            source=self.PAGES, handout=self.handout(), graph=self.graph()
        )
        steps = payload["sequential_measurement_steps"]
        self.assertEqual(len(steps), 6)
        step3 = next(step for step in steps if step["step"] == 3)
        self.assertTrue(step3["measurement_requirements"])
        self.assertEqual(
            step3["measurement_requirements"][0]["category"], "node_voltage"
        )
        self.assertTrue(required_evidence_keys().issubset(step3.keys()))
        self.assertEqual(step3["confidence"], step3["evidence"][0]["confidence"])
        self.assertEqual(step3["state"]["source_parameters"], step3["source_parameters"])

        discussion = payload["discussion_tasks"]
        self.assertTrue(
            any(
                "loading effect" in str(task.get("source_text") or "").lower()
                for task in discussion
            )
        )
        self.assertTrue(
            any(
                task["task_kind"] == "discussion"
                for task in payload["non_numeric_tasks"]
            )
        )
        self.assertEqual(payload["non_numeric_discussion_tasks"], discussion)
        for task in payload["non_numeric_tasks"]:
            self.assertFalse(task["auto_applied"])
            self.assertTrue(required_evidence_keys().issubset(task.keys()))
            self.assertTrue(task["evidence"])

        warning_texts = [
            str(item.get("text") or "") for item in payload["explicit_warnings"]
        ]
        self.assertTrue(any("Handout-level warning" in text for text in warning_texts))
        self.assertTrue(any("Circuit-level warning" in text for text in warning_texts))
        for warning in payload["explicit_warnings"]:
            self.assertTrue(required_evidence_keys().issubset(warning.keys()))
            self.assertTrue(warning["evidence"])

        unresolved = payload["unresolved_dependencies"]
        self.assertTrue(
            any(
                item.get("type") == "prelab_value_dependency"
                or item.get("ambiguity_reason") == "prelab_value_dependency"
                for item in unresolved
            )
        )
        self.assertTrue(
            any(
                item.get("action_type") == "replace_component"
                and item.get("value") is None
                and item.get("applied") is False
                for item in unresolved
            )
        )
        for item in unresolved:
            self.assertFalse(item.get("auto_applied", False))
            self.assertTrue(required_evidence_keys().issubset(item.keys()))
            self.assertTrue(item["evidence"])
        # No prelab numeric value was fabricated in active component state.
        c1_step = next(step for step in steps if step["step"] == 6)
        self.assertEqual(c1_step["active_components"]["C1"], "100n")

    def test_evidence_references_cover_outputs(self):
        payload = bridge.build_semantic_payload(
            source=self.PAGES, handout=self.handout(), graph=self.graph()
        )
        refs = payload["evidence_references"]
        self.assertTrue(refs)
        required = required_evidence_keys()
        for reference in refs:
            self.assertTrue(required.issubset(reference.keys()))
            self.assertIn("reference_id", reference)
            self.assertIn("owner_kind", reference)
            self.assertIn("owner_id", reference)
        owner_kinds = {reference["owner_kind"] for reference in refs}
        self.assertIn("component_value_suggestions", owner_kinds)
        self.assertIn("source_configuration_suggestions", owner_kinds)
        self.assertIn("experiment_sections", owner_kinds)
        self.assertIn("experiment_variants", owner_kinds)
        self.assertIn("sequential_measurement_steps", owner_kinds)
        self.assertIn("measurement_requirements", owner_kinds)
        self.assertIn("non_numeric_tasks", owner_kinds)
        self.assertIn("explicit_warnings", owner_kinds)
        self.assertIn("unresolved_dependencies", owner_kinds)
        ids = [reference["reference_id"] for reference in refs]
        self.assertEqual(len(ids), len(set(ids)))
        json.dumps(refs)

    def test_ambiguous_component_suggestion_stays_unapplied(self):
        pages = ["Figure 1. RC circuit.\nComponent Value\nR1 10kΩ\n"]
        handout = {"method": "offline", "pages": pages, "circuits": []}
        payload = bridge.build_semantic_payload(
            source=pages, handout=handout, graph={"nodes": []}
        )
        suggestions = payload["component_value_suggestions"]
        self.assertTrue(suggestions)
        self.assertTrue(
            all(item["auto_applied"] is False for item in suggestions)
        )
        self.assertTrue(
            any(
                item.get("requires_instructor_confirmation")
                and item.get("designator") == "R1"
                for item in suggestions
            )
        )
        self.assertEqual(payload["source_snapshot"]["graph"], {"nodes": []})

    def test_handout_only_fallback_and_aliases(self):
        handout = {
            "method": "offline handout only",
            "warnings": ["Review circuit values."],
            "circuits": [
                {
                    "title": "Handout Circuit",
                    "figure": "Fig. 4",
                    "page": 2,
                    "config": {"frequency": 500, "amplitude": 1},
                    "variants": [
                        {"label": "R1 varied", "values": {"R1": "22k"}}
                    ],
                    "questions": [
                        {"text": "Q", "solution": "HANDOUT_ONLY_SOLUTION"}
                    ],
                }
            ],
        }
        payload = bridge.build_semantic_payload(
            handout=handout, graph={"nodes": [{"id": "R1", "value": "10k"}]}
        )
        self.assertEqual(payload["page_count"], 0)
        self.assertTrue(payload["source_configuration_suggestions"])
        config = payload["source_configuration_suggestions"][0]
        self.assertEqual(config["origin"], "handout_config_snapshot")
        self.assertFalse(config["auto_applied"])
        self.assertTrue(payload["experiment_sections"])
        self.assertEqual(payload["experiment_sections"][0]["figure_ref"], "Fig. 4")
        variants = payload["experiment_variants"]
        self.assertTrue(variants)
        self.assertFalse(variants[0]["auto_applied"])
        self.assertFalse(variants[0]["auto_applicable"])
        self.assertTrue(variants[0]["requires_instructor_confirmation"])
        self.assertIn("explicit_warnings", payload)
        self.assertTrue(payload["explicit_warnings"])
        dumped = json.dumps(payload)
        self.assertNotIn("HANDOUT_ONLY_SOLUTION", dumped)
        self.assertFalse(payload["expected_answers_included"])
        # Alias entry points produce the same contract.
        for alias in (
            bridge.enrich_semantic_payload,
            bridge.build_bridge_payload,
            bridge.bridge_local_handout,
            bridge.enrich_local_handout,
            bridge.semantic_bridge_payload,
        ):
            alias_payload = alias(handout=handout)
            self.assertEqual(alias_payload["kind"], "semantic_bridge_payload")
            self.assertFalse(alias_payload["instructor_review"]["auto_applied_to_source"])

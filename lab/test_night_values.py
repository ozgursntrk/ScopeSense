from django.test import SimpleTestCase

from . import value_evidence as v
from . import vector_engine as ve


def label(index, text, bbox):
    return {"id": index, "text": text, "bbox": tuple(float(v) for v in bbox)}


def component(kind, bbox=(0, 0, 20, 6), **extra):
    item = {
        "kind": kind,
        "bbox": tuple(float(v) for v in bbox),
        "pins": [
            {"name": "a", "point": (bbox[0], bbox[1])},
            {"name": "b", "point": (bbox[2], bbox[3])},
        ],
    }
    item.update(extra)
    return item


def stroke(sid, points, *, closed=False, filled=False, stroked=True, width=1.0):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return {
        "id": sid,
        "points": tuple((float(x), float(y)) for x, y in points),
        "closed": closed,
        "curved": False,
        "filled": filled,
        "stroked": stroked,
        "stroke": (0, 0, 0, 255) if stroked else None,
        "fill": (0, 0, 0, 255) if filled else None,
        "width": width,
        "bbox": (min(xs), min(ys), max(xs), max(ys)),
    }


def fig_geometry(ox, oy, val1=None, val2=None, *, start_id=0):
    # Two horizontal zigzag resistors joined by a wire.  Coordinates are in
    # the same convention as the vector engine page-space tests.
    z1 = [(ox + x, oy + y) for x, y in [(0, 0), (5, 5), (10, -5), (15, 5), (20, -5), (25, 0)]]
    z2 = [(ox + x, oy + y) for x, y in [(75, 0), (80, 5), (85, -5), (90, 5), (95, -5), (100, 0)]]
    strokes = [
        stroke(start_id, z1),
        stroke(start_id + 1, [(ox + 25, oy), (ox + 75, oy)]),
        stroke(start_id + 2, z2),
    ]
    labels = [
        label(0, "R1", (ox + 8, oy + 8, ox + 16, oy + 14)),
        label(2, "R2", (ox + 80, oy + 8, ox + 88, oy + 14)),
    ]
    if val1 is not None:
        labels.append(label(1, val1, (ox + 4, oy - 14, ox + 20, oy - 8)))
    if val2 is not None:
        labels.append(label(3, val2, (ox + 78, oy - 14, ox + 96, oy - 8)))
    return strokes, labels


def table_labels(x, y, rows, *, header=("Component", "Value"), start_id=100, context=()):
    rows = list(rows)
    labels = [
        label(start_id, header[0], (x, y + 12, x + 45, y + 20)),
        label(start_id + 1, header[1], (x + 50, y + 12, x + 85, y + 20)),
    ]
    index = start_id + 2
    for row_index, (designator, value) in enumerate(rows):
        yy = y - row_index * 12
        labels.append(label(index, designator, (x + 8, yy, x + 18, yy + 8)))
        labels.append(label(index + 1, value, (x + 50, yy, x + 80, yy + 8)))
        index += 2
    for text, bbox in context:
        labels.append(label(index, text, bbox))
        index += 1
    return labels


class ValueNormalizationTests(SimpleTestCase):
    def test_ohm_and_micro_glyphs(self):
        self.assertEqual(ve._normalize_value("10kΩ", "R"), "10k")
        self.assertEqual(ve._normalize_value("10 k Ω", "R"), "10k")
        self.assertEqual(ve._normalize_value("150 ohms", "R"), "150")
        self.assertEqual(ve._normalize_value("0.1µF", "C"), "0.1u")
        self.assertEqual(ve._normalize_value("0.1μF", "C"), "0.1u")
        self.assertEqual(ve._normalize_value("100 nF", "C"), "100n")
        self.assertEqual(ve._normalize_value("4.7mH", "L"), "4.7m")

    def test_kilo_mega_milli_and_spice_meg(self):
        self.assertEqual(ve._normalize_value("1K", "R"), "1k")
        self.assertEqual(ve._normalize_value("1k", "R"), "1k")
        self.assertEqual(ve._normalize_value("1M", "R"), "1meg")
        self.assertEqual(ve._normalize_value("1meg", "R"), "1meg")
        self.assertEqual(ve._normalize_value("1MEGΩ", "R"), "1meg")
        self.assertEqual(ve._normalize_value("1m", "R"), "1m")
        self.assertEqual(ve._normalize_value("1mΩ", "R"), "1m")
        self.assertEqual(ve._normalize_value("2M2", "R"), "2.2meg")
        self.assertEqual(ve._normalize_value("2m2", "R"), "2.2m")

    def test_r_notation_and_units(self):
        self.assertEqual(ve._normalize_value("4k7", "R"), "4.7k")
        self.assertEqual(ve._normalize_value("4K7Ω", "R"), "4.7k")
        self.assertEqual(ve._normalize_value("4R7", "R"), "4.7")
        self.assertEqual(ve._normalize_value("0R05", "R"), "0.05")
        self.assertEqual(ve._normalize_value("2u2", "C"), "2.2u")
        self.assertEqual(ve._normalize_value("4n7", "C"), "4.7n")

    def test_invalid_tokens_are_not_component_values(self):
        for text in ("10V", "5Vdc", "2N7000", "1N914", "1N4001", "R1", "R47", "10Hz", "10%", "R"):
            self.assertIsNone(v.describe_value_token(text), text)
        for text in ("R1", "10V", "2N7000"):
            self.assertIsNone(ve._normalize_value(text, "R"), text)


class LabelJoiningTests(SimpleTestCase):
    def test_split_designator_and_units_preserve_sources(self):
        labels = [
            label(0, "R", (0, 0, 6, 6)),
            label(1, "b", (6.5, 0, 10, 6)),
            label(2, "1", (10.5, 0, 14, 6)),
            label(3, "10", (20, 0, 28, 6)),
            label(4, "k", (33, 0, 36, 6)),
            label(5, "Ω", (36.5, 0, 41, 6)),
        ]
        joined = ve.join_component_labels(labels)
        self.assertEqual([item["text"] for item in joined], ["Rb1", "10kΩ"])
        self.assertEqual(joined[0]["source_ids"], [0, 1, 2])
        self.assertEqual(joined[1]["source_ids"], [3, 4, 5])
        self.assertEqual(joined[1]["bbox"], (20.0, 0.0, 41.0, 6.0))

    def test_micro_fragments_and_prose_not_swallowed(self):
        labels = [
            label(0, "0.1", (0, 0, 10, 6)),
            label(1, "µ", (13, 0, 17, 6)),
            label(2, "F", (17.5, 0, 20, 6)),
            label(3, "Resistor", (40, 0, 80, 10)),
            label(4, "R1", (84, 0, 92, 10)),
            label(5, "In", (100, 0, 108, 10)),
            label(6, "the", (110, 0, 124, 10)),
        ]
        texts = [item["text"] for item in ve.join_component_labels(labels)]
        self.assertIn("0.1µF", texts)
        self.assertIn("Resistor", texts)
        self.assertIn("R1", texts)
        self.assertIn("In", texts)
        self.assertIn("the", texts)
        self.assertNotIn("ResistorR1", texts)
        self.assertNotIn("Inthe", texts)

    def test_complete_designator_does_not_absorb_value_or_model(self):
        labels = [label(0, "R1", (0, 0, 8, 6)), label(1, "10k", (8.5, 0, 20, 6))]
        self.assertEqual([i["text"] for i in ve.join_component_labels(labels)], ["R1", "10k"])
        model = [label(0, "2", (0, 0, 4, 6)), label(1, "N", (4.5, 0, 8, 6)), label(2, "7000", (8.5, 0, 20, 6))]
        self.assertEqual([i["text"] for i in ve.join_component_labels(model)], ["2N7000"])


class AdjacentValueTests(SimpleTestCase):
    def attach_one(self, kind, labels, bbox=(0, 0, 20, 6)):
        comps = [component(kind, bbox)]
        ve.attach_component_labels(comps, labels)
        return comps[0]

    def test_ohm_and_micro_fragments_resolve_unique_nearest(self):
        comp = self.attach_one(
            "R",
            [
                label(0, "R1", (6, 8, 12, 14)),
                label(1, "10", (4, 8, 11, 14)),
                label(2, "k", (15, 8, 18, 14)),
                label(3, "Ω", (18.5, 8, 22, 14)),
            ],
        )
        self.assertEqual(comp["_printed_value"], "10k")
        self.assertEqual(comp["_printed_id"], "R1")
        evidence = comp["_value_evidence"][0]
        self.assertEqual(evidence["kind"], "printed_value")
        self.assertEqual(evidence["source_ids"], [1, 2, 3])
        cap = self.attach_one(
            "C",
            [label(0, "C1", (6, 8, 12, 14)), label(1, "0.1µF", (2, 8, 20, 14))],
        )
        self.assertEqual(cap["_printed_value"], "0.1u")

    def test_r_notation_and_case_prefixed_values(self):
        for text, expected in [("4k7", "4.7k"), ("4R7", "4.7"), ("1M", "1meg"), ("1m", "1m"), ("1meg", "1meg")]:
            comp = self.attach_one(
                "R",
                [label(0, "R1", (6, 8, 12, 14)), label(1, text, (4, 8, 18, 14))],
            )
            self.assertEqual(comp["_printed_value"], expected, text)

    def test_vertical_rotated_component_label_association(self):
        comp = self.attach_one(
            "R",
            [label(0, "R1", (8, 6, 14, 18)), label(1, "4.7kΩ", (8, 20, 24, 26))],
            bbox=(0, 0, 6, 24),
        )
        self.assertEqual(comp["_printed_value"], "4.7k")

    def test_conflicting_nearby_labels_stay_unknown_and_ambiguous(self):
        comps = [component("R")]
        labels = [
            label(0, "R1", (6, 8, 12, 14)),
            label(1, "10k", (4, 8, 14, 14)),
            label(2, "22k", (4, 16, 14, 22)),
        ]
        ve.attach_component_labels(comps, labels)
        comp = comps[0]
        self.assertIsNone(comp["_printed_value"])
        self.assertTrue(comp.get("_ambiguous_value"))
        self.assertEqual({claim["value"] for claim in comp["_value_claims"]}, {"10k", "22k"})

    def test_tie_between_two_components_leaves_both_unknown(self):
        comps = [component("R", (0, 0, 20, 6)), component("R", (40, 0, 60, 6))]
        labels = [label(0, "10k", (25, 2, 35, 8))]
        ve.attach_component_labels(comps, labels)
        self.assertEqual([c["_printed_value"] for c in comps], [None, None])

    def test_bare_numbers_voltages_and_designators_rejected(self):
        for text in ("150", "10V", "R1"):
            comp = self.attach_one(
                "R",
                [label(0, "R1", (6, 8, 12, 14)), label(1, text, (4, 8, 18, 14))],
            )
            self.assertIsNone(comp["_printed_value"], text)

    def test_student_choice_without_printed_value_stays_unknown(self):
        comp = self.attach_one("R", [label(0, "R1", (6, 8, 12, 14))])
        self.assertIsNone(comp["_printed_value"])
        self.assertFalse(comp.get("_ambiguous_value"))


class LocalTableAssociationTests(SimpleTestCase):
    def attach_table(self, comp, labels):
        comps = [comp]
        ve.attach_component_labels(comps, labels)
        return comps[0]

    def test_local_table_pairs_designator_and_explicit_value(self):
        labels = [label(0, "R1", (6, 8, 12, 14))] + table_labels(0, 55, [("R1", "10k")])
        comp = self.attach_table(component("R"), labels)
        self.assertEqual(comp["_printed_value"], "10k")
        self.assertEqual(comp["_value_evidence"][0]["method"], "table")

    def test_table_with_ohm_fragments_and_unit_header(self):
        labels = [label(0, "Ri", (6, 8, 12, 14))] + table_labels(
            0, 55, [("Ri", "150Ω")]
        )
        comp = self.attach_table(component("R"), labels)
        self.assertEqual(comp["_printed_value"], "150")
        header_labels = [label(0, "C1", (6, 8, 12, 14))] + table_labels(
            0, 55, [("C1", "0.1")], header=("Component", "Capacitance (µF)")
        )
        cap = self.attach_table(component("C"), header_labels)
        self.assertEqual(cap["_printed_value"], "0.1u")
        r_header = [label(0, "R1", (6, 8, 12, 14))] + table_labels(
            0, 55, [("R1", "4.7")], header=("Component", "Resistance (kΩ)")
        )
        resistor = self.attach_table(component("R"), r_header)
        self.assertEqual(resistor["_printed_value"], "4.7k")

    def test_options_and_example_answer_tables_are_not_filled(self):
        options = [label(0, "Cbyp", (2, 8, 18, 14))] + table_labels(
            0, 55, [("Cbyp", "0.1uF or 0.047uF")]
        )
        comp = self.attach_table(component("C"), options)
        self.assertIsNone(comp["_printed_value"])
        example = [label(0, "R1", (6, 8, 12, 14))] + table_labels(
            0,
            55,
            [("R1", "10k")],
            context=[("Example answers", (0, 82, 75, 90))],
        )
        comp = self.attach_table(component("R"), example)
        self.assertIsNone(comp["_printed_value"])

    def test_far_table_and_conflicting_rows_are_not_used(self):
        far = [label(0, "R1", (6, 8, 12, 14))] + table_labels(0, 400, [("R1", "10k")])
        self.assertIsNone(self.attach_table(component("R"), far)["_printed_value"])
        duplicate = [label(0, "R1", (6, 8, 12, 14))] + table_labels(
            0, 55, [("R1", "10k"), ("R1", "22k")]
        )
        comp = self.attach_table(component("R"), duplicate)
        self.assertIsNone(comp["_printed_value"])
        self.assertTrue(comp.get("_ambiguous_value"))

    def test_component_id_alone_and_shared_designator_do_not_fill(self):
        labels = table_labels(0, 55, [("R1", "10k")])
        comp = self.attach_table(component("R", id="R1"), labels)
        self.assertIsNone(comp["_printed_value"])
        comps = [
            component("R", (0, 0, 20, 6)),
            component("R", (60, 0, 80, 6)),
        ]
        shared = [
            label(0, "R1", (6, 8, 12, 14)),
            label(1, "R1", (66, 8, 72, 14)),
        ] + table_labels(0, 120, [("R1", "10k")])
        ve.attach_component_labels(comps, shared)
        self.assertEqual([c["_printed_value"] for c in comps], [None, None])


class TraceIntegrationTests(SimpleTestCase):
    def test_two_diagrams_reusing_r1_keep_independent_values_and_evidence(self):
        a_strokes, a_labels = fig_geometry(40, 100, "10kΩ", "4k7", start_id=0)
        b_strokes, b_labels = fig_geometry(300, 100, "22kΩ", "1M", start_id=3)
        for i, item in enumerate(b_labels):
            item["id"] = 100 + i
        geom = {
            "width": 612,
            "height": 792,
            "strokes": a_strokes + b_strokes,
            "labels": a_labels + b_labels,
            "images": [],
        }
        results, diagnostics = ve.trace_geometry(geom, 1)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(item["ok"] for item in diagnostics))
        values = [
            {c["id"]: c["value"] for c in result["graph"]["components"]}
            for result in results
        ]
        self.assertEqual(values[0], {"R1": "10k", "R2": "4.7k"})
        self.assertEqual(values[1], {"R1": "22k", "R2": "1meg"})
        for result in results:
            components = {c["id"]: c for c in result["graph"]["components"]}
            r1 = components["R1"]
            printed = [e for e in r1["evidence"] if e["kind"] == "printed_value"]
            self.assertTrue(printed)
            self.assertTrue(printed[0]["source_ids"])
            self.assertEqual(printed[0]["fragments"][0]["text"], printed[0]["text"])
            self.assertFalse(any(u.get("component") == "R1" for u in result["graph"]["unknowns"]))
            self.assertIn("R1 ", result["netlist"])
            row = next(line for line in result["netlist"].splitlines() if line.startswith("R1 "))
            self.assertTrue(row.endswith(" " + r1["value"]))

    def test_rotated_zigzag_components_still_retrieve_printed_values(self):
        def rot(points):
            return [(y, x) for x, y in points]
        z1 = rot([(0, 0), (5, 5), (10, -5), (15, 5), (20, -5), (25, 0)])
        z2 = rot([(75, 0), (80, 5), (85, -5), (90, 5), (95, -5), (100, 0)])
        strokes = [stroke(0, z1), stroke(1, rot([(25, 0), (75, 0)])), stroke(2, z2)]
        labels = [
            label(0, "R1", (8, 10, 16, 16)),
            label(1, "4k7Ω", (-26, 9, -8, 15)),
            label(2, "R2", (8, 84, 16, 90)),
            label(3, "2M", (-26, 84, -12, 90)),
        ]
        geom = {"width": 612, "height": 792, "strokes": strokes, "labels": labels, "images": []}
        results, _ = ve.trace_geometry(geom, 1)
        self.assertEqual(len(results), 1)
        values = {c["id"]: c["value"] for c in results[0]["graph"]["components"]}
        self.assertEqual(values, {"R1": "4.7k", "R2": "2meg"})

    def test_missing_and_conflicting_values_agree_across_graph_netlist_and_issues(self):
        from .graph_svg import graph_issues

        strokes, labels = fig_geometry(40, 100)
        geom = {"width": 612, "height": 792, "strokes": strokes, "labels": labels, "images": []}
        results, _ = ve.trace_geometry(geom, 1)
        graph = results[0]["graph"]
        self.assertEqual({c["id"]: c["value"] for c in graph["components"]}, {"R1": "?", "R2": "?"})
        issues = graph_issues(graph)
        self.assertTrue(any(i["kind"] == "missing_value" for i in issues))
        rows = {line.split()[0]: line.split()[-1] for line in results[0]["netlist"].splitlines()}
        self.assertEqual(rows, {"R1": "?", "R2": "?"})

        strokes, labels = fig_geometry(40, 100, "10k", "4k7")
        labels.append(label(50, "22k", (20, 96, 34, 102)))
        geom = {"width": 612, "height": 792, "strokes": strokes, "labels": labels, "images": []}
        results, _ = ve.trace_geometry(geom, 1)
        graph = results[0]["graph"]
        values = {c["id"]: c["value"] for c in graph["components"]}
        self.assertEqual(values, {"R1": "?", "R2": "4.7k"})
        rows = {line.split()[0]: line.split()[-1] for line in results[0]["netlist"].splitlines()}
        self.assertEqual(rows, {"R1": "?", "R2": "4.7k"})
        issues = graph_issues(graph)
        self.assertTrue(any(i.get("component") == "R1" and i["kind"] == "missing_value" for i in issues))
        self.assertTrue(any("conflicting" in i["message"] or "ambiguous" in i["message"] for i in issues))

    def test_local_table_in_trace_does_not_leak_to_reused_designator_in_other_figure(self):
        a_strokes, a_labels = fig_geometry(40, 100, start_id=0)
        b_strokes, b_labels = fig_geometry(300, 100, start_id=3)
        for i, item in enumerate(b_labels):
            item["id"] = 100 + i
        table = table_labels(40, 150, [("R1", "10k")])
        geom = {
            "width": 612,
            "height": 792,
            "strokes": a_strokes + b_strokes,
            "labels": a_labels + b_labels + table,
            "images": [],
        }
        results, _ = ve.trace_geometry(geom, 1)
        self.assertEqual(len(results), 2)
        left = {c["id"]: c for c in results[0]["graph"]["components"]}
        right = {c["id"]: c for c in results[1]["graph"]["components"]}
        self.assertEqual(left["R1"]["value"], "10k")
        self.assertFalse(any(e.get("method") == "adjacent" for e in left["R1"]["evidence"]))
        self.assertEqual(right["R1"]["value"], "?")
        self.assertIn("R1", [u.get("component") for u in results[1]["graph"]["unknowns"]])

    def test_local_pdf_page_fixed_table_values_when_asset_exists(self):
        from pathlib import Path

        from .pdf_geometry import extract

        pdf = Path(__file__).resolve().parents[1] / "tmp" / "input" / "newlab" / "4.pdf"
        if not pdf.exists():
            self.skipTest("optional local handout asset is not present")
        geometry = extract(pdf.read_bytes(), 3)
        results, _ = ve.trace_geometry(geometry, 3)
        components = {
            component["id"]: component
            for result in results
            for component in result["graph"]["components"]
        }
        self.assertEqual(components["Rgen"]["value"], "50")
        self.assertEqual(components["Ri"]["value"], "150")
        self.assertTrue(
            any(e.get("method") == "table" for e in components["Ri"]["evidence"])
        )
        # Cbyp is a student choice among alternatives, not a fixed value.
        self.assertTrue(all(c["value"] == "?" for c in components.values() if c["id"] == "Cbyp"))

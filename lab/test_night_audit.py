"""Regression tests for graph/netlist electrical consistency across edits."""

import copy
from types import SimpleNamespace

from django.contrib.auth.models import User
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from . import circuit_graph as cg
from . import graph_audit, handout, policy
from .models import Experiment

BASE_NET = "V1 in 0 0\nR1 in out 1k\nR2 out 0 1k"
BASE_CONFIG = {
    "source": "V1",
    "output": "out",
    "frequency": 1000,
    "amplitude": 1,
}


def divider_specs(r1="1k", r2="1k"):
    return [
        {
            "id": "V1",
            "kind": "V",
            "value": "0",
            "pins": [("a", "in", (10, 80)), ("b", "0", (10, 10))],
        },
        {
            "id": "R1",
            "kind": "R",
            "value": r1,
            "pins": [("a", "in", (40, 80)), ("b", "out", (100, 80))],
        },
        {
            "id": "R2",
            "kind": "R",
            "value": r2,
            "pins": [("a", "out", (100, 80)), ("b", "0", (100, 10))],
        },
    ]


def rc_specs(r1="1k", c1="100n"):
    return [
        {
            "id": "V1",
            "kind": "V",
            "value": "0",
            "pins": [("a", "in", (10, 80)), ("b", "0", (10, 10))],
        },
        {
            "id": "R1",
            "kind": "R",
            "value": r1,
            "pins": [("a", "in", (40, 80)), ("b", "out", (100, 80))],
        },
        {
            "id": "C1",
            "kind": "C",
            "value": c1,
            "pins": [("a", "out", (100, 80)), ("b", "0", (100, 10))],
        },
    ]


def bjt_specs(model="QNPN"):
    return [
        {
            "id": "V1",
            "kind": "V",
            "value": "15",
            "pins": [("a", "vcc", (10, 140)), ("b", "0", (10, 10))],
        },
        {
            "id": "R1",
            "kind": "R",
            "value": "10k",
            "pins": [("a", "vcc", (40, 140)), ("b", "b", (80, 100))],
        },
        {
            "id": "Q1",
            "kind": "Q",
            "value": model,
            "model": model,
            "pins": [
                ("c", "vcc", (120, 150)),
                ("b", "b", (120, 100)),
                ("e", "0", (120, 30)),
            ],
        },
    ]


def mosfet_specs(model="MN"):
    return [
        {
            "id": "V1",
            "kind": "V",
            "value": "10",
            "pins": [("a", "vdd", (10, 140)), ("b", "0", (10, 10))],
        },
        {
            "id": "R1",
            "kind": "R",
            "value": "2k",
            "pins": [("a", "vdd", (40, 140)), ("b", "d", (80, 120))],
        },
        {
            "id": "M1",
            "kind": "M",
            "value": model,
            "model": model,
            "pins": [
                ("d", "d", (130, 140)),
                ("g", "g", (130, 90)),
                ("s", "0", (130, 30)),
                ("b", "0", (130, 20)),
            ],
        },
        {
            "id": "R2",
            "kind": "R",
            "value": "1k",
            "pins": [("a", "g", (180, 90)), ("b", "0", (180, 20))],
        },
    ]


def opamp_specs():
    return [
        {
            "id": "V1",
            "kind": "V",
            "value": "0",
            "pins": [("a", "in", (10, 140)), ("b", "0", (10, 10))],
        },
        {
            "id": "R1",
            "kind": "R",
            "value": "1k",
            "pins": [("a", "in", (40, 130)), ("b", "minus", (80, 100))],
        },
        {
            "id": "R2",
            "kind": "R",
            "value": "1k",
            "pins": [("a", "minus", (80, 100)), ("b", "out", (120, 130))],
        },
        {
            "id": "E1",
            "kind": "E",
            "value": "100k",
            "pins": [
                ("plus", "0", (160, 60)),
                ("minus", "minus", (160, 100)),
                ("out", "out", (160, 140)),
            ],
        },
    ]


def build_graph(specs, *, rows=True, pinless=False):
    graph = cg.new_graph(
        1,
        300,
        200,
        (0, 0, 280, 180),
        figure="figure-1",
        source={
            "strokes": [
                {"points": [[20, 20], [60, 20]], "closed": False, "stroked": True}
                for _ in range(max(1, len(specs)))
            ]
        },
    )
    for index, spec in enumerate(specs):
        pins = []
        for name, net, point in spec["pins"]:
            pin = {"name": name, "point": point}
            if not pinless:
                pin["net"] = net
            pins.append(pin)
        cg.add_component(
            graph,
            spec["id"],
            spec["kind"],
            pins,
            value=spec.get("value", "?"),
            model=spec.get("model"),
            confidence=0.9,
            evidence=[{"kind": "stroke", "stroke": index}],
        )
    cg.add_wire(graph, [(20, 80), (100, 80)], evidence=[{"kind": "wire-segment", "stroke": 0}])
    cg.add_junction(graph, (100, 80))
    cg.add_label(graph, "R1", (42, 84, 52, 90), role="text")
    if rows:
        try:
            graph["rows"] = cg.graph_to_rows(graph) if not pinless else []
        except (KeyError, TypeError, ValueError):
            graph["rows"] = []
    cg.finalize_graph(graph)
    return graph


def geometry_snapshot(graph):
    return {
        "source": copy.deepcopy(graph.get("source")),
        "figure": copy.deepcopy(graph.get("figure")),
        "wires": copy.deepcopy(graph.get("wires")),
        "junctions": copy.deepcopy(graph.get("junctions")),
        "labels": copy.deepcopy(graph.get("labels")),
        "components": [
            {
                "kind": component.get("kind"),
                "bbox": copy.deepcopy(component.get("bbox")),
                "orientation": component.get("orientation"),
                "evidence": copy.deepcopy(component.get("evidence")),
                "pins": [
                    {
                        "name": pin.get("name"),
                        "point": copy.deepcopy(pin.get("point")),
                    }
                    for pin in component.get("pins", [])
                ],
            }
            for component in graph.get("components", [])
        ],
    }


class GraphAuditUnitTests(SimpleTestCase):
    def test_equivalent_edits_preserve_geometry_without_false_alarms(self):
        graph = build_graph(divider_specs())
        snapshot = geometry_snapshot(graph)
        variants = {
            "reordered rows": "R2 out 0 1k\nV1 in 0 0\nR1 in out 1k",
            "passive reversal": "V1 in 0 0\nR1 out in 1k\nR2 0 out 1k",
            "equivalent SI units": "V1 in 0 0\nR1 in out 1000\nR2 out 0 1000",
            "global node rename": "V1 src 0 0\nR1 src load 1k\nR2 load 0 1k",
            "component rename": "V1 in 0 0\nRA in out 1k\nRB out 0 1k",
        }
        for label, net in variants.items():
            with self.subTest(label=label):
                audit = graph_audit.audit_graph(graph, net)
                self.assertEqual(audit["status"], "compatible")
                self.assertTrue(audit["usable"])
                self.assertEqual(audit["issues"], [])
                self.assertEqual(audit["warnings"], [])
                self.assertEqual(geometry_snapshot(audit["graph"]), snapshot)
                # The input graph must not be mutated by reconciliation.
                self.assertEqual(geometry_snapshot(graph), snapshot)
        # Node/component renames reconcile only the current netlist labels.
        renamed_nodes = graph_audit.audit_graph(
            graph, "V1 src 0 0\nR1 src load 1k\nR2 load 0 1k"
        )["graph"]
        nets = {
            pin["net"]
            for component in renamed_nodes["components"]
            for pin in component["pins"]
        }
        self.assertEqual(nets, {"src", "load", "0"})
        renamed_parts = graph_audit.audit_graph(
            graph, "V1 in 0 0\nRA in out 1k\nRB out 0 1k"
        )["graph"]
        self.assertEqual(
            {component["id"] for component in renamed_parts["components"]},
            {"V1", "RA", "RB"},
        )

    def test_equivalent_si_units_and_model_aliases(self):
        rc = build_graph(rc_specs(r1="1k", c1="100n"))
        audit = graph_audit.audit_graph(
            rc, "V1 in 0 0\nR1 in out 1000\nC1 out 0 0.1u"
        )
        self.assertEqual(audit["status"], "compatible")
        self.assertEqual(audit["issues"], [])

        bjt = build_graph(bjt_specs("QNPN"))
        self.assertEqual(
            graph_audit.audit_graph(
                bjt, "V1 vcc 0 15\nR1 vcc b 10k\nQ1 vcc b 0 2N3904"
            )["status"],
            "compatible",
        )
        mos = build_graph(mosfet_specs("MN"))
        self.assertEqual(
            graph_audit.audit_graph(
                mos, "V1 vdd 0 10\nR1 vdd d 2k\nM1 d g 0 0 2N7000\nR2 g 0 1k"
            )["status"],
            "compatible",
        )
        # Replacing a concrete value with a different one is not equivalent.
        changed = graph_audit.audit_graph(
            rc, "V1 in 0 0\nR1 in out 1000.5\nC1 out 0 0.1u"
        )
        self.assertEqual(changed["status"], "mismatch")

    def test_value_pin_node_device_delete_and_supply_changes_are_flagged(self):
        graph = build_graph(divider_specs())
        cases = [
            ("changed value", BASE_NET.replace("R1 in out 1k", "R1 in out 2k")),
            ("local node rename", BASE_NET.replace("R1 in out", "R1 in n2")),
            (
                "device replacement",
                "V1 in 0 0\nC1 in out 1n\nR2 out 0 1k",
            ),
            ("deleted part", "V1 in 0 0\nR2 out 0 1k"),
            ("added supply", BASE_NET + "\nVCC vcc 0 15"),
            ("wrong connection", BASE_NET.replace("R1 in out", "R1 0 out")),
        ]
        for label, net in cases:
            with self.subTest(label=label):
                audit = graph_audit.audit_graph(graph, net)
                self.assertEqual(audit["status"], "mismatch")
                self.assertFalse(audit["usable"])
                self.assertIsNone(audit["graph"])
                self.assertTrue(audit["issues"])
                self.assertTrue(all(issue["message"] for issue in audit["issues"]))
        value_issue = graph_audit.audit_graph(
            graph, BASE_NET.replace("R1 in out 1k", "R1 in out 2k")
        )["issues"][0]
        self.assertEqual(value_issue["kind"], "value_mismatch")
        self.assertEqual(value_issue["component"], "R1")
        deleted = graph_audit.audit_graph(graph, "V1 in 0 0\nR2 out 0 1k")
        self.assertEqual(
            {issue["component"] for issue in deleted["issues"]}, {"R1"}
        )
        supply = graph_audit.audit_graph(graph, BASE_NET + "\nVCC vcc 0 15")
        self.assertIn("VCC", supply["issues"][0]["message"])
        self.assertEqual(supply["issues"][0]["kind"], "extra_component")

    def test_bjt_mosfet_and_opamp_pin_role_swaps_are_material(self):
        bjt = build_graph(bjt_specs())
        bjt_net = "V1 vcc 0 15\nR1 vcc b 10k\nQ1 vcc b 0 QNPN"
        self.assertEqual(graph_audit.audit_graph(bjt, bjt_net)["status"], "compatible")
        c_e_swapped = graph_audit.audit_graph(
            bjt, "V1 vcc 0 15\nR1 vcc b 10k\nQ1 0 b vcc QNPN"
        )
        self.assertEqual(c_e_swapped["status"], "mismatch")
        self.assertTrue(
            any(
                issue["kind"] == "pin_net_mismatch" and issue["component"] == "Q1"
                for issue in c_e_swapped["issues"]
            )
        )
        b_e_swapped = graph_audit.audit_graph(
            bjt, "V1 vcc 0 15\nR1 vcc b 10k\nQ1 vcc e b QNPN"
        )
        self.assertEqual(b_e_swapped["status"], "mismatch")
        pnp = graph_audit.audit_graph(
            bjt, "V1 vcc 0 15\nR1 vcc b 10k\nQ1 vcc b 0 QPNP"
        )
        self.assertEqual(pnp["status"], "mismatch")
        self.assertTrue(any(issue["kind"] == "value_mismatch" for issue in pnp["issues"]))

        mos = build_graph(mosfet_specs())
        mos_net = "V1 vdd 0 10\nR1 vdd d 2k\nM1 d g 0 0 MN\nR2 g 0 1k"
        self.assertEqual(graph_audit.audit_graph(mos, mos_net)["status"], "compatible")
        for label, net in {
            "drain-source swap": "V1 vdd 0 10\nR1 vdd d 2k\nM1 0 g d 0 MN\nR2 g 0 1k",
            "gate-drain swap": "V1 vdd 0 10\nR1 vdd d 2k\nM1 g d 0 0 MN\nR2 g 0 1k",
            "pmos replacement": "V1 vdd 0 10\nR1 vdd d 2k\nM1 d g 0 0 MP\nR2 g 0 1k",
        }.items():
            with self.subTest(label=label):
                audit = graph_audit.audit_graph(mos, net)
                self.assertEqual(audit["status"], "mismatch")
                self.assertTrue(audit["issues"])

        opamp = build_graph(opamp_specs())
        opamp_net = "V1 in 0 0\nR1 in minus 1k\nR2 minus out 1k\nE1 out 0 0 minus 100k"
        self.assertEqual(graph_audit.audit_graph(opamp, opamp_net)["status"], "compatible")
        input_swap = graph_audit.audit_graph(
            opamp,
            "V1 in 0 0\nR1 in minus 1k\nR2 minus out 1k\nE1 out 0 minus 0 100k",
        )
        self.assertEqual(input_swap["status"], "mismatch")
        self.assertTrue(
            any(issue["component"] == "E1" for issue in input_swap["issues"])
        )
        output_swap = graph_audit.audit_graph(
            opamp,
            "V1 in 0 0\nR1 in minus 1k\nR2 minus out 1k\nE1 minus 0 0 out 100k",
        )
        self.assertEqual(output_swap["status"], "mismatch")
        ref_nonzero = graph_audit.audit_graph(
            opamp,
            "V1 in 0 0\nR1 in minus 1k\nR2 minus out 1k\nE1 out ref 0 minus 100k",
        )
        self.assertEqual(ref_nonzero["status"], "mismatch")
        self.assertTrue(
            any("reference node" in issue["message"] for issue in ref_nonzero["issues"])
        )

    def test_diode_source_and_supply_polarity_are_material(self):
        specs = [
            {
                "id": "V1",
                "kind": "V",
                "value": "5",
                "pins": [("a", "in", (10, 80)), ("b", "0", (10, 10))],
            },
            {
                "id": "R1",
                "kind": "R",
                "value": "1k",
                "pins": [("a", "in", (40, 80)), ("b", "out", (100, 80))],
            },
            {
                "id": "D1",
                "kind": "D",
                "value": "DGEN",
                "model": "DGEN",
                "pins": [("a", "out", (100, 80)), ("b", "0", (100, 10))],
            },
        ]
        graph = build_graph(specs)
        base = "V1 in 0 5\nR1 in out 1k\nD1 out 0 DGEN"
        self.assertEqual(graph_audit.audit_graph(graph, base)["status"], "compatible")
        self.assertEqual(
            graph_audit.audit_graph(graph, base.replace("D1 out 0", "D1 0 out"))["status"],
            "mismatch",
        )
        self.assertEqual(
            graph_audit.audit_graph(graph, base.replace("V1 in 0 5", "V1 0 in 5"))["status"],
            "mismatch",
        )
        self.assertEqual(
            graph_audit.audit_graph(graph, base.replace("V1 in 0 5", "V1 in 0 -5"))["status"],
            "mismatch",
        )
        # A zero-volt AC drive row without a drawn symbol is tolerated.
        zero_drive = build_graph(
            [
                {
                    "id": "R1",
                    "kind": "R",
                    "value": "1k",
                    "pins": [("a", "in", (40, 80)), ("b", "out", (100, 80))],
                },
                {
                    "id": "R2",
                    "kind": "R",
                    "value": "1k",
                    "pins": [("a", "out", (100, 80)), ("b", "0", (100, 10))],
                },
            ]
        )
        self.assertEqual(
            graph_audit.audit_graph(zero_drive, BASE_NET)["status"], "compatible"
        )
        self.assertEqual(
            graph_audit.audit_graph(zero_drive, BASE_NET + "\nVCC vcc 0 15")["status"],
            "mismatch",
        )
        # A second zero-volt source added to a graph that already has a source
        # is a real edit (for example clamping the output to ground).
        self.assertEqual(
            graph_audit.audit_graph(graph, base + "\nVX out 0 0")["status"],
            "mismatch",
        )

    def test_partial_values_and_pinless_graph(self):
        specs = divider_specs()
        specs[1]["value"] = "?"
        graph = build_graph(specs)
        graph["unknowns"] = [
            {
                "kind": "missing_value",
                "message": "R1 has no printed value; enter it during review.",
                "component": "R1",
            }
        ]
        partial_net = BASE_NET.replace("R1 in out 1k", "R1 in out ?")
        audit = graph_audit.audit_graph(graph, partial_net)
        self.assertEqual(audit["status"], "compatible")
        self.assertIs(audit["graph"], graph)
        self.assertEqual(audit["issues"], [])

        filled = graph_audit.audit_graph(graph, BASE_NET)
        self.assertEqual(filled["status"], "compatible")
        self.assertIsNot(filled["graph"], graph)
        self.assertEqual(filled["graph"]["components"][1]["value"], "1k")
        self.assertEqual(filled["graph"]["unknowns"], [])
        self.assertIn("R1 in out 1k", filled["graph"]["rows"])
        self.assertEqual(geometry_snapshot(filled["graph"]), geometry_snapshot(graph))
        self.assertEqual(graph["components"][1]["value"], "?")

        pinless = build_graph(divider_specs(), rows=False, pinless=True)
        audit_pinless = graph_audit.audit_graph(pinless, BASE_NET)
        self.assertEqual(audit_pinless["status"], "compatible")
        self.assertTrue(audit_pinless["usable"])
        self.assertIs(audit_pinless["graph"], pinless)
        self.assertTrue(
            any(issue["kind"] == "unverified_graph_pins" for issue in audit_pinless["issues"])
        )
        # Component-level disagreement is still caught even without pin nets.
        bad_pinless = graph_audit.audit_graph(
            pinless, BASE_NET.replace("R1 in out 1k", "R1 in out 2k")
        )
        self.assertEqual(bad_pinless["status"], "mismatch")

        # Known pins are still checked when another pin is unresolved.
        partial_pins = build_graph(divider_specs())
        partial_pins["components"][2]["pins"][0]["net"] = None
        partial_pins["components"][2]["pins"][1]["net"] = "x"
        self.assertEqual(
            graph_audit.audit_graph(partial_pins, BASE_NET)["status"], "mismatch"
        )

    def test_malformed_graph_and_netlist_data_fail_conservatively(self):
        good_graph = build_graph(divider_specs())
        malformed = [
            "not a graph",
            {},
            {"schema": "wrong", "components": []},
            {"schema": cg.SCHEMA, "components": "bad"},
            {"schema": cg.SCHEMA, "components": []},
            {
                "schema": cg.SCHEMA,
                "components": [
                    {"id": "R1", "kind": "R", "value": "1k", "pins": []}
                ],
            },
            {
                "schema": cg.SCHEMA,
                "components": [
                    {
                        "id": "R1",
                        "kind": "R",
                        "value": "1k",
                        "pins": [{"name": "a", "point": [0, 0]}, {"name": "b", "point": [1, 0]}],
                    }
                ],
            },
            {
                "schema": cg.SCHEMA,
                "components": [
                    {
                        "id": "M1",
                        "kind": "M",
                        "value": "MN",
                        "pins": [
                            {"name": "d", "net": "d"},
                            {"name": "g", "net": "g"},
                            {"name": "s", "net": "0"},
                        ],
                    }
                ],
            },
            {
                "schema": cg.SCHEMA,
                "components": [
                    {
                        "id": "R1",
                        "kind": ["R"],
                        "value": "1k",
                        "pins": [{"name": "a", "net": "in"}, {"name": "b", "net": "out"}],
                    }
                ],
            },
            {
                "schema": cg.SCHEMA,
                "components": [
                    {
                        "id": "R1",
                        "kind": "R",
                        "value": {"bad": 1},
                        "pins": [{"name": "a", "net": "in"}, {"name": "b", "net": "out"}],
                    }
                ],
            },
            {
                "schema": cg.SCHEMA,
                "components": [
                    {
                        "id": "R1",
                        "kind": "R",
                        "value": "1k",
                        "pins": [
                            {"name": "a", "net": "in", "point": "bad"},
                            {"name": "b", "net": "out", "point": [1, 0]},
                        ],
                    }
                ],
            },
        ]
        for bad in malformed:
            with self.subTest(graph=repr(bad)[:60]):
                audit = graph_audit.audit_graph(bad, BASE_NET)
                self.assertEqual(audit["status"], "invalid")
                self.assertFalse(audit["usable"])
                self.assertTrue(audit["issues"])
        for bad_net in ("", "garbage", "V1 in 0 0\nR1 in out", None, []):
            with self.subTest(netlist=repr(bad_net)):
                audit = graph_audit.audit_graph(good_graph, bad_net)
                self.assertIn(audit["status"], {"mismatch", "invalid"})
                self.assertFalse(audit["usable"])
                self.assertTrue(audit["issues"])

    def test_apply_graph_views_suppresses_stale_views_and_pin_data(self):
        graph = build_graph(divider_specs())
        stale = "<svg>stale reconstructed graph</svg>"
        item = {"graph": graph}
        result = {
            "netlist": BASE_NET.replace("R1 in out 1k", "R1 in out 2k"),
            "input": {"graph": graph, "netlist": BASE_NET.replace("R1 in out 1k", "R1 in out 2k")},
            "ok": True,
            "warnings": [],
            "svg": stale,
            "views": {"reconstructed": stale, "optimized": stale},
        }
        out = handout._apply_graph_views(item, result)
        self.assertNotIn("graph", out)
        self.assertIs(out["input"]["graph"], graph)
        self.assertTrue(out["check"])
        self.assertNotIn("reconstructed", out.get("views", {}))
        self.assertIn("optimized", out.get("views", {}))
        self.assertEqual(out["svg"], out["views"]["optimized"])
        self.assertNotEqual(out["svg"], stale)
        self.assertIn("2k", out["netlist"])
        self.assertTrue(
            any(issue["kind"] == "value_mismatch" for issue in out["graph_issues"])
        )
        self.assertTrue(any("mismatch" in str(w).lower() for w in out["warnings"]))


class ReviewGraphTests(SimpleTestCase):
    def item(self, graph, netlist=BASE_NET):
        return {
            "title": "Divider",
            "figure": "Fig. 1",
            "page": 1,
            "netlist": netlist,
            "config": dict(BASE_CONFIG),
            "graph": graph,
        }

    def test_mismatch_is_flagged_even_when_simulation_converges(self):
        graph = build_graph(divider_specs())
        changed = BASE_NET.replace("R1 in out 1k", "R1 in out 2k")
        result = handout.review(self.item(graph, changed))
        self.assertTrue(result["ok"])
        self.assertIn("simulation", result)
        self.assertTrue(result["check"])
        self.assertNotIn("graph", result)
        self.assertIn("2k", result["netlist"])
        self.assertNotIn("reconstructed", result.get("views", {}))
        self.assertEqual(result["svg"], result["views"]["optimized"])
        self.assertTrue(
            any(
                issue["kind"] == "value_mismatch" and issue["component"] == "R1"
                for issue in result["graph_issues"]
            )
        )
        self.assertEqual(result["input"]["netlist"], changed)
        self.assertIs(result["input"]["graph"], graph)

    def test_safe_edits_keep_reconstructed_geometry_and_filled_values(self):
        specs = divider_specs()
        specs[1]["value"] = "?"
        graph = build_graph(specs)
        graph["unknowns"] = [
            {
                "kind": "missing_value",
                "message": "R1 has no printed value; enter it during review.",
                "component": "R1",
            }
        ]
        missing_net = BASE_NET.replace("R1 in out 1k", "R1 in out ?")
        first = handout.review(self.item(graph, missing_net))
        self.assertFalse(first["ok"])
        self.assertEqual(first["missing"], ["R1"])
        self.assertIn("reconstructed", first["views"])
        self.assertTrue(
            any("no printed value" in issue["message"] for issue in first["graph_issues"])
        )
        filled = handout.review(
            {**first["input"], "netlist": BASE_NET}
        )
        self.assertTrue(filled["ok"])
        self.assertIn("reconstructed", filled["views"])
        self.assertEqual(filled["svg"], filled["views"]["reconstructed"])
        self.assertFalse(
            any("no printed value" in issue["message"] for issue in filled["graph_issues"])
        )
        self.assertNotIn("mismatch", " ".join(filled.get("warnings") or []).lower())
        self.assertEqual(
            geometry_snapshot(filled["graph"]), geometry_snapshot(graph)
        )

    def test_safe_rename_keeps_reconstructed_view_without_warnings(self):
        graph = build_graph(divider_specs())
        renamed = handout.review(
            self.item(
                graph,
                "V1 src 0 0\nR1 src load 1k\nR2 load 0 1k",
            )
        )
        # Config still points at "out", so simulation stops, but the graph
        # audit must not report a false topology mismatch.
        self.assertFalse(any("mismatch" in str(w).lower() for w in renamed.get("warnings", [])))
        self.assertIn("reconstructed", renamed["views"])
        self.assertTrue(
            all(
                pin["net"] in {"src", "load", "0"}
                for component in renamed["graph"]["components"]
                for pin in component["pins"]
            )
        )

    def test_legacy_graphless_review_unchanged(self):
        result = handout.review(
            {
                "title": "Legacy divider",
                "page": 1,
                "netlist": BASE_NET,
                "config": dict(BASE_CONFIG),
            }
        )
        self.assertTrue(result["ok"])
        self.assertNotIn("graph", result)
        self.assertNotIn("views", result)
        self.assertNotIn("graph_issues", result)
        self.assertIn("<svg", result["svg"])
        self.assertNotIn("graph", result["input"])

    def test_pinless_partial_graph_keeps_geometry_with_unverified_flag(self):
        graph = build_graph(divider_specs(), rows=False, pinless=True)
        result = handout.review(self.item(graph))
        self.assertTrue(result["ok"])
        self.assertIs(result["graph"], graph)
        self.assertIn("reconstructed", result["views"])
        self.assertTrue(
            any(issue["kind"] == "unverified_graph_pins" for issue in result["graph_issues"])
        )
        self.assertTrue(result["check"])

    def test_cache_refresh_suppresses_stale_graph_for_edited_netlist(self):
        from . import import_jobs

        graph = build_graph(divider_specs())
        edited = BASE_NET.replace("R1 in out 1k", "R1 in out 2k")
        data = {
            "circuits": [
                {
                    "title": "Cached edited divider",
                    "ok": True,
                    "netlist": edited,
                    "config": dict(BASE_CONFIG),
                    "graph": graph,
                    "views": {
                        "reconstructed": "<svg>old</svg>",
                        "optimized": "<svg>old</svg>",
                    },
                    "graph_issues": [{"kind": "old", "message": "stale"}],
                }
            ]
        }
        refreshed = import_jobs._refresh_cached_drawings(data)["circuits"][0]
        self.assertNotIn("graph", refreshed)
        self.assertTrue(refreshed["check"])
        self.assertNotIn("reconstructed", refreshed.get("views", {}))
        self.assertIn("optimized", refreshed.get("views", {}))
        self.assertEqual(refreshed["svg"], refreshed["views"]["optimized"])
        self.assertEqual(refreshed["netlist"], edited)
        self.assertNotIn("stale", [issue["message"] for issue in refreshed["graph_issues"]])
        self.assertTrue(
            any(issue["kind"] == "value_mismatch" for issue in refreshed["graph_issues"])
        )


class ResolveCycleTests(APITestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(username="audit_teacher", is_staff=True)
        self.student = User.objects.create_user(username="audit_student")

    def post(self, action, data):
        return self.client.post("/api/studio/" + action + "/", data, format="json")

    def raw(self, graph, netlist=BASE_NET):
        return {
            "title": "Divider",
            "figure": "Fig. 1",
            "page": 1,
            "netlist": netlist,
            "config": dict(BASE_CONFIG),
            "graph": graph,
        }

    def test_resolve_recheck_cycle_keeps_mismatch_visible_until_fixed(self):
        self.client.force_authenticate(self.teacher)
        graph = build_graph(divider_specs())
        edited = BASE_NET.replace("R1 in out 1k", "R1 in out 2k")
        first = self.post("resolve", {"input": self.raw(graph, edited), "recheck": True})
        self.assertEqual(first.status_code, 200, first.data)
        self.assertTrue(first.data["check"])
        self.assertNotIn("graph", first.data)
        self.assertNotIn("reconstructed", first.data.get("views", {}))
        self.assertIn("2k", first.data["netlist"])
        self.assertIsInstance(first.data["input"]["graph"], dict)
        # Rechecking the returned input must not launder the stale graph.
        second = self.post("resolve", {"input": first.data["input"], "recheck": True})
        self.assertEqual(second.status_code, 200, second.data)
        self.assertTrue(second.data["check"])
        self.assertNotIn("graph", second.data)
        self.assertNotIn("reconstructed", second.data.get("views", {}))
        # Fixing the netlist back to the drawing restores the verified geometry.
        fixed_input = {**second.data["input"], "netlist": BASE_NET}
        fixed = self.post("resolve", {"input": fixed_input, "recheck": True})
        self.assertEqual(fixed.status_code, 200, fixed.data)
        self.assertTrue(fixed.data["ok"])
        self.assertIn("graph", fixed.data)
        self.assertIn("reconstructed", fixed.data["views"])
        self.assertFalse(
            any(
                "mismatch" in str(w).lower()
                for w in (fixed.data.get("warnings") or [])
            )
        )

    def test_resolve_fill_value_updates_graph_and_clears_missing_flag(self):
        self.client.force_authenticate(self.teacher)
        specs = divider_specs()
        specs[1]["value"] = "?"
        graph = build_graph(specs)
        graph["unknowns"] = [
            {
                "kind": "missing_value",
                "message": "R1 has no printed value; enter it during review.",
                "component": "R1",
            }
        ]
        missing = BASE_NET.replace("R1 in out 1k", "R1 in out ?")
        initial = self.post(
            "resolve", {"input": self.raw(graph, missing), "recheck": True}
        )
        self.assertEqual(initial.status_code, 200, initial.data)
        self.assertEqual(initial.data["missing"], ["R1"])
        filled = self.post(
            "resolve",
            {"input": initial.data["input"], "values": {"R1": "1k"}},
        )
        self.assertEqual(filled.status_code, 200, filled.data)
        self.assertTrue(filled.data["ok"])
        self.assertIn("reconstructed", filled.data["views"])
        self.assertEqual(filled.data["graph"]["components"][1]["value"], "1k")
        self.assertFalse(
            any(
                "no printed value" in issue["message"]
                for issue in filled.data.get("graph_issues", [])
            )
        )
        self.assertIn("R1 in out 1k", filled.data["netlist"])

    def test_student_cannot_use_studio_manual_recheck(self):
        graph = build_graph(divider_specs())
        self.client.force_authenticate(self.student)
        res = self.post(
            "resolve",
            {
                "input": self.raw(graph, BASE_NET.replace("R1 in out 1k", "R1 in out 2k")),
                "recheck": True,
            },
        )
        self.assertEqual(res.status_code, 403)
        self.assertNotIn("graph_issues", res.data)

    def test_exam_policy_remains_strict(self):
        with self.assertRaises(ValueError):
            policy.normalize_policy("exam", {"max_hints": 5})
        pol = policy.normalize_policy("exam", {"ai_mode": "full", "max_hints": 2})
        self.assertEqual(pol["ai_mode"], "hints_only")
        self.assertEqual(pol["max_hints"], 2)
        self.assertTrue(pol["hide_expected"])
        self.assertFalse(pol["allow_exploration"])
        self.assertFalse(pol["results_released"])
        lab = Experiment(title="Exam", summary="", netlist=BASE_NET, mode="exam", policy=pol)
        student = SimpleNamespace(is_staff=False)
        self.assertTrue(policy.is_exam_locked(lab, student))
        self.assertTrue(policy.hide_expected_for(lab, student))
        redacted = policy.redact_simulation(
            {"vpp": 1.2, "ac": [[1, 2, 3]], "wave": [[1, 2]], "output": "out"}
        )
        self.assertTrue(redacted["redacted"])
        self.assertNotIn("vpp", redacted)
        self.assertNotIn("wave", redacted)
        self.assertNotIn("ac", redacted)

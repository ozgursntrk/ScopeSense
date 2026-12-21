"""Tests for Bode bridge conversion."""

import json
import math

from django.test import SimpleTestCase

from .linear_ac import ac_sweep_to_bode as ac_wrapper
from .linear_ac import bode_from_ac_sweep as ac_bode_wrapper
from .linear_ac import sweep_ac_linear
from .solver_bridge import (
    ac_result_to_bode_point,
    ac_sweep_to_bode,
    bode_from_ac_sweep,
    bode_rows_from_ac_sweep,
    bode_simulation_from_ac_sweep,
)


def extract_simulation_contract(simulated):
    """Independent copy of the experimental_bode._extract_simulation contract."""
    if isinstance(simulated, dict):
        if {"frequency_hz", "gain_db", "phase_deg"} <= set(simulated):
            f = list(simulated["frequency_hz"])
            g = list(simulated["gain_db"])
            p = list(simulated["phase_deg"])
            assert len(f) == len(g) == len(p)
            rows = [[f[k], g[k], p[k]] for k in range(len(f))]
        else:
            raise ValueError("mapping lacks frequency_hz/gain_db/phase_deg")
    else:
        rows = [list(row) for row in simulated]
    if len(rows) < 2:
        raise ValueError("at least two rows required")
    for row in rows:
        if len(row) < 3:
            raise ValueError("row needs three columns")
        values = [float(row[k]) for k in range(3)]
        if not all(math.isfinite(v) for v in values) or values[0] <= 0:
            raise ValueError("finite values and positive frequency required")
    for k in range(1, len(rows)):
        if rows[k][0] <= rows[k - 1][0]:
            raise ValueError("frequencies must be unique and increasing")
    return rows


class BodeBridgeTests(SimpleTestCase):
    def test_complete_sweep_conversion_contract_and_aliases(self):
        sweep = sweep_ac_linear(
            "V1 in 0 1\nR1 in out 1k\nC1 out 0 1u",
            frequencies=[10.0, 100.0, 1000.0, 10000.0],
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        self.assertEqual(sweep["status"], "solved")
        conversion = ac_sweep_to_bode(sweep)
        self.assertTrue(conversion["ok"])
        self.assertTrue(conversion["complete"])
        self.assertEqual(conversion["status"], "ok")
        self.assertEqual(conversion["valid_point_count"], 4)
        self.assertEqual(conversion["excluded_points"], [])
        self.assertEqual(conversion["missing_indices"], [])
        self.assertIsNotNone(conversion["simulation"])
        rows = extract_simulation_contract(conversion["simulation"])
        self.assertEqual(len(rows), 4)
        self.assertEqual(extract_simulation_contract(conversion["rows"]), rows)
        self.assertEqual(conversion["frequency_hz"], sweep["frequencies_hz"])
        self.assertEqual(conversion["gain_db"], sweep["gains_db"])
        self.assertEqual(conversion["phase_deg"], sweep["phases_deg"])
        self.assertEqual(bode_rows_from_ac_sweep(sweep), rows)
        self.assertEqual(bode_from_ac_sweep(sweep)["status"], "ok")
        self.assertEqual(bode_simulation_from_ac_sweep(sweep)["status"], "ok")
        self.assertEqual(ac_wrapper(sweep)["status"], "ok")
        self.assertEqual(ac_bode_wrapper(sweep)["status"], "ok")
        json.dumps(conversion, allow_nan=False)
        # Existing AC API remains unchanged.
        self.assertIn("frequency_hz", sweep)
        self.assertIn("gains_db", sweep)
        self.assertIn("phases_deg", sweep)

    def test_incomplete_sweep_explicitly_reports_reasons_without_interpolation(self):
        sweep = {
            "analysis": "ac_frequency_sweep",
            "status": "partial",
            "frequencies_hz": [100.0, 200.0, 300.0, 400.0, 500.0, 600.0, 700.0],
            "gains_db": [0.0, None, -3.0, -10.0, -6.0, 0.0, -1.0],
            "phases_deg": [0.0, None, -45.0, None, -90.0, 10.0, -5.0],
            "points": [
                {
                    "status": "solved",
                    "magnitude": 1.0,
                    "conditions": {"numerical_status": "ok"},
                },
                {
                    "status": "numerical_error",
                    "magnitude": 0.0,
                    "conditions": {"numerical_status": "numerical_error"},
                },
                {
                    "status": "solved",
                    "magnitude": 0.707,
                    "conditions": {"numerical_status": "ok"},
                },
                {
                    "status": "solved",
                    "magnitude": 0.316,
                    "transfer_function": {"phase_valid": False, "phase_deg": None},
                    "conditions": {"numerical_status": "ok"},
                },
                {
                    "status": "solved",
                    "magnitude": 10.0,
                    "conditions": {
                        "numerical_status": "ill_conditioned",
                        "ill_conditioned": True,
                    },
                },
                {
                    "status": "solved",
                    "magnitude": 1.0,
                    "conditions": {"numerical_status": "ok"},
                },
                {
                    "status": "solved",
                    "magnitude": 0.891,
                    "conditions": {"numerical_status": "ok"},
                },
            ],
        }
        conversion = ac_sweep_to_bode(sweep)
        self.assertFalse(conversion["ok"])
        self.assertFalse(conversion["complete"])
        self.assertEqual(conversion["status"], "incomplete")
        self.assertIsNone(conversion["simulation"])
        self.assertNotIn("frequency_hz", conversion)
        self.assertNotIn("gain_db", conversion)
        self.assertEqual(conversion["excluded_point_count"], 3)
        self.assertEqual(conversion["missing_indices"], [1, 3, 4])
        reasons_by_index = {
            item["index"]: set(item["reasons"])
            for item in conversion["excluded_points"]
        }
        self.assertIn("failed_frequency_point", reasons_by_index[1])
        self.assertIn("numerical_instability", reasons_by_index[1])
        self.assertIn("zero_magnitude", reasons_by_index[1])
        self.assertIn("undefined_phase", reasons_by_index[3])
        self.assertIn("ill_conditioned", reasons_by_index[4])
        self.assertEqual(
            [p["index"] for p in conversion["valid_points"]], [0, 2, 5, 6]
        )
        self.assertEqual(len(conversion["partial_rows"]), 4)
        with self.assertRaises(ValueError):
            bode_rows_from_ac_sweep(sweep)
        json.dumps(conversion, allow_nan=False)
        # Explicit opt-in can include ill-conditioned finite points with warnings,
        # but other failures still keep the conversion incomplete.
        opt_in = ac_sweep_to_bode(sweep, allow_ill_conditioned=True)
        self.assertFalse(opt_in["complete"])
        self.assertEqual(opt_in["excluded_point_count"], 2)
        self.assertTrue(opt_in["warnings"])

    def test_allow_ill_conditioned_complete_and_real_notch_undefined_phase(self):
        sweep = sweep_ac_linear(
            "V1 in 0 1\nR1 in out 1k\nC1 out 0 1u",
            frequencies=[100.0, 300.0],
            source="V1",
            output="out",
            include_input_impedance=False,
            condition_threshold=1.0,
        )
        self.assertTrue(all(p["conditions"]["ill_conditioned"] for p in sweep["points"]))
        blocked = ac_sweep_to_bode(sweep)
        self.assertFalse(blocked["complete"])
        self.assertEqual(blocked["excluded_point_count"], 2)
        allowed = ac_sweep_to_bode(sweep, allow_ill_conditioned=True)
        self.assertTrue(allowed["complete"])
        self.assertTrue(allowed["ok"])
        self.assertTrue(allowed["warnings"])
        extract_simulation_contract(allowed["simulation"])

        notch_f0 = 1.0 / (2.0 * math.pi * math.sqrt(1e-3 * 1e-6))
        notch_sweep = sweep_ac_linear(
            "V1 in 0 1\nR1 in out 100\nL1 out n1 1e-3\nC1 n1 0 1e-6",
            frequencies=[notch_f0 / 10.0, notch_f0, notch_f0 * 10.0],
            source="V1",
            output="out",
            include_input_impedance=False,
        )
        detail = ac_result_to_bode_point(
            notch_sweep["points"][1], index=1
        )
        self.assertFalse(detail["valid"])
        self.assertIsNone(detail["phase_deg"])
        conversion = ac_sweep_to_bode(notch_sweep)
        self.assertFalse(conversion["complete"])
        self.assertIsNone(conversion["simulation"])
        self.assertIn("undefined_phase", conversion["excluded_points"][0]["reasons"])

    def test_invalid_sweep_inputs_are_json_safe_and_never_fabricated(self):
        cases = [
            None,
            [],
            {"analysis": "ac_phasor_mna", "status": "solved"},
            {"analysis": "ac_frequency_sweep", "status": "solved"},
            {
                "analysis": "ac_frequency_sweep",
                "status": "solved",
                "frequencies_hz": [1.0, 2.0],
                "gains_db": [0.0],
                "phases_deg": [0.0, 0.0],
            },
            {
                "analysis": "ac_frequency_sweep",
                "status": "solved",
                "frequencies_hz": [],
                "gains_db": [],
                "phases_deg": [],
            },
            {
                "analysis": "ac_frequency_sweep",
                "status": "solved",
                "frequencies_hz": [100.0],
                "gains_db": [0.0],
                "phases_deg": [0.0],
            },
            {
                "analysis": "ac_frequency_sweep",
                "status": "solved",
                "frequencies_hz": [200.0, 100.0],
                "gains_db": [0.0, 0.0],
                "phases_deg": [0.0, 0.0],
            },
            {
                "analysis": "ac_frequency_sweep",
                "status": "solved",
                "frequencies_hz": [100.0, 100.0],
                "gains_db": [0.0, 0.0],
                "phases_deg": [0.0, 0.0],
            },
            {
                "analysis": "ac_frequency_sweep",
                "status": "invalid",
                "frequencies_hz": [],
                "gains_db": [],
                "phases_deg": [],
            },
        ]
        for sweep in cases:
            with self.subTest(sweep=repr(sweep)[:100]):
                result = ac_sweep_to_bode(sweep)
                self.assertFalse(result["ok"])
                self.assertFalse(result["complete"])
                self.assertIsNone(result["simulation"])
                self.assertNotIn("frequency_hz", result)
                json.dumps(result, allow_nan=False)

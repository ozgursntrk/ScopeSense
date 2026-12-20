"""Offline EE analytical accuracy, operating-region and SVG consistency tests.

The circuit catalog and closed-form references live in
`tools/ee_analytical_bench.py` so one command can reproduce the same audit
that `docs/ee-accuracy-report.md` records.
"""

from django.test import SimpleTestCase

from tools import ee_analytical_bench as bench
from tools.ee_analytical_bench import _fmt_num

REQUIRED_IDS = {
    "rc_lowpass",
    "rc_highpass",
    "rl_lowpass",
    "rlc_series",
    "rlc_parallel",
    "half_wave_rectifier",
    "full_wave_rectifier",
    "diode_clipper",
    "diode_clamper",
    "bjt_ce_bypassed",
    "bjt_ce_degenerated",
    "bjt_common_collector",
    "bjt_common_base",
    "bjt_pnp_ce",
    "bjt_darlington",
    "bjt_cascode",
    "bjt_current_mirror",
    "bjt_diff_pair",
    "nmos_common_source",
    "nmos_common_drain",
    "nmos_active_load_cs",
    "pmos_common_source",
    "opamp_inverting",
    "opamp_noninverting",
    "opamp_summing",
    "opamp_difference",
    "opamp_integrator",
    "opamp_differentiator",
    "sallen_key_lpf",
    "mfb_bandpass",
    "opamp_comparator",
    "opamp_single_supply_clip",
    "opamp_precision_rectifier",
    "opamp_push_pull_class_b",
}


class EEAnalyticalBenchmarkTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.runner = bench.SpiceRunner()
        cls.cases = bench.build_cases()

    def _assert_case(self, case):
        try:
            result = bench.evaluate_case(case, self.runner)
        except Exception as exc:  # noqa: BLE001
            self.fail(f"{case['id']} simulation failed: {type(exc).__name__}: {exc}")
        for metric in result.metrics:
            self.assertTrue(
                metric.passed,
                (
                    f"{case['id']} {metric.label}: analytic={_fmt_num(metric.analytic)}, "
                    f"ngspice={_fmt_num(metric.sim)}, error={_fmt_num(metric.error)} "
                    f"{metric.unit}, limit={_fmt_num(metric.limit)} {metric.unit}"
                ),
            )
        self.assertTrue(result.ee_ok, f"{case['id']} ee_checks: {result.ee_detail}")
        self.assertIsInstance(result.ee, dict)
        self.assertIn("devices", result.ee)
        self.assertIn("notes", result.ee)
        self.assertTrue(result.svg_ok, f"{case['id']} schematic.svg: {result.svg_detail}")
        self.assertEqual(result.svg["rects"], 0, f"{case['id']} contains <rect>")
        self.assertEqual(
            result.svg["pin_percent"], 100.0, f"{case['id']} pin metadata incomplete"
        )
        self.assertTrue(result.svg["pin_ok"], f"{case['id']} pin mismatch")
        self.assertEqual(
            result.svg["overlaps"], [], f"{case['id']} overlapping components: {result.svg_detail}"
        )

    def _assert_group(self, group):
        group_cases = [c for c in self.cases if c["group"] == group]
        self.assertTrue(group_cases, f"No circuits registered for group {group}")
        for case in group_cases:
            with self.subTest(circuit=case["id"]):
                self._assert_case(case)

    def test_catalog_covers_required_topologies(self):
        self.assertGreaterEqual(len(self.cases), 25)
        ids = [c["id"] for c in self.cases]
        self.assertEqual(len(ids), len(set(ids)), "Duplicate circuit ids")
        self.assertTrue(REQUIRED_IDS <= set(ids), f"Missing circuits: {REQUIRED_IDS - set(ids)}")
        self.assertEqual(
            {c["group"] for c in self.cases},
            {"Pasif", "Diyot", "BJT", "MOSFET", "Op-Amp", "Op-Amp/Aktif Filtre"},
        )
        for case in self.cases:
            self.assertTrue(case["net"].strip(), f"{case['id']} missing netlist")
            self.assertIn("source", case["config"], f"{case['id']} missing source")
            self.assertIn("output", case["config"], f"{case['id']} missing output")
            self.assertTrue(case["metrics"], f"{case['id']} missing analytics")
            self.assertTrue(case["formula"], f"{case['id']} missing formula description")

    def test_passive_filters_and_resonance(self):
        self._assert_group("Pasif")

    def test_diode_rectifiers_clipper_and_clamper(self):
        self._assert_group("Diyot")

    def test_bjt_amplifiers_mirror_and_differential_pair(self):
        self._assert_group("BJT")

    def test_mosfet_amplifiers(self):
        self._assert_group("MOSFET")

    def test_opamp_linear_circuits(self):
        self._assert_group("Op-Amp")

    def test_active_filters_comparator_clipping_and_class_b(self):
        self._assert_group("Op-Amp/Aktif Filtre")

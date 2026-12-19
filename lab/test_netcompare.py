import re

from django.test import SimpleTestCase

from .catalog import LIBRARY
from .netcompare import compare

RC = "V1 in 0 0\nR1 in out 1k\nC1 out 0 100n"


def rename(net, suffix="x"):
    """Same circuit with different node and component names, lines reversed."""

    def node(n):
        return n if n == "0" else n + suffix

    lines = []
    for i, line in enumerate(net.splitlines()):
        name, *rest = line.split()
        value = rest[-1]
        lines.append(" ".join([name[0] + "Z" + str(i), *map(node, rest[:-1]), value]))
    return "\n".join(reversed(lines))


class NetCompareTests(SimpleTestCase):
    def test_identical_and_renamed(self):
        for net in (RC, rename(RC), RC.replace("1k", "1000").replace("100n", "0.1u")):
            r = compare(net, RC)
            self.assertEqual(r["edits"], 0, net)
            self.assertTrue(r["count_ok"] and r["values_ok"] and r["connections_ok"])

    def test_model_polarity_is_material(self):
        bjt = "V1 in 0 0\nQ1 out in 0 QNPN"
        self.assertEqual(compare(bjt, bjt.replace("QNPN", "Q200"))["edits"], 0)
        self.assertFalse(compare(bjt, bjt.replace("QNPN", "QPNP"))["values_ok"])
        mos = "V1 in 0 0\nM1 out in 0 0 MN"
        self.assertEqual(compare(mos, mos.replace("MN", "MP"))["edits"], 1)

    def test_swapped_r_and_c(self):
        r = compare("V1 in 0 0\nC1 in out 100n\nR1 out 0 1k", RC)
        self.assertEqual(r["edits"], 2)
        self.assertTrue(r["count_ok"] and r["values_ok"])
        self.assertFalse(r["connections_ok"])

    def test_wrong_value_missing_and_extra(self):
        wrong = compare(RC.replace("100n", "10n"), RC)
        self.assertEqual(
            (wrong["edits"], wrong["values_ok"], wrong["connections_ok"]), (1, False, True)
        )
        missing = compare("V1 in 0 0\nR1 in out 1k", RC)
        self.assertEqual((missing["edits"], missing["count_ok"]), (1, False))
        extra = compare(RC + "\nR2 out 0 10k", RC)
        self.assertEqual(extra["edits"], 1)

    def test_polarity_counts_for_sources_and_diodes(self):
        net = "V1 in 0 0\nR1 in out 1k\nD1 out 0 D1N4148"
        flipped = net.replace("D1 out 0", "D1 0 out")
        self.assertEqual(compare(flipped, net)["edits"], 1)
        self.assertEqual(compare(net, net.replace("D1N4148", "DGEN"))["edits"], 0)

    def test_unparsable(self):
        r = compare("V1 in 0 0\nR1 in", RC)
        self.assertFalse(r["parsed"])
        self.assertEqual(r["edits"], 3)

    def test_large_catalog_circuits_renamed(self):
        # Hill climbing handles the 11–15 part amplifiers when every name changes.
        for key in ("ee4", "ee6", "ee7", "mit5"):
            net = LIBRARY[key]["netlist"]
            with self.subTest(key):
                self.assertEqual(compare(rename(net), net)["edits"], 0)
                changed = re.sub(r"^(R\w+ \S+ \S+) \S+", r"\1 123k", net, count=1, flags=re.M)
                self.assertEqual(compare(rename(changed), net)["edits"], 1)


class BenchmarkToolTests(SimpleTestCase):
    def test_cases_load_and_parse(self):
        from lab.spice import parse
        from tools.benchmark_handouts import load_cases

        cases = load_cases()
        ready = [c for c in cases if c.get("netlist")]
        self.assertGreaterEqual(len(ready), 10)
        for case in ready:
            parse(case["netlist"])
        self.assertEqual(len({c["id"] for c in cases}), len(cases))

    def test_benchmark_row_and_other_circuits(self):
        import csv
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from tools.benchmark_handouts import benchmark

        draft = {
            "netlist": "V1 in 0 0\nC1 in out 100n\nR1 out 0 1k",
            "config": {},
            "warnings": ["Also on this page, Fig. 2: V1 a 0 0 | R7 a b 1k | C3 b 0 100n"],
        }
        with (
            tempfile.TemporaryDirectory() as td,
            patch("lab.assistant.extract", return_value=draft),
        ):
            out = Path(td) / "bench.csv"
            rows = benchmark(["local"], only=["example-rc"], out=out)
            saved = list(csv.DictReader(out.open()))
        self.assertEqual(rows[0]["edits"], 0)
        self.assertTrue(rows[0]["simulates"])
        self.assertEqual(saved[0]["case"], "example-rc")

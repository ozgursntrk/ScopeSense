# Grounded component values

`lab/value_evidence.py` now owns printed-value parsing and attribution; the
value/label helpers in `lab/vector_engine.py` delegate to it and the figure
tracer passes page-local component tables into the same evidence layer.

## Behaviour

- Normalization supports `Ω`, `Ω`, `ohm(s)`, `µ`/`μ` micro glyphs, `k`/`K`,
  printed `M` (emitted as SPICE `meg`), lowercase `m` (milli), SPICE `meg`,
  and R notation such as `4k7`, `4R7`, `0R05`, `2u2`, `4n7`.
- Fragment joining is semantic: split designators (`R` + `b` + `1`), value and
  unit fragments (`10` + `k` + `Ω`, `0.1` + `µ` + `F`) and source tokens
  (`+` + `5` + `Vdc`) join, while complete designators do not absorb adjacent
  values, model numbers stay rejected as a whole (`2N7000`) and prose is not
  swallowed.
- Adjacent labels require explicit value evidence, a unique nearest compatible
  component and no conflicting nearby value. Ties and conflicts remain unknown;
  conflicts set `_ambiguous_value` and preserve the claims in `_value_claims`.
- Explicit local Component/Value tables are parsed only with recognizable
  column headers (including optional unit headers such as `Resistance (kΩ)`),
  explicit row values, no option/range/uncertain wording, no example/answer/
  student/design context, and a unique local figure/component association.
  Shared designators, component `id`-only matching and distant tables are not
  used.
- Accepted values keep source fragment ids, texts and bounding boxes in
  `_value_evidence`; the tracer copies them into graph component `evidence`.
  Graph values, netlist rows and `missing_value` unknowns are derived from the
  same resolved component state.

## Verification and measurements

Commands from the worktree root after loading `tmp/env.ps1`:

```powershell
& $py -m ruff check lab/value_evidence.py lab/vector_engine.py lab/test_night_values.py
& $py manage.py check
& $py manage.py test lab.test_night_values lab.test_general_vector lab.test_offline_import lab.test_vector_trace lab.test_eval_tools lab.test_handout_extraction lab.test_import_pipeline --noinput
& $py -m tools.eval_circuits --pdf-root tmp/input
```

Results at this revision:

- 85 focused tests passed (18 existing `test_general_vector` + 24 new value
  tests + 43 related offline tests); `ruff` and Django check clean.
- Synthetic value variations (20 cases covering the requirements above):
  baseline 14/20, after 20/20; wrong fills 0 before and 0 after. The six
  baseline misses were `1meg`, R notation, separated unit fragments and two
  local-table cases.
- Local traced PDF pages (17 figures across `newlab/` and optional `extra/`):
  4 explicit printed passive-value opportunities had 3 correct / 0 wrong /
  1 missed at baseline and 4 correct / 0 wrong / 0 missed after. The new fill
  is `Ri = 150` on `newlab/4.pdf` page 3 from the local Component/Value table;
  the alternative `Cbyp` options stay unknown. All other traced passive
  components remain unknown (student-calculated or absent values), with no
  unexpected fills. Printed source values `Vpos = 5`, `Vneg = 5` on
  `newlab/4.pdf` page 1 remain intact.
- `tools.eval_circuits --pdf-root tmp/input`: 7/9 local cases captured
  (77.8%, the two raster-only pages abstain), component precision micro 1.000,
  micro recall 0.644, pin accuracy 0.669, net accuracy 0.630, median NED 0.
- Optional extra coverage is reported separately without unlabeled accuracy:
  `extra/N05.pdf` has 2 traced figures and 0 passive fills; `extra/N10.pdf`
  has 1 traced figure and 1 passive fill (`R1 = 10k`); `extra/N02.pdf` and
  `extra/N08.pdf` are raster/unrecognized (0 traced figures).

## Known limits / integration needs

- Tables that span pages (for example an `extra/N05.pdf` fixed-value table on
  page 2 paired with figures on page 3) are intentionally not associated;
  locality is kept within the same page/figure to avoid borrowing other
  sections' values.
- Bare course-design numbers such as `extra/N05.pdf` page 3 `Rgen` label `50`
  without a unit remain unknown; the conservative explicit-value rule is
  retained.
- Headerless component/value blocks are not treated as tables; an explicit
  Component/Designator + Value header (or unit-bearing header) is required as
  table evidence.
- `_trace_figure` keeps its existing signature plus the optional
  `local_tables` keyword, and `attach_component_labels` accepts optional
  `tables`, `context_labels` and `figure_bbox` keywords for callers that want
  to supply page-local table evidence.

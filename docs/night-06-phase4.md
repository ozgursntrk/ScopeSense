# Night 06 Phase 4 — Universal Vector Circuit Reconstruction and Electrical Topology

Phase 4 continues on `codex/night-06-bench` from `27745bd` without changing
Phase 1/2/3 benchmark files, their references, raster code, frontend code,
`circuit_graph.py`, `local_import.py`, or 03 label/value attachment logic.
Changes are restricted to the allowed Phase 4 files:

- `lab/vector_engine.py`
- `lab/vector_symbols.py`
- `lab/vector_ports.py` (new)
- `lab/vector_topology.py` (new)
- `lab/vector_diagnostics.py` (new)
- `lab/test_vector_ports.py` (new)
- `lab/test_vector_topology.py` (new)
- `tools/vector_complex_bench.py` (new)
- `docs/night-06-phase4.md` (this report)

`_wire_gap_bridges` / `lab/vector_gap_guard.py` behavior is unchanged.

## Task 1 — Confirmed missing supply bug and general supply evidence

The Phase 1 development failure `eceg351l-lab3-p2` had a VCC rail label and a
VEE rail label on a figure with no drawn voltage sources. `IEE` (a current
source) touched the VEE net; the old placeholder rule skipped any rail when a
component of kind `V` **or `I`** touched it. That confused current flow with a
voltage supply and omitted `VEE vee 0 ?`.

The general solution is in `lab/vector_topology.py` (`plan_supply_rails`) and is
used by `_trace_figure`:

- A rail label only creates/validates a supply when the named net reaches an
  actual component pin. Labels on unused/decorative stubs create nothing.
- A current source on a rail is **not** voltage-supply evidence. If no drawn
  voltage source exists on that rail, an explicit review-flagged placeholder
  voltage source is inferred (value remains `?`; no voltage is invented) and
  its evidence records `current_source_is_not_voltage_supply`.
- A drawn voltage source is inspected on both terminals:
  - its other terminal must be referenced to the `0` reference net;
  - printed polarity is checked against positive/negative rail conventions;
  - a voltage source on a rail is never duplicated, even when its reference or
    polarity is questionable;
  - floating/unreferenced source, unknown polarity, polarity mismatch and
    multiple rail sources are surfaced as explicit `unknowns` for review.
- A voltage source merely touching a rail with an unverified second terminal is
  not treated as a complete grounded supply, but still suppresses duplicate
  placeholder insertion.
- Positive/negative named rails, numeric rails (`+5V`, `-12V`) and multiple
  independent supplies share this logic.

Result: all 7 captured vector development circuits (7/7) are exact graphs,
including `eceg351l-lab3-p2`. The full Phase 1 development set is 7/9 exact:
the two remaining cases are raster-only pages that abstain rather than invent a
circuit. `eceg351l-lab3-p2` now has exact VCC/VEE/IEE/REE/Rtest connectivity.

## Task 2 — Generalized global net and port recognition

`lab/vector_ports.py` owns label parsing and port evidence:

- Supply/rail names: `VCC`, `VDD`, `VEE`, `VSS`, `V+`, `V-`, `VPOS`, `VNEG`,
  domain-prefixed rails, positive/negative numeric rails.
- Ground variants/aliases: `GND`, `GROUND`, `AGND`/`DGND`/`SGND`, earth/chassis
  and drawn ground symbol variants; `V0` is deliberately not a ground alias
  because it is a common output-voltage label.
- Signals: `VIN`/`VI`, `VOUT`/`VO`, differential input/output pairs such as
  `IN+`/`IN-`, `VIN+`/`VIN-`, `OUT+`/`OUT-`, and reference/bias names.
- Off-page connectors (`OFFPAGE:` tags and connector outlines), test points
  (`TP*`), open-circle terminals, repeated global labels within one figure,
  and differential names kept distinct.
- Connector tag outlines are consumed as annotation geometry rather than
  wires. Rotated/mirrored geometry, open circles emitted without a PDF close
  operator, and tag labels that extend beyond a rotated tag outline are
  handled.
- Ports are scoped to one figure. In `segment_figures`, every printed label is
  assigned to its single nearest figure so equal names on nearby multi-column
  figures cannot leak across figure boundaries.
- Known supply/signal labels adjacent to a component body are retained; only
  ambiguous generic names that are component designators/values or beside a
  component body are rejected. Component designators that are also generic
  words (for example `QA`, `QB`, `CIN`, `CF`) are filtered using the recognized
  component id/designator set, while valid generic net names (`SUM`, `DIODE`)
  remain usable near open-circle terminals.

The automatic benchmark covers repeated labels, differential nets, VCC/VEE/
VDD/VSS rails, ground bars/triangle/fork styles, rotated/mirrored supplies,
off-page connectors, test points, open circles, nearby figures and multiple
supplies.

## Task 3 — Complex topology reconstruction without templates

Reconstruction remains geometric and topology-agnostic:

- Wire islands, endpoint/T/crossing resolution, junction dots, existing
  inferred-feedback-crossing logic and component pin geometry drive nets.
- Symbol recognizers in `vector_symbols.py` and `vector_engine.py` recognize
  passive components, inductors, diodes, independent voltage/current sources,
  BJT/MOSFET devices and op-amps without any named circuit template.
- `vector_topology.summarize_topology` provides review-only topology evidence
  (kind counts, transistor count, op-amp count, net count and feedback
  summary); no topology family forces connectivity.
- Improvements found through Phase 4 stress work include:
  - chord-bidirectional inductor chaining (independent of shuffled stroke
    order and reversed paths);
  - arrow-direction orientation of current-source pins;
  - fragmented op-amp triangle cycles and duplicate overlapping triangle
    strokes;
  - diode-vs-capacitor rejection when a split diode triangle exposes parallel
    base/bar edges;
  - reversed MOSFET channel leads;
  - duplicate bar span measurement and duplicate triangle stroke ownership;
  - very small source circles and geometric-close (non-`closed`) circles;
  - component/ground size and aspect checks that reject tiny filled arrowheads
    and decorative triangles.

The new benchmark includes 37 distinct electrical connection topologies across
development and validation families, including differential pairs with current
sources and active mirror loads, current mirrors (basic, cascode, Wilson-like),
cascode stages, Darlington and Sziklai pairs, complementary push-pull and
class-AB output stages, multi-stage and nested-feedback amplifiers, active
filters, an instrumentation amplifier, a Wheatstone bridge, diode bridge,
MOS cascode/CMOS active-load stages, a capacitor-diode multiplier chain, and
two multi-figure pages. Component counts span 3–18 components per circuit.

## Task 4 — PDF graphical representation diversity

`tools/vector_complex_bench.py` renders the same declarations through 15
visual recipes and verifies every representation:

- fragmented wires/symbols, reversed paths, shuffled drawing order;
- straight wires and arcs exported as Bézier paths (straight Bézier wires are
  normalized in `prepare_geometry`; actual curved strokes are handled
  separately);
- filled versus stroked diodes/grounds/op-amps;
- nested Form XObjects (page → outer form → inner form) with outer
  rotation/mirror/scale transforms;
- rotated text, rotated/mirrored symbols, line caps 0/1/2, thin/thick and
  colour styles;
- very small symbols (0.58 scale), scale 0.65;
- dashed decorative rules, table-like grid, prose annotations, a decorative
  frame and overlapping background panel;
- side-by-side multi-column figures with nearby panels and same global rail
  names (`VCC`, `VIN`, `OUT`) that must remain isolated by figure;
- text/tables/decorative lines must not become components.

All 15 recipes and all listed representations are exact on the synthetic
benchmark.

## Task 5 — Independent difficult benchmark

`tools/vector_complex_bench.py` generates **370 deterministic scenarios**:

- **Development:** 160 scenarios = 16 topologies × 10 recipes.
- **Validation:** 210 scenarios = 21 topologies × 10 recipes.
- **37 distinct topologies** total; development and validation topology sets
  are disjoint. Each scenario is multi-component (3–18 components), including
  multi-transistor and multi-supply circuits.
- Ground truth is declared component/pin/net connectivity in the generator;
  references are never derived from importer output. Every scenario records
  PDF SHA-256, seed, features and reference graph.

### Final synthetic metrics

| Metric | Development (160) | Validation (210) | Overall (370) |
| --- | ---: | ---: | ---: |
| Captured / abstained | 160 / 0 | 210 / 0 | 370 / 0 |
| Exact graph | 160/160 (100%) | 210/210 (100%) | **370/370 (100%)** |
| Strict exact | 160/160 | 210/210 | **370/370** |
| Component precision / recall | 1.0 / 1.0 | 1.0 / 1.0 | **1.0 / 1.0** |
| Pin role accuracy | 1.0 (1660/1660) | 1.0 (4340/4340) | **1.0 (6000/6000)** |
| Net connectivity accuracy | 1.0 (640/640) | 1.0 (1440/1440) | **1.0 (2080/2080)** |
| Supply component recall / recognition | 1.0 / 1.0 (180) | 1.0 / 1.0 (420) | **1.0 / 1.0 (600)** |
| Ground recognition accuracy | 1.0 (460/460) | 1.0 (950/950) | **1.0 (1410/1410)** |
| False merges / splits | 0 / 0 | 0 / 0 | **0 / 0** |
| Wrong confident | 0 | 0 | **0** |
| Extraction mean / median / total | 0.0211 s / 0.0170 s / 3.37 s | 0.0518 s / 0.0460 s / 10.88 s | **0.0385 s / 0.0312 s / 14.25 s** |
| Full tool runtime (generation + eval + extra) | — | — | **29.15 s** |

Component total: 2630 expected/found/matched. Exactness includes values,
polarity, pin roles, supply rails, grounds, and multi-figure isolation.

### Existing benchmarks (not modified)

- **Phase 1 development:** 7 captured/9; **7 exact** (vector cases 7/7),
  2 raster abstentions; component precision 1.0, recall 0.661017, pin
  accuracy 0.682759, net accuracy 0.666667, wrong-confident 0; nominal
  simulation 5/9 unchanged. `eceg351l-lab3-p2` recovered, 0 regressions on
  previously exact cases.
- **Phase 1 synthetic:** 17/21 exact, captured 17, abstained 4, wrong-confident
  0; component precision/recall 1.0 / 0.819444, pin accuracy 0.82, net
  accuracy 0.814286.
- **Phase 2 metamorphic:** **165/165 exact**, wrong-confident **0**, negative
  probes false positives 0/13.
- **Phase 3 gap guard:** 736/736 geometry fixtures exact (bridge TP/FP/FN
  224/0/0, component-short false connections 0) and 200/200 end-to-end PDFs
  exact.

### Real local extra figures

All files in `tmp/input/extra` were inspected. N02 and N08 circuit figures are
embedded raster images and were excluded. N05 pages 1–2 and 4–8 are
text/tables; N10 pages 2 and 4 have no vector drawings. The eligible vector
circuit figures are therefore **four**:

1. N10 p1 Fig. 1 — diode I-V curve circuit (oscillator, 10k resistor, diode).
2. N10 p3 Fig. 2 — full-wave diode bridge.
3. N05 p3 Fig. 1 — common-source 2N7000 amplifier.
4. N05 p3 Fig. 2 — common-drain 2N7000 amplifier.

All four were manually transcribed from rendered pages and visible wiring into
separate references in `manual_extra_cases`. Only four eligible vector figures
exist in `extra`, so a fifth eligible vector figure could not be referenced;
this is reported explicitly in the tool output rather than substituting a
raster figure.

Manual real-figure results are separate from synthetic counts:

- 3 cases (`N10 p1`, `N10 p3`, `N05 p3` pair) covering all 4 manually referenced
  figures; captured 3/3, abstained 0; **0/4 figures exact**.
- Component precision 1.0, component recall 0.948718; pin accuracy 0.54878;
  net accuracy 0.166667; supply recognition 0.166667; ground recognition
  0.818182; wrong-confident 0.
- N10 p1: 3/3 components recognized but connectivity has false connection +
  missing wire diagnostics.
- N10 p3: all 5/5 components recognized after filled-triangle and duplicate-bar
  fixes, but bridge wiring yields 0/4 nets correct (missing-wire diagnostics).
- N05 p3: both figures returned as two circuits; 29/31 components matched
  (non-MOSFET components), but the 2N7000 broken three-segment channel symbol
  is not recognized (missing_component), producing false connections,
  missing wires and wrong-pin diagnostics (3/17 nets, 37/66 pins).

These failures are intentionally retained and reported; synthetic 100% is not
claimed as blind real-world accuracy.

## Task 6 — Failure diagnostics

`lab/vector_diagnostics.py` emits JSON-safe `scopesense.vector_diagnostic/1`
records for every failed scenario with evidence, raw warning signals, review
hints and connectivity split/merge pair counts. Categories are:

`missing_component`, `missing_supply`, `incorrect_polarity`, `wrong_pin`,
`missing_wire`, `false_connection`, `incorrect_label_association`,
`figure_segmentation_failure`, `unsupported_symbol`.

`tools/vector_complex_bench.py` writes per-row categories in
`vector_complex_results.json` and full review records in
`vector_complex_diagnostics.json` under `tmp/night_bench_phase4/`. Unit tests
exercise each diagnostic category and JSON serialization. Synthetic rows have
zero failure categories (370/370 exact); extra real failures carry concrete
diagnostic records.

## Benchmark evaluator notes and reproducibility

- For large shuffled symmetric circuits, `lab/graph_diff.py`'s hill-climb can
  land in a local optimum even when printed designators prove an exact
  one-to-one match. The benchmark first proves exactness directly from
  component IDs/printed designators, pin names and connectivity (allowing
  two-terminal symmetric orientation flips, and small source permutations for
  positional source IDs). If that proof does not succeed, it calls the
  unmodified `graph_diff.compare_graphs` (with its existing permutation guard
  and a runtime-only compatibility wrapper for the immutable matcher's
  extra-net seed-length error). Ground truth is never altered and no failure is
  hidden.
- Commands (from the repository root after `. .\tmp\env.ps1`):

```powershell
& $py -m tools.vector_complex_bench --out-dir tmp/night_bench_phase4
& $py -m tools.night_bench --pdf-root tmp/input --out-dir tmp/night_bench_phase4/phase1_after --no-extra
& $py -m tools.metamorphic_bench --out-dir tmp/night_bench_phase4/metamorphic_after
& $py -m tools.gap_guard_bench --out-dir tmp/night_bench_phase4/gap_guard
& $py -m ruff check lab/vector_engine.py lab/vector_symbols.py lab/vector_ports.py lab/vector_topology.py lab/vector_diagnostics.py lab/test_vector_ports.py lab/test_vector_topology.py tools/vector_complex_bench.py
& $py manage.py check
& $py manage.py test lab.test_vector_ports lab.test_vector_topology lab.test_vector_gap_guard lab.test_vector_symbols lab.test_general_vector lab.test_metamorphic lab.test_night_bench lab.test_eval_tools lab.test_graph_diff lab.test_vector_trace --noinput
```

## Limitations / next work

- The synthetic suite proves robustness across controlled representations and
  37 topologies, not blind accuracy on arbitrary real schematics.
- Real extra figures expose two concrete generalization gaps:
  1. hand-drawn/broken-channel enhancement MOSFET symbols (N05 2N7000 style)
     are not yet recognized;
  2. open terminal circles and highlighted diode/bridge paths in some real
     exported PDFs leave wire gaps/disconnected pin nets despite correct symbol
     recognition (N10 p1/p3), so topology connectivity can fail even with
     component detection complete.
- The supply placeholder follows the existing graph convention (a review-flagged
  `V` with value `?` and `0` reference) for printed rail labels without a
  drawn source; values are never invented.
- Placement of very dense text near component bodies remains heuristically
  filtered by nearest figure/component context; explicit connector outlines are
  the most reliable way to mark arbitrary net names.

# Night 06 Phase 3 — geometry-aware wire gap guard

Phase 3 keeps Phase 1 and Phase 2 artifacts unchanged. The fixed-threshold gap
bridging in `lab/vector_engine.py` is replaced by an evidence-based guard in
`lab/vector_gap_guard.py`, called only from `_wire_gap_bridges` and its related
`_trace_figure` call. No label/value extraction or other agent code was touched.

## Files and boundaries

- `lab/vector_engine.py`: only `_wire_gap_bridges` and the related
  `_trace_figure` call change; the call passes components, wire strokes,
  junction dots and T-point evidence.
- `lab/vector_gap_guard.py`: new topology/geometry guard and diagnostics.
- `lab/test_vector_gap_guard.py`: focused unit and stress-suite tests.
- `tools/gap_guard_bench.py`: independent deterministic stress benchmark
  writing only under `tmp/night_bench_phase3/` by default.
- `docs/night-06-phase3.md`: this report.

## Task 1 — geometry-aware bridging algorithm

Every candidate must match a concrete wire continuation relation, not only a
distance:

- **Collinear continuation**: transverse direction, opposite body rays,
  gap-aligned vector, and bounded lateral offset.
- **L corner**: perpendicular wire rays, forward (non-backtracking) bridge
  heading at both endpoints.
- **T junction**: branch transverse to the trunk, branch endpoint on the near
  side, body extending away from the trunk, not a through-wire.

For each candidate the guard evaluates:

- local line width (from wire strokes), a width/geometric-scale adaptive slack
  budget `min(max_gap, max(4 * width, 0.08 * local_scale, 1.0))`, keeping the
  configured absolute maximum as a hard cap;
- nearby component geometric scale (local component bbox span, not a global
  page constant) and local body clearance;
- component terminal locations and pin-to-wire association (0.65 pt touch,
  1.9 pt nearest snap window, plus scaled pin-contact radius);
- component footprint/core crossings (15% inset body core) and ambiguous
  bridges from a pin into its own body or across two components;
- wire direction and endpoint/projection contact geometry;
- explicit junction dots and existing T-point evidence in diagnostics;
- global connectivity during sequential bridge acceptance.

Safety rules:

- **No synthetic component short**: a union-find connectivity model tracks
  wire islands, component pins and previously accepted bridges. A candidate is
  rejected if merging its islands would newly connect two distinct terminals
  of any component (this covers capacitor/resistor/inductor/diode gaps and
  multi-step chains). Existing drawn shorts stay connected because bridges are
  only ever added and original wire segments are never removed.
- **No chained false merges**: a new bridge may not touch or cross an unrelated
  wire island or an earlier synthetic bridge; opposing wire ends approaching
  the same interior point of a target segment are treated as an ambiguous
  chain-hop and rejected together; a bridge may not pass through a third wire.
- **No ambiguous terminal/body contact**: distinct terminal contacts at both
  bridge ends, foreign pins near the candidate, multiple terminal identities,
  core crossings, and multiple component bodies are rejected.
- **Conservative ambiguity**: when evidence conflicts or is insufficient, the
  guard leaves the wires open rather than synthesizing a connection.

Symbol geometry, wire segmentation, component recognizers and graph/net
resolution are otherwise unchanged. The guard output retains the legacy bridge
dictionary keys (`mid`, `p`, `q`, `strokes`, `gap`) and adds diagnostic evidence
(`relation`, line width/ratio, scale hint, adaptive limit).

## Task 2 — independent deterministic stress suite

`tools/gap_guard_bench.py` produces **936 deterministic variations**:

- **736 guard-level geometry fixtures** across 23 families × 32 transform
  variants. Transformations cover scales 0.55–1.8, line widths 0.3–3.2,
  rotations 45°–315°, four mirror combinations, reversed endpoints, shuffled
  segment order and translations.
- Families cover true slack repairs (L, T, collinear, multi-gap chain, corner
  near a pin), intentional open gaps above/below 2.8 pt, close independent
  parallel/lateral wires, crossing without/with dot, perpendicular crossing,
  component terminal gaps for C/R/L/D, complete capacitor short and external
  short path, close components, component-body crossings, pin-into-body,
  chained fragments, chain-hop through a third segment, and threshold cases
  just below (2.1–2.75 pt) and above (2.95–3.8 pt) the old threshold.
- **200 end-to-end PDFs** (5 circuit templates × 20 visual recipes × 2 ground
  styles) covering baseline, scales 0.65–1.45, rotations 90/180/270, mirrors,
  split wires (2/4), split symbols, colour/line-width styles, and injected
  corner/collinear/T wire slack including rotated+scaled gap injection.

Ground truth is declared independently in the generators:

- guard fixtures declare segment nets, component pins/nets and expected
  repairable bridge pairs; connectivity is checked by an independent union of
  declared exact contacts, dots and accepted bridges against declared nets;
- end-to-end PDFs declare reference circuit components/pins/nets directly; the
  importer graph is scored with `lab.graph_diff`.

Outputs in `tmp/night_bench_phase3/`: `gap_guard_results.json`,
`gap_guard_summary.md`, `gap_guard_seed_manifest.json`,
`end_to_end_manifest.json` and `pdfs/*.pdf`.

## Task 3 — regression, performance and observed results

### Previous benchmarks (files unchanged)

- Phase 1 development set: unchanged 6/9 exact, 7/9 captured, 2 raster
  abstentions, pin accuracy 0.669, net accuracy 0.630, nominal simulation 5/9.
- Phase 1 synthetic set: 17/21 exact (target ≥17), 0 wrong-confident, pin
  accuracy 0.820, net accuracy 0.814, raw/nominal simulation 1/17 unchanged.
- No regression on previously exact vector cases (`regressions = 0`).
- Phase 2 metamorphic set: **159/165 → 165/165 exact**, wrong-confident
  **6 → 0**; the remaining six scaled capacitor short failures are fixed.
- Phase 2 negative probes: 13/13 false positives 0.

### New Phase 3 stress results (736 guard + 200 end-to-end = 936 variations)

| Metric | Guard fixtures | End-to-end PDFs |
| --- | ---: | ---: |
| Variations | 736 | 200 |
| Captured / abstained | 736 (all) | 200 / 0 |
| Bridge TP / FP / FN | 224 / 0 / 0 | n/a |
| Bridge precision / recall | 1.000 / 1.000 | n/a |
| False-positive variations | 0 | 0 wrong-confident |
| False-negative variations | 0 | 0 |
| Exact connectivity / exact graph | 736/736 (100%) | 200/200 (100%) |
| Pin accuracy | 768/768 (100%) | 1.000 |
| Net / segment accuracy | 1952/1952 (100%) | net 1.000 |
| False component short connections | 0 | 0 |
| Mean / total guard time | 0.062 ms / 0.046 s | extraction 13.2 ms / 2.65 s |

Generator coverage check: every corner/collinear/T gap injection succeeded in
all 10 template×ground variants per gap recipe; all scale/width/rotation/mirror
and split style recipes were evaluated with exact graphs and zero wrong
confidence.

### Iterative counterexamples found while developing the guard

The first guard version passed basic cases but was deliberately stressed until
counterexamples appeared and were fixed with general rules (no per-fixture
special cases):

1. Scaled capacitor gaps below 2.8 pt: prevented by component terminal
   connectivity and footprint/core evidence.
2. Floating wire gap inside a component body and a bridge attached to a pin
   running into the body: added body-core and pin-into-body rejection.
3. Floating-fragment chain near capacitor terminals: blocked by the no-new-
   terminal-short rule plus body core; fragment attachments were rejected.
4. Chain-hop through a perpendicular floating segment (`A--C--B` with 4 pt
   intentional gap): added interior-crossing rejection, accepted-bridge contact
   rejection, and same-target-interior ambiguity rejection.
5. A bridge from a pin-attached wire crossing a two-terminal component's body
   to a floating wire: rejected by core/body rules and verified by a new
   `body_cross_from_pin_open` fixture.
6. True repair near a pin inside a component body was an invalid fixture; the
   fixture was corrected to place leads outside the component footprint while
   keeping the guard rule conservative.

### Limitations and conservative behavior

- This is synthetic stress testing, not blind real-world validation.
- A synthetic bridge never creates a new component terminal short. Complete
  explicitly drawn shorts are preserved, but an external wire path with a slack
  gap that would complete an intentional short is treated as ambiguous and not
  synthesized.
- The absolute configured `max_gap` (default 2.8 pt) remains a hard upper bound;
  the adaptive line-width/scale budget can only tighten it for ambiguous/thin
  cases.
- Component footprint/core checks are conservative for symbols whose bounding
  box includes empty corner regions; a legitimate wire repair routed through a
  component's inner 15% core will remain open rather than risk a false bridge.
- Tiny collinear `<0.2 pt` gaps are below the bridge lower bound and are
  already in the resolver's touch tolerance; no synthetic bridge is needed.

## Commands

```powershell
. .\tmp\env.ps1
& $py -m ruff check lab/vector_engine.py lab/vector_gap_guard.py lab/test_vector_gap_guard.py tools/gap_guard_bench.py
& $py manage.py check
& $py manage.py test lab.test_vector_gap_guard lab.test_vector_symbols lab.test_general_vector lab.test_metamorphic lab.test_night_bench lab.test_eval_tools lab.test_graph_diff --noinput

. .\tmp\env.ps1
& $py -m tools.gap_guard_bench --out-dir tmp/night_bench_phase3
& $py -m tools.night_bench --pdf-root tmp/input --out-dir tmp/night_bench_phase3/phase1_after
& $py -m tools.metamorphic_bench --out-dir tmp/night_bench_phase3/metamorphic_after
```

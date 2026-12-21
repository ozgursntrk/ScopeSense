# Night 06 Phase 2 — symbol fixes, universal recognition, metamorphic stress

Phase 1 (`a7a41ed`) was preserved. Phase 2 adds context-aware vector symbol
recognition, fixes the two Phase 1 benchmark failures at their root causes, and
adds a separate deterministic metamorphic stress benchmark. All evaluation data
is local or synthetically drawn offline; no network, downloads, external APIs or
blind real-world claims are involved.

## Commands

```powershell
. .\tmp\env.ps1
& $py manage.py check
& $py manage.py test lab.test_vector_symbols lab.test_general_vector lab.test_metamorphic --noinput
& $py -m ruff check lab/vector_engine.py lab/vector_symbols.py lab/test_vector_symbols.py lab/test_metamorphic.py tools/metamorphic_bench.py
git diff --check

. .\tmp\env.ps1
& $py -m tools.night_bench --pdf-root tmp/input --out-dir tmp/night_bench_phase2/phase1_after
& $py -m tools.metamorphic_bench --out-dir tmp/night_bench_phase2 `
    --phase1-before tmp/night_bench_phase2/phase1_before.json `
    --phase1-after tmp/night_bench_phase2/phase1_after/results.json
```

Phase 1 artifacts stay under `tmp/night_bench/`; Phase 2 artifacts are separate
under `tmp/night_bench_phase2/` (variation PDFs, `variation_manifest.json`,
`metamorphic_results.json`, `metamorphic_summary.md`, negative probe PDFs and
`phase1_before.json`).

## Task 1 — root-cause fixes for the two Phase 1 failures

### Horizontal IEC box resistor (`box_resistor_horizontal_rc`)

`_rect_corners` previously derived `mid_a`/`mid_b` and `axis` from the path's
starting corner and winding. For reportlab's standard horizontal `canvas.rect`
path, the axis pointed opposite to the short-side midpoint pair, so the lead
check looked inward and rejected a valid resistor. `rect_corners` in
`lab/vector_symbols.py` now:

- identifies the two opposite short sides from edge lengths,
- always defines `axis` from `mid_a` toward `mid_b`,
- accepts any starting corner, winding direction, rotation and scale within
  geometric limits.

The lead evidence is checked outward from `-axis` at `mid_a` and `+axis` at
`mid_b`, independent of how the PDF path was authored.

### Diode triangle consumed as open-triangle ground (`diode_rectifier`)

`_find_grounds` recognized open triangle grounds before `_find_diodes` and did
not inspect the apex context. A diode triangle with an anode lead at its base
midpoint therefore looked like a ground triangle and was consumed first.
Triangle recognition is now shared in `lab/vector_symbols.py` and checks
surrounding evidence:

- a cathode bar near the apex and an apex terminal/bar identify a diode;
- multiple base-interior inputs, internal short sign strokes or an apex output
  identify an op-amp-like triangle and are not accepted as ground/diode;
- ground triangles require exactly one base-midpoint stem, no apex contact, no
  internal glyphs and a free apex;
- a triangle with wires touching vertices or multiple terminals is rejected.

## Task 2 — universal symbol recognition (`lab/vector_symbols.py`)

`lab/vector_engine.py` keeps only small wrappers for `_find_grounds`,
`_rect_corners`, `_find_resistors` and `_find_diodes` (plus a five-line
path-direction normalization inside `_find_bjts`). Label/value and trace
functions (`join_component_labels`, `_normalize_value`,
`attach_component_labels`, `_assign_component_names`, `_trace_figure`,
`_rebuild_graph_nets`) were not modified.

Recognizers combine shape with terminal/surrounding geometry:

- **ANSI zigzag resistors**: single-stroke body inside an optional lead path,
  reversed/rotated/mirrored polylines, and split diagonal-segment chains with
  collinear sub-segment simplification. At least one terminal contact is
  required; two contacts get confidence 0.90, one 0.68, isolated zigzags are
  rejected.
- **IEC rectangular resistors**: single closed paths in every winding/rotation,
  multi-stroke rectangles, collinear-split sides, and sides split around a lead
  tap. Both short-side midpoint leads must leave outward and no unexpected
  stroke may touch the rectangle boundary. Isolated boxes and boxes with leads
  on the long sides are rejected.
- **Diodes**: closed or three-edge split triangles, reversed winding, arbitrary
  orientation/vertical/horizontal, single or split collinear cathode bars,
  straight or segmented leads and through-wires. Diode polarity is
  anode = base midpoint, cathode = apex with bar. Cathode bar and a base
  midpoint terminal are required; isolated triangle-plus-bar shapes stay
  unclaimed.
- **Grounds**: three ground families are recognized — stacked decreasing bars
  (horizontal/vertical/rotated, scaled), open triangle grounds (closed or split
  edges), and a fork/chassis ground (bar + stem + three free teeth). Stacked
  bars require a stem at the wide bar midpoint; triangle grounds use the
  context checks above; fork teeth must be local, evenly placed and free-ended.
- **Other symbol geometry**: BJT collector/emitter branch paths now accept
  reversed point order (fixed during metamorphic testing); op-amp triangles are
  kept distinct from grounds/diodes; existing source, capacitor, BJT and op-amp
  recognizers were preserved.

Ambiguous/lower-evidence symbols receive lower confidence instead of a high
confidence guess.

## Task 3 — metamorphic benchmark (`tools/metamorphic_bench.py`)

`build_variation_specs` builds **165 deterministic variations** from five
independent circuit templates (`rc_zigzag`, `rc_box`, `diode_rectifier`,
`opamp_inverting`, `bjt_ce`) × 33 recipes. Every variation is checked with
`lab.graph_diff.compare_graphs` so the transformed/renamed reference graph is
electrically equivalent to its base graph before any PDF is evaluated.

Transformation coverage:

- reversed path point orders / swapped line endpoints;
- shuffled primitive/component drawing order;
- changed page placement (center/top-left/top-right/bottom-left/bottom-right);
- uniform scales 0.65, 0.85, 1.25, 1.45;
- colour palettes and line widths;
- equivalent node/designator renaming;
- horizontal/vertical mirroring and mirror combinations;
- whole-figure rotations 90/180/270 degrees;
- wires split into 2/3/4 collinear strokes;
- symbols split into separate strokes (zigzag segments, box edges, diode
  triangle and bar, ground triangle);
- combinations of the above (mirror + reverse + split, rotation + scale + mirror,
  rename + mirror + colour, etc.);
- all three ground families distributed across variations
  (`bars` 53, `triangle` 59, `fork` 53).

PDF rendering uses reportlab `invariant=1` with deterministic seeds. Negative
probes add 13 shapes that must not become components (isolated boxes/split
boxes, wrong-side leads, isolated single/split zigzags, isolated triangles,
triangle vertex loops, parallel bars without a second lead, stacked bars without
stem, diode with no contacts, op-amp triangle without signs/feedback, random
grid, text only).

## Task 4 — Phase 1 before/after comparison and expanded stress results

Original Phase 1 benchmark was not modified. Before/after comparison of
`tmp/night_bench/` (before) and `tmp/night_bench_phase2/phase1_after/` (after):

| Metric | Development before | Development after | Synthetic before | Synthetic after |
| --- | ---: | ---: | ---: | ---: |
| Cases | 9 | 9 | 21 | 21 |
| Captured / abstained | 7 / 2 | 7 / 2 | 17 / 4 | 17 / 4 |
| Exact graph | 6 | 6 | 15 | **17** |
| Wrong confident | 0 | 0 | 2 | **0** |
| Pin accuracy | 0.669 | 0.669 | 0.787 | **0.820** |
| Net accuracy | 0.630 | 0.630 | 0.757 | **0.814** |
| Component precision / recall | 1.000 / 0.644 | 1.000 / 0.644 | 1.000 / 0.792 | 1.000 / 0.819 |
| Raw / nominal simulation | 0 / 5 | 0 / 5 | 1 / 17 | 1 / 17 |

Recovered original failures: `box_resistor_horizontal_rc` and
`diode_rectifier`. Regressions on previously exact vector cases: **0**.
Wrong confident IDs before `["box_resistor_horizontal_rc", "diode_rectifier"]`,
after `[]`. Phase 1 targets met: exact ≥17, zero original wrong confident, zero
regressions.

### New metamorphic stress set (165 variations)

- Captured 165/165; abstained 0; exact strict 159/165 (96.4%).
- Component precision/recall 1.000/1.000; weighted pin accuracy 0.995, net
  accuracy 0.989; mean extraction 0.0136 s (median 0.0108 s, total 2.24 s).
- Error categories: `exact` 159, `wrong_confident` 6. Failure subcategory:
  `wrong_confident_shorted_passive_pins` 6.
- By template: `diode_rectifier` 33/33, `opamp_inverting` 33/33, `bjt_ce`
  33/33, `rc_zigzag` 30/33, `rc_box` 30/33.
- By ground style: bars 51/53, triangle 57/59, fork 51/53.
- Remaining failures are specifically `scale_065`, `scale_085` and
  `rotate90_scale_mirror` (scale 0.85) on the two RC templates. All components
  are detected (precision 1.0), but the capacitor's two leads become shorted
  to one net: at scale 0.85 the plate/lead gap becomes 2.55 pt and at 0.65 it
  becomes 1.95 pt, below the existing `_wire_gap_bridges(max_gap=2.8)` bridge
  tolerance in `vector_trace`/`vector_engine` wiring. This is an observed
  scale-related wrong-confident limitation of wire-gap bridging outside the
  allowed symbol-geometry functions; it is reported, not hidden.
- Negative probes: 13/13 no false positives (all abstained).

## Task 5 — reliable families, failing conditions and integration notes

Reliable across the stress set and focused tests:

- ANSI zigzag (single, split, reversed, mirrored, rotated, scaled); IEC box
  (single, split, split sides, reversed, rotated, scaled); diodes (split
  triangle/bar/leads, vertical/mirrored, polarity); ground bars/triangle/fork
  in horizontal/vertical/rotated forms; op-amp polarity and triangle separation;
  BJTs including reversed branch paths; sources/capacitors at normal spacing;
  revised node/designator names; reordered drawing order; position/colour/width
  changes.

Failure / wrong-connection conditions found:

- Capacitor lead gap scaled below the fixed 2.8 pt wire-gap bridge tolerance is
  bridged into a short between the two capacitor pins; the result has no
  unknown/review flags and high confidence, so it is classified as
  `wrong_confident_shorted_passive_pins`.
- Split-stroke metamorphic templates intentionally do not split source circles,
  capacitor plates, op-amp triangles or BJT bodies; split support is implemented
  and tested for zigzag/box/diode/ground triangles and diode bars.
- Ambiguous triangles need terminal/context evidence; isolated shapes and
  vertex-wired loops abstain rather than produce components.

Integration needs:

- If output shorting under small scaled capacitor gaps must be fixed, adjust
  wire-gap bridging to avoid bridging across recognized component bodies/pin
  pairs (outside the Phase 2 symbol-geometry file boundary).
- Keep Phase 1 benchmark and Phase 2 stress outputs separate; do not tune
  references or tests to hide failures.

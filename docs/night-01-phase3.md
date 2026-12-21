# Night 01 Raster — Phase 3 technical notes

Phase 3 turns recognized symbol pins and traced wire geometry into an
electrically audited graph while keeping review-only raster output explicit.
`lab/raster_wires.py` and `lab/circuit_graph.py` remain untouched.

## Ground net naming

`resolve_pin_nets` returns ground anchors; `lab/raster_import.py` previously
passed `"0"` through `preferred_names`, but `assign_net_names` sanitizes that
string to `"n0"`. Ground roots are now passed through the dedicated
`ground_roots` channel while `"0"` is removed from `preferred_names`.
Ground symbols, ground labels and direct ground-to-pin contacts therefore
share SPICE node `0`.

## Supply, ground and port recognition (`lab/raster_ports.py`)

- Classifies schematic tokens: ground (`GND`, `AGND`, ...), symbolic rails
  (`VCC`, `VDD`, `VEE`, `VSS`), numeric voltage labels (`+5V`, `+12V`,
  `-15V`, `3V3`, ...), input/output/bidirectional ports (`Vi+`, `Vi-`,
  `Vo+`, `Vo-`, `VIN`, `VOUT`, ...), test points and conservative named nets.
- Uses PDF text-layer geometry mapped through the preserved crop transform;
  falls back to a built-in local template OCR for clean raster lettering when
  no text-layer label overlaps the crop. No network, downloads or new packages
  are used; if no local font is available OCR is skipped with a warning.
- Detects hollow open-circle terminals geometrically (ring contour attached
  to a substantial wire component) and excludes text glyph counters such as
  `o` or `9`.
- A label only attaches to a wire, pin, ground symbol or open circle when a
  geometric anchor is within a local distance threshold. Numeric voltage
  labels next to source symbols are treated as component values, not global
  nets; repeated numeric labels with multiple independent sources are kept
  separate with an ambiguity warning. Repeated explicit net/rail labels merge.
- `lab/raster_import.py` resolves alias groups onto resolver roots and writes
  `graph["ports"]`, `graph["supplies"]`, `graph["ground_labels"]` and
  `graph["net_aliases"]` with evidence and resolved net names.

## Pin-to-wire joint reconstruction (`lab/raster_connectivity.py`)

`reconstruct_connectivity` combines recognized pin points, traced segments,
verified junctions, port circles and the crop ink mask. It only adds short
inferred bridge segments when geometry and ink agree:

- `pin_segment_bridge`: pin near one or more traced segments (fragmented
  tracer output ending around a pin is merged through the pin point).
- `wire_fragment_bridge`: tiny endpoint-to-endpoint gaps with ink continuity.
- `pin_abutment`: directly touching leads from different components (for
  example a BJT emitter abutting an emitter-resistor lead).
- `pin_gap_bridge`: short collinear gaps with high ink continuity, outward
  direction agreement and no third-symbol occlusion.
- `gap_pin_wire`: short missing lead/wire stub between a pin and a trace.
- `pin_to_port` / `port_terminal_bridge`: base pins and cleaned wire ends
  joined to open-circle port terminals.
- Ambiguous multi-candidate ties are not guessed; they become
  `ambiguous_contact` review items. Low-confidence pins resolved by wire
  geometry remain warnings, while uncertain symbols stay out of the graph.

Each inferred link carries a method, confidence and evidence in the graph
wire evidence; original tracer segments keep their original evidence kind.

## Electrical completeness audit

`audit_electrical_completeness` separates schema validity from electrical
completeness. Graph schema issues still come from `validate_graph`. The audit
adds findings for floating pins, intentional ports/test points, missing
positive supply on active circuits, ground loss, open transistor terminals,
suspected shorts (with a non-blocking warning for intentional diode-connected
BJT/MOSFET ties), unresolved ambiguous contacts and disconnected component
islands. Results are stored in `graph["electrical_audit"]`; blocking findings
and warnings are mirrored into graph unknowns and warnings. Missing values or
any electrical blocker force `auto_grade_ready = false`; review drafts preserve
teacher-facing uncertainties and evidence.

## Raw confidence vs automatic-use policy (`lab/raster_confidence.py`)

The artificial 0.78 pin-confidence cap was removed. Pin/symbol `confidence`
remains the raw recognition score; `annotate_pin_result` adds a separate
policy decision (`policy_accepted`, `raw_confidence`, reasons) using
`phase3-conservative-v1` thresholds (0.55 pin/symbol minimum). The calibration
report computes confidence distribution, reliability bins, Brier score,
expected/max calibration error, coverage-accuracy thresholds, wrong accepted
pins, raw high-confidence wrong pins and polarity confusion matrices.

## Validation and benchmark (`tools/raster_connectivity_bench.py`)

- Original 138-sample dataset (`seed=471`) is preserved unchanged.
- Phase 3 adds 500 deterministic samples: 340 wired-heavy single symbols
  (around 68% wired) and 160 multi-component circuits (500 components, 340
  edges, abut/short-lead/wire styles, mixed rotations/mirrors/scales/thickness/
  blur/noise/JPEG). Ground truth comes from renderer transforms and explicit
  placement/net definitions, independent of recognition.
- Hand-verified real PDF connection references for `tmp/input/newlab/3.pdf`
  and `5.pdf` live in `lab/test_raster_connectivity.py` and are also checked by
  rendering the actual local pages with the explicit local `ic.onnx` model.
- The benchmark reports end-to-end recognized-pin connectivity and
  oracle-pin connectivity before/after reconstruction, isolating the joint
  reconstruction gain from pin-recognition errors.

Run from the worktree root:

```powershell
. .\tmp\env.ps1
& $py tools/raster_connectivity_bench.py --out tmp/phase3_metrics.json
& $py manage.py test lab.test_raster_pins lab.test_raster_connectivity lab.test_night_raster --noinput
```

Known limitations: collinear external wires remain geometrically ambiguous for
raw pin-tip placement; dense/overlapping symbol crops can still lower raw pin
accuracy; scalar numeric label OCR is conservative and may abstain on very
small letters; unlabeled bare wire stubs are not promoted to named ports.

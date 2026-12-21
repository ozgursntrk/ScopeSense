# Night 02 — Raster wire reconstruction

## Public API

`lab.raster_wires.trace_wires(rgb, detections)` is a pure OpenCV/NumPy entry point:

- `rgb`: `HxWx3` uint8 RGB crop, top-left origin.
- `detections`: list of `{id, class, box, score}` with normalized top-left `xyxy`
  boxes and `SINA_CLASSES` values.
- Returns JSON-safe `{segments, junctions, contacts, warnings}` in crop pixels:
  - `segments`: straight wire pieces `[[x1,y1],[x2,y2]]`.
  - `junctions`: `{point, kind: "dot"|"tee", verified}`.
  - `contacts`: geometric `{id, point, side, confidence}` box-side contacts.
  - `warnings`: ambiguous/low-confidence contacts, unverified junctions and
    invalid-input notices.

## Pipeline

1. **Preprocess**: grayscale, local paper flattening via morphological closing,
   Otsu threshold, tiny-speck removal. Large inputs are traced at a bounded
   working resolution and mapped back to crop pixels.
2. **Mask component interiors**: detection boxes are zeroed, leaving visible
   leads outside the box. Overlapping boxes are masked as a union.
3. **Skeleton and graph**: Zhang-Suen thinning, staircase/elbow cleanup,
   node-cluster/chain tracing, short-spur pruning and collinear tiny-gap
   bridging. A separate boundary scan recovers leads that thinning erases
   (filled arrowheads, squeezed leads between nearby boxes).
4. **Contacts**: endpoints approaching a box side are ray-extended to the exact
   side, validated against external ink, and snapped to the geometric boundary.
   Text clusters, hollow terminal-ring hooks, arrows and nearby lettering are
   suppressed; close but distinct pins stay separate and ambiguous corner or
   multi-box contacts emit warnings.
5. **Junctions**: filled dots are verified from ink thickness (distance
   transform peak plus thick core), T junctions from arm geometry, and
   ordinary intersections stay unconnected. Non-right-angle crossings that
   skeletonise into two short-bridged nodes are recombined into one crossing
   (or one verified dot). A W/H-style real bridge between collinear wires is
   preserved as two tees.
6. **Output**: segments are split at contacts, corners, dots and tees and
   sorted deterministically. A `dot`/`tee` junction point is shared by all
   incident segments so `lab.circuit_graph.resolve_pin_nets` connects them;
   ordinary crossing segments pass through with no shared endpoint.

## Verification

`lab/test_night_wires.py` uses only procedural fixtures and fixed-seed
perturbations, and validates connectivity through `resolve_pin_nets` after
pixel-to-page coordinate conversion. Covered cases include:

- ordinary crossings (right-angle and angled 15–90°), verified dots, tees and
  tee-with-dot;
- tiny scan gaps vs wide gaps, near-parallel wires and close pins;
- hidden wires across masked boxes and symbols with contacts on 3–4 sides;
- rotated passives (35°, 70°, -40°), skewed scans, multiple resolutions,
  Gaussian noise/blur/illumination gradients and dense mixed sheets;
- lettering suppression, ambiguous-contact warnings and invalid/blank inputs.

Local crops `tmp/input/newlab/c0.png…c10.png` were inspected with detections
converted from `tmp/input/ic.json` through `SINA_CLASSES`; all contacts lie on
their reported box sides and attach to a predicted segment, with no resolver
conflicts.

## Limits

- The tracer assumes dark ink on a light background; inverted or heavily
  noisy inputs with >18% dark pixels are skipped with a warning.
- Realistically sized filled junction dots are required (roughly at least
  2× the stroke width across); an extremely small dot on a blurred crossing can
  be indistinguishable from the crossing ink.
- Decorative ink that physically touches a wire can still leave small
  non-electrical branches; it is pruned when it forms a free V/leaf cluster.

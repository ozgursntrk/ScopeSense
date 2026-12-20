# Offline raster import (branch `codex/night-01-raster`)

## Opt-in activation

`lab.local_import.local_handout` keeps its existing vector, literal and BJT
paths by default. The raster path is enabled only when `SCOPESENSE_SINA_MODEL`
points at an existing local `.onnx` file. A missing, non-ONNX or failing model
never triggers a download or the legacy detector; failures are reported as
warnings/staff-only review metadata.

## Bounded processing

- Only pages without an already extracted vector/literal/BJT section are
  considered, so those sections are not duplicated.
- Image regions come from `lab.pdf_geometry.extract(...)["images"]`. Each
  region is rendered through `lab.assistant.render_page(..., size=1550)` and
  must show orthogonal line evidence before detection.
- At most 6 image regions per page and 12 figure regions per handout are
  processed. Crops are downscaled to at most 1200 px per side and 1.2 MP;
  rendered pages are capped at 4 MP.
- Detections from `lab.detector._sina_detect` are validated and assigned
  deterministic IDs (`R1`, `C1`, `Q1`, ...). Malformed boxes/classes are
  skipped with warnings.
- `lab.raster_wires.trace_wires(rgb, detections)` is imported optionally with
  an `ImportError` guard. Tests can inject a fake at
  `lab.raster_import.trace_wires` or `lab.raster_wires.trace_wires`.

## Coordinates and graph

The crop transform (render size/scale, crop pixel box, working scale,
PDF-point bbox) is stored in `graph["source"]["raster"]` and summarized in
`source["crop_pixels"]`, `source["render_scale"]` and
`source["working_scale"]`. Crop points are top-left pixels; page points are
PDF points with bottom-left origin and inverted Y, computed by
`lab.raster_import.crop_point_to_page`.

Reliable contacts (confidence >= 0.5) mapped to the two opposite sides of a
passive `R`, `C` or `L` become pins `a` and `b`. Values stay `?`, and every
component records `missing_value` and `uncertain_orientation` unknowns. Active
or polarized symbols (`Q`, `M`, `E`, `D`, `V`, `I`) never receive assumed
polarity or pin order; their figures remain incomplete.

Normal reviewable drafts are emitted only when the shared graph validates
(`lab.circuit_graph.validate_graph`) with complete passive contacts, verified
junctions and no conflicts. Otherwise the figure is returned in
`incomplete_figures` with `staff_only: true`, `auto_grade: false`,
`draft_emitted: false`, `warnings`, `symbols`, `wiring`, `crop` and a partial
`graph`, without invented source/readings/questions. Incomplete-only results
still keep the existing response keys (`method`, `circuits`, `steps`, `pages`,
`source`, `warnings`) with `circuits: []`.

## Wire tracer

`lab.raster_wires.trace_wires` returns JSON-safe `segments`, `junctions`,
`contacts` and `warnings` in crop pixels. It thresholds ink, masks symbol
boxes, thins wires, traces paths, detects junction dots/T-junctions and keeps a
bare crossing unconnected (no junction). Contact IDs are the caller's
deterministic IDs; sides are geometric only.

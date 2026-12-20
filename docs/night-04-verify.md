# Night 04 — graph/netlist consistency

`lab.graph_audit.audit_graph(graph, netlist)` compares an extracted Circuit
Graph with the current SPICE rows before `handout.review()` attaches graph
views or pin data.

## Policy

- Safe edits preserve source geometry and the reconstructed view: row order,
  passives reversed, equivalent SI values, same-family model aliases, global
  node/component renaming, and `?` graph values filled from the netlist.
  Reconciled copies update only component IDs, pin net names, values/models,
  derived rows/nets and stale `missing_value` unknowns; source strokes, points,
  bboxes, wires, junctions and labels are unchanged.
- Material disagreements are flagged and suppress stale graph pin data and the
  reconstructed SVG: pin swaps (BJT C/B/E, MOSFET D/G/S/B, op-amp
  output/plus/minus, diode/source polarity), non-ground op-amp reference nodes,
  concrete value/model-polarity changes, missing/extra parts, added supplies,
  and malformed graph/netlist data.
- A manual netlist edit is never overwritten. On mismatch the result keeps the
  netlist and exposes only a netlist-driven `views.optimized` fallback (no
  `views.reconstructed`, no top-level `graph`). The original graph stays in
  `result["input"]["graph"]` so repeated manual rechecks keep reporting the
  disagreement until the netlist is fixed.
- A graph whose pins have no resolved nets is kept with an explicit
  `unverified_graph_pins` flag and component-level checks only. A single 0 V
  drive source in a passive drawing's netlist is tolerated because it is the
  conventional synthetic AC row; any other added source is material.
- Simulation convergence (`ok`) is independent of consistency; mismatches set
  `check=True`, append warnings and add structured `graph_issues`.

## Outside this file's ownership

`lab/import_jobs.py` was not changed (not an assigned file). Its disk cache
calls `handout._apply_graph_views()` on refresh, so edited cached drafts are
re-audited, but `CACHE_VERSION` was not bumped and cache serialization itself
was not redesigned. In-memory `_JOBS` entries created by an older process keep
their old payload until restart/expiry. A future change should consider
versioning cached graph-derived views or dropping `views`/`graph` from cached
drafts and rebuilding them on load.

# Night 04 — Phase 2 notes

## 1. Import cache consistency (`lab/import_jobs.py`)

- `CACHE_VERSION` stays `v6` for compatibility with existing API tests, while
  the internal cache namespace uses `CACHE_REVISION = "v7"` through
  `CACHE_KEY_VERSION = "v6.v7"`. The revision is part of the in-memory digest
  and disk filename hash, so old graph/SVG cache entries are never loaded.
- Disk payloads are validated (`_valid_cached_result`); malformed JSON, invalid
  shapes, expired files and unreadable entries are removed and treated as a
  cache miss instead of crashing or showing corrupt data.
- Writes are atomic (unique temporary file + `os.replace`). Disk and memory hits
  pass through `_refresh_cached_drawings()` so graph views/relations are
  re-audited against the saved netlist and stale reconstructed SVG/pin data is
  suppressed. Corrupt memory entries are dropped and regenerated.
- Manual edits are preserved: OK items keep edited netlist/config/fields while
  derived views/warnings are refreshed; incomplete items are re-reviewed from
  the latest item netlist/config (not an older input snapshot), retaining
  `values` and `original_wiring`.
- Owner is part of both the memory digest and disk key; cross-owner status and
  cache reuse are rejected. The in-process lock serializes simultaneous
  submissions of the same PDF so one active job is shared and Gemini is called
  once. Cross-process duplicate work is not covered by this lock.

## 2. Electrical sanity engine (`lab/electrical_audit.py`)

`audit_circuit(net, cfg=None, simulation=None)` returns structured issues with
`severity` (`error` definite fault vs `warning` suspicion), `code`, `category`,
`component`/`nodes` and English messages.

- Reuses existing `wiring_warnings` / `electrical.check_rows` behavior instead
  of re-implementing it, and adds checks for floating/dangling nodes, missing
  DC bias/return paths, shorted parts and conflicting supplies, unconnected
  transistor pins, suspicious BJT C-E and MOSFET D-S orientation, MOSFET
  gate/bulk problems, op-amp feedback polarity/bridges/output shorts, supply
  polarity and unloaded/undriven rails, wrong measurement/source settings, and
  physically implausible simulation data (non-finite/negative values, output
  beyond rails, output-node mismatch, reverse-active devices).
- Valid comparator (open-loop and regenerative as a suspicion only),
  oscillator, current-mirror/current-source, open-collector/open-drain and
  intentional diode-clipping circuits are kept clean/no-error. Diagnosis never
  rewrites pins.
- `handout.review()` merges audit warnings into existing `warnings`/`check`
  flags after the existing wiring checks.

## 3. Mutation benchmark (`tools/electrical_mutation_bench.py`)

- 18 known-good reference circuits generate 234 deterministic variations:
  36 controls (original + reordered rows) and 198 faults across broken wires,
  open transistor pins, BJT C/E swaps, MOSFET D/S swaps, op-amp input swaps,
  shorted resistors, removed/reversed supplies, feedback rewiring, wrong
  measurement nodes and missing loads.
- Every variation carries an explicit physical rationale and independent
  structural reference validation (`validate_references`) that does not call
  the audit engine.
- Latest measured result: precision 1.000, recall 1.000, FPR 0.000
  (TP=198, FP=0, FN=0, TN=36; reference validation issues 0). The CLI prints
  per-type TP/FP/FN/TN, precision, recall and FPR (`--json` for raw data).

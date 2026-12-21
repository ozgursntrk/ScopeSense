# Sprint 1 · Three PDF-backed teaching activities and catalog identity

This branch owns only the reviewed catalog/seed metadata, the reviewed-edition
offline path and focused tests. It adds no routes, migrations, dependencies or
front-end changes.

## Supported handout sections

All three adaptations are scoped to the named page and section only. A PDF
produces one reviewed teaching lab; other pages and figures are not claimed as
solved. Exact SHA-256 digests are data identity only, never a filename or title
check.

| Source PDF | SHA-256 digest | Named section | Teaching adaptation |
| --- | --- | --- | --- |
| `RC-handout.pdf` (page 1) | `45f843342273d4fa3e929618e3165ce6721bd246a7e9e6c8ad8ff11641081d32` | Page 1, RC low-pass filter | `V1 in 0 0`, `R1 in out 1k`, `C1 out 0 100n`; 1 V peak sine at 1 kHz = 2 Vpp input, 0 V offset; output `out` is across C1 to ground. |
| `EE315_Exp1.pdf` (page 7) | `3d039a443cbc4991c19e1a1ac2b2c7b60adf6a4f88ac88da7990a375029a4d61` | Page 7, Part 2 step 3 | Series diode `D1 in out DRECT` feeding `R1 out 0 1k`; 1 kHz triangle, 5 V peak. This is not step 2 (voltage across the diode) and not step 4 (sine drive). |
| `EE315_Exp3.pdf` (page 1 Fig. 2 and page 2 step 2a) | `7a17f174d0e280ab0d991a412e94259117855d6229d3f48111cfe1565b96e9be` | Page 1 Figure 2 and page 2 step 2a | DC-only voltage-divider bias: `V1 vcc 0 10`, `R1 vcc b 220k`, `R2 b 0 51k`, `RC vcc out 4.7k`, `RE e 0 1k`, `Q1 out b e Q300`. `Q300` approximates beta 300 and includes finite beta and Early effect. No supply ripple is modeled. |

### RC low-pass filter (page 1)

- Time constant: `RC = 1 kΩ × 100 nF = 100 µs`.
- Handout-specific readings: `vpp` (V), `rms` (V), `gain` (dB), `phase` (°),
  all at 5% tolerance. The canonical seeded example also keeps its existing
  `frequency` reading at 2% tolerance.
- ngspice at 1 kHz: `vpp = 1.693331 V`, `rms = 0.598677 V`,
  `gain = -1.445070 dB`, `phase = -32.141907°`; the input trace spans
  2.000 V peak-to-peak.
- Pre-lab questions: time constant (`0.0001 s`) and −3 dB cutoff
  (`1591.55 Hz`). No question is skipped.
- The reviewed mode is additive. Sending the RC handout through the normal
  printed-netlist offline extractor still returns the one printed-netlist draft
  with the existing `vpp` reading; it is not hijacked by the reviewed
  adaptation.

### Diode series rectifier (EE315 Experiment 1, page 7 Part 2 step 3)

- Topology: `D1` is in series from `in` to `out`, and `R1 = 1 kΩ` loads `out`
  to ground. `DRECT` is a teaching approximation of the specified rectifier.
- Drive: 1 kHz triangle, 5 V peak; output is `out` relative to node `0`.
- Readings (all 5% tolerance): `vpp` (V) = `4.395297`,
  `rms` (V) = `1.695587`, `offset` (mean output, V) = `0.986566`.
- Pre-lab question: peak resistor current with an assumed 0.7 V drop
  (`0.0043 A`). No question is skipped.
- The reviewed draft warning explicitly names page 7 Part 2 step 3 and warns
  against confusing it with step 2 or step 4.

### Voltage-divider bias DC adaptation (EE315 Experiment 3, p. 1 Fig. 2)

- Source: a single 10 V DC supply, no ripple or transient sine amplitude.
  The internal AC probe uses 1 kHz only for small-signal reference data; the
  transient input amplitude is zero.
- Only one supported DC scalar is graded: `dc` with label
  **“Collector voltage (to ground)”**, unit V, 5% tolerance. It is the
  collector-to-ground voltage `V(out)`, never `VCE`.
- ngspice operating point: `V(b) = 1.737751 V`, `V(out) = 4.933300 V`,
  `V(e) = 1.081503 V`, and `VCE = V(out) - V(e) = 3.851796 V`.
- Independent check with the unloaded divider and finite beta 300 (no Early
  effect): `VB = 1.881919 V` unloaded estimate, `RTH = 41.402 kΩ`,
  `VB ≈ 1.734 V`, `VE ≈ 1.077 V`, `VC ≈ 4.956 V`, consistent with SPICE
  within the model differences.
- Textbook estimate ignoring base current with `VBE = 0.7 V`: `VB = 1.882 V`,
  `VE = 1.182 V`, `IC ≈ 1.182 mA`, `VC ≈ 4.445 V`, `VCE ≈ 3.263 V`. This is
  explicitly distinguished from the SPICE operating point in the seeded source
  text.
- Manual prompts, not auto-graded, are stored in `config.discussion`: measure
  and compare `IB`, `IC`, `VB`, `VE`/`VBE`, and `VCE = Vout − Ve` (collector
  to emitter, not collector to ground). In the reviewed draft flow these five
  prompts are skipped for grading and kept for discussion, with the standard
  skip notice; only the pre-lab unloaded-divider question is graded.
- No physical transistor measurement is claimed. The legacy
  “BJT bias under supply ripple” record remains available for existing
  records but is never tagged as the DC handout activity.

## Seeded catalog and showcase identity

`manage.py demo` is additive and idempotent on both a fresh database and an
already seeded baseline database:

- Fresh normal count remains `3 + len(LIBRARY)`; after adding the separate DC
  catalog entry that is `3 + 14 = 17` experiments.
- On an already seeded baseline (16 experiments), the missing additive DC
  catalog record is created while existing labs, grades, sessions, questions
  and instructor work are preserved.
- Canonical records are matched by full seeded content identity rather than
  title alone. A same-title unrelated record or a record with changed
  parameters is not overwritten and never receives a key.
- `showcase_key` is returned as top-level metadata by `views.summary`, so both
  `GET /api/labs/` items and `GET /api/labs/<id>/` details carry it. It is
  `null` on every other record.

| `showcase_key` | Canonical seeded record | Student title |
| --- | --- | --- |
| `rc-lowpass` | Existing RC example | RC low-pass filter |
| `diode-halfwave` | Existing `ee1` catalog example | Diode transfer curve |
| `bjt-bias` | Additive `ee3dc` DC catalog example | Voltage-divider bias |

Keys require a canonical seeded Practice experiment that is published,
unarchived and ungrouped. They are absent on unpublished drafts, archived
records, exam-mode copies, unrelated same-title records, modified parameters,
and duplicate copies (the lowest canonical primary key wins deterministically).
Metadata never authorizes an operation; detail, role checks and per-user
progress remain authoritative. No numeric primary key is hardcoded.

The legacy supply-ripple catalog entry remains in `LIBRARY` for existing
records and its seeded record stays usable, but the Experiment 3 edition
digest maps to the additive `ee3dc` DC adaptation for reviewed imports.

## Reviewed edition and instructor-review flow

- `local_import.reviewed` uses the SHA-256 digest of the uploaded bytes.
  Renaming an identical PDF still matches the reviewed edition. A changed
  document with the same filename has a different digest and is rejected with
  “No reviewed edition found”; it remains unverified.
- Reviewed imports return one draft circuit per exact edition, with explicit
  source page/step links in the top-level `steps` and circuit `config.steps`,
  and a top-level warning that only the named page and section are covered.
- `import-start` with `provider=reviewed` returns review data only. No
  experiment is created or published automatically; saving without
  `published: true` creates an unpublished draft with no showcase key.
- Existing reviewed imports are preserved: the UC Davis filter set (3
  circuits), the Washington common-emitter example, and all other `EDITIONS`
  entries retain their previous behavior.

## Simulation vs measurement vs instructor review

- All expected numeric values in the seeded and reviewed adaptations come from
  ngspice (`SpiceRunner`) using the stored netlist and drive configuration.
- No physical bench measurement is fabricated or stored. The DC lab's real-lab
  quantities are manual prompts only.
- Instructor review is preserved: reviewed uploads are drafts with source
  references and warnings, and publishing requires the explicit instructor
  review/approval flow in the existing studio API.

## Focused verification

Run from the worktree root after dot-sourcing `tmp/env.ps1`:

```powershell
& $py manage.py check
& $py manage.py test lab.test_s1_handouts --noinput
& $py -m ruff check lab/catalog.py lab/local_import.py lab/showcase.py lab/management/commands/demo.py lab/views.py lab/test_s1_handouts.py
```

Private PDFs in `tmp/input/` are not committed. The test module always exercises
the real `examples/RC-handout.pdf` and synthetic metadata for the private
edition mappings; actual checks for `EE315_Exp1.pdf` and `EE315_Exp3.pdf` are
explicitly skipped with a reason when those private files are unavailable.

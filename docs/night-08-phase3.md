# Phase 3 — ScopeSense Web Integration, Experimental Bode Studio and Policy

Phase 3 connects the Phase 2 CSV, transfer and Bode engines to the real
ScopeSense web application without changing existing API contracts or the
Practice/Exam policy engine.

## New backend actions

All actions use the existing authenticated route:

```text
POST /api/labs/<experiment_id>/<action>/
```

`lab/bode_service.py` contains the validation, limits and orchestration;
`lab/views.py` only adds a compact action dispatch branch. All responses are
JSON-safe Python built-ins.

| Action | Request | Response |
|---|---|---|
| `scope-channels` | multipart `file` (CSV) | `channels`, `names`, `channel_count`, `shared_time`, `delimiter` |
| `scope-transfer` | multipart `file`, explicit `input_channel`, `output_channel` | `csv_transfer.analyze_channels` result + channel metadata |
| `bode-sweep` | multipart one or more `files` (or `file`), explicit channels, optional `frequencies` JSON list, `circuit_type`, comparison tolerances | per-file transfer `points`, partial `errors`, `experimental` Bode, server-side `theory`/`comparison` (unless hidden by Exam policy) |
| `bode-analyze` | JSON `points` list, `circuit_type`, tolerances | `experimental` Bode analysis only, `analysis_only: true` |
| `bode-compare` | JSON `points` list, `circuit_type`, tolerances | `experimental` Bode + server-side `theory` + `comparison`; in Exam locked/hidden mode theory and comparison are `null` |

### Limits and invalid-data handling

Constants in `lab/bode_service.py`:

- Single upload: 12 MB max (also enforced by existing `filedata`).
- Sweep: at most 40 CSV files, 32 MB total, 1,500,000 total time/voltage samples.
- Measurement points: at most 100 points per analysis.
- Frequency: 1e-4 Hz to 1e11 Hz; gain: -300 to 300 dB; phase: ±3600°;
  confidence 0..1; duplicate tolerance 0..0.1; tolerances are bounded.
- Unsupported types, NaN/Infinity strings, malformed CSV rows, missing channel
  selection and invalid payloads return HTTP 400 with a concise English detail.
- Partial sweep failures are reported in `errors` while valid files still
  produce points; if every file fails the request returns 400.
- Unauthorized/unpublished labs return 404; unauthenticated requests 401/403;
  GET on POST-only actions returns 405.

### Authoritative theory and client safety

- `bode-compare` and `bode-sweep` read theory only from the server-side
  `lab.simulation["ac"]` stored for the experiment.
- Any client-supplied `simulated`, `ac`, `theory` or `simulation` fields are
  ignored and never parsed as theory.
- Theory responses include the authoritative AC sweep rows (`ac`), curve
  arrays, and theoretical Bode features (cutoff/lower/upper/bandwidth/passband/
  roll-off) derived on the server.

### Practice / Exam policy

The new actions use `policy.effective_policy(lab)`, `policy.is_exam_locked` and
`policy.hide_expected_for`, including grouped sections governed by a parent
`LabAssignment` policy.

| Context | Channel discovery / manual analysis | Automatic CSV transfer/sweep | Theory & comparison |
|---|---|---|---|
| Practice | allowed | allowed | allowed |
| Exam locked, `hide_expected=True`, `allow_photo_metrics=False` | discovery + manual points allowed | HTTP 403 | hidden: `theory=null`, `comparison=null`, `theory_hidden=true` |
| Exam locked, `hide_expected=True`, `allow_photo_metrics=True` | allowed | allowed | still hidden |
| Exam submitted | new actions return 400 (“already been submitted”) | blocked | blocked |
| Exam released or instructor | allowed | allowed | available |
| Grouped assignment sections | parent assignment policy applies to every section | parent policy applies | parent policy applies |

When hidden, the raw JSON response contains no `ac`, no simulated cutoff, no
gain/phase deviation, no comparison metrics and no theoretical curve values.
The frontend also displays an explicit “Theory comparison is hidden in Exam
mode” notice and never draws a theory series.

## Student UI — Experimental Bode Studio

Files: `lab/static/experimental_bode.js`, `lab/static/experimental_bode.css`,
small hooks in `lab/static/student.js`, and two link/script lines in
`lab/templates/index.html` (no existing line reformatting).

Integration points:

- **Circuit & Bode** embeds the full Experimental Bode Studio below the
  existing circuit/Bode workspace, in both Practice and Exam locked modes.
- **Oscilloscope** includes a focused launcher card with a quick multi-file CSV
  uploader and “Open Bode Studio” action; quick uploads open Circuit & Bode
  with the files preloaded.
- Existing single-channel scope CSV upload and legacy Bode point logging remain
  untouched.

Features:

1. Single or multiple CSV upload (`.csv`, `.tsv`, `.txt`), file list with remove.
2. Channel discovery from the uploaded file via `scope-channels`, showing
   sample counts, units, shared/separate time axes and channel chips.
3. Explicit input/output channel selectors; no automatic selection or guessing.
   Circuit type selector (`Auto detect`, `Low-pass`, `High-pass`, `Band-pass`).
4. Measurement results table with SI frequency, gain dB, phase, confidence,
   source, reliable/unreliable badge, warnings and row removal.
5. Manual frequency/gain/phase/confidence point entry without CSV.
6. Remove unreliable points (confidence below 0.35 or flagged) or individual
   points; analysis automatically refreshes through `bode-compare`.
7. Theory vs experiment dashboard: theoretical cutoff, experimental cutoff,
   cutoff percentage deviation, passband gain, bandwidth, roll-off, gain
   MAE/RMSE, phase MAE/RMSE, measurement confidence; SI units (`Hz/kHz/MHz`,
   dB, degrees, dB/dec). Missing values show “Not estimated” and the backend’s
   required-measurement instructions are listed explicitly.
8. Two synchronized interactive canvas charts:
   - Magnitude vs Frequency and Phase vs Frequency, shared log-frequency
     zoom window.
   - Hz/kHz/MHz/GHz tick formatting, logarithmic major/minor grids.
   - Experimental solid cyan vs theory dashed orange; unreliable points drawn
     as red squares with crosses.
   - -3 dB reference line, cutoff markers and labels, bandwidth shading/label.
   - Hover/touch tooltip with experimental/theory values, confidence,
     reliability and deviations; crosshair synchronized across both charts.
   - Zoom buttons, wheel zoom, reset; PNG and SVG export of the current view.
9. Exam mode hides theory/compare panels and displays policy notices; CSV
   analysis controls hide when automatic metrics are disabled by policy.

## Real integration test and screenshots

- Isolated test database: `SCOPE_HOME=<worktree>/tmp/test-data` SQLite.
- Test server: `127.0.0.1:8765` (`manage.py runserver --noreload`); stopped at
  the end. No main app server was touched.
- Synthetic RC low-pass CSV measurements at 160, 500, 1000, 1591.549, 3000,
  8000 and 12000 Hz were uploaded through the real file input and multipart
  API path.
- `tools/bode_ui_test.js` drives the real browser flow (login → RC lab →
  Oscilloscope launcher → Circuit & Bode Bode Studio → upload → channel
  selection → analysis → dashboard → chart pixels → tooltip/zoom/reset →
  manual point → unreliable removal → row removal → SVG/PNG export) and checks
  for runtime errors. Result: **passed**, 36 checks, 0 browser errors.
- Verified viewport widths and horizontal overflow: 390, 768, 1365, 1920 px —
  no document horizontal overflow at any width.
- Screenshots: `tmp/bode-shots/bode-<width>.png`,
  `tmp/bode-shots/bode-dashboard-<width>.png`,
  `tmp/bode-shots/bode-plot-<width>.png` for 390/768/1365/1920.

## Validation commands

```powershell
. .\tmp\env.ps1
& $py -m ruff check lab/bode_service.py lab/views.py lab/test_bode_api.py lab/test_bode_policy.py
& $py manage.py test lab.test_night_csv lab.test_csv_transfer lab.test_experimental_bode lab.test_bode_api lab.test_bode_policy lab.tests.EngineTests.test_signals --noinput
& $py manage.py migrate --noinput
& $py manage.py demo
& $py manage.py runserver 127.0.0.1:8765 --noreload
```

## Persistence note

Bode Studio measurement lists, manual points, analysis results and charts are
kept in the browser session (JavaScript state) so no database migration was
needed and `models.py`/migrations stayed untouched. The legacy
`Session.bode` simple `[[frequency, gain], ...]` persistence via the existing
`bode` action remains compatible. Persistent storage of full Bode Studio
sessions/measurement sets would require a new model/table or JSON field and
migration, which is outside the allowed Phase 3 files and is reported here
rather than silently added.

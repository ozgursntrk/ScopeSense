# Phase 4 - Persistent Bode Studio Sessions, Engineering Analysis and Reports

This phase extends the Experimental Bode Studio from the Phase 3 foundation
(`312dac4`, `2ffe6a7`, `429d221`) with persistent sessions, engineering-grade
analysis, intelligent measurement suggestions, policy-safe Exam behavior and
professional report exports. Phase 1-3 commits are preserved unchanged.

## Scope and allowed files

New or changed files:

- `lab/bode_engineering.py` - engineering metrics, anomaly detection,
  uncertainty, theory deviations, loop-gain margins and measurement suggestions.
- `lab/experimental_bode.py` - band-stop support, anomaly integration,
  resonance/margin integration and engineering deviations.
- `lab/bode_service.py` - analysis option plumbing, validated loop-gain flag,
  theory feature extraction, theory-aware suggestions when policy permits and
  empty-point support for persistence/report state cleaning.
- `lab/bode_persistence.py` - session state sanitization, load/save,
  user/context isolation, optimistic revision control and conflict data.
- `lab/bode_reports.py` - JSON, CSV, printable HTML and PDF reports with
  magnitude/phase plots and policy hiding.
- `lab/models.py` - only the new `BodeStudioSession` model.
- `lab/migrations/0004_bode_studio_sessions.py` - migration for the new model.
- `lab/views.py` - only Bode action routing for `bode-load`, `bode-save` and
  `bode-report` (plus the existing Bode actions block).
- `lab/static/experimental_bode.js` and `lab/static/experimental_bode.css` -
  persistence UI, autosave/draft recovery, conflict resolution, notes, report
  exports, engineering dashboard, anomaly markers and suggestions.
- `lab/test_bode_engineering.py`, `lab/test_bode_persistence.py`,
  `lab/test_bode_reports.py`, `lab/test_bode_phase4_policy.py` - unit, API,
  report and policy tests.
- `tools/bode_validation.py` - deterministic 306-scenario engineering benchmark.
- `tools/bode_phase4_runner.py` and `tools/bode_phase4_ui_test.js` - real Chrome
  + isolated SQLite integration runner and browser helper suite.

`policy.py`, `lab/static/import.js`, `lab/trace.py`, `lab/vision.py`,
`lab/templates/index.html` and other agents' files were not modified. No new
packages, CDNs or network access were used.

## Data model and migration

`BodeStudioSession` stores one Bode Studio session per user, experiment and
context:

- `user`, `experiment`, nullable `assignment` and `section` foreign keys
  (cascade delete).
- `context_key` (`standalone` or `a<assignment_id>:s<section_link_id>`).
- `state` JSON, `revision` positive integer, `notes` text.
- `created_at` / `updated_at`.
- Unique constraint `one_bode_studio_context` on
  `(user, experiment, context_key)`.
- Index `lab_bodestu_experim_9c1063_idx` on `(experiment, updated_at)`; this is
  the auto-generated model index name, so `makemigrations --check` is clean.

The migration depends only on `("lab", "0003_practice_exam_modes")`. It does not
depend on the other in-flight `0004_raster_review_drafts` migration; if both
migrations are merged into one branch later, Django's normal migration graph
handling applies (a merge migration may be needed only if both depend on the
same leaf differently).

Legacy `Session.bode` storage is untouched and still works; new persistence
lives exclusively in `BodeStudioSession`.

## Persistence API and concurrency

New actions on the existing authenticated `POST /api/labs/<pk>/<action>/` route:

- `bode-load`: returns the saved session for the resolved context, or an empty
  state with `exists=false`, `revision=0` and `theory_hidden` reflecting policy.
- `bode-save`: sanitizes and stores the session and returns the new revision.
- `bode-report`: exports the report (see below).

Context resolution accepts optional `assignment_id` and `section_id`; a mismatched
assignment/section combination or an unpublished/unavailable lab is rejected.
Sessions are isolated per user, experiment, assignment and section.

State persistence rules:

- Persisted: manual and derived measurement points (normalized values,
  confidence, source label, manual flag, channel selections), circuit type,
  gain/phase tolerances, validated-loop-gain flag, notes, channel metadata,
  source file provenance metadata (name, size, type only) and the server
  recomputed experimental analysis.
- Never persisted or trusted: raw CSV content, client-supplied `theory`,
  `comparison`, `simulation`, `ac` curves. Those keys are stripped during
  sanitization; a test embeds secret markers and verifies they never reach the
  database or responses.
- Size limits: at most 100 points, 40 source files, 32 channels, 5000 notes
  characters and 400 KB state payload.
- Optimistic concurrency: saves send `expected_revision`. A conditional update
  inside a transaction prevents lost updates; a stale revision returns HTTP 409
  with `conflict=true`, `current_revision`, `current_state` and
  `current_saved_at` and does not overwrite the newer server state. A failed
  save leaves the stored row unchanged.
- Submitted Exam sessions are read-only for write actions; load and report stay
  available.

## Engineering analysis

`lab/bode_engineering.py` adds, without fabricating missing values:

- Resonant/peak/notch frequency estimation and quality factor `Q` (parabolic
  log-frequency interpolation; `Q` is withheld with an explanatory note when
  fewer than five reliable points exist or cutoff brackets are too wide).
- Passband ripple and stopband attenuation (including maximum attenuation).
- Group delay from unwrapped phase slope.
- Gain slope in dB/decade and dB/octave from stopband/passband fits.
- Filter order estimate with rounded integer hint.
- Phase unwrapping across 360-degree wraps.
- Measurement uncertainty from robust gain/phase noise estimates and cutoff
  bracket width.
- Theory deviations for engineering metrics when theory comparison is allowed.
- Phase and gain margins only when the caller flags `validated_loop_gain=true`;
  otherwise the fields stay `null` with the reason `Requires validated loop-gain
  data` (no margin is inferred from ordinary closed-loop measurements).
- Anomaly detection using iterative leave-one-out local polynomial residuals in
  log-frequency, skipping endpoints, ignoring contiguous multi-point anomalies
  (so notch cusps and high-Q peaks are not misreported as a block) and flagging
  only isolated points above `max(2.0 dB, 4*sigma_gain)` or
  `max(20 deg, 4*sigma_phase)`. Flagged points are excluded from feature fits and
  produce recheck suggestions.
- Next-measurement suggestions with frequency, priority, reason and basis
  (`experimental_data` or theory-assisted). Suggestions never claim a result for
  missing data.

Theory features come only from the server-side lab simulation (`_theory_payload`).
In Practice or released Exam contexts, theory-augmented suggestions are allowed.
In locked Exam contexts with `hide_expected=true`, theory is stripped before the
analysis/suggestion layer and responses contain only experimental results.

## Reports

`POST /api/labs/<pk>/bode-report/` accepts `format` = `json`, `csv`, `html`
(also `print`) or `pdf`, and either an explicit sanitized `state` object or the
saved session (`state` omitted). Reports include:

- Experiment title, student, timestamp, context (standalone or assignment and
  section) and public policy summary.
- Measurement table with frequency, gain, wrapped/unwrapped phase, confidence,
  reliability, anomaly flag, source, channel selection and warnings.
- Cutoff/bandwidth summary and engineering metrics with units/uncertainty.
- Missing-data warnings and required additional measurements.
- Next-measurement suggestions.
- Reliability/confidence summary, error analysis and theory comparison only when
  policy permits.
- Student notes and provenance metadata (`raw_csv_stored: false`).
- Magnitude and phase plots embedded as PNG in HTML/PDF.

Policy enforcement is server-side:

- `hide_theory` comes from `policy.hide_expected_for` / exam lock state. When
  hidden, theory AC curves, theory comparison, MAE/RMSE, deviations and
  theory-derived suggestions are absent from JSON, CSV, HTML and PDF output.
- HTML output escapes all user/experiment text and includes a print button.
- PDF files begin with `%PDF-` and are generated with the already-installed
  ReportLab/Matplotlib stack.
- Reports are generated for saved read-only submitted Exam sessions as well, and
  the theory appears automatically after a teacher releases results.

## Student UI

`lab/static/experimental_bode.js` and `.css` now provide:

- Session panel with save status, revision/saved time, **Save now**, autosave
  (900 ms debounce), **Retry save**, read-only notice for a submitted Exam.
- Local draft backup in `localStorage` key
  `scopesense.bode.draft.v1.<user:lab[:assignment:section]>` and recovery after a
  failed save or page reload; the local draft stores normalized state, never raw
  CSV.
- Conflict panel on HTTP 409 with **Reload latest server version** and
  **Keep my edits & save new revision** choices.
- Notes textarea (persisted with the session and included in reports).
- Export buttons: **Export CSV**, **Export JSON**, **Print HTML**, **Export PDF**.
- Engineering dashboard tiles: theoretical/experimental cutoff, cutoff deviation,
  passband gain, bandwidth, roll-off, gain/phase MAE/RMSE, measurement confidence,
  resonant/notch frequency, quality factor Q, passband ripple, stopband
  attenuation, group delay, gain slope, filter order estimate, measurement
  uncertainty, phase/gain margin guard and anomalous point count.
- Anomaly markers in the plot and table, plus intelligent next-measurement
  suggestions with **Use frequency** actions.
- Policy-signature refresh so a teacher's Exam release makes theory available on
  reopening the lab; read-only submitted Exam reloads keep the server-stored
  experimental analysis instead of calling the locked compare endpoint.

## Validation

### Deterministic engineering benchmark

`python tools/bode_validation.py --output tmp/bode-validation.json` runs 306
deterministic scenarios built from independent analytic transfer functions
(first-order RC low-pass/high-pass, cascaded RC, series RLC band-pass and
band-stop). Categories: lowpass 24, highpass 24, bandpass 30, bandstop 12,
high_q 16, cascaded 36, sparse 36, irregular 30, noisy_phase 36, phase_wrap 11,
duplicates 14, outliers 17, missing 20. Fixed NumPy seed `20261221`.

Result with final code: **0 failures**. Cutoff relative error (n=274) mean
0.211%, median 0.038%, p95 0.744%, max 5.98%; filter order absolute error
(n=198) mean 0.078, median 0.029, p95 0.367, max 0.384; Q relative error
(n=106) mean 2.09%, median 0.22%, p95 13.56%, max 28.92%. All duplicate-merge,
phase-unwrap, outlier-detection, suggestion, no-fabrication-on-missing-data and
anomaly-recheck checks passed.

Transparent limitation: 12 clean synthetic band-stop scenarios flag the exact
notch centre or adjacent floor point as an anomaly (5 bandstop, 2 phase_wrap, 1
irregular, 4 missing side-sweeps). These are ideal noiseless curves whose gain
reaches the -180 dB clip floor at the notch cusp; the local smooth residual test
cannot represent that cusp. The detector flags them as "possible anomalies" for
rechecking rather than deleting them, and the harness reports them explicitly in
`clean_false_positive_anomalies` instead of hiding them.

### Automated Django tests

Focused suite (94 tests, all passing):

```powershell
python manage.py test lab.test_night_csv lab.test_csv_transfer `
  lab.test_experimental_bode lab.test_bode_api lab.test_bode_policy `
  lab.tests.EngineTests.test_signals lab.test_bode_persistence `
  lab.test_bode_engineering lab.test_bode_reports lab.test_bode_phase4_policy --noinput
```

New Phase 4 tests cover engineering metrics and missing-data behavior, the
306-scenario-independent API/persistence rules, sanitization/no-raw-CSV storage,
revision conflicts, assignment section/user isolation, report formats and
policy hiding, Exam zero-leak behavior, submit/release and theory reappearance.

### Real Chrome + isolated SQLite integration

`python tools/bode_phase4_runner.py` starts an isolated SQLite test server on a
free loopback port using `tmp/test-data`, launches real Chrome
(`--headless=new`) with a fresh profile and drives the actual UI through CDP. It
passed **58 checks** with zero browser runtime errors:

1. Practice: upload 7 synthetic two-channel CSV files through the real file
   input, detect channels, auto-identify low-pass, estimate cutoff, compare
   theory, add a manual point, verify all engineering dashboard labels and
   suggestions, enter notes, autosave and persist points/channels/provenance.
2. Exports: CSV/JSON/PDF downloads and printable HTML checked in-browser, and
   real CSV/JSON/PDF/HTML report files saved under `tmp/bode-reports/`.
3. Reload: saved revision, points, notes, provenance and theory restored.
4. Server restart: the test server process is stopped and restarted with a
   stable test-only signing key; the browser session restores the saved state
   and notes from SQLite.
5. Network failure: simulated `fetch` rejection on save keeps local edits, shows
   the error status and writes a dirty local draft; after reload the draft is
   recovered and a retry save advances the revision.
6. Other user: `student2` gets an empty session, saves revision 1 independently,
   and the original student's session stays isolated.
7. Assignment sections: Section A and Section B each start empty, save notes and
   one point at revision 1, and switching back restores Section A independently.
8. Exam policy: CSV analysis input is removed/disabled, theory is hidden in UI
   and JSON report, no AC/MAE leak; session saves before submit; submitted exam
   renders read-only UI and the backend rejects a save with HTTP 400; after
   teacher release, reopening restores theory comparison and the report includes
   permitted theory.
9. Two-tab conflict: second tab loads the same revision, tab A advances it, tab B
   save receives HTTP 409, keeps local note/draft, shows the reload choice and
   server data remains tab A's; reload restores tab A's version.
10. Responsive: no horizontal overflow at 390, 768, 1365 and 1920 px.

The earlier Phase 3 real-browser UI suite (`tools/bode_ui_test.js` via
`tmp/run_bode_ui_test.py`) was rerun after Phase 4 changes and still passes with
no browser errors, including interactive plots, zoom/reset, SVG/PNG export,
manual point add/remove and Practice theory comparison.

### Static checks

- `python -m ruff check` on all changed/added Python files: clean.
- `python manage.py makemigrations --check --dry-run lab`: `No changes detected
  in app 'lab'`.
- `git diff --check`: clean.

## Validation commands

```powershell
. .\tmp\env.ps1
& $py -m ruff check lab/bode_service.py lab/experimental_bode.py `
  lab/bode_persistence.py lab/bode_reports.py lab/bode_engineering.py `
  lab/models.py lab/views.py lab/migrations/0004_bode_studio_sessions.py `
  lab/test_bode_persistence.py lab/test_bode_engineering.py lab/test_bode_reports.py `
  lab/test_bode_phase4_policy.py tools/bode_validation.py tools/bode_phase4_runner.py
& $py manage.py makemigrations --check --dry-run lab
& $py .\tools\bode_validation.py --output .\tmp\bode-validation.json
& $py manage.py test lab.test_night_csv lab.test_csv_transfer `
  lab.test_experimental_bode lab.test_bode_api lab.test_bode_policy `
  lab.tests.EngineTests.test_signals lab.test_bode_persistence `
  lab.test_bode_engineering lab.test_bode_reports lab.test_bode_phase4_policy --noinput
& $py .\tools\bode_phase4_runner.py
```

## Limitations and operational notes

- `tools/bode_phase4_runner.py` sets a fixed test-only `DJANGO_SECRET_KEY` for
  its isolated server so the browser JWT survives the intentional restart.
  Production installs that rely on `scope/settings.py`'s random per-process key
  will invalidate JWTs on restart (users re-authenticate), while all persistent
  Bode data remains stored in SQLite/PostgreSQL. Set `DJANGO_SECRET_KEY` in the
  environment for durable sessions across restarts.
- Phase/gain margins are intentionally not derived from ordinary closed-loop
  Bode data; callers must supply validated loop-gain evidence.
- Anomaly detection is a local-consistency heuristic; ideal or very sparse
  band-stop notches near the numerical floor can trigger recheck flags as noted
  above. Points are never silently dropped and remain fully editable.
- `tools/bode_validation.py`, `tools/bode_phase4_runner.py`, screenshots and
  report samples are development validation artifacts and operate only against
  the isolated `tmp/test-data` database and loopback ports.

# ScopeSense Project Status

*Last updated: 2026-12-20 · Maintainer handoff log for EE 471*

## 1. Current State & Repository Metadata

- **Repository:** `https://github.com/ozgursntrk/ScopeSense`
- **Base `main` commit:** `6875666` (`Merge pull request #7 from ozgursntrk/codex/sine-bjt-review`, 2026-12-20)
- **Active working branch:** `feat/validation-ux` (stacked on `feat/scope-vision-pipeline` `315732b`)
- **Feature branches pushed to GitHub (ready for PR review & approved merge into `main`):**
  - `origin/feat/lab-assignments` (`c5f9eb9`) — CI **PASSED** (`api` + `android`, run `#50633864080`)
  - `origin/feat/practice-exam-modes` (`f797e04`) — CI **PASSED** (`api` + `android`, run `#50634960114`)
  - `origin/feat/ee-simulation-schematics` (`cb58a4a`) — pushed
  - `origin/feat/handout-extraction` (`0028eee`) — pushed
  - `origin/feat/scope-vision-pipeline` (`315732b`) — pushed
  - `origin/feat/validation-ux` — pushing now (contains cumulative Phases 1–6)
- **Latest CI run on `main` (`6875666`):** `ScopeSense checks` run `#50623747928` — **PASSED** (`api` + `android`)
- **Preserved local untracked files (do not commit unless requested):** `Proposal/`, `ScopeSense-Antigravity.docx`, `ScopeSense-Antigravity.md`

## 2. Verified Test Results (2026-12-20)

All checks executed on branch `feat/validation-ux` using `%LOCALAPPDATA%\ScopeSense\venv\Scripts\python.exe` and local Flutter 3.50.1:

| Check | Command | Result |
| --- | --- | --- |
| Python lint | `python -m ruff check .` | **PASS** (0 issues) |
| Django test suite | `python manage.py test --noinput` | **PASS** (122/122 tests) |
| Flutter static analysis | `flutter analyze` (in `mobile/`) | **PASS** (0 issues) |
| Flutter unit/widget tests | `flutter test` (in `mobile/`) | **PASS** (8/8 tests) |
| Live Browser E2E (Multi-Section + Exam + EE) | Isolated Waitress (`127.0.0.1:8473` & `8474`) | **PASS** (19/19 steps, 0 JS console errors) |
| Unseen 10-Handout Benchmark | `docs/unseen-validation.md` (125 pages, 10 Gemini calls) | **9/10 parsed to multi-section labs**, 12/41 immediate sim, 12/41 flagged `?`, 17/41 manual edit, 1/10 failed (reported) |
| Real Oscilloscope Photo Benchmark | `docs/unseen-validation.md` (6 public photos + manual crop) | **4/4 accepted ≤ 1.96% Vpp & ≤ 0.91% freq error**; 3/3 ambiguous cleanly rejected |

## 3. Completed Features (Verified in Source)

- **Backend & Persistence (`lab/models.py`, `lab/views.py`, `scope/settings.py`):**
  - JWT-authenticated Django REST API with role separation (`is_staff` for instructors, published-only isolation for students) and per-(student, experiment) `Session` + `Measurement` persistence.
  - Immutable revision protection when editing an `Experiment` that already has student sessions.
- **SPICE Simulation & Verification (`lab/spice.py`, `lab/ltspice.py`, `lab/tolerances.py`, `lab/experiment_cases.py`):**
  - Allowlisted SPICE subset (`R, C, L, V, I, D, Q, M, E`) with 11 built-in device models (`D1N4148`, `DRECT`, `DGEN`, `Q200`, `Q300`, `QNPN`, `QPNP`, `MEE`, `MSW`, `MN`, `MP`); directive injection rejected.
  - Runs DC operating point (`.op`), 6-decade AC sweep (`.ac`), and 12-period transient (`.tran`, last 4 periods sampled) in isolated temp directories.
  - Supports 0 Ω ideal shorts (`VZ...`), floating capacitor DC stabilization (`RREF...` 1 TΩ across plates without grounding), per-frequency reading interpolation, parameter sweeps, CMRR calculation (`VCM`/`V1`), Monte Carlo tolerance study, and LTspice cross-checking (≤ 0.0338% RMS/Vpp diff across 13 catalog circuits).
- **Handout Import Pipeline (`lab/handout.py`, `lab/handout_reader.py`, `lab/local_import.py`, `lab/import_jobs.py`, `lab/bjt_layout.py`, `lab/netcompare.py`):**
  - Background job queue (`import_jobs.py`, in-memory, 10-minute TTL, per-instructor isolation).
  - Four import modes: `local` (literal SPICE rows + two narrow BJT PDF label layouts), `vision` (local Ollama `qwen3-vl:4b-instruct` up to 6 pages), `reviewed` (exact SHA-256 catalog matches), and opt-in `gemini` (full-PDF read, 110 s timeout, no auto-retry).
  - Grouping of identical topology/probe variants, missing-value (`?`) resolution, single-sine normalization (`split_sine`), and local re-simulation without re-running extraction.
- **Schematic Rendering & Exchange (`lab/schematic.py`, `lab/ladder.py`, `lab/layouts.py`, `lab/exchange.py`):**
  - Connected SVG schematics for passive ladders (`ladder.py`), 13 catalog topologies (`layouts.py`), and single-stage resistor-loaded BJT circuits (`single_stage`).
  - LTspice `.asc` / `.cir` / `.net` import/export for supported symbols.
- **Oscilloscope Photo & Signal Analysis (`lab/vision.py`, `lab/trace.py`, `lab/scale.py`, `lab/signals.py`, `lab/classifier.py`):**
  - Perspective correction and screen layout detection (`side-menu`, `soft-keys`, `wide`, `split-spectrum`, fallback `grid`).
  - Color-contrast trace extraction (`yellow`, `cyan`, `green`, `magenta`), periodicity check, consistency veto against printed Vpp (±12%) and frequency (±8%), and two-channel fundamental gain/phase estimation (`transfer`).
  - CSV waveform analysis, rule-based fault diagnostics, and an experimental synthetic-trained 1D CNN (`faults.pt`).
- **Clients & Reports (`lab/static/*.js`, `mobile/lib/main.dart`, `lab/report.py`):**
  - Vanilla JS browser workspace (instructor studio + student bench) and Flutter Android student app with JWT auth, measurements, pre-lab hints, scope capture, circuit exploration, voice/text assistant, and single-experiment ReportLab PDF export.

## 4. Known Bugs, Electrical Issues & Technical Gaps

### Resolved in Phase 6 (`feat/validation-ux`)
- **Unseen academic validation (`docs/unseen-validation.md`):** Executed real validation across 10 unseen public university lab PDFs (CU Boulder, UW EE332, MIT 6.101, Utah, Kansas — 125 pages, 10 authorized Gemini calls used) and 6 real public oscilloscope photographs, recording all timings, successes, manual edit requirements, and failures transparently.
- **UX polish & live browser E2E verification:** Verified Multi-Section, Exam Mode zero-leak UI, EE Operating Region UI, and Instructor Help Audit Log in a real browser with 0 JS console errors; improved Bode plot x-axis label formatting (`kHz` / `MHz`) in `lab/static/app.js`.

### Resolved in Phase 5 (`feat/scope-vision-pipeline`)
- **4-color two-channel gain & phase (`lab/trace.py`, `lab/static/student.js`):** Expanded `transfer()` beyond yellow/cyan to support any distinct pair from `yellow`, `cyan`, `green`, `magenta`, returning `period` and combined `confidence` alongside gain/phase/frequency.
- **Capture reliability & actionable guidance (`lab/trace.py`, `lab/signals.py`, `student.js`):** Added `assess_capture_quality()` computing sharpness, glare fraction, trace coverage, period correlation, and division alignment to emit `confidence` (0–1), `quality` (`High`/`Medium`/`Low`), and concrete retaking suggestions; added `period` to `signals.metrics()`.
- **Peak-preserving trace guard (`lab/trace.py`):** Replaced blind `[1, 99]` percentile clipping on non-grid displays with an isolated-spike guard (`_spike_guard`) to avoid attenuating narrow rectifier/triangle peaks.
- **Brand-agnostic dark-grid ROI trimming (`lab/vision.py`):** Added `_detect_grid_box()` fallback to trim bright outer menu/status bars on unfamiliar oscilloscope brands while leaving pure grid targets intact.
- **Tests (`lab/test_vision_pipeline.py`):** Added 5 unit tests covering green/magenta transfer, same-color rejection, glare/blur confidence degradation & tips, bright-menu ROI trimming, and period calculation.

### Resolved in Phase 4 (`feat/handout-extraction`)
- **Question classifier refinement (`lab/handout.py`):** Preserved legitimate quantitative `cutoff`, `bandwidth`, `resonant`, `impedance`, and `resistance` questions while still routing qualitative prose (`why`, `compare`, `explain`, `is it`, `inverting`, `high or low`) to ungraded discussion.
- **Unknown-value grouping bug fix (`lab/experiment_cases.py`):** Fixed `group()` crashing on `scalar("?")` when base and variant circuits mix `?` placeholders and numeric values.
- **Figure-aware step linking (`lab/local_import.py`):** Matches explicit unique figure references (`Fig. 2`, `Circuit B`, etc.) before falling back to unique same-page linking, without guessing on ambiguous pages.
- **Disk-backed import result cache (`lab/import_jobs.py`):** Persists Gemini handout extraction results under `SCOPE_HOME/import_cache/` (24-hour TTL, bypassed by `refresh=True`, raw PDF bytes never stored) so restarts never waste duplicate paid API calls.
- **Regression tests (`lab/test_handout_extraction.py`):** Verified all 40 handout/import tests passing.

### Resolved in Phase 3 (`feat/ee-simulation-schematics`)
- **Connected professional schematic engine (`lab/schematics_general.py`, `lab/schematic.py`):**
  - Renders connected SVG schematics for Common Emitter (with CO/RL), Common Collector (emitter follower), Common Base, MOSFET Common Source/Drain (NMOS/PMOS), ideal & single-pole Op-Amp circuits (inverting, non-inverting, active filters, feedback loops), and general multistage/differential circuits using real vector symbols (eliminating plain `<rect>` fallback boxes) with `data-element` and `data-nodes` pin consistency attributes.
  - Verified LTspice's native `pnp.asy` and `pmos4.asy` `PINATTR SpiceOrder` directly on the local LTspice library: Pin 1 (C/D) is `(64,0)/(48,0)` and Pin 3 (E/S) is `(64,96)/(48,96)`, confirming `schematic.py` `LIB` already matches LTspice's symbol pin order.
- **SPICE accuracy & EE diagnostics (`lab/spice.py`, `lab/experiment_cases.py`, `lab/handout.py`, `studio.js`, `assignment.js`, `student.js`):**
  - Fixed `expected()` RMS consistency at explicit frequencies (`hypot(dc, peak / sqrt(2))`).
  - Added automatic adaptive transient settling (`12` → `40` cycles when period mean/amplitude drift indicates slow capacitor charging).
  - Added `ee_checks()`: real BJT (`Active`, `Cutoff`, `Saturation`, `Reverse-active`) and MOSFET (`Saturation`, `Triode`, `Cutoff`, `Reverse`) DC operating-region checks, small-signal AC gain vs large-signal transient separation warnings, and ideal op-amp ±15 V rail-clipping warnings, surfaced in instructor & student UIs.
  - Upgraded `split_sine()` to normalize multi-sine-source netlists cleanly instead of crashing `parse()`.
  - Added 8 comprehensive EE circuit-family tests (`lab/test_ee_circuits.py`).

### Resolved in Phase 2 (`feat/practice-exam-modes`)
- **Practice & Exam policy engine (`lab/policy.py`, `lab/migrations/0003_practice_exam_modes.py`):**
  - Pinned per-revision `mode` (`practice` | `exam`) and `policy` (`ai_mode`, `hide_expected`, `max_hints`, `max_attempts`, `allow_photo_metrics`, `allow_exploration`, `results_released`, `approved_hints`) on both `Experiment` and `LabAssignment`, plus server-side `Session.submitted_at` and `Session.help_log`.
  - Zero-leak backend enforcement across `labs()`, `detail()`, `act()`, `assignments.py`, `assistant.py`, and `report.py`: before instructor release, Exam mode omits expected values, tolerances, error %, pass/fail verdicts, reference plots, `mini` thumbnails, worked solutions, and reference-based fault diagnoses; blocks `whatif`/`sweep`/`tolerances`/`ltspice`/`asc`/`cir`/`drawing`/`uploadasc`/`rebuild` (403); defaults oscilloscope photo handling to capture-only; enforces attempt & hint limits; logs all help requests; locks writes after submission; and lets instructors release results (`POST /api/studio/release/` and `/api/assignments/<id>/release/`).
  - Full Web UI (`app.js`, `studio.js`, `assignment.js`, `student.js`) and Flutter Android (`mobile/lib/main.dart`) parity with transient Practice cache clearing when switching assignments.
  - Exhaustive raw-HTTP & PDF zero-leak security test suite (`lab/test_modes.py`).

### Resolved in Phase 1 (`feat/lab-assignments`)
- **Single PDF – Single Lab architecture implemented:** Added reversible migration `lab/migrations/0002_lab_assignments.py` (`LabAssignment`, `LabSection`, `AssignmentProgress`, `Experiment.grouped`), `lab/assignments.py`, unified multi-section PDF report (`lab/report.py:assignment_report`), `/api/assignments/...` REST endpoints (`lab/views.py`, `scope/urls.py`, `docs/openapi.yaml`), instructor & student multi-section Web UI (`lab/static/assignment.js`, `import.js`, `app.js`, `student.js`, `style.css`), and Flutter Android multi-section navigation + unified report (`mobile/lib/main.dart`).
- **Confirmed bugs fixed & covered by regression tests (`lab/test_assignments.py`):**
  1. Fixed 1-based vs. 0-based anchor link mismatch in `lab/static/import.js`.
  2. Fixed line index mismatch in `lab/tolerances.py` when `RREF` or shorted resistors precede a BJT.
  3. Fixed over-broad what-if regex in `lab/assistant.py` `coach()` that returned HTTP 400 on ordinary questions mentioning `"current is ..."` or `"input is ..."`.
  4. Fixed negative-rail / saturation clipping detection in `lab/signals.py` `diagnose()`.

### Remaining Known Bugs & Technical Gaps
1. **LTspice `pnp` pin order in `lab/schematic.py` (L17–18):** `LIB["pnp"]` uses identical pin coordinates to `npn` (`(64,0), (0,48), (64,96)`), whereas LTspice's `pnp.asy` places Emitter at top and Collector at bottom, risking C/E swap during `.asc` exchange (scheduled for Phase 3).
2. **Over-aggressive qualitative question filter in `lab/handout.py` (L344–350):** `clean_question()` drops valid numerical questions containing words like `cutoff`, `bandwidth`, `resonant`, `impedance`, or `resistance` (scheduled for Phase 4).

### Electrical Engineering & Simulation Gaps
- **`expected()` RMS inconsistency (`lab/spice.py` L370):** `rms` at drive frequency includes DC (`sqrt(mean(wave**2))`), whereas `rms` at an explicit frequency returns `peak / sqrt(2)` (omitting DC and assuming linearity/no clipping).
- **Fixed 12-cycle transient (`lab/spice.py` L187):** Slow-settling AC-coupled amplifiers (large coupling/bypass RC time constants) may not reach steady state within 8 cycles.
- **Relative phase tolerance (`lab/spice.py` L375):** Percentage tolerance around `0°` can collapse near zero unless an absolute degree floor is always enforced.
- **Limited device & op-amp models:** Ideal `E` + single-pole op-amp lacks rail saturation, slew rate, and bias current; no JFET (`J`), transformer (`K`), or multi-source sine normalization (`split_sine` aborts if >1 sine source exists).
- **Disconnected fallback schematics (`lab/schematic.py` L65–86):** General circuits outside ladders/catalog/single-BJT render as disconnected boxes (`Rect`) for Q/M/E elements.

### Architecture & Proposal Gaps (Priority Roadmap)
- **No Single-PDF / Multi-Section Lab model yet:** Whole-handout import creates separate standalone `Experiment` records instead of one grouped `LabAssignment` with ordered `LabSection`s and a unified multi-section PDF report.
- **No Practice / Exam mode enforcement yet:** Expected values, simulation arrays, reference plots, worked solutions, what-if/sweep/CIR/ASC endpoints, and LLM facts are always exposed to students.
- **Oscilloscope CV overfitting:** `vision.py` uses hardcoded bezel/crop ratios for 4 scope styles (GW Instek/ATTEN/Rigol); fails on generic brands (Keysight, Tektronix, Siglent) without manual crop; `transfer()` supports only yellow/cyan; 1–99% percentile clipping slightly attenuates sharp peaks.
- **In-memory import jobs (`import_jobs.py`):** Lost on restart and incompatible with multi-worker deployments.
- **Unseen validation:** No 10-handout unseen benchmark or new-instrument photo validation run yet; Gemini API quota requires fresh user authorization before any cloud calls.

## 5. Phased Development Plan

| Phase | Scope | Target Branch | Status |
| --- | --- | --- | --- |
| **Phase 1** | Single PDF – Single Lab architecture (`LabAssignment`, `LabSection`, `LabProgress`, backward-compatible API, instructor section management, student multi-section workspace, unified multi-section PDF report, Flutter section navigation) + urgent confirmed bug fixes (`import.js`, `tolerances.py`, `assistant.py`, `signals.py`) | `feat/lab-assignments` | **Completed & CI Green (`c5f9eb9`)** |
| **Phase 2** | Practice & Exam Modes (server-side policy engine in Django, full leak audit across `labs/`, `detail()`, `act()`, `assistant.py`, `report.py`, attempt/hint tracking, instructor release flow, Web + Flutter UI parity) | `feat/practice-exam-modes` | **Completed & CI Green (`f797e04`)** |
| **Phase 3** | Circuit Drawing, SPICE Accuracy & EE Robustness (connected schematic layout for op-amps/MOSFETs/CC/CB/PNP/diff-amp/active-filters, adaptive settling & RMS consistency, multi-sine support, EE operating-region diagnostics) | `feat/ee-simulation-schematics` | **Completed & Pushed (`cb58a4a`)** |
| **Phase 4** | PDF & Handout Reading Improvements (generalized offline parsing, figure-aware step linking, unknown-value grouping fix, cleaner `clean_question`, disk-backed import cache) | `feat/handout-extraction` | **Completed & Pushed (`0028eee`)** |
| **Phase 5** | Oscilloscope CV & Signal Processing (brand-agnostic grid/ROI detection, 4-color two-channel transfer, peak-preserving trace recovery, confidence scoring & actionable capture guidance) | `feat/scope-vision-pipeline` | **Completed & Pushed (`315732b`)** |
| **Phase 6** | UX Polish, Browser E2E Verification & Unseen Academic Validation (10 unseen university handouts benchmark, 6 real scope photos validation, Bode label UX polish, `docs/unseen-validation.md`) | `feat/validation-ux` | **Completed (Ready for PR & Merge Approval)** |

## 6. Technical Decisions & Handoff Notes

- **Backward compatibility first:** Legacy standalone `Experiment` records remain intact and are exposed as 1-section labs (`LabAssignment` + `LabSection`) via a reversible Django migration, keeping existing `Session` and `Measurement` rows preserved.
- **Security & privacy:** Never commit `.env`, API keys, raw private PDFs, student photos, or SQLite DB files. Do not call paid APIs (Gemini, Azure) without explicit user approval.
- **Verification before every PR:** Run `ruff check .`, `python manage.py test --noinput`, `flutter analyze`, `flutter test`, and `flutter build apk --release`, then verify both GitHub Actions jobs (`api` and `android`) pass before requesting merge approval into `main`.

# ScopeSense Project Status

*Last updated: 2026-12-20 · Maintainer handoff log for EE 471*

## Unified Milestone on `feat/pro-schematic-engine` (Ready for `main` Merge Approval)

All six parallel engineering tracks have been audited (zero binary/secret leaks, zero merge conflicts), cleanly integrated into **`feat/pro-schematic-engine`**, and verified together:

| Check | Command | Result |
| --- | --- | --- |
| Python lint | `python -m ruff check .` | **PASS** (0 issues) |
| Full Django test suite | `python manage.py test --noinput` | **PASS** (**212 / 212 tests**, 64.0s) |
| Flutter static analysis | `flutter analyze` (in `mobile/`) | **PASS** (0 issues) |
| Flutter unit/widget tests | `flutter test` (in `mobile/`) | **PASS** (**14 / 14 tests**) |
| EE Analytical Accuracy Bench | `python tools/ee_analytical_bench.py` (`docs/ee-accuracy-report.md`) | **34 / 34 PASS** (`ee_checks` 34/34, SVG 0 `<rect>` & 100% pins 34/34) |
| Raster Detector Eval (SINA IC) | `python -m tools.eval_raster` (`docs/eval-raster-report.md`) | **30 / 30 (F1=1.000, IoU=0.943)** vs legacy `symbols.pt` **0 / 30**; PyTorch=ONNX (cos=1.000) |

### Integrated Tracks (Zero Conflicts)
1. **Web Import Review & Interactive Lab Bench (`feat/pro-schematic-engine`):** `Original (PDF) / Reconstructed / Optimized` view switcher, yellow suspicious-pin highlights, pin-level local repair + re-simulate, `v6` cache, interactive **+/- / Fit / Fullscreen** zoom, Practice-mode clickable DC node/device inspector, Exam zero-leak regression tests (`lab/test_modes.py`), and Chrome E2E across 390px/768px/1365px (0 JS errors).
2. **Offline Evaluation, Graph Diff & Opt-in SINA Detector (`feat/eval-raster`):** `tools/eval_circuits.py`, `tools/eval_raster.py`, permutation-independent `lab/graph_diff.py` (yellow pin warning list), opt-in SINA backend (`SCOPESENSE_SINA_MODEL`) in `lab/detector.py` with silent fallback (no weights committed), and `docs/eval-raster-report.md`.
3. **Android App Parity & Oscilloscope Vision Hardening (`feat/mobile-scope-polish`):** `mobile/lib/main.dart` + `mobile/test/widget_test.dart` (14 tests) covering multi-section progress, Exam zero-leak lock rules, EE region notes, narrow-phone layout, and 4-color scope feedback; hardened `lab/trace.py`, `lab/vision.py`, `lab/signals.py`, and `lab/test_vision_pipeline.py`.
4. **Publication-Grade Lab PDF Reports & OpenAPI (`feat/pro-lab-report`):** Upgraded `lab/report.py` (`report` + `assignment_report`) with EE operating-region tables, clean `KeepTogether` pagination, strict Exam zero-leak enforcement (`lab/test_report_quality.py`), and refreshed `docs/openapi.yaml`.
5. **34-Circuit EE Analytical Accuracy Suite (`feat/ee-analytical-suite`):** `tools/ee_analytical_bench.py`, `lab/test_ee_analytical.py`, and `docs/ee-accuracy-report.md` verifying 34 classic passive, diode, BJT, MOSFET, op-amp, and active-filter circuits against closed-form analytical equations.
6. **Universal Textbook Schematic Engine (`feat/textbook-schematics`):** Added `lab/advanced_layouts.py` (planar diamond `bridge_rectifier`, diode-biased `class_ab_push_pull`, 2–4 op-amp `multi_opamp_layout` incl. 3-op-amp instrumentation amp, and compact `networkx` `layered_general_svg` signal-flow router), expanded `lab/stage_layout.py` (2-stage AC-coupled CE-CE, emitter bypass caps, output coupling, MOSFET Cascode & Active-Loaded CS), fixed `Canvas.mosfet(..., invert=...)`, diagonal outward labels, Wien Bridge series feedback, Comparator `R1/R2` clearance, and MFB Band-Pass `plus_n=="0"` bug; browser-verified at 530px card width across 23 topologies (`lab/test_schematic_geometry.py`).

### Honest Remaining Gaps & Next Milestone
- **End-to-end raster PDF wiring extraction:** SINA IC detects 30/30 component boxes on raster PDFs, while full wire/pin connectivity on raster-only pages still requires combining SINA detections with OpenCV wire-tracing + Gemini cross-validation (currently raster pages honestly abstain in offline mode).
- **Base `main` (`37db6f2`) is untouched** awaiting explicit owner approval to merge `feat/pro-schematic-engine` into `main`.

## General vector graph milestone on feat/pro-schematic-engine (edbcaef)

- Added `lab/pdf_geometry.py` (nested Form XObjects, composed matrices, Bezier flattening), `lab/vector_engine.py` (orientation-independent R/C/L/D/Q/M/V/I recognizers, ground bars and open-triangle grounds, printed net/supply ports, small PDF gap/axis-skew healing, chain zigzags, explicit feedback-crossing inference) and `lab/circuit_graph.py` (`scopesense.circuit_graph/1` shared graph, net resolution, validation, SPICE rows).
- Offline vector import now prefers the shared graph and compares legacy CAD-layer MOS tracing before choosing a result. Review results expose `result.graph` and `result.views` (`reconstructed` source-layout SVG plus `optimized` auto-routed SVG); reconstructed SVG preserves source coordinates with `data-element`/`data-nodes`, no `<rect>` boxes.
- Local unseen vector handouts now yield reviewable graphs: 0.pdf pages 1-2 (BJT diff pair/mirror and Norton source), 1.pdf page 2 (NMOS mirror/cascode/active load), 2.pdf pages 1,3,4,8 (six active-filter figures with repeated topologies merged), 4.pdf pages 1,3,4 (supply stack, Class-B and Class-AB push-pull with diode bias string). Raster-only 3.pdf/5.pdf return a clear abstention/vision message. Missing printed values and supply magnitudes stay explicit `?`/inferred-supply warnings.
- Verified 168 Django tests and Ruff pass; the eight-graph public harness still passes (NED 0, DC error ~3.5e-8 V, max AC gain/phase error ~0.001 dB / 0.0026 deg). No SINA/Netlistify model weights are enabled or committed; no cloud quota used. Handoff updated at `docs/ScopeSense-Berkay-Handoff.docx`.

## Offline electrical validation on feat/pro-schematic-engine

See [the reproduction steps and first-pass failures](docs/vector-review.md). The local pipeline now checks electrical connectivity and tries vector tracing before local vision. Review drafts before publishing. Eight selected graphs pass after supplying missing fields. Unseen raster handouts remain a major gap. Reimport to regenerate old drafts. No change to main or cloud quotas.

## Schematic review checkpoint on feat/pro-schematic-engine

This checkpoint supersedes the earlier Phase 9 task list below. Base main was 37db6f2. The branch started this review at 1096b25. Check the current branch tip with git log -1.

- d5eeb61 added unresolved previews and structural warnings. 036b76d added stage placement, drawing bounds and feedback geometry tests. The follow-up adds source comparison, pin inspection and stricter checks on AI repair proposals.
- Local verification passed 142 Django tests, Ruff, Flutter analysis and 8 Flutter tests. JavaScript syntax checks passed for import.js and student.js. No new provider requests were made. These checks do not validate a fresh cloud extraction or certify Exam isolation.
- Chrome rendered a local test board at 530 CSS px per drawing. The 54 entries include 16 locally replayed drafts, 28 previously extracted examples and 10 test cases. Cases overlap. One raw unit suffix was normalized for the board. Bounding-box checks found no text/text or text/external-polyline intersections with a 1 px inset. This does not test every pin, curve, symbol or intersection. The comparison dialog was exercised with a local preview fixture.
- The cached 16-section handout produced 16 previews and 6 simulations. Section values marked ? remain unknown. The source comparison exposed a reversed comparator, a parallel divider and two output stages with grounded emitters and incorrect feedback. The new diagnostics flag suspicious structures. They do not silently replace wiring. Feedback and polarity still need instructor inspection.
- Reference check for a complementary output pair driven at 500 Hz, 0.5 Vpp with a 2.2 kOhm load and equal 10 kOhm feedback resistors gave 0.010797 Vpp with feedback before the output stage and 0.999889 Vpp after it. The ideal drive made the trial input shunts of 2 and 5 kOhm equivalent. This is a manually entered signal-path comparison with generic devices. Supply bypass capacitors were omitted.
- In review, choose Compare with PDF and click a symbol to inspect pins. This requires the original file in the tab. Recheck locally after editing. Cached results preserve their previous extraction and may contain old simulation values. A new provider import may use quota.
- Remaining work includes new blind holdout comparisons against instructor-traced circuits, distinguishing similarly drawn feedback paths, open-collector model fidelity, and compact routing for ambiguous or branching layouts. The cascade layout targets unambiguous base-driven BJT chains, not arbitrary graphs. Do not treat the older completion claims as fresh measurements.
- Local launch uses port 8471. Do not commit the local review HTML, handouts, caches, credentials or test fixtures containing original pages. Ask the owner before merging into main.

## 1. Previous State & Repository Metadata

- **Repository:** `https://github.com/ozgursntrk/ScopeSense`
- **Base `main` commit:** `37db6f2` (Phases 1–8 merged and pushed to `origin/main`)
- **Active working branch:** `feat/pro-schematic-engine` (branched from `main` `37db6f2`)
- **Feature branches pushed to GitHub:**
  - `origin/main` (`37db6f2`) — **Merged & pushed** (Phases 1–8: multi-section labs, exam mode, connected schematics, chunked Flash PDF import, CV pipeline, visual SPICE self-repair)
  - `origin/feat/pro-schematic-engine` — **In progress (Checkpoint 1 pushed)**: stabilized physical rail-clamped op-amp SPICE macro (`E -> 1k/100p -> B_tanh`) + open-collector current source EE diagnostic; universal textbook schematic engine overhaul queued next.
- **Preserved local untracked files (do not commit unless requested):** `Proposal/`, `ScopeSense-Antigravity.docx`, `ScopeSense-Antigravity.md`, `tmp/`

## 2. Verified Test Results (2026-12-20)

All checks executed on branch `feat/schematic-convergence-polish` using `%LOCALAPPDATA%\ScopeSense\venv\Scripts\python.exe` and local Flutter 3.50.1:

| Check | Command | Result |
| --- | --- | --- |
| Python lint | `python -m ruff check .` | **PASS** (0 issues) |
| Django test suite | `python manage.py test --noinput` | **PASS** (133/133 tests, incl. 10-topology automated SVG overlap & wiring audit) |
| Flutter static analysis | `flutter analyze` (in `mobile/`) | **PASS** (0 issues) |
| Flutter unit/widget tests | `flutter test` (in `mobile/`) | **PASS** (8/8 tests) |
| Live Browser E2E (Multi-Section + Exam + EE) | Isolated Waitress (`127.0.0.1:8473` & `8474`) | **PASS** (19/19 steps, 0 JS console errors) |
| Unseen 10-Handout Benchmark (Phase 6 baseline) | `docs/unseen-validation.md` (125 pages, 10 Flash-Lite calls) | **9/10 parsed to multi-section labs**, 12/41 immediate sim, 12/41 flagged `?`, 17/41 manual edit, 1/10 failed (reported) |
| Chunked Gemini 3 Flash Benchmark (Phase 7) | `docs/unseen-validation.md` (MIT 6.101 Lab 4 & Lab 3, 32 pages) | **28/28 circuits extracted (100% `[a]–[e]` separated)**, 8 immediate sim, 18 `?`, only 2 manual wiring (0 on Lab 3), **0 `<rect>` boxes** |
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

### Resolved in Phase 8 (`feat/schematic-convergence-polish`)
- **Batched visual SPICE self-repair (`lab/handout_reader.py`, `lab/handout.py`):** Added bounded single-pass batched repair (`repair_failed()`) that sends ONLY failed (non-`?`) circuits alongside their exact SPICE diagnostics and sliced source PDF pages for re-verification; reduced MIT 6.101 Lab 4 broken wiring count to **0 / 17** (`ok=9`, `need_vals=8`, `need_wiring=0`, `auto_repaired=2`, `AUTO_names=0`, `rects=0`). Tightened chunking (`MAX_PAGES_PER_CHUNK=7`, `min_span=5`) and added polite short-RPM `429` retry + clear quota guidance.
- **Clean auto-naming & fresh cache rendering (`lab/experiment_cases.py`, `lab/import_jobs.py`):** Renamed single-letter components cleanly (`C`→`C1`, `R`→`R1`, eliminating `CAUTO6`), bumped cache version to `v4`, and re-render SVGs / re-check failed drafts locally on disk-cache hit so cached results never serve stale drawings.
- **Browser-verified schematic upgrades (`lab/schematics_general.py`):**
  - Expanded `_differential_pair()` to render 3-transistor active tail current sources (`Q3` + divider bias) and 4-transistor current mirrors (`Q3+Q4`) symmetrically beneath the differential pair (verified in real browser with 0 defects on 16-component active-tail diff pair).
  - Added dedicated connected `_opamp_push_pull()` topology renderer for Op-Amp + complementary NPN/PNP push-pull stages (internal or external feedback, zero wire crossings).
  - Upgraded `_opamp_circuit()` to place series output elements (`D1`/`D2`) inline inside feedback loops (Simple & Improved Precision Rectifiers), place auxiliary bias/LED networks in a non-overlapping wired bottom band (PPG), route minus-to-ground resistors horizontally without crossing the `+` input wire, render `0 V` standalone op-amp negative rails (`V_OP_NEG`) as `GND` pins, and draw crisp vector `-`/`+` glyphs inside op-amp triangles.
  - Expanded `_single_transistor_current_source()` (connected single-BJT/MOSFET open-collector current source with negative/positive supply rail) and `_opamp_circuit()` (zero-overlap parallel shunts on `-` input + full inline Sallen-Key / MFB active-filter midpoint feedback loops).
  - Upgraded `general_svg()` fallback to a **true channel-and-gutter orthogonal router** (dedicated empty vertical gutters between columns + empty horizontal routing channels between rows) so EVERY shared signal net is physically wired with zero wires slicing through component bodies, verified mathematically across 10 diverse circuit families by `lab/test_schematic_geometry.py`.
  - Fixed `clean_value()` to normalize symbolic unprinted passive values (`R1 out 2 R1`, `R2 3 0 R2`, `C1 2 0 C`) to `?` instead of raising `Invalid SPICE value`.
- **SPICE floating-node diagnostics & nonlinear convergence (`lab/spice.py`):**
  - Added `_floating_nodes()` pre-check raising exact actionable node messages (`Floating node '2' (only on E1)`) instead of generic failures.
  - Added automatic `relaxed=True` SPICE stabilization retry (`gmin=1e-10`, `rshunt=1e12`, `reltol=3e-3`, `method=gear`, `gminsteps=20`, `srcsteps=20`) enabling Class-B push-pull-in-feedback circuits to converge to 0.01% accuracy (`0.9999 Vpp` vs `1.000 Vpp` expected) without exposing local temp file paths in errors.

### Resolved in Phase 7 (`feat/universal-pdf-schematics`)
- **Accuracy-first chunked PDF extraction (`lab/assistant.py`, `lab/handout_reader.py`, `lab/handout.py`, `lab/import_jobs.py`):** Upgraded default handout extraction from single-shot `gemini-3.1-flash-lite` (`MINIMAL`) to heading-aligned chunked **`gemini-3-flash-preview`** (`<= 6` pages/chunk, `MAX_CIRCUITS=28`, reasoning enabled, `503` retry) with selectable `Accurate (Flash)` / `Max Accuracy (Pro)` / `Fast (Flash-Lite)` presets and optional provider-agnostic `OpenAI-compatible` vision API support (`OPENAI_COMPAT_*`). Cache version bumped to `v3`.
- **Universal SPICE parser & variant resilience (`lab/spice.py`, `lab/experiment_cases.py`, `lab/handout.py`):** Added schematic node sanitization (`vin+`→`vin_p`, `vin-`→`vin_m`), JEDEC part aliasing (`D1N914`→`D1N4148`, `1N400x`→`DRECT`, `2N3904`/`BC547`/`LM394`→`QNPN`, `2N3906`/`BC557`→`QPNP`, `2N7000`/`BS250`→`MN`/`MP`, excluding specialty diodes), lowercase unit suffixes (`6.8nf`, `10uf`, `1.5Meg`), dynamic ideal-op-amp supply rail clipping diagnostics (eliminating false single-ended wire alarms on `Vcc`/`Vee`), and `?`-variant isolation so an unknown variant never invalidates a working base circuit.
- **Universal connected schematic renderer (`lab/schematics_general.py`, `lab/schematic.py`):** Removed dead `schemdraw` `<rect>` fallback completely; added symmetrical BJT/MOSFET Differential Pair layout, expanded Op-Amp layout (diodes, positive feedback, multi-input adders, series RC, op-amp rail pins), and orthogonal net-bus wire routing for arbitrary circuits.
- **Instructor UX (`lab/static/import.js`, `studio.js`, `app.js`, `launch.py`):** Added one-click **"Apply to all matching sections"** propagation for shared unknown (`?`) component values, model quality selector, EE bias cards in review view, DC-cutoff gain tile context (`DC cutoff · see Vpp`), and stale-process warning in `launch.py`.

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

### Remaining Known Limitations (Honest Scope Boundaries)
- **Non-SPICE specialty devices:** Optical sensors (photodiodes/LEDs), JFETs (`J`), coupled inductors/transformers (`K`), Zener/Schottky diodes, and real finite-slew-rate / rail-saturating op-amp macromodels are not in the allowlisted SPICE subset yet; circuits requiring them are surfaced cleanly as incomplete sections with warnings for instructor review.
- **Relative phase tolerance near `0°`:** Always configure a non-zero absolute floor (`absolute`) on phase readings near zero degrees.
- **Physical Android APK:** Rebuild `ScopeSense.apk` via `.\tools\build-android.ps1` before installing on a physical phone to include Phases 1–2 multi-section & Exam UI updates.

## 5. Phased Development Plan

| Phase | Scope | Target Branch | Status |
| --- | --- | --- | --- |
| **Phase 1** | Single PDF – Single Lab architecture (`LabAssignment`, `LabSection`, `LabProgress`, backward-compatible API, instructor section management, student multi-section workspace, unified multi-section PDF report, Flutter section navigation) + urgent confirmed bug fixes (`import.js`, `tolerances.py`, `assistant.py`, `signals.py`) | `feat/lab-assignments` | **Completed & CI Green (`c5f9eb9`)** |
| **Phase 2** | Practice & Exam Modes (server-side policy engine in Django, full leak audit across `labs/`, `detail()`, `act()`, `assistant.py`, `report.py`, attempt/hint tracking, instructor release flow, Web + Flutter UI parity) | `feat/practice-exam-modes` | **Completed & CI Green (`f797e04`)** |
| **Phase 3** | Circuit Drawing, SPICE Accuracy & EE Robustness (connected schematic layout for op-amps/MOSFETs/CC/CB/PNP/diff-amp/active-filters, adaptive settling & RMS consistency, multi-sine support, EE operating-region diagnostics) | `feat/ee-simulation-schematics` | **Completed & Pushed (`cb58a4a`)** |
| **Phase 4** | PDF & Handout Reading Improvements (generalized offline parsing, figure-aware step linking, unknown-value grouping fix, cleaner `clean_question`, disk-backed import cache) | `feat/handout-extraction` | **Completed & Pushed (`0028eee`)** |
| **Phase 5** | Oscilloscope CV & Signal Processing (brand-agnostic grid/ROI detection, 4-color two-channel transfer, peak-preserving trace recovery, confidence scoring & actionable capture guidance) | `feat/scope-vision-pipeline` | **Completed & Pushed (`315732b`)** |
| **Phase 6** | UX Polish, Browser E2E Verification & Unseen Academic Validation (10 unseen university handouts benchmark, 6 real scope photos validation, Bode label UX polish, `docs/unseen-validation.md`) | `feat/validation-ux` | **Completed & Pushed (`fdad129`)** |
| **Phase 7** | Universal Chunked Flash PDF Extraction, SPICE Sanitization/Aliasing, Symmetrical Diff-Pair & Wired Schematics, Shared-`?` UX | `feat/universal-pdf-schematics` | **Merged into `main` (`59d2a29`)** |
| **Phase 8** | Batched Visual SPICE Self-Repair, Clean Naming, `v5` Cache Refresh, Floating-Node Diagnostics, Active-Tail Diff-Pair & Channel-Routed `general_svg`, 10-Topology Geometry Audit | `feat/schematic-convergence-polish` | **Merged into `main` (`37db6f2`)** |
| **Phase 9** | **Pro Universal Schematic Engine & Physical Op-Amp Rail Clamping:** Stabilized `E -> R/C -> B_tanh` op-amp rails (done), auto-cropped tight SVG `viewBox` + textbook `15–17px` typography, `networkx` multi-stage transistor signal-flow renderer, `_opamp_circuit()` comparator pull-up & `V1` stub fixes, `general_svg()` clean pin labels, visual verification at real ~530 px card widths across 20+ university circuits | `feat/pro-schematic-engine` | **In Progress (Checkpoint 1 pushed)** |

## 6. Technical Decisions & Handoff Notes (Next-Chat Quick Start)

### Earlier Phase 9 plan on `feat/pro-schematic-engine`
1. **Completed & Verified in Checkpoint 1 (`lab/spice.py`, `lab/test_universal_pipeline.py`):**
   - Replaced raw unbounded `E` op-amp voltage sources (which produced absurd `±500,000 V` on open-loop Comparators and `-1331 V` on single-supply PPG) with a physically stabilized rail-clamped macro (`EOP -> ROP 1k / COP 100p -> BOP tanh` using `_opamp_rails()`), skipped on `EGAIN` when `EBUF` is present so catalog single-pole Bode plots stay exact to 0.000%.
   - Verified 34/34 tests pass (`lab.test_ee_circuits`, `lab.test_universal_pipeline`, `lab.tests`), including Precision Rectifier, Op-Amp Push-Pull (`0.9999 Vpp`), Comparator (`±15.0000 V` exact), and Single-Supply `+5 V` clipping.
   - Upgraded `ee_checks()` to distinguish unloaded open-collector current sources (`c_deg == 1`) from biased saturation faults.
2. **Primary Remaining Work (User's Top Priority — Universal Left-Side Schematic Quality):**
   - **Auto-cropped tight `viewBox` + textbook typography in `lab/schematics_general.py` (`Canvas`):** In ScopeSense's `.pair` (handout review) and `.cols` (workspace) layouts (`lab/static/style.css`), SVGs render inside ~`530–640 px` wide left columns. Fixed `980–1200 px` viewBoxes with `11–13 px` fonts shrink labels to ~`5 px`. Track actual geometry + text bounding boxes in `Canvas` and emit an auto-cropped tight `viewBox` (~28 px margin) with `15–17 px` fonts and `stroke-width="2.5"` matching `lab/layouts.py` and `lab/ladder.py`.
   - **Fix `_opamp_circuit()` remaining defects:**
     - Exclude DC supply rail nodes (`cand in src_set` / tied to a DC `V` source) from `out_series_idx`, and route `{out_n, rail}` pull-up resistors (e.g., Comparator `Rpu out 7 10k`) vertically UPWARD from `out` to `+Vcc`.
     - Eliminate dangling upward wire stubs above `V1` by aligning `V1` top terminal `sy` with its branch `ty`.
     - Handle `Vref` + divider resistors cleanly on Comparators without crossing `V1`.
   - **Build `_multistage_transistor_layout(rows)` using `networkx` (already installed: `networkx 3.7` in `%LOCALAPPDATA%\ScopeSense\venv`):**
     - Handles ANY 2–6 transistor multi-stage analog circuit (e.g., 2-stage CE-CE, CE-CC, Cascode, Darlington, 3–4 transistor audio power amp like UW EE-332 `Q1 CE -> Q2 PNP VAS -> Q3/Q4 complementary push-pull` with global `Rfb`).
     - Orders stages left→right by signal distance from input `V1`, places `+Vcc` top rail and `GND`/`-Vee` bottom rail, stacks cascode (`Q2.e == Q1.c`) and complementary push-pull pairs (`Q_npn` over `Q_pnp` sharing base & emitter) vertically, places collector loads above and emitter loads below, base dividers to the left of each base, inter-stage coupling horizontally, and load `RL` on the right.
   - **Fix `_opamp_push_pull()` & `general_svg()` fallback:**
     - Make `_opamp_push_pull()` also recognize complementary emitter-follower push-pull variants cleanly (and watch out for AI-swapped C/E pins like `Q1 vout 6 15` in cached Lab 4 #14 — consider checking/warning or guiding repair when NPN emitter is tied to `+15 V`!).
     - In `general_svg()` channel-and-gutter fallback, keep left-exit pin labels (`B:`, `G:`, `-:`, `+:`) clear of vertical drop-gutter wires so wires NEVER slice through text.
   - **Expand `lab/test_schematic_geometry.py` & Real-Browser Visual Audit at 530 px Card Width:**
     - Test 20+ real circuits (zero Gemini API calls needed — pull directly from `tmp/unseen_validation/flash_chunked_results.json`, `%LOCALAPPDATA%\ScopeSense\import_cache/`, and synthetic multi-stage topologies: Cascode, Darlington, 2-stage CE-CE, 3–4 transistor audio amp, Comparator, Schmitt Trigger, Astable Oscillator, Sallen-Key, MFB bandpass, Precision Rectifiers, Diff Pairs, Op-Amp Push-Pull, PPG TIA, Current Source).
     - Assert 0 `<rect>`, 0 component overlaps, 0 text-through-wire collisions, 100% netlist-to-SVG pin fidelity, tight `viewBox` aspect ratio, and physical op-amp rail voltages.
     - Render an HTML visual gallery at realistic **530 px card width** (matching `.pair` / `.cols` in `style.css`), inspect screenshots in a real browser with `read_file`, and fix every single defect before finishing.
3. **Important Environment & Quota Reminders for Next Agent:**
   - **Zero Gemini API calls needed** for Phase 9 schematic & SPICE work (and `gemini-3-flash-preview` already hit its ~20/day free RPD quota on 2026-12-20).
   - **User's local server:** User may have `launch.py` running on port `8000`; run test servers on isolated ports (`8482+`) and remind user to restart `launch.py` when testing merged changes.
   - **Backward compatibility first:** Legacy standalone `Experiment` records remain intact via reversible migrations.
   - **Security & privacy:** Never commit `.env`, API keys, raw private PDFs, student photos, SQLite DB files, `Proposal/`, `ScopeSense-Antigravity.*`, or `tmp/`.
   - **Verification before merge:** Run `ruff check .`, `python manage.py test --noinput`, `flutter analyze`, `flutter test`, push branch to GitHub, verify remote branch, and ask user approval before merging into `main`.

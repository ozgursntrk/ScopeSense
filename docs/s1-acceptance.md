# Sprint 1 independent acceptance suite (06 QA)

This document describes the reproducible browser and Django acceptance suite for the
ScopeSense Sprint 1 integration. It is owned by the `codex/s1-06-qa` branch. The suite
lives only in `tools/s1_acceptance.js`, `tools/s1_acceptance.py` and
`lab/test_s1_acceptance_helpers.py`; it makes no product, migration or workflow change.

The gate is intentionally split into two commands:

- `--baseline` proves that the unchanged legacy commit `ca362b8` still works and records
  the capabilities that the legacy screen does not have.
- `--integrated` is the acceptance gate for the merged Sprint 1 result. It is expected to
  be **red on this branch** because the other owners' files are not present here. It was
  designed to be run on the integration checkout after all five UI/backend branches merge.

No command claims a merged release has passed unless it is actually run on the merged
checkout.

## Requirements and tool isolation

Start each PowerShell session in this worktree and source the local environment:

```powershell
. .\tmp\env.ps1
```

The suite uses:

- the Python interpreter selected by `SCOPE_PYTHON`, `S1_PYTHON`, `PYTHON` or the local
  `%LOCALAPPDATA%\ScopeSense\venv` path (falling back to `python3`/`python`);
- `ngspice` from `NGSPICE` or the local ScopeSense installation;
- local Chrome from `CHROME_PATH` or the standard Chrome/Edge locations;
- the already installed Playwright runner resolved through `NODE_PATH` (set by
  `tmp/env.ps1`) for browser automation, connected over loopback CDP to a Chrome process
  spawned by the suite itself.

No machine-specific checkout path is hardcoded. Every run creates a unique directory under
this checkout's `tmp/s1-acceptance/<run-id>/` with a **fresh** `SCOPE_HOME` at
`tmp/s1-acceptance/<run-id>/scope-home`, a temporary Chrome profile at
`tmp/s1-acceptance/<run-id>/chrome-profile`, and downloads at
`tmp/s1-acceptance/<run-id>/downloads`. The run executes real
`manage.py migrate --noinput` and `manage.py demo`, so Django, the isolated SQLite database
and ngspice process the seeded demo from scratch. Demo credentials are created by
`manage.py demo` only; the password is read from the local-demo note on the existing login
screen and is never written to logs or JSON.

The server is started with `manage.py runserver 127.0.0.1:<port> --noreload` on a free
loopback port. The default requested port is `--port` or 8896 (matching `$port` in
`tmp/env.ps1`); if the requested port is occupied, a free loopback port is selected
instead and the substitution is recorded in the summary. Chrome is started with a
temporary profile, no background networking, no proxy and a host-resolver rule that only
allows loopback. Browser requests outside the local origin are recorded and fail the gate.

Every spawned server and browser process is tracked by PID. Cleanup is PID-scoped (Windows
`taskkill /PID <own-pid> /T /F`, never broad image kills), runs on normal completion,
failed checks, fatal setup errors, `SIGINT` and `uncaughtException`/`unhandledRejection`,
and removes the temporary Chrome profile. Existing browsers, servers and user profiles
are never touched. Server output is saved to `tmp/s1-acceptance/<run-id>/server.log`
after redaction of JWTs, bearer headers, cookies, known demo/token secrets and sensitive
JSON keys. Summary JSON also passes through the redactor before it is written.

## Documented commands

### Baseline verification command

Run this from the worktree root after `. .\tmp\env.ps1` (the pipe keeps Windows
PowerShell 5.1 waiting when Node resolves to the VS Code Electron-as-Node fallback):

```powershell
& $node tools/s1_acceptance.js --baseline --port $port | Out-Host
```

Expected result on `ca362b8`: exit code `0` with all 13 baseline checks passing and a
summary at `tmp/s1-acceptance/latest-baseline.json`.

### Integrated acceptance command

Run this on the merged checkout after all branches are merged (and after
`. .\tmp\env.ps1` from that checkout root):

```powershell
& $node tools/s1_acceptance.js --integrated --port $port | Out-Host
```

Expected result on the merged result: exit code `0` with all 49 required checks passing.
Expected result on this unmerged branch: exit code `1` with clear diagnostic JSON, because
the new static assets, `showcase_key` metadata and `[data-s1="home"]` shell are absent. The
failure is a negative control, not a skipped or weakened gate. On this branch the assets
check, catalog metadata check and home root check fail, the home-dependent checks are
explicitly `blocked`, role/exam checks are blocked or fail for the attached reason, and the
final audit fails for the missing assets and missing RC context. `blocked` checks count as
non-success and force a nonzero exit.

Optional utility commands:

```powershell
& $node tools/s1_acceptance.js --self-test | Out-Host
& $py manage.py test lab.test_s1_acceptance_helpers --noinput
& $py -m ruff check tools/s1_acceptance.py lab/test_s1_acceptance_helpers.py
& $node --check tools/s1_acceptance.js
```

### Artifacts and timings

Every run writes:

- `tmp/s1-acceptance/<run-id>/summary.json` (and `latest-baseline.json` or
  `latest-integrated.json`): schema version, mode, git branch/commit, environment, required
  check manifest, per-check `pass`/`fail`/`blocked` status, errors/details, per-phase
  timings, preview/measure HTTP timings, redacted browser errors and evidence blocks;
- `tmp/s1-acceptance/<run-id>/server.log`: redacted Django log for the isolated server;
- `tmp/shots/<run-id>/`: critical screenshots and motion evidence. `summary.json` lists
  every screenshot by relative path.

The run exits nonzero if a mandatory control is missing, a required check is not executed,
a check is skipped/blocked, the app is blank, a JS/console error occurs, a required asset is
missing, an external request is attempted, or the final invariant check fails.

## What `--baseline` verifies (`ca362b8`)

The baseline flow deliberately uses legacy titles only to identify legacy content (the one
place title selection is allowed). It verifies:

1. **Student sign-in** through the real existing login form with the local demo password;
   header identity and 16 seeded legacy cards.
2. **Legacy clutter count**: exactly 16 flat `.experiment` cards, 0 `[data-s1]` hooks and
   0 featured controls.
3. **Legacy RC opens**: click the legacy "RC low-pass filter" card; the real
   `GET /api/labs/{id}/` opens the six-tab student bench and Measurements table.
4. **Independent 1 kHz reference math**: the seeded RC simulation (`1 kΩ`, `100 nF`,
   `2 Vpp`, `1 kHz`) is compared against both the JS and Python analytic references
   (`fc = 1/(2πRC)`, `Vpp = 2/√(1+(f/fc)²)`, RMS, gain dB, phase, frequency) and against
   the legacy table's displayed expected values, within rounding tolerances.
5. **Measurement, history and report**: type `1690 mV` into Output swing and press Enter;
   the real `/measure/` response is `inside`, the badge and advice update, Recent attempts
   records the entry; open the Report tab and verify the real `/report/` response is a
   non-empty `%PDF-` file.
6. **Instructor sign-in**: sign out, sign in as instructor, verify the teaching workspace,
   New experiment action, staff card actions, and the two-tab staff bench (Class results,
   Review & edit) with non-empty class content.
7. **Legacy limitations recorded**: 16 flat cards, no featured entries, no `[data-s1]`
   hooks, no RC workspace shell, no node switching, no auto-preview/verdict contract, no
   nominal/temporary split (legacy Check immediately writes `/measure/`), no design v2
   motion contract, and the practice preview endpoint probe is not available (HTTP 400
   "Unknown operation." on ca362b8). These are recorded as evidence, not hidden.
8. **No browser errors**: no page errors, console errors, failed requests or non-loopback
   requests.

Baseline screenshots: `baseline-home-1366.png`, `baseline-rc-1366.png`,
`baseline-measured-1366.png`, `baseline-report-1366.png`, `baseline-instructor-1366.png`,
`baseline-home-390.png`.

## What `--integrated` requires

The integrated gate drives real controls through real Chrome and real Django HTTP. It
never uses Playwright route interception, `fetch` mocks, fixture serving or fabricated
preview data. Product hooks used are those pinned in `tmp/CONTRACT.md`:
`[data-s1="home"]`, `[data-s1="other-labs"]`, `[data-open-lab="rc-lowpass" | "diode-halfwave"
| "bjt-bias"]`, `[data-s1="workspace"]`, `[data-s1="r"]`, `[data-s1="hz"]`,
`[data-s1="reading"]`, `[data-s1="check"]`, `[data-s1="reset"]`, `[data-s1="classic"]`,
`[data-s1="home-link"]`, `[data-s1="save"]`, `[data-s1="next-frequency"]`,
`[data-s1="result"]` (`data-verdict`), `[data-s1="instruments"]`, `[data-s1="scope"]`,
`[data-probe="in" | "out"]`. Titles are not used as integrated selectors; the RC lab id is
derived from `showcase_key` in `/api/labs/`, and save `idx` is derived from
`detail.readings[field.metric === "vpp"]`.

### Catalog, home and classic paths

- All six new static assets (`showcase_home.css/js`, `rc_workspace.css/js`,
  `rc_instruments.css/js`) load with HTTP 200; static/requests failures fail the gate.
- `/api/labs/` exposes exactly three canonical Practice featured entries with
  `showcase_key` `rc-lowpass`, `diode-halfwave`, `bjt-bias`; details echo the key; no other
  item/assignment carries a key. No lab IDs or answers are hardcoded.
- Student sign-in reaches a visible, non-blank `[data-s1="home"]` inside `#main`; exactly
  three featured entries appear once each in the contract order with no duplicate main RC.
- Home has a real non-empty waveform preview graphic (SVG paths or drawn canvas) in the
  design v2 palette; school activities cycle into the existing six-tab bench with the
  correct real lab detail request and return to the refreshed featured home.
- `[data-s1="other-labs"]` starts collapsed, expands to reveal the non-featured seeded
  legacy entries/assigned work without duplicating the main RC opener, opens a legacy lab
  on the existing bench, returns to home and collapses again. Persistent secondary controls
  are baselined out rather than miscounted as legacy entries.

### RC workspace, real preview HTTP and math

- Mandatory workspace controls are present, visible, uniquely mounted once in `#main`, and
  labels/initial state are correct (1000 Ω / 1000 Hz, OUT pressed, neutral empty reading
  with no answer-revealing placeholder, save not actionable before a nominal verified
  reading, task heading).
- Opening RC automatically sends a real `POST /api/labs/{rcId}/rc-preview/` with a
  numbers-only JSON body and receives HTTP 200 JSON. The browser response is compared both
  to independent JS/Python analytic math and to an independent direct Django HTTP request.
  `drive` and `wave` arrays are validated for at least 128 sorted matching timestamp pairs,
  finite values, 2 Vpp input amplitude, output amplitude, phase alignment and sinusoid fit.
  The Python helper independently validates every captured preview response, including
  inclusive ±5% bands, verdict classification, suggestion and channel fits.
- Preview request bodies are validated on every call: only `resistance_ohm`,
  `frequency_hz` and optional `reading_vpp` finite JSON numbers within `220..4700`,
  `50..5000`, `0..100`; no netlist, answer, identity, tolerance, role or path fields.
- Node switching: clicking/keyboard-activating `[data-probe]` toggles `aria-pressed`, changes
  only trace emphasis styles, keeps OUT as the task target, does not alter result/guidance
  or reading, and issues no preview or measure write.
- Design v2 palette tokens (`--s1-ink`, `--s1-muted`, `--s1-line`, `--s1-paper`,
  `--s1-accent`, `--s1-scope`, `--s1-in`, `--s1-out`) are defined with the specified values
  and retired teal colors are absent from visible new UI (`#header`, home, workspace,
  instruments). Instrument layout at desktop has schematic/scope pane geometry (~1/3 and
  ~2/3), target height, dashed gray input trace, solid orange output trace, readable
  labels (1 kΩ, 100 nF, IN/OUT), role=button probes and axis text >= 12 px.
- Required sequence with real HTTP responses and `data-verdict` matching every response:
  1. 100 Hz / 2.00 Vpp → `inconclusive` (ambiguous), amber feedback, plain-language copy,
     real 1000 Hz follow-up control, temporary state marker and no actionable save.
  2. Apply follow-up to reach 1 kHz; 2.00 Vpp → `possible_input`; follow-up hides.
  3. 1.69 Vpp → `consistent` with green feedback, enabled explicit save, reading focus
     preserved; no write yet.
  4. 0.50 Vpp via real Check button click → `mismatch`; focus/result handled; no write.
  5. Alternative 4700 Ω / 100 Hz → server suggests 200 Hz; clicking the follow-up sets
     200 Hz and hides suggestion; no write.
  6. Off-grid 1370 Ω / 1450 Hz (typed, not snapped) → preview matches analytic values;
     1.25 Vpp → `consistent` but still temporary and no save action; no write.
  7. Reset restores 1000 Ω / 1000 Hz, OUT probe, neutral reading/result and nominal state;
     no write.
- A database snapshot through the Python helper proves zero `/measure/` requests and zero
  measurements after all temporary checks. The explicit save is the only write:
  exactly one `POST /api/labs/{rcId}/measure/` with keys `{idx, value}` where `idx` is the
  `vpp` field index from detail and `value` is the unchanged nominal reading ~1.69. Its
  response is `inside`. After a real page reload and workspace reopen, the saved nominal
  reading is visible in the UI, present in `/api/labs/{rcId}/` history/values and still the
  only database measurement; no automatic write occurs on reload. The classic bench
  affordance opens the original 6-tab Measurements view with saved history and its back
  action returns to featured home.

### Roles, Exam zero-leak, real-network audit

- Instructor UI keeps the existing teaching workspace (`.experiment` cards, New experiment,
  View results/Manage lab) and the staff bench (Class results, Review & edit); staff are
  never routed into the student workspace. Role APIs enforce 403 for student
  `/api/studio/save/`, student `/api/studio/release/`, and instructor `/measure/`;
  instructor detail keeps expected readings/stats.
- An unreleased Exam fixture is created only through the real instructor
  `/api/studio/save/` route on the isolated demo (no hardcoded answers). Student Exam
  detail raw JSON must not expose `expected`, `wave`, `ac`, `vpp` or tolerances; the exam
  card has no mini reference. Student `POST /api/labs/{examId}/rc-preview/` (with null and
  numeric reading) must be non-2xx with a safe detail string, no leaked signal/target keys,
  no target voltage and not the "Unknown operation." route-missing response; the practice
  RC preview remains 200. Instructor still sees full Exam detail for review.
- The final audit checks zero JS page errors, zero console errors, zero non-aborted request
  failures, zero non-loopback requests, zero unexpected HTTP >= 400 responses, all six new
  assets 200, loaded stylesheets/scripts/images, no unnamed visible buttons, no pending or
  failed preview requests, every logged preview request/response passes validation, Django
  server log proves real `/rc-preview/` and `/measure/` HTTP calls, unexpected write
  endpoints are absent, and the database still has exactly the one explicit nominal save.

## Design v2 acceptance: motion, reduced motion, focus, layout, keyboard, touch

These assertions are independent of a pixel-perfect snapshot; screenshots and JSON
evidence are saved for human visual inspection.

- **Library ↔ workspace transition**: normal-motion entry and return each show a route
  transition/driver animation in the 180–380 ms window (design target 220–320 ms or native
  view-transition pseudo-animations) and it finishes; no perpetual/overlong running motion
  remains. Early, mid and settled frames are saved (`motion-entry-*`, `motion-return-*`).
- **Trace reveal**: scope reveals with a clipped/short animation in 350–620 ms (design target
  400–550 ms; reference study uses 600 ms). Changing R/f updates waveform geometry without
  replaying that entry reveal. Replay evidence is saved.
- **Feedback/guidance**: local feedback/guidance animation in 110–260 ms (design target
  140–200 ms) is observed when suggestion guidance appears and when a verdict changes.
- **Probe emphasis**: switching probes animates emphasis in 100–280 ms (design target
  160 ms) and leaves a persistent style change.
- **User-initiated replay with pause**: a real replay/play control starts a one-cycle scope
  animation (CSS/WAAPI observed or visual DOM/canvas signature change), a pause/stop control
  interrupts/freezes it, and no perpetual autoplay remains.
- **Reduced motion**: a fresh page with `prefers-reduced-motion: reduce` runs the same
  sign-in, RC open, 100 Hz ambiguous check, probe switch and return with no running motion
  over 40 ms; screenshots (`reduced-motion-home-1366.png`,
  `reduced-motion-workspace-1366.png`, `reduced-motion-ambiguous-1366.png`) and
  `reduced-motion-evidence.json` are saved in `tmp/shots/<run-id>/`.
- **Hidden document**: with `document.hidden`/`visibilityState` overridden to hidden (a
  DOM-level visibility simulation; no network interception), route/trace motion over 50 ms
  is skipped while the workspace remains functional. This boundary is reported honestly.
- **Focus return / scroll**: keyboard-open RC from a scrolled 390 px home, then activate
  `[data-s1="home-link"]` by keyboard; home scroll position (within 8 px) and focus on the
  RC opener are restored. Opening by keyboard manages focus into workspace content instead
  of leaving it on `body`. Fallback viewport height 520 px is used only if the 390×844 home
  is too short to have meaningful scroll range.
- **Keyboard / focus visibility**: real Tab traversal on home and workspace reaches every
  mandatory control, never focuses hidden/detached elements, and each required control has
  a visible outline/box-shadow/focus-within/SVG focus indicator. Probes are activated by
  Enter/Space; numeric R/f commit works with Enter and real typing + Tab change; reading
  checks work with Enter and with a real click on Check.
- **Layout stability**: during auto-preview, suggestion appearance and verdict change,
  instruments/R/HZ/reading/check bounds shift at most 2 px, result position shifts at most
  2 px, result height change is bounded at 24 px, and non-input layout shift (CLS) totals at
  most 0.05. At 1366×768 the primary reading/check action is fully visible without scrolling.
- **Accessible names / live result**: visible header/home/workspace controls have accessible
  names; form controls have labels/ARIA names; `[data-s1="result"]` is an `aria-live` or
  status/alert region; probes expose button role and valid `aria-pressed`.
- **Contrast / typography**: WCAG AA contrast is computed from effective backgrounds for
  key home/workspace text, action, result, reading/check and scope labels; body font stack
  is system sans; header is 60–64 px; measured page `h1` sizes are in the 30–44 px design
  range (desktop target 32–40); key body copy is >= 14.5 px (design body >= 15 px) and SVG
  scope axis text >= 12 px.
- **Responsive widths**: screenshots at **390×844, 768×1024, 1366×768 and 1920×1080** for
  home, expanded other labs, workspace, plus ambiguous/consistent states at 390 and 1366.
  No horizontal overflow or offending visible elements at those widths or extra 360 px and
  683 px (~200% zoom of 1366) probes. 1920 content respects max width ~1220 px and is
  centered; 390 has ~16 px gutters; desktop instrument side-by-side, 390 stacked readably;
  header height and primary-action visibility pass.
- **Mobile hit targets**: at 390 px every visible interactive target in header/home/
  workspace (including probes and local plot controls) is at least 44×44 px.
- **Touch**: real CDP touch events at 390 px open the RC workspace, toggle a probe and
  return home.
- **Rapid / late UI**: three rapid home→workspace→home cycles leave no ghost/duplicate
  workspace. Under CDP network latency (real HTTP throttling, not interception), rapid
  4700→1000 Ω changes settle on the last request with no stale 4700 Ω value or output
  display; navigating home while a delayed preview is in flight leaves home intact when the
  late response arrives, and reopening works once. Aborted requests (`net::ERR_ABORTED`)
  are recorded separately from failures.

### Real versus simulated boundaries

- Real in every live run: local Chrome (headless new), real HTTP to loopback Django, real
  SQLite migrations/demo, real ngspice in `manage.py demo` and Instructor Exam creation,
  real `/api/labs/` and `/api/labs/{id}/` endpoints, real `/rc-preview/` and `/measure/`
  requests, real browser DOM/keyboard/touch/screenshots.
- Never mocked/intercepted: preview HTTP requests/responses, asset loading, API role/Exam
  checks, login/session. No `page.route`, no fixture served, no test double for the app.
- Controlled test conditions only: CDP network latency in the rapid/late UI check;
  `document.hidden`/`visibilityState` override in the hidden-document motion check; the
  Exam fixture is created on the isolated fresh demo through the real instructor studio
  API rather than modifying seeded rows directly.
- Baseline capability probe sends one real preview request with a fresh isolated demo
  student token to record that the legacy branch has no preview endpoint. It does not
  weaken any integrated expectation.

## Helper verification (positive and adversarial)

The pure helpers exist in two independent implementations:

- JavaScript in `tools/s1_acceptance.js`: `rcReference`, `validatePreviewBody`,
  `validatePreviewPayload`, least-squares `fitSinusoid`, redaction and `runSelfTest`.
  `--self-test` checks independent analytic constants, verdict sequence, inclusive band
  edges, suggestions (including 4700 Ω / 100 Hz → 200 Hz), off-grid math, positive and
  adversarial request bodies, positive independent channel payloads, 23 payload mutations
  (missing/extra keys, tampered values/bands/verdict/echo/suggestion, scalar/short/unsorted
  waveforms, swapped channels, NaN/string/outlier, phase/amplitude tampering, null payload)
  and secret redaction.
- Python in `tools/s1_acceptance.py`: an independent implementation of the same analytic
  math, inclusive verdict/bands, suggestion search, 3×3 sinusoid fit and adversarial payload
  validation, plus a read-only `db-snapshot` command. `lab/test_s1_acceptance_helpers.py`
  (12 tests) checks independent formulas, contract reference values, inclusive edges,
  suggestions, positive payloads across 9 operating points, and adversarial bodies/payloads
  (schema, bands, reading echo, verdict, waveform channels, phase/amplitude, unsorted times,
  mismatched times, non-finite values, negative timestamps, outlier, malformed input).
  These helper tests are pure function tests and do not contain future-only product gates,
  so they are safe for Django test auto-discovery.
- Both validators were also exercised against the actual local ngspice arrays in
  `tmp/fixture.js` for all six sample operating points; all pass. `tmp/fixture.js` is never
  loaded by the acceptance run itself.

## Visual inspection is separate from functional assertions

Functional checks assert behavior, geometry thresholds, computed styles and motion
observations; they do not judge aesthetics with fragile pixel comparisons. The saved
screenshots and motion frames are the evidence for a human visual sign-off. During the
merged integration run, inspect:

- home hierarchy: one wide real RC oscilloscope invitation, two quieter numbered school
  lab rows, discreet Other labs action, no large marketing slogan, no duplicate main RC;
- workspace: connected schematic geometry, dark adjoining panes, one dominant reading/check
  action, pale R/f controls just below the instrument, clear neutral/amber/green states
  without relying on color alone;
- typography/spacing: waveform wordmark, restrained hairlines/flat surfaces, aligned
  structural edges, no overlaid text on traces, no gratuitous badges/shadows/teal;
- motion frames and reduced-motion frames side by side, plus early/mid/settled transition
  frames, to confirm the motion is calm and no fabricated intermediate telemetry appears;
- all four required width screenshots and the 390 px touch/focus evidence.

The visual review result (and any defects found) must be recorded in the integration
report; passing functional checks alone is not visual sign-off.

## What must be run in the integration checkout after all merges

1. In the integration worktree root, `. .\tmp\env.ps1`, verify branch/commit/status.
2. Run helper checks:
   `& $py manage.py test lab.test_s1_acceptance_helpers --noinput`,
   `& $py -m ruff check tools/s1_acceptance.py lab/test_s1_acceptance_helpers.py`,
   `& $node --check tools/s1_acceptance.js`, `& $node tools/s1_acceptance.js --self-test | Out-Host`.
3. Run the integrated gate:
   `& $node tools/s1_acceptance.js --integrated --port $port | Out-Host`.
   It must exit `0` with `counts.fail = 0`, `counts.blocked = 0`, all 49 required checks
   present and passing. Inspect `tmp/s1-acceptance/latest-integrated.json` for timings,
   preview latencies, motion durations, evidence and artifacts.
4. If the merged checkout still contains the legacy baseline commit behavior, run
   `--baseline` on `ca362b8` (or before overwriting the baseline) to confirm the legacy
   proof remains green; do not edit `ca362b8`.
5. Inspect the screenshots and motion/reduced-motion JSON named in the integrated summary
   using the visual checklist above. Confirm no secrets in `summary.json` or `server.log`
   and no leftover browser/server processes or temporary profile.
6. Record the real integrated outcome and visual sign-off. Do not report a merged pass
   from this branch's red negative-control run.

## Manual 90-second student demo script

Use a fresh isolated demo server and Chrome profile (the `--integrated` run does this
automatically). Recovery notes are for the presenter.

| Time | Action | Expected behavior | Recovery |
| --- | --- | --- | --- |
| 0–8 s | Open loopback app, sign in as `student` with the local demo password | Calm new student home, three featured entries: RC low-pass invitation first, then two school labs; no flat teal grid | If sign-in fails, confirm `runserver` is on loopback and the isolated demo DB was migrated/seeded; reload |
| 8–20 s | Open Half-wave rectifier, use back to home; open Transistor biasing, use back | Existing six-tab classic bench loads the right lab; back returns to the refreshed featured home with three entries | If bench is blank, check browser console/server log; reopen from home |
| 20–30 s | Expand Other labs, briefly show legacy labs, collapse; open RC low-pass | Legacy labs are reachable without duplicating RC; RC opens one workspace with schematic left and live dark scope right | If Other labs does not expand, reload; if RC lacks workspace, verify new assets loaded 200 |
| 30–42 s | Click IN probe, then OUT; adjust R/f with keyboard | Trace highlight switches only; OUT remains target; auto-preview updates trace and meter values; no write | If preview stalls, check server log and loopback port; press Reset |
| 42–58 s | Enter 2.00 Vpp at 100 Hz → Check; click 1 kHz follow-up → Check 2.00 → Check 1.69 → Check 0.50 | Amber "fits both" with 1 kHz suggestion → `possible_input` → green `consistent` with Save → mismatch; all `data-verdict` values match HTTP responses; no save yet | If a state is unclear, Reset and repeat with the exact settings; verify reading input is empty before typing |
| 58–72 s | Type 4700 Ω / 100 Hz → try 200 Hz suggestion; type off-grid 1370 Ω / 1450 Hz and Check 1.25; press Reset | 200 Hz recommendation appears and applies; off-grid accepted without snapping, consistent but session-local; Reset returns 1000 Ω / 1000 Hz and OUT; no writes | If values snap, type into numeric inputs and press Enter; if save appears on temporary state, flag defect |
| 72–82 s | At 1000 Ω / 1000 Hz enter 1.69 → click Save; reload page; reopen RC | Exactly one measurement save; saved reading survives reload; reload does not auto-save | If save disabled, confirm nominal 1000/1000 and consistent 1.69; check DB snapshot |
| 82–90 s | Open Classic bench to show saved history; return home; optionally preview reduced-motion mode | Original Measurements tab/history shows the saved attempt; return restores home; reduced motion removes animation while keeping feedback | If history absent, open Recent attempts; if motion persists under reduced motion, flag defect |

## Troubleshooting

- `$node` may resolve to VS Code `Code.exe` with `ELECTRON_RUN_AS_NODE=1`; use the pipe
  `| Out-Host` shown in the commands, or run with `Start-Process -Wait`, so Windows
  PowerShell waits for completion.
- If the requested port is occupied, the suite automatically picks a free loopback port and
  records it; it never kills the existing listener.
- If a run is interrupted, the signal/uncaught handlers still perform PID-scoped cleanup
  and write a partial summary where possible. The temporary Chrome profile is removed;
  `summary.json`, `server.log`, `scope-home` and screenshots remain under `tmp/` for
  diagnosis (all gitignored).
- If the integrated gate is red on this branch, that is the expected negative control: see
  the `failures` and `blocked` entries in `latest-integrated.json` for the missing assets,
  catalog metadata and home shell rather than an environment failure.

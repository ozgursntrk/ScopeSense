# ScopeSense Sprint 2 acceptance, offline Practice gate and S1 recovery (06)

This document is owned by `codex/s2-06-acceptance` at base `ef65230` (isolated
worktree `06-acceptance`, loopback port `8926`). It records:

- the real Sprint 1 acceptance repair and its remaining cross-owner blockers;
- the new independent Sprint 2 gate (`tools/test_s2_acceptance.js`);
- exact rerun commands, observed real vs blocked/diagnostic counts;
- a 90-second demo path, screenshot review and prioritized release blockers.

Only owned files were changed: `tools/s1_acceptance.js`, `tools/s1_acceptance.py`
(read-only, no change needed), `lab/static/showcase_home.{js,css}`,
`lab/static/rc_instruments.{js,css}`, `tools/test_s2_acceptance.js` and this
document. `lab/static/rc_workspace.js/css`, `lab/templates/index.html`,
`lab/static/app.js`, `TASK.md` and `tmp/` were not staged or committed.

## 1. Observed status matrix (real, diagnostic and blocked)

All counts below are from real local Chrome over loopback CDP with a fresh
isolated SQLite database, real `manage.py migrate --noinput`, real
`manage.py demo` (17 ngspice simulations), real Django HTTP and no preview HTTP
mocking. "Diagnostic" is a clearly separated temporary harness under ignored
`tmp/diag/` that serves patched copies of the unowned `rc_workspace.js/css` to
inspect the remaining S1 checks; product files were never edited for it.

| Run | Mode | Pass | Fail | Blocked | Exit | Evidence |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| S1 integrated, real product | `node tools/s1_acceptance.js --integrated --port 8926` | 38 | 11 | 0 | 1 | `tmp/s1-acceptance/integrated-20261221T193109-11404-2492c9/summary.json` (34 screenshots) |
| S1 integrated, diagnostic harness | `node tmp/diag/s1_acceptance_diag.js --integrated --port 8926` | 49 | 0 | 0 | 0 | `tmp/diag/runs/integrated-20261221T193325-16884-9732e4/summary.json` (38 screenshots) |
| S2 integrated, real isolated branch | `node tools/test_s2_acceptance.js --integrated --port 8926` | 13 | 10 | 0 | 1 | `tmp/s2-acceptance/integrated-20261221T193256-18756-026b96/summary.json` (8 screenshots) |
| S2 merged 01+02+03+04+05 | not available on this isolated branch | - | - | - | - | Explicitly fails because S2 host/modules are absent; must be rerun after merge |
| S1 `--baseline` legacy negative control | not rerun here | - | - | - | - | Targets legacy `ca362b8`; current base is merged S1 `ef65230` |

Real S1 network/browser errors in the real run: 0 page errors, 0 console errors,
0 external requests, 60 real preview requests, 1 explicit `/measure/` request.
Real S2 isolated run: 0 page/console errors, 0 external requests, 0 downloads,
7 real preview requests, 1 explicit `/measure/` request, fresh DB 17 simulated
labs. Missing S2 module assets are "not requested" on this branch because
`index.html` does not load them yet; the S2 gate still fails those checks
explicitly instead of blocking or skipping.

## 2. Sprint 1 acceptance repair (real defects vs test mismatches)

Baseline reproduction on `ef65230` reproduced
`integrated.home_rc_preview`, `integrated.home_other_labs`,
`integrated.rc_shell_controls`, all downstream shell-dependent checks blocked
and `integrated.final_network_audit` failing.

### 2.1 Real defects fixed in owned UI

- **Home RC preview (`lab/static/showcase_home.js/css`)** - The real
  `item.mini` contains only the simulated OUT samples, and the preview SVG had
  one non-empty path (`OUT` only), so it failed the `home_rc_preview` graphic
  contract (needs >=2 non-empty paths and both orange output and light input
  traces). The owned preview now draws the calibrated 1 V peak / 2 Vpp sine
  drive at `item.frequency` on the same real time grid as the real simulated
  OUT samples. It uses `IN` dashed light (`--s1-in`), `OUT` solid orange
  (`--s1-out`), a two-entry legend, and a combined y-scale so the drive stays
  inside the plot. The output path remains the first `.s1-preview-trace path`
  with exactly 171 real mini samples (standalone `test_s1_home.js` contract).
  Added the missing `--s1-scope: #191b1e` token (01's CSS had only
  `--s1-preview`) and raised `.s1-hero-meta` from 13px to 15px. Verified by the
  real screenshot `integrated-home-1366.png`.
- **Instrument duplicate hook and probe collision (`lab/static/rc_instruments.js/css`)**
  - `rc_workspace.js` puts `data-s1="instruments"` on its empty mount host and
    `rc_instruments.js` put it on the real component root, producing 2 roots.
    `rc_workspace.js` is not owned by 06; `rc_instruments.mount` now drops the
    duplicate `data-s1` attribute from a legacy host before mounting, and the
    real `.rc-inst` root keeps the single hook. When 01 removes the host hook at
    source this line becomes a harmless no-op.
  - The component root also carried `data-probe="out"` for its own state, which
    made `document.querySelector('[data-probe="out"]')` resolve the root
    instead of the real `<button data-probe="out" aria-pressed="true">`. Root
    state moved to `data-active-probe` (and all `.rc-inst[data-probe=...]` CSS
    selectors to `.rc-inst[data-active-probe=...]`); the only `[data-probe]`
    nodes are now the two real buttons with `aria-pressed`. A compatibility
    `root.getAttribute('data-probe')` read was kept returning `state.probe` so
    the 03 standalone rig's `readState.probe` still works without a DOM
    `data-probe` attribute on the root.
  - `rc-circuit-note` and `rc-hint` were 12px `<p>` copy; both are now 15px
    with tighter line-height. To keep the primary reading/check action fully
    visible at 1366x768, `.rc-plot-wrap` is 174px (was 180) and the scope gap is
    6px (was 8): real measured instrument height 338.4px (target 300-365px) and
    check bottom 760.7px < 768px (`integrated.workspace-neutral-1366.png`).
- **Hidden-document motion (`showcase_home.js/css`)** - The body class
  `s1-motion-off` mirrors `document.hidden` on `visibilitychange`, disables
  CSS transitions/animations under the student body, and `openFeatured` does
  not add the busy press class while hidden/reduced motion. This fixed
  `integrated.hidden_document_motion_skip` (no button/arrow transitions while
  simulated hidden) without changing normal view transitions.

### 2.2 Test mismatches fixed with equivalent/stronger coverage and negative controls

- **`integrated.home_other_labs`** - 01's product intentionally switches to a
  visible sibling `[data-s1="other-labs-view"]` while hiding
  `[data-s1="home"]`; the old gate scoped visible controls to `[data-s1="home"]`
  and therefore saw 0 expanded entries. `legacyInteractiveReport` and
  `clickLegacyFirstEntry` now scope to `#main` with the same visibility, toggle
  and header filters; `clickOtherLabs` also uses the visible `My labs` back
  control when the secondary view hides the home action. A real reopen and
  close cycle is required. The old assertion "visible RC opener must be exactly
  1 while expanded" was wrong for the secondary view: the gate now requires
  exactly one featured RC opener in the DOM, never more than one visible, 0
  visible when the home is hidden behind the other-labs view (1 otherwise), the
  other view visible, and 3 featured openers after close. Negative control: an
  injected `display:none` button inside `#main` must not change the counted
  inventory (`negativeControlHiddenIgnored` in evidence).
- **`integrated.rc_shell_controls` / `initial_neutral_state` save hook** -
  02/03's product and standalone `test_s1_workspace.js` deliberately render the
  Save reading action only when a nominal consistent check makes it the single
  primary action (`saveVisible === false` initially). The gate previously
  required `[data-s1="save"]` to exist before entry. It now requires at most
  one save element and that save is blocked (absent, hidden or disabled) before
  entry, and still requires visible/enabled Save in the consistent nominal
  state plus the real explicit save flow. Negative control: `saveInfo` returns
  blocked when the element is absent; the old assertion was a product/test
  mismatch, not a missing save implementation.
- **`integrated.scope_instrument` / probe accessibility** - Native `<button>`
  elements have the implicit ARIA role `button`; the gate only read an explicit
  `role` attribute. It now computes the effective role and additionally
  requires both probes to be real `<button>` tags. Schematic measurement no
  longer relies on probes being SVG children (they are real buttons beside the
  SVG); it measures `.rc-schematic` inside the instrument root.
- **`getResultInfo` live region** - The helper returned `ariaLive` while
  callers read `live`; added the `live` alias (real product result has
  `aria-live="polite"`).
- **Amber classification** - The design reserves `--s1-accent` `#e9541e` for
  marks only; the consistent feedback chart legitimately draws the reading
  marker with that accent. The amber bucket now excludes exact accent `#e9541e`
  while keeping warn tokens (`#7a4510`, `#c9792b`, ...). Positive control:
  inconclusive feedback must still expose amber; negative control: consistent
  feedback must have green agreement and zero ambiguity amber.
- **Keyboard focus probe key** - `focusStyle` in `s1_acceptance.js` had a
  duplicate object key where a local `probe` object overwrote the
  `data-probe` string with `null`, so Tab focus on native probe buttons was
  keyed by text instead of `probe:in`/`probe:out`. Renamed the local detail
  field to `probeChild`; the keyboard gate now passes.
- **Explicit save reload expectation** - Workspace history is explicitly
  "Session history" and S1 contract says existing history stays accessible via
  the classic bench. After page reload the gate now proves a real post-reload
  nominal preview, a fresh neutral workspace session (1000/1000, empty reading,
  preview verdict, no history rows, save blocked), API detail history and DB
  persistence (exactly 1 measurement, exactly 1 total `/measure/` request), and
  the following `classic_history_access` check proves the saved 1.69 reading
  is visible in the classic Measurements history UI. This is stronger on
  persistence/no-automatic-write while respecting the session-local workspace.
- **Rapid late UI stale text** - The workspace always shows the persistent
  range helper `R1 220–4700 Ω · frequency 50–5000 Hz`; scanning raw
  `innerText` for `4700` produced a false stale result. The check strips only
  that helper, requires fresh nominal cutoff `1.59 kHz`, rejects stale 4700 /
  0.64/1.92 / 338–339 Hz result values, and still requires final R=1000.
- **Possible-input copy** - Product copy says "Closer to the IN range ... inside
  the simulated IN band"; the gate now accepts the exact label `IN` as well as
  the word `input`.
- **390px gutter measurement** - The desktop scrollbar rail is not a gutter;
  gutter checks now measure from `document.documentElement.clientWidth` (the
  layout viewport) while the existing overflow check still uses `innerWidth`.

### 2.3 Remaining real S1 failures (cross-owner product issues, not hidden)

Real S1 run: 38 pass / 11 fail. The diagnostic harness applies only the three
patches below to copies under `tmp/diag/overrides/` and then passes all 49
checks; this proves the remaining failures are not owned-UI regressions.

1. **Missing preview-time suggested-frequency control** -
   `lab/static/rc_workspace.js` (`feedbackModel`, around lines 955-965).
   Repro: open RC, enter frequency `100` and press Enter. The real preview HTTP
   200 response has `suggested_hz: 1000`, but `[data-s1="next-frequency"]` is
   absent until a check creates an inconclusive result. Same for `4700 Ω / 100
   Hz` (response `suggested_hz: 200`) before a check. Contract line 66 lists
   `[data-s1="next-frequency"] when suggested`, and the preview API supplies
   `suggested_hz` on preview snapshots. Patch suggestion in the neutral preview
   return of `feedbackModel`:
   ```js
   var previewSuggestion = freshPreview && state.snapshot ? Number(state.snapshot.suggested_hz) : NaN;
   var previewAction = (Number.isFinite(previewSuggestion) && previewSuggestion >= F_MIN && previewSuggestion <= F_MAX) ? {
     id: 'next-frequency', label: 'Try ' + formatHz(previewSuggestion), primary: true,
     run: function () { applyFrequency(previewSuggestion, { fromAction: true }); }
   } : null;
   return { tone: 'neutral', attr: attr, title: title, body: body, action: previewAction, ... };
   ```
   Cascade in real S1 run: `preview_sequence_100hz`,
   `preview_sequence_possible_input`, `preview_sequence_consistent`,
   `preview_sequence_mismatch`, `alternative_4700_100`, `off_grid_setting`,
   `no_writes_temporary_checks`, `motion_feedback_guidance`,
   `verdict_contracts` (9 checks).
2. **History helper body copy 13px** - `lab/static/rc_workspace.css`
   `.s1w-history-head p` (lines 860-865) is 13px; design body copy is >=15px.
   Patch: `font-size: 15px;` (keeps contrast). Causes real
   `integrated.contrast_typography` failure.
3. **Mobile input hit targets 40px high** - `lab/static/rc_workspace.css`
   `.s1w-num input` (line 443) and `.s1w-reading input` (line 700) are 40px tall
   inside 44px wrappers; measured actual inputs are 64x40 and 96x40 (<44px).
   Patch: set input `height: 44px` and wrapper `min-height: 44px` (or 46px with
   border) so the real target box is >=44px. Causes real
   `integrated.mobile_hit_targets` failure.

Integration notes for other owners:

- 01 (`lab/static/rc_workspace.js` line 437): remove the duplicate
  `data-s1="instruments"` from `.s1w-host` at source; keep the hook on the real
  `.rc-inst` root. 06's mount-time cleanup is only compatibility until merge.
- 03 (`tools/test_s1_instruments.js` `readState`): the DOM `data-probe`
  attribute now belongs only to the real probe buttons per
  `docs/s1-instruments.md`. The root state attribute is `data-active-probe`;
  the compatibility `root.getAttribute('data-probe')` shim keeps existing
  readState checks green, but the standalone rig should switch its state read
  to `data-active-probe` when convenient.
- 02/01: apply the three patches in section 2.3; the temporary diagnostic
  harness can be regenerated with `node tmp/diag/make_diag.js` and run with
  `node tmp/diag/s1_acceptance_diag.js --integrated --port 8926` (never commit
  `tmp/`, and never report its 49/49 as the real product result).

Downstream coverage recovered and observed in the diagnostic 49/49 run:
keyboard Tab/focus visibility, accessible names/live result, calibrated real
ngspice traces and math validation, responsive layout at 360/390/683/768/1366/
1920, Exam zero-leak/rejection, stale/rapid results, explicit persistence after
reload, classic history, reduced/hidden motion, touch, and final network audit.
The real run already passes 38 of them; the remaining 11 are the two CSS rules
and one preview-guidance gap above.

## 3. Independent Sprint 2 gate (`tools/test_s2_acceptance.js`)

### 3.1 Commands for the morning rerun

Run from this worktree root in PowerShell:

```powershell
. .\tmp\env.ps1

# Fast independent negative-control self-test (no Django/Chrome needed)
& $node tools/test_s2_acceptance.js --self-test | Out-Host

# Fresh isolated DB + real demo/ngspice + local Chrome S2 gate
& $node tools/test_s2_acceptance.js --integrated --port $port | Out-Host

# Existing S1 acceptance (real result; known cross-owner blockers in §2.3)
& $node tools/s1_acceptance.js --integrated --port $port | Out-Host
```

The pipe to `Out-Host` keeps Windows PowerShell waiting when `$node` resolves
to the VS Code Electron-as-Node fallback; an explicit `node.exe` works too.
Each integrated run creates its own fresh `SCOPE_HOME` under
`tmp/s2-acceptance/<run-id>/scope-home`, a temporary Chrome profile under the
same run directory, `server.log`, `summary.json`, and
`tmp/s2-acceptance/latest-integrated.json`. Screenshots go to
`tmp/shots/<run-id>/`. Port defaults to `$port`/`8926`; if busy, a free
loopback port is chosen and recorded in the summary. No packages, browsers or
external resources are downloaded.

No build step exists (classic scripts, no bundler/CDN). A manual local run is:

```powershell
. .\tmp\env.ps1
& $py manage.py check
& $py manage.py migrate --noinput
& $py manage.py demo
& $py manage.py runserver "127.0.0.1:$port" --noreload
```

### 3.2 What the S2 gate verifies

The gate uses only pinned `tmp/S2.md` hooks: `[data-s2="tools"]`,
`[data-s2="tab-{coach,challenge,compare,recap}"]`,
`[data-s2="panel-{...}"]`, module roots `[data-s2="{key}"]`, module globals
`window.ScopeCoach/ScopeChallenge/ScopeCompare/ScopeRecap`, exact labels
Guide/Predict/Compare/Recap, and bridge/state/history contracts. It attaches a
non-mocking test spy via `context.addInitScript` to wrap module exports and
record real mount/update/destroy calls, bridge calls, state snapshots (summary
only), and speech synthesis calls without replacing any product logic.

Required checks (23):

- Setup: independent self-tests, fresh migrate/demo (17 ngspice sims), local
  Django server, local headless Chrome (loopback-only host resolver; external
  requests recorded and blocked; downloads/popups/dialogs recorded and failed).
- `s2.assets_loaded`: all eight `/static/rc_{coach,challenge,compare,recap}.{js,css}`
  load HTTP 200. Missing files fail explicitly with the list.
- `s2.student_signin_role`, `s2.home_has_no_modules_outside_workspace`,
  `s2.baseline_workspace_and_preview`: real student login, no S2 hooks on home,
  real S1 workspace opens with real preview HTTP 200 (independent analytic
  validation of payload and arrays, real ngspice-backed output).
- `s2.tools_closed_by_default`, `s2.modules_present_exact_interface`,
  `s2.tools_open_and_four_tabs`, `s2.keyboard_tabs_and_focus`: one closed
  Practice tools disclosure on entry, no mounts/panels/tabs visible, no
  auto-speech; all four scripts export exactly one object with one `mount`
  function; disclosure opens with its real control; four labelled focusable
  tabs activate with keyboard Enter/Space, focus indicators visible, exactly
  one panel visible at a time.
- `s2.module_mount_lifecycle`: each module mounts synchronously into an
  attached `[data-s2="{key}"]` root inside its panel on first tab visit,
  returns `{update,destroy}`, gets an immediate `update(state)` call, receives
  exact bridge `{setCircuit,setProbe,open,close}`, never remounts on tab
  switches, hidden roots stay connected with panels hidden, and no bridge call
  happens inside `update`.
- `s2.module_interactions_all_four`: drives real controls in all four module
  roots, verifies bridge calls are synchronous booleans with valid range/keys,
  rejects bridge calls from `update`, checks no `/measure/` writes or page
  errors during module interactions, checks speech only as active user-
  initiated, captures a visible-region design scan (no gradients, emoji or
  cloud-AI copy), and takes a desktop screenshot per module.
- `s2.bridge_contract_and_state_broadcast`: validates every recorded state has
  exact 10 keys, active/resetId/revision/status/probe/busy types, ranges,
  snapshot null while stale and current for `r/f` when ready; all four modules
  (including hidden ones) receive broadcasts; resetId increases only on Reset
  circuit; delayed real preview shows a stale-null loading state then ready
  snapshot matching real HTTP `output_vpp`; probe switch changes only probe;
  repeated identical ready setting sends no extra request.
- `s2.real_sample_changes_and_history` and
  `s2.explicit_save_updates_history`: real 100 Hz sample amplitude/waveforms
  change vs nominal; two real checks produce newest-first session history with
  exact plain-copy shape (id, r, f, reading, verdict, nominal, suggested,
  saved), one check per action; zero `/measure/` requests and zero DB rows
  before any explicit click; one explicit Save reading produces exactly one
  `POST /measure/ {idx,value}`, one DB measurement and updates the same
  history id to saved without duplicating; when modules are present the same
  history broadcast is asserted on all four modules.
- `s2.responsive_overflow`: no horizontal overflow at 360/390/768/1366/1920 CSS
  px with workspace/tools visible; mobile screenshot.
- `s2.mobile_tools_repeat`: closes and reopens the disclosure with real CDP
  touch at 390x844, touches the Predict tab, drives a real control, verifies
  one panel visible, no overflow, all visible tools/tabs/module controls
  >=44x44px, no remount, then repeats tab switching (keyboard Compare + click
  Recap) at desktop 1366.
- `s2.destroy_on_exit_and_logout`: home-link exit and real Sign out from a
  tools-open workspace call destroy on mounted modules without later updates,
  remove S2 roots, clear the account session and return to sign-in.
- `s2.instructor_role_no_tools`: instructor UI keeps teaching workspace/staff
  bench tabs, mounts zero S2 modules/tools, and signs out cleanly.
- `s2.exam_disallowed_no_tools_or_leak`: creates an isolated Exam through the
  real instructor studio API, verifies student detail/card redaction, rejects
  student `rc-preview` with safe detail/no waveform/target leak, opens the
  Exam card in the student library and confirms zero S2 tools/modules and zero
  new mounts (no module outside eligible standalone RC Practice).
- `s2.network_and_design_audit`: 0 external requests (HTTP/WS), 0 downloads,
  0 popups/dialogs, 0 non-abort request failures, 0 page/console errors, 0
  HTTP >=400, all eight assets 200, every preview payload valid, Django log
  proves real preview and explicit measure HTTP, final DB count matches
  expected (0 or 1 explicit save), plus the captured S2 design scan.
- Absent-module resilience is proven structurally on this branch: with all
  S2 assets/globals/tools absent, the gate still passes baseline S1 student
  flow, preview, sample change, history, explicit save, logout, instructor and
  Exam checks while 10 S2 interface checks fail explicitly.

Self-test (`--self-test`, independent of product): 11/11 pass. It covers
contract constants/hooks/labels and explicit missing asset/global/hook
reporting; auto-open tools rejection; valid/stale/missing-key state rejection;
history shape/order/max-50/duplicate-id/saved-update controls; bridge
promise/non-boolean/out-of-range/uppercase-open/call-from-update rejection;
preview payload wrong output/short arrays/extra keys/verdict rejection;
network audit external/failure/5xx/error/download/popup detection; auto-speech
and off-tab speech rejection; emoji/gradient/cloud-AI text detection; secret
redaction.

### 3.3 Isolated branch status

Run `integrated-20261221T193256-18756-026b96`: **13 pass / 10 fail / 0 blocked,
exit 1**. Passed: setup (4), student sign-in, home no S2 hooks, baseline
workspace + real preview, real sample changes and history, explicit save and
history update, responsive overflow, exit/logout cleanup, instructor role,
Exam disallowed/no leak. Failed explicitly (not skipped, not mocked): missing
S2 assets, missing module globals/interface, missing tools hook, missing tabs,
missing mount lifecycle, missing module interactions, missing state broadcast
contract, missing mobile module repeat, and the final network/contract audit
due to those missing assets. This is the required negative behavior on this
isolated branch; the merged pass count is not claimed until 01-05 are merged
and this gate is rerun.

## 4. Screenshot review and prioritized release blockers

Reviewed real screenshots from the final runs:

- S1 `tmp/shots/integrated-20261221T193109-11404-2492c9/integrated-home-1366.png`:
  IN dashed light + OUT solid orange preview, clean legend, readable 15px
  metadata, one dominant RC invitation, no overflow.
- S1 `integrated-workspace-neutral-1366.png`, `workspace-390x844.png`,
  `workspace-consistent-1366x768.png`: graphite instrument remains dominant,
  schematic/scope side by side at desktop and stacked at 390, 15px notes/hint
  readable, primary reading/check now fully visible at 768px height, amber
  reading marker inside green consistent feedback is a mark (not ambiguity).
- S2 `tmp/shots/integrated-20261221T193256-18756-026b96/`:
  `s2-student-home-1366.png`, `s2-workspace-neutral-1366.png`,
  `s2-history-desktop-1366.png`, `s2-saved-history-1366.png`,
  `s2-workspace-mobile-390.png`, `s2-logged-out-1366.png`,
  `s2-instructor-1366.png`, `s2-exam-no-tools-1366.png`. The saved-history
  state shows "Saved 1.69 Vpp..." and `Nominal · Saved` history row; mobile
  stacked workspace has no overflow.
- Blocked/untested visuals explicitly: no Practice tools disclosure, tabs,
  panels or module screenshots exist on this isolated branch because 01-05 are
  absent (`s2-tools-*`, `s2-module-*`, `s2-mobile-tools-390.png` are only
  produced on merged runs). They must be visually reviewed at morning merge.

Prioritized blockers:

1. **P0 (merge gate):** 01 host (`data-s2="tools"`, four tabs/panels, load
   eight assets before `rc_workspace.js`) and 02-05 modules are absent on this
   isolated branch; S2 gate exits 1 with 10 explicit failures. Merge branches
   01-05, then run S2 gate and review module screenshots.
2. **P1:** preview-time `suggested_hz` guidance missing in
   `rc_workspace.js` (cascades 9 real S1 checks). Patch in §2.3.
3. **P1/P2:** `rc_workspace.css` history helper 13px and mobile input boxes
   40px high (2 real S1 checks). Patches in §2.3.
4. **P2 (merge hygiene):** 01 remove `.s1w-host[data-s1="instruments"]`
   duplicate; 03 standalone rig read `data-active-probe`; keep
   `tools/s1_acceptance.js` selector fixes documented above.

## 5. 90-second demo path (local, no network)

Use a fresh seeded isolated DB (`manage.py migrate && manage.py demo`, server
on loopback `$port`). Times approximate:

1. **0-10s** Open `http://127.0.0.1:$port/`, sign in as `student` with the
   local demo password note; show the quiet "My labs" home with the RC
   invitation preview (dashed IN drive + solid orange OUT response).
2. **10-25s** Select "Open experiment"; show the RC instrument, schematic,
   IN/OUT probes and neutral "Check your measurement" guidance at 1000 Ω /
   1000 Hz. Point out the real simulated values/readouts and visible primary
   Check action.
3. **25-40s** Set Frequency to `100`, Enter (real preview HTTP changes
   amplitude); enter reading `2.00`, press Enter -> calm amber "Fits both IN
   and OUT" with `Try 1 kHz` (on merged build the same suggestion also appears
   on the 100 Hz preview per §2.3 patch). Confirm no Save and no DB write.
4. **40-55s** Activate `Try 1 kHz`; enter `2.00` -> possible_input; enter
   `1.69` -> green "Consistent with OUT" and `Save reading`; click it once ->
   "Saved 1.69 Vpp..." and history row changes to `Nominal · Saved`.
5. **55-70s** Open Classic bench -> Measurements to show persisted reading in
   the original bench history; return to My labs; open Other labs and close it
   to show the quiet home is restored.
6. **70-85s** On merged checkout open Practice tools (collapsed by default),
   visit the four tabs Guide / Predict / Compare / Recap with keyboard and
   pointer, show real module interaction and single visible panel. On this
   isolated branch this step is blocked; show the explicit missing-module
   message from `tools/test_s2_acceptance.js`.
7. **85-90s** Sign out from the workspace header to return to the sign-in
   screen; optionally sign in as `instructor` to show the original teaching
   workspace and staff bench with no student Practice tools.

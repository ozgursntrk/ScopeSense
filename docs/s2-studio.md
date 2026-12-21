# Sprint 2 · 01 Studio integration and live RC journey

Owner: `codex/s2-01-studio` (base `ef65230`). Owned tracked files:

- `lab/templates/index.html`
- `lab/static/rc_workspace.js`
- `lab/static/rc_workspace.css`
- `tools/test_s2_studio.js`
- `docs/s2-studio.md`

Everything in the product code, tests, docs and copy is English. No production
stub was added for the optional `rc_coach`, `rc_challenge`, `rc_compare` or
`rc_recap` assets: those belong to branches 02–05 and are injected only as
temporary test spies in `tools/test_s2_studio.js`.

## 1. S1 integrated mount-count diagnosis and fix

Reproduced in local Chrome against real Django/ngspice before changing code:

- `[data-s1="workspace"]` = 1, `[data-s1="scope"]` = 1
- `[data-s1="instruments"]` = **2**
  - `.s1w-host[data-s1="instruments"]` (workspace wrapper)
  - `.rc-inst[data-s1="instruments"]` (the actual instrument root mounted by
    `rc_instruments.js`)

The duplicate made the S1 acceptance invariant `instrumentsCount === 1` fail.
Fix in `rc_workspace.js`:

- The `.s1w-host` wrapper no longer carries `data-s1="instruments"`.
- The wrapper is located by `.s1w-host`; the actual instrument root owns the
  single `[data-s1="instruments"]` and `[data-s1="scope"]` hooks.
- `ensureInstrumentHook()` enforces exactly one hook after mount and after each
  instrument update. For older standalone doubles whose `mount()` appends bare
  children without a root hook, the host temporarily carries the hook so
  `tools/test_s1_workspace.js` and its `[data-s1="instruments"] [data-probe]`
  selectors keep working. With the real instrument the wrapper stays clean.
- After the fix in real Chrome: workspace 1, instruments 1 (`rc-inst`), scope 1,
  `.s1w-host.hasAttribute('data-s1') === false`.
- Existing `tools/test_s1_workspace.js`: **20 checks, 20 passed, 0 failed**.

## 2. Asset wiring (`lab/templates/index.html`)

Classic assets only, no modules/bundler:

- Styles after existing CSS: `showcase_home.css`, `rc_workspace.css`,
  `rc_instruments.css`, then `rc_coach.css`, `rc_challenge.css`,
  `rc_compare.css`, `rc_recap.css`.
- Scripts after existing scripts: `showcase_home.js`, `rc_instruments.js`,
  then `rc_coach.js`, `rc_challenge.js`, `rc_compare.js`, `rc_recap.js`, then
  `rc_workspace.js`, immediately before the existing `start()` inline call.

## 3. S2 host contract

### DOM and modules

| Module | Global | Tab label | Host hooks |
| --- | --- | --- | --- |
| coach | `window.ScopeCoach` | Guide | `data-s2="tab-coach"`, `data-s2="panel-coach"` |
| challenge | `window.ScopeChallenge` | Predict | `data-s2="tab-challenge"`, `data-s2="panel-challenge"` |
| compare | `window.ScopeCompare` | Compare | `data-s2="tab-compare"`, `data-s2="panel-compare"` |
| recap | `window.ScopeRecap` | Recap | `data-s2="tab-recap"`, `data-s2="panel-recap"` |

- One disclosure `[data-s2="tools"]` inside the control strip
  (`aria-expanded`, `aria-controls`), one drawer with title **Practice tools**,
  one `role="tablist"` with four `role="tab"` buttons and four `role="tabpanel"`
  sections. One panel visible at a time; panels stay in the DOM when hidden.
- The panel element itself is passed to `mount(root, bridge)` only on the first
  visit to that tab, while attached and visible. The module creates its own
  root child with `data-s2="<key>"`. The host immediately calls `update(state)`
  once after mount.
- Every meaningful change publishes a new frozen state and calls `update` on
  **all** mounted modules, including hidden ones. Switching tabs, closing and
  reopening never remounts a module.
- Closing the drawer or switching tabs sets `active` to `null` or the new key,
  hides the previous panel and lets every module stop speech/animation/input
  through `state.active !== own key`. The host also hides inactive panels.
- Disabled/absent modules: tabs get `aria-disabled="true"`, `window.ScopeX`
  missing or invalid is never mounted, and selecting an unavailable tab keeps
  the current panel and announces `<Label> is unavailable in this build.`.
  With no modules at all, opening shows `No practice tools are available in
  this build.` and no panel; S1 controls keep working.
- Module exceptions are isolated: a throwing `mount` leaves the panel empty
  with `<Label> could not be opened.`; a throwing `update` destroys only that
  module, clears its panel, marks its tab unavailable and notes `<Label> stopped
  unexpectedly.`. Other modules, broadcasts and S1 controls continue.
- `destroy()` is called once per mounted module on workspace dispose (back to
  labs, classic/Report link, logout, account/session exit, double dispose), and
  teardown clears panels/timers and removes the view keydown listener. The host
  adds no `window`/`document` listeners and uses no storage.

### Published state

Read-only plain object, deep-frozen (`state`, `history`, each history entry,
`snapshot` and its arrays/pairs). Keys exactly:

`{active, revision, resetId, status, r, f, probe, snapshot, history, busy}`

- `active`: `"coach" | "challenge" | "compare" | "recap" | null` (null while
  closed; also null if opened with no modules available).
- `revision`: starts at 1 (initial), incremented by exactly 1 per broadcast.
  Identical states are deduplicated and not rebroadcast.
- `resetId`: 0; incremented only by circuit reset (`Reset circuit`, and the
  `Reset to nominal` action which calls the same `resetWorkspace`). Settings,
  probes, checks, saves, tabs and drawer open/close do not change it.
- `status`: `invalid` when inputs are invalid; `error` when preview failed;
  `ready` when a preview snapshot exists for current r/f; otherwise `loading`
  (including pending checks without a fresh preview).
- `r` / `f`: numbers in ohms / Hz; last valid values while inputs are invalid.
- `probe`: `"in" | "out"`, synchronized with the real instrument probe buttons
  and `bridge.setProbe`.
- `snapshot`: `null` while loading/stale/invalid/error; otherwise the exact S1
  preview/check JSON (16 keys, 1024-point finite sorted time-aligned arrays).
  When a checked result is no longer current (for example after editing the
  reading), the state reports the same snapshot as a preview
  (`reading_vpp: null`, `verdict: "preview"`), never inferred from history.
- `history`: newest first, max 50 new frozen plain copies with
  `{id, r, f, reading, verdict, nominal, suggested, saved}`. Checks appear
  once; saving updates `saved` on the same id; reset keeps history and clears
  selection. The UI marks the active row (`data-selected`, `aria-current`).
- `busy`: `true` while a check or save request is in flight.

### Bridge

Frozen object with exactly four synchronous boolean methods:

- `setCircuit({r, f})`: validates both are finite numbers in `220..4700` and
  `50..5000`; rejects strings/booleans/NaN/Infinity/out-of-range with `false`.
  Accepted input atomically updates both number inputs and sliders, clears any
  stale verdict/result, publishes `loading` with `snapshot: null`, and starts
  exactly one real preview through the existing `requestPreview` controller.
  Returns `true` immediately; it never promises simulation success. If the
  current settings are already valid/ready and identical (or already loading
  for that key), it returns `true` without a request, broadcast, reset or
  invalidating a valid nominal check/save.
- `setProbe("in" | "out")`: updates only the actual probe/state and broadcasts;
  invalid values return `false`; it never fills reading/check/save.
- `open(key)`: accepts lowercase module keys only; mounts/opens/focuses and
  returns `true`, or `false` for invalid/unavailable keys.
- `close()`: returns `true` when closed, `false` if already closed/disposed.

All methods return `false` after dispose. The contextual **Open Guide** action
(`data-s1="open-guide"`) is rendered only for `inconclusive` and
`possible_input`, only when `window.ScopeCoach.mount` exists, always as the
secondary outline action after the primary `Try 1 kHz` (inconclusive) or
`Measure again` (possible_input). It opens Guide without changing the reading,
settings, verdict or valid Save state.

### Save and stale guards

- Only explicit `Save reading` posts `labs/{id}/measure` with the nominal VPP
  index found by `metric === "vpp"` (`{idx, value}`), guarded against double
  clicks while saving/saved. Checks, previews, bridge calls, tab switches,
  drawer open/close and probe changes never write server state.
- Preview/check/save sequence counters plus current-input/result checks discard
  late responses after settings changes, reading edits, reset, teardown and
  logout.
- Real persistence was verified on a fresh isolated SQLite database: zero
  measurements before Save, one request and one persisted measurement (idx 0,
  value 1.69) after Save; double click produced one request.

## 4. Drawer UX, motion and accessibility

- The Practice tools entry is a subtle 44 px control at the right end of the
  frequency-preset row inside the pale control strip (drawer icon + label +
  rotating chevron). Keeping it in that row avoided adding a new row that
  would push the primary Check button below 768 px at 1366×768; closed layout
  and S1 feedback heights are unchanged.
- Opening expands an in-flow full-width drawer directly under the control
  strip (`:has()` squares the controls' bottom corners while open), so it reads
  like a physical instrument drawer. No overlay, fixed position, shadow,
  gradient or second app shell. On mobile the original R/f/reading/Check
  controls stay reachable below/beside it.
- Motion: `grid-template-rows 0fr -> 1fr` 240 ms, content opacity 180 ms /
  translateY 220 ms, chevron rotate 220 ms, cubic-bezier(.2,.72,.22,1).
  `prefers-reduced-motion: reduce` sets all transitions/animations to 0 s and
  JS hides the drawer immediately on close. Hidden documents also skip the
  close timer.
- Opening records scroll position and opener; focus moves to the active tab
  with `preventScroll`. Closing via Escape, Close button, disclosure toggle or
  bridge restores focus to the opener (or the disclosure fallback) and restores
  scroll. Never auto-opens; never auto-speaks.
- Keyboard: roving `tabindex` (one tab stop), ArrowLeft/Right/Up/Down wrap and
  activate available tabs, Home/End, Enter/Space, Tab into the active panel,
  Shift+Tab to Close, Escape closes. All visible controls are ≥44 px tall.
- Tabs/panels use `aria-selected`, `aria-controls`, `aria-labelledby`,
  `hidden`; status is `role="status" aria-live="polite"`.

## 5. Tests, commands and exact metrics

Environment: `. .\tmp\env.ps1` at the worktree root (PowerShell; when capturing
node output keep `$ErrorActionPreference='Continue'` so native stderr does not
abort the pipeline).

```powershell
. .\tmp\env.ps1
& $node --check lab/static/rc_workspace.js
& $py manage.py check
& $node tools/test_s1_workspace.js
& $node tools/test_s2_studio.js
```

`tools/test_s2_studio.js` starts its own fresh isolated `SCOPE_HOME` under
`tmp/s2-studio/<run-id>/scope-home`, runs real `manage.py migrate --noinput`
and `manage.py demo` (real ngspice, 17 seeded records), starts
`manage.py runserver 127.0.0.1:<free port near 8921> --noreload`, drives local
Chrome via Playwright with external requests blocked, and kills only its own
server. It writes `tmp/shots/s2-studio-evidence.json` and screenshots in
`tmp/shots/s2-studio-*.png`.

Test layers are explicit:

- **Real Django + ngspice + Chrome + four test spies** (spies/CSS injected only
  through Playwright request interception in `tools/test_s2_studio.js`):
  - real journey: login → featured RC → 100 Hz / 2.00 Vpp (`inconclusive`) →
    Open Guide secondary check → Try 1 kHz → 2.00 Vpp (`possible_input`) →
    1.69 Vpp (`consistent`) → panel/same-setting/probe checks → Save once →
    real persistence → classic Report tab (`1 / 5 measurements`) → return home.
  - bridge/state contract: invalid inputs (24 cases), boundaries 220/50,
    4700/5000, 1370/1450, atomic controls, single preview per change, same
    settings no-op, probe sync, reading-edit preview fallback, selected
    history, reset/resetId, consecutive revision increments.
  - race/delayed responses through network-delayed real responses: stale
    preview after newer 4700 request, stale check after bridge setCircuit,
    stale preview after Reset, stale save reply after circuit change (4 stale
    replies ignored; synthetic save response so the real DB is untouched).
  - permission loss: preview 403 → `status:"error"`, `snapshot:null`, retry
    works; check 403 → retry works; save 403 → no false save and no server
    write, retry persists once.
  - logout teardown while a request is held: modules mounted destroy once,
    DOM/data-s2 cleared, late reply ignored, no page errors.
- **No-spies path** (real Django + Chrome, optional module URLs 404 as expected
  on this isolated branch): only optional module assets 404; no page errors;
  S1 flow still works; tabs `aria-disabled`; drawer shows the unavailable note;
  contextual Open Guide is hidden. If modules exist (merged run) the branch
  detects it instead of requiring absence.
- **Explicit mocked API harness** (real Chrome, real host code, spies; clearly
  labelled in `tools/test_s2_studio.js`): 55 checks → history capped at 50
  plain frozen copies (ids 55..6, newest first, each check once), UI 8 rows +
  "+ 42 earlier checks kept in this session.", Save double-click guard (one
  measure request), save failure/retry same id, reading-edit preview fallback,
  dispose/bridge false; multiple simultaneous mounts (2 workspaces, unique DOM
  ids, isolated state/bridge/handles, independent destroy, no cross-broadcast);
  module mount/update exceptions; partial missing modules (Guide+Compare only);
  Exam mode / exam policy / submitted / non-RC / archived refusal with zero
  Practice tools, zero module mounts and zero API calls.

Final local results (`tmp/shots/s2-studio-evidence.json`, run
`2026-12-21T19-32-53-440Z`, ~74 s):

- `tools/test_s1_workspace.js`: **20 checks, 20 passed, 0 failed**
  (`tmp/shots/s1-02-evidence.json`). Feedback heights remain 350 / 350 / 218 /
  198 / 198 px at 360 / 390 / 768 / 1366 / 1920 across neutral, inconclusive,
  consistent, saved and invalid states; 1366×768 Check bottom = 740.6 px
  (≤768); all widths and 683 px zoom have no overflow.
- `tools/test_s2_studio.js`: **12 checks, 12 passed, 0 failed**.
  - Real journey: 6 preview/check POSTs, 1 measure POST, history id 1 and 3,
    saved value 1.69, server history length 1, `values["0"].status = "inside"`,
    instrument hooks workspace=1 / instruments=1 / scope=1, modules mounted on
    load = `{}`.
  - Bridge contract: 11 previews, 2 checks, 35 broadcasts on Guide (revisions
    consecutive), final revision 37, final resetId 2.
  - Race: 4 delayed gates, 4 stale replies ignored, 1 measure attempt.
  - Permission loss: persisted history 1 before denied Save, 2 after retry.
  - History cap: 55 checks, 50 stored, first id 56, oldest kept id 6, 175
    Guide broadcasts.
  - Multi-mount: coach mounted twice (2 workspaces), compare 1, `uniqueIds:
    true`, isolated destroy true.
  - Exceptions: mount fail → `Predict could not be opened.`; update fail →
    `Compare stopped unexpectedly.`, compare destroyed once, coach still
    updated; partial tabs Predict/Recap disabled, Guide/Compare mounted.
  - Exam denial: 5 variants refused, 0 tools, 0 API calls; eligible mount
    works.
  - Layout: doc scrollWidth 360/360, 390/390, 768/768, 1366/1366, 1920/1920
    (closed and open) and 683/683 at 200% zoom; 0 overflowing elements; all
    interactive targets ≥44 px; drawer is `position: static`; zero overlap
    with `.s1w-reading`/`.s1w-num`; focused input at point not covered; long
    220-char unbroken module text wraps inside the drawer; 1366 hierarchy h1
    38 px > title 18 px > tabs 14 px; device area 595,834 px² > drawer area
    369,052 px².
  - Motion: drawer `grid-template-rows 0.24s`, content `opacity 0.18s,
    transform 0.22s`, chevron `0.22s`, 18 transition events observed, 0 active
    animations after 320 ms. Reduced motion: transition/animation duration `0s`,
    0 animations, 0 motion events, close hides synchronously.
  - Contrast (all ≥4.5): toggle/pale 9.95, toggle-open/drawer 14.53,
    title/drawer 14.53, tab/drawer 7.23, tab-selected/panel 15.34,
    tab-disabled/drawer 4.91, status/drawer 8.74, close/drawer 13.72,
    spy-summary/drawer 8.74, spy-live/drawer 5.46, spy-button/paper 14.88.

## 6. Before/after gallery (real Chrome, `tmp/shots/`)

Full-page captures at every required width; "before" is the uncluttered closed
workspace, "after" is the same state with Practice tools open (Guide spy
mounted, local note preserved).

| Width | Before (closed) | After (drawer open) | Review |
| --- | --- | --- | --- |
| 360×800 | `tmp/shots/s2-studio-before-360.png` | `tmp/shots/s2-studio-after-360.png` | Drawer attached under controls, tabs fit, no overflow |
| 390×844 | `tmp/shots/s2-studio-before-390.png` | `tmp/shots/s2-studio-after-390.png` | Mobile controls and reading row reachable, spy buttons wrap cleanly |
| 768×1024 | `tmp/shots/s2-studio-before-768.png` | `tmp/shots/s2-studio-after-768.png` | Two-column instrument remains dominant; drawer full width |
| 1366×768 | `tmp/shots/s2-studio-before-1366.png` | `tmp/shots/s2-studio-after-1366.png` | Quiet first view; closed Check visible; drawer does not cover inputs |
| 1920×1080 | `tmp/shots/s2-studio-before-1920.png` | `tmp/shots/s2-studio-after-1920.png` | Aligned to 1220 px page grid, calm surfaces |

Additional state captures:

- `tmp/shots/s2-studio-possible-input-1366.png` — possible_input feedback with
  primary Measure again + secondary Open Guide, selected history row.
- `tmp/shots/s2-studio-saved-1366.png` — consistent/saved state.
- `tmp/shots/s2-studio-transition-mid-1366.png` — frame during drawer opening.
- `tmp/shots/s2-studio-after-zoom-200.png` — 683 CSS px / 200% zoom equivalent.
- `tmp/shots/s2-studio-reduced-motion-open-1366.png` — reduced-motion open state.

### Visual review notes and refinements

- **Refinement 1 — entry placement:** a separate Practice tools row under the
  device added 44 px and would push Check below 768 px at 1366×768. Moving the
  disclosure into the preset row keeps the closed layout unchanged (Check
  bottom 740.6 px) and keeps the drawer physically attached to the control
  strip.
- **Refinement 2 — mobile tabs:** at 360–390 px four auto-width tabs with 14 px
  horizontal padding came close to the 300 px inner width. Added a ≤760 px rule
  giving tabs equal flex width and tighter padding; 360/390/683 zoom now have
  zero overflow and 44 px tab height.
- **Refinement 3 — gallery evidence:** viewport-only captures auto-scrolled to
  the drawer control cropped out the instrument and hid hierarchy. Switched the
  gallery loop to full-page before/after captures so instrument dominance,
  controls, drawer, check row and history are all reviewable.
- **Observed non-defects:** projection/surface stays flat (no gradient, shadow
  or glow); disabled tab text is 4.91:1; focus ring on the reading input is
  visible above the open drawer because the drawer is in flow. Real module
  interiors are owned by 02–05 and are not visually signed off here; only
  host chrome + test spy styling were reviewed.

## 7. Remaining failures, cross-boundary notes and integration checklist

- No failures in `tools/test_s1_workspace.js` (20/20) or
  `tools/test_s2_studio.js` (12/12).
- `tools/s1_acceptance.js --integrated` (owned by 06) was not re-run in full on
  this isolated worktree. Its `integrated.final_network_audit` rejects any
  `/static` response ≥400 and any console error, so before merge the four
  optional S2 module URLs (`/static/rc_{coach,challenge,compare,recap}.{js,css}`)
  legitimately 404 here. Run it on the merged tree or whitelist absent optional
  module assets pre-merge. This is a cross-boundary note for 06, not a product
  failure hidden by this branch.
- `tools/test_s1_workspace.js` needs the local test-only `tmp/preview.html` rig
  (fixture + test instrument double). It is absent from base `ef65230`; a local
  untracked copy was used for verification and is not committed. The old rig's
  instrument double lacks a root hook; `ensureInstrumentHook()` keeps its
  selectors passing while real instruments own the hook.
- Legacy global `app.js` `#busy` overlay appears after 250 ms of pending
  requests and intercepts pointer events; the intentionally delayed-request
  race tests dispatch real DOM `.click()` while the overlay is up. `app.js` is
  outside this branch's owned files.
- Real modules 02–05 must keep the published contract: exactly one
  `window.Scope{Coach,Challenge,Compare,Recap}.mount(root, bridge)`, root child
  `data-s2="<key>"`, CSS scoped under that selector with `s2-<key>-` classes,
  no DOM access outside their root / storage / fetch, hidden behavior on
  `state.active !== own key`, no bridge calls from `update`, and idempotent
  `destroy()`. After merge, run `test_s2_studio.js` with the real module files
  (the spy path still tests the host; the no-spies path then exercises real
  modules) and inspect real module interiors at 360/390/768/1366/1920 and zoom.
- No push, merge, package install, download, cloud API or external network was
  used. `TASK.md` and `tmp/` remain uncommitted.

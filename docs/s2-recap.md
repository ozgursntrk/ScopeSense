# Sprint 2 — 05 Recap (Practice recap and classroom takeaway)

Owner: `codex/s2-05-recap` · base `ef65230` · port `8925`.
Owned files: `lab/static/rc_recap.js`, `lab/static/rc_recap.css`,
`tools/test_s2_recap.js`, this note. No other tracked files are changed.

`window.ScopeRecap` is one classic non-module script with exactly one export:

```js
window.ScopeRecap = { mount(root, bridge) };
```

`mount` is synchronous and replaces the contents of the host-supplied dedicated
root with one child `div.s2-recap[data-s2="recap"]`. It returns
`{ update(state), destroy() }`. `update` never calls `bridge`; `bridge` is only
called from explicit user clicks. `destroy` is idempotent.

## What the learner sees

A single calm editorial page on the shared warm-paper / graphite-ink palette
with the orange mark only as the small kicker tick. No gradients, shadows,
emoji, tiles, scores, grades, or fake telemetry.

- **Empty state** — one invitation: “Make one reading check in Practice; this
  recap grows only from your real checks in this session.” plus one
  `Return to the circuit` action that calls `bridge.close()` when available
  (hidden without a bridge). Presenter/export actions are hidden and cannot be
  triggered programmatically. A hairline current-state strip shows R1, f, probe
  and the live simulated preview, explicitly labelled “live, not a recorded
  trial”.
- **First check** — a concise observation generated from the single real
  history entry (settings, learner reading, simulated verdict, record status,
  optional simulation suggestion). No timeline or comparison pair yet; note,
  presenter and export are available.
- **Multiple checks** — an editorial before/after pair (oldest Attempt 1 vs
  latest Attempt N), a factual “what changed” paragraph, a sequence
  observation callout, a small legend + rail + chronological list of trials
  with R, f, learner reading, simulated verdict, and saved/temporary status,
  then Compare, the memory note, and export/presenter.
- **Simulation vs learner input** — every reading is labelled “Your reading”
  (learner input) and every verdict is labelled “Simulated comparison” (the
  bands reported for that check). The live preview strip is the only place
  `state.snapshot` is displayed; it never feeds the story, timeline,
  comparison, presenter or export, and a stale snapshot (r/f mismatch) is not
  shown as a number.
- Copy makes no mastery, identity, or physical-mistake claims; words such as
  “wrong”, “mistake”, “mastery”, “you understand” are not used. The recap
  states only what the recorded sequence shows.

### History normalization (pure, newest-first authoritative)

State is read-only and copied; nothing is mutated.

- Array order is authoritative newest-first; entries are never sorted by id.
  Chronological attempts are the reversed order, numbered `Attempt 1` (oldest)
  to `Attempt N` (newest/index 0). No timestamps are manufactured or shown.
- Required per entry: finite `id`, finite `r` in 220–4700, finite `f` in
  50–5000, finite `reading` in 0–100, `verdict` in `inconclusive |
  possible_input | consistent | mismatch`. `nominal`, `saved` default to
  `false`; missing/invalid `suggested` becomes `null`; missing optional fields
  on an otherwise valid (partial) entry are accepted with those safe defaults.
- Duplicate ids collapse to the first (newest) copy; a later duplicate with
  `saved: true` only merges the saved flag onto that same id. Repeated content
  with distinct ids stays as separate trials.
- Missing/malformed entries are ignored and counted in a quiet
  “N incomplete history entries were ignored.” line. If nothing usable
  remains, the empty state is shown with that line. Non-array history is empty.
- A `saved` status change for the same id updates the existing attempt in
  place; a selection keyed by that id stays selected and comparison/export
  reflect the new status. Changed R/f/reading/verdict for the same id replaces
  the attempt's values everywhere (nothing stale is retained).
- If a selected id disappears, that selector resets to the placeholder without
  losing the other side. `resetId` change clears selections, note, replay
  status, closes dialogs and the print window; a new session restarts at
  Attempt 1.

### Sequence observations (honest, sequence-only)

The observation is a deterministic function of the chronological entries:

- **Supported progression** — only with an earlier→later pair:
  `possible_input → consistent` (preferred when present), else
  `inconclusive → any informative verdict` (`consistent`, `possible_input`,
  `mismatch`). The callout names the actual attempts/settings and says it
  describes the recorded sequence only.
- **Regressions** — an earlier `consistent` followed later by any non-consistent
  verdict is an agreement regression (“steps back from agreement”); if there
  is no earlier agreement, an informative verdict followed later by
  `inconclusive` is an ambiguity regression (“returns to ambiguity”) with the
  same caveat. A regression that occurs after an earlier supported progression
  is disclosed in the progression detail (latest or later check named), so the
  page never ends on a progression claim that the latest check contradicts.
- **No verdict change** — every check has the same verdict: “No verdict change
  across N checks … no progression is supported.”
- **No tracked pattern** — verdicts changed without matching either tracked
  progression (for example `mismatch → consistent`); the before/after story
  reports the factual change and the callout says no tracked progression
  pattern is present.

## Compare, replay and memory note

- Two native `<select>` controls (Attempt A / Attempt B) list every valid
  attempt chronologically with settings, reading, verdict and record status.
  Placeholders explain when zero, one or the same attempt is chosen.
- Comparison table rows: order in session, settings (R1 and f), learner
  reading, simulated comparison, record status, suggested next frequency;
  each row shows A, B and `Change (B - A)` computed from recorded values only.
- Replay buttons call `bridge.setCircuit({r, f})` once per explicit click with
  exactly the chosen attempt's recorded numbers, only when finite and in
  range. The label states “Replay changes only R1 and f in Practice. It does
  not enter a reading, run a check, or save anything.” `setProbe`, `open` and
  `close` are never called by replay. The status line distinguishes requested
  (`Asked Practice to set … Waiting for Practice to report those settings`),
  applied (current `state.r/f` match and status ready: `Practice reports …`),
  and refused/false/throw (`Practice did not accept those settings right now.
  Nothing changed.`). It never claims simulation success or a ready preview.
  Replay is disabled while status is `invalid`/`error`; without
  `bridge.setCircuit` the replay region is hidden.
- “What I learned” is a 280-character textarea kept only in module memory
  (not storage, cookies, or the lab log). It survives state broadcasts, tab
  switches while mounted, and presenter/export previews; it is cleared on
  `resetId` change or `destroy`. Direct edits while the module is hidden are
  ignored and reverted.

## Presenter mode (30 seconds)

`Presenter mode` opens an in-root modal dialog (`role="dialog"`,
`aria-modal="true"`) with a short factual walk-through: 5 steps for two or
more checks (at a glance, oldest attempt, supported progression / honest
no-progression or regression observation, latest attempt with before/after
changes, status + memory note), or 3 steps for a single check. Every sentence
is generated from the current model; the note is rendered literally via
`textContent`. Back/Next buttons, ArrowLeft/ArrowRight, Escape, `Close (Esc)`,
and Finish on the last step work; Back is disabled on step 1. Opening moves
focus to the dialog, background siblings become `inert`, Tab/Shift+Tab are
trapped inside, and closing (including Escape and Finish) returns focus to the
`Presenter mode` button. The step indicator has `Step X of Y` and pips.
Motion is one 160 ms step rise; it is skipped for reduced motion, hidden
documents, and inactive modules.

## Local offline export

`Export sheet` opens an in-root modal dialog with scope radios and an A4-style
in-app preview:

- Scope: `All checks (N)`, `Selected pair (Attempt X and Attempt Y)` (disabled
  with a clear label until two distinct attempts are chosen; default when a
  pair is chosen), or `Latest check only (Attempt X of N)`. The learner's note
  is included whenever non-empty.
- The evidence sheet always carries the explicit banner
  `Practice · local session evidence` and the sentence that temporary checks
  are not saved to the lab log, saved entries were added by the learner, and
  the sheet is not a grade or official record. Each row keeps “Your reading
  (you)” and “Simulated comparison” separate and gives the full record status
  (`Nominal · saved to the lab log`, `Nominal · not saved to the lab log`,
  `Temporary · not saved to the lab log`). Entry ids, account names, emails,
  timestamps and URLs are never included.
- **Print view** (`Open print view`) opens a self-contained blank window built
  with DOM APIs and writes the sheet plus embedded standalone CSS
  (`@page { size: A4; margin: 14mm; }`). No scripts, links, images, fonts or
  resources exist in that document; `performance` reports zero resource
  entries. Screen media shows a small toolbar (`Print / Save as PDF`, `Close`);
  print media hides it and removes screen padding/border/gray background.
  `thead` repeats via `display: table-header-group`; `tr`/`thead` avoid
  mid-row breaks (`break-inside: avoid`) and long words wrap. If `window.open`
  is blocked, an embedded offscreen same-document iframe with the same sheet
  is prepared and its print dialog is invoked instead. The dialog status
  explains which path ran.
- **Download HTML file** is an explicit click only: it creates a Blob URL and
  a hidden anchor with `download="scopesense-rc-practice-recap.html"`, clicks
  it, removes the anchor and revokes the URL shortly after. Opening the dialog
  creates no download and no blob URL. The file is a complete standalone
  document with inline CSS (no `<script>`, `<img>`, `<svg>`, `<link>`,
  `<iframe>`, forms, `http(s)://`, `url()` or `@import`), safe to open offline
  and print as A4. Markup/embedded-content attempts in the note (for example
  `<img onerror>`, `<script>`, `</style><svg onload>`, `<b>`) are inserted as
  text nodes and serialized escaped (`&lt;…`), never executed or parsed.
- Export dialog Escape/Close returns focus to `Export sheet`; background
  regions are inert while open; Tab/Shift+Tab stay inside. A state broadcast
  while the dialog is open refreshes the preview without overwriting an
  action status such as “Print view opened…”. Reset/empty/destroy closes the
  dialog and any print window opened by Recap.

## Lifecycle and safety

- `update(state)` normalizes a copy; it never calls `bridge`, fetches,
  touches storage/cookies, or queries DOM outside the component root. It
  keeps persistent controls (buttons, selects, textarea, dialog host) and
  only rebuilds what changed, so focus on selects/note survives broadcasts and
  repeated identical states make no bridge calls.
- `state.active !== "recap"` closes any dialog, removes the document keydown
  listener, sets `data-s2-active="false"` (CSS disables animations and
  transitions), blurs/syncs the note field, and all input/replay/export
  handlers become no-ops. Switching back keeps the in-memory note and
  selections.
- The only global listener ever added is one `document` `keydown` while a
  dialog is open; it is removed on close, reset, hidden state and destroy.
  No `window` listener, timer loop, RAF loop, speech or autoplay exists.
- `destroy()` closes dialogs/print windows, clears the revoke timer, removes
  the keydown listener and its own root child; subsequent `update`/`destroy`
  calls are safe no-ops. Remounting starts with clean memory.

## Stable hooks for QA / host integration

| Hook | Meaning |
| --- | --- |
| `[data-s2="recap"]` | module root child (`data-s2-active`, `data-state`, `data-count`, `data-dropped`) |
| `[data-s2-recap="empty"|"return"]` | empty state and bridge.close invitation |
| `[data-s2-recap="story"|"change"|"progress"]` | before/after story, change paragraph, observation callout (`data-progression`, `data-supported`, `data-regression`) |
| `[data-s2-recap="timeline-section"|"rail"|"timeline-row"]` | timeline; each row has `data-id`, `data-seq`, `data-verdict`, `data-record`, `data-selected-a/b` |
| `[data-s2-recap="select-a"|"select-b"|"compare-table"|"compare-body"]` | pair selection and comparison |
| `[data-s2-recap="replay-a"|"replay-b"|"replay-status"]` | explicit bridge replay and its status (`data-state`) |
| `[data-s2-recap="note"|"note-count"]` | memory-only note and 280 counter |
| `[data-s2-recap="presenter-open"|"export-open"]` | actions |
| `[data-s2-recap="presenter-dialog"|"export-dialog"]` | open modal overlays |
| `[data-s2-recap="presenter-prev"|"presenter-next"|"presenter-body"]` | presenter controls |
| `[data-s2-recap="export-print"|"export-download"|"export-preview"|"export-status"]` | export controls |
| `[data-s2-recap="sheet"]` | evidence sheet inside preview/print/download |
| `[data-s2-recap="dialog-close"]`, `.s2-recap-print-frame` | close button and popup-blocked fallback frame |

All CSS selectors are scoped under `.s2-recap` and all classes use the
`s2-recap-` prefix (tested by walking the parsed stylesheet: 100+ rules, zero
unscoped selectors, zero `url()`/`@import`, prefixed keyframes). All ids are
per-instance (`s2r-N-…`). No inline scripts or unsafe HTML sinks exist.

## Host integration notes (01 dependency absent in base `ef65230`)

Base `ef65230` has no S2 host files (`lab/templates/index.html`,
`lab/static/rc_workspace.js` are still S1), so no real merged Practice tools
tab exists in this worktree. The module was verified against an isolated
loopback harness (test-only, inside `tools/test_s2_recap.js`) that implements
the exact S2 state object, bridge spy contract and broadcast timing. On merge,
01 should:

1. Load `/static/rc_recap.css` with the other S2 styles and
   `/static/rc_recap.js` after `rc_instruments.js` and before
   `rc_workspace.js`.
2. Pass a dedicated empty panel root and a bridge implementing
   `setCircuit({r,f})` (finite in-range validation, atomic controls update,
   stale verdict invalidation, one real preview request, no extra request when
   identical and ready; synchronous boolean) plus `close()`.
3. Call `mount` on first Recap tab visit, immediately `update(state)`, and
   broadcast every meaningful change including saved status updates (`saved`
   on the same id), resets (`resetId` increment, history emptied), tab
   switches (`active`), loading/invalid/error states, and `snapshot: null`
   while stale. History is newest-first, max 50.
4. Hide the panel for inactive modules (the module itself only closes dialogs,
   removes its dialog listener, disables motion and ignores input when
   `active !== "recap"`). Call `destroy` on exit/logout/account change.

Standalone verification: the isolated Django dev server on port 8925 serves
`/static/rc_recap.js` and `/static/rc_recap.css` with HTTP 200, correct
`text/javascript; charset="utf-8"` / `text/css; charset="utf-8"` types and
byte-identical SHA-256 to the worktree files; `/` returns 200. That proves
asset serving only — end-to-end merged workspace verification remains with 01
integration. No production stubs or unowned edits were added.

## Verification (real Chrome, isolated host)

Commands from the worktree root (PowerShell):

```powershell
. .\tmp\env.ps1
& $node --check lab/static/rc_recap.js
& $node tools/test_s2_recap.js      # writes tmp/s2-recap-report.json, tmp/shots, tmp/exports
& .\tmp\check.ps1
git diff --check ef65230..HEAD
```

Playwright uses the installed Chrome (`CHROME_PATH`, headless) against a
loopback-only static server on an ephemeral `127.0.0.1` port serving the real
`lab/static/rc_recap.{js,css}` plus the test-only harness. All non-loopback
requests are aborted and asserted to be zero. `localStorage`/
`sessionStorage.setItem`, `fetch`, `XMLHttpRequest`, `window.open` and Blob URL
use are instrumented. PDFs are inspected locally with `pypdf` (page count and
per-page text); no network or package installation is used.

Latest run: **241 checks, 241 passed, 0 failed**; zero console/page errors;
zero blocked external requests. Chrome/Node versions and exact metrics are in
`tmp/RESULT.md` and `tmp/s2-recap-report.json`.

### Scenarios covered

- Mount/export contract, empty state (with and without bridge), first check,
  temporary/nominal/saved wording, no forbidden claims.
- Four-attempt before/after + timeline; ambiguous→informative;
  possible-input→consistent; progression followed by regression or return to
  ambiguity; latest agreement regression; informative→ambiguous regression;
  no verdict change; untracked change; unchanged follow-up.
- Newest-first order with non-monotonic ids; duplicate ids (first values,
  merged saved); repeated identical content with distinct ids; malformed/null/
  out-of-range entries; all-invalid history; non-array history; partial entries
  with omitted optional fields; saved update for same id; changed R/f/reading/
  verdict for same id; 50 entries.
- Compare selection (0/1/same/2), snapshot isolation (new 9.99 Vpp snapshot
  never appears in story/compare/timeline/export), stale snapshot suppression,
  selection persistence across saved updates and changed entries.
- Replay: zero bridge calls from mount/update/select/note; exact `{r,f}` call on
  click; never `setProbe/open/close`; requested→applied transition; refused
  false; throwing bridge; invalid-state disabled; missing bridge hidden.
- Memory note literal hostile text, counter, 280 cap, survives broadcasts and
  tab switches, cleared on reset/destroy, hidden edits ignored, no storage or
  cookies.
- Export: default selected pair vs all vs latest, disabled selected without
  pair, preview modal/inert/trap/Escape/focus return, status preservation,
  50-row preview, popup print view content/zero resources/print-vs-screen CSS,
  A4 PDF short = 1 page, 50 checks = 3 pages with every row intact on one page
  and repeated table header on every page, popup-blocked iframe fallback,
  explicit HTML download (no download on dialog open), downloaded HTML offline
  content/escaping/no identifiers/no remote URLs, downloaded HTML also prints
  one A4 page for the short example.
- Presenter: 5 steps (multi), 3 steps (single), 5 steps (50), actual counts/
  attempts/regressions/note text, Back/Next/Arrow keys/Escape/Close/Finish,
  focus return, Tab trap, inert background, hostile note literal, motion step
  only when allowed.
- Lifecycle: hidden tab closes dialog/removes listener/disables animation/
  ignores input; repeated identical states preserve focus/values/no bridge
  calls; reset closes export/print popup and clears memory; destroy twice
  removes root/listeners, closes popup, ignores late update; remount is clean.
- Reduced motion context: computed animation `none` / duration `0s` for story,
  buttons and presenter step while navigation still works.
- Responsive 360×800, 390×844, 768×1024, 1366×768, 1920×1080 with long
  unbroken 245-char note and with 50 trials: zero document/root horizontal
  overflow, all visible button/select/textarea targets ≥44 px, radio labels
  44 px; export and presenter dialogs at 360 fit; 200% zoom equivalent
  (683×384 CSS px at DPR 2) has no overflow and keeps 44 px targets.
- Contrast ratios (WCAG): ink/paper 15.75, muted/paper 5.92, ink/white 17.04,
  placeholder/white 5.11, white/dark button 16.10, warn/paper 7.22,
  error/paper 7.49, consistent marker/paper 6.35, muted/pale preview 5.25,
  ink/pale preview 13.98.

### Refinements made after inspecting real output

1. Presenter header at 360 px wrapped the kicker and `Close (Esc)` awkwardly;
   shortened the kicker to `Presenter · 30 seconds` and kept the close button
   nowrap/flex-fixed (plus tighter phone padding). Mobile export preview was
   shortened to 38vh so action buttons stay reachable sooner.
2. Self-review found a missing regression case: an informative check followed
   by `Fits both bands` (and a progression later returning to ambiguity) was
   only shown in the before/after/ timeline, not disclosed in the sequence
   observation. Added ambiguity-regression pairs and tests; progression detail
   now names the later return to ambiguity.
3. Long hostile note containing `</style><svg onload>` was added to the
   escaping audit; contrast of the note placeholder was raised from 3.96:1
   (`#7d8086`) to 5.11:1 (`#6b6e74`).
4. Added modal `inert` on background recap regions, preservation of export
   action status across broadcasts, and verified the popup-blocked embedded
   print fallback.
5. CSS scoping was audited on the parsed stylesheet after a mechanical prefix
   pass; comment-preceded selectors were corrected so every rule applies only
   under `.s2-recap` and nothing leaks globally.

### Evidence

- `tmp/s2-recap-report.json` — 241 check records, metrics, paths.
- `tmp/shots/` — 23 real Chrome screenshots: empty, first check, multi attempt
  at 1366, compare at 1366, export preview at 1366, print view screen/short/
  long, downloaded HTML screen, presenter steps 1/5 at 1366, reduced-motion
  presenter, responsive 360/390/768/1366/1920, mobile timeline close-up at 360,
  export 360, presenter 360, fifty entries 360/1366, 200% zoom.
- `tmp/exports/` — `recap-short.pdf` (1 page), `recap-long.pdf` (3 pages),
  `recap-download.html`, `recap-download.pdf` (1 page).
- Screenshots and PDFs are local verification artifacts under `tmp/` and are
  not committed.

### Known limits / remaining failures

- No failures in the owned suite. Untested in this worktree: the real merged
  01 Practice tools disclosure/tabs/instrument and real S2 workspace state
  controller, because those host files are not in base `ef65230`; the isolated
  harness mirrors the published contract. Re-run the suite plus a host
  integration pass after merge.
- PNG export was not implemented (optional in the task); print-to-PDF and
  explicit self-contained HTML export are implemented and verified.
- Browser print dialogs add their own headers/footers unless the learner turns
  them off; the export documents themselves contain no identifiers or dates.
- Print-view popup is a user-initiated about:blank window; some browsers may
  block it, in which case the embedded iframe fallback is used.

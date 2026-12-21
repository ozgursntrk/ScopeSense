# ScopeSense Sprint 2 · 04-compare

`04-compare` adds the **Compare** practice tool: pin one simulated RC preview as A, change the real workspace for B, and inspect both actual sample arrays on one honest plot. It owns only:

- `lab/static/rc_compare.js` — classic script, exports exactly `window.ScopeCompare = { mount(root, bridge) }`
- `lab/static/rc_compare.css` — all rules scoped under `[data-s2="compare"]`, all classes prefixed `s2-compare-`
- `tools/test_s2_compare.js` — static checks + isolated test-only host + real Chrome tests
- `docs/s2-compare.md` — this document

No host files, server state, storage, package files or production tests were changed.

## Integration contract

The module follows `tmp/S2.md`:

- `mount(root, bridge)` is synchronous, appends one root child `<section class="s2-compare" data-s2="compare">` into the attached `root`, starts hidden, and returns `{ update(state), destroy() }`.
- `update(state)` accepts the read-only plain state `{active, revision, resetId, status, r, f, probe, snapshot, history, busy}`. It never mutates state, never calls the bridge, and never fetches.
- The module is visible and interactive only when `state.active === "compare"`. Hidden modules set `hidden` + `inert`, disconnect their `ResizeObserver`, cancel any running reveal animation and ignore all input handlers. On reveal the same DOM instance is reused (no remount) and the latest state is rendered.
- `destroy()` is idempotent: disconnects the observer, cancels animations and pending export URL revocation, clears references and removes the section. No `window`/`document` listeners are ever added; focus tracking uses `focusin`/`focusout` on the module root only.
- `bridge` usage is limited to explicit user clicks on suggestions or **Restore A settings**:
  - `bridge.setCircuit({ r, f })` is called with numeric values already validated against 220–4700 Ω and 50–5000 Hz. A `true` return shows “Requested … Waiting for the matching preview…”; the UI waits for the matching ready state before claiming B results. A `false` return or thrown error shows a visible refusal message.
  - If `bridge.setCircuit` is missing, all bridge-driven suggestions and Restore A are hidden; the workspace controls and Pin A still work.
  - `setProbe`, `open`, `close` are not needed by this module and are not called.
- Reset increases `resetId` and restores nominal settings. **Pinned A is intentionally kept** as the student's local reference (only **Clear pin** or **Replace pin** removes/replaces it), while B follows the workspace through pending → ready. This lets a student compare a changed experiment back against the nominal reset without losing A.

The module reads no DOM outside its root (`section.querySelector` only), uses no storage, no network APIs, no timers except the one-shot `URL.revokeObjectURL` cleanup after a user-exported PNG, and no idle animation frames/intervals.

## Student behaviour

### Pin A, change B, overlay

- **Pin this trace as A** deep-copies the current ready preview snapshot (JSON-safe clone of all fields and both arrays) and parses fresh typed arrays from that copy. Later mutations of the workspace snapshot cannot change A (tested).
- With A pinned the button becomes **Replace pin with current trace**; **Clear pin** clears A, cursor and derived output and returns focus to the Pin button.
- **Change the real workspace for B** offers at most four explicit one-control suggestions computed from the current workspace settings:
  - `Try suggested <f>` when the current snapshot carries `suggested_hz` (changes frequency only)
  - `Double R1 → …`, `Halve R1 → …` (change R1 only)
  - `Double frequency → …`, `Halve frequency → …` (change frequency only)
  - **Restore A settings** calls `bridge.setCircuit({ r: A.r, f: A.f })` and is disabled when B already matches A.
  - All suggestion buttons carry full `aria-label`s stating the resulting settings and “changes R1/frequency only”; values are validated before calling the bridge.
- The overlay draws **actual arrays only**: `drive` = simulated IN, `wave` = simulated OUT, straight segments between consecutive samples, no smoothing, no inferred noise, no synthetic extension. Path vertices are validated against independent projection math in the test suite.
- **Common voltage bounds** are symmetric ±`niceCeil(1.08 × max|V|)` across A and B outputs (and IN traces only while the input reference is on). Both traces use the same bound and the same grid; the bound is exposed as `data-y-max`/`data-y-min` and tested against an independent calculation.
- **Real time** is the default: x is seconds, formatted in `s`/`ms`/`µs` with explicit axis title (`Time (ms)` etc.). Each trace stops at its own last sample; the domain is the union of both sampled ranges. Nothing is padded or cropped silently. Coverage text reports both spans, sample counts and any shared-overlap restriction.
- **Normalized cycles** is an explicit toggle: x = `t × f` using each snapshot's own `frequency_hz`. The mode note and coverage text state clearly that it is **not shared absolute time**, each trace keeps its own period and phase, and nothing is shifted to align peaks. The caption is shortened only if measured text would collide, and never changes the mode label semantics.
- **Input reference** toggle adds A IN and B IN simulated drive traces (dotted A IN, dash-dot B IN) behind the outputs, includes them in the legend, common bounds, cursor values and export.
- **A OUT** is solid orange (`#ff7847`), **B OUT** is dashed cool blue (`#8fc7ff`); legend chips toggle A/B visibility by tap/click/keyboard (`aria-pressed`), and hiding a trace styles it struck-through as well as dimmed (not colour-only). Marker shapes also differ (A circle, B square).
- Legend layout uses actual canvas `measureText` widths: it chooses full labels (`A OUT · 1 kΩ · 1 kHz`) when all fit one row, otherwise compact labels (`A OUT`) with settings already stated in the A/B summary, wraps into measured non-overlapping rows (grouping output and reference rows on narrow containers), and is tested pairwise for zero overlap and clipped text.
- X tick count adapts to measured plot width (minimum 4 targets), tick labels are measured and skipped if they would collide or leave the canvas, and axis captions are measured to avoid each other. Y tick labels determine the left margin from real text width.

### Inspection cursor, taps and accessibility

- The plot is a focusable `role="slider"` (`aria-valuemin=0`, `max=100`, `aria-valuenow`, `aria-valuetext`, `aria-describedby` hint) when both A and B have a shared inspection range.
- **Real time**: the cursor uses **shared absolute time only inside the overlap** `[max(t₀A,t₀B), min(t₁A,t₁B)]`. Dragging/clicking beyond the overlap clamps to the overlap; `End` stops at the shorter record's last sampled time. If spans do not overlap, the cursor is disabled with explicit text.
- **Normalized cycles**: the cursor moves in normalized cycles over the overlap of both normalized ranges; it shows the cycle coordinate plus each trace's **separate** absolute time (`A t = …`, `B t = …`) and real sampled values.
- Values at arbitrary cursor positions are **linear interpolation between the two real bracketing samples** (`data-cursor-method="linear-between-adjacent-samples"`), returning `null` outside the sampled range. The hint states this explicitly; there is no nearest-neighbour invention, nominal-formula regeneration, noise or extrapolation. Tests compare `data-cursor-a-out`, `b-out`, `a-in`, `b-in` against an independently coded interpolation over the original fixture/live arrays at many real and normalized positions.
- Keyboard: `←/→/↑/↓` step 1% (Shift = 0.2%), `PageUp/PageDown` ±10%, `Home/End` to overlap ends, `Enter/Space` toggles the cursor on/off at the preserved position, `Esc` turns it off. A live region announces the cursor time and sampled values on keyboard/tap release; drag moves update synchronously with no animation frames.
- Touch/pointer: horizontal drag (`touch-action: pan-y` keeps vertical scrolling) updates values live; a tap places the cursor, a tap on the active cursor (within 20 px) toggles it off, and a tap elsewhere while active moves it. Mouse hover uses CSS only and never activates a cursor or triggers work.
- All visible controls are at least 44 px tall/wide; mode toggles and input reference are `aria-pressed`; focus-visible outlines flip to paper white on the dark scope; focus is restored to the equivalent control after dynamic updates or to a logical fallback when the old control becomes disabled/hidden (verified for suggestions, restore, clear, legend and plot focus). Focus is never stolen back after it moved outside the module.
- Focus tracking is local: `focusin`/`focusout` listeners on the module root track the focused element; `document.activeElement` is not read.

### Derived differences and “what changed”

- Derived deltas are shown for `Δ Vpp`, `Δ Gain` and `Δ Phase` with `A → B` evidence lines and `data-delta-*` numeric attributes for tests.
- A small **What changed** sentence names the cause and evidence:
  - identical R1 and frequency → “No variable changed… same settings… sampled arrays and derived values match (Δ 0)…” (or warns if arrays differ);
  - only R1 changed → “Only R1 changed (… → …) at …; frequency and C1 stayed fixed.” plus τ direction and numeric Vpp/gain/phase evidence;
  - only frequency changed → “Only frequency changed (… → …) at R1 …; R1 and C1 stayed fixed.” plus passband/stopband direction and evidence;
  - both changed → states both and explicitly says the difference cannot be attributed to one control alone, with evidence.
- Derived state is cleared (`—`, no stale delta attributes) whenever A is absent or B is pending/invalid/stale/errored, with state-specific explanation text.

### Edge states handled

- **Identical settings**: zero deltas, identical projected paths, explicit identical-settings sentence.
- **Pending preview** (`status: loading` or ready with null/mismatched snapshot): A kept, B hidden, pin/export disabled, deltas cleared, plot role switches to image with waiting message; suggestions remain usable if bridge exists.
- **Out-of-range / non-finite R1 or frequency** (`status: invalid` or values outside 220–4700 Ω / 50–5000 Hz): visible out-of-range message, B cleared, A kept; Restore A remains available as a recovery action through the bridge.
- **Stale snapshot** (snapshot metadata does not match current r/f): treated as pending, never plotted as B.
- **Disconnect/reconnect** (`status: error`, including a host preview failure after a suggestion click): A kept and deltas cleared; when ready returns, B, deltas and what-changed recover with no residual error.
- **Reset**: `resetId` change and nominal settings keep pinned A and update B; identical nominal comparison shown if A was nominal.
- **Repeated identical states / unrelated `probe` broadcasts**: render signature is unchanged, so no redraw, no animation replay and no bridge/request activity.
- **Mismatched A/B lengths**: allowed and handled honestly — each path has exactly its own sample count, bounds/domain cover the union, cursor stops at the shared overlap, coverage reports different sample counts and says lengths are never padded.
- **Malformed snapshot** (IN/OUT length mismatch, non-finite value, unsorted times, missing arrays, non-positive span): rejected with specific message in what-changed/coverage; A remains; no partial trace is drawn.
- **Missing/refusing/throwing bridge**: unsupported actions hidden or refusal shown; no exception escapes; destroy still cleans up.

### Export PNG

- **Export annotated PNG** is enabled only with pinned A and ready B. It runs entirely locally on a user click, creates a 960 logical px canvas at 3× scale (**2880 px wide**, height multiple of 3 and auto-sized to content), draws in logical CSS px, converts with `canvas.toBlob('image/png')`, downloads via a temporary blob URL and revokes it after 1 s (cleared on destroy). It makes **no network requests** and is tested with the browser network emulated offline.
- Exported annotations include: ScopeSense · Compare kicker, **Simulated data** badge, title, mode description (real time vs normalized cycles with phase note), A/B condition lines, dark plot card with measured full legend, common voltage scale `Voltage (V)` ticks and explicit time/normalized-cycle axis title/ticks, actual-array strokes, cursor line/markers with sampled values and units, wrapped cursor annotation below the x ticks, **PINNED A** and **CURRENT B** columns with settings/C1/Vpp/RMS/gain/phase/cutoff/samples/cycles, delta strip (`Δ Vpp`, `Δ Gain`, `Δ Phase` with `A → B`), wrapped what-changed evidence sentence and a footer stating simulated snapshots / local export / not checked, saved or graded.
- Tests intercept canvas `fillText` boxes and verify every drawn text stays inside the logical canvas, legend labels and axis titles do not collide, and the cursor annotation sits below the x tick labels. Two exports are tested: real-time with cursor and normalized-cycles + input-reference with a long cursor annotation (stays inside the card; wrap logic is measured with `wrapTextLines`). Rendered PNGs are visually inspected at `tmp/shots/compare-export.png` and `compare-export-cycles.png`.

### Motion, layout and HiDPI

- One restrained reveal: `els.traces.animate(opacity 0.25 → 1, 200 ms)` only when a new pin or new B snapshot arrives while both traces are visible; never on update repeats, resize, option toggles or idle. Active animation is cancelled immediately on hide/destroy/new data. `prefers-reduced-motion: reduce` skips Web Animations and disables CSS transitions via media query; hidden documents skip animation.
- No CSS gradients, no idle animation timers/frames/intervals, no global animations.
- Container queries (`container-type: inline-size` on the scoped root) make layout respond to the actual panel width, not just viewport width: summary stacks, readouts become a clean 2×2 grid plus full-width time row, delta strip stacks, actions wrap and labels stay inside 360 px containers and 683 px CSS width (200% zoom equivalent). At 768/1366/1920 the quiet desktop composition holds.
- SVG `viewBox` is set to the measured CSS px box (1 user unit = 1 CSS px) so vector traces/ticks stay crisp at DPR 2; all text widths are measured with canvas `measureText` fonts matching the CSS families and safety padding. PNG export uses fixed 3× scale independent of device DPR.
- Visual style preserves the revised direction: dark graphite scope (`#191b1e`), warm paper surround (`#f6f6f4`), ink `#1b1c1f`, muted `#5c5f65`, orange `#e9541e` mark / `#ff7847` A output, flat hairlines and surfaces, 6 px button radii, 12 px scope radius, Segoe UI with Consolas for SI/numeric labels, no shadows/gradients/badges beyond the restrained Simulated text.

## Validation and evidence

### Commands

From the worktree root:

```powershell
. .\tmp\env.ps1
& $node --check lab/static/rc_compare.js
& $node --check tools/test_s2_compare.js
# Node 24 real binary (env $node falls back to VS Code Code.exe, which exits before async Playwright work):
$realNode = 'C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt/dependencies/node/bin/node.exe'
& $realNode tools/test_s2_compare.js
& $realNode tools/test_s2_compare.js --static-only
& $py manage.py check
```

`tools/test_s2_compare.js` uses Playwright via `NODE_PATH` with the installed Chrome executable (`CHROME_PATH`) in a temporary profile (`mkdtemp`), one persistent browser context plus short-lived contexts for HiDPI/touch checks, and aborts any non-loopback request (asserted zero blocked requests).

### Test host disclaimer

The product host files (`lab/templates/index.html`, `lab/static/rc_workspace.js/css`) owned by 01 are **not present on base `ef65230`**. Therefore browser checks run against an **isolated, test-only host page generated in memory by `tools/test_s2_compare.js`** and served on `127.0.0.1` (ephemeral port). It implements:

- the exact S2 state object (`Object.freeze` top-level broadcasts, revision increments, resetId only on Reset circuit, snapshot null while stale/pending/error);
- the synchronous bridge (`setCircuit` numeric validation, atomic r/f change, one preview request per change, identical ready settings → no extra request, returns boolean; setProbe/open/close stubs);
- host primary R1/frequency controls, Reset, tablist/panels with Guide/Compare/Recap and `[data-s2="tab-*"]` / `[data-s2="panel-*"]` to exercise real hidden-navigation behavior;
- local preview snapshots keyed by `r-f`; if a key has no recorded snapshot, the host uses an explicitly named `__synthetic_test_double` analytic fallback (`analyticSample`) **only for UI interactions**. All data-validation assertions and inspected overlay/export states use recorded real ngspice snapshots.

This harness is test-only, is never shipped, and is not loaded by production paths.

### Real and live data

- `tmp/fixture.js` supplies 6 actual ngspice-array snapshots from the S1 baseline (`1000-100`, `1000-200`, `1000-1000`, `2200-1000`, `4700-200`, `1370-1450`).
- The test script primes `tmp/test-data/s2_compare_samples.json` once (16 settings: 1000/100, 1000/200, 1000/500, 1000/1000, 1000/2000, 1000/5000, 500/1000, 2000/1000, 2200/1000, 4700/200, 1370/1450, 4700/1000, 220/50, 4700/5000, 2000/2000, 500/2000) through the isolated local Django test client (`AccessToken.for_user(student)`, `POST /api/labs/1/rc-preview/` with JWT, no network, no password logged) and real local ngspice. It took 3.8 s cold and is reused from cache afterwards. This file is temporary test data under `tmp/` and is not committed.
- The live endpoint path was exercised through the real Django view + `SpiceRunner`/ngspice; no production server or DB outside `tmp/test-data` was touched; no browser profile outside the temporary Chrome profile was used.

### Checks at last run: static checks + 15 browser test groups passing

1. Static discipline: syntax, single global export, no fetch/XHR/WebSocket/EventSource/sendBeacon/storage/cookie/IndexedDB/import, no global listeners, no intervals/RAF, no `document.activeElement`/`body`/`querySelector`/`getElementById`, one static trusted `innerHTML` array, CSS every selector starts with `[data-s2="compare"]` (including inside conditional blocks), every class `s2-compare-*`, no gradients, no emoji.
2. Harness boot / empty state: one export `{mount}`, initial empty overlay has no fake traces, no B legend before pin, pin enabled when ready, observer active, 0 RAF/intervals, state shape preserved.
3. Deep-copy pin / identical settings: pinned state, zero deltas, identical projected paths; in-place host snapshot mutation plus new B snapshot leaves A path/summary unchanged while B redraws.
4. Overlay geometry: path point counts equal actual sample counts (1024), point coordinates match independent projection to ±0.011 px at indices 0/1/137/512/900/1023 for both A and B, shared y-bound matches independent nice-ceiling calculation, axis titles/ticks units, legend non-overlap, deltas equal snapshot differences, what-changed names only R1, replace pin resets to identical.
5. Real time vs normalized cycles: frequency change 1 kHz → 2 kHz stops B at its own 1.998 ms end (no extension), coverage states overlap and frequency difference, real-time `End` cursor clamps to 1.998 ms with correct interpolation, normalized toggle explicitly labelled “not a shared time axis”, B normalized x matches `t × own f`, cursor cycle 0.3996 maps to separate absolute times `c/fA`, `c/fB` with independent interpolation, switching back restores shared-time label.
6. Input reference: both IN paths map to actual `drive` arrays (projection check), legend and readout rows appear, cursor IN values match independent interpolation, toggling off hides rows/paths.
7. Accessible cursor: roles/ARIA, keyboard Home/End/Arrow/Shift+Arrow/PageUp/PageDown/Esc/Enter/Space, drag updates values mid-drag, tap-to-toggle on/off/elsewhere, hover style change + plot hover does not activate cursor or create requests, legend A/B toggles with focus restoration and deltas retained while hidden, every visible button ≥44 px width and height.
8. Bridge actions: no bridge/preview calls on load, pin, mode, input-ref; 4 suggestions with exact targets/aria/≥44 px; suggestion triggers exactly one `setCircuit` and one host preview request, shows waiting, focuses inside Compare after update; Restore A calls `setCircuit(1000,1000)`, waits ready, disables itself, code/body focus stays inside; host R1 control to 2200 Ω updates B without module bridge call; Replace pin local only; Clear resets DOM/output, focus returns to Pin, export/suggestions hidden.
9. Missing/refusing/throwing bridge: no-setCircuit host pins A but hides Restore/suggestions, shows bridge-unavailable message, observer lifecycle 1→0, idempotent destroy removes root; false return shows error state without changing B; throwing bridge is caught; zero global listener delta.
10. Edge states: pending, out-of-range numeric, non-finite, stale snapshot, host error → reconnect, real offline host preview error → restore reconnect, repeated identical state + probe changes skip render/bridge/requests/animation, Reset keeps pinned A and B follows nominal, mismatched A/B lengths (1024 vs 300) plotted exactly/300 points/no flat extension/shared overlap/cursor End at B end/coverage text, malformed B lengths rejected `length-mismatch` with message, non-finite sample rejected `nonfinite`, recovery to valid B.
11. Nominal RC math + Fourier + interpolation: for 8 actual configs (1000/1000, 2200/1000, 4700/200, 1370/1450, 1000/2000, 220/50, 4700/5000, 500/2000) snapshot scalars vs closed-form and array Fourier estimates vs snapshot/nominal; tolerances reflect measured ngspice behavior: cutoff exact <1e-9 relative; scalar Vpp within 2% (tightest observed ~1.03% at 4700 Ω/5 kHz, server bound 3%); gain ≤0.02 dB; phase ≤0.1° scalar (arrays ≤0.25° vs snapshot and nominal); array Vpp within 2% of scalar (~1.04% max) and 1% of nominal; records strictly ascending ≈4 cycles. In-browser deltas for 6 configs equal snapshot differences within 1e-9, match nominal deltas within 1% of A Vpp / 0.1 dB / 0.5°, and formatted text matches numeric deltas. Cursor interpolation at 7 pointer positions matches independent implementation within 1e-9 for A/B OUT and IN; normalized cycles mode likewise.
12. PNG export offline: CDP network offline, blob download, suggested filename `scopesense-compare-a-1000ohm-1000hz-b-2000ohm-1000hz.png`, PNG signature, IHDR 2880 × 3003 for both tested exports (real time and normalized cycles + input refs), 691 KB / 765 KB, zero network/host preview requests; drawn-text instrumentation confirms all required annotations (title, Simulated data, units/scales, legend, A/B values, deltas, evidence, footer, cursor), every text box inside logical 960×1001 bounds, legend labels and axis titles non-overlapping, cursor annotation ≥16 px below x tick labels; second export with normalized cycles + input refs + long cursor annotation also stays inside bounds (measured wrap logic available if a line exceeds card width). Visual inspection of both PNGs found and fixed an x-tick/cursor overlap before final run.
13. Responsive 360/390/768/1366/1920 with input reference + active cursor: no page/host/section/scope horizontal overflow, every control/box inside viewport, plot width/height floor, SVG viewBox equals CSS box, 4 legend items inside legend and pairwise non-overlapping, text fits buttons, axis captions don't overlap, ticks inside plot width, all buttons ≥44 px, cursor survives relayout; long unbroken injected text wraps without overflow; screenshots saved and visually inspected.
14. HiDPI/zoom: DPR 2 context viewBox equals CSS box, ticks inside, no overflow, screenshot; 1366×768 at DPR 2 resized to 683×384 CSS (200% zoom equivalent) triggers container relayout (section ≤620 px, plot <590 px, compact legend, buttons ≥44 px, all boxes inside 683 px, no overflow), screenshot inspected.
15. Mobile touch 390/360 (DPR 2, `hasTouch`, `isMobile`): tap places cursor with independent values, tap same point toggles off, tap elsewhere places; tap legend A/B toggles aria-pressed and trace display; input ref + cycles tap; no overflow at 390 and 360; legend items inside/non-overlapping/text fits; all buttons ≥44 px; screenshots inspected.
16. Hidden navigation & lifecycle (plus reduced motion): idle 450 ms shows no RAF/interval/timeout/render/animation growth; tab switch to Guide hides/inert, disconnects observer (active 0), cancels animation; synthetic clicks/key on hidden controls ignored; return to Compare reuses same section node (no remount), observer reused (created once), cursor/kind/pinned/B status preserved; 3 hide/show cycles keep observer 1 and renders stable over 350 ms; focus moved outside is not stolen by later updates; animation triggered then hidden cancels; reduced-motion page creates 0 Web Animations while rendering complete; destroy twice removes section, observer 0, active animations 0, no global listener delta, root empty.

### Screenshots inspected (in `tmp/shots/`, untracked)

`compare-empty-1366.png`, `compare-overlay-1366.png`, `compare-refs-1366.png`, `compare-cycles-1366.png`, `compare-768.png`, `compare-1366.png`, `compare-1920.png`, `compare-390.png`, `compare-360.png`, `compare-longtext-360.png`, `compare-mobile-390.png`, `compare-mobile-360.png`, `compare-hidpi-1366.png`, `compare-zoom-200.png`, `compare-reduced-motion-1366.png`, `compare-export.png`, `compare-export-cycles.png`.

Visual review refinements actually made from these images/tests:
- hidden B legend before A is pinned;
- adaptive x tick target so 360 px plots show 0/1/2/3 ticks instead of only 0/2;
- switched breakpoints to container queries after 200% zoom evidence showed viewport media queries did not reflect the narrower panel;
- moved exported cursor annotation below x tick labels with measured wrapping for long cursor lines (first exported PNG showed overlap; fixed and re-inspected);
- replaced inset box-shadow highlight with a flat 2 px border (no shadows);
- moved focus tracking to root-local `focusin`/`focusout` instead of `document.activeElement`;
- narrow-container readouts as 2×2 grid with full-width time row and grouped legend reference row (removed orphan `B IN ref` row in mobile screenshots).

## Remaining gaps / notes

- **Integration gap**: 01 host files are absent on this branch base, so the exact 01 mount/tab/disclosure path is tested only through the isolated contract-identical host. When 01 lands, load `/static/rc_compare.css` and `/static/rc_compare.js` before `rc_workspace.js`, mount `window.ScopeCompare.mount(root, bridge)` on first Compare tab visit, call `update(state)` immediately and on every broadcast, and call `destroy()` on exit/logout/account change. No changes to 01 files were made here.
- **Live UI integration** with the real 01 controller and the authenticated preview endpoint in the browser was not run (no S2 host on this branch); the preview endpoint + ngspice data path was run through the isolated Django test client, and the module browser tests use those recorded snapshots plus fixture snapshots.
- At extreme attenuation (4700 Ω / 5 kHz, ~0.136 Vpp), ngspice sampled peak differs from closed-form/Fourier by ~1%; tests use explicit tolerances (≤2% Vpp, ≤0.25° phase) and the module never recomputes or replaces snapshot scalars with nominal math.
- Pinned A survives Reset by design; tests assert this and that only Clear/Replace changes A. If a future host requires reset to clear pins, that policy call belongs to the host contract.
- Compact legend labels (`A OUT`, `B OUT`, `A IN`, `B IN`) are used when full labels with settings cannot fit on one row; full settings remain visible in the pinned/current summary directly above and in each button's `aria-label`/`title`, and full labels are used in the exported PNG at its fixed 960 px logical width.
- Test instrumentation reads `document.activeElement` only in the test script/host checks, never in the module.

# Student home, library and navigation (01-library)

Design revision 2 · a quiet precision instrument. Files owned by this branch:

- `lab/templates/index.html` — asset order and the existing script stack.
- `lab/static/showcase_home.css` — student-only header, home, RC preview, secondary library.
- `lab/static/showcase_home.js` — selection, home/library rendering, navigation and the 01 → 02 mount contract.
- `lab/static/app.js` — small glue: student header dispatch, `home()` delegation, shared library card helper, group-aware `filterLibrary()`, cleanup on logout and `openLab()` legacy entry.
- `tools/test_s1_home.js` — fixture/rig and live-server checks with Playwright or a raw Chrome CDP fallback.

## Home

The student home is a compact, single-purpose opening:

1. Course kicker (`EE 471 · Analog electronics`), the `My labs` title and one purposeful invitation.
2. One wide dark RC invitation with real summary metadata (`title`, `summary`, `done`, `count`, `frequency`, `mini`) from `/api/labs/`.
3. The two companion school labs as quiet numbered rows (`02`, `03`), each with its own line icon (diode / BJT), real course and real progress.
4. A discreet `Other labs` action with the real library count and, when present, an assignment shortcut (including an exam count without any expected values).

No seeded library cards, resume banner or repeated hero appear on the default screen. The RC preview is an inline calibrated SVG trace drawn from the real `item.mini` pairs (171 points on the seed). Axis labels are derived from the data timebase and voltage range; nothing is synthesised when `mini` is empty or malformed. The trace reveal is a single 520 ms clip-path pass on the first home render of a session and is not replayed when returning from a workspace or reopening the library.

### Featured selection

- Keys are considered only in contract order: `rc-lowpass`, `diode-halfwave`, `bjt-bias`.
- An item is eligible only with an exact `showcase_key`, `kind === "experiment"`, `published === true`, no truthy `archived`, and a finite positive numeric `id`.
- A key is never inferred from a title, course, array position or first-three slice.
- Duplicated keys collapse to one entry per key using the lowest numeric `id` as a deterministic canonical tie-breaker; every duplicate remains reachable in Other labs.
- A missing RC key renders an honest unavailable invitation (no trace) and keeps available companion rows. No keys renders a clear `no featured` state; zero items renders an empty state. Both keep Other labs reachable.

## Other labs

The secondary view contains:

- Search (`#findLab`), the existing course select (`#labGroup`), the existing `#showing` count and `Validation results` (`#showing` text format unchanged for legacy tests).
- `Assigned to you`, `Published labs` and `Archived` groups, rendered only when the API returned such items. Every item in `/api/labs/` remains reachable; archived/submitted work is not hidden or deleted.
- Legacy selectors stay usable: `.experiment`, card `h2`, search/filter controls and `onclick="openLab(id)"` on experiment cards. Assignments use `S1Home.openLegacyAssignment(id)` so legacy layout padding is restored before `openAssignment(id)`.
- Assignment cards never show expected values. Exam-locked cards show `Reference hidden`, and the existing assignment view keeps its redaction rules.

## Navigation and 01 → 02 contract

`openFeatured(key, trigger)` only performs the live-workspace path when the user is a non-staff student, the row exists on the home view, and `window.ScopeRC.mount` is a function. The RC row then:

1. Captures the home scroll position and focus key, marks the trigger `aria-busy` and fetches a fresh `GET /api/labs/{id}/` through the existing `api()` helper.
2. Rechecks the current session (same user object, same token, non-staff), the response `id`, `showcase_key === "rc-lowpass"`, `kind === "experiment"`, `mode === "practice"`, `published === true`, no `archived`, and no `submitted_at`.
3. On eligibility, runs the home → workspace transition and mounts synchronously with exactly:

```js
const dispose = window.ScopeRC.mount(root, { detail, api, onHome, onClassic });
```

`root` is the attached, emptied `#main` element; `detail` is the freshly fetched JSON including `showcase_key`; `api` is the existing helper; `onHome` returns to a refreshed library; `onClassic(tabIndex = 0)` calls the original `openLab(id, clampedTab)` directly.

Every other case — companion keys, missing `window.ScopeRC`, failed detail rechecks, exams, submitted labs, grouped/assignment records, staff, archived records — uses the original route (`openLab`, `openAssignment`, legacy header/home). Classic `openLab()` never redirects into the featured flow.

- `onHome()` calls the idempotent release once, marks `#main` busy/inert, fetches `GET /api/labs/` again, then renders the refreshed home with a reverse transition, restores the saved scroll position and focuses the RC trigger. Stale callbacks from a released workspace are inert.
- `onClassic(tabIndex)` releases first, restores legacy main padding, then calls `openLab(id, tabIndex)` directly.
- `logout()`, session expiry (401 inside `api()`), account changes, `home()` refresh and rapid navigation increment a navigation token, cancel pending transitions/detail replies, call `disposeWorkspace()` once and clear student chrome. There are no persistent home listeners (buttons use delegated inline `S1Home` handlers), so rerenders cannot leak listeners.
- If `window.ScopeRC.mount` throws, the layout falls back to classic `openLab(id)` after showing a message.
- `openLab()` in `app.js` calls `S1Home.prepareLegacyRoute()` so any route into the classic bench cancels pending transitions, disposes an active workspace and removes student-only main classes.

All dynamic strings go through the existing `esc()` helper or are numeric/formatted values; no untrusted HTML is injected with `innerHTML`.

## Motion, accessibility and layout

- View Transitions API (`document.startViewTransition`) animates `#main` only (`s1-main`); header stays static. Old content translates `-6px`/fades, new content enters from `8px`, 280 ms with `cubic-bezier(.2,.7,.22,1)`.
- Fallback without View Transitions: Web Animations API exit (110 ms, opacity/translate), swap, enter (180 ms, opacity/translate); total ≤ 290 ms.
- Interrupting a transition cancels it immediately; a cancelled pending swap never runs. Reduced motion (`prefers-reduced-motion: reduce`) skips transitions and the trace reveal; hidden documents (`document.hidden`) skip View Transitions/fallback swaps.
- Focus moves to the home title on initial load, to `#main` (`tabindex="-1"`) on workspace entry, back to the opening control on return, to the Other labs title on library open, and back to the Other labs trigger on close. The assignments shortcut focuses and scrolls to the assignments group.
- All controls are real buttons/inputs with visible `:focus-visible` rings, 44 px minimum touch targets, and no color-only meaning. Palette tokens are namespaced `--s1-*`; CSS is scoped to `#header.s1-header`, `body.s1-student-body #main.s1-main` and `.s1-*` classes so legacy and instructor pages keep their rules.
- Shell max width is 1220 px with 32 px gutters (16 px at ≤600 px), header 62 px (60 px mobile), body 15–16 px, scope axis text 12 px Consolas. No horizontal overflow from 360 px through 1920 px, including a 683 px viewport representing 1366 px at 200% zoom.

## Asset wiring (contract order)

`index.html` keeps the old CSS (`style.css`, `experimental_bode.css`) first, then adds `showcase_home.css`, `rc_workspace.css`, `rc_instruments.css`. After the existing scripts it adds `showcase_home.js`, `rc_instruments.js`, `rc_workspace.js` immediately before `start()`. In this isolated branch the 02/03 CSS/JS files do not exist yet, so those four URLs return 404 until merge; no placeholder files are committed.

## Tests and boundaries

`tools/test_s1_home.js` runs:

- Fixture/rig checks through `tmp/preview.html` served by a loopback static server, overriding only fixture metadata and test-installed `window.ScopeRC` doubles.
- Live checks against the isolated Django server (`S1_BASE_URL`, default `http://127.0.0.1:8891`). Seed `showcase_key` metadata is injected only in the test browser via request interception, matching `tmp/CONTRACT.md`; the real backend has no keys and is checked separately in its honest no-featured state.
- Motion, fallback, reduced-motion, hidden-document, keyboard, touch, scroll/focus, assignment/exam, hostile text, stale reply, two-account-change and four-width overflow coverage.

Run from the worktree root:

```powershell
. .\tmp\env.ps1
$env:S1_BASE_URL = $baseUrl
& $node tools\test_s1_home.js
# fixture suite only (no server needed)
& $node tools\test_s1_home.js --rig-only
```

Playwright is used when `NODE_PATH` resolves it; if it does not, the same suite runs through raw Chrome CDP against `$chrome` / `CHROME_PATH`. No claim here covers the merged release: 02/03 mount behavior is verified against a contract double, and the real live mount requires the merged `rc_workspace.js` plus a real `showcase_key` from branch 05.

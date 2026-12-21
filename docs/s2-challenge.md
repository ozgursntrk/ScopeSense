# 03-challenge · Predict, test and reveal

Sprint 2, branch `codex/s2-03-challenge`, base `ef65230`.

Owned files:

- `lab/static/rc_challenge.js` — classic script, exposes only `window.ScopeChallenge = { mount(root, bridge) }`
- `lab/static/rc_challenge.css` — every rule scoped under `[data-s2="challenge"]`, every class prefixed `s2-challenge-`
- `tools/test_s2_challenge.js` — local Chrome + isolated test host + real local preview checks
- `docs/s2-challenge.md` — this document

The module never fetches, reads storage, reads the DOM outside its own root (only `document.activeElement` to restore focus inside its view), posts scores, edits history, or calls the bridge from `update()`. All bridge calls happen from explicit user actions.

## 1. Shared interface

```js
const view = window.ScopeChallenge.mount(root, bridge); // synchronous
view.update(state);  // every broadcast, including while hidden
view.destroy();      // idempotent; removes DOM and listeners, no bridge calls
```

- Root child: `<section class="s2-challenge-root" data-s2="challenge" aria-label="Predict and test RC experiment">`.
- `state.active === "challenge"` shows the module; any other value hides it immediately (`hidden=true`, `data-active="false"`), cancels an in-flight test, removes reveal animation classes, and makes all input handlers no-ops.
- Only `bridge.setCircuit({ r, f })` is used. `setProbe`, `open` and `close` are never called by this module.
- `setCircuit` must return a synchronous boolean. `true` is accepted; `false`, `undefined`, a thrown error, or a missing bridge leaves the prediction intact with an inline notice. When no usable `setCircuit` exists, the module renders an unavailable state and hides tests, demo and restore actions.
- If `setCircuit` accepts the same settings that are already ready and the host does not rebroadcast, the module resolves from the current matching snapshot instead of waiting forever.
- No request is inferred from `state.history`. History is never read or mutated. Revealed numbers come only from a snapshot whose `resistance_ohm`/`frequency_hz` match the current state and the requested test target.

## 2. Three guided learning interactions + optional mystery

One experiment is shown at a time. Prediction is made before the circuit changes; "Run test" locks a copy of the prediction and calls `bridge.setCircuit` once. The module then waits for a matching S1 preview snapshot.

### Experiment 1 · Which waveform shrinks? (wave)

- Prompt: rising frequency at a derived `R`; ask which waveform shrinks. Options: `OUT across C1 shrinks`, `IN from the source shrinks`, `Both stay about equal`.
- Derivation (`deriveWaveRound`): reads `C`, `input_vpp`, tolerance from the current ready snapshot and the contract limits `R ∈ [220, 4700] Ω`, `f ∈ [50, 5000] Hz`. It scans deterministic E6-style resistance values and picks a test frequency near `2·fc` only when `f/fc ≥ 1.35`, `f` is in range, and the theoretical output is `≤ 0.62·Vin` (outside the input tolerance band). A frequency-solve fallback exists if the resistance scan has no candidate. If no candidate is feasible the round is not offered (never an unreachable test).
- Reveal outcome is computed from the actual snapshot bands: if `input_band` and `output_band` do not overlap, the smaller amplitude wins; if they overlap/touch, the result is `both` (ties handled as indistinguishable).

### Experiment 2 · Position the target near −3 dB (cutoff)

- Two modes toggled with 44 px buttons: **Adjust R** (target frequency given, choose R) and **Adjust f** (R fixed, position the frequency marker). Default mode alternates deterministically by cycle.
- `deriveCutoffRound` derives both a reachable target frequency from resistance candidates and a feasible fixed resistance:
  - target frequency `f_t = niceHz(fc(R_ref, C))` accepted only if `f_t ∈ [50, 5000]` and `R_req = 1/(2π f_t C)` is inside `[1.05·220, 0.95·4700] Ω`;
  - fixed R accepted only if its `fc` lies inside `[1.1·50, 0.9·5000] Hz`.
- The SVG sketch shows the RC low-pass, a log parameter rail, ticks, an aim label and a movable marker. It is `role="slider"`, `tabindex="0"`, with `aria-valuemin/max/now/text` and `aria-labelledby` pointing to the question. Keyboard: Arrow keys ±2% log step, Page Up/Down ±10%, Home/End to limits; pointer drag/click maps the same log position. The numeric field accepts exact/off-grid values with range validation; minus/plus buttons step in place. In-place updates never rebuild the SVG during a drag, so pointer capture and focus stay stable.
- Reveal marks matched when the actual simulated `gain_db` is within `0.5 dB` of `-3.01 dB` (about ±6% of fc, consistent with the 5% band tolerance). Explanation reports actual gain, cutoff, output and input, and tells the learner which direction (larger/smaller R or higher/lower f) moves toward −3 dB.

### Experiment 3 · Which probe fits the reading? (probe)

- A numeric reading (2 decimals) is derived analytically before the test from a deterministic test circuit and the current snapshot's `C`, `Vin`, tolerance and limits. Four variants rotate deterministically: ambiguous (`both`), OUT only, IN only, neither.
- Feasibility uses comfort margins around S1's inclusive ±tolerance bands (`inBand` uses the same `1e-9` numerical epsilon as `server rc_analysis.py`). Readings are rounded to 2 decimals only after checking classification and margin, so rounding cannot flip the intended case.
- Reveal classifies the locked reading against the **actual snapshot** bands: both → "Both IN and OUT (ambiguous)", IN only, OUT only, or neither. The ambiguous explanation says the reading alone cannot identify the probe and shows `snapshot.suggested_hz` when present. Ties at a shared boundary are inclusive and stay ambiguous.

### Optional mystery round

- Unlock condition: at least one probe reveal captured an ambiguous observation from a matching actual snapshot (`outcome === "both"`). Before that, the launcher is explanatory text only.
- The mystery shows the captured observation: actual `R`, `f`, reading, IN band and OUT band at capture time. It is stored locally in module memory only.
- Candidate second frequencies are derived from range limits on a log grid (`F_MIN × [2, 4, 10, 20, 40, 100]` within `[50, 5000]`, plus `F_MAX` if needed), deduplicated, sorted and excluding the observed frequency within 1%.
- The learner selects a candidate frequency and an explanation expectation ("It separates them…" / "It stays ambiguous…"), then runs one test at `(captured R, chosen f)` via `setCircuit`.
- Reveal uses the actual new snapshot bands:
  - disjoint → separates; if more than one candidate separates (analytical check from captured R/C/Vin/tolerance), copy says "not a unique choice"; never claims a unique frequency;
  - overlapping → still ambiguous; suggests `snapshot.suggested_hz` when present; a single-touching-boundary pair is explicitly called "only meet at the edge" and "not decisive".
- Attempts stay local (`Local attempts in this session: N (not saved to the lab log)`), persist when leaving/reopening the mystery during the same mount, and clear on destroy. No scores, points or leaderboard.
- Retry, restore circuit (to settings before the mystery test) and back to guided rounds are available; returning preserves the core reveal.

### One-click classroom demo

`Classroom demo` commits the wave prediction (`OUT across C1 shrinks`) before calling `setCircuit` once at the derived nominal target and waits for the real preview. It is hidden while a test is pending and in the mystery round; reveal carries a `Classroom demo` tag and uses the same actual-snapshot numbers.

## 3. Finite state machine

Core states per round (`wave` → `cutoff` → `probe`, cycle increments after probe):

```
predict ──(prediction selected + Run test)──► testing ──(matching ready snapshot)──► revealed
   ▲                                             │                                     │
   │◄──── Cancel / manual change / reset / tab hidden / invalid settings ───────────────┤
   │◄──────────────── Retry experiment (same round/cycle) ─────────────────────────────┤
   │                                                                                   ├─► Next experiment (next kind, next cycle)
   │◄──────────────── Restore circuit (baseline before round) ─────────────────────────┤
   │                                                                                   └─► (if ambiguous probe capture) Open mystery
```

- `testing`: prediction is locked; inputs are not rendered; a `Cancel test` button is present. `state.status === "error"` switches the pending view to "Simulated preview unavailable" with `Try test again` (calls `setCircuit` again) and `Cancel test`, preserving the locked prediction. `status === "invalid"` cancels cleanly.
- Completion requires: `active === "challenge"`, matching `resetId`, state `r`/`f` equal to pending target, `status === "ready"`, and a valid snapshot whose `resistance_ohm`/`frequency_hz` equal the target. Stale/mismatched snapshots are ignored while waiting. `busy` alone does not block a valid current snapshot.
- Cancellation paths:
  - **Manual change during preview**: state `r`/`f` differs from target → back to `predict`, prediction kept, notice says the circuit changed manually and the test was cancelled.
  - **Reset during preview**: `resetId` changed → same cancellation with reset notice; reset during prediction preserves prediction with notice; reset during reveal keeps the captured result labeled as captured at test settings and shows a current-circuit note.
  - **Tab switch while hidden**: pending test cancels with "left Predict" notice, prediction kept; reveal animation classes are stripped and `getAnimations()` is zero; input handlers ignore events; reactivation renders current state without replaying the reveal animation.
  - **Cancel button**: back to `predict`, prediction kept, focus restored to Run test.
- Repeated identical broadcasts: render key comparison skips DOM rebuild, preserving node identity and focus. Identical ready retry resolves synchronously from the existing matching snapshot with no extra preview request.
- `retry/next/restore`: retry clears result and returns to `predict` for the same deterministic case; next advances `wave → cutoff → probe → wave(cycle+1)`; restore calls `setCircuit` with the baseline captured when the round began and returns to `predict`.
- Tab hidden stops interaction immediately (`view.hidden`, `data-active="false"`); no timers, speech, or polling exist in the module. Animation is one CSS class on reveal (`220 ms`) skipped under `prefers-reduced-motion` and when `document.hidden`.

## 4. Analytical references and feasibility

The module internally uses closed-form low-pass relations only to formulate feasible cases:

- `fc = 1 / (2πRC)`
- `Vout = Vin / sqrt(1 + (f/fc)^2)`
- `gain_dB = -10 log10(1 + (f/fc)^2)`
- tolerance fraction derived from `snapshot.input_band` and `input_vpp` (`(hi-lo)/(2·input_vpp)`), default 0.05
- bands `[value·(1∓tol)]`, inclusive comparison with `eps = 1e-9·max(1,|lo|,|hi|)`, matching S1 `lab/rc_analysis.py`

Revealed readings are never computed from these formulas; every displayed outcome comes from the matching snapshot. The independent Node test reference in `tools/test_s2_challenge.js` re-implements the formulas separately and checks S1 contract points (`1000 Ω/1000 Hz`, `1000 Ω/100 Hz → suggest 1000`, `4700 Ω/100 Hz → suggest 200`, `2200 Ω/1000 Hz ≈ 1.172 Vpp`, `1370 Ω/1450 Hz ≈ 1.250 Vpp`) and boundary/off-grid states (`R = 220, 4700, 1370, 999.5, 3333 Ω`; `f = 50, 5000, 1450, 73.25, 4321 Hz`).

## 5. Test and verification evidence

All checks ran offline on this worktree with local tools only (Node `v24.22.3`, Chrome `C:\Program Files\Google\Chrome\Application\chrome.exe`, Django check clean, isolated SQLite seeded with 17 experiments, server `http://127.0.0.1:8923`). No network requests left loopback; the test route aborts any non-loopback URL and asserts zero blocked attempts.

Commands (from worktree root):

```powershell
. .\tmp\env.ps1
& .\tmp\check.ps1
& $node --check lab/static/rc_challenge.js
& $node --check tools/test_s2_challenge.js
# with local server: & $py manage.py runserver "127.0.0.1:$port" --noreload
& $node tools/test_s2_challenge.js
```

### Result: 23 passed, 0 failed

Test coverage categories:

1. Independent analytical reference at contract points, boundary and off-grid values.
2. Module export/root/CSS scoping discipline (135 scoped selectors, 1 prefixed keyframe, 26 prefixed classes, no fetch/storage/global listeners/emoji/external URLs).
3. Mount, missing/incomplete bridge, `setCircuit` returning `false`/`undefined`/throwing.
4. Initial loading/error/invalid recovery; waiting states.
5. Deterministic 12-round sequence across both cutoff modes and all four probe variants; fresh-session prefix equality; boundary/off-grid starting states `220/50`, `4700/5000`, `1370/1450`; no unreachable targets; `Math.random` throws if called.
6. Wave FSM adversarial events: manual change, reset, error + retry, invalid, cancel, focus restoration.
7. Tab switch hiding: cancel pending, hidden synthetic click ignored, animation stops and does not replay.
8. Repeated identical broadcasts preserve DOM/focus; identical retry no extra broadcast; idempotent destroy, no leftover global listeners/storage.
9. Cutoff mode R: off-grid exact `R` solution, SVG keyboard (Home/End/Arrows/Page keys, Enter/Space no side effect), pointer click and drag, input synchronisation, focus.
10. Cutoff mode F: mode retention, reachable exact frequency, range validation `49.9` rejected, boundary runs at `50` and `5000 Hz`, gain/copy direction.
11. Cutoff validation, retry, restore to baseline `1000 Ω / 3180 Hz`, focus.
12. Probe variants, exact boundary tie, inclusive epsilon rounding parity (`5e-10` inside vs `1e-6` outside).
13. Mystery: actual observation, candidate derivation, overlapping/separating outcomes, touching-boundary tie, adversarial snapshot override, local attempts persistence, hidden/reset/manual cancellation, back to preserved reveal.
14. One-click demo commits prediction before `setCircuit`; history untouched; mock flow makes zero API calls.
15. Real local Chrome full flow on the real local API through isolated host: wave → identical retry (no new request) → cutoff off-grid → probe → mystery; only `/api/labs/1/rc-preview/` POSTs with body keys `resistance_ohm,frequency_hz,reading_vpp`; no measure/save/history calls.
16. Real mobile flow at 390×844.
17. Responsive layout at 360, 390, 768, 1366, 1920; zoom equivalents 683 px (1366 @ 200%) and 320 px (1280 @ 400%); long unbroken text + 200% text size at 360. All: `overflow=false`, zero controls below 44 px.
18. Motion: normal reveal animation `s2-challenge-reveal-in` `0.22s` (mid opacity `0.582`, translateY `2.51px`), final `opacity 1`; reduced motion has `0` animations, `animation-name: none`, `opacity 1`, `transform: none`, 728 characters visible.
19. Contrast: tokens (minimum `muted on paper 5.92`, `orange output on scope 6.60`, all ≥ 4.5) and computed DOM pairs predict/reveal/SVG (minimum PASS `5.44` rail, text minimum `5.92`; outcome primary orange `6.60`).
20. Copy review across 11 visible stages: 9627 characters, 0 banned hits (emoji/leaderboard/score/points/AI/PDF/false uniqueness), both uniqueness mentions negated, 11 required phrases present.

### Real captured previews (ngspice via local Django `rc-preview`)

Recorded in `tmp/shots/s2-challenge-evidence.json`; each has 1024 drive + 1024 wave pairs:

| Stage | R (Ω) | f (Hz) | output_vpp | gain_db | cutoff_hz |
|---|---:|---:|---:|---:|---:|
| initial | 1000 | 1000 | 1.69333 | -1.44507 | 1591.549 |
| real wave | 1000 | 3180 | 0.89506 | -6.98293 | 1591.549 |
| real cutoff | 1000.97 | 1590 | 1.41410 | -3.01028 | 1590.007 |
| real probe | 1000 | 318 | 1.96111 | -0.17001 | 1591.549 |
| real mystery | 1000 | 1000 | 1.69333 | -1.44507 | 1591.549 |
| real mobile wave | 1000 | 3180 | 0.89506 | -6.98293 | 1591.549 |

The real host made 7 preview requests (desktop initial+4 tests, mobile initial+1 test) and the setup made 2 direct reference captures; identical retry added 0 requests.

### Screenshots and visual review

21 PNG screenshots stored under ignored `tmp/shots/` (not committed) and listed in `tmp/shots/s2-challenge-evidence.json`:

- Real desktop 1366×768: predict, wave reveal, cutoff predict (SVG sketch/target), cutoff reveal, probe reveal, mystery reveal.
- Real mobile 390×844: predict, wave reveal, cutoff predict, resized mystery reveal.
- Breakpoints: 360/390/768/1920 predict and reveal, plus 360 long-text/200% text (`s2-challenge-360-longtext-200.png`).
- Motion: `s2-challenge-motion-mid.png`, `s2-challenge-reduced-motion.png`.

Visual refinement made after inspecting real screenshots:

1. Removed duplicated round-step labels (top header + panel repeated "Guided experiment 1 of 3 · Waveform") and double hairline seams; mystery top back button right-aligned.
2. Increased SVG label/tick/caption type sizes and capped sketch width at 360 px so the cutoff target labels stay readable at 360 px.
3. Test-driven fix: numeric input inside the cutoff control was 42 px tall; converted the wrapper to a 44 px field with inset border so the actual input is 44 px on mobile.
4. Replaced the source glyph with a clear one-cycle sine stroke.

### Copy review (concise)

All UI copy, errors, tests and docs are English; no emoji, gradient, confetti, fake AI, points, leaderboard or browser downloads.

| Surface | Representative copy | Review |
|---|---|---|
| Header | "Predict, then test." / "Choose a prediction before changing the circuit. Run one simulated test to compare." | Quiet, states the rule before hardware changes |
| Wave predict | "As the frequency rises at R = 1 kΩ with C1 = 100 nF, which waveform's amplitude shrinks? Test at f = 3.18 kHz with the 2.00 Vpp sine drive." | Concrete numbers derived from snapshot/limits, no PDF references |
| Wave reveal | "OUT across C1 shrinks" · "At 3.18 kHz, the drive keeps IN at 2.00 Vpp while OUT across C1 measures 0.90 Vpp (gain -6.98 dB)…" | Prediction vs measured simulated outcome + causal capacitor-reactance explanation |
| Cutoff predict | "Target cutoff: 1.59 kHz. Choose R to move the -3 dB cutoff close to this frequency, then run the test at R and 1.59 kHz." | Direct task, both R/f modes use plain labels |
| Cutoff reveal | "Prediction matched · Within 0.5 dB of the -3.01 dB target." / "…At the cutoff Xc = R, so OUT falls to 1/√2 of IN…" | Names measured cutoff/gain and direction to adjust |
| Probe predict | "At R = 1 kΩ, f = 318 Hz, a meter reads 1.98 Vpp. Which probe could explain that reading within the tolerance bands?" | Choices include "Both IN and OUT (ambiguous)" and "Neither (mismatch)" |
| Probe reveal ambiguous | "The reading 1.98 Vpp lies in both bands: IN [1.90, 2.10] Vpp and OUT [1.86, 2.06] Vpp. The reading alone cannot identify the probe; the bands overlap here. The preview suggests trying 1 kHz to separate them." | Explicitly avoids unique probe claim |
| Mystery overlap | "…this frequency does not uniquely identify the probe." / "…only meet at the edge… not decisive." | Matches actual overlapping/touching bands, suggests next candidate |
| Mystery separate | "…this frequency separates the probes. More than one candidate frequency separates the bands; this is not a unique choice." | No false uniqueness when several frequencies work |
| Reveal footer | "Captured from the matching simulated preview at R = …, f = …. Temporary test settings are not saved to the lab log." | Temporary change is never presented as saved reading |

## 6. Mock vs real vs blocked paths

- **Real/localhost path**: isolated test host at `http://127.0.0.1:8923/__s2_challenge_host__` served only by the Node test route; loads the real served `/static/rc_challenge.js` and `/static/rc_challenge.css` plus legacy `/static/style.css`; bridge calls `POST /api/labs/{id}/rc-preview/` on the real local Django/ngspice server. Desktop and mobile flow tests, screenshots and the captured previews table are from this path.
- **Deterministic mock path**: same isolated host page with a test-only mock bridge; snapshots are either the independently calculated analytical reference or the real initial/wave captures. Used for exhaustive FSM/adversarial/tie/rounding/determinism/layout/motion/contrast/copy checks. No production stub exists.
- **Blocked/absent dependency**: base `ef65230` does not contain the Sprint 2 host changes owned by 01 (`lab/templates/index.html`, `lab/static/rc_workspace.js`, `rc_workspace.css` are still S1; no `data-s2` tabs/panels/bridge exist yet). This branch did not edit host files. Integration must mount `window.ScopeChallenge.mount(root, bridge)` into the Predict panel, load `/static/rc_challenge.css` and `/static/rc_challenge.js` before `rc_workspace.js`, broadcast the shared state, and implement the bridge contract in S2. The isolated host in `tools/test_s2_challenge.js` is test-only and reports this gap.

## 7. Remaining failures / notes for integrator

- No failing tests in the owned scope (`23 passed, 0 failed`).
- Production host integration is intentionally untested/blocked at base `ef65230` because 01 host files are absent; retest the tab/panel/bridge wiring after merge.
- Module uses only `bridge.setCircuit`; no scores/save/check calls. `history` is ignored; reveal results are temporary and labeled as such.
- `state.active` must be lowercase `"challenge"` when Predict is the visible tab; hidden modules stop animation/input and cancel pending tests as required.

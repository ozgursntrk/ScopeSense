# Sprint 2 - 02-coach: offline contextual guide and local Read aloud

Branch `codex/s2-02-coach`, base `ef65230`. Owned files:

- `lab/static/rc_coach.js` - classic script, exposes `window.ScopeCoach = Object.freeze({ mount })`.
- `lab/static/rc_coach.css` - every selector scoped under `[data-s2="coach"]`, every class prefixed `s2-coach-`.
- `tools/test_s2_coach.js` - real local Chrome test harness (Playwright via the provided `NODE_PATH`, Python Django APIClient for live snapshots).
- `docs/s2-coach.md` - this document.

No host file, S1 file, package, server, database, source fixture, or tmp handouts were modified. No network, fetch, storage, cookie, eval, HTML injection, microphone, speech recognition, remote voice, or download path exists in the module.

## 1. Module contract

`window.ScopeCoach` has exactly one enumerable key, `mount(root, bridge)`. Mount is synchronous into an attached `root`, appends exactly one child `<article data-s2="coach" class="s2-coach">`, and returns `{ update(state), destroy() }` (those are the only handle keys). `update` is safe before/after any state, never mutates the input object, and never calls `bridge`. `destroy` is idempotent, cancels speech, removes the `voiceschanged` listener, clears highlights/animations, and removes only its own child.

State is read as a plain object: `active`, `revision`, `resetId`, `status`, `r`, `f`, `probe`, `snapshot`, `history`, `busy`. A snapshot is used only when `status === "ready"`, its shape is valid (all S1 fields, finite bands, 128+ finite `drive`/`wave` pairs, known verdict), and `snapshot.resistance_ohm === r` and `snapshot.frequency_hz === f`. Anything else is `stale` and its numbers are never quoted. A checked result is derived only from a matching fresh snapshot with a non-`preview` verdict and finite `reading_vpp`; history is used only to mark a matching saved result and to detect real progress; old history never fabricates a current check.

Bridge use:

- `setCircuit({r, f})` only on an explicit click of a visible action (Try suggested Hz, Set nominal, Set R, Set frequency).
- `setProbe("in"|"out")` only on an explicit click (Compare IN probe / Switch probe to OUT / Select OUT probe).
- Each call is wrapped in try/catch and accepted only when the synchronous return is exactly `true`. A `false` return or thrown error shows "The workspace did not accept that change. Nothing was altered..." in the action's own region. Missing bridge methods hide the corresponding action. No auto-fill reading, auto-check, auto-save, or silent circuit change exists.
- After an accepted call the UI shows a "Requested ... Waiting for the workspace preview" note and keeps rendering the old state until a newer `revision` broadcast arrives, then clears the note. Notes are cleared on any newer broadcast.

Hidden module (`state.active !== "coach"`): `inert` is set on the module child, input handlers return immediately, guidance animations are cancelled/skipped, active speech is cancelled, sentence highlights are cleared, and the `voiceschanged` listener is removed. State updates still arrive and update the DOM quietly so switching back shows current state without remount.

## 2. Deterministic contextual guide

Opening the Guide on a checked state answers "what did I just measure?" with one observation tied to snapshot numbers, one short physical explanation, and one next action. The primary status row shows tone + conditions (`R`, `f`, probe, saved flag). State kinds and observed wording:

| kind | tone | observation core | next action example |
| --- | --- | --- | --- |
| `loading` | neutral | waiting for preview at current R/f, no numbers | wait |
| `stale` (null or mismatched snapshot) | neutral | updating; earlier numbers hidden | wait |
| `error` / `invalid` | error | no guessed values / out-of-range ranges | Set nominal 1 kΩ · 1 kHz (if bridge available) |
| `preview` | neutral or warn if bands overlap | predicted OUT/IN and both bands; overlap stated at low frequency | Try suggested Hz, Select OUT probe, or enter reading |
| `inconclusive` | warn | reading inside both bands; cannot tell IN from OUT | Try actual `suggested_hz` from the snapshot |
| `possible_input` | warn | inside IN band, outside OUT band; explicitly not proof the probe is wrong | Compare IN probe / Switch probe to OUT |
| `consistent` | ok | inside OUT band, outside IN band; simulation agreement, not wiring proof | Save reading in workspace (nominal) or return to nominal |
| `mismatch` | warn | below/above/between both bands with numbers; no fault or probe error proven | Select OUT probe / Set nominal / recheck text |

All numbers, bands, cutoff, gain, phase, RMS, Xc, ratio and time delay come from the matching snapshot and formulas. `fmtOhm`, `fmtHz`, `fmtVpp`, `fmtBand`, `fmtDb`, `fmtPhase` match the S1 SI conventions. A saved history entry matching the current check adds `Saved to lab log` to conditions.

Three progressive layers, one open at a time (`aria-expanded`, `aria-controls`, region focusable):

- **Hint** - one sentence pointing at the band comparison or next check.
- **Explain** - frequency-dependent divider, `fc = 1/(2πR1C1)`, `Xc`, `|H|`, phase, RMS relation, bigger-R causal chain, OUT/ground/probe procedure and compatibility caveat.
- **Worked calculation** - ordered numeric steps from the actual snapshot: `fc` with substituted R and 100 nF, `x = f/fc`, `|H|`, `Vout`, `-atan(x)`, `20log10|H|`, both ±5% bands, `Vrms = Vout/(2√2)`, and band membership for the checked reading. Stale/loading/error/invalid states show formula-only lines with no stale numbers.

## 3. Ask box

Compact form labeled "Ask about this circuit", English-only helper text, Ask button, contextual question chips, and an editorial answer region (no chat bubbles, no mock AI labels). All examples, fallback strings, labels, tests, and code are English.

Pipeline (`answerQuestion`):

1. Trim/cap at 400 characters (longer -> "Question too long").
2. English-only gate (`checkEnglishQuestion`): rejects explicit requests for another language, non-Latin scripts (except allowed unit/math symbols Ω, ω, µ, μ, π, τ, √, °, ±, ×, ÷, −, ≈), accented Latin characters, strong foreign function/content markers, and two+ weak foreign markers without an English frame. Failures return "English only - I can only answer questions written in English..." without touching the previous topic.
3. Normalization: NFKC, zero-width/control removal, quote/dash/multiply/micro/Ω/° folding, lowercase, contraction expansion (`what's`, `why's`, `don't`, `doesn't`, `it's`, ...), punctuation cleanup.
4. Unit extraction: Ω/kΩ/kohm/4k7-style values, Hz/kHz/hertz, Vpp/Vrms/V/mVpp/peak-to-peak context, nF/µF/pF/F, percent. Used for hypothetical calculations and conversions; never changes state.
5. Deterministic topic detection with priority ordering: `observation`, `bigger_r`, `cutoff`, `gain`, `phase`, `rms_vpp`, `probe`, `ground`, `bands`, `time_constant`, `units`, `frequency_effect`, `basics`, `save_scope`, `walkthrough`. Patterns cover paraphrases rather than a fixed table; up to three intents are answered together with "Also asked: ..." sections.
6. Follow-up: bare "Why?", "Why does that happen?", "and why?", "How come?", "What do you mean?", "Explain that", "More detail" resolve to the previously selected topic (`memory.lastTopic`), or to the current observation when no topic exists. Unknown/language/empty prompts never overwrite the previous topic.
7. Unknown queries return a transparent scope statement listing what the guide can explain; no invented data.

Answers are refreshed on every state broadcast using the same stored question and current context: fresh snapshots update numbers, stale states replace numbers with waiting/general text, and action availability updates if the bridge changes. `Clear answer` hides the answer and resets the previous topic; focus returns to the Ask input.

Representative coverage (all verified through the real Chrome UI): observation ("what did I just measure", "does my reading make sense", "is my answer right"), bigger R ("why does a bigger R change the result", "what if I raise the resistor", "why does 4.7k make the output smaller"), cutoff ("where is the -3 dB point", "how do I calculate fc", hypothetical 4.7 kΩ -> 338.63 Hz), gain ("why is the gain negative", "what does -1.45 dB mean"), phase ("why does output lag", delay 89.3 µs), RMS vs Vpp, ground clip, probe selection, overlap/bands/5% tolerance, time constant (100 µs), circuit basics, saving/grading scope, units and conversions, frequency effect (100 Hz vs 1 kHz closed-form), walkthrough, multiple intents, and all safety/unknown/injection cases.

Actions in answers use the same bridge path as guidance actions: "Set R = 4.7 kΩ" (bridge `setCircuit` with current f), "Set frequency = 5 kHz", "Compare IN probe", "Start walkthrough" (internal UI action, never bridge). Hypothetical out-of-range values explain the supported ranges and hide actions; unit-only conversions do not offer circuit changes.

Contextual chips (4 buttons, `role="group"`, min 44 px) change by kind: inconclusive, possible_input, consistent, mismatch, overlap-preview, empty preview, stale/loading, error/invalid. Clicking fills the input and asks while keeping focus on the chip; if a state update removes the focused chip, focus moves to the Ask input. Every topic answer exposes a "Why?" follow-up chip; activating it refreshes the answer with the deeper explanation while keeping focus on the chip.

## 4. Guided walkthrough

One walkthrough, started only from "Start walkthrough" (header) or the Ask answer action, cancelled from "Cancel walkthrough"/"Close", with no timers and no automatic bridge calls:

1. **Check a reading at this setting** (only if no current check exists; otherwise starts at step 2). Advances when a matching checked result arrives. Never reveals the expected reading.
2. **Follow the result** by captured verdict:
   - `inconclusive`: "Separate the overlapping bands" - action "Try {suggested_hz}" (bridge `setCircuit`); advances only when a new fresh preview matches a changed setting.
   - `possible_input`: "Compare the IN probe view" - explicit probe toggle; advances when `state.probe` changes.
   - `consistent`: "Compare the probe views" - explicit probe toggle; advances when `state.probe` changes.
   - `mismatch`: "Recheck probe, ground and units" - "Select OUT probe" when needed, "I checked probe, ground and units" confirmation, a new checked reading, or a probe switch to OUT advances.
3. **Explain the result in one sentence** - accessible radio fieldset with three options, "Check answer". Wrong options explain why and keep the step; no selection asks for a choice; option A completes to step 3 of 3 Complete.
4. **Complete** - summary and "Close walkthrough" (focus returns to the header Start button).

State broadcast changes that arrive while focused in the workspace do not steal focus; step changes while focus is inside the walkthrough move focus to the walkthrough heading (scrolling it into view when started); wrong reflection feedback focuses the live feedback message. Hidden modules stop walkthrough advancement and ignore cancel/action clicks while hidden; progress is preserved. Re-entering catches up from the next state.

## 5. Read aloud (optional, local only)

Controls are visible only inside the Guide panel: English voice select, rate select (0.75x, 1x, 1.25x, 1.5x), Read aloud, Pause/Resume/Stop (only the applicable ones are visible), live status, and a note. The transcript is the three guidance sentences in the main card; each is a `.s2-coach-sentence` span with `data-sentence` and `s2-coach-speaking`/`data-speaking` highlight.

Gating:

- `window.speechSynthesis` and `SpeechSynthesisUtterance` must exist with speak/cancel/pause/resume/getVoices.
- Voices pass only when `voice.localService === true` (strict boolean) **and** `voice.lang` matches `^en(?:-|$)` case-insensitively. Strings like `"true"`, missing `localService`, `en_US`, `english`, remote voices and non-English local voices are rejected.
- The voice list is rebuilt from `getVoices()` only; no remote URLs, no network, no downloads, no microphone, no recognition.
- `speechSynthesis.speak` is called only inside the Read aloud click handler. Mount, updates, answers, chips, layers, voiceschanged, voice/rate selection, and hidden transitions never auto-speak.
- Unavailable (unsupported API or no eligible voice) shows a disabled Read aloud button, disabled selects, an English reason, and an explicit text-walkthrough note while the three sentences remain readable. Unavailable at init still handles later `voiceschanged` activation.

Lifecycle:

- Each sentence gets one utterance carrying the selected local voice, `lang`, and `rate`; `onstart` highlights the active sentence, `onend` on the last sentence finishes ("Finished reading the guidance.") and restores focus to Read aloud; errors other than canceled/interrupted reset to an error message plus text fallback; `speak()` throwing is caught.
- Pause `speechSynthesis.pause()`, Resume `resume()`, Stop increments a token, calls `cancel()`, clears highlight, ignores late events, focuses Read aloud.
- Rapid/context updates: when guidance sentences change while speaking/paused, speech is cancelled once with "The guidance changed. Press Read aloud to hear the updated text." and never restarted. Updates that do not change the sentences keep speaking.
- `voiceschanged` listener is attached on activation, refreshes eligible voices and select options, cancels speech to unavailable if all eligible voices disappear, and is removed on hide/destroy. Re-activation reattaches and refreshes. `destroy` cancels active speech and removes the listener; no window/document/global listeners are registered by the module.

## 6. Design, motion, accessibility

Palette matches S1 revision 2: paper `#f6f6f4`, ink `#1b1c1f`, muted `#5c5f65`, hairlines `#d7d7d4`, pale `#e8e9e6`, dark button `#202124`, accent orange `#e9541e` only as the small header mark/skew, warn `#7a4510`/`#c9792b`, ok `#1d664b`/`#298664`, error `#8f2f1c`/`#b5462c`. No gradients, no shadows, no emoji, no fake metrics, no chat bubbles, no external fonts or CDNs. Body 15 px, observation 17 px, Consolas only for conditions/calculations.

Layout uses intrinsic flex wrapping (`main` 340 px basis, `side` 320 px basis) so it adapts to the host panel width without viewport assumptions: 360, 390, 768, 1366, 1920 px, 200% zoom equivalent (683x384 CSS px), 390-character unbroken question, and a 164-character local voice name all have zero horizontal overflow and zero targets under 44 px. The quiet first view has collapsed layers, hidden answer/walkthrough, and no auto-speech.

Motion: guidance content animates opacity/translateY over 160 ms cubic-bezier(.2,.72,.22,1) only when active guidance changes. Rapid updates cancel the previous animation; hidden modules and `prefers-reduced-motion: reduce` skip WAAPI entirely; CSS button/select transitions drop to 0.01 ms under reduced motion. `:focus-visible` is a 3 px ink outline with 2 px offset; focus is preserved/restored across answer refresh, chip replacement, action removal, walkthrough step changes, speech control swaps, and cancellation. Forced-colors rules are included; high-contrast visual testing was not performed.

### Visual review and refinement

Captured screenshots (tmp/shots, not committed): `s2-coach-1366-quiet.png`, `s2-coach-1366-full.png`, `s2-coach-390-quiet.png`, `s2-coach-360-full.png`, `s2-coach-1366-speech-speaking.png`, `s2-coach-360-long-text.png`, plus 360/768/1920 quiet, 683 zoom and full variants.

Refinement made after inspecting the 1366 quiet and 390 quiet screenshots: the default Read aloud status repeated the long OS voice name ("Ready to read the three sentences above with Microsoft Mark - English (United States) (en-US).") and wrapped into extra lines, and the note repeated the full property explanation. The status now reads "Ready to read the three sentences above." / "Reading sentence 1 of 3." and the note is one concise sentence; the voice select still shows the active voice. Focused highlight styling on the speaking sentence (pale background + ink underline) remained clear in the speaking screenshot.

## 7. Verification

Run from the worktree root after `. .\tmp\env.ps1` (PowerShell 5: pipe Node output so PowerShell waits for the Electron-backed node; avoid round-tripping UTF-8 files through Get-Content/Set-Content):

```powershell
. .\tmp\env.ps1
& .\tmp\check.ps1
& $node --check lab/static/rc_coach.js
$out = & $node tools/test_s2_coach.js 2>&1 | Out-String
```

Optional live Django static check (start `& $py manage.py runserver "127.0.0.1:$port" --noreload` in a separate process, stop only that process afterwards):

```powershell
$env:S2_LIVE_BASE = 'http://127.0.0.1:8922'
& $node tools/test_s2_coach.js
```

Test harness architecture (explicit test-only pieces live in `tools/test_s2_coach.js`):

- Tiny loopback-only static server serves the real `lab/static/rc_coach.js` and `rc_coach.css`, `tmp/fixture.js`, cached live snapshots, and an inline test host page. Playwright aborts every non-loopback request; external request assertions are zero.
- Test host mimics the 01 contract: Practice tools disclosure, four tabs with `data-s2` hooks, lazy synchronous mount on first Guide visit, `update` on every broadcast including hidden, `data-s2` panels hidden/inert, bridge with synchronous boolean returns and logs, resetId, history/save semantics, simulated logout destroy. One banner states it is a test host because 01 host files are absent in this branch.
- Live snapshots: `tools/test_s2_coach.js` invokes `$S1_PYTHON` with Django `APIClient` (`force_authenticate` student, no credentials/tokens logged) and POSTs `/api/labs/1/rc-preview/` using local ngspice for 11 settings (`1000-100..4700-1000`, `4699.5-4999.5`), writing `tmp/s2-live-snapshots.json` (test data, untracked). If Python is unavailable the suite reports fixture-only and continues; fixture samples are the local ngspice fixture values from `tmp/fixture.js`.
- Speech is split explicitly: `SPEECH_MOCK` injects fake `speechSynthesis`/`SpeechSynthesisUtterance` events (strict localService/lang filtering, queue, events, errors, throws, voiceschanged, listeners); the real-Chrome test does not mock and reports actual `getVoices()` availability separately in evidence. Real Chrome on this machine exposes 4 voices: 3 local English (`Microsoft Mark/Zira/David`, en-US, `localService: true`, listed) and 1 local Turkish (`Microsoft Tolga`, tr-TR, correctly excluded). No real audio playback/events are triggered in headless Chrome; actual audio output remains unverified.

Final result of the suite: 32 passed, 0 failed. Full evidence is written to `tmp/shots/s2-coach-evidence.json`; screenshots are under `tmp/shots/`. Measured metrics from the final run:

- Viewports: 360x800 quiet/full height 1175/2469 px, 390x844 1134/2338, 768x1024 725/1609, 1366x768 536/1197, 1920x1080 536/1197; document width equals viewport in every case; 0 offenders; minimum target 44x52 px (CSS min targets 44x44 for icon/text).
- Zoom equivalent 683x384: doc width 683, root height 803, 0 offenders. Long text at 360: 390-character question, 164-character voice name, doc width 360, 0 offenders.
- Motion: 160 ms guidance animation, 4 animations across normal-flow test, 0 live after settle, 0 hidden animations; reduced motion animation count 0, CSS transition `1e-05s`.
- Contrast ratios: ink/paper 15.75, muted/paper 5.92, ink/pale 13.98, muted/pale 5.25, white/dark button 16.10, warn/paper 7.22, ok/paper 6.35, error/paper 7.49, warn/pale 6.41, focus ink/paper 15.75.
- Live static serve on Django `127.0.0.1:8922`: `/static/rc_coach.js` 200, `/static/rc_coach.css` 200, `/` 200; index has no `data-s2="tools"` or `rc_coach.js` (expected 01 gap).
- Python/Django checks: `. \tmp\check.ps1` clean (`manage.py check` 0 issues, seeded 17, SQLite in tmp/test-data).

## 8. Remaining failures, gaps and integration notes

- No test failures in the final suite.
- Integration blocker/gap: branch 01 host (`lab/templates/index.html`, `rc_workspace.js`, `rc_workspace.css`) is not in this branch, so real integration inside the production page was not possible. The module was verified against the explicit test host implementing the S2 contract; 01 must load `rc_coach.css` and classic `rc_coach.js` before `rc_workspace.js` (after `rc_instruments.js`), provide `[data-s2="panel-coach"]` root inside the Practice tools panel, call `mount(root, bridge)` synchronously on first Guide visit, call `update(state)` immediately and on every meaningful broadcast (including hidden modules), and pass the exact bridge/state described in `tmp/S2.md`. The module appends its own `[data-s2="coach"]` child and expects the host to hide the panel and manage tab focus.
- `bridge` validation (`220..4700 Ω`, `50..5000 Hz`), one preview request per settled change, stale invalidation, history updates on save, and "identical ready settings do not request" are host responsibilities; the test host implements them for verification. Actions hide when bridge methods are missing and report `false` returns honestly.
- Real speech synthesis audio events were not exercised (only real voice enumeration/eligibility/UI and mock event lifecycle); forced-colors/high-contrast rendering was implemented in CSS but not visually tested; 01/03/04/05 integrated visuals were not tested here.

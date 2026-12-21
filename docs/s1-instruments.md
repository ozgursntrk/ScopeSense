# Sprint 1 · 03 Instruments — RC schematic + synchronized oscilloscope

Owner: `codex/s1-03-instruments` · scope: `lab/static/rc_instruments.js`,
`lab/static/rc_instruments.css`, `tools/test_s1_instruments.js`, this note.

## What it is

One reusable, self-contained instrument for the verified RC low-pass topology:

- **Left, about 35% on wide hosts** — graphite schematic (`#212327`): AC source V1
  from IN to 0, R1 from IN to OUT, C1 from OUT to 0, one common ground rail with a
  junction dot. Labels (`R1`, `C1`, `V1`, frequency, Vpp) come from the snapshot.
  `IN` and `OUT` are native `<button type="button">` elements placed over their
  nodes, with `aria-pressed`, accessible names, a hollow/filled node mark and
  `onProbe(node)` callbacks. The local note always states the task target
  (`Vpp across C1, OUT to 0`); selecting IN only changes trace emphasis.
- **Right, about 65%** — oscilloscope (`#191b1e`): the actual simultaneous
  `snapshot.drive` (IN) and `snapshot.wave` (OUT) pairs on one shared, symmetric
  voltage scale and one shared time scale. IN is dashed light grey
  (`#d8dce2`), OUT is solid orange (`#ff7847`). IN is painted over OUT so the
  overlap at low frequencies still shows both stroke styles. A draggable time
  cursor with one marker per trace, exact sample readouts, `Play one cycle` /
  `Pause`, and a compact trace legend complete the pane.

No controls owned by 02 (resistance, frequency, reading, check, reset, classic
tab) and no invented telemetry appear here. Values are labelled `Simulated`.

## Public contract

```js
const instrument = window.ScopeInstruments.mount(host, {
  snapshot,                 // preview snapshot: drive, wave, resistance_ohm, capacitance_f, frequency_hz, input_vpp
  probe: 'out',             // 'in' | 'out'; defaults to 'out'
  onProbe: node => {}       // user activation only; never fired by update()
});

instrument.update({ snapshot, probe }); // full snapshot replacement, synchronous
instrument.destroy();                   // idempotent, removes DOM and every listener
```

- `mount()` is synchronous. It replaces the host's children with the component.
- `update({ snapshot, probe })` replaces the snapshot, applies a valid `probe`,
  preserves the cursor sample index (clamped to the new record), keeps DOM
  focus, cancels replay, finishes any running reveal and never replays the
  reveal. Unknown probe values are ignored. An omitted `snapshot` becomes `null`.
- Probe activation updates the component immediately and then calls `onProbe`,
  so the control works whether or not the parent echoes `update()`.
- `destroy()` is safe to call repeatedly; subsequent `update()` calls are
  ignored. It cancels RAF/timers, disconnects the ResizeObserver, removes the
  document `visibilitychange` and `prefers-reduced-motion` listeners, and
  removes the component root.

### Stable hooks

| Hook | Meaning |
| --- | --- |
| `[data-s1="instruments"]` | component root |
| `[data-s1="scope"]` | oscilloscope pane |
| `[data-probe="in"]`, `[data-probe="out"]` | real probe buttons with `aria-pressed` |
| `.rc-plot-wrap` | focusable time-cursor slider (`role="slider"`, `aria-valuemin/max/now/valuetext`) |
| `.rc-play` | replay button (`data-state="idle|playing|paused|done"`) |
| `[data-ref="cursor"]` | cursor group with `data-index`, `data-time-s`, `data-vin`, `data-vout`, `data-cx`, `data-cy-in`, `data-cy-out` |
| root `data-plot-*`, `data-vmax`, `data-tmin`, `data-tmax` | measured plot mapping for QA and tests |
| root `data-data-state` | `ok`, `small`, `empty`, or `invalid` |

All ids are per-instance (`rc-hint-N`), so several hosts can live on one page.

## Data validation and honesty rules

- `drive` and `wave` must both be arrays with at least two finite `[time, volts]`
  pairs, strictly ascending time, matching lengths and matching time axes.
  Nothing is synthesized from `input_vpp` / `output_vpp`; scalars are rejected.
- Missing arrays, scalars, single samples and empty arrays show `No waveform
  data` / `Not enough samples`, an unlabelled graticule, zero line, muted readouts
  (`—`), a disabled Play button and `role="img"` on the empty plot. Schematic
  labels still show whatever valid metadata the snapshot contains.
- Malformed, non-finite, unsorted or mismatched records show `Waveform data
  unavailable` with a short reason and no traces.
- Records shorter than the 128-pair contract are still valid data: they are
  drawn as straight segments between the real samples only, flagged
  `Simulated · limited data (N samples)` and `Limited data`, and replay covers
  the available record. `128` samples switches back to the normal view.
- Invalid data never leaves a stale trace, readout or running replay behind.

## Plot calibration

- SVG `viewBox` equals the measured CSS pixel box, so 1 user unit = 1 CSS pixel
  and geometry stays crisp at any DPR or zoom.
- Voltage domain is symmetric around 0 V, chosen from
  `niceCeil(1.08 × max(|IN|, |OUT|))` (candidates 1, 1.2, 1.5, 2, 2.5, … per
  decade). Both traces share it; there is no per-trace normalization. For the
  2 Vpp fixtures the domain is ±1.2 V with ticks at −1.0, −0.5, 0.0, 0.5, 1.0.
- Time domain is the exact `[t0, t1]` of the samples. Ticks come from
  `niceStep(span / 4)` inside the data range; a tick label is only dropped when
  it would clip the right edge. Units switch between s / ms / µs; axis captions
  are `V` and `Time (unit)`.
- Every sample becomes one path vertex using the same `x(t)` and `y(v)`
  functions as the ticks, cursor markers and hit testing. Coordinates are
  rounded to 0.01 px.
- Empty view: symmetric ±1.2 V graticule, zero line, `V` and `Time` captions.

## Motion, cursor and playback

| Behaviour | Detail |
| --- | --- |
| Entry reveal | Once per mount, 520 ms CSS clip-path sweep on the trace group paired with a white sweep edge (`translateX`). Skipped when reduced motion is requested or the document is hidden at mount. Finished immediately by `update()`, probe/plot/play interaction, a document hide, reduced-motion switch, resize, or `destroy()`. Never replayed on slider ticks. |
| Probe emphasis | 160 ms opacity/color transition. Selected trace = 1.0, other trace = 0.62 (still ≥ 3:1 against the scope and readable). Legend dims only to 0.82, readout label and schematic node halo/dot follow the probe. |
| Cursor | Pointer hover (mouse) and drag, touch drag (`touch-action: pan-y`), `←/→/↑/↓` (Shift = 8 samples), `PageUp/PageDown` (10%), `Home/End`. Readouts snap to the nearest real sample; markers sit on the mapped sample points; `aria-valuetext` carries time and both voltages. Pointer focus suppresses the keyboard ring until a key is pressed. |
| Replay | `Play one cycle` requests a RAF sweep over one signal period (`1 / frequency_hz`, clamped to the data range) in 1.8 s. Cursor moves monotonically through real sample indices, never interpolates volts. `Pause` freezes; the same Play button resumes the remaining part. After completion the next Play starts fresh from sample 0. `update()`, pointer grab, hidden tab, reduced motion and `destroy()` stop replay. Completions and pauses are announced through a polite live region. |
| Reduced motion | CSS kills transitions/animations under `@media (prefers-reduced-motion: reduce)`. JS skips the reveal, disables Play with a visible explanation (`Reduced motion is on; playback is off.`) and stops replay when the preference flips. Cursor inspection still works because it is user driven. |

No RAF runs while idle, paused, hidden, reduced or destroyed; the only RAF
chain is the active replay.

## Accessibility and styling

- Real `<button>` probes and play control, native activation, 44 px minimum
  targets, visible `#f6f6f4` focus ring on all controls and the plot slider.
- Readout group, slider with `aria-valuemin/max/now/text`, hidden polite status
  text, dynamic schematic `aria-label` containing the snapshot values.
- Scoped under `.rc-inst`; overrides legacy `button`, `p`, focus and heading
  styles. Tokens fall back to `--s1-scope`, `--s1-in`, `--s1-out`, `--s1-paper`.
- Graphite panels, hairlines, no gradients/shadows/glow, 12 px outer corners,
  6 px controls, Segoe UI text, Consolas only for SI values, ticks and readouts.
- `@media (forced-colors: active)` maps the component to system colours while
  keeping IN dashed and OUT solid, dimmed states at full opacity and selected
  states on `Highlight`.
- Layout is container driven: `rc-stacked` below 1040 px host width,
  `rc-compact` below 460 px. Wide hosts use 35/65 columns and measure about
  350 px high; 390 px viewports get schematic on top, scope below. The
  ResizeObserver recomputes the mapping without touching the cursor index,
  readouts, focus or reveal state.

## Verification

```powershell
. .\tmp\env.ps1
& $node --check lab/static/rc_instruments.js
& $node --check tools/test_s1_instruments.js
& $node tools/test_s1_instruments.js
```

`tools/test_s1_instruments.js` starts a loopback-only static server for this
worktree, opens `tmp/preview.html` in local headless Chrome through Playwright
and writes `tmp/shots/instruments-test-report.json` plus screenshots under
`tmp/shots/`. It covers reveal timing/interruption, exact pixel mapping and
amplitude/phase preservation for all six fixture snapshots, cursor values at
real indices including opposite signs, hover/drag/touch/keyboard, probe
callbacks and timing, replay/pause/interruption/no-idle-RAF, hidden tab,
reduced motion (static and dynamic), update semantics, bad and small data, two
simultaneous hosts, 20 mount/destroy cycles, listener/observer cleanup, resize
from 360 to 1920 px, DPR 2, 200% zoom equivalent, contrast ratios, ARIA state,
forced colours, touch and the 390/768/1366/1920 screenshot matrix.

Fixtures in `tmp/fixture.js` are local ngspice-derived test data; nothing in
the component reads fixtures, network or files.

## Integration recipe (01 / 02)

1. Load `rc_instruments.css` and `rc_instruments.js` with the other Sprint 1
   assets (already listed in the integration agreement).
2. In `rc_workspace.js`, mount into a host element with available width:

   ```js
   const instrument = window.ScopeInstruments.mount(host, {
     snapshot, probe: state.probe,
     onProbe: node => { state.probe = node; instrument.update({ snapshot: state.snapshot, probe: node }); }
   });
   ```

3. On every settled preview reply call
   `instrument.update({ snapshot, probe: state.probe })` and let 02 keep
   ownership of R/f/reading/check UI.
4. On workspace exit call `instrument.destroy()`.
5. The component never saves, fetches or grades; all measurements remain 02/04
   responsibilities.

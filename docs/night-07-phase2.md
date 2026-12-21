# Night 07 Phase 2 — Waveform Recognition, Measurements and Reliability

Branch: `codex/night-07-scope` (Phase 1 commit `de2e070` preserved).
This phase adds general waveform recognition, professional scope-style measurements,
per-measurement reliability, clipping classification and a large deterministic local
synthetic stress benchmark. All results are synthetic evidence, not physical scope
accuracy claims.

## Implemented modules

- `lab/waveform_analysis.py`
  - `WAVEFORM_TYPES`: `sine`, `square`, `triangle`, `sawtooth`, `pwm`,
    `half_wave_rectified`, `full_wave_rectified`, `clipped_sine`, `dc`,
    `noisy_unknown`.
  - `analyze_waveform(t, y, known_zero=True, meta=None)`: frequency refinement,
    harmonic fit, template/harmonic/feature classification, measurements and
    reliability.
  - `analyze_scope_image(raw, options, screen=None)`: extracts a trace from a local
    scope image (including DC traces) and runs `analyze_waveform`.
- `lab/measurement_quality.py`
  - Per-measurement reliability records (`reliable`, `auto_usable`, `confidence`,
    `reason`, `resolution_limited`), clipping assessment and conservative
    combination helpers.
- `lab/trace.py` / `lab/vision.py` integration
  - Existing `trace_image` and `transfer` keys are preserved; new additive fields:
    `clipping`, `measurement_reliability`, `auto_evaluation_eligible`,
    `auto_evaluation_blockers` and trace-level `waveform_type` /
    `waveform_type_confidence` / `waveform_ambiguous`.
  - Clipping is separated into `signal_flat_top` (flat-topped extrema inside the
    graticule, e.g. circuit/signal clipping) and `screen_overflow` (trace reaches
    the display top/bottom); `both` is reported only when interior flat-topping is
    also evidenced.
  - `waveform_analysis` refines sharp triangle/sawtooth/clipped-sine extrema and
    two-level pulse RMS using fitted/level geometry, while preserving direct
    measurements when the fit is weak.
  - `vision.locate` now accepts magenta-only traces, darker saturated trace pixels
    after downsampling, dark-room perspective backgrounds, and avoids treating thin
    grid/trace strokes as a solid side-menu band.

## Recognition method summary

1. Uniform time base; DC detection with pixel-resolution metadata.
2. FFT peak candidate + bounded harmonic least-squares frequency refinement.
3. Harmonic basis fit (fundamental/harmonics, residual noise, band-limited THD).
4. Affine template fits with fundamental-phase alignment and both polarities:
   sine, triangle, sawtooth, square, soft-edge square, PWM duty grid, half/full-wave
   rectified, and clipped-sine clip-fraction grid.
5. Feature checks: flat-top edge dwell on each rail, plateau symmetry/rectangular
   structure, robust sawtooth refit excluding discontinuity columns, clipping
   fraction and periodicity/noise gates.
6. Ambiguity is explicit: `ambiguous`, `alternatives`, `notes`,
   `equivalent_types`; mixtures/noise return `noisy_unknown` with low confidence.
   A 50% duty rectangular pulse is documented as mathematically equivalent to square.

## Measurements and reliability

Returned measurement keys: `vmax`, `vmin`, `vpp`, `rms`, `rms_ac`, `frequency`,
`period`, `duty_cycle`, `rise_time`, `fall_time`, `dc_offset`, `crest_factor`,
`overshoot`, `thd_percent`.

- `dc_offset` and total `rms` require `known_zero=True` (ground reference); otherwise
  they are `None` with `ground_reference_required`. `rms_ac` remains available.
- Rise/fall are computed from 10–90% threshold crossings with linear interpolation.
  If fewer than ~3.5 columns (or fewer than 12 samples/period) make the transition
  unresolvable, values are `None` with `resolution_limited=True`. For ideal
  square/PWM edges, a measured edge shorter than 5% of the period is treated as
  capture/stroke-limited and not reported as a device rise/fall time.
- Each measurement has its own reliability record. Non-auto-usable measurements are
  flagged via `auto_usable=False` and a reason; the overall machine-readable field is
  `auto_evaluation_eligible` plus `auto_evaluation_blockers`. Auto eligibility
  requires unambiguous classification and reliable core measurements; it is false
  for unknown/noisy signals, DC with missing ground reference or severe jitter,
  clipping/overflow, and partial missing trace gaps.
- THD is explicitly band-limited to the harmonic count supported by the trace
  sampling; discontinuous pulses (`square`, `pwm`, `sawtooth`) have
  `thd_percent` marked `resolution_limited=True`, `auto_usable=False` because high
  harmonics are not recoverable from a photo trace.
- The reported `resolution` block includes sample count, time step, samples/period,
  cycles observed and `sample_rate_note`: samples come from a photo/trace grid, not
  a calibrated scope ADC.

## Clipping analysis (Phase 1 `transfer_clipped_input`)

The Phase 1 transfer error is physically expected: an input clipped at an interior
plateau has observed Vpp = 1.4 V instead of the unclipped 2.4 V, and its fundamental
amplitude is reduced, biasing the measured gain by about 3.12 dB. The unclipped
amplitude cannot be recovered from the clipped trace without inventing data. Phase 2
therefore:

- classifies the input as `clipped_sine` / `signal_flat_top`;
- keeps `frequency` reliable and auto-usable in the synthetic case;
- marks `input_vpp` (source amplitude) and `gain` unreliable / not auto-usable with
  explicit clipping reasons;
- marks fundamental `phase` reliable but not auto-usable when distortion/clipping
  is present;
- sets transfer `auto_evaluation_eligible=False` and lists blockers.

Screen overflow (`screen_overflow`) is tracked separately from circuit flat-topping;
both mark amplitude/gain unreliable, while `trace_image` preserves Low confidence and
actionable suggestions.

## Advanced stress benchmark

Tool: `tools/advanced_scope_bench.py` (`--split dev|validation|all`, optional
`--json PATH`, `--limit N`). It generates deterministic local PNG/JPEG frames with
closed-form / high-resolution analytic references independent of the analysis code.
It covers 12 waveform/timebase/duty/clip frequency ranges, amplitudes and Volt/div,
all four trace colours, DC offsets, pixel noise, centreline jitter, blur, coloured
grid text, partial glare, short missing spans, resolutions from 480×384 to 1001×801,
JPEG quality 60–90, slight perspective photos (light and dark backgrounds), flat-top
clipping inside the grid, and screen-boundary overflow. It also includes clean and
clipped-input transfer captures.

### Counts and split

- Total: **360** deterministic scenarios (≥ 250 target)
  - `dev`: 180 (16 per waveform type + 20 transfer reliability)
  - `validation`: 180 (16 per waveform type + 20 transfer reliability; separate
    seeds, frequency choices, frame sizes and parameter grids)
- Results are reported separately for the validation split and combined. Failures
  are listed in `tools/advanced_scope_bench.py` output/JSON; nothing is hidden.

Full run:

```powershell
. .\tmp\env.ps1; & $py tools/advanced_scope_bench.py --split all --json tmp/adv_all.json
```

Observed totals: **358 accepted, 2 rejected, 0 false high-confidence readings**,
total analysis time 17.09 s on the local environment. Both rejections are
`dev_full_wave_rectified_05` and `dev_pwm_05`, where partial glare removed a long
trace section (>0.45 cycle) and the pipeline correctly refused interpolation.

### Validation split: classification, rejection, false-high-confidence and runtime

| Type | n | Reject rate | Classification acc. | Auto-eligible rate | False high-conf. rate | Runtime median / p95 / max ms |
|---|---:|---:|---:|---:|---:|---:|
| sine | 16 | 0.0% | 100.0% | 87.5% | 0.0% | 45.6 / 79.9 / 79.9 |
| square | 16 | 0.0% | 100.0% | 87.5% | 0.0% | 47.1 / 60.1 / 64.5 |
| triangle | 16 | 0.0% | 100.0% | 87.5% | 0.0% | 48.0 / 53.6 / 63.2 |
| sawtooth | 16 | 0.0% | 100.0% | 93.8% | 0.0% | 43.3 / 65.1 / 80.4 |
| pwm | 16 | 0.0% | 100.0% | 93.8% | 0.0% | 37.0 / 72.0 / 74.3 |
| half_wave_rectified | 16 | 0.0% | 100.0% | 87.5% | 0.0% | 39.5 / 59.7 / 60.1 |
| full_wave_rectified | 16 | 0.0% | 100.0% | 81.2% | 0.0% | 49.4 / 54.6 / 64.1 |
| clipped_sine | 16 | 0.0% | 100.0% | 0.0% (source amp. unavailable) | 0.0% | 44.2 / 75.4 / 80.3 |
| dc | 16 | 0.0% | 100.0% | 81.2% (jitter/noise downgraded) | 0.0% | 32.3 / 61.1 / 61.8 |
| noisy_unknown | 16 | 0.0% | 100.0% | 0.0% | 0.0% | 50.6 / 72.1 / 74.8 |
| transfer_clean | 10 | 0.0% | n/a | 100.0% | 0.0% | 120.4 / 127.8 / 130.0 |
| transfer_clipped_signal | 10 | 0.0% | n/a | 0.0% (all flagged) | 0.0% | 121.6 / 126.7 / 128.1 |

Clipped-sine clipping-kind accuracy was **100%** on both circuit flat-top and
screen-overflow scenarios (combined 32/32). All 20 clipped transfer scenarios were
flagged unreliable (gain and input Vpp auto-unusable; frequency reliable).

### Validation split: error summaries (mean / median / p95 / max)

All numeric errors are reported including unreliable/flagged cases; `n` matches
validation accepted counts above. Units: frequency/Vpp/RMS/rise/fall/crest in %;
DC offset in % of Vpp; duty in percentage points; THD in percentage points;
gain in dB; phase in circular degrees.

| Type | Frequency % | Vpp % | RMS % | DC offset %Vpp |
|---|---|---|---|---|
| sine | 0.028 / 0.006 / 0.124 / 0.280 | 0.438 / 0.118 / 1.805 / 1.991 | 0.527 / 0.349 / 1.506 / 1.847 | 0.420 / 0.416 / 0.882 / 0.889 |
| square | 0.134 / 0.066 / 0.490 / 0.577 | 0.692 / 0.358 / 2.438 / 3.150 | 0.602 / 0.284 / 2.022 / 2.178 | 0.590 / 0.573 / 1.016 / 1.210 |
| triangle | 0.019 / 0.006 / 0.065 / 0.102 | 0.306 / 0.185 / 0.816 / 1.588 | 0.668 / 0.544 / 1.345 / 1.586 | 0.442 / 0.472 / 0.683 / 0.791 |
| sawtooth | 0.122 / 0.086 / 0.297 / 0.509 | 0.128 / 0.072 / 0.392 / 0.609 | 0.477 / 0.519 / 0.860 / 1.109 | 0.346 / 0.354 / 0.550 / 0.563 |
| pwm | 0.089 / 0.071 / 0.190 / 0.298 | 0.633 / 0.203 / 2.553 / 2.640 | 1.036 / 0.328 / 3.846 / 7.813 | 0.476 / 0.307 / 1.245 / 2.278 |
| half_wave_rectified | 0.068 / 0.008 / 0.310 / 0.394 | 1.179 / 0.457 / 3.027 / 3.586 | 0.547 / 0.417 / 1.358 / 1.500 | 0.437 / 0.346 / 0.984 / 1.455 |
| full_wave_rectified | 0.033 / 0.011 / 0.139 / 0.213 | 0.946 / 0.950 / 1.235 / 1.314 | 0.325 / 0.222 / 0.865 / 0.937 | 0.299 / 0.280 / 0.826 / 0.931 |
| clipped_sine | 0.039 / 0.007 / 0.175 / 0.176 | 0.535 / 0.343 / 1.397 / 1.474 | 0.485 / 0.492 / 0.766 / 0.787 | 0.533 / 0.530 / 0.591 / 0.600 |
| dc | n/a | n/a | n/a | n/a (absolute error below) |
| noisy_unknown | n/a (refused) | n/a | n/a | n/a |

DC validation absolute errors: `dc_offset_abs_v` mean 0.006 / median 0.003 / p95
0.024 / max 0.029 V; `vmax_abs_v` 0.007 / 0.004 / 0.024 / 0.029 V; `vmin_abs_v`
0.007 / 0.005 / 0.024 / 0.029 V.

| Type | Duty pp | THD pp | Rise % | Fall % | Crest %
|---|---|---|---|---|---|
| sine | 0.612 / 0.610 / 0.766 / 0.782 | 0.992 / 0.987 / 1.272 / 1.361 | 0.890 / 0.336 / 4.069 / 4.174 | 0.998 / 0.572 / 3.138 / 3.663 | 1.765 / 1.580 / 3.927 / 4.552 |
| square | 0.507 / 0.487 / 0.926 / 1.064 | 4.751 / 4.544 / 7.679 / 7.855 | n/a (resolution limited) | n/a | 1.020 / 0.979 / 1.870 / 2.152 |
| triangle | 0.344 / 0.319 / 0.670 / 0.772 | 0.328 / 0.245 / 0.605 / 1.371 | 2.547 / 2.419 / 3.626 / 4.064 | 2.622 / 2.533 / 3.390 / 3.767 | 0.064 / 0.062 / 0.138 / 0.140 |
| sawtooth | 0.594 / 0.555 / 1.096 / 1.382 | 6.055 / 6.005 / 8.484 / 8.978 | 2.972 / 2.990 / 4.182 / 4.653 | n/a (fast edge resolution limited) | 0.184 / 0.173 / 0.322 / 0.392 |
| pwm | 0.555 / 0.463 / 1.208 / 1.784 | 5.172 / 5.347 / 8.159 / 8.588 | n/a (resolution limited) | n/a | 1.973 / 1.259 / 5.642 / 13.367 |
| half_wave_rectified | 0.655 / 0.599 / 0.907 / 1.290 | 1.859 / 1.792 / 2.684 / 3.694 | 2.082 / 1.903 / 5.128 / 6.123 | 2.027 / 1.592 / 5.502 / 7.068 | 0.850 / 0.981 / 1.643 / 1.738 |
| full_wave_rectified | 0.588 / 0.427 / 1.229 / 1.348 | 0.216 / 0.139 / 0.660 / 1.091 | 1.663 / 1.407 / 3.093 / 4.728 | 1.832 / 1.441 / 3.945 / 4.076 | 0.077 / 0.063 / 0.187 / 0.319 |
| clipped_sine | 0.618 / 0.612 / 0.719 / 0.720 | 0.212 / 0.200 / 0.467 / 0.712 | 0.811 / 0.713 / 2.011 / 2.823 | 0.732 / 0.496 / 2.225 / 3.746 | 0.324 / 0.137 / 0.904 / 1.282 |

Transfer validation errors:

| Type | Frequency % | Gain dB | Phase deg |
|---|---|---|---|
| transfer_clean | 0.002 / 0.002 / 0.003 / 0.004 | 0.004 / 0.004 / 0.010 / 0.010 | 0.028 / 0.032 / 0.052 / 0.060 |
| transfer_clipped_signal | 0.008 / 0.001 / 0.036 / 0.048 | 2.934 / 2.934 / 2.977 / 2.985 (flagged unreliable) | 0.154 / 0.065 / 0.605 / 0.969 |

### Combined dev + validation summary

Total 360: 358 accepted, 2 rejected, 0 false high-confidence. Classification accuracy
on accepted waveform scenarios was 100% for every type (all 320 waveform scenarios
were accepted; the two rejections were in full-wave rectified and PWM due long glare
gaps). Selected combined median / p95 / max errors:

- Frequency: sine ≤0.280%, square ≤0.577%, triangle ≤0.240%, sawtooth ≤0.509%, PWM
  ≤0.298%, half-wave ≤0.394%, full-wave ≤0.298%, clipped ≤0.194%.
- Vpp: sine ≤2.79%, square ≤3.93%, triangle ≤4.60%, sawtooth ≤4.43% (median 0.076%),
  PWM ≤4.39%, half-wave ≤3.70%, full-wave ≤2.25%, clipped ≤1.47%.
- RMS: sine ≤2.40%, square ≤2.18%, triangle ≤2.61%, sawtooth ≤1.76%, PWM ≤7.81%
  (the max is a missing-gap/jitter scenario downgraded as partial-gap unreliable),
  half-wave ≤1.50%, full-wave ≤1.32%, clipped ≤1.20%.
- Duty cycle: all types median ≤0.66 pp, max ≤2.01 pp (PWM).
- THD: smooth types median ≤1.93 pp; pulse/sawtooth are band-limited/flagged.
- Rise/fall: smooth types max ≤7.07%; pulse fast edges are `None` with
  `resolution_limited=True` / auto-unusable. Sawtooth slow rise max ≤4.84%; its fast
  fall is withheld as resolution-limited.
- Transfer clean: gain max 0.0144 dB, phase max 0.0879°, frequency max 0.0054%.
- Transfer clipped signal: all 20 flagged unreliable for gain/input Vpp, frequency
  max error 0.048%, phase max error 0.969° (fundamental phase only, auto-unusable).

## Known limitations

- No physical oscilloscope/phone validation was performed in this phase; all numbers
  are synthetic. Photo resolution is not an ADC: rise/fall, overshoot and high-order
  THD are bounded by pixel/stroke resolution and are withheld/flagged accordingly.
- A clipped signal's original unclipped amplitude/gain is not reconstructed; only the
  displayed clipped waveform is measured and the corresponding measurements are
  marked not auto-usable.
- 50% duty PWM and square are mathematically identical; the classifier labels square
  and records the `pwm_50pct` equivalence. Near-boundary duties/very blurred pulses
  can be ambiguous and are reported with `ambiguous=True` and lower confidence.
- Partial gaps >0.10 cycle downgrade amplitude/duty/RMS/THD measurements; gaps
  >0.45 cycle are rejected rather than interpolated. Partial glare caused two long-gap
  rejections in the benchmark.
- DC with strong capture jitter/noise keeps DC classification but marks Vmax/Vmin/Vpp
  unreliable (auto rate 81% on the stress set). DC offset/RMS require `known_zero`.
- Discontinuous pulse/sawtooth THD is a band-limited estimate and not auto-usable;
  high harmonic content beyond the trace resolution cannot be recovered.

## Tests run

- `& $py manage.py test lab.test_vision_pipeline --noinput`
- `& $py manage.py test lab.test_night_scope --noinput`
- `& $py manage.py test lab.test_waveform_analysis --noinput`
- `& $py -m ruff check ...` on all edited Python files
- `& $py tools/advanced_scope_bench.py --split all --json tmp/adv_all.json`
- `& $py tools/night_scope_bench.py --compare ...` (Phase 1 regression check)

Commits: Phase 1 `de2e070`; Phase 2 `eddab7d` (core modules + integration),
`ada96f9` (tests + advanced benchmark), and a documentation commit on the same
branch.

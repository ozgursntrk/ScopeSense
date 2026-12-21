# Night 07 Phase 3 - Advanced Waveforms, Transients and Adversarial Validation

Branch: `codex/night-07-scope` (Phase 1 commit `de2e070` and Phase 2 commits
`eddab7d`, `ada96f9`, `a5914ea` preserved). All evidence below is deterministic
synthetic validation, not a claim of calibration against physical oscilloscopes. No
real-photo reference set was available in this scope, so no real-photo accuracy is
claimed.

## Added and updated modules

- `lab/spectral_analysis.py`
  - `dominant_peaks(t, y)`: Hann-windowed interpolated spectral peaks with amplitudes.
  - `harmonic_spectrum(t, y, f0)`: harmonic vs non-harmonic peak assignment, finite-
    sample fundamental RMS, residual-based THD+N/spectral purity, band-limit metadata.
- `lab/transient_analysis.py`
  - `detect_impulses(t, y)`: curvature-MAD + residual outlier detection with isolated
    peak, neighbour-step and repeating-sibling-pulse guards. It never deletes the raw
    trace silently: it returns cleaned data for analysis, original raw Vpp, robust
    Vpp/levels and transient evidence.
  - `trend_monotonic_fraction`, `fit_exponential`, `settle_time`, `fit_damped`
    (variable projection), `burst_features`, `crossing_frequency_features`,
    `fit_frequency_modulation_cycles`, `fit_am_model`, `fit_residual_tone`,
    `robust_level_crossings` and `pulse_train_analysis`.
  - Crossing clustering is limited to `min(6*dt, 0.06*period)` so noisy chatter is
    grouped without merging the rising/falling crossings around sine/triangle peaks.
  - Narrow pulse-train detection uses hysteresis events plus low/mid/high occupancy
    spread (rectangularity), rejecting triangles/ripples that merely cross a threshold.
- `lab/waveform_analysis.py`
  - Keeps the Phase 2 `WAVEFORM_TYPES` list unchanged (10 types) and adds
    `EXTENDED_WAVEFORM_TYPES` (25 types): `multi_tone`, `amplitude_modulation`,
    `frequency_modulation`, `chirp`, `burst`, `damped_oscillation`, `exponential_rc`,
    `narrow_duty_pwm`, `asymmetric_triangle`, `switching_ripple`,
    `sine_with_harmonic_distortion`, `crossover_distortion`, `slew_rate_limited`,
    `dc_with_ripple`, `non_periodic_transient`.
  - Model fits use harmonic/frequency refinement, residual-tone decomposition,
    parabolic chirp/FM cycle fits, AM model comparison, gated burst envelope,
    narrow-pulse timing, asymmetric triangle, soft-edge square slew, crossover dead
    zone, ripple separation, harmonic distortion vs shape templates, plus
    exponential/damped/non-periodic transients.
  - Multi-tone classification reports the dominant waveform shape (`dominant_waveform`)
    separately from spectral purity, THD+N and non-harmonic components; it is not
    auto-eligible as a pure sine.
  - Impulse/glitch results preserve the measured raw `vpp`/`raw_vpp` and add
    `robust_vpp`, `robust_vmax/vmin`, `impulse_detected`, `transient_evidence` and
    `artifact_vs_physical="ambiguous"`. Amplitude/energy/THD/slew metrics become
    auto-unusable and global auto-evaluation is blocked with
    `impulse_or_transient_ambiguous`. Carrier frequency remains reliable when valid.
  - Advanced measurement fields include `dominant_peaks`, `harmonic_amplitudes`,
    `non_harmonic_components`, `thd_plus_n_percent`, `spectral_purity`, `ripple_rms`,
    `ripple_vpp`, `rc_time_constant`, `settling_time`, `damping_coefficient`,
    `ringing_frequency`, `pulse_width`, `duty_cycle_jitter`, `frequency_drift`,
    `frequency_range`, `slew_rate` (+ positive/negative), `overshoot`, `undershoot`,
    `modulation_frequency`, `modulation_depth`, `frequency_deviation`, `burst_width`.
  - Adaptive specialised finalize branches recompute model-refined measurements only
    when the corresponding model applies; non-applicable metrics remain `None` with
    explicit reliability records.
- `lab/vision.py`
  - Screen-boundary selection now includes border gradient strength, preventing
    JPEG chroma halos/larger background rectangles from displacing the scope graticule
    in perspective captures.

## Per-measurement auto-usable policy

`result["auto_evaluation_policy"]` contains global eligibility, blockers, alias/
sampling/missing-period/overflow flags and a copy of every measurement's reliability.
Key rules:

- **Clipping**: frequency/period remain usable (and auto-usable when sampling and
  noise allow); amplitude/energy/crest/THD/slew are not auto-usable and global
  eligibility is blocked by `clipping_limits_source_measurement`.
- **Impulse/glitch or transient**: raw Vpp/RMS are preserved; amplitude/energy/THD/
  slew are auto-unusable and global eligibility is blocked. A single-sample physical
  pulse is reported as ambiguous rather than removed.
- **Aliasing/undersampling**: `aliasing_risk` and `insufficient_sampling` flags are
  raised from samples/period and cycle coverage; frequency/period are auto-unusable.
- **Missing periods or long trace gaps**: gaps above 0.45 cycles are refused; gaps
  above 0.10 cycles clamp confidence to <=0.64 and block auto evaluation for affected
  time/amplitude/spectral metrics.
- **Noise**: high-frequency noise or noise ratio blocks amplitude, timing, jitter,
  pulse width, ripple and THD auto usability; unknown waveforms are never
  auto-eligible.
- **Screen overflow / no ground reference**: overflow is tracked separately from
  signal flat-topping and blocks amplitude/gain auto usability; DC offset and total
  RMS require `known_zero=True`.
- **Photo/display traces**: pixel-quantised amplitude, energy, timing, duty, THD,
  ripple and slew measurements are reported but marked `resolution_limited=True` and
  `auto_usable=False`; only frequency/period (and steady-state DC offset) can remain
  auto-usable. A burst's `pulse_width` alias is not auto-usable; `burst_width` is.
- **Waveform-family policy**: multi-tone, AM, FM, chirp, burst, damped oscillation,
  exponential RC, harmonic distortion, crossover distortion and non-periodic
  transients block global auto evaluation even when individual measurements (for
  example RC time constant, damping coefficient or modulation frequency) are reliable
  and auto-usable.

## Independent adversarial benchmark

Tool: `tools/scope_adversarial_bench.py` (new, separate from the Phase 2
`tools/night_scope_bench.py` and `tools/advanced_scope_bench.py`, which are untouched).

- **1100 deterministic scenarios**: 25 classes x 22 variants x 2 splits.
  - `dev`: 550 scenarios, seeds 90210..114447.
  - `validation`: 550 scenarios, seeds 115435..139672 (disjoint seeds, separate
    frequency/fs/frame-size grids and random draws).
  - Modes: 800 direct sampled signals, 50 `direct_glitch` (1 per class per split),
    250 rendered scope images (RGB/JPEG, grid, labels, channels, perspective, blur,
    pixel noise, partial glare, occasional gaps).
- Variations include frequency, sampling rate, non-integer cycles, phase, offset,
  amplitude, duty/narrow duty, harmonic amplitudes, modulation index/frequency,
  chirp range, damping/RC constants, ripple shape, clipping level, screen overflow,
  noise, glitch sign/position/amplitude, image dimensions and JPEG quality.
- References are computed from parameters and dense analytic quadrature, never from
  the analyzer. Tolerances and units: relative error for frequency, amplitude/RMS,
  rise/fall, crest, ripple, RC/damping/ringing/settling, pulse width, drift/range/
  deviation, modulation frequency, slew; percentage points for duty cycle, THD,
  THD+N, jitter, overshoot/undershoot; absolute for spectral purity and modulation
  depth. Rendered-image amplitude metrics get a 1.25-pixel-resolution floor. The
  burst reference RMS is computed from the dense analytic gated signal.
- Reports classification accuracy, per-class confusion matrix/confusion counts,
  rejection rate, false high-confidence rate, per-metric and total auto-usable false
  submissions, measurement coverage/auto coverage, MAE/RMSE/p95/max errors and runtime
  median/p95/max. Failures/rejections are listed, never silently dropped.

Commands:

```powershell
. .\tmp\env.ps1
& $py tools/scope_adversarial_bench.py --split dev --json tmp/adv3_dev.json
& $py tools/scope_adversarial_bench.py --split validation --json tmp/adv3_val.json
& $py tools/scope_adversarial_bench.py --split all --json tmp/adv3_all.json
```

## Observed results (final local run, 2026-12-21)

| Split | Scenarios | Accepted / rejected | Reject rate | Classification acc. | False high-conf. | False auto-usable | Coverage | Auto coverage | Glitch detection | Robust-Vpp MAE | Runtime median / p95 / max ms |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| dev | 550 | 541 / 9 | 1.64% | 96.67% | 0.00% (0) | 0.00% (0 / 2883) | 96.35% | 29.33% | 100% | 0.170 | 21.56 / 103.75 / 169.37 |
| validation | 550 | 539 / 11 | 2.00% | 96.10% | 0.00% (0) | 0.00% (0 / 2812) | 96.50% | 29.76% | 100% | 0.084 | 21.30 / 108.24 / 194.28 |
| all | 1100 | 1080 / 20 | 1.82% | 96.39% | 0.00% (0) | 0.00% (0 / 5695) | 96.43% | 29.55% | 100% (50/50) | 0.127 | 21.38 / 105.45 / 191.98 |

All 20 rejections are rendered-image scenarios with a long missing/obscured trace
section; the pipeline refused interpolation (`ValueError`). No non-glitch missing
rows were dropped. Among direct non-glitch signals, zero impulse false triggers were
observed. Across all 1050 non-`direct_glitch` rows, 5 rendered-image rows (2 DC
images, 3 narrow-PWM images) triggered conservative impulse ambiguity from extraction
artifacts; all were flagged ambiguous/auto-ineligible (4 still classified correctly,
1 was already low-confidence `noisy_unknown`).

### Per-class combined results (n=44 each: 2 splits x 22 variants)

| Type | n | Reject | Class acc. | Auto-eligible | False high-conf. | Coverage | Runtime mean / p95 ms |
|---|---:|---:|---:|---:|---:|---:|---|
| sine | 44 | 2.3% | 95.3% | 14.0% | 0.0% | 97.9% | 36.1 / 106.7 |
| square | 44 | 0.0% | 95.5% | 6.8% | 0.0% | 99.7% | 34.0 / 96.2 |
| triangle | 44 | 0.0% | 93.2% | 13.6% | 0.0% | 98.7% | 37.9 / 104.3 |
| sawtooth | 44 | 0.0% | 100.0% | 9.1% | 0.0% | 91.7% | 35.8 / 91.7 |
| pwm | 44 | 2.3% | 93.0% | 16.3% | 0.0% | 99.3% | 34.5 / 99.8 |
| half_wave_rectified | 44 | 2.3% | 100.0% | 2.3% | 0.0% | 100.0% | 37.7 / 107.7 |
| full_wave_rectified | 44 | 0.0% | 97.7% | 6.8% | 0.0% | 99.8% | 36.7 / 111.0 |
| clipped_sine | 44 | 4.5% | 95.2% | 0.0% | 0.0% | 96.0% | 37.4 / 108.0 |
| dc | 44 | 0.0% | 100.0% | 81.8% | 0.0% | 100.0% | 13.4 / 87.4 |
| noisy_unknown | 44 | 0.0% | 93.2% | 0.0% | 0.0% | 100.0% | 43.9 / 103.7 |
| multi_tone | 44 | 2.3% | 100.0% | 0.0% | 0.0% | 100.0% | 36.6 / 97.7 |
| amplitude_modulation | 44 | 2.3% | 100.0% | 0.0% | 0.0% | 100.0% | 35.5 / 100.8 |
| frequency_modulation | 44 | 4.5% | 100.0% | 0.0% | 0.0% | 100.0% | 34.3 / 110.0 |
| chirp | 44 | 4.5% | 100.0% | 0.0% | 0.0% | 100.0% | 36.1 / 106.3 |
| burst | 44 | 2.3% | 97.7% | 0.0% | 0.0% | 99.4% | 34.4 / 84.5 |
| damped_oscillation | 44 | 2.3% | 100.0% | 0.0% | 0.0% | 89.3% | 32.8 / 87.4 |
| exponential_rc | 44 | 0.0% | 100.0% | 0.0% | 0.0% | 89.8% | 33.1 / 68.2 |
| narrow_duty_pwm | 44 | 0.0% | 93.2% | 27.3% | 0.0% | 98.3% | 37.4 / 90.4 |
| asymmetric_triangle | 44 | 4.5% | 100.0% | 9.5% | 0.0% | 97.4% | 36.6 / 98.0 |
| switching_ripple | 44 | 0.0% | 84.1% | 0.0% | 0.0% | 93.2% | 29.5 / 93.7 |
| sine_with_harmonic_distortion | 44 | 0.0% | 97.7% | 0.0% | 0.0% | 100.0% | 35.2 / 96.8 |
| crossover_distortion | 44 | 4.5% | 100.0% | 0.0% | 0.0% | 88.9% | 38.2 / 119.5 |
| slew_rate_limited | 44 | 2.3% | 79.1% | 0.0% | 0.0% | 97.2% | 35.9 / 111.4 |
| dc_with_ripple | 44 | 4.5% | 95.2% | 0.0% | 0.0% | 92.4% | 29.7 / 94.4 |
| non_periodic_transient | 44 | 0.0% | 100.0% | 0.0% | 0.0% | 81.8% | 38.2 / 112.2 |

### Combined measurement errors (accepted rows, including flagged/ambiguous cases)

Units follow the benchmark tolerance modes (relative errors for frequency/amplitude/
timing families; percentage points for duty/THD/jitter family; absolute for spectral
purity/modulation depth). `n` is the number of present applicable measurements.

| Metric | n | MAE | RMSE | p95 | max |
|---|---:|---:|---:|---:|---:|
| frequency | 820 | 0.00296 | 0.0321 | 0.00611 | 0.768 |
| vpp | 988 | 0.0934 | 0.344 | 0.469 | 3.135 |
| rms | 988 | 0.00947 | 0.0232 | 0.0485 | 0.220 |
| rms_ac | 988 | 0.0320 | 0.121 | 0.139 | 1.493 |
| dc_offset | 988 | 0.0105 | 0.0310 | 0.0414 | 0.521 |
| duty_cycle (pp) | 518 | 0.801 | 1.86 | 2.51 | 22.5 |
| rise_time | 222 | 0.0111 | 0.0195 | 0.0364 | 0.114 |
| fall_time | 185 | 0.0127 | 0.0243 | 0.0385 | 0.210 |
| thd_percent (pp) | 561 | 3.79 | 20.1 | 10.1 | 266 |
| thd_plus_n_percent (pp) | 347 | 2.74 | 10.8 | 8.69 | 172 |
| spectral_purity | 348 | 0.0234 | 0.0677 | 0.0831 | 0.769 |
| ripple_rms | 121 | 0.132 | 0.243 | 0.533 | 0.955 |
| ripple_vpp | 121 | 0.516 | 0.839 | 1.91 | 2.78 |
| pulse_width | 203 | 0.0443 | 0.287 | 0.0812 | 3.92 |
| duty_cycle_jitter (pp) | 126 | 0.582 | 1.35 | 3.72 | 5.37 |
| slew_rate | 86 | 0.0340 | 0.103 | 0.242 | 0.489 |
| rc_time_constant | 44 | 0.00614 | 0.0103 | 0.0225 | 0.0407 |
| damping_coefficient | 43 | 0.00792 | 0.0121 | 0.0283 | 0.0332 |
| ringing_frequency | 43 | 0.00132 | 0.00290 | 0.00450 | 0.0159 |
| settling_time | 14 | 0.00587 | 0.0120 | 0.0235 | 0.0407 |
| frequency_drift | 42 | 0.00883 | 0.0149 | 0.0305 | 0.0547 |
| frequency_range | 84 | 0.0113 | 0.0162 | 0.0355 | 0.0547 |
| frequency_deviation | 42 | 0.0133 | 0.0180 | 0.0360 | 0.0413 |
| modulation_frequency | 85 | 0.00380 | 0.00811 | 0.0100 | 0.0581 |
| modulation_depth | 43 | 0.00367 | 0.00788 | 0.0122 | 0.0448 |
| overshoot / undershoot (pp) | 133 each | see JSON | - | - | - |

The large `thd_percent`/`pulse_width`/`ripple_vpp` maxima come from included flagged
or misclassified low-SNR/image stress rows, not from auto-usable outputs (zero false
auto-usable metrics overall; see `tmp/adv3_all.json` for per-row details).

### Confusion highlights and limitations

- All extended modulation/sweep/transient families (`multi_tone`, AM, FM, chirp,
  burst, damped oscillation, exponential RC, asymmetric triangle, crossover
  distortion, non-periodic transient) reached 97.7-100% combined class accuracy.
- `switching_ripple` is 84.1%: at low ripple SNR, ripple vs `dc_with_ripple` vs
  `noisy_unknown` is physically ambiguous and the analyzer reports ambiguity rather
  than high confidence.
- `slew_rate_limited` is 79.1%: finite-edge trapezoids at low edge fraction are
  near-degenerate with flat-topped/clipped sine templates under noise and low
  sampling; near ties are explicitly `ambiguous` with confidence <=0.64, so they do
  not become false high-confidence errors.
- Remaining direct errors are mostly intentional low-sampling stress cases
  (`index=12`, `ambiguous=True`, confidence <=0.64), 2 low-SNR ripple rows, and 1
  glitched harmonic-distortion row. Rendered-image errors are mostly missing-gap
  rejections, high-frequency narrow pulses, or low-resolution blurred traces, again
  marked ambiguous.
- Auto coverage is deliberately conservative (mean measurement auto coverage 29.6%,
  no false auto-usable submissions); DC images are the highest auto-eligible class
  (81.8%, clean steady DC), while photo traces, noisy signals and non-stationary
  families mostly report measurements as reliable-but-not-auto-usable or unreliable.

## Integration notes

- `lab/signals.py`, `lab/views.py`, frontend code, existing benchmark tools
  (`tools/night_scope_bench.py`, `tools/advanced_scope_bench.py`) and agent 08
  CSV/Bode files were not modified.
- Existing `analyze_waveform` / `trace_image` / `transfer` return keys remain
  backward compatible; Phase 3 fields are additive. The Phase 2 test suite and the
  new `lab/test_advanced_scope.py` pass (36 tests across
  `test_waveform_analysis`, `test_advanced_scope`, `test_vision_pipeline`,
  `test_night_scope`), and `ruff` plus `git diff --check` pass locally.
- Views/frontend can later surface `extended waveform type`, `dominant_waveform`,
  `auto_evaluation_policy.per_measurement`, `artifact_vs_physical`,
  `robust_vpp`/`raw_vpp`, and the advanced measurement fields without further
  analyzer changes.

# Phase 2 — Multi-channel CSV, Transfer Analysis, Bode and Theory Validation

Phase 1 (`lab/signals.py` `read_csv(raw)`) is unchanged in contract and remains the
single-channel entry point. Phase 2 adds separate modules:

- `lab/scope_csv.py` — multi-channel CSV parsing and explicit channel selection
- `lab/csv_transfer.py` — two-channel transfer-function analysis
- `lab/experimental_bode.py` — multi-frequency Bode engine and theory comparison
- `tools/csv_transfer_bench.py` — deterministic analytic validation bench

`lab/trace.py`, `lab/vision.py`, views, UI and dependencies were not modified.

## 1. Multi-channel CSV import (`lab/scope_csv.py`)

### API

```python
from lab import scope_csv

data = scope_csv.parse_channels(raw)
print(data.names)                 # ["CH1", "CH2", ...]
print(data.shared_time)           # True for a common time column
print(data.time)                  # shared axis array, or None for separate axes
print(scope_csv.list_channels(data))  # JSON-friendly metadata

pair = data.select_pair("CH1", "CH2")
input_channel, output_channel = pair.input, pair.output
t_in, v_in = input_channel.time, input_channel.voltage
t_out, v_out = output_channel.time, output_channel.voltage

# One-call equivalent; selectors are mandatory and never guessed.
pair = scope_csv.read_channel_pair(raw, "Input", "Output")
```

Supported selectors: exact channel label/name (case-insensitive), aliases such as
`CH1`, `Channel 1`, `ch 1`, `Ch1`, and 0-based integer channel indices. Missing,
unknown, duplicate or same-input/output selections raise `ValueError` with the
available channel list. Aliases:
`parse_channels`, `read_channels`, `read_channel`, `read_channel_pair`,
`select_channels`, `channel_names`, `list_channels`.

### Supported CSV layouts

- `CH1`..`CHn`, `Channel n`, `Input`, `Output`, `Vin`, `Vout` (and common aliases).
- Different units per column from explicit headers (`s/ms/us/µs/μs/ns`,
  `V/mV/uV/µV/μV`) or a separate unit row directly below the header.
- Metadata/device preamble, BOM, UTF-8/UTF-16/cp1252, comma/semicolon/tab,
  quoted fields, decimal comma where unambiguous, scientific notation, index
  columns, trailing repeated headers.
- Shared time axis: one time column and several voltage columns, in any order.
- Explicit separate time axes:
  - multiple time columns associated by tags such as `Time 1`/`Time 2`,
    `CH1 Time`/`CH2 Time`, `Time (CH1)`/`Time (CH2)`, `Input Time`/`Output Time`;
    equal time/channel counts may also be paired in column order;
  - explicit one-channel acquisition blocks with different channel labels
    (`Time,CH1` then `Time,CH2`).
- Missing/blank cells in separate-axis rows are allowed per channel, so
  channels with different sampling rates can be stored in one file.

Conservative safety rules: units are never inferred from magnitude; undetected
units default to seconds/volts; duplicate channel labels, multiple blocks for the
same channel with data, unknown units and headerless 3+ numeric columns raise
clear English `ValueError` messages.

## 2. Transfer-function analysis (`lab/csv_transfer.py`)

```python
from lab import csv_transfer

result = csv_transfer.analyze_csv_transfer(raw, "Input", "Output")
# or low-level arrays:
result = csv_transfer.analyze_transfer(t_in, v_in, t_out, v_out)
# or from ScopeChannel objects:
result = csv_transfer.analyze_channels(pair.input, pair.output)
```

Phase sign convention matches `lab.trace.transfer`:
`dc + s*sin(wt) + c*cos(wt)` → fundamental `s + j*c` → `angle(H_out/H_in)`.
A causal lag is negative phase and positive principal time delay.

Main result fields (JSON-serializable):

- `frequency_hz`, `input_frequency_hz`, `output_frequency_hz`,
  `frequency_mismatch_percent`
- `input_vpp_v`, `output_vpp_v`, `input_rms_v`, `output_rms_v`,
  `input_model_rms_v`, `output_model_rms_v`
- `input_dc_offset_v`, `output_dc_offset_v`, `dc_offset_difference_v`
- `input_fundamental_amplitude_v`, `output_fundamental_amplitude_v`
- `input_thd_percent`, `output_thd_percent`, `thd_percent`
- `gain_linear`, `gain_db`, `phase_deg`, `phase_rad`
- `time_delay_s`, `time_delay_ambiguity_s`, `time_delay_ambiguous`,
  `time_delay_candidates_s`
- `confidence` (0..1), `confidence_label`, `warnings`, `quality`

Algorithm notes:

- FFT (Hann, zero-padding, parabolic peak) provides an initial frequency guess;
  exact-timestamp least-squares refinement and harmonic fitting remove the
  integer-period requirement.
- Each channel is fit on its own timestamps (uniform or non-uniform, different
  sampling rates); one common frequency is used for final gain/phase, while
  both independent frequency estimates are returned.
- DC offsets come from the joint DC+fundamental+harmonic fit, not raw sample
  mean, so partial cycles do not bias the offset.
- `Vpp`/`RMS` use the measured samples (`signals.metrics` convention); model RMS
  is also provided for partial-cycle captures.
- Frequency mismatch above `max_frequency_mismatch` (default 6%) raises
  `ValueError`.
- A single-frequency phase only determines delay modulo one period; the result
  explicitly reports ambiguity and two non-negative candidates.

## 3. Experimental Bode engine (`lab/experimental_bode.py`)

```python
from lab import experimental_bode

bode = experimental_bode.analyze_bode(transfer_results, circuit_type="auto")
bode_from_csv = experimental_bode.analyze_bode_csv(
    [(frequency_hz, raw_csv_bytes), ...], "Input", "Output"
)
payload = json.dumps(bode)       # JSON-ready, including bode["chart"]
```

Input measurements may be transfer-analysis dicts or mappings/tuples with
`frequency_hz`, `gain_db`, `phase_deg`, optional `confidence`/`warnings`.
Duplicate frequencies within `duplicate_tolerance` (relative, default 0.001)
are merged by confidence-weighted linear gain and circular phase mean; conflict
spreads are reported in `duplicates_merged` and warnings.

Outputs:

- `points` and `curve`: gain dB, wrapped phase, unwrapped phase (log-frequency
  axis is flagged in `chart`).
- `chart`: `{x_scale: "log", series: [...], data: [...]}` for frontend plotting.
- `circuit_type`: `lowpass`/`highpass`/`bandpass` (auto or explicit).
- `passband_gain_db`, `cutoff_frequency_hz`, `lower_cutoff_hz`,
  `upper_cutoff_hz`, `cutoff_bracket_hz`, `bandwidth_hz`,
  `center_frequency_hz`, `rolloff_db_per_decade`,
  `low_frequency_rolloff_db_per_decade`,
  `high_frequency_rolloff_db_per_decade`, `rolloff`, `uncertainty`.
- `warnings` and `required_measurements`: when at least three reliable points,
  a passband plateau (for LP/HP) and an actual -3 dB crossing are unavailable,
  cutoff/bandwidth stay `None` instead of being extrapolated or fabricated.
  High-pass bandwidth is reported as `None` (unbounded above). Band-pass
  `cutoff_frequency_hz` is the geometric mean of lower/upper cutoffs.

## 4. Theory vs experiment (`lab/experimental_bode.py`)

```python
comparison = experimental_bode.compare_theory(
    bode, sim["ac"],                  # ngspice AC sweep rows [f, gain_db, phase_deg]
    gain_tolerance_db=1.0,
    phase_tolerance_deg=10.0,
)
```

`simulated` accepts the `ac` list or a full simulation dict containing `"ac"`.
Simulation gain/phase (phase unwrapped) are interpolated with shape-preserving
PCHIP on log10(frequency). Measured points outside the simulated frequency
range are flagged as `out_of_range`, are not extrapolated, and are excluded
from metrics. Low-confidence/unreliable points are flagged in
`unreliable_points` and per-point `reasons`.

Results include per-point gain/phase deviation and tolerance status, plus
`gain_mae_db`, `gain_rmse_db`, `phase_mae_deg`, `phase_rmse_deg`,
max deviations, `cutoff` / `cutoff_deviation_percent` / bandwidth deviations,
`measurement_tolerance`, `within_tolerance`, `overall_status` (`pass`/`fail`/
`insufficient`) and `warnings`. Aliases: `build_bode`, `compare_bode_to_theory`,
`theory_vs_experiment`.

## 5. Mathematical validation bench

Command (from repository root, after `. .\tmp\env.ps1`):

```powershell
& $py tools/csv_transfer_bench.py --output tmp/bench.json
```

Deterministic seed `20261221`; **530 measurement combinations** total
(265 noise-free + 265 noisy). Independent analytic equations from component
values are used for RC low-pass, RC high-pass, series RLC band-pass, inverting
amplifier, non-inverting amplifier, inverting integrator and inverting
differentiator. Each case is written as a multi-channel CSV with varying units,
delimiters, decimal commas, metadata, swapped columns, BOM and shared or
separate time axes, then parsed and analyzed through the public pipeline.
Filters use 25 log-spaced points per sweep (3 parameter sets each); other
circuits use 5 frequencies with 2 parameter sets. Noise is deterministic
Gaussian with sigma = 0.3% of input amplitude.

Final results (`n=265` per condition, 0 failed measurements, 9/9 sweep feature
extractions per condition, 0 wrong auto circuit types, 0 missing cutoff or
bandwidth):

| Metric | Condition | n | Mean | Median | p95 | Max |
|---|---|---:|---:|---:|---:|---:|
| frequency error (Hz) | noise-free | 265 | 5.738e-06 | 3.382e-07 | 1.790e-05 | 4.192e-04 |
| frequency error (%) | noise-free | 265 | 1.375e-07 | 6.257e-08 | 4.586e-07 | 7.240e-07 |
| gain error (dB) | noise-free | 265 | 2.276e-09 | 9.374e-10 | 1.146e-08 | 1.721e-08 |
| phase error (deg) | noise-free | 265 | 2.793e-08 | 2.381e-09 | 1.359e-07 | 2.907e-07 |
| cutoff error (%) | noise-free | 9 | 0.1329 | 0.1991 | 0.1995 | 0.1995 |
| bandwidth error (%) | noise-free | 6 | 1.144 | 0.936 | 2.335 | 2.373 |
| RLC lower cutoff error (%) | noise-free | 3 | 0.459 | 0.509 | 0.537 | 0.540 |
| RLC upper cutoff error (%) | noise-free | 3 | 0.457 | 0.506 | 0.534 | 0.537 |
| frequency error (Hz) | noisy | 265 | 0.03884 | 0.003409 | 0.2070 | 1.956 |
| frequency error (%) | noisy | 265 | 9.424e-04 | 6.521e-04 | 2.741e-03 | 5.675e-03 |
| gain error (dB) | noisy | 265 | 0.01335 | 0.003292 | 0.06506 | 0.1382 |
| phase error (deg) | noisy | 265 | 0.08378 | 0.02352 | 0.4053 | 1.021 |
| cutoff error (%) | noisy | 9 | 0.1373 | 0.1423 | 0.2612 | 0.2688 |
| bandwidth error (%) | noisy | 6 | 1.082 | 0.970 | 2.205 | 2.249 |
| RLC lower cutoff error (%) | noisy | 3 | 0.435 | 0.473 | 0.511 | 0.515 |
| RLC upper cutoff error (%) | noisy | 3 | 0.438 | 0.486 | 0.494 | 0.495 |

DC offset error: noise-free mean 2.51e-10 V, max 1.89e-09 V; noisy mean
1.45e-04 V, p95 3.63e-04 V, max 6.22e-04 V. Confidence mean 1.0 (noise-free)
and 0.924 (noisy). Per-circuit statistics and failure/missing counters are
included in the JSON output; no successful-only filtering is done.

## Limitations

- Units must be explicit in headers/unit rows; magnitude-based inference is
  intentionally absent. Unsupported explicit units are rejected.
- Multi-channel selection is always explicit; ambiguous duplicate labels or
  blocks for the same channel are rejected.
- Transfer time delay is inherently ambiguous modulo one period at a single
  frequency; use the reported candidates and frequency sweep phase unwrapping.
- Bode cutoff/bandwidth need a real bracketed -3 dB crossing and a sufficiently
  sampled passband plateau; otherwise they are `None` with required follow-up
  measurements. Phase unwrapping assumes adjacent frequency points are closer
  than 180 degrees.
- Theory comparison interpolates only inside the simulated sweep range and
  does not extrapolate.
- Validation circuits are ideal linear analytic models; probe loading,
  oscilloscope bandwidth limits, nonlinear distortion and quantization are
  outside the bench scope.

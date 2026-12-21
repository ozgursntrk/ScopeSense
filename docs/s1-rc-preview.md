# Sprint 1 · Read-only RC preview service

`POST /api/labs/<int:pk>/rc-preview/` returns one complete, read-only snapshot of the reviewed
single-pole RC low-pass practice lab for a requested resistor value and drive frequency. It uses
the existing SPICE parser and real `SpiceRunner` on a temporary copy of the authoritative netlist;
nothing is persisted and no client-supplied netlist, answer, tolerance or identity is trusted.

## Request and response

Body: JSON object with exactly `resistance_ohm` (number, 220..4700 inclusive), `frequency_hz`
(number, 50..5000 inclusive) and optional `reading_vpp` (`null`/omitted for a preview, or a finite
number 0..100 for a check). Booleans, strings, null settings, non-finite values and extra keys are
rejected with a 400 and a safe `detail` string.

Success responses always have the same flat shape with SI units:

| Field | Meaning |
| --- | --- |
| `resistance_ohm`, `frequency_hz`, `capacitance_f` | echo of the requested R/f and the validated nominal C (100 nF) |
| `input_vpp` | fixed 2.0 Vpp simulated drive (1 V peak sine, zero DC) |
| `output_vpp`, `rms_v` | peak-to-peak and total RMS computed from the settled simulated OUT transient samples |
| `gain_db`, `phase_deg` | ngspice AC magnitude/phase at the drive frequency |
| `cutoff_hz` | `1 / (2πRC)` computed from the requested R and validated C |
| `input_band`, `output_band` | inclusive ±5% compatibility bands `[0.95·v, 1.05·v]` |
| `suggested_hz` | lowest separating candidate frequency, or `null` |
| `reading_vpp`, `verdict` | echoed reading and compatibility statement |
| `drive`, `wave` | simulated IN/OUT pairs `[time_s, volts]`, 1024 sorted, finite, phase-aligned points each |

## Authorization and authoritative scope

The endpoint is authenticated (existing JWT/DRF defaults) and student-only. It resolves the lab
through `views.allowed(user)`, then explicitly requires a published, unarchived (`config.archived`
false), ungrouped standalone lab with no section links, no submitted session for the current student,
`practice` mode, `allow_exploration` true and `results_released` true. Staff, exams (locked or
released), assignment children, archived/draft/foreign/invisible labs and disabled exploration are
denied before any simulator or analytic calculation runs. A requested `showcase_key`, title, file
name or database ID is never used.

Topology is validated from `lab.netlist`, `lab.config` and `lab.readings`:

- exactly one voltage source, one resistor and one capacitor (no extra parts or directives);
- `V` between the input node and ground `0`, DC value 0, nominal 1 V peak sine drive (config
  amplitude 1, frequency 1000 Hz, waveform sine);
- `R` in series from the input node to the output node with nominal 1000 Ω;
- `C` from the output node to ground with nominal 100 nF;
- config source/output names must match the parsed nodes; variants are not supported;
- readings must contain `vpp`, `rms`, `gain` and `phase` with 5% tolerance and zero absolute
  allowance (an optional `frequency` reading may carry the legacy 2% tolerance); no frequency or
  setting overrides.

Unsupported values, topologies or readings return 400 with a safe detail string; missing/foreign
resources return 404, policy denials return 403.

## Math, verdicts and next measurement

Closed-form single-pole low-pass relations (with `fc = 1/(2πRC)` and `x = f/fc`):

- `gain_db = -10·log10(1 + x²)`
- `phase_deg = -atan(x)`
- `output_vpp = input_vpp / sqrt(1 + x²)`

The simulated arrays and AC metrics are checked against these closed forms with explicit bounds
(3% Vpp, 1% RMS, 0.05 dB gain, 0.25° phase, fundamental amplitude/phase bounds and residual trace
bounds). Unsettled results, non-finite/unsorted/short traces or results outside the bounds produce
a safe 503 service error instead of an unreliable snapshot.

The ±5% bands are pedagogical compatibility tolerance between a bench reading and the simulation,
not an instrument accuracy specification. An oscilloscope also has scale, probe, bandwidth and
reading errors; a single amplitude reading only says whether it is compatible with the simulated
input or output band. It is never a verdict on physical wiring.

- reading omitted/null → `preview`;
- inside both input and output bands → `inconclusive`;
- inside input band only → `possible_input`;
- inside output band only → `consistent`;
- inside neither → `mismatch`.

When the current input and output bands overlap, `suggested_hz` is the lowest frequency in
`[100, 200, 1000, 2000, 5000]` whose *theoretical* output band is disjoint from the input band for
the requested R, validated C and 2 Vpp source; otherwise it is `null`. For example, 1000 Ω at
100 Hz or 200 Hz gives an inconclusive 2.00 Vpp reading and suggests 1000 Hz; 4700 Ω at 100 Hz
suggests 200 Hz. Every value is computed from R and C, never from a fixed answer table.

## Temporary simulation and performance

Each valid request rebuilds a temporary netlist string with the requested R value, runs
`SpiceRunner().run(...)` once (source `V1`, output node, amplitude 1 V peak, requested frequency,
sine) and computes everything else in-process. There is no write to `Session`, `Measurement`,
`Experiment` or any other model, and no `get_or_create`. The response includes traces, bands,
metrics and guidance in one call, so rapid setting changes need exactly one POST per settled change
and no follow-up requests.

Measured on this isolated worktree with real ngspice behind a local `runserver` on
`127.0.0.1:8894` (student JWT for the seeded student; not a latency guarantee):

- warm-up request: 163.2 ms
- 36 sequential preview requests (12 settings × 3): min 137.7 ms, median 146.6 ms, mean 148.3 ms,
  p95 164.8 ms, max 169.3 ms
- 12-request rapid burst with fresh connections: 2030.7 ms total, median 169.2 ms, max 177.3 ms

## Integration notes

`scope/urls.py` registers `api/labs/<int:pk>/rc-preview/` before the generic
`api/labs/<int:pk>/<str:action>/` route. The client sends the agreed JSON body through the existing
API helper and reads the flat response. Saving a reading remains the existing
`POST /api/labs/{id}/measure/` path; this endpoint never saves or grades.

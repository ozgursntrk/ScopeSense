# Night 04 — Phase 5 notes

## 1. Bode integration compatibility (`lab/solver_bridge.py`, `lab/linear_ac.py`)

The existing AC API (`solve_ac_linear` / `sweep_ac_linear` returning
`frequencies_hz`, `gains_db`, `phases_deg`, `points`, ...) is unchanged.

`ac_sweep_to_bode(sweep, *, allow_ill_conditioned=False)` is a separate
conservative conversion function for the Experimental Bode engine contract
(inspected read-only from committed `lab/experimental_bode.py` at `70dd7c8`,
whose `_extract_simulation` accepts either a mapping with
`frequency_hz`/`gain_db`/`phase_deg` arrays or `[frequency, gain_db, phase_deg]`
rows):

- For a complete finite, positive, unique, strictly increasing sweep it
  returns `ok=True`, `complete=True`, `simulation={frequency_hz, gain_db,
  phase_deg}`, `rows`, and top-level arrays; `simulation`/`rows` are accepted
  by the Bode engine contract.
- Failed frequency points (`status != "solved"`), numerical errors,
  zero-magnitude points, undefined/near-zero phase, missing gain/phase, and
  ill-conditioned solved points (unless explicitly opted in) are reported in
  `excluded_points` with explicit reasons (`failed_frequency_point`,
  `numerical_instability`, `zero_magnitude`, `undefined_phase`,
  `missing_gain`, `ill_conditioned`, ...) and `missing_indices`.
- Any exclusion makes `complete=False`, withholds top-level interpolator
  arrays and sets `simulation=None`; `bode_rows_from_ac_sweep(..., strict)`
  raises `ValueError` rather than returning a partial table. Missing points are
  never interpolated or fabricated. `allow_ill_conditioned=True` includes
  finite ill-conditioned points with warnings, but does not hide other gaps.
- `ac_result_to_bode_point(result)` exposes the same per-point diagnostics.
- Aliases: `bode_from_ac_sweep`, `bode_simulation_from_ac_sweep`,
  `convert_ac_sweep_to_bode`, `ac_sweep_to_bode_rows`; wrappers are also
  available from `lab.linear_ac`.

## 2. Independent linear transient solver (`lab/linear_transient.py`)

`solve_linear_transient(net="", *, rows=None, ...)` (aliases
`solve_transient`, `transient_solve`, `solve_transient_linear`,
`transient_analysis`) is a standalone time-domain MNA engine (ngspice remains
the reference simulator).

Supported elements: linear R (including exact zero-ohm branch constraints), C,
L, independent V/I sources, linear VCVS E, and ideal shorts. Supported source
waveforms (netlist text or structured dict):

- **DC**: numeric value, `DC value`; constant.
- **STEP**: `STEP(v1 v2 [delay [rise]])`; initial left-limit used for DC
  initialization, linear finite rise supported.
- **PULSE**: `PULSE(v1 v2 [td [tr [tf [pw [per]]]]])`; finite edges, plateau,
  fall, optional periodic repetition.
- **SIN/SINE**: `SIN(vo va freq [delay [theta [phase_deg]]])`; offset,
  amplitude, phase, frequency, optional delay/damping.
- **PWL**: `PWL(t0 v0 t1 v1 ...)` with strictly increasing times.

Algorithms and physical state handling:

- Backward Euler (`be`/`backward_euler`) and trapezoidal (`trap`/`trapezoidal`)
  companion models for C and L. Capacitor voltage and inductor current are the
  dynamic state; trapezoidal startup uses one backward-Euler step for each
  fixed/adaptive run to avoid startup ringing. Zero-ohm links and VCVS outputs
  are exact branch constraints.
- DC operating-point initialization solves the network with C open, L as 0 V
  short and sources at their initial values, then performs a constrained
  initial algebraic check. `initialization="dc"` is default; `"ic"` and
  `"zero"` are supported.
- Initial conditions accept `initial_conditions={"capacitors": {...},
  "inductors": {...}, "nodes": {...}}` or flat component/node keys
  (`{"C1": 2.0}`, `{"out": 2.0}`, `{"L1": 0.01}`). Node constraints can derive
  a capacitor state when both plates are constrained (ground counts as 0 V).
- Conflicting ideal initial conditions (e.g. an ideal 5 V source across a
  capacitor with a 0 V initial state, or two conflicting voltage sources) are
  detected by rank/residual checks and return `status="inconsistent"` with no
  fabricated waveform. An ideal source step directly across an ideal capacitor
  (impulsive-current/voltage-discontinuity conflict) is rejected explicitly as
  `ideal_source_capacitor_conflict`; a finite-rise source across the capacitor
  is accepted. A rank-deficient initial system is accepted only when the
  nullspace leaves every node voltage fixed (non-unique auxiliary branch
  currents are reported as a warning); floating nodes remain
  `underdetermined`.
- Optional adaptive step-doubling (`adaptive=True`, `rtol`, `atol`,
  `min_step`, `max_step`) with source breakpoint limiting, error rejection,
  growth/shrink control, and explicit resource-limit errors. Fixed runs accept
  `time_points` or `dt`/`t_stop`; uniform grids reuse matrices per step.
- Resource control: `max_steps`, `max_points`; explicit time grids/steps over
  budget return `status="resource_limit"`; automatic timestep coarsening is
  warned rather than allocating unbounded samples.

Outputs (all JSON-safe with `allow_nan=False` verification): time points,
time-domain `node_voltages`, per-element `branch_currents`/`element_currents`,
`capacitor_voltages/currents`, `inductor_currents/voltages`,
`instantaneous_power`, total power, stored energy, `output_voltage`, KCL
residuals/max, KVL branch residuals/max, state continuity step jumps, energy
summary (`source_delivered_energy_j`, `resistor_energy_j`,
`stored_energy_change_j`, `energy_balance_residual_j`,
`energy_balance_relative_error`), convergence/step conditions, source
waveform summaries and circuit summary.

Nonlinear D/Q/M devices and unsupported source functions (e.g. `EXP`) return
`status="unsupported"`, `supported=False`, with no waveform; they are never
linearized. ngspice remains untouched as the primary simulator.

## 3. Engineering metrics (`lab/transient_metrics.py`)

`compute_transient_metrics(result, ...)`, `analyze_waveform(time, values, ...)`
and individual helpers provide:

- RC / RL first-order time constants (63.2% crossing on monotonic first-order
  step responses only; classified from circuit counts/caller kind);
- rise time (10-90%) and fall time (10-90%), required transition and settling
  tolerance gating;
- settling time (default 2% band, requires an observed settled tail);
- peak overshoot percent, damping ratio from positive step overshoot
  (`-ln(OS)/sqrt(pi^2+ln^2(OS))`) and ringing frequency from alternating
  final-level crossings, only for oscillatory step responses;
- steady-state value/error when a `reference_final` is supplied, only for
  non-periodic DC/step responses;
- energy balance residual and relative conservation error from the transient
  result.

Pure DC, steady-state sine, and mixed sine/step excitations return `None` with
explicit reasons for step-specific metrics. Pulse responses compute rise/fall
relative to the pulse excursion and return `None` for time constant/overshoot/
damping/ringing; no metric is back-filled from circuit parameters.

## 4. Cross-engine consistency (`lab/solver_bridge.py`)

- `measure_sine_phasor` fits `dc + A cos(wt) + B sin(wt)` with the AC phasor
  convention `Re{V exp(jwt)} = A - jB`, reporting fit residual, cycles,
  conditioning, sample count and warnings. `source_sine_phasor` derives the
  steady-state phasor of a `SIN` source (`phase - 90 deg` convention) and
  rejects damped/frequency-mismatched sources.
- `compare_ac_transient_sine` divides the measured output phasor by the source
  phasor and compares measured transfer magnitude/phase against the AC solver
  result (phase skipped only below the configured magnitude floor).
- `compare_dc_transient_steady_state` compares the transient tail average
  against the DC solver node/differential voltage.
- Phase-4 Bode conversion remains available from this module.

Tests verify on the same RC circuit: transient step tail matches DC, transient
sine steady-state gain/phase matches the complex AC solver, and the transient
step waveform matches local ngspice. Benchmark diagnostics quantify:

- RC timestep convergence: backward-Euler observed orders ~0.94-0.99,
  trapezoidal ~1.78-1.94 (approaching 1 and 2).
- Stiff single-pole coarse-step probe (`dt = 10*tau`): trapezoidal produces
  long-lived ringing (late max error `0.0898`, 82 late sign changes) while
  backward Euler damps it (late max error `3.1e-5`); this is documented as a
  trapezoidal ringing limitation, not hidden.
- Underdamped RLC numerical damping probe (zeta=0.3, 8 steps/period):
  backward-Euler measures `22.19%` overshoot vs analytic `37.23%`
  (15.04% error); trapezoidal measures `36.10%` (1.13% error).
- Stiff coarse two-stage transient has bounded output error, with first-step
  BE startup error reported honestly for fast internal nodes.

## 5. Deterministic validation benchmark (`tools/transient_validation_bench.py`)

- Default **1200 deterministic variations** (seed `20261223`, 12 families,
  100 each): `rc_charge_discharge`, `rl_step_response`, `rlc_underdamped`,
  `rlc_overdamped`, `rlc_critical`, `cascaded_rc`, `loaded_filter`,
  `pulse_response`, `sine_steady_state`, `controlled_source`,
  `random_passive_network`, `stiff_circuit`. Random node names, component
  values, drive magnitudes/phases, topologies and deterministic per-variation
  RNG streams; both BE and trapezoidal (plus adaptive subset) are exercised.
- Analytical references are independent closed-form ODE/modal solutions
  (first-order exponential/PWL solutions, second-order under/over/critical
  step response, exact two-state cascaded RC eigenvalues, steady-state
  first-order sine response including natural transient, controlled-source
  closed-loop gain + load pole, random passive Thevenin reductions); the
  solver is never used to construct reference errors.
- Processing is streamed in configurable chunks (`--chunk-size`, default 64)
  with bounded arrays and per-variation point budgets; every variation has a
  fixed bounded grid or bounded adaptive run. No uncontrolled high-frequency
  sample allocation occurs; resource-limit events are tracked in the report.
- Reports voltage/current MAE, RMSE, max errors (pooled, normalized, and
  per-variation distributions), KCL/KVL residuals, energy balance relative
  error, RC/RL/controlled/loaded time constant relative errors, underdamped
  overshoot/damping/ringing errors, sine magnitude/phase errors, independent
  AC cross-engine errors, ngspice representative errors, and numerical
  diagnostics (convergence, stiff ringing, BE damping).
- **120 representative circuits** (deterministic stratified subset, >=100)
  run against real local ngspice transient (`tran`, `numdgt=12`, wrdata node
  voltages). ngspice adaptive timepoints are linearly interpolated onto the
  solver time grid for comparison only; no missing solver/analytic points are
  filled.

Latest full run (`python tools/transient_validation_bench.py`, 25.9 s, exit 0):

- 1200/1200 variations solved (0 failures; 141 BE, 1059 trapezoidal, 13
  adaptive); 315,254 time samples.
- Voltage pooled MAE `8.14e-4`, RMSE `3.48e-3`, max `0.0921`; normalized
  pooled MAE `2.91e-4`, RMSE `9.13e-4`, max `0.0115`.
- Current pooled MAE `7.71e-6 A`, RMSE `7.20e-5 A`, max `5.61e-3 A`;
  normalized pooled max `0.0871`.
- KCL max residual `1.89e-12`; KVL max residual `1.22e-11`; energy balance
  relative error max `0.0163`, mean `0.00183`.
- Time constant relative error (n=500, no missing): max `0.0187`, mean
  `0.00270`, p95 `0.0167`. Underdamped overshoot abs error max `0.763%`, mean
  `0.158%`; damping ratio abs error max `0.00353`; ringing frequency relative
  error max `0.00200`. Overdamped/critical measured overshoot `0.0%`.
- Sine magnitude abs error max `4.40e-4`, mean `1.56e-4`; phase error max
  `0.0667 deg`, mean `0.0133 deg`; AC cross-engine errors match (same measured
  phasors compared to independent analytic and AC MNA transfer functions).
- ngspice representative comparison: **120/120 successful**, 0 failures;
  solver vs ngspice voltage MAE mean `1.24e-3`, RMSE mean `1.72e-3`, max
  `0.0411` (normalized max `0.0108`); current MAE mean `5.89e-6 A`, max
  `1.48e-4 A` (normalized max `0.0780`); analytic vs ngspice voltage max
  `0.00482`.

## 6. Tests and commands

- Added `lab/test_solver_bridge.py` and `lab/test_linear_transient.py`:
  Bode conversion contract/aliases, incomplete/zero/undefined/ill-conditioned
  diagnostics and strict rows, sine phasor fitting/source convention,
  DC/AC/transient/ngspice cross-engine checks, transient elements/sources/
  methods/IC/conflicts/unsupported/JSON/resource limits, metrics gating and
  synthetic/full-result metrics, benchmark determinism/smoke.
- Focused tests: `manage.py test lab.test_solver_bridge
  lab.test_linear_transient --noinput` -> 20 tests OK.
- Full suite: `manage.py test lab --noinput` -> 313 tests OK (~63 s).
- `manage.py check` -> no issues; ruff on all changed Python files -> clean.
- Full benchmark default -> 1200 variations, 120/120 ngspice matches above.

## Limitations

- Linear steady-state transient R/C/L/V/I/E only; nonlinear devices,
  switches, dependent current sources, CCVS/CCCS, and non-ideal op-amps are
  explicitly unsupported. No transient noise, device parasitics, or
  temperature models.
- Ideal-source discontinuities across ideal storage elements are rejected as
  ill-posed impulses; circuits needing impulse behavior should add resistance/
  inductance or finite source edges. Initial algebraic systems with redundant
  ideal constraints report non-unique auxiliary currents as warnings.
- Backward Euler has significant numerical damping for oscillatory/stiff
  modes; trapezoidal is accurate for smooth dynamics but can ring on very
  stiff coarse steps (documented in diagnostics). Adaptive step-doubling is
  bounded by `max_steps`/`max_points`/`min_step` and reports resource limits
  rather than unbounded sampling.
- ngspice comparison uses a deterministic 120-circuit stratified subset, not
  all 1200 variations, and linearly aligns ngspice's adaptive timepoints to
  the solver grid.
- No internet/API use, new packages, push/merge, or modifications to
  `spice.py`, views/frontend, or other agents' files.

# Night 04 — Phase 4 notes

## 1. Strict linear solver input validation (`lab/linear_mna.py`)

`validate_linear_input(net, rows=None, allow_complex_sources=False)` is shared
by the DC and AC solvers.  Row-list validation is strict and never repairs,
drops or coerces malformed input into a solvable circuit:

- **Invalid (`status="invalid"`, `supported=False`)**: non-iterable/malformed
  row collections, non-triple rows, `None` rows, invalid component IDs,
  duplicate IDs (case-insensitive), non-list/tuple node collections, empty or
  malformed node names, wrong pin counts for known element types, zero-node
  rows, missing ground, more than 45 components, NaN/infinity values, complex
  values on non-source elements, and invalid types/booleans.
- **Unsupported (`status="unsupported"`, `supported=False`)**: nonlinear
  D/Q/M devices (explicitly never linearized), unknown element kinds, missing
  values/markers (`?`, empty, `None` on linear elements), non-numeric linear
  values, negative resistances, and non-positive C/L values.  A nonlinear
  device with a missing model/value is invalid rather than silently skipped.
- Valid rows are accepted case-insensitively for component IDs; node names and
  component IDs are normalized internally.  No invalid input reaches the MNA
  matrix assembly, and invalid/unsupported results carry empty
  `node_voltages`/`branch_currents` plus structured `issues`/`reasons`.

The DC solver remains backward compatible with previous valid circuits and
still exposes its conductance/constraint matrices, ranks, branch currents, KCL
and power balance.

## 2. Independent complex AC MNA solver (`lab/linear_ac.py`)

`lab/linear_ac.py` implements a separate frequency-domain MNA cross-check
(ngspice remains the reference simulator).  There is no DC result substitution:
the frequency must be a finite positive number, and every result reports
`dc_fallback_used=False`.

Supported linear elements and stamps:

- **R**: real conductance `1/R`; exact zero-ohm resistors use a 0 V branch
  constraint instead of division by zero.
- **C**: complex admittance `jωC` (`ω = 2πf`).
- **L**: complex admittance `1/(jωL) = -j/(ωL)`.
- **Independent V/I sources**: complex nodal/branch excitation.  With an
  explicit selected `source` and no configured amplitude, a nonzero source row
  value is used, otherwise unit amplitude; other independent sources are zeroed
  (DC supplies become AC ground/open).  Explicit `source_phasors` override
  individual sources.
- **Linear VCVS E**: ideal branch constraint
  `V(out)-V(ref) = gain * (V(plus)-V(minus))`; gain must be real numeric.
- Nonlinear D/Q/M are rejected as `unsupported`.

Public API:

- `solve_ac_linear(net="", frequency=None, *, rows=None, config=None,
  source=None, output=None, source_phasors=None, include_input_impedance=True,
  rank_tolerance=1e-8, phase_magnitude_floor=1e-12,
  condition_threshold=1e12)`.
- `sweep_ac_linear(...)`: explicit frequency lists or logarithmic sweeps
  (`f_start`, `f_stop`, `points` or `points_per_decade`).
- Aliases: `solve_ac`, `ac_solve`, `solve_linear_ac`, `sweep_ac`, `ac_sweep`.
- Helper `phasor_to_complex` converts the JSON phasor dictionaries back to
  Python complex numbers.

Reported quantities:

- Complex node voltages and element/branch currents as JSON-safe phasor dicts
  `{real, imag, magnitude, phase_deg}`.  Phase is set to `None` when magnitude
  is below `phase_magnitude_floor` (thresholding meaningless near-zero phasors).
- Output voltage, transfer function (relative to the selected input phasor),
  magnitude, gain in dB (`20 log10 |H|`) and phase in degrees.
- Input impedance across the selected source/port via a test current source
  with independent sources zeroed and the selected source removed; reports
  resistance/reactance alongside phasor magnitude and phase.
- Complex power for every element using peak phasors:
  `S = 0.5 * V * conj(I)`, total complex power, power-balance residual, and
  per-node complex KCL residuals plus maximum KCL residual.
- Matrix residual norm, relative residual, raw and scaled condition numbers,
  singular values, matrix/augmented rank, and unconstrained unknowns for
  underdetermined systems.  Every status (invalid, unsupported, solved,
  inconsistent, underdetermined, numerical error, sweep) is serialisable with
  `json.dumps(..., allow_nan=False)` (non-finite values become `None` or force
  an explicit numerical error).

## 3. Numerical stability and honesty

- Complex MNA matrices with extreme admittance ratios are solved with
  row/column equilibration (`row_scale`, `col_scale`), SVD rank checks on the
  scaled matrix, a scaled solve, and one step of iterative refinement on the
  original system.
- `condition_number` and `scaled_condition_number` are both reported.
  Ill-conditioning above the configured threshold is a numerical warning on a
  `solved` result (`conditions.ill_conditioned=True`,
  `numerical_status="ill_conditioned"`), not a physical-fault status.
- Structural singular systems are separated into `underdetermined` (consistent
  but non-unique, e.g. floating AC subnetwork/missing reference) and
  `inconsistent` (physical conflict such as voltage-source loops or
  current-source cutsets) using rank and scaled relative residual.
- Overflow/underflow in admittance/frequency computation or non-finite solved
  values returns `numerical_error` with an explanatory issue instead of
  emitting NaN/Inf.  Inductor/capacitor extremes, weak reference paths, high-Q
  and near-resonance RLC, and decade-spanning dividers are covered by tests.

## 4. Deterministic AC validation benchmark (`tools/ac_validation_bench.py`)

- Default **1200 deterministic variations** (15 families, 80 each), seeded
  `20261222`, independent per-variation random streams.  `--count` is clamped
  to at least 1000.
- Families: RC/RL low/high-pass filters, series RLC, parallel RLC, band-pass,
  notch, cascaded RC filter, loaded divider, Wien bridge, symmetric Twin-T,
  controlled-source (inverting/non-inverting VCVS) amplifiers, coupled
  feedback network, and random passive R/C/L ladders.
- Independent analytical references use closed-form complex impedances,
  continued-fraction ladder math, and a small closed-form Cramer 3x3 solve for
  Twin-T; the solver is never used to generate its own reference.
- Every variation is solved at 5 deterministic frequencies and compared on
  output magnitude/phase, probe current and KCL residual.  Phase comparisons
  are skipped when either magnitude is below `1e-6` (meaningless phase).
- A deterministic stratified subset (default **120 representative circuits**,
  at least 100 required for the full run) is swept with real local ngspice
  (`ac dec`/`ac lin`, `numdgt=12`), comparing ngspice against the analytic
  reference and the AC solver, plus resonance/notch/ -3 dB cutoff feature
  frequency relative errors via independent analytic bisection and ngspice
  sweep interpolation.
- CLI: `python tools/ac_validation_bench.py [--json] [--seed N] [--count N]
  [--ngspice-samples N]`.

Latest measured result (default full run, exit 0):

- 1200 variations / 15 families, **6000/6000** solver points solved.
- Solver vs analytic errors: magnitude max `1.65e-12`, phase max `2.31e-9°`
  (5773 compared, 227 skipped near zero), current max `9.06e-14 A`, relative
  current max `7.52e-10`, KCL max residual `9.27e-14`.
- ngspice representative comparison: **120/120** circuits successful, 0
  failures, 7352 sweep points; solver vs ngspice magnitude max `2.34e-9`,
  phase max `1.40e-10°` (7347 compared, 5 skipped near zero), current max
  `2.46e-12 A`, KCL max residual `8.89e-16`.
- Feature relative error (solver vs analytic): resonance peak max `2.38e-6`,
  notch minimum max `6.15e-11`, low-pass cutoff max `3.57e-14`, high-pass
  cutoff max `1.57e-15`.  Corresponding ngspice feature errors are limited by
  the finite sweep grid (max `2.34e-4` peak, `1.04e-3` notch, `1.39e-5`
  cutoff).

## 5. Tests and commands

- Added `lab/test_linear_ac.py` and `lab/test_solver_reliability.py`, covering
  strict row validation, all AC element types, transfer/impedance/power/KCL,
  sweeps, source overrides/polarity, zero-ohm links, invalid frequencies/no DC
  fallback, high-Q resonance, extreme scaling, overflow/underflow, floating
  subnetworks, weak references, ill-conditioning vs physical inconsistency,
  JSON safety, and a small real-ngspice benchmark smoke test.
- Focused run: `manage.py test lab.test_solver_reliability lab.test_linear_ac
  lab.test_linear_mna --noinput` -> 32 tests OK.
- Full suite: `manage.py test lab --noinput` -> 293 tests OK.
- `manage.py check` -> no issues; `ruff check` on all changed Python files ->
  all checks passed; full AC benchmark (`--ngspice-samples 120`) -> 120/120 ngspice
  representative circuits successful.

## Limitations

- Only linear R/C/L/V/I/E circuits at a single AC frequency or sweep are
  handled.  Nonlinear devices, transient analysis, dependent current sources,
  CCVS/CCCS, switches, and device parasitics are explicitly out of scope.
- Ideal VCVS/independent-source models are unbounded; extremely ill-conditioned
  systems are reported with warnings rather than silently certified.
- The ngspice comparison is a representative stratified subset (120 circuits),
  not all 1200 variations; ngspice feature-frequency accuracy is bounded by the
  finite sweep resolution and interpolation.
- Phase is intentionally `None` near zero magnitude; downstream code must
  treat absent phase as undefined rather than zero.

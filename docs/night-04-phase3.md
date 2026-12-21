# Night 04 — Phase 3 notes

## 1. General electrical constraint solver (`lab/electrical_constraints.py`)

`analyze_constraints(net, rows=None)` performs conservative DC constraint
analysis independent of ngspice and of the nonlinear device models:

- **Weighted union-find** over ideal voltage-source constraints
  (`pot(p)-pot(n)=value`), ideal-inductor DC shorts (`0 V`) and zero-ohm
  resistor DC shorts (`0 V`). Arbitrary-length loops are checked; consistent
  redundant loops are recorded separately and are not faults. Conflicting
  loops report the implied/required difference, mismatch, polarity, involved
  components/nodes and cause (`voltage_loop`, `zero_ohm_path`,
  `inductor_dc_short`). Inductor conflicts explicitly state that the finding
  is for the DC operating point and that transient/AC behavior differs.
- **DC reference connectivity** over R/L/V and VCVS output-ref plus active
  device terminals, treating capacitors as open and ideal current sources as
  current constraints rather than voltage references. Ungrounded DC islands
  become `floating_subnetwork` findings with nodes/components and capacitor/
  current-source links. Open-collector/open-drain stages are not falsely
  flagged.
- **Current-source cutsets** over supernodes formed by non-current elements.
  Any non-ground supernode with nonzero net boundary current from ideal
  current sources is reported as `current_source_cutset` (KCL impossible).
- Ground-referenced node potential estimates are exposed when the constraint
  component includes node 0.

## 2. Linear DC MNA verifier (`lab/linear_mna.py`)

`solve_linear_dc(net, rows=None)` is an independent Modified Nodal Analysis
checker (ngspice remains the primary simulator):

- Supported linear elements: R (including R=0 as exact 0 V constraint), ideal
  V, ideal I, L (DC short with transient note), C (DC open), and linear VCVS E.
- D/Q/M and missing values are explicitly `status="unsupported"`; they are
  never silently linearized.
- Builds and exposes `G`, `B`, `C`, `A`, `z`; reports matrix/augmented rank,
  singularity, consistency, uniqueness, underdetermination, inconsistent
  systems, unconstrained unknowns, node voltages, all branch currents, per-node
  KCL residuals, element powers and supply/absorbed/power-balance residuals.
- Sign convention: branch currents leave the element's first node into the
  element (resistor current `(Vp - Vn)/R`, matching ngspice `@r[i]`, `i(v)`,
  `i(l)`, `@e[i]`).

## 3. Benchmark honesty (`tools/electrical_mutation_bench.py`)

The original 234 deterministic variations are preserved. Every faulty
variation now carries independent construction-based metadata
(`expected_category`, `expected_components`/`expected_nodes`,
`expected_severity`, physical rationale) validated structurally without calling
the audit engine.

Detection is strict: a finding counts only if its category **and**
component/node location match the expected fault; unrelated warnings are
reported separately and never counted as detections. Reports include fault
presence detection, category correctness, localization correctness, severity
correctness, precision, recall, FPR/FNR per type, with zero-denominator metrics
shown as `N/A`. Latest measured result remains precision=1.000, recall=1.000,
FPR=0.000, category/localization/severity=1.000 on 234 variations (36 controls,
198 faults; reference validation issues 0).

## 4. Independent validation bench (`tools/linear_validation_bench.py`)

- Deterministic random generator (seed `20261221`) produces 560 variations:
  318 valid circuits (302 random linear + 16 consistent redundant constraint
  circuits) and 242 faulty circuits across inconsistent voltage loops,
  conflicting sources, transitive zero-ohm chains, ideal-inductor DC conflicts,
  current-source cutsets and floating subnetworks.
- Uses random connected resistor topologies, varied component values, random
  node names, randomized source orientations/signs, random R/V/I/L/C meshes
  (including occasional linear E), and deterministic faulty constructions.
- Classification accuracy against construction ground truth: 1.0 (560/560).
- Representative valid subset (40 deterministic samples) compared with real
  ngspice DC operating point: 40/40 successful; max node-voltage error
  ~4.5e-11 V, max branch-current error ~4.5e-14 A, max MNA KCL residual
  ~2.7e-17, max MNA power-balance error ~8.9e-16, max ngspice KCL residual
  ~6.3e-14, max ngspice power-balance error ~7.9e-13 (latest run).

## Limitations

- MNA/constraint analysis covers DC linear networks and topological DC
  constraints; nonlinear semiconductor operating points remain delegated to
  ngspice and the heuristic electrical audit.
- Ideal-inductor analysis is explicitly a DC operating point equivalence;
  transient/AC inductor behavior is not modeled here.
- Constraint solver treats active devices as topology islands to avoid false
  floating warnings on valid open-collector/open-drain stages; nonlinear
  operating-region checks rely on the existing heuristic/solver checks.
- Validation bench ground truth comes from construction semantics (KVL/KCL/
  floating rules), not from an external formal solver; ngspice comparison is
  representative, not exhaustive over all 318 valid circuits.

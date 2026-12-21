# Phase 2 semantic extraction

Phase 2 adds deterministic, offline modules that connect component values,
signal-generator settings, experiment variations and measurement requirements
to handout page/figure/table context. Every extracted record carries evidence
metadata and ambiguity flags; nothing in this phase produces expected numeric
answers or grading keys.

## Modules and public entry points

| Module | Purpose | Main entry points |
|---|---|---|
| `lab/document_context.py` | Headings, figures, component tables, cross-page resolution and evidence helpers. | `make_evidence`, `normalize_pages`, `extract_units`, `extract_figure_definitions`, `extract_component_tables`, `resolve_component_values`, `analyze_document` |
| `lab/experiment_semantics.py` | Signal-generator settings and base-circuit + variant changes. | `extract_signal_settings`, `extract_signal_settings_from_text`, `merge_signal_settings`, `extract_experiment_variants`, `extract_variants_from_text` |
| `lab/measurement_requirements.py` | Numeric measurement requirements (13 categories) separated from discussion/comparison/design tasks. | `extract_measurement_requirements`, `extract_requirements_from_text`, `classify_requirement_text` |
| `lab/value_evidence.py` | Shared printed-value parsing and normalization (Phase 1). | `describe_value_token`, `normalize_value`, `parse_component_value` |

The modules accept raw PDF bytes, page-text lists or single text strings where
appropriate. They do not call external APIs, download assets, use an LLM or add
dependencies.

## Evidence contract

Every extracted record contains these fields both at the top level and inside
each item of the `evidence` list:

`source_page`, `source_text`, `figure_ref`, `evidence_type`, `confidence`,
`ambiguity_reason`, `requires_instructor_confirmation`.

Rules applied across the phase:

- Uncertain figure/table/value associations are never auto-applied to the
  resolved component map or to an auto-applicable variant; they remain
  suggestions/conflicts with `requires_instructor_confirmation=True`.
- Page proximity alone is not sufficient for auto-fill. For example, an
  unheaded table next to a single figure becomes a `proximity_suggestion`
  (`confidence=0.55`) instead of an applied value.
- Example/answer tables, student-choice blanks, option/range rows, unit
  mismatches and conflicting duplicate rows stay unapplied and are reported
  with a reason. Duplicate fixed rows with different values inside one table
  no longer use last-row-wins; the table becomes a suggestion with a conflict
  assignment and the components remain unknown.
- JSON serialization is preserved for all results.

## Cross-page component values

`resolve_component_values(pages)` returns the extracted headings, tables,
circuits, component assignments/values, applied associations, suggestions,
conflicts and evidence fields.

Supported context behaviour:

- English and Turkish headings, figure labels (`Figure`, `Fig.`,
  `Şekil`), table headers and scope lines.
- Explicit figure/table references, including references on another page and
  Turkish `Şekil N için ...` tables.
- Component/value tables with optional qualifier rows such as
  `For CS Chi2: 100pF` / `For CD Chi2: 0.022uf`; unqualified rows apply to
  each covered circuit.
- Section/experiment heading matching and disambiguation of repeated figure
  numbers across experiments.
- Inheritance directives such as `Use the component values from Figure 1
  except replace R1 with 22kΩ.` copy resolved values to the target figure and
  apply explicit overrides.
- Conflicts between tables for the same figure leave the affected component
  unfilled and add a conflict record; independent valid components can still
  resolve.

Typical usage:

```python
from pathlib import Path
from lab import document_context as dc

pages = dc.normalize_pages(Path("handout.pdf").read_bytes())
result = dc.resolve_component_values(pages)
for circuit in result["circuits"]:
    print(circuit["figure_ref"], result["component_values"][circuit["key"]])
```

## Signal-generator settings

`extract_signal_settings(source)` and
`extract_signal_settings_from_text(text)` return a list of records, one per
instruction sentence that actually contains a setting. Important fields
include `waveform`, `frequency_hz`, `peak_voltage_v`, `vpp_v`,
`rms_voltage_v`, `unqualified_voltage_v`, `dc_offset_v`, `duty_cycle_percent`,
`phase_deg`, `positive_supply_v`, `negative_supply_v`, `supply_type`,
`source_resistance_ohm`, `source_high_impedance`, `load_resistance_ohm`,
`relative_change`, `explicit_fields` and `derived_fields`.

Behaviour:

- When a waveform is known, supported conversions are performed and recorded
  in `conversion` (sine: `Vrms = Vpeak/sqrt(2)`, symmetric square:
  `Vrms = Vpeak`, triangle: `Vrms = Vpeak/sqrt(3)`); DC offset is stored
  separately.
- When waveform is absent (for example `2 Vrms at 500 Hz`), no crest-factor
  conversion is invented: `peak_voltage_v` and `vpp_v` stay `None`,
  `requires_instructor_confirmation=True` and
  `waveform_unknown_no_crest_factor_conversion` is recorded.
- Dual supplies (`±15 V`, `+12 V and -12 V`, `positive and negative ...`) are
  split into positive/negative fields; `50 Ω` source resistance and `High-Z`
  are separate fields.
- Relative amplitude changes (`Reduce the input amplitude by a factor of ten`,
  `Amplitüdü onda birine düşürün`) are applied statefully to the previous
  amplitude in multi-sentence input and carry factor/verb metadata. A relative
  instruction without a previous amplitude remains unresolved and requests
  confirmation.
- Measurement outputs/prose such as `The measured output is 3.2 Vpp` and
  explanatory circuit prose do not become generator settings. Turkish signal
  wording and dual-supply sentences are supported.

## Experiment variants

`extract_experiment_variants(source)` returns a base-circuit + variant
structure: `base_circuits`, `variants` (`explicit_variants`,
`ambiguous_variants`), `variants_by_base` and the associated document
context. `extract_variants_from_text(text, base_circuit=..., base_values=...,
base_conditions=...)` is the single-base-circuit convenience wrapper.

Each variant records:

- `base_circuit`, `base_figure_ref`, `base_page`, `label`, `source_phrase`.
- `actions`/`changes`: structured component override, short circuit, removal,
  disconnect load, frequency/load condition change, relative amplitude change,
  frequency sweep or amplitude ramp until clipping.
- `component_overrides`, `component_removals`, `condition_changes`,
  `conditions` and `conflicts`.
- `preserved_conditions`, `preserved_fields`, `preserved_components`,
  `preserved_component_constraints`: what remains unchanged from the base
  circuit/conditions.
- `status` (`explicit`, `suggestion`, `ambiguous`), `auto_applicable`,
  `applies_to_simulation`, `requires_instructor_confirmation` and evidence.

Variants are not emitted as duplicate base circuits. Active base circuit
selection follows figure definitions plus construction/procedure anchors such
as `Construct the CS amplifier shown in Figure 1.`, so sequential experiments
with the same designator (`R1`) remain separate. Explicit multi-figure
directive phrases (for example `Compared to Figure 1, replace R1 ... in
Figure 2`) narrow to the target circuit; references that still match more than
one circuit, missing base circuits, conflicting replacement values and
unspecified replacement values are not auto-applicable. The load-bank phrase
`Replace the load resistor, RL, with a 560Ω and a 27kΩ resistor ...` stays a
suggestion rather than guessing an effective load. Turkish replacement and
combined component+frequency instructions are supported.

Variant extraction never computes a circuit response or expected measurement
result; it only records which base plus changes the student is being asked to
test.

## Measurement requirements and tasks

`extract_measurement_requirements(source)` separates numeric requirements
from non-numeric prompts. There are 13 canonical numeric categories in
`REQUIREMENT_CATEGORIES` (`MEASUREMENT_CATEGORIES` alias):

1. `dc_operating_point`
2. `voltage_gain`
3. `current_gain`
4. `power_gain`
5. `input_impedance`
6. `output_impedance`
7. `frequency_response`
8. `output_voltage_swing`
9. `node_voltage`
10. `branch_current`
11. `power`
12. `distortion`
13. `phase`

Each numeric requirement includes `category`, `quantity`, `quantity_label`,
`node`, `unit`, `action`/`actions`, `task_kind` (`numeric_measurement` or
`numeric_calculation`), `conditions`, `conditions_explicit`,
`conditions_inherited`, `figure_ref`, `numeric_result_required`,
`inferred_from_generic_word` and the evidence fields. Default units/quantities
come from `CATEGORY_DEFINITIONS`; explicit unit wording overrides them (for
example `in dB`, `in kΩ`, `mA`, and Turkish `kΩ cinsinden`). Conditions parse
local frequencies, frequency sweeps/ranges, loads and amplitudes, and inherit
the running signal state from earlier setup instructions. Measurement-local
conditions do not leak into later independent requirement sentences.

Context propagation supports colon blocks such as `For the circuit in
Figure 1, measure and record the following:`, `Plot the following:` and
Turkish `Aşağıdakileri ölçün:`; following numbered/dash items inherit the
action, figure and conditions, and may cross a page break. `Plot the
following:` items use `action="plot"`. Ambiguous multi-figure references
produce `figure_ref=None`, `ambiguity_reason="ambiguous_figure_reference"`,
`requires_instructor_confirmation=True` and lower confidence.

Non-numeric prompts are stored separately in `discussion_tasks`,
`comparison_tasks`, `design_tasks`, `report_tasks` and `non_numeric_tasks`
with `task_kind` (`discussion`, `comparison`, `design`, `report`),
`task_kinds`, `related_categories` and `numeric_result_required=False`.
Turkish task wording and descriptive prose rejection are supported. Records
never contain expected answers: `RESULT_LEAK_KEYS` lists forbidden key names
and tests check extracted records recursively for them.

Convenience API:

```python
from lab.measurement_requirements import (
    classify_requirement_text,
    extract_measurement_requirements,
    extract_requirements_from_text,
)

result = extract_requirements_from_text(
    "Measure the voltage gain at 1 kHz with a 10kΩ load."
)
classify_requirement_text("Design an amplifier with a voltage gain of at least 50.")
```

## Benchmark and verification

`tools/semantic_bench.py` is a deterministic offline benchmark containing
223 cases: 191 single-instruction cases (185 unique instruction strings,
English and Turkish) plus 32 synthetic document scenarios (multi-page
handouts, context propagation and figure scoping). Signal, variant,
requirement and document-value suites exercise unit conversions, conflicts,
ambiguity, same designator in different circuits, design/discussion/comparison
questions and wrong-auto-fill abstention.

Run from the worktree root after loading `tmp/env.ps1`:

```powershell
. .\tmp\env.ps1
& $py -m ruff check lab\document_context.py lab\experiment_semantics.py lab\measurement_requirements.py lab\value_evidence.py lab\test_document_context.py lab\test_experiment_semantics.py lab\test_measurement_requirements.py lab\test_night_values.py tools\semantic_bench.py
& $py manage.py test lab.test_document_context lab.test_experiment_semantics lab.test_measurement_requirements lab.test_night_values --noinput
& $py tools\semantic_bench.py --json tmp\semantic_bench.json --md tmp\semantic_bench.md
```

Benchmark metrics are computed separately per suite and overall:

- precision/recall/F1 over extracted claims/fields/tokens/targets;
- `wrong_auto_fill_rate = wrong_auto_fills / auto_fill_attempts` for the
  auto-fill suites (signal settings, variants, document values);
- `abstention_accuracy` over cases/slots expected to be ignored, unresolved or
  require instructor confirmation;
- `figure_association_accuracy` over variant/requirement cases with expected
  figure references (including expected `None` for ambiguous references);
- `attribute_accuracy` for record counts, units, actions, conditions, status,
  confidence flags and ambiguity reasons.

Current synthetic results are 100% overall precision/recall/F1, 0.00% wrong
auto-fill rate, 100% abstention accuracy and 100% figure association accuracy;
the tool reports all threshold checks as passed. The benchmark also executes
all 10 local PDFs under `tmp/input` as smoke/coverage checks and reports
counts, evidence compliance, JSON serializability and leak-free status per PDF
(10/10 ok, evidence-compliant, JSON-serializable and leak-free at this
revision, with 0 exceptions). Real PDF checks intentionally do not embed
handout-specific expected answers.

## Limits and integration notes

- Extraction is deterministic pattern/section logic; OCR-damaged text,
  unlabeled tables and unusual prose paraphrases may abstain rather than guess.
- Proximity-only tables remain suggestions; consumers must not treat
  `suggestions` as auto-applied values.
- Duplicate fixed rows within one table are treated conservatively (table
  suggestion; conflicting component assignment). Tables referencing missing
  figures stay unapplied suggestions.
- Variants remain suggestions when the base circuit is missing/ambiguous, an
  action component cannot be identified, values conflict, or a load
  replacement is not a single unambiguous value.
- Numeric requirement extraction categorizes prompts; it does not compute
  expected values and must not be used to generate an answer key or exam-mode
  numeric outputs.
- The Phase 2 modules are standalone integration points; `lab/vector_engine.py`,
  `lab/local_import.py`, `lab/handout.py`, `lab/experiment_cases.py`,
  `lab/views.py` and frontend files were not modified in this branch.

# Phase 3 semantic scope, sequential state and adversarial benchmark

Phase 3 extends the deterministic, offline semantic layer from Phase 2 with
context-aware instruction scope, consistent confidence/evidence reporting,
electrical-modification semantics, sequential experiment state, a non-mutating
instructor-review bridge and an independent adversarial benchmark. All modules
accept local text/page lists/PDF bytes and never call an LLM, network service or
external API. They describe what a handout asks for; they do not calculate or
store expected numeric answers.

No changes were made to `lab/vector_engine.py`, `lab/local_import.py`,
`lab/handout.py`, `tools/semantic_bench.py`, `docs/night-03-phase2.md`, the
frontend or other agents' files in this branch.

## Modules and public entry points

| Module | Purpose | Main entry points |
|---|---|---|
| `lab/instruction_scope.py` | Clause-level EN/TR/mixed scope, negation, conditionals, preservation, restrictions, warnings, tasks and confidence profiles. | `SCOPE_KINDS`, `analyze_instruction_scope`, `scope_operative_text`, `is_scope_operative`, `canonical_scope_kind`, `extract_scope_constraints` |
| `lab/document_context.py` | Source/heading/figure/table context, value resolution, evidence helpers and confidence consistency. | `make_evidence`, `make_confidence_profile`, `ensure_evidence_fields`, `resolve_component_values`, `analyze_document` |
| `lab/experiment_semantics.py` | Scope-aware signal settings and base-circuit + experiment variants. | `extract_signal_settings`, `extract_signal_settings_from_text`, `merge_signal_settings`, `extract_experiment_variants`, `extract_variants_from_text` |
| `lab/measurement_requirements.py` | Scope-aware numeric requirements (13 categories) and non-numeric tasks. | `classify_requirement_text`, `extract_measurement_requirements`, `extract_requirements_from_text` |
| `lab/experiment_sequence.py` | Electrical-modification schema and ordered experiment state machine. | `ELECTRICAL_MODIFICATION_TYPES`, `SUPPORTING_MODIFICATION_TYPES`, `classify_electrical_modification`, `parse_electrical_modifications`, `analyze_experiment_sequence`, `extract_experiment_sequence`, `analyze_sequence`, `extract_sequence_steps` |
| `lab/semantic_bridge.py` | Non-mutating instructor-review payload adapter. | `build_semantic_payload`, `enrich_semantic_payload`, `build_bridge_payload`, `bridge_local_handout`, `enrich_local_handout`, `semantic_bridge_payload` |
| `tools/semantic_adversarial_bench.py` | Independent deterministic adversarial benchmark and real-PDF smoke checks. | `python tools/semantic_adversarial_bench.py --json ... --md ... --strict` |

## Evidence and confidence contract

Every extracted semantic record carries the shared evidence fields both at the
top level and in each `evidence` list item:

`source_page`, `source_text`, `figure_ref`, `evidence_type`, `confidence`,
`ambiguity_reason`, `requires_instructor_confirmation`.

Confidence is reported with a profile containing `explicit`, `derived`,
`ambiguous`, `conflicting`, `overall` and `method`. `ensure_evidence_fields`
fills missing non-confidence fields from the primary evidence, keeps top-level
`confidence` equal to the primary evidence confidence and ensures
`confidence_profile.overall == confidence`. When a record-level confidence
aggregates several sources, the primary evidence item is synchronized to the
same value rather than exposing two different confidences. This consistency is
applied to document associations, signal records, variants, instructions,
requirements, electrical modifications, sequence steps and bridge suggestions.

## Instruction scope policy

`analyze_instruction_scope(text, page=..., figure_ref=...)` splits EN/TR/mixed
sentences into clauses, keeps local negation/preservation scope instead of
letting one negation poison an unrelated clause, and returns structured clause
records plus a sentence summary. Supported `scope_kind` values are:

`operative`, `prohibition`, `negation`, `conditional`, `exception`, `optional`,
`hypothetical`, `warning`, `historical`, `recommendation`, `comparison`,
`alternative`, `student_selected`, `restriction`, `preservation`,
`expected_reference`, `measured_observation`, `design`, `discussion`,
`condition` and `negative_fragment`.

Core rules:

- Only clauses with `scope_kind="operative"`, `operative=True` and
  `auto_applicable=True` are placed in `auto_applicable_clauses`. Safe signal,
  variant, requirement and electrical extractors consume only these clauses (or
  explicitly modelled non-auto candidate clauses where noted below).
- Prohibitions and negations never produce active configuration changes.
  `Do not replace R1 with 47 kΩ.`, `Do not short C1.`,
  `Do not set the function generator ...` and Turkish
  `R1'i değiştirmeyin.` produce no auto-applicable signal, variant, requirement
  or value change.
- Local compound scope is preserved:
  `Do not change R1, but replace R2 with 10k.` affects only R2, and
  `R1'i değiştirmeden R2'yi 10k yapınız.` affects only R2 while preserving R1.
  Oxford-comma lists such as `Measure rin, rout, gm, av, and VSW` are not split
  as if `, and` introduced another independent clause.
- English and Turkish conditionals (`if`, `when`, `whenever`, `unless`,
  `provided that`, `only if`, `in case`, `assuming that`, trailing conditions,
  `eğer`, `şayet`, `-ırsa/-irse/-yorsa/-olursa` and standalone `ise`) carry
  `conditional=True`, `condition_text`, `condition_polarity` (`if`/`unless`)
  and `auto_applicable=False`, `requires_instructor_confirmation=True`.
  `If desired` is treated as optionality, not a conditional branch. English
  words ending in `-ise` such as `advise` are not mistaken for the Turkish
  suffix `ise`.
- Preservation phrases (`without changing R1`, `keep R1 unchanged`,
  `R1 remains unchanged`, `değiştirmeden`, `sabit kalsın`) are local
  constraints. A preservation-only clause becomes `preservation`; when combined
  with an operative action the target is listed in `preserved_targets` and the
  operative action remains allowed.
- Warnings/notes (`Warning:`, `Caution:`, `Important Note #2:`, `Note:`,
  `Dikkat:`, `Uyarı:`) are non-auto and apply to the complete sentence even
  when the message contains semicolons or contrast connectors. Negation inside
  a warning is reported (`negated=True`) while `auto_applicable` stays false.
- Optional (`may`, `optionally`, `if desired`, `can be ...`, `isteğe bağlı`,
  `yapabilirsiniz`), hypothetical examples, historical observations,
  recommendations, comparison/discussion/design tasks, alternatives,
  student-selected values, exceptions, measured observations and expected
  references never create active configuration changes.
- Minimum/maximum bounds (`do not exceed`, `at most`, `no more than`,
  `limited to`, `not be greater than`, `minimum`, `at least`, `no less than`,
  `en fazla`, `en az`, `aşmayın`, etc.) become `restriction` clauses with
  structured `restriction_bounds` (`bound`, `kind`, `value_text`, `unit`).
  A restriction takes precedence over an otherwise optional-sounding `may be
  used` phrasing.
- Comparison, discussion and design prompts are classified as tasks with
  `auto_applicable=False`; leading discourse markers such as `Finally,`,
  `Also,` and `In particular,` are handled. A task clause is not an automatic
  circuit modification.

Each clause includes `text`, `action_text`, `targets`, `preserved_targets`,
`negated`, `negated_targets`, `conditional`, condition metadata, `optional`,
`hypothetical`, `historical`, `warning`, `recommendation`, `comparison`,
`alternative`, `student_selected`, `restriction`, `restriction_bounds`,
`task_hint`, `operative`, `auto_applicable`,
`requires_instructor_confirmation`, `reason`, `scope_kind`, `confidence`,
`source_page`, `source_text` and `figure_ref`.

## Scope-aware signals, variants and requirements

### Signal generator settings

Signal extraction consumes safe operative clauses. Prohibited, optional,
conditional, hypothetical, warning and restriction sentences do not produce
active signal records. Hyphenated units such as `1-kHz` and `10-mVpp` are
supported. When the waveform is known, deterministic sine/square/triangle
conversions and provenance remain as in Phase 2; when it is unknown, no crest
factor conversion is invented and
`requires_instructor_confirmation=True` is retained. Explicit supplies
(`Vcc`, `Vdd`, `Vee`, dual supplies), source resistance/High-Z, load resistance,
DC offset, phase, duty cycle and relative amplitude changes remain separate
fields.

### Experiment variants

Variant extraction keeps base circuits distinct from variants. Each variant
reports `actions`/`changes`, `component_overrides`, `component_removals`,
`condition_changes`, `conditions`, `preserved_conditions`, preserved
components/targets, conflicts, `status`, `auto_applicable`,
`applies_to_simulation`, scope flags (`scope_kind`, `scope_kinds`, `operative`,
`conditional`, `condition_text`, `condition_polarity`, `alternative`,
`optional`), `confidence_profile` and evidence fields.

Conditional, alternative and student-selected candidates are retained as
non-auto variants (`status="conditional"`, `"alternative"` or `"suggestion"`,
`auto_applicable=False`, `applies_to_simulation=False`,
`requires_instructor_confirmation=True`) with their candidate changes visible
for instructor review. Ambiguous/conflicting variants, missing base circuits
and unspecified replacements remain non-auto; original base values are never
invented. Ambiguous-variant confidence and profile overall remain synchronized
even when no base circuit is identified.

### Measurement requirements and tasks

`extract_measurement_requirements` keeps the 13 canonical numeric categories
(`dc_operating_point`, `voltage_gain`, `current_gain`, `power_gain`,
`input_impedance`, `output_impedance`, `frequency_response`,
`output_voltage_swing`, `node_voltage`, `branch_current`, `power`,
`distortion`, `phase`) and separates non-numeric `discussion`, `comparison`,
`design` and `report` tasks.

Scope integration adds:

- Prohibitions, optional measurements, recommendations, warnings, examples,
  historical/measured/expected statements and other non-operative clauses are
  recorded in `scope_findings` instead of becoming numeric requirements;
  warnings are also exposed in `warnings`.
- Conditional requirements are retained for review with `conditional=True`,
  `auto_applicable=False`, condition text/polarity and lower confidence rather
  than being silently applied.
- Restrictions are exposed in `restrictions` with page/text/figure context.
- Non-numeric tasks remain `numeric_result_required=False`; records never add
  expected answers, solutions or numeric answer keys (`RESULT_LEAK_KEYS`).
- Turkish connector words inside ordinary words (for example `Kutuplama`
  containing `ama`) and Turkish frequency-response suffixes
  (`Frekans yanıtını çizin.`) are handled without false clause splits.

## Electrical modification semantics

`classify_electrical_modification(text, *, page=1, figure_ref=None,
component_names=None, include_non_operative=False)` returns distinct,
evidence-bearing actions. The 13 physical/electrical modification types are:

`remove_component`, `disconnect`, `short_component`, `bypass_capacitor`,
`replace_component`, `parallel_component`, `series_component`,
`reverse_diode_polarity`, `swap_transistor_type`, `change_source_frequency`,
`change_dc_bias`, `apply_load`, `remove_load`.

Two supporting types are also modelled: `set_component_value` and
`connect_component`.

Semantics that must not be conflated:

- `Short C1.` is `short_component` with `physical=True`, `short_circuit=True`,
  `value=None`, `topology_effect="short"` and
  `equivalent_value_is_numeric=False`.
- `Bypass C1.` is `bypass_capacitor` with `value=None`,
  `topology_effect="bypass_capacitor"` and
  `equivalent_value_is_numeric=False`.
- `Set C1 to 0F.` is `set_component_value` with `physical=False`, `value="0"`,
  `short_circuit=False` and component type `capacitor`; it is not a short.
- `Replace R1 with 4.7k.` is a physical `replace_component`; setting a numeric
  value is a separate `set_component_value` action. Passive wording such as
  `R2 is replaced with 4.7k` remains a physical replacement.
- `Increase the frequency by 500 Hz` stores `operation="increase_by"` and
  `delta_hz=500`, while `Increase the frequency to 2 kHz` stores
  `operation="increase_to"`, `to=2000` and `value=2000`. Set, decrease,
  factor/multiply and percent operations are distinct.
- Frequency changes, DC bias changes (`dc_offset_v`, `positive_supply_v`,
  `negative_supply_v`) and `Vcc`/`Vee` dual-supply updates are non-physical
  source parameter actions. Dual-supply sentences produce separate positive and
  negative actions with their own values.
- Load actions are distinct from component actions; `remove_load` retains
  legacy removal/disconnect metadata while remaining one action type.
- Turkish forms (`kısa devre yapın`, `paralel bağlayın`, `ters çevirin`,
  `kaldırın`, `... yapın`, `... ile değiştirin`) map to the same schema.
- Prohibitions produce no default action. Conditional, alternative and
  student-selected candidates are emitted only as non-auto candidates
  (`auto_applicable=False`, `operative=False`, instructor confirmation) and
  never auto-apply. Unresolved actions carry an ambiguity reason and are
  excluded from auto-application.

Every action includes `action_type`, `kind`, `physical`, `component`/`role`,
`value`/`raw_value`, `resolved`, `requires_instructor_confirmation`,
`topology_effect`/operation metadata where relevant, `scope_kind`, `operative`,
`auto_applicable`, `conditional`, `alternative`, `student_selected`,
`preserved_targets`, confidence/profile and evidence fields.

## Sequential experiment state

`analyze_experiment_sequence(source, *, document_result=None,
base_conditions=None, component_names=None)` (aliases
`extract_experiment_sequence`, `analyze_sequence`, `extract_sequence_steps`)
models numbered steps as an ordered state machine.

Returned top-level data includes:

- `original_circuit` and per-circuit `original_circuits`: the base circuit,
  immutable component snapshot and baseline source parameters; marked
  `immutable=True`.
- `steps`: ordered step records. Each step exposes state both at the top level
  and under `state`, including `active_components`, `component_states`,
  `source_parameters`, `inherited_settings`, `changed_settings`,
  `restored_settings`, `preserved_settings`, `preserved_components`,
  `preserved_targets`, `base_circuit`, `electrical_modifications`,
  `measurement_requirements`, `non_numeric_tasks`, `dependencies`,
  `conditional_branches`, `unresolved_actions`, `instructor_confirmation`,
  `requires_instructor_confirmation`, confidence/profile and evidence.
- `final_state`, aggregate requirement/task/dependency/branch/warning/unresolved
  collections and evidence fields.

State rules:

- The original circuit is never mutated. Each step deep-copies the previous
  working state; removing, shorting, bypassing, replacing or disconnecting a
  component in one step does not alter earlier step snapshots or the original
  base.
- Source settings are inherited from the prior step unless changed. Changed
  settings are reported separately from inherited settings.
- Restoring the original frequency/amplitude/configuration restores the
  appropriate original values, records `restored_settings` and resets baseline
  components/sources for the restored configuration.
- Conditionals and alternatives become non-applied `conditional_branches`
  (`kind="conditional_branch"` or `"alternative_branch"`, `applied=False`,
  `auto_applicable=False`, instructor confirmation) with candidate actions,
  requirements and conditions preserved. They do not alter `active_components`
  or source parameters.
- Cross-reference and dependency handling covers repeated step ranges
  (`Repeat steps 2-5.`, `2-3. adımları tekrarlayın.`), repeated measurements,
  `same circuit as before`, prelab-value dependencies (kept unresolved with no
  invented value), figure/table references, `Repeat for each ...` sweeps,
  `Keeping all other parameters constant`, and comparison prompts with
  `previous_results` dependencies. Unresolved actions/dependencies are surfaced
  with confirmation flags.

## Instructor-review semantic bridge

`build_semantic_payload(source=None, *, handout=None, local_handout=None,
graph=None, pages=None, document_result=None, base_conditions=None,
component_names=None)` accepts pages/PDF bytes or a local handout/graph object
and returns `kind="semantic_bridge_payload"` with `schema_version=1`. Aliases
`enrich_semantic_payload`, `build_bridge_payload`, `bridge_local_handout`,
`enrich_local_handout` and `semantic_bridge_payload` return the same contract.

Top-level keys include:

`page_count`, `component_value_suggestions`,
`source_configuration_suggestions`, `experiment_sections`,
`experiment_variants`, `sequential_measurement_steps` (mirrored as
`sequential_steps`), `measurement_requirements`, `non_numeric_tasks`,
`discussion_tasks`, `comparison_tasks`, `design_tasks`, `explicit_warnings`,
`unresolved_dependencies`, `conditional_branches`, `instructor_review`,
`evidence_references`, `evidence_fields`, `source_snapshot`, `counts` and
`expected_answers_included=False`.

Safety/integration properties:

- Inputs are never mutated. `source_snapshot` is a deep-copied, sanitized copy
  with `graph_mutated=False`.
- Every suggestion-like item is marked `auto_applied=False`; the payload is an
  instructor-review artifact, not an automatic mutation of the handout,
  vector graph or simulation.
- Expected-answer/solution/simulation/readings keys are stripped from snapshots
  and outputs (`sanitized_expected_answer_keys` records the forbidden key list).
- `instructor_review` reports `auto_applied_to_source=False`,
  confirmation/unresolved/warning counts and the shared evidence fields.
- Handout-only fallback works when no PDF pages are supplied, preserving
  non-auto configuration/variant suggestions for review.

## Adversarial benchmark

`tools/semantic_adversarial_bench.py` is deterministic, offline and independent
of model output. It contains 1,046 synthetic cases (1,024 single-instruction
text cases and 22 synthetic document/figure cases), 984 unique instruction
texts, 793 unique numeric-normalized instruction texts, 86 pattern families and
EN/TR/mixed coverage (`878` EN, `162` TR, `6` mixed). Families are assigned
whole to development or validation splits (552 development, 494 validation);
no sentence pattern family is split across sets.

Explicit minimal-pair families cover all required contrasts:

| Contrast | Groups | Cases |
|---|---:|---:|
| `Replace / Do not replace` | 4 | 8 |
| `Connect / Disconnect` | 3 | 6 |
| `Increase by / Increase to` | 3 | 6 |
| `Vpeak / Vpp / Vrms` | 3 | 9 |
| `Input / Output` | 3 | 6 |
| `Must / May` | 2 | 4 |
| `Measured / Expected` | 3 | 6 |
| `If / Unless` | 4 | 8 |

The real-local-PDF labelled reference set contains 52 manually annotated
instructions from all 10 local PDFs under `tmp/input` (verified against the
actual extracted unit text and page at runtime). These labels are evaluation
annotations only; they are never imported by, or hardcoded into, the extraction
modules. A separate real-PDF smoke check runs all 10 local PDFs through the
document, signal, variant, requirement, sequence and bridge layers and checks
load, evidence contract, scope safety (conditional branches unapplied and bridge
suggestions non-auto), leak-free output and JSON serialization: 9 checks per PDF.

Run with the local environment:

```powershell
. .\tmp\env.ps1
& $py -m ruff check lab\document_context.py lab\experiment_semantics.py lab\measurement_requirements.py lab\value_evidence.py lab\instruction_scope.py lab\experiment_sequence.py lab\semantic_bridge.py lab\test_document_context.py lab\test_experiment_semantics.py lab\test_measurement_requirements.py lab\test_semantic_bridge.py lab\test_experiment_sequence.py tools\semantic_adversarial_bench.py
& $py manage.py check
& $py manage.py test lab.test_document_context lab.test_experiment_semantics lab.test_measurement_requirements lab.test_experiment_sequence lab.test_semantic_bridge lab.test_night_values --noinput
& $py tools\semantic_adversarial_bench.py --json tmp\adversarial_bench.json --md tmp\adversarial_bench.md --strict
```

Metrics reported in JSON/Markdown:

- precision, recall and F1 over scope/action/signal/requirement/figure claims;
- wrong auto-application rate (`wrong auto-applications / auto-application
  attempts`) plus abstention accuracy on non-auto cases;
- conditional accuracy (detection, polarity and non-auto requirement) and
  negation accuracy (positive/negative controls and prohibition cases);
- figure association accuracy on multi-page synthetic figure/table documents
  (including ambiguous references expecting `figure_ref=None` and confirmation);
- evidence correctness (record- and case-level evidence/confidence/profile
  contract compliance) and exact case accuracy;
- minimal-pair group/case accuracy;
- separate labelled real-reference metrics and separate real-PDF smoke
  compliance accuracy.

Reference results for this Phase 3 revision:

- Development split (552 cases): precision/recall/F1 100%, wrong auto-app 0.00%
  (0/225), conditional 100%, negation 100%, figure association 100%, evidence
  100%, exact 100%.
- Validation split (494 cases): precision/recall/F1 100%, wrong auto-app 0.00%
  (0/291), conditional 100%, negation 100%, figure association 100%, evidence
  100%, exact 100%.
- Synthetic overall (1,046 cases): precision/recall/F1 100%, wrong auto-app
  0.00% (0/516), abstention 100%, conditional 100%, negation 100%, figure
  association 100%, evidence 100%, exact 100%.
- Minimal pairs: 25/25 groups and 53/53 cases correct (100%).
- Real labelled reference (52 instructions): precision 100%, recall 100%, F1
  100%, wrong auto-app 0.00% (0/30), conditional 100%, negation 100%, evidence
  100%, exact 100%, all 52 instruction texts verified against local PDFs.
- Real PDF smoke/compliance: 10/10 PDFs ok, 90/90 checks passed (smoke accuracy
  100%). Smoke accuracy measures deterministic compliance/integrity checks, not
  labelled semantic accuracy.

## Limits and integration notes

- The semantic layer is deterministic pattern/context logic. Highly unusual
  paraphrases, OCR-damaged text, missing base circuits, ambiguous multi-figure
  references and unlabelled tables intentionally abstain or require instructor
  confirmation rather than guessing.
- Real labelled references are a small evaluative sample (52 instructions) and
  the real-PDF smoke checks are compliance checks; neither is a claim of
  open-domain accuracy on arbitrary handouts.
- Conditional, alternative, student-selected, unresolved and ambiguous records
  must remain visible as review items. Consumers must honor `auto_applicable`
  and `auto_applied=False` boundaries and must not treat `suggestions` as
  already-applied values or modifications.
- The bridge is an adapter/integration point; existing `vector_engine`,
  `handout`, `local_import`, views and frontend were intentionally not modified
  in this branch. A future UI integration should render suggestions,
  confirmations, warnings, conditional branches and unresolved dependencies in
  an instructor-review flow.
- No expected numeric answers, grading keys or simulation results are computed
  or emitted by these modules; exam/student flows must keep the extracted
  requirements and evidence separate from answer generation.

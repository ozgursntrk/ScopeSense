# Phase 3 — Persistent raster review drafts, validation and instructor approval

Phase 3 extends the Phase 2 raster review UI with persistent, teacher-owned review
drafts, mandatory backend validation, an explicit approval workflow and a 20-figure
review queue. The existing Phase 1/2 behaviour and the existing lab creation flow
remain unchanged. Nothing is auto-published or auto-graded.

Branch: `codex/night-05-review`

## Persistence model

Migration `lab/migrations/0004_raster_review_drafts.py` adds two models in
`lab/models.py`:

- **`RasterReviewDraft`** — one private draft per instructor, source PDF
  fingerprint, page and figure identity. It stores:
  - `original_figure` and `original_graph`: immutable detected payload copies
    captured at registration.
  - `original_digest`: SHA-256 of the canonical original figure.
  - `edited_graph`: the separate corrected graph, schema
    `scopesense.raster_edit/1`.
  - `revision` (optimistic concurrency base) and `status`.
  - `validation`, `validated_revision`.
  - explicit approval metadata (`approved_by`, `approved_at`,
    `approved_revision`, `approved_payload`).
- **`RasterReviewRevision`** — immutable per-revision snapshots (`number`,
  `kind` = detected/manual/auto/revert, `status`, `edited_graph`, validation
  summary, approval flag, note, timestamps) for history and revert.

Editing or saving never modifies `original_figure` or `original_graph`.

### `edited_graph` contract

```json
{
  "schema": "scopesense.raster_edit/1",
  "components": [
    {
      "original_id": "R1",
      "symbol_index": 1,
      "added": false,
      "id": "R1",
      "kind": "R",
      "type": "resistor",
      "value": "1k",
      "pins": [
        { "label": "Terminal A", "net": "in", "detected": true, "point": [215, 620], "side": "right", "contact_confidence": 0.8 }
      ],
      "confirmations": { "orientation": true, "pin_order": true, "polarity": false },
      "synthetic_box": null
    }
  ],
  "checkConfig": {
    "source": "V1", "output": "out", "frequency": "1000", "amplitude": "1", "waveform": "sine"
  },
  "confirmations": { "ground": false, "junction": false, "reviewed": false },
  "notes": ""
}
```

Components with `original_id: null` / `added: true` represent manually added parts;
removed original components are omitted from `components` and remain visible in
the original graph and difference view. `graph_semantic_signature` compares
component order-independent fields using ordered pin nets only, ignoring pin label
formatting differences between the UI and backend.

## Status workflow

Statuses are exactly the five UI/backend states:

| Status | Meaning |
| --- | --- |
| `incomplete` | Detected graph with no meaningful edits yet |
| `editing` | Saved/local changes differ from the detected graph |
| `validation_required` | Backend validation ran and found issues |
| `ready_for_review` | Fresh backend validation passed |
| `instructor_approved` | Explicit instructor approval recorded for the current revision |

Transitions:

- Register → `incomplete` or `editing` when the submitted draft already differs
  from the detected graph.
- Save (manual/auto) → `editing` (or `incomplete` when restored to the detected
  graph); validation becomes stale and any approval is cleared.
- Validate → `validation_required` or `ready_for_review`.
- Approve → only from `ready_for_review` with fresh validation and explicit flags;
  approval re-runs backend validation before recording the approval.
- Revert → creates a new revision with validation/approval cleared.

Approval is forbidden before validation and re-runs the validator. A successful
SPICE simulation alone is never treated as proof of electrical correctness; the
backend disclaimer is returned with validation and approval responses.

## Backend API

New modules: `lab/raster_review.py` (service/validation/diff/payload),
`lab/raster_views.py` (DRF views), `lab/raster_urls.py` (routes), included from
`scope/urls.py` under `/api/raster/`. All endpoints require an authenticated
instructor (`is_staff`); drafts are owner-scoped.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| POST | `/api/raster/fingerprint/` | SHA-256 of an uploaded PDF (≤ 12 MB) |
| GET/POST | `/api/raster/drafts/` | Owner draft list/filter or idempotent registration |
| GET | `/api/raster/drafts/<pk>/` | Full draft detail (original, edited, validation, diff, revisions) |
| POST | `/api/raster/drafts/<pk>/save/` | Save `edited_graph` with `base_revision` (409 on conflict) |
| POST | `/api/raster/drafts/<pk>/validate/` | Mandatory backend validation + local simulation |
| POST | `/api/raster/drafts/<pk>/approve/` | Explicit approval (`approve: true`, `confirm_reviewed: true`) |
| POST | `/api/raster/drafts/<pk>/revert/` | Revert to an earlier revision as a new revision |
| GET | `/api/raster/drafts/<pk>/revisions/` | Revision summary list |
| GET | `/api/raster/drafts/<pk>/revisions/<number>/` | Immutable revision snapshot |
| GET | `/api/raster/drafts/<pk>/diff/` | Backend original-vs-edited diff (optional revision) |
| GET | `/api/raster/drafts/<pk>/review-payload/` | Approved payload only (409 before approval) |

Save/list responses include the draft detail; conflicts return `409` with
`conflict: true`, `current_revision`, `current_status`, `current_updated` and
`current` detail so a stale tab cannot overwrite silently. List responses include
`items`, `total`, `filtered`, status `counts` and completion progress.

### Validation checks

`validate_edited_graph` verifies, before simulation:

- component IDs/kinds, supported models/values, duplicate IDs and original
  component mapping; added components allowed, deleting unreliable parts allowed;
- all expected pins assigned to valid nets; ground node present; extra pins rejected;
- explicit component confirmations (orientation / pin_order / polarity) when the
  original raster flags or `unsupported_active_symbol` / `uncertain_orientation`
  unknowns require them;
- figure-level confirmations for `ground_contact` (`ground`),
  `ambiguous_pin_junction` (`junction`) and other uncovered unknowns (`reviewed`);
- drive source, output net, frequency, amplitude and waveform;
- SPICE netlist parsing and backend simulation; failures are reported honestly
  (`simulation_failed`, etc.).

Validation returns `ok`, `errors`, `warnings`, the composed `netlist`,
`config`, `simulation_summary`, `checks`, `graph_digest`, `disclaimer` and
`validated_at`.

### Approval payload and lab creation flow

Approval records `approved_by`, `approved_at`, `approved_revision` and stores a
`scopesense.raster_review_payload/1` payload containing the validated netlist,
config, summary, approval metadata, `review_payload` section and an
`assignment_payload` compatible with the existing `POST /api/assignments/create/`
flow. Approval itself creates **no** `Experiment`/`LabAssignment` and publishes
nothing. From the UI, “Create lab draft from approved payload…” calls the normal
assignment creation endpoint explicitly; the resulting lab remains an unpublished
draft and uses the existing publish/approval flow. Practice and exam-mode
assignments created from approved payloads remain unpublished and hidden from
students until explicitly published/released.

## Frontend

`lab/static/raster_review.js`, `lab/static/import.js` and `lab/static/style.css`
were extended with scoped raster-review UI:

- **Persistent review draft panel**: Save to server (new drafts), Save now,
  autosave debounce after edits, save-state indicator (`local`, `saving`, `saved`,
  `conflict`, `error`), status pill, dirty badge and server draft/revision info.
  Validation Required / Ready for review / Instructor approved badges update in
  the figure header, manager and statistics.
- **Backend validation**: Validate draft saves pending local edits first, calls
  the backend validator, renders pass/failure errors, simulation metrics and the
  disclaimer. Approve remains disabled until the current revision is validated and
  Ready for review.
- **Explicit approval**: Approve… opens a confirmation box with an explicit
  checkbox and statement that simulation alone does not prove correctness.
  Approval shows approver/time, payload preview and the explicit lab draft action.
  Editing after approval displays a warning and saving clears approval/revalidation
  state through the backend.
- **Conflicts and retry**: 409 conflicts keep local edits, show server revision
  info and offer “Load latest revision” or “Overwrite with my edits…” (confirmed,
  uses fetched current revision). Save/validation/approval/revert network failures
  preserve local edits, show a contextual error and Retry action. Autosave is
  blocked during conflicts.
- **Comparisons**: Graph view tabs **Original / Edited / Differences** render the
  immutable original graph, current edited graph or combined diff overlay. Added
  (+), changed (~), deleted (DEL / ×) components and changed values/pin
  connections/type/IDs appear with both text signs and distinct colours; the side
  Differences panel lists added, deleted, changed values, changed pin connections,
  changed types/IDs, resolved uncertainties and remaining problems (including
  backend validation errors). Wires, pins, labels and flags stay aligned to the
  page overlay.
- **Confirmations**: per-component orientation/pin-order/polarity checkboxes and
  figure-level ground/junction/reviewed confirmations appear when required.
  Checking them updates the diff's resolved/remaining lists immediately.
- **Revision history & revert**: revision list shows number, kind, status,
  approval flag, note and time; Revert confirms and invokes the backend revert
  endpoint, reloading the snapshot as a new revision.
- **Saved draft library**: “Load saved drafts” fetches the owner's drafts with
  loading/error/retry, supports the manager search/status filters, and opens a
  saved draft (with dirty-leave confirmation) into a fresh review session showing
  Original/Edited graphs, validation and approval state.
- **20-figure manager**: search by title/figure/page/source, status filter,
  Problems only toggle, completion progress bar and counts, clickable queue rows,
  Previous/Next buttons, `/` search focus, `j`/`k` figure navigation, Escape to
  clear search, Ctrl/Cmd+S save, responsive single/two-column queue layouts at
  390/768/1365 px and accessible labels/ARIA states. Unsaved changes and server
  status are reflected per row.

## Security and isolation

- Every endpoint requires authentication and instructor role; students receive
  `403` on all draft/fingerprint endpoints including approve/save/validate/revert,
  and never receive draft data in assignment/lab listings.
- Drafts are owner-scoped: another instructor gets empty lists and `404` on all
  operations on drafts they do not own (including approval); same fingerprint and
  identity creates a separate draft per owner. Unauthenticated requests return
  `401`.
- Student-facing assignment listings/details exclude unpublished practice and exam
  drafts; approved payload transfer creates private drafts only with no
  auto-publish/auto-grading.
- API validation rejects invalid/oversized payloads with `400` without mutation,
  and stale-revision writes with `409`.

## Verification

All Django commands used an isolated `SCOPE_HOME`; no real user database or shared
server was touched. Commands:

- `& $py manage.py check` → no issues
- `& $py manage.py makemigrations --check --dry-run` → no changes detected
- `& $py -m ruff check lab/raster_review.py lab/raster_views.py lab/raster_urls.py lab/test_raster_review.py` → clean
- `& $py manage.py test lab.test_raster_review --noinput` → **98 tests OK**
- `& $py manage.py test lab.test_general_vector lab.test_import_pipeline --noinput` → **38 tests OK**
- `node tools/night_review_test.js` → **22 passed, 0 failed** (existing suite preserved)
- `node tools/night_raster_review_test.js` → **22 passed, 0 failed**:
  - 3 unit tests (coordinates, real payloads, draft/composer)
  - 2 isolated real-server integration tests (Phase 2 previews/resolve + Phase 3 API/browser flow)
  - 17 real-browser tests (9 Phase 2 + 8 Phase 3, against local Chrome/Edge via CDP)
- `node --check` on `lab/static/import.js`, `lab/static/raster_review.js`,
  `tools/night_review_test.js`, `tools/night_raster_review_test.js` → 0

Phase 3 isolated server integration covers: real PDF fingerprint SHA-256, draft
registration/idempotency, immutable originals, broken graph/missing pins validation,
save/autosave/manual revisions, two-tab 409 conflict, explicit approval flags and
idempotency, review payload endpoint gating, transfer to unpublished practice and
exam assignments, student denial and practice/exam leakage checks, two-teacher
isolation and unauthorized approval, revision revert/current no-op, multi-figure
isolation, stopped-server network failure, server restart persistence and retry.
It also runs a **real browser against the isolated localhost server** (no mocked
API): edit output, save, backend validate, explicit approve, use approved payload
to create an unpublished lab draft, navigate/reload into a fresh page context and
reopen the saved approved draft from the library.

### Visual checks

Screenshots are written to ignored `tmp/phase3-shots/` when
`NIGHT_RASTER_SCREENSHOTS=1` is set. Inspected Phase 3 captures include:

- `phase3-compare-differences-1365.png` — diff overlay markers + side comparison panel
- `phase3-manager-20-{390,768,1365}.png` — 20-figure queue, progress/filter/status pills and responsive layouts
- `phase3-live-browser-approved-draft.png` — real-server approved draft panel in the browser
- `phase3-live-browser-approved.png` — unpublished lab draft created from approved payload
- `phase3-live-browser-reopened.png` — reopened saved approved draft after fresh page navigation

## Notes and limitations

- The migration must be applied to a real deployment by the maintainer through the
  normal migration process; this work only migrated isolated test databases.
- The review graph editor intentionally edits components, values, pins/nets,
  confirmations and check config; free wire geometry editing is not introduced.
- Fixture files `tmp/input/raster-3.{json,pdf}` and `raster-5.{json,pdf}` are still
  required by the raster test suite.
- Phase 2 documentation (`docs/night-05-phase2.md`) remains as historical context;
  its “missing backend needs” list is superseded by this phase.

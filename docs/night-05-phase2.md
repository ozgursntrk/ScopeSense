# Phase 2 — Incomplete raster figure review

`lab/static/raster_review.js` consumes the existing `incomplete_figures` payload in the
instructor handout review (`lab/static/import.js`, loaded from `lab/templates/index.html`).
No Python/backend files are changed.

## Payload and coordinate model

Each incomplete figure carries `page`, `title`, `status`, `reason`, `warnings`, `symbols`
(normalized crop `box`, `page_bbox`, `class`, `score`), `wiring` (crop-pixel segments,
junctions, contacts), `crop`, and `graph` (PDF-point components/wires/junctions/labels/nets/
unknowns). `graph.source.coordinate_system` is treated as PDF points bottom-left.

- PDF points -> SVG overlay coordinates: `x' = x`, `y' = page_height - y` (bottom-left to
  top-left inversion).
- PDF boxes: `[x0, y0, x1, y1]` (bottom-left) become SVG rects
  `{x: min(x0,x1), y: height - max(y0,y1), width, height}`.
- Crop pixels (top-left) -> PDF points:
  `x = (crop_pixels[0] + x_crop * crop_size_x / working_size_x) / render_scale_x`,
  `y_pdf = page_height - (crop_pixels[1] + y_crop * crop_size_y / working_size_y) / render_scale_y`,
  then the SVG inversion above. `normalizedBoxToPdf` mirrors this for symbols without
  `page_bbox`.
- The full-page preview (existing `studio/preview` PNG) and SVG overlay live in one
  transformed canvas (`<img>` + absolutely positioned `<svg viewBox="0 0 pageW pageH"
  preserveAspectRatio="none">`). Zoom/pan/fullscreen apply a CSS transform to that shared
  canvas, so overlay and PDF image remain locked together at any viewport width (390, 768,
  1365, 1920 px tested) and during resize/zoom/pan. Initial view fits the figure crop with
  `autoFit`; manual zoom/pan preserves the page center across responsive resizes.

## Viewer and evidence UX

- Incomplete-only payloads (`circuits: []`, `incomplete_figures: [...]`) render a dedicated
  staff-only review section. Status badges read **Incomplete / Review only / Not simulated /
  No auto-grading**; lab-draft actions stay disabled and the copy explicitly says no draft
  was emitted and these figures are not ready for auto-grading.
- Toolbar: Original / Overlay view switch, zoom −/+/Fit page/Figure/Fullscreen, layer
  toggles (Components, Wires, Junctions, Pins, Labels, Review flags), keyboard controls
  (`+`, `-`, `0`, arrows, Escape, Ctrl/Meta+Z/Y when not editing). Pointer drag pans when
  zoomed; pinch zoom works on touch; Ctrl/Meta+wheel zooms around the cursor; double-click
  toggles 2×.
- Overlay shows component bounding boxes, short IDs, wire segments, dot/tee junctions,
  detected pins and extra contacts, graph labels, and uncertainty cues. Uncertain symbols use
  dashed outlines plus a `!` badge and text in tooltip/details (not colour alone). Tooltips
  and click details expose class, score, flags, reported issues, pins, contact sides/scores,
  and wire/junction confidence. Clicking an uncertainty selects its linked component (or
  ground symbol).
- Preview states reuse `imported.pagePreviews` and call the real `studio/preview` endpoint:
  loading with Cancel, escaped error with Retry, missing-evidence state with a local PDF file
  picker (`studio/preview` only; no upload elsewhere), cancelled state, stale-response guard,
  and cache reuse across figures on the same page.

## Manual correction workflow (local draft)

- Selecting a component on the overlay, by keyboard (Enter/Space), or via the accessible
  component selector opens details and the **Local correction** editor:
  - Type select (R/C/L/D/V/I/Q/M/E) automatically updates the SPICE ID prefix and pin slots.
  - Value/model input with type-specific hints; Enter or blur commits.
  - Pin rows show detected/missing state with side and contact score; each pin has a net
    input with datalist of existing nets plus `0` (ground), normalizing `gnd`/`ground` to `0`.
    Invalid net names are marked with `aria-invalid` and inline text.
  - Missing pins from the raster pass are materialized as empty slots so the instructor can
    assign connections without rewriting the netlist from scratch; extra detected contacts
    are shown as hollow squares and listed with a note.
- Undo/Redo (buttons and shortcuts), Reset changes (confirmed, restores detected draft),
  and an **Unsaved local draft** badge. A dirty draft triggers `beforeunload` warning and
  confirmation when leaving/returning to All experiments or closing the review.
- Draft state is keyed per incomplete figure and survives review rerenders; it is cleared
  when the review session closes.
- **Local draft check** composes SPICE rows from corrected components/pins/values and config
  fields (source, output, frequency, amplitude) and calls the existing real
  `studio/resolve` endpoint. It shows loading + Cancel, escaped error + Retry, missing-value
  and rejected-draft states honestly, and on `ok` displays ngspice tiles with explicit text:
  draft only, not saved or approved, auto-grading unavailable, simulation does not verify
  wiring. Any draft edit invalidates/cancels stale results.
- Saving or approving corrected raster drafts is **not** available in the current backend.
  The UI has no save button, states this clearly, and keeps corrections in a local browser
  draft. No `studio/save` or `assignments/create` calls are made for incomplete figures.

## Missing backend needs

1. Emit `incomplete_figures` from the import/status endpoints on this branch (the frontend
   consumes the payload shape found in the real test outputs; the current branch backend does
   not yet produce it).
2. A staff-only endpoint to persist/revision/validate corrected raster drafts (components,
   pins, nets, values, review notes) with unsaved/server state tracking.
3. A workflow endpoint to turn a corrected raster draft into a normal reviewable section or
   lab draft (emit netlist + graph/views + readings/questions) once the instructor confirms
   it; current import outputs `draft_emitted: false` and cannot create a lab draft.
4. Optional server-side validation of corrected graph contacts/unknowns and audit trail for
   `staff_only` / `review_only` figures; `studio/resolve` only validates SPICE-level syntax
   and simulation, not raster graph semantics or auto-grading readiness.
5. If preview rendering resolution ever changes, returning explicit page render pixel size /
   viewBox metadata with preview would make the coordinate contract even more explicit
   (current PNGs are 1198×1550 for 612×792 pt pages and align with the existing metadata).

## Verification

- Existing suite preserved: `tools/night_review_test.js` (22 tests).
- New suite: `tools/night_raster_review_test.js` (13 tests): pure coordinate/model/draft
  checks, real `raster-3.json` / `raster-5.json` samples, real PDF preview integration with
  isolated SQLite + localhost server on a free `127.0.0.1` port (migrate, staff login,
  `studio/preview`, `studio/resolve`, server stopped and temp data removed), browser checks
  at 390/768/1365/1920 px for alignment/zoom/pan/fullscreen/resize, duplicate component IDs
  across figures, preview cancel/retry/stale, editor/type/value/pin edits, undo/redo/reset,
  dirty warnings, and honest local check flows.
- Visual screenshots are written to ignored `tmp/phase2-shots/` when
  `NIGHT_RASTER_SCREENSHOTS=1` is set; real PDF previews were inspected at all four widths
  in the worktree. No downloads, npm packages or shared servers are used.

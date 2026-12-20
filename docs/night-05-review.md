# Instructor wiring review UX (night-05)

`lab/static/import.js` and the review-specific section of `lab/static/style.css`
implement the instructor handout review polish using only existing review payloads.

## Behaviour

- **Evidence vs simulation**: each section shows a neutral evidence panel that separates
  local ngspice simulation from wiring verification. Graphless drafts show a visible
  "No graph inspection evidence" state; empty `graph_issues` says only that the graph
  review reported no warnings, not that the wiring is verified.
- **Actionable issues**: graph issues show their kind, component (or "No component linked"),
  related components, and Locate / Fix pins (or Enter value / Open wiring) actions. Locate
  highlights the component inside the active card, switching from the Original PDF view to
  Reconstructed/Optimized when component geometry is needed. Duplicate component IDs across
  cards are scoped per card and per dialog.
- **Views**: Original PDF, Reconstructed and Optimized remain independent per section.
  Missing previews expose a local file picker (same-document preview only), Retry and Cancel
  with stale-response guards. Cached page previews are reused across view switches.
- **Pin fixes**: the compare dialog accepts either a symbol (mouse/Enter/Space) or an
  accessible component selector. Pin labels match SPICE node order, including the four-node
  E op-amp/controlled-source order (`Output`, `Reference`, `Non-inverting (+)`,
  `Inverting (−)`). Pin edits apply to the current (possibly manually edited) netlist row,
  preserve value/model tokens and all other edited wires, and keep the pin values visible
  if validation or local re-simulation fails. The dialog supports Cancel, Retry, and focus
  restoration; the card textarea keeps the edited wiring on failure or cancel.
- **Local checks**: Apply/Recheck/Propagate show inline busy state with Cancel, inline
  escaped errors with Retry/Dismiss, and per-section request tokens so late responses from
  cancelled or superseded checks are ignored. Manual inputs, open folds, picked state,
  selected view, active issue, text selection/focus and scroll positions are preserved
  across re-checks (including edits typed while a request is in flight). Reordering cards,
  returning from the single editor, saving separate drafts and creating a lab draft keep
  current unsaved card values/title/scroll.
- **Accessibility/escaping**: every payload string is escaped before HTML insertion;
  backend-generated SVG views remain the only raw SVG markup rendered. Review controls use
  native buttons/inputs, roles/live regions, focus-visible styles and keyboard handlers.

## Verification

Run offline checks with Node built-ins (no npm):

```powershell
node --check lab/static/import.js
node tools/night_review_test.js
```

`tools/night_review_test.js` runs unit checks with a mocked DOM context and, when Chrome or
Edge is installed, real local-browser checks through the DevTools protocol against a
`file://` harness (no server, no downloads, no external uploads). It covers 390/768/1365 px,
duplicate IDs across cards, graphless drafts, original preview retry/cancel, edited wires,
pin validation/retry/cancel, stale responses, escaping, focus/selection/scroll preservation,
and reorder/draft workflows. Set `NIGHT_REVIEW_SCREENSHOTS=1` to save local screenshots
under `tmp/night-review-shots/`.

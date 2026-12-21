/* ScopeSense - Sprint 2 - 05 recap
 * Non-module classic script. Exposes exactly one global: window.ScopeRecap = { mount(root, bridge) }.
 * Owns only its own root child [data-s2="recap"]; CSS is scoped under .s2-recap.
 * No fetch, no storage, no DOM reads outside its root, no bridge calls during update.
 */
(function () {
  'use strict';

  var VERDICTS = ['inconclusive', 'possible_input', 'consistent', 'mismatch'];
  var VERDICT_LABEL = {
    inconclusive: 'Fits both bands',
    possible_input: 'Closer to IN',
    consistent: 'Agrees with OUT',
    mismatch: 'Outside both bands'
  };
  var R_MIN = 220;
  var R_MAX = 4700;
  var F_MIN = 50;
  var F_MAX = 5000;
  var READING_MIN = 0;
  var READING_MAX = 100;
  var NOTE_MAX = 280;
  var SVG_NS = 'http://www.w3.org/2000/svg';
  var ICONS = {
    presenter: 'M8 5.5v9l7-4.5z',
    export: 'M6 3.5h5l3 3v10H6zM11 3.5v3h3M8.5 10.2h3M8.5 12.7h3',
    replay: 'M4.4 6.6h6.1a4 4 0 1 1-3.5 5.6M4.4 6.6l2.2-2M4.4 6.6l2.2 2',
    print: 'M6.5 7V3.8h7V7M4 7h12v6h-2.6v3.2h-6.8V13H4zM7.4 13h5.2',
    download: 'M10 3.5v8M6.8 8.7 10 12l3.2-3.3M4.5 15.5h11',
    close: 'M5.5 5.5l9 9M14.5 5.5l-9 9',
    arrowLeft: 'M11.5 4.5 6 10l5.5 5.5M6.3 10H16',
    arrowRight: 'M8.5 4.5 14 10l-5.5 5.5M13.7 10H4'
  };
  var instanceCounter = 0;

  /* Standalone document CSS used by the print window and the downloaded HTML file.
   * Self-contained: no url(), no @import, no remote fonts, no scripts. */
  var SHEET_DOC_CSS = [
    '@page { size: A4; margin: 14mm; }',
    '* { box-sizing: border-box; }',
    'html, body { margin: 0; padding: 0; background: #ffffff; }',
    'body { color: #1b1c1f; font-family: "Segoe UI", "Segoe UI Variable Display", Arial, sans-serif; font-size: 10.5pt; line-height: 1.42; -webkit-print-color-adjust: exact; print-color-adjust: exact; }',
    '.s2-recap-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 12px; width: min(210mm, 100%); margin: 0 auto 12px; padding: 10px 12px; border: 1px solid #d7d7d4; background: #f6f6f4; font-size: 13px; line-height: 1.4; }',
    '.s2-recap-toolbar p { margin: 0; color: #5c5f65; flex: 1 1 240px; }',
    '.s2-recap-toolbar button { appearance: none; -webkit-appearance: none; display: inline-flex; align-items: center; justify-content: center; min-height: 44px; margin: 0; padding: 0 16px; border-radius: 6px; border: 1px solid #202124; background: #202124; color: #ffffff; font: 600 14px "Segoe UI", Arial, sans-serif; cursor: pointer; }',
    '.s2-recap-toolbar button.s2-recap-toolbar-secondary { background: transparent; color: #1b1c1f; border-color: #c9cbca; }',
    '.s2-recap-toolbar button:focus-visible { outline: 2px solid #1b1c1f; outline-offset: 2px; }',
    'body.s2-recap-doc-screen { background: #e8e9e6; padding: 20px 12px 32px; }',
    'body.s2-recap-doc-screen .s2-recap-doc { width: min(210mm, 100%); margin: 0 auto; padding: 14mm; background: #ffffff; border: 1px solid #d7d7d4; }',
    '@media print { body.s2-recap-doc-screen { background: #ffffff; padding: 0; } body.s2-recap-doc-screen .s2-recap-doc { width: auto; max-width: none; margin: 0; padding: 0; border: 0; } .s2-recap-toolbar { display: none !important; } }',
    '.s2-recap-sheet { color: #1b1c1f; font-family: "Segoe UI", "Segoe UI Variable Display", Arial, sans-serif; }',
    '.s2-recap-sheet-kicker { margin: 0 0 4px; font-size: 8.5pt; letter-spacing: 0.12em; text-transform: uppercase; font-weight: 600; color: #5c5f65; }',
    '.s2-recap-sheet h1 { margin: 0 0 8px; font-family: inherit; font-size: 21pt; line-height: 1.1; letter-spacing: -0.02em; font-weight: 600; color: #1b1c1f; }',
    '.s2-recap-sheet-status { margin: 10px 0 10px; padding: 8px 10px; border: 1px solid #1b1c1f; border-left-width: 4px; font-size: 9pt; line-height: 1.4; }',
    '.s2-recap-sheet-status strong { display: block; letter-spacing: 0.08em; font-size: 8.5pt; text-transform: uppercase; }',
    '.s2-recap-sheet-meta { margin: 0 0 8px; font-size: 9pt; color: #5c5f65; overflow-wrap: anywhere; word-break: break-word; }',
    '.s2-recap-sheet h2 { margin: 12px 0 4px; font-family: inherit; font-size: 11.5pt; line-height: 1.25; font-weight: 600; color: #1b1c1f; break-after: avoid; page-break-after: avoid; }',
    '.s2-recap-sheet p { margin: 0 0 6px; overflow-wrap: anywhere; word-break: break-word; }',
    '.s2-recap-sheet-note { padding: 7px 10px; border-left: 2px solid #5c5f65; white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; }',
    '.s2-recap-sheet table { width: 100%; border-collapse: collapse; table-layout: fixed; margin-top: 4px; }',
    '.s2-recap-sheet thead { display: table-header-group; }',
    '.s2-recap-sheet tr { break-inside: avoid; page-break-inside: avoid; }',
    '.s2-recap-sheet th, .s2-recap-sheet td { text-align: left; vertical-align: top; padding: 4.5px 6px; border-bottom: 1px solid #d7d7d4; font-size: 9pt; line-height: 1.35; overflow-wrap: anywhere; word-break: break-word; }',
    '.s2-recap-sheet th { border-bottom: 1.5px solid #1b1c1f; font-size: 7.5pt; letter-spacing: 0.06em; text-transform: uppercase; color: #5c5f65; font-weight: 600; }',
    '.s2-recap-sheet th:nth-child(1), .s2-recap-sheet td:nth-child(1) { width: 11%; }',
    '.s2-recap-sheet th:nth-child(2), .s2-recap-sheet td:nth-child(2) { width: 19%; }',
    '.s2-recap-sheet th:nth-child(3), .s2-recap-sheet td:nth-child(3) { width: 16%; }',
    '.s2-recap-sheet th:nth-child(4), .s2-recap-sheet td:nth-child(4) { width: 27%; }',
    '.s2-recap-sheet th:nth-child(5), .s2-recap-sheet td:nth-child(5) { width: 27%; }',
    '.s2-recap-sheet-footer { margin-top: 14px; padding-top: 6px; border-top: 1px solid #d7d7d4; font-size: 8pt; color: #5c5f65; }',
    '.s2-recap-sheet-footer p { margin: 0; }'
  ].join('\n');

  /* ---------------------------------------------------------------- */
  /* Small helpers                                                     */
  /* ---------------------------------------------------------------- */

  function trimZeros(text) {
    return String(text).replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
  }

  function formatOhm(value) {
    if (!Number.isFinite(value)) return '\u2014';
    if (value >= 1000) return trimZeros((value / 1000).toFixed(2)) + ' k\u03a9';
    return trimZeros(value.toFixed(Number.isInteger(value) ? 0 : 2)) + ' \u03a9';
  }

  function formatHz(value) {
    if (!Number.isFinite(value)) return '\u2014';
    if (value >= 1000) return trimZeros((value / 1000).toFixed(2)) + ' kHz';
    return trimZeros(value.toFixed(Number.isInteger(value) ? 0 : 2)) + ' Hz';
  }

  function formatVpp(value) {
    if (!Number.isFinite(value)) return '\u2014';
    return value.toFixed(2) + ' Vpp';
  }

  function formatSignedOhm(delta) {
    if (!Number.isFinite(delta) || delta === 0) return 'no change';
    return (delta > 0 ? '+' : '-') + formatOhm(Math.abs(delta));
  }

  function formatSignedHz(delta) {
    if (!Number.isFinite(delta) || delta === 0) return 'no change';
    return (delta > 0 ? '+' : '-') + formatHz(Math.abs(delta));
  }

  function formatSignedVpp(delta) {
    if (!Number.isFinite(delta) || Math.abs(delta) < 1e-9) return 'no change';
    return (delta > 0 ? '+' : '-') + Math.abs(delta).toFixed(2) + ' Vpp';
  }

  function settingsPair(entry) {
    return formatOhm(entry.r) + ' \u00b7 ' + formatHz(entry.f);
  }

  function settingsPhrase(entry) {
    return formatOhm(entry.r) + ' and ' + formatHz(entry.f);
  }

  function verdictLabel(verdict) {
    return VERDICT_LABEL[verdict] || 'Checked';
  }

  function verdictVerb(verdict) {
    if (verdict === 'consistent') return 'agreed with the simulated OUT band';
    if (verdict === 'possible_input') return 'sat closer to the simulated IN band';
    if (verdict === 'inconclusive') return 'fit both simulated bands';
    if (verdict === 'mismatch') return 'fell outside both simulated bands';
    return 'was compared with the simulated bands';
  }

  function recordInfo(entry) {
    if (!entry.nominal) {
      return { key: 'temporary', short: 'Temporary \u00b7 not saved', long: 'Temporary \u00b7 not saved to the lab log' };
    }
    if (entry.saved) {
      return { key: 'saved', short: 'Nominal \u00b7 saved', long: 'Nominal \u00b7 saved to the lab log' };
    }
    return { key: 'nominal', short: 'Nominal \u00b7 not saved', long: 'Nominal \u00b7 not saved to the lab log' };
  }

  function statusSentence(entry) {
    var info = recordInfo(entry);
    if (info.key === 'temporary') return 'Temporary check: not saved to the lab log.';
    if (info.key === 'saved') return 'Saved to the lab log.';
    return 'Nominal setting, not saved to the lab log.';
  }

  function makeEl(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function makeIcon(name) {
    var svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 20 20');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    svg.setAttribute('class', 's2-recap-icon');
    var path = document.createElementNS(SVG_NS, 'path');
    path.setAttribute('d', ICONS[name] || '');
    path.setAttribute('fill', 'none');
    path.setAttribute('stroke', 'currentColor');
    path.setAttribute('stroke-width', '1.65');
    path.setAttribute('stroke-linecap', 'round');
    path.setAttribute('stroke-linejoin', 'round');
    svg.appendChild(path);
    return svg;
  }

  function makeButton(label, className, iconName) {
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = className;
    if (iconName) btn.appendChild(makeIcon(iconName));
    var span = makeEl('span', 's2-recap-btn-label', label);
    btn.appendChild(span);
    btn._labelNode = span;
    return btn;
  }

  function setButtonLabel(btn, label) {
    if (btn && btn._labelNode) btn._labelNode.textContent = label;
  }

  function prefersReducedMotion() {
    try {
      return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    } catch (error) {
      return false;
    }
  }

  /* ---------------------------------------------------------------- */
  /* Pure state normalization and analysis (no DOM, no bridge)         */
  /* ---------------------------------------------------------------- */

  function isValidHistoryEntry(item) {
    if (!item || typeof item !== 'object') return false;
    if (!Number.isFinite(item.id)) return false;
    if (!Number.isFinite(item.r) || item.r < R_MIN || item.r > R_MAX) return false;
    if (!Number.isFinite(item.f) || item.f < F_MIN || item.f > F_MAX) return false;
    if (!Number.isFinite(item.reading) || item.reading < READING_MIN || item.reading > READING_MAX) return false;
    if (typeof item.verdict !== 'string' || VERDICTS.indexOf(item.verdict) === -1) return false;
    return true;
  }

  /* History arrives newest first. Keep that order as authoritative; never sort by id.
   * Duplicate ids collapse to the first (newest) copy; a later duplicate may only mark
   * the same id as saved. Invalid/missing entries are counted and ignored. */
  function normalizeHistory(raw) {
    var entries = [];
    var byId = Object.create(null);
    var dropped = 0;
    var rawCount = 0;
    if (!Array.isArray(raw)) return { entries: entries, dropped: 0, rawCount: 0 };
    rawCount = raw.length;
    for (var i = 0; i < raw.length; i += 1) {
      var item = raw[i];
      if (!isValidHistoryEntry(item)) {
        dropped += 1;
        continue;
      }
      var key = String(item.id);
      var copy = {
        id: item.id,
        r: item.r,
        f: item.f,
        reading: item.reading,
        verdict: item.verdict,
        nominal: !!item.nominal,
        suggested: Number.isFinite(item.suggested) ? item.suggested : null,
        saved: !!item.saved,
        seq: 0
      };
      if (byId[key]) {
        if (copy.saved) byId[key].saved = true;
        continue;
      }
      byId[key] = copy;
      entries.push(copy);
    }
    for (var k = 0; k < entries.length; k += 1) {
      entries[k].seq = entries.length - k;
    }
    return { entries: entries, dropped: dropped, rawCount: rawCount };
  }

  function normalizeState(raw) {
    var src = raw && typeof raw === 'object' ? raw : {};
    var status = ['loading', 'ready', 'invalid', 'error'].indexOf(src.status) !== -1 ? src.status : 'loading';
    var hist = normalizeHistory(src.history);
    return {
      active: typeof src.active === 'string' ? src.active : null,
      revision: Number.isFinite(src.revision) ? src.revision : 0,
      resetId: Number.isFinite(src.resetId) ? src.resetId : 0,
      status: status,
      r: Number.isFinite(src.r) ? src.r : NaN,
      f: Number.isFinite(src.f) ? src.f : NaN,
      probe: src.probe === 'in' || src.probe === 'out' ? src.probe : null,
      snapshot: src.snapshot && typeof src.snapshot === 'object' ? src.snapshot : null,
      busy: !!src.busy,
      historyRaw: src.history,
      entries: hist.entries,
      dropped: hist.dropped
    };
  }

  function findProgression(chrono) {
    var i;
    var j;
    for (j = 1; j < chrono.length; j += 1) {
      for (i = 0; i < j; i += 1) {
        if (chrono[i].verdict === 'possible_input' && chrono[j].verdict === 'consistent') {
          return { kind: 'possible-to-consistent', from: chrono[i], to: chrono[j] };
        }
      }
    }
    for (j = 1; j < chrono.length; j += 1) {
      if (chrono[j].verdict === 'inconclusive') continue;
      for (i = 0; i < j; i += 1) {
        if (chrono[i].verdict === 'inconclusive') {
          return { kind: 'ambiguous-to-informative', from: chrono[i], to: chrono[j] };
        }
      }
    }
    return null;
  }

  /* Regression pairs describe the recorded sequence only:
   * - agreement: an earlier "Agrees with OUT" followed later by any non-agreeing result
   * - ambiguity: with no earlier agreement before that point, an informative result
   *   (Closer to IN / Outside both bands) followed later by "Fits both bands". */
  function findRegressions(chrono) {
    var out = [];
    for (var j = 1; j < chrono.length; j += 1) {
      if (chrono[j].verdict === 'consistent') continue;
      var found = null;
      for (var i = j - 1; i >= 0; i -= 1) {
        if (chrono[i].verdict === 'consistent') {
          found = { kind: 'agreement', from: chrono[i], to: chrono[j] };
          break;
        }
      }
      if (!found && chrono[j].verdict === 'inconclusive') {
        for (var k = j - 1; k >= 0; k -= 1) {
          if (chrono[k].verdict !== 'inconclusive') {
            found = { kind: 'ambiguity', from: chrono[k], to: chrono[j] };
            break;
          }
        }
      }
      if (found) out.push(found);
    }
    return out;
  }

  function countsText(counts, total) {
    if (!total) return 'no checks';
    var parts = [];
    ['consistent', 'possible_input', 'inconclusive', 'mismatch'].forEach(function (verdict) {
      if (counts[verdict] > 0) parts.push(counts[verdict] + ' ' + VERDICT_LABEL[verdict]);
    });
    return parts.join(', ');
  }

  function recordSummarySentence(analysis) {
    function checks(n, one, many) { return n + ' ' + (n === 1 ? one : many); }
    return checks(analysis.savedCount, 'check saved to the lab log', 'checks saved to the lab log') + ', ' +
      checks(analysis.nominalUnsavedCount, 'nominal check not saved', 'nominal checks not saved') + ', ' +
      checks(analysis.tempCount, 'temporary check not saved', 'temporary checks not saved') + '.';
  }

  function settingsTransition(first, latest) {
    if (first.r === latest.r && first.f === latest.f) {
      return 'Settings stayed at ' + settingsPhrase(latest) + '.';
    }
    var bits = [];
    if (first.r !== latest.r) bits.push('R1 moved from ' + formatOhm(first.r) + ' to ' + formatOhm(latest.r));
    if (first.f !== latest.f) bits.push('f moved from ' + formatHz(first.f) + ' to ' + formatHz(latest.f));
    return 'Settings changed: ' + bits.join('; ') + '.';
  }

  function readingTransition(first, latest) {
    if (first.reading === latest.reading) return 'Your reading stayed at ' + formatVpp(latest.reading) + '.';
    return 'Your reading moved from ' + formatVpp(first.reading) + ' to ' + formatVpp(latest.reading) +
      ' (' + formatSignedVpp(latest.reading - first.reading) + ').';
  }

  function verdictTransition(first, latest) {
    if (first.verdict === latest.verdict) return 'The simulated comparison stayed \u201c' + verdictLabel(latest.verdict) + '\u201d.';
    return 'The simulated comparison changed from \u201c' + verdictLabel(first.verdict) + '\u201d to \u201c' + verdictLabel(latest.verdict) + '\u201d.';
  }

  function buildFirstObservation(entry) {
    var text = 'At ' + settingsPhrase(entry) + ', your ' + formatVpp(entry.reading) + ' reading ' + verdictVerb(entry.verdict) + '.';
    if (entry.suggested != null) text += ' Simulation suggested ' + formatHz(entry.suggested) + ' next.';
    text += ' ' + statusSentence(entry);
    return text;
  }

  function progressionDetail(prog, analysis) {
    var text;
    if (prog.kind === 'possible-to-consistent') {
      text = 'Attempt ' + prog.from.seq + ' at ' + settingsPhrase(prog.from) + ' was classified as Closer to IN. ' +
        'Later, Attempt ' + prog.to.seq + ' at ' + settingsPhrase(prog.to) + ' agreed with the simulated OUT band. ' +
        'This describes the recorded sequence only.';
    } else {
      text = 'Attempt ' + prog.from.seq + ' at ' + settingsPhrase(prog.from) + ' fit both simulated bands, so the comparison was ambiguous. ' +
        'Later, Attempt ' + prog.to.seq + ' at ' + settingsPhrase(prog.to) + ' was classified as ' + verdictLabel(prog.to.verdict) + '. ' +
        'This describes the recorded sequence only.';
    }
    var after = analysis.regressions.filter(function (pair) { return pair.to.seq > prog.to.seq; });
    if (after.length) {
      if (analysis.latestRegression && analysis.latestRegression.to.seq === analysis.latest.seq) {
        if (analysis.latestRegression.kind === 'ambiguity') {
          text += ' The latest check, Attempt ' + analysis.latest.seq + ', fit both simulated bands, so the record returned to an ambiguous comparison.';
        } else {
          text += ' The latest check, Attempt ' + analysis.latest.seq + ', was classified as ' + verdictLabel(analysis.latest.verdict) +
            ', so the record does not end in agreement.';
        }
      } else if (after[0].kind === 'ambiguity') {
        text += ' A later check, Attempt ' + after[0].to.seq + ', fit both simulated bands, a step back from the earlier comparison.';
      } else {
        text += ' A later check, Attempt ' + after[0].to.seq + ', was classified as ' + verdictLabel(after[0].to.verdict) +
          ', a step back from agreement.';
      }
    }
    return text;
  }

  function buildNarrative(analysis) {
    var chrono = analysis.chrono;
    var n = analysis.n;
    var first = analysis.first;
    var latest = analysis.latest;
    if (n === 0) return { kind: 'empty', title: '', detail: '' };
    if (n === 1) {
      return { kind: 'first', title: 'One check so far', detail: buildFirstObservation(first) };
    }
    if (analysis.progression) {
      var prog = analysis.progression;
      return {
        kind: prog.kind,
        title: prog.kind === 'possible-to-consistent' ? 'From closer to IN to agreeing with OUT' : 'From ambiguous to informative',
        detail: progressionDetail(prog, analysis)
      };
    }
    var allSame = chrono.every(function (entry) { return entry.verdict === first.verdict; });
    if (allSame) {
      var tail;
      if (first.verdict === 'consistent') tail = 'Each check agreed with the simulated OUT band at its own settings.';
      else if (first.verdict === 'inconclusive') tail = 'Each check fit both simulated bands, so every comparison stayed ambiguous.';
      else if (first.verdict === 'possible_input') tail = 'Each check sat closer to the simulated IN band.';
      else tail = 'Each check fell outside both simulated bands.';
      return {
        kind: 'stagnant',
        title: 'No verdict change across ' + n + ' checks',
        detail: 'Every recorded check was classified as ' + verdictLabel(first.verdict) + '. ' + tail +
          ' Repeated checks show the same comparison result; no progression is supported.'
      };
    }
    if (analysis.latestRegression) {
      var lr = analysis.latestRegression;
      if (lr.kind === 'ambiguity') {
        return {
          kind: 'regression-latest',
          title: 'The record returns to ambiguity',
          detail: 'Attempt ' + lr.from.seq + ' at ' + settingsPhrase(lr.from) + ' was classified as ' + verdictLabel(lr.from.verdict) +
            '. The latest check, Attempt ' + lr.to.seq + ' at ' + settingsPhrase(lr.to) +
            ', fit both simulated bands, so the comparison became ambiguous again. That is a regression in the recorded sequence. ' +
            'No ambiguous-to-informative or closer-to-IN-to-agrees-with-OUT progression is supported.'
        };
      }
      return {
        kind: 'regression-latest',
        title: 'The record steps back from agreement',
        detail: 'Attempt ' + lr.from.seq + ' at ' + settingsPhrase(lr.from) + ' agreed with OUT. The latest check, Attempt ' + lr.to.seq +
          ' at ' + settingsPhrase(lr.to) + ', was classified as ' + verdictLabel(lr.to.verdict) +
          '. That is a regression in the recorded sequence. No ambiguous-to-informative or closer-to-IN-to-agrees-with-OUT progression is supported.'
      };
    }
    if (analysis.regressions.length) {
      var reg = analysis.regressions[0];
      if (reg.kind === 'ambiguity') {
        return {
          kind: 'regression-other',
          title: 'Mixed record, no tracked progression',
          detail: 'Attempt ' + reg.from.seq + ' was classified as ' + verdictLabel(reg.from.verdict) + ', then Attempt ' + reg.to.seq +
            ' fit both simulated bands (a step back to an ambiguous comparison). The record does not show an ambiguous-to-informative or closer-to-IN-to-agrees-with-OUT progression.'
        };
      }
      return {
        kind: 'regression-other',
        title: 'Mixed record, no tracked progression',
        detail: 'Attempt ' + reg.from.seq + ' agreed with OUT, then Attempt ' + reg.to.seq + ' was classified as ' + verdictLabel(reg.to.verdict) +
          ' (a step back from agreement). The record does not show an ambiguous-to-informative or closer-to-IN-to-agrees-with-OUT progression.'
      };
    }
    var seen = [];
    chrono.forEach(function (entry) {
      var label = verdictLabel(entry.verdict);
      if (seen.indexOf(label) === -1) seen.push(label);
    });
    return {
      kind: 'no-tracked',
      title: 'No tracked progression pattern',
      detail: 'The sequence includes ' + seen.join(', ') + ', but it does not show an ambiguous-to-informative or closer-to-IN-to-agrees-with-OUT progression. ' +
        'The before/after comparison records what changed.'
    };
  }

  function analyze(entries) {
    var chrono = entries.slice().reverse();
    var n = chrono.length;
    var counts = { inconclusive: 0, possible_input: 0, consistent: 0, mismatch: 0 };
    var savedCount = 0;
    var nominalUnsavedCount = 0;
    var tempCount = 0;
    chrono.forEach(function (entry) {
      counts[entry.verdict] += 1;
      var key = recordInfo(entry).key;
      if (key === 'saved') savedCount += 1;
      else if (key === 'nominal') nominalUnsavedCount += 1;
      else tempCount += 1;
    });
    var analysis = {
      entries: entries,
      chrono: chrono,
      n: n,
      counts: counts,
      savedCount: savedCount,
      nominalUnsavedCount: nominalUnsavedCount,
      tempCount: tempCount,
      first: n ? chrono[0] : null,
      latest: n ? chrono[n - 1] : null,
      progression: null,
      regressions: [],
      latestRegression: null
    };
    if (n >= 2) {
      analysis.progression = findProgression(chrono);
      analysis.regressions = findRegressions(chrono);
      analysis.latestRegression = analysis.regressions.filter(function (pair) {
        return pair.to.seq === analysis.latest.seq;
      })[0] || null;
    }
    analysis.narrative = buildNarrative(analysis);
    return analysis;
  }

  function buildChangeParagraph(analysis) {
    return settingsTransition(analysis.first, analysis.latest) + ' ' +
      readingTransition(analysis.first, analysis.latest) + ' ' +
      verdictTransition(analysis.first, analysis.latest);
  }

  function compareRows(model, a, b) {
    var n = model.n;
    function orderLabel(entry) {
      var tag = entry.seq === 1 ? ' (oldest)' : entry.seq === n ? ' (newest)' : '';
      return 'Attempt ' + entry.seq + ' of ' + n + tag;
    }
    var settingsDelta;
    var rDelta = b.r - a.r;
    var fDelta = b.f - a.f;
    if (rDelta === 0 && fDelta === 0) settingsDelta = 'Same settings';
    else {
      var bits = [];
      if (rDelta !== 0) bits.push('R1 ' + formatSignedOhm(rDelta));
      if (fDelta !== 0) bits.push('f ' + formatSignedHz(fDelta));
      settingsDelta = bits.join('; ');
    }
    var sugA = a.suggested != null ? formatHz(a.suggested) : 'None reported';
    var sugB = b.suggested != null ? formatHz(b.suggested) : 'None reported';
    return [
      {
        label: 'Order in session',
        a: orderLabel(a),
        b: orderLabel(b),
        delta: a.seq === b.seq ? 'Same attempt' : (b.seq > a.seq ? 'B is later' : 'A is later')
      },
      { label: 'Settings (R1 and f)', a: settingsPair(a), b: settingsPair(b), delta: settingsDelta },
      { label: 'Your reading', a: formatVpp(a.reading), b: formatVpp(b.reading), delta: formatSignedVpp(b.reading - a.reading) },
      {
        label: 'Simulated comparison',
        a: verdictLabel(a.verdict),
        b: verdictLabel(b.verdict),
        delta: a.verdict === b.verdict ? 'Same verdict' : 'Changed'
      },
      {
        label: 'Record status',
        a: recordInfo(a).long,
        b: recordInfo(b).long,
        delta: recordInfo(a).key === recordInfo(b).key ? 'Same status' : 'Changed'
      },
      {
        label: 'Suggested next frequency',
        a: sugA,
        b: sugB,
        delta: sugA === sugB ? 'Same' : 'Changed'
      }
    ];
  }

  function compareSummaryText(model, a, b) {
    var rows = compareRows(model, a, b);
    var bits = [];
    bits.push('Attempt A is Attempt ' + a.seq + ' of ' + model.n + '; Attempt B is Attempt ' + b.seq + ' of ' + model.n + '.');
    bits.push(rows[1].delta === 'Same settings' ? 'Settings are the same (' + settingsPair(a) + ').' :
      'Settings changed: ' + settingsPair(a) + ' to ' + settingsPair(b) + ' (' + rows[1].delta + ').');
    bits.push(rows[2].delta === 'no change' ? 'Your reading is unchanged at ' + formatVpp(a.reading) + '.' :
      'Your reading changed from ' + formatVpp(a.reading) + ' to ' + formatVpp(b.reading) + ' (' + rows[2].delta + ').');
    bits.push(rows[3].delta === 'Same verdict' ? 'The simulated verdict stayed ' + verdictLabel(a.verdict) + '.' :
      'The simulated verdict changed from ' + verdictLabel(a.verdict) + ' to ' + verdictLabel(b.verdict) + '.');
    bits.push(rows[4].delta === 'Same status' ? 'Record status stayed ' + recordInfo(a).long + '.' :
      'Record status changed from ' + recordInfo(a).long + ' to ' + recordInfo(b).long + '.');
    return bits.join(' ');
  }

  /* ---------------------------------------------------------------- */
  /* Sheet document builder (screen preview, print window, HTML file)  */
  /* ---------------------------------------------------------------- */

  function buildSheet(doc, model, exportModel) {
    var sheet = doc.createElement('article');
    sheet.className = 's2-recap-sheet';
    sheet.setAttribute('data-s2-recap', 'sheet');

    var kicker = doc.createElement('p');
    kicker.className = 's2-recap-sheet-kicker';
    kicker.textContent = 'ScopeSense \u00b7 RC Practice';
    sheet.appendChild(kicker);

    var h1 = doc.createElement('h1');
    h1.textContent = 'Practice recap';
    sheet.appendChild(h1);

    var status = doc.createElement('div');
    status.className = 's2-recap-sheet-status';
    var strong = doc.createElement('strong');
    strong.textContent = 'Practice \u00b7 local session evidence';
    var statusText = doc.createElement('span');
    statusText.textContent = 'Temporary checks are not saved to the lab log; saved entries were added to the lab log by the learner. ' +
      'This is a local Practice recap, not a grade or an official record.';
    status.appendChild(strong);
    status.appendChild(statusText);
    sheet.appendChild(status);

    var meta = doc.createElement('p');
    meta.className = 's2-recap-sheet-meta';
    meta.textContent = exportModel.scopeLabel + ' \u00b7 ' + exportModel.entries.length + ' ' +
      (exportModel.entries.length === 1 ? 'check' : 'checks') + ' \u00b7 ' + recordSummarySentence(exportModel.analysis);
    sheet.appendChild(meta);

    var obsTitle = doc.createElement('h2');
    obsTitle.textContent = 'Session observation';
    sheet.appendChild(obsTitle);
    var obs = doc.createElement('p');
    var obsStrong = doc.createElement('strong');
    obsStrong.textContent = exportModel.analysis.narrative.title + '.';
    obs.appendChild(obsStrong);
    obs.appendChild(doc.createTextNode(' ' + exportModel.analysis.narrative.detail));
    sheet.appendChild(obs);

    if (exportModel.note) {
      var noteTitle = doc.createElement('h2');
      noteTitle.textContent = 'What I learned (learner note)';
      sheet.appendChild(noteTitle);
      var note = doc.createElement('p');
      note.className = 's2-recap-sheet-note';
      note.textContent = exportModel.note;
      sheet.appendChild(note);
    }

    if (exportModel.pair) {
      var cmpTitle = doc.createElement('h2');
      cmpTitle.textContent = 'Selected comparison';
      sheet.appendChild(cmpTitle);
      var cmp = doc.createElement('p');
      cmp.textContent = compareSummaryText(model, exportModel.pair.a, exportModel.pair.b);
      sheet.appendChild(cmp);
    }

    var listTitle = doc.createElement('h2');
    listTitle.textContent = 'Recorded checks (oldest first)';
    sheet.appendChild(listTitle);

    var table = doc.createElement('table');
    table.className = 's2-recap-sheet-table';
    var thead = doc.createElement('thead');
    var headRow = doc.createElement('tr');
    ['Attempt', 'Settings (R1, f)', 'Your reading (you)', 'Simulated comparison', 'Record status'].forEach(function (label) {
      var th = doc.createElement('th');
      th.setAttribute('scope', 'col');
      th.textContent = label;
      headRow.appendChild(th);
    });
    thead.appendChild(headRow);
    table.appendChild(thead);

    var tbody = doc.createElement('tbody');
    exportModel.entries.forEach(function (entry) {
      var row = doc.createElement('tr');
      var values = [
        'Attempt ' + entry.seq + ' of ' + exportModel.analysis.n,
        settingsPair(entry),
        formatVpp(entry.reading),
        verdictLabel(entry.verdict) + (entry.suggested != null ? '. Simulation suggested ' + formatHz(entry.suggested) + ' next.' : ''),
        recordInfo(entry).long
      ];
      var labels = ['Attempt', 'Settings (R1, f)', 'Your reading (you)', 'Simulated comparison', 'Record status'];
      values.forEach(function (value, index) {
        var td = doc.createElement('td');
        td.setAttribute('data-label', labels[index]);
        td.textContent = value;
        row.appendChild(td);
      });
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    sheet.appendChild(table);

    var footer = doc.createElement('div');
    footer.className = 's2-recap-sheet-footer';
    var fp = doc.createElement('p');
    fp.textContent = 'Generated locally in the browser from checks recorded in this Practice session. ' +
      'Practice evidence only; no account identifiers, timestamps, or remote resources.';
    footer.appendChild(fp);
    sheet.appendChild(footer);

    return sheet;
  }

  function buildExportModel(model, scope) {
    var analysis = model.analysis;
    var entries;
    var pair = null;
    var scopeLabel;
    var chosen = scope;
    if (chosen === 'selected' && model.pair) {
      pair = model.pair;
      entries = [pair.a, pair.b].slice().sort(function (x, y) { return x.seq - y.seq; });
      scopeLabel = 'Included: selected pair, Attempt ' + pair.a.seq + ' and Attempt ' + pair.b.seq;
    } else if (chosen === 'latest' && analysis.n > 0) {
      entries = [analysis.latest];
      scopeLabel = 'Included: latest check, Attempt ' + analysis.latest.seq + ' of ' + analysis.n;
    } else {
      entries = analysis.chrono.slice();
      scopeLabel = 'Included: all ' + analysis.n + ' recorded ' + (analysis.n === 1 ? 'check' : 'checks');
    }
    return {
      scope: chosen,
      scopeLabel: scopeLabel,
      entries: entries,
      note: model.noteText.trim(),
      analysis: analysis,
      pair: pair
    };
  }

  /* ---------------------------------------------------------------- */
  /* Mount                                                             */
  /* ---------------------------------------------------------------- */

  function mount(root, bridge) {
    if (!root || root.nodeType !== 1) {
      return { update: function () {}, destroy: function () {} };
    }

    var uid = 's2r-' + (++instanceCounter);
    var destroyed = false;
    var state = null;
    var selectedA = null;
    var selectedB = null;
    var noteText = '';
    var replayRequest = null;
    var dialogState = null;
    var lastResetId = null;
    var lastHistoryKey = '';
    var lastSelectKey = '';
    var lastStoryKey = '';
    var currentModel = null;
    var printWin = null;
    var printFrame = null;
    var revokeTimer = null;

    /* ---------- static DOM (persistent controls survive updates) ---------- */

    var rootEl = document.createElement('div');
    rootEl.className = 's2-recap';
    rootEl.setAttribute('data-s2', 'recap');
    rootEl.setAttribute('data-s2-active', 'false');

    var head = makeEl('header', 's2-recap-head');
    var titleWrap = makeEl('div', 's2-recap-title-wrap');
    titleWrap.appendChild(makeEl('p', 's2-recap-kicker', 'RC Practice \u00b7 Session recap'));
    var title = makeEl('h2', 's2-recap-title', 'Practice recap');
    title.id = uid + '-title';
    titleWrap.appendChild(title);
    titleWrap.appendChild(makeEl('p', 's2-recap-lede',
      'Built only from checks recorded in this Practice session. Your reading and the simulated comparison stay separate.'));
    head.appendChild(titleWrap);

    var actions = makeEl('div', 's2-recap-actions');
    actions.setAttribute('data-s2-recap', 'actions');
    var presenterBtn = makeButton('Presenter mode', 's2-recap-btn s2-recap-btn-outline', 'presenter');
    presenterBtn.setAttribute('data-s2-recap', 'presenter-open');
    presenterBtn.setAttribute('aria-haspopup', 'dialog');
    presenterBtn.appendChild(makeEl('span', 's2-recap-btn-meta', '30 s'));
    var exportBtn = makeButton('Export sheet', 's2-recap-btn s2-recap-btn-outline', 'export');
    exportBtn.setAttribute('data-s2-recap', 'export-open');
    exportBtn.setAttribute('aria-haspopup', 'dialog');
    actions.appendChild(presenterBtn);
    actions.appendChild(exportBtn);
    head.appendChild(actions);
    rootEl.appendChild(head);

    var notice = makeEl('p', 's2-recap-notice');
    notice.setAttribute('data-s2-recap', 'notice');
    notice.setAttribute('role', 'status');
    notice.hidden = true;
    rootEl.appendChild(notice);

    var droppedLine = makeEl('p', 's2-recap-dropped');
    droppedLine.setAttribute('data-s2-recap', 'dropped');
    droppedLine.hidden = true;
    rootEl.appendChild(droppedLine);

    var context = makeEl('section', 's2-recap-context');
    context.setAttribute('data-s2-recap', 'context');
    context.setAttribute('aria-label', 'Current Practice state');
    rootEl.appendChild(context);

    var empty = makeEl('section', 's2-recap-empty');
    empty.setAttribute('data-s2-recap', 'empty');
    var emptyLine = makeEl('p', 's2-recap-empty-line',
      'No checks recorded yet. Make one reading check in Practice; this recap grows only from your real checks in this session.');
    empty.appendChild(emptyLine);
    var returnBtn = makeButton('Return to the circuit', 's2-recap-btn s2-recap-btn-primary', 'arrowLeft');
    returnBtn.setAttribute('data-s2-recap', 'return');
    empty.appendChild(returnBtn);
    rootEl.appendChild(empty);

    var content = makeEl('div', 's2-recap-content');
    content.setAttribute('data-s2-recap', 'content');
    content.hidden = true;
    rootEl.appendChild(content);

    var story = makeEl('section', 's2-recap-story');
    story.setAttribute('data-s2-recap', 'story');
    story.setAttribute('aria-live', 'polite');
    content.appendChild(story);

    var timelineSection = makeEl('section', 's2-recap-timeline-section');
    timelineSection.setAttribute('data-s2-recap', 'timeline-section');
    var tlHead = makeEl('div', 's2-recap-sec-head');
    tlHead.appendChild(makeEl('span', 's2-recap-kicker', 'Timeline'));
    tlHead.appendChild(makeEl('h3', 's2-recap-h3', 'Trials in order'));
    timelineSection.appendChild(tlHead);
    var legend = buildLegend();
    timelineSection.appendChild(legend);
    var rail = makeEl('div', 's2-recap-rail');
    rail.setAttribute('aria-hidden', 'true');
    rail.setAttribute('data-s2-recap', 'rail');
    timelineSection.appendChild(rail);
    var list = makeEl('ol', 's2-recap-list');
    list.setAttribute('data-s2-recap', 'timeline');
    list.setAttribute('aria-label', 'Recorded trials, oldest first');
    timelineSection.appendChild(list);
    content.appendChild(timelineSection);

    var compareSection = makeEl('section', 's2-recap-compare');
    compareSection.setAttribute('data-s2-recap', 'compare');
    var cmpHead = makeEl('div', 's2-recap-sec-head');
    cmpHead.appendChild(makeEl('span', 's2-recap-kicker', 'Compare'));
    cmpHead.appendChild(makeEl('h3', 's2-recap-h3', 'Put two attempts side by side'));
    compareSection.appendChild(cmpHead);
    compareSection.appendChild(makeEl('p', 's2-recap-section-lede',
      'Choose any two recorded checks. Comparison uses their recorded values only; it never borrows the current simulated snapshot.'));
    var pickers = makeEl('div', 's2-recap-pickers');
    var pickA = makeEl('label', 's2-recap-pick');
    pickA.appendChild(makeEl('span', 's2-recap-field-label', 'Attempt A'));
    var selectA = document.createElement('select');
    selectA.className = 's2-recap-select';
    selectA.id = uid + '-select-a';
    selectA.setAttribute('data-s2-recap', 'select-a');
    pickA.appendChild(selectA);
    var pickB = makeEl('label', 's2-recap-pick');
    pickB.appendChild(makeEl('span', 's2-recap-field-label', 'Attempt B'));
    var selectB = document.createElement('select');
    selectB.className = 's2-recap-select';
    selectB.id = uid + '-select-b';
    selectB.setAttribute('data-s2-recap', 'select-b');
    pickB.appendChild(selectB);
    pickers.appendChild(pickA);
    pickers.appendChild(pickB);
    compareSection.appendChild(pickers);
    compareSection.appendChild(makeEl('p', 's2-recap-pick-note', 'Attempt 1 is the oldest check in this session; the highest number is the newest.'));

    var compareBody = makeEl('div', 's2-recap-compare-body');
    compareBody.setAttribute('data-s2-recap', 'compare-body');
    compareSection.appendChild(compareBody);

    var replayWrap = makeEl('div', 's2-recap-replay');
    replayWrap.setAttribute('data-s2-recap', 'replay');
    var replayBtns = makeEl('div', 's2-recap-replay-btns');
    var replayA = makeButton('Load R and f for Attempt A', 's2-recap-btn s2-recap-btn-outline', 'replay');
    replayA.setAttribute('data-s2-recap', 'replay-a');
    var replayB = makeButton('Load R and f for Attempt B', 's2-recap-btn s2-recap-btn-outline', 'replay');
    replayB.setAttribute('data-s2-recap', 'replay-b');
    replayBtns.appendChild(replayA);
    replayBtns.appendChild(replayB);
    replayWrap.appendChild(replayBtns);
    replayWrap.appendChild(makeEl('p', 's2-recap-replay-note',
      'Replay changes only R1 and f in Practice. It does not enter a reading, run a check, or save anything.'));
    var replayStatus = makeEl('p', 's2-recap-replay-status');
    replayStatus.setAttribute('data-s2-recap', 'replay-status');
    replayStatus.setAttribute('role', 'status');
    replayStatus.setAttribute('aria-live', 'polite');
    replayWrap.appendChild(replayStatus);
    compareSection.appendChild(replayWrap);
    content.appendChild(compareSection);

    var notesSection = makeEl('section', 's2-recap-notes');
    notesSection.setAttribute('data-s2-recap', 'notes');
    var notesHead = makeEl('div', 's2-recap-sec-head');
    notesHead.appendChild(makeEl('span', 's2-recap-kicker', 'In your words'));
    notesHead.appendChild(makeEl('h3', 's2-recap-h3', 'What I learned'));
    notesSection.appendChild(notesHead);
    var noteLabel = makeEl('label', 's2-recap-field-label', 'Short note kept only in this tab\u2019s memory');
    noteLabel.setAttribute('for', uid + '-note');
    notesSection.appendChild(noteLabel);
    var textarea = document.createElement('textarea');
    textarea.className = 's2-recap-note-input';
    textarea.id = uid + '-note';
    textarea.setAttribute('data-s2-recap', 'note');
    textarea.setAttribute('maxlength', String(NOTE_MAX));
    textarea.setAttribute('rows', '3');
    textarea.setAttribute('placeholder', 'One sentence about what you noticed in these checks.');
    textarea.setAttribute('aria-describedby', uid + '-note-help');
    notesSection.appendChild(textarea);
    var noteMeta = makeEl('div', 's2-recap-note-meta');
    var noteCount = makeEl('span', 's2-recap-note-count', '0 / ' + NOTE_MAX);
    noteCount.setAttribute('data-s2-recap', 'note-count');
    var noteHelp = makeEl('span', 's2-recap-note-help',
      'Not saved to the browser or the lab log. Cleared when the circuit resets or Practice closes.');
    noteHelp.id = uid + '-note-help';
    noteMeta.appendChild(noteCount);
    noteMeta.appendChild(noteHelp);
    notesSection.appendChild(noteMeta);
    content.appendChild(notesSection);

    var dialogHost = makeEl('div', 's2-recap-dialog-host');
    dialogHost.setAttribute('data-s2-recap', 'dialog-host');
    rootEl.appendChild(dialogHost);

    var els = {
      story: story,
      timelineSection: timelineSection,
      rail: rail,
      list: list,
      compareSection: compareSection,
      selectA: selectA,
      selectB: selectB,
      compareBody: compareBody,
      replayWrap: replayWrap,
      replayA: replayA,
      replayB: replayB,
      replayStatus: replayStatus,
      textarea: textarea,
      noteCount: noteCount,
      dialogHost: dialogHost
    };

    root.replaceChildren(rootEl);

    /* ---------- local helpers bound to this instance ---------- */

    function buildLegend() {
      var wrap = makeEl('div', 's2-recap-legend');
      wrap.setAttribute('aria-label', 'Legend for verdict shapes and record status');
      var verdictKeys = ['consistent', 'possible_input', 'inconclusive', 'mismatch'];
      verdictKeys.forEach(function (verdict) {
        var item = makeEl('span', 's2-recap-legend-item');
        var mark = makeEl('span', 's2-recap-mark');
        mark.setAttribute('data-verdict', verdict);
        mark.setAttribute('aria-hidden', 'true');
        item.appendChild(mark);
        item.appendChild(document.createTextNode(verdictLabel(verdict)));
        wrap.appendChild(item);
      });
      var recordKeys = ['saved', 'nominal', 'temporary'];
      recordKeys.forEach(function (key) {
        var item = makeEl('span', 's2-recap-legend-item');
        var shape = makeEl('span', 's2-recap-record-shape');
        shape.setAttribute('data-record', key);
        shape.setAttribute('aria-hidden', 'true');
        item.appendChild(shape);
        item.appendChild(document.createTextNode(recordInfo({ nominal: key !== 'temporary', saved: key === 'saved' }).short));
        wrap.appendChild(item);
      });
      return wrap;
    }

    function isActive() {
      return !destroyed && !!state && state.active === 'recap';
    }

    function hasBridge(name) {
      return !!(bridge && typeof bridge === 'object' && typeof bridge[name] === 'function');
    }

    function findEntry(model, id) {
      if (id == null || !model) return null;
      var key = String(id);
      for (var i = 0; i < model.analysis.entries.length; i += 1) {
        if (String(model.analysis.entries[i].id) === key) return model.analysis.entries[i];
      }
      return null;
    }

    function selectedPair(model) {
      var a = findEntry(model, selectedA);
      var b = findEntry(model, selectedB);
      if (!a || !b || String(a.id) === String(b.id)) return null;
      return { a: a, b: b };
    }

    function historyKeyOf(entries) {
      return entries.map(function (e) {
        return [e.id, e.r, e.f, e.reading, e.verdict, e.nominal ? 1 : 0, e.suggested == null ? '' : e.suggested, e.saved ? 1 : 0].join('|');
      }).join(';');
    }

    function motionAllowed() {
      return isActive() && !prefersReducedMotion() && !document.hidden;
    }

    /* ---------- render: notices, context, empty, actions ---------- */

    function renderNotices() {
      var text = '';
      if (state.status === 'loading') text = 'Practice is loading. This recap lists only checks already recorded in this session.';
      else if (state.status === 'invalid') text = 'The current circuit values are invalid. Recorded checks remain below; replay stays off until Practice accepts the settings.';
      else if (state.status === 'error') text = 'Practice reported an error. Recorded checks remain available here; replay is off until Practice is ready.';
      if (text) {
        notice.textContent = text;
        notice.hidden = false;
        notice.setAttribute('data-status', state.status);
      } else {
        notice.textContent = '';
        notice.hidden = true;
        notice.removeAttribute('data-status');
      }
      if (state.dropped > 0) {
        droppedLine.textContent = state.dropped + ' incomplete history ' + (state.dropped === 1 ? 'entry was' : 'entries were') + ' ignored.';
        droppedLine.hidden = false;
      } else {
        droppedLine.textContent = '';
        droppedLine.hidden = true;
      }
    }

    function renderContext() {
      context.replaceChildren();
      var label = makeEl('span', 's2-recap-context-label', 'Current Practice');
      context.appendChild(label);
      function addPair(name, value) {
        var span = makeEl('span', 's2-recap-context-item');
        span.appendChild(document.createTextNode(name + ' '));
        span.appendChild(makeEl('strong', 's2-recap-si', value));
        context.appendChild(span);
      }
      addPair('R1', state.status === 'invalid' || !Number.isFinite(state.r) ? '\u2014' : formatOhm(state.r));
      addPair('f', state.status === 'invalid' || !Number.isFinite(state.f) ? '\u2014' : formatHz(state.f));
      addPair('Probe', state.probe === 'in' ? 'IN' : state.probe === 'out' ? 'OUT' : '\u2014');

      var liveText;
      var snap = state.snapshot;
      var fresh = state.status === 'ready' && snap && Number.isFinite(snap.output_vpp) &&
        snap.resistance_ohm === state.r && snap.frequency_hz === state.f;
      if (fresh) liveText = 'Simulated preview ' + snap.output_vpp.toFixed(2) + ' Vpp at OUT (live, not a recorded trial)';
      else if (state.status === 'loading') liveText = 'Simulated preview loading\u2026';
      else if (state.status === 'invalid' || state.status === 'error') liveText = 'Simulated preview unavailable';
      else if (state.busy) liveText = 'Simulated preview updating\u2026';
      else liveText = 'Simulated preview updating for the current settings';
      var live = makeEl('span', 's2-recap-context-live', liveText);
      live.setAttribute('data-s2-recap', 'live-preview');
      context.appendChild(live);
    }

    function renderActions() {
      var has = !!currentModel && currentModel.n > 0;
      actions.hidden = !has;
      presenterBtn.disabled = !has;
      exportBtn.disabled = !has;
      returnBtn.hidden = !hasBridge('close');
    }

    /* ---------- render: story ---------- */

    function buildAttemptCard(kickerText, entry, n) {
      var card = makeEl('div', 's2-recap-card');
      card.appendChild(makeEl('span', 's2-recap-kicker', kickerText));
      var tag = entry.seq === 1 ? ' (oldest)' : entry.seq === n ? ' (newest)' : '';
      card.appendChild(makeEl('h4', 's2-recap-card-title', 'Attempt ' + entry.seq + ' of ' + n + tag));
      function row(label, value, className) {
        var line = makeEl('div', 's2-recap-card-row');
        line.appendChild(makeEl('span', 's2-recap-row-label', label));
        line.appendChild(makeEl('span', className || 's2-recap-row-value', value));
        return line;
      }
      card.appendChild(row('Settings \u00b7 R1 and f', settingsPair(entry), 's2-recap-row-value s2-recap-si'));
      card.appendChild(row('Your reading', formatVpp(entry.reading), 's2-recap-row-value s2-recap-reading-value'));
      var verdictLine = makeEl('div', 's2-recap-card-row');
      verdictLine.appendChild(makeEl('span', 's2-recap-row-label', 'Simulated comparison'));
      var vv = makeEl('span', 's2-recap-row-value');
      vv.setAttribute('data-verdict', entry.verdict);
      vv.textContent = verdictLabel(entry.verdict);
      verdictLine.appendChild(vv);
      card.appendChild(verdictLine);
      var statusLine = makeEl('div', 's2-recap-card-row');
      statusLine.appendChild(makeEl('span', 's2-recap-row-label', 'Record status'));
      statusLine.appendChild(makeRecordTag(entry));
      card.appendChild(statusLine);
      if (entry.suggested != null) {
        card.appendChild(row('Simulation suggested', formatHz(entry.suggested), 's2-recap-row-value s2-recap-si'));
      }
      return card;
    }

    function makeRecordTag(entry) {
      var info = recordInfo(entry);
      var tag = makeEl('span', 's2-recap-tag', info.short);
      tag.setAttribute('data-record', info.key);
      return tag;
    }

    function renderStory(model) {
      var a = model.analysis;
      var parts = [];
      story.replaceChildren();
      if (a.n === 0) return;
      parts.push(a.n, a.narrative.kind, a.narrative.title, a.narrative.detail);
      parts.push(a.first.r, a.first.f, a.first.reading, a.first.verdict, a.first.saved, a.first.nominal);
      parts.push(a.latest.r, a.latest.f, a.latest.reading, a.latest.verdict, a.latest.saved, a.latest.nominal);
      parts.push(a.savedCount, a.tempCount, a.nominalUnsavedCount);
      var key = parts.join('|');

      if (a.n === 1) {
        var single = makeEl('div', 's2-recap-single');
        var headWrap = makeEl('div', 's2-recap-single-head');
        headWrap.appendChild(makeEl('span', 's2-recap-kicker', 'First check'));
        headWrap.appendChild(makeEl('h3', 's2-recap-h3', a.narrative.title));
        single.appendChild(headWrap);
        single.appendChild(makeEl('p', 's2-recap-observation', a.narrative.detail));
        var facts = makeEl('div', 's2-recap-single-facts');
        facts.appendChild(makeEl('span', 's2-recap-single-fact s2-recap-si', settingsPair(a.first)));
        facts.appendChild(makeEl('span', 's2-recap-single-fact', 'Your reading ' + formatVpp(a.first.reading)));
        var vf = makeEl('span', 's2-recap-single-fact', 'Simulated: ' + verdictLabel(a.first.verdict));
        vf.setAttribute('data-verdict', a.first.verdict);
        facts.appendChild(vf);
        facts.appendChild(makeRecordTag(a.first));
        single.appendChild(facts);
        story.appendChild(single);
      } else {
        var storyIntro = makeEl('div', 's2-recap-sec-head');
        storyIntro.appendChild(makeEl('span', 's2-recap-kicker', 'Before and after'));
        storyIntro.appendChild(makeEl('h3', 's2-recap-h3', 'From Attempt 1 to Attempt ' + a.n));
        story.appendChild(storyIntro);
        var pair = makeEl('div', 's2-recap-pair');
        pair.appendChild(buildAttemptCard('Before', a.first, a.n));
        pair.appendChild(buildAttemptCard('After', a.latest, a.n));
        story.appendChild(pair);
        var change = makeEl('p', 's2-recap-change', buildChangeParagraph(a));
        change.setAttribute('data-s2-recap', 'change');
        story.appendChild(change);

        var callout = makeEl('div', 's2-recap-progress');
        callout.setAttribute('data-s2-recap', 'progress');
        callout.setAttribute('data-progression', a.narrative.kind);
        if (a.narrative.kind === 'possible-to-consistent' || a.narrative.kind === 'ambiguous-to-informative') {
          callout.setAttribute('data-supported', 'true');
        } else if (a.narrative.kind === 'regression-latest' || a.narrative.kind === 'regression-other') {
          callout.setAttribute('data-regression', 'true');
        }
        callout.appendChild(makeEl('h4', 's2-recap-progress-title', a.narrative.title));
        callout.appendChild(makeEl('p', 's2-recap-progress-detail', a.narrative.detail));
        story.appendChild(callout);
      }

      if (lastStoryKey !== key && motionAllowed()) {
        story.classList.remove('s2-recap-motion');
        void story.offsetWidth;
        story.classList.add('s2-recap-motion');
      }
      lastStoryKey = key;
    }

    /* ---------- render: timeline ---------- */

    function renderTimeline(model) {
      var a = model.analysis;
      var show = a.n >= 2;
      els.timelineSection.hidden = !show;
      if (!show) {
        els.rail.replaceChildren();
        els.list.replaceChildren();
        return;
      }
      els.rail.replaceChildren();
      els.list.replaceChildren();
      a.chrono.forEach(function (entry) {
        var mark = makeEl('span', 's2-recap-mark');
        mark.setAttribute('data-verdict', entry.verdict);
        mark.setAttribute('data-record', recordInfo(entry).key);
        els.rail.appendChild(mark);
      });
      a.chrono.forEach(function (entry) {
        var li = makeEl('li', 's2-recap-row');
        li.setAttribute('data-s2-recap', 'timeline-row');
        li.setAttribute('data-id', String(entry.id));
        li.setAttribute('data-seq', String(entry.seq));
        li.setAttribute('data-verdict', entry.verdict);
        li.setAttribute('data-record', recordInfo(entry).key);

        var seqCell = makeEl('div', 's2-recap-cell s2-recap-seq');
        var seqTop = makeEl('div', 's2-recap-seq-top');
        var node = makeEl('span', 's2-recap-mark');
        node.setAttribute('data-verdict', entry.verdict);
        node.setAttribute('data-record', recordInfo(entry).key);
        node.setAttribute('aria-hidden', 'true');
        seqTop.appendChild(node);
        seqTop.appendChild(makeEl('span', 's2-recap-seq-num', 'Attempt ' + entry.seq));
        seqCell.appendChild(seqTop);
        var noteBits = [];
        if (entry.seq === 1) noteBits.push('oldest');
        if (entry.seq === a.n) noteBits.push('newest');
        seqCell.appendChild(makeEl('span', 's2-recap-seq-sub', 'of ' + a.n + (noteBits.length ? ' \u00b7 ' + noteBits.join(', ') : '')));
        var badgeA = makeEl('span', 's2-recap-pick-badge', 'Chosen A');
        badgeA.setAttribute('data-pick-badge', 'a');
        badgeA.hidden = true;
        var badgeB = makeEl('span', 's2-recap-pick-badge', 'Chosen B');
        badgeB.setAttribute('data-pick-badge', 'b');
        badgeB.hidden = true;
        seqCell.appendChild(badgeA);
        seqCell.appendChild(badgeB);
        li.appendChild(seqCell);

        function cell(label, value, cls, extraAttr) {
          var c = makeEl('div', 's2-recap-cell ' + (cls || ''));
          c.appendChild(makeEl('span', 's2-recap-row-label', label));
          var v = makeEl('span', 's2-recap-row-value', value);
          if (extraAttr) v.setAttribute(extraAttr[0], extraAttr[1]);
          c.appendChild(v);
          return c;
        }
        li.appendChild(cell('Settings \u00b7 R1, f', settingsPair(entry), 's2-recap-cell-settings s2-recap-si'));
        li.appendChild(cell('Your reading', formatVpp(entry.reading), 's2-recap-cell-reading s2-recap-reading-value'));
        li.appendChild(cell('Simulated comparison', verdictLabel(entry.verdict), 's2-recap-cell-verdict', ['data-verdict', entry.verdict]));
        var statusCell = makeEl('div', 's2-recap-cell s2-recap-cell-status');
        statusCell.appendChild(makeEl('span', 's2-recap-row-label', 'Record'));
        statusCell.appendChild(makeRecordTag(entry));
        li.appendChild(statusCell);
        els.list.appendChild(li);
      });
      syncTimelineSelection();
    }

    function syncTimelineSelection() {
      var rows = els.list.querySelectorAll('[data-s2-recap="timeline-row"]');
      Array.prototype.forEach.call(rows, function (row) {
        var id = row.getAttribute('data-id');
        var isA = selectedA != null && String(selectedA) === id;
        var isB = selectedB != null && String(selectedB) === id;
        row.setAttribute('data-selected-a', isA ? 'true' : 'false');
        row.setAttribute('data-selected-b', isB ? 'true' : 'false');
        var badgeA = row.querySelector('[data-pick-badge="a"]');
        var badgeB = row.querySelector('[data-pick-badge="b"]');
        if (badgeA) badgeA.hidden = !isA;
        if (badgeB) badgeB.hidden = !isB;
      });
    }

    /* ---------- render: compare, replay, notes ---------- */

    function optionLabel(entry, n) {
      var tag = entry.seq === 1 ? ' (oldest)' : entry.seq === n ? ' (newest)' : '';
      return 'Attempt ' + entry.seq + ' of ' + n + tag + ' \u2014 ' + settingsPair(entry) + ', ' +
        formatVpp(entry.reading) + ', ' + verdictLabel(entry.verdict) + ' (' + recordInfo(entry).short + ')';
    }

    function fillSelect(select, model, placeholder, selectedId) {
      select.replaceChildren();
      var first = document.createElement('option');
      first.value = '';
      first.textContent = placeholder;
      select.appendChild(first);
      model.analysis.chrono.forEach(function (entry) {
        var opt = document.createElement('option');
        opt.value = String(entry.id);
        opt.textContent = optionLabel(entry, model.analysis.n);
        select.appendChild(opt);
      });
      select.value = selectedId != null ? String(selectedId) : '';
      if (select.value !== (selectedId != null ? String(selectedId) : '')) select.value = '';
    }

    function renderCompare(model) {
      var a = model.analysis;
      var show = a.n >= 2;
      els.compareSection.hidden = !show;
      if (!show) {
        els.compareBody.replaceChildren();
        return;
      }
      var key = historyKeyOf(a.entries);
      if (key !== lastSelectKey) {
        fillSelect(els.selectA, model, 'Choose an attempt for A', selectedA);
        fillSelect(els.selectB, model, 'Choose an attempt for B', selectedB);
        lastSelectKey = key;
      } else {
        els.selectA.value = selectedA != null ? String(selectedA) : '';
        els.selectB.value = selectedB != null ? String(selectedB) : '';
      }
      renderCompareBody(model);
      renderReplay(model);
      syncTimelineSelection();
    }

    function renderCompareBody(model) {
      els.compareBody.replaceChildren();
      var entryA = findEntry(model, selectedA);
      var entryB = findEntry(model, selectedB);
      if (!entryA && !entryB) {
        els.compareBody.appendChild(makeEl('p', 's2-recap-compare-message',
          'Choose two attempts to compare their settings, readings, simulated verdicts, and record status.'));
        return;
      }
      if (entryA && !entryB) {
        els.compareBody.appendChild(makeEl('p', 's2-recap-compare-message',
          'Attempt A is Attempt ' + entryA.seq + ' of ' + model.analysis.n + '. Choose one more attempt for B.'));
        return;
      }
      if (!entryA && entryB) {
        els.compareBody.appendChild(makeEl('p', 's2-recap-compare-message',
          'Attempt B is Attempt ' + entryB.seq + ' of ' + model.analysis.n + '. Choose one more attempt for A.'));
        return;
      }
      if (String(entryA.id) === String(entryB.id)) {
        els.compareBody.appendChild(makeEl('p', 's2-recap-compare-message',
          'Both choices point to Attempt ' + entryA.seq + '. Choose a different attempt for one side.'));
        return;
      }
      var table = document.createElement('table');
      table.className = 's2-recap-table';
      table.setAttribute('data-s2-recap', 'compare-table');
      var caption = document.createElement('caption');
      caption.textContent = 'Attempt A (Attempt ' + entryA.seq + ' of ' + model.analysis.n + ') compared with Attempt B (Attempt ' +
        entryB.seq + ' of ' + model.analysis.n + ')';
      table.appendChild(caption);
      var thead = document.createElement('thead');
      var hrow = document.createElement('tr');
      var thMetric = document.createElement('th');
      thMetric.setAttribute('scope', 'col');
      thMetric.textContent = 'Measure';
      hrow.appendChild(thMetric);
      [
        { key: 'A', entry: entryA },
        { key: 'B', entry: entryB }
      ].forEach(function (side) {
        var th = document.createElement('th');
        th.setAttribute('scope', 'col');
        th.appendChild(document.createTextNode('Attempt ' + side.key));
        var small = makeEl('span', 's2-recap-th-sub', 'Attempt ' + side.entry.seq + ' of ' + model.analysis.n);
        th.appendChild(small);
        hrow.appendChild(th);
      });
      var thDelta = document.createElement('th');
      thDelta.setAttribute('scope', 'col');
      thDelta.textContent = 'Change (B - A)';
      hrow.appendChild(thDelta);
      thead.appendChild(hrow);
      table.appendChild(thead);
      var tbody = document.createElement('tbody');
      compareRows(model, entryA, entryB).forEach(function (row) {
        var tr = document.createElement('tr');
        var th = document.createElement('th');
        th.setAttribute('scope', 'row');
        th.textContent = row.label;
        th.setAttribute('data-label', 'Measure');
        tr.appendChild(th);
        [row.a, row.b, row.delta].forEach(function (value, index) {
          var td = document.createElement('td');
          td.textContent = value;
          td.setAttribute('data-label', index === 0 ? 'Attempt A' : index === 1 ? 'Attempt B' : 'Change (B - A)');
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      els.compareBody.appendChild(table);
      els.compareBody.appendChild(makeEl('p', 's2-recap-compare-foot',
        'Recorded values only. Your reading is learner input; the simulated comparison comes from the bands reported for that check.'));
    }

    function renderReplay(model) {
      var supported = hasBridge('setCircuit');
      els.replayWrap.hidden = !supported;
      if (!supported) {
        els.replayStatus.textContent = '';
        return;
      }
      var a = findEntry(model, selectedA);
      var b = findEntry(model, selectedB);
      var blocked = state.status === 'invalid' || state.status === 'error';
      els.replayA.disabled = !a || blocked;
      els.replayB.disabled = !b || blocked;
      setButtonLabel(els.replayA, a ? 'Load R and f for Attempt A (' + a.seq + ')' : 'Load R and f for Attempt A');
      setButtonLabel(els.replayB, b ? 'Load R and f for Attempt B (' + b.seq + ')' : 'Load R and f for Attempt B');
      updateReplayStatus();
    }

    function updateReplayStatus() {
      if (!replayRequest) {
        els.replayStatus.textContent = '';
        els.replayStatus.removeAttribute('data-state');
        return;
      }
      var req = replayRequest;
      if (!req.accepted) {
        els.replayStatus.textContent = 'Practice did not accept those settings right now. Nothing changed.';
        els.replayStatus.setAttribute('data-state', 'refused');
        return;
      }
      var target = 'R1 = ' + formatOhm(req.r) + ' and f = ' + formatHz(req.f);
      var matches = state && state.status === 'ready' && state.r === req.r && state.f === req.f;
      if (matches) {
        els.replayStatus.textContent = 'Practice reports ' + target + '. Replay requested only R1 and f; no reading, check, or save was triggered.';
        els.replayStatus.setAttribute('data-state', 'applied');
      } else {
        els.replayStatus.textContent = 'Asked Practice to set ' + target + '. Waiting for Practice to report those settings; replay changes only R1 and f, never a reading, check, or save.';
        els.replayStatus.setAttribute('data-state', 'requested');
      }
    }

    function updateNoteCount() {
      els.noteCount.textContent = noteText.length + ' / ' + NOTE_MAX;
    }

    /* ---------- render: orchestration ---------- */

    function renderAll() {
      currentModel = {
        analysis: analyze(state.entries),
        noteText: noteText,
        pair: null
      };
      currentModel.n = currentModel.analysis.n;
      currentModel.pair = selectedPair(currentModel);
      rootEl.setAttribute('data-state', state.status);
      rootEl.setAttribute('data-count', String(currentModel.n));
      rootEl.setAttribute('data-dropped', String(state.dropped));
      renderNotices();
      renderContext();
      renderActions();

      var has = currentModel.n > 0;
      if (textarea.value !== noteText && document.activeElement !== textarea) textarea.value = noteText;
      updateNoteCount();
      empty.hidden = has;
      content.hidden = !has;
      if (!has) {
        if (dialogState) closeDialog(false);
        replayRequest = null;
        els.selectA.replaceChildren();
        els.selectB.replaceChildren();
        els.selectA.value = '';
        els.selectB.value = '';
        els.replayStatus.textContent = '';
        els.replayStatus.removeAttribute('data-state');
        story.replaceChildren();
        els.timelineSection.hidden = true;
        els.compareSection.hidden = true;
        els.list.replaceChildren();
        els.rail.replaceChildren();
        els.compareBody.replaceChildren();
        lastStoryKey = '';
        lastSelectKey = '';
        lastHistoryKey = '';
        closePrintWindow();
      } else {
        renderStory(currentModel);
        renderTimeline(currentModel);
        renderCompare(currentModel);
        updateNoteCount();
      }
      if (dialogState) {
        if (!isActive()) closeDialog(false);
        else if (dialogState.type === 'export') refreshExportDialog(true);
        else if (dialogState.type === 'presenter') refreshPresenter();
      }
    }

    /* ---------- bridge actions (explicit user actions only) ---------- */

    function returnToCircuit() {
      if (!isActive() || !hasBridge('close')) return;
      try { bridge.close(); } catch (error) { /* host owned */ }
    }

    function replayAttempt(which) {
      if (!isActive()) return;
      if (!hasBridge('setCircuit')) return;
      var entry = findEntry(currentModel, which === 'a' ? selectedA : selectedB);
      if (!entry) return;
      var r = entry.r;
      var f = entry.f;
      if (!Number.isFinite(r) || !Number.isFinite(f) || r < R_MIN || r > R_MAX || f < F_MIN || f > F_MAX) {
        replayRequest = { accepted: false, r: r, f: f };
        updateReplayStatus();
        return;
      }
      var accepted = false;
      try {
        accepted = bridge.setCircuit({ r: r, f: f }) === true;
      } catch (error) {
        accepted = false;
      }
      replayRequest = { accepted: accepted, r: r, f: f };
      updateReplayStatus();
    }

    /* ---------- dialogs: focus management, Escape, trap ---------- */

    function getFocusable(container) {
      var selector = 'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
      return Array.prototype.slice.call(container.querySelectorAll(selector)).filter(function (node) {
        return node.getClientRects().length > 0;
      });
    }

    function onDocKeydown(event) {
      if (!dialogState || destroyed) return;
      if (!isActive()) {
        closeDialog(false);
        return;
      }
      var dialog = dialogState.dialog;
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        closeDialog(true);
        return;
      }
      if (event.key === 'Tab') {
        var focusables = getFocusable(dialog);
        if (!focusables.length) {
          event.preventDefault();
          dialog.focus();
          return;
        }
        var first = focusables[0];
        var last = focusables[focusables.length - 1];
        var activeNode = document.activeElement;
        if (event.shiftKey) {
          if (activeNode === first || !dialog.contains(activeNode)) {
            event.preventDefault();
            last.focus();
          }
        } else if (activeNode === last || !dialog.contains(activeNode)) {
          event.preventDefault();
          first.focus();
        }
        return;
      }
      if (dialogState.type === 'presenter') {
        var targetTag = event.target && event.target.tagName;
        if (targetTag === 'INPUT' || targetTag === 'TEXTAREA' || targetTag === 'SELECT') return;
        if (event.key === 'ArrowRight') {
          event.preventDefault();
          presenterGo(1);
        } else if (event.key === 'ArrowLeft') {
          event.preventDefault();
          presenterGo(-1);
        }
      }
    }

    function setBackgroundInert(on) {
      Array.prototype.forEach.call(rootEl.children, function (child) {
        if (child === els.dialogHost) return;
        if (on) child.setAttribute('inert', '');
        else child.removeAttribute('inert');
      });
    }

    function closeDialog(restoreFocus) {
      if (!dialogState) return;
      var opener = dialogState.opener;
      dialogState = null;
      els.dialogHost.replaceChildren();
      setBackgroundInert(false);
      document.removeEventListener('keydown', onDocKeydown, false);
      if (restoreFocus && opener && opener.isConnected && isActive()) {
        try { opener.focus({ preventScroll: false }); } catch (error) { try { opener.focus(); } catch (e2) { /* ignore */ } }
      }
    }

    function openDialog(type, opener) {
      if (destroyed || !isActive()) return;
      if (dialogState) closeDialog(false);
      var pair = selectedPair(currentModel);
      dialogState = type === 'presenter'
        ? { type: 'presenter', step: 0, opener: opener || null }
        : { type: 'export', scope: pair ? 'selected' : 'all', opener: opener || null };
      var overlay = makeEl('div', 's2-recap-overlay');
      overlay.setAttribute('data-s2-recap', type === 'presenter' ? 'presenter-dialog' : 'export-dialog');
      overlay.setAttribute('data-s2-recap-dialog', type);
      var dialog = makeEl('div', 's2-recap-dialog ' + (type === 'presenter' ? 's2-recap-presenter' : 's2-recap-export-dialog'));
      dialog.setAttribute('role', 'dialog');
      dialog.setAttribute('aria-modal', 'true');
      dialog.setAttribute('tabindex', '-1');
      if (type === 'presenter') {
        dialog.setAttribute('aria-labelledby', uid + '-presenter-title');
        dialog.setAttribute('aria-describedby', uid + '-presenter-desc');
      } else {
        dialog.setAttribute('aria-labelledby', uid + '-export-title');
      }
      overlay.appendChild(dialog);
      els.dialogHost.replaceChildren(overlay);
      dialogState.overlay = overlay;
      dialogState.dialog = dialog;
      setBackgroundInert(true);
      if (type === 'presenter') buildPresenterDialog(dialog);
      else buildExportDialog(dialog);
      document.addEventListener('keydown', onDocKeydown, false);
      try { dialog.focus({ preventScroll: true }); } catch (error) { try { dialog.focus(); } catch (e2) { /* ignore */ } }
    }

    /* ---------- presenter mode ---------- */

    function buildPresenterSteps(model) {
      var steps = [];
      if (!model || model.n === 0) return steps;
      var a = model.analysis;
      var note = model.noteText.trim();
      if (a.n === 1) {
        var only = a.latest;
        steps.push({
          title: 'One check so far',
          paragraphs: [
            'Attempt 1 of 1 at ' + settingsPair(only) + '. Your reading: ' + formatVpp(only.reading) + '.',
            'Simulated comparison: ' + verdictLabel(only.verdict) + '. Record status: ' + recordInfo(only).long + '.'
          ]
        });
        steps.push({
          title: 'What the comparison says',
          paragraphs: [
            buildFirstObservation(only),
            only.suggested != null
              ? 'The simulation suggested ' + formatHz(only.suggested) + ' as a next setting.'
              : 'The simulation reported no suggested next frequency for this check.'
          ]
        });
        steps.push({
          title: 'Status and learner note',
          paragraphs: [
            recordSummarySentence(a),
            note ? 'What I learned (kept in memory only): ' + note : 'No learner note added yet.',
            'Export includes only recorded checks and this note; replay changes only R1 and f.'
          ]
        });
        return steps;
      }
      steps.push({
        title: 'Session at a glance',
        paragraphs: [
          a.n + ' recorded checks in this session: ' + countsText(a.counts, a.n) + '.',
          recordSummarySentence(a) + ' ' + (a.progression
            ? 'The sequence contains a supported progression.'
            : a.latestRegression
              ? 'The latest check steps back from agreement.'
              : 'No tracked progression pattern appears in the sequence.')
        ]
      });
      steps.push({
        title: 'Starting point: Attempt 1',
        paragraphs: [
          'Attempt 1 (oldest) at ' + settingsPair(a.first) + '. Your reading: ' + formatVpp(a.first.reading) + '.',
          'Simulated comparison: ' + verdictLabel(a.first.verdict) + '. Record status: ' + recordInfo(a.first).long + '.'
        ]
      });
      steps.push({
        title: a.narrative.title,
        paragraphs: [a.narrative.detail]
      });
      steps.push({
        title: 'Latest check: Attempt ' + a.latest.seq,
        paragraphs: [
          'Attempt ' + a.latest.seq + ' (latest) at ' + settingsPair(a.latest) + '. Your reading: ' + formatVpp(a.latest.reading) + '.',
          'Simulated comparison: ' + verdictLabel(a.latest.verdict) + '. Record status: ' + recordInfo(a.latest).long + '.',
          buildChangeParagraph(a)
        ]
      });
      steps.push({
        title: 'Status and learner note',
        paragraphs: [
          recordSummarySentence(a),
          note ? 'What I learned (kept in memory only): ' + note : 'No learner note added yet.',
          'Export includes only recorded checks and this note; replay changes only R1 and f.'
        ]
      });
      return steps;
    }

    function buildPresenterDialog(dialog) {
      var dhead = makeEl('div', 's2-recap-dialog-head');
      var titleBlock = makeEl('div', 's2-recap-dialog-title');
      titleBlock.appendChild(makeEl('span', 's2-recap-kicker', 'Presenter \u00b7 30 seconds'));
      dhead.appendChild(titleBlock);
      var closeBtn = makeButton('Close (Esc)', 's2-recap-btn s2-recap-btn-quiet', 'close');
      closeBtn.setAttribute('data-s2-recap', 'dialog-close');
      closeBtn.addEventListener('click', function () { closeDialog(true); });
      dhead.appendChild(closeBtn);
      dialog.appendChild(dhead);

      var progress = makeEl('div', 's2-recap-presenter-progress');
      progress.setAttribute('aria-hidden', 'true');
      dialog.appendChild(progress);
      var body = makeEl('div', 's2-recap-presenter-body');
      body.id = uid + '-presenter-desc';
      body.setAttribute('data-s2-recap', 'presenter-body');
      body.setAttribute('aria-live', 'polite');
      dialog.appendChild(body);

      var dactions = makeEl('div', 's2-recap-dialog-actions s2-recap-presenter-actions');
      var back = makeButton('Back', 's2-recap-btn s2-recap-btn-outline', 'arrowLeft');
      back.setAttribute('data-s2-recap', 'presenter-prev');
      back.addEventListener('click', function () { presenterGo(-1); });
      var next = makeButton('Next', 's2-recap-btn s2-recap-btn-primary', 'arrowRight');
      next.setAttribute('data-s2-recap', 'presenter-next');
      next.addEventListener('click', function () { presenterGo(1); });
      dactions.appendChild(back);
      dactions.appendChild(next);
      dialog.appendChild(dactions);

      dialog._progress = progress;
      dialog._body = body;
      dialog._back = back;
      dialog._next = next;
      renderPresenterStep(false);
    }

    function refreshPresenter() {
      if (!dialogState || dialogState.type !== 'presenter' || !dialogState.dialog) return;
      var steps = buildPresenterSteps(currentModel);
      if (dialogState.step >= steps.length) dialogState.step = Math.max(0, steps.length - 1);
      renderPresenterStep(false);
    }

    function renderPresenterStep(animate) {
      if (!dialogState || dialogState.type !== 'presenter' || !dialogState.dialog) return;
      var dialog = dialogState.dialog;
      var steps = buildPresenterSteps(currentModel);
      if (!steps.length) return;
      var index = Math.max(0, Math.min(dialogState.step, steps.length - 1));
      dialogState.step = index;
      var step = steps[index];

      dialog._progress.replaceChildren();
      for (var i = 0; i < steps.length; i += 1) {
        var pip = makeEl('span', 's2-recap-pip');
        if (i === index) pip.setAttribute('data-state', 'current');
        else if (i < index) pip.setAttribute('data-state', 'done');
        dialog._progress.appendChild(pip);
      }

      dialog._body.replaceChildren();
      dialog._body.appendChild(makeEl('p', 's2-recap-step-count', 'Step ' + (index + 1) + ' of ' + steps.length));
      var h3 = makeEl('h3', 's2-recap-h3', step.title);
      h3.id = uid + '-presenter-title';
      dialog._body.appendChild(h3);
      step.paragraphs.forEach(function (text, pIndex) {
        var p = makeEl('p', 's2-recap-step-text', text);
        if (text.indexOf('What I learned') === 0) {
          p.className += ' s2-recap-step-note';
        }
        dialog._body.appendChild(p);
      });
      if (animate && motionAllowed()) {
        dialog._body.classList.remove('s2-recap-step-motion');
        void dialog._body.offsetWidth;
        dialog._body.classList.add('s2-recap-step-motion');
      }
      dialog._back.disabled = index === 0;
      setButtonLabel(dialog._next, index === steps.length - 1 ? 'Finish' : 'Next');
      dialog._next.setAttribute('data-last', index === steps.length - 1 ? 'true' : 'false');
    }

    function presenterGo(delta) {
      if (!dialogState || dialogState.type !== 'presenter') return;
      var steps = buildPresenterSteps(currentModel);
      var target = dialogState.step + delta;
      if (target < 0) return;
      if (target >= steps.length) {
        if (delta > 0) closeDialog(true);
        return;
      }
      dialogState.step = target;
      renderPresenterStep(true);
    }

    /* ---------- export dialog, print view, HTML download ---------- */

    function setExportStatus(text, stateName) {
      if (!dialogState || dialogState.type !== 'export' || !dialogState.dialog) return;
      var statusNode = dialogState.dialog._exportStatus;
      if (!statusNode) return;
      statusNode.textContent = text || '';
      if (stateName) statusNode.setAttribute('data-state', stateName);
      else statusNode.removeAttribute('data-state');
    }

    function buildExportDialog(dialog) {
      var dhead = makeEl('div', 's2-recap-dialog-head');
      var titleBlock = makeEl('div', 's2-recap-dialog-title');
      titleBlock.appendChild(makeEl('span', 's2-recap-kicker', 'Local export \u00b7 offline'));
      var dh3 = makeEl('h3', 's2-recap-h3', 'Evidence sheet');
      dh3.id = uid + '-export-title';
      titleBlock.appendChild(dh3);
      dhead.appendChild(titleBlock);
      var closeBtn = makeButton('Close (Esc)', 's2-recap-btn s2-recap-btn-quiet', 'close');
      closeBtn.setAttribute('data-s2-recap', 'dialog-close');
      closeBtn.addEventListener('click', function () { closeDialog(true); });
      dhead.appendChild(closeBtn);
      dialog.appendChild(dhead);

      var controls = makeEl('div', 's2-recap-export-controls');
      var fs = document.createElement('fieldset');
      fs.className = 's2-recap-export-scope';
      var legend = document.createElement('legend');
      legend.textContent = 'Include in sheet';
      fs.appendChild(legend);
      var radios = {};
      ['all', 'selected', 'latest'].forEach(function (scope) {
        var label = makeEl('label', 's2-recap-radio');
        var input = document.createElement('input');
        input.type = 'radio';
        input.name = uid + '-scope';
        input.value = scope;
        input.setAttribute('data-scope', scope);
        var span = makeEl('span', 's2-recap-radio-label', '');
        label.appendChild(input);
        label.appendChild(span);
        fs.appendChild(label);
        radios[scope] = { input: input, span: span, label: label };
      });
      fs.addEventListener('change', function (event) {
        if (!dialogState || dialogState.type !== 'export') return;
        var input = event.target;
        if (!input || input.type !== 'radio' || !input.checked) return;
        if (input.disabled) return;
        dialogState.scope = input.value;
        refreshExportDialog();
      });
      controls.appendChild(fs);
      dialog.appendChild(controls);

      var preview = makeEl('div', 's2-recap-export-preview');
      preview.setAttribute('data-s2-recap', 'export-preview');
      preview.tabIndex = 0;
      preview.setAttribute('aria-label', 'Printable evidence sheet preview');
      dialog.appendChild(preview);

      var hint = makeEl('p', 's2-recap-export-hint',
        'Print view opens a separate self-contained page with A4 styling; choose Save as PDF in the print dialog. ' +
        'Download HTML writes one local file only when you click it. No remote assets, account details, timestamps, or automatic downloads.');
      dialog.appendChild(hint);

      var exportStatus = makeEl('p', 's2-recap-export-status');
      exportStatus.setAttribute('data-s2-recap', 'export-status');
      exportStatus.setAttribute('role', 'status');
      exportStatus.setAttribute('aria-live', 'polite');
      dialog.appendChild(exportStatus);

      var dactions = makeEl('div', 's2-recap-dialog-actions');
      var printBtn = makeButton('Open print view', 's2-recap-btn s2-recap-btn-primary', 'print');
      printBtn.setAttribute('data-s2-recap', 'export-print');
      printBtn.addEventListener('click', openPrintView);
      var downloadBtn = makeButton('Download HTML file', 's2-recap-btn s2-recap-btn-outline', 'download');
      downloadBtn.setAttribute('data-s2-recap', 'export-download');
      downloadBtn.addEventListener('click', downloadHtml);
      dactions.appendChild(printBtn);
      dactions.appendChild(downloadBtn);
      dialog.appendChild(dactions);

      dialog._radios = radios;
      dialog._preview = preview;
      dialog._exportStatus = exportStatus;
      refreshExportDialog();
    }

    function refreshExportDialog(preserveStatus) {
      if (!dialogState || dialogState.type !== 'export' || !dialogState.dialog) return;
      var dialog = dialogState.dialog;
      var model = currentModel;
      var pair = model ? model.pair : null;
      var n = model ? model.n : 0;
      var previousScope = dialogState.scope;
      if (dialogState.scope === 'selected' && !pair) dialogState.scope = 'all';
      if (dialogState.scope === 'latest' && n === 0) dialogState.scope = 'all';
      if (!n) dialogState.scope = 'all';
      if (previousScope !== dialogState.scope) preserveStatus = false;
      var radios = dialog._radios;
      radios.all.span.textContent = 'All checks (' + n + ')';
      radios.selected.input.disabled = !pair;
      radios.selected.span.textContent = pair
        ? 'Selected pair (Attempt ' + pair.a.seq + ' and Attempt ' + pair.b.seq + ')'
        : 'Selected pair (choose two attempts first)';
      radios.selected.label.setAttribute('data-disabled', pair ? 'false' : 'true');
      radios.latest.input.disabled = n === 0;
      radios.latest.span.textContent = n ? 'Latest check only (Attempt ' + model.analysis.latest.seq + ' of ' + n + ')' : 'Latest check only';
      ['all', 'selected', 'latest'].forEach(function (key) {
        radios[key].input.checked = dialogState.scope === key;
      });
      if (!n) {
        dialog._preview.replaceChildren();
        setExportStatus('No recorded checks to export yet.', 'empty');
        return;
      }
      var exportModel = buildExportModel(model, dialogState.scope);
      dialog._preview.replaceChildren(buildSheet(document, model, exportModel));
      if (!preserveStatus) {
        setExportStatus(exportModel.scopeLabel + '. Preview is local; nothing leaves this page.', 'ready');
      }
    }

    function fillDocumentChrome(doc, withToolbar) {
      doc.open();
      doc.close();
      var htmlEl = doc.documentElement;
      if (htmlEl) htmlEl.lang = 'en';
      doc.title = 'ScopeSense RC Practice recap';
      var headEl = doc.head;
      if (!headEl) {
        headEl = doc.createElement('head');
        doc.documentElement.insertBefore(headEl, doc.documentElement.firstChild);
      }
      var meta = doc.createElement('meta');
      meta.setAttribute('charset', 'utf-8');
      headEl.appendChild(meta);
      var vp = doc.createElement('meta');
      vp.setAttribute('name', 'viewport');
      vp.setAttribute('content', 'width=device-width,initial-scale=1');
      headEl.appendChild(vp);
      var style = doc.createElement('style');
      style.textContent = SHEET_DOC_CSS;
      headEl.appendChild(style);
      var bodyEl = doc.body;
      bodyEl.className = 's2-recap-doc-screen';
      return bodyEl;
    }

    function appendSheetDoc(doc, model, exportModel) {
      var bodyEl = fillDocumentChrome(doc, false);
      var wrap = doc.createElement('div');
      wrap.className = 's2-recap-doc';
      wrap.appendChild(buildSheet(doc, model, exportModel));
      bodyEl.appendChild(wrap);
      return bodyEl;
    }

    function buildStandaloneHtml(model, exportModel) {
      var doc = document.implementation.createHTMLDocument('ScopeSense RC Practice recap');
      var meta = doc.createElement('meta');
      meta.setAttribute('charset', 'utf-8');
      doc.head.appendChild(meta);
      var vp = doc.createElement('meta');
      vp.setAttribute('name', 'viewport');
      vp.setAttribute('content', 'width=device-width,initial-scale=1');
      doc.head.appendChild(vp);
      var style = doc.createElement('style');
      style.textContent = SHEET_DOC_CSS;
      doc.head.appendChild(style);
      doc.body.className = 's2-recap-doc-screen';
      var wrap = doc.createElement('div');
      wrap.className = 's2-recap-doc';
      wrap.appendChild(buildSheet(doc, model, exportModel));
      doc.body.appendChild(wrap);
      return '<!doctype html>\n' + doc.documentElement.outerHTML;
    }

    function closePrintWindow() {
      if (printWin) {
        try { if (!printWin.closed) printWin.close(); } catch (error) { /* cross-origin fallback */ }
        printWin = null;
      }
      if (printFrame) {
        if (printFrame.parentNode) printFrame.parentNode.removeChild(printFrame);
        printFrame = null;
      }
    }

    function currentExportModel() {
      if (!dialogState || dialogState.type !== 'export' || !currentModel || !currentModel.n) return null;
      var scope = dialogState.scope;
      if (scope === 'selected' && !currentModel.pair) scope = 'all';
      if (scope === 'latest' && !currentModel.analysis.latest) scope = 'all';
      return buildExportModel(currentModel, scope);
    }

    function openPrintView() {
      if (!isActive() || !dialogState || dialogState.type !== 'export') return;
      var exportModel = currentExportModel();
      if (!exportModel) return;
      var model = currentModel;
      closePrintWindow();
      var win = null;
      try { win = window.open('', '_blank'); } catch (error) { win = null; }
      if (win) {
        try {
          var doc = win.document;
          var bodyEl = fillDocumentChrome(doc, true);
          var toolbar = doc.createElement('div');
          toolbar.className = 's2-recap-toolbar';
          var tp = doc.createElement('p');
          tp.textContent = 'Self-contained print view. Use Print / Save as PDF and choose A4. Practice evidence only; no network resources.';
          toolbar.appendChild(tp);
          var printBtn = doc.createElement('button');
          printBtn.type = 'button';
          printBtn.textContent = 'Print / Save as PDF';
          printBtn.setAttribute('data-print-action', 'print');
          printBtn.addEventListener('click', function () {
            try { win.focus(); win.print(); } catch (error) { /* user can still print */ }
          });
          var closeBtn = doc.createElement('button');
          closeBtn.type = 'button';
          closeBtn.className = 's2-recap-toolbar-secondary';
          closeBtn.textContent = 'Close';
          closeBtn.setAttribute('data-print-action', 'close');
          closeBtn.addEventListener('click', function () {
            try { win.close(); } catch (error) { /* ignore */ }
          });
          toolbar.appendChild(printBtn);
          toolbar.appendChild(closeBtn);
          bodyEl.appendChild(toolbar);
          var wrap = doc.createElement('div');
          wrap.className = 's2-recap-doc';
          wrap.appendChild(buildSheet(doc, model, exportModel));
          bodyEl.appendChild(wrap);
          printWin = win;
          setExportStatus('Print view opened in a new window. Choose Print / Save as PDF there; A4 styling is included.', 'print-view');
          return;
        } catch (error) {
          try { if (!win.closed) win.close(); } catch (e2) { /* ignore */ }
        }
      }
      /* Popup blocked: fall back to an embedded self-contained print frame. */
      try {
        var frame = document.createElement('iframe');
        frame.className = 's2-recap-print-frame';
        frame.setAttribute('title', 'Print view');
        frame.setAttribute('aria-hidden', 'true');
        frame.tabIndex = -1;
        rootEl.appendChild(frame);
        var frameDoc = frame.contentDocument || (frame.contentWindow && frame.contentWindow.document);
        if (!frameDoc) throw new Error('no frame document');
        appendSheetDoc(frameDoc, model, exportModel);
        printFrame = frame;
        setExportStatus('Pop-up was blocked, so an embedded print view was prepared. Opening the browser print dialog now.', 'print-frame');
        try {
          frame.contentWindow.focus();
          frame.contentWindow.print();
        } catch (error) { /* dialog may be blocked */ }
      } catch (error) {
        setExportStatus('The print view could not be opened. Allow pop-ups for this page and try again.', 'error');
      }
    }

    function downloadHtml() {
      if (!isActive() || !dialogState || dialogState.type !== 'export') return;
      var exportModel = currentExportModel();
      if (!exportModel) return;
      try {
        var html = buildStandaloneHtml(currentModel, exportModel);
        var blob = new Blob([html], { type: 'text/html;charset=utf-8' });
        var url = URL.createObjectURL(blob);
        var anchor = document.createElement('a');
        anchor.href = url;
        anchor.download = 'scopesense-rc-practice-recap.html';
        anchor.rel = 'noopener';
        anchor.style.display = 'none';
        anchor.setAttribute('data-s2-recap', 'download-anchor');
        rootEl.appendChild(anchor);
        anchor.click();
        anchor.remove();
        if (revokeTimer) clearTimeout(revokeTimer);
        revokeTimer = setTimeout(function () {
          try { URL.revokeObjectURL(url); } catch (error) { /* ignore */ }
          revokeTimer = null;
        }, 1500);
        setExportStatus('HTML file prepared for download (scopesense-rc-practice-recap.html). It is self-contained and opens offline.', 'downloaded');
      } catch (error) {
        setExportStatus('The HTML file could not be prepared in this browser.', 'error');
      }
    }

    /* ---------- persistent element listeners ---------- */

    presenterBtn.addEventListener('click', function () {
      if (!isActive() || !currentModel || currentModel.n === 0) return;
      openDialog('presenter', presenterBtn);
    });
    exportBtn.addEventListener('click', function () {
      if (!isActive() || !currentModel || currentModel.n === 0) return;
      openDialog('export', exportBtn);
    });
    returnBtn.addEventListener('click', returnToCircuit);

    selectA.addEventListener('change', function () {
      if (!isActive()) return;
      selectedA = selectA.value ? selectA.value : null;
      selectedB = selectB.value ? selectB.value : null;
      if (currentModel) currentModel.pair = selectedPair(currentModel);
      if (currentModel) renderCompare(currentModel);
      if (dialogState && dialogState.type === 'export') refreshExportDialog();
    });
    selectB.addEventListener('change', function () {
      if (!isActive()) return;
      selectedA = selectA.value ? selectA.value : null;
      selectedB = selectB.value ? selectB.value : null;
      if (currentModel) currentModel.pair = selectedPair(currentModel);
      if (currentModel) renderCompare(currentModel);
      if (dialogState && dialogState.type === 'export') refreshExportDialog();
    });
    replayA.addEventListener('click', function () { replayAttempt('a'); });
    replayB.addEventListener('click', function () { replayAttempt('b'); });

    textarea.addEventListener('input', function () {
      if (!isActive()) return;
      var value = textarea.value;
      if (value.length > NOTE_MAX) {
        value = value.slice(0, NOTE_MAX);
        textarea.value = value;
      }
      noteText = value;
      updateNoteCount();
      if (currentModel) currentModel.noteText = noteText;
      if (dialogState && dialogState.type === 'export') refreshExportDialog();
      if (dialogState && dialogState.type === 'presenter') refreshPresenter();
    });

    /* ---------- public update / destroy ---------- */

    function update(nextState) {
      if (destroyed) return;
      var norm = normalizeState(nextState);
      var resetChanged = state !== null && norm.resetId !== state.resetId;
      if (resetChanged) {
        selectedA = null;
        selectedB = null;
        noteText = '';
        textarea.value = '';
        replayRequest = null;
        closePrintWindow();
        if (dialogState) closeDialog(false);
      }
      state = norm;
      var presentEntries = analyze(state.entries);
      if (selectedA != null && !findEntry({ analysis: presentEntries }, selectedA)) selectedA = null;
      if (selectedB != null && !findEntry({ analysis: presentEntries }, selectedB)) selectedB = null;
      rootEl.setAttribute('data-s2-active', isActive() ? 'true' : 'false');
      if (!isActive()) {
        if (dialogState) closeDialog(false);
        if (document.activeElement === textarea) {
          try { textarea.blur(); } catch (error) { /* ignore */ }
        }
        textarea.value = noteText;
      }
      renderAll();
    }

    function destroy() {
      if (destroyed) return;
      destroyed = true;
      if (dialogState) closeDialog(false);
      document.removeEventListener('keydown', onDocKeydown, false);
      if (revokeTimer) {
        clearTimeout(revokeTimer);
        revokeTimer = null;
      }
      closePrintWindow();
      selectedA = null;
      selectedB = null;
      noteText = '';
      replayRequest = null;
      textarea.value = '';
      state = null;
      currentModel = null;
      rootEl.replaceChildren();
      if (rootEl.parentNode) rootEl.parentNode.removeChild(rootEl);
      rootEl = null;
    }

    return { update: update, destroy: destroy };
  }

  window.ScopeRecap = { mount: mount };
})();

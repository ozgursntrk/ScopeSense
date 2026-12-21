/* ScopeSense • RC workspace controller (Sprint 1, branch 02)
 * Non-module script. Exposes window.ScopeRC.mount(root, {detail, api, onHome, onClassic}).
 * Owns only the contents of #main. The schematic/scope instrument is supplied by 03.
 */
(function () {
  'use strict';

  var NOMINAL_R = 1000;
  var NOMINAL_F = 1000;
  var R_MIN = 220;
  var R_MAX = 4700;
  var F_MIN = 50;
  var F_MAX = 5000;
  var READING_MIN = 0;
  var READING_MAX = 100;
  var PRESETS = [100, 200, 1000];
  var CHECK_VERDICTS = ['inconclusive', 'possible_input', 'consistent', 'mismatch'];
  var HISTORY_LABEL = {
    inconclusive: 'Fits both bands',
    possible_input: 'Closer to IN',
    consistent: 'Agrees with OUT',
    mismatch: 'Outside both bands'
  };
  var instanceCounter = 0;

  var ICON_BACK = '<svg viewBox="0 0 20 20" aria-hidden="true" focusable="false"><path d="M11.5 4.5 6 10l5.5 5.5M6.3 10H16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  var ICON_RESET = '<svg viewBox="0 0 20 20" aria-hidden="true" focusable="false"><path d="M4 3.5v5h5M4.2 8.2a7 7 0 1 1 .5 6.3" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  function trimZeros(value) {
    return String(value).replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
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

  function formatVolts(value) {
    if (!Number.isFinite(value)) return '\u2014';
    return value.toFixed(2);
  }

  function formatVpp(value) {
    return formatVolts(value) + ' Vpp';
  }

  function formatReadingInput(value) {
    return String(value);
  }

  function settingsKey(r, f) {
    return String(r) + '@' + String(f);
  }

  function parseSetting(raw, min, max, label) {
    var text = String(raw == null ? '' : raw).trim();
    if (!text) return { ok: false, code: 'blank', message: 'Enter a value for ' + label + '.' };
    var n = Number(text);
    if (!Number.isFinite(n)) return { ok: false, code: 'nan', message: 'Enter a number for ' + label + '.' };
    if (n < min || n > max) return { ok: false, code: 'range', message: label + ' must be between ' + min + ' and ' + max + '.' };
    return { ok: true, value: n };
  }

  function parseReadingField(input) {
    if (input && input.validity && input.validity.badInput) {
      return { ok: false, code: 'nan', message: 'Enter a number from 0 to 100 Vpp.' };
    }
    var text = String(input && input.value != null ? input.value : '').trim();
    if (!text) return { ok: false, code: 'blank', message: 'Enter your measured OUT voltage in Vpp.' };
    var n = Number(text);
    if (!Number.isFinite(n)) return { ok: false, code: 'nan', message: 'Enter a number from 0 to 100 Vpp.' };
    if (n < READING_MIN || n > READING_MAX) {
      return { ok: false, code: 'range', message: 'Enter a voltage from 0 to 100 Vpp.' };
    }
    return { ok: true, value: n };
  }

  function safeErrorMessage(error, fallback) {
    var raw = '';
    if (error && typeof error.message === 'string') raw = error.message.trim();
    else if (typeof error === 'string') raw = error.trim();
    raw = raw.replace(/\s+/g, ' ');
    if (!raw) return fallback;
    if (raw.length > 220) raw = raw.slice(0, 217).trimEnd() + '\u2026';
    return raw;
  }

  function isValidBand(band) {
    return Array.isArray(band) && band.length === 2 && Number.isFinite(band[0]) && Number.isFinite(band[1]) && band[0] <= band[1];
  }

  function finitePairs(list) {
    if (!Array.isArray(list) || list.length < 128) return false;
    for (var i = 0; i < list.length; i++) {
      var p = list[i];
      if (!Array.isArray(p) || p.length < 2 || !Number.isFinite(p[0]) || !Number.isFinite(p[1])) return false;
    }
    return true;
  }

  function isSnapshotShape(res) {
    if (!res || typeof res !== 'object') return false;
    var numeric = ['resistance_ohm', 'frequency_hz', 'capacitance_f', 'input_vpp', 'output_vpp', 'rms_v', 'gain_db', 'phase_deg', 'cutoff_hz'];
    for (var i = 0; i < numeric.length; i++) {
      if (!Number.isFinite(res[numeric[i]])) return false;
    }
    if (!isValidBand(res.input_band) || !isValidBand(res.output_band)) return false;
    if (res.suggested_hz != null && !Number.isFinite(res.suggested_hz)) return false;
    if (res.reading_vpp != null && !Number.isFinite(res.reading_vpp)) return false;
    if (typeof res.verdict !== 'string') return false;
    if (!finitePairs(res.drive) || !finitePairs(res.wave)) return false;
    return true;
  }

  function isNominalCondition(reading) {
    if (reading.nominal === false || reading.temporary === true || reading.exploratory === true || reading.exploration === true) return false;
    var condition = reading.condition;
    if (condition === undefined) condition = reading.condition_kind;
    if (condition === undefined) condition = reading.conditions;
    if (condition !== undefined && condition !== null && condition !== '') {
      if (typeof condition === 'string') {
        var c = condition.trim().toLowerCase();
        var accepted = ['nominal', 'default', 'base', 'standard', 'specified', 'nominal-vpp', 'nominal_vpp', 'default condition'];
        if (accepted.indexOf(c) === -1) return false;
      } else if (typeof condition === 'object') {
        if (condition.nominal === true) {
          /* explicit nominal flag */
        } else if (condition.nominal === false) {
          return false;
        }
        var cr = condition.resistance_ohm;
        if (cr === undefined) cr = condition.r;
        if (cr === undefined) cr = condition.resistance;
        var cf = condition.frequency_hz;
        if (cf === undefined) cf = condition.frequency;
        if (cf === undefined) cf = condition.f;
        if (cr != null && Number(cr) !== NOMINAL_R) return false;
        if (cf != null && Number(cf) !== NOMINAL_F) return false;
      } else {
        return false;
      }
    }
    var rr = reading.resistance_ohm;
    if (rr === undefined) rr = reading.resistance;
    if (rr === undefined) rr = reading.r;
    var ff = reading.frequency_hz;
    if (ff === undefined) ff = reading.frequency;
    if (ff === undefined) ff = reading.f;
    if (rr != null && Number(rr) !== NOMINAL_R) return false;
    if (ff != null && Number(ff) !== NOMINAL_F) return false;
    return true;
  }

  function findNominalVppIndex(detail) {
    var list = detail && Array.isArray(detail.readings) ? detail.readings : [];
    for (var i = 0; i < list.length; i++) {
      var item = list[i];
      if (!item || typeof item !== 'object') continue;
      if (String(item.metric || '').trim().toLowerCase() !== 'vpp') continue;
      if (!isNominalCondition(item)) continue;
      return i;
    }
    return -1;
  }

  function refusalReason(detail) {
    if (!detail || typeof detail !== 'object') {
      return 'This experiment record is unavailable. Return to your labs and open the RC low-pass experiment again.';
    }
    if (detail.showcase_key !== 'rc-lowpass') {
      return 'This live workspace is only available for the RC low-pass experiment. Open the classic bench for this record instead.';
    }
    if (detail.kind != null && detail.kind !== 'experiment') {
      return 'This record is not a standalone experiment, so the live workspace is unavailable.';
    }
    if (detail.published === false || detail.archived === true) {
      return 'This experiment is not currently available. It may have been unpublished or archived.';
    }
    if (detail.disabled === true || detail.enabled === false || detail.active === false || detail.status === 'disabled') {
      return 'This experiment has been disabled and cannot open the live workspace.';
    }
    var mode = detail.mode != null ? detail.mode : (detail.policy && detail.policy.mode);
    if (detail.is_exam === true || detail.exam === true || mode === 'exam' || (detail.policy && detail.policy.mode === 'exam')) {
      return 'Exam work opens in the classic bench only. The live workspace is limited to practice exploration.';
    }
    if (detail.submitted_at) {
      return 'This work has already been submitted. Open the classic bench to review your submitted record.';
    }
    if (detail.policy && detail.policy.allow_exploration === false) {
      return 'Exploration is disabled for this record. Use the classic bench instead.';
    }
    if (detail.id == null || detail.id === '' || !Number.isFinite(Number(detail.id))) {
      return 'This experiment record is incomplete. Return to your labs and try again.';
    }
    return '';
  }

  function makeEl(tag, className, text) {
    var el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function buildBandsChart(snapshot, reading, uid) {
    if (!snapshot || !isValidBand(snapshot.input_band) || !isValidBand(snapshot.output_band) || !Number.isFinite(reading)) return null;
    var NS = 'http://www.w3.org/2000/svg';
    var inBand = snapshot.input_band;
    var outBand = snapshot.output_band;
    var all = [inBand[0], inBand[1], outBand[0], outBand[1], reading];
    var minV = Math.min.apply(Math, all);
    var maxV = Math.max.apply(Math, all);
    var rawSpan = Math.max(0.2, maxV - minV);
    var domainLo = Math.max(0, minV - rawSpan * 0.18);
    var domainHi = maxV + rawSpan * 0.18;
    if (domainHi - domainLo < 0.2) domainHi = domainLo + 0.2;
    var W = 340, H = 114, left = 42, right = 330, inY = 34, outY = 58, barH = 14;
    var X = function (v) { return left + ((v - domainLo) / (domainHi - domainLo)) * (right - left); };
    var clampX = function (v, pad) { return Math.max(left + pad, Math.min(right - pad, X(v))); };

    var svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    svg.setAttribute('role', 'img');
    var overlapLo = Math.max(inBand[0], outBand[0]);
    var overlapHi = Math.min(inBand[1], outBand[1]);
    var hasOverlap = overlapHi >= overlapLo;
    var label = 'Voltage intervals on one shared Vpp axis. IN ' + formatVolts(inBand[0]) + ' to ' + formatVolts(inBand[1]) +
      ' Vpp, dashed. OUT ' + formatVolts(outBand[0]) + ' to ' + formatVolts(outBand[1]) +
      ' Vpp, solid. Your reading ' + formatVpp(reading) + '.' + (hasOverlap ? ' The two bands overlap.' : '');
    svg.setAttribute('aria-label', label);

    var patternId = 's1w-hatch-' + uid;
    var defs = document.createElementNS(NS, 'defs');
    var pattern = document.createElementNS(NS, 'pattern');
    pattern.setAttribute('id', patternId);
    pattern.setAttribute('width', '5');
    pattern.setAttribute('height', '5');
    pattern.setAttribute('patternUnits', 'userSpaceOnUse');
    pattern.setAttribute('patternTransform', 'rotate(45)');
    var hatch = document.createElementNS(NS, 'line');
    hatch.setAttribute('x1', '0'); hatch.setAttribute('y1', '0');
    hatch.setAttribute('x2', '0'); hatch.setAttribute('y2', '5');
    hatch.setAttribute('stroke', '#1b1c1f');
    hatch.setAttribute('stroke-width', '1');
    hatch.setAttribute('opacity', '0.55');
    pattern.appendChild(hatch);
    defs.appendChild(pattern);
    svg.appendChild(defs);

    function addSvg(tag, attrs, text) {
      var node = document.createElementNS(NS, tag);
      Object.keys(attrs).forEach(function (k) { node.setAttribute(k, attrs[k]); });
      if (text !== undefined) node.textContent = text;
      svg.appendChild(node);
      return node;
    }

    [inY, outY].forEach(function (y) {
      addSvg('line', { x1: left, y1: y, x2: right, y2: y, stroke: '#d3d4d0', 'stroke-width': '1' });
    });

    function addBand(band, y, isOut) {
      var x1 = X(band[0]);
      var x2 = X(band[1]);
      var w = Math.max(3, x2 - x1);
      var x = Math.min(x1, right - w);
      if (isOut) {
        addSvg('rect', { x: x, y: y - barH / 2, width: w, height: barH, fill: '#2b2d31', rx: '1' });
      } else {
        addSvg('rect', {
          x: x, y: y - barH / 2, width: w, height: barH, fill: '#f1f1ee',
          stroke: '#5c5f65', 'stroke-width': '1.5', 'stroke-dasharray': '4 3', rx: '1'
        });
      }
    }
    addBand(inBand, inY, false);
    addBand(outBand, outY, true);

    if (hasOverlap) {
      var ox1 = X(overlapLo);
      var ox2 = X(overlapHi);
      var ow = Math.max(1.5, ox2 - ox1);
      addSvg('rect', {
        x: ox1, y: inY - barH / 2 - 3, width: ow, height: (outY - inY) + barH + 6,
        fill: 'url(#' + patternId + ')', stroke: '#1b1c1f', 'stroke-width': '1', 'stroke-dasharray': '2 2'
      });
    }

    addSvg('text', { x: left - 9, y: inY + 4, 'text-anchor': 'end', 'font-size': '13', 'font-family': '"Segoe UI", system-ui, sans-serif', fill: '#1b1c1f' }, 'IN');
    addSvg('text', { x: left - 9, y: outY + 4, 'text-anchor': 'end', 'font-size': '13', 'font-family': '"Segoe UI", system-ui, sans-serif', fill: '#1b1c1f' }, 'OUT');

    addSvg('line', { x1: left, y1: 70, x2: right, y2: 70, stroke: '#a9aaa6', 'stroke-width': '1' });
    var tickCount = 3;
    for (var t = 0; t <= tickCount; t++) {
      var tv = domainLo + (domainHi - domainLo) * (t / tickCount);
      var tx = X(tv);
      addSvg('line', { x1: tx, y1: 68, x2: tx, y2: 74, stroke: '#a9aaa6', 'stroke-width': '1' });
      var anchor = t === 0 ? 'start' : (t === tickCount ? 'end' : 'middle');
      addSvg('text', {
        x: tx, y: 88, 'text-anchor': anchor, 'font-size': '13', 'font-family': 'Consolas, monospace', fill: '#5c5f65'
      }, formatVolts(tv));
    }
    addSvg('text', { x: right, y: 106, 'text-anchor': 'end', 'font-size': '12', 'font-family': 'Consolas, monospace', fill: '#5c5f65' }, 'Vpp');

    var mx = X(reading);
    var labelX = clampX(reading, 38);
    addSvg('text', {
      x: labelX, y: 14, 'text-anchor': 'middle', 'font-size': '13', 'font-family': '"Segoe UI", system-ui, sans-serif',
      'font-weight': '600', fill: '#1b1c1f'
    }, formatVpp(reading));
    addSvg('line', { x1: mx, y1: 18, x2: mx, y2: 65, stroke: '#e9541e', 'stroke-width': '2' });
    addSvg('circle', { cx: mx, cy: 18, r: '3', fill: '#e9541e' });
    return svg;
  }

  function mount(root, options) {
    if (!root || root.nodeType !== 1) return function () {};
    var opt = options || {};
    var detail = opt.detail;
    var api = opt.api;
    var onHome = opt.onHome;
    var onClassic = opt.onClassic;
    var disposed = false;

    var refusal = refusalReason(detail);

    if (refusal) {
      var refusedView = makeEl('section', 's1w s1w-refused');
      refusedView.setAttribute('data-s1', 'workspace');
      var card = makeEl('div', 's1w-refused-card');
      var kicker = makeEl('div', 's1w-kicker');
      var mark = makeEl('span', 's1w-kicker-mark');
      mark.setAttribute('aria-hidden', 'true');
      kicker.appendChild(mark);
      kicker.appendChild(document.createTextNode('Workspace unavailable'));
      var title = makeEl('h1', '', (detail && typeof detail.title === 'string' && detail.title.trim()) ? detail.title.trim() : 'RC low-pass filter');
      var message = makeEl('p', 's1w-refused-text', refusal);
      var back = makeEl('button', 's1w-btn s1w-btn--primary', 'Back to labs');
      back.type = 'button';
      back.setAttribute('data-s1', 'home-link');
      back.addEventListener('click', function () {
        if (disposed) return;
        if (typeof onHome === 'function') onHome();
      });
      card.appendChild(kicker);
      card.appendChild(title);
      card.appendChild(message);
      card.appendChild(back);
      refusedView.appendChild(card);
      root.replaceChildren(refusedView);
      return function disposeRefused() {
        if (disposed) return;
        disposed = true;
        if (refusedView.parentNode) refusedView.parentNode.removeChild(refusedView);
      };
    }

    instanceCounter += 1;
    var uid = 's1w' + instanceCounter;

    var state = {
      r: NOMINAL_R,
      f: NOMINAL_F,
      probe: 'out',
      snapshot: null,
      snapshotKey: '',
      previewStatus: 'loading',
      previewError: null,
      inputError: '',
      readingError: null,
      checking: false,
      pendingCheck: null,
      verdict: null,
      result: null,
      resultKey: '',
      saving: false,
      saved: false,
      savedStatus: null,
      saveError: null,
      checkError: null,
      history: [],
      historyId: 0,
      activeEntry: null,
      feedbackPrimary: false
    };

    var previewSeq = 0;
    var checkSeq = 0;
    var saveSeq = 0;
    var previewInFlightKey = null;
    var previewTimer = null;
    var instrument = null;
    var instrumentLastSnapshot = null;
    var instrumentLastProbe = null;
    var instrumentError = '';
    var activeAnim = null;
    var lastFeedbackSignature = null;
    var lastFeedbackMotionKey = null;
    var view = null;
    var els = {};

    view = document.createElement('section');
    view.className = 's1w';
    view.setAttribute('data-s1', 'workspace');
    view.setAttribute('aria-label', 'RC low-pass workspace');
    view.innerHTML = [
      '<header class="s1w-head">',
      '  <div class="s1w-top">',
      '    <button type="button" class="s1w-btn s1w-btn--text" data-s1="home-link">' + ICON_BACK + '<span>Back to labs</span></button>',
      '    <div class="s1w-top-actions">',
      '      <button type="button" class="s1w-btn s1w-btn--outline s1w-btn--compact" data-s1="next-measurement">Next measurement</button>',
      '      <button type="button" class="s1w-btn s1w-btn--outline s1w-btn--compact" data-s1="reset">' + ICON_RESET + '<span>Reset circuit</span></button>',
      '    </div>',
      '  </div>',
      '  <div class="s1w-title-row">',
      '    <div class="s1w-title-block">',
      '      <div class="s1w-kicker"><span class="s1w-kicker-mark" aria-hidden="true"></span>Practice experiment · RC low-pass</div>',
      '      <h1 data-s1="title"></h1>',
      '      <p class="s1w-task">Measure <strong>OUT</strong> across C1 in Vpp, then check your reading against the simulated IN and OUT bands.</p>',
      '    </div>',
      '    <div class="s1w-point">',
      '      <span class="s1w-point-label">Measurement point</span>',
      '      <strong>OUT · across C1 to ground</strong>',
      '      <span class="s1w-point-meta">Sine drive · 2 Vpp · C1 100 nF</span>',
      '    </div>',
      '  </div>',
      '</header>',
      '<div class="s1w-device">',
      '  <div class="s1w-instrument" data-state="loading">',
      '    <div class="s1w-host" data-s1="instruments"></div>',
      '    <div class="s1w-instrument-state" data-s1="instrument-state" role="status" aria-live="polite">',
      '      <div class="s1w-state-inner">',
      '        <strong class="s1w-state-title"></strong>',
      '        <p class="s1w-state-body"></p>',
      '        <button type="button" class="s1w-btn s1w-btn--light s1w-btn--compact" data-s1="instrument-retry" hidden></button>',
      '      </div>',
      '    </div>',
      '  </div>',
      '  <section class="s1w-controls" aria-label="R1 and frequency controls">',
      '    <div class="s1w-controls-main">',
      '      <div class="s1w-control">',
      '        <div class="s1w-control-head">',
      '          <label for="' + uid + '-r">R1 resistance</label>',
      '          <div class="s1w-num"><input id="' + uid + '-r" data-s1="r" type="number" inputmode="decimal" min="' + R_MIN + '" max="' + R_MAX + '" step="any" value="' + NOMINAL_R + '" autocomplete="off" spellcheck="false" aria-describedby="' + uid + '-control-msg"><span class="s1w-unit">\u03a9</span></div>',
      '          <output class="s1w-si" data-s1="r-si" for="' + uid + '-r ' + uid + '-r-range">1 k\u03a9</output>',
      '        </div>',
      '        <input class="s1w-range" id="' + uid + '-r-range" data-s1="r-range" type="range" min="' + R_MIN + '" max="' + R_MAX + '" step="1" value="' + NOMINAL_R + '" aria-label="R1 resistance slider in ohms">',
      '      </div>',
      '      <div class="s1w-control">',
      '        <div class="s1w-control-head">',
      '          <label for="' + uid + '-f">Frequency</label>',
      '          <div class="s1w-num"><input id="' + uid + '-f" data-s1="hz" type="number" inputmode="decimal" min="' + F_MIN + '" max="' + F_MAX + '" step="any" value="' + NOMINAL_F + '" autocomplete="off" spellcheck="false" aria-describedby="' + uid + '-control-msg"><span class="s1w-unit">Hz</span></div>',
      '          <output class="s1w-si" data-s1="hz-si" for="' + uid + '-f ' + uid + '-f-range">1 kHz</output>',
      '        </div>',
      '        <input class="s1w-range" id="' + uid + '-f-range" data-s1="hz-range" type="range" min="' + F_MIN + '" max="' + F_MAX + '" step="1" value="' + NOMINAL_F + '" aria-label="Frequency slider in hertz">',
      '      </div>',
      '      <div class="s1w-readouts" aria-label="Simulated preview values">',
      '        <div class="s1w-readout"><span class="s1w-label">Cutoff frequency</span><output class="s1w-si" data-s1="cutoff">\u2014</output></div>',
      '        <div class="s1w-readout"><span class="s1w-label">Capacitor C1</span><span class="s1w-si">100 nF</span></div>',
      '      </div>',
      '    </div>',
      '    <div class="s1w-presets-row">',
      '      <span class="s1w-label" id="' + uid + '-presets-label">Frequency presets</span>',
      '      <div class="s1w-presets" role="group" aria-labelledby="' + uid + '-presets-label">',
      PRESETS.map(function (hz) {
        return '<button type="button" class="s1w-chip" data-s1="preset" data-hz="' + hz + '" aria-pressed="false">' + formatHz(hz) + '</button>';
      }).join(''),
      '      </div>',
      '      <p class="s1w-control-msg" id="' + uid + '-control-msg" role="status" aria-live="polite"></p>',
      '    </div>',
      '  </section>',
      '</div>',
      '<section class="s1w-check" aria-labelledby="' + uid + '-reading-label">',
      '  <form class="s1w-entry" id="' + uid + '-form" novalidate>',
      '    <div class="s1w-entry-row">',
      '      <div class="s1w-entry-labelbox">',
      '        <label id="' + uid + '-reading-label" for="' + uid + '-reading">Measured OUT voltage</label>',
      '        <span class="s1w-entry-sub">Peak-to-peak across C1 · OUT to ground</span>',
      '      </div>',
      '      <div class="s1w-reading"><input id="' + uid + '-reading" data-s1="reading" type="number" inputmode="decimal" min="0" max="100" step="any" placeholder="\u2014" autocomplete="off" spellcheck="false" aria-describedby="' + uid + '-entry-msg"><span class="s1w-unit">Vpp</span></div>',
      '      <button type="submit" class="s1w-btn s1w-btn--primary" data-s1="check">Check</button>',
      '    </div>',
      '    <p class="s1w-entry-msg" id="' + uid + '-entry-msg" role="status" aria-live="polite">Enter a value from 0 to 100 Vpp.</p>',
      '  </form>',
      '  <section class="s1w-feedback" data-s1="result" aria-label="Check feedback" aria-live="polite">',
      '    <div class="s1w-feedback-inner"></div>',
      '  </section>',
      '</section>',
      '<section class="s1w-history" aria-labelledby="' + uid + '-history-title">',
      '  <div class="s1w-history-head">',
      '    <h2 id="' + uid + '-history-title">Session history</h2>',
      '    <p>Saved only in this workspace · nominal readings can be added to the lab log with Save reading</p>',
      '  </div>',
      '  <div class="s1w-history-list" data-s1="history" role="list"></div>',
      '</section>',
      '<footer class="s1w-foot">',
      '  <div class="s1w-classic" role="group" aria-label="Classic bench links">',
      '    <span class="s1w-label">Classic bench</span>',
      '    <button type="button" class="s1w-link" data-s1="classic" data-classic-tab="0">Measurements</button>',
      '    <button type="button" class="s1w-link" data-classic-tab="1">Pre-lab</button>',
      '    <button type="button" class="s1w-link" data-classic-tab="2">Scope</button>',
      '    <button type="button" class="s1w-link" data-classic-tab="4">Assistant</button>',
      '    <button type="button" class="s1w-link" data-classic-tab="5">Report</button>',
      '  </div>',
      '  <p class="s1w-foot-note">Checks compare your reading with simulated compatibility bands; they do not verify physical wiring or grade your work. Only a saved nominal reading enters the lab measurement log.</p>',
      '</footer>'
    ].join('\n');

    els.rInput = view.querySelector('[data-s1="r"]');
    els.fInput = view.querySelector('[data-s1="hz"]');
    els.rRange = view.querySelector('[data-s1="r-range"]');
    els.fRange = view.querySelector('[data-s1="hz-range"]');
    els.rSi = view.querySelector('[data-s1="r-si"]');
    els.fSi = view.querySelector('[data-s1="hz-si"]');
    els.cutoff = view.querySelector('[data-s1="cutoff"]');
    els.controlMsg = view.querySelector('.s1w-control-msg');
    els.presets = Array.prototype.slice.call(view.querySelectorAll('[data-s1="preset"]'));
    els.reading = view.querySelector('[data-s1="reading"]');
    els.form = view.querySelector('form');
    els.checkBtn = view.querySelector('[data-s1="check"]');
    els.entryMsg = view.querySelector('.s1w-entry-msg');
    els.feedback = view.querySelector('[data-s1="result"]');
    els.history = view.querySelector('[data-s1="history"]');
    els.instrument = view.querySelector('.s1w-instrument');
    els.host = view.querySelector('[data-s1="instruments"]');
    els.instrumentState = view.querySelector('.s1w-instrument-state');
    els.stateTitle = view.querySelector('.s1w-state-title');
    els.stateBody = view.querySelector('.s1w-state-body');
    els.stateBtn = view.querySelector('[data-s1="instrument-retry"]');
    els.homeBtn = view.querySelector('[data-s1="home-link"]');
    els.resetBtn = view.querySelector('[data-s1="reset"]');
    els.nextBtn = view.querySelector('[data-s1="next-measurement"]');
    els.classicBtns = Array.prototype.slice.call(view.querySelectorAll('[data-classic-tab]'));
    els.title = view.querySelector('[data-s1="title"]');
    els.readingBox = view.querySelector('.s1w-reading');

    els.title.textContent = (typeof detail.title === 'string' && detail.title.trim()) ? detail.title.trim() : 'RC low-pass filter';

    function callApi(route, body) {
      if (typeof api !== 'function') return Promise.reject(new Error('The lab connection helper is unavailable.'));
      try {
        return Promise.resolve(api(route, body));
      } catch (error) {
        return Promise.reject(error);
      }
    }

    function readSettingsFromInputs() {
      var rp = parseSetting(els.rInput.value, R_MIN, R_MAX, 'R1 (' + R_MIN + '\u2013' + R_MAX + ' \u03a9)');
      if (!rp.ok) {
        return {
          ok: false,
          r: rp, f: null,
          message: rp.code === 'range' ? 'R1 must be between ' + R_MIN + ' \u03a9 and ' + R_MAX + ' \u03a9.' : 'Enter a resistance for R1 (' + R_MIN + '\u2013' + R_MAX + ' \u03a9).',
          focus: els.rInput
        };
      }
      var fp = parseSetting(els.fInput.value, F_MIN, F_MAX, 'Frequency (' + F_MIN + '\u2013' + F_MAX + ' Hz)');
      if (!fp.ok) {
        return {
          ok: false,
          r: rp, f: fp,
          message: fp.code === 'range' ? 'Frequency must be between ' + F_MIN + ' Hz and ' + F_MAX + ' Hz.' : 'Enter a frequency (' + F_MIN + '\u2013' + F_MAX + ' Hz).',
          focus: els.fInput
        };
      }
      return { ok: true, r: rp.value, f: fp.value };
    }

    function readReadingFromInput() {
      return parseReadingField(els.reading);
    }

    function isPreviewFresh() {
      var s = readSettingsFromInputs();
      return !!(s.ok && state.previewStatus === 'ready' && state.snapshot && state.snapshotKey === settingsKey(s.r, s.f));
    }

    function resetTransientResult() {
      checkSeq += 1;
      saveSeq += 1;
      state.checking = false;
      state.pendingCheck = null;
      state.verdict = null;
      state.result = null;
      state.resultKey = '';
      state.saving = false;
      state.saved = false;
      state.savedStatus = null;
      state.saveError = null;
      state.checkError = null;
      state.activeEntry = null;
      state.feedbackPrimary = false;
    }

    function clearPreviewTimer() {
      if (previewTimer !== null) {
        clearTimeout(previewTimer);
        previewTimer = null;
      }
    }

    function setRangeProgress(range, value, min, max) {
      var pct = ((value - min) / (max - min)) * 100;
      if (!Number.isFinite(pct)) pct = 0;
      pct = Math.max(0, Math.min(100, pct));
      range.style.setProperty('--p', pct.toFixed(1) + '%');
    }

    function renderReadouts() {
      var rp = parseSetting(els.rInput.value, R_MIN, R_MAX, 'R1');
      var fp = parseSetting(els.fInput.value, F_MIN, F_MAX, 'Frequency');
      els.rSi.textContent = rp.ok ? formatOhm(rp.value) : '\u2014';
      els.fSi.textContent = fp.ok ? formatHz(fp.value) : '\u2014';
      if (rp.ok) els.rRange.value = String(rp.value);
      if (fp.ok) els.fRange.value = String(fp.value);
      setRangeProgress(els.rRange, rp.ok ? rp.value : state.r, R_MIN, R_MAX);
      setRangeProgress(els.fRange, fp.ok ? fp.value : state.f, F_MIN, F_MAX);
      els.presets.forEach(function (chip) {
        var pressed = !!(fp.ok && fp.value === Number(chip.dataset.hz));
        chip.setAttribute('aria-pressed', pressed ? 'true' : 'false');
      });
      if (state.inputError) {
        els.controlMsg.textContent = state.inputError;
        els.controlMsg.classList.add('is-error');
      } else {
        els.controlMsg.textContent = 'R1 220\u20134700 \u03a9 · frequency 50\u20135000 Hz';
        els.controlMsg.classList.remove('is-error');
      }
      if (rp.ok) els.rInput.removeAttribute('aria-invalid');
      else els.rInput.setAttribute('aria-invalid', 'true');
      if (fp.ok) els.fInput.removeAttribute('aria-invalid');
      else els.fInput.setAttribute('aria-invalid', 'true');
      var fresh = rp.ok && fp.ok && state.previewStatus === 'ready' && state.snapshot && state.snapshotKey === settingsKey(rp.value, fp.value);
      els.cutoff.textContent = fresh && Number.isFinite(state.snapshot.cutoff_hz) ? formatHz(state.snapshot.cutoff_hz) : '\u2014';
    }

    function renderEntryMessage() {
      var text = 'Enter a value from 0 to 100 Vpp.';
      var isError = false;
      if (state.readingError) {
        text = state.readingError;
        isError = true;
      }
      els.entryMsg.textContent = text;
      els.entryMsg.classList.toggle('is-error', isError);
      if (state.readingError) {
        els.reading.setAttribute('aria-invalid', 'true');
        els.readingBox.classList.add('is-invalid');
      } else {
        els.reading.removeAttribute('aria-invalid');
        els.readingBox.classList.remove('is-invalid');
      }
    }

    function renderStatePlaceholder(mode, title, body, buttonLabel, action) {
      els.instrument.dataset.state = mode;
      els.stateTitle.textContent = title;
      els.stateBody.textContent = body;
      if (buttonLabel && action) {
        els.stateBtn.hidden = false;
        els.stateBtn.textContent = buttonLabel;
        els.stateBtn.dataset.action = action;
      } else {
        els.stateBtn.hidden = true;
        els.stateBtn.textContent = '';
        delete els.stateBtn.dataset.action;
      }
      if (mode === 'ready') {
        els.host.removeAttribute('inert');
        els.host.removeAttribute('aria-hidden');
      } else {
        els.host.setAttribute('inert', '');
        els.host.setAttribute('aria-hidden', 'true');
      }
    }

    function destroyInstrument() {
      if (!instrument) return;
      var old = instrument;
      instrument = null;
      instrumentLastSnapshot = null;
      instrumentLastProbe = null;
      try { old.destroy(); } catch (error) { /* the DOM is being released */ }
    }

    function updateInstrumentIfNeeded(force) {
      if (!instrument) return true;
      if (!force && instrumentLastSnapshot === state.snapshot && instrumentLastProbe === state.probe) return true;
      try {
        instrument.update({ snapshot: state.snapshot, probe: state.probe });
        instrumentLastSnapshot = state.snapshot;
        instrumentLastProbe = state.probe;
        instrumentError = '';
        return true;
      } catch (error) {
        instrumentError = safeErrorMessage(error, 'The instrument could not be updated.');
        destroyInstrument();
        return false;
      }
    }

    function handleProbe(node) {
      if (disposed) return;
      if (node !== 'in' && node !== 'out') return;
      if (state.probe === node) return;
      state.probe = node;
      if (instrument && isPreviewFresh()) updateInstrumentIfNeeded(true);
    }

    function renderInstrument() {
      var s = readSettingsFromInputs();
      var fresh = !!(s.ok && state.previewStatus === 'ready' && state.snapshot && state.snapshotKey === settingsKey(s.r, s.f));
      if (state.previewStatus === 'invalid' || !s.ok) {
        renderStatePlaceholder('invalid', 'Preview paused', state.inputError || 'Enter valid R1 and frequency to update the preview.');
        return;
      }
      if (state.previewStatus === 'error') {
        renderStatePlaceholder('error', 'Preview unavailable', state.previewError || 'The simulated preview could not be loaded. Please retry.', 'Retry preview', 'retry-preview');
        return;
      }
      if (!fresh) {
        if (state.checking) {
          renderStatePlaceholder('loading', 'Checking your reading\u2026', 'Waiting for the simulated snapshot at the current settings.');
        } else {
          renderStatePlaceholder(
            'loading',
            state.snapshot ? 'Updating simulated preview\u2026' : 'Loading simulated preview\u2026',
            'Fetching the simulated circuit snapshot for the current settings.'
          );
        }
        return;
      }
      var scopeInstruments = window.ScopeInstruments;
      if (!instrument) {
        if (!scopeInstruments || typeof scopeInstruments.mount !== 'function') {
          renderStatePlaceholder('missing', 'Instrument unavailable', 'The schematic and scope module did not load. Your controls and checks still work.', 'Retry instrument', 'retry-instrument');
          return;
        }
        var probeSent = state.probe;
        try {
          instrument = scopeInstruments.mount(els.host, {
            snapshot: state.snapshot,
            probe: probeSent,
            onProbe: handleProbe
          });
          if (!instrument || typeof instrument.update !== 'function' || typeof instrument.destroy !== 'function') {
            throw new Error('The instrument module returned an invalid handle.');
          }
          instrumentLastSnapshot = state.snapshot;
          instrumentLastProbe = probeSent;
          instrumentError = '';
        } catch (error) {
          instrument = null;
          instrumentLastSnapshot = null;
          instrumentLastProbe = null;
          instrumentError = safeErrorMessage(error, 'The instrument could not be displayed.');
        }
      }
      if (!instrument) {
        renderStatePlaceholder('missing', 'Instrument unavailable', instrumentError || 'The schematic and scope module could not be displayed.', 'Retry instrument', 'retry-instrument');
        return;
      }
      if (!updateInstrumentIfNeeded(false)) {
        renderStatePlaceholder('missing', 'Instrument unavailable', instrumentError || 'The instrument could not be displayed.', 'Retry instrument', 'retry-instrument');
        return;
      }
      renderStatePlaceholder('ready', '', '');
    }

    function makeActionButton(action) {
      var btn = makeEl('button', 's1w-btn s1w-feedback-action ' + (action.primary ? 's1w-btn--primary' : 's1w-btn--outline'), action.label);
      btn.type = 'button';
      btn.setAttribute('data-s1', action.id);
      btn.dataset.focusKey = action.id;
      if (action.busy) {
        btn.setAttribute('aria-disabled', 'true');
        btn.classList.add('is-busy');
      }
      btn.addEventListener('click', function (event) {
        if (disposed) return;
        if (action.busy) {
          event.preventDefault();
          return;
        }
        if (action.id === 'save' && (state.saving || state.saved)) {
          event.preventDefault();
          return;
        }
        if (typeof action.run === 'function') action.run();
      });
      return btn;
    }

    function feedbackModel() {
      var s = readSettingsFromInputs();
      var rd = readReadingFromInput();
      var freshPreview = !!(s.ok && state.previewStatus === 'ready' && state.snapshot && state.snapshotKey === settingsKey(s.r, s.f));

      if (state.checking && state.pendingCheck) {
        return {
          tone: 'neutral',
          attr: '',
          title: 'Comparing your reading.',
          body: formatVpp(state.pendingCheck.reading) + ' at ' + formatOhm(state.pendingCheck.r) + ' and ' + formatHz(state.pendingCheck.f) + ' is being compared with the simulated IN and OUT bands.',
          action: null,
          chart: null,
          emptyBands: 'Receiving the simulated bands\u2026'
        };
      }

      if (state.checkError) {
        return {
          tone: 'error',
          attr: '',
          title: 'Check failed.',
          body: state.checkError + ' Your settings and reading are still here.',
          action: { id: 'retry-check', label: 'Retry check', primary: true, run: requestCheck },
          chart: null,
          emptyBands: 'Bands unavailable until the check succeeds.'
        };
      }

      if (state.readingError) {
        return {
          tone: 'error',
          attr: '',
          title: 'Reading not checked.',
          body: state.readingError + ' No request was sent; correct it and press Check.',
          action: null,
          chart: null,
          emptyBands: 'Run Check to compare the bands.'
        };
      }

      if (state.result && state.verdict && CHECK_VERDICTS.indexOf(state.verdict) !== -1) {
        var result = state.result;
        var snap = result.snapshot;
        var v = result.reading;
        var inBand = snap.input_band;
        var outBand = snap.output_band;
        var inText = formatVolts(inBand[0]) + '\u2013' + formatVolts(inBand[1]);
        var outText = formatVolts(outBand[0]) + '\u2013' + formatVolts(outBand[1]);
        var chart = buildBandsChart(snap, v, uid);
        var where = 'At ' + formatOhm(result.r) + ' and ' + formatHz(result.f) + ', ';

        if (state.verdict === 'consistent') {
          var nominal = result.r === NOMINAL_R && result.f === NOMINAL_F;
          var idx = findNominalVppIndex(detail);
          var base = where + formatVpp(v) + ' is inside the simulated OUT band (' + outText + ' Vpp) and outside the IN band (' + inText + ' Vpp). This checks model compatibility, not physical wiring.';
          if (state.saved) {
            var savedNote = ' Saved ' + formatVpp(v) + ' to the lab measurement log.';
            if (state.savedStatus && state.savedStatus !== 'inside' && state.savedStatus !== 'recorded') {
              savedNote = ' Saved to the lab measurement log (marked ' + state.savedStatus + ' by the log).';
            }
            return {
              tone: 'ok', attr: 'consistent', title: 'Consistent with OUT.',
              body: base + savedNote + ' Continue with Next measurement when you are ready.',
              action: null, chart: chart, emptyBands: '', saved: true
            };
          }
          if (state.saveError) {
            return {
              tone: 'error', attr: 'consistent', title: 'Reading agrees, but saving failed.',
              body: state.saveError + ' Your check is still here; retry saving.',
              action: { id: 'save', label: 'Retry save', primary: true, run: requestSave },
              chart: chart, emptyBands: ''
            };
          }
          if (state.saving) {
            return {
              tone: 'ok', attr: 'consistent', title: 'Consistent with OUT.',
              body: base + ' Saving ' + formatVpp(v) + ' to the lab measurement log\u2026',
              action: { id: 'save', label: 'Saving\u2026', primary: true, busy: true, run: null },
              chart: chart, emptyBands: ''
            };
          }
          if (nominal && idx >= 0) {
            return {
              tone: 'ok', attr: 'consistent', title: 'Consistent with OUT.',
              body: base + ' Nominal setting \u2014 save to record it in the lab log.',
              action: { id: 'save', label: 'Save reading', primary: true, run: requestSave },
              chart: chart, emptyBands: ''
            };
          }
          if (!nominal) {
            return {
              tone: 'ok', attr: 'consistent', title: 'Consistent with OUT.',
              body: base + ' Temporary setting: this check stays in local history and is not saved to the lab record.',
              action: {
                id: 'reset-nominal', label: 'Reset to nominal', primary: true,
                run: function () { resetWorkspace({ focusReading: true, noFallback: true }); }
              },
              chart: chart, emptyBands: ''
            };
          }
          return {
            tone: 'ok', attr: 'consistent', title: 'Consistent with OUT.',
            body: base + ' This lab record has no nominal Vpp field, so the check stays in local history.',
            action: null, chart: chart, emptyBands: ''
          };
        }

        if (state.verdict === 'inconclusive') {
          var suggestion = Number.isFinite(snap.suggested_hz) && snap.suggested_hz >= F_MIN && snap.suggested_hz <= F_MAX ? snap.suggested_hz : null;
          var inconclusiveBody = where + formatVpp(v) + ' sits inside both simulated bands (IN ' + inText + ' Vpp, OUT ' + outText +
            ' Vpp). Because the bands overlap, this reading cannot separate IN from OUT.' +
            (suggestion !== null ? ' Raise the frequency to separate them.' : ' Try another frequency or component value to separate them.');
          return {
            tone: 'warn', attr: 'inconclusive', title: 'Fits both IN and OUT.',
            body: inconclusiveBody,
            action: suggestion !== null ? {
              id: 'next-frequency', label: 'Try ' + formatHz(suggestion), primary: true,
              run: function () { applyFrequency(suggestion, { fromAction: true }); }
            } : null,
            chart: chart, emptyBands: ''
          };
        }

        if (state.verdict === 'possible_input') {
          return {
            tone: 'warn', attr: 'possible_input', title: 'Closer to the IN range.',
            body: where + formatVpp(v) + ' is inside the simulated IN band (' + inText + ' Vpp) and outside the OUT band (' + outText +
              ' Vpp). Check that the probe is at OUT across C1, then measure again.',
            action: {
              id: 'remeasure', label: 'Measure again', primary: true,
              run: function () { remeasure(); }
            },
            chart: chart, emptyBands: ''
          };
        }

        var bothLo = Math.min(inBand[0], outBand[0]);
        var bothHi = Math.max(inBand[1], outBand[1]);
        var relation = v < bothLo ? 'below both simulated bands' : (v > bothHi ? 'above both simulated bands' : 'outside both simulated bands');
        return {
          tone: 'warn', attr: 'mismatch', title: 'Outside both ranges.',
          body: where + formatVpp(v) + ' is ' + relation + ' (IN ' + inText + ' Vpp, OUT ' + outText +
            ' Vpp). Check the unit (Vpp), input amplitude and frequency, then measure again.',
          action: {
            id: 'remeasure', label: 'Measure again', primary: true,
            run: function () { remeasure(); }
          },
          chart: chart, emptyBands: ''
        };
      }

      var title = 'Check your measurement.';
      var body = 'Enter the OUT peak-to-peak voltage, then press Check. The result compares it with the simulated IN and OUT bands at the current R1 and frequency.';
      if (s.ok && rd.ok) {
        title = 'Ready to compare.';
        body = 'Press Check to compare your reading with the simulated IN and OUT bands at the current R1 and frequency.';
      }
      var attr = freshPreview && state.snapshot.verdict === 'preview' ? 'preview' : '';
      return {
        tone: 'neutral', attr: attr, title: title, body: body, action: null,
        chart: null, emptyBands: 'IN and OUT bands share one Vpp axis after a check.'
      };
    }

    function renderFeedback(opts) {
      opts = opts || {};
      var model = feedbackModel();
      state.feedbackPrimary = !!(model.action && model.action.primary);
      var actionKey = model.action ? [model.action.id, model.action.label, model.action.primary ? 'p' : 's', model.action.busy ? 'b' : ''].join(':') : '';
      var chartKey = model.chart ? 'chart:' + state.verdict + ':' + (state.result ? state.result.reading : '') : 'empty:' + (model.emptyBands || '');
      var signature = [model.tone, model.attr || '', model.title, model.body, actionKey, model.saved ? 'saved' : '', chartKey].join('\u0001');
      if (signature === lastFeedbackSignature) {
        renderButtons();
        return;
      }
      lastFeedbackSignature = signature;

      var active = document.activeElement;
      var focusWasIn = !!(active && els.feedback.contains(active));
      var focusKey = focusWasIn && active.dataset ? (active.dataset.focusKey || null) : null;

      if (activeAnim) {
        try { activeAnim.cancel(); } catch (error) { /* stale animation */ }
        activeAnim = null;
      }

      els.feedback.setAttribute('data-tone', model.tone);
      if (model.attr) els.feedback.setAttribute('data-verdict', model.attr);
      else els.feedback.removeAttribute('data-verdict');

      var inner = makeEl('div', 's1w-feedback-inner');
      var textCol = makeEl('div', 's1w-feedback-text');
      textCol.appendChild(makeEl('strong', 's1w-feedback-title', model.title));
      textCol.appendChild(makeEl('p', 's1w-feedback-body', model.body));
      if (model.action) textCol.appendChild(makeActionButton(model.action));

      var bandsCol = makeEl('div', 's1w-bands');
      if (model.chart) {
        bandsCol.appendChild(model.chart);
      } else {
        var empty = makeEl('div', 's1w-bands-empty');
        empty.appendChild(makeEl('span', 's1w-label', 'Voltage bands'));
        empty.appendChild(makeEl('p', '', model.emptyBands));
        bandsCol.appendChild(empty);
      }
      inner.appendChild(textCol);
      inner.appendChild(bandsCol);
      els.feedback.replaceChildren(inner);

      var motionAttr = model.attr === 'preview' ? '' : (model.attr || '');
      var motionKey = [model.tone, motionAttr, model.title, actionKey, model.saved ? 'saved' : ''].join('|');
      var shouldAnimate = lastFeedbackMotionKey !== null && motionKey !== lastFeedbackMotionKey &&
        !prefersReducedMotion() && !document.hidden;
      lastFeedbackMotionKey = motionKey;
      if (shouldAnimate) {
        try {
          var anim = inner.animate(
            [{ opacity: 0, transform: 'translateY(4px)' }, { opacity: 1, transform: 'translateY(0px)' }],
            { duration: 160, easing: 'cubic-bezier(.2,.72,.22,1)' }
          );
          activeAnim = anim;
          anim.addEventListener('finish', function () { if (activeAnim === anim) activeAnim = null; });
          anim.addEventListener('cancel', function () { if (activeAnim === anim) activeAnim = null; });
        } catch (error) {
          activeAnim = null;
        }
      }

      if (focusWasIn && !disposed) {
        var target = null;
        var key = opts.focusKey || focusKey;
        if (key && key !== '__none__') target = els.feedback.querySelector('[data-focus-key="' + key + '"]');
        if (!target && opts.fallbackElement) target = opts.fallbackElement;
        if (!target && !opts.noFallback && key !== '__none__') target = els.checkBtn;
        if (target && typeof target.focus === 'function') {
          try { target.focus({ preventScroll: true }); } catch (error) { target.focus(); }
        }
      }
      renderButtons();
    }

    function renderButtons() {
      var primaryInFeedback = !!state.feedbackPrimary;
      var nextPrimary = !!state.saved;
      var checkPrimary = !primaryInFeedback && !nextPrimary;
      els.checkBtn.classList.toggle('s1w-btn--primary', checkPrimary);
      els.checkBtn.classList.toggle('s1w-btn--secondary', !checkPrimary);
      els.nextBtn.classList.toggle('s1w-btn--primary', nextPrimary);
      els.nextBtn.classList.toggle('s1w-btn--outline', !nextPrimary);
      if (state.checking) {
        els.checkBtn.textContent = 'Checking\u2026';
        els.checkBtn.setAttribute('aria-busy', 'true');
        els.checkBtn.setAttribute('aria-disabled', 'true');
      } else {
        els.checkBtn.textContent = 'Check';
        els.checkBtn.removeAttribute('aria-busy');
        els.checkBtn.removeAttribute('aria-disabled');
      }
    }

    function renderHistory() {
      els.history.replaceChildren();
      if (!state.history.length) {
        els.history.appendChild(makeEl('p', 's1w-history-empty', 'No checks yet in this session. Only a saved nominal reading enters the lab measurement log.'));
        return;
      }
      var shown = state.history.slice(0, 8);
      shown.forEach(function (entry) {
        var row = makeEl('div', 's1w-history-row');
        row.setAttribute('role', 'listitem');
        row.setAttribute('data-verdict', entry.verdict);
        row.appendChild(makeEl('span', 's1w-history-cond', formatOhm(entry.r) + ' · ' + formatHz(entry.f)));
        row.appendChild(makeEl('span', 's1w-history-val', formatVpp(entry.reading)));
        row.appendChild(makeEl('span', 's1w-history-verdict', HISTORY_LABEL[entry.verdict] || 'Checked'));
        var tagText = entry.nominal ? (entry.saved ? 'Nominal · Saved' : 'Nominal · Not saved') : 'Temporary · not saved';
        row.appendChild(makeEl('span', 's1w-history-tags', tagText));
        els.history.appendChild(row);
      });
      if (state.history.length > shown.length) {
        var extra = state.history.length - shown.length;
        els.history.appendChild(makeEl('p', 's1w-history-more', '+ ' + extra + ' earlier ' + (extra === 1 ? 'check' : 'checks') + ' kept in this session.'));
      }
    }

    function prefersReducedMotion() {
      try {
        return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
      } catch (error) {
        return false;
      }
    }

    function renderAllExceptFeedback() {
      renderReadouts();
      renderEntryMessage();
      renderInstrument();
      renderButtons();
    }

    async function requestPreview() {
      if (disposed) return;
      clearPreviewTimer();
      var s = readSettingsFromInputs();
      if (!s.ok) {
        previewSeq += 1;
        previewInFlightKey = null;
        state.inputError = s.message;
        state.previewStatus = 'invalid';
        state.previewError = null;
        renderReadouts();
        renderInstrument();
        renderFeedback();
        renderButtons();
        return;
      }
      state.r = s.r;
      state.f = s.f;
      state.inputError = '';
      state.previewError = null;
      state.previewStatus = 'loading';
      previewInFlightKey = settingsKey(s.r, s.f);
      var mySeq = ++previewSeq;
      renderReadouts();
      renderInstrument();
      renderFeedback();
      renderButtons();
      var res;
      try {
        res = await callApi('labs/' + detail.id + '/rc-preview', {
          resistance_ohm: s.r,
          frequency_hz: s.f,
          reading_vpp: null
        });
      } catch (error) {
        if (disposed || mySeq !== previewSeq) return;
        previewInFlightKey = null;
        state.previewStatus = 'error';
        state.previewError = safeErrorMessage(error, 'The simulated preview could not be loaded. Please retry.');
        renderReadouts();
        renderInstrument();
        renderFeedback();
        renderButtons();
        return;
      }
      if (disposed || mySeq !== previewSeq) return;
      previewInFlightKey = null;
      var now = readSettingsFromInputs();
      if (!now.ok || now.r !== s.r || now.f !== s.f) return;
      if (!isSnapshotShape(res) || res.verdict !== 'preview' || res.reading_vpp != null) {
        state.previewStatus = 'error';
        state.previewError = 'The preview response was incomplete. Please retry.';
        renderReadouts();
        renderInstrument();
        renderFeedback();
        renderButtons();
        return;
      }
      state.snapshot = res;
      state.snapshotKey = settingsKey(s.r, s.f);
      state.previewStatus = 'ready';
      state.previewError = null;
      renderReadouts();
      renderInstrument();
      renderFeedback();
      renderButtons();
    }

    async function requestCheck() {
      if (disposed || state.checking) return;
      clearPreviewTimer();
      var s = readSettingsFromInputs();
      if (!s.ok) {
        resetTransientResult();
        previewSeq += 1;
        previewInFlightKey = null;
        state.inputError = s.message;
        state.previewStatus = 'invalid';
        state.previewError = null;
        renderAllExceptFeedback();
        renderFeedback();
        if (s.focus) {
          try { s.focus.focus(); } catch (error) { /* focus fallback */ }
        }
        return;
      }
      var rd = readReadingFromInput();
      if (!rd.ok) {
        resetTransientResult();
        state.readingError = rd.message;
        renderAllExceptFeedback();
        renderFeedback();
        try { els.reading.focus(); } catch (error) { /* focus fallback */ }
        return;
      }

      saveSeq += 1;
      state.inputError = '';
      state.readingError = null;
      state.saveError = null;
      state.checkError = null;
      state.verdict = null;
      state.result = null;
      state.resultKey = '';
      state.saved = false;
      state.savedStatus = null;
      state.saving = false;
      state.activeEntry = null;
      state.checking = true;
      state.pendingCheck = { r: s.r, f: s.f, reading: rd.value };
      previewSeq += 1;
      previewInFlightKey = null;
      var req = { r: s.r, f: s.f, reading: rd.value };
      var mySeq = ++checkSeq;
      renderReadouts();
      renderEntryMessage();
      renderInstrument();
      renderFeedback();
      renderButtons();
      var res;
      try {
        res = await callApi('labs/' + detail.id + '/rc-preview', {
          resistance_ohm: req.r,
          frequency_hz: req.f,
          reading_vpp: req.reading
        });
      } catch (error) {
        if (disposed || mySeq !== checkSeq) return;
        previewInFlightKey = null;
        state.checking = false;
        state.pendingCheck = null;
        state.checkError = safeErrorMessage(error, 'The check request failed. Please retry.');
        renderReadouts();
        renderInstrument();
        renderFeedback();
        renderButtons();
        var nowS = readSettingsFromInputs();
        if (nowS.ok && !isPreviewFresh()) requestPreview();
        return;
      }
      if (disposed || mySeq !== checkSeq) return;
      previewInFlightKey = null;
      var curS = readSettingsFromInputs();
      var curRd = readReadingFromInput();
      if (!curS.ok || !curRd.ok || curS.r !== req.r || curS.f !== req.f || curRd.value !== req.reading) return;
      if (!isSnapshotShape(res) || CHECK_VERDICTS.indexOf(res.verdict) === -1 || res.reading_vpp == null ||
          Math.abs(Number(res.reading_vpp) - req.reading) > 1e-6) {
        state.checking = false;
        state.pendingCheck = null;
        state.checkError = 'The check returned an incomplete result. Please retry.';
        renderReadouts();
        renderInstrument();
        renderFeedback();
        renderButtons();
        if (!isPreviewFresh()) requestPreview();
        return;
      }
      state.checking = false;
      state.pendingCheck = null;
      state.snapshot = res;
      state.snapshotKey = settingsKey(req.r, req.f);
      state.previewStatus = 'ready';
      state.previewError = null;
      state.verdict = res.verdict;
      state.result = { r: req.r, f: req.f, reading: req.reading, snapshot: res };
      state.resultKey = settingsKey(req.r, req.f) + '#' + String(req.reading);
      var nominal = req.r === NOMINAL_R && req.f === NOMINAL_F;
      var entry = {
        id: ++state.historyId,
        r: req.r,
        f: req.f,
        reading: req.reading,
        verdict: res.verdict,
        nominal: nominal,
        suggested: Number.isFinite(res.suggested_hz) ? res.suggested_hz : null,
        saved: false
      };
      state.history.unshift(entry);
      state.activeEntry = entry;
      renderReadouts();
      renderEntryMessage();
      renderInstrument();
      renderFeedback();
      renderHistory();
      renderButtons();
    }

    function isResultCurrent() {
      if (!state.result || state.verdict !== 'consistent') return false;
      var s = readSettingsFromInputs();
      var rd = readReadingFromInput();
      if (!s.ok || !rd.ok) return false;
      return state.resultKey === settingsKey(s.r, s.f) + '#' + String(rd.value) &&
        state.result.r === s.r && state.result.f === s.f && state.result.reading === rd.value;
    }

    function canSaveNow() {
      if (disposed || state.saving || state.saved) return false;
      if (refusalReason(detail)) return false;
      if (!isResultCurrent()) return false;
      if (state.result.r !== NOMINAL_R || state.result.f !== NOMINAL_F) return false;
      return findNominalVppIndex(detail) >= 0;
    }

    async function requestSave() {
      if (disposed || state.saving || state.saved) return;
      if (!canSaveNow()) return;
      var idx = findNominalVppIndex(detail);
      if (idx < 0) return;
      var entry = state.result;
      var value = entry.reading;
      if (!Number.isFinite(value)) return;
      state.saving = true;
      state.saveError = null;
      var mySeq = ++saveSeq;
      renderFeedback();
      renderButtons();
      var res;
      try {
        res = await callApi('labs/' + detail.id + '/measure', { idx: idx, value: value });
      } catch (error) {
        if (disposed || mySeq !== saveSeq) return;
        state.saving = false;
        state.saveError = safeErrorMessage(error, 'The reading could not be saved. Please retry.');
        renderFeedback();
        renderButtons();
        return;
      }
      if (disposed || mySeq !== saveSeq) return;
      if (state.result !== entry || !isResultCurrent() || !state.saving) return;
      state.saving = false;
      state.saved = true;
      state.savedStatus = res && typeof res.status === 'string' ? res.status : 'recorded';
      if (state.activeEntry) state.activeEntry.saved = true;
      renderFeedback({ fallbackElement: els.nextBtn });
      renderHistory();
      renderButtons();
    }

    function applyFrequency(hz, opts) {
      if (disposed || !Number.isFinite(hz) || hz < F_MIN || hz > F_MAX) return;
      resetTransientResult();
      clearPreviewTimer();
      previewSeq += 1;
      previewInFlightKey = null;
      state.f = hz;
      state.inputError = '';
      state.previewError = null;
      state.previewStatus = 'loading';
      els.fInput.value = formatReadingInput(hz);
      els.fRange.value = String(hz);
      renderReadouts();
      renderEntryMessage();
      renderInstrument();
      renderFeedback({ noFallback: !!(opts && opts.fromAction) });
      renderButtons();
      if (opts && opts.fromAction) {
        var preset = null;
        els.presets.forEach(function (chip) {
          if (!preset && Number(chip.dataset.hz) === hz) preset = chip;
        });
        var target = preset || els.fInput;
        try { target.focus({ preventScroll: true }); } catch (error) { target.focus(); }
      }
      requestPreview();
    }

    function resetWorkspace(opts) {
      if (disposed) return;
      resetTransientResult();
      clearPreviewTimer();
      previewSeq += 1;
      previewInFlightKey = null;
      state.r = NOMINAL_R;
      state.f = NOMINAL_F;
      state.probe = 'out';
      state.inputError = '';
      state.readingError = null;
      state.previewError = null;
      state.previewStatus = 'loading';
      els.rInput.value = String(NOMINAL_R);
      els.rRange.value = String(NOMINAL_R);
      els.fInput.value = String(NOMINAL_F);
      els.fRange.value = String(NOMINAL_F);
      els.reading.value = '';
      renderReadouts();
      renderEntryMessage();
      renderInstrument();
      renderFeedback({ noFallback: true });
      renderButtons();
      if (opts && opts.focusReading) {
        try { els.reading.focus({ preventScroll: true }); } catch (error) { els.reading.focus(); }
      }
      requestPreview();
    }

    function remeasure() {
      if (disposed) return;
      resetTransientResult();
      state.readingError = null;
      els.reading.value = '';
      renderReadouts();
      renderEntryMessage();
      renderInstrument();
      renderFeedback({ noFallback: true });
      renderButtons();
      try { els.reading.focus({ preventScroll: true }); } catch (error) { els.reading.focus(); }
    }

    function handleSettingEdit(source, immediate) {
      if (disposed) return;
      if (immediate) {
        var earlyR = parseSetting(els.rInput.value, R_MIN, R_MAX, 'R1');
        var earlyF = parseSetting(els.fInput.value, F_MIN, F_MAX, 'Frequency');
        if (earlyR.ok && earlyF.ok) {
          var earlyKey = settingsKey(earlyR.value, earlyF.value);
          if (state.previewStatus === 'ready' && state.snapshotKey === earlyKey && !state.checking && state.verdict === null && state.result === null && !state.saving) {
            state.r = earlyR.value;
            state.f = earlyF.value;
            renderReadouts();
            return;
          }
          if (state.previewStatus === 'loading' && previewInFlightKey === earlyKey && !state.checking) {
            state.r = earlyR.value;
            state.f = earlyF.value;
            renderReadouts();
            return;
          }
        }
      }
      resetTransientResult();
      clearPreviewTimer();
      previewSeq += 1;
      previewInFlightKey = null;
      if (source === 'rRange') els.rInput.value = els.rRange.value;
      if (source === 'fRange') els.fInput.value = els.fRange.value;
      var rp = parseSetting(els.rInput.value, R_MIN, R_MAX, 'R1');
      var fp = parseSetting(els.fInput.value, F_MIN, F_MAX, 'Frequency');
      if (rp.ok) {
        state.r = rp.value;
        els.rRange.value = String(rp.value);
      }
      if (fp.ok) {
        state.f = fp.value;
        els.fRange.value = String(fp.value);
      }
      if (!rp.ok) {
        state.inputError = rp.code === 'range'
          ? 'R1 must be between ' + R_MIN + ' \u03a9 and ' + R_MAX + ' \u03a9.'
          : 'Enter a resistance for R1 (' + R_MIN + '\u2013' + R_MAX + ' \u03a9).';
        state.previewStatus = 'invalid';
        state.previewError = null;
        renderAllExceptFeedback();
        renderFeedback();
        return;
      }
      if (!fp.ok) {
        state.inputError = fp.code === 'range'
          ? 'Frequency must be between ' + F_MIN + ' Hz and ' + F_MAX + ' Hz.'
          : 'Enter a frequency (' + F_MIN + '\u2013' + F_MAX + ' Hz).';
        state.previewStatus = 'invalid';
        state.previewError = null;
        renderAllExceptFeedback();
        renderFeedback();
        return;
      }
      state.inputError = '';
      state.previewError = null;
      state.previewStatus = 'loading';
      renderAllExceptFeedback();
      renderFeedback();
      if (immediate) {
        requestPreview();
      } else {
        var delay = source === 'rRange' || source === 'fRange' ? 140 : 260;
        previewTimer = setTimeout(function () {
          previewTimer = null;
          requestPreview();
        }, delay);
      }
    }

    function handleReadingEdit() {
      if (disposed) return;
      resetTransientResult();
      state.readingError = null;
      renderEntryMessage();
      renderFeedback();
      renderButtons();
    }

    els.rInput.addEventListener('input', function () { handleSettingEdit('rInput', false); });
    els.fInput.addEventListener('input', function () { handleSettingEdit('fInput', false); });
    els.rRange.addEventListener('input', function () { handleSettingEdit('rRange', false); });
    els.fRange.addEventListener('input', function () { handleSettingEdit('fRange', false); });
    els.rInput.addEventListener('change', function () { handleSettingEdit('rInput', true); });
    els.fInput.addEventListener('change', function () { handleSettingEdit('fInput', true); });
    els.rRange.addEventListener('change', function () { handleSettingEdit('rRange', true); });
    els.fRange.addEventListener('change', function () { handleSettingEdit('fRange', true); });
    els.rInput.addEventListener('keydown', function (event) {
      if (event.key === 'Enter') {
        event.preventDefault();
        handleSettingEdit('rInput', true);
      }
    });
    els.fInput.addEventListener('keydown', function (event) {
      if (event.key === 'Enter') {
        event.preventDefault();
        handleSettingEdit('fInput', true);
      }
    });
    els.reading.addEventListener('input', handleReadingEdit);
    els.form.addEventListener('submit', function (event) {
      event.preventDefault();
      if (disposed || state.checking) return;
      requestCheck();
    });
    els.presets.forEach(function (chip) {
      chip.addEventListener('click', function () {
        if (disposed) return;
        applyFrequency(Number(chip.dataset.hz), { fromAction: false });
      });
    });
    els.resetBtn.addEventListener('click', function () {
      if (disposed) return;
      resetWorkspace();
    });
    els.nextBtn.addEventListener('click', function () {
      if (disposed) return;
      if (typeof onClassic === 'function') onClassic(0);
    });
    els.homeBtn.addEventListener('click', function () {
      if (disposed) return;
      if (typeof onHome === 'function') onHome();
    });
    els.classicBtns.forEach(function (btn) {
      btn.addEventListener('click', function () {
        if (disposed) return;
        var index = Number(btn.dataset.classicTab);
        if (!Number.isFinite(index)) index = 0;
        if (typeof onClassic === 'function') onClassic(index);
      });
    });
    els.stateBtn.addEventListener('click', function () {
      if (disposed) return;
      var action = els.stateBtn.dataset.action;
      if (action === 'retry-preview') {
        requestPreview();
      } else if (action === 'retry-instrument') {
        instrumentError = '';
        renderInstrument();
      }
    });

    function dispose() {
      if (disposed) return;
      disposed = true;
      clearPreviewTimer();
      previewSeq += 1;
      checkSeq += 1;
      saveSeq += 1;
      if (activeAnim) {
        try { activeAnim.cancel(); } catch (error) { /* already gone */ }
        activeAnim = null;
      }
      destroyInstrument();
      if (view && view.parentNode) view.parentNode.removeChild(view);
    }

    root.replaceChildren(view);
    renderReadouts();
    renderEntryMessage();
    renderHistory();
    renderFeedback();
    renderButtons();
    renderInstrument();
    requestPreview();

    return dispose;
  }

  window.ScopeRC = { mount: mount };
})();

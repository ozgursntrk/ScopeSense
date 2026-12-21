/* ScopeSense · Compare (Sprint 2, branch 04)
 * Classic script. Exposes exactly one object: window.ScopeCompare = { mount(root, bridge) }.
 *
 * The module owns only its root child [data-s2="compare"]. It never fetches,
 * reads storage, writes scores or calls the bridge from update(). Pinned A is a
 * deep copy of one real preview snapshot; B is the current workspace preview.
 */
(function () {
  'use strict';

  if (typeof window === 'undefined' || typeof document === 'undefined') return;

  var SVG_NS = 'http://www.w3.org/2000/svg';
  var R_MIN = 220;
  var R_MAX = 4700;
  var F_MIN = 50;
  var F_MAX = 5000;
  var MIN_SAMPLES = 2;
  var EXPORT_SCALE = 3;
  var EXPORT_LOGICAL_WIDTH = 960;

  var COLORS = {
    aOut: '#ff7847',
    bOut: '#8fc7ff',
    aIn: '#d8dce2',
    bIn: '#c3c8d0',
    dark: '#191b1e',
    darkGrid: '#2f3237',
    darkZero: '#5a5f66',
    darkAxis: '#4a4e55',
    darkTick: '#b3b7be',
    darkTitle: '#c7ccd3',
    paper: '#f6f6f4',
    ink: '#1b1c1f',
    muted: '#5c5f65',
    line: '#d7d7d4'
  };

  var FONT_TICK = '12px Consolas, "Cascadia Mono", ui-monospace, monospace';
  var FONT_MONO = '13px Consolas, "Cascadia Mono", ui-monospace, monospace';
  var FONT_AXIS_TITLE = '600 12px "Segoe UI", system-ui, sans-serif';
  var FONT_LEGEND = '600 13px "Segoe UI", system-ui, sans-serif';
  var FONT_LEGEND_STATIC = '500 13px "Segoe UI", system-ui, sans-serif';
  var FONT_EMPTY_TITLE = '600 15px "Segoe UI", system-ui, sans-serif';
  var FONT_EMPTY_DETAIL = '12.5px "Segoe UI", system-ui, sans-serif';

  var NICE_DOMAIN = [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];
  var instanceSeq = 0;
  var snapshotIds = typeof WeakMap === 'function' ? new WeakMap() : null;
  var snapshotIdSeq = 0;

  /* ------------------------------------------------------------------ */
  /* Small helpers                                                       */
  /* ------------------------------------------------------------------ */

  function isNum(value) {
    return typeof value === 'number' && Number.isFinite(value);
  }

  function clamp(value, lo, hi) {
    return value < lo ? lo : (value > hi ? hi : value);
  }

  function round2(value) {
    return Math.round(value * 100) / 100;
  }

  function trimZeros(text) {
    return text.indexOf('.') >= 0 ? text.replace(/\.?0+$/, '') : text;
  }

  function fixedNoNegZero(value, digits) {
    var threshold = 0.5 * Math.pow(10, -digits);
    var safe = Math.abs(value) < threshold ? 0 : value;
    var text = safe.toFixed(digits);
    return /^-0(\.0+)?$/.test(text) ? text.slice(1) : text;
  }

  function signedFixed(value, digits) {
    if (!isNum(value)) return '\u2014';
    var threshold = 0.5 * Math.pow(10, -digits);
    if (Math.abs(value) < threshold) return (0).toFixed(digits);
    return (value < 0 ? '-' : '+') + Math.abs(value).toFixed(digits);
  }

  function formatOhm(value) {
    if (!isNum(value) || value < 0) return '\u2014';
    if (value >= 1000) return trimZeros((value / 1000).toFixed(2)) + ' k\u03a9';
    return trimZeros(value.toFixed(Number.isInteger(value) ? 0 : 2)) + ' \u03a9';
  }

  function formatHz(value) {
    if (!isNum(value) || value <= 0) return '\u2014';
    if (value >= 1000) return trimZeros((value / 1000).toFixed(2)) + ' kHz';
    return trimZeros(value.toFixed(Number.isInteger(value) ? 0 : 2)) + ' Hz';
  }

  function formatFarad(value) {
    if (!isNum(value) || value <= 0) return '\u2014';
    if (value >= 1e-3) return trimZeros((value * 1e3).toFixed(2)) + ' mF';
    if (value >= 1e-6) return trimZeros((value * 1e6).toFixed(2)) + ' \u00b5F';
    if (value >= 1e-9) return trimZeros((value * 1e9).toFixed(2)) + ' nF';
    if (value >= 1e-12) return trimZeros((value * 1e12).toFixed(2)) + ' pF';
    return '\u2014';
  }

  function formatVpp(value) {
    if (!isNum(value)) return '\u2014';
    return fixedNoNegZero(value, 3) + ' Vpp';
  }

  function formatVolts3(value) {
    if (!isNum(value)) return '\u2014';
    return fixedNoNegZero(value, 3) + ' V';
  }

  function formatVolts4(value) {
    if (!isNum(value)) return '\u2014';
    return fixedNoNegZero(value, 4);
  }

  function formatDb(value) {
    if (!isNum(value)) return '\u2014';
    return fixedNoNegZero(value, 2) + ' dB';
  }

  function formatDeg(value) {
    if (!isNum(value)) return '\u2014';
    return fixedNoNegZero(value, 2) + '\u00b0';
  }

  function formatKHzOrHzTrim(value) {
    return formatHz(value);
  }

  function formatCycles(value) {
    if (!isNum(value)) return '\u2014';
    return trimZeros(value.toFixed(3));
  }

  function niceStep(raw) {
    if (!(raw > 0) || !Number.isFinite(raw)) return 1;
    var exponent = Math.floor(Math.log10(raw));
    var base = Math.pow(10, exponent);
    var fraction = raw / base;
    var nice;
    if (fraction <= 1) nice = 1;
    else if (fraction <= 2) nice = 2;
    else if (fraction <= 2.5) nice = 2.5;
    else if (fraction <= 5) nice = 5;
    else nice = 10;
    return nice * base;
  }

  function niceCeil(value) {
    if (!(value > 0) || !Number.isFinite(value)) return 1;
    var exponent = Math.floor(Math.log10(value));
    var base = Math.pow(10, exponent);
    for (var i = 0; i < NICE_DOMAIN.length; i += 1) {
      var candidate = NICE_DOMAIN[i] * base;
      if (candidate >= value - 1e-12) return candidate;
    }
    return 10 * base;
  }

  function decimalsOf(value) {
    for (var d = 0; d <= 6; d += 1) {
      var scaled = value * Math.pow(10, d);
      if (Math.abs(scaled - Math.round(scaled)) < 1e-6 * Math.max(1, Math.abs(scaled))) return d;
    }
    return 6;
  }

  function timeUnitFor(span) {
    if (!(span > 0) || !Number.isFinite(span)) return { unit: 'ms', factor: 1e3, digits: 3 };
    if (span >= 1) return { unit: 's', factor: 1, digits: span >= 10 ? 1 : 2 };
    if (span >= 0.01) return { unit: 'ms', factor: 1e3, digits: span >= 0.1 ? 2 : 3 };
    if (span >= 0.002) return { unit: 'ms', factor: 1e3, digits: 3 };
    if (span >= 0.0001) return { unit: '\u00b5s', factor: 1e6, digits: 1 };
    return { unit: '\u00b5s', factor: 1e6, digits: 2 };
  }

  function formatTimeInUnit(seconds, unitInfo, trim) {
    if (!isNum(seconds)) return '\u2014';
    var value = seconds * unitInfo.factor;
    if (trim) return trimZeros(fixedNoNegZero(value, unitInfo.digits)) + ' ' + unitInfo.unit;
    return fixedNoNegZero(value, unitInfo.digits) + ' ' + unitInfo.unit;
  }

  function numbersClose(a, b) {
    if (!isNum(a) || !isNum(b)) return false;
    return Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a), Math.abs(b));
  }

  function svgNode(name, attrs) {
    var node = document.createElementNS(SVG_NS, name);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        node.setAttribute(key, attrs[key]);
      });
    }
    return node;
  }

  function makeEl(tag, className, text) {
    var el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function snapshotId(snapshot) {
    if (!snapshot || typeof snapshot !== 'object') return 0;
    if (snapshotIds) {
      var found = snapshotIds.get(snapshot);
      if (!found) {
        snapshotIdSeq += 1;
        found = snapshotIdSeq;
        snapshotIds.set(snapshot, found);
      }
      return found;
    }
    snapshotIdSeq += 1;
    return snapshotIdSeq;
  }

  function cloneSnapshot(snapshot) {
    if (!snapshot || typeof snapshot !== 'object') return null;
    try {
      return JSON.parse(JSON.stringify(snapshot));
    } catch (error) {
      return null;
    }
  }

  function prefersReducedMotion() {
    try {
      return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    } catch (error) {
      return false;
    }
  }

  /* ------------------------------------------------------------------ */
  /* Snapshot parsing (actual arrays only)                               */
  /* ------------------------------------------------------------------ */

  function parseSnapshot(snapshot) {
    if (!snapshot || typeof snapshot !== 'object') {
      return { ok: false, code: 'missing', message: 'No preview snapshot is available.' };
    }
    var r = snapshot.resistance_ohm;
    var f = snapshot.frequency_hz;
    if (!isNum(r) || r <= 0) {
      return { ok: false, code: 'bad-meta', message: 'The snapshot has no valid resistance value.' };
    }
    if (!isNum(f) || f <= 0) {
      return { ok: false, code: 'bad-meta', message: 'The snapshot has no valid frequency value.' };
    }
    var drive = snapshot.drive;
    var wave = snapshot.wave;
    if (!Array.isArray(drive) || !Array.isArray(wave)) {
      return { ok: false, code: 'no-arrays', message: 'Simulated waveform arrays are missing from this preview.' };
    }
    if (drive.length !== wave.length) {
      return {
        ok: false,
        code: 'length-mismatch',
        message: 'IN has ' + drive.length + ' samples but OUT has ' + wave.length + '; mismatched arrays cannot be overlaid.'
      };
    }
    var n = drive.length;
    if (n < MIN_SAMPLES) {
      return { ok: false, code: 'short', message: 'At least two waveform samples are needed to draw a trace.' };
    }
    var t = new Float64Array(n);
    var vin = new Float64Array(n);
    var vout = new Float64Array(n);
    var maxOutAbs = 0;
    var maxInAbs = 0;
    for (var i = 0; i < n; i += 1) {
      var d = drive[i];
      var w = wave[i];
      if (!Array.isArray(d) || !Array.isArray(w) || d.length < 2 || w.length < 2) {
        return { ok: false, code: 'malformed', message: 'A waveform sample is malformed.' };
      }
      if (!isNum(d[0]) || !isNum(d[1]) || !isNum(w[0]) || !isNum(w[1])) {
        return { ok: false, code: 'nonfinite', message: 'Waveform samples contain non-finite values.' };
      }
      if (i > 0 && !(d[0] > t[i - 1])) {
        return { ok: false, code: 'unsorted', message: 'Sample times are not strictly ascending.' };
      }
      var tolerance = 1e-9 * Math.max(1, Math.abs(d[0]));
      if (Math.abs(d[0] - w[0]) > tolerance) {
        return { ok: false, code: 'time-axis', message: 'IN and OUT sample times do not match.' };
      }
      t[i] = d[0];
      vin[i] = d[1];
      vout[i] = w[1];
      var ad = Math.abs(d[1]);
      var aw = Math.abs(w[1]);
      if (ad > maxInAbs) maxInAbs = ad;
      if (aw > maxOutAbs) maxOutAbs = aw;
    }
    var t0 = t[0];
    var t1 = t[n - 1];
    var span = t1 - t0;
    if (!(span > 0)) {
      return { ok: false, code: 'span', message: 'Sample times do not cover a positive time span.' };
    }
    var metricsOk = isNum(snapshot.output_vpp) && isNum(snapshot.gain_db) && isNum(snapshot.phase_deg);
    return {
      ok: true,
      code: 'ok',
      snapshot: snapshot,
      n: n,
      r: r,
      f: f,
      capacitance: isNum(snapshot.capacitance_f) ? snapshot.capacitance_f : null,
      inputVpp: isNum(snapshot.input_vpp) ? snapshot.input_vpp : null,
      outputVpp: isNum(snapshot.output_vpp) ? snapshot.output_vpp : null,
      rmsV: isNum(snapshot.rms_v) ? snapshot.rms_v : null,
      gainDb: isNum(snapshot.gain_db) ? snapshot.gain_db : null,
      phaseDeg: isNum(snapshot.phase_deg) ? snapshot.phase_deg : null,
      cutoffHz: isNum(snapshot.cutoff_hz) ? snapshot.cutoff_hz : null,
      verdict: typeof snapshot.verdict === 'string' ? snapshot.verdict : '',
      t: t,
      vin: vin,
      vout: vout,
      t0: t0,
      t1: t1,
      span: span,
      cyclesSpan: span * f,
      maxOutAbs: maxOutAbs,
      maxInAbs: maxInAbs,
      maxAbs: Math.max(maxOutAbs, maxInAbs),
      metricsOk: metricsOk
    };
  }

  /* Linear interpolation between the two real bracketing samples. No extrapolation. */
  function valueAt(parsed, field, time) {
    if (!parsed || !parsed.ok || !isNum(time)) return null;
    var times = parsed.t;
    var values = field === 'in' ? parsed.vin : parsed.vout;
    var n = parsed.n;
    var eps = 1e-12 * Math.max(1, Math.abs(parsed.t0), Math.abs(parsed.t1));
    if (time < parsed.t0 - eps || time > parsed.t1 + eps) return null;
    if (time <= parsed.t0) return values[0];
    if (time >= parsed.t1) return values[n - 1];
    var lo = 0;
    var hi = n - 1;
    while (hi - lo > 1) {
      var mid = (lo + hi) >> 1;
      if (times[mid] <= time) lo = mid;
      else hi = mid;
    }
    var t0 = times[lo];
    var t1 = times[hi];
    if (time === t0) return values[lo];
    if (time === t1) return values[hi];
    var ratio = (time - t0) / (t1 - t0);
    return values[lo] + (values[hi] - values[lo]) * ratio;
  }

  function arraysMatch(A, B) {
    if (!A || !B || A.n !== B.n) return false;
    var scale = Math.max(1, A.maxAbs, B.maxAbs);
    var tol = 1e-12 * scale;
    for (var i = 0; i < A.n; i += 1) {
      if (Math.abs(A.t[i] - B.t[i]) > 1e-12 * Math.max(1, Math.abs(A.t[i]))) return false;
      if (Math.abs(A.vout[i] - B.vout[i]) > tol) return false;
      if (Math.abs(A.vin[i] - B.vin[i]) > tol) return false;
    }
    return true;
  }

  /* ------------------------------------------------------------------ */
  /* Derived comparison text                                             */
  /* ------------------------------------------------------------------ */

  function describeChange(A, B, model) {
    var sameR = model.sameR;
    var sameF = model.sameF;
    var d = model.deltas;
    if (sameR && sameF) {
      if (model.arraysMatch) {
        return 'No variable changed: A and B use the same settings (' + formatOhm(A.r) + ' at ' + formatHz(A.f) +
          '). The sampled arrays and derived values match (\u0394 0), so any overlap is the same simulated trace.';
      }
      return 'No variable changed: A and B use the same settings (' + formatOhm(A.r) + ' at ' + formatHz(A.f) +
        '), but the returned sample arrays differ. Compare the plotted traces directly.';
    }
    var evidence = 'Evidence: Vpp ' + formatVpp(A.outputVpp) + ' \u2192 ' + formatVpp(B.outputVpp) +
      ' (' + signedFixed(d.vpp, 3) + ' Vpp), gain ' + signedFixed(d.gain, 2) + ' dB, phase ' +
      signedFixed(d.phase, 2) + '\u00b0.';
    if (sameR) {
      var freqDir = B.f > A.f ?
        'Higher frequency pushes the RC low-pass further into attenuation.' :
        'Lower frequency moves the RC low-pass toward its passband.';
      return 'Only frequency changed (' + formatHz(A.f) + ' \u2192 ' + formatHz(B.f) + ') at R1 ' +
        formatOhm(A.r) + '; R1 and C1 stayed fixed. ' + freqDir + ' ' + evidence;
    }
    if (sameF) {
      var rDir = B.r > A.r ?
        'Higher R1 increases \u03c4 = R1\u00b7C1, lowering the cutoff.' :
        'Lower R1 decreases \u03c4 = R1\u00b7C1, raising the cutoff.';
      return 'Only R1 changed (' + formatOhm(A.r) + ' \u2192 ' + formatOhm(B.r) + ') at ' + formatHz(A.f) +
        '; frequency and C1 stayed fixed. ' + rDir + ' ' + evidence;
    }
    return 'Both R1 (' + formatOhm(A.r) + ' \u2192 ' + formatOhm(B.r) + ') and frequency (' +
      formatHz(A.f) + ' \u2192 ' + formatHz(B.f) + ') changed, so the difference cannot be attributed to one control alone. ' + evidence;
  }

  function buildModel(A, B, cur, pinned, options) {
    var mode = options.mode === 'cycles' ? 'cycles' : 'time';
    var model = {
      A: A,
      B: B,
      cur: cur,
      pinned: pinned,
      mode: mode,
      showInputRef: !!options.showInputRef,
      showA: options.showA !== false,
      showB: options.showB !== false,
      hasA: !!A,
      hasB: !!B,
      sameR: false,
      sameF: false,
      deltas: null,
      arraysMatch: false,
      changeText: '',
      changeKind: 'waiting',
      xMin: 0,
      xMax: 1,
      xSpan: 1,
      xUnit: 'ms',
      xFactor: 1e3,
      xDigits: 3,
      xModeLabel: 'Time (ms)',
      xCaptionFull: 'Time (ms)',
      cursorAvailable: false,
      cursorMin: 0,
      cursorMax: 0,
      cursorSpan: 0,
      yMax: 1.2,
      boundsNote: '',
      frequenciesDiffer: false
    };
    if (A && B) {
      model.sameR = A.r === B.r;
      model.sameF = A.f === B.f;
      model.frequenciesDiffer = A.f !== B.f;
    }
    if (A) {
      if (mode === 'cycles') {
        model.xUnit = 'cycles';
        model.xFactor = 1;
        model.xDigits = 3;
        model.xModeLabel = 'Normalized cycles (t \u00d7 f)';
        model.xCaptionFull = 'Normalized cycles (t \u00d7 f)';
      } else {
        var unit = timeUnitFor((A && B) ? Math.max(A.t1, B.t1) - Math.min(A.t0, B.t0) : A.span);
        model.xUnit = unit.unit;
        model.xFactor = unit.factor;
        model.xDigits = unit.digits;
        model.xModeLabel = 'Time (' + unit.unit + ')';
        model.xCaptionFull = 'Time (' + unit.unit + ')';
      }
    }
    function x0Of(parsed) {
      return mode === 'cycles' ? parsed.t0 * parsed.f : parsed.t0;
    }
    function x1Of(parsed) {
      return mode === 'cycles' ? parsed.t1 * parsed.f : parsed.t1;
    }
    if (B && !A) {
      /* Nothing is drawn until A is pinned; keep a neutral dummy domain. */
      model.xMin = 0;
      model.xMax = 1;
      model.xSpan = 1;
    } else if (A && B) {
      var a0 = x0Of(A);
      var a1 = x1Of(A);
      var b0 = x0Of(B);
      var b1 = x1Of(B);
      model.xMin = Math.min(a0, b0);
      model.xMax = Math.max(a1, b1);
      model.xSpan = model.xMax - model.xMin;
      model.cursorMin = Math.max(a0, b0);
      model.cursorMax = Math.min(a1, b1);
      model.cursorSpan = model.cursorMax - model.cursorMin;
      var tiny = 1e-12 * Math.max(1, Math.abs(model.cursorMin), Math.abs(model.cursorMax));
      model.cursorAvailable = model.cursorSpan > tiny;
    } else if (A) {
      model.xMin = x0Of(A);
      model.xMax = x1Of(A);
      model.xSpan = model.xMax - model.xMin;
      model.cursorAvailable = false;
    }
    if (!(model.xSpan > 0)) {
      model.xMin = 0;
      model.xMax = 1;
      model.xSpan = 1;
      model.cursorAvailable = false;
      model.cursorSpan = 0;
    }
    /* Common voltage bounds across A and B (inputs only when the reference is on). */
    var maxAbs = 0;
    if (A) {
      maxAbs = Math.max(maxAbs, A.maxOutAbs);
      if (model.showInputRef) maxAbs = Math.max(maxAbs, A.maxInAbs);
    }
    if (B) {
      maxAbs = Math.max(maxAbs, B.maxOutAbs);
      if (model.showInputRef) maxAbs = Math.max(maxAbs, B.maxInAbs);
    }
    model.yMax = niceCeil(Math.max(maxAbs * 1.08, 0.05));
    if (A && B && A.metricsOk && B.metricsOk) {
      model.deltas = {
        vpp: B.outputVpp - A.outputVpp,
        gain: B.gainDb - A.gainDb,
        phase: B.phaseDeg - A.phaseDeg
      };
    }
    if (A && B && model.deltas) {
      model.arraysMatch = model.sameR && model.sameF ? arraysMatch(A, B) : false;
      if (model.sameR && model.sameF) model.changeKind = 'identical';
      else if (model.sameR) model.changeKind = 'frequency';
      else if (model.sameF) model.changeKind = 'resistance';
      else model.changeKind = 'both';
      model.changeText = describeChange(A, B, model);
    } else {
      model.changeKind = 'waiting';
    }
    return model;
  }

  /* Pure cursor values from the current model + normalized fraction 0..1. */
  function computeCursorSample(model, fraction) {
    if (!model || !model.cursorAvailable || !model.A || !model.B) return null;
    var f = clamp(fraction, 0, 1);
    var x = model.cursorMin + f * model.cursorSpan;
    var tA = model.mode === 'cycles' ? x / model.A.f : x;
    var tB = model.mode === 'cycles' ? x / model.B.f : x;
    return {
      fraction: f,
      x: x,
      tA: tA,
      tB: tB,
      aOut: valueAt(model.A, 'out', tA),
      bOut: valueAt(model.B, 'out', tB),
      aIn: valueAt(model.A, 'in', tA),
      bIn: valueAt(model.B, 'in', tB)
    };
  }

  /* ------------------------------------------------------------------ */
  /* mount()                                                             */
  /* ------------------------------------------------------------------ */

  function mount(root, bridge) {
    if (!root || root.nodeType !== 1) {
      throw new TypeError('ScopeCompare.mount requires a root element.');
    }
    var uid = 's2cmp' + (instanceSeq += 1);
    var b = bridge && typeof bridge === 'object' ? bridge : {};
    var hasSetCircuit = typeof b.setCircuit === 'function';

    var destroyed = false;
    var active = false;
    var hostState = null;
    var pinned = null; /* {snapshot, parsed, r, f, key, serial} */
    var pinSeq = 0;
    var options = { mode: 'time', showInputRef: false, showA: true, showB: true };
    var cursor = { active: false, fraction: 0.5 };
    var currentModel = null;
    var currentGeom = null;
    var requestNotice = null;
    var lastSignature = '';
    var lastBId = 0;
    var lastPinSerial = 0;
    var lastFocused = null;
    var revokeTimer = null;
    var activeAnim = null;
    var resizeObserver = null;
    var roObserved = false;
    var drag = null;
    var parseCache = { snapshot: null, r: null, f: null, parsed: null };
    var measureCanvas = document.createElement('canvas');
    var measureCtx = null;
    try {
      measureCtx = measureCanvas.getContext ? measureCanvas.getContext('2d') : null;
    } catch (error) {
      measureCtx = null;
    }
    var renderCount = 0;
    var exportCount = 0;

    /* ---------------------------- markup ----------------------------- */

    var section = document.createElement('section');
    section.className = 's2-compare';
    section.setAttribute('data-s2', 'compare');
    section.setAttribute('aria-label', 'Compare two RC experiments');
    section.hidden = true;
    section.innerHTML = [
      '<header class="s2-compare-head">',
      '  <div class="s2-compare-heading">',
      '    <div class="s2-compare-kicker"><span class="s2-compare-kicker-mark" aria-hidden="true"></span>Practice tool \u00b7 Compare</div>',
      '    <h2 class="s2-compare-title">Pin a trace, change the circuit, compare A with B</h2>',
      '    <p class="s2-compare-intro">A is a frozen copy of one simulated preview. B follows the live workspace settings. Compare never checks, saves or grades a reading.</p>',
      '  </div>',
      '  <div class="s2-compare-actions" role="group" aria-label="Pinned trace and export actions">',
      '    <button type="button" class="s2-compare-btn s2-compare-btn--primary" data-s2-compare-action="pin" data-focus-key="pin">Pin this trace as A</button>',
      '    <button type="button" class="s2-compare-btn s2-compare-btn--outline" data-s2-compare-action="clear" data-focus-key="clear" hidden>Clear pin</button>',
      '    <button type="button" class="s2-compare-btn s2-compare-btn--outline" data-s2-compare-action="export" data-focus-key="export" disabled>Export annotated PNG</button>',
      '  </div>',
      '</header>',
      '<div class="s2-compare-summary" role="group" aria-label="Pinned A and current workspace B">',
      '  <div class="s2-compare-summary-col s2-compare-summary-a" data-ref="summaryA">',
      '    <div class="s2-compare-summary-label"><span class="s2-compare-pin-dot" aria-hidden="true"></span>Pinned A</div>',
      '    <div class="s2-compare-summary-state" data-ref="aState">Nothing pinned yet</div>',
      '    <div class="s2-compare-summary-values" data-ref="aValues" hidden></div>',
      '  </div>',
      '  <div class="s2-compare-summary-col s2-compare-summary-b" data-ref="summaryB">',
      '    <div class="s2-compare-summary-label">Current workspace \u00b7 B</div>',
      '    <div class="s2-compare-summary-state" data-ref="bState">Waiting for the workspace state</div>',
      '    <div class="s2-compare-summary-values" data-ref="bValues" hidden></div>',
      '  </div>',
      '</div>',
      '<section class="s2-compare-scope" data-ref="scope" aria-label="A and B overlay oscilloscope">',
      '  <div class="s2-compare-scope-head">',
      '    <div class="s2-compare-scope-title"><span class="s2-compare-scope-name">Overlay</span><span class="s2-compare-sim-tag">Simulated</span></div>',
      '    <div class="s2-compare-scope-controls">',
      '      <div class="s2-compare-seg" role="group" aria-label="Horizontal axis mode">',
      '        <button type="button" class="s2-compare-seg-btn" data-s2-compare-mode="time" data-focus-key="mode-time" aria-pressed="true">Real time</button>',
      '        <button type="button" class="s2-compare-seg-btn" data-s2-compare-mode="cycles" data-focus-key="mode-cycles" aria-pressed="false">Normalized cycles</button>',
      '      </div>',
      '      <button type="button" class="s2-compare-toggle" data-s2-compare-action="input-ref" data-focus-key="input-ref" aria-pressed="false">Input reference</button>',
      '    </div>',
      '  </div>',
      '  <div class="s2-compare-legend" data-ref="legend" role="group" aria-label="Trace legend and visibility toggles" hidden></div>',
      '  <div class="s2-compare-plot-wrap" data-ref="plotWrap" tabindex="-1" role="img" aria-label="Overlay plot. No trace pinned yet." aria-orientation="horizontal" aria-valuemin="0" aria-valuemax="100" aria-valuenow="50" aria-valuetext="Inspection cursor off" aria-describedby="' + uid + '-hint">',
      '    <svg class="s2-compare-plot" data-ref="plot" aria-hidden="true" focusable="false" viewBox="0 0 600 240" preserveAspectRatio="none">',
      '      <g data-ref="grid"></g>',
      '      <line data-ref="zeroLine" class="s2-compare-zero-line" style="display:none"/>',
      '      <g class="s2-compare-traces" data-ref="traces">',
      '        <path class="s2-compare-trace s2-compare-trace--a-in" data-series="a-in" d=""/>',
      '        <path class="s2-compare-trace s2-compare-trace--b-in" data-series="b-in" d=""/>',
      '        <path class="s2-compare-trace s2-compare-trace--a-out" data-series="a-out" d=""/>',
      '        <path class="s2-compare-trace s2-compare-trace--b-out" data-series="b-out" d=""/>',
      '      </g>',
      '      <g class="s2-compare-cursor" data-ref="cursor" style="display:none">',
      '        <line data-ref="cursorLine" class="s2-compare-cursor-line"/>',
      '        <rect data-ref="cursorTab" class="s2-compare-cursor-tab" width="12" height="4" rx="2"/>',
      '        <circle data-ref="markAIn" class="s2-compare-marker s2-compare-marker--a-in" r="2.8"/>',
      '        <circle data-ref="markBIn" class="s2-compare-marker s2-compare-marker--b-in" r="2.8"/>',
      '        <circle data-ref="markAOut" class="s2-compare-marker s2-compare-marker--a-out" r="4.4"/>',
      '        <rect data-ref="markBOut" class="s2-compare-marker s2-compare-marker--b-out" width="8.4" height="8.4" x="-4.2" y="-4.2"/>',
      '      </g>',
      '      <g class="s2-compare-plot-empty" data-ref="emptyMsg">',
      '        <text data-ref="emptyTitle" class="s2-compare-empty-title" text-anchor="middle"></text>',
      '        <text data-ref="emptyDetail" class="s2-compare-empty-detail" text-anchor="middle"></text>',
      '      </g>',
      '    </svg>',
      '  </div>',
      '  <div class="s2-compare-readouts" data-ref="readouts" role="group" aria-label="Values at the inspection cursor">',
      '    <div class="s2-compare-readout s2-compare-readout--time">',
      '      <span class="s2-compare-readout-label" data-ref="cursorLabel">Shared time</span>',
      '      <span class="s2-compare-readout-value"><b data-ref="cursorValue">\u2014</b><span class="s2-compare-unit" data-ref="cursorUnit"></span></span>',
      '      <span class="s2-compare-readout-sub" data-ref="cursorSub">Cursor off \u2014 drag, tap, or use arrow keys on the plot.</span>',
      '    </div>',
      '    <div class="s2-compare-readout s2-compare-readout--a-out">',
      '      <span class="s2-compare-readout-label">A OUT</span>',
      '      <span class="s2-compare-readout-value"><b data-ref="valAOut">\u2014</b><span class="s2-compare-unit">V</span></span>',
      '    </div>',
      '    <div class="s2-compare-readout s2-compare-readout--b-out">',
      '      <span class="s2-compare-readout-label">B OUT</span>',
      '      <span class="s2-compare-readout-value"><b data-ref="valBOut">\u2014</b><span class="s2-compare-unit">V</span></span>',
      '    </div>',
      '    <div class="s2-compare-readout s2-compare-readout--a-in" data-ref="rowAIn" hidden>',
      '      <span class="s2-compare-readout-label">A IN ref</span>',
      '      <span class="s2-compare-readout-value"><b data-ref="valAIn">\u2014</b><span class="s2-compare-unit">V</span></span>',
      '    </div>',
      '    <div class="s2-compare-readout s2-compare-readout--b-in" data-ref="rowBIn" hidden>',
      '      <span class="s2-compare-readout-label">B IN ref</span>',
      '      <span class="s2-compare-readout-value"><b data-ref="valBIn">\u2014</b><span class="s2-compare-unit">V</span></span>',
      '    </div>',
      '  </div>',
      '  <p class="s2-compare-hint" id="' + uid + '-hint" data-ref="hint">Drag on the plot or focus it and use the arrow keys to inspect both traces. Cursor values are linearly interpolated between adjacent simulated samples and never extrapolated. Tap the plot to place or hide the cursor; tap the legend to show or hide A or B.</p>',
      '  <p class="s2-compare-coverage" data-ref="coverage"></p>',
      '  <div class="s2-compare-mode-note" data-ref="modeNote" hidden></div>',
      '</section>',
      '<section class="s2-compare-workspace" aria-label="Change the real workspace for B">',
      '  <div class="s2-compare-workspace-head">',
      '    <h3 class="s2-compare-h3">Change the real workspace for B</h3>',
      '    <button type="button" class="s2-compare-btn s2-compare-btn--outline s2-compare-btn--compact" data-s2-compare-action="restore-a" data-focus-key="restore-a" hidden>Restore A settings</button>',
      '  </div>',
      '  <div class="s2-compare-suggestions" data-ref="suggestions" role="group" aria-label="Suggested one-control changes"></div>',
      '  <p class="s2-compare-workspace-msg" data-ref="workspaceMsg" role="status" aria-live="polite"></p>',
      '</section>',
      '<section class="s2-compare-result" aria-label="Derived differences between A and B">',
      '  <div class="s2-compare-deltas" data-ref="deltas">',
      '    <div class="s2-compare-delta"><span class="s2-compare-delta-label">\u0394 Vpp</span><span class="s2-compare-delta-value" data-ref="deltaVpp">\u2014</span><span class="s2-compare-delta-sub" data-ref="deltaVppSub">Needs pinned A and ready B</span></div>',
      '    <div class="s2-compare-delta"><span class="s2-compare-delta-label">\u0394 Gain</span><span class="s2-compare-delta-value" data-ref="deltaGain">\u2014</span><span class="s2-compare-delta-sub" data-ref="deltaGainSub">Needs pinned A and ready B</span></div>',
      '    <div class="s2-compare-delta"><span class="s2-compare-delta-label">\u0394 Phase</span><span class="s2-compare-delta-value" data-ref="deltaPhase">\u2014</span><span class="s2-compare-delta-sub" data-ref="deltaPhaseSub">Needs pinned A and ready B</span></div>',
      '  </div>',
      '  <div class="s2-compare-what">',
      '    <h3 class="s2-compare-h3">What changed</h3>',
      '    <p class="s2-compare-what-text" data-ref="whatChanged">Pin the current preview as A to begin.</p>',
      '  </div>',
      '</section>',
      '<p class="s2-compare-foot">Compare reads simulated preview snapshots only and makes no network requests of its own. PNG export is rendered locally in this browser.</p>',
      '<div class="s2-compare-sr" role="status" aria-live="polite" data-ref="live"></div>'
    ].join('\n');

    function q(ref) { return section.querySelector('[data-ref="' + ref + '"]'); }
    var els = {
      heading: section.querySelector('.s2-compare-heading'),
      actions: section.querySelector('.s2-compare-actions'),
      pinBtn: section.querySelector('[data-s2-compare-action="pin"]'),
      clearBtn: section.querySelector('[data-s2-compare-action="clear"]'),
      exportBtn: section.querySelector('[data-s2-compare-action="export"]'),
      restoreBtn: section.querySelector('[data-s2-compare-action="restore-a"]'),
      inputRefBtn: section.querySelector('[data-s2-compare-action="input-ref"]'),
      modeBtns: Array.prototype.slice.call(section.querySelectorAll('[data-s2-compare-mode]')),
      summaryA: q('summaryA'),
      summaryB: q('summaryB'),
      aState: q('aState'),
      aValues: q('aValues'),
      bState: q('bState'),
      bValues: q('bValues'),
      scope: q('scope'),
      legend: q('legend'),
      plotWrap: q('plotWrap'),
      plot: q('plot'),
      grid: q('grid'),
      zeroLine: q('zeroLine'),
      traces: q('traces'),
      traceAIn: section.querySelector('[data-series="a-in"]'),
      traceBIn: section.querySelector('[data-series="b-in"]'),
      traceAOut: section.querySelector('[data-series="a-out"]'),
      traceBOut: section.querySelector('[data-series="b-out"]'),
      cursorGroup: q('cursor'),
      cursorLine: q('cursorLine'),
      cursorTab: q('cursorTab'),
      markAIn: q('markAIn'),
      markBIn: q('markBIn'),
      markAOut: q('markAOut'),
      markBOut: q('markBOut'),
      emptyMsg: q('emptyMsg'),
      emptyTitle: q('emptyTitle'),
      emptyDetail: q('emptyDetail'),
      readouts: q('readouts'),
      cursorLabel: q('cursorLabel'),
      cursorValue: q('cursorValue'),
      cursorUnit: q('cursorUnit'),
      cursorSub: q('cursorSub'),
      valAOut: q('valAOut'),
      valBOut: q('valBOut'),
      valAIn: q('valAIn'),
      valBIn: q('valBIn'),
      rowAIn: q('rowAIn'),
      rowBIn: q('rowBIn'),
      hint: q('hint'),
      coverage: q('coverage'),
      modeNote: q('modeNote'),
      suggestions: q('suggestions'),
      workspaceMsg: q('workspaceMsg'),
      deltaVpp: q('deltaVpp'),
      deltaGain: q('deltaGain'),
      deltaPhase: q('deltaPhase'),
      deltaVppSub: q('deltaVppSub'),
      deltaGainSub: q('deltaGainSub'),
      deltaPhaseSub: q('deltaPhaseSub'),
      whatChanged: q('whatChanged'),
      live: q('live')
    };

    /* ------------------------- measurement --------------------------- */

    function measureText(font, text) {
      if (measureCtx) {
        measureCtx.font = font;
        var width = measureCtx.measureText(String(text)).width;
        if (Number.isFinite(width) && width >= 0) return width;
      }
      return String(text).length * 7.2;
    }

    function wrapTextLines(font, text, maxWidth) {
      var words = String(text || '').split(/\s+/).filter(Boolean);
      var lines = [];
      var line = '';
      for (var i = 0; i < words.length; i += 1) {
        var candidate = line ? line + ' ' + words[i] : words[i];
        if (line && measureText(font, candidate) > maxWidth) {
          lines.push(line);
          line = words[i];
        } else {
          line = candidate;
        }
      }
      if (line) lines.push(line);
      return lines.length ? lines : [''];
    }

    /* ---------------------------- state ------------------------------ */

    function resolveCurrent(state) {
      var base = {
        status: 'pending', parsed: null, r: null, f: null, message: '', code: ''
      };
      if (!state || typeof state !== 'object') {
        base.message = 'Waiting for the workspace state.';
        return base;
      }
      var r = state.r;
      var f = state.f;
      base.r = isNum(r) ? r : null;
      base.f = isNum(f) ? f : null;
      if (!isNum(r) || !isNum(f)) {
        base.status = 'invalid';
        base.code = 'settings-nonfinite';
        base.message = 'Current R1 or frequency is not a finite number. Correct the workspace controls.';
        return base;
      }
      if (r < R_MIN || r > R_MAX || f < F_MIN || f > F_MAX) {
        base.status = 'invalid';
        base.code = 'settings-range';
        base.message = 'Current settings are out of range (R1 ' + formatOhm(r) + ', ' + formatHz(f) +
          '). Use R1 220\u20134700 \u03a9 and frequency 50\u20135000 Hz.';
        return base;
      }
      var st = state.status;
      if (st === 'invalid') {
        base.status = 'invalid';
        base.code = 'host-invalid';
        base.message = 'The workspace marked the current settings as invalid. Correct R1 or frequency in the controls.';
        return base;
      }
      if (st === 'error') {
        base.status = 'error';
        base.code = 'host-error';
        base.message = 'The workspace could not load the current preview. Pinned A is kept; B will return when the preview reconnects.';
        return base;
      }
      if (st !== 'ready') {
        base.status = 'pending';
        base.code = 'host-' + String(st);
        base.message = 'Waiting for the current preview at ' + formatOhm(r) + ' and ' + formatHz(f) + '\u2026';
        return base;
      }
      var snap = state.snapshot;
      if (!snap || typeof snap !== 'object') {
        base.status = 'pending';
        base.code = 'stale-null';
        base.message = 'Waiting for the current preview at ' + formatOhm(r) + ' and ' + formatHz(f) + '\u2026';
        return base;
      }
      var sr = snap.resistance_ohm;
      var sf = snap.frequency_hz;
      if (!isNum(sr) || !isNum(sf) || !numbersClose(sr, r) || !numbersClose(sf, f)) {
        base.status = 'pending';
        base.code = 'stale-mismatch';
        base.message = 'Waiting for a preview that matches the current settings (' + formatOhm(r) + ', ' + formatHz(f) + ')\u2026';
        return base;
      }
      var parsed;
      if (parseCache.snapshot === snap && parseCache.r === r && parseCache.f === f) {
        parsed = parseCache.parsed;
      } else {
        parsed = parseSnapshot(snap);
        parseCache = { snapshot: snap, r: r, f: f, parsed: parsed };
      }
      if (!parsed.ok) {
        base.status = 'error';
        base.code = parsed.code;
        base.message = parsed.message || 'The current preview data could not be read.';
        return base;
      }
      base.status = 'ready';
      base.code = 'ok';
      base.parsed = parsed;
      base.message = '';
      return base;
    }

    function announce(text) {
      if (!els.live) return;
      els.live.textContent = '';
      els.live.textContent = String(text || '');
    }

    /* --------------------------- focus ------------------------------- */

    /* Track focus only through listeners on our own root (never read document.activeElement). */
    section.addEventListener('focusin', function (event) {
      if (event.target && event.target.nodeType === 1) lastFocused = event.target;
    });
    section.addEventListener('focusout', function (event) {
      var next = event.relatedTarget;
      if (!next || !section.contains(next)) lastFocused = null;
    });

    function captureFocus() {
      var el = lastFocused;
      if (!el || !section.contains(el)) return null;
      var key = el.getAttribute ? el.getAttribute('data-focus-key') : '';
      if (key) return { key: key };
      if (el === els.plotWrap) return { plot: true };
      return null;
    }

    function findFocusKey(key) {
      if (!key) return null;
      var list = section.querySelectorAll('[data-focus-key]');
      for (var i = 0; i < list.length; i += 1) {
        if (list[i].getAttribute('data-focus-key') === key) return list[i];
      }
      return null;
    }

    function isUsableTarget(el) {
      if (!el || el.hidden || el.disabled) return false;
      if (el === els.plotWrap && els.plotWrap.tabIndex < 0) return false;
      return true;
    }

    function applyFocus(el) {
      if (!isUsableTarget(el)) return false;
      try { el.focus({ preventScroll: true }); } catch (error) { try { el.focus(); } catch (e2) { return false; } }
      return true;
    }

    function focusLogicalFallback(preferred) {
      if (preferred && applyFocus(preferred)) return true;
      if (applyFocus(els.pinBtn)) return true;
      if (applyFocus(els.clearBtn)) return true;
      if (applyFocus(els.plotWrap)) return true;
      if (applyFocus(els.restoreBtn)) return true;
      var buttons = section.querySelectorAll('button');
      for (var i = 0; i < buttons.length; i += 1) {
        if (applyFocus(buttons[i])) return true;
      }
      return false;
    }

    function restoreFocus(token) {
      if (!token || destroyed || !active) return;
      if (token.key) {
        var target = findFocusKey(token.key);
        if (isUsableTarget(target) && applyFocus(target)) return;
        if (token.key === 'clear' || token.key === 'export') {
          if (focusLogicalFallback(els.clearBtn)) return;
        }
        if (token.key.indexOf('suggest-') === 0) {
          if (focusLogicalFallback(els.restoreBtn)) return;
        }
        if (token.key.indexOf('legend-') === 0) {
          if (focusLogicalFallback(els.plotWrap)) return;
        }
        if (focusLogicalFallback(els.restoreBtn)) return;
      }
      if (token.plot) {
        if (focusLogicalFallback(els.plotWrap)) return;
      }
    }

    /* --------------------------- actions ----------------------------- */

    function currentResolved() {
      return resolveCurrent(hostState);
    }

    function pinCurrent() {
      if (!active || destroyed) return;
      var cur = currentResolved();
      if (cur.status !== 'ready' || !cur.parsed) {
        announce('Pin unavailable until the current preview is ready.');
        return;
      }
      var clone = cloneSnapshot(hostState.snapshot);
      if (!clone) {
        announce('The current preview could not be copied.');
        return;
      }
      var parsed = parseSnapshot(clone);
      if (!parsed.ok) {
        announce('The current preview data is incomplete, so it was not pinned.');
        return;
      }
      var wasPinned = !!pinned;
      pinSeq += 1;
      pinned = {
        snapshot: clone,
        parsed: parsed,
        r: parsed.r,
        f: parsed.f,
        key: String(parsed.r) + '@' + String(parsed.f),
        serial: pinSeq
      };
      if (!wasPinned) {
        cursor.fraction = 0.5;
        cursor.active = false;
      }
      requestNotice = null;
      announce((wasPinned ? 'Replaced pinned A with ' : 'Pinned A at ') + formatOhm(pinned.r) + ', ' + formatHz(pinned.f) + '.');
      renderCompare({ reason: 'pin' });
    }

    function clearPin() {
      if (!active || destroyed || !pinned) return;
      pinned = null;
      cursor.active = false;
      cursor.fraction = 0.5;
      requestNotice = null;
      announce('Cleared pinned A trace.');
      renderCompare({ reason: 'clear' });
    }

    function callBridgeCircuit(targetR, targetF) {
      if (!hasSetCircuit || !active || destroyed) return;
      if (!isNum(targetR) || !isNum(targetF) || targetR < R_MIN || targetR > R_MAX || targetF < F_MIN || targetF > F_MAX) {
        requestNotice = { tone: 'error', text: 'Those settings are outside the supported range (R1 220\u20134700 \u03a9, 50\u20135000 Hz).' };
        renderWorkspace();
        return;
      }
      var accepted = false;
      try {
        accepted = b.setCircuit({ r: targetR, f: targetF }) === true;
      } catch (error) {
        accepted = false;
      }
      if (accepted) {
        requestNotice = {
          r: targetR,
          f: targetF,
          tone: 'pending',
          text: 'Requested ' + formatOhm(targetR) + ' at ' + formatHz(targetF) + ' from the workspace. Waiting for the matching preview\u2026'
        };
        announce('Requested ' + formatOhm(targetR) + ' at ' + formatHz(targetF) + '. Waiting for the workspace preview.');
      } else {
        requestNotice = {
          tone: 'error',
          text: 'The workspace did not accept ' + formatOhm(targetR) + ' at ' + formatHz(targetF) + '.'
        };
        announce('The workspace did not accept those settings.');
      }
      if (requestNotice && requestNotice.tone === 'pending') {
        var after = currentResolved();
        if (after.status === 'ready' && numbersClose(after.r, targetR) && numbersClose(after.f, targetF)) {
          requestNotice = null;
          announce('Workspace updated to ' + formatOhm(targetR) + ' at ' + formatHz(targetF) + '.');
          renderCompare({ reason: 'option' });
          return;
        }
      }
      renderWorkspace();
      els.workspaceMsg.classList.toggle('s2-compare-is-error', requestNotice && requestNotice.tone === 'error');
    }

    function restoreA() {
      if (!active || destroyed || !pinned || !hasSetCircuit) return;
      callBridgeCircuit(pinned.r, pinned.f);
    }

    function setMode(mode) {
      if (!active || destroyed) return;
      var next = mode === 'cycles' ? 'cycles' : 'time';
      if (options.mode === next) return;
      options.mode = next;
      renderCompare({ reason: 'option' });
    }

    function toggleInputRef() {
      if (!active || destroyed) return;
      options.showInputRef = !options.showInputRef;
      renderCompare({ reason: 'option' });
    }

    /* --------------------------- legend ------------------------------ */

    function makeSwatch(key) {
      var svg = svgNode('svg', {
        'class': 's2-compare-swatch', viewBox: '0 0 24 8', width: '24', height: '8',
        'aria-hidden': 'true', focusable: 'false'
      });
      svg.appendChild(svgNode('line', {
        'class': 's2-compare-swatch-line', x1: '1', y1: '4', x2: '23', y2: '4'
      }));
      return svg;
    }

    function buildLegendItems(model) {
      var items = [];
      if (model.hasA) {
        items.push({
          key: 'a-out', trace: 'a', interactive: true, pressed: model.showA,
          full: 'A OUT \u00b7 ' + formatOhm(model.A.r) + ' \u00b7 ' + formatHz(model.A.f),
          compact: 'A OUT'
        });
      }
      if (model.hasA && model.hasB) {
        items.push({
          key: 'b-out', trace: 'b', interactive: true, pressed: model.showB,
          full: 'B OUT \u00b7 ' + formatOhm(model.B.r) + ' \u00b7 ' + formatHz(model.B.f),
          compact: 'B OUT'
        });
      }
      if (model.showInputRef && model.hasA) {
        items.push({
          key: 'a-in', trace: 'a', interactive: false,
          full: 'A IN ref \u00b7 ' + formatOhm(model.A.r) + ' \u00b7 ' + formatHz(model.A.f),
          compact: 'A IN'
        });
      }
      if (model.showInputRef && model.hasA && model.hasB) {
        items.push({
          key: 'b-in', trace: 'b', interactive: false,
          full: 'B IN ref \u00b7 ' + formatOhm(model.B.r) + ' \u00b7 ' + formatHz(model.B.f),
          compact: 'B IN'
        });
      }
      return items;
    }

    function renderLegend(model) {
      var wrap = els.legend;
      var items = buildLegendItems(model);
      if (!items.length) {
        wrap.hidden = true;
        wrap.replaceChildren();
        wrap.style.height = '';
        wrap.removeAttribute('data-legend-mode');
        wrap.removeAttribute('data-legend-rows');
        return { mode: 'none', rows: 0, height: 0, items: [] };
      }
      wrap.hidden = false;
      var frag = document.createDocumentFragment();
      items.forEach(function (item) {
        var node;
        if (item.interactive) {
          node = document.createElement('button');
          node.type = 'button';
          node.setAttribute('aria-pressed', item.pressed ? 'true' : 'false');
          node.setAttribute('aria-label', (item.pressed ? 'Hide ' : 'Show ') + item.full + ' trace');
          node.setAttribute('data-focus-key', 'legend-' + item.trace);
          node.title = item.full;
          node.addEventListener('click', function () {
            if (!active || destroyed) return;
            if (item.trace === 'a') options.showA = !options.showA;
            else options.showB = !options.showB;
            renderCompare({ reason: 'option' });
          });
        } else {
          node = document.createElement('span');
          node.setAttribute('aria-label', item.full);
        }
        node.className = 's2-compare-legend-item s2-compare-legend-item--' + item.key +
          (item.interactive ? '' : ' s2-compare-legend-item--static') +
          (item.interactive && !item.pressed ? ' s2-compare-is-off' : '');
        node.setAttribute('data-legend-key', item.key);
        if (item.trace) node.setAttribute('data-trace', item.trace);
        node.appendChild(makeSwatch(item.key));
        var textEl = document.createElement('span');
        textEl.className = 's2-compare-legend-text';
        node.appendChild(textEl);
        item.node = node;
        item.textEl = textEl;
        frag.appendChild(node);
      });
      wrap.replaceChildren(frag);

      var available = wrap.clientWidth;
      if (!(available > 0)) {
        /* Hidden or not laid out yet: leave a usable compact fallback. */
        items.forEach(function (item) { item.textEl.textContent = item.compact; });
        wrap.style.height = '';
        return { mode: 'compact', rows: 1, height: 44, items: items };
      }
      var gap = 6;
      var swatchW = 24;
      var swatchGap = 7;
      var padX = 10;
      function natural(item, labelMode) {
        var label = labelMode === 'full' ? item.full : item.compact;
        var font = item.interactive ? FONT_LEGEND : FONT_LEGEND_STATIC;
        var textW = measureText(font, label);
        return { label: label, width: Math.ceil(textW + swatchW + swatchGap + padX * 2 + 6) };
      }
      var fullTotal = 0;
      var compactTotal = 0;
      items.forEach(function (item, idx) {
        fullTotal += natural(item, 'full').width;
        compactTotal += natural(item, 'compact').width;
        if (idx > 0) {
          fullTotal += gap;
          compactTotal += gap;
        }
      });
      var labelMode = fullTotal <= available + 0.01 ? 'full' : 'compact';
      var mustWrapRefs = labelMode === 'compact' && items.length === 4 && compactTotal > available + 0.01;
      var x = 0;
      var y = 0;
      var rowH = 0;
      var rows = 1;
      items.forEach(function (item) {
        var nat = natural(item, labelMode);
        var w = Math.min(available, nat.width);
        var forceRefRow = mustWrapRefs && item.key === 'a-in' && x > 0;
        if (forceRefRow || (x > 0 && x + w > available + 0.01)) {
          y += rowH + gap;
          x = 0;
          rowH = 0;
          rows += 1;
        }
        item.textEl.textContent = nat.label;
        item.node.style.left = Math.round(x) + 'px';
        item.node.style.top = Math.round(y) + 'px';
        item.node.style.width = Math.round(w) + 'px';
        item.node.style.height = '44px';
        if (nat.width > available + 0.01) item.node.classList.add('s2-compare-is-wrap');
        item.x = x;
        item.y = y;
        item.width = w;
        item.height = 44;
        x += w + gap;
        rowH = Math.max(rowH, 44);
      });
      var totalH = y + rowH;
      wrap.style.height = totalH + 'px';
      wrap.setAttribute('data-legend-mode', labelMode);
      wrap.setAttribute('data-legend-rows', String(rows));
      wrap.setAttribute('data-legend-width', String(Math.round(available)));
      return { mode: labelMode, rows: rows, height: totalH, items: items };
    }

    /* --------------------------- plotting ---------------------------- */

    function renderEmptyMessage(W, H, title, detail) {
      els.emptyMsg.style.display = '';
      els.emptyTitle.textContent = title;
      els.emptyDetail.textContent = '';
      var cx = round2(W / 2);
      var cy = round2(H / 2 - 10);
      els.emptyTitle.setAttribute('x', cx);
      els.emptyTitle.setAttribute('y', cy);
      var lines = wrapTextLines(FONT_EMPTY_DETAIL, detail, Math.max(120, W - 48));
      var lineH = 17;
      var startY = cy + 23;
      for (var i = 0; i < lines.length; i += 1) {
        var tspan = svgNode('tspan', { x: cx, y: round2(startY + i * lineH) });
        tspan.textContent = lines[i];
        els.emptyDetail.appendChild(tspan);
      }
    }

    function hideAllTraces() {
      [els.traceAIn, els.traceBIn, els.traceAOut, els.traceBOut].forEach(function (el) {
        el.setAttribute('d', '');
        el.style.display = 'none';
      });
    }

    function buildTracePath(parsed, field, model, geom) {
      var n = parsed.n;
      var values = field === 'in' ? parsed.vin : parsed.vout;
      var chunks = new Array(n);
      for (var i = 0; i < n; i += 1) {
        var xVal = model.mode === 'cycles' ? parsed.t[i] * parsed.f : parsed.t[i];
        var px = geom.left + ((xVal - geom.xMin) / geom.xSpan) * geom.plotW;
        var py = geom.top + ((geom.yMax - values[i]) / (2 * geom.yMax)) * geom.plotH;
        chunks[i] = (i === 0 ? 'M' : 'L') + round2(px) + ' ' + round2(py);
      }
      return chunks.join('');
    }

    function setTrace(el, parsed, field, model, geom, available, visible) {
      if (!available || !visible) {
        el.setAttribute('d', '');
        el.style.display = 'none';
        return;
      }
      el.style.display = '';
      el.setAttribute('d', buildTracePath(parsed, field, model, geom));
    }

    function drawPlot(model) {
      var wrap = els.plotWrap;
      var W = wrap.clientWidth;
      if (!(W > 0)) {
        currentGeom = null;
        return;
      }
      var desiredH = Math.round(Math.max(220, Math.min(320, W * 0.42)));
      var oldH = parseFloat(wrap.style.height);
      if (!Number.isFinite(oldH) || Math.abs(oldH - desiredH) > 0.5) {
        wrap.style.height = desiredH + 'px';
      }
      var rect = wrap.getBoundingClientRect();
      var width = Math.round(rect.width * 100) / 100;
      var height = Math.round(rect.height * 100) / 100;
      if (!(width > 80 && height > 80)) {
        currentGeom = null;
        return;
      }
      els.plot.setAttribute('viewBox', '0 0 ' + width + ' ' + height);
      wrap.style.removeProperty('--s2-compare-reveal');
      wrap.setAttribute('data-plot-width', '0');

      if (!model.hasA) {
        hideAllTraces();
        els.grid.replaceChildren();
        els.zeroLine.style.display = 'none';
        currentGeom = null;
        els.cursorGroup.style.display = 'none';
        els.cursorLine.style.display = 'none';
        els.cursorTab.style.display = 'none';
        hideMarker(els.markAIn); hideMarker(els.markBIn);
        hideMarker(els.markAOut); hideMarker(els.markBOut);
        wrap.setAttribute('data-cursor-active', 'false');
        clearCursorDataAttrs();
        els.cursorLabel.textContent = model.mode === 'cycles' ? 'Normalized cycle' : 'Shared time';
        els.cursorValue.textContent = '\u2014';
        els.cursorUnit.textContent = '';
        els.cursorSub.textContent = 'Pin a trace as A, then a ready B preview enables the inspection cursor.';
        setReadoutValue(els.valAOut, null);
        setReadoutValue(els.valBOut, null);
        setReadoutValue(els.valAIn, null);
        setReadoutValue(els.valBIn, null);
        els.rowAIn.hidden = true;
        els.rowBIn.hidden = true;
        renderEmptyMessage(width, height, 'No trace pinned yet',
          'Pin the current preview as A to freeze it, then change R1 or frequency in the real workspace for B.');
        wrap.setAttribute('role', 'img');
        wrap.setAttribute('tabindex', '-1');
        wrap.setAttribute('aria-disabled', 'true');
        wrap.setAttribute('aria-label', 'Overlay plot. No trace pinned yet. Pin the current preview to start.');
        wrap.removeAttribute('data-x-min');
        wrap.removeAttribute('data-x-max');
        wrap.removeAttribute('data-x-unit');
        wrap.removeAttribute('data-y-max');
        wrap.removeAttribute('data-plot-left');
        wrap.removeAttribute('data-plot-top');
        wrap.removeAttribute('data-plot-height');
        wrap.removeAttribute('data-a-samples');
        wrap.removeAttribute('data-b-samples');
        wrap.removeAttribute('data-has-overlap');
        return;
      }

      var A = model.A;
      var B = model.B;
      var yStep = niceStep(model.yMax / 2.4);
      var yDec = Math.min(4, decimalsOf(yStep));
      var kMax = Math.floor(model.yMax / yStep + 1e-7);
      var yTicks = [];
      for (var k = -kMax; k <= kMax; k += 1) yTicks.push(k * yStep);
      var maxYW = 0;
      yTicks.forEach(function (v) {
        var w = measureText(FONT_TICK, fixedNoNegZero(v, yDec));
        if (w > maxYW) maxYW = w;
      });
      var left = Math.ceil(Math.max(40, maxYW + 7 + 8));
      var right = 12;
      var top = 24;
      var bottom = 26;
      var plotW = width - left - right;
      var plotH = height - top - bottom;
      if (!(plotW > 40 && plotH > 40)) {
        currentGeom = null;
        return;
      }
      var xSpan = model.xSpan;
      var targetTicks = Math.max(4, Math.min(8, Math.floor(plotW / 70)));
      var stepX = niceStep(xSpan / targetTicks);
      var eps = xSpan * 1e-9;
      var firstX = Math.ceil((model.xMin - eps) / stepX) * stepX;
      var factor = model.xFactor;
      var xDec = model.mode === 'cycles' ? Math.min(4, decimalsOf(stepX)) : Math.min(4, decimalsOf(stepX * factor));
      var xTicks = [];
      for (var t = 0; t < 40; t += 1) {
        var value = firstX + t * stepX;
        if (value > model.xMax + eps) break;
        if (value < model.xMin - eps) continue;
        var text = fixedNoNegZero(value * factor, xDec);
        var pxTick = left + ((value - model.xMin) / xSpan) * plotW;
        var half = measureText(FONT_TICK, text) / 2 + 2;
        if (pxTick - half < 2) continue;
        if (pxTick + half > width - 2) continue;
        var prev = xTicks.length ? xTicks[xTicks.length - 1] : null;
        if (prev && pxTick - half < prev.right + 8) continue;
        xTicks.push({ value: value, x: pxTick, text: text, left: pxTick - half, right: pxTick + half });
      }
      /* Axis captions with measured collision avoidance. */
      function chooseCaptions() {
        var rightCandidates = model.mode === 'cycles' ?
          ['Normalized cycles (t \u00d7 f)', 'Normalized cycles', 'Cycles (t \u00d7 f)', 'Cycles'] :
          [model.xCaptionFull];
        var leftCandidates = ['Voltage (V)', 'V'];
        for (var li = 0; li < leftCandidates.length; li += 1) {
          var lw = measureText(FONT_AXIS_TITLE, leftCandidates[li]);
          for (var ri = 0; ri < rightCandidates.length; ri += 1) {
            var rw = measureText(FONT_AXIS_TITLE, rightCandidates[ri]);
            if (lw + 16 + rw <= plotW + 0.01) {
              return { left: leftCandidates[li], right: rightCandidates[ri] };
            }
          }
        }
        return { left: 'V', right: model.mode === 'cycles' ? 'Cycles' : 'Time (' + model.xUnit + ')' };
      }
      var captions = chooseCaptions();
      var frag = document.createDocumentFragment();
      yTicks.forEach(function (v) {
        if (Math.abs(v) < 1e-12) return;
        var y = round2(top + ((model.yMax - v) / (2 * model.yMax)) * plotH);
        frag.appendChild(svgNode('line', {
          'class': 's2-compare-grid-line', x1: left, y1: y, x2: round2(left + plotW), y2: y
        }));
      });
      xTicks.forEach(function (tick) {
        frag.appendChild(svgNode('line', {
          'class': 's2-compare-grid-line', x1: round2(tick.x), y1: top,
          x2: round2(tick.x), y2: round2(top + plotH)
        }));
      });
      frag.appendChild(svgNode('line', {
        'class': 's2-compare-axis-line', x1: left, y1: top, x2: left, y2: round2(top + plotH)
      }));
      yTicks.forEach(function (v) {
        var y = top + ((model.yMax - v) / (2 * model.yMax)) * plotH;
        var label = svgNode('text', {
          'class': 's2-compare-tick' + (Math.abs(v) < 1e-12 ? ' s2-compare-tick--zero' : ''),
          x: left - 7, y: round2(y + 3.6), 'text-anchor': 'end'
        });
        label.textContent = fixedNoNegZero(v, yDec);
        frag.appendChild(label);
      });
      xTicks.forEach(function (tick) {
        var label = svgNode('text', {
          'class': 's2-compare-tick', x: round2(tick.x), y: round2(height - 9), 'text-anchor': 'middle'
        });
        label.textContent = tick.text;
        frag.appendChild(label);
      });
      var capL = svgNode('text', {
        'class': 's2-compare-axis-title', x: left, y: 13, 'text-anchor': 'start'
      });
      capL.textContent = captions.left;
      frag.appendChild(capL);
      var capR = svgNode('text', {
        'class': 's2-compare-axis-title', x: round2(width - right), y: 13, 'text-anchor': 'end'
      });
      capR.textContent = captions.right;
      frag.appendChild(capR);
      els.grid.replaceChildren(frag);

      var zeroY = round2(top + plotH / 2);
      els.zeroLine.style.display = '';
      els.zeroLine.setAttribute('x1', String(left));
      els.zeroLine.setAttribute('x2', String(round2(left + plotW)));
      els.zeroLine.setAttribute('y1', String(zeroY));
      els.zeroLine.setAttribute('y2', String(zeroY));

      var geom = {
        W: width,
        H: height,
        left: left,
        top: top,
        plotW: plotW,
        plotH: plotH,
        xMin: model.xMin,
        xSpan: model.xSpan,
        yMax: model.yMax
      };
      currentGeom = geom;

      setTrace(els.traceAIn, A, 'in', model, geom, true, model.showInputRef && model.showA);
      setTrace(els.traceBIn, B, 'in', model, geom, !!B, model.showInputRef && model.showB);
      setTrace(els.traceAOut, A, 'out', model, geom, true, model.showA);
      setTrace(els.traceBOut, B, 'out', model, geom, !!B, model.showB);

      els.emptyMsg.style.display = 'none';
      els.emptyTitle.textContent = '';
      els.emptyDetail.replaceChildren();

      wrap.setAttribute('data-plot-left', String(left));
      wrap.setAttribute('data-plot-top', String(top));
      wrap.setAttribute('data-plot-width', String(round2(plotW)));
      wrap.setAttribute('data-plot-height', String(round2(plotH)));
      wrap.setAttribute('data-y-max', String(model.yMax));
      wrap.setAttribute('data-y-min', String(-model.yMax));
      wrap.setAttribute('data-x-min', String(model.xMin));
      wrap.setAttribute('data-x-max', String(model.xMax));
      wrap.setAttribute('data-x-unit', model.mode === 'cycles' ? 'cycles' : model.xUnit);
      wrap.setAttribute('data-x-factor', String(factor));
      wrap.setAttribute('data-x-mode', model.mode);
      wrap.setAttribute('data-a-samples', String(A.n));
      wrap.setAttribute('data-b-samples', B ? String(B.n) : '0');
      wrap.setAttribute('data-cursor-method', 'linear-between-adjacent-samples');
      wrap.setAttribute('data-has-overlap', model.cursorAvailable ? 'true' : 'false');
      if (model.cursorAvailable) {
        wrap.setAttribute('data-cursor-min', String(model.cursorMin));
        wrap.setAttribute('data-cursor-max', String(model.cursorMax));
      } else {
        wrap.removeAttribute('data-cursor-min');
        wrap.removeAttribute('data-cursor-max');
      }
      wrap.setAttribute('data-cursor-domain-min', String(model.cursorMin));
      wrap.setAttribute('data-cursor-domain-max', String(model.cursorMax));

      if (model.cursorAvailable) {
        wrap.setAttribute('role', 'slider');
        wrap.setAttribute('tabindex', '0');
        wrap.removeAttribute('aria-disabled');
        wrap.setAttribute('aria-label', 'Inspection cursor over the A and B simulated waveforms');
        wrap.setAttribute('aria-orientation', 'horizontal');
      } else {
        wrap.setAttribute('role', 'img');
        wrap.setAttribute('tabindex', '-1');
        wrap.setAttribute('aria-disabled', 'true');
        var reason = !B ? ('B preview is ' + model.cur.status + '.') : 'A and B have no shared inspection range.';
        wrap.setAttribute('aria-label', 'Overlay plot. Pinned A is shown; ' + reason);
        ['aria-valuenow', 'aria-valuetext', 'aria-valuemin', 'aria-valuemax'].forEach(function (name) {
          wrap.removeAttribute(name);
        });
      }
      updateCursorDom();
    }

    /* --------------------------- cursor ------------------------------ */

    function cursorUnavailableText(model) {
      if (!model || !model.hasA) return 'Pin a trace as A first.';
      if (!model.hasB) return 'Waiting for the current B preview.';
      if (model.cursorSpan <= 0) return 'A and B have no shared time or cycle overlap.';
      return 'Cursor needs a shared range.';
    }

    function formatTraceTime(seconds, parsed) {
      var unit = timeUnitFor(parsed.span);
      return formatTimeInUnit(seconds, unit, true);
    }

    function computeCursorAriaText(model, sample) {
      if (!sample) return 'Inspection cursor unavailable. ' + cursorUnavailableText(model);
      var parts = [];
      if (model.mode === 'cycles') {
        parts.push('Normalized cycle ' + formatCycles(sample.x) + ' cycles. A time ' + formatTraceTime(sample.tA, model.A) +
          ', B time ' + formatTraceTime(sample.tB, model.B) + '.');
      } else {
        parts.push('Shared time ' + formatTimeInUnit(sample.x, { unit: model.xUnit, factor: model.xFactor, digits: model.xDigits }, false) + '.');
      }
      parts.push('A OUT ' + (sample.aOut == null ? 'unavailable' : formatVolts4(sample.aOut) + ' volts') + '.');
      parts.push('B OUT ' + (sample.bOut == null ? 'unavailable' : formatVolts4(sample.bOut) + ' volts') + '.');
      if (model.showInputRef) {
        parts.push('A IN ' + (sample.aIn == null ? 'unavailable' : formatVolts4(sample.aIn) + ' volts') + '.');
        parts.push('B IN ' + (sample.bIn == null ? 'unavailable' : formatVolts4(sample.bIn) + ' volts') + '.');
      }
      return parts.join(' ');
    }

    function setMarker(el, px, py, isRect) {
      if (isRect) {
        el.setAttribute('x', String(round2(px - 4.2)));
        el.setAttribute('y', String(round2(py - 4.2)));
        el.removeAttribute('cx');
        el.removeAttribute('cy');
      } else {
        el.setAttribute('cx', String(round2(px)));
        el.setAttribute('cy', String(round2(py)));
      }
      el.style.display = '';
    }

    function hideMarker(el) {
      el.style.display = 'none';
    }

    function setReadoutValue(el, value) {
      if (!el) return;
      el.textContent = value == null ? '\u2014' : formatVolts4(value);
    }

    function clearCursorDataAttrs() {
      ['data-cursor-x', 'data-cursor-unit', 'data-cursor-time-a', 'data-cursor-time-b',
        'data-cursor-a-out', 'data-cursor-b-out', 'data-cursor-a-in', 'data-cursor-b-in'
      ].forEach(function (name) { els.plotWrap.removeAttribute(name); });
    }

    function updateCursorDom() {
      var model = currentModel;
      var geom = currentGeom;
      var wrap = els.plotWrap;
      if (!model || !geom || !model.hasA) {
        return;
      }
      var effective = !!(model.cursorAvailable && cursor.active && model.A && model.B);
      if (!effective) {
        els.cursorGroup.style.display = 'none';
        els.cursorLine.style.display = 'none';
        els.cursorTab.style.display = 'none';
        hideMarker(els.markAIn); hideMarker(els.markBIn);
        hideMarker(els.markAOut); hideMarker(els.markBOut);
        wrap.setAttribute('data-cursor-active', 'false');
        clearCursorDataAttrs();
        els.cursorLabel.textContent = model.mode === 'cycles' ? 'Normalized cycle' : 'Shared time';
        els.cursorValue.textContent = '\u2014';
        els.cursorUnit.textContent = '';
        els.cursorSub.textContent = model.cursorAvailable ?
          'Cursor off \u2014 drag, tap, or use arrow keys on the plot.' :
          cursorUnavailableText(model);
        setReadoutValue(els.valAOut, null);
        setReadoutValue(els.valBOut, null);
        setReadoutValue(els.valAIn, null);
        setReadoutValue(els.valBIn, null);
        els.rowAIn.hidden = !model.showInputRef;
        els.rowBIn.hidden = !model.showInputRef;
        if (model.cursorAvailable) {
          wrap.setAttribute('aria-valuemin', '0');
          wrap.setAttribute('aria-valuemax', '100');
          wrap.setAttribute('aria-valuenow', String(Math.round(clamp(cursor.fraction, 0, 1) * 10000) / 100));
          wrap.setAttribute('aria-valuetext', 'Inspection cursor off. Drag, tap, or use the left and right arrow keys on the plot.');
        }
        return;
      }
      var sample = computeCursorSample(model, cursor.fraction);
      if (!sample) return;
      cursor.fraction = sample.fraction;
      var px = geom.left + ((sample.x - geom.xMin) / geom.xSpan) * geom.plotW;
      var yOf = function (v) { return geom.top + ((geom.yMax - v) / (2 * geom.yMax)) * geom.plotH; };
      els.cursorGroup.style.display = '';
      els.cursorLine.style.display = '';
      els.cursorLine.setAttribute('x1', String(round2(px)));
      els.cursorLine.setAttribute('x2', String(round2(px)));
      els.cursorLine.setAttribute('y1', String(geom.top));
      els.cursorLine.setAttribute('y2', String(round2(geom.top + geom.plotH)));
      els.cursorTab.style.display = '';
      els.cursorTab.setAttribute('x', String(round2(px - 6)));
      els.cursorTab.setAttribute('y', String(round2(geom.top + 2)));
      if (model.showInputRef && model.showA && sample.aIn != null) setMarker(els.markAIn, px, yOf(sample.aIn), false);
      else hideMarker(els.markAIn);
      if (model.showInputRef && model.showB && sample.bIn != null) setMarker(els.markBIn, px, yOf(sample.bIn), false);
      else hideMarker(els.markBIn);
      if (model.showA && sample.aOut != null) setMarker(els.markAOut, px, yOf(sample.aOut), false);
      else hideMarker(els.markAOut);
      if (model.showB && sample.bOut != null) setMarker(els.markBOut, px, yOf(sample.bOut), true);
      else hideMarker(els.markBOut);

      els.rowAIn.hidden = !model.showInputRef;
      els.rowBIn.hidden = !model.showInputRef;
      if (model.mode === 'cycles') {
        els.cursorLabel.textContent = 'Normalized cycle';
        els.cursorValue.textContent = formatCycles(sample.x);
        els.cursorUnit.textContent = 'cycles';
        els.cursorSub.textContent = 'A t = ' + formatTraceTime(sample.tA, model.A) +
          ' \u00b7 B t = ' + formatTraceTime(sample.tB, model.B) + ' (separate time bases)';
      } else {
        els.cursorLabel.textContent = 'Shared time';
        els.cursorValue.textContent = fixedNoNegZero(sample.x * model.xFactor, model.xDigits);
        els.cursorUnit.textContent = model.xUnit;
        els.cursorSub.textContent = 'Same absolute time for A and B';
      }
      setReadoutValue(els.valAOut, sample.aOut);
      setReadoutValue(els.valBOut, sample.bOut);
      setReadoutValue(els.valAIn, sample.aIn);
      setReadoutValue(els.valBIn, sample.bIn);
      wrap.setAttribute('data-cursor-active', 'true');
      wrap.setAttribute('data-cursor-x', String(sample.x));
      wrap.setAttribute('data-cursor-unit', model.mode === 'cycles' ? 'cycles' : model.xUnit);
      wrap.setAttribute('data-cursor-time-a', String(sample.tA));
      wrap.setAttribute('data-cursor-time-b', String(sample.tB));
      wrap.setAttribute('data-cursor-a-out', sample.aOut == null ? '' : String(sample.aOut));
      wrap.setAttribute('data-cursor-b-out', sample.bOut == null ? '' : String(sample.bOut));
      wrap.setAttribute('data-cursor-a-in', sample.aIn == null ? '' : String(sample.aIn));
      wrap.setAttribute('data-cursor-b-in', sample.bIn == null ? '' : String(sample.bIn));
      wrap.setAttribute('aria-valuemin', '0');
      wrap.setAttribute('aria-valuemax', '100');
      wrap.setAttribute('aria-valuenow', String(Math.round(sample.fraction * 10000) / 100));
      wrap.setAttribute('aria-valuetext', computeCursorAriaText(model, sample));
    }

    function announceCursor() {
      if (!currentModel || !currentModel.cursorAvailable) return;
      if (!cursor.active) {
        announce('Inspection cursor off.');
        return;
      }
      var sample = computeCursorSample(currentModel, cursor.fraction);
      if (sample) announce(computeCursorAriaText(currentModel, sample));
    }

    function eventFractionFromClientX(clientX) {
      if (!currentModel || !currentModel.cursorAvailable || !currentGeom) return null;
      var rect = els.plotWrap.getBoundingClientRect();
      if (!(rect.width > 0)) return null;
      var localX = (clientX - rect.left) * (currentGeom.W / rect.width);
      var fracPlot = (localX - currentGeom.left) / currentGeom.plotW;
      fracPlot = clamp(fracPlot, 0, 1);
      var xPlot = currentModel.xMin + fracPlot * currentModel.xSpan;
      var xClamped = clamp(xPlot, currentModel.cursorMin, currentModel.cursorMax);
      return (xClamped - currentModel.cursorMin) / currentModel.cursorSpan;
    }

    function onPlotKeyDown(event) {
      if (!active || destroyed || !currentModel || !currentModel.cursorAvailable) return;
      var key = event.key;
      var frac = cursor.fraction;
      var handled = true;
      if (key === 'ArrowRight' || key === 'ArrowUp') {
        cursor.active = true;
        frac = clamp(frac + (event.shiftKey ? 0.002 : 0.01), 0, 1);
      } else if (key === 'ArrowLeft' || key === 'ArrowDown') {
        cursor.active = true;
        frac = clamp(frac - (event.shiftKey ? 0.002 : 0.01), 0, 1);
      } else if (key === 'PageUp') {
        cursor.active = true;
        frac = clamp(frac + 0.1, 0, 1);
      } else if (key === 'PageDown') {
        cursor.active = true;
        frac = clamp(frac - 0.1, 0, 1);
      } else if (key === 'Home') {
        cursor.active = true;
        frac = 0;
      } else if (key === 'End') {
        cursor.active = true;
        frac = 1;
      } else if (key === 'Enter' || key === ' ') {
        cursor.active = !cursor.active;
      } else if (key === 'Escape') {
        if (!cursor.active) return;
        cursor.active = false;
      } else {
        handled = false;
      }
      if (!handled) return;
      event.preventDefault();
      cursor.fraction = frac;
      updateCursorDom();
      announceCursor();
    }

    function onPlotPointerDown(event) {
      if (!active || destroyed || !currentModel || !currentModel.cursorAvailable) return;
      if (event.pointerType === 'mouse' && event.button !== 0) return;
      if (drag) return;
      var frac = eventFractionFromClientX(event.clientX);
      if (frac == null) return;
      var startPx = null;
      if (cursor.active) {
        var x = currentModel.cursorMin + cursor.fraction * currentModel.cursorSpan;
        startPx = currentGeom.left + ((x - currentModel.xMin) / currentModel.xSpan) * currentGeom.plotW;
      }
      var tapPx = currentGeom.left + ((currentModel.cursorMin + frac * currentModel.cursorSpan - currentModel.xMin) / currentModel.xSpan) * currentGeom.plotW;
      drag = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        startFrac: frac,
        lastFrac: frac,
        startPx: startPx,
        tapPx: tapPx,
        wasActive: cursor.active,
        moved: false,
        pointerType: event.pointerType || ''
      };
      try { els.plotWrap.setPointerCapture(event.pointerId); } catch (error) { /* pointer capture optional */ }
    }

    function onPlotPointerMove(event) {
      if (!drag || event.pointerId !== drag.pointerId || !active || destroyed) return;
      var dx = event.clientX - drag.startX;
      var dy = event.clientY - drag.startY;
      var dist = Math.sqrt(dx * dx + dy * dy);
      if (dist >= 4) drag.moved = true;
      if (drag.moved) {
        var frac = eventFractionFromClientX(event.clientX);
        if (frac == null) return;
        cursor.active = true;
        cursor.fraction = frac;
        drag.lastFrac = frac;
        updateCursorDom();
        if (event.cancelable) event.preventDefault();
      }
    }

    function finishDrag(pointerId, cancelled) {
      if (!drag || (pointerId != null && pointerId !== drag.pointerId)) return;
      var info = drag;
      drag = null;
      try {
        if (els.plotWrap.hasPointerCapture && els.plotWrap.hasPointerCapture(info.pointerId)) {
          els.plotWrap.releasePointerCapture(info.pointerId);
        }
      } catch (error) { /* already released */ }
      if (cancelled) {
        if (!info.moved && info.wasActive) {
          cursor.fraction = info.startFrac;
        }
        updateCursorDom();
        return;
      }
      if (!info.moved) {
        if (info.wasActive && info.startPx != null && Math.abs(info.tapPx - info.startPx) <= 20) {
          cursor.active = false;
        } else {
          cursor.active = true;
          cursor.fraction = info.startFrac;
        }
      } else {
        cursor.active = true;
        cursor.fraction = info.lastFrac;
      }
      updateCursorDom();
      announceCursor();
    }

    function onPlotPointerUp(event) {
      if (!drag || event.pointerId !== drag.pointerId) return;
      finishDrag(event.pointerId, false);
    }

    function onPlotPointerCancel(event) {
      if (!drag || event.pointerId !== drag.pointerId) return;
      finishDrag(event.pointerId, true);
    }

    /* ------------------------ workspace panel ------------------------ */

    function computeSuggestions(resolved) {
      var list = [];
      if (!pinned || !hasSetCircuit) return list;
      var curR = hostState ? hostState.r : NaN;
      var curF = hostState ? hostState.f : NaN;
      if (!isNum(curR) || !isNum(curF) || curR < R_MIN || curR > R_MAX || curF < F_MIN || curF > F_MAX) return list;
      function add(kind, label, targetR, targetF, aria) {
        if (!isNum(targetR) || !isNum(targetF)) return;
        if (targetR < R_MIN || targetR > R_MAX || targetF < F_MIN || targetF > F_MAX) return;
        if (targetR === curR && targetF === curF) return;
        list.push({ kind: kind, label: label, r: targetR, f: targetF, aria: aria });
      }
      if (resolved && resolved.status === 'ready' && resolved.parsed && isNum(resolved.parsed.snapshot.suggested_hz)) {
        var hz = resolved.parsed.snapshot.suggested_hz;
        if (hz >= F_MIN && hz <= F_MAX && hz !== curF) {
          add('suggested-hz', 'Try suggested ' + formatHz(hz), curR, hz,
            'Set frequency to ' + formatHz(hz) + ' at ' + formatOhm(curR) + ', suggested by the current preview; changes frequency only');
        }
      }
      if (curR * 2 <= R_MAX) {
        add('double-r', 'Double R1 \u2192 ' + formatOhm(curR * 2), curR * 2, curF,
          'Set R1 to ' + formatOhm(curR * 2) + ', keep frequency ' + formatHz(curF) + '; changes R1 only');
      }
      if (curR / 2 >= R_MIN) {
        add('halve-r', 'Halve R1 \u2192 ' + formatOhm(curR / 2), curR / 2, curF,
          'Set R1 to ' + formatOhm(curR / 2) + ', keep frequency ' + formatHz(curF) + '; changes R1 only');
      }
      if (curF * 2 <= F_MAX) {
        add('double-f', 'Double frequency \u2192 ' + formatHz(curF * 2), curR, curF * 2,
          'Set frequency to ' + formatHz(curF * 2) + ', keep R1 ' + formatOhm(curR) + '; changes frequency only');
      }
      if (curF / 2 >= F_MIN) {
        add('halve-f', 'Halve frequency \u2192 ' + formatHz(curF / 2), curR, curF / 2,
          'Set frequency to ' + formatHz(curF / 2) + ', keep R1 ' + formatOhm(curR) + '; changes frequency only');
      }
      return list.slice(0, 4);
    }

    function renderSuggestions(resolved) {
      var allowed = !!(pinned && hasSetCircuit);
      els.restoreBtn.hidden = !allowed;
      if (allowed && pinned) {
        els.restoreBtn.disabled = numbersClose(hostState && hostState.r, pinned.r) && numbersClose(hostState && hostState.f, pinned.f);
        els.restoreBtn.setAttribute('aria-label', 'Restore pinned A settings: R1 ' + formatOhm(pinned.r) + ', frequency ' + formatHz(pinned.f));
        els.restoreBtn.title = 'Set the workspace back to A: ' + formatOhm(pinned.r) + ' at ' + formatHz(pinned.f);
      } else {
        els.restoreBtn.disabled = true;
      }
      var list = allowed ? computeSuggestions(resolved) : [];
      var frag = document.createDocumentFragment();
      list.forEach(function (item) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 's2-compare-btn s2-compare-btn--outline s2-compare-suggestion';
        btn.textContent = item.label;
        btn.setAttribute('aria-label', item.aria);
        btn.setAttribute('data-s2-compare-suggestion', item.kind);
        btn.setAttribute('data-target-r', String(item.r));
        btn.setAttribute('data-target-f', String(item.f));
        btn.setAttribute('data-focus-key', 'suggest-' + String(item.r) + '@' + String(item.f));
        btn.addEventListener('click', function () {
          if (!active || destroyed) return;
          callBridgeCircuit(item.r, item.f);
        });
        frag.appendChild(btn);
      });
      els.suggestions.replaceChildren(frag);
      els.suggestions.hidden = !allowed;
      renderWorkspaceMessage(resolved, list.length);
    }

    function renderWorkspaceMessage(resolved, suggestionCount) {
      var text = '';
      var isError = false;
      if (requestNotice) {
        text = requestNotice.text;
        isError = requestNotice.tone === 'error';
      } else if (!pinned) {
        text = 'Pin a trace as A first. Then change R1 or frequency in the real workspace controls, or use a suggestion here, to build B.';
      } else if (!hasSetCircuit) {
        text = 'Workspace bridge controls are unavailable here, so suggestions and Restore A are hidden. Use the workspace controls to change B.';
      } else if (resolved.status === 'invalid') {
        text = 'The workspace settings are out of range. Correct R1 (220\u20134700 \u03a9) and frequency (50\u20135000 Hz), or use Restore A settings.';
      } else if (!suggestionCount) {
        text = 'No one-control suggestion is in range from the current settings. Restore A settings or use the workspace controls.';
      } else {
        text = 'All actions change the real workspace through the bridge. The primary R1 and frequency controls also update B.';
      }
      els.workspaceMsg.textContent = text;
      els.workspaceMsg.classList.toggle('s2-compare-is-error', isError);
    }

    function renderWorkspace() {
      var resolved = currentResolved();
      renderSuggestions(resolved);
    }

    /* --------------------------- summary ----------------------------- */

    function parsedValuesLine(parsed) {
      return 'Vpp ' + formatVpp(parsed.outputVpp) + ' \u00b7 RMS ' + formatVolts3(parsed.rmsV) +
        ' \u00b7 Gain ' + formatDb(parsed.gainDb) + ' \u00b7 Phase ' + formatDeg(parsed.phaseDeg) +
        ' \u00b7 Cutoff ' + formatHz(parsed.cutoffHz);
    }

    function renderSummary(model, resolved) {
      if (pinned) {
        els.summaryA.classList.add('s2-compare-is-pinned');
        els.aState.textContent = 'Pinned at ' + formatOhm(pinned.r) + ' \u00b7 ' + formatHz(pinned.f) +
          ' \u00b7 ' + pinned.parsed.n + ' samples \u00b7 ' + formatCycles(pinned.parsed.cyclesSpan) + ' cycles';
        els.aValues.hidden = false;
        els.aValues.textContent = parsedValuesLine(pinned.parsed);
      } else {
        els.summaryA.classList.remove('s2-compare-is-pinned');
        els.aState.textContent = 'Nothing pinned yet. Pin the current preview to freeze A.';
        els.aValues.hidden = true;
        els.aValues.textContent = '';
      }
      var settings = '';
      if (isNum(resolved.r) && isNum(resolved.f)) {
        settings = formatOhm(resolved.r) + ' \u00b7 ' + formatHz(resolved.f);
      } else {
        settings = 'Settings unavailable';
      }
      if (resolved.status === 'ready' && resolved.parsed) {
        els.bState.textContent = settings + ' \u00b7 preview ready \u00b7 ' + resolved.parsed.n + ' samples \u00b7 ' +
          formatCycles(resolved.parsed.cyclesSpan) + ' cycles';
        els.bValues.hidden = false;
        els.bValues.textContent = parsedValuesLine(resolved.parsed);
      } else if (resolved.status === 'pending') {
        els.bState.textContent = settings + ' \u00b7 waiting for preview\u2026';
        els.bValues.hidden = true;
        els.bValues.textContent = '';
      } else if (resolved.status === 'invalid') {
        els.bState.textContent = settings + ' \u00b7 out of range or invalid';
        els.bValues.hidden = true;
        els.bValues.textContent = '';
      } else {
        els.bState.textContent = settings + ' \u00b7 preview unavailable';
        els.bValues.hidden = true;
        els.bValues.textContent = '';
      }
      els.summaryB.setAttribute('data-status', resolved.status);
    }

    /* ------------------------ deltas & text -------------------------- */

    function renderResults(model, resolved) {
      if (pinned && model.B && model.deltas) {
        var d = model.deltas;
        els.deltaVpp.textContent = signedFixed(d.vpp, 3) + ' Vpp';
        els.deltaGain.textContent = signedFixed(d.gain, 2) + ' dB';
        els.deltaPhase.textContent = signedFixed(d.phase, 2) + '\u00b0';
        els.deltaVppSub.textContent = 'A ' + formatVpp(model.A.outputVpp) + ' \u2192 B ' + formatVpp(model.B.outputVpp);
        els.deltaGainSub.textContent = 'A ' + formatDb(model.A.gainDb) + ' \u2192 B ' + formatDb(model.B.gainDb);
        els.deltaPhaseSub.textContent = 'A ' + formatDeg(model.A.phaseDeg) + ' \u2192 B ' + formatDeg(model.B.phaseDeg);
        els.whatChanged.textContent = model.changeText;
        section.setAttribute('data-delta-vpp', String(d.vpp));
        section.setAttribute('data-delta-gain', String(d.gain));
        section.setAttribute('data-delta-phase', String(d.phase));
        section.setAttribute('data-change-kind', model.changeKind);
      } else {
        els.deltaVpp.textContent = '\u2014';
        els.deltaGain.textContent = '\u2014';
        els.deltaPhase.textContent = '\u2014';
        els.deltaVppSub.textContent = 'Needs pinned A and ready B';
        els.deltaGainSub.textContent = 'Needs pinned A and ready B';
        els.deltaPhaseSub.textContent = 'Needs pinned A and ready B';
        var text;
        if (!pinned) {
          text = 'Pin the current preview as A to begin. Then change R1 or frequency in the real workspace and compare the evidence here.';
        } else if (resolved.status === 'pending') {
          text = 'Waiting for the current preview at ' + (isNum(resolved.r) ? formatOhm(resolved.r) : '\u2014') + ' and ' +
            (isNum(resolved.f) ? formatHz(resolved.f) : '\u2014') + ' before deriving differences from A.';
        } else if (resolved.status === 'invalid') {
          text = 'The current settings are out of range or invalid, so no B difference is derived. Pinned A remains unchanged.';
        } else if (resolved.status === 'error' && resolved.code === 'host-error') {
          text = 'The current preview is unavailable, so B cannot be compared yet. Pinned A remains unchanged and will be used again when the preview reconnects.';
        } else if (resolved.status === 'error') {
          text = 'The current preview data cannot be compared: ' + resolved.message + ' Pinned A remains unchanged.';
        } else {
          text = 'The current preview data is incomplete, so B cannot be compared. Pinned A remains unchanged.';
        }
        els.whatChanged.textContent = text;
        section.removeAttribute('data-delta-vpp');
        section.removeAttribute('data-delta-gain');
        section.removeAttribute('data-delta-phase');
        section.setAttribute('data-change-kind', model.changeKind || 'waiting');
      }
    }

    function formatSpanWithUnit(parsed, unitInfo) {
      return formatTimeInUnit(parsed.t0, unitInfo, false) + '\u2013' + formatTimeInUnit(parsed.t1, unitInfo, false);
    }

    function renderCoverage(model, resolved) {
      var A = model.A;
      var B = model.B;
      var lines = [];
      if (!A) {
        els.coverage.textContent = '';
        els.coverage.hidden = true;
        return;
      }
      els.coverage.hidden = false;
      if (model.mode === 'cycles') {
        if (B) {
          lines.push('Normalized cycles (x = t \u00d7 f): A covers ' + formatCycles(A.t0 * A.f) + '\u2013' +
            formatCycles(A.t1 * A.f) + ' cycles (' + formatCycles(A.span * A.f) + ' cycles) \u00b7 B covers ' +
            formatCycles(B.t0 * B.f) + '\u2013' + formatCycles(B.t1 * B.f) + ' cycles (' +
            formatCycles(B.span * B.f) + ' cycles). Samples: A ' + A.n + ', B ' + B.n +
            '. This is not shared absolute time: each trace keeps its own period and phase; nothing is shifted to align peaks.');
          if (!model.cursorAvailable) {
            lines.push('No shared normalized cycle overlap: the inspection cursor is unavailable and neither trace is extended.');
          } else if (model.cursorSpan < Math.min(A.span * A.f, B.span * B.f) - 1e-9) {
            lines.push('Inspection cursor limited to the shared overlap ' + formatCycles(model.cursorMin) + '\u2013' +
              formatCycles(model.cursorMax) + ' cycles; traces are not cropped, the shorter record simply ends.');
          }
        } else {
          lines.push('Normalized cycles (x = t \u00d7 f): pinned A covers ' + formatCycles(A.t0 * A.f) + '\u2013' +
            formatCycles(A.t1 * A.f) + ' cycles over ' + formatTimeInUnit(A.span, timeUnitFor(A.span), false) +
            ' (' + A.n + ' samples). ' + resolved.message);
        }
      } else {
        var unit = timeUnitFor(model.xMax - model.xMin);
        if (B) {
          lines.push('Real time (' + unit.unit + '): A covers ' + formatSpanWithUnit(A, unit) + ' (' + A.n +
            ' samples, ' + formatCycles(A.span * A.f) + ' cycles) \u00b7 B covers ' + formatSpanWithUnit(B, unit) + ' (' +
            B.n + ' samples, ' + formatCycles(B.span * B.f) + ' cycles). Each trace is drawn only across its own sampled record.');
          if (A.f !== B.f) {
            lines.push('Frequencies differ (A ' + formatHz(A.f) + ', B ' + formatHz(B.f) + '): this axis shows real seconds, not normalized cycles.');
          }
          if (!model.cursorAvailable) {
            lines.push('No shared absolute-time overlap: the inspection cursor is unavailable and neither trace is extended.');
          } else if (model.cursorSpan < model.xSpan - 1e-12) {
            lines.push('Inspection cursor limited to the shared absolute-time overlap ' +
              formatTimeInUnit(model.cursorMin, unit, false) + '\u2013' + formatTimeInUnit(model.cursorMax, unit, false) +
              '; traces are not cropped or extrapolated.');
          }
          if (A.n !== B.n) {
            lines.push('Sample counts differ (A ' + A.n + ', B ' + B.n + '): lengths are kept as supplied, never padded.');
          }
        } else {
          lines.push('Real time (' + unit.unit + '): pinned A covers ' + formatSpanWithUnit(A, unit) + ' (' + A.n +
            ' samples, ' + formatCycles(A.span * A.f) + ' cycles). ' + resolved.message);
        }
      }
      els.coverage.textContent = lines.join(' ');
    }

    function renderModeNote(model) {
      if (model.mode !== 'cycles') {
        els.modeNote.hidden = true;
        els.modeNote.textContent = '';
        return;
      }
      els.modeNote.hidden = false;
      var strong = document.createElement('strong');
      strong.textContent = 'Normalized cycles: ';
      els.modeNote.replaceChildren(strong, document.createTextNode('x = t \u00d7 f using each snapshot\u2019s own frequency. ' +
        'This is not a shared time axis; each trace keeps its original phase and period' +
        (model.frequenciesDiffer ? ' (A ' + formatHz(model.A.f) + ' vs B ' + formatHz(model.B.f) + ').' : '.')));
    }

    /* ------------------------- animation ----------------------------- */

    function cancelAnimation() {
      if (!activeAnim) return;
      var anim = activeAnim;
      activeAnim = null;
      try { anim.cancel(); } catch (error) { /* already cancelled */ }
    }

    function startRevealAnimation() {
      cancelAnimation();
      if (!els.traces || typeof els.traces.animate !== 'function') return;
      if (prefersReducedMotion() || document.hidden) return;
      try {
        var anim = els.traces.animate(
          [{ opacity: 0.25 }, { opacity: 1 }],
          { duration: 200, easing: 'cubic-bezier(.2,.72,.22,1)' }
        );
        activeAnim = anim;
        anim.addEventListener('finish', function () { if (activeAnim === anim) activeAnim = null; });
        anim.addEventListener('cancel', function () { if (activeAnim === anim) activeAnim = null; });
      } catch (error) {
        activeAnim = null;
      }
    }

    /* --------------------------- render ------------------------------ */

    function renderCompare(opts) {
      opts = opts || {};
      if (!active || destroyed) return;
      var focusToken = captureFocus();
      var resolved = currentResolved();
      if (requestNotice && requestNotice.r != null && requestNotice.f != null) {
        if (resolved.status === 'ready' && numbersClose(resolved.r, requestNotice.r) && numbersClose(resolved.f, requestNotice.f)) {
          var doneText = 'Workspace updated to ' + formatOhm(resolved.r) + ' at ' + formatHz(resolved.f) + '.';
          if (requestNotice.tone === 'pending') announce(doneText);
          requestNotice = null;
        } else if (resolved.status === 'error' || resolved.status === 'invalid') {
          requestNotice = null;
        }
      }
      var A = pinned ? pinned.parsed : null;
      var B = resolved.status === 'ready' ? resolved.parsed : null;
      var model = buildModel(A, B, resolved, pinned, options);
      var bId = B ? snapshotId(hostState.snapshot) : 0;
      var pinSerial = pinned ? pinned.serial : 0;
      var signature = [
        pinSerial,
        bId,
        resolved.status,
        resolved.code,
        isNum(resolved.r) ? resolved.r : 'x',
        isNum(resolved.f) ? resolved.f : 'x',
        options.mode,
        options.showInputRef ? '1' : '0',
        options.showA ? '1' : '0',
        options.showB ? '1' : '0',
        requestNotice ? [requestNotice.tone, requestNotice.r, requestNotice.f, requestNotice.text].join('|') : '',
        hostState && isNum(hostState.resetId) ? hostState.resetId : ''
      ].join('\u0001');
      var changed = opts.force || signature !== lastSignature;

      if (!changed) {
        /* Still relayout if the container width changed (e.g. after a hidden tab reveal). */
        var wrapW = els.plotWrap.clientWidth;
        if (wrapW > 0 && currentGeom && Math.abs(currentGeom.W - wrapW) > 0.5) {
          renderCompare({ reason: 'resize', keepSignature: true });
        } else {
          if (focusToken) restoreFocus(focusToken);
        }
        return;
      }
      lastSignature = signature;
      renderCount += 1;
      section.setAttribute('data-render-count', String(renderCount));

      currentModel = model;

      /* Static controls. */
      var ready = resolved.status === 'ready' && !!model.B;
      els.pinBtn.disabled = !ready;
      els.pinBtn.textContent = pinned ? 'Replace pin with current trace' : 'Pin this trace as A';
      els.pinBtn.className = 's2-compare-btn ' + (pinned ? 's2-compare-btn--outline' : 's2-compare-btn--primary');
      if (!ready) els.pinBtn.title = resolved.message || 'Waiting for the current preview before pinning.';
      else els.pinBtn.title = pinned ? 'Replace pinned A with a deep copy of the current preview' : 'Pin a deep copy of the current preview as A';
      els.clearBtn.hidden = !pinned;
      els.exportBtn.disabled = !(pinned && model.B);
      els.exportBtn.title = (pinned && model.B) ? 'Export a high-resolution annotated PNG locally' :
        'Needs pinned A and a ready B preview';
      els.modeBtns.forEach(function (btn) {
        var isPressed = btn.getAttribute('data-s2-compare-mode') === options.mode;
        btn.setAttribute('aria-pressed', isPressed ? 'true' : 'false');
      });
      els.inputRefBtn.setAttribute('aria-pressed', options.showInputRef ? 'true' : 'false');
      els.inputRefBtn.textContent = 'Input reference';
      els.inputRefBtn.title = options.showInputRef ? 'Hide simulated IN reference traces' : 'Show simulated IN reference traces';

      section.setAttribute('data-mode', options.mode);
      section.setAttribute('data-pinned', pinned ? 'true' : 'false');
      section.setAttribute('data-b-status', resolved.status);
      section.setAttribute('data-b-code', resolved.code || '');
      section.setAttribute('data-input-ref', options.showInputRef ? 'true' : 'false');
      section.setAttribute('data-show-a', options.showA ? 'true' : 'false');
      section.setAttribute('data-show-b', options.showB ? 'true' : 'false');
      if (pinned) {
        section.setAttribute('data-a-r', String(pinned.r));
        section.setAttribute('data-a-f', String(pinned.f));
        section.setAttribute('data-a-samples', String(pinned.parsed.n));
      } else {
        ['data-a-r', 'data-a-f', 'data-a-samples'].forEach(function (n) { section.removeAttribute(n); });
      }
      if (isNum(resolved.r)) section.setAttribute('data-b-r', String(resolved.r)); else section.removeAttribute('data-b-r');
      if (isNum(resolved.f)) section.setAttribute('data-b-f', String(resolved.f)); else section.removeAttribute('data-b-f');
      if (model.B) section.setAttribute('data-b-samples', String(model.B.n)); else section.removeAttribute('data-b-samples');
      section.setAttribute('data-overlap', model.cursorAvailable ? 'true' : 'false');
      section.setAttribute('data-x-mode', model.mode);
      section.setAttribute('data-y-max', String(model.yMax));

      renderSummary(model, resolved);
      renderLegend(model);
      drawPlot(model);
      renderSuggestions(resolved);
      renderResults(model, resolved);
      renderCoverage(model, resolved);
      renderModeNote(model);

      /* Restrained transition only for a new pin/B snapshot, never for resize or option toggles. */
      var animateNow = opts.reason !== 'resize' && opts.reason !== 'option' && opts.reason !== 'no-anim';
      var canReveal = model.hasA && model.hasB && model.cursorAvailable;
      var freshData = pinSerial !== lastPinSerial || bId !== lastBId;
      if (animateNow && canReveal && freshData && (lastPinSerial !== 0 || lastBId !== 0 || opts.reason === 'pin')) {
        startRevealAnimation();
      } else if (!canReveal || !animateNow) {
        cancelAnimation();
      }
      lastBId = bId;
      lastPinSerial = pinSerial;

      if (focusToken) restoreFocus(focusToken);
    }

    function onUpdate(state) {
      if (destroyed) return;
      hostState = state && typeof state === 'object' ? state : null;
      var nextActive = !!(hostState && hostState.active === 'compare');
      if (nextActive !== active) {
        active = nextActive;
        applyActive();
      }
      if (!active) return;
      renderCompare({ reason: 'update' });
    }

    function applyActive() {
      section.hidden = !active;
      if (active) {
        section.removeAttribute('inert');
        section.removeAttribute('aria-hidden');
        attachResizeObserver();
        renderCompare({ reason: 'show', force: true });
      } else {
        lastFocused = null;
        cancelAnimation();
        if (drag) finishDrag(drag.pointerId, true);
        detachResizeObserver();
        section.setAttribute('inert', '');
      }
    }

    function attachResizeObserver() {
      if (roObserved || destroyed) return;
      if (typeof window.ResizeObserver !== 'function') return;
      try {
        if (!resizeObserver) {
          resizeObserver = new window.ResizeObserver(function () {
            if (destroyed || !active) return;
            var wrapW = els.plotWrap.clientWidth;
            if (wrapW > 0 && (!currentGeom || Math.abs(currentGeom.W - wrapW) > 0.5)) {
              renderCompare({ reason: 'resize', force: true });
            }
          });
        }
        resizeObserver.observe(els.plotWrap);
        resizeObserver.observe(els.scope);
        roObserved = true;
      } catch (error) {
        roObserved = false;
      }
    }

    function detachResizeObserver() {
      if (!roObserved || !resizeObserver) return;
      try {
        resizeObserver.disconnect();
      } catch (error) { /* ignore */ }
      roObserved = false;
    }

    /* --------------------------- export PNG -------------------------- */

    function buildExportDocument() {
      if (!pinned || !currentModel || !currentModel.B) return null;
      var resolved = currentResolved();
      if (resolved.status !== 'ready' || !resolved.parsed) return null;
      var model = buildModel(pinned.parsed, resolved.parsed, resolved, pinned, options);
      if (!model.hasA || !model.hasB) return null;

      var W = EXPORT_LOGICAL_WIDTH;
      var margin = 40;
      var innerW = W - margin * 2;
      var SANS = '"Segoe UI Variable Display", "Segoe UI", system-ui, sans-serif';
      var MONO = 'Consolas, "Cascadia Mono", ui-monospace, monospace';
      var exp = document.createElement('canvas');
      var mctx = exp.getContext ? exp.getContext('2d') : null;
      if (!mctx) return null;
      function mw(font, text) {
        mctx.font = font;
        var w = mctx.measureText(String(text)).width;
        return Number.isFinite(w) ? w : String(text).length * 7.2;
      }
      function wrap(font, text, maxWidth) {
        var words = String(text || '').split(/\s+/).filter(Boolean);
        var lines = [];
        var line = '';
        for (var i = 0; i < words.length; i += 1) {
          var cand = line ? line + ' ' + words[i] : words[i];
          if (line && mw(font, cand) > maxWidth) { lines.push(line); line = words[i]; }
          else line = cand;
        }
        if (line) lines.push(line);
        return lines.length ? lines : [''];
      }
      var fKicker = '600 12px ' + SANS;
      var fTitle = '600 27px ' + SANS;
      var fSub = '14px ' + SANS;
      var fSmall = '13px ' + SANS;
      var fLabel = '600 12px ' + SANS;
      var fBody = '14.5px ' + SANS;
      var fValue = '600 17px ' + SANS;
      var fLegend = '600 13px ' + SANS;
      var fLegendStatic = '500 13px ' + SANS;
      var fTick = '12px ' + MONO;
      var fAxis = '600 12px ' + SANS;
      var fCardTitle = '600 15px ' + SANS;
      var fMono = '13px ' + MONO;
      var fFooter = '12px ' + SANS;

      var layout = { W: W, margin: margin, innerW: innerW };

      /* Header lines. */
      var y = 42;
      layout.kickerY = y;
      y += 34;
      layout.titleY = y;
      var titleText = 'RC low-pass A/B overlay';
      y += 26;
      var modeLine = model.mode === 'cycles' ?
        'Normalized cycles (x = t \u00d7 f) \u2014 each trace keeps its own period and phase; this is not a shared real-time axis.' :
        'Real time \u2014 shared absolute seconds; each trace is drawn only across its own sampled record.';
      layout.modeLines = wrap(fSub, modeLine, innerW);
      layout.modeY = y;
      y += layout.modeLines.length * 20 + 6;
      layout.lineA = 'A (pinned)  ' + formatOhm(model.A.r) + ' \u00b7 ' + formatHz(model.A.f) + ' \u00b7 ' +
        formatCycles(model.A.cyclesSpan) + ' cycles \u00b7 ' + formatTimeInUnit(model.A.span, timeUnitFor(model.A.span), false) +
        ' \u00b7 ' + model.A.n + ' samples \u00b7 drive ' + formatVpp(model.A.inputVpp);
      layout.lineB = 'B (current) ' + formatOhm(model.B.r) + ' \u00b7 ' + formatHz(model.B.f) + ' \u00b7 ' +
        formatCycles(model.B.cyclesSpan) + ' cycles \u00b7 ' + formatTimeInUnit(model.B.span, timeUnitFor(model.B.span), false) +
        ' \u00b7 ' + model.B.n + ' samples \u00b7 drive ' + formatVpp(model.B.inputVpp);
      layout.linesY = y;
      y += 44;

      /* Dark plot card layout. */
      var cardX = margin;
      var cardW = innerW;
      var cardPad = 22;
      var cardTop = y;
      var legendItems = [];
      if (model.showA) legendItems.push({ key: 'a-out', label: 'A OUT \u00b7 ' + formatOhm(model.A.r) + ' \u00b7 ' + formatHz(model.A.f), font: fLegend, color: COLORS.aOut, dash: [] });
      if (model.showB) legendItems.push({ key: 'b-out', label: 'B OUT \u00b7 ' + formatOhm(model.B.r) + ' \u00b7 ' + formatHz(model.B.f), font: fLegend, color: COLORS.bOut, dash: [7, 4] });
      if (model.showInputRef && model.showA) legendItems.push({ key: 'a-in', label: 'A IN ref \u00b7 ' + formatOhm(model.A.r) + ' \u00b7 ' + formatHz(model.A.f), font: fLegendStatic, color: COLORS.aIn, dash: [2, 3.5], thin: true });
      if (model.showInputRef && model.showB) legendItems.push({ key: 'b-in', label: 'B IN ref \u00b7 ' + formatOhm(model.B.r) + ' \u00b7 ' + formatHz(model.B.f), font: fLegendStatic, color: COLORS.bIn, dash: [7, 3, 2, 3], thin: true });
      var cardInnerW = cardW - cardPad * 2;
      var legendGapX = 18;
      var legendGapY = 8;
      var legendX = cardX + cardPad;
      var legendY = cardTop + 18;
      var lx = 0;
      var ly = 0;
      var rowH = 20;
      legendItems.forEach(function (item) {
        item.swatchW = 28;
        item.textW = mw(item.font, item.label);
        item.w = item.swatchW + 8 + item.textW;
        if (lx > 0 && lx + item.w > cardInnerW) { lx = 0; ly += rowH + legendGapY; }
        item.x = legendX + lx;
        item.y = legendY + ly;
        lx += item.w + legendGapX;
      });
      var legendRows = Math.max(1, Math.floor(ly / (rowH + legendGapY)) + 1);
      var legendH = ly + rowH;
      var plotBlockTop = legendY + legendH + 28;

      /* Plot geometry inside the dark card. */
      var yStep = niceStep(model.yMax / 2.4);
      var yDec = Math.min(4, decimalsOf(yStep));
      var kMax = Math.floor(model.yMax / yStep + 1e-7);
      var yTicks = [];
      for (var k = -kMax; k <= kMax; k += 1) yTicks.push(k * yStep);
      var maxYW = 0;
      yTicks.forEach(function (v) { maxYW = Math.max(maxYW, mw(fTick, fixedNoNegZero(v, yDec))); });
      var leftMargin = Math.ceil(Math.max(44, maxYW + 12));
      var rightMargin = 14;
      var plotLeft = cardX + cardPad + leftMargin;
      var plotRight = cardX + cardW - cardPad - rightMargin;
      var plotW = plotRight - plotLeft;
      var plotH = 300;
      var plotTop = plotBlockTop + 18;
      var plotBottom = plotTop + plotH;
      layout.card = { x: cardX, y: cardTop, w: cardW, h: 0 };
      layout.legendItems = legendItems;
      layout.legendRows = legendRows;
      layout.plot = {
        left: plotLeft, right: plotRight, top: plotTop, bottom: plotBottom,
        w: plotW, h: plotH, yTicks: yTicks, yDec: yDec, yStep: yStep
      };

      /* Cursor readout inside the card, wrapped with measured text widths. */
      layout.cursor = (model.cursorAvailable && cursor.active) ? computeCursorSample(model, cursor.fraction) : null;
      var cursorText;
      if (layout.cursor) {
        var cs0 = layout.cursor;
        if (model.mode === 'cycles') {
          cursorText = 'Cursor ' + formatCycles(cs0.x) + ' cycles (normalized; A t = ' + formatTraceTime(cs0.tA, model.A) +
            ', B t = ' + formatTraceTime(cs0.tB, model.B) + ') \u00b7 A OUT ' +
            (cs0.aOut == null ? '\u2014' : formatVolts4(cs0.aOut) + ' V') + ' \u00b7 B OUT ' +
            (cs0.bOut == null ? '\u2014' : formatVolts4(cs0.bOut) + ' V');
        } else {
          cursorText = 'Cursor ' + formatTimeInUnit(cs0.x, { unit: model.xUnit, factor: model.xFactor, digits: model.xDigits }, false) +
            ' (shared absolute time) \u00b7 A OUT ' + (cs0.aOut == null ? '\u2014' : formatVolts4(cs0.aOut) + ' V') +
            ' \u00b7 B OUT ' + (cs0.bOut == null ? '\u2014' : formatVolts4(cs0.bOut) + ' V');
        }
        if (model.showInputRef) {
          cursorText += ' \u00b7 A IN ' + (cs0.aIn == null ? '\u2014' : formatVolts4(cs0.aIn) + ' V') +
            ' \u00b7 B IN ' + (cs0.bIn == null ? '\u2014' : formatVolts4(cs0.bIn) + ' V');
        }
      } else {
        cursorText = 'Cursor off \u00b7 common voltage bounds \u00b1' + fixedNoNegZero(model.yMax, 2) + ' V \u00b7 ' +
          (model.cursorAvailable ? 'shared inspection range available' : 'no shared inspection range');
      }
      layout.cursorLines = wrap(fSmall, cursorText, cardInnerW);
      /* Keep the annotation baseline clearly below the x tick labels (which sit at plotBottom + 20). */
      layout.cursorY = plotBottom + 46;
      var cardH = layout.cursorY + (layout.cursorLines.length - 1) * 17 + 18 - cardTop;
      layout.card.h = cardH;

      /* x ticks for the export canvas. */
      var xSpan = model.xSpan;
      var targetTicks = Math.max(4, Math.min(9, Math.floor(plotW / 80)));
      var stepX = niceStep(xSpan / targetTicks);
      var eps = xSpan * 1e-9;
      var firstX = Math.ceil((model.xMin - eps) / stepX) * stepX;
      var factor = model.xFactor;
      var xDec = model.mode === 'cycles' ? Math.min(4, decimalsOf(stepX)) : Math.min(4, decimalsOf(stepX * factor));
      var xTicks = [];
      for (var ti = 0; ti < 44; ti += 1) {
        var vx = firstX + ti * stepX;
        if (vx > model.xMax + eps) break;
        if (vx < model.xMin - eps) continue;
        var tx = fixedNoNegZero(vx * factor, xDec);
        var px = plotLeft + ((vx - model.xMin) / xSpan) * plotW;
        var half = mw(fTick, tx) / 2 + 2;
        if (px - half < cardX + 4 || px + half > cardX + cardW - 4) continue;
        var prev = xTicks.length ? xTicks[xTicks.length - 1] : null;
        if (prev && px - half < prev.right + 10) continue;
        xTicks.push({ value: vx, x: px, text: tx, right: px + half });
      }
      layout.plot.xTicks = xTicks;
      layout.plot.xTitle = model.mode === 'cycles' ? 'Normalized cycles (t \u00d7 f)' : ('Time (' + model.xUnit + ')');
      layout.plot.yTitle = 'Voltage (V)';

      y = cardTop + cardH + 26;
      /* A and B value columns. */
      var colGap = 28;
      var colW = (innerW - colGap) / 2;
      layout.cols = { y: y, w: colW, gap: colGap };
      layout.colA = {
        label: 'Pinned A',
        settings: formatOhm(model.A.r) + ' \u00b7 ' + formatHz(model.A.f) + ' \u00b7 C1 ' + formatFarad(model.A.capacitance),
        lines: [
          'Vpp ' + formatVpp(model.A.outputVpp) + ' \u00b7 RMS ' + formatVolts3(model.A.rmsV),
          'Gain ' + formatDb(model.A.gainDb) + ' \u00b7 Phase ' + formatDeg(model.A.phaseDeg),
          'Cutoff ' + formatHz(model.A.cutoffHz) + ' \u00b7 ' + model.A.n + ' samples \u00b7 ' + formatCycles(model.A.cyclesSpan) + ' cycles'
        ]
      };
      layout.colB = {
        label: 'Current B',
        settings: formatOhm(model.B.r) + ' \u00b7 ' + formatHz(model.B.f) + ' \u00b7 C1 ' + formatFarad(model.B.capacitance),
        lines: [
          'Vpp ' + formatVpp(model.B.outputVpp) + ' \u00b7 RMS ' + formatVolts3(model.B.rmsV),
          'Gain ' + formatDb(model.B.gainDb) + ' \u00b7 Phase ' + formatDeg(model.B.phaseDeg),
          'Cutoff ' + formatHz(model.B.cutoffHz) + ' \u00b7 ' + model.B.n + ' samples \u00b7 ' + formatCycles(model.B.cyclesSpan) + ' cycles'
        ]
      };
      y += 22 + 24 + 3 * 22 + 18;
      layout.deltas = { y: y, h: 78 };
      var d = model.deltas;
      layout.deltaCells = [
        { label: '\u0394 Vpp', value: d ? signedFixed(d.vpp, 3) + ' Vpp' : '\u2014',
          sub: model.A.metricsOk && model.B.metricsOk ? formatVpp(model.A.outputVpp) + ' \u2192 ' + formatVpp(model.B.outputVpp) : '' },
        { label: '\u0394 Gain', value: d ? signedFixed(d.gain, 2) + ' dB' : '\u2014',
          sub: model.A.metricsOk && model.B.metricsOk ? formatDb(model.A.gainDb) + ' \u2192 ' + formatDb(model.B.gainDb) : '' },
        { label: '\u0394 Phase', value: d ? signedFixed(d.phase, 2) + '\u00b0' : '\u2014',
          sub: model.A.metricsOk && model.B.metricsOk ? formatDeg(model.A.phaseDeg) + ' \u2192 ' + formatDeg(model.B.phaseDeg) : '' }
      ];
      y += 78 + 26;
      layout.what = { y: y, heading: 'What changed', lines: wrap(fBody, model.changeText || 'Waiting for the current preview.', innerW) };
      y += 22 + layout.what.lines.length * 21 + 16;
      layout.footer = {
        y: y,
        lines: wrap(fFooter,
          'Simulated RC low-pass waveforms from ScopeSense preview snapshots. Exported locally in the browser. Compare does not check, save or grade measurements.',
          innerW)
      };
      y += layout.footer.lines.length * 17 + 24;
      layout.height = Math.ceil(y);
      layout.model = model;
      layout.fonts = { SANS: SANS, MONO: MONO, fKicker: fKicker, fTitle: fTitle, fSub: fSub, fSmall: fSmall, fLabel: fLabel,
        fBody: fBody, fValue: fValue, fLegend: fLegend, fLegendStatic: fLegendStatic, fTick: fTick, fAxis: fAxis,
        fCardTitle: fCardTitle, fMono: fMono, fFooter: fFooter };
      layout.measure = mw;
      return layout;
    }

    function paintExport(layout) {
      var model = layout.model;
      var W = layout.W;
      var H = layout.height;
      var canvas = document.createElement('canvas');
      canvas.width = W * EXPORT_SCALE;
      canvas.height = H * EXPORT_SCALE;
      var ctx = canvas.getContext('2d');
      if (!ctx) return null;
      ctx.scale(EXPORT_SCALE, EXPORT_SCALE);
      var f = layout.fonts;
      ctx.fillStyle = COLORS.paper;
      ctx.fillRect(0, 0, W, H);
      ctx.textBaseline = 'alphabetic';
      ctx.textAlign = 'left';

      /* Kicker + mark. */
      ctx.fillStyle = '#e9541e';
      ctx.beginPath();
      ctx.moveTo(layout.margin, layout.kickerY - 10);
      ctx.lineTo(layout.margin + 5, layout.kickerY - 10);
      ctx.lineTo(layout.margin + 2, layout.kickerY + 2);
      ctx.lineTo(layout.margin - 3, layout.kickerY + 2);
      ctx.closePath();
      ctx.fill();
      ctx.fillStyle = COLORS.muted;
      ctx.font = f.fKicker;
      ctx.fillText('ScopeSense \u00b7 Compare', layout.margin + 12, layout.kickerY);

      /* Title and badge. */
      ctx.fillStyle = COLORS.ink;
      ctx.font = f.fTitle;
      ctx.fillText('RC low-pass A/B overlay', layout.margin, layout.titleY);
      var badgeText = 'Simulated data';
      ctx.font = f.fSmall;
      var bw = layout.measure(f.fSmall, badgeText) + 24;
      var bx = W - layout.margin - bw;
      var by = layout.titleY - 22;
      ctx.strokeStyle = '#c9cbca';
      ctx.lineWidth = 1;
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(bx + 0.5, by + 0.5, bw - 1, 30, 6);
      else ctx.rect(bx + 0.5, by + 0.5, bw - 1, 30);
      ctx.stroke();
      ctx.fillStyle = COLORS.ink;
      ctx.fillText(badgeText, bx + 12, by + 20);

      /* Mode + coverage lines. */
      ctx.font = f.fSub;
      ctx.fillStyle = COLORS.ink;
      layout.modeLines.forEach(function (line, idx) {
        ctx.fillText(line, layout.margin, layout.modeY + idx * 20);
      });
      ctx.font = f.fSmall;
      ctx.fillStyle = COLORS.muted;
      ctx.fillText(layout.lineA, layout.margin, layout.linesY);
      ctx.fillText(layout.lineB, layout.margin, layout.linesY + 20);

      /* Dark plot card. */
      var card = layout.card;
      ctx.fillStyle = COLORS.dark;
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(card.x, card.y, card.w, card.h, 12);
      else ctx.rect(card.x, card.y, card.w, card.h);
      ctx.fill();

      /* Legend inside card. */
      layout.legendItems.forEach(function (item) {
        var y = item.y + 12;
        ctx.strokeStyle = item.color;
        ctx.lineWidth = item.thin ? 1.7 : 2.6;
        ctx.lineCap = item.dash.length ? 'butt' : 'round';
        ctx.setLineDash(item.dash);
        ctx.beginPath();
        ctx.moveTo(item.x, y);
        ctx.lineTo(item.x + item.swatchW, y);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = '#f1f2f4';
        ctx.font = item.font;
        ctx.fillText(item.label, item.x + item.swatchW + 8, y + 4.5);
      });

      /* Plot geometry. */
      var p = layout.plot;
      ctx.fillStyle = COLORS.darkTick;
      ctx.font = f.fTick;
      ctx.textAlign = 'right';
      p.yTicks.forEach(function (v) {
        var ty = p.top + ((model.yMax - v) / (2 * model.yMax)) * p.h;
        if (Math.abs(v) > 1e-12) {
          ctx.strokeStyle = COLORS.darkGrid;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(p.left, Math.round(ty) + 0.5);
          ctx.lineTo(p.right, Math.round(ty) + 0.5);
          ctx.stroke();
        }
        ctx.fillStyle = Math.abs(v) < 1e-12 ? '#dfe3e8' : COLORS.darkTick;
        ctx.fillText(fixedNoNegZero(v, p.yDec), p.left - 8, ty + 4);
      });
      ctx.textAlign = 'center';
      p.xTicks.forEach(function (t) {
        ctx.strokeStyle = COLORS.darkGrid;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(Math.round(t.x) + 0.5, p.top);
        ctx.lineTo(Math.round(t.x) + 0.5, p.bottom);
        ctx.stroke();
        ctx.fillStyle = COLORS.darkTick;
        ctx.fillText(t.text, t.x, p.bottom + 20);
      });
      /* Zero and axis lines. */
      ctx.strokeStyle = COLORS.darkZero;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(p.left, Math.round(p.top + p.h / 2) + 0.5);
      ctx.lineTo(p.right, Math.round(p.top + p.h / 2) + 0.5);
      ctx.stroke();
      ctx.strokeStyle = COLORS.darkAxis;
      ctx.beginPath();
      ctx.moveTo(p.left + 0.5, p.top);
      ctx.lineTo(p.left + 0.5, p.bottom);
      ctx.stroke();
      /* Axis captions. */
      ctx.font = f.fAxis;
      ctx.fillStyle = COLORS.darkTitle;
      ctx.textAlign = 'left';
      ctx.fillText(p.yTitle, p.left, p.top - 12);
      ctx.textAlign = 'right';
      ctx.fillText(p.xTitle, p.right, p.top - 12);
      ctx.textAlign = 'left';

      /* Traces from actual arrays. */
      function paintTrace(parsed, field, color, dash, width, lineCap) {
        var values = field === 'in' ? parsed.vin : parsed.vout;
        ctx.strokeStyle = color;
        ctx.lineWidth = width;
        ctx.lineJoin = 'round';
        ctx.lineCap = lineCap;
        ctx.setLineDash(dash);
        ctx.beginPath();
        for (var i = 0; i < parsed.n; i += 1) {
          var xv = model.mode === 'cycles' ? parsed.t[i] * parsed.f : parsed.t[i];
          var px = p.left + ((xv - model.xMin) / model.xSpan) * p.w;
          var py = p.top + ((model.yMax - values[i]) / (2 * model.yMax)) * p.h;
          if (i === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.stroke();
        ctx.setLineDash([]);
      }
      if (model.showInputRef && model.showA) paintTrace(model.A, 'in', COLORS.aIn, [2, 3.5], 1.6, 'round');
      if (model.showInputRef && model.showB) paintTrace(model.B, 'in', COLORS.bIn, [7, 3, 2, 3], 1.6, 'round');
      if (model.showA) paintTrace(model.A, 'out', COLORS.aOut, [], 2.6, 'round');
      if (model.showB) paintTrace(model.B, 'out', COLORS.bOut, [8, 4.5], 2.4, 'butt');

      /* Cursor and card footer annotation. */
      ctx.font = f.fSmall;
      if (layout.cursor) {
        var cs = layout.cursor;
        var cx = p.left + ((cs.x - model.xMin) / model.xSpan) * p.w;
        ctx.strokeStyle = 'rgba(241,242,244,0.65)';
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 2]);
        ctx.beginPath();
        ctx.moveTo(cx, p.top);
        ctx.lineTo(cx, p.bottom);
        ctx.stroke();
        ctx.setLineDash([]);
        function marker(val, color, isSquare) {
          if (val == null) return;
          var cy = p.top + ((model.yMax - val) / (2 * model.yMax)) * p.h;
          ctx.fillStyle = color;
          ctx.strokeStyle = COLORS.dark;
          ctx.lineWidth = 1.5;
          if (isSquare) {
            ctx.fillRect(cx - 4.2, cy - 4.2, 8.4, 8.4);
            ctx.strokeRect(cx - 4.2, cy - 4.2, 8.4, 8.4);
          } else {
            ctx.beginPath();
            ctx.arc(cx, cy, 4.2, 0, Math.PI * 2);
            ctx.fill();
            ctx.stroke();
          }
        }
        if (model.showInputRef && model.showA) marker(cs.aIn, COLORS.aIn, false);
        if (model.showInputRef && model.showB) marker(cs.bIn, COLORS.bIn, false);
        if (model.showA) marker(cs.aOut, COLORS.aOut, false);
        if (model.showB) marker(cs.bOut, COLORS.bOut, true);
        ctx.fillStyle = '#c7ccd3';
      } else {
        ctx.fillStyle = '#aab0b9';
      }
      layout.cursorLines.forEach(function (line, idx) {
        ctx.fillText(line, card.x + 22, layout.cursorY + idx * 17);
      });

      /* A / B columns. */
      var cols = layout.cols;
      function paintColumn(col, x) {
        ctx.textAlign = 'left';
        ctx.fillStyle = COLORS.muted;
        ctx.font = f.fLabel;
        ctx.fillText(col.label.toUpperCase(), x, cols.y);
        ctx.fillStyle = COLORS.ink;
        ctx.font = f.fValue;
        ctx.fillText(col.settings, x, cols.y + 24);
        ctx.font = f.fSmall;
        ctx.fillStyle = COLORS.muted;
        col.lines.forEach(function (line, idx) {
          ctx.fillText(line, x, cols.y + 24 + 24 + idx * 22);
        });
      }
      ctx.strokeStyle = COLORS.line;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(layout.margin, cols.y - 12);
      ctx.lineTo(layout.margin + layout.innerW, cols.y - 12);
      ctx.stroke();
      paintColumn(layout.colA, layout.margin);
      paintColumn(layout.colB, layout.margin + cols.w + cols.gap);
      ctx.beginPath();
      ctx.moveTo(layout.margin + cols.w + cols.gap / 2 + 0.5, cols.y - 4);
      ctx.lineTo(layout.margin + cols.w + cols.gap / 2 + 0.5, cols.y + 102);
      ctx.stroke();

      /* Deltas strip. */
      var dp = layout.deltas;
      ctx.strokeStyle = COLORS.line;
      ctx.beginPath();
      ctx.moveTo(layout.margin, dp.y - 8);
      ctx.lineTo(layout.margin + layout.innerW, dp.y - 8);
      ctx.moveTo(layout.margin, dp.y + dp.h - 4);
      ctx.lineTo(layout.margin + layout.innerW, dp.y + dp.h - 4);
      ctx.stroke();
      var cellW = layout.innerW / 3;
      layout.deltaCells.forEach(function (cell, idx) {
        var x = layout.margin + idx * cellW;
        if (idx > 0) {
          ctx.strokeStyle = COLORS.line;
          ctx.beginPath();
          ctx.moveTo(Math.round(x) + 0.5, dp.y);
          ctx.lineTo(Math.round(x) + 0.5, dp.y + dp.h - 12);
          ctx.stroke();
        }
        var px = x + (idx > 0 ? 16 : 0);
        ctx.fillStyle = COLORS.muted;
        ctx.font = f.fLabel;
        ctx.textAlign = 'left';
        ctx.fillText(cell.label, px, dp.y + 16);
        ctx.fillStyle = COLORS.ink;
        ctx.font = f.fValue;
        ctx.fillText(cell.value, px, dp.y + 42);
        if (cell.sub) {
          ctx.fillStyle = COLORS.muted;
          ctx.font = f.fSmall;
          ctx.fillText(cell.sub, px, dp.y + 62);
        }
      });

      /* What changed. */
      var wh = layout.what;
      ctx.fillStyle = COLORS.muted;
      ctx.font = f.fLabel;
      ctx.textAlign = 'left';
      ctx.fillText(wh.heading.toUpperCase(), layout.margin, wh.y);
      ctx.fillStyle = COLORS.ink;
      ctx.font = f.fBody;
      wh.lines.forEach(function (line, idx) {
        ctx.fillText(line, layout.margin, wh.y + 22 + idx * 21);
      });

      /* Footer. */
      ctx.fillStyle = COLORS.muted;
      ctx.font = f.fFooter;
      layout.footer.lines.forEach(function (line, idx) {
        ctx.fillText(line, layout.margin, layout.footer.y + idx * 17);
      });
      return canvas;
    }

    function exportFilename(model) {
      function clean(v) { return String(Math.round(v * 100) / 100).replace(/\./g, 'p'); }
      return 'scopesense-compare-a-' + clean(model.A.r) + 'ohm-' + clean(model.A.f) + 'hz-b-' +
        clean(model.B.r) + 'ohm-' + clean(model.B.f) + 'hz.png';
    }

    function exportPng() {
      if (!active || destroyed || !pinned) return;
      var layout = buildExportDocument();
      if (!layout) {
        announce('PNG export needs pinned A and a ready B preview.');
        return;
      }
      var canvas = paintExport(layout);
      if (!canvas) {
        announce('PNG export is unavailable in this browser.');
        return;
      }
      var filename = exportFilename(layout.model);
      function deliver(url, revoke) {
        if (destroyed) return;
        var a = document.createElement('a');
        a.href = url;
        a.download = filename;
        a.className = 's2-compare-export-link';
        a.style.display = 'none';
        a.setAttribute('data-s2-compare-export-link', 'true');
        section.appendChild(a);
        a.click();
        if (a.parentNode) a.parentNode.removeChild(a);
        if (revoke) {
          if (revokeTimer !== null) {
            window.clearTimeout(revokeTimer);
            revokeTimer = null;
          }
          revokeTimer = window.setTimeout(function () {
            revokeTimer = null;
            try { URL.revokeObjectURL(url); } catch (error) { /* already revoked */ }
          }, 1000);
        }
        exportCount += 1;
        section.setAttribute('data-export-count', String(exportCount));
        section.setAttribute('data-export-width', String(canvas.width));
        section.setAttribute('data-export-height', String(canvas.height));
        announce('Annotated PNG export prepared locally: ' + filename);
      }
      try {
        if (typeof canvas.toBlob === 'function' && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
          canvas.toBlob(function (blob) {
            if (destroyed) return;
            if (!blob) {
              try {
                deliver(canvas.toDataURL('image/png'), false);
              } catch (error) {
                announce('PNG export could not be prepared.');
              }
              return;
            }
            var url = URL.createObjectURL(blob);
            deliver(url, true);
          }, 'image/png');
        } else {
          deliver(canvas.toDataURL('image/png'), false);
        }
      } catch (error) {
        announce('PNG export could not be prepared.');
      }
    }

    /* -------------------------- listeners ---------------------------- */

    els.pinBtn.addEventListener('click', function () {
      if (!active || destroyed) return;
      pinCurrent();
    });
    els.clearBtn.addEventListener('click', function () {
      if (!active || destroyed) return;
      clearPin();
    });
    els.exportBtn.addEventListener('click', function () {
      if (!active || destroyed) return;
      exportPng();
    });
    els.restoreBtn.addEventListener('click', function () {
      if (!active || destroyed) return;
      restoreA();
    });
    els.inputRefBtn.addEventListener('click', function () {
      if (!active || destroyed) return;
      toggleInputRef();
    });
    els.modeBtns.forEach(function (btn) {
      btn.addEventListener('click', function () {
        if (!active || destroyed) return;
        setMode(btn.getAttribute('data-s2-compare-mode'));
      });
    });
    els.plotWrap.addEventListener('keydown', onPlotKeyDown);
    els.plotWrap.addEventListener('pointerdown', onPlotPointerDown);
    els.plotWrap.addEventListener('pointermove', onPlotPointerMove);
    els.plotWrap.addEventListener('pointerup', onPlotPointerUp);
    els.plotWrap.addEventListener('pointercancel', onPlotPointerCancel);
    els.plotWrap.addEventListener('lostpointercapture', function (event) {
      if (drag && event.pointerId === drag.pointerId) finishDrag(event.pointerId, true);
    });
    els.plotWrap.addEventListener('dragstart', function (event) { event.preventDefault(); });

    function destroy() {
      if (destroyed) return;
      destroyed = true;
      active = false;
      lastFocused = null;
      if (revokeTimer !== null) {
        window.clearTimeout(revokeTimer);
        revokeTimer = null;
      }
      cancelAnimation();
      if (drag) {
        drag = null;
      }
      detachResizeObserver();
      resizeObserver = null;
      if (activeAnim) {
        try { activeAnim.cancel(); } catch (error) { /* ignore */ }
        activeAnim = null;
      }
      if (section.parentNode) section.parentNode.removeChild(section);
      pinned = null;
      currentModel = null;
      currentGeom = null;
      hostState = null;
      parseCache = { snapshot: null, r: null, f: null, parsed: null };
      if (els && els.live) els.live.textContent = '';
    }

    /* Mount synchronously into the attached root; stay hidden until active === "compare". */
    root.replaceChildren(section);
    return { update: onUpdate, destroy: destroy };
  }

  window.ScopeCompare = { mount: mount };
})();

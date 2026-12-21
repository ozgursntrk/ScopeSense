/*
 * ScopeSense · RC instruments
 * One reusable low-pass schematic + synchronized oscilloscope.
 *
 *   const instrument = window.ScopeInstruments.mount(host, {
 *     snapshot, probe: "out", onProbe: node => { ... }
 *   });
 *   instrument.update({ snapshot, probe }); // full replacement
 *   instrument.destroy();
 *
 * The component only reads the supplied snapshot. It never synthesizes a
 * waveform, normalizes a trace or smooths sample values between indices.
 */
(function () {
  'use strict';

  if (typeof window === 'undefined' || typeof document === 'undefined') return;

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const REVEAL_MS = 520;      // one-time clipped sweep (design range 400-550 ms)
  const PLAY_MS = 1800;       // duration of a user-initiated one-cycle replay
  const MIN_SAMPLES = 128;    // server contract; smaller records are flagged
  const STACK_BELOW = 1040;   // container width, never viewport width
  const COMPACT_BELOW = 460;
  const PLOT_LEFT = 42;
  const PLOT_RIGHT = 10;
  const PLOT_TOP = 20;
  const PLOT_BOTTOM = 26;

  let instanceSeq = 0;

  /* ------------------------------------------------------------------ */
  /* Formatting helpers                                                  */
  /* ------------------------------------------------------------------ */

  const isNum = value => typeof value === 'number' && Number.isFinite(value);

  function trimZeros(text) {
    return text.indexOf('.') >= 0 ? text.replace(/\.?0+$/, '') : text;
  }

  function round2(value) {
    return Math.round(value * 100) / 100;
  }

  function formatOhm(value) {
    if (!isNum(value) || value < 0) return '—';
    if (value >= 1e6) return trimZeros((value / 1e6).toFixed(2)) + ' MΩ';
    if (value >= 1000) return trimZeros((value / 1000).toFixed(2)) + ' kΩ';
    return trimZeros(value.toFixed(Number.isInteger(value) ? 0 : 1)) + ' Ω';
  }

  function formatFarad(value) {
    if (!isNum(value) || value <= 0) return '—';
    if (value >= 1e-3) return trimZeros((value * 1e3).toFixed(2)) + ' mF';
    if (value >= 1e-6) return trimZeros((value * 1e6).toFixed(2)) + ' µF';
    if (value >= 1e-9) return trimZeros((value * 1e9).toFixed(2)) + ' nF';
    if (value >= 1e-12) return trimZeros((value * 1e12).toFixed(2)) + ' pF';
    return '—';
  }

  function formatHz(value) {
    if (!isNum(value) || value <= 0) return '—';
    if (value >= 1e6) return trimZeros((value / 1e6).toFixed(2)) + ' MHz';
    if (value >= 1000) return trimZeros((value / 1000).toFixed(2)) + ' kHz';
    return trimZeros(value.toFixed(Number.isInteger(value) ? 0 : 1)) + ' Hz';
  }

  function formatVpp(value) {
    if (!isNum(value) || value < 0) return '—';
    return trimZeros(value.toFixed(2)) + ' Vpp';
  }

  function fixedNoNegZero(value, digits) {
    const threshold = 0.5 * Math.pow(10, -digits);
    const safe = Math.abs(value) < threshold ? 0 : value;
    const text = safe.toFixed(digits);
    return /^-0(\.0+)?$/.test(text) ? text.slice(1) : text;
  }

  function signedFixed(value, digits) {
    const threshold = 0.5 * Math.pow(10, -digits);
    if (Math.abs(value) < threshold) return (0).toFixed(digits);
    return (value < 0 ? '-' : '+') + Math.abs(value).toFixed(digits);
  }

  function niceStep(raw) {
    if (!(raw > 0) || !Number.isFinite(raw)) return 1;
    const exponent = Math.floor(Math.log10(raw));
    const base = Math.pow(10, exponent);
    const fraction = raw / base;
    let nice;
    if (fraction <= 1) nice = 1;
    else if (fraction <= 2) nice = 2;
    else if (fraction <= 2.5) nice = 2.5;
    else if (fraction <= 5) nice = 5;
    else nice = 10;
    return nice * base;
  }

  const NICE_DOMAIN = [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];

  function niceCeil(value) {
    if (!(value > 0) || !Number.isFinite(value)) return 1;
    const exponent = Math.floor(Math.log10(value));
    const base = Math.pow(10, exponent);
    for (let i = 0; i < NICE_DOMAIN.length; i += 1) {
      const candidate = NICE_DOMAIN[i] * base;
      if (candidate >= value - 1e-12) return candidate;
    }
    return 10 * base;
  }

  function decimalsOf(value) {
    for (let d = 0; d <= 6; d += 1) {
      const scaled = value * Math.pow(10, d);
      if (Math.abs(scaled - Math.round(scaled)) < 1e-6 * Math.max(1, Math.abs(scaled))) return d;
    }
    return 6;
  }

  function timeUnitFor(span) {
    if (span >= 1) return { unit: 's', factor: 1, digits: span >= 10 ? 1 : 2 };
    if (span >= 0.01) return { unit: 'ms', factor: 1e3, digits: 2 };
    if (span >= 0.002) return { unit: 'ms', factor: 1e3, digits: 3 };
    if (span >= 0.0001) return { unit: 'µs', factor: 1e6, digits: 1 };
    return { unit: 'µs', factor: 1e6, digits: 2 };
  }

  function svgNode(name, attrs) {
    const node = document.createElementNS(SVG_NS, name);
    if (attrs) {
      Object.keys(attrs).forEach(key => node.setAttribute(key, attrs[key]));
    }
    return node;
  }

  /* ------------------------------------------------------------------ */
  /* Snapshot validation                                                 */
  /* ------------------------------------------------------------------ */

  function parseSnapshot(snapshot) {
    const source = snapshot && typeof snapshot === 'object' ? snapshot : {};
    const meta = {
      resistance: source.resistance_ohm,
      capacitance: source.capacitance_f,
      frequency: source.frequency_hz,
      inputVpp: source.input_vpp
    };
    const empty = (kind, title, detail) => ({
      ok: false, kind, title, detail, meta, n: 0, t: null, vin: null, vout: null,
      t0: 0, t1: 1, span: 1, maxAbs: 1
    });
    const drive = source.drive;
    const wave = source.wave;

    if (!Array.isArray(drive) || !Array.isArray(wave)) {
      return empty('empty', 'No waveform data', 'Simulated samples are unavailable.');
    }
    if (drive.length < 2 || wave.length < 2) {
      return empty('empty', 'Not enough samples', 'At least two samples are needed.');
    }
    if (drive.length !== wave.length) {
      return empty('invalid', 'Waveform data unavailable', 'IN and OUT sample counts differ.');
    }

    const n = drive.length;
    const t = new Float64Array(n);
    const vin = new Float64Array(n);
    const vout = new Float64Array(n);
    let problem = '';

    for (let i = 0; i < n; i += 1) {
      const d = drive[i];
      const w = wave[i];
      if (!Array.isArray(d) || !Array.isArray(w) || d.length < 2 || w.length < 2) {
        problem = 'A sample pair is malformed.';
        break;
      }
      if (!isNum(d[0]) || !isNum(d[1]) || !isNum(w[0]) || !isNum(w[1])) {
        problem = 'Samples contain non-finite values.';
        break;
      }
      if (i > 0 && !(d[0] > t[i - 1])) {
        problem = 'Sample times are not ascending.';
        break;
      }
      const tolerance = 1e-9 * Math.max(1, Math.abs(d[0]));
      if (Math.abs(d[0] - w[0]) > tolerance) {
        problem = 'IN and OUT time axes differ.';
        break;
      }
      t[i] = d[0];
      vin[i] = d[1];
      vout[i] = w[1];
    }
    if (problem) return empty('invalid', 'Waveform data unavailable', problem);

    let maxAbs = 0;
    for (let i = 0; i < n; i += 1) {
      const a = Math.abs(vin[i]);
      const b = Math.abs(vout[i]);
      if (a > maxAbs) maxAbs = a;
      if (b > maxAbs) maxAbs = b;
    }

    return {
      ok: true,
      kind: n < MIN_SAMPLES ? 'small' : 'ok',
      meta,
      n,
      t,
      vin,
      vout,
      t0: t[0],
      t1: t[n - 1],
      span: t[n - 1] - t[0],
      maxAbs
    };
  }

  function nearestIndex(times, target) {
    const n = times.length;
    if (target <= times[0]) return 0;
    if (target >= times[n - 1]) return n - 1;
    let lo = 0;
    let hi = n - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (times[mid] < target) lo = mid + 1;
      else hi = mid;
    }
    if (lo > 0 && Math.abs(times[lo - 1] - target) <= Math.abs(times[lo] - target)) return lo - 1;
    return lo;
  }

  function normalizeProbe(probe) {
    return probe === 'in' || probe === 'out' ? probe : null;
  }

  /* ------------------------------------------------------------------ */
  /* Markup                                                              */
  /* ------------------------------------------------------------------ */

  const KEY_SVG = (width, height) => (
    '<svg class="rc-key" width="' + width + '" height="' + height + '" viewBox="0 0 ' + width + ' ' + height + '" aria-hidden="true" focusable="false">' +
    '<line x1="1" y1="' + (height / 2) + '" x2="' + (width - 1) + '" y2="' + (height / 2) + '"/></svg>'
  );

  function template(hintId) {
    return (
      '<section class="rc-circuit" role="group" aria-label="Circuit schematic">' +
        '<div class="rc-head">' +
          '<span class="rc-title">Circuit</span>' +
          '<span class="rc-probe-read"><span class="rc-probe-dot" aria-hidden="true"></span>Probe&nbsp;<b data-ref="probeRead">OUT</b></span>' +
        '</div>' +
        '<div class="rc-circuit-stage" data-ref="stage">' +
          '<svg class="rc-schematic" viewBox="0 0 340 196" role="img" aria-label="Low-pass RC circuit">' +
            '<g aria-hidden="true">' +
              '<path class="rc-wire" d="M64 62 H108"/>' +
              '<path class="rc-sym rc-resistor" d="M108 62 L114 50 L126 74 L138 50 L150 74 L162 50 L174 74 L180 62"/>' +
              '<path class="rc-wire" d="M180 62 H250 V90"/>' +
              '<path class="rc-wire" d="M250 102 V164 H64 V136"/>' +
              '<path class="rc-wire" d="M64 92 V62"/>' +
              '<path class="rc-wire" d="M157 164 V172"/>' +
              '<circle class="rc-sym rc-src-circle" cx="64" cy="114" r="22"/>' +
              '<path class="rc-sym rc-src-wave" d="M50 114 q7 -18 14 0 t14 0"/>' +
              '<path class="rc-sym rc-cap" d="M228 90 H272"/>' +
              '<path class="rc-sym rc-cap" d="M228 102 H272"/>' +
              '<path class="rc-sym rc-ground" d="M145 172 H169"/>' +
              '<path class="rc-sym rc-ground" d="M149 178 H165"/>' +
              '<path class="rc-sym rc-ground" d="M153 184 H161"/>' +
              '<circle class="rc-junction" cx="157" cy="164" r="2.6"/>' +
            '</g>' +
            '<g class="rc-node rc-node-in" data-node="in" aria-hidden="true">' +
              '<circle class="rc-node-halo" cx="64" cy="62" r="9.5"/>' +
              '<circle class="rc-node-dot" cx="64" cy="62" r="4.2"/>' +
            '</g>' +
            '<g class="rc-node rc-node-out" data-node="out" aria-hidden="true">' +
              '<circle class="rc-node-halo" cx="250" cy="62" r="9.5"/>' +
              '<circle class="rc-node-dot" cx="250" cy="62" r="4.2"/>' +
            '</g>' +
            '<g aria-hidden="true">' +
              '<text class="rc-sch-name" x="144" y="29" text-anchor="middle">R1 · <tspan class="rc-sch-si" data-ref="rVal">—</tspan></text>' +
              '<text class="rc-sch-name" x="284" y="94">C1</text>' +
              '<text class="rc-sch-si" x="284" y="110" data-ref="cVal">—</text>' +
              '<text class="rc-sch-name" x="96" y="110">V1</text>' +
              '<text class="rc-sch-si" x="96" y="127" data-ref="vVal">—</text>' +
              '<text class="rc-sch-si rc-sch-groundlabel" x="180" y="182">0 V</text>' +
            '</g>' +
          '</svg>' +
          '<button type="button" class="rc-btn rc-port rc-port-in" data-probe="in" aria-pressed="false" aria-label="Probe IN, input voltage">' +
            '<span class="rc-port-mark" aria-hidden="true"></span>IN</button>' +
          '<button type="button" class="rc-btn rc-port rc-port-out" data-probe="out" aria-pressed="true" aria-label="Probe OUT, output voltage">' +
            '<span class="rc-port-mark" aria-hidden="true"></span>OUT</button>' +
        '</div>' +
        '<p class="rc-circuit-note">Task target: Vpp across C1, <b>OUT</b> to 0.</p>' +
      '</section>' +
      '<section class="rc-scope" data-s1="scope" role="group" aria-label="Oscilloscope">' +
        '<div class="rc-head rc-scope-head">' +
          '<div class="rc-scope-title"><span class="rc-title">Oscilloscope</span><span class="rc-sub" data-ref="scopeSub">Simulated</span></div>' +
          '<div class="rc-legend" aria-label="Trace legend">' +
            '<span class="rc-legend-item rc-legend-in">' + KEY_SVG(22, 6) + 'IN</span>' +
            '<span class="rc-legend-item rc-legend-out">' + KEY_SVG(22, 6) + 'OUT</span>' +
          '</div>' +
        '</div>' +
        '<div class="rc-plot-wrap" data-ref="plotWrap" tabindex="0" role="slider" aria-label="Time cursor over the simulated waveforms" aria-orientation="horizontal" aria-describedby="' + hintId + '">' +
          '<svg class="rc-plot" data-ref="plot" aria-hidden="true" focusable="false">' +
            '<g data-ref="grid"></g>' +
            '<line class="rc-axis-line" data-ref="axisLine"/>' +
            '<line class="rc-zero-line" data-ref="zeroLine"/>' +
            '<g class="rc-traces" data-ref="traces">' +
              '<path class="rc-trace rc-trace-out" data-trace="out"/>' +
              '<path class="rc-trace rc-trace-in" data-trace="in"/>' +
            '</g>' +
            '<line class="rc-sweep-edge" data-ref="sweepEdge"/>' +
            '<g class="rc-cursor" data-ref="cursor">' +
              '<line class="rc-cursor-line" data-ref="cursorLine"/>' +
              '<rect class="rc-cursor-tab" data-ref="cursorTab" width="12" height="4" rx="2"/>' +
              '<circle class="rc-marker rc-marker-in" data-ref="markerIn" r="5.2"/>' +
              '<circle class="rc-marker rc-marker-out" data-ref="markerOut" r="4.2"/>' +
            '</g>' +
            '<g class="rc-empty-msg" data-ref="emptyMsg">' +
              '<text class="rc-empty-title" data-ref="emptyTitle" text-anchor="middle"></text>' +
              '<text class="rc-empty-detail" data-ref="emptyDetail" text-anchor="middle"></text>' +
            '</g>' +
          '</svg>' +
        '</div>' +
        '<div class="rc-readouts" role="group" aria-label="Values at the time cursor">' +
          '<div class="rc-readout rc-readout-time"><span class="rc-readout-label">Cursor</span>' +
            '<span class="rc-readout-value"><b data-ref="timeVal">—</b><span class="rc-unit" data-ref="timeUnit"></span></span></div>' +
          '<div class="rc-readout rc-readout-in"><span class="rc-readout-label">' + KEY_SVG(18, 6) + 'IN</span>' +
            '<span class="rc-readout-value"><b data-ref="inVal">—</b><span class="rc-unit">V</span></span></div>' +
          '<div class="rc-readout rc-readout-out"><span class="rc-readout-label">' + KEY_SVG(18, 6) + 'OUT</span>' +
            '<span class="rc-readout-value"><b data-ref="outVal">—</b><span class="rc-unit">V</span></span></div>' +
        '</div>' +
        '<div class="rc-transport">' +
          '<p class="rc-hint" data-ref="hint" id="' + hintId + '">Drag the plot or use ← → keys.</p>' +
          '<button type="button" class="rc-btn rc-play" data-ref="play" aria-describedby="' + hintId + '" data-state="idle">' +
            '<svg class="rc-play-icon" viewBox="0 0 14 14" aria-hidden="true" focusable="false">' +
              '<path class="rc-ico-play" d="M3.2 1.6 12 7 3.2 12.4Z"/>' +
              '<path class="rc-ico-pause" d="M3 1.8h3v10.4H3zM8 1.8h3v10.4H8z"/>' +
            '</svg><span data-ref="playLabel">Play one cycle</span>' +
          '</button>' +
          '<span class="rc-sr" role="status" aria-live="polite" data-ref="live"></span>' +
        '</div>' +
      '</section>'
    );
  }

  /* ------------------------------------------------------------------ */
  /* Mount                                                               */
  /* ------------------------------------------------------------------ */

  function mount(host, options) {
    if (!host || host.nodeType !== 1) {
      throw new TypeError('ScopeInstruments.mount requires a host element.');
    }
    const opts = options && typeof options === 'object' ? options : {};
    const hintId = 'rc-hint-' + (instanceSeq += 1);
    // The mounted component root is the single [data-s1="instruments"] hook.
    // Some hosts may carry a legacy duplicate on the empty mount container;
    // drop it so QA and assistive selectors resolve the real instrument once.
    if (host.getAttribute('data-s1') === 'instruments') host.removeAttribute('data-s1');
    const root = document.createElement('div');
    root.className = 'rc-inst';
    root.setAttribute('data-s1', 'instruments');
    // Keep root state separate from the real [data-probe] controls: the shared
    // QA hook [data-probe="in"|"out"] must resolve the buttons with aria-pressed.
    root.setAttribute('data-active-probe', 'out');
    root.setAttribute('role', 'group');
    root.setAttribute('aria-label', 'RC low-pass circuit and oscilloscope');
    root.innerHTML = template(hintId);

    const refs = {};
    root.querySelectorAll('[data-ref]').forEach(node => {
      refs[node.getAttribute('data-ref')] = node;
    });
    refs.probeIn = root.querySelector('[data-probe="in"]');
    refs.probeOut = root.querySelector('[data-probe="out"]');
    refs.traceOut = root.querySelector('[data-trace="out"]');
    refs.traceIn = root.querySelector('[data-trace="in"]');
    refs.schematic = root.querySelector('.rc-schematic');

    const mql = typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)')
      : null;

    const state = {
      snapshot: 'snapshot' in opts ? opts.snapshot : null,
      probe: normalizeProbe(opts.probe) || 'out',
      onProbe: typeof opts.onProbe === 'function' ? opts.onProbe : null,
      parsed: null,
      geom: null,
      cursor: 0,
      destroyed: false,
      mql,
      reduced: !!(mql && mql.matches),
      revealDone: false,
      pendingReveal: false,
      revealing: false,
      revealTimer: 0,
      playing: false,
      paused: false,
      playElapsed: 0,
      playComplete: false,
      playRaf: 0,
      playStart: 0,
      dragging: false,
      dragPointerId: null,
      ro: null,
      detW: 0,
      detH: 0
    };

    // Standalone S1 rigs read root.getAttribute('data-probe') as the active
    // probe state. Keep that compatibility read while the real DOM attribute
    // is data-active-probe and the only [data-probe] nodes are the buttons.
    const nativeGetAttribute = root.getAttribute.bind(root);
    root.getAttribute = function (name) {
      if (String(name).toLowerCase() === 'data-probe') return state.probe;
      return nativeGetAttribute(name);
    };

    host.replaceChildren(root);

    /* -------------------------- probe buttons ------------------------- */

    function setProbe(probe) {
      const next = normalizeProbe(probe);
      if (!next) return;
      state.probe = next;
      root.setAttribute('data-active-probe', next);
      refs.probeIn.setAttribute('aria-pressed', next === 'in' ? 'true' : 'false');
      refs.probeOut.setAttribute('aria-pressed', next === 'out' ? 'true' : 'false');
      refs.probeRead.textContent = next.toUpperCase();
    }

    function activateProbe(probe) {
      if (state.destroyed) return;
      finishReveal();
      setProbe(probe);
      if (state.onProbe) state.onProbe(probe);
    }

    refs.probeIn.addEventListener('click', () => activateProbe('in'));
    refs.probeOut.addEventListener('click', () => activateProbe('out'));

    /* ---------------------------- reveal ------------------------------ */

    function onRevealEnd(event) {
      if (event && event.target !== refs.traces) return;
      if (event && event.animationName && event.animationName !== 'rc-sweep-clip') return;
      if (state.revealing) finishReveal();
    }
    refs.traces.addEventListener('animationend', onRevealEnd);

    function startReveal() {
      state.pendingReveal = false;
      if (state.revealing || state.destroyed) return;
      if (state.reduced || document.hidden || !state.parsed || !state.parsed.ok || !state.geom) return;
      state.revealing = true;
      root.classList.add('is-revealing');
      state.revealTimer = window.setTimeout(finishReveal, REVEAL_MS + 140);
    }

    function finishReveal() {
      if (state.revealTimer) {
        clearTimeout(state.revealTimer);
        state.revealTimer = 0;
      }
      if (!state.revealing) {
        root.classList.remove('is-revealing');
        return;
      }
      state.revealing = false;
      root.classList.remove('is-revealing');
    }

    /* --------------------------- transport ---------------------------- */

    function playbackAvailability() {
      if (state.reduced) return 'reduced';
      if (!state.parsed || !state.parsed.ok) return 'nodata';
      return 'ready';
    }

    function announce(message) {
      if (state.destroyed) return;
      refs.live.textContent = message;
    }

    function updateTransport() {
      if (state.destroyed) return;
      const availability = playbackAvailability();
      refs.play.disabled = availability !== 'ready';
      refs.play.dataset.state = state.playing ? 'playing' : (state.paused ? 'paused' : (state.playComplete ? 'done' : 'idle'));
      const label = state.playing ? 'Pause' : 'Play one cycle';
      if (refs.playLabel.textContent !== label) refs.playLabel.textContent = label;
      let hint;
      if (availability === 'reduced') hint = 'Reduced motion is on; playback is off.';
      else if (availability === 'nodata') hint = 'No playback: waveform samples are unavailable.';
      else if (state.playing) hint = 'Playing one cycle from the samples.';
      else if (state.paused) hint = 'Paused.';
      else if (state.playComplete) hint = 'Cycle complete.';
      else if (state.parsed.kind === 'small') hint = 'Limited data · drag or use ← → keys.';
      else hint = 'Drag the plot or use ← → keys.';
      if (refs.hint.textContent !== hint) refs.hint.textContent = hint;
      refs.play.title = availability === 'reduced'
        ? 'Playback is off while reduced motion is enabled.'
        : (availability === 'nodata' ? 'Playback needs simulated waveform samples.' : '');
      if (!refs.play.title) refs.play.removeAttribute('title');
    }

    function stopRaf() {
      if (state.playRaf) {
        cancelAnimationFrame(state.playRaf);
        state.playRaf = 0;
      }
    }

    function cancelPlayback() {
      const wasActive = state.playing || state.paused || state.playComplete;
      stopRaf();
      state.playing = false;
      state.paused = false;
      state.playElapsed = 0;
      state.playComplete = false;
      if (wasActive && !state.destroyed) updateTransport();
    }

    function cycleEndTime(parsed) {
      const frequency = parsed.meta.frequency;
      const period = isNum(frequency) && frequency > 0 ? 1 / frequency : parsed.span;
      return Math.min(parsed.t1, parsed.t0 + period);
    }

    function stepPlayback(now) {
      state.playRaf = 0;
      if (!state.playing || state.destroyed) return;
      if (document.hidden || state.reduced) {
        pausePlayback(false);
        return;
      }
      const parsed = state.parsed;
      if (!parsed || !parsed.ok) {
        cancelPlayback();
        return;
      }
      const elapsed = Math.max(0, now - state.playStart);
      const progress = Math.min(1, elapsed / PLAY_MS);
      const endTime = cycleEndTime(parsed);
      const targetTime = parsed.t0 + (endTime - parsed.t0) * progress;
      const index = nearestIndex(parsed.t, targetTime);
      if (index !== state.cursor) setCursor(index);
      if (progress >= 1) {
        state.playing = false;
        state.paused = false;
        state.playComplete = true;
        state.playElapsed = 0;
        updateTransport();
        announce('Playback complete');
        return;
      }
      state.playRaf = requestAnimationFrame(stepPlayback);
    }

    function startPlayback() {
      if (state.destroyed || state.reduced || !state.parsed || !state.parsed.ok || state.playing) return;
      if (document.hidden) return;
      finishReveal();
      const resumeOffset = state.paused ? state.playElapsed : 0;
      if (!state.paused) {
        // A new cycle always starts from the first simulated sample.
        setCursor(0);
        state.playComplete = false;
      }
      state.playing = true;
      state.paused = false;
      state.playStart = performance.now() - resumeOffset;
      updateTransport();
      announce('Playing one cycle');
      stopRaf();
      state.playRaf = requestAnimationFrame(stepPlayback);
    }

    function pausePlayback(announcePause) {
      if (!state.playing) return;
      stopRaf();
      const elapsed = Math.min(PLAY_MS, Math.max(0, performance.now() - state.playStart));
      state.playing = false;
      state.paused = elapsed > 0 && elapsed < PLAY_MS;
      state.playElapsed = state.paused ? elapsed : 0;
      if (!state.paused) state.playComplete = true;
      updateTransport();
      if (announcePause !== false) announce(state.paused ? 'Paused' : 'Playback complete');
    }

    refs.play.addEventListener('click', () => {
      if (state.destroyed) return;
      if (state.playing) pausePlayback(true);
      else startPlayback();
    });

    /* --------------------------- visibility --------------------------- */

    function onVisibilityChange() {
      if (state.destroyed) return;
      if (document.hidden) {
        finishReveal();
        if (state.playing) pausePlayback(false);
      }
    }

    function onMotionChange(event) {
      if (state.destroyed) return;
      state.reduced = !!(event && event.matches);
      if (state.reduced) {
        finishReveal();
        cancelPlayback();
      }
      updateTransport();
    }

    /* ---------------------------- cursor ------------------------------ */

    function renderCursor() {
      const parsed = state.parsed;
      if (!parsed || !parsed.ok) return;
      const index = Math.max(0, Math.min(parsed.n - 1, state.cursor));
      state.cursor = index;
      const t = parsed.t[index];
      const vin = parsed.vin[index];
      const vout = parsed.vout[index];
      const unit = timeUnitFor(parsed.span);
      const timeText = (t * unit.factor).toFixed(unit.digits);
      refs.timeVal.textContent = timeText;
      refs.timeUnit.textContent = unit.unit;
      refs.inVal.textContent = signedFixed(vin, 3);
      refs.outVal.textContent = signedFixed(vout, 3);
      const valueText = 'Time ' + timeText + ' ' + unit.unit +
        ', IN ' + signedFixed(vin, 3) + ' V, OUT ' + signedFixed(vout, 3) + ' V';
      refs.plotWrap.setAttribute('aria-valuemin', '0');
      refs.plotWrap.setAttribute('aria-valuemax', String(parsed.n - 1));
      refs.plotWrap.setAttribute('aria-valuenow', String(index));
      refs.plotWrap.setAttribute('aria-valuetext', valueText);
      root.setAttribute('data-cursor-index', String(index));

      const cursor = refs.cursor;
      cursor.setAttribute('data-index', String(index));
      cursor.setAttribute('data-time-s', String(t));
      cursor.setAttribute('data-vin', String(vin));
      cursor.setAttribute('data-vout', String(vout));

      const g = state.geom;
      if (!g) return;
      const x = g.left + ((t - g.t0) / (g.t1 - g.t0)) * g.plotW;
      const yIn = g.top + ((g.vMax - vin) / (2 * g.vMax)) * g.plotH;
      const yOut = g.top + ((g.vMax - vout) / (2 * g.vMax)) * g.plotH;
      const fx = round2(x);
      const fyIn = round2(yIn);
      const fyOut = round2(yOut);
      refs.cursorLine.setAttribute('x1', fx);
      refs.cursorLine.setAttribute('x2', fx);
      refs.cursorLine.setAttribute('y1', round2(g.top));
      refs.cursorLine.setAttribute('y2', round2(g.top + g.plotH));
      refs.cursorTab.setAttribute('x', round2(x - 6));
      refs.cursorTab.setAttribute('y', round2(g.top + 2));
      refs.markerIn.setAttribute('cx', fx);
      refs.markerIn.setAttribute('cy', fyIn);
      refs.markerOut.setAttribute('cx', fx);
      refs.markerOut.setAttribute('cy', fyOut);
      cursor.setAttribute('data-cx', String(fx));
      cursor.setAttribute('data-cy-in', String(fyIn));
      cursor.setAttribute('data-cy-out', String(fyOut));
    }

    function setCursor(index) {
      const parsed = state.parsed;
      if (!parsed || !parsed.ok) return;
      let next = Math.round(Number(index));
      if (!Number.isFinite(next)) next = 0;
      state.cursor = Math.max(0, Math.min(parsed.n - 1, next));
      renderCursor();
    }

    function userSetCursor(index) {
      cancelPlayback();
      setCursor(index);
    }

    function eventToIndex(clientX) {
      const parsed = state.parsed;
      const g = state.geom;
      if (!parsed || !parsed.ok || !g) return null;
      const rect = refs.plotWrap.getBoundingClientRect();
      if (!(rect.width > 0)) return null;
      const px = (clientX - rect.left) * (g.W / rect.width);
      const clamped = Math.max(g.left, Math.min(g.left + g.plotW, px));
      const time = g.t0 + ((clamped - g.left) / g.plotW) * (g.t1 - g.t0);
      return nearestIndex(parsed.t, time);
    }

    /* -------------------------- plot events --------------------------- */

    function endDrag(event) {
      if (!state.dragging) return;
      if (event && event.pointerId != null && event.pointerId !== state.dragPointerId) return;
      state.dragging = false;
      state.dragPointerId = null;
      root.classList.remove('is-dragging');
    }

    refs.plotWrap.addEventListener('pointerdown', event => {
      if (!state.parsed || !state.parsed.ok) return;
      if (event.pointerType === 'mouse' && event.button !== 0) return;
      const index = eventToIndex(event.clientX);
      if (index == null) return;
      finishReveal();
      cancelPlayback();
      state.dragging = true;
      state.dragPointerId = event.pointerId;
      root.classList.add('is-dragging');
      try {
        refs.plotWrap.setPointerCapture(event.pointerId);
      } catch (error) {
        /* pointer capture is best-effort */
      }
      if (typeof refs.plotWrap.focus === 'function') {
        try { refs.plotWrap.focus({ preventScroll: true }); } catch (error) { refs.plotWrap.focus(); }
        // Pointer focus keeps arrow-key control without drawing a keyboard ring.
        refs.plotWrap.classList.add('rc-pointer-focus');
      }
      setCursor(index);
    });

    refs.plotWrap.addEventListener('pointermove', event => {
      if (!state.parsed || !state.parsed.ok) return;
      if (state.dragging && event.pointerId === state.dragPointerId) {
        const index = eventToIndex(event.clientX);
        if (index != null) setCursor(index);
        return;
      }
      if (state.playing) return;
      if (event.pointerType === 'mouse' && event.buttons === 0) {
        const index = eventToIndex(event.clientX);
        if (index != null) {
          finishReveal();
          userSetCursor(index);
        }
      }
    });

    refs.plotWrap.addEventListener('pointerup', endDrag);
    refs.plotWrap.addEventListener('pointercancel', endDrag);
    refs.plotWrap.addEventListener('lostpointercapture', endDrag);
    refs.plotWrap.addEventListener('dragstart', event => event.preventDefault());

    refs.plotWrap.addEventListener('blur', () => {
      refs.plotWrap.classList.remove('rc-pointer-focus');
    });

    refs.plotWrap.addEventListener('keydown', event => {
      refs.plotWrap.classList.remove('rc-pointer-focus');
      const parsed = state.parsed;
      if (!parsed || !parsed.ok) return;
      const n = parsed.n;
      const page = Math.max(1, Math.round((n - 1) / 10));
      const step = event.shiftKey ? 8 : 1;
      let next = null;
      switch (event.key) {
        case 'ArrowRight':
        case 'ArrowUp':
          next = state.cursor + step;
          break;
        case 'ArrowLeft':
        case 'ArrowDown':
          next = state.cursor - step;
          break;
        case 'PageUp':
          next = state.cursor + page;
          break;
        case 'PageDown':
          next = state.cursor - page;
          break;
        case 'Home':
          next = 0;
          break;
        case 'End':
          next = n - 1;
          break;
        default:
          return;
      }
      event.preventDefault();
      finishReveal();
      setCursor(next);
    });

    /* ---------------------------- layout ------------------------------ */

    function drawGraticule(fragment, geom, empty) {
      const left = geom.left;
      const top = geom.top;
      const plotW = geom.plotW;
      const plotH = geom.plotH;
      if (empty) {
        for (let k = 0; k <= 4; k += 1) {
          const x = round2(left + (plotW * k) / 4);
          fragment.appendChild(svgNode('line', {
            class: 'rc-grid-line', x1: x, y1: top, x2: x, y2: round2(top + plotH)
          }));
        }
      } else {
        geom.xTicks.forEach(t => {
          const x = round2(left + ((t - geom.t0) / (geom.t1 - geom.t0)) * plotW);
          fragment.appendChild(svgNode('line', {
            class: 'rc-grid-line', x1: x, y1: top, x2: x, y2: round2(top + plotH)
          }));
        });
      }
      geom.yTicks.forEach(v => {
        if (Math.abs(v) < 1e-12) return;
        const y = round2(top + ((geom.vMax - v) / (2 * geom.vMax)) * plotH);
        fragment.appendChild(svgNode('line', {
          class: 'rc-grid-line', x1: left, y1: y, x2: round2(left + plotW), y2: y
        }));
      });
    }

    function layout() {
      if (state.destroyed) return;
      const rootWidth = root.clientWidth || host.clientWidth || 0;
      if (rootWidth > 0) {
        root.classList.toggle('rc-stacked', rootWidth < STACK_BELOW);
        root.classList.toggle('rc-compact', rootWidth < COMPACT_BELOW);
      }
      const rect = refs.plotWrap.getBoundingClientRect();
      const W = Math.round(rect.width * 100) / 100;
      const H = Math.round(rect.height * 100) / 100;
      if (!(W > 80 && H > 60)) {
        state.detW = 0;
        state.detH = 0;
        state.geom = null;
        return;
      }
      if (Math.abs(W - state.detW) > 0.25 || Math.abs(H - state.detH) > 0.25) {
        if (state.revealing) finishReveal();
        state.detW = W;
        state.detH = H;
      }
      const plotW = W - PLOT_LEFT - PLOT_RIGHT;
      const plotH = H - PLOT_TOP - PLOT_BOTTOM;
      const parsed = state.parsed;
      refs.plot.setAttribute('viewBox', '0 0 ' + W + ' ' + H);

      const geom = {
        W, H, left: PLOT_LEFT, top: PLOT_TOP, plotW, plotH,
        t0: 0, t1: 1, span: 1, vMax: 1.2, xTicks: [], yTicks: [-1, -0.5, 0, 0.5, 1],
        xDec: 0, yDec: 1, unit: null, axisTitle: 'Time'
      };

      if (parsed && parsed.ok) {
        const unit = timeUnitFor(parsed.span);
        const xStep = niceStep(parsed.span / 4);
        const xDec = Math.min(4, decimalsOf(xStep * unit.factor));
        const epsilon = parsed.span * 1e-9;
        const firstTick = Math.ceil((parsed.t0 - epsilon) / xStep) * xStep;
        const xTicks = [];
        for (let k = 0; k < 24; k += 1) {
          const value = firstTick + k * xStep;
          if (value > parsed.t1 + epsilon) break;
          if (value < parsed.t0 - epsilon) continue;
          const text = fixedNoNegZero(value * unit.factor, xDec);
          const x = PLOT_LEFT + ((value - parsed.t0) / parsed.span) * plotW;
          // 12 px Consolas advances about 7.2 px per character; keep the label inside the plot.
          const halfWidth = text.length * 3.7 + 1;
          if (xTicks.length >= 2 && x + halfWidth > W - 2) continue;
          xTicks.push(value);
        }
        const vMax = niceCeil(Math.max(parsed.maxAbs * 1.08, 1e-6));
        const yStep = niceStep(vMax / 2.4);
        const kMax = Math.floor(vMax / yStep + 1e-7);
        const yTicks = [];
        for (let k = -kMax; k <= kMax; k += 1) yTicks.push(k * yStep);
        geom.t0 = parsed.t0;
        geom.t1 = parsed.t1;
        geom.span = parsed.span;
        geom.vMax = vMax;
        geom.xTicks = xTicks;
        geom.yTicks = yTicks;
        geom.xStep = xStep;
        geom.yStep = yStep;
        geom.xDec = xDec;
        geom.yDec = Math.min(4, decimalsOf(yStep));
        geom.unit = unit;
        geom.axisTitle = 'Time (' + unit.unit + ')';
      }
      state.geom = geom;

      const left = geom.left;
      const top = geom.top;
      const zeroY = top + plotH / 2;

      root.setAttribute('data-plot-left', String(PLOT_LEFT));
      root.setAttribute('data-plot-top', String(PLOT_TOP));
      root.setAttribute('data-plot-width', String(round2(plotW)));
      root.setAttribute('data-plot-height', String(round2(plotH)));
      root.setAttribute('data-vmax', String(geom.vMax));
      root.setAttribute('data-tmin', String(geom.t0));
      root.setAttribute('data-tmax', String(geom.t1));

      // Grid and axis labels.
      const fragment = document.createDocumentFragment();
      const hasData = !!(parsed && parsed.ok);
      drawGraticule(fragment, geom, !hasData);
      const axisLine = svgNode('line', {
        class: 'rc-axis-line', x1: left, y1: top, x2: left, y2: round2(top + plotH)
      });
      fragment.appendChild(axisLine);

      const yCaption = svgNode('text', { class: 'rc-axis-title', x: left - 7, y: 13, 'text-anchor': 'end' });
      yCaption.textContent = 'V';
      fragment.appendChild(yCaption);
      const xCaption = svgNode('text', { class: 'rc-axis-title', x: round2(W - PLOT_RIGHT), y: 13, 'text-anchor': 'end' });
      xCaption.textContent = geom.axisTitle;
      fragment.appendChild(xCaption);

      geom.yTicks.forEach(v => {
        const y = top + ((geom.vMax - v) / (2 * geom.vMax)) * plotH;
        const zero = Math.abs(v) < 1e-12;
        const label = svgNode('text', {
          class: 'rc-tick' + (zero ? ' rc-tick-zero' : ''),
          x: left - 7,
          y: round2(y + 3.6),
          'text-anchor': 'end'
        });
        label.textContent = fixedNoNegZero(v, geom.yDec);
        fragment.appendChild(label);
      });

      if (hasData) {
        geom.xTicks.forEach(t => {
          const x = left + ((t - geom.t0) / (geom.t1 - geom.t0)) * plotW;
          const label = svgNode('text', {
            class: 'rc-tick',
            x: round2(x),
            y: round2(H - 9),
            'text-anchor': 'middle'
          });
          label.textContent = fixedNoNegZero(t * geom.unit.factor, geom.xDec);
          fragment.appendChild(label);
        });
      }
      refs.grid.replaceChildren(fragment);

      refs.zeroLine.setAttribute('x1', left);
      refs.zeroLine.setAttribute('x2', round2(left + plotW));
      refs.zeroLine.setAttribute('y1', round2(zeroY));
      refs.zeroLine.setAttribute('y2', round2(zeroY));
      refs.sweepEdge.setAttribute('x1', left);
      refs.sweepEdge.setAttribute('x2', left);
      refs.sweepEdge.setAttribute('y1', top);
      refs.sweepEdge.setAttribute('y2', round2(top + plotH));
      root.style.setProperty('--rc-reveal-distance', round2(plotW) + 'px');

      root.setAttribute('data-data-state', parsed ? parsed.kind : 'empty');
      root.setAttribute('data-samples', String(parsed && parsed.ok ? parsed.n : 0));

      if (hasData) {
        const n = parsed.n;
        const chunksOut = new Array(n);
        const chunksIn = new Array(n);
        for (let i = 0; i < n; i += 1) {
          const x = round2(left + ((parsed.t[i] - parsed.t0) / parsed.span) * plotW);
          const yOut = round2(top + ((geom.vMax - parsed.vout[i]) / (2 * geom.vMax)) * plotH);
          const yIn = round2(top + ((geom.vMax - parsed.vin[i]) / (2 * geom.vMax)) * plotH);
          const cmd = i === 0 ? 'M' : 'L';
          chunksOut[i] = cmd + x + ' ' + yOut;
          chunksIn[i] = cmd + x + ' ' + yIn;
        }
        refs.traceOut.setAttribute('d', chunksOut.join(''));
        refs.traceIn.setAttribute('d', chunksIn.join(''));
        refs.traces.style.display = '';
        refs.cursor.style.display = '';
        refs.emptyMsg.style.display = 'none';
        refs.plotWrap.setAttribute('role', 'slider');
        refs.plotWrap.setAttribute('tabindex', '0');
        refs.plotWrap.removeAttribute('aria-disabled');
        refs.plotWrap.setAttribute('aria-label', 'Time cursor over the simulated waveforms');
        refs.scopeSub.textContent = parsed.kind === 'small'
          ? 'Simulated · limited data (' + parsed.n + ' samples)'
          : 'Simulated';
        renderCursor();
      } else {
        refs.traceOut.setAttribute('d', '');
        refs.traceIn.setAttribute('d', '');
        refs.traces.style.display = 'none';
        refs.cursor.style.display = 'none';
        refs.emptyMsg.style.display = '';
        refs.emptyTitle.textContent = parsed.title;
        refs.emptyDetail.textContent = parsed.detail;
        const cx = round2(left + plotW / 2);
        const cy = top + plotH / 2;
        refs.emptyTitle.setAttribute('x', cx);
        refs.emptyTitle.setAttribute('y', round2(cy - 2));
        refs.emptyDetail.setAttribute('x', cx);
        refs.emptyDetail.setAttribute('y', round2(cy + 18));
        refs.timeVal.textContent = '—';
        refs.timeUnit.textContent = '';
        refs.inVal.textContent = '—';
        refs.outVal.textContent = '—';
        refs.plotWrap.setAttribute('role', 'img');
        refs.plotWrap.setAttribute('tabindex', '-1');
        refs.plotWrap.setAttribute('aria-disabled', 'true');
        refs.plotWrap.setAttribute('aria-label', 'Oscilloscope plot: ' + parsed.title + '. ' + parsed.detail);
        ['aria-valuenow', 'aria-valuemin', 'aria-valuemax', 'aria-valuetext'].forEach(name => refs.plotWrap.removeAttribute(name));
        refs.scopeSub.textContent = 'Simulated';
        root.removeAttribute('data-cursor-index');
        if (state.dragging) {
          state.dragging = false;
          state.dragPointerId = null;
          root.classList.remove('is-dragging');
        }
      }

      if (state.pendingReveal && state.geom) startReveal();
      updateTransport();
    }

    function applySnapshot(snapshot) {
      state.snapshot = snapshot;
      state.parsed = parseSnapshot(snapshot);
      if (state.parsed.ok) {
        state.cursor = Math.max(0, Math.min(state.cursor, state.parsed.n - 1));
      } else {
        state.cursor = 0;
      }
      const meta = state.parsed.meta;
      const rText = formatOhm(meta.resistance);
      const cText = formatFarad(meta.capacitance);
      const vParts = [];
      if (isNum(meta.inputVpp) && meta.inputVpp >= 0) vParts.push(formatVpp(meta.inputVpp));
      if (isNum(meta.frequency) && meta.frequency > 0) vParts.push(formatHz(meta.frequency));
      const vText = vParts.length ? vParts.join(' · ') : '—';
      refs.rVal.textContent = rText;
      refs.cVal.textContent = cText;
      refs.vVal.textContent = vText;
      refs.schematic.setAttribute(
        'aria-label',
        'Low-pass RC circuit. V1 ' + vText + ' drives IN. R1 ' + rText +
        ' connects IN to OUT. C1 ' + cText + ' connects OUT to 0 V.'
      );
      layout();
    }

    function update(options) {
      if (state.destroyed) return;
      const next = options && typeof options === 'object' ? options : {};
      finishReveal();
      cancelPlayback();
      if (normalizeProbe(next.probe)) setProbe(next.probe);
      applySnapshot('snapshot' in next ? next.snapshot : null);
    }

    function destroy() {
      if (state.destroyed) return;
      state.destroyed = true;
      stopRaf();
      if (state.revealTimer) {
        clearTimeout(state.revealTimer);
        state.revealTimer = 0;
      }
      state.revealing = false;
      state.dragging = false;
      state.dragPointerId = null;
      if (state.ro) {
        state.ro.disconnect();
        state.ro = null;
      }
      document.removeEventListener('visibilitychange', onVisibilityChange);
      if (state.mql) {
        if (typeof state.mql.removeEventListener === 'function') state.mql.removeEventListener('change', onMotionChange);
        else if (typeof state.mql.removeListener === 'function') state.mql.removeListener(onMotionChange);
      }
      if (root.parentNode) root.parentNode.removeChild(root);
      state.parsed = null;
      state.geom = null;
      state.onProbe = null;
    }

    /* ----------------------------- start ------------------------------ */

    setProbe(state.probe);
    applySnapshot(state.snapshot);

    state.revealDone = true;
    if (state.parsed.ok) {
      if (state.geom) startReveal();
      else state.pendingReveal = true;
    }
    updateTransport();

    if (typeof ResizeObserver === 'function') {
      state.ro = new ResizeObserver(() => {
        if (state.destroyed) return;
        const rect = refs.plotWrap.getBoundingClientRect();
        if (Math.abs(rect.width - state.detW) < 0.25 && Math.abs(rect.height - state.detH) < 0.25) return;
        layout();
      });
      state.ro.observe(refs.plotWrap);
    }
    document.addEventListener('visibilitychange', onVisibilityChange);
    if (state.mql) {
      if (typeof state.mql.addEventListener === 'function') state.mql.addEventListener('change', onMotionChange);
      else if (typeof state.mql.addListener === 'function') state.mql.addListener(onMotionChange);
    }

    return { update, destroy };
  }

  window.ScopeInstruments = { mount };
})();

/* ScopeSense - Offline contextual practice tutor (Sprint 2, branch 02)
 * Classic script. Exposes window.ScopeCoach = { mount(root, bridge) }.
 * Owns only its [data-s2="coach"] child inside root. No fetch, no storage,
 * no DOM access outside root, no server state, no global listeners left behind.
 */
(function () {
  'use strict';

  var R_MIN = 220;
  var R_MAX = 4700;
  var F_MIN = 50;
  var F_MAX = 5000;
  var NOMINAL_R = 1000;
  var NOMINAL_F = 1000;
  var NOMINAL_C = 1e-7;
  var MAX_QUERY = 400;
  var CHECK_VERDICTS = ['inconclusive', 'possible_input', 'consistent', 'mismatch'];
  var VERDICT_LABEL = {
    inconclusive: 'Fits both bands (inconclusive)',
    possible_input: 'Possible input (possible_input)',
    consistent: 'Consistent with OUT',
    mismatch: 'Outside both bands (mismatch)',
    preview: 'Preview only (no check yet)'
  };
  var SYM = {
    ohm: '\u03a9',
    deg: '\u00b0',
    dash: '\u2013',
    approx: '\u2248',
    mid: '\u00b7',
    times: '\u00d7',
    sqrt: '\u221a',
    pi: '\u03c0',
    micro: '\u00b5',
    le: '\u2264',
    ge: '\u2265',
    arrow: '\u2192'
  };

  var instanceCounter = 0;

  /* ------------------------------------------------------------------ */
  /* Formatting helpers                                                  */
  /* ------------------------------------------------------------------ */

  function trimZeros(text) {
    return String(text).replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
  }

  function fixed(value, digits) {
    if (!Number.isFinite(value)) return '\u2014';
    return value.toFixed(digits);
  }

  function fmtNumber(value, digits) {
    if (!Number.isFinite(value)) return '\u2014';
    if (Number.isInteger(value)) return String(value);
    return trimZeros(value.toFixed(digits == null ? 2 : digits));
  }

  function fmtOhm(value) {
    if (!Number.isFinite(value)) return '\u2014';
    if (Math.abs(value) >= 1000) return trimZeros((value / 1000).toFixed(2)) + ' k' + SYM.ohm;
    return trimZeros(value.toFixed(Number.isInteger(value) ? 0 : 2)) + ' ' + SYM.ohm;
  }

  function fmtHz(value) {
    if (!Number.isFinite(value)) return '\u2014';
    if (Math.abs(value) >= 1000) return trimZeros((value / 1000).toFixed(2)) + ' kHz';
    return trimZeros(value.toFixed(Number.isInteger(value) ? 0 : 2)) + ' Hz';
  }

  function fmtHzExact(value) {
    if (!Number.isFinite(value)) return '\u2014';
    return trimZeros(value.toFixed(1)) + ' Hz';
  }

  function fmtVolts(value) {
    if (!Number.isFinite(value)) return '\u2014';
    return value.toFixed(2);
  }

  function fmtVpp(value) {
    return fmtVolts(value) + ' Vpp';
  }

  function fmtBand(band) {
    return fmtVolts(band[0]) + SYM.dash + fmtVolts(band[1]) + ' Vpp';
  }

  function fmtDb(value) {
    if (!Number.isFinite(value)) return '\u2014';
    var sign = value > 0 ? '+' : '';
    return sign + value.toFixed(2) + ' dB';
  }

  function fmtPhase(value) {
    if (!Number.isFinite(value)) return '\u2014';
    return value.toFixed(1) + SYM.deg;
  }

  function fmtNF(farads) {
    if (!Number.isFinite(farads)) return '\u2014';
    var nf = farads * 1e9;
    var text = trimZeros(nf.toFixed(2));
    return text + ' nF';
  }

  function isBand(value) {
    return Array.isArray(value) && value.length === 2 &&
      Number.isFinite(value[0]) && Number.isFinite(value[1]) && value[0] <= value[1];
  }

  function finitePairs(list) {
    if (!Array.isArray(list) || list.length < 128) return false;
    for (var i = 0; i < list.length; i++) {
      var p = list[i];
      if (!Array.isArray(p) || p.length < 2 || !Number.isFinite(p[0]) || !Number.isFinite(p[1])) return false;
    }
    return true;
  }

  function isValidSnapshot(s) {
    if (!s || typeof s !== 'object') return false;
    var nums = ['resistance_ohm', 'frequency_hz', 'capacitance_f', 'input_vpp', 'output_vpp',
      'rms_v', 'gain_db', 'phase_deg', 'cutoff_hz'];
    for (var i = 0; i < nums.length; i++) {
      if (!Number.isFinite(s[nums[i]])) return false;
    }
    if (!isBand(s.input_band) || !isBand(s.output_band)) return false;
    if (s.suggested_hz != null && !Number.isFinite(s.suggested_hz)) return false;
    if (s.reading_vpp != null && !Number.isFinite(s.reading_vpp)) return false;
    if (typeof s.verdict !== 'string') return false;
    if (s.verdict !== 'preview' && CHECK_VERDICTS.indexOf(s.verdict) === -1) return false;
    if (!finitePairs(s.drive) || !finitePairs(s.wave)) return false;
    return true;
  }

  function sanitizeSnapshot(s) {
    return {
      resistance_ohm: s.resistance_ohm,
      frequency_hz: s.frequency_hz,
      capacitance_f: s.capacitance_f,
      input_vpp: s.input_vpp,
      output_vpp: s.output_vpp,
      rms_v: s.rms_v,
      gain_db: s.gain_db,
      phase_deg: s.phase_deg,
      cutoff_hz: s.cutoff_hz,
      input_band: [s.input_band[0], s.input_band[1]],
      output_band: [s.output_band[0], s.output_band[1]],
      suggested_hz: Number.isFinite(s.suggested_hz) ? s.suggested_hz : null,
      reading_vpp: Number.isFinite(s.reading_vpp) ? s.reading_vpp : null,
      verdict: s.verdict
    };
  }

  function sanitizeHistoryEntry(h) {
    if (!h || typeof h !== 'object') return null;
    if (!Number.isFinite(h.id) || !Number.isFinite(h.r) || !Number.isFinite(h.f) || !Number.isFinite(h.reading)) return null;
    if (typeof h.verdict !== 'string') return null;
    return {
      id: h.id,
      r: h.r,
      f: h.f,
      reading: h.reading,
      verdict: h.verdict,
      nominal: h.nominal === true,
      suggested: Number.isFinite(h.suggested) ? h.suggested : null,
      saved: h.saved === true
    };
  }

  function inBandValue(value, band) {
    var eps = 1e-9;
    return value >= band[0] - eps && value <= band[1] + eps;
  }

  function overlapOf(snap) {
    var lo = Math.max(snap.input_band[0], snap.output_band[0]);
    var hi = Math.min(snap.input_band[1], snap.output_band[1]);
    return { overlap: hi >= lo - 1e-9, lo: lo, hi: hi };
  }

  function physical(snap, f) {
    var x = f / snap.cutoff_hz;
    var mag = 1 / Math.sqrt(1 + x * x);
    var xc = 1 / (2 * Math.PI * f * snap.capacitance_f);
    var ratio = snap.output_vpp / snap.input_vpp;
    return {
      x: x,
      mag: mag,
      xc: xc,
      ratio: Number.isFinite(ratio) ? ratio : mag,
      inRms: snap.input_vpp / (2 * Math.sqrt(2)),
      delaySec: (Math.abs(snap.phase_deg) / 360) / f
    };
  }

  function fmtDelay(seconds) {
    if (!Number.isFinite(seconds)) return '\u2014';
    if (seconds < 0.001) return trimZeros((seconds * 1e6).toFixed(1)) + ' ' + SYM.micro + 's';
    return trimZeros((seconds * 1000).toFixed(2)) + ' ms';
  }

  /* ------------------------------------------------------------------ */
  /* State context                                                       */
  /* ------------------------------------------------------------------ */

  function buildContext(rawState) {
    var raw = rawState && typeof rawState === 'object' ? rawState : {};
    var status = (raw.status === 'ready' || raw.status === 'invalid' || raw.status === 'error') ? raw.status : 'loading';
    var r = Number.isFinite(raw.r) ? raw.r : null;
    var f = Number.isFinite(raw.f) ? raw.f : null;
    var probe = raw.probe === 'in' || raw.probe === 'out' ? raw.probe : null;
    var revision = Number.isFinite(raw.revision) ? raw.revision : 0;
    var resetId = Number.isFinite(raw.resetId) ? raw.resetId : 0;
    var busy = raw.busy === true;
    var active = raw.active === 'coach';

    var validSnap = isValidSnapshot(raw.snapshot) ? sanitizeSnapshot(raw.snapshot) : null;
    var matches = !!(validSnap && r !== null && f !== null &&
      validSnap.resistance_ohm === r && validSnap.frequency_hz === f);
    var fresh = status === 'ready' && matches;
    var stale = status === 'ready' && !fresh;
    var snap = fresh ? validSnap : null;
    var checkVerdict = !!(snap && snap.verdict !== 'preview' && snap.reading_vpp !== null &&
      CHECK_VERDICTS.indexOf(snap.verdict) !== -1);

    var kind = status;
    if (status === 'ready') {
      if (!fresh) kind = 'stale';
      else if (checkVerdict) kind = snap.verdict;
      else kind = 'preview';
    }

    var history = [];
    if (Array.isArray(raw.history)) {
      var limit = Math.min(raw.history.length, 50);
      for (var i = 0; i < limit; i++) {
        var entry = sanitizeHistoryEntry(raw.history[i]);
        if (entry) history.push(entry);
      }
    }

    var saved = false;
    if (checkVerdict) {
      for (var j = 0; j < history.length; j++) {
        var h = history[j];
        if (h.r === r && h.f === f && h.reading === snap.reading_vpp && h.verdict === snap.verdict) {
          saved = h.saved === true;
          break;
        }
      }
    }

    return {
      active: active,
      revision: revision,
      resetId: resetId,
      status: status,
      r: r,
      f: f,
      probe: probe,
      busy: busy,
      snapshot: snap,
      validSnapshot: validSnap,
      fresh: fresh,
      stale: stale,
      kind: kind,
      verdict: checkVerdict ? snap.verdict : null,
      reading: checkVerdict ? snap.reading_vpp : null,
      saved: saved,
      history: history,
      suggested: fresh && snap && Number.isFinite(snap.suggested_hz) ? snap.suggested_hz : null
    };
  }

  /* ------------------------------------------------------------------ */
  /* Actions                                                             */
  /* ------------------------------------------------------------------ */

  function makeSetCircuitAction(key, label, r, f, pendingText) {
    return {
      type: 'bridge',
      key: key,
      label: label,
      method: 'setCircuit',
      arg: { r: r, f: f },
      pendingText: pendingText
    };
  }

  function makeSetProbeAction(key, label, probe, pendingText) {
    return {
      type: 'bridge',
      key: key,
      label: label,
      method: 'setProbe',
      arg: probe,
      pendingText: pendingText
    };
  }

  function actionFocusKey(action) {
    return 'coach-action-' + String(action.key).replace(/[^a-zA-Z0-9_-]/g, '-');
  }

  function canUseSetCircuit(ctx) {
    return ctx.r !== null && ctx.r >= R_MIN && ctx.r <= R_MAX &&
      ctx.f !== null && ctx.f >= F_MIN && ctx.f <= F_MAX;
  }

  function suggestedAction(ctx) {
    if (!ctx.fresh || !ctx.snapshot) return null;
    var sug = ctx.snapshot.suggested_hz;
    if (!Number.isFinite(sug) || sug < F_MIN || sug > F_MAX) return null;
    if (!canUseSetCircuit(ctx)) return null;
    if (sug === ctx.f) return null;
    return makeSetCircuitAction('try-' + sug, 'Try ' + fmtHz(sug), ctx.r, sug,
      'Requested ' + fmtHz(sug) + '. Waiting for the workspace preview at ' + fmtOhm(ctx.r) + ' and ' + fmtHz(sug) + '.');
  }

  function nominalAction(ctx) {
    if (ctx.r === NOMINAL_R && ctx.f === NOMINAL_F) return null;
    return makeSetCircuitAction('nominal', 'Set nominal 1 k' + SYM.ohm + ' ' + SYM.mid + ' 1 kHz',
      NOMINAL_R, NOMINAL_F, 'Requested the nominal 1 k' + SYM.ohm + ' and 1 kHz setting. Waiting for the workspace preview.');
  }

  function probeCompareAction(ctx, labelWhenOut, labelWhenIn) {
    if (ctx.probe === 'out') {
      return makeSetProbeAction('probe-in', labelWhenOut || 'Compare IN probe', 'in',
        'Requested the IN probe highlight. Waiting for the workspace to confirm the probe.');
    }
    if (ctx.probe === 'in') {
      return makeSetProbeAction('probe-out', labelWhenIn || 'Switch probe to OUT', 'out',
        'Requested the OUT probe highlight. Waiting for the workspace to confirm the probe.');
    }
    return null;
  }

  function probeOutAction(ctx) {
    if (ctx.probe === 'out') return null;
    return makeSetProbeAction('probe-out', 'Select OUT probe', 'out',
      'Requested the OUT probe. Waiting for the workspace to confirm the probe.');
  }

  /* ------------------------------------------------------------------ */
  /* Guidance model                                                      */
  /* ------------------------------------------------------------------ */

  function buildConditions(ctx) {
    var parts = [];
    parts.push(ctx.r !== null ? fmtOhm(ctx.r) : 'R1 pending');
    parts.push(ctx.f !== null ? fmtHz(ctx.f) : 'frequency pending');
    parts.push(ctx.probe === 'in' ? 'probe IN' : (ctx.probe === 'out' ? 'probe OUT' : 'probe not selected'));
    if (ctx.saved) parts.push('Saved to lab log');
    return parts.join(' ' + SYM.mid + ' ');
  }

  function calcLinesFor(ctx) {
    if (!ctx.fresh || !ctx.snapshot) {
      return [
        'A matching preview is needed before worked numbers can be calculated.',
        'fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' R1 ' + SYM.mid + ' C1)',
        'x = f / fc',
        '|H| = 1 / ' + SYM.sqrt + '(1 + x' + '\u00b2' + ')',
        'Vout = Vin ' + SYM.mid + ' |H|',
        'Phase = -atan(x)',
        'Vrms = Vout / (2' + SYM.sqrt + '2), and bands = 0.95 to 1.05 ' + SYM.times + ' predicted voltage'
      ];
    }
    var s = ctx.snapshot;
    var p = physical(s, ctx.f);
    var lines = [
      'fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' R1 ' + SYM.mid + ' C1) = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' ' +
        fmtNumber(ctx.r) + ' ' + SYM.ohm + ' ' + SYM.mid + ' ' + fmtNF(s.capacitance_f) + ') = ' +
        fmtHzExact(s.cutoff_hz) + ' (' + SYM.approx + ' ' + fmtHz(s.cutoff_hz) + ')',
      'x = f / fc = ' + fmtHz(ctx.f) + ' / ' + fmtHz(s.cutoff_hz) + ' = ' + p.x.toFixed(3),
      '|H| = 1 / ' + SYM.sqrt + '(1 + x' + '\u00b2' + ') = 1 / ' + SYM.sqrt + '(1 + ' + p.x.toFixed(3) + '\u00b2) = ' + p.mag.toFixed(3),
      'Vout = Vin ' + SYM.mid + ' |H| = ' + s.input_vpp.toFixed(2) + ' Vpp ' + SYM.mid + ' ' + p.mag.toFixed(3) + ' = ' + s.output_vpp.toFixed(3) + ' Vpp',
      'Phase = -atan(x) = -atan(' + p.x.toFixed(3) + ') = ' + s.phase_deg.toFixed(1) + SYM.deg,
      'Gain = 20 ' + SYM.mid + ' log10(|H|) = ' + s.gain_db.toFixed(2) + ' dB',
      'IN band = 0.95 to 1.05 ' + SYM.times + ' ' + s.input_vpp.toFixed(2) + ' Vpp = ' + fmtBand(s.input_band),
      'OUT band = 0.95 to 1.05 ' + SYM.times + ' ' + s.output_vpp.toFixed(2) + ' Vpp = ' + fmtBand(s.output_band),
      'Vrms = Vout / (2' + SYM.sqrt + '2) = ' + s.output_vpp.toFixed(3) + ' / 2.828 = ' + s.rms_v.toFixed(3) + ' V rms'
    ];
    if (ctx.verdict && ctx.reading !== null) {
      var inIn = inBandValue(ctx.reading, s.input_band);
      var inOut = inBandValue(ctx.reading, s.output_band);
      lines.push('Reading ' + ctx.reading.toFixed(2) + ' Vpp: in IN band? ' + (inIn ? 'yes' : 'no') +
        '; in OUT band? ' + (inOut ? 'yes' : 'no') + ' ' + SYM.arrow + ' ' + VERDICT_LABEL[ctx.verdict]);
    }
    return lines;
  }

  function buildExplainLayer(ctx) {
    if (ctx.fresh && ctx.snapshot) {
      var s = ctx.snapshot;
      var p = physical(s, ctx.f);
      var extra = '';
      if (ctx.kind === 'inconclusive') {
        extra = ' Because the two bands overlap here, a value inside the overlap fits both nodes.';
      } else if (ctx.kind === 'possible_input') {
        extra = ' A value matching the IN band is compatible with the input, but it does not prove the probe is on the wrong node.';
      } else if (ctx.kind === 'consistent') {
        extra = ' Agreement is with the simulation, not proof of physical wiring.';
      } else if (ctx.kind === 'mismatch') {
        extra = ' The reading fits neither band, so check units and connections; the guide cannot identify a specific fault.';
      }
      return 'R1 and C1 form a frequency-dependent divider: R1 is in series and C1 shunts OUT to ground. At ' +
        fmtHz(ctx.f) + ' the cutoff is fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' R1 ' + SYM.mid + ' C1) = ' +
        fmtHz(s.cutoff_hz) + ', so x = f / fc = ' + p.x.toFixed(3) + ', |H| = 1 / ' + SYM.sqrt + '(1 + x' + '\u00b2' +
        ') = ' + p.mag.toFixed(3) + ' (Vout ' + fmtVolts(s.output_vpp) + ' Vpp, gain ' + fmtDb(s.gain_db) + ', phase ' +
        fmtPhase(s.phase_deg) + ') and the sine RMS is ' + fmtVolts(s.output_vpp) + ' / (2' + SYM.sqrt + '2) = ' +
        fmtVolts(s.rms_v) + ' V.' + extra + ' A bigger R1 increases the RC time constant, which lowers fc, raises x at the same frequency, reduces |H| and pushes the phase lag toward -90' + SYM.deg + '. Measure OUT across C1 with the probe tip at OUT and the ground clip on the 0 V reference; selecting IN or OUT only changes the highlighted trace, and a band match is compatibility, not proof of wiring.';
    }
    return 'R1 and C1 form a frequency-dependent divider: R1 is in series and C1 shunts OUT to ground. The cutoff is fc = 1 / (2' +
      SYM.pi + ' ' + SYM.mid + ' R1 ' + SYM.mid + ' C1) and the response is |H| = 1 / ' + SYM.sqrt + '(1 + (f / fc)' +
      '\u00b2' + ') with phase -atan(f / fc). A bigger R1 raises the RC time constant, lowers fc, reduces |H| at a fixed frequency and increases the phase lag toward -90' +
      SYM.deg + '. For a sine wave Vrms = Vpp / (2' + SYM.sqrt + '2); measure OUT across C1 with the probe tip at OUT and ground on the 0 V reference, remembering that selecting a probe only highlights a trace and a band match is never proof of physical wiring.';
  }

  function buildGuidance(ctx) {
    var kind = ctx.kind;
    var tone = 'neutral';
    var statusLabel = '';
    var observation = '';
    var explanation = '';
    var nextText = '';
    var actions = [];
    var hint = '';
    var overlap = false;
    var p = null;

    if (ctx.fresh && ctx.snapshot) {
      overlap = overlapOf(ctx.snapshot).overlap;
      p = physical(ctx.snapshot, ctx.f);
    }

    if (kind === 'loading') {
      statusLabel = 'Loading preview';
      tone = 'neutral';
      if (ctx.r !== null && ctx.f !== null) {
        observation = 'Waiting for the simulated preview at ' + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) + '.';
      } else {
        observation = 'Waiting for the simulated preview for the current settings.';
      }
      explanation = 'The guide analyzes only a snapshot that matches the current R1 and frequency, so it does not quote numbers while the preview is loading.';
      nextText = 'Wait for the preview to finish; you can still ask about general cutoff, gain, phase, RMS and probe relations in the meantime.';
      hint = 'Wait until the preview matches the current R1 and frequency before comparing a reading.';
    } else if (kind === 'error') {
      statusLabel = 'Preview unavailable';
      tone = 'error';
      if (ctx.r !== null && ctx.f !== null) {
        observation = 'The preview for ' + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) + ' could not be loaded, so no reading can be interpreted right now.';
      } else {
        observation = 'The preview could not be loaded, so no reading can be interpreted right now.';
      }
      explanation = 'The guide does not guess simulation values; without a current snapshot it only gives general RC relations and workspace steps.';
      nextText = 'Retry the preview in the workspace; the cutoff, gain, phase, RMS and probe explanations are still available in Ask.';
      hint = 'No current snapshot means no numeric verdict; retry the preview in the workspace.';
    } else if (kind === 'invalid') {
      statusLabel = 'Settings out of range';
      tone = 'error';
      var shown = [];
      if (ctx.r !== null) shown.push(fmtOhm(ctx.r));
      if (ctx.f !== null) shown.push(fmtHz(ctx.f));
      if (shown.length) {
        observation = 'The current setting (' + shown.join(' and ') + ') is outside the supported ranges, so there is no valid preview to interpret.';
      } else {
        observation = 'The current settings are outside the supported ranges (220\u20134700 ' + SYM.ohm + ' and 50\u20135000 Hz), so there is no valid preview to interpret.';
      }
      explanation = 'The guide only describes valid previews with R1 from 220 ' + SYM.ohm + ' to 4700 ' + SYM.ohm + ' and frequency from 50 Hz to 5000 Hz; it will not reuse an older result.';
      nextText = 'Set R1 and frequency within the supported ranges in the workspace, or return to the nominal 1 k' + SYM.ohm + ' and 1 kHz.';
      actions.push(nominalAction(ctx));
      hint = 'Valid ranges are 220\u20134700 ' + SYM.ohm + ' for R1 and 50\u20135000 Hz for frequency.';
    } else if (kind === 'stale') {
      statusLabel = ctx.busy ? 'Checking preview' : 'Updating preview';
      tone = 'neutral';
      if (ctx.r !== null && ctx.f !== null) {
        observation = (ctx.busy ? 'A workspace request is in progress at ' : 'The preview for ') + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) +
          (ctx.busy ? '; earlier numbers stay hidden until the matching snapshot arrives.' : ' is still updating, so earlier numbers are hidden until a matching snapshot arrives.');
      } else {
        observation = 'The preview is still updating for the current settings, so earlier numbers are hidden until a matching snapshot arrives.';
      }
      explanation = 'A snapshot is valid only for the exact R1 and frequency it was computed for; changing R1 changes the cutoff, gain and phase, so an older result cannot describe the new setting.';
      nextText = 'Wait for the workspace preview at the current settings to finish.';
      hint = 'Do not compare a reading until the preview matches the current R1 and frequency.';
    } else if (kind === 'preview') {
      statusLabel = overlap ? 'Preview ' + SYM.mid + ' bands overlap' : 'Preview ' + SYM.mid + ' no check yet';
      tone = overlap ? 'warn' : 'neutral';
      var s = ctx.snapshot;
      if (overlap) {
        observation = 'No check yet at ' + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) + ': the simulation predicts OUT = ' +
          fmtVolts(s.output_vpp) + ' Vpp (band ' + fmtBand(s.output_band) + ') against IN = ' + fmtVolts(s.input_vpp) +
          ' Vpp (band ' + fmtBand(s.input_band) + '), and the two bands overlap.';
      } else {
        observation = 'No check yet at ' + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) + ': the simulation predicts OUT = ' +
          fmtVolts(s.output_vpp) + ' Vpp (band ' + fmtBand(s.output_band) + ') against IN = ' + fmtVolts(s.input_vpp) +
          ' Vpp (band ' + fmtBand(s.input_band) + ').';
      }
      explanation = 'At ' + fmtHz(ctx.f) + ' the cutoff is ' + fmtHz(s.cutoff_hz) + ' (x = f / fc = ' + p.x.toFixed(3) +
        '), so the reactance Xc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' f ' + SYM.mid + ' C1) = ' + fmtOhm(p.xc) +
        ' divides the ' + fmtVolts(s.input_vpp) + ' Vpp input down to ' + fmtVolts(s.output_vpp) + ' Vpp with ' +
        fmtDb(s.gain_db) + ' gain and ' + fmtPhase(s.phase_deg) + ' phase.' +
        (overlap ? ' Because the bands overlap here, a reading inside the overlap would fit both nodes.' : '');
      if (ctx.probe === 'in') {
        nextText = 'Select the OUT probe across C1 to ground, then enter your measured OUT voltage in the workspace and press Check.';
        actions.push(probeOutAction(ctx));
      } else if (ctx.suggested !== null) {
        nextText = 'Try ' + fmtHz(ctx.suggested) + ' to separate the OUT band from the IN band, or enter your measured OUT voltage at the current setting and press Check.';
        actions.push(suggestedAction(ctx));
      } else {
        nextText = 'Enter your measured OUT voltage in the workspace and press Check to compare it with these bands.';
      }
      if (overlap) {
        hint = 'The IN band (' + fmtBand(s.input_band) + ') and OUT band (' + fmtBand(s.output_band) + ') overlap, so check which frequencies separate them before trusting a check.';
      } else {
        hint = 'Compare a reading with both bands: IN ' + fmtBand(s.input_band) + ' and OUT ' + fmtBand(s.output_band) + '.';
      }
    } else if (kind === 'inconclusive') {
      statusLabel = 'Fits both bands';
      tone = 'warn';
      var si = ctx.snapshot;
      var ov = overlapOf(si);
      observation = 'At ' + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) + ', your ' + fmtVpp(ctx.reading) +
        ' reading sits inside both the IN band (' + fmtBand(si.input_band) + ') and the OUT band (' + fmtBand(si.output_band) +
        '); the bands overlap, so this check cannot tell IN from OUT.';
      explanation = 'At ' + fmtHz(ctx.f) + ' the cutoff is ' + fmtHz(si.cutoff_hz) + ' (x = ' + p.x.toFixed(3) +
        '), so the reactance Xc = ' + fmtOhm(p.xc) + ' is much larger than R1 and the output stays at ' +
        fmtVolts(si.output_vpp) + ' Vpp with ' + fmtDb(si.gain_db) + ' gain and ' + fmtPhase(si.phase_deg) +
        ' phase. A reading in the overlap is ambiguous compatibility, not evidence of a wiring error.';
      if (ctx.suggested !== null) {
        nextText = 'Raise the frequency to ' + fmtHz(ctx.suggested) + ' to separate the OUT band from the IN band, then measure again.';
        actions.push(suggestedAction(ctx));
      } else {
        nextText = 'Change the frequency or resistor value in the workspace until the OUT band clears the IN band, then measure again.';
      }
      hint = 'Both bands overlap from ' + fmtVolts(ov.lo) + ' to ' + fmtVolts(ov.hi) + ' Vpp, which includes your ' + fmtVpp(ctx.reading) + ' reading.';
    } else if (kind === 'possible_input') {
      statusLabel = 'Possible input';
      tone = 'warn';
      var sp = ctx.snapshot;
      observation = 'At ' + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) + ', your ' + fmtVpp(ctx.reading) +
        ' reading is inside the IN band (' + fmtBand(sp.input_band) + ') and outside the OUT band (' + fmtBand(sp.output_band) +
        '), so it is compatible with the input rather than the simulated output.';
      explanation = 'At ' + fmtHz(ctx.f) + ' the cutoff is ' + fmtHz(sp.cutoff_hz) + ' (x = ' + p.x.toFixed(3) +
        '), so the reactance Xc = ' + fmtOhm(p.xc) + ' with R1 predicts ' + fmtVolts(sp.output_vpp) + ' Vpp at OUT (' +
        fmtDb(sp.gain_db) + ', ' + fmtPhase(sp.phase_deg) + '). A reading matching IN suggests checking where the probe is, but it does not prove the probe is on the wrong node.';
      if (ctx.probe === 'in') {
        nextText = 'The probe highlight is on IN; switch it back to OUT across C1 to ground and measure again.';
      } else {
        nextText = 'Check that the probe tip is at OUT across C1 with ground on 0 V, measure again, or compare the probe highlight between IN and OUT.';
      }
      actions.push(probeCompareAction(ctx, 'Compare IN probe', 'Switch probe to OUT'));
      hint = fmtVpp(ctx.reading) + ' fits the IN band (' + fmtBand(sp.input_band) + ') but not the OUT band (' + fmtBand(sp.output_band) + ').';
    } else if (kind === 'consistent') {
      statusLabel = 'Consistent with OUT';
      tone = 'ok';
      var sc = ctx.snapshot;
      observation = 'At ' + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) + ', your ' + fmtVpp(ctx.reading) +
        ' reading is inside the OUT band (' + fmtBand(sc.output_band) + ') and outside the IN band (' + fmtBand(sc.input_band) +
        '), so it agrees with the simulated output.';
      explanation = 'At ' + fmtHz(ctx.f) + ' the cutoff is ' + fmtHz(sc.cutoff_hz) + ' (x = ' + p.x.toFixed(3) +
        '), so the reactance Xc = ' + fmtOhm(p.xc) + ' with R1 gives ' + fmtVolts(sc.output_vpp) + ' Vpp at OUT, ' +
        fmtDb(sc.gain_db) + ' gain and ' + fmtPhase(sc.phase_deg) + ' phase. Agreement is with the simulation, not proof of physical wiring.';
      var isNominal = ctx.r === NOMINAL_R && ctx.f === NOMINAL_F;
      if (isNominal) {
        nextText = 'Use Save reading in the workspace to record this nominal result in the lab log.';
      } else {
        nextText = 'This agrees with OUT at a temporary setting; return to the nominal 1 k' + SYM.ohm + ' and 1 kHz to save a reading to the lab log.';
        actions.push(nominalAction(ctx));
      }
      hint = fmtVpp(ctx.reading) + ' falls in the OUT band (' + fmtBand(sc.output_band) + ') and misses the IN band (' + fmtBand(sc.input_band) + ').';
    } else if (kind === 'mismatch') {
      statusLabel = 'Outside both bands';
      tone = 'warn';
      var sm = ctx.snapshot;
      var lowest = Math.min(sm.input_band[0], sm.output_band[0]);
      var highest = Math.max(sm.input_band[1], sm.output_band[1]);
      var relation;
      if (ctx.reading < lowest) relation = 'below both the IN band (' + fmtBand(sm.input_band) + ') and the OUT band (' + fmtBand(sm.output_band) + ')';
      else if (ctx.reading > highest) relation = 'above both the IN band (' + fmtBand(sm.input_band) + ') and the OUT band (' + fmtBand(sm.output_band) + ')';
      else relation = 'between the two bands, outside both the IN band (' + fmtBand(sm.input_band) + ') and the OUT band (' + fmtBand(sm.output_band) + ')';
      observation = 'At ' + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) + ', your ' + fmtVpp(ctx.reading) + ' reading is ' + relation + ', so it is not compatible with either simulated node.';
      explanation = 'At ' + fmtHz(ctx.f) + ' the cutoff is ' + fmtHz(sm.cutoff_hz) + ' (x = ' + p.x.toFixed(3) + '); OUT is expected near ' +
        fmtVolts(sm.output_vpp) + ' Vpp (' + fmtDb(sm.gain_db) + ', ' + fmtPhase(sm.phase_deg) + ') and IN near ' +
        fmtVolts(sm.input_vpp) + ' Vpp. The reading fits neither range, which points to a unit or measurement mismatch, but the guide cannot identify a specific fault or prove a probe error.';
      var nominalMismatch = ctx.r === NOMINAL_R && ctx.f === NOMINAL_F;
      if (ctx.probe !== 'out') {
        nextText = 'Check that the value is in Vpp (not Vrms or peak) and select OUT across C1 to ground, then measure again.';
        actions.push(probeOutAction(ctx));
      } else if (!nominalMismatch) {
        nextText = 'Confirm the reading is in Vpp (not Vrms or peak), the probe is at OUT across C1 with ground on 0 V, and the amplitude and frequency match this setting, then measure again; or return to nominal.';
        actions.push(nominalAction(ctx));
      } else {
        nextText = 'Confirm the reading is in Vpp (not Vrms or peak), the probe is at OUT across C1 with ground on 0 V, and the drive is 2 Vpp at 1 kHz, then measure again.';
      }
      hint = fmtVpp(ctx.reading) + ' fits neither band at this setting: IN ' + fmtBand(sm.input_band) + ', OUT ' + fmtBand(sm.output_band) + '.';
    }

    actions = actions.filter(function (a) { return !!a; });

    var explainLayer = buildExplainLayer(ctx);
    var calcLines = calcLinesFor(ctx);
    var sentences = [observation, explanation, nextText];

    var signature = [
      kind, statusLabel, tone, ctx.r, ctx.f, ctx.probe, ctx.saved, ctx.busy, ctx.suggested,
      ctx.fresh ? [ctx.snapshot.cutoff_hz, ctx.snapshot.output_vpp, ctx.snapshot.output_band[0], ctx.snapshot.output_band[1],
        ctx.snapshot.input_band[0], ctx.snapshot.input_band[1], ctx.snapshot.reading_vpp, ctx.snapshot.verdict].join('|') : '',
      observation, explanation, nextText, hint, explainLayer, calcLines.join('|'),
      actions.map(function (a) { return a.key + ':' + a.label; }).join('|')
    ].join('\u0001');

    return {
      kind: kind,
      tone: tone,
      statusLabel: statusLabel,
      conditions: buildConditions(ctx),
      observation: observation,
      explanation: explanation,
      nextText: nextText,
      sentences: sentences,
      actions: actions,
      hint: hint,
      explain: explainLayer,
      calcLines: calcLines,
      signature: signature
    };
  }

  /* ------------------------------------------------------------------ */
  /* DOM helpers                                                         */
  /* ------------------------------------------------------------------ */

  function make(tag, className, text) {
    var el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined && text !== null) el.textContent = String(text);
    return el;
  }

  function prefersReducedMotion() {
    try {
      return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    } catch (error) {
      return false;
    }
  }

  function findFocusKey(container, key) {
    if (!container || !key) return null;
    var nodes = container.querySelectorAll('[data-focus-key]');
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].getAttribute('data-focus-key') === key) return nodes[i];
    }
    return null;
  }

  /* ------------------------------------------------------------------ */
  /* Mount                                                               */
  /* ------------------------------------------------------------------ */

  function mount(root, bridge) {
    if (!root || root.nodeType !== 1) {
      return {
        update: function () {},
        destroy: function () {}
      };
    }

    instanceCounter += 1;
    var uid = 's2coach' + instanceCounter;
    var doc = root.ownerDocument || document;
    var destroyed = false;
    var isActive = false;
    var ctx = buildContext(null);
    var lastGuidanceSignature = null;
    var guidanceAnim = null;
    var openLayer = null;
    var lastModel = null;
    var lastPublished = false;
    var bridgeNote = '';
    var pendingRequest = null;

    var el = {};
    var wrap = make('article', 's2-coach');
    wrap.setAttribute('data-s2', 'coach');
    wrap.setAttribute('data-active', 'false');
    wrap.setAttribute('data-kind', 'loading');
    wrap.setAttribute('data-tone', 'neutral');
    wrap.setAttribute('aria-label', 'Practice guide');
    wrap.setAttribute('inert', '');

    /* Header */
    var head = make('header', 's2-coach-head');
    var headTitle = make('div', 's2-coach-head-title');
    var mark = make('span', 's2-coach-mark');
    mark.setAttribute('aria-hidden', 'true');
    var title = make('h2', 's2-coach-title', 'Guide');
    var subtitle = make('span', 's2-coach-subtitle', 'Contextual practice guide');
    headTitle.appendChild(mark);
    headTitle.appendChild(title);
    headTitle.appendChild(subtitle);
    head.appendChild(headTitle);
    el.walkStart = make('button', 's2-coach-btn s2-coach-btn--quiet', 'Start walkthrough');
    el.walkStart.type = 'button';
    el.walkStart.setAttribute('data-coach', 'walkthrough-start');
    el.walkStart.hidden = true; /* enabled when walkthrough feature is mounted in phase 2 */
    head.appendChild(el.walkStart);
    wrap.appendChild(head);

    var layout = make('div', 's2-coach-layout');
    var main = make('section', 's2-coach-main');
    main.setAttribute('aria-label', 'Current guidance');
    layout.appendChild(main);

    /* Status row */
    var statusRow = make('div', 's2-coach-statusrow');
    el.status = make('span', 's2-coach-status', 'Loading preview');
    el.status.setAttribute('data-coach', 'status');
    el.status.setAttribute('role', 'status');
    el.status.setAttribute('aria-live', 'polite');
    el.conditions = make('span', 's2-coach-cond', '');
    el.conditions.setAttribute('data-coach', 'conditions');
    statusRow.appendChild(el.status);
    statusRow.appendChild(el.conditions);
    main.appendChild(statusRow);

    /* Guidance sentences */
    el.guidance = make('div', 's2-coach-guidance');
    el.guidance.setAttribute('data-coach', 'guidance');
    el.guidance.setAttribute('tabindex', '-1');
    el.obsP = make('p', 's2-coach-observation');
    el.obsSpan = make('span', 's2-coach-sentence');
    el.obsSpan.setAttribute('data-sentence', '0');
    el.obsP.appendChild(el.obsSpan);
    el.expP = make('p', 's2-coach-explanation');
    el.expSpan = make('span', 's2-coach-sentence');
    el.expSpan.setAttribute('data-sentence', '1');
    el.expP.appendChild(el.expSpan);
    el.nextP = make('p', 's2-coach-next');
    var nextLabel = make('span', 's2-coach-next-label', 'Next');
    el.nextSpan = make('span', 's2-coach-sentence');
    el.nextSpan.setAttribute('data-sentence', '2');
    el.nextP.appendChild(nextLabel);
    el.nextP.appendChild(el.nextSpan);
    el.guidance.appendChild(el.obsP);
    el.guidance.appendChild(el.expP);
    el.guidance.appendChild(el.nextP);
    main.appendChild(el.guidance);

    /* Guidance actions + bridge note */
    el.actions = make('div', 's2-coach-actions');
    el.actions.setAttribute('data-coach', 'guidance-actions');
    main.appendChild(el.actions);
    el.bridgeNote = make('p', 's2-coach-bridge-note', '');
    el.bridgeNote.setAttribute('data-coach', 'bridge-note');
    el.bridgeNote.setAttribute('role', 'status');
    el.bridgeNote.setAttribute('aria-live', 'polite');
    el.bridgeNote.hidden = true;
    main.appendChild(el.bridgeNote);

    /* Progressive layers */
    var layers = make('div', 's2-coach-layers');
    var layerTabs = make('div', 's2-coach-layer-tabs');
    layerTabs.setAttribute('role', 'group');
    layerTabs.setAttribute('aria-label', 'Explanation depth');
    el.layerButtons = {};
    var layerDefs = [
      { key: 'hint', label: 'Hint' },
      { key: 'explain', label: 'Explain' },
      { key: 'calc', label: 'Worked calculation' }
    ];
    layerDefs.forEach(function (def) {
      var btn = make('button', 's2-coach-layer-btn', def.label);
      btn.type = 'button';
      btn.setAttribute('data-layer', def.key);
      btn.setAttribute('data-coach', 'layer-' + def.key);
      btn.setAttribute('aria-expanded', 'false');
      btn.setAttribute('aria-controls', uid + '-layer-body');
      layerTabs.appendChild(btn);
      el.layerButtons[def.key] = btn;
    });
    layers.appendChild(layerTabs);
    el.layerBody = make('div', 's2-coach-layer-body');
    el.layerBody.id = uid + '-layer-body';
    el.layerBody.setAttribute('data-coach', 'layer-body');
    el.layerBody.setAttribute('role', 'region');
    el.layerBody.setAttribute('aria-label', 'Guide detail');
    el.layerBody.setAttribute('tabindex', '-1');
    el.layerBody.hidden = true;
    layers.appendChild(el.layerBody);
    main.appendChild(layers);

    wrap.appendChild(layout);
    root.appendChild(wrap);

    /* Listeners: only on owned elements */
    layerDefs.forEach(function (def) {
      el.layerButtons[def.key].addEventListener('click', function () {
        if (destroyed || !isActive) return;
        openLayer = openLayer === def.key ? null : def.key;
        renderLayers(true);
      });
    });

    function activeElement() {
      try { return doc.activeElement || null; } catch (error) { return null; }
    }

    function focusElement(node) {
      if (!node || destroyed || !isActive || typeof node.focus !== 'function') return;
      try { node.focus({ preventScroll: true }); } catch (error) { try { node.focus(); } catch (e2) {} }
    }

    function replaceChildrenKeepingFocus(container, nodes, fallback) {
      var active = activeElement();
      var hadFocus = !!(active && container.contains(active));
      var key = hadFocus && active.getAttribute ? active.getAttribute('data-focus-key') : null;
      while (container.firstChild) container.removeChild(container.firstChild);
      nodes.forEach(function (n) { if (n) container.appendChild(n); });
      if (hadFocus && isActive && !destroyed) {
        var target = key ? findFocusKey(container, key) : null;
        if (!target) target = fallback || null;
        focusElement(target);
      }
    }

    function setBridgeNote(text) {
      bridgeNote = text || '';
      el.bridgeNote.textContent = bridgeNote;
      el.bridgeNote.hidden = !bridgeNote;
    }

    function canBridge(method) {
      return !!(bridge && typeof bridge === 'object' && typeof bridge[method] === 'function');
    }

    function runAction(action, event) {
      if (destroyed || !isActive) return;
      if (event && typeof event.preventDefault === 'function') event.preventDefault();
      if (!action) return;
      if (action.type === 'internal') {
        runInternalAction(action.name);
        return;
      }
      if (action.type !== 'bridge') return;
      if (!canBridge(action.method)) {
        setBridgeNote('That workspace action is unavailable here. Nothing was changed.');
        return;
      }
      var accepted = false;
      try {
        if (action.method === 'setCircuit') {
          accepted = bridge.setCircuit({ r: action.arg.r, f: action.arg.f }) === true;
        } else if (action.method === 'setProbe') {
          accepted = bridge.setProbe(action.arg) === true;
        }
      } catch (error) {
        accepted = false;
      }
      if (accepted) {
        pendingRequest = {
          revision: ctx.revision,
          text: action.pendingText || ('Requested ' + action.label + '. Waiting for the workspace to confirm the new state.')
        };
        setBridgeNote(pendingRequest.text);
      } else {
        pendingRequest = null;
        setBridgeNote('The workspace did not accept that change. Nothing was altered; adjust the setting in the workspace and try again.');
      }
    }

    function runInternalAction(name) {
      /* Walkthrough internals are added in phase 2. */
      if (name) return;
    }

    function makeActionButton(action) {
      var btn = make('button', 's2-coach-btn s2-coach-btn--outline s2-coach-action', action.label);
      btn.type = 'button';
      btn.setAttribute('data-coach', 'action');
      btn.setAttribute('data-focus-key', actionFocusKey(action));
      btn.setAttribute('data-action-kind', action.type === 'bridge' ? action.method : 'internal');
      if (action.type === 'bridge' && !canBridge(action.method)) {
        btn.hidden = true;
        return btn;
      }
      if (action.title) btn.setAttribute('title', action.title);
      btn.addEventListener('click', function (event) { runAction(action, event); });
      return btn;
    }

    function renderActions(model) {
      var visible = (model.actions || []).filter(function (a) {
        return a.type !== 'bridge' || canBridge(a.method);
      });
      var buttons = visible.map(makeActionButton);
      replaceChildrenKeepingFocus(el.actions, buttons, el.guidance);
    }

    function renderGuidance(model, animate, modelChanged) {
      wrap.setAttribute('data-kind', model.kind);
      wrap.setAttribute('data-tone', model.tone);
      el.status.textContent = model.statusLabel;
      el.conditions.textContent = model.conditions;
      el.obsSpan.textContent = model.sentences[0];
      el.expSpan.textContent = model.sentences[1];
      el.nextSpan.textContent = model.sentences[2];
      renderActions(model);

      if (animate && modelChanged && !prefersReducedMotion()) {
        var hiddenDoc = false;
        try { hiddenDoc = !!doc.hidden; } catch (error) { hiddenDoc = false; }
        if (!hiddenDoc) {
          if (guidanceAnim) {
            try { guidanceAnim.cancel(); } catch (error) {}
            guidanceAnim = null;
          }
          try {
            var anim = el.guidance.animate(
              [{ opacity: 0.35, transform: 'translateY(3px)' }, { opacity: 1, transform: 'translateY(0px)' }],
              { duration: 160, easing: 'cubic-bezier(.2,.72,.22,1)' }
            );
            guidanceAnim = anim;
            anim.addEventListener('finish', function () { if (guidanceAnim === anim) guidanceAnim = null; });
            anim.addEventListener('cancel', function () { if (guidanceAnim === anim) guidanceAnim = null; });
          } catch (error) {
            guidanceAnim = null;
          }
        }
      }
    }

    function renderLayers(rebuildOnly) {
      if (!lastModel) return;
      layerDefs.forEach(function (def) {
        var btn = el.layerButtons[def.key];
        var pressed = openLayer === def.key;
        btn.setAttribute('aria-expanded', pressed ? 'true' : 'false');
        btn.classList.toggle('s2-coach-open', pressed);
      });
      if (!openLayer) {
        el.layerBody.hidden = true;
        while (el.layerBody.firstChild) el.layerBody.removeChild(el.layerBody.firstChild);
        return;
      }
      var titleText = openLayer === 'hint' ? 'Hint' : (openLayer === 'explain' ? 'Explain' : 'Worked calculation');
      var nodes = [];
      var heading = make('p', 's2-coach-layer-heading', titleText);
      nodes.push(heading);
      if (openLayer === 'hint') {
        nodes.push(make('p', 's2-coach-layer-text', lastModel.hint));
      } else if (openLayer === 'explain') {
        nodes.push(make('p', 's2-coach-layer-text', lastModel.explain));
      } else {
        var list = make('ol', 's2-coach-calc');
        lastModel.calcLines.forEach(function (line) {
          var li = make('li', 's2-coach-calc-line', line);
          list.appendChild(li);
        });
        nodes.push(list);
      }
      var hadFocus = !!(activeElement() && el.layerBody.contains(activeElement()));
      while (el.layerBody.firstChild) el.layerBody.removeChild(el.layerBody.firstChild);
      nodes.forEach(function (n) { el.layerBody.appendChild(n); });
      el.layerBody.hidden = false;
      if (rebuildOnly && hadFocus) focusElement(el.layerBody);
    }

    function cancelGuidanceAnim() {
      if (guidanceAnim) {
        try { guidanceAnim.cancel(); } catch (error) {}
        guidanceAnim = null;
      }
    }

    function addFocusGuards() {}

    function update(nextState) {
      if (destroyed) return;
      var wasActive = isActive;
      var nextCtx = buildContext(nextState);
      ctx = nextCtx;
      isActive = ctx.active;

      wrap.setAttribute('data-active', isActive ? 'true' : 'false');
      if (isActive) {
        wrap.removeAttribute('inert');
      } else {
        wrap.setAttribute('inert', '');
        cancelGuidanceAnim();
      }

      if (pendingRequest && ctx.revision !== pendingRequest.revision) {
        pendingRequest = null;
        setBridgeNote('');
      }

      var model = buildGuidance(ctx);
      var changed = lastGuidanceSignature !== null && model.signature !== lastGuidanceSignature;
      var shouldAnimate = wasActive && isActive && changed;
      lastGuidanceSignature = model.signature;
      lastModel = model;
      lastPublished = true;

      renderGuidance(model, shouldAnimate, changed);
      renderLayers(false);

      if (!isActive) cancelGuidanceAnim();
      /* Phase 2/3 hooks (ask, walkthrough, speech) are attached below. */
      if (typeof onAfterUpdate === 'function') onAfterUpdate(wasActive);
      void addFocusGuards;
    }

    var onAfterUpdate = null;

    function destroy() {
      if (destroyed) return;
      destroyed = true;
      isActive = false;
      cancelGuidanceAnim();
      if (typeof onBeforeDestroy === 'function') onBeforeDestroy();
      if (wrap.parentNode) wrap.parentNode.removeChild(wrap);
    }

    var onBeforeDestroy = null;

    /* Initial render */
    update(null);

    return {
      update: update,
      destroy: destroy
    };
  }

  window.ScopeCoach = Object.freeze({ mount: mount });
})();

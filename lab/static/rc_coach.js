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
    omega: '\u03c9',
    tau: '\u03c4',
    plusmn: '\u00b1',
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
  /* Ask engine: English-only gate, normalization, units, intents        */
  /* ------------------------------------------------------------------ */

  var STRONG_FOREIGN = [
    // Turkish (ASCII spellings; dotted letters are already caught as non-English)
    'neden', 'niye', 'nicin', 'nasil', 'nedir', 'hangi', 'hangisi', 'frekans', 'frekansi', 'direnc', 'direnci', 'direncin',
    'gerilim', 'gerilimi', 'gerilimin', 'kapasitor', 'kondansator', 'kapasitans', 'devre', 'devresi', 'devrede', 'cikis', 'giris',
    'olcum', 'olctum', 'hesapla', 'hesaplama', 'hesaplar', 'acikla', 'aciklar', 'goster', 'oldugunu', 'degisir', 'degisimi',
    'artar', 'azalir', 'buyuk', 'kucuk', 'sonda', 'toprak', 'anlat', 'anlatir', 'anlami', 'farki', 'arasindaki', 'dogru', 'yanlis',
    'voltaj', 'akim', 'sinyal', 'isaret', 'dalga', 'sabiti', 'empedans', 'reaktans', 'kazanc', 'kesim', 'degeri', 'verir', 'cikar',
    'duser', 'yukselir', 'turkce', 'cevap', 'ne demek', 'ne kadar', 'ne olur', 'ne yapar', 'neden olur', 'neden degisir',
    'neden artar', 'neden azalir', 'farki ne', 'farki nedir', 'arasindaki fark', 'nasil hesaplanir', 'ne ise yarar',
    // Spanish / Portuguese
    'por que', 'porque', 'frecuencia', 'frequencia', 'voltaje', 'tension', 'condensador', 'salida', 'saida', 'entrada', 'circuito',
    'tierra', 'sonda', 'mayor', 'grande', 'explica', 'explicame', 'calcula', 'muestra', 'cuanto', 'cual', 'cuales', 'donde',
    'diferencia', 'diferenca', 'cambia', 'aumenta', 'disminuye', 'senal', 'medida', 'resultado', 'significa', 'ocurre', 'funciona',
    'ganancia', 'ganho', 'formula', 'fase', 'corte', 'tensao', 'explica', 'explique', 'calcule', 'mostre', 'nao', 'acontece',
    'filtro', 'explicar', 'calcula', 'cambiar', 'significado', 'que es', 'que significa', 'o que e', 'cuanto vale', 'cual es',
    'como se', 'porque si', 'de la', 'en el', 'lo que',
    // French
    'pourquoi', 'combien', 'comment', 'quelle', 'quel', 'quelles', 'quels', 'frequence', 'condensateur', 'sortie', 'entree',
    'masse', 'sonde', 'explique', 'calcule', 'montre', 'avec', 'dans', 'mais', 'aussi', 'moins', 'tres', 'baisse', 'augmente',
    'diminue', 'raison', 'parce', 'filtre', 'est ce que', 'qu est ce', 'c est', 'plus grand', 'il y a', 'quelle est', 'quel est',
    // German
    'warum', 'wieso', 'weshalb', 'weswegen', 'welche', 'welcher', 'welches', 'welchen', 'frequenz', 'widerstand', 'spannung',
    'kondensator', 'ausgang', 'eingang', 'schaltung', 'groesser', 'grosser', 'kleiner', 'erklaere', 'berechne', 'zeige', 'nicht',
    'was ist', 'was passiert', 'was bedeutet', 'wie berechnet', 'wie gross', 'wie gros', 'wie andert', 'warum andert', 'warum wird',
    // Italian
    'perche', 'frequenza', 'resistenza', 'tensione', 'condensatore', 'uscita', 'ingresso', 'maggiore', 'minore', 'spiega',
    'calcola', 'mostra', 'della', 'delle', 'degli', 'cosa', 'differenza', 'diminuisce', 'segnale', 'misura', 'risultato',
    'succede', 'guadagno', 'taglio', 'che cosa', 'cosa succede', 'come si', 'quale', 'quali', 'aumenta',
    // Dutch
    'waarom', 'welke', 'frequentie', 'weerstand', 'spanning', 'condensator', 'uitgang', 'ingang', 'schakeling', 'groter',
    'kleiner', 'bereken', 'leg uit', 'laat zien', 'wat is', 'wat gebeurt', 'hoe groot', 'hoe werkt', 'waarom verandert',
    // Other common lab terms in major languages
    'widerstand', 'spannung', 'stroom', 'condensator', 'frekvens', 'spenning', 'motstand', 'kondensator'
  ];
  var WEAK_FOREIGN = [
    'como', 'que', 'es', 'son', 'esta', 'estan', 'del', 'para', 'una', 'uno', 'con', 'baja', 'sube', 'pasa', 'tension', 'mas',
    'muy', 'poco', 'hace', 'hay', 'valor', 'sobre', 'entre', 'corte', 'mit', 'fur', 'ein', 'eine', 'einen', 'einem', 'einer',
    'ist', 'sind', 'das', 'der', 'die', 'den', 'dem', 'des', 'und', 'auch', 'aber', 'wenn', 'dann', 'wird', 'werden', 'hat',
    'haben', 'kann', 'muss', 'sollte', 'nicht', 'met', 'voor', 'het', 'zijn', 'van', 'dat', 'non', 'con', 'una', 'che', 'sono',
    'est', 'sont', 'une', 'des', 'les', 'le', 'la', 'du', 'au', 'aux', 'cette', 'ces', 'masse', 'sonde', 'passe', 'pour',
    'come', 'mas', 'muy', 'pouco', 'tem', 'faz', 'valor', 'fase', 'forma', 'onde', 'solo', 'pero', 'tambien', 'cuando',
    'toujours', 'jamais', 'encore', 'alors', 'donc', 'selon', 'apres', 'avant', 'sans', 'sous', 'vers', 'chez'
  ];
  function buildMarkerSet(list) {
    const words = new Set(), phrases = [];
    list.forEach((item) => {
      if (item.indexOf(' ') !== -1) phrases.push(item);
      else words.add(item);
    });
    return { words, phrases };
  }
  const STRONG_SET = buildMarkerSet(STRONG_FOREIGN);
  const WEAK_SET = buildMarkerSet(WEAK_FOREIGN);
  const LANGUAGE_NAMES = 'turkish|turkce|spanish|espanol|french|francais|german|deutsch|portuguese|italian|russian|arabic|chinese|japanese|korean|dutch|persian|hindi|polish|swedish|norwegian';

  function matchMarkerSet(padded, set) {
    let hits = 0;
    const tokens = padded.trim() ? padded.trim().split(' ') : [];
    for (const token of tokens) {
      if (set.words.has(token)) hits += 1;
    }
    for (const phrase of set.phrases) {
      if (padded.indexOf(' ' + phrase + ' ') !== -1) hits += 1;
    }
    return hits;
  }

  function checkEnglishQuestion(raw) {
    const text = String(raw == null ? '' : raw);
    const lower = text.toLowerCase();
    if (new RegExp('\\b(in|to|into)\\s+(' + LANGUAGE_NAMES + ')\\b').test(lower) ||
        new RegExp('\\b(answer|reply|respond|explain|say|write|translate)\\b[^.!?]{0,60}\\b(' + LANGUAGE_NAMES + ')\\b').test(lower)) {
      return { ok: false, reason: 'language-request' };
    }
    const stripped = text
      .replace(/[\u00b5\u03bc\u03a9\u03c9\u03c0\u03c4\u00b0\u00b1\u00d7\u00f7\u2013\u2014\u2212\u2018\u2019\u201c\u201d\u2026\u00b2\u00b3\u00b7\u2192\u2248\u221a\u00bd\u00bc\u00be]/g, ' ')
      .replace(/[\u200b-\u200d\ufeff\u2060]/g, '');
    if (/[\u0370-\u03ff\u0400-\u052f\u0590-\u06ff\u0600-\u06ff\u0900-\u097f\u0e00-\u0e7f\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]/.test(stripped)) {
      return { ok: false, reason: 'non-latin-script' };
    }
    if (/[\u00c0-\u024f]/.test(stripped)) {
      // Accented Latin letters (Turkish, Spanish, French, German, etc.) are not English questions.
      return { ok: false, reason: 'non-english-characters' };
    }
    const folded = lower
      .replace(/[^a-z0-9' ]+/g, ' ')
      .replace(/'/g, ' ')
      .replace(/\s+/g, ' ');
    const padded = ' ' + folded.trim() + ' ';
    const strongHits = matchMarkerSet(padded, STRONG_SET);
    if (strongHits > 0) return { ok: false, reason: 'non-english-words' };
    const weakHits = matchMarkerSet(padded, WEAK_SET);
    if (weakHits >= 2) {
      // Two distinct non-English function words with no English question frame.
      const hasEnglishFrame = /\b(what|why|how|which|where|when|does|do|is|are|the|of|with|between|versus|vs|at|and)\b/.test(padded);
      if (!hasEnglishFrame || weakHits >= 3) return { ok: false, reason: 'non-english-words' };
    }
    return { ok: true };
  }

  function normalizeQuery(raw) {
    let s = String(raw == null ? '' : raw);
    try { s = s.normalize('NFKC'); } catch (error) {}
    s = s.replace(/[\u200b-\u200d\ufeff\u2060]/g, '');
    s = s.replace(/[\u0000-\u001f\u007f]/g, ' ');
    s = s.replace(/[\u2018\u2019\u201a\u201b\u2032]/g, "'").replace(/[\u201c\u201d\u201e\u201f\u2033]/g, '"');
    s = s.replace(/[\u2013\u2014\u2212]/g, '-').replace(/[\u00d7\u2715\u2716]/g, ' x ').replace(/\u00f7/g, ' / ');
    s = s.replace(/[\u00b5\u03bc]/g, 'u');
    s = s.replace(/\u03a9/g, 'ohm').replace(/\u03c9/g, 'ohm');
    s = s.replace(/\u00b0/g, ' degrees ');
    s = s.replace(/\u00a0/g, ' ');
    s = s.toLowerCase();
    s = s.replace(/\bwhat's\b/g, 'what is').replace(/\bwhats\b/g, 'what is').replace(/\bwhy's\b/g, 'why is').replace(/\bwhys\b/g, 'why is')
      .replace(/\bhow's\b/g, 'how is').replace(/\bhows\b/g, 'how is').replace(/\bwhere's\b/g, 'where is')
      .replace(/\bthat's\b/g, 'that is').replace(/\bit's\b/g, 'it is').replace(/\bthere's\b/g, 'there is')
      .replace(/\bdon't\b/g, 'do not').replace(/\bdoesn't\b/g, 'does not').replace(/\bdidn't\b/g, 'did not')
      .replace(/\bisn't\b/g, 'is not').replace(/\baren't\b/g, 'are not').replace(/\bwasn't\b/g, 'was not')
      .replace(/\bweren't\b/g, 'were not').replace(/\bcan't\b/g, 'cannot').replace(/\bwon't\b/g, 'will not')
      .replace(/\bshouldn't\b/g, 'should not').replace(/\bwouldn't\b/g, 'would not').replace(/\bcouldn't\b/g, 'could not')
      .replace(/\bi'm\b/g, 'i am').replace(/\bdont\b/g, 'do not').replace(/\bdoesnt\b/g, 'does not').replace(/\bisnt\b/g, 'is not');
    s = s.replace(/[\u2018\u2019\u201a\u201b\u2032]/g, "'").replace(/[\u201c\u201d\u201e\u201f\u2033]/g, '"');
    s = s.replace(/[?!,;:"()\[\]{}]/g, ' ');
    s = s.replace(/'/g, '');
    s = s.replace(/\s+/g, ' ').trim();
    return s;
  }

  function extractQuantities(q) {
    const out = { resistances: [], frequencies: [], voltages: [], capacitances: [], percents: [] };
    function pushUnique(list, item, keyFn) {
      const key = keyFn(item);
      if (!list.some((x) => keyFn(x) === key)) list.push(item);
    }
    let m;
    const combo = /\b(\d+)\s*k\s*(\d)\b/g;
    while ((m = combo.exec(q))) {
      pushUnique(out.resistances, { value: Number(m[1]) * 1000 + Number(m[2]) * 100, raw: m[0], unit: 'ohm' }, (x) => String(x.value));
    }
    const ohmRe = /(\d+(?:\.\d+)?)\s*(kilo|k)?\s*ohms?\b/g;
    while ((m = ohmRe.exec(q))) {
      const value = Number(m[1]) * (m[2] ? 1000 : 1);
      if (Number.isFinite(value)) pushUnique(out.resistances, { value, raw: m[0], unit: 'ohm' }, (x) => String(x.value));
    }
    const kRe = /(?:^|\s)(\d+(?:\.\d+)?)\s*k\b(?!\s*(?:hz|hertz|v|ohm|ohms|f|w))/g;
    while ((m = kRe.exec(q))) {
      const value = Number(m[1]) * 1000;
      if (Number.isFinite(value) && !/\bkilo(config|watt)/.test(m[0])) pushUnique(out.resistances, { value, raw: m[0].trim(), unit: 'ohm' }, (x) => String(x.value));
    }
    const namedR = /\b(?:r1?|resistance|resistor)\s*(?:=|is|of|to|at|be)?\s*(\d+(?:\.\d+)?)\b(?!\s*(?:hz|khz|v|vpp|vrms|nf|uf|pf|%|degrees?))/g;
    while ((m = namedR.exec(q))) {
      const value = Number(m[1]);
      if (Number.isFinite(value) && value >= 100) pushUnique(out.resistances, { value, raw: m[0], unit: 'ohm' }, (x) => String(x.value));
    }
    const hzRe = /(\d+(?:\.\d+)?)\s*(kilo|k)?\s*(?:hz|hertz)\b/g;
    while ((m = hzRe.exec(q))) {
      const value = Number(m[1]) * (m[2] ? 1000 : 1);
      if (Number.isFinite(value)) pushUnique(out.frequencies, { value, raw: m[0], unit: 'hz' }, (x) => String(x.value));
    }
    const namedF = /\b(?:frequency|freq)\s*(?:=|is|of|to|at|be)?\s*(\d+(?:\.\d+)?)\s*(k)?\b(?!\s*(?:hz|v|ohm|%))/g;
    while ((m = namedF.exec(q))) {
      const value = Number(m[1]) * (m[2] ? 1000 : 1);
      if (Number.isFinite(value)) pushUnique(out.frequencies, { value, raw: m[0], unit: 'hz' }, (x) => String(x.value));
    }
    const vRe = /(\d+(?:\.\d+)?)\s*(m)?\s*(vpp|vrms|vp|volts?|v)\b/g;
    while ((m = vRe.exec(q))) {
      const factor = m[2] ? 1e-3 : 1;
      let unit = m[3];
      const after = q.slice(vRe.lastIndex, vRe.lastIndex + 16);
      if (/^\s*(rms|root mean square)\b/.test(after)) unit = 'vrms';
      else if (/^\s*(peak to peak|peak-to-peak|pp)\b/.test(after)) unit = 'vpp';
      else if (unit === 'volts' || unit === 'volt') unit = 'v';
      else if (unit === 'vp') unit = 'vpeak';
      const value = Number(m[1]) * factor;
      if (Number.isFinite(value)) pushUnique(out.voltages, { value, raw: m[0], unit }, (x) => x.value + ':' + x.unit);
    }
    const capRe = /(\d+(?:\.\d+)?)\s*(n|u|micro|nano|p|pico)?\s*f\b/g;
    while ((m = capRe.exec(q))) {
      const prefix = m[2] || '';
      const mult = prefix === 'n' || prefix === 'nano' ? 1e-9 : (prefix === 'u' || prefix === 'micro' ? 1e-6 : (prefix === 'p' || prefix === 'pico' ? 1e-12 : 1));
      const farads = Number(m[1]) * mult;
      if (Number.isFinite(farads) && farads < 1e-2) {
        const unit = prefix ? (prefix[0] === 'n' ? 'nf' : (prefix[0] === 'u' ? 'uf' : 'pf')) : 'f';
        pushUnique(out.capacitances, { value: farads, raw: m[0], unit }, (x) => x.raw);
      }
    }
    const pctRe = /(\d+(?:\.\d+)?)\s*%/g;
    while ((m = pctRe.exec(q))) {
      pushUnique(out.percents, { value: Number(m[1]), raw: m[0] }, (x) => String(x.value));
    }
    return out;
  }

  function hasAny(q, list) {
    for (const re of list) if (re.test(q)) return true;
    return false;
  }

  var TOPIC_PRIORITY = {
    observation: 92, bigger_r: 84, cutoff: 76, gain: 70, phase: 64, rms_vpp: 66, probe: 60, ground: 58,
    bands: 62, time_constant: 52, units: 56, frequency_effect: 57, basics: 42, save_scope: 36, walkthrough: 32
  };

  function detectTopics(q, quantities) {
    const scores = {};
    function add(name, score) {
      if (score > 0) scores[name] = Math.max(scores[name] || 0, score);
    }
    const unitOnly = /\b(convert|conversion|how many (ohms?|kilo ?ohms?|volts?|millivolts?|hertz|khz|nf|uf))\b/.test(q) && !/\b(change|affect|why|how does|what happens|if i)\b/.test(q);
    const unitWords = /\b(units?|what unit|which unit|convert|conversion)\b/.test(q);

    // Observation / meaning of the current check
    if (hasAny(q, [
      /\bwhat (did|do|have) i (just )?(measure|measured|read|get|got|see|seen|check|checked|find)\b/,
      /\bwhat am i (looking at|seeing|measuring|reading)\b/,
      /\bwhat (does|do) (my|this|the|that) (reading|result|measurement|check|verdict|feedback|answer|value) (mean|say|show|tell|indicate)\b/,
      /\b(what|how) (is|about) (my|the) (reading|result|measurement|check|verdict|feedback)\b/,
      /\b(did|do) i (get it right|get it correct|pass|measure (it )?correctly|do it right|check (it )?correctly|get it|measure right)\b/,
      /\bis (my|the) (reading|answer|result|measurement|value|check) (right|correct|good|ok|okay|valid|consistent|wrong|inconclusive|ambiguous)\b/,
      /\bwhat happened\b/,
      /\bexplain (the|my|this) (result|reading|check|verdict|feedback|outcome)\b/,
      /\bhow (does|did) (my|the) (reading|result|measurement) (look|compare|fit|measure up)\b/,
      /\bsummar(y|ise|ize)\b/,
      /\bwhat is the (verdict|result|status|check)\b/,
      /\bwhat (does|do) (this|it|that) mean\b/,
      /\bshould i (trust|believe|save) (it|this|the result|the reading)\b/,
      /\bwhat do (you|i) (see|make of)\b/,
      /\bwhat does (the|my) check say\b/,
      /\bdoes (my|the|this) .{0,24}\b(reading|result|measurement|value|answer|check) (make sense|look (right|good|ok|okay|correct|reasonable)|seem (right|correct|reasonable))\b/,
      /\b(my|the) .{0,24}\b(reading|result|measurement|value) (makes sense|looks right|looks good|seems right|seems correct)\b/
    ])) add('observation', 3);

    // Bigger / smaller R and hypothetical resistance values
    const rWord = /\b(r1?|resistance|resistor|ohms?|kohm|kilo ?ohm)\b/.test(q);
    const rChange = /\b(bigger|larger|higher|increase[sd]?|increasing|raise[sd]?|raising|double[sd]?|doubling|more|less|smaller|lower|decrease[sd]?|decreasing|reduce[sd]?|reducing|change[sd]?|changing|affect[sd]?|affects?|effect|effects|impact|impacts|matter|matters|depend[sd]?|dependence|role|do|does)\b/.test(q);
    if (((rWord && (rChange || /\b(why|how|what|explain|happen|happens)\b/.test(q))) ||
         (quantities.resistances.length > 0 && /\b(what if|what happens|if i|use|try|set|with|at|change|why|how|cutoff|fc|phase|gain|output|bigger|smaller|larger|higher|lower|increase|decrease|raise|reduce)\b/.test(q))) &&
        !(unitOnly || (unitWords && !rChange && !/\b(why|how)\b/.test(q)))) {
      add('bigger_r', 2 + (/\bwhy\b/.test(q) ? 1 : 0));
    }

    // Cutoff / corner / -3 dB
    if (hasAny(q, [
      /\bcut ?off\b/, /\bcorner\b/, /\bfc\b/, /-3\s*db\b/, /\b3\s*db\b/, /\bminus 3\s*db\b/, /\bhalf[- ]power\b/,
      /\bbreak frequency\b/, /\bwhere (does|do|is) (the )?(output|gain|response|filter).*(drop|fall|start|half|3 ?db)\b/,
      /\bhow (do|can|to|would) (i|you|we)? ?(find|calculate|compute|get) (the )?(cutoff|corner|fc)\b/,
      /\bwhat.*\b(cutoff|corner)\b/, /\bwhy.*\b(cutoff|corner)\b/
    ])) add('cutoff', 3);

    // Gain / attenuation / dB
    if (hasAny(q, [
      /\bgain\b/, /\bdb\b/, /\bdecibels?\b/, /\battenuat\w*/, /\bmagnitude\b/, /\btransfer function\b/,
      /\bvoltage divider\b/, /\bamplitude ratio\b/, /\bhow much.*(smaller|drop|attenuat|reduce|lose)\b/,
      /\bwhy (is|does) (the )?(output|signal|voltage|vout|it) (smaller|lower|less|drop|fall|decrease|weaker|shrink)\b/,
      /\bwhy (is|does) (the )?output.*(not|less|smaller|lower)\b/,
      /\bhow (is|does|do).*(gain|attenuat|db)\b/, /\bwhat does -?\d+(\.\d+)? ?db mean\b/,
      /\bwhy (does|do|is) (the )?(filter|circuit).*(reduce|attenuate)\b/
    ])) add('gain', 3);

    // Phase / lag / lead / delay
    if (hasAny(q, [
      /\bphase\b/, /\bwhy.*\blag\w*\b/, /\b(lag|lags|lagging)\b/, /\b(out|output|signal|it|voltage)\b.*\b(lead|leads|leading)\b/,
      /\blead or lag\b/, /\bout of phase\b/, /\bin phase\b/, /\bdelay\b/, /\bphase shift\b/, /\bshift\b/
    ])) add('phase', 3);

    // RMS versus Vpp
    if (hasAny(q, [
      /\brms\b/, /\bvrms\b/, /\broot mean square\b/, /\bvpp\b.*\b(rms|vrms)\b/, /\b(rms|vrms)\b.*\bvpp\b/,
      /\bpeak[- ]to[- ]peak\b/, /\bwhat (is|does) (a )?(vpp|peak to peak|vrms|rms)\b/, /\b(vpp|vrms|rms|peak to peak)\b.*\b(mean|stand for)\b/,
      /\b(rms|vpp)\b.*\b(versus|vs|difference|different|relation|relationship|convert|conversion|same|equal)\b/,
      /\b(versus|vs|difference|different|relation|relationship|convert|conversion|between)\b.*\b(rms|vpp|vrms|peak to peak)\b/,
      /\b(same|equal|equivalent|interchangeable)\b[^?]*\b(vpp|vrms|rms|volts?|v)\b/,
      /\bwhy is (the )?rms\b/
    ])) add('rms_vpp', 3);

    // Probe selection / measurement point
    if (hasAny(q, [
      /\bprobe\b/, /\bchannel\b/, /\bwhich (node|point|test point|signal|trace|waveform)\b/,
      /\b(in|out|input|output) or (in|out|input|output)\b/, /\bmeasure (at|on|across) (in|out|input|output|c1|the)\b/,
      /\bwhere (do|should|does|must|to) (i )?(put|place|connect|attach|touch|measure|use)\b(?!.*\bground\b)/,
      /\bpossible_input\b/, /\bpossible input\b/, /\bshould i (use|select|pick|switch|choose) (the )?(in|out|input|output|probe)\b/,
      /\bcompare (the )?input\b/, /\bwhich probe\b/, /\bwhere.*\bprobe\b/
    ])) add('probe', 3);

    // Ground / reference
    if (hasAny(q, [
      /\bground\b/, /\bgnd\b/, /\bearth\b/, /\b0 ?v\b/, /\bzero volts?\b/, /\breference node\b/, /\breference\b/,
      /\bblack (clip|lead|probe)\b/, /\bcircuit common\b/, /\bcommon reference\b/, /\bwhere.*(clip|lead|reference)\b/
    ])) add('ground', 3);

    // Bands / verdicts / tolerance / proof
    if (hasAny(q, [
      /\boverlap\w*\b/, /\bambiguous\w*\b/, /\binconclusive\b/, /\bboth bands?\b/, /\bfits? both\b/, /\bfit both\b/,
      /\bpossible_input\b/, /\bpossible input\b/, /\bcompatib\w*\b/, /\btolerance\b/, /\b5 ?%\b/, /\bpercent\b/,
      /\bbands?\b/, /\branges?\b/, /\b(inside|in|outside) both\b/, /\bprove\b/, /\bproven\b/, /\bproof\b/,
      /\b(mismatch|consistent|inconclusive|possible input|possible_input)\b.*\bmean\b/,
      /\bwhy.*\b(my|the) (reading|value|result).*(fit|fall|sit|inside|in) both\b/,
      /\bwhy.*\b(overlap|ambiguous|inconclusive|bands?)\b/, /\bwhat.*\b(bands?|ranges?|tolerance)\b/
    ])) add('bands', 3);

    // Time constant
    if (hasAny(q, [/\btime constant\b/, /\btau\b/, /\brc time\b/, /\bcharging time\b/, /\bhow long.*(charge|settle)\b/])) add('time_constant', 4);

    // Units and conversions
    if (hasAny(q, [
      /\bunits?\b/, /\bwhat unit\b/, /\bwhich unit\b/, /\bconvert\b/, /\bconversion\b/,
      /\bhow many (volts?|mv|millivolts?|ohms?|kilo ?ohms?|hertz|khz|nf|uf)\b/,
      /\b(vpp|vrms|rms|peak to peak)\b.*\b(to|in|into|as)\b.*\b(vrms|rms|vpp|volts?|v)\b/,
      /\bwhat does (vpp|vrms|rms|db|hz|ohm|kohm) stand for\b/,
      /\bis (that|it|this) in (volts?|vpp|vrms|hz|khz|ohms?|db|degrees?)\b/
    ])) add('units', 2);

    // Frequency dependence
    if (hasAny(q, [
      /\b(higher|lower|increase|increasing|decrease|decreasing|raise|raising|reduce|reducing|change|changing|sweep|sweeping|vary|varying|effect|affect|impact|depend|dependence|matter|happens?|drop|falls?)\b[^?]{0,70}\b(frequency|freq|hz|khz|hertz)\b/,
      /\b(frequency|freq|hz|khz|hertz)\b[^?]{0,90}\b(higher|lower|increase|decrease|raise|reduce|change|sweep|vary|effect|affect|matter|drop|fall|happen|why|how|compare|difference|vs|versus)\b/,
      /\b(100|200|1000|2000|5000) ?hz\b[^?]*\b(100|200|1000|2000|5000|1k|2k|5k) ?(hz|khz)\b/,
      /\b(low|high) (frequency|frequencies|freq)\b/, /\bwhy does (the )?(output|it|signal|voltage).*(drop|fall|decrease|shrink).*(frequency|hz)\b/,
      /\bwhat happens if i (increase|decrease|raise|lower|change) (the )?(frequency|freq)\b/
    ])) add('frequency_effect', 3);
    if (!scores.frequency_effect && quantities.frequencies && quantities.frequencies.length >= 2 &&
        /\b(difference|compare|versus|vs|between|higher|lower|change|affect|happen|why|how)\b/.test(q)) {
      add('frequency_effect', 3);
    }

    // Circuit basics
    if (hasAny(q, [
      /\bwhat does (this|the|an?)? ?(circuit|filter|rc|lab|low ?pass).*do\b/, /\bhow does (this|the|an?)? ?(circuit|filter|rc|low ?pass).*work\b/,
      /\bwhat is (a |an |this )?(rc|low ?pass|rc low ?pass|rc filter|low ?pass filter)\b/, /\bwhy is it called (a )?low ?pass\b/,
      /\bwhat does c1 do\b/, /\bwhy (is )?(the )?capacitor\b/, /\bhow does (a |the )?capacitor work\b/,
      /\bwhat is (the )?capacitor('s)? (role|job|doing|for)\b/, /\bcapacitor (role|job|function)\b/,
      /\bwhat is (the )?(purpose|role) of (this|the) (circuit|filter|c1|capacitor)\b/, /\bexplain (this|the) (circuit|filter|lab)\b/,
      /\bwhat is this lab about\b/
    ])) add('basics', 2);

    // Saving / grading scope
    if (hasAny(q, [/\bsave[sd]?\b/, /\bgrad(e|ed|ing)\b/, /\bscores?\b/, /\blab log\b/, /\bpermanent(ly)?\b/, /\bauto[- ]?save\b/, /\bsubmit(ted)?\b/, /\brecorded?\b/])) add('save_scope', 2);

    // Guided walkthrough / help
    if (hasAny(q, [
      /\bwalk ?through\b/, /\bwalk me through\b/, /\bguide me\b/, /\bstep by step\b/,
      /\bwhat (should|do) i do( next)?\b/, /\bwhat is next\b/, /\bnext step\b/,
      /\bhow (do|can|should) i (start|use|begin|practice|explore|get started)\b/, /^help\b/, /\bhelp me (get started|use|practice)\b/,
      /\bshow me how\b/, /\bwhere do i start\b/, /\bteach me\b/, /\bstart (the )?(guide|walkthrough|tour)\b/,
      /\bhow does (this|the) (guide|panel|tool|tutor) work\b/, /\bhow do i use this\b/
    ])) add('walkthrough', 2);

    // Remove redundant overlaps that make a focused question noisy.
    const explicitFrequencyWord = /\b(frequency|freq|hz|khz|hertz)\b/.test(q);
    if (scores.gain && scores.frequency_effect && explicitFrequencyWord && !/\b(gain|db|decibel|attenuat|transfer function|voltage divider)\b/.test(q)) {
      delete scores.gain;
    }
    if (scores.rms_vpp && scores.units && !/\b(convert|conversion|how many|units?|what unit|which unit)\b/.test(q)) {
      delete scores.units;
    }
    if (scores.observation && scores.walkthrough && /\bwhat should i do next\b/.test(q)) {
      delete scores.walkthrough;
    }

    let topics = Object.keys(scores).sort((a, b) => (scores[b] - scores[a]) || (TOPIC_PRIORITY[b] - TOPIC_PRIORITY[a]));
    if (!topics.length) {
      const isWhy = /^(and |but |so )?(why|why so|why is that|why is it|why does that happen|why does this happen|why does it|why do they|why not|why though|but why|why exactly|why is that so|how come|how so|how is that|how does that happen|explain|explain that|explain this|explain it|can you explain|can you explain that|can you explain it|please explain|more|more detail|more explanation|tell me more|elaborate|go on|what do you mean|what do you mean by that)\s*$/.test(q);
      const shortWhy = /^(and |but |so )?why\b/.test(q) &&
        q.split(/\s+/).length <= 6 &&
        !/\b(cutoff|gain|phase|rms|vpp|probe|ground|band|bands|overlap|resistance|resistor|capacitor|filter|output|input|attenuat|lag|lead|db|hz|khz|ohm|r1|frequency|save|grade|unit|units|work|mean)\b/.test(q);
      if (isWhy || shortWhy) return { topics: [], followUp: true };
      return { topics: [], followUp: false };
    }
    // "what did I just measure" style questions should not also pull in unrelated generic topics.
    if (topics[0] === 'observation' && /\b(did i|do i|my reading|my result|my answer|the result|the check|this mean|just measure)\b/.test(q)) {
      topics = ['observation'];
    }
    return { topics: topics.slice(0, 3), followUp: false };
  }

  /* --------------------------- answer builders --------------------------- */

  function verdictPhrase(v) {
    switch (v) {
      case 'inconclusive': return 'inconclusive (inside both bands)';
      case 'possible_input': return 'possible_input (inside the IN band only)';
      case 'consistent': return 'consistent (inside the OUT band only)';
      case 'mismatch': return 'mismatch (outside both bands)';
      default: return 'preview (no check yet)';
    }
  }

  function stateLine(ctx) {
    if (ctx.fresh && ctx.snapshot) {
      const s = ctx.snapshot;
      let line = 'Current preview at ' + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) + ': fc = ' + fmtHz(s.cutoff_hz) +
        ', OUT = ' + fmtVolts(s.output_vpp) + ' Vpp (band ' + fmtBand(s.output_band) + '), IN = ' + fmtVolts(s.input_vpp) +
        ' Vpp (band ' + fmtBand(s.input_band) + '), gain ' + fmtDb(s.gain_db) + ', phase ' + fmtPhase(s.phase_deg) +
        ', RMS ' + fmtVolts(s.rms_v) + ' V rms.';
      if (ctx.verdict) line += ' Your ' + fmtVpp(ctx.reading) + ' reading is classified as ' + verdictPhrase(ctx.verdict) + '.';
      return line;
    }
    if (ctx.r !== null && ctx.f !== null) {
      return 'The preview is not matching ' + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) + ' right now, so I will not quote simulation numbers for this setting; the relations below still apply.';
    }
    return 'The preview is not ready for the current setting, so I will not quote simulation numbers; the relations below still apply.';
  }

  function calcSummary(ctx) {
    if (!ctx.fresh || !ctx.snapshot) return null;
    const s = ctx.snapshot;
    const p = physical(s, ctx.f);
    return 'fc = ' + fmtHz(s.cutoff_hz) + ', x = ' + p.x.toFixed(3) + ', |H| = ' + p.mag.toFixed(3) + ', Vout = ' + fmtVolts(s.output_vpp) +
      ' Vpp, phase = ' + fmtPhase(s.phase_deg) + ', and Vrms = ' + fmtVolts(s.output_vpp) + ' / (2' + SYM.sqrt + '2) = ' + fmtVolts(s.rms_v) + ' V.';
  }

  function resistanceFromQuestion(quantities) {
    const list = quantities.resistances || [];
    for (const item of list) {
      if (Number.isFinite(item.value)) return item.value;
    }
    return null;
  }

  function resistanceHypothesisAction(ctx, rVal) {
    if (!Number.isFinite(rVal) || rVal < R_MIN || rVal > R_MAX) return null;
    if (ctx.r === rVal) return null;
    if (ctx.f === null || ctx.f < F_MIN || ctx.f > F_MAX) return null;
    return makeSetCircuitAction('set-r-' + String(rVal), 'Set R = ' + fmtOhm(rVal), rVal, ctx.f,
      'Requested R = ' + fmtOhm(rVal) + ' at ' + fmtHz(ctx.f) + '. Waiting for the workspace preview.');
  }

  function frequencyHypothesisAction(ctx, fVal) {
    if (!Number.isFinite(fVal) || fVal < F_MIN || fVal > F_MAX) return null;
    if (ctx.f === fVal) return null;
    if (ctx.r === null || ctx.r < R_MIN || ctx.r > R_MAX) return null;
    return makeSetCircuitAction('set-f-' + String(fVal), 'Set frequency = ' + fmtHz(fVal), ctx.r, fVal,
      'Requested ' + fmtHz(fVal) + ' at ' + fmtOhm(ctx.r) + '. Waiting for the workspace preview.');
  }

  function answerObservation(ctx, q, mode, quantities, model) {
    const g = model || buildGuidance(ctx);
    const titles = {
      preview: 'What you have measured: no check yet',
      inconclusive: 'What your reading means: it fits both bands',
      possible_input: 'What your reading means: compatible with IN',
      consistent: 'What your reading means: consistent with OUT',
      mismatch: 'What your reading means: outside both bands',
      stale: 'Waiting for the current preview',
      loading: 'Preview is loading',
      error: 'Preview is unavailable',
      invalid: 'Settings out of range'
    };
    const title = titles[g.kind] || 'What your reading means';
    let paragraphs;
    if (mode === 'why') {
      paragraphs = [g.observation, g.explain];
      const cs = calcSummary(ctx);
      if (cs) paragraphs.push('Key numbers: ' + cs);
      if (ctx.kind === 'stale' || ctx.kind === 'loading' || ctx.kind === 'error' || ctx.kind === 'invalid') {
        paragraphs.push('A current snapshot is missing, so the guide will not reuse an older reading or prediction.');
      }
    } else {
      paragraphs = [g.observation, g.explanation, 'Next: ' + g.nextText];
      if (ctx.saved) paragraphs.push('This matching result is marked saved in the lab log.');
    }
    return { title, paragraphs, actions: g.actions.slice() };
  }

  function answerBiggerR(ctx, q, mode, quantities) {
    const directionDown = /\b(decrease|decreasing|smaller|lower|reduce|reducing|less|drop|dropped|shrink)\b[^?]{0,35}\b(r|r1|resistance|resistor|ohm)\b/.test(q) ||
      /\b(r|r1|resistance|resistor)\b[^?]{0,25}\b(decrease|decreasing|smaller|lower|reduce|reducing|less|drop|dropped)\b/.test(q);
    const rHyp = resistanceFromQuestion(quantities);
    const unitOnly = /\b(convert|conversion|how many ohms?|how many kilo ?ohms?)\b/.test(q) && !/\b(change|why|how does|what happens|if i|affect|effect)\b/.test(q);
    let title;
    if (directionDown) title = 'A smaller R1 raises cutoff and reduces attenuation';
    else title = 'A larger R1 lowers cutoff and increases attenuation';
    if (rHyp !== null && !unitOnly) title = 'Effect of changing R1 to ' + fmtOhm(rHyp);

    const paragraphs = [];
    if (ctx.r !== null && ctx.r >= R_MIN && ctx.r <= R_MAX) {
      const tau = ctx.r * NOMINAL_C;
      const fcCalc = 1 / (2 * Math.PI * ctx.r * NOMINAL_C);
      let cur = 'At your current R1 = ' + fmtOhm(ctx.r) + ' with C1 = 100 nF, the time constant is ' + SYM.tau + ' = R1' + SYM.times + 'C1 = ' + fmtDelay(tau) +
        ' and fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' R1 ' + SYM.mid + ' C1) = ' + fmtHz(fcCalc) + ' (calculated).';
      if (ctx.fresh && ctx.snapshot) cur += ' The matching snapshot reports cutoff ' + fmtHz(ctx.snapshot.cutoff_hz) + ', gain ' + fmtDb(ctx.snapshot.gain_db) + ' and phase ' + fmtPhase(ctx.snapshot.phase_deg) + '.';
      paragraphs.push(cur);
    } else {
      paragraphs.push('R1 and C1 set the RC time constant ' + SYM.tau + ' = R1' + SYM.times + 'C1, and the cutoff is fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' R1 ' + SYM.mid + ' C1). With C1 = 100 nF, a larger R1 raises the time constant and lowers fc, while a smaller R1 lowers the time constant and raises fc.');
    }
    if (directionDown) {
      paragraphs.push('A smaller R1 decreases the time constant R1' + SYM.times + 'C1 and raises fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' R1 ' + SYM.mid + ' C1). At a fixed drive frequency it also makes the capacitor reactance Xc = 1 / (2' + SYM.pi + ' f C) larger relative to R1, so less of the input is dropped across R1 and more reaches OUT. The magnitude |H| = 1 / ' + SYM.sqrt + '(1 + (f/fc)' + '\u00b2' + ') rises toward 1, gain in dB (20' + SYM.mid + 'log10|H|) moves closer to 0 dB, and the phase -atan(f/fc) moves closer to 0' + SYM.deg + '.');
    } else {
      paragraphs.push('A larger R1 increases the time constant R1' + SYM.times + 'C1 and lowers fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' R1 ' + SYM.mid + ' C1). At a fixed drive frequency it also makes the capacitor reactance Xc = 1 / (2' + SYM.pi + ' f C) smaller relative to R, so more of the input drops across R1 and less reaches OUT. The magnitude |H| = 1 / ' + SYM.sqrt + '(1 + (f/fc)' + '\u00b2' + ') falls, gain in dB (20' + SYM.mid + 'log10|H|) becomes more negative, and the phase -atan(f/fc) moves closer to -90' + SYM.deg + '.');
    }
    if (mode === 'why') {
      paragraphs.push('In more detail: the circuit divides the input by the impedance ratio Vout / Vin = Zc / (R + Zc) with Zc = 1 / (j2' + SYM.pi + 'fC). Taking magnitudes gives |H| = 1 / ' + SYM.sqrt + '(1 + (2' + SYM.pi + 'fRC)' + '\u00b2' + ') and the phase is -atan(2' + SYM.pi + 'fRC); fc = 1 / (2' + SYM.pi + 'RC) moves inversely with R.');
    }
    const actions = [];
    if (rHyp !== null && !unitOnly) {
      if (rHyp >= R_MIN && rHyp <= R_MAX) {
        const fcHyp = 1 / (2 * Math.PI * rHyp * NOMINAL_C);
        let line = 'For R1 = ' + fmtOhm(rHyp) + ' with C1 = 100 nF, the calculated cutoff is fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' ' +
          fmtNumber(rHyp) + ' ' + SYM.ohm + ' ' + SYM.mid + ' 100 nF) ' + SYM.approx + ' ' + fmtHz(fcHyp) + ' (closed-form calculation, not a simulation snapshot).';
        if (ctx.f !== null && ctx.f >= F_MIN && ctx.f <= F_MAX) {
          const xHyp = ctx.f / fcHyp;
          const magHyp = 1 / Math.sqrt(1 + xHyp * xHyp);
          line += ' At the current frequency ' + fmtHz(ctx.f) + ', x = f / fc would be ' + xHyp.toFixed(3) + ' and |H| would be about ' + magHyp.toFixed(3) +
            ' (calculated), so OUT would be attenuated ' + (magHyp < 1 ? 'more' : 'similarly') + '; set it in the workspace to read the matching simulated preview.';
        }
        paragraphs.push(line);
        actions.push(resistanceHypothesisAction(ctx, rHyp));
      } else {
        paragraphs.push('The workspace accepts R1 from 220 ' + SYM.ohm + ' to 4700 ' + SYM.ohm + '; ' + fmtOhm(rHyp) + ' is outside that range, so it cannot be set and the guide will not invent a preview for it.');
      }
    }
    paragraphs.push(stateLine(ctx));
    return { title, paragraphs, actions: actions.filter(Boolean) };
  }

  function answerCutoff(ctx, q, mode, quantities) {
    const rHyp = resistanceFromQuestion(quantities);
    const unitOnly = /\b(convert|conversion)\b/.test(q);
    const rEff = rHyp !== null && !unitOnly ? rHyp : ctx.r;
    const paragraphs = [
      'The cutoff frequency is where the output magnitude falls to 1 / ' + SYM.sqrt + '2 ' + SYM.approx + ' 0.707 of the input (about -3 dB) and the phase shift reaches -45' + SYM.deg + '. For this RC low-pass, fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' R1 ' + SYM.mid + ' C1).'
    ];
    const actions = [];
    if (rHyp !== null && !unitOnly) {
      if (rHyp >= R_MIN && rHyp <= R_MAX) {
        const fcHyp = 1 / (2 * Math.PI * rHyp * NOMINAL_C);
        paragraphs.push('Using R1 = ' + fmtOhm(rHyp) + ' and C1 = 100 nF, fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' ' + fmtNumber(rHyp) + ' ' + SYM.ohm + ' ' + SYM.mid + ' 100 nF) ' + SYM.approx + ' ' + fmtHz(fcHyp) + ' (calculated from the formula).');
        actions.push(resistanceHypothesisAction(ctx, rHyp));
      } else {
        paragraphs.push('The workspace accepts R1 from 220 ' + SYM.ohm + ' to 4700 ' + SYM.ohm + ', so ' + fmtOhm(rHyp) + ' cannot be previewed here.');
      }
    } else if (ctx.fresh && ctx.snapshot) {
      const s = ctx.snapshot;
      paragraphs.push('At R1 = ' + fmtOhm(ctx.r) + ' and C1 = ' + fmtNF(s.capacitance_f) + ', fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' ' +
        fmtNumber(ctx.r) + ' ' + SYM.ohm + ' ' + SYM.mid + ' ' + fmtNF(s.capacitance_f) + ') = ' + fmtHzExact(s.cutoff_hz) + ' (' + SYM.approx + ' ' + fmtHz(s.cutoff_hz) + ').');
      let rel;
      if (ctx.f < s.cutoff_hz * 0.98) rel = 'below fc, so the output passes most of the signal';
      else if (ctx.f > s.cutoff_hz * 1.02) rel = 'above fc, so the output is attenuated';
      else rel = 'at about fc, the -3 dB point';
      paragraphs.push('Your drive frequency ' + fmtHz(ctx.f) + ' gives x = f / fc = ' + (ctx.f / s.cutoff_hz).toFixed(3) + ', which is ' + rel + '; the snapshot gives gain ' + fmtDb(s.gain_db) + ' and phase ' + fmtPhase(s.phase_deg) + '.');
    } else if (rEff !== null && rEff >= R_MIN && rEff <= R_MAX) {
      const fcCalc = 1 / (2 * Math.PI * rEff * NOMINAL_C);
      paragraphs.push('Using the current R1 = ' + fmtOhm(rEff) + ' and C1 = 100 nF, fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' ' + fmtNumber(rEff) + ' ' + SYM.ohm + ' ' + SYM.mid + ' 100 nF) ' + SYM.approx + ' ' + fmtHz(fcCalc) + ' (calculated from the formula); wait for the matching preview before quoting simulated values.');
    } else {
      paragraphs.push('With C1 = 100 nF, 1 k' + SYM.ohm + ' gives about 1.59 kHz, 2.2 k' + SYM.ohm + ' about 723 Hz and 4.7 k' + SYM.ohm + ' about 339 Hz (closed-form examples).');
    }
    paragraphs.push('A larger R1 increases RC and lowers fc; decreasing R1 raises fc. C1 is fixed at 100 nF for this lab\u2019s preview.');
    if (mode === 'why') {
      paragraphs.push('Why: R1 and C1 form a single-pole divider with time constant ' + SYM.tau + ' = R1' + SYM.times + 'C1. At ' + SYM.omega + ' = 1 / ' + SYM.tau + ', the capacitor reactance magnitude Xc equals R1, so the divider gives 1 / ' + SYM.sqrt + '2 and the phase is -45' + SYM.deg + '; that frequency is fc = 1 / (2' + SYM.pi + SYM.tau + ').');
    }
    if (!ctx.fresh || rHyp !== null) paragraphs.push(stateLine(ctx));
    return { title: 'Cutoff frequency', paragraphs, actions: actions.filter(Boolean) };
  }

  function answerGain(ctx, q, mode, quantities) {
    const paragraphs = [
      'Gain compares the output amplitude with the input amplitude: |H| = Vout / Vin = 1 / ' + SYM.sqrt + '(1 + (f/fc)' + '\u00b2' + '), and in decibels gain_dB = 20' + SYM.mid + 'log10(|H|). A negative dB value means attenuation (output smaller than input), not a negative voltage.'
    ];
    if (ctx.fresh && ctx.snapshot) {
      const s = ctx.snapshot;
      const p = physical(s, ctx.f);
      paragraphs.push('At ' + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) + ', x = f / fc = ' + p.x.toFixed(3) + ', so |H| = ' +
        p.mag.toFixed(3) + ' (Vout ' + fmtVolts(s.output_vpp) + ' Vpp from Vin ' + fmtVolts(s.input_vpp) + ' Vpp) and gain = ' +
        fmtDb(s.gain_db) + ', about ' + (p.ratio * 100).toFixed(1) + '% of the input amplitude. The capacitor reactance at this frequency is Xc = ' + fmtOhm(p.xc) + '.');
      if (ctx.verdict) paragraphs.push('Your ' + fmtVpp(ctx.reading) + ' reading is classified as ' + verdictPhrase(ctx.verdict) + '.');
    } else {
      paragraphs.push(stateLine(ctx));
    }
    paragraphs.push('As frequency rises above fc, Xc = 1 / (2' + SYM.pi + 'fC) falls, so the capacitor shunts more of the signal to ground and |H| rolls off. At fc the gain is -3 dB (0.707' + SYM.times + '); well above fc it falls by about 20 dB per decade. A larger R lowers fc, so at the same frequency the attenuation is larger.');
    if (mode === 'why') {
      paragraphs.push('Why: the series resistor and the capacitor form a frequency-dependent voltage divider, Vout / Vin = Zc / (R + Zc) with Zc = 1 / (j2' + SYM.pi + 'fC). As f rises, |Zc| falls and the divider sends less of the input to OUT; at fc, |Zc| = R and |H| = 1 / ' + SYM.sqrt + '2 (' + SYM.approx + ' -3 dB).');
    }
    return { title: 'Gain and attenuation', paragraphs, actions: [] };
  }

  function answerPhase(ctx, q, mode, quantities) {
    const paragraphs = [
      'The capacitor voltage cannot change instantly, so OUT lags IN. For this low-pass, phase = -atan(f / fc) degrees: it starts near 0' + SYM.deg + ' at low frequency, is -45' + SYM.deg + ' at fc, and approaches -90' + SYM.deg + ' well above fc.'
    ];
    if (ctx.fresh && ctx.snapshot) {
      const s = ctx.snapshot;
      const p = physical(s, ctx.f);
      paragraphs.push('At ' + fmtHz(ctx.f) + ' with fc = ' + fmtHz(s.cutoff_hz) + ', x = f / fc = ' + p.x.toFixed(3) + ', so the snapshot phase is ' +
        fmtPhase(s.phase_deg) + '. In time, OUT peaks about ' + fmtDelay(p.delaySec) + ' later than IN at this frequency.');
      if (ctx.verdict) paragraphs.push('Your ' + fmtVpp(ctx.reading) + ' reading is classified as ' + verdictPhrase(ctx.verdict) + '.');
    } else {
      paragraphs.push(stateLine(ctx));
    }
    paragraphs.push('A bigger R1 lowers fc, so at the same frequency x is larger and the phase lag moves closer to -90' + SYM.deg + '; a smaller R1 raises fc and moves the phase closer to 0' + SYM.deg + '.');
    if (mode === 'why') {
      paragraphs.push('Why: the same current flows through R1 and C1. The capacitor voltage lags the current through it by 90' + SYM.deg + ', and as Xc becomes small compared with R1 at higher frequencies, OUT is dominated by the capacitor voltage, so its lag approaches 90' + SYM.deg + '.');
    }
    return { title: 'Phase shift and lag', paragraphs, actions: [] };
  }

  function answerRmsVpp(ctx, q, mode, quantities) {
    const paragraphs = [
      'Vpp is peak-to-peak voltage: the swing from the bottom of the sine to its top. Vrms is the root-mean-square voltage that would deliver the same power to a resistor. For a sine wave, Vrms = Vpp / (2' + SYM.sqrt + '2) ' + SYM.approx + ' 0.3536 ' + SYM.times + ' Vpp, and Vpp = 2' + SYM.sqrt + '2 ' + SYM.times + ' Vrms ' + SYM.approx + ' 2.828 ' + SYM.times + ' Vrms.'
    ];
    if (ctx.fresh && ctx.snapshot) {
      const s = ctx.snapshot;
      paragraphs.push('For the current OUT sine, ' + fmtVolts(s.output_vpp) + ' Vpp corresponds to ' + fmtVolts(s.rms_v) + ' V rms (snapshot rms_v). The IN drive is ' +
        fmtVolts(s.input_vpp) + ' Vpp, which corresponds to ' + fmtVolts(s.input_vpp / (2 * Math.sqrt(2))) + ' V rms.');
    } else {
      paragraphs.push(stateLine(ctx));
    }
    paragraphs.push('They are related but not interchangeable: the check compares your reading in Vpp with the ' + SYM.plusmn + '5% Vpp bands, so entering an RMS value instead of the Vpp value would be a unit mismatch.');
    const vq = (quantities.voltages || [])[0];
    if (vq && Number.isFinite(vq.value)) {
      if (vq.unit === 'vpp') {
        paragraphs.push(fmtVolts(vq.value) + ' Vpp = ' + vq.value.toFixed(3) + ' Vpp = ' + (vq.value / (2 * Math.sqrt(2))).toFixed(3) + ' V rms (for a sine).');
      } else if (vq.unit === 'vrms') {
        paragraphs.push(vq.value.toFixed(3) + ' V rms = ' + (vq.value * 2 * Math.sqrt(2)).toFixed(3) + ' Vpp (for a sine).');
      } else {
        paragraphs.push(vq.value.toFixed(3) + ' V is ambiguous: as a sine it is ' + (vq.value / (2 * Math.sqrt(2))).toFixed(3) + ' V rms peak-to-peak or ' + (vq.value * 2 * Math.sqrt(2)).toFixed(3) + ' Vpp if it is an RMS value.');
      }
    }
    if (mode === 'why') {
      paragraphs.push('Why: for a sine v(t) = Vp sin(' + SYM.omega + 't), the average of sin' + '\u00b2' + ' over a cycle is 1/2, so the square root of the mean square is Vp / ' + SYM.sqrt + '2 = Vpp / (2' + SYM.sqrt + '2).');
    }
    return { title: 'RMS versus Vpp', paragraphs, actions: [] };
  }

  function answerGround(ctx, q, mode, quantities) {
    const paragraphs = [
      'Ground (0 V) is the common reference for every voltage measurement in this circuit: V1\u2019s negative terminal, the bottom of C1 and the scope ground clip all connect to node 0. Every voltage reading is relative to that node.'
    ];
    paragraphs.push('For the OUT measurement, place the probe tip at OUT (the junction of R1 and C1, across C1) and the ground clip on the 0 V reference. Moving the ground clip to R1 or IN changes what the single-ended reading means.');
    paragraphs.push('Ground is a reference, not a verdict: a reading compatible with the IN band does not prove the ground clip or the probe is misplaced. Check the probe tip, ground clip, channel and Vpp units when a value looks wrong.');
    if (mode === 'why') paragraphs.push('Why: voltage is a potential difference between two points, so one node is defined as 0 V. The simulated snapshot and a single-ended scope channel both measure each node with respect to that same ground reference.');
    paragraphs.push(stateLine(ctx));
    return { title: 'Ground and the 0 V reference', paragraphs, actions: [] };
  }

  function answerProbe(ctx, q, mode, quantities) {
    const paragraphs = [
      'The measurement target is OUT: the junction of R1 and C1, so measure across C1 with the probe tip at OUT and the ground clip on node 0 (ground). OUT is where the low-pass output appears.'
    ];
    paragraphs.push('Selecting IN or OUT in the workspace only changes which simulated trace is highlighted on the scope; it does not relabel a captured reading or change the circuit. OUT stays the task target.');
    paragraphs.push('If your reading fits the IN band better, that is a compatibility statement: it suggests checking whether the probe or channel is actually at IN, but it never proves the probe is on the wrong node. Verify the probe tip at OUT across C1, the ground clip on 0 V, the selected channel and the Vpp units, then measure again.');
    if (mode === 'why') paragraphs.push('Why: IN and OUT are different nodes separated by R1, and the simulated OUT is smaller than IN at this frequency because C1 shunts part of the signal to ground. A single amplitude reading can only show compatibility with a band, not physical node identity.');
    paragraphs.push(stateLine(ctx));
    const action = probeCompareAction(ctx, 'Compare IN probe', 'Switch probe to OUT');
    return { title: 'Probe selection and measurement point', paragraphs, actions: action ? [action] : [] };
  }

  function answerBands(ctx, q, mode, quantities) {
    const paragraphs = [
      'The workspace compares your reading with two ' + SYM.plusmn + '5% compatibility bands: IN band = 0.95 to 1.05 ' + SYM.times + ' the simulated input, and OUT band = 0.95 to 1.05 ' + SYM.times + ' the simulated output.'
    ];
    if (ctx.fresh && ctx.snapshot) {
      const s = ctx.snapshot;
      paragraphs.push('At ' + fmtOhm(ctx.r) + ' and ' + fmtHz(ctx.f) + ' the IN band is ' + fmtBand(s.input_band) + ' and the OUT band is ' + fmtBand(s.output_band) + '.');
      if (ctx.verdict) {
        const verdictText = {
          inconclusive: 'Your ' + fmtVpp(ctx.reading) + ' reading sits inside both bands, so the result is inconclusive: the same value cannot separate IN from OUT.',
          possible_input: 'Your ' + fmtVpp(ctx.reading) + ' reading sits inside the IN band and outside the OUT band, so it is classified possible_input.',
          consistent: 'Your ' + fmtVpp(ctx.reading) + ' reading sits inside the OUT band and outside the IN band, so it is classified consistent with OUT.',
          mismatch: 'Your ' + fmtVpp(ctx.reading) + ' reading sits outside both bands, so it is classified mismatch.'
        };
        paragraphs.push(verdictText[ctx.verdict]);
      } else if (overlapOf(s).overlap) {
        paragraphs.push('Here the two bands overlap from ' + fmtVolts(overlapOf(s).lo) + ' to ' + fmtVolts(overlapOf(s).hi) + ' Vpp: at this low frequency the capacitor barely attenuates the signal, so OUT is nearly equal to IN and any reading inside the overlap fits both nodes.');
      } else {
        paragraphs.push('The two bands do not overlap at this setting, so a reading can fit only one band or neither.');
      }
      if (Number.isFinite(s.suggested_hz)) {
        paragraphs.push('The snapshot suggests ' + fmtHz(s.suggested_hz) + ' because it is the lowest candidate frequency in this lab whose theoretical OUT band is disjoint from the IN band for this R1 and C1.');
      }
    } else {
      paragraphs.push(stateLine(ctx));
    }
    if (/\bfits both\b|\bboth bands?\b|\binconclusive\b|\bambiguous\b|\boverlap/.test(q)) {
      paragraphs.push('Fits both (inconclusive) means your reading lies inside both the IN and OUT compatibility bands at the same time. That happens when the bands overlap, typically at low frequency where OUT is nearly equal to IN; the check then cannot tell IN from OUT, and it is not evidence of a wiring error.');
    }
    if (/\bpossible_input\b|\bpossible input\b|\bcompatible with (the )?in\b/.test(q)) {
      paragraphs.push('Possible input (possible_input) means your reading is inside the IN band and outside the OUT band; it suggests comparing the probe and measurement point, but it never proves the probe is on the wrong node.');
    }
    if (/\bconsistent\b/.test(q)) {
      paragraphs.push('Consistent with OUT means your reading is inside the OUT band and outside the IN band at this setting; it is agreement with the simulation, never proof of physical wiring.');
    }
    if (/\bmismatch\b|\boutside both\b/.test(q)) {
      paragraphs.push('Mismatch means your reading is outside both the IN and OUT bands at this setting; check units, probe, ground and the drive setting rather than assuming a specific fault.');
    }
    if (/\b100 ?hz\b/.test(q)) {
      const rUse = ctx.r !== null && ctx.r >= R_MIN && ctx.r <= R_MAX ? ctx.r : 1000;
      const fcTheo = 1 / (2 * Math.PI * rUse * NOMINAL_C);
      const magTheo = 1 / Math.sqrt(1 + Math.pow(100 / fcTheo, 2));
      const voutTheo = 2.0 * magTheo;
      paragraphs.push('At 100 Hz with R1 = ' + fmtOhm(rUse) + ' and C1 = 100 nF, the closed-form cutoff is ' + fmtHz(fcTheo) + ' and |H| is ' + magTheo.toFixed(3) + ', so the theoretical output is about ' + fmtVolts(voutTheo) + ' Vpp. Its ' + SYM.plusmn + '5% band is ' + fmtBand([0.95 * voutTheo, 1.05 * voutTheo]) + ', which overlaps the IN band ' + fmtBand([1.9, 2.1]) + ' around 2.00 Vpp.');
    }
    paragraphs.push('A verdict is a compatibility statement with the simulation, never proof of physical wiring or a proven probe error. Changing the probe highlight or settings does not prove which node was measured.');
    if (mode === 'why') {
      paragraphs.push('Why: each band is ' + SYM.plusmn + '5% around the predicted voltage. When Xc is much larger than R1 at low frequency, the output voltage is nearly equal to the input, so the two tolerance intervals overlap and the same reading fits both.');
    }
    return { title: 'Bands, tolerance and verdicts', paragraphs, actions: [] };
  }

  function answerTimeConstant(ctx, q, mode, quantities) {
    const rHyp = resistanceFromQuestion(quantities);
    const rEff = rHyp !== null && rHyp >= R_MIN && rHyp <= R_MAX ? rHyp : (ctx.r !== null && ctx.r >= R_MIN && ctx.r <= R_MAX ? ctx.r : NOMINAL_R);
    const tau = rEff * NOMINAL_C;
    const fc = 1 / (2 * Math.PI * tau);
    let label = rHyp !== null ? 'Using R1 = ' + fmtOhm(rEff) : 'With R1 = ' + fmtOhm(rEff);
    const paragraphs = [
      label + ' and C1 = 100 nF, the RC time constant is ' + SYM.tau + ' = R1' + SYM.times + 'C1 = ' + fmtNumber(rEff) + ' ' + SYM.ohm + ' ' + SYM.times + ' 100 nF = ' +
      tau.toFixed(5) + ' s = ' + fmtDelay(tau) + '. The cutoff is fc = 1 / (2' + SYM.pi + SYM.tau + ') ' + SYM.approx + ' ' + fmtHz(fc) + '.'
    ];
    if (ctx.fresh && ctx.snapshot) {
      paragraphs.push('The matching snapshot reports cutoff ' + fmtHz(ctx.snapshot.cutoff_hz) + ' for the current setting.');
    } else {
      paragraphs.push(stateLine(ctx));
    }
    paragraphs.push('A bigger R increases ' + SYM.tau + ' and lowers fc; a smaller R decreases ' + SYM.tau + ' and raises fc. C1 is fixed at 100 nF in this lab.');
    if (mode === 'why') paragraphs.push('Why: ' + SYM.tau + ' is the time for the capacitor to charge to about 63% of a step change, and it equals 1 / ' + SYM.omega + 'c, so fc = 1 / (2' + SYM.pi + SYM.tau + ').');
    const actions = [];
    if (rHyp !== null && rHyp >= R_MIN && rHyp <= R_MAX) actions.push(resistanceHypothesisAction(ctx, rHyp));
    return { title: 'RC time constant', paragraphs, actions: actions.filter(Boolean) };
  }

  function convertQuantityLines(quantities) {
    const lines = [];
    (quantities.voltages || []).slice(0, 2).forEach((v) => {
      if (v.unit === 'vpp') lines.push('Voltage: ' + fmtVolts(v.value) + ' Vpp = ' + (v.value / (2 * Math.sqrt(2))).toFixed(3) + ' V rms (sine).');
      else if (v.unit === 'vrms') lines.push('Voltage: ' + v.value.toFixed(3) + ' V rms = ' + (v.value * 2 * Math.sqrt(2)).toFixed(3) + ' Vpp (sine).');
      else if (v.unit === 'vpeak' || v.unit === 'v') lines.push('Voltage: ' + v.value.toFixed(3) + ' V is stated without peak-to-peak context; the check expects Vpp, where a sine of that Vpp equals ' + (v.value / (2 * Math.sqrt(2))).toFixed(3) + ' V rms.');
    });
    (quantities.resistances || []).slice(0, 2).forEach((r) => {
      lines.push('Resistance: ' + fmtOhm(r.value) + ' = ' + fmtNumber(r.value) + ' ' + SYM.ohm + '.');
    });
    (quantities.frequencies || []).slice(0, 2).forEach((f) => {
      lines.push('Frequency: ' + fmtNumber(f.value) + ' Hz = ' + fmtHz(f.value) + '.');
    });
    (quantities.capacitances || []).slice(0, 2).forEach((c) => {
      const nf = c.value * 1e9;
      lines.push('Capacitance: ' + fmtNumber(nf) + ' nF = ' + fmtNumber(c.value * 1e6) + ' ' + SYM.micro + 'F = ' + c.value.toExponential(1) + ' F.');
    });
    (quantities.percents || []).slice(0, 2).forEach((p) => {
      lines.push('Percent: ' + fmtNumber(p.value) + '%.');
    });
    return lines;
  }

  function answerUnits(ctx, q, mode, quantities) {
    const paragraphs = [
      'This workspace uses SI units: R1 in ohms (' + SYM.ohm + '), frequency and cutoff in hertz (Hz), input/output and your reading in volts peak-to-peak (Vpp), RMS in volts rms (V), gain in decibels (dB) and phase in degrees (' + SYM.deg + ').'
    ];
    paragraphs.push('Conversions: 1 k' + SYM.ohm + ' = 1000 ' + SYM.ohm + ', 1 kHz = 1000 Hz, 1 ' + SYM.micro + 'F = 1000 nF, and for a sine wave Vrms = Vpp / (2' + SYM.sqrt + '2) ' + SYM.approx + ' 0.3536 ' + SYM.times + ' Vpp. C1 is 100 nF = 1' + SYM.times + '10\u207b\u2077 F.');
    const lines = convertQuantityLines(quantities);
    if (lines.length) paragraphs.push(lines.join(' '));
    if (ctx.fresh && ctx.snapshot) {
      const s = ctx.snapshot;
      paragraphs.push('Current snapshot: OUT ' + fmtVolts(s.output_vpp) + ' Vpp = ' + fmtVolts(s.rms_v) + ' V rms; IN ' + fmtVolts(s.input_vpp) + ' Vpp; cutoff ' + fmtHz(s.cutoff_hz) + '; gain ' + fmtDb(s.gain_db) + '; phase ' + fmtPhase(s.phase_deg) + '.');
    } else {
      paragraphs.push(stateLine(ctx));
    }
    paragraphs.push('The Check field expects your reading in Vpp; do not enter a Vrms or peak amplitude value.');
    if (mode === 'why') paragraphs.push('Why: Vpp and Vrms differ by 2' + SYM.sqrt + '2 ' + SYM.approx + ' 2.828 for a sine wave, so mixing them misplaces the voltage by that factor and changes the band verdict.');
    return { title: 'Units and conversions', paragraphs, actions: [] };
  }

  function answerFrequencyEffect(ctx, q, mode, quantities) {
    const paragraphs = [
      'Frequency changes how the capacitor behaves: Xc = 1 / (2' + SYM.pi + 'fC) falls as f rises. At low frequency Xc is much larger than R1, so little signal is lost across R1 and OUT follows IN. At high frequency Xc shunts OUT toward ground, so |H| falls and the phase lag approaches -90' + SYM.deg + '. The corner is fc = 1 / (2' + SYM.pi + 'RC); above it the output falls by about 20 dB per decade.'
    ];
    if (ctx.fresh && ctx.snapshot) {
      const s = ctx.snapshot;
      const p = physical(s, ctx.f);
      paragraphs.push('At the current setting, fc = ' + fmtHz(s.cutoff_hz) + '; your ' + fmtHz(ctx.f) + ' gives x = ' + p.x.toFixed(3) + ', |H| = ' + p.mag.toFixed(3) + ', gain ' + fmtDb(s.gain_db) + ' and phase ' + fmtPhase(s.phase_deg) + '.');
    } else {
      paragraphs.push(stateLine(ctx));
    }
    const freqs = (quantities.frequencies || []).slice(0, 2);
    if (freqs.length) {
      const rUse = ctx.fresh && ctx.snapshot ? ctx.r : (ctx.r !== null && ctx.r >= R_MIN && ctx.r <= R_MAX ? ctx.r : NOMINAL_R);
      const fcUse = ctx.fresh && ctx.snapshot ? ctx.snapshot.cutoff_hz : 1 / (2 * Math.PI * rUse * NOMINAL_C);
      freqs.forEach((fq) => {
        if (fq.value < F_MIN || fq.value > F_MAX) {
          paragraphs.push('The workspace supports frequencies from ' + F_MIN + ' Hz to ' + F_MAX + ' Hz, so ' + fmtHz(fq.value) + ' is outside the supported range.');
          return;
        }
        const x = fq.value / fcUse;
        const mag = 1 / Math.sqrt(1 + x * x);
        const phase = -Math.atan(x) * 180 / Math.PI;
        const vout = (ctx.fresh && ctx.snapshot ? ctx.snapshot.input_vpp : 2.0) * mag;
        paragraphs.push('Calculated at ' + fmtHz(fq.value) + ' with R1 = ' + fmtOhm(rUse) + ' and C1 = 100 nF: x = ' + x.toFixed(3) + ', |H| = ' + mag.toFixed(3) + ', theoretical Vout ' + SYM.approx + ' ' + fmtVolts(vout) + ' Vpp (closed-form, not a stored snapshot) and phase ' + SYM.approx + ' ' + phase.toFixed(1) + SYM.deg + '.');
      });
    }
    if (mode === 'why') paragraphs.push('Why: Xc = 1 / (2' + SYM.pi + 'fC) is inversely proportional to frequency, so doubling f halves Xc and doubles x = f / fc, moving the divider further toward attenuation and larger phase lag.');
    const actions = [];
    if (freqs.length === 1) actions.push(frequencyHypothesisAction(ctx, freqs[0].value));
    return { title: 'How frequency changes the output', paragraphs, actions: actions.filter(Boolean) };
  }

  function answerBasics(ctx, q, mode, quantities) {
    const paragraphs = [
      'This circuit is a first-order RC low-pass filter: V1 drives the series combination of R1 (1 k' + SYM.ohm + ' nominal) and C1 (100 nF) to ground, and OUT is taken across C1.'
    ];
    paragraphs.push('At low frequencies C1 has high reactance, so little signal is lost across R1 and OUT follows IN. At high frequencies C1\u2019s reactance falls and shunts the signal to ground, so OUT is attenuated and lags IN. The transition is set by fc = 1 / (2' + SYM.pi + ' ' + SYM.mid + ' R1 ' + SYM.mid + ' C1).');
    if (ctx.fresh && ctx.snapshot) {
      const s = ctx.snapshot;
      paragraphs.push('At your current setting (' + fmtOhm(ctx.r) + ', ' + fmtHz(ctx.f) + '): cutoff ' + fmtHz(s.cutoff_hz) + ', OUT ' + fmtVolts(s.output_vpp) + ' Vpp, gain ' + fmtDb(s.gain_db) + ', phase ' + fmtPhase(s.phase_deg) + '.');
    } else {
      paragraphs.push(stateLine(ctx));
    }
    if (mode === 'why') paragraphs.push('Why: the impedance divider Zc / (R + Zc) equals 1 at low frequency (Xc is large) and approaches 0 at high frequency (Xc is small); C1 is the frequency-dependent element.');
    return { title: 'What this RC low-pass circuit does', paragraphs, actions: [] };
  }

  function answerSaveScope(ctx, q, mode, quantities) {
    const paragraphs = [
      'Checks in this workspace are sandbox comparisons against the ' + SYM.plusmn + '5% simulated bands; they are not a grade and are not saved automatically.'
    ];
    paragraphs.push('Only saving the current, unchanged nominal reading (1000 ' + SYM.ohm + ' and 1 kHz) with the workspace\u2019s own Save reading control can add a measurement to the lab log. The guide never saves, posts, fills a reading, or changes the circuit by itself.');
    if (mode === 'why') paragraphs.push('Why: the preview endpoint is read-only and the guide only calls the workspace bridge for explicit user actions such as changing R1, frequency or the probe highlight; the check and save actions stay in the workspace.');
    paragraphs.push(stateLine(ctx));
    return { title: 'Saving, grading and scope', paragraphs, actions: [] };
  }

  function answerWalkthrough(ctx, q, mode, quantities, model, env) {
    const paragraphs = [
      'The guided walkthrough has three steps paced by what actually happens in the workspace: (1) check a reading at the current setting, (2) follow the result with an explicit action such as trying the suggested frequency, comparing the probe, or rechecking probe, ground and units, and (3) answer one question about the physical reason.'
    ];
    paragraphs.push('You can cancel it at any time with Cancel walkthrough. The guide never changes the circuit on its own; every bridge action happens only after you press its button.');
    const walkInfo = env && env.walk;
    let actions = [];
    if (walkInfo && walkInfo.active) {
      paragraphs.push('Your walkthrough is active on step ' + walkInfo.stepNumber + ' of 3: ' + walkInfo.title + '.');
      actions = [{ type: 'internal', key: 'walk-focus-answer', label: 'Show walkthrough', name: 'walk-focus' }];
    } else {
      actions = [{ type: 'internal', key: 'walk-start-answer', label: 'Start walkthrough', name: 'walk-start' }];
    }
    if (mode === 'why') paragraphs.push('Why: the walkthrough listens to the workspace state broadcasts and advances only when the matching state actually changes, so it cannot race ahead of the circuit.');
    paragraphs.push('Next in the workspace: ' + (model ? model.nextText : 'check a reading or review the preview.'));
    return { title: 'Guided walkthrough', paragraphs, actions };
  }

  function buildTopicAnswer(topic, ctx, q, mode, quantities, model, env) {
    switch (topic) {
      case 'observation': return answerObservation(ctx, q, mode, quantities, model);
      case 'bigger_r': return answerBiggerR(ctx, q, mode, quantities);
      case 'cutoff': return answerCutoff(ctx, q, mode, quantities);
      case 'gain': return answerGain(ctx, q, mode, quantities);
      case 'phase': return answerPhase(ctx, q, mode, quantities);
      case 'rms_vpp': return answerRmsVpp(ctx, q, mode, quantities);
      case 'ground': return answerGround(ctx, q, mode, quantities);
      case 'probe': return answerProbe(ctx, q, mode, quantities);
      case 'bands': return answerBands(ctx, q, mode, quantities);
      case 'time_constant': return answerTimeConstant(ctx, q, mode, quantities);
      case 'units': return answerUnits(ctx, q, mode, quantities);
      case 'frequency_effect': return answerFrequencyEffect(ctx, q, mode, quantities);
      case 'basics': return answerBasics(ctx, q, mode, quantities);
      case 'save_scope': return answerSaveScope(ctx, q, mode, quantities);
      case 'walkthrough': return answerWalkthrough(ctx, q, mode, quantities, model, env);
      default: return answerObservation(ctx, q, mode, quantities, model);
    }
  }

  function finalizeAnswer(answer) {
    const seen = {};
    const actions = [];
    function addAction(a) {
      if (!a) return;
      if (a.type === 'bridge') {
        const argKey = a.method === 'setCircuit' ? a.arg.r + '@' + a.arg.f : String(a.arg);
        const key = a.method + ':' + argKey;
        if (!seen[key] && a.key.indexOf('walk-') !== 0) {
          seen[key] = true;
          actions.push(a);
        }
      } else if (a.type === 'internal') {
        const key = 'internal:' + a.name;
        if (!seen[key] && a.name !== 'walk-start') {
          seen[key] = true;
          actions.push(a);
        } else if (!seen[key] && a.name === 'walk-start') {
          seen[key] = true;
          actions.push(a);
        }
      }
    }
    (answer.sections || []).forEach((section) => (section.actions || []).forEach(addAction));
    (answer.actions || []).forEach(addAction);
    answer.actions = actions;
    return answer;
  }

  function fallbackAnswer(kind, title, paragraph) {
    return {
      kind: kind,
      topic: null,
      topics: [],
      title: title,
      sections: [{ topic: null, title: title, paragraphs: [paragraph], actions: [] }],
      actions: [],
      followUps: []
    };
  }

  function answerQuestion(rawInput, ctx, memory, model, env) {
    const raw = String(rawInput == null ? '' : rawInput);
    const trimmed = raw.replace(/\s+/g, ' ').trim();
    if (!trimmed) {
      return fallbackAnswer('empty', 'Type an English question', 'Enter an English question about this RC low-pass workspace, for example: Why does bigger R change the result?');
    }
    if (raw.length > MAX_QUERY) {
      return fallbackAnswer('too-long', 'Question too long', 'Keep the question under ' + MAX_QUERY + ' characters so it stays within the guide\u2019s RC circuit scope.');
    }
    const lang = checkEnglishQuestion(raw);
    if (!lang.ok) {
      return fallbackAnswer('language', 'English only', 'I can only answer questions written in English. Please ask your question about this RC circuit in English.');
    }
    const q = normalizeQuery(raw);
    if (!q) {
      return fallbackAnswer('empty', 'Type an English question', 'Enter an English question about this RC low-pass workspace, for example: Why does bigger R change the result?');
    }
    const quantities = extractQuantities(q);
    const detection = detectTopics(q, quantities);
    const envSafe = env || {};
    if (detection.followUp) {
      const topic = memory && memory.lastTopic ? memory.lastTopic : 'observation';
      const built = buildTopicAnswer(topic, ctx, q, 'why', quantities, model, envSafe);
      const ans = {
        kind: 'followup',
        topic: topic,
        topics: [topic],
        followUpFor: memory && memory.lastTopic ? memory.lastTopic : null,
        title: built.title,
        sections: [{ topic: topic, title: built.title, paragraphs: built.paragraphs, actions: built.actions || [] }],
        followUps: ['Why?']
      };
      return finalizeAnswer(ans);
    }
    if (!detection.topics.length) {
      return fallbackAnswer('unknown', 'Outside this guide\u2019s scope', 'I can only explain this RC low-pass workspace: the current preview and check, cutoff, gain, phase, RMS versus Vpp, how R1 changes the result, probe and ground connections, units, and the guided walkthrough. Try asking about one of those, or use a suggested question below.');
    }
    const sections = [];
    const topicList = [];
    for (const topic of detection.topics) {
      const built = buildTopicAnswer(topic, ctx, q, 'normal', quantities, model, envSafe);
      sections.push({ topic: topic, title: built.title, paragraphs: built.paragraphs, actions: built.actions || [] });
      topicList.push(topic);
    }
    const ans = {
      kind: 'topic',
      topic: topicList[0],
      topics: topicList,
      title: sections[0].title,
      sections: sections,
      followUps: ['Why?']
    };
    return finalizeAnswer(ans);
  }

  function chipsFor(ctx) {
    if (ctx.fresh && ctx.snapshot) {
      if (ctx.kind === 'inconclusive') return ['Why do the bands overlap?', 'What does fits both mean?', 'What is RMS vs Vpp?', 'What should I do next?'];
      if (ctx.kind === 'possible_input') return ['Why could this be IN?', 'Does this prove my probe is wrong?', 'Where should the probe be?', 'What is RMS vs Vpp?'];
      if (ctx.kind === 'consistent') return ['Why is the output smaller?', 'How is the cutoff calculated?', 'What does the phase mean?', 'Why does bigger R change the result?'];
      if (ctx.kind === 'mismatch') return ['Why is my reading outside both bands?', 'Did I use the wrong units?', 'Where should ground connect?', 'What should I do next?'];
      if (overlapOf(ctx.snapshot).overlap) return ['Why do the bands overlap?', 'What is the cutoff?', 'Why does bigger R change the result?', 'What should I do next?'];
      return ['What is the cutoff?', 'Why does bigger R change the result?', 'How do I measure OUT?', 'What is RMS vs Vpp?'];
    }
    if (ctx.kind === 'stale' || ctx.kind === 'loading') {
      return ['What is the cutoff?', 'Why does bigger R change the result?', 'What is RMS vs Vpp?', 'What should I do next?'];
    }
    if (ctx.kind === 'invalid' || ctx.kind === 'error') {
      return ['What is the cutoff?', 'Why does bigger R change the result?', 'What units are used?', 'What should I do next?'];
    }
    return ['What does this circuit do?', 'What is the cutoff?', 'Why does bigger R change the result?', 'What should I do next?'];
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
    var lastRevision = null;

    var notes = { guidance: null, answer: null, walk: null };
    var memory = { lastTopic: null };
    var lastAsk = null;
    var answerSignature = null;
    var chipsSignature = null;
    var walkRenderSig = null;
    var walk = {
      active: false,
      step: 'check',
      verdict: null,
      startProbe: null,
      startReading: null,
      startF: null,
      startR: null,
      targetF: null,
      confirmed: false,
      choice: null,
      feedback: '',
      feedbackOk: false
    };

    var speech = {
      supported: false,
      available: false,
      voices: [],
      selectedKey: null,
      rate: 1,
      state: 'idle',
      currentIndex: -1,
      currentCount: 3,
      token: 0,
      utterances: [],
      spokenKey: '',
      statusText: '',
      voiceListenerAttached: false,
      voiceListenerSynth: null
    };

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

    /* Side column: walkthrough and Ask */
    var side = make('div', 's2-coach-side');

    el.walk = make('section', 's2-coach-walkthrough');
    el.walk.setAttribute('data-coach', 'walkthrough');
    el.walk.setAttribute('aria-label', 'Guided walkthrough');
    el.walk.hidden = true;
    var walkHead = make('div', 's2-coach-walk-head');
    el.walkStep = make('span', 's2-coach-walk-step', 'Step 1 of 3');
    el.walkStep.setAttribute('data-coach', 'walk-step');
    el.walkCancel = make('button', 's2-coach-link', 'Cancel walkthrough');
    el.walkCancel.type = 'button';
    el.walkCancel.setAttribute('data-coach', 'walk-cancel');
    walkHead.appendChild(el.walkStep);
    walkHead.appendChild(el.walkCancel);
    el.walkTitle = make('h3', 's2-coach-walk-title', '');
    el.walkTitle.setAttribute('data-coach', 'walk-title');
    el.walkTitle.setAttribute('tabindex', '-1');
    el.walkBody = make('div', 's2-coach-walk-body');
    el.walkBody.setAttribute('data-coach', 'walk-body');
    el.walkActions = make('div', 's2-coach-walk-actions');
    el.walkActions.setAttribute('data-coach', 'walk-actions');
    el.walkNote = make('p', 's2-coach-bridge-note', '');
    el.walkNote.setAttribute('data-coach', 'walk-note');
    el.walkNote.setAttribute('role', 'status');
    el.walkNote.setAttribute('aria-live', 'polite');
    el.walkNote.hidden = true;
    el.walk.appendChild(walkHead);
    el.walk.appendChild(el.walkTitle);
    el.walk.appendChild(el.walkBody);
    el.walk.appendChild(el.walkActions);
    el.walk.appendChild(el.walkNote);
    side.appendChild(el.walk);

    var askSection = make('section', 's2-coach-ask');
    askSection.setAttribute('aria-label', 'Ask the guide');
    var askHead = make('h3', 's2-coach-subhead', 'Ask about this circuit');
    askSection.appendChild(askHead);
    el.askForm = make('form', 's2-coach-ask-form');
    el.askForm.setAttribute('data-coach', 'ask-form');
    el.askForm.setAttribute('novalidate', '');
    var askLabel = make('label', 's2-coach-label', 'Your question in English');
    askLabel.setAttribute('for', uid + '-ask');
    el.askForm.appendChild(askLabel);
    var askRow = make('div', 's2-coach-ask-row');
    el.askInput = make('input', 's2-coach-input');
    el.askInput.id = uid + '-ask';
    el.askInput.type = 'text';
    el.askInput.setAttribute('data-coach', 'ask-input');
    el.askInput.setAttribute('inputmode', 'text');
    el.askInput.setAttribute('autocomplete', 'off');
    el.askInput.setAttribute('spellcheck', 'false');
    el.askInput.setAttribute('maxlength', String(MAX_QUERY));
    el.askInput.setAttribute('placeholder', 'e.g. Why does bigger R change the output?');
    el.askInput.setAttribute('aria-describedby', uid + '-ask-help');
    el.askSubmit = make('button', 's2-coach-btn s2-coach-btn--dark', 'Ask');
    el.askSubmit.type = 'submit';
    el.askSubmit.setAttribute('data-coach', 'ask-submit');
    askRow.appendChild(el.askInput);
    askRow.appendChild(el.askSubmit);
    el.askForm.appendChild(askRow);
    var askHelp = make('p', 's2-coach-help', 'English questions only. The guide explains this RC workspace from the current snapshot; it does not grade or change the circuit on its own.');
    askHelp.id = uid + '-ask-help';
    el.askForm.appendChild(askHelp);
    askSection.appendChild(el.askForm);

    el.chips = make('div', 's2-coach-chips');
    el.chips.setAttribute('data-coach', 'chips');
    el.chips.setAttribute('role', 'group');
    el.chips.setAttribute('aria-label', 'Suggested questions');
    askSection.appendChild(el.chips);

    el.answer = make('section', 's2-coach-answer');
    el.answer.setAttribute('data-coach', 'answer');
    el.answer.setAttribute('role', 'region');
    el.answer.setAttribute('aria-live', 'polite');
    el.answer.setAttribute('aria-label', 'Guide answer');
    el.answer.setAttribute('tabindex', '-1');
    el.answer.hidden = true;
    var answerHead = make('div', 's2-coach-answer-head');
    var answerKicker = make('span', 's2-coach-answer-kicker', 'Guide answer');
    el.answerClear = make('button', 's2-coach-link', 'Clear answer');
    el.answerClear.type = 'button';
    el.answerClear.setAttribute('data-coach', 'answer-clear');
    answerHead.appendChild(answerKicker);
    answerHead.appendChild(el.answerClear);
    el.answerTitle = make('p', 's2-coach-answer-title', '');
    el.answerTitle.setAttribute('data-coach', 'answer-title');
    el.answerBody = make('div', 's2-coach-answer-body');
    el.answerBody.setAttribute('data-coach', 'answer-body');
    el.answerActions = make('div', 's2-coach-answer-actions');
    el.answerActions.setAttribute('data-coach', 'answer-actions');
    el.answerNote = make('p', 's2-coach-bridge-note', '');
    el.answerNote.setAttribute('data-coach', 'answer-note');
    el.answerNote.setAttribute('role', 'status');
    el.answerNote.setAttribute('aria-live', 'polite');
    el.answerNote.hidden = true;
    el.answerFollowups = make('div', 's2-coach-answer-followups');
    el.answerFollowups.setAttribute('data-coach', 'answer-followups');
    el.answerFollowups.setAttribute('role', 'group');
    el.answerFollowups.setAttribute('aria-label', 'Follow-up questions');
    el.answer.appendChild(answerHead);
    el.answer.appendChild(el.answerTitle);
    el.answer.appendChild(el.answerBody);
    el.answer.appendChild(el.answerActions);
    el.answer.appendChild(el.answerNote);
    el.answer.appendChild(el.answerFollowups);
    askSection.appendChild(el.answer);
    side.appendChild(askSection);

    var readSection = make('section', 's2-coach-read');
    readSection.setAttribute('aria-label', 'Read aloud');
    var readHead = make('div', 's2-coach-read-head');
    var readTitle = make('h3', 's2-coach-subhead', 'Read aloud');
    el.speechStatus = make('p', 's2-coach-read-status', '');
    el.speechStatus.id = uid + '-speech-status';
    el.speechStatus.setAttribute('data-coach', 'speech-status');
    el.speechStatus.setAttribute('role', 'status');
    el.speechStatus.setAttribute('aria-live', 'polite');
    readHead.appendChild(readTitle);
    readHead.appendChild(el.speechStatus);
    readSection.appendChild(readHead);
    var readControls = make('div', 's2-coach-read-controls');
    var voiceField = make('div', 's2-coach-field');
    var voiceLabelEl = make('label', 's2-coach-label', 'English voice');
    voiceLabelEl.setAttribute('for', uid + '-voice');
    el.voiceSelect = make('select', 's2-coach-select');
    el.voiceSelect.id = uid + '-voice';
    el.voiceSelect.setAttribute('data-coach', 'voice');
    el.voiceSelect.setAttribute('aria-describedby', uid + '-speech-note');
    voiceField.appendChild(voiceLabelEl);
    voiceField.appendChild(el.voiceSelect);
    var rateField = make('div', 's2-coach-field s2-coach-field--rate');
    var rateLabel = make('label', 's2-coach-label', 'Rate');
    rateLabel.setAttribute('for', uid + '-rate');
    el.rateSelect = make('select', 's2-coach-select');
    el.rateSelect.id = uid + '-rate';
    el.rateSelect.setAttribute('data-coach', 'rate');
    [['0.75', '0.75\u00d7'], ['1', '1\u00d7'], ['1.25', '1.25\u00d7'], ['1.5', '1.5\u00d7']].forEach(function (opt) {
      var option = make('option', '', opt[1]);
      option.value = opt[0];
      if (opt[0] === '1') option.selected = true;
      el.rateSelect.appendChild(option);
    });
    rateField.appendChild(rateLabel);
    rateField.appendChild(el.rateSelect);
    el.speechBtns = make('div', 's2-coach-speech-btns');
    el.speakStart = make('button', 's2-coach-btn s2-coach-btn--outline', 'Read aloud');
    el.speakStart.type = 'button';
    el.speakStart.setAttribute('data-coach', 'speak-start');
    el.speakStart.setAttribute('aria-describedby', uid + '-speech-note ' + uid + '-speech-status');
    el.speakPause = make('button', 's2-coach-btn s2-coach-btn--outline', 'Pause');
    el.speakPause.type = 'button';
    el.speakPause.setAttribute('data-coach', 'speak-pause');
    el.speakPause.hidden = true;
    el.speakResume = make('button', 's2-coach-btn s2-coach-btn--outline', 'Resume');
    el.speakResume.type = 'button';
    el.speakResume.setAttribute('data-coach', 'speak-resume');
    el.speakResume.hidden = true;
    el.speakStop = make('button', 's2-coach-btn s2-coach-btn--outline', 'Stop');
    el.speakStop.type = 'button';
    el.speakStop.setAttribute('data-coach', 'speak-stop');
    el.speakStop.hidden = true;
    el.speechBtns.appendChild(el.speakStart);
    el.speechBtns.appendChild(el.speakPause);
    el.speechBtns.appendChild(el.speakResume);
    el.speechBtns.appendChild(el.speakStop);
    readControls.appendChild(voiceField);
    readControls.appendChild(rateField);
    readControls.appendChild(el.speechBtns);
    readSection.appendChild(readControls);
    el.speechNote = make('p', 's2-coach-read-note', '');
    el.speechNote.id = uid + '-speech-note';
    el.speechNote.setAttribute('data-coach', 'speech-note');
    readSection.appendChild(el.speechNote);
    side.appendChild(readSection);

    layout.appendChild(side);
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
    el.walkStart.addEventListener('click', function () {
      if (destroyed || !isActive) return;
      startWalkthrough();
    });
    el.walkCancel.addEventListener('click', function () {
      if (destroyed || !isActive) return;
      cancelWalkthrough(true);
    });
    el.askForm.addEventListener('submit', function (event) {
      if (event && typeof event.preventDefault === 'function') event.preventDefault();
      if (destroyed || !isActive) return;
      askQuestion(el.askInput.value, 'form');
    });
    el.answerClear.addEventListener('click', function () {
      if (destroyed || !isActive) return;
      lastAsk = null;
      memory.lastTopic = null;
      answerSignature = null;
      renderAnswer(false);
      setNote('answer', '');
      focusElement(el.askInput);
    });
    el.speakStart.addEventListener('click', function () {
      if (destroyed || !isActive) return;
      startSpeech();
    });
    el.speakPause.addEventListener('click', function () {
      if (destroyed || !isActive) return;
      pauseSpeech();
    });
    el.speakResume.addEventListener('click', function () {
      if (destroyed || !isActive) return;
      resumeSpeech();
    });
    el.speakStop.addEventListener('click', function () {
      if (destroyed || !isActive) return;
      stopSpeech({ cancelSynth: true, status: 'Stopped reading.', clearHighlight: true });
    });
    el.voiceSelect.addEventListener('change', function () {
      if (destroyed || !isActive) return;
      var key = el.voiceSelect.value;
      var exists = speech.voices.some(function (v) { return v.key === key; });
      if (exists) speech.selectedKey = key;
      if (speech.state === 'idle') {
        speech.statusText = '';
      }
      updateSpeechStatus();
    });
    el.rateSelect.addEventListener('change', function () {
      if (destroyed || !isActive) return;
      var value = Number(el.rateSelect.value);
      if (Number.isFinite(value) && value >= 0.5 && value <= 2) speech.rate = value;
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

    function noteElement(region) {
      if (region === 'answer') return el.answerNote;
      if (region === 'walk') return el.walkNote;
      return el.bridgeNote;
    }

    function syncNote(region) {
      var node = noteElement(region);
      var entry = notes[region];
      if (!node) return;
      node.textContent = entry ? entry.text : '';
      node.hidden = !entry;
    }

    function setNote(region, text) {
      var key = region && noteElement(region) ? region : 'guidance';
      notes[key] = text ? { text: text, revision: ctx.revision } : null;
      syncNote(key);
    }

    function clearAllNotes() {
      ['guidance', 'answer', 'walk'].forEach(function (key) {
        notes[key] = null;
        syncNote(key);
      });
    }

    function canBridge(method) {
      return !!(bridge && typeof bridge === 'object' && typeof bridge[method] === 'function');
    }

    function runAction(action, event, region) {
      if (destroyed || !isActive) return;
      if (event && typeof event.preventDefault === 'function') event.preventDefault();
      if (!action) return;
      if (action.type === 'internal') {
        clearAllNotes();
        runInternalAction(action.name);
        return;
      }
      if (action.type !== 'bridge') return;
      var targetRegion = region && noteElement(region) ? region : 'guidance';
      clearAllNotes();
      if (!canBridge(action.method)) {
        setNote(targetRegion, 'That workspace action is unavailable here. Nothing was changed.');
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
        setNote(targetRegion, action.pendingText || ('Requested ' + action.label + '. Waiting for the workspace to confirm the new state.'));
      } else {
        setNote(targetRegion, 'The workspace did not accept that change. Nothing was altered; adjust the setting in the workspace and try again.');
      }
    }

    function makeActionButton(action, region) {
      var classes = 's2-coach-btn s2-coach-action' + (action.primary ? ' s2-coach-btn--dark' : ' s2-coach-btn--outline');
      var btn = make('button', classes, action.label);
      btn.type = 'button';
      btn.setAttribute('data-coach', 'action');
      btn.setAttribute('data-focus-key', actionFocusKey(action));
      btn.setAttribute('data-action-kind', action.type === 'bridge' ? action.method : 'internal');
      btn.setAttribute('data-action-region', region || 'guidance');
      if (action.type === 'bridge' && !canBridge(action.method)) {
        btn.hidden = true;
        return btn;
      }
      if (action.title) btn.setAttribute('title', action.title);
      btn.addEventListener('click', function (event) { runAction(action, event, region || 'guidance'); });
      return btn;
    }

    function renderActions(model) {
      var visible = (model.actions || []).filter(function (a) {
        return a.type !== 'bridge' || canBridge(a.method);
      });
      var buttons = visible.map(function (a) { return makeActionButton(a, 'guidance'); });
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

    /* ----------------------------- Ask box ------------------------------ */

    function walkEnv() {
      return {
        walk: {
          active: walk.active,
          stepNumber: walkStepNumber(walk.step),
          title: walk.active ? walkTitleFor(walk.step, walk.verdict) : ''
        }
      };
    }

    function renderChips() {
      var labels = chipsFor(ctx);
      var sig = labels.join('\u0001');
      if (sig === chipsSignature) return;
      chipsSignature = sig;
      var active = activeElement();
      var hadFocus = !!(active && el.chips.contains(active));
      var oldQuestion = hadFocus ? active.getAttribute('data-question') : null;
      while (el.chips.firstChild) el.chips.removeChild(el.chips.firstChild);
      labels.forEach(function (question) {
        var chip = make('button', 's2-coach-chip', question);
        chip.type = 'button';
        chip.setAttribute('data-coach', 'chip');
        chip.setAttribute('data-question', question);
        chip.addEventListener('click', function () {
          if (destroyed || !isActive) return;
          el.askInput.value = question;
          askQuestion(question, 'chip');
        });
        el.chips.appendChild(chip);
      });
      if (hadFocus && isActive && !destroyed) {
        var target = null;
        var nodes = el.chips.querySelectorAll('[data-question]');
        for (var i = 0; i < nodes.length; i++) {
          if (nodes[i].getAttribute('data-question') === oldQuestion) { target = nodes[i]; break; }
        }
        focusElement(target || el.askInput);
      }
    }

    function answerSignatureOf(ans) {
      return JSON.stringify({
        kind: ans.kind,
        title: ans.title,
        sections: ans.sections.map(function (s) {
          return { title: s.title, paragraphs: s.paragraphs };
        }),
        actions: (ans.actions || []).filter(function (a) { return a.type !== 'bridge' || canBridge(a.method); }).map(function (a) { return a.key + ':' + a.label; }),
        followUps: ans.followUps || []
      });
    }

    function renderAnswer(force) {
      if (!lastAsk) {
        el.answer.hidden = true;
        answerSignature = null;
        return;
      }
      var ans = lastAsk.answer;
      var sig = answerSignatureOf(ans);
      if (!force && sig === answerSignature) return;
      answerSignature = sig;
      el.answer.hidden = false;
      el.answerTitle.textContent = ans.title;
      while (el.answerBody.firstChild) el.answerBody.removeChild(el.answerBody.firstChild);
      ans.sections.forEach(function (section, index) {
        if (index > 0) {
          el.answerBody.appendChild(make('p', 's2-coach-answer-sub', 'Also asked: ' + section.title));
        }
        section.paragraphs.forEach(function (text) {
          el.answerBody.appendChild(make('p', '', text));
        });
      });
      var actionButtons = (ans.actions || []).filter(function (a) {
        return a.type !== 'bridge' || canBridge(a.method);
      }).map(function (a) { return makeActionButton(a, 'answer'); });
      replaceChildrenKeepingFocus(el.answerActions, actionButtons, el.answer);
      var followNodes = [];
      if ((ans.followUps || []).length) {
        followNodes.push(make('span', 's2-coach-followup-label', 'Follow-up'));
        ans.followUps.forEach(function (question) {
          var chip = make('button', 's2-coach-chip', question);
          chip.type = 'button';
          chip.setAttribute('data-coach', 'followup');
          chip.setAttribute('data-focus-key', 'answer-followup-' + question.toLowerCase().replace(/[^a-z0-9]+/g, '-'));
          chip.addEventListener('click', function () {
            if (destroyed || !isActive) return;
            el.askInput.value = question;
            askQuestion(question, 'followup');
          });
          followNodes.push(chip);
        });
      }
      replaceChildrenKeepingFocus(el.answerFollowups, followNodes, el.answer);
    }

    function askQuestion(rawText, source) {
      if (destroyed || !isActive) return;
      var raw = String(rawText == null ? '' : rawText);
      var ans = answerQuestion(raw, ctx, memory, lastModel, walkEnv());
      lastAsk = { raw: raw, answer: ans, source: source || 'ask' };
      if (ans.topic && (ans.kind === 'topic' || ans.kind === 'followup')) {
        memory.lastTopic = ans.topic;
      }
      setNote('answer', '');
      renderAnswer(true);
    }

    function refreshAnswer() {
      if (!lastAsk) return;
      var ans = answerQuestion(lastAsk.raw, ctx, memory, lastModel, walkEnv());
      lastAsk.answer = ans;
      renderAnswer(false);
    }

    /* --------------------------- Walkthrough ---------------------------- */

    function walkStepNumber(step) {
      if (step === 'check') return 1;
      if (step === 'follow') return 2;
      return 3;
    }

    function walkTitleFor(step, verdict) {
      if (step === 'check') return 'Check a reading at this setting';
      if (step === 'follow') {
        if (verdict === 'inconclusive') return 'Separate the overlapping bands';
        if (verdict === 'possible_input') return 'Compare the IN probe view';
        if (verdict === 'consistent') return 'Compare the probe views';
        return 'Recheck probe, ground and units';
      }
      if (step === 'reflect') return 'Explain the result in one sentence';
      return 'Walkthrough complete';
    }

    function hasCheckedResult(c) {
      return !!(c.fresh && c.verdict && c.reading !== null);
    }

    function captureWalkBaseline(c) {
      walk.verdict = c.verdict;
      walk.startProbe = c.probe;
      walk.startReading = c.reading;
      walk.startF = c.f;
      walk.startR = c.r;
      walk.targetF = c.suggested;
      walk.confirmed = false;
      walk.choice = null;
      walk.feedback = '';
      walk.feedbackOk = false;
    }

    function resetWalkFields() {
      walk.step = 'check';
      walk.verdict = null;
      walk.startProbe = null;
      walk.startReading = null;
      walk.startF = null;
      walk.startR = null;
      walk.targetF = null;
      walk.confirmed = false;
      walk.choice = null;
      walk.feedback = '';
      walk.feedbackOk = false;
    }

    function startWalkthrough() {
      if (destroyed || !isActive || walk.active) return;
      walk.active = true;
      resetWalkFields();
      if (hasCheckedResult(ctx)) {
        captureWalkBaseline(ctx);
        walk.step = 'follow';
      } else {
        walk.step = 'check';
      }
      notes.walk = null;
      syncNote('walk');
      walkRenderSig = null;
      renderWalkthrough({ focus: 'title', force: true });
    }

    function cancelWalkthrough(focusStart) {
      if (!walk.active) return;
      walk.active = false;
      resetWalkFields();
      notes.walk = null;
      syncNote('walk');
      walkRenderSig = null;
      renderWalkthrough({ force: true });
      if (focusStart) focusElement(el.walkStart);
    }

    function advanceWalkthrough() {
      if (!walk.active || !isActive) return false;
      var changed = false;
      if (walk.step === 'check') {
        if (hasCheckedResult(ctx)) {
          captureWalkBaseline(ctx);
          walk.step = 'follow';
          changed = true;
        }
      } else if (walk.step === 'follow') {
        if (walk.verdict === 'inconclusive') {
          if (ctx.fresh && (ctx.f !== walk.startF || ctx.r !== walk.startR)) {
            walk.step = 'reflect';
            changed = true;
          }
        } else if (walk.verdict === 'possible_input' || walk.verdict === 'consistent') {
          if (ctx.probe !== walk.startProbe) {
            walk.step = 'reflect';
            changed = true;
          }
        } else if (walk.verdict === 'mismatch') {
          var switchedToOut = ctx.probe === 'out' && walk.startProbe !== 'out';
          var newReading = ctx.fresh && hasCheckedResult(ctx) && ctx.reading !== walk.startReading && ctx.probe !== 'in';
          if (walk.confirmed || switchedToOut || newReading) {
            walk.step = 'reflect';
            changed = true;
          }
        }
      }
      return changed;
    }

    function runWalkReflection() {
      if (!walk.active || walk.step !== 'reflect') return;
      if (!walk.choice) {
        walk.feedback = 'Choose one answer first, then press Check answer.';
        walk.feedbackOk = false;
        renderWalkthrough({ focus: 'feedback', force: true });
        return;
      }
      if (walk.choice === 'a') {
        walk.step = 'done';
        walk.feedback = '';
        walk.feedbackOk = true;
        renderWalkthrough({ focus: 'title', force: true });
        return;
      }
      if (walk.choice === 'b') {
        walk.feedback = 'Not quite: R1 does not block only DC, and at this setting the low-pass output is not larger than the input. C1 shunts more signal to ground as frequency rises.';
      } else {
        walk.feedback = 'Not quite: a reading that fits the IN band is compatible with the input, but it never proves the probe is connected to the wrong node.';
      }
      walk.feedbackOk = false;
      renderWalkthrough({ focus: 'feedback', force: true });
    }

    function runInternalAction(name) {
      if (name === 'walk-start') {
        startWalkthrough();
      } else if (name === 'walk-focus') {
        if (walk.active) focusElement(el.walkTitle);
      } else if (name === 'walk-confirm') {
        if (!walk.active || walk.step !== 'follow') return;
        walk.confirmed = true;
        walk.step = 'reflect';
        walk.feedback = '';
        walk.feedbackOk = false;
        renderWalkthrough({ focus: 'title', force: true });
      } else if (name === 'walk-answer-check') {
        runWalkReflection();
      } else if (name === 'walk-close') {
        cancelWalkthrough(true);
      }
    }

    function renderWalkthrough(opts) {
      opts = opts || {};
      if (!walk.active) {
        el.walk.hidden = true;
        el.walkStart.hidden = false;
        walkRenderSig = null;
        el.walkBody.replaceChildren();
        el.walkActions.replaceChildren();
        el.walkFeedback = null;
        return;
      }
      el.walk.hidden = false;
      el.walkStart.hidden = true;
      var sig = [
        walk.active, walk.step, walk.verdict, ctx.kind, ctx.r, ctx.f, ctx.probe, ctx.reading, ctx.suggested,
        walk.feedback, walk.feedbackOk, walk.choice, walk.startReading, walk.startF, walk.startR, walk.startProbe,
        walk.targetF, walk.confirmed, canBridge('setCircuit'), canBridge('setProbe')
      ].join('|');
      if (!opts.force && sig === walkRenderSig) return;
      walkRenderSig = sig;

      var active = activeElement();
      var bodyHadFocus = !!(active && (el.walkBody.contains(active) || el.walkActions.contains(active)));
      var oldKey = bodyHadFocus && active.getAttribute ? active.getAttribute('data-focus-key') : null;

      el.walkStep.textContent = walk.step === 'done' ? 'Step 3 of 3 ' + SYM.mid + ' Complete' : 'Step ' + walkStepNumber(walk.step) + ' of 3';
      el.walkCancel.textContent = walk.step === 'done' ? 'Close' : 'Cancel walkthrough';
      el.walkTitle.textContent = walkTitleFor(walk.step, walk.verdict);

      while (el.walkBody.firstChild) el.walkBody.removeChild(el.walkBody.firstChild);
      while (el.walkActions.firstChild) el.walkActions.removeChild(el.walkActions.firstChild);
      el.walkFeedback = null;
      var walkActions = [];

      if (walk.step === 'check') {
        var startText = 'Enter the OUT peak-to-peak voltage in the workspace and press Check at ' +
          (ctx.r !== null ? fmtOhm(ctx.r) : 'the current R1') + ' and ' + (ctx.f !== null ? fmtHz(ctx.f) : 'the current frequency') +
          '. This step advances when a checked result appears for the current settings.';
        el.walkBody.appendChild(make('p', '', startText));
        if (ctx.kind === 'stale' || ctx.kind === 'loading') {
          el.walkBody.appendChild(make('p', '', 'Waiting for the preview at the current setting to finish before a check can be interpreted.'));
        } else if (ctx.kind === 'error' || ctx.kind === 'invalid') {
          el.walkBody.appendChild(make('p', '', 'The workspace preview is not available yet. Fix or retry the setting in the workspace first; the walkthrough waits here.'));
        }
      } else if (walk.step === 'follow') {
        if (walk.verdict === 'inconclusive') {
          var target = walk.targetF;
          var canTarget = Number.isFinite(target) && target >= F_MIN && target <= F_MAX && target !== ctx.f &&
            ctx.r !== null && ctx.r >= R_MIN && ctx.r <= R_MAX;
          var incText = 'Your ' + fmtVpp(walk.startReading) + ' reading fit both bands at ' + fmtOhm(walk.startR) + ' and ' + fmtHz(walk.startF) + '. ' +
            (Number.isFinite(target) && target >= F_MIN && target <= F_MAX
              ? 'Use Try ' + fmtHz(target) + ' or raise the frequency until the OUT band sits clear of the IN band; this step advances when a new preview matches the changed setting.'
              : 'Change the frequency or resistance until the OUT band sits clear of the IN band; this step advances when a new preview matches the changed setting.');
          el.walkBody.appendChild(make('p', '', incText));
          if (ctx.kind === 'stale' || ctx.kind === 'loading') {
            el.walkBody.appendChild(make('p', '', 'Waiting for the workspace preview at the new setting.'));
          }
          if (canTarget) {
            walkActions.push(makeSetCircuitAction('walk-try-' + target, 'Try ' + fmtHz(target), ctx.r, target,
              'Requested ' + fmtHz(target) + '. Waiting for the workspace preview at the new setting.'));
          } else if (ctx.kind === 'preview' || ctx.kind === 'stale' || ctx.kind === 'loading') {
            walkActions.push(nominalAction(ctx));
          }
        } else if (walk.verdict === 'possible_input' || walk.verdict === 'consistent') {
          var probeText = walk.verdict === 'possible_input'
            ? 'A reading that fits IN does not prove the probe is wrong; it only shows compatibility. Switch the probe highlight to compare the two points, then measure again at OUT across C1 to ground. This step advances when the probe selection changes.'
            : 'This reading agrees with the simulated OUT band. Switch the probe highlight to inspect the other node; selecting IN only changes the highlighted trace and does not prove or change physical wiring. This step advances when the probe selection changes.';
          el.walkBody.appendChild(make('p', '', probeText));
          walkActions.push(probeCompareAction(ctx, 'Compare IN probe', 'Switch probe to OUT'));
        } else {
          el.walkBody.appendChild(make('p', '', 'Confirm the probe is at OUT across C1, the ground clip is on the 0 V node, and the reading is in Vpp (not Vrms or peak). This step advances after you switch the probe to OUT, enter a new checked reading in the workspace, or confirm below.'));
          walkActions.push(probeOutAction(ctx));
          walkActions.push({ type: 'internal', key: 'walk-confirm', label: 'I checked probe, ground and units', name: 'walk-confirm' });
        }
      } else if (walk.step === 'reflect') {
        var fieldset = make('fieldset', 's2-coach-walk-fieldset');
        var legend = make('legend', 's2-coach-walk-legend', 'Why is OUT affected at this setting?');
        fieldset.appendChild(legend);
        var options = [
          { value: 'a', text: 'The capacitor\u2019s reactance falls as frequency rises, so OUT is attenuated more and lags IN.' },
          { value: 'b', text: 'The resistor blocks only DC, so OUT must always be larger than IN.' },
          { value: 'c', text: 'A reading that fits the IN band proves the probe is connected to the wrong node.' }
        ];
        options.forEach(function (opt) {
          var label = make('label', 's2-coach-walk-option');
          var input = make('input');
          input.type = 'radio';
          input.name = uid + '-walk-radio';
          input.value = opt.value;
          input.checked = walk.choice === opt.value;
          input.addEventListener('change', function () {
            if (destroyed || !isActive) return;
            if (input.checked) {
              walk.choice = opt.value;
              if (walk.feedback) {
                walk.feedback = '';
                walk.feedbackOk = false;
                if (el.walkFeedback) {
                  el.walkFeedback.textContent = '';
                  el.walkFeedback.hidden = true;
                }
              }
            }
          });
          label.appendChild(input);
          label.appendChild(make('span', '', opt.text));
          fieldset.appendChild(label);
        });
        el.walkBody.appendChild(fieldset);
        if (walk.feedback) {
          el.walkFeedback = make('p', 's2-coach-walk-feedback' + (walk.feedbackOk ? ' s2-coach-ok' : ''), walk.feedback);
          el.walkFeedback.setAttribute('data-coach', 'walk-feedback');
          el.walkFeedback.setAttribute('role', 'status');
          el.walkFeedback.setAttribute('aria-live', 'polite');
          el.walkFeedback.setAttribute('tabindex', '-1');
          el.walkBody.appendChild(el.walkFeedback);
        }
        walkActions.push({ type: 'internal', key: 'walk-answer-check', label: 'Check answer', name: 'walk-answer-check', primary: true });
      } else {
        el.walkBody.appendChild(make('p', '', 'You checked a reading, followed what the result means, and explained the physical reason. The guide keeps updating with the workspace state; explore another setting or reset in the workspace when ready.'));
        walkActions.push({ type: 'internal', key: 'walk-close', label: 'Close walkthrough', name: 'walk-close', primary: true });
      }

      var renderedActions = walkActions.filter(function (a) {
        return a && (a.type !== 'bridge' || canBridge(a.method));
      }).map(function (a) { return makeActionButton(a, 'walk'); });
      renderedActions.forEach(function (btn) { el.walkActions.appendChild(btn); });

      if (isActive && !destroyed) {
        if (opts.focus === 'title') {
          focusElement(el.walkTitle);
        } else if (opts.focus === 'feedback') {
          focusElement(el.walkFeedback || el.walkTitle);
        } else if (bodyHadFocus) {
          var same = oldKey ? findFocusKey(el.walkActions, oldKey) : null;
          focusElement(same || el.walkTitle);
        }
      }
    }

    /* ----------------------------- Read aloud --------------------------- */

    function getSynth() {
      try {
        var synth = window.speechSynthesis;
        return synth && typeof synth === 'object' ? synth : null;
      } catch (error) {
        return null;
      }
    }

    function getUtteranceCtor() {
      try {
        return typeof window.SpeechSynthesisUtterance === 'function' ? window.SpeechSynthesisUtterance : null;
      } catch (error) {
        return null;
      }
    }

    function speechSupportedNow() {
      var synth = getSynth();
      var Ctor = getUtteranceCtor();
      return !!(synth && Ctor &&
        typeof synth.speak === 'function' && typeof synth.cancel === 'function' &&
        typeof synth.getVoices === 'function' && typeof synth.pause === 'function' && typeof synth.resume === 'function');
    }

    function selectedVoiceEntry() {
      for (var i = 0; i < speech.voices.length; i++) {
        if (speech.voices[i].key === speech.selectedKey) return speech.voices[i];
      }
      return speech.voices.length ? speech.voices[0] : null;
    }

    function voiceLabel(entry) {
      return entry ? entry.name + ' (' + entry.lang + ')' : 'no local English voice';
    }

    function speechSentences() {
      if (lastModel && lastModel.sentences) {
        return lastModel.sentences.slice(0, 3).map(function (s) { return String(s); });
      }
      return [el.obsSpan.textContent, el.expSpan.textContent, el.nextSpan.textContent];
    }

    function updateSentenceHighlight(index) {
      speech.currentIndex = index;
      var spans = [el.obsSpan, el.expSpan, el.nextSpan];
      spans.forEach(function (span, i) {
        var on = index === i;
        span.classList.toggle('s2-coach-speaking', on);
        if (on) span.setAttribute('data-speaking', 'true');
        else span.removeAttribute('data-speaking');
      });
    }

    function voiceChangedHandler() {
      if (destroyed || !isActive) return;
      refreshVoices();
    }

    function detachVoiceListener() {
      if (speech.voiceListenerAttached && speech.voiceListenerSynth &&
          typeof speech.voiceListenerSynth.removeEventListener === 'function') {
        try { speech.voiceListenerSynth.removeEventListener('voiceschanged', voiceChangedHandler); } catch (error) {}
      }
      speech.voiceListenerAttached = false;
      speech.voiceListenerSynth = null;
    }

    function attachVoiceListener() {
      var synth = getSynth();
      if (!synth || typeof synth.addEventListener !== 'function' || !speechSupportedNow()) return;
      if (speech.voiceListenerAttached && speech.voiceListenerSynth === synth) return;
      detachVoiceListener();
      try {
        synth.addEventListener('voiceschanged', voiceChangedHandler);
        speech.voiceListenerAttached = true;
        speech.voiceListenerSynth = synth;
      } catch (error) {
        speech.voiceListenerAttached = false;
        speech.voiceListenerSynth = null;
      }
    }

    function renderVoiceOptions() {
      while (el.voiceSelect.firstChild) el.voiceSelect.removeChild(el.voiceSelect.firstChild);
      if (!speech.available) {
        var none = make('option', '', speech.supported ? 'No local English voice' : 'Not available');
        none.value = '';
        el.voiceSelect.appendChild(none);
        el.voiceSelect.disabled = true;
        el.voiceSelect.value = '';
        return;
      }
      speech.voices.forEach(function (entry) {
        var option = make('option', '', entry.name + ' (' + entry.lang + ')');
        option.value = entry.key;
        if (entry.key === speech.selectedKey) option.selected = true;
        el.voiceSelect.appendChild(option);
      });
      el.voiceSelect.disabled = false;
      el.voiceSelect.value = speech.selectedKey || speech.voices[0].key;
    }

    function syncSpeechControls() {
      var active = activeElement();
      var focusWasBtn = !!(active && el.speechBtns.contains(active));
      var focusedBtnKey = focusWasBtn && active.getAttribute ? active.getAttribute('data-coach') : null;
      var focusWasSelect = !!(active && (active === el.voiceSelect || active === el.rateSelect));

      if (!speech.available) {
        el.speakStart.hidden = false;
        el.speakStart.disabled = true;
        el.speakStart.setAttribute('aria-disabled', 'true');
        el.speakPause.hidden = true;
        el.speakResume.hidden = true;
        el.speakStop.hidden = true;
        el.rateSelect.disabled = true;
      } else {
        el.speakStart.disabled = false;
        el.speakStart.removeAttribute('aria-disabled');
        el.rateSelect.disabled = false;
        el.speakPause.hidden = speech.state !== 'speaking';
        el.speakResume.hidden = speech.state !== 'paused';
        el.speakStop.hidden = speech.state === 'idle';
        el.speakStart.hidden = speech.state !== 'idle';
      }

      if (isActive && !destroyed) {
        if (focusWasBtn) {
          var stillVisible = null;
          if (focusedBtnKey) {
            var candidate = el.speechBtns.querySelector('[data-coach="' + focusedBtnKey + '"]');
            if (candidate && !candidate.hidden && !candidate.disabled) stillVisible = candidate;
          }
          if (!stillVisible) {
            var target = null;
            if (!speech.available) target = el.guidance;
            else if (speech.state === 'speaking') target = el.speakPause;
            else if (speech.state === 'paused') target = el.speakResume;
            else target = el.speakStart.hidden ? el.speakStop : el.speakStart;
            if (target) focusElement(target);
          }
        } else if (focusWasSelect && !speech.available) {
          focusElement(el.guidance);
        }
      }
    }

    function updateSpeechStatus() {
      var defaultNote = 'Read aloud uses only an English voice marked localService === true by this browser; it starts only when you press Read aloud. The three sentences above are the text walkthrough.';
      var text;
      var note = defaultNote;
      var selected = selectedVoiceEntry();
      if (!speech.supported) {
        text = 'Read aloud unavailable: this browser does not provide speech synthesis. Use the three sentences above as your text walkthrough.';
        note = 'Text walkthrough: read the three sentences above without audio. No microphone, remote voice or download is used.';
      } else if (!speech.available) {
        text = 'Read aloud unavailable: no local English voice was found (localService === true and language tag en or en-*). Use the three sentences above as your text walkthrough.';
        note = 'Text walkthrough: read the three sentences above without audio. No microphone, remote voice or download is used.';
      } else if (speech.state === 'speaking') {
        text = 'Reading sentence ' + (Math.max(0, speech.currentIndex) + 1) + ' of ' + speech.currentCount + ' with ' + voiceLabel(selected) + '.';
      } else if (speech.state === 'paused') {
        text = 'Paused at sentence ' + (Math.max(0, speech.currentIndex) + 1) + ' of ' + speech.currentCount + '. Press Resume to continue or Stop to end.';
      } else {
        text = speech.statusText || ('Ready to read the three sentences above with ' + voiceLabel(selected) + '.');
      }
      el.speechStatus.textContent = text;
      el.speechNote.textContent = note;
    }

    function refreshVoices() {
      var synth = getSynth();
      speech.supported = speechSupportedNow();
      var voices = [];
      if (speech.supported) {
        var list = [];
        try { list = synth.getVoices(); } catch (error) { list = []; }
        if (Array.isArray(list)) {
          var seen = {};
          list.forEach(function (voice) {
            if (!voice || voice.localService !== true) return;
            var lang = typeof voice.lang === 'string' ? voice.lang.trim() : '';
            if (!/^en(?:-|$)/i.test(lang)) return;
            var key = [typeof voice.voiceURI === 'string' ? voice.voiceURI : '', typeof voice.name === 'string' ? voice.name : '', lang].join('|');
            if (seen[key]) return;
            seen[key] = true;
            voices.push({
              voice: voice,
              key: key,
              name: typeof voice.name === 'string' && voice.name.trim() ? voice.name.trim() : 'English local voice',
              lang: lang
            });
          });
        }
      }
      speech.voices = voices;
      var previous = speech.selectedKey;
      speech.selectedKey = null;
      if (voices.length) {
        var keep = false;
        if (previous) {
          for (var i = 0; i < voices.length; i++) if (voices[i].key === previous) keep = true;
        }
        speech.selectedKey = keep ? previous : voices[0].key;
      }
      speech.available = speech.supported && voices.length > 0;
      if (!speech.available && speech.state !== 'idle') {
        speech.token += 1;
        if (synth && typeof synth.cancel === 'function') { try { synth.cancel(); } catch (error) {} }
        speech.utterances = [];
        speech.state = 'idle';
        updateSentenceHighlight(-1);
      }
      if (speech.state === 'idle') speech.statusText = '';
      renderVoiceOptions();
      syncSpeechControls();
      updateSpeechStatus();
    }

    function stopSpeech(opts) {
      opts = opts || {};
      speech.token += 1;
      if (opts.cancelSynth) {
        var synth = getSynth();
        if (synth && typeof synth.cancel === 'function') { try { synth.cancel(); } catch (error) {} }
      }
      speech.utterances = [];
      speech.state = 'idle';
      if (opts.clearHighlight !== false) updateSentenceHighlight(-1);
      if (opts.status !== undefined) speech.statusText = opts.status;
      syncSpeechControls();
      updateSpeechStatus();
    }

    function finishSpeech(token) {
      if (token !== speech.token) return;
      speech.token += 1;
      speech.utterances = [];
      speech.state = 'idle';
      updateSentenceHighlight(-1);
      speech.statusText = 'Finished reading the guidance.';
      syncSpeechControls();
      updateSpeechStatus();
    }

    function failSpeech(token, detail) {
      if (token !== speech.token) return;
      speech.token += 1;
      var synth = getSynth();
      if (synth && typeof synth.cancel === 'function') { try { synth.cancel(); } catch (error) {} }
      speech.utterances = [];
      speech.state = 'idle';
      updateSentenceHighlight(-1);
      var safe = detail ? String(detail).replace(/\s+/g, ' ').slice(0, 80) : '';
      speech.statusText = 'Read aloud failed' + (safe ? ' (' + safe + ')' : '') + '. Use the three sentences above as your text walkthrough.';
      syncSpeechControls();
      updateSpeechStatus();
    }

    function startSpeech() {
      if (destroyed || !isActive) return;
      refreshVoices();
      if (!speech.available) {
        syncSpeechControls();
        updateSpeechStatus();
        return;
      }
      var synth = getSynth();
      var Ctor = getUtteranceCtor();
      var entry = selectedVoiceEntry();
      if (!synth || !Ctor || !entry) {
        failSpeech(speech.token, 'voice unavailable');
        return;
      }
      var parts = speechSentences().filter(function (text) { return typeof text === 'string' && text.length > 0; });
      if (!parts.length) return;
      speech.token += 1;
      var token = speech.token;
      try { synth.cancel(); } catch (error) {}
      speech.utterances = [];
      speech.state = 'speaking';
      speech.currentCount = parts.length;
      speech.currentIndex = 0;
      speech.spokenKey = parts.join('\u0001');
      speech.statusText = '';
      updateSentenceHighlight(0);
      syncSpeechControls();
      updateSpeechStatus();
      for (var i = 0; i < parts.length; i++) {
        if (speech.token !== token) break;
        var utterance;
        try {
          utterance = new Ctor(parts[i]);
        } catch (error) {
          failSpeech(token, 'could not create utterance');
          break;
        }
        try {
          utterance.lang = entry.lang;
          utterance.voice = entry.voice;
          utterance.rate = speech.rate;
          utterance.pitch = 1;
          utterance.volume = 1;
        } catch (propError) {}
        (function (index, u) {
          u.onstart = function () {
            if (token !== speech.token || destroyed || !isActive) return;
            speech.currentIndex = index;
            updateSentenceHighlight(index);
            updateSpeechStatus();
          };
          u.onend = function () {
            if (token !== speech.token || destroyed || !isActive) return;
            if (index === parts.length - 1) finishSpeech(token);
          };
          u.onerror = function (event) {
            if (token !== speech.token || destroyed || !isActive) return;
            var code = event && event.error ? String(event.error) : '';
            if (code === 'canceled' || code === 'interrupted') return;
            failSpeech(token, code || 'voice error');
          };
        })(i, utterance);
        speech.utterances.push(utterance);
        try {
          synth.speak(utterance);
        } catch (error) {
          failSpeech(token, error && error.message ? error.message : 'speak failed');
          break;
        }
      }
    }

    function pauseSpeech() {
      if (destroyed || !isActive || speech.state !== 'speaking' || !speech.available) return;
      var synth = getSynth();
      if (!synth || typeof synth.pause !== 'function') {
        failSpeech(speech.token, 'pause unavailable');
        return;
      }
      var token = speech.token;
      try { synth.pause(); } catch (error) { failSpeech(token, 'pause failed'); return; }
      if (token !== speech.token) return;
      speech.state = 'paused';
      speech.statusText = '';
      syncSpeechControls();
      updateSpeechStatus();
    }

    function resumeSpeech() {
      if (destroyed || !isActive || speech.state !== 'paused' || !speech.available) return;
      var synth = getSynth();
      if (!synth || typeof synth.resume !== 'function') {
        failSpeech(speech.token, 'resume unavailable');
        return;
      }
      var token = speech.token;
      try { synth.resume(); } catch (error) { failSpeech(token, 'resume failed'); return; }
      if (token !== speech.token) return;
      speech.state = 'speaking';
      speech.statusText = '';
      syncSpeechControls();
      updateSpeechStatus();
    }

    function speechOnHide() {
      if (speech.state !== 'idle' || speech.utterances.length) {
        speech.token += 1;
        var synth = getSynth();
        if (synth && typeof synth.cancel === 'function') { try { synth.cancel(); } catch (error) {} }
        speech.utterances = [];
        speech.state = 'idle';
        updateSentenceHighlight(-1);
      }
      speech.statusText = '';
      detachVoiceListener();
      syncSpeechControls();
      updateSpeechStatus();
    }

    /* ------------------------------ update ------------------------------ */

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

      if (lastRevision !== null && ctx.revision !== lastRevision) {
        clearAllNotes();
      }
      lastRevision = ctx.revision;

      var model = buildGuidance(ctx);
      var changed = lastGuidanceSignature !== null && model.signature !== lastGuidanceSignature;
      var shouldAnimate = wasActive && isActive && changed;
      lastGuidanceSignature = model.signature;
      lastModel = model;

      renderGuidance(model, shouldAnimate, changed);
      renderLayers(false);
      renderChips();

      if (walk.active) {
        advanceWalkthrough();
        renderWalkthrough({});
      } else {
        renderWalkthrough({});
      }
      refreshAnswer();

      if (!isActive) {
        speechOnHide();
      } else if (!wasActive) {
        attachVoiceListener();
        speech.statusText = '';
        refreshVoices();
      } else {
        var speechKey = model.sentences.join('\u0001');
        if (speech.state !== 'idle' && speechKey !== speech.spokenKey) {
          stopSpeech({
            cancelSynth: true,
            status: 'The guidance changed. Press Read aloud to hear the updated text.',
            clearHighlight: true
          });
        }
      }

      if (!isActive) cancelGuidanceAnim();
    }

    function destroy() {
      if (destroyed) return;
      speech.token += 1;
      if (speech.state !== 'idle' || speech.utterances.length) {
        var synth = getSynth();
        if (synth && typeof synth.cancel === 'function') { try { synth.cancel(); } catch (error) {} }
      }
      speech.utterances = [];
      speech.state = 'idle';
      detachVoiceListener();
      updateSentenceHighlight(-1);
      destroyed = true;
      isActive = false;
      cancelGuidanceAnim();
      if (wrap.parentNode) wrap.parentNode.removeChild(wrap);
    }

    /* Initial render */
    update(null);

    return {
      update: update,
      destroy: destroy
    };
  }
  window.ScopeCoach = Object.freeze({ mount: mount });
})();

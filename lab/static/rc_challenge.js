/*
 * ScopeSense Sprint 2 - Predict (branch 03 challenge)
 * Non-module classic script. Exposes exactly one object:
 *   window.ScopeChallenge = { mount(root, bridge) }
 *
 * The module is self-contained. It never fetches, reads storage, reads outside its
 * own root, calls the bridge from update(), or keeps global listeners. All circuit
 * changes happen only from an explicit user action. Revealed numbers always come
 * from a matching S1 preview snapshot supplied by the host.
 */
(function () {
  'use strict';

  if (typeof window === 'undefined' || typeof document === 'undefined') return;

  var KEY = 'challenge';
  var R_MIN = 220;
  var R_MAX = 4700;
  var F_MIN = 50;
  var F_MAX = 5000;
  var DEFAULT_TOL = 0.05;
  var DEFAULT_VPP = 2;
  var CUTOFF_DB = -3.010299956639812;
  var CUTOFF_NEAR_DB = 0.5;
  var EPS = 1e-9;
  var TRACK_X0 = 44;
  var TRACK_X1 = 300;

  /* Deterministic hardware values inside the supported range (E6-style steps). */
  var R_VALUES = [1000, 2200, 1500, 3300, 4700, 680, 470, 330, 220];
  var PROBE_VARIANTS = ['both', 'out', 'in', 'neither'];

  var ICON_MATCH = '<svg class="s2-challenge-verdict-icon" viewBox="0 0 20 20" width="18" height="18" aria-hidden="true" focusable="false"><path d="M4 10.5l4 4 8-9" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  var ICON_DIFF = '<svg class="s2-challenge-verdict-icon" viewBox="0 0 20 20" width="18" height="18" aria-hidden="true" focusable="false"><path d="M4 10h12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>';

  var instanceSeq = 0;

  /* ------------------------------------------------------------------ */
  /* Small, pure helpers                                                 */
  /* ------------------------------------------------------------------ */

  function isNum(value) {
    return typeof value === 'number' && Number.isFinite(value);
  }

  function clamp(value, low, high) {
    return Math.min(high, Math.max(low, value));
  }

  function roundTo(value, digits) {
    var base = Math.pow(10, digits);
    return Math.round(value * base) / base;
  }

  function trimZeros(text) {
    return text.indexOf('.') >= 0 ? text.replace(/\.?0+$/, '') : text;
  }

  function rotateList(list, offset) {
    var n = list.length;
    if (!n) return [];
    var k = ((Math.floor(offset) % n) + n) % n;
    return list.slice(k).concat(list.slice(0, k));
  }

  function formatOhm(value) {
    if (!isNum(value) || value < 0) return '\u2014';
    if (value >= 1000) return trimZeros((value / 1000).toFixed(2)) + ' k\u03a9';
    return trimZeros(value.toFixed(value >= 100 ? 1 : 2)) + ' \u03a9';
  }

  function formatHz(value) {
    if (!isNum(value) || value <= 0) return '\u2014';
    if (value >= 1000000) return trimZeros((value / 1000000).toFixed(2)) + ' MHz';
    if (value >= 1000) return trimZeros((value / 1000).toFixed(2)) + ' kHz';
    return trimZeros(value.toFixed(value >= 100 ? 1 : 2)) + ' Hz';
  }

  function formatVpp(value) {
    if (!isNum(value) || value < 0) return '\u2014';
    return (Math.abs(value) < 0.005 ? 0 : value).toFixed(2) + ' Vpp';
  }

  function formatDb(value) {
    if (!isNum(value)) return '\u2014';
    var safe = Math.abs(value) < 0.005 ? 0 : value;
    return safe.toFixed(2) + ' dB';
  }

  function formatFarad(value) {
    if (!isNum(value) || value <= 0) return '\u2014';
    if (value >= 1e-9) return trimZeros((value * 1e9).toFixed(2)) + ' nF';
    if (value >= 1e-12) return trimZeros((value * 1e12).toFixed(2)) + ' pF';
    return trimZeros(value.toExponential(2)) + ' F';
  }

  function formatBand(band) {
    if (!Array.isArray(band) || band.length !== 2) return '\u2014';
    return '[' + band[0].toFixed(2) + ', ' + band[1].toFixed(2) + '] Vpp';
  }

  function formatRange(range) {
    if (!Array.isArray(range) || range.length !== 2) return '\u2014';
    if (Math.abs(range[1] - range[0]) < 0.005) return range[0].toFixed(2) + ' Vpp';
    return '[' + range[0].toFixed(2) + ', ' + range[1].toFixed(2) + ']';
  }

  function formatInputNumber(value) {
    if (!isNum(value)) return '';
    return trimZeros(value.toFixed(2));
  }

  function niceHz(value) {
    if (!(value > 0) || !Number.isFinite(value)) return value;
    if (value >= 1000) return Math.round(value / 10) * 10;
    if (value >= 100) return Math.round(value);
    return Math.max(1, Math.round(value));
  }

  /* ------------------------------------------------------------------ */
  /* Independent closed-form reference used only to build feasible cases */
  /* ------------------------------------------------------------------ */

  function theoreticalCutoff(r, c) {
    var fc = 1 / (2 * Math.PI * r * c);
    return Number.isFinite(fc) && fc > 0 ? fc : NaN;
  }

  function theoreticalOutput(vin, r, c, f) {
    var ratio = f / theoreticalCutoff(r, c);
    return vin / Math.sqrt(1 + ratio * ratio);
  }

  function bandOf(value, tol) {
    return [value * (1 - tol), value * (1 + tol)];
  }

  function inBand(value, band) {
    if (!isNum(value) || !Array.isArray(band) || band.length !== 2) return false;
    var lo = band[0];
    var hi = band[1];
    if (!isNum(lo) || !isNum(hi)) return false;
    var eps = EPS * Math.max(1, Math.abs(lo), Math.abs(hi));
    return value >= lo - eps && value <= hi + eps;
  }

  function bandsOverlap(first, second) {
    var a0 = first[0];
    var a1 = first[1];
    var b0 = second[0];
    var b1 = second[1];
    var eps = EPS * Math.max(1, Math.abs(a0), Math.abs(a1), Math.abs(b0), Math.abs(b1));
    return a0 <= b1 + eps && b0 <= a1 + eps;
  }

  function classifyReading(reading, inputBand, outputBand) {
    if (!isNum(reading)) return 'preview';
    var inInput = inBand(reading, inputBand);
    var inOutput = inBand(reading, outputBand);
    if (inInput && inOutput) return 'both';
    if (inInput) return 'in';
    if (inOutput) return 'out';
    return 'neither';
  }

  function comfortableIn(value, band, margin) {
    return value >= band[0] + margin && value <= band[1] - margin;
  }

  function comfortableOut(value, band, margin) {
    return value <= band[0] - margin || value >= band[1] + margin;
  }

  function validBand(band) {
    return Array.isArray(band) && band.length === 2 && isNum(band[0]) && isNum(band[1]) && band[0] >= 0 && band[0] <= band[1];
  }

  function isSnapshotShape(res) {
    if (!res || typeof res !== 'object') return false;
    var numeric = ['resistance_ohm', 'frequency_hz', 'capacitance_f', 'input_vpp', 'output_vpp', 'gain_db', 'cutoff_hz'];
    for (var i = 0; i < numeric.length; i += 1) {
      if (!isNum(res[numeric[i]])) return false;
    }
    if (!validBand(res.input_band) || !validBand(res.output_band)) return false;
    if (res.rms_v != null && !isNum(res.rms_v)) return false;
    if (res.phase_deg != null && !isNum(res.phase_deg)) return false;
    if (res.suggested_hz != null && !isNum(res.suggested_hz)) return false;
    if (res.reading_vpp != null && !isNum(res.reading_vpp)) return false;
    if (res.verdict != null && typeof res.verdict !== 'string') return false;
    return true;
  }

  function snapshotMatches(snapshot, r, f) {
    return isSnapshotShape(snapshot)
      && snapshot.resistance_ohm === r
      && snapshot.frequency_hz === f;
  }

  function toleranceOf(snapshot) {
    if (snapshot && validBand(snapshot.input_band) && isNum(snapshot.input_vpp) && snapshot.input_vpp > 0) {
      var tol = (snapshot.input_band[1] - snapshot.input_band[0]) / (2 * snapshot.input_vpp);
      if (isNum(tol) && tol > 0 && tol <= 0.5) return tol;
    }
    return DEFAULT_TOL;
  }

  function modelFromSnapshot(snapshot) {
    if (!isSnapshotShape(snapshot)) return null;
    var c = snapshot.capacitance_f;
    var vin = snapshot.input_vpp > 0 ? snapshot.input_vpp : DEFAULT_VPP;
    var tol = toleranceOf(snapshot);
    if (!(c > 0) || !(vin > 0) || !(tol > 0)) return null;
    return { c: c, vin: vin, tol: tol };
  }

  function snapshotSummary(snapshot) {
    return {
      r: snapshot.resistance_ohm,
      f: snapshot.frequency_hz,
      c: snapshot.capacitance_f,
      input_vpp: snapshot.input_vpp,
      output_vpp: snapshot.output_vpp,
      rms_v: snapshot.rms_v,
      gain_db: snapshot.gain_db,
      phase_deg: snapshot.phase_deg,
      cutoff_hz: snapshot.cutoff_hz,
      input_band: snapshot.input_band.slice(),
      output_band: snapshot.output_band.slice(),
      suggested_hz: snapshot.suggested_hz,
      reading_vpp: snapshot.reading_vpp,
      verdict: snapshot.verdict
    };
  }

  function validSetting(r, f) {
    return isNum(r) && isNum(f) && r >= R_MIN && r <= R_MAX && f >= F_MIN && f <= F_MAX;
  }

  function sameSetting(a, b) {
    return isNum(a) && isNum(b) && a === b;
  }

  /* ------------------------------------------------------------------ */
  /* Deterministic case derivation                                       */
  /* ------------------------------------------------------------------ */

  function waveOutcomeFromSnapshot(snapshot) {
    if (!bandsOverlap(snapshot.input_band, snapshot.output_band)) {
      if (snapshot.output_vpp < snapshot.input_vpp) return 'out';
      if (snapshot.output_vpp > snapshot.input_vpp) return 'in';
    }
    return 'both';
  }

  function deriveWaveRound(model, cycle) {
    var c = model.c;
    var vin = model.vin;
    var cycleN = Math.max(0, Math.floor(cycle || 0));
    var candidates = [];
    rotateList(R_VALUES, cycleN).forEach(function (r) {
      var fc = theoreticalCutoff(r, c);
      if (!(fc > 0) || !Number.isFinite(fc)) return;
      var raw = Math.min(F_MAX, fc * 2);
      if (!(raw > F_MIN)) return;
      var f = niceHz(raw);
      if (!(f >= F_MIN && f <= F_MAX)) return;
      if (f < fc * 1.35) return;
      var expected = theoreticalOutput(vin, r, c, f);
      if (!(expected <= 0.62 * vin)) return;
      candidates.push({ r: r, f: f, fc: fc, ratio: expected / vin });
    });
    if (!candidates.length) {
      var fallbackFreqs = [F_MIN * 2, F_MIN * 4, F_MIN * 10, F_MIN * 20, F_MIN * 40, F_MIN * 100, 100, 200, 500, 1000, 2000, 4000];
      fallbackFreqs.forEach(function (fHigh) {
        if (!(fHigh >= F_MIN && fHigh <= F_MAX)) return;
        var fc = fHigh / 2;
        var r = 1 / (2 * Math.PI * fc * c);
        if (!(r >= R_MIN && r <= R_MAX)) return;
        var f = niceHz(Math.min(F_MAX, fc * 2));
        if (!(f >= F_MIN && f <= F_MAX)) return;
        var expected = theoreticalOutput(vin, r, c, f);
        if (!(f >= fc * 1.35 && expected <= 0.62 * vin)) return;
        candidates.push({ r: roundTo(r, 2), f: f, fc: fc, ratio: expected / vin });
      });
    }
    if (!candidates.length) return null;
    var pick = candidates[0];
    if (!validSetting(pick.r, pick.f)) return null;
    return { kind: 'wave', r: pick.r, f: pick.f, c: c, vin: vin, cycle: cycleN };
  }

  function deriveCutoffRound(model, cycle) {
    var c = model.c;
    var cycleN = Math.max(0, Math.floor(cycle || 0));
    var targetList = [];
    rotateList(R_VALUES, cycleN).forEach(function (rRef) {
      var fc = theoreticalCutoff(rRef, c);
      if (!(fc >= F_MIN * 1.1 && fc <= F_MAX * 0.9)) return;
      var f = niceHz(fc);
      if (!(f >= F_MIN && f <= F_MAX)) return;
      var reqR = 1 / (2 * Math.PI * f * c);
      if (!(reqR >= R_MIN * 1.05 && reqR <= R_MAX * 0.95)) return;
      for (var i = 0; i < targetList.length; i += 1) {
        if (Math.abs(targetList[i].f - f) < 1e-6) return;
      }
      targetList.push({ f: f, reqR: reqR, rRef: rRef });
    });
    var fixedList = [];
    rotateList(R_VALUES, cycleN).forEach(function (r) {
      var fc = theoreticalCutoff(r, c);
      if (fc >= F_MIN * 1.1 && fc <= F_MAX * 0.9) fixedList.push({ r: r, fc: fc });
    });
    if (!targetList.length && !fixedList.length) return null;
    var mode = cycleN % 2 === 0 ? 'r' : 'f';
    if (mode === 'r' && !targetList.length) mode = 'f';
    if (mode === 'f' && !fixedList.length) mode = 'r';
    var target = targetList.length ? targetList[0] : null;
    var fixed = fixedList.length ? fixedList[0] : null;
    if (!target && !fixed) return null;
    var initialR = R_MIN;
    if (target) {
      initialR = target.reqR <= Math.sqrt(R_MIN * R_MAX) ? R_MAX : R_MIN;
    }
    var initialF = F_MIN;
    if (fixed) {
      var midF = Math.sqrt(F_MIN * F_MAX);
      initialF = fixed.fc <= midF ? F_MAX : F_MIN;
    }
    return {
      kind: 'cutoff',
      c: c,
      cycle: cycleN,
      mode: mode,
      targetF: target ? target.f : null,
      requiredR: target ? target.reqR : null,
      fixedR: fixed ? fixed.r : null,
      fixedCutoff: fixed ? fixed.fc : null,
      initialR: initialR,
      initialF: initialF,
      hasModeR: !!target,
      hasModeF: !!fixed
    };
  }

  function verifyProbeScenario(model, variant, r, f, reading, margin) {
    var c = model.c;
    var vin = model.vin;
    var tol = model.tol;
    if (!validSetting(r, f) || !isNum(reading) || reading < 0 || reading > 100) return false;
    var out = theoreticalOutput(vin, r, c, f);
    var inB = bandOf(vin, tol);
    var outB = bandOf(out, tol);
    if (classifyReading(reading, inB, outB) !== variant) return false;
    if (variant === 'both') return comfortableIn(reading, inB, margin) && comfortableIn(reading, outB, margin);
    if (variant === 'in') return comfortableIn(reading, inB, margin) && comfortableOut(reading, outB, margin);
    if (variant === 'out') return comfortableIn(reading, outB, margin) && comfortableOut(reading, inB, margin);
    return comfortableOut(reading, inB, margin) && comfortableOut(reading, outB, margin);
  }

  function deriveProbeRound(model, cycle) {
    var c = model.c;
    var vin = model.vin;
    var tol = model.tol;
    var cycleN = Math.max(0, Math.floor(cycle || 0));
    var variant = PROBE_VARIANTS[cycleN % PROBE_VARIANTS.length];
    var rot = Math.floor(cycleN / PROBE_VARIANTS.length);
    var rList = rotateList(R_VALUES, rot);
    var margin = Math.max(0.005, Math.min(0.02, tol * vin * 0.2));

    for (var ri = 0; ri < rList.length; ri += 1) {
      var r = rList[ri];
      var fc = theoreticalCutoff(r, c);
      if (!(fc > 0) || !Number.isFinite(fc)) continue;
      var factors;
      if (variant === 'both') factors = [0.2, 0.15, 0.25, 0.1, 0.3];
      else if (variant === 'out') factors = [2, 1.5, 2.5, 3, 1.75, 4];
      else if (variant === 'in') factors = [2.5, 2, 3, 4, 5, 1.8, 6];
      else factors = [2, 1.5, 2.5, 3, 4, 1.8, 5];
      for (var fi = 0; fi < factors.length; fi += 1) {
        var raw = fc * factors[fi];
        if (!(raw >= F_MIN && raw <= F_MAX)) continue;
        var f = niceHz(raw);
        if (!(f >= F_MIN && f <= F_MAX)) continue;
        var out = theoreticalOutput(vin, r, c, f);
        var inB = bandOf(vin, tol);
        var outB = bandOf(out, tol);
        var reading = null;
        if (variant === 'both') {
          var lo = Math.max(inB[0], outB[0]);
          var hi = Math.min(inB[1], outB[1]);
          if (!(hi - lo >= 2 * margin)) continue;
          reading = roundTo((lo + hi) / 2, 2);
        } else if (variant === 'out') {
          reading = roundTo(out, 2);
        } else if (variant === 'in') {
          reading = roundTo(vin, 2);
        } else {
          if (!(outB[1] < inB[0] - 2 * margin)) continue;
          reading = roundTo((outB[1] + inB[0]) / 2, 2);
        }
        if (verifyProbeScenario(model, variant, r, f, reading, margin)) {
          return {
            kind: 'probe',
            variant: variant,
            r: r,
            f: f,
            reading: reading,
            c: c,
            vin: vin,
            cycle: cycleN
          };
        }
      }
    }
    return null;
  }

  function mysteryCandidates(observation, model) {
    if (!observation) return [];
    var base = [];
    var multipliers = [2, 4, 10, 20, 40, 100];
    multipliers.forEach(function (m) {
      var f = F_MIN * m;
      if (isNum(f) && f >= F_MIN && f <= F_MAX && base.indexOf(f) < 0) base.push(f);
    });
    if (base.indexOf(F_MAX) < 0) base.push(F_MAX);
    if (!base.length) base.push(F_MAX);
    var out = [];
    base.forEach(function (f) {
      if (Math.abs(f - observation.f) <= Math.max(EPS, observation.f * 0.01)) return;
      if (out.indexOf(f) < 0) out.push(f);
    });
    if (out.length < 2) {
      [F_MIN, Math.sqrt(F_MIN * F_MAX), F_MAX].forEach(function (raw) {
        var f = niceHz(raw);
        if (f >= F_MIN && f <= F_MAX && Math.abs(f - observation.f) > Math.max(EPS, observation.f * 0.01) && out.indexOf(f) < 0) out.push(f);
      });
    }
    if (!out.length) out.push(observation.f === F_MAX ? F_MIN : F_MAX);
    out.sort(function (a, b) { return a - b; });
    if (out.length > 7) out = out.slice(0, 7);
    return out;
  }

  function separatesCandidate(observation, f) {
    if (!observation || !isNum(f) || !(observation.capacitance_f > 0) || !(observation.r > 0)) return false;
    var tol = toleranceOf({ input_band: observation.input_band, input_vpp: observation.input_vpp });
    var out = theoreticalOutput(observation.input_vpp, observation.r, observation.capacitance_f, f);
    var inB = observation.input_band;
    var outB = bandOf(out, tol);
    return !bandsOverlap(inB, outB);
  }

  function countSeparatingCandidates(observation, candidates) {
    var count = 0;
    candidates.forEach(function (f) {
      if (separatesCandidate(observation, f)) count += 1;
    });
    return count;
  }

  /* ------------------------------------------------------------------ */
  /* Labels and explanations                                             */
  /* ------------------------------------------------------------------ */

  var WAVE_PREDICTION_LABEL = {
    out: 'OUT across C1 shrinks',
    in: 'IN from the source shrinks',
    both: 'Both stay about equal'
  };

  var PROBE_PREDICTION_LABEL = {
    in: 'IN probe only',
    out: 'OUT probe only',
    both: 'Both IN and OUT (ambiguous)',
    neither: 'Neither (mismatch)'
  };

  var PROBE_OUTCOME_LABEL = {
    in: 'IN probe only',
    out: 'OUT probe only',
    both: 'Both IN and OUT (ambiguous)',
    neither: 'Neither (mismatch)'
  };

  function roundStepLabel(round) {
    if (!round) return 'Guided experiment';
    if (round.kind === 'wave') return 'Guided experiment 1 of 3 \u00b7 Waveform';
    if (round.kind === 'cutoff') return 'Guided experiment 2 of 3 \u00b7 Cutoff target';
    return 'Guided experiment 3 of 3 \u00b7 Probe reading';
  }

  function initialCutoffState(round) {
    var mode = round.mode;
    if (mode === 'r' && !round.hasModeR) mode = 'f';
    if (mode === 'f' && !round.hasModeF) mode = 'r';
    return {
      mode: mode,
      values: {
        r: round.initialR,
        f: round.initialF
      },
      invalid: false,
      error: ''
    };
  }

  function waveExplanation(result) {
    var s = result.snapshot;
    if (result.outcome === 'out') {
      return 'At ' + formatHz(s.f) + ', the drive keeps IN at ' + formatVpp(s.input_vpp) + ' while OUT across C1 measures ' + formatVpp(s.output_vpp) + ' (gain ' + formatDb(s.gain_db) + '). As frequency rises, capacitor reactance falls and shunts more signal to ground, so OUT shrinks; the measured cutoff is ' + formatHz(s.cutoff_hz) + '.';
    }
    if (result.outcome === 'in') {
      return 'At ' + formatHz(s.f) + ', the simulated IN measures ' + formatVpp(s.input_vpp) + ' and OUT measures ' + formatVpp(s.output_vpp) + '. The model source drive is fixed; IN should not fall in this low-pass experiment.';
    }
    return 'At ' + formatHz(s.f) + ', IN measures ' + formatVpp(s.input_vpp) + ' and OUT measures ' + formatVpp(s.output_vpp) + '. Their tolerance bands overlap, so this preview does not show a clear difference at that test point.';
  }

  function cutoffExplanation(result) {
    var s = result.snapshot;
    var p = result.prediction;
    var gain = s.gain_db;
    var near = result.matched;
    if (near) {
      return 'The simulated gain is ' + formatDb(gain) + ' at ' + formatHz(s.f) + ', within 0.5 dB of -3.01 dB. At the cutoff Xc = R, so OUT falls to 1/\u221a2 of IN: here OUT is ' + formatVpp(s.output_vpp) + ' against IN ' + formatVpp(s.input_vpp) + ', with a measured cutoff of ' + formatHz(s.cutoff_hz) + '.';
    }
    if (gain > CUTOFF_DB) {
      var adviceHigh = p.mode === 'r'
        ? 'Try a larger R to lower the cutoff toward the target frequency.'
        : 'Raise the frequency toward the measured cutoff.';
      return 'The simulated gain is ' + formatDb(gain) + ', above -3.01 dB, because the test frequency ' + formatHz(s.f) + ' is below the measured cutoff ' + formatHz(s.cutoff_hz) + '. ' + adviceHigh + ' At the cutoff Xc = R and OUT is 1/\u221a2 of IN.';
    }
    var adviceLow = p.mode === 'r'
      ? 'Try a smaller R to raise the cutoff toward the target frequency.'
      : 'Lower the frequency toward the measured cutoff.';
    return 'The simulated gain is ' + formatDb(gain) + ', below -3.01 dB, because the test frequency ' + formatHz(s.f) + ' is above the measured cutoff ' + formatHz(s.cutoff_hz) + '. ' + adviceLow + ' At the cutoff Xc = R and OUT is 1/\u221a2 of IN.';
  }

  function probeExplanation(result) {
    var s = result.snapshot;
    var reading = result.prediction.reading;
    var inText = formatBand(s.input_band);
    var outText = formatBand(s.output_band);
    var base;
    if (result.outcome === 'both') {
      base = 'The reading ' + formatVpp(reading) + ' lies in both bands: IN ' + inText + ' and OUT ' + outText + '. The reading alone cannot identify the probe; the bands overlap here.';
      if (isNum(s.suggested_hz)) {
        base += ' The preview suggests trying ' + formatHz(s.suggested_hz) + ' to separate them.';
      }
      return base;
    }
    if (result.outcome === 'in') {
      return 'The reading ' + formatVpp(reading) + ' lies in the IN band ' + inText + ' but outside the OUT band ' + outText + '. It fits the source probe (IN), not the filtered output across C1.';
    }
    if (result.outcome === 'out') {
      return 'The reading ' + formatVpp(reading) + ' lies in the OUT band ' + outText + ' but outside the IN band ' + inText + '. It fits the output probe (OUT) across C1.';
    }
    var tolerancePct = toleranceOf({ input_band: s.input_band, input_vpp: s.input_vpp }) * 100;
    return 'The reading ' + formatVpp(reading) + ' lies outside both the IN band ' + inText + ' and the OUT band ' + outText + '. Neither probe explains it within the ' + trimZeros(tolerancePct.toFixed(2)) + '% compatibility bands; check the setup or reading.';
  }

  function mysteryExplanation(result, candidates) {
    var s = result.snapshot;
    var chosenF = result.chosenF;
    var inText = formatBand(s.input_band);
    var outText = formatBand(s.output_band);
    if (result.actualSeparate) {
      var spread = 'At ' + formatHz(chosenF) + ', the simulated bands are disjoint: IN ' + inText + ' and OUT ' + outText + '. A new reading here fits only one band, so this frequency separates the probes.';
      var separating = countSeparatingCandidates(result.observation, candidates);
      if (separating >= 2) spread += ' More than one candidate frequency separates the bands; this is not a unique choice.';
      else spread += ' Among the listed candidates, this is the frequency that separates the bands.';
      return spread;
    }
    var overlapText = formatRange(result.overlap);
    var base;
    if (result.touch) {
      base = 'At ' + formatHz(chosenF) + ', the simulated bands IN ' + inText + ' and OUT ' + outText + ' only meet at the edge (' + overlapText + '). A reading on that boundary still fits both probes after rounding, so this frequency is not decisive.';
    } else {
      base = 'At ' + formatHz(chosenF) + ', the simulated bands still overlap: IN ' + inText + ' and OUT ' + outText + ' share ' + overlapText + '. A reading in that overlap still fits both probes, so this frequency does not uniquely identify the probe.';
    }
    if (isNum(s.suggested_hz)) {
      base += ' The preview suggests ' + formatHz(s.suggested_hz) + ' as the lowest standard candidate to try next.';
    } else {
      var hasHigher = false;
      candidates.forEach(function (f) {
        if (separatesCandidate(result.observation, f)) hasHigher = true;
      });
      if (hasHigher) base += ' A higher listed frequency moves OUT down far enough to separate the bands.';
    }
    return base;
  }

  /* ------------------------------------------------------------------ */
  /* Mount                                                               */
  /* ------------------------------------------------------------------ */

  function mount(root, bridge) {
    if (!root || root.nodeType !== 1) throw new TypeError('ScopeChallenge.mount requires an attached element root.');
    instanceSeq += 1;
    var uid = 's2ch' + instanceSeq;

    var canTest = !!(bridge && typeof bridge.setCircuit === 'function');
    var destroyed = false;
    var view = null;
    var contentEl = null;
    var noticeEl = null;
    var stepEl = null;
    var demoBtn = null;

    var hostState = null;
    var lastActive = false;
    var lastResetId = null;
    var lastModel = null;

    var mode = 'core';
    var core = null;
    var mystery = null;
    var pending = null;
    var observations = [];
    var localMysteryAttempts = 0;
    var noticeText = '';
    var noticeKind = 'info';
    var explicitFocus = null;
    var animateReveal = false;
    var dragState = null;
    var lastRenderKey = '';
    var lastNoticeShown = null;

    /* ------------------------------ DOM shell ------------------------------ */

    view = document.createElement('section');
    view.className = 's2-challenge-root';
    view.setAttribute('data-s2', KEY);
    view.setAttribute('data-s2-challenge-root', '');
    view.setAttribute('aria-label', 'Predict and test RC experiment');
    view.hidden = true;
    view.innerHTML = [
      '<div class="s2-challenge-shell">',
      '  <header class="s2-challenge-head">',
      '    <div class="s2-challenge-head-copy">',
      '      <div class="s2-challenge-kicker">Predict \u00b7 RC low-pass</div>',
      '      <h2 class="s2-challenge-title" data-s2-challenge="title" tabindex="-1">Predict, then test.</h2>',
      '      <p class="s2-challenge-sub">Choose a prediction before changing the circuit. Run one simulated test to compare.</p>',
      '    </div>',
      '    <div class="s2-challenge-head-side">',
      '      <span class="s2-challenge-step" data-s2-challenge="step"></span>',
      '      <button type="button" class="s2-challenge-btn s2-challenge-btn--ghost" data-s2-challenge-action="demo" data-s2-challenge="demo" data-focus-key="demo">Classroom demo</button>',
      '    </div>',
      '  </header>',
      '  <div class="s2-challenge-notice" role="status" aria-live="polite" data-s2-challenge="notice" hidden></div>',
      '  <div class="s2-challenge-content" data-s2-challenge="content"></div>',
      '</div>'
    ].join('\n');
    root.appendChild(view);

    contentEl = view.querySelector('[data-s2-challenge="content"]');
    noticeEl = view.querySelector('[data-s2-challenge="notice"]');
    stepEl = view.querySelector('[data-s2-challenge="step"]');
    demoBtn = view.querySelector('[data-s2-challenge="demo"]');

    /* ------------------------------ Utilities ------------------------------ */

    function isActiveState() {
      return !!(hostState && hostState.active === KEY);
    }

    function canInteract() {
      return !destroyed && !view.hidden && isActiveState();
    }

    function focusIsInside() {
      return !!(view && document.activeElement && view.contains(document.activeElement));
    }

    function requestFocus(selector) {
      explicitFocus = selector || null;
    }

    function setNotice(text, kind) {
      noticeText = text || '';
      if (kind) noticeKind = kind;
      syncNotice();
    }

    function syncNotice() {
      if (!noticeEl) return;
      var shown = noticeText || '';
      if (lastNoticeShown !== shown) {
        lastNoticeShown = shown;
        noticeEl.textContent = shown;
      }
      noticeEl.hidden = !shown;
      noticeEl.className = 's2-challenge-notice' + (shown ? ' s2-challenge-notice--' + noticeKind : '');
    }

    function stopAnimations() {
      if (!view) return;
      var animated = view.querySelectorAll('.s2-challenge-reveal-enter');
      for (var i = 0; i < animated.length; i += 1) animated[i].classList.remove('s2-challenge-reveal-enter');
      animateReveal = false;
      if (dragState) {
        try {
          if (dragState.svg && dragState.svg.hasPointerCapture && dragState.svg.hasPointerCapture(dragState.pointerId)) {
            dragState.svg.releasePointerCapture(dragState.pointerId);
          }
        } catch (err) { /* ignore released capture */ }
        dragState = null;
      }
    }

    function currentRenderKey() {
      if (!canTest) return 'unavailable|' + (hostState ? hostState.status : 'none');
      if (mode === 'mystery' && mystery) {
        var m = mystery;
        return [
          'mystery', m.phase,
          m.observation ? [m.observation.r, m.observation.f, m.observation.reading].join(',') : '',
          m.chosenF == null ? '' : m.chosenF,
          m.explanation || '',
          m.phase === 'testing' && pending ? pendingKey() : '',
          m.phase === 'revealed' && m.result ? resultKey(m.result) : '',
          m.attempts || 0,
          m.phase === 'revealed' ? currentNoteKey(m.result) : ''
        ].join('|');
      }
      if (!core) return 'waiting|' + (hostState ? hostState.status : 'none') + '|' + (lastModel ? 'model' : 'nomodel');
      var parts = ['core', core.round.kind, core.caseIndex, core.phase];
      if (core.phase === 'predict') {
        if (core.round.kind === 'cutoff') {
          parts.push(core.cutoff ? core.cutoff.mode : '');
        } else {
          parts.push(core.prediction || '');
        }
      } else if (core.phase === 'testing') {
        parts.push(pending ? pendingKey() : '');
      } else if (core.phase === 'revealed') {
        parts.push(core.result ? resultKey(core.result) : '');
        parts.push(core.demo ? 'demo' : '');
        parts.push(currentNoteKey(core.result));
      }
      return parts.join('|');
    }

    function pendingKey() {
      if (!pending) return '';
      return [
        pending.kind,
        pending.target.r,
        pending.target.f,
        pending.prediction ? JSON.stringify(pending.prediction) : '',
        pending.error ? 'err' : 'wait'
      ].join(',');
    }

    function resultKey(result) {
      if (!result) return '';
      var s = result.snapshot;
      return [
        result.kind,
        result.matched ? '1' : '0',
        result.outcome || '',
        result.chosenF == null ? '' : result.chosenF,
        result.explanation || '',
        s.r, s.f, s.input_vpp, s.output_vpp, s.gain_db, s.cutoff_hz,
        s.input_band.join(':'), s.output_band.join(':'),
        result.prediction && result.prediction.value != null ? result.prediction.value : '',
        result.prediction && result.prediction.mode ? result.prediction.mode : '',
        result.prediction && result.prediction.value != null && result.kind === 'cutoff' ? result.prediction.value : ''
      ].join('|');
    }

    function currentNoteKey(result) {
      if (!result || !hostState) return '';
      var currentReady = hostState.status === 'ready' && snapshotMatches(hostState.snapshot, hostState.r, hostState.f);
      var same = currentReady && hostState.r === result.target.r && hostState.f === result.target.f;
      if (same) return 'same';
      return [hostState.r, hostState.f, hostState.status, currentReady ? 'ready' : 'stale'].join(',');
    }

    function captureFocusKey() {
      var active = document.activeElement;
      if (!active || !view.contains(active) || !active.getAttribute) return null;
      return active.getAttribute('data-focus-key');
    }

    function restoreFocus(focusKey, wasInside) {
      if (!view || view.hidden || destroyed) return;
      var target = null;
      if (explicitFocus) target = view.querySelector(explicitFocus);
      if (!target && focusKey) target = view.querySelector('[data-focus-key="' + focusKey + '"]');
      if (!target && wasInside) {
        target = view.querySelector('[data-s2-challenge="reveal-title"], [data-s2-challenge="mystery-title"], [data-s2-challenge="question"], [data-s2-challenge="test-status"]');
      }
      explicitFocus = null;
      if (target && typeof target.focus === 'function' && !target.disabled && !target.hidden) {
        try { target.focus({ preventScroll: true }); } catch (err) { try { target.focus(); } catch (err2) { /* ignore */ } }
      }
    }

    function syncShell() {
      if (!view) return;
      var active = isActiveState();
      if (!active) return;
      var step = 'Waiting for preview';
      if (!canTest) step = 'Predict unavailable';
      else if (mode === 'mystery') step = 'Optional mystery round';
      else if (core) step = core.demo ? 'Classroom demo' : roundStepLabel(core.round);
      if (stepEl && stepEl.textContent !== step) stepEl.textContent = step;
      if (demoBtn) {
        var showDemo = canTest && mode === 'core' && !!core && !pending && (core.phase === 'predict' || core.phase === 'revealed');
        demoBtn.hidden = !showDemo;
      }
      view.setAttribute('data-phase', mode === 'mystery' && mystery ? 'mystery-' + mystery.phase : (core ? core.phase : 'waiting'));
      view.setAttribute('data-round', mode === 'mystery' ? 'mystery' : (core ? core.round.kind : 'none'));
      syncNotice();
    }

    function render() {
      if (destroyed || !view) return;
      syncShell();
      if (view.hidden) return;
      var key = currentRenderKey();
      if (key === lastRenderKey) {
        explicitFocus = null;
        return;
      }
      var focusKey = captureFocusKey();
      var wasInside = focusIsInside();
      dragState = null;
      buildContent();
      lastRenderKey = currentRenderKey();
      restoreFocus(focusKey, wasInside);
    }

    /* ------------------------------ Renderers ------------------------------ */

    function buildContent() {
      if (!canTest) {
        contentEl.innerHTML = '<div class="s2-challenge-state" data-s2-challenge="unavailable"><h3 class="s2-challenge-question" tabindex="-1" data-s2-challenge="question">Circuit testing is unavailable here.</h3><p>The workspace did not provide a circuit control bridge, so predictions cannot be tested in this panel.</p></div>';
        return;
      }
      if (!lastModel) {
        var status = hostState ? hostState.status : 'loading';
        if (status === 'error') {
          contentEl.innerHTML = '<div class="s2-challenge-state" data-s2-challenge="waiting"><h3 class="s2-challenge-question" tabindex="-1" data-s2-challenge="question">Predict will start when the preview recovers.</h3><p>The workspace could not load the RC preview. Check the workspace preview, then try again.</p></div>';
        } else if (status === 'invalid') {
          contentEl.innerHTML = '<div class="s2-challenge-state" data-s2-challenge="waiting"><h3 class="s2-challenge-question" tabindex="-1" data-s2-challenge="question">Enter valid circuit settings to start.</h3><p>Predict uses the current R and frequency preview. Fix the workspace R and frequency values first.</p></div>';
        } else {
          contentEl.innerHTML = '<div class="s2-challenge-state" data-s2-challenge="waiting"><h3 class="s2-challenge-question" tabindex="-1" data-s2-challenge="question">Loading the circuit preview.</h3><p>Predict will offer a guided experiment when the current RC preview is ready.</p></div>';
        }
        return;
      }
      if (mode === 'mystery' && mystery) {
        if (mystery.phase === 'predict') renderMysteryPredict();
        else if (mystery.phase === 'revealed' && mystery.result) renderMysteryRevealed();
        else renderPending();
        return;
      }
      if (!core) {
        contentEl.innerHTML = '<div class="s2-challenge-state" data-s2-challenge="waiting"><h3 class="s2-challenge-question" tabindex="-1" data-s2-challenge="question">Preparing the guided experiment.</h3><p>The experiment will appear as soon as the current preview is ready.</p></div>';
        return;
      }
      if (core.phase === 'predict') {
        if (core.round.kind === 'wave') renderWavePredict();
        else if (core.round.kind === 'cutoff') renderCutoffPredict();
        else renderProbePredict();
      } else if (core.phase === 'testing') {
        renderPending();
      } else if (core.phase === 'revealed' && core.result) {
        renderCoreRevealed();
      } else {
        contentEl.innerHTML = '<div class="s2-challenge-state" data-s2-challenge="waiting"><h3 class="s2-challenge-question" tabindex="-1" data-s2-challenge="question">Preparing the guided experiment.</h3></div>';
      }
    }

    function optionMarkup(roundKind, value, label) {
      return '<button type="button" class="s2-challenge-option" data-s2-challenge="option" data-s2-challenge-action="select-option" data-value="' + value + '" data-focus-key="option-' + value + '" aria-pressed="false"><span class="s2-challenge-option-mark" aria-hidden="true"></span><span class="s2-challenge-option-text">' + label + '</span></button>';
    }

    function syncOptionButtons(container, selected) {
      var buttons = container.querySelectorAll('[data-s2-challenge="option"]');
      for (var i = 0; i < buttons.length; i += 1) {
        var on = buttons[i].getAttribute('data-value') === selected;
        buttons[i].setAttribute('aria-pressed', on ? 'true' : 'false');
        if (on) buttons[i].classList.add('s2-challenge-option--selected');
        else buttons[i].classList.remove('s2-challenge-option--selected');
      }
    }

    function renderMysteryLauncher() {
      var obs = findAmbiguousObservation();
      if (!canTest) return '';
      if (!obs) {
        return '<section class="s2-challenge-mystery-launch" aria-label="Optional mystery round"><span class="s2-challenge-label">Optional mystery round</span><p>Capture an ambiguous probe reading in the probe experiment to unlock a short mystery about choosing a second frequency.</p></section>';
      }
      return '<section class="s2-challenge-mystery-launch" aria-label="Optional mystery round"><div><span class="s2-challenge-label">Optional mystery round</span><p>Use your captured ambiguous reading at ' + formatOhm(obs.r) + ', ' + formatHz(obs.f) + ' to choose a more informative second frequency.</p></div><button type="button" class="s2-challenge-btn s2-challenge-btn--ghost" data-s2-challenge-action="mystery-open" data-s2-challenge="mystery-open" data-focus-key="mystery-open">Open mystery round</button></section>';
    }

    function renderWavePredict() {
      var round = core.round;
      contentEl.innerHTML = [
        '<div class="s2-challenge-panel" data-s2-challenge="panel">',
        '  <div class="s2-challenge-round-head">',
        '    <h3 class="s2-challenge-question" id="' + uid + '-question" tabindex="-1" data-s2-challenge="question">Which waveform shrinks?</h3>',
        '  </div>',
        '  <p class="s2-challenge-prompt" data-s2-challenge="prompt"></p>',
        '  <div class="s2-challenge-options" role="group" aria-labelledby="' + uid + '-question">',
        optionMarkup('wave', 'out', 'OUT across C1 shrinks'),
        optionMarkup('wave', 'in', 'IN from the source shrinks'),
        optionMarkup('wave', 'both', 'Both stay about equal'),
        '  </div>',
        '  <p class="s2-challenge-hint" data-s2-challenge="hint"></p>',
        '  <div class="s2-challenge-actions">',
        '    <button type="button" class="s2-challenge-btn s2-challenge-btn--primary" data-s2-challenge-action="run-core" data-s2-challenge="run" data-focus-key="run-core">Run test</button>',
        '  </div>',
        '</div>',
        renderMysteryLauncher()
      ].join('\n');
      contentEl.querySelector('[data-s2-challenge="prompt"]').textContent = 'As the frequency rises at R = ' + formatOhm(round.r) + ' with C1 = ' + formatFarad(round.c) + ', which waveform\u2019s amplitude shrinks? Test at f = ' + formatHz(round.f) + ' with the ' + formatVpp(round.vin) + ' sine drive.';
      syncOptionButtons(contentEl, core.prediction);
      var run = contentEl.querySelector('[data-s2-challenge="run"]');
      run.disabled = !core.prediction;
      var hint = contentEl.querySelector('[data-s2-challenge="hint"]');
      if (!core.prediction) hint.textContent = 'Choose one prediction before running the test.';
      else if (core.demo) hint.textContent = 'Classroom demo prediction selected. Run the test or choose another prediction.';
      else hint.textContent = 'Prediction selected. Running the test will change the circuit to the tested settings.';
    }

    function renderProbePredict() {
      var round = core.round;
      contentEl.innerHTML = [
        '<div class="s2-challenge-panel" data-s2-challenge="panel">',
        '  <div class="s2-challenge-round-head">',
        '    <h3 class="s2-challenge-question" id="' + uid + '-question" tabindex="-1" data-s2-challenge="question">Which probe fits the reading?</h3>',
        '  </div>',
        '  <p class="s2-challenge-prompt" data-s2-challenge="prompt"></p>',
        '  <div class="s2-challenge-reading-badge" aria-label="Displayed reading"><span class="s2-challenge-label">Reading shown</span><strong data-s2-challenge="prompt-reading"></strong><span>IN is the source; OUT is across C1.</span></div>',
        '  <div class="s2-challenge-options s2-challenge-options--four" role="group" aria-labelledby="' + uid + '-question">',
        optionMarkup('probe', 'in', 'IN probe only'),
        optionMarkup('probe', 'out', 'OUT probe only'),
        optionMarkup('probe', 'both', 'Both IN and OUT (ambiguous)'),
        optionMarkup('probe', 'neither', 'Neither (mismatch)'),
        '  </div>',
        '  <p class="s2-challenge-hint" data-s2-challenge="hint"></p>',
        '  <div class="s2-challenge-actions">',
        '    <button type="button" class="s2-challenge-btn s2-challenge-btn--primary" data-s2-challenge-action="run-core" data-s2-challenge="run" data-focus-key="run-core">Run test</button>',
        '  </div>',
        '</div>',
        renderMysteryLauncher()
      ].join('\n');
      contentEl.querySelector('[data-s2-challenge="prompt"]').textContent = 'At R = ' + formatOhm(round.r) + ', f = ' + formatHz(round.f) + ', a meter reads ' + formatVpp(round.reading) + '. Which probe could explain that reading within the tolerance bands?';
      contentEl.querySelector('[data-s2-challenge="prompt-reading"]').textContent = formatVpp(round.reading);
      syncOptionButtons(contentEl, core.prediction);
      var run = contentEl.querySelector('[data-s2-challenge="run"]');
      run.disabled = !core.prediction;
      var hint = contentEl.querySelector('[data-s2-challenge="hint"]');
      if (!core.prediction) hint.textContent = 'Choose one prediction before running the test.';
      else hint.textContent = 'Prediction selected. The test will compare this reading with the simulated IN and OUT bands.';
    }

    function valueToPos(value, min, max) {
      if (!(value > 0) || !(min > 0) || !(max > min)) return 0;
      return clamp(Math.log(value / min) / Math.log(max / min), 0, 1);
    }

    function posToValue(pos, min, max, isResistance) {
      var p = clamp(pos, 0, 1);
      var raw = min * Math.pow(max / min, p);
      if (isResistance) return clamp(Math.round(raw), min, max);
      return clamp(Math.round(raw), min, max);
    }

    function cutoffTrackSvg(round, cutoffState) {
      var modeC = cutoffState.mode;
      var isR = modeC === 'r';
      var min = isR ? R_MIN : F_MIN;
      var max = isR ? R_MAX : F_MAX;
      var value = cutoffState.values[modeC];
      var x = TRACK_X0 + (TRACK_X1 - TRACK_X0) * valueToPos(value, min, max);
      var labelX = clamp(x, 62, 284);
      var caption = isR ? 'R1 resistance (\u03a9)' : 'Frequency f (Hz)';
      var targetLabel = isR ? 'Aim: -3 dB near ' + formatHz(round.targetF) : 'Aim: -3 dB point';
      var tickData = isR
        ? [[220, '220'], [470, '470'], [1000, '1k'], [2200, '2.2k'], [4700, '4.7k']]
        : [[50, '50'], [200, '200'], [1000, '1k'], [2000, '2k'], [5000, '5k']];
      var ticks = '';
      for (var i = 0; i < tickData.length; i += 1) {
        var tx = TRACK_X0 + (TRACK_X1 - TRACK_X0) * valueToPos(tickData[i][0], min, max);
        ticks += '<line class="s2-challenge-svg-tick" x1="' + tx.toFixed(2) + '" y1="140" x2="' + tx.toFixed(2) + '" y2="152"/><text class="s2-challenge-svg-ticklabel" x="' + tx.toFixed(2) + '" y="172" text-anchor="middle">' + tickData[i][1] + '</text>';
      }
      var valueLabel = isR ? formatOhm(value) : formatHz(value);
      return [
        '<svg class="s2-challenge-track" data-s2-challenge="track" data-focus-key="cutoff-track" viewBox="0 0 340 184" role="slider" tabindex="0"',
        ' aria-labelledby="' + uid + '-question" aria-valuemin="' + min + '" aria-valuemax="' + max + '" aria-valuenow="' + roundTo(value, 2) + '" aria-valuetext="' + valueLabel + '">',
        '  <rect class="s2-challenge-svg-bg" x="0" y="0" width="340" height="184"/>',
        '  <g aria-hidden="true">',
        '    <circle cx="28" cy="44" r="11" class="s2-challenge-svg-line"/>',
        '    <path d="M20 44c2-9 6-9 8 0s6 9 8 0" class="s2-challenge-svg-line s2-challenge-svg-source"/>',
        '    <line x1="39" y1="44" x2="84" y2="44" class="s2-challenge-svg-line"/>',
        '    <rect x="84" y="34" width="58" height="20" class="s2-challenge-svg-line"/>',
        '    <line x1="142" y1="44" x2="226" y2="44" class="s2-challenge-svg-line"/>',
        '    <circle cx="226" cy="44" r="3" class="s2-challenge-svg-out-fill"/>',
        '    <line x1="226" y1="47" x2="226" y2="74" class="s2-challenge-svg-line s2-challenge-svg-out"/>',
        '    <line x1="204" y1="74" x2="248" y2="74" class="s2-challenge-svg-line"/>',
        '    <line x1="204" y1="84" x2="248" y2="84" class="s2-challenge-svg-line"/>',
        '    <line x1="225" y1="84" x2="225" y2="97" class="s2-challenge-svg-line"/>',
        '    <line x1="212" y1="97" x2="238" y2="97" class="s2-challenge-svg-line"/>',
        '    <line x1="217" y1="101" x2="233" y2="101" class="s2-challenge-svg-line"/>',
        '    <line x1="222" y1="105" x2="228" y2="105" class="s2-challenge-svg-line"/>',
        '    <text x="54" y="25" class="s2-challenge-svg-label">IN</text>',
        '    <text x="113" y="27" class="s2-challenge-svg-label" text-anchor="middle">R1</text>',
        '    <text x="254" y="83" class="s2-challenge-svg-label">C1</text>',
        '    <text x="238" y="34" class="s2-challenge-svg-label s2-challenge-svg-out-text">OUT</text>',
        '    <text x="28" y="76" class="s2-challenge-svg-sub" text-anchor="middle">drive</text>',
        '    <text x="16" y="116" class="s2-challenge-svg-caption">' + caption + '</text>',
        '    <text x="324" y="116" class="s2-challenge-svg-caption" text-anchor="end">' + targetLabel + '</text>',
        '    <line x1="' + TRACK_X0 + '" y1="146" x2="' + TRACK_X1 + '" y2="146" class="s2-challenge-svg-rail"/>',
        ticks,
        '    <text class="s2-challenge-svg-markerlabel" data-s2-challenge="marker-label" x="' + labelX.toFixed(2) + '" y="132" text-anchor="middle">' + valueLabel + '</text>',
        '    <g class="s2-challenge-svg-marker" data-s2-challenge="marker" transform="translate(' + x.toFixed(2) + ' 0)">',
        '      <line x1="0" y1="136" x2="0" y2="160"/>',
        '      <circle cx="0" cy="146" r="8"/>',
        '    </g>',
        '  </g>',
        '</svg>'
      ].join('\n');
    }

    function cutoffGoalText(round, cutoffState) {
      var isR = cutoffState.mode === 'r';
      if (isR) {
        return 'Chosen R = ' + formatOhm(cutoffState.values.r) + '. The test will run at f = ' + formatHz(round.targetF) + ' and aim the -3 dB cutoff near that target.';
      }
      return 'Chosen f = ' + formatHz(cutoffState.values.f) + ' at R = ' + formatOhm(round.fixedR) + '. The test will measure the gain at that frequency.';
    }

    function cutoffPromptText(round, cutoffState) {
      if (cutoffState.mode === 'r') {
        return 'Target cutoff: ' + formatHz(round.targetF) + '. Choose R to move the -3 dB cutoff close to this frequency, then run the test at R and ' + formatHz(round.targetF) + '.';
      }
      return 'With R fixed at ' + formatOhm(round.fixedR) + ', position the frequency marker where you expect the -3 dB cutoff, then run the test there.';
    }

    function renderCutoffPredict() {
      var round = core.round;
      var cutoff = core.cutoff;
      var isR = cutoff.mode === 'r';
      var min = isR ? R_MIN : F_MIN;
      var max = isR ? R_MAX : F_MAX;
      var value = cutoff.values[cutoff.mode];
      contentEl.innerHTML = [
        '<div class="s2-challenge-panel" data-s2-challenge="panel">',
        '  <div class="s2-challenge-round-head">',
        '    <div>',
        '    <h3 class="s2-challenge-question" id="' + uid + '-question" tabindex="-1" data-s2-challenge="question">Position the target near -3 dB</h3></div>',
        '    <div class="s2-challenge-mode-switch" role="group" aria-label="Setting to adjust">',
        '      <button type="button" class="s2-challenge-mode' + (cutoff.mode === 'r' ? ' s2-challenge-mode--active' : '') + '" data-s2-challenge-action="cutoff-mode" data-mode="r" data-focus-key="cutoff-mode-r" aria-pressed="' + (cutoff.mode === 'r' ? 'true' : 'false') + '"' + (round.hasModeR ? '' : ' hidden') + '>Adjust R</button>',
        '      <button type="button" class="s2-challenge-mode' + (cutoff.mode === 'f' ? ' s2-challenge-mode--active' : '') + '" data-s2-challenge-action="cutoff-mode" data-mode="f" data-focus-key="cutoff-mode-f" aria-pressed="' + (cutoff.mode === 'f' ? 'true' : 'false') + '"' + (round.hasModeF ? '' : ' hidden') + '>Adjust f</button>',
        '    </div>',
        '  </div>',
        '  <p class="s2-challenge-prompt" data-s2-challenge="prompt"></p>',
        '  <div class="s2-challenge-cutoff-grid">',
        '    <div class="s2-challenge-sketch">' + cutoffTrackSvg(round, cutoff) + '</div>',
        '    <div class="s2-challenge-cutoff-controls">',
        '      <label class="s2-challenge-label" for="' + uid + '-value">' + (isR ? 'Predicted resistance R1' : 'Predicted frequency f') + '</label>',
        '      <div class="s2-challenge-number-row">',
        '        <button type="button" class="s2-challenge-stepbtn" data-s2-challenge-action="cutoff-step-down" data-focus-key="cutoff-step-down" aria-label="Decrease value">\u2212</button>',
        '        <div class="s2-challenge-number-wrap"><input id="' + uid + '-value" class="s2-challenge-number" data-s2-challenge="cutoff-input" data-focus-key="cutoff-input" type="number" inputmode="decimal" min="' + min + '" max="' + max + '" step="any" value="' + formatInputNumber(value) + '" autocomplete="off" spellcheck="false"><span class="s2-challenge-unit">' + (isR ? '\u03a9' : 'Hz') + '</span></div>',
        '        <button type="button" class="s2-challenge-stepbtn" data-s2-challenge-action="cutoff-step-up" data-focus-key="cutoff-step-up" aria-label="Increase value">+</button>',
        '      </div>',
        '      <p class="s2-challenge-goal" data-s2-challenge="goal"></p>',
        '      <p class="s2-challenge-hint" data-s2-challenge="cutoff-hint">Drag the marker or use the arrow keys (Page Up and Page Down take larger steps). The numeric field accepts exact values.</p>',
        '      <p class="s2-challenge-field-error" role="alert" data-s2-challenge="cutoff-error" hidden></p>',
        '      <div class="s2-challenge-actions">',
        '        <button type="button" class="s2-challenge-btn s2-challenge-btn--primary" data-s2-challenge-action="run-core" data-s2-challenge="run" data-focus-key="run-core">Run test</button>',
        '      </div>',
        '    </div>',
        '  </div>',
        '</div>',
        renderMysteryLauncher()
      ].join('\n');
      contentEl.querySelector('[data-s2-challenge="prompt"]').textContent = cutoffPromptText(round, cutoff);
      contentEl.querySelector('[data-s2-challenge="goal"]').textContent = cutoffGoalText(round, cutoff);
      if (cutoff.invalid) {
        var err = contentEl.querySelector('[data-s2-challenge="cutoff-error"]');
        err.hidden = false;
        err.textContent = cutoff.error;
        contentEl.querySelector('[data-s2-challenge="run"]').disabled = true;
      }
    }

    function cutoffReadoutLabel(modeC) {
      return modeC === 'r' ? 'resistance R1' : 'frequency f';
    }

    function updateCutoffInPlace(overwriteInput) {
      if (!core || core.round.kind !== 'cutoff' || !core.cutoff || core.phase !== 'predict') return;
      var cutoff = core.cutoff;
      var round = core.round;
      var isR = cutoff.mode === 'r';
      var min = isR ? R_MIN : F_MIN;
      var max = isR ? R_MAX : F_MAX;
      var value = cutoff.values[cutoff.mode];
      var x = TRACK_X0 + (TRACK_X1 - TRACK_X0) * valueToPos(value, min, max);
      var labelX = clamp(x, 62, 284);
      var valueLabel = isR ? formatOhm(value) : formatHz(value);
      var svg = contentEl.querySelector('[data-s2-challenge="track"]');
      if (svg) {
        svg.setAttribute('aria-valuenow', String(roundTo(value, 2)));
        svg.setAttribute('aria-valuetext', valueLabel);
      }
      var marker = contentEl.querySelector('[data-s2-challenge="marker"]');
      if (marker) marker.setAttribute('transform', 'translate(' + x.toFixed(2) + ' 0)');
      var markerLabel = contentEl.querySelector('[data-s2-challenge="marker-label"]');
      if (markerLabel) {
        markerLabel.setAttribute('x', labelX.toFixed(2));
        markerLabel.textContent = valueLabel;
      }
      var input = contentEl.querySelector('[data-s2-challenge="cutoff-input"]');
      if (input && overwriteInput) input.value = formatInputNumber(value);
      var goal = contentEl.querySelector('[data-s2-challenge="goal"]');
      if (goal) goal.textContent = cutoffGoalText(round, cutoff);
      var err = contentEl.querySelector('[data-s2-challenge="cutoff-error"]');
      if (err) {
        err.hidden = !cutoff.invalid;
        err.textContent = cutoff.invalid ? cutoff.error : '';
      }
      var run = contentEl.querySelector('[data-s2-challenge="run"]');
      if (run) run.disabled = !!cutoff.invalid || !canTest;
    }

    function explainPendingPrediction(prediction) {
      if (!prediction) return '';
      if (prediction.kind === 'wave') return WAVE_PREDICTION_LABEL[prediction.value] || '';
      if (prediction.kind === 'probe') return PROBE_PREDICTION_LABEL[prediction.value] + ' for ' + formatVpp(prediction.reading);
      if (prediction.kind === 'cutoff') {
        if (prediction.mode === 'r') return 'R = ' + formatOhm(prediction.value) + ' (target cutoff ' + formatHz(prediction.targetF) + ')';
        return 'f = ' + formatHz(prediction.value) + ' at R = ' + formatOhm(prediction.fixedR);
      }
      if (prediction.kind === 'mystery') {
        var exp = prediction.explanation === 'sep' ? 'Expect the bands to separate' : 'Expect the reading to stay ambiguous';
        return formatHz(prediction.chosenF) + ' \u00b7 ' + exp;
      }
      return '';
    }

    function renderPending() {
      var p = pending;
      var title = p && p.error ? 'Simulated preview unavailable' : 'Running test';
      var body = p && p.error
        ? 'The preview request failed. Your prediction is still locked; try the test again or cancel.'
        : 'Waiting for the simulated preview that matches these settings. No reading is saved.';
      var targetText = p ? ('R = ' + formatOhm(p.target.r) + ', f = ' + formatHz(p.target.f)) : '';
      contentEl.innerHTML = [
        '<div class="s2-challenge-panel s2-challenge-pending" data-s2-challenge="pending">',
        '  <h3 class="s2-challenge-question" tabindex="-1" data-s2-challenge="test-status" data-focus-key="test-status">' + title + ' at ' + targetText + '</h3>',
        '  <p class="s2-challenge-prompt">' + body + '</p>',
        '  <div class="s2-challenge-locked"><span class="s2-challenge-label">Committed prediction</span><strong data-s2-challenge="locked-prediction"></strong></div>',
        '  <div class="s2-challenge-actions">',
        p && p.error ? '    <button type="button" class="s2-challenge-btn s2-challenge-btn--primary" data-s2-challenge-action="retry-test" data-s2-challenge="retry-test" data-focus-key="retry-test">Try test again</button>' : '',
        '    <button type="button" class="s2-challenge-btn s2-challenge-btn--ghost" data-s2-challenge-action="cancel-test" data-s2-challenge="cancel" data-focus-key="cancel-test">Cancel test</button>',
        '  </div>',
        '</div>'
      ].join('\n');
      contentEl.querySelector('[data-s2-challenge="locked-prediction"]').textContent = p ? explainPendingPrediction(p.prediction) : '';
    }

    function metricMarkup(label, field) {
      return '<div class="s2-challenge-metric"><span class="s2-challenge-metric-label">' + label + '</span><strong class="s2-challenge-metric-value" data-field="' + field + '"></strong></div>';
    }

    function revealHeadingMarkup(matched, isDemo) {
      var label = matched ? 'Prediction matched' : 'Prediction did not match';
      return [
        '<div class="s2-challenge-verdict ' + (matched ? 's2-challenge-verdict--matched' : 's2-challenge-verdict--diff') + '" data-s2-challenge="verdict" data-matched="' + (matched ? 'true' : 'false') + '">',
        matched ? ICON_MATCH : ICON_DIFF,
        '<div><h3 class="s2-challenge-reveal-title" id="' + uid + '-question" tabindex="-1" data-s2-challenge="reveal-title" data-focus-key="reveal-title">' + label + '</h3>',
        '<p class="s2-challenge-verdict-detail" data-s2-challenge="verdict-detail"></p></div>',
        isDemo ? '<span class="s2-challenge-demo-tag">Classroom demo</span>' : '',
        '</div>'
      ].join('\n');
    }

    function currentCircuitNote(result) {
      if (!result || !hostState) return '';
      var currentReady = hostState.status === 'ready' && snapshotMatches(hostState.snapshot, hostState.r, hostState.f);
      if (currentReady && hostState.r === result.target.r && hostState.f === result.target.f) return '';
      var rText = isNum(hostState.r) ? formatOhm(hostState.r) : '\u2014';
      var fText = isNum(hostState.f) ? formatHz(hostState.f) : '\u2014';
      return 'Current workspace circuit: R = ' + rText + ', f = ' + fText + '. This captured result stays from the test settings above.';
    }

    function renderCoreRevealed() {
      var result = core.result;
      var s = result.snapshot;
      var animateClass = animateReveal && !document.hidden ? ' s2-challenge-reveal-enter' : '';
      animateReveal = false;
      var kind = result.kind;
      var verdictDetail = '';
      var predictionText = '';
      var predictionDetail = '';
      var metrics = '';
      if (kind === 'wave') {
        verdictDetail = result.matched ? 'OUT fell below the IN tolerance band at the tested frequency.' : 'The simulated OUT did not fall below the IN tolerance band as predicted.';
        predictionText = WAVE_PREDICTION_LABEL[result.prediction.value];
        predictionDetail = 'Selected before the test at R = ' + formatOhm(result.target.r) + ', f = ' + formatHz(result.target.f) + '.';
        metrics = [
          metricMarkup('OUT across C1', 'out-vpp'),
          metricMarkup('IN drive', 'in-vpp'),
          metricMarkup('Gain', 'gain-db'),
          metricMarkup('Measured cutoff', 'cutoff-hz'),
          metricMarkup('Test frequency', 'test-f'),
          metricMarkup('OUT band', 'output-band')
        ].join('');
      } else if (kind === 'probe') {
        verdictDetail = result.matched ? 'Your probe choice matches the simulated bands.' : 'The simulated bands point to a different probe choice.';
        predictionText = PROBE_PREDICTION_LABEL[result.prediction.value];
        predictionDetail = 'For a reading of ' + formatVpp(result.prediction.reading) + ' at R = ' + formatOhm(result.target.r) + ', f = ' + formatHz(result.target.f) + '.';
        metrics = [
          metricMarkup('Simulated outcome', 'classification'),
          metricMarkup('OUT amplitude', 'out-vpp'),
          metricMarkup('IN band', 'input-band'),
          metricMarkup('OUT band', 'output-band'),
          metricMarkup('Reading shown', 'reading-vpp'),
          metricMarkup('Measured cutoff', 'cutoff-hz')
        ].join('');
      } else {
        verdictDetail = result.matched ? 'Within 0.5 dB of the -3.01 dB target.' : (s.gain_db > CUTOFF_DB ? 'Still above -3 dB, closer to the passband.' : 'Below -3 dB, further into the stopband.');
        if (result.prediction.mode === 'r') {
          predictionText = 'R = ' + formatOhm(result.prediction.value);
          predictionDetail = 'Chosen to move the -3 dB cutoff near ' + formatHz(result.prediction.targetF) + ' at f = ' + formatHz(result.prediction.targetF) + '.';
        } else {
          predictionText = 'f = ' + formatHz(result.prediction.value);
          predictionDetail = 'Chosen to sit near the -3 dB cutoff with R fixed at ' + formatOhm(result.prediction.fixedR) + '.';
        }
        metrics = [
          metricMarkup('Measured cutoff', 'cutoff-hz'),
          metricMarkup('Gain at test frequency', 'gain-db'),
          metricMarkup('Test resistance', 'test-r'),
          metricMarkup('Test frequency', 'test-f'),
          metricMarkup('OUT amplitude', 'out-vpp'),
          metricMarkup('IN drive', 'in-vpp')
        ].join('');
      }
      var explanation = kind === 'wave' ? waveExplanation(result) : (kind === 'probe' ? probeExplanation(result) : cutoffExplanation(result));
      var captureNote = 'Captured from the matching simulated preview at R = ' + formatOhm(result.target.r) + ', f = ' + formatHz(result.target.f) + '. Temporary test settings are not saved to the lab log.';
      contentEl.innerHTML = [
        '<section class="s2-challenge-reveal' + animateClass + '" data-s2-challenge="reveal" aria-labelledby="' + uid + '-question">',
        revealHeadingMarkup(result.matched, result.demo),
        '  <div class="s2-challenge-compare">',
        '    <div class="s2-challenge-prediction-card">',
        '      <span class="s2-challenge-label">Your prediction</span>',
        '      <strong class="s2-challenge-prediction-value" data-s2-challenge="prediction-value"></strong>',
        '      <p class="s2-challenge-prediction-detail" data-s2-challenge="prediction-detail"></p>',
        '    </div>',
        '    <div class="s2-challenge-outcome-card" data-s2-challenge="outcome">',
        '      <span class="s2-challenge-outcome-label">Simulated outcome</span>',
        '      <div class="s2-challenge-metrics">' + metrics + '</div>',
        '    </div>',
        '  </div>',
        '  <p class="s2-challenge-explanation" data-s2-challenge="explanation"></p>',
        '  <p class="s2-challenge-capture-note">' + captureNote + '</p>',
        '  <p class="s2-challenge-current-note" data-s2-challenge="current-note" hidden></p>',
        '  <div class="s2-challenge-actions">',
        '    <button type="button" class="s2-challenge-btn s2-challenge-btn--primary" data-s2-challenge-action="retry-core" data-s2-challenge="retry" data-focus-key="retry-core">Retry experiment</button>',
        '    <button type="button" class="s2-challenge-btn" data-s2-challenge-action="next-core" data-s2-challenge="next" data-focus-key="next-core">Next experiment</button>',
        '    <button type="button" class="s2-challenge-btn s2-challenge-btn--ghost" data-s2-challenge-action="restore-core" data-s2-challenge="restore" data-focus-key="restore-core">Restore circuit</button>',
        '  </div>',
        '</section>',
        renderMysteryLauncher()
      ].join('\n');
      contentEl.querySelector('[data-s2-challenge="verdict-detail"]').textContent = verdictDetail;
      contentEl.querySelector('[data-s2-challenge="prediction-value"]').textContent = predictionText;
      contentEl.querySelector('[data-s2-challenge="prediction-detail"]').textContent = predictionDetail;
      contentEl.querySelector('[data-s2-challenge="explanation"]').textContent = explanation;
      var noteEl = contentEl.querySelector('[data-s2-challenge="current-note"]');
      var extraNote = currentCircuitNote(result);
      if (extraNote) {
        noteEl.hidden = false;
        noteEl.textContent = extraNote;
      }
      var field = function (name, value) {
        var el = contentEl.querySelector('[data-field="' + name + '"]');
        if (el) el.textContent = value;
      };
      if (kind === 'wave') {
        field('test-f', formatHz(s.f));
        field('in-vpp', formatVpp(s.input_vpp));
        field('out-vpp', formatVpp(s.output_vpp));
        field('gain-db', formatDb(s.gain_db));
        field('cutoff-hz', formatHz(s.cutoff_hz));
        field('output-band', formatBand(s.output_band));
      } else if (kind === 'probe') {
        field('reading-vpp', formatVpp(result.prediction.reading));
        field('input-band', formatBand(s.input_band));
        field('output-band', formatBand(s.output_band));
        field('classification', PROBE_OUTCOME_LABEL[result.outcome]);
        field('out-vpp', formatVpp(s.output_vpp));
        field('cutoff-hz', formatHz(s.cutoff_hz));
      } else {
        field('test-r', formatOhm(s.r));
        field('test-f', formatHz(s.f));
        field('cutoff-hz', formatHz(s.cutoff_hz));
        field('gain-db', formatDb(s.gain_db));
        field('out-vpp', formatVpp(s.output_vpp));
        field('in-vpp', formatVpp(s.input_vpp));
      }
    }

    function renderMysteryPredict() {
      var m = mystery;
      var obs = m.observation;
      var candidates = mysteryCandidates(obs, lastModel);
      contentEl.innerHTML = [
        '<div class="s2-challenge-panel s2-challenge-mystery" data-s2-challenge="mystery">',
        '  <div class="s2-challenge-mystery-top"><button type="button" class="s2-challenge-btn s2-challenge-btn--ghost s2-challenge-btn--compact" data-s2-challenge-action="mystery-back" data-s2-challenge="mystery-back" data-focus-key="mystery-back">Back to guided rounds</button></div>',
        '  <h3 class="s2-challenge-question" id="' + uid + '-question" tabindex="-1" data-s2-challenge="mystery-title">Choose a more informative second frequency</h3>',
        '  <div class="s2-challenge-observation" data-s2-challenge="observation" aria-label="Captured observation">',
        '    <span class="s2-challenge-label">Captured observation \u00b7 actual preview</span>',
        '    <p data-s2-challenge="observation-line"></p>',
        '    <p data-s2-challenge="observation-bands"></p>',
        '  </div>',
        '  <p class="s2-challenge-prompt">Choose a second frequency for the same resistance and say what you expect. Then run the test to check the simulated bands.</p>',
        '  <fieldset class="s2-challenge-fieldset">',
        '    <legend>Second frequency</legend>',
        '    <div class="s2-challenge-chip-row" role="group" aria-label="Second frequency" data-s2-challenge="mystery-freqs"></div>',
        '  </fieldset>',
        '  <fieldset class="s2-challenge-fieldset">',
        '    <legend>What do you expect and why?</legend>',
        '    <div class="s2-challenge-options" role="group" aria-label="Explanation prediction">',
        '      <button type="button" class="s2-challenge-option" data-s2-challenge="mystery-explanation" data-s2-challenge-action="mystery-explanation" data-value="sep" data-focus-key="mystery-exp-sep" aria-pressed="false"><span class="s2-challenge-option-mark" aria-hidden="true"></span><span class="s2-challenge-option-text" data-s2-challenge="exp-sep-text"></span></button>',
        '      <button type="button" class="s2-challenge-option" data-s2-challenge="mystery-explanation" data-s2-challenge-action="mystery-explanation" data-value="ovl" data-focus-key="mystery-exp-ovl" aria-pressed="false"><span class="s2-challenge-option-mark" aria-hidden="true"></span><span class="s2-challenge-option-text" data-s2-challenge="exp-ovl-text"></span></button>',
        '    </div>',
        '  </fieldset>',
        '  <p class="s2-challenge-hint" data-s2-challenge="mystery-hint"></p>',
        '  <p class="s2-challenge-local-note" data-s2-challenge="mystery-attempts"></p>',
        '  <div class="s2-challenge-actions">',
        '    <button type="button" class="s2-challenge-btn s2-challenge-btn--primary" data-s2-challenge-action="mystery-run" data-s2-challenge="mystery-run" data-focus-key="mystery-run">Run mystery test</button>',
        '  </div>',
        '</div>'
      ].join('\n');
      contentEl.querySelector('[data-s2-challenge="observation-line"]').textContent = 'At R = ' + formatOhm(obs.r) + ', f = ' + formatHz(obs.f) + ', a meter read ' + formatVpp(obs.reading) + '.';
      contentEl.querySelector('[data-s2-challenge="observation-bands"]').textContent = 'IN band ' + formatBand(obs.input_band) + ' and OUT band ' + formatBand(obs.output_band) + ' both include that reading, so the probe is ambiguous.';
      contentEl.querySelector('[data-s2-challenge="exp-sep-text"]').textContent = 'It separates them: OUT falls as frequency rises while IN stays at ' + formatVpp(obs.input_vpp) + '.';
      contentEl.querySelector('[data-s2-challenge="exp-ovl-text"]').textContent = 'It stays ambiguous: both bands still include a reading near the input.';
      var freqWrap = contentEl.querySelector('[data-s2-challenge="mystery-freqs"]');
      candidates.forEach(function (f) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 's2-challenge-chip';
        btn.setAttribute('data-s2-challenge', 'mystery-frequency');
        btn.setAttribute('data-s2-challenge-action', 'mystery-frequency');
        btn.setAttribute('data-value', String(f));
        btn.setAttribute('data-focus-key', 'mystery-freq-' + f);
        btn.setAttribute('aria-pressed', m.chosenF === f ? 'true' : 'false');
        if (m.chosenF === f) btn.classList.add('s2-challenge-chip--selected');
        btn.textContent = formatHz(f);
        freqWrap.appendChild(btn);
      });
      var expBtns = contentEl.querySelectorAll('[data-s2-challenge="mystery-explanation"]');
      for (var i = 0; i < expBtns.length; i += 1) {
        var on = expBtns[i].getAttribute('data-value') === m.explanation;
        expBtns[i].setAttribute('aria-pressed', on ? 'true' : 'false');
        if (on) expBtns[i].classList.add('s2-challenge-option--selected');
      }
      var run = contentEl.querySelector('[data-s2-challenge="mystery-run"]');
      run.disabled = !(m.chosenF && m.explanation);
      var hint = contentEl.querySelector('[data-s2-challenge="mystery-hint"]');
      hint.textContent = run.disabled ? 'Choose a frequency and an explanation before running the test.' : 'Ready to run the test at R = ' + formatOhm(obs.r) + ', f = ' + formatHz(m.chosenF) + '.';
      var attemptsEl = contentEl.querySelector('[data-s2-challenge="mystery-attempts"]');
      attemptsEl.textContent = m.attempts > 0 ? 'Local attempts in this session: ' + m.attempts + '. Kept only in this panel, not saved to the lab log.' : 'This optional mystery is not saved to the lab log.';
    }

    function renderMysteryRevealed() {
      var m = mystery;
      var result = m.result;
      var s = result.snapshot;
      var obs = result.observation;
      var animateClass = animateReveal && !document.hidden ? ' s2-challenge-reveal-enter' : '';
      animateReveal = false;
      var candidates = mysteryCandidates(obs, lastModel);
      var explanation = mysteryExplanation(result, candidates);
      var verdictDetail = result.matched
        ? 'Your explanation matches the simulated bands at this frequency.'
        : (result.actualSeparate ? 'The simulated bands separate here, even though the prediction expected overlap.' : 'The simulated bands still overlap here, even though the prediction expected separation.');
      var expShort = result.explanation === 'sep' ? 'Expect the bands to separate' : 'Expect the reading to stay ambiguous';
      var observationLine = 'Captured earlier at R = ' + formatOhm(obs.r) + ', f = ' + formatHz(obs.f) + ': reading ' + formatVpp(obs.reading) + ', with IN ' + formatBand(obs.input_band) + ' and OUT ' + formatBand(obs.output_band) + '.';
      contentEl.innerHTML = [
        '<section class="s2-challenge-reveal s2-challenge-mystery" data-s2-challenge="mystery-reveal" aria-labelledby="' + uid + '-question">',
        '  <div class="s2-challenge-mystery-top"><button type="button" class="s2-challenge-btn s2-challenge-btn--ghost s2-challenge-btn--compact" data-s2-challenge-action="mystery-back" data-s2-challenge="mystery-back" data-focus-key="mystery-back">Back to guided rounds</button></div>',
        revealHeadingMarkup(result.matched, false),
        '  <p class="s2-challenge-observation-note" data-s2-challenge="mystery-observation"></p>',
        '  <div class="s2-challenge-compare">',
        '    <div class="s2-challenge-prediction-card">',
        '      <span class="s2-challenge-label">Your prediction</span>',
        '      <strong class="s2-challenge-prediction-value" data-s2-challenge="prediction-value"></strong>',
        '      <p class="s2-challenge-prediction-detail" data-s2-challenge="prediction-detail"></p>',
        '    </div>',
        '    <div class="s2-challenge-outcome-card" data-s2-challenge="outcome">',
        '      <span class="s2-challenge-outcome-label">Simulated outcome</span>',
        '      <div class="s2-challenge-metrics">',
        metricMarkup('Second frequency', 'chosen-f'),
        metricMarkup('IN band', 'input-band'),
        metricMarkup('OUT band', 'output-band'),
        metricMarkup('OUT amplitude', 'out-vpp'),
        metricMarkup('Measured cutoff', 'cutoff-hz'),
        metricMarkup('Band overlap', 'overlap-range'),
        '      </div>',
        '    </div>',
        '  </div>',
        '  <p class="s2-challenge-explanation" data-s2-challenge="explanation"></p>',
        '  <p class="s2-challenge-capture-note">Captured from the matching simulated preview at R = ' + formatOhm(result.target.r) + ', f = ' + formatHz(result.target.f) + '. Local attempts this session: ' + (m.attempts || 0) + ' (not saved to the lab log).</p>',
        '  <p class="s2-challenge-current-note" data-s2-challenge="current-note" hidden></p>',
        '  <div class="s2-challenge-actions">',
        '    <button type="button" class="s2-challenge-btn s2-challenge-btn--primary" data-s2-challenge-action="mystery-retry" data-s2-challenge="mystery-retry" data-focus-key="mystery-retry">Try mystery again</button>',
        '    <button type="button" class="s2-challenge-btn" data-s2-challenge-action="mystery-restore" data-s2-challenge="mystery-restore" data-focus-key="mystery-restore">Restore circuit</button>',
        '    <button type="button" class="s2-challenge-btn s2-challenge-btn--ghost" data-s2-challenge-action="mystery-back" data-focus-key="mystery-back">Back to guided rounds</button>',
        '  </div>',
        '</section>'
      ].join('\n');
      contentEl.querySelector('[data-s2-challenge="mystery-observation"]').textContent = observationLine;
      contentEl.querySelector('[data-s2-challenge="verdict-detail"]').textContent = verdictDetail;
      contentEl.querySelector('[data-s2-challenge="prediction-value"]').textContent = formatHz(result.chosenF) + ' \u00b7 ' + expShort;
      contentEl.querySelector('[data-s2-challenge="prediction-detail"]').textContent = result.explanation === 'sep'
        ? 'Expected OUT to fall while IN stays at ' + formatVpp(obs.input_vpp) + ', separating the bands.'
        : 'Expected both bands to keep including a reading near the input, so the probe stays ambiguous.';
      contentEl.querySelector('[data-s2-challenge="explanation"]').textContent = explanation;
      var noteEl = contentEl.querySelector('[data-s2-challenge="current-note"]');
      var extraNote = currentCircuitNote(result);
      if (extraNote) {
        noteEl.hidden = false;
        noteEl.textContent = extraNote;
      }
      var overlapText = result.actualSeparate ? 'None (bands disjoint)' : formatRange(result.overlap) + (result.touch ? ' overlap' : ' Vpp overlap');
      var field = function (name, value) {
        var el = contentEl.querySelector('[data-field="' + name + '"]');
        if (el) el.textContent = value;
      };
      field('chosen-f', formatHz(result.chosenF));
      field('input-band', formatBand(s.input_band));
      field('output-band', formatBand(s.output_band));
      field('out-vpp', formatVpp(s.output_vpp));
      field('cutoff-hz', formatHz(s.cutoff_hz));
      field('overlap-range', overlapText);
    }

    /* ------------------------------ Observations ------------------------------ */

    function findAmbiguousObservation() {
      for (var i = observations.length - 1; i >= 0; i -= 1) {
        if (observations[i] && observations[i].outcome === 'both') return observations[i];
      }
      return null;
    }

    /* ------------------------------ FSM actions ------------------------------ */

    function beginRound(kind, cycle, options) {
      var opts = options || {};
      if (!lastModel) return false;
      var round = null;
      if (kind === 'wave') round = deriveWaveRound(lastModel, cycle);
      else if (kind === 'cutoff') round = deriveCutoffRound(lastModel, cycle);
      else if (kind === 'probe') round = deriveProbeRound(lastModel, cycle);
      if (!round) {
        setNotice('This circuit does not offer a feasible ' + kind + ' experiment right now.', 'warn');
        return false;
      }
      var base = null;
      if (hostState && validSetting(hostState.r, hostState.f)) base = { r: hostState.r, f: hostState.f };
      if (!base && core && core.baseline && validSetting(core.baseline.r, core.baseline.f)) base = { r: core.baseline.r, f: core.baseline.f };
      if (!base) base = { r: 1000, f: 1000 };
      core = {
        caseIndex: Math.max(0, Math.floor(cycle || 0)),
        round: round,
        phase: 'predict',
        prediction: null,
        cutoff: round.kind === 'cutoff' ? initialCutoffState(round) : null,
        result: null,
        demo: false,
        baseline: { r: base.r, f: base.f }
      };
      mode = 'core';
      pending = null;
      if (opts.focus) requestFocus('[data-s2-challenge="question"]');
      if (!opts.deferRender) render();
      return true;
    }

    function makePending(kind, target, prediction, demo) {
      return {
        kind: kind,
        target: { r: target.r, f: target.f },
        prediction: prediction,
        resetId: hostState && isNum(hostState.resetId) ? hostState.resetId : 0,
        error: false,
        demo: !!demo
      };
    }

    function dispatchPending() {
      if (!pending || !canTest) return;
      var target = { r: pending.target.r, f: pending.target.f };
      var beforeState = hostState;
      var accepted = false;
      try {
        accepted = bridge.setCircuit(target) === true;
      } catch (err) {
        accepted = false;
      }
      if (!accepted) {
        var wasMystery = pending && pending.kind === 'mystery';
        pending = null;
        if (wasMystery && mystery) {
          mystery.phase = 'predict';
          mystery.result = null;
        } else if (core) {
          core.phase = 'predict';
          core.result = null;
        }
        setNotice('The workspace did not accept that circuit change. Your prediction is still here.', 'warn');
        requestFocus(wasMystery ? '[data-s2-challenge="mystery-run"]' : '[data-s2-challenge="run"]');
        render();
        return;
      }
      if (!pending) return;
      if (hostState !== beforeState) {
        evaluatePending();
        return;
      }
      if (hostState && hostState.status === 'ready' && sameSetting(hostState.r, pending.target.r) && sameSetting(hostState.f, pending.target.f) && snapshotMatches(hostState.snapshot, pending.target.r, pending.target.f)) {
        completePending(hostState.snapshot);
      }
    }

    function evaluatePending() {
      if (!pending || destroyed || !hostState) return;
      if (hostState.active !== KEY) return;
      var p = pending;
      var reset = isNum(hostState.resetId) ? hostState.resetId : 0;
      if (reset !== p.resetId) {
        cancelPending('Circuit was reset while the preview was loading. Test cancelled; your prediction is still here.', false);
        return;
      }
      if (hostState.status === 'error') {
        if (!p.error) {
          p.error = true;
          if (focusIsInside()) requestFocus('[data-s2-challenge="test-status"]');
          render();
        }
        return;
      }
      if (hostState.status === 'invalid') {
        cancelPending('Settings became invalid while the preview was loading. Test cancelled.', false);
        return;
      }
      if (!sameSetting(hostState.r, p.target.r) || !sameSetting(hostState.f, p.target.f)) {
        cancelPending('The circuit changed manually while the preview was loading. Test cancelled; your prediction is still here.', false);
        return;
      }
      if (hostState.status === 'ready' && snapshotMatches(hostState.snapshot, p.target.r, p.target.f)) {
        completePending(hostState.snapshot);
        return;
      }
      if (p.error && hostState.status !== 'error') {
        p.error = false;
        render();
      }
    }

    function cancelPending(text, userAction) {
      if (!pending) return;
      var kind = pending.kind;
      pending = null;
      if (kind === 'mystery' && mystery) {
        mystery.phase = 'predict';
        mystery.result = null;
      } else if (core) {
        core.phase = 'predict';
        core.result = null;
      }
      if (text) setNotice(text, 'info');
      if (!destroyed && view && !view.hidden && (userAction || focusIsInside())) {
        requestFocus(kind === 'mystery' ? '[data-s2-challenge="mystery-run"]' : '[data-s2-challenge="run"]');
      }
      if (!destroyed) render();
    }

    function completePending(snapshot) {
      if (!pending || !isSnapshotShape(snapshot)) return;
      var p = pending;
      pending = null;
      var summary = snapshotSummary(snapshot);
      if (p.kind === 'mystery' && mystery) {
        var inB = summary.input_band;
        var outB = summary.output_band;
        var overlap = bandsOverlap(inB, outB);
        var lo = Math.max(inB[0], outB[0]);
        var hi = Math.min(inB[1], outB[1]);
        var eps = EPS * Math.max(1, Math.abs(lo), Math.abs(hi));
        var touch = !!(overlap && (hi - lo) <= eps * 4);
        var actualSeparate = !overlap;
        var expectedSeparate = p.prediction.explanation === 'sep';
        mystery.result = {
          kind: 'mystery',
          chosenF: p.prediction.chosenF,
          explanation: p.prediction.explanation,
          observation: mystery.observation,
          target: { r: p.target.r, f: p.target.f },
          snapshot: summary,
          actualSeparate: actualSeparate,
          overlap: overlap ? [lo, hi] : null,
          touch: touch,
          matched: expectedSeparate === actualSeparate,
          predictedSeparate: expectedSeparate
        };
        mystery.phase = 'revealed';
        mystery.attempts = (mystery.attempts || 0) + 1;
        localMysteryAttempts = mystery.attempts;
        animateReveal = true;
        if (focusIsInside()) requestFocus('[data-s2-challenge="reveal-title"]');
        render();
        return;
      }
      if (!core) return;
      var result = null;
      if (p.prediction.kind === 'wave') {
        var waveOutcome = waveOutcomeFromSnapshot(snapshot);
        result = {
          kind: 'wave',
          prediction: { value: p.prediction.value },
          target: { r: p.target.r, f: p.target.f },
          snapshot: summary,
          outcome: waveOutcome,
          matched: p.prediction.value === waveOutcome,
          demo: !!p.demo
        };
      } else if (p.prediction.kind === 'cutoff') {
        var near = Math.abs(summary.gain_db - CUTOFF_DB) <= CUTOFF_NEAR_DB;
        result = {
          kind: 'cutoff',
          prediction: {
            mode: p.prediction.mode,
            value: p.prediction.value,
            targetF: p.prediction.targetF,
            fixedR: p.prediction.fixedR,
            r: p.prediction.r,
            f: p.prediction.f
          },
          target: { r: p.target.r, f: p.target.f },
          snapshot: summary,
          outcome: near ? 'near' : 'far',
          matched: near,
          demo: !!p.demo
        };
      } else if (p.prediction.kind === 'probe') {
        var probeOutcome = classifyReading(p.prediction.reading, summary.input_band, summary.output_band);
        result = {
          kind: 'probe',
          prediction: { value: p.prediction.value, reading: p.prediction.reading },
          target: { r: p.target.r, f: p.target.f },
          snapshot: summary,
          outcome: probeOutcome,
          matched: p.prediction.value === probeOutcome,
          demo: !!p.demo
        };
        var observation = {
          r: summary.r,
          f: summary.f,
          reading: p.prediction.reading,
          input_vpp: summary.input_vpp,
          output_vpp: summary.output_vpp,
          input_band: summary.input_band.slice(),
          output_band: summary.output_band.slice(),
          cutoff_hz: summary.cutoff_hz,
          suggested_hz: summary.suggested_hz,
          capacitance_f: summary.c,
          gain_db: summary.gain_db,
          outcome: probeOutcome
        };
        observations.push(observation);
        if (observations.length > 30) observations.shift();
      }
      if (!result) return;
      core.result = result;
      core.phase = 'revealed';
      animateReveal = true;
      if (focusIsInside()) requestFocus('[data-s2-challenge="reveal-title"]');
      render();
    }

    function startDemo() {
      if (!canInteract() || !canTest || !lastModel || pending) return;
      if (mode === 'mystery') return;
      setNotice('');
      var round = deriveWaveRound(lastModel, 0);
      if (!round) {
        setNotice('No feasible classroom demo case is available for this circuit.', 'warn');
        return;
      }
      var base = hostState && validSetting(hostState.r, hostState.f) ? { r: hostState.r, f: hostState.f } : { r: 1000, f: 1000 };
      core = {
        caseIndex: 0,
        round: round,
        phase: 'predict',
        prediction: 'out',
        cutoff: null,
        result: null,
        demo: true,
        baseline: { r: base.r, f: base.f }
      };
      mode = 'core';
      pending = makePending('core', { r: round.r, f: round.f }, { kind: 'wave', value: 'out' }, true);
      core.phase = 'testing';
      requestFocus('[data-s2-challenge="test-status"]');
      render();
      dispatchPending();
    }

    function runCore() {
      if (!canInteract() || !canTest || !core || core.phase !== 'predict' || pending) return;
      var round = core.round;
      var prediction = null;
      var target = null;
      if (round.kind === 'wave' || round.kind === 'probe') {
        if (!core.prediction) {
          setNotice('Choose a prediction before running the test.', 'warn');
          return;
        }
        prediction = round.kind === 'wave'
          ? { kind: 'wave', value: core.prediction }
          : { kind: 'probe', value: core.prediction, reading: round.reading };
        target = { r: round.r, f: round.f };
      } else {
        if (!core.cutoff) return;
        if (core.cutoff.invalid) {
          setNotice('Fix the highlighted value before running the test.', 'warn');
          return;
        }
        var modeC = core.cutoff.mode;
        var value = core.cutoff.values[modeC];
        var min = modeC === 'r' ? R_MIN : F_MIN;
        var max = modeC === 'r' ? R_MAX : F_MAX;
        if (!isNum(value) || value < min || value > max) {
          core.cutoff.invalid = true;
          core.cutoff.error = modeC === 'r' ? 'Enter R between 220 and 4700 \u03a9.' : 'Enter a frequency between 50 and 5000 Hz.';
          updateCutoffInPlace(false);
          setNotice('Fix the highlighted value before running the test.', 'warn');
          return;
        }
        if (modeC === 'r') target = { r: value, f: round.targetF };
        else target = { r: round.fixedR, f: value };
        if (!validSetting(target.r, target.f)) {
          setNotice('Those settings are outside the supported circuit range.', 'warn');
          return;
        }
        prediction = {
          kind: 'cutoff',
          mode: modeC,
          value: value,
          targetF: round.targetF,
          fixedR: round.fixedR,
          r: target.r,
          f: target.f
        };
      }
      setNotice('');
      core.demo = false;
      pending = makePending('core', target, prediction, false);
      core.phase = 'testing';
      core.result = null;
      requestFocus('[data-s2-challenge="test-status"]');
      render();
      dispatchPending();
    }

    function retryPending() {
      if (!canInteract() || !canTest || !pending) return;
      pending.error = false;
      setNotice('');
      requestFocus('[data-s2-challenge="test-status"]');
      render();
      dispatchPending();
    }

    function retryCore() {
      if (!canInteract() || !core || pending || core.phase !== 'revealed') return;
      setNotice('');
      core.phase = 'predict';
      core.result = null;
      core.demo = false;
      if (core.round.kind === 'cutoff') {
        core.cutoff = initialCutoffState(core.round);
        requestFocus('[data-s2-challenge="track"]');
      } else {
        core.prediction = null;
        requestFocus('[data-s2-challenge="option"]');
      }
      render();
    }

    function nextCore() {
      if (!canInteract() || !core || pending || core.phase !== 'revealed') return;
      setNotice('');
      var nextKind = core.round.kind === 'wave' ? 'cutoff' : (core.round.kind === 'cutoff' ? 'probe' : 'wave');
      var nextCycle = core.round.kind === 'probe' ? core.caseIndex + 1 : core.caseIndex;
      if (!beginRound(nextKind, nextCycle, { focus: true })) render();
    }

    function restoreCore() {
      if (!canInteract() || !canTest || !core || pending || core.phase !== 'revealed') return;
      var base = core.baseline && validSetting(core.baseline.r, core.baseline.f) ? core.baseline : { r: 1000, f: 1000 };
      var accepted = false;
      try {
        accepted = bridge.setCircuit({ r: base.r, f: base.f }) === true;
      } catch (err) {
        accepted = false;
      }
      if (!accepted) {
        setNotice('The workspace did not accept the restore settings. Your result is still shown.', 'warn');
        return;
      }
      core.phase = 'predict';
      core.result = null;
      core.demo = false;
      core.prediction = null;
      if (core.round.kind === 'cutoff') core.cutoff = initialCutoffState(core.round);
      setNotice('Circuit restored to R = ' + formatOhm(base.r) + ', f = ' + formatHz(base.f) + '. Choose a prediction and run again.', 'info');
      requestFocus(core.round.kind === 'cutoff' ? '[data-s2-challenge="track"]' : '[data-s2-challenge="option"]');
      render();
    }

    function openMystery() {
      if (!canInteract() || !canTest || pending || !canTest) return;
      var obs = findAmbiguousObservation();
      if (!obs) return;
      setNotice('');
      mode = 'mystery';
      var base = hostState && validSetting(hostState.r, hostState.f) ? { r: hostState.r, f: hostState.f } : (core && core.baseline ? { r: core.baseline.r, f: core.baseline.f } : { r: 1000, f: 1000 });
      mystery = {
        observation: obs,
        chosenF: null,
        explanation: null,
        phase: 'predict',
        result: null,
        attempts: localMysteryAttempts,
        baseline: { r: base.r, f: base.f }
      };
      requestFocus('[data-s2-challenge="mystery-title"]');
      render();
    }

    function backToCore() {
      if (!canInteract() || pending || !mystery) return;
      if (mystery.phase === 'testing') return;
      setNotice('');
      mode = 'core';
      mystery = null;
      requestFocus('[data-s2-challenge="mystery-open"]');
      render();
    }

    function restMysteryCircuit() {
      if (!canInteract() || !canTest || !mystery || pending || mystery.phase !== 'revealed') return;
      var base = mystery.baseline && validSetting(mystery.baseline.r, mystery.baseline.f) ? mystery.baseline : { r: 1000, f: 1000 };
      var accepted = false;
      try {
        accepted = bridge.setCircuit({ r: base.r, f: base.f }) === true;
      } catch (err) {
        accepted = false;
      }
      if (!accepted) {
        setNotice('The workspace did not accept the restore settings. Your result is still shown.', 'warn');
        return;
      }
      mystery.phase = 'predict';
      mystery.result = null;
      mystery.chosenF = null;
      mystery.explanation = null;
      setNotice('Circuit restored to R = ' + formatOhm(base.r) + ', f = ' + formatHz(base.f) + '. Choose again for the same captured observation.', 'info');
      requestFocus('[data-s2-challenge="mystery-title"]');
      render();
    }

    function retryMystery() {
      if (!canInteract() || !mystery || pending || mystery.phase !== 'revealed') return;
      setNotice('');
      mystery.phase = 'predict';
      mystery.result = null;
      mystery.chosenF = null;
      mystery.explanation = null;
      requestFocus('[data-s2-challenge="mystery-title"]');
      render();
    }

    function runMystery() {
      if (!canInteract() || !canTest || mode !== 'mystery' || !mystery || mystery.phase !== 'predict' || pending) return;
      if (!mystery.chosenF || !mystery.explanation) {
        setNotice('Choose a frequency and an explanation before running the test.', 'warn');
        return;
      }
      var obs = mystery.observation;
      if (!obs || !validSetting(obs.r, mystery.chosenF)) {
        setNotice('Those mystery settings are outside the supported circuit range.', 'warn');
        return;
      }
      setNotice('');
      pending = makePending('mystery', { r: obs.r, f: mystery.chosenF }, { kind: 'mystery', chosenF: mystery.chosenF, explanation: mystery.explanation });
      mystery.phase = 'testing';
      mystery.result = null;
      requestFocus('[data-s2-challenge="test-status"]');
      render();
      dispatchPending();
    }

    /* ------------------------------ Event handlers ------------------------------ */

    function onViewClick(evt) {
      if (!canInteract()) return;
      var node = evt.target;
      if (!node || !node.closest) return;
      var actionEl = node.closest('[data-s2-challenge-action]');
      if (!actionEl || !view.contains(actionEl)) return;
      var action = actionEl.getAttribute('data-s2-challenge-action');
      if (action === 'demo') {
        startDemo();
      } else if (action === 'select-option') {
        if (!core || core.phase !== 'predict' || pending || core.round.kind === 'cutoff') return;
        var value = actionEl.getAttribute('data-value');
        var allowed = core.round.kind === 'wave' ? ['out', 'in', 'both'] : ['in', 'out', 'both', 'neither'];
        if (allowed.indexOf(value) < 0) return;
        core.prediction = value;
        core.demo = false;
        setNotice('');
        requestFocus('[data-focus-key="option-' + value + '"]');
        render();
      } else if (action === 'run-core') {
        runCore();
      } else if (action === 'cancel-test') {
        cancelPending('Test cancelled. Your prediction is still here.', true);
      } else if (action === 'retry-test') {
        retryPending();
      } else if (action === 'retry-core') {
        retryCore();
      } else if (action === 'next-core') {
        nextCore();
      } else if (action === 'restore-core') {
        restoreCore();
      } else if (action === 'cutoff-mode') {
        if (!core || core.round.kind !== 'cutoff' || core.phase !== 'predict' || pending || !core.cutoff) return;
        var nextMode = actionEl.getAttribute('data-mode');
        if (nextMode !== 'r' && nextMode !== 'f') return;
        if (nextMode === 'r' && !core.round.hasModeR) return;
        if (nextMode === 'f' && !core.round.hasModeF) return;
        if (core.cutoff.mode === nextMode) return;
        core.cutoff.mode = nextMode;
        core.cutoff.invalid = false;
        core.cutoff.error = '';
        setNotice('');
        requestFocus('[data-focus-key="cutoff-mode-' + nextMode + '"]');
        render();
      } else if (action === 'cutoff-step-down' || action === 'cutoff-step-up') {
        if (!core || core.round.kind !== 'cutoff' || core.phase !== 'predict' || pending || !core.cutoff) return;
        var isR = core.cutoff.mode === 'r';
        var min = isR ? R_MIN : F_MIN;
        var max = isR ? R_MAX : F_MAX;
        var pos = valueToPos(core.cutoff.values[core.cutoff.mode], min, max);
        var delta = action === 'cutoff-step-up' ? 0.03 : -0.03;
        core.cutoff.values[core.cutoff.mode] = posToValue(pos + delta, min, max, isR);
        core.cutoff.invalid = false;
        core.cutoff.error = '';
        setNotice('');
        updateCutoffInPlace(true);
      } else if (action === 'mystery-open') {
        openMystery();
      } else if (action === 'mystery-back') {
        backToCore();
      } else if (action === 'mystery-frequency') {
        if (!mystery || mystery.phase !== 'predict' || pending) return;
        var f = Number(actionEl.getAttribute('data-value'));
        if (!isNum(f) || f < F_MIN || f > F_MAX) return;
        mystery.chosenF = f;
        setNotice('');
        requestFocus('[data-focus-key="mystery-freq-' + f + '"]');
        render();
      } else if (action === 'mystery-explanation') {
        if (!mystery || mystery.phase !== 'predict' || pending) return;
        var exp = actionEl.getAttribute('data-value');
        if (exp !== 'sep' && exp !== 'ovl') return;
        mystery.explanation = exp;
        setNotice('');
        requestFocus('[data-focus-key="mystery-exp-' + exp + '"]');
        render();
      } else if (action === 'mystery-run') {
        runMystery();
      } else if (action === 'mystery-retry') {
        retryMystery();
      } else if (action === 'mystery-restore') {
        restMysteryCircuit();
      }
    }

    function updateCutoffFromInput(input) {
      if (!core || core.round.kind !== 'cutoff' || !core.cutoff || core.phase !== 'predict' || pending) return;
      var modeC = core.cutoff.mode;
      var isR = modeC === 'r';
      var min = isR ? R_MIN : F_MIN;
      var max = isR ? R_MAX : F_MAX;
      var text = String(input.value == null ? '' : input.value).trim();
      var n = Number(text);
      if (!text || !Number.isFinite(n) || n < min || n > max) {
        core.cutoff.invalid = true;
        core.cutoff.error = isR ? 'Enter R between 220 and 4700 \u03a9.' : 'Enter a frequency between 50 and 5000 Hz.';
      } else {
        core.cutoff.invalid = false;
        core.cutoff.error = '';
        core.cutoff.values[modeC] = n;
        setNotice('');
      }
      updateCutoffInPlace(false);
    }

    function onViewInput(evt) {
      if (!canInteract()) return;
      var target = evt.target;
      if (!target || !target.getAttribute) return;
      if (target.getAttribute('data-s2-challenge') === 'cutoff-input') updateCutoffFromInput(target);
    }

    function cutoffTrackContext() {
      if (!core || core.round.kind !== 'cutoff' || !core.cutoff || core.phase !== 'predict' || pending) return null;
      var modeC = core.cutoff.mode;
      var isR = modeC === 'r';
      return {
        isR: isR,
        min: isR ? R_MIN : F_MIN,
        max: isR ? R_MAX : F_MAX
      };
    }

    function applyTrackPos(ctx, pos) {
      if (!core || !core.cutoff) return;
      var value = posToValue(pos, ctx.min, ctx.max, ctx.isR);
      core.cutoff.values[core.cutoff.mode] = value;
      core.cutoff.invalid = false;
      core.cutoff.error = '';
      setNotice('');
      updateCutoffInPlace(true);
    }

    function onViewKeyDown(evt) {
      if (!canInteract()) return;
      var target = evt.target;
      if (!target || !target.closest) return;
      var track = target.closest('[data-s2-challenge="track"]');
      if (!track || !view.contains(track)) return;
      if (dragState) return;
      var ctx = cutoffTrackContext();
      if (!ctx) return;
      var key = evt.key;
      var handled = true;
      var value = core.cutoff.values[core.cutoff.mode];
      var pos = valueToPos(value, ctx.min, ctx.max);
      if (key === 'ArrowRight' || key === 'ArrowUp') applyTrackPos(ctx, pos + 0.02);
      else if (key === 'ArrowLeft' || key === 'ArrowDown') applyTrackPos(ctx, pos - 0.02);
      else if (key === 'PageUp') applyTrackPos(ctx, pos + 0.1);
      else if (key === 'PageDown') applyTrackPos(ctx, pos - 0.1);
      else if (key === 'Home') applyTrackPos(ctx, 0);
      else if (key === 'End') applyTrackPos(ctx, 1);
      else if (key === 'Enter' || key === ' ') {
        /* Explicitly do nothing: the test is run only from the Run test button. */
        handled = false;
      } else handled = false;
      if (handled) {
        evt.preventDefault();
        evt.stopPropagation();
      }
    }

    function trackXFromEvent(svg, evt) {
      try {
        var pt = svg.createSVGPoint();
        pt.x = evt.clientX;
        pt.y = evt.clientY;
        var ctm = svg.getScreenCTM();
        if (!ctm) return null;
        var local = pt.matrixTransform(ctm.inverse());
        return local.x;
      } catch (err) {
        var rect = svg.getBoundingClientRect();
        if (!rect.width) return null;
        return ((evt.clientX - rect.left) / rect.width) * 340;
      }
    }

    function applyPointerToTrack(svg, evt) {
      var ctx = cutoffTrackContext();
      if (!ctx) return;
      var x = trackXFromEvent(svg, evt);
      if (!isNum(x)) return;
      var pos = (x - TRACK_X0) / (TRACK_X1 - TRACK_X0);
      applyTrackPos(ctx, pos);
    }

    function onViewPointerDown(evt) {
      if (!canInteract()) return;
      if (evt.button != null && evt.button !== 0) return;
      var target = evt.target;
      if (!target || !target.closest) return;
      var track = target.closest('[data-s2-challenge="track"]');
      if (!track || !view.contains(track)) return;
      if (!cutoffTrackContext()) return;
      dragState = { svg: track, pointerId: evt.pointerId };
      try { track.setPointerCapture(evt.pointerId); } catch (err) { /* optional capture */ }
      try { track.focus({ preventScroll: true }); } catch (err2) { try { track.focus(); } catch (err3) { /* ignore */ } }
      applyPointerToTrack(track, evt);
      evt.preventDefault();
    }

    function onViewPointerMove(evt) {
      if (!canInteract() || !dragState) return;
      if (evt.pointerId !== dragState.pointerId) return;
      if (!view.contains(dragState.svg)) {
        dragState = null;
        return;
      }
      applyPointerToTrack(dragState.svg, evt);
      evt.preventDefault();
    }

    function onViewPointerUp(evt) {
      if (!dragState || evt.pointerId !== dragState.pointerId) return;
      try {
        if (dragState.svg && dragState.svg.hasPointerCapture && dragState.svg.hasPointerCapture(dragState.pointerId)) {
          dragState.svg.releasePointerCapture(dragState.pointerId);
        }
      } catch (err) { /* already released */ }
      dragState = null;
    }

    view.addEventListener('click', onViewClick);
    view.addEventListener('input', onViewInput);
    view.addEventListener('change', onViewInput);
    view.addEventListener('keydown', onViewKeyDown);
    view.addEventListener('pointerdown', onViewPointerDown);
    view.addEventListener('pointermove', onViewPointerMove);
    view.addEventListener('pointerup', onViewPointerUp);
    view.addEventListener('pointercancel', onViewPointerUp);

    /* ------------------------------ Public update ------------------------------ */

    function update(nextState) {
      if (destroyed) return;
      hostState = nextState && typeof nextState === 'object' ? nextState : null;
      var active = !!(hostState && hostState.active === KEY);
      var resetId = hostState && isNum(hostState.resetId) ? hostState.resetId : 0;

      if (hostState && hostState.status === 'ready' && snapshotMatches(hostState.snapshot, hostState.r, hostState.f) && isSnapshotShape(hostState.snapshot)) {
        lastModel = modelFromSnapshot(hostState.snapshot);
      }

      if (!active) {
        if (pending) {
          var pendingKind = pending.kind;
          pending = null;
          if (pendingKind === 'mystery' && mystery) {
            mystery.phase = 'predict';
            mystery.result = null;
          } else if (core) {
            core.phase = 'predict';
            core.result = null;
          }
          noticeText = 'Test cancelled because you left Predict. Your prediction is still here.';
          noticeKind = 'info';
        }
        stopAnimations();
        explicitFocus = null;
        if (view && !view.hidden) {
          view.hidden = true;
          view.setAttribute('data-active', 'false');
        }
        lastRenderKey = '';
        lastActive = false;
        lastResetId = resetId;
        syncNotice();
        return;
      }

      view.hidden = false;
      view.setAttribute('data-active', 'true');
      lastActive = true;

      if (lastResetId === null) {
        lastResetId = resetId;
      } else if (resetId !== lastResetId) {
        lastResetId = resetId;
        if (pending) {
          cancelPending('Circuit was reset while the preview was loading. Test cancelled; your prediction is still here.', false);
        } else if (core && core.phase === 'predict' && mode === 'core') {
          setNotice('Circuit was reset. Your prediction is still here.', 'info');
        }
      }

      if (canTest && lastModel && !core) {
        beginRound('wave', 0, { focus: false, deferRender: true });
      }

      if (pending) {
        evaluatePending();
      }

      render();
    }

    function destroy() {
      if (destroyed) return;
      destroyed = true;
      stopAnimations();
      if (view) {
        view.removeEventListener('click', onViewClick);
        view.removeEventListener('input', onViewInput);
        view.removeEventListener('change', onViewInput);
        view.removeEventListener('keydown', onViewKeyDown);
        view.removeEventListener('pointerdown', onViewPointerDown);
        view.removeEventListener('pointermove', onViewPointerMove);
        view.removeEventListener('pointerup', onViewPointerUp);
        view.removeEventListener('pointercancel', onViewPointerUp);
        if (view.parentNode) view.parentNode.removeChild(view);
      }
      view = null;
      contentEl = null;
      noticeEl = null;
      stepEl = null;
      demoBtn = null;
      hostState = null;
      lastModel = null;
      core = null;
      mystery = null;
      pending = null;
      observations = [];
      localMysteryAttempts = 0;
      explicitFocus = null;
      dragState = null;
      lastRenderKey = '';
    }

    return { update: update, destroy: destroy };
  }

  window.ScopeChallenge = { mount: mount };
})();

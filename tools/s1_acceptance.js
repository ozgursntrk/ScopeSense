#!/usr/bin/env node
'use strict';

/*
 * ScopeSense Sprint 1 independent acceptance suite.
 *
 *   node tools/s1_acceptance.js --baseline
 *   node tools/s1_acceptance.js --integrated
 *   node tools/s1_acceptance.js --self-test
 *
 * The suite always uses a fresh SCOPE_HOME under this checkout's tmp/, a free
 * loopback port, real Django migrations/demo, local ngspice and a local Chrome
 * profile. It never intercepts or mocks preview HTTP traffic. See
 * docs/s1-acceptance.md for the full contract and reporting rules.
 */

const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const net = require('node:net');
const crypto = require('node:crypto');
const { spawn, spawnSync } = require('node:child_process');

let chromium = null;
let playwrightLoadError = null;
try {
  ({ chromium } = require('playwright'));
} catch (error) {
  playwrightLoadError = error;
}

const ROOT = path.resolve(__dirname, '..');
const TMP_ROOT = path.join(ROOT, 'tmp');
const SHOTS_ROOT = path.join(TMP_ROOT, 'shots');
const RUNS_ROOT = path.join(TMP_ROOT, 's1-acceptance');
const HELPER_PATH = path.join(__dirname, 's1_acceptance.py');

const FEATURED_KEYS = ['rc-lowpass', 'diode-halfwave', 'bjt-bias'];
const C_DEFAULT = 1e-7;
const VIN_DEFAULT = 2.0;
const BAND_DEFAULT = 0.05;
const SUGGEST_CANDIDATES = [100, 200, 1000, 2000, 5000];
const EPS = 1e-9;
const PAYLOAD_KEYS = [
  'resistance_ohm', 'frequency_hz', 'capacitance_f', 'input_vpp', 'output_vpp',
  'rms_v', 'gain_db', 'phase_deg', 'cutoff_hz', 'input_band', 'output_band',
  'suggested_hz', 'reading_vpp', 'verdict', 'drive', 'wave',
];
const VERDICTS = ['preview', 'inconclusive', 'possible_input', 'consistent', 'mismatch'];
const DESIGN_TOKENS = {
  '--s1-ink': '#1b1c1f',
  '--s1-muted': '#5c5f65',
  '--s1-line': '#d7d7d4',
  '--s1-paper': '#f6f6f4',
  '--s1-accent': '#e9541e',
  '--s1-scope': '#191b1e',
  '--s1-in': '#d8dce2',
  '--s1-out': '#ff7847',
};
const OLD_TEAL_COLORS = [
  'rgb(0, 132, 117)', 'rgb(79, 224, 196)', 'rgb(7, 103, 88)', 'rgb(2, 88, 75)',
  'rgb(2, 156, 133)', 'rgb(0, 121, 107)', 'rgb(98, 226, 221)', 'rgb(145, 188, 198)',
  'rgb(9, 36, 49)', 'rgb(36, 68, 89)', 'rgb(170, 195, 208)', 'rgb(181, 203, 215)',
  'rgb(237, 244, 242)', 'rgb(224, 241, 236)', 'rgb(237, 242, 239)', 'rgb(245, 246, 243)',
];
const S1_REQUIRED_ASSETS = [
  '/static/showcase_home.css',
  '/static/rc_workspace.css',
  '/static/rc_instruments.css',
  '/static/showcase_home.js',
  '/static/rc_instruments.js',
  '/static/rc_workspace.js',
];

/* -------------------------------------------------------------------------- */
/* Pure independent reference mathematics and validators                      */
/* -------------------------------------------------------------------------- */

function isFiniteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

function isClose(actual, expected, rel = 1e-3, abs = 1e-4) {
  return Math.abs(actual - expected) <= Math.max(abs, rel * Math.abs(expected));
}

function normalizeAngle(angle) {
  let value = angle;
  while (value > 180) value -= 360;
  while (value < -180) value += 360;
  return value;
}

function idealBands(resistance, frequency, capacitance = C_DEFAULT, inputVpp = VIN_DEFAULT) {
  const cutoff = 1 / (2 * Math.PI * resistance * capacitance);
  const x = frequency / cutoff;
  const ratio = 1 / Math.hypot(1, x);
  const outputVpp = inputVpp * ratio;
  return {
    cutoffHz: cutoff,
    ratio,
    outputVpp,
    inputBand: [inputVpp * (1 - BAND_DEFAULT), inputVpp * (1 + BAND_DEFAULT)],
    outputBand: [outputVpp * (1 - BAND_DEFAULT), outputVpp * (1 + BAND_DEFAULT)],
  };
}

function bandsOverlap(first, second, eps = EPS) {
  return !(first[1] < second[0] - eps || second[1] < first[0] - eps);
}

function classifyVerdict(reading, inputBand, outputBand, eps = EPS) {
  if (reading === null || reading === undefined) return 'preview';
  const inInput = reading >= inputBand[0] - eps && reading <= inputBand[1] + eps;
  const inOutput = reading >= outputBand[0] - eps && reading <= outputBand[1] + eps;
  if (inInput && inOutput) return 'inconclusive';
  if (inInput) return 'possible_input';
  if (inOutput) return 'consistent';
  return 'mismatch';
}

function suggestedFrequency(resistance, frequency, capacitance = C_DEFAULT, inputVpp = VIN_DEFAULT) {
  const base = idealBands(resistance, frequency, capacitance, inputVpp);
  if (!bandsOverlap(base.inputBand, base.outputBand)) return null;
  for (const candidate of SUGGEST_CANDIDATES) {
    const candidateBands = idealBands(resistance, candidate, capacitance, inputVpp);
    if (!bandsOverlap(base.inputBand, candidateBands.outputBand)) return candidate;
  }
  return null;
}

function rcReference(resistance, frequency, reading = null, options = {}) {
  const capacitance = options.capacitance ?? C_DEFAULT;
  const inputVpp = options.inputVpp ?? VIN_DEFAULT;
  if (!isFiniteNumber(resistance) || resistance <= 0) throw new Error('resistance_ohm must be positive');
  if (!isFiniteNumber(frequency) || frequency <= 0) throw new Error('frequency_hz must be positive');
  if (!isFiniteNumber(capacitance) || capacitance <= 0) throw new Error('capacitance_f must be positive');
  if (!isFiniteNumber(inputVpp) || inputVpp <= 0) throw new Error('input_vpp must be positive');
  if (reading !== null && reading !== undefined && !isFiniteNumber(reading)) {
    throw new Error('reading_vpp must be null or finite');
  }
  const bands = idealBands(resistance, frequency, capacitance, inputVpp);
  const phaseRad = -Math.atan(frequency / bands.cutoffHz);
  const outputVpp = bands.outputVpp;
  return {
    resistance_ohm: resistance,
    frequency_hz: frequency,
    capacitance_f: capacitance,
    input_vpp: inputVpp,
    output_vpp: outputVpp,
    rms_v: outputVpp / (2 * Math.SQRT2),
    gain_db: 20 * Math.log10(bands.ratio),
    phase_deg: phaseRad * 180 / Math.PI,
    cutoff_hz: bands.cutoffHz,
    input_band: bands.inputBand,
    output_band: bands.outputBand,
    suggested_hz: suggestedFrequency(resistance, frequency, capacitance, inputVpp),
    reading_vpp: reading === null || reading === undefined ? null : reading,
    verdict: classifyVerdict(reading, bands.inputBand, bands.outputBand),
  };
}

function validatePreviewBody(body) {
  const issues = [];
  if (body === null || typeof body !== 'object' || Array.isArray(body)) {
    return ['request body must be a JSON object'];
  }
  const keys = Object.keys(body);
  const allowed = new Set(['resistance_ohm', 'frequency_hz', 'reading_vpp']);
  for (const key of keys) {
    if (!allowed.has(key)) issues.push(`unexpected request key: ${key}`);
  }
  for (const key of ['resistance_ohm', 'frequency_hz']) {
    if (!(key in body)) {
      issues.push(`missing request key: ${key}`);
      continue;
    }
    const value = body[key];
    if (!isFiniteNumber(value)) {
      issues.push(`${key} must be a finite JSON number`);
      continue;
    }
    if (key === 'resistance_ohm' && !(value >= 220 && value <= 4700)) {
      issues.push('resistance_ohm outside 220..4700');
    }
    if (key === 'frequency_hz' && !(value >= 50 && value <= 5000)) {
      issues.push('frequency_hz outside 50..5000');
    }
  }
  if ('reading_vpp' in body && body.reading_vpp !== null && body.reading_vpp !== undefined) {
    if (!isFiniteNumber(body.reading_vpp)) {
      issues.push('reading_vpp must be null or a finite JSON number');
    } else if (!(body.reading_vpp >= 0 && body.reading_vpp <= 100)) {
      issues.push('reading_vpp outside 0..100');
    }
  }
  return issues;
}

function solve3x3(matrix, vector) {
  const aug = matrix.map((row, index) => [...row, vector[index]]);
  for (let col = 0; col < 3; col += 1) {
    let pivot = col;
    for (let row = col + 1; row < 3; row += 1) {
      if (Math.abs(aug[row][col]) > Math.abs(aug[pivot][col])) pivot = row;
    }
    if (Math.abs(aug[pivot][col]) < 1e-15) throw new Error('singular least-squares system');
    if (pivot !== col) [aug[col], aug[pivot]] = [aug[pivot], aug[col]];
    const divisor = aug[col][col];
    for (let j = col; j < 4; j += 1) aug[col][j] /= divisor;
    for (let row = 0; row < 3; row += 1) {
      if (row === col) continue;
      const factor = aug[row][col];
      for (let j = col; j < 4; j += 1) aug[row][j] -= factor * aug[col][j];
    }
  }
  return [aug[0][3], aug[1][3], aug[2][3]];
}

function fitSinusoid(points, frequency) {
  if (!Array.isArray(points) || points.length < 4) throw new Error('need at least four samples');
  const omega = 2 * Math.PI * frequency;
  let count = 0;
  let s = 0; let c = 0; let ss = 0; let cc = 0; let sc = 0;
  let y = 0; let ys = 0; let yc = 0;
  for (let index = 0; index < points.length; index += 1) {
    const pair = points[index];
    if (!Array.isArray(pair) || pair.length !== 2) {
      throw new Error(`sample ${index} is not a [time, volts] pair`);
    }
    const [t, value] = pair;
    if (!isFiniteNumber(t) || !isFiniteNumber(value)) {
      throw new Error(`sample ${index} contains a non-finite value`);
    }
    const sine = Math.sin(omega * t);
    const cosine = Math.cos(omega * t);
    count += 1;
    s += sine; c += cosine;
    ss += sine * sine; cc += cosine * cosine; sc += sine * cosine;
    y += value; ys += value * sine; yc += value * cosine;
  }
  const [dc, sinCoef, cosCoef] = solve3x3(
    [[count, s, c], [s, ss, sc], [c, sc, cc]],
    [y, ys, yc],
  );
  const amplitude = Math.hypot(sinCoef, cosCoef);
  const phaseDeg = Math.atan2(cosCoef, sinCoef) * 180 / Math.PI;
  let residual = 0;
  let maxResidual = 0;
  for (const [t, value] of points) {
    const predicted = dc + sinCoef * Math.sin(omega * t) + cosCoef * Math.cos(omega * t);
    const diff = Math.abs(value - predicted);
    residual += diff * diff;
    if (diff > maxResidual) maxResidual = diff;
  }
  return {
    dc,
    amplitude,
    pp: 2 * amplitude,
    phaseDeg,
    residualRms: Math.sqrt(residual / count),
    maxResidual,
  };
}

function validateWaveform(points, label, frequency, issues) {
  if (!Array.isArray(points)) {
    issues.push(`${label} must be an array of [time, volts] pairs`);
    return null;
  }
  if (points.length < 128) issues.push(`${label} needs at least 128 pairs, got ${points.length}`);
  let previous = null;
  let good = true;
  for (let index = 0; index < points.length; index += 1) {
    const pair = points[index];
    if (!Array.isArray(pair) || pair.length !== 2) {
      issues.push(`${label}[${index}] is not a two-element pair`);
      good = false;
      break;
    }
    const [t, volts] = pair;
    if (!isFiniteNumber(t) || !isFiniteNumber(volts)) {
      issues.push(`${label}[${index}] contains a non-finite or non-numeric value`);
      good = false;
      break;
    }
    if (t < -1e-12) {
      issues.push(`${label}[${index}] has a negative timestamp`);
      good = false;
      break;
    }
    if (previous !== null && t < previous - 1e-15) {
      issues.push(`${label} timestamps are not sorted at index ${index}`);
      good = false;
      break;
    }
    previous = t;
  }
  if (!good) return null;
  if (!(points[points.length - 1][0] > points[0][0])) {
    issues.push(`${label} timestamps do not advance`);
    return null;
  }
  try {
    return fitSinusoid(points, frequency);
  } catch (error) {
    issues.push(`${label} fit failed: ${error.message}`);
    return null;
  }
}

function validatePreviewPayload(payload, request) {
  const issues = [];
  if (payload === null || typeof payload !== 'object' || Array.isArray(payload)) {
    return ['payload must be a JSON object'];
  }
  const resistance = request.resistance_ohm;
  const frequency = request.frequency_hz;
  const reading = request.reading_vpp === undefined ? null : request.reading_vpp;
  const capacitance = request.capacitance_f ?? C_DEFAULT;
  const inputVpp = request.input_vpp ?? VIN_DEFAULT;
  const expectedKeys = new Set(PAYLOAD_KEYS);
  const actualKeys = Object.keys(payload);
  const missing = PAYLOAD_KEYS.filter((key) => !(key in payload));
  const extra = actualKeys.filter((key) => !expectedKeys.has(key));
  if (missing.length) issues.push(`missing payload keys: ${missing.join(', ')}`);
  if (extra.length) issues.push(`unexpected payload keys: ${extra.join(', ')}`);
  let reference;
  try {
    reference = rcReference(resistance, frequency, reading, { capacitance, inputVpp });
  } catch (error) {
    return issues.concat([`invalid request reference: ${error.message}`]);
  }
  const numericKeys = [
    'resistance_ohm', 'frequency_hz', 'capacitance_f', 'input_vpp', 'output_vpp',
    'rms_v', 'gain_db', 'phase_deg', 'cutoff_hz',
  ];
  for (const key of numericKeys) {
    const value = payload[key];
    if (!isFiniteNumber(value)) {
      issues.push(`${key} must be a finite JSON number`);
      continue;
    }
    const expected = reference[key];
    if (key === 'gain_db') {
      if (Math.abs(value - expected) > 0.02) issues.push(`${key} disagrees with analytic value`);
    } else if (key === 'phase_deg') {
      if (Math.abs(normalizeAngle(value - expected)) > 0.05) {
        issues.push(`${key} disagrees with analytic value`);
      }
    } else if (key === 'capacitance_f') {
      if (!isClose(value, expected, 1e-6, 1e-9)) issues.push(`${key} disagrees with contract constant`);
    } else if (key === 'input_vpp') {
      if (!isClose(value, expected, 1e-6, 1e-9)) issues.push(`${key} disagrees with contract constant`);
    } else if (!isClose(value, expected, 1e-3, 1e-4)) {
      issues.push(`${key} disagrees with analytic value`);
    }
  }
  for (const key of ['input_band', 'output_band']) {
    const band = payload[key];
    if (!Array.isArray(band) || band.length !== 2 || !band.every(isFiniteNumber)) {
      issues.push(`${key} must be two finite numbers`);
      continue;
    }
    if (band[0] > band[1]) issues.push(`${key} is reversed`);
    for (const index of [0, 1]) {
      if (!isClose(band[index], reference[key][index], 1e-3, 1e-4)) {
        issues.push(`${key}[${index}] is not the inclusive +/-5% bound`);
      }
    }
  }
  const suggested = payload.suggested_hz;
  if (reference.suggested_hz === null) {
    if (suggested !== null && suggested !== undefined) {
      issues.push('suggested_hz should be null when bands are disjoint');
    }
  } else if (!isFiniteNumber(suggested) || !Number.isInteger(suggested)
    || suggested !== reference.suggested_hz) {
    issues.push(`suggested_hz should be ${reference.suggested_hz}`);
  }
  const readingEcho = payload.reading_vpp;
  if (reading === null) {
    if (readingEcho !== null && readingEcho !== undefined) {
      issues.push('reading_vpp must be null for a preview');
    }
  } else if (!isFiniteNumber(readingEcho) || !isClose(readingEcho, reading, 1e-6, 1e-6)) {
    issues.push('reading_vpp does not echo the checked reading');
  }
  const verdict = payload.verdict;
  if (!VERDICTS.includes(verdict)) {
    issues.push('verdict is not a supported label');
  } else if (verdict !== reference.verdict) {
    issues.push(`verdict ${JSON.stringify(verdict)} should be ${JSON.stringify(reference.verdict)}`);
  }
  if (reading !== null && VERDICTS.includes(verdict)) {
    const expected = classifyVerdict(reading, reference.input_band, reference.output_band);
    if (verdict !== expected) issues.push('verdict disagrees with inclusive band classification');
  }
  const drive = payload.drive;
  const wave = payload.wave;
  const driveFit = validateWaveform(drive, 'drive', frequency, issues);
  const waveFit = validateWaveform(wave, 'wave', frequency, issues);
  if (Array.isArray(drive) && Array.isArray(wave)) {
    if (drive.length !== wave.length) {
      issues.push('drive and wave arrays must have the same length');
    } else {
      for (let index = 0; index < drive.length; index += 1) {
        const first = drive[index];
        const second = wave[index];
        if (Array.isArray(first) && Array.isArray(second)
          && isFiniteNumber(first[0]) && isFiniteNumber(second[0])) {
          const tolerance = 1e-9 + 1e-6 * Math.max(Math.abs(first[0]), Math.abs(second[0]));
          if (Math.abs(first[0] - second[0]) > tolerance) {
            issues.push(`drive and wave time columns differ at index ${index}`);
            break;
          }
        }
      }
    }
  }
  const outputVpp = payload.output_vpp;
  if (driveFit) {
    if (!isClose(driveFit.pp, inputVpp, 0.03, 0.05)) {
      issues.push('drive channel peak-to-peak does not match the 2 Vpp source');
    }
    if (Math.abs(driveFit.dc) > 0.05 * inputVpp) issues.push('drive channel has an unexpected DC offset');
    if (driveFit.amplitude > 0 && (driveFit.residualRms > 0.02 * driveFit.amplitude
      || driveFit.maxResidual > 0.15 * driveFit.amplitude)) {
      issues.push('drive channel is not a clean sinusoid');
    }
  }
  if (waveFit) {
    const targetAmp = isFiniteNumber(outputVpp) ? outputVpp : reference.output_vpp;
    if (!isClose(waveFit.pp, targetAmp, 0.03, 0.05)) {
      issues.push('wave channel amplitude does not match output_vpp');
    }
    if (waveFit.amplitude > 0 && (waveFit.residualRms > 0.02 * waveFit.amplitude
      || waveFit.maxResidual > 0.15 * waveFit.amplitude)) {
      issues.push('wave channel is not a clean sinusoid');
    }
  }
  if (driveFit && waveFit) {
    const measured = normalizeAngle(waveFit.phaseDeg - driveFit.phaseDeg);
    const expected = reference.phase_deg;
    if (Math.abs(normalizeAngle(measured - expected)) > 2.5) {
      issues.push('drive/wave phase alignment disagrees with analytic phase shift');
    }
  }
  return issues;
}

/* -------------------------------------------------------------------------- */
/* Redaction and pure helper self-tests                                      */
/* -------------------------------------------------------------------------- */

function redactString(input, secrets = []) {
  let text = String(input ?? '');
  for (const secret of secrets) {
    if (secret && typeof secret === 'string' && secret.length >= 4) {
      text = text.split(secret).join('[REDACTED]');
    }
  }
  text = text.replace(/eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}/g, '[REDACTED_JWT]');
  text = text.replace(/(Bearer\s+)[A-Za-z0-9._~+/=-]+/gi, '$1[REDACTED]');
  text = text.replace(/((?:Set-Cookie|Cookie)\s*:\s*)[^\r\n]+/gi, '$1[REDACTED]');
  text = text.replace(
    /("(?:token|access|refresh|password|secret|cookie|authorization|jwt|api_key)"\s*:\s*)"[^"]*"/gi,
    '$1"[REDACTED]"',
  );
  return text;
}

function redactDeep(value, secrets = [], keyName = '') {
  if (value === null || value === undefined) return value;
  if (/(token|password|secret|cookie|authorization|jwt|api_key)/i.test(keyName)) {
    return '[REDACTED]';
  }
  if (typeof value === 'string') return redactString(value, secrets);
  if (Array.isArray(value)) return value.map((item) => redactDeep(item, secrets, keyName));
  if (typeof value === 'object') {
    const out = {};
    for (const [key, item] of Object.entries(value)) {
      out[key] = redactDeep(item, secrets, key);
    }
    return out;
  }
  return value;
}

function analyticPayloadForSelfTest(resistance, frequency, reading = null, samples = 192) {
  const fc = 1 / (2 * Math.PI * resistance * C_DEFAULT);
  const ratio = 1 / Math.sqrt(1 + (frequency / fc) ** 2);
  const outVpp = 2 * ratio;
  const phase = -Math.atan(frequency / fc);
  const inputBand = [1.9, 2.1];
  const outputBand = [outVpp * 0.95, outVpp * 1.05];
  let suggested = null;
  if (bandsOverlap(inputBand, outputBand)) {
    for (const candidate of SUGGEST_CANDIDATES) {
      const candidateBands = idealBands(resistance, candidate);
      if (!bandsOverlap(inputBand, candidateBands.outputBand)) {
        suggested = candidate;
        break;
      }
    }
  }
  const drive = [];
  const wave = [];
  const span = 3 / frequency;
  for (let index = 0; index < samples; index += 1) {
    const t = span * index / (samples - 1);
    drive.push([t, Math.sin(2 * Math.PI * frequency * t)]);
    wave.push([t, ratio * Math.sin(2 * Math.PI * frequency * t + phase)]);
  }
  return {
    resistance_ohm: resistance,
    frequency_hz: frequency,
    capacitance_f: C_DEFAULT,
    input_vpp: 2,
    output_vpp: outVpp,
    rms_v: outVpp / (2 * Math.SQRT2),
    gain_db: 20 * Math.log10(ratio),
    phase_deg: phase * 180 / Math.PI,
    cutoff_hz: fc,
    input_band: inputBand,
    output_band: outputBand,
    suggested_hz: suggested,
    reading_vpp: reading,
    verdict: classifyVerdict(reading, inputBand, outputBand),
    drive,
    wave,
  };
}

function runSelfTest() {
  const results = [];
  const check = (name, fn) => {
    try {
      fn();
      results.push({ name, status: 'pass' });
    } catch (error) {
      results.push({ name, status: 'fail', error: error.message });
    }
  };
  const assert = (condition, message) => {
    if (!condition) throw new Error(message || 'assertion failed');
  };
  const deepCopy = (value) => JSON.parse(JSON.stringify(value));

  check('reference analytic values', () => {
    const rc = rcReference(1000, 1000);
    assert(isClose(rc.cutoff_hz, 1591.5494309189535, 1e-7, 1e-6), 'cutoff');
    assert(isClose(rc.output_vpp, 1.6933310502891046, 0.01, 0.005), 'output_vpp');
    assert(Math.abs(rc.output_vpp - 2 / Math.hypot(1, 2 * Math.PI * 1000 * 1000 * C_DEFAULT)) < 1e-12, 'formula');
    assert(isClose(rc.rms_v, 0.5986772761499166, 0.01, 0.005), 'rms');
    assert(Math.abs(rc.gain_db - (-1.4450701210377972)) < 1e-5, 'gain');
    assert(Math.abs(rc.phase_deg - (-32.14190762593127)) < 1e-5, 'phase');
  });
  check('verdict sequence and inclusive bands', () => {
    assert(rcReference(1000, 100, 2.0).verdict === 'inconclusive', '100 Hz ambiguous');
    assert(rcReference(1000, 200, 2.0).verdict === 'inconclusive', '200 Hz ambiguous');
    assert(rcReference(1000, 1000, 2.0).verdict === 'possible_input', 'input only');
    assert(rcReference(1000, 1000, 1.69).verdict === 'consistent', 'consistent');
    assert(rcReference(1000, 1000, 0.5).verdict === 'mismatch', 'mismatch');
    const ref = rcReference(1000, 1000);
    assert(rcReference(1000, 1000, ref.output_band[1]).verdict === 'consistent', 'upper inclusive');
    assert(rcReference(1000, 1000, ref.output_band[1] + 1e-5).verdict === 'mismatch', 'upper outside');
    assert(rcReference(1000, 1000, ref.output_band[0] - 1e-6).verdict === 'mismatch', 'lower outside');
    assert(rcReference(1000, 100, 1.99).verdict === 'inconclusive', 'overlap');
  });
  check('suggestions and off-grid analytic channel', () => {
    assert(rcReference(1000, 100).suggested_hz === 1000, '1000/100');
    assert(rcReference(1000, 200).suggested_hz === 1000, '1000/200');
    assert(rcReference(1000, 1000).suggested_hz === null, '1000/1000');
    assert(rcReference(4700, 100).suggested_hz === 200, '4700/100');
    assert(rcReference(4700, 200).suggested_hz === null, '4700/200');
    const off = rcReference(1370, 1450, 1.25);
    assert(isClose(off.output_vpp, 1.2503160076649928, 0.01, 0.005), 'off-grid output');
    assert(isClose(off.phase_deg, -51.29889629046026, 0.01, 0.05), 'off-grid phase');
    assert(off.verdict === 'consistent', 'off-grid verdict');
  });
  check('request body valid and adversarial', () => {
    assert(validatePreviewBody({ resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null }).length === 0, 'valid null');
    assert(validatePreviewBody({ resistance_ohm: 220, frequency_hz: 50, reading_vpp: 0 }).length === 0, 'valid edge low');
    assert(validatePreviewBody({ resistance_ohm: 4700, frequency_hz: 5000, reading_vpp: 100 }).length === 0, 'valid edge high');
    const bad = [
      null, [], {}, { resistance_ohm: 1000 }, { resistance_ohm: '1000', frequency_hz: 1000 },
      { resistance_ohm: 219.9, frequency_hz: 1000 }, { resistance_ohm: 4700.1, frequency_hz: 1000 },
      { resistance_ohm: 1000, frequency_hz: 49.9 }, { resistance_ohm: 1000, frequency_hz: 5000.1 },
      { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: -0.1 },
      { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: 100.1 },
      { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: '1.69' },
      { resistance_ohm: 1000, frequency_hz: 1000, netlist: 'V1 in 0 0' },
      { resistance_ohm: 1000, frequency_hz: 1000, tolerance: 5 },
    ];
    for (const body of bad) assert(validatePreviewBody(body).length > 0, `accepted bad body ${JSON.stringify(body)}`);
  });
  check('payload positive independent channels', () => {
    for (const [r, f, reading] of [[1000, 1000, null], [1000, 1000, 1.69], [1000, 100, 2], [4700, 100, null], [1370, 1450, 1.25]]) {
      const payload = analyticPayloadForSelfTest(r, f, reading);
      const issues = validatePreviewPayload(payload, { resistance_ohm: r, frequency_hz: f, reading_vpp: reading });
      assert(issues.length === 0, `${r}/${f}/${reading}: ${issues.join('; ')}`);
    }
  });
  check('payload adversarial mutations', () => {
    const base = () => analyticPayloadForSelfTest(1000, 100, 2.0);
    const mutations = [
      ['missing key', (p) => { delete p.wave; }],
      ['extra key', (p) => { p.netlist = 'V1 in 0 0'; }],
      ['tampered output', (p) => { p.output_vpp = 1.9; }],
      ['tampered rms', (p) => { p.rms_v = 0.9; }],
      ['tampered gain', (p) => { p.gain_db = -0.5; }],
      ['phase sign', (p) => { p.phase_deg = -p.phase_deg; }],
      ['tampered cutoff', (p) => { p.cutoff_hz = 1200; }],
      ['tampered input band', (p) => { p.input_band = [1.8, 2.2]; }],
      ['tampered output band', (p) => { p.output_band = [1.5, 1.9]; }],
      ['wrong suggestion', (p) => { p.suggested_hz = 500; }],
      ['wrong verdict', (p) => { p.verdict = 'consistent'; }],
      ['wrong echo', (p) => { p.reading_vpp = 1.7; }],
      ['scalar waveform', (p) => { p.drive = p.drive[0]; }],
      ['unsorted timestamps', (p) => { p.drive.reverse(); }],
      ['short waveform', (p) => { p.wave = p.wave.slice(0, 64); }],
      ['swapped channels', (p) => { [p.drive, p.wave] = [p.wave, p.drive]; }],
      ['swapped times', (p) => { p.wave[10][0] += 0.01; }],
      ['nan sample', (p) => { p.wave[3][1] = Number.NaN; }],
      ['string sample', (p) => { p.drive[5][1] = '1.0'; }],
      ['single outlier', (p) => { p.drive[4][1] += 0.4; }],
      ['phase misalignment', (p) => {
        p.wave = p.drive.map(([t]) => [t, 0.9 * Math.sin(2 * Math.PI * 100 * t + 0.2)]);
      }],
      ['wrong amplitude', (p) => { p.wave = p.wave.map(([t]) => [t, Math.sin(2 * Math.PI * 100 * t)]); }],
      ['scalar payload', (p) => { p.wave = 'waves'; }],
    ];
    for (const [name, mutate] of mutations) {
      const payload = base();
      mutate(payload);
      const issues = validatePreviewPayload(payload, { resistance_ohm: 1000, frequency_hz: 100, reading_vpp: 2.0 });
      assert(issues.length > 0, `mutation not rejected: ${name}`);
    }
    assert(validatePreviewPayload(null, { resistance_ohm: 1000, frequency_hz: 1000 }).length > 0, 'null payload');
    const noSuggestion = analyticPayloadForSelfTest(1000, 1000);
    noSuggestion.suggested_hz = 1000;
    assert(validatePreviewPayload(noSuggestion, { resistance_ohm: 1000, frequency_hz: 1000 }).length > 0, 'bad null suggestion');
    const previewWithReading = analyticPayloadForSelfTest(1000, 1000);
    previewWithReading.reading_vpp = 1.69;
    assert(validatePreviewPayload(previewWithReading, { resistance_ohm: 1000, frequency_hz: 1000 }).length > 0, 'preview echo');
    const echoCheck = analyticPayloadForSelfTest(1000, 1000, null);
    echoCheck.reading_vpp = 1.69;
    assert(validatePreviewPayload(echoCheck, { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null }).length > 0, 'echo non-null');
    void deepCopy;
  });
  check('secret redaction', () => {
    const fakeJwt = `eyJ${'a'.repeat(12)}.${'b'.repeat(12)}.${'c'.repeat(12)}`;
    const text = redactString(`Authorization: Bearer ${fakeJwt} Set-Cookie: sid=abc; Path=/ {"token":"xyz","password":"p"}`, ['s3cr3t']);
    assert(!text.includes(fakeJwt), 'jwt leaked');
    assert(!text.includes('sid=abc'), 'cookie leaked');
    assert(!text.includes('"xyz"'), 'token leaked');
    const obj = redactDeep({ token: 'abc', nested: { cookie: 'x', note: 's3cr3t value' } }, ['s3cr3t']);
    assert(obj.token === '[REDACTED]' && obj.nested.cookie === '[REDACTED]', 'deep redaction');
    assert(!JSON.stringify(obj).includes('s3cr3t'), 'secret text leaked');
  });
  const passed = results.filter((item) => item.status === 'pass').length;
  const failed = results.length - passed;
  return { passed, failed, results };
}

/* -------------------------------------------------------------------------- */
/* Process, filesystem and browser helpers                                    */
/* -------------------------------------------------------------------------- */

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function commandExists(command) {
  const result = spawnSync(command, ['--version'], { stdio: 'ignore', windowsHide: true });
  return !result.error;
}

function resolveTools() {
  const home = os.homedir();
  const pythonCandidates = [
    process.env.SCOPE_PYTHON,
    process.env.S1_PYTHON,
    process.env.PYTHON,
    process.platform === 'win32'
      ? path.join(home, 'AppData', 'Local', 'ScopeSense', 'venv', 'Scripts', 'python.exe')
      : '',
    'python3',
    'python',
  ].filter(Boolean);
  let python = pythonCandidates.find((candidate) => {
    if (candidate.includes(path.sep) || candidate.includes('/')) return fs.existsSync(candidate);
    return commandExists(candidate);
  });
  if (python && !(python.includes(path.sep) || python.includes('/'))) {
    const lookup = spawnSync(process.platform === 'win32' ? 'where' : 'which', [python], { encoding: 'utf8', windowsHide: true });
    if (lookup.status === 0) python = lookup.stdout.split(/\r?\n/).find(Boolean) || python;
  }
  const ngspiceCandidates = [
    process.env.NGSPICE,
    process.platform === 'win32'
      ? path.join(home, 'AppData', 'Local', 'ScopeSense', 'ngspice_fftw.exe')
      : '',
    'ngspice',
  ].filter(Boolean);
  let ngspice = ngspiceCandidates.find((candidate) => {
    if (candidate.includes(path.sep) || candidate.includes('/')) return fs.existsSync(candidate);
    const lookup = spawnSync(process.platform === 'win32' ? 'where' : 'which', [candidate], { encoding: 'utf8', windowsHide: true });
    return lookup.status === 0;
  });
  if (ngspice && !(ngspice.includes(path.sep) || ngspice.includes('/'))) {
    const lookup = spawnSync(process.platform === 'win32' ? 'where' : 'which', [ngspice], { encoding: 'utf8', windowsHide: true });
    if (lookup.status === 0) ngspice = lookup.stdout.split(/\r?\n/).find(Boolean) || ngspice;
  }
  const chromeCandidates = [
    process.env.CHROME_PATH,
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ].filter(Boolean);
  const chrome = chromeCandidates.find((candidate) => fs.existsSync(candidate)) || '';
  return { python: python || '', ngspice: ngspice || '', chrome };
}

function sanitizeChildEnv(tools, ctx, port) {
  const env = { ...process.env };
  for (const key of [
    'GEMINI_API_KEY', 'GOOGLE_API_KEY', 'AZURE_SPEECH_KEY', 'TELEGRAM_BOT_TOKEN',
    'SCOPESENSE_SINA_MODEL', 'DEMO_PASSWORD', 'ENABLE_GEMINI', 'ENABLE_AZURE',
    'ENABLE_TELEGRAM', 'POSTGRES_HOST', 'POSTGRES_PASSWORD', 'POSTGRES_USER',
    'POSTGRES_DB', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy',
  ]) {
    delete env[key];
  }
  env.SCOPE_HOME = ctx.scopeHome;
  env.DJANGO_SETTINGS_MODULE = 'scope.settings';
  env.SCOPE_LIVE_STATIC = '1';
  env.SCOPE_HOSTS = '127.0.0.1,localhost,testserver';
  env.DJANGO_SECRET_KEY = `s1-acceptance-${crypto.randomBytes(24).toString('hex')}`;
  env.NGSPICE = tools.ngspice;
  env.PYTHONUTF8 = '1';
  env.PYTHONDONTWRITEBYTECODE = '1';
  env.OMP_NUM_THREADS = '1';
  env.OPENBLAS_NUM_THREADS = '1';
  env.MKL_NUM_THREADS = '1';
  env.OPENCV_FOR_THREADS_NUM = '1';
  env.YOLO_OFFLINE = 'true';
  env.HF_HUB_OFFLINE = '1';
  env.TRANSFORMERS_OFFLINE = '1';
  env.PIP_NO_INDEX = '1';
  env.UV_OFFLINE = '1';
  env.YOLO_CONFIG_DIR = path.join(TMP_ROOT, 'yolo');
  env.S1_ACCEPTANCE_PORT = String(port);
  env.S1_ACCEPTANCE_MODE = ctx.mode;
  env.S1_ACCEPTANCE_RUN = ctx.runId;
  return env;
}

function checkPortFree(port) {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.once('error', () => resolve(false));
    server.once('listening', () => {
      server.close(() => resolve(true));
    });
    server.listen(port, '127.0.0.1');
  });
}

async function findFreePort(preferred) {
  if (Number.isInteger(preferred) && preferred > 1023 && preferred < 65535) {
    if (await checkPortFree(preferred)) return { port: preferred, preferredBusy: false };
    const probe = net.createServer();
    const nextPort = await new Promise((resolve, reject) => {
      probe.once('error', reject);
      probe.listen(0, '127.0.0.1', () => {
        const { port } = probe.address();
        probe.close(() => resolve(port));
      });
    });
    return { port: nextPort, preferredBusy: true, requested: preferred };
  }
  const probe = net.createServer();
  const freePort = await new Promise((resolve, reject) => {
    probe.once('error', reject);
    probe.listen(0, '127.0.0.1', () => {
      const { port } = probe.address();
      probe.close(() => resolve(port));
    });
  });
  return { port: freePort, preferredBusy: false };
}

function killPidTree(pid) {
  if (!pid) return;
  try {
    if (process.platform === 'win32') {
      spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], {
        stdio: 'ignore', windowsHide: true, timeout: 10000,
      });
    } else {
      try { process.kill(pid, 'SIGTERM'); } catch (_) { /* already gone */ }
    }
  } catch (_) { /* best effort for our own PID only */ }
}

function removeDirWithRetry(dir) {
  if (!dir || !fs.existsSync(dir)) return;
  for (let attempt = 0; attempt < 8; attempt += 1) {
    try {
      fs.rmSync(dir, { recursive: true, force: true });
      return;
    } catch (_) {
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 150);
    }
  }
}

function createContext(mode, options) {
  const now = new Date();
  const stamp = now.toISOString().replace(/[-:.]/g, '').slice(0, 15);
  const runId = `${mode}-${stamp}-${process.pid}-${crypto.randomBytes(3).toString('hex')}`;
  const runDir = path.join(RUNS_ROOT, runId);
  const shotsDir = path.join(SHOTS_ROOT, runId);
  const scopeHome = path.join(runDir, 'scope-home');
  const profileDir = path.join(runDir, 'chrome-profile');
  const downloadsDir = path.join(runDir, 'downloads');
  for (const dir of [runDir, shotsDir, scopeHome, profileDir, downloadsDir]) {
    fs.mkdirSync(dir, { recursive: true });
  }
  return {
    mode,
    options,
    runId,
    startedAt: now.toISOString(),
    startMs: Date.now(),
    runDir,
    shotsDir,
    scopeHome,
    profileDir,
    downloadsDir,
    summaryPath: path.join(runDir, 'summary.json'),
    latestPath: path.join(RUNS_ROOT, `latest-${mode}.json`),
    serverLogPath: path.join(runDir, 'server.log'),
    artifacts: [],
    secrets: [],
    network: [],
    previewLog: [],
    measureLog: [],
    pageErrors: [],
    consoleErrors: [],
    requestFailures: [],
    externalRequests: [],
    server: null,
    browser: null,
    browserProcess: null,
    context: null,
    pages: [],
    cleanupDone: false,
  };
}

function recordShot(ctx, page, name, options = {}) {
  const safeName = name.replace(/[^a-zA-Z0-9._-]/g, '_');
  const target = path.join(ctx.shotsDir, safeName.endsWith('.png') ? safeName : `${safeName}.png`);
  return page.screenshot({ path: target, fullPage: !!options.fullPage }).then(() => {
    ctx.artifacts.push({ type: 'screenshot', name: safeName, path: path.relative(ROOT, target).replace(/\\/g, '/') });
    return target;
  });
}

async function waitUntil(predicate, timeoutMs = 10000, label = 'condition', intervalMs = 50) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const value = await predicate();
      if (value) return value;
    } catch (error) {
      lastError = error;
    }
    await sleep(intervalMs);
  }
  throw new Error(`Timed out waiting for ${label}${lastError ? ` (${lastError.message})` : ''}`);
}

function runSync(command, args, options = {}) {
  const started = Date.now();
  const result = spawnSync(command, args, {
    cwd: ROOT,
    env: options.env || process.env,
    encoding: 'utf8',
    timeout: options.timeoutMs || 120000,
    windowsHide: true,
    maxBuffer: 8 * 1024 * 1024,
  });
  return {
    status: result.status,
    error: result.error ? String(result.error.message || result.error) : '',
    stdout: result.stdout || '',
    stderr: result.stderr || '',
    durationMs: Date.now() - started,
  };
}

async function runAsync(command, args, options = {}) {
  const started = Date.now();
  return new Promise((resolve) => {
    const child = spawn(command, args, {
      cwd: ROOT,
      env: options.env || process.env,
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: true,
    });
    let stdout = '';
    let stderr = '';
    const append = (current, chunk) => (current + chunk.toString('utf8')).slice(-200000);
    child.stdout.on('data', (chunk) => { stdout = append(stdout, chunk); });
    child.stderr.on('data', (chunk) => { stderr = append(stderr, chunk); });
    const timeout = setTimeout(() => {
      killPidTree(child.pid);
    }, options.timeoutMs || 180000);
    child.on('error', (error) => {
      clearTimeout(timeout);
      resolve({ status: -1, error: String(error.message || error), stdout, stderr, durationMs: Date.now() - started });
    });
    child.on('close', (code) => {
      clearTimeout(timeout);
      resolve({ status: code, error: '', stdout, stderr, durationMs: Date.now() - started });
    });
  });
}

function helperEnv(ctx, extra = {}) {
  return {
    ...(ctx.childEnv || process.env),
    SCOPE_HOME: ctx.scopeHome,
    DJANGO_SETTINGS_MODULE: 'scope.settings',
    PYTHONDONTWRITEBYTECODE: '1',
    PYTHONUTF8: '1',
    ...extra,
  };
}

function helperReference(ctx, tools, resistance, frequency, reading = null) {
  const args = [HELPER_PATH, 'rc-reference', '--r', String(resistance), '--f', String(frequency)];
  if (reading !== null && reading !== undefined) args.push('--reading', String(reading));
  const result = spawnSync(tools.python, args, {
    cwd: ROOT,
    env: helperEnv(ctx),
    encoding: 'utf8',
    timeout: 30000,
    windowsHide: true,
  });
  if (result.status !== 0) {
    throw new Error(`Python reference helper failed: ${redactString(result.stderr || result.stdout || result.error)}`);
  }
  return JSON.parse(result.stdout);
}

function helperValidatePreview(ctx, tools, payload, request) {
  const input = JSON.stringify({ payload, request });
  const result = spawnSync(tools.python, [HELPER_PATH, 'validate-preview'], {
    cwd: ROOT,
    env: helperEnv(ctx),
    input,
    encoding: 'utf8',
    timeout: 30000,
    windowsHide: true,
    maxBuffer: 8 * 1024 * 1024,
  });
  let parsed = null;
  try {
    parsed = JSON.parse(result.stdout || '{}');
  } catch (_) {
    parsed = { ok: false, issues: [`malformed helper output: ${result.stdout || result.stderr}`] };
  }
  return { status: result.status, ...parsed };
}

function helperDbSnapshot(ctx, tools, student, experimentId) {
  const result = spawnSync(
    tools.python,
    [HELPER_PATH, 'db-snapshot', '--student', student, '--experiment-id', String(experimentId)],
    {
      cwd: ROOT,
      env: helperEnv(ctx),
      encoding: 'utf8',
      timeout: 30000,
      windowsHide: true,
    },
  );
  if (result.status !== 0) {
    throw new Error(`DB snapshot helper failed: ${redactString(result.stderr || result.stdout || result.error)}`);
  }
  return JSON.parse(result.stdout);
}

async function prepareEnvironment(run, ctx, tools, port) {
  const env = sanitizeChildEnv(tools, ctx, port);
  ctx.childEnv = env;
  const migrate = runSync(tools.python, ['manage.py', 'migrate', '--noinput'], { env, timeoutMs: 120000 });
  run.recordPhase('django.migrate', migrate.durationMs);
  if (migrate.status !== 0) {
    throw new Error(`Django migrate failed: ${redactString(migrate.stderr || migrate.stdout).slice(0, 2000)}`);
  }
  const demo = runSync(tools.python, ['manage.py', 'demo'], { env, timeoutMs: 180000 });
  run.recordPhase('django.demo', demo.durationMs);
  if (demo.status !== 0) {
    throw new Error(`Django demo failed: ${redactString(demo.stderr || demo.stdout).slice(0, 2000)}`);
  }
  const simulated = (demo.stdout.match(/^Simulated /gm) || []).length;
  ctx.demoInfo = { simulatedLines: simulated, freshScopeHome: true };
  ctx.baseUrl = `http://127.0.0.1:${port}`;
  ctx.origin = ctx.baseUrl;
  const spawnStart = Date.now();
  const proc = spawn(tools.python, ['manage.py', 'runserver', `127.0.0.1:${port}`, '--noreload'], {
    cwd: ROOT,
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });
  let serverLog = '';
  const appendLog = (chunk) => {
    serverLog = (serverLog + chunk.toString('utf8')).slice(-300000);
  };
  proc.stdout.on('data', appendLog);
  proc.stderr.on('data', appendLog);
  const server = {
    proc,
    pid: proc.pid,
    log: () => serverLog,
    exited: false,
    exitCode: null,
  };
  proc.on('exit', (code) => {
    server.exited = true;
    server.exitCode = code;
  });
  ctx.server = server;
  let ready = false;
  let lastError = '';
  const deadline = Date.now() + 45000;
  while (Date.now() < deadline && !server.exited) {
    try {
      const response = await fetch(`${ctx.baseUrl}/`, { signal: AbortSignal.timeout(1500) });
      if (response.status === 200) {
        ready = true;
        break;
      }
      lastError = `status ${response.status}`;
    } catch (error) {
      lastError = error.message;
    }
    await sleep(150);
  }
  run.recordPhase('django.server_ready', Date.now() - spawnStart);
  if (!ready) {
    throw new Error(`Django server did not become ready on ${ctx.baseUrl}: ${lastError}; log tail: ${redactString(serverLog).slice(-1000)}`);
  }
  return server;
}

async function launchChrome(run, ctx, tools) {
  const env = { ...process.env };
  delete env.ELECTRON_RUN_AS_NODE;
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--no-proxy-server',
    '--remote-allow-origins=*',
    '--remote-debugging-port=0',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
    '--user-data-dir=' + ctx.profileDir,
    '--window-size=1366,768',
    '--force-device-scale-factor=1',
    'about:blank',
  ];
  const start = Date.now();
  const proc = spawn(tools.chrome, args, { stdio: 'ignore', windowsHide: true, env });
  ctx.browserProcess = proc;
  const portFile = path.join(ctx.profileDir, 'DevToolsActivePort');
  let ready = false;
  for (let i = 0; i < 200 && !ready; i += 1) {
    if (fs.existsSync(portFile)) {
      const content = fs.readFileSync(portFile, 'utf8').trim();
      if (content) ready = true;
      else await sleep(100);
    } else {
      if (proc.exitCode !== null) break;
      await sleep(100);
    }
  }
  if (!ready) {
    throw new Error('Local Chrome did not expose a DevTools port for its temporary profile');
  }
  const [debugPort] = fs.readFileSync(portFile, 'utf8').trim().split(/\r?\n/);
  const browser = await chromium.connectOverCDP(`http://127.0.0.1:${debugPort}`);
  const context = browser.contexts()[0] || await browser.newContext();
  ctx.browser = browser;
  ctx.context = context;
  run.recordPhase('chrome.connect', Date.now() - start);
  return { browser, context, proc, debugPort };
}

function attachPageMonitoring(ctx, page, pageId) {
  page.__s1Id = pageId;
  ctx.pages.push(page);
  page.on('pageerror', (error) => {
    ctx.pageErrors.push({ page: pageId, message: redactString(String(error && error.message ? error.message : error), ctx.secrets) });
  });
  page.on('console', (message) => {
    if (message.type() === 'error') {
      ctx.consoleErrors.push({ page: pageId, text: redactString(message.text(), ctx.secrets) });
    }
  });
  page.on('request', (request) => {
    request.__s1Started = Date.now();
    const url = request.url();
    if (/^https?:/i.test(url)) {
      const origin = ctx.origin || '';
      if (origin && !url.startsWith(origin)) {
        ctx.externalRequests.push({ page: pageId, method: request.method(), url: redactString(url, ctx.secrets) });
      }
    }
  });
  page.on('requestfailed', (request) => {
    const failure = request.failure();
    ctx.requestFailures.push({
      page: pageId,
      method: request.method(),
      url: redactString(request.url(), ctx.secrets),
      error: redactString(failure ? failure.errorText : 'unknown', ctx.secrets),
    });
  });
  page.on('response', (response) => {
    const request = response.request();
    const url = response.url();
    if (!/^https?:/i.test(url)) return;
    if (ctx.origin && !url.startsWith(ctx.origin)) return;
    const entry = {
      page: pageId,
      url,
      path: (() => { try { return new URL(url).pathname; } catch (_) { return url; } })(),
      method: request.method(),
      status: response.status(),
      contentType: response.headers()['content-type'] || '',
      startedAt: request.__s1Started || Date.now(),
      headersAt: Date.now(),
    };
    entry.latencyMs = entry.headersAt - entry.startedAt;
    ctx.network.push(entry);
    if (/\/api\/labs\/\d+\/rc-preview\/$/.test(entry.path)) {
      const preview = {
        ...entry,
        requestRaw: request.postData() || '',
        requestJson: null,
        bodyText: '',
        responseJson: null,
        done: false,
        error: null,
        finishedAt: null,
        totalMs: null,
        source: 'browser',
      };
      try {
        preview.requestJson = preview.requestRaw ? JSON.parse(preview.requestRaw) : null;
      } catch (_) {
        preview.requestJson = { __parseError: true, raw: preview.requestRaw };
      }
      ctx.previewLog.push(preview);
      preview.promise = response.text().then((text) => {
        preview.bodyText = text;
        try {
          preview.responseJson = JSON.parse(text);
        } catch (_) {
          preview.responseJson = null;
        }
        preview.finishedAt = Date.now();
        preview.totalMs = preview.finishedAt - preview.startedAt;
        preview.done = true;
      }).catch((error) => {
        preview.error = redactString(String(error.message || error), ctx.secrets);
        preview.done = true;
      });
    }
    if (/\/api\/labs\/\d+\/measure\/$/.test(entry.path)) {
      const measure = {
        ...entry,
        requestRaw: request.postData() || '',
        requestJson: null,
        bodyText: '',
        responseJson: null,
        done: false,
        error: null,
        finishedAt: null,
        totalMs: null,
      };
      try {
        measure.requestJson = measure.requestRaw ? JSON.parse(measure.requestRaw) : null;
      } catch (_) {
        measure.requestJson = { __parseError: true, raw: measure.requestRaw };
      }
      ctx.measureLog.push(measure);
      measure.promise = response.text().then((text) => {
        measure.bodyText = text;
        try {
          measure.responseJson = JSON.parse(text);
        } catch (_) {
          measure.responseJson = null;
        }
        measure.finishedAt = Date.now();
        measure.totalMs = measure.finishedAt - measure.startedAt;
        measure.done = true;
      }).catch((error) => {
        measure.error = redactString(String(error.message || error), ctx.secrets);
        measure.done = true;
      });
    }
  });
}

async function cleanupContext(ctx) {
  if (ctx.cleanupDone) return;
  ctx.cleanupDone = true;
  try {
    if (ctx.browser) {
      await Promise.race([ctx.browser.close().catch(() => {}), sleep(2500)]);
    }
  } catch (_) { /* best effort */ }
  if (ctx.browserProcess && ctx.browserProcess.pid) {
    killPidTree(ctx.browserProcess.pid);
  }
  if (ctx.server && ctx.server.proc && ctx.server.proc.pid) {
    killPidTree(ctx.server.proc.pid);
  }
  await sleep(250);
  try {
    if (ctx.server && ctx.server.log) {
      const text = redactString(ctx.server.log(), ctx.secrets);
      fs.writeFileSync(ctx.serverLogPath, text, 'utf8');
      ctx.artifacts.push({ type: 'log', name: 'server.log', path: path.relative(ROOT, ctx.serverLogPath).replace(/\\/g, '/') });
    }
  } catch (_) { /* best effort */ }
  if (!ctx.options.keepProfile) {
    removeDirWithRetry(ctx.profileDir);
  }
}

/* -------------------------------------------------------------------------- */
/* Run bookkeeping and DOM utilities                                          */
/* -------------------------------------------------------------------------- */

class Run {
  constructor(ctx) {
    this.ctx = ctx;
    this.checks = [];
    this.phaseTimings = [];
    this.notes = [];
    this.see = new Map();
  }

  recordPhase(name, durationMs, extra = {}) {
    this.phaseTimings.push({ name, durationMs: Math.round(durationMs * 100) / 100, ...extra });
  }

  note(text) {
    this.notes.push(redactString(text, this.ctx.secrets));
  }

  async check(id, fn) {
    if (this.see.has(id)) throw new Error(`duplicate check id ${id}`);
    const started = Date.now();
    try {
      const detail = await fn();
      const entry = { id, status: 'pass', durationMs: Date.now() - started };
      if (detail !== undefined) entry.detail = redactDeep(detail, this.ctx.secrets);
      this.checks.push(entry);
      this.see.set(id, entry);
      console.log(`ok   ${id}${detail && detail.summary ? ` — ${redactString(detail.summary, this.ctx.secrets)}` : ''}`);
      return entry;
    } catch (error) {
      const entry = {
        id,
        status: 'fail',
        durationMs: Date.now() - started,
        error: redactString(error && error.message ? error.message : String(error), this.ctx.secrets),
      };
      if (error && error.details !== undefined) entry.details = redactDeep(error.details, this.ctx.secrets);
      this.checks.push(entry);
      this.see.set(id, entry);
      console.log(`FAIL ${id} — ${entry.error}`);
      return entry;
    }
  }

  block(id, reason, details) {
    if (this.see.has(id)) return;
    const entry = {
      id,
      status: 'blocked',
      durationMs: 0,
      error: `blocked: ${redactString(reason, this.ctx.secrets)}`,
    };
    if (details !== undefined) entry.details = redactDeep(details, this.ctx.secrets);
    this.checks.push(entry);
    this.see.set(id, entry);
    console.log(`BLOCK ${id} — ${entry.error}`);
  }

  ensure(id, fn) {
    if (!this.see.has(id)) return this.check(id, fn);
    return this.see.get(id);
  }
}

function gateError(message, details) {
  const error = new Error(message);
  if (details !== undefined) error.details = details;
  return error;
}

function assert(condition, message, details) {
  if (!condition) throw gateError(message, details);
}

async function evaluate(page, fn, arg) {
  return page.evaluate(fn, arg);
}

async function waitForAppReady(page, ctx, timeoutMs = 12000) {
  await page.goto(`${ctx.baseUrl}/classic/`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForSelector('#signin', { state: 'visible', timeout: timeoutMs });
}

async function demoPasswordFromLogin(page) {
  const code = await page.locator('#signin code').first().textContent({ timeout: 5000 }).catch(() => '');
  let password = (code || '').trim();
  if (!password) {
    const text = await page.locator('#signin').innerText().catch(() => '');
    const match = text.match(/Use\s+([^\s]+)\s+with\s+(?:either|the)\s+role/i);
    if (match) password = match[1].trim();
  }
  if (!password) throw new Error('Local demo password note is missing from the login screen');
  return password;
}

async function signIn(page, ctx, username, password) {
  await page.waitForSelector('#signin', { state: 'visible', timeout: 10000 });
  const userInput = page.locator('#username');
  const passInput = page.locator('#password');
  await userInput.fill(username);
  await passInput.fill(password);
  const responsePromise = page.waitForResponse((response) => {
    try {
      return new URL(response.url()).pathname === '/api/login/' && response.request().method() === 'POST';
    } catch (_) {
      return false;
    }
  }, { timeout: 15000 });
  const submit = page.locator('#signin button[type="submit"], #signin button:not([type])').first();
  const [response] = await Promise.all([responsePromise, submit.click()]);
  if (response.status() !== 200) {
    throw new Error(`Login for ${username} returned HTTP ${response.status()}`);
  }
  await page.waitForFunction(() => {
    const header = document.getElementById('header');
    const main = document.getElementById('main');
    return header && header.textContent.trim().length > 0 && main && main.textContent.trim().length > 0 && !document.getElementById('signin');
  }, { timeout: 15000 });
  return response;
}

async function getAccountToken(page) {
  const raw = await page.evaluate(() => sessionStorage.getItem('account'));
  if (!raw) return '';
  try {
    const parsed = JSON.parse(raw);
    if (parsed && parsed.token) {
      return String(parsed.token);
    }
  } catch (_) { /* ignore */ }
  return '';
}

async function apiRequest(ctx, token, method, routePath, body) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const started = Date.now();
  const response = await fetch(`${ctx.baseUrl}${routePath}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(30000),
  });
  const text = await response.text();
  let json = null;
  try { json = JSON.parse(text); } catch (_) { /* non-JSON response */ }
  return {
    status: response.status,
    contentType: response.headers.get('content-type') || '',
    text,
    json,
    durationMs: Date.now() - started,
  };
}

async function waitForPreviewEntry(ctx, startIndex, matcher, timeoutMs = 8000) {
  return waitUntil(() => {
    const entries = ctx.previewLog.slice(startIndex);
    return entries.find((entry) => {
      if (!entry.requestJson || entry.requestJson.__parseError) return false;
      try {
        return matcher(entry.requestJson, entry);
      } catch (_) {
        return false;
      }
    });
  }, timeoutMs, 'rc-preview response', 30);
}

async function runPreviewAction(ctx, page, action, matcher, options = {}) {
  const start = ctx.previewLog.length;
  const started = Date.now();
  await action();
  const entry = await waitForPreviewEntry(ctx, start, matcher, options.timeoutMs || 8000);
  await entry.promise;
  if (entry.error) throw new Error(`Preview response failed: ${entry.error}`);
  const newEntries = ctx.previewLog.slice(start).filter((item) => item.done);
  return {
    entry,
    newEntries,
    durationMs: Date.now() - started,
    actionToResponseMs: entry.totalMs,
  };
}

async function waitForNoNewPreview(ctx, startIndex, waitMs = 250) {
  await sleep(waitMs);
  return ctx.previewLog.slice(startIndex);
}

async function visibleText(page, selector) {
  return page.evaluate((sel) => {
    const root = sel ? document.querySelector(sel) : document.body;
    if (!root) return '';
    const style = getComputedStyle(root);
    if (style.display === 'none' || style.visibility === 'hidden') return '';
    return (root.innerText || root.textContent || '').replace(/\s+/g, ' ').trim();
  }, selector);
}

async function isVisible(page, selector) {
  return page.evaluate((sel) => {
    const el = document.querySelector(sel);
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    if (rect.width <= 0 || rect.height <= 0) return false;
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    if (el.closest('[hidden]')) return false;
    return true;
  }, selector);
}

async function countVisible(page, selector) {
  return page.evaluate((sel) => {
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      if (rect.width <= 0 || rect.height <= 0) return false;
      if (style.display === 'none' || style.visibility === 'hidden') return false;
      if (el.closest('[hidden]')) return false;
      return true;
    };
    return [...document.querySelectorAll(sel)].filter(visible).length;
  }, selector);
}

async function boxes(page, selectors) {
  return page.evaluate((list) => {
    const out = {};
    for (const selector of list) {
      const el = document.querySelector(selector);
      if (!el) { out[selector] = null; continue; }
      const rect = el.getBoundingClientRect();
      out[selector] = {
        x: Math.round(rect.x * 100) / 100,
        y: Math.round(rect.y * 100) / 100,
        width: Math.round(rect.width * 100) / 100,
        height: Math.round(rect.height * 100) / 100,
        top: Math.round(rect.top * 100) / 100,
        left: Math.round(rect.left * 100) / 100,
        bottom: Math.round(rect.bottom * 100) / 100,
        right: Math.round(rect.right * 100) / 100,
      };
    }
    return out;
  }, selectors);
}

function boxShift(before, after) {
  if (!before || !after) return null;
  return {
    dx: Math.abs(before.x - after.x),
    dy: Math.abs(before.y - after.y),
    dw: Math.abs(before.width - after.width),
    dh: Math.abs(before.height - after.height),
    max: Math.max(
      Math.abs(before.x - after.x), Math.abs(before.y - after.y),
      Math.abs(before.width - after.width), Math.abs(before.height - after.height),
    ),
  };
}

async function overflowReport(page) {
  return page.evaluate(() => {
    const doc = document.documentElement;
    const viewportWidth = window.innerWidth;
    const offenders = [];
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      if (rect.width <= 0 || rect.height <= 0) return false;
      if (style.display === 'none' || style.visibility === 'hidden') return false;
      if (el.closest('[hidden]')) return false;
      return true;
    };
    for (const el of document.querySelectorAll('body *')) {
      if (!(el instanceof HTMLElement || el instanceof SVGElement)) continue;
      if (!visible(el)) continue;
      if (el.closest('svg') && el.tagName.toLowerCase() !== 'svg') continue;
      const rect = el.getBoundingClientRect();
      if (rect.right > viewportWidth + 1.5 || rect.left < -1.5) {
        offenders.push({
          tag: el.tagName.toLowerCase(),
          id: el.id || '',
          className: typeof el.className === 'string' ? el.className.slice(0, 80) : '',
          left: Math.round(rect.left * 10) / 10,
          right: Math.round(rect.right * 10) / 10,
          width: Math.round(rect.width * 10) / 10,
        });
        if (offenders.length >= 12) break;
      }
    }
    return {
      viewportWidth,
      docScrollWidth: doc.scrollWidth,
      bodyScrollWidth: document.body.scrollWidth,
      horizontalOverflow: doc.scrollWidth > viewportWidth + 1,
      offenders,
    };
  });
}

/* -------------------------------------------------------------------------- */
/* Baseline verification (legacy branch ca362b8)                              */
/* -------------------------------------------------------------------------- */

const BASELINE_CHECKS = [
  'setup.self_tests',
  'setup.django_migrate_demo',
  'setup.django_server',
  'setup.local_chrome',
  'baseline.student_signin',
  'baseline.legacy_clutter',
  'baseline.rc_opens',
  'baseline.reference_math',
  'baseline.measurement_history',
  'baseline.report_pdf',
  'baseline.instructor_signin',
  'baseline.legacy_limits_recorded',
  'baseline.no_browser_errors',
];

async function runBaseline(run, ctx, tools, page) {
  const evidence = {};
  ctx.openEvidence = evidence;
  await run.check('baseline.student_signin', async () => {
    await waitForAppReady(page, ctx);
    await page.setViewportSize({ width: 1366, height: 768 });
    const password = await demoPasswordFromLogin(page);
    ctx.secrets.push(password);
    evidence.demoPasswordSource = '#signin code (local demo note; value redacted)';
    evidence.loginNoteVisible = await page.locator('#signin .note').isVisible();
    await signIn(page, ctx, 'student', password);
    await page.waitForSelector('.experiment', { state: 'visible', timeout: 15000 });
    const header = await visibleText(page, '#header');
    const cards = await countVisible(page, '.experiment');
    assert(/student/i.test(header), `Student header not shown after login: ${header.slice(0, 120)}`);
    assert(cards > 0, 'No legacy experiment cards rendered after student sign-in');
    await recordShot(ctx, page, 'baseline-home-1366.png');
    return { summary: `student signed in; ${cards} legacy cards`, header: header.replace(/Sign out/gi, '').trim() };
  });

  await run.check('baseline.legacy_clutter', async () => {
    const count = await countVisible(page, '.experiment');
    assert(count === 16, `Expected 16 seeded legacy cards on ca362b8, got ${count}`);
    const showing = await page.locator('#showing').textContent().catch(() => '');
    const info = await page.evaluate(() => ({
      experiments: document.querySelectorAll('.experiment').length,
      visibleExperiments: [...document.querySelectorAll('.experiment')].filter((el) => {
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0 && getComputedStyle(el).display !== 'none';
      }).length,
      s1Hooks: document.querySelectorAll('[data-s1]').length,
      featuredControls: document.querySelectorAll('[data-open-lab]').length,
      scopeRc: typeof window.ScopeRC,
      scopeInstruments: typeof window.ScopeInstruments,
      tabsOnHome: document.querySelectorAll('.tabs').length,
    }));
    assert(info.s1Hooks === 0 && info.featuredControls === 0, 'Baseline unexpectedly contains new showcase hooks');
    evidence.legacyClutter = { cardCount: count, showingText: (showing || '').trim(), ...info };
    return { summary: `${count} flat legacy cards (${(showing || '').trim()})`, ...info };
  });

  await run.check('baseline.rc_opens', async () => {
    const card = page.locator('.experiment').filter({ has: page.locator('h2', { hasText: /^RC low-pass filter$/ }) }).first();
    assert(await card.count() === 1, 'Legacy RC low-pass card not found by its legacy title');
    const detailPromise = page.waitForResponse((response) => {
      try {
        const pathname = new URL(response.url()).pathname;
        return response.request().method() === 'GET' && /^\/api\/labs\/\d+\/$/.test(pathname) && response.status() === 200;
      } catch (_) { return false; }
    }, { timeout: 15000 });
    await card.locator('button').click();
    const detailResponse = await detailPromise;
    const detail = await detailResponse.json();
    const rcId = Number(new URL(detailResponse.url()).pathname.split('/')[3]);
    await page.waitForSelector('.tabs button', { state: 'visible', timeout: 15000 });
    await page.waitForSelector('#v0', { state: 'visible', timeout: 15000 });
    const tabs = await page.locator('.tabs button').allTextContents();
    const heading = (await page.locator('#main h1').first().textContent() || '').trim();
    assert(tabs.length === 6, `Expected 6 student legacy tabs, got ${tabs.length}`);
    assert(/RC low-pass filter/i.test(heading), `Unexpected legacy bench heading: ${heading}`);
    assert(tabs.some((name) => /Measurements/i.test(name)), 'Measurements tab missing');
    assert(detail.id === rcId && /RC low-pass filter/i.test(detail.title), 'Loaded detail is not the RC lab');
    await recordShot(ctx, page, 'baseline-rc-1366.png');
    evidence.rc = { id: rcId, title: detail.title, tabs, heading };
    ctx.rcId = rcId;
    ctx.rcDetail = detail;
    return { summary: `legacy RC bench opened (lab ${rcId}, ${tabs.length} tabs)`, tabs, heading };
  });

  await run.check('baseline.reference_math', async () => {
    const detail = ctx.rcDetail;
    const sim = detail.simulation || {};
    const jsRef = rcReference(1000, 1000);
    const pyRef = helperReference(ctx, tools, 1000, 1000);
    const comparisons = {};
    const pairs = [
      ['output_vpp', sim.vpp, jsRef.output_vpp, pyRef.output_vpp, 0.01],
      ['rms_v', sim.rms, jsRef.rms_v, pyRef.rms_v, 0.005],
      ['gain_db', sim.gain, jsRef.gain_db, pyRef.gain_db, 0.05],
      ['phase_deg', sim.phase, jsRef.phase_deg, pyRef.phase_deg, 0.25],
      ['frequency_hz', sim.frequency, jsRef.frequency_hz, pyRef.frequency_hz, 0.01],
    ];
    for (const [name, actual, jsValue, pyValue, tol] of pairs) {
      assert(isFiniteNumber(actual), `Simulation ${name} is missing or not numeric`);
      assert(Math.abs(actual - jsValue) <= tol, `${name} differs from independent JS math: ${actual} vs ${jsValue}`);
      assert(Math.abs(actual - pyValue) <= tol, `${name} differs from independent Python math: ${actual} vs ${pyValue}`);
      comparisons[name] = {
        simulation: Number(actual.toPrecision(8)),
        independentJs: Number(jsValue.toPrecision(8)),
        independentPython: Number(pyValue.toPrecision(8)),
        tolerance: tol,
      };
    }
    // Compare what the legacy Measurements table actually displays against the reference.
    const rows = await page.evaluate(() => [...document.querySelectorAll('#content table tr')].map((row) => ({
      label: (row.querySelector('td b')?.textContent || row.querySelector('td')?.textContent || '').trim(),
      cells: [...row.querySelectorAll('td')].map((cell) => cell.textContent.trim()),
    })));
    const expectedByLabel = {};
    for (const row of rows) {
      if (row.cells.length >= 3) expectedByLabel[row.label] = row.cells[1];
    }
    const domChecks = [
      ['Output swing', jsRef.output_vpp, 0.01],
      ['Output RMS', jsRef.rms_v, 0.005],
      ['Small-signal gain', jsRef.gain_db, 0.05],
      ['Phase shift', jsRef.phase_deg, 0.25],
      ['Drive frequency', jsRef.frequency_hz, 0.01],
    ];
    const domValues = {};
    for (const [label, expected, tol] of domChecks) {
      const raw = expectedByLabel[label];
      assert(raw, `Legacy measurements table missing row ${label}`);
      const match = raw.replace(/,/g, '').match(/-?\d+(?:\.\d+)?(?:e[+-]?\d+)?/i);
      assert(match, `Could not parse expected cell for ${label}: ${raw}`);
      const parsed = Number(match[0]);
      assert(Math.abs(parsed - expected) <= tol, `Displayed ${label} ${parsed} differs from reference ${expected}`);
      domValues[label] = { displayed: raw, parsed, reference: Number(expected.toPrecision(8)), tolerance: tol };
    }
    evidence.referenceMath = { comparisons, domValues, detailSimulation: { vpp: sim.vpp, rms: sim.rms, gain: sim.gain, phase: sim.phase, frequency: sim.frequency } };
    return { summary: '1 kHz RC reference matches JS + Python analytic math and legacy table', comparisons, domValues };
  });

  await run.check('baseline.measurement_history', async () => {
    const measurePromise = page.waitForResponse((response) => {
      try {
        return /^\/api\/labs\/\d+\/measure\/$/.test(new URL(response.url()).pathname)
          && response.request().method() === 'POST';
      } catch (_) { return false; }
    }, { timeout: 15000 });
    await page.locator('#v0').click();
    await page.locator('#v0').fill('1690 mV');
    await page.locator('#v0').press('Enter');
    const measureResponse = await measurePromise;
    const result = await measureResponse.json();
    assert(measureResponse.status() === 200, `Legacy measure returned HTTP ${measureResponse.status()}`);
    assert(result.status === 'inside', `Expected inside status for 1690 mV, got ${result.status}`);
    assert(Math.abs(result.value - 1.69) < 1e-6, `Legacy measure value unexpected: ${result.value}`);
    await page.waitForSelector('#badge0 .inside', { timeout: 5000 });
    const badge = (await page.locator('#badge0').textContent() || '').trim();
    const advice = (await page.locator('#advice').textContent() || '').trim();
    assert(/inside/i.test(badge), `Legacy badge did not show inside: ${badge}`);
    assert(advice.length > 10, 'Legacy advice line empty after measurement');
    await page.locator('details summary', { hasText: /Recent attempts/i }).click();
    const historyText = (await page.locator('#hist').textContent() || '').trim();
    assert(/1\.69/.test(historyText) && /Output swing/i.test(historyText), `Legacy history did not record attempt: ${historyText}`);
    await recordShot(ctx, page, 'baseline-measured-1366.png');
    evidence.measurement = {
      requestValue: '1690 mV', convertedValue: result.value, status: result.status,
      errorPercent: result.error, expected: result.expected, badge, adviceLength: advice.length,
      historyText,
    };
    return { summary: `legacy measurement recorded (${result.status}, history updated)`, status: result.status, convertedValue: result.value };
  });

  await run.check('baseline.report_pdf', async () => {
    try {
      const cdp = await ctx.context.newCDPSession(page);
      await cdp.send('Browser.setDownloadBehavior', { behavior: 'allow', downloadPath: ctx.downloadsDir }).catch(() => {});
    } catch (_) { /* downloads also work with default behavior */ }
    const tab = page.locator('.tabs button').filter({ hasText: /^Report$/ }).first();
    await tab.click();
    await page.waitForSelector('#notes', { state: 'visible', timeout: 10000 });
    const reportPromise = page.waitForResponse((response) => {
      try {
        return /^\/api\/labs\/\d+\/report\/$/.test(new URL(response.url()).pathname)
          && response.request().method() === 'POST';
      } catch (_) { return false; }
    }, { timeout: 20000 });
    await page.getByRole('button', { name: /Save & download PDF/i }).click();
    const reportResponse = await reportPromise;
    const bytes = await reportResponse.body();
    assert(reportResponse.status() === 200, `Legacy report returned HTTP ${reportResponse.status()}`);
    assert(bytes.length > 1000 && bytes.subarray(0, 5).toString('latin1') === '%PDF-', 'Legacy report response is not a PDF');
    await sleep(300);
    await recordShot(ctx, page, 'baseline-report-1366.png');
    const downloaded = fs.readdirSync(ctx.downloadsDir).filter((name) => name.endsWith('.pdf'));
    evidence.report = { status: reportResponse.status(), contentType: reportResponse.headers()['content-type'] || '', bytes: bytes.length, startsWithPdf: true, downloadedFiles: downloaded.length };
    return { summary: `legacy report PDF returned (${bytes.length} bytes)`, bytes: bytes.length, downloadedFiles: downloaded.length };
  });

  await run.check('baseline.instructor_signin', async () => {
    await page.getByRole('button', { name: /^Sign out$/i }).click();
    await page.waitForSelector('#signin', { state: 'visible', timeout: 10000 });
    await signIn(page, ctx, 'instructor', ctx.secrets[0]);
    await page.waitForSelector('.experiment', { state: 'visible', timeout: 15000 });
    const header = await visibleText(page, '#header');
    assert(/instructor/i.test(header), `Instructor header missing: ${header.slice(0, 120)}`);
    const newButton = page.getByRole('button', { name: /New experiment/i });
    assert(await newButton.count() > 0 && await newButton.first().isVisible(), 'Instructor New experiment action missing');
    const firstCardButtons = await page.locator('.experiment button').allTextContents();
    assert(firstCardButtons.some((text) => /View results|Manage lab/i.test(text)), 'Instructor cards do not expose staff actions');
    const card = page.locator('.experiment').filter({ has: page.locator('h2', { hasText: /^RC low-pass filter$/ }) }).first();
    await card.locator('button').click();
    await page.waitForSelector('.tabs button', { state: 'visible', timeout: 15000 });
    await page.waitForFunction(() => [...document.querySelectorAll('.tabs button')].some((b) => /Class results/i.test(b.textContent)), null, { timeout: 10000 });
    const tabs = await page.locator('.tabs button').allTextContents();
    assert(tabs.some((name) => /Class results/i.test(name)) && tabs.some((name) => /Review & edit/i.test(name)), 'Instructor bench tabs missing');
    await page.waitForSelector('#content', { state: 'visible', timeout: 10000 });
    const content = (await page.locator('#content').textContent() || '').trim();
    assert(content.length > 30, 'Instructor class results content is empty');
    await recordShot(ctx, page, 'baseline-instructor-1366.png');
    evidence.instructor = { header: header.replace(/Sign out/gi, '').trim(), tabs, contentLength: content.length };
    return { summary: `instructor signed in with staff bench (${tabs.length} tabs)`, tabs };
  });

  await run.check('baseline.legacy_limits_recorded', async () => {
    // Record capabilities that the legacy screen cannot provide on this branch.
    // The preview endpoint probe uses a fresh student login against the same isolated DB.
    const login = await apiRequest(ctx, '', 'POST', '/api/login/', { username: 'student', password: ctx.secrets[0] });
    assert(login.status === 200 && login.json && login.json.token, 'Could not obtain isolated demo student token for capability probe');
    ctx.secrets.push(String(login.json.token));
    const preview = await apiRequest(ctx, login.json.token, 'POST', `/api/labs/${ctx.rcId}/rc-preview/`, { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null });
    const legacyLimits = {
      flatLegacyLibraryCards: 16,
      featuredEntries: 0,
      showcaseHooks: 0,
      previewEndpointAvailable: preview.status === 200,
      previewEndpointProbe: { status: preview.status, detail: preview.json && preview.json.detail ? redactString(preview.json.detail, ctx.secrets) : '', hasWaveformArrays: Boolean(preview.json && Array.isArray(preview.json.wave)) },
      hasRcWorkspaceShell: false,
      hasNodeProbeSwitching: false,
      hasAutoPreviewVerdicts: false,
      hasNominalTemporaryState: false,
      hasDesignV2MotionContract: false,
      manualMeasurementTableRows: 5,
      legacyCheckWritesImmediately: true,
      notes: [
        'Legacy home is a flat grid of 16 experiment cards with no featured hierarchy.',
        'Legacy RC opens a six-tab bench with a manual measurement log, not the new workspace shell.',
        'Legacy Check immediately saves each attempt to /measure/; there is no nominal/temporary split.',
        'Legacy scope is a static canvas; no probe switching or data-verdict result contract exists.',
        'Legacy login/header uses the retired teal brand and has no S1 accessibility/motion hooks.',
      ],
    };
    evidence.legacyLimits = legacyLimits;
    await page.getByRole('button', { name: /^Sign out$/i }).click();
    await page.waitForSelector('#signin', { state: 'visible', timeout: 10000 });
    await page.setViewportSize({ width: 390, height: 844 });
    await signIn(page, ctx, 'student', ctx.secrets[0]);
    await page.waitForSelector('.experiment', { state: 'visible', timeout: 15000 });
    await recordShot(ctx, page, 'baseline-home-390.png');
    assert(preview.status !== 200, 'Legacy preview endpoint unexpectedly available on baseline branch');
    return { summary: `legacy limits recorded; preview probe HTTP ${preview.status}`, legacyLimits };
  });

  await run.check('baseline.no_browser_errors', async () => {
    const failures = ctx.requestFailures.filter((item) => !/ERR_ABORTED/.test(item.error));
    assert(ctx.pageErrors.length === 0, `Browser page errors: ${JSON.stringify(ctx.pageErrors)}`);
    assert(ctx.consoleErrors.length === 0, `Browser console errors: ${JSON.stringify(ctx.consoleErrors)}`);
    assert(failures.length === 0, `Failed browser requests: ${JSON.stringify(failures)}`);
    assert(ctx.externalRequests.length === 0, `Non-loopback browser requests attempted: ${JSON.stringify(ctx.externalRequests)}`);
    return { summary: 'no page errors, console errors, failed requests or external requests', abortedRequests: ctx.requestFailures.length };
  });

  void run;
}

/* -------------------------------------------------------------------------- */
/* Integrated gate helpers                                                    */
/* -------------------------------------------------------------------------- */

const INTEGRATED_CHECKS = [
  'setup.self_tests',
  'setup.django_migrate_demo',
  'setup.django_server',
  'setup.local_chrome',
  'integrated.assets_loaded',
  'integrated.student_signin',
  'integrated.catalog_showcase_metadata',
  'integrated.home_root',
  'integrated.home_featured_exactly_three',
  'integrated.home_rc_preview',
  'integrated.home_other_labs',
  'integrated.school_activities_cycle',
  'integrated.rc_shell_controls',
  'integrated.initial_preview_http',
  'integrated.initial_neutral_state',
  'integrated.design_palette',
  'integrated.scope_instrument',
  'integrated.node_switching',
  'integrated.preview_sequence_100hz',
  'integrated.preview_sequence_possible_input',
  'integrated.preview_sequence_consistent',
  'integrated.preview_sequence_mismatch',
  'integrated.alternative_4700_100',
  'integrated.off_grid_setting',
  'integrated.reset_nominal',
  'integrated.no_writes_temporary_checks',
  'integrated.http_contract_audit',
  'integrated.layout_stability',
  'integrated.motion_entry_and_return',
  'integrated.motion_feedback_guidance',
  'integrated.motion_probe_emphasis',
  'integrated.motion_no_replay_on_tick',
  'integrated.scope_replay_pause',
  'integrated.keyboard_focus_visible',
  'integrated.aria_names_and_live_result',
  'integrated.verdict_contracts',
  'integrated.contrast_typography',
  'integrated.focus_return_scroll',
  'integrated.rapid_late_ui',
  'integrated.explicit_nominal_save',
  'integrated.classic_history_access',
  'integrated.reduced_motion',
  'integrated.hidden_document_motion_skip',
  'integrated.responsive_layout',
  'integrated.mobile_hit_targets',
  'integrated.touch_interaction',
  'integrated.instructor_role_access',
  'integrated.exam_rejection_no_leak',
  'integrated.final_network_audit',
];
const INTEGRATED_NON_UI_CHECKS = [
  'integrated.instructor_role_access',
  'integrated.exam_rejection_no_leak',
  'integrated.final_network_audit',
];
const INTEGRATED_SHELL_DEPENDENT = INTEGRATED_CHECKS.slice(
  INTEGRATED_CHECKS.indexOf('integrated.initial_preview_http'),
  INTEGRATED_CHECKS.indexOf('integrated.instructor_role_access'),
);
const INTEGRATED_HOME_DEPENDENT = INTEGRATED_CHECKS.slice(
  INTEGRATED_CHECKS.indexOf('integrated.home_featured_exactly_three'),
  INTEGRATED_CHECKS.indexOf('integrated.instructor_role_access'),
);

function probeClickTarget(page, name) {
  const probe = page.locator(`[data-probe="${name}"]`).first();
  const child = probe.locator('circle, rect, ellipse, path').first();
  return child;
}

async function clickProbe(page, name) {
  const probe = page.locator(`[data-probe="${name}"]`).first();
  const child = probe.locator('circle, rect, ellipse').first();
  if (await child.count() && await child.isVisible().catch(() => false)) {
    await child.click();
  } else {
    await probe.click();
  }
}

async function waitForUiVerdict(page, expected, timeout = 5000) {
  await page.waitForFunction((value) => {
    const result = document.querySelector('[data-s1="result"]');
    return Boolean(result) && result.getAttribute('data-verdict') === value;
  }, expected, { timeout });
  return expected;
}

async function observeVerdict(page, ctx, entry, label) {
  const expected = entry.responseJson ? entry.responseJson.verdict : null;
  assert(expected, `No verdict in HTTP response for ${label}`);
  let actual = null;
  try {
    actual = await waitForUiVerdict(page, expected, 5000);
  } catch (error) {
    actual = await page.evaluate(() => {
      const el = document.querySelector('[data-s1="result"]');
      return el ? el.getAttribute('data-verdict') : null;
    });
    const observation = { label, expected, actual, matched: false };
    ctx.verdictObservations.push(observation);
    throw gateError(`[data-verdict] mismatch for ${label}: expected ${expected}, got ${actual}`, observation);
  }
  const observation = { label, expected, actual, matched: actual === expected };
  ctx.verdictObservations.push(observation);
  ctx.verdictSeen.add(actual);
  return actual;
}

function normalizePreviewRequest(body) {
  if (!body || typeof body !== 'object') return null;
  return {
    resistance_ohm: body.resistance_ohm,
    frequency_hz: body.frequency_hz,
    reading_vpp: body.reading_vpp === undefined ? null : body.reading_vpp,
  };
}

function parsePreviewBody(entry) {
  const raw = entry && entry.requestRaw ? entry.requestRaw : '';
  if (!raw) return null;
  try { return JSON.parse(raw); } catch (_) { return null; }
}

async function validatePreviewEntry(ctx, tools, entry, label, expected = {}) {
  assert(entry, `No preview response captured for ${label}`);
  await entry.promise;
  assert(!entry.error, `Preview response error for ${label}: ${entry.error}`);
  assert(entry.status === 200, `Preview HTTP ${entry.status} for ${label}`, { status: entry.status });
  assert(entry.method === 'POST', `Preview method ${entry.method} for ${label}`);
  let pathname = '';
  try { pathname = new URL(entry.url).pathname; } catch (_) { /* ignore */ }
  assert(pathname === `/api/labs/${ctx.rcId}/rc-preview/`, `Preview URL ${pathname} does not target the RC preview endpoint`);
  assert(entry.url.startsWith(ctx.baseUrl), `Preview URL is not the real local Django origin: ${entry.url}`);
  assert(/application\/json/i.test(entry.contentType), `Preview response content-type is not JSON: ${entry.contentType}`);
  const body = parsePreviewBody(entry);
  assert(body !== null, `Preview request body is not valid JSON for ${label}`);
  const bodyIssues = validatePreviewBody(body);
  assert(bodyIssues.length === 0, `Preview request body violates contract for ${label}`, { issues: bodyIssues, body });
  const request = normalizePreviewRequest(body);
  if ('resistance_ohm' in expected) {
    assert(isClose(request.resistance_ohm, expected.resistance_ohm, 0, 1e-6), `Preview request resistance ${request.resistance_ohm} != ${expected.resistance_ohm} for ${label}`);
  }
  if ('frequency_hz' in expected) {
    assert(isClose(request.frequency_hz, expected.frequency_hz, 0, 1e-6), `Preview request frequency ${request.frequency_hz} != ${expected.frequency_hz} for ${label}`);
  }
  if ('reading_vpp' in expected) {
    if (expected.reading_vpp === null) {
      assert(request.reading_vpp === null, `Preview request should omit/null reading for ${label}, got ${request.reading_vpp}`);
    } else {
      assert(isFiniteNumber(request.reading_vpp) && Math.abs(request.reading_vpp - expected.reading_vpp) <= 0.02, `Preview request reading ${request.reading_vpp} != ${expected.reading_vpp} for ${label}`);
    }
  }
  assert(entry.responseJson && typeof entry.responseJson === 'object', `Preview response is not a JSON object for ${label}`);
  const issues = validatePreviewPayload(entry.responseJson, request);
  assert(issues.length === 0, `Preview payload failed JS independent validation for ${label}`, { issues, request });
  const python = helperValidatePreview(ctx, tools, entry.responseJson, request);
  assert(python.ok === true && python.status === 0, `Preview payload failed Python independent validation for ${label}`, { issues: python.issues, request });
  ctx.validatedPreviews.push({ label, request, status: entry.status, latencyMs: entry.totalMs, verdict: entry.responseJson.verdict, output_vpp: entry.responseJson.output_vpp });
  return { request, response: entry.responseJson, python };
}

async function ensureHome(page, ctx, timeout = 12000) {
  if (await isVisible(page, '[data-s1="home"]')) return;
  if (await isVisible(page, '[data-s1="workspace"]')) {
    const link = page.locator('[data-s1="home-link"]').first();
    if (await link.count() && await link.isVisible().catch(() => false)) {
      await link.click();
      await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout });
      return;
    }
  }
  const back = page.locator('#main button').filter({ hasText: /All experiments|My labs|Back to/i }).first();
  if (await back.count() && await back.isVisible().catch(() => false)) {
    await back.click();
    await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout });
    return;
  }
  await page.goto(`${ctx.baseUrl}/classic/`, { waitUntil: 'domcontentloaded' });
  if (await page.locator('#signin').isVisible().catch(() => false)) {
    await signIn(page, ctx, 'student', ctx.secrets[0]);
  }
  await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout });
}

async function openWorkspace(page, ctx) {
  await ensureHome(page, ctx);
  const start = ctx.previewLog.length;
  const opener = page.locator('[data-open-lab="rc-lowpass"]').first();
  assert(await opener.count() && await opener.isVisible().catch(() => false), 'RC low-pass opener [data-open-lab="rc-lowpass"] is not visible on home');
  await opener.click();
  await page.waitForSelector('[data-s1="workspace"]', { state: 'visible', timeout: 12000 });
  let entry = null;
  try {
    entry = await waitForPreviewEntry(ctx, start, (body) => body.resistance_ohm === 1000 && body.frequency_hz === 1000 && (body.reading_vpp ?? null) === null, 5000);
    await entry.promise;
  } catch (_) { /* caller checks / reports missing preview */ }
  await sleep(120);
  return { start, entry };
}

async function ensureWorkspace(page, ctx) {
  if (await isVisible(page, '[data-s1="workspace"]')) return { already: true };
  return openWorkspace(page, ctx);
}

async function setNumericField(page, ctx, selector, value, expected, mode = 'enter') {
  const locator = page.locator(selector).first();
  assert(await locator.count() && await locator.isVisible().catch(() => false), `Control ${selector} is not visible`);
  const start = ctx.previewLog.length;
  await locator.click();
  if (mode === 'enter') {
    await locator.fill(String(value));
    await locator.press('Enter');
  } else {
    await page.keyboard.press('Control+A');
    await page.keyboard.press('Backspace');
    await page.keyboard.type(String(value));
    await locator.press('Tab');
  }
  const entry = await waitForPreviewEntry(ctx, start, (body) => {
    if (Math.abs(body.resistance_ohm - expected.resistance_ohm) > 1e-6) return false;
    if (Math.abs(body.frequency_hz - expected.frequency_hz) > 1e-6) return false;
    if ('reading_vpp' in expected && expected.reading_vpp !== null) {
      return isFiniteNumber(body.reading_vpp) && Math.abs(body.reading_vpp - expected.reading_vpp) <= 0.02;
    }
    return (body.reading_vpp ?? null) === null;
  }, 8000);
  await entry.promise;
  await sleep(80);
  const extra = ctx.previewLog.slice(start).filter((item) => item !== entry && item.done);
  return { entry, start, newCount: ctx.previewLog.length - start, extra };
}

async function checkReading(page, ctx, value, settings, mode = 'enter') {
  const reading = page.locator('[data-s1="reading"]').first();
  assert(await reading.count() && await reading.isVisible().catch(() => false), 'Reading input [data-s1="reading"] is not visible');
  const start = ctx.previewLog.length;
  await reading.click();
  await reading.fill(String(value));
  if (mode === 'enter') {
    await reading.press('Enter');
  } else {
    const checkBtn = page.locator('[data-s1="check"]').first();
    assert(await checkBtn.count() && await checkBtn.isVisible().catch(() => false), 'Check control [data-s1="check"] is not visible');
    await checkBtn.click();
  }
  const entry = await waitForPreviewEntry(ctx, start, (body) => {
    if (Math.abs(body.resistance_ohm - settings.resistance_ohm) > 1e-6) return false;
    if (Math.abs(body.frequency_hz - settings.frequency_hz) > 1e-6) return false;
    return isFiniteNumber(body.reading_vpp) && Math.abs(body.reading_vpp - value) <= 0.02;
  }, 8000);
  await entry.promise;
  await sleep(100);
  return { entry, start, mode };
}

async function getResultInfo(page) {
  return page.evaluate(() => {
    const root = document.querySelector('[data-s1="result"]');
    if (!root) return null;
    const rgb = (text) => {
      const match = String(text || '').match(/rgba?\(([^)]+)\)/i);
      if (!match) return null;
      const parts = match[1].split(/[,\s/]+/).filter(Boolean).map(Number);
      if (parts.length < 3) return null;
      return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
    };
    const hsl = ({ r, g, b }) => {
      const rn = r / 255; const gn = g / 255; const bn = b / 255;
      const max = Math.max(rn, gn, bn); const min = Math.min(rn, gn, bn);
      const l = (max + min) / 2;
      if (max === min) return { h: 0, s: 0, l };
      const d = max - min;
      const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
      let h;
      if (max === rn) h = ((gn - bn) / d + (gn < bn ? 6 : 0)) / 6;
      else if (max === gn) h = ((bn - rn) / d + 2) / 6;
      else h = ((rn - gn) / d + 4) / 6;
      return { h: h * 360, s, l };
    };
    const hex = ({ r, g, b }) => `#${[r, g, b].map((x) => Math.round(x).toString(16).padStart(2, '0')).join('')}`;
    const colors = [];
    const props = ['color', 'backgroundColor', 'borderTopColor', 'borderRightColor', 'borderBottomColor', 'borderLeftColor', 'outlineColor', 'fill', 'stroke'];
    const nodes = [root, ...root.querySelectorAll('*')];
    for (const node of nodes) {
      const cs = getComputedStyle(node);
      const rect = node.getBoundingClientRect();
      for (const prop of props) {
        if (prop === 'backgroundColor' && rect.width === 0) continue;
        const color = rgb(cs[prop]);
        if (!color || color.a < 0.15) continue;
        const h = hsl(color);
        if (h.s < 0.18 || h.l < 0.12 || h.l > 0.97) continue;
        colors.push({ prop, hue: Math.round(h.h), sat: Number(h.s.toFixed(2)), light: Number(h.l.toFixed(2)), color: hex(color) });
      }
    }
    const unique = [];
    const seen = new Set();
    for (const item of colors) {
      const key = `${item.prop}:${item.color}`;
      if (!seen.has(key)) { seen.add(key); unique.push(item); }
    }
    // The design reserves --s1-accent (#e9541e, hue ~16) for marks such as the
    // reading marker in the bands chart; ambiguity amber uses the warn tokens
    // (e.g. #7a4510/#c9792b). Exclude the accent mark from the amber bucket.
    const accentMark = '#e9541e';
    const amber = unique.filter((item) => item.color !== accentMark && item.hue >= 12 && item.hue <= 65);
    const green = unique.filter((item) => item.hue >= 95 && item.hue <= 180);
    let live = null;
    for (let node = root; node; node = node.parentElement) {
      const liveAttr = node.getAttribute('aria-live');
      if (liveAttr && liveAttr.toLowerCase() !== 'off') { live = liveAttr.toLowerCase(); break; }
      const role = node.getAttribute('role');
      if (role === 'status' || role === 'alert') { live = role; break; }
    }
    return {
      text: (root.innerText || root.textContent || '').replace(/\s+/g, ' ').trim(),
      verdict: root.getAttribute('data-verdict'),
      role: root.getAttribute('role') || '',
      ariaLive: live,
      live,
      className: typeof root.className === 'string' ? root.className : '',
      colors: unique.slice(0, 30),
      amber: amber.slice(0, 8),
      green: green.slice(0, 8),
    };
  });
}

function pathHash(text) {
  let hash = 0;
  const value = String(text || '');
  for (let i = 0; i < value.length; i += 3) {
    hash = ((hash * 31) + value.charCodeAt(i)) | 0;
  }
  return hash;
}

async function inspectScope(page) {
  return page.evaluate(() => {
    const instruments = document.querySelector('[data-s1="instruments"]');
    const scope = document.querySelector('[data-s1="scope"]');
    if (!instruments || !scope) return null;
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && !el.closest('[hidden]');
    };
    const box = (el) => {
      if (!el) return null;
      const rect = el.getBoundingClientRect();
      return { x: Math.round(rect.x * 100) / 100, y: Math.round(rect.y * 100) / 100, width: Math.round(rect.width * 100) / 100, height: Math.round(rect.height * 100) / 100, top: Math.round(rect.top * 100) / 100, left: Math.round(rect.left * 100) / 100, bottom: Math.round(rect.bottom * 100) / 100, right: Math.round(rect.right * 100) / 100 };
    };
    const hash = (text) => {
      let h = 0;
      const value = String(text || '');
      for (let i = 0; i < value.length; i += 3) h = ((h * 31) + value.charCodeAt(i)) | 0;
      return h;
    };
    const svgTraces = [...scope.querySelectorAll('path, polyline, line')].filter((el) => {
      if (!visible(el)) return false;
      const style = getComputedStyle(el);
      const geom = el.getAttribute('d') || el.getAttribute('points') || '';
      return style.stroke !== 'none' && geom.length > 8;
    }).map((el) => {
      const cs = getComputedStyle(el);
      const parent = el.parentElement;
      const pcs = parent ? getComputedStyle(parent) : null;
      const geom = el.getAttribute('d') || el.getAttribute('points') || '';
      return {
        tag: el.tagName.toLowerCase(),
        stroke: cs.stroke,
        dash: cs.strokeDasharray,
        width: cs.strokeWidth,
        opacity: cs.opacity,
        parentOpacity: pcs ? pcs.opacity : '1',
        fill: cs.fill,
        geomLength: geom.length,
        geomHash: hash(geom),
        className: typeof el.className === 'string' ? el.className : (el.className && el.className.baseVal) || '',
      };
    });
    const canvases = [...scope.querySelectorAll('canvas')].filter(visible).map((canvas) => {
      let pixels = 0;
      let distinct = 0;
      let orange = 0;
      let light = 0;
      let signature = `${canvas.width}x${canvas.height}`;
      try {
        const ctx = canvas.getContext('2d');
        const w = canvas.width;
        const hgt = canvas.height;
        const data = ctx.getImageData(0, 0, w, hgt).data;
        signature += `:${hash(Array.from(data.slice(0, Math.min(data.length, 40000))).join(','))}`;
        const seen = new Set();
        for (let y = 2; y < hgt; y += Math.max(2, Math.floor(hgt / 60))) {
          for (let x = 2; x < w; x += Math.max(2, Math.floor(w / 80))) {
            const idx = (y * w + x) * 4;
            const r = data[idx]; const g = data[idx + 1]; const b = data[idx + 2]; const a = data[idx + 3];
            pixels += 1;
            if (a > 20) {
              const key = `${r >> 3},${g >> 3},${b >> 3}`;
              if (!seen.has(key)) { seen.add(key); distinct += 1; }
              if (r > 200 && g > 80 && g < 160 && b < 110) orange += 1;
              if (r > 170 && g > 170 && b > 170) light += 1;
            }
          }
        }
      } catch (_) { /* unreadable canvas */ }
      return { width: canvas.width, height: canvas.height, pixels, distinct, orange, light, signature };
    });
    const probe = (name) => {
      const el = document.querySelector(`[data-probe="${name}"]`);
      if (!el) return null;
      const cs = getComputedStyle(el);
      const circle = el.querySelector('circle, rect, ellipse');
      // Native <button> exposes the implicit ARIA role "button" even without
      // a redundant role attribute; tests must accept the real semantics.
      const effectiveRole = el.getAttribute('role') || (el.tagName.toLowerCase() === 'button' ? 'button' : '');
      return {
        rect: box(el),
        tag: el.tagName.toLowerCase(),
        pressed: el.getAttribute('aria-pressed'),
        role: effectiveRole,
        label: el.getAttribute('aria-label') || (el.textContent || '').trim(),
        opacity: cs.opacity,
        child: circle ? { stroke: getComputedStyle(circle).stroke, fill: getComputedStyle(circle).fill, strokeWidth: getComputedStyle(circle).strokeWidth, radius: getComputedStyle(circle).r } : null,
      };
    };
    const scopeRect = box(scope);
    const instRect = box(instruments);
    const probeEls = ['in', 'out'].map((name) => document.querySelector(`[data-probe="${name}"]`)).filter(Boolean);
    // Real probe controls are buttons beside the schematic, not SVG children;
    // measure the actual schematic SVG inside the instrument root.
    const schematicSvg = (probeEls.length ? probeEls[0].closest('svg') : null)
      || instruments.querySelector('svg.rc-schematic')
      || instruments.querySelector('svg:not([data-s1="scope"] svg)');
    const schematicRect = box(schematicSvg);
    const svgTexts = [...instruments.querySelectorAll('svg text')].filter(visible).map((el) => ({
      text: (el.textContent || '').trim(),
      fontSize: parseFloat(getComputedStyle(el).fontSize || '0'),
      fill: getComputedStyle(el).fill,
    }));
    const text = (instruments.innerText || '').replace(/\s+/g, ' ').trim();
    return {
      instRect,
      scopeRect,
      schematicRect,
      probes: { in: probe('in'), out: probe('out') },
      svgTraces,
      canvases,
      svgTexts: svgTexts.slice(0, 40),
      textSample: `${text} ${(instruments.textContent || '').replace(/\s+/g, ' ').trim()}`.trim().slice(0, 600),
      scopeText: (scope.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 200),
    };
  });
}

async function traceEmphasis(page) {
  const info = await inspectScope(page);
  if (!info) return null;
  const trace = (color) => info.svgTraces.find((item) => item.stroke === color) || null;
  return {
    input: trace('rgb(216, 220, 226)'),
    output: trace('rgb(255, 120, 71)'),
    probeIn: info.probes.in,
    probeOut: info.probes.out,
  };
}

async function tempStateInfo(page) {
  return page.evaluate(() => {
    const workspace = document.querySelector('[data-s1="workspace"]');
    if (!workspace) return null;
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && !el.closest('[hidden]');
    };
    const indicators = [];
    for (const el of [workspace, ...workspace.querySelectorAll('*')]) {
      if (!visible(el)) continue;
      const text = (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
      if (text && text.length <= 140 && /(temporary|exploration|explore mode|exploring|sandbox|session[- ]only|session[- ]local|not saved|unsaved|will not be saved|won't be saved|nominal|practice mode)/i.test(text)) {
        const tag = el.tagName.toLowerCase();
        const cls = typeof el.className === 'string' ? el.className.slice(0, 60) : '';
        const key = `${tag}|${el.getAttribute('data-s1') || ''}|${cls}|${text}`;
        if (!indicators.some((item) => item.key === key)) indicators.push({ key, text, tag, dataS1: el.getAttribute('data-s1') || '', className: cls });
      }
      const attrs = ['data-state', 'data-mode', 'data-nominal', 'data-temporary', 'data-saved'];
      for (const attr of attrs) {
        const value = el.getAttribute(attr);
        if (value !== null && /(temporary|nominal|explor|sandbox|dirty|saved|unsaved)/i.test(`${attr}=${value}`)) {
          const key = `${el.tagName.toLowerCase()}|attr|${attr}=${value}`;
          if (!indicators.some((item) => item.key === key)) indicators.push({ key, text: `${attr}=${value}`, tag: el.tagName.toLowerCase(), dataS1: el.getAttribute('data-s1') || '', className: '' });
        }
      }
      if (indicators.length >= 40) break;
    }
    const temp = indicators.some((item) => /(temporary|exploration|explore mode|exploring|sandbox|session[- ]only|session[- ]local|not saved|unsaved|will not be saved|won't be saved|dirty)/i.test(item.key) && !/^nominal$/i.test(item.text));
    const nominal = indicators.some((item) => /nominal/i.test(item.key) && !/temporary/i.test(item.key));
    return { indicators, temporary: temp, nominal };
  });
}

function hasTemporaryMarker(ctx, temp) {
  if (!temp) return false;
  const nominalKeys = ctx.nominalIndicatorKeys || [];
  const newOnes = temp.indicators.filter((item) => !nominalKeys.includes(item.key));
  if (newOnes.some((item) => /temporary|explor|session|not saved|unsaved|dirty|sandbox/i.test(item.key))) return true;
  if (temp.nominal === false && newOnes.length > 0) return true;
  return Boolean(temp.temporary && !ctx.nominalTempTemporary);
}

async function saveInfo(page) {
  return page.evaluate(() => {
    const el = document.querySelector('[data-s1="save"]');
    if (!el) return { exists: false, visible: false, disabled: true, blocked: true, name: '' };
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    const visible = rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && !el.closest('[hidden]') && parseFloat(style.opacity || '1') > 0.05;
    const disabled = Boolean(el.disabled) || el.getAttribute('aria-disabled') === 'true';
    const name = (el.getAttribute('aria-label') || el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
    return { exists: true, visible, disabled, blocked: !visible || disabled, name, text: name };
  });
}

async function waitForSavedUi(page, timeout = 4000) {
  const deadline = Date.now() + timeout;
  let last = null;
  while (Date.now() < deadline) {
    last = await page.evaluate(() => {
      const workspace = document.querySelector('[data-s1="workspace"]');
      if (!workspace) return { ok: false, reason: 'workspace missing' };
      const reading = document.querySelector('[data-s1="reading"]');
      const result = document.querySelector('[data-s1="result"]');
      const text = (workspace.innerText || '').replace(/\s+/g, ' ');
      const readingValue = reading ? reading.value : '';
      const resultVerdict = result ? result.getAttribute('data-verdict') : '';
      const hasValue = /(^|\D)1\.69(\d+)?(\D|$)/.test(text) || (readingValue && Math.abs(Number(readingValue) - 1.69) <= 0.02);
      const hasSaved = /(saved|recorded|history|last reading|previous|attempt)/i.test(text);
      return {
        ok: Boolean((readingValue && Math.abs(Number(readingValue) - 1.69) <= 0.02) || (hasValue && hasSaved) || resultVerdict === 'consistent'),
        readingValue,
        resultVerdict,
        has169: hasValue,
        hasSaved,
        textSample: text.slice(0, 300),
      };
    });
    if (last && last.ok) return last;
    await sleep(100);
  }
  return last || { ok: false };
}

async function scopeVisualSignature(page) {
  return page.evaluate(() => {
    const scope = document.querySelector('[data-s1="scope"]');
    if (!scope) return null;
    const html = scope.outerHTML;
    let hash = 0;
    for (let i = 0; i < html.length; i += 3) hash = ((hash * 31) + html.charCodeAt(i)) | 0;
    const canvases = [...scope.querySelectorAll('canvas')].map((canvas) => {
      try { return `${canvas.width}x${canvas.height}:${canvas.toDataURL().slice(-120)}`; } catch (_) { return `${canvas.width}x${canvas.height}`; }
    });
    return { hash, len: html.length, canvases };
  });
}

async function ensureAnimationRecorder(page) {
  await page.evaluate(() => {
    if (window.__s1Rec) return;
    window.__s1Rec = {
      records: new Map(), weak: new WeakMap(), nextId: 1, active: false, started: 0, ends: 0, samples: 0, maxGap: 0, lastT: 0,
      start(ms) {
        this.records = new Map();
        this.weak = new WeakMap();
        this.nextId = 1;
        this.active = true;
        this.samples = 0;
        this.maxGap = 0;
        this.started = performance.now();
        this.ends = this.started + ms;
        this.lastT = this.started;
        const tick = () => {
          const now = performance.now();
          const gap = now - this.lastT;
          if (gap > this.maxGap) this.maxGap = gap;
          this.lastT = now;
          this.samples += 1;
          let anims = [];
          try { anims = document.getAnimations({ subtree: true }); } catch (_) { anims = []; }
          for (const a of anims) {
            let id = this.weak.get(a);
            if (!id) { id = this.nextId++; this.weak.set(a, id); }
            const effect = a.effect;
            const target = effect && effect.target;
            let timing = {};
            try { timing = effect && effect.getComputedTiming ? effect.getComputedTiming() : {}; } catch (_) { timing = {}; }
            let keyframes = [];
            try { keyframes = effect && effect.getKeyframes ? effect.getKeyframes() : []; } catch (_) { keyframes = []; }
            const props = [...new Set(keyframes.flatMap((frame) => Object.keys(frame)))].filter((key) => !['offset', 'computedOffset', 'easing', 'composite'].includes(key));
            let rec = this.records.get(id);
            if (!rec) {
              const targetTag = target && target.tagName ? target.tagName.toLowerCase() : (target && target.nodeName ? String(target.nodeName).toLowerCase() : 'unknown');
              const targetClass = typeof (target && target.className) === 'string' ? target.className.slice(0, 80) : ((target && target.className && target.className.baseVal) || '').slice(0, 80);
              const closestScope = target && target.closest ? target.closest('[data-s1="scope"], [data-s1="instruments"]') : null;
              const closestResult = target && target.closest ? target.closest('[data-s1="result"]') : null;
              const closestNext = target && target.closest ? target.closest('[data-s1="next-frequency"]') : null;
              const probeEl = target && target.closest ? target.closest('[data-probe]') : null;
              const s1El = target && target.closest ? target.closest('[data-s1]') : null;
              rec = {
                id,
                firstSeen: Math.round(now - this.started),
                lastSeen: Math.round(now - this.started),
                frames: 0,
                everRunning: false,
                kind: a.constructor ? a.constructor.name : 'Animation',
                durationMs: typeof timing.duration === 'number'
                  ? (Number.isFinite(timing.duration) ? timing.duration : 'infinite')
                  : null,
                delayMs: typeof timing.delay === 'number' && Number.isFinite(timing.delay) ? timing.delay : 0,
                iterations: timing.iterations === undefined
                  ? null
                  : (Number.isFinite(timing.iterations) ? timing.iterations : 'infinite'),
                animationName: a.animationName || '',
                transitionProperty: a.transitionProperty || '',
                targetTag,
                targetId: target && target.id ? target.id : '',
                targetClass,
                pseudo: (effect && (effect.pseudoElement || effect.pseudo)) || '',
                inScope: Boolean(closestScope),
                inResult: Boolean(closestResult),
                inNext: Boolean(closestNext),
                probe: probeEl ? probeEl.getAttribute('data-probe') : '',
                s1: s1El ? s1El.getAttribute('data-s1') : '',
                props,
                playStates: [],
              };
              this.records.set(id, rec);
            }
            rec.frames += 1;
            rec.lastSeen = Math.round(now - this.started);
            if (a.playState === 'running') { rec.everRunning = true; if (!rec.playStates.includes('running')) rec.playStates.push('running'); }
            else if (a.playState && !rec.playStates.includes(a.playState)) rec.playStates.push(a.playState);
          }
          if (now < this.ends && this.active) requestAnimationFrame(tick);
          else this.active = false;
        };
        requestAnimationFrame(tick);
      },
      stop() {
        this.active = false;
        return {
          samples: this.samples,
          maxFrameGap: Math.round(this.maxGap * 10) / 10,
          animations: [...this.records.values()].map((rec) => ({ ...rec })),
        };
      },
    };
  });
}

async function startRecorder(page, ms) {
  await ensureAnimationRecorder(page);
  await page.evaluate((duration) => window.__s1Rec.start(duration), ms);
}

async function stopRecorder(page) {
  return page.evaluate(() => window.__s1Rec.stop());
}

function motionSummary(result) {
  return {
    samples: result.samples,
    maxFrameGap: result.maxFrameGap,
    animations: result.animations.map((item) => ({
      kind: item.kind,
      durationMs: item.durationMs,
      delayMs: item.delayMs,
      iterations: item.iterations,
      everRunning: item.everRunning,
      firstSeen: item.firstSeen,
      lastSeen: item.lastSeen,
      frames: item.frames,
      animationName: item.animationName,
      transitionProperty: item.transitionProperty,
      targetTag: item.targetTag,
      targetId: item.targetId,
      targetClass: item.targetClass,
      pseudo: item.pseudo,
      inScope: item.inScope,
      inResult: item.inResult,
      inNext: item.inNext,
      probe: item.probe,
      s1: item.s1,
      props: item.props,
      playStates: item.playStates,
    })),
  };
}

async function otherLabsControlInfo(page) {
  return page.evaluate(() => {
    const hook = document.querySelector('[data-s1="other-labs"]');
    if (!hook) return null;
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && !el.closest('[hidden]');
    };
    const isControl = (el) => el && el.matches && el.matches('button, summary, [role="button"], a[href]') && visible(el);
    let selector = '';
    if (isControl(hook)) selector = '[data-s1="other-labs"]';
    else {
      const inner = [...hook.querySelectorAll('summary, button, [role="button"], a[href]')].find(isControl);
      if (inner) selector = 'inner';
    }
    const control = selector === 'inner'
      ? [...hook.querySelectorAll('summary, button, [role="button"], a[href]')].find(isControl)
      : hook;
    return {
      tag: hook.tagName.toLowerCase(),
      isDetails: hook.tagName.toLowerCase() === 'details' || Boolean(hook.querySelector('details')),
      selector,
      controlTag: control && control.tagName ? control.tagName.toLowerCase() : '',
      controlName: control ? (control.getAttribute('aria-label') || control.innerText || control.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 120) : '',
      ariaExpanded: control ? control.getAttribute('aria-expanded') : null,
      open: hook.open === true || (hook.querySelector('details') && hook.querySelector('details').open === true),
      hookVisible: visible(hook) || Boolean([...hook.querySelectorAll('*')].find(visible)),
    };
  });
}

function otherLabsControlLocator(page) {
  const inner = page.locator('[data-s1="other-labs"] summary, [data-s1="other-labs"] button, [data-s1="other-labs"] [role="button"], [data-s1="other-labs"] a[href]').first();
  return page.locator('[data-s1="other-labs"]').first().evaluate((el) => el.matches('button, summary, [role="button"], a[href]')).catch(() => false).then((hookIsControl) => (hookIsControl ? page.locator('[data-s1="other-labs"]').first() : inner));
}

async function legacyInteractiveReport(page) {
  return page.evaluate(() => {
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      if (rect.width <= 0 || rect.height <= 0) return false;
      if (style.display === 'none' || style.visibility === 'hidden') return false;
      if (el.closest('[hidden]')) return false;
      return true;
    };
    const hook = document.querySelector('[data-s1="other-labs"]');
    const hookIsControl = hook && hook.matches('button, summary, [role="button"], a[href]');
    const toggle = hook ? (hookIsControl ? hook : (hook.querySelector('summary, button, [role="button"], a[href]') || hook)) : null;
    // The expanded library is a visible sibling view inside #main while
    // [data-s1="home"] is hidden. Scope the visible-control inventory to #main
    // so hidden home controls stay excluded and expanded library controls are
    // counted with the same visibility/toggle/header filters.
    const home = document.getElementById('main') || document.querySelector('[data-s1="home"]');
    if (!home) return { count: 0, candidates: [], cards: 0, onclicks: 0 };
    const candidates = [...home.querySelectorAll('button, a[href], [role="button"], summary')].filter((el) => {
      if (!visible(el)) return false;
      if (el.closest('[data-open-lab]')) return false;
      if (toggle && (el === toggle || toggle.contains(el) || el === hook)) return false;
      if (el.tagName.toLowerCase() === 'summary' && hook && el.closest('[data-s1="other-labs"]') === hook) return false;
      if (el.closest('#header')) return false;
      return true;
    }).map((el) => {
      const tag = el.tagName.toLowerCase();
      const text = (el.getAttribute('aria-label') || el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 100);
      const onclick = (el.getAttribute('onclick') || '').slice(0, 120);
      return {
        key: `${tag}|${text}|${onclick}`,
        tag,
        text,
        onclick,
        className: typeof el.className === 'string' ? el.className.slice(0, 60) : '',
        legacyMarker: Boolean(el.closest('.experiment')) || /openLab|openAssignment/.test(onclick),
      };
    });
    const cards = [...home.querySelectorAll('.experiment')].filter(visible).length;
    const onclicks = [...home.querySelectorAll('[onclick*="openLab("], [onclick*="openAssignment("]')].filter(visible).length;
    return { count: candidates.length, candidates: candidates.slice(0, 60), cards, onclicks };
  });
}

async function clickOtherLabs(page) {
  const hook = page.locator('[data-s1="other-labs"]').first();
  const hookVisible = await hook.isVisible().catch(() => false);
  if (hookVisible) {
    const hookIsControl = await hook.evaluate((el) => el.matches('button, summary, [role="button"], a[href]')).catch(() => false);
    if (hookIsControl) {
      await hook.click();
      return;
    }
    const inner = page.locator('[data-s1="other-labs"] summary, [data-s1="other-labs"] button, [data-s1="other-labs"] [role="button"], [data-s1="other-labs"] a[href]').first();
    if (await inner.count() && await inner.isVisible().catch(() => false)) {
      await inner.click();
      return;
    }
    await hook.click();
    return;
  }
  // A full secondary Other labs view may hide the home action while open;
  // use its visible back control ("My labs") to return and collapse.
  const back = page.locator('[data-s1="other-labs-view"] button, [data-s1="other-labs-view"] a[href]').filter({ hasText: /My labs|Back/i }).first();
  if (await back.count() && await back.isVisible().catch(() => false)) {
    await back.click();
    return;
  }
  await hook.click();
}

async function legacyBackToHome(page, ctx, timeout = 12000) {
  const back = page.locator('#main button').filter({ hasText: /All experiments|My labs|Back to/i }).first();
  assert(await back.count() && await back.isVisible().catch(() => false), 'Legacy bench back-to-library button not found');
  await back.click();
  await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout });
  await sleep(150);
}

async function clickLegacyFirstEntry(page, baselineKeys = []) {
  const clicked = await page.evaluate((excluded) => {
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && !el.closest('[hidden]');
    };
    const hook = document.querySelector('[data-s1="other-labs"]');
    const hookIsControl = hook && hook.matches('button, summary, [role="button"], a[href]');
    const toggle = hook ? (hookIsControl ? hook : (hook.querySelector('summary, button, [role="button"], a[href]') || hook)) : null;
    // Use the same #main scope as legacyInteractiveReport so an expanded
    // library sibling is clickable while hidden home controls are ignored.
    const home = document.getElementById('main') || document.querySelector('[data-s1="home"]');
    const describe = (el) => {
      const tag = el.tagName.toLowerCase();
      const text = (el.getAttribute('aria-label') || el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 100);
      const onclick = (el.getAttribute('onclick') || '').slice(0, 120);
      return { el, key: `${tag}|${text}|${onclick}`, legacyMarker: Boolean(el.closest('.experiment')) || /openLab|openAssignment/.test(onclick) };
    };
    const excludedSet = new Set(excluded || []);
    const candidates = [...home.querySelectorAll('button, a[href], [role="button"]')].filter((el) => {
      if (!visible(el)) return false;
      if (el.closest('[data-open-lab]')) return false;
      if (toggle && (el === toggle || toggle.contains(el) || el === hook)) return false;
      if (el.closest('#header')) return false;
      const item = describe(el);
      if (excludedSet.has(item.key)) return false;
      return true;
    }).map(describe);
    if (!candidates.length) return false;
    const chosen = candidates.find((item) => item.legacyMarker) || candidates[0];
    chosen.el.click();
    return true;
  }, baselineKeys);
  return clicked;
}

async function readDesignTokens(page) {
  return page.evaluate((tokens) => {
    const targets = [document.documentElement, document.body, document.querySelector('[data-s1="home"]'), document.querySelector('[data-s1="workspace"]')].filter(Boolean);
    const found = {};
    for (const target of targets) {
      const cs = getComputedStyle(target);
      for (const key of Object.keys(tokens)) {
        const value = cs.getPropertyValue(key).trim().toLowerCase();
        if (!value) continue;
        if (!(key in found)) found[key] = [];
        if (!found[key].includes(value)) found[key].push(value);
      }
    }
    return found;
  }, DESIGN_TOKENS);
}

async function scanOldPalette(page, selector) {
  return page.evaluate(({ selectors, forbidden }) => {
    const roots = selectors.map((sel) => document.querySelector(sel)).filter(Boolean);
    const props = ['color', 'backgroundColor', 'borderTopColor', 'borderRightColor', 'borderBottomColor', 'borderLeftColor', 'outlineColor', 'fill', 'stroke'];
    const offenders = [];
    const seen = new Set();
    for (const root of roots) {
      for (const el of [root, ...root.querySelectorAll('*')]) {
        const rect = el.getBoundingClientRect();
        const style = getComputedStyle(el);
        if (rect.width <= 0 || rect.height <= 0) continue;
        if (style.display === 'none' || style.visibility === 'hidden') continue;
        if (el.closest('[hidden]')) continue;
        const cs = style;
        for (const prop of props) {
          const value = cs[prop];
          if (forbidden.includes(value) && !(prop === 'fill' && el.tagName.toLowerCase() === 'svg')) {
            const key = `${prop}:${value}`;
            if (!seen.has(key)) {
              seen.add(key);
              offenders.push({ prop, value, tag: el.tagName.toLowerCase(), id: el.id || '', className: typeof el.className === 'string' ? el.className.slice(0, 60) : '' });
            }
          }
        }
        if (offenders.length >= 12) break;
      }
      if (offenders.length >= 12) break;
    }
    return offenders;
  }, { selectors: selector, forbidden: OLD_TEAL_COLORS });
}

async function inspectHome(page) {
  return page.evaluate(() => {
    const home = document.querySelector('[data-s1="home"]');
    if (!home) return null;
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && !el.closest('[hidden]');
    };
    const box = (el) => {
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { x: r.x, y: r.y, width: r.width, height: r.height, top: r.top, left: r.left, right: r.right, bottom: r.bottom };
    };
    const name = (el) => (el.getAttribute('aria-label') || el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
    const openers = [...document.querySelectorAll('[data-open-lab]')].filter(visible).map((el) => ({
      key: el.getAttribute('data-open-lab'),
      tag: el.tagName.toLowerCase(),
      name: name(el).slice(0, 120),
      rect: box(el),
      disabled: Boolean(el.disabled),
    }));
    const graphics = [...home.querySelectorAll('svg, canvas')].filter(visible).map((el) => {
      const rect = box(el);
      const info = { tag: el.tagName.toLowerCase(), rect, paths: 0, nonEmptyPaths: 0, distinctPixels: 0, colors: [] };
      if (el.tagName.toLowerCase() === 'svg') {
        const paths = [...el.querySelectorAll('path, polyline, line')];
        info.paths = paths.length;
        info.nonEmptyPaths = paths.filter((path) => ((path.getAttribute('d') || path.getAttribute('points') || '').length > 10)).length;
        const colors = new Set();
        for (const node of [el, ...el.querySelectorAll('path, polyline, line, rect, circle')].slice(0, 120)) {
          const cs = getComputedStyle(node);
          for (const prop of ['stroke', 'fill']) {
            const value = cs[prop];
            if (value && value !== 'none' && !/rgba?\([^)]*,\s*0\s*\)/.test(value)) colors.add(value);
          }
          if (node.getAttribute('stroke')) colors.add(node.getAttribute('stroke'));
        }
        info.colors = [...colors].slice(0, 24);
      } else if (el.tagName.toLowerCase() === 'canvas') {
        try {
          const ctx = el.getContext('2d');
          const w = el.width; const h = el.height;
          const data = ctx.getImageData(0, 0, w, h).data;
          const seen = new Set();
          for (let y = 0; y < h; y += Math.max(2, Math.floor(h / 50))) {
            for (let x = 0; x < w; x += Math.max(2, Math.floor(w / 60))) {
              const idx = (y * w + x) * 4;
              if (data[idx + 3] > 20) seen.add(`${data[idx] >> 3},${data[idx + 1] >> 3},${data[idx + 2] >> 3}`);
            }
          }
          info.distinctPixels = seen.size;
        } catch (_) { /* ignore */ }
      }
      return info;
    });
    const h1 = [...home.querySelectorAll('h1, h2, h3, [role="heading"]')].filter(visible).map((el) => ({ tag: el.tagName.toLowerCase(), text: (el.innerText || el.textContent || '').trim().slice(0, 100), fontSize: parseFloat(getComputedStyle(el).fontSize || '0') }));
    const rootRect = box(home);
    const vw = window.innerWidth;
    const contentCandidates = [];
    for (const el of [home, ...home.querySelectorAll('*')]) {
      if (!visible(el)) continue;
      const rect = box(el);
      if (rect.width >= Math.min(vw * 0.6, 500) && rect.width <= 1235 && rect.left >= 8 && rect.right <= vw - 8) {
        contentCandidates.push({ rect, area: rect.width * rect.height });
      }
    }
    contentCandidates.sort((a, b) => (b.rect.width - a.rect.width) || (b.area - a.area));
    const contentRect = contentCandidates.length ? contentCandidates[0].rect : rootRect;
    const header = document.getElementById('header');
    return {
      rootRect,
      contentRect,
      headerRect: header ? box(header) : null,
      openers,
      graphics,
      headings: h1,
      text: (home.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 600),
      visibleExperimentCards: [...document.querySelectorAll('.experiment')].filter(visible).length,
      visibleLegacyTabs: [...document.querySelectorAll('.tabs')].filter(visible).length,
    };
  });
}

async function inspectTargets(page, rootSelectors) {
  return page.evaluate((selectors) => {
    const roots = selectors.map((sel) => document.querySelector(sel)).filter(Boolean);
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      if (rect.width <= 0 || rect.height <= 0) return false;
      if (style.display === 'none' || style.visibility === 'hidden') return false;
      if (el.closest('[hidden]')) return false;
      if (parseFloat(style.opacity || '1') <= 0.05) return false;
      return true;
    };
    const name = (el) => (el.getAttribute('aria-label') || el.getAttribute('title') || el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 100);
    const collect = [];
    const seen = new Set();
    for (const root of roots) {
      for (const el of [root, ...root.querySelectorAll('button, input, select, textarea, a[href], [role="button"], summary')]) {
        if (!el.matches || !el.matches('button, input, select, textarea, a[href], [role="button"], summary')) continue;
        if (seen.has(el)) continue;
        seen.add(el);
        if (!visible(el)) continue;
        if (el.disabled) continue;
        const rect = el.getBoundingClientRect();
        collect.push({
          tag: el.tagName.toLowerCase(),
          id: el.id || '',
          s1: el.getAttribute('data-s1') || '',
          probe: el.getAttribute('data-probe') || '',
          type: el.getAttribute('type') || '',
          name: name(el),
          width: Math.round(rect.width * 100) / 100,
          height: Math.round(rect.height * 100) / 100,
          left: Math.round(rect.left * 10) / 10,
          top: Math.round(rect.top * 10) / 10,
        });
      }
    }
    return collect;
  }, rootSelectors);
}

async function inspectAccessibleNames(page) {
  return page.evaluate(() => {
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && !el.closest('[hidden]');
    };
    const nameOf = (el) => {
      const aria = el.getAttribute('aria-label');
      if (aria && aria.trim()) return aria.trim();
      const labelledby = el.getAttribute('aria-labelledby');
      if (labelledby) {
        const text = labelledby.split(/\s+/).map((id) => document.getElementById(id)?.textContent || '').join(' ').trim();
        if (text) return text;
      }
      if (el.labels && el.labels.length) {
        const text = [...el.labels].map((label) => label.textContent || '').join(' ').replace(/\s+/g, ' ').trim();
        if (text) return text;
      }
      const tag = el.tagName.toLowerCase();
      if (tag === 'input' && ['button', 'submit', 'reset'].includes((el.getAttribute('type') || '').toLowerCase())) {
        if (el.value && el.value.trim()) return el.value.trim();
      }
      if (tag === 'img' && el.getAttribute('alt')) return el.getAttribute('alt').trim();
      const text = (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
      if (text) return text;
      const title = el.getAttribute('title');
      if (title && title.trim()) return title.trim();
      return '';
    };
    const roots = [document.getElementById('header'), document.querySelector('[data-s1="home"]'), document.querySelector('[data-s1="workspace"]')].filter(Boolean);
    const items = [];
    const seen = new Set();
    for (const root of roots) {
      for (const el of [root, ...root.querySelectorAll('button, input, select, textarea, a[href], [role="button"], summary')]) {
        if (!el.matches || !el.matches('button, input, select, textarea, a[href], [role="button"], summary')) continue;
        if (seen.has(el)) continue;
        seen.add(el);
        if (!visible(el)) continue;
        const tag = el.tagName.toLowerCase();
        const type = (el.getAttribute('type') || '').toLowerCase();
        if (tag === 'input' && ['hidden'].includes(type)) continue;
        const text = nameOf(el);
        items.push({
          tag, id: el.id || '', s1: el.getAttribute('data-s1') || '', probe: el.getAttribute('data-probe') || '',
          name: text,
          hasVisibleText: (el.innerText || '').trim().length > 0,
          hasLabel: Boolean(el.labels && el.labels.length) || Boolean(el.getAttribute('aria-label')) || Boolean(el.getAttribute('aria-labelledby')),
          placeholder: el.getAttribute('placeholder') || '',
        });
      }
    }
    return items;
  });
}

async function inspectContrast(page) {
  return page.evaluate(() => {
    const parse = (text) => {
      const match = String(text || '').match(/rgba?\(([^)]+)\)/i);
      if (!match) return null;
      const parts = match[1].split(/[,\s/]+/).filter(Boolean).map(Number);
      if (parts.length < 3) return null;
      return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
    };
    const blend = (top, bottom) => ({
      r: top.r * top.a + bottom.r * (1 - top.a),
      g: top.g * top.a + bottom.g * (1 - top.a),
      b: top.b * top.a + bottom.b * (1 - top.a),
      a: 1,
    });
    const bgFor = (el) => {
      const chain = [];
      for (let node = el; node; node = node.parentElement) {
        const bg = parse(getComputedStyle(node).backgroundColor);
        if (bg && bg.a > 0) chain.push(bg);
      }
      let color = { r: 255, g: 255, b: 255, a: 1 };
      for (let i = chain.length - 1; i >= 0; i -= 1) color = blend(chain[i], color);
      return color;
    };
    const lum = ({ r, g, b }) => {
      const channel = (value) => {
        const x = value / 255;
        return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
      };
      return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
    };
    const ratio = (a, b) => {
      const la = lum(a); const lb = lum(b);
      const hi = Math.max(la, lb); const lo = Math.min(la, lb);
      return (hi + 0.05) / (lo + 0.05);
    };
    const visible = (el) => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && !el.closest('[hidden]');
    };
    const samples = [];
    const push = (label, el, prop = 'color', minSize = 15) => {
      if (!el || !visible(el)) return;
      const cs = getComputedStyle(el);
      const fg = parse(cs[prop] || cs.color);
      const bg = bgFor(el);
      if (!fg) return;
      const composed = blend(fg, bg);
      const size = parseFloat(cs.fontSize || '0');
      const weight = Number(cs.fontWeight) || 400;
      const large = size >= 24 || (size >= 18.66 && weight >= 700);
      const needed = large ? 3 : 4.5;
      const r = ratio(composed, bg);
      samples.push({ label, tag: el.tagName.toLowerCase(), fontSize: size, fontWeight: weight, ratio: Math.round(r * 100) / 100, required: needed, pass: r >= needed - 0.01, minSize, sizePass: size >= minSize - 0.01 });
    };
    const home = document.querySelector('[data-s1="home"]');
    const workspace = document.querySelector('[data-s1="workspace"]');
    if (home) {
      push('home-heading', home.querySelector('h1'), 'color', 28);
      const paragraphs = [...home.querySelectorAll('p')].filter(visible);
      if (paragraphs.length) push('home-body', paragraphs[0], 'color', 15);
      const feature = home.querySelector('[data-open-lab]');
      if (feature) push('home-open-action', feature, 'color', 14);
    }
    if (workspace) {
      const h1 = workspace.querySelector('h1');
      if (h1) push('workspace-heading', h1, 'color', 28);
      const copies = [...workspace.querySelectorAll('p, label, .task, [data-s1="result"]')].filter(visible);
      if (copies.length) push('workspace-body', copies[0], 'color', 14);
      push('workspace-reading', workspace.querySelector('[data-s1="reading"]'), 'color', 15);
      push('workspace-check', workspace.querySelector('[data-s1="check"]'), 'color', 14);
      const result = workspace.querySelector('[data-s1="result"]');
      if (result) push('workspace-result', result, 'color', 13);
      const scopeTexts = [...workspace.querySelectorAll('[data-s1="scope"] text')].filter(visible);
      for (const node of scopeTexts.slice(0, 8)) push('scope-label', node, 'fill', 12);
      const axisSizes = [...workspace.querySelectorAll('[data-s1="scope"] svg text')].filter(visible).map((el) => parseFloat(getComputedStyle(el).fontSize));
      samples.push({ label: 'scope-axis-font', minAxisFont: axisSizes.length ? Math.min(...axisSizes) : null, pass: !axisSizes.length || Math.min(...axisSizes) >= 11.99 });
    }
    const header = document.getElementById('header');
    const bodyStyle = getComputedStyle(document.body);
    return {
      samples,
      bodyFontFamily: bodyStyle.fontFamily,
      headerHeight: header ? Math.round(header.getBoundingClientRect().height * 100) / 100 : null,
      h1Sizes: [...document.querySelectorAll('[data-s1="home"] h1, [data-s1="workspace"] h1')].filter(visible).map((el) => ({ text: (el.innerText || '').trim().slice(0, 60), size: parseFloat(getComputedStyle(el).fontSize) })),
      paragraphs: [...document.querySelectorAll('[data-s1="home"] p, [data-s1="workspace"] p')].filter(visible).slice(0, 8).map((el) => ({ text: (el.innerText || '').trim().slice(0, 60), size: parseFloat(getComputedStyle(el).fontSize) })),
    };
  });
}

async function touchTap(page, ctx, selector) {
  const cdp = ctx.touchCdp || await ctx.context.newCDPSession(page);
  ctx.touchCdp = cdp;
  const locator = page.locator(selector).first();
  await locator.scrollIntoViewIfNeeded();
  await sleep(50);
  const box = await locator.boundingBox();
  assert(box && box.width > 0 && box.height > 0, `Cannot touch target ${selector}: no bounding box`);
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y, radiusX: 2, radiusY: 2, force: 1, id: 1 }] });
  await sleep(60);
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  await sleep(150);
}

async function installLayoutObserver(page) {
  await page.evaluate(() => {
    if (window.__s1Cls) return;
    window.__s1Cls = { entries: [] };
    try {
      const observer = new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          if (!entry.hadRecentInput) window.__s1Cls.entries.push({ value: entry.value, startTime: Math.round(entry.startTime) });
        }
      });
      observer.observe({ type: 'layout-shift', buffered: true });
      window.__s1Cls.observer = observer;
    } catch (_) { /* layout-shift unsupported */ }
  });
}

async function resetLayoutObserver(page) {
  await page.evaluate(() => { if (window.__s1Cls) window.__s1Cls.entries = []; });
}

async function readLayoutObserver(page) {
  return page.evaluate(() => (window.__s1Cls ? window.__s1Cls.entries.slice() : []));
}

/* -------------------------------------------------------------------------- */
/* Integrated gate                                                            */
/* -------------------------------------------------------------------------- */

async function runIntegrated(run, ctx, tools, page) {
  const evidence = {};
  ctx.openEvidence = evidence;
  ctx.verdictObservations = [];
  ctx.verdictSeen = new Set();
  ctx.validatedPreviews = [];
  ctx.nominalIndicators = [];
  ctx.dbSnapshots = {};
  ctx.measureRequestsByBrowser = ctx.measureLog;
  await waitForAppReady(page, ctx);
  await page.setViewportSize({ width: 1366, height: 768 });
  let password = '';
  let homeReady = false;
  let workspaceReady = false;
  let featuredReady = false;
  let previewWorking = false;

  await run.check('integrated.assets_loaded', async () => {
    await sleep(250);
    const loaded = new Map(ctx.network.filter((item) => item.path.startsWith('/static/')).map((item) => [item.path, item.status]));
    const missing = S1_REQUIRED_ASSETS.filter((asset) => loaded.get(asset) !== 200);
    evidence.assets = Object.fromEntries(loaded);
    assert(missing.length === 0, `Required new static assets did not load with HTTP 200: ${missing.join(', ')}`, { missing, loaded: Object.fromEntries(loaded) });
    return { summary: 'all six new showcase/workspace/instruments assets loaded HTTP 200', assets: Object.fromEntries(loaded) };
  });

  await run.check('integrated.student_signin', async () => {
    password = await demoPasswordFromLogin(page);
    ctx.secrets.push(password);
    ctx.demoPassword = password;
    await signIn(page, ctx, 'student', password);
    await page.waitForFunction(() => {
      const main = document.getElementById('main');
      const header = document.getElementById('header');
      return main && header && main.textContent.trim().length > 15 && header.textContent.trim().length > 3;
    }, null, { timeout: 12000 });
    const token = await getAccountToken(page);
    assert(token, 'Student session account token missing after UI login');
    ctx.secrets.push(token);
    ctx.studentToken = token;
    const header = await visibleText(page, '#header');
    assert(/student/i.test(header), `Student identity missing in header: ${header.slice(0, 120)}`);
    assert(/sign out/i.test(header), 'Sign out control missing after student sign-in');
    await sleep(250);
    return { summary: 'student signed in against real Django demo', header: header.replace(/Sign out/gi, '').trim() };
  });

  await run.check('integrated.catalog_showcase_metadata', async () => {
    assert(ctx.studentToken, 'No student token available for catalog check');
    const response = await apiRequest(ctx, ctx.studentToken, 'GET', '/api/labs/');
    assert(response.status === 200 && response.json && Array.isArray(response.json.items), `GET /api/labs/ failed: HTTP ${response.status}`);
    const items = response.json.items;
    const assignments = items.filter((item) => item.kind === 'assignment');
    const experiments = items.filter((item) => item.kind === 'experiment');
    const keyed = experiments.filter((item) => item.showcase_key !== null && item.showcase_key !== undefined);
    const keys = keyed.map((item) => item.showcase_key);
    const missingReasons = [];
    if (keyed.length !== 3 || new Set(keys).size !== 3 || !FEATURED_KEYS.every((key) => keys.includes(key))) {
      missingReasons.push(`expected exactly three showcase keys ${FEATURED_KEYS.join(', ')}; got ${JSON.stringify(keys)}`);
    }
    for (const key of FEATURED_KEYS) {
      const item = experiments.find((entry) => entry.showcase_key === key);
      if (!item) continue;
      if (item.published !== true) missingReasons.push(`${key} is not published`);
      if (item.archived) missingReasons.push(`${key} is archived`);
      if (item.mode !== 'practice') missingReasons.push(`${key} mode is ${item.mode}, not practice`);
      if (item.policy && item.policy.mode && item.policy.mode !== 'practice') missingReasons.push(`${key} policy mode is ${item.policy.mode}`);
      const detail = await apiRequest(ctx, ctx.studentToken, 'GET', `/api/labs/${item.id}/`);
      if (detail.status !== 200 || !detail.json) {
        missingReasons.push(`${key} detail HTTP ${detail.status}`);
      } else if (detail.json.showcase_key !== key) {
        missingReasons.push(`${key} detail showcase_key is ${detail.json.showcase_key}`);
      }
    }
    const otherKeyed = items.filter((item) => !FEATURED_KEYS.includes(item.showcase_key) && item.showcase_key !== null && item.showcase_key !== undefined);
    if (otherKeyed.length) missingReasons.push(`${otherKeyed.length} non-featured items carry showcase_key`);
    if (assignments.some((item) => item.showcase_key !== null && item.showcase_key !== undefined)) missingReasons.push('assignment carries showcase_key');
    evidence.catalog = {
      itemCount: items.length,
      experimentCount: experiments.length,
      assignmentCount: assignments.length,
      featured: keyed.map((item) => ({ key: item.showcase_key, id: item.id, mode: item.mode, published: item.published, archived: Boolean(item.archived) })),
      keys,
    };
    assert(missingReasons.length === 0, `Showcase metadata contract failed: ${missingReasons.join('; ')}`, evidence.catalog);
    const rcItem = experiments.find((item) => item.showcase_key === 'rc-lowpass');
    const rcDetail = await apiRequest(ctx, ctx.studentToken, 'GET', `/api/labs/${rcItem.id}/`);
    assert(rcDetail.status === 200 && rcDetail.json, `RC detail HTTP ${rcDetail.status}`);
    assert(rcDetail.json.showcase_key === 'rc-lowpass', 'RC detail lacks showcase_key');
    ctx.rcId = rcItem.id;
    ctx.rcDetail = rcDetail.json;
    ctx.featuredItems = keyed;
    ctx.catalogNonFeaturedCount = items.filter((item) => !FEATURED_KEYS.includes(item.showcase_key) && item.showcase_key !== undefined && item.showcase_key !== null).length;
    ctx.expectedLegacyCount = items.filter((item) => !(item.kind === 'experiment' && FEATURED_KEYS.includes(item.showcase_key))).length;
    ctx.vppIdx = Array.isArray(rcDetail.json.readings)
      ? rcDetail.json.readings.findIndex((field) => field.metric === 'vpp')
      : -1;
    assert(ctx.vppIdx >= 0, 'RC detail readings do not contain metric vpp to locate save idx');
    return { summary: `catalog exposes exactly 3 showcase keys; RC lab id ${ctx.rcId}; vpp idx ${ctx.vppIdx}`, featured: evidence.catalog.featured, items: items.length };
  });

  await run.check('integrated.home_root', async () => {
    try {
      await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 8000 });
    } catch (error) {
      throw gateError('New student home [data-s1="home"] is not visible (legacy home rendered instead)', { throw: redactString(error.message, ctx.secrets) });
    }
    const info = await page.evaluate(() => {
      const home = document.querySelector('[data-s1="home"]');
      const main = document.getElementById('main');
      const roots = document.querySelectorAll('[data-s1="home"]').length;
      const text = home ? (home.innerText || '').replace(/\s+/g, ' ').trim() : '';
      const rect = home ? home.getBoundingClientRect() : null;
      const signin = Boolean(document.getElementById('signin'));
      return {
        roots, inMain: Boolean(home && main && main.contains(home)), visible: Boolean(rect && rect.width > 0 && rect.height > 0),
        textLength: text.length, textSample: text.slice(0, 200), signin,
      };
    });
    evidence.homeRoot = info;
    assert(info.roots === 1, `Expected exactly one [data-s1="home"] root, found ${info.roots}`);
    assert(info.inMain && info.visible, 'Student home root is not mounted visibly inside #main');
    assert(info.textLength > 30 && !info.signin, 'Student home is blank or login screen is still present');
    homeReady = true;
    await recordShot(ctx, page, 'integrated-home-1366.png');
    return { summary: 'new student home root is visible in #main', ...info };
  });

  if (!homeReady) {
    for (const id of INTEGRATED_HOME_DEPENDENT) run.block(id, 'new student home root [data-s1="home"] unavailable');
  } else {
    const featuredEntry = await run.check('integrated.home_featured_exactly_three', async () => {
      const info = await inspectHome(page);
      assert(info, 'Home root disappeared');
      const keys = info.openers.map((item) => item.key);
      const problems = [];
      if (info.openers.length !== 3) problems.push(`expected 3 visible [data-open-lab] openers, got ${info.openers.length}`);
      if (new Set(keys).size !== keys.length) problems.push(`duplicate data-open-lab keys: ${JSON.stringify(keys)}`);
      if (!FEATURED_KEYS.every((key) => keys.includes(key))) problems.push(`missing featured keys: ${JSON.stringify(keys)}`);
      if (keys.join(',') !== FEATURED_KEYS.join(',')) problems.push(`featured DOM order is ${JSON.stringify(keys)}, expected ${FEATURED_KEYS.join(',')}`);
      const rcCount = keys.filter((key) => key === 'rc-lowpass').length;
      if (rcCount !== 1) problems.push(`main RC opener count is ${rcCount}, expected exactly 1`);
      if (info.openers.some((item) => !item.name || !item.rect || item.rect.width <= 0)) problems.push('featured opener missing accessible name or geometry');
      if (info.visibleExperimentCards !== 0 || info.visibleLegacyTabs !== 0) problems.push('collapsed home exposes legacy experiment cards/tabs');
      evidence.homeFeatured = { openers: info.openers, keys, headings: info.headings };
      assert(problems.length === 0, `Featured home contract failed: ${problems.join('; ')}`, evidence.homeFeatured);
      featuredReady = true;
      return { summary: `exactly 3 featured openers in order (${keys.join(', ')}) with one main RC`, openers: info.openers };
    });
    if (featuredEntry.status !== 'pass') featuredReady = false;

    await run.check('integrated.home_rc_preview', async () => {
      const info = await inspectHome(page);
      assert(info, 'Home root missing for RC preview check');
      const candidates = info.graphics.filter((graphic) => graphic.rect.width >= 240 && graphic.rect.height >= 100);
      const live = candidates.find((graphic) => (graphic.tag === 'svg' && graphic.nonEmptyPaths >= 2) || (graphic.tag === 'canvas' && graphic.distinctPixels >= 6));
      assert(live, 'Home lacks a wide non-empty oscilloscope/waveform preview graphic for the seeded RC invitation', { graphics: info.graphics });
      const hasOrange = live.colors ? live.colors.some((color) => color === 'rgb(255, 120, 71)' || /#ff7847/i.test(color)) : true;
      const hasInput = live.colors ? live.colors.some((color) => color === 'rgb(216, 220, 226)' || color === 'rgb(204, 208, 213)' || /#d8dce2|#ccd0d5/i.test(color)) : true;
      assert(hasOrange || live.tag === 'canvas', 'Home RC preview has no trace-orange output waveform token', { graphic: live });
      assert(hasInput || live.tag === 'canvas', 'Home RC preview has no light input waveform token', { graphic: live });
      evidence.homePreview = live;
      return { summary: `home RC preview graphic ${live.tag} ${Math.round(live.rect.width)}x${Math.round(live.rect.height)} with waveform content`, graphic: live };
    });

    await run.check('integrated.home_other_labs', async () => {
      const control = await otherLabsControlInfo(page);
      assert(control, 'Secondary [data-s1="other-labs"] hook is missing from home');
      assert(control.controlTag, 'Other labs hook has no activatable control');
      const before = await legacyInteractiveReport(page);
      assert(before.cards === 0 && before.onclicks === 0, `Legacy labs are not collapsed initially: ${JSON.stringify(before).slice(0, 200)}`);
      const baselineKeys = before.candidates.map((item) => item.key);
      const baselineCount = before.count;
      await clickOtherLabs(page);
      await waitUntil(async () => (await legacyInteractiveReport(page)).count > baselineCount, 4000, 'other labs expansion', 80);
      await sleep(150);
      const expanded = await legacyInteractiveReport(page);
      const expected = ctx.expectedLegacyCount;
      const added = expanded.count - baselineCount;
      assert(added >= expected, `Expanded other labs reveal ${added} new interactive entries, expected at least ${expected} seeded legacy entries`, { expanded, before, expected });
      assert(added <= expected + 8, `Expanded other labs reveal too many unrelated controls (${added}); expected about ${expected}`, { expanded, before, expected });
      // A secondary library view may replace and hide the featured home, in
      // which case its opener is legitimately not visible (0). Duplication is
      // still rejected: the RC opener must never appear more than once, and
      // the DOM must keep exactly one featured RC opener.
      const otherState = await page.evaluate(() => {
        const visible = (el) => {
          const rect = el.getBoundingClientRect();
          const style = getComputedStyle(el);
          return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && !el.closest('[hidden]');
        };
        const home = document.querySelector('[data-s1="home"]');
        const other = document.querySelector('[data-s1="other-labs-view"]');
        return {
          homeHidden: Boolean(home && home.hidden),
          otherVisible: Boolean(other && visible(other)),
          rcOpenersDom: document.querySelectorAll('[data-open-lab="rc-lowpass"]').length,
          rcOpenersVisible: [...document.querySelectorAll('[data-open-lab="rc-lowpass"]')].filter(visible).length,
          featuredVisible: [...document.querySelectorAll('[data-open-lab]')].filter(visible).length,
        };
      });
      const featuredStill = await countVisible(page, '[data-open-lab="rc-lowpass"]');
      assert(otherState.rcOpenersDom === 1, `Featured RC opener duplicated in DOM after expanding other labs (${otherState.rcOpenersDom})`);
      assert(featuredStill <= 1, `Main RC opener duplicated after expanding other labs (${featuredStill})`);
      const replacedHome = otherState.homeHidden && otherState.otherVisible;
      assert(featuredStill === (replacedHome ? 0 : 1), `Unexpected featured RC opener visibility after expanding other labs: ${JSON.stringify(otherState)}`);
      assert(otherState.otherVisible, 'Other labs view is not visible after expansion');
      assert(otherState.featuredVisible <= 1, `Featured openers duplicated while other labs are open (${otherState.featuredVisible})`);
      // Negative control for the #main-scoped visible inventory: an injected
      // hidden control must never be counted as a legacy entry.
      await page.evaluate(() => {
        const hidden = document.createElement('button');
        hidden.type = 'button';
        hidden.id = 's1-qa-hidden-control';
        hidden.textContent = 'Hidden control';
        hidden.style.display = 'none';
        hidden.addEventListener('click', () => {});
        document.getElementById('main').appendChild(hidden);
      });
      const withHiddenControl = await legacyInteractiveReport(page);
      await page.evaluate(() => { const hidden = document.getElementById('s1-qa-hidden-control'); if (hidden) hidden.remove(); });
      assert(withHiddenControl.count === expanded.count && withHiddenControl.cards === expanded.cards,
        `Hidden control leaked into #main-scoped legacy inventory: ${JSON.stringify({ expanded: expanded.count, withHidden: withHiddenControl.count })}`);
      await recordShot(ctx, page, 'integrated-other-labs-1366.png');
      const clicked = await clickLegacyFirstEntry(page, baselineKeys);
      assert(clicked, 'Could not activate a legacy lab entry from other labs');
      await page.waitForSelector('.tabs', { state: 'visible', timeout: 12000 });
      await sleep(150);
      const legacyTabs = await page.locator('.tabs button').allTextContents();
      assert(legacyTabs.length >= 6, `Legacy bench from other labs lacks original tabs (${legacyTabs.length})`);
      assert(!(await isVisible(page, '[data-s1="workspace"]')), 'Selecting a legacy lab unexpectedly mounted the RC workspace');
      await legacyBackToHome(page, ctx);
      await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 8000 });
      const afterReturn = await countVisible(page, '[data-open-lab]');
      assert(afterReturn === 3, `Returning from legacy lab did not restore three featured entries (${afterReturn})`);
      const currentControl = await otherLabsControlInfo(page);
      let collapsed = await legacyInteractiveReport(page);
      if (collapsed.count > baselineCount) {
        await clickOtherLabs(page);
        await waitUntil(async () => (await legacyInteractiveReport(page)).count <= baselineCount, 3000, 'other labs collapse', 80);
        collapsed = await legacyInteractiveReport(page);
      }
      assert(collapsed.count <= baselineCount, `Other labs did not collapse back after second activation (${collapsed.count} controls visible vs baseline ${baselineCount})`);
      // Real reopen/close cycle on the refreshed home: expansion must reveal
      // library controls again and the close action must restore the quiet
      // featured home (inline toggle or the secondary view's back control).
      await clickOtherLabs(page);
      await waitUntil(async () => (await legacyInteractiveReport(page)).count > baselineCount, 4000, 'other labs reopen', 80);
      await sleep(140);
      await clickOtherLabs(page);
      await waitUntil(async () => (await legacyInteractiveReport(page)).count <= baselineCount && await isVisible(page, '[data-s1="home"]'), 4000, 'other labs close', 80);
      await sleep(120);
      collapsed = await legacyInteractiveReport(page);
      const afterClose = await page.evaluate(() => ({
        homeVisible: Boolean(document.querySelector('[data-s1="home"]') && !document.querySelector('[data-s1="home"]').hidden),
        openers: [...document.querySelectorAll('[data-open-lab]')].filter((el) => {
          const rect = el.getBoundingClientRect();
          const style = getComputedStyle(el);
          return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && !el.closest('[hidden]');
        }).length,
        rcDomCount: document.querySelectorAll('[data-open-lab="rc-lowpass"]').length,
      }));
      assert(collapsed.count <= baselineCount && afterClose.homeVisible && afterClose.openers === 3 && afterClose.rcDomCount === 1, `Other labs close did not restore quiet featured home: ${JSON.stringify({ collapsed: collapsed.count, afterClose })}`);
      evidence.otherLabs = { control, before, expandedCount: expanded.count, added, expected, legacyTabs, afterReturn, collapsedCount: collapsed.count, currentControl, otherState, afterClose, negativeControlHiddenIgnored: true };
      return { summary: `expandable other labs reveals ${added} legacy entries, opens classic bench, returns and closes back to featured home`, expandedCount: expanded.count, added, expected };
    });

    await run.check('integrated.school_activities_cycle', async () => {
      const cycle = [];
      for (const key of ['diode-halfwave', 'bjt-bias']) {
        const item = ctx.featuredItems.find((entry) => entry.showcase_key === key);
        assert(item, `No featured catalog item for ${key}`);
        await ensureHome(page, ctx);
        const opener = page.locator(`[data-open-lab="${key}"]`).first();
        assert(await opener.count() && await opener.isVisible().catch(() => false), `Opener for ${key} is not visible`);
        const startDetail = ctx.network.length;
        await opener.click();
        await page.waitForSelector('.tabs', { state: 'visible', timeout: 12000 });
        await waitUntil(() => ctx.network.slice(startDetail).some((entry) => entry.method === 'GET' && entry.path === `/api/labs/${item.id}/` && entry.status === 200), 5000, `${key} classic detail request`, 60);
        const tabs = await page.locator('.tabs button').allTextContents();
        assert(tabs.length >= 6, `${key} classic bench lacks student tabs (${tabs.length})`);
        assert(!(await isVisible(page, '[data-s1="workspace"]')), `${key} unexpectedly opened the RC workspace instead of the existing bench`);
        const heading = (await page.locator('#main h1').first().textContent() || '').trim();
        assert(heading.length > 2, `${key} classic bench heading is empty`);
        await legacyBackToHome(page, ctx);
        const openers = await countVisible(page, '[data-open-lab]');
        assert(openers === 3, `After returning from ${key}, featured home shows ${openers} openers`);
        const rcCount = await countVisible(page, '[data-open-lab="rc-lowpass"]');
        assert(rcCount === 1, `Main RC opener count changed after ${key} cycle`);
        cycle.push({ key, id: item.id, tabs: tabs.length, headingLength: heading.length, backHomeOpeners: openers });
      }
      evidence.schoolCycle = cycle;
      return { summary: 'both school activities open their existing bench with real detail requests and return to featured home', cycle };
    });

    const shellOpen = await (async () => {
      try {
        await ensureHome(page, ctx);
        return await openWorkspace(page, ctx);
      } catch (error) {
        return { error: redactString(error.message || String(error), ctx.secrets) };
      }
    })();
    await run.check('integrated.rc_shell_controls', async () => {
      assert(!shellOpen.error, `Could not open RC workspace: ${shellOpen.error}`);
      const controls = await page.evaluate(() => {
        const requiredVisible = ['workspace', 'r', 'hz', 'reading', 'check', 'reset', 'classic', 'home-link', 'result', 'instruments', 'scope'];
        const visible = (el) => {
          if (!el) return false;
          const rect = el.getBoundingClientRect();
          const style = getComputedStyle(el);
          const name = (el.getAttribute('aria-label') || el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
          return { exists: true, visible: rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && !el.closest('[hidden]'), name, tag: el.tagName.toLowerCase() };
        };
        const info = {};
        for (const key of requiredVisible) info[key] = visible(document.querySelector(`[data-s1="${key}"]`));
        info.save = visible(document.querySelector('[data-s1="save"]'));
        info.workspaceCount = document.querySelectorAll('[data-s1="workspace"]').length;
        info.instrumentsCount = document.querySelectorAll('[data-s1="instruments"]').length;
        info.scopeCount = document.querySelectorAll('[data-s1="scope"]').length;
        info.inMain = Boolean(document.getElementById('main')?.contains(document.querySelector('[data-s1="workspace"]')));
        info.legacyTabsVisible = [...document.querySelectorAll('.tabs')].filter((el) => {
          const rect = el.getBoundingClientRect();
          return rect.width > 0 && rect.height > 0 && getComputedStyle(el).display !== 'none';
        }).length;
        info.rValue = document.querySelector('[data-s1="r"]')?.value ?? null;
        info.hzValue = document.querySelector('[data-s1="hz"]')?.value ?? null;
        info.readingValue = document.querySelector('[data-s1="reading"]')?.value ?? null;
        info.readingPlaceholder = document.querySelector('[data-s1="reading"]')?.getAttribute('placeholder') || '';
        info.probeIn = document.querySelector('[data-probe="in"]')?.getAttribute('aria-pressed') ?? null;
        info.probeOut = document.querySelector('[data-probe="out"]')?.getAttribute('aria-pressed') ?? null;
        info.heading = (document.querySelector('[data-s1="workspace"] h1')?.innerText || '').trim();
        info.workspaceText = (document.querySelector('[data-s1="workspace"]')?.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 300);
        return info;
      });
      evidence.shellControls = controls;
      const missing = ['workspace', 'r', 'hz', 'reading', 'check', 'reset', 'classic', 'home-link', 'result', 'instruments', 'scope']
        .filter((key) => !controls[key] || !controls[key].visible);
      const probeInfo = await page.evaluate(() => ({
        inExists: Boolean(document.querySelector('[data-probe="in"]')),
        outExists: Boolean(document.querySelector('[data-probe="out"]')),
        inVisible: Boolean(document.querySelector('[data-probe="in"]')?.getBoundingClientRect().width > 0),
        outVisible: Boolean(document.querySelector('[data-probe="out"]')?.getBoundingClientRect().width > 0),
      }));
      for (const name of ['in', 'out']) {
        if (!probeInfo[`${name}Exists`] || !probeInfo[`${name}Visible`]) missing.push(`probe-${name}`);
      }
      assert(missing.length === 0, `Workspace is missing mandatory visible controls: ${missing.join(', ')}`, { missing, controls });
      assert(controls.workspaceCount === 1 && controls.instrumentsCount === 1 && controls.scopeCount === 1 && controls.inMain, 'Workspace/instruments/scope must mount once inside #main', controls);
      assert(controls.legacyTabsVisible === 0, 'Legacy tab strip is still visible inside the new workspace shell');
      assert(parseFloat(controls.rValue) === 1000 && parseFloat(controls.hzValue) === 1000, `Initial R/f inputs are not 1000/1000: ${controls.rValue}/${controls.hzValue}`);
      assert(controls.probeOut === 'true' && controls.probeIn === 'false', `Initial probe state should be OUT pressed: in=${controls.probeIn} out=${controls.probeOut}`);
      assert(!controls.readingValue, `Reading input should be empty before entry, got ${controls.readingValue}`);
      assert(!/1\.69|1\.7|answer/i.test(controls.readingPlaceholder), `Reading placeholder reveals the answer: ${controls.readingPlaceholder}`);
      // Save is the state-specific primary action: the product may omit it
      // until a verified nominal reading exists, or expose it hidden/disabled.
      // Either way it must not be actionable before entry, and must never be
      // duplicated in the DOM.
      const shellSaveCount = await page.evaluate(() => document.querySelectorAll('[data-s1="save"]').length);
      assert(shellSaveCount <= 1, `Expected at most one [data-s1="save"] control before entry, found ${shellSaveCount}`);
      const shellSave = await saveInfo(page);
      assert(shellSave.blocked, `Save action is actionable before a verified nominal reading: ${JSON.stringify(shellSave)}`);
      assert(controls.heading.length > 2, 'Workspace task heading is empty');
      assert(/rc|low-pass|filter/i.test(`${controls.heading} ${controls.workspaceText}`), 'Workspace copy does not identify the RC low-pass task');
      await recordShot(ctx, page, 'integrated-workspace-neutral-1366.png');
      workspaceReady = true;
      return { summary: 'workspace shell and all mandatory hooks are present and nominal', controls };
    });

    if (!workspaceReady) {
      for (const id of INTEGRATED_SHELL_DEPENDENT) run.block(id, 'RC workspace mandatory controls unavailable');
    } else {
      const initialPreview = shellOpen.entry;
      await run.check('integrated.initial_preview_http', async () => {
        assert(initialPreview, 'Opening RC did not auto-preview the nominal setting');
        await validatePreviewEntry(ctx, tools, initialPreview, 'initial nominal preview', {
          resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null,
        });
        const body = parsePreviewBody(initialPreview);
        const request = normalizePreviewRequest(body);
        const response = initialPreview.responseJson;
        const ref = rcReference(1000, 1000);
        assert(isClose(response.output_vpp, ref.output_vpp, 1e-3, 1e-4), `Nominal output_vpp ${response.output_vpp} != analytic ${ref.output_vpp}`);
        assert(response.verdict === 'preview', `Nominal preview verdict is ${response.verdict}`);
        assert(response.suggested_hz === null, 'Nominal preview should not suggest another frequency');
        assert(response.drive.length >= 128 && response.wave.length >= 128, 'Preview arrays shorter than 128 samples');
        // Compare the browser response with a direct independent request to the same real server.
        const direct = await apiRequest(ctx, ctx.studentToken, 'POST', `/api/labs/${ctx.rcId}/rc-preview/`, { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null });
        assert(direct.status === 200 && direct.json, `Direct preview request failed HTTP ${direct.status}`);
        for (const field of ['output_vpp', 'rms_v', 'gain_db', 'phase_deg', 'cutoff_hz']) {
          assert(isClose(direct.json[field], response[field], 1e-9, 1e-9), `Browser preview ${field} differs from direct Django HTTP response (${response[field]} vs ${direct.json[field]})`);
        }
        assert(direct.json.drive.length === response.drive.length && direct.json.wave.length === response.wave.length, 'Browser preview arrays differ from direct Django HTTP arrays');
        const uiVerdict = await observeVerdict(page, ctx, initialPreview, 'initial preview');
        evidence.initialPreview = { status: initialPreview.status, latencyMs: initialPreview.totalMs, request, output_vpp: response.output_vpp, rms_v: response.rms_v, gain_db: response.gain_db, phase_deg: response.phase_deg, cutoff_hz: response.cutoff_hz, suggested_hz: response.suggested_hz, verdict: response.verdict, arrays: { drive: response.drive.length, wave: response.wave.length }, uiVerdict };
        previewWorking = true;
        return { summary: `real Django preview HTTP 200 in ${initialPreview.totalMs} ms; value matches JS+Python math and direct server response`, latencyMs: initialPreview.totalMs, output_vpp: response.output_vpp, uiVerdict };
      });

      await run.check('integrated.initial_neutral_state', async () => {
        const info = await getResultInfo(page);
        assert(info, '[data-s1="result"] missing in workspace');
        assert(info.verdict === 'preview', `Initial data-verdict should be preview, got ${info.verdict}`);
        assert(info.text.length > 5, 'Initial result/guidance text is empty');
        assert(info.green.length === 0, 'Initial neutral guidance unexpectedly uses agreement green', { green: info.green, colors: info.colors });
        assert(info.live, 'Result/guidance feedback has no aria-live or status/alert role');
        const reading = await page.evaluate(() => {
          const input = document.querySelector('[data-s1="reading"]');
          return { value: input ? input.value : null, placeholder: input ? input.getAttribute('placeholder') || '' : null };
        });
        assert(!reading.value, `Reading value prefilled before entry: ${reading.value}`);
        assert(!/1\.69|1\.7|volt/i.test(reading.placeholder), `Neutral placeholder leaks the expected reading: ${reading.placeholder}`);
        const temp = await tempStateInfo(page);
        assert(temp, 'Workspace temporary/nominal state indicator unavailable');
        ctx.nominalIndicators = temp.indicators.map((item) => item.key);
        ctx.nominalIndicatorKeys = temp.indicators.map((item) => item.key);
        ctx.nominalTempTemporary = Boolean(temp.temporary);
        const save = await saveInfo(page);
        assert(save.blocked, `Save action should not be available before a verified nominal reading: ${JSON.stringify(save)}`);
        const snap = helperDbSnapshot(ctx, tools, 'student', ctx.rcId);
        ctx.dbSnapshots.initial = snap;
        assert(snap.measurement_count === 0, `Fresh workspace already contains ${snap.measurement_count} measurements`);
        evidence.initialNeutral = { result: info, reading, temp, save, db: snap };
        return { summary: 'neutral guidance, no answer placeholder, no save, zero database measurements', verdict: info.verdict, tempIndicators: temp.indicators.length };
      });

      await run.check('integrated.design_palette', async () => {
        const tokens = await readDesignTokens(page);
        const tokenProblems = [];
        for (const [key, expected] of Object.entries(DESIGN_TOKENS)) {
          const values = (tokens[key] || []).map((value) => value.toLowerCase());
          if (!values.includes(expected)) tokenProblems.push(`${key}: expected ${expected}, got ${JSON.stringify(values)}`);
        }
        const offenders = await scanOldPalette(page, ['#header', '[data-s1="home"]', '[data-s1="workspace"]', '[data-s1="instruments"]']);
        assert(tokenProblems.length === 0, `Design v2 palette tokens missing or wrong: ${tokenProblems.join('; ')}`, { tokens, tokenProblems });
        assert(offenders.length === 0, `Retired teal palette colors are still used in new UI: ${offenders.map((item) => `${item.prop}=${item.value} on ${item.tag}`).join('; ')}`, { offenders });
        evidence.palette = { tokens, oldTealOffenders: offenders };
        return { summary: 'all eight design v2 tokens defined; no retired teal palette colors in new UI', tokens };
      });

      await run.check('integrated.scope_instrument', async () => {
        const info = await inspectScope(page);
        assert(info, '[data-s1="instruments"] or [data-s1="scope"] missing');
        const { instRect, scopeRect, schematicRect } = info;
        assert(instRect && scopeRect && instRect.height >= 280 && instRect.height <= 395, `Desktop instrument height ${instRect && instRect.height} outside target 300-365px range (with tolerance 280-395)`, { instRect });
        assert(scopeRect.left >= instRect.left + instRect.width * 0.25 && scopeRect.left <= instRect.left + instRect.width * 0.45, `Scope pane left offset ${(scopeRect.left - instRect.left).toFixed(1)}px is not ~1/3 of instrument width ${instRect.width}`, { instRect, scopeRect });
        assert(scopeRect.width >= instRect.width * 0.5 && scopeRect.right <= instRect.right + 1.5, 'Scope pane does not occupy the right ~2/3 of the instrument', { instRect, scopeRect });
        assert(schematicRect && schematicRect.left >= instRect.left - 2 && schematicRect.right <= scopeRect.left + 2, 'Schematic is not positioned in the left pane', { instRect, scopeRect, schematicRect });
        const traces = info.svgTraces;
        const outTrace = traces.find((item) => item.stroke === 'rgb(255, 120, 71)');
        const inTrace = traces.find((item) => item.stroke === 'rgb(216, 220, 226)');
        if (traces.length || !info.canvases.length) {
          assert(outTrace, 'Scope lacks an orange (#ff7847) output trace', { traces });
          assert(inTrace, 'Scope lacks a gray (#d8dce2) input trace', { traces });
          assert(outTrace.dash === 'none' || !outTrace.dash, `Output trace must be solid, got dash ${outTrace.dash}`);
          assert(inTrace.dash && inTrace.dash !== 'none' && !/^0(px)?/.test(inTrace.dash), `Input trace must be dashed, got ${inTrace.dash}`);
        } else {
          assert(info.canvases[0].distinct >= 4 && info.canvases[0].orange > 0 && info.canvases[0].light > 0, 'Canvas scope lacks non-empty orange/input trace pixels', { canvases: info.canvases });
        }
        assert(info.probes.in && info.probes.out, 'Probe controls [data-probe] missing');
        assert(info.probes.in.tag === 'button' && info.probes.out.tag === 'button', `Probe controls must be real buttons, got ${info.probes.in.tag}/${info.probes.out.tag}`);
        assert(info.probes.in.role === 'button' && info.probes.out.role === 'button', 'Probe controls lack role=button');
        const names = `${info.probes.in.label} ${info.probes.out.label}`;
        assert(/in/i.test(info.probes.in.label) && /out/i.test(info.probes.out.label), `Probe accessible labels are unclear: ${names}`);
        const labels = info.textSample;
        assert(/1\s*k|1000/i.test(labels) && /100\s*nf|100n/i.test(labels), 'Schematic labels do not show R1=1 kΩ and C1=100 nF', { labels });
        assert(/OUT/i.test(labels) && /\bIN\b/i.test(labels), 'Schematic labels do not show IN/OUT nodes');
        const smallAxis = info.svgTexts.filter((item) => item.fontSize > 0 && item.fontSize < 11.99);
        assert(smallAxis.length === 0, `Scope/instrument axis text below 12px: ${smallAxis.map((item) => `${item.text}@${item.fontSize}`).join(', ')}`);
        evidence.instrument = { instRect, scopeRect, schematicRect, traces, probes: info.probes, svgTexts: info.svgTexts.slice(0, 16), canvases: info.canvases };
        return { summary: `desktop instrument ${Math.round(instRect.width)}x${Math.round(instRect.height)} with ~${Math.round((scopeRect.width / instRect.width) * 100)}% scope pane and dashed/solid traces`, traces: traces.length };
      });

      await run.check('integrated.node_switching', async () => {
        const before = await traceEmphasis(page);
        assert(before && before.input && before.output, 'Could not identify input/output traces before probe switching');
        assert(before.probeOut.pressed === 'true' && before.probeIn.pressed === 'false', 'Initial probe state is not OUT');
        const previewCountStart = ctx.previewLog.length;
        const measureCountStart = ctx.measureLog.length;
        const resultBefore = await getResultInfo(page);
        await clickProbe(page, 'in');
        await waitUntil(() => page.evaluate(() => document.querySelector('[data-probe="in"]')?.getAttribute('aria-pressed') === 'true'), 2500, 'IN probe pressed', 40);
        await sleep(220);
        const afterIn = await traceEmphasis(page);
        assert(afterIn.probeIn.pressed === 'true' && afterIn.probeOut.pressed === 'false', 'Probe aria-pressed did not switch to IN');
        const emphasisChanged = (a) => JSON.stringify(a) !== JSON.stringify(before);
        const inChangedAfterIn = JSON.stringify(afterIn.input) !== JSON.stringify(before.input) || JSON.stringify(afterIn.output) !== JSON.stringify(before.output);
        assert(inChangedAfterIn, 'Switching to IN did not change trace emphasis styles/attributes', { before, afterIn });
        const resultAfter = await getResultInfo(page);
        assert(resultAfter.verdict === resultBefore.verdict && resultAfter.text === resultBefore.text, 'Probe switching changed the result verdict/guidance');
        // Keyboard activation must toggle OUT again and preserve OUT as the task target.
        await page.locator('[data-probe="out"]').focus();
        await page.keyboard.press('Enter');
        await waitUntil(() => page.evaluate(() => document.querySelector('[data-probe="out"]')?.getAttribute('aria-pressed') === 'true'), 2500, 'OUT probe pressed via keyboard', 40);
        await sleep(220);
        const afterOut = await traceEmphasis(page);
        assert(afterOut.probeOut.pressed === 'true' && afterOut.probeIn.pressed === 'false', 'Keyboard activation did not restore OUT probe');
        const focusInfo = await page.evaluate(() => {
          const el = document.activeElement;
          return { isProbeOut: el === document.querySelector('[data-probe="out"]'), tag: el ? el.tagName.toLowerCase() : '' };
        });
        assert(focusInfo.isProbeOut, `OUT probe lost keyboard focus after activation (${focusInfo.tag})`);
        assert(JSON.stringify(afterOut.input) !== JSON.stringify(afterIn.input) || JSON.stringify(afterOut.output) !== JSON.stringify(afterIn.output), 'Switching back to OUT did not restore trace emphasis');
        await sleep(150);
        assert(ctx.previewLog.length === previewCountStart, 'Probe switching unexpectedly issued a preview request');
        assert(ctx.measureLog.length === measureCountStart, 'Probe switching unexpectedly wrote a measurement');
        const taskOut = await page.evaluate(() => {
          const ws = document.querySelector('[data-s1="workspace"]');
          const text = (ws.innerText || '').replace(/\s+/g, ' ');
          return { mentionsOut: /\bOUT\b/.test(text), readingEmpty: !document.querySelector('[data-s1="reading"]').value };
        });
        assert(taskOut.mentionsOut && taskOut.readingEmpty, 'Probe switching lost the OUT task target or prefilled a reading');
        evidence.nodeSwitching = { before, afterIn, afterOut, focusInfo };
        return { summary: 'IN/OUT probe switching updates only trace emphasis with aria-pressed and keyboard support; OUT remains target', focusInfo };
      });

      await run.check('integrated.preview_sequence_100hz', async () => {
        await page.locator('[data-s1="reset"]').click();
        await sleep(320);
        const resetValues = await page.evaluate(() => ({ r: document.querySelector('[data-s1="r"]').value, hz: document.querySelector('[data-s1="hz"]').value }));
        assert(Math.abs(Number(resetValues.r) - 1000) <= 1e-6 && Math.abs(Number(resetValues.hz) - 1000) <= 1e-6, `Precondition reset did not settle at nominal: ${JSON.stringify(resetValues)}`);
        const change = await setNumericField(page, ctx, '[data-s1="hz"]', 100, { resistance_ohm: 1000, frequency_hz: 100 }, 'enter');
        await validatePreviewEntry(ctx, tools, change.entry, '100 Hz preview', { resistance_ohm: 1000, frequency_hz: 100, reading_vpp: null });
        const response = change.entry.responseJson;
        assert(response.suggested_hz === 1000, `100 Hz ambiguous bands should suggest 1000 Hz, got ${response.suggested_hz}`);
        assert(response.verdict === 'preview', `100 Hz auto preview verdict is ${response.verdict}`);
        await observeVerdict(page, ctx, change.entry, '100 Hz preview');
        const focusAfterChange = await page.evaluate(() => document.activeElement === document.querySelector('[data-s1="hz"]'));
        assert(focusAfterChange, 'Frequency input lost focus after Enter commit/auto preview');
        const next = await page.evaluate(() => {
          const el = document.querySelector('[data-s1="next-frequency"]');
          if (!el) return null;
          const visible = el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0 && getComputedStyle(el).display !== 'none';
          return { exists: true, visible, text: (el.innerText || el.textContent || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim() };
        });
        assert(next && next.visible && /1000|1\s*khz/i.test(next.text), `Suggestion control missing or does not offer 1000 Hz: ${JSON.stringify(next)}`);
        const tempBefore = await tempStateInfo(page);
        const save = await saveInfo(page);
        assert(save.blocked, `Save is actionable for non-nominal 100 Hz setting: ${JSON.stringify(save)}`);
        assert(ctx.measureLog.length === 0, 'Changing frequency unexpectedly wrote a measurement');
        const check = await checkReading(page, ctx, 2.0, { resistance_ohm: 1000, frequency_hz: 100 }, 'enter');
        await validatePreviewEntry(ctx, tools, check.entry, '100 Hz 2.00 Vpp ambiguous check', { resistance_ohm: 1000, frequency_hz: 100, reading_vpp: 2.0 });
        assert(check.entry.responseJson.verdict === 'inconclusive', `100 Hz 2.00 Vpp verdict is ${check.entry.responseJson.verdict}, expected inconclusive`);
        assert(check.entry.responseJson.suggested_hz === 1000, 'Ambiguous check should still suggest 1000 Hz');
        await observeVerdict(page, ctx, check.entry, '100 Hz 2.00 Vpp ambiguous');
        const temp = await tempStateInfo(page);
        assert(temp && hasTemporaryMarker(ctx, temp), 'Non-nominal check lacks a clear temporary/session-local indicator', { temp, tempBefore, nominalIndicators: ctx.nominalIndicators });
        const result = await getResultInfo(page);
        assert(/both|ambig|overlap|two|input.*output|output.*input/i.test(result.text), `Ambiguous feedback copy is not plain language: ${result.text}`);
        assert(result.amber.length > 0, 'Ambiguous feedback lacks calm amber styling', { colors: result.colors });
        assert(result.green.length === 0, 'Ambiguous feedback incorrectly uses agreement green', { green: result.green });
        const readingFocus = await page.evaluate(() => document.activeElement === document.querySelector('[data-s1="reading"]'));
        assert(readingFocus, 'Reading input lost focus after Enter check');
        await recordShot(ctx, page, 'integrated-ambiguous-1366.png');
        assert(ctx.measureLog.length === 0, 'Temporary 100 Hz check wrote a measurement');
        evidence.sequence100 = { change: change.entry.responseJson, check: check.entry.responseJson, next, temp, save, result: { verdict: result.verdict, text: result.text, amber: result.amber, green: result.green } };
        return { summary: '100 Hz / 2.00 Vpp → inconclusive with amber feedback and 1000 Hz follow-up, no write', verdict: 'inconclusive', next: next.text };
      });

      await run.check('integrated.preview_sequence_possible_input', async () => {
        const nextLoc = page.locator('[data-s1="next-frequency"]').first();
        assert(await nextLoc.count() && await nextLoc.isVisible().catch(() => false), 'Suggested frequency control is not visible');
        const start = ctx.previewLog.length;
        await nextLoc.focus();
        await page.keyboard.press('Enter');
        const changeEntry = await waitForPreviewEntry(ctx, start, (body) => body.resistance_ohm === 1000 && body.frequency_hz === 1000 && (body.reading_vpp ?? null) === null, 6000);
        await validatePreviewEntry(ctx, tools, changeEntry, 'suggested 1000 Hz preview', { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null });
        const hzValue = await page.locator('[data-s1="hz"]').inputValue();
        assert(Math.abs(Number(hzValue) - 1000) <= 1e-6, `Suggestion did not update frequency input to 1000, got ${hzValue}`);
        await waitUntil(async () => !(await isVisible(page, '[data-s1="next-frequency"]')), 2500, 'next-frequency hidden after suggestion applied', 50);
        const check = await checkReading(page, ctx, 2.0, { resistance_ohm: 1000, frequency_hz: 1000 }, 'enter');
        await validatePreviewEntry(ctx, tools, check.entry, '1 kHz 2.00 Vpp input check', { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: 2.0 });
        assert(check.entry.responseJson.verdict === 'possible_input', `1 kHz 2.00 Vpp verdict is ${check.entry.responseJson.verdict}`);
        await observeVerdict(page, ctx, check.entry, '1 kHz 2.00 Vpp possible input');
        const result = await getResultInfo(page);
        assert(/\binput\b/i.test(result.text) || /\bIN\b/.test(result.text), `possible_input feedback does not mention input/IN: ${result.text}`);
        assert(ctx.measureLog.length === 0, 'possible_input temporary check wrote a measurement');
        evidence.sequenceInput = { preview: changeEntry.responseJson, check: check.entry.responseJson, result: { verdict: result.verdict, text: result.text }, hzValue };
        return { summary: 'next-frequency moves to 1000 Hz; 2.00 Vpp → possible_input with no write', verdict: 'possible_input' };
      });

      await run.check('integrated.preview_sequence_consistent', async () => {
        const check = await checkReading(page, ctx, 1.69, { resistance_ohm: 1000, frequency_hz: 1000 }, 'enter');
        await validatePreviewEntry(ctx, tools, check.entry, '1 kHz 1.69 Vpp consistent check', { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: 1.69 });
        assert(check.entry.responseJson.verdict === 'consistent', `1.69 verdict is ${check.entry.responseJson.verdict}`);
        await observeVerdict(page, ctx, check.entry, '1 kHz 1.69 Vpp consistent');
        const result = await getResultInfo(page);
        assert(result.green.length > 0, 'Consistent feedback lacks green agreement styling', { colors: result.colors, green: result.green });
        assert(result.amber.length === 0, 'Consistent feedback still uses ambiguity amber', { amber: result.amber });
        const save = await saveInfo(page);
        assert(save.exists && save.visible && !save.disabled, `Nominal consistent reading does not expose enabled save action: ${JSON.stringify(save)}`);
        const focus = await page.evaluate(() => document.activeElement === document.querySelector('[data-s1="reading"]'));
        assert(focus, 'Reading input lost focus after consistent Enter check');
        assert(ctx.measureLog.length === 0, 'Consistent check wrote before explicit save');
        evidence.sequenceConsistent = { check: check.entry.responseJson, result: { verdict: result.verdict, text: result.text, green: result.green }, save, focus };
        return { summary: '1.69 Vpp → consistent with green feedback, reading keeps focus, explicit save enabled', verdict: 'consistent', save: save.name };
      });

      await run.check('integrated.preview_sequence_mismatch', async () => {
        const check = await checkReading(page, ctx, 0.50, { resistance_ohm: 1000, frequency_hz: 1000 }, 'click');
        await validatePreviewEntry(ctx, tools, check.entry, '1 kHz 0.50 Vpp mismatch check', { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: 0.5 });
        assert(check.entry.responseJson.verdict === 'mismatch', `0.50 verdict is ${check.entry.responseJson.verdict}`);
        await observeVerdict(page, ctx, check.entry, '1 kHz 0.50 Vpp mismatch');
        const result = await getResultInfo(page);
        assert(/outside|neither|mismatch|check|not match|ranges/i.test(result.text), `Mismatch feedback copy is unclear: ${result.text}`);
        assert(result.green.length === 0, 'Mismatch feedback incorrectly uses agreement green', { green: result.green });
        assert(ctx.measureLog.length === 0, 'Mismatch temporary check wrote a measurement');
        const focusInfo = await page.evaluate(() => ({ tag: document.activeElement ? document.activeElement.tagName.toLowerCase() : '', s1: document.activeElement ? document.activeElement.getAttribute('data-s1') : '' }));
        evidence.sequenceMismatch = { check: check.entry.responseJson, result: { verdict: result.verdict, text: result.text, green: result.green }, focusInfo, action: 'click' };
        return { summary: '0.50 Vpp → mismatch via real Check button click with no write', verdict: 'mismatch', action: 'click' };
      });

      await run.check('integrated.alternative_4700_100', async () => {
        const rEntry = await setNumericField(page, ctx, '[data-s1="r"]', 4700, { resistance_ohm: 4700, frequency_hz: 1000 }, 'change');
        await validatePreviewEntry(ctx, tools, rEntry.entry, '4700/1000 blur commit preview', { resistance_ohm: 4700, frequency_hz: 1000, reading_vpp: null });
        const fEntry = await setNumericField(page, ctx, '[data-s1="hz"]', 100, { resistance_ohm: 4700, frequency_hz: 100 }, 'enter');
        await validatePreviewEntry(ctx, tools, fEntry.entry, '4700/100 preview', { resistance_ohm: 4700, frequency_hz: 100, reading_vpp: null });
        const response = fEntry.entry.responseJson;
        assert(response.suggested_hz === 200, `4700 Ω / 100 Hz should suggest 200 Hz, got ${response.suggested_hz}`);
        await observeVerdict(page, ctx, fEntry.entry, '4700/100 preview');
        const next = await page.evaluate(() => {
          const el = document.querySelector('[data-s1="next-frequency"]');
          if (!el) return null;
          const visible = el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0 && getComputedStyle(el).display !== 'none';
          return { exists: true, visible, text: (el.innerText || el.textContent || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim() };
        });
        assert(next && next.visible && /200\s*hz/i.test(next.text), `200 Hz recommendation control missing/unclear: ${JSON.stringify(next)}`);
        const save = await saveInfo(page);
        assert(save.blocked, 'Save is actionable for temporary 4700 Ω / 100 Hz setting');
        const temp = await tempStateInfo(page);
        assert(hasTemporaryMarker(ctx, temp), 'Temporary marker missing for 4700 Ω / 100 Hz', { temp, nominalIndicators: ctx.nominalIndicators });
        await recordShot(ctx, page, 'integrated-alternative-1366.png');
        const start = ctx.previewLog.length;
        await page.locator('[data-s1="next-frequency"]').first().click();
        const applied = await waitForPreviewEntry(ctx, start, (body) => body.resistance_ohm === 4700 && body.frequency_hz === 200 && (body.reading_vpp ?? null) === null, 6000);
        await validatePreviewEntry(ctx, tools, applied, '4700/200 applied suggestion preview', { resistance_ohm: 4700, frequency_hz: 200, reading_vpp: null });
        const hzValue = await page.locator('[data-s1="hz"]').inputValue();
        assert(Math.abs(Number(hzValue) - 200) <= 1e-6, `4700 Ω suggestion did not set 200 Hz, got ${hzValue}`);
        assert(applied.responseJson.suggested_hz === null, '4700/200 should have no further suggestion');
        await waitUntil(async () => !(await isVisible(page, '[data-s1="next-frequency"]')), 2500, 'next-frequency hidden at 4700/200', 50);
        assert(ctx.measureLog.length === 0, '4700 Ω temporary exploration wrote a measurement');
        evidence.alternative = { preview: response, next, applied: applied.responseJson, hzValue, save, temp };
        return { summary: '4700 Ω / 100 Hz → inconclusive bands recommend 200 Hz; applying moves to 200 Hz with no write', suggested: response.suggested_hz, appliedOutput: applied.responseJson.output_vpp };
      });

      await run.check('integrated.off_grid_setting', async () => {
        const rEntry = await setNumericField(page, ctx, '[data-s1="r"]', 1370, { resistance_ohm: 1370, frequency_hz: 200 }, 'enter');
        await validatePreviewEntry(ctx, tools, rEntry.entry, 'off-grid 1370/200 step', { resistance_ohm: 1370, frequency_hz: 200, reading_vpp: null });
        const fEntry = await setNumericField(page, ctx, '[data-s1="hz"]', 1450, { resistance_ohm: 1370, frequency_hz: 1450 }, 'enter');
        await validatePreviewEntry(ctx, tools, fEntry.entry, 'off-grid 1370/1450 preview', { resistance_ohm: 1370, frequency_hz: 1450, reading_vpp: null });
        const rValue = await page.locator('[data-s1="r"]').inputValue();
        const hzValue = await page.locator('[data-s1="hz"]').inputValue();
        assert(Math.abs(Number(rValue) - 1370) <= 1e-6 && Math.abs(Number(hzValue) - 1450) <= 1e-6, `Off-grid values were snapped: R=${rValue}, f=${hzValue}`);
        const response = fEntry.entry.responseJson;
        assert(isClose(response.output_vpp, 1.2503160076649928, 0.01, 0.005), `Off-grid output_vpp ${response.output_vpp} disagrees with independent sample ~1.2503`);
        await observeVerdict(page, ctx, fEntry.entry, 'off-grid preview');
        const tempBefore = await tempStateInfo(page);
        assert((await saveInfo(page)).blocked, 'Off-grid temporary setting exposes actionable save');
        const check = await checkReading(page, ctx, 1.25, { resistance_ohm: 1370, frequency_hz: 1450 }, 'enter');
        await validatePreviewEntry(ctx, tools, check.entry, 'off-grid 1.25 Vpp check', { resistance_ohm: 1370, frequency_hz: 1450, reading_vpp: 1.25 });
        assert(check.entry.responseJson.verdict === 'consistent', `Off-grid 1.25 Vpp verdict is ${check.entry.responseJson.verdict}`);
        await observeVerdict(page, ctx, check.entry, 'off-grid 1.25 Vpp consistent');
        const temp = await tempStateInfo(page);
        assert(hasTemporaryMarker(ctx, temp), 'Off-grid non-preset check lacks temporary indicator', { temp, tempBefore, nominalIndicators: ctx.nominalIndicators });
        assert((await saveInfo(page)).blocked, 'Off-grid consistent check exposes actionable save even though setting is temporary');
        assert(ctx.measureLog.length === 0, 'Off-grid temp check wrote a measurement');
        evidence.offGrid = { preview: response, check: check.entry.responseJson, rValue, hzValue, temp, tempBefore };
        return { summary: 'off-grid 1370 Ω / 1450 Hz accepted without snapping; 1.25 Vpp consistent but session-local with no write', output_vpp: response.output_vpp };
      });

      await run.check('integrated.reset_nominal', async () => {
        const start = ctx.previewLog.length;
        await page.locator('[data-s1="reset"]').click();
        const entry = await waitForPreviewEntry(ctx, start, (body) => body.resistance_ohm === 1000 && body.frequency_hz === 1000 && (body.reading_vpp ?? null) === null, 6000);
        await validatePreviewEntry(ctx, tools, entry, 'reset nominal preview', { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null });
        await observeVerdict(page, ctx, entry, 'reset nominal preview');
        const state = await page.evaluate(() => {
          const r = document.querySelector('[data-s1="r"]');
          const hz = document.querySelector('[data-s1="hz"]');
          const reading = document.querySelector('[data-s1="reading"]');
          const out = document.querySelector('[data-probe="out"]');
          const inn = document.querySelector('[data-probe="in"]');
          return { r: r.value, hz: hz.value, reading: reading.value, probeOut: out.getAttribute('aria-pressed'), probeIn: inn.getAttribute('aria-pressed'), resultVerdict: document.querySelector('[data-s1="result"]').getAttribute('data-verdict') };
        });
        assert(Math.abs(Number(state.r) - 1000) <= 1e-6 && Math.abs(Number(state.hz) - 1000) <= 1e-6, `Reset did not restore 1000 Ω / 1000 Hz: ${state.r}/${state.hz}`);
        assert(state.probeOut === 'true' && state.probeIn === 'false', `Reset did not restore OUT probe: ${JSON.stringify(state)}`);
        assert(!state.reading, `Reset did not clear the temporary reading input: ${state.reading}`);
        const temp = await tempStateInfo(page);
        const tempOnly = temp.indicators.filter((item) => !ctx.nominalIndicators.includes(item.key) && /temporary|explor|session|not saved|unsaved|dirty/i.test(item.key));
        assert(temp.nominal || tempOnly.length === 0, `Reset still shows temporary state instead of nominal: ${JSON.stringify(temp)}`);
        assert((await saveInfo(page)).blocked, 'Reset neutral state leaves save actionable');
        assert(ctx.measureLog.length === 0, 'Reset wrote a measurement');
        evidence.reset = { preview: entry.responseJson, state, temp };
        return { summary: 'Reset restores 1000 Ω / 1000 Hz, OUT probe and neutral state with real preview and no write', state };
      });

      await run.check('integrated.no_writes_temporary_checks', async () => {
        const snap = helperDbSnapshot(ctx, tools, 'student', ctx.rcId);
        ctx.dbSnapshots.afterTemporary = snap;
        const measures = ctx.measureLog.filter((item) => item.status === 200 || item.done);
        assert(ctx.measureLog.length === 0, `Temporary exploration issued ${ctx.measureLog.length} /measure/ request(s)`, { measureLog: ctx.measureLog.map((item) => item.requestJson) });
        assert(snap.measurement_count === 0, `Isolated database already contains ${snap.measurement_count} measurement(s) before explicit save`, { snap });
        assert(snap.other_measurements === 0, 'Measurements appeared for another session during temporary checks');
        assert(ctx.previewLog.length > 8, `Only ${ctx.previewLog.length} preview requests observed; sequence may not have exercised controls`);
        evidence.noWrites = { measureRequests: ctx.measureLog.length, snapshot: snap, previewRequests: ctx.previewLog.length, validatedSteps: ctx.validatedPreviews.length };
        return { summary: `zero /measure/ writes and zero DB measurements after all temporary checks (${ctx.previewLog.length} real preview requests)`, snapshot: snap };
      });

      await run.check('integrated.http_contract_audit', async () => {
        assert(ctx.previewLog.length >= 8, `Expected multiple real preview requests, saw ${ctx.previewLog.length}`);
        const problems = [];
        for (const entry of ctx.previewLog) {
          await entry.promise;
          if (entry.error || !entry.done) { problems.push(`response incomplete: ${entry.error || entry.path}`); continue; }
          if (entry.status !== 200) { problems.push(`HTTP ${entry.status} ${entry.path}`); continue; }
          let pathname = '';
          try { pathname = new URL(entry.url).pathname; } catch (_) { /* ignore */ }
          if (pathname !== `/api/labs/${ctx.rcId}/rc-preview/`) problems.push(`unexpected preview path ${pathname}`);
          if (!entry.url.startsWith(ctx.baseUrl)) problems.push(`non-local preview URL ${entry.url}`);
          const body = parsePreviewBody(entry);
          if (!body) { problems.push('non-JSON request body'); continue; }
          const bodyIssues = validatePreviewBody(body);
          if (bodyIssues.length) problems.push(`request body: ${bodyIssues.join(', ')}`);
          if (!entry.responseJson) { problems.push('response not JSON'); continue; }
          const issues = validatePreviewPayload(entry.responseJson, normalizePreviewRequest(body));
          if (issues.length) problems.push(`response payload (${body.resistance_ohm}/${body.frequency_hz}/${body.reading_vpp ?? null}): ${issues.join(', ')}`);
        }
        const directPreview = await apiRequest(ctx, ctx.studentToken, 'POST', `/api/labs/${ctx.rcId}/rc-preview/`, { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null });
        assert(directPreview.status === 200, `Practice RC preview endpoint not available to student HTTP: ${directPreview.status}`);
        const methodCounts = {};
        for (const entry of ctx.network) {
          if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(entry.method)) methodCounts[`${entry.method} ${entry.path}`] = (methodCounts[`${entry.method} ${entry.path}`] || 0) + 1;
        }
        const unexpectedWrites = Object.keys(methodCounts).filter((key) => !key.endsWith('/api/login/') && !key.endsWith('/rc-preview/') && !key.endsWith('/measure/'));
        if (unexpectedWrites.length) problems.push(`unexpected browser write requests: ${unexpectedWrites.join(', ')}`);
        if (ctx.measureLog.length !== 0) problems.push(`${ctx.measureLog.length} measure request(s) during pre-save flow`);
        assert(problems.length === 0, `HTTP contract audit failed: ${problems.slice(0, 6).join('; ')}`, { problems: problems.slice(0, 20), previewCount: ctx.previewLog.length });
        evidence.httpAudit = { previewRequests: ctx.previewLog.length, validatedSteps: ctx.validatedPreviews.length, methodCounts, directPreviewStatus: directPreview.status };
        return { summary: `${ctx.previewLog.length} preview requests: all real local JSON, numbers-only bodies, >=128 sorted finite samples, valid JS math/bands/channels`, previewCount: ctx.previewLog.length, methodCounts };
      });

      await run.check('integrated.layout_stability', async () => {
        await page.locator('[data-s1="reset"]').click();
        await sleep(350);
        await installLayoutObserver(page);
        await resetLayoutObserver(page);
        const selectors = ['[data-s1="instruments"]', '[data-s1="r"]', '[data-s1="hz"]', '[data-s1="reading"]', '[data-s1="check"]', '[data-s1="result"]'];
        const initial = await boxes(page, selectors);
        const change = await setNumericField(page, ctx, '[data-s1="hz"]', 100, { resistance_ohm: 1000, frequency_hz: 100 }, 'enter');
        await validatePreviewEntry(ctx, tools, change.entry, 'layout stability 100 Hz preview', { resistance_ohm: 1000, frequency_hz: 100, reading_vpp: null });
        await sleep(320);
        const afterPreview = await boxes(page, selectors);
        const check = await checkReading(page, ctx, 2.0, { resistance_ohm: 1000, frequency_hz: 100 }, 'enter');
        await validatePreviewEntry(ctx, tools, check.entry, 'layout stability ambiguous check', { resistance_ohm: 1000, frequency_hz: 100, reading_vpp: 2.0 });
        await observeVerdict(page, ctx, check.entry, 'layout ambiguous');
        await sleep(320);
        const afterVerdict = await boxes(page, selectors);
        const shiftsPreview = {};
        const shiftsVerdict = {};
        const issues = [];
        for (const selector of selectors) {
          shiftsPreview[selector] = boxShift(initial[selector], afterPreview[selector]);
          shiftsVerdict[selector] = boxShift(afterPreview[selector], afterVerdict[selector]);
          for (const [phase, shift] of [['preview', shiftsPreview[selector]], ['verdict', shiftsVerdict[selector]]]) {
            if (!shift) { issues.push(`${selector} disappeared during ${phase}`); continue; }
            const allowed = selector === '[data-s1="result"]' ? 24 : 2;
            if (shift.max > allowed) issues.push(`${selector} shifted ${shift.max.toFixed(2)}px during ${phase} (allowed ${allowed})`);
          }
          if (shiftsPreview[selector] && shiftsPreview[selector].dy > 2) issues.push(`${selector} moved vertically ${shiftsPreview[selector].dy.toFixed(2)}px on auto-preview`);
        }
        const cls = await readLayoutObserver(page);
        const clsTotal = cls.reduce((sum, item) => sum + item.value, 0);
        assert(clsTotal <= 0.05, `Cumulative layout shift ${clsTotal.toFixed(4)} exceeds 0.05 during workspace updates`, { cls });
        assert(issues.length === 0, `Layout stability violations: ${issues.slice(0, 4).join('; ')}`, { shiftsPreview, shiftsVerdict, cls });
        const viewport = await page.evaluate(() => {
          const checkRect = document.querySelector('[data-s1="check"]').getBoundingClientRect();
          const readingRect = document.querySelector('[data-s1="reading"]').getBoundingClientRect();
          return { width: innerWidth, height: innerHeight, checkBottom: checkRect.bottom, readingTop: readingRect.top, readingBottom: readingRect.bottom, checkVisible: checkRect.top >= 0 && checkRect.bottom <= innerHeight + 0.5, readingVisible: readingRect.top >= 0 && readingRect.bottom <= innerHeight + 0.5 };
        });
        const primaryVisibleBy768 = viewport.height > 768 || (viewport.checkVisible && viewport.readingVisible);
        if (viewport.width >= 768) assert(primaryVisibleBy768, `Primary check/reading not fully visible in ${viewport.width}x${viewport.height} viewport without scroll: ${JSON.stringify(viewport)}`);
        evidence.layoutStability = { initial, afterPreview, afterVerdict, shiftsPreview, shiftsVerdict, cls, clsTotal, viewport };
        await page.locator('[data-s1="reset"]').click();
        await sleep(280);
        return { summary: 'key controls did not shift during auto-preview/verdict; CLS ' + clsTotal.toFixed(4) + '; primary action visible', clsTotal, viewport };
      });

      await run.check('integrated.motion_entry_and_return', async () => {
        await ensureHome(page, ctx);
        await page.setViewportSize({ width: 1366, height: 768 });
        await sleep(250);
        await startRecorder(page, 1050);
        const clickStart = Date.now();
        await page.locator('[data-open-lab="rc-lowpass"]').click();
        await page.waitForSelector('[data-s1="workspace"]', { state: 'visible', timeout: 12000 });
        await recordShot(ctx, page, 'motion-entry-early-1366.png');
        await sleep(110);
        await recordShot(ctx, page, 'motion-entry-mid-1366.png');
        await sleep(520);
        const entryMotion = motionSummary(await stopRecorder(page));
        await recordShot(ctx, page, 'motion-entry-settled-1366.png');
        await sleep(320);
        const running = await page.evaluate(() => document.getAnimations({ subtree: true }).filter((a) => a.playState === 'running').length);
        const infiniteOrLong = entryMotion.animations.filter((item) => item.everRunning && (item.durationMs === 'infinite' || (typeof item.durationMs === 'number' && item.durationMs > 5000) || item.iterations === 'infinite'));
        const routeEntry = entryMotion.animations.filter((item) => item.everRunning && !item.inScope && typeof item.durationMs === 'number' && item.durationMs >= 180 && item.durationMs <= 380);
        const scopeReveal = entryMotion.animations.filter((item) => item.everRunning && item.inScope && typeof item.durationMs === 'number' && item.durationMs >= 350 && item.durationMs <= 620);
        const routeProblems = [];
        if (!routeEntry.length) routeProblems.push('no library-to-workspace transition animation in 180-380ms window');
        if (!scopeReveal.length) routeProblems.push('no clipped trace reveal animation on scope in 350-620ms window');
        if (running !== 0) routeProblems.push(`${running} animation(s) still running after settle`);
        if (infiniteOrLong.length) routeProblems.push(`perpetual/overlong motion observed: ${JSON.stringify(infiniteOrLong)}`);
        assert(routeProblems.length === 0, `Entry motion contract failed: ${routeProblems.join('; ')}`, { routeEntry, scopeReveal, running });
        // Wait for the saved/restored state and then test return motion.
        await sleep(200);
        await startRecorder(page, 700);
        await page.locator('[data-s1="home-link"]').click();
        await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 12000 });
        await recordShot(ctx, page, 'motion-return-early-1366.png');
        await sleep(110);
        await recordShot(ctx, page, 'motion-return-mid-1366.png');
        await sleep(440);
        const returnMotion = motionSummary(await stopRecorder(page));
        await recordShot(ctx, page, 'motion-return-settled-1366.png');
        await sleep(300);
        const runningReturn = await page.evaluate(() => document.getAnimations({ subtree: true }).filter((a) => a.playState === 'running').length);
        const routeReturn = returnMotion.animations.filter((item) => item.everRunning && typeof item.durationMs === 'number' && item.durationMs >= 180 && item.durationMs <= 380);
        assert(routeReturn.length > 0, 'No workspace-to-library return transition animation in 180-380ms window', { returnMotion });
        assert(runningReturn === 0, `${runningReturn} animation(s) still running after returning to library`);
        assert(!(await isVisible(page, '[data-s1="workspace"]')), 'Workspace still present after return motion');
        const motionEvidence = { capturedAt: new Date().toISOString(), clickToWorkspaceMs: Date.now() - clickStart, entry: entryMotion, return: returnMotion, screenshots: ['motion-entry-early-1366.png', 'motion-entry-mid-1366.png', 'motion-entry-settled-1366.png', 'motion-return-early-1366.png', 'motion-return-mid-1366.png', 'motion-return-settled-1366.png'] };
        const motionFile = path.join(ctx.shotsDir, 'motion-evidence.json');
        fs.writeFileSync(motionFile, `${JSON.stringify(redactDeep(motionEvidence, ctx.secrets), null, 2)}\n`, 'utf8');
        ctx.artifacts.push({ type: 'evidence', name: 'motion-evidence.json', path: path.relative(ROOT, motionFile).replace(/\\/g, '/') });
        evidence.motionEntryReturn = { routeEntry, scopeReveal, running, routeReturn, runningReturn, screenshots: motionEvidence.screenshots };
        return { summary: 'library→workspace and return transition animations observed and settled; trace reveal clipped; frames saved', routeEntryDurations: routeEntry.map((item) => item.durationMs), scopeRevealDurations: scopeReveal.map((item) => item.durationMs), returnDurations: routeReturn.map((item) => item.durationMs) };
      });

      await run.check('integrated.motion_feedback_guidance', async () => {
        await ensureWorkspace(page, ctx);
        await page.locator('[data-s1="reset"]').click();
        await sleep(350);
        const hz = page.locator('[data-s1="hz"]');
        await hz.click();
        await hz.fill('100');
        await startRecorder(page, 750);
        const start = ctx.previewLog.length;
        await hz.press('Enter');
        const entry = await waitForPreviewEntry(ctx, start, (body) => body.resistance_ohm === 1000 && body.frequency_hz === 100 && (body.reading_vpp ?? null) === null, 6000);
        await entry.promise;
        await validatePreviewEntry(ctx, tools, entry, 'motion guidance 100 Hz preview', { resistance_ohm: 1000, frequency_hz: 100, reading_vpp: null });
        await sleep(500);
        const guidanceMotion = motionSummary(await stopRecorder(page));
        const guidanceAnims = guidanceMotion.animations.filter((item) => item.everRunning && typeof item.durationMs === 'number' && item.durationMs >= 110 && item.durationMs <= 260 && (item.inResult || item.inNext || item.s1 === 'result' || item.s1 === 'next-frequency'));
        assert(guidanceAnims.length > 0, 'No local 140-200ms feedback/guidance animation observed when next-frequency guidance appears', { animations: guidanceMotion.animations });
        await page.locator('[data-s1="reading"]').click();
        await page.locator('[data-s1="reading"]').fill('2.0');
        await startRecorder(page, 700);
        const checkStart = ctx.previewLog.length;
        await page.locator('[data-s1="reading"]').press('Enter');
        const checkEntry = await waitForPreviewEntry(ctx, checkStart, (body) => body.resistance_ohm === 1000 && body.frequency_hz === 100 && isFiniteNumber(body.reading_vpp), 6000);
        await checkEntry.promise;
        await validatePreviewEntry(ctx, tools, checkEntry, 'motion feedback ambiguous check', { resistance_ohm: 1000, frequency_hz: 100, reading_vpp: 2.0 });
        await observeVerdict(page, ctx, checkEntry, 'motion feedback ambiguous');
        await recordShot(ctx, page, 'motion-feedback-ambiguous-1366.png');
        await sleep(420);
        const feedbackMotion = motionSummary(await stopRecorder(page));
        const resultAnims = feedbackMotion.animations.filter((item) => item.everRunning && typeof item.durationMs === 'number' && item.durationMs >= 110 && item.durationMs <= 260 && (item.inResult || item.inNext || item.s1 === 'result' || item.s1 === 'next-frequency'));
        assert(resultAnims.length > 0, 'No local 140-200ms feedback animation observed on verdict update', { animations: feedbackMotion.animations });
        evidence.motionFeedback = { guidanceAnims, resultAnims };
        const file = path.join(ctx.shotsDir, 'motion-feedback-evidence.json');
        fs.writeFileSync(file, `${JSON.stringify(redactDeep({ guidance: guidanceMotion, feedback: feedbackMotion }, ctx.secrets), null, 2)}\n`, 'utf8');
        ctx.artifacts.push({ type: 'evidence', name: 'motion-feedback-evidence.json', path: path.relative(ROOT, file).replace(/\\/g, '/') });
        return { summary: 'guidance and verdict feedback animate locally within 110-260ms and preserve content', guidanceDurations: guidanceAnims.map((item) => item.durationMs), feedbackDurations: resultAnims.map((item) => item.durationMs) };
      });

      await run.check('integrated.motion_probe_emphasis', async () => {
        await ensureWorkspace(page, ctx);
        const before = await traceEmphasis(page);
        assert(before && before.input && before.output, 'Trace styles unavailable before probe motion check');
        await startRecorder(page, 520);
        await clickProbe(page, 'in');
        await waitUntil(() => page.evaluate(() => document.querySelector('[data-probe="in"]')?.getAttribute('aria-pressed') === 'true'), 2500, 'probe IN active for motion', 30);
        await sleep(330);
        const motion = motionSummary(await stopRecorder(page));
        await recordShot(ctx, page, 'motion-probe-in-1366.png');
        const emph = motion.animations.filter((item) => item.everRunning && typeof item.durationMs === 'number' && item.durationMs >= 100 && item.durationMs <= 280 && (item.inScope || item.probe));
        assert(emph.length > 0, 'No 140-220ms probe emphasis animation observed', { animations: motion.animations });
        const after = await traceEmphasis(page);
        const styleChanged = JSON.stringify(after.input) !== JSON.stringify(before.input) || JSON.stringify(after.output) !== JSON.stringify(before.output) || JSON.stringify(after.probeIn) !== JSON.stringify(before.probeIn);
        assert(styleChanged, 'Probe emphasis motion did not leave a changed trace/probe style');
        await clickProbe(page, 'out');
        await sleep(220);
        evidence.motionProbe = { before, after, emph };
        return { summary: 'probe switching triggers short emphasis animation and persistent style emphasis', durations: emph.map((item) => item.durationMs) };
      });

      await run.check('integrated.motion_no_replay_on_tick', async () => {
        await page.locator('[data-s1="reset"]').click();
        await sleep(350);
        const before = await inspectScope(page);
        const start = ctx.previewLog.length;
        const r = page.locator('[data-s1="r"]');
        await r.click();
        await r.fill('2200');
        await startRecorder(page, 650);
        await r.press('Enter');
        const entry = await waitForPreviewEntry(ctx, start, (body) => body.resistance_ohm === 2200 && body.frequency_hz === 1000 && (body.reading_vpp ?? null) === null, 6000);
        await entry.promise;
        await validatePreviewEntry(ctx, tools, entry, 'no-replay R tick 2200 preview', { resistance_ohm: 2200, frequency_hz: 1000, reading_vpp: null });
        await observeVerdict(page, ctx, entry, 'no-replay tick preview');
        await sleep(420);
        const motion = motionSummary(await stopRecorder(page));
        const after = await inspectScope(page);
        const geometryChanged = before && after && JSON.stringify(before.svgTraces.map((item) => item.geomHash)) !== JSON.stringify(after.svgTraces.map((item) => item.geomHash)) || JSON.stringify(before.canvases.map((item) => item.signature)) !== JSON.stringify(after.canvases.map((item) => item.signature));
        assert(geometryChanged, 'Changing R did not update simulated waveform geometry');
        const longScope = motion.animations.filter((item) => item.everRunning && item.inScope && (item.durationMs === 'infinite' || (typeof item.durationMs === 'number' && item.durationMs >= 300)));
        assert(longScope.length === 0, `Entry/plot trace reveal replayed on slider tick: ${JSON.stringify(longScope)}`, { animations: motion.animations });
        await page.locator('[data-s1="reset"]').click();
        await sleep(280);
        evidence.noReplay = { longScope, geometryChanged, shortAnimations: motion.animations.filter((item) => item.everRunning).map((item) => ({ durationMs: item.durationMs, target: item.targetTag, s1: item.s1, inScope: item.inScope })) };
        return { summary: 'waveform geometry updates on R tick without replaying the 400-550ms trace reveal', geometryChanged, shortAnimations: evidence.noReplay.shortAnimations };
      });

      await run.check('integrated.scope_replay_pause', async () => {
        await ensureWorkspace(page, ctx);
        const controls = await page.evaluate(() => {
          const visible = (el) => {
            const rect = el.getBoundingClientRect();
            const style = getComputedStyle(el);
            return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && !el.closest('[hidden]');
          };
          const name = (el) => (el.getAttribute('aria-label') || el.getAttribute('title') || el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
          const root = document.querySelector('[data-s1="workspace"]') || document.querySelector('[data-s1="instruments"]');
          const items = [...root.querySelectorAll('button, [role="button"]')].filter((el) => visible(el) && !el.matches('[data-probe]') && !el.closest('[data-probe]'));
          const list = items.map((el, index) => ({ index, tag: el.tagName.toLowerCase(), name: name(el), id: el.id || '', s1: el.getAttribute('data-s1') || '', pressed: el.getAttribute('aria-pressed') || '', disabled: Boolean(el.disabled) }));
          const find = (regex) => list.find((item) => regex.test(item.name));
          return { list, replay: find(/replay|play|run one|sweep|cycle/i) || find(/replay|play/i) || null, pause: find(/pause|stop|hold/i) || null };
        });
        const replay = controls.replay;
        assert(replay, 'No visible user-initiated replay/play control found in the workspace/instruments area', { controls: controls.list });
        await page.evaluate((index) => {
          const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
          const root = document.querySelector('[data-s1="workspace"]') || document.querySelector('[data-s1="instruments"]');
          const items = [...root.querySelectorAll('button, [role="button"]')].filter((el) => visible(el) && !el.matches('[data-probe]') && !el.closest('[data-probe]'));
          const target = items[index];
          if (target) target.setAttribute('data-s1-qa-replay', '1');
        }, replay.index);
        const replayBeforeSig = await scopeVisualSignature(page);
        await startRecorder(page, 900);
        await page.locator('[data-s1-qa-replay="1"]').click();
        await sleep(120);
        const replayMidSig = await scopeVisualSignature(page);
        const during = await page.evaluate(() => {
          const anims = document.getAnimations({ subtree: true }).map((a) => ({ playState: a.playState, duration: a.effect && a.effect.getComputedTiming ? a.effect.getComputedTiming().duration : null, target: a.effect && a.effect.target && a.effect.target.tagName ? a.effect.target.tagName.toLowerCase() : '' }));
          const name = (el) => (el.getAttribute('aria-label') || el.getAttribute('title') || el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
          const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
          const root = document.querySelector('[data-s1="workspace"]') || document.querySelector('[data-s1="instruments"]');
          const buttons = [...root.querySelectorAll('button, [role="button"]')].filter((el) => visible(el) && !el.matches('[data-probe]') && !el.closest('[data-probe]'));
          let pause = buttons.find((el) => /pause|stop|hold/i.test(name(el)));
          if (!pause) {
            const replayEl = document.querySelector('[data-s1-qa-replay="1"]');
            if (replayEl && /pause|stop|hold/i.test(name(replayEl))) pause = replayEl;
          }
          if (pause) pause.setAttribute('data-s1-qa-pause', '1');
          return { running: anims.filter((a) => a.playState === 'running').length, anims: anims.slice(0, 8), pause: pause ? name(pause) : '', hasPause: Boolean(pause) };
        });
        assert(during.hasPause, 'Replay control did not expose a usable Pause action during one-cycle replay', { during });
        await page.locator('[data-s1-qa-pause="1"]').click();
        await sleep(90);
        const pauseSig1 = await scopeVisualSignature(page);
        const paused = await page.evaluate(() => {
          const anims = document.getAnimations({ subtree: true }).map((a) => ({ playState: a.playState }));
          const attr = [...document.querySelectorAll('[data-s1="instruments"] *')].map((el) => `${el.getAttribute('data-state') || ''} ${el.getAttribute('data-playing') || ''} ${el.getAttribute('aria-pressed') || ''}`).join(' ');
          return { running: anims.filter((a) => a.playState === 'running').length, paused: anims.filter((a) => a.playState === 'paused').length, attrSample: attr.slice(0, 200) };
        });
        await sleep(190);
        const pauseSig2 = await scopeVisualSignature(page);
        const motion = motionSummary(await stopRecorder(page));
        await sleep(180);
        const stillRunning = await page.evaluate(() => document.getAnimations({ subtree: true }).filter((a) => a.playState === 'running' && !a.effect?.target?.closest?.('[data-s1="result"]')).length);
        const replayAnims = motion.animations.filter((item) => item.everRunning && item.inScope && typeof item.durationMs === 'number' && item.durationMs >= 180);
        const visualChanged = JSON.stringify(replayBeforeSig) !== JSON.stringify(replayMidSig);
        const pausedFrozen = JSON.stringify(pauseSig1) === JSON.stringify(pauseSig2);
        assert(replayAnims.length > 0 || visualChanged || paused.paused > 0, 'Replay did not start a real one-cycle visual animation in the scope', { motion, replayBeforeSig, replayMidSig });
        assert(stillRunning === 0, `${stillRunning} replay animation(s) still running after pause/finish (perpetual autoplay?)`);
        assert(paused.paused > 0 || paused.running === 0 || pausedFrozen, 'Pause did not stop or pause the replay motion', { paused, pauseSig1, pauseSig2 });
        await page.evaluate(() => document.querySelectorAll('[data-s1-qa-replay], [data-s1-qa-pause], [data-s1-qa-resume]').forEach((el) => { el.removeAttribute('data-s1-qa-replay'); el.removeAttribute('data-s1-qa-pause'); el.removeAttribute('data-s1-qa-resume'); }));
        evidence.replayPause = { controls: controls.list, replay, during, paused, replayAnims, stillRunning, replayBeforeSig, replayMidSig, pauseSig1, pauseSig2, visualChanged, pausedFrozen };
        return { summary: 'user-initiated replay starts a one-cycle scope animation and pause interrupts it; no perpetual motion remains', replay: replay.name, pausedState: paused, visualChanged };
      });

      await run.check('integrated.keyboard_focus_visible', async () => {
        await ensureHome(page, ctx);
        await page.setViewportSize({ width: 1366, height: 768 });
        await sleep(200);
        const focusStyle = () => page.evaluate(() => {
          const el = document.activeElement;
          if (!el) return { exists: false };
          const cs = getComputedStyle(el);
          const outline = cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth || '0') >= 1.5 && cs.outlineColor !== 'rgba(0, 0, 0, 0)';
          const shadow = Boolean(cs.boxShadow && cs.boxShadow !== 'none');
          let ancestorOutline = false;
          for (let node = el.parentElement, depth = 0; node && depth < 4; node = node.parentElement, depth += 1) {
            const pcs = getComputedStyle(node);
            if (pcs.outlineStyle !== 'none' && parseFloat(pcs.outlineWidth || '0') >= 1.5 && pcs.outlineColor !== 'rgba(0, 0, 0, 0)') {
              ancestorOutline = true;
              break;
            }
          }
          let probeIndicator = false;
          let probeChild = null;
          if (el.matches && el.matches('[data-probe]')) {
            const otherName = el.getAttribute('data-probe') === 'in' ? 'out' : 'in';
            const current = el.querySelector('circle, rect, ellipse');
            const other = document.querySelector(`[data-probe="${otherName}"] circle, [data-probe="${otherName}"] rect, [data-probe="${otherName}"] ellipse`);
            if (current && other) {
              const c = getComputedStyle(current); const o = getComputedStyle(other);
              probeIndicator = c.stroke !== o.stroke || c.fill !== o.fill || c.strokeWidth !== o.strokeWidth || c.r !== o.r;
              probeChild = { stroke: c.stroke, fill: c.fill, strokeWidth: c.strokeWidth, r: c.r, otherStroke: o.stroke, otherFill: o.fill, otherStrokeWidth: o.strokeWidth, otherR: o.r };
            }
            const gOutline = cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth || '0') >= 1.5;
            probeIndicator = probeIndicator || gOutline;
          }
          return {
            exists: true,
            tag: el.tagName.toLowerCase(),
            id: el.id || '',
            s1: el.getAttribute('data-s1') || '',
            probe: el.getAttribute('data-probe') || '',
            text: (el.getAttribute('aria-label') || el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 80),
            outline, shadow, ancestorOutline, probeIndicator, probeChild,
            connected: el.isConnected,
            visible: el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0,
          };
        });
        // Tab through home from the top.
        await page.evaluate(() => { document.body.focus?.(); if (document.activeElement && document.activeElement.blur) document.activeElement.blur(); window.scrollTo(0, 0); });
        const homeFocus = [];
        for (let i = 0; i < 10; i += 1) {
          await page.keyboard.press('Tab');
          const info = await focusStyle();
          homeFocus.push(info);
          if (info.probe || info.s1 === 'home') break;
        }
        const visibleIndicator = (info) => info.outline || info.shadow || info.ancestorOutline || info.probeIndicator;
        assert(homeFocus.some((info) => info.exists && info.connected && info.visible && visibleIndicator(info)), 'Keyboard Tab on home never showed a visible focus indicator', { homeFocus });
        const hiddenFocused = homeFocus.filter((info) => info.exists && (!info.connected || !info.visible));
        assert(hiddenFocused.length === 0, 'Keyboard focus landed on a hidden/disconnected element on home', { hiddenFocused });
        // Open RC using keyboard only.
        const opener = page.locator('[data-open-lab="rc-lowpass"]').first();
        await opener.focus();
        await page.keyboard.press('Enter');
        await page.waitForSelector('[data-s1="workspace"]', { state: 'visible', timeout: 12000 });
        await sleep(500);
        const openFocus = await focusStyle();
        assert(openFocus.exists && openFocus.connected && openFocus.visible, 'Opening workspace by keyboard left focus on a hidden or detached element', { openFocus });
        assert(openFocus.s1 && openFocus.s1 !== '' || ['workspace', 'main'].includes(openFocus.id) || openFocus.tag === 'h1' || openFocus.tag === 'h2' || openFocus.tag === 'button' || openFocus.tag === 'a' || openFocus.tag === 'input', 'Focus was not managed into workspace content after keyboard open', { openFocus });
        const reached = new Map();
        const focusChecks = [];
        const openKey = openFocus.probe ? `probe:${openFocus.probe}` : (openFocus.s1 || openFocus.id || `${openFocus.tag}:${openFocus.text}`);
        if (openKey) reached.set(openKey, { ...openFocus, indicator: visibleIndicator(openFocus) });
        focusChecks.push(openFocus);
        for (let i = 0; i < 42; i += 1) {
          await page.keyboard.press('Tab');
          const info = await focusStyle();
          const key = info.probe ? `probe:${info.probe}` : info.s1 || info.id || `${info.tag}:${info.text}`;
          if (!reached.has(key)) reached.set(key, { ...info, indicator: visibleIndicator(info) });
          focusChecks.push(info);
          if (info.exists && (!info.connected || !info.visible)) break;
        }
        const badFocus = focusChecks.filter((info) => info.exists && (!info.connected || !info.visible));
        assert(badFocus.length === 0, 'Tab focus moved to a hidden/detached element inside workspace', { badFocus });
        const requiredReach = ['r', 'hz', 'reading', 'check', 'reset', 'classic', 'home-link', 'probe:in', 'probe:out'];
        const missingReach = requiredReach.filter((key) => !reached.has(key));
        assert(missingReach.length === 0, `Keyboard Tab order did not reach mandatory controls: ${missingReach.join(', ')}`, { reached: [...reached.keys()] });
        const indicatorProblems = requiredReach.filter((key) => !reached.get(key).indicator);
        assert(indicatorProblems.length === 0, `Mandatory controls lack a visible keyboard focus indicator: ${indicatorProblems.join(', ')}`, Object.fromEntries(requiredReach.map((key) => [key, reached.get(key)])));
        // Reading Enter keeps focus (checked in sequence); verify Shift+Tab works too.
        await page.keyboard.press('Shift+Tab');
        const backInfo = await focusStyle();
        assert(backInfo.exists && backInfo.connected, 'Shift+Tab did not keep focus on a live control');
        evidence.keyboardFocus = { homeFocus: homeFocus.slice(0, 6), openFocus, reached: Object.fromEntries([...reached.entries()].map(([key, value]) => [key, { tag: value.tag, indicator: value.indicator, outline: value.outline, shadow: value.shadow, ancestorOutline: value.ancestorOutline, probeIndicator: value.probeIndicator }])) };
        await page.locator('[data-s1="home-link"]').click();
        await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 8000 });
        return { summary: 'keyboard Tab reaches all mandatory controls with visible focus indicator; workspace open manages focus', reached: [...reached.keys()].filter((key) => requiredReach.includes(key)) };
      });

      await run.check('integrated.aria_names_and_live_result', async () => {
        await ensureWorkspace(page, ctx);
        const names = await inspectAccessibleNames(page);
        const unnamed = names.filter((item) => !item.name || !item.name.trim());
        assert(unnamed.length === 0, `Visible interactive controls missing accessible names: ${JSON.stringify(unnamed.slice(0, 6))}`, { unnamed });
        const inputs = names.filter((item) => ['input', 'select', 'textarea'].includes(item.tag));
        const inputsWithoutLabel = inputs.filter((item) => !item.hasLabel && !item.hasVisibleText);
        // Inputs inside labels also count via innerText of label? labels property covers.
        assert(inputsWithoutLabel.length === 0, `Form controls missing label/ARIA name: ${JSON.stringify(inputsWithoutLabel)}`, { inputsWithoutLabel });
        const result = await getResultInfo(page);
        assert(result && result.live, 'Result feedback is not an aria-live/status/alert region');
        assert(result.verdict && VERDICTS.includes(result.verdict), `Invalid result data-verdict: ${result.verdict}`);
        const probeState = await page.evaluate(() => ['in', 'out'].map((name) => {
          const el = document.querySelector(`[data-probe="${name}"]`);
          const role = el ? (el.getAttribute('role') || (el.tagName.toLowerCase() === 'button' ? 'button' : '')) : null;
          return { name, pressed: el ? el.getAttribute('aria-pressed') : null, role, label: el ? (el.getAttribute('aria-label') || el.textContent || '').trim() : '' };
        }));
        assert(probeState.every((item) => ['true', 'false'].includes(item.pressed) && item.role === 'button' && /in|out/i.test(item.label)), `Probe accessible state invalid: ${JSON.stringify(probeState)}`);
        const unnamedButtons = await page.evaluate(() => [...document.querySelectorAll('#header button, [data-s1="workspace"] button')].filter((el) => {
          const rect = el.getBoundingClientRect();
          const style = getComputedStyle(el);
          if (rect.width <= 0 || rect.height <= 0 || style.display === 'none' || style.visibility === 'hidden') return false;
          return !((el.getAttribute('aria-label') || el.innerText || el.textContent || '').trim());
        }).length);
        assert(unnamedButtons === 0, `${unnamedButtons} visible button(s) lack accessible names`);
        evidence.aria = { controlCount: names.length, inputsWithoutLabel, resultLive: result.live, probeState, unnamedButtons };
        return { summary: `${names.length} visible controls have accessible names; result is live; probes expose button/aria-pressed state`, controlCount: names.length, resultLive: result.live };
      });

      await run.check('integrated.verdict_contracts', async () => {
        const mismatches = ctx.verdictObservations.filter((item) => !item.matched);
        assert(mismatches.length === 0, `data-verdict mismatches: ${JSON.stringify(mismatches)}`, { mismatches });
        const required = ['preview', 'inconclusive', 'possible_input', 'consistent', 'mismatch'];
        const missing = required.filter((verdict) => !ctx.verdictSeen.has(verdict));
        assert(missing.length === 0, `Verdicts not exercised/matched through [data-s1="result"]: ${missing.join(', ')}`, { seen: [...ctx.verdictSeen], observations: ctx.verdictObservations });
        const result = await getResultInfo(page);
        assert(result && result.verdict && VERDICTS.includes(result.verdict), 'Current result lacks valid data-verdict');
        evidence.verdicts = { seen: [...ctx.verdictSeen], observationCount: ctx.verdictObservations.length, observations: ctx.verdictObservations };
        return { summary: `all five verdict states observed and matched real HTTP responses (${ctx.verdictObservations.length} observations)`, seen: [...ctx.verdictSeen], observations: ctx.verdictObservations.length };
      });

      await run.check('integrated.contrast_typography', async () => {
        await ensureHome(page, ctx);
        await sleep(220);
        const homeContrast = await inspectContrast(page);
        await ensureWorkspace(page, ctx);
        // Put the workspace in the agreement state to measure its feedback contrast too.
        await page.locator('[data-s1="reset"]').click();
        await sleep(300);
        const check = await checkReading(page, ctx, 1.69, { resistance_ohm: 1000, frequency_hz: 1000 }, 'enter');
        await validatePreviewEntry(ctx, tools, check.entry, 'contrast consistent check', { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: 1.69 });
        await observeVerdict(page, ctx, check.entry, 'contrast consistent');
        const workspaceContrast = await inspectContrast(page);
        const info = {
          ...workspaceContrast,
          samples: [...homeContrast.samples, ...workspaceContrast.samples],
          headerHeight: homeContrast.headerHeight ?? workspaceContrast.headerHeight,
          h1Sizes: [...homeContrast.h1Sizes, ...workspaceContrast.h1Sizes],
          paragraphs: [...homeContrast.paragraphs, ...workspaceContrast.paragraphs],
          bodyFontFamily: workspaceContrast.bodyFontFamily || homeContrast.bodyFontFamily,
        };
        const failedContrast = info.samples.filter((item) => item.ratio !== undefined && !item.pass);
        assert(failedContrast.length === 0, `Contrast failures: ${failedContrast.map((item) => `${item.label} ${item.ratio}<${item.required}`).join('; ')}`, { samples: info.samples });
        const failedSize = info.samples.filter((item) => item.sizePass === false);
        assert(failedSize.length === 0, `Typography minimum sizes failed: ${failedSize.map((item) => `${item.label}@${item.fontSize}px`).join('; ')}`, { samples: info.samples });
        assert(info.bodyFontFamily && /segoe|system-ui|-apple-system|arial|sans-serif/i.test(info.bodyFontFamily), `Body font is not the design system sans stack: ${info.bodyFontFamily}`);
        const header = info.headerHeight;
        assert(header !== null && header >= 59.5 && header <= 64.5, `Header height ${header}px outside 60-64px`, { header });
        assert(info.h1Sizes.length >= 2, `Could not measure both home and workspace h1 typography (${info.h1Sizes.length})`, { h1Sizes: info.h1Sizes });
        const h1Bad = info.h1Sizes.filter((item) => item.size < 30 || item.size > 44);
        assert(h1Bad.length === 0, `Page title font sizes outside design range: ${JSON.stringify(h1Bad)}`, { h1Sizes: info.h1Sizes });
        const smallBody = info.paragraphs.filter((item) => item.size < 14.5);
        assert(smallBody.length === 0, `Body copy below 15px: ${JSON.stringify(smallBody)}`, { paragraphs: info.paragraphs });
        evidence.contrast = { samples: info.samples, bodyFontFamily: info.bodyFontFamily, headerHeight: header, h1Sizes: info.h1Sizes, paragraphs: info.paragraphs };
        return { summary: `contrast ratios meet WCAG AA on ${info.samples.filter((item) => item.ratio !== undefined).length} samples; header ${header}px; body/title sizes pass`, lowest: Math.min(...info.samples.filter((item) => item.ratio !== undefined).map((item) => item.ratio)) };
      });

      await run.check('integrated.focus_return_scroll', async () => {
        await ensureHome(page, ctx);
        await page.setViewportSize({ width: 390, height: 844 });
        await sleep(350);
        const measureScrollTarget = () => page.evaluate(() => {
          const max = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
          const target = Math.min(180, max);
          window.scrollTo(0, target);
          return { target, max, actual: Math.round(window.scrollY) };
        });
        let scrollTarget = await measureScrollTarget();
        let focusViewport = { width: 390, height: 844 };
        if (scrollTarget.actual <= 10) {
          focusViewport = { width: 390, height: 520 };
          await page.setViewportSize(focusViewport);
          await sleep(250);
          scrollTarget = await measureScrollTarget();
        }
        assert(scrollTarget.actual > 10, `Home is not scrollable enough at 390px width to verify scroll restoration: ${JSON.stringify(scrollTarget)}`, { scrollTarget });
        const opener = page.locator('[data-open-lab="rc-lowpass"]').first();
        await opener.focus();
        await page.keyboard.press('Enter');
        await page.waitForSelector('[data-s1="workspace"]', { state: 'visible', timeout: 12000 });
        await sleep(500);
        const openFocus = await page.evaluate(() => ({
          tag: document.activeElement ? document.activeElement.tagName.toLowerCase() : '',
          inWorkspace: Boolean(document.activeElement && document.querySelector('[data-s1="workspace"]').contains(document.activeElement)),
          isBody: document.activeElement === document.body,
        }));
        await page.locator('[data-s1="home-link"]').focus();
        await page.keyboard.press('Enter');
        await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 12000 });
        let restore = null;
        const readRestore = () => page.evaluate(() => ({
          scrollY: Math.round(window.scrollY),
          activeSelector: (() => {
            const el = document.activeElement;
            if (!el) return '';
            if (el.closest && el.closest('[data-open-lab]')) return el.closest('[data-open-lab]').getAttribute('data-open-lab');
            return el.getAttribute('data-open-lab') || el.getAttribute('data-s1') || el.tagName.toLowerCase();
          })(),
          activeTag: document.activeElement ? document.activeElement.tagName.toLowerCase() : '',
          workspacePresent: Boolean(document.querySelector('[data-s1="workspace"]')),
        }));
        await waitUntil(async () => {
          restore = await readRestore();
          return Math.abs(restore.scrollY - scrollTarget.actual) <= 8 && !restore.workspacePresent;
        }, 2500, 'scroll restoration after return', 60).catch(() => {});
        assert(restore && Math.abs(restore.scrollY - scrollTarget.actual) <= 8, `Home scroll was not restored after workspace return: saved ${scrollTarget.actual}, got ${restore && restore.scrollY}`, { scrollTarget, restore });
        await waitUntil(async () => {
          restore = await readRestore();
          return restore.activeSelector === 'rc-lowpass';
        }, 1800, 'focus restoration after return', 60).catch(() => {});
        const focusRestored = restore && restore.activeSelector === 'rc-lowpass';
        assert(focusRestored, `Focus was not returned to the RC opener after workspace return: ${JSON.stringify(restore)}`, { scrollTarget, restore });
        assert(!openFocus.isBody, 'Opening workspace by keyboard did not move focus away from body', { openFocus });
        await recordShot(ctx, page, 'focus-return-home-390.png');
        await page.setViewportSize({ width: 1366, height: 768 });
        evidence.focusReturn = { scrollTarget, restore, openFocus, focusRestored, focusViewport };
        return { summary: `${focusViewport.width}x${focusViewport.height} home scroll ${scrollTarget.actual}px and focus on RC opener restored after workspace return`, scrollTarget, restore, focusViewport };
      });

      await run.check('integrated.rapid_late_ui', async () => {
        await ensureHome(page, ctx);
        await page.setViewportSize({ width: 1366, height: 768 });
        const cycles = [];
        for (let i = 0; i < 3; i += 1) {
          const opener = page.locator('[data-open-lab="rc-lowpass"]').first();
          await opener.click();
          await page.waitForSelector('[data-s1="workspace"]', { state: 'visible', timeout: 10000 });
          await page.locator('[data-s1="home-link"]').click();
          await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 10000 });
          cycles.push(await page.evaluate(() => ({ home: Boolean(document.querySelector('[data-s1="home"]')), workspaces: document.querySelectorAll('[data-s1="workspace"]').length, openers: document.querySelectorAll('[data-open-lab]').length })));
        }
        assert(cycles.every((item) => item.home && item.workspaces === 0 && item.openers === 3), `Rapid back-and-forth produced stale UI: ${JSON.stringify(cycles)}`, { cycles });
        await openWorkspace(page, ctx);
        await sleep(300);
        const cdp = await ctx.context.newCDPSession(page);
        await cdp.send('Network.enable');
        let raceResult = null;
        let lateResult = null;
        try {
          await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 350, downloadThroughput: -1, uploadThroughput: -1, connectionType: 'wifi' });
          const r = page.locator('[data-s1="r"]');
          await r.click();
          await r.fill('4700');
          const startRace = ctx.previewLog.length;
          await r.press('Enter');
          await sleep(25);
          await r.fill('1000');
          await r.press('Enter');
          await sleep(1600);
          const finalR = await r.inputValue();
          const latest = ctx.previewLog.slice(startRace).filter((item) => item.done);
          assert(Math.abs(Number(finalR) - 1000) <= 1e-6, `Final R input is ${finalR}, expected 1000 after rapid changes`);
          assert(latest.length >= 1, `Expected at least one settled preview request during race, saw ${latest.length}`);
          const matching = latest.filter((item) => item.requestJson && item.requestJson.resistance_ohm === 1000 && item.requestJson.frequency_hz === 1000);
          assert(matching.length >= 1 && matching[matching.length - 1].responseJson && matching[matching.length - 1].responseJson.verdict === 'preview', 'Rapid changes did not settle on the last nominal preview');
          await observeVerdict(page, ctx, matching[matching.length - 1], 'race final preview');
          const staleText = await page.evaluate(() => {
            const ws = document.querySelector('[data-s1="workspace"]');
            const rVal = document.querySelector('[data-s1="r"]').value;
            const hzVal = document.querySelector('[data-s1="hz"]').value;
            const cutoff = (document.querySelector('[data-s1="cutoff"]')?.textContent || '').replace(/\s+/g, ' ').trim();
            const resultText = (document.querySelector('[data-s1="result"]')?.innerText || '').replace(/\s+/g, ' ').trim();
            // The persistent range helper legitimately names the 220–4700 Ω
            // limits; strip only that helper text before scanning for stale
            // 4700 Ω results, and also require the fresh nominal cutoff.
            const text = (ws.innerText || '')
              .replace(/\s+/g, ' ')
              .replace(/R1\s*220\s*[–-]\s*4700\s*Ω\s*·\s*frequency\s*50\s*[–-]\s*5000\s*Hz/g, ' ');
            return {
              rVal,
              hzVal,
              cutoff,
              resultText: resultText.slice(0, 160),
              cutoffFresh: Number(rVal) === 1000 && Number(hzVal) === 1000 && /1\.59\s*kHz/.test(cutoff),
              hasStale4700: /\b4700\b/.test(text) && Number(rVal) !== 4700,
              hasStaleOutput: /(^|\D)(0\.64|1\.918|1\.92)(\d*)?(\D|$)/.test(resultText) || /(^|\D)(338|339)(\.\d+)?\s*Hz/.test(cutoff),
            };
          });
          assert(!staleText.hasStale4700 && !staleText.hasStaleOutput && staleText.cutoffFresh, `Stale 4700 Ω UI remained after final 1000 Ω change: ${JSON.stringify(staleText)}`, staleText);
          raceResult = { cycles, finalR, latestRequests: latest.map((item) => ({ r: item.requestJson?.resistance_ohm, f: item.requestJson?.frequency_hz, verdict: item.responseJson?.verdict })), staleText };
          // Queue a delayed preview then leave the workspace before it settles.
          await r.click();
          await r.fill('4700');
          await r.press('Enter');
          const lateStart = ctx.previewLog.length;
          await sleep(60);
          await page.locator('[data-s1="home-link"]').click();
          await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 10000 });
          await sleep(1200);
          const afterLate = await page.evaluate(() => ({
            home: Boolean(document.querySelector('[data-s1="home"]')),
            workspaceCount: document.querySelectorAll('[data-s1="workspace"]').length,
            openers: document.querySelectorAll('[data-open-lab]').length,
            title: (document.querySelector('[data-s1="home"] h1')?.innerText || document.querySelector('[data-s1="home"]')?.innerText || '').slice(0, 80),
          }));
          assert(afterLate.home && afterLate.workspaceCount === 0 && afterLate.openers === 3, `Late preview response resurrected or corrupted home UI: ${JSON.stringify(afterLate)}`, afterLate);
          await waitUntil(() => ctx.previewLog.slice(lateStart).every((item) => item.done), 4000, 'late preview responses settled', 80).catch(() => {});
          lateResult = { afterLate, lateRequestCount: ctx.previewLog.length - lateStart };
        } finally {
          await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1, connectionType: 'none' }).catch(() => {});
        }
        await sleep(250);
        await openWorkspace(page, ctx);
        await sleep(350);
        const finalState = await page.evaluate(() => ({
          workspaces: document.querySelectorAll('[data-s1="workspace"]').length,
          instruments: document.querySelectorAll('[data-s1="instruments"]').length,
          scope: document.querySelectorAll('[data-s1="scope"]').length,
          r: document.querySelector('[data-s1="r"]')?.value,
          hz: document.querySelector('[data-s1="hz"]')?.value,
          result: Boolean(document.querySelector('[data-s1="result"]')),
        }));
        assert(finalState.workspaces === 1 && finalState.instruments === 1 && finalState.scope === 1 && finalState.result, `Workspace failed to remount cleanly after late-response navigation: ${JSON.stringify(finalState)}`, finalState);
        assert(Math.abs(Number(finalState.r) - 1000) <= 1e-6 && Math.abs(Number(finalState.hz) - 1000) <= 1e-6, `Reopened workspace not nominal: ${finalState.r}/${finalState.hz}`);
        evidence.rapidLate = { raceResult, lateResult, finalState };
        return { summary: 'rapid open/home cycles and delayed real HTTP preview/navigation settle on the latest UI without stale state or duplicate mounts', finalState };
      });

      await run.check('integrated.explicit_nominal_save', async () => {
        await ensureWorkspace(page, ctx);
        await page.locator('[data-s1="reset"]').click();
        await sleep(300);
        const check = await checkReading(page, ctx, 1.69, { resistance_ohm: 1000, frequency_hz: 1000 }, 'enter');
        await validatePreviewEntry(ctx, tools, check.entry, 'pre-save consistent check', { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: 1.69 });
        await observeVerdict(page, ctx, check.entry, 'pre-save consistent');
        const save = await saveInfo(page);
        assert(save.exists && save.visible && !save.disabled, `Nominal consistent state lacks enabled save action: ${JSON.stringify(save)}`);
        assert(ctx.measureLog.length === 0, `Measure request existed before explicit save: ${ctx.measureLog.length}`);
        const beforeSave = helperDbSnapshot(ctx, tools, 'student', ctx.rcId);
        assert(beforeSave.measurement_count === 0, `Database changed before explicit save: ${beforeSave.measurement_count}`);
        const saveStart = ctx.measureLog.length;
        const responsePromise = page.waitForResponse((response) => {
          try {
            return new RegExp(`^/api/labs/${ctx.rcId}/measure/$`).test(new URL(response.url()).pathname) && response.request().method() === 'POST';
          } catch (_) { return false; }
        }, { timeout: 12000 });
        const clickSave = page.locator('[data-s1="save"]').first().click();
        const [response] = await Promise.all([responsePromise, clickSave]);
        const measureEntry = await waitUntil(() => ctx.measureLog.slice(saveStart).find((item) => item.done), 5000, 'measure response body logged', 40);
        await measureEntry.promise;
        assert(response.status() === 200 && measureEntry.status === 200, `Explicit save returned HTTP ${measureEntry.status}`);
        assert(ctx.measureLog.length - saveStart === 1, `Explicit save issued ${ctx.measureLog.length - saveStart} measure requests, expected exactly 1`);
        const requestBody = measureEntry.requestJson;
        assert(requestBody && typeof requestBody === 'object', 'Measure request body is not JSON object');
        assert(Object.keys(requestBody).sort().join(',') === 'idx,value', `Measure request keys must be {idx,value}, got ${Object.keys(requestBody).join(',')}`);
        assert(Number(requestBody.idx) === ctx.vppIdx, `Measure idx ${requestBody.idx} != vpp field idx ${ctx.vppIdx}`);
        const measureValue = typeof requestBody.value === 'string' ? Number(requestBody.value) : requestBody.value;
        assert(isFiniteNumber(measureValue) && Math.abs(measureValue - 1.69) <= 0.005, `Measure value ${requestBody.value} is not the unchanged nominal reading ~1.69`);
        const result = measureEntry.responseJson;
        assert(result && result.status === 'inside', `Save response status is ${result && result.status}, expected inside`);
        assert(Math.abs(result.value - 1.69) <= 0.005, `Save response value changed: ${result.value}`);
        const savedUi = await waitForSavedUi(page, 3000);
        assert(savedUi && savedUi.ok, `UI does not reflect saved nominal reading/state: ${JSON.stringify(savedUi)}`, savedUi);
        await sleep(250);
        const afterSave = helperDbSnapshot(ctx, tools, 'student', ctx.rcId);
        ctx.dbSnapshots.afterSave = afterSave;
        assert(afterSave.measurement_count === 1, `Expected exactly one DB measurement after explicit save, got ${afterSave.measurement_count}`, afterSave);
        assert(afterSave.measurements[0].idx === ctx.vppIdx, `Stored measurement idx ${afterSave.measurements[0].idx} != ${ctx.vppIdx}`);
        assert(Math.abs(afterSave.measurements[0].value - 1.69) <= 0.005 && afterSave.measurements[0].status === 'inside', `Stored measurement is not the nominal 1.69 inside reading: ${JSON.stringify(afterSave.measurements[0])}`);
        await recordShot(ctx, page, 'integrated-saved-1366.png');
        // Reload the real app and verify persistence with no automatic new write.
        await page.reload({ waitUntil: 'domcontentloaded', timeout: 30000 });
        await sleep(400);
        if (await page.locator('#signin').isVisible().catch(() => false)) {
          const pw = await demoPasswordFromLogin(page);
          if (!ctx.secrets.includes(pw)) ctx.secrets.push(pw);
          await signIn(page, ctx, 'student', pw);
          const newToken = await getAccountToken(page);
          if (newToken) {
            ctx.secrets.push(newToken);
            ctx.studentToken = newToken;
          }
        }
        await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 12000 });
        const reopened = await openWorkspace(page, ctx);
        if (reopened.entry) {
          await validatePreviewEntry(ctx, tools, reopened.entry, 'post-reload nominal preview', { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null });
        }
        // The workspace history is explicitly session-local and starts
        // neutral; the persistent record must be proven by the API/DB and the
        // classic bench UI (next check), with no automatic replay or save.
        const reopenedUi = await page.evaluate(() => {
          const r = document.querySelector('[data-s1="r"]');
          const hz = document.querySelector('[data-s1="hz"]');
          const reading = document.querySelector('[data-s1="reading"]');
          const result = document.querySelector('[data-s1="result"]');
          return {
            r: r ? r.value : null,
            hz: hz ? hz.value : null,
            reading: reading ? reading.value : null,
            verdict: result ? result.getAttribute('data-verdict') : null,
            historyRows: document.querySelectorAll('[data-s1="history"] .s1w-history-row').length,
            hasSaveAction: Boolean(document.querySelector('[data-s1="save"]')),
          };
        });
        const reopenedSave = await saveInfo(page);
        assert(reopenedUi.r === '1000' && reopenedUi.hz === '1000' && reopenedUi.reading === '' && reopenedUi.verdict === 'preview' && reopenedUi.historyRows === 0 && reopenedSave.blocked,
          `Reopened workspace after reload is not a fresh neutral session: ${JSON.stringify({ reopenedUi, reopenedSave })}`, { reopenedUi, reopenedSave });
        const detailAfter = await apiRequest(ctx, ctx.studentToken, 'GET', `/api/labs/${ctx.rcId}/`);
        assert(detailAfter.status === 200 && detailAfter.json, `Detail API after reload failed HTTP ${detailAfter.status}`);
        const history = Array.isArray(detailAfter.json.history) ? detailAfter.json.history : [];
        const storedOk = history.some((item) => item.idx === ctx.vppIdx && Math.abs(item.value - 1.69) <= 0.005)
          || (detailAfter.json.values && Object.values(detailAfter.json.values).some((item) => Math.abs(Number(item.value) - 1.69) <= 0.005));
        assert(storedOk, 'Detail API history/values do not contain the saved nominal reading after reload', { history: history.slice(0, 5) });
        const afterReload = helperDbSnapshot(ctx, tools, 'student', ctx.rcId);
        ctx.dbSnapshots.afterReload = afterReload;
        assert(afterReload.measurement_count === 1, `Reload/auto-preview created extra measurements: count ${afterReload.measurement_count}`);
        assert(ctx.measureLog.length === 1, `Total /measure/ requests after reload is ${ctx.measureLog.length}, expected exactly 1`);
        ctx.savedPersisted = true;
        evidence.explicitSave = { save, request: requestBody, response: { status: result.status, value: result.value, expected: result.expected, error: result.error, attempts: result.attempts }, beforeSave, afterSave, reopenedUi, detailHistoryCount: history.length, afterReload, totalMeasureRequests: ctx.measureLog.length };
        return { summary: `explicit save sent one POST /measure/ {idx:${requestBody.idx}, value:${requestBody.value}}; survives reload with one DB measurement`, value: requestBody.value, afterReload: afterReload.measurement_count };
      });

      await run.check('integrated.classic_history_access', async () => {
        await ensureWorkspace(page, ctx);
        const classic = page.locator('[data-s1="classic"]').first();
        assert(await classic.count() && await classic.isVisible().catch(() => false), 'Compact classic-bench affordance [data-s1="classic"] is not visible');
        await classic.click();
        await page.waitForSelector('.tabs', { state: 'visible', timeout: 12000 });
        await sleep(250);
        const tabs = await page.locator('.tabs button').allTextContents();
        assert(tabs.length >= 6, `Classic bench from workspace has ${tabs.length} tabs, expected original student tabs`);
        const active = await page.locator('.tabs button.active').first().textContent().catch(() => '');
        assert(/Measurements/i.test(active || ''), `Classic bench did not open Measurements tab by default (active: ${active})`);
        const historyVisible = await page.evaluate(() => {
          const hist = document.getElementById('hist');
          const details = hist ? hist.closest('details') : null;
          if (details && !details.open) details.open = true;
          const text = hist ? (hist.innerText || hist.textContent || '').replace(/\s+/g, ' ') : '';
          return { exists: Boolean(hist), text: text.slice(0, 300), hasSaved: /1\.69/.test(text) && /Output swing|reading/i.test(text) };
        });
        assert(historyVisible.exists && historyVisible.hasSaved, `Classic bench history does not show saved reading: ${JSON.stringify(historyVisible)}`, historyVisible);
        const workspaceGone = !(await isVisible(page, '[data-s1="workspace"]'));
        assert(workspaceGone, 'Workspace still visible after opening classic bench');
        await recordShot(ctx, page, 'integrated-classic-history-1366.png');
        await legacyBackToHome(page, ctx);
        const openers = await countVisible(page, '[data-open-lab]');
        assert(openers === 3, `Returning from classic bench did not restore featured home (${openers} openers)`);
        evidence.classicHistory = { tabs, active, historyVisible, openers };
        return { summary: 'classic tab opens original 6-tab bench on Measurements with saved reading history; back returns to featured home', tabs: tabs.length, history: historyVisible.text };
      });

      await run.check('integrated.reduced_motion', async () => {
        const reduced = await ctx.context.newPage();
        attachPageMonitoring(ctx, reduced, 'reduced');
        try {
          await reduced.emulateMedia({ reducedMotion: 'reduce' });
          await reduced.setViewportSize({ width: 1366, height: 768 });
          await waitForAppReady(reduced, ctx);
          const pw = await demoPasswordFromLogin(reduced);
          if (!ctx.secrets.includes(pw)) ctx.secrets.push(pw);
          await signIn(reduced, ctx, 'student', pw);
          const newToken = await getAccountToken(reduced);
          if (newToken) ctx.secrets.push(newToken);
          void pw;
          await reduced.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 12000 });
          await sleep(300);
          const media = await reduced.evaluate(() => ({ reduce: matchMedia('(prefers-reduced-motion: reduce)').matches, animations: document.getAnimations({ subtree: true }).length }));
          assert(media.reduce === true, 'Reduced-motion media emulation is not active');
          await recordShot(ctx, reduced, 'reduced-motion-home-1366.png');
          await startRecorder(reduced, 850);
          const startOpen = ctx.previewLog.length;
          await reduced.locator('[data-open-lab="rc-lowpass"]').click();
          await reduced.waitForSelector('[data-s1="workspace"]', { state: 'visible', timeout: 12000 });
          const entry = await waitForPreviewEntry(ctx, startOpen, (body) => body.resistance_ohm === 1000 && body.frequency_hz === 1000 && (body.reading_vpp ?? null) === null, 7000).catch(() => null);
          if (entry) await entry.promise;
          await sleep(600);
          const entryMotion = motionSummary(await stopRecorder(reduced));
          const entryLong = entryMotion.animations.filter((item) => item.everRunning && (item.durationMs === 'infinite' || (typeof item.durationMs === 'number' && item.durationMs > 40)));
          assert(entryLong.length === 0, `Reduced motion still played entry animations: ${JSON.stringify(entryLong)}`, { animations: entryMotion.animations });
          await recordShot(ctx, reduced, 'reduced-motion-workspace-1366.png');
          const hz = reduced.locator('[data-s1="hz"]');
          await hz.click();
          await hz.fill('100');
          await startRecorder(reduced, 500);
          const startHz = ctx.previewLog.length;
          await hz.press('Enter');
          const hzEntry = await waitForPreviewEntry(ctx, startHz, (body) => body.resistance_ohm === 1000 && body.frequency_hz === 100 && (body.reading_vpp ?? null) === null, 6000).catch(() => null);
          if (hzEntry) await hzEntry.promise;
          await sleep(320);
          const feedbackMotion = motionSummary(await stopRecorder(reduced));
          const feedbackLong = feedbackMotion.animations.filter((item) => item.everRunning && (item.durationMs === 'infinite' || (typeof item.durationMs === 'number' && item.durationMs > 40)));
          assert(feedbackLong.length === 0, `Reduced motion still played guidance/preview animations: ${JSON.stringify(feedbackLong)}`, { animations: feedbackMotion.animations });
          const reading = reduced.locator('[data-s1="reading"]');
          await reading.click();
          await reading.fill('2.0');
          await startRecorder(reduced, 650);
          const startCheck = ctx.previewLog.length;
          await reading.press('Enter');
          const checkEntry = await waitForPreviewEntry(ctx, startCheck, (body) => body.resistance_ohm === 1000 && body.frequency_hz === 100 && isFiniteNumber(body.reading_vpp), 6000);
          await checkEntry.promise;
          await validatePreviewEntry(ctx, tools, checkEntry, 'reduced motion ambiguous check', { resistance_ohm: 1000, frequency_hz: 100, reading_vpp: 2.0 });
          await reduced.waitForFunction(() => document.querySelector('[data-s1="result"]')?.getAttribute('data-verdict') === 'inconclusive', null, { timeout: 4000 });
          await recordShot(ctx, reduced, 'reduced-motion-ambiguous-1366.png');
          await sleep(420);
          const checkMotion = motionSummary(await stopRecorder(reduced));
          const checkLong = checkMotion.animations.filter((item) => item.everRunning && (item.durationMs === 'infinite' || (typeof item.durationMs === 'number' && item.durationMs > 40)));
          assert(checkLong.length === 0, `Reduced motion still played verdict animations: ${JSON.stringify(checkLong)}`, { animations: checkMotion.animations });
          const probeBefore = await reduced.evaluate(() => document.querySelector('[data-probe="in"]')?.getAttribute('aria-pressed'));
          await clickProbe(reduced, 'in');
          await sleep(80);
          const probeAfter = await reduced.evaluate(() => document.querySelector('[data-probe="in"]')?.getAttribute('aria-pressed'));
          assert(probeBefore === 'false' && probeAfter === 'true', 'Reduced-motion probe switching failed');
          const returnStart = Date.now();
          await reduced.locator('[data-s1="home-link"]').focus();
          await reduced.keyboard.press('Enter');
          await reduced.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 12000 });
          const returnMs = Date.now() - returnStart;
          await sleep(250);
          const runningReduced = await reduced.evaluate(() => document.getAnimations({ subtree: true }).filter((a) => a.playState === 'running').length);
          assert(runningReduced === 0, `${runningReduced} animation still running under reduced motion after return`);
          const reducedEvidence = { media, entryMotion, feedbackMotion, checkMotion, returnMs, screenshots: ['reduced-motion-home-1366.png', 'reduced-motion-workspace-1366.png', 'reduced-motion-ambiguous-1366.png'] };
          const file = path.join(ctx.shotsDir, 'reduced-motion-evidence.json');
          fs.writeFileSync(file, `${JSON.stringify(redactDeep(reducedEvidence, ctx.secrets), null, 2)}\n`, 'utf8');
          ctx.artifacts.push({ type: 'evidence', name: 'reduced-motion-evidence.json', path: path.relative(ROOT, file).replace(/\\/g, '/') });
          evidence.reducedMotion = { media, entryMotion: entryMotion.animations.length, feedbackMotion: feedbackMotion.animations.length, checkMotion: checkMotion.animations.length, returnMs, screenshots: reducedEvidence.screenshots };
          return { summary: `prefers-reduced-motion skips entry/feedback/verdict motion; interactions still work; return ${returnMs}ms; screenshots + JSON saved`, returnMs };
        } finally {
          await reduced.close().catch(() => {});
        }
      });

      await run.check('integrated.hidden_document_motion_skip', async () => {
        await ensureHome(page, ctx);
        await page.setViewportSize({ width: 1366, height: 768 });
        await sleep(250);
        try {
          await page.evaluate(() => {
            window.__s1HiddenDesc = {
              hidden: Object.getOwnPropertyDescriptor(Document.prototype, 'hidden'),
              visibilityState: Object.getOwnPropertyDescriptor(Document.prototype, 'visibilityState'),
            };
            Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
            Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
            document.dispatchEvent(new Event('visibilitychange'));
          });
          await startRecorder(page, 750);
          const start = ctx.previewLog.length;
          await page.locator('[data-open-lab="rc-lowpass"]').click();
          await page.waitForSelector('[data-s1="workspace"]', { state: 'visible', timeout: 12000 });
          const entry = await waitForPreviewEntry(ctx, start, (body) => body.resistance_ohm === 1000 && body.frequency_hz === 1000 && (body.reading_vpp ?? null) === null, 7000).catch(() => null);
          if (entry) await entry.promise;
          await sleep(560);
          const motion = motionSummary(await stopRecorder(page));
          const longMotion = motion.animations.filter((item) => item.everRunning && (item.durationMs === 'infinite' || (typeof item.durationMs === 'number' && item.durationMs > 50)));
          assert(longMotion.length === 0, `Hidden document still played motion: ${JSON.stringify(longMotion)}`, { animations: motion.animations });
          const hiddenWorkspace = await isVisible(page, '[data-s1="workspace"]');
          assert(hiddenWorkspace, 'Workspace did not load while document visibility was hidden');
          evidence.hiddenMotion = { animations: motion.animations.length, longMotion: longMotion.length, hiddenWorkspace, note: 'Document visibility state was overridden in the page as a DOM simulation; no network interception was used.' };
          return { summary: 'hidden-document motion skipped when visibilityState is hidden (DOM-level visibility simulation); workspace still functional', animations: motion.animations.length };
        } finally {
          await page.evaluate(() => {
            try {
              delete document.hidden;
              delete document.visibilityState;
              if (window.__s1HiddenDesc) {
                if (window.__s1HiddenDesc.hidden) Object.defineProperty(Document.prototype, 'hidden', window.__s1HiddenDesc.hidden);
                if (window.__s1HiddenDesc.visibilityState) Object.defineProperty(Document.prototype, 'visibilityState', window.__s1HiddenDesc.visibilityState);
                delete window.__s1HiddenDesc;
              }
              document.dispatchEvent(new Event('visibilitychange'));
            } catch (_) { /* ignore */ }
          });
          await sleep(200);
          await ensureHome(page, ctx).catch(() => {});
        }
      });

      await run.check('integrated.responsive_layout', async () => {
        const viewports = [
          { width: 390, height: 844, name: '390x844' },
          { width: 768, height: 1024, name: '768x1024' },
          { width: 1366, height: 768, name: '1366x768' },
          { width: 1920, height: 1080, name: '1920x1080' },
        ];
        const results = [];
        const problems = [];
        await ensureHome(page, ctx);
        for (const vp of viewports) {
          await page.setViewportSize({ width: vp.width, height: vp.height });
          await sleep(200);
          await ensureHome(page, ctx);
          await page.evaluate(() => window.scrollTo(0, 0));
          await sleep(220);
          const overflowHome = await overflowReport(page);
          const homeInfo = await inspectHome(page);
          const headerHeight = homeInfo && homeInfo.headerRect ? Math.round(homeInfo.headerRect.height * 100) / 100 : null;
          const homeShot = await recordShot(ctx, page, `home-${vp.name}.png`);
          if (overflowHome.horizontalOverflow || overflowHome.offenders.length > 0) {
            problems.push(`home@${vp.name}: overflow ${overflowHome.docScrollWidth}>${vp.width} offenders=${JSON.stringify(overflowHome.offenders.slice(0, 3))}`);
          }
          if (headerHeight !== null && (headerHeight < 59.5 || headerHeight > 64.5)) problems.push(`home@${vp.name}: header height ${headerHeight}px outside 60-64px`);
          if (vp.width === 1920 && homeInfo) {
            const rect = homeInfo.contentRect || homeInfo.rootRect;
            if (rect.width > 1226) problems.push(`home@1920: content width ${rect.width}px exceeds 1220px max`);
            if (Math.abs((rect.left + rect.width / 2) - vp.width / 2) > 8) problems.push(`home@1920: content is not centered (left ${rect.left}, width ${rect.width})`);
          }
          if (vp.width === 390 && homeInfo) {
            const rect = homeInfo.contentRect || homeInfo.rootRect;
            // Measure gutters inside the layout viewport (clientWidth excludes
            // the desktop scrollbar rail instead of counting it as gutter).
            const layout = await page.evaluate(() => ({
              clientWidth: document.documentElement.clientWidth,
              innerWidth: window.innerWidth,
            }));
            const left = rect.left;
            const right = layout.clientWidth - rect.right;
            if (left < 9 || left > 26 || right < 9 || right > 26) problems.push(`home@390: horizontal gutters ${left.toFixed(1)}/${right.toFixed(1)}px are not ~16px (layout ${layout.clientWidth}/${layout.innerWidth})`);
          }
          // Expand other labs for an extra overflow + visual check, then collapse.
          try {
            const controlNow = await otherLabsControlInfo(page);
            const before = await legacyInteractiveReport(page);
            if (controlNow && controlNow.ariaExpanded !== 'true' && !controlNow.open && before.cards === 0 && before.onclicks === 0) {
              await clickOtherLabs(page);
              await sleep(250);
              const overflowExpanded = await overflowReport(page);
              if (overflowExpanded.horizontalOverflow || overflowExpanded.offenders.length > 0) {
                problems.push(`other-labs@${vp.name}: overflow ${overflowExpanded.docScrollWidth}>${vp.width}`);
              }
              await recordShot(ctx, page, `home-other-labs-${vp.name}.png`);
              await clickOtherLabs(page);
              await sleep(180);
            }
          } catch (_) { /* expansion is asserted separately */ }
          await ensureHome(page, ctx);
          await openWorkspace(page, ctx);
          await page.evaluate(() => window.scrollTo(0, 0));
          await sleep(320);
          const overflowWorkspace = await overflowReport(page);
          const scopeInfo = await inspectScope(page);
          await recordShot(ctx, page, `workspace-${vp.name}.png`);
          if (overflowWorkspace.horizontalOverflow || overflowWorkspace.offenders.length > 0) {
            problems.push(`workspace@${vp.name}: overflow ${overflowWorkspace.docScrollWidth}>${vp.width} offenders=${JSON.stringify(overflowWorkspace.offenders.slice(0, 3))}`);
          }
          if (scopeInfo) {
            const { instRect, scopeRect, schematicRect } = scopeInfo;
            const sideBySide = scopeRect.left >= instRect.left + instRect.width * 0.25 && scopeRect.left <= instRect.left + instRect.width * 0.45 && scopeRect.width >= instRect.width * 0.5;
            const stacked = scopeRect.left <= instRect.left + instRect.width * 0.12 && scopeRect.width >= instRect.width * 0.85 && scopeRect.top >= instRect.top + 40;
            if (vp.width >= 1000 && !sideBySide) problems.push(`workspace@${vp.name}: desktop instrument is not side-by-side (~1/3 schematic, 2/3 scope)`);
            if (vp.width === 390 && !stacked) problems.push(`workspace@390: instrument is not stacked readably (scope ${JSON.stringify(scopeRect)}, inst ${JSON.stringify(instRect)})`);
            if (vp.width === 768 && !sideBySide && !stacked) problems.push('workspace@768: instrument panes neither side-by-side nor cleanly stacked');
            if (vp.width >= 1000 && (instRect.height < 280 || instRect.height > 395)) problems.push(`workspace@${vp.name}: instrument height ${instRect.height}px outside target 300-365px tolerance`);
            if (vp.width === 390 && (scopeRect.width < 250 || scopeRect.height < 120)) problems.push(`workspace@390: scope too small (${scopeRect.width}x${scopeRect.height})`);
            if (schematicRect && scopeRect && !(schematicRect.right <= scopeRect.left + 1.5 || schematicRect.bottom <= scopeRect.top + 1.5 || scopeRect.bottom <= schematicRect.top + 1.5)) {
              problems.push(`workspace@${vp.name}: schematic and scope panes overlap`);
            }
            if (vp.width === 1366 && vp.height === 768) {
              const primary = await page.evaluate(() => {
                const checkEl = document.querySelector('[data-s1="check"]');
                const readingEl = document.querySelector('[data-s1="reading"]');
                const c = checkEl.getBoundingClientRect();
                const r = readingEl.getBoundingClientRect();
                return { checkTop: c.top, checkBottom: c.bottom, readingTop: r.top, readingBottom: r.bottom, height: innerHeight, checkVisible: c.top >= 0 && c.bottom <= innerHeight + 0.5, readingVisible: r.top >= 0 && r.bottom <= innerHeight + 0.5 };
              });
              if (!primary.checkVisible || !primary.readingVisible) problems.push(`workspace@1366x768: primary reading/check action not visible without scroll: ${JSON.stringify(primary)}`);
            }
            results.push({ viewport: vp.name, overflowHome: overflowHome.horizontalOverflow, overflowWorkspace: overflowWorkspace.horizontalOverflow, headerHeight, instRect, scopeRect, schematicRect, layout: vp.width >= 1000 ? (sideBySide ? 'side-by-side' : 'invalid-desktop') : (stacked ? 'stacked' : (sideBySide ? 'side-by-side' : 'invalid')), homeShot: path.basename(homeShot) });
          } else {
            problems.push(`workspace@${vp.name}: instrument/scope missing`);
          }
          if (vp.width === 390 || vp.width === 1366) {
            await page.locator('[data-s1="reset"]').click();
            await sleep(300);
            const hzLoc = page.locator('[data-s1="hz"]');
            await hzLoc.click();
            await hzLoc.fill('100');
            await hzLoc.press('Enter');
            await sleep(350);
            await checkReading(page, ctx, 2.0, { resistance_ohm: 1000, frequency_hz: 100 }, 'enter');
            await sleep(220);
            await page.locator('[data-s1="result"]').scrollIntoViewIfNeeded().catch(() => {});
            const ambiguousShot = await recordShot(ctx, page, `workspace-ambiguous-${vp.name}.png`);
            await page.locator('[data-s1="reset"]').click();
            await sleep(300);
            const check = await checkReading(page, ctx, 1.69, { resistance_ohm: 1000, frequency_hz: 1000 }, 'enter');
            await validatePreviewEntry(ctx, tools, check.entry, `responsive ${vp.name} consistent check`, { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: 1.69 });
            await observeVerdict(page, ctx, check.entry, `responsive ${vp.name} consistent`);
            await sleep(220);
            await page.locator('[data-s1="result"]').scrollIntoViewIfNeeded().catch(() => {});
            await recordShot(ctx, page, `workspace-consistent-${vp.name}.png`);
            results[results.length - 1].ambiguousShot = path.basename(ambiguousShot);
            await page.locator('[data-s1="reset"]').click();
            await sleep(240);
          }
          await ensureHome(page, ctx);
        }
        // Extra overflow probes: 360px edge and 683px (~200% zoom of 1366px).
        const extra = [];
        for (const vp of [{ width: 360, height: 740, name: '360x740' }, { width: 683, height: 768, name: '683x768-zoom' }]) {
          await page.setViewportSize({ width: vp.width, height: vp.height });
          await sleep(180);
          await ensureHome(page, ctx);
          await sleep(180);
          const homeOverflow = await overflowReport(page);
          await openWorkspace(page, ctx);
          await sleep(260);
          const wsOverflow = await overflowReport(page);
          if (homeOverflow.horizontalOverflow || homeOverflow.offenders.length || wsOverflow.horizontalOverflow || wsOverflow.offenders.length) {
            problems.push(`${vp.name}: overflow home=${JSON.stringify(homeOverflow.offenders.slice(0, 2))} workspace=${JSON.stringify(wsOverflow.offenders.slice(0, 2))}`);
          }
          extra.push({ viewport: vp.name, homeOverflow: homeOverflow.horizontalOverflow, workspaceOverflow: wsOverflow.horizontalOverflow });
          await ensureHome(page, ctx);
        }
        await page.setViewportSize({ width: 1366, height: 768 });
        await ensureHome(page, ctx);
        assert(problems.length === 0, `Responsive/layout problems: ${problems.slice(0, 6).join('; ')}`, { problems, results, extra });
        evidence.responsive = { results, extra, screenshots: ctx.artifacts.filter((item) => item.type === 'screenshot' && /(home|workspace)-/.test(item.name)).map((item) => item.name) };
        return { summary: `no overflow at 360/390/683/768/1366/1920; instrument geometry, header, gutters and primary action pass at 4 required widths; ${results.length} viewport screenshots saved`, results, extra };
      });

      await run.check('integrated.mobile_hit_targets', async () => {
        await page.setViewportSize({ width: 390, height: 844 });
        await sleep(200);
        await ensureHome(page, ctx);
        await sleep(220);
        const homeTargets = await inspectTargets(page, ['#header', '[data-s1="home"]']);
        await ensureWorkspace(page, ctx);
        await sleep(300);
        const workspaceTargets = await inspectTargets(page, ['#header', '[data-s1="workspace"]']);
        const all = [...homeTargets.map((item) => ({ ...item, screen: 'home' })), ...workspaceTargets.map((item) => ({ ...item, screen: 'workspace' }))];
        const violations = all.filter((item) => item.width < 43.5 || item.height < 43.5);
        assert(all.length >= 8, `Too few interactive targets measured on mobile (${all.length})`);
        assert(violations.length === 0, `Mobile hit targets below 44x44px: ${violations.slice(0, 8).map((item) => `${item.screen}:${item.tag}${item.probe ? `[${item.probe}]` : ''}${item.s1 ? `[${item.s1}]` : ''} "${item.name.slice(0, 30)}" ${item.width}x${item.height}`).join('; ')}`, { violations, all });
        const minWidth = Math.min(...all.map((item) => item.width));
        const minHeight = Math.min(...all.map((item) => item.height));
        evidence.hitTargets = { count: all.length, minWidth, minHeight, targets: all.map((item) => ({ screen: item.screen, tag: item.tag, s1: item.s1, probe: item.probe, name: item.name.slice(0, 40), width: item.width, height: item.height })) };
        await ensureHome(page, ctx);
        await recordShot(ctx, page, 'mobile-home-390x844-final.png');
        await page.setViewportSize({ width: 1366, height: 768 });
        return { summary: `${all.length} visible mobile targets all >=44x44px (min ${minWidth}x${minHeight})`, count: all.length, minWidth, minHeight };
      });

      await run.check('integrated.touch_interaction', async () => {
        await page.setViewportSize({ width: 390, height: 844 });
        await ensureHome(page, ctx);
        await sleep(220);
        const cdp = await ctx.context.newCDPSession(page);
        await cdp.send('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 1 });
        try {
          await touchTap(page, ctx, '[data-open-lab="rc-lowpass"]');
          await page.waitForSelector('[data-s1="workspace"]', { state: 'visible', timeout: 12000 });
          await sleep(300);
          const beforeProbe = await page.evaluate(() => document.querySelector('[data-probe="in"]')?.getAttribute('aria-pressed'));
          const probeSelector = await page.evaluate(() => {
            const probe = document.querySelector('[data-probe="in"]');
            if (!probe) return null;
            if (probe.matches('button, [role="button"]') && !probe.closest('svg')) return '[data-probe="in"]';
            const child = probe.querySelector('circle, rect, ellipse');
            if (child) {
              const tag = child.tagName.toLowerCase();
              return `[data-probe="in"] ${tag}`;
            }
            return '[data-probe="in"]';
          });
          await touchTap(page, ctx, probeSelector || '[data-probe="in"]');
          await waitUntil(() => page.evaluate(() => document.querySelector('[data-probe="in"]')?.getAttribute('aria-pressed') === 'true'), 2000, 'touch probe IN activation', 40);
          const afterProbe = await page.evaluate(() => document.querySelector('[data-probe="in"]')?.getAttribute('aria-pressed'));
          assert(beforeProbe === 'false' && afterProbe === 'true', `Touch tap on probe did not toggle aria-pressed (${beforeProbe} -> ${afterProbe})`);
          await touchTap(page, ctx, '[data-s1="home-link"]');
          await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 10000 });
          const homeAgain = await countVisible(page, '[data-open-lab]');
          assert(homeAgain === 3, `Touch navigation back to home shows ${homeAgain} featured openers`);
          evidence.touch = { opened: true, probeBefore: beforeProbe, probeAfter: afterProbe, homeAgain };
          return { summary: 'real CDP touch taps open workspace, toggle probe, and return home at 390px', homeAgain };
        } finally {
          await cdp.send('Emulation.setTouchEmulationEnabled', { enabled: false }).catch(() => {});
        }
      });
    }
  }

  await run.check('integrated.instructor_role_access', async () => {
    assert(ctx.studentToken && ctx.rcId, 'Cannot verify instructor/student role access for the RC lab because student session/catalog showcase context is missing');
    const staffPage = await ctx.context.newPage();
    attachPageMonitoring(ctx, staffPage, 'instructor');
    try {
      await staffPage.setViewportSize({ width: 1366, height: 768 });
      await waitForAppReady(staffPage, ctx);
      const pw = await demoPasswordFromLogin(staffPage);
      if (!ctx.secrets.includes(pw)) ctx.secrets.push(pw);
      await signIn(staffPage, ctx, 'instructor', pw);
      await staffPage.waitForSelector('.experiment', { state: 'visible', timeout: 12000 });
      const staffHome = await staffPage.evaluate(() => ({
        header: (document.getElementById('header')?.innerText || '').replace(/\s+/g, ' ').trim(),
        cards: document.querySelectorAll('.experiment').length,
        s1Home: Boolean(document.querySelector('[data-s1="home"]')),
        workspace: Boolean(document.querySelector('[data-s1="workspace"]')),
        hasNew: [...document.querySelectorAll('button')].some((el) => /New experiment/i.test(el.textContent || '')),
        hasStaffAction: [...document.querySelectorAll('.experiment button')].some((el) => /View results|Manage lab/i.test(el.textContent || '')),
        bodyText: (document.body.innerText || '').slice(0, 300),
      }));
      assert(/instructor/i.test(staffHome.header), `Instructor header missing: ${staffHome.header.slice(0, 100)}`);
      assert(staffHome.cards >= 16, `Instructor legacy workspace shows only ${staffHome.cards} cards`);
      assert(!staffHome.s1Home && !staffHome.workspace, 'Instructor account was routed into the student showcase/workspace instead of existing staff home');
      assert(staffHome.hasNew && staffHome.hasStaffAction, 'Instructor teaching workspace lacks New experiment / staff card actions');
      const staffCard = await staffPage.evaluate((rcId) => {
        const buttons = [...document.querySelectorAll('.experiment button')];
        const target = buttons.find((button) => {
          const card = button.closest('.experiment');
          return card && ((button.getAttribute('onclick') || '').includes(`openLab(${rcId}`) || card.querySelector('[onclick*="openLab("]')?.getAttribute('onclick')?.includes(`openLab(${rcId}`));
        });
        if (!target) return false;
        target.click();
        return true;
      }, ctx.rcId);
      assert(staffCard, `Could not find staff card action for RC lab id ${ctx.rcId}`);
      await staffPage.waitForSelector('.tabs', { state: 'visible', timeout: 12000 });
      await staffPage.waitForFunction(() => [...document.querySelectorAll('.tabs button')].some((b) => /Class results/i.test(b.textContent)), null, { timeout: 8000 });
      const staffTabs = await staffPage.locator('.tabs button').allTextContents();
      assert(staffTabs.some((name) => /Class results/i.test(name)) && staffTabs.some((name) => /Review & edit/i.test(name)), `Staff bench missing original instructor tabs: ${staffTabs.join(', ')}`);
      assert(!(await isVisible(staffPage, '[data-s1="workspace"]')), 'Instructor opening RC mounted the student RC workspace');
      await staffPage.waitForSelector('#content', { state: 'visible', timeout: 8000 });
      const staffContent = (await staffPage.locator('#content').textContent() || '').trim();
      assert(staffContent.length > 20, 'Instructor class results view is empty');
      await recordShot(ctx, staffPage, 'instructor-1366.png');
      const loginInstructor = await apiRequest(ctx, '', 'POST', '/api/login/', { username: 'instructor', password: pw });
      assert(loginInstructor.status === 200 && loginInstructor.json && loginInstructor.json.token, `Instructor API login failed HTTP ${loginInstructor.status}`);
      const instructorToken = String(loginInstructor.json.token);
      ctx.secrets.push(instructorToken);
      ctx.instructorToken = instructorToken;
      const studentSave = await apiRequest(ctx, ctx.studentToken, 'POST', '/api/studio/save/', {});
      assert(studentSave.status === 403, `Student unexpectedly allowed to POST /api/studio/save/ (HTTP ${studentSave.status})`);
      const studentRelease = await apiRequest(ctx, ctx.studentToken, 'POST', '/api/studio/release/', { id: ctx.rcId, released: false });
      assert(studentRelease.status === 403, `Student unexpectedly allowed to POST /api/studio/release/ (HTTP ${studentRelease.status})`);
      const instructorMeasure = await apiRequest(ctx, instructorToken, 'POST', `/api/labs/${ctx.rcId}/measure/`, { idx: ctx.vppIdx, value: 1.69 });
      assert(instructorMeasure.status === 403, `Instructor unexpectedly allowed student /measure/ endpoint (HTTP ${instructorMeasure.status})`);
      const instructorDetail = await apiRequest(ctx, instructorToken, 'GET', `/api/labs/${ctx.rcId}/`);
      assert(instructorDetail.status === 200 && instructorDetail.json, `Instructor detail failed HTTP ${instructorDetail.status}`);
      assert(Array.isArray(instructorDetail.json.readings) && instructorDetail.json.readings.every((item) => 'expected' in item), 'Instructor detail no longer includes expected targets for review');
      assert(instructorDetail.json.stats && typeof instructorDetail.json.stats === 'object', 'Instructor detail lacks class stats');
      const staffSnap = helperDbSnapshot(ctx, tools, 'student', ctx.rcId);
      assert(staffSnap.measurement_count === (ctx.savedPersisted ? 1 : 0), `Role-access probes changed student measurements unexpectedly: ${staffSnap.measurement_count}`);
      evidence.instructor = { staffHome, staffTabs: staffTabs.length, staffContentLength: staffContent.length, roleStatuses: { studentStudioSave: studentSave.status, studentStudioRelease: studentRelease.status, instructorMeasure: instructorMeasure.status, instructorDetail: instructorDetail.status }, staffSnap };
      return { summary: `instructor UI keeps teaching workspace + Class results/Review & edit; role APIs enforce 403 (${studentSave.status}/${studentRelease.status}/${instructorMeasure.status})`, staffTabs: staffTabs.length };
    } finally {
      await staffPage.close().catch(() => {});
    }
  });

  if (!previewWorking || !ctx.rcDetail || !ctx.instructorToken || !ctx.studentToken) {
    run.block(
      'integrated.exam_rejection_no_leak',
      'practice RC preview endpoint or role tokens are unavailable, so policy-based Exam rejection cannot be distinguished from a missing route',
      { previewWorking },
    );
  } else await run.check('integrated.exam_rejection_no_leak', async () => {
    const detail = ctx.rcDetail;
    const examTitle = `S1 Gate Exam ${Date.now()}`;
    const payload = {
      title: examTitle,
      summary: detail.summary,
      netlist: detail.netlist,
      config: { ...detail.config },
      readings: (detail.readings || []).map((item) => {
        const field = { metric: item.metric, label: item.label, tolerance: item.tolerance ?? 5 };
        if (item.absolute !== undefined) field.absolute = item.absolute;
        if (item.frequency !== undefined) field.frequency = item.frequency;
        if (item.setting !== undefined) field.setting = item.setting;
        return field;
      }),
      questions: [],
      mode: 'exam',
      policy: { ai_mode: 'hints_only', max_hints: 1, max_attempts: 2, hide_expected: true, allow_photo_metrics: false, allow_exploration: false, approved_hints: [] },
      published: true,
      confirmed: true,
      source: detail.source || 'S1 isolated exam gate fixture created through the real instructor studio route.',
    };
    const created = await apiRequest(ctx, ctx.instructorToken, 'POST', '/api/studio/save/', payload);
    assert(created.status === 200 && created.json && created.json.id, `Instructor studio save for Exam fixture failed HTTP ${created.status}: ${created.json && created.json.detail ? redactString(created.json.detail, ctx.secrets) : ''}`, { status: created.status });
    const examId = created.json.id;
    const studentDetail = await apiRequest(ctx, ctx.studentToken, 'GET', `/api/labs/${examId}/`);
    assert(studentDetail.status === 200 && studentDetail.json, `Student exam detail HTTP ${studentDetail.status}`);
    const rawDetail = studentDetail.text;
    const leakIssues = [];
    if (/"expected"\s*:/.test(rawDetail)) leakIssues.push('raw detail JSON exposes expected key');
    if (/"wave"\s*:/.test(rawDetail) || /"ac"\s*:/.test(rawDetail) || /"drive"\s*:/.test(rawDetail)) leakIssues.push('raw detail JSON exposes reference waveform keys');
    if (studentDetail.json.simulation && studentDetail.json.simulation.redacted !== true) leakIssues.push('exam simulation is not redacted');
    if (studentDetail.json.simulation && ('vpp' in studentDetail.json.simulation || 'wave' in studentDetail.json.simulation || 'ac' in studentDetail.json.simulation)) leakIssues.push('exam simulation leaks vpp/wave/ac');
    for (const reading of (studentDetail.json.readings || [])) {
      if ('expected' in reading || 'tolerance' in reading || 'limit' in reading) leakIssues.push('exam reading exposes expected/tolerance');
    }
    assert(leakIssues.length === 0, `Exam detail leaks target data: ${leakIssues.join('; ')}`, { leakIssues });
    const library = await apiRequest(ctx, ctx.studentToken, 'GET', '/api/labs/');
    const examCard = library.json && Array.isArray(library.json.items) ? library.json.items.find((item) => item.id === examId) : null;
    assert(examCard && examCard.mode === 'exam' && Array.isArray(examCard.mini) && examCard.mini.length === 0, 'Exam summary card missing or leaks mini reference waveform');
    const previewReject = [];
    for (const reading of [null, 1.69]) {
      const body = { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: reading };
      const response = await apiRequest(ctx, ctx.studentToken, 'POST', `/api/labs/${examId}/rc-preview/`, body);
      const raw = response.text || '';
      const forbiddenFields = ['"output_vpp"', '"input_band"', '"output_band"', '"drive"', '"wave"', '"phase_deg"', '"verdict"', '"suggested_hz"', '"reading_vpp"'];
      const foundForbidden = forbiddenFields.filter((token) => raw.includes(token));
      if (raw.includes('Unknown operation')) foundForbidden.push('Unknown operation');
      const detailStore = response.json && typeof response.json.detail === 'string' ? response.json.detail : '';
      const problems = [];
      if (response.status === 200) problems.push('HTTP 200');
      if (![400, 403, 404].includes(response.status)) problems.push(`unexpected HTTP ${response.status}`);
      if (!detailStore || !detailStore.trim()) problems.push('missing safe detail string');
      if (foundForbidden.length) problems.push(`leaked tokens: ${foundForbidden.join(', ')}`);
      if (response.json && typeof response.json === 'object') {
        for (const key of Object.keys(response.json)) {
          if (['output_vpp', 'input_band', 'output_band', 'drive', 'wave', 'phase_deg', 'verdict', 'suggested_hz', 'reading_vpp'].includes(key)) {
            problems.push(`leaked JSON key: ${key}`);
          }
        }
      }
      const targetNumber = Number(detail.simulation.vpp);
      if (Number.isFinite(targetNumber) && raw.includes(targetNumber.toFixed(4))) problems.push('leaked target voltage');
      if (problems.length) {
        previewReject.push({ reading, status: response.status, problems, detail: redactString(detailStore, ctx.secrets) });
      } else {
        previewReject.push({ reading, status: response.status, problems: [], detail: redactString(detailStore, ctx.secrets) });
      }
    }
    const rejectProblems = previewReject.flatMap((item) => item.problems);
    assert(rejectProblems.length === 0, `Exam rc-preview rejection leaked or was unsafe: ${rejectProblems.join('; ')}`, { previewReject });
    const practiceCheck = await apiRequest(ctx, ctx.studentToken, 'POST', `/api/labs/${ctx.rcId}/rc-preview/`, { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null });
    assert(practiceCheck.status === 200, `Practice RC preview stopped working while checking Exam rejection: HTTP ${practiceCheck.status}`);
    const instructorExam = await apiRequest(ctx, ctx.instructorToken, 'GET', `/api/labs/${examId}/`);
    assert(instructorExam.status === 200 && instructorExam.json && Array.isArray(instructorExam.json.readings) && instructorExam.json.readings.every((item) => 'expected' in item), 'Instructor cannot see full Exam detail for review');
    const snap = helperDbSnapshot(ctx, tools, 'student', ctx.rcId);
    assert(snap.measurement_count === (ctx.savedPersisted ? 1 : 0), `Exam probes changed RC measurements unexpectedly: ${snap.measurement_count}`);
    evidence.exam = { examId, titleLength: examTitle.length, studentDetailStatus: studentDetail.status, examCardMode: examCard.mode, examCardMiniLength: examCard.mini.length, previewReject, practiceCheckStatus: practiceCheck.status, instructorExamStatus: instructorExam.status };
    return { summary: `Exam detail redacts targets; student rc-preview rejected HTTP ${previewReject.map((item) => item.status).join('/')} with safe detail and no leaked signal/target; instructor review remains authorized`, previewReject };
  });

  await run.check('integrated.final_network_audit', async () => {
    await sleep(250);
    if (homeReady) await ensureHome(page, ctx).catch(() => {});
    await page.setViewportSize({ width: 1366, height: 768 }).catch(() => {});
    await sleep(180);
    const problems = [];
    if (ctx.pageErrors.length) problems.push(`page errors: ${JSON.stringify(ctx.pageErrors.slice(0, 3))}`);
    if (ctx.consoleErrors.length) problems.push(`console errors: ${JSON.stringify(ctx.consoleErrors.slice(0, 3))}`);
    const nonAbortFailures = ctx.requestFailures.filter((item) => !/ERR_ABORTED/i.test(item.error));
    if (nonAbortFailures.length) problems.push(`failed requests: ${JSON.stringify(nonAbortFailures.slice(0, 3))}`);
    if (ctx.externalRequests.length) problems.push(`non-loopback requests attempted: ${JSON.stringify(ctx.externalRequests.slice(0, 3))}`);
    const badResponses = ctx.network.filter((item) => item.status >= 400);
    if (badResponses.length) problems.push(`unexpected HTTP >=400 browser responses: ${JSON.stringify(badResponses.slice(0, 4))}`);
    const staticLoaded = new Map(ctx.network.filter((item) => item.path.startsWith('/static/')).map((item) => [item.path, item.status]));
    const missingAssets = S1_REQUIRED_ASSETS.filter((asset) => staticLoaded.get(asset) !== 200);
    if (missingAssets.length) problems.push(`missing new assets: ${missingAssets.join(', ')}`);
    const brokenStatic = ctx.network.filter((item) => item.path.startsWith('/static/') && item.status >= 400);
    if (brokenStatic.length) problems.push(`broken static assets: ${JSON.stringify(brokenStatic.slice(0, 4))}`);
    const pageAudit = await page.evaluate(() => {
      const images = [...document.querySelectorAll('img')].map((img) => ({ src: img.getAttribute('src') || '', ok: img.complete && img.naturalWidth > 0 }));
      const sheets = [...document.querySelectorAll('link[rel="stylesheet"]')].map((link) => ({ href: link.getAttribute('href') || '', loaded: Boolean(link.sheet) }));
      const scripts = [...document.scripts].map((script) => script.getAttribute('src') || '').filter(Boolean).map((src) => ({ src, loaded: performance.getEntriesByType('resource').some((entry) => entry.name.endsWith(src) || entry.name.includes(src)) }));
      const visibleButtons = [...document.querySelectorAll('button, [role="button"]')].filter((el) => {
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0 && getComputedStyle(el).display !== 'none' && !el.closest('[hidden]');
      });
      return {
        brokenImages: images.filter((item) => !item.ok),
        unloadedSheets: sheets.filter((item) => !item.loaded),
        unloadedScripts: scripts.filter((item) => !item.loaded),
        visibleButtonCount: visibleButtons.length,
        unnamedButtons: visibleButtons.filter((el) => !(el.getAttribute('aria-label') || el.innerText || el.textContent || '').trim()).length,
      };
    });
    if (pageAudit.brokenImages.length) problems.push(`broken images: ${JSON.stringify(pageAudit.brokenImages)}`);
    if (pageAudit.unloadedSheets.length) problems.push(`unloaded stylesheets: ${JSON.stringify(pageAudit.unloadedSheets)}`);
    if (pageAudit.unloadedScripts.length) problems.push(`unloaded scripts: ${JSON.stringify(pageAudit.unloadedScripts)}`);
    if (pageAudit.unnamedButtons > 0) problems.push(`${pageAudit.unnamedButtons} unnamed visible buttons`);
    const pendingPreview = ctx.previewLog.filter((item) => !item.done);
    if (pendingPreview.length) problems.push(`${pendingPreview.length} preview response(s) still pending`);
    const failedPreview = ctx.previewLog.filter((item) => item.status !== 200 || item.error);
    if (failedPreview.length) problems.push(`${failedPreview.length} preview request(s) failed`);
    for (const entry of ctx.previewLog) {
      await entry.promise.catch(() => {});
      if (!entry.responseJson || entry.status !== 200) continue;
      const body = parsePreviewBody(entry);
      if (!body) { problems.push('preview request body is not JSON'); continue; }
      const bodyIssues = validatePreviewBody(body);
      if (bodyIssues.length) problems.push(`preview request body invalid: ${bodyIssues[0]}`);
      const issues = validatePreviewPayload(entry.responseJson, normalizePreviewRequest(body));
      if (issues.length) problems.push(`preview payload invalid: ${issues[0]}`);
    }
    if (!ctx.rcId) problems.push('RC lab id unavailable because catalog showcase metadata is missing (cannot prove preview/measure/DB state)');
    if (!previewWorking) problems.push('RC preview endpoint was never proven through the new workspace');
    if (ctx.measureLog.length === 0) problems.push('No explicit nominal save request observed');
    let serverLogProof = { previewPathCount: 0, measurePathCount: 0, note: '' };
    if (ctx.rcId && ctx.server && ctx.server.log) {
      const log = ctx.server.log();
      const previewMatches = log.match(new RegExp(`/api/labs/${ctx.rcId}/rc-preview/`, 'g')) || [];
      const measureMatches = log.match(new RegExp(`/api/labs/${ctx.rcId}/measure/`, 'g')) || [];
      serverLogProof = { previewPathCount: previewMatches.length, measurePathCount: measureMatches.length, note: 'Django runserver access log proof of real HTTP preview/measure calls' };
      if (previewMatches.length < 3) problems.push(`Django server log only recorded ${previewMatches.length} preview requests; browser preview was not proven real`);
      if (measureMatches.length < 1) problems.push('Django server log records no /measure/ request for the explicit save');
    } else if (ctx.rcId) {
      problems.push('Django server log unavailable for real-HTTP proof');
    }
    let finalSnap = null;
    if (ctx.rcId) {
      finalSnap = helperDbSnapshot(ctx, tools, 'student', ctx.rcId);
      ctx.dbSnapshots.final = finalSnap;
      const expectedCount = ctx.savedPersisted ? 1 : 0;
      if (finalSnap.measurement_count !== expectedCount) problems.push(`Final DB measurement count ${finalSnap.measurement_count}, expected ${expectedCount}`);
      if (ctx.measureLog.length !== expectedCount) problems.push(`Browser /measure/ request count ${ctx.measureLog.length}, expected ${expectedCount}`);
    }
    const nonPreviewExtras = ctx.network.filter((entry) => ['POST', 'PUT', 'PATCH', 'DELETE'].includes(entry.method) && !entry.path.endsWith('/api/login/') && !entry.path.endsWith('/rc-preview/') && !entry.path.endsWith('/measure/'));
    if (nonPreviewExtras.length) problems.push(`unexpected browser write endpoints: ${JSON.stringify(nonPreviewExtras.map((entry) => `${entry.method} ${entry.path}`))}`);
    assert(problems.length === 0, `Final audit failed: ${problems.slice(0, 6).join('; ')}`, { problems, finalSnap, serverLogProof });
    evidence.finalAudit = { staticAssets: Object.fromEntries(staticLoaded), pageAudit, serverLogProof, finalSnapshot: finalSnap, measureRequests: ctx.measureLog.length, previewRequests: ctx.previewLog.length, verdictObservations: ctx.verdictObservations.length, abortedRequests: ctx.requestFailures.length, screenshots: ctx.artifacts.filter((item) => item.type === 'screenshot').length };
    await recordShot(ctx, page, 'integrated-final-home-1366.png');
    return { summary: `final audit clean: 0 JS/console errors, 0 external requests, 0 missing assets, ${ctx.previewLog.length} real preview requests, ${ctx.measureLog.length} explicit save, Django log proves HTTP`, previewRequests: ctx.previewLog.length, measureRequests: ctx.measureLog.length, serverLogProof, finalMeasurementCount: finalSnap.measurement_count };
  });
}

/* -------------------------------------------------------------------------- */
/* Summary, main orchestration and cleanup                                    */
/* -------------------------------------------------------------------------- */

function finalizeManifest(run, manifest, rootReason) {
  for (const id of manifest) {
    if (!run.see.has(id)) {
      run.block(id, rootReason || 'not executed before run ended');
    }
  }
}

function buildSummary(run, ctx, tools, portInfo, exitCode, fatalError) {
  const manifest = ctx.mode === 'baseline' ? BASELINE_CHECKS : INTEGRATED_CHECKS;
  const counts = { pass: 0, fail: 0, blocked: 0 };
  for (const item of run.checks) counts[item.status] = (counts[item.status] || 0) + 1;
  const gitHead = runSync('git', ['rev-parse', 'HEAD'], { timeoutMs: 10000 });
  const gitBranch = runSync('git', ['branch', '--show-current'], { timeoutMs: 10000 });
  const summary = {
    schema: 'scopesense.s1.acceptance.v1',
    mode: ctx.mode,
    runId: ctx.runId,
    startedAt: ctx.startedAt,
    finishedAt: new Date().toISOString(),
    durationMs: Date.now() - ctx.startMs,
    exitCode,
    ok: exitCode === 0,
    git: {
      branch: (gitBranch.stdout || '').trim(),
      commit: (gitHead.stdout || '').trim(),
    },
    environment: {
      os: process.platform,
      node: process.versions.node,
      python: tools.python,
      chrome: tools.chrome,
      ngspice: tools.ngspice,
      port: portInfo.port,
      preferredPortBusy: portInfo.preferredBusy,
      baseUrl: ctx.baseUrl || null,
      freshScopeHome: ctx.scopeHome ? path.relative(ROOT, ctx.scopeHome).replace(/\\/g, '/') : null,
      demo: ctx.demoInfo || null,
    },
    requiredChecks: manifest,
    counts,
    checks: run.checks,
    timings: {
      phases: run.phaseTimings,
      previewRequests: ctx.previewLog.map((item) => ({
        method: item.method,
        path: item.path,
        status: item.status,
        latencyMs: item.latencyMs,
        totalMs: item.totalMs,
        request: item.requestJson
          ? {
            resistance_ohm: item.requestJson.resistance_ohm,
            frequency_hz: item.requestJson.frequency_hz,
            reading_vpp: item.requestJson.reading_vpp === undefined ? null : item.requestJson.reading_vpp,
          }
          : null,
        verdict: item.responseJson ? item.responseJson.verdict : null,
        output_vpp: item.responseJson ? item.responseJson.output_vpp : null,
      })),
      measureRequests: ctx.measureLog.map((item) => ({
        method: item.method,
        path: item.path,
        status: item.status,
        totalMs: item.totalMs,
        request: item.requestJson,
        response: item.responseJson
          ? { status: item.responseJson.status, value: item.responseJson.value, attempts: item.responseJson.attempts }
          : null,
      })),
    },
    artifacts: ctx.artifacts,
    evidence: ctx.openEvidence || {},
    notes: run.notes,
    browserErrors: {
      pageErrors: ctx.pageErrors,
      consoleErrors: ctx.consoleErrors,
      requestFailures: ctx.requestFailures,
      externalRequests: ctx.externalRequests,
    },
    fatalError: fatalError ? redactString(fatalError, ctx.secrets) : null,
  };
  return redactDeep(summary, ctx.secrets);
}

function writeSummary(run, ctx, tools, portInfo, exitCode, fatalError) {
  const summary = buildSummary(run, ctx, tools, portInfo, exitCode, fatalError);
  fs.mkdirSync(path.dirname(ctx.summaryPath), { recursive: true });
  fs.writeFileSync(ctx.summaryPath, `${JSON.stringify(summary, null, 2)}\n`, 'utf8');
  try {
    fs.writeFileSync(ctx.latestPath, `${JSON.stringify(summary, null, 2)}\n`, 'utf8');
  } catch (_) { /* best effort */ }
  return summary;
}

function parseArgs(argv) {
  const options = { mode: null, selfTest: false, port: null, keepProfile: false };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--baseline' || arg === '--integrated' || arg === '--self-test') {
      if (arg === '--self-test') options.selfTest = true;
      else {
        if (options.mode) throw new Error('Choose only one of --baseline or --integrated');
        options.mode = arg.slice(2);
      }
    } else if (arg === '--port' || arg.startsWith('--port=')) {
      const value = arg === '--port' ? argv[++i] : arg.slice('--port='.length);
      const port = Number(value);
      if (!Number.isInteger(port) || port < 1024 || port > 65535) {
        throw new Error('--port must be an integer between 1024 and 65535');
      }
      options.port = port;
    } else if (arg === '--keep-profile') {
      options.keepProfile = true;
    } else if (arg === '--help' || arg === '-h') {
      options.help = true;
    } else {
      throw new Error(`Unknown argument: ${arg}`);
    }
  }
  return options;
}

function usage() {
  console.log(`Usage:
  node tools/s1_acceptance.js --baseline [--port 8896]
  node tools/s1_acceptance.js --integrated [--port 8896]
  node tools/s1_acceptance.js --self-test

Run after . .\\tmp\\env.ps1 in this checkout. Artifacts go under tmp/.`);
}

async function main() {
  let options;
  try {
    options = parseArgs(process.argv.slice(2));
  } catch (error) {
    console.error(String(error.message || error));
    usage();
    return 2;
  }
  if (options.help) {
    usage();
    return 0;
  }
  if (options.selfTest && options.mode) {
    console.error('Choose either --self-test or one acceptance mode');
    return 2;
  }
  if (options.selfTest) {
    const result = runSelfTest();
    console.log(JSON.stringify({ mode: 'self-test', ...result }, null, 2));
    return result.failed === 0 ? 0 : 1;
  }
  if (!options.mode) {
    usage();
    return 2;
  }
  if (!chromium) {
    console.error(`Playwright runner is unavailable; source tmp/env.ps1 so NODE_PATH resolves the installed runner (${playwrightLoadError && playwrightLoadError.message})`);
    return 2;
  }
  for (const dir of [RUNS_ROOT, SHOTS_ROOT]) fs.mkdirSync(dir, { recursive: true });
  const ctx = createContext(options.mode, options);
  const run = new Run(ctx);
  ctx.run = run;
  const tools = resolveTools();
  let portInfo = { port: 0, preferredBusy: false };
  let exitCode = 1;
  let fatalError = null;
  let cleanupInstalled = false;
  const cleanupOnce = async () => {
    await cleanupContext(ctx);
  };
  const manifestForMode = () => (ctx.mode === 'baseline' ? BASELINE_CHECKS : INTEGRATED_CHECKS);
  let hardStopping = false;
  const hardStop = async (error) => {
    if (hardStopping) return;
    hardStopping = true;
    fatalError = redactString(error && error.stack ? error.stack : (error && error.message ? error.message : String(error)), ctx.secrets);
    console.error(`FATAL ${fatalError}`);
    try { finalizeManifest(run, manifestForMode(), `run stopped by uncaught error: ${fatalError.split('\n')[0]}`); } catch (_) { /* ignore */ }
    try {
      await cleanupOnce();
      writeSummary(run, ctx, tools, portInfo, 1, fatalError);
    } catch (_) { /* best effort on fatal path */ }
    process.exit(1);
  };
  const uncaughtHandler = (error) => { hardStop(error); };
  process.on('uncaughtException', uncaughtHandler);
  process.on('unhandledRejection', uncaughtHandler);
  const signalHandler = (signal) => {
    hardStop(new Error(`Interrupted by ${signal}`)).finally(() => process.exit(130));
  };
  process.once('SIGINT', () => signalHandler('SIGINT'));
  process.once('SIGTERM', () => signalHandler('SIGTERM'));
  try {
    const self = runSelfTest();
    await run.check('setup.self_tests', async () => {
      assert(self.failed === 0, `Pure helper self-tests failed: ${JSON.stringify(self.results.filter((item) => item.status === 'fail'))}`);
      return { summary: `${self.passed}/${self.results.length} JS helper checks passed`, passed: self.passed };
    });
    assert(tools.python, `Python runtime not found (set SCOPE_PYTHON or source tmp/env.ps1)`);
    assert(tools.ngspice, `ngspice executable not found (set NGSPICE or source tmp/env.ps1)`);
    assert(tools.chrome, `Local Chrome executable not found (set CHROME_PATH or source tmp/env.ps1)`);
    const preferred = options.port ?? (process.env.S1_ACCEPTANCE_PORT ? Number(process.env.S1_ACCEPTANCE_PORT) : 8896);
    portInfo = await findFreePort(preferred);
    if (portInfo.preferredBusy) run.note(`Preferred port ${preferred} was busy; used free loopback port ${portInfo.port} instead.`);

    await run.check('setup.django_migrate_demo', async () => {
      const env = sanitizeChildEnv(tools, ctx, portInfo.port);
      ctx.childEnv = env;
      const migrate = runSync(tools.python, ['manage.py', 'migrate', '--noinput'], { env, timeoutMs: 120000 });
      run.recordPhase('django.migrate', migrate.durationMs);
      if (migrate.status !== 0) throw gateError(`Django migrate failed: ${redactString(migrate.stderr || migrate.stdout, ctx.secrets).slice(0, 1500)}`);
      const demo = runSync(tools.python, ['manage.py', 'demo'], { env, timeoutMs: 180000 });
      run.recordPhase('django.demo', demo.durationMs);
      if (demo.status !== 0) throw gateError(`Django demo failed: ${redactString(demo.stderr || demo.stdout, ctx.secrets).slice(0, 1500)}`);
      const simulated = (demo.stdout.match(/^Simulated /gm) || []).length;
      ctx.demoInfo = { simulatedLines: simulated, freshScopeHome: true };
      assert(fs.existsSync(path.join(ctx.scopeHome, 'scope.sqlite3')), 'Fresh isolated SQLite database was not created');
      return { summary: `fresh migrations + demo (${simulated} ngspice simulations) in tmp/`, migrateMs: migrate.durationMs, demoMs: demo.durationMs, simulated };
    });
    assert(ctx.demoInfo, 'Django setup did not complete');
    ctx.baseUrl = `http://127.0.0.1:${portInfo.port}`;
    ctx.origin = ctx.baseUrl;

    await run.check('setup.django_server', async () => {
      const spawnStart = Date.now();
      const proc = spawn(tools.python, ['manage.py', 'runserver', `127.0.0.1:${portInfo.port}`, '--noreload'], {
        cwd: ROOT, env: ctx.childEnv, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true,
      });
      let serverLog = '';
      const appendLog = (chunk) => { serverLog = (serverLog + chunk.toString('utf8')).slice(-300000); };
      proc.stdout.on('data', appendLog);
      proc.stderr.on('data', appendLog);
      const server = { proc, pid: proc.pid, log: () => serverLog, exited: false, exitCode: null };
      proc.on('exit', (code) => { server.exited = true; server.exitCode = code; });
      ctx.server = server;
      let ready = false;
      let lastError = '';
      const deadline = Date.now() + 45000;
      while (Date.now() < deadline && !server.exited) {
        try {
          const response = await fetch(`${ctx.baseUrl}/`, { signal: AbortSignal.timeout(1500) });
          if (response.status === 200) { ready = true; break; }
          lastError = `status ${response.status}`;
        } catch (error) { lastError = error.message; }
        await sleep(150);
      }
      run.recordPhase('django.server_ready', Date.now() - spawnStart);
      if (!ready) throw gateError(`Django server did not become ready on ${ctx.baseUrl}: ${lastError}; tail: ${redactString(serverLog, ctx.secrets).slice(-800)}`);
      return { summary: `Django ${proc.pid} ready on loopback ${portInfo.port}`, pid: proc.pid, readyMs: Date.now() - spawnStart };
    });

    await run.check('setup.local_chrome', async () => {
      const launched = await launchChrome(run, ctx, tools);
      const page = launched.context.pages()[0] || await launched.context.newPage();
      await page.setViewportSize({ width: 1366, height: 768 });
      attachPageMonitoring(ctx, page, 'main');
      const ua = await page.evaluate(() => navigator.userAgent);
      ctx.chromeInfo = { pid: launched.proc.pid, debugPort: launched.debugPort, userAgent: redactString(ua) };
      return { summary: `local headless Chrome ${launched.proc.pid} connected over loopback CDP`, pid: launched.proc.pid, userAgent: redactString(ua) };
    });

    const page = ctx.pages.find((item) => item.__s1Id === 'main') || ctx.context.pages()[0];
    if (ctx.mode === 'baseline') {
      await runBaseline(run, ctx, tools, page);
    } else {
      await runIntegrated(run, ctx, tools, page);
    }
    const manifest = ctx.mode === 'baseline' ? BASELINE_CHECKS : INTEGRATED_CHECKS;
    finalizeManifest(run, manifest, 'not implemented or unreachable in this run');
    const counts = { pass: 0, fail: 0, blocked: 0 };
    for (const item of run.checks) counts[item.status] = (counts[item.status] || 0) + 1;
    exitCode = counts.fail === 0 && counts.blocked === 0 && run.checks.length === manifest.length ? 0 : 1;
  } catch (error) {
    fatalError = redactString(error && error.message ? error.message : String(error), ctx.secrets);
    console.error(`FATAL ${fatalError}`);
    const manifest = ctx.mode === 'baseline' ? BASELINE_CHECKS : INTEGRATED_CHECKS;
    finalizeManifest(run, manifest, `run stopped: ${fatalError}`);
    exitCode = 1;
  } finally {
    process.removeListener('uncaughtException', uncaughtHandler);
    process.removeListener('unhandledRejection', uncaughtHandler);
    await cleanupOnce();
    const summary = writeSummary(run, ctx, tools, portInfo, exitCode, fatalError);
    const summaryDisplay = {
      mode: summary.mode,
      runId: summary.runId,
      ok: summary.ok,
      exitCode: summary.exitCode,
      counts: summary.counts,
      summaryPath: path.relative(ROOT, ctx.summaryPath).replace(/\\/g, '/'),
      screenshots: summary.artifacts.filter((item) => item.type === 'screenshot').length,
      failures: summary.checks.filter((item) => item.status !== 'pass').slice(0, 20).map((item) => ({ id: item.id, status: item.status, error: item.error })),
    };
    console.log(JSON.stringify(redactDeep(summaryDisplay, ctx.secrets), null, 2));
    void cleanupInstalled;
  }
  return exitCode;
}

if (require.main === module) {
  main().then((code) => {
    process.exitCode = code;
  }).catch((error) => {
    console.error(redactString(error && error.stack ? error.stack : error));
    process.exitCode = 1;
  });
}

module.exports = {
  rcReference,
  validatePreviewBody,
  validatePreviewPayload,
  fitSinusoid,
  runSelfTest,
  redactString,
  redactDeep,
  inspectScope,
  inspectHome,
  getResultInfo,
  tempStateInfo,
  saveInfo,
  inspectTargets,
  inspectAccessibleNames,
  inspectContrast,
  overflowReport,
  scanOldPalette,
  readDesignTokens,
  traceEmphasis,
  startRecorder,
  stopRecorder,
  scopeVisualSignature,
  motionSummary,
  clickProbe,
};

'use strict';

/*
 * ScopeSense Sprint 2 - Predict (03 challenge) tests.
 *
 * Runs real local Chrome (Playwright, provided NODE_PATH) against:
 *   - an isolated test-only host page served at /__s2_challenge_host__ by Playwright
 *     route on localhost (production host files are owned by 01 and are absent at base),
 *   - exploratory mock states in that isolated host for deterministic FSM/adversarial tests,
 *   - the real local Django server on 127.0.0.1:8923 with real ngspice rc-preview captures.
 *
 * No production files are stubbed. No external requests: all non-loopback requests are
 * aborted and asserted absent. Credentials/tokens are never printed.
 *
 * Run from worktree root after `. .\tmp\env.ps1` with the local server running:
 *   & $node tools/test_s2_challenge.js
 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..');
const BASE_URL = (process.env.S2_BASE_URL || process.env.BASE_URL || 'http://127.0.0.1:8923').replace(/\/+$/, '');
const SHOTS_DIR = path.join(ROOT, 'tmp', 'shots');
const EVIDENCE_PATH = path.join(SHOTS_DIR, 's2-challenge-evidence.json');
const CSS_PATH = path.join(ROOT, 'lab', 'static', 'rc_challenge.css');
const JS_PATH = path.join(ROOT, 'lab', 'static', 'rc_challenge.js');
fs.mkdirSync(SHOTS_DIR, { recursive: true });

let chromium;
try {
  ({ chromium } = require('playwright'));
} catch (error) {
  console.error('playwright is required via the provided NODE_PATH (no downloads). ' + error.message);
  process.exit(2);
}

function findChrome() {
  const candidates = [
    process.env.CHROME,
    process.env.CHROME_PATH,
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
  ].filter(Boolean);
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }
  throw new Error('No local Chrome/Edge executable found. Run through tmp/env.ps1.');
}
const CHROME = findChrome();
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

const evidence = {
  started: new Date().toISOString(),
  baseUrl: BASE_URL,
  chrome: CHROME,
  viewports: {},
  screenshots: [],
  realCaptures: [],
  metrics: {},
  copyReview: {},
  tests: []
};
let passed = 0;
let failed = 0;
const failures = [];
const TEST_FILTER = process.env.S2_TEST_FILTER || '';

async function test(name, fn) {
  if (TEST_FILTER && name.indexOf(TEST_FILTER) < 0) return;
  try {
    await fn();
    passed += 1;
    evidence.tests.push({ name, status: 'pass' });
    console.log(`ok ${passed + failed - 1} - ${name}`);
  } catch (error) {
    failed += 1;
    failures.push({ name, error });
    evidence.tests.push({ name, status: 'fail', error: String((error && error.message) || error) });
    console.error(`FAIL - ${name}\n  ${error && error.stack ? error.stack.split('\n').slice(0, 10).join('\n  ') : error}`);
  }
}

/* -------------------------------------------------------------------------- */
/* Independent closed-form analytical reference (test-only)                    */
/* -------------------------------------------------------------------------- */

const REF_EPS = 1e-9;
const REF_R = [220, 4700, 1370, 999.5, 3333];
const REF_F = [50, 5000, 1450, 73.25, 4321];
const REF_CANDIDATES = [100, 200, 1000, 2000, 5000];

function refBand(value, tol) {
  return [value * (1 - tol), value * (1 + tol)];
}
function refInBand(value, band) {
  const eps = REF_EPS * Math.max(1, Math.abs(band[0]), Math.abs(band[1]));
  return value >= band[0] - eps && value <= band[1] + eps;
}
function refOverlap(a, b) {
  const eps = REF_EPS * Math.max(1, Math.abs(a[0]), Math.abs(a[1]), Math.abs(b[0]), Math.abs(b[1]));
  return a[0] <= b[1] + eps && b[0] <= a[1] + eps;
}
function refClassify(reading, inputBand, outputBand) {
  if (reading == null) return 'preview';
  const i = refInBand(reading, inputBand);
  const o = refInBand(reading, outputBand);
  if (i && o) return 'inconclusive';
  if (i) return 'possible_input';
  if (o) return 'consistent';
  return 'mismatch';
}
function refClassifyModule(reading, inputBand, outputBand) {
  const map = { preview: 'preview', inconclusive: 'both', possible_input: 'in', consistent: 'out', mismatch: 'neither' };
  return map[refClassify(reading, inputBand, outputBand)];
}
function refSuggested(r, c, inputBand, outputBand, vin, tol) {
  if (!refOverlap(inputBand, outputBand)) return null;
  for (const f of REF_CANDIDATES) {
    const fc = 1 / (2 * Math.PI * r * c);
    const out = vin / Math.sqrt(1 + Math.pow(f / fc, 2));
    if (!refOverlap(inputBand, refBand(out, tol))) return f;
  }
  return null;
}
function refPreview(r, f, options = {}) {
  const c = options.c != null ? options.c : 1e-7;
  const vin = options.vin != null ? options.vin : 2;
  const tol = options.tol != null ? options.tol : 0.05;
  const fc = 1 / (2 * Math.PI * r * c);
  const ratio = f / fc;
  const out = vin / Math.sqrt(1 + ratio * ratio);
  const gain = -10 * Math.log10(1 + ratio * ratio);
  const phase = -Math.atan(ratio) * 180 / Math.PI;
  const inputBand = refBand(vin, tol);
  const outputBand = refBand(out, tol);
  const reading = options.reading != null ? options.reading : null;
  const suggested = options.suggested !== undefined ? options.suggested : refSuggested(r, c, inputBand, outputBand, vin, tol);
  const verdict = refClassify(reading, inputBand, outputBand);
  const N = 128;
  const drive = [];
  const wave = [];
  for (let i = 0; i < N; i += 1) {
    const t = (i / f) / N;
    drive.push([t, (vin / 2) * Math.sin(2 * Math.PI * f * t)]);
    wave.push([t, (out / 2) * Math.sin(2 * Math.PI * f * t + phase * Math.PI / 180)]);
  }
  return {
    resistance_ohm: r, frequency_hz: f, capacitance_f: c, input_vpp: vin,
    output_vpp: out, rms_v: (out / 2) / Math.sqrt(2), gain_db: gain, phase_deg: phase,
    cutoff_hz: fc, input_band: inputBand, output_band: outputBand,
    suggested_hz: suggested, reading_vpp: reading, verdict, drive, wave
  };
}

/* -------------------------------------------------------------------------- */
/* Local API helpers (never log credentials/tokens)                           */
/* -------------------------------------------------------------------------- */

async function httpJson(method, route, body, token) {
  const headers = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (token) headers.Authorization = 'Bearer ' + token;
  const res = await fetch(BASE_URL + route, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  let data = null;
  try { data = await res.json(); } catch (err) { data = null; }
  if (!res.ok) throw new Error('Local API ' + method + ' ' + route + ' failed with status ' + res.status + (data && data.detail ? ': ' + data.detail : ''));
  return data;
}

async function loginDemo() {
  const password = process.env.DEMO_PASSWORD || 'Scope471!';
  let data;
  try {
    data = await httpJson('POST', '/api/login/', { username: 'student', password });
  } catch (error) {
    throw new Error('Demo student login failed. Ensure a fresh seeded isolated DB and local server on ' + BASE_URL + '. ' + error.message);
  }
  return data.token;
}

async function findRcLabId(token) {
  const data = await httpJson('GET', '/api/labs/', undefined, token);
  const items = Array.isArray(data) ? data : (data.items || []);
  const rc = items.find(item => item && item.showcase_key === 'rc-lowpass');
  if (!rc) throw new Error('No rc-lowpass lab in the seeded local API.');
  return rc.id;
}

async function realPreview(token, labId, r, f) {
  return httpJson('POST', '/api/labs/' + labId + '/rc-preview/', { resistance_ohm: r, frequency_hz: f, reading_vpp: null }, token);
}

/* -------------------------------------------------------------------------- */
/* Isolated test-only host page (Playwright route, same localhost origin)      */
/* -------------------------------------------------------------------------- */

const HOST_HTML = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ScopeSense isolated Predict host</title>
<link rel="stylesheet" href="/static/style.css">
<link rel="stylesheet" href="/static/rc_challenge.css">
<style>
  html, body { margin: 0; padding: 0; background: #f6f6f4; color: #1b1c1f; }
  body { font-family: "Segoe UI Variable Display", "Segoe UI", system-ui, sans-serif; min-height: 100vh; }
  .s2h-header { min-height: 56px; display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 24px; border-bottom: 1px solid #d7d7d4; background: #f6f6f4; color: #1b1c1f; font-size: 14px; }
  .s2h-header strong { font-weight: 600; }
  .s2h-header span { color: #5c5f65; font-size: 12px; }
  .s2h-main { max-width: 1220px; margin: 0 auto; padding: 20px 24px 48px; box-sizing: border-box; }
  .s2h-tools { border: 1px solid #d7d7d4; background: #f6f6f4; min-width: 0; }
  .s2h-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px 20px; padding: 12px 16px; border-bottom: 1px solid #d7d7d4; }
  .s2h-readout { min-width: 180px; }
  .s2h-readout span { display: block; font-size: 12px; color: #5c5f65; }
  .s2h-readout strong { display: block; margin: 2px 0; font-size: 15px; font-weight: 600; font-variant-numeric: tabular-nums; }
  .s2h-controls { display: flex; flex-wrap: wrap; align-items: end; gap: 8px; }
  .s2h-controls label { display: flex; flex-direction: column; gap: 2px; font-size: 12px; color: #5c5f65; }
  .s2h-controls input { height: 44px; width: 96px; margin: 0; padding: 0 8px; border: 1px solid #d7d7d4; border-radius: 6px; background: #fff; color: #1b1c1f; font: 600 14px "Segoe UI", system-ui, sans-serif; box-sizing: border-box; }
  .s2h-controls button, .s2h-tabs button { min-height: 44px; margin: 0; padding: 0 14px; border: 1px solid #d7d7d4; border-radius: 6px; background: #fff; color: #1b1c1f; font: 600 14px "Segoe UI", system-ui, sans-serif; cursor: pointer; }
  .s2h-tabs { display: flex; gap: 6px; }
  .s2h-tabs button[aria-selected="true"] { background: #202124; border-color: #202124; color: #fff; }
  .s2h-panel { padding: 18px 20px 24px; min-width: 0; }
  .s2h-panel[hidden] { display: none !important; }
  .s2h-away { margin: 0; padding: 18px 20px 24px; color: #5c5f65; font-size: 15px; }
  .s2h-outside { display: block; margin: 16px 24px; min-height: 44px; padding: 0 16px; border: 2px solid #1b1c1f; background: #fff; color: #1b1c1f; font: 600 14px "Segoe UI", system-ui, sans-serif; }
  @media (max-width: 720px) {
    .s2h-header { padding: 8px 16px; }
    .s2h-main { padding: 16px 16px 40px; }
    .s2h-bar { padding: 12px; }
    .s2h-panel { padding: 16px 12px 20px; }
    .s2h-controls input { width: 82px; }
  }
</style>
</head>
<body>
<header class="s2h-header"><strong>ScopeSense <span>· isolated Predict test host (not production integration)</span></strong><span id="s2h-mode"></span></header>
<main class="s2h-main">
  <section class="s2h-tools" data-s2="tools" aria-label="Practice tools">
    <div class="s2h-bar">
      <div class="s2h-readout"><span>RC low-pass · workspace preview</span><strong id="s2h-circuit">R 1 kΩ · f 1 kHz</strong><span id="s2h-status">Loading preview</span></div>
      <div class="s2h-controls">
        <label>R1 (Ω)<input id="s2h-r" type="number" min="220" max="4700" step="any" value="1000"></label>
        <label>Frequency (Hz)<input id="s2h-f" type="number" min="50" max="5000" step="any" value="1000"></label>
        <button type="button" id="s2h-apply">Set circuit</button>
        <button type="button" id="s2h-reset">Reset circuit</button>
      </div>
      <div class="s2h-tabs" role="tablist" aria-label="Practice tools">
        <button type="button" id="s2h-tab-challenge" data-s2="tab-challenge" role="tab" aria-selected="true" aria-controls="panel-challenge">Predict</button>
        <button type="button" id="s2h-tab-away" data-s2="tab-away" role="tab" aria-selected="false" aria-controls="panel-away">Workspace only</button>
      </div>
    </div>
    <div id="panel-challenge" class="s2h-panel" data-s2="panel-challenge" role="tabpanel" aria-labelledby="s2h-tab-challenge"></div>
    <div id="panel-away" class="s2h-panel" data-s2="panel-away" role="tabpanel" aria-labelledby="s2h-tab-away" hidden><p class="s2h-away">Workspace view in this isolated test host. Switch back to Predict without remounting.</p></div>
  </section>
</main>
<script src="/static/rc_challenge.js"></script>
<script>
(function () {
  'use strict';
  var R_MIN = 220, R_MAX = 4700, F_MIN = 50, F_MAX = 5000;
  var state = null, handle = null, mode = 'mock', token = null, labId = null, requestSeq = 0;
  var bridgeCalls = [], previewRequests = [], manualRequests = [], lastSnapshot = null, realCaptured = [];
  var booted = false, nextBridgeResult = null;

  function num(v) { return typeof v === 'number' && Number.isFinite(v); }
  function deepFreezeSnapshot(snap) {
    if (!snap || typeof snap !== 'object') return snap;
    if (Array.isArray(snap.input_band)) Object.freeze(snap.input_band);
    if (Array.isArray(snap.output_band)) Object.freeze(snap.output_band);
    return Object.freeze(snap);
  }
  function makeState(fields) {
    var s = {
      active: fields.active === undefined ? 'challenge' : fields.active,
      revision: fields.revision || 0,
      resetId: fields.resetId || 0,
      status: fields.status || 'ready',
      r: fields.r,
      f: fields.f,
      probe: fields.probe || 'out',
      snapshot: fields.snapshot || null,
      history: Array.isArray(fields.history) ? fields.history : [],
      busy: !!fields.busy
    };
    if (s.snapshot) deepFreezeSnapshot(s.snapshot);
    return Object.freeze(s);
  }
  function fmtOhm(v) { return num(v) ? (v >= 1000 ? (v / 1000).toFixed(2).replace(/\\.?0+$/, '') + ' kΩ' : v + ' Ω') : '—'; }
  function fmtHz(v) { return num(v) ? (v >= 1000 ? (v / 1000).toFixed(2).replace(/\\.?0+$/, '') + ' kHz' : v + ' Hz') : '—'; }
  function renderHost() {
    var circuit = document.getElementById('s2h-circuit');
    var status = document.getElementById('s2h-status');
    var modeEl = document.getElementById('s2h-mode');
    if (!state || !circuit) return;
    circuit.textContent = 'R ' + fmtOhm(state.r) + ' · f ' + fmtHz(state.f);
    if (state.status === 'ready' && state.snapshot) status.textContent = 'Preview ready · R ' + fmtOhm(state.snapshot.resistance_ohm) + ', f ' + fmtHz(state.snapshot.frequency_hz);
    else if (state.status === 'error') status.textContent = 'Preview error';
    else if (state.status === 'invalid') status.textContent = 'Invalid settings';
    else if (state.busy) status.textContent = 'Loading simulated preview…';
    else status.textContent = 'Preview stale';
    modeEl.textContent = mode === 'real' ? 'local Chrome · real local API' : 'local Chrome · mock host state';
  }
  function setState(fields) {
    var next = {};
    Object.keys(state).forEach(function (k) { next[k] = state[k]; });
    Object.keys(fields).forEach(function (k) { next[k] = fields[k]; });
    next.revision = (state.revision || 0) + 1;
    if (next.snapshot && next.snapshot !== state.snapshot) deepFreezeSnapshot(next.snapshot);
    state = Object.freeze(next);
    return state;
  }
  function broadcast(fields) {
    if (fields) setState(fields);
    if (handle) handle.update(state);
    renderHost();
    return state;
  }
  function snapshotMatchesCurrent(s) {
    return !!(s.snapshot && s.snapshot.resistance_ohm === s.r && s.snapshot.frequency_hz === s.f && s.status === 'ready');
  }
  function validateCircuit(next) {
    if (!next || typeof next !== 'object') return false;
    var keys = Object.keys(next).sort().join(',');
    if (keys !== 'f,r') return false;
    if (!num(next.r) || !num(next.f)) return false;
    if (next.r < R_MIN || next.r > R_MAX || next.f < F_MIN || next.f > F_MAX) return false;
    return true;
  }
  function fetchPreviewReal(r, f, source) {
    requestSeq += 1;
    var seq = requestSeq;
    var body = { resistance_ohm: r, frequency_hz: f, reading_vpp: null };
    previewRequests.push({ r: r, f: f, source: source, seq: seq, bodyKeys: Object.keys(body).join(',') });
    return fetch('/api/labs/' + labId + '/rc-preview/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
      body: JSON.stringify(body)
    }).then(function (res) {
      return res.json().catch(function () { return null; }).then(function (data) {
        if (!res.ok) throw new Error((data && data.detail) || ('Preview failed with status ' + res.status));
        return data;
      });
    }).then(function (data) {
      if (!state || !snapshotTargetStillCurrent(seq, r, f)) return;
      lastSnapshot = data;
      realCaptured.push({ r: data.resistance_ohm, f: data.frequency_hz, output_vpp: data.output_vpp, gain_db: data.gain_db, cutoff_hz: data.cutoff_hz, input_band: data.input_band.slice(), output_band: data.output_band.slice(), drive_len: data.drive.length, wave_len: data.wave.length });
      broadcast({ r: r, f: f, status: 'ready', snapshot: data, busy: false });
    }).catch(function (err) {
      if (seq !== requestSeq) return;
      broadcast({ r: r, f: f, status: 'error', snapshot: null, busy: false, __previewError: err.message });
    });
  }
  function snapshotTargetStillCurrent(seq, r, f) {
    if (!state) return false;
    if (seq !== requestSeq) return false;
    return state.r === r && state.f === f;
  }
  var bridge = {
    setCircuit: function (next) {
      bridgeCalls.push({ r: next && next.r, f: next && next.f, keys: next && typeof next === 'object' ? Object.keys(next).sort().join(',') : '', accepted: null });
      var rec = bridgeCalls[bridgeCalls.length - 1];
      if (nextBridgeResult !== null) {
        var forced = nextBridgeResult;
        nextBridgeResult = null;
        if (forced === 'throw') { rec.accepted = false; throw new Error('Test bridge failure'); }
        if (forced === 'undefined') { rec.accepted = false; return undefined; }
        if (forced === 'false') { rec.accepted = false; return false; }
      }
      if (!validateCircuit(next)) { rec.accepted = false; return false; }
      if (state.status === 'ready' && state.r === next.r && state.f === next.f && snapshotMatchesCurrent(state)) {
        rec.accepted = true;
        return true;
      }
      if (mode === 'real') {
        broadcast({ r: next.r, f: next.f, snapshot: null, busy: true, status: 'ready' });
        rec.accepted = true;
        fetchPreviewReal(next.r, next.f, 'bridge');
        return true;
      }
      broadcast({ r: next.r, f: next.f, snapshot: null, busy: true, status: 'ready' });
      rec.accepted = true;
      return true;
    },
    setProbe: function (node) {
      bridgeCalls.push({ setProbe: node });
      if (node !== 'in' && node !== 'out') return false;
      broadcast({ probe: node });
      return true;
    },
    open: function (key) { bridgeCalls.push({ open: key }); return false; },
    close: function () { bridgeCalls.push({ close: true }); return false; }
  };
  function manualSet(r, f) {
    manualRequests.push({ r: r, f: f });
    if (!num(r) || !num(f) || r < R_MIN || r > R_MAX || f < F_MIN || f > F_MAX) {
      broadcast({ r: r, f: f, status: 'invalid', snapshot: null, busy: false });
      return;
    }
    if (mode === 'real') {
      broadcast({ r: r, f: f, snapshot: null, busy: true, status: 'ready' });
      fetchPreviewReal(r, f, 'manual');
    } else {
      broadcast({ r: r, f: f, snapshot: null, busy: true, status: 'ready' });
    }
  }
  function resetCircuit() {
    manualRequests.push({ reset: true });
    var nextReset = (state.resetId || 0) + 1;
    if (mode === 'real') {
      broadcast({ r: 1000, f: 1000, resetId: nextReset, snapshot: null, busy: true, status: 'ready' });
      fetchPreviewReal(1000, 1000, 'reset');
    } else {
      broadcast({ r: 1000, f: 1000, resetId: nextReset, snapshot: null, busy: true, status: 'ready' });
    }
    var ri = document.getElementById('s2h-r');
    var fi = document.getElementById('s2h-f');
    if (ri) ri.value = '1000';
    if (fi) fi.value = '1000';
  }
  function setActive(activeKey) {
    var isChallenge = activeKey === true || activeKey === 'challenge';
    var panel = document.getElementById('panel-challenge');
    var away = document.getElementById('panel-away');
    var tabC = document.getElementById('s2h-tab-challenge');
    var tabA = document.getElementById('s2h-tab-away');
    panel.hidden = !isChallenge;
    away.hidden = isChallenge;
    tabC.setAttribute('aria-selected', isChallenge ? 'true' : 'false');
    tabA.setAttribute('aria-selected', isChallenge ? 'false' : 'true');
    broadcast({ active: isChallenge ? 'challenge' : null });
  }
  function boot(opts) {
    opts = opts || {};
    if (booted) throw new Error('Host already booted in this page.');
    booted = true;
    mode = opts.mode === 'real' ? 'real' : 'mock';
    token = opts.token || null;
    labId = opts.labId || null;
    var r = opts.r != null ? opts.r : 1000;
    var f = opts.f != null ? opts.f : 1000;
    var snap = opts.snapshot || null;
    state = makeState({
      active: opts.active === undefined ? 'challenge' : opts.active,
      revision: 0,
      resetId: opts.resetId || 0,
      status: opts.status || (snap ? 'ready' : 'loading'),
      r: r,
      f: f,
      probe: opts.probe || 'out',
      snapshot: snap,
      history: opts.history || [],
      busy: false
    });
    if (opts.bridgeMode === 'none') {
      handle = window.ScopeChallenge.mount(document.getElementById('panel-challenge'), undefined);
    } else if (opts.bridgeMode === 'incomplete') {
      handle = window.ScopeChallenge.mount(document.getElementById('panel-challenge'), { setCircuit: null });
    } else {
      handle = window.ScopeChallenge.mount(document.getElementById('panel-challenge'), bridge);
    }
    handle.update(state);
    renderHost();
    if (mode === 'real' && !snap && state.status !== 'error' && state.status !== 'invalid') {
      fetchPreviewReal(r, f, 'initial');
    }
    return true;
  }
  window.__host = {
    boot: boot,
    getState: function () { return state; },
    getSummary: function () {
      if (!state) return null;
      return { active: state.active, revision: state.revision, resetId: state.resetId, status: state.status, r: state.r, f: state.f, probe: state.probe, busy: state.busy, hasSnapshot: !!state.snapshot, historyLen: state.history.length };
    },
    getBridgeCalls: function () { return bridgeCalls.slice(); },
    getPreviewRequests: function () { return previewRequests.slice(); },
    getManualRequests: function () { return manualRequests.slice(); },
    getLastSnapshot: function () { return lastSnapshot; },
    getRealCaptured: function () { return realCaptured.slice(); },
    resolve: function (snapshot) {
      if (!snapshot) return false;
      broadcast({ snapshot: snapshot, status: 'ready', busy: false });
      return true;
    },
    resolveForCurrent: function () {
      if (!state || !state.snapshot) return false;
      return true;
    },
    fail: function (status) {
      broadcast({ status: status || 'error', snapshot: null, busy: false });
    },
    manualSet: manualSet,
    reset: resetCircuit,
    setActive: setActive,
    setNextBridgeResult: function (value) { nextBridgeResult = value; },
    rebroadcastSame: function () { if (handle) handle.update(state); return state; },
    updateRaw: function (raw) { if (handle) handle.update(raw); },
    destroyModule: function () { if (handle) handle.destroy(); },
    destroyTwice: function () { if (handle) { handle.destroy(); handle.destroy(); } },
    remount: function () {
      if (handle) handle.destroy();
      handle = window.ScopeChallenge.mount(document.getElementById('panel-challenge'), bridge);
      handle.update(state);
      renderHost();
      return true;
    },
    getHandle: function () { return handle; },
    setTokenForTest: function () {}
  };
  document.getElementById('s2h-apply').addEventListener('click', function () {
    manualSet(Number(document.getElementById('s2h-r').value), Number(document.getElementById('s2h-f').value));
  });
  document.getElementById('s2h-reset').addEventListener('click', resetCircuit);
  document.getElementById('s2h-tab-challenge').addEventListener('click', function () { setActive(true); });
  document.getElementById('s2h-tab-away').addEventListener('click', function () { setActive(false); });
})();
</script>
</body>
</html>`;

/* -------------------------------------------------------------------------- */
/* Browser rig                                                                */
/* -------------------------------------------------------------------------- */

const GLOBAL_STATE = {
  token: null,
  labId: null,
  realInitial: null
};

async function newContext(browser, options = {}) {
  const context = await browser.newContext({
    viewport: { width: options.width || 1366, height: options.height || 768 },
    reducedMotion: options.reducedMotion || 'no-preference',
    deviceScaleFactor: 1
  });
  const blocked = [];
  await context.addInitScript(() => {
    window.__s2GlobalListeners = [];
    window.__s2StorageCalls = [];
    try {
      const origAdd = EventTarget.prototype.addEventListener;
      EventTarget.prototype.addEventListener = function (type, listener, opts) {
        if (this === window || this === document) {
          window.__s2GlobalListeners.push({ type: String(type), target: this === window ? 'window' : 'document', stack: String(new Error().stack || '') });
        }
        return origAdd.call(this, type, listener, opts);
      };
    } catch (err) { /* diagnostics only */ }
    try {
      ['getItem', 'setItem', 'removeItem', 'clear', 'key'].forEach(name => {
        const orig = Storage.prototype[name];
        Storage.prototype[name] = function () {
          window.__s2StorageCalls.push('storage.' + name);
          return orig.apply(this, arguments);
        };
      });
    } catch (err) { /* diagnostics only */ }
  });
  await context.route('**/*', async route => {
    const url = route.request().url();
    if (url.startsWith(BASE_URL + '/__s2_challenge_host__')) {
      await route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: HOST_HTML });
      return;
    }
    if (url.startsWith(BASE_URL + '/')) {
      await route.continue();
      return;
    }
    if (url.startsWith('data:') || url.startsWith('blob:')) {
      await route.continue();
      return;
    }
    blocked.push(url);
    await route.abort();
  });
  return { context, blocked };
}

async function openHost(browser, options = {}) {
  const { context, blocked } = await newContext(browser, options);
  const page = await context.newPage();
  const pageErrors = [];
  const consoleErrors = [];
  const requests = [];
  page.on('pageerror', error => pageErrors.push(error.message));
  page.on('console', message => { if (message.type() === 'error') consoleErrors.push(message.text()); });
  page.on('request', request => requests.push({ method: request.method(), url: request.url() }));
  await page.goto(BASE_URL + '/__s2_challenge_host__', { waitUntil: 'load' });
  await page.waitForFunction(() => !!(window.ScopeChallenge && window.__host));
  if (options.mathRandomGuard) {
    await page.evaluate(() => { Math.random = function () { throw new Error('Math.random must not be used'); }; });
  }
  const boot = {
    mode: options.mode || 'mock',
    token: GLOBAL_STATE.token,
    labId: GLOBAL_STATE.labId,
    r: options.r != null ? options.r : 1000,
    f: options.f != null ? options.f : 1000,
    resetId: options.resetId || 0,
    snapshot: options.snapshot !== undefined ? options.snapshot : (options.useRealInitial ? GLOBAL_STATE.realInitial : null),
    status: options.status,
    active: options.active,
    bridgeMode: options.bridgeMode || null,
    history: options.history || []
  };
  await page.evaluate(opts => window.__host.boot(opts), boot);
  return { context, page, blocked, pageErrors, consoleErrors, requests, boot };
}

async function closeHost(rig) {
  if (!rig || !rig.context) return;
  await rig.context.close();
}

async function waitPhase(page, phase, timeout = 5000) {
  await page.waitForFunction(expected => {
    const root = document.querySelector('[data-s2="challenge"]');
    return !!root && root.getAttribute('data-phase') === expected;
  }, phase, { timeout });
}

async function hostSummary(page) {
  return page.evaluate(() => window.__host.getSummary());
}

async function hostCalls(page) {
  return page.evaluate(() => window.__host.getBridgeCalls());
}

async function hostState(page) {
  return page.evaluate(() => window.__host.getState());
}

async function clickOption(page, value) {
  await page.locator('[data-s2="challenge"] [data-s2-challenge="option"][data-value="' + value + '"]').click();
}

async function clickAction(page, action) {
  await page.locator('[data-s2="challenge"] [data-s2-challenge-action="' + action + '"]').first().click();
}

async function textOf(page, selector) {
  return (await page.locator('[data-s2="challenge"] ' + selector).first().textContent()) || '';
}

async function resolveWithRef(page, overrides = {}) {
  const s = await hostState(page);
  const snap = refPreview(s.r, s.f, overrides);
  await page.evaluate(snapshot => window.__host.resolve(snapshot), snap);
  return snap;
}

function parseFirstHz(text) {
  const m = String(text).match(/([0-9]+(?:\.[0-9]+)?)\s*(kHz|Hz)/);
  assert.ok(m, 'Expected Hz value in: ' + text);
  return Number(m[1]) * (m[2] === 'kHz' ? 1000 : 1);
}
function parseTargetHz(prompt) {
  const m = String(prompt).match(/Target cutoff:\s*([0-9]+(?:\.[0-9]+)?)\s*(kHz|Hz)/);
  assert.ok(m, 'Expected target cutoff in prompt: ' + prompt);
  return Number(m[1]) * (m[2] === 'kHz' ? 1000 : 1);
}
function parseFixedOhm(prompt) {
  const m = String(prompt).match(/R fixed at\s*([0-9]+(?:\.[0-9]+)?)\s*(k\u03a9|\u03a9)/);
  assert.ok(m, 'Expected fixed R in prompt: ' + prompt);
  return Number(m[1]) * (m[2] === 'k\u03a9' ? 1000 : 1);
}
function parseReadingVpp(prompt) {
  const m = String(prompt).match(/reads\s*([0-9]+(?:\.[0-9]+)?)\s*Vpp/);
  assert.ok(m, 'Expected reading in prompt: ' + prompt);
  return Number(m[1]);
}
function parseDb(text) {
  const m = String(text).match(/(-?[0-9]+(?:\.[0-9]+)?)\s*dB/);
  assert.ok(m, 'Expected dB value in: ' + text);
  return Number(m[1]);
}

async function runCurrentCoreRound(page, options = {}) {
  const round = await page.locator('[data-s2="challenge"]').getAttribute('data-round');
  if (round === 'wave') {
    await clickOption(page, options.waveChoice || 'out');
  } else if (round === 'probe') {
    await clickOption(page, options.probeChoice || 'both');
  }
  await clickAction(page, 'run-core');
  await waitPhase(page, 'testing');
  let snap = options.snapshot;
  if (!snap) {
    const s = await hostState(page);
    snap = refPreview(s.r, s.f);
  }
  await page.evaluate(snapshot => window.__host.resolve(snapshot), snap);
  await waitPhase(page, 'revealed');
  return snap;
}

async function reachCoreKind(page, targetKind) {
  for (let i = 0; i < 6; i += 1) {
    const round = await page.locator('[data-s2="challenge"]').getAttribute('data-round');
    if (round === targetKind) return;
    await runCurrentCoreRound(page);
    await clickAction(page, 'next-core');
    await waitPhase(page, 'predict');
  }
  throw new Error('Could not reach core round ' + targetKind);
}

async function layoutMetrics(page) {
  return page.evaluate(() => {
    const root = document.querySelector('[data-s2="challenge"]');
    const rect = root.getBoundingClientRect();
    const controls = Array.from(root.querySelectorAll('button, input, [role="slider"], [tabindex="0"]'))
      .filter(el => {
        const cs = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return cs.display !== 'none' && cs.visibility !== 'hidden' && !el.hidden && r.width > 0 && r.height > 0;
      });
    const small = controls.map(el => {
      const r = el.getBoundingClientRect();
      return { tag: el.tagName, key: el.getAttribute('data-focus-key') || (el.textContent || '').trim().slice(0, 26), w: Math.round(r.width * 10) / 10, h: Math.round(r.height * 10) / 10 };
    }).filter(item => item.h < 43.5 || (item.tag === 'BUTTON' && item.w < 43.5));
    const docScroll = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth);
    return {
      innerWidth: window.innerWidth,
      innerHeight: window.innerHeight,
      docScrollWidth: docScroll,
      rootLeft: Math.round(rect.left * 10) / 10,
      rootRight: Math.round(rect.right * 10) / 10,
      rootWidth: Math.round(rect.width * 10) / 10,
      overflow: docScroll > window.innerWidth + 1 || rect.right > window.innerWidth + 1 || rect.left < -1,
      controls: controls.length,
      smallTargets: small
    };
  });
}

function relativeLuminance(hex) {
  const clean = hex.replace('#', '');
  const full = clean.length === 3 ? clean.split('').map(c => c + c).join('') : clean;
  const rgb = [0, 2, 4].map(i => parseInt(full.slice(i, i + 2), 16) / 255).map(v => v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4));
  return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
}
function contrastRatio(hexA, hexB) {
  const a = relativeLuminance(hexA);
  const b = relativeLuminance(hexB);
  const hi = Math.max(a, b);
  const lo = Math.min(a, b);
  return (hi + 0.05) / (lo + 0.05);
}

/* -------------------------------------------------------------------------- */
/* Basic harness smoke tests (expanded in later phases)                       */
/* -------------------------------------------------------------------------- */

(async () => {
  const browser = await chromium.launch({
    executablePath: CHROME,
    headless: true,
    args: [
      '--disable-background-networking',
      '--disable-component-update',
      '--disable-sync',
      '--no-first-run',
      '--disable-default-apps',
      '--disable-extensions',
      '--metrics-recording-only',
      '--no-default-browser-check'
    ]
  });

  try {
    // Real local API is required for the initial captured snapshot and real host path.
    GLOBAL_STATE.token = await loginDemo();
    GLOBAL_STATE.labId = await findRcLabId(GLOBAL_STATE.token);
    GLOBAL_STATE.realInitial = await realPreview(GLOBAL_STATE.token, GLOBAL_STATE.labId, 1000, 1000);
    GLOBAL_STATE.realWave = await realPreview(GLOBAL_STATE.token, GLOBAL_STATE.labId, 1000, 3180);
    assert.equal(GLOBAL_STATE.realInitial.resistance_ohm, 1000);
    assert.equal(GLOBAL_STATE.realInitial.frequency_hz, 1000);
    assert.ok(GLOBAL_STATE.realInitial.drive.length >= 128);
    assert.ok(GLOBAL_STATE.realInitial.wave.length >= 128);
    assert.equal(GLOBAL_STATE.realWave.resistance_ohm, 1000);
    assert.equal(GLOBAL_STATE.realWave.frequency_hz, 3180);
    evidence.realCaptures.push({
      stage: 'initial',
      r: GLOBAL_STATE.realInitial.resistance_ohm,
      f: GLOBAL_STATE.realInitial.frequency_hz,
      output_vpp: GLOBAL_STATE.realInitial.output_vpp,
      gain_db: GLOBAL_STATE.realInitial.gain_db,
      cutoff_hz: GLOBAL_STATE.realInitial.cutoff_hz,
      drive_len: GLOBAL_STATE.realInitial.drive.length,
      wave_len: GLOBAL_STATE.realInitial.wave.length
    });

    await test('analytical reference matches S1 contract points and boundaries', async () => {
      const p1000 = refPreview(1000, 1000);
      assert.ok(Math.abs(p1000.output_vpp - 1.69333) < 0.001);
      assert.ok(Math.abs(p1000.gain_db - (-1.44507)) < 0.001);
      assert.ok(Math.abs(p1000.cutoff_hz - 1591.549) < 0.01);
      assert.equal(refClassify(2.0, refBand(2, 0.05), refBand(p1000.output_vpp, 0.05)), 'possible_input');
      assert.equal(refClassify(1.69, refBand(2, 0.05), refBand(p1000.output_vpp, 0.05)), 'consistent');
      assert.equal(refClassify(0.5, refBand(2, 0.05), refBand(p1000.output_vpp, 0.05)), 'mismatch');
      const p100 = refPreview(1000, 100);
      assert.equal(p100.suggested_hz, 1000);
      assert.equal(refClassify(2.0, p100.input_band, p100.output_band), 'inconclusive');
      assert.equal(refPreview(1000, 200).suggested_hz, 1000);
      assert.equal(refPreview(4700, 100).suggested_hz, 200);
      assert.ok(Math.abs(refPreview(2200, 1000).output_vpp - 1.172) < 0.01);
      assert.ok(Math.abs(refPreview(1370, 1450).output_vpp - 1.250) < 0.01);
      for (const r of REF_R) {
        for (const f of REF_F) {
          const p = refPreview(r, f);
          assert.ok(Number.isFinite(p.output_vpp) && p.output_vpp > 0 && p.output_vpp <= 2);
          assert.ok(p.gain_db <= 0);
        }
      }
    });

    await test('module mounts synchronously with exact export, scoped root and no bridge call', async () => {
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const info = await rig.page.evaluate(() => {
          const keys = Object.keys(window.ScopeChallenge);
          const root = document.querySelector('[data-s2="challenge"]');
          return {
            keys,
            mounts: typeof window.ScopeChallenge.mount,
            rootTag: root && root.tagName,
            rootInPanel: root && root.parentElement && root.parentElement.id === 'panel-challenge',
            rootData: root && root.getAttribute('data-s2'),
            phase: root && root.getAttribute('data-phase'),
            bridgeCalls: window.__host.getBridgeCalls().length,
            globalListeners: window.__s2GlobalListeners.filter(item => item.stack.indexOf('rc_challenge.js') >= 0),
            storageCalls: window.__s2StorageCalls.slice()
          };
        });
        assert.deepEqual(info.keys, ['mount']);
        assert.equal(info.mounts, 'function');
        assert.equal(info.rootTag, 'SECTION');
        assert.equal(info.rootInPanel, true);
        assert.equal(info.rootData, 'challenge');
        assert.equal(info.phase, 'predict');
        assert.equal(info.bridgeCalls, 0);
        assert.deepEqual(info.globalListeners, []);
        assert.deepEqual(info.storageCalls, []);
      } finally {
        await closeHost(rig);
      }
    });

    await test('wave flow: prediction required, one setCircuit, waiting, stale ignored, reveal with real initial snapshot numbers', async () => {
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        const prompt = await textOf(page, '[data-s2-challenge="prompt"]');
        assert.ok(prompt.includes('Which waveform') || (await textOf(page, '[data-s2-challenge="question"]')).includes('Which waveform'));
        let runDisabled = await page.locator('[data-s2="challenge"] [data-s2-challenge="run"]').isDisabled();
        assert.equal(runDisabled, true);
        await clickOption(page, 'out');
        runDisabled = await page.locator('[data-s2="challenge"] [data-s2-challenge="run"]').isDisabled();
        assert.equal(runDisabled, false);
        assert.equal((await hostCalls(page)).length, 0);
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        let calls = await hostCalls(page);
        assert.equal(calls.length, 1);
        assert.equal(calls[0].keys, 'f,r');
        assert.ok(calls[0].accepted === true);
        assert.ok(calls[0].r >= 220 && calls[0].r <= 4700);
        assert.ok(calls[0].f >= 50 && calls[0].f <= 5000);
        // Stale snapshot with wrong r/f must not be claimed.
        const stale = refPreview(1000, 1000);
        await page.evaluate(snap => window.__host.resolve(snap), stale);
        assert.equal(await page.locator('[data-s2="challenge"]').getAttribute('data-phase'), 'testing');
        const fresh = refPreview(calls[0].r, calls[0].f);
        // Freeze a real-like shape snapshot; reveal must use snapshot numbers.
        await page.evaluate(snap => window.__host.resolve(snap), fresh);
        await waitPhase(page, 'revealed');
        const revealText = await textOf(page, '[data-s2-challenge="reveal"]');
        assert.ok(revealText.includes('Prediction matched'));
        assert.ok(revealText.includes(fresh.output_vpp.toFixed(2) + ' Vpp'));
        assert.ok(revealText.includes(fresh.gain_db.toFixed(2) + ' dB'));
        assert.ok(revealText.includes('Prediction'));
        assert.ok(revealText.includes('Simulated outcome'));
        assert.equal((await hostCalls(page)).length, 1);
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="prediction-value"]').textContent(), 'OUT across C1 shrinks');
        assert.ok((await textOf(page, '[data-s2-challenge="explanation"]')).includes('shunts more signal to ground'));
      } finally {
        await closeHost(rig);
      }
    });

    await test('mystery optional round unlocks after ambiguous probe capture and avoids uniqueness claim', async () => {
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        // Cycle to probe round deterministically (wave -> cutoff -> probe).
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        let s = await hostState(page);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'revealed');
        await clickAction(page, 'next-core');
        await waitPhase(page, 'predict');
        assert.equal(await page.locator('[data-s2="challenge"]').getAttribute('data-round'), 'cutoff');
        // Run default cutoff prediction; mock resolves analytically.
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        s = await hostState(page);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'revealed');
        await clickAction(page, 'next-core');
        await waitPhase(page, 'predict');
        assert.equal(await page.locator('[data-s2="challenge"]').getAttribute('data-round'), 'probe');
        await clickOption(page, 'both');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        s = await hostState(page);
        const probeSnap = refPreview(s.r, s.f);
        assert.equal(refClassifyModule(1.98, probeSnap.input_band, probeSnap.output_band), 'both');
        await page.evaluate(snap => window.__host.resolve(snap), probeSnap);
        await waitPhase(page, 'revealed');
        const probeReveal = await textOf(page, '[data-s2-challenge="reveal"]');
        assert.ok(probeReveal.includes('ambiguous'));
        assert.ok(probeReveal.includes('cannot identify the probe'));
        assert.ok(!probeReveal.includes('uniquely identifies'));
        const mysteryBtn = page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-open"]');
        assert.equal(await mysteryBtn.count(), 1);
        await mysteryBtn.click();
        await waitPhase(page, 'mystery-predict');
        const obsText = await textOf(page, '[data-s2-challenge="observation"]');
        assert.ok(obsText.includes('actual preview'));
        assert.ok(obsText.includes('1.98 Vpp'));
        // Pick 200 Hz and overlap explanation -> still ambiguous.
        await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-frequency"][data-value="200"]').click();
        await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-explanation"][data-value="ovl"]').click();
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        s = await hostState(page);
        assert.equal(s.f, 200);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'mystery-revealed');
        let mysteryReveal = await textOf(page, '[data-s2-challenge="mystery-reveal"]');
        assert.ok(mysteryReveal.includes('Prediction matched'));
        assert.ok(mysteryReveal.includes('still overlap'));
        assert.ok(!mysteryReveal.includes('separates the probes'));
        await clickAction(page, 'mystery-retry');
        await waitPhase(page, 'mystery-predict');
        await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-frequency"][data-value="1000"]').click();
        await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-explanation"][data-value="sep"]').click();
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        s = await hostState(page);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'mystery-revealed');
        mysteryReveal = await textOf(page, '[data-s2-challenge="mystery-reveal"]');
        assert.ok(mysteryReveal.includes('Prediction matched'));
        assert.ok(mysteryReveal.includes('disjoint'));
        assert.ok(mysteryReveal.includes('not a unique choice'));
        assert.ok(!mysteryReveal.includes('the only frequency'));
      } finally {
        await closeHost(rig);
      }
    });

    await test('static discipline: scoped CSS, prefixed classes, no fetch/storage/global listeners/external code', async () => {
      const css = fs.readFileSync(CSS_PATH, 'utf8');
      const js = fs.readFileSync(JS_PATH, 'utf8');
      assert.ok(!/@import/i.test(css), 'CSS must not import');
      assert.ok(!/gradient\s*\(/i.test(css), 'CSS must not use gradients');
      assert.ok(!/url\s*\(/i.test(css), 'CSS must not reference external or local url assets');
      const urls = (js.match(/https?:\/\/[^\s'"]+/g) || []).filter(u => !u.startsWith('http://www.w3.org/2000/svg'));
      assert.deepEqual(urls, []);
      for (const banned of ['fetch(', 'XMLHttpRequest', 'WebSocket', 'localStorage', 'sessionStorage', 'speechSynthesis', 'setTimeout', 'setInterval', 'Math.random', 'document.addEventListener', 'window.addEventListener', 'sessionStorage.setItem']) {
        assert.ok(!js.includes(banned), 'Module source must not contain ' + banned);
      }
      assert.ok(!/\p{Extended_Pictographic}/u.test(js), 'No emoji in module source');
      assert.ok(!/\p{Extended_Pictographic}/u.test(css), 'No emoji in module CSS');
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const info = await rig.page.evaluate(() => {
          const sheet = Array.from(document.styleSheets).find(s => s.href && s.href.includes('/static/rc_challenge.css'));
          if (!sheet) return { missing: true };
          const selectors = [];
          const keyframes = [];
          function walk(rules) {
            for (const rule of Array.from(rules)) {
              if (rule.selectorText) selectors.push(rule.selectorText);
              else if (rule.name) keyframes.push(rule.name);
              if (rule.cssRules) walk(rule.cssRules);
            }
          }
          walk(sheet.cssRules);
          const root = document.querySelector('[data-s2="challenge"]');
          const classes = new Set();
          root.querySelectorAll('*').forEach(el => el.classList.forEach(c => classes.add(c)));
          root.classList.forEach(c => classes.add(c));
          let styleAttrs = 0;
          let badAttrs = [];
          root.querySelectorAll('*').forEach(el => {
            if (el.hasAttribute('style')) styleAttrs += 1;
            for (const attr of Array.from(el.attributes)) {
              if (/^on/i.test(attr.name)) badAttrs.push(attr.name);
            }
          });
          return {
            selectors, keyframes,
            classes: Array.from(classes),
            styleAttrs,
            badAttrs,
            scripts: root.querySelectorAll('script, iframe, object, embed').length
          };
        });
        assert.ok(!info.missing, 'rc_challenge.css stylesheet loaded');
        assert.ok(info.selectors.length > 60, 'Expected substantive stylesheet, got ' + info.selectors.length);
        for (const selector of info.selectors) {
          assert.ok(selector.includes('[data-s2="challenge"]'), 'Unscoped CSS selector: ' + selector);
        }
        assert.ok(info.keyframes.every(name => name.startsWith('s2-challenge-')));
        assert.ok(info.classes.length > 20);
        for (const cls of info.classes) assert.ok(cls.startsWith('s2-challenge-'), 'Unprefixed class: ' + cls);
        assert.equal(info.styleAttrs, 0);
        assert.deepEqual(info.badAttrs, []);
        assert.equal(info.scripts, 0);
        evidence.metrics.css = { scopedSelectors: info.selectors.length, keyframes: info.keyframes, classCount: info.classes.length };
      } finally {
        await closeHost(rig);
      }
    });

    await test('unsupported bridge hides actions; false, throw and undefined setCircuit stay safe', async () => {
      const noBridge = await openHost(browser, { useRealInitial: true, bridgeMode: 'none' });
      try {
        const { page } = noBridge;
        await page.waitForSelector('[data-s2="challenge"] [data-s2-challenge="unavailable"]');
        assert.equal(await page.locator('[data-s2="challenge"]').isVisible(), true);
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="run"]').count(), 0);
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="demo"]').isHidden(), true);
        assert.equal((await hostCalls(page)).length, 0);
        const unavailable = await textOf(page, '[data-s2-challenge="unavailable"]');
        assert.ok(unavailable.includes('unavailable'));
        await page.evaluate(() => {
          const h = window.__host.getHandle();
          window.__host.destroyTwice();
          h.update(window.__host.getState());
          h.destroy();
        });
        assert.equal(await page.locator('[data-s2="challenge"]').count(), 0);
      } finally {
        await closeHost(noBridge);
      }
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        await clickOption(page, 'out');
        for (const result of ['false', 'throw', 'undefined']) {
          await page.evaluate(v => window.__host.setNextBridgeResult(v), result);
          await clickAction(page, 'run-core');
          await page.waitForFunction(() => {
            const root = document.querySelector('[data-s2="challenge"]');
            const notice = root && root.querySelector('[data-s2-challenge="notice"]');
            return root && root.getAttribute('data-phase') === 'predict' && notice && !notice.hidden && notice.textContent.includes('did not accept');
          });
          assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="option"][data-value="out"]').getAttribute('aria-pressed'), 'true');
          assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="run"]').isEnabled(), true);
        }
        let calls = await hostCalls(page);
        assert.equal(calls.length, 3);
        assert.ok(calls.every(call => call.accepted === false));
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        calls = await hostCalls(page);
        assert.equal(calls.length, 4);
        assert.equal(calls[3].accepted, true);
        const s = await hostState(page);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'revealed');
        assert.ok((await textOf(page, '[data-s2-challenge="verdict"]')).includes('Prediction matched'));
      } finally {
        await closeHost(rig);
      }
    });

    await test('initial loading, error and invalid states recover when a ready preview arrives', async () => {
      for (const status of ['loading', 'error', 'invalid']) {
        const rig = await openHost(browser, { status, snapshot: null, r: 1000, f: 1000 });
        try {
          const { page } = rig;
          await page.waitForSelector('[data-s2="challenge"] [data-s2-challenge="waiting"]');
          const waiting = await textOf(page, '[data-s2-challenge="waiting"]');
          if (status === 'loading') assert.ok(/Loading|preview/i.test(waiting));
          if (status === 'error') assert.ok(/recovers|unavailable/i.test(waiting));
          if (status === 'invalid') assert.ok(/valid|Enter/i.test(waiting));
          assert.equal((await hostCalls(page)).length, 0);
          await page.evaluate(snap => window.__host.resolve(snap), GLOBAL_STATE.realInitial);
          await waitPhase(page, 'predict');
          assert.equal(await page.locator('[data-s2="challenge"]').getAttribute('data-round'), 'wave');
          assert.equal((await hostCalls(page)).length, 0);
        } finally {
          await closeHost(rig);
        }
      }
    });

    await test('deterministic rounds, feasible targets, variants and boundary/off-grid initial states', async () => {
      const collectRounds = async (maxRounds, initialOptions = {}) => {
        const rig = await openHost(browser, Object.assign({ useRealInitial: true, mathRandomGuard: true }, initialOptions));
        try {
          const { page } = rig;
          const collected = [];
          for (let i = 0; i < maxRounds; i += 1) {
            await waitPhase(page, 'predict');
            const round = await page.locator('[data-s2="challenge"]').getAttribute('data-round');
            const question = await textOf(page, '[data-s2-challenge="question"]');
            const prompt = await textOf(page, '[data-s2-challenge="prompt"]');
            const entry = { round, question, prompt };
            if (round === 'wave') {
              await clickOption(page, 'out');
              await clickAction(page, 'run-core');
              await waitPhase(page, 'testing');
              const calls = await hostCalls(page);
              const call = calls[calls.length - 1];
              entry.target = { r: call.r, f: call.f };
              assert.equal(call.keys, 'f,r');
              assert.ok(call.r >= 220 && call.r <= 4700 && call.f >= 50 && call.f <= 5000, 'Wave target in range');
              const s = await hostState(page);
              const snap = refPreview(s.r, s.f);
              assert.ok(!refOverlap(snap.input_band, snap.output_band), 'Wave target bands disjoint');
              assert.ok(snap.output_vpp < snap.input_band[0], 'Wave target clearly shrinks OUT');
              await page.evaluate(x => window.__host.resolve(x), snap);
              await waitPhase(page, 'revealed');
              assert.ok((await textOf(page, '[data-s2-challenge="verdict"]')).includes('Prediction matched'));
              assert.equal(await textOf(page, '[data-field="out-vpp"]'), snap.output_vpp.toFixed(2) + ' Vpp');
              assert.ok(Math.abs(parseDb(await textOf(page, '[data-field="gain-db"]')) - snap.gain_db) <= 0.006);
            } else if (round === 'cutoff') {
              const modeR = (await page.locator('[data-s2-challenge-action="cutoff-mode"][data-mode="r"]').getAttribute('aria-pressed')) === 'true';
              entry.mode = modeR ? 'r' : 'f';
              if (modeR) {
                const targetF = parseTargetHz(prompt);
                const reqR = 1 / (2 * Math.PI * targetF * 1e-7);
                assert.ok(reqR >= 220 && reqR <= 4700, 'Mode R target reachable in limits: ' + reqR);
                assert.ok(targetF >= 50 && targetF <= 5000);
                entry.targetF = targetF;
              } else {
                const fixedR = parseFixedOhm(prompt);
                const fc = 1 / (2 * Math.PI * fixedR * 1e-7);
                assert.ok(fc >= 50 && fc <= 5000, 'Mode F fixed cutoff reachable in limits: ' + fc);
                entry.fixedR = fixedR;
              }
              await clickAction(page, 'run-core');
              await waitPhase(page, 'testing');
              const calls = await hostCalls(page);
              const call = calls[calls.length - 1];
              entry.target = { r: call.r, f: call.f };
              assert.equal(call.keys, 'f,r');
              assert.ok(call.r >= 220 && call.r <= 4700 && call.f >= 50 && call.f <= 5000);
              if (modeR) assert.equal(call.f, entry.targetF);
              else assert.equal(call.r, entry.fixedR);
              const s = await hostState(page);
              const snap = refPreview(s.r, s.f);
              await page.evaluate(x => window.__host.resolve(x), snap);
              await waitPhase(page, 'revealed');
              assert.ok(Math.abs(parseDb(await textOf(page, '[data-field="gain-db"]')) - snap.gain_db) <= 0.006);
              const shownCutoff = parseFirstHz(await textOf(page, '[data-field="cutoff-hz"]'));
              assert.ok(Math.abs(shownCutoff - snap.cutoff_hz) <= Math.max(0.1, snap.cutoff_hz * 0.002), 'Shown cutoff matches snapshot');
            } else if (round === 'probe') {
              const reading = parseReadingVpp(prompt);
              entry.reading = reading;
              assert.ok(reading >= 0 && reading <= 100);
              await clickOption(page, 'in');
              await clickAction(page, 'run-core');
              await waitPhase(page, 'testing');
              const calls = await hostCalls(page);
              const call = calls[calls.length - 1];
              entry.target = { r: call.r, f: call.f };
              assert.equal(call.keys, 'f,r');
              assert.ok(call.r >= 220 && call.r <= 4700 && call.f >= 50 && call.f <= 5000);
              const s = await hostState(page);
              const snap = refPreview(s.r, s.f);
              const expected = refClassifyModule(reading, snap.input_band, snap.output_band);
              const labels = { in: 'IN probe only', out: 'OUT probe only', both: 'Both IN and OUT (ambiguous)', neither: 'Neither (mismatch)' };
              await page.evaluate(x => window.__host.resolve(x), snap);
              await waitPhase(page, 'revealed');
              assert.equal(await textOf(page, '[data-field="classification"]'), labels[expected]);
              assert.ok((await textOf(page, '[data-field="input-band"]')).includes(snap.input_band[0].toFixed(2)));
              assert.equal((await textOf(page, '[data-s2-challenge="verdict"]')).includes('Prediction matched'), expected === 'in');
              entry.outcome = expected;
            }
            collected.push(entry);
            if (i < maxRounds - 1) {
              await clickAction(page, 'next-core');
              await waitPhase(page, 'predict');
            }
          }
          return collected;
        } finally {
          await closeHost(rig);
        }
      };

      const seqA = await collectRounds(12);
      assert.deepEqual(seqA.map(e => e.round), ['wave', 'cutoff', 'probe', 'wave', 'cutoff', 'probe', 'wave', 'cutoff', 'probe', 'wave', 'cutoff', 'probe']);
      assert.ok(seqA.some(e => e.round === 'cutoff' && e.mode === 'r'));
      assert.ok(seqA.some(e => e.round === 'cutoff' && e.mode === 'f'));
      assert.deepEqual(seqA.filter(e => e.round === 'probe').map(e => e.outcome), ['both', 'out', 'in', 'neither']);
      const readings = seqA.filter(e => e.round === 'probe').map(e => e.reading);
      assert.equal(new Set(readings).size >= 3, true);
      const seqB = await collectRounds(3);
      assert.deepEqual(seqB, seqA.slice(0, 3), 'Deterministic round selection and targets across fresh sessions');

      for (const init of [{ r: 220, f: 50 }, { r: 4700, f: 5000 }, { r: 1370, f: 1450 }]) {
        const rig = await openHost(browser, { r: init.r, f: init.f, snapshot: refPreview(init.r, init.f), mathRandomGuard: true });
        try {
          const { page } = rig;
          await waitPhase(page, 'predict');
          assert.equal(await page.locator('[data-s2="challenge"]').getAttribute('data-round'), 'wave');
          await runCurrentCoreRound(page);
          await clickAction(page, 'next-core');
          await waitPhase(page, 'predict');
          assert.equal(await page.locator('[data-s2="challenge"]').getAttribute('data-round'), 'cutoff');
          const prompt = await textOf(page, '[data-s2-challenge="prompt"]');
          if (prompt.includes('Target cutoff:')) {
            const targetF = parseTargetHz(prompt);
            const reqR = 1 / (2 * Math.PI * targetF * 1e-7);
            assert.ok(reqR >= 220 && reqR <= 4700);
            assert.ok(targetF >= 50 && targetF <= 5000);
          } else {
            const fixedR = parseFixedOhm(prompt);
            const fc = 1 / (2 * Math.PI * fixedR * 1e-7);
            assert.ok(fc >= 50 && fc <= 5000);
          }
          await runCurrentCoreRound(page);
          await clickAction(page, 'next-core');
          await waitPhase(page, 'predict');
          assert.equal(await page.locator('[data-s2="challenge"]').getAttribute('data-round'), 'probe');
          const reading = parseReadingVpp(await textOf(page, '[data-s2-challenge="prompt"]'));
          assert.ok(reading >= 0 && reading <= 100);
        } finally {
          await closeHost(rig);
        }
      }
    });

    await test('wave preview handles manual change, reset, error retry, invalid and cancel with focus restoration', async () => {
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        assert.equal((await hostCalls(page)).length, 1);
        // Manual host change during preview cancels and preserves prediction.
        await page.evaluate(() => window.__host.manualSet(1500, 800));
        await waitPhase(page, 'predict');
        let notice = await textOf(page, '[data-s2-challenge="notice"]');
        assert.ok(notice.includes('manually') && notice.includes('cancelled'));
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="option"][data-value="out"]').getAttribute('aria-pressed'), 'true');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="run"]').isEnabled(), true);
        assert.equal((await hostCalls(page)).length, 1);
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="reveal"]').count(), 0);
        // Re-run from new host state to the same round target.
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        let s = await hostState(page);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'revealed');
        // Retry, then reset during preview.
        await clickAction(page, 'retry-core');
        await waitPhase(page, 'predict');
        await page.evaluate(() => window.__host.manualSet(1500, 800));
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        const callsBeforeReset = (await hostCalls(page)).length;
        await page.evaluate(() => window.__host.reset());
        await waitPhase(page, 'predict');
        notice = await textOf(page, '[data-s2-challenge="notice"]');
        assert.ok(notice.includes('reset') && notice.includes('cancelled'));
        assert.equal((await hostCalls(page)).length, callsBeforeReset);
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="option"][data-value="out"]').getAttribute('aria-pressed'), 'true');
        // Preview error keeps prediction locked and Retry test works.
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        const callsBeforeError = (await hostCalls(page)).length;
        await page.evaluate(() => window.__host.fail('error'));
        await page.waitForFunction(() => {
          const root = document.querySelector('[data-s2="challenge"]');
          const title = root && root.querySelector('[data-s2-challenge="test-status"]');
          return root && root.getAttribute('data-phase') === 'testing' && title && title.textContent.includes('unavailable');
        });
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="retry-test"]').count(), 1);
        assert.ok((await textOf(page, '[data-s2-challenge="locked-prediction"]')).includes('OUT across C1 shrinks'));
        await clickAction(page, 'retry-test');
        await waitPhase(page, 'testing');
        assert.equal((await hostCalls(page)).length, callsBeforeError + 1);
        s = await hostState(page);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'revealed');
        // Cancel button restores focus to Run test.
        await clickAction(page, 'retry-core');
        await waitPhase(page, 'predict');
        await page.evaluate(() => window.__host.manualSet(1500, 800));
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        await clickAction(page, 'cancel-test');
        await waitPhase(page, 'predict');
        notice = await textOf(page, '[data-s2-challenge="notice"]');
        assert.ok(notice.includes('cancelled'));
        const focusedKey = await page.evaluate(() => document.activeElement && document.activeElement.getAttribute('data-focus-key'));
        assert.equal(focusedKey, 'run-core');
        // Invalid settings during preview cancel cleanly.
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        await page.evaluate(() => window.__host.manualSet(NaN, 100));
        await waitPhase(page, 'predict');
        notice = await textOf(page, '[data-s2-challenge="notice"]');
        assert.ok(notice.includes('invalid'));
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="option"][data-value="out"]').getAttribute('aria-pressed'), 'true');
        assert.deepEqual(rig.pageErrors, []);
      } finally {
        await closeHost(rig);
      }
    });

    await test('tab switch hides module, cancels pending, blocks hidden input and stops animation', async () => {
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        const callsBefore = (await hostCalls(page)).length;
        await page.evaluate(() => window.__host.setActive(false));
        let hidden = await page.evaluate(() => {
          const root = document.querySelector('[data-s2="challenge"]');
          return { hidden: root.hidden, active: root.getAttribute('data-active'), inPanel: root.parentElement.id };
        });
        assert.equal(hidden.hidden, true);
        assert.equal(hidden.active, 'false');
        // Synthetic click on hidden controls must be ignored.
        const hiddenResult = await page.evaluate(() => {
          const root = document.querySelector('[data-s2="challenge"]');
          const buttons = root.querySelectorAll('button');
          buttons.forEach(btn => btn.click());
          return { calls: window.__host.getBridgeCalls().length, hidden: root.hidden };
        });
        assert.equal(hiddenResult.calls, callsBefore);
        assert.equal(hiddenResult.hidden, true);
        await page.evaluate(() => window.__host.setActive(true));
        await waitPhase(page, 'predict');
        const notice = await textOf(page, '[data-s2-challenge="notice"]');
        assert.ok(notice.includes('left Predict'));
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="option"][data-value="out"]').getAttribute('aria-pressed'), 'true');
        assert.equal((await hostCalls(page)).length, callsBefore);
        // Run to reveal, then hide to stop animation while keeping result.
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        const s = await hostState(page);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'revealed');
        const animBefore = await page.evaluate(() => {
          const el = document.querySelector('[data-s2="challenge"] .s2-challenge-reveal');
          return el ? el.getAnimations().length : -1;
        });
        assert.ok(animBefore >= 1, 'Reveal should animate in normal motion');
        await page.evaluate(() => window.__host.setActive(false));
        const animHidden = await page.evaluate(() => {
          const root = document.querySelector('[data-s2="challenge"]');
          return { anims: root.getAnimations({ subtree: true }).length, hidden: root.hidden };
        });
        assert.equal(animHidden.anims, 0);
        assert.equal(animHidden.hidden, true);
        await page.evaluate(() => window.__host.setActive(true));
        await waitPhase(page, 'revealed');
        const animBack = await page.evaluate(() => {
          const el = document.querySelector('[data-s2="challenge"] .s2-challenge-reveal');
          return { anims: el ? el.getAnimations().length : -1, reveal: !!el };
        });
        assert.equal(animBack.reveal, true);
        assert.equal(animBack.anims, 0, 'Hidden interruption does not replay entry animation');
        assert.ok((await textOf(page, '[data-s2-challenge="reveal"]')).includes('Prediction matched'));
      } finally {
        await closeHost(rig);
      }
    });

    await test('repeated identical updates keep DOM/focus; identical retry needs no new preview; destroy is clean', async () => {
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        const s = await hostState(page);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'revealed');
        const before = await page.evaluate(() => {
          const el = document.querySelector('[data-s2="challenge"] .s2-challenge-reveal');
          window.__sameReveal = el;
          window.__sameRunCalls = window.__host.getBridgeCalls().length;
          return { calls: window.__host.getBridgeCalls().length, focusKey: document.activeElement && document.activeElement.getAttribute('data-focus-key') };
        });
        await page.evaluate(() => { window.__host.rebroadcastSame(); window.__host.rebroadcastSame(); window.__host.rebroadcastSame(); });
        const after = await page.evaluate(() => {
          const el = document.querySelector('[data-s2="challenge"] .s2-challenge-reveal');
          return {
            same: el === window.__sameReveal,
            calls: window.__host.getBridgeCalls().length,
            focusKey: document.activeElement && document.activeElement.getAttribute('data-focus-key'),
            anims: el ? el.getAnimations().length : -1
          };
        });
        assert.equal(after.same, true);
        assert.equal(after.calls, before.calls);
        assert.equal(before.focusKey, 'reveal-title', 'Reveal moves focus to reveal heading');
        assert.equal(after.focusKey, 'reveal-title');
        assert.ok(after.anims <= 1);
        // Retry same round: host settings already equal target and ready -> no broadcast, module resolves synchronously.
        await clickAction(page, 'retry-core');
        await waitPhase(page, 'predict');
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'revealed');
        const calls = await hostCalls(page);
        assert.equal(calls.length, before.calls + 1);
        assert.equal(calls[calls.length - 1].accepted, true);
        assert.ok((await textOf(page, '[data-s2-challenge="verdict"]')).includes('Prediction matched'));
        // Destroy is idempotent and removes module DOM without bridge calls.
        const callCountBeforeDestroy = calls.length;
        const destroyInfo = await page.evaluate(() => {
          const h = window.__host.getHandle();
          window.__host.destroyTwice();
          h.update(window.__host.getState());
          h.destroy();
          return {
            roots: document.querySelectorAll('[data-s2="challenge"]').length,
            calls: window.__host.getBridgeCalls().length,
            listeners: window.__s2GlobalListeners.filter(item => item.stack.indexOf('rc_challenge.js') >= 0).length,
            storage: window.__s2StorageCalls.length
          };
        });
        assert.equal(destroyInfo.roots, 0);
        assert.equal(destroyInfo.calls, callCountBeforeDestroy);
        assert.equal(destroyInfo.listeners, 0);
        assert.equal(destroyInfo.storage, 0);
        assert.deepEqual(rig.pageErrors, []);
      } finally {
        await closeHost(rig);
      }
    });

    await test('cutoff mode R: off-grid exact solution, SVG keyboard and pointer control', async () => {
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        await reachCoreKind(page, 'cutoff');
        const prompt = await textOf(page, '[data-s2-challenge="prompt"]');
        const targetF = parseTargetHz(prompt);
        const requiredR = 1 / (2 * Math.PI * targetF * 1e-7);
        assert.ok(requiredR >= 220 && requiredR <= 4700);
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge-action="cutoff-mode"][data-mode="r"]').getAttribute('aria-pressed'), 'true');
        const chosenR = Math.round(requiredR * 100) / 100;
        const input = page.locator('[data-s2="challenge"] [data-s2-challenge="cutoff-input"]');
        await input.fill(String(chosenR));
        assert.ok(Math.abs(Number(await input.inputValue()) - chosenR) < 1e-9);
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        let calls = await hostCalls(page);
        let call = calls[calls.length - 1];
        assert.equal(call.keys, 'f,r');
        assert.equal(call.r, chosenR);
        assert.equal(call.f, targetF);
        const s = await hostState(page);
        const snap = refPreview(s.r, s.f);
        assert.ok(Math.abs(snap.gain_db - (-3.0103)) < 0.05, 'Off-grid R is analytically near -3 dB');
        await page.evaluate(x => window.__host.resolve(x), snap);
        await waitPhase(page, 'revealed');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'true');
        assert.ok(Math.abs(parseDb(await textOf(page, '[data-field="gain-db"]')) - snap.gain_db) <= 0.006);
        const shownCutoff = parseFirstHz(await textOf(page, '[data-field="cutoff-hz"]'));
        assert.ok(Math.abs(shownCutoff - snap.cutoff_hz) <= 30);
        assert.ok((await textOf(page, '[data-s2-challenge="prediction-value"]')).includes('R ='));
        assert.ok((await textOf(page, '[data-s2-challenge="explanation"]')).includes('within 0.5 dB'));
        assert.ok((await textOf(page, '[data-s2-challenge="explanation"]')).includes('1/\u221a2'));
        // Keyboard equivalent control on the SVG slider.
        await clickAction(page, 'retry-core');
        await waitPhase(page, 'predict');
        const callsBeforeKeys = (await hostCalls(page)).length;
        const track = page.locator('[data-s2="challenge"] [data-s2-challenge="track"]');
        await track.focus();
        const readValue = async () => Number(await track.getAttribute('aria-valuenow'));
        await page.keyboard.press('Home');
        assert.equal(await readValue(), 220);
        assert.equal(await input.inputValue(), '220');
        await page.keyboard.press('ArrowRight');
        const vRight = await readValue();
        assert.ok(vRight > 220 && vRight < 300);
        await page.keyboard.press('PageUp');
        const vPageUp = await readValue();
        assert.ok(vPageUp > vRight);
        await page.keyboard.press('End');
        assert.equal(await readValue(), 4700);
        await page.keyboard.press('ArrowLeft');
        const vLeft = await readValue();
        assert.ok(vLeft < 4700 && vLeft > 4000);
        await page.keyboard.press('PageDown');
        assert.ok((await readValue()) < vLeft);
        await page.keyboard.press('Enter');
        await page.keyboard.press(' ');
        assert.equal((await hostCalls(page)).length, callsBeforeKeys, 'Enter/Space on slider never calls setCircuit');
        const focusKey = await page.evaluate(() => document.activeElement && document.activeElement.getAttribute('data-focus-key'));
        assert.equal(focusKey, 'cutoff-track');
        assert.ok((await track.getAttribute('aria-valuetext')).endsWith('\u03a9'));
        // Pointer click and drag equivalence.
        const box = await track.boundingBox();
        const y = box.y + box.height * (146 / 184);
        const xAt = unit => box.x + box.width * (unit / 340);
        await page.mouse.click(xAt(46), y);
        const low = await readValue();
        assert.ok(low >= 220 && low <= 320, 'Left pointer position selects low R: ' + low);
        await page.mouse.click(xAt(298), y);
        const high = await readValue();
        assert.ok(high >= 3800 && high <= 4700, 'Right pointer position selects high R: ' + high);
        assert.equal(Number(await input.inputValue()), high);
        await page.mouse.move(xAt(50), y);
        await page.mouse.down();
        await page.mouse.move(xAt(280), y, { steps: 6 });
        const midDrag = await readValue();
        assert.ok(midDrag > low, 'Drag moves marker up');
        await page.mouse.up();
        const dragged = await readValue();
        assert.ok(dragged >= midDrag && dragged > low && dragged <= 4700);
        assert.equal(Number(await input.inputValue()), dragged);
        assert.equal((await hostCalls(page)).length, callsBeforeKeys, 'Pointer control never calls setCircuit');
        assert.deepEqual(rig.pageErrors, []);
      } finally {
        await closeHost(rig);
      }
    });

    await test('cutoff mode F: toggle, reachable exact solution, range limits and far boundary runs', async () => {
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        await reachCoreKind(page, 'cutoff');
        await page.locator('[data-s2="challenge"] [data-s2-challenge-action="cutoff-mode"][data-mode="f"]').click();
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge-action="cutoff-mode"][data-mode="f"]').getAttribute('aria-pressed'), 'true');
        const prompt = await textOf(page, '[data-s2-challenge="prompt"]');
        const fixedR = parseFixedOhm(prompt);
        const expectedFc = 1 / (2 * Math.PI * fixedR * 1e-7);
        assert.ok(expectedFc >= 50 && expectedFc <= 5000);
        const track = page.locator('[data-s2="challenge"] [data-s2-challenge="track"]');
        assert.equal(await track.getAttribute('aria-valuemin'), '50');
        assert.equal(await track.getAttribute('aria-valuemax'), '5000');
        const input = page.locator('[data-s2="challenge"] [data-s2-challenge="cutoff-input"]');
        // Per-mode values are retained when toggling before running.
        await input.fill('200');
        await page.locator('[data-s2="challenge"] [data-s2-challenge-action="cutoff-mode"][data-mode="r"]').click();
        const rModeValue = Number(await input.inputValue());
        assert.ok(rModeValue >= 220 && rModeValue <= 4700);
        await page.locator('[data-s2="challenge"] [data-s2-challenge-action="cutoff-mode"][data-mode="f"]').click();
        assert.equal(Number(await input.inputValue()), 200);
        // Validation inside/outside range.
        await input.fill('50');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="cutoff-error"]').isHidden(), true);
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="run"]').isEnabled(), true);
        await input.fill('49.9');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="cutoff-error"]').isVisible(), true);
        assert.ok((await textOf(page, '[data-s2-challenge="cutoff-error"]')).includes('50 and 5000'));
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="run"]').isDisabled(), true);
        await input.fill('5000');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="cutoff-error"]').isHidden(), true);
        // Exact reachable frequency from independent reference.
        const chosenF = Math.round(expectedFc);
        await input.fill(String(chosenF));
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        let calls = await hostCalls(page);
        let call = calls[calls.length - 1];
        assert.equal(call.r, fixedR);
        assert.equal(call.f, chosenF);
        let s = await hostState(page);
        let snap = refPreview(s.r, s.f);
        assert.ok(Math.abs(snap.gain_db - (-3.0103)) < 0.05);
        await page.evaluate(x => window.__host.resolve(x), snap);
        await waitPhase(page, 'revealed');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'true');
        assert.ok((await textOf(page, '[data-s2-challenge="prediction-value"]')).includes('f ='));
        // Far boundary runs at f = 50 and f = 5000 are accepted and reveal honest numbers.
        await clickAction(page, 'retry-core');
        await waitPhase(page, 'predict');
        await page.locator('[data-s2="challenge"] [data-s2-challenge-action="cutoff-mode"][data-mode="f"]').click();
        await input.fill('50');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        calls = await hostCalls(page);
        call = calls[calls.length - 1];
        assert.equal(call.r, fixedR);
        assert.equal(call.f, 50);
        s = await hostState(page);
        snap = refPreview(s.r, s.f);
        assert.ok(snap.gain_db > -3.0103);
        await page.evaluate(x => window.__host.resolve(x), snap);
        await waitPhase(page, 'revealed');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'false');
        let explanation = await textOf(page, '[data-s2-challenge="explanation"]');
        assert.ok(explanation.includes('above -3.01 dB'));
        assert.ok(explanation.includes('Raise the frequency'));
        assert.ok(Math.abs(parseDb(await textOf(page, '[data-field="gain-db"]')) - snap.gain_db) <= 0.006);
        await clickAction(page, 'retry-core');
        await waitPhase(page, 'predict');
        await page.locator('[data-s2="challenge"] [data-s2-challenge-action="cutoff-mode"][data-mode="f"]').click();
        await input.fill('5000');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        calls = await hostCalls(page);
        call = calls[calls.length - 1];
        assert.equal(call.r, fixedR);
        assert.equal(call.f, 5000);
        s = await hostState(page);
        snap = refPreview(s.r, s.f);
        assert.ok(snap.gain_db < -3.0103);
        await page.evaluate(x => window.__host.resolve(x), snap);
        await waitPhase(page, 'revealed');
        explanation = await textOf(page, '[data-s2-challenge="explanation"]');
        assert.ok(explanation.includes('below -3.01 dB'));
        assert.ok(explanation.includes('Lower the frequency'));
        assert.equal(await textOf(page, '[data-s2-challenge="prediction-value"]'), 'f = 5 kHz');
        assert.deepEqual(rig.pageErrors, []);
      } finally {
        await closeHost(rig);
      }
    });

    await test('cutoff validation, retry/restore baseline and focus', async () => {
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        await reachCoreKind(page, 'cutoff');
        const prompt = await textOf(page, '[data-s2-challenge="prompt"]');
        const targetF = parseTargetHz(prompt);
        const input = page.locator('[data-s2="challenge"] [data-s2-challenge="cutoff-input"]');
        const callsBeforeInvalid = (await hostCalls(page)).length;
        await input.fill('100');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="cutoff-error"]').isVisible(), true);
        assert.ok((await textOf(page, '[data-s2-challenge="cutoff-error"]')).includes('220 and 4700'));
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="run"]').isDisabled(), true);
        await input.fill('6000');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="run"]').isDisabled(), true);
        await input.fill('4700');
        assert.equal(await page.locator('[data-s2-challenge="cutoff-error"]').isHidden(), true);
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="run"]').isEnabled(), true);
        assert.equal((await hostCalls(page)).length, callsBeforeInvalid);
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        let calls = await hostCalls(page);
        assert.equal(calls[calls.length - 1].r, 4700);
        assert.equal(calls[calls.length - 1].f, targetF);
        let s = await hostState(page);
        let snap = refPreview(s.r, s.f);
        await page.evaluate(x => window.__host.resolve(x), snap);
        await waitPhase(page, 'revealed');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'false');
        assert.ok((await textOf(page, '[data-s2-challenge="verdict"]')).includes('did not match'));
        assert.ok(Math.abs(parseDb(await textOf(page, '[data-field="gain-db"]')) - snap.gain_db) <= 0.006);
        let explanation = await textOf(page, '[data-s2-challenge="explanation"]');
        assert.ok(explanation.includes('below -3.01 dB'));
        assert.ok(explanation.includes('Try a smaller R'));
        const beforeRetryCalls = (await hostCalls(page)).length;
        await clickAction(page, 'retry-core');
        await waitPhase(page, 'predict');
        assert.equal((await hostCalls(page)).length, beforeRetryCalls);
        assert.equal(Number(await input.inputValue()), 4700);
        const retryFocus = await page.evaluate(() => document.activeElement && document.activeElement.getAttribute('data-focus-key'));
        assert.equal(retryFocus, 'cutoff-track');
        // Run again, then Restore circuit returns baseline captured at round start (wave target).
        await page.evaluate(() => window.__host.manualSet(1500, 800));
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        s = await hostState(page);
        snap = refPreview(s.r, s.f);
        await page.evaluate(x => window.__host.resolve(x), snap);
        await waitPhase(page, 'revealed');
        const restoreCallsBefore = (await hostCalls(page)).length;
        await clickAction(page, 'restore-core');
        await waitPhase(page, 'predict');
        calls = await hostCalls(page);
        assert.equal(calls.length, restoreCallsBefore + 1);
        assert.equal(calls[calls.length - 1].r, 1000);
        assert.equal(calls[calls.length - 1].f, 3180);
        assert.ok((await textOf(page, '[data-s2-challenge="notice"]')).includes('restored'));
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="reveal"]').count(), 0);
        assert.equal(Number(await input.inputValue()), 4700);
        assert.deepEqual(rig.pageErrors, []);
      } finally {
        await closeHost(rig);
      }
    });

    await test('probe variants: ambiguous copy, tie and rounding parity with S1 bands', async () => {
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        await reachCoreKind(page, 'probe');
        const prompt = await textOf(page, '[data-s2-challenge="prompt"]');
        const reading = parseReadingVpp(prompt);
        assert.equal(reading, 1.98);
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="option"]').count(), 4);
        assert.ok((await textOf(page, '[data-s2-challenge="option"][data-value="both"]')).includes('Both IN and OUT (ambiguous)'));
        await clickOption(page, 'both');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        let s = await hostState(page);
        let snap = refPreview(s.r, s.f);
        // Exact shared boundary: reading at upper edge of IN band and lower edge of OUT band -> ambiguous.
        snap.input_band = [1.9, reading];
        snap.output_band = [reading, 2.06];
        await page.evaluate(x => window.__host.resolve(x), snap);
        await waitPhase(page, 'revealed');
        assert.equal(await textOf(page, '[data-field="classification"]'), 'Both IN and OUT (ambiguous)');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'true');
        let explanation = await textOf(page, '[data-s2-challenge="explanation"]');
        assert.ok(explanation.includes('lies in both bands'));
        assert.ok(explanation.includes('cannot identify the probe'));
        assert.ok(explanation.includes('suggests trying 1 kHz'), 'Explanation: ' + explanation + ' | suggested=' + snap.suggested_hz);
        assert.ok(!explanation.includes('uniquely identifies the probe'));
      } finally {
        await closeHost(rig);
      }

      const rig2 = await openHost(browser, { useRealInitial: true });
      try {
        const { page } = rig2;
        await waitPhase(page, 'predict');
        for (let i = 0; i < 5; i += 1) {
          await runCurrentCoreRound(page);
          await clickAction(page, 'next-core');
          await waitPhase(page, 'predict');
        }
        assert.equal(await page.locator('[data-s2="challenge"]').getAttribute('data-round'), 'probe');
        const reading = parseReadingVpp(await textOf(page, '[data-s2-challenge="prompt"]'));
        assert.ok(reading > 0.5 && reading < 1.5);
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        let s = await hostState(page);
        let snap = refPreview(s.r, s.f);
        // Inclusive epsilon parity with S1: readable boundary within 1e-9 is still inside OUT band.
        snap.input_band = [1.9, 2.1];
        snap.output_band = [0.8, reading - 5e-10];
        await page.evaluate(x => window.__host.resolve(x), snap);
        await waitPhase(page, 'revealed');
        assert.equal(await textOf(page, '[data-field="classification"]'), 'OUT probe only');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'true');
        await clickAction(page, 'retry-core');
        await waitPhase(page, 'predict');
        await page.evaluate(() => window.__host.manualSet(1500, 800));
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        s = await hostState(page);
        snap = refPreview(s.r, s.f);
        // Just outside by 1e-6 flips the inclusive classification to neither.
        snap.input_band = [1.9, 2.1];
        snap.output_band = [0.8, reading - 1e-6];
        await page.evaluate(x => window.__host.resolve(x), snap);
        await waitPhase(page, 'revealed');
        assert.equal(await textOf(page, '[data-field="classification"]'), 'Neither (mismatch)');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'false');
        assert.ok((await textOf(page, '[data-s2-challenge="verdict"]')).includes('did not match'));
        const explanation2 = await textOf(page, '[data-s2-challenge="explanation"]');
        assert.ok(explanation2.includes('outside both'));
        assert.deepEqual(rig2.pageErrors, []);
      } finally {
        await closeHost(rig2);
      }
    });

    await test('mystery: actual observation, candidates, touch/adversarial bands, local attempts, cancel and back', async () => {
      const rig = await openHost(browser, { useRealInitial: true });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        await reachCoreKind(page, 'probe');
        const reading = parseReadingVpp(await textOf(page, '[data-s2-challenge="prompt"]'));
        await clickOption(page, 'both');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        let s = await hostState(page);
        const probeSnap = refPreview(s.r, s.f);
        const obsR = s.r;
        const obsF = s.f;
        await page.evaluate(x => window.__host.resolve(x), probeSnap);
        await waitPhase(page, 'revealed');
        await clickAction(page, 'mystery-open');
        await waitPhase(page, 'mystery-predict');
        const obsText = await textOf(page, '[data-s2-challenge="observation"]');
        assert.ok(obsText.includes('actual preview'));
        assert.ok(obsText.includes('1.98 Vpp'));
        assert.ok(obsText.includes('both include'));
        assert.ok(obsText.includes(probeSnap.input_band[0].toFixed(2)));
        assert.ok(obsText.includes(probeSnap.output_band[1].toFixed(2)));
        const candidates = await page.evaluate(() => Array.from(document.querySelectorAll('[data-s2="challenge"] [data-s2-challenge="mystery-frequency"]')).map(el => Number(el.getAttribute('data-value'))));
        assert.ok(candidates.length >= 3);
        assert.deepEqual(candidates, candidates.slice().sort((a, b) => a - b));
        assert.equal(new Set(candidates).size, candidates.length);
        for (const f of candidates) {
          assert.ok(f >= 50 && f <= 5000);
          assert.ok(Math.abs(f - obsF) > Math.max(1e-9, obsF * 0.01));
        }
        let overlapCandidate = null;
        let separateCandidate = null;
        for (const f of candidates) {
          const p = refPreview(obsR, f);
          if (refOverlap(p.input_band, p.output_band)) overlapCandidate = overlapCandidate == null ? f : overlapCandidate;
          else separateCandidate = separateCandidate == null ? f : separateCandidate;
        }
        assert.ok(overlapCandidate != null && separateCandidate != null);
        const chooseMystery = async (f, exp) => {
          await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-frequency"][data-value="' + f + '"]').click();
          await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-explanation"][data-value="' + exp + '"]').click();
        };
        // Wrong explanation at an overlapping frequency.
        await chooseMystery(overlapCandidate, 'sep');
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        let calls = await hostCalls(page);
        let call = calls[calls.length - 1];
        assert.equal(call.r, obsR);
        assert.equal(call.f, overlapCandidate);
        assert.equal(call.keys, 'f,r');
        s = await hostState(page);
        await page.evaluate(x => window.__host.resolve(x), refPreview(s.r, s.f));
        await waitPhase(page, 'mystery-revealed');
        let reveal = await textOf(page, '[data-s2-challenge="mystery-reveal"]');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'false');
        let explanation = await textOf(page, '[data-s2-challenge="explanation"]');
        assert.ok(explanation.includes('still overlap'));
        assert.ok(explanation.includes('does not uniquely identify'));
        assert.ok(explanation.includes('suggests 1 kHz'));
        assert.ok(!explanation.includes('separates the probes'));
        assert.ok(reveal.includes('Local attempts this session: 1'));
        // Wrong explanation at a separating frequency.
        await clickAction(page, 'mystery-retry');
        await waitPhase(page, 'mystery-predict');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-run"]').isDisabled(), true);
        assert.ok((await textOf(page, '[data-s2-challenge="mystery-attempts"]')).includes('Local attempts in this session: 1'));
        await chooseMystery(separateCandidate, 'ovl');
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        s = await hostState(page);
        await page.evaluate(x => window.__host.resolve(x), refPreview(s.r, s.f));
        await waitPhase(page, 'mystery-revealed');
        explanation = await textOf(page, '[data-s2-challenge="explanation"]');
        assert.ok(explanation.includes('disjoint'));
        assert.ok(explanation.includes('not a unique choice'));
        assert.ok(!explanation.includes('the only frequency'));
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'false');
        // Correct explanation at a different separating frequency.
        const otherSeparate = candidates.filter(f => !refOverlap(refPreview(obsR, f).input_band, refPreview(obsR, f).output_band))[1];
        assert.ok(otherSeparate != null && otherSeparate !== separateCandidate);
        await clickAction(page, 'mystery-retry');
        await waitPhase(page, 'mystery-predict');
        await chooseMystery(otherSeparate, 'sep');
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        s = await hostState(page);
        await page.evaluate(x => window.__host.resolve(x), refPreview(s.r, s.f));
        await waitPhase(page, 'mystery-revealed');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'true');
        assert.ok((await textOf(page, '[data-s2-challenge="mystery-reveal"]')).includes('Local attempts this session: 3'));
        // Touching bands: overlap at a single boundary remains ambiguous after rounding.
        await clickAction(page, 'mystery-retry');
        await waitPhase(page, 'mystery-predict');
        await chooseMystery(overlapCandidate, 'ovl');
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        s = await hostState(page);
        let touchSnap = refPreview(s.r, s.f);
        touchSnap.input_band = [1.9, 2.1];
        touchSnap.output_band = [1.7, 1.9];
        await page.evaluate(x => window.__host.resolve(x), touchSnap);
        await waitPhase(page, 'mystery-revealed');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'true');
        explanation = await textOf(page, '[data-s2-challenge="explanation"]');
        assert.ok(explanation.includes('only meet at the edge'));
        assert.ok(explanation.includes('not decisive'));
        assert.ok(!explanation.includes('disjoint'));
        assert.ok((await textOf(page, '[data-field="overlap-range"]')).includes('overlap'));
        // Adversarial snapshot overrides the frequency assumption: separate candidate still overlaps in actual bands.
        await clickAction(page, 'mystery-retry');
        await waitPhase(page, 'mystery-predict');
        await chooseMystery(separateCandidate, 'ovl');
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        s = await hostState(page);
        let advSnap = refPreview(s.r, s.f);
        advSnap.input_band = [1.9, 2.1];
        advSnap.output_band = [1.85, 2.05];
        await page.evaluate(x => window.__host.resolve(x), advSnap);
        await waitPhase(page, 'mystery-revealed');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'true');
        explanation = await textOf(page, '[data-s2-challenge="explanation"]');
        assert.ok(explanation.includes('still overlap'));
        assert.ok(!explanation.includes('disjoint'));
        assert.ok((await textOf(page, '[data-s2-challenge="mystery-reveal"]')).includes('Local attempts this session: 5'));
        // Hidden tab cancels mystery test, keeps choices; reset and manual change cancel too.
        await clickAction(page, 'mystery-retry');
        await waitPhase(page, 'mystery-predict');
        await page.evaluate(() => window.__host.manualSet(1500, 800));
        await chooseMystery(separateCandidate, 'sep');
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        await page.evaluate(() => window.__host.setActive(false));
        await page.evaluate(() => window.__host.setActive(true));
        await waitPhase(page, 'mystery-predict');
        assert.ok((await textOf(page, '[data-s2-challenge="notice"]')).includes('left Predict'));
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-frequency"][data-value="' + separateCandidate + '"]').getAttribute('aria-pressed'), 'true');
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-run"]').isEnabled(), true);
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        await page.evaluate(() => window.__host.reset());
        await waitPhase(page, 'mystery-predict');
        assert.ok((await textOf(page, '[data-s2-challenge="notice"]')).includes('reset'));
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-frequency"][data-value="' + separateCandidate + '"]').getAttribute('aria-pressed'), 'true');
        // Manual host change during mystery preview.
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        await page.evaluate(() => window.__host.manualSet(1500, 800));
        await waitPhase(page, 'mystery-predict');
        assert.ok((await textOf(page, '[data-s2-challenge="notice"]')).includes('manually'));
        // Back returns to the preserved core reveal and reopening keeps local attempts.
        await clickAction(page, 'mystery-back');
        await waitPhase(page, 'revealed');
        assert.equal(await page.locator('[data-s2="challenge"]').getAttribute('data-round'), 'probe');
        assert.ok((await textOf(page, '[data-s2-challenge="reveal"]')).includes('ambiguous'));
        await clickAction(page, 'mystery-open');
        await waitPhase(page, 'mystery-predict');
        assert.ok((await textOf(page, '[data-s2-challenge="mystery-attempts"]')).includes('Local attempts in this session: 5'));
        calls = await hostCalls(page);
        assert.ok(calls.every(c => c.keys === 'f,r'));
        assert.deepEqual(rig.pageErrors, []);
      } finally {
        await closeHost(rig);
      }
    });

    await test('classroom demo commits prediction in one click; history untouched and never saved', async () => {
      const sampleHistory = [{ id: 7, r: 1000, f: 1000, reading: 1.69, verdict: 'consistent', nominal: true, suggested: null, saved: true }];
      const rig = await openHost(browser, { useRealInitial: true, history: sampleHistory });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        const demoBtn = page.locator('[data-s2="challenge"] [data-s2-challenge="demo"]');
        assert.equal(await demoBtn.isVisible(), true);
        await demoBtn.click();
        await waitPhase(page, 'testing');
        const calls = await hostCalls(page);
        assert.equal(calls.length, 1);
        assert.equal(calls[0].r, 1000);
        assert.equal(calls[0].f, 3180);
        assert.ok((await textOf(page, '[data-s2-challenge="locked-prediction"]')).includes('OUT across C1 shrinks'));
        const s = await hostState(page);
        await page.evaluate(x => window.__host.resolve(x), refPreview(s.r, s.f));
        await waitPhase(page, 'revealed');
        assert.ok((await textOf(page, '[data-s2-challenge="verdict"]')).includes('Prediction matched'));
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="demo-tag"], [data-s2="challenge"] .s2-challenge-demo-tag').textContent(), 'Classroom demo');
        assert.ok((await textOf(page, '[data-s2-challenge="reveal"]')).includes('not saved to the lab log'));
        const historyAfter = await page.evaluate(() => window.__host.getState().history);
        assert.deepEqual(historyAfter, sampleHistory);
        const summary = await hostSummary(page);
        assert.equal(summary.historyLen, 1);
        const apiRequests = rig.requests.filter(r => r.url.startsWith(BASE_URL + '/api/'));
        assert.equal(apiRequests.length, 0, 'Mock module flow makes no API requests');
        assert.ok((await hostCalls(page)).every(c => c.keys === 'f,r'));
      } finally {
        await closeHost(rig);
      }
    });

    await test('real local Chrome full flow with real ngspice previews and desktop screenshots', async () => {
      const rig = await openHost(browser, { mode: 'real', width: 1366, height: 768 });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict', 30000);
        let summary = await hostSummary(page);
        assert.equal(summary.status, 'ready');
        assert.equal(summary.hasSnapshot, true);
        let previews = await page.evaluate(() => window.__host.getPreviewRequests());
        assert.equal(previews.length, 1);
        assert.equal(previews[0].source, 'initial');
        let shot = path.join(SHOTS_DIR, 's2-challenge-real-desktop-predict.png');
        await page.screenshot({ path: shot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, shot));

        // Wave reveal from real preview at the derived target (1000 ohm, 3180 Hz for nominal C).
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        await waitPhase(page, 'revealed', 60000);
        let captured = await page.evaluate(() => window.__host.getRealCaptured());
        let waveCap = captured[captured.length - 1];
        assert.equal(waveCap.r, 1000);
        assert.equal(waveCap.f, 3180);
        assert.ok(waveCap.drive_len >= 128 && waveCap.wave_len >= 128);
        let revealText = await textOf(page, '[data-s2-challenge="reveal"]');
        assert.ok(revealText.includes(waveCap.output_vpp.toFixed(2) + ' Vpp'));
        assert.ok(Math.abs(parseDb(await textOf(page, '[data-field="gain-db"]')) - waveCap.gain_db) <= 0.01);
        const shownWaveCutoff = parseFirstHz(await textOf(page, '[data-field="cutoff-hz"]'));
        assert.ok(Math.abs(shownWaveCutoff - waveCap.cutoff_hz) <= Math.max(1, waveCap.cutoff_hz * 0.01));
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'true');
        previews = await page.evaluate(() => window.__host.getPreviewRequests());
        assert.equal(previews.length, 2);
        assert.equal(previews[1].r, 1000);
        assert.equal(previews[1].f, 3180);
        previews.forEach(p => assert.equal(p.bodyKeys, 'resistance_ohm,frequency_hz,reading_vpp'));
        evidence.realCaptures.push({ stage: 'real-wave', r: waveCap.r, f: waveCap.f, output_vpp: waveCap.output_vpp, gain_db: waveCap.gain_db, cutoff_hz: waveCap.cutoff_hz, drive_len: waveCap.drive_len, wave_len: waveCap.wave_len });
        shot = path.join(SHOTS_DIR, 's2-challenge-real-desktop-wave-reveal.png');
        await page.screenshot({ path: shot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, shot));

        // Retry the same round at the identical ready settings: no extra real preview request.
        const reqBeforeRetry = previews.length;
        const callsBeforeRetry = (await hostCalls(page)).length;
        await clickAction(page, 'retry-core');
        await waitPhase(page, 'predict');
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'revealed');
        previews = await page.evaluate(() => window.__host.getPreviewRequests());
        assert.equal(previews.length, reqBeforeRetry, 'Identical settings must not request another preview');
        assert.equal((await hostCalls(page)).length, callsBeforeRetry + 1);
        assert.ok((await textOf(page, '[data-s2-challenge="verdict"]')).includes('Prediction matched'));

        // Cutoff round at an off-grid R solved from the target frequency.
        await clickAction(page, 'next-core');
        await waitPhase(page, 'predict');
        assert.equal(await page.locator('[data-s2="challenge"]').getAttribute('data-round'), 'cutoff');
        shot = path.join(SHOTS_DIR, 's2-challenge-real-desktop-cutoff-predict.png');
        await page.screenshot({ path: shot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, shot));
        const targetF = parseTargetHz(await textOf(page, '[data-s2-challenge="prompt"]'));
        const requiredR = 1 / (2 * Math.PI * targetF * 1e-7);
        const chosenR = Math.round(requiredR * 100) / 100;
        await page.locator('[data-s2="challenge"] [data-s2-challenge="cutoff-input"]').fill(String(chosenR));
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        await waitPhase(page, 'revealed', 60000);
        captured = await page.evaluate(() => window.__host.getRealCaptured());
        const cutoffCap = captured[captured.length - 1];
        assert.equal(cutoffCap.r, chosenR);
        assert.equal(cutoffCap.f, targetF);
        assert.ok(Math.abs(cutoffCap.gain_db - (-3.0103)) < 0.2, 'Real ngspice gain near -3 dB at solved R: ' + cutoffCap.gain_db);
        previews = await page.evaluate(() => window.__host.getPreviewRequests());
        assert.equal(previews.length, reqBeforeRetry + 1);
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'true');
        assert.ok(Math.abs(parseDb(await textOf(page, '[data-field="gain-db"]')) - cutoffCap.gain_db) <= 0.01);
        evidence.realCaptures.push({ stage: 'real-cutoff', r: cutoffCap.r, f: cutoffCap.f, output_vpp: cutoffCap.output_vpp, gain_db: cutoffCap.gain_db, cutoff_hz: cutoffCap.cutoff_hz, drive_len: cutoffCap.drive_len, wave_len: cutoffCap.wave_len });
        shot = path.join(SHOTS_DIR, 's2-challenge-real-desktop-cutoff-reveal.png');
        await page.screenshot({ path: shot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, shot));

        // Probe round (cycle 0 is derived to be ambiguous).
        await clickAction(page, 'next-core');
        await waitPhase(page, 'predict');
        assert.equal(await page.locator('[data-s2="challenge"]').getAttribute('data-round'), 'probe');
        const reading = parseReadingVpp(await textOf(page, '[data-s2-challenge="prompt"]'));
        await clickOption(page, 'both');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        await waitPhase(page, 'revealed', 60000);
        captured = await page.evaluate(() => window.__host.getRealCaptured());
        const probeCap = captured[captured.length - 1];
        assert.equal(probeCap.r, 1000);
        assert.equal(probeCap.f, 318);
        const expectedProbe = refClassifyModule(reading, probeCap.input_band, probeCap.output_band);
        const probeLabels = { in: 'IN probe only', out: 'OUT probe only', both: 'Both IN and OUT (ambiguous)', neither: 'Neither (mismatch)' };
        assert.equal(await textOf(page, '[data-field="classification"]'), probeLabels[expectedProbe]);
        assert.equal(expectedProbe, 'both');
        assert.ok((await textOf(page, '[data-s2-challenge="explanation"]')).includes('cannot identify the probe'));
        previews = await page.evaluate(() => window.__host.getPreviewRequests());
        assert.equal(previews.length, reqBeforeRetry + 2);
        evidence.realCaptures.push({ stage: 'real-probe', r: probeCap.r, f: probeCap.f, output_vpp: probeCap.output_vpp, gain_db: probeCap.gain_db, cutoff_hz: probeCap.cutoff_hz, input_band: probeCap.input_band, output_band: probeCap.output_band, drive_len: probeCap.drive_len, wave_len: probeCap.wave_len });
        shot = path.join(SHOTS_DIR, 's2-challenge-real-desktop-probe-reveal.png');
        await page.screenshot({ path: shot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, shot));

        // Optional mystery based on the real ambiguous capture.
        await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-open"]').click();
        await waitPhase(page, 'mystery-predict');
        await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-frequency"][data-value="1000"]').click();
        await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-explanation"][data-value="sep"]').click();
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        await waitPhase(page, 'mystery-revealed', 60000);
        captured = await page.evaluate(() => window.__host.getRealCaptured());
        const mysteryCap = captured[captured.length - 1];
        assert.equal(mysteryCap.r, probeCap.r);
        assert.equal(mysteryCap.f, 1000);
        assert.ok(!refOverlap(mysteryCap.input_band, mysteryCap.output_band));
        assert.equal(await page.locator('[data-s2="challenge"] [data-s2-challenge="verdict"]').getAttribute('data-matched'), 'true');
        const mysteryText = await textOf(page, '[data-s2-challenge="mystery-reveal"]');
        assert.ok(mysteryText.includes('disjoint'));
        assert.ok(mysteryText.includes('not a unique choice'));
        assert.ok(mysteryText.includes('Local attempts this session: 1'));
        previews = await page.evaluate(() => window.__host.getPreviewRequests());
        assert.equal(previews.length, reqBeforeRetry + 3);
        evidence.realCaptures.push({ stage: 'real-mystery', r: mysteryCap.r, f: mysteryCap.f, output_vpp: mysteryCap.output_vpp, gain_db: mysteryCap.gain_db, cutoff_hz: mysteryCap.cutoff_hz, input_band: mysteryCap.input_band, output_band: mysteryCap.output_band, drive_len: mysteryCap.drive_len, wave_len: mysteryCap.wave_len });
        shot = path.join(SHOTS_DIR, 's2-challenge-real-desktop-mystery-reveal.png');
        await page.screenshot({ path: shot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, shot));

        // Only the real preview endpoint was used by the host; no save/check/history mutation.
        const apiRequests = rig.requests.filter(r => r.url.startsWith(BASE_URL + '/api/'));
        assert.equal(apiRequests.length, previews.length);
        for (const req of apiRequests) {
          assert.equal(req.method, 'POST');
          assert.ok(req.url.includes('/api/labs/' + GLOBAL_STATE.labId + '/rc-preview/'), 'Unexpected API request: ' + req.url);
        }
        assert.ok(apiRequests.every(req => !/measure|check|save/i.test(req.url)));
        assert.deepEqual(rig.blocked, []);
        assert.deepEqual(rig.pageErrors, []);
        assert.equal((await hostSummary(page)).historyLen, 0);

        // Desktop layout metrics on the real mystery reveal and resized mobile view of the same real state.
        const desktopMetrics = await layoutMetrics(page);
        assert.equal(desktopMetrics.overflow, false);
        assert.deepEqual(desktopMetrics.smallTargets, []);
        evidence.viewports['1366x768-real-mystery'] = desktopMetrics;
        await page.setViewportSize({ width: 390, height: 844 });
        await sleep(80);
        const resizedMetrics = await layoutMetrics(page);
        assert.equal(resizedMetrics.overflow, false);
        assert.deepEqual(resizedMetrics.smallTargets, []);
        evidence.viewports['real-mystery-390x844-resized'] = resizedMetrics;
        shot = path.join(SHOTS_DIR, 's2-challenge-real-mobile-mystery-reveal.png');
        await page.screenshot({ path: shot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, shot));
      } finally {
        await closeHost(rig);
      }
    });

    await test('real local Chrome mobile flow with real ngspice previews and screenshots', async () => {
      const rig = await openHost(browser, { mode: 'real', width: 390, height: 844 });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict', 30000);
        const predictMetrics = await layoutMetrics(page);
        assert.equal(predictMetrics.overflow, false);
        assert.deepEqual(predictMetrics.smallTargets, []);
        let shot = path.join(SHOTS_DIR, 's2-challenge-real-mobile-predict.png');
        await page.screenshot({ path: shot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, shot));
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        await waitPhase(page, 'revealed', 60000);
        const captured = await page.evaluate(() => window.__host.getRealCaptured());
        const waveCap = captured[captured.length - 1];
        assert.equal(waveCap.r, 1000);
        assert.equal(waveCap.f, 3180);
        const revealText = await textOf(page, '[data-s2-challenge="reveal"]');
        assert.ok(revealText.includes(waveCap.output_vpp.toFixed(2) + ' Vpp'));
        const revealMetrics = await layoutMetrics(page);
        assert.equal(revealMetrics.overflow, false);
        assert.deepEqual(revealMetrics.smallTargets, []);
        evidence.viewports['390x844-real'] = { predict: predictMetrics, reveal: revealMetrics };
        shot = path.join(SHOTS_DIR, 's2-challenge-real-mobile-wave-reveal.png');
        await page.screenshot({ path: shot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, shot));
        evidence.realCaptures.push({ stage: 'real-mobile-wave', r: waveCap.r, f: waveCap.f, output_vpp: waveCap.output_vpp, gain_db: waveCap.gain_db, cutoff_hz: waveCap.cutoff_hz, drive_len: waveCap.drive_len, wave_len: waveCap.wave_len });
        await clickAction(page, 'next-core');
        await waitPhase(page, 'predict');
        assert.equal(await page.locator('[data-s2="challenge"]').getAttribute('data-round'), 'cutoff');
        const cutoffPredictMetrics = await layoutMetrics(page);
        assert.equal(cutoffPredictMetrics.overflow, false);
        assert.deepEqual(cutoffPredictMetrics.smallTargets, []);
        evidence.viewports['390x844-real-cutoff-predict'] = cutoffPredictMetrics;
        shot = path.join(SHOTS_DIR, 's2-challenge-real-mobile-cutoff-predict.png');
        await page.screenshot({ path: shot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, shot));
        const previews = await page.evaluate(() => window.__host.getPreviewRequests());
        assert.equal(previews.length, 2);
        assert.ok(previews.every(p => p.bodyKeys === 'resistance_ohm,frequency_hz,reading_vpp'));
        assert.deepEqual(rig.blocked, []);
        assert.deepEqual(rig.pageErrors, []);
      } finally {
        await closeHost(rig);
      }
    });

    await test('responsive layout 360, 390, 768, 1366, 1920 plus zoom and long text', async () => {
      const sizes = [[360, 800], [390, 844], [768, 1024], [1366, 768], [1920, 1080]];
      for (const [width, height] of sizes) {
        const rig = await openHost(browser, { useRealInitial: true, width, height });
        try {
          const { page } = rig;
          await waitPhase(page, 'predict');
          const predictMetrics = await layoutMetrics(page);
          assert.equal(predictMetrics.overflow, false, 'No horizontal overflow at ' + width + ' predict');
          assert.deepEqual(predictMetrics.smallTargets, [], 'All controls >= 44px at ' + width);
          if (width === 360 || width === 390 || width === 768 || width === 1920) {
            const shotPredict = path.join(SHOTS_DIR, 's2-challenge-' + width + '-predict.png');
            await page.screenshot({ path: shotPredict, fullPage: true });
            evidence.screenshots.push(path.relative(ROOT, shotPredict));
          }
          await clickOption(page, 'out');
          await clickAction(page, 'run-core');
          await waitPhase(page, 'testing');
          const calls = await hostCalls(page);
          assert.equal(calls[calls.length - 1].r, GLOBAL_STATE.realWave.resistance_ohm);
          assert.equal(calls[calls.length - 1].f, GLOBAL_STATE.realWave.frequency_hz);
          await page.evaluate(snap => window.__host.resolve(snap), GLOBAL_STATE.realWave);
          await waitPhase(page, 'revealed');
          const revealMetrics = await layoutMetrics(page);
          assert.equal(revealMetrics.overflow, false, 'No horizontal overflow at ' + width + ' reveal');
          assert.deepEqual(revealMetrics.smallTargets, [], 'All reveal controls >= 44px at ' + width);
          const revealText = await textOf(page, '[data-s2-challenge="reveal"]');
          assert.ok(revealText.includes(GLOBAL_STATE.realWave.output_vpp.toFixed(2) + ' Vpp'));
          if (width === 360 || width === 390 || width === 768 || width === 1920) {
            const shotReveal = path.join(SHOTS_DIR, 's2-challenge-' + width + '-reveal.png');
            await page.screenshot({ path: shotReveal, fullPage: true });
            evidence.screenshots.push(path.relative(ROOT, shotReveal));
          }
          evidence.viewports[width + 'x' + height] = { predict: predictMetrics, reveal: revealMetrics };
        } finally {
          await closeHost(rig);
        }
      }
      // Browser zoom equivalents: 1366 at 200% -> 683 CSS px, 1280 at 400% -> 320 CSS px.
      for (const [width, height, label] of [[683, 384, 'zoom-1366-at-200pct'], [320, 568, 'zoom-1280-at-400pct']]) {
        const rig = await openHost(browser, { useRealInitial: true, width, height });
        try {
          const { page } = rig;
          await waitPhase(page, 'predict');
          let m = await layoutMetrics(page);
          assert.equal(m.overflow, false, 'No horizontal overflow at ' + label + ' predict');
          await clickOption(page, 'out');
          await clickAction(page, 'run-core');
          await waitPhase(page, 'testing');
          await page.evaluate(snap => window.__host.resolve(snap), GLOBAL_STATE.realWave);
          await waitPhase(page, 'revealed');
          const revealMetrics = await layoutMetrics(page);
          assert.equal(revealMetrics.overflow, false, 'No horizontal overflow at ' + label + ' reveal');
          evidence.viewports[label] = { predict: m, reveal: revealMetrics };
        } finally {
          await closeHost(rig);
        }
      }
      // Long unbroken text and 200% text size at 360 px.
      const longRig = await openHost(browser, { useRealInitial: true, width: 360, height: 800 });
      try {
        const { page } = longRig;
        await waitPhase(page, 'predict');
        await page.evaluate(() => {
          const longWord = 'UnbrokenMeasurementWord'.repeat(6);
          document.querySelector('[data-s2="challenge"] [data-s2-challenge="prompt"]').textContent = longWord + ' ' + longWord;
          document.querySelector('[data-s2="challenge"] [data-s2-challenge="question"]').textContent = longWord;
          const style = document.createElement('style');
          style.id = 's2-test-text-scale';
          style.textContent = '[data-s2="challenge"] .s2-challenge-question,[data-s2="challenge"] .s2-challenge-prompt,[data-s2="challenge"] .s2-challenge-option-text,[data-s2="challenge"] .s2-challenge-step,[data-s2="challenge"] .s2-challenge-btn { font-size: 30px !important; line-height: 1.25 !important; }';
          document.head.appendChild(style);
        });
        let m = await layoutMetrics(page);
        assert.equal(m.overflow, false, 'Long text / 200% text at 360 predict has no horizontal overflow');
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        await page.evaluate(snap => window.__host.resolve(snap), GLOBAL_STATE.realWave);
        await waitPhase(page, 'revealed');
        await page.evaluate(() => {
          const longWord = 'UnbrokenExplanationWord'.repeat(5);
          document.querySelector('[data-s2="challenge"] [data-s2-challenge="explanation"]').textContent = longWord + ' ' + longWord;
          document.querySelector('[data-s2="challenge"] [data-s2-challenge="prediction-value"]').textContent = longWord;
          const style = document.getElementById('s2-test-text-scale');
          style.textContent += '[data-s2="challenge"] .s2-challenge-explanation,[data-s2="challenge"] .s2-challenge-prediction-value,[data-s2="challenge"] .s2-challenge-reveal-title { font-size: 30px !important; line-height: 1.25 !important; }';
        });
        const revealMetrics = await layoutMetrics(page);
        assert.equal(revealMetrics.overflow, false, 'Long text / 200% text at 360 reveal has no horizontal overflow');
        evidence.viewports['longtext-text200-360x800'] = { predict: m, reveal: revealMetrics };
        const shot = path.join(SHOTS_DIR, 's2-challenge-360-longtext-200.png');
        await page.screenshot({ path: shot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, shot));
      } finally {
        await closeHost(longRig);
      }
    });

    await test('motion and reduced-motion reveal alternatives', async () => {
      const rig = await openHost(browser, { useRealInitial: true, width: 1366, height: 768, reducedMotion: 'no-preference' });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        await page.evaluate(snap => window.__host.resolve(snap), GLOBAL_STATE.realWave);
        await waitPhase(page, 'revealed');
        const motion = await page.evaluate(() => {
          const el = document.querySelector('[data-s2="challenge"] .s2-challenge-reveal');
          const cs = getComputedStyle(el);
          const anims = el.getAnimations();
          if (anims[0]) {
            anims[0].pause();
            anims[0].currentTime = 90;
          }
          const midStyle = getComputedStyle(el);
          return { count: anims.length, name: cs.animationName, duration: cs.animationDuration, opacityMid: midStyle.opacity, transformMid: midStyle.transform };
        });
        assert.ok(motion.count >= 1, 'Reveal has a CSS animation in normal motion');
        assert.ok(motion.name.includes('s2-challenge-reveal-in'));
        assert.equal(motion.duration, '0.22s');
        const midShot = path.join(SHOTS_DIR, 's2-challenge-motion-mid.png');
        await page.screenshot({ path: midShot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, midShot));
        await page.evaluate(() => {
          const el = document.querySelector('[data-s2="challenge"] .s2-challenge-reveal');
          el.getAnimations().forEach(a => a.finish());
        });
        const finalState = await page.evaluate(() => {
          const el = document.querySelector('[data-s2="challenge"] .s2-challenge-reveal');
          const cs = getComputedStyle(el);
          return { opacity: cs.opacity, transform: cs.transform };
        });
        assert.equal(finalState.opacity, '1');
        evidence.motion = { normal: motion, final: finalState };
      } finally {
        await closeHost(rig);
      }
      const reduced = await openHost(browser, { useRealInitial: true, width: 1366, height: 768, reducedMotion: 'reduce' });
      try {
        const { page } = reduced;
        await waitPhase(page, 'predict');
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        await page.evaluate(snap => window.__host.resolve(snap), GLOBAL_STATE.realWave);
        await waitPhase(page, 'revealed');
        const info = await page.evaluate(() => {
          const el = document.querySelector('[data-s2="challenge"] .s2-challenge-reveal');
          const cs = getComputedStyle(el);
          return {
            count: el.getAnimations({ subtree: true }).length,
            animationName: cs.animationName,
            opacity: cs.opacity,
            transform: cs.transform,
            text: el.innerText.length,
            matches: window.matchMedia('(prefers-reduced-motion: reduce)').matches
          };
        });
        assert.equal(info.matches, true);
        assert.equal(info.count, 0);
        assert.equal(info.animationName, 'none');
        assert.equal(info.opacity, '1');
        assert.equal(info.transform, 'none');
        assert.ok(info.text > 80);
        evidence.motion.reduced = info;
        const shot = path.join(SHOTS_DIR, 's2-challenge-reduced-motion.png');
        await page.screenshot({ path: shot, fullPage: true });
        evidence.screenshots.push(path.relative(ROOT, shot));
      } finally {
        await closeHost(reduced);
      }
    });

    await test('contrast checks for tokens, controls and dark result surface', async () => {
      const tokenPairs = [
        ['ink on paper', '#1b1c1f', '#f6f6f4'],
        ['muted on paper', '#5c5f65', '#f6f6f4'],
        ['white on dark button', '#ffffff', '#202124'],
        ['orange output on scope', '#ff7847', '#191b1e'],
        ['input trace on scope', '#d8dce2', '#191b1e'],
        ['pale trace on scope', '#f0f1f2', '#191b1e'],
        ['metric label on scope', '#c7cbd1', '#191b1e'],
        ['ok text on paper', '#1d664b', '#f6f6f4'],
        ['warn text on paper', '#7a4510', '#f6f6f4'],
        ['error text on paper', '#8f2f1c', '#f6f6f4'],
        ['ink on pale', '#1b1c1f', '#e8e9e6'],
        ['muted on pale', '#5c5f65', '#e8e9e6']
      ];
      const tokenRatios = {};
      for (const [name, fg, bg] of tokenPairs) {
        const ratio = contrastRatio(fg, bg);
        tokenRatios[name] = Math.round(ratio * 100) / 100;
        assert.ok(ratio >= 4.5, name + ' contrast ' + ratio.toFixed(2));
      }
      const rig = await openHost(browser, { useRealInitial: true, width: 1366, height: 768 });
      try {
        const { page } = rig;
        await waitPhase(page, 'predict');
        await clickOption(page, 'out');
        const domRatios = await page.evaluate(() => {
          function rgb(str) {
            const m = str.match(/rgba?\(([^)]+)\)/);
            if (!m) return null;
            const parts = m[1].split(',').map(v => parseFloat(v));
            return [parts[0], parts[1], parts[2]];
          }
          function lum(c) {
            const v = c.map(x => x / 255).map(x => x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4));
            return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2];
          }
          function ratio(fg, bg) {
            const a = lum(rgb(fg));
            const b = lum(rgb(bg));
            const hi = Math.max(a, b), lo = Math.min(a, b);
            return (hi + 0.05) / (lo + 0.05);
          }
          const root = document.querySelector('[data-s2="challenge"]');
          const rootBg = getComputedStyle(root).backgroundColor;
          const out = {};
          const prompt = root.querySelector('[data-s2-challenge="prompt"]');
          const hint = root.querySelector('[data-s2-challenge="hint"]');
          const selected = root.querySelector('.s2-challenge-option--selected');
          const run = root.querySelector('[data-s2-challenge="run"]');
          out['prompt'] = ratio(getComputedStyle(prompt).color, rootBg);
          out['hint'] = ratio(getComputedStyle(hint).color, rootBg);
          out['selected option'] = ratio(getComputedStyle(selected).color, getComputedStyle(selected).backgroundColor);
          out['primary run button'] = ratio(getComputedStyle(run).color, getComputedStyle(run).backgroundColor);
          return out;
        });
        for (const key of Object.keys(domRatios)) assert.ok(domRatios[key] >= 4.5, key + ' ' + domRatios[key]);
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        await page.evaluate(snap => window.__host.resolve(snap), GLOBAL_STATE.realWave);
        await waitPhase(page, 'revealed');
        const revealRatios = await page.evaluate(() => {
          function rgb(str) {
            const m = str.match(/rgba?\(([^)]+)\)/);
            if (!m) return null;
            const parts = m[1].split(',').map(v => parseFloat(v));
            return [parts[0], parts[1], parts[2]];
          }
          function lum(c) {
            const v = c.map(x => x / 255).map(x => x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4));
            return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2];
          }
          function ratio(fg, bg) {
            const a = lum(rgb(fg));
            const b = lum(rgb(bg));
            const hi = Math.max(a, b), lo = Math.min(a, b);
            return (hi + 0.05) / (lo + 0.05);
          }
          const root = document.querySelector('[data-s2="challenge"]');
          const rootBg = getComputedStyle(root).backgroundColor;
          const card = root.querySelector('.s2-challenge-outcome-card');
          const cardBg = getComputedStyle(card).backgroundColor;
          const out = {};
          out['verdict title'] = ratio(getComputedStyle(root.querySelector('[data-s2-challenge="reveal-title"]')).color, rootBg);
          out['explanation'] = ratio(getComputedStyle(root.querySelector('[data-s2-challenge="explanation"]')).color, rootBg);
          out['capture note'] = ratio(getComputedStyle(root.querySelector('.s2-challenge-capture-note')).color, rootBg);
          out['outcome primary orange'] = ratio(getComputedStyle(root.querySelector('.s2-challenge-metric:first-child .s2-challenge-metric-value')).color, cardBg);
          out['outcome second value'] = ratio(getComputedStyle(root.querySelector('.s2-challenge-metric:nth-child(2) .s2-challenge-metric-value')).color, cardBg);
          out['outcome label'] = ratio(getComputedStyle(root.querySelector('.s2-challenge-outcome-label')).color, cardBg);
          out['prediction value'] = ratio(getComputedStyle(root.querySelector('[data-s2-challenge="prediction-value"]')).color, getComputedStyle(root.querySelector('.s2-challenge-compare')).backgroundColor);
          return out;
        });
        for (const key of Object.keys(revealRatios)) assert.ok(revealRatios[key] >= 4.5, key + ' ' + revealRatios[key]);
        evidence.metrics.contrast = { tokens: tokenRatios, domPredict: domRatios, domReveal: revealRatios };
      } finally {
        await closeHost(rig);
      }
      const cutoffRig = await openHost(browser, { useRealInitial: true, width: 1366, height: 768 });
      try {
        const { page } = cutoffRig;
        await waitPhase(page, 'predict');
        await reachCoreKind(page, 'cutoff');
        const svgRatios = await page.evaluate(() => {
          function rgb(str) {
            const m = str.match(/rgba?\(([^)]+)\)/);
            if (!m) return null;
            const parts = m[1].split(',').map(v => parseFloat(v));
            return [parts[0], parts[1], parts[2]];
          }
          function lum(c) {
            const v = c.map(x => x / 255).map(x => x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4));
            return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2];
          }
          function ratio(fg, bg) {
            const a = lum(rgb(fg));
            const b = lum(rgb(bg));
            const hi = Math.max(a, b), lo = Math.min(a, b);
            return (hi + 0.05) / (lo + 0.05);
          }
          const bg = getComputedStyle(document.querySelector('[data-s2="challenge"] .s2-challenge-svg-bg')).fill;
          const selectors = {
            label: '.s2-challenge-svg-label',
            sub: '.s2-challenge-svg-sub',
            caption: '.s2-challenge-svg-caption',
            ticklabel: '.s2-challenge-svg-ticklabel',
            markerlabel: '.s2-challenge-svg-markerlabel'
          };
          const out = {};
          for (const key of Object.keys(selectors)) {
            out[key] = ratio(getComputedStyle(document.querySelector('[data-s2="challenge"] ' + selectors[key])).fill, bg);
          }
          out['rail'] = ratio(getComputedStyle(document.querySelector('[data-s2="challenge"] .s2-challenge-svg-rail')).stroke, bg);
          return out;
        });
        for (const key of Object.keys(svgRatios)) {
          const min = key === 'rail' ? 3 : 4.5;
          assert.ok(svgRatios[key] >= min, 'SVG ' + key + ' contrast ' + svgRatios[key]);
        }
        evidence.metrics.contrast.svg = svgRatios;
      } finally {
        await closeHost(cutoffRig);
      }
    });

    await test('concise copy review and responsive screenshot evidence', async () => {
      const rig = await openHost(browser, { useRealInitial: true, width: 1366, height: 768 });
      try {
        const { page } = rig;
        const copyStages = [];
        const collect = async label => {
          copyStages.push({ label, text: await page.locator('[data-s2="challenge"]').innerText() });
        };
        await waitPhase(page, 'predict');
        await collect('wave-predict');
        await clickOption(page, 'out');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        await collect('wave-testing');
        await page.evaluate(snap => window.__host.resolve(snap), GLOBAL_STATE.realWave);
        await waitPhase(page, 'revealed');
        await collect('wave-reveal');
        await clickAction(page, 'next-core');
        await waitPhase(page, 'predict');
        await collect('cutoff-r-predict');
        await page.locator('[data-s2="challenge"] [data-s2-challenge-action="cutoff-mode"][data-mode="f"]').click();
        await collect('cutoff-f-predict');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        let s = await hostState(page);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'revealed');
        await collect('cutoff-reveal');
        await clickAction(page, 'next-core');
        await waitPhase(page, 'predict');
        await collect('probe-predict');
        await clickOption(page, 'both');
        await clickAction(page, 'run-core');
        await waitPhase(page, 'testing');
        s = await hostState(page);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'revealed');
        await collect('probe-reveal');
        await clickAction(page, 'mystery-open');
        await waitPhase(page, 'mystery-predict');
        await collect('mystery-predict');
        await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-frequency"][data-value="200"]').click();
        await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-explanation"][data-value="ovl"]').click();
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        s = await hostState(page);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'mystery-revealed');
        await collect('mystery-overlap-reveal');
        await clickAction(page, 'mystery-retry');
        await waitPhase(page, 'mystery-predict');
        await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-frequency"][data-value="1000"]').click();
        await page.locator('[data-s2="challenge"] [data-s2-challenge="mystery-explanation"][data-value="sep"]').click();
        await clickAction(page, 'mystery-run');
        await waitPhase(page, 'mystery-testing');
        s = await hostState(page);
        await page.evaluate(snap => window.__host.resolve(snap), refPreview(s.r, s.f));
        await waitPhase(page, 'mystery-revealed');
        await collect('mystery-separate-reveal');
        const combined = copyStages.map(stage => stage.text).join('\n');
        assert.ok(!/\p{Extended_Pictographic}/u.test(combined), 'No emoji in copy');
        const banned = [/\b(?:leaderboard|score|points|streak|confetti|dashboard|upgrade|subscription)\b/i, /\bAI\b/, /PDF|handout/i, /the only frequency/i, /\bthe only\b/i, /uniquely identifies/i];
        const bannedHits = [];
        for (const re of banned) {
          const m = combined.match(re);
          if (m) bannedHits.push({ pattern: String(re), match: m[0] });
        }
        assert.deepEqual(bannedHits, []);
        const uniqueness = [];
        const uniqueRe = /unique(?:ly)?/gi;
        let um;
        while ((um = uniqueRe.exec(combined))) {
          const context = combined.slice(Math.max(0, um.index - 26), Math.min(combined.length, um.index + um[0].length + 24)).replace(/\s+/g, ' ').trim();
          uniqueness.push(context);
          assert.ok(/not a unique|not uniquely|does not uniquely/i.test(context), 'Uniqueness wording must be negated: ' + context);
        }
        assert.ok(uniqueness.length >= 2);
        const requiredPhrases = [
          'Predict, then test.',
          'OUT across C1 shrinks',
          'Classroom demo',
          'Run test',
          'not saved to the lab log',
          'Temporary test settings are not saved',
          'actual preview',
          'Both IN and OUT (ambiguous)',
          'not a unique choice',
          'does not uniquely identify',
          'The reading alone cannot identify the probe'
        ];
        const combinedLower = combined.toLowerCase();
        const missing = requiredPhrases.filter(phrase => !combinedLower.includes(phrase.toLowerCase()));
        assert.deepEqual(missing, []);
        // Overlap copy must not falsely claim separation.
        const overlapText = copyStages.find(stage => stage.label === 'mystery-overlap-reveal').text;
        assert.ok(overlapText.includes('still overlap'));
        assert.ok(!overlapText.includes('separates the probes'));
        assert.ok(!overlapText.includes('once identified'));
        evidence.copyReview = {
          stagesReviewed: copyStages.map(stage => stage.label),
          totalCharacters: combined.length,
          bannedHits,
          uniquenessMentions: uniqueness,
          requiredPhrases,
          longestVisibleString: Math.max(...copyStages.map(stage => stage.text.length)),
          notes: 'Plain English, one guided experiment at a time, no points or leaderboard, ambiguity and non-uniqueness stated explicitly.'
        };
        evidence.metrics.screenshotsCount = evidence.screenshots.length;
      } finally {
        await closeHost(rig);
      }
    });
  } finally {
    await browser.close();
  }

  evidence.finished = new Date().toISOString();
  evidence.passed = passed;
  evidence.failed = failed;
  evidence.failures = failures.map(f => ({ name: f.name, error: String((f.error && f.error.message) || f.error) }));
  fs.writeFileSync(EVIDENCE_PATH, JSON.stringify(evidence, null, 2));
  console.log(`\n${passed} passed, ${failed} failed`);
  if (failed) process.exitCode = 1;
})();

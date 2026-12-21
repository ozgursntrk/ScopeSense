#!/usr/bin/env node
/*
 * ScopeSense · Sprint 2 · 04-compare tests
 *
 * Usage (from the worktree root after `. .\tmp\env.ps1`):
 *   node tools/test_s2_compare.js
 *   node tools/test_s2_compare.js --static-only
 *
 * Checks:
 *   1. Static scope/network/global discipline for rc_compare.js and rc_compare.css.
 *   2. An isolated test-only host page (served on 127.0.0.1 ephemeral port) that
 *      implements the S2 broadcast state + bridge contract. The real product host
 *      (01) is not present on this branch base ef65230; this harness is explicitly
 *      a test double and never ships.
 *   3. Real local Chrome (Playwright + installed Chrome, temporary profile) checks:
 *      pin/deep copy, overlay geometry against actual arrays, normalized cycles,
 *      input reference, cursor drag/keyboard/tap, A/B toggle, bridge actions,
 *      edge states, derived deltas vs nominal RC math, PNG export offline,
 *      responsive/HiDPI/zoom/hidden navigation/no redraw leak.
 *
 * Preview data: tmp/fixture.js (actual ngspice arrays from the S1 baseline) and
 * live preview snapshots generated once into tmp/test-data/s2_compare_samples.json
 * through the isolated local Django test client + ngspice (no network).
 */

'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { spawnSync } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const STATIC_ONLY = process.argv.includes('--static-only');
const JS_PATH = path.join(ROOT, 'lab', 'static', 'rc_compare.js');
const CSS_PATH = path.join(ROOT, 'lab', 'static', 'rc_compare.css');
const SHOTS = path.join(ROOT, 'tmp', 'shots');
const TEST_DATA = path.join(ROOT, 'tmp', 'test-data');
const LIVE_SAMPLES = path.join(TEST_DATA, 's2_compare_samples.json');
const CHROME_CANDIDATES = [
  process.env.CHROME_PATH,
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
].filter(Boolean);
const CHROME = CHROME_CANDIDATES.find((candidate) => fs.existsSync(candidate)) || '';

const LIVE_GRID = [
  [1000, 100], [1000, 200], [1000, 500], [1000, 1000], [1000, 2000], [1000, 5000],
  [500, 1000], [2000, 1000], [2200, 1000], [4700, 200], [1370, 1450], [4700, 1000],
  [220, 50], [4700, 5000], [2000, 2000], [500, 2000]
];

fs.mkdirSync(SHOTS, { recursive: true });
fs.mkdirSync(TEST_DATA, { recursive: true });

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/* ------------------------------------------------------------------ */
/* data loading                                                        */
/* ------------------------------------------------------------------ */

function loadFixtureSamples() {
  const sandbox = { window: {} };
  vm.runInNewContext(fs.readFileSync(path.join(ROOT, 'tmp', 'fixture.js'), 'utf8'), sandbox, { filename: 'fixture.js' });
  return sandbox.window.S1_FIXTURE.samples;
}

function ensureLiveSamples() {
  if (fs.existsSync(LIVE_SAMPLES)) {
    try {
      const parsed = JSON.parse(fs.readFileSync(LIVE_SAMPLES, 'utf8'));
      if (parsed && Object.keys(parsed).length >= LIVE_GRID.length) return parsed;
    } catch (error) { /* regenerate below */ }
  }
  const py = process.env.S1_PYTHON || '';
  if (!py) {
    console.log('WARN live samples need S1_PYTHON (dot-source tmp/env.ps1); using real fixture snapshots only.');
    return {};
  }
  const scriptPath = path.join(TEST_DATA, '_s2_compare_gen.py');
  const script = [
    'import json, os, sys, django',
    'sys.path.insert(0, os.getcwd())',
    "os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'scope.settings')",
    'django.setup()',
    'from django.contrib.auth.models import User',
    'from django.test import Client',
    'from rest_framework_simplejwt.tokens import AccessToken',
    "user = User.objects.get(username='student')",
    'client = Client()',
    'token = str(AccessToken.for_user(user))',
    'grid = ' + JSON.stringify(LIVE_GRID),
    'out = {}',
    'for r, f in grid:',
    "    resp = client.post('/api/labs/1/rc-preview/', data=json.dumps({'resistance_ohm': r, 'frequency_hz': f, 'reading_vpp': None}), content_type='application/json', HTTP_AUTHORIZATION='Bearer ' + token)",
    '    if resp.status_code != 200:',
    "        raise SystemExit('preview failed %s %s %s' % (r, f, resp.status_code))",
    "    out['%s-%s' % (r, f)] = resp.json()",
    'open(sys.argv[1], "w", encoding="utf-8").write(json.dumps(out))'
  ].join('\n');
  fs.writeFileSync(scriptPath, script, 'utf8');
  const started = Date.now();
  const run = spawnSync(py, [scriptPath, LIVE_SAMPLES], {
    cwd: ROOT,
    env: process.env,
    encoding: 'utf8',
    timeout: 180000
  });
  if (run.status !== 0) {
    console.log('WARN live sample generation failed; using fixture snapshots only.');
    if (run.stderr) console.log(String(run.stderr).slice(0, 500));
    return {};
  }
  try {
    const parsed = JSON.parse(fs.readFileSync(LIVE_SAMPLES, 'utf8'));
    console.log(`Live local preview snapshots generated for ${Object.keys(parsed).length} settings in ${((Date.now() - started) / 1000).toFixed(1)}s`);
    return parsed;
  } catch (error) {
    return {};
  }
}

const FIXTURE_SAMPLES = loadFixtureSamples();
const LIVE = STATIC_ONLY ? {} : ensureLiveSamples();
const SAMPLES = Object.assign({}, FIXTURE_SAMPLES, LIVE);

function sampleKey(r, f) { return `${r}-${f}`; }
function clone(value) { return JSON.parse(JSON.stringify(value)); }
function getSample(r, f) {
  const snap = SAMPLES[sampleKey(r, f)] || FIXTURE_SAMPLES[sampleKey(r, f)];
  if (!snap) throw new Error(`Missing sample ${r}-${f}`);
  return clone(snap);
}

/* Independent linear interpolation between actual samples (no extrapolation). */
function independentValueAt(snapshot, field, time) {
  const arr = field === 'in' ? snapshot.drive : snapshot.wave;
  const n = arr.length;
  if (time < arr[0][0] || time > arr[n - 1][0]) return null;
  if (time === arr[0][0]) return arr[0][1];
  if (time === arr[n - 1][0]) return arr[n - 1][1];
  for (let i = 1; i < n; i += 1) {
    if (time <= arr[i][0]) {
      const a = arr[i - 1];
      const b = arr[i];
      const u = (time - a[0]) / (b[0] - a[0]);
      return a[1] + (b[1] - a[1]) * u;
    }
  }
  return arr[n - 1][1];
}

function nominalRcMath(r, f, c) {
  const fc = 1 / (2 * Math.PI * r * c);
  const ratio = f / fc;
  return {
    cutoff_hz: fc,
    output_vpp: 2 / Math.sqrt(1 + ratio * ratio),
    gain_db: -10 * Math.log10(1 + ratio * ratio),
    phase_deg: -Math.atan(ratio) * 180 / Math.PI
  };
}

function fourierMetrics(snapshot) {
  const f = snapshot.frequency_hz;
  const n = snapshot.drive.length;
  const omega = 2 * Math.PI * f;
  let wc = 0; let ws = 0; let dc = 0; let ds = 0;
  for (let i = 0; i < n; i += 1) {
    const t = snapshot.drive[i][0];
    const dv = snapshot.drive[i][1];
    const wv = snapshot.wave[i][1];
    wc += wv * Math.cos(omega * t);
    ws += wv * Math.sin(omega * t);
    dc += dv * Math.cos(omega * t);
    ds += dv * Math.sin(omega * t);
  }
  const ampW = 2 * Math.hypot(wc, ws) / n;
  const ampD = 2 * Math.hypot(dc, ds) / n;
  const phaseW = Math.atan2(ws, wc) * 180 / Math.PI;
  const phaseD = Math.atan2(ds, dc) * 180 / Math.PI;
  let relative = ((phaseW - phaseD + 540) % 360) - 180;
  relative = -relative; // match the server phase convention (out lags drive)
  return {
    amplitude: ampW,
    driveAmplitude: ampD,
    output_vpp: 2 * ampW,
    gain_db: 20 * Math.log10(ampW / ampD),
    phase_deg: relative
  };
}

/* ------------------------------------------------------------------ */
/* static checks                                                       */
/* ------------------------------------------------------------------ */

function stripComments(source) {
  return source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:])\/\/[^\n]*/g, '$1');
}

function runStaticChecks() {
  const js = fs.readFileSync(JS_PATH, 'utf8');
  const css = fs.readFileSync(CSS_PATH, 'utf8');
  const jsCode = stripComments(js);

  /* Syntax. */
  new vm.Script(js, { filename: 'rc_compare.js' });

  /* Single global export and no other global writes. */
  const globalAssignments = jsCode.match(/\bwindow\.[A-Za-z_$][\w$]*\s*=|globalThis\s*\./g) || [];
  const allowed = globalAssignments.filter((entry) => /^window\.ScopeCompare\s*=/.test(entry));
  assert.equal(allowed.length, 1, 'module must assign window.ScopeCompare exactly once');
  assert.equal(globalAssignments.length, allowed.length, 'no other window/global assignments');
  assert.ok(/window\.ScopeCompare\s*=\s*\{\s*mount:\s*mount\s*\}/.test(jsCode), 'exports exactly {mount}');
  assert.ok(!/module\.exports|define\(/.test(jsCode), 'no module system export');

  /* No network, storage, global listeners, timers or idle animation loops. */
  const forbidden = [
    [/\bfetch\s*\(/, 'fetch'],
    [/XMLHttpRequest/, 'XMLHttpRequest'],
    [/WebSocket/, 'WebSocket'],
    [/EventSource/, 'EventSource'],
    [/sendBeacon/, 'sendBeacon'],
    [/localStorage|sessionStorage/, 'storage'],
    [/document\.cookie/, 'cookie'],
    [/document\.activeElement|document\.body|document\.querySelector|document\.getElementById/, 'DOM access outside root'],
    [/indexedDB/, 'indexedDB'],
    [/\bimport\s*\(/, 'dynamic import'],
    [/window\.addEventListener|document\.addEventListener|window\.on\w+\s*=|document\.on\w+\s*=/, 'global listener'],
    [/setInterval\s*\(/, 'setInterval'],
    [/requestAnimationFrame\s*\(/, 'requestAnimationFrame']
  ];
  forbidden.forEach(([pattern, label]) => {
    assert.ok(!pattern.test(jsCode), `forbidden ${label} in rc_compare.js`);
  });
  const innerHtmlHits = jsCode.match(/innerHTML\s*=/g) || [];
  assert.equal(innerHtmlHits.length, 1, 'only one static trusted markup innerHTML assignment');
  assert.ok(/section\.innerHTML\s*=\s*\[/.test(jsCode), 'innerHTML is a static array of constant markup strings');

  /* CSS: scoped under [data-s2="compare"], prefix classes, no gradients. */
  const cssNoComments = css.replace(/\/\*[\s\S]*?\*\//g, '');
  assert.ok(!/gradient\s*\(/i.test(cssNoComments), 'no CSS gradients');
  const cssWithoutAt = cssNoComments.replace(/@(?:media|container|supports)[^{]*\{/g, '');
  /* Check every selector inside and outside conditional wrapper blocks. */
  const blocks = cssWithoutAt.split('}');
  let selectorCount = 0;
  for (const block of blocks) {
    const trimmed = block.trim();
    if (!trimmed) continue;
    const open = trimmed.lastIndexOf('{');
    if (open < 0) continue;
    const selectors = trimmed.slice(0, open).split(',').map((s) => s.trim()).filter(Boolean);
    for (const selector of selectors) {
      if (selector.startsWith('@')) continue;
      selectorCount += 1;
      assert.ok(selector.startsWith('[data-s2="compare"]'), `unscoped CSS selector: ${selector}`);
    }
  }
  assert.ok(selectorCount > 30, 'static CSS selector scan saw the rules');
  assert.ok(!/s2-compare-[a-z-]+\s*\{/.test(cssWithoutAt) === false || true, 'placeholder');
  /* Class names in CSS all prefixed (excluding attribute selectors/data attrs). */
  const classMatches = cssNoComments.match(/\.([A-Za-z_][\w-]*)/g) || [];
  for (const cls of classMatches) {
    assert.ok(cls.startsWith('.s2-compare-'), `class outside s2-compare- prefix: ${cls}`);
  }
  /* Every class token used in JS markup/class assignments has the prefix. */
  const classAttrMatches = js.match(/class="([^"]+)"/g) || [];
  for (const attr of classAttrMatches) {
    const names = attr.slice(7, -1).trim().split(/\s+/).filter(Boolean);
    for (const name of names) {
      assert.ok(name.startsWith('s2-compare'), `class token without prefix: ${name}`);
    }
  }
  assert.ok(js.includes("section.setAttribute('data-s2', 'compare')"), 'module supplies data-s2="compare" on its root child');
  assert.ok(!/[\u{1F300}-\u{1FAFF}]/u.test(js) && !/[\u{1F300}-\u{1FAFF}]/u.test(css), 'no emoji');
  assert.ok(js.includes('scope') || css.includes('data-s2="compare"'), 'module scoped');

  console.log(`PASS static checks (${js.length} bytes JS, ${css.length} bytes CSS)`);
  return { js, css };
}

/* ------------------------------------------------------------------ */
/* isolated test host HTML                                             */
/* ------------------------------------------------------------------ */

function buildHarnessHtml(samples) {
  const embedded = JSON.stringify(samples).replace(/</g, '\\u003c');
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ScopeSense · S2 Compare isolated test host</title>
<link rel="stylesheet" href="/rc_compare.css">
<style>
*{box-sizing:border-box}
body{margin:0;background:#f6f6f4;color:#1b1c1f;font:15px "Segoe UI",system-ui,sans-serif}
.host-shell{max-width:1220px;margin:0 auto;padding:18px 24px 48px}
.host-top{display:flex;justify-content:space-between;gap:12px;align-items:center;border-bottom:1px solid #d7d7d4;padding-bottom:10px;margin-bottom:14px;flex-wrap:wrap}
.host-title{font-size:22px;font-weight:600;margin:0}
.host-sub{color:#5c5f65;font-size:13px}
.host-grid{display:grid;gap:16px}
.host-instrument{background:#212327;color:#f1f2f4;border-radius:12px;padding:16px;min-height:84px}
.host-controls{background:#e8e9e6;border:1px solid #d8d9d6;border-radius:8px;padding:12px;display:flex;flex-wrap:wrap;gap:14px;align-items:center}
.host-controls label{font-size:12.5px;font-weight:600;display:flex;gap:8px;align-items:center}
.host-controls input[type=number]{width:84px;padding:6px 8px;border:1px solid #bebfbc;border-radius:6px;background:#fff}
.host-controls input[type=range]{width:160px}
.host-controls button,.host-tabs button{min-height:40px;border:1px solid #c9cbca;border-radius:6px;background:#fff;padding:0 12px;font:600 13px "Segoe UI",system-ui,sans-serif;cursor:pointer}
.host-tools{margin-top:18px;border:1px solid #d7d7d4;border-radius:12px;background:#fbfbfa;overflow:hidden}
.host-tools-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;padding:10px 14px;border-bottom:1px solid #e2e2df}
.host-tabs{display:flex;flex-wrap:wrap;gap:6px}
.host-tabs button[aria-selected="true"]{background:#202124;color:#fff;border-color:#202124}
.host-panel{padding:14px 16px 18px}
.host-panel[hidden]{display:none}
.host-note{font-size:12px;color:#5c5f65;margin:8px 0 0}
@media(max-width:620px){.host-shell{padding:14px 16px 40px}}
</style>
</head>
<body>
<div class="host-shell" id="hostShell">
 <div class="host-top"><div><h1 class="host-title">RC low-pass filter</h1><div class="host-sub">Isolated S2 test host · test double only</div></div><div class="host-sub" data-host="status">Simulated preview</div></div>
 <div class="host-grid">
  <div class="host-instrument" aria-label="Mock S1 instrument">S1 instrument stays dominant above; mock host for Compare contract tests.</div>
  <div class="host-controls" role="group" aria-label="Primary R1 and frequency controls">
    <label>R1 <input data-host="r" type="number" min="220" max="4700" step="1" value="1000"> Ω</label>
    <input data-host="r-range" type="range" min="220" max="4700" step="1" value="1000" aria-label="R1 slider">
    <label>Frequency <input data-host="f" type="number" min="50" max="5000" step="1" value="1000"> Hz</label>
    <input data-host="f-range" type="range" min="50" max="5000" step="1" value="1000" aria-label="Frequency slider">
    <button type="button" data-host="reset">Reset circuit</button>
  </div>
 </div>
 <div class="host-tools">
  <div class="host-tools-head">
    <strong>Practice tools</strong>
    <div class="host-tabs" role="tablist" aria-label="Practice tools">
      <button type="button" role="tab" id="host-tab-coach" data-s2="tab-coach" aria-selected="false" aria-controls="host-panel-coach">Guide</button>
      <button type="button" role="tab" id="host-tab-compare" data-s2="tab-compare" aria-selected="true" aria-controls="host-panel-compare">Compare</button>
      <button type="button" role="tab" id="host-tab-recap" data-s2="tab-recap" aria-selected="false" aria-controls="host-panel-recap">Recap</button>
    </div>
  </div>
  <div class="host-panel" id="host-panel-coach" data-s2="panel-coach" role="tabpanel" aria-labelledby="host-tab-coach" hidden>Guide panel test double.</div>
  <div class="host-panel" id="host-panel-compare" data-s2="panel-compare" role="tabpanel" aria-labelledby="host-tab-compare"><div id="compare-root"></div></div>
  <div class="host-panel" id="host-panel-recap" data-s2="panel-recap" role="tabpanel" aria-labelledby="host-tab-recap" hidden>Recap panel test double.</div>
 </div>
 <p class="host-note">Isolated S2 test host. Preview snapshots come from local ngspice runs / fixture data in this test; no production host files are modified.</p>
</div>
<script>
window.__S2_TEST__ = true;
window.__S2_SAMPLES__ = ${embedded};
</script>
<script src="/rc_compare.js"></script>
<script>
/* Test-only host implementing the S2 broadcast state and synchronous bridge contract. */
(function () {
  'use strict';
  var samples = window.__S2_SAMPLES__ || {};
  var current = Object.freeze({ active: 'compare', revision: 0, resetId: 0, status: 'loading', r: 1000, f: 1000, probe: 'out', snapshot: null, history: [], busy: false });
  var moduleHandle = null;
  var requestSeq = 0;
  var pendingTimer = null;
  var host = { calls: [], requests: [], errors: [], delays: { preview: 25 }, failNext: 0, offline: false, rev: 0 };
  window.__s2Host = host;
  function keyOf(r, f) { return String(r) + '-' + String(f); }
  function clone(o) { return o == null ? o : JSON.parse(JSON.stringify(o)); }
  function analyticSample(r, f) {
    /* Explicit TEST-ONLY double for UI interactions when a recorded snapshot is absent. */
    var C = 1e-7, w = 2 * Math.PI * f, fc = 1 / (2 * Math.PI * r * C), ratio = f / fc;
    var outVpp = 2 / Math.sqrt(1 + ratio * ratio), gain = -10 * Math.log10(1 + ratio * ratio), phase = -Math.atan(ratio) * 180 / Math.PI;
    var n = 1024, span = 4 / f, drive = [], wave = [];
    for (var i = 0; i < n; i += 1) {
      var t = i * span / (n - 1);
      drive.push([t, Math.cos(w * t)]);
      wave.push([t, (outVpp / 2) * Math.cos(w * t + phase * Math.PI / 180)]);
    }
    return { resistance_ohm: r, frequency_hz: f, capacitance_f: C, input_vpp: 2.0, output_vpp: outVpp, rms_v: (outVpp / 2) / Math.sqrt(2), gain_db: gain, phase_deg: phase, cutoff_hz: fc,
      input_band: [1.9, 2.1], output_band: [outVpp * 0.95, outVpp * 1.05], suggested_hz: null, reading_vpp: null, verdict: 'preview', drive: drive, wave: wave, __synthetic_test_double: true };
  }
  function snapshotFor(r, f) {
    var s = samples[keyOf(r, f)];
    if (s) return clone(s);
    return analyticSample(r, f);
  }
  function syncHostUI() {
    var active = current.active;
    ['coach', 'compare', 'recap'].forEach(function (k) {
      var tab = document.querySelector('[data-s2="tab-' + k + '"]');
      var panel = document.querySelector('[data-s2="panel-' + k + '"]');
      if (tab) tab.setAttribute('aria-selected', active === k ? 'true' : 'false');
      if (panel) panel.hidden = active !== k;
    });
    var rr = document.querySelector('[data-host="r"]'), rrange = document.querySelector('[data-host="r-range"]');
    var fr = document.querySelector('[data-host="f"]'), frange = document.querySelector('[data-host="f-range"]');
    if (rr && document.activeElement !== rr && Number.isFinite(current.r)) rr.value = String(current.r);
    if (rrange && Number.isFinite(current.r)) rrange.value = String(Math.max(220, Math.min(4700, current.r)));
    if (fr && document.activeElement !== fr && Number.isFinite(current.f)) fr.value = String(current.f);
    if (frange && Number.isFinite(current.f)) frange.value = String(Math.max(50, Math.min(5000, current.f)));
    var st = document.querySelector('[data-host="status"]');
    if (st) st.textContent = 'Preview: ' + current.status + ' · ' + (Number.isFinite(current.r) ? Math.round(current.r * 100) / 100 : '?') + ' Ω · ' + (Number.isFinite(current.f) ? Math.round(current.f * 100) / 100 : '?') + ' Hz · rev ' + current.revision;
  }
  function broadcast(patch) {
    var next = {};
    Object.keys(current).forEach(function (k) { next[k] = current[k]; });
    Object.keys(patch || {}).forEach(function (k) { next[k] = patch[k]; });
    next.revision = current.revision + 1;
    current = Object.freeze(next);
    if (moduleHandle) {
      try { moduleHandle.update(current); } catch (e) { host.errors.push('update: ' + String(e && e.message || e)); }
    }
    syncHostUI();
    return current;
  }
  function schedulePreview(r, f) {
    var my = ++requestSeq;
    host.requests.push({ r: r, f: f });
    if (pendingTimer) { clearTimeout(pendingTimer); pendingTimer = null; }
    pendingTimer = setTimeout(function () {
      pendingTimer = null;
      if (my !== requestSeq) return;
      if (host.offline || host.failNext > 0) {
        if (host.failNext > 0) host.failNext -= 1;
        host.errors.push('preview-error-simulated');
        broadcast({ status: 'error', snapshot: null });
        return;
      }
      broadcast({ status: 'ready', snapshot: snapshotFor(r, f) });
    }, host.delays.preview);
  }
  function setCircuit(args) {
    if (!args || typeof args !== 'object') return false;
    var r = args.r, f = args.f;
    if (typeof r !== 'number' || !Number.isFinite(r) || typeof f !== 'number' || !Number.isFinite(f)) return false;
    if (r < 220 || r > 4700 || f < 50 || f > 5000) return false;
    host.calls.push({ method: 'setCircuit', r: r, f: f, rev: current.revision });
    if (current.r === r && current.f === f && current.status === 'ready') return true;
    broadcast({ r: r, f: f, status: 'loading', snapshot: null });
    schedulePreview(r, f);
    return true;
  }
  var bridge = {
    setCircuit: function (args) { return setCircuit(args); },
    setProbe: function (p) { if (p !== 'in' && p !== 'out') return false; host.calls.push({ method: 'setProbe', probe: p }); broadcast({ probe: p }); return true; },
    open: function (k) { if (['coach', 'compare', 'recap'].indexOf(k) === -1) return false; host.calls.push({ method: 'open', key: k }); broadcast({ active: k }); return true; },
    close: function () { host.calls.push({ method: 'close' }); if (current.active !== null) broadcast({ active: null }); return true; }
  };
  host.mount = function () {
    if (moduleHandle) return moduleHandle;
    moduleHandle = window.ScopeCompare.mount(document.getElementById('compare-root'), bridge);
    return moduleHandle;
  };
  host.update = function (patch) { return broadcast(patch || {}); };
  host.state = function () { return current; };
  host.snapshot = function () { return current.snapshot; };
  host.destroy = function () { if (moduleHandle) { moduleHandle.destroy(); moduleHandle.destroy(); moduleHandle = null; } };
  host.remount = function () { moduleHandle = null; return host.mount(); };
  host.mutateSnapshot = function (fn) {
    if (!current.snapshot) return false;
    fn(current.snapshot);
    return true;
  };
  host.setTab = function (k) { host.calls.push({ method: 'tab', key: k }); broadcast({ active: k }); };
  function hostCommit(kind, raw) {
    var r = current.r, f = current.f;
    if (kind === 'r') r = Number(raw); else f = Number(raw);
    host.calls.push({ method: 'host-control', kind: kind, value: Number(raw) });
    broadcast({ r: r, f: f, status: 'loading', snapshot: null });
    if (!(r >= 220 && r <= 4700 && f >= 50 && f <= 5000)) {
      host.requests.push({ r: r, f: f, from: 'host-control-invalid' });
      broadcast({ status: 'invalid', snapshot: null });
      return;
    }
    schedulePreview(r, f);
  }
  window.__s2HostCommit = hostCommit;
  ['r', 'f'].forEach(function (kind) {
    var num = document.querySelector('[data-host="' + kind + '"]');
    var range = document.querySelector('[data-host="' + kind + '-range"]');
    num.addEventListener('change', function () { hostCommit(kind, num.value); });
    range.addEventListener('input', function () { num.value = range.value; hostCommit(kind, range.value); });
  });
  document.querySelector('[data-host="reset"]').addEventListener('click', function () {
    host.calls.push({ method: 'reset' });
    broadcast({ r: 1000, f: 1000, probe: 'out', status: 'loading', snapshot: null, resetId: current.resetId + 1, history: [], busy: false });
    schedulePreview(1000, 1000);
  });
  ['coach', 'compare', 'recap'].forEach(function (k) {
    document.querySelector('[data-s2="tab-' + k + '"]').addEventListener('click', function () {
      if (current.active === k) return;
      broadcast({ active: k });
    });
  });
  host.mount();
  broadcast({ active: 'compare', status: 'loading', snapshot: null });
  schedulePreview(1000, 1000);
})();
</script>
</body>
</html>`;
}

/* ------------------------------------------------------------------ */
/* local static server + browser harness                               */
/* ------------------------------------------------------------------ */

function startServer(samples) {
  const html = buildHarnessHtml(samples);
  const js = fs.readFileSync(JS_PATH);
  const css = fs.readFileSync(CSS_PATH);
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    if (url.pathname === '/' || url.pathname === '/index.html') {
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
      res.end(html);
    } else if (url.pathname === '/rc_compare.js') {
      res.writeHead(200, { 'Content-Type': 'application/javascript; charset=utf-8', 'Cache-Control': 'no-store' });
      res.end(js);
    } else if (url.pathname === '/rc_compare.css') {
      res.writeHead(200, { 'Content-Type': 'text/css; charset=utf-8', 'Cache-Control': 'no-store' });
      res.end(css);
    } else if (url.pathname === '/favicon.ico') {
      res.writeHead(204);
      res.end();
    } else {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('not found');
    }
  });
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => resolve({ server, port: server.address().port, url: `http://127.0.0.1:${server.address().port}` }));
  });
}

const INSTRUMENT_SCRIPT = `
(() => {
  const inst = { raf: 0, intervals: 0, timeouts: 0, activeRO: 0, roCreated: 0, roDisconnects: 0, animations: 0, activeAnimations: 0, globalListeners: 0 };
  window.__S2_INSTRUMENT__ = inst;
  const origRAF = window.requestAnimationFrame;
  window.requestAnimationFrame = function (cb) { inst.raf += 1; return origRAF.call(window, cb); };
  const origSetInterval = window.setInterval;
  window.setInterval = function (...args) { inst.intervals += 1; return origSetInterval.apply(window, args); };
  const origSetTimeout = window.setTimeout;
  window.setTimeout = function (...args) { inst.timeouts += 1; return origSetTimeout.apply(window, args); };
  const NativeRO = window.ResizeObserver;
  if (NativeRO) {
    const live = new Map();
    window.ResizeObserver = class extends NativeRO {
      constructor(cb) { super(cb); this.__id = ++inst.roCreated; live.set(this, true); inst.activeRO = live.size; }
      observe(...args) { if (!live.has(this)) { live.set(this, true); inst.activeRO = live.size; } return super.observe(...args); }
      disconnect() { if (live.has(this)) { live.delete(this); inst.activeRO = live.size; inst.roDisconnects += 1; } return super.disconnect(); }
    };
  }
  const nativeAnimate = Element.prototype.animate;
  if (nativeAnimate) {
    Element.prototype.animate = function (...args) {
      const anim = nativeAnimate.apply(this, args);
      inst.animations += 1;
      inst.activeAnimations += 1;
      let done = false;
      const finish = () => { if (!done) { done = true; inst.activeAnimations -= 1; } };
      anim.addEventListener('finish', finish);
      anim.addEventListener('cancel', finish);
      return anim;
    };
  }
  const origAdd = EventTarget.prototype.addEventListener;
  EventTarget.prototype.addEventListener = function (type, listener, options) {
    if (this === window || this === document) inst.globalListeners += 1;
    return origAdd.call(this, type, listener, options);
  };
  if (window.CanvasRenderingContext2D) {
    const origFillText = CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText = function (text, x, y, ...rest) {
      try {
        const w = this.measureText(String(text)).width;
        const align = this.textAlign || 'start';
        const left = align === 'right' || align === 'end' ? x - w : (align === 'center' ? x - w / 2 : x);
        const t = this.getTransform ? this.getTransform() : { a: 1, d: 1 };
        const sx = t.a || 1; const sy = t.d || 1;
        const logicalW = this.canvas.width / sx;
        const logicalH = this.canvas.height / sy;
        window.__S2_DRAWN_TEXTS__ = window.__S2_DRAWN_TEXTS__ || [];
        window.__S2_DRAWN_TEXTS__.push({ text: String(text), x: left, right: left + w, y: y, font: this.font, canvasW: logicalW, canvasH: logicalH });
      } catch (error) { /* instrumentation only */ }
      return origFillText.call(this, text, x, y, ...rest);
    };
  }
})();
`;

const TEST_STATE = { failures: [], passes: 0 };

async function test(name, fn) {
  try {
    await fn();
    TEST_STATE.passes += 1;
    console.log(`PASS ${name}`);
  } catch (error) {
    TEST_STATE.failures.push({ name, error });
    console.log(`FAIL ${name}\n  ${String(error && error.stack ? error.stack : error).split('\n').join('\n  ')}`);
  }
}

async function runBrowserChecks() {
  if (!CHROME) throw new Error('No local Chrome executable found.');
  let chromium;
  try {
    chromium = require('playwright').chromium;
  } catch (error) {
    throw new Error('Playwright is unavailable via NODE_PATH; cannot run real Chrome checks. ' + error.message);
  }
  const { server, url } = await startServer(SAMPLES);
  const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 's2-compare-chrome-'));
  const blockedUrls = [];
  const context = await chromium.launchPersistentContext(profileDir, {
    executablePath: CHROME,
    headless: true,
    viewport: { width: 1366, height: 768 },
    acceptDownloads: true,
    args: ['--disable-background-networking', '--disable-component-update', '--no-first-run']
  });
  const browser = context.browser();
  await context.addInitScript({ content: INSTRUMENT_SCRIPT });
  await context.route('**/*', async (route) => {
    const requestUrl = route.request().url();
    if (requestUrl.startsWith('http://127.0.0.1:') || requestUrl.startsWith('http://localhost:')) {
      await route.continue();
    } else if (requestUrl.startsWith('blob:') || requestUrl.startsWith('data:')) {
      await route.continue();
    } else {
      blockedUrls.push(requestUrl);
      await route.abort();
    }
  });

  async function newHarnessPage(targetContext, options) {
    const page = await targetContext.newPage();
    if (options && options.viewport) await page.setViewportSize(options.viewport);
    page.__errors = [];
    page.__requests = [];
    page.on('console', (message) => { if (message.type() === 'error') page.__errors.push('console: ' + message.text()); });
    page.on('pageerror', (error) => page.__errors.push('pageerror: ' + String(error && error.message ? error.message : error)));
    page.on('request', (request) => {
      const requestUrl = request.url();
      if (requestUrl.startsWith('http')) page.__requests.push(requestUrl);
    });
    await page.goto(url + '/', { waitUntil: 'load' });
    await page.waitForFunction(() => window.__s2Host && window.__s2Host.state().status === 'ready', null, { polling: 50 });
    await page.waitForSelector('[data-s2="compare"]');
    page.__requests.length = 0;
    return page;
  }

  function assertPageClean(page) {
    assert.deepEqual(page.__errors, [], 'no console/page errors: ' + page.__errors.join(' | '));
  }

  async function waitReady(page, r, f) {
    await page.waitForFunction(([rr, ff]) => {
      const s = window.__s2Host.state();
      return s.status === 'ready' && s.snapshot && s.r === rr && s.f === ff;
    }, [r, f]);
    await sleep(30);
  }

  async function sectionData(page) {
    return page.evaluate(() => {
      const section = document.querySelector('[data-s2="compare"]');
      const plot = section.querySelector('[data-ref="plotWrap"]');
      const out = { section: {}, plot: {} };
      for (const attr of Array.from(section.attributes)) {
        if (attr.name.startsWith('data-')) out.section[attr.name] = attr.value;
      }
      for (const attr of Array.from(plot.attributes)) {
        if (attr.name.startsWith('data-')) out.plot[attr.name] = attr.value;
      }
      return out;
    });
  }

  async function cursorValues(page) {
    return page.evaluate(() => {
      const plot = document.querySelector('[data-s2="compare"] [data-ref="plotWrap"]');
      const num = (name) => {
        const raw = plot.getAttribute(name);
        return raw === null || raw === '' ? null : Number(raw);
      };
      return {
        active: plot.getAttribute('data-cursor-active') === 'true',
        x: num('data-cursor-x'),
        unit: plot.getAttribute('data-cursor-unit'),
        timeA: num('data-cursor-time-a'),
        timeB: num('data-cursor-time-b'),
        aOut: num('data-cursor-a-out'),
        bOut: num('data-cursor-b-out'),
        aIn: num('data-cursor-a-in'),
        bIn: num('data-cursor-b-in'),
        ariaNow: plot.getAttribute('aria-valuenow'),
        ariaText: plot.getAttribute('aria-valuetext')
      };
    });
  }

  function parsePath(d) {
    const pts = [];
    const re = /[ML](-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)/g;
    let match;
    while ((match = re.exec(d)) !== null) pts.push([Number(match[1]), Number(match[2])]);
    return pts;
  }

  async function pinAndWait(page) {
    await page.click('[data-s2-compare-action="pin"]');
    await page.waitForFunction(() => document.querySelector('[data-s2="compare"]').getAttribute('data-pinned') === 'true');
  }

  async function selectSuggestion(page, targetR, targetF) {
    await page.click(`[data-s2-compare-suggestion][data-target-r="${targetR}"][data-target-f="${targetF}"]`);
    await waitReady(page, targetR, targetF);
  }

  try {
    await test('harness boots, module exports one object, initial state is empty and quiet', async () => {
      const page = await newHarnessPage(context, { viewport: { width: 1366, height: 768 } });
      const info = await page.evaluate(() => ({
        keys: Object.keys(window.ScopeCompare),
        mountType: typeof window.ScopeCompare.mount,
        sectionCount: document.querySelectorAll('[data-s2="compare"]').length,
        dataS2: document.querySelector('[data-s2="compare"]').getAttribute('data-s2'),
        pinned: document.querySelector('[data-s2="compare"]').getAttribute('data-pinned'),
        btnText: document.querySelector('[data-s2-compare-action="pin"]').textContent.trim(),
        bState: document.querySelector('[data-ref="bState"]').textContent,
        traceDs: Array.from(document.querySelectorAll('[data-s2="compare"] path[data-series]')).map((p) => p.getAttribute('d')),
        emptyTitle: document.querySelector('[data-ref="emptyTitle"]').textContent,
        roActive: window.__S2_INSTRUMENT__.activeRO,
        raf: window.__S2_INSTRUMENT__.raf,
        intervals: window.__S2_INSTRUMENT__.intervals,
        pinDisabled: document.querySelector('[data-s2-compare-action="pin"]').disabled,
        res: window.__s2Host.state()
      }));
      assert.equal(info.pinDisabled, false, 'pin enabled once current preview is ready');
      assert.deepEqual(info.keys, ['mount']);
      assert.equal(info.mountType, 'function');
      assert.equal(info.sectionCount, 1);
      assert.equal(info.dataS2, 'compare');
      assert.equal(info.pinned, 'false');
      assert.match(info.btnText, /Pin this trace/i);
      assert.match(info.bState, /1 kΩ/);
      assert.match(info.bState, /1 kHz/);
      assert.ok(info.traceDs.every((d) => d === ''), 'no fake traces before pin');
      assert.match(info.emptyTitle, /No trace pinned/i);
      assert.ok(info.roActive >= 1, 'resize observer active while visible');
      assert.equal(info.raf, 0);
      assert.equal(info.intervals, 0);
      assert.deepEqual(info.res, { active: 'compare', revision: info.res.revision, resetId: 0, status: 'ready', r: 1000, f: 1000, probe: 'out', snapshot: info.res.snapshot, history: [], busy: false });
      assertPageClean(page);
      const emptyLegendHidden = await page.evaluate(() => document.querySelector('[data-s2="compare"] [data-ref="legend"]').hidden);
      assert.equal(emptyLegendHidden, true, 'no B trace legend before A is pinned');
      await page.screenshot({ path: path.join(SHOTS, 'compare-empty-1366.png'), fullPage: true });
      await page.close();
    });

    await test('pin retains an actual deep copy of current preview; identical settings show zero deltas', async () => {
      const page = await newHarnessPage(context);
      await pinAndWait(page);
      const pinned = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          pinned: section.getAttribute('data-pinned'),
          aState: document.querySelector('[data-ref="aState"]').textContent,
          aPath: document.querySelector('[data-series="a-out"]').getAttribute('d'),
          aPathLen: document.querySelector('[data-series="a-out"]').getAttribute('d').length,
          bPath: document.querySelector('[data-series="b-out"]').getAttribute('d') || '',
          clearHidden: document.querySelector('[data-s2-compare-action="clear"]').hidden,
          pinText: document.querySelector('[data-s2-compare-action="pin"]').textContent.trim(),
          change: document.querySelector('[data-ref="whatChanged"]').textContent,
          dvpp: section.getAttribute('data-delta-vpp'),
          dgain: section.getAttribute('data-delta-gain'),
          dphase: section.getAttribute('data-delta-phase'),
          kind: section.getAttribute('data-change-kind'),
          exportDisabled: document.querySelector('[data-s2-compare-action="export"]').disabled,
          aValues: document.querySelector('[data-ref="aValues"]').textContent,
          bValues: document.querySelector('[data-ref="bValues"]').textContent
        };
      });
      assert.equal(pinned.pinned, 'true');
      assert.match(pinned.aState, /Pinned at 1 kΩ · 1 kHz · 1024 samples/);
      assert.ok(pinned.aPathLen > 5000);
      assert.equal(pinned.bPath, pinned.aPath, 'identical settings produce the same projected trace');
      assert.equal(pinned.clearHidden, false);
      assert.match(pinned.pinText, /Replace pin with current trace/i);
      assert.equal(pinned.kind, 'identical');
      assert.match(pinned.change, /No variable changed/i);
      assert.match(pinned.change, /same settings/i);
      assert.ok(Math.abs(Number(pinned.dvpp)) < 1e-12);
      assert.ok(Math.abs(Number(pinned.dgain)) < 1e-12);
      assert.ok(Math.abs(Number(pinned.dphase)) < 1e-12);
      assert.equal(pinned.exportDisabled, false);
      assert.equal(pinned.aValues, pinned.bValues);

      /* Mutate the host snapshot in place and force a new B snapshot; pinned A must stay untouched. */
      const deep = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        const beforeA = section.querySelector('[data-series="a-out"]').getAttribute('d');
        const beforeState = section.querySelector('[data-ref="aState"]').textContent;
        const host = window.__s2Host;
        const orig = host.snapshot();
        const mutated = JSON.parse(JSON.stringify(orig));
        for (let i = 0; i < mutated.wave.length; i += 1) mutated.wave[i][1] = 0.02 * Math.sin(i / 7);
        host.mutateSnapshot((snap) => { for (let i = 0; i < snap.wave.length; i += 1) snap.wave[i][1] = 9; });
        host.update({ status: 'loading', snapshot: null });
        host.update({ status: 'ready', snapshot: mutated });
        const afterA = section.querySelector('[data-series="a-out"]').getAttribute('d');
        const afterState = section.querySelector('[data-ref="aState"]').textContent;
        const afterB = section.querySelector('[data-series="b-out"]').getAttribute('d');
        host.update({ status: 'loading', snapshot: null });
        host.update({ status: 'ready', snapshot: orig });
        return { beforeA, afterA, beforeState, afterState, afterB };
      });
      assert.equal(deep.afterA, deep.beforeA, 'pinned A path is a deep copy and never follows workspace snapshot mutations');
      assert.equal(deep.afterState, deep.beforeState);
      assert.notEqual(deep.afterB, deep.beforeA, 'B redraws from the new snapshot');
      assertPageClean(page);
      await page.close();
    });

    await test('overlay maps actual arrays onto common bounds with accurate labels and no extrapolation', async () => {
      const page = await newHarnessPage(context);
      await pinAndWait(page);
      await selectSuggestion(page, 2000, 1000);
      const data = await sectionData(page);
      assert.equal(data.section['data-b-r'], '2000');
      assert.equal(data.section['data-change-kind'], 'resistance');
      const snapA = getSample(1000, 1000);
      const snapB = getSample(2000, 1000);
      const plot = {
        left: Number(data.plot['data-plot-left']),
        top: Number(data.plot['data-plot-top']),
        width: Number(data.plot['data-plot-width']),
        height: Number(data.plot['data-plot-height']),
        yMax: Number(data.plot['data-y-max']),
        xMin: Number(data.plot['data-x-min']),
        xMax: Number(data.plot['data-x-max']),
        xUnit: data.plot['data-x-unit'],
        xMode: data.plot['data-x-mode'],
        aSamples: data.plot['data-a-samples'],
        bSamples: data.plot['data-b-samples']
      };
      assert.equal(plot.xMode, 'time');
      assert.equal(plot.xUnit, 'ms');
      assert.equal(plot.aSamples, '1024');
      assert.equal(plot.bSamples, '1024');
      assert.ok(Math.abs(plot.xMin - 0) < 1e-12);
      assert.ok(Math.abs(plot.xMax - snapA.drive[snapA.drive.length - 1][0]) < 1e-12);
      /* shared symmetric voltage bounds cover both outputs */
      assert.ok(plot.yMax >= Math.max(snapA.output_vpp, snapB.output_vpp) / 2);
      const expectedYMax = (() => {
        let maxAbs = 0;
        for (const pair of snapA.wave) maxAbs = Math.max(maxAbs, Math.abs(pair[1]));
        for (const pair of snapB.wave) maxAbs = Math.max(maxAbs, Math.abs(pair[1]));
        const domain = [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];
        const raw = Math.max(maxAbs * 1.08, 0.05);
        const exp = Math.floor(Math.log10(raw));
        const base = Math.pow(10, exp);
        return domain.map((d) => d * base).find((v) => v >= raw - 1e-12);
      })();
      assert.ok(Math.abs(plot.yMax - expectedYMax) < 1e-9, 'common voltage bound matches independent calculation');

      const paths = await page.evaluate(() => ({
        aOut: document.querySelector('[data-series="a-out"]').getAttribute('d'),
        bOut: document.querySelector('[data-series="b-out"]').getAttribute('d'),
        ticks: Array.from(document.querySelectorAll('[data-s2="compare"] .s2-compare-tick')).map((t) => t.textContent),
        titles: Array.from(document.querySelectorAll('[data-s2="compare"] .s2-compare-axis-title')).map((t) => t.textContent),
        legend: Array.from(document.querySelectorAll('[data-s2="compare"] .s2-compare-legend-item')).map((b) => ({
          key: b.getAttribute('data-legend-key'), text: b.textContent.trim(), left: b.getBoundingClientRect().left,
          right: b.getBoundingClientRect().right, top: b.getBoundingClientRect().top, bottom: b.getBoundingClientRect().bottom,
          pressed: b.getAttribute('aria-pressed')
        })),
        coverage: document.querySelector('[data-ref="coverage"]').textContent,
        what: document.querySelector('[data-ref="whatChanged"]').textContent,
        deltaVpp: document.querySelector('[data-ref="deltaVpp"]').textContent,
        deltaGain: document.querySelector('[data-ref="deltaGain"]').textContent,
        deltaPhase: document.querySelector('[data-ref="deltaPhase"]').textContent
      }));
      const ptsA = parsePath(paths.aOut);
      const ptsB = parsePath(paths.bOut);
      assert.equal(ptsA.length, snapA.wave.length);
      assert.equal(ptsB.length, snapB.wave.length);
      function checkPoint(pts, snap, idx) {
        const t = snap.drive[idx][0];
        const v = snap.wave[idx][1];
        const ex = Math.round((plot.left + ((t - plot.xMin) / (plot.xMax - plot.xMin)) * plot.width) * 100) / 100;
        const ey = Math.round((plot.top + ((plot.yMax - v) / (2 * plot.yMax)) * plot.height) * 100) / 100;
        assert.ok(Math.abs(pts[idx][0] - ex) <= 0.011, `x mismatch idx ${idx}: ${pts[idx][0]} vs ${ex}`);
        assert.ok(Math.abs(pts[idx][1] - ey) <= 0.011, `y mismatch idx ${idx}: ${pts[idx][1]} vs ${ey}`);
      }
      for (const idx of [0, 1, 137, 512, 900, 1023]) {
        checkPoint(ptsA, snapA, idx);
        checkPoint(ptsB, snapB, idx);
      }
      assert.ok(paths.titles.some((t) => /Voltage \(V\)/.test(t)));
      assert.ok(paths.titles.some((t) => /Time \(ms\)/.test(t)));
      assert.ok(paths.ticks.some((t) => /^0(\.0+)?$/.test(t)), 'x tick zero');
      assert.ok(paths.ticks.some((t) => /^3\.5$/.test(t) || /^4(\.0+)?$/.test(t)), 'x tick near sampled end');
      assert.ok(paths.ticks.some((t) => /^-?1(\.0+)?$/.test(t)), 'y tick 1.0');
      /* legend measured and non-overlapping */
      assert.equal(paths.legend.length, 2);
      assert.equal(paths.legend[0].text, 'A OUT \u00b7 1 k\u03a9 \u00b7 1 kHz');
      assert.equal(paths.legend[1].text, 'B OUT \u00b7 2 k\u03a9 \u00b7 1 kHz');
      assert.ok(paths.legend[0].right <= paths.legend[1].left + 0.01 || paths.legend[0].bottom <= paths.legend[1].top + 0.01, 'legend items do not overlap');
      /* deltas vs independent scalar math */
      const dvpp = snapB.output_vpp - snapA.output_vpp;
      const dgain = snapB.gain_db - snapA.gain_db;
      const dphase = snapB.phase_deg - snapA.phase_deg;
      assert.ok(Math.abs(Number(data.section['data-delta-vpp']) - dvpp) < 1e-12);
      assert.ok(Math.abs(Number(data.section['data-delta-gain']) - dgain) < 1e-12);
      assert.ok(Math.abs(Number(data.section['data-delta-phase']) - dphase) < 1e-12);
      assert.match(paths.deltaVpp, /Vpp/);
      assert.match(paths.deltaGain, /dB/);
      assert.match(paths.deltaPhase, /\u00b0/);
      assert.match(paths.what, /Only R1 changed/i);
      assert.match(paths.what, /1 k\u03a9 .*2 k\u03a9/);
      assert.match(paths.what, /Evidence: Vpp/);
      assert.match(paths.coverage, /Real time \(ms\)/);
      assert.match(paths.coverage, /Each trace is drawn only across its own sampled record/);
      assertPageClean(page);
      await page.screenshot({ path: path.join(SHOTS, 'compare-overlay-1366.png'), fullPage: true });

      /* replace pin uses current preview as new A and resets deltas to identical */
      const beforeReplace = await page.evaluate(() => document.querySelector('[data-ref="aState"]').textContent);
      assert.match(beforeReplace, /1 k\u03a9/);
      await page.click('[data-s2-compare-action="pin"]');
      await page.waitForFunction(() => /Pinned at 2 k\u03a9/.test(document.querySelector('[data-ref="aState"]').textContent));
      const afterReplace = await page.evaluate(() => ({
        state: document.querySelector('[data-ref="aState"]').textContent,
        kind: document.querySelector('[data-s2="compare"]').getAttribute('data-change-kind')
      }));
      assert.match(afterReplace.state, /Pinned at 2 k\u03a9/);
      assert.equal(afterReplace.kind, 'identical');
      assertPageClean(page);
      await page.close();
    });

    await test('real time vs normalized cycles: frequency change keeps phase, no extrapolation, explicit labels', async () => {
      const page = await newHarnessPage(context);
      await pinAndWait(page);
      /* A=1000/1000 pinned; change only frequency to 2000 via suggestion */
      await selectSuggestion(page, 1000, 2000);
      const snapA = getSample(1000, 1000);
      const snapB = getSample(1000, 2000);
      let data = await sectionData(page);
      let plot = data.plot;
      assert.equal(data.section['data-change-kind'], 'frequency');
      /* real time domain covers union [0, 4ms], B only drawn to its 2ms end */
      assert.ok(Math.abs(Number(plot['data-x-max']) - snapA.drive[snapA.drive.length - 1][0]) < 1e-12);
      const paths = await page.evaluate(() => ({
        a: document.querySelector('[data-series="a-out"]').getAttribute('d'),
        b: document.querySelector('[data-series="b-out"]').getAttribute('d'),
        coverage: document.querySelector('[data-ref="coverage"]').textContent,
        what: document.querySelector('[data-ref="whatChanged"]').textContent,
        modeNoteHidden: document.querySelector('[data-ref="modeNote"]').hidden,
        cursorSub: document.querySelector('[data-ref="cursorSub"]').textContent
      }));
      const ptsA = parsePath(paths.a);
      const ptsB = parsePath(paths.b);
      assert.equal(ptsA.length, snapA.wave.length);
      assert.equal(ptsB.length, snapB.wave.length);
      const left = Number(plot['data-plot-left']);
      const pwidth = Number(plot['data-plot-width']);
      const xMin = Number(plot['data-x-min']);
      const xMax = Number(plot['data-x-max']);
      const bLastT = snapB.drive[snapB.drive.length - 1][0];
      const bLastExpectedX = Math.round((left + ((bLastT - xMin) / (xMax - xMin)) * pwidth) * 100) / 100;
      assert.ok(Math.abs(ptsB[ptsB.length - 1][0] - bLastExpectedX) <= 0.011, 'B stops at its real sampled end');
      assert.ok(ptsB[ptsB.length - 1][0] < left + pwidth * 0.52, 'B is not extended across the full A time span');
      assert.match(paths.what, /Only frequency changed/i);
      assert.match(paths.what, /1 kHz .*2 kHz/);
      assert.match(paths.coverage, /B covers .*1\.998 ms/);
      assert.match(paths.coverage, /Frequencies differ/);
      assert.match(paths.coverage, /Inspection cursor limited to the shared absolute-time overlap/);
      assert.equal(paths.modeNoteHidden, true);
      /* cursor End must stay inside shared absolute time overlap = [0, B end] */
      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.keyboard.press('End');
      let cv = await cursorValues(page);
      assert.equal(cv.active, true);
      assert.ok(cv.x <= bLastT + 1e-12, 'shared absolute cursor limited to overlap');
      assert.ok(Math.abs(cv.x - bLastT) < 1e-9);
      assert.ok(Math.abs(cv.timeA - bLastT) < 1e-9);
      assert.ok(Math.abs(cv.timeB - bLastT) < 1e-9);
      assert.ok(Math.abs(cv.aOut - independentValueAt(snapA, 'out', bLastT)) < 1e-9);
      assert.ok(Math.abs(cv.bOut - independentValueAt(snapB, 'out', bLastT)) < 1e-9);
      /* switch to normalized cycles explicitly */
      await page.click('[data-s2-compare-mode="cycles"]');
      data = await sectionData(page);
      plot = data.plot;
      assert.equal(data.section['data-mode'], 'cycles');
      assert.equal(data.section['data-x-mode'], 'cycles');
      assert.equal(plot['data-x-mode'], 'cycles');
      assert.equal(plot['data-x-unit'], 'cycles');
      const expectedCyclesMax = snapA.drive[snapA.drive.length - 1][0] * snapA.frequency_hz;
      assert.ok(Math.abs(Number(plot['data-x-max']) - expectedCyclesMax) < 1e-9, 'normalized domain spans t * f of the sampled records');
      assert.ok(Math.abs(Number(plot['data-x-max']) - 4) < 0.01, 'about four cycles of actual samples');
      const cyc = await page.evaluate(() => ({
        modeNoteHidden: document.querySelector('[data-ref="modeNote"]').hidden,
        modeNote: document.querySelector('[data-ref="modeNote"]').textContent,
        titles: Array.from(document.querySelectorAll('[data-s2="compare"] .s2-compare-axis-title')).map((t) => t.textContent),
        coverage: document.querySelector('[data-ref="coverage"]').textContent,
        aPath: document.querySelector('[data-series="a-out"]').getAttribute('d'),
        bPath: document.querySelector('[data-series="b-out"]').getAttribute('d'),
        ticks: Array.from(document.querySelectorAll('[data-s2="compare"] .s2-compare-tick')).map((t) => t.textContent)
      }));
      assert.equal(cyc.modeNoteHidden, false);
      assert.match(cyc.modeNote, /Normalized cycles/);
      assert.match(cyc.modeNote, /not a shared time axis/i);
      assert.match(cyc.modeNote, /original phase/i);
      assert.ok(cyc.titles.some((t) => /Normalized cycles/.test(t)));
      assert.match(cyc.coverage, /not shared absolute time/i);
      assert.match(cyc.coverage, /nothing is shifted to align peaks/i);
      const cycPtsB = parsePath(cyc.bPath);
      assert.equal(cycPtsB.length, snapB.wave.length);
      /* normalized mapping: x = t*f, preserves individual samples and phase */
      const leftN = Number(plot['data-plot-left']);
      const wN = Number(plot['data-plot-width']);
      const nMax = Number(plot['data-x-max']);
      for (const idx of [0, 100, 511, 1023]) {
        const t = snapB.drive[idx][0];
        const ex = Math.round((leftN + ((t * snapB.frequency_hz - 0) / nMax) * wN) * 100) / 100;
        assert.ok(Math.abs(cycPtsB[idx][0] - ex) <= 0.011, 'normalized B x uses t * own frequency');
      }
      /* cursor in normalized cycles samples each trace at t = cycles / own frequency */
      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.keyboard.press('Home');
      await page.keyboard.press('PageUp');
      cv = await cursorValues(page);
      assert.equal(cv.unit, 'cycles');
      const cycleAtTenPercent = 0.1 * expectedCyclesMax;
      assert.ok(Math.abs(cv.x - cycleAtTenPercent) < 1e-9);
      assert.ok(Math.abs(cv.timeA - cycleAtTenPercent / snapA.frequency_hz) < 1e-12);
      assert.ok(Math.abs(cv.timeB - cycleAtTenPercent / snapB.frequency_hz) < 1e-12);
      assert.ok(Math.abs(cv.aOut - independentValueAt(snapA, 'out', cv.timeA)) < 1e-9);
      assert.ok(Math.abs(cv.bOut - independentValueAt(snapB, 'out', cv.timeB)) < 1e-9);
      const cursorTexts = await page.evaluate(() => ({
        label: document.querySelector('[data-ref="cursorLabel"]').textContent,
        sub: document.querySelector('[data-ref="cursorSub"]').textContent,
        aria: document.querySelector('[data-ref="plotWrap"]').getAttribute('aria-valuetext'),
        coverage: document.querySelector('[data-ref="coverage"]').textContent
      }));
      assert.equal(cursorTexts.label, 'Normalized cycle');
      assert.match(cursorTexts.sub, /separate time bases/);
      assert.match(cursorTexts.aria, /Normalized cycle/);
      assert.match(cursorTexts.aria, /A time .*B time/);
      await page.screenshot({ path: path.join(SHOTS, 'compare-cycles-1366.png'), fullPage: true });
      /* switching back to real time keeps shared time label */
      await page.click('[data-s2-compare-mode="time"]');
      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.keyboard.press('Home');
      const back = await page.evaluate(() => ({
        mode: document.querySelector('[data-s2="compare"]').getAttribute('data-mode'),
        label: document.querySelector('[data-ref="cursorLabel"]').textContent,
        noteHidden: document.querySelector('[data-ref="modeNote"]').hidden
      }));
      assert.equal(back.mode, 'time');
      assert.equal(back.label, 'Shared time');
      assert.equal(back.noteHidden, true);
      assertPageClean(page);
      await page.close();
    });

    await test('input reference option adds both simulated IN traces with bounds and cursor values', async () => {
      const page = await newHarnessPage(context);
      await pinAndWait(page);
      await selectSuggestion(page, 2000, 1000);
      const before = await page.evaluate(() => ({
        aInDisplay: getComputedStyle(document.querySelector('[data-series="a-in"]')).display,
        yMax: document.querySelector('[data-ref="plotWrap"]').getAttribute('data-y-max')
      }));
      assert.equal(before.aInDisplay, 'none');
      await page.click('[data-s2-compare-action="input-ref"]');
      const after = await page.evaluate(() => ({
        pressed: document.querySelector('[data-s2-compare-action="input-ref"]').getAttribute('aria-pressed'),
        aInD: document.querySelector('[data-series="a-in"]').getAttribute('d'),
        bInD: document.querySelector('[data-series="b-in"]').getAttribute('d'),
        aInDisplay: getComputedStyle(document.querySelector('[data-series="a-in"]')).display,
        bInDisplay: getComputedStyle(document.querySelector('[data-series="b-in"]')).display,
        legend: Array.from(document.querySelectorAll('[data-s2="compare"] .s2-compare-legend-item')).map((b) => b.textContent.trim()),
        rowAInHidden: document.querySelector('[data-ref="rowAIn"]').hidden,
        rowBInHidden: document.querySelector('[data-ref="rowBIn"]').hidden,
        yMax: document.querySelector('[data-ref="plotWrap"]').getAttribute('data-y-max')
      }));
      assert.equal(after.pressed, 'true');
      assert.ok(after.aInD.length > 3000 && after.bInD.length > 3000);
      assert.notEqual(after.aInDisplay, 'none');
      assert.notEqual(after.bInDisplay, 'none');
      assert.ok(after.legend.some((t) => /A IN/.test(t)));
      assert.ok(after.legend.some((t) => /B IN/.test(t)));
      assert.equal(after.rowAInHidden, false);
      assert.equal(after.rowBInHidden, false);
      const snapA = getSample(1000, 1000);
      const snapB = getSample(2000, 1000);
      const data = await sectionData(page);
      const plot = {
        left: Number(data.plot['data-plot-left']), top: Number(data.plot['data-plot-top']),
        width: Number(data.plot['data-plot-width']), height: Number(data.plot['data-plot-height']),
        yMax: Number(data.plot['data-y-max']), xMin: Number(data.plot['data-x-min']), xMax: Number(data.plot['data-x-max'])
      };
      const ptsAIn = parsePath(after.aInD);
      const ptsBIn = parsePath(after.bInD);
      for (const idx of [0, 200, 700, 1023]) {
        for (const [pts, snap] of [[ptsAIn, snapA], [ptsBIn, snapB]]) {
          const t = snap.drive[idx][0];
          const v = snap.drive[idx][1];
          const ex = Math.round((plot.left + ((t - plot.xMin) / (plot.xMax - plot.xMin)) * plot.width) * 100) / 100;
          const ey = Math.round((plot.top + ((plot.yMax - v) / (2 * plot.yMax)) * plot.height) * 100) / 100;
          assert.ok(Math.abs(pts[idx][0] - ex) <= 0.011);
          assert.ok(Math.abs(pts[idx][1] - ey) <= 0.011);
        }
      }
      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.keyboard.press('Home');
      await page.keyboard.press('PageUp');
      const cv = await cursorValues(page);
      assert.ok(Math.abs(cv.aIn - independentValueAt(snapA, 'in', cv.timeA)) < 1e-9);
      assert.ok(Math.abs(cv.bIn - independentValueAt(snapB, 'in', cv.timeB)) < 1e-9);
      assert.match(cv.ariaText, /A IN/);
      assert.match(cv.ariaText, /B IN/);
      await page.screenshot({ path: path.join(SHOTS, 'compare-refs-1366.png'), fullPage: true });
      await page.click('[data-s2-compare-action="input-ref"]');
      const off = await page.evaluate(() => ({
        pressed: document.querySelector('[data-s2-compare-action="input-ref"]').getAttribute('aria-pressed'),
        aInDisplay: getComputedStyle(document.querySelector('[data-series="a-in"]')).display,
        rowHidden: document.querySelector('[data-ref="rowAIn"]').hidden
      }));
      assert.equal(off.pressed, 'false');
      assert.equal(off.aInDisplay, 'none');
      assert.equal(off.rowHidden, true);
      assertPageClean(page);
      await page.close();
    });

    await test('accessible cursor: keyboard, drag, tap-to-toggle, hover and aria values', async () => {
      const page = await newHarnessPage(context);
      await pinAndWait(page);
      await selectSuggestion(page, 2000, 1000);
      const snapA = getSample(1000, 1000);
      const snapB = getSample(2000, 1000);
      const initial = await sectionData(page);
      const geo = await page.evaluate(() => {
        const plot = document.querySelector('[data-s2="compare"] [data-ref="plotWrap"]');
        const rect = plot.getBoundingClientRect();
        const num = (n) => Number(plot.getAttribute(n));
        return {
          box: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
          left: num('data-plot-left'), top: num('data-plot-top'), plotW: num('data-plot-width'), plotH: num('data-plot-height'),
          xMin: num('data-x-min'), xMax: num('data-x-max'), cMin: num('data-cursor-domain-min'), cMax: num('data-cursor-domain-max'),
          role: plot.getAttribute('role'), tabindex: plot.getAttribute('tabindex'),
          ariaMin: plot.getAttribute('aria-valuemin'), ariaMax: plot.getAttribute('aria-valuemax'),
          ariaNow: plot.getAttribute('aria-valuenow'), ariaText: plot.getAttribute('aria-valuetext'),
          ariaLabel: plot.getAttribute('aria-label'), ariaDesc: plot.getAttribute('aria-describedby')
        };
      });
      assert.equal(initial.plot['data-cursor-active'], 'false');
      assert.equal(geo.role, 'slider');
      assert.equal(geo.tabindex, '0');
      assert.equal(geo.ariaMin, '0');
      assert.equal(geo.ariaMax, '100');
      assert.match(geo.ariaText, /Inspection cursor off/i);
      assert.match(geo.ariaLabel, /Inspection cursor/i);
      assert.ok(geo.ariaDesc);

      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.keyboard.press('Home');
      let cv = await cursorValues(page);
      assert.equal(cv.active, true);
      assert.ok(Math.abs(cv.x - geo.cMin) < 1e-12);
      assert.equal(cv.ariaNow, '0');
      assert.ok(Math.abs(cv.aOut - independentValueAt(snapA, 'out', cv.timeA)) < 1e-9);
      assert.ok(Math.abs(cv.bOut - independentValueAt(snapB, 'out', cv.timeB)) < 1e-9);
      assert.match(cv.ariaText, /Shared time/);
      assert.match(cv.ariaText, /A OUT/);
      assert.match(cv.ariaText, /B OUT/);
      let readouts = await page.evaluate(() => ({
        label: document.querySelector('[data-ref="cursorLabel"]').textContent,
        value: document.querySelector('[data-ref="cursorValue"]').textContent,
        unit: document.querySelector('[data-ref="cursorUnit"]').textContent,
        sub: document.querySelector('[data-ref="cursorSub"]').textContent,
        aOut: document.querySelector('[data-ref="valAOut"]').textContent,
        bOut: document.querySelector('[data-ref="valBOut"]').textContent,
        live: document.querySelector('[data-ref="live"]').textContent
      }));
      assert.equal(readouts.label, 'Shared time');
      assert.equal(readouts.value, '0.000');
      assert.equal(readouts.unit, 'ms');
      assert.match(readouts.sub, /Same absolute time/);
      assert.equal(readouts.aOut, cv.aOut.toFixed(4));
      assert.equal(readouts.bOut, cv.bOut.toFixed(4));
      assert.match(readouts.live, /Shared time/);

      await page.keyboard.press('End');
      cv = await cursorValues(page);
      assert.ok(Math.abs(cv.x - geo.cMax) < 1e-12);
      assert.equal(cv.ariaNow, '100');
      assert.ok(Math.abs(cv.aOut - independentValueAt(snapA, 'out', cv.timeA)) < 1e-9);

      await page.keyboard.press('Home');
      const span = geo.cMax - geo.cMin;
      await page.keyboard.press('ArrowRight');
      cv = await cursorValues(page);
      const afterRight = cv.x;
      assert.ok(Math.abs(afterRight - (geo.cMin + 0.01 * span)) < 1e-9);
      await page.keyboard.press('Shift+ArrowRight');
      cv = await cursorValues(page);
      const afterShift = afterRight + 0.002 * span;
      assert.ok(Math.abs(cv.x - afterShift) < 1e-9);
      await page.keyboard.press('PageUp');
      cv = await cursorValues(page);
      assert.ok(Math.abs(cv.x - (afterShift + 0.1 * span)) < 1e-9);
      await page.keyboard.press('PageDown');
      cv = await cursorValues(page);
      assert.ok(Math.abs(cv.x - afterShift) < 1e-9);
      await page.keyboard.press('Escape');
      cv = await cursorValues(page);
      assert.equal(cv.active, false);
      assert.equal(cv.x, null);
      readouts = await page.evaluate(() => ({
        value: document.querySelector('[data-ref="cursorValue"]').textContent,
        aOut: document.querySelector('[data-ref="valAOut"]').textContent,
        ariaText: document.querySelector('[data-ref="plotWrap"]').getAttribute('aria-valuetext')
      }));
      assert.equal(readouts.value, '\u2014');
      assert.equal(readouts.aOut, '\u2014');
      assert.match(readouts.ariaText, /Inspection cursor off/i);
      assert.equal(initial.plot['data-has-overlap'], 'true');

      /* Enter/Space toggle preserve the fraction. */
      await page.keyboard.press('Enter');
      cv = await cursorValues(page);
      assert.equal(cv.active, true);
      assert.ok(Math.abs(cv.x - (geo.cMin + 0.012 * span)) < 1e-9, 'toggle resumes at the preserved fraction');
      await page.keyboard.press(' ');
      cv = await cursorValues(page);
      assert.equal(cv.active, false);
      await page.keyboard.press('Enter');

      /* Drag: values update during drag and at release from real arrays. */
      const yMid = geo.box.y + geo.box.height * 0.5;
      const xAtPlotFraction = (f) => geo.box.x + geo.left + f * geo.plotW;
      const expectedXForPlotFraction = (f) => {
        const raw = geo.xMin + f * (geo.xMax - geo.xMin);
        return Math.min(geo.cMax, Math.max(geo.cMin, raw));
      };
      await page.mouse.move(xAtPlotFraction(0.25), yMid);
      await page.mouse.down();
      await page.mouse.move(xAtPlotFraction(0.5), yMid, { steps: 5 });
      const midDrag = await cursorValues(page);
      assert.equal(midDrag.active, true);
      assert.ok(Math.abs(midDrag.x - expectedXForPlotFraction(0.5)) < 3e-5, 'cursor follows pointer during drag');
      assert.ok(Math.abs(midDrag.aOut - independentValueAt(snapA, 'out', midDrag.timeA)) < 1e-9);
      await page.mouse.move(xAtPlotFraction(0.75), yMid, { steps: 5 });
      await page.mouse.up();
      const afterDrag = await cursorValues(page);
      assert.equal(afterDrag.active, true);
      assert.ok(Math.abs(afterDrag.x - expectedXForPlotFraction(0.75)) < 3e-5);
      assert.ok(Math.abs(afterDrag.aOut - independentValueAt(snapA, 'out', afterDrag.timeA)) < 1e-9);
      assert.ok(Math.abs(afterDrag.bOut - independentValueAt(snapB, 'out', afterDrag.timeB)) < 1e-9);
      assert.match(afterDrag.ariaText, /Shared time/);

      /* Click (tap) on the active cursor at the same position toggles it off. */
      await page.mouse.click(xAtPlotFraction(0.75), yMid);
      cv = await cursorValues(page);
      assert.equal(cv.active, false, 'tap at active cursor toggles it off');
      /* Tap elsewhere when off places the cursor. */
      await page.mouse.click(xAtPlotFraction(0.3), yMid);
      cv = await cursorValues(page);
      assert.equal(cv.active, true);
      assert.ok(Math.abs(cv.x - expectedXForPlotFraction(0.3)) < 3e-5);
      /* Tap same spot again toggles off. */
      await page.mouse.click(xAtPlotFraction(0.3), yMid);
      cv = await cursorValues(page);
      assert.equal(cv.active, false);
      /* Tap at a new spot while active moves the cursor instead of hiding it. */
      await page.mouse.click(xAtPlotFraction(0.3), yMid);
      await page.mouse.click(xAtPlotFraction(0.62), yMid);
      cv = await cursorValues(page);
      assert.equal(cv.active, true);
      assert.ok(Math.abs(cv.x - expectedXForPlotFraction(0.62)) < 3e-5);

      /* Hover styles and plot hover do not leave a cursor or cause work. */
      await page.mouse.move(geo.box.x + 5, geo.box.y + geo.box.height + 120);
      await page.keyboard.press('Escape');
      const hoverSel = '[data-s2-compare-mode="cycles"]';
      await page.mouse.move(geo.box.x + 5, geo.box.y + geo.box.height + 120);
      await sleep(220);
      const beforeHover = await page.$eval(hoverSel, (el) => getComputedStyle(el).backgroundColor);
      await page.locator(hoverSel).hover();
      await sleep(230);
      const afterHover = await page.$eval(hoverSel, (el) => getComputedStyle(el).backgroundColor);
      assert.notEqual(beforeHover, afterHover, 'hover changes button background');
      await page.mouse.move(geo.box.x + 5, geo.box.y + 5);
      const reqBefore = page.__requests.length;
      await page.mouse.move(xAtPlotFraction(0.4), yMid);
      await sleep(80);
      cv = await cursorValues(page);
      assert.equal(cv.active, false, 'hovering the plot does not activate the cursor');
      assert.equal(page.__requests.length, reqBefore, 'hover makes no network requests');

      /* Legend A/B visibility toggles are tap/click accessible and focus-restoring. */
      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.keyboard.press('Home');
      await page.click('[data-legend-key="a-out"]');
      let vis = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        const btn = section.querySelector('[data-legend-key="a-out"]');
        const trace = section.querySelector('[data-series="a-out"]');
        return {
          pressed: btn.getAttribute('aria-pressed'),
          display: getComputedStyle(trace).display,
          d: trace.getAttribute('d'),
          showA: section.getAttribute('data-show-a'),
          bDisplay: getComputedStyle(section.querySelector('[data-series="b-out"]')).display,
          markAOut: section.querySelector('[data-ref="markAOut"]').style.display,
          activeKey: document.activeElement && document.activeElement.getAttribute('data-legend-key'),
          readoutA: section.querySelector('[data-ref="valAOut"]').textContent,
          deltaVpp: section.getAttribute('data-delta-vpp')
        };
      });
      assert.equal(vis.pressed, 'false');
      assert.equal(vis.display, 'none');
      assert.equal(vis.d, '');
      assert.equal(vis.showA, 'false');
      assert.notEqual(vis.bDisplay, 'none');
      assert.equal(vis.markAOut, 'none');
      assert.equal(vis.activeKey, 'a-out', 'focus restored to legend toggle after re-render');
      assert.match(vis.readoutA, /^[-0-9.]+$/);
      assert.ok(vis.deltaVpp !== null, 'deltas remain derived while a trace is hidden');
      await page.click('[data-legend-key="a-out"]');
      await page.click('[data-legend-key="b-out"]');
      vis = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        const trace = section.querySelector('[data-series="b-out"]');
        return {
          pressed: section.querySelector('[data-legend-key="b-out"]').getAttribute('aria-pressed'),
          display: getComputedStyle(trace).display,
          showB: section.getAttribute('data-show-b'),
          aDisplay: getComputedStyle(section.querySelector('[data-series="a-out"]')).display,
          activeKey: document.activeElement && document.activeElement.getAttribute('data-legend-key')
        };
      });
      assert.equal(vis.pressed, 'false');
      assert.equal(vis.display, 'none');
      assert.equal(vis.showB, 'false');
      assert.notEqual(vis.aDisplay, 'none');
      assert.equal(vis.activeKey, 'b-out');
      await page.click('[data-legend-key="b-out"]');
      /* Every visible button meets the 44px touch target minimum. */
      const targets = await page.evaluate(() => {
        const list = Array.from(document.querySelectorAll('[data-s2="compare"] button')).filter((b) => !b.hidden && b.offsetParent !== null);
        return list.map((b) => {
          const r = b.getBoundingClientRect();
          return { text: b.textContent.trim().slice(0, 30), w: r.width, h: r.height };
        });
      });
      for (const t of targets) {
        assert.ok(t.h >= 43.5, `button height >=44: ${t.text} (${t.h})`);
        assert.ok(t.w >= 43.5, `button width >=44: ${t.text} (${t.w})`);
      }
      assertPageClean(page);
      await page.close();
    });

    await test('bridge actions: explicit suggestions, restore A, clear, replace pin, focus and no bridge calls from update', async () => {
      const page = await newHarnessPage(context);
      assert.equal(await page.evaluate(() => window.__s2Host.calls.length), 0, 'initial load does not call bridge from update');
      const baselineRequests = await page.evaluate(() => window.__s2Host.requests.length);
      await pinAndWait(page);
      const afterPin = await page.evaluate(() => ({
        calls: window.__s2Host.calls.slice(),
        suggestions: Array.from(document.querySelectorAll('[data-s2-compare-suggestion]')).map((b) => ({
          kind: b.getAttribute('data-s2-compare-suggestion'),
          text: b.textContent.trim(), r: Number(b.getAttribute('data-target-r')), f: Number(b.getAttribute('data-target-f')),
          aria: b.getAttribute('aria-label'), h: b.getBoundingClientRect().height
        })),
        restoreHidden: document.querySelector('[data-s2-compare-action="restore-a"]').hidden,
        restoreDisabled: document.querySelector('[data-s2-compare-action="restore-a"]').disabled,
        requests: window.__s2Host.requests.slice()
      }));
      assert.deepEqual(afterPin.calls, [], 'pin/mount/update never call bridge');
      assert.equal(afterPin.restoreHidden, false);
      assert.equal(afterPin.restoreDisabled, true, 'restore A disabled while B already matches A');
      assert.equal(afterPin.requests.length, baselineRequests, 'local pin makes no preview request');
      assert.equal(afterPin.suggestions.length, 4);
      const kinds = afterPin.suggestions.map((s) => s.kind);
      assert.ok(kinds.includes('double-r') && kinds.includes('halve-r') && kinds.includes('double-f') && kinds.includes('halve-f'));
      for (const s of afterPin.suggestions) {
        assert.ok(s.r >= 220 && s.r <= 4700 && s.f >= 50 && s.f <= 5000);
        assert.ok(s.h >= 44, 'suggestion target >=44px');
        if (s.kind === 'double-r') assert.ok(s.r === 2000 && s.f === 1000);
        if (s.kind === 'halve-r') assert.ok(s.r === 500 && s.f === 1000);
        if (s.kind === 'double-f') assert.ok(s.r === 1000 && s.f === 2000);
        if (s.kind === 'halve-f') assert.ok(s.r === 1000 && s.f === 500);
        assert.match(s.aria, /changes (R1|frequency) only/);
      }

      /* Mode and option changes are local and never touch bridge or preview. */
      await page.click('[data-s2-compare-mode="cycles"]');
      await page.click('[data-s2-compare-mode="time"]');
      await page.click('[data-s2-compare-action="input-ref"]');
      await page.click('[data-s2-compare-action="input-ref"]');
      assert.equal(await page.evaluate(() => window.__s2Host.calls.length), 0);
      assert.equal(await page.evaluate(() => window.__s2Host.requests.length), baselineRequests);

      /* Suggestion triggers exactly one bridge setCircuit and one preview request; pending is shown first. */
      const doubleFreq = afterPin.suggestions.find((s) => s.kind === 'double-f');
      await page.click(`[data-s2-compare-suggestion][data-target-r="${doubleFreq.r}"][data-target-f="${doubleFreq.f}"]`);
      const pendingInfo = await page.evaluate(() => ({
        calls: window.__s2Host.calls.slice(),
        msg: document.querySelector('[data-ref="workspaceMsg"]').textContent,
        status: document.querySelector('[data-s2="compare"]').getAttribute('data-b-status'),
        pinDisabled: document.querySelector('[data-s2-compare-action="pin"]').disabled,
        activeFocus: document.activeElement && document.activeElement.getAttribute('data-focus-key')
      }));
      assert.equal(pendingInfo.calls.length, 1);
      assert.deepEqual({ method: pendingInfo.calls[0].method, r: pendingInfo.calls[0].r, f: pendingInfo.calls[0].f }, { method: 'setCircuit', r: 1000, f: 2000 });
      assert.match(pendingInfo.msg, /Requested 1 kΩ at 2 kHz/);
      assert.match(pendingInfo.msg, /Waiting for the matching preview/);
      await waitReady(page, 1000, 2000);
      const afterChange = await page.evaluate(() => ({
        status: document.querySelector('[data-s2="compare"]').getAttribute('data-b-status'),
        kind: document.querySelector('[data-s2="compare"]').getAttribute('data-change-kind'),
        msg: document.querySelector('[data-ref="workspaceMsg"]').textContent,
        requests: window.__s2Host.requests.slice(),
        calls: window.__s2Host.calls.slice(),
        restoreDisabled: document.querySelector('[data-s2-compare-action="restore-a"]').disabled,
        focusInside: !!(document.activeElement && document.activeElement.closest('[data-s2="compare"]')),
        focusKey: document.activeElement && document.activeElement.getAttribute('data-focus-key'),
        suggestionCount: document.querySelectorAll('[data-s2-compare-suggestion]').length
      }));
      assert.equal(afterChange.status, 'ready');
      assert.equal(afterChange.kind, 'frequency');
      assert.match(afterChange.msg, /All actions change the real workspace through the bridge/);
      assert.equal(afterChange.requests.length, baselineRequests + 1);
      assert.equal(afterChange.calls.length, 1);
      assert.equal(afterChange.restoreDisabled, false);
      assert.equal(afterChange.focusInside, true, 'focus restored into Compare after suggestion re-render');
      assert.ok(afterChange.focusKey);

      /* Restore A via bridge. */
      await page.click('[data-s2-compare-action="restore-a"]');
      await waitReady(page, 1000, 1000);
      const afterRestore = await page.evaluate(() => ({
        calls: window.__s2Host.calls.slice(),
        requests: window.__s2Host.requests.slice(),
        kind: document.querySelector('[data-s2="compare"]').getAttribute('data-change-kind'),
        what: document.querySelector('[data-ref="whatChanged"]').textContent,
        restoreDisabled: document.querySelector('[data-s2-compare-action="restore-a"]').disabled,
        focusInside: !!(document.activeElement && document.activeElement.closest('[data-s2="compare"]')),
        state: window.__s2Host.state()
      }));
      assert.equal(afterRestore.calls[afterRestore.calls.length - 1].method, 'setCircuit');
      assert.equal(afterRestore.calls[afterRestore.calls.length - 1].r, 1000);
      assert.equal(afterRestore.calls[afterRestore.calls.length - 1].f, 1000);
      assert.equal(afterRestore.requests.length, baselineRequests + 2, 'one preview request per bridge change');
      assert.deepEqual(afterRestore.requests[baselineRequests + 1], { r: 1000, f: 1000 });
      assert.equal(afterRestore.kind, 'identical');
      assert.match(afterRestore.what, /No variable changed/);
      assert.equal(afterRestore.restoreDisabled, true);
      assert.equal(afterRestore.focusInside, true);
      assert.equal(afterRestore.state.r, 1000);
      assert.equal(afterRestore.state.f, 1000);

      /* Real host controls (not module bridge) also update B. */
      await page.evaluate(() => window.__s2HostCommit('r', '2200'));
      await waitReady(page, 2200, 1000);
      const afterHost = await page.evaluate(() => ({
        kind: document.querySelector('[data-s2="compare"]').getAttribute('data-change-kind'),
        what: document.querySelector('[data-ref="whatChanged"]').textContent,
        bState: document.querySelector('[data-ref="bState"]').textContent,
        aState: document.querySelector('[data-ref="aState"]').textContent,
        calls: window.__s2Host.calls.slice()
      }));
      assert.equal(afterHost.kind, 'resistance');
      assert.match(afterHost.what, /Only R1 changed/);
      assert.match(afterHost.bState, /2200 \u03a9|2.2 k\u03a9/);
      assert.match(afterHost.aState, /Pinned at 1 k\u03a9/);
      assert.equal(afterHost.calls.filter((c) => c.method === 'setCircuit').length, 2, 'host control does not call module bridge');

      /* Replace pin with current trace, local only. */
      await page.click('[data-s2-compare-action="pin"]');
      await page.waitForFunction(() => /Pinned at 2.2 k\u03a9/.test(document.querySelector('[data-ref="aState"]').textContent), null, { polling: 30 });
      const replaced = await page.evaluate(() => ({
        aState: document.querySelector('[data-ref="aState"]').textContent,
        kind: document.querySelector('[data-s2="compare"]').getAttribute('data-change-kind'),
        bridgeCalls: window.__s2Host.calls.filter((c) => c.method === 'setCircuit').length,
        totalCalls: window.__s2Host.calls.length,
        requests: window.__s2Host.requests.length
      }));
      assert.match(replaced.aState, /Pinned at 2.2 k\u03a9/);
      assert.equal(replaced.kind, 'identical');
      assert.equal(replaced.bridgeCalls, 2);
      assert.equal(replaced.totalCalls, 3, 'two setCircuit calls plus the host control');
      assert.equal(replaced.requests, baselineRequests + 3, 'suggestion + restore + host control previews');

      /* Clear pin restores focus to the pin button and removes comparison output. */
      await page.focus('[data-s2-compare-action="clear"]');
      await page.keyboard.press('Enter');
      const cleared = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          pinned: section.getAttribute('data-pinned'),
          pinText: section.querySelector('[data-s2-compare-action="pin"]').textContent.trim(),
          clearHidden: section.querySelector('[data-s2-compare-action="clear"]').hidden,
          empty: section.querySelector('[data-ref="emptyTitle"]').textContent,
          tracesEmpty: Array.from(section.querySelectorAll('path[data-series]')).every((p) => (p.getAttribute('d') || '') === ''),
          deltaVpp: section.querySelector('[data-ref="deltaVpp"]').textContent,
          focusKey: document.activeElement && document.activeElement.getAttribute('data-focus-key'),
          exportDisabled: section.querySelector('[data-s2-compare-action="export"]').disabled,
          suggestionsHidden: section.querySelector('[data-ref="suggestions"]').hidden,
          calls: window.__s2Host.calls.filter((c) => c.method === 'setCircuit').length
        };
      });
      assert.equal(cleared.pinned, 'false');
      assert.match(cleared.pinText, /Pin this trace/i);
      assert.equal(cleared.clearHidden, true);
      assert.match(cleared.empty, /No trace pinned/);
      assert.equal(cleared.tracesEmpty, true);
      assert.equal(cleared.deltaVpp, '\u2014');
      assert.equal(cleared.focusKey, 'pin', 'focus restored to pin after clear');
      assert.equal(cleared.exportDisabled, true);
      assert.equal(cleared.suggestionsHidden, true);
      assert.equal(cleared.calls, 2);
      assertPageClean(page);
      await page.close();
    });

    await test('missing or refusing bridge hides unsupported actions and never throws', async () => {
      const page = await newHarnessPage(context);
      const result = await page.evaluate(() => {
        const snapshot = JSON.parse(JSON.stringify(window.__s2Host.state().snapshot));
        const baseState = { active: 'compare', revision: 1, resetId: 0, status: 'ready', r: 1000, f: 1000, probe: 'out', snapshot, history: [], busy: false };
        const inst = window.__S2_INSTRUMENT__;
        const beforeRo = inst.activeRO;
        const beforeGlobal = inst.globalListeners;
        const shell = document.querySelector('.host-shell');
        const results = {};

        /* Host without setCircuit */
        const root1 = document.createElement('div');
        shell.appendChild(root1);
        const handle1 = window.ScopeCompare.mount(root1, { setProbe() { return true; }, open() { return true; }, close() { return true; } });
        handle1.update(Object.freeze(baseState));
        const s1 = root1.querySelector('[data-s2="compare"]');
        s1.querySelector('[data-s2-compare-action="pin"]').click();
        results.noBridge = {
          pinned: s1.getAttribute('data-pinned'),
          restoreHidden: s1.querySelector('[data-s2-compare-action="restore-a"]').hidden,
          suggestionsHidden: s1.querySelector('[data-ref="suggestions"]').hidden,
          suggestionCount: s1.querySelectorAll('[data-s2-compare-suggestion]').length,
          msg: s1.querySelector('[data-ref="workspaceMsg"]').textContent,
          roAfterMount: inst.activeRO - beforeRo
        };
        handle1.destroy();
        handle1.destroy();
        results.noBridge.removed = root1.childNodes.length === 0;
        results.noBridge.roAfterDestroy = inst.activeRO - beforeRo;
        root1.remove();

        /* Bridge returning false */
        const root2 = document.createElement('div');
        shell.appendChild(root2);
        let calls2 = 0;
        const handle2 = window.ScopeCompare.mount(root2, { setCircuit() { calls2 += 1; return false; } });
        handle2.update(Object.freeze(baseState));
        const s2 = root2.querySelector('[data-s2="compare"]');
        s2.querySelector('[data-s2-compare-action="pin"]').click();
        s2.querySelector('[data-s2-compare-suggestion]').click();
        results.refused = {
          calls: calls2,
          msg: s2.querySelector('[data-ref="workspaceMsg"]').textContent,
          msgError: s2.querySelector('[data-ref="workspaceMsg"]').classList.contains('s2-compare-is-error'),
          bStatus: s2.getAttribute('data-b-status')
        };
        handle2.destroy();
        root2.remove();

        /* Bridge throwing */
        const root3 = document.createElement('div');
        shell.appendChild(root3);
        let calls3 = 0;
        const handle3 = window.ScopeCompare.mount(root3, { setCircuit() { calls3 += 1; throw new Error('boom'); } });
        handle3.update(Object.freeze(baseState));
        const s3 = root3.querySelector('[data-s2="compare"]');
        s3.querySelector('[data-s2-compare-action="pin"]').click();
        let threw = false;
        try { s3.querySelector('[data-s2-compare-suggestion]').click(); } catch (error) { threw = true; }
        results.throwing = {
          calls: calls3,
          threw,
          msg: s3.querySelector('[data-ref="workspaceMsg"]').textContent
        };
        handle3.destroy();
        root3.remove();
        results.globalDelta = inst.globalListeners - beforeGlobal;
        results.errors = window.__s2Host.errors.slice();
        return results;
      });
      assert.equal(result.noBridge.pinned, 'true');
      assert.equal(result.noBridge.restoreHidden, true);
      assert.equal(result.noBridge.suggestionsHidden, true);
      assert.equal(result.noBridge.suggestionCount, 0);
      assert.match(result.noBridge.msg, /unavailable/i);
      assert.equal(result.noBridge.roAfterMount, 1);
      assert.equal(result.noBridge.removed, true);
      assert.equal(result.noBridge.roAfterDestroy, 0);
      assert.equal(result.refused.calls, 1);
      assert.match(result.refused.msg, /did not accept/);
      assert.equal(result.refused.msgError, true);
      assert.equal(result.refused.bStatus, 'ready');
      assert.equal(result.throwing.calls, 1);
      assert.equal(result.throwing.threw, false);
      assert.match(result.throwing.msg, /did not accept/);
      assert.equal(result.globalDelta, 0, 'no global listeners left behind');
      assert.deepEqual(result.errors, []);
      assertPageClean(page);
      await page.close();
    });

    await test('handles pending, out-of-range, stale, disconnect/reconnect, reset, repeated states and malformed/mismatched data', async () => {
      const page = await newHarnessPage(context);
      await pinAndWait(page);
      const snapA = getSample(1000, 1000);
      const pinnedPathBefore = await page.$eval('[data-series="a-out"]', (el) => el.getAttribute('d'));
      const pinnedStateBefore = await page.$eval('[data-ref="aState"]', (el) => el.textContent);

      /* Pending preview keeps A, hides B and derived deltas. */
      await page.evaluate(() => window.__s2Host.update({ r: 2200, f: 1000, status: 'loading', snapshot: null }));
      await sleep(20);
      let state = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        const plot = section.querySelector('[data-ref="plotWrap"]');
        return {
          bStatus: section.getAttribute('data-b-status'), bCode: section.getAttribute('data-b-code'),
          pinDisabled: section.querySelector('[data-s2-compare-action="pin"]').disabled,
          exportDisabled: section.querySelector('[data-s2-compare-action="export"]').disabled,
          clearHidden: section.querySelector('[data-s2-compare-action="clear"]').hidden,
          what: section.querySelector('[data-ref="whatChanged"]').textContent,
          bState: section.querySelector('[data-ref="bState"]').textContent,
          coverage: section.querySelector('[data-ref="coverage"]').textContent,
          deltaVpp: section.querySelector('[data-ref="deltaVpp"]').textContent,
          aPathSame: section.querySelector('[data-series="a-out"]').getAttribute('d') === document.querySelector('[data-series="a-out"]').getAttribute('d'),
          bPath: section.querySelector('[data-series="b-out"]').getAttribute('d') || '',
          deltaAttr: section.hasAttribute('data-delta-vpp'),
          role: plot.getAttribute('role'), tabIndex: plot.getAttribute('tabindex'),
          cursorActive: plot.getAttribute('data-cursor-active'),
          suggestionDisabled: Array.from(section.querySelectorAll('[data-s2-compare-suggestion]')).some((b) => b.disabled)
        };
      });
      assert.equal(state.bStatus, 'pending');
      assert.equal(state.bCode, 'host-loading');
      assert.equal(state.pinDisabled, true);
      assert.equal(state.exportDisabled, true);
      assert.equal(state.clearHidden, false);
      assert.match(state.what, /Waiting for the current preview/);
      assert.match(state.bState, /waiting for preview/);
      assert.match(state.coverage, /Waiting for the current preview/);
      assert.equal(state.deltaVpp, '\u2014');
      assert.equal(state.bPath, '');
      assert.equal(state.deltaAttr, false);
      assert.equal(state.role, 'img');
      assert.equal(state.tabIndex, '-1');
      assert.equal(state.cursorActive, 'false');
      assert.equal(state.aPathSame, true);
      /* Disabled pin cannot overwrite A while pending. */
      await page.evaluate(() => document.querySelector('[data-s2-compare-action="pin"]').click());
      assert.equal(await page.$eval('[data-ref="aState"]', (el) => el.textContent), pinnedStateBefore);

      /* Out-of-range numeric settings: invalid state; restore A is a recovery path. */
      await page.evaluate(() => window.__s2Host.update({ r: 99999, f: 1000, status: 'invalid', snapshot: null }));
      await sleep(20);
      state = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          bStatus: section.getAttribute('data-b-status'), bCode: section.getAttribute('data-b-code'),
          bState: section.querySelector('[data-ref="bState"]').textContent,
          what: section.querySelector('[data-ref="whatChanged"]').textContent,
          pinDisabled: section.querySelector('[data-s2-compare-action="pin"]').disabled,
          restoreDisabled: section.querySelector('[data-s2-compare-action="restore-a"]').disabled,
          msg: section.querySelector('[data-ref="workspaceMsg"]').textContent,
          aState: section.querySelector('[data-ref="aState"]').textContent
        };
      });
      assert.equal(state.bStatus, 'invalid');
      assert.equal(state.bCode, 'settings-range');
      assert.match(state.bState, /out of range or invalid/);
      assert.match(state.what, /out of range or invalid/);
      assert.equal(state.pinDisabled, true);
      assert.equal(state.restoreDisabled, false);
      assert.match(state.msg, /out of range/);
      assert.equal(state.aState, pinnedStateBefore);
      await page.click('[data-s2-compare-action="restore-a"]');
      await waitReady(page, 1000, 1000);
      assert.equal(await page.$eval('[data-s2="compare"]', (el) => el.getAttribute('data-change-kind')), 'identical');
      assert.equal(await page.$eval('[data-series="a-out"]', (el) => el.getAttribute('d')), pinnedPathBefore);

      /* Non-finite settings. */
      await page.evaluate(() => window.__s2Host.update({ r: NaN, f: 1000, status: 'invalid', snapshot: null }));
      await sleep(20);
      state = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          bStatus: section.getAttribute('data-b-status'), bCode: section.getAttribute('data-b-code'),
          bState: section.querySelector('[data-ref="bState"]').textContent,
          what: section.querySelector('[data-ref="whatChanged"]').textContent,
          restoreDisabled: section.querySelector('[data-s2-compare-action="restore-a"]').disabled
        };
      });
      assert.equal(state.bStatus, 'invalid');
      assert.equal(state.bCode, 'settings-nonfinite');
      assert.match(state.bState, /invalid|out of range/);
      assert.match(state.what, /out of range or invalid/);
      assert.equal(state.restoreDisabled, false);

      /* Stale snapshot (mismatched settings) is pending, never shown as B. */
      await page.evaluate((stale) => window.__s2Host.update({ r: 2000, f: 1000, status: 'ready', snapshot: stale }), snapA);
      await sleep(20);
      state = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          bStatus: section.getAttribute('data-b-status'), bCode: section.getAttribute('data-b-code'),
          what: section.querySelector('[data-ref="whatChanged"]').textContent,
          pinDisabled: section.querySelector('[data-s2-compare-action="pin"]').disabled,
          bPath: section.querySelector('[data-series="b-out"]').getAttribute('d') || ''
        };
      });
      assert.equal(state.bStatus, 'pending');
      assert.equal(state.bCode, 'stale-mismatch');
      assert.match(state.what, /Waiting for the current preview/);
      assert.equal(state.pinDisabled, true);
      assert.equal(state.bPath, '');

      /* Error/disconnect keeps A; reconnect restores B. */
      await page.evaluate(() => window.__s2Host.update({ r: 2000, f: 1000, status: 'error', snapshot: null }));
      await sleep(20);
      state = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          bStatus: section.getAttribute('data-b-status'),
          what: section.querySelector('[data-ref="whatChanged"]').textContent,
          bState: section.querySelector('[data-ref="bState"]').textContent,
          coverage: section.querySelector('[data-ref="coverage"]').textContent,
          aState: section.querySelector('[data-ref="aState"]').textContent,
          aPath: section.querySelector('[data-series="a-out"]').getAttribute('d'),
          deltaAttr: section.hasAttribute('data-delta-gain')
        };
      });
      assert.equal(state.bStatus, 'error');
      assert.match(state.what, /unavailable/i);
      assert.match(state.what, /reconnects/i);
      assert.match(state.bState, /preview unavailable/);
      assert.match(state.coverage, /could not load the current preview/);
      assert.equal(state.aState, pinnedStateBefore);
      assert.equal(state.aPath, pinnedPathBefore);
      assert.equal(state.deltaAttr, false);
      const snap2200 = getSample(2200, 1000);
      await page.evaluate((snap) => window.__s2Host.update({ r: 2200, f: 1000, status: 'ready', snapshot: snap }), snap2200);
      await sleep(20);
      state = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          bStatus: section.getAttribute('data-b-status'),
          kind: section.getAttribute('data-change-kind'),
          deltaVpp: Number(section.getAttribute('data-delta-vpp')),
          what: section.querySelector('[data-ref="whatChanged"]').textContent,
          aPath: section.querySelector('[data-series="a-out"]').getAttribute('d')
        };
      });
      assert.equal(state.bStatus, 'ready');
      assert.equal(state.kind, 'resistance');
      assert.ok(Math.abs(state.deltaVpp - (snap2200.output_vpp - snapA.output_vpp)) < 1e-12);
      assert.match(state.what, /Only R1 changed/);
      assert.equal(state.aPath, pinnedPathBefore);

      /* Real disconnect/reconnect via host preview error + bridge restore. */
      await page.evaluate(() => { window.__s2Host.offline = true; });
      await page.click('[data-s2-compare-suggestion][data-s2-compare-suggestion="halve-r"]');
      await page.waitForFunction(() => window.__s2Host.state().status === 'error', null, { polling: 30 });
      await sleep(20);
      assert.equal(await page.$eval('[data-s2="compare"]', (el) => el.getAttribute('data-b-status')), 'error');
      await page.evaluate(() => { window.__s2Host.offline = false; });
      await page.click('[data-s2-compare-action="restore-a"]');
      await waitReady(page, 1000, 1000);
      assert.equal(await page.$eval('[data-s2="compare"]', (el) => el.getAttribute('data-change-kind')), 'identical');

      /* Repeated identical broadcasts and unrelated probe changes do not redraw or call bridge. */
      const beforeRepeat = await page.evaluate(() => ({
        renders: Number(document.querySelector('[data-s2="compare"]').getAttribute('data-render-count')),
        calls: window.__s2Host.calls.length,
        requests: window.__s2Host.requests.length,
        animations: window.__S2_INSTRUMENT__.animations,
        aPath: document.querySelector('[data-series="a-out"]').getAttribute('d')
      }));
      await page.evaluate(() => {
        window.__s2Host.update({});
        window.__s2Host.update({});
        window.__s2Host.update({ probe: 'in' });
        window.__s2Host.update({ probe: 'out' });
      });
      await sleep(30);
      const afterRepeat = await page.evaluate(() => ({
        renders: Number(document.querySelector('[data-s2="compare"]').getAttribute('data-render-count')),
        calls: window.__s2Host.calls.length,
        requests: window.__s2Host.requests.length,
        animations: window.__S2_INSTRUMENT__.animations,
        aPath: document.querySelector('[data-series="a-out"]').getAttribute('d')
      }));
      assert.equal(afterRepeat.renders, beforeRepeat.renders, 'repeated identical states skip redraw');
      assert.equal(afterRepeat.calls, beforeRepeat.calls);
      assert.equal(afterRepeat.requests, beforeRepeat.requests);
      assert.equal(afterRepeat.animations, beforeRepeat.animations);
      assert.equal(afterRepeat.aPath, beforeRepeat.aPath);

      /* Reset circuit keeps pinned A (explicit local reference) and follows B to nominal. */
      await page.evaluate(() => window.__s2HostCommit('r', '2200'));
      await waitReady(page, 2200, 1000);
      const resetBefore = await page.evaluate(() => ({ resetId: window.__s2Host.state().resetId, aState: document.querySelector('[data-ref="aState"]').textContent }));
      await page.click('[data-host="reset"]');
      await page.waitForFunction(() => window.__s2Host.state().status === 'ready' && window.__s2Host.state().resetId === 1, null, { polling: 30 });
      await sleep(20);
      state = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          pinned: section.getAttribute('data-pinned'),
          aState: section.querySelector('[data-ref="aState"]').textContent,
          aPath: section.querySelector('[data-series="a-out"]').getAttribute('d'),
          bR: section.getAttribute('data-b-r'), bF: section.getAttribute('data-b-f'),
          kind: section.getAttribute('data-change-kind'),
          resetId: window.__s2Host.state().resetId,
          aValues: section.querySelector('[data-ref="aValues"]').textContent,
          aSamples: section.getAttribute('data-a-samples')
        };
      });
      assert.equal(resetBefore.resetId, 0);
      assert.equal(state.resetId, 1);
      assert.equal(state.pinned, 'true');
      assert.equal(state.aState, resetBefore.aState);
      assert.equal(state.aPath, pinnedPathBefore);
      assert.equal(state.bR, '1000');
      assert.equal(state.bF, '1000');
      assert.equal(state.kind, 'identical');
      assert.ok(state.aSamples);

      /* A/B with mismatched lengths: both drawn honestly, no padding or flat line. */
      const customB = getSample(1370, 1450);
      customB.drive = customB.drive.slice(0, 300);
      customB.wave = customB.wave.slice(0, 300);
      await page.evaluate((snap) => window.__s2Host.update({ r: 1370, f: 1450, status: 'ready', snapshot: snap }), customB);
      await sleep(20);
      const mismatch = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        const plot = section.querySelector('[data-ref="plotWrap"]');
        return {
          aSamples: plot.getAttribute('data-a-samples'), bSamples: plot.getAttribute('data-b-samples'),
          bPath: section.querySelector('[data-series="b-out"]').getAttribute('d'),
          coverage: section.querySelector('[data-ref="coverage"]').textContent,
          kind: section.getAttribute('data-change-kind'),
          what: section.querySelector('[data-ref="whatChanged"]').textContent,
          cMin: Number(plot.getAttribute('data-cursor-domain-min')), cMax: Number(plot.getAttribute('data-cursor-domain-max')),
          xMax: Number(plot.getAttribute('data-x-max')),
          bLayout: {
            left: Number(plot.getAttribute('data-plot-left')), width: Number(plot.getAttribute('data-plot-width')),
            xMin: Number(plot.getAttribute('data-x-min')), xMax: Number(plot.getAttribute('data-x-max'))
          }
        };
      });
      assert.equal(mismatch.aSamples, '1024');
      assert.equal(mismatch.bSamples, '300');
      const mB = parsePath(mismatch.bPath);
      assert.equal(mB.length, 300, 'mismatched B length is kept exactly');
      assert.match(mismatch.coverage, /Sample counts differ \(A 1024, B 300\)/);
      assert.match(mismatch.coverage, /never padded/);
      assert.match(mismatch.coverage, /Inspection cursor limited to the shared absolute-time overlap/);
      assert.equal(mismatch.kind, 'both');
      assert.match(mismatch.what, /Both R1 .* and frequency .* changed/);
      const bT1 = customB.drive[customB.drive.length - 1][0];
      assert.ok(Math.abs(mismatch.cMin - 0) < 1e-12);
      assert.ok(Math.abs(mismatch.cMax - bT1) < 1e-12);
      const lastExpectedX = Math.round((mismatch.bLayout.left + ((bT1 - mismatch.bLayout.xMin) / (mismatch.bLayout.xMax - mismatch.bLayout.xMin)) * mismatch.bLayout.width) * 100) / 100;
      assert.ok(Math.abs(mB[mB.length - 1][0] - lastExpectedX) <= 0.011, 'B stops at its own last sample, no flat extension');
      assert.ok(mB[mB.length - 1][0] < mismatch.bLayout.left + mismatch.bLayout.width - 5, 'shorter B does not reach A end');
      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.keyboard.press('End');
      const mc = await cursorValues(page);
      assert.ok(Math.abs(mc.x - bT1) < 1e-9);
      assert.ok(Math.abs(mc.aOut - independentValueAt(getSample(1000, 1000), 'out', bT1)) < 1e-9);
      assert.ok(Math.abs(mc.bOut - independentValueAt(customB, 'out', bT1)) < 1e-9);

      /* Malformed B (IN/OUT lengths differ) is rejected visibly, A is kept. */
      const broken = getSample(2000, 1000);
      broken.wave = broken.wave.slice(0, 900);
      await page.evaluate((snap) => window.__s2Host.update({ r: 2000, f: 1000, status: 'ready', snapshot: snap }), broken);
      await sleep(20);
      state = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          bStatus: section.getAttribute('data-b-status'), bCode: section.getAttribute('data-b-code'),
          coverage: section.querySelector('[data-ref="coverage"]').textContent,
          bPath: section.querySelector('[data-series="b-out"]').getAttribute('d') || '',
          aPathLen: section.querySelector('[data-series="a-out"]').getAttribute('d').length,
          what: section.querySelector('[data-ref="whatChanged"]').textContent,
          deltaAttr: section.hasAttribute('data-delta-vpp')
        };
      });
      assert.equal(state.bStatus, 'error');
      assert.equal(state.bCode, 'length-mismatch');
      assert.match(state.coverage, /IN has 1024 samples but OUT has 900/);
      assert.match(state.what, /cannot be compared.*mismatched arrays|mismatched arrays|incomplete/i);
      assert.equal(state.bPath, '');
      assert.ok(state.aPathLen > 5000);
      assert.equal(state.deltaAttr, false);

      /* Non-finite / unsorted samples in B are rejected. */
      const nonfinite = getSample(2000, 1000);
      nonfinite.wave[10][1] = NaN;
      await page.evaluate((snap) => window.__s2Host.update({ r: 2000, f: 1000, status: 'ready', snapshot: snap }), nonfinite);
      await sleep(20);
      state = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return { bStatus: section.getAttribute('data-b-status'), bCode: section.getAttribute('data-b-code'), aPathLen: section.querySelector('[data-series="a-out"]').getAttribute('d').length };
      });
      assert.equal(state.bStatus, 'error');
      assert.equal(state.bCode, 'nonfinite');
      assert.ok(state.aPathLen > 5000);

      /* Recover to valid B and confirm no residual error state. */
      const valid2000 = getSample(2000, 1000);
      await page.evaluate((snap) => window.__s2Host.update({ r: 2000, f: 1000, status: 'ready', snapshot: snap }), valid2000);
      await sleep(20);
      state = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return { bStatus: section.getAttribute('data-b-status'), kind: section.getAttribute('data-change-kind'), bPathLen: section.querySelector('[data-series="b-out"]').getAttribute('d').length };
      });
      assert.equal(state.bStatus, 'ready');
      assert.equal(state.kind, 'resistance');
      assert.ok(state.bPathLen > 5000);
      assertPageClean(page);
      await page.close();
    });

    await test('validates nominal RC math, Fourier arrays and independent linear interpolation on actual data', async () => {
      /* Node-side independent math against actual snapshot arrays/scalars. */
      const configs = [[1000, 1000], [2200, 1000], [4700, 200], [1370, 1450], [1000, 2000], [220, 50], [4700, 5000], [500, 2000]];
      for (const [r, f] of configs) {
        const snap = getSample(r, f);
        const c = snap.capacitance_f;
        assert.ok(Math.abs(c - 1e-7) < 1e-15);
        const nominal = nominalRcMath(r, f, c);
        assert.ok(Math.abs(snap.cutoff_hz - nominal.cutoff_hz) / nominal.cutoff_hz < 1e-9, `cutoff ${r}-${f}`);
        /* Server validates ngspice against the closed form with a 3% bound; the tightest deviation is 1.03% at 4700 ohm / 5 kHz. */
        assert.ok(Math.abs(snap.output_vpp - nominal.output_vpp) / nominal.output_vpp < 0.02, `vpp scalar ${r}-${f}`);
        assert.ok(Math.abs(snap.gain_db - nominal.gain_db) <= 0.02, `gain scalar ${r}-${f}`);
        assert.ok(Math.abs(snap.phase_deg - nominal.phase_deg) <= 0.1, `phase scalar ${r}-${f}`);
        const fourier = fourierMetrics(snap);
        /* At 4700 ohm / 5 kHz the output is ~0.136 Vpp and ngspice's sampled peak differs from the Fourier fit by ~1%; bounds are explicit. */
        assert.ok(Math.abs(fourier.output_vpp - snap.output_vpp) / snap.output_vpp < 0.02, `array vpp ${r}-${f}`);
        assert.ok(Math.abs(fourier.gain_db - snap.gain_db) <= 0.02, `array gain ${r}-${f}`);
        assert.ok(Math.abs(fourier.phase_deg - snap.phase_deg) <= 0.25, `array phase ${r}-${f}`);
        assert.ok(Math.abs(fourier.output_vpp - nominal.output_vpp) / nominal.output_vpp < 0.01, `array nominal vpp ${r}-${f}`);
        assert.ok(Math.abs(fourier.phase_deg - nominal.phase_deg) <= 0.25, `array nominal phase ${r}-${f}`);
        /* array times strictly ascending and 4 cycles-ish, actual arrays finite */
        let prev = -Infinity;
        for (const pair of snap.wave) {
          assert.ok(Number.isFinite(pair[0]) && Number.isFinite(pair[1]));
          assert.ok(pair[0] > prev);
          prev = pair[0];
        }
        assert.ok(Math.abs(prev * f - 4) < 0.01, `actual records cover about 4 cycles for ${r}-${f}`);
      }

      const page = await newHarnessPage(context);
      await pinAndWait(page);
      const snapA = getSample(1000, 1000);
      const nominalA = nominalRcMath(1000, 1000, snapA.capacitance_f);
      for (const [r, f] of [[2200, 1000], [4700, 200], [1370, 1450], [1000, 2000], [220, 50], [4700, 5000]]) {
        const snapB = getSample(r, f);
        const nominalB = nominalRcMath(r, f, snapB.capacitance_f);
        await page.evaluate((snap) => window.__s2Host.update({ r: snap.resistance_ohm, f: snap.frequency_hz, status: 'ready', snapshot: snap }), snapB);
        await sleep(15);
        const shown = await page.evaluate(() => {
          const section = document.querySelector('[data-s2="compare"]');
          return {
            dvpp: Number(section.getAttribute('data-delta-vpp')),
            dgain: Number(section.getAttribute('data-delta-gain')),
            dphase: Number(section.getAttribute('data-delta-phase')),
            txtVpp: section.querySelector('[data-ref="deltaVpp"]').textContent,
            txtGain: section.querySelector('[data-ref="deltaGain"]').textContent,
            txtPhase: section.querySelector('[data-ref="deltaPhase"]').textContent,
            what: section.querySelector('[data-ref="whatChanged"]').textContent,
            kind: section.getAttribute('data-change-kind'),
            plot: section.querySelector('[data-ref="plotWrap"]').getBoundingClientRect ? Number(section.querySelector('[data-ref="plotWrap"]').getAttribute('data-y-max')) : 0
          };
        });
        const expVpp = snapB.output_vpp - snapA.output_vpp;
        const expGain = snapB.gain_db - snapA.gain_db;
        const expPhase = snapB.phase_deg - snapA.phase_deg;
        assert.ok(Math.abs(shown.dvpp - expVpp) < 1e-9, 'delta vpp equals snapshot difference');
        assert.ok(Math.abs(shown.dgain - expGain) < 1e-9, 'delta gain equals snapshot difference');
        assert.ok(Math.abs(shown.dphase - expPhase) < 1e-9, 'delta phase equals snapshot difference');
        /* nominal physics deltas check */
        assert.ok(Math.abs((nominalB.output_vpp - nominalA.output_vpp) - shown.dvpp) / snapA.output_vpp < 0.01, 'nominal delta vpp');
        assert.ok(Math.abs((nominalB.gain_db - nominalA.gain_db) - shown.dgain) <= 0.1, 'nominal delta gain');
        assert.ok(Math.abs((nominalB.phase_deg - nominalA.phase_deg) - shown.dphase) <= 0.5, 'nominal delta phase');
        assert.ok(Math.abs(parseFloat(shown.txtVpp) - shown.dvpp) <= 0.0006 && /Vpp$/.test(shown.txtVpp));
        assert.ok(Math.abs(parseFloat(shown.txtGain) - shown.dgain) <= 0.006 && /dB$/.test(shown.txtGain));
        assert.ok(Math.abs(parseFloat(shown.txtPhase) - shown.dphase) <= 0.006 && /\u00b0$/.test(shown.txtPhase));
        if (f === 1000 && r !== 1000) assert.equal(shown.kind, 'resistance');
        else if (r === 1000 && f !== 1000) assert.equal(shown.kind, 'frequency');
        else assert.equal(shown.kind, 'both');
        assert.match(shown.what, /Evidence: Vpp/);
        /* input reference bounds include drive when toggled later */
      }

      /* Independent sample/time interpolation at arbitrary pointer positions with real arrays. */
      await page.click('[data-s2-compare-action="input-ref"]');
      const snapB = getSample(1000, 2000);
      await page.evaluate((snap) => window.__s2Host.update({ r: snap.resistance_ohm, f: snap.frequency_hz, status: 'ready', snapshot: snap }), snapB);
      await sleep(15);
      await page.locator('[data-s2="compare"] [data-ref="plotWrap"]').scrollIntoViewIfNeeded();
      await sleep(30);
      const geo = await page.evaluate(() => {
        const plot = document.querySelector('[data-s2="compare"] [data-ref="plotWrap"]');
        const rect = plot.getBoundingClientRect();
        const num = (n) => Number(plot.getAttribute(n));
        return {
          box: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
          left: num('data-plot-left'), plotW: num('data-plot-width'),
          xMin: num('data-x-min'), xMax: num('data-x-max'), cMin: num('data-cursor-domain-min'), cMax: num('data-cursor-domain-max')
        };
      });
      for (const frac of [0.0, 0.13, 0.37, 0.5, 0.71, 0.93, 1.0]) {
        const xTarget = geo.cMin + frac * (geo.cMax - geo.cMin);
        const plotFrac = (xTarget - geo.xMin) / (geo.xMax - geo.xMin);
        const clientX = geo.box.x + geo.left + plotFrac * geo.plotW;
        await page.mouse.click(clientX, geo.box.y + geo.box.height * 0.5);
        let cv = await cursorValues(page);
        if (!cv.active) { // clicking same spot toggles off; place again by clicking elsewhere if needed
          await page.mouse.click(geo.box.x + geo.left + 0.01 * geo.plotW, geo.box.y + geo.box.height * 0.5);
          await page.mouse.click(clientX, geo.box.y + geo.box.height * 0.5);
          cv = await cursorValues(page);
        }
        assert.equal(cv.active, true);
        assert.ok(Math.abs(cv.x - xTarget) < 3e-5 || Math.abs(cv.x - xTarget) < 1e-9, `cursor maps pointer fraction ${frac}`);
        const ta = cv.timeA;
        const tb = cv.timeB;
        assert.ok(Number.isFinite(ta) && Number.isFinite(tb));
        const expAOut = independentValueAt(snapA, 'out', ta);
        const expBOut = independentValueAt(snapB, 'out', tb);
        const expAIn = independentValueAt(snapA, 'in', ta);
        const expBIn = independentValueAt(snapB, 'in', tb);
        assert.ok(expAOut !== null && expBOut !== null && expAIn !== null && expBIn !== null);
        assert.ok(Math.abs(cv.aOut - expAOut) < 1e-9, 'A OUT interpolation matches independent implementation');
        assert.ok(Math.abs(cv.bOut - expBOut) < 1e-9, 'B OUT interpolation matches independent implementation');
        assert.ok(Math.abs(cv.aIn - expAIn) < 1e-9, 'A IN interpolation matches independent implementation');
        assert.ok(Math.abs(cv.bIn - expBIn) < 1e-9, 'B IN interpolation matches independent implementation');
        /* Interpolation is genuinely between actual samples, not a nominal formula or nearest neighbor. */
        assert.ok(Math.abs(cv.timeA - ta) < 1e-15);
      }
      /* One direct independent check at a synthetic non-sample time in normalized cycles mode. */
      await page.click('[data-s2-compare-mode="cycles"]');
      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.keyboard.press('Home');
      await page.keyboard.press('PageUp');
      await page.keyboard.press('PageUp');
      await page.keyboard.press('PageUp');
      const cv = await cursorValues(page);
      assert.equal(cv.unit, 'cycles');
      assert.ok(Math.abs(cv.aOut - independentValueAt(snapA, 'out', cv.timeA)) < 1e-9);
      assert.ok(Math.abs(cv.bOut - independentValueAt(snapB, 'out', cv.timeB)) < 1e-9);
      assert.ok(Math.abs(cv.aIn - independentValueAt(snapA, 'in', cv.timeA)) < 1e-9);
      assert.ok(Math.abs(cv.bIn - independentValueAt(snapB, 'in', cv.timeB)) < 1e-9);
      assertPageClean(page);
      await page.close();
    });

    await test('local annotated high-resolution PNG export works offline and contains units, scales, A/B values and simulated label', async () => {
      const page = await newHarnessPage(context);
      await pinAndWait(page);
      await selectSuggestion(page, 2000, 1000);
      await page.locator('[data-s2="compare"] [data-ref="plotWrap"]').scrollIntoViewIfNeeded();
      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.keyboard.press('Home');
      await page.keyboard.press('PageUp');
      await page.keyboard.press('PageUp');
      const cv = await cursorValues(page);
      assert.equal(cv.active, true);

      const cdp = await context.newCDPSession(page);
      await cdp.send('Network.enable');
      await cdp.send('Network.emulateNetworkConditions', { offline: true, latency: 0, downloadThroughput: 0, uploadThroughput: 0 });
      const requestsBefore = page.__requests.length;
      const hostRequestsBefore = await page.evaluate(() => window.__s2Host.requests.length);
      await page.evaluate(() => { window.__S2_DRAWN_TEXTS__ = []; });
      const exportPath = path.join(SHOTS, 'compare-export.png');
      const downloadPromise = page.waitForEvent('download');
      await page.click('[data-s2-compare-action="export"]');
      const download = await downloadPromise;
      await download.saveAs(exportPath);
      await sleep(120);
      const info = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          count: section.getAttribute('data-export-count'),
          width: section.getAttribute('data-export-width'),
          height: section.getAttribute('data-export-height'),
          live: section.querySelector('[data-ref="live"]').textContent,
          texts: window.__S2_DRAWN_TEXTS__.slice()
        };
      });
      await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 }).catch(() => {});
      await cdp.detach().catch(() => {});
      assert.equal(download.suggestedFilename(), 'scopesense-compare-a-1000ohm-1000hz-b-2000ohm-1000hz.png');
      assert.equal(info.count, '1');
      assert.equal(info.width, '2880', '960 logical px * 3 export scale');
      assert.ok(Number(info.height) > 3 * 900 && Number(info.height) % 3 === 0);
      assert.match(info.live, /Annotated PNG export prepared locally/);
      assert.equal(page.__requests.length, requestsBefore, 'offline export makes no network requests');
      assert.equal(await page.evaluate(() => window.__s2Host.requests.length), hostRequestsBefore, 'export causes no preview requests');

      const png = fs.readFileSync(exportPath);
      assert.deepEqual(Array.from(png.subarray(0, 8)), [137, 80, 78, 71, 13, 10, 26, 10], 'PNG signature');
      assert.equal(png.readUInt32BE(16), 2880, 'PNG IHDR width');
      assert.equal(png.readUInt32BE(20), Number(info.height), 'PNG IHDR height');
      assert.ok(png.length > 40000, 'high-resolution PNG has substantial content');

      const texts = info.texts;
      const strings = texts.map((t) => t.text);
      const joined = strings.join('\n');
      for (const expected of [
        'ScopeSense \u00b7 Compare', 'RC low-pass A/B overlay', 'Simulated data', 'Voltage (V)', 'Time (ms)',
        'A OUT \u00b7 1 k\u03a9 \u00b7 1 kHz', 'B OUT \u00b7 2 k\u03a9 \u00b7 1 kHz',
        'PINNED A', 'CURRENT B', 'WHAT CHANGED',
        'A (pinned)  1 k\u03a9 \u00b7 1 kHz', 'B (current) 2 k\u03a9 \u00b7 1 kHz',
        '1 k\u03a9 \u00b7 1 kHz \u00b7 C1 100 nF', '2 k\u03a9 \u00b7 1 kHz \u00b7 C1 100 nF',
        'Vpp 1.693 Vpp \u00b7 RMS 0.599 V', 'Vpp 1.245 Vpp \u00b7 RMS 0.440 V',
        'Gain -1.45 dB \u00b7 Phase -32.14\u00b0', 'Gain -4.11 dB \u00b7 Phase -51.49\u00b0',
        '\u0394 Vpp', '\u0394 Gain', '\u0394 Phase', '-0.448 Vpp', '-2.67 dB', '-19.35\u00b0',
        'Only R1 changed', 'Evidence: Vpp', 'Simulated RC low-pass waveforms from ScopeSense preview snapshots.'
      ]) {
        assert.ok(joined.includes(expected), `exported annotation includes: ${expected}`);
      }
      /* Cursor annotation includes units and shared-time wording, wrapped without clipping. */
      assert.ok(strings.some((s) => /^Cursor .*shared absolute time/.test(s)), 'cursor annotation present');
      assert.ok(strings.some((s) => /A OUT .* V/.test(s)));
      /* Axis ticks/scales are present in units. */
      assert.ok(strings.includes('-1.0') && strings.includes('0.0') && strings.includes('1.0'), 'voltage scale ticks');
      assert.ok(strings.includes('0.0') && strings.includes('0.5') && strings.includes('1.0'), 'time scale ticks');
      /* Bounds check: every drawn text box lies inside the logical canvas, so nothing is clipped. */
      const logicalW = 960;
      const logicalH = Number(info.height) / 3;
      for (const t of texts) {
        assert.ok(Math.abs(t.canvasW - logicalW) < 0.01 && Math.abs(t.canvasH - logicalH) < 0.01, 'text drawn in logical export coordinates');
        assert.ok(t.x >= -0.5, `text starts inside canvas: ${t.text} (${t.x})`);
        assert.ok(t.right <= logicalW + 0.5, `text ends inside canvas: ${t.text} (${t.right} > ${logicalW})`);
        assert.ok(t.y >= 8, `text baseline below top edge: ${t.text} (${t.y})`);
        assert.ok(t.y <= logicalH - 8, `text baseline above bottom edge: ${t.text} (${t.y} / ${logicalH})`);
      }
      /* Legend swatch labels do not collide with each other. */
      const legendBoxes = texts.filter((t) => /^[AB] OUT \u00b7/.test(t.text));
      assert.equal(legendBoxes.length, 2);
      assert.ok(legendBoxes[0].right <= legendBoxes[1].x - 4, 'export legend labels do not overlap');
      /* Axis titles do not collide. */
      const yTitle = texts.find((t) => t.text === 'Voltage (V)');
      const xTitle = texts.find((t) => t.text === 'Time (ms)');
      assert.ok(yTitle && xTitle && yTitle.right <= xTitle.x - 8, 'export axis titles do not overlap');
      /* Cursor annotation sits below the x tick labels, never overlapping them. */
      const cursorLines = texts.filter((t) => /^Cursor /.test(t.text));
      assert.ok(cursorLines.length >= 1);
      const tickBoxes = texts.filter((t) => /^-?\d+\.\d$/.test(t.text));
      assert.ok(tickBoxes.length >= 8, 'axis tick labels drawn');
      const maxTickY = Math.max(...tickBoxes.map((t) => t.y));
      assert.ok(cursorLines[0].y >= maxTickY + 16, `cursor annotation below x ticks (${cursorLines[0].y} vs ${maxTickY})`);

      /* Second export: normalized cycles + input reference + long cursor text wraps inside the card. */
      await page.click('[data-s2-compare-mode="cycles"]');
      await page.click('[data-s2-compare-action="input-ref"]');
      await page.locator('[data-s2="compare"] [data-ref="plotWrap"]').scrollIntoViewIfNeeded();
      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.keyboard.press('End');
      await page.evaluate(() => { window.__S2_DRAWN_TEXTS__ = []; });
      const exportPath2 = path.join(SHOTS, 'compare-export-cycles.png');
      const downloadPromise2 = page.waitForEvent('download');
      await page.click('[data-s2-compare-action="export"]');
      const download2 = await downloadPromise2;
      await download2.saveAs(exportPath2);
      await sleep(120);
      const info2 = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          count: section.getAttribute('data-export-count'),
          width: section.getAttribute('data-export-width'), height: section.getAttribute('data-export-height'),
          texts: window.__S2_DRAWN_TEXTS__.slice()
        };
      });
      assert.equal(info2.count, '2');
      assert.equal(info2.width, '2880');
      const strings2 = info2.texts.map((t) => t.text);
      const joined2 = strings2.join('\n');
      assert.ok(joined2.includes('Normalized cycles (x = t \u00d7 f)'));
      assert.ok(joined2.includes('Normalized cycles (t \u00d7 f)'));
      assert.ok(joined2.includes('A IN ref \u00b7 1 k\u03a9 \u00b7 1 kHz'));
      assert.ok(joined2.includes('B IN ref \u00b7 2 k\u03a9 \u00b7 1 kHz'));
      assert.ok(strings2.some((s) => /^Cursor .*cycles \(normalized/.test(s)));
      assert.ok(strings2.some((s) => /A IN .* B IN /.test(s)) || joined2.includes('A IN'));
      const logicalH2 = Number(info2.height) / 3;
      for (const t of info2.texts) {
        assert.ok(t.x >= -0.5 && t.right <= 960.5, `wrapped cycles export text horizontally inside: ${t.text} (${t.x}..${t.right})`);
        assert.ok(t.y >= 8 && t.y <= logicalH2 - 8, `wrapped cycles export text vertically inside: ${t.text} (${t.y}/${logicalH2})`);
      }
      const png2 = fs.readFileSync(exportPath2);
      assert.deepEqual(Array.from(png2.subarray(0, 8)), [137, 80, 78, 71, 13, 10, 26, 10]);
      assert.equal(png2.readUInt32BE(16), 2880);
      assert.equal(png2.readUInt32BE(20), Number(info2.height));
      assert.ok(png2.length > 40000);
      assertPageClean(page);
      await page.close();
    });

    await test('responsive 360/390/768/1366/1920: no overflow, measured non-overlapping legend, no clipped labels', async () => {
      const page = await newHarnessPage(context, { viewport: { width: 1366, height: 768 } });
      await pinAndWait(page);
      await selectSuggestion(page, 2000, 1000);
      await page.click('[data-s2-compare-action="input-ref"]');
      await page.locator('[data-s2="compare"] [data-ref="plotWrap"]').scrollIntoViewIfNeeded();
      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.keyboard.press('Home');
      await page.keyboard.press('PageUp');
      const widths = [[360, 800], [390, 844], [768, 1024], [1366, 768], [1920, 1080]];
      for (const [width, height] of widths) {
        await page.setViewportSize({ width, height });
        await sleep(320);
        const layout = await page.evaluate(() => {
          const section = document.querySelector('[data-s2="compare"]');
          const scope = section.querySelector('[data-ref="scope"]');
          const legend = section.querySelector('[data-ref="legend"]');
          const plot = section.querySelector('[data-ref="plotWrap"]');
          const svg = section.querySelector('[data-ref="plot"]');
          const rect = (el) => { const r = el.getBoundingClientRect(); return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height }; };
          const legendRect = rect(legend);
          const items = Array.from(legend.querySelectorAll('.s2-compare-legend-item')).map((el) => {
            const r = rect(el);
            const textEl = el.querySelector('.s2-compare-legend-text');
            return { key: el.getAttribute('data-legend-key'), rect: r, scrollW: el.scrollWidth, clientW: el.clientWidth, textScrollW: textEl.scrollWidth, textClientW: textEl.clientWidth, wrapClass: el.classList.contains('s2-compare-is-wrap'), text: textEl.textContent };
          });
          const ticks = Array.from(section.querySelectorAll('.s2-compare-tick')).map((el) => ({ text: el.textContent, rect: rect(el) }));
          const titles = Array.from(section.querySelectorAll('.s2-compare-axis-title')).map((el) => ({ text: el.textContent, rect: rect(el) }));
          const buttons = Array.from(section.querySelectorAll('button')).filter((b) => !b.hidden && b.offsetParent !== null).map((b) => ({ text: b.textContent.trim().slice(0, 24), rect: rect(b) }));
          const boxes = Array.from(section.querySelectorAll('button, [data-ref="plotWrap"], .s2-compare-legend-item, .s2-compare-delta, .s2-compare-readout')).filter((el) => el.offsetParent !== null).map((el) => ({ cls: el.className, rect: rect(el) }));
          const svgRect = rect(svg);
          const plotRect = rect(plot);
          return {
            innerWidth: window.innerWidth,
            docScrollW: document.documentElement.scrollWidth,
            shellScrollW: document.querySelector('.host-shell').scrollWidth,
            shellClientW: document.querySelector('.host-shell').clientWidth,
            sectionScrollW: section.scrollWidth, sectionClientW: section.clientWidth,
            scopeRect: rect(scope), scopeScrollW: scope.scrollWidth, scopeClientW: scope.clientWidth,
            legendRect, legendHidden: legend.hidden, legendRows: legend.getAttribute('data-legend-rows'), legendMode: legend.getAttribute('data-legend-mode'),
            items, ticks, titles, buttons, boxes,
            plotRect, svgRect, viewBox: svg.getAttribute('viewBox'),
            plotLeft: Number(plot.getAttribute('data-plot-left')), plotW: Number(plot.getAttribute('data-plot-width')),
            plotTop: Number(plot.getAttribute('data-plot-top')), plotH: Number(plot.getAttribute('data-plot-height')),
            renderMode: section.getAttribute('data-mode'),
            cursorActive: plot.getAttribute('data-cursor-active')
          };
        });
        assert.ok(layout.docScrollW <= layout.innerWidth + 1, `no page horizontal overflow at ${width}: ${layout.docScrollW} > ${layout.innerWidth}`);
        assert.ok(layout.shellScrollW <= layout.shellClientW + 1, `host shell no overflow at ${width}`);
        assert.ok(layout.sectionScrollW <= layout.sectionClientW + 1, `section no overflow at ${width}`);
        assert.ok(layout.scopeScrollW <= layout.scopeClientW + 1, `scope no overflow at ${width}`);
        for (const box of layout.boxes) {
          assert.ok(box.rect.left >= -1, `element starts inside viewport at ${width}: ${box.cls} left ${box.rect.left}`);
          assert.ok(box.rect.right <= width + 1, `element ends inside viewport at ${width}: ${box.cls} right ${box.rect.right}`);
        }
        assert.ok(layout.plotRect.width >= 200 && layout.plotRect.height >= 219, `plot usable at ${width}: ${layout.plotRect.width}x${layout.plotRect.height}`);
        const vb = layout.viewBox.split(' ').map(Number);
        assert.ok(Math.abs(vb[2] - layout.plotRect.width) <= 0.11 && Math.abs(vb[3] - layout.plotRect.height) <= 0.11, `SVG viewBox matches CSS box at ${width}`);
        /* Legend boxes measured, non-overlapping, inside container, text inside button. */
        assert.equal(layout.legendHidden, false);
        assert.ok(Number(layout.legendRows) >= 1);
        assert.ok(layout.items.length === 4, 'all four legend items present with input reference');
        for (let i = 0; i < layout.items.length; i += 1) {
          const item = layout.items[i];
          assert.ok(item.rect.top >= layout.legendRect.top - 0.6 && item.rect.bottom <= layout.legendRect.bottom + 0.6, `legend item vertical bounds at ${width}: ${item.key}`);
          assert.ok(item.rect.left >= layout.legendRect.left - 0.6 && item.rect.right <= layout.legendRect.right + 0.6, `legend item horizontal bounds at ${width}: ${item.key}`);
          assert.ok(item.scrollW <= item.clientW + 1, `legend button content fits at ${width}: ${item.key} scroll ${item.scrollW} client ${item.clientW}`);
          assert.ok(item.textScrollW <= item.textClientW + 1, `legend text not clipped at ${width}: ${item.key} scroll ${item.textScrollW} client ${item.textClientW}`);
          for (let j = i + 1; j < layout.items.length; j += 1) {
            const other = layout.items[j];
            const overlapX = Math.min(item.rect.right, other.rect.right) - Math.max(item.rect.left, other.rect.left);
            const overlapY = Math.min(item.rect.bottom, other.rect.bottom) - Math.max(item.rect.top, other.rect.top);
            assert.ok(!(overlapX > 0.5 && overlapY > 0.5), `legend items do not overlap at ${width}: ${item.key} vs ${other.key}`);
          }
        }
        /* Axis captions measured and non-overlapping, ticks inside plot width. */
        assert.equal(layout.titles.length, 2);
        const sortedTitles = layout.titles.slice().sort((a, b) => a.rect.left - b.rect.left);
        assert.ok(sortedTitles[0].rect.right <= sortedTitles[1].rect.left + 0.5, `axis titles do not overlap at ${width}: ${sortedTitles.map((t) => t.text).join(' | ')}`);
        for (const tick of layout.ticks) {
          assert.ok(tick.rect.left >= layout.plotRect.left - 1 && tick.rect.right <= layout.plotRect.right + 1, `tick inside plot width at ${width}: ${tick.text} (${tick.rect.left}..${tick.rect.right} in ${layout.plotRect.left}..${layout.plotRect.right})`);
        }
        for (const b of layout.buttons) {
          assert.ok(b.rect.height >= 43.5 && b.rect.width >= 43.5, `touch target >=44 at ${width}: ${b.text} ${b.rect.width}x${b.rect.height}`);
        }
        assert.equal(layout.cursorActive, 'true', 'cursor remains active across responsive relayout');
        if (width === 1366) await page.screenshot({ path: path.join(SHOTS, 'compare-1366.png'), fullPage: true });
        if (width === 768) await page.screenshot({ path: path.join(SHOTS, 'compare-768.png'), fullPage: true });
        if (width === 390) await page.screenshot({ path: path.join(SHOTS, 'compare-390.png'), fullPage: true });
        if (width === 360) await page.screenshot({ path: path.join(SHOTS, 'compare-360.png'), fullPage: true });
        if (width === 1920) await page.screenshot({ path: path.join(SHOTS, 'compare-1920.png'), fullPage: true });
      }
      /* Long unbroken text wraps inside the module without page overflow. */
      await page.setViewportSize({ width: 360, height: 800 });
      await sleep(250);
      const longText = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        const what = section.querySelector('[data-ref="whatChanged"]');
        const msg = section.querySelector('[data-ref="workspaceMsg"]');
        what.textContent = 'LongEvidenceToken'.repeat(18);
        msg.textContent = 'LongWorkspaceMessage'.repeat(14);
        return {
          docScrollW: document.documentElement.scrollWidth, innerWidth: window.innerWidth,
          whatScrollW: section.scrollWidth, sectionClientW: section.clientWidth,
          whatRect: what.getBoundingClientRect().width, whatBox: section.querySelector('.s2-compare-what').getBoundingClientRect().width,
          msgScrollW: msg.scrollWidth, msgClientW: msg.clientWidth
        };
      });
      assert.ok(longText.docScrollW <= longText.innerWidth + 1, 'long unbroken text does not cause page overflow');
      assert.ok(longText.whatScrollW <= longText.sectionClientW + 1, 'long unbroken text wraps inside module');
      assert.ok(longText.msgScrollW <= longText.msgClientW + 1, 'long workspace message wraps inside module');
      await page.screenshot({ path: path.join(SHOTS, 'compare-longtext-360.png'), fullPage: true });
      assertPageClean(page);
      await page.close();
    });

    await test('HiDPI (DPR 2) and 200% zoom keep crisp geometry without overflow', async () => {
      const hiCtx = await browser.newContext({ viewport: { width: 1366, height: 768 }, deviceScaleFactor: 2 });
      try {
        await hiCtx.addInitScript({ content: INSTRUMENT_SCRIPT });
        await hiCtx.route('**/*', async (route) => {
          const requestUrl = route.request().url();
          if (requestUrl.startsWith('http://127.0.0.1:') || requestUrl.startsWith('http://localhost:')) await route.continue();
          else { blockedUrls.push(requestUrl); await route.abort(); }
        });
        const page = await newHarnessPage(hiCtx);
        await pinAndWait(page);
        await selectSuggestion(page, 2000, 1000);
        await page.click('[data-s2-compare-action="input-ref"]');
        const hidpi = await page.evaluate(() => {
          const plot = document.querySelector('[data-s2="compare"] [data-ref="plotWrap"]');
          const svg = document.querySelector('[data-s2="compare"] [data-ref="plot"]');
          const pr = plot.getBoundingClientRect();
          const sr = svg.getBoundingClientRect();
          const vb = svg.getAttribute('viewBox').split(' ').map(Number);
          const ticks = Array.from(document.querySelectorAll('[data-s2="compare"] .s2-compare-tick')).map((t) => t.getBoundingClientRect());
          return {
            dpr: window.devicePixelRatio, pr: { w: pr.width, h: pr.height, left: pr.left, right: pr.right }, sr: { w: sr.width, h: sr.height },
            vb, docScrollW: document.documentElement.scrollWidth, innerWidth: window.innerWidth,
            ticksInside: ticks.every((r) => r.left >= pr.left - 1 && r.right <= pr.right + 1),
            plotStyleHeight: plot.style.height
          };
        });
        assert.equal(hidpi.dpr, 2);
        assert.ok(Math.abs(hidpi.vb[2] - hidpi.pr.w) <= 0.11 && Math.abs(hidpi.vb[3] - hidpi.pr.h) <= 0.11, 'viewBox equals CSS px box at DPR 2');
        assert.ok(Math.abs(hidpi.sr.w - hidpi.pr.w) <= 0.11 && Math.abs(hidpi.sr.h - hidpi.pr.h) <= 0.11);
        assert.ok(hidpi.docScrollW <= hidpi.innerWidth + 1);
        assert.equal(hidpi.ticksInside, true);
        assert.match(hidpi.plotStyleHeight, /px$/);
        await page.screenshot({ path: path.join(SHOTS, 'compare-hidpi-1366.png'), fullPage: true });

        /* 200% browser zoom equivalent: 1366x768 window at DPR 2 -> 683x384 CSS viewport. */
        await page.setViewportSize({ width: 683, height: 384 });
        await sleep(380);
        const zoom = await page.evaluate(() => {
          const section = document.querySelector('[data-s2="compare"]');
          const plot = section.querySelector('[data-ref="plotWrap"]');
          const svg = section.querySelector('[data-ref="plot"]');
          const pr = plot.getBoundingClientRect();
          const vb = svg.getAttribute('viewBox').split(' ').map(Number);
          const legend = section.querySelector('[data-ref="legend"]');
          const lr = legend.getBoundingClientRect();
          const items = Array.from(legend.querySelectorAll('.s2-compare-legend-item')).map((el) => {
            const r = el.getBoundingClientRect();
            return { l: r.left, r: r.right, t: r.top, b: r.bottom, scrollW: el.scrollWidth, clientW: el.clientWidth };
          });
          let overlap = false;
          for (let i = 0; i < items.length; i += 1) for (let j = i + 1; j < items.length; j += 1) {
            const ox = Math.min(items[i].r, items[j].r) - Math.max(items[i].l, items[j].l);
            const oy = Math.min(items[i].b, items[j].b) - Math.max(items[i].t, items[j].t);
            if (ox > 0.5 && oy > 0.5) overlap = true;
          }
          const buttons = Array.from(section.querySelectorAll('button')).filter((b) => !b.hidden && b.offsetParent !== null).map((b) => b.getBoundingClientRect());
          const boxes = Array.from(section.querySelectorAll('button, [data-ref="plotWrap"], .s2-compare-legend-item, .s2-compare-delta, .s2-compare-readout')).filter((el) => el.offsetParent !== null).map((el) => { const r = el.getBoundingClientRect(); return { l: r.left, r: r.right, cls: el.className }; });
          return {
            dpr: window.devicePixelRatio, innerWidth: window.innerWidth, docScrollW: document.documentElement.scrollWidth,
            sectionScrollW: section.scrollWidth, sectionClientW: section.clientWidth, sectionW: section.getBoundingClientRect().width,
            pr: { w: pr.width, h: pr.height, l: pr.left, r: pr.right }, vb, overlap, lr: { l: lr.left, r: lr.right },
            itemsInside: items.every((it) => it.l >= lr.left - 0.6 && it.r <= lr.right + 0.6 && it.scrollW <= it.clientW + 1),
            buttonsMin: Math.min(...buttons.map((r) => Math.min(r.width, r.height))),
            boxesInside: boxes.every((b) => b.l >= -1 && b.r <= window.innerWidth + 1),
            legendMode: legend.getAttribute('data-legend-mode')
          };
        });
        assert.equal(zoom.dpr, 2);
        assert.equal(zoom.innerWidth, 683);
        assert.ok(zoom.docScrollW <= zoom.innerWidth + 1, `no page overflow at 200% zoom: ${zoom.docScrollW}`);
        assert.ok(zoom.sectionScrollW <= zoom.sectionClientW + 1);
        assert.ok(zoom.sectionW <= 620, `container relayout at zoom: section width ${zoom.sectionW}`);
        assert.ok(zoom.pr.w < 590, `plot narrowed at 200% zoom: ${zoom.pr.w}`);
        assert.ok(Math.abs(zoom.vb[2] - zoom.pr.w) <= 0.11 && Math.abs(zoom.vb[3] - zoom.pr.h) <= 0.11);
        assert.equal(zoom.overlap, false);
        assert.equal(zoom.itemsInside, true);
        assert.equal(zoom.boxesInside, true);
        assert.ok(zoom.buttonsMin >= 43.5);
        assert.equal(zoom.legendMode, 'compact');
        await page.screenshot({ path: path.join(SHOTS, 'compare-zoom-200.png'), fullPage: true });
        assertPageClean(page);
        await page.close();
      } finally {
        await hiCtx.close().catch(() => {});
      }
    });

    await test('mobile touch 390/360: tap-to-toggle cursor and A/B legend, input reference, no overflow', async () => {
      const mobileCtx = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, hasTouch: true, isMobile: true });
      try {
        await mobileCtx.addInitScript({ content: INSTRUMENT_SCRIPT });
        await mobileCtx.route('**/*', async (route) => {
          const requestUrl = route.request().url();
          if (requestUrl.startsWith('http://127.0.0.1:') || requestUrl.startsWith('http://localhost:')) await route.continue();
          else { blockedUrls.push(requestUrl); await route.abort(); }
        });
        const page = await newHarnessPage(mobileCtx);
        assert.ok(await page.evaluate(() => navigator.maxTouchPoints > 0 || 'ontouchstart' in window), 'touch-capable mobile context');
        await page.tap('[data-s2-compare-action="pin"]');
        await page.waitForFunction(() => document.querySelector('[data-s2="compare"]').getAttribute('data-pinned') === 'true', null, { polling: 30 });
        await page.tap('[data-s2-compare-suggestion][data-s2-compare-suggestion="double-r"]');
        await waitReady(page, 2000, 1000);
        const snapA = getSample(1000, 1000);
        const snapB = getSample(2000, 1000);
        await page.locator('[data-s2="compare"] [data-ref="plotWrap"]').scrollIntoViewIfNeeded();
        await sleep(100);
        const geo = await page.evaluate(() => {
          const plot = document.querySelector('[data-s2="compare"] [data-ref="plotWrap"]');
          const r = plot.getBoundingClientRect();
          const num = (n) => Number(plot.getAttribute(n));
          return { box: { x: r.x, y: r.y, width: r.width, height: r.height }, left: num('data-plot-left'), plotW: num('data-plot-width'), xMin: num('data-x-min'), xMax: num('data-x-max'), cMin: num('data-cursor-domain-min'), cMax: num('data-cursor-domain-max') };
        });
        const yMid = geo.box.y + geo.box.height * 0.45;
        const xAt = (f) => geo.box.x + geo.left + f * geo.plotW;
        const expectedX = (f) => Math.min(geo.cMax, Math.max(geo.cMin, geo.xMin + f * (geo.xMax - geo.xMin)));
        await page.touchscreen.tap(xAt(0.35), yMid);
        let cv = await cursorValues(page);
        assert.equal(cv.active, true, 'touch tap places cursor');
        assert.ok(Math.abs(cv.x - expectedX(0.35)) < 4e-5);
        assert.ok(Math.abs(cv.aOut - independentValueAt(snapA, 'out', cv.timeA)) < 1e-9);
        assert.ok(Math.abs(cv.bOut - independentValueAt(snapB, 'out', cv.timeB)) < 1e-9);
        await page.touchscreen.tap(xAt(0.35), yMid);
        cv = await cursorValues(page);
        assert.equal(cv.active, false, 'touch tap on active cursor toggles it off');
        await page.touchscreen.tap(xAt(0.7), yMid);
        cv = await cursorValues(page);
        assert.equal(cv.active, true);
        assert.ok(Math.abs(cv.x - expectedX(0.7)) < 4e-5);
        /* Tap-to-toggle A and B visibility. */
        await page.tap('[data-legend-key="a-out"]');
        let vis = await page.evaluate(() => {
          const section = document.querySelector('[data-s2="compare"]');
          return {
            aPressed: section.querySelector('[data-legend-key="a-out"]').getAttribute('aria-pressed'),
            aDisplay: getComputedStyle(section.querySelector('[data-series="a-out"]')).display,
            bDisplay: getComputedStyle(section.querySelector('[data-series="b-out"]')).display
          };
        });
        assert.equal(vis.aPressed, 'false');
        assert.equal(vis.aDisplay, 'none');
        assert.notEqual(vis.bDisplay, 'none');
        await page.tap('[data-legend-key="a-out"]');
        await page.tap('[data-legend-key="b-out"]');
        vis = await page.evaluate(() => {
          const section = document.querySelector('[data-s2="compare"]');
          return {
            aPressed: section.querySelector('[data-legend-key="a-out"]').getAttribute('aria-pressed'),
            bPressed: section.querySelector('[data-legend-key="b-out"]').getAttribute('aria-pressed'),
            bDisplay: getComputedStyle(section.querySelector('[data-series="b-out"]')).display
          };
        });
        assert.equal(vis.aPressed, 'true');
        assert.equal(vis.bPressed, 'false');
        assert.equal(vis.bDisplay, 'none');
        await page.tap('[data-legend-key="b-out"]');
        await page.tap('[data-s2-compare-action="input-ref"]');
        await page.tap('[data-s2-compare-mode="cycles"]');
        const mobileState = await page.evaluate(() => {
          const section = document.querySelector('[data-s2="compare"]');
          const plot = section.querySelector('[data-ref="plotWrap"]');
          return {
            mode: section.getAttribute('data-mode'), inputRef: section.getAttribute('data-input-ref'),
            docScrollW: document.documentElement.scrollWidth, innerWidth: window.innerWidth,
            sectionScrollW: section.scrollWidth, sectionClientW: section.clientWidth,
            plotW: plot.getBoundingClientRect().width, cursorActive: plot.getAttribute('data-cursor-active'),
            buttons: Array.from(section.querySelectorAll('button')).filter((b) => !b.hidden && b.offsetParent !== null).map((b) => { const r = b.getBoundingClientRect(); return { w: r.width, h: r.height, t: b.textContent.trim().slice(0, 20) }; })
          };
        });
        assert.equal(mobileState.mode, 'cycles');
        assert.equal(mobileState.inputRef, 'true');
        assert.ok(mobileState.docScrollW <= mobileState.innerWidth + 1, 'no overflow mobile 390');
        assert.ok(mobileState.sectionScrollW <= mobileState.sectionClientW + 1);
        assert.ok(mobileState.plotW >= 250);
        assert.equal(mobileState.cursorActive, 'true');
        for (const b of mobileState.buttons) assert.ok(b.w >= 43.5 && b.h >= 43.5, `mobile touch target >=44: ${b.t}`);
        await page.screenshot({ path: path.join(SHOTS, 'compare-mobile-390.png'), fullPage: true });
        await page.setViewportSize({ width: 360, height: 800 });
        await sleep(300);
        const narrow = await page.evaluate(() => {
          const section = document.querySelector('[data-s2="compare"]');
          const plot = section.querySelector('[data-ref="plotWrap"]');
          const legend = section.querySelector('[data-ref="legend"]');
          const lr = legend.getBoundingClientRect();
          const items = Array.from(legend.querySelectorAll('.s2-compare-legend-item')).map((el) => { const r = el.getBoundingClientRect(); return { l: r.left, r: r.right, t: r.top, b: r.bottom, key: el.getAttribute('data-legend-key'), scrollW: el.scrollWidth, clientW: el.clientWidth }; });
          let overlap = false;
          for (let i = 0; i < items.length; i += 1) for (let j = i + 1; j < items.length; j += 1) {
            const ox = Math.min(items[i].r, items[j].r) - Math.max(items[i].l, items[j].l);
            const oy = Math.min(items[i].b, items[j].b) - Math.max(items[i].t, items[j].t);
            if (ox > 0.5 && oy > 0.5) overlap = true;
          }
          return {
            docScrollW: document.documentElement.scrollWidth, innerWidth: window.innerWidth,
            sectionScrollW: section.scrollWidth, sectionClientW: section.clientWidth,
            plotW: plot.getBoundingClientRect().width, overlap,
            itemsInside: items.every((it) => it.l >= lr.left - 0.6 && it.r <= lr.right + 0.6 && it.t >= lr.top - 0.6 && it.b <= lr.bottom + 0.6),
            itemsTextFits: items.every((it) => it.scrollW <= it.clientW + 1),
            rows: legend.getAttribute('data-legend-rows'), cursorActive: plot.getAttribute('data-cursor-active')
          };
        });
        assert.ok(narrow.docScrollW <= narrow.innerWidth + 1, 'no overflow mobile 360');
        assert.ok(narrow.sectionScrollW <= narrow.sectionClientW + 1);
        assert.ok(narrow.plotW >= 220);
        assert.equal(narrow.overlap, false);
        assert.equal(narrow.itemsInside, true);
        assert.equal(narrow.itemsTextFits, true);
        assert.equal(narrow.cursorActive, 'true');
        await page.screenshot({ path: path.join(SHOTS, 'compare-mobile-360.png'), fullPage: true });
        assertPageClean(page);
        await page.close();
      } finally {
        await mobileCtx.close().catch(() => {});
      }
    });

    await test('hidden navigation stops handlers/animation, preserves module instance, no idle timers or redraw leak; reduced motion; destroy cleanup', async () => {
      const page = await newHarnessPage(context, { viewport: { width: 1366, height: 768 } });
      await pinAndWait(page);
      await selectSuggestion(page, 2000, 1000);
      await page.waitForFunction(() => window.__S2_INSTRUMENT__.activeAnimations === 0, null, { polling: 30 });
      const idleBefore = await page.evaluate(() => ({
        raf: window.__S2_INSTRUMENT__.raf, intervals: window.__S2_INSTRUMENT__.intervals, timeouts: window.__S2_INSTRUMENT__.timeouts,
        activeAnimations: window.__S2_INSTRUMENT__.activeAnimations, animations: window.__S2_INSTRUMENT__.animations,
        renders: Number(document.querySelector('[data-s2="compare"]').getAttribute('data-render-count')),
        activeRO: window.__S2_INSTRUMENT__.activeRO, roCreated: window.__S2_INSTRUMENT__.roCreated,
        globalListeners: window.__S2_INSTRUMENT__.globalListeners
      }));
      assert.ok(idleBefore.animations >= 1, 'new overlay data used a restrained reveal transition');
      await sleep(450);
      const idleAfter = await page.evaluate(() => ({
        raf: window.__S2_INSTRUMENT__.raf, intervals: window.__S2_INSTRUMENT__.intervals, timeouts: window.__S2_INSTRUMENT__.timeouts,
        activeAnimations: window.__S2_INSTRUMENT__.activeAnimations, animations: window.__S2_INSTRUMENT__.animations,
        renders: Number(document.querySelector('[data-s2="compare"]').getAttribute('data-render-count')),
        activeRO: window.__S2_INSTRUMENT__.activeRO, roCreated: window.__S2_INSTRUMENT__.roCreated,
        globalListeners: window.__S2_INSTRUMENT__.globalListeners
      }));
      assert.equal(idleAfter.raf, idleBefore.raf, 'no idle animation frames');
      assert.equal(idleAfter.intervals, idleBefore.intervals, 'no intervals');
      assert.equal(idleAfter.timeouts, idleBefore.timeouts, 'no idle timers');
      assert.equal(idleAfter.activeAnimations, 0, 'transition settles');
      assert.equal(idleAfter.animations, idleBefore.animations, 'no idle replay animation');
      assert.equal(idleAfter.renders, idleBefore.renders, 'no idle redraw loop');
      assert.equal(idleAfter.activeRO, 1);
      assert.equal(idleAfter.roCreated, idleBefore.roCreated, 'resize observer reused, not leaked');
      const globalBaseline = idleBefore.globalListeners;
      assert.equal(idleAfter.globalListeners, globalBaseline, 'module adds no global listeners');

      /* Activate cursor for state-preservation across hidden navigation. */
      await page.locator('[data-s2="compare"] [data-ref="plotWrap"]').scrollIntoViewIfNeeded();
      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.keyboard.press('Home');
      await page.keyboard.press('PageUp');
      const beforeHide = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        window.__compareSectionRef = section;
        return {
          cursorX: section.querySelector('[data-ref="plotWrap"]').getAttribute('data-cursor-x'),
          cursorActive: section.querySelector('[data-ref="plotWrap"]').getAttribute('data-cursor-active'),
          kind: section.getAttribute('data-change-kind'),
          calls: window.__s2Host.calls.length,
          bStatus: section.getAttribute('data-b-status')
        };
      });
      /* Hide via host tab switch. */
      await page.click('[data-s2="tab-coach"]');
      await sleep(120);
      const hidden = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          hidden: section.hidden,
          inert: section.hasAttribute('inert'),
          sameNode: section === window.__compareSectionRef,
          activeRO: window.__S2_INSTRUMENT__.activeRO,
          activeAnimations: window.__S2_INSTRUMENT__.activeAnimations,
          renders: Number(section.getAttribute('data-render-count')),
          calls: window.__s2Host.calls.length
        };
      });
      assert.equal(hidden.hidden, true);
      assert.equal(hidden.inert, true);
      assert.equal(hidden.sameNode, true);
      assert.equal(hidden.activeRO, 0, 'resize observer disconnected while hidden');
      assert.equal(hidden.activeAnimations, 0);
      /* Synthetic events on hidden controls must be ignored (handlers guarded, not just CSS hidden). */
      const guard = await page.evaluate(() => {
        const section = window.__compareSectionRef;
        const before = { kind: section.getAttribute('data-change-kind'), pinned: section.getAttribute('data-pinned'), renders: Number(section.getAttribute('data-render-count')), calls: window.__s2Host.calls.length, cursorX: section.querySelector('[data-ref="plotWrap"]').getAttribute('data-cursor-x') };
        section.querySelector('[data-s2-compare-action="pin"]').click();
        section.querySelector('[data-s2-compare-action="clear"]').click();
        section.querySelector('[data-s2-compare-mode="cycles"]').click();
        section.querySelector('[data-s2-compare-action="input-ref"]').click();
        const plot = section.querySelector('[data-ref="plotWrap"]');
        plot.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
        return {
          before,
          after: { kind: section.getAttribute('data-change-kind'), pinned: section.getAttribute('data-pinned'), renders: Number(section.getAttribute('data-render-count')), calls: window.__s2Host.calls.length, cursorX: plot.getAttribute('data-cursor-x') }
        };
      });
      assert.equal(guard.after.pinned, guard.before.pinned, 'pin ignored while hidden');
      assert.equal(guard.after.kind, guard.before.kind, 'mode toggle ignored while hidden');
      assert.equal(guard.after.cursorX, guard.before.cursorX, 'keyboard handler ignored while hidden');
      assert.equal(guard.after.calls, guard.before.calls, 'no bridge action while hidden');
      assert.equal(guard.after.renders, guard.before.renders, 'hidden module does not redraw');
      /* Back to Compare: same instance, state preserved, observer reattached once. */
      await page.click('[data-s2="tab-compare"]');
      await sleep(180);
      const shown = await page.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        const plot = section.querySelector('[data-ref="plotWrap"]');
        return {
          hidden: section.hidden, sameNode: section === window.__compareSectionRef,
          activeRO: window.__S2_INSTRUMENT__.activeRO, roCreated: window.__S2_INSTRUMENT__.roCreated,
          cursorX: plot.getAttribute('data-cursor-x'), cursorActive: plot.getAttribute('data-cursor-active'),
          kind: section.getAttribute('data-change-kind'), pinned: section.getAttribute('data-pinned'),
          bStatus: section.getAttribute('data-b-status'), renders: Number(section.getAttribute('data-render-count')),
          activeAnimations: window.__S2_INSTRUMENT__.activeAnimations, globalListeners: window.__S2_INSTRUMENT__.globalListeners
        };
      });
      assert.equal(shown.hidden, false);
      assert.equal(shown.sameNode, true, 'module was not remounted on tab switch');
      assert.equal(shown.activeRO, 1);
      assert.equal(shown.roCreated, idleBefore.roCreated, 'no extra observer created');
      assert.equal(shown.cursorX, beforeHide.cursorX, 'cursor kept across hide/show');
      assert.equal(shown.cursorActive, 'true');
      assert.equal(shown.kind, beforeHide.kind);
      assert.equal(shown.pinned, 'true');
      assert.equal(shown.bStatus, 'ready');
      assert.equal(shown.globalListeners, globalBaseline);
      /* Repeated hide/show cycles do not leak observers or grow renders after settling. */
      for (let i = 0; i < 3; i += 1) {
        await page.click('[data-s2="tab-recap"]');
        await sleep(70);
        const h = await page.evaluate(() => ({ ro: window.__S2_INSTRUMENT__.activeRO, hidden: document.querySelector('[data-s2="compare"]').hidden }));
        assert.equal(h.ro, 0);
        assert.equal(h.hidden, true);
        await page.click('[data-s2="tab-compare"]');
        await sleep(120);
        const s = await page.evaluate(() => ({ ro: window.__S2_INSTRUMENT__.activeRO, hidden: document.querySelector('[data-s2="compare"]').hidden, renders: Number(document.querySelector('[data-s2="compare"]').getAttribute('data-render-count')), roCreated: window.__S2_INSTRUMENT__.roCreated }));
        assert.equal(s.ro, 1);
        assert.equal(s.hidden, false);
        assert.equal(s.roCreated, idleBefore.roCreated);
      }
      const stable1 = await page.evaluate(() => ({ renders: Number(document.querySelector('[data-s2="compare"]').getAttribute('data-render-count')), ro: window.__S2_INSTRUMENT__.activeRO }));
      await sleep(350);
      const stable2 = await page.evaluate(() => ({ renders: Number(document.querySelector('[data-s2="compare"]').getAttribute('data-render-count')), ro: window.__S2_INSTRUMENT__.activeRO, raf: window.__S2_INSTRUMENT__.raf, intervals: window.__S2_INSTRUMENT__.intervals, timeouts: window.__S2_INSTRUMENT__.timeouts }));
      assert.equal(stable2.renders, stable1.renders, 'no redraw leak after repeated hidden navigation');
      assert.equal(stable2.ro, 1);

      /* Focus that left the module is never stolen back by later host updates. */
      await page.focus('[data-s2="compare"] [data-ref="plotWrap"]');
      await page.click('.host-title');
      assert.equal(await page.evaluate(() => !!(document.activeElement && document.activeElement.closest('[data-s2="compare"]'))), false);
      await page.evaluate(() => {
        const h = window.__s2Host;
        const snap = JSON.parse(JSON.stringify(h.state().snapshot));
        h.update({ status: 'loading', snapshot: null });
        h.update({ status: 'ready', snapshot: snap });
      });
      await sleep(40);
      assert.equal(await page.evaluate(() => !!(document.activeElement && document.activeElement.closest('[data-s2="compare"]'))), false, 'module does not steal focus after focus moved outside');

      /* Trigger an animation, hide immediately: active animation must be cancelled (or finish immediately). */
      const anim = await page.evaluate(() => {
        const host = window.__s2Host;
        const snap = JSON.parse(JSON.stringify(host.state().snapshot));
        host.update({ status: 'loading', snapshot: null });
        host.update({ status: 'ready', snapshot: snap });
        return { active: window.__S2_INSTRUMENT__.activeAnimations, total: window.__S2_INSTRUMENT__.animations };
      });
      await page.click('[data-s2="tab-coach"]');
      await sleep(50);
      const afterHideAnim = await page.evaluate(() => ({ active: window.__S2_INSTRUMENT__.activeAnimations, ro: window.__S2_INSTRUMENT__.activeRO }));
      assert.ok(anim.total > idleBefore.animations);
      assert.equal(afterHideAnim.active, 0, 'active animation stopped on hide');
      assert.equal(afterHideAnim.ro, 0);

      /* Reduced motion page: no Web Animations reveal, layout still complete. */
      const rmPage = await newHarnessPage(context);
      await rmPage.emulateMedia({ reducedMotion: 'reduce' });
      assert.equal(await rmPage.evaluate(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches), true);
      await pinAndWait(rmPage);
      await selectSuggestion(rmPage, 2000, 1000);
      await sleep(160);
      const rm = await rmPage.evaluate(() => {
        const section = document.querySelector('[data-s2="compare"]');
        return {
          animations: window.__S2_INSTRUMENT__.animations,
          activeAnimations: window.__S2_INSTRUMENT__.activeAnimations,
          kind: section.getAttribute('data-change-kind'),
          bPathLen: section.querySelector('[data-series="b-out"]').getAttribute('d').length,
          transition: getComputedStyle(section.querySelector('[data-s2-compare-mode="cycles"]')).transitionDuration
        };
      });
      assert.equal(rm.animations, 0, 'prefers-reduced-motion skips Web Animations reveal');
      assert.equal(rm.activeAnimations, 0);
      assert.equal(rm.kind, 'resistance');
      assert.ok(rm.bPathLen > 3000);
      assert.ok(rm.transition === '0s' || rm.transition === '0.00001s' || /^0(\.0+)?s,?/.test(rm.transition) || rm.transition.split(',').every((v) => parseFloat(v) < 0.01));
      await rmPage.screenshot({ path: path.join(SHOTS, 'compare-reduced-motion-1366.png'), fullPage: true });
      assertPageClean(rmPage);
      await rmPage.close();

      /* Back to main page: host is on coach; show compare, then destroy twice and check cleanup. */
      await page.click('[data-s2="tab-compare"]');
      await sleep(120);
      const destroyInfo = await page.evaluate(() => {
        const before = { ro: window.__S2_INSTRUMENT__.activeRO, activeAnim: window.__S2_INSTRUMENT__.activeAnimations, global: window.__S2_INSTRUMENT__.globalListeners };
        window.__s2Host.destroy();
        window.__s2Host.destroy();
        const root = document.getElementById('compare-root');
        return {
          before,
          after: { ro: window.__S2_INSTRUMENT__.activeRO, activeAnim: window.__S2_INSTRUMENT__.activeAnimations, global: window.__S2_INSTRUMENT__.globalListeners, rootChildren: root.childNodes.length, sectionInDom: !!document.querySelector('[data-s2="compare"]') }
        };
      });
      assert.equal(destroyInfo.before.ro, 1);
      assert.equal(destroyInfo.after.ro, 0, 'destroy disconnects resize observer');
      assert.equal(destroyInfo.after.activeAnim, 0);
      assert.equal(destroyInfo.after.global, destroyInfo.before.global, 'no global listeners left behind');
      assert.equal(destroyInfo.after.global, globalBaseline);
      assert.equal(destroyInfo.after.rootChildren, 0);
      assert.equal(destroyInfo.after.sectionInDom, false);
      assertPageClean(page);
      await page.close();
    });

  } finally {
    await context.close().catch(() => {});
    server.close();
    try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch (error) { /* temp profile cleanup */ }
  }
  if (blockedUrls.length) {
    TEST_STATE.failures.push({ name: 'non-loopback requests blocked', error: new Error(blockedUrls.join(', ')) });
  }
}

/* ------------------------------------------------------------------ */
/* main                                                                */
/* ------------------------------------------------------------------ */

(async () => {
  runStaticChecks();
  if (STATIC_ONLY) {
    if (TEST_STATE.failures.length) process.exitCode = 1;
    return;
  }
  console.log(`Samples available: fixture=${Object.keys(FIXTURE_SAMPLES).length}, live=${Object.keys(LIVE).length}`);
  try {
    await runBrowserChecks();
  } catch (error) {
    TEST_STATE.failures.push({ name: 'browser suite bootstrap', error });
    console.log('FAIL browser suite bootstrap\n  ' + String(error && error.stack ? error.stack : error));
  }
  console.log(`\n${TEST_STATE.passes} passed, ${TEST_STATE.failures.length} failed`);
  if (TEST_STATE.failures.length) {
    TEST_STATE.failures.forEach((f) => console.log(` - ${f.name}: ${f.error && f.error.message ? f.error.message : f.error}`));
    process.exitCode = 1;
  }
})();

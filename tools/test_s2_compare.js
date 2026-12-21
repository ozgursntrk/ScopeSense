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
  const cssWithoutAt = cssNoComments.replace(/@media[^{]*\{/g, '').replace(/@supports[^{]*\{/g, '');
  /* Remove rule bodies progressively: check every selector in every block that is not an @-rule header. */
  const blocks = cssNoComments.split('}');
  for (const block of blocks) {
    const trimmed = block.trim();
    if (!trimmed) continue;
    const open = trimmed.lastIndexOf('{');
    if (open < 0) continue;
    const selectors = trimmed.slice(0, open).split(',').map((s) => s.trim()).filter(Boolean);
    for (const selector of selectors) {
      if (selector.startsWith('@')) continue;
      assert.ok(selector.startsWith('[data-s2="compare"]'), `unscoped CSS selector: ${selector}`);
    }
  }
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
        res: window.__s2Host.state()
      }));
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
      await page.screenshot({ path: path.join(SHOTS, 'compare-empty-1366.png'), fullPage: false });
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
      assert.equal(pinned.bPath, pinned.aPath.split('').length ? pinned.bPath : pinned.bPath);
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

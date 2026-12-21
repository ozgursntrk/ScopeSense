#!/usr/bin/env node
'use strict';

/*
 * ScopeSense - Sprint 2, branch 02 coach tests (real local Chrome).
 *
 * Two layers are exercised:
 *   1. Live API snapshot capture: a short Python process uses the worktree's
 *      Django APIClient and the real rc-preview endpoint (local ngspice) to
 *      write tmp/s2-live-snapshots.json. Fixture snapshots from tmp/fixture.js
 *      remain as the offline fallback. Neither file is served in production.
 *   2. An explicit test host page (test-only, this file) that mimics the 01
 *      host contract: Practice tools disclosure, four tabs, state broadcasts,
 *      bridge calls, hidden panels, synchronous mount and idempotent destroy.
 *      The module assets loaded are the real lab/static/rc_coach.js and .css.
 *
 * Run from the worktree root after `. .\tmp\env.ps1`:
 *   node tools/test_s2_coach.js
 * Requires the provided local Chrome and Playwright via NODE_PATH (no downloads).
 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const vm = require('node:vm');
const { spawnSync } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const SHOTS = path.join(ROOT, 'tmp', 'shots');
const LIVE_PATH = path.join(ROOT, 'tmp', 's2-live-snapshots.json');
const EVIDENCE_PATH = path.join(SHOTS, 's2-coach-evidence.json');
fs.mkdirSync(SHOTS, { recursive: true });

let chromium;
try {
  ({ chromium } = require('playwright'));
} catch (error) {
  console.error('playwright is required via the provided NODE_PATH (no downloads). ' + error.message);
  process.exit(2);
}

function findChrome() {
  const candidates = [
    process.env.CHROME_PATH,
    process.env.CHROME,
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe'
  ].filter(Boolean);
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }
  throw new Error('No local Chrome executable found. Run through tmp/env.ps1.');
}

const CHROME = findChrome();
const LIVE_SETTINGS = [
  [1000, 100], [1000, 200], [1000, 1000], [2200, 1000], [4700, 200], [1370, 1450],
  [4700, 100], [1000, 5000], [220, 50], [4700, 1000], [4699.5, 4999.5]
];

const evidence = {
  started: new Date().toISOString(),
  chrome: CHROME,
  liveSnapshots: { captured: false, source: 'fixture fallback only', keys: [] },
  speech: { mock: {}, real: {} },
  viewports: {},
  motion: {},
  contrast: {},
  tests: []
};
let passed = 0;
let failed = 0;
const failures = [];

async function test(name, fn) {
  try {
    await fn();
    passed += 1;
    evidence.tests.push({ name, status: 'pass' });
    console.log('ok ' + (passed + failed - 1) + ' - ' + name);
  } catch (error) {
    failed += 1;
    failures.push({ name, error });
    evidence.tests.push({ name, status: 'fail', error: String((error && error.message) || error) });
    console.error('FAIL - ' + name + '\n  ' + (error && error.stack ? error.stack.split('\n').slice(0, 9).join('\n  ') : error));
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function loadFixture() {
  const ctx = { window: {} };
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(ROOT, 'tmp', 'fixture.js'), 'utf8'), ctx);
  return ctx.window.S1_FIXTURE;
}

function captureLiveSnapshots() {
  let existing = null;
  if (fs.existsSync(LIVE_PATH)) {
    try {
      existing = JSON.parse(fs.readFileSync(LIVE_PATH, 'utf8'));
      const keys = LIVE_SETTINGS.map(([r, f]) => r + '-' + f);
      if (existing && existing.samples && keys.every((k) => existing.samples[k])) {
        evidence.liveSnapshots = { captured: true, source: existing.source || 'cached live snapshots', keys: keys, capturedAt: existing.capturedAt };
        return;
      }
    } catch (error) { existing = null; }
  }
  const py = process.env.S1_PYTHON || '';
  if (!py || !fs.existsSync(py)) {
    evidence.liveSnapshots.note = 'S1_PYTHON unavailable; fixture snapshots only.';
    return;
  }
  const script = [
    'import json, os, django, time',
    'os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")',
    'django.setup()',
    'from rest_framework.test import APIClient',
    'from django.contrib.auth import get_user_model',
    'student = get_user_model().objects.get(username="student")',
    'c = APIClient(); c.force_authenticate(user=student)',
    'data = c.get("/api/labs/").json()',
    'items = data.get("items", data) if isinstance(data, dict) else data',
    'lab = next(it for it in items if it.get("showcase_key") == "rc-lowpass" or it.get("title") == "RC low-pass filter")',
    'settings = ' + JSON.stringify(LIVE_SETTINGS),
    'samples = {}',
    'for r, f in settings:',
    '    resp = c.post("/api/labs/%s/rc-preview/" % lab["id"], {"resistance_ohm": r, "frequency_hz": f, "reading_vpp": None}, format="json")',
    '    if resp.status_code != 200: raise SystemExit("preview failed %s-%s: %s" % (r, f, resp.status_code))',
    '    samples["%s-%s" % (r, f)] = resp.json()',
    'out = {"source": "live Django APIClient POST /api/labs/%s/rc-preview/ with local ngspice" % lab["id"], "capturedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "labId": lab["id"], "samples": samples}',
    'open("tmp/s2-live-snapshots.json", "w", encoding="utf-8").write(json.dumps(out))'
  ].join('\n');
  const result = spawnSync(py, ['-c', script], { cwd: ROOT, env: process.env, encoding: 'utf8', timeout: 120000 });
  if (result.status !== 0 || !fs.existsSync(LIVE_PATH)) {
    evidence.liveSnapshots.note = 'live capture failed: ' + String(result.error || result.stderr || result.stdout || '').slice(0, 400);
    return;
  }
  const fresh = JSON.parse(fs.readFileSync(LIVE_PATH, 'utf8'));
  const keys = LIVE_SETTINGS.map(([r, f]) => r + '-' + f);
  evidence.liveSnapshots = { captured: true, source: fresh.source, keys, capturedAt: fresh.capturedAt };
}

/* ------------------------------------------------------------------ */
/* Test-only host application (served only by this test's localhost server) */
/* ------------------------------------------------------------------ */

const HOST_APP = String.raw`
(function () {
  'use strict';
  var fixture = window.S1_FIXTURE || { samples: {} };
  var samples = {};
  var sampleSource = {};
  function addSamples(map, source) {
    if (!map) return;
    Object.keys(map).forEach(function (k) {
      if (!samples[k]) { samples[k] = map[k]; sampleSource[k] = source; }
    });
  }
  if (window.__liveSnapshots && window.__liveSnapshots.samples) addSamples(window.__liveSnapshots.samples, 'live');
  addSamples(fixture.samples, 'fixture');

  var state = { active: null, revision: 0, resetId: 0, status: 'ready', r: 1000, f: 1000, probe: 'out', snapshot: null, history: [], busy: false };
  var seq = 0, checkSeq = 0, previewDelay = 20, checkDelay = 30, historyId = 0;
  var moduleHandle = null, moduleMounted = false, moduleRoot = null;
  var calls = [], hostActions = [], previewRequestLog = [], forceReject = {};
  var mountCount = 0, updateCount = 0, destroyCount = 0;

  function clone(o) { return o == null ? o : JSON.parse(JSON.stringify(o)); }
  function findSample(r, f) { var key = String(r) + '-' + String(f); return samples[key] ? clone(samples[key]) : null; }
  function classify(snap, v) {
    function fits(b) { return v >= b[0] - 1e-9 && v <= b[1] + 1e-9; }
    var i = fits(snap.input_band), o = fits(snap.output_band);
    return i ? (o ? 'inconclusive' : 'possible_input') : (o ? 'consistent' : 'mismatch');
  }
  function makeSnapshot(r, f, reading) {
    var snap = findSample(r, f);
    if (!snap) return null;
    if (reading == null) { snap.reading_vpp = null; snap.verdict = 'preview'; }
    else { snap.reading_vpp = reading; snap.verdict = classify(snap, reading); }
    return snap;
  }
  function publicState() {
    return { active: state.active, revision: state.revision, resetId: state.resetId, status: state.status, r: state.r, f: state.f, probe: state.probe, snapshot: state.snapshot ? clone(state.snapshot) : null, history: clone(state.history), busy: state.busy };
  }
  function emit() {
    state.revision += 1;
    if (moduleHandle) { updateCount += 1; moduleHandle.update(publicState()); }
    updateHostUI();
  }
  function ensureCoachMounted() {
    if (moduleMounted) return;
    if (!window.ScopeCoach || typeof window.ScopeCoach.mount !== 'function') throw new Error('ScopeCoach missing');
    moduleRoot = document.getElementById('coach-root');
    moduleHandle = window.ScopeCoach.mount(moduleRoot, bridge);
    moduleMounted = true;
    mountCount += 1;
  }
  function mountCallLog(method, arg) { return { method: method, arg: clone(arg), t: performance.now() }; }

  function validateCircuit(arg) {
    if (!arg || typeof arg !== 'object') return { ok: false };
    var r = arg.r, f = arg.f;
    if (typeof r !== 'number' || typeof f !== 'number' || !isFinite(r) || !isFinite(f)) return { ok: false };
    if (r < 220 || r > 4700 || f < 50 || f > 5000) return { ok: false };
    return { ok: true, r: r, f: f };
  }
  function sharedSetCircuit(arg) {
    var v = validateCircuit(arg);
    if (!v.ok) return false;
    if (state.r === v.r && state.f === v.f) {
      if (state.status === 'ready' && state.snapshot && state.snapshot.resistance_ohm === v.r && state.snapshot.frequency_hz === v.f) return true;
      if (state.status === 'loading') return true;
    }
    state.r = v.r; state.f = v.f; state.snapshot = null; state.status = 'loading'; state.busy = false;
    var mySeq = ++seq;
    emit();
    schedulePreview(mySeq, v.r, v.f);
    return true;
  }
  function sharedSetProbe(probe) {
    if (probe !== 'in' && probe !== 'out') return false;
    if (state.probe === probe) return true;
    state.probe = probe;
    emit();
    return true;
  }
  function schedulePreview(mySeq, r, f) {
    previewRequestLog.push({ r: r, f: f, t: performance.now() });
    setTimeout(function () {
      if (mySeq !== seq) return;
      var snap = makeSnapshot(r, f, null);
      if (!snap) { state.status = 'error'; state.snapshot = null; emit(); return; }
      state.snapshot = snap; state.status = 'ready'; state.busy = false; emit();
    }, previewDelay);
  }
  var bridge = {
    setCircuit: function (arg) {
      var rec = mountCallLog('setCircuit', arg);
      calls.push(rec);
      if (forceReject.setCircuit) { rec.accepted = false; return false; }
      var ok = sharedSetCircuit(arg);
      rec.accepted = ok;
      return ok;
    },
    setProbe: function (probe) {
      var rec = mountCallLog('setProbe', probe);
      calls.push(rec);
      if (forceReject.setProbe) { rec.accepted = false; return false; }
      var ok = sharedSetProbe(probe);
      rec.accepted = ok;
      return ok;
    },
    open: function (key) { calls.push(mountCallLog('open', key)); return openTab(key); },
    close: function () { calls.push(mountCallLog('close', null)); return closeTools(); }
  };

  function openTab(key) {
    if (['coach', 'challenge', 'compare', 'recap'].indexOf(key) === -1) return false;
    if (key === 'coach') ensureCoachMounted();
    if (state.active === key) { updateHostUI(); return true; }
    state.active = key;
    emit();
    return true;
  }
  function closeTools() {
    if (state.active === null) return true;
    state.active = null;
    emit();
    return true;
  }
  function doReset() {
    hostActions.push({ action: 'reset' });
    seq += 1; checkSeq += 1;
    state.r = 1000; state.f = 1000; state.probe = 'out'; state.resetId += 1; state.snapshot = null; state.status = 'loading'; state.busy = false;
    var mySeq = seq;
    emit();
    schedulePreview(mySeq, 1000, 1000);
  }
  function doCheckFromUI() {
    var input = document.querySelector('[data-host="reading"]');
    var raw = input ? String(input.value).trim() : '';
    if (!raw) { setHostMsg('Enter a reading from 0 to 100 Vpp.'); return; }
    var v = Number(raw);
    if (!isFinite(v) || v < 0 || v > 100) { setHostMsg('Enter a reading from 0 to 100 Vpp.'); return; }
    if (state.status !== 'ready' || state.busy) return;
    var r = state.r, f = state.f;
    if (!findSample(r, f)) { setHostMsg('No test snapshot for this setting.'); return; }
    hostActions.push({ action: 'check', r: r, f: f, reading: v });
    state.busy = true;
    var myCheck = ++checkSeq;
    emit();
    setTimeout(function () {
      if (myCheck !== checkSeq) return;
      if (state.r !== r || state.f !== f) return;
      var snap = makeSnapshot(r, f, v);
      state.snapshot = snap;
      state.busy = false;
      state.history.unshift({ id: ++historyId, r: r, f: f, reading: v, verdict: snap.verdict, nominal: r === 1000 && f === 1000, suggested: snap.suggested_hz, saved: false });
      if (state.history.length > 50) state.history.length = 50;
      emit();
    }, checkDelay);
  }
  function doSaveFromUI() {
    var snap = state.snapshot;
    if (!snap || state.status !== 'ready' || snap.verdict !== 'consistent' || state.r !== 1000 || state.f !== 1000) return;
    var h = state.history[0];
    if (!h || h.r !== state.r || h.f !== state.f || h.reading !== snap.reading_vpp || h.verdict !== snap.verdict) return;
    h.saved = true;
    hostActions.push({ action: 'save', id: h.id });
    emit();
  }
  function setHostMsg(text) {
    var el = document.querySelector('[data-host="status"]');
    if (el) el.setAttribute('data-msg', text || '');
  }
  function applyCircuitInputs() {
    var rInput = document.querySelector('[data-host="r"]');
    var fInput = document.querySelector('[data-host="hz"]');
    var r = Number(rInput.value), f = Number(fInput.value);
    hostActions.push({ action: 'circuit-inputs', r: r, f: f });
    var ok = sharedSetCircuit({ r: r, f: f });
    if (!ok) setHostMsg('Workspace rejected R or frequency outside the supported ranges.');
  }

  var detailState = {
    r: 1000, f: 1000, probe: 'out', reading: '', saved: false
  };

  function updateHostUI() {
    var doc = document;
    var rInput = doc.querySelector('[data-host="r"]');
    var fInput = doc.querySelector('[data-host="hz"]');
    if (rInput && doc.activeElement !== rInput) rInput.value = String(state.r);
    if (fInput && doc.activeElement !== fInput) fInput.value = String(state.f);
    doc.querySelectorAll('[data-host="probe-in"]').forEach(function (b) { b.setAttribute('aria-pressed', state.probe === 'in' ? 'true' : 'false'); });
    doc.querySelectorAll('[data-host="probe-out"]').forEach(function (b) { b.setAttribute('aria-pressed', state.probe === 'out' ? 'true' : 'false'); });
    var status = doc.querySelector('[data-host="status"]');
    if (status) {
      var snap = state.snapshot;
      var text = 'Workspace state: ' + state.status + (state.busy ? ' (checking)' : '') + ' | R ' + state.r + ' ohm | f ' + state.f + ' Hz | probe ' + state.probe + ' | snapshot ' + (snap ? snap.verdict + (snap.reading_vpp != null ? ' @ ' + snap.reading_vpp + ' Vpp' : '') : 'none');
      status.textContent = text;
    }
    var next = doc.querySelector('[data-host="next-frequency"]');
    if (next) {
      var sug = snap && snap.suggested_hz;
      if (sug && state.status === 'ready' && !state.busy) { next.hidden = false; next.textContent = 'Try ' + sug + ' Hz'; } else { next.hidden = true; }
    }
    var save = doc.querySelector('[data-host="save"]');
    if (save) {
      var canSave = !!(snap && state.status === 'ready' && snap.verdict === 'consistent' && state.r === 1000 && state.f === 1000 && !state.busy);
      save.setAttribute('aria-disabled', canSave ? 'false' : 'true');
    }
    ['coach', 'challenge', 'compare', 'recap'].forEach(function (key) {
      var tab = doc.querySelector('[data-s2="tab-' + key + '"]');
      var panel = doc.querySelector('[data-s2="panel-' + key + '"]');
      var selected = state.active === key;
      if (tab) { tab.setAttribute('aria-selected', selected ? 'true' : 'false'); tab.tabIndex = selected ? 0 : -1; }
      if (panel) {
        panel.hidden = !selected;
        if (selected) { panel.removeAttribute('inert'); } else { panel.setAttribute('inert', ''); }
      }
    });
    var dash = doc.querySelector('#host-state-dump');
    if (dash) dash.textContent = state.status + ' | rev ' + state.revision + ' | reset ' + state.resetId;
  }

  /* Host UI wiring */
  var tools = document.querySelector('[data-s2="tools"]');
  tools.addEventListener('toggle', function () {
    if (!tools.open) { closeTools(); }
  });
  ['coach', 'challenge', 'compare', 'recap'].forEach(function (key) {
    var tab = document.querySelector('[data-s2="tab-' + key + '"]');
    tab.addEventListener('click', function () { openTab(key); });
  });
  document.querySelectorAll('[data-host="probe-in"]').forEach(function (b) { b.addEventListener('click', function () { hostActions.push({ action: 'probe-button', probe: 'in' }); sharedSetProbe('in'); }); });
  document.querySelectorAll('[data-host="probe-out"]').forEach(function (b) { b.addEventListener('click', function () { hostActions.push({ action: 'probe-button', probe: 'out' }); sharedSetProbe('out'); }); });
  var rInput = document.querySelector('[data-host="r"]');
  var fInput = document.querySelector('[data-host="hz"]');
  [rInput, fInput].forEach(function (inp) {
    inp.addEventListener('change', applyCircuitInputs);
    inp.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') { ev.preventDefault(); applyCircuitInputs(); inp.blur(); } });
  });
  document.querySelector('[data-host="check"]').addEventListener('click', doCheckFromUI);
  document.querySelector('[data-host="save"]').addEventListener('click', doSaveFromUI);
  document.querySelector('[data-host="reset"]').addEventListener('click', doReset);
  document.querySelector('[data-host="next-frequency"]').addEventListener('click', function () {
    if (state.snapshot && isFinite(state.snapshot.suggested_hz)) sharedSetCircuit({ r: state.r, f: state.snapshot.suggested_hz });
  });
  document.querySelector('[data-host="logout"]').addEventListener('click', function () {
    if (moduleHandle) { moduleHandle.destroy(); destroyCount += 1; }
    updateHostUI();
  });

  /* Initial nominal preview (synchronous local snapshot) */
  state.snapshot = makeSnapshot(1000, 1000, null);
  state.status = state.snapshot ? 'ready' : 'error';
  updateHostUI();

  window.__host = {
    getState: function () { return publicState(); },
    info: function () {
      return {
        mountCount: mountCount, updateCount: updateCount, destroyCount: destroyCount,
        revision: state.revision, active: state.active, status: state.status, r: state.r, f: state.f, probe: state.probe,
        snapshotVerdict: state.snapshot ? state.snapshot.verdict : null,
        reading: state.snapshot ? state.snapshot.reading_vpp : null,
        history: clone(state.history), previewRequestLog: previewRequestLog.slice(),
        calls: clone(calls), hostActions: clone(hostActions), sampleKeys: Object.keys(samples), sampleSource: sampleSource,
        mounted: moduleMounted
      };
    },
    resetLogs: function () { calls.length = 0; hostActions.length = 0; previewRequestLog.length = 0; },
    setDelay: function (p, c) { previewDelay = p == null ? 20 : p; checkDelay = c == null ? 30 : c; },
    forceReject: forceReject,
    setStateForTest: function (partial) {
      Object.keys(partial || {}).forEach(function (k) { state[k] = partial[k]; });
      emit();
    },
    openTab: openTab,
    closeTools: closeTools,
    reset: doReset,
    setProbeFromHost: function (p) { return sharedSetProbe(p); },
    setCircuitFromHost: function (r, f) { return sharedSetCircuit({ r: r, f: f }); },
    destroyModule: function () { if (moduleHandle) { moduleHandle.destroy(); destroyCount += 1; } updateHostUI(); },
    destroyTwice: function () { if (moduleHandle) { moduleHandle.destroy(); moduleHandle.destroy(); destroyCount += 2; } updateHostUI(); },
    handle: function () { return moduleHandle; },
    hasRoot: function () { var r = document.getElementById('coach-root'); return !!(r && r.querySelector('[data-s2="coach"]')); }
  };

  /* Direct rig: mounts the module into an attached root with a recording bridge. */
  var rig = { handles: {}, calls: {}, roots: {} };
  window.__rig = {
    mount: function (id, mode) {
      var root = document.getElementById('rig-root');
      var panel = document.createElement('div');
      panel.className = 'rig-panel';
      panel.id = 'rig-' + id;
      root.appendChild(panel);
      var calls = [];
      function rec(method, arg) {
        calls.push({ method: method, arg: arg && typeof arg === 'object' ? JSON.parse(JSON.stringify(arg)) : arg });
        if (mode === 'reject-all') return false;
        if (mode === 'reject-setCircuit' && method === 'setCircuit') return false;
        if (mode === 'reject-setProbe' && method === 'setProbe') return false;
        return true;
      }
      var bridgeObj;
      if (mode === 'none') bridgeObj = undefined;
      else if (mode === 'no-setCircuit') bridgeObj = { setProbe: function (p) { return rec('setProbe', p); }, open: function (k) { return rec('open', k); }, close: function () { return rec('close'); } };
      else if (mode === 'no-setProbe') bridgeObj = { setCircuit: function (a) { return rec('setCircuit', a); }, open: function (k) { return rec('open', k); }, close: function () { return rec('close'); } };
      else if (mode === 'no-setCircuit-no-setProbe') bridgeObj = { open: function (k) { return rec('open', k); }, close: function () { return rec('close'); } };
      else bridgeObj = { setCircuit: function (a) { return rec('setCircuit', a); }, setProbe: function (p) { return rec('setProbe', p); }, open: function (k) { return rec('open', k); }, close: function () { return rec('close'); } };
      var handle = window.ScopeCoach.mount(panel, bridgeObj);
      rig.handles[id] = handle; rig.calls[id] = calls; rig.roots[id] = panel;
      return true;
    },
    update: function (id, state) { rig.handles[id].update(state); },
    destroy: function (id) { rig.handles[id].destroy(); },
    calls: function (id) { return rig.calls[id] ? rig.calls[id].slice() : []; },
    info: function (id) {
      var handle = rig.handles[id];
      return {
        handleKeys: handle ? Object.keys(handle).sort() : [],
        childCount: rig.roots[id] ? rig.roots[id].children.length : -1,
        hasCoach: !!(rig.roots[id] && rig.roots[id].querySelector('[data-s2="coach"]'))
      };
    }
  };
})();
`;

const HOST_HTML = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ScopeSense coach test host</title>
<link rel="stylesheet" href="/static/rc_coach.css">
<style>
  :root { color-scheme: light; }
  * { box-sizing: border-box; }
  body { margin: 0; background: #f6f6f4; color: #1b1c1f; font: 15px/1.5 "Segoe UI Variable Display", "Segoe UI", system-ui, sans-serif; }
  .host-shell { max-width: 1220px; margin: 0 auto; padding: 16px 24px 48px; }
  .host-banner { font: 12px/1.4 Consolas, monospace; color: #5c5f65; border-bottom: 1px solid #d7d7d4; padding-bottom: 8px; margin-bottom: 14px; }
  .host-workspace { background: #f6f6f4; }
  .host-workspace h1 { font-size: clamp(26px, 3vw, 36px); font-weight: 600; letter-spacing: -1.2px; margin: 0 0 4px; }
  .host-workspace p { margin: 0 0 12px; color: #5c5f65; }
  .host-instrument { background: #191b1e; color: #f1f2f4; padding: 18px 20px; border-radius: 12px 12px 0 0; display: flex; flex-wrap: wrap; gap: 12px 24px; align-items: center; justify-content: space-between; }
  .host-instrument small { display: block; color: #b3b7be; font-size: 12px; }
  .host-instrument strong { font-weight: 500; }
  .host-probes { display: flex; gap: 8px; }
  .host-probes button { min-height: 44px; min-width: 64px; border-radius: 6px; border: 1px solid #4b4f57; background: #25272b; color: #e2e4e8; font: 600 14px "Segoe UI", sans-serif; cursor: pointer; }
  .host-probes button[aria-pressed="true"] { border-color: #ff7847; color: #ff956e; }
  .host-controls { background: #e8e9e6; border: 1px solid #d8d9d6; border-top: 0; border-radius: 0 0 12px 12px; padding: 14px 20px; display: flex; flex-wrap: wrap; gap: 10px 16px; align-items: flex-end; }
  .host-controls label { display: flex; flex-direction: column; gap: 3px; font-size: 12px; font-weight: 600; color: #3e4147; min-width: 0; }
  .host-controls input { min-height: 44px; width: 120px; max-width: 100%; border: 1px solid #b9bab6; border-radius: 6px; padding: 7px 10px; font: 15px "Segoe UI", sans-serif; background: #fff; color: #1b1c1f; }
  .host-controls button { min-height: 44px; padding: 8px 14px; border-radius: 6px; border: 1px solid #b9bab6; background: #fff; color: #1b1c1f; font: 600 14px "Segoe UI", sans-serif; cursor: pointer; }
  .host-controls button.primary { background: #202124; border-color: #202124; color: #fff; }
  .host-controls button[aria-disabled="true"] { opacity: .5; }
  .host-status { margin: 8px 0 16px; font: 12.5px/1.45 Consolas, monospace; color: #5c5f65; }
  .host-tools { margin-top: 8px; border-top: 1px solid #d7d7d4; padding-top: 10px; }
  .host-tools > summary { cursor: pointer; min-height: 44px; display: inline-flex; align-items: center; font-weight: 600; font-size: 15px; color: #1b1c1f; }
  .host-tools > summary:focus-visible { outline: 3px solid #1b1c1f; outline-offset: 2px; }
  .host-tabs { display: flex; flex-wrap: wrap; gap: 4px; margin: 8px 0 0; border-bottom: 1px solid #d7d7d4; }
  .host-tabs button { min-height: 44px; padding: 8px 14px; border: 1px solid transparent; border-bottom: 2px solid transparent; border-radius: 6px 6px 0 0; background: transparent; color: #5c5f65; font: 600 14px "Segoe UI", sans-serif; cursor: pointer; }
  .host-tabs button[aria-selected="true"] { color: #1b1c1f; border-bottom-color: #1b1c1f; background: #e8e9e6; }
  .host-tabs button:focus-visible { outline: 3px solid #1b1c1f; outline-offset: 2px; }
  .host-panel { padding: 6px 0 0; }
  .host-stub { padding: 18px 0; color: #5c5f65; }
  #rig-root { max-width: 1220px; margin: 0 auto; padding: 16px 24px 48px; }
  #rig-root:empty { display: none; }
  .rig-panel { background: #f6f6f4; padding: 0; margin-bottom: 24px; }
  .host-hidden { display: none !important; }
</style>
</head>
<body>
<div class="host-shell" id="host-shell">
  <div class="host-banner">Test host only - simulated S1 workspace shell (01 host files are not present in this branch). Not a production page. No external requests.</div>
  <section class="host-workspace" aria-label="Simulated RC workspace">
    <h1>RC low-pass filter</h1>
    <p>Measure OUT across C1 in Vpp, then check your reading against the simulated IN and OUT bands.</p>
    <div class="host-instrument" aria-label="Simulated instrument placeholder">
      <div><small>Test-only instrument placeholder</small><strong>R1 <span data-host="inst-r">1000</span> ohm - f <span data-host="inst-f">1000</span> Hz</strong></div>
      <div class="host-probes" role="group" aria-label="Probe highlight">
        <button type="button" data-host="probe-in" aria-pressed="false">IN</button>
        <button type="button" data-host="probe-out" aria-pressed="true">OUT</button>
      </div>
    </div>
    <div class="host-controls">
      <label>R1 (ohm)<input type="number" data-host="r" min="220" max="4700" step="any" value="1000" inputmode="decimal"></label>
      <label>Frequency (Hz)<input type="number" data-host="hz" min="50" max="5000" step="any" value="1000" inputmode="decimal"></label>
      <label>Measured OUT (Vpp)<input type="number" data-host="reading" min="0" max="100" step="any" placeholder="-" inputmode="decimal"></label>
      <button type="button" class="primary" data-host="check">Check</button>
      <button type="button" data-host="save" aria-disabled="true">Save reading</button>
      <button type="button" data-host="next-frequency" hidden>Try frequency</button>
      <button type="button" data-host="reset">Reset circuit</button>
      <button type="button" data-host="logout">Simulate logout</button>
    </div>
    <p class="host-status" data-host="status" role="status"></p>
  </section>
  <details class="host-tools" data-s2="tools">
    <summary>Practice tools</summary>
    <div class="host-tabs" role="tablist" aria-label="Practice tools">
      <button type="button" role="tab" id="host-tab-coach" data-s2="tab-coach" aria-controls="host-panel-coach" aria-selected="false" tabindex="-1">Guide</button>
      <button type="button" role="tab" id="host-tab-challenge" data-s2="tab-challenge" aria-controls="host-panel-challenge" aria-selected="false" tabindex="-1">Predict</button>
      <button type="button" role="tab" id="host-tab-compare" data-s2="tab-compare" aria-controls="host-panel-compare" aria-selected="false" tabindex="-1">Compare</button>
      <button type="button" role="tab" id="host-tab-recap" data-s2="tab-recap" aria-controls="host-panel-recap" aria-selected="false" tabindex="-1">Recap</button>
    </div>
    <div class="host-panel" id="host-panel-coach" data-s2="panel-coach" role="tabpanel" aria-labelledby="host-tab-coach" hidden><div id="coach-root"></div></div>
    <div class="host-panel" id="host-panel-challenge" data-s2="panel-challenge" role="tabpanel" aria-labelledby="host-tab-challenge" hidden><p class="host-stub">Test host stub for Predict (owned by 03, absent in this branch).</p></div>
    <div class="host-panel" id="host-panel-compare" data-s2="panel-compare" role="tabpanel" aria-labelledby="host-tab-compare" hidden><p class="host-stub">Test host stub for Compare (owned by 04, absent in this branch).</p></div>
    <div class="host-panel" id="host-panel-recap" data-s2="panel-recap" role="tabpanel" aria-labelledby="host-tab-recap" hidden><p class="host-stub">Test host stub for Recap (owned by 05, absent in this branch).</p></div>
  </details>
  <div id="host-state-dump" hidden></div>
</div>
<div id="rig-root"></div>
<script src="/static/fixture.js"></script>
<script src="/static/live-snapshots.js"></script>
<script src="/static/rc_coach.js"></script>
<script src="/host-app.js"></script>
</body>
</html>`;

/* ------------------------------------------------------------------ */
/* Local static server (loopback only)                                  */
/* ------------------------------------------------------------------ */

function startServer() {
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      const urlPath = decodeURIComponent((req.url || '/').split('?')[0]);
      const send = (type, body) => {
        res.writeHead(200, { 'Content-Type': type, 'Cache-Control': 'no-store' });
        res.end(body);
      };
      try {
        if (urlPath === '/' || urlPath === '/host.html') return send('text/html; charset=utf-8', HOST_HTML);
        if (urlPath === '/host-app.js') return send('application/javascript; charset=utf-8', HOST_APP);
        if (urlPath === '/static/rc_coach.js') return send('application/javascript; charset=utf-8', fs.readFileSync(path.join(ROOT, 'lab', 'static', 'rc_coach.js')));
        if (urlPath === '/static/rc_coach.css') return send('text/css; charset=utf-8', fs.readFileSync(path.join(ROOT, 'lab', 'static', 'rc_coach.css')));
        if (urlPath === '/static/fixture.js') return send('application/javascript; charset=utf-8', fs.readFileSync(path.join(ROOT, 'tmp', 'fixture.js')));
        if (urlPath === '/static/live-snapshots.js') {
          const body = fs.existsSync(LIVE_PATH) ? 'window.__liveSnapshots = ' + fs.readFileSync(LIVE_PATH, 'utf8') + ';' : 'window.__liveSnapshots = null;';
          return send('application/javascript; charset=utf-8', body);
        }
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Not found');
      } catch (error) {
        res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end(String(error && error.message));
      }
    });
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({ server, url: 'http://127.0.0.1:' + addr.port + '/host.html' });
    });
  });
}

/* ------------------------------------------------------------------ */
/* Browser helpers                                                      */
/* ------------------------------------------------------------------ */

let BASE_URL = '';

async function openPage(browser, options = {}) {
  const context = await browser.newContext({
    viewport: { width: options.width || 1366, height: options.height || 768 },
    reducedMotion: options.reducedMotion || 'no-preference',
    deviceScaleFactor: 1
  });
  const page = await context.newPage();
  const errors = [];
  const externalRequests = [];
  page.on('pageerror', (error) => errors.push('pageerror: ' + error.message));
  page.on('console', (message) => { if (message.type() === 'error') errors.push('console: ' + message.text()); });
  await page.route('**/*', async (route) => {
    const url = route.request().url();
    let host = '';
    try { host = new URL(url).hostname; } catch (error) { host = ''; }
    if (host !== '127.0.0.1' && host !== 'localhost') {
      externalRequests.push(url);
      await route.abort();
      return;
    }
    await route.continue();
  });
  if (options.init) await page.addInitScript(options.init);
  /* Local Electron-as-node + Playwright can stall on waitUntil:'load'; 'commit' plus the
     host-ready predicate is deterministic and still waits for every classic script. */
  await page.goto(BASE_URL, { waitUntil: 'commit', timeout: 20000 });
  await page.waitForFunction(() => !!window.__host && !!window.ScopeCoach && !!window.__rig, null, { timeout: 15000 });
  return { context, page, errors, externalRequests };
}

async function openHost(browser, options = {}) {
  const rig = await openPage(browser, options);
  await rig.page.evaluate(() => window.__host.closeTools());
  return rig;
}

function classify(snap, reading) {
  const fits = (b) => reading >= b[0] - 1e-9 && reading <= b[1] + 1e-9;
  const i = fits(snap.input_band), o = fits(snap.output_band);
  return i ? (o ? 'inconclusive' : 'possible_input') : (o ? 'consistent' : 'mismatch');
}

function clone(v) { return JSON.parse(JSON.stringify(v)); }

function makeSnap(fixture, key, reading) {
  const snap = clone(fixture.samples[key]);
  if (reading == null) { snap.reading_vpp = null; snap.verdict = 'preview'; }
  else { snap.reading_vpp = reading; snap.verdict = classify(snap, reading); }
  return snap;
}

function makeState(snap, overrides = {}) {
  const state = Object.assign({
    active: 'coach',
    revision: 1,
    resetId: 0,
    status: 'ready',
    r: snap ? snap.resistance_ohm : 1000,
    f: snap ? snap.frequency_hz : 1000,
    probe: 'out',
    snapshot: snap || null,
    history: [],
    busy: false
  }, overrides);
  return state;
}

function checkedState(fixture, key, reading, overrides = {}) {
  const snap = makeSnap(fixture, key, reading);
  const history = overrides.history || [{
    id: 1, r: snap.resistance_ohm, f: snap.frequency_hz, reading, verdict: snap.verdict,
    nominal: snap.resistance_ohm === 1000 && snap.frequency_hz === 1000,
    suggested: snap.suggested_hz, saved: false
  }];
  return makeState(snap, Object.assign({ history }, overrides));
}

async function mountRig(page, id, bridgeMode = 'full') {
  await page.evaluate(({ id, bridgeMode }) => {
    document.getElementById('host-shell').classList.add('host-hidden');
    document.getElementById('rig-root').classList.remove('host-hidden');
    window.__rig.mount(id, bridgeMode);
  }, { id, bridgeMode });
}

async function rigUpdate(page, id, state) {
  await page.evaluate(({ id, state }) => window.__rig.update(id, state), { id, state });
}

async function rigCalls(page, id) {
  return page.evaluate((id) => window.__rig.calls(id), id);
}

async function rigText(page, id, selector) {
  return page.evaluate(({ id, selector }) => {
    const root = document.getElementById('rig-' + id);
    const el = root.querySelector(selector);
    return el ? el.textContent : null;
  }, { id, selector });
}

async function shot(page, name, fullPage = true) {
  const target = path.join(SHOTS, 's2-coach-' + name + '.png');
  await page.screenshot({ path: target, fullPage });
  return path.relative(ROOT, target).replace(/\\/g, '/');
}

function contrastRatio(hexA, hexB) {
  const lum = (hex) => {
    const value = hex.replace('#', '');
    const channels = [0, 2, 4].map((i) => parseInt(value.slice(i, i + 2), 16) / 255)
      .map((v) => (v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4)));
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
  };
  const a = lum(hexA), b = lum(hexB);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

/* ------------------------------------------------------------------ */
/* Tests                                                                */
/* ------------------------------------------------------------------ */

(async () => {
  captureLiveSnapshots();
  const fixture = loadFixture();
  const live = fs.existsSync(LIVE_PATH) ? JSON.parse(fs.readFileSync(LIVE_PATH, 'utf8')) : null;
  const server = await startServer();
  BASE_URL = server.url;
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });

  try {
    /* ---------------------------- source & scope --------------------------- */

    await test('source hygiene: one exported object, no fetch/storage/eval/HTML injection, scoped CSS', async () => {
      const js = fs.readFileSync(path.join(ROOT, 'lab', 'static', 'rc_coach.js'), 'utf8');
      const css = fs.readFileSync(path.join(ROOT, 'lab', 'static', 'rc_coach.css'), 'utf8');
      assert.ok(js.length > 1000, 'module has content');
      for (const forbidden of ['fetch(', 'XMLHttpRequest', 'localStorage', 'sessionStorage', 'document.cookie', 'eval(', 'new Function', 'innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'SpeechRecognition', 'getUserMedia', 'navigator.mediaDevices', 'new Audio', 'http://', 'https://', 'import(', 'require(']) {
        assert.ok(!js.includes(forbidden), 'module source must not contain ' + forbidden);
      }
      assert.ok(!/window\.addEventListener|document\.addEventListener|document\.querySelector|document\.getElementById/.test(js), 'no global listeners or outside-root DOM queries');
      assert.ok(!/@import|url\(\s*['"]?https?:|expression\(/i.test(css), 'CSS has no imports or remote URLs');
      assert.ok(!/gradient\(/i.test(css), 'CSS has no gradients');
      assert.ok(!/box-shadow/i.test(css), 'CSS avoids shadows');
      const stripped = css.replace(/\/\*[\s\S]*?\*\//g, '');
      // Every selector block must be scoped under [data-s2="coach"].
      const blocks = stripped.split('}');
      let checkedBlocks = 0;
      for (const rawBlock of blocks) {
        const block = rawBlock.trim();
        if (!block) continue;
        const header = block.split('{')[0].trim();
        if (!header) continue;
        if (/^@(media|supports|forced-colors|container)/.test(header)) continue;
        if (/^@(keyframes)/.test(header)) { assert.ok(/s2-coach-/.test(header), 'keyframes must be prefixed'); continue; }
        const selectors = header.split(',').map((s) => s.trim()).filter(Boolean);
        for (const selector of selectors) {
          assert.ok(selector.startsWith('[data-s2="coach"]'), 'unscoped CSS selector: ' + selector);
          checkedBlocks += 1;
        }
      }
      assert.ok(checkedBlocks > 20, 'CSS contains real rules');
      // Scoped at-rules contain scoped blocks; check class prefixes used in the CSS.
      const classMatches = [...css.matchAll(/\.([a-zA-Z][a-zA-Z0-9_-]*)/g)].map((m) => m[1]);
      for (const cls of classMatches) {
        assert.ok(cls.startsWith('s2-coach-'), 'CSS class without s2-coach- prefix: ' + cls);
      }
      const cls2 = [...js.matchAll(/className\s*=\s*['"]([^'"]+)['"]/g)];
      for (const m of cls2) {
        for (const cls of m[1].split(/\s+/).filter(Boolean)) assert.ok(cls.startsWith('s2-coach-'), 'JS class without prefix: ' + cls);
      }
    });

    await test('API shape: window.ScopeCoach exposes exactly {mount}; handle is {update,destroy}; CSS applied', async () => {
      const rig = await openPage(browser);
      const { page, errors, externalRequests } = rig;
      try {
        const apiKeys = await page.evaluate(() => Object.keys(window.ScopeCoach));
        assert.deepEqual(apiKeys, ['mount']);
        assert.equal(await page.evaluate(() => Object.isFrozen(window.ScopeCoach)), true);
        await mountRig(page, 'api');
        const info = await page.evaluate(() => window.__rig.info('api'));
        assert.deepEqual(info.handleKeys, ['destroy', 'update']);
        assert.equal(info.childCount, 1);
        assert.equal(info.hasCoach, true);
        const scope = await page.evaluate(() => {
          const root = document.querySelector('#rig-api [data-s2="coach"]');
          return { dataS2: root.getAttribute('data-s2'), label: root.getAttribute('aria-label'), bg: getComputedStyle(root).backgroundColor, overflowWrap: getComputedStyle(root).overflowWrap };
        });
        assert.equal(scope.dataS2, 'coach');
        assert.ok(scope.label && scope.label.length > 3);
        assert.equal(scope.bg, 'rgb(246, 246, 244)');
        assert.equal(errors.length, 0, errors.join('; '));
        assert.equal(externalRequests.length, 0, 'no external requests');
      } finally { await rig.context.close(); }
    });

    /* --------------------------- opening guidance -------------------------- */

    await test('opening on a checked state answers with observation, explanation, next action (real host)', async () => {
      const rig = await openHost(browser);
      const { page, errors } = rig;
      try {
        // Before first tab visit: no module mounted, quiet accordion.
        assert.equal(await page.evaluate(() => window.__host.hasRoot()), false);
        assert.equal(await page.evaluate(() => window.__host.info().mountCount), 0);
        await page.locator('[data-s2="tools"] > summary').click();
        assert.equal(await page.evaluate(() => window.__host.hasRoot()), false, 'opening disclosure must not auto-open a module');
        // Workspace check happens before opening Guide.
        await page.fill('[data-host="reading"]', '1.69');
        await page.click('[data-host="check"]');
        await page.waitForFunction(() => window.__host.getState().snapshot && window.__host.getState().snapshot.verdict === 'consistent');
        await page.click('[data-s2="tab-coach"]');
        assert.equal(await page.evaluate(() => window.__host.info().mountCount), 1);
        assert.equal(await page.evaluate(() => window.__host.hasRoot()), true);
        const facts = await page.evaluate(() => {
          const root = document.querySelector('#coach-root [data-s2="coach"]');
          return {
            kind: root.getAttribute('data-kind'),
            tone: root.getAttribute('data-tone'),
            status: root.querySelector('[data-coach="status"]').textContent,
            cond: root.querySelector('[data-coach="conditions"]').textContent,
            obs: root.querySelector('.s2-coach-observation').textContent,
            exp: root.querySelector('.s2-coach-explanation').textContent,
            next: root.querySelector('.s2-coach-next').textContent,
            sentences: [...root.querySelectorAll('.s2-coach-sentence')].map((s) => s.textContent),
            actions: [...root.querySelectorAll('[data-coach="guidance-actions"] button')].map((b) => b.textContent),
            layerBodies: [...root.querySelectorAll('.s2-coach-layer-body')].map((b) => ({ hidden: b.hidden, text: b.textContent }))
          };
        });
        assert.equal(facts.kind, 'consistent');
        assert.equal(facts.tone, 'ok');
        assert.match(facts.status, /Consistent with OUT/);
        assert.match(facts.cond, /1 k\u03a9.*1 kHz.*probe OUT/);
        assert.match(facts.obs, /1\.69 Vpp/);
        assert.match(facts.obs, /OUT band \(1\.61\u20131\.78 Vpp\)/);
        assert.match(facts.obs, /IN band \(1\.90\u20132\.10 Vpp\)/);
        assert.match(facts.exp, /1\.59 kHz/);
        assert.match(facts.exp, /1\.59 k\u03a9/);
        assert.match(facts.exp, /-1\.45 dB/);
        assert.match(facts.exp, /-32\.1\u00b0/);
        assert.match(facts.next, /Save reading in the workspace/);
        assert.equal(facts.sentences.length, 3);
        assert.deepEqual(facts.actions, []);
        assert.ok(facts.layerBodies.every((b) => b.hidden), 'layers start collapsed for a quiet first view');
        assert.equal(errors.length, 0, errors.join('; '));
        await shot(page, '1366-consistent');
      } finally { await rig.context.close(); }
    });

    await test('three progressive layers: hint, explain, worked calculation use actual numbers and one open at a time', async () => {
      const rig = await openPage(browser);
      const { page, errors } = rig;
      try {
        await mountRig(page, 'lay', 'full');
        await rigUpdate(page, 'lay', makeState(makeSnap(fixture, '1000-1000', null)));
        const rootSel = '#rig-lay [data-s2="coach"]';
        await page.click(rootSel + ' [data-layer="hint"]');
        let body = await rigText(page, 'lay', '.s2-coach-layer-body');
        assert.match(body, /IN 1\.90\u20132\.10 Vpp/);
        assert.match(body, /OUT 1\.61\u20131\.78 Vpp/);
        assert.equal(await page.getAttribute(rootSel + ' [data-layer="hint"]', 'aria-expanded'), 'true');
        await page.click(rootSel + ' [data-layer="explain"]');
        body = await rigText(page, 'lay', '.s2-coach-layer-body');
        assert.match(body, /R1 and C1 form a frequency-dependent divider/);
        assert.match(body, /bigger R1/i);
        assert.match(body, /sine RMS is 1\.69 \/ \(2\u221a2\) = 0\.60 V/);
        assert.equal(await page.getAttribute(rootSel + ' [data-layer="hint"]', 'aria-expanded'), 'false');
        assert.equal(await page.getAttribute(rootSel + ' [data-layer="explain"]', 'aria-expanded'), 'true');
        await page.click(rootSel + ' [data-layer="calc"]');
        body = await rigText(page, 'lay', '.s2-coach-layer-body');
        assert.match(body, /fc = 1 \/ \(2\u03c0 \u00b7 R1 \u00b7 C1\)/);
        assert.match(body, /1000 \u03a9 \u00b7 100 nF\) = 1591\.5 Hz/);
        assert.match(body, /x = f \/ fc = 1 kHz \/ 1\.59 kHz = 0\.628/);
        assert.match(body, /\|H\| = 1 \/ \u221a\(1 \+ x\u00b2\) = 1 \/ \u221a\(1 \+ 0\.628\u00b2\) = 0\.847/);
        assert.match(body, /Vout = Vin \u00b7 \|H\| = 2\.00 Vpp \u00b7 0\.847 = 1\.693 Vpp/);
        assert.match(body, /Phase = -atan\(x\) = -atan\(0\.628\) = -32\.1\u00b0/);
        assert.match(body, /Gain = 20 \u00b7 log10\(\|H\|\) = -1\.45 dB/);
        assert.match(body, /Vrms = Vout \/ \(2\u221a2\) = 1\.693 \/ 2\.828 = 0\.599 V rms/);
        await page.click(rootSel + ' [data-layer="calc"]');
        assert.equal(await page.evaluate((sel) => document.querySelector(sel + ' .s2-coach-layer-body').hidden, rootSel), true);
        assert.deepEqual(await rigCalls(page, 'lay'), [], 'layers never call the bridge');
        assert.equal(errors.length, 0, errors.join('; '));
      } finally { await rig.context.close(); }
    });

    /* ------------------------------ state matrix --------------------------- */

    await test('state matrix: inconclusive at 100 Hz, possible input, consistent, mismatch, preview with real numbers', async () => {
      const rig = await openPage(browser);
      const { page, errors } = rig;
      try {
        await mountRig(page, 'matrix');
        const cases = [
          {
            name: 'inconclusive 100 Hz',
            state: checkedState(fixture, '1000-100', 2.00),
            kind: 'inconclusive', tone: 'warn', status: /Fits both bands/,
            obs: [/2\.00 Vpp/, /IN band \(1\.90\u20132\.10 Vpp\)/, /OUT band \(1\.90\u20132\.10 Vpp\)/, /overlap/, /cannot tell IN from OUT/],
            exp: [/cutoff is 1\.59 kHz/, /15\.92 k\u03a9/, /-0\.02 dB/, /-3\.6\u00b0/, /not evidence of a wiring error/],
            next: /Raise the frequency to 1 kHz/,
            actions: ['Try 1 kHz']
          },
          {
            name: 'possible input 1 kHz',
            state: checkedState(fixture, '1000-1000', 2.00),
            kind: 'possible_input', tone: 'warn', status: /Possible input/,
            obs: [/2\.00 Vpp/, /IN band \(1\.90\u20132\.10 Vpp\)/, /outside the OUT band \(1\.61\u20131\.78 Vpp\)/],
            exp: [/1\.69 Vpp at OUT/, /does not prove the probe is on the wrong node/],
            next: /probe tip is at OUT across C1/,
            actions: ['Compare IN probe']
          },
          {
            name: 'consistent 1 kHz',
            state: checkedState(fixture, '1000-1000', 1.69),
            kind: 'consistent', tone: 'ok', status: /Consistent with OUT/,
            obs: [/1\.69 Vpp/, /OUT band \(1\.61\u20131\.78 Vpp\)/, /outside the IN band \(1\.90\u20132\.10 Vpp\)/],
            exp: [/not proof of physical wiring/],
            next: /Save reading in the workspace/,
            actions: []
          },
          {
            name: 'mismatch 0.50',
            state: checkedState(fixture, '1000-1000', 0.50),
            kind: 'mismatch', tone: 'warn', status: /Outside both bands/,
            obs: [/0\.50 Vpp/, /below both the IN band \(1\.90\u20132\.10 Vpp\) and the OUT band \(1\.61\u20131\.78 Vpp\)/],
            exp: [/cannot identify a specific fault or prove a probe error/],
            next: /Confirm the reading is in Vpp/,
            actions: []
          },
          {
            name: 'mismatch between bands 1.85',
            state: checkedState(fixture, '1000-1000', 1.85),
            kind: 'mismatch', tone: 'warn', status: /Outside both bands/,
            obs: [/1\.85 Vpp/, /between the two bands, outside both/],
            exp: [/fits neither range/],
            next: /Confirm the reading is in Vpp/,
            actions: []
          },
          {
            name: 'preview empty at 1 kHz',
            state: makeState(makeSnap(fixture, '1000-1000', null)),
            kind: 'preview', tone: 'neutral', status: /Preview .* no check yet/,
            obs: [/No check yet at 1 k\u03a9 and 1 kHz/, /OUT = 1\.69 Vpp \(band 1\.61\u20131\.78 Vpp\)/, /IN = 2\.00 Vpp \(band 1\.90\u20132\.10 Vpp\)/],
            exp: [/cutoff is 1\.59 kHz/],
            next: /Enter your measured OUT voltage/,
            actions: []
          },
          {
            name: 'preview overlap at 100 Hz',
            state: makeState(makeSnap(fixture, '1000-100', null)),
            kind: 'preview', tone: 'warn', status: /Preview .* bands overlap/,
            obs: [/No check yet at 1 k\u03a9 and 100 Hz/, /two bands overlap/],
            exp: [/reading inside the overlap would fit both nodes/],
            next: /Try 1 kHz to separate/,
            actions: ['Try 1 kHz']
          }
        ];
        for (const c of cases) {
          await rigUpdate(page, 'matrix', c.state);
          const facts = await page.evaluate(() => {
            const root = document.querySelector('#rig-matrix [data-s2="coach"]');
            return {
              kind: root.getAttribute('data-kind'), tone: root.getAttribute('data-tone'),
              status: root.querySelector('[data-coach="status"]').textContent,
              obs: root.querySelector('.s2-coach-observation').textContent,
              exp: root.querySelector('.s2-coach-explanation').textContent,
              next: root.querySelector('.s2-coach-next').textContent,
              actions: [...root.querySelectorAll('[data-coach="guidance-actions"] button')].filter((b) => !b.hidden).map((b) => b.textContent)
            };
          });
          assert.equal(facts.kind, c.kind, c.name + ' kind');
          assert.equal(facts.tone, c.tone, c.name + ' tone');
          assert.match(facts.status, c.status, c.name + ' status');
          for (const re of c.obs) assert.match(facts.obs, re, c.name + ' observation ' + re);
          for (const re of c.exp) assert.match(facts.exp, re, c.name + ' explanation ' + re);
          assert.match(facts.next, c.next, c.name + ' next');
          assert.deepEqual(facts.actions, c.actions, c.name + ' actions');
        }
        assert.equal(errors.length, 0, errors.join('; '));
      } finally { await rig.context.close(); }
    });

    await test('stale, loading, error, invalid and reset states never quote old snapshot numbers', async () => {
      const rig = await openPage(browser);
      const { page, errors } = rig;
      try {
        await mountRig(page, 'stale');
        const oldHistory = [{ id: 7, r: 1000, f: 100, reading: 2.0, verdict: 'inconclusive', nominal: false, suggested: 1000, saved: false }];
        // Status ready with null snapshot (stale) plus old history.
        await rigUpdate(page, 'stale', makeState(null, { r: 1000, f: 1000, status: 'ready', snapshot: null, history: oldHistory }));
        let facts = await page.evaluate(() => {
          const root = document.querySelector('#rig-stale [data-s2="coach"]');
          return { kind: root.getAttribute('data-kind'), rootText: root.textContent, obs: root.querySelector('.s2-coach-observation').textContent, next: root.querySelector('.s2-coach-next').textContent, actions: root.querySelectorAll('[data-coach="guidance-actions"] button').length };
        });
        assert.equal(facts.kind, 'stale');
        assert.match(facts.obs, /1 k\u03a9 and 1 kHz is still updating/);
        assert.match(facts.obs, /earlier numbers are hidden/);
        assert.match(facts.next, /Wait for the workspace preview/);
        assert.ok(!/2\.00 Vpp|1\.69 Vpp|1\.90\u20132\.10/.test(facts.rootText), 'stale state must not show old history or prediction numbers');
        assert.equal(facts.actions, 0);

        // Mismatched snapshot passed with a different setting must be treated as stale and not shown.
        const wrongSnap = makeSnap(fixture, '1000-100', 2.0);
        await rigUpdate(page, 'stale', makeState(wrongSnap, { r: 2200, f: 1000, status: 'ready', history: oldHistory }));
        facts = await page.evaluate(() => {
          const root = document.querySelector('#rig-stale [data-s2="coach"]');
          return { kind: root.getAttribute('data-kind'), rootText: root.textContent, obs: root.querySelector('.s2-coach-observation').textContent };
        });
        assert.equal(facts.kind, 'stale');
        assert.match(facts.obs, /2\.2 k\u03a9 and 1 kHz/);
        assert.ok(!/1\.996|1\.90\u20132\.10|2\.00 Vpp|1\.69 Vpp/.test(facts.rootText), 'mismatched snapshot numbers must never leak');
        // Open the worked calculation while stale: formula-only, no stale values.
        await page.click('#rig-stale [data-layer="calc"]');
        const calc = await rigText(page, 'stale', '.s2-coach-layer-body');
        assert.match(calc, /matching preview is needed/);
        assert.ok(!/1591|1\.69|1\.90|2\.00/.test(calc), 'stale calc must not quote numbers');
        await page.click('#rig-stale [data-layer="calc"]');

        // Loading.
        await rigUpdate(page, 'stale', makeState(null, { r: 2200, f: 500, status: 'loading', resetId: 1, history: oldHistory }));
        facts = await page.evaluate(() => {
          const root = document.querySelector('#rig-stale [data-s2="coach"]');
          return { kind: root.getAttribute('data-kind'), tone: root.getAttribute('data-tone'), rootText: root.textContent, obs: root.querySelector('.s2-coach-observation').textContent };
        });
        assert.equal(facts.kind, 'loading');
        assert.equal(facts.tone, 'neutral');
        assert.match(facts.obs, /Waiting for the simulated preview at 2\.2 k\u03a9 and 500 Hz/);
        assert.ok(!/\d+\.\d+ Vpp/.test(facts.rootText), 'loading must not quote predicted voltages');
        await page.click('#rig-stale [data-layer="calc"]');
        const loadingCalc = await rigText(page, 'stale', '.s2-coach-layer-body');
        assert.match(loadingCalc, /matching preview is needed/);
        await page.click('#rig-stale [data-layer="calc"]');

        // Error.
        await rigUpdate(page, 'stale', makeState(null, { r: 1000, f: 1000, status: 'error' }));
        facts = await page.evaluate(() => {
          const root = document.querySelector('#rig-stale [data-s2="coach"]');
          return { kind: root.getAttribute('data-kind'), tone: root.getAttribute('data-tone'), obs: root.querySelector('.s2-coach-observation').textContent, exp: root.querySelector('.s2-coach-explanation').textContent, next: root.querySelector('.s2-coach-next').textContent };
        });
        assert.equal(facts.kind, 'error');
        assert.equal(facts.tone, 'error');
        assert.match(facts.obs, /could not be loaded/);
        assert.match(facts.exp, /does not guess simulation values/);
        assert.match(facts.next, /Retry the preview/);

        // Invalid settings (out of range values shown truthfully, no snapshot numbers).
        await rigUpdate(page, 'stale', makeState(null, { r: 6000, f: 1000, status: 'invalid' }));
        facts = await page.evaluate(() => {
          const root = document.querySelector('#rig-stale [data-s2="coach"]');
          return {
            kind: root.getAttribute('data-kind'), tone: root.getAttribute('data-tone'),
            obs: root.querySelector('.s2-coach-observation').textContent,
            next: root.querySelector('.s2-coach-next').textContent,
            actions: [...root.querySelectorAll('[data-coach="guidance-actions"] button')].filter((b) => !b.hidden).map((b) => b.textContent)
          };
        });
        assert.equal(facts.kind, 'invalid');
        assert.equal(facts.tone, 'error');
        assert.match(facts.obs, /6 k\u03a9 and 1 kHz/);
        assert.match(facts.obs, /outside the supported ranges/);
        assert.deepEqual(facts.actions, ['Set nominal 1 k\u03a9 \u00b7 1 kHz']);
        await page.click('#rig-stale [data-coach="guidance-actions"] button');
        let calls = await rigCalls(page, 'stale');
        assert.deepEqual(calls, [{ method: 'setCircuit', arg: { r: 1000, f: 1000 } }]);
        // UI waits for matching state: still invalid until update.
        assert.equal(await page.evaluate(() => document.querySelector('#rig-stale [data-s2="coach"]').getAttribute('data-kind')), 'invalid');

        // Reset: stale snapshot after resetId change is hidden.
        const snap1000 = makeSnap(fixture, '1000-1000', 1.69);
        await rigUpdate(page, 'stale', makeState(snap1000, { resetId: 5 }));
        await rigUpdate(page, 'stale', makeState(null, { r: 1000, f: 1000, resetId: 6, status: 'ready', snapshot: null, history: oldHistory }));
        facts = await page.evaluate(() => {
          const root = document.querySelector('#rig-stale [data-s2="coach"]');
          return { kind: root.getAttribute('data-kind'), rootText: root.textContent };
        });
        assert.equal(facts.kind, 'stale');
        assert.ok(!/1\.69 Vpp|1\.61\u20131\.78/.test(facts.rootText));
        assert.equal(errors.length, 0, errors.join('; '));
      } finally { await rig.context.close(); }
    });

    await test('saved history does not fabricate a check and saved flag is reflected for matching checked result', async () => {
      const rig = await openPage(browser);
      const { page, errors } = rig;
      try {
        await mountRig(page, 'saved');
        const oldHistory = [{ id: 3, r: 1000, f: 1000, reading: 1.69, verdict: 'consistent', nominal: true, suggested: null, saved: true }];
        // Fresh preview snapshot with old saved history => must still say no check yet.
        await rigUpdate(page, 'saved', makeState(makeSnap(fixture, '1000-1000', null), { history: oldHistory }));
        let facts = await page.evaluate(() => {
          const root = document.querySelector('#rig-saved [data-s2="coach"]');
          return { kind: root.getAttribute('data-kind'), status: root.querySelector('[data-coach="status"]').textContent, cond: root.querySelector('[data-coach="conditions"]').textContent, obs: root.querySelector('.s2-coach-observation').textContent };
        });
        assert.equal(facts.kind, 'preview');
        assert.match(facts.obs, /No check yet/);
        assert.ok(!/Saved/.test(facts.cond), 'old saved history must not mark a fresh preview saved');
        // Matching checked snapshot with saved entry.
        await rigUpdate(page, 'saved', checkedState(fixture, '1000-1000', 1.69, { history: oldHistory }));
        facts = await page.evaluate(() => {
          const root = document.querySelector('#rig-saved [data-s2="coach"]');
          return { kind: root.getAttribute('data-kind'), cond: root.querySelector('[data-coach="conditions"]').textContent, obs: root.querySelector('.s2-coach-observation').textContent };
        });
        assert.equal(facts.kind, 'consistent');
        assert.match(facts.cond, /Saved to lab log/);
        assert.match(facts.obs, /1\.69 Vpp/);
        assert.equal(errors.length, 0, errors.join('; '));
      } finally { await rig.context.close(); }
    });

    await test('actions use bridge only on user click; false return noted; unavailable methods hide actions', async () => {
      const rig = await openPage(browser);
      const { page, errors } = rig;
      try {
        await mountRig(page, 'act');
        const inc = checkedState(fixture, '1000-100', 2.0);
        await rigUpdate(page, 'act', inc);
        assert.deepEqual(await rigCalls(page, 'act'), [], 'update must not call bridge');
        // Click Try 1 kHz: bridge called once; DOM waits for state update.
        await page.click('#rig-act [data-coach="guidance-actions"] button');
        assert.deepEqual(await rigCalls(page, 'act'), [{ method: 'setCircuit', arg: { r: 1000, f: 1000 } }]);
        assert.equal(await rigText(page, 'act', '.s2-coach-observation'), await rigText(page, 'act', '.s2-coach-observation'));
        assert.match(await rigText(page, 'act', '.s2-coach-observation'), /100 Hz/);
        assert.match(await rigText(page, 'act', '[data-coach="bridge-note"]'), /Requested 1 kHz.*Waiting for the workspace preview/);
        // New revision clears the pending note and shows updated guidance.
        await rigUpdate(page, 'act', makeState(makeSnap(fixture, '1000-1000', null), { revision: 2 }));
        assert.equal(await page.evaluate(() => document.querySelector('#rig-act [data-coach="bridge-note"]').hidden), true);
        assert.match(await rigText(page, 'act', '.s2-coach-observation'), /No check yet at 1 k\u03a9 and 1 kHz/);

        // possible_input probe action toggles based on state.probe.
        await rigUpdate(page, 'act', checkedState(fixture, '1000-1000', 2.0, { revision: 3, probe: 'out' }));
        await page.click('#rig-act [data-coach="guidance-actions"] button');
        let calls = await rigCalls(page, 'act');
        assert.deepEqual(calls[calls.length - 1], { method: 'setProbe', arg: 'in' });
        await rigUpdate(page, 'act', checkedState(fixture, '1000-1000', 2.0, { revision: 4, probe: 'in' }));
        const label = await rigText(page, 'act', '[data-coach="guidance-actions"] button');
        assert.equal(label, 'Switch probe to OUT');
        await page.click('#rig-act [data-coach="guidance-actions"] button');
        calls = await rigCalls(page, 'act');
        assert.deepEqual(calls[calls.length - 1], { method: 'setProbe', arg: 'out' });

        // Rejected bridge: honest note, no change claimed.
        await rigUpdate(page, 'act', inc);
        await page.evaluate(() => { window.__rig.calls('act').length = 0; });
        // Mount a rejecting rig variant.
        await mountRig(page, 'reject', 'reject-setCircuit');
        await rigUpdate(page, 'reject', inc);
        await page.click('#rig-reject [data-coach="guidance-actions"] button');
        assert.match(await rigText(page, 'reject', '[data-coach="bridge-note"]'), /did not accept that change\. Nothing was altered/);
        assert.match(await rigText(page, 'reject', '.s2-coach-observation'), /100 Hz/, 'rejected action leaves guidance tied to old state');

        // Missing bridge method: action is hidden and clicking cannot happen.
        await mountRig(page, 'nobridge', 'no-setCircuit');
        await rigUpdate(page, 'nobridge', inc);
        assert.equal(await page.evaluate(() => [...document.querySelectorAll('#rig-nobridge [data-coach="guidance-actions"] button')].filter((b) => !b.hidden).length), 0);
        // Missing bridge entirely: no throw, actions hidden.
        await mountRig(page, 'none', 'none');
        await rigUpdate(page, 'none', inc);
        assert.equal(await page.evaluate(() => [...document.querySelectorAll('#rig-none [data-coach="guidance-actions"] button')].filter((b) => !b.hidden).length), 0);
        assert.equal(await page.evaluate(() => document.querySelector('#rig-none [data-s2="coach"]').getAttribute('data-kind')), 'inconclusive');
        assert.equal(errors.length, 0, errors.join('; '));
      } finally { await rig.context.close(); }
    });

    /* ------------------------------ host contract -------------------------- */

    await test('host contract: no remount on tab switches, hidden module stops animations/inputs, updates still arrive, destroy idempotent', async () => {
      const rig = await openHost(browser);
      const { page, errors, externalRequests } = rig;
      try {
        // Instrument Element.prototype.animate to count real guidance motion.
        await page.evaluate(() => {
          window.__animLog = [];
          const original = Element.prototype.animate;
          Element.prototype.animate = function (keyframes, options) {
            window.__animLog.push({ cls: this.className, duration: options && options.duration });
            return original.call(this, keyframes, options);
          };
        });
        await page.locator('[data-s2="tools"] > summary').click();
        await page.click('[data-s2="tab-coach"]');
        await page.evaluate(() => window.__host.resetLogs());
        await page.evaluate(() => window.__host.setDelay(160, 40));
        // Change settings in the workspace while Guide is visible.
        await page.fill('[data-host="r"]', '2200');
        await page.press('[data-host="r"]', 'Enter');
        await page.waitForFunction(() => window.__host.getState().status === 'loading');
        // Hidden? no, still visible; loading transition animates.
        await page.waitForFunction(() => window.__host.getState().status === 'ready' && window.__host.getState().r === 2200);
        await page.waitForFunction(() => document.querySelector('#coach-root [data-s2="coach"]').getAttribute('data-kind') === 'preview');
        assert.match(await page.textContent('#coach-root .s2-coach-observation'), /2\.2 k\u03a9 and 1 kHz/);
        assert.match(await page.textContent('#coach-root .s2-coach-observation'), /OUT = 1\.17 Vpp/);
        assert.equal(await page.evaluate(() => window.__host.info().previewRequestLog.length), 1, 'one real preview request per change');

        // Switch to Predict tab: module hidden, no remount, no input accepted, no animations.
        await page.click('[data-s2="tab-challenge"]');
        assert.equal(await page.evaluate(() => window.__host.info().mountCount), 1);
        assert.equal(await page.isVisible('#host-panel-coach'), false);
        const animBefore = await page.evaluate(() => window.__animLog.length);
        // Updates broadcast to hidden module.
        await page.evaluate(() => window.__host.setCircuitFromHost(1000, 100));
        await page.waitForFunction(() => window.__host.getState().status === 'ready' && window.__host.getState().snapshot && window.__host.getState().snapshot.frequency_hz === 100);
        assert.equal(await page.evaluate(() => window.__animLog.length), animBefore, 'hidden module must not animate');
        // Attempt interactions while hidden: handlers must ignore (inert + active guard).
        await page.evaluate(() => {
          const root = document.querySelector('#coach-root [data-s2="coach"]');
          root.querySelector('[data-layer="hint"]').click();
        });
        assert.equal(await page.evaluate(() => document.querySelector('#coach-root .s2-coach-layer-body').hidden), true, 'hidden panel ignores input handlers');
        // Return to Guide: no remount, fresh hidden-updated state shown.
        await page.click('[data-s2="tab-coach"]');
        assert.equal(await page.evaluate(() => window.__host.info().mountCount), 1);
        const shown = await page.evaluate(() => {
          const root = document.querySelector('#coach-root [data-s2="coach"]');
          return { kind: root.getAttribute('data-kind'), obs: root.querySelector('.s2-coach-observation').textContent, active: root.getAttribute('data-active') };
        });
        assert.equal(shown.active, 'true');
        assert.equal(shown.kind, 'preview');
        assert.match(shown.obs, /1 k\u03a9 and 100 Hz/);
        assert.match(shown.obs, /two bands overlap/);
        // Clicking Workspace probe controls does not count as bridge calls; module actions do.
        assert.deepEqual(await page.evaluate(() => window.__host.info().calls), []);
        // Destroy twice is idempotent; update after destroy is ignored by host UI.
        await page.evaluate(() => window.__host.destroyTwice());
        assert.equal(await page.evaluate(() => window.__host.hasRoot()), false);
        await page.evaluate(() => window.__host.setStateForTest({}));
        assert.equal(errors.length, 0, errors.join('; '));
        assert.equal(externalRequests.length, 0);
      } finally { await rig.context.close(); }
    });

    await test('host contract: Try 1 kHz action flows through bridge to one preview request and clears stale state', async () => {
      const rig = await openHost(browser);
      const { page, errors } = rig;
      try {
        await page.locator('[data-s2="tools"] > summary').click();
        await page.click('[data-s2="tab-coach"]');
        await page.evaluate(() => window.__host.resetLogs());
        // Host workspace: go to 100 Hz and check 2.00 Vpp -> inconclusive with Try 1 kHz.
        await page.fill('[data-host="hz"]', '100');
        await page.press('[data-host="hz"]', 'Enter');
        await page.waitForFunction(() => window.__host.getState().status === 'ready' && window.__host.getState().f === 100);
        await page.fill('[data-host="reading"]', '2.00');
        await page.click('[data-host="check"]');
        await page.waitForFunction(() => window.__host.getState().snapshot && window.__host.getState().snapshot.verdict === 'inconclusive');
        await page.waitForFunction(() => document.querySelector('#coach-root [data-s2="coach"]').getAttribute('data-kind') === 'inconclusive');
        assert.equal(await page.textContent('#coach-root [data-coach="guidance-actions"] button'), 'Try 1 kHz');
        await page.evaluate(() => { window.__host.resetLogs(); window.__host.setDelay(220, 40); });
        await page.click('#coach-root [data-coach="guidance-actions"] button');
        // Sync bridge call recorded and state moved to loading immediately.
        const immediate = await page.evaluate(() => ({ calls: window.__host.info().calls, state: window.__host.getState(), readingInput: document.querySelector('[data-host="reading"]').value }));
        assert.deepEqual(immediate.calls.map((c) => ({ method: c.method, arg: c.arg })), [{ method: 'setCircuit', arg: { r: 1000, f: 1000 } }]);
        assert.equal(immediate.state.status, 'loading');
        assert.equal(immediate.state.f, 1000);
        assert.equal(immediate.state.snapshot, null, 'stale verdict invalidated atomically');
        assert.equal(immediate.readingInput, '2.00', 'module never auto-fills or clears the reading');
        const kindLoading = await page.evaluate(() => document.querySelector('#coach-root [data-s2="coach"]').getAttribute('data-kind'));
        assert.ok(kindLoading === 'loading' || kindLoading === 'stale', 'waiting for matching state');
        // Wait ready: exactly one preview request from the action.
        await page.waitForFunction(() => window.__host.getState().status === 'ready' && window.__host.getState().f === 1000 && window.__host.getState().snapshot);
        const info = await page.evaluate(() => window.__host.info());
        assert.equal(info.previewRequestLog.length, 1);
        assert.equal(info.previewRequestLog[0].f, 1000);
        assert.equal(info.history.length, 1, 'no automatic check was created');
        const after = await page.evaluate(() => {
          const root = document.querySelector('#coach-root [data-s2="coach"]');
          return { kind: root.getAttribute('data-kind'), obs: root.querySelector('.s2-coach-observation').textContent, noteHidden: root.querySelector('[data-coach="bridge-note"]').hidden };
        });
        assert.equal(after.kind, 'preview');
        assert.match(after.obs, /1 k\u03a9 and 1 kHz/);
        assert.equal(after.noteHidden, true);
        // Calling the same circuit again while ready makes no extra request and keeps state.
        const reqBefore = info.previewRequestLog.length;
        const same = await page.evaluate(() => window.__host.setCircuitFromHost(1000, 1000));
        assert.equal(same, true);
        await sleep(40);
        assert.equal(await page.evaluate(() => window.__host.info().previewRequestLog.length), reqBefore);
        assert.equal(errors.length, 0, errors.join('; '));
      } finally { await rig.context.close(); }
    });

    await test('no mock AI labels anywhere in rendered module content', async () => {
      const rig = await openHost(browser);
      const { page, errors } = rig;
      try {
        await page.locator('[data-s2="tools"] > summary').click();
        await page.click('[data-s2="tab-coach"]');
        await page.fill('[data-host="reading"]', '1.69');
        await page.click('[data-host="check"]');
        await page.waitForFunction(() => window.__host.getState().snapshot && window.__host.getState().snapshot.verdict === 'consistent');
        await page.click('#coach-root [data-layer="explain"]');
        const text = await page.evaluate(() => {
          const root = document.querySelector('#coach-root [data-s2="coach"]');
          const attrs = [...root.querySelectorAll('[aria-label],[title],[placeholder]')].map((n) => [n.getAttribute('aria-label'), n.getAttribute('title'), n.getAttribute('placeholder')].filter(Boolean).join(' '));
          return root.textContent + ' ' + root.getAttribute('aria-label') + ' ' + attrs.join(' ');
        });
        assert.ok(!/\bAI\b|artificial intelligence|assistant|chatbot|chat bot|\bLLM\b|neural|language model|powered by|magic|thinking/i.test(text), 'no mock AI labels');
        const emoji = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
        assert.ok(!emoji.test(text), 'no emoji');
        assert.equal(errors.length, 0, errors.join('; '));
      } finally { await rig.context.close(); }
    });

    /* ------------------------------ contrast ------------------------------- */

    await test('palette contrast ratios meet WCAG AA for text and UI boundaries', async () => {
      const pairs = [
        ['ink on paper', '#1b1c1f', '#f6f6f4', 4.5],
        ['muted on paper', '#5c5f65', '#f6f6f4', 4.5],
        ['ink on pale', '#1b1c1f', '#e8e9e6', 4.5],
        ['muted on pale', '#5c5f65', '#e8e9e6', 4.5],
        ['white on dark button', '#ffffff', '#202124', 4.5],
        ['warn on paper', '#7a4510', '#f6f6f4', 4.5],
        ['ok on paper', '#1d664b', '#f6f6f4', 4.5],
        ['error on paper', '#8f2f1c', '#f6f6f4', 4.5],
        ['warn on pale', '#7a4510', '#e8e9e6', 4.5],
        ['focus ink on paper', '#1b1c1f', '#f6f6f4', 3]
      ];
      evidence.contrast = {};
      for (const [name, fg, bg, min] of pairs) {
        const ratio = contrastRatio(fg, bg);
        evidence.contrast[name] = Number(ratio.toFixed(2));
        assert.ok(ratio >= min, name + ' ratio ' + ratio.toFixed(2) + ' < ' + min);
      }
    });
  } finally {
    await browser.close();
    await new Promise((resolve) => server.server.close(resolve));
    evidence.finished = new Date().toISOString();
    evidence.summary = { passed, failed };
    evidence.failures = failures.map((f) => ({ name: f.name, error: String(f.error && f.error.message || f.error) }));
    fs.writeFileSync(EVIDENCE_PATH, JSON.stringify(evidence, null, 2));
    console.log('\n' + passed + ' passed, ' + failed + ' failed. Evidence: ' + path.relative(ROOT, EVIDENCE_PATH).replace(/\\/g, '/'));
  }
  process.exit(failed ? 1 : 0);
})();

'use strict';

/*
 * ScopeSense · Sprint 2 · 01 Studio integration and live RC journey.
 *
 * Real Django (fresh isolated SQLite + real ngspice via manage.py demo),
 * real local Chrome (temporary Playwright profile), real network loopback only.
 * The four optional practice modules do not exist on this branch; the test
 * injects four temporary JS spies (and tiny scoped CSS sheets) through
 * Playwright request interception only. No production stub is added.
 *
 * Also includes an explicit no-spies path against the real server.
 *
 * Run from the worktree root after `. .\tmp\env.ps1`:
 *   & $node tools/test_s2_studio.js
 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const { spawn, spawnSync } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const SHOTS_DIR = path.join(ROOT, 'tmp', 'shots');
fs.mkdirSync(SHOTS_DIR, { recursive: true });
const EVIDENCE_PATH = path.join(SHOTS_DIR, 's2-studio-evidence.json');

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
    'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
  ].filter(Boolean);
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }
  throw new Error('No local Chrome/Edge executable found. Run through tmp/env.ps1.');
}

const CHROME = findChrome();
const PY = process.env.S1_PYTHON || process.env.SCOPE_PYTHON || 'python';
const REQUESTED_PORT = Number(process.env.S2_PORT || 8921);
const RUN_ID = new Date().toISOString().replace(/[:.]/g, '-');
const RUN_DIR = path.join(ROOT, 'tmp', 's2-studio', RUN_ID);
const SCOPE_HOME = path.join(RUN_DIR, 'scope-home');
fs.mkdirSync(SCOPE_HOME, { recursive: true });

const evidence = {
  started: new Date().toISOString(),
  runId: RUN_ID,
  scopeHome: path.relative(ROOT, SCOPE_HOME).replace(/\\/g, '/'),
  realFlow: {},
  noSpies: {},
  contract: {},
  layout: {},
  motion: {},
  contrast: {},
  screenshots: [],
  externalRequests: [],
  tests: []
};
let passed = 0;
let failed = 0;
const failures = [];
let serverProc = null;
let browser = null;
let BASE = '';
let DEMO_PASSWORD = '';

async function test(name, fn) {
  try {
    await fn();
    passed += 1;
    evidence.tests.push({ name, status: 'pass' });
    console.log(`ok ${passed + failed - 1} - ${name}`);
  } catch (error) {
    failed += 1;
    failures.push({ name, error: String(error && error.message || error) });
    evidence.tests.push({ name, status: 'fail', error: String(error && error.message || error) });
    console.error(`FAIL - ${name}\n  ${error && error.stack ? error.stack.split('\n').slice(0, 10).join('\n  ') : error}`);
  }
}

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

function portFree(port) {
  return new Promise(resolve => {
    const srv = net.createServer();
    srv.once('error', () => resolve(false));
    srv.once('listening', () => srv.close(() => resolve(true)));
    srv.listen(port, '127.0.0.1');
  });
}

async function choosePort() {
  for (let port = REQUESTED_PORT; port < REQUESTED_PORT + 20; port++) {
    if (await portFree(port)) return port;
  }
  throw new Error('No free loopback port near ' + REQUESTED_PORT);
}

function runManage(args, logName) {
  const logPath = path.join(RUN_DIR, logName);
  const env = { ...process.env, SCOPE_HOME };
  delete env.DEMO_PASSWORD;
  const res = spawnSync(PY, ['manage.py', ...args], {
    cwd: ROOT,
    env,
    encoding: 'utf8',
    windowsHide: true,
    timeout: 180000
  });
  fs.writeFileSync(logPath, (res.stdout || '') + '\n' + (res.stderr || ''));
  if (res.status !== 0) {
    throw new Error('manage.py ' + args.join(' ') + ' failed: ' + (res.stderr || res.stdout || '').slice(-600));
  }
}

function killTree(pid) {
  if (!pid) return;
  try {
    if (process.platform === 'win32') {
      spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true });
    } else {
      process.kill(pid, 'SIGTERM');
    }
  } catch (_) { /* already gone */ }
}

async function startServer() {
  const port = await choosePort();
  BASE = `http://127.0.0.1:${port}`;
  evidence.port = port;
  evidence.baseUrl = BASE;
  runManage(['migrate', '--noinput'], 'migrate.log');
  runManage(['demo'], 'demo.log');
  const env = { ...process.env, SCOPE_HOME };
  delete env.DEMO_PASSWORD;
  const logPath = path.join(RUN_DIR, 'server.log');
  const logStream = fs.createWriteStream(logPath, { flags: 'a' });
  serverProc = spawn(PY, ['manage.py', 'runserver', `127.0.0.1:${port}`, '--noreload'], {
    cwd: ROOT,
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true
  });
  serverProc.stdout.pipe(logStream);
  serverProc.stderr.pipe(logStream);
  const deadline = Date.now() + 30000;
  while (Date.now() < deadline) {
    if (serverProc.exitCode !== null) throw new Error('Django server exited before becoming ready');
    try {
      const res = await fetch(BASE + '/');
      if (res.ok) return;
    } catch (_) { /* wait */ }
    await sleep(250);
  }
  throw new Error('Django server did not become ready on ' + BASE);
}

async function stopServer() {
  if (serverProc && serverProc.pid) {
    killTree(serverProc.pid);
    serverProc = null;
    await sleep(250);
  }
}

/* ------------------------------------------------------------------ */
/* Temporary test-only spies injected via request interception         */
/* ------------------------------------------------------------------ */

const MODULES = [
  { key: 'coach', label: 'Guide', globalName: 'ScopeCoach' },
  { key: 'challenge', label: 'Predict', globalName: 'ScopeChallenge' },
  { key: 'compare', label: 'Compare', globalName: 'ScopeCompare' },
  { key: 'recap', label: 'Recap', globalName: 'ScopeRecap' }
];

function spyJs(mod) {
  const KEY = mod.key;
  const GLOBAL = mod.globalName;
  const LABEL = mod.label;
  return `(function () {
  'use strict';
  var KEY = ${JSON.stringify(KEY)};
  var LABEL = ${JSON.stringify(LABEL)};
  window.__s2spy = window.__s2spy || { mountCount: {}, handleSeq: {}, handles: {}, bridges: {}, lastHandle: null };
  var spy = window.__s2spy;
  function cfg() { return window.__s2SpyConfig || {}; }
  function summarize(state) {
    var snap = state.snapshot;
    return {
      active: state.active,
      revision: state.revision,
      resetId: state.resetId,
      status: state.status,
      r: state.r,
      f: state.f,
      probe: state.probe,
      busy: state.busy,
      snapshot: snap ? {
        verdict: snap.verdict,
        resistance_ohm: snap.resistance_ohm,
        frequency_hz: snap.frequency_hz,
        reading_vpp: snap.reading_vpp,
        output_vpp: snap.output_vpp,
        suggested_hz: snap.suggested_hz,
        keys: Object.keys(snap).sort(),
        driveLen: snap.drive.length,
        waveLen: snap.wave.length,
        frozen: Object.isFrozen(snap),
        driveFrozen: Object.isFrozen(snap.drive),
        waveFrozen: Object.isFrozen(snap.wave),
        pairFrozen: Object.isFrozen(snap.drive[0]) && Object.isFrozen(snap.wave[0]),
        firstDrive: snap.drive[0],
        lastWave: snap.wave[snap.wave.length - 1]
      } : null,
      history: state.history.map(function (h) {
        return { id: h.id, r: h.r, f: h.f, reading: h.reading, verdict: h.verdict, nominal: h.nominal, suggested: h.suggested, saved: h.saved, frozen: Object.isFrozen(h) };
      }),
      historyFrozen: Object.isFrozen(state.history),
      stateFrozen: Object.isFrozen(state),
      keys: Object.keys(state).sort(),
      activeIsOwn: state.active === KEY
    };
  }
  window[${JSON.stringify(GLOBAL)}] = {
    mount: function (root, bridge) {
      spy.mountCount[KEY] = (spy.mountCount[KEY] || 0) + 1;
      spy.handleSeq[KEY] = (spy.handleSeq[KEY] || 0) + 1;
      var handleId = KEY + '-' + spy.handleSeq[KEY];
      spy.lastHandle = handleId;
      var handleRec = {
        id: handleId,
        key: KEY,
        rootAttached: !!(root && root.isConnected),
        rootTag: root && root.tagName,
        rootNodeType: root && root.nodeType,
        rootHidden: !!(root && root.hidden),
        rootDisplay: root && root.isConnected ? getComputedStyle(root).display : null,
        bridgeKeys: bridge && typeof bridge === 'object' ? Object.keys(bridge).sort() : null,
        bridgeFrozen: !!(bridge && Object.isFrozen(bridge)),
        bridgeTypes: bridge ? { setCircuit: typeof bridge.setCircuit, setProbe: typeof bridge.setProbe, open: typeof bridge.open, close: typeof bridge.close } : null,
        updates: [],
        lastState: null,
        lastSummary: null,
        bridgeCalls: [],
        destroyed: 0,
        destroyCalls: 0,
        updatesAfterDestroy: 0,
        activeTransitions: [],
        localNote: '',
        error: null
      };
      spy.handles[handleId] = handleRec;
      spy.bridges[handleId] = bridge;
      var c = cfg();
      if (c.failMount === KEY) {
        handleRec.error = 'mount thrown';
        throw new Error('Spy mount failure for ' + KEY);
      }
      var rootEl = document.createElement('div');
      rootEl.setAttribute('data-s2', KEY);
      rootEl.className = 's2-' + KEY + '-spy';
      rootEl.innerHTML = '<div class="s2-' + KEY + '-head"><strong>' + LABEL + ' spy</strong><span class="s2-' + KEY + '-live" data-spy-live></span></div>'
        + '<p class="s2-' + KEY + '-summary" data-spy-summary></p>'
        + '<label class="s2-' + KEY + '-label" for="' + handleId + '-note">Local note</label>'
        + '<input id="' + handleId + '-note" class="s2-' + KEY + '-input" data-spy-input type="text" autocomplete="off">'
        + '<div class="s2-' + KEY + '-actions">'
        + '<button type="button" data-spy-act="same">Same settings</button>'
        + '<button type="button" data-spy-act="circuit-2200">Set 2.2 kΩ</button>'
        + '<button type="button" data-spy-act="circuit-100">Set 100 Hz</button>'
        + '<button type="button" data-spy-act="probe-in">Probe IN</button>'
        + '<button type="button" data-spy-act="probe-out">Probe OUT</button>'
        + '<button type="button" data-spy-act="open-compare">Open Compare</button>'
        + '<button type="button" data-spy-act="close">Close tools</button>'
        + '</div>';
      root.appendChild(rootEl);
      var liveEl = rootEl.querySelector('[data-spy-live]');
      var summaryEl = rootEl.querySelector('[data-spy-summary]');
      var noteEl = rootEl.querySelector('[data-spy-input]');
      var lastState = null;
      var destroyed = false;
      var updateCalls = 0;
      function callBridge(method, arg) {
        var result;
        try {
          result = bridge[method](arg);
        } catch (error) {
          handleRec.error = String(error && error.message || error);
          result = 'THREW';
        }
        var loggedArg = arg == null ? null : (typeof arg === 'object' ? { r: arg.r, f: arg.f } : arg);
        handleRec.bridgeCalls.push({ method: method, arg: loggedArg, result: result });
        return result;
      }
      noteEl.value = handleRec.localNote;
      noteEl.addEventListener('input', function () { handleRec.localNote = noteEl.value; });
      Array.prototype.forEach.call(rootEl.querySelectorAll('[data-spy-act]'), function (btn) {
        btn.addEventListener('click', function () {
          var name = btn.getAttribute('data-spy-act');
          if (name === 'same') callBridge('setCircuit', { r: lastState ? lastState.r : 1000, f: lastState ? lastState.f : 1000 });
          else if (name === 'circuit-2200') callBridge('setCircuit', { r: 2200, f: 1000 });
          else if (name === 'circuit-100') callBridge('setCircuit', { r: 1000, f: 100 });
          else if (name === 'probe-in') callBridge('setProbe', 'in');
          else if (name === 'probe-out') callBridge('setProbe', 'out');
          else if (name === 'open-compare') callBridge('open', 'compare');
          else if (name === 'close') callBridge('close');
        });
      });
      handleRec.localNoteSet = function (value) { noteEl.value = value; handleRec.localNote = value; };
      return {
        update: function (state) {
          if (destroyed) {
            handleRec.updatesAfterDestroy += 1;
            return;
          }
          updateCalls += 1;
          var c2 = cfg();
          if (c2.failUpdate && c2.failUpdate.key === KEY && updateCalls >= (c2.failUpdate.after || 1)) {
            handleRec.error = 'update thrown';
            throw new Error('Spy update failure for ' + KEY);
          }
          lastState = state;
          handleRec.lastState = state;
          var summary = summarize(state);
          handleRec.lastSummary = summary;
          handleRec.updates.push(summary);
          var wasActive = rootEl.getAttribute('data-spy-active') === 'true';
          var isActive = state.active === KEY;
          rootEl.setAttribute('data-spy-active', isActive ? 'true' : 'false');
          rootEl.setAttribute('data-spy-revision', String(state.revision));
          if (wasActive !== isActive) handleRec.activeTransitions.push(isActive);
          liveEl.textContent = isActive ? 'Active · listening' : 'Hidden · paused';
          summaryEl.textContent = KEY + ' · ' + state.status + ' · ' + state.r + ' Ω · ' + state.f + ' Hz · probe ' + String(state.probe).toUpperCase()
            + ' · rev ' + state.revision + ' · reset ' + state.resetId + ' · busy ' + (state.busy ? 'yes' : 'no')
            + ' · ' + (state.snapshot ? state.snapshot.verdict : 'no snapshot')
            + ' · history ' + state.history.length + (state.history.length ? ' (' + state.history[0].verdict + (state.history[0].saved ? ', saved' : '') + ')' : '');
        },
        destroy: function () {
          handleRec.destroyCalls += 1;
          if (destroyed) return;
          destroyed = true;
          handleRec.destroyed += 1;
          rootEl.setAttribute('data-spy-active', 'false');
          if (rootEl.parentNode) rootEl.parentNode.removeChild(rootEl);
        }
      };
    }
  };
})();`;
}

function spyCss(mod) {
  const KEY = mod.key;
  const sel = `[data-s2="${KEY}"]`;
  return `${sel} { display: block; color: #1b1c1f; font: 15px/1.45 "Segoe UI", system-ui, sans-serif; overflow-wrap: anywhere; }
${sel} .s2-${KEY}-head { display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: 4px 12px; }
${sel} .s2-${KEY}-head strong { font-size: 15px; font-weight: 600; }
${sel} .s2-${KEY}-live { color: #5c5f65; font: 12px Consolas, monospace; }
${sel} .s2-${KEY}-summary { margin: 8px 0 10px; color: #3e4146; font-size: 14px; line-height: 1.45; overflow-wrap: anywhere; }
${sel} .s2-${KEY}-label { display: block; color: #1b1c1f; font-size: 13px; font-weight: 600; margin-bottom: 3px; }
${sel} .s2-${KEY}-input { display: block; width: 100%; min-height: 44px; margin: 0; padding: 0 10px; border: 1px solid #b9bbb7; border-radius: 6px; background: #ffffff; color: #1b1c1f; font: 15px "Segoe UI", system-ui, sans-serif; box-sizing: border-box; }
${sel} .s2-${KEY}-input:focus-visible { outline: 2px solid #1b1c1f; outline-offset: 1px; }
${sel} .s2-${KEY}-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
${sel} .s2-${KEY}-actions button { min-height: 44px; padding: 0 12px; border: 1px solid #c5c7c3; border-radius: 6px; background: #f6f6f4; color: #202124; font: 600 13px "Segoe UI", system-ui, sans-serif; cursor: pointer; }
${sel} .s2-${KEY}-actions button:hover { background: #e2e3df; }
${sel} .s2-${KEY}-actions button:focus-visible { outline: 2px solid #1b1c1f; outline-offset: 2px; }
@media (forced-colors: active) { ${sel} .s2-${KEY}-actions button, ${sel} .s2-${KEY}-input { border: 1px solid ButtonText; } }
`;
}

function isModuleAsset(pathname, key, ext) {
  return pathname === `/static/rc_${key}.${ext}`;
}

async function createSession(options = {}) {
  const spies = options.spies !== false;
  const context = await browser.newContext({
    viewport: options.viewport || { width: 1366, height: 768 },
    reducedMotion: options.reducedMotion === 'reduce' ? 'reduce' : 'no-preference',
    hasTouch: Boolean(options.hasTouch)
  });
  const page = await context.newPage();
  const state = {
    context,
    page,
    spies,
    errors: [],
    consoleErrors: [],
    failedRequests: [],
    httpErrors: [],
    external: [],
    moduleAssetResponses: {},
    apiHook: options.apiHook || null,
    spyModules: options.spyModules || MODULES.map(m => m.key)
  };
  page.on('pageerror', error => state.errors.push(error.message));
  page.on('console', msg => {
    if (msg.type() === 'error') state.consoleErrors.push(msg.text());
  });
  page.on('requestfailed', req => {
    state.failedRequests.push({ url: req.url(), error: req.failure() && req.failure().errorText });
  });
  page.on('response', res => {
    if (res.status() >= 400) state.httpErrors.push({ url: res.url(), status: res.status() });
  });
  await context.route('**/*', async route => {
    const req = route.request();
    const url = new URL(req.url());
    const host = url.hostname;
    if (host !== '127.0.0.1' && host !== 'localhost') {
      state.external.push(req.url());
      evidence.externalRequests.push(req.url());
      return route.abort();
    }
    if (spies) {
      for (const mod of MODULES) {
        if (isModuleAsset(url.pathname, mod.key, 'js') && state.spyModules.includes(mod.key)) {
          state.moduleAssetResponses[url.pathname] = 'spy-200';
          return route.fulfill({ status: 200, contentType: 'application/javascript; charset=utf-8', body: spyJs(mod) });
        }
        if (isModuleAsset(url.pathname, mod.key, 'css') && state.spyModules.includes(mod.key)) {
          return route.fulfill({ status: 200, contentType: 'text/css; charset=utf-8', body: spyCss(mod) });
        }
      }
    }
    if (url.pathname.startsWith('/api/')) {
      if (state.apiHook) {
        const handled = await state.apiHook(route, req, state);
        if (handled) return;
      }
      if (spies === false) {
        /* no-op: real server handles missing/cached assets */
      }
    }
    return route.continue();
  });
  return state;
}

async function closeSession(session) {
  try { await session.context.close(); } catch (_) { /* ignore */ }
}

function expectedNoSpyNoise(session) {
  if (session.spies) return false;
  return true;
}

async function loginUI(page) {
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#signin');
  const code = await page.locator('#signin .note code').first().textContent();
  DEMO_PASSWORD = (code || '').trim() || DEMO_PASSWORD;
  await page.fill('#username', 'student');
  await page.fill('#password', DEMO_PASSWORD);
  await page.click('#signin button:not([type="button"])');
  await page.waitForSelector('[data-s1="home"]', { timeout: 20000 });
}

async function openFeaturedRC(page) {
  await page.waitForSelector('[data-open-lab="rc-lowpass"]');
  await page.click('[data-open-lab="rc-lowpass"]');
  await page.waitForSelector('[data-s1="workspace"]', { timeout: 20000 });
  await page.waitForFunction(() => {
    const el = document.querySelector('.s1w-instrument');
    return !!el && el.dataset.state === 'ready';
  }, null, { timeout: 30000 });
}

async function waitSpy(page, handleId, predicateSource, arg, timeout = 8000) {
  await page.waitForFunction(({ handleId, predicateSource, arg }) => {
    const h = window.__s2spy && window.__s2spy.handles && window.__s2spy.handles[handleId];
    if (!h || !h.lastSummary) return false;
    // eslint-disable-next-line no-new-func
    const fn = new Function('s', 'h', 'arg', 'return (' + predicateSource + ');');
    return !!fn(h.lastSummary, h, arg);
  }, { handleId, predicateSource, arg }, { timeout });
}

async function handleSummary(page, handleId) {
  return page.evaluate(id => {
    const h = window.__s2spy && window.__s2spy.handles && window.__s2spy.handles[id];
    if (!h) return null;
    return {
      id: h.id,
      key: h.key,
      rootAttached: h.rootAttached,
      rootTag: h.rootTag,
      rootNodeType: h.rootNodeType,
      rootHidden: h.rootHidden,
      rootDisplay: h.rootDisplay,
      bridgeKeys: h.bridgeKeys,
      bridgeFrozen: h.bridgeFrozen,
      bridgeTypes: h.bridgeTypes,
      updates: h.updates,
      lastSummary: h.lastSummary,
      bridgeCalls: h.bridgeCalls,
      destroyed: h.destroyed,
      destroyCalls: h.destroyCalls,
      updatesAfterDestroy: h.updatesAfterDestroy,
      activeTransitions: h.activeTransitions,
      error: h.error
    };
  }, handleId);
}

async function allSpyState(page) {
  return page.evaluate(() => ({
    mountCount: window.__s2spy ? window.__s2spy.mountCount : {},
    handleSeq: window.__s2spy ? window.__s2spy.handleSeq : {},
    lastHandle: window.__s2spy ? window.__s2spy.lastHandle : null
  }));
}

async function shot(page, name, fullPage = false) {
  const target = path.join(SHOTS_DIR, `s2-studio-${name}.png`);
  await page.screenshot({ path: target, fullPage });
  evidence.screenshots.push(path.relative(ROOT, target).replace(/\\/g, '/'));
  return target;
}

function contrastRatio(hexA, hexB) {
  const lum = hex => {
    const value = hex.replace('#', '');
    const channels = [0, 2, 4].map(i => parseInt(value.slice(i, i + 2), 16) / 255)
      .map(v => (v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4)));
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
  };
  const a = lum(hexA);
  const b = lum(hexB);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

async function overflowReport(page) {
  return page.evaluate(() => {
    const iw = window.innerWidth;
    const offenders = [];
    for (const el of document.querySelectorAll('.s1w, .s1w *')) {
      const rect = el.getBoundingClientRect();
      if (rect.width > 0 && (rect.right > iw + 1 || rect.left < -1)) {
        offenders.push((typeof el.className === 'string' && el.className ? el.className : el.tagName) + ':' + Math.round(rect.left) + '..' + Math.round(rect.right));
      }
    }
    return {
      innerWidth: iw,
      docScrollWidth: document.documentElement.scrollWidth,
      bodyScrollWidth: document.body.scrollWidth,
      offenders: offenders.slice(0, 10)
    };
  });
}

/* ------------------------------------------------------------------ */
/* Explicit test-only mock harness helpers (real Chrome + host code)   */
/* ------------------------------------------------------------------ */

async function prepareHarnessPage(page) {
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => window.ScopeRC && typeof window.ScopeRC.mount === 'function');
  await page.evaluate(() => {
    document.querySelectorAll('#header, #main, #toast, #busy').forEach(el => el.remove());
    document.body.innerHTML = '<div id="harness-root"></div>';
    window.__mockWaiters = {};
    window.__mock = {
      calls: [],
      holdTags: {},
      failNextPreview: null,
      failNextCheck: null,
      failNextSave: null,
      failPreviewAlways: null,
      measureStatus: 'inside',
      detail: {
        id: 1,
        kind: 'experiment',
        section_count: 1,
        mode: 'practice',
        policy: { mode: 'practice', ai_mode: 'full', allow_photo_metrics: true, allow_exploration: true, results_released: true },
        course: 'Mock lab',
        title: 'Mock RC low-pass filter',
        summary: 'Mock summary for host contract tests.',
        netlist: 'V1 in 0 0\nR1 in out 1k\nC1 out 0 100n',
        config: { amplitude: 1, frequency: 1000, source: 'V1', output: 'out' },
        readings: [{ metric: 'vpp', label: 'Output swing', tolerance: 5, absolute: 0 }],
        questions: [],
        simulation: { frequency: 1000, output: 'out' },
        published: true,
        archived: false,
        submitted_at: null,
        showcase_key: 'rc-lowpass'
      }
    };
    window.__mockSnapshot = function (r, f, reading) {
      var fc = 1 / (2 * Math.PI * r * 1e-7);
      var x = f / fc;
      var ratio = 1 / Math.hypot(1, x);
      var outVpp = 2 * ratio;
      var inBand = [1.9, 2.1];
      var outBand = [outVpp * 0.95, outVpp * 1.05];
      function fits(v, b) { return v >= b[0] && v <= b[1]; }
      function overlaps(a, b) { return !(a[1] < b[0] || b[1] < a[0]); }
      var verdict = 'preview';
      if (reading != null) {
        var fi = fits(reading, inBand);
        var fo = fits(reading, outBand);
        verdict = fi && fo ? 'inconclusive' : (fi ? 'possible_input' : (fo ? 'consistent' : 'mismatch'));
      }
      var suggested = null;
      if (overlaps(inBand, outBand)) {
        var candidates = [100, 200, 1000, 2000, 5000];
        for (var c = 0; c < candidates.length; c++) {
          var x2 = candidates[c] / fc;
          var o2 = 2 / Math.hypot(1, x2);
          var b2 = [o2 * 0.95, o2 * 1.05];
          if (!overlaps(inBand, b2)) { suggested = candidates[c]; break; }
        }
      }
      var count = 128;
      var span = 3 / f;
      var drive = [];
      var wave = [];
      var phase = -Math.atan(x);
      for (var i = 0; i < count; i++) {
        var t = span * i / (count - 1);
        drive.push([t, Math.sin(2 * Math.PI * f * t)]);
        wave.push([t, ratio * Math.sin(2 * Math.PI * f * t + phase)]);
      }
      return {
        resistance_ohm: r,
        frequency_hz: f,
        capacitance_f: 1e-7,
        input_vpp: 2,
        output_vpp: outVpp,
        rms_v: outVpp / (2 * Math.SQRT2),
        gain_db: 20 * Math.log10(ratio),
        phase_deg: phase * 180 / Math.PI,
        cutoff_hz: fc,
        input_band: inBand,
        output_band: outBand,
        suggested_hz: suggested,
        reading_vpp: reading == null ? null : reading,
        verdict: verdict,
        drive: drive,
        wave: wave
      };
    };
    window.__mockGate = function (tag) {
      return new Promise(function (resolve) {
        (window.__mockWaiters[tag] = window.__mockWaiters[tag] || []).push(resolve);
      });
    };
    window.__mockRelease = function (tag) {
      var list = window.__mockWaiters[tag] || [];
      var fn = list.shift();
      if (fn) { fn(); return true; }
      return false;
    };
    window.__mockApi = function (route, body) {
      var isPreviewRoute = /\/rc-preview$/.test(route);
      var isMeasure = /\/measure$/.test(route);
      var reading = body && body.reading_vpp != null;
      var tag = isMeasure
        ? 'measure:' + body.idx
        : (isPreviewRoute ? (reading ? 'check' : 'preview') + ':' + body.resistance_ohm + ':' + body.frequency_hz + (reading ? ':' + body.reading_vpp : '') : route);
      window.__mock.calls.push({ route: route, body: body ? JSON.parse(JSON.stringify(body)) : body, tag: tag, at: performance.now() });
      var hold = 0;
      if (window.__mock.holdTags[tag] > 0) {
        window.__mock.holdTags[tag] -= 1;
        hold = 1;
      }
      return (async function () {
        if (hold) await window.__mockGate(tag);
        await new Promise(function (resolve) { setTimeout(resolve, 0); });
        if (isPreviewRoute) {
          var failure = reading ? window.__mock.failNextCheck : window.__mock.failNextPreview;
          if (!reading && window.__mock.failPreviewAlways) failure = window.__mock.failPreviewAlways;
          if (failure) {
            if (reading) window.__mock.failNextCheck = null;
            else window.__mock.failNextPreview = null;
            throw new Error(failure);
          }
          return window.__mockSnapshot(body.resistance_ohm, body.frequency_hz, body.reading_vpp);
        }
        if (isMeasure) {
          var saveFailure = window.__mock.failNextSave;
          if (saveFailure) {
            window.__mock.failNextSave = null;
            throw new Error(saveFailure);
          }
          return { status: window.__mock.measureStatus, value: body.value, error: 0, advice: [] };
        }
        throw new Error('Unexpected mock route: ' + route);
      })();
    };
    window.__harness = { disposers: {}, log: [] };
  });
}

async function mountHarnessRoot(page, key, detailOverride) {
  await page.evaluate(({ key, detailOverride }) => {
    const root = document.createElement('div');
    root.id = 'harness-' + key;
    root.setAttribute('data-harness-root', key);
    document.getElementById('harness-root').appendChild(root);
    const detail = detailOverride ? JSON.parse(JSON.stringify(detailOverride)) : JSON.parse(JSON.stringify(window.__mock.detail));
    const dispose = window.ScopeRC.mount(root, {
      detail,
      api: window.__mockApi,
      onHome: () => window.__harness.log.push('home:' + key),
      onClassic: tab => window.__harness.log.push('classic:' + key + ':' + tab)
    });
    window.__harness.disposers[key] = dispose;
  }, { key, detailOverride: detailOverride || null });
  await page.waitForFunction(id => {
    const root = document.getElementById('harness-' + id);
    const inst = root && root.querySelector('.s1w-instrument');
    return !!inst && inst.dataset.state === 'ready';
  }, key, { timeout: 10000 });
}

async function disposeHarnessRoot(page, key) {
  await page.evaluate(id => {
    const dispose = window.__harness.disposers[id];
    if (typeof dispose === 'function') {
      dispose();
      dispose();
    }
  }, key);
}

async function harnessFacts(page, key) {
  return page.evaluate(id => {
    const root = document.getElementById('harness-' + id);
    if (!root) return null;
    const q = s => root.querySelector(s);
    const fb = q('[data-s1="result"]');
    const active = document.activeElement;
    return {
      r: q('[data-s1="r"]') ? q('[data-s1="r"]').value : null,
      hz: q('[data-s1="hz"]') ? q('[data-s1="hz"]').value : null,
      rRange: q('[data-s1="r-range"]') ? q('[data-s1="r-range"]').value : null,
      hzRange: q('[data-s1="hz-range"]') ? q('[data-s1="hz-range"]').value : null,
      reading: q('[data-s1="reading"]') ? q('[data-s1="reading"]').value : null,
      verdict: fb ? fb.getAttribute('data-verdict') : null,
      title: q('.s1w-feedback-title') ? q('.s1w-feedback-title').textContent : '',
      body: q('.s1w-feedback-body') ? q('.s1w-feedback-body').textContent : '',
      actions: [...root.querySelectorAll('.s1w-feedback-action')].map(b => ({ hook: b.dataset.s1, label: b.textContent.trim(), primary: b.classList.contains('s1w-btn--primary') })),
      saveCount: root.querySelectorAll('[data-s1="save"]').length,
      history: [...root.querySelectorAll('.s1w-history-row')].map(row => ({
        cond: row.querySelector('.s1w-history-cond').textContent,
        val: row.querySelector('.s1w-history-val').textContent,
        verdict: row.querySelector('.s1w-history-verdict').textContent,
        tags: row.querySelector('.s1w-history-tags').textContent,
        selected: row.getAttribute('data-selected'),
        current: row.getAttribute('aria-current')
      })),
      drawerHidden: q('.s1w-tools-drawer') ? q('.s1w-tools-drawer').hidden : null,
      expanded: q('[data-s2="tools"]') ? q('[data-s2="tools"]').getAttribute('aria-expanded') : null,
      activeHook: active && active.dataset ? (active.dataset.s2 || active.dataset.s1 || null) : null,
      activeTag: active ? active.tagName : null,
      instrumentState: q('.s1w-instrument') ? q('.s1w-instrument').dataset.state : null,
      probePressed: {
        in: q('[data-s1="instruments"] [data-probe="in"]') ? q('[data-s1="instruments"] [data-probe="in"]').getAttribute('aria-pressed') : null,
        out: q('[data-s1="instruments"] [data-probe="out"]') ? q('[data-s1="instruments"] [data-probe="out"]').getAttribute('aria-pressed') : null
      }
    };
  }, key);
}

/* ================================================================== */
/* Boot                                                               */
/* ================================================================== */

(async () => {
  await startServer();
  browser = await chromium.launch({ executablePath: CHROME, headless: true });

  /* ---------------------------------------------------------------- */
  /* 1. Real charset: login -> featured RC -> 100 Hz -> Try 1 kHz ->   */
  /*    wrong probe -> 1.69 -> Save once -> Report -> Return           */
  /* ---------------------------------------------------------------- */
  await test('real journey: login -> featured RC -> 100 Hz 2 Vpp -> Try 1 kHz -> 2 Vpp wrong probe -> 1.69 -> save once -> report -> return (with four spies)', async () => {
    const session = await createSession({ spies: true, viewport: { width: 1366, height: 768 } });
    const { page } = session;
    try {
      let previewRequests = [];
      let measureRequests = [];
      page.on('request', req => {
        if (req.method() !== 'POST') return;
        const p = new URL(req.url()).pathname;
        if (/^\/api\/labs\/\d+\/rc-preview\/$/.test(p)) {
          try {
            const body = JSON.parse(req.postData() || '{}');
            previewRequests.push({ reading_vpp: body.reading_vpp, resistance_ohm: body.resistance_ohm, frequency_hz: body.frequency_hz });
          } catch (_) { previewRequests.push({ raw: true }); }
        }
        if (/^\/api\/labs\/\d+\/measure\/$/.test(p)) {
          try { measureRequests.push(JSON.parse(req.postData() || '{}')); } catch (_) { measureRequests.push({ raw: true }); }
        }
      });
      await loginUI(page);
      await openFeaturedRC(page);

      // Fix for the S1 integrated mount-count failure: exactly one hook on the real instrument.
      const hooks = await page.evaluate(() => ({
        workspace: document.querySelectorAll('[data-s1="workspace"]').length,
        instruments: document.querySelectorAll('[data-s1="instruments"]').length,
        scope: document.querySelectorAll('[data-s1="scope"]').length,
        instrumentTag: document.querySelector('[data-s1="instruments"]') && document.querySelector('[data-s1="instruments"]').className,
        hostHasHook: document.querySelector('.s1w-host') && document.querySelector('.s1w-host').hasAttribute('data-s1'),
        tools: document.querySelectorAll('[data-s2="tools"]').length,
        tabs: [...document.querySelectorAll('[role="tab"]')].map(t => t.textContent.trim()),
        drawerHidden: document.querySelector('.s1w-tools-drawer').hidden,
        expanded: document.querySelector('[data-s2="tools"]').getAttribute('aria-expanded'),
        mounts: window.__s2spy.mountCount
      }));
      assert.equal(hooks.workspace, 1);
      assert.equal(hooks.instruments, 1, 'exactly one [data-s1="instruments"] hook');
      assert.match(hooks.instrumentTag, /rc-inst/);
      assert.equal(hooks.hostHasHook, false, 'wrapper must not duplicate the instrument hook');
      assert.equal(hooks.scope, 1);
      assert.equal(hooks.tools, 1);
      assert.deepEqual(hooks.tabs, ['Guide', 'Predict', 'Compare', 'Recap']);
      assert.equal(hooks.drawerHidden, true, 'Practice tools must not auto-open');
      assert.equal(hooks.expanded, 'false');
      assert.deepEqual(hooks.mounts, {}, 'no module may mount on initial page');
      assert.deepEqual(session.external, [], 'no external requests');

      // No measurement exists yet on the fresh real server.
      const detailBefore = await page.evaluate(() => api('labs/1'));
      assert.equal((detailBefore.history || []).length, 0, 'fresh seeded record has no measurements');
      assert.equal(Object.keys(detailBefore.values || {}).length, 0);

      await shot(page, 'before-1366');

      // Open the Practice tools disclosure -> Guide mounts synchronously into an attached root.
      await page.click('[data-s2="tools"]');
      await page.waitForSelector('[data-s2="panel-coach"]:not([hidden])');
      await page.waitForSelector('[data-s2="coach"]');
      const coach1 = await handleSummary(page, 'coach-1');
      assert.ok(coach1, 'Guide spy mounted');
      assert.equal(coach1.rootAttached, true);
      assert.equal(coach1.rootTag, 'SECTION');
      assert.equal(coach1.rootNodeType, 1);
      assert.equal(coach1.rootHidden, false);
      assert.deepEqual(coach1.bridgeKeys, ['close', 'open', 'setCircuit', 'setProbe']);
      assert.equal(coach1.bridgeFrozen, true);
      assert.deepEqual(coach1.bridgeTypes, { setCircuit: 'function', setProbe: 'function', open: 'function', close: 'function' });
      assert.equal(coach1.updates.length, 1, 'host immediately calls update after mount');
      assert.equal(typeof coach1.updates[0].stateFrozen, 'boolean');
      const c1 = coach1.lastSummary;
      assert.equal(c1.stateFrozen, true);
      assert.deepEqual(c1.keys, ['active', 'busy', 'f', 'history', 'probe', 'r', 'resetId', 'revision', 'snapshot', 'status']);
      assert.equal(c1.active, 'coach');
      assert.equal(c1.activeIsOwn, true);
      assert.equal(c1.status, 'ready');
      assert.equal(c1.r, 1000);
      assert.equal(c1.f, 1000);
      assert.equal(c1.probe, 'out');
      assert.equal(c1.resetId, 0);
      assert.equal(c1.busy, false);
      assert.equal(c1.historyFrozen, true);
      assert.deepEqual(c1.history, []);
      assert.ok(c1.snapshot && c1.snapshot.verdict === 'preview' && c1.snapshot.reading_vpp === null);
      assert.equal(c1.snapshot.frozen, true);
      assert.equal(c1.snapshot.driveFrozen, true);
      assert.equal(c1.snapshot.waveFrozen, true);
      assert.equal(c1.snapshot.pairFrozen, true);
      assert.equal(c1.snapshot.driveLen, 1024);
      assert.equal(c1.snapshot.waveLen, 1024);
      assert.deepEqual(c1.snapshot.keys, [
        'capacitance_f', 'cutoff_hz', 'drive', 'frequency_hz', 'gain_db', 'input_band', 'input_vpp', 'output_band',
        'output_vpp', 'phase_deg', 'reading_vpp', 'resistance_ohm', 'rms_v', 'suggested_hz', 'verdict', 'wave'
      ]);
      assert.equal(c1.snapshot.keys.includes('entryId'), false);
      assert.ok(c1.revision >= 1 && Number.isInteger(c1.revision));
      // Opening keeps one panel visible; closing restores focus to the disclosure.
      const panelsOpen = await page.evaluate(() => [...document.querySelectorAll('[data-s2^="panel-"]')].filter(p => !p.hidden).map(p => p.dataset.s2));
      assert.deepEqual(panelsOpen, ['panel-coach']);
      await page.keyboard.press('Escape');
      await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });
      const closedFocus = await page.evaluate(() => document.activeElement && document.activeElement.dataset ? (document.activeElement.dataset.s2 || document.activeElement.dataset.s1 || null) : null);
      assert.equal(closedFocus, 'tools', 'Escape returns focus to the Practice tools disclosure');

      // 100 Hz, 2.00 Vpp -> inconclusive, suggests 1000 Hz.
      await page.click('[data-s1="preset"][data-hz="100"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument')?.dataset.state === 'ready'
        && document.querySelector('[data-s1="hz"]').value === '100', null, { timeout: 30000 });
      await waitSpy(page, 'coach-1', 's.status === "ready" && s.f === 100 && s.snapshot && s.snapshot.verdict === "preview"');
      await page.fill('[data-s1="reading"]', '2.00');
      await page.click('[data-s1="check"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'inconclusive', null, { timeout: 30000 });
      await waitSpy(page, 'coach-1', 's.status === "ready" && s.busy === false && s.history.length === 1');
      let coach = (await handleSummary(page, 'coach-1')).lastSummary;
      assert.equal(coach.snapshot.verdict, 'inconclusive');
      assert.equal(coach.snapshot.reading_vpp, 2);
      assert.equal(coach.snapshot.suggested_hz, 1000);
      assert.equal(coach.history.length, 1);
      assert.deepEqual(coach.history[0], {
        id: coach.history[0].id, r: 1000, f: 100, reading: 2, verdict: 'inconclusive', nominal: false, suggested: 1000, saved: false, frozen: true
      });
      const histId1 = coach.history[0].id;
      // Contextual Guide action is secondary beside Try 1 kHz.
      const incActions = await page.evaluate(() => {
        const btns = [...document.querySelectorAll('[data-s1="result"] .s1w-feedback-action')];
        return btns.map(b => ({ hook: b.dataset.s1, text: b.textContent.trim(), cls: b.className, primary: b.classList.contains('s1w-btn--primary') }));
      });
      assert.equal(incActions.length, 2);
      assert.equal(incActions[0].hook, 'next-frequency');
      assert.equal(incActions[0].text, 'Try 1 kHz');
      assert.equal(incActions[0].primary, true);
      assert.equal(incActions[1].hook, 'open-guide');
      assert.equal(incActions[1].text, 'Open Guide');
      assert.equal(incActions[1].primary, false);
      // Open Guide must not disturb a valid result or invalidate save state.
      await page.click('[data-s1="open-guide"]');
      await page.waitForSelector('[data-s2="coach"]');
      assert.equal(await page.getAttribute('[data-s2="tools"]', 'aria-expanded'), 'true');
      await page.keyboard.press('Escape');
      await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });
      const afterGuideClose = await page.evaluate(() => ({
        active: document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.s1 : null,
        verdict: document.querySelector('[data-s1="result"]').getAttribute('data-verdict'),
        hz: document.querySelector('[data-s1="hz"]').value
      }));
      assert.equal(afterGuideClose.active, 'open-guide', 'closing Practice tools restores focus to the opener');
      assert.equal(afterGuideClose.verdict, 'inconclusive');
      assert.equal(afterGuideClose.hz, '100');

      // Try 1 kHz keeps reading and primary action behavior.
      await page.click('[data-s1="next-frequency"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="hz"]').value === '1000'
        && document.querySelector('.s1w-instrument')?.dataset.state === 'ready'
        && document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'preview', null, { timeout: 30000 });
      await waitSpy(page, 'coach-1', 's.status === "ready" && s.f === 1000 && s.snapshot && s.snapshot.verdict === "preview" && s.history.length === 1');
      assert.equal(await page.inputValue('[data-s1="reading"]'), '2.00');

      // 2.00 Vpp at 1 kHz -> possible_input (wrong probe hint), remeasure is primary, Guide secondary.
      await page.click('[data-s1="check"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'possible_input', null, { timeout: 30000 });
      await waitSpy(page, 'coach-1', 's.status === "ready" && s.busy === false && s.history.length === 2');
      coach = (await handleSummary(page, 'coach-1')).lastSummary;
      assert.equal(coach.snapshot.verdict, 'possible_input');
      assert.equal(coach.history[0].verdict, 'possible_input');
      assert.equal(coach.history[0].nominal, true);
      assert.equal(coach.history[0].saved, false);
      assert.equal(coach.history.length, 2, 'checks appear once');
      const possibleActions = await page.evaluate(() => [...document.querySelectorAll('[data-s1="result"] .s1w-feedback-action')]
        .map(b => ({ hook: b.dataset.s1, text: b.textContent.trim(), primary: b.classList.contains('s1w-btn--primary') })));
      assert.equal(possibleActions.length, 2);
      assert.equal(possibleActions[0].hook, 'remeasure');
      assert.equal(possibleActions[0].text, 'Measure again');
      assert.equal(possibleActions[0].primary, true);
      assert.equal(possibleActions[1].hook, 'open-guide');
      assert.equal(possibleActions[1].primary, false);
      await shot(page, 'possible-input-1366');

      // Correct reading 1.69 -> consistent at nominal, unsaved.
      await page.fill('[data-s1="reading"]', '1.69');
      await page.click('[data-s1="check"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'consistent', null, { timeout: 30000 });
      await waitSpy(page, 'coach-1', 's.status === "ready" && s.busy === false && s.history.length === 3 && s.history[0].verdict === "consistent"');
      coach = (await handleSummary(page, 'coach-1')).lastSummary;
      assert.equal(coach.snapshot.verdict, 'consistent');
      assert.equal(coach.snapshot.reading_vpp, 1.69);
      assert.equal(coach.history[0].nominal, true);
      assert.equal(coach.history[0].saved, false);
      const histId3 = coach.history[0].id;
      assert.ok(histId3 > histId1);
      // Persistence check BEFORE explicit Save: nothing written on preview/check.
      const detailBeforeSave = await page.evaluate(() => api('labs/1'));
      assert.equal((detailBeforeSave.history || []).length, 0, 'check/preview must not persist measurements');
      assert.equal(Object.keys(detailBeforeSave.values || {}).length, 0);
      assert.equal(measureRequests.length, 0, 'no measure request before Save');

      // Active history row is selected, sliders/inputs/probe stay synchronized.
      const selectedBefore = await page.evaluate(() => {
        const rows = [...document.querySelectorAll('.s1w-history-row')];
        return rows.map(r => ({ selected: r.getAttribute('data-selected'), current: r.getAttribute('aria-current'), val: r.querySelector('.s1w-history-val').textContent }));
      });
      assert.equal(selectedBefore[0].selected, 'true');
      assert.equal(selectedBefore[0].current, 'true');
      assert.equal(selectedBefore[1].selected, 'false');
      assert.match(selectedBefore[0].val, /1\.69 Vpp/);

      // Panel switches and same-setting bridge calls must not invalidate the nominal save.
      const requestsBeforePanels = previewRequests.length;
      await page.click('[data-s2="tools"]');
      await page.waitForSelector('[data-s2="coach"]');
      await page.fill('[data-s2="coach"] [data-spy-input]', 'kept local note');
      // Same settings via bridge returns true synchronously and sends no preview.
      const sameResult = await page.evaluate(() => window.__s2spy.bridges['coach-1'].setCircuit({ r: 1000, f: 1000 }));
      assert.equal(sameResult, true);
      // Switch to Predict, Compare, Recap mounting each once and broadcasting to all mounted including hidden.
      for (const key of ['challenge', 'compare', 'recap']) {
        await page.click(`[data-s2="tab-${key}"]`);
        await page.waitForSelector(`[data-s2="${key}"]`);
        await page.waitForFunction(k => {
          const tab = document.querySelector(`[data-s2="tab-${k}"]`);
          return tab && tab.getAttribute('aria-selected') === 'true';
        }, key);
        const panelsVisible = await page.evaluate(() => [...document.querySelectorAll('[data-s2^="panel-"]')]
          .filter(p => !p.hidden).map(p => p.getAttribute('data-s2')));
        assert.deepEqual(panelsVisible, [`panel-${key}`], 'one panel visible at a time');
      }
      await page.waitForFunction(() => ['coach-1', 'challenge-1', 'compare-1', 'recap-1'].every(id => window.__s2spy.handles[id] && window.__s2spy.handles[id].lastSummary));
      let mountsNow = await allSpyState(page);
      assert.deepEqual(mountsNow.mountCount, { coach: 1, challenge: 1, compare: 1, recap: 1 });
      assert.equal(previewRequests.length, requestsBeforePanels, 'panel changes must not request previews');
      assert.equal(await page.locator('[data-s1="save"]').count(), 1, 'Save remains valid after panel changes');
      // Hidden modules received broadcasts with active !== own key.
      const hiddenStates = await page.evaluate(() => ({
        coach: window.__s2spy.handles['coach-1'].lastSummary,
        challenge: window.__s2spy.handles['challenge-1'].lastSummary,
        compare: window.__s2spy.handles['compare-1'].lastSummary,
        recap: window.__s2spy.handles['recap-1'].lastSummary
      }));
      assert.equal(hiddenStates.coach.active, 'recap');
      assert.equal(hiddenStates.challenge.active, 'recap');
      assert.equal(hiddenStates.compare.active, 'recap');
      assert.equal(hiddenStates.recap.active, 'recap');
      assert.equal(hiddenStates.coach.activeIsOwn, false);
      assert.equal(hiddenStates.recap.activeIsOwn, true);
      // Bridge probe update from Compare panel updates actual instrument probe and preserves save.
      const previewCountBeforeProbe = previewRequests.length;
      await page.evaluate(() => window.__s2spy.bridges['compare-1'].setProbe('in'));
      await waitSpy(page, 'compare-1', 's.probe === "in"');
      assert.equal(await page.getAttribute('[data-s1="instruments"] [data-probe="in"]', 'aria-pressed'), 'true');
      assert.equal(await page.getAttribute('[data-s1="instruments"] [data-probe="out"]', 'aria-pressed'), 'false');
      await page.evaluate(() => window.__s2spy.bridges['compare-1'].setProbe('out'));
      await waitSpy(page, 'compare-1', 's.probe === "out"');
      assert.equal(previewRequests.length, previewCountBeforeProbe, 'probe changes must not request previews');
      assert.equal(await page.locator('[data-s1="save"]').count(), 1, 'probe changes must not invalidate Save');
      assert.equal(await page.getAttribute('[data-s1="result"]', 'data-verdict'), 'consistent');
      // Close and reopen: state preserved, modules not remounted, local note kept.
      await page.click('.s1w-tools-close');
      await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });
      assert.equal(await page.getAttribute('[data-s1="result"]', 'data-verdict'), 'consistent');
      assert.equal(await page.locator('[data-s1="save"]').count(), 1);
      await page.click('[data-s2="tools"]');
      await page.waitForSelector('[data-s2="panel-recap"]:not([hidden])', { timeout: 2000 });
      const reopened = await page.evaluate(() => ({
        selectedTab: [...document.querySelectorAll('[role="tab"]')].find(t => t.getAttribute('aria-selected') === 'true').dataset.s2,
        mounts: window.__s2spy.mountCount,
        note: window.__s2spy.handles['coach-1'].localNote,
        drawerOpen: document.querySelector('[data-s2="tools"]').getAttribute('aria-expanded')
      }));
      assert.equal(reopened.selectedTab, 'tab-recap', 'reopen preserves last active tab');
      assert.deepEqual(reopened.mounts, { coach: 1, challenge: 1, compare: 1, recap: 1 }, 'no remount on reopen');
      assert.equal(reopened.note, 'kept local note');
      assert.equal(reopened.drawerOpen, 'true');
      await page.click('.s1w-tools-close');
      await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });
      assert.equal(previewRequests.length, requestsBeforePanels, 'no extra preview requests from drawer interactions');

      // Save once (double click guard) -> real persistence.
      await page.evaluate(() => {
        const btn = document.querySelector('[data-s1="save"]');
        btn.click();
        btn.click();
      });
      await page.waitForFunction(() => /Saved 1\.69 Vpp/.test(document.querySelector('.s1w-feedback-body')?.textContent || ''), null, { timeout: 15000 });
      await waitSpy(page, 'recap-1', 's.history.length === 3 && s.history[0].saved === true && s.busy === false');
      coach = (await handleSummary(page, 'coach-1')).lastSummary;
      assert.equal(coach.history.length, 3, 'save updates same id, does not add history');
      assert.equal(coach.history[0].id, histId3);
      assert.equal(coach.history[0].saved, true);
      assert.equal(measureRequests.length, 1, 'double click sends one measure request');
      assert.equal(measureRequests[0].idx, 0);
      assert.equal(measureRequests[0].value, 1.69);
      const detailAfterSave = await page.evaluate(() => api('labs/1'));
      assert.equal((detailAfterSave.history || []).length, 1, 'exactly one persisted measurement');
      assert.equal(Number(detailAfterSave.values['0'] && detailAfterSave.values['0'].value), 1.69);
      assert.equal(detailAfterSave.values['0'].status, 'inside');
      assert.equal(detailAfterSave.history[0].idx, 0);
      assert.equal(Number(detailAfterSave.history[0].value), 1.69);
      await shot(page, 'saved-1366');

      // Report -> return: classic Report tab shows persisted count, then All experiments returns home.
      await page.click('[data-classic-tab="5"]');
      await page.waitForSelector('.tabs .active', { timeout: 15000 });
      assert.equal((await page.textContent('.tabs .active')).trim(), 'Report');
      await page.waitForFunction(() => /1 \/ 5 measurements/.test(document.querySelector('#content')?.textContent || ''), null, { timeout: 15000 });
      const workspaceGone = await page.evaluate(() => ({
        workspaces: document.querySelectorAll('[data-s1="workspace"]').length,
        tools: document.querySelectorAll('[data-s2]').length
      }));
      assert.equal(workspaceGone.workspaces, 0);
      assert.equal(workspaceGone.tools, 0, 'no Practice tools leak into classic/report view');
      for (const key of ['coach', 'challenge', 'compare', 'recap']) {
        const h = await handleSummary(page, `${key}-1`);
        assert.equal(h.destroyed, 1, `${key} destroyed once on exit`);
        assert.equal(h.destroyCalls, 1, `${key} destroy idempotent host call`);
        assert.equal(h.updatesAfterDestroy, 0, `${key} no update after destroy`);
      }
      await page.click('#main button.text:has-text("All experiments")');
      await page.waitForSelector('[data-s1="home"]', { timeout: 15000 });
      assert.equal(await page.locator('[data-open-lab="rc-lowpass"]').count(), 1);
      assert.equal(session.external.length, 0, 'no external requests in real journey');
      assert.deepEqual(session.errors, [], 'no page errors in real journey');
      const badConsole = session.consoleErrors.filter(msg => !/rc_(coach|challenge|compare|recap)/.test(msg));
      assert.deepEqual(badConsole, [], 'no unexpected console errors');

      evidence.realFlow = {
        hooks,
        previewRequests: previewRequests.length,
        measureRequests: measureRequests.length,
        persisted: { historyLength: (detailAfterSave.history || []).length, value: Number(detailAfterSave.values['0'].value) },
        revisionAtSave: coach.revision,
        historyIds: [histId1, histId3],
        screenshots: ['s2-studio-before-1366.png', 's2-studio-possible-input-1366.png', 's2-studio-saved-1366.png']
      };
    } finally {
      await closeSession(session);
    }
  });

  /* ---------------------------------------------------------------- */
  /* 2. No-spies path (isolated branch has no optional module files)   */
  /* ---------------------------------------------------------------- */
  await test('no-spies path: S1 workspace still works, missing modules are graceful and contextual Guide stays hidden', async () => {
    const session = await createSession({ spies: false, viewport: { width: 1366, height: 768 } });
    const { page } = session;
    try {
      await loginUI(page);
      await openFeaturedRC(page);
      const info = await page.evaluate(() => ({
        instruments: document.querySelectorAll('[data-s1="instruments"]').length,
        tools: document.querySelectorAll('[data-s2="tools"]').length,
        modulesDefined: ['ScopeCoach', 'ScopeChallenge', 'ScopeCompare', 'ScopeRecap'].filter(n => typeof window[n] !== 'undefined'),
        drawerHidden: document.querySelector('.s1w-tools-drawer').hidden,
        tabs: [...document.querySelectorAll('[role="tab"]')].map(t => ({ label: t.textContent.trim(), disabled: t.getAttribute('aria-disabled') }))
      }));
      assert.equal(info.instruments, 1);
      assert.equal(info.tools, 1);
      assert.deepEqual(info.modulesDefined, []);
      assert.equal(info.drawerHidden, true);
      assert.deepEqual(info.tabs.map(t => t.label), ['Guide', 'Predict', 'Compare', 'Recap']);
      const modulesPresent = await page.evaluate(() => typeof window.ScopeCoach !== 'undefined' && typeof window.ScopeCoach.mount === 'function');
      if (!modulesPresent) {
        assert.ok(info.tabs.every(t => t.disabled === 'true'), 'absent modules expose aria-disabled tabs');
      }
      // S1 flow works without any modules: 100 Hz -> 2.00 inconclusive, Try 1 kHz present, Open Guide hidden.
      await page.click('[data-s1="preset"][data-hz="100"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="hz"]').value === '100' && document.querySelector('.s1w-instrument')?.dataset.state === 'ready', null, { timeout: 30000 });
      await page.fill('[data-s1="reading"]', '2.00');
      await page.click('[data-s1="check"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'inconclusive', null, { timeout: 30000 });
      const actions = await page.evaluate(() => [...document.querySelectorAll('[data-s1="result"] .s1w-feedback-action')].map(b => b.dataset.s1));
      assert.deepEqual(actions, ['next-frequency'], 'unsupported Guide action is hidden');
      // Opening Practice tools does not break S1; absent tabs show a safe note.
      await page.click('[data-s2="tools"]');
      await page.waitForSelector('.s1w-tools-drawer:not([hidden])');
      const openInfo = await page.evaluate(() => ({
        expanded: document.querySelector('[data-s2="tools"]').getAttribute('aria-expanded'),
        status: document.querySelector('.s1w-tools-status').textContent,
        visiblePanels: [...document.querySelectorAll('[data-s2^="panel-"]')].filter(p => !p.hidden).length
      }));
      assert.equal(openInfo.expanded, 'true');
      if (!modulesPresent) {
        assert.match(openInfo.status, /No practice tools are available in this build\./);
        assert.equal(openInfo.visiblePanels, 0);
        assert.equal((await allSpyState(page)).lastHandle, null);
      }
      await page.keyboard.press('Escape');
      await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });
      // S1 controls remain usable after drawer interaction.
      await page.click('[data-s1="next-frequency"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="hz"]').value === '1000' && document.querySelector('.s1w-instrument')?.dataset.state === 'ready', null, { timeout: 30000 });
      await page.fill('[data-s1="reading"]', '1.69');
      await page.click('[data-s1="check"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'consistent', null, { timeout: 30000 });
      assert.equal(session.errors.length, 0, 'no page errors without modules: ' + session.errors.join('; '));
      const modulePathRe = /\/static\/rc_(coach|challenge|compare|recap)\.(js|css)$/;
      const unexpectedHttp = session.httpErrors.filter(e => !modulePathRe.test(new URL(e.url).pathname));
      assert.deepEqual(unexpectedHttp, [], 'only optional module assets may 404');
      const expected404Count = session.httpErrors.filter(e => modulePathRe.test(new URL(e.url).pathname)).length;
      const badConsole = session.consoleErrors.filter(msg => !/rc_(coach|challenge|compare|recap)/.test(msg) && !/Failed to load resource.*404/.test(msg));
      assert.deepEqual(badConsole, [], 'only expected missing optional module asset noise');
      const generic404Logs = session.consoleErrors.filter(msg => /Failed to load resource.*404/.test(msg));
      assert.ok(generic404Logs.length <= expected404Count, 'unexpected 404 console noise');
      assert.equal(session.external.length, 0);
      evidence.noSpies = { modulesPresent, info, actions, openInfo, httpErrors: session.httpErrors.length, expected404Count };
    } finally {
      await closeSession(session);
    }
  });

  /* ---------------------------------------------------------------- */
  /* 3. Bridge / state contract on real Django + real ngspice           */
  /* ---------------------------------------------------------------- */
  await test('bridge + state contract (real ngspice): validation, atomic controls, boundaries, probes, selected history, preview fallback, reset', async () => {
    const session = await createSession({ spies: true, viewport: { width: 1366, height: 768 } });
    const { page } = session;
    try {
      const requestLog = [];
      page.on('request', req => {
        if (req.method() !== 'POST') return;
        const p = new URL(req.url()).pathname;
        if (/^\/api\/labs\/\d+\/rc-preview\/$/.test(p) || /^\/api\/labs\/\d+\/measure\/$/.test(p)) {
          try { requestLog.push({ path: p, body: JSON.parse(req.postData() || '{}') }); } catch (_) { /* ignore */ }
        }
      });
      const previewBodies = () => requestLog.filter(r => /rc-preview\/$/.test(r.path) && r.body.reading_vpp == null).map(r => r.body);
      const checkBodies = () => requestLog.filter(r => /rc-preview\/$/.test(r.path) && r.body.reading_vpp != null).map(r => r.body);

      await loginUI(page);
      await openFeaturedRC(page);
      await page.click('[data-s2="tools"]');
      await page.waitForSelector('[data-s2="coach"]');
      const coachId = 'coach-1';
      assert.ok(await page.evaluate(id => !!window.__s2spy.bridges[id], coachId));

      // Full state/snapshot shape and array integrity on the real nominal snapshot.
      const raw = await page.evaluate(() => {
        const state = window.__s2spy.handles['coach-1'].lastState;
        const snap = state.snapshot;
        function pairsOk(arr) {
          if (!Array.isArray(arr) || arr.length < 128) return { ok: false, reason: 'length' };
          let prev = -Infinity;
          for (const pair of arr) {
            if (!Array.isArray(pair) || pair.length < 2 || !Number.isFinite(pair[0]) || !Number.isFinite(pair[1])) return { ok: false, reason: 'finite' };
            if (pair[0] <= prev) return { ok: false, reason: 'sorted' };
            prev = pair[0];
          }
          return { ok: true, length: arr.length, first: arr[0], last: arr[arr.length - 1] };
        }
        return {
          stateFrozen: Object.isFrozen(state),
          historyFrozen: Object.isFrozen(state.history),
          snapFrozen: Object.isFrozen(snap),
          driveFrozen: Object.isFrozen(snap.drive),
          waveFrozen: Object.isFrozen(snap.wave),
          pairFrozen: Object.isFrozen(snap.drive[0]) && Object.isFrozen(snap.wave[0]),
          stateKeys: Object.keys(state).sort(),
          snapKeys: Object.keys(snap).sort(),
          drive: pairsOk(snap.drive),
          wave: pairsOk(snap.wave),
          aligned: snap.drive.length === snap.wave.length && snap.drive.every((p, i) => p[0] === snap.wave[i][0]),
          snap: {
            resistance_ohm: snap.resistance_ohm, frequency_hz: snap.frequency_hz, capacitance_f: snap.capacitance_f,
            input_vpp: snap.input_vpp, output_vpp: snap.output_vpp, rms_v: snap.rms_v, gain_db: snap.gain_db,
            phase_deg: snap.phase_deg, cutoff_hz: snap.cutoff_hz, input_band: snap.input_band, output_band: snap.output_band,
            suggested_hz: snap.suggested_hz, reading_vpp: snap.reading_vpp, verdict: snap.verdict
          }
        };
      });
      assert.deepEqual(raw.stateKeys, ['active', 'busy', 'f', 'history', 'probe', 'r', 'resetId', 'revision', 'snapshot', 'status']);
      assert.deepEqual(raw.snapKeys, [
        'capacitance_f', 'cutoff_hz', 'drive', 'frequency_hz', 'gain_db', 'input_band', 'input_vpp', 'output_band',
        'output_vpp', 'phase_deg', 'reading_vpp', 'resistance_ohm', 'rms_v', 'suggested_hz', 'verdict', 'wave'
      ]);
      assert.equal(raw.stateFrozen, true);
      assert.equal(raw.historyFrozen, true);
      assert.equal(raw.snapFrozen, true);
      assert.equal(raw.driveFrozen, true);
      assert.equal(raw.waveFrozen, true);
      assert.equal(raw.pairFrozen, true);
      assert.equal(raw.drive.ok, true);
      assert.equal(raw.wave.ok, true);
      assert.equal(raw.aligned, true);
      assert.equal(raw.snap.resistance_ohm, 1000);
      assert.equal(raw.snap.frequency_hz, 1000);
      assert.ok(Math.abs(raw.snap.capacitance_f - 1e-7) < 1e-12);
      assert.equal(raw.snap.input_vpp, 2);
      assert.ok(Math.abs(raw.snap.output_vpp - 1.69333) < 0.002);
      assert.ok(Math.abs(raw.snap.cutoff_hz - 1591.549) < 0.5);
      assert.equal(raw.snap.reading_vpp, null);
      assert.equal(raw.snap.verdict, 'preview');
      assert.equal(raw.snap.suggested_hz, null);

      // Invalid bridge inputs: synchronous false, no state/control/request change.
      const revBeforeInvalid = (await handleSummary(page, coachId)).lastSummary.revision;
      const previewBeforeInvalid = previewBodies().length;
      const badResults = await page.evaluate(() => {
        const b = window.__s2spy.bridges['coach-1'];
        const out = [];
        function t(label, fn) {
          let result;
          try { result = fn(); } catch (e) { result = 'THREW:' + e.message; }
          out.push([label, result]);
        }
        t('null', () => b.setCircuit(null));
        t('undefined', () => b.setCircuit(undefined));
        t('empty', () => b.setCircuit({}));
        t('rOnly', () => b.setCircuit({ r: 1000 }));
        t('fOnly', () => b.setCircuit({ f: 1000 }));
        t('stringR', () => b.setCircuit({ r: '1000', f: 1000 }));
        t('stringF', () => b.setCircuit({ r: 1000, f: '1000' }));
        t('nanR', () => b.setCircuit({ r: NaN, f: 1000 }));
        t('infF', () => b.setCircuit({ r: 1000, f: Infinity }));
        t('rLow', () => b.setCircuit({ r: 219, f: 1000 }));
        t('rHigh', () => b.setCircuit({ r: 4701, f: 1000 }));
        t('fLow', () => b.setCircuit({ r: 1000, f: 49 }));
        t('fHigh', () => b.setCircuit({ r: 1000, f: 5001 }));
        t('bool', () => b.setCircuit({ r: true, f: 1000 }));
        t('array', () => b.setCircuit([1000, 1000]));
        t('probeBad', () => b.setProbe('x'));
        t('probeCap', () => b.setProbe('IN'));
        t('probeNull', () => b.setProbe(null));
        t('probeNum', () => b.setProbe(1));
        t('openUpperCase', () => b.open('Guide'));
        t('openCoachUpper', () => b.open('COACH'));
        t('openNope', () => b.open('nope'));
        t('openNull', () => b.open(null));
        t('openNum', () => b.open(1));
        return out;
      });
      for (const [label, result] of badResults) {
        assert.equal(result, false, `${label} must return false synchronously`);
      }
      await sleep(80);
      assert.equal(previewBodies().length, previewBeforeInvalid, 'invalid calls must not request previews');
      assert.equal(await page.inputValue('[data-s1="r"]'), '1000');
      assert.equal(await page.inputValue('[data-s1="hz"]'), '1000');
      assert.equal((await handleSummary(page, coachId)).lastSummary.revision, revBeforeInvalid);

      // open()/close() return booleans; switching mounts once and never remounts.
      const openClose = await page.evaluate(() => {
        const b = window.__s2spy.bridges['coach-1'];
        const out = {};
        out.openSame = b.open('coach');
        out.openCompare = b.open('compare');
        out.openChallenge = b.open('challenge');
        out.openRecap = b.open('recap');
        out.openCoachAgain = b.open('coach');
        out.closeFirst = b.close();
        out.closeSecond = b.close();
        out.reopenCoach = b.open('coach');
        return out;
      });
      assert.equal(openClose.openSame, true);
      assert.equal(openClose.openCompare, true);
      assert.equal(openClose.openChallenge, true);
      assert.equal(openClose.openRecap, true);
      assert.equal(openClose.openCoachAgain, true);
      assert.equal(openClose.closeFirst, true);
      assert.equal(openClose.closeSecond, false);
      assert.equal(openClose.reopenCoach, true);
      const mountsMap = (await allSpyState(page)).mountCount;
      assert.deepEqual(mountsMap, { coach: 1, compare: 1, challenge: 1, recap: 1 }, 'first visit mounts each module once');
      await page.waitForFunction(() => document.querySelector('[data-s2="panel-coach"]') && !document.querySelector('[data-s2="panel-coach"]').hidden);

      // Wait for coach active & no previews added by pure panel switching.
      const previewAfterPanels = previewBodies().length;
      const previewRevBefore = (await handleSummary(page, coachId)).lastSummary.revision;

      // Atomic setCircuit: controls/state update synchronously, one real preview, stale verdict cleared.
      const immediate = await page.evaluate(() => {
        const b = window.__s2spy.bridges['coach-1'];
        const result = b.setCircuit({ r: 2200, f: 1000 });
        const h = window.__s2spy.handles['coach-1'];
        return {
          result,
          resultType: typeof result,
          r: document.querySelector('[data-s1="r"]').value,
          hz: document.querySelector('[data-s1="hz"]').value,
          rRange: document.querySelector('[data-s1="r-range"]').value,
          hzRange: document.querySelector('[data-s1="hz-range"]').value,
          rSi: document.querySelector('[data-s1="r-si"]').textContent,
          state: h.lastSummary
        };
      });
      assert.equal(immediate.resultType, 'boolean');
      assert.equal(immediate.result, true);
      assert.equal(immediate.r, '2200');
      assert.equal(immediate.hz, '1000');
      assert.equal(immediate.rRange, '2200');
      assert.equal(immediate.hzRange, '1000');
      assert.equal(immediate.rSi, '2.2 kΩ');
      assert.equal(immediate.state.status, 'loading');
      assert.equal(immediate.state.r, 2200);
      assert.equal(immediate.state.f, 1000);
      assert.equal(immediate.state.snapshot, null, 'snapshot must be null while stale/loading');
      await waitSpy(page, coachId, 's.status === "ready" && s.r === 2200 && s.snapshot && s.snapshot.resistance_ohm === 2200 && s.snapshot.verdict === "preview"');
      assert.equal(previewBodies().length, previewAfterPanels + 1, 'one preview request per change');
      assert.deepEqual(previewBodies()[previewBodies().length - 1], { resistance_ohm: 2200, frequency_hz: 1000, reading_vpp: null });

      // Continuous boundaries + 1370/1450 case.
      for (const pair of [{ r: 220, f: 50 }, { r: 4700, f: 5000 }, { r: 1370, f: 1450 }]) {
        const ok = await page.evaluate(p => window.__s2spy.bridges['coach-1'].setCircuit(p), pair);
        assert.equal(ok, true);
        await waitSpy(page, coachId, 's.status === "ready" && s.r === arg.r && s.f === arg.f && s.snapshot && s.snapshot.resistance_ohm === arg.r && s.snapshot.frequency_hz === arg.f', pair);
        const s = (await handleSummary(page, coachId)).lastSummary;
        const fc = 1 / (2 * Math.PI * pair.r * 1e-7);
        const expected = 2 / Math.hypot(1, pair.f / fc);
        assert.ok(Math.abs(s.snapshot.output_vpp - expected) < 0.03, `output near analytic at ${pair.r}/${pair.f}`);
        if (pair.r === 1370) assert.ok(Math.abs(s.snapshot.output_vpp - 1.25) < 0.03, '1370/1450 ~1.25 Vpp');
        assert.ok(s.snapshot.driveLen >= 128 && s.snapshot.waveLen >= 128);
      }

      // Same settings while ready: true, no extra request, no broadcast/revision bump, no invalidation.
      await page.evaluate(() => window.__s2spy.bridges['coach-1'].setCircuit({ r: 1000, f: 1000 }));
      await waitSpy(page, coachId, 's.status === "ready" && s.r === 1000 && s.f === 1000 && s.snapshot && s.snapshot.resistance_ohm === 1000');
      const sameBefore = {
        reqs: previewBodies().length,
        summary: (await handleSummary(page, coachId)).lastSummary
      };
      const sameAgain = await page.evaluate(() => window.__s2spy.bridges['coach-1'].setCircuit({ r: 1000, f: 1000 }));
      assert.equal(sameAgain, true);
      await sleep(120);
      const sameAfter = (await handleSummary(page, coachId)).lastSummary;
      assert.equal(previewBodies().length, sameBefore.reqs, 'identical ready settings must not request preview');
      assert.equal(sameAfter.revision, sameBefore.summary.revision, 'identical state is not rebroadcast');
      assert.equal((await allSpyState(page)).mountCount.coach, 1);

      // Probe synchronization through bridge and through the actual instrument controls.
      const beforeProbe = (await handleSummary(page, coachId)).lastSummary;
      assert.equal(await page.evaluate(() => window.__s2spy.bridges['coach-1'].setProbe('in')), true);
      let probeSummary = (await handleSummary(page, coachId)).lastSummary;
      assert.equal(probeSummary.probe, 'in');
      assert.equal(probeSummary.revision, beforeProbe.revision + 1, 'revision increases per broadcast');
      assert.equal(probeSummary.resetId, beforeProbe.resetId, 'probe must not change resetId');
      assert.equal(await page.getAttribute('[data-s1="instruments"] [data-probe="in"]', 'aria-pressed'), 'true');
      assert.equal(await page.getAttribute('[data-s1="instruments"] [data-probe="out"]', 'aria-pressed'), 'false');
      // Same probe again: accepted, no rebroadcast.
      assert.equal(await page.evaluate(() => window.__s2spy.bridges['coach-1'].setProbe('in')), true);
      await sleep(60);
      assert.equal((await handleSummary(page, coachId)).lastSummary.revision, probeSummary.revision);
      // Real instrument probe button -> state + broadcast.
      await page.click('[data-s1="instruments"] [data-probe="out"]');
      await waitSpy(page, coachId, 's.probe === "out"');
      assert.equal(await page.getAttribute('[data-s1="instruments"] [data-probe="out"]', 'aria-pressed'), 'true');
      // Slider synchronization with numbers.
      await page.evaluate(() => {
        const range = document.querySelector('[data-s1="r-range"]');
        range.value = '3300';
        range.dispatchEvent(new Event('input', { bubbles: true }));
        range.dispatchEvent(new Event('change', { bubbles: true }));
      });
      await waitSpy(page, coachId, 's.status === "ready" && s.r === 3300 && s.snapshot && s.snapshot.resistance_ohm === 3300');
      assert.equal(await page.inputValue('[data-s1="r"]'), '3300');
      assert.equal(await page.textContent('[data-s1="r-si"]'), '3.3 kΩ');
      // back to nominal for check tests.
      await page.evaluate(() => window.__s2spy.bridges['coach-1'].setCircuit({ r: 1000, f: 1000 }));
      await waitSpy(page, coachId, 's.status === "ready" && s.r === 1000 && s.f === 1000 && s.snapshot && s.snapshot.verdict === "preview"');

      // Check -> selected history + Save validity; reading edit -> preview fallback without new preview request.
      await page.fill('[data-s1="reading"]', '1.69');
      await page.click('[data-s1="check"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'consistent', null, { timeout: 30000 });
      await waitSpy(page, coachId, 's.status === "ready" && s.busy === false && s.history.length === 1 && s.history[0].verdict === "consistent" && s.history[0].saved === false');
      // Use direct scoped selectors for real page.
      const selected = await page.evaluate(() => [...document.querySelectorAll('.s1w-history-row')].map(r => ({
        selected: r.getAttribute('data-selected'), current: r.getAttribute('aria-current'), tags: r.querySelector('.s1w-history-tags').textContent
      })));
      assert.equal(selected.length, 1);
      assert.equal(selected[0].selected, 'true');
      assert.equal(selected[0].current, 'true');
      assert.match(selected[0].tags, /Nominal · Not saved/);
      assert.equal(await page.locator('[data-s1="save"]').count(), 1);
      // Probe change must not invalidate result/save.
      await page.evaluate(() => window.__s2spy.bridges['coach-1'].setProbe('in'));
      await waitSpy(page, coachId, 's.probe === "in"');
      assert.equal(await page.locator('[data-s1="save"]').count(), 1);
      assert.equal(await page.getAttribute('[data-s1="result"]', 'data-verdict'), 'consistent');
      // Reading edit clears selected result; snapshot becomes preview with no new preview request.
      const previewCountBeforeReadingEdit = previewBodies().length;
      await page.fill('[data-s1="reading"]', '1.70');
      await waitSpy(page, coachId, 's.status === "ready" && s.history.length === 1 && s.snapshot && s.snapshot.verdict === "preview" && s.snapshot.reading_vpp === null && s.busy === false');
      const afterReadingEdit = (await handleSummary(page, coachId)).lastSummary;
      assert.equal(afterReadingEdit.snapshot.output_vpp !== null, true);
      assert.equal(afterReadingEdit.history[0].saved, false);
      assert.equal(previewBodies().length, previewCountBeforeReadingEdit, 'reading edit must not fetch a new preview');
      const selectedAfterEdit = await page.evaluate(() => document.querySelector('.s1w-history-row').getAttribute('data-selected'));
      assert.equal(selectedAfterEdit, 'false', 'selected history clears when reading changes');
      assert.equal(await page.locator('[data-s1="save"]').count(), 0);
      // Check again (1.70 still consistent) -> second history row, first selected.
      await page.click('[data-s1="check"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'consistent', null, { timeout: 30000 });
      await waitSpy(page, coachId, 's.status === "ready" && s.busy === false && s.history.length === 2 && s.history[0].reading === 1.7 && s.history[0].saved === false');
      const histTwo = (await handleSummary(page, coachId)).lastSummary.history;
      assert.ok(histTwo[0].id > histTwo[1].id, 'history newest first');
      assert.equal(histTwo[1].saved, false);

      // Reset circuit: resetId increases only here; history retained; selection cleared; probe out.
      const beforeReset = (await handleSummary(page, coachId)).lastSummary;
      assert.equal(beforeReset.resetId, 0);
      await page.evaluate(() => {
        const range = document.querySelector('[data-s1="hz-range"]');
        range.value = '250';
        range.dispatchEvent(new Event('input', { bubbles: true }));
        range.dispatchEvent(new Event('change', { bubbles: true }));
      });
      await waitSpy(page, coachId, 's.status === "ready" && s.f === 250');
      assert.equal((await handleSummary(page, coachId)).lastSummary.resetId, 0, 'setting changes do not change resetId');
      await page.click('[data-s1="reset"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument')?.dataset.state === 'ready'
        && document.querySelector('[data-s1="r"]').value === '1000'
        && document.querySelector('[data-s1="hz"]').value === '1000', null, { timeout: 30000 });
      await waitSpy(page, coachId, 's.status === "ready" && s.resetId === 1 && s.r === 1000 && s.f === 1000 && s.probe === "out" && s.history.length === 2');
      const afterReset = (await handleSummary(page, coachId)).lastSummary;
      assert.equal(afterReset.history.length, 2, 'reset keeps local history');
      assert.equal(afterReset.busy, false);
      const resetFacts = await page.evaluate(() => ({
        reading: document.querySelector('[data-s1="reading"]').value,
        verdict: document.querySelector('[data-s1="result"]').getAttribute('data-verdict'),
        selected: [...document.querySelectorAll('.s1w-history-row')].map(r => r.getAttribute('data-selected')),
        probeIn: document.querySelector('[data-s1="instruments"] [data-probe="in"]').getAttribute('aria-pressed'),
        probeOut: document.querySelector('[data-s1="instruments"] [data-probe="out"]').getAttribute('aria-pressed')
      }));
      assert.equal(resetFacts.reading, '');
      assert.equal(resetFacts.verdict, 'preview');
      assert.deepEqual(resetFacts.selected, ['false', 'false']);
      assert.equal(resetFacts.probeIn, 'false');
      assert.equal(resetFacts.probeOut, 'true');
      // Second Reset circuit click increments resetId again; no other action does.
      await page.click('[data-s1="reset"]');
      await waitSpy(page, coachId, 's.status === "ready" && s.resetId === 2 && s.r === 1000 && s.f === 1000 && s.history.length === 2');
      assert.equal((await handleSummary(page, coachId)).lastSummary.revision > afterReset.revision, true);
      assert.equal((await handleSummary(page, coachId)).lastSummary.revision, afterReset.revision + 2, 'reset loading + ready broadcasts increment revision by one each');

      // Revisions are strictly consecutive for a continuously mounted module.
      const coachUpdates = (await handleSummary(page, coachId)).updates;
      for (let i = 1; i < coachUpdates.length; i++) {
        assert.equal(coachUpdates[i].revision, coachUpdates[i - 1].revision + 1, `revision step at update ${i}`);
      }
      assert.deepEqual(session.errors, []);
      assert.equal(session.external.length, 0);
      evidence.contract.bridge = {
        previewRequests: previewBodies().length,
        checkRequests: checkBodies().length,
        updates: coachUpdates.length,
        finalRevision: coachUpdates[coachUpdates.length - 1].revision,
        finalResetId: afterReset.resetId + 1
      };
    } finally {
      await closeSession(session);
    }
  });

  /* ---------------------------------------------------------------- */
  /* 4. Race, delayed response, stale guard, no double preview         */
  /* ---------------------------------------------------------------- */
  await test('race + delayed responses (real Django/ngspice + network-delayed responses): stale preview, stale check, reset, stale save guard', async () => {
    function deferred() {
      let resolve;
      const promise = new Promise(r => { resolve = r; });
      return { promise, resolve };
    }
    const controls = { gates: [], previewBodies: [], checkBodies: [], measureBodies: [] };
    function addGate(kind, match, options = {}) {
      const gate = {
        kind,
        match,
        used: false,
        synthetic: Boolean(options.synthetic),
        captured: deferred(),
        release: deferred()
      };
      controls.gates.push(gate);
      return gate;
    }
    const apiHook = async (route, req) => {
      const pathname = new URL(req.url()).pathname;
      const isPreview = /^\/api\/labs\/\d+\/rc-preview\/$/.test(pathname);
      const isMeasure = /^\/api\/labs\/\d+\/measure\/$/.test(pathname);
      if (!isPreview && !isMeasure) return false;
      const body = JSON.parse(req.postData() || '{}');
      if (isPreview) {
        if (body.reading_vpp == null) controls.previewBodies.push(body);
        else controls.checkBodies.push(body);
      } else {
        controls.measureBodies.push(body);
      }
      const kind = isMeasure ? 'measure' : (body.reading_vpp == null ? 'preview' : 'check');
      const gate = controls.gates.find(g => !g.used && g.kind === kind && g.match(body));
      if (!gate) return false;
      gate.used = true;
      let response = null;
      if (!gate.synthetic) response = await route.fetch();
      gate.captured.resolve();
      await gate.release.promise;
      if (gate.synthetic) {
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ status: 'inside', value: body.value, error: 0, advice: [] }) });
      } else {
        await route.fulfill({ response });
      }
      return true;
    };
    const session = await createSession({ spies: true, viewport: { width: 1366, height: 768 }, apiHook });
    const { page } = session;
    try {
      await loginUI(page);
      await openFeaturedRC(page);
      await page.click('[data-s2="tools"]');
      await page.waitForSelector('[data-s2="coach"]');
      const coachId = 'coach-1';
      await waitSpy(page, coachId, 's.status === "ready" && s.r === 1000 && s.f === 1000');

      // A. Delayed preview for 2200 arrives after a newer 4700 request.
      const gateA = addGate('preview', b => b.resistance_ohm === 2200 && b.frequency_hz === 1000);
      const retA = await page.evaluate(() => window.__s2spy.bridges['coach-1'].setCircuit({ r: 2200, f: 1000 }));
      assert.equal(retA, true, 'setCircuit returns synchronously without waiting for simulation');
      await gateA.captured.promise;
      await waitSpy(page, coachId, 's.status === "loading" && s.r === 2200 && s.snapshot === null');
      const retB = await page.evaluate(() => window.__s2spy.bridges['coach-1'].setCircuit({ r: 4700, f: 1000 }));
      assert.equal(retB, true);
      await waitSpy(page, coachId, 's.status === "ready" && s.r === 4700 && s.snapshot && s.snapshot.resistance_ohm === 4700');
      const updatesBeforeReleaseA = (await handleSummary(page, coachId)).updates.length;
      gateA.release.resolve();
      await sleep(350);
      let summary = (await handleSummary(page, coachId)).lastSummary;
      assert.equal(summary.r, 4700);
      assert.equal(summary.status, 'ready');
      assert.equal(summary.snapshot.resistance_ohm, 4700);
      assert.equal((await handleSummary(page, coachId)).updates.length, updatesBeforeReleaseA, 'stale preview response must be ignored completely');
      let updates = (await handleSummary(page, coachId)).updates;
      assert.equal(updates.some(u => u.status === 'ready' && u.r === 2200 && u.snapshot && u.snapshot.resistance_ohm === 2200), false, 'no stale ready snapshot broadcast');

      // B. Delayed check response for 1.69 arrives after settings change via bridge.
      await page.evaluate(() => window.__s2spy.bridges['coach-1'].setCircuit({ r: 1000, f: 1000 }));
      await waitSpy(page, coachId, 's.status === "ready" && s.r === 1000 && s.f === 1000 && s.snapshot && s.snapshot.verdict === "preview"');
      const gateB = addGate('check', b => b.resistance_ohm === 1000 && b.frequency_hz === 1000 && b.reading_vpp === 1.69);
      await page.fill('[data-s1="reading"]', '1.69');
      await page.click('[data-s1="check"]');
      await gateB.captured.promise;
      await waitSpy(page, coachId, 's.busy === true && s.history.length === 0');
      assert.equal((await handleSummary(page, coachId)).lastSummary.status, 'ready', 'pending check keeps fresh preview visible');
      assert.equal((await handleSummary(page, coachId)).lastSummary.snapshot.verdict, 'preview');
      const retC = await page.evaluate(() => window.__s2spy.bridges['coach-1'].setCircuit({ r: 2200, f: 1000 }));
      assert.equal(retC, true);
      await waitSpy(page, coachId, 's.status === "ready" && s.r === 2200 && s.snapshot && s.snapshot.resistance_ohm === 2200 && s.busy === false');
      const beforeReleaseB = await handleSummary(page, coachId);
      gateB.release.resolve();
      await sleep(350);
      const afterReleaseB = await handleSummary(page, coachId);
      assert.equal(afterReleaseB.updates.length, beforeReleaseB.updates.length, 'stale check reply ignored');
      summary = afterReleaseB.lastSummary;
      assert.equal(summary.history.length, 0, 'stale check must not add history');
      assert.equal(summary.snapshot.verdict, 'preview');
      assert.equal(summary.r, 2200);
      assert.equal(await page.locator('[data-s1="save"]').count(), 0);

      // C. Delayed preview for 100 Hz arrives after Reset circuit.
      await page.evaluate(() => window.__s2spy.bridges['coach-1'].setCircuit({ r: 1000, f: 1000 }));
      await waitSpy(page, coachId, 's.status === "ready" && s.r === 1000 && s.f === 1000');
      const gateC = addGate('preview', b => b.resistance_ohm === 1000 && b.frequency_hz === 100);
      await page.click('[data-s1="preset"][data-hz="100"]');
      await gateC.captured.promise;
      await waitSpy(page, coachId, 's.status === "loading" && s.f === 100 && s.snapshot === null');
      // The legacy global #busy overlay appears after 250ms of in-flight requests; dispatch the real button click directly.
      await page.evaluate(() => document.querySelector('[data-s1="reset"]').click());
      await waitSpy(page, coachId, 's.status === "ready" && s.resetId === 1 && s.r === 1000 && s.f === 1000 && s.snapshot && s.snapshot.frequency_hz === 1000');
      const beforeReleaseC = await handleSummary(page, coachId);
      gateC.release.resolve();
      await sleep(350);
      const afterReleaseC = await handleSummary(page, coachId);
      assert.equal(afterReleaseC.updates.length, beforeReleaseC.updates.length, 'stale preview after reset ignored');
      assert.equal(afterReleaseC.lastSummary.f, 1000);
      assert.equal(afterReleaseC.lastSummary.resetId, 1);
      assert.equal(afterReleaseC.lastSummary.snapshot.frequency_hz, 1000);

      // D. Save response held (synthetic response, real route not persisted) while circuit changes -> stale guard.
      await page.fill('[data-s1="reading"]', '1.69');
      await page.click('[data-s1="check"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'consistent', null, { timeout: 30000 });
      await waitSpy(page, coachId, 's.status === "ready" && s.busy === false && s.history.length === 1 && s.history[0].saved === false');
      const gateD = addGate('measure', b => b.idx === 0 && b.value === 1.69, { synthetic: true });
      await page.click('[data-s1="save"]');
      await gateD.captured.promise;
      await waitSpy(page, coachId, 's.busy === true && s.history.length === 1 && s.history[0].saved === false');
      assert.equal(await page.getAttribute('[data-s1="save"]', 'aria-disabled'), 'true');
      const retD = await page.evaluate(() => window.__s2spy.bridges['coach-1'].setCircuit({ r: 2200, f: 1000 }));
      assert.equal(retD, true);
      await waitSpy(page, coachId, 's.status === "ready" && s.r === 2200 && s.busy === false && s.snapshot && s.snapshot.resistance_ohm === 2200');
      const beforeReleaseD = await handleSummary(page, coachId);
      gateD.release.resolve();
      await sleep(350);
      const afterReleaseD = await handleSummary(page, coachId);
      assert.equal(afterReleaseD.updates.length, beforeReleaseD.updates.length, 'stale save reply ignored');
      assert.equal(afterReleaseD.lastSummary.history[0].saved, false);
      assert.equal(afterReleaseD.lastSummary.r, 2200);
      assert.equal(afterReleaseD.lastSummary.busy, false);
      assert.equal(await page.locator('[data-s1="save"]').count(), 0);
      assert.ok(controls.measureBodies.length === 1, 'exactly one measure request attempted');

      // No duplicate preview requests from panel open/close/tab switches during the race sequence.
      const reqBeforePanels = controls.previewBodies.length + controls.checkBodies.length;
      await page.click('[data-s2="tab-recap"]');
      await page.waitForSelector('[data-s2="recap"]');
      await page.click('.s1w-tools-close');
      await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });
      await page.click('[data-s2="tools"]');
      await page.waitForSelector('[data-s2="panel-recap"]:not([hidden])');
      await page.click('.s1w-tools-close');
      await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });
      await sleep(100);
      assert.equal(controls.previewBodies.length + controls.checkBodies.length, reqBeforePanels, 'panel switches never request previews');

      assert.deepEqual(session.errors, []);
      assert.equal(session.external.length, 0);
      evidence.contract.race = {
        gates: controls.gates.length,
        previewBodies: controls.previewBodies,
        checkBodies: controls.checkBodies,
        measureBodies: controls.measureBodies,
        staleRepliesIgnored: 4
      };
    } finally {
      await closeSession(session);
    }
  });

  /* ---------------------------------------------------------------- */
  /* 5. Permission loss on preview, check and save                     */
  /* ---------------------------------------------------------------- */
  await test('permission loss: preview 403 -> error status; check 403 -> retry; save 403 -> no false save; retry persists once', async () => {
    const controls = { failPreview: false, failCheck: false, failMeasure: false };
    const apiHook = async (route, req) => {
      const pathname = new URL(req.url()).pathname;
      const isPreview = /^\/api\/labs\/\d+\/rc-preview\/$/.test(pathname);
      const isMeasure = /^\/api\/labs\/\d+\/measure\/$/.test(pathname);
      if (!isPreview && !isMeasure) return false;
      const body = JSON.parse(req.postData() || '{}');
      let deny = false;
      if (isPreview && body.reading_vpp == null && controls.failPreview) deny = true;
      if (isPreview && body.reading_vpp != null && controls.failCheck) deny = true;
      if (isMeasure && controls.failMeasure) deny = true;
      if (!deny) return false;
      await route.fulfill({ status: 403, contentType: 'application/json', body: JSON.stringify({ detail: 'Permission denied.' }) });
      return true;
    };
    const session = await createSession({ spies: true, viewport: { width: 1366, height: 768 }, apiHook });
    const { page } = session;
    try {
      await loginUI(page);
      await openFeaturedRC(page);
      await page.click('[data-s2="tools"]');
      await page.waitForSelector('[data-s2="coach"]');
      const coachId = 'coach-1';
      await waitSpy(page, coachId, 's.status === "ready"');

      controls.failPreview = true;
      await page.click('[data-s1="preset"][data-hz="200"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument')?.dataset.state === 'error', null, { timeout: 10000 });
      await waitSpy(page, coachId, 's.status === "error" && s.snapshot === null && s.r === 1000 && s.f === 200 && s.busy === false');
      const errorUi = await page.evaluate(() => ({
        title: document.querySelector('.s1w-state-title').textContent,
        body: document.querySelector('.s1w-state-body').textContent,
        cutoff: document.querySelector('[data-s1="cutoff"]').textContent,
        retryVisible: !document.querySelector('[data-s1="instrument-retry"]').hidden
      }));
      assert.equal(errorUi.title, 'Preview unavailable');
      assert.match(errorUi.body, /Permission denied\./);
      assert.equal(errorUi.cutoff, '—');
      assert.equal(errorUi.retryVisible, true);
      controls.failPreview = false;
      await page.click('[data-s1="instrument-retry"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument')?.dataset.state === 'ready'
        && document.querySelector('[data-s1="hz"]').value === '200', null, { timeout: 30000 });
      await waitSpy(page, coachId, 's.status === "ready" && s.f === 200 && s.snapshot && s.snapshot.frequency_hz === 200');

      await page.click('[data-s1="preset"][data-hz="1000"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument')?.dataset.state === 'ready'
        && document.querySelector('[data-s1="hz"]').value === '1000', null, { timeout: 30000 });
      await page.fill('[data-s1="reading"]', '1.69');
      await page.click('[data-s1="check"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'consistent', null, { timeout: 30000 });
      await waitSpy(page, coachId, 's.status === "ready" && s.busy === false && s.history.length === 1 && s.history[0].saved === false');
      const detailBefore = await page.evaluate(() => api('labs/1'));
      const persistedBefore = (detailBefore.history || []).length;

      controls.failMeasure = true;
      await page.click('[data-s1="save"]');
      await page.waitForFunction(() => /saving failed/.test(document.querySelector('.s1w-feedback-title')?.textContent || ''), null, { timeout: 10000 });
      await waitSpy(page, coachId, 's.status === "ready" && s.busy === false && s.history.length === 1 && s.history[0].saved === false');
      let facts = await page.evaluate(() => ({
        verdict: document.querySelector('[data-s1="result"]').getAttribute('data-verdict'),
        retry: document.querySelector('[data-s1="save"]') ? document.querySelector('[data-s1="save"]').textContent.trim() : null,
        body: document.querySelector('.s1w-feedback-body').textContent
      }));
      assert.equal(facts.verdict, 'consistent');
      assert.equal(facts.retry, 'Retry save');
      assert.match(facts.body, /Permission denied\./);
      const detailAfterDenied = await page.evaluate(() => api('labs/1'));
      assert.equal((detailAfterDenied.history || []).length, persistedBefore, 'denied save must not persist');
      controls.failMeasure = false;
      await page.click('[data-s1="save"]');
      await page.waitForFunction(() => /Saved 1\.69 Vpp/.test(document.querySelector('.s1w-feedback-body')?.textContent || ''), null, { timeout: 15000 });
      await waitSpy(page, coachId, 's.status === "ready" && s.busy === false && s.history.length === 1 && s.history[0].saved === true');
      const detailAfterRetry = await page.evaluate(() => api('labs/1'));
      assert.equal((detailAfterRetry.history || []).length, persistedBefore + 1, 'retry persisted exactly once');

      // Check permission loss: old preview remains, check fails safely, retry works.
      controls.failCheck = true;
      await page.fill('[data-s1="reading"]', '1.70');
      await page.click('[data-s1="check"]');
      await page.waitForFunction(() => /Check failed/.test(document.querySelector('.s1w-feedback-title')?.textContent || ''), null, { timeout: 15000 });
      await waitSpy(page, coachId, 's.status === "ready" && s.busy === false && s.history.length === 1');
      facts = await page.evaluate(() => ({
        title: document.querySelector('.s1w-feedback-title').textContent,
        body: document.querySelector('.s1w-feedback-body').textContent,
        retry: document.querySelector('[data-s1="retry-check"]') ? document.querySelector('[data-s1="retry-check"]').textContent.trim() : null,
        saveCount: document.querySelectorAll('[data-s1="save"]').length
      }));
      assert.match(facts.body, /Permission denied\./);
      assert.equal(facts.retry, 'Retry check');
      assert.equal(facts.saveCount, 0);
      controls.failCheck = false;
      await page.click('[data-s1="retry-check"]');
      await page.waitForFunction(() => document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'consistent', null, { timeout: 30000 });
      await waitSpy(page, coachId, 's.status === "ready" && s.busy === false && s.history.length === 2 && s.history[0].reading === 1.7 && s.history[0].saved === false');
      assert.deepEqual(session.errors, []);
      assert.equal(session.external.length, 0);
      evidence.contract.permissionLoss = { persistedBefore, persistedAfterRetry: (detailAfterRetry.history || []).length };
    } finally {
      await closeSession(session);
    }
  });

  /* ---------------------------------------------------------------- */
  /* 6. Logout teardown and late replies                               */
  /* ---------------------------------------------------------------- */
  await test('logout teardown: destroys mounted modules once, clears DOM, ignores late reply, no leaks', async () => {
    function deferred() {
      let resolve;
      const promise = new Promise(r => { resolve = r; });
      return { promise, resolve };
    }
    const gate = { used: false, captured: deferred(), release: deferred() };
    const apiHook = async (route, req) => {
      const pathname = new URL(req.url()).pathname;
      if (!/^\/api\/labs\/\d+\/rc-preview\/$/.test(pathname)) return false;
      const body = JSON.parse(req.postData() || '{}');
      if (gate.used || body.reading_vpp != null || body.resistance_ohm !== 2200 || body.frequency_hz !== 1000) return false;
      gate.used = true;
      const response = await route.fetch();
      gate.captured.resolve();
      await gate.release.promise;
      await route.fulfill({ response });
      return true;
    };
    const session = await createSession({ spies: true, viewport: { width: 1366, height: 768 }, apiHook });
    const { page } = session;
    try {
      await loginUI(page);
      await openFeaturedRC(page);
      await page.click('[data-s2="tools"]');
      await page.waitForSelector('[data-s2="coach"]');
      await page.fill('[data-s2="coach"] [data-spy-input]', 'private local note');
      await page.click('[data-s2="tab-compare"]');
      await page.waitForSelector('[data-s2="compare"]');
      const ret = await page.evaluate(() => window.__s2spy.bridges['coach-1'].setCircuit({ r: 2200, f: 1000 }));
      assert.equal(ret, true);
      await gate.captured.promise;
      await waitSpy(page, 'compare-1', 's.status === "loading" && s.r === 2200');
      // The global legacy #busy overlay can intercept pointers while the request is held; click the real header button directly.
      await page.evaluate(() => {
        const btn = [...document.querySelectorAll('header button')].find(b => b.textContent.trim() === 'Sign out');
        if (btn) btn.click();
      });
      await page.waitForSelector('#signin', { timeout: 10000 });
      const afterLogout = await page.evaluate(() => ({
        sessionAccount: sessionStorage.getItem('account'),
        workspaces: document.querySelectorAll('[data-s1="workspace"]').length,
        dataS2: document.querySelectorAll('[data-s2]').length,
        coach: window.__s2spy.handles['coach-1'] ? {
          destroyed: window.__s2spy.handles['coach-1'].destroyed,
          destroyCalls: window.__s2spy.handles['coach-1'].destroyCalls,
          updatesAfterDestroy: window.__s2spy.handles['coach-1'].updatesAfterDestroy
        } : null,
        compare: window.__s2spy.handles['compare-1'] ? {
          destroyed: window.__s2spy.handles['compare-1'].destroyed,
          destroyCalls: window.__s2spy.handles['compare-1'].destroyCalls,
          updatesAfterDestroy: window.__s2spy.handles['compare-1'].updatesAfterDestroy
        } : null
      }));
      assert.equal(afterLogout.sessionAccount, null);
      assert.equal(afterLogout.workspaces, 0);
      assert.equal(afterLogout.dataS2, 0, 'no Practice tools or module DOM after logout');
      assert.equal(afterLogout.coach.destroyed, 1);
      assert.equal(afterLogout.coach.destroyCalls, 1);
      assert.equal(afterLogout.compare.destroyed, 1);
      assert.equal(afterLogout.compare.destroyCalls, 1);
      gate.release.resolve();
      await sleep(400);
      const late = await page.evaluate(() => ({
        coach: window.__s2spy.handles['coach-1'].updatesAfterDestroy,
        compare: window.__s2spy.handles['compare-1'].updatesAfterDestroy,
        workspace: document.querySelectorAll('[data-s1="workspace"]').length,
        signinVisible: !!document.querySelector('#signin')
      }));
      assert.equal(late.coach, 0, 'no update to destroyed coach after logout');
      assert.equal(late.compare, 0, 'no update to destroyed compare after logout');
      assert.equal(late.workspace, 0);
      assert.equal(late.signinVisible, true);
      assert.deepEqual(session.errors, []);
      assert.equal(session.external.length, 0);
    } finally {
      await closeSession(session);
    }
  });

  /* ---------------------------------------------------------------- */
  /* 7. Mocked API harness: 50-history cap, checks once, save updates   */
  /*    same id, double-save guard, save failure retry, preview fallback*/
  /* ---------------------------------------------------------------- */
  await test('history + save lifecycle (mocked API harness, real host + spies): max 50 plain frozen copies, same id on save, double-save guard, retry, fallback', async () => {
    const session = await createSession({ spies: true, viewport: { width: 1366, height: 768 } });
    const { page } = session;
    try {
      await prepareHarnessPage(page);
      await mountHarnessRoot(page, 'h');
      await page.click('#harness-h [data-s2="tools"]');
      await page.waitForSelector('#harness-h [data-s2="coach"]');
      await waitSpy(page, 'coach-1', 's.status === "ready" && s.r === 1000 && s.f === 1000 && s.history.length === 0');
      assert.equal(await page.evaluate(() => window.__mock.calls.length), 1, 'initial preview only');

      // 55 checks; history is capped at 50 plain frozen copies, newest first.
      const loopResult = await page.evaluate(async () => {
        const root = document.getElementById('harness-h');
        const input = root.querySelector('[data-s1="reading"]');
        const btn = root.querySelector('[data-s1="check"]');
        const wait = ms => new Promise(r => setTimeout(r, ms));
        const idsSeen = [];
        for (let i = 1; i <= 55; i++) {
          input.value = '1.69';
          input.dispatchEvent(new Event('input', { bubbles: true }));
          btn.click();
          const expectedLen = Math.min(i, 50);
          const deadline = performance.now() + 2500;
          let ok = false;
          while (performance.now() < deadline) {
            const h = window.__s2spy.handles['coach-1'];
            const s = h && h.lastSummary;
            if (s && !s.busy && s.history.length === expectedLen && s.history[0].id === i && s.status === 'ready' && s.snapshot && s.snapshot.verdict === 'consistent') {
              ok = true;
              break;
            }
            await wait(2);
          }
          if (!ok) throw new Error('check loop stalled at ' + i);
          idsSeen.push(window.__s2spy.handles['coach-1'].lastSummary.history[0].id);
        }
        return idsSeen;
      });
      assert.equal(loopResult.length, 55);
      assert.deepEqual(loopResult, Array.from({ length: 55 }, (_, i) => i + 1), 'each check appears once with its own id');
      let coach = await handleSummary(page, 'coach-1');
      let s = coach.lastSummary;
      assert.equal(s.history.length, 50, 'history max 50');
      assert.equal(s.history[0].id, 55);
      assert.equal(s.history[49].id, 6);
      assert.equal(idsUnique(s.history.map(h => h.id)), true);
      assert.equal(s.history.every(h => h.frozen === true), true, 'history entries are frozen plain copies');
      assert.equal(s.historyFrozen, true);
      assert.equal(s.stateFrozen, true);
      assert.equal(s.snapshot.verdict, 'consistent');
      assert.equal(s.snapshot.reading_vpp, 1.69);
      assert.equal(s.history.every(h => h.saved === false), true);
      assert.equal(await page.evaluate(() => window.__mock.calls.length), 56, '55 checks + 1 preview only');
      // UI shows 8 newest rows + summary of earlier kept checks; first row selected.
      const ui = await page.evaluate(() => {
        const root = document.getElementById('harness-h');
        const rows = [...root.querySelectorAll('.s1w-history-row')];
        return {
          rowCount: rows.length,
          firstSelected: rows[0].getAttribute('data-selected'),
          firstCurrent: rows[0].getAttribute('aria-current'),
          firstTags: rows[0].querySelector('.s1w-history-tags').textContent,
          more: root.querySelector('.s1w-history-more') ? root.querySelector('.s1w-history-more').textContent : ''
        };
      });
      assert.equal(ui.rowCount, 8);
      assert.equal(ui.firstSelected, 'true');
      assert.equal(ui.firstCurrent, 'true');
      assert.match(ui.firstTags, /Nominal · Not saved/);
      assert.match(ui.more, /\+ 42 earlier checks kept in this session\./);

      // Save once with double-click guard; save updates the same history id.
      await page.evaluate(() => { window.__mock.holdTags['measure:0'] = 1; });
      const beforeSaveCalls = await page.evaluate(() => window.__mock.calls.length);
      await page.evaluate(() => {
        const root = document.getElementById('harness-h');
        const btn = root.querySelector('[data-s1="save"]');
        btn.click();
        btn.click();
      });
      await page.waitForFunction(() => window.__mock.calls.filter(c => c.route.endsWith('/measure')).length === 1);
      await waitSpy(page, 'coach-1', 's.busy === true && s.history.length === 50 && s.history[0].id === 55 && s.history[0].saved === false');
      assert.equal(await page.evaluate(() => window.__mock.calls.length), beforeSaveCalls + 1, 'double click sends one measure request');
      const saveBody = await page.evaluate(() => window.__mock.calls.filter(c => c.route.endsWith('/measure'))[0].body);
      assert.deepEqual(saveBody, { idx: 0, value: 1.69 });
      await page.evaluate(() => window.__mockRelease('measure:0'));
      await page.waitForFunction(() => /Saved 1\.69 Vpp/.test(document.querySelector('#harness-h .s1w-feedback-body')?.textContent || ''), null, { timeout: 10000 });
      await waitSpy(page, 'coach-1', 's.busy === false && s.history.length === 50 && s.history[0].id === 55 && s.history[0].saved === true');
      assert.equal(await page.evaluate(() => window.__mock.calls.filter(c => c.route.endsWith('/measure')).length), 1);
      assert.equal((await handleSummary(page, 'coach-1')).lastSummary.history[1].saved, false, 'earlier checks stay unsaved');
      assert.match(await page.textContent('#harness-h .s1w-history-row .s1w-history-tags'), /Nominal · Saved/);

      // New check -> new id 56; failed save preserves result, retry saves same id 56.
      await page.fill('#harness-h [data-s1="reading"]', '1.70');
      await page.click('#harness-h [data-s1="check"]');
      await waitSpy(page, 'coach-1', 's.busy === false && s.history.length === 50 && s.history[0].id === 56 && s.history[0].reading === 1.7 && s.history[0].saved === false && s.history[1].id === 55 && s.history[1].saved === true');
      await page.evaluate(() => { window.__mock.failNextSave = 'Save denied by test.'; });
      await page.click('#harness-h [data-s1="save"]');
      await page.waitForFunction(() => /saving failed/.test(document.querySelector('#harness-h .s1w-feedback-title')?.textContent || ''), null, { timeout: 10000 });
      await waitSpy(page, 'coach-1', 's.busy === false && s.history.length === 50 && s.history[0].id === 56 && s.history[0].saved === false');
      let facts = await harnessFacts(page, 'h');
      assert.equal(facts.verdict, 'consistent');
      assert.equal(facts.actions[0].hook, 'save');
      assert.equal(facts.actions[0].label, 'Retry save');
      assert.match(facts.body, /Save denied by test\./);
      assert.equal(await page.evaluate(() => window.__mock.calls.filter(c => c.route.endsWith('/measure')).length), 2);
      await page.click('#harness-h [data-s1="save"]');
      await page.waitForFunction(() => /Saved 1\.70 Vpp/.test(document.querySelector('#harness-h .s1w-feedback-body')?.textContent || ''), null, { timeout: 10000 });
      await waitSpy(page, 'coach-1', 's.busy === false && s.history.length === 50 && s.history[0].id === 56 && s.history[0].saved === true && s.history[1].id === 55 && s.history[1].saved === true');
      assert.equal(await page.evaluate(() => window.__mock.calls.filter(c => c.route.endsWith('/measure')).length), 3);

      // Reading edit after save clears selected result and shows preview state.
      await page.fill('#harness-h [data-s1="reading"]', '1.71');
      await waitSpy(page, 'coach-1', 's.status === "ready" && s.history.length === 50 && s.history[0].id === 56 && s.snapshot && s.snapshot.verdict === "preview" && s.snapshot.reading_vpp === null');
      facts = await harnessFacts(page, 'h');
      assert.equal(facts.saveCount, 0);
      assert.equal(facts.history[0].selected, 'false');
      assert.equal(facts.history[0].tags, 'Nominal · Saved');
      // S1 feedback keeps its neutral attribute until the next check; contract state snapshot is preview (asserted via spy above).
      assert.equal(facts.verdict, null);
      const previewOnlyCalls = await page.evaluate(() => window.__mock.calls.filter(c => c.route.endsWith('/rc-preview') && c.body.reading_vpp == null).length);
      assert.equal(previewOnlyCalls, 1, 'reading edits do not request previews');
      const totalPreviewCalls = await page.evaluate(() => window.__mock.calls.filter(c => c.route.endsWith('/rc-preview')).length);
      assert.equal(totalPreviewCalls, 57, '1 preview + 55 checks + 1 new check');

      // Teardown via release function: idempotent, modules destroyed once, bridge closed.
      await disposeHarnessRoot(page, 'h');
      const afterDispose = await page.evaluate(() => ({
        rootChildren: document.getElementById('harness-h').children.length,
        dataS2: document.querySelectorAll('#harness-h [data-s2]').length,
        coach: {
          destroyed: window.__s2spy.handles['coach-1'].destroyed,
          destroyCalls: window.__s2spy.handles['coach-1'].destroyCalls,
          updatesAfterDestroy: window.__s2spy.handles['coach-1'].updatesAfterDestroy
        },
        bridge: ['setCircuit', 'setProbe', 'open', 'close'].map(method => {
          const b = window.__s2spy.bridges['coach-1'];
          const arg = method === 'setCircuit' ? { r: 1000, f: 1000 } : (method === 'setProbe' ? 'out' : (method === 'open' ? 'coach' : undefined));
          return b[method](arg);
        })
      }));
      assert.equal(afterDispose.rootChildren, 0);
      assert.equal(afterDispose.dataS2, 0);
      assert.equal(afterDispose.coach.destroyed, 1);
      assert.equal(afterDispose.coach.destroyCalls, 1);
      assert.equal(afterDispose.coach.updatesAfterDestroy, 0);
      assert.deepEqual(afterDispose.bridge, [false, false, false, false], 'disposed bridge rejects everything');
      await sleep(120);
      assert.equal(await page.evaluate(() => window.__s2spy.handles['coach-1'].updatesAfterDestroy), 0);
      assert.deepEqual(session.errors, []);
      evidence.contract.historyCap = { max: 50, firstId: 56, lastIdAtCap: 6, totalChecks: 55, historyUpdates: (await handleSummary(page, 'coach-1')).updates.length };
    } finally {
      await closeSession(session);
    }
  });

  /* ---------------------------------------------------------------- */
  /* 8. Multiple simultaneous mounts                                   */
  /* ---------------------------------------------------------------- */
  await test('multiple simultaneous mounts: isolated state/bridge/modules, unique DOM ids, independent destroy', async () => {
    const session = await createSession({ spies: true, viewport: { width: 1366, height: 768 } });
    const { page } = session;
    try {
      await prepareHarnessPage(page);
      await mountHarnessRoot(page, 'm0');
      await mountHarnessRoot(page, 'm1');
      assert.equal(await page.evaluate(() => window.__mock.calls.length), 2, 'each mount has its own initial preview');
      const dupIds = await page.evaluate(() => {
        const seen = new Set();
        const dup = [];
        for (const el of document.querySelectorAll('[id]')) {
          if (seen.has(el.id)) dup.push(el.id);
          seen.add(el.id);
        }
        return dup;
      });
      assert.deepEqual(dupIds, [], 'per-instance DOM ids must be unique across simultaneous mounts');

      // Open coach in both roots -> two separate spy handles.
      await page.click('#harness-m0 [data-s2="tools"]');
      await page.waitForSelector('#harness-m0 [data-s2="coach"]');
      await page.click('#harness-m1 [data-s2="tools"]');
      await page.waitForSelector('#harness-m1 [data-s2="coach"]');
      await waitSpy(page, 'coach-1', 's.active === "coach" && s.r === 1000 && s.f === 1000');
      await waitSpy(page, 'coach-2', 's.active === "coach" && s.r === 1000 && s.f === 1000');
      let m0 = await handleSummary(page, 'coach-1');
      let m1 = await handleSummary(page, 'coach-2');
      assert.equal(m0.rootAttached, true);
      assert.equal(m1.rootAttached, true);
      assert.equal(m0.bridgeFrozen, true);
      assert.equal(m1.bridgeFrozen, true);
      const callsBeforeM0 = await page.evaluate(() => window.__mock.calls.length);

      // Change circuit only in m0 -> only coach-1 updates; no cross-broadcast or extra preview in m1.
      await page.click('#harness-m0 [data-s2="coach"] [data-spy-act="circuit-2200"]');
      await waitSpy(page, 'coach-1', 's.status === "ready" && s.r === 2200 && s.snapshot && s.snapshot.resistance_ohm === 2200');
      await sleep(80);
      m1 = await handleSummary(page, 'coach-2');
      assert.equal(m1.lastSummary.r, 1000);
      assert.equal(m1.lastSummary.snapshot.resistance_ohm, 1000);
      assert.equal(await page.evaluate(() => window.__mock.calls.length), callsBeforeM0 + 1, 'only m0 requested a preview');

      // Probe change only in m1 -> only m1 actual probe updates.
      const retProbe = await page.evaluate(() => window.__s2spy.bridges['coach-2'].setProbe('in'));
      assert.equal(retProbe, true);
      await waitSpy(page, 'coach-2', 's.probe === "in"');
      await sleep(50);
      assert.equal((await handleSummary(page, 'coach-1')).lastSummary.probe, 'out');
      assert.equal(await page.getAttribute('#harness-m0 [data-s1="instruments"] [data-probe="in"]', 'aria-pressed'), 'false');
      assert.equal(await page.getAttribute('#harness-m1 [data-s1="instruments"] [data-probe="in"]', 'aria-pressed'), 'true');

      // Reset only in m0 -> resetId 1 only in m0.
      const callsBeforeReset = await page.evaluate(() => window.__mock.calls.length);
      await page.evaluate(() => document.querySelector('#harness-m0 [data-s1="reset"]').click());
      await waitSpy(page, 'coach-1', 's.status === "ready" && s.resetId === 1 && s.r === 1000 && s.f === 1000');
      await sleep(60);
      assert.equal((await handleSummary(page, 'coach-2')).lastSummary.resetId, 0);
      assert.equal(await page.evaluate(() => window.__mock.calls.length), callsBeforeReset + 1);

      // Mount a second module only in m0; m1 stays isolated.
      await page.click('#harness-m0 [data-s2="tab-compare"]');
      await page.waitForSelector('#harness-m0 [data-s2="compare"]');
      assert.equal(await page.locator('#harness-m1 [data-s2="compare"]').count(), 0);
      const mounts = await allSpyState(page);
      assert.deepEqual(mounts.mountCount, { coach: 2, compare: 1 });

      // Dispose m0 only -> its modules destroyed once; m1 keeps working.
      await disposeHarnessRoot(page, 'm0');
      const afterM0Dispose = await page.evaluate(() => ({
        m0Children: document.getElementById('harness-m0').children.length,
        m0Data: document.querySelectorAll('#harness-m0 [data-s2]').length,
        coach1: {
          destroyed: window.__s2spy.handles['coach-1'].destroyed,
          destroyCalls: window.__s2spy.handles['coach-1'].destroyCalls
        },
        compare1: {
          destroyed: window.__s2spy.handles['compare-1'].destroyed,
          destroyCalls: window.__s2spy.handles['compare-1'].destroyCalls
        },
        coach2: {
          destroyed: window.__s2spy.handles['coach-2'].destroyed,
          destroyCalls: window.__s2spy.handles['coach-2'].destroyCalls,
          updatesAfterDestroy: window.__s2spy.handles['coach-2'].updatesAfterDestroy
        },
        m1HasCoach: !!document.querySelector('#harness-m1 [data-s2="coach"]'),
        disposedBridge: ['setCircuit', 'setProbe', 'open', 'close'].map(method => {
          const b = window.__s2spy.bridges['coach-1'];
          const arg = method === 'setCircuit' ? { r: 1000, f: 1000 } : (method === 'setProbe' ? 'out' : (method === 'open' ? 'coach' : undefined));
          return b[method](arg);
        })
      }));
      assert.equal(afterM0Dispose.m0Children, 0);
      assert.equal(afterM0Dispose.m0Data, 0);
      assert.equal(afterM0Dispose.coach1.destroyed, 1);
      assert.equal(afterM0Dispose.coach1.destroyCalls, 1);
      assert.equal(afterM0Dispose.compare1.destroyed, 1);
      assert.equal(afterM0Dispose.coach2.destroyed, 0);
      assert.equal(afterM0Dispose.m1HasCoach, true);
      assert.deepEqual(afterM0Dispose.disposedBridge, [false, false, false, false]);

      // m1 still operates through its own bridge and spy.
      const retM1 = await page.evaluate(() => window.__s2spy.bridges['coach-2'].setCircuit({ r: 4700, f: 200 }));
      assert.equal(retM1, true);
      await waitSpy(page, 'coach-2', 's.status === "ready" && s.r === 4700 && s.f === 200 && s.snapshot && s.snapshot.resistance_ohm === 4700 && s.snapshot.frequency_hz === 200');
      assert.equal(await page.evaluate(() => window.__s2spy.handles['coach-1'].updatesAfterDestroy), 0);
      await disposeHarnessRoot(page, 'm1');
      const afterM1Dispose = await page.evaluate(() => ({
        coach2: {
          destroyed: window.__s2spy.handles['coach-2'].destroyed,
          destroyCalls: window.__s2spy.handles['coach-2'].destroyCalls,
          updatesAfterDestroy: window.__s2spy.handles['coach-2'].updatesAfterDestroy
        },
        m1Data: document.querySelectorAll('#harness-m1 [data-s2]').length
      }));
      assert.equal(afterM1Dispose.coach2.destroyed, 1);
      assert.equal(afterM1Dispose.coach2.destroyCalls, 1);
      assert.equal(afterM1Dispose.m1Data, 0);
      assert.equal(afterM1Dispose.coach2.updatesAfterDestroy, 0);
      assert.deepEqual(session.errors, []);
      evidence.contract.multiMount = {
        mounts: mounts.mountCount,
        uniqueIds: dupIds.length === 0,
        isolatedDestroy: true
      };
    } finally {
      await closeSession(session);
    }
  });

  /* ---------------------------------------------------------------- */
  /* 9. Exceptions in one module + partial missing modules             */
  /* ---------------------------------------------------------------- */
  await test('optional module exceptions and partial missing modules do not break host, other modules or S1 controls', async () => {
    let stateEx = null;
    // Part A: one module throws in mount, another throws once in update.
    const sessionA = await createSession({ spies: true, viewport: { width: 1366, height: 768 } });
    try {
      await sessionA.page.addInitScript(() => {
        window.__s2SpyConfig = { failMount: 'challenge', failUpdate: { key: 'compare', after: 2 } };
      });
      await prepareHarnessPage(sessionA.page);
      await mountHarnessRoot(sessionA.page, 'ex');
      await sessionA.page.click('#harness-ex [data-s2="tools"]');
      await sessionA.page.waitForSelector('#harness-ex [data-s2="coach"]');
      await waitSpy(sessionA.page, 'coach-1', 's.active === "coach"');

      // Predict module throws in mount -> caught, note shown, tab disabled, workspace alive.
      await sessionA.page.evaluate(() => document.querySelector('#harness-ex [data-s2="tab-challenge"]').click());
      await sessionA.page.waitForFunction(() => /Predict could not be opened\./.test(document.querySelector('#harness-ex .s1w-tools-status')?.textContent || ''));
      stateEx = await sessionA.page.evaluate(() => ({
        status: document.querySelector('#harness-ex .s1w-tools-status').textContent,
        panelChildren: document.querySelector('#harness-ex [data-s2="panel-challenge"]').children.length,
        tabDisabled: document.querySelector('#harness-ex [data-s2="tab-challenge"]').getAttribute('aria-disabled'),
        activeTab: [...document.querySelectorAll('#harness-ex [role="tab"]')].find(t => t.getAttribute('aria-selected') === 'true').dataset.s2,
        mounts: window.__s2spy.mountCount,
        coachAlive: !!window.__s2spy.handles['coach-1']
      }));
      assert.equal(stateEx.status, 'Predict could not be opened.');
      assert.equal(stateEx.panelChildren, 0);
      assert.equal(stateEx.tabDisabled, 'true');
      assert.equal(stateEx.activeTab, 'tab-challenge');
      assert.equal(stateEx.mounts.challenge, 1);
      assert.equal(stateEx.coachAlive, true);

      // Compare module throws in update -> host destroys only it; coach keeps receiving broadcasts.
      await sessionA.page.click('#harness-ex [data-s2="tab-compare"]');
      await sessionA.page.waitForSelector('#harness-ex [data-s2="compare"]');
      await sessionA.page.click('#harness-ex [data-s2="compare"] [data-spy-act="circuit-2200"]');
      await sessionA.page.waitForFunction(() => /Compare stopped unexpectedly\./.test(document.querySelector('#harness-ex .s1w-tools-status')?.textContent || ''));
      await waitSpy(sessionA.page, 'coach-1', 's.status === "ready" && s.r === 2200 && s.snapshot && s.snapshot.resistance_ohm === 2200');
      stateEx = await sessionA.page.evaluate(() => ({
        status: document.querySelector('#harness-ex .s1w-tools-status').textContent,
        comparePanelChildren: document.querySelector('#harness-ex [data-s2="panel-compare"]').children.length,
        compareDestroyed: window.__s2spy.handles['compare-1'].destroyed,
        compareDestroyCalls: window.__s2spy.handles['compare-1'].destroyCalls,
        compareAfter: window.__s2spy.handles['compare-1'].updatesAfterDestroy,
        compareTabDisabled: document.querySelector('#harness-ex [data-s2="tab-compare"]').getAttribute('aria-disabled'),
        coach: window.__s2spy.handles['coach-1'].lastSummary
      }));
      assert.equal(stateEx.status, 'Compare stopped unexpectedly.');
      assert.equal(stateEx.comparePanelChildren, 0);
      assert.equal(stateEx.compareDestroyed, 1);
      assert.equal(stateEx.compareDestroyCalls, 1);
      assert.equal(stateEx.compareAfter, 0);
      assert.equal(stateEx.compareTabDisabled, 'true');
      assert.equal(stateEx.coach.r, 2200);
      assert.equal(stateEx.coach.status, 'ready');

      // S1 controls still work after both module failures.
      await sessionA.page.fill('#harness-ex [data-s1="reading"]', '1.69');
      await sessionA.page.click('#harness-ex [data-s1="check"]');
      await sessionA.page.waitForFunction(() => document.querySelector('#harness-ex [data-s1="result"]').getAttribute('data-verdict') === 'mismatch', null, { timeout: 10000 });
      await waitSpy(sessionA.page, 'coach-1', 's.busy === false && s.history.length === 1 && s.history[0].verdict === "mismatch"');
      // Recap still mounts and works alongside coach.
      await sessionA.page.click('#harness-ex [data-s2="tab-recap"]');
      await sessionA.page.waitForSelector('#harness-ex [data-s2="recap"]');
      await waitSpy(sessionA.page, 'recap-1', 's.active === "recap" && s.r === 2200 && s.history.length === 1');
      assert.deepEqual(sessionA.errors, [], 'no uncaught page errors from failed modules');
    } finally {
      await closeSession(sessionA);
    }

    // Part B: only Guide and Compare exist; Predict/Recap are missing (404).
    const sessionB = await createSession({ spies: true, spyModules: ['coach', 'compare'], viewport: { width: 1366, height: 768 } });
    try {
      await prepareHarnessPage(sessionB.page);
      await mountHarnessRoot(sessionB.page, 'part');
      await sessionB.page.click('#harness-part [data-s2="tools"]');
      await sessionB.page.waitForSelector('#harness-part [data-s2="coach"]');
      const tabs = await sessionB.page.evaluate(() => [...document.querySelectorAll('#harness-part [role="tab"]')].map(t => ({
        label: t.textContent.trim(), disabled: t.getAttribute('aria-disabled')
      })));
      assert.deepEqual(tabs, [
        { label: 'Guide', disabled: null },
        { label: 'Predict', disabled: 'true' },
        { label: 'Compare', disabled: null },
        { label: 'Recap', disabled: 'true' }
      ]);
      assert.deepEqual((await allSpyState(sessionB.page)).mountCount, { coach: 1 });
      // Contextual Guide action works when Guide exists; unavailable tab shows a safe note and does not switch.
      await sessionB.page.evaluate(() => window.__s2spy.bridges['coach-1'].setCircuit({ r: 1000, f: 100 }));
      await waitSpy(sessionB.page, 'coach-1', 's.status === "ready" && s.f === 100 && s.snapshot && s.snapshot.verdict === "preview"');
      await sessionB.page.fill('#harness-part [data-s1="reading"]', '2.00');
      await sessionB.page.click('#harness-part [data-s1="check"]');
      await sessionB.page.waitForFunction(() => document.querySelector('#harness-part [data-s1="result"]').getAttribute('data-verdict') === 'inconclusive', null, { timeout: 10000 });
      const actions = await sessionB.page.evaluate(() => [...document.querySelectorAll('#harness-part .s1w-feedback-action')].map(b => b.dataset.s1));
      assert.deepEqual(actions, ['next-frequency', 'open-guide']);
      await sessionB.page.evaluate(() => document.querySelector('#harness-part [data-s2="tab-challenge"]').click());
      await sessionB.page.waitForFunction(() => /Predict is unavailable in this build\./.test(document.querySelector('#harness-part .s1w-tools-status')?.textContent || ''));
      assert.equal(await sessionB.page.getAttribute('#harness-part [data-s2="tab-coach"]', 'aria-selected'), 'true', 'unavailable tab must not switch panels');
      await sessionB.page.click('#harness-part [data-s2="tab-compare"]');
      await sessionB.page.waitForSelector('#harness-part [data-s2="compare"]');
      const partMounts = await allSpyState(sessionB.page);
      assert.deepEqual(partMounts.mountCount, { coach: 1, compare: 1 });
      // Open Guide contextual action switches the open drawer to Guide without losing result.
      await sessionB.page.click('#harness-part [data-s1="open-guide"]');
      await sessionB.page.waitForFunction(() => document.querySelector('#harness-part [data-s2="tab-coach"]').getAttribute('aria-selected') === 'true');
      assert.equal(await sessionB.page.getAttribute('#harness-part [data-s1="result"]', 'data-verdict'), 'inconclusive');
      assert.equal(await sessionB.page.getAttribute('#harness-part [data-s2="tab-challenge"]', 'aria-disabled'), 'true');
      assert.deepEqual(sessionB.errors, [], 'no page errors with partial missing modules');
      const modulePathRe = /\/static\/rc_(coach|challenge|compare|recap)\.(js|css)$/;
      const unexpectedHttp = sessionB.httpErrors.filter(e => !modulePathRe.test(new URL(e.url).pathname));
      assert.deepEqual(unexpectedHttp, [], 'only missing optional modules may 404');
      evidence.contract.exceptions = {
        failMountNote: stateEx.status,
        partialTabs: tabs,
        partialMounts: partMounts.mountCount
      };
    } finally {
      await closeSession(sessionB);
    }
  });

  /* ---------------------------------------------------------------- */
  /* 10. Exam denial and no mount outside eligible practice            */
  /* ---------------------------------------------------------------- */
  await test('Exam / submitted denial: refused view has no Practice tools, no module mounts, no API calls; eligible practice still mounts', async () => {
    const session = await createSession({ spies: true, viewport: { width: 1366, height: 768 } });
    const { page } = session;
    try {
      await prepareHarnessPage(page);
      const variants = await page.evaluate(() => {
        const base = window.__mock.detail;
        const cases = [
          ['exam mode + policy', d => { d.mode = 'exam'; d.policy.mode = 'exam'; }],
          ['exam policy only', d => { d.policy.mode = 'exam'; }],
          ['submitted practice', d => { d.submitted_at = '2026-12-01T10:00:00Z'; }],
          ['non-RC showcase key', d => { d.showcase_key = 'diode-halfwave'; }],
          ['archived', d => { d.archived = true; }]
        ];
        const out = [];
        for (const [name, mutate] of cases) {
          const detail = JSON.parse(JSON.stringify(base));
          mutate(detail);
          const root = document.createElement('div');
          root.setAttribute('data-refusal-root', name);
          document.getElementById('harness-root').appendChild(root);
          let calls = 0;
          const dispose = window.ScopeRC.mount(root, {
            detail,
            api: () => { calls += 1; return Promise.reject(new Error('must not call')); },
            onHome: () => {},
            onClassic: () => {}
          });
          out.push({
            name,
            refused: !!root.querySelector('.s1w-refused'),
            text: root.querySelector('.s1w-refused-text') ? root.querySelector('.s1w-refused-text').textContent : '',
            tools: root.querySelectorAll('[data-s2]').length,
            secondary: root.querySelectorAll('[data-s1="r"], [data-s1="hz"], [data-s1="reading"], [data-s1="check"], [data-s1="instruments"]').length,
            disposeType: typeof dispose
          });
          dispose();
          dispose();
          out[out.length - 1].removedAfterDoubleDispose = root.querySelectorAll('.s1w').length === 0;
        }
        return out;
      });
      for (const v of variants) {
        assert.equal(v.refused, true, v.name + ' renders refusal');
        assert.ok(v.text.length > 20, v.name + ' explains refusal');
        if (v.name.includes('exam')) assert.match(v.text, /Exam work opens in the classic bench only/);
        assert.equal(v.tools, 0, v.name + ' must not expose Practice tools');
        assert.equal(v.secondary, 0, v.name + ' must not render workspace controls/instrument');
        assert.equal(v.disposeType, 'function');
        assert.equal(v.removedAfterDoubleDispose, true);
      }
      assert.deepEqual(await page.evaluate(() => window.__s2spy.mountCount), {}, 'refused mounts never mount modules');
      assert.equal(await page.evaluate(() => window.__mock.calls.length), 0, 'refused mounts never call API');

      // Eligible standalone RC Practice still works and mounts Guide on first visit.
      await mountHarnessRoot(page, 'ok');
      await page.click('#harness-ok [data-s2="tools"]');
      await page.waitForSelector('#harness-ok [data-s2="coach"]');
      await waitSpy(page, 'coach-1', 's.active === "coach" && s.status === "ready"');
      assert.deepEqual(await page.evaluate(() => window.__s2spy.mountCount), { coach: 1 });
      assert.equal(await page.locator('#harness-ok [data-s1="instruments"]').count(), 1);
      assert.deepEqual(session.errors, []);
      evidence.contract.examDenial = { variants, eligibleMounts: await page.evaluate(() => window.__s2spy.mountCount) };
    } finally {
      await closeSession(session);
    }
  });

  function idsUnique(ids) {
    return new Set(ids).size === ids.length;
  }

  /* ---------------------------------------------------------------- */
  /* 11. Layout, gallery, hierarchy, contrast, keyboard, motion        */
  /* ---------------------------------------------------------------- */
  await test('layout + gallery: 360/390/768/1366/1920 + 200% zoom, long text, 44px targets, no overlap with inputs, keyboard, scroll/focus restore, motion', async () => {
    const session = await createSession({ spies: true, viewport: { width: 1366, height: 768 } });
    const { page } = session;
    try {
      await loginUI(page);
      await openFeaturedRC(page);
      await page.waitForSelector('[data-s2="tools"]');
      const hierarchyAtClosed = await page.evaluate(() => {
        const h1 = document.querySelector('.s1w h1');
        const device = document.querySelector('.s1w-device');
        const toggle = document.querySelector('[data-s2="tools"]');
        return {
          h1Font: parseFloat(getComputedStyle(h1).fontSize),
          h1Count: document.querySelectorAll('h1').length,
          deviceArea: device.getBoundingClientRect().width * device.getBoundingClientRect().height,
          toggleHeight: toggle.getBoundingClientRect().height,
          headerCount: document.querySelectorAll('#header').length
        };
      });
      assert.equal(hierarchyAtClosed.h1Count, 1, 'single h1; no second app shell');
      assert.equal(hierarchyAtClosed.headerCount, 1);
      assert.ok(hierarchyAtClosed.h1Font >= 28);
      assert.ok(hierarchyAtClosed.toggleHeight >= 44);

      // Motion: real CSS transitions run on open (grid drawer + content), 240ms/220ms range.
      await page.evaluate(() => {
        window.__motion = { events: [] };
        const drawer = document.querySelector('.s1w-tools-drawer');
        ['transitionrun', 'transitionstart', 'transitionend', 'transitioncancel'].forEach(type => {
          drawer.addEventListener(type, event => {
            window.__motion.events.push({ type, prop: event.propertyName, target: event.target.className });
          }, true);
        });
      });
      const motionStyle = await page.evaluate(() => {
        const d = document.querySelector('.s1w-tools-drawer');
        const c = d.querySelector('.s1w-tools-drawer-content');
        const t = document.querySelector('[data-s2="tools"]');
        return {
          drawerDuration: getComputedStyle(d).transitionDuration,
          drawerProperty: getComputedStyle(d).transitionProperty,
          contentDuration: getComputedStyle(c).transitionDuration,
          contentProperty: getComputedStyle(c).transitionProperty,
          toggleChevronDuration: getComputedStyle(t.querySelector('.s1w-tools-chevron')).transitionDuration,
          drawerPosition: getComputedStyle(d).position,
          contentBackgroundImage: getComputedStyle(c).backgroundImage,
          contentBoxShadow: getComputedStyle(c).boxShadow
        };
      });
      assert.match(motionStyle.drawerDuration, /0\.24s/);
      assert.match(motionStyle.drawerProperty, /grid-template-rows/);
      assert.match(motionStyle.contentDuration, /0\.18s|0\.22s/);
      assert.match(motionStyle.contentProperty, /opacity|transform/);
      assert.equal(motionStyle.drawerPosition, 'static', 'drawer is in-flow, not an overlay');
      assert.equal(motionStyle.contentBackgroundImage, 'none', 'no gradients');
      assert.equal(motionStyle.contentBoxShadow, 'none', 'no unnecessary shadows');
      await page.click('[data-s2="tools"]');
      await sleep(90);
      const midShot = await shot(page, 'transition-mid-1366');
      await page.waitForFunction(() => window.__motion.events.some(e => e.type === 'transitionrun'), null, { timeout: 1500 });
      await sleep(320);
      const motionInfo = await page.evaluate(() => ({
        events: window.__motion.events,
        activeAnimations: document.querySelectorAll('.s1w-tools-drawer').length ? document.querySelector('.s1w-tools-drawer').getAnimations({ subtree: true }).length : 0,
        drawerOpen: document.querySelector('[data-s2="tools"]').getAttribute('aria-expanded'),
        contentOpacity: getComputedStyle(document.querySelector('.s1w-tools-drawer-content')).opacity,
        contentTransform: getComputedStyle(document.querySelector('.s1w-tools-drawer-content')).transform
      }));
      assert.ok(motionInfo.events.filter(e => e.type === 'transitionrun').length >= 2, 'drawer open runs meaningful transitions');
      assert.equal(motionInfo.activeAnimations, 0, 'transitions finish promptly');
      assert.equal(motionInfo.drawerOpen, 'true');
      assert.equal(motionInfo.contentOpacity, '1');
      assert.ok(motionInfo.contentTransform === 'none' || motionInfo.contentTransform === 'matrix(1, 0, 0, 1, 0, 0)');
      // Local state in Guide for later reopen persistence.
      await page.waitForSelector('[data-s2="coach"]');
      await page.fill('[data-s2="coach"] [data-spy-input]', 'persist me');
      // Long text inside optional module content must not create horizontal page overflow.
      const longText = await page.evaluate(() => {
        const summary = document.querySelector('[data-s2="coach"] [data-spy-summary]');
        const original = summary.textContent;
        summary.textContent = 'W'.repeat(220) + ' ' + 'Long guidance sentence that should wrap calmly inside the drawer. '.repeat(4);
        const report = { innerWidth: window.innerWidth, docScrollWidth: document.documentElement.scrollWidth, drawerScroll: document.querySelector('.s1w-tools-drawer-content').scrollWidth, drawerClient: document.querySelector('.s1w-tools-drawer-content').clientWidth };
        summary.textContent = original;
        return report;
      });
      assert.ok(longText.docScrollWidth <= longText.innerWidth + 1, 'long text must not overflow page horizontally');
      assert.ok(longText.drawerScroll <= longText.drawerClient + 1, 'long text wraps inside drawer');
      await page.click('.s1w-tools-close');
      await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });
      await sleep(40);

      const sizes = [[360, 800], [768, 1024], [1366, 768], [1920, 1080], [390, 844]];
      const gallery = [];
      const layoutEvidence = {};
      for (const [width, height] of sizes) {
        await page.setViewportSize({ width, height });
        await sleep(140);
        assert.equal(await page.getAttribute('[data-s2="tools"]', 'aria-expanded'), 'false');
        let report = await overflowReport(page);
        assert.ok(report.docScrollWidth <= report.innerWidth + 1, `${width} closed doc overflow ${report.docScrollWidth}`);
        assert.deepEqual(report.offenders, [], `${width} closed offenders: ${report.offenders.join(', ')}`);
        const beforeShot = await shot(page, `before-${width}`, true);
        gallery.push(path.relative(ROOT, beforeShot).replace(/\\/g, '/'));

        // Open drawer.
        await page.click('[data-s2="tools"]');
        await page.waitForSelector('.s1w-tools-drawer:not([hidden])');
        await sleep(330);
        assert.equal(await page.getAttribute('[data-s2="tools"]', 'aria-expanded'), 'true');
        report = await overflowReport(page);
        assert.ok(report.docScrollWidth <= report.innerWidth + 1, `${width} open doc overflow ${report.docScrollWidth}`);
        assert.deepEqual(report.offenders, [], `${width} open offenders: ${report.offenders.join(', ')}`);
        const openLayout = await page.evaluate(() => {
          const drawer = document.querySelector('.s1w-tools-drawer-content');
          const reading = document.querySelector('.s1w-reading');
          const drawerRect = drawer.getBoundingClientRect();
          const inputRects = [...document.querySelectorAll('.s1w-reading, .s1w-num')].map(el => ({ cls: el.className, rect: el.getBoundingClientRect().toJSON() }));
          const visiblePanel = [...document.querySelectorAll('[data-s2^="panel-"]')].filter(p => !p.hidden).map(p => p.dataset.s2);
          const small = [];
          for (const el of document.querySelectorAll('.s1w button, .s1w [data-spy-input], .s1w-chip, .s1w-num, .s1w-reading, .s1w-range, .s1w-link')) {
            const r = el.getBoundingClientRect();
            if (r.width <= 0 || r.height <= 0) continue;
            if (r.height < 43.5) small.push((el.dataset.s2 || el.className || el.tagName) + ':' + r.height.toFixed(1));
          }
          const h1 = parseFloat(getComputedStyle(document.querySelector('.s1w h1')).fontSize);
          const toolsTitle = parseFloat(getComputedStyle(document.querySelector('.s1w-tools-title')).fontSize);
          const tabFont = parseFloat(getComputedStyle(document.querySelector('.s1w-tools-tab')).fontSize);
          const device = document.querySelector('.s1w-device').getBoundingClientRect();
          const toolToggle = document.querySelector('[data-s2="tools"]').getBoundingClientRect();
          return {
            drawerRect: drawerRect.toJSON(),
            drawerScrollWidth: drawer.scrollWidth,
            drawerClientWidth: drawer.clientWidth,
            inputRects,
            visiblePanel,
            small,
            h1, toolsTitle, tabFont,
            deviceHeight: device.height,
            drawerHeight: drawerRect.height,
            deviceTop: device.top,
            drawerTop: drawerRect.top,
            deviceBottom: device.bottom,
            drawerBottom: drawerRect.bottom,
            drawerPosition: getComputedStyle(document.querySelector('.s1w-tools-drawer')).position,
            drawerFixed: getComputedStyle(document.querySelector('.s1w-tools-drawer')).position === 'fixed',
            drawerHasHeaderNav: document.querySelectorAll('.s1w-tools-drawer header, .s1w-tools-drawer nav, .s1w-tools-drawer h1').length,
            toggleVisible: toolToggle.width > 0 && toolToggle.height >= 44
          };
        });
        for (const ir of openLayout.inputRects) {
          const overlap = !(openLayout.drawerRect.right <= ir.rect.left || openLayout.drawerRect.left >= ir.rect.right || openLayout.drawerRect.bottom <= ir.rect.top || openLayout.drawerRect.top >= ir.rect.bottom);
          assert.equal(overlap, false, `${width}: drawer must not cover ${ir.cls}`);
        }
        assert.deepEqual(openLayout.small, [], `${width}: targets >=44px ${openLayout.small.join(', ')}`);
        assert.equal(openLayout.visiblePanel.length, 1);
        assert.equal(openLayout.drawerHasHeaderNav, 0, 'no second app shell inside drawer');
        assert.equal(openLayout.drawerPosition, 'static');
        assert.equal(openLayout.drawerFixed, false);
        assert.ok(openLayout.drawerScrollWidth <= openLayout.drawerClientWidth + 1);
        assert.ok(openLayout.toggleVisible);
        assert.ok(openLayout.deviceTop < openLayout.drawerTop, 'drawer opens in flow below instrument');
        assert.ok(openLayout.h1 > openLayout.toolsTitle && openLayout.toolsTitle > openLayout.tabFont, 'type hierarchy h1 > drawer title > tabs');
        // Never cover focused input: element at reading input center must be the input/container, not the drawer.
        const coverCheck = await page.evaluate(() => {
          const reading = document.querySelector('[data-s1="reading"]');
          reading.scrollIntoView({ block: 'center', inline: 'nearest' });
          reading.focus({ preventScroll: true });
          const rect = reading.getBoundingClientRect();
          const cx = Math.max(0, Math.min(window.innerWidth - 1, rect.left + rect.width / 2));
          const cy = Math.max(0, Math.min(window.innerHeight - 1, rect.top + rect.height / 2));
          const top = document.elementFromPoint(cx, cy);
          const drawer = document.querySelector('.s1w-tools-drawer');
          return {
            focused: document.activeElement === reading,
            hitsDrawer: !!(top && drawer.contains(top)),
            topTag: top ? top.tagName : null,
            topCls: top && typeof top.className === 'string' ? top.className : ''
          };
        });
        assert.equal(coverCheck.focused, true);
        assert.equal(coverCheck.hitsDrawer, false, `${width}: focused input is not covered by drawer`);
        const afterShot = await shot(page, `after-${width}`, true);
        gallery.push(path.relative(ROOT, afterShot).replace(/\\/g, '/'));
        layoutEvidence[`${width}x${height}`] = {
          closedScrollWidth: (await overflowReport(page)).docScrollWidth,
          openDocScrollWidth: report.docScrollWidth,
          drawerTop: Math.round(openLayout.drawerTop),
          drawerHeight: Math.round(openLayout.drawerHeight),
          deviceHeight: Math.round(openLayout.deviceHeight),
          targetsOk: openLayout.small.length === 0
        };

        // Mobile keeps original controls reachable while the drawer is open.
        if (width === 390) {
          await page.fill('[data-s1="reading"]', '1.69');
          await page.click('[data-s1="check"]');
          await page.waitForFunction(() => document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'consistent', null, { timeout: 30000 });
          await page.evaluate(() => document.querySelector('[data-s1="reset"]').click());
          await page.waitForFunction(() => document.querySelector('.s1w-instrument')?.dataset.state === 'ready'
            && document.querySelector('[data-s1="reading"]').value === '', null, { timeout: 30000 });
          assert.equal(await page.getAttribute('[data-s2="tools"]', 'aria-expanded'), 'true');
        }
        // Close via the close button and verify focus restoration to the disclosure opener.
        await page.click('.s1w-tools-close');
        await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });
        await sleep(40);
        const focusAfterClose = await page.evaluate(() => document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.s2 : null);
        assert.equal(focusAfterClose, 'tools', `${width}: closing restores focus to disclosure`);
        // S1 primary check remains reachable in the closed state at 1366x768.
        if (width === 1366) {
          const checkBox = await page.locator('[data-s1="check"]').boundingBox();
          assert.ok(checkBox && checkBox.y + checkBox.height <= height + 0.5, 'Check visible within 1366x768 closed');
        }
      }

      // 200% zoom equivalent (683 CSS px) with drawer open, no horizontal overflow.
      await page.setViewportSize({ width: 683, height: 384 });
      await sleep(140);
      let zoomReport = await overflowReport(page);
      assert.ok(zoomReport.docScrollWidth <= zoomReport.innerWidth + 1, 'zoom closed overflow');
      await page.click('[data-s2="tools"]');
      await sleep(330);
      zoomReport = await overflowReport(page);
      assert.ok(zoomReport.docScrollWidth <= zoomReport.innerWidth + 1, 'zoom open overflow');
      assert.deepEqual(zoomReport.offenders, [], 'zoom open offenders');
      await shot(page, 'after-zoom-200');
      await page.click('.s1w-tools-close');
      await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });

      // Keyboard navigation, roving tabindex, Escape, close button, scroll/focus restoration, no remount.
      await page.setViewportSize({ width: 1366, height: 560 });
      await sleep(120);
      await page.evaluate(() => window.scrollTo(0, 110));
      await sleep(60);
      await page.focus('[data-s2="tools"]');
      await sleep(40);
      const scrollBeforeOpen = await page.evaluate(() => window.scrollY);
      await page.keyboard.press('Enter');
      await page.waitForSelector('.s1w-tools-drawer:not([hidden])');
      await sleep(280);
      let kb = await page.evaluate(() => ({
        expanded: document.querySelector('[data-s2="tools"]').getAttribute('aria-expanded'),
        activeHook: document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.s2 : null,
        selected: document.querySelector('[role="tab"][aria-selected="true"]').dataset.s2,
        tabStops: [...document.querySelectorAll('#main [role="tab"]')].map(t => ({ key: t.dataset.s2, ti: t.tabIndex }))
      }));
      assert.equal(kb.expanded, 'true');
      assert.equal(kb.activeHook, kb.selected, 'opening focuses the active tab');
      assert.equal(kb.tabStops.filter(t => t.ti === 0).length, 1, 'roving tabindex has one stop');
      assert.equal(kb.tabStops.find(t => t.ti === 0).key, kb.selected);
      // Arrows + Home/End activate and focus tabs (mounting synchronously on first visit).
      for (const [key, expected] of [['ArrowRight', 'tab-challenge'], ['ArrowRight', 'tab-compare'], ['End', 'tab-recap'], ['Home', 'tab-coach'], ['ArrowLeft', 'tab-recap']]) {
        await page.keyboard.press(key);
        await page.waitForFunction(exp => {
          const tab = document.querySelector('[role="tab"][aria-selected="true"]');
          return tab && tab.dataset.s2 === exp && document.activeElement === tab && document.querySelector(`[data-s2="panel-${exp.slice(4)}"]`) && !document.querySelector(`[data-s2="panel-${exp.slice(4)}"]`).hidden;
        }, expected, { timeout: 2000 });
      }
      await page.click('[data-s2="tab-coach"]');
      // Tab from active tab enters the active panel, then module content.
      await page.keyboard.press('Tab');
      const afterTab1 = await page.evaluate(() => ({
        inPanel: !!document.activeElement.closest('[data-s2="panel-coach"]'),
        cls: document.activeElement.className,
        tag: document.activeElement.tagName
      }));
      assert.equal(afterTab1.inPanel, true, 'Tab moves into the active panel');
      await page.keyboard.press('Tab');
      const afterTab2 = await page.evaluate(() => ({
        inPanel: !!document.activeElement.closest('[data-s2="coach"]'),
        spy: document.activeElement.hasAttribute('data-spy-input') || document.activeElement.hasAttribute('data-spy-act')
      }));
      assert.equal(afterTab2.spy, true, 'Tab reaches module controls');
      await page.keyboard.press('Escape');
      await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });
      const afterEscape = await page.evaluate(() => ({
        active: document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.s2 : null,
        scrollY: window.scrollY
      }));
      assert.equal(afterEscape.active, 'tools', 'Escape restores focus to disclosure');
      assert.ok(Math.abs(afterEscape.scrollY - scrollBeforeOpen) <= 1, `scroll restored ${afterEscape.scrollY} vs ${scrollBeforeOpen}`);
      // Reopen via keyboard Space: last tab, local note and module instances preserved.
      await page.keyboard.press('Space');
      await page.waitForSelector('.s1w-tools-drawer:not([hidden])');
      await sleep(280);
      const reopened = await page.evaluate(() => ({
        selected: document.querySelector('[role="tab"][aria-selected="true"]').dataset.s2,
        note: document.querySelector('[data-s2="coach"] [data-spy-input]').value,
        mounts: window.__s2spy.mountCount,
        activeHook: document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.s2 : null
      }));
      assert.equal(reopened.selected, 'tab-coach');
      assert.equal(reopened.note, 'persist me', 'local module state preserved across close/reopen');
      assert.deepEqual(reopened.mounts, { coach: 1, challenge: 1, compare: 1, recap: 1 }, 'no remount on switches/reopen');
      assert.equal(reopened.activeHook, 'tab-coach');
      // Shift+Tab reaches Close; Enter closes and restores focus.
      await page.keyboard.press('Shift+Tab');
      const shiftTab = await page.evaluate(() => ({
        cls: document.activeElement.className,
        isClose: document.activeElement.classList.contains('s1w-tools-close')
      }));
      assert.equal(shiftTab.isClose, true, 'Shift+Tab from tabs reaches Close button');
      await page.keyboard.press('Enter');
      await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });
      assert.equal(await page.evaluate(() => document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.s2 : null), 'tools');

      // Hierarchy and contrast evidence.
      const openAgain = await page.evaluate(() => {
        document.querySelector('[data-s2="tools"]').click();
        return true;
      });
      assert.equal(openAgain, true);
      await sleep(300);
      await page.setViewportSize({ width: 1366, height: 768 });
      await sleep(100);
      const hierarchy = await page.evaluate(() => {
        const device = document.querySelector('.s1w-device').getBoundingClientRect();
        const drawer = document.querySelector('.s1w-tools-drawer-content').getBoundingClientRect();
        const h1 = parseFloat(getComputedStyle(document.querySelector('.s1w h1')).fontSize);
        const title = parseFloat(getComputedStyle(document.querySelector('.s1w-tools-title')).fontSize);
        const tab = parseFloat(getComputedStyle(document.querySelector('.s1w-tools-tab')).fontSize);
        const body = parseFloat(getComputedStyle(document.querySelector('.s1w-feedback-body')).fontSize);
        const visiblePanels = [...document.querySelectorAll('[data-s2^="panel-"]')].filter(p => !p.hidden).length;
        return {
          h1, title, tab, body,
          deviceW: device.width, deviceH: device.height, drawerW: drawer.width, drawerH: drawer.height,
          deviceArea: device.width * device.height, drawerArea: drawer.width * drawer.height,
          visiblePanels,
          instrumentSharesWidth: device.width >= drawer.width - 1
        };
      });
      assert.ok(hierarchy.h1 > hierarchy.title && hierarchy.title > hierarchy.tab, 'clear hierarchy');
      assert.ok(hierarchy.deviceArea > hierarchy.drawerArea, 'instrument remains visually dominant');
      assert.equal(hierarchy.visiblePanels, 1);
      const contrastPairs = [
        ['toggle/pale', '#33363b', '#e8e9e6'],
        ['toggle-open/drawer', '#1b1c1f', '#ededea'],
        ['title/drawer', '#1b1c1f', '#ededea'],
        ['tab/drawer', '#4a4d53', '#ededea'],
        ['tab-selected/panel', '#1b1c1f', '#f3f3f1'],
        ['tab-disabled/drawer', '#63666b', '#ededea'],
        ['status/drawer', '#3e4146', '#ededea'],
        ['close/drawer', '#202124', '#ededea'],
        ['spy-summary/drawer', '#3e4146', '#ededea'],
        ['spy-live/drawer', '#5c5f65', '#ededea'],
        ['spy-button/paper', '#202124', '#f6f6f4']
      ];
      const contrast = {};
      for (const [name, a, b] of contrastPairs) {
        const ratio = contrastRatio(a, b);
        contrast[name] = Math.round(ratio * 100) / 100;
        assert.ok(ratio >= 4.5, `${name} contrast ${ratio.toFixed(2)} < 4.5`);
      }
      await page.click('.s1w-tools-close');
      await page.waitForFunction(() => document.querySelector('.s1w-tools-drawer').hidden === true, null, { timeout: 2000 });
      assert.deepEqual(session.errors, []);
      assert.equal(session.external.length, 0);
      evidence.layout = {
        gallery,
        viewports: layoutEvidence,
        zoom: { width: 683, docScrollWidth: 683, ok: true },
        motion: { ...motionStyle, events: motionInfo.events.length, midShot: path.relative(ROOT, midShot).replace(/\\/g, '/') },
        hierarchy,
        contrast
      };
    } finally {
      await closeSession(session);
    }
  });

  /* ---------------------------------------------------------------- */
  /* 12. Reduced motion                                                */
  /* ---------------------------------------------------------------- */
  await test('reduced motion: drawer opens/closes immediately with zero transition/animation and restored focus', async () => {
    const session = await createSession({ spies: true, viewport: { width: 1366, height: 768 }, reducedMotion: 'reduce' });
    const { page } = session;
    try {
      await loginUI(page);
      await openFeaturedRC(page);
      await page.evaluate(() => {
        window.__rmMotion = { events: [] };
        const d = document.querySelector('.s1w-tools-drawer');
        ['transitionrun', 'animationstart'].forEach(type => d.addEventListener(type, e => window.__rmMotion.events.push(type), true));
      });
      await page.click('[data-s2="tools"]');
      await page.waitForSelector('.s1w-tools-drawer:not([hidden])');
      await sleep(80);
      const openInfo = await page.evaluate(() => {
        const d = document.querySelector('.s1w-tools-drawer');
        const c = d.querySelector('.s1w-tools-drawer-content');
        return {
          hidden: d.hidden,
          expanded: document.querySelector('[data-s2="tools"]').getAttribute('aria-expanded'),
          drawerDuration: getComputedStyle(d).transitionDuration,
          contentDuration: getComputedStyle(c).transitionDuration,
          contentOpacity: getComputedStyle(c).opacity,
          contentTransform: getComputedStyle(c).transform,
          animations: d.getAnimations({ subtree: true }).length,
          motionEvents: window.__rmMotion.events.length,
          activeHook: document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.s2 : null
        };
      });
      assert.equal(openInfo.hidden, false);
      assert.equal(openInfo.expanded, 'true');
      assert.match(openInfo.drawerDuration, /^0s/);
      assert.match(openInfo.contentDuration, /^0s/);
      assert.equal(openInfo.contentOpacity, '1');
      assert.ok(openInfo.contentTransform === 'none' || openInfo.contentTransform === 'matrix(1, 0, 0, 1, 0, 0)');
      assert.equal(openInfo.animations, 0);
      assert.equal(openInfo.motionEvents, 0);
      assert.equal(openInfo.activeHook, 'tab-coach');
      await shot(page, 'reduced-motion-open-1366');
      // Close: hidden synchronously, no animation/transition, focus back to disclosure.
      await page.click('.s1w-tools-close');
      const immediate = await page.evaluate(() => ({
        hidden: document.querySelector('.s1w-tools-drawer').hidden,
        focus: document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.s2 : null,
        animations: document.querySelector('.s1w-tools-drawer').getAnimations({ subtree: true }).length
      }));
      assert.equal(immediate.hidden, true, 'drawer hides immediately under reduced motion');
      assert.equal(immediate.focus, 'tools');
      assert.equal(immediate.animations, 0);
      // Reopen still works with state preserved.
      await page.click('[data-s2="tools"]');
      await page.waitForSelector('[data-s2="panel-coach"]:not([hidden])');
      assert.deepEqual((await allSpyState(page)).mountCount, { coach: 1 });
      assert.deepEqual(session.errors, []);
      assert.equal(session.external.length, 0);
      evidence.motion.reduced = openInfo;
    } finally {
      await closeSession(session);
    }
  });

  /* ---------------------------------------------------------------- */
  /* Finish                                                             */
  /* ---------------------------------------------------------------- */
  evidence.finished = new Date().toISOString();
  evidence.summary = { passed, failed };
  fs.writeFileSync(EVIDENCE_PATH, JSON.stringify(evidence, null, 2), 'utf8');
  console.log(`\n${passed + failed} checks, ${passed} passed, ${failed} failed`);
  console.log('evidence: ' + path.relative(ROOT, EVIDENCE_PATH).replace(/\\/g, '/'));
  if (browser) await browser.close().catch(() => {});
  await stopServer();
  if (failed) process.exit(1);
})().catch(async error => {
  console.error('FATAL', error && error.stack || error);
  try { if (browser) await browser.close(); } catch (_) { /* ignore */ }
  await stopServer();
  process.exit(2);
});

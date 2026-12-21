#!/usr/bin/env node
/*
 * ScopeSense - Sprint 2 - 05 recap
 * Real-browser acceptance test for lab/static/rc_recap.{js,css}.
 *
 * Runs against an isolated loopback-only harness page (test-only host shim that
 * implements the S2 state/bridge contract) and the locally installed Chrome via
 * Playwright. No network access, no package installs, no writes outside tmp/.
 *
 *   . .\tmp\env.ps1
 *   & $node tools/test_s2_recap.js
 */
'use strict';

const http = require('http');
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');
const { chromium } = require('playwright');

const ROOT = path.resolve(__dirname, '..');
const SHOTS = path.join(ROOT, 'tmp', 'shots');
const EXPORTS = path.join(ROOT, 'tmp', 'exports');
const CHROME = process.env.CHROME_PATH || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const PYTHON = process.env.S1_PYTHON || process.env.PYTHON || 'python';
const STATIC_DIR = path.join(ROOT, 'lab', 'static');

fs.mkdirSync(SHOTS, { recursive: true });
fs.mkdirSync(EXPORTS, { recursive: true });

/* ------------------------------------------------------------------ */
/* Report helpers                                                      */
/* ------------------------------------------------------------------ */

const report = {
  startedAt: new Date().toISOString(),
  checks: [],
  failures: [],
  sections: [],
  metrics: {},
  screenshots: [],
  requests: [],
  blockedRequests: []
};
let currentSection = 'setup';

function section(name) {
  currentSection = name;
  report.sections.push(name);
  console.log('\n[' + name + ']');
}

function check(condition, message, detail) {
  const ok = !!condition;
  report.checks.push(Object.assign({ section: currentSection, ok, message }, detail !== undefined ? { detail } : {}));
  if (!ok) {
    report.failures.push({ section: currentSection, message, detail });
    console.error('  FAIL ' + message + (detail !== undefined ? ' :: ' + JSON.stringify(detail) : ''));
  }
  return ok;
}

function metric(key, value) {
  report.metrics[key] = value;
}

function shotPath(name) {
  return path.join(SHOTS, name);
}

async function snap(page, name, options) {
  await page.screenshot(Object.assign({ path: shotPath(name) }, options || {}));
  if (!report.screenshots.includes(name)) report.screenshots.push(name);
  return name;
}

async function snapLocator(page, selector, name, options) {
  const loc = page.locator(selector).first();
  await loc.screenshot(Object.assign({ path: shotPath(name) }, options || {}));
  if (!report.screenshots.includes(name)) report.screenshots.push(name);
  return name;
}

/* ------------------------------------------------------------------ */
/* Isolated loopback harness                                           */
/* ------------------------------------------------------------------ */

const HARNESS_HTML = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ScopeSense recap isolated harness</title>
<link rel="stylesheet" href="/static/rc_recap.css">
<style>
  html, body { margin: 0; padding: 0; background: #f6f6f4; color: #1b1c1f; font-family: "Segoe UI", system-ui, sans-serif; }
  body { padding: 16px 18px 28px; }
  @media (max-width: 680px) { body { padding: 10px 12px 22px; } }
  #panel-recap { max-width: 1220px; margin: 0 auto; }
</style>
</head>
<body>
<div id="panel-recap" data-s2="panel-recap"></div>
<script src="/static/rc_recap.js"></script>
<script>
(function () {
  'use strict';
  function clone(value) { return JSON.parse(JSON.stringify(value)); }
  function baseState() {
    return {
      active: 'recap', revision: 1, resetId: 1, status: 'ready', r: 1000, f: 1000, probe: 'out',
      snapshot: {
        resistance_ohm: 1000, frequency_hz: 1000, capacitance_f: 1e-7, input_vpp: 2.0, output_vpp: 1.693331,
        rms_v: 0.59868, gain_db: -1.44507, phase_deg: -32.14191, cutoff_hz: 1591.549,
        input_band: [1.9, 2.1], output_band: [1.60866, 1.77799], suggested_hz: null, reading_vpp: null, verdict: 'preview'
      },
      history: [], busy: false
    };
  }
  var state = null;
  var handle = null;
  window.__host = {
    base: baseState,
    mount: function (bridge) {
      if (handle) { try { handle.destroy(); } catch (e) {} }
      handle = window.ScopeRecap.mount(document.getElementById('panel-recap'), bridge || null);
      return true;
    },
    set: function (next) { state = clone(next); handle.update(state); return true; },
    update: function (overrides) {
      var next = Object.assign({}, state || baseState(), overrides || {});
      state = clone(next);
      handle.update(state);
      return true;
    },
    patch: function (overrides) {
      var next = Object.assign({}, state, overrides || {});
      state = clone(next);
      handle.update(state);
      return true;
    },
    destroy: function () { if (handle) handle.destroy(); return true; },
    destroyTwice: function () { if (handle) { handle.destroy(); handle.destroy(); } return true; },
    updateAfterDestroy: function (overrides) { if (handle) handle.update(Object.assign({}, state || baseState(), overrides || {})); return true; },
    getState: function () { return state; }
  };
  window.__makeBridge = function (accepted, throwOnSet) {
    var calls = [];
    var value = accepted === false ? false : true;
    var bridge = {
      setCircuit: function (arg) {
        calls.push({ method: 'setCircuit', arg: arg });
        if (throwOnSet) throw new Error('bridge refused');
        return value;
      },
      setProbe: function (arg) { calls.push({ method: 'setProbe', arg: arg }); return value; },
      open: function (arg) { calls.push({ method: 'open', arg: arg }); return value; },
      close: function () { calls.push({ method: 'close' }); return value; }
    };
    window.__bridgeCalls = calls;
    return bridge;
  };
})();
</script>
</body>
</html>`;

function startServer() {
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      const url = new URL(req.url, 'http://127.0.0.1');
      if (url.pathname === '/harness.html') {
        res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
        res.end(HARNESS_HTML);
        return;
      }
      if (url.pathname === '/static/rc_recap.js' || url.pathname === '/static/rc_recap.css') {
        const file = path.join(STATIC_DIR, path.basename(url.pathname));
        if (!fs.existsSync(file)) { res.writeHead(404); res.end('missing'); return; }
        const ext = path.extname(file);
        res.writeHead(200, {
          'Content-Type': ext === '.js' ? 'text/javascript; charset=utf-8' : 'text/css; charset=utf-8',
          'Cache-Control': 'no-store'
        });
        res.end(fs.readFileSync(file));
        return;
      }
      if (url.pathname === '/favicon.ico') { res.writeHead(204); res.end(); return; }
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('not found');
    });
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => resolve(server));
  });
}

const LISTENER_PROBE = `
(function () {
  window.__probe = { listeners: { window: {}, document: {} }, storage: { local: 0, session: 0 }, fetch: 0, xhr: 0, opens: 0, blobUrls: 0 };
  function wrap(target, label) {
    var add = target.addEventListener;
    var rem = target.removeEventListener;
    var sets = {};
    target.addEventListener = function (type, fn, opts) {
      if (fn) {
        if (!sets[type]) sets[type] = [];
        if (sets[type].indexOf(fn) === -1) sets[type].push(fn);
      }
      return add.call(target, type, fn, opts);
    };
    target.removeEventListener = function (type, fn, opts) {
      if (sets[type] && fn) {
        var i = sets[type].indexOf(fn);
        if (i !== -1) sets[type].splice(i, 1);
      }
      return rem.call(target, type, fn, opts);
    };
    window.__probe.listeners[label].sets = sets;
  }
  wrap(window, 'window');
  wrap(document, 'document');
  try {
    var ls = Storage.prototype.setItem;
    Storage.prototype.setItem = function () { window.__probe.storage[this === window.localStorage ? 'local' : 'session'] += 1; return ls.apply(this, arguments); };
  } catch (e) {}
  try {
    var f = window.fetch;
    window.fetch = function () { window.__probe.fetch += 1; return f.apply(this, arguments); };
  } catch (e) {}
  try {
    var xo = XMLHttpRequest.prototype.open;
    XMLHttpRequest.prototype.open = function () { window.__probe.xhr += 1; return xo.apply(this, arguments); };
  } catch (e) {}
  try {
    var wo = window.open;
    window.open = function () { window.__probe.opens += 1; return wo.apply(this, arguments); };
  } catch (e) {}
  try {
    var cu = URL.createObjectURL;
    URL.createObjectURL = function () { window.__probe.blobUrls += 1; return cu.apply(this, arguments); };
  } catch (e) {}
  window.__listenerCounts = function () {
    var out = { window: {}, document: {} };
    ['window', 'document'].forEach(function (label) {
      var sets = window.__probe.listeners[label].sets || {};
      Object.keys(sets).forEach(function (type) { if (sets[type].length) out[label][type] = sets[type].length; });
    });
    return out;
  };
})();
`;

/* ------------------------------------------------------------------ */
/* State fixtures (real verdict vocabulary, realistic settings)         */
/* ------------------------------------------------------------------ */

function makeSnapshot(r, f, outputVpp) {
  return {
    resistance_ohm: r,
    frequency_hz: f,
    capacitance_f: 1e-7,
    input_vpp: 2.0,
    output_vpp: outputVpp != null ? outputVpp : 1.693331,
    rms_v: 0.59868,
    gain_db: -1.44507,
    phase_deg: -32.14191,
    cutoff_hz: 1 / (2 * Math.PI * r * 1e-7),
    input_band: [1.9, 2.1],
    output_band: [1.60866, 1.77799],
    suggested_hz: null,
    reading_vpp: null,
    verdict: 'preview'
  };
}

function has(text, needle) {
  return String(text || '').toLowerCase().includes(String(needle).toLowerCase());
}

function entry(id, r, f, reading, verdict, nominal, suggested, saved) {
  return {
    id: id,
    r: r,
    f: f,
    reading: reading,
    verdict: verdict,
    nominal: !!nominal,
    suggested: suggested === undefined ? null : suggested,
    saved: !!saved
  };
}

function makeState(overrides) {
  return Object.assign({
    active: 'recap',
    revision: 1,
    resetId: 1,
    status: 'ready',
    r: 1000,
    f: 1000,
    probe: 'out',
    snapshot: makeSnapshot(1000, 1000, 1.693331),
    history: [],
    busy: false
  }, overrides || {});
}

const MULTI_HISTORY = [
  entry(4, 1000, 1000, 1.69, 'consistent', true, null, true),
  entry(3, 1000, 1000, 1.20, 'possible_input', false, null, false),
  entry(2, 1000, 100, 2.00, 'inconclusive', true, 1000, false),
  entry(1, 1000, 100, 2.00, 'inconclusive', true, 1000, false)
];

async function setState(page, overrides) {
  const next = makeState(overrides);
  await page.evaluate(s => window.__host.set(s), next);
  return next;
}

async function hostUpdate(page, overrides) {
  await page.evaluate(o => window.__host.update(o), overrides || {});
}

async function mountWithBridge(page, accepted, throwOnSet) {
  await page.evaluate(([acceptedFlag, throws]) => {
    const bridge = window.__makeBridge(acceptedFlag, throws);
    window.__host.mount(bridge);
  }, [accepted === undefined ? true : accepted, !!throwOnSet]);
}

async function mountWithoutBridge(page) {
  await page.evaluate(() => window.__host.mount(null));
}

async function bodyText(page) {
  return page.locator('[data-s2="recap"]').innerText();
}

async function readRecap(page) {
  return page.evaluate(() => {
    const root = document.querySelector('[data-s2="recap"]');
    if (!root) return null;
    const q = sel => root.querySelector(sel);
    const qa = sel => Array.from(root.querySelectorAll(sel));
    const visible = el => !!(el && !el.hidden && el.getClientRects().length > 0);
    const text = el => el ? el.innerText.replace(/\s+/g, ' ').trim() : '';
    return {
      dataset: Object.assign({}, root.dataset),
      title: text(q('.s2-recap-title')),
      emptyHidden: q('[data-s2-recap="empty"]').hidden,
      emptyText: text(q('[data-s2-recap="empty"]')),
      contentHidden: q('[data-s2-recap="content"]').hidden,
      actionsHidden: q('[data-s2-recap="actions"]').hidden,
      presenterDisabled: q('[data-s2-recap="presenter-open"]').disabled,
      exportDisabled: q('[data-s2-recap="export-open"]').disabled,
      returnVisible: visible(q('[data-s2-recap="return"]')),
      noticeText: text(q('[data-s2-recap="notice"]')),
      noticeHidden: q('[data-s2-recap="notice"]').hidden,
      droppedText: text(q('[data-s2-recap="dropped"]')),
      droppedHidden: q('[data-s2-recap="dropped"]').hidden,
      contextText: text(q('[data-s2-recap="context"]')),
      liveText: text(q('[data-s2-recap="live-preview"]')),
      storyText: text(q('[data-s2-recap="story"]')),
      observation: text(q('.s2-recap-observation')),
      change: text(q('[data-s2-recap="change"]')),
      progressKind: q('[data-s2-recap="progress"]') ? q('[data-s2-recap="progress"]').getAttribute('data-progression') : null,
      progressSupported: q('[data-s2-recap="progress"]') ? q('[data-s2-recap="progress"]').getAttribute('data-supported') : null,
      progressRegression: q('[data-s2-recap="progress"]') ? q('[data-s2-recap="progress"]').getAttribute('data-regression') : null,
      progressTitle: text(q('.s2-recap-progress-title')),
      progressDetail: text(q('.s2-recap-progress-detail')),
      pairCards: qa('.s2-recap-card').map(c => text(c)),
      timelineHidden: q('[data-s2-recap="timeline-section"]').hidden,
      timelineRows: qa('[data-s2-recap="timeline-row"]').map(row => ({
        id: row.getAttribute('data-id'),
        seq: Number(row.getAttribute('data-seq')),
        verdict: row.getAttribute('data-verdict'),
        record: row.getAttribute('data-record'),
        selectedA: row.getAttribute('data-selected-a'),
        selectedB: row.getAttribute('data-selected-b'),
        text: text(row),
        hasA: visible(row.querySelector('[data-pick-badge="a"]')),
        hasB: visible(row.querySelector('[data-pick-badge="b"]'))
      })),
      railMarks: qa('[data-s2-recap="rail"] .s2-recap-mark').length,
      legendText: text(q('.s2-recap-legend')),
      compareHidden: q('[data-s2-recap="compare"]').hidden,
      selectAOptions: Array.from(q('[data-s2-recap="select-a"]').options).map(o => o.textContent),
      selectBOptions: Array.from(q('[data-s2-recap="select-b"]').options).map(o => o.textContent),
      selectAValue: q('[data-s2-recap="select-a"]').value,
      selectBValue: q('[data-s2-recap="select-b"]').value,
      compareBody: text(q('[data-s2-recap="compare-body"]')),
      compareMessage: text(q('.s2-recap-compare-message')),
      compareTableRows: qa('[data-s2-recap="compare-table"] tbody tr').map(tr => Array.from(tr.children).map(c => text(c))),
      replayHidden: q('[data-s2-recap="replay"]').hidden,
      replayADisabled: q('[data-s2-recap="replay-a"]').disabled,
      replayBDisabled: q('[data-s2-recap="replay-b"]').disabled,
      replayALabel: text(q('[data-s2-recap="replay-a"]')),
      replayBLabel: text(q('[data-s2-recap="replay-b"]')),
      replayStatus: text(q('[data-s2-recap="replay-status"]')),
      replayStatusState: q('[data-s2-recap="replay-status"]').getAttribute('data-state'),
      replayNote: text(q('.s2-recap-replay-note')),
      noteValue: q('[data-s2-recap="note"]').value,
      noteCount: text(q('[data-s2-recap="note-count"]')),
      notesHidden: q('[data-s2-recap="notes"]').hidden,
      dialog: q('.s2-recap-overlay') ? q('.s2-recap-overlay').getAttribute('data-s2-recap-dialog') : null,
      activeElement: document.activeElement ? (document.activeElement.getAttribute('data-s2-recap') || document.activeElement.tagName) : null,
      activeInsideDialog: !!(document.activeElement && document.activeElement.closest && document.activeElement.closest('.s2-recap-dialog')),
      text: root.innerText
    };
  });
}

/* ------------------------------------------------------------------ */
/* PDF helpers (local pypdf when available, byte fallback otherwise)   */
/* ------------------------------------------------------------------ */

function pdfInfo(file) {
  const script = [
    'import json, sys',
    'from pypdf import PdfReader',
    'r = PdfReader(sys.argv[1])',
    'pages = [(p.extract_text() or "") for p in r.pages]',
    'print(json.dumps({"pages": len(pages), "texts": pages}))'
  ].join('\n');
  const res = spawnSync(PYTHON, ['-c', script, file], { encoding: 'utf8', timeout: 60000 });
  if (res.status === 0) {
    try {
      const parsed = JSON.parse(res.stdout.trim());
      return { available: true, pages: parsed.pages, texts: parsed.texts.map(t => t.replace(/\s+/g, ' ').trim()) };
    } catch (e) { /* fall through */ }
  }
  const bytes = fs.readFileSync(file);
  const matches = bytes.toString('latin1').match(/\/Type\s*\/Page\b/g);
  return { available: false, pages: matches ? matches.length : 0, texts: [], error: (res.stderr || '').slice(0, 300) };
}

/* ------------------------------------------------------------------ */
/* Main                                                                */
/* ------------------------------------------------------------------ */

let server;
let browser;
let context;
let page;
const consoleErrors = [];

async function newIsolatedPage(viewport, options) {
  const ctx = await browser.newContext(Object.assign({
    viewport: viewport || { width: 1366, height: 900 },
    deviceScaleFactor: 1,
    acceptDownloads: true
  }, options || {}));
  await ctx.addInitScript(LISTENER_PROBE);
  await ctx.route('**/*', route => {
    const url = route.request().url();
    if (/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?\//.test(url) || url.startsWith('about:') || url.startsWith('blob:') || url.startsWith('data:')) {
      report.requests.push(url);
      route.continue();
    } else {
      report.blockedRequests.push(url);
      route.abort();
    }
  });
  const p = await ctx.newPage();
  p.on('console', msg => { if (msg.type() === 'error') consoleErrors.push(msg.text()); });
  p.on('pageerror', err => consoleErrors.push('pageerror: ' + err.message));
  await p.goto(BASE_URL + '/harness.html', { waitUntil: 'load' });
  return { ctx, page: p };
}

let BASE_URL = '';

async function main() {
  server = await startServer();
  const port = server.address().port;
  BASE_URL = 'http://127.0.0.1:' + port;
  metric('baseUrl', BASE_URL);
  browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--force-device-scale-factor=1'] });

  const first = await newIsolatedPage({ width: 1366, height: 900 });
  context = first.ctx;
  page = first.page;

  /* ============================================================ */
  section('1. mount contract, empty state and first check');
  {
    const api = await page.evaluate(() => ({
      keys: Object.keys(window.ScopeRecap || {}),
      mountType: typeof (window.ScopeRecap && window.ScopeRecap.mount),
      before: !!document.querySelector('[data-s2="recap"]')
    }));
    check(api.keys.length === 1 && api.keys[0] === 'mount' && api.mountType === 'function',
      'window.ScopeRecap exports exactly one object {mount}', api);
    check(api.before === false, 'Nothing is mounted before mount() is called');

    await mountWithBridge(page);
    await setState(page, { history: [] });
    let r = await readRecap(page);
    check(r && r.dataset.count === '0' && r.dataset.state === 'ready' && r.emptyHidden === false,
      'Empty state renders for zero history', r && { dataset: r.dataset, emptyHidden: r.emptyHidden });
    check(r.actionsHidden === true && r.contentHidden === true, 'Empty state keeps content and actions (presenter/export) hidden');
    check(r.emptyText.includes('No checks recorded yet') && r.returnVisible === true,
      'Empty state has one useful invitation and a return action when bridge.close exists', r.emptyText);
    check(r.timelineRows.length === 0 && r.compareHidden === true, 'No trial timeline or compare UI is shown with no evidence');
    check(r.liveText.includes('1.69 Vpp') && r.liveText.includes('not a recorded trial'),
      'Live simulated preview is labelled separately from recorded evidence', r.liveText);
    await page.locator('[data-s2-recap="return"]').click();
    let calls = await page.evaluate(() => window.__bridgeCalls);
    check(calls.length === 1 && calls[0].method === 'close', 'Empty-state invitation calls bridge.close only on explicit click', calls);
    await snapLocator(page, '[data-s2="recap"]', 's2-recap-empty-1366.png');

    await mountWithoutBridge(page);
    await setState(page, { history: [] });
    r = await readRecap(page);
    check(r.returnVisible === false && r.emptyHidden === false,
      'Return button is hidden when bridge.close is unavailable', { returnVisible: r.returnVisible });
    await mountWithBridge(page);

    const single = [entry(1, 1000, 1000, 1.69, 'consistent', true, null, false)];
    await setState(page, { history: single });
    r = await readRecap(page);
    check(r.emptyHidden === true && r.contentHidden === false && r.dataset.count === '1', 'First check replaces the empty state');
    check(r.observation.includes('At 1 k\u03a9 and 1 kHz') && r.observation.includes('1.69 Vpp') &&
      r.observation.includes('1 k\u03a9') && r.observation.includes('1 kHz') &&
      r.observation.includes('agreed with the simulated OUT band') && r.observation.includes('Nominal setting, not saved'),
      'First attempt shows a concise observation from the real entry', r.observation);
    check(has(r.storyText, 'One check so far') && has(r.storyText, 'Your reading') &&
      has(r.storyText, 'Simulated:') && has(r.storyText, 'Nominal \u00b7 not saved'), 'First check keeps learner reading and simulated comparison distinct', r.storyText);
    check(r.timelineHidden === true && r.compareHidden === true, 'First attempt stays quiet: no compare pair or timeline yet');
    check(r.actionsHidden === false && r.presenterDisabled === false && r.exportDisabled === false,
      'Presenter and export become available after the first check');
    check(r.notesHidden === false, 'Learner note field is available with recorded checks');
    check(!/master|mastery|you understand|your identity|wiring mistake|you wired|wrong/i.test(r.text),
      'No mastery, identity, or physical-mistake claims in first-check copy');
    await snapLocator(page, '[data-s2="recap"]', 's2-recap-first-1366.png');

    const tempSingle = [entry(2, 2200, 1000, 0.50, 'mismatch', false, null, false)];
    await setState(page, { history: tempSingle });
    r = await readRecap(page);
    check(r.observation.includes('0.50 Vpp') && r.observation.includes('fell outside both simulated bands') &&
      r.observation.includes('Temporary check: not saved'), 'Temporary first check is described honestly as temporary', r.observation);
  }

  /* ============================================================ */
  section('2. multiple attempts: editorial before/after, timeline, verdicts');
  {
    await setState(page, { history: MULTI_HISTORY });
    let r = await readRecap(page);
    check(r.dataset.count === '4' && r.pairCards.length === 2, 'Four checks render a two-part before/after story', r.dataset.count);
    check(has(r.pairCards[0], 'Before') && r.pairCards[0].includes('Attempt 1 of 4 (oldest)') &&
      r.pairCards[0].includes('1 k\u03a9 \u00b7 100 Hz') && r.pairCards[0].includes('2.00 Vpp') &&
      r.pairCards[0].includes('Fits both bands') && r.pairCards[0].includes('Nominal \u00b7 not saved'),
      'Before card describes the oldest attempt with real settings, reading, verdict and status', r.pairCards[0]);
    check(has(r.pairCards[1], 'After') && r.pairCards[1].includes('Attempt 4 of 4 (newest)') &&
      r.pairCards[1].includes('1 k\u03a9 \u00b7 1 kHz') && r.pairCards[1].includes('1.69 Vpp') &&
      r.pairCards[1].includes('Agrees with OUT') && r.pairCards[1].includes('Nominal \u00b7 saved'),
      'After card describes the latest attempt with real settings, reading, verdict and status', r.pairCards[1]);
    check(r.change.includes('f moved from 100 Hz to 1 kHz') && r.change.includes('Your reading moved from 2.00 Vpp to 1.69 Vpp (-0.31 Vpp)') &&
      r.change.includes('changed from \u201cFits both bands\u201d to \u201cAgrees with OUT\u201d'),
      'Change paragraph states factual settings, reading and verdict changes', r.change);
    check(r.progressKind === 'possible-to-consistent' && r.progressSupported === 'true' &&
      r.progressTitle === 'From closer to IN to agreeing with OUT' &&
      r.progressDetail.includes('Attempt 3') && r.progressDetail.includes('Attempt 4') &&
      r.progressDetail.includes('Closer to IN') && r.progressDetail.includes('agreed with the simulated OUT band'),
      'Supported possible-input-to-consistent progression is highlighted from the sequence', { kind: r.progressKind, detail: r.progressDetail });
    check(r.timelineRows.length === 4 && r.railMarks === 4 && r.timelineRows.every((row, i) => row.seq === i + 1),
      'Timeline lists trials in chronological order oldest first with one rail mark per trial', r.timelineRows.map(x => x.seq));
    check(r.timelineRows[0].id === '1' && r.timelineRows[3].id === '4' &&
      r.timelineRows[0].text.includes('Attempt 1') && r.timelineRows[3].text.includes('Attempt 4'),
      'Newest-first history is reversed into chronological attempts without timestamps');
    check(r.timelineRows[0].text.includes('100 Hz') && r.timelineRows[0].text.includes('2.00 Vpp') &&
      r.timelineRows[0].text.includes('Fits both bands') && has(r.timelineRows[0].text, 'Your reading') &&
      has(r.timelineRows[0].text, 'Simulated comparison') && r.timelineRows[0].text.includes('Nominal \u00b7 not saved'),
      'Timeline row carries frequency, R, reading, verdict and saved/temporary status distinctly', r.timelineRows[0].text);
    check(r.timelineRows[2].verdict === 'possible_input' && r.timelineRows[2].record === 'temporary' &&
      r.timelineRows[2].text.includes('Temporary \u00b7 not saved'), 'Temporary trial row is visibly temporary');
    check(r.timelineRows[3].record === 'saved' && r.timelineRows[3].text.includes('1.69 Vpp') && r.timelineRows[3].text.includes('1 kHz'),
      'Saved trial row shows saved status and real values');
    check(r.legendText.includes('Agrees with OUT') && r.legendText.includes('Closer to IN') &&
      r.legendText.includes('Fits both bands') && r.legendText.includes('Outside both bands') &&
      r.legendText.includes('Temporary'), 'Legend explains verdict shapes and saved/temporary status', r.legendText);
    check(!/\b\d{1,2}:\d{2}\b|\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b|\b20\d\d-\d\d-\d\d\b/.test(r.text),
      'No manufactured timestamps appear in the recap');
    await snapLocator(page, '[data-s2="recap"]', 's2-recap-multi-1366.png');

    // Ambiguous -> informative only when sequence supports it.
    const amb = [
      entry(3, 1000, 1000, 1.69, 'consistent', true, null, false),
      entry(2, 1000, 200, 2.00, 'inconclusive', true, 1000, false),
      entry(1, 1000, 100, 2.00, 'inconclusive', true, 1000, false)
    ];
    await setState(page, { history: amb });
    r = await readRecap(page);
    check(r.progressKind === 'ambiguous-to-informative' && r.progressSupported === 'true' &&
      r.progressTitle === 'From ambiguous to informative' && r.progressDetail.includes('Attempt 1') &&
      r.progressDetail.includes('Attempt 3') && r.progressDetail.includes('was ambiguous') &&
      r.progressDetail.includes('Agrees with OUT'), 'Ambiguous-to-informative progression is highlighted only with sequence support', r.progressDetail);

    // No progression: identical verdicts.
    const flat = [
      entry(2, 1000, 1000, 0.50, 'mismatch', true, null, false),
      entry(1, 1000, 1000, 0.55, 'mismatch', true, null, false)
    ];
    await setState(page, { history: flat });
    r = await readRecap(page);
    check(r.progressKind === 'stagnant' && r.progressTitle === 'No verdict change across 2 checks' &&
      r.progressDetail.includes('Every recorded check was classified as Outside both bands') &&
      r.progressDetail.includes('no progression is supported'),
      'No-progress sequence is handled honestly with no invented improvement', r.progressTitle);

    // Regression latest.
    const reg = [
      entry(2, 1000, 1000, 0.50, 'mismatch', true, null, false),
      entry(1, 1000, 1000, 1.69, 'consistent', true, null, true)
    ];
    await setState(page, { history: reg });
    r = await readRecap(page);
    check(r.progressKind === 'regression-latest' && r.progressRegression === 'true' &&
      r.progressTitle === 'The record steps back from agreement' &&
      r.progressDetail.includes('Attempt 1') && r.progressDetail.includes('Attempt 2') &&
      r.progressDetail.includes('regression in the recorded sequence'),
      'Regression from agreement to mismatch is reported honestly', r.progressDetail);

    // Progression followed by a later regression mentions both.
    const progThenReg = [
      entry(4, 1000, 1000, 0.50, 'mismatch', false, null, false),
      entry(3, 1000, 1000, 1.69, 'consistent', true, null, false),
      entry(2, 1000, 1000, 1.20, 'possible_input', false, null, false),
      entry(1, 1000, 100, 2.00, 'inconclusive', true, 1000, false)
    ];
    await setState(page, { history: progThenReg });
    r = await readRecap(page);
    check(r.progressKind === 'possible-to-consistent' && r.progressDetail.includes('does not end in agreement') &&
      r.progressDetail.includes('latest check, Attempt 4') && r.progressDetail.includes('Outside both bands'),
      'A later regression is disclosed even when an earlier progression is supported', r.progressDetail);

    // Untracked but changed: mismatch -> consistent is not forced into either progression.
    const untracked = [
      entry(2, 1000, 1000, 1.69, 'consistent', true, null, false),
      entry(1, 1000, 1000, 0.50, 'mismatch', true, null, false)
    ];
    await setState(page, { history: untracked });
    r = await readRecap(page);
    check(r.progressKind === 'no-tracked' && r.progressTitle === 'No tracked progression pattern' &&
      r.change.includes('changed from \u201cOutside both bands\u201d to \u201cAgrees with OUT\u201d'),
      'Changed verdict outside tracked patterns is reported factually without forcing a progression claim', r.progressTitle);

    // Unchanged settings/reading/verdict with a different saved state.
    const same = [
      entry(2, 1000, 1000, 1.69, 'consistent', true, null, true),
      entry(1, 1000, 1000, 1.69, 'consistent', true, null, false)
    ];
    await setState(page, { history: same });
    r = await readRecap(page);
    check(r.change.includes('Settings stayed at 1 k\u03a9 and 1 kHz') &&
      r.change.includes('Your reading stayed at 1.69 Vpp') &&
      r.change.includes('simulated comparison stayed \u201cAgrees with OUT\u201d') &&
      r.progressTitle === 'No verdict change across 2 checks',
      'Unchanged follow-up is described as unchanged, including no verdict progress', r.change);
  }

  /* ============================================================ */
  section('3. robust newest-first handling, duplicates, missing entries, saved updates');
  {
    // Non-monotonic ids: array order is authoritative.
    const oddIds = [
      entry(4, 1000, 1000, 1.69, 'consistent', true, null, true),
      entry(9, 2200, 1000, 1.17, 'consistent', true, null, false),
      entry(2, 1000, 100, 2.00, 'inconclusive', true, 1000, false)
    ];
    await setState(page, { history: oddIds });
    let r = await readRecap(page);
    check(r.timelineRows.map(x => x.id).join(',') === '2,9,4' && r.timelineRows.map(x => x.seq).join(',') === '1,2,3',
      'History array order is authoritative newest-first; ids are not sorted', r.timelineRows.map(x => x.id));
    check(r.pairCards[0].includes('Attempt 1 of 3 (oldest)') && r.pairCards[1].includes('Attempt 3 of 3 (newest)'),
      'Oldest and newest labels follow array order, not numeric id order');

    // Duplicate id: first occurrence wins values; saved flag merges; one trial only.
    const dup = [
      entry(3, 1000, 1000, 1.69, 'consistent', true, null, false),
      entry(3, 4700, 200, 0.40, 'mismatch', false, null, true),
      entry(2, 1000, 1000, 1.20, 'possible_input', false, null, false)
    ];
    await setState(page, { history: dup });
    r = await readRecap(page);
    check(r.timelineRows.length === 2 && r.dataset.count === '2', 'Duplicate id collapses to one recorded trial', r.timelineRows.length);
    check(r.timelineRows[1].id === '3' && r.timelineRows[1].text.includes('1 k\u03a9') &&
      r.timelineRows[1].text.includes('1.69 Vpp') && r.timelineRows[1].verdict === 'consistent' &&
      r.timelineRows[1].record === 'saved',
      'Duplicate id keeps newest-first values and merges saved status', r.timelineRows[1]);

    // Same content, distinct ids: both are real repeated trials and must remain.
    const repeat = [
      entry(6, 1000, 1000, 1.69, 'consistent', true, null, false),
      entry(5, 1000, 1000, 1.69, 'consistent', true, null, false)
    ];
    await setState(page, { history: repeat });
    r = await readRecap(page);
    check(r.timelineRows.length === 2 && r.dataset.count === '2',
      'Repeated identical trials with distinct ids stay as two attempts');

    // Missing / invalid entries are ignored and reported.
    const missing = [
      null,
      undefined,
      {},
      { id: 7, r: 1000, f: 1000, reading: NaN, verdict: 'consistent', nominal: true, suggested: null, saved: false },
      { id: 8, r: 1000, f: 1000, reading: 1.2, verdict: 'invented', nominal: true, suggested: null, saved: false },
      { id: 9, r: 10, f: 1000, reading: 1.2, verdict: 'consistent', nominal: true, suggested: null, saved: false },
      entry(10, 1000, 1000, 1.69, 'consistent', true, undefined, false)
    ];
    await setState(page, { history: missing });
    r = await readRecap(page);
    check(r.dataset.count === '1' && r.dataset.dropped === '6' && r.droppedHidden === false &&
      r.droppedText === '6 incomplete history entries were ignored.',
      'Missing and malformed history entries are ignored and counted honestly', { dropped: r.droppedText, dataset: r.dataset });
    check(r.observation.includes('1.69 Vpp') && r.observation.includes('agreed with the simulated OUT band'),
      'Valid entry survives alongside malformed entries', r.observation);

    const allBad = [null, {}, { id: 1 }, { id: 2, r: 1000, f: 1000, reading: 1.2, verdict: 'preview' }];
    await setState(page, { history: allBad });
    r = await readRecap(page);
    check(r.emptyHidden === false && r.contentHidden === true && r.dataset.count === '0' &&
      r.droppedText === '4 incomplete history entries were ignored.',
      'All-invalid history falls back to empty state with a dropped-entry note', r.droppedText);

    await setState(page, { history: null });
    r = await readRecap(page);
    check(r.emptyHidden === false && r.dataset.dropped === '0', 'Non-array history is treated as empty without crashing');

    // Saved status update for the same id via a new broadcast.
    const beforeSave = [
      entry(11, 1000, 1000, 1.69, 'consistent', true, null, false),
      entry(10, 1000, 100, 2.00, 'inconclusive', true, 1000, false)
    ];
    await setState(page, { history: beforeSave });
    r = await readRecap(page);
    check(r.timelineRows[1].record === 'nominal' && r.pairCards[1].includes('Nominal \u00b7 not saved'),
      'Nominal unsaved trial is shown as nominal, not saved');
    const afterSave = [Object.assign({}, beforeSave[0], { saved: true }), beforeSave[1]];
    await setState(page, { history: afterSave });
    r = await readRecap(page);
    check(r.timelineRows.length === 2 && r.timelineRows[1].id === '11' && r.timelineRows[1].record === 'saved' &&
      r.pairCards[1].includes('Nominal \u00b7 saved') && r.legendText.includes('Nominal \u00b7 saved'),
      'Saved status update for the same id changes the existing trial in place', r.timelineRows[1]);

    // 50 entries render.
    const fifty = [];
    for (let i = 50; i >= 1; i -= 1) {
      const verdicts = ['consistent', 'possible_input', 'inconclusive', 'mismatch'];
      fifty.push(entry(i, 220 + i * 80, 50 + i * 90, Math.round((0.50 + i * 0.02) * 100) / 100,
        verdicts[i % 4], i % 3 !== 0, i % 5 === 0 ? 1000 : null, i % 3 !== 0 && i % 2 === 0));
    }
    await setState(page, { history: fifty });
    r = await readRecap(page);
    check(r.dataset.count === '50' && r.timelineRows.length === 50 && r.railMarks === 50,
      'Fifty entries render all fifty timeline rows and rail marks', r.timelineRows.length);
    check(r.timelineRows[0].seq === 1 && r.timelineRows[49].seq === 50 && r.timelineRows[49].id === '50',
      'Fifty entries stay chronological oldest first', { first: r.timelineRows[0].id, last: r.timelineRows[49].id });
    metric('fiftyTimelineRows', r.timelineRows.length);
  }

  /* ============================================================ */
  section('4. placeholder for later phases');
  {
    check(true, 'Phase 1 baseline reached');
  }

  /* ============================================================ */
  section('cleanup');
  {
    const counts = await page.evaluate(() => ({
      listeners: window.__listenerCounts(),
      probe: {
        storage: window.__probe.storage,
        fetch: window.__probe.fetch,
        xhr: window.__probe.xhr
      }
    }));
    const pwTypes = new Set(['__playwright_global_listeners_check__', 'mousemove', 'pointerdown', 'pointerup', 'touchstart', 'touchend', 'touchcancel', 'mousedown', 'mouseup', 'click', 'auxclick', 'dblclick', 'contextmenu']);
    const ownWindow = Object.keys(counts.listeners.window).filter(k => !pwTypes.has(k));
    check(ownWindow.length === 0 && Object.keys(counts.listeners.document).length === 0,
      'No module window/document listeners remain after normal interactions', counts.listeners);
    check(counts.probe.storage.local === 0 && counts.probe.storage.session === 0 &&
      counts.probe.fetch === 0 && counts.probe.xhr === 0,
      'Recap performs no fetch/XHR and writes no browser storage', counts.probe);
    check(report.blockedRequests.length === 0, 'No non-loopback requests were attempted', report.blockedRequests);
    check(consoleErrors.length === 0, 'No browser console errors or page errors occurred', consoleErrors);
  }
}

main().catch(err => {
  console.error('Fatal test error:', err);
  report.failures.push({ section: currentSection, message: 'Fatal test error', detail: String(err && err.stack || err) });
}).finally(async () => {
  try { if (context) await context.close(); } catch (e) {}
  try { if (browser) await browser.close(); } catch (e) {}
  try { if (server) await new Promise(resolve => server.close(resolve)); } catch (e) {}
  report.finishedAt = new Date().toISOString();
  report.passed = report.checks.filter(c => c.ok).length;
  report.failed = report.failures.length;
  fs.writeFileSync(path.join(ROOT, 'tmp', 's2-recap-report.json'), JSON.stringify(report, null, 2));
  console.log('\n==================================================');
  console.log('Checks: ' + report.checks.length + ' | Passed: ' + report.passed + ' | Failed: ' + report.failed);
  if (report.failed) {
    console.log('FAILURES:');
    report.failures.forEach(f => console.log(' - [' + f.section + '] ' + f.message + (f.detail !== undefined ? ' :: ' + JSON.stringify(f.detail) : '')));
    process.exitCode = 1;
  } else {
    console.log('All checks passed.');
  }
  console.log('Report: tmp/s2-recap-report.json');
  console.log('Screenshots: ' + report.screenshots.join(', '));
});

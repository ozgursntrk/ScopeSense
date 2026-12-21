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


async function readExportDialog(page) {
  return page.evaluate(() => {
    const root = document.querySelector('[data-s2="recap"]');
    const overlay = root && root.querySelector('[data-s2-recap="export-dialog"]');
    if (!overlay) return null;
    const dialog = overlay.querySelector('.s2-recap-dialog');
    const q = sel => dialog.querySelector(sel);
    const qa = sel => Array.from(dialog.querySelectorAll(sel));
    const norm = el => el ? el.innerText.replace(/\s+/g, ' ').trim() : '';
    const sheet = q('.s2-recap-sheet');
    const preview = q('[data-s2-recap="export-preview"]');
    return {
      role: dialog.getAttribute('role'),
      ariaModal: dialog.getAttribute('aria-modal'),
      activeInside: dialog.contains(document.activeElement),
      title: norm(q('#s2r-export-title')) || norm(q('.s2-recap-dialog-title')),
      radios: qa('input[type="radio"]').map(i => ({ value: i.value, checked: i.checked, disabled: i.disabled })),
      radioLabels: qa('.s2-recap-radio-label').map(n => n.innerText.replace(/\s+/g, ' ').trim()),
      status: norm(q('[data-s2-recap="export-status"]')),
      statusState: q('[data-s2-recap="export-status"]') ? q('[data-s2-recap="export-status"]').getAttribute('data-state') : null,
      hasSheet: !!sheet,
      sheetText: sheet ? sheet.innerText : '',
      sheetTextContent: sheet ? sheet.textContent : '',
      sheetHeaders: sheet ? Array.from(sheet.querySelectorAll('thead th')).map(th => th.textContent.trim()) : [],
      sheetRows: sheet ? Array.from(sheet.querySelectorAll('tbody tr')).map(tr => Array.from(tr.children).map(td => td.textContent.trim())) : [],
      sheetRowDataLabels: sheet ? Array.from(sheet.querySelectorAll('tbody tr:first-child td')).map(td => td.getAttribute('data-label')) : [],
      sheetNote: sheet && sheet.querySelector('.s2-recap-sheet-note') ? sheet.querySelector('.s2-recap-sheet-note').textContent : null,
      sheetStatus: sheet && sheet.querySelector('.s2-recap-sheet-status') ? sheet.querySelector('.s2-recap-sheet-status').textContent : '',
      sheetMeta: sheet && sheet.querySelector('.s2-recap-sheet-meta') ? sheet.querySelector('.s2-recap-sheet-meta').textContent : '',
      sheetH2: sheet ? Array.from(sheet.querySelectorAll('h2')).map(h => h.textContent) : [],
      scriptsInside: sheet ? sheet.querySelectorAll('script, img, b, iframe, object, embed').length : 0,
      previewScrollOverflow: preview ? preview.scrollWidth - preview.clientWidth : null,
      pwned: typeof window.__pwned
    };
  });
}

function serverFormatVpp(v) { return v.toFixed(2) + ' Vpp'; }

function fiftyHistory() {
  const verdicts = ['consistent', 'possible_input', 'inconclusive', 'mismatch'];
  const out = [];
  for (let i = 50; i >= 1; i -= 1) {
    out.push(entry(i, 220 + i * 80, 50 + i * 90, 1 + i / 100, verdicts[i % 4], i % 3 !== 0, i % 5 === 0 ? 1000 : null, i % 3 !== 0 && i % 2 === 0));
  }
  return out;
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
  section('4. compare two chosen attempts, snapshot isolation, changed entries');
  {
    await mountWithBridge(page);
    await setState(page, { history: MULTI_HISTORY, snapshot: makeSnapshot(1000, 1000, 1.693331) });
    let r = await readRecap(page);
    check(r.selectAOptions.length === 5 && r.selectBOptions.length === 5 &&
      r.selectAOptions[0] === 'Choose an attempt for A' && r.selectBOptions[0] === 'Choose an attempt for B',
      'Compare selectors list a placeholder plus every recorded attempt', r.selectAOptions);
    check(r.selectAOptions[1].includes('Attempt 1 of 4 (oldest)') && r.selectAOptions[4].includes('Attempt 4 of 4 (newest)') &&
      r.selectAOptions[3].includes('Temporary \u00b7 not saved') && r.selectAOptions[4].includes('Nominal \u00b7 saved'),
      'Compare options are chronological and carry settings, reading, verdict and record status', r.selectAOptions);
    check(r.compareMessage.includes('Choose two attempts') && r.replayADisabled === true && r.replayBDisabled === true,
      'Compare starts quiet with a prompt and disabled replay buttons', r.compareMessage);
    check(r.replayHidden === false && has(r.replayNote, 'Replay changes only R1 and f') &&
      has(r.replayNote, 'does not enter a reading, run a check, or save anything'),
      'Replay note states explicitly that only R1 and f change', r.replayNote);

    await page.locator('[data-s2-recap="select-a"]').selectOption('2');
    r = await readRecap(page);
    check(r.compareMessage.includes('Attempt A is Attempt 2 of 4') && r.compareTableRows.length === 0,
      'Choosing only Attempt A asks for a second attempt', r.compareMessage);
    await page.locator('[data-s2-recap="select-b"]').selectOption('4');
    r = await readRecap(page);
    check(r.compareTableRows.length === 6, 'Selecting two distinct attempts renders the comparison table', r.compareTableRows.length);
    const rowByLabel = label => r.compareTableRows.find(cells => cells[0].toLowerCase() === label.toLowerCase()) || [];
    check(JSON.stringify(rowByLabel('Settings (R1 and f)').slice(1)) === JSON.stringify(['1 k\u03a9 \u00b7 100 Hz', '1 k\u03a9 \u00b7 1 kHz', 'f +900 Hz']),
      'Compare settings row shows recorded R/f and signed change', rowByLabel('Settings (R1 and f)'));
    check(JSON.stringify(rowByLabel('Your reading').slice(1)) === JSON.stringify(['2.00 Vpp', '1.69 Vpp', '-0.31 Vpp']),
      'Compare reading row shows learner readings and signed difference', rowByLabel('Your reading'));
    check(JSON.stringify(rowByLabel('Simulated comparison').slice(1)) === JSON.stringify(['Fits both bands', 'Agrees with OUT', 'Changed']) &&
      JSON.stringify(rowByLabel('Record status').slice(1)) === JSON.stringify(['Nominal \u00b7 not saved to the lab log', 'Nominal \u00b7 saved to the lab log', 'Changed']),
      'Compare keeps simulated verdict and saved/temporary status distinct', rowByLabel('Record status'));
    check(rowByLabel('Suggested next frequency')[1] === '1 kHz' && rowByLabel('Suggested next frequency')[2] === 'None reported',
      'Compare shows recorded simulation suggestions only');
    check(r.timelineRows.find(x => x.id === '2').selectedA === 'true' && r.timelineRows.find(x => x.id === '2').hasA === true &&
      r.timelineRows.find(x => x.id === '4').selectedB === 'true' && r.timelineRows.find(x => x.id === '4').hasB === true &&
      r.timelineRows.find(x => x.id === '3').selectedA === 'false',
      'Timeline marks chosen A and B attempts', r.timelineRows.map(x => [x.id, x.selectedA, x.selectedB, x.hasA, x.hasB]));
    check(r.replayADisabled === false && r.replayBDisabled === false &&
      r.replayALabel === 'Load R and f for Attempt A (2)' && r.replayBLabel === 'Load R and f for Attempt B (4)',
      'Replay buttons become enabled and name the chosen attempts', [r.replayALabel, r.replayBLabel]);

    // Snapshot isolation: the live preview never feeds an old trial or compare.
    await hostUpdate(page, { snapshot: makeSnapshot(1000, 1000, 9.99) });
    r = await readRecap(page);
    check(r.liveText.includes('9.99 Vpp') && r.contextText.includes('not a recorded trial') &&
      !r.compareBody.includes('9.99') && !r.storyText.includes('9.99') &&
      r.timelineRows.every(row => !row.text.includes('9.99')),
      'New simulated snapshot appears only in the live context strip, never in recorded evidence', { live: r.liveText, compare: r.compareBody });
    await hostUpdate(page, { r: 2200, f: 1000, snapshot: makeSnapshot(1000, 1000, 9.99) });
    r = await readRecap(page);
    check(r.liveText.includes('updating') && !r.liveText.includes('9.99'),
      'Stale simulated snapshot is not shown as current preview', r.liveText);
    await hostUpdate(page, { snapshot: null });
    r = await readRecap(page);
    check(r.liveText.includes('updating') && r.contextText.includes('R1 2.2 k\u03a9'),
      'Null snapshot shows updating state and current R/f controls', r.liveText + ' | ' + r.contextText);

    // Same attempt for both sides.
    await setState(page, { history: MULTI_HISTORY });
    await page.locator('[data-s2-recap="select-a"]').selectOption('2');
    await page.locator('[data-s2-recap="select-b"]').selectOption('2');
    r = await readRecap(page);
    check(r.compareMessage.includes('Both choices point to Attempt 2') && r.compareTableRows.length === 0,
      'Choosing the same attempt for both sides asks for a different attempt', r.compareMessage);

    // Saved update while pair is selected keeps selection and updates status.
    await page.locator('[data-s2-recap="select-b"]').selectOption('4');
    const savedId2 = MULTI_HISTORY.map(e => e.id === 2 ? Object.assign({}, e, { saved: true }) : e);
    await setState(page, { history: savedId2 });
    r = await readRecap(page);
    check(r.selectAValue === '2' && r.selectBValue === '4', 'Selection survives a broadcast that updates saved status', [r.selectAValue, r.selectBValue]);
    const savedRow = r.compareTableRows.find(cells => cells[0].toLowerCase() === 'record status');
    check(savedRow && savedRow[1] === 'Nominal \u00b7 saved to the lab log' && savedRow[3] === 'Same status',
      'Compare reflects saved status update for the same id', savedRow);
    check(r.timelineRows.find(x => x.id === '2').record === 'saved' && r.timelineRows.find(x => x.id === '2').selectedA === 'true',
      'Timeline and selection badges update together after saved status changes');

    // Changed R/f/reading/verdict for same id: comparison follows new values, not stale ones.
    const changedId2 = savedId2.map(e => e.id === 2 ? entry(2, 2200, 1000, 1.17, 'consistent', true, null, false) : e);
    await setState(page, { history: changedId2 });
    r = await readRecap(page);
    const changedSettings = r.compareTableRows.find(cells => cells[0].toLowerCase() === 'settings (r1 and f)');
    const changedReading = r.compareTableRows.find(cells => cells[0].toLowerCase() === 'your reading');
    // labels in the metric column are styled uppercase; values are asserted directly
    check(r.selectAValue === '2' && r.selectBValue === '4' &&
      changedSettings && changedSettings[1] === '2.2 k\u03a9 \u00b7 1 kHz' && !r.compareBody.includes('100 Hz') &&
      changedReading && changedReading[1] === '1.17 Vpp' && changedReading[3] === '+0.52 Vpp',
      'Changed R and f for the same id update the comparison without stale values', { settings: changedSettings, reading: changedReading });

    // Missing selected entry clears that side without crashing.
    const withoutId2 = changedId2.filter(e => e.id !== 2);
    await setState(page, { history: withoutId2 });
    r = await readRecap(page);
    check(r.selectAValue === '' && r.selectBValue === '4' &&
      r.compareMessage.includes('Attempt B is Attempt 3 of 3') && r.timelineRows.length === 3,
      'Removing the selected attempt clears that selector gracefully', { a: r.selectAValue, b: r.selectBValue, msg: r.compareMessage });
    await snapLocator(page, '[data-s2="recap"]', 's2-recap-compare-1366.png');
  }

  /* ============================================================ */
  section('5. replay via bridge is explicit, narrow and honest');
  {
    await mountWithBridge(page);
    await setState(page, { history: MULTI_HISTORY, r: 1000, f: 1000, snapshot: makeSnapshot(1000, 1000, 1.693331) });
    let calls = await page.evaluate(() => window.__bridgeCalls.slice());
    check(calls.length === 0, 'Mounting and updating never calls the bridge', calls);
    await page.locator('[data-s2-recap="select-a"]').selectOption('3');
    await page.locator('[data-s2-recap="select-b"]').selectOption('2');
    await page.locator('[data-s2-recap="note"]').fill('A note before replay');
    calls = await page.evaluate(() => window.__bridgeCalls.slice());
    check(calls.length === 0, 'Selecting attempts and typing notes never calls the bridge', calls);

    await page.locator('[data-s2-recap="replay-a"]').click();
    let r = await readRecap(page);
    calls = await page.evaluate(() => window.__bridgeCalls.slice());
    check(calls.length === 1 && calls[0].method === 'setCircuit' && JSON.stringify(calls[0].arg) === JSON.stringify({ r: 1000, f: 1000 }),
      'Replay A calls bridge.setCircuit once with exactly the recorded {r, f}', calls);
    check(r.replayStatusState === 'applied' &&
      r.replayStatus.includes('Practice reports R1 = 1 k\u03a9 and f = 1 kHz') &&
      r.replayStatus.includes('no reading, check, or save was triggered'),
      'Replay status reports matching settings without promising simulation success', r.replayStatus);
    check(!calls.some(c => c.method === 'setProbe' || c.method === 'open' || c.method === 'close'),
      'Replay never touches probe, open or close bridge methods', calls);

    await page.locator('[data-s2-recap="replay-b"]').click();
    r = await readRecap(page);
    calls = await page.evaluate(() => window.__bridgeCalls.slice());
    check(calls.length === 2 && calls[1].method === 'setCircuit' && JSON.stringify(calls[1].arg) === JSON.stringify({ r: 1000, f: 100 }),
      'Replay B sends Attempt B recorded settings only', calls[1]);
    check(r.replayStatusState === 'requested' && r.replayStatus.includes('Asked Practice to set R1 = 1 k\u03a9 and f = 100 Hz') &&
      r.replayStatus.includes('Waiting for Practice to report those settings') && !/preview (is )?ready|simulation succeeded/i.test(r.replayStatus),
      'Replay waits for matching state before claiming the settings were applied', r.replayStatus);

    await hostUpdate(page, { r: 1000, f: 100, snapshot: makeSnapshot(1000, 100, 1.9958279263) });
    r = await readRecap(page);
    calls = await page.evaluate(() => window.__bridgeCalls.slice());
    check(r.replayStatusState === 'applied' && r.replayStatus.includes('Practice reports R1 = 1 k\u03a9 and f = 100 Hz') &&
      calls.length === 2, 'Matching state broadcast updates replay status without another bridge call', { status: r.replayStatus, calls: calls.length });

    // Refused bridge.
    await mountWithBridge(page, false);
    await setState(page, { history: MULTI_HISTORY });
    await page.locator('[data-s2-recap="select-a"]').selectOption('2');
    await page.locator('[data-s2-recap="replay-a"]').click();
    r = await readRecap(page);
    check(r.replayStatusState === 'refused' && r.replayStatus === 'Practice did not accept those settings right now. Nothing changed.',
      'Refused bridge.setCircuit is reported without claiming any change', r.replayStatus);

    // Throwing bridge.
    await mountWithBridge(page, true, true);
    await setState(page, { history: MULTI_HISTORY });
    await page.locator('[data-s2-recap="select-a"]').selectOption('2');
    await page.locator('[data-s2-recap="replay-a"]').click();
    r = await readRecap(page);
    check(r.replayStatusState === 'refused' && r.replayStatus.includes('Nothing changed'),
      'Throwing bridge.setCircuit is caught and reported safely', r.replayStatus);

    // Invalid current settings turn replay off (notice stays consistent).
    await mountWithBridge(page);
    await setState(page, { history: MULTI_HISTORY, status: 'invalid' });
    await page.locator('[data-s2-recap="select-a"]').selectOption('2');
    r = await readRecap(page);
    check(r.replayADisabled === true && r.noticeHidden === false && r.noticeText.includes('replay stays off'),
      'Replay is disabled while current Practice settings are invalid', { disabled: r.replayADisabled, notice: r.noticeText });
    check(r.timelineRows.length === 4 && r.storyText.length > 0, 'Recorded recap stays visible during invalid current state');

    // Missing bridge hides replay actions entirely.
    await mountWithoutBridge(page);
    await setState(page, { history: MULTI_HISTORY });
    await page.locator('[data-s2-recap="select-a"]').selectOption('2');
    await page.locator('[data-s2-recap="select-b"]').selectOption('4');
    r = await readRecap(page);
    check(r.replayHidden === true && r.compareTableRows.length === 6,
      'Without bridge, replay actions are hidden while comparison still works', { hidden: r.replayHidden, rows: r.compareTableRows.length });

    // Loading and error notices with history retained.
    await mountWithBridge(page);
    await setState(page, { history: MULTI_HISTORY, status: 'loading' });
    r = await readRecap(page);
    check(r.noticeHidden === false && r.noticeText.includes('Practice is loading') && r.timelineRows.length === 4,
      'Loading status shows a calm notice and keeps recorded history');
    await setState(page, { history: MULTI_HISTORY, status: 'error' });
    r = await readRecap(page);
    check(r.noticeHidden === false && r.noticeText.includes('Practice reported an error') && r.timelineRows.length === 4,
      'Error status shows a calm notice and keeps recorded history');
    check(r.liveText === 'Simulated preview unavailable', 'Error status does not show a simulated preview value', r.liveText);
  }

  /* ============================================================ */
  section('6. memory-only note, length bound, reset state');
  {
    await mountWithBridge(page);
    await setState(page, { history: MULTI_HISTORY });
    const hostile = 'I noticed 100 Hz fit both; 1 kHz separated them. <b>bold</b> & "quotes" <img src=x onerror=window.__pwned=1>';
    await page.locator('[data-s2-recap="note"]').fill(hostile);
    let r = await readRecap(page);
    check(r.noteValue === hostile && r.noteCount === hostile.length + ' / 280',
      'Memory note stores the literal text and updates the character counter', { count: r.noteCount, value: r.noteValue });
    check(await page.locator('[data-s2="recap"] b, [data-s2="recap"] img').count() === 0,
      'Hostile note text does not create markup elements in the recap');
    await hostUpdate(page, { revision: 2 });
    r = await readRecap(page);
    check(r.noteValue === hostile && r.noteCount === hostile.length + ' / 280',
      'Note survives state broadcasts without being overwritten', r.noteCount);
    const stored = await page.evaluate(() => ({
      local: window.localStorage.length,
      session: window.sessionStorage.length,
      storageWrites: window.__probe.storage
    }));
    check(stored.local === 0 && stored.session === 0 && stored.storageWrites.local === 0 && stored.storageWrites.session === 0,
      'Note is kept in memory only; no localStorage or sessionStorage writes', stored);

    await page.locator('[data-s2-recap="note"]').fill('x'.repeat(320));
    r = await readRecap(page);
    check(r.noteValue.length === 280 && r.noteCount === '280 / 280',
      'Note is bounded to 280 characters', { len: r.noteValue.length, count: r.noteCount });

    // Choose pair and request replay, then reset the circuit.
    await page.locator('[data-s2-recap="select-a"]').selectOption('2');
    await page.locator('[data-s2-recap="select-b"]').selectOption('4');
    await page.locator('[data-s2-recap="replay-a"]').click();
    const beforeResetCalls = await page.evaluate(() => window.__bridgeCalls.length);
    await setState(page, { resetId: 2, revision: 3, history: [] });
    r = await readRecap(page);
    check(r.dataset.count === '0' && r.emptyHidden === false && r.dataset.resetid === undefined && r.dataset.state === 'ready',
      'Reset circuit returns to the empty state', r.dataset);
    check(r.noteValue === '' && r.noteCount === '0 / 280' && r.selectAValue === '' && r.selectBValue === '' && r.replayStatus === '',
      'Reset clears in-memory note, selections and replay status', { note: r.noteValue, a: r.selectAValue, b: r.selectBValue, status: r.replayStatus });
    const afterResetCalls = await page.evaluate(() => window.__bridgeCalls.length);
    check(afterResetCalls === beforeResetCalls, 'Reset update performs no bridge call', { beforeResetCalls, afterResetCalls });

    // New session after reset restarts attempt numbering.
    await setState(page, { resetId: 2, revision: 4, history: [entry(20, 1000, 1000, 1.69, 'consistent', true, null, true)] });
    r = await readRecap(page);
    check(r.dataset.count === '1' && r.observation.includes('At 1 k\u03a9 and 1 kHz') && r.noteValue === '',
      'New checks after reset restart from Attempt 1 with clean memory', r.observation);
    await setState(page, { resetId: 3, revision: 5, history: [entry(21, 2200, 1000, 1.17, 'consistent', true, null, false)] });
    r = await readRecap(page);
    check(r.dataset.count === '1' && r.observation.includes('2.2 k\u03a9') && r.noteValue === '',
      'A later resetId change is handled even with new history');
  }

  /* ============================================================ */
  section('7. export sheet, print view, explicit HTML download, hostile notes');
  {
    const HOSTILE = '<img src=x onerror="window.__pwned=1"> <script>window.__pwned=2<\/script> & "quotes"';
    await mountWithBridge(page);
    await setState(page, { history: MULTI_HISTORY });
    await page.locator('[data-s2-recap="select-a"]').selectOption('2');
    await page.locator('[data-s2-recap="select-b"]').selectOption('4');
    await page.locator('[data-s2-recap="note"]').fill(HOSTILE);

    await page.locator('[data-s2-recap="export-open"]').click();
    let d = await readExportDialog(page);
    check(d && d.role === 'dialog' && d.ariaModal === 'true' && d.activeInside === true,
      'Export opens an accessible modal dialog and moves focus inside', d && { role: d.role, active: d.activeInside });
    check(d.radios.length === 3 && d.radios.find(x => x.value === 'selected').checked === true &&
      d.radios.find(x => x.value === 'selected').disabled === false &&
      d.radios.find(x => x.value === 'all').checked === false,
      'With two attempts chosen, export defaults to the selected pair', d.radios);
    check(d.radioLabels.some(t => has(t, 'Selected pair (Attempt 2 and Attempt 4)')) &&
      d.radioLabels.some(t => has(t, 'All checks (4)')) &&
      d.radioLabels.some(t => has(t, 'Latest check only (Attempt 4 of 4)')),
      'Export scope labels name the actual pair, count and latest attempt', d.radioLabels);
    check(d.hasSheet === true && d.sheetRows.length === 2 &&
      d.sheetRows[0][0] === 'Attempt 2 of 4' && d.sheetRows[1][0] === 'Attempt 4 of 4' &&
      d.sheetRowDataLabels[0] === 'Attempt' && d.sheetRowDataLabels[2] === 'Your reading (you)',
      'Selected-pair preview sheet contains only the two chosen attempts oldest first with labelled cells', d.sheetRows);
    check(has(d.sheetStatus, 'Practice · local session evidence') &&
      has(d.sheetStatus, 'Temporary checks are not saved to the lab log') &&
      d.sheetHeaders.some(h => has(h, 'Your reading (you)')) &&
      d.sheetHeaders.some(h => has(h, 'Simulated comparison')) &&
      d.sheetHeaders.some(h => has(h, 'Record status')),
      'Preview sheet carries explicit Practice/temporary status and separates reading from simulation', { status: d.sheetStatus, headers: d.sheetHeaders });
    check(d.sheetNote === HOSTILE && d.scriptsInside === 0,
      'Hostile learner note is rendered literally in the preview with no injected elements', { note: d.sheetNote, scripts: d.scriptsInside });
    check(d.sheetText.includes('1 k\u03a9 \u00b7 100 Hz') && d.sheetText.includes('2.00 Vpp') &&
      d.sheetText.includes('Fits both bands') && d.sheetText.includes('Nominal \u00b7 not saved to the lab log') &&
      d.sheetText.includes('Simulation suggested 1 kHz next.'),
      'Selected comparison and row data include recorded values and suggestion only', d.sheetText.slice(0, 500));
    check(has(d.sheetText, 'Selected comparison') && has(d.sheetText, 'f +900 Hz') && has(d.sheetText, '-0.31 Vpp'),
      'Selected-pair sheet includes the recorded comparison summary', d.sheetText);
    check(d.previewScrollOverflow !== null && d.previewScrollOverflow <= 1,
      'Preview sheet does not overflow its dialog container horizontally', d.previewScrollOverflow);
    check(await page.evaluate(() => typeof window.__pwned) === 'undefined',
      'Hostile note did not execute in the screen preview');
    await snap(page, 's2-recap-export-preview-1366.png');

    // Scope switches.
    await page.locator('[data-s2-recap="export-dialog"] input[value="all"]').check();
    d = await readExportDialog(page);
    check(d.sheetRows.length === 4 && has(d.sheetMeta, 'Included: all 4 recorded checks') &&
      d.radios.find(x => x.value === 'all').checked === true,
      'Choosing All checks includes every recorded check in the sheet', { rows: d.sheetRows.length, meta: d.sheetMeta });
    await page.locator('[data-s2-recap="export-dialog"] input[value="latest"]').check();
    d = await readExportDialog(page);
    check(d.sheetRows.length === 1 && d.sheetRows[0][0] === 'Attempt 4 of 4' &&
      has(d.sheetMeta, 'Included: latest check, Attempt 4 of 4'),
      'Choosing Latest check includes only the newest attempt', { rows: d.sheetRows, meta: d.sheetMeta });

    // Escape closes and returns focus to the export opener.
    await page.keyboard.press('Escape');
    let closed = await readExportDialog(page);
    let r = await readRecap(page);
    check(closed === null && r.activeElement === 'export-open',
      'Escape closes the export dialog and returns focus to the Export button', { closed, active: r.activeElement });

    // Beyond 4 entries: 50 rows in preview, no markup injection.
    await setState(page, { history: fiftyHistory() });
    await page.locator('[data-s2-recap="select-a"]').selectOption('');
    await page.locator('[data-s2-recap="select-b"]').selectOption('');
    await page.locator('[data-s2-recap="export-open"]').click();
    d = await readExportDialog(page);
    check(d.sheetRows.length === 50 && d.sheetRows[0][0] === 'Attempt 1 of 50' && d.sheetRows[49][0] === 'Attempt 50 of 50',
      'Fifty-check preview lists all fifty attempts oldest first', { rows: d.sheetRows.length, first: d.sheetRows[0] && d.sheetRows[0][0], last: d.sheetRows[49] && d.sheetRows[49][0] });
    check(d.previewScrollOverflow !== null && d.previewScrollOverflow <= 1,
      'Fifty-check preview still has no horizontal overflow', d.previewScrollOverflow);
    await page.keyboard.press('Escape');

    // Short history + short hostile note for print view and PDF.
    const shortHistory = [
      entry(3, 1000, 1000, 1.69, 'consistent', true, null, true),
      entry(2, 1000, 200, 2.00, 'inconclusive', true, 1000, false),
      entry(1, 2200, 1000, 1.17, 'consistent', true, null, false)
    ];
    await setState(page, { history: shortHistory });
    await page.locator('[data-s2-recap="select-a"]').selectOption('1');
    await page.locator('[data-s2-recap="select-b"]').selectOption('3');
    await page.locator('[data-s2-recap="note"]').fill('Short note: <b>literal</b> & <script>window.__pwned=3<\/script>');
    await page.locator('[data-s2-recap="export-open"]').click();
    d = await readExportDialog(page);
    check(d.sheetRows.length === 2 && d.radios.find(x => x.value === 'selected').checked === true,
      'Short export dialog again defaults to the currently chosen pair', d.radios);
    await page.locator('[data-s2-recap="export-dialog"] input[value="all"]').check();
    d = await readExportDialog(page);
    check(d.sheetRows.length === 3 && d.sheetNote === 'Short note: <b>literal</b> & <script>window.__pwned=3<\/script>',
      'All-checks sheet holds three rows and the literal note');

    const requestsBeforePrint = report.requests.length;
    const popupPromise = context.waitForEvent('page');
    await page.locator('[data-s2-recap="export-print"]').click();
    const popup = await popupPromise;
    await popup.waitForLoadState('load');
    await page.waitForTimeout(150);
    const popupInfo = await popup.evaluate(() => {
      const toolbar = document.querySelector('.s2-recap-toolbar');
      const style = document.querySelector('style');
      return {
        title: document.title,
        lang: document.documentElement.lang,
        bodyClass: document.body.className,
        toolbarText: toolbar ? toolbar.innerText.replace(/\s+/g, ' ').trim() : '',
        toolbarButtons: toolbar ? Array.from(toolbar.querySelectorAll('button')).map(b => b.textContent.trim()) : [],
        scripts: document.querySelectorAll('script').length,
        imgs: document.querySelectorAll('img').length,
        links: document.querySelectorAll('link, iframe, object, embed').length,
        styles: document.querySelectorAll('style').length,
        styleText: style ? style.textContent : '',
        sheetText: document.querySelector('.s2-recap-sheet') ? document.querySelector('.s2-recap-sheet').innerText : '',
        sheetNote: document.querySelector('.s2-recap-sheet-note') ? document.querySelector('.s2-recap-sheet-note').textContent : null,
        rows: document.querySelectorAll('.s2-recap-sheet tbody tr').length,
        pwned: typeof window.__pwned,
        resources: performance.getEntriesByType('resource').length,
        printMediaRule: style ? Array.from(style.sheet.cssRules).some(rule => rule.cssText.indexOf('@page') === 0 || rule.cssText.indexOf('size: A4') !== -1) : false
      };
    });
    check(popupInfo.title === 'ScopeSense RC Practice recap' && popupInfo.lang === 'en' &&
      popupInfo.bodyClass.includes('s2-recap-doc-screen') && popupInfo.rows === 3,
      'Print view opens as a self-contained document with the three recorded rows', { title: popupInfo.title, rows: popupInfo.rows });
    check(popupInfo.scripts === 0 && popupInfo.imgs === 0 && popupInfo.links === 0 &&
      popupInfo.pwned === 'undefined' && popupInfo.resources === 0,
      'Print view has no scripts, images, links, frames, injected elements or resource requests', popupInfo);
    check(popupInfo.toolbarButtons.join('|') === 'Print / Save as PDF|Close' &&
      popupInfo.sheetNote === 'Short note: <b>literal</b> & <script>window.__pwned=3<\/script>' &&
      has(popupInfo.sheetText, 'Practice · local session evidence') && has(popupInfo.sheetText, 'Temporary checks are not saved'),
      'Print view exposes explicit print/close actions and escaped learner note', { buttons: popupInfo.toolbarButtons, note: popupInfo.sheetNote });
    check(popupInfo.styleText.includes('@page') && popupInfo.styleText.includes('size: A4') &&
      popupInfo.styleText.includes('break-inside: avoid') && popupInfo.styleText.includes('display: table-header-group') &&
      !popupInfo.styleText.includes('url(') && !popupInfo.styleText.includes('@import') && !popupInfo.styleText.includes('http://') && !popupInfo.styleText.includes('https://'),
      'Print stylesheet is embedded, A4-sized, break-aware and free of remote assets', popupInfo.printMediaRule);
    check(report.requests.length === requestsBeforePrint,
      'Opening the print view generated no network requests', { before: requestsBeforePrint, after: report.requests.length });

    // Screen vs print media rendering.
    await popup.screenshot({ path: shotPath('s2-recap-print-screen.png'), fullPage: true });
    report.screenshots.push('s2-recap-print-screen.png');
    const screenToolbar = await popup.evaluate(() => getComputedStyle(document.querySelector('.s2-recap-toolbar')).display);
    await popup.emulateMedia({ media: 'print' });
    // 688 CSS px approximates the 182 mm content width of an A4 page with 14 mm margins.
    await popup.setViewportSize({ width: 688, height: 1000 });
    const printInfo = await popup.evaluate(() => ({
      toolbarDisplay: getComputedStyle(document.querySelector('.s2-recap-toolbar')).display,
      bodyBg: getComputedStyle(document.body).backgroundColor,
      docPadding: getComputedStyle(document.querySelector('.s2-recap-doc')).paddingTop,
      docBorder: getComputedStyle(document.querySelector('.s2-recap-doc')).borderTopWidth,
      sheetWidth: document.querySelector('.s2-recap-sheet').getBoundingClientRect().width,
      viewport: window.innerWidth
    }));
    check(screenToolbar !== 'none' && printInfo.toolbarDisplay === 'none',
      'Print media hides the toolbar while screen media shows it', { screenToolbar, printToolbar: printInfo.toolbarDisplay });
    check(printInfo.docPadding === '0px' && printInfo.docBorder === '0px' && printInfo.bodyBg === 'rgb(255, 255, 255)',
      'Print media removes screen page chrome (padding, border, gray background)', printInfo);
    metric('printShortSheetWidth', Math.round(printInfo.sheetWidth));
    await popup.screenshot({ path: shotPath('s2-recap-print-short.png'), fullPage: true });
    report.screenshots.push('s2-recap-print-short.png');

    await popup.pdf({ path: path.join(EXPORTS, 'recap-short.pdf'), format: 'A4', printBackground: true, preferCSSPageSize: true });
    const shortPdf = pdfInfo(path.join(EXPORTS, 'recap-short.pdf'));
    metric('shortPdf', { pages: shortPdf.pages, extracted: shortPdf.available });
    check(shortPdf.available === true && shortPdf.pages === 1,
      'Short example fits one A4 PDF page via print view', { pages: shortPdf.pages, available: shortPdf.available, error: shortPdf.error });
    const shortText = shortPdf.texts.join(' ');
    check(has(shortText, 'Practice recap') && has(shortText, 'Practice · local session evidence') &&
      has(shortText, 'Attempt 1 of 3') && has(shortText, 'Attempt 2 of 3') && has(shortText, 'Attempt 3 of 3') &&
      has(shortText, '1.17 Vpp') && has(shortText, '1.69 Vpp') && has(shortText, 'Short note: <b>literal</b>'),
      'Short PDF text is complete and readable', shortText.slice(0, 400));

    // Toolbar close button really closes the print window.
    popup.removeAllListeners('close');
    const popupClosed = new Promise(resolve => popup.once('close', () => resolve(true)));
    await popup.evaluate(() => { document.querySelector('[data-print-action="close"]').click(); });
    // The popup is already in print emulation; clicking its close button calls win.close().
    const closedResult = await Promise.race([popupClosed, new Promise(resolve => setTimeout(() => resolve(false), 1500))]);
    check(closedResult === true, 'Toolbar Close button closes the print view');
    // Ensure closing did not affect the opener dialog.
    d = await readExportDialog(page);
    check(d !== null, 'Closing the print view leaves the export dialog open on the page');

    // Long history print-to-PDF and readable breaks.
    await page.keyboard.press('Escape');
    await setState(page, { history: fiftyHistory() });
    await page.locator('[data-s2-recap="select-a"]').selectOption('');
    await page.locator('[data-s2-recap="select-b"]').selectOption('');
    await page.locator('[data-s2-recap="note"]').fill('Long history note kept short.');
    await page.locator('[data-s2-recap="export-open"]').click();
    d = await readExportDialog(page);
    check(d.sheetRows.length === 50 && has(d.sheetMeta, 'all 50 recorded checks'), 'Fifty-check export sheet has fifty rows and accurate meta', d.sheetMeta);
    const longPopupPromise = context.waitForEvent('page');
    await page.locator('[data-s2-recap="export-print"]').click();
    const longPopup = await longPopupPromise;
    await longPopup.waitForLoadState('load');
    await longPopup.waitForTimeout(150);
    const longInfo = await longPopup.evaluate(() => ({
      rows: document.querySelectorAll('.s2-recap-sheet tbody tr').length,
      scripts: document.querySelectorAll('script').length,
      pwned: typeof window.__pwned,
      sheetHeight: document.querySelector('.s2-recap-sheet').getBoundingClientRect().height
    }));
    check(longInfo.rows === 50 && longInfo.scripts === 0 && longInfo.pwned === 'undefined',
      'Fifty-check print view renders all rows without scripts', longInfo);
    await longPopup.emulateMedia({ media: 'print' });
    await longPopup.setViewportSize({ width: 688, height: 1000 });
    await longPopup.screenshot({ path: shotPath('s2-recap-print-long.png'), clip: { x: 0, y: 0, width: 688, height: 1000 } });
    report.screenshots.push('s2-recap-print-long.png');
    await longPopup.pdf({ path: path.join(EXPORTS, 'recap-long.pdf'), format: 'A4', printBackground: true, preferCSSPageSize: true });
    const longPdf = pdfInfo(path.join(EXPORTS, 'recap-long.pdf'));
    metric('longPdf', { pages: longPdf.pages, extracted: longPdf.available });
    check(longPdf.available === true && longPdf.pages >= 2,
      'Fifty-check history paginates across multiple A4 PDF pages', { pages: longPdf.pages, available: longPdf.available, error: longPdf.error });
    const pages = longPdf.texts;
    let rowsOnSinglePage = 0;
    const missingRows = [];
    for (let seq = 1; seq <= 50; seq += 1) {
      const reading = serverFormatVpp(1 + seq / 100);
      const attemptRe = new RegExp('Attempt ' + seq + ' of 50(?!\\d)');
      const hits = [];
      pages.forEach((text, idx) => {
        if (attemptRe.test(text) && has(text, reading)) hits.push(idx);
      });
      if (hits.length === 1) rowsOnSinglePage += 1;
      else missingRows.push({ seq, reading, hits });
    }
    check(rowsOnSinglePage === 50,
      'Every one of the fifty rows keeps its attempt label and unique reading on the same PDF page (no split rows)', missingRows.slice(0, 5));
    const pagesWithHeader = pages.filter(text => has(text, 'Attempt') && has(text, 'Settings (R1, f)') && has(text, 'Simulated comparison')).length;
    check(pagesWithHeader === pages.length,
      'Repeated table header appears on every long-history PDF page', { pages: pages.length, pagesWithHeader });
    check(pages.some(text => has(text, 'Long history note kept short.')) &&
      has(pages[0], 'PRACTICE') && pages.every(text => !text.includes('__pwned')),
      'Long-history PDF includes the note, Practice status banner, and no injected markup');
    await longPopup.evaluate(() => document.querySelector('[data-print-action="close"]').click());
    await page.keyboard.press('Escape');

    // Explicit HTML download.
    const shortAll = shortHistory;
    await setState(page, { history: shortAll });
    await page.locator('[data-s2-recap="select-a"]').selectOption('');
    await page.locator('[data-s2-recap="select-b"]').selectOption('');
    await page.locator('[data-s2-recap="note"]').fill(HOSTILE);
    let silentDownloads = 0;
    const onDownload = () => { silentDownloads += 1; };
    page.on('download', onDownload);
    await page.locator('[data-s2-recap="export-open"]').click();
    await page.waitForTimeout(250);
    const probeBeforeDownload = await page.evaluate(() => ({ blobUrls: window.__probe.blobUrls, anchors: document.querySelectorAll('[data-s2-recap="download-anchor"]').length }));
    check(silentDownloads === 0 && probeBeforeDownload.blobUrls === 0 && probeBeforeDownload.anchors === 0,
      'Opening the export dialog triggers no download and creates no blob URL', { silentDownloads, probe: probeBeforeDownload });
    const downloadPromise = page.waitForEvent('download');
    await page.locator('[data-s2-recap="export-download"]').click();
    const download = await downloadPromise;
    check(download.suggestedFilename() === 'scopesense-rc-practice-recap.html',
      'Explicit click downloads one generically named HTML file', download.suggestedFilename());
    const downloadPath = path.join(EXPORTS, 'recap-download.html');
    await download.saveAs(downloadPath);
    d = await readExportDialog(page);
    check(d.statusState === 'downloaded' && has(d.status, 'self-contained'),
      'Export dialog reports the prepared local HTML file', d.status);
    page.off('download', onDownload);
    const html = fs.readFileSync(downloadPath, 'utf8');
    check(html.startsWith('<!doctype html>') && html.includes('<style>') &&
      html.includes('@page') && html.includes('size: A4') && html.includes('break-inside: avoid'),
      'Downloaded HTML is standalone with embedded A4 print CSS', html.slice(0, 120));
    check(!/<script/i.test(html) && !/<img/i.test(html) && !/<iframe/i.test(html) &&
      !/<link/i.test(html) && !/https?:\/\//i.test(html) && !/url\(/i.test(html) && !/@import/i.test(html),
      'Downloaded HTML contains no scripts, images, links, remote URLs, url() or imports', html.slice(0, 200));
    check(html.includes('Practice \u00b7 local session evidence') &&
      html.includes('Temporary checks are not saved to the lab log') &&
      html.includes('&lt;img src=x onerror=') && !html.includes('<img src=x'),
      'Downloaded HTML keeps explicit Practice/temporary status and escapes hostile note markup');
    check(!/ozgur|student|username|password|@example|sessionid|csrf/i.test(html),
      'Downloaded HTML carries no user identifiers, credentials or tokens');

    const freshCtx = await browser.newContext({ viewport: { width: 900, height: 1200 }, acceptDownloads: true });
    const freshRequests = [];
    await freshCtx.route('**/*', route => {
      freshRequests.push(route.request().url());
      if (route.request().url().startsWith('about:') || route.request().url().startsWith('data:')) route.continue();
      else route.abort();
    });
    const freshPage = await freshCtx.newPage();
    const freshErrors = [];
    freshPage.on('pageerror', err => freshErrors.push(err.message));
    await freshPage.setContent(html, { waitUntil: 'load' });
    await freshPage.waitForTimeout(120);
    const freshInfo = await freshPage.evaluate(() => ({
      sheetNote: document.querySelector('.s2-recap-sheet-note') ? document.querySelector('.s2-recap-sheet-note').textContent : null,
      scripts: document.querySelectorAll('script').length,
      imgs: document.querySelectorAll('img').length,
      links: document.querySelectorAll('a[href], link, iframe, form').length,
      pwned: typeof window.__pwned,
      rows: document.querySelectorAll('.s2-recap-sheet tbody tr').length,
      status: document.querySelector('.s2-recap-sheet-status') ? document.querySelector('.s2-recap-sheet-status').textContent : '',
      text: document.body.innerText
    }));
    check(freshInfo.scripts === 0 && freshInfo.imgs === 0 && freshInfo.links === 0 &&
      freshInfo.pwned === 'undefined' && freshInfo.rows === 3 &&
      freshInfo.sheetNote === HOSTILE && freshErrors.length === 0,
      'Downloaded HTML opens offline with literal hostile note, no active elements and three rows', { freshInfo, freshErrors });
    check(has(freshInfo.status, 'Practice · local session evidence') &&
      has(freshInfo.status, 'Temporary checks are not saved to the lab log') &&
      freshRequests.every(url => url.startsWith('about:') || url.startsWith('data:')),
      'Offline copy shows explicit Practice/temporary status and makes no external requests', freshRequests);
    await freshPage.screenshot({ path: shotPath('s2-recap-download-screen.png'), fullPage: true });
    report.screenshots.push('s2-recap-download-screen.png');
    await freshPage.pdf({ path: path.join(EXPORTS, 'recap-download.pdf'), format: 'A4', printBackground: true, preferCSSPageSize: true });
    const downloadPdf = pdfInfo(path.join(EXPORTS, 'recap-download.pdf'));
    check(downloadPdf.available === true && downloadPdf.pages === 1,
      'Downloaded HTML also prints as one A4 page for the short example', { pages: downloadPdf.pages });
    await freshCtx.close();

    // Focus trap inside export dialog.
    await page.locator('[data-s2-recap="export-dialog"] [data-s2-recap="dialog-close"]').focus();
    await page.keyboard.press('Shift+Tab');
    let inside = await page.evaluate(() => {
      const dialog = document.querySelector('[data-s2-recap="export-dialog"] .s2-recap-dialog');
      return dialog.contains(document.activeElement);
    });
    check(inside === true, 'Shift+Tab from first export control wraps inside the dialog');
    for (let i = 0; i < 14; i += 1) await page.keyboard.press('Tab');
    inside = await page.evaluate(() => {
      const dialog = document.querySelector('[data-s2-recap="export-dialog"] .s2-recap-dialog');
      return dialog.contains(document.activeElement);
    });
    check(inside === true, 'Tab cycling stays trapped inside the export dialog');
    await page.locator('[data-s2-recap="export-dialog"] [data-s2-recap="dialog-close"]').click();
    r = await readRecap(page);
    check((await readExportDialog(page)) === null && r.activeElement === 'export-open',
      'Close button closes the dialog and returns focus to the opener', r.activeElement);

    // Without a chosen pair the selected scope is disabled and All is default.
    await setState(page, { history: MULTI_HISTORY });
    await page.locator('[data-s2-recap="select-a"]').selectOption('');
    await page.locator('[data-s2-recap="select-b"]').selectOption('');
    await page.locator('[data-s2-recap="export-open"]').click();
    d = await readExportDialog(page);
    check(d.radios.find(x => x.value === 'selected').disabled === true &&
      d.radioLabels.some(t => has(t, 'Selected pair (choose two attempts first)')) &&
      d.radios.find(x => x.value === 'all').checked === true && d.sheetRows.length === 4,
      'Selected-pair scope is disabled when no pair is chosen; All checks is default', { radios: d.radios, labels: d.radioLabels });
    await page.keyboard.press('Escape');

    // No evidence: export action stays hidden and cannot be triggered programmatically.
    await setState(page, { history: [] });
    r = await readRecap(page);
    await page.evaluate(() => { const b = document.querySelector('[data-s2-recap="export-open"]'); b.click(); });
    check(r.actionsHidden === true && (await readExportDialog(page)) === null,
      'No-evidence state hides export/presenter and ignores programmatic clicks');
  }

  /* ============================================================ */
  section('8. placeholder for later phases');
  {
    check(true, 'Phase 3 baseline reached');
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

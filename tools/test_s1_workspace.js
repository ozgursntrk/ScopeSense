'use strict';

/*
 * ScopeSense • Sprint 1, branch 02 workspace checks.
 *
 * Exercises lab/static/rc_workspace.js and rc_workspace.css through:
 *   - tmp/preview.html (fixture.js six ngspice cases + the test-only instrument double), and
 *   - a local in-page harness that replaces the transport and instrument with
 *     recording doubles for race, save, dispose, refusal and focus checks.
 *
 * Everything here is mocked/local. It is not a live backend or 03 instrument test.
 * Run from the worktree after `. .\tmp\env.ps1`:
 *   node tools/test_s1_workspace.js
 * Requires the provided local Chrome and a resolvable `playwright` (via NODE_PATH).
 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const ROOT = path.resolve(__dirname, '..');
const PREVIEW_URL = pathToFileURL(path.join(ROOT, 'tmp', 'preview.html')).href;
const SHOTS_DIR = path.join(ROOT, 'tmp', 'shots');
const EVIDENCE_PATH = path.join(SHOTS_DIR, 's1-02-evidence.json');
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
  throw new Error('No local Chrome/Edge executable found. Set CHROME or run through tmp/env.ps1.');
}

const CHROME = findChrome();
const evidence = { started: new Date().toISOString(), viewports: {}, motion: {}, reducedMotion: {}, contrast: {}, layout: {}, tests: [] };
let passed = 0;
let failed = 0;
const failures = [];

async function test(name, fn) {
  try {
    await fn();
    passed += 1;
    evidence.tests.push({ name, status: 'pass' });
    console.log(`ok ${passed + failed - 1} - ${name}`);
  } catch (error) {
    failed += 1;
    failures.push({ name, error });
    evidence.tests.push({ name, status: 'fail', error: String(error && error.message || error) });
    console.error(`FAIL - ${name}\n  ${error && error.stack ? error.stack.split('\n').slice(0, 8).join('\n  ') : error}`);
  }
}

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function openRig(browser, options = {}) {
  const context = await browser.newContext({
    viewport: { width: options.width || 1366, height: options.height || 768 },
    reducedMotion: options.reducedMotion || 'no-preference'
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(PREVIEW_URL);
  await page.waitForSelector('[data-s1="workspace"]');
  await page.waitForFunction(() => {
    const el = document.querySelector('.s1w-instrument');
    return !!el && el.dataset.state === 'ready';
  });
  return { context, page, errors };
}

async function closeRig(rig) {
  await rig.context.close();
}

async function installHarness(page) {
  const unmountButton = page.locator('#testButtons button', { hasText: 'Unmount' });
  if (await unmountButton.count()) {
    await unmountButton.click();
  }
  await page.waitForFunction(() => !document.querySelector('.s1w'));
  await page.evaluate(() => {
    window.__s1 = {
      calls: [],
      saves: [],
      home: 0,
      classic: [],
      previewDelays: [],
      checkDelays: [],
      previewFails: [],
      checkFails: [],
      saveDelays: [],
      saveFailures: 0,
      fixture: structuredClone(window.S1_FIXTURE),
      instrument: { mounts: 0, updates: [], destroys: 0, onProbe: null, mountedOpt: null, throwMount: false, failUpdate: false }
    };

    window.__s1.installInstrument = function () {
      window.ScopeInstruments = {
        mount(host, opt) {
          const st = window.__s1.instrument;
          st.mounts += 1;
          if (st.throwMount) throw new Error('Test instrument mount failed.');
          const paint = o => {
            host.replaceChildren();
            const wrap = document.createElement('div');
            wrap.className = 'test-instrument';
            wrap.textContent = 'Test instrument · ' + o.probe + ' · ' + o.snapshot.resistance_ohm + ' Ω · ' + o.snapshot.frequency_hz + ' Hz';
            host.appendChild(wrap);
            for (const node of ['in', 'out']) {
              const button = document.createElement('button');
              button.type = 'button';
              button.dataset.probe = node;
              button.textContent = node.toUpperCase();
              button.addEventListener('click', () => {
                if (typeof st.onProbe === 'function') st.onProbe(node);
              });
              host.appendChild(button);
            }
          };
          paint(opt);
          st.onProbe = opt.onProbe;
          st.mountedOpt = { probe: opt.probe, snapshot: opt.snapshot };
          return {
            update(o) {
              if (st.failUpdate) throw new Error('Test instrument update failed.');
              st.updates.push({ probe: o.probe, snapshot: o.snapshot });
              paint(o);
            },
            destroy() {
              st.destroys += 1;
              host.replaceChildren();
            }
          };
        }
      };
    };
    window.__s1.installInstrument();

    window.__s1.api = async function (route, body) {
      const st = window.__s1;
      const f = st.fixture;
      const rec = { route, body: body == null ? body : JSON.parse(JSON.stringify(body)), t: performance.now() };
      st.calls.push(rec);
      const isMeasure = route === 'labs/' + f.detail.id + '/measure';
      const isPreviewRoute = route === 'labs/' + f.detail.id + '/rc-preview';
      const isCheck = isPreviewRoute && body && body.reading_vpp != null;
      const isPreview = isPreviewRoute && body && body.reading_vpp == null;
      let delay = 0;
      let fail = null;
      if (isPreview) {
        if (st.previewDelays.length) delay = st.previewDelays.shift() || 0;
        if (st.previewFails.length) fail = st.previewFails.shift();
      }
      if (isCheck) {
        if (st.checkDelays.length) delay = st.checkDelays.shift() || 0;
        if (st.checkFails.length) fail = st.checkFails.shift();
      }
      if (isMeasure) {
        if (st.saveDelays.length) delay = st.saveDelays.shift() || 0;
        if (st.saveFailures > 0) {
          st.saveFailures -= 1;
          fail = 'Test save error. Please retry.';
        }
      }
      if (delay) await new Promise(resolve => setTimeout(resolve, delay));
      if (fail) throw new Error(fail);
      if (isMeasure) {
        st.saves.push(rec.body);
        return { status: 'inside', value: body.value, error: 0, advice: [] };
      }
      if (isPreviewRoute) {
        let s = f.samples[body.resistance_ohm + '-' + body.frequency_hz];
        if (s) {
          s = structuredClone(s);
        } else if (isPreview) {
          // Local-only echo snapshot for debounce/settle checks; checks still require a sample.
          s = structuredClone(f.samples['1000-1000']);
          s.resistance_ohm = body.resistance_ohm;
          s.frequency_hz = body.frequency_hz;
          s.reading_vpp = null;
          s.verdict = 'preview';
          s.suggested_hz = null;
        } else {
          throw new Error('No local sample for ' + body.resistance_ohm + '-' + body.frequency_hz);
        }
        const v = body.reading_vpp;
        if (v != null) {
          s.reading_vpp = v;
          const fits = band => v >= band[0] && v <= band[1];
          s.verdict = fits(s.input_band) ? (fits(s.output_band) ? 'inconclusive' : 'possible_input') : (fits(s.output_band) ? 'consistent' : 'mismatch');
        }
        return s;
      }
      throw new Error('Unexpected mock route: ' + route);
    };

    window.__s1.resetLog = function () {
      const st = window.__s1;
      st.calls = [];
      st.saves = [];
      st.home = 0;
      st.classic = [];
      st.previewDelays = [];
      st.checkDelays = [];
      st.previewFails = [];
      st.checkFails = [];
      st.saveDelays = [];
      st.saveFailures = 0;
    };

    window.__s1.resetInstrument = function () {
      const st = window.__s1.instrument;
      st.mounts = 0;
      st.updates = [];
      st.destroys = 0;
      st.onProbe = null;
      st.mountedOpt = null;
      st.throwMount = false;
      st.failUpdate = false;
    };

    window.__s1.mount = function (detailOverride) {
      const f = window.__s1.fixture;
      window.__s1.home = 0;
      window.__s1.classic = [];
      const dispose = window.ScopeRC.mount(document.getElementById('main'), {
        detail: detailOverride || structuredClone(f.detail),
        api: window.__s1.api,
        onHome: () => { window.__s1.home += 1; },
        onClassic: tab => { window.__s1.classic.push(tab == null ? 0 : tab); }
      });
      window.__s1.dispose = dispose;
      return typeof dispose;
    };

    window.__s1.unmount = function () {
      if (window.__s1.dispose) {
        window.__s1.dispose();
        window.__s1.dispose = null;
      }
    };
  });
}

async function mountCustom(page, detailOverride) {
  const disposeType = await page.evaluate(detail => window.__s1.mount(detail || null), detailOverride || null);
  assert.equal(disposeType, 'function', 'mount must synchronously return a release function');
  await page.waitForSelector('.s1w-instrument[data-state="ready"]');
}

async function unmountCustom(page) {
  await page.evaluate(() => window.__s1.unmount());
}

async function setReading(page, value) {
  await page.fill('[data-s1="reading"]', String(value));
}

async function pressCheck(page) {
  await page.click('[data-s1="check"]');
}

async function waitForVerdict(page, verdict, timeout = 3000) {
  await page.waitForFunction(
    expected => {
      const el = document.querySelector('[data-s1="result"]');
      return !!el && el.getAttribute('data-verdict') === expected;
    },
    verdict,
    { timeout }
  );
}

async function fillAndCheck(page, reading) {
  await setReading(page, reading);
  await pressCheck(page);
}

async function pageFacts(page) {
  return page.evaluate(() => {
    const q = selector => document.querySelector(selector);
    const feedback = q('[data-s1="result"]');
    const check = q('[data-s1="check"]');
    const next = q('[data-s1="next-measurement"]');
    return {
      verdictAttr: feedback ? feedback.getAttribute('data-verdict') : null,
      tone: feedback ? feedback.getAttribute('data-tone') : null,
      title: q('.s1w-feedback-title') ? q('.s1w-feedback-title').textContent : '',
      body: q('.s1w-feedback-body') ? q('.s1w-feedback-body').textContent : '',
      action: q('.s1w-feedback-action') ? q('.s1w-feedback-action').textContent : null,
      actionHook: q('.s1w-feedback-action') ? q('.s1w-feedback-action').dataset.s1 : null,
      checkText: check ? check.textContent : '',
      checkClasses: check ? check.className : '',
      checkBg: check ? getComputedStyle(check).backgroundColor : '',
      nextBg: next ? getComputedStyle(next).backgroundColor : '',
      r: q('[data-s1="r"]') ? q('[data-s1="r"]').value : null,
      hz: q('[data-s1="hz"]') ? q('[data-s1="hz"]').value : null,
      reading: q('[data-s1="reading"]') ? q('[data-s1="reading"]').value : null,
      cutoff: q('[data-s1="cutoff"]') ? q('[data-s1="cutoff"]').textContent : null,
      instrumentState: q('.s1w-instrument') ? q('.s1w-instrument').dataset.state : null,
      saveVisible: !!q('[data-s1="save"]'),
      saveDisabled: q('[data-s1="save"]') ? q('[data-s1="save"]').getAttribute('aria-disabled') : null,
      nextFrequency: q('[data-s1="next-frequency"]') ? q('[data-s1="next-frequency"]').textContent : null,
      presetPressed: [...document.querySelectorAll('[data-s1="preset"]')].filter(b => b.getAttribute('aria-pressed') === 'true').map(b => Number(b.dataset.hz)),
      history: [...document.querySelectorAll('.s1w-history-row')].map(row => ({
        r: row.querySelector('.s1w-history-cond').textContent,
        value: row.querySelector('.s1w-history-val').textContent,
        verdict: row.querySelector('.s1w-history-verdict').textContent,
        tags: row.querySelector('.s1w-history-tags').textContent
      })),
      feedbackHeight: feedback ? feedback.getBoundingClientRect().height : 0,
      checkRect: check ? check.getBoundingClientRect().toJSON() : null,
      chartLabel: q('.s1w-bands svg') ? q('.s1w-bands svg').getAttribute('aria-label') : null,
      active: document.activeElement ? {
        tag: document.activeElement.tagName,
        hook: document.activeElement.dataset ? (document.activeElement.dataset.s1 || null) : null,
        id: document.activeElement.id || null
      } : null
    };
  });
}

async function callSummary(page) {
  return page.evaluate(() => ({
    calls: window.__s1.calls.map(c => ({ route: c.route, body: c.body })),
    saves: window.__s1.saves.slice(),
    home: window.__s1.home,
    classic: window.__s1.classic.slice(),
    instrument: {
      mounts: window.__s1.instrument.mounts,
      destroys: window.__s1.instrument.destroys,
      updates: window.__s1.instrument.updates.map(u => ({ probe: u.probe, resistance: u.snapshot.resistance_ohm, frequency: u.snapshot.frequency_hz })),
      lastUpdate: window.__s1.instrument.updates.length ? {
        probe: window.__s1.instrument.updates[window.__s1.instrument.updates.length - 1].probe,
        resistance: window.__s1.instrument.updates[window.__s1.instrument.updates.length - 1].snapshot.resistance_ohm,
        frequency: window.__s1.instrument.updates[window.__s1.instrument.updates.length - 1].snapshot.frequency_hz
      } : null,
      mountedOpt: window.__s1.instrument.mountedOpt ? {
        probe: window.__s1.instrument.mountedOpt.probe,
        resistance: window.__s1.instrument.mountedOpt.snapshot.resistance_ohm,
        frequency: window.__s1.instrument.mountedOpt.snapshot.frequency_hz
      } : null
    }
  }));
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
      offenders: offenders.slice(0, 8)
    };
  });
}

async function shot(page, name, fullPage = true) {
  const target = path.join(SHOTS_DIR, `s1-02-${name}.png`);
  await page.screenshot({ path: target, fullPage });
  return path.relative(ROOT, target).replace(/\\/g, '/');
}

function contrastRatio(hexA, hexB) {
  const lum = hex => {
    const value = hex.replace('#', '');
    const channels = [0, 2, 4].map(i => parseInt(value.slice(i, i + 2), 16) / 255).map(v => (v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4)));
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
  };
  const a = lum(hexA);
  const b = lum(hexB);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });

  /* ------------------------------------------------------------------ */
  /* Preview rig: defaults, six case flow, history, bands, reset          */
  /* ------------------------------------------------------------------ */

  await test('preview rig: default nominal state and mount hooks', async () => {
    const rig = await openRig(browser);
    const { page, errors } = rig;
    try {
      const f = await pageFacts(page);
      assert.equal(f.r, '1000');
      assert.equal(f.hz, '1000');
      assert.equal(f.reading, '');
      assert.equal(f.verdictAttr, 'preview');
      assert.equal(f.instrumentState, 'ready');
      assert.equal(f.cutoff, '1.59 kHz');
      assert.deepEqual(f.presetPressed, [1000]);
      assert.equal(f.saveVisible, false);
      assert.match(f.title, /Check your measurement/i);
      assert.ok(!/\b1\.69\b/.test(f.title + ' ' + f.body), 'feedback must not reveal the expected reading before Check');
      for (const hook of ['workspace', 'instruments', 'r', 'hz', 'reading', 'check', 'reset', 'classic', 'home-link', 'result']) {
        assert.ok(await page.locator(`[data-s1="${hook}"]`).count(), `missing hook ${hook}`);
      }
      const title = await page.textContent('[data-s1="title"]');
      assert.equal(title, 'RC low-pass filter');
      const text = await page.textContent('.s1w');
      assert.match(text, /Measurement point/i);
      assert.match(text, /OUT · across C1 to ground/);
      assert.match(text, /Practice experiment/);
      const titleCount = await page.locator('h1').count();
      assert.equal(titleCount, 1);
      assert.equal(errors.length, 0, 'page errors: ' + errors.join('; '));
      await shot(page, '1366-preview');
    } finally {
      await closeRig(rig);
    }
  });

  await test('preview rig: 100 Hz ambiguity -> Try 1 kHz -> IN -> OUT -> Save', async () => {
    const rig = await openRig(browser);
    const { page, errors } = rig;
    try {
      await page.click('[data-s1="preset"][data-hz="100"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      let f = await pageFacts(page);
      assert.equal(f.hz, '100');
      assert.equal(f.reading, '');
      assert.deepEqual(f.presetPressed, [100]);
      await fillAndCheck(page, '2.00');
      await waitForVerdict(page, 'inconclusive');
      f = await pageFacts(page);
      assert.match(f.title, /Fits both IN and OUT/);
      assert.equal(f.tone, 'warn');
      assert.equal(f.actionHook, 'next-frequency');
      assert.equal(f.action, 'Try 1 kHz');
      assert.equal(f.saveVisible, false);
      assert.equal(f.history.length, 1);
      assert.match(f.history[0].tags, /Temporary/);
      assert.ok(f.chartLabel && /IN 1\.90 to 2\.10 Vpp/.test(f.chartLabel) && /OUT 1\.90 to 2\.10 Vpp/.test(f.chartLabel) && /overlap/i.test(f.chartLabel));
      assert.equal(errors.length, 0);
      await shot(page, '1366-ambiguous');

      await page.click('[data-s1="next-frequency"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      await page.waitForFunction(() => document.querySelector('[data-s1="result"]').getAttribute('data-verdict') === 'preview');
      f = await pageFacts(page);
      assert.equal(f.hz, '1000');
      assert.equal(f.reading, '2.00', 'reading is preserved when trying the suggested frequency');
      assert.deepEqual(f.presetPressed, [1000]);
      assert.equal(f.saveVisible, false);
      assert.equal(f.active.hook, 'preset', 'focus moves to the matching 1 kHz preset after Try 1 kHz');
      assert.equal(await page.locator('[data-s1="preset"][data-hz="1000"]').getAttribute('aria-pressed'), 'true');

      await pressCheck(page);
      await waitForVerdict(page, 'possible_input');
      f = await pageFacts(page);
      assert.match(f.title, /Closer to the IN range/);
      assert.equal(f.action, 'Measure again');
      assert.equal(f.actionHook, 'remeasure');
      assert.equal(f.saveVisible, false);
      assert.equal(f.history.length, 2);
      assert.match(f.history[0].tags, /Nominal · Not saved/);
      assert.match(f.history[1].tags, /Temporary · not saved/);

      await fillAndCheck(page, '1.69');
      await waitForVerdict(page, 'consistent');
      f = await pageFacts(page);
      assert.match(f.title, /Consistent with OUT/);
      assert.equal(f.tone, 'ok');
      assert.equal(f.action, 'Save reading');
      assert.equal(f.actionHook, 'save');
      assert.ok(f.chartLabel.includes('Your reading 1.69 Vpp'));
      assert.equal(f.history.length, 3);
      assert.ok(f.checkClasses.includes('s1w-btn--secondary'), 'Check yields to Save as the single primary action');
      assert.ok(await page.locator('[data-s1="save"]').count() === 1);

      await page.click('[data-s1="save"]');
      await page.waitForFunction(() => /Saved 1\.69 Vpp/.test(document.querySelector('.s1w-feedback-body') ? document.querySelector('.s1w-feedback-body').textContent : ''));
      f = await pageFacts(page);
      assert.equal(f.saveVisible, false);
      assert.equal(f.action, null);
      assert.match(f.body, /Saved 1\.69 Vpp to the lab measurement log/);
      assert.match(f.history[0].tags, /Nominal · Saved/);
      assert.match(await page.textContent('#testLogs'), /Mock save called · idx 0/);
      assert.equal(f.active.hook, 'next-measurement', 'focus moves to the next primary action after a successful save');
      assert.ok(f.nextBg.includes('32, 33, 36'), 'Next measurement becomes the primary action after saving');
      await shot(page, '1366-saved');
      assert.equal(errors.length, 0);
    } finally {
      await closeRig(rig);
    }
  });

  await test('preview rig: mismatch, bad/blank input, and non-nominal temporary check', async () => {
    const rig = await openRig(browser);
    const { page, errors } = rig;
    try {
      await fillAndCheck(page, '0.50');
      await waitForVerdict(page, 'mismatch');
      let f = await pageFacts(page);
      assert.match(f.title, /Outside both ranges/);
      assert.equal(f.actionHook, 'remeasure');
      assert.ok(f.chartLabel && f.chartLabel.includes('Your reading 0.50 Vpp'));
      assert.equal(f.saveVisible, false);
      await shot(page, '1366-mismatch');

      // Remeasure clears the reading and clears the verdict.
      await page.click('[data-s1="remeasure"]');
      f = await pageFacts(page);
      assert.equal(f.reading, '');
      assert.equal(f.verdictAttr, null);
      assert.match(f.title, /Check your measurement/);
      assert.equal(f.active.hook, 'reading');

      // Bad and blank input must not call the API or create history.
      await setReading(page, '');
      await pressCheck(page);
      await page.waitForFunction(() => /Reading not checked/.test(document.querySelector('.s1w-feedback-title').textContent));
      f = await pageFacts(page);
      assert.equal(f.verdictAttr, null);
      assert.equal(f.saveVisible, false);
      assert.equal(f.history.length, 1, 'invalid input adds no history');
      assert.equal(await page.getAttribute('[data-s1="reading"]', 'aria-invalid'), 'true');
      assert.match(await page.textContent('.s1w-entry-msg'), /Enter your measured OUT voltage/);
      assert.equal(f.active.hook, 'reading', 'invalid submit focuses the reading input');

      await page.fill('[data-s1="reading"]', '150');
      await pressCheck(page);
      await page.waitForFunction(() => /0 to 100 Vpp/.test(document.querySelector('.s1w-entry-msg').textContent));
      f = await pageFacts(page);
      assert.equal(f.verdictAttr, null);
      assert.equal(f.history.length, 1);
      assert.match(await page.textContent('.s1w-entry-msg'), /0 to 100 Vpp/);

      // Non-nominal setting with a consistent reading stays temporary and cannot save.
      await page.fill('[data-s1="r"]', '2200');
      await page.press('[data-s1="r"]', 'Enter');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      await setReading(page, '1.17');
      await pressCheck(page);
      await waitForVerdict(page, 'consistent');
      f = await pageFacts(page);
      assert.equal(f.saveVisible, false);
      assert.match(f.body, /Temporary setting/);
      assert.equal(f.actionHook, 'reset-nominal');
      assert.match(f.history[0].tags, /Temporary · not saved/);
      await page.click('[data-s1="reset-nominal"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      f = await pageFacts(page);
      assert.equal(f.r, '1000');
      assert.equal(f.hz, '1000');
      assert.equal(f.reading, '');
      assert.equal(f.history.length, 2, 'reset keeps local history');
      assert.equal(f.active.hook, 'reading');
      assert.equal(errors.length, 0);
    } finally {
      await closeRig(rig);
    }
  });

  await test('preview rig: continuous range samples 1370 ohm / 1450 Hz and 4700 ohm / 200 Hz', async () => {
    const rig = await openRig(browser);
    const { page } = rig;
    try {
      await page.fill('[data-s1="r"]', '1370');
      await page.press('[data-s1="r"]', 'Enter');
      await page.fill('[data-s1="hz"]', '1450');
      await page.press('[data-s1="hz"]', 'Enter');
      await page.waitForFunction(() => document.querySelector('[data-s1="cutoff"]').textContent === '1.16 kHz'
        && document.querySelector('.s1w-instrument').dataset.state === 'ready');
      let f = await pageFacts(page);
      assert.equal(f.r, '1370');
      assert.equal(f.hz, '1450');
      assert.equal(f.cutoff, '1.16 kHz');
      await fillAndCheck(page, '1.25');
      await waitForVerdict(page, 'consistent');
      f = await pageFacts(page);
      assert.match(f.body, /At 1\.37 kΩ and 1\.45 kHz/);
      assert.equal(f.saveVisible, false);

      await page.fill('[data-s1="r"]', '4700');
      await page.press('[data-s1="r"]', 'Enter');
      await page.fill('[data-s1="hz"]', '200');
      await page.press('[data-s1="hz"]', 'Enter');
      await page.waitForFunction(() => document.querySelector('[data-s1="cutoff"]').textContent === '338.63 Hz'
        && document.querySelector('.s1w-instrument').dataset.state === 'ready');
      await fillAndCheck(page, '1.72');
      await waitForVerdict(page, 'consistent');
      f = await pageFacts(page);
      assert.match(f.body, /At 4\.7 kΩ and 200 Hz/);
      assert.equal(f.saveVisible, false);
    } finally {
      await closeRig(rig);
    }
  });

  await test('preview rig: preview error and retry, reset button, classic links and home', async () => {
    const rig = await openRig(browser);
    const { page, errors } = rig;
    try {
      // Next reply fails -> preview error placeholder with retry.
      await page.click('#testButtons button:has-text("Next reply fails")');
      await page.click('[data-s1="preset"][data-hz="200"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'error');
      let f = await pageFacts(page);
      assert.equal(f.instrumentState, 'error');
      assert.equal(f.cutoff, '—', 'stale cutoff is not shown after a failed preview');
      assert.equal(await page.textContent('.s1w-state-title'), 'Preview unavailable');
      assert.match(await page.textContent('.s1w-state-body'), /Forced local test error/);
      assert.equal(await page.isVisible('[data-s1="instrument-retry"]'), true);
      await shot(page, '1366-preview-error');
      await page.click('[data-s1="instrument-retry"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      f = await pageFacts(page);
      assert.equal(f.cutoff, '1.59 kHz');
      assert.equal(f.hz, '200');

      // Reset restores 1000/1000 and clears reading/verdict.
      await fillAndCheck(page, '1.98');
      await waitForVerdict(page, 'inconclusive');
      await page.click('[data-s1="reset"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      f = await pageFacts(page);
      assert.equal(f.r, '1000');
      assert.equal(f.hz, '1000');
      assert.equal(f.reading, '');
      assert.equal(f.verdictAttr, 'preview');
      assert.equal(f.saveVisible, false);
      assert.equal(f.history.length, 1, 'reset keeps the local history');
      assert.equal(await page.locator('[data-s1="classic"]').count(), 1);

      await page.click('[data-s1="classic"]');
      assert.match(await page.textContent('#testLogs'), /Classic tab 0/);
      for (const [label, tab] of [['Pre-lab', 1], ['Scope', 2], ['Assistant', 4], ['Report', 5]]) {
        await page.getByRole('button', { name: label, exact: true }).click();
        assert.match(await page.textContent('#testLogs'), new RegExp('Classic tab ' + tab));
      }
      await page.getByRole('button', { name: 'Next measurement', exact: true }).click();
      assert.match(await page.textContent('#testLogs'), /Classic tab 0/);
      await page.click('[data-s1="home-link"]');
      assert.match(await page.textContent('#testLogs'), /Home requested/);
      assert.equal(errors.length, 0);
    } finally {
      await closeRig(rig);
    }
  });

  /* ------------------------------------------------------------------ */
  /* Custom harness: contract, races, save lifecycle, refusal            */
  /* ------------------------------------------------------------------ */

  await test('contract: mount/update/destroy, request body shape, probe highlight only', async () => {
    const rig = await openRig(browser);
    const { page, errors } = rig;
    try {
      await installHarness(page);
      await mountCustom(page);
      let c = await callSummary(page);
      assert.equal(c.calls.length, 1);
      assert.deepEqual(c.calls[0], {
        route: 'labs/1/rc-preview',
        body: { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null }
      });
      assert.equal(c.instrument.mounts, 1);
      assert.deepEqual(c.instrument.mountedOpt, { probe: 'out', resistance: 1000, frequency: 1000 });
      assert.equal(c.instrument.destroys, 0);
      assert.equal(c.instrument.updates.length, 0);

      await page.click('[data-s1="instruments"] [data-probe="in"]');
      c = await callSummary(page);
      assert.equal(c.instrument.updates.length, 1);
      assert.deepEqual(c.instrument.lastUpdate, { probe: 'in', resistance: 1000, frequency: 1000 });
      let f = await pageFacts(page);
      assert.equal(f.title, 'Check your measurement.');
      assert.match(await page.textContent('.s1w-reading'), /Vpp/);
      assert.match(await page.textContent('.s1w-entry-labelbox'), /Measured OUT voltage/);
      assert.equal(f.saveVisible, false);

      await page.click('[data-s1="instruments"] [data-probe="out"]');
      c = await callSummary(page);
      assert.equal(c.instrument.updates.length, 2);
      assert.equal(c.instrument.lastUpdate.probe, 'out');
      assert.equal(c.instrument.mounts, 1, 'probe changes update the same instrument instance');

      await unmountCustom(page);
      c = await callSummary(page);
      assert.equal(c.instrument.destroys, 1);
      assert.equal(await page.locator('.s1w').count(), 0);
      assert.equal(errors.length, 0);
    } finally {
      await closeRig(rig);
    }
  });

  await test('preview settling: slider debounce sends one request, Enter commits immediately', async () => {
    const rig = await openRig(browser);
    const { page } = rig;
    try {
      await installHarness(page);
      await mountCustom(page);
      await page.evaluate(() => window.__s1.resetLog());
      await page.evaluate(() => {
        const range = document.querySelector('[data-s1="hz-range"]');
        for (let i = 0; i < 18; i++) {
          range.value = String(1100 + i * 40);
          range.dispatchEvent(new Event('input', { bubbles: true }));
        }
      });
      await sleep(70);
      let c = await callSummary(page);
      assert.equal(c.calls.length, 0, 'no request per slider input frame');
      await sleep(180);
      c = await callSummary(page);
      assert.equal(c.calls.length, 1, 'one settled preview request');
      assert.equal(c.calls[0].body.frequency_hz, 1780);
      assert.equal(c.calls[0].body.reading_vpp, null);
      assert.equal(c.instrument.lastUpdate.frequency, 1780);

      await page.evaluate(() => window.__s1.resetLog());
      await page.fill('[data-s1="r"]', '2200');
      await page.press('[data-s1="r"]', 'Enter');
      await sleep(40);
      c = await callSummary(page);
      assert.equal(c.calls.length, 1, 'Enter commits without waiting for the typing debounce');
      assert.equal(c.calls[0].body.resistance_ohm, 2200);
      assert.equal(c.calls[0].body.frequency_hz, 1780);
      assert.equal(await page.evaluate(() => document.activeElement === document.querySelector('[data-s1="r"]')), true, 'focus stays on the edited input after preview');
    } finally {
      await closeRig(rig);
    }
  });

  await test('validation: out-of-range and non-finite settings never call the API', async () => {
    const rig = await openRig(browser);
    const { page } = rig;
    try {
      await installHarness(page);
      await mountCustom(page);
      await page.evaluate(() => window.__s1.resetLog());
      const restoreSettings = async () => {
        await page.fill('[data-s1="r"]', '1000');
        await page.press('[data-s1="r"]', 'Enter');
        await page.fill('[data-s1="hz"]', '1000');
        await page.press('[data-s1="hz"]', 'Enter');
        await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
        await page.evaluate(() => window.__s1.resetLog());
      };
      for (const [hook, value, expectedText] of [['r', '219', /220/], ['r', '4701', /4700/], ['hz', '49', /50/], ['hz', '5001', /5000/], ['r', '', /Enter a resistance/], ['hz', '', /Enter a frequency/]]) {
        await restoreSettings();
        await page.fill(`[data-s1="${hook}"]`, value);
        await sleep(320);
        const c = await callSummary(page);
        assert.equal(c.calls.length, 0, `invalid ${hook}=${value} must not request preview`);
        assert.equal(await page.getAttribute(`[data-s1="${hook}"]`, 'aria-invalid'), 'true');
        assert.match(await page.textContent('.s1w-control-msg'), expectedText);
        let f = await pageFacts(page);
        assert.equal(f.instrumentState, 'invalid');
        assert.equal(f.cutoff, '—');
        assert.equal(f.verdictAttr, null);
        await pressCheck(page);
        await sleep(30);
        assert.equal((await callSummary(page)).calls.length, 0, 'Check also refuses invalid settings');
      }
      await page.fill('[data-s1="r"]', '1000');
      await page.press('[data-s1="r"]', 'Enter');
      await page.fill('[data-s1="hz"]', '1000');
      await page.press('[data-s1="hz"]', 'Enter');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      const f = await pageFacts(page);
      assert.equal(f.r, '1000');
      assert.equal(f.hz, '1000');
      assert.equal(await page.getAttribute('[data-s1="r"]', 'aria-invalid'), null);
    } finally {
      await closeRig(rig);
    }
  });

  await test('races: stale preview and stale check replies are ignored; edits clear verdict/save', async () => {
    const rig = await openRig(browser);
    const { page } = rig;
    try {
      await installHarness(page);
      await mountCustom(page);
      await page.evaluate(() => window.__s1.resetLog());

      // Two previews: 2200 is slow (300ms), 1000 is fast (30ms). Final state must be 1000.
      await page.evaluate(() => { window.__s1.previewDelays = [300, 30]; });
      await page.fill('[data-s1="r"]', '2200');
      await page.press('[data-s1="r"]', 'Enter');
      await page.fill('[data-s1="r"]', '1000');
      await page.press('[data-s1="r"]', 'Enter');
      await sleep(120);
      let c = await callSummary(page);
      assert.equal(c.instrument.lastUpdate.resistance, 1000, 'fast final preview is shown while the slow reply is pending');
      await sleep(260);
      c = await callSummary(page);
      assert.equal(c.calls.length, 2);
      assert.equal(c.instrument.lastUpdate.resistance, 1000, 'late 2200 reply did not overwrite the final 1000 snapshot');
      let f = await pageFacts(page);
      assert.equal(f.cutoff, '1.59 kHz');
      assert.equal(f.instrumentState, 'ready');

      // Slow check invalidated by reading edit.
      await page.evaluate(() => { window.__s1.checkDelays = [260]; });
      await setReading(page, '1.69');
      await pressCheck(page);
      await page.waitForFunction(() => /Comparing your reading/.test(document.querySelector('.s1w-feedback-title').textContent));
      await page.fill('[data-s1="reading"]', '1.70');
      await sleep(330);
      f = await pageFacts(page);
      assert.notEqual(f.verdictAttr, 'consistent', 'old check response is ignored after reading changes');
      assert.equal(f.saveVisible, false);
      assert.equal(f.history.length, 0);
      assert.equal(f.action, null);

      // Slow check invalidated by R change.
      await setReading(page, '1.69');
      await page.evaluate(() => { window.__s1.checkDelays = [260]; });
      await pressCheck(page);
      await sleep(30);
      await page.fill('[data-s1="r"]', '2200');
      await page.press('[data-s1="r"]', 'Enter');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      await sleep(300);
      f = await pageFacts(page);
      assert.notEqual(f.verdictAttr, 'consistent');
      assert.equal(f.saveVisible, false);
      assert.equal(f.history.length, 0);

      // Reading change after a consistent result clears verdict and removes Save.
      await page.fill('[data-s1="r"]', '1000');
      await page.press('[data-s1="r"]', 'Enter');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      await fillAndCheck(page, '1.69');
      await waitForVerdict(page, 'consistent');
      assert.equal((await pageFacts(page)).saveVisible, true);
      await page.fill('[data-s1="reading"]', '1.68');
      f = await pageFacts(page);
      assert.notEqual(f.verdictAttr, 'consistent');
      assert.equal(f.saveVisible, false);
      assert.equal(f.history.length, 1, 'history keeps completed checks only');
    } finally {
      await closeRig(rig);
    }
  });

  await test('save path: nominal field matched by metric and condition, never constant idx', async () => {
    const rig = await openRig(browser);
    const { page } = rig;
    try {
      await installHarness(page);
      const detail = await page.evaluate(() => {
        const d = structuredClone(window.S1_FIXTURE.detail);
        d.readings = [
          { metric: 'vpp', condition: 'exploration', label: 'Exploration swing', tolerance: 5, absolute: 0 },
          { metric: 'rms', label: 'Output RMS', tolerance: 5, absolute: 0 },
          { metric: 'vpp', condition: 'nominal', label: 'Output swing', tolerance: 5, absolute: 0 },
          { metric: 'phase', label: 'Phase shift', tolerance: 5, absolute: 0 }
        ];
        return d;
      });
      await mountCustom(page, detail);
      await page.evaluate(() => window.__s1.resetLog());
      await fillAndCheck(page, '1.69');
      await waitForVerdict(page, 'consistent');
      await page.click('[data-s1="save"]');
      await page.waitForFunction(() => /Saved 1\.69 Vpp/.test(document.querySelector('.s1w-feedback-body').textContent));
      const c = await callSummary(page);
      assert.equal(c.calls.filter(x => x.route.endsWith('/measure')).length, 1);
      assert.deepEqual(c.saves[0], { idx: 2, value: 1.69 });
      assert.deepEqual(c.calls.find(x => x.route.endsWith('/measure')).body, { idx: 2, value: 1.69 });

      // No nominal vpp field: consistent check stays local and never offers Save.
      await unmountCustom(page);
      await page.evaluate(() => window.__s1.resetLog());
      const detailNoNominal = await page.evaluate(() => {
        const d = structuredClone(window.S1_FIXTURE.detail);
        d.readings = [
          { metric: 'vpp', condition: 'exploration', label: 'Exploration swing', tolerance: 5, absolute: 0 },
          { metric: 'rms', label: 'Output RMS', tolerance: 5, absolute: 0 }
        ];
        return d;
      });
      await mountCustom(page, detailNoNominal);
      await page.evaluate(() => window.__s1.resetLog());
      await fillAndCheck(page, '1.69');
      await waitForVerdict(page, 'consistent');
      const f = await pageFacts(page);
      assert.equal(f.saveVisible, false);
      assert.match(f.body, /no nominal Vpp field/);
      await page.waitForTimeout(80);
      assert.equal((await callSummary(page)).calls.filter(x => x.route.endsWith('/measure')).length, 0);
    } finally {
      await closeRig(rig);
    }
  });

  await test('save lifecycle: double-click guard, failed save preserved, retry, second run after reset', async () => {
    const rig = await openRig(browser);
    const { page } = rig;
    try {
      await installHarness(page);
      await mountCustom(page);
      await page.evaluate(() => window.__s1.resetLog());
      await page.evaluate(() => { window.__s1.saveDelays = [220]; });
      await fillAndCheck(page, '1.69');
      await waitForVerdict(page, 'consistent');

      // Two immediate clicks on the original button must send one measure request.
      await page.evaluate(() => {
        const button = document.querySelector('[data-s1="save"]');
        button.click();
        button.click();
      });
      await sleep(50);
      let f = await pageFacts(page);
      assert.equal(f.saveVisible, true);
      assert.equal(f.saveDisabled, 'true');
      assert.equal(f.action, 'Saving…');
      assert.equal(await page.evaluate(() => document.querySelectorAll('[data-s1="save"]').length), 1);
      await page.waitForFunction(() => /Saved 1\.69 Vpp/.test(document.querySelector('.s1w-feedback-body').textContent));
      let c = await callSummary(page);
      assert.equal(c.calls.filter(x => x.route.endsWith('/measure')).length, 1, 'duplicate click submitted only once');
      assert.equal(c.saves.length, 1);
      assert.match((await pageFacts(page)).history[0].tags, /Nominal · Saved/);

      // Reset and recheck allow a deliberate second run.
      await page.click('[data-s1="reset"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      await fillAndCheck(page, '1.69');
      await waitForVerdict(page, 'consistent');
      assert.equal(await page.locator('[data-s1="save"]').count(), 1, 'Save is offered again after reset and recheck');
      await page.click('[data-s1="save"]');
      await page.waitForFunction(() => document.querySelectorAll('.s1w-history-row').length >= 2 && /Nominal · Saved/.test(document.querySelectorAll('.s1w-history-row')[0].querySelector('.s1w-history-tags').textContent));
      c = await callSummary(page);
      assert.equal(c.saves.length, 2);

      // Failed save: preserve verdict/reading, show retry, confirm only after success.
      await page.evaluate(() => { window.__s1.resetLog(); window.__s1.saveFailures = 1; });
      await page.fill('[data-s1="reading"]', '1.70');
      await pressCheck(page);
      await waitForVerdict(page, 'consistent');
      await page.click('[data-s1="save"]');
      await page.waitForFunction(() => /saving failed/.test(document.querySelector('.s1w-feedback-title').textContent));
      f = await pageFacts(page);
      assert.equal(f.verdictAttr, 'consistent');
      assert.match(f.body, /Test save error\. Please retry\./);
      assert.equal(f.action, 'Retry save');
      assert.equal(f.saveVisible, true);
      assert.equal(f.active.hook, 'save', 'focus stays on Retry save after failure');
      assert.doesNotMatch(f.history[0].tags, /Saved/);
      c = await callSummary(page);
      assert.equal(c.calls.filter(x => x.route.endsWith('/measure')).length, 1);
      await page.click('[data-s1="save"]');
      await page.waitForFunction(() => /Saved 1\.7\d Vpp|Saved 1\.70 Vpp/.test(document.querySelector('.s1w-feedback-body').textContent));
      f = await pageFacts(page);
      assert.equal(f.saveVisible, false);
      assert.match(f.history[0].tags, /Nominal · Saved/);
      c = await callSummary(page);
      assert.equal(c.calls.filter(x => x.route.endsWith('/measure')).length, 2);
    } finally {
      await closeRig(rig);
    }
  });

  await test('network recovery: preview failure, check failure + retry, missing instrument + retry', async () => {
    const rig = await openRig(browser);
    const { page, errors } = rig;
    try {
      await installHarness(page);
      await page.evaluate(() => {
        window.ScopeInstruments = undefined;
        window.__s1.previewFails = ['Preview offline. Try again.'];
      });
      await page.evaluate(() => window.__s1.mount());
      await page.evaluate(() => window.__s1.resetLog());
      // Wait until the first preview fails.
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'error');
      let f = await pageFacts(page);
      assert.equal(await page.textContent('.s1w-state-title'), 'Preview unavailable');
      assert.match(await page.textContent('.s1w-state-body'), /Preview offline/);
      assert.equal(await page.isVisible('[data-s1="instrument-retry"]'), true);
      assert.equal(f.cutoff, '—');
      assert.equal(await page.locator('[data-s1="result"]').getAttribute('data-verdict'), null);
      // Retry preview succeeds but instrument module is still missing.
      await page.click('[data-s1="instrument-retry"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'missing');
      assert.equal(await page.textContent('.s1w-state-title'), 'Instrument unavailable');
      assert.match(await page.textContent('.s1w-state-body'), /did not load/);
      // Controls and checks still work without 03.
      await fillAndCheck(page, '1.69');
      await waitForVerdict(page, 'consistent');
      f = await pageFacts(page);
      assert.equal(f.cutoff, '1.59 kHz');
      assert.equal(f.saveVisible, true);
      // Restoring the instrument and retrying mounts the current snapshot.
      await page.evaluate(() => window.__s1.installInstrument());
      await page.click('[data-s1="instrument-retry"]');
      await page.waitForSelector('.s1w-instrument[data-state="ready"]');
      let c = await callSummary(page);
      assert.equal(c.instrument.mounts, 1);
      assert.deepEqual(c.instrument.mountedOpt, { probe: 'out', resistance: 1000, frequency: 1000 });

      // Check failure preserves reading/settings and retry succeeds.
      await unmountCustom(page);
      await mountCustom(page);
      await page.evaluate(() => window.__s1.resetLog());
      await page.fill('[data-s1="reading"]', '0.50');
      await page.evaluate(() => { window.__s1.checkFails = ['Check offline. Try again.']; });
      await pressCheck(page);
      await page.waitForFunction(() => /Check failed/.test(document.querySelector('.s1w-feedback-title').textContent));
      f = await pageFacts(page);
      assert.equal(f.verdictAttr, null);
      assert.match(f.body, /Check offline\. Try again\./);
      assert.equal(f.actionHook, 'retry-check');
      assert.equal(f.reading, '0.50');
      assert.equal(f.r, '1000');
      assert.equal(f.history.length, 0);
      await page.click('[data-s1="retry-check"]');
      await waitForVerdict(page, 'mismatch');
      f = await pageFacts(page);
      assert.match(f.title, /Outside both ranges/);
      assert.equal(f.history.length, 1);
      assert.equal(errors.length, 0);
    } finally {
      await closeRig(rig);
    }
  });

  await test('refusal: disabled, submitted, non-RC, exam, archived and malformed details never operate', async () => {
    const rig = await openRig(browser);
    const { page, errors } = rig;
    try {
      await installHarness(page);
      await page.evaluate(() => window.__s1.resetInstrument());
      const variants = await page.evaluate(() => {
        const base = window.S1_FIXTURE.detail;
        const make = fn => { const d = structuredClone(base); fn(d); return d; };
        return {
          'non-RC key': make(d => { d.showcase_key = 'diode-halfwave'; }),
          'missing key': make(d => { delete d.showcase_key; }),
          'exam mode': make(d => { d.mode = 'exam'; }),
          'exam policy': make(d => { d.policy.mode = 'exam'; }),
          'submitted work': make(d => { d.submitted_at = '2026-12-01T10:00:00Z'; }),
          'archived record': make(d => { d.archived = true; }),
          'unpublished record': make(d => { d.published = false; }),
          'disabled record': make(d => { d.disabled = true; }),
          'exploration disabled': make(d => { d.policy.allow_exploration = false; }),
          'manual kind': make(d => { d.kind = 'manual'; }),
          'missing id': make(d => { d.id = null; }),
          'null detail': null
        };
      });
      for (const [name, detail] of Object.entries(variants)) {
        await page.evaluate(d => {
          window.__s1.resetLog();
          const dispose = window.ScopeRC.mount(document.getElementById('main'), {
            detail: d,
            api: window.__s1.api,
            onHome: () => { window.__s1.home += 1; },
            onClassic: () => { window.__s1.classic.push(0); }
          });
          window.__s1.dispose = dispose;
        }, detail);
        const state = await page.evaluate(() => ({
          refused: !!document.querySelector('.s1w-refused'),
          text: document.querySelector('.s1w-refused-text') ? document.querySelector('.s1w-refused-text').textContent : '',
          calls: window.__s1.calls.length,
          workspaceControls: document.querySelectorAll('[data-s1="r"], [data-s1="check"], [data-s1="save"], [data-s1="instruments"]').length,
          disposeType: typeof window.__s1.dispose
        }));
        assert.equal(state.refused, true, name + ' should render refusal');
        assert.ok(state.text.length > 20, name + ' should explain refusal');
        assert.equal(state.calls, 0, name + ' must not call the API');
        assert.equal(state.workspaceControls, 0, name + ' must not render controls');
        assert.equal(state.disposeType, 'function');
        await page.evaluate(() => { window.__s1.dispose(); window.__s1.dispose(); });
        assert.equal(await page.locator('.s1w').count(), 0, name + ' dispose should be idempotent');
      }
      const instrument = await page.evaluate(() => window.__s1.instrument);
      assert.equal(instrument.mounts, 0, 'refused mounts never touch the instrument');
      assert.equal((await page.evaluate(() => window.__s1.calls.length)), 0);
      assert.equal(errors.length, 0);
    } finally {
      await closeRig(rig);
    }
  });

  await test('dispose: idempotent release, instrument destroy once, late replies ignored', async () => {
    const rig = await openRig(browser);
    const { page, errors } = rig;
    try {
      await installHarness(page);
      await page.evaluate(() => window.__s1.resetInstrument());
      // Dispose while the initial preview is still pending.
      await page.evaluate(() => {
        window.__s1.previewDelays = [260];
        window.__s1.mount();
        window.__s1.dispose();
        window.__s1.dispose();
      });
      await sleep(340);
      let state = await page.evaluate(() => ({
        dom: !!document.querySelector('.s1w'),
        calls: window.__s1.calls.length,
        instrument: window.__s1.instrument
      }));
      assert.equal(state.dom, false);
      assert.equal(state.calls, 1, 'one preview request was sent on mount');
      assert.equal(state.instrument.mounts, 0, 'late preview never mounts the instrument');
      assert.equal(state.instrument.destroys, 0);
      assert.equal(errors.length, 0);

      // Dispose while a mounted instrument exists and a check is pending; no ghost save.
      await page.evaluate(() => { window.__s1.resetLog(); window.__s1.resetInstrument(); window.__s1.checkDelays = [240]; });
      await mountCustom(page);
      await page.evaluate(() => window.__s1.resetLog());
      await setReading(page, '1.69');
      await pressCheck(page);
      await sleep(30);
      await page.evaluate(() => { window.__s1.dispose(); window.__s1.dispose(); });
      await sleep(300);
      const c = await callSummary(page);
      assert.equal(c.instrument.destroys, 1);
      assert.equal(c.saves.length, 0, 'no ghost save from a late check reply');
      assert.equal(c.calls.filter(x => x.route.endsWith('/measure')).length, 0);
      assert.equal(await page.locator('.s1w').count(), 0);
    } finally {
      await closeRig(rig);
    }
  });

  /* ------------------------------------------------------------------ */
  /* Keyboard, focus, motion, reduced motion, hidden tab                 */
  /* ------------------------------------------------------------------ */

  await test('keyboard: editable numbers, presets, Check, Save, Reset, focus and visible rings', async () => {
    const rig = await openRig(browser);
    const { page } = rig;
    try {
      await installHarness(page);
      await mountCustom(page);
      await page.evaluate(() => window.__s1.resetLog());

      // Tab order reaches Back to labs from the preview rig's last test control and shows a visible ring.
      await page.focus('#testButtons button:last-child');
      await page.keyboard.press('Tab');
      let active = await page.evaluate(() => ({
        hook: document.activeElement.dataset ? document.activeElement.dataset.s1 : null,
        outline: getComputedStyle(document.activeElement).outlineStyle,
        width: getComputedStyle(document.activeElement).outlineWidth
      }));
      assert.equal(active.hook, 'home-link');
      assert.notEqual(active.outline, 'none');
      assert.notEqual(active.width, '0px');

      // Keyboard edit R1 and commit with Enter.
      await page.focus('[data-s1="r"]');
      await page.keyboard.press('Control+A');
      await page.keyboard.type('2200');
      await page.keyboard.press('Enter');
      await sleep(60);
      let c = await callSummary(page);
      assert.equal(c.calls.length, 1);
      assert.equal(c.calls[0].body.resistance_ohm, 2200);
      assert.equal(await page.evaluate(() => document.activeElement === document.querySelector('[data-s1="r"]')), true);

      // Restore the nominal resistor with the keyboard before testing the 100 Hz preset.
      await page.keyboard.press('Control+A');
      await page.keyboard.type('1000');
      await page.keyboard.press('Enter');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      await page.evaluate(() => window.__s1.resetLog());

      // Preset chips are keyboard operable and reflect aria-pressed.
      await page.focus('[data-s1="preset"][data-hz="100"]');
      await page.keyboard.press('Space');
      await page.waitForFunction(() => document.querySelector('[data-s1="hz"]').value === '100');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      assert.equal(await page.getAttribute('[data-s1="preset"][data-hz="100"]', 'aria-pressed'), 'true');
      assert.equal(await page.evaluate(() => document.activeElement === document.querySelector('[data-s1="preset"][data-hz="100"]')), true);

      // Type reading, submit with Enter, then verify result and Save via Tab/Enter.
      await page.focus('[data-s1="reading"]');
      await page.keyboard.type('2');
      await page.keyboard.press('Enter');
      await waitForVerdict(page, 'inconclusive');
      let f = await pageFacts(page);
      assert.equal(f.actionHook, 'next-frequency');
      assert.equal(await page.evaluate(() => document.activeElement === document.querySelector('[data-s1="reading"]')), true, 'focus stays on reading after check');

      // Activate the next-frequency action with the keyboard.
      await page.focus('[data-s1="next-frequency"]');
      await page.keyboard.press('Enter');
      await page.waitForFunction(() => document.querySelector('[data-s1="hz"]').value === '1000');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      assert.equal(await page.evaluate(() => document.activeElement === document.querySelector('[data-s1="preset"][data-hz="1000"]')), true);

      await page.focus('[data-s1="reading"]');
      await page.keyboard.press('Control+A');
      await page.keyboard.type('1.69');
      await page.keyboard.press('Enter');
      await waitForVerdict(page, 'consistent');
      await page.focus('[data-s1="check"]');
      await page.keyboard.press('Tab');
      assert.equal(await page.evaluate(() => document.activeElement.dataset.s1), 'save', 'Tab from Check reaches Save reading in the feedback');
      await page.keyboard.press('Enter');
      await page.waitForFunction(() => /Saved 1\.69 Vpp/.test(document.querySelector('.s1w-feedback-body').textContent));
      assert.equal(await page.evaluate(() => document.activeElement.dataset.s1), 'next-measurement');
      c = await callSummary(page);
      assert.equal(c.saves.length, 1);
      assert.deepEqual(c.saves[0], { idx: 0, value: 1.69 });

      // Keyboard reset.
      await page.focus('[data-s1="reset"]');
      await page.keyboard.press('Enter');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      f = await pageFacts(page);
      assert.equal(f.r, '1000');
      assert.equal(f.hz, '1000');
      assert.equal(f.reading, '');
    } finally {
      await closeRig(rig);
    }
  });

  await test('motion: local 160ms feedback animation, interruption, no layout shift', async () => {
    const rig = await openRig(browser);
    const { page, errors } = rig;
    try {
      await installHarness(page);
      await mountCustom(page);
      await page.evaluate(() => window.__s1.resetLog());
      await page.evaluate(() => {
        window.__cls = 0;
        window.__clsEntries = [];
        window.__clsIgnored = [];
        const clsStart = performance.now();
        try {
          new PerformanceObserver(list => {
            for (const entry of list.getEntries()) {
              if (entry.hadRecentInput) continue;
              const detail = {
                value: entry.value,
                t: Math.round(entry.startTime),
                sources: (entry.sources || []).map(s => {
                  const node = s.node;
                  const el = node && node.nodeType === 1 ? node : (node && node.parentElement ? node.parentElement : null);
                  return {
                    node: node ? (String(node.className || '') || node.nodeName) : null,
                    inWorkspace: !!(el && el.closest && el.closest('.s1w')),
                    prev: [s.previousRect.x, s.previousRect.y, s.previousRect.width, s.previousRect.height],
                    cur: [s.currentRect.x, s.currentRect.y, s.currentRect.width, s.currentRect.height]
                  };
                })
              };
              const allWorkspace = detail.sources.length > 0 && detail.sources.every(s => s.inWorkspace);
              if (entry.startTime < clsStart || !allWorkspace) {
                // Buffered load-time shifts belong to the preview rig (#testInfo), not the workspace.
                window.__clsIgnored.push(detail);
                continue;
              }
              window.__cls += entry.value;
              window.__clsEntries.push(detail);
            }
          }).observe({ type: 'layout-shift', buffered: true });
        } catch (error) { /* older engine */ }

        window.__motionLog = [];
        const logAnimations = (label) => {
          const inner = document.querySelector('.s1w-feedback-inner');
          if (!inner) return;
          const animations = inner.getAnimations().map(anim => ({
            playState: anim.playState,
            duration: anim.effect && anim.effect.getTiming ? anim.effect.getTiming().duration : null,
            easing: anim.effect && anim.effect.getTiming ? anim.effect.getTiming().easing : null,
            keyframes: anim.effect && anim.effect.getKeyframes ? anim.effect.getKeyframes().map(k => ({ opacity: k.opacity, transform: k.transform, offset: k.offset })) : []
          }));
          window.__motionLog.push({ label, title: document.querySelector('.s1w-feedback-title').textContent, animations, opacity: getComputedStyle(inner).opacity, transform: getComputedStyle(inner).transform });
        };
        window.__logMotion = logAnimations;
        const target = document.querySelector('[data-s1="result"]');
        let seenConsistent = false;
        new MutationObserver(() => {
          const title = document.querySelector('.s1w-feedback-title');
          if (title && /Consistent with OUT/.test(title.textContent) && !seenConsistent) {
            seenConsistent = true;
            logAnimations('consistent-arrival');
            setTimeout(() => logAnimations('consistent-mid'), 60);
            setTimeout(() => logAnimations('consistent-end'), 200);
          }
        }).observe(target, { childList: true, subtree: true });
      });

      const heightBefore = (await pageFacts(page)).feedbackHeight;
      await page.evaluate(() => { window.__s1.checkDelays = [280]; });
      await setReading(page, '1.69');
      await pressCheck(page);
      await page.waitForFunction(() => /Comparing your reading/.test(document.querySelector('.s1w-feedback-title').textContent));
      await page.evaluate(() => window.__logMotion('checking'));
      await page.screenshot({ path: path.join(SHOTS_DIR, 's1-02-motion-checking-mid.png'), fullPage: true });
      await page.waitForFunction(() => /Consistent with OUT/.test(document.querySelector('.s1w-feedback-title').textContent));
      await page.screenshot({ path: path.join(SHOTS_DIR, 's1-02-motion-result-mid.png'), fullPage: true });
      await sleep(260);
      await shot(page, 'motion-result-end');
      const heightAfter = (await pageFacts(page)).feedbackHeight;
      assert.equal(heightBefore, heightAfter, 'feedback container height is reserved across verdict transitions');
      const log = await page.evaluate(() => ({ log: window.__motionLog, cls: window.__cls, clsEntries: window.__clsEntries, clsIgnored: window.__clsIgnored }));
      evidence.motion = log;
      const running = log.log.find(entry => entry.label === 'consistent-arrival');
      assert.ok(running, 'consistent arrival animation was sampled');
      assert.ok(running.animations.length >= 1, 'consistent feedback uses a Web Animation');
      assert.equal(running.animations[0].duration, 160);
      assert.ok(running.animations[0].keyframes.some(k => k.opacity != null && k.transform != null), 'animation uses opacity and transform');
      const mid = log.log.find(entry => entry.label === 'consistent-mid');
      assert.ok(mid && Number(mid.opacity) >= 0 && Number(mid.opacity) <= 1);
      const end = log.log.find(entry => entry.label === 'consistent-end');
      assert.ok(end && end.animations.length === 0, 'animation finishes within 200ms');
      assert.ok(log.cls < 0.01, 'no meaningful layout shift during check, got ' + log.cls);

      // Rapid interruption: no stacked animations and check replies still resolve in order.
      await page.fill('[data-s1="reading"]', '0.5');
      await page.evaluate(() => { window.__s1.checkDelays = [160, 60]; });
      await pressCheck(page);
      await sleep(25);
      await page.fill('[data-s1="reading"]', '1.69');
      await pressCheck(page);
      await page.waitForFunction(() => /Consistent with OUT/.test(document.querySelector('.s1w-feedback-title').textContent));
      const concurrent = await page.evaluate(() => {
        const inner = document.querySelector('.s1w-feedback-inner');
        return inner ? inner.getAnimations().length : 0;
      });
      assert.ok(concurrent <= 1, 'interrupted feedback animation is not stacked');
      await sleep(220);
      const finalConcurrent = await page.evaluate(() => {
        const inner = document.querySelector('.s1w-feedback-inner');
        return inner ? inner.getAnimations().length : 0;
      });
      assert.equal(finalConcurrent, 0);
      const clsAfter = await page.evaluate(() => window.__cls);
      assert.ok(clsAfter < 0.01, 'rapid interaction kept stable layout, CLS=' + clsAfter);
      evidence.layout.clsRapid = clsAfter;
      assert.equal(errors.length, 0);
    } finally {
      await closeRig(rig);
    }
  });

  await test('motion evidence: slowed real feedback transition frames', async () => {
    const rig = await openRig(browser);
    const { page, errors } = rig;
    try {
      await installHarness(page);
      await mountCustom(page);
      await page.evaluate(() => window.__s1.resetLog());
      const client = await rig.context.newCDPSession(page);
      await client.send('Animation.enable');
      await client.send('Animation.setPlaybackRate', { playbackRate: 0.08 });
      await page.evaluate(() => { window.__s1.checkDelays = [140]; });
      await setReading(page, '1.69');
      await pressCheck(page);
      await page.waitForFunction(() => /Consistent with OUT/.test(document.querySelector('.s1w-feedback-title').textContent));
      const samples = [];
      const capture = async (label, waitMs) => {
        if (waitMs) await sleep(waitMs);
        const sample = await page.evaluate(() => {
          const inner = document.querySelector('.s1w-feedback-inner');
          const animations = inner.getAnimations();
          return {
            opacity: getComputedStyle(inner).opacity,
            transform: getComputedStyle(inner).transform,
            playState: animations[0] ? animations[0].playState : 'finished',
            currentTime: animations[0] && animations[0].currentTime != null ? Math.round(animations[0].currentTime) : null
          };
        });
        await page.screenshot({ path: path.join(SHOTS_DIR, 's1-02-motion-frame-' + label + '.png'), fullPage: true });
        samples.push({ label, ...sample });
      };
      await capture('start', 0);
      await capture('early', 450);
      await capture('mid', 450);
      await capture('late', 550);
      await capture('end', 1200);
      await client.send('Animation.setPlaybackRate', { playbackRate: 1 });
      evidence.motionSlowFrames = samples;
      const opacities = samples.map(s => Number(s.opacity));
      assert.ok(samples.some(s => s.playState === 'running' && s.currentTime > 0), 'slowed animation is observable');
      assert.ok(Math.max(...opacities) - Math.min(...opacities) > 0.3, 'slowed frames show opacity progression');
      assert.equal(samples[samples.length - 1].playState, 'finished');
      assert.equal(Number(samples[samples.length - 1].opacity), 1);
      assert.equal(errors.length, 0);
    } finally {
      await closeRig(rig);
    }
  });

  await test('reduced motion and hidden document skip feedback animation', async () => {
    const rig = await openRig(browser, { reducedMotion: 'reduce' });
    const { page, errors } = rig;
    try {
      assert.equal(await page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches), true);
      await installHarness(page);
      await mountCustom(page);
      await page.evaluate(() => {
        window.__seenAnimations = 0;
        const sample = () => {
          const inner = document.querySelector('.s1w-feedback-inner');
          if (inner) window.__seenAnimations = Math.max(window.__seenAnimations, inner.getAnimations().length);
        };
        new MutationObserver(sample).observe(document.querySelector('[data-s1="result"]'), { childList: true, subtree: true });
      });
      await fillAndCheck(page, '1.69');
      await waitForVerdict(page, 'consistent');
      await sleep(80);
      const facts = await pageFacts(page);
      assert.match(facts.title, /Consistent with OUT/);
      assert.equal(await page.evaluate(() => window.__seenAnimations), 0, 'no WAAPI animation under reduced motion');
      const durations = await page.evaluate(() => ({
        chip: getComputedStyle(document.querySelector('.s1w-chip')).transitionDuration,
        button: getComputedStyle(document.querySelector('[data-s1="check"]')).transitionDuration,
        feedback: getComputedStyle(document.querySelector('[data-s1="result"]')).transitionDuration,
        globalAnimations: document.getAnimations().length
      }));
      assert.equal(durations.chip, '0s');
      assert.equal(durations.button, '0s');
      assert.equal(durations.feedback, '0s');
      assert.equal(durations.globalAnimations, 0);
      evidence.reducedMotion = { ...durations, seenWaapi: 0 };
      await shot(page, 'reduced-motion');
      assert.equal(errors.length, 0);
    } finally {
      await closeRig(rig);
    }

    // Hidden document: normal motion preference, but updates are hidden.
    const rig2 = await openRig(browser);
    const page2 = rig2.page;
    try {
      await installHarness(page2);
      await mountCustom(page2);
      await page2.evaluate(() => {
        Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
        window.__hiddenAnimations = 0;
        const sample = () => {
          const inner = document.querySelector('.s1w-feedback-inner');
          if (inner) window.__hiddenAnimations = Math.max(window.__hiddenAnimations, inner.getAnimations().length);
        };
        new MutationObserver(sample).observe(document.querySelector('[data-s1="result"]'), { childList: true, subtree: true });
      });
      await fillAndCheck(page2, '1.69');
      await waitForVerdict(page2, 'consistent');
      await sleep(80);
      assert.equal(await page2.evaluate(() => window.__hiddenAnimations), 0, 'hidden document skips animation');
    } finally {
      await closeRig(rig2);
    }
  });

  /* ------------------------------------------------------------------ */
  /* Responsive, overflow, layout, visual evidence                       */
  /* ------------------------------------------------------------------ */

  await test('viewports: no overflow in neutral/verdict/error states, stable feedback, primary visible at 768px', async () => {
    const sizes = [[360, 800], [390, 844], [768, 1024], [1366, 768], [1920, 1080]];
    for (const [width, height] of sizes) {
      const rig = await openRig(browser, { width, height });
      const { page, errors } = rig;
      try {
        const key = `${width}x${height}`;
        evidence.viewports[key] = { heights: {}, overflow: {}, primaryCheckBottom: null };
        const assertNoOverflow = async label => {
          const report = await overflowReport(page);
          assert.ok(report.docScrollWidth <= report.innerWidth + 1, `${key} ${label}: document scrollWidth ${report.docScrollWidth} > ${report.innerWidth}`);
          assert.equal(report.offenders.length, 0, `${key} ${label}: overflow ${report.offenders.join(', ')}`);
          evidence.viewports[key].overflow[label] = report.docScrollWidth;
          return report;
        };
        let f = await pageFacts(page);
        await assertNoOverflow('neutral');
        evidence.viewports[key].heights.neutral = f.feedbackHeight;
        if (width === 1366) {
          assert.ok(f.checkRect.bottom <= height + 0.5, `Check bottom ${f.checkRect.bottom} must be visible within ${height}px`);
          assert.ok(f.checkRect.top >= 0);
          assert.ok(f.checkRect.bottom > 0);
          evidence.viewports[key].primaryCheckBottom = Math.round(f.checkRect.bottom * 10) / 10;
        }
        if (width === 390) {
          await shot(page, '390-preview');
        } else if (width === 768) {
          await shot(page, '768-preview');
        } else if (width === 1920) {
          await shot(page, '1920-preview');
        }

        await page.click('[data-s1="preset"][data-hz="100"]');
        await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
        await fillAndCheck(page, '2');
        await waitForVerdict(page, 'inconclusive');
        f = await pageFacts(page);
        await assertNoOverflow('inconclusive');
        evidence.viewports[key].heights.inconclusive = f.feedbackHeight;
        if (width === 390) await shot(page, '390-ambiguous');
        if (width === 768) await shot(page, '768-ambiguous');

        await page.click('[data-s1="next-frequency"]');
        await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
        await fillAndCheck(page, '1.69');
        await waitForVerdict(page, 'consistent');
        f = await pageFacts(page);
        await assertNoOverflow('consistent');
        evidence.viewports[key].heights.consistent = f.feedbackHeight;
        if (width === 390) await shot(page, '390-consistent');
        if (width === 768) await shot(page, '768-consistent');
        if (width === 1366) await shot(page, '1366-consistent');

        await page.click('[data-s1="save"]');
        await page.waitForFunction(() => /Saved 1\.69 Vpp/.test(document.querySelector('.s1w-feedback-body').textContent));
        f = await pageFacts(page);
        await assertNoOverflow('saved');
        evidence.viewports[key].heights.saved = f.feedbackHeight;

        await setReading(page, '');
        await pressCheck(page);
        await page.waitForFunction(() => /Reading not checked/.test(document.querySelector('.s1w-feedback-title').textContent));
        f = await pageFacts(page);
        await assertNoOverflow('invalid reading');
        evidence.viewports[key].heights.invalid = f.feedbackHeight;

        for (const state of ['neutral', 'inconclusive', 'consistent', 'saved', 'invalid']) {
          assert.ok(Math.abs(evidence.viewports[key].heights[state] - evidence.viewports[key].heights.neutral) < 0.6,
            `${key}: feedback height changed in ${state} (${evidence.viewports[key].heights[state]} vs ${evidence.viewports[key].heights.neutral})`);
        }
        assert.equal(errors.length, 0, `${key} page errors: ${errors.join('; ')}`);
      } finally {
        await closeRig(rig);
      }
    }
    // 200% zoom equivalent on a desktop viewport (683 CSS px effective width).
    const zoomRig = await openRig(browser, { width: 683, height: 384 });
    try {
      const report = await overflowReport(zoomRig.page);
      assert.ok(report.docScrollWidth <= report.innerWidth + 1, '200% zoom equivalent has no horizontal scroll');
      assert.equal(report.offenders.length, 0);
      evidence.viewports['683x384-zoom200'] = { overflow: report.docScrollWidth, innerWidth: report.innerWidth };
      await shot(zoomRig.page, 'zoom-200');
    } finally {
      await closeRig(zoomRig);
    }
  });

  await test('evidence: mobile reset, 44px controls, contrast and preview.live error state', async () => {
    const rig = await openRig(browser, { width: 390, height: 844 });
    const { page, errors } = rig;
    try {
      await page.fill('[data-s1="r"]', '2200');
      await page.press('[data-s1="r"]', 'Enter');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      const resetBox = await page.locator('[data-s1="reset"]').boundingBox();
      assert.ok(resetBox && resetBox.y < 300, 'mobile Reset circuit stays near the top');
      await page.click('[data-s1="reset"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'ready');
      const f = await pageFacts(page);
      assert.equal(f.r, '1000');
      assert.equal(f.hz, '1000');
      assert.equal(f.reading, '');
      assert.equal(f.verdictAttr, 'preview');

      const small = await page.evaluate(() => {
        const out = [];
        for (const el of document.querySelectorAll('.s1w button, .s1w input:not([data-s1="r"]):not([data-s1="hz"]):not([data-s1="reading"])')) {
          const r = el.getBoundingClientRect();
          if (r.width <= 0 || r.height <= 0) continue;
          if (r.height < 43.5) out.push((el.dataset.s1 || el.className || el.tagName) + ':' + Math.round(r.height));
        }
        for (const selector of ['.s1w-num', '.s1w-reading', '.s1w-chip', '.s1w-btn', '.s1w-link']) {
          for (const el of document.querySelectorAll(selector)) {
            const r = el.getBoundingClientRect();
            if (r.width > 0 && r.height < 43.5) out.push(selector + ':' + Math.round(r.height));
          }
        }
        return out;
      });
      assert.deepEqual(small, [], 'interactive targets should be at least 44px tall');

      // Preview error state via the rig's Next reply fails control, screenshot/overflow on mobile too.
      await page.click('#testButtons button:has-text("Next reply fails")');
      await page.click('[data-s1="preset"][data-hz="200"]');
      await page.waitForFunction(() => document.querySelector('.s1w-instrument').dataset.state === 'error');
      const report = await overflowReport(page);
      assert.ok(report.docScrollWidth <= report.innerWidth + 1);
      await shot(page, '390-preview-error');
      assert.equal(errors.length, 0);
      // Contrast of the v2 tokens used on the light workspace.
      const pairs = [
        ['ink/paper', '#1b1c1f', '#f6f6f4'],
        ['muted/paper', '#5c5f65', '#f6f6f4'],
        ['muted/pale', '#5c5f65', '#e8e9e6'],
        ['body/paper', '#3e4146', '#f6f6f4'],
        ['warn/paper', '#7a4510', '#f6f6f4'],
        ['ok/paper', '#1d664b', '#f6f6f4'],
        ['error/paper', '#8f2f1c', '#f6f6f4'],
        ['error/pale', '#8f2f1c', '#e8e9e6'],
        ['white/dark button', '#ffffff', '#202124']
      ];
      for (const [name, a, b] of pairs) {
        const ratio = contrastRatio(a, b);
        evidence.contrast[name] = Math.round(ratio * 100) / 100;
        assert.ok(ratio >= 4.5, `${name} contrast ${ratio.toFixed(2)} is below 4.5`);
      }
    } finally {
      await closeRig(rig);
    }
  });

  await browser.close();
  evidence.finished = new Date().toISOString();
  evidence.summary = { passed, failed };
  fs.writeFileSync(EVIDENCE_PATH, JSON.stringify(evidence, null, 2));

  console.log(`\n${passed + failed} checks, ${passed} passed, ${failed} failed`);
  console.log(`evidence: ${path.relative(ROOT, EVIDENCE_PATH).replace(/\\/g, '/')}`);
  if (failed) {
    console.error('\nFailures:');
    for (const failure of failures) console.error(`- ${failure.name}: ${failure.error && failure.error.message}`);
    process.exit(1);
  }
})().catch(error => {
  console.error(error);
  process.exit(1);
});

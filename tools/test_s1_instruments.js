#!/usr/bin/env node
/*
 * ScopeSense · Sprint 1 · 03 instruments
 * Real-browser acceptance test for lab/static/rc_instruments.{js,css}.
 *
 * Runs against tmp/preview.html through a loopback-only static server and the
 * locally installed headless Chrome via Playwright. No network access, no
 * package installs, no writes outside tmp/shots.
 *
 *   node tools/test_s1_instruments.js
 */
'use strict';

const http = require('http');
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const ROOT = path.resolve(__dirname, '..');
const SHOTS = path.join(ROOT, 'tmp', 'shots');
const CHROME = process.env.CHROME_PATH || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';

global.window = {};
require(path.join(ROOT, 'tmp', 'fixture.js'));
const FIXTURE = global.window.S1_FIXTURE;
const SAMPLES = FIXTURE.samples;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.json': 'application/json; charset=utf-8'
};

const EXPECTED_LABELS = {
  '1000-1000': { r: '1 kΩ', c: '100 nF', v: '2 Vpp · 1 kHz' },
  '1000-100': { r: '1 kΩ', c: '100 nF', v: '2 Vpp · 100 Hz' },
  '1000-200': { r: '1 kΩ', c: '100 nF', v: '2 Vpp · 200 Hz' },
  '2200-1000': { r: '2.2 kΩ', c: '100 nF', v: '2 Vpp · 1 kHz' },
  '4700-200': { r: '4.7 kΩ', c: '100 nF', v: '2 Vpp · 200 Hz' },
  '1370-1450': { r: '1.37 kΩ', c: '100 nF', v: '2 Vpp · 1.45 kHz' }
};
const EXPECTED_X_TICKS = {
  '1000-1000': ['0', '1', '2', '3'],
  '1000-100': ['0', '10', '20', '30'],
  '1000-200': ['0', '5', '10', '15'],
  '2200-1000': ['0', '1', '2', '3'],
  '4700-200': ['0', '5', '10', '15'],
  '1370-1450': ['0', '1', '2']
};
const EXPECTED_Y_TICKS = ['-1.0', '-0.5', '0.0', '0.5', '1.0'];
const SAMPLE_KEYS = Object.keys(SAMPLES);

/* ------------------------------------------------------------------ */
/* Report helpers                                                      */
/* ------------------------------------------------------------------ */

const report = {
  startedAt: new Date().toISOString(),
  checks: [],
  failures: [],
  sections: [],
  metrics: {},
  screenshots: []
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

async function snapComponent(page, name, hostSelector) {
  const box = await page.locator(hostSelector || '[data-s1="instruments"]').first().boundingBox();
  const clip = {
    x: Math.max(0, Math.floor(box.x - 10)),
    y: Math.max(0, Math.floor(box.y - 10)),
    width: Math.ceil(box.width + 20),
    height: Math.ceil(box.height + 20)
  };
  return snap(page, name, { clip });
}

/* ------------------------------------------------------------------ */
/* Independent math mirrors (test expectations)                        */
/* ------------------------------------------------------------------ */

function signedFixed(value, digits) {
  const threshold = 0.5 * Math.pow(10, -digits);
  if (Math.abs(value) < threshold) return (0).toFixed(digits);
  return (value < 0 ? '-' : '+') + Math.abs(value).toFixed(digits);
}

function timeUnitFor(span) {
  if (span >= 1) return { unit: 's', factor: 1, digits: span >= 10 ? 1 : 2 };
  if (span >= 0.01) return { unit: 'ms', factor: 1e3, digits: 2 };
  if (span >= 0.002) return { unit: 'ms', factor: 1e3, digits: 3 };
  if (span >= 0.0001) return { unit: 'µs', factor: 1e6, digits: 1 };
  return { unit: 'µs', factor: 1e6, digits: 2 };
}

function expectedReadouts(sample, index) {
  const n = sample.drive.length;
  const span = sample.drive[n - 1][0] - sample.drive[0][0];
  const unit = timeUnitFor(span);
  return {
    time: (sample.drive[index][0] * unit.factor).toFixed(unit.digits),
    unit: unit.unit,
    vin: signedFixed(sample.drive[index][1], 3),
    vout: signedFixed(sample.wave[index][1], 3)
  };
}

function nearestIndex(times, target) {
  const n = times.length;
  if (target <= times[0]) return 0;
  if (target >= times[n - 1]) return n - 1;
  let lo = 0;
  let hi = n - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (times[mid] < target) lo = mid + 1;
    else hi = mid;
  }
  if (lo > 0 && Math.abs(times[lo - 1] - target) <= Math.abs(times[lo] - target)) return lo - 1;
  return lo;
}

function sampleTimes(sample) {
  return sample.drive.map(pair => pair[0]);
}

function findOppositeSignIndex(sample) {
  for (let i = 0; i < sample.drive.length; i += 1) {
    const vin = sample.drive[i][1];
    const vout = sample.wave[i][1];
    if (vin * vout < 0 && Math.abs(vin) > 0.15 && Math.abs(vout) > 0.15) return i;
  }
  return -1;
}

function measuredZeroCrossShift(sample) {
  // Rising zero crossing of IN and OUT, linearly interpolated between samples.
  const t = sampleTimes(sample);
  let inCross = null;
  let outCross = null;
  for (let i = 1; i < t.length; i += 1) {
    const d0 = sample.drive[i - 1][1];
    const d1 = sample.drive[i][1];
    if (inCross == null && d0 <= 0 && d1 > 0) inCross = t[i - 1] + (0 - d0) / (d1 - d0) * (t[i] - t[i - 1]);
    const w0 = sample.wave[i - 1][1];
    const w1 = sample.wave[i][1];
    if (outCross == null && w0 <= 0 && w1 > 0) outCross = t[i - 1] + (0 - w0) / (w1 - w0) * (t[i] - t[i - 1]);
  }
  if (inCross == null || outCross == null) return null;
  const period = 1 / sample.frequency_hz;
  // OUT rising edges follow IN rising edges by [0, period); that delay is a phase lag.
  let delay = (outCross - inCross) % period;
  if (delay < 0) delay += period;
  return -(delay / period) * 360;
}

function parseRgb(text) {
  const match = /rgba?\(([^)]+)\)/.exec(String(text));
  if (!match) return null;
  const parts = match[1].split(',').map(part => parseFloat(part));
  return [parts[0], parts[1], parts[2]];
}

function luminance(rgb) {
  const channel = value => {
    const c = value / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * channel(rgb[0]) + 0.7152 * channel(rgb[1]) + 0.0722 * channel(rgb[2]);
}

function contrastRatio(a, b) {
  const la = luminance(a);
  const lb = luminance(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

const round1 = value => Math.round(value * 10) / 10;
const round3 = value => Math.round(value * 1000) / 1000;

/* ------------------------------------------------------------------ */
/* In-page instrumentation (installed before any page script)          */
/* ------------------------------------------------------------------ */

function installProbes() {
  const raf = window.requestAnimationFrame.bind(window);
  const caf = window.cancelAnimationFrame.bind(window);
  const rafState = { scheduled: 0, callbacks: 0, pending: 0 };
  const active = new Set();
  window.requestAnimationFrame = function (callback) {
    rafState.scheduled += 1;
    const id = raf(function (timestamp) {
      if (active.delete(id)) {
        rafState.callbacks += 1;
        rafState.pending = active.size;
      }
      if (typeof callback === 'function') callback(timestamp);
    });
    active.add(id);
    rafState.pending = active.size;
    return id;
  };
  window.cancelAnimationFrame = function (id) {
    if (active.delete(id)) rafState.pending = active.size;
    return caf(id);
  };

  const NativeRO = window.ResizeObserver;
  const roState = { live: 0, total: 0 };
  if (NativeRO) {
    window.ResizeObserver = class extends NativeRO {
      constructor(callback) {
        super(callback);
        this.__rcLive = true;
        roState.live += 1;
        roState.total += 1;
      }
      disconnect() {
        if (this.__rcLive) {
          this.__rcLive = false;
          roState.live -= 1;
        }
        return super.disconnect();
      }
    };
  }

  const mqlState = { live: 0, total: 0 };
  const nativeMatchMedia = window.matchMedia.bind(window);
  window.matchMedia = function (query) {
    const mql = nativeMatchMedia(query);
    if (!/prefers-reduced-motion/.test(String(query))) return mql;
    mqlState.total += 1;
    if (typeof mql.addEventListener === 'function' && typeof mql.removeEventListener === 'function') {
      const listeners = new Set();
      const add = mql.addEventListener.bind(mql);
      const remove = mql.removeEventListener.bind(mql);
      mql.addEventListener = function (type, listener, options) {
        if (type === 'change' && listener && !listeners.has(listener)) {
          listeners.add(listener);
          mqlState.live += 1;
        }
        return add(type, listener, options);
      };
      mql.removeEventListener = function (type, listener, options) {
        if (type === 'change' && listener && listeners.has(listener)) {
          listeners.delete(listener);
          mqlState.live -= 1;
        }
        return remove(type, listener, options);
      };
    }
    return mql;
  };

  const visibilityListeners = new Set();
  const docAdd = document.addEventListener.bind(document);
  const docRemove = document.removeEventListener.bind(document);
  document.addEventListener = function (type, listener, options) {
    if (type === 'visibilitychange' && listener) visibilityListeners.add(listener);
    return docAdd(type, listener, options);
  };
  document.removeEventListener = function (type, listener, options) {
    if (type === 'visibilitychange' && listener) visibilityListeners.delete(listener);
    return docRemove(type, listener, options);
  };

  window.__rcTest = {
    raf: rafState,
    ro: roState,
    mql: mqlState,
    visibility: { count: () => visibilityListeners.size }
  };
}

/* ------------------------------------------------------------------ */
/* Server + browser plumbing                                           */
/* ------------------------------------------------------------------ */

function startServer() {
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      const urlPath = decodeURIComponent((req.url || '/').split('?')[0]);
      if (urlPath === '/favicon.ico') {
        res.writeHead(204);
        res.end();
        return;
      }
      const file = path.resolve(ROOT, '.' + urlPath);
      if (file !== ROOT && !file.startsWith(ROOT + path.sep)) {
        res.writeHead(403);
        res.end('forbidden');
        return;
      }
      fs.readFile(file, (error, data) => {
        if (error) {
          res.writeHead(404);
          res.end('not found');
          return;
        }
        res.writeHead(200, {
          'Content-Type': MIME[path.extname(file).toLowerCase()] || 'application/octet-stream',
          'Cache-Control': 'no-store'
        });
        res.end(data);
      });
    });
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => resolve(server));
  });
}

function trackErrors(page, bucket) {
  page.on('pageerror', error => bucket.push('pageerror: ' + error.message));
  page.on('console', message => {
    if (message.type() === 'error') bucket.push('console: ' + message.text());
  });
}

async function openPreview(context, baseUrl, options) {
  const page = await context.newPage();
  if (options && options.viewport) await page.setViewportSize(options.viewport);
  const errors = [];
  trackErrors(page, errors);
  await page.goto(baseUrl + '/tmp/preview.html', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('[data-s1="instruments"]');
  return { page, errors };
}

async function selectSample(page, key) {
  await page.evaluate(sampleKey => {
    const button = Array.from(document.querySelectorAll('#testButtons button')).find(item => item.textContent === sampleKey);
    if (!button) throw new Error('Missing rig button ' + sampleKey);
    button.click();
  }, key);
}

async function readState(page, hostSelector) {
  return page.evaluate(selector => {
    const host = selector ? document.querySelector(selector) : document;
    const root = host.querySelector('[data-s1="instruments"]');
    const scope = root.querySelector('[data-s1="scope"]');
    const cursor = root.querySelector('[data-ref="cursor"]');
    const play = root.querySelector('[data-ref="play"]');
    return {
      classes: root.className,
      data: Object.assign({}, root.dataset),
      dataState: root.getAttribute('data-data-state'),
      probe: root.getAttribute('data-probe'),
      labels: {
        r: root.querySelector('[data-ref="rVal"]').textContent,
        c: root.querySelector('[data-ref="cVal"]').textContent,
        v: root.querySelector('[data-ref="vVal"]').textContent
      },
      sub: root.querySelector('[data-ref="scopeSub"]').textContent,
      probeRead: root.querySelector('[data-ref="probeRead"]').textContent,
      pressed: {
        in: root.querySelector('[data-probe="in"]').getAttribute('aria-pressed'),
        out: root.querySelector('[data-probe="out"]').getAttribute('aria-pressed')
      },
      readouts: {
        time: root.querySelector('[data-ref="timeVal"]').textContent,
        unit: root.querySelector('[data-ref="timeUnit"]').textContent,
        vin: root.querySelector('[data-ref="inVal"]').textContent,
        vout: root.querySelector('[data-ref="outVal"]').textContent
      },
      cursor: cursor ? {
        index: cursor.getAttribute('data-index'),
        time: cursor.getAttribute('data-time-s'),
        vin: cursor.getAttribute('data-vin'),
        vout: cursor.getAttribute('data-vout'),
        cx: cursor.getAttribute('data-cx'),
        cyIn: cursor.getAttribute('data-cy-in'),
        cyOut: cursor.getAttribute('data-cy-out'),
        display: cursor.style.display
      } : null,
      play: {
        state: play.dataset.state,
        label: root.querySelector('[data-ref="playLabel"]').textContent,
        disabled: play.disabled,
        title: play.title || ''
      },
      hint: root.querySelector('[data-ref="hint"]').textContent,
      live: root.querySelector('[data-ref="live"]').textContent,
      ticks: Array.from(root.querySelectorAll('.rc-tick')).map(node => node.textContent),
      xTicks: Array.from(root.querySelectorAll('.rc-ticks-x')).map(node => node.textContent),
      captions: Array.from(root.querySelectorAll('.rc-axis-title')).map(node => node.textContent),
      traces: {
        out: root.querySelector('[data-trace="out"]').getAttribute('d'),
        in: root.querySelector('[data-trace="in"]').getAttribute('d'),
        display: root.querySelector('[data-ref="traces"]').style.display
      },
      empty: {
        display: root.querySelector('[data-ref="emptyMsg"]').style.display,
        title: root.querySelector('[data-ref="emptyTitle"]').textContent,
        detail: root.querySelector('[data-ref="emptyDetail"]').textContent
      },
      plot: {
        role: root.querySelector('[data-ref="plotWrap"]').getAttribute('role'),
        tabindex: root.querySelector('[data-ref="plotWrap"]').getAttribute('tabindex'),
        disabled: root.querySelector('[data-ref="plotWrap"]').getAttribute('aria-disabled'),
        label: root.querySelector('[data-ref="plotWrap"]').getAttribute('aria-label'),
        now: root.querySelector('[data-ref="plotWrap"]').getAttribute('aria-valuenow'),
        max: root.querySelector('[data-ref="plotWrap"]').getAttribute('aria-valuemax'),
        text: root.querySelector('[data-ref="plotWrap"]').getAttribute('aria-valuetext')
      }
    };
  }, hostSelector || null);
}

async function readPlay(page, hostSelector) {
  return page.evaluate(selector => {
    const scope = selector ? document.querySelector(selector) : document;
    const root = scope.querySelector('[data-s1="instruments"]');
    return {
      index: Number(root.getAttribute('data-cursor-index')),
      label: root.querySelector('[data-ref="playLabel"]').textContent,
      state: root.querySelector('[data-ref="play"]').dataset.state,
      live: root.querySelector('[data-ref="live"]').textContent,
      hint: root.querySelector('[data-ref="hint"]').textContent,
      disabled: root.querySelector('[data-ref="play"]').disabled,
      rafPending: window.__rcTest.raf.pending,
      rafScheduled: window.__rcTest.raf.scheduled,
      revealing: root.classList.contains('is-revealing'),
      labels: {
        r: root.querySelector('[data-ref="rVal"]').textContent,
        c: root.querySelector('[data-ref="cVal"]').textContent,
        v: root.querySelector('[data-ref="vVal"]').textContent
      },
      readouts: {
        time: root.querySelector('[data-ref="timeVal"]').textContent,
        unit: root.querySelector('[data-ref="timeUnit"]').textContent,
        vin: root.querySelector('[data-ref="inVal"]').textContent,
        vout: root.querySelector('[data-ref="outVal"]').textContent
      }
    };
  }, hostSelector || null);
}

const HARNESS_SOURCE = function () {
  if (window.__rcHarness) return;
  window.__rcHarness = {
    seq: 0,
    hosts: [],
    make(width, options) {
      const id = 'rc-custom-' + (++this.seq);
      const wrap = document.createElement('div');
      wrap.id = id;
      wrap.style.width = width + 'px';
      wrap.style.maxWidth = '100%';
      wrap.style.margin = '16px auto';
      const host = document.createElement('div');
      wrap.appendChild(host);
      document.getElementById('main').appendChild(wrap);
      const calls = [];
      const opts = Object.assign({}, options || {});
      const originalOnProbe = opts.onProbe;
      opts.onProbe = node => {
        calls.push(node);
        if (typeof originalOnProbe === 'function') originalOnProbe(node);
      };
      const instrument = window.ScopeInstruments.mount(host, opts);
      const entry = { id, wrap, host, instrument, calls };
      this.hosts.push(entry);
      return id;
    },
    get(id) {
      return this.hosts.find(entry => entry.id === id);
    },
    remove(id) {
      const entry = this.get(id);
      if (!entry) return;
      try { entry.instrument.destroy(); } catch (error) { /* idempotent */ }
      if (entry.wrap.parentNode) entry.wrap.parentNode.removeChild(entry.wrap);
      this.hosts = this.hosts.filter(item => item.id !== id);
    }
  };
};

/* Main */
(async () => {
  fs.mkdirSync(SHOTS, { recursive: true });
  const server = await startServer();
  const baseUrl = 'http://127.0.0.1:' + server.address().port;
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  let exitCode = 0;
  try {
    const desktop = await browser.newContext({
      viewport: { width: 1366, height: 768 },
      deviceScaleFactor: 1,
      reducedMotion: 'no-preference'
    });
    await desktop.addInitScript(installProbes);
    const page = await desktop.newPage();
    const errors = [];
    trackErrors(page, errors);

    /* ============================================================ */
    section('1 · mount, one-time clipped reveal, idle RAF');
    await page.goto(baseUrl + '/tmp/preview.html', { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('[data-s1="instruments"]');

    const early = await page.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const traces = root.querySelector('[data-ref="traces"]');
      const edge = root.querySelector('[data-ref="sweepEdge"]');
      const anims = traces.getAnimations().map(animation => ({
        name: animation.animationName || '',
        duration: animation.effect.getComputedTiming().duration,
        currentTime: animation.currentTime,
        playState: animation.playState
      }));
      const edgeAnims = edge.getAnimations().map(animation => ({
        name: animation.animationName || '',
        duration: animation.effect.getComputedTiming().duration,
        currentTime: animation.currentTime
      }));
      return {
        revealing: root.classList.contains('is-revealing'),
        clip: getComputedStyle(traces).clipPath,
        anims,
        edgeAnims,
        edgeOpacity: getComputedStyle(edge).opacity
      };
    });
    await snap(page, 'motion-reveal-early-1366.png', { clip: { x: 120, y: 78, width: 1126, height: 372 } });
    await page.waitForTimeout(140);
    const mid = await page.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const traces = root.querySelector('[data-ref="traces"]');
      const edge = root.querySelector('[data-ref="sweepEdge"]');
      const anims = traces.getAnimations().map(animation => ({
        name: animation.animationName || '',
        currentTime: animation.currentTime,
        playState: animation.playState
      }));
      return {
        revealing: root.classList.contains('is-revealing'),
        clip: getComputedStyle(traces).clipPath,
        anims,
        edgeOpacity: getComputedStyle(edge).opacity,
        edgeTransform: getComputedStyle(edge).transform
      };
    });
    await snap(page, 'motion-reveal-mid-1366.png', { clip: { x: 120, y: 78, width: 1126, height: 372 } });
    await page.waitForFunction(() => !document.querySelector('[data-s1="instruments"]').classList.contains('is-revealing'), null, { timeout: 3000 });
    await snapComponent(page, 'motion-reveal-done-1366.png');
    const done = await page.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const traces = root.querySelector('[data-ref="traces"]');
      const edge = root.querySelector('[data-ref="sweepEdge"]');
      return {
        revealing: root.classList.contains('is-revealing'),
        clip: getComputedStyle(traces).clipPath,
        traceAnims: traces.getAnimations().length,
        edgeAnims: edge.getAnimations().length,
        edgeOpacity: getComputedStyle(edge).opacity
      };
    });
    check(early.revealing, 'Reveal class is present immediately after mount');
    const clipAnims = early.anims.filter(item => item.name === 'rc-sweep-clip');
    check(clipAnims.length === 1, 'Traces run exactly one clipped reveal animation', early.anims);
    check(clipAnims.length === 1 && clipAnims[0].duration >= 400 && clipAnims[0].duration <= 550,
      'Reveal duration sits inside the 400–550 ms design range', clipAnims[0]);
    check(early.edgeAnims.length === 1, 'Single sweep readhead animation is paired with the clip', early.edgeAnims);
    check(/inset/.test(early.clip) && early.clip !== 'none', 'Trace group is clipped during the reveal', early.clip);
    check(mid.revealing && mid.clip !== 'none' && mid.clip !== early.clip && early.clip !== mid.clip,
      'Reveal clip advances between early and mid frames', { early: early.clip, mid: mid.clip });
    check(mid.anims.length === 1 && mid.anims[0].currentTime > (early.anims[0] ? early.anims[0].currentTime : 0),
      'Clip animation clock advances', { early: early.anims, mid: mid.anims });
    check(!done.revealing && done.clip === 'none' && done.traceAnims === 0 && done.edgeAnims === 0,
      'Reveal finishes, removes clip and leaves no running animation', done);
    check(Number(done.edgeOpacity) === 0, 'Sweep readhead fades out after reveal', done.edgeOpacity);
    metric('reveal', {
      durationMs: clipAnims[0] ? clipAnims[0].duration : null,
      earlyClip: early.clip,
      midClip: mid.clip,
      earlyTime: early.anims[0] ? early.anims[0].currentTime : null,
      midTime: mid.anims[0] ? mid.anims[0].currentTime : null,
      edgeEarlyOpacity: early.edgeOpacity,
      edgeMidOpacity: mid.edgeOpacity,
      edgeMidTransform: mid.edgeTransform
    });

    const rafIdleA = await page.evaluate(() => Object.assign({}, window.__rcTest.raf));
    await page.waitForTimeout(450);
    const rafIdleB = await page.evaluate(() => Object.assign({}, window.__rcTest.raf));
    check(rafIdleB.scheduled === rafIdleA.scheduled && rafIdleB.pending === 0,
      'No requestAnimationFrame loop runs while idle after the reveal', { a: rafIdleA, b: rafIdleB });

    const initial = await readState(page);
    check(initial.dataState === 'ok' && initial.data.samples === '1024', 'Mounted with 1024 simulated sample pairs', initial.data);
    check(initial.probe === 'out' && initial.pressed.out === 'true' && initial.pressed.in === 'false',
      'OUT probe is selected by default with aria-pressed', initial.pressed);
    check(initial.classes === 'rc-inst' && !initial.classes.includes('rc-stacked'),
      '1366 px preview host is side by side (root ' + initial.data.plotWidth + ' px plot)', initial.classes);
    const layoutBox = await page.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const box = element => {
        const rect = element.getBoundingClientRect();
        return { x: rect.x, y: rect.y, w: rect.width, h: rect.height, right: rect.right, bottom: rect.bottom };
      };
      return {
        root: box(root),
        circuit: box(root.querySelector('.rc-circuit')),
        scope: box(root.querySelector('[data-s1="scope"]')),
        plot: box(root.querySelector('.rc-plot-wrap')),
        writeup: box(root.querySelector('.rc-circuit-note')),
        note: null
      };
    });
    check(layoutBox.root.h >= 300 && layoutBox.root.h <= 365, 'Desktop instrument height is within 300–365 px', layoutBox.root);
    check(Math.abs(layoutBox.circuit.h - layoutBox.scope.h) < 1, 'Schematic and scope panes share the same height', layoutBox);
    check(layoutBox.circuit.w / layoutBox.root.w > 0.33 && layoutBox.circuit.w / layoutBox.root.w < 0.37,
      'Schematic pane takes about 35% of the host width', layoutBox.circuit.w / layoutBox.root.w);
    metric('desktop1366', layoutBox);
    metric('initial', initial);

    /* ============================================================ */
    section('2 · snapshot labels, calibrated axes, exact sample mapping');
    for (const key of SAMPLE_KEYS) {
      await selectSample(page, key);
      await page.waitForTimeout(40);
      const sample = SAMPLES[key];
      const state = await readState(page);
      const labels = EXPECTED_LABELS[key];
      check(state.labels.r === labels.r && state.labels.c === labels.c && state.labels.v === labels.v,
        key + ' schematic labels use snapshot values', { got: state.labels, expected: labels });
      const xTicks = state.ticks.slice(5);
      const yTicks = state.ticks.slice(0, 5);
      check(JSON.stringify(xTicks) === JSON.stringify(EXPECTED_X_TICKS[key]) &&
        JSON.stringify(yTicks) === JSON.stringify(EXPECTED_Y_TICKS) &&
        state.captions[0] === 'V' && state.captions[1] === 'Time (ms)',
        key + ' axes carry calibrated time and voltage ticks with units', { xTicks, yTicks, captions: state.captions });

      const mapping = await page.evaluate(sampleKey => {
        const root = document.querySelector('[data-s1="instruments"]');
        const sample = window.S1_FIXTURE.samples[sampleKey];
        const data = root.dataset;
        const left = +data.plotLeft;
        const top = +data.plotTop;
        const plotW = +data.plotWidth;
        const plotH = +data.plotHeight;
        const vMax = +data.vmax;
        const tMin = +data.tmin;
        const tMax = +data.tmax;
        const parse = d => {
          const points = [];
          const re = /[ML](-?[\d.]+) (-?[\d.]+)/g;
          let match;
          while ((match = re.exec(d))) points.push([parseFloat(match[1]), parseFloat(match[2])]);
          return points;
        };
        const pathOut = parse(root.querySelector('[data-trace="out"]').getAttribute('d'));
        const pathIn = parse(root.querySelector('[data-trace="in"]').getAttribute('d'));
        const n = sample.drive.length;
        let maxErrOut = 0;
        let maxErrIn = 0;
        let minOutY = Infinity, maxOutY = -Infinity, minInY = Infinity, maxInY = -Infinity;
        for (let i = 0; i < n; i += 1) {
          const t = sample.drive[i][0];
          const x = left + ((t - tMin) / (tMax - tMin)) * plotW;
          const yOut = top + ((vMax - sample.wave[i][1]) / (2 * vMax)) * plotH;
          const yIn = top + ((vMax - sample.drive[i][1]) / (2 * vMax)) * plotH;
          maxErrOut = Math.max(maxErrOut, Math.abs(pathOut[i][0] - x), Math.abs(pathOut[i][1] - yOut));
          maxErrIn = Math.max(maxErrIn, Math.abs(pathIn[i][0] - x), Math.abs(pathIn[i][1] - yIn));
          minOutY = Math.min(minOutY, pathOut[i][1]); maxOutY = Math.max(maxOutY, pathOut[i][1]);
          minInY = Math.min(minInY, pathIn[i][1]); maxInY = Math.max(maxInY, pathIn[i][1]);
        }
        const maxAbsIn = Math.max(...sample.drive.map(p => Math.abs(p[1])));
        const maxAbsOut = Math.max(...sample.wave.map(p => Math.abs(p[1])));
        return {
          n, countOut: pathOut.length, countIn: pathIn.length, maxErrOut, maxErrIn,
          vMax, plotW, plotH,
          pixelAmpOut: maxOutY - minOutY,
          pixelAmpIn: maxInY - minInY,
          dataAmpOut: maxAbsOut * 2,
          dataAmpIn: maxAbsIn * 2,
          ratioPx: (maxOutY - minOutY) / (maxInY - minInY),
          ratioData: maxAbsOut / maxAbsIn
        };
      }, key);
      check(mapping.countOut === mapping.n && mapping.countIn === mapping.n,
        key + ' draws every simultaneous sample pair (no downsampling)', mapping);
      check(mapping.maxErrOut < 0.02 && mapping.maxErrIn < 0.02,
        key + ' traces follow the shared pixel mapping within 0.02 px', { out: mapping.maxErrOut, in: mapping.maxErrIn });
      check(mapping.vMax >= mapping.dataAmpIn / 2 && mapping.vMax / (mapping.dataAmpIn / 2) <= 1.25,
        key + ' shared voltage domain contains both traces with restrained headroom', { vMax: mapping.vMax, peak: mapping.dataAmpIn / 2 });
      check(Math.abs(mapping.ratioPx - mapping.ratioData) < 0.01,
        key + ' no per-trace normalization: pixel amplitude ratio equals data ratio', { px: mapping.ratioPx, data: mapping.ratioData });

      // Data integrity: array amplitude and phase against snapshot metadata.
      const maxIn = Math.max(...sample.drive.map(pair => Math.abs(pair[1])));
      const maxOut = Math.max(...sample.wave.map(pair => Math.abs(pair[1])));
      const ampInErr = Math.abs(maxIn * 2 - sample.input_vpp);
      const ampOutErr = Math.abs(maxOut * 2 - sample.output_vpp);
      const measuredPhase = measuredZeroCrossShift(sample);
      const phaseErr = Math.abs(measuredPhase - sample.phase_deg);
      const dt = sample.drive[1][0] - sample.drive[0][0];
      const phaseTolerance = (dt * sample.frequency_hz * 360) * 1.6 + 1.5;
      check(ampInErr < 0.02 && ampOutErr < 0.02, key + ' trace amplitudes match snapshot Vpp values', { ampInErr, ampOutErr });
      check(phaseErr < phaseTolerance, key + ' trace timing preserves snapshot phase', {
        measuredPhase, snapshotPhase: sample.phase_deg, error: phaseErr, tolerance: phaseTolerance
      });
      metric('mapping:' + key, {
        maxErrOutPx: mapping.maxErrOut, maxErrInPx: mapping.maxErrIn, vMax: mapping.vMax,
        ratioPx: mapping.ratioPx, ratioData: mapping.ratioData,
        ampInErr, ampOutErr, measuredPhase, snapshotPhase: sample.phase_deg
      });
    }

    // Cursor values at real sample indices, including opposite signs.
    await selectSample(page, '1000-1000');
    await page.waitForTimeout(40);
    const plotBox = await page.locator('.rc-plot-wrap').boundingBox();
    const geom = (await readState(page)).data;
    const xForIndex = (sample, index) => {
      const leftPx = +geom.plotLeft;
      const topPx = +geom.plotTop;
      const plotWPx = +geom.plotWidth;
      const plotHPx = +geom.plotHeight;
      const t0 = sample.drive[0][0];
      const t1 = sample.drive[sample.drive.length - 1][0];
      return {
        x: plotBox.x + leftPx + ((sample.drive[index][0] - t0) / (t1 - t0)) * plotWPx,
        y: plotBox.y + topPx + plotHPx / 2
      };
    };
    const cursorIndices = [0, 1, 64, 128, 192, 256, 333, 384, 512, 768, 777, 1023];
    const cursorChecks = [];
    for (const index of cursorIndices) {
      const point = xForIndex(SAMPLES['1000-1000'], index);
      await page.mouse.move(point.x, point.y);
      const state = await readState(page);
      const actual = Number(state.cursor.index);
      const expected = expectedReadouts(SAMPLES['1000-1000'], actual);
      const ok = Math.abs(actual - index) <= 1 &&
        state.readouts.time === expected.time && state.readouts.unit === expected.unit &&
        state.readouts.vin === expected.vin && state.readouts.vout === expected.vout;
      cursorChecks.push({ target: index, actual, time: state.readouts.time, vin: state.readouts.vin, vout: state.readouts.vout, ok });
      check(ok, 'Hover cursor at sample ' + index + ' reports exact sample ' + actual, cursorChecks[cursorChecks.length - 1]);
      // Verify marker geometry against the shared mapping.
      const g = await page.evaluate(() => {
        const root = document.querySelector('[data-s1="instruments"]');
        const cursor = root.querySelector('[data-ref="cursor"]');
        const markerIn = root.querySelector('[data-ref="markerIn"]');
        const markerOut = root.querySelector('[data-ref="markerOut"]');
        const line = root.querySelector('[data-ref="cursorLine"]');
        return {
          index: +cursor.getAttribute('data-index'),
          cx: +markerIn.getAttribute('cx'), cyIn: +markerIn.getAttribute('cy'),
          cxOut: +markerOut.getAttribute('cx'), cyOut: +markerOut.getAttribute('cy'),
          lineX: +line.getAttribute('x1')
        };
      });
      const sample = SAMPLES['1000-1000'];
      const n = sample.drive.length;
      const t0 = sample.drive[0][0], t1 = sample.drive[n - 1][0];
      const vMax = +geom.vmax;
      const expX = +geom.plotLeft + ((sample.drive[g.index][0] - t0) / (t1 - t0)) * +geom.plotWidth;
      const expYIn = +geom.plotTop + ((vMax - sample.drive[g.index][1]) / (2 * vMax)) * +geom.plotHeight;
      const expYOut = +geom.plotTop + ((vMax - sample.wave[g.index][1]) / (2 * vMax)) * +geom.plotHeight;
      check(Math.abs(g.cx - expX) < 0.02 && Math.abs(g.cxOut - expX) < 0.02 && Math.abs(g.lineX - expX) < 0.02 &&
        Math.abs(g.cyIn - expYIn) < 0.02 && Math.abs(g.cyOut - expYOut) < 0.02,
        'Both trace markers sit exactly on the mapped sample at index ' + g.index,
        { g, expX, expYIn, expYOut });
    }
    metric('cursorHoverSamples', cursorChecks);

    // Opposite-sign index on 1 kHz and on the changed-R snapshot.
    for (const key of ['1000-1000', '2200-1000', '1370-1450']) {
      await selectSample(page, key);
      await page.waitForTimeout(40);
      const sample = SAMPLES[key];
      const index = findOppositeSignIndex(sample);
      check(index > 0, key + ' contains an opposite-sign sample pair', index);
      const point = xForIndex(sample, index);
      await page.mouse.move(point.x, point.y);
      const state = await readState(page);
      const actual = Number(state.cursor.index);
      const exp = expectedReadouts(sample, actual);
      const vin = sample.drive[actual][1];
      const vout = sample.wave[actual][1];
      check(vin * vout < 0 && state.readouts.vin === exp.vin && state.readouts.vout === exp.vout &&
        state.readouts.vin.startsWith('+') && state.readouts.vout.startsWith('-'),
        key + ' opposite-sign cursor reports +IN and -OUT from the real arrays', {
          target: index, actual, vin, vout, readouts: state.readouts
        });
      metric('oppositeSign:' + key, { index: actual, vin, vout, readouts: state.readouts });
    }

    check(errors.length === 0, 'No console or page errors during mount/mapping checks', errors);

    /* ============================================================ */
    section('3 · hover, drag, keyboard, probe emphasis and callbacks');
    await selectSample(page, '1000-1000');
    await page.waitForTimeout(40);
    // Drag with mouse: start at sample 128, drag to 300, overshoot both sides.
    const start = xForIndex(SAMPLES['1000-1000'], 128);
    const target = xForIndex(SAMPLES['1000-1000'], 300);
    await page.mouse.move(start.x, start.y);
    await page.mouse.down();
    const dragTrace = [];
    for (let step = 1; step <= 6; step += 1) {
      const x = start.x + (target.x - start.x) * (step / 6);
      await page.mouse.move(x, start.y);
      const state = await readState(page);
      dragTrace.push(Number(state.cursor.index));
    }
    const draggingState = await page.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      return {
        dragging: root.classList.contains('is-dragging'),
        active: document.activeElement === root.querySelector('.rc-plot-wrap')
      };
    });
    await page.mouse.move(plotBox.x + plotBox.width + 60, start.y);
    const afterRight = Number((await readState(page)).cursor.index);
    await page.mouse.move(plotBox.x - 40, start.y);
    const afterLeft = Number((await readState(page)).cursor.index);
    await page.mouse.up();
    const afterUp = await page.evaluate(() => document.querySelector('[data-s1="instruments"]').classList.contains('is-dragging'));
    check(draggingState.dragging && draggingState.active, 'pointerdown captures drag and focuses the plot slider', draggingState);
    check(dragTrace.every((value, i) => i === 0 || value >= dragTrace[i - 1]) && Math.abs(dragTrace[dragTrace.length - 1] - 300) <= 1,
      'Mouse drag advances cursor monotonically to the pointer sample', dragTrace);
    check(afterRight === 1023 && afterLeft === 0, 'Drag clamps at the first and last samples', { afterRight, afterLeft });
    check(!afterUp, 'Dragging state ends on pointerup');
    metric('dragTrace', dragTrace);

    // Keyboard step checks.
    await page.locator('.rc-plot-wrap').focus();
    const scrollBefore = await page.evaluate(() => window.scrollY);
    const keySeq = [
      ['Home', 0], ['ArrowRight', 1], ['ArrowRight', 2], ['ArrowRight', 3], ['ArrowRight', 4],
      ['Shift+ArrowRight', 12], ['ArrowLeft', 11], ['End', 1023], ['ArrowLeft', 1022],
      ['Home', 0], ['PageUp', 102], ['PageDown', 0], ['End', 1023], ['PageDown', 921]
    ];
    const keyTrace = [];
    for (const [keyName, expectedIndex] of keySeq) {
      await page.keyboard.press(keyName);
      const state = await readState(page);
      const actual = Number(state.cursor.index);
      const exp = expectedReadouts(SAMPLES['1000-1000'], actual);
      const ok = actual === expectedIndex && state.readouts.time === exp.time && state.readouts.vin === exp.vin &&
        state.readouts.vout === exp.vout && state.plot.now === String(actual) &&
        String(state.plot.text).indexOf('IN ' + exp.vin + ' V') >= 0 &&
        String(state.plot.text).indexOf('OUT ' + exp.vout + ' V') >= 0;
      keyTrace.push({ key: keyName, expectedIndex, actual, text: state.plot.text, ok });
      check(ok, 'Keyboard ' + keyName + ' moves slider to sample ' + expectedIndex + ' with matching aria-valuetext', keyTrace[keyTrace.length - 1]);
    }
    const scrollAfter = await page.evaluate(() => window.scrollY);
    check(scrollBefore === scrollAfter, 'Cursor keys do not scroll the page while the plot has focus', { scrollBefore, scrollAfter });
    metric('keyboardCursor', keyTrace);

    // Tab order inside the instrument and native button activation.
    const tabOrder = await page.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const names = [];
      const buttons = root.querySelectorAll('button, .rc-plot-wrap');
      buttons.forEach(node => names.push(node.getAttribute('data-probe') ? 'probe:' + node.getAttribute('data-probe') : (node.classList.contains('rc-plot-wrap') ? 'plot' : 'play')));
      return names;
    });
    check(JSON.stringify(tabOrder) === JSON.stringify(['probe:in', 'probe:out', 'plot', 'play']),
      'Focus order flows schematic probes → plot slider → transport', tabOrder);
    await page.locator('[data-probe="in"]').focus();
    await page.keyboard.press('Enter');
    let probeState = await readState(page);
    check(probeState.probe === 'in' && probeState.pressed.in === 'true' && probeState.pressed.out === 'false' && probeState.probeRead === 'IN',
      'Enter on focused IN button selects IN', { probe: probeState.probe, pressed: probeState.pressed });
    await page.locator('[data-probe="out"]').focus();
    await page.keyboard.press('Space');
    probeState = await readState(page);
    check(probeState.probe === 'out' && probeState.pressed.out === 'true' && probeState.pressed.in === 'false' && probeState.probeRead === 'OUT',
      'Space on focused OUT button selects OUT', { probe: probeState.probe, pressed: probeState.pressed });

    // Probe click emphasis (160 ms opacity transition, selected trace full).
    await page.locator('[data-probe="in"]').click();
    const emphasis = await page.evaluate(() => new Promise(resolve => {
      const root = document.querySelector('[data-s1="instruments"]');
      const traces = root.querySelector('[data-ref="traces"]');
      const read = () => {
        const cs = getComputedStyle(traces);
        const out = root.querySelector('[data-trace="out"]');
        const inn = root.querySelector('[data-trace="in"]');
        return {
          probe: root.getAttribute('data-probe'),
          inOpacity: parseFloat(getComputedStyle(inn).opacity),
          outOpacity: parseFloat(getComputedStyle(out).opacity),
          inDur: getComputedStyle(inn).transitionDuration,
          outDur: getComputedStyle(out).transitionDuration,
          inAnims: inn.getAnimations().map(a => a.effect.getComputedTiming().duration),
          outAnims: out.getAnimations().map(a => a.effect.getComputedTiming().duration)
        };
      };
      const immediate = read();
      setTimeout(() => resolve({ immediate, settled: read() }), 280);
    }));
    check(emphasis.immediate.probe === 'in', 'Probe click updates selection immediately');
    check(emphasis.settled.inOpacity > 0.99 && emphasis.settled.outOpacity < 0.72 && emphasis.settled.outOpacity > 0.5,
      'IN focus highlights the IN trace and dims OUT without hiding it', emphasis.settled);
    check(emphasis.immediate.inDur === '0.16s' || emphasis.settled.inDur === '0.16s',
      'Probe emphasis uses a 160 ms opacity transition', { in: emphasis.settled.inDur, out: emphasis.settled.outDur });
    const nodeEmphasis = await page.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const cs = selector => getComputedStyle(root.querySelector(selector));
      return {
        haloIn: parseFloat(cs('.rc-node-in .rc-node-halo').opacity),
        haloOut: parseFloat(cs('.rc-node-out .rc-node-halo').opacity),
        dotIn: cs('.rc-node-in .rc-node-dot').fill,
        dotOut: cs('.rc-node-out .rc-node-dot').fill,
        legendIn: parseFloat(cs('.rc-legend-in').opacity),
        legendOut: parseFloat(cs('.rc-legend-out').opacity),
        readIn: cs('.rc-readout-in .rc-readout-label').color,
        readOut: cs('.rc-readout-out .rc-readout-label').color
      };
    });
    check(nodeEmphasis.haloIn > 0.85 && nodeEmphasis.haloOut < 0.05, 'Schematic node halo marks the selected probe only', nodeEmphasis);
    check(nodeEmphasis.legendIn > 0.99 && nodeEmphasis.legendOut < 0.9 && nodeEmphasis.legendOut > 0.75,
      'Legend emphasis follows the selected probe', nodeEmphasis);
    metric('probeInEmphasis', { emphasis, nodeEmphasis });
    await page.mouse.move(plotBox.x + Number(geom.plotLeft) + Number(geom.plotWidth) * 0.125, plotBox.y + Number(geom.plotTop) + Number(geom.plotHeight) / 2);
    await page.waitForTimeout(60);
    await snapComponent(page, 'probe-in-1366.png');
    await page.locator('[data-probe="out"]').click();
    await page.waitForTimeout(280);
    const outEmphasis = await page.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      return {
        inOpacity: parseFloat(getComputedStyle(root.querySelector('[data-trace="in"]')).opacity),
        outOpacity: parseFloat(getComputedStyle(root.querySelector('[data-trace="out"]')).opacity),
        probe: root.getAttribute('data-probe')
      };
    });
    check(outEmphasis.probe === 'out' && outEmphasis.outOpacity > 0.99 && outEmphasis.inOpacity < 0.72 && outEmphasis.inOpacity > 0.4,
      'Returning to OUT restores OUT emphasis while IN stays readable', outEmphasis);

    // Focus-visible via actual Tab navigation from the page start.
    await page.evaluate(() => { document.activeElement && document.activeElement.blur(); window.scrollTo(0, 0); });
    await page.keyboard.press('Tab');
    let focused = '';
    for (let i = 0; i < 24; i += 1) {
      focused = await page.evaluate(() => {
        const el = document.activeElement;
        if (!el) return '';
        if (el.getAttribute('data-probe')) return 'probe:' + el.getAttribute('data-probe');
        if (el.classList.contains('rc-plot-wrap')) return 'plot';
        if (el.classList.contains('rc-play')) return 'play';
        return el.id || el.tagName;
      });
      if (focused === 'probe:in') break;
      await page.keyboard.press('Tab');
    }
    check(focused === 'probe:in', 'Tab reaches the IN probe button in natural page order', focused);
    const focusVisible = await page.evaluate(() => {
      const el = document.activeElement;
      const cs = getComputedStyle(el);
      return { matches: el.matches(':focus-visible'), outlineStyle: cs.outlineStyle, outlineWidth: cs.outlineWidth, outlineColor: cs.outlineColor };
    });
    check(focusVisible.matches && focusVisible.outlineStyle === 'solid' && parseFloat(focusVisible.outlineWidth) >= 2,
      'Keyboard focus draws a visible focus ring on probe buttons', focusVisible);
    await snapComponent(page, 'focus-keyboard-probe-1366.png');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    const plotFocus = await page.evaluate(() => {
      const el = document.activeElement;
      const cs = getComputedStyle(el);
      return { isPlot: el.classList.contains('rc-plot-wrap'), outlineStyle: cs.outlineStyle, outlineWidth: cs.outlineWidth };
    });
    check(plotFocus.isPlot && plotFocus.outlineStyle === 'solid', 'Keyboard focus ring is visible on the plot slider', plotFocus);
    await snapComponent(page, 'focus-keyboard-plot-1366.png');
    check(errors.length === 0, 'No console or page errors during pointer/keyboard/probe checks', errors);

    /* ============================================================ */
    section('4 · Playback: smooth one-cycle replay, pause, interruptions');
    await page.evaluate(HARNESS_SOURCE);
    await selectSample(page, '1000-1000');
    await page.waitForTimeout(50);
    await page.evaluate(() => window.scrollTo(0, 0));

    const playSample = SAMPLES['1000-1000'];
    const playTimes = sampleTimes(playSample);
    const cycleEnd = Math.min(playSample.drive[playSample.drive.length - 1][0], 1 / playSample.frequency_hz);
    const expectedFinal = nearestIndex(playTimes, cycleEnd);
    await page.locator('.rc-play').click();
    const poll = [];
    let pauseLabelSeen = false;
    let earlyPlayShot = false;
    let midPlayShot = false;
    for (let step = 0; step < 80; step += 1) {
      const frame = await page.evaluate(() => {
        const root = document.querySelector('[data-s1="instruments"]');
        const play = root.querySelector('[data-ref="play"]');
        return {
          now: performance.now(),
          index: Number(root.getAttribute('data-cursor-index')),
          label: root.querySelector('[data-ref="playLabel"]').textContent,
          state: play.dataset.state,
          live: root.querySelector('[data-ref="live"]').textContent,
          hint: root.querySelector('[data-ref="hint"]').textContent,
          time: root.querySelector('[data-ref="timeVal"]').textContent,
          unit: root.querySelector('[data-ref="timeUnit"]').textContent,
          vin: root.querySelector('[data-ref="inVal"]').textContent,
          vout: root.querySelector('[data-ref="outVal"]').textContent,
          rafPending: window.__rcTest.raf.pending,
          rafScheduled: window.__rcTest.raf.scheduled,
          ariaNow: root.querySelector('.rc-plot-wrap').getAttribute('aria-valuenow'),
          cursorVin: root.querySelector('[data-ref="cursor"]').getAttribute('data-vin'),
          cursorVout: root.querySelector('[data-ref="cursor"]').getAttribute('data-vout')
        };
      });
      poll.push(frame);
      if (frame.label === 'Pause') pauseLabelSeen = true;
      if (!earlyPlayShot && step === 5) {
        earlyPlayShot = true;
        await snapComponent(page, 'motion-play-early-1366.png');
      }
      if (!midPlayShot && step === 15) {
        midPlayShot = true;
        await snapComponent(page, 'motion-play-mid-1366.png');
      }
      if (pauseLabelSeen && frame.label === 'Play one cycle') break;
      await page.waitForTimeout(35);
    }
    const playingFrames = poll.filter(frame => frame.label === 'Pause');
    const firstFrame = poll[0];
    const lastFrame = poll[poll.length - 1];
    let readoutMismatch = 0;
    let nonMonotonic = 0;
    let maxRate = 0;
    const distinctIndices = new Set();
    playingFrames.forEach((frame, i) => {
      const exp = expectedReadouts(playSample, frame.index);
      if (frame.time !== exp.time || frame.unit !== exp.unit || frame.vin !== exp.vin || frame.vout !== exp.vout ||
        frame.ariaNow !== String(frame.index) ||
        Math.abs(Number(frame.cursorVin) - playSample.drive[frame.index][1]) > 1e-12 ||
        Math.abs(Number(frame.cursorVout) - playSample.wave[frame.index][1]) > 1e-12) readoutMismatch += 1;
      distinctIndices.add(frame.index);
      if (i > 0) {
        const prev = playingFrames[i - 1];
        if (frame.index < prev.index) nonMonotonic += 1;
        const dt = frame.now - prev.now;
        if (dt > 2) {
          const rate = (frame.index - prev.index) / dt;
          if (rate > maxRate) maxRate = rate;
        }
      }
    });
    const playDuration = playingFrames.length > 1 ? playingFrames[playingFrames.length - 1].now - playingFrames[0].now : 0;
    check(pauseLabelSeen && firstFrame.label === 'Pause' && firstFrame.state === 'playing',
      'Play starts a user-initiated replay immediately with a Pause button', { first: firstFrame.label, state: firstFrame.state });
    check(firstFrame.index <= 20, 'Replay begins near the first simulated sample', firstFrame.index);
    check(playingFrames.length >= 12 && distinctIndices.size >= 12,
      'Cursor readhead advances through many distinct frames', { frames: playingFrames.length, distinct: distinctIndices.size });
    check(nonMonotonic === 0, 'Replay cursor never moves backwards', nonMonotonic);
    check(readoutMismatch === 0, 'Every replay frame shows exact sample voltages (no interpolation or tweening)', readoutMismatch);
    check(maxRate <= 0.35, 'Replay advances at a smooth, bounded sample rate', { maxSamplesPerMs: maxRate });
    check(playDuration >= 1500 && playDuration <= 3200, 'Observed one-cycle replay runs about 1.8 s end to end', playDuration);
    check(lastFrame.label === 'Play one cycle' && lastFrame.state === 'done' && lastFrame.live === 'Playback complete' &&
      lastFrame.hint === 'Cycle complete.' && lastFrame.index === expectedFinal && lastFrame.rafPending === 0,
      'Replay stops on the matching sample of the next cycle and releases RAF', {
        expectedFinal, lastIndex: lastFrame.index, label: lastFrame.label, state: lastFrame.state, live: lastFrame.live,
        hint: lastFrame.hint, rafPending: lastFrame.rafPending
      });
    const idlePoll = [];
    for (let i = 0; i < 6; i += 1) {
      await page.waitForTimeout(70);
      idlePoll.push(await page.evaluate(() => ({ pending: window.__rcTest.raf.pending, scheduled: window.__rcTest.raf.scheduled })));
    }
    const idleAfterPlay = await readPlay(page);
    check(idleAfterPlay.rafPending === 0 && idlePoll.every(item => item.pending === 0) &&
      idlePoll[idlePoll.length - 1].scheduled === lastFrame.rafScheduled,
      'No RAF callback is scheduled after replay completion', { lastScheduled: lastFrame.rafScheduled, idlePoll });
    metric('playback', {
      framesObserved: poll.length, playingFrames: playingFrames.length, distinctIndices: distinctIndices.size,
      readoutMismatch, nonMonotonic, maxSamplesPerMs: maxRate, durationMs: playDuration,
      firstIndex: firstFrame.index, finalIndex: lastFrame.index, expectedFinal
    });

    // Pause and resume.
    await page.locator('.rc-play').click();
    await page.waitForTimeout(520);
    const beforePause = await readPlay(page);
    await page.locator('.rc-play').click();
    await page.waitForTimeout(70);
    const pausedA = await readPlay(page);
    await page.waitForTimeout(340);
    const pausedB = await readPlay(page);
    check(beforePause.label === 'Pause' && beforePause.state === 'playing' && beforePause.index > 15,
      'Replay is running before Pause is pressed', beforePause);
    check(pausedA.label === 'Play one cycle' && pausedA.state === 'paused' && pausedA.live === 'Paused' && pausedA.hint === 'Paused.',
      'Pause stops the readhead, restores the Play label and announces Paused', pausedA);
    check(pausedA.rafPending === 0 && pausedA.index === pausedB.index && pausedA.rafScheduled === pausedB.rafScheduled,
      'Paused replay is completely idle (cursor and RAF frozen)', { a: pausedA, b: pausedB });
    await page.locator('.rc-play').click();
    const resumeFrames = [];
    for (let step = 0; step < 6; step += 1) {
      resumeFrames.push(await readPlay(page));
      await page.waitForTimeout(30);
    }
    await page.waitForFunction(() => document.querySelector('[data-ref="play"]').dataset.state === 'done', null, { timeout: 4000 });
    const resumedDone = await readPlay(page);
    check(resumeFrames[0].label === 'Pause' && resumeFrames[0].index >= pausedA.index && resumeFrames[0].index <= pausedA.index + 40,
      'Play after Pause resumes the same cycle from the paused position', { pausedIndex: pausedA.index, resumed: resumeFrames[0].index });
    check(resumedDone.index === expectedFinal && resumedDone.label === 'Play one cycle' && resumedDone.state === 'done' &&
      resumedDone.live === 'Playback complete' && resumedDone.rafPending === 0,
      'Resumed cycle finishes at the next-cycle sample and resets controls', resumedDone);

    // A finished replay restarts from sample 0 on the next Play.
    await page.locator('.rc-play').click();
    await page.waitForTimeout(110);
    const freshCycle = await readPlay(page);
    check(freshCycle.label === 'Pause' && freshCycle.state === 'playing' && freshCycle.index < 70,
      'Pressing Play after completion starts a fresh cycle from the beginning', freshCycle);
    await page.locator('.rc-play').click();
    await page.waitForTimeout(50);
    const pausedAgain = await readPlay(page);
    check(pausedAgain.state === 'paused' && pausedAgain.rafPending === 0, 'Second Pause freezes the fresh cycle', pausedAgain);

    // Update interrupts pause/play without replaying the reveal.
    await selectSample(page, '2200-1000');
    await page.waitForTimeout(60);
    const afterRigUpdate = await readPlay(page);
    check(afterRigUpdate.label === 'Play one cycle' && afterRigUpdate.state === 'idle' && afterRigUpdate.rafPending === 0 &&
      afterRigUpdate.labels.r === '2.2 kΩ' && !afterRigUpdate.revealing,
      'update() cancels a paused replay and swaps snapshot data without a reveal', afterRigUpdate);

    await selectSample(page, '1000-1000');
    await page.waitForTimeout(40);
    await page.locator('.rc-play').click();
    await page.waitForTimeout(280);
    const updateWhilePlaying = await readPlay(page);
    await selectSample(page, '2200-1000');
    await page.waitForTimeout(60);
    const afterUpdatePlaying = await readPlay(page);
    const rafAfterUpdate = await page.evaluate(() => Object.assign({}, window.__rcTest.raf));
    await page.waitForTimeout(300);
    const rafLater = await page.evaluate(() => Object.assign({}, window.__rcTest.raf));
    check(updateWhilePlaying.state === 'playing' && updateWhilePlaying.rafPending === 1, 'Replay RAF is active while playing', updateWhilePlaying);
    check(afterUpdatePlaying.label === 'Play one cycle' && afterUpdatePlaying.state === 'idle' && afterUpdatePlaying.rafPending === 0 &&
      afterUpdatePlaying.labels.r === '2.2 kΩ' && afterUpdatePlaying.revealing === false &&
      rafLater.scheduled === rafAfterUpdate.scheduled,
      'update() during replay stops playback immediately and leaves no RAF loop', { afterUpdatePlaying, rafAfterUpdate, rafLater });

    // Pointer interaction interrupts replay.
    await selectSample(page, '1000-1000');
    await page.waitForTimeout(40);
    await page.locator('.rc-play').click();
    await page.waitForTimeout(240);
    const playBeforePointer = await readPlay(page);
    const pBox = await page.locator('.rc-plot-wrap').boundingBox();
    const pGeom = (await readState(page)).data;
    const pointerX = pBox.x + Number(pGeom.plotLeft) + Number(pGeom.plotWidth) * 0.4;
    const pointerY = pBox.y + Number(pGeom.plotTop) + Number(pGeom.plotHeight) / 2;
    await page.mouse.move(pointerX, pointerY);
    await page.mouse.down();
    await page.waitForTimeout(50);
    const afterPointerDown = await readPlay(page);
    const dragClass = await page.evaluate(() => document.querySelector('[data-s1="instruments"]').classList.contains('is-dragging'));
    await page.mouse.up();
    check(playBeforePointer.state === 'playing' && afterPointerDown.label === 'Play one cycle' && afterPointerDown.state === 'idle' &&
      afterPointerDown.rafPending === 0 && dragClass,
      'Grabbing the cursor interrupts replay and hands control to the drag', { playBeforePointer, afterPointerDown, dragClass });

    // Hidden tab stops replay and never auto-resumes.
    await selectSample(page, '1000-1000');
    await page.waitForTimeout(40);
    await page.locator('.rc-play').click();
    await page.waitForTimeout(320);
    const beforeHidden = await readPlay(page);
    await page.evaluate(() => {
      window.__rcHiddenFlag = true;
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => window.__rcHiddenFlag });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await page.waitForTimeout(40);
    const hiddenState = await readPlay(page);
    await page.waitForTimeout(340);
    const hiddenLater = await readPlay(page);
    await page.evaluate(() => {
      window.__rcHiddenFlag = false;
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await page.waitForTimeout(40);
    const visibleAgain = await readPlay(page);
    await page.evaluate(() => { delete document.hidden; });
    check(beforeHidden.state === 'playing' && hiddenState.label === 'Play one cycle' && hiddenState.state !== 'playing' &&
      hiddenState.rafPending === 0 && hiddenState.index === hiddenLater.index && hiddenState.rafScheduled === hiddenLater.rafScheduled,
      'Hidden document stops replay and schedules no RAF', { beforeHidden, hiddenState, hiddenLater });
    check(visibleAgain.state !== 'playing' && visibleAgain.rafPending === 0 && visibleAgain.index === hiddenState.index && visibleAgain.label === 'Play one cycle',
      'Returning to the tab does not auto-resume playback', visibleAgain);
    metric('hiddenTab', { beforeHidden, hiddenState, visibleAgain });
    await selectSample(page, '1000-1000');
    await page.waitForTimeout(50);

    // Hidden document at mount and during reveal: skip or finish immediately.
    const hiddenId = await page.evaluate(() => {
      window.__rcHiddenFlag = true;
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => window.__rcHiddenFlag });
      return window.__rcHarness.make(760, { snapshot: window.S1_FIXTURE.samples['1000-1000'], probe: 'out' });
    });
    await page.waitForTimeout(90);
    const hiddenMount = await page.evaluate(id => {
      const entry = window.__rcHarness.get(id);
      const root = entry.host.querySelector('.rc-inst');
      const traces = root.querySelector('.rc-traces');
      root.querySelector('[data-ref="play"]').click();
      return {
        revealing: root.classList.contains('is-revealing'),
        clip: getComputedStyle(traces).clipPath,
        anims: traces.getAnimations().length,
        state: root.querySelector('[data-ref="play"]').dataset.state,
        rafPending: window.__rcTest.raf.pending
      };
    }, hiddenId);
    check(!hiddenMount.revealing && hiddenMount.clip === 'none' && hiddenMount.anims === 0 && hiddenMount.state === 'idle' && hiddenMount.rafPending === 0,
      'Mounting in a hidden document skips reveal and refuses playback', hiddenMount);
    await page.evaluate(() => {
      window.__rcHiddenFlag = false;
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await page.waitForTimeout(80);
    const shownAfterHiddenMount = await page.evaluate(id => {
      const root = window.__rcHarness.get(id).host.querySelector('.rc-inst');
      return { revealing: root.classList.contains('is-revealing'), anims: root.querySelector('.rc-traces').getAnimations().length };
    }, hiddenId);
    check(!shownAfterHiddenMount.revealing && shownAfterHiddenMount.anims === 0, 'Becoming visible later never starts a deferred reveal', shownAfterHiddenMount);
    await page.evaluate(() => { delete document.hidden; });
    await page.evaluate(id => window.__rcHarness.remove(id), hiddenId);
    const revealInterruptId = await page.evaluate(() => window.__rcHarness.make(760, { snapshot: window.S1_FIXTURE.samples['1000-1000'], probe: 'out' }));
    await page.waitForTimeout(70);
    const midRevealBeforeHide = await page.evaluate(id => {
      const root = window.__rcHarness.get(id).host.querySelector('.rc-inst');
      return { revealing: root.classList.contains('is-revealing'), anims: root.querySelector('.rc-traces').getAnimations().length };
    }, revealInterruptId);
    await page.evaluate(() => {
      window.__rcHiddenFlag = true;
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => window.__rcHiddenFlag });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await page.waitForTimeout(40);
    const afterHideDuringReveal = await page.evaluate(id => {
      const root = window.__rcHarness.get(id).host.querySelector('.rc-inst');
      return {
        revealing: root.classList.contains('is-revealing'),
        clip: getComputedStyle(root.querySelector('.rc-traces')).clipPath,
        anims: root.querySelector('.rc-traces').getAnimations().length,
        rafPending: window.__rcTest.raf.pending
      };
    }, revealInterruptId);
    await page.evaluate(() => {
      window.__rcHiddenFlag = false;
      document.dispatchEvent(new Event('visibilitychange'));
      delete document.hidden;
    });
    await page.evaluate(id => window.__rcHarness.remove(id), revealInterruptId);
    check(midRevealBeforeHide.revealing && afterHideDuringReveal.revealing === false && afterHideDuringReveal.anims === 0 &&
      afterHideDuringReveal.clip === 'none' && afterHideDuringReveal.rafPending === 0,
      'Hiding the document mid-reveal finishes the reveal immediately', { midRevealBeforeHide, afterHideDuringReveal });

    // An update during the reveal finishes it immediately and never replays it.
    const revealUpdateId = await page.evaluate(() => window.__rcHarness.make(760, { snapshot: window.S1_FIXTURE.samples['1000-1000'], probe: 'out' }));
    await page.waitForTimeout(80);
    const beforeRevealUpdate = await page.evaluate(id => {
      const root = window.__rcHarness.get(id).host.querySelector('.rc-inst');
      return { revealing: root.classList.contains('is-revealing'), anims: root.querySelector('.rc-traces').getAnimations().length };
    }, revealUpdateId);
    await page.evaluate(id => {
      window.__rcHarness.get(id).instrument.update({ snapshot: window.S1_FIXTURE.samples['2200-1000'], probe: 'out' });
    }, revealUpdateId);
    await page.waitForTimeout(50);
    const afterRevealUpdate = await page.evaluate(id => {
      const root = window.__rcHarness.get(id).host.querySelector('.rc-inst');
      const traces = root.querySelector('.rc-traces');
      return {
        revealing: root.classList.contains('is-revealing'),
        anims: traces.getAnimations().length,
        clip: getComputedStyle(traces).clipPath,
        label: root.querySelector('[data-ref="rVal"]').textContent,
        points: (root.querySelector('[data-trace="out"]').getAttribute('d').match(/[ML]/g) || []).length
      };
    }, revealUpdateId);
    await page.evaluate(id => {
      window.__rcHarness.get(id).instrument.update({ snapshot: window.S1_FIXTURE.samples['1370-1450'], probe: 'out' });
    }, revealUpdateId);
    await page.waitForTimeout(50);
    const afterSecondUpdate = await page.evaluate(id => {
      const root = window.__rcHarness.get(id).host.querySelector('.rc-inst');
      return {
        revealing: root.classList.contains('is-revealing'),
        anims: root.querySelector('.rc-traces').getAnimations().length,
        label: root.querySelector('[data-ref="rVal"]').textContent
      };
    }, revealUpdateId);
    await page.evaluate(id => window.__rcHarness.remove(id), revealUpdateId);
    check(beforeRevealUpdate.revealing && beforeRevealUpdate.anims === 1 && afterRevealUpdate.revealing === false &&
      afterRevealUpdate.anims === 0 && afterRevealUpdate.clip === 'none' && afterRevealUpdate.label === '2.2 kΩ' &&
      afterRevealUpdate.points === 1024 && afterSecondUpdate.revealing === false && afterSecondUpdate.anims === 0 &&
      afterSecondUpdate.label === '1.37 kΩ',
      'update() during the reveal finishes it at once and later updates never replay it', {
        beforeRevealUpdate, afterRevealUpdate, afterSecondUpdate
      });
    check(errors.length === 0, 'No console or page errors during playback/hidden-tab checks', errors);

    /* ============================================================ */
    section('5 · Reduced motion: skip reveal, stop playback, instant emphasis');
    // Dynamic toggle while replay is running.
    await selectSample(page, '1000-1000');
    await page.waitForTimeout(40);
    await page.locator('.rc-play').click();
    await page.waitForTimeout(260);
    const beforeReduce = await readPlay(page);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.waitForTimeout(80);
    const reducedDuringPlay = await readPlay(page);
    const reducedStyles = await page.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const trace = root.querySelector('[data-trace="in"]');
      return {
        inTransition: getComputedStyle(trace).transitionDuration,
        traceAnims: root.querySelector('.rc-traces').getAnimations().length,
        revealing: root.classList.contains('is-revealing'),
        playTitle: root.querySelector('[data-ref="play"]').title
      };
    });
    check(beforeReduce.state === 'playing' && reducedDuringPlay.label === 'Play one cycle' && reducedDuringPlay.disabled === true &&
      reducedDuringPlay.rafPending === 0 && reducedDuringPlay.state !== 'playing' &&
      /Reduced motion/.test(reducedDuringPlay.hint) && /reduced motion/i.test(reducedStyles.playTitle),
      'Turning on reduced motion stops replay, disables Play and explains why', { reducedDuringPlay, reducedStyles });
    check(reducedStyles.inTransition === '0s' && reducedStyles.traceAnims === 0,
      'Reduced motion removes CSS transitions and animations', reducedStyles);
    const rafBeforeDisabledClick = await page.evaluate(() => Object.assign({}, window.__rcTest.raf));
    await page.evaluate(() => document.querySelector('[data-ref="play"]').click());
    await page.waitForTimeout(120);
    const rafAfterDisabledClick = await page.evaluate(() => Object.assign({}, window.__rcTest.raf));
    const afterDisabledClick = await readPlay(page);
    check(afterDisabledClick.state !== 'playing' && rafAfterDisabledClick.scheduled === rafBeforeDisabledClick.scheduled && rafAfterDisabledClick.pending === 0,
      'Disabled Play cannot start a RAF loop under reduced motion', { rafBeforeDisabledClick, rafAfterDisabledClick });
    // Cursor interaction still works (user controlled, not animation).
    const rGeom = (await readState(page)).data;
    const rBox = await page.locator('.rc-plot-wrap').boundingBox();
    await page.mouse.move(rBox.x + Number(rGeom.plotLeft) + Number(rGeom.plotWidth) * 0.25, rBox.y + Number(rGeom.plotTop) + Number(rGeom.plotHeight) / 2);
    const reducedCursor = await readState(page);
    const reducedCursorIdx = Number(reducedCursor.cursor.index);
    check(reducedCursorIdx >= 250 && reducedCursorIdx <= 262 &&
      reducedCursor.readouts.vin === expectedReadouts(SAMPLES['1000-1000'], reducedCursorIdx).vin,
      'Cursor inspection still works under reduced motion (no animation involved)', reducedCursor.cursor.index);
    // Turn reduced motion back off: controls return, nothing replays.
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await page.waitForTimeout(80);
    const backToNormal = await readPlay(page);
    const backToNormalStyles = await page.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      return {
        inTransition: getComputedStyle(root.querySelector('[data-trace="in"]')).transitionDuration,
        revealing: root.classList.contains('is-revealing'),
        anims: root.querySelector('.rc-traces').getAnimations().length
      };
    });
    check(backToNormal.disabled === false && backToNormal.label === 'Play one cycle' && !/Reduced motion/.test(backToNormal.hint) &&
      backToNormalStyles.revealing === false && backToNormalStyles.anims === 0 && backToNormalStyles.inTransition === '0.16s',
      'Leaving reduced motion re-enables controls without replaying the reveal', { backToNormal, backToNormalStyles });

    // Fresh context with prefers-reduced-motion: reduce from the start.
    const reducedContext = await browser.newContext({
      viewport: { width: 1366, height: 768 },
      deviceScaleFactor: 1,
      reducedMotion: 'reduce'
    });
    await reducedContext.addInitScript(installProbes);
    const reducedPage = await reducedContext.newPage();
    const reducedErrors = [];
    trackErrors(reducedPage, reducedErrors);
    await reducedPage.goto(baseUrl + '/tmp/preview.html', { waitUntil: 'domcontentloaded' });
    await reducedPage.waitForSelector('[data-s1="instruments"]');
    const reducedBoot = await reducedPage.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const traces = root.querySelector('.rc-traces');
      const edge = root.querySelector('.rc-sweep-edge');
      const play = root.querySelector('[data-ref="play"]');
      const inn = root.querySelector('[data-trace="in"]');
      return {
        revealing: root.classList.contains('is-revealing'),
        traceAnims: traces.getAnimations().length,
        edgeAnims: edge.getAnimations().length,
        clip: getComputedStyle(traces).clipPath,
        playDisabled: play.disabled,
        playState: play.dataset.state,
        hint: root.querySelector('[data-ref="hint"]').textContent,
        transition: getComputedStyle(inn).transitionDuration,
        traceVisible: root.querySelector('[data-trace="out"]').getBoundingClientRect().width > 100,
        rafPending: window.__rcTest.raf.pending
      };
    });
    await reducedPage.waitForTimeout(650);
    const reducedStill = await reducedPage.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      return {
        revealing: root.classList.contains('is-revealing'),
        traceAnims: root.querySelector('.rc-traces').getAnimations().length,
        clip: getComputedStyle(root.querySelector('.rc-traces')).clipPath,
        rafScheduled: window.__rcTest.raf.scheduled,
        playDisabled: root.querySelector('[data-ref="play"]').disabled
      };
    });
    check(!reducedBoot.revealing && reducedBoot.traceAnims === 0 && reducedBoot.edgeAnims === 0 && reducedBoot.clip === 'none' &&
      reducedBoot.traceVisible, 'Reduced-motion mount skips the reveal and shows the traces immediately', reducedBoot);
    check(reducedBoot.playDisabled && reducedBoot.playState === 'idle' && /Reduced motion/.test(reducedBoot.hint) &&
      reducedBoot.transition === '0s' && !reducedStill.revealing && reducedStill.traceAnims === 0 && reducedStill.playDisabled,
      'Reduced-motion mount disables playback, removes transitions and stays still', { reducedBoot, reducedStill });
    await reducedPage.locator('[data-probe="in"]').click();
    await reducedPage.waitForTimeout(30);
    const reducedEmphasis = await reducedPage.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      return {
        probe: root.getAttribute('data-probe'),
        inOpacity: parseFloat(getComputedStyle(root.querySelector('[data-trace="in"]')).opacity),
        outOpacity: parseFloat(getComputedStyle(root.querySelector('[data-trace="out"]')).opacity),
        haloIn: parseFloat(getComputedStyle(root.querySelector('.rc-node-in .rc-node-halo')).opacity)
      };
    });
    check(reducedEmphasis.probe === 'in' && reducedEmphasis.inOpacity > 0.99 && reducedEmphasis.outOpacity < 0.72 && reducedEmphasis.outOpacity > 0.5 && reducedEmphasis.haloIn > 0.8,
      'Probe emphasis switches instantly without motion under reduced motion', reducedEmphasis);
    await reducedPage.locator('[data-probe="out"]').click();
    const rPageBox = await reducedPage.locator('.rc-plot-wrap').boundingBox();
    await reducedPage.mouse.move(rPageBox.x + rPageBox.width * 0.45, rPageBox.y + rPageBox.height * 0.5);
    await reducedPage.waitForTimeout(40);
    await snapComponent(reducedPage, 'reduced-motion-1366.png');
    check(reducedErrors.length === 0, 'No console or page errors in reduced-motion context', reducedErrors);
    metric('reducedMotion', { boot: reducedBoot, still: reducedStill, emphasis: reducedEmphasis });
    await reducedContext.close();

    /* ============================================================ */
    section('6 · update() semantics, onProbe callback, bad data, small data');
    await page.setViewportSize({ width: 1366, height: 768 });
    await selectSample(page, '1000-1000');
    await page.waitForTimeout(60);
    await page.evaluate(() => window.scrollTo(0, 0));

    await page.locator('.rc-play').focus();
    const focusBefore = await page.evaluate(() => ({
      active: document.activeElement.className,
      index: Number(document.querySelector('[data-s1="instruments"]').getAttribute('data-cursor-index'))
    }));
    await selectSample(page, '2200-1000');
    await page.waitForTimeout(60);
    const focusAfter = await page.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      return {
        active: document.activeElement.className,
        index: Number(root.getAttribute('data-cursor-index')),
        revealing: root.classList.contains('is-revealing'),
        anims: root.querySelector('.rc-traces').getAnimations().length,
        labels: {
          r: root.querySelector('[data-ref="rVal"]').textContent,
          c: root.querySelector('[data-ref="cVal"]').textContent,
          v: root.querySelector('[data-ref="vVal"]').textContent
        },
        readouts: {
          time: root.querySelector('[data-ref="timeVal"]').textContent,
          unit: root.querySelector('[data-ref="timeUnit"]').textContent,
          vin: root.querySelector('[data-ref="inVal"]').textContent,
          vout: root.querySelector('[data-ref="outVal"]').textContent
        }
      };
    });
    const focusExp = expectedReadouts(SAMPLES['2200-1000'], focusAfter.index);
    check(focusBefore.active.includes('rc-play') && focusAfter.active.includes('rc-play'),
      'update() keeps keyboard focus on the transport button', { before: focusBefore.active, after: focusAfter.active });
    check(focusAfter.index === focusBefore.index && focusAfter.labels.r === '2.2 kΩ' &&
      focusAfter.readouts.vin === focusExp.vin && focusAfter.readouts.vout === focusExp.vout &&
      !focusAfter.revealing && focusAfter.anims === 0,
      'update() swaps data at the same cursor index without replaying reveal or dropping focus', { focusBefore, focusAfter });

    const baseline = await page.evaluate(() => ({
      rafScheduled: window.__rcTest.raf.scheduled,
      rafPending: window.__rcTest.raf.pending,
      roLive: window.__rcTest.ro.live,
      roTotal: window.__rcTest.ro.total,
      mqlLive: window.__rcTest.mql.live,
      mqlTotal: window.__rcTest.mql.total,
      visibility: window.__rcTest.visibility.count()
    }));

    const cbId = await page.evaluate(() => window.__rcHarness.make(760, { snapshot: window.S1_FIXTURE.samples['1000-1000'], probe: 'out' }));
    const cbSelector = '#' + cbId;
    await page.waitForTimeout(700);
    const buttonSemantics = await page.evaluate(selector => {
      const root = document.querySelector(selector + ' .rc-inst');
      return Array.from(root.querySelectorAll('button')).map(button => ({
        type: button.getAttribute('type'), tag: button.tagName,
        name: button.getAttribute('aria-label') || button.textContent.trim(),
        pressed: button.getAttribute('aria-pressed')
      }));
    }, cbSelector);
    check(buttonSemantics.length === 3 && buttonSemantics.every(item => item.tag === 'BUTTON' && item.type === 'button') &&
      buttonSemantics[0].pressed === 'false' && buttonSemantics[1].pressed === 'true' && buttonSemantics[2].pressed === null,
      'Probe controls are native type=button elements with accessible names and pressed state', buttonSemantics);

    await page.locator(cbSelector + ' [data-probe="in"]').click();
    let cbCalls = await page.evaluate(id => window.__rcHarness.get(id).calls.slice(), cbId);
    let cbState = await readState(page, cbSelector);
    check(JSON.stringify(cbCalls) === JSON.stringify(['in']) && cbState.probe === 'in' && cbState.pressed.in === 'true' && cbState.pressed.out === 'false',
      'Clicking IN calls onProbe("in") and updates selection', { calls: cbCalls, probe: cbState.probe });
    await page.locator(cbSelector + ' [data-probe="out"]').focus();
    await page.keyboard.press('Enter');
    await page.locator(cbSelector + ' [data-probe="in"]').focus();
    await page.keyboard.press('Space');
    cbCalls = await page.evaluate(id => window.__rcHarness.get(id).calls.slice(), cbId);
    cbState = await readState(page, cbSelector);
    check(JSON.stringify(cbCalls) === JSON.stringify(['in', 'out', 'in']) && cbState.probe === 'in',
      'Enter and Space on focused probe buttons fire onProbe like click', cbCalls);
    await page.evaluate(id => {
      const entry = window.__rcHarness.get(id);
      entry.instrument.update({ snapshot: window.S1_FIXTURE.samples['2200-1000'], probe: 'out' });
      entry.instrument.update({ snapshot: window.S1_FIXTURE.samples['2200-1000'], probe: 'not-a-node' });
    }, cbId);
    cbCalls = await page.evaluate(id => window.__rcHarness.get(id).calls.slice(), cbId);
    cbState = await readState(page, cbSelector);
    check(cbCalls.length === 3 && cbState.probe === 'out' && cbState.pressed.out === 'true' && cbState.labels.r === '2.2 kΩ',
      'update() changes probe/data without firing onProbe; unknown probes are ignored', { calls: cbCalls, probe: cbState.probe, labels: cbState.labels });
    await page.evaluate(id => {
      window.__rcHarness.get(id).instrument.update({ snapshot: window.S1_FIXTURE.samples['1000-1000'], probe: 'out' });
    }, cbId);
    await page.waitForTimeout(50);
    const validHeight = await page.evaluate(selector => {
      const root = document.querySelector(selector + ' .rc-inst');
      return root.getBoundingClientRect().height;
    }, cbSelector);

    const baseMeta = { resistance_ohm: 1000, capacitance_f: 1e-7, frequency_hz: 1000, input_vpp: 2 };
    const badCases = [
      { name: 'null snapshot', snapshot: null, state: 'empty', labels: { r: '—', c: '—', v: '—' } },
      {
        name: 'metadata without arrays',
        snapshot: { resistance_ohm: 2200, capacitance_f: 1e-7, frequency_hz: 1000, input_vpp: 2 },
        state: 'empty', labels: { r: '2.2 kΩ', c: '100 nF', v: '2 Vpp · 1 kHz' }
      },
      {
        name: 'scalar drive/wave instead of waveform',
        snapshot: Object.assign({}, baseMeta, { drive: 2.0, wave: 1.69 }),
        state: 'empty', labels: EXPECTED_LABELS['1000-1000']
      },
      {
        name: 'single sample pair',
        snapshot: Object.assign({}, baseMeta, { drive: [[0, 0]], wave: [[0, 0]] }),
        state: 'empty', labels: EXPECTED_LABELS['1000-1000']
      },
      {
        name: 'sample count mismatch',
        snapshot: Object.assign({}, baseMeta, {
          drive: [[0, 0], [0.001, 1], [0.002, 0.5]], wave: [[0, 0], [0.001, 0.9]]
        }),
        state: 'invalid', labels: EXPECTED_LABELS['1000-1000']
      },
      {
        name: 'non-finite OUT sample',
        snapshot: Object.assign({}, baseMeta, { drive: [[0, 0], [0.001, 1]], wave: [[0, 0], [0.001, NaN]] }),
        state: 'invalid', labels: EXPECTED_LABELS['1000-1000']
      },
      {
        name: 'unsorted sample times',
        snapshot: Object.assign({}, baseMeta, {
          drive: [[0, 0], [0.001, 1], [0.0005, 0.5]], wave: [[0, 0], [0.001, 0.9], [0.0005, 0.45]]
        }),
        state: 'invalid', labels: EXPECTED_LABELS['1000-1000']
      },
      {
        name: 'mismatched IN/OUT time axes',
        snapshot: Object.assign({}, baseMeta, { drive: [[0, 0], [0.001, 1]], wave: [[0, 0], [0.002, 0.9]] }),
        state: 'invalid', labels: EXPECTED_LABELS['1000-1000']
      },
      {
        name: 'empty arrays',
        snapshot: Object.assign({}, baseMeta, { drive: [], wave: [] }),
        state: 'empty', labels: EXPECTED_LABELS['1000-1000']
      }
    ];
    const badResults = [];
    for (const item of badCases) {
      const result = await page.evaluate(({ selector, snapshot }) => {
        const entry = window.__rcHarness.get(selector.slice(1));
        entry.instrument.update({ snapshot, probe: 'out' });
        const root = entry.host.querySelector('.rc-inst');
        const plotWrap = root.querySelector('.rc-plot-wrap');
        const emptyTitle = root.querySelector('[data-ref="emptyTitle"]');
        const emptyDetail = root.querySelector('[data-ref="emptyDetail"]');
        const emptyMsg = root.querySelector('[data-ref="emptyMsg"]');
        const wrapRect = plotWrap.getBoundingClientRect();
        const titleRect = emptyTitle.getBoundingClientRect();
        const detailRect = emptyDetail.getBoundingClientRect();
        const traces = root.querySelector('[data-ref="traces"]');
        const cursor = root.querySelector('[data-ref="cursor"]');
        const play = root.querySelector('[data-ref="play"]');
        return {
          dataState: root.getAttribute('data-data-state'),
          samples: root.getAttribute('data-samples'),
          labels: {
            r: root.querySelector('[data-ref="rVal"]').textContent,
            c: root.querySelector('[data-ref="cVal"]').textContent,
            v: root.querySelector('[data-ref="vVal"]').textContent
          },
          sub: root.querySelector('[data-ref="scopeSub"]').textContent,
          readouts: {
            time: root.querySelector('[data-ref="timeVal"]').textContent,
            unit: root.querySelector('[data-ref="timeUnit"]').textContent,
            vin: root.querySelector('[data-ref="inVal"]').textContent,
            vout: root.querySelector('[data-ref="outVal"]').textContent
          },
          playDisabled: play.disabled,
          playLabel: root.querySelector('[data-ref="playLabel"]').textContent,
          playState: play.dataset.state,
          hint: root.querySelector('[data-ref="hint"]').textContent,
          emptyDisplay: emptyMsg.style.display,
          emptyTitle: emptyTitle.textContent,
          emptyDetail: emptyDetail.textContent,
          emptyTitleBox: { l: titleRect.left, r: titleRect.right, t: titleRect.top, b: titleRect.bottom, w: titleRect.width, h: titleRect.height },
          emptyDetailBox: { l: detailRect.left, r: detailRect.right, t: detailRect.top, b: detailRect.bottom, w: detailRect.width, h: detailRect.height },
          wrapBox: { l: wrapRect.left, r: wrapRect.right, t: wrapRect.top, b: wrapRect.bottom },
          plotRole: plotWrap.getAttribute('role'),
          plotTabindex: plotWrap.getAttribute('tabindex'),
          plotDisabled: plotWrap.getAttribute('aria-disabled'),
          plotLabel: plotWrap.getAttribute('aria-label'),
          plotNow: plotWrap.getAttribute('aria-valuenow'),
          tracesDisplay: traces.style.display,
          pathOut: root.querySelector('[data-trace="out"]').getAttribute('d'),
          pathIn: root.querySelector('[data-trace="in"]').getAttribute('d'),
          cursorDisplay: cursor.style.display,
          gridCount: root.querySelectorAll('.rc-grid-line').length,
          zeroX1: Number(root.querySelector('[data-ref="zeroLine"]').getAttribute('x1')),
          zeroX2: Number(root.querySelector('[data-ref="zeroLine"]').getAttribute('x2')),
          rootHeight: root.getBoundingClientRect().height,
          revealing: root.classList.contains('is-revealing'),
          traceAnims: traces.getAnimations().length,
          badTokens: /NaN|undefined|Infinity/.test(root.innerHTML),
          rootOverflow: root.scrollWidth > root.clientWidth + 1,
          rafPending: window.__rcTest.raf.pending
        };
      }, { selector: cbSelector, snapshot: item.snapshot });
      const titleInside = result.emptyTitleBox.w > 0 && result.emptyTitleBox.l >= result.wrapBox.l - 0.5 &&
        result.emptyTitleBox.r <= result.wrapBox.r + 0.5 && result.emptyTitleBox.t >= result.wrapBox.t - 0.5 &&
        result.emptyTitleBox.b <= result.wrapBox.b + 0.5;
      const detailInside = result.emptyDetailBox.w > 0 && result.emptyDetailBox.l >= result.wrapBox.l - 0.5 &&
        result.emptyDetailBox.r <= result.wrapBox.r + 0.5 && result.emptyDetailBox.t >= result.wrapBox.t - 0.5 &&
        result.emptyDetailBox.b <= result.wrapBox.b + 0.5;
      const ok = result.dataState === item.state &&
        result.pathOut === '' && result.pathIn === '' && result.tracesDisplay === 'none' && result.cursorDisplay === 'none' &&
        result.emptyDisplay !== 'none' && result.emptyTitle.length > 0 && result.emptyDetail.length > 0 &&
        titleInside && detailInside &&
        result.readouts.time === '—' && result.readouts.unit === '' && result.readouts.vin === '—' && result.readouts.vout === '—' &&
        result.playDisabled === true && result.playLabel === 'Play one cycle' && result.playState === 'idle' &&
        result.plotRole === 'img' && result.plotTabindex === '-1' && result.plotDisabled === 'true' && result.plotNow === null &&
        result.gridCount >= 4 && result.zeroX2 > result.zeroX1 && !result.badTokens && !result.rootOverflow &&
        Math.abs(result.rootHeight - validHeight) < 4 && !result.revealing && result.traceAnims === 0 &&
        result.labels.r === item.labels.r && result.labels.c === item.labels.c && result.labels.v === item.labels.v && result.rafPending === 0;
      badResults.push({ name: item.name, actual: result, ok });
      check(ok, 'Bad data handled honestly: ' + item.name, { dataState: result.dataState, labels: result.labels, title: result.emptyTitle, detail: result.emptyDetail, height: result.rootHeight, validHeight });
      if (item.name === 'scalar drive/wave instead of waveform') {
        await page.locator(cbSelector + ' .rc-inst').scrollIntoViewIfNeeded();
        await snapComponent(page, 'empty-state-760.png', cbSelector + ' .rc-inst');
      }
    }
    metric('badData', badResults.map(item => ({
      name: item.name, ok: item.ok, state: item.actual.dataState, title: item.actual.emptyTitle, detail: item.actual.emptyDetail,
      height: item.actual.rootHeight, readouts: item.actual.readouts
    })));

    // Empty state still lets the learner change probes, and stays honest at 360 px.
    await page.locator(cbSelector + ' [data-probe="in"]').click();
    const emptyProbe = await readState(page, cbSelector);
    const callsAfterEmptyProbe = await page.evaluate(id => window.__rcHarness.get(id).calls.slice(), cbId);
    check(emptyProbe.probe === 'in' && emptyProbe.pressed.in === 'true' && callsAfterEmptyProbe[callsAfterEmptyProbe.length - 1] === 'in',
      'Probe selection remains available and calls onProbe when data is unavailable', { probe: emptyProbe.probe, calls: callsAfterEmptyProbe });
    const narrowEmpty = await page.evaluate(id => {
      const entry = window.__rcHarness.get(id);
      entry.wrap.style.width = '340px';
      entry.instrument.update({ snapshot: null, probe: 'out' });
      const root = entry.host.querySelector('.rc-inst');
      const plot = root.querySelector('.rc-plot-wrap').getBoundingClientRect();
      const detail = root.querySelector('[data-ref="emptyDetail"]').getBoundingClientRect();
      const title = root.querySelector('[data-ref="emptyTitle"]').getBoundingClientRect();
      const doc = document.documentElement;
      return {
        detailInside: detail.left >= plot.left - 0.5 && detail.right <= plot.right + 0.5 && detail.width > 0,
        titleInside: title.left >= plot.left - 0.5 && title.right <= plot.right + 0.5 && title.width > 0,
        rootOverflow: root.scrollWidth > root.clientWidth + 1,
        docOverflow: doc.scrollWidth > window.innerWidth + 0.5,
        plotWidth: plot.width
      };
    }, cbId);
    check(narrowEmpty.detailInside && narrowEmpty.titleInside && !narrowEmpty.rootOverflow && !narrowEmpty.docOverflow && narrowEmpty.plotWidth > 250,
      'Empty-state message fits a 340 px host without overflow', narrowEmpty);
    await page.evaluate(id => {
      const entry = window.__rcHarness.get(id);
      entry.wrap.style.width = '760px';
      entry.instrument.update({ snapshot: window.S1_FIXTURE.samples['1000-1000'], probe: 'out' });
    }, cbId);
    await page.waitForTimeout(60);
    const recovered = await readState(page, cbSelector);
    const recoveredHost = await page.evaluate(selector => {
      const root = document.querySelector(selector + ' .rc-inst');
      return {
        revealing: root.classList.contains('is-revealing'),
        anims: root.querySelector('.rc-traces').getAnimations().length,
        pathOutLength: (root.querySelector('[data-trace="out"]').getAttribute('d').match(/[ML]/g) || []).length,
        playDisabled: root.querySelector('[data-ref="play"]').disabled,
        height: root.getBoundingClientRect().height
      };
    }, cbSelector);
    check(recovered.dataState === 'ok' && recoveredHost.pathOutLength === 1024 && !recoveredHost.revealing &&
      recoveredHost.anims === 0 && recoveredHost.playDisabled === false &&
      recovered.cursor.index === '0' && recovered.readouts.vin === expectedReadouts(SAMPLES['1000-1000'], 0).vin,
      'Recovering from bad data restores traces and controls without a reveal replay', { recovered: recovered.dataState, recoveredHost });

    // Valid → invalid during playback stops playback immediately.
    await page.locator(cbSelector + ' .rc-play').click();
    await page.waitForTimeout(260);
    const cbPlaying = await readPlay(page, cbSelector);
    await page.evaluate(id => {
      window.__rcHarness.get(id).instrument.update({ snapshot: { drive: 1, wave: 1 }, probe: 'out' });
    }, cbId);
    await page.waitForTimeout(60);
    const cbInvalid = await readPlay(page, cbSelector);
    const cbInvalidState = await readState(page, cbSelector);
    await page.waitForTimeout(260);
    const cbInvalidLater = await readPlay(page, cbSelector);
    check(cbPlaying.state === 'playing' && cbPlaying.rafPending === 1 && cbInvalid.label === 'Play one cycle' &&
      cbInvalid.disabled === true && cbInvalid.rafPending === 0 && cbInvalid.rafScheduled === cbInvalidLater.rafScheduled &&
      cbInvalidState.dataState === 'empty' && cbInvalidState.readouts.vin === '—',
      'Updating to invalid data mid-replay stops RAF and returns to empty state', { cbPlaying, cbInvalid, cbInvalidLater });

    // Remove callback host and confirm instrumentation returns to the preview-only baseline.
    await page.evaluate(id => {
      const entry = window.__rcHarness.get(id);
      entry.instrument.destroy();
      const emptyAfterDestroy = entry.host.children.length === 0;
      entry.instrument.destroy();
      entry.instrument.update({ snapshot: window.S1_FIXTURE.samples['1000-1000'], probe: 'in' });
      const stillEmpty = entry.host.children.length === 0;
      window.__rcDestroyChecks = { emptyAfterDestroy, stillEmpty };
      window.__rcHarness.remove(id);
    }, cbId);
    const destroyChecks = await page.evaluate(() => window.__rcDestroyChecks);
    const afterCbCleanup = await page.evaluate(() => ({
      rafPending: window.__rcTest.raf.pending,
      roLive: window.__rcTest.ro.live,
      mqlLive: window.__rcTest.mql.live,
      visibility: window.__rcTest.visibility.count(),
      roots: document.querySelectorAll('.rc-inst').length
    }));
    check(destroyChecks.emptyAfterDestroy && destroyChecks.stillEmpty && afterCbCleanup.rafPending === 0 &&
      afterCbCleanup.roLive === baseline.roLive && afterCbCleanup.mqlLive === baseline.mqlLive &&
      afterCbCleanup.visibility === baseline.visibility && afterCbCleanup.roots === 1,
      'destroy() is idempotent, ignores later update() and releases RO, media and visibility listeners',
      { baseline, afterCbCleanup, destroyChecks });

    // Small datasets: plotted honestly with a visible limitation note.
    const smallSource = SAMPLES['1000-1000'];
    const makeSlice = count => Object.assign({}, baseMeta, {
      drive: smallSource.drive.slice(0, count), wave: smallSource.wave.slice(0, count)
    });
    await page.evaluate(snapshot => { window.__rcSmallSample = snapshot; }, makeSlice(12));
    const smallId = await page.evaluate(snapshot => window.__rcHarness.make(760, { snapshot, probe: 'out' }), makeSlice(12));
    const smallSelector = '#' + smallId;
    await page.waitForTimeout(650);
    const smallState = await readState(page, smallSelector);
    check(smallState.dataState === 'small' && smallState.data.samples === '12' &&
      /limited data \(12 samples\)/.test(smallState.sub) && /Limited data/.test(smallState.hint) &&
      smallState.play.disabled === false && smallState.plot.role === 'slider',
      '12-sample record is flagged as limited data while staying inspectable', { dataState: smallState.dataState, sub: smallState.sub, hint: smallState.hint });
    await page.locator(smallSelector + ' .rc-inst').scrollIntoViewIfNeeded();
    await snapComponent(page, 'small-data-760.png', smallSelector + ' .rc-inst');
    const smallMapping2 = await page.evaluate(selector => {
      const root = document.querySelector(selector + ' .rc-inst');
      const sample = window.__rcSmallSample;
      const data = root.dataset;
      const parse = d => {
        const points = [];
        const re = /[ML](-?[\d.]+) (-?[\d.]+)/g;
        let match;
        while ((match = re.exec(d))) points.push([parseFloat(match[1]), parseFloat(match[2])]);
        return points;
      };
      const pts = parse(root.querySelector('[data-trace="out"]').getAttribute('d'));
      let maxErr = 0;
      const n = sample.drive.length;
      for (let i = 0; i < n; i += 1) {
        const x = +data.plotLeft + ((sample.drive[i][0] - +data.tmin) / (+data.tmax - +data.tmin)) * +data.plotWidth;
        const y = +data.plotTop + ((+data.vmax - sample.wave[i][1]) / (2 * +data.vmax)) * +data.plotHeight;
        maxErr = Math.max(maxErr, Math.abs(pts[i][0] - x), Math.abs(pts[i][1] - y));
      }
      return { count: pts.length, maxErr };
    }, smallSelector);
    check(smallMapping2.count === 12 && smallMapping2.maxErr < 0.02,
      'Small record connects only the 12 real samples on the shared mapping', smallMapping2);
    await page.locator(smallSelector + ' .rc-play').click();
    await page.waitForFunction(selector => document.querySelector(selector + ' .rc-inst [data-ref="play"]').dataset.state === 'done', smallSelector, { timeout: 4000 });
    const smallDone = await readState(page, smallSelector);
    const smallExp = expectedReadouts(makeSlice(12), 11);
    check(smallDone.cursor.index === '11' && smallDone.readouts.vin === smallExp.vin && smallDone.readouts.vout === smallExp.vout &&
      smallDone.play.label === 'Play one cycle' && smallDone.play.state === 'done',
      'Small record replay covers the available samples and ends on the last one', { cursor: smallDone.cursor.index, readouts: smallDone.readouts });
    await page.evaluate(snapshot => {
      const entry = window.__rcHarness.get(window.__rcHarness.hosts[window.__rcHarness.hosts.length - 1].id);
      entry.instrument.update({ snapshot, probe: 'out' });
    }, makeSlice(127));
    await page.waitForTimeout(50);
    const state127 = await readState(page, smallSelector);
    await page.evaluate(snapshot => {
      const entry = window.__rcHarness.get(window.__rcHarness.hosts[window.__rcHarness.hosts.length - 1].id);
      entry.instrument.update({ snapshot, probe: 'out' });
    }, makeSlice(128));
    await page.waitForTimeout(50);
    const state128 = await readState(page, smallSelector);
    check(state127.dataState === 'small' && state127.data.samples === '127' && state128.dataState === 'ok' &&
      state128.data.samples === '128' && state128.sub === 'Simulated' && state128.cursor.index === '11',
      '128-sample boundary switches from limited data to the normal calibrated view', {
        n127: { dataState: state127.dataState, samples: state127.data.samples },
        n128: { dataState: state128.dataState, samples: state128.data.samples, sub: state128.sub, cursor: state128.cursor.index }
      });
    await page.evaluate(id => window.__rcHarness.remove(id), smallId);
    const afterSmall = await page.evaluate(() => ({
      rafPending: window.__rcTest.raf.pending,
      roLive: window.__rcTest.ro.live,
      mqlLive: window.__rcTest.mql.live,
      visibility: window.__rcTest.visibility.count(),
      roots: document.querySelectorAll('.rc-inst').length
    }));
    check(afterSmall.rafPending === 0 && afterSmall.roLive === baseline.roLive && afterSmall.mqlLive === baseline.mqlLive &&
      afterSmall.visibility === baseline.visibility && afterSmall.roots === 1,
      'Small-data host cleans up all observers and document listeners on destroy', { baseline, afterSmall });
    metric('smallData', { state12: { dataState: smallState.dataState, sub: smallState.sub, hint: smallState.hint }, mapping: smallMapping2, done: { cursor: smallDone.cursor.index, readouts: smallDone.readouts }, state127: state127.dataState, state128: state128.dataState });
    check(errors.length === 0, 'No console or page errors during update/bad-data/small-data checks', errors);

    /* ============================================================ */
    section('7 · two simultaneous hosts, destroy and repeated cleanup');
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.evaluate(() => window.scrollTo(0, 0));
    const pairIds = await page.evaluate(() => [
      window.__rcHarness.make(760, { snapshot: window.S1_FIXTURE.samples['1000-100'], probe: 'out' }),
      window.__rcHarness.make(760, { snapshot: window.S1_FIXTURE.samples['1370-1450'], probe: 'in' })
    ]);
    const selA = '#' + pairIds[0];
    const selB = '#' + pairIds[1];
    const bothRevealing = await page.evaluate(({ a, b }) => [a, b].map(selector => {
      const root = document.querySelector(selector + ' .rc-inst');
      return { revealing: root.classList.contains('is-revealing'), anims: root.querySelector('.rc-traces').getAnimations().length };
    }), { a: selA, b: selB });
    check(bothRevealing.every(item => item.revealing && item.anims === 1), 'Two simultaneous mounts each run their own reveal', bothRevealing);
    await page.waitForTimeout(750);
    const pairInitial = await page.evaluate(({ a, b }) => [a, b].map(selector => {
      const root = document.querySelector(selector + ' .rc-inst');
      const ids = Array.from(root.querySelectorAll('[id]')).map(element => element.id);
      const described = root.querySelector('.rc-plot-wrap').getAttribute('aria-describedby');
      const hint = root.querySelector('[data-ref="hint"]');
      return {
        revealing: root.classList.contains('is-revealing'),
        labels: { r: root.querySelector('[data-ref="rVal"]').textContent, v: root.querySelector('[data-ref="vVal"]').textContent },
        probe: root.getAttribute('data-probe'),
        pressed: { in: root.querySelector('[data-probe="in"]').getAttribute('aria-pressed'), out: root.querySelector('[data-probe="out"]').getAttribute('aria-pressed') },
        cursor: Number(root.getAttribute('data-cursor-index')),
        ids, described, hintId: hint.id, describedResolves: root.querySelector('#' + described) === hint
      };
    }), { a: selA, b: selB });
    check(pairInitial.every(item => !item.revealing), 'Both reveals finish independently', pairInitial);
    check(pairInitial[0].labels.r === '1 kΩ' && pairInitial[0].labels.v === '2 Vpp · 100 Hz' &&
      pairInitial[1].labels.r === '1.37 kΩ' && pairInitial[1].labels.v === '2 Vpp · 1.45 kHz' &&
      pairInitial[0].probe === 'out' && pairInitial[1].probe === 'in' &&
      pairInitial[0].pressed.out === 'true' && pairInitial[1].pressed.in === 'true',
      'Two hosts keep independent snapshot labels and probe selection', pairInitial);
    check(pairInitial.every(item => item.ids.length === 1 && /^rc-hint-\d+$/.test(item.ids[0])) &&
      pairInitial[0].ids[0] !== pairInitial[1].ids[0] && pairInitial.every(item => item.describedResolves),
      'Each host gets a unique hint id and its aria-describedby resolves locally', pairInitial);

    // Hover host A only.
    const timesA100 = sampleTimes(SAMPLES['1000-100']);
    const expectedHoverA = nearestIndex(timesA100, timesA100[timesA100.length - 1] * 0.3);
    const timesB1450 = sampleTimes(SAMPLES['1370-1450']);
    const expectedHoverB = nearestIndex(timesB1450, timesB1450[timesB1450.length - 1] * 0.55);
    await page.locator(selA + ' .rc-plot-wrap').scrollIntoViewIfNeeded();
    const boxA = await page.locator(selA + ' .rc-plot-wrap').boundingBox();
    const geomA = (await readState(page, selA)).data;
    await page.mouse.move(boxA.x + Number(geomA.plotLeft) + Number(geomA.plotWidth) * 0.3, boxA.y + Number(geomA.plotTop) + Number(geomA.plotHeight) / 2);
    const hoverPair = await Promise.all([readState(page, selA), readState(page, selB)]);
    check(Math.abs(Number(hoverPair[0].cursor.index) - expectedHoverA) <= 1 && hoverPair[1].cursor.index === '0',
      'Pointer hover in host A leaves host B at its own cursor', { a: hoverPair[0].cursor.index, expected: expectedHoverA, b: hoverPair[1].cursor.index });
    const hoveredAIndex = hoverPair[0].cursor.index;

    // Keyboard in host B only.
    await page.locator(selB + ' .rc-plot-wrap').scrollIntoViewIfNeeded();
    await page.locator(selB + ' .rc-plot-wrap').focus();
    await page.keyboard.press('End');
    const keyPair = await Promise.all([readState(page, selA), readState(page, selB)]);
    check(keyPair[1].cursor.index === '1023' && keyPair[0].cursor.index === hoveredAIndex,
      'Keyboard End in host B moves only host B', { a: keyPair[0].cursor.index, b: keyPair[1].cursor.index });

    // Probe callbacks stay local.
    await page.locator(selA + ' [data-probe="in"]').click();
    await page.locator(selA + ' [data-probe="out"]').click();
    const probePair = await Promise.all([
      page.evaluate(id => window.__rcHarness.get(id).calls.slice(), pairIds[0]),
      page.evaluate(id => window.__rcHarness.get(id).calls.slice(), pairIds[1]),
      readState(page, selA), readState(page, selB)
    ]);
    check(JSON.stringify(probePair[0]) === JSON.stringify(['in', 'out']) && probePair[1].length === 0 &&
      probePair[2].probe === 'out' && probePair[3].probe === 'in' && probePair[2].pressed.out === 'true' && probePair[3].pressed.in === 'true',
      'Probe activation calls only that host’s onProbe callback', { callsA: probePair[0], callsB: probePair[1] });

    // Playback in host B only.
    await page.locator(selB + ' .rc-play').click();
    await page.waitForTimeout(320);
    const playPair = await Promise.all([readPlay(page, selA), readPlay(page, selB)]);
    const rafPair = await page.evaluate(() => window.__rcTest.raf.pending);
    check(playPair[1].state === 'playing' && playPair[1].index > 5 && playPair[0].state === 'idle' &&
      playPair[0].index === Number(hoveredAIndex) && rafPair === 1,
      'Replay in host B runs one RAF chain and leaves host A untouched', { a: playPair[0], b: playPair[1], rafPending: rafPair });
    await page.locator(selB + ' .rc-play').click();
    await page.waitForTimeout(60);
    const hostBPaused = await readPlay(page, selB);
    check(hostBPaused.state === 'paused' && hostBPaused.rafPending === 0, 'Host B pauses independently', hostBPaused);

    // Destroy host A: idempotent; host B remains fully functional.
    const destroyA = await page.evaluate(id => {
      const entry = window.__rcHarness.get(id);
      entry.instrument.destroy();
      const first = entry.host.children.length;
      entry.instrument.destroy();
      entry.instrument.update({ snapshot: null, probe: 'out' });
      return { children: entry.host.children.length, first };
    }, pairIds[0]);
    check(destroyA.children === 0 && destroyA.first === 0, 'Destroying host A removes only its subtree and is idempotent', destroyA);
    await page.locator(selB + ' .rc-plot-wrap').scrollIntoViewIfNeeded();
    const boxB = await page.locator(selB + ' .rc-plot-wrap').boundingBox();
    const geomB = (await readState(page, selB)).data;
    await page.mouse.move(boxB.x + Number(geomB.plotLeft) + Number(geomB.plotWidth) * 0.55, boxB.y + Number(geomB.plotTop) + Number(geomB.plotHeight) / 2);
    const afterDestroyA = await readState(page, selB);
    const hoverBIndex = Number(afterDestroyA.cursor.index);
    const hoverBExpected = expectedReadouts(SAMPLES['1370-1450'], hoverBIndex);
    await page.locator(selB + ' [data-probe="out"]').click();
    const afterProbeClickB = await readState(page, selB);
    await page.locator(selB + ' .rc-play').click();
    await page.waitForTimeout(260);
    const bStillPlays = await readPlay(page, selB);
    const bCalls = await page.evaluate(id => window.__rcHarness.get(id).calls.slice(), pairIds[1]);
    check(Math.abs(hoverBIndex - expectedHoverB) <= 1 && afterDestroyA.readouts.vin === hoverBExpected.vin &&
      afterDestroyA.readouts.vout === hoverBExpected.vout,
      'Host B cursor still hovers and reads exact samples after host A is destroyed', { hoverBIndex, expected: expectedHoverB, readouts: afterDestroyA.readouts });
    check(afterProbeClickB.probe === 'out' && afterProbeClickB.pressed.out === 'true' &&
      JSON.stringify(bCalls) === JSON.stringify(['out']) && bStillPlays.state === 'playing',
      'Host B probes, callbacks and replay survive host A destruction', { probe: afterProbeClickB.probe, bCalls, play: bStillPlays.state });
    await page.evaluate(ids => { ids.forEach(id => window.__rcHarness.remove(id)); }, pairIds);
    const afterPair = await page.evaluate(() => ({
      rafPending: window.__rcTest.raf.pending,
      roLive: window.__rcTest.ro.live,
      mqlLive: window.__rcTest.mql.live,
      visibility: window.__rcTest.visibility.count(),
      roots: document.querySelectorAll('.rc-inst').length
    }));
    check(afterPair.rafPending === 0 && afterPair.roLive === baseline.roLive && afterPair.mqlLive === baseline.mqlLive &&
      afterPair.visibility === baseline.visibility && afterPair.roots === 1,
      'Destroying both hosts releases every observer and listener', { baseline, afterPair });

    // Twenty synchronous mount/destroy cycles on one host.
    const loopBaseline = await page.evaluate(() => ({
      rafPending: window.__rcTest.raf.pending,
      roLive: window.__rcTest.ro.live,
      roTotal: window.__rcTest.ro.total,
      mqlLive: window.__rcTest.mql.live,
      mqlTotal: window.__rcTest.mql.total,
      visibility: window.__rcTest.visibility.count(),
      roots: document.querySelectorAll('.rc-inst').length
    }));
    const loopResult = await page.evaluate(() => {
      const wrap = document.createElement('div');
      wrap.style.width = '700px';
      wrap.style.maxWidth = '100%';
      wrap.style.margin = '16px auto';
      const host = document.createElement('div');
      wrap.appendChild(host);
      document.getElementById('main').appendChild(wrap);
      const keys = ['1000-1000', '2200-1000', '1370-1450', '4700-200'];
      let emptyEveryTime = true;
      for (let i = 0; i < 20; i += 1) {
        const instrument = window.ScopeInstruments.mount(host, {
          snapshot: window.S1_FIXTURE.samples[keys[i % keys.length]],
          probe: i % 2 === 0 ? 'in' : 'out'
        });
        if (i % 3 === 0) instrument.update({ snapshot: window.S1_FIXTURE.samples[keys[(i + 1) % keys.length]], probe: 'out' });
        instrument.destroy();
        instrument.destroy();
        if (host.children.length !== 0) emptyEveryTime = false;
      }
      const after = {
        emptyEveryTime,
        roLive: window.__rcTest.ro.live,
        roTotal: window.__rcTest.ro.total,
        mqlLive: window.__rcTest.mql.live,
        mqlTotal: window.__rcTest.mql.total,
        visibility: window.__rcTest.visibility.count(),
        rafPending: window.__rcTest.raf.pending,
        roots: document.querySelectorAll('.rc-inst').length,
        revealing: document.querySelectorAll('.rc-inst.is-revealing').length
      };
      wrap.remove();
      return after;
    });
    await page.waitForTimeout(700);
    const loopAfterWait = await page.evaluate(() => ({
      rafPending: window.__rcTest.raf.pending,
      rafScheduled: window.__rcTest.raf.scheduled,
      roLive: window.__rcTest.ro.live,
      mqlLive: window.__rcTest.mql.live,
      visibility: window.__rcTest.visibility.count(),
      roots: document.querySelectorAll('.rc-inst').length
    }));
    check(loopResult.emptyEveryTime && loopResult.roTotal - loopBaseline.roTotal === 20 && loopResult.mqlTotal - loopBaseline.mqlTotal === 20 &&
      loopResult.roLive === loopBaseline.roLive && loopResult.mqlLive === loopBaseline.mqlLive && loopResult.visibility === loopBaseline.visibility &&
      loopResult.rafPending === 0 && loopResult.roots === 1 && loopResult.revealing === 0,
      '20 mount/destroy cycles leave no observers, media listeners, visibility listeners or reveal classes', { loopBaseline, loopResult });
    await page.waitForTimeout(80);
    const loopQuiet = await page.evaluate(() => ({ rafPending: window.__rcTest.raf.pending, rafScheduled: window.__rcTest.raf.scheduled }));
    check(loopQuiet.rafPending === 0 && loopQuiet.rafScheduled === loopAfterWait.rafScheduled,
      'No delayed RAF callback fires after the mount/destroy loop', { loopAfterWait, loopQuiet });

    // Preview Unmount button and remount from scratch.
    await page.locator('#testButtons button').filter({ hasText: /^Unmount$/ }).click();
    await page.waitForTimeout(60);
    const afterUnmount = await page.evaluate(() => ({
      rafPending: window.__rcTest.raf.pending,
      roLive: window.__rcTest.ro.live,
      mqlLive: window.__rcTest.mql.live,
      visibility: window.__rcTest.visibility.count(),
      roots: document.querySelectorAll('.rc-inst').length
    }));
    check(afterUnmount.rafPending === 0 && afterUnmount.roots === 0 && afterUnmount.roLive === baseline.roLive - 1 &&
      afterUnmount.mqlLive === baseline.mqlLive - 1 && afterUnmount.visibility === baseline.visibility - 1,
      'Preview Unmount destroys the component and frees every observer/listener', { baseline, afterUnmount });
    await page.evaluate(() => {
      window.__rcRemount = window.ScopeInstruments.mount(document.getElementById('main'), {
        snapshot: window.S1_FIXTURE.samples['1000-1000'], probe: 'out'
      });
    });
    await page.waitForTimeout(700);
    const remounted = await page.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      return {
        exists: !!root,
        revealing: root.classList.contains('is-revealing'),
        anims: root.querySelector('.rc-traces').getAnimations().length,
        labels: root.querySelector('[data-ref="rVal"]').textContent,
        roLive: window.__rcTest.ro.live,
        mqlLive: window.__rcTest.mql.live,
        visibility: window.__rcTest.visibility.count(),
        rafPending: window.__rcTest.raf.pending
      };
    });
    check(remounted.exists && !remounted.revealing && remounted.anims === 0 && remounted.labels === '1 kΩ' &&
      remounted.roLive === baseline.roLive && remounted.mqlLive === baseline.mqlLive &&
      remounted.visibility === baseline.visibility && remounted.rafPending === 0,
      'Fresh remount restores one observer and listener per mount and finishes its reveal', { baseline, remounted });
    metric('lifecycle', { baseline, loopResult, afterUnmount, remounted });
    check(errors.length === 0, 'No console or page errors during lifecycle checks', errors);

    /* ============================================================ */
    section('8 · responsive containers 360–1920, dynamic resize, DPR/zoom, contrast');
    const respPage = await desktop.newPage();
    const respErrors = [];
    trackErrors(respPage, respErrors);
    await respPage.setViewportSize({ width: 1366, height: 768 });
    await respPage.goto(baseUrl + '/tmp/preview.html', { waitUntil: 'domcontentloaded' });
    await respPage.waitForSelector('[data-s1="instruments"]');
    await respPage.waitForFunction(() => !document.querySelector('.rc-inst').classList.contains('is-revealing'), null, { timeout: 3000 });
    await selectSample(respPage, '1000-1000');
    await respPage.waitForTimeout(60);
    await respPage.evaluate(HARNESS_SOURCE);

    const hoverToIndex = async (pg, selector, sample, index) => {
      const state = await readState(pg, selector);
      const data = state.data;
      const box = await pg.locator((selector ? selector + ' ' : '') + '.rc-plot-wrap').first().boundingBox();
      const n = sample.drive.length;
      const frac = index / (n - 1);
      await pg.mouse.move(
        box.x + Number(data.plotLeft) + Number(data.plotWidth) * frac,
        box.y + Number(data.plotTop) + Number(data.plotHeight) / 2
      );
      await pg.waitForTimeout(30);
    };
    await hoverToIndex(respPage, null, SAMPLES['1000-1000'], 384);
    const baseCursor = await readState(respPage);
    const baseIndex = Number(baseCursor.cursor.index);
    check(baseIndex >= 383 && baseIndex <= 385, 'Hover sets a reference cursor before resizing', baseIndex);
    const baseReadout = expectedReadouts(SAMPLES['1000-1000'], baseIndex);

    const viewports = [
      [360, 800], [390, 844], [480, 800], [640, 900], [768, 1024], [900, 900],
      [1039, 900], [1100, 900], [1366, 768], [1600, 900], [1920, 1080]
    ];
    const responsiveMetrics = [];
    for (const [width, height] of viewports) {
      await respPage.setViewportSize({ width, height });
      await respPage.waitForTimeout(200);
      const layout = await respPage.evaluate(sample => {
        const root = document.querySelector('[data-s1="instruments"]');
        const box = el => {
          const r = el.getBoundingClientRect();
          return { x: r.x, y: r.y, w: r.width, h: r.height, right: r.right, bottom: r.bottom };
        };
        const rootBox = box(root);
        const circuit = root.querySelector('.rc-circuit');
        const scope = root.querySelector('[data-s1="scope"]');
        const plotWrap = root.querySelector('.rc-plot-wrap');
        const circuitBox = box(circuit), scopeBox = box(scope), plotBox = box(plotWrap);
        const all = Array.from(root.querySelectorAll('*')).filter(el => {
          const cs = getComputedStyle(el);
          if (cs.display === 'none' || cs.visibility === 'hidden') return false;
          const r = el.getBoundingClientRect();
          return r.width > 0.5 && r.height > 0.5;
        });
        const outside = all.filter(el => {
          const r = el.getBoundingClientRect();
          return r.left < rootBox.x - 0.6 || r.right > rootBox.right + 0.6 || r.top < rootBox.y - 0.6 || r.bottom > rootBox.bottom + 0.6;
        }).map(el => el.tagName + '.' + String(el.getAttribute('class') || '').split(' ')[0]);
        const plotTextOutside = Array.from(root.querySelectorAll('.rc-plot text')).filter(el => {
          if (!el.textContent.trim()) return false;
          const r = el.getBoundingClientRect();
          return r.width > 0 && (r.left < plotBox.x - 0.6 || r.right > plotBox.right + 0.6 || r.top < plotBox.y - 1 || r.bottom > plotBox.bottom + 0.6);
        }).map(el => el.textContent);
        const buttons = Array.from(root.querySelectorAll('button')).map(button => {
          const r = button.getBoundingClientRect();
          return { name: button.textContent.trim(), w: r.width, h: r.height };
        });
        const textOverflow = Array.from(root.querySelectorAll('.rc-head, .rc-btn, .rc-readout, .rc-transport, .rc-legend, .rc-circuit-note, .rc-plot-wrap'))
          .filter(el => el.scrollWidth > el.clientWidth + 1)
          .map(el => String(el.getAttribute('class') || '').split(' ')[0] + ':' + el.scrollWidth + '>' + el.clientWidth);
        const readoutOverflow = Array.from(root.querySelectorAll('.rc-readout-value'))
          .filter(el => el.scrollWidth > el.clientWidth + 1).length;
        const d = root.dataset;
        const cursor = root.querySelector('[data-ref="cursor"]');
        const index = +cursor.getAttribute('data-index');
        const vMax = +d.vmax;
        const t = sample.drive[index][0];
        const expX = +d.plotLeft + ((t - +d.tmin) / (+d.tmax - +d.tmin)) * +d.plotWidth;
        const expYIn = +d.plotTop + ((vMax - sample.drive[index][1]) / (2 * vMax)) * +d.plotHeight;
        const expYOut = +d.plotTop + ((vMax - sample.wave[index][1]) / (2 * vMax)) * +d.plotHeight;
        return {
          root: rootBox, circuit: circuitBox, scope: scopeBox, plotWrap: plotBox,
          stacked: root.classList.contains('rc-stacked'), compact: root.classList.contains('rc-compact'),
          dataset: Object.assign({}, d),
          docScrollWidth: document.documentElement.scrollWidth, innerWidth: window.innerWidth,
          rootScrollWidth: root.scrollWidth, rootClientWidth: root.clientWidth,
          outside: outside.slice(0, 6), plotTextOutside, buttons, textOverflow, readoutOverflow,
          tickFont: getComputedStyle(root.querySelector('.rc-tick')).fontSize,
          tickCount: root.querySelectorAll('.rc-tick').length,
          cursor: {
            index: cursor.getAttribute('data-index'), cx: +cursor.getAttribute('data-cx'),
            cyIn: +cursor.getAttribute('data-cy-in'), cyOut: +cursor.getAttribute('data-cy-out'),
            err: Math.max(Math.abs(+cursor.getAttribute('data-cx') - expX), Math.abs(+cursor.getAttribute('data-cy-in') - expYIn), Math.abs(+cursor.getAttribute('data-cy-out') - expYOut))
          },
          reveal: root.classList.contains('is-revealing'), traceAnims: root.querySelector('.rc-traces').getAnimations().length,
          readouts: {
            time: root.querySelector('[data-ref="timeVal"]').textContent,
            unit: root.querySelector('[data-ref="timeUnit"]').textContent,
            vin: root.querySelector('[data-ref="inVal"]').textContent,
            vout: root.querySelector('[data-ref="outVal"]').textContent
          }
        };
      }, SAMPLES['1000-1000']);
      const tag = width + '×' + height;
      const expStacked = layout.root.w < 1040;
      const expCompact = layout.root.w < 460;
      const smallTargets = layout.buttons.filter(item => item.w < 44 || item.h < 44);
      const readoutMatch = layout.readouts.time === baseReadout.time && layout.readouts.unit === baseReadout.unit &&
        layout.readouts.vin === baseReadout.vin && layout.readouts.vout === baseReadout.vout;
      const summary = {
        viewport: tag, rootW: round1(layout.root.w), rootH: round1(layout.root.h), stacked: layout.stacked, compact: layout.compact,
        plotW: Number(layout.dataset.plotWidth), circuitShare: round3(layout.circuit.w / layout.root.w),
        docScroll: layout.docScrollWidth, rootScroll: layout.rootScrollWidth + '/' + layout.rootClientWidth,
        cursor: layout.cursor.index, cursorErr: round3(layout.cursor.err), buttons: layout.buttons.map(b => Math.round(b.w) + '×' + Math.round(b.h))
      };
      responsiveMetrics.push(summary);
      check(layout.stacked === expStacked && layout.compact === expCompact,
        tag + ': container mode follows host width (' + Math.round(layout.root.w) + ' px)', { stacked: layout.stacked, compact: layout.compact });
      check(layout.docScrollWidth <= layout.innerWidth + 0.5 && layout.rootScrollWidth <= layout.rootClientWidth + 1,
        tag + ': no horizontal page or component overflow', { doc: layout.docScrollWidth, inner: layout.innerWidth, root: layout.rootScrollWidth + '/' + layout.rootClientWidth });
      check(layout.outside.length === 0 && layout.plotTextOutside.length === 0,
        tag + ': every visible element and plot label stays inside its container', { outside: layout.outside, plotText: layout.plotTextOutside });
      check(smallTargets.length === 0 && layout.textOverflow.length === 0 && layout.readoutOverflow === 0,
        tag + ': controls keep 44 px targets and text blocks do not overflow', { smallTargets, textOverflow: layout.textOverflow, readoutOverflow: layout.readoutOverflow });
      check(layout.tickFont === '12px' && layout.tickCount >= 8 && Number(layout.dataset.plotWidth) > 245,
        tag + ': axis text stays 12 px and plot keeps useful width', { font: layout.tickFont, ticks: layout.tickCount, plotW: layout.dataset.plotWidth });
      if (expStacked) {
        check(layout.scope.y >= layout.circuit.bottom - 1 && Math.abs(layout.circuit.w - layout.root.w) < 1.5 &&
          Math.abs(layout.scope.w - layout.root.w) < 1.5 && layout.scope.x >= layout.root.x - 1,
          tag + ': narrow container stacks schematic above scope', { circuit: layout.circuit, scope: layout.scope });
      } else {
        check(Math.abs(layout.circuit.y - layout.scope.y) < 1 && Math.abs(layout.circuit.h - layout.scope.h) < 1 &&
          layout.scope.x >= layout.circuit.right - 1 &&
          layout.circuit.w / layout.root.w > 0.33 && layout.circuit.w / layout.root.w < 0.37 &&
          layout.root.h >= 300 && layout.root.h <= 365,
          tag + ': wide container shows aligned 35/65 panes within 300–365 px height', {
            circuit: layout.circuit, scope: layout.scope, share: layout.circuit.w / layout.root.w
          });
      }
      check(layout.cursor.index === String(baseIndex) && readoutMatch && layout.cursor.err < 0.02 &&
        !layout.reveal && layout.traceAnims === 0,
        tag + ': resize keeps cursor index, exact readouts and marker mapping without re-reveal', {
          cursor: layout.cursor, baseIndex, readouts: layout.readouts, reveal: layout.reveal, anims: layout.traceAnims
        });
      // Save the measured host dimensions for the report.
      summary.host = { width: +layout.innerWidth, height };
    }
    metric('responsive', responsiveMetrics);
    check(respErrors.length === 0, 'No console or page errors during viewport resize sweep', respErrors);

    // Dynamic host resize without a viewport change.
    await respPage.setViewportSize({ width: 1366, height: 768 });
    await respPage.waitForTimeout(180);
    const resizeId = await respPage.evaluate(() => window.__rcHarness.make(1090, { snapshot: window.S1_FIXTURE.samples['1000-1000'], probe: 'out' }));
    await respPage.waitForTimeout(700);
    await respPage.locator('#' + resizeId + ' .rc-plot-wrap').scrollIntoViewIfNeeded();
    await hoverToIndex(respPage, '#' + resizeId, SAMPLES['1000-1000'], 384);
    const resizeBase = await readState(respPage, '#' + resizeId);
    const resizeBaseIndex = Number(resizeBase.cursor.index);
    const resizeBaseReadout = expectedReadouts(SAMPLES['1000-1000'], resizeBaseIndex);
    const resizeSteps = [];
    const resizeStep = async width => {
      await respPage.evaluate(({ id, width: w }) => { document.getElementById(id).style.width = w + 'px'; }, { id: resizeId, width });
      await respPage.waitForTimeout(220);
      await respPage.locator('#' + resizeId + ' .rc-inst').scrollIntoViewIfNeeded();
      const state = await readState(respPage, '#' + resizeId);
      const mapping = await respPage.evaluate(({ selector, sample }) => {
        const root = document.querySelector(selector + ' .rc-inst');
        const d = root.dataset;
        const cursor = root.querySelector('[data-ref="cursor"]');
        const index = +cursor.getAttribute('data-index');
        const vMax = +d.vmax;
        const t = sample.drive[index][0];
        const expX = +d.plotLeft + ((t - +d.tmin) / (+d.tmax - +d.tmin)) * +d.plotWidth;
        const expYIn = +d.plotTop + ((vMax - sample.drive[index][1]) / (2 * vMax)) * +d.plotHeight;
        const expYOut = +d.plotTop + ((vMax - sample.wave[index][1]) / (2 * vMax)) * +d.plotHeight;
        return {
          index,
          err: Math.max(Math.abs(+cursor.getAttribute('data-cx') - expX), Math.abs(+cursor.getAttribute('data-cy-in') - expYIn), Math.abs(+cursor.getAttribute('data-cy-out') - expYOut)),
          revealing: root.classList.contains('is-revealing'),
          anims: root.querySelector('.rc-traces').getAnimations().length,
          overflow: root.scrollWidth > root.clientWidth + 1,
          smallTargets: Array.from(root.querySelectorAll('button')).filter(b => { const r = b.getBoundingClientRect(); return r.width < 44 || r.height < 44; }).length,
          plotW: +d.plotWidth
        };
      }, { selector: '#' + resizeId, sample: SAMPLES['1000-1000'] });
      const step = {
        width, classes: state.classes, stacked: state.classes.includes('rc-stacked'), compact: state.classes.includes('rc-compact'),
        cursor: state.cursor.index, readouts: state.readouts, mapping
      };
      resizeSteps.push(step);
      return step;
    };
    const resize1090 = await resizeStep(1090);
    const step700 = await resizeStep(700);
    const step400 = await resizeStep(400);
    const stepBack = await resizeStep(1090);
    check(!resize1090.stacked && resizeBaseIndex >= 383 && resizeBaseIndex <= 385 && resize1090.cursor === String(resizeBaseIndex),
      '1090 px host mounts side by side and keeps the hovered cursor sample', { index: resizeBaseIndex, classes: resize1090.classes });
    check(step700.stacked && !step700.compact && step400.stacked && step400.compact && !stepBack.stacked,
      'Host crossing 1040 px and 460 px switches to stacked and compact layouts', {
        w700: step700.classes, w400: step400.classes, back: stepBack.classes
      });
    check([step700, step400, stepBack].every(step => step.mapping.err < 0.02 && !step.mapping.revealing &&
      step.mapping.anims === 0 && !step.mapping.overflow && step.mapping.smallTargets === 0 && step.mapping.plotW > 200 &&
      step.cursor === String(resizeBaseIndex) && step.readouts.vin === resizeBaseReadout.vin &&
      step.readouts.vout === resizeBaseReadout.vout && step.readouts.time === resizeBaseReadout.time),
      'Each host resize recomputes marker mapping without flicker, re-reveal, overflow or cursor drift', {
        base: { index: resizeBaseIndex, readouts: resizeBaseReadout },
        steps: resizeSteps.map(step => ({ width: step.width, cursor: step.cursor, mapping: step.mapping }))
      });
    metric('hostResize', resizeSteps.map(step => ({ width: step.width, classes: step.classes, mapping: step.mapping })));
    await respPage.evaluate(id => window.__rcHarness.remove(id), resizeId);

    // Device-pixel ratio 2 (crisp SVG at high DPI).
    const dprContext = await browser.newContext({ viewport: { width: 1366, height: 768 }, deviceScaleFactor: 2, reducedMotion: 'no-preference' });
    await dprContext.addInitScript(installProbes);
    const dprOpened = await openPreview(dprContext, baseUrl);
    const dprPage = dprOpened.page;
    await dprPage.waitForFunction(() => !document.querySelector('.rc-inst').classList.contains('is-revealing'), null, { timeout: 3000 });
    await selectSample(dprPage, '1000-1000');
    await dprPage.waitForTimeout(60);
    await hoverToIndex(dprPage, null, SAMPLES['1000-1000'], 384);
    const dprState = await dprPage.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const box = root.getBoundingClientRect();
      return {
        dpr: window.devicePixelRatio, rootW: box.width, rootH: box.height, plotW: root.dataset.plotWidth, plotH: root.dataset.plotHeight,
        docOverflow: document.documentElement.scrollWidth > window.innerWidth + 0.5,
        rootOverflow: root.scrollWidth > root.clientWidth + 1,
        tickFont: getComputedStyle(root.querySelector('.rc-tick')).fontSize,
        cursor: root.querySelector('[data-ref="cursor"]').getAttribute('data-index')
      };
    });
    await snap(dprPage, 'dpr2-1366-1khz.png', { clip: { x: 120, y: 78, width: 1126, height: 372 } });
    check(dprState.dpr === 2 && Math.abs(dprState.rootW - 1090.75) < 2 && dprState.rootH >= 300 && dprState.rootH <= 365 &&
      dprState.tickFont === '12px' && !dprState.docOverflow && !dprState.rootOverflow && Number(dprState.cursor) >= 383 && Number(dprState.cursor) <= 385,
      'Vector plot keeps CSS-pixel geometry and 12 px labels at DPR 2', dprState);
    check(dprOpened.errors.length === 0, 'No console or page errors at DPR 2', dprOpened.errors);
    metric('dpr2', dprState);
    await dprContext.close();

    // 200% browser zoom equivalent: 1366×768 at DPR 2 behaves like a 683×384 CSS viewport.
    const zoomContext = await browser.newContext({ viewport: { width: 683, height: 768 }, deviceScaleFactor: 2, reducedMotion: 'no-preference' });
    await zoomContext.addInitScript(installProbes);
    const zoomOpened = await openPreview(zoomContext, baseUrl);
    const zoomPage = zoomOpened.page;
    await zoomPage.waitForFunction(() => !document.querySelector('.rc-inst').classList.contains('is-revealing'), null, { timeout: 3000 });
    await selectSample(zoomPage, '1000-1000');
    await zoomPage.waitForTimeout(60);
    await hoverToIndex(zoomPage, null, SAMPLES['1000-1000'], 384);
    const zoomState = await zoomPage.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const box = root.getBoundingClientRect();
      return {
        dpr: window.devicePixelRatio, rootW: box.width, rootH: box.height, stacked: root.classList.contains('rc-stacked'),
        plotW: +root.dataset.plotWidth, docOverflow: document.documentElement.scrollWidth > window.innerWidth + 0.5,
        rootOverflow: root.scrollWidth > root.clientWidth + 1,
        tickFont: getComputedStyle(root.querySelector('.rc-tick')).fontSize,
        buttons: Array.from(root.querySelectorAll('button')).map(b => { const r = b.getBoundingClientRect(); return { w: r.width, h: r.height }; })
      };
    });
    await snap(zoomPage, 'zoom200-683-1khz.png');
    check(zoomState.stacked && zoomState.plotW > 250 && zoomState.tickFont === '12px' && !zoomState.docOverflow &&
      !zoomState.rootOverflow && zoomState.buttons.every(b => b.w >= 44 && b.h >= 44),
      '200% zoom equivalent stacks cleanly with 12 px axis text and 44 px targets', zoomState);
    check(zoomOpened.errors.length === 0, 'No console or page errors at 200% zoom equivalent', zoomOpened.errors);
    metric('zoom200', zoomState);
    await zoomContext.close();

    // Contrast ratios of visible text (WCAG 2.x relative luminance).
    const a11yPage = await desktop.newPage();
    const a11yErrors = [];
    trackErrors(a11yPage, a11yErrors);
    await a11yPage.setViewportSize({ width: 1366, height: 768 });
    await a11yPage.goto(baseUrl + '/tmp/preview.html', { waitUntil: 'domcontentloaded' });
    await a11yPage.waitForSelector('[data-s1="instruments"]');
    await a11yPage.waitForFunction(() => !document.querySelector('.rc-inst').classList.contains('is-revealing'), null, { timeout: 3000 });
    await selectSample(a11yPage, '1000-1000');
    await a11yPage.waitForTimeout(60);
    const contrastData = await a11yPage.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const cs = (selector, prop) => getComputedStyle(root.querySelector(selector))[prop];
      const circuitBg = cs('.rc-circuit', 'backgroundColor');
      const scopeBg = cs('.rc-scope', 'backgroundColor');
      const pairs = [
        ['circuit title', cs('.rc-title', 'color'), circuitBg],
        ['probe readout label', cs('.rc-probe-read', 'color'), circuitBg],
        ['probe readout value', cs('.rc-probe-read b', 'color'), circuitBg],
        ['unselected port', cs('.rc-port[aria-pressed="false"]', 'color'), circuitBg],
        ['task note', cs('.rc-circuit-note', 'color'), circuitBg],
        ['scope title', cs('.rc-scope .rc-title', 'color'), scopeBg],
        ['scope subtitle', cs('.rc-sub', 'color'), scopeBg],
        ['legend OUT', cs('.rc-legend-out', 'color'), scopeBg],
        ['axis tick', cs('.rc-tick', 'fill'), scopeBg],
        ['axis caption', cs('.rc-axis-title', 'fill'), scopeBg],
        ['readout label OUT', cs('.rc-readout-out .rc-readout-label', 'color'), scopeBg],
        ['readout value IN', cs('.rc-readout-in .rc-readout-value b', 'color'), scopeBg],
        ['readout value OUT', cs('.rc-readout-out .rc-readout-value b', 'color'), scopeBg],
        ['readout unit', cs('.rc-unit', 'color'), scopeBg],
        ['hint', cs('.rc-hint', 'color'), scopeBg],
        ['play button', cs('.rc-play', 'color'), cs('.rc-play', 'backgroundColor')]
      ];
      // Effective contrast of dimmed inactive trace/legend over the scope background.
      const blend = (fg, bg, alpha) => {
        const f = fg.match(/\d+/g).map(Number);
        const b = bg.match(/\d+/g).map(Number);
        return 'rgb(' + [0, 1, 2].map(i => Math.round(f[i] * alpha + b[i] * (1 - alpha))).join(', ') + ')';
      };
      const legendIn = cs('.rc-legend-in', 'color');
      const traceIn = cs('.rc-trace-in', 'stroke');
      const traceOut = cs('.rc-trace-out', 'stroke');
      const legendAlpha = parseFloat(cs('.rc-legend-in', 'opacity'));
      const traceAlpha = parseFloat(cs('.rc-trace-in', 'opacity'));
      pairs.push(['legend IN (dimmed, effective)', blend(legendIn, scopeBg, legendAlpha), scopeBg]);
      pairs.push(['trace IN (dimmed, effective)', blend(traceIn, scopeBg, traceAlpha), scopeBg]);
      pairs.push(['trace OUT (full)', traceOut, scopeBg]);
      const names = Array.from(root.querySelectorAll('[data-s1]'));
      const buttons = Array.from(root.querySelectorAll('button')).map(b => ({
        name: b.getAttribute('aria-label') || b.textContent.trim(), pressed: b.getAttribute('aria-pressed'), type: b.getAttribute('type')
      }));
      const plot = root.querySelector('.rc-plot-wrap');
      return {
        pairs, buttons,
        slider: {
          role: plot.getAttribute('role'), min: plot.getAttribute('aria-valuemin'), max: plot.getAttribute('aria-valuemax'),
          now: plot.getAttribute('aria-valuenow'), text: plot.getAttribute('aria-valuetext'), described: !!root.querySelector('#' + plot.getAttribute('aria-describedby'))
        },
        live: root.querySelector('[data-ref="live"]').getAttribute('role'),
        schematicLabel: root.querySelector('.rc-schematic').getAttribute('aria-label'),
        legendNames: Array.from(root.querySelectorAll('.rc-legend-item')).map(el => el.textContent.trim())
      };
    });
    const contrastResults = contrastData.pairs.map(item => {
      const fg = parseRgb(item[1]);
      const bg = parseRgb(item[2]);
      const ratio = contrastRatio(fg, bg);
      return { name: item[0], fg: item[1], bg: item[2], ratio: Math.round(ratio * 100) / 100, ok: ratio >= 4.5 };
    });
    const lowContrast = contrastResults.filter(item => !item.ok);
    check(lowContrast.length === 0, 'All visible text and trace colours reach at least 4.5:1 contrast', lowContrast);
    metric('contrast', contrastResults);
    check(contrastData.buttons.length === 3 && contrastData.buttons.every(b => b.name && b.type === 'button') &&
      contrastData.buttons[0].pressed === 'false' && contrastData.buttons[1].pressed === 'true' &&
      contrastData.slider.role === 'slider' && contrastData.slider.min === '0' && contrastData.slider.max === '1023' &&
      contrastData.slider.now === '0' && /IN .* V, OUT .* V/.test(contrastData.slider.text) && contrastData.slider.described &&
      contrastData.live === 'status' && /R1 1 kΩ/.test(contrastData.schematicLabel) && /C1 100 nF/.test(contrastData.schematicLabel) &&
      JSON.stringify(contrastData.legendNames) === JSON.stringify(['IN', 'OUT']),
      'ARIA names, slider values, live region and schematic description are wired', {
        buttons: contrastData.buttons, slider: contrastData.slider, live: contrastData.live, schematic: contrastData.schematicLabel
      });
    // Forced colours mode keeps every control and trace visible.
    await a11yPage.emulateMedia({ forcedColors: 'active' });
    await a11yPage.waitForTimeout(80);
    await snapComponent(a11yPage, 'forced-colors-1366.png');
    const forced = await a11yPage.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const traces = [root.querySelector('[data-trace="in"]'), root.querySelector('[data-trace="out"]')];
      return traces.map(trace => {
        const cs = getComputedStyle(trace);
        return { stroke: cs.stroke, dash: cs.strokeDasharray, width: cs.strokeWidth, visible: trace.getBoundingClientRect().width > 100 };
      });
    });
    check(forced.every(trace => trace.visible && trace.width !== '0px') && forced[0].dash !== 'none' && forced[1].dash === 'none',
      'Forced-colours mode keeps both traces visible and distinguishable by dash style', forced);
    await a11yPage.emulateMedia({ forcedColors: 'none' });
    check(a11yErrors.length === 0, 'No console or page errors during contrast/ARIA checks', a11yErrors);
    await a11yPage.close();
    await respPage.close();

    /* ============================================================ */
    section('9 · touch input and final 390/768/1366/1920 screenshot matrix');
    const touchContext = await browser.newContext({
      viewport: { width: 390, height: 844 },
      deviceScaleFactor: 2,
      hasTouch: true,
      isMobile: true,
      reducedMotion: 'no-preference'
    });
    await touchContext.addInitScript(installProbes);
    const touchOpened = await openPreview(touchContext, baseUrl);
    const touchPage = touchOpened.page;
    await touchPage.waitForFunction(() => !document.querySelector('.rc-inst').classList.contains('is-revealing'), null, { timeout: 3000 });
    await selectSample(touchPage, '1000-1000');
    await touchPage.waitForTimeout(80);
    await touchPage.evaluate(() => window.scrollTo(0, 0));
    await touchPage.waitForTimeout(40);
    const touchLayout = await touchPage.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      const wrap = root.querySelector('.rc-plot-wrap');
      const box = root.getBoundingClientRect();
      const buttons = Array.from(root.querySelectorAll('button')).map(b => { const r = b.getBoundingClientRect(); return { w: r.width, h: r.height }; });
      const readouts = Array.from(root.querySelectorAll('.rc-readout')).map(el => el.scrollWidth <= el.clientWidth + 1);
      return {
        touchPoints: navigator.maxTouchPoints,
        rootW: box.width, rootH: box.height,
        classes: root.className,
        touchAction: getComputedStyle(wrap).touchAction,
        docOverflow: document.documentElement.scrollWidth > window.innerWidth + 0.5,
        rootOverflow: root.scrollWidth > root.clientWidth + 1,
        buttons, readouts, readoutOverflow: readouts.filter(ok => !ok).length
      };
    });
    check(touchLayout.touchPoints > 0 && touchLayout.classes.includes('rc-stacked') && touchLayout.classes.includes('rc-compact') &&
      touchLayout.touchAction === 'pan-y' && !touchLayout.docOverflow && !touchLayout.rootOverflow &&
      touchLayout.buttons.every(b => b.w >= 44 && b.h >= 44) && touchLayout.readoutOverflow === 0,
      '390 px touch layout is stacked/compact with 44 px targets and no overflow', touchLayout);

    const touchCdp = await touchContext.newCDPSession(touchPage);
    const tBox = await touchPage.locator('.rc-plot-wrap').boundingBox();
    const tData = (await readState(touchPage)).data;
    const txFor = index => tBox.x + Number(tData.plotLeft) + Number(tData.plotWidth) * (index / 1023);
    const tyMid = tBox.y + Number(tData.plotTop) + Number(tData.plotHeight) / 2;
    const touchTrace = [];
    await touchCdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: txFor(120), y: tyMid, id: 1 }] });
    await touchPage.waitForTimeout(50);
    const touchStartState = await touchPage.evaluate(() => ({
      dragging: document.querySelector('.rc-inst').classList.contains('is-dragging'),
      index: document.querySelector('.rc-inst').getAttribute('data-cursor-index')
    }));
    touchTrace.push(touchStartState);
    for (const targetIndex of [240, 380, 520, 660]) {
      await touchCdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: txFor(targetIndex), y: tyMid, id: 1 }] });
      await touchPage.waitForTimeout(40);
      const st = await readState(touchPage);
      touchTrace.push({ target: targetIndex, index: Number(st.cursor.index), dragging: await touchPage.evaluate(() => document.querySelector('.rc-inst').classList.contains('is-dragging')) });
    }
    await touchCdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await touchPage.waitForTimeout(60);
    const touchAfter = await readState(touchPage);
    const touchEndState = await touchPage.evaluate(() => ({
      dragging: document.querySelector('.rc-inst').classList.contains('is-dragging'),
      scrollX: window.scrollX
    }));
    const touchFinalIndex = Number(touchAfter.cursor.index);
    const touchExpected = expectedReadouts(SAMPLES['1000-1000'], touchFinalIndex);
    const moveIndices = touchTrace.slice(1).map(item => item.index);
    check(touchStartState.dragging && Number(touchStartState.index) >= 118 && Number(touchStartState.index) <= 122,
      'Touch start on the plot grabs the cursor near the touched sample', touchStartState);
    check(moveIndices.every((value, i) => i === 0 || value >= moveIndices[i - 1]) && Math.abs(moveIndices[moveIndices.length - 1] - 660) <= 2 &&
      touchTrace.slice(1).every(item => item.dragging),
      'Touch drag moves the cursor smoothly across the plot', touchTrace);
    check(!touchEndState.dragging && touchEndState.scrollX === 0 && touchFinalIndex === Number(touchAfter.cursor.index) &&
      touchAfter.readouts.vin === touchExpected.vin && touchAfter.readouts.vout === touchExpected.vout &&
      touchAfter.readouts.time === touchExpected.time,
      'Touch end releases the drag, keeps the sample readout exact and does not scroll horizontally', { touchEndState, readouts: touchAfter.readouts });
    await snap(touchPage, 'touch-drag-390.png');
    await touchPage.locator('[data-probe="in"]').tap();
    await touchPage.waitForTimeout(280);
    const touchProbeIn = await touchPage.evaluate(() => {
      const root = document.querySelector('[data-s1="instruments"]');
      return {
        probe: root.getAttribute('data-probe'),
        pressedIn: root.querySelector('[data-probe="in"]').getAttribute('aria-pressed'),
        pressedOut: root.querySelector('[data-probe="out"]').getAttribute('aria-pressed'),
        inOpacity: parseFloat(getComputedStyle(root.querySelector('[data-trace="in"]')).opacity),
        outOpacity: parseFloat(getComputedStyle(root.querySelector('[data-trace="out"]')).opacity)
      };
    });
    await touchPage.locator('[data-probe="out"]').tap();
    await touchPage.waitForTimeout(240);
    const touchProbeOut = await readState(touchPage);
    check(touchProbeIn.probe === 'in' && touchProbeIn.pressedIn === 'true' && touchProbeIn.pressedOut === 'false' &&
      touchProbeIn.inOpacity > 0.99 && touchProbeIn.outOpacity < 0.72 && touchProbeOut.probe === 'out' && touchProbeOut.pressed.out === 'true',
      'Touch taps select IN and OUT probes with real pressed state', { touchProbeIn, probe: touchProbeOut.probe });
    await touchPage.locator('.rc-play').tap();
    await touchPage.waitForTimeout(560);
    const touchPlaying = await readPlay(touchPage);
    await snap(touchPage, 'touch-play-390.png');
    await touchPage.locator('.rc-play').tap();
    await touchPage.waitForTimeout(80);
    const touchPaused = await readPlay(touchPage);
    await touchPage.locator('.rc-play').tap();
    await touchPage.waitForFunction(() => document.querySelector('[data-ref="play"]').dataset.state === 'done', null, { timeout: 4000 });
    const touchDone = await readPlay(touchPage);
    check(touchPlaying.state === 'playing' && touchPaused.state === 'paused' && touchPaused.rafPending === 0 &&
      touchDone.state === 'done' && touchDone.index === 256 && touchDone.rafPending === 0,
      'Touch Play/Pause/Play resumes and finishes the cycle on the phone layout', { touchPlaying, touchPaused, touchDone });
    check(touchOpened.errors.length === 0, 'No console or page errors in the touch context', touchOpened.errors);
    metric('touch', { layout: touchLayout, drag: touchTrace, end: touchEndState, readouts: touchAfter.readouts, probeIn: touchProbeIn, playing: touchPlaying, paused: touchPaused, done: { index: touchDone.index, state: touchDone.state } });
    await touchContext.close();

    // Final image matrix: 390 / 768 / 1366 / 1920 × 100 Hz, 1 kHz (1 kΩ), 1 kHz (2.2 kΩ).
    const matrixViewports = [
      { width: 390, height: 844, label: '390' },
      { width: 768, height: 1024, label: '768' },
      { width: 1366, height: 768, label: '1366' },
      { width: 1920, height: 1080, label: '1920' }
    ];
    const matrixStates = [
      { key: '1000-100', suffix: '100hz' },
      { key: '1000-1000', suffix: '1khz-1000r' },
      { key: '2200-1000', suffix: '1khz-2200r' }
    ];
    const matrixMetrics = [];
    for (const vp of matrixViewports) {
      const matrixPage = await desktop.newPage();
      const matrixErrors = [];
      trackErrors(matrixPage, matrixErrors);
      await matrixPage.setViewportSize({ width: vp.width, height: vp.height });
      await matrixPage.goto(baseUrl + '/tmp/preview.html', { waitUntil: 'domcontentloaded' });
      await matrixPage.waitForSelector('[data-s1="instruments"]');
      await matrixPage.waitForFunction(() => !document.querySelector('.rc-inst').classList.contains('is-revealing'), null, { timeout: 3000 });
      await matrixPage.evaluate(() => window.scrollTo(0, 0));
      for (const stateDef of matrixStates) {
        await selectSample(matrixPage, stateDef.key);
        await matrixPage.waitForTimeout(80);
        await hoverToIndex(matrixPage, null, SAMPLES[stateDef.key], 333);
        const state = await readState(matrixPage);
        const index = Number(state.cursor.index);
        const exp = expectedReadouts(SAMPLES[stateDef.key], index);
        const dims = await matrixPage.evaluate(() => {
          const root = document.querySelector('[data-s1="instruments"]');
          const box = root.getBoundingClientRect();
          const buttons = Array.from(root.querySelectorAll('button')).map(b => { const r = b.getBoundingClientRect(); return { w: Math.round(r.width), h: Math.round(r.height) }; });
          const readoutFit = Array.from(root.querySelectorAll('.rc-readout')).every(el => el.scrollWidth <= el.clientWidth + 1);
          return {
            rootW: Math.round(box.width * 10) / 10, rootH: Math.round(box.height * 10) / 10,
            top: Math.round(box.top), bottom: Math.round(box.bottom),
            stacked: root.classList.contains('rc-stacked'), compact: root.classList.contains('rc-compact'),
            plotW: +root.dataset.plotWidth,
            docOverflow: document.documentElement.scrollWidth > window.innerWidth + 0.5,
            rootOverflow: root.scrollWidth > root.clientWidth + 1,
            buttons, readoutFit, classes: root.className
          };
        });
        const shot = 'final-' + vp.label + '-' + stateDef.suffix + '.png';
        await snap(matrixPage, shot);
        let componentShot = null;
        if (stateDef.suffix === '1khz-1000r') {
          componentShot = 'component-' + vp.label + '-1khz.png';
          await snapComponent(matrixPage, componentShot);
        }
        const fit = state.readouts.time === exp.time && state.readouts.unit === exp.unit &&
          state.readouts.vin === exp.vin && state.readouts.vout === exp.vout;
        matrixMetrics.push({
          viewport: vp.width + 'x' + vp.height, host: { width: vp.width, height: vp.height },
          state: stateDef.key, rootW: dims.rootW, rootH: dims.rootH, classes: dims.classes, plotW: dims.plotW,
          cursor: index, readout: state.readouts, readoutMatch: fit, shot, componentShot,
          docOverflow: dims.docOverflow, rootOverflow: dims.rootOverflow, buttons: dims.buttons, readoutFit: dims.readoutFit
        });
        check(fit && !dims.docOverflow && !dims.rootOverflow && dims.readoutFit &&
          dims.buttons.every(b => b.w >= 44 && b.h >= 44) && dims.plotW > 245 && dims.bottom <= vp.height,
          vp.label + '×' + vp.height + ' ' + stateDef.key + ': screenshot state fits, reads exact sample ' + index + ' and has no overflow',
          { readouts: state.readouts, expected: exp, dims });
        check(state.classes.includes('rc-stacked') === (dims.rootW < 1040), vp.label + ' ' + stateDef.key + ': layout mode matches measured host width', dims.classes);
      }
      check(matrixErrors.length === 0, 'No console or page errors for ' + vp.label + ' matrix page', matrixErrors);
      await matrixPage.close();
    }
    metric('finalMatrix', matrixMetrics);

    // Summary to console before longer sections.
    console.log('  checks so far: ' + report.checks.filter(item => item.ok).length + ' passed, ' + report.failures.length + ' failed');

    await desktop.close();
  } catch (error) {
    report.failures.push({ section: currentSection, message: 'Unhandled test error: ' + (error && error.stack ? error.stack : String(error)) });
    console.error(error);
    exitCode = 1;
  } finally {
    await browser.close();
    server.close();
  }
  if (report.failures.length > 0) exitCode = 1;
  report.finishedAt = new Date().toISOString();
  report.passed = report.checks.filter(item => item.ok).length;
  report.failed = report.failures.length;
  fs.writeFileSync(shotPath('instruments-test-report.json'), JSON.stringify(report, null, 2));
  console.log('\nRESULT: ' + report.passed + ' passed, ' + report.failed + ' failed · report: tmp/shots/instruments-test-report.json');
  process.exit(exitCode);
})();

#!/usr/bin/env node
/*
 * ScopeSense · Sprint 1 · 01-library
 * Home, secondary library, navigation and the 01 -> 02 mount contract.
 *
 * Usage (from the worktree root, after `. .\tmp\env.ps1`):
 *   node tools/test_s1_home.js
 *   node tools/test_s1_home.js --rig-only
 *   S1_BASE_URL=http://127.0.0.1:8891 node tools/test_s1_home.js
 *
 * The fixture checks load tmp/preview.html (mocked transport) through a tiny
 * loopback static server and override only test metadata on the wire. The live
 * checks use the real isolated Django server at S1_BASE_URL (default 8891).
 * Playwright is used when it resolves via NODE_PATH; otherwise local Chrome
 * speaks raw CDP to the same test bodies.
 */
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { spawn } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const SHOTS = path.join(ROOT, 'tmp', 'shots');
const LIVE_BASE = (process.env.S1_BASE_URL || process.env.BASE_URL || 'http://127.0.0.1:8891').replace(/\/+$/, '');
const RIG_ONLY = process.argv.includes('--rig-only');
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

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
fs.mkdirSync(SHOTS, { recursive: true });

/* ------------------------------------------------------------------ */
/* minimal browser abstraction: Playwright first, raw Chrome CDP next  */
/* ------------------------------------------------------------------ */

class PlaywrightSession {
  constructor(backend, context, page, options) {
    this.backend = backend;
    this.context = context;
    this.page = page;
    this.options = options;
    this.errors = [];
    this.routes = [];
    this.routeInstalled = false;
    page.on('console', (message) => {
      if (message.type() === 'error') this.errors.push({ type: 'console', text: message.text() });
    });
    page.on('pageerror', (error) => {
      this.errors.push({ type: 'pageerror', text: String(error && error.message ? error.message : error) });
    });
    page.on('response', (response) => {
      if (response.status() >= 400) this.errors.push({ type: 'http', status: response.status(), url: response.url() });
    });
  }

  async addInitScript(source) {
    await this.page.addInitScript({ content: source });
  }

  async setRoutes(routes) {
    this.routes = routes || [];
    if (this.routeInstalled) return;
    this.routeInstalled = true;
    await this.page.route('**/*', async (route) => {
      const request = route.request();
      const url = request.url();
      const found = this.routes.find((entry) => entry.test(url, request.method()));
      if (!found) {
        await route.continue().catch(() => {});
        return;
      }
      const req = {
        url,
        method: request.method(),
        postData: request.postData(),
        async fetch() {
          const response = await route.fetch();
          const body = await response.text();
          return {
            status: response.status(),
            headers: response.headers(),
            async text() { return body; },
            async json() { return JSON.parse(body); }
          };
        },
        async fulfill(options = {}) {
          const status = options.status === undefined ? 200 : options.status;
          if (options.json !== undefined) {
            await route.fulfill({ status, contentType: 'application/json; charset=utf-8', body: JSON.stringify(options.json) });
          } else {
            await route.fulfill({
              status,
              contentType: options.contentType || 'text/plain; charset=utf-8',
              body: options.body === undefined ? '' : String(options.body)
            });
          }
        },
        async continue() {
          await route.continue();
        },
        async abort() {
          await route.abort();
        }
      };
      try {
        await found.handler(req);
      } catch (error) {
        await route.abort().catch(() => {});
        throw error;
      }
    });
  }

  async goto(url) {
    await this.page.goto(url, { waitUntil: 'load', timeout: 30000 });
  }

  async eval(fn, arg) {
    return this.page.evaluate(fn, arg);
  }

  async click(selector) {
    await this.page.click(selector, { timeout: 10000 });
  }

  async tap(selector) {
    if (this.options.hasTouch) await this.page.tap(selector, { timeout: 10000 });
    else await this.page.click(selector, { timeout: 10000 });
  }

  async fill(selector, value) {
    await this.page.fill(selector, String(value), { timeout: 10000 });
  }

  async focus(selector) {
    await this.page.focus(selector, { timeout: 10000 });
  }

  async press(key) {
    await this.page.keyboard.press(key);
  }

  async setViewport(width, height) {
    await this.page.setViewportSize({ width, height });
  }

  async screenshot(filePath) {
    await this.page.screenshot({ path: filePath, animations: 'allow' });
  }

  async mouseMove(x, y) {
    await this.page.mouse.move(x, y);
  }

  async url() {
    return this.page.url();
  }

  async waitFor(selector, options = {}) {
    const hidden = Boolean(options.hidden);
    const timeout = options.timeout || 10000;
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      let visible = false;
      try {
        visible = await this.page.evaluate((sel) => {
          const el = document.querySelector(sel);
          if (!el) return false;
          if (el.hidden) return false;
          if (el.closest('[hidden]')) return false;
          const style = getComputedStyle(el);
          if (style.display === 'none' || style.visibility === 'hidden') return false;
          const rects = el.getClientRects();
          return rects.length > 0 && (el.offsetWidth > 0 || el.offsetHeight > 0);
        }, selector);
      } catch (_) {
        visible = false;
      }
      if (hidden ? !visible : visible) return true;
      await sleep(20);
    }
    throw new Error(`Timed out waiting for ${hidden ? 'hidden ' : ''}${selector}`);
  }

  async waitForFunction(fn, arg, timeout = 10000) {
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      let result = false;
      try {
        result = await this.page.evaluate(fn, arg);
      } catch (_) {
        result = false;
      }
      if (result) return true;
      await sleep(20);
    }
    throw new Error('Timed out waiting for page condition');
  }

  wait(ms) {
    return sleep(ms);
  }

  async close() {
    await this.context.close().catch(() => {});
  }
}

class CdpSession {
  constructor(backend, target, options) {
    this.backend = backend;
    this.target = target;
    this.options = options;
    this.errors = [];
    this.routes = [];
    this.fetchEnabled = false;
    this.seq = 1;
    this.pending = new Map();
    this.ws = null;
  }

  async open() {
    this.ws = new WebSocket(this.target.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => {
      this.ws.onopen = resolve;
      this.ws.onerror = () => reject(new Error('Could not connect to Chrome DevTools'));
    });
    this.ws.onmessage = (event) => this.onMessage(event);
    await this.send('Page.enable');
    await this.send('Runtime.enable');
    await this.send('Network.enable');
    await this.send('Log.enable');
    const viewport = this.options.viewport || { width: 1366, height: 768 };
    await this.setViewport(viewport.width, viewport.height);
    await this.send('Emulation.setEmulatedMedia', {
      features: [{ name: 'prefers-reduced-motion', value: this.options.reducedMotion === 'reduce' ? 'reduce' : 'no-preference' }]
    });
    if (this.options.hasTouch) {
      await this.send('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 5 });
    }
  }

  onMessage(event) {
    let raw = event.data;
    if (typeof raw !== 'string') {
      if (raw instanceof ArrayBuffer) raw = Buffer.from(raw).toString('utf8');
      else raw = String(raw);
    }
    let message;
    try { message = JSON.parse(raw); } catch (_) { return; }
    if (message.id && this.pending.has(message.id)) {
      const entry = this.pending.get(message.id);
      this.pending.delete(message.id);
      if (message.error) entry.reject(new Error(message.error.message || JSON.stringify(message.error)));
      else entry.resolve(message.result);
      return;
    }
    if (message.method === 'Runtime.exceptionThrown') {
      const details = message.params.exceptionDetails || {};
      this.errors.push({
        type: 'pageerror',
        text: String(details.exception && details.exception.description ? details.exception.description : details.text || 'Page exception')
      });
    } else if (message.method === 'Runtime.consoleAPICalled' && message.params.type === 'error') {
      const text = (message.params.args || []).map((a) => (a.value !== undefined ? String(a.value) : a.description || '')).join(' ');
      this.errors.push({ type: 'console', text });
    } else if (message.method === 'Log.entryAdded' && message.params.entry && message.params.entry.level === 'error') {
      this.errors.push({ type: 'console', text: message.params.entry.text || '' });
    } else if (message.method === 'Network.responseReceived') {
      const response = message.params.response || {};
      if (response.status >= 400) this.errors.push({ type: 'http', status: response.status, url: response.url || '' });
    } else if (message.method === 'Fetch.requestPaused') {
      this.handlePaused(message.params).catch((error) => {
        this.errors.push({ type: 'pageerror', text: `route failure: ${error.message}` });
      });
    }
  }

  send(method, params = {}) {
    return new Promise((resolve, reject) => {
      const id = this.seq++;
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async handlePaused(params) {
    const session = this;
    const requestId = params.requestId;
    const request = params.request || {};
    const url = request.url || '';
    const found = this.routes.find((entry) => entry.test(url, request.method || 'GET'));
    if (!found) {
      await session.send('Fetch.continueRequest', { requestId }).catch(() => {});
      return;
    }
    const req = {
      url,
      method: request.method || 'GET',
      postData: request.postData,
      async fetch() {
        const headers = {};
        for (const [key, value] of Object.entries(request.headers || {})) {
          if (!key.startsWith(':')) headers[key] = value;
        }
        const method = request.method || 'GET';
        if (request.postData && !['GET', 'HEAD'].includes(method)) {
          if (!headers['content-type'] && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
        }
        const response = await fetch(url, {
          method,
          headers,
          body: ['GET', 'HEAD'].includes(method) ? undefined : (request.postData || undefined)
        });
        const body = await response.text();
        return {
          status: response.status,
          headers: Object.fromEntries(response.headers.entries()),
          async text() { return body; },
          async json() { return JSON.parse(body); }
        };
      },
      async fulfill(options = {}) {
        const status = options.status === undefined ? 200 : options.status;
        const payload = options.json !== undefined ? JSON.stringify(options.json) : String(options.body === undefined ? '' : options.body);
        const contentType = options.json !== undefined ? 'application/json; charset=utf-8' : (options.contentType || 'text/plain; charset=utf-8');
        await session.send('Fetch.fulfillRequest', {
          requestId,
          responseCode: status,
          responseHeaders: [
            { name: 'Content-Type', value: contentType },
            { name: 'Cache-Control', value: 'no-store' }
          ],
          body: Buffer.from(payload, 'utf8').toString('base64')
        });
      },
      async continue() {
        await session.send('Fetch.continueRequest', { requestId });
      },
      async abort() {
        await session.send('Fetch.failRequest', { requestId, errorReason: 'Failed' });
      }
    };
    try {
      await found.handler(req);
    } catch (error) {
      await session.send('Fetch.continueRequest', { requestId }).catch(() => {});
      throw error;
    }
  }

  async addInitScript(source) {
    await this.send('Page.addScriptToEvaluateOnNewDocument', { source });
  }

  async setRoutes(routes) {
    this.routes = routes || [];
    if (this.routes.length && !this.fetchEnabled) {
      this.fetchEnabled = true;
      await this.send('Fetch.enable', { patterns: [{ urlPattern: '*' }] });
    } else if (!this.routes.length && this.fetchEnabled) {
      this.fetchEnabled = false;
      await this.send('Fetch.disable');
    }
  }

  async goto(url) {
    await this.send('Page.navigate', { url });
    const deadline = Date.now() + 30000;
    while (Date.now() < deadline) {
      try {
        if (await this.eval(() => document.readyState === 'complete')) return;
      } catch (_) { /* navigating */ }
      await sleep(40);
    }
    throw new Error(`Timed out navigating to ${url}`);
  }

  async eval(fn, arg) {
    const expression = `(${fn.toString()})(${arg === undefined ? '' : JSON.stringify(arg)})`;
    const result = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
      userGesture: true
    });
    if (result.exceptionDetails) {
      throw new Error(
        result.exceptionDetails.exception && result.exceptionDetails.exception.description
          ? result.exceptionDetails.exception.description
          : result.exceptionDetails.text || 'Page evaluation failed'
      );
    }
    return result.result ? result.result.value : undefined;
  }

  async click(selector) {
    await this.waitFor(selector);
    await this.eval((sel) => {
      const el = document.querySelector(sel);
      if (!el) throw new Error(`Missing ${sel}`);
      el.click();
    }, selector);
  }

  async tap(selector) {
    await this.waitFor(selector);
    await this.eval((sel) => {
      const el = document.querySelector(sel);
      if (!el) throw new Error(`Missing ${sel}`);
      el.scrollIntoView({ block: 'center', inline: 'center' });
    }, selector);
    await sleep(40);
    const point = await this.eval((sel) => {
      const el = document.querySelector(sel);
      const rect = el.getBoundingClientRect();
      return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
    }, selector);
    await this.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: point.x, y: point.y }] });
    await this.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await sleep(40);
  }

  async fill(selector, value) {
    await this.waitFor(selector);
    await this.eval((payload) => {
      const el = document.querySelector(payload.selector);
      if (!el) throw new Error(`Missing ${payload.selector}`);
      el.focus();
      el.value = payload.value;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    }, { selector, value: String(value) });
  }

  async focus(selector) {
    await this.waitFor(selector);
    await this.eval((sel) => {
      const el = document.querySelector(sel);
      if (!el) throw new Error(`Missing ${sel}`);
      el.focus({ preventScroll: true });
    }, selector);
  }

  async press(key) {
    const keys = {
      Enter: { key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: '\r' },
      Tab: { key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9, nativeVirtualKeyCode: 9 },
      ' ': { key: ' ', code: 'Space', windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32, text: ' ' },
      Escape: { key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27, nativeVirtualKeyCode: 27 }
    };
    const info = keys[key] || { key, code: key, windowsVirtualKeyCode: 0 };
    await this.send('Input.dispatchKeyEvent', Object.assign({ type: 'keyDown' }, info));
    await this.send('Input.dispatchKeyEvent', Object.assign({ type: 'keyUp' }, info, { text: undefined }));
  }

  async setViewport(width, height) {
    await this.send('Emulation.setDeviceMetricsOverride', {
      width,
      height,
      deviceScaleFactor: 1,
      mobile: Boolean(this.options.hasTouch && width <= 600)
    });
  }

  async screenshot(filePath) {
    const shot = await this.send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(filePath, Buffer.from(shot.data, 'base64'));
  }

  async mouseMove(x, y) {
    await this.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
  }

  async url() {
    return this.eval(() => location.href);
  }

  async waitFor(selector, options = {}) {
    const hidden = Boolean(options.hidden);
    const timeout = options.timeout || 10000;
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      let visible = false;
      try {
        visible = await this.eval((sel) => {
          const el = document.querySelector(sel);
          if (!el) return false;
          if (el.hidden) return false;
          if (el.closest('[hidden]')) return false;
          const style = getComputedStyle(el);
          if (style.display === 'none' || style.visibility === 'hidden') return false;
          const rects = el.getClientRects();
          return rects.length > 0 && (el.offsetWidth > 0 || el.offsetHeight > 0);
        }, selector);
      } catch (_) {
        visible = false;
      }
      if (hidden ? !visible : visible) return true;
      await sleep(20);
    }
    throw new Error(`Timed out waiting for ${hidden ? 'hidden ' : ''}${selector}`);
  }

  async waitForFunction(fn, arg, timeout = 10000) {
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      let result = false;
      try {
        result = await this.eval(fn, arg);
      } catch (_) {
        result = false;
      }
      if (result) return true;
      await sleep(20);
    }
    throw new Error('Timed out waiting for page condition');
  }

  wait(ms) {
    return sleep(ms);
  }

  async close() {
    try { this.ws && this.ws.close(); } catch (_) { /* ignore */ }
    try {
      await fetch(`http://127.0.0.1:${this.backend.port}/json/close/${this.target.id}`);
    } catch (_) { /* ignore */ }
  }
}

class PlaywrightBackend {
  constructor(playwright) {
    this.playwright = playwright;
    this.name = 'playwright';
    this.contexts = [];
  }

  async init() {
    this.browser = await this.playwright.chromium.launch({ executablePath: CHROME, headless: true });
  }

  async newSession(options = {}) {
    const context = await this.browser.newContext({
      viewport: options.viewport || { width: 1366, height: 768 },
      reducedMotion: options.reducedMotion === 'reduce' ? 'reduce' : 'no-preference',
      hasTouch: Boolean(options.hasTouch)
    });
    this.contexts.push(context);
    const page = await context.newPage();
    return new PlaywrightSession(this, context, page, options);
  }

  async closeSessions() {
    for (const context of this.contexts.splice(0)) {
      await context.close().catch(() => {});
    }
  }

  async close() {
    await this.closeSessions();
    await this.browser.close().catch(() => {});
  }
}

class CdpBackend {
  constructor() {
    this.name = 'cdp';
    this.name = 'cdp';
    this.sessions = [];
    this.proc = null;
    this.port = null;
    this.profile = null;
  }

  async init() {
    if (!CHROME) throw new Error('Chrome/Edge executable not found for CDP fallback.');
    if (typeof WebSocket !== 'function' || typeof fetch !== 'function') {
      throw new Error('Node runtime has no built-in WebSocket/fetch for CDP fallback.');
    }
    this.profile = fs.mkdtempSync(path.join(os.tmpdir(), 's1-home-cdp-'));
    const env = { ...process.env };
    delete env.ELECTRON_RUN_AS_NODE;
    this.proc = spawn(CHROME, [
      '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
      '--disable-extensions', '--disable-background-networking', '--disable-component-update',
      '--remote-allow-origins=*', '--remote-debugging-port=0',
      '--user-data-dir=' + this.profile, '--window-size=1366,900', 'about:blank'
    ], { stdio: 'ignore', env });
    const portFile = path.join(this.profile, 'DevToolsActivePort');
    for (let i = 0; i < 150 && !fs.existsSync(portFile); i++) await sleep(100);
    if (!fs.existsSync(portFile)) throw new Error('Chrome did not expose a DevTools port');
    this.port = Number(fs.readFileSync(portFile, 'utf8').trim().split(/\r?\n/)[0]);
  }

  async newSession(options = {}) {
    const targetRes = await fetch(`http://127.0.0.1:${this.port}/json/new?about:blank`, { method: 'PUT' });
    const target = await targetRes.json();
    const session = new CdpSession(this, target, options);
    await session.open();
    this.sessions.push(session);
    return session;
  }

  async closeSessions() {
    for (const session of this.sessions.splice(0)) {
      await session.close().catch(() => {});
    }
  }

  async close() {
    await this.closeSessions();
    if (this.proc) {
      try { this.proc.kill(); } catch (_) { /* ignore */ }
      this.proc = null;
    }
    if (this.profile) {
      try { fs.rmSync(this.profile, { recursive: true, force: true }); } catch (_) { /* ignore */ }
      this.profile = null;
    }
  }
}

async function createBackend() {
  let playwright = null;
  try { playwright = require('playwright'); } catch (_) { playwright = null; }
  if (playwright && CHROME) {
    const backend = new PlaywrightBackend(playwright);
    try {
      await backend.init();
      return backend;
    } catch (_) {
      await backend.close().catch(() => {});
    }
  }
  const backend = new CdpBackend();
  await backend.init();
  return backend;
}

/* ------------------------------------------------------------------ */
/* helpers: static rig server, fixture loading, test registry          */
/* ------------------------------------------------------------------ */

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png'
};

function startStaticServer(rootDir) {
  return new Promise((resolve, reject) => {
    const server = http.createServer((request, response) => {
      try {
        const parsed = new URL(request.url, 'http://127.0.0.1');
        const pathname = decodeURIComponent(parsed.pathname);
        if (pathname === '/favicon.ico') {
          response.writeHead(204);
          response.end();
          return;
        }
        const file = path.resolve(rootDir, '.' + (pathname === '/' ? '/index.html' : pathname));
        const rootWithSep = rootDir.endsWith(path.sep) ? rootDir : rootDir + path.sep;
        if (!file.startsWith(rootWithSep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) {
          response.writeHead(404, { 'Content-Type': 'text/plain' });
          response.end('not found');
          return;
        }
        response.writeHead(200, {
          'Content-Type': MIME[path.extname(file).toLowerCase()] || 'application/octet-stream',
          'Cache-Control': 'no-store'
        });
        fs.createReadStream(file).pipe(response);
      } catch (error) {
        response.writeHead(500, { 'Content-Type': 'text/plain' });
        response.end(String(error.message));
      }
    });
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      resolve({ server, url: `http://127.0.0.1:${server.address().port}` });
    });
  });
}

function loadBaseFixture() {
  const code = fs.readFileSync(path.join(ROOT, 'tmp', 'fixture.js'), 'utf8');
  const sandbox = { window: {} };
  vm.runInNewContext(code, sandbox, { filename: 'tmp/fixture.js' });
  return JSON.parse(JSON.stringify(sandbox.window.S1_FIXTURE));
}

const clone = (value) => JSON.parse(JSON.stringify(value));

const EXPECTED_ASSET_ERROR = /\/static\/rc_(workspace|instruments)\.(css|js)(\?|$)/;

function unexpectedErrors(errors) {
  const bad = [];
  for (const entry of errors) {
    if (entry.type === 'http') {
      if (entry.status >= 400 && !EXPECTED_ASSET_ERROR.test(entry.url || '')) {
        bad.push(`HTTP ${entry.status} ${entry.url}`);
      }
    } else if (entry.type === 'console') {
      const text = entry.text || '';
      if (/rc_workspace|rc_instruments/.test(text)) continue;
      if (/Failed to load resource: the server responded with a status of 404 \(Not Found\)/.test(text)) continue;
      bad.push(`console: ${text}`);
    } else if (entry.type === 'pageerror') {
      bad.push(`pageerror: ${entry.text}`);
    }
  }
  return bad;
}

function assertNoUnexpectedErrors(session, label) {
  const bad = unexpectedErrors(session.errors);
  assert.deepEqual(bad, [], `${label}: unexpected browser errors: ${bad.join(' | ')}`);
}

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

async function runTests(backend, staticBase, baseFixture) {
  /* ================= fixture / rig tests ================= */

  test('rig: full three-key home matches design structure, real mini trace and once-only reveal', async () => {
    const session = await openRig(backend, staticBase, baseFixture);
    const info = await session.eval(() => {
      const q = (s) => document.querySelector(s);
      const visible = (el) => Boolean(el && el.getClientRects().length && !el.closest('[hidden]'));
      const rect = (el) => el.getBoundingClientRect();
      const home = q('[data-s1="home"]');
      const other = q('[data-s1="other-labs-view"]');
      const opens = [...document.querySelectorAll('[data-open-lab]')];
      const trace = q('.s1-preview-svg .s1-preview-trace path');
      const cards = [...document.querySelectorAll('.experiment')];
      return {
        headerClass: q('#header').className,
        headerText: q('#header').innerText.replace(/\s+/g, ' ').trim(),
        bodyClass: document.body.className,
        mainClass: q('#main').className,
        homeVisible: visible(home),
        otherHidden: other.hidden,
        h1: q('#s1-home-title').textContent,
        kicker: q('.s1-home-kicker').innerText.replace(/\s+/g, ' ').trim(),
        heroTitle: q('#s1-hero-title').textContent,
        heroSummary: q('.s1-hero-summary').textContent,
        heroMeta: q('.s1-hero-meta').textContent,
        heroEyebrow: q('.s1-hero-eyebrow').innerText.replace(/\s+/g, ' ').trim(),
        cta: q('[data-open-lab="rc-lowpass"]').innerText.replace(/\s+/g, ' ').trim(),
        openKeys: opens.map((el) => el.dataset.openLab),
        openVisible: opens.map(visible),
        openBottoms: opens.map((el) => rect(el).bottom),
        tracePoints: trace ? (trace.getAttribute('d').match(/[ML]/g) || []).length : 0,
        scopeText: q('.s1-hero-scope').innerText.replace(/\s+/g, ' ').trim(),
        rows: [...document.querySelectorAll('.s1-row')].map((row) => ({
          key: row.dataset.openLab,
          num: row.querySelector('.s1-row-num').textContent,
          title: row.querySelector('.s1-row-title').textContent,
          sub: row.querySelector('.s1-row-sub').textContent,
          hasIcon: Boolean(row.querySelector('.s1-row-icon svg'))
        })),
        otherTrigger: q('[data-s1="other-labs"]').innerText.replace(/\s+/g, ' ').trim(),
        cards,
        cardsVisible: cards.filter(visible).length,
        cardsCount: cards.length,
        groups: [...document.querySelectorAll('[data-s1-group]')].map((g) => g.dataset.s1Group),
        resumeBanner: Boolean(q('.resume-banner,#resume-banner,[data-resume]')),
        images: document.querySelectorAll('.s1-home img').length,
        overflowX: document.documentElement.scrollWidth > innerWidth,
        reveal: (() => {
          const g = q('.s1-preview-trace--reveal');
          return g ? { animation: getComputedStyle(g).animationName, clip: getComputedStyle(g).clipPath } : null;
        })(),
        active: document.activeElement && (document.activeElement.id || document.activeElement.tagName)
      };
    });
    assert.equal(info.headerClass, 's1-header');
    assert.match(info.headerText, /ScopeSense/);
    assert.match(info.headerText, /Demo/);
    assert.match(info.headerText, /Student/);
    assert.match(info.headerText, /Sign out/);
    assert.match(info.bodyClass, /s1-student-body/);
    assert.match(info.mainClass, /s1-main/);
    assert.equal(info.homeVisible, true);
    assert.equal(info.otherHidden, true);
    assert.equal(info.h1, 'My labs');
    assert.match(info.kicker, /EE 471/);
    assert.equal(info.heroTitle, 'RC low-pass filter');
    assert.match(info.heroSummary, /Compare gain and phase at 1 kHz/);
    assert.equal(info.heroMeta, '5 measurements');
    assert.match(info.heroEyebrow, /01\s*\/\s*Practice/i);
    assert.match(info.cta, /Open experiment/);
    assert.deepEqual(info.openKeys, ['rc-lowpass', 'diode-halfwave', 'bjt-bias']);
    assert.deepEqual(info.openVisible, [true, true, true]);
    for (const bottom of info.openBottoms) assert.ok(bottom <= 768, `primary choice extends past 768px: ${bottom}`);
    assert.equal(info.tracePoints, 171, 'hero uses the 171 real mini samples');
    assert.match(info.scopeText, /Simulated output/);
    assert.match(info.scopeText, /1 kHz/);
    assert.match(info.scopeText, /171 samples/);
    assert.match(info.scopeText, /OUT/);
    assert.deepEqual(info.rows.map((row) => row.key), ['diode-halfwave', 'bjt-bias']);
    assert.deepEqual(info.rows.map((row) => row.num), ['02', '03']);
    assert.deepEqual(info.rows.map((row) => row.title), ['Diode transfer curve', 'BJT bias under supply ripple']);
    assert.match(info.rows[0].sub, /İYTE EE315 · 01 · Practice · 3 measurements/);
    assert.match(info.rows[1].sub, /İYTE EE315 · 03 · Practice · 4 measurements/);
    assert.ok(info.rows.every((row) => row.hasIcon));
    assert.match(info.otherTrigger, /Other labs/);
    assert.match(info.otherTrigger, /16 labs in the full library/);
    assert.equal(info.cardsCount, 16);
    assert.equal(info.cardsVisible, 0, 'seeded library stays collapsed on the default home');
    assert.deepEqual(info.groups, ['labs']);
    assert.equal(info.resumeBanner, false);
    assert.equal(info.images, 0);
    assert.equal(info.overflowX, false);
    assert.ok(info.reveal, 'first home render starts the trace reveal');
    assert.equal(info.reveal.animation, 's1-preview-trace-reveal');
    assert.equal(info.active, 's1-home-title');
    await session.wait(700);
    const settled = await session.eval(() => {
      const g = document.querySelector('.s1-preview-trace--reveal');
      return {
        clip: g ? getComputedStyle(g).clipPath : null,
        running: document.getAnimations().filter((animation) => animation.playState === 'running').length
      };
    });
    assert.equal(settled.running, 0);
    assert.match(settled.clip, /inset\(0px 0% 0px 0px\)|inset\(0px\)/);
    const contrast = await session.eval(() => {
      const rgb = (value) => (value.match(/[\d.]+/g) || []).slice(0, 3).map(Number);
      const lum = (value) => {
        const c = rgb(value).map((v) => v / 255).map((v) => (v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4)));
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
      };
      const ratio = (fg, bg) => {
        const a = lum(fg), b = lum(bg);
        return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      };
      const fg = (sel) => getComputedStyle(document.querySelector(sel)).color;
      const bg = (sel) => getComputedStyle(document.querySelector(sel)).backgroundColor;
      return {
        lede: ratio(fg('.s1-home-lede'), bg('body')),
        mutedLink: ratio(fg('.s1-otherbtn-meta'), bg('body')),
        heroSummary: ratio(fg('.s1-hero-summary'), bg('.s1-hero')),
        heroMeta: ratio(fg('.s1-hero-meta'), bg('.s1-hero')),
        axis: ratio(fg('.s1-preview-y'), bg('.s1-preview-plot')),
        footer: ratio(fg('.s1-home-foot'), bg('body')),
        cta: ratio(fg('.s1-hero-cta'), bg('.s1-hero-cta'))
      };
    });
    for (const [label, value] of Object.entries(contrast)) {
      assert.ok(value >= 4.5, `contrast ${label} ${value.toFixed(2)} < 4.5`);
    }
    assertNoUnexpectedErrors(session, 'full home');
  });

  test('rig: home -> RC workspace satisfies the exact 02 contract, refreshed return, focus and once-only reveal', async () => {
    const session = await openRig(backend, staticBase, baseFixture);
    await installMock(session);
    await session.eval(() => {
      const base = api;
      window.__s1.apiCalls = [];
      window.__s1.apiLabs = 0;
      api = async (route, body) => {
        window.__s1.apiCalls.push(route);
        if (route === 'labs') {
          window.__s1.apiLabs++;
          window.__s1.events.push('labs');
        }
        return base(route, body);
      };
      window.__s1.vt = [];
      const original = document.startViewTransition ? document.startViewTransition.bind(document) : null;
      if (original) document.startViewTransition = (cb) => { window.__s1.vt.push(1); return original(cb); };
    });
    const before = await session.eval(() => ({ labs: window.__s1.apiLabs }));
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.waitFor('[data-mock="workspace"]');
    const mounted = await session.eval(() => {
      const s = window.__s1;
      const live = document.getAnimations().map((a) => ({
        name: a.animationName || '', pseudo: a.effect && a.effect.pseudoElement ? a.effect.pseudoElement : '',
        duration: a.effect && a.effect.getTiming ? a.effect.getTiming().duration : null
      }));
      return {
        mounts: s.mounts.length,
        rec: s.mounts[0],
        calls: s.apiCalls.slice(),
        events: s.events.slice(),
        vtCalls: s.vt.length,
        live,
        active: document.activeElement && document.activeElement.id,
        mainClass: document.getElementById('main').className,
        mainText: document.getElementById('main').innerText.replace(/\s+/g, ' ').trim().slice(0, 60),
        scrollY: window.scrollY,
        fixtureDetail: window.S1_FIXTURE.detail
      };
    });
    assert.equal(mounted.mounts, 1);
    assert.equal(mounted.rec.rootIsMain, true, 'mount receives attached #main');
    assert.equal(mounted.rec.connected, true);
    assert.equal(mounted.rec.childCount, 0, 'root is empty before mount');
    assert.deepEqual(mounted.rec.keys, ['detail', 'api', 'onHome', 'onClassic']);
    assert.equal(mounted.rec.apiSame, true, 'existing api helper passed unchanged');
    assert.equal(mounted.rec.onHomeType, 'function');
    assert.equal(mounted.rec.onClassicType, 'function');
    assert.equal(mounted.rec.detail.id, 1);
    assert.equal(mounted.rec.detail.showcase_key, 'rc-lowpass');
    assert.equal(mounted.rec.detail.title, 'RC low-pass filter');
    assert.equal(mounted.rec.detail.mode, 'practice');
    assert.equal(mounted.rec.detail.published, true);
    assert.equal(mounted.rec.detail.archived, false);
    assert.equal(mounted.rec.detail.submitted_at, null);
    assert.deepEqual(mounted.calls, ['labs/1'], 'fresh detail GET happens before mount');
    assert.deepEqual(mounted.events, ['mount']);
    assert.equal(mounted.vtCalls, 1, 'home -> workspace uses View Transitions when supported');
    assert.ok(mounted.live.some((a) => a.name === 's1-vt-in' && a.duration === 280), 'new main animates in 280ms');
    assert.ok(mounted.live.some((a) => a.name === 's1-vt-out' && a.duration === 280), 'old main animates out 280ms');
    assert.equal(mounted.active, 'main');
    assert.equal(mounted.mainClass, 's1-main');
    assert.equal(mounted.scrollY, 0);
    // While the workspace is open the student completes two readings in the fixture.
    await session.eval(() => {
      const item = window.S1_FIXTURE.items.find((entry) => entry.showcase_key === 'rc-lowpass');
      item.done = 2;
    });
    await session.wait(350);
    await session.click('#mockHome');
    await session.waitFor('[data-s1="home"]');
    await session.wait(350);
    const returned = await session.eval(() => {
      const s = window.__s1;
      const target = document.querySelector('[data-s1="home"] [data-open-lab="rc-lowpass"]');
      return {
        releaseCalls: s.releaseCalls,
        labs: s.apiLabs,
        events: s.events.slice(),
        calls: s.apiCalls.slice(),
        heroMeta: document.querySelector('.s1-hero-meta').textContent,
        cta: target.innerText.replace(/\s+/g, ' ').trim(),
        focusKey: document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.openLab : null,
        reveal: Boolean(document.querySelector('.s1-preview-trace--reveal')),
        animationCount: document.getAnimations().length,
        mainClass: document.getElementById('main').className,
        mockGone: !document.querySelector('[data-mock="workspace"]'),
        scrollY: window.scrollY
      };
    });
    assert.equal(returned.releaseCalls, 1, 'release called exactly once');
    assert.equal(returned.labs, before.labs + 1, 'return fetches a fresh library');
    assert.deepEqual(returned.events, ['mount', 'release', 'labs'], 'release runs before replacement and refresh');
    assert.deepEqual(returned.calls, ['labs/1', 'labs'], 'fresh detail then fresh library');
    assert.equal(returned.heroMeta, '2 of 5 measurements recorded');
    assert.match(returned.cta, /Resume experiment/);
    assert.equal(returned.focusKey, 'rc-lowpass', 'focus returns to the opening control');
    assert.equal(returned.reveal, false, 'trace reveal is once-only, not replayed on return');
    assert.equal(returned.animationCount, 0);
    assert.equal(returned.mainClass, 's1-main');
    assert.equal(returned.mockGone, true);
    assert.equal(returned.scrollY, 0);
    // Stale callbacks from the released workspace must be inert.
    await session.eval(() => { window.__s1.opts.onHome(); window.__s1.opts.onHome(); });
    await session.wait(150);
    const afterStale = await session.eval(() => ({
      releaseCalls: window.__s1.releaseCalls, labs: window.__s1.apiLabs, home: Boolean(document.querySelector('[data-s1="home"]'))
    }));
    assert.equal(afterStale.releaseCalls, 1);
    assert.equal(afterStale.labs, before.labs + 1);
    assert.equal(afterStale.home, true);
    assertNoUnexpectedErrors(session, 'mount contract');
  });

  test('rig: onClassic goes straight to openLab(tabIndex) and never bounces back to the featured workspace', async () => {
    const session = await openRig(backend, staticBase, baseFixture);
    await installMock(session);
    await session.eval(() => {
      const base = openLab;
      window.__openCalls = [];
      openLab = function (id, next = 0) {
        window.__openCalls.push({ id, next, releaseCallsAtCall: window.__s1.releaseCalls });
        return base(id, next);
      };
    });
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.waitFor('[data-mock="workspace"]');
    await session.click('#mockClassic');
    await session.waitFor('.tabs');
    const classic = await session.eval(() => ({
      openCalls: window.__openCalls,
      mounts: window.__s1.mounts.length,
      releases: window.__s1.releaseCalls,
      h1: document.querySelector('#main h1').textContent,
      activeTab: document.querySelector('.tabs button.active')?.textContent,
      tabs: [...document.querySelectorAll('.tabs button')].map((b) => b.textContent),
      mainClass: document.getElementById('main').className,
      mainPadding: getComputedStyle(document.getElementById('main')).paddingLeft,
      mockGone: !document.querySelector('[data-mock="workspace"]')
    }));
    assert.deepEqual(classic.openCalls, [{ id: 1, next: 3, releaseCallsAtCall: 1 }]);
    assert.equal(classic.mounts, 1, 'classic route never remounts ScopeRC');
    assert.equal(classic.releases, 1);
    assert.equal(classic.h1, 'RC low-pass filter');
    assert.equal(classic.activeTab, 'Circuit & Bode');
    assert.equal(classic.tabs.length, 6);
    assert.equal(classic.mainClass, '');
    assert.notEqual(classic.mainPadding, '0px');
    assert.equal(classic.mockGone, true);
    // Stale onHome/onClassic after disposal are inert.
    await session.eval(() => { window.__s1.opts.onHome(); window.__s1.opts.onClassic(2); });
    await session.wait(120);
    const stale = await session.eval(() => ({
      releases: window.__s1.releaseCalls,
      openCalls: window.__openCalls.length,
      tabs: Boolean(document.querySelector('.tabs')),
      activeTab: document.querySelector('.tabs button.active')?.textContent
    }));
    assert.equal(stale.releases, 1);
    assert.equal(stale.openCalls, 1);
    assert.equal(stale.tabs, true);
    assert.equal(stale.activeTab, 'Circuit & Bode');
    // Opening the RC lab directly through classic openLab() stays on the bench.
    await session.eval(() => { window.openLab(1, 0); });
    await session.wait(200);
    const direct = await session.eval(() => ({
      mounts: window.__s1.mounts.length,
      h1: document.querySelector('#main h1').textContent,
      activeTab: document.querySelector('.tabs button.active')?.textContent,
      openCalls: window.__openCalls
    }));
    assert.equal(direct.mounts, 1, 'classic openLab never redirects to ScopeRC');
    assert.equal(direct.h1, 'RC low-pass filter');
    assert.equal(direct.activeTab, 'Measurements');
    assert.equal(direct.openCalls.length, 2);
    const back = await session.eval(() => {
      const b = document.querySelector('#main .text');
      if (!b) return false;
      b.click();
      return true;
    });
    assert.equal(back, true);
    await session.waitFor('[data-s1="home"]');
    // Companion rows use the original bench route too.
    await installRigCompanionDetails(session);
    await session.click('[data-open-lab="diode-halfwave"]');
    await session.waitFor('.tabs');
    const companion = await session.eval(() => ({
      mounts: window.__s1.mounts.length,
      openCalls: window.__openCalls.slice(-1),
      mainClass: document.getElementById('main').className
    }));
    assert.equal(companion.mounts, 1);
    assert.equal(companion.openCalls[0].id, 4);
    assert.equal(companion.mainClass, '');
    assertNoUnexpectedErrors(session, 'classic route');
  });

  test('rig: missing module and every failed detail recheck use the original route (key, publication, archive, submitted, exam, ID)', async () => {
    // Missing module: RC click goes straight to openLab without attempting our detail flow.
    const noModule = await openRig(backend, staticBase, baseFixture);
    await noModule.eval(() => {
      delete window.ScopeRC;
      const base = openLab;
      window.__openCalls = [];
      openLab = function (id, next = 0) { window.__openCalls.push({ id, next }); return base(id, next); };
    });
    await noModule.click('[data-open-lab="rc-lowpass"]');
    await noModule.waitFor('.tabs');
    const missing = await noModule.eval(() => ({
      openCalls: window.__openCalls,
      h1: document.querySelector('#main h1').textContent,
      mock: Boolean(document.querySelector('[data-mock="workspace"]'))
    }));
    assert.deepEqual(missing.openCalls, [{ id: 1, next: 0 }]);
    assert.equal(missing.h1, 'RC low-pass filter');
    assert.equal(missing.mock, false);
    await noModule.close();

    // A module whose mount throws falls back to the classic bench instead of trapping the student.
    const throwing = await openRig(backend, staticBase, baseFixture);
    await throwing.eval(() => {
      window.__mountAttempts = 0;
      window.ScopeRC = { mount() { window.__mountAttempts++; throw new Error('Mount failed locally.'); } };
    });
    await throwing.click('[data-open-lab="rc-lowpass"]');
    await throwing.waitFor('.tabs');
    const recovered = await throwing.eval(() => ({
      attempts: window.__mountAttempts,
      h1: document.querySelector('#main h1').textContent,
      mainClass: document.getElementById('main').className,
      toast: document.querySelector('#toast').textContent,
      home: Boolean(document.querySelector('[data-s1="home"]'))
    }));
    assert.equal(recovered.attempts, 1);
    assert.equal(recovered.h1, 'RC low-pass filter');
    assert.equal(recovered.mainClass, '');
    assert.match(recovered.toast, /Mount failed locally\./);
    assert.equal(recovered.home, false);
    assert.deepEqual(unexpectedErrors(throwing.errors).filter((line) => !/Mount failed locally/.test(line)), []);
    await throwing.close();

    // Module present, but detail GET contradicts the summary in each way.
    const session = await openRig(backend, staticBase, baseFixture);
    await installMock(session);
    await session.eval(() => {
      window.__origDetail = JSON.parse(JSON.stringify(window.S1_FIXTURE.detail));
      const base = api;
      window.__detailCalls = [];
      api = async (route, body) => {
        if (route === 'labs/1') {
          window.__detailCalls.push(route);
          return JSON.parse(JSON.stringify(window.S1_FIXTURE.detail));
        }
        return base(route, body);
      };
    });
    const mutations = [
      ['wrong key', (d) => { d.showcase_key = 'diode-halfwave'; }],
      ['wrong kind', (d) => { d.kind = 'assignment'; }],
      ['unpublished', (d) => { d.published = false; }],
      ['archived', (d) => { d.archived = true; }],
      ['submitted', (d) => { d.submitted_at = '2026-01-02T10:00:00Z'; }],
      ['exam', (d) => { d.mode = 'exam'; d.policy = { mode: 'exam', hide_expected: true, results_released: false }; }],
      ['wrong ID', (d) => { d.id = 999; }]
    ];
    for (const [label, mutate] of mutations) {
      await session.eval((payload) => {
        const f = window.S1_FIXTURE;
        const restored = JSON.parse(JSON.stringify(window.__origDetail));
        eval(`(${payload.mutateSrc})`)(restored);
        Object.keys(f.detail).forEach((key) => { delete f.detail[key]; });
        Object.assign(f.detail, restored);
        window.__s1.apiCalls = [];
      }, { mutateSrc: mutate.toString() });
      await session.eval(() => {
        // Refresh home after the previous classic bench iteration.
        if (document.querySelector('[data-mock="workspace"]')) {
          throw new Error('workspace mock must not be mounted for ineligible detail');
        }
        const back = document.querySelector('#main .text');
        if (back && document.querySelector('.tabs')) back.click();
      });
      if (await session.eval(() => Boolean(document.querySelector('.tabs')))) {
        await session.waitFor('[data-s1="home"]');
        await session.wait(60);
      }
      await session.click('[data-open-lab="rc-lowpass"]');
      await session.waitFor('.tabs');
      const after = await session.eval(() => ({
        mounts: window.__s1.mounts.length,
        h1: document.querySelector('#main h1').textContent,
        mainClass: document.getElementById('main').className,
        detailTitle: document.querySelector('#main h1').textContent
      }));
      assert.equal(after.mounts, 0, `${label}: ScopeRC must not mount`);
      assert.equal(after.h1, 'RC low-pass filter', `${label}: original bench opens`);
      assert.equal(after.mainClass, '', `${label}: legacy main layout restored`);
      await session.eval(() => { window.scrollTo(0, 0); });
      const wentBack = await session.eval(() => {
        const back = document.querySelector('#main .text');
        if (!back) return false;
        back.click();
        return true;
      });
      assert.equal(wentBack, true, `${label}: back control exists on bench`);
      await session.waitFor('[data-s1="home"]');
      await session.wait(80);
      // restore detail before next mutation loop
      await session.eval(() => {
        const restored = JSON.parse(JSON.stringify(window.__origDetail));
        const f = window.S1_FIXTURE;
        Object.keys(f.detail).forEach((key) => { delete f.detail[key]; });
        Object.assign(f.detail, restored);
      });
    }
    assertNoUnexpectedErrors(session, 'detail rechecks');
  });

  test('rig: partial keys, RC missing, no keys, zero items, duplicated keys, title independence and real progress', async () => {
    // Partial: only rc + bjt keep keys.
    const partialFixture = clone(baseFixture);
    partialFixture.items.find((i) => i.showcase_key === 'diode-halfwave').showcase_key = null;
    let session = await openRig(backend, staticBase, partialFixture);
    let info = await session.eval(() => ({
      openKeys: [...document.querySelectorAll('[data-open-lab]')].map((x) => x.dataset.openLab),
      rows: [...document.querySelectorAll('.s1-row')].map((r) => [r.dataset.openLab, r.querySelector('.s1-row-num').textContent]),
      other: document.querySelector('[data-s1="other-labs"]').innerText.replace(/\s+/g, ' ')
    }));
    assert.deepEqual(info.openKeys, ['rc-lowpass', 'bjt-bias']);
    assert.deepEqual(info.rows, [['bjt-bias', '03']]);
    assert.match(info.other, /16 labs/);
    await session.close();

    // RC key missing, companions still present.
    const rcMissingFixture = clone(baseFixture);
    rcMissingFixture.items.find((i) => i.showcase_key === 'rc-lowpass').showcase_key = null;
    session = await openRig(backend, staticBase, rcMissingFixture);
    info = await session.eval(() => ({
      reason: document.querySelector('[data-s1="hero-empty"]')?.dataset.emptyReason,
      heroTitle: document.querySelector('#s1-hero-title').textContent,
      cta: document.querySelector('[data-s1="hero-empty"] [data-s1="empty-hero-action"]').innerText.replace(/\s+/g, ' ').trim(),
      openKeys: [...document.querySelectorAll('[data-open-lab]')].map((x) => x.dataset.openLab),
      trace: Boolean(document.querySelector('.s1-preview-svg .s1-preview-trace path')),
      scopeText: document.querySelector('.s1-hero-scope').innerText.replace(/\s+/g, ' ')
    }));
    assert.equal(info.reason, 'rc-unavailable');
    assert.match(info.heroTitle, /RC low-pass filter is unavailable/);
    assert.match(info.cta, /Browse other labs/);
    assert.deepEqual(info.openKeys, ['diode-halfwave', 'bjt-bias']);
    assert.equal(info.trace, false, 'missing RC never fabricates a preview trace');
    assert.match(info.scopeText, /Preview unavailable/);
    await session.click('[data-s1="hero-empty"] [data-s1="empty-hero-action"]');
    await session.waitFor('[data-s1="other-labs-view"]');
    info = await session.eval(() => ({ homeHidden: document.querySelector('[data-s1="home"]').hidden, cards: document.querySelectorAll('.experiment').length }));
    assert.equal(info.homeHidden, true);
    assert.equal(info.cards, 16);
    await session.close();

    // No keys at all.
    const noKeysFixture = clone(baseFixture);
    noKeysFixture.items.forEach((i) => { delete i.showcase_key; });
    session = await openRig(backend, staticBase, noKeysFixture);
    info = await session.eval(() => ({
      reason: document.querySelector('[data-s1="hero-empty"]')?.dataset.emptyReason,
      title: document.querySelector('#s1-hero-title').textContent,
      openKeys: [...document.querySelectorAll('[data-open-lab]')].map((x) => x.dataset.openLab),
      rows: document.querySelectorAll('.s1-row').length,
      trace: Boolean(document.querySelector('.s1-preview-svg .s1-preview-trace path')),
      cta: document.querySelector('[data-s1="empty-hero-action"]').innerText.replace(/\s+/g, ' ').trim(),
      other: document.querySelector('[data-s1="other-labs"]').innerText.replace(/\s+/g, ' ')
    }));
    assert.equal(info.reason, 'no-featured');
    assert.match(info.title, /No featured labs right now/);
    assert.deepEqual(info.openKeys, []);
    assert.equal(info.rows, 0);
    assert.equal(info.trace, false);
    assert.match(info.cta, /Open other labs/);
    assert.match(info.other, /16 labs/);
    assertNoUnexpectedErrors(session, 'no keys');
    await session.close();

    // Zero items.
    const zeroFixture = clone(baseFixture);
    zeroFixture.items = [];
    session = await openRig(backend, staticBase, zeroFixture);
    info = await session.eval(() => ({
      reason: document.querySelector('[data-s1="hero-empty"]')?.dataset.emptyReason,
      title: document.querySelector('#s1-hero-title').textContent,
      openKeys: document.querySelectorAll('[data-open-lab]').length,
      other: document.querySelector('[data-s1="other-labs"]').innerText.replace(/\s+/g, ' '),
      cards: document.querySelectorAll('.experiment').length
    }));
    assert.equal(info.reason, 'empty');
    assert.match(info.title, /No labs are available yet/);
    assert.equal(info.openKeys, 0);
    assert.match(info.other, /No labs in the library/);
    assert.equal(info.cards, 0);
    await session.click('[data-s1="other-labs"]');
    await session.waitFor('[data-s1="other-labs-view"]');
    const emptyOther = await session.eval(() => ({
      text: document.querySelector('[data-s1="other-labs-view"]').innerText.replace(/\s+/g, ' '),
      groups: document.querySelectorAll('[data-s1-group]').length
    }));
    assert.match(emptyOther.text, /No labs are available for this account yet\./);
    assert.equal(emptyOther.groups, 0);
    assertNoUnexpectedErrors(session, 'zero items');
    await session.close();

    // Duplicates: keys win regardless of array order/title; canonical (lowest id) shown once.
    const duplicateFixture = clone(baseFixture);
    const canonicalRc = duplicateFixture.items.find((i) => i.showcase_key === 'rc-lowpass');
    const decoyRc = clone(canonicalRc);
    decoyRc.id = 100;
    decoyRc.title = 'Duplicate RC decoy';
    decoyRc.done = 4;
    const decoyDiode = clone(duplicateFixture.items.find((i) => i.showcase_key === 'diode-halfwave'));
    decoyDiode.id = 101;
    decoyDiode.title = 'Duplicate diode decoy';
    duplicateFixture.items.unshift(decoyRc, decoyDiode);
    canonicalRc.title = 'Frequency response studio';
    canonicalRc.done = 2;
    const titleDecoy = duplicateFixture.items.find((i) => i.id === 10);
    titleDecoy.title = 'RC low-pass filter';
    duplicateFixture.items.unshift(titleDecoy);
    session = await openRig(backend, staticBase, duplicateFixture);
    info = await session.eval(() => ({
      openKeys: [...document.querySelectorAll('[data-open-lab]')].map((x) => x.dataset.openLab),
      heroTitle: document.querySelector('#s1-hero-title').textContent,
      rows: [...document.querySelectorAll('.s1-row-title')].map((x) => x.textContent),
      heroMeta: document.querySelector('.s1-hero-meta').textContent,
      cta: document.querySelector('[data-open-lab="rc-lowpass"]').innerText.replace(/\s+/g, ' ').trim(),
      cards: document.querySelectorAll('.experiment').length,
      heroCount: document.querySelectorAll('.s1-hero').length
    }));
    assert.deepEqual(info.openKeys, ['rc-lowpass', 'diode-halfwave', 'bjt-bias']);
    assert.equal(info.heroTitle, 'Frequency response studio', 'chosen by showcase_key + canonical id, never by title or array offset');
    assert.deepEqual(info.rows, ['Diode transfer curve', 'BJT bias under supply ripple']);
    assert.equal(info.heroMeta, '2 of 5 measurements recorded');
    assert.match(info.cta, /Resume experiment/);
    assert.equal(info.heroCount, 1);
    assert.equal(info.cards, duplicateFixture.items.length, 'all legitimate records remain reachable in Other labs');
    assertNoUnexpectedErrors(session, 'duplicates');
    await session.close();
  });

  test('rig: exam RC summary shows an honest hidden preview and routes classic; hostile text never executes', async () => {
    const fixture = clone(baseFixture);
    const rc = fixture.items.find((i) => i.showcase_key === 'rc-lowpass');
    rc.mode = 'exam';
    rc.policy = { mode: 'exam', hide_expected: true, results_released: false, ai_mode: 'disabled', max_hints: 1 };
    rc.mini = [];
    fixture.detail.mode = 'exam';
    fixture.detail.policy = rc.policy;
    const hostile = '<img src=x onerror="window.__xss=1"> " onfocus="window.__xss=2" <script>window.__xss=3</script>';
    rc.title = `RC ${hostile}`;
    rc.summary = `Summary ${hostile}`;
    fixture.detail.title = rc.title;
    fixture.detail.summary = rc.summary;
    const session = await openRig(backend, staticBase, fixture);
    await installMock(session);
    const home = await session.eval(() => ({
      eyebrow: document.querySelector('.s1-hero-eyebrow').innerText.replace(/\s+/g, ' ').trim(),
      title: document.querySelector('#s1-hero-title').textContent,
      summary: document.querySelector('.s1-hero-summary').textContent,
      trace: Boolean(document.querySelector('.s1-preview-svg .s1-preview-trace path')),
      scope: document.querySelector('.s1-hero-scope').innerText.replace(/\s+/g, ' ').trim(),
      xss: window.__xss,
      images: document.querySelectorAll('.s1-home img').length,
      scripts: document.querySelectorAll('.s1-home script').length,
      titleIsText: document.querySelector('#s1-hero-title').textContent.includes('<img src=x onerror='),
      overflowX: document.documentElement.scrollWidth > innerWidth
    }));
    assert.match(home.eyebrow, /Exam mode/i);
    assert.ok(home.title.includes('<img src=x onerror='), 'hostile title rendered as text');
    assert.ok(home.summary.includes('<script>window.__xss=3</script>'), 'hostile summary rendered as text');
    assert.equal(home.trace, false);
    assert.match(home.scope, /Reference hidden in exam mode/);
    assert.equal(home.xss, undefined);
    assert.equal(home.images, 0);
    assert.equal(home.scripts, 0);
    assert.equal(home.titleIsText, true);
    assert.equal(home.overflowX, false);
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.waitFor('.tabs');
    const opened = await session.eval(() => ({
      mounts: window.__s1.mounts.length,
      h1: document.querySelector('#main h1').textContent,
      examNote: document.querySelector('.note.warn')?.innerText || '',
      mainClass: document.getElementById('main').className
    }));
    assert.equal(opened.mounts, 0, 'exam RC never mounts ScopeRC');
    assert.ok(opened.h1.includes('<img src=x onerror='));
    assert.match(opened.examNote, /Exam mode active/);
    assert.equal(opened.mainClass, '');
    assertNoUnexpectedErrors(session, 'exam hostile');
  });

  test('rig: Other labs search, assignment shortcut in focus, archived group, legacy validation and hostile text', async () => {
    const fixture = clone(baseFixture);
    const hostile = '<img src=x onerror="window.__xss=1"> Midterm " onfocus="window.__xss=2"';
    fixture.items.push(
      {
        id: 901, assignment_id: 901, kind: 'assignment', mode: 'exam',
        policy: { mode: 'exam', hide_expected: true, results_released: false, ai_mode: 'disabled', max_hints: 1 },
        course: 'İYTE EE315 · Exam', title: hostile, summary: 'Assigned exam summary', mini: [],
        count: 3, section_count: 1, approved_count: 1, published: true, archived: false, frequency: 1000,
        updated: '2026-01-01', done: 0, done_sections: 0, active_section_id: 88, submitted_at: null, fault: null
      },
      {
        id: 902, assignment_id: 902, kind: 'assignment', mode: 'practice', policy: { mode: 'practice' },
        course: 'İYTE EE315 · Exam', title: 'Archived practice assignment', summary: 'Old assignment', mini: [],
        count: 2, section_count: 1, approved_count: 1, published: true, archived: true, frequency: 1000,
        updated: '2025-12-01', done: 0, done_sections: 0, active_section_id: 89, submitted_at: null, fault: null
      },
      {
        id: 903, assignment_id: 903, kind: 'assignment', mode: 'practice', policy: { mode: 'practice' },
        course: 'MIT 6.101', title: 'Second active assignment', summary: 'Second assignment', mini: [],
        count: 1, section_count: 1, approved_count: 1, published: true, archived: false, frequency: 1000,
        updated: '2026-01-03', done: 0, done_sections: 0, active_section_id: 90, submitted_at: null, fault: null
      },
      {
        id: 50, assignment_id: null, kind: 'experiment', mode: 'practice', policy: { mode: 'practice' },
        course: 'EE315 archive', title: 'Archived RC copy', summary: 'Archived lab summary', mini: canonicalMini(fixture),
        count: 5, published: true, archived: true, frequency: 1000, updated: '2025-01-01', done: 0, submitted_at: null, fault: null
      },
      {
        id: 51, assignment_id: null, kind: 'experiment', mode: 'practice', policy: { mode: 'practice' },
        course: '<b>Hostile course</b>', title: 'Hostile <svg onload="window.__xss=4"> item', summary: 'Has broken mini',
        mini: [['bad', 1], null, {}], count: 1, published: true, archived: false, frequency: 1000, updated: '2026-01-01', done: 0, submitted_at: null, fault: null
      }
    );
    const session = await openRig(backend, staticBase, fixture);
    await session.eval(() => {
      const f = window.S1_FIXTURE;
      const base = api;
      window.__apiRoutes = [];
      api = async (route, body) => {
        window.__apiRoutes.push(route);
        if (route === 'assignments/901') {
          const d = JSON.parse(JSON.stringify(f.detail));
          d.mode = 'exam';
          d.policy = { mode: 'exam', hide_expected: true, results_released: false, ai_mode: 'disabled', max_hints: 1 };
          d.simulation = { frequency: 1000, output: 'out', redacted: true };
          d.readings = d.readings.map((r) => ({ metric: r.metric, label: r.label, tolerance: r.tolerance, absolute: r.absolute }));
          d.values = {};
          d.analysis = { redacted: true };
          d.progress = {};
          d.questions = d.questions.map((q) => ({ text: q.text, unit: q.unit }));
          return {
            id: 901, assignment_id: 901, kind: 'assignment', mode: 'exam',
            policy: d.policy, course: 'İYTE EE315 · Exam', title: 'Midterm practical', summary: 'Assigned exam.',
            count: 3, section_count: 1, approved_count: 1, published: true, archived: false, frequency: 1000,
            updated: '2026-01-01', done: 0, done_sections: 0, active_section_id: 88, submitted_at: null, fault: null,
            source: 'Assigned exam', pages: [], config: {}, notes: '', has_sessions: false,
            sections: [{ id: 88, order: 0, title: 'Section A', figure: 'Fig. 1', source_page: 1, required: true, approved: true, incomplete_reason: '', ready: true, experiment_id: 1, count: 3, question_count: 0, done: 0, completed: false, fault: null, has_notes: false }],
            active_section: d
          };
        }
        if (route === 'validation') {
          return { photos: [], simulations: [] };
        }
        return base(route, body);
      };
    });
    const home = await session.eval(() => ({
      shortcut: document.querySelector('[data-s1="assignments-shortcut"]')?.innerText.replace(/\s+/g, ' ').trim(),
      shortcutAria: document.querySelector('[data-s1="assignments-shortcut"]')?.getAttribute('aria-label'),
      otherMeta: document.querySelector('[data-s1="other-labs"]').innerText.replace(/\s+/g, ' ').trim(),
      xss: window.__xss,
      images: document.querySelectorAll('.s1-home img').length,
      svgs: document.querySelectorAll('.s1-home svg[onload]').length,
      foo: document.querySelectorAll('.s1-home b').length,
      textHasHostile: document.querySelector('[data-s1="assignments-shortcut"]').textContent.includes('<img src=x onerror='),
      overflowX: document.documentElement.scrollWidth > innerWidth
    }));
    assert.match(home.shortcut, /2 assignments · 1 exam/);
    assert.match(home.shortcut, /<img src=x onerror=/);
    assert.equal(home.xss, undefined);
    assert.equal(home.images, 0);
    assert.equal(home.svgs, 0);
    assert.equal(home.foo, 0);
    assert.equal(home.textHasHostile, true);
    assert.match(home.otherMeta, new RegExp(`${fixture.items.length} labs`));
    assert.equal(home.overflowX, false);
    // Shortcut opens Other labs and moves focus/scroll to the assignments group.
    await session.click('[data-s1="assignments-shortcut"]');
    await session.waitFor('[data-s1="other-labs-view"]');
    await session.wait(350);
    const other = await session.eval(() => {
      const view = document.querySelector('[data-s1="other-labs-view"]');
      const groups = [...view.querySelectorAll('[data-s1-group]')].map((g) => [g.dataset.s1Group, g.hidden, g.querySelectorAll('.experiment').length]);
      const firstCard = view.querySelector('[data-s1-group="assignments"] .experiment');
      return {
        homeHidden: document.querySelector('[data-s1="home"]').hidden,
        groups,
        showing: document.querySelector('#showing').textContent,
        activeGroup: document.activeElement?.dataset?.s1Group || null,
        firstCardText: firstCard.innerText.replace(/\s+/g, ' '),
        firstMini: firstCard.querySelector('.s1-lib-mini-empty')?.textContent || '',
        xss: window.__xss,
        images: view.querySelectorAll('img').length,
        overflowX: document.documentElement.scrollWidth > innerWidth,
        groupTop: view.querySelector('[data-s1-group="assignments"]').getBoundingClientRect().top
      };
    });
    assert.equal(other.homeHidden, true);
    assert.deepEqual(other.groups.map((g) => g[0]), ['assignments', 'labs', 'archived']);
    assert.deepEqual(other.groups.map((g) => g[1]), [false, false, false]);
    assert.equal(other.groups[0][2], 2);
    assert.equal(other.groups[2][2], 2, 'archived assignment and archived experiment stay reachable');
    assert.equal(other.activeGroup, 'assignments');
    assert.ok(other.groupTop <= 140, 'assignments shortcut scrolls the group into view');
    assert.match(other.firstCardText, /Exam mode/);
    assert.match(other.firstCardText, /Reference hidden/);
    assert.doesNotMatch(other.firstCardText, /1\.69|0\.598|32\.14|-1\.44/, 'no expected values leak into exam cards');
    assert.equal(other.firstMini, 'Reference hidden');
    assert.equal(other.xss, undefined);
    assert.equal(other.images, 0);
    assert.equal(other.overflowX, false);
    // Search narrows cards, hides empty groups and restores cleanly.
    await session.fill('#findLab', 'midterm');
    await session.wait(60);
    const filtered = await session.eval(() => ({
      showing: document.querySelector('#showing').textContent,
      groups: [...document.querySelectorAll('[data-s1-group]')].map((g) => [g.dataset.s1Group, g.hidden, [...g.querySelectorAll('.experiment')].filter((c) => c.style.display !== 'none').length]),
      noResults: document.querySelector('#s1-no-results').hidden
    }));
    assert.equal(filtered.showing, `1 of ${fixture.items.length} experiments`);
    assert.deepEqual(filtered.groups, [['assignments', false, 1], ['labs', true, 0], ['archived', true, 0]]);
    assert.equal(filtered.noResults, true);
    await session.fill('#findLab', 'zzzz-no-match');
    await session.wait(60);
    const none = await session.eval(() => ({
      showing: document.querySelector('#showing').textContent,
      noResults: document.querySelector('#s1-no-results').hidden,
      groups: [...document.querySelectorAll('[data-s1-group]')].map((g) => g.hidden)
    }));
    assert.equal(none.showing, `0 of ${fixture.items.length} experiments`);
    assert.equal(none.noResults, false);
    assert.deepEqual(none.groups, [true, true, true]);
    await session.fill('#findLab', '');
    await session.wait(60);
    const restored = await session.eval(() => [...document.querySelectorAll('[data-s1-group]')].map((g) => g.hidden));
    assert.deepEqual(restored, [false, false, false]);
    // Legacy Validation results action stays wired and returns to the refreshed student home.
    await session.click('.s1-lib-ghost');
    await session.waitForFunction(() => document.querySelector('#main h1')?.textContent === 'How reliable are the results?');
    const validation = await session.eval(() => ({ h1: document.querySelector('#main h1').textContent, mainClass: document.getElementById('main').className }));
    assert.equal(validation.mainClass, '');
    await session.eval(() => { document.querySelector('#main .text').click(); });
    await session.waitFor('[data-s1="home"]');
    await session.wait(80);
    // Open the exam assignment card -> existing assignment route with exam policy hiding expected values.
    await session.eval(() => { document.querySelector('[data-s1="other-labs"]').click(); });
    await session.waitFor('[data-s1="other-labs-view"]');
    await session.wait(350);
    await session.eval(() => { document.querySelector('[data-s1-group="assignments"] .experiment button').click(); });
    await session.waitFor('.assignment-shell');
    const assignment = await session.eval(() => ({
      h1: document.querySelector('#main h1').textContent,
      examNote: document.querySelector('.note.warn')?.innerText || '',
      headerCells: [...document.querySelectorAll('#content .table th')].map((th) => th.textContent),
      text: document.querySelector('#main').innerText,
      mainClass: document.getElementById('main').className
    }));
    assert.equal(assignment.h1, 'Midterm practical');
    assert.match(assignment.examNote, /Exam mode active/);
    assert.ok(assignment.headerCells.length > 0);
    assert.ok(!assignment.headerCells.includes('Expected'), 'exam assignment hides expected column');
    assert.ok(!/1\.693|0\.5987|-32\.14/.test(assignment.text), 'no expected values rendered for exam assignment');
    assert.equal(assignment.mainClass, '');
    // Narrow viewport also stays free of horizontal overflow with hostile/archived data.
    await session.setViewport(390, 844);
    await session.wait(100);
    const mobileHome = await session.eval(() => {
      document.querySelector('#main .text')?.click();
      return true;
    });
    assert.equal(mobileHome, true);
    await session.waitFor('[data-s1="home"]');
    await session.wait(100);
    const narrow = await session.eval(() => ({
      overflowX: document.documentElement.scrollWidth > innerWidth,
      shortcutOverflow: document.querySelector('[data-s1="assignments-shortcut"]').getBoundingClientRect().right <= innerWidth + 0.5,
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth
    }));
    assert.equal(narrow.overflowX, false, `narrow hostile home overflow ${narrow.scrollWidth}/${narrow.innerWidth}`);
    assert.equal(narrow.shortcutOverflow, true);
    assertNoUnexpectedErrors(session, 'other labs');
  });

  test('rig: loading, library failure + retry, detail failure, stale slow replies, rapid return and session expiry', async () => {
    // Loading state and library failure -> retry.
    let session = await openRig(backend, staticBase, baseFixture);
    await session.eval(() => {
      const base = api;
      window.__calls = [];
      window.__failLabs = 1;
      window.__labsDelay = 300;
      api = async (route, body) => {
        window.__calls.push(route);
        if (route === 'labs' && window.__labsDelay) await new Promise((r) => setTimeout(r, window.__labsDelay));
        if (route === 'labs' && window.__failLabs > 0) {
          window.__failLabs--;
          throw new Error('Library temporarily unavailable.');
        }
        return base(route, body);
      };
    });
    await session.eval(() => { S1Home.reset(); });
    await session.eval(() => { S1Home.showHome(); });
    await session.wait(10);
    let loading = await session.eval(() => ({
      status: document.querySelector('[role="status"]')?.innerText.replace(/\s+/g, ' ').trim() || '',
      header: document.querySelector('#header').innerText.includes('ScopeSense')
    }));
    // The loading shell must be visible while the delayed library request is pending.
    assert.match(loading.status, /Loading your labs/);
    await session.waitFor('[role="alert"]');
    let failure = await session.eval(() => ({
      alert: document.querySelector('[role="alert"]')?.innerText.replace(/\s+/g, ' ').trim() || '',
      retry: Boolean(document.querySelector('[data-s1="retry"]')),
      h1: document.querySelector('#main h1')?.textContent,
      home: Boolean(document.querySelector('[data-s1="home"]')),
      header: document.querySelector('#header').innerText.includes('ScopeSense')
    }));
    assert.match(failure.alert, /Library temporarily unavailable/);
    assert.equal(failure.retry, true);
    assert.equal(failure.home, false);
    assert.match(failure.h1, /Could not load your labs/);
    assert.equal(failure.header, true);
    await session.click('[data-s1="retry"]');
    await session.waitFor('[data-s1="home"]');
    const retried = await session.eval(() => ({ home: true, calls: window.__calls.filter((r) => r === 'labs').length }));
    assert.equal(retried.home, true);
    assert.equal(retried.calls, 2);
    // Slow initial loading shell is visible while pending.
    await session.eval(() => { window.__labsDelay = 350; S1Home.showHome(); });
    await session.wait(20);
    loading = await session.eval(() => document.querySelector('[role="status"]')?.innerText.replace(/\s+/g, ' ').trim() || '');
    assert.match(loading, /Loading your labs/);
    await session.waitFor('[data-s1="home"]');
    await session.close();

    // Detail failure restores the CTA; next click succeeds. Double click sends one detail GET.
    session = await openRig(backend, staticBase, baseFixture);
    await installMock(session);
    await session.eval(() => {
      const base = api;
      window.__detailCalls = 0;
      window.__failDetail = 1;
      window.__detailDelay = 0;
      api = async (route, body) => {
        if (route === 'labs') window.__s1.apiLabs++;
        if (route === 'labs/1') {
          window.__detailCalls++;
          if (window.__detailDelay) await new Promise((r) => setTimeout(r, window.__detailDelay));
          if (window.__failDetail > 0) {
            window.__failDetail--;
            throw new Error('Forced detail failure.');
          }
        }
        return base(route, body);
      };
    });
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.waitForFunction(() => document.querySelector('#toast')?.textContent.includes('Forced detail failure.'));
    const failed = await session.eval(() => {
      const btn = document.querySelector('[data-open-lab="rc-lowpass"]');
      return {
        mounts: window.__s1.mounts.length,
        busy: btn.classList.contains('s1-home-busy'),
        ariaBusy: btn.getAttribute('aria-busy'),
        label: btn.innerText.replace(/\s+/g, ' ').trim(),
        home: Boolean(document.querySelector('[data-s1="home"]')),
        detailCalls: window.__detailCalls
      };
    });
    assert.equal(failed.mounts, 0);
    assert.equal(failed.busy, false);
    assert.equal(failed.ariaBusy, null);
    assert.match(failed.label, /Open experiment/);
    assert.equal(failed.home, true);
    assert.equal(failed.detailCalls, 1);
    await session.eval(() => { window.__detailDelay = 220; });
    await session.eval(() => {
      document.querySelector('[data-open-lab="rc-lowpass"]').click();
      document.querySelector('[data-open-lab="rc-lowpass"]').click();
    });
    await session.wait(60);
    const pending = await session.eval(() => ({
      detailCalls: window.__detailCalls,
      busy: document.querySelector('[data-open-lab="rc-lowpass"]').classList.contains('s1-home-busy'),
      label: document.querySelector('[data-open-lab="rc-lowpass"]').innerText.replace(/\s+/g, ' ').trim()
    }));
    assert.equal(pending.detailCalls, 2, 'double click keeps one in-flight request');
    assert.equal(pending.busy, true);
    assert.match(pending.label, /Opening/);
    await session.waitFor('[data-mock="workspace"]');
    assert.equal(await session.eval(() => window.__s1.mounts.length), 1);
    // Rapid double onHome: release once and one fresh library request only.
    await session.eval(() => { window.__s1.apiLabs = 0; window.__s1.opts.onHome(); window.__s1.opts.onHome(); });
    await session.waitFor('[data-s1="home"]');
    await session.wait(350);
    const rapidReturn = await session.eval(() => ({ releases: window.__s1.releaseCalls, labs: window.__s1.apiLabs, home: true }));
    assert.equal(rapidReturn.releases, 1);
    assert.equal(rapidReturn.labs, 1);
    await session.close();

    // Stale slow detail reply after switching to Other labs never mounts.
    session = await openRig(backend, staticBase, baseFixture);
    await installMock(session);
    await session.eval(() => {
      const base = api;
      window.__slowDetail = true;
      window.__detailCalls = 0;
      api = async (route, body) => {
        if (route === 'labs/1') {
          window.__detailCalls++;
          if (window.__slowDetail) {
            window.__slowDetail = false;
            await new Promise((r) => setTimeout(r, 320));
          }
        }
        return base(route, body);
      };
    });
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.click('[data-s1="other-labs"]');
    await session.waitFor('[data-s1="other-labs-view"]');
    await session.wait(500);
    const stale = await session.eval(() => ({
      mounts: window.__s1.mounts.length,
      homeHidden: document.querySelector('[data-s1="home"]').hidden,
      otherHidden: document.querySelector('[data-s1="other-labs-view"]').hidden,
      detailCalls: window.__detailCalls,
      view: S1Home._state.view,
      pending: S1Home._state.pending
    }));
    assert.equal(stale.mounts, 0, 'late detail reply is ignored after navigation');
    assert.equal(stale.homeHidden, true);
    assert.equal(stale.otherHidden, false);
    assert.equal(stale.pending, null);
    await session.click('.s1-other-back');
    await session.waitFor('[data-s1="home"]');
    await session.wait(350);
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.waitFor('[data-mock="workspace"]');
    assert.equal(await session.eval(() => window.__s1.mounts.length), 1, 'later click still works after cancelling');
    await session.close();

    // Session expiry during detail GET: api()'s 401 path logs out, no stale mount, message shown.
    session = await openRig(backend, staticBase, baseFixture);
    await installMock(session);
    await session.eval(() => {
      const base = api;
      api = async (route, body) => {
        if (route === 'labs/1') {
          logout();
          const error = new Error('Session expired. Please sign in again.');
          error.status = 401;
          throw error;
        }
        return base(route, body);
      };
    });
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.waitFor('#signin');
    await session.wait(250);
    const expired = await session.eval(() => ({
      signin: Boolean(document.querySelector('#signin')),
      headerEmpty: document.querySelector('#header').innerHTML.trim() === '',
      bodyClass: document.body.className,
      mainClass: document.getElementById('main').className,
      home: Boolean(document.querySelector('[data-s1="home"]')),
      mock: Boolean(document.querySelector('[data-mock="workspace"]')),
      mounts: window.__s1.mounts.length,
      toast: document.querySelector('#toast').textContent
    }));
    assert.equal(expired.signin, true);
    assert.equal(expired.headerEmpty, true);
    assert.doesNotMatch(expired.bodyClass, /s1-student-body/);
    assert.doesNotMatch(expired.mainClass, /s1-main/);
    assert.equal(expired.home, false);
    assert.equal(expired.mock, false);
    assert.equal(expired.mounts, 0);
    assert.match(expired.toast, /Session expired/);
    await session.close();

    // Stale reply across an account change cannot mount for the old session.
    session = await openRig(backend, staticBase, baseFixture);
    await installMock(session);
    await session.eval(() => {
      const base = api;
      window.__resolveOldDetail = null;
      api = (route, body) => {
        if (route === 'labs/1') {
          return new Promise((resolve) => {
            window.__resolveOldDetail = () => resolve(base(route, body));
          });
        }
        return base(route, body);
      };
    });
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.wait(60);
    assert.equal(await session.eval(() => typeof window.__resolveOldDetail), 'function');
    await session.eval(async () => {
      S1Home.reset();
      user = { name: 'Second account', staff: false, token: 'second-token' };
      await start();
    });
    await session.waitFor('[data-s1="home"]');
    await session.eval(() => { window.__resolveOldDetail(); });
    await session.wait(220);
    const switched = await session.eval(() => ({
      mounts: window.__s1.mounts.length,
      headerUser: document.querySelector('.s1-user')?.textContent,
      h1: document.querySelector('#s1-home-title')?.textContent,
      home: Boolean(document.querySelector('[data-s1="home"]'))
    }));
    assert.equal(switched.mounts, 0);
    assert.equal(switched.headerUser, 'Second account');
    assert.equal(switched.h1, 'My labs');
    assert.equal(switched.home, true);
    assertNoUnexpectedErrors(session, 'stale + expiry');
    await session.close();
  });

  test('rig: mobile scroll/focus preservation, keyboard activation and touch', async () => {
    // Keyboard + scroll restore on 390x844.
    let session = await openRig(backend, staticBase, baseFixture, { viewport: { width: 390, height: 844 } });
    await installMock(session);
    const startFocus = await session.eval(() => document.activeElement?.id);
    assert.equal(startFocus, 's1-home-title');
    await session.press('Tab');
    const tabbed = await session.eval(() => {
      const el = document.activeElement;
      const style = getComputedStyle(el);
      return {
        key: el?.dataset?.openLab || null,
        focusVisible: el?.matches(':focus-visible') || false,
        outlineStyle: style.outlineStyle,
        outlineWidth: style.outlineWidth,
        rect: el ? { h: el.getBoundingClientRect().height, w: el.getBoundingClientRect().width } : null
      };
    });
    assert.equal(tabbed.key, 'rc-lowpass', 'first Tab from the title reaches the RC invitation');
    assert.equal(tabbed.focusVisible, true);
    assert.notEqual(tabbed.outlineStyle, 'none');
    assert.ok(parseFloat(tabbed.outlineWidth) >= 2, `focus ring width ${tabbed.outlineWidth}`);
    const scrolled = await session.eval(() => {
      window.scrollTo(0, 120);
      return window.scrollY;
    });
    assert.ok(scrolled > 0, 'mobile page is scrollable');
    await session.press('Enter');
    await session.waitFor('[data-mock="workspace"]');
    const opened = await session.eval(() => ({ active: document.activeElement?.id, mounts: window.__s1.mounts.length }));
    assert.equal(opened.mounts, 1);
    assert.equal(opened.active, 'main');
    await session.press('Tab');
    const mockFocus = await session.eval(() => document.activeElement?.id);
    assert.equal(mockFocus, 'mockHome');
    await session.press('Enter');
    await session.waitFor('[data-s1="home"]');
    await session.wait(350);
    const returned = await session.eval(() => ({
      focusKey: document.activeElement?.dataset?.openLab || document.activeElement?.id || null,
      scrollY: window.scrollY,
      releases: window.__s1.releaseCalls,
      reveal: Boolean(document.querySelector('.s1-preview-trace--reveal')),
      overflowX: document.documentElement.scrollWidth > innerWidth
    }));
    assert.equal(returned.focusKey, 'rc-lowpass');
    assert.equal(returned.releases, 1);
    assert.ok(Math.abs(returned.scrollY - scrolled) <= 1, `scroll restored ${returned.scrollY} vs ${scrolled}`);
    assert.equal(returned.reveal, false);
    assert.equal(returned.overflowX, false);
    // Keyboard activates the second school row with Space.
    await installRigCompanionDetails(session);
    await session.eval(() => {
      const row = document.querySelector('[data-open-lab="diode-halfwave"]');
      row.focus({ preventScroll: true });
    });
    await session.press(' ');
    await session.waitFor('.tabs');
    const spaceOpened = await session.eval(() => document.querySelector('#main h1').textContent);
    assert.equal(spaceOpened, 'Diode transfer curve');
    await session.close();

    // Touch targets and tap navigation on a touch context.
    session = await openRig(backend, staticBase, baseFixture, { viewport: { width: 390, height: 844 }, hasTouch: true });
    await installMock(session);
    const targets = await session.eval(() => {
      const selectors = ['#header .s1-brand', '#header .s1-signout', '[data-open-lab="rc-lowpass"]', '[data-open-lab="diode-halfwave"]', '[data-open-lab="bjt-bias"]', '[data-s1="other-labs"]'];
      return selectors.map((sel) => {
        const el = document.querySelector(sel);
        const r = el.getBoundingClientRect();
        return { sel, w: r.width, h: r.height, inViewport: r.right <= innerWidth + 0.5 && r.left >= -0.5 };
      });
    });
    for (const target of targets) {
      assert.ok(target.h >= 44, `${target.sel} touch height ${target.h} < 44`);
      assert.ok(target.w >= 44, `${target.sel} touch width ${target.w} < 44`);
      assert.equal(target.inViewport, true, `${target.sel} stays inside 390px viewport`);
    }
    await session.tap('[data-open-lab="rc-lowpass"]');
    await session.waitFor('[data-mock="workspace"]');
    assert.equal(await session.eval(() => window.__s1.mounts.length), 1);
    await session.wait(320);
    await session.tap('#mockHome');
    await session.waitFor('[data-s1="home"]');
    await session.wait(350);
    await session.tap('[data-s1="other-labs"]');
    await session.waitFor('[data-s1="other-labs-view"]');
    await session.wait(350);
    const otherTargets = await session.eval(() => {
      const view = document.querySelector('[data-s1="other-labs-view"]');
      const rects = [...view.querySelectorAll('.s1-other-back, #findLab, #labGroup, .s1-lib-ghost, .experiment button')].slice(0, 10).map((el) => {
        const r = el.getBoundingClientRect();
        return { cls: el.id || el.className || el.tagName, h: r.height };
      });
      return { rects, overflowX: document.documentElement.scrollWidth > innerWidth, title: view.querySelector('#s1-other-title').textContent };
    });
    assert.equal(otherTargets.overflowX, false);
    assert.equal(otherTargets.title, 'Other labs');
    for (const r of otherTargets.rects) assert.ok(r.h >= 43.5, `${r.cls} touch target ${r.h}`);
    await session.tap('.s1-other-back');
    await session.waitFor('[data-s1="home"]');
    await session.wait(350);
    assert.equal(await session.eval(() => document.querySelector('[data-s1="home"]').hidden), false);
    assertNoUnexpectedErrors(session, 'mobile keyboard/touch');
    await session.close();
  });

  test('rig: motion (View Transitions + fallback), reduced motion, hidden document and once-only trace', async () => {
    // View Transitions path with frame evidence.
    let session = await openRig(backend, staticBase, baseFixture);
    await installMock(session);
    await session.eval(() => {
      window.__vt = [];
      const orig = document.startViewTransition ? document.startViewTransition.bind(document) : null;
      if (orig) document.startViewTransition = (cb) => { window.__vt.push(1); return orig(cb); };
    });
    await session.eval(() => { window.scrollTo(0, 0); });
    await session.screenshot(path.join(SHOTS, 'motion-trace-reveal-start.png'));
    await session.wait(650);
    await session.screenshot(path.join(SHOTS, 'after-home-rig-1366.png'));
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.waitFor('[data-mock="workspace"]');
    const duringIn = await session.eval(() => ({
      vt: window.__vt.length,
      anims: document.getAnimations().map((a) => ({
        name: (a.effect && a.effect.pseudoElement) || '',
        anim: a.animationName || '',
        duration: a.effect && a.effect.getTiming ? a.effect.getTiming().duration : null,
        play: a.playState
      }))
    }));
    await session.screenshot(path.join(SHOTS, 'motion-vt-home-to-workspace-frame.png'));
    assert.equal(duringIn.vt, 1);
    assert.ok(duringIn.anims.some((a) => /s1-vt-in|s1-vt-out/.test(a.anim) && a.duration === 280), JSON.stringify(duringIn.anims));
    await session.wait(360);
    const settledIn = await session.eval(() => document.getAnimations().length);
    assert.equal(settledIn, 0);
    await session.click('#mockHome');
    await session.waitFor('[data-s1="home"]');
    const duringOut = await session.eval(() => ({
      vt: window.__vt.length,
      anims: document.getAnimations().map((a) => ({
        anim: a.animationName || '',
        duration: a.effect && a.effect.getTiming ? a.effect.getTiming().duration : null
      })),
      reveal: Boolean(document.querySelector('.s1-preview-trace--reveal'))
    }));
    await session.screenshot(path.join(SHOTS, 'motion-vt-workspace-to-home-frame.png'));
    assert.equal(duringOut.vt, 2);
    assert.ok(duringOut.anims.some((a) => /s1-vt-in|s1-vt-out/.test(a.anim) && a.duration === 280), JSON.stringify(duringOut.anims));
    assert.equal(duringOut.reveal, false, 'return does not replay the trace reveal');
    await session.wait(360);
    assert.equal(await session.eval(() => document.getAnimations().length), 0);
    await session.screenshot(path.join(SHOTS, 'after-home-rig-return-1366.png'));
    await session.close();

    // Fallback path when View Transitions is missing: opacity/translate out (110ms) then in (180ms).
    const fallbackScript = `
      try { delete Document.prototype.startViewTransition; } catch (e) {}
      window.__animLog = [];
      (function () {
        const orig = Element.prototype.animate;
        Element.prototype.animate = function (frames, options) {
          try { window.__animLog.push({ duration: options && options.duration, frames: (frames || []).length, fill: options && options.fill }); } catch (e) {}
          return orig.call(this, frames, options);
        };
      })();
    `;
    session = await openRig(backend, staticBase, baseFixture, { initScript: fallbackScript });
    await installMock(session);
    const noVt = await session.eval(() => typeof document.startViewTransition);
    assert.equal(noVt, 'undefined');
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.waitFor('[data-mock="workspace"]');
    await session.screenshot(path.join(SHOTS, 'motion-fallback-home-to-workspace-frame.png'));
    await session.wait(420);
    let log = await session.eval(() => window.__animLog.slice());
    assert.deepEqual(log.map((x) => x.duration), [110, 180], 'exit then enter durations');
    assert.equal(log[0].fill, 'forwards');
    assert.equal(await session.eval(() => document.getAnimations().length), 0);
    await session.click('#mockHome');
    await session.waitFor('[data-s1="home"]');
    await session.screenshot(path.join(SHOTS, 'motion-fallback-workspace-to-home-frame.png'));
    await session.wait(420);
    log = await session.eval(() => window.__animLog.slice());
    assert.deepEqual(log.map((x) => x.duration), [110, 180, 110, 180]);
    assert.equal(await session.eval(() => document.getAnimations().length), 0);
    await session.close();

    // Interruption: clicking Other labs while the fallback exit animation is pending cancels the mount.
    session = await openRig(backend, staticBase, baseFixture, { initScript: fallbackScript });
    await installMock(session);
    await session.eval(() => {
      const base = api;
      api = async (route, body) => {
        const result = await base(route, body);
        return result;
      };
    });
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.waitFor('.s1-home-busy');
    await session.eval(() => { document.querySelector('[data-s1="other-labs"]').click(); });
    await session.waitFor('[data-s1="other-labs-view"]');
    await session.wait(450);
    const interrupted = await session.eval(() => ({
      mounts: window.__s1.mounts.length,
      otherVisible: !document.querySelector('[data-s1="other-labs-view"]').hidden,
      homeHidden: document.querySelector('[data-s1="home"]').hidden,
      anims: document.getAnimations().length,
      view: S1Home._state.view
    }));
    assert.equal(interrupted.mounts, 0, 'pending mount cancelled by interruption');
    assert.equal(interrupted.otherVisible, true);
    assert.equal(interrupted.homeHidden, true);
    assert.equal(interrupted.anims, 0);
    await session.close();

    // Reduced motion: no View Transition, no WAAPI, no trace animation, instant swap.
    const reducedSpy = `
      window.__vtCalls = 0;
      window.__animCalls = 0;
      (function () {
        const origVt = document.startViewTransition ? document.startViewTransition.bind(document) : null;
        if (origVt) {
          document.startViewTransition = function (cb) { window.__vtCalls++; return origVt(cb); };
        }
        const origAnim = Element.prototype.animate;
        if (origAnim) {
          Element.prototype.animate = function () { window.__animCalls++; return origAnim.apply(this, arguments); };
        }
      })();
    `;
    session = await openRig(backend, staticBase, baseFixture, { reducedMotion: 'reduce', initScript: reducedSpy });
    await installMock(session);
    const reducedStart = await session.eval(() => ({
      matches: matchMedia('(prefers-reduced-motion: reduce)').matches,
      reveal: Boolean(document.querySelector('.s1-preview-trace--reveal')),
      tracePath: Boolean(document.querySelector('.s1-preview-svg .s1-preview-trace path')),
      anims: document.getAnimations().length,
      traceAnimation: document.querySelector('.s1-preview-svg .s1-preview-trace') ? getComputedStyle(document.querySelector('.s1-preview-svg .s1-preview-trace')).animationName : null
    }));
    assert.equal(reducedStart.matches, true);
    assert.equal(reducedStart.reveal, false);
    assert.equal(reducedStart.tracePath, true);
    assert.equal(reducedStart.anims, 0);
    assert.equal(reducedStart.traceAnimation, 'none');
    await session.screenshot(path.join(SHOTS, 'reduced-motion-home-rig-1366.png'));
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.waitFor('[data-mock="workspace"]');
    const reducedIn = await session.eval(() => ({
      vt: window.__vtCalls, anim: window.__animCalls, anims: document.getAnimations().length, mounts: window.__s1.mounts.length
    }));
    assert.deepEqual(reducedIn, { vt: 0, anim: 0, anims: 0, mounts: 1 });
    await session.click('#mockHome');
    await session.waitFor('[data-s1="home"]');
    await session.wait(80);
    const reducedOut = await session.eval(() => ({
      vt: window.__vtCalls, anim: window.__animCalls, anims: document.getAnimations().length, home: Boolean(document.querySelector('[data-s1="home"]')), reveal: Boolean(document.querySelector('.s1-preview-trace--reveal'))
    }));
    assert.deepEqual(reducedOut, { vt: 0, anim: 0, anims: 0, home: true, reveal: false });
    await session.screenshot(path.join(SHOTS, 'reduced-motion-returned-home-rig-1366.png'));
    await session.close();

    // Hidden document skips transitions even when View Transitions exists.
    session = await openRig(backend, staticBase, baseFixture);
    await installMock(session);
    await session.eval(() => {
      window.__vt = 0;
      const orig = document.startViewTransition ? document.startViewTransition.bind(document) : null;
      if (orig) document.startViewTransition = (cb) => { window.__vt++; return orig(cb); };
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
    });
    await session.click('[data-open-lab="rc-lowpass"]');
    await session.waitFor('[data-mock="workspace"]');
    const hiddenDoc = await session.eval(() => ({ vt: window.__vt, anims: document.getAnimations().length, mounts: window.__s1.mounts.length }));
    assert.deepEqual(hiddenDoc, { vt: 0, anims: 0, mounts: 1 });
    await session.close();
  });

  test('rig: staff account keeps the legacy instructor workspace and switching back restores the student shell', async () => {
    const session = await openRig(backend, staticBase, baseFixture);
    await session.eval(async () => {
      S1Home.reset();
      user = { name: 'Instructor', staff: true, token: 'staff-token' };
      await start();
    });
    await session.waitFor('.experiment');
    await session.wait(100);
    const staff = await session.eval(() => ({
      headerClass: document.querySelector('#header').className,
      bodyClass: document.body.className,
      mainClass: document.getElementById('main').className,
      h1: document.querySelector('#main h1').textContent,
      headerText: document.querySelector('#header').innerText.replace(/\s+/g, ' '),
      cards: [...document.querySelectorAll('.experiment')].filter((c) => c.getClientRects().length).length,
      hasHome: Boolean(document.querySelector('[data-s1="home"]')),
      newExperiment: [...document.querySelectorAll('button')].some((b) => b.textContent.includes('New experiment')),
      s1Hero: Boolean(document.querySelector('.s1-hero'))
    }));
    assert.equal(staff.headerClass, '');
    assert.doesNotMatch(staff.bodyClass, /s1-student-body/);
    assert.equal(staff.mainClass, '');
    assert.equal(staff.h1, 'Teaching workspace');
    assert.match(staff.headerText, /Instructor/);
    assert.equal(staff.cards, 16);
    assert.equal(staff.hasHome, false);
    assert.equal(staff.newExperiment, true);
    assert.equal(staff.s1Hero, false);
    await session.eval(async () => {
      S1Home.reset();
      user = { name: 'Demo', staff: false, token: 'student-token' };
      await start();
    });
    await session.waitFor('[data-s1="home"]');
    const back = await session.eval(() => ({
      headerClass: document.querySelector('#header').className,
      bodyClass: document.body.className,
      h1: document.querySelector('#main h1').textContent,
      hero: Boolean(document.querySelector('.s1-hero')),
      cardsVisible: [...document.querySelectorAll('.experiment')].filter((c) => c.getClientRects().length).length
    }));
    assert.equal(back.headerClass, 's1-header');
    assert.match(back.bodyClass, /s1-student-body/);
    assert.equal(back.h1, 'My labs');
    assert.equal(back.hero, true);
    assert.equal(back.cardsVisible, 0);
    assertNoUnexpectedErrors(session, 'staff branch');
  });

  /* ================= live Django server tests ================= */

  if (!RIG_ONLY) {
    test('live: isolated backend without showcase keys shows an honest home and a working secondary library', async () => {
      const session = await backend.newSession({ viewport: { width: 1366, height: 768 } });
      await loginLive(session, 'student', 'Scope471!');
      const home = await session.eval(() => {
        const q = (s) => document.querySelector(s);
        const visible = (el) => Boolean(el && el.getClientRects().length && !el.closest('[hidden]'));
        const cards = [...document.querySelectorAll('.experiment')];
        const hero = q('.s1-hero').getBoundingClientRect();
        return {
          headerClass: q('#header').className,
          headerText: q('#header').innerText.replace(/\s+/g, ' ').trim(),
          bodyClass: document.body.className,
          h1: q('#s1-home-title').textContent,
          reason: q('[data-s1="hero-empty"]')?.dataset.emptyReason,
          heroTitle: q('#s1-hero-title').textContent,
          openKeys: [...document.querySelectorAll('[data-open-lab]')].map((x) => x.dataset.openLab),
          trace: Boolean(q('.s1-preview-svg .s1-preview-trace path')),
          cards: cards.length,
          cardsVisible: cards.filter(visible).length,
          otherHidden: q('[data-s1="other-labs-view"]').hidden,
          otherText: q('[data-s1="other-labs"]').innerText.replace(/\s+/g, ' ').trim(),
          scrollHeight: document.documentElement.scrollHeight,
          innerHeight,
          overflowX: document.documentElement.scrollWidth > innerWidth,
          heroLeft: hero.left,
          heroRight: innerWidth - hero.right,
          brandCount: document.querySelectorAll('#header .s1-brand').length
        };
      });
      assert.equal(home.headerClass, 's1-header');
      assert.match(home.headerText, /student/);
      assert.match(home.bodyClass, /s1-student-body/);
      assert.equal(home.h1, 'My labs');
      assert.equal(home.reason, 'no-featured');
      assert.match(home.heroTitle, /No featured labs right now/);
      assert.deepEqual(home.openKeys, []);
      assert.equal(home.trace, false, 'no invented trace without keys');
      assert.equal(home.cards, 16, 'real seeded baseline labs stay reachable');
      assert.equal(home.cardsVisible, 0);
      assert.equal(home.otherHidden, true);
      assert.match(home.otherText, /16 labs/);
      assert.equal(home.overflowX, false);
      assert.equal(home.scrollHeight, 768);
      assert.ok(Math.abs(home.heroLeft - home.heroRight) <= 1, 'centered max-width shell');
      assert.equal(home.brandCount, 1);
      await session.screenshot(path.join(SHOTS, 'after-no-keys-home-1366.png'));
      // Secondary library: search, open RC through classic openLab, refresh on return.
      await session.click('[data-s1="other-labs"]');
      await session.waitFor('[data-s1="other-labs-view"]');
      await session.wait(350);
      const other = await session.eval(() => ({
        groups: [...document.querySelectorAll('[data-s1-group]')].map((g) => [g.dataset.s1Group, g.hidden, g.querySelectorAll('.experiment').length]),
        showing: document.querySelector('#showing').textContent,
        overflowX: document.documentElement.scrollWidth > innerWidth
      }));
      assert.deepEqual(other.groups, [['labs', false, 16]]);
      assert.equal(other.showing, '16 of 16 experiments');
      assert.equal(other.overflowX, false);
      await session.fill('#findLab', 'rectifier');
      await session.wait(80);
      const search = await session.eval(() => ({
        showing: document.querySelector('#showing').textContent,
        visible: [...document.querySelectorAll('.experiment')].filter((c) => c.style.display !== 'none').map((c) => c.querySelector('h2').textContent)
      }));
      assert.equal(search.showing, '1 of 16 experiments');
      assert.deepEqual(search.visible, ['Bridge rectifier with reservoir']);
      await session.fill('#findLab', '');
      await session.wait(80);
      await session.screenshot(path.join(SHOTS, 'after-no-keys-other-labs-1366.png'));
      await session.eval(() => {
        const card = [...document.querySelectorAll('.experiment')].find((c) => c.querySelector('h2')?.textContent === 'RC low-pass filter');
        if (!card) throw new Error('RC card missing from library');
        const button = card.querySelector('button');
        if (!/openLab\(1\)/.test(button.getAttribute('onclick') || '')) throw new Error('legacy openLab selector changed');
        window.__labsCalls = 0;
        const origFetch = window.fetch;
        window.fetch = function (input, init) {
          if (String(input).endsWith('/api/labs/')) window.__labsCalls++;
          return origFetch.call(this, input, init);
        };
        button.click();
      });
      await session.waitFor('.tabs');
      const bench = await session.eval(() => ({
        h1: document.querySelector('#main h1').textContent,
        tabs: [...document.querySelectorAll('.tabs button')].map((b) => b.textContent),
        active: document.querySelector('.tabs button.active').textContent,
        mainClass: document.getElementById('main').className,
        padding: getComputedStyle(document.getElementById('main')).paddingLeft,
        home: Boolean(document.querySelector('[data-s1="home"]')),
        overflowX: document.documentElement.scrollWidth > innerWidth
      }));
      assert.equal(bench.h1, 'RC low-pass filter');
      assert.deepEqual(bench.tabs, ['Measurements', 'Pre-lab', 'Oscilloscope', 'Circuit & Bode', 'Lab assistant', 'Report']);
      assert.equal(bench.active, 'Measurements');
      assert.equal(bench.mainClass, '');
      assert.notEqual(bench.padding, '0px');
      assert.equal(bench.home, false);
      assert.equal(bench.overflowX, false);
      await session.eval(() => { document.querySelector('#main .text').click(); });
      await session.waitFor('[data-s1="home"]');
      await session.wait(200);
      const returned = await session.eval(() => ({
        labsCalls: window.__labsCalls,
        focus: document.activeElement?.id,
        mainClass: document.getElementById('main').className,
        reason: document.querySelector('[data-s1="hero-empty"]')?.dataset.emptyReason,
        cardsVisible: [...document.querySelectorAll('.experiment')].filter((c) => c.getClientRects().length).length
      }));
      assert.ok(returned.labsCalls >= 1, 'returning to home refreshes GET /api/labs/');
      assert.equal(returned.focus, 's1-home-title');
      assert.equal(returned.mainClass, 's1-main');
      assert.equal(returned.reason, 'no-featured');
      assert.equal(returned.cardsVisible, 0);
      assertNoUnexpectedErrors(session, 'live no keys');
      await session.close();
    });

    test('live: injected three-key metadata renders the RC invitation from real backend data and falls back to classic without 02', async () => {
      const session = await backend.newSession({ viewport: { width: 1366, height: 768 } });
      const injected = [];
      await session.setRoutes([{
        test: (url, method) => method === 'GET' && /\/api\/labs\/$/.test(url),
        handler: async (req) => {
          const response = await req.fetch();
          const json = await response.json();
          const keys = { 1: 'rc-lowpass', 4: 'diode-halfwave', 6: 'bjt-bias' };
          for (const item of json.items) {
            if (item.kind === 'experiment' && keys[item.id]) {
              item.showcase_key = keys[item.id];
              injected.push(item.id);
            }
          }
          await req.fulfill({ status: response.status, json });
        }
      }]);
      await loginLive(session, 'student', 'Scope471!');
      await session.wait(700);
      await session.eval(() => { if (document.activeElement && document.activeElement.blur) document.activeElement.blur(); });
      const home = await session.eval(() => {
        const q = (s) => document.querySelector(s);
        const rect = (el) => el.getBoundingClientRect();
        const opens = [...document.querySelectorAll('[data-open-lab]')];
        const visible = (el) => Boolean(el && el.getClientRects().length && !el.closest('[hidden]'));
        const cards = [...document.querySelectorAll('.experiment')];
        return {
          injected: null,
          openKeys: opens.map((el) => el.dataset.openLab),
          openBottoms: opens.map((el) => rect(el).bottom),
          titles: [...document.querySelectorAll('.s1-row-title')].map((el) => el.textContent),
          heroTitle: q('#s1-hero-title').textContent,
          heroSummary: q('.s1-hero-summary').textContent,
          heroMeta: q('.s1-hero-meta').textContent,
          tracePoints: (q('.s1-preview-svg .s1-preview-trace path')?.getAttribute('d').match(/[ML]/g) || []).length,
          scopeText: q('.s1-hero-scope').innerText.replace(/\s+/g, ' ').trim(),
          cta: q('[data-open-lab="rc-lowpass"]').innerText.replace(/\s+/g, ' ').trim(),
          scrollHeight: document.documentElement.scrollHeight,
          innerHeight,
          footBottom: rect(q('.s1-home-foot')).bottom,
          overflowX: document.documentElement.scrollWidth > innerWidth,
          cards: cards.length,
          cardsVisible: cards.filter(visible).length,
          revealClass: Boolean(q('.s1-preview-trace--reveal')),
          scopeModule: typeof window.ScopeRC
        };
      });
      assert.deepEqual(home.openKeys, ['rc-lowpass', 'diode-halfwave', 'bjt-bias']);
      for (const bottom of home.openBottoms) assert.ok(bottom <= 768, `primary choice below 768px: ${bottom}`);
      assert.deepEqual(home.titles, ['Diode transfer curve', 'BJT bias under supply ripple']);
      assert.equal(home.heroTitle, 'RC low-pass filter');
      assert.match(home.heroSummary, /Compare gain and phase at 1 kHz/);
      assert.equal(home.heroMeta, '5 measurements');
      assert.equal(home.tracePoints, 171, 'real backend mini trace rendered');
      assert.match(home.scopeText, /1 kHz/);
      assert.match(home.scopeText, /OUT/);
      assert.match(home.cta, /Open experiment/);
      assert.ok(home.scrollHeight <= 769, `full home should fit 768px: ${home.scrollHeight}`);
      assert.ok(home.footBottom <= 768, `footer visible at 768px: ${home.footBottom}`);
      assert.equal(home.overflowX, false);
      assert.equal(home.cards, 16);
      assert.equal(home.cardsVisible, 0);
      assert.equal(home.revealClass, true);
      assert.equal(home.scopeModule, 'undefined', '02 module is intentionally absent in this isolated worktree');
      assert.deepEqual(injected.sort((a, b) => a - b), [1, 4, 6]);
      await session.wait(650);
      await session.mouseMove(1, 1);
      await session.screenshot(path.join(SHOTS, 'after-home-1366.png'));
      // No ScopeRC module: the RC invitation uses the original openLab route.
      await session.click('[data-open-lab="rc-lowpass"]');
      await session.waitFor('.tabs');
      const classic = await session.eval(() => ({
        h1: document.querySelector('#main h1').textContent,
        tabs: [...document.querySelectorAll('.tabs button')].map((b) => b.textContent),
        active: document.querySelector('.tabs button.active').textContent,
        mainClass: document.getElementById('main').className,
        home: Boolean(document.querySelector('[data-s1="home"]'))
      }));
      assert.equal(classic.h1, 'RC low-pass filter');
      assert.equal(classic.tabs.length, 6);
      assert.equal(classic.active, 'Measurements');
      assert.equal(classic.mainClass, '');
      assert.equal(classic.home, false);
      await session.eval(() => { document.querySelector('#main .text').click(); });
      await session.waitFor('[data-s1="home"]');
      await session.wait(350);
      const refreshed = await session.eval(() => ({
        revealClass: Boolean(document.querySelector('.s1-preview-trace--reveal')),
        focus: document.activeElement?.id,
        hero: Boolean(document.querySelector('.s1-hero'))
      }));
      assert.equal(refreshed.revealClass, false, 'trace reveal is once-only across classic return');
      assert.equal(refreshed.focus, 's1-home-title');
      assert.equal(refreshed.hero, true);
      // Direct classic openLab() never bounces to the featured handler.
      await session.eval(() => { window.openLab(1, 0); });
      await session.waitFor('.tabs');
      assert.equal(await session.eval(() => document.querySelector('.tabs button.active').textContent), 'Measurements');
      assert.equal(await session.eval(() => document.getElementById('main').className), '');
      await session.eval(() => { document.querySelector('#main .text').click(); });
      await session.waitFor('[data-s1="home"]');
      await session.wait(350);
      // Companion row opens the existing bench and its course title.
      await session.click('[data-open-lab="diode-halfwave"]');
      await session.waitFor('.tabs');
      assert.equal(await session.eval(() => document.querySelector('#main h1').textContent), 'Diode transfer curve');
      await session.eval(() => { document.querySelector('#main .text').click(); });
      await session.waitFor('[data-s1="home"]');
      await session.wait(200);
      await session.click('[data-s1="other-labs"]');
      await session.waitFor('[data-s1="other-labs-view"]');
      await session.wait(350);
      await session.screenshot(path.join(SHOTS, 'after-other-labs-1366.png'));
      const other = await session.eval(() => ({
        showing: document.querySelector('#showing').textContent,
        groups: [...document.querySelectorAll('[data-s1-group]')].map((g) => [g.dataset.s1Group, g.querySelectorAll('.experiment').length]),
        overflowX: document.documentElement.scrollWidth > innerWidth,
        firstCardButton: document.querySelector('.experiment button')?.getAttribute('onclick')
      }));
      assert.equal(other.showing, '16 of 16 experiments');
      assert.deepEqual(other.groups, [['labs', 16]]);
      assert.equal(other.overflowX, false);
      assert.match(other.firstCardButton, /openLab\(\d+\)/);
      assertNoUnexpectedErrors(session, 'live full');
      await session.close();
    });

    test('live: partial catalog, exam assignment shortcut, real assignment route and network failure/retry on the server', async () => {
      // Network failure + retry for the library fetch.
      let session = await backend.newSession({ viewport: { width: 1366, height: 768 } });
      let failLabs = 1;
      await session.setRoutes([{
        test: (url, method) => method === 'GET' && /\/api\/labs\/$/.test(url),
        handler: async (req) => {
          const response = await req.fetch();
          if (failLabs > 0) {
            failLabs--;
            await req.fulfill({ status: 503, json: { detail: 'Library temporarily unavailable.' } });
            return;
          }
          const json = await response.json();
          const keys = { 1: 'rc-lowpass', 4: 'diode-halfwave', 6: 'bjt-bias' };
          for (const item of json.items) {
            if (item.kind === 'experiment' && keys[item.id]) item.showcase_key = keys[item.id];
          }
          // Remove one key to exercise the partial catalog on this same response.
          for (const item of json.items) if (item.id === 4) delete item.showcase_key;
          await req.fulfill({ status: response.status, json });
        }
      }]);
      await session.goto(LIVE_BASE + '/');
      await session.fill('#username', 'student');
      await session.fill('#password', 'Scope471!');
      await session.click('#signin button:not([type=button])');
      await session.waitFor('[role="alert"]');
      const failure = await session.eval(() => ({
        alert: document.querySelector('[role="alert"]').innerText.replace(/\s+/g, ' ').trim(),
        retry: Boolean(document.querySelector('[data-s1="retry"]')),
        header: document.querySelector('#header').className,
        home: Boolean(document.querySelector('[data-s1="home"]'))
      }));
      assert.match(failure.alert, /Library temporarily unavailable/);
      assert.equal(failure.retry, true);
      assert.equal(failure.header, 's1-header');
      assert.equal(failure.home, false);
      await session.click('[data-s1="retry"]');
      await session.waitFor('[data-s1="home"]');
      await session.wait(600);
      const partial = await session.eval(() => ({
        openKeys: [...document.querySelectorAll('[data-open-lab]')].map((x) => x.dataset.openLab),
        rows: [...document.querySelectorAll('.s1-row-title')].map((x) => x.textContent),
        heroTitle: document.querySelector('#s1-hero-title').textContent,
        trace: Boolean(document.querySelector('.s1-preview-svg .s1-preview-trace path'))
      }));
      assert.deepEqual(partial.openKeys, ['rc-lowpass', 'bjt-bias']);
      assert.deepEqual(partial.rows, ['BJT bias under supply ripple']);
      assert.equal(partial.heroTitle, 'RC low-pass filter');
      assert.equal(partial.trace, true);
      await session.screenshot(path.join(SHOTS, 'after-partial-home-1366.png'));
      // The injected 503 was intentional; keep only genuine script/other network failures.
      session.errors = session.errors.filter((entry) => entry.type === 'pageerror');
      assertNoUnexpectedErrors(session, 'live partial retry');
      await session.close();

      // Assignment shortcut + exam assignment on the live client stack with authoritative response redaction.
      session = await backend.newSession({ viewport: { width: 1366, height: 768 } });
      await session.setRoutes([
        {
          test: (url, method) => method === 'GET' && /\/api\/labs\/$/.test(url),
          handler: async (req) => {
            const response = await req.fetch();
            const json = await response.json();
            const keys = { 1: 'rc-lowpass', 4: 'diode-halfwave', 6: 'bjt-bias' };
            for (const item of json.items) {
              if (item.kind === 'experiment' && keys[item.id]) item.showcase_key = keys[item.id];
            }
            const assignment = {
              id: 901, assignment_id: 901, kind: 'assignment', mode: 'exam',
              policy: { mode: 'exam', hide_expected: true, results_released: false, ai_mode: 'disabled', max_hints: 1 },
              course: 'İYTE EE315 · Exam', title: 'Midterm practical <img src=x onerror="window.__xss=1">',
              summary: 'Assigned exam.', mini: [], count: 3, section_count: 1, approved_count: 1,
              published: true, archived: false, frequency: 1000, updated: '2026-01-01',
              done: 0, done_sections: 0, active_section_id: 88, submitted_at: null, fault: null
            };
            json.items.unshift(assignment);
            json.assignments = [assignment];
            await req.fulfill({ status: response.status, json });
          }
        },
        {
          test: (url, method) => method === 'GET' && /\/api\/labs\/1\/$/.test(url),
          handler: async (req) => {
            const response = await req.fetch();
            const json = await response.json();
            json.showcase_key = 'rc-lowpass';
            await req.fulfill({ status: response.status, json });
          }
        },
        {
          test: (url, method) => method === 'GET' && /\/api\/assignments\/901\/$/.test(url),
          handler: async (req) => {
            // Build the minimal exam assignment payload from the fixture detail (metadata only, no expected values).
            const detail = clone(baseFixture.detail);
            detail.mode = 'exam';
            detail.policy = { mode: 'exam', hide_expected: true, results_released: false, ai_mode: 'disabled', max_hints: 1 };
            detail.simulation = { frequency: 1000, output: 'out', redacted: true };
            detail.readings = detail.readings.map((r) => ({ metric: r.metric, label: r.label, tolerance: r.tolerance, absolute: r.absolute }));
            detail.values = {};
            detail.analysis = { redacted: true };
            detail.progress = {};
            detail.questions = detail.questions.map((q) => ({ text: q.text, unit: q.unit }));
            await req.fulfill({
              status: 200,
              json: {
                id: 901, assignment_id: 901, kind: 'assignment', mode: 'exam',
                policy: detail.policy, course: 'İYTE EE315 · Exam', title: 'Midterm practical', summary: 'Assigned exam.',
                count: 3, section_count: 1, approved_count: 1, published: true, archived: false, frequency: 1000,
                updated: '2026-01-01', done: 0, done_sections: 0, active_section_id: 88, submitted_at: null, fault: null,
                source: 'Assigned exam', pages: [], config: {}, notes: '', has_sessions: false,
                sections: [{ id: 88, order: 0, title: 'Section A', figure: 'Fig. 1', source_page: 1, required: true, approved: true, incomplete_reason: '', ready: true, experiment_id: 1, count: 3, question_count: 0, done: 0, completed: false, fault: null, has_notes: false }],
                active_section: detail
              }
            });
          }
        }
      ]);
      await loginLive(session, 'student', 'Scope471!');
      await session.wait(250);
      const withAssignment = await session.eval(() => ({
        shortcut: document.querySelector('[data-s1="assignments-shortcut"]')?.innerText.replace(/\s+/g, ' ').trim(),
        openKeys: [...document.querySelectorAll('[data-open-lab]')].map((x) => x.dataset.openLab),
        xss: window.__xss,
        images: document.querySelectorAll('.s1-home img').length,
        otherMeta: document.querySelector('[data-s1="other-labs"]').innerText.replace(/\s+/g, ' ').trim()
      }));
      assert.match(withAssignment.shortcut, /Assigned exam/);
      assert.match(withAssignment.shortcut, /<img src=x onerror=/);
      assert.equal(withAssignment.xss, undefined);
      assert.equal(withAssignment.images, 0);
      assert.deepEqual(withAssignment.openKeys, ['rc-lowpass', 'diode-halfwave', 'bjt-bias']);
      assert.match(withAssignment.otherMeta, /17 labs/);
      await session.screenshot(path.join(SHOTS, 'after-assignment-home-1366.png'));
      await session.click('[data-s1="assignments-shortcut"]');
      await session.waitFor('[data-s1="other-labs-view"]');
      await session.wait(350);
      const other = await session.eval(() => ({
        groups: [...document.querySelectorAll('[data-s1-group]')].map((g) => [g.dataset.s1Group, g.querySelectorAll('.experiment').length]),
        activeGroup: document.activeElement?.dataset?.s1Group || null,
        examCard: document.querySelector('[data-s1-group="assignments"] .experiment')?.innerText.replace(/\s+/g, ' '),
        xss: window.__xss
      }));
      assert.deepEqual(other.groups, [['assignments', 1], ['labs', 16]]);
      assert.equal(other.activeGroup, 'assignments');
      assert.match(other.examCard, /Exam mode/);
      assert.match(other.examCard, /Reference hidden/);
      assert.doesNotMatch(other.examCard, /1\.69|0\.598|-32\.14/);
      assert.equal(other.xss, undefined);
      await session.screenshot(path.join(SHOTS, 'after-assignment-other-1366.png'));
      await session.eval(() => { document.querySelector('[data-s1-group="assignments"] .experiment button').click(); });
      await session.waitFor('.assignment-shell');
      const assignment = await session.eval(() => ({
        h1: document.querySelector('#main h1').textContent,
        note: document.querySelector('.note.warn')?.innerText || '',
        headers: [...document.querySelectorAll('#content .table th')].map((t) => t.textContent),
        text: document.querySelector('#main').innerText,
        mainClass: document.getElementById('main').className,
        overflowX: document.documentElement.scrollWidth > innerWidth
      }));
      assert.equal(assignment.h1, 'Midterm practical');
      assert.match(assignment.note, /Exam mode active/);
      assert.ok(!assignment.headers.includes('Expected'));
      assert.ok(!/1\.693|0\.5987|-32\.14/.test(assignment.text));
      assert.equal(assignment.mainClass, '');
      assert.equal(assignment.overflowX, false);
      await session.close();
    });

    test('live: disposal on sign out, two account changes, stale callback, detail failure and expired session', async () => {
      const session = await backend.newSession({ viewport: { width: 1366, height: 768 } });
      const mockScript = `
        window.__mock = { mounts: 0, releases: 0, opts: null };
        window.ScopeRC = {
          mount(root, opts) {
            window.__mock.mounts++;
            window.__mock.opts = opts;
            root.innerHTML = '<section data-live-mock="workspace"><h1>RC workspace (mock)</h1><button id="mockHome" type="button">Back</button></section>';
            document.getElementById('mockHome').addEventListener('click', () => opts.onHome());
            return function release() { window.__mock.releases++; };
          }
        };
      `;
      await session.addInitScript(mockScript);
      let detailMode = 'ok';
      let keyInjected = true;
      await session.setRoutes([
        {
          test: (url, method) => method === 'GET' && /\/api\/labs\/$/.test(url),
          handler: async (req) => {
            const response = await req.fetch();
            const json = await response.json();
            const keys = { 1: 'rc-lowpass', 4: 'diode-halfwave', 6: 'bjt-bias' };
            for (const item of json.items) {
              if (item.kind === 'experiment' && keys[item.id]) item.showcase_key = keys[item.id];
            }
            await req.fulfill({ status: response.status, json });
          }
        },
        {
          test: (url, method) => method === 'GET' && /\/api\/labs\/1\/$/.test(url),
          handler: async (req) => {
            if (detailMode === 'fail') {
              await req.abort();
              return;
            }
            if (detailMode === 'expired') {
              await req.fulfill({ status: 401, json: { detail: 'Session expired.' } });
              return;
            }
            const response = await req.fetch();
            const json = await response.json();
            if (keyInjected) json.showcase_key = 'rc-lowpass';
            await req.fulfill({ status: response.status, json });
          }
        }
      ]);
      await loginLive(session, 'student', 'Scope471!');
      await session.wait(650);
      await session.screenshot(path.join(SHOTS, 'after-home-1366-mock.png'));
      // Detail network error keeps the home and restores the CTA; retry mounts with real detail + injected key.
      detailMode = 'fail';
      await session.click('[data-open-lab="rc-lowpass"]');
      await session.waitForFunction(() => document.querySelector('#toast')?.textContent.includes('Cannot reach the local ScopeSense server'));
      const failed = await session.eval(() => ({
        mounts: window.__mock.mounts,
        home: Boolean(document.querySelector('[data-s1="home"]')),
        label: document.querySelector('[data-open-lab="rc-lowpass"]').innerText.replace(/\s+/g, ' ').trim(),
        busy: document.querySelector('[data-open-lab="rc-lowpass"]').classList.contains('s1-home-busy')
      }));
      assert.equal(failed.mounts, 0);
      assert.equal(failed.home, true);
      assert.match(failed.label, /Open experiment/);
      assert.equal(failed.busy, false);
      detailMode = 'ok';
      await session.click('[data-open-lab="rc-lowpass"]');
      await session.waitFor('[data-live-mock="workspace"]');
      const mounted = await session.eval(() => ({
        mounts: window.__mock.mounts,
        detailKey: window.__mock.opts?.detail?.showcase_key,
        detailId: window.__mock.opts?.detail?.id,
        detailTitle: window.__mock.opts?.detail?.title,
        mainClass: document.getElementById('main').className,
        active: document.activeElement?.id
      }));
      assert.equal(mounted.mounts, 1);
      assert.equal(mounted.detailKey, 'rc-lowpass');
      assert.equal(mounted.detailId, 1);
      assert.equal(mounted.detailTitle, 'RC low-pass filter');
      assert.equal(mounted.mainClass, 's1-main');
      assert.equal(mounted.active, 'main');
      // Sign out while the workspace is mounted releases once and clears every student trace.
      await session.eval(() => { document.querySelector('#header .s1-signout').click(); });
      await session.waitFor('#signin');
      const signedOut = await session.eval(() => ({
        releases: window.__mock.releases,
        headerHTML: document.querySelector('#header').innerHTML.trim(),
        bodyClass: document.body.className,
        mainClass: document.getElementById('main').className,
        home: Boolean(document.querySelector('[data-s1="home"]')),
        workspace: Boolean(document.querySelector('[data-live-mock="workspace"]')),
        signin: Boolean(document.querySelector('#signin'))
      }));
      assert.equal(signedOut.releases, 1);
      assert.equal(signedOut.headerHTML, '');
      assert.doesNotMatch(signedOut.bodyClass, /s1-student-body/);
      assert.doesNotMatch(signedOut.mainClass, /s1-main/);
      assert.equal(signedOut.home, false);
      assert.equal(signedOut.workspace, false);
      assert.equal(signedOut.signin, true);
      // Account change 1: instructor keeps the legacy workspace.
      await session.fill('#username', 'instructor');
      await session.fill('#password', 'Scope471!');
      await session.click('#signin button:not([type=button])');
      await session.waitFor('.experiment');
      await session.wait(120);
      const staff = await session.eval(() => ({
        headerClass: document.querySelector('#header').className,
        bodyClass: document.body.className,
        h1: document.querySelector('#main h1').textContent,
        headerText: document.querySelector('#header').innerText.replace(/\s+/g, ' '),
        cards: [...document.querySelectorAll('.experiment')].filter((c) => c.getClientRects().length).length,
        home: Boolean(document.querySelector('[data-s1="home"]')),
        newButton: [...document.querySelectorAll('button')].some((b) => b.textContent.includes('New experiment'))
      }));
      assert.equal(staff.headerClass, '');
      assert.doesNotMatch(staff.bodyClass, /s1-student-body/);
      assert.equal(staff.h1, 'Teaching workspace');
      assert.match(staff.headerText, /Instructor/);
      assert.equal(staff.cards, 16);
      assert.equal(staff.home, false);
      assert.equal(staff.newButton, true);
      await session.eval(() => { document.querySelector('#header button.alt').click(); });
      await session.waitFor('#signin');
      // Account change 2: student again; fresh home, fresh reveal and fresh session.
      await session.fill('#username', 'student');
      await session.fill('#password', 'Scope471!');
      await session.click('#signin button:not([type=button])');
      await session.waitFor('[data-s1="home"]');
      const relogged = await session.eval(() => ({
        headerClass: document.querySelector('#header').className,
        brandCount: document.querySelectorAll('#header .s1-brand').length,
        h1: document.querySelector('#main h1').textContent,
        hero: Boolean(document.querySelector('.s1-hero')),
        reveal: Boolean(document.querySelector('.s1-preview-trace--reveal')),
        mounts: window.__mock.mounts,
        releases: window.__mock.releases
      }));
      assert.equal(relogged.headerClass, 's1-header');
      assert.equal(relogged.brandCount, 1);
      assert.equal(relogged.h1, 'My labs');
      assert.equal(relogged.hero, true);
      assert.equal(relogged.reveal, true, 'a fresh login starts a fresh once-only reveal');
      assert.equal(relogged.mounts, 1);
      assert.equal(relogged.releases, 1);
      // Expired session on the detail GET logs out cleanly without mounting.
      await session.wait(400);
      detailMode = 'expired';
      await session.click('[data-open-lab="rc-lowpass"]');
      await session.waitFor('#signin');
      await session.wait(250);
      const expired = await session.eval(() => ({
        mounts: window.__mock.mounts,
        releases: window.__mock.releases,
        signin: Boolean(document.querySelector('#signin')),
        headerHTML: document.querySelector('#header').innerHTML.trim(),
        bodyClass: document.body.className,
        home: Boolean(document.querySelector('[data-s1="home"]')),
        toast: document.querySelector('#toast').textContent
      }));
      assert.equal(expired.mounts, 1, 'no stale mount after 401');
      assert.equal(expired.releases, 1);
      assert.equal(expired.signin, true);
      assert.equal(expired.headerHTML, '');
      assert.doesNotMatch(expired.bodyClass, /s1-student-body/);
      assert.equal(expired.home, false);
      assert.match(expired.toast, /Session expired/);
      // Network abort and 401 were intentional fault injection; only script errors are unexpected.
      session.errors = session.errors.filter((entry) => entry.type === 'pageerror');
      assertNoUnexpectedErrors(session, 'live accounts');
      await session.close();
    });

    test('live: all four widths stay free of overflow and fit 1366x768; touch targets and taps work', async () => {
      const sizes = [[390, 844], [768, 1024], [1366, 768], [1920, 1080]];
      for (const [width, height] of sizes) {
        const session = await backend.newSession({ viewport: { width, height }, hasTouch: width === 390 });
        await session.setRoutes([{
          test: (url, method) => method === 'GET' && /\/api\/labs\/$/.test(url),
          handler: async (req) => {
            const response = await req.fetch();
            const json = await response.json();
            const keys = { 1: 'rc-lowpass', 4: 'diode-halfwave', 6: 'bjt-bias' };
            for (const item of json.items) {
              if (item.kind === 'experiment' && keys[item.id]) item.showcase_key = keys[item.id];
            }
            await req.fulfill({ status: response.status, json });
          }
        }]);
        await loginLive(session, 'student', 'Scope471!');
        await session.wait(650);
        await session.eval(() => { if (document.activeElement && document.activeElement.blur) document.activeElement.blur(); });
        if (width === 390) await session.screenshot(path.join(SHOTS, 'after-home-390.png'));
        if (width === 768) await session.screenshot(path.join(SHOTS, 'after-home-768.png'));
        if (width === 1920) await session.screenshot(path.join(SHOTS, 'after-home-1920.png'));
        const metrics = await session.eval(() => {
          const q = (s) => document.querySelector(s);
          const rect = (el) => el.getBoundingClientRect();
          const boxes = ['.s1-home-head', '.s1-hero', '.s1-rows', '.s1-otherbar', '.s1-home-foot'].map((sel) => {
            const r = rect(q(sel));
            return { sel, left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width };
          });
          const opens = [...document.querySelectorAll('[data-open-lab]')].map((el) => ({ key: el.dataset.openLab, bottom: rect(el).bottom, height: rect(el).height }));
          const header = rect(q('#header .s1-bar'));
          const hero = rect(q('.s1-hero'));
          return {
            innerWidth,
            innerHeight,
            scrollWidth: document.documentElement.scrollWidth,
            scrollHeight: document.documentElement.scrollHeight,
            overflowX: document.documentElement.scrollWidth > innerWidth,
            boxes,
            opens,
            header: { left: header.left, right: header.right, height: header.height },
            hero: { left: hero.left, right: hero.right, height: hero.height },
            mainWidth: rect(q('#main')).width,
            ledeSize: parseFloat(getComputedStyle(q('.s1-home-lede')).fontSize),
            axisSize: parseFloat(getComputedStyle(q('.s1-preview-y')).fontSize),
            revealAnimation: (() => {
              const el = q('.s1-preview-svg .s1-preview-trace');
              return el ? getComputedStyle(el).animationName : null;
            })()
          };
        });
        assert.equal(metrics.overflowX, false, `${width}px home has horizontal overflow (${metrics.scrollWidth})`);
        for (const box of metrics.boxes) {
          assert.ok(box.left >= -0.5 && box.right <= width + 0.5, `${width}px ${box.sel} overflows: ${JSON.stringify(box)}`);
        }
        assert.ok(metrics.header.left >= 0 && metrics.header.right <= width + 0.5);
        assert.ok(metrics.ledeSize >= 15, `${width}px body text ${metrics.ledeSize}px`);
        assert.ok(metrics.axisSize >= 12, `${width}px axis text ${metrics.axisSize}px`);
        if (width === 1366) {
          for (const open of metrics.opens) assert.ok(open.bottom <= height, `1366x768 primary choice clipped: ${JSON.stringify(open)}`);
          assert.ok(metrics.scrollHeight <= height, `1366x768 home scrollHeight ${metrics.scrollHeight}`);
          assert.ok(metrics.mainWidth <= 1220.5, `max width 1220: ${metrics.mainWidth}`);
          assert.ok(Math.abs(metrics.hero.left - metrics.header.left) <= 0.5, 'header and hero edges align');
          assert.ok(Math.abs(metrics.hero.right - metrics.header.right) <= 0.5, 'header and hero right edges align');
        }
        if (width === 1920) {
          assert.ok(Math.abs(metrics.mainWidth - 1220) <= 1, `1920 max width ${metrics.mainWidth}`);
          assert.ok(Math.abs(metrics.hero.left - (metrics.innerWidth - metrics.hero.right)) <= 1, 'centered on 1920');
        }
        if (width === 768) {
          assert.ok(metrics.header.left >= 24 && metrics.header.left <= 40, `tablet gutter ${metrics.header.left}`);
          assert.ok(metrics.header.height >= 60 && metrics.header.height <= 64, `header 60-64px: ${metrics.header.height}`);
        }
        if (width === 390) {
          assert.ok(Math.abs(metrics.header.left - 16) <= 0.6, `mobile gutter 16px: ${metrics.header.left}`);
          assert.ok(Math.abs(metrics.hero.left - 16) <= 0.6);
          assert.ok(metrics.opens.every((o) => o.height >= 44), 'mobile primary touch targets >=44px');
        }
        // Expanded library also fits every width without horizontal overflow.
        await session.click('[data-s1="other-labs"]');
        await session.waitFor('[data-s1="other-labs-view"]');
        await session.wait(350);
        const other = await session.eval(() => {
          const view = document.querySelector('[data-s1="other-labs-view"]');
          const cards = [...view.querySelectorAll('.experiment')];
          const bad = cards.filter((c) => {
            const r = c.getBoundingClientRect();
            return r.left < -0.5 || r.right > innerWidth + 0.5;
          }).length;
          const row = view.querySelector('.s1-lib-filters').getBoundingClientRect();
          return {
            overflowX: document.documentElement.scrollWidth > innerWidth,
            badCards: bad,
            filtersInside: row.left >= -0.5 && row.right <= innerWidth + 0.5,
            title: view.querySelector('#s1-other-title').textContent,
            showing: view.querySelector('#showing').textContent
          };
        });
        assert.equal(other.overflowX, false, `${width}px Other labs horizontal overflow`);
        assert.equal(other.badCards, 0, `${width}px cards overflow`);
        assert.equal(other.filtersInside, true, `${width}px filters overflow`);
        assert.equal(other.title, 'Other labs');
        if (width === 390) await session.screenshot(path.join(SHOTS, 'after-other-labs-390.png'));
        await session.close();
      }

      // Extra reflow checks: 360px width and a 683px CSS viewport (1366px page at 200% zoom).
      for (const [width, height, shotName] of [[360, 740, 'after-home-360.png'], [683, 384, 'after-zoom200-home-683.png']]) {
        const zoomSession = await backend.newSession({ viewport: { width, height } });
        await zoomSession.setRoutes([{
          test: (url, method) => method === 'GET' && /\/api\/labs\/$/.test(url),
          handler: async (req) => {
            const response = await req.fetch();
            const json = await response.json();
            const keys = { 1: 'rc-lowpass', 4: 'diode-halfwave', 6: 'bjt-bias' };
            for (const item of json.items) {
              if (item.kind === 'experiment' && keys[item.id]) item.showcase_key = keys[item.id];
            }
            await req.fulfill({ status: response.status, json });
          }
        }]);
        await loginLive(zoomSession, 'student', 'Scope471!');
        await zoomSession.wait(650);
        await zoomSession.mouseMove(1, 1);
        await zoomSession.screenshot(path.join(SHOTS, shotName));
        const reflow = await zoomSession.eval(() => {
          const boxes = ['.s1-home-head', '.s1-hero', '.s1-rows', '.s1-otherbar', '.s1-home-foot', '#header .s1-bar'].map((sel) => {
            const r = document.querySelector(sel).getBoundingClientRect();
            return { sel, left: r.left, right: r.right };
          });
          const overlapping = boxes.filter((box) => box.left < -0.5 || box.right > innerWidth + 0.5);
          return {
            overflowX: document.documentElement.scrollWidth > innerWidth,
            overlapping,
            openKeys: [...document.querySelectorAll('[data-open-lab]')].map((x) => x.dataset.openLab),
            brandVisible: document.querySelector('#header .s1-brand').getClientRects().length > 0
          };
        });
        assert.equal(reflow.overflowX, false, `${width}x${height} reflow overflow`);
        assert.deepEqual(reflow.overlapping, [], `${width}x${height} reflow boxes ${JSON.stringify(reflow.overlapping)}`);
        assert.deepEqual(reflow.openKeys, ['rc-lowpass', 'diode-halfwave', 'bjt-bias']);
        assert.equal(reflow.brandVisible, true);
        await zoomSession.close();
      }

      // Touch flow at 390x844 with a mocked 02 module over the real server.
      const touch = await backend.newSession({ viewport: { width: 390, height: 844 }, hasTouch: true });
      await touch.addInitScript(`
        window.__tapMock = { mounts: 0, releases: 0 };
        window.ScopeRC = {
          mount(root, opts) {
            window.__tapMock.mounts++;
            root.innerHTML = '<section data-tap-mock="workspace"><h1>Tap workspace</h1><button id="tapHome" type="button">Back to labs</button></section>';
            document.getElementById('tapHome').addEventListener('click', () => opts.onHome());
            return function release() { window.__tapMock.releases++; };
          }
        };
      `);
      await touch.setRoutes([
        {
          test: (url, method) => method === 'GET' && /\/api\/labs\/$/.test(url),
          handler: async (req) => {
            const response = await req.fetch();
            const json = await response.json();
            const keys = { 1: 'rc-lowpass', 4: 'diode-halfwave', 6: 'bjt-bias' };
            for (const item of json.items) {
              if (item.kind === 'experiment' && keys[item.id]) item.showcase_key = keys[item.id];
            }
            await req.fulfill({ status: response.status, json });
          }
        },
        {
          test: (url, method) => method === 'GET' && /\/api\/labs\/1\/$/.test(url),
          handler: async (req) => {
            const response = await req.fetch();
            const json = await response.json();
            json.showcase_key = 'rc-lowpass';
            await req.fulfill({ status: response.status, json });
          }
        }
      ]);
      await loginLive(touch, 'student', 'Scope471!');
      await touch.wait(500);
      const targets = await touch.eval(() => {
        const selectors = ['#header .s1-brand', '#header .s1-signout', '[data-open-lab="rc-lowpass"]', '[data-open-lab="diode-halfwave"]', '[data-open-lab="bjt-bias"]', '[data-s1="other-labs"]'];
        return selectors.map((sel) => {
          const r = document.querySelector(sel).getBoundingClientRect();
          return { sel, w: r.width, h: r.height, inside: r.left >= -0.5 && r.right <= innerWidth + 0.5 };
        });
      });
      for (const target of targets) {
        assert.ok(target.h >= 44, `live touch height ${target.sel}: ${target.h}`);
        assert.ok(target.w >= 44, `live touch width ${target.sel}: ${target.w}`);
        assert.equal(target.inside, true);
      }
      await touch.tap('[data-open-lab="rc-lowpass"]');
      await touch.waitFor('[data-tap-mock="workspace"]');
      assert.equal(await touch.eval(() => window.__tapMock.mounts), 1);
      await touch.wait(320);
      await touch.tap('#tapHome');
      await touch.waitFor('[data-s1="home"]');
      await touch.wait(350);
      const tapReturned = await touch.eval(() => ({
        focus: document.activeElement?.dataset?.openLab || document.activeElement?.id,
        releases: window.__tapMock.releases,
        home: Boolean(document.querySelector('[data-s1="home"]')),
        overflowX: document.documentElement.scrollWidth > innerWidth
      }));
      assert.equal(tapReturned.focus, 'rc-lowpass');
      assert.equal(tapReturned.releases, 1);
      assert.equal(tapReturned.home, true);
      assert.equal(tapReturned.overflowX, false);
      await touch.tap('[data-s1="other-labs"]');
      await touch.waitFor('[data-s1="other-labs-view"]');
      await touch.wait(350);
      await touch.screenshot(path.join(SHOTS, 'after-other-labs-touch-390.png'));
      await touch.tap('.s1-other-back');
      await touch.waitFor('[data-s1="home"]');
      await touch.wait(350);
      assert.equal(await touch.eval(() => document.querySelector('[data-s1="home"]').hidden), false);
      assertNoUnexpectedErrors(touch, 'live touch');
      await touch.close();
    });
  }
}

/* ------------------------------------------------------------------ */
/* shared page actions for the test bodies above                       */
/* ------------------------------------------------------------------ */

async function openRig(backend, staticBase, fixture, options = {}) {
  const session = await backend.newSession({
    viewport: options.viewport || { width: 1366, height: 768 },
    reducedMotion: options.reducedMotion || 'no-preference',
    hasTouch: Boolean(options.hasTouch)
  });
  if (options.initScript) await session.addInitScript(options.initScript);
  const routes = [];
  if (fixture) {
    routes.push({
      test: (url) => /\/tmp\/fixture\.js(\?|$)/.test(url),
      handler: async (req) => req.fulfill({
        status: 200,
        contentType: 'application/javascript; charset=utf-8',
        body: 'window.S1_FIXTURE=' + JSON.stringify(fixture) + ';'
      })
    });
  }
  if (options.routes) routes.push(...options.routes);
  if (routes.length) await session.setRoutes(routes);
  await session.goto(staticBase + '/tmp/preview.html');
  await session.waitFor('[data-s1="home"]');
  await session.wait(100);
  return session;
}

async function installRigCompanionDetails(session) {
  await session.eval(() => {
    if (window.__companionDetailsInstalled) return;
    window.__companionDetailsInstalled = true;
    const base = api;
    const titles = { 4: 'Diode transfer curve', 6: 'BJT bias under supply ripple' };
    api = async (route, body) => {
      const match = /^labs\/(4|6)$/.exec(String(route));
      if (match) {
        const detail = JSON.parse(JSON.stringify(window.S1_FIXTURE.detail));
        detail.id = Number(match[1]);
        detail.title = titles[detail.id];
        detail.showcase_key = detail.id === 4 ? 'diode-halfwave' : 'bjt-bias';
        return detail;
      }
      return base(route, body);
    };
  });
}

async function installMock(session) {
  await session.eval(() => {
    window.__s1 = { mounts: [], releases: 0, events: [], opts: null, releaseCalls: 0, apiCalls: [], apiLabs: 0 };
    window.ScopeRC = {
      mount(root, opts) {
        const record = {
          rootIsMain: root === document.getElementById('main'),
          connected: root.isConnected,
          childCount: root.childNodes.length,
          keys: Object.keys(opts),
          detail: JSON.parse(JSON.stringify(opts.detail)),
          apiSame: opts.api === api,
          onHomeType: typeof opts.onHome,
          onClassicType: typeof opts.onClassic
        };
        window.__s1.mounts.push(record);
        window.__s1.opts = opts;
        window.__s1.events.push('mount');
        root.innerHTML = '<section class="mock-rc" data-mock="workspace"><h1>RC workspace mock</h1><p>Live workspace placeholder</p><button id="mockHome" type="button">Back to my labs</button><button id="mockClassic" type="button">Open classic view</button></section>';
        document.getElementById('mockHome').addEventListener('click', () => opts.onHome());
        document.getElementById('mockClassic').addEventListener('click', () => opts.onClassic(3));
        return function release() {
          window.__s1.releaseCalls++;
          window.__s1.events.push('release');
        };
      }
    };
  });
}

async function loginLive(session, username, password) {
  await session.goto(LIVE_BASE + '/');
  await session.waitFor('#signin');
  await session.fill('#username', username);
  await session.fill('#password', password);
  await session.click('#signin button:not([type=button])');
  if (username === 'instructor') await session.waitFor('.experiment');
  else await session.waitFor('[data-s1="home"]');
}

function canonicalMini(fixture) {
  return fixture.items.find((item) => item.showcase_key === 'rc-lowpass').mini;
}

/* ------------------------------------------------------------------ */
/* entry point                                                         */
/* ------------------------------------------------------------------ */

async function main() {
  let staticBase = null;
  let staticServer = null;
  let backend = null;
  const started = Date.now();
  try {
    const baseFixture = loadBaseFixture();
    const statics = await startStaticServer(ROOT);
    staticServer = statics.server;
    staticBase = statics.url;
    backend = await createBackend();
    console.log(`S1 home tests · backend=${backend.name} · live=${RIG_ONLY ? 'skipped (--rig-only)' : LIVE_BASE}`);
    let liveReachable = true;
    if (!RIG_ONLY) {
      try {
        const response = await fetch(LIVE_BASE + '/', { signal: AbortSignal.timeout(5000) });
        liveReachable = response.ok;
      } catch (_) {
        liveReachable = false;
      }
      if (!liveReachable) {
        console.error(`Live server is not reachable at ${LIVE_BASE}.`);
        console.error('Start it with: . .\\tmp\\env.ps1; & $py manage.py runserver "127.0.0.1:$port" --noreload');
        console.error('Or run with --rig-only for the isolated fixture suite.');
        process.exitCode = 1;
        return;
      }
    }
    await runTests(backend, staticBase, baseFixture);
    let passed = 0;
    let failed = 0;
    for (const entry of tests) {
      const startedTest = Date.now();
      try {
        await entry.fn();
        passed++;
        console.log(`ok ${passed + failed} - ${entry.name} (${Date.now() - startedTest} ms)`);
      } catch (error) {
        failed++;
        console.log(`not ok ${passed + failed} - ${entry.name}`);
        console.log(String(error && error.stack ? error.stack : error).split('\n').map((line) => '    ' + line).join('\n'));
      } finally {
        await backend.closeSessions().catch(() => {});
      }
    }
    console.log(`\n${passed} passed, ${failed} failed, ${tests.length} total in ${((Date.now() - started) / 1000).toFixed(1)}s`);
    if (failed) process.exitCode = 1;
  } finally {
    if (backend) await backend.close().catch(() => {});
    if (staticServer) await new Promise((resolve) => staticServer.close(resolve));
  }
}

main().catch((error) => {
  console.error(error && error.stack ? error.stack : error);
  process.exitCode = 1;
});

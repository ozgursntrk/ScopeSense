'use strict';

/*
 * Offline checks for the incomplete raster figure review UI (phase 2).
 * Node built-ins only; pure helpers are tested in a VM and real interaction,
 * coordinate alignment, responsive checks and visual screenshots use the
 * installed local Chrome/Edge over CDP against a file:// harness.
 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { spawn, spawnSync } = require('node:child_process');
const { pathToFileURL } = require('node:url');
const net = require('node:net');
const os = require('node:os');

const ROOT = path.resolve(__dirname, '..');
const INPUT_DIR = path.join(ROOT, 'tmp', 'input');
const SHOTS_DIR = path.join(ROOT, 'tmp', 'phase2-shots');
const RASTER_JS = fs.readFileSync(path.join(ROOT, 'lab', 'static', 'raster_review.js'), 'utf8');
const IMPORT_JS = fs.readFileSync(path.join(ROOT, 'lab', 'static', 'import.js'), 'utf8');
const APP_JS = fs.readFileSync(path.join(ROOT, 'lab', 'static', 'app.js'), 'utf8');
const STYLE_CSS = fs.readFileSync(path.join(ROOT, 'lab', 'static', 'style.css'), 'utf8');
const RASTER_3 = JSON.parse(fs.readFileSync(path.join(INPUT_DIR, 'raster-3.json'), 'utf8'));
const RASTER_5 = JSON.parse(fs.readFileSync(path.join(INPUT_DIR, 'raster-5.json'), 'utf8'));
const RASTER_3_PDF = path.join(INPUT_DIR, 'raster-3.pdf');
const RASTER_5_PDF = path.join(INPUT_DIR, 'raster-5.pdf');

let passed = 0;
let failed = 0;
let integrationSkipped = '';
const realPreviews = {};
const failures = [];
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function test(name, fn) {
  try {
    await fn();
    passed++;
    console.log(`ok ${passed + failed - 1} - ${name}`);
  } catch (error) {
    failed++;
    failures.push({ name, error });
    console.error(`FAIL - ${name}\n  ${error && error.stack ? error.stack.split('\n').slice(0, 7).join('\n  ') : error}`);
  }
}

function clone(value) { return JSON.parse(JSON.stringify(value)); }
function plain(value) { return JSON.parse(JSON.stringify(value)); }
function samplePayloadFrom(raw, options = {}) {
  const data = clone(raw);
  if (options.figures) data.incomplete_figures = options.figures;
  data.circuits = [];
  data.name = options.name || 'raster-handout.pdf';
  data.elapsed = 1.1;
  data.pages = ['page one', 'page two'];
  data.source = 'source text';
  data.importKey = 'imp-raster-test';
  data.labTitle = 'Raster review lab';
  return data;
}

function loadRasterContext() {
  const context = {
    console, setTimeout, clearTimeout, Promise, WeakMap, Map, Set, JSON, Math, Number, String, Array, Object, RegExp,
    requestAnimationFrame: fn => setTimeout(fn, 0),
    confirm: () => true,
    document: {
      addEventListener() {},
      querySelectorAll() { return []; },
      querySelector() { return null; },
      createElement() { return { style: {}, append() {}, remove() {}, setAttribute() {}, addEventListener() {}, close() {} }; },
      body: { classList: { add() {}, remove() {}, toggle() {} } },
      activeElement: null,
    },
  };
  context.window = context;
  context.globalThis = context;
  context.window.addEventListener = () => {};
  context.window.removeEventListener = () => {};
  vm.createContext(context);
  vm.runInContext(RASTER_JS, context, { filename: 'raster_review.js' });
  return context;
}

function unitTests() {
  return (async () => {
    await test('raster unit: PDF bottom-left to SVG top-left conversion and crop mapping', () => {
      const ctx = loadRasterContext();
      const RR = ctx.RasterReview;
      const figure = RASTER_3.incomplete_figures[0];
      const page = RR.pageInfo(figure);
      assert.equal(page.width, 612);
      assert.equal(page.height, 792);
      assert.equal(page.bottomLeft, true);
      assert.deepEqual(plain(RR.pdfToSvgPoint([100, 200], page)), [100, 592]);
      const svgBox = RR.pdfToSvgBox([253.02, 400.62, 281.19, 442.87], page);
      assert.ok(Math.abs(svgBox.x - 253.02) < 0.01);
      assert.ok(Math.abs(svgBox.y - (792 - 442.87)) < 0.01);
      assert.ok(Math.abs(svgBox.width - 28.17) < 0.01);
      assert.ok(Math.abs(svgBox.height - 42.25) < 0.01);
      const contactPdf = RR.cropToPdfPoint([158.0, 624.97], figure, page);
      const pin = figure.graph.components[0].pins[0].point;
      assert.ok(Math.abs(contactPdf[0] - pin[0]) < 0.05, `x mapped ${contactPdf[0]} vs ${pin[0]}`);
      assert.ok(Math.abs(contactPdf[1] - pin[1]) < 0.3, `y mapped ${contactPdf[1]} vs ${pin[1]}`);
      const normalized = RR.symbolPageBBox(figure.symbols[0], figure, page, null);
      assert.ok(Math.abs(normalized[0] - 253.02) < 0.05);
      assert.ok(Math.abs(normalized[1] - 400.62) < 0.2);
      assert.ok(Math.abs(normalized[2] - 281.19) < 0.05);
      assert.ok(Math.abs(normalized[3] - 442.87) < 0.2);
    });

    await test('raster unit: real raster payload models keep detected counts and uncertainty evidence', () => {
      const ctx = loadRasterContext();
      const RR = ctx.RasterReview;
      const m3 = RR.buildRasterModel(RASTER_3.incomplete_figures[0]);
      assert.equal(m3.counts.symbols, 12);
      assert.equal(m3.counts.components, 10);
      assert.equal(m3.counts.grounds, 2);
      assert.equal(m3.counts.wires, 90);
      assert.equal(m3.counts.junctions, 3);
      assert.equal(m3.issues.length, 29);
      assert.equal(m3.counts.uncertain, 10);
      assert.ok(m3.symbols.every(s => s.score != null));
      assert.equal(m3.symbols.find(s => s.id === 'R1').graphPins.length, 1);
      assert.equal(m3.symbols.find(s => s.id === 'D1').graphPins.length, 0);
      assert.equal(m3.symbols.find(s => s.id === 'Q1').graphPins.length, 2);
      const r1 = m3.symbols.find(s => s.id === 'R1');
      assert.equal(r1.graphPins[0].side, 'bottom');
      assert.ok(r1.uncertain);
      assert.ok(r1.issues.some(issue => issue.message.includes('expected 2 pins')));
      assert.ok(r1.issues.some(issue => issue.message.includes('two reliable opposite contacts')));
      const m5 = RR.buildRasterModel(RASTER_5.incomplete_figures[0]);
      assert.equal(m5.counts.symbols, 9);
      assert.equal(m5.counts.components, 7);
      assert.equal(m5.counts.grounds, 2);
      assert.equal(m5.counts.wires, 126);
      assert.equal(m5.counts.junctions, 13);
      assert.equal(m5.issues.length, 21);
      assert.equal(m5.counts.uncertain, 9);
      assert.equal(m5.symbols.find(s => s.id === 'R1').extraContacts.length, 1);
      assert.ok(m5.issues.some(issue => issue.kind === 'ground_contact'));
      assert.ok(m5.symbols.every(s => s.isGround || s.uncertain));
    });

    await test('raster unit: draft creation keeps detected pins and missing pin slots; composer validates', () => {
      const ctx = loadRasterContext();
      const RR = ctx.RasterReview;
      const model = RR.buildRasterModel(RASTER_3.incomplete_figures[0]);
      const draft = RR.createDraftFromModel(model);
      assert.equal(draft.components.length, 10);
      const r1 = draft.components.find(c => c.id === 'R1');
      assert.equal(r1.pins.length, 2);
      assert.equal(r1.pins[0].net, 'n0');
      assert.equal(r1.pins[1].detected, false);
      assert.equal(r1.pins[1].net, '');
      const d1 = draft.components.find(c => c.id === 'D1');
      assert.equal(d1.pins.length, 2);
      assert.ok(d1.pins.every(pin => !pin.detected));
      const initial = RR.composeDraftNetlist(draft);
      assert.equal(initial.ok, false);
      assert.ok(initial.errors.some(error => /assign a net or 0/.test(error)));
      assert.ok(initial.errors.some(error => /enter a value/.test(error)));
      assert.ok(initial.errors.some(error => /voltage source/.test(error)));
      assert.ok(initial.errors.some(error => /ground node 0/.test(error)));
      const validDraft = {
        components: [
          { id: 'V1', kind: 'V', value: '5', pins: [{ net: 'in' }, { net: '0' }] },
          { id: 'R1', kind: 'R', value: '1k', pins: [{ net: 'in' }, { net: 'out' }] },
          { id: 'C1', kind: 'C', value: '10u', pins: [{ net: 'out' }, { net: 'ground' }] },
        ],
        checkConfig: { source: 'V1', output: 'out', frequency: '1000', amplitude: '1' },
      };
      const composed = RR.composeDraftNetlist(validDraft);
      assert.equal(composed.ok, true, composed.errors.join('; '));
      assert.equal(composed.netlist, 'V1 in 0 5\nR1 in out 1k\nC1 out 0 10u');
      assert.equal(composed.config.source, 'V1');
      assert.equal(composed.config.output, 'out');
      const badId = clone(validDraft);
      badId.components[1].id = 'C9';
      badId.components[1].kind = 'R';
      assert.ok(RR.composeDraftNetlist(badId).errors.some(error => /must start with R/.test(error)));
      const missingOutput = clone(validDraft);
      missingOutput.checkConfig.output = 'nope';
      assert.ok(RR.composeDraftNetlist(missingOutput).errors.some(error => /not connected/.test(error)));
      assert.equal(RR.messageMentionsId('R10: expected 2 pins', 'R1'), false);
      assert.equal(RR.messageMentionsId('R1: expected 2 pins', 'R1'), true);
      assert.equal(RR.hasUnsavedRasterDrafts(), false);
    });
  })();
}

function findBrowser() {
  const candidates = [
    process.env.CHROME_PATH,
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
    '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ].filter(Boolean);
  return candidates.find(candidate => fs.existsSync(candidate)) || '';
}

function buildHarness(dir) {
  const html = `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ScopeSense raster review test</title><style>${STYLE_CSS}</style></head>
<body><header id="header"></header><main id="main"></main><div id="toast" role="status"></div>
<div id="busy" hidden><div>Working locally…</div></div>
<script>
(function(){
 const store=new Map();
 Object.defineProperty(window,'sessionStorage',{configurable:true,value:{getItem:k=>store.has(k)?store.get(k):null,setItem:(k,v)=>store.set(k,String(v)),removeItem:k=>store.delete(k),clear:()=>store.clear()}});
 window.sessionStorage.setItem('account',JSON.stringify({name:'Instructor',staff:true,token:'test-token'}));
 window.__errors=[];
 window.addEventListener('error',event=>window.__errors.push('error: '+event.message));
 window.addEventListener('unhandledrejection',event=>window.__errors.push('rejection: '+((event.reason&&event.reason.message)||event.reason)));
 window.__confirmResult=true;
 window.__confirmCalls=[];
 window.confirm=message=>{window.__confirmCalls.push(String(message));return window.__confirmResult;};
})();
</script>
<script>${APP_JS}</script>
<script>
function section(title,body){return '<div class="card"><h2>'+title+'</h2>'+body+'</div>'}
function list(arr){return '<ol>'+arr.map(value=>'<li>'+esc(value)+'</li>').join('')+'</ol>'}
function home(){}
function studio(){}
function openAssignment(){return Promise.resolve({id:1,sections:[{id:1}]})}
function enlargeCircuit(){}
function eeSummaryHtml(){return ''}
function simulate(){}
window.__dummyPng='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII=';
window.__setupApiMock=function(){
 window.__apiCalls=[];
 window.__apiQueue=[];
 window.__deferred=[];
 window.__apiDeferred=false;
 window.api=function(route,body){
  let info={route};
  try{
   if(body instanceof FormData)info.page=body.get('page');
   else info.body=body;
  }catch(_){info.body=body}
  window.__apiCalls.push(info);
  if(window.__apiDeferred)return new Promise((resolve,reject)=>window.__deferred.push({route,info,body,resolve,reject}));
  if(window.__apiQueue.length){
   const item=window.__apiQueue.shift();
   if(item.error)return Promise.reject(Object.assign(new Error(item.error),{status:item.status||500}));
   return Promise.resolve(item.response);
  }
  return Promise.resolve({});
 };
 window.api.calls=window.__apiCalls;
};
window.__queue=function(items){window.__apiQueue=items.slice();};
window.__setDeferred=function(flag){window.__apiDeferred=!!flag;};
window.__resolveDeferred=function(index,payload){const item=window.__deferred[index];if(!item)throw Error('missing deferred '+index);item.resolve(payload);return true;};
window.__rejectDeferred=function(index,message){const item=window.__deferred[index];if(!item)throw Error('missing deferred '+index);item.reject(new Error(message));return true;};
window.__renderRaster=function(payload,options){
 options=options||{};
 window.__setupApiMock();
 if(options.queue)window.__apiQueue=options.queue.slice();
 if(options.deferred)window.__apiDeferred=true;
 if(typeof rasterReviewClearSession==='function')rasterReviewClearSession();
 importToken=0;
 imported=payload;
 imported.pagePreviews=options.pagePreviews||{};
 importSource=options.sourceName?new File(['%PDF-1.4 test'],options.sourceName,{type:'application/pdf'}):null;
 reviewSession++;
 window.__errors.length=0;
 showImport();
 return true;
};
window.__closeDialogs=function(){document.querySelectorAll('dialog').forEach(dialog=>{try{dialog.close()}catch(_){}});};
</script>
<script>${IMPORT_JS}</script>
<script>${RASTER_JS}</script>
</body></html>`;
  const harness = path.join(dir, 'raster-harness.html');
  fs.writeFileSync(harness, html, 'utf8');
  return harness;
}

async function launchBrowser(dir, harness) {
  const browser = findBrowser();
  if (!browser) return null;
  if (typeof WebSocket !== 'function' || typeof fetch !== 'function') return null;
  const profile = path.join(dir, 'profile');
  fs.mkdirSync(profile, { recursive: true });
  const env = { ...process.env };
  delete env.ELECTRON_RUN_AS_NODE;
  const proc = spawn(browser, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--disable-extensions', '--disable-background-networking', '--disable-component-update',
    '--allow-file-access-from-files', '--remote-allow-origins=*',
    '--remote-debugging-port=0', '--user-data-dir=' + profile,
    '--window-size=1365,1000', 'about:blank',
  ], { stdio: 'ignore', env });
  const portFile = path.join(profile, 'DevToolsActivePort');
  for (let i = 0; i < 150 && !fs.existsSync(portFile); i++) await sleep(100);
  if (!fs.existsSync(portFile)) {
    try { proc.kill(); } catch (_) {}
    throw new Error('Browser did not expose a DevTools port');
  }
  const [port] = fs.readFileSync(portFile, 'utf8').trim().split(/\r?\n/);
  const targetRes = await fetch(`http://127.0.0.1:${port}/json/new?${encodeURIComponent('about:blank')}`, { method: 'PUT' });
  const target = await targetRes.json();
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = () => reject(new Error('Could not connect to browser DevTools'));
  });
  let seq = 1;
  const pending = new Map();
  ws.onmessage = async event => {
    let raw = event.data;
    if (typeof raw !== 'string') {
      if (typeof raw.text === 'function') raw = await raw.text();
      else if (raw instanceof ArrayBuffer) raw = Buffer.from(raw).toString('utf8');
      else raw = String(raw);
    }
    let message;
    try { message = JSON.parse(raw); } catch (_) { return; }
    if (message.id && pending.has(message.id)) {
      const entry = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) entry.reject(new Error(message.error.message || JSON.stringify(message.error)));
      else entry.resolve(message.result);
    }
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = seq++;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  const evaluate = async (expression, extra = {}) => {
    const result = await send('Runtime.evaluate', {
      expression, awaitPromise: true, returnByValue: true, userGesture: true, ...extra,
    });
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text || 'Page evaluation failed');
    }
    return result.result?.value;
  };
  await send('Page.enable');
  await send('Runtime.enable');
  await send('Page.navigate', { url: pathToFileURL(harness).href });
  for (let i = 0; i < 120; i++) {
    try {
      if (await evaluate('document.readyState === "complete" && typeof showImport === "function" && typeof RasterReview !== "undefined"')) break;
    } catch (_) {}
    await sleep(50);
  }
  const setViewport = async (width, height = 900) => {
    await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width <= 560 });
  };
  const screenshot = async name => {
    if (!process.env.NIGHT_RASTER_SCREENSHOTS) return;
    fs.mkdirSync(SHOTS_DIR, { recursive: true });
    const shot = await send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(path.join(SHOTS_DIR, name), Buffer.from(shot.data, 'base64'));
  };
  const cleanup = async () => {
    try { ws.close(); } catch (_) {}
    try { proc.kill(); } catch (_) {}
    await sleep(200);
  };
  return { send, evaluate, setViewport, screenshot, cleanup };
}

function findPython() {
  const candidates = [
    process.env.SCOPE_PYTHON,
    path.join(os.homedir(), 'AppData', 'Local', 'ScopeSense', 'venv', 'Scripts', 'python.exe'),
    path.join(ROOT, '.venv', 'Scripts', 'python.exe'),
    path.join(ROOT, '.venv', 'bin', 'python'),
    'python',
    'python3',
  ].filter(Boolean);
  for (const candidate of candidates) {
    if (candidate === 'python' || candidate === 'python3' || fs.existsSync(candidate)) return candidate;
  }
  return '';
}
function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}
async function integrationTest() {
  if (process.env.NIGHT_RASTER_SKIP_INTEGRATION) { integrationSkipped = 'disabled by env'; return; }
  const python = findPython();
  if (!python) { integrationSkipped = 'Python environment not found'; return; }
  const dir = path.join(ROOT, 'tmp', 'night-raster-integration-' + process.pid);
  fs.rmSync(dir, { recursive: true, force: true, maxRetries: 4, retryDelay: 100 });
  fs.mkdirSync(dir, { recursive: true });
  const env = { ...process.env };
  delete env.ELECTRON_RUN_AS_NODE;
  env.SCOPE_HOME = dir;
  env.DJANGO_SECRET_KEY = 'phase2-isolated-integration-secret';
  env.PYTHONUTF8 = '1';
  env.DJANGO_SUPERUSER_USERNAME = 'instructor';
  env.DJANGO_SUPERUSER_PASSWORD = 'Scope471!';
  env.DJANGO_SUPERUSER_EMAIL = 'instructor@example.local';
  const migrate = spawnSync(python, ['manage.py', 'migrate', '--noinput'], { cwd: ROOT, env, encoding: 'utf8', timeout: 60000 });
  if (migrate.status !== 0) throw new Error('isolated migrate failed: ' + (migrate.stderr || migrate.stdout || '').slice(0, 400));
  const user = spawnSync(python, ['manage.py', 'createsuperuser', '--noinput'], { cwd: ROOT, env, encoding: 'utf8', timeout: 30000 });
  if (user.status !== 0) throw new Error('isolated user creation failed: ' + (user.stderr || user.stdout || '').slice(0, 400));
  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const server = spawn(python, ['manage.py', 'runserver', `127.0.0.1:${port}`, '--noreload'], {
    cwd: ROOT, env, stdio: 'ignore', windowsHide: true,
  });
  let serverDone = false;
  const stopServer = async () => {
    if (serverDone) return;
    serverDone = true;
    try { server.kill(); } catch (_) {}
    await new Promise(resolve => {
      if (server.exitCode != null) return resolve();
      const timer = setTimeout(() => { try { server.kill('SIGKILL'); } catch (_) {} resolve(); }, 1500);
      server.once('exit', () => { clearTimeout(timer); resolve(); });
    });
    await sleep(250);
    try { fs.rmSync(dir, { recursive: true, force: true, maxRetries: 6, retryDelay: 150 }); } catch (_) {}
  };
  try {
    let ready = false;
    for (let i = 0; i < 80 && !ready; i++) {
      try {
        const res = await fetch(base + '/');
        if (res.status === 200) ready = true;
      } catch (_) {}
      if (!ready) await sleep(200);
    }
    if (!ready) throw new Error('isolated localhost server did not become ready on 127.0.0.1:' + port);
    const loginRes = await fetch(base + '/api/login/', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'instructor', password: 'Scope471!' }),
    });
    assert.equal(loginRes.status, 200, 'isolated staff login failed');
    const login = await loginRes.json();
    assert.equal(login.staff, true);
    const auth = { Authorization: 'Bearer ' + login.token };
    for (const [number, pdfPath] of [[3, RASTER_3_PDF], [5, RASTER_5_PDF]]) {
      const form = new FormData();
      form.append('file', new Blob([fs.readFileSync(pdfPath)], { type: 'application/pdf' }), path.basename(pdfPath));
      form.append('page', '1');
      const res = await fetch(base + '/api/studio/preview/', { method: 'POST', headers: auth, body: form });
      assert.equal(res.status, 200, `real studio/preview failed for raster-${number}.pdf`);
      const data = await res.json();
      assert.equal(typeof data.preview, 'string');
      assert.ok(data.preview.length > 2000, 'preview PNG should be a real rendered page');
      realPreviews[number] = data.preview;
    }
    const resolveRes = await fetch(base + '/api/studio/resolve/', {
      method: 'POST', headers: { ...auth, 'Content-Type': 'application/json' },
      body: JSON.stringify({
        input: {
          title: 'Phase 2 integration draft', figure: 'compact', page: 1,
          netlist: 'V1 in 0 5\nR1 in out 1k\nR2 out 0 2k',
          config: { source: 'V1', output: 'out', frequency: 1000, amplitude: 1, waveform: 'sine' },
          readings: [], questions: [], uncertainties: [],
        },
        values: {}, recheck: true,
      }),
    });
    assert.equal(resolveRes.status, 200, 'real studio/resolve failed');
    const resolved = await resolveRes.json();
    assert.equal(resolved.ok, true);
    assert.ok(resolved.simulation && Number.isFinite(Number(resolved.simulation.vpp)));
    assert.equal(resolveRes.status, 200);
    console.log(`   real preview PNGs: raster-3 ${realPreviews[3].length} b64 chars, raster-5 ${realPreviews[5].length} b64 chars; resolve Vpp ${resolved.simulation.vpp}`);
  } finally {
    await stopServer();
  }
}

function browserTests(browser) {
  const ev = expression => browser.evaluate(expression);
  const render = (payload, options = {}) => ev(`window.__renderRaster(${JSON.stringify(payload)},${JSON.stringify(options)})`);
  const queue = items => ev(`window.__queue(${JSON.stringify(items)})`);
  const deferred = flag => ev(`window.__setDeferred(${!!flag})`);
  const calls = () => ev('window.__apiCalls');
  const errors = () => ev('window.__errors');
  const text = selector => ev(`document.querySelector(${JSON.stringify(selector)})?.textContent||''`);
  const reset = async width => {
    await browser.setViewport(width || 1365, 900);
    await ev('window.__closeDialogs(); if(typeof timer!=="undefined")clearTimeout(timer); document.getElementById("toast").textContent=""; document.getElementById("busy").hidden=true; window.__confirmResult=true; window.__confirmCalls=[]; true');
  };
  const setField = async (selector, value) => ev(`(()=>{const el=document.querySelector(${JSON.stringify(selector)});if(!el)throw Error('missing field '+${JSON.stringify(selector)});el.value=${JSON.stringify(value)};el.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
  const stateText = selector => text(selector);
  const alignmentAt = selectorBox => ev(`(()=>{
    const page=[612,792];
    const img=document.querySelector('[data-raster-image]');
    const box=${JSON.stringify(selectorBox)};
    const ir=img.getBoundingClientRect();
    const expected={left:ir.left+box[0]/page[0]*ir.width,top:ir.top+(page[1]-box[3])/page[1]*ir.height,width:(box[2]-box[0])/page[0]*ir.width,height:(box[3]-box[1])/page[1]*ir.height};
    const el=document.querySelector('[data-symbol-index="0"] .raster-symbol-box');
    const actual=el.getBoundingClientRect();
    return {dl:Math.abs(actual.left-expected.left),dt:Math.abs(actual.top-expected.top),dw:Math.abs(actual.width-expected.width),dh:Math.abs(actual.height-expected.height),imgW:ir.width,imgH:ir.height};
  })()`);

  return async () => {
    await test('raster browser: incomplete-only payload shows review-only state and usable overlay', async () => {
      await reset();
      const payload = samplePayloadFrom(RASTER_3);
      await render(payload);
      assert.deepEqual(await errors(), []);
      const bodyText = await ev('document.querySelector("#main").textContent');
      assert.match(bodyText, /1 incomplete figure · review only · not simulated/);
      assert.match(bodyText, /Incomplete/);
      assert.match(bodyText, /Review only/);
      assert.match(bodyText, /Not simulated/);
      assert.match(bodyText, /No auto-grading/);
      assert.match(bodyText, /No automatic draft was emitted/);
      assert.match(bodyText, /Local draft only — not saved/);
      assert.doesNotMatch(bodyText, /Simulated locally|Lab draft created|\.raster-check-ok/);
      assert.equal(await ev('document.querySelectorAll(".review-wrap").length'), 0);
      assert.equal(await ev('document.getElementById("createBatch").disabled'), true);
      assert.equal(await ev('document.querySelectorAll(".raster-review [data-symbol-index]").length'), 12);
      assert.equal(await ev('document.querySelectorAll(".raster-review [data-wire-index]").length'), 90);
      assert.equal(await ev('document.querySelectorAll(".raster-review [data-junction-index]").length'), 3);
      assert.equal(await ev('document.querySelectorAll(".raster-review .raster-uncertain-flag").length'), 10);
      assert.equal(await ev('document.querySelectorAll(".raster-review .raster-issue-btn,.raster-review .raster-issue-row").length'), 29);
      assert.equal(await ev('document.querySelector("[data-raster-overlay]").getAttribute("viewBox")'), '0 0 612 792');
      assert.equal(await ev('document.querySelector("[data-raster-overlay]").getAttribute("preserveAspectRatio")'), 'none');
      assert.equal(await ev('document.querySelectorAll("[data-symbol-index][tabindex=\\"0\\"][role=\\"button\\"]").length'), 12);
      const label = await text('[data-label-symbol="0"]');
      assert.match(label, /^R1$/);
      assert.match(await ev('document.querySelector("[data-raster-component-select] option").textContent'), /R1 · Resistor · 0\.89/);
      assert.equal(await ev('document.querySelector(".raster-preview-bar").textContent.includes("Original page preview unavailable")'), true);
      assert.equal(await ev('document.querySelectorAll(".raster-preview-bar input[type=file]").length'), 1);
      assert.equal((await calls()).length, 0);
      await browser.screenshot('raster-3-initial-1365.png');
    });

    await test('raster browser: hover, click, issues, layers, view mode and keyboard controls work', async () => {
      await reset();
      await render(samplePayloadFrom(RASTER_3), { pagePreviews: { 1: await ev('window.__dummyPng') } });
      // Click a symbol.
      await ev(`(()=>{const el=document.querySelector('[data-symbol-index="0"]');const r=el.getBoundingClientRect();el.dispatchEvent(new PointerEvent('pointermove',{bubbles:true,clientX:r.left+4,clientY:r.top+4,pointerType:'mouse'}));return true})()`);
      assert.equal(await ev('document.querySelector("[data-raster-tooltip]").hidden'), false);
      assert.match(await text('[data-raster-tooltip]'), /R1 · Resistor/);
      assert.match(await text('[data-raster-tooltip]'), /Score: 0\.89/);
      await ev(`document.querySelector('[data-symbol-index="0"]').dispatchEvent(new MouseEvent('click',{bubbles:true}))`);
      assert.match(await text('[data-raster-details]'), /R1/);
      assert.match(await text('[data-raster-details]'), /Detected class\s*resistor/);
      assert.match(await text('[data-raster-details]'), /Confidence score\s*0\.89/);
      assert.match(await text('[data-raster-details]'), /Missing pin — assign a net/);
      assert.equal(await ev('document.querySelector("[data-raster-component-select]").value'), '0');
      assert.equal(await ev('document.querySelectorAll("[data-symbol-index].is-selected").length'), 1);
      // Select the second component by keyboard.
      await ev(`(()=>{const el=document.querySelector('[data-symbol-index="1"]');el.focus();el.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));return true})()`);
      assert.match(await text('[data-raster-details]'), /R2/);
      assert.equal(await ev('document.querySelector("[data-raster-component-select]").value'), '1');
      // Issue button linked to a component.
      await ev(`document.querySelector('[data-raster-issue="0"]').click()`);
      assert.match(await text('[data-raster-details]'), /R1/);
      assert.equal(await ev('document.querySelectorAll("[data-symbol-index].is-selected").length'), 1);
      // Wire and junction click details.
      await ev(`document.querySelector('[data-wire-index="0"] .raster-wire-hit').dispatchEvent(new MouseEvent('click',{bubbles:true}))`);
      assert.match(await text('[data-raster-details]'), /Wire segment #1/);
      assert.match(await text('[data-raster-details]'), /score 0\.75/);
      await ev(`document.querySelector('[data-junction-index="0"] .raster-junction-ring').dispatchEvent(new MouseEvent('click',{bubbles:true}))`);
      assert.match(await text('[data-raster-details]'), /Junction #1/);
      assert.match(await text('[data-raster-details]'), /dot/);
      // Layers show/hide.
      await ev(`(()=>{const i=document.querySelector('[data-raster-layer="wires"]');i.checked=false;i.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
      assert.equal(await ev('getComputedStyle(document.querySelector("[data-layer=wires]")).display'), 'none');
      await ev(`(()=>{const i=document.querySelector('[data-raster-layer="junctions"]');i.checked=false;i.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
      assert.equal(await ev('getComputedStyle(document.querySelector("[data-layer=junctions]")).display'), 'none');
      await ev(`(()=>{const i=document.querySelector('[data-raster-layer="flags"]');i.checked=false;i.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
      assert.equal(await ev('getComputedStyle(document.querySelector("[data-layer=flags]")).display'), 'none');
      assert.equal(await ev('document.querySelector("[data-raster-overlay]").classList.contains("hide-flags")'), true);
      await ev(`(()=>{const i=document.querySelector('[data-raster-layer="wires"]');i.checked=true;i.dispatchEvent(new Event('change',{bubbles:true}));const j=document.querySelector('[data-raster-layer="junctions"]');j.checked=true;j.dispatchEvent(new Event('change',{bubbles:true}));const f=document.querySelector('[data-raster-layer="flags"]');f.checked=true;f.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
      assert.equal(await ev('getComputedStyle(document.querySelector("[data-layer=wires]")).display'), 'inline');
      // Original / overlay view toggle.
      await ev(`document.querySelector('[data-raster-view="original"]').click()`);
      assert.equal(await ev('getComputedStyle(document.querySelector("[data-raster-overlay]")).display'), 'none');
      assert.equal(await ev('document.querySelector("[data-raster-view=\\"original\\"]").getAttribute("aria-pressed")'), 'true');
      assert.equal(await ev('document.querySelector("[data-raster-view=\\"overlay\\"]").getAttribute("aria-pressed")'), 'false');
      await ev(`document.querySelector('[data-raster-view="overlay"]').click()`);
      assert.notEqual(await ev('getComputedStyle(document.querySelector("[data-raster-overlay]")).display'), 'none');
      // Keyboard zoom, fit, figure fit, pan and fullscreen.
      assert.notEqual(await text('[data-raster-zoom-label]'), '100%');
      await ev(`document.querySelector('[data-raster-fit]').click()`);
      assert.match(await text('[data-raster-zoom-label]'), /100%/);
      await ev(`document.querySelector('[data-raster-fit-figure]').click()`);
      assert.notEqual(await text('[data-raster-zoom-label]'), '100%');
      await ev(`document.querySelector('[data-raster-fit]').click()`);
      await ev(`(()=>{const v=document.querySelector('[data-raster-viewport]');v.focus();v.dispatchEvent(new KeyboardEvent('keydown',{key:'+',bubbles:true}));return true})()`);
      assert.match(await text('[data-raster-zoom-label]'), /125%/);
      await ev(`document.querySelector('[data-raster-viewport]').dispatchEvent(new KeyboardEvent('keydown',{key:'0',bubbles:true}))`);
      assert.match(await text('[data-raster-zoom-label]'), /100%/);
      await ev(`document.querySelector('[data-raster-zoom="in"]').click()`);
      assert.match(await text('[data-raster-zoom-label]'), /125%/);
      await ev(`document.querySelector('[data-raster-fit]').click()`);
      assert.match(await text('[data-raster-zoom-label]'), /100%/);
      await ev(`document.querySelector('[data-raster-fullscreen]').click()`);
      assert.equal(await ev('document.querySelector(".raster-review").classList.contains("is-fullscreen")'), true);
      assert.equal(await ev('document.body.classList.contains("raster-fullscreen-open")'), true);
      await ev(`document.querySelector('[data-raster-viewport]').dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))`);
      assert.equal(await ev('document.querySelector(".raster-review").classList.contains("is-fullscreen")'), false);
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser: preview error, retry, cancel, stale response and local cache guards', async () => {
      await reset();
      // Missing source state: no API call.
      await render(samplePayloadFrom(RASTER_3));
      assert.equal((await calls()).length, 0);
      assert.match(await text('[data-raster-preview-bar]'), /Original page preview unavailable/);
      // Error state escapes backend message and retry loads cached preview.
      await render(samplePayloadFrom(RASTER_3), { sourceName: 'lab.pdf', queue: [{ error: 'Preview <b>failed</b> locally' }] });
      await sleep(50);
      const errText = await text('[data-raster-preview-bar]');
      assert.match(errText, /Original page preview failed/);
      assert.match(errText, /Preview <b>failed<\/b> locally/);
      assert.equal(await ev('document.querySelector(".raster-preview-bar").innerHTML.includes("<b>failed</b>")'), false);
      assert.equal(await ev('document.querySelector("[data-raster-image]").hidden'), true);
      await queue([{ response: { preview: await ev('window.__dummyPng') } }]);
      await ev(`document.querySelector('[data-raster-preview-retry]').click()`);
      await sleep(50);
      assert.equal(await ev('document.querySelector("[data-raster-image]").hidden'), false);
      assert.equal(await ev('imported.pagePreviews[1]'), await ev('window.__dummyPng'));
      assert.match(await text('[data-raster-preview-bar]'), /PDF page coordinates \(612 × 792 pt\)/);
      // Cancel loading and ignore late response.
      await render(samplePayloadFrom(RASTER_3), { sourceName: 'lab.pdf', deferred: true });
      await sleep(20);
      assert.match(await text('[data-raster-preview-bar]'), /Rendering original page 1/);
      assert.equal((await calls())[0].route, 'studio/preview');
      await ev(`document.querySelector('[data-raster-preview-cancel]').click()`);
      assert.match(await text('[data-raster-preview-bar]'), /Preview loading cancelled/);
      await ev(`window.__resolveDeferred(0,{preview:${JSON.stringify(await ev('window.__dummyPng'))}}); true`);
      await sleep(50);
      assert.match(await text('[data-raster-preview-bar]'), /Preview loading cancelled/);
      assert.equal(await ev('document.querySelector("[data-raster-image]").hidden'), true);
      assert.equal(await ev('imported.pagePreviews[1]'), undefined);
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser: overlay stays aligned at 390/768/1365/1920 px, zoom, pan, resize and fullscreen', async () => {
      const pagePreview = realPreviews[3] || await ev('window.__dummyPng');
      await reset();
      const payload = samplePayloadFrom(RASTER_3);
      await render(payload, { pagePreviews: { 1: pagePreview } });
      const box = RASTER_3.incomplete_figures[0].symbols[0].page_bbox;
      for (const width of [390, 768, 1365, 1920]) {
        await browser.setViewport(width, 900);
        await sleep(150);
        const diff = await alignmentAt(box);
        assert.ok(diff.imgW > 100, `image should be laid out at ${width}px`);
        assert.ok(Math.max(diff.dl, diff.dt, diff.dw, diff.dh) <= 1.2, `overlay misaligned at ${width}px: ${JSON.stringify(diff)}`);
        const centered = await ev(`(()=>{
          const vp=document.querySelector('[data-raster-viewport]').getBoundingClientRect();
          const img=document.querySelector('[data-raster-image]').getBoundingClientRect();
          const fig=RASTER_FIGURE_CENTER;
          const cx=img.left+fig[0]/612*img.width;
          const cy=img.top+fig[1]/792*img.height;
          return {dx:Math.abs(cx-(vp.left+vp.width/2)),dy:Math.abs(cy-(vp.top+vp.height/2))};
        })()`.replace('RASTER_FIGURE_CENTER', '[306, 262.13]'));
        assert.ok(centered.dx <= 3 && centered.dy <= 3, `figure center shifted after resize at ${width}px: ${JSON.stringify(centered)}`);
        const layout = await ev(`(()=>{const overflow=document.documentElement.scrollWidth-window.innerWidth;const card=document.querySelector('.raster-review').getBoundingClientRect();const side=document.querySelector('.raster-side').getBoundingClientRect();return {overflow,cardLeft:card.left,cardRight:card.right,sideLeft:side.left,sideRight:side.right,innerWidth:window.innerWidth}})()`);
        assert.ok(layout.overflow <= 1, `horizontal overflow at ${width}px: ${layout.overflow}`);
        assert.ok(layout.cardLeft >= -1 && layout.cardRight <= width + 1, `card out of bounds at ${width}px`);
        assert.ok(layout.sideLeft >= -1 && layout.sideRight <= width + 1, `side panel out of bounds at ${width}px`);
        await browser.screenshot(`raster-3-${width}.png`);
        await ev(`document.querySelector('.raster-viewport').scrollIntoView({block:'center'}); true`);
        await sleep(80);
        await browser.screenshot(`raster-3-overlay-${width}.png`);
        await ev('window.scrollTo(0,0); true');
      }
      // Zoom + pan keep the overlay locked to the transformed image.
      await browser.setViewport(1365, 900);
      await sleep(100);
      assert.notEqual(await text('[data-raster-zoom-label]'), '100%', 'initial figure fit should be larger than page fit');
      await ev(`document.querySelector('[data-raster-fit]').click(); document.querySelector('[data-raster-zoom="in"]').click(); document.querySelector('[data-raster-zoom="in"]').click(); true`);
      assert.match(await text('[data-raster-zoom-label]'), /156%/);
      let diff = await alignmentAt(box);
      assert.ok(Math.max(diff.dl, diff.dt, diff.dw, diff.dh) <= 1.2, `overlay misaligned after zoom: ${JSON.stringify(diff)}`);
      const beforePan = await ev('document.querySelector("[data-raster-canvas]").style.transform');
      await ev(`(()=>{const v=document.querySelector('[data-raster-viewport]');const r=v.getBoundingClientRect();v.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,pointerId:7,pointerType:'mouse',button:0,clientX:r.left+120,clientY:r.top+120}));v.dispatchEvent(new PointerEvent('pointermove',{bubbles:true,pointerId:7,pointerType:'mouse',button:0,clientX:r.left+170,clientY:r.top+150}));v.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,pointerId:7,pointerType:'mouse',button:0,clientX:r.left+170,clientY:r.top+150}));return true})()`);
      const afterPan = await ev('document.querySelector("[data-raster-canvas]").style.transform');
      assert.notEqual(beforePan, afterPan);
      diff = await alignmentAt(box);
      assert.ok(Math.max(diff.dl, diff.dt, diff.dw, diff.dh) <= 1.2, `overlay misaligned after pan: ${JSON.stringify(diff)}`);
      // Resize while zoomed keeps alignment and preserves center.
      const transformBefore = afterPan;
      await browser.setViewport(768, 900);
      await sleep(200);
      diff = await alignmentAt(box);
      assert.ok(Math.max(diff.dl, diff.dt, diff.dw, diff.dh) <= 1.2, `overlay misaligned after responsive resize: ${JSON.stringify(diff)}`);
      const transformAfter = await ev('document.querySelector("[data-raster-canvas]").style.transform');
      assert.notEqual(transformAfter, transformBefore);
      // Fullscreen keeps alignment; Escape exits.
      await browser.setViewport(1365, 900);
      await sleep(100);
      await ev(`document.querySelector('[data-raster-fit]').click(); document.querySelector('[data-raster-fullscreen]').click(); true`);
      await sleep(200);
      diff = await alignmentAt(box);
      assert.ok(Math.max(diff.dl, diff.dt, diff.dw, diff.dh) <= 1.2, `overlay misaligned in fullscreen: ${JSON.stringify(diff)}`);
      await browser.screenshot('raster-3-fullscreen-1365.png');
      await ev(`document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); true`);
      assert.equal(await ev('document.querySelector(".raster-review").classList.contains("is-fullscreen")'), false);
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser: duplicate component IDs across figures stay scoped and unique', async () => {
      await reset();
      const figures = [clone(RASTER_3.incomplete_figures[0]), clone(RASTER_5.incomplete_figures[0])];
      const payload = samplePayloadFrom(RASTER_3, { figures });
      await render(payload, { pagePreviews: { 1: await ev('window.__dummyPng') } });
      assert.equal(await ev('document.querySelectorAll("[id]").length - new Set([...document.querySelectorAll("[id]")].map(e=>e.id)).size'), 0);
      assert.equal(await ev('document.querySelectorAll(".raster-review").length'), 2);
      assert.equal(await ev('document.querySelectorAll(".raster-review[data-raster-index=\\"0\\"] [data-symbol-index]").length'), 12);
      assert.equal(await ev('document.querySelectorAll(".raster-review[data-raster-index=\\"1\\"] [data-symbol-index]").length'), 9);
      await ev(`document.querySelector('.raster-review[data-raster-index="1"] [data-symbol-index="0"]').dispatchEvent(new MouseEvent('click',{bubbles:true}))`);
      assert.match(await text('.raster-review[data-raster-index="1"] [data-raster-details]'), /R1/);
      assert.equal((await text('.raster-review[data-raster-index="0"] [data-raster-details]')).includes('R1'), false);
      const firstZoomBefore = await text('.raster-review[data-raster-index="0"] [data-raster-zoom-label]');
      await ev(`document.querySelector('.raster-review[data-raster-index="1"] [data-raster-fit]').click(); document.querySelector('.raster-review[data-raster-index="1"] [data-raster-zoom="in"]').click()`);
      assert.match(await text('.raster-review[data-raster-index="1"] [data-raster-zoom-label]'), /125%/);
      assert.equal(await text('.raster-review[data-raster-index="0"] [data-raster-zoom-label]'), firstZoomBefore);
      await ev(`(()=>{const i=document.querySelector('.raster-review[data-raster-index="1"] [data-raster-layer="wires"]');i.checked=false;i.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
      assert.equal(await ev('getComputedStyle(document.querySelector(".raster-review[data-raster-index=\\"1\\"] [data-layer=wires]")).display'), 'none');
      assert.notEqual(await ev('getComputedStyle(document.querySelector(".raster-review[data-raster-index=\\"0\\"] [data-layer=wires]")).display'), 'none');
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser: real raster-5 figure renders, selects ground uncertainty and stays aligned', async () => {
      await reset();
      await render(samplePayloadFrom(RASTER_5), { pagePreviews: { 1: realPreviews[5] || await ev('window.__dummyPng') } });
      assert.equal(await ev('document.querySelectorAll(".raster-review [data-symbol-index]").length'), 9);
      assert.equal(await ev('document.querySelectorAll(".raster-review [data-wire-index]").length'), 126);
      assert.equal(await ev('document.querySelectorAll(".raster-review [data-junction-index]").length'), 13);
      assert.equal(await ev('document.querySelectorAll(".raster-review .raster-uncertain-flag").length'), 9);
      assert.equal(await ev('document.querySelectorAll(".raster-review .raster-extra-contact").length'), 1);
      assert.equal(await ev('document.querySelectorAll(".raster-review .raster-issue-btn,.raster-review .raster-issue-row").length'), 21);
      const box = RASTER_5.incomplete_figures[0].symbols[0].page_bbox;
      const diff = await alignmentAt(box);
      assert.ok(Math.max(diff.dl, diff.dt, diff.dw, diff.dh) <= 1.2, `raster-5 overlay misaligned: ${JSON.stringify(diff)}`);
      await ev(`(()=>{const buttons=[...document.querySelectorAll('[data-raster-issue]')];const ground=buttons.find(b=>b.textContent.includes('Ground contact')&&b.textContent.includes('G1'));if(!ground)throw Error('ground issue missing');ground.click();return true})()`);
      assert.match(await text('[data-raster-details]'), /G1/);
      assert.match(await text('[data-raster-details]'), /Ground symbol only/);
      assert.equal(await ev('document.querySelector("[data-raster-component-select]").value'), '6');
      await browser.screenshot('raster-5-1365.png');
      await ev(`document.querySelector('.raster-viewport').scrollIntoView({block:'center'}); true`);
      await sleep(80);
      await browser.screenshot('raster-5-overlay-1365.png');
      await browser.setViewport(390, 900);
      await sleep(150);
      const diffNarrow = await alignmentAt(box);
      assert.ok(Math.max(diffNarrow.dl, diffNarrow.dt, diffNarrow.dw, diffNarrow.dh) <= 1.2, `raster-5 mobile overlay misaligned: ${JSON.stringify(diffNarrow)}`);
      await browser.screenshot('raster-5-390.png');
      await ev(`document.querySelector('.raster-viewport').scrollIntoView({block:'center'}); true`);
      await sleep(80);
      await browser.screenshot('raster-5-overlay-390.png');
      for (const width of [768, 1920]) {
        await browser.setViewport(width, 900);
        await sleep(150);
        const d = await alignmentAt(box);
        assert.ok(Math.max(d.dl, d.dt, d.dw, d.dh) <= 1.2, `raster-5 overlay misaligned at ${width}px: ${JSON.stringify(d)}`);
        const overflow = await ev('document.documentElement.scrollWidth - window.innerWidth');
        assert.ok(overflow <= 1, `raster-5 horizontal overflow at ${width}px: ${overflow}`);
        await ev(`document.querySelector('.raster-viewport').scrollIntoView({block:'center'}); true`);
        await sleep(80);
        await browser.screenshot(`raster-5-overlay-${width}.png`);
      }
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser: manual type, value and pin edits support undo, redo, reset and focused Enter commit', async () => {
      await reset();
      await render(samplePayloadFrom(RASTER_3), { pagePreviews: { 1: realPreviews[3] || await ev('window.__dummyPng') } });
      // Select R1 and correct its type; ID prefix updates automatically.
      await ev(`document.querySelector('[data-symbol-index="0"]').dispatchEvent(new MouseEvent('click',{bubbles:true}))`);
      assert.equal(await ev('document.querySelector("[data-raster-edit-field=kind]").value'), 'R');
      assert.equal(await ev('document.querySelector("[data-raster-editor] input[readonly]").value'), 'R1');
      await setField('[data-raster-edit-field="kind"]', 'C');
      assert.equal(await ev('document.querySelector("[data-raster-editor] input[readonly]").value'), 'C1');
      assert.equal(await ev('document.querySelectorAll("[data-raster-edit-field=pin]").length'), 2);
      assert.equal(await ev('document.querySelector(\'[data-raster-edit-field="pin"][data-raster-pin-index="0"]\').value'), 'n0');
      assert.equal(await ev('document.querySelector(\'[data-raster-edit-field="pin"][data-raster-pin-index="1"]\').value'), '');
      assert.match(await text('[data-label-symbol="0"]'), /^C1$/);
      assert.match(await text('[data-raster-component-select] option'), /C1 · Capacitor · 0\.89/);
      assert.match(await text('[data-raster-details]'), /Detected class\s*resistor/);
      assert.equal(await text('[data-raster-dirty-badge]'), 'Unsaved local draft');
      assert.equal(await ev('RasterReview.hasUnsavedRasterDrafts()'), true);
      assert.equal(await ev('document.querySelector("[data-raster-undo]").disabled'), false);
      // Undo and redo restore the previous component kind/ID and pins.
      await ev(`document.querySelector('[data-raster-undo]').click()`);
      assert.equal(await ev('document.querySelector("[data-raster-editor] input[readonly]").value'), 'R1');
      assert.equal(await ev('document.querySelector("[data-raster-edit-field=pin]").getAttribute("aria-label")'), 'Terminal A net for R1');
      assert.equal(await text('[data-raster-dirty-badge]'), 'No local edits');
      assert.equal(await ev('document.querySelector("[data-raster-redo]").disabled'), false);
      await ev(`document.querySelector('[data-raster-redo]').click()`);
      assert.equal(await ev('document.querySelector("[data-raster-editor] input[readonly]").value'), 'C1');
      // Reset is confirmed; cancel keeps edits, confirm restores the detected draft.
      await ev(`window.__confirmResult=false; document.querySelector('[data-raster-reset]').click()`);
      assert.equal(await ev('document.querySelector("[data-raster-editor] input[readonly]").value'), 'C1');
      assert.equal((await ev('window.__confirmCalls')).length, 1);
      await ev(`window.__confirmResult=true; document.querySelector('[data-raster-reset]').click()`);
      assert.equal(await ev('document.querySelector("[data-raster-editor] input[readonly]").value'), 'R1');
      assert.equal(await ev('RasterReview.hasUnsavedRasterDrafts()'), false);
      assert.equal(await ev('document.querySelector("[data-raster-undo]").disabled'), true);
      assert.equal(await ev('document.querySelector("[data-raster-redo]").disabled'), true);
      // Value edit with Enter stays focused after the local draft rerender.
      await setField('[data-raster-component-select]', '1');
      await ev(`(()=>{const input=document.querySelector('[data-raster-edit-field="value"]');input.focus();input.value='4.7k';input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));return true})()`);
      assert.equal(await ev('document.activeElement && document.activeElement.getAttribute("data-raster-edit-field")'), 'value');
      assert.equal(await ev('document.activeElement.value'), '4.7k');
      // Pin names validate visibly; changing type again creates a unique C id when needed.
      await setField('[data-raster-component-select]', '3');
      assert.equal(await ev('document.querySelectorAll("[data-raster-edit-field=pin]").length'), 2);
      await setField('[data-raster-edit-field="value"]', 'DGEN');
      await setField('[data-raster-edit-field="pin"][data-raster-pin-index="0"]', 'bad net');
      assert.equal(await ev('document.querySelector("[data-raster-edit-field=pin]").getAttribute("aria-invalid")'), 'true');
      assert.match(await text('.raster-edit-invalid'), /letters, digits or underscores/);
      await setField('[data-raster-edit-field="pin"][data-raster-pin-index="0"]', '0');
      await setField('[data-raster-edit-field="pin"][data-raster-pin-index="1"]', 'out');
      assert.equal(await ev('document.querySelector(".raster-edit-pin input[aria-invalid=true]")'), null);
      // Unsaved warning fires on beforeunload and on leaving the review.
      const unloadPrevented = await ev(`(()=>{const event=new Event('beforeunload',{cancelable:true});window.dispatchEvent(event);return event.defaultPrevented})()`);
      assert.equal(unloadPrevented, true);
      const confirmCountBefore = (await ev('window.__confirmCalls')).length;
      await ev(`window.__confirmResult=false; document.querySelector("main > button.text").click()`);
      const confirmCalls = await ev('window.__confirmCalls');
      assert.equal(confirmCalls.length, confirmCountBefore + 1);
      assert.match(confirmCalls[confirmCalls.length - 1], /unsaved local raster draft/i);
      assert.equal(await ev('typeof imported !== "undefined" && imported !== null'), true);
      await browser.screenshot('raster-3-editor-1365.png');
      await browser.setViewport(390, 900);
      await sleep(150);
      await ev(`document.querySelector('.raster-inspect-panel').scrollIntoView({block:'start'}); true`);
      await sleep(80);
      await browser.screenshot('raster-3-editor-390.png');
      await browser.setViewport(1365, 900);
      await sleep(120);
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser: corrected draft uses real resolve API honestly with retry, cancel and stale guard', async () => {
      await reset();
      const crop = clone(RASTER_3.incomplete_figures[0].crop);
      const source = clone(RASTER_3.incomplete_figures[0].graph.source);
      const bboxV = [215, 690, 245, 730], bboxR = [285, 690, 315, 730];
      const compact = {
        page: 1, figure: 'Compact figure', title: 'Compact raster review', status: 'incomplete',
        staff_only: true, review_only: true, auto_grade: false, draft_emitted: false,
        reason: 'Detected contacts need manual verification.',
        warnings: [], graph_issues: [],
        crop,
        symbols: [
          { id: 'V1', class: 'voltage_source', box: [0.1, 0.1, 0.2, 0.2], score: 0.91, page_bbox: bboxV },
          { id: 'R1', class: 'resistor', box: [0.5, 0.1, 0.6, 0.2], score: 0.87, page_bbox: bboxR },
        ],
        wiring: { segments: [], junctions: [], contacts: [], warnings: [] },
        graph: {
          schema: 'scopesense.circuit_graph/1', page: 1, source,
          figure: { id: 'page-1-raster-1', bbox: crop.bbox_points },
          components: [
            { id: 'V1', kind: 'V', type: 'voltage_source', value: '?', bbox: bboxV, pins: [], confidence: 0.91, evidence: [], partial_contacts: true, orientation_uncertain: true },
            { id: 'R1', kind: 'R', type: 'resistor', value: '?', bbox: bboxR, pins: [], confidence: 0.87, evidence: [], partial_contacts: true, orientation_uncertain: true },
          ],
          wires: [], junctions: [], labels: [], ports: [], nets: [], unknowns: [], warnings: [], graph_issues: [],
        },
      };
      const payload = samplePayloadFrom(RASTER_3, { figures: [compact], name: 'compact.pdf' });
      await render(payload, { pagePreviews: { 1: await ev('window.__dummyPng') } });
      assert.equal(await ev('document.querySelectorAll(".raster-review [data-symbol-index]").length'), 2);
      // Complete the two components through the editor fields.
      await setField('[data-raster-component-select]', '0');
      await setField('[data-raster-edit-field="value"]', '5');
      await setField('[data-raster-edit-field="pin"][data-raster-pin-index="0"]', 'in');
      await setField('[data-raster-edit-field="pin"][data-raster-pin-index="1"]', '0');
      await setField('[data-raster-component-select]', '1');
      await setField('[data-raster-edit-field="value"]', '1k');
      await setField('[data-raster-edit-field="pin"][data-raster-pin-index="0"]', 'in');
      await setField('[data-raster-edit-field="pin"][data-raster-pin-index="1"]', 'out');
      assert.equal(await ev('document.querySelector("[data-raster-check-field=source]").value'), 'V1');
      await setField('[data-raster-check-field="output"]', 'out');
      await queue([{ response: { ok: true, check: false, missing: [], warnings: ['Wiring note from backend'], simulation: { dc: 2.5, vpp: 1.25, gain: 6.02, phase: 180 } } }]);
      await ev(`document.querySelector('[data-raster-check]').click()`);
      await sleep(50);
      const checkCalls = (await calls()).filter(call => call.route === 'studio/resolve');
      assert.equal(checkCalls.length, 1);
      assert.equal(checkCalls[0].body.recheck, true);
      assert.equal(checkCalls[0].body.input.netlist, 'V1 in 0 5\nR1 in out 1k');
      assert.deepEqual(checkCalls[0].body.input.config, { source: 'V1', output: 'out', frequency: '1000', amplitude: '1', waveform: 'sine' });
      const resultText = await text('[data-raster-check-result]');
      assert.match(resultText, /Local draft check: simulated by ngspice/);
      assert.match(resultText, /Draft only — not saved or approved/);
      assert.match(resultText, /auto-grading remains unavailable/);
      assert.match(resultText, /simulation does not verify the wiring/);
      assert.match(resultText, /Wiring note from backend/);
      assert.match(resultText, /2\.5/);
      assert.equal(await ev('document.querySelectorAll(".raster-check-ok").length'), 1);
      assert.equal((await calls()).some(call => call.route === 'studio/save' || call.route === 'assignments/create'), false);
      // Draft change invalidates the previous result instead of leaving stale success on screen.
      await setField('[data-raster-edit-field="value"]', '2k');
      assert.match(await text('[data-raster-check-result]'), /Draft changed since the last local check/);
      assert.equal(await ev('document.querySelectorAll(".raster-check-ok").length'), 0);
      // Cancel a deferred check and ignore its late response.
      await deferred(true);
      await ev(`document.querySelector('[data-raster-check]').click()`);
      await sleep(30);
      assert.match(await text('[data-raster-check-result]'), /Checking the local draft/);
      assert.equal(await ev('document.querySelectorAll("[data-raster-check-result] [data-raster-check-cancel]").length'), 1);
      await ev(`document.querySelector('[data-raster-check-cancel]').click()`);
      assert.match(await text('[data-raster-check-result]'), /Local check cancelled/);
      await ev(`window.__resolveDeferred(0,{ok:true,simulation:{dc:9,vpp:9,gain:9,phase:9},warnings:[]}); true`);
      await sleep(50);
      assert.match(await text('[data-raster-check-result]'), /Local check cancelled/);
      assert.equal(await ev('document.querySelectorAll(".raster-check-ok").length'), 0);
      await deferred(false);
      // Backend error exposes Retry without losing draft edits.
      await queue([{ error: 'Backend rejected <b>rows</b>' }]);
      await ev(`document.querySelector('[data-raster-check]').click()`);
      await sleep(40);
      const errorText = await text('[data-raster-check-result]');
      assert.match(errorText, /Local draft check failed/);
      assert.match(errorText, /Backend rejected <b>rows<\/b>/);
      assert.equal(await ev('document.querySelector("[data-raster-check-result]").innerHTML.includes("<b>rows</b>")'), false);
      assert.equal(await ev('document.querySelector("[data-raster-edit-field=value]").value'), '2k');
      // Missing/negative backend result is shown honestly without a simulation success state.
      await queue([{ response: { ok: false, missing: ['R1'], warnings: ['Value missing'] } }]);
      await ev(`document.querySelector('[data-raster-check-result] [data-raster-check]').click()`);
      await sleep(40);
      const missingText = await text('[data-raster-check-result]');
      assert.match(missingText, /Backend still needs values/);
      assert.match(missingText, /Not simulated/);
      assert.equal(await ev('document.querySelectorAll(".raster-check-ok").length'), 0);
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser: invalid local draft check stays honest and does not call backend', async () => {
      await reset();
      await render(samplePayloadFrom(RASTER_3));
      await ev(`document.querySelector('[data-raster-check]').click()`);
      const result = await text('[data-raster-check-result]');
      assert.match(result, /Check the local draft first/);
      assert.match(result, /assign a net or 0/);
      assert.match(result, /enter a value/);
      assert.match(result, /voltage source/);
      assert.equal((await calls()).filter(call => call.route === 'studio/resolve').length, 0);
      assert.doesNotMatch(result, /simulated by ngspice/i);
      assert.deepEqual(await errors(), []);
    });
  };
}

async function main() {
  await unitTests();
  await test('integration: isolated SQLite + localhost server serves real PDF previews and resolve endpoint', async () => {
    await integrationTest();
  });
  if (integrationSkipped) console.log(`SKIP integration - ${integrationSkipped}`);
  const browser = findBrowser();
  if (!browser || typeof WebSocket !== 'function' || typeof fetch !== 'function') {
    console.log('SKIP browser checks - no local Chrome/Edge or Node WebSocket/fetch');
    return;
  }
  const tmpRoot = path.join(ROOT, 'tmp');
  fs.mkdirSync(tmpRoot, { recursive: true });
  const dir = fs.mkdtempSync(path.join(tmpRoot, 'night-raster-test-'));
  let session = null;
  try {
    const harness = buildHarness(dir);
    session = await launchBrowser(dir, harness);
    if (!session) {
      console.log('SKIP browser checks - browser did not start');
      return;
    }
    await browserTests(session)();
  } finally {
    if (session) await session.cleanup();
    if (!process.env.NIGHT_RASTER_KEEP_TMP) fs.rmSync(dir, { recursive: true, force: true });
  }
}

main().catch(error => {
  failed++;
  failures.push({ name: 'runner', error });
  console.error(error);
}).finally(() => {
  console.log(`\n${passed} passed, ${failed} failed${integrationSkipped ? `, integration skipped: ${integrationSkipped}` : ''}`);
  if (failed) {
    for (const failure of failures) console.error(`- ${failure.name}`);
    process.exitCode = 1;
  }
});

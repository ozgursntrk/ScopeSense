'use strict';

/*
 * Offline checks for the instructor handout review UI.
 * Uses only Node built-ins, a small mocked DOM context for pure helpers, and
 * the installed local Chrome/Edge (over CDP, file://) when available.
 * No npm packages, no downloads, no shared server, no external uploads.
 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { spawn } = require('node:child_process');
const { pathToFileURL } = require('node:url');

const ROOT = path.resolve(__dirname, '..');
const IMPORT_PATH = path.join(ROOT, 'lab', 'static', 'import.js');
const APP_PATH = path.join(ROOT, 'lab', 'static', 'app.js');
const CSS_PATH = path.join(ROOT, 'lab', 'static', 'style.css');
const TMP_ROOT = path.join(ROOT, 'tmp');
const SHOTS_DIR = path.join(TMP_ROOT, 'night-review-shots');
const IMPORT_JS = fs.readFileSync(IMPORT_PATH, 'utf8');
const APP_JS = fs.readFileSync(APP_PATH, 'utf8');
const STYLE_CSS = fs.readFileSync(CSS_PATH, 'utf8');

let passed = 0;
let failed = 0;
let browserSkipped = '';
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
    console.error(`FAIL - ${name}\n  ${error && error.stack ? error.stack.split('\n').slice(0, 5).join('\n  ') : error}`);
  }
}

/* ------------------------------------------------------------------ */
/* Node-only mocked tests                                              */
/* ------------------------------------------------------------------ */

function loadImportContext() {
  const context = {
    console,
    setTimeout,
    clearTimeout,
    Promise,
    WeakMap,
    Map,
    Set,
    structuredClone,
    sessionStorage: {
      _data: new Map(),
      getItem(key) { return this._data.has(key) ? this._data.get(key) : null; },
      setItem(key, value) { this._data.set(key, String(value)); },
      removeItem(key) { this._data.delete(key); },
      clear() { this._data.clear(); },
    },
    window: { scrollX: 0, scrollY: 0, scrollTo() {}, matchMedia() { return { matches: false }; } },
    document: {
      activeElement: null,
      getElementById() { return null; },
      querySelector() { return null; },
      querySelectorAll() { return []; },
      createElement() { return { style: {}, setAttribute() {}, append() {}, remove() {}, addEventListener() {} }; },
      addEventListener() {},
      body: { append() {} },
    },
  };
  vm.createContext(context);
  const prelude = `
    var user={name:'Instructor',staff:true,token:'test'};
    function $(id){return null}
    function val(id){return ''}
    function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
    function field(label,id,v='',type='text',extra=''){return '<label>'+esc(label)+'<input id="'+id+'" type="'+type+'" value="'+esc(v)+'" '+extra+'></label>'}
    function fmt(n){return n==null?'—':Number(n.toPrecision(5)).toString()}
    function tiles(obj,keys=Object.keys(obj)){return '<div class="quad">'+keys.map(k=>'<div class="tile">'+esc(k)+'</div>').join('')+'</div>'}
    function section(title,body){return '<div class="card"><h2>'+title+'</h2>'+body+'</div>'}
    function list(arr){return '<ol>'+arr.map(v=>'<li>'+esc(v)+'</li>').join('')+'</ol>'}
    function toast(){}
    function home(){}
    function studio(){}
    function openAssignment(){return Promise.resolve()}
    function enlargeCircuit(){}
    function eeSummaryHtml(){return ''}
    function simulate(){}
    function formData(file,extras={}){const f=new FormData();f.append('file',file);for(const k in extras)f.append(k,extras[k]);return f}
    var setButtonBusy=function(button,busy){if(!button)return;button.disabled=!!busy;button.dataset=button.dataset||{};};
    function inlineLoadingHtml(message){return '<div class="inline-loading">'+esc(message)+'</div>'}
  `;
  vm.runInContext(prelude + '\n' + IMPORT_JS, context, { filename: 'import.js' });
  return context;
}

function plain(value) {
  return JSON.parse(JSON.stringify(value));
}

function sampleCircuit(overrides = {}) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 220 140" width="220" height="140">
    <g data-element="R1" data-kind="R" data-nodes="vin out"><path d="M10 20 L70 20" fill="none" stroke="#132f40" stroke-width="2"/></g>
    <g data-element="R2" data-kind="R" data-nodes="out 0"><path d="M70 45 L130 45" fill="none" stroke="#132f40" stroke-width="2"/></g>
    <g data-element="E1" data-kind="E" data-nodes="out 0 0 vin"><path d="M130 80 L190 80" fill="none" stroke="#132f40" stroke-width="2"/></g>
    <g class="graph-issue graph-issue-component" data-component="R2"><path d="M70 45 L130 45" fill="none" stroke="#e0a400" stroke-width="1.4"/></g>
    <g class="graph-issue graph-issue-point" data-issue-kind="inferred_crossing"><circle cx="100" cy="45" r="8" fill="none" stroke="#e0a400"/></g>
  </svg>`;
  const optimized = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 260 140" width="260" height="140">
    <g data-element="R1" data-kind="R" data-nodes="vin out"><path d="M20 30 L80 30" fill="none" stroke="#132f40" stroke-width="2"/></g>
    <g data-element="R2" data-kind="R" data-nodes="out 0"><path d="M80 60 L140 60" fill="none" stroke="#132f40" stroke-width="2"/></g>
    <g data-element="E1" data-kind="E" data-nodes="out 0 0 vin"><path d="M140 90 L200 90" fill="none" stroke="#132f40" stroke-width="2"/></g>
  </svg>`;
  const netlist = 'V1 vin 0 0\nR1 vin out 1k\nR2 out 0 ?\nE1 out 0 0 vin 100k';
  const graph = {
    components: [
      { id: 'R1', kind: 'R', pins: [{ net: 'vin' }, { net: 'out' }] },
      { id: 'R2', kind: 'R', pins: [{ net: 'out' }, { net: '0' }] },
      { id: 'E1', kind: 'E', pins: [{ net: 'out' }, { net: '0' }, { net: '0' }, { net: 'vin' }] },
    ],
    unknowns: [{ kind: 'missing_value', message: 'R2 has no printed value; enter it during review.', component: 'R2' }],
    junctions: [{ kind: 'inferred-crossing', point: [100, 45] }],
    warnings: ['Check feedback polarity.'],
  };
  return {
    title: 'Common emitter',
    figure: 'Figure 1',
    page: 1,
    netlist,
    config: { source: 'V1', output: 'out', frequency: 1000, amplitude: 1 },
    input: { title: 'Common emitter', figure: 'Figure 1', page: 1, netlist, config: { source: 'V1', output: 'out', frequency: 1000, amplitude: 1 }, graph },
    graph,
    graph_issues: [
      { kind: 'missing_value', message: 'R2 has no printed value; enter it during review.', component: 'R2' },
      { kind: 'inferred_crossing', message: 'Bare wire crossing was inferred as connected; verify the junction dot.', components: ['R1', 'E1'], points: [[100, 45]] },
      { kind: 'warning', message: 'Check feedback polarity.' },
    ],
    views: { reconstructed: svg, optimized },
    svg,
    missing: ['R2'],
    choices: {},
    values: {},
    readings: [{ label: 'Output swing', metric: 'vpp' }],
    questions: [],
    warnings: ['Check feedback polarity.'],
    saved: false,
    ok: false,
    check: true,
    simulation: null,
    ...overrides,
  };
}

function samplePayload(circuits, overrides = {}) {
  return {
    method: 'Local handout',
    name: 'lab.pdf',
    elapsed: 1.2,
    cached: false,
    warnings: [],
    steps: [{ page: 1, title: 'Section 1', circuit: 1 }],
    pages: ['page one'],
    source: 'source text',
    importKey: 'imp-test',
    labTitle: 'Imported lab',
    circuits,
    ...overrides,
  };
}

function unitTests() {
  return (async () => {
    await test('unit: pin mapping matches SPICE node order including op-amp E pins', () => {
      const ctx = loadImportContext();
      const labels = plain(vm.runInContext("pinLabels('E',4)", ctx));
      assert.deepEqual(labels, ['Output', 'Reference', 'Non-inverting (+)', 'Inverting (−)']);
      assert.deepEqual(plain(vm.runInContext("pinFieldIndexes('E',4)", ctx)), [1, 2, 3, 4]);
      assert.deepEqual(plain(vm.runInContext("pinLabels('Q',3)", ctx)), ['Collector', 'Base', 'Emitter']);
      assert.deepEqual(plain(vm.runInContext("pinLabels('M',4)", ctx)), ['Drain', 'Gate', 'Source', 'Body']);
      assert.deepEqual(plain(vm.runInContext("pinLabels('R',2)", ctx)), ['Terminal A', 'Terminal B']);
    });

    await test('unit: pin edits preserve value tokens, other rows, comments and edited wires', () => {
      const ctx = loadImportContext();
      const netlist = 'V1 vin 0 0\nR1 vin out 2.2k\nE1 out 0 0 vin 100k\nR2 out 0 ?\n* comment R1 keep';
      ctx.__netlist = netlist;
      const out = plain(vm.runInContext("applyPinEditsToNetlist(__netlist,'E1','E',['n_out','0','fb','vin'])", ctx));
      assert.equal(out.ok, true);
      assert.equal(out.line, 'E1 n_out 0 fb vin 100k');
      assert.match(out.netlist, /^V1 vin 0 0\nR1 vin out 2\.2k\nE1 n_out 0 fb vin 100k\nR2 out 0 \?\n\* comment R1 keep$/);
      const bad = plain(vm.runInContext("applyPinEditsToNetlist(__netlist,'E1','E',['bad node','0','fb','vin'])", ctx));
      assert.equal(bad.ok, false);
      assert.match(bad.error, /letters, digits or underscores/);
      const missing = plain(vm.runInContext("applyPinEditsToNetlist(__netlist,'R9','R',['a','b'])", ctx));
      assert.equal(missing.ok, false);
      assert.match(missing.error, /not found/);
      const crlf = plain(vm.runInContext("applyPinEditsToNetlist('R1 a b 1k\\r\\nR2 b 0 2k\\r\\n','R1','R',['x','y'])", ctx));
      assert.equal(crlf.ok, true);
      assert.equal(crlf.netlist, 'R1 x y 1k\r\nR2 b 0 2k\r\n');
    });

    await test('unit: netlist component parsing and issue normalization handle odd payloads', () => {
      const ctx = loadImportContext();
      ctx.__net = 'R1 a b 1k\nQ1 c b e QNPN\nE1 out 0 plus minus 100k\n* note\n.MODEL';
      const parsed = plain(vm.runInContext('parseNetlistComponents(__net)', ctx));
      assert.deepEqual(parsed.map(row => [row.name, row.kind, row.nodes.length, row.value]), [
        ['R1', 'R', 2, '1k'], ['Q1', 'Q', 3, 'QNPN'], ['E1', 'E', 4, '100k'],
      ]);
      ctx.__d = {
        graph_issues: [
          '<b>raw text</b>',
          null,
          { kind: 'low_confidence_wire', message: ' Wire <trace> ', components: ['R1', 'R1', 'R2'], points: [[1, 2], 'bad'] },
          { message: '  ' },
        ],
      };
      const issues = plain(vm.runInContext('circuitIssues(__d)', ctx));
      assert.equal(issues.length, 2);
      assert.equal(issues[0].kind, 'review');
      assert.equal(issues[0].message, '<b>raw text</b>');
      assert.deepEqual(plain(issues[1].components), ['R1', 'R2']);
      assert.equal(issues[1].component, 'R1');
      assert.deepEqual(plain(issues[1].points), [[1, 2]]);
      ctx.__legacy = {
        graph: {
          unknowns: [{ kind: 'missing_value', message: 'R1 missing', component: 'R1' }],
          junctions: [{ kind: 'inferred-crossing', point: [4, 5] }, { verified: false, message: 'Unverified dot' }],
          warnings: ['Legacy note', ''],
        },
      };
      const legacy = plain(vm.runInContext('circuitIssues(__legacy)', ctx));
      assert.equal(legacy.length, 4);
      assert.ok(legacy.some(issue => issue.kind === 'missing_value' && issue.component === 'R1'));
      assert.ok(legacy.some(issue => issue.kind === 'inferred_crossing'));
      assert.ok(legacy.some(issue => issue.kind === 'unverified_junction'));
    });

    await test('unit: review evidence distinguishes simulated from verified and shows missing graph evidence', () => {
      const ctx = loadImportContext();
      ctx.__graphless = { ok: true, simulation: { dc: 1 }, missing: [] };
      const graphless = plain(vm.runInContext('reviewEvidenceHtml(__graphless)', ctx));
      assert.match(graphless, /missing-evidence/);
      assert.match(graphless, /No graph inspection evidence was supplied/);
      assert.match(graphless, /Simulated locally with ngspice/);
      assert.match(graphless, /does not verify the wiring/);
      assert.doesNotMatch(graphless, /Verified|Passed|confidence \d/i);
      ctx.__warned = { ok: true, simulation: { dc: 1 }, graph_issues: [{ kind: 'warning', message: 'Check feedback' }], missing: [] };
      const warned = plain(vm.runInContext('reviewEvidenceHtml(__warned)', ctx));
      assert.match(warned, /has-issues/);
      assert.match(warned, /reported 1 warning/);
      assert.match(warned, /not proof of an error/);
      ctx.__clean = { ok: true, simulation: { dc: 1 }, graph_issues: [], missing: [] };
      const clean = plain(vm.runInContext('reviewEvidenceHtml(__clean)', ctx));
      assert.match(clean, /no-issues/);
      assert.match(clean, /No warning is not verification/);
      ctx.__notSim = { ok: false, missing: ['R1'], graph_issues: [] };
      const notSim = plain(vm.runInContext('reviewEvidenceHtml(__notSim)', ctx));
      assert.match(notSim, /Not simulated/);
    });

    await test('unit: view availability and fallback stay compatible with graphless drafts', () => {
      const ctx = loadImportContext();
      ctx.__d = { page: 2, views: { reconstructed: '<svg>r</svg>', optimized: '<svg>o</svg>' }, svg: '<svg>s</svg>' };
      assert.deepEqual(plain(vm.runInContext('availableCircuitViews(__d)', ctx)), { original: true, reconstructed: true, optimized: true });
      assert.equal(vm.runInContext("activeCircuitView({...__d,view:'optimized'})", ctx), 'optimized');
      assert.equal(vm.runInContext("currentCircuitSvg({...__d,view:'optimized'})", ctx), '<svg>o</svg>');
      assert.equal(vm.runInContext("activeCircuitView({...__d,view:'original'})", ctx), 'original');
      ctx.__graphless = { svg: '<svg>fallback</svg>', page: null };
      assert.deepEqual(plain(vm.runInContext('availableCircuitViews(__graphless)', ctx)), { original: false, reconstructed: true, optimized: false });
      assert.equal(vm.runInContext('activeCircuitView(__graphless)', ctx), 'reconstructed');
      ctx.__empty = { page: null };
      assert.deepEqual(plain(vm.runInContext('availableCircuitViews(__empty)', ctx)), { original: false, reconstructed: false, optimized: false });
    });

    await test('unit: review card output escapes every payload text label and option', () => {
      const ctx = loadImportContext();
      const malicious = sampleCircuit({
        title: '<img src=x onerror=window.__xss=1>',
        figure: '"><script>window.__xss=2</script>',
        warnings: ['<b>warn</b>'],
        choices: { source: ['V1', '<option selected>evil</option>'], output: ['out', '"><img src=x>'] },
        missing: ['@source', '@output'],
        graph_issues: [{ kind: 'missing_value', message: '<svg onload=window.__xss=3>', component: '<b>R1</b>', components: ['<b>R1</b>', '<i>R2</i>'] }],
      });
      ctx.__payload = samplePayload([malicious]);
      ctx.__malicious = malicious;
      vm.runInContext("imported=__payload; importSource=null;", ctx);
      const html = vm.runInContext('reviewCard(__malicious,0)', ctx);
      assert.doesNotMatch(html, /<img src=x/);
      assert.doesNotMatch(html, /<script>window\.__xss/);
      assert.doesNotMatch(html, /<svg onload=/);
      assert.doesNotMatch(html, /<b>R1<\/b>/);
      assert.doesNotMatch(html, /<i>R2<\/i>/);
      assert.doesNotMatch(html, /<b>warn<\/b>/);
      assert.doesNotMatch(html, /<option selected>evil<\/option>/);
      assert.match(html, /&lt;img src=x onerror=/);
      assert.match(html, /&lt;script&gt;window\.__xss=2/);
      assert.match(html, /&lt;svg onload=/);
      assert.match(html, /&lt;b&gt;R1&lt;\/b&gt;/);
      assert.match(html, /&lt;b&gt;warn&lt;\/b&gt;/);
      assert.match(html, /value="&lt;option selected&gt;evil&lt;\/option&gt;"/);
      assert.match(html, /Review warnings \(1\)/);
      assert.match(html, /No component linked|&lt;b&gt;R1/);
    });

    await test('unit: status and modal templates escape errors and expose retry/cancel controls', () => {
      const ctx = loadImportContext();
      const errorHtml = plain(vm.runInContext("statusHtml(2,{type:'error',title:'<b>Failed</b>',message:'<img src=x onerror=alert(1)>'})", ctx));
      assert.match(errorHtml, /&lt;b&gt;Failed&lt;\/b&gt;/);
      assert.match(errorHtml, /&lt;img src=x onerror=alert\(1\)&gt;/);
      assert.doesNotMatch(errorHtml, /<b>Failed<\/b>|<img src=x/);
      assert.match(errorHtml, /role="alert"/);
      assert.match(errorHtml, /retryResolve\(2\)/);
      assert.match(errorHtml, /dismissResolveStatus\(2\)/);
      const loadingHtml = plain(vm.runInContext("statusHtml(1,{type:'loading',message:'Rechecking <x>'})", ctx));
      assert.match(loadingHtml, /cancelResolve\(1\)/);
      assert.match(loadingHtml, /Rechecking &lt;x&gt;/);
      const modalError = plain(vm.runInContext("modalStatusHtml({type:'error',title:'<x>',message:'bad <script>'})", ctx));
      assert.match(modalError, /&lt;script&gt;/);
      assert.doesNotMatch(modalError, /<script>/);
      assert.match(modalError, /data-modal-retry/);
      const modalLoading = plain(vm.runInContext("modalStatusHtml({type:'loading',message:'pin'})", ctx));
      assert.match(modalLoading, /data-modal-cancel/);
    });

    await test('unit: original PDF missing evidence includes an accessible local file picker', () => {
      const ctx = loadImportContext();
      ctx.__payload = samplePayload([sampleCircuit()]);
      vm.runInContext("imported=__payload; importSource=null;", ctx);
      const missing = plain(vm.runInContext('originalMissingHtml(0,{message:"Select <same> PDF"})', ctx));
      assert.match(missing, /Choose the same PDF/);
      assert.match(missing, /type="file"/);
      assert.match(missing, /Select &lt;same&gt; PDF/);
      assert.doesNotMatch(missing, /<same>/);
      const loading = plain(vm.runInContext('originalLoadingHtml(0,2)', ctx));
      assert.match(loading, /cancelOriginalPreview\(0\)/);
      const image = plain(vm.runInContext('originalImageHtml(2,"QUJD")', ctx));
      assert.match(image, /data:image\/png;base64,QUJD/);
      assert.match(image, /alt="Original handout page 2"/);
    });
  })();
}

/* ------------------------------------------------------------------ */
/* Real local browser checks (Chrome/Edge over CDP, file:// harness)   */
/* ------------------------------------------------------------------ */

function findBrowser() {
  const candidates = [
    process.env.CHROME_PATH,
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ].filter(Boolean);
  return candidates.find(candidate => fs.existsSync(candidate)) || '';
}

function buildHarness(dir) {
  const html = `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ScopeSense review test</title><style>${STYLE_CSS}</style></head>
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
 window.confirm=()=>true;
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
window.__renderPass=function(payload,options){
 options=options||{};
 window.__setupApiMock();
 importToken=0;
 imported=payload;
 imported.pagePreviews=options.pagePreviews||{};
 importSource=options.sourceName?new File(['%PDF-1.4 test'],options.sourceName,{type:'application/pdf'}):null;
 reviewSession++;
 showImport();
 return true;
};
window.__closeDialogs=function(){document.querySelectorAll('dialog').forEach(dialog=>{try{dialog.close()}catch(_){}});};
</script>
<script>${IMPORT_JS}</script>
</body></html>`;
  const harness = path.join(dir, 'harness.html');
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
      if (await evaluate('document.readyState === "complete" && typeof showImport === "function"')) break;
    } catch (_) {}
    await sleep(50);
  }
  await evaluate('document.readyState');
  const setViewport = async (width, height = 900) => {
    await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width <= 560 });
  };
  const screenshot = async name => {
    if (!process.env.NIGHT_REVIEW_SCREENSHOTS) return;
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

function browserTests(browser) {
  const ev = expression => browser.evaluate(expression);
  const render = (payload, options = {}) => ev(`window.__renderPass(${JSON.stringify(payload)},${JSON.stringify(options)})`);
  const queue = items => ev(`window.__queue(${JSON.stringify(items)})`);
  const deferred = flag => ev(`window.__setDeferred(${!!flag})`);
  const calls = () => ev('window.__apiCalls');
  const errors = () => ev('window.__errors');
  const reset = async () => {
    await ev('window.__closeDialogs(); window.__errors.length=0; if(typeof timer!=="undefined")clearTimeout(timer); document.getElementById("toast").textContent=""; document.getElementById("busy").hidden=true; window.scrollTo(0,0); true');
    await browser.setViewport(1365, 900);
  };
  const click = selector => ev(`(()=>{const el=document.querySelector(${JSON.stringify(selector)});if(!el)throw Error('Missing '+${JSON.stringify(selector)});el.click();return true})()`);
  const text = selector => ev(`document.querySelector(${JSON.stringify(selector)})?.textContent||''`);

  return async () => {
    await test('browser: payload renders and every dynamic label is escaped without script execution', async () => {
      await reset();
      const bad = sampleCircuit({
        title: '<img src=x onerror="window.__xss=1">',
        figure: '<script>window.__xss=2</script>',
        warnings: ['<b>warn</b>'],
        graph_issues: [{ kind: 'missing_value', message: '<svg onload="window.__xss=3">', component: '<b>R1</b>', components: ['<b>R1</b>'] }],
        values: { R2: '<img src=x onerror="window.__xss=4">' },
      });
      await render(samplePayload([bad], { name: '<img src=x onerror="window.__xss=5">.pdf', warnings: ['<script>window.__xss=6</script>'], steps: [{ page: 1, title: '<i>step</i>', circuit: 1 }] }), { sourceName: 'lab.pdf' });
      assert.equal(await ev('window.__xss'), undefined);
      assert.equal(await ev('document.querySelectorAll("main img[src=x],main script,main svg[onload]").length'), 0);
      const bodyText = await ev('document.querySelector("main").textContent');
      assert.match(bodyText, /<img src=x onerror=/);
      assert.match(bodyText, /<svg onload=/);
      assert.match(bodyText, /<script>window\.__xss=2<\/script>/);
      assert.deepEqual(await errors(), []);
    });

    await test('browser: duplicate component IDs across cards stay isolated when locating and highlighting', async () => {
      await reset();
      const c1 = sampleCircuit({ title: 'Card one' });
      const c2 = sampleCircuit({ title: 'Card two' });
      await render(samplePayload([c1, c2]), { pagePreviews: { 1: 'QUJD' } });
      assert.equal(await ev('document.querySelectorAll("[id]").length - new Set([...document.querySelectorAll("[id]")].map(e=>e.id)).size'), 0);
      // Locate the first issue in card 1 (the second card) and make sure card 0 is untouched.
      await ev(`document.querySelector('#wrap1 .issue-item:first-child .issue-actions button').click(); true`);
      const active = await ev(`[...document.querySelectorAll('.review-component-active')].map(el=>({card:el.closest('.review-wrap')?.dataset.reviewIndex,element:el.dataset.element}))`);
      assert.equal(active.length, 1);
      assert.equal(active[0].card, '1');
      assert.equal(active[0].element, 'R2');
      assert.equal(await ev('document.querySelectorAll("#wrap0 .review-component-active").length'), 0);
      assert.equal(await ev('document.querySelector("#wrap1 .issue-item.is-active")?.dataset.issueIndex'), '0');
      // Card 0 still has its own warning and can switch views independently.
      await ev(`document.querySelector('#wrap0 [data-view="optimized"]').click(); true`);
      assert.equal(await ev('document.querySelector("#circuitView0").dataset.view'), 'optimized');
      assert.equal(await ev('document.querySelector("#circuitView1").dataset.view'), 'reconstructed');
      assert.deepEqual(await errors(), []);
    });

    await test('browser: issue Locate switches from Original PDF to a schematic view and marks the component', async () => {
      await reset();
      const c = sampleCircuit({ title: 'View card' });
      await render(samplePayload([c]), { sourceName: 'lab.pdf', pagePreviews: { 1: 'QUJD' } });
      await ev(`document.querySelector('[data-view-for="0"][data-view="original"]').click(); true`);
      assert.equal(await ev('document.querySelector("#circuitView0").dataset.view'), 'original');
      assert.equal(await ev('document.querySelectorAll("#circuitView0 img").length'), 1);
      await ev(`document.querySelector('#wrap0 .issue-item:first-child .issue-actions button').click(); true`);
      assert.equal(await ev('document.querySelector("#circuitView0").dataset.view'), 'reconstructed');
      assert.equal(await ev('document.querySelector("#wrap0 .review-component-active")?.dataset.element'), 'R2');
      const status = await text('#reviewStatus0');
      assert.match(status, /Switched to the reconstructed view/);
      // Switching to Optimized renders the optimized drawing and preserves the view after recheck is covered separately.
      await ev(`document.querySelector('[data-view-for="0"][data-view="optimized"]').click(); true`);
      assert.equal(await ev('document.querySelector("#circuitView0").dataset.view'), 'optimized');
      assert.match(await ev('document.querySelector("#circuitView0").innerHTML'), /viewBox="0 0 260 140"/);
      await ev(`document.querySelector('[data-view-for="0"][data-view="reconstructed"]').click(); true`);
      assert.match(await ev('document.querySelector("#circuitView0").innerHTML'), /viewBox="0 0 220 140"/);
      assert.deepEqual(await errors(), []);
    });

    await test('browser: original PDF missing evidence, preview retry, cache, cancel and stale guard', async () => {
      await reset();
      const c = sampleCircuit({ title: 'Preview card' });
      await render(samplePayload([c]));
      await ev(`document.querySelector('[data-view-for="0"][data-view="original"]').click(); true`);
      assert.match(await text('#circuitView0'), /Original page preview unavailable/);
      assert.equal(await ev('document.querySelectorAll("#circuitView0 input[type=file]").length'), 1);
      assert.equal((await calls()).length, 0);
      // Attach a different local PDF through the file picker handler and force a failing fetch.
      await queue([{ error: 'Preview renderer failed <b>locally</b>' }]);
      await ev(`(()=>{const file=new File(['%PDF'],'<img src=x onerror="window.__xss=9">.pdf',{type:'application/pdf'});attachOriginalFile(0,{files:[file]});return true})()`);
      await sleep(60);
      assert.match(await text('#circuitView0'), /Original page preview failed/);
      assert.match(await text('#circuitView0'), /Preview renderer failed <b>locally<\/b>/);
      assert.match(await text('#circuitView0'), /<img src=x onerror="window\.__xss=9">\.pdf differs from the imported file/);
      assert.equal(await ev('window.__xss'), undefined);
      assert.equal(await ev('document.querySelectorAll("#circuitView0 img").length'), 0);
      // Retry succeeds and caches the page preview.
      await queue([{ response: { preview: 'QUJD' } }]);
      await ev(`document.querySelector('#circuitView0 [onclick*="loadOriginalPreview"]').click(); true`);
      await sleep(50);
      assert.equal(await ev('document.querySelectorAll("#circuitView0 img").length'), 1);
      assert.equal(await ev('imported.pagePreviews[1]'), 'QUJD');
      // Switching away and back uses the cache without another API call.
      const before = (await calls()).length;
      await ev(`document.querySelector('[data-view-for="0"][data-view="reconstructed"]').click(); document.querySelector('[data-view-for="0"][data-view="original"]').click(); true`);
      assert.equal((await calls()).length, before);
      assert.equal(await ev('document.querySelectorAll("#circuitView0 img").length'), 1);
      // Cancel a deferred preview request and make sure a late response is ignored.
      await ev('imported.pagePreviews={}; true');
      await deferred(true);
      await ev('loadOriginalPreview(0,{force:true}); true');
      await sleep(30);
      assert.match(await text('#circuitView0'), /Rendering original page/);
      assert.equal(await ev('document.querySelectorAll("#circuitView0 .review-cancel").length'), 1);
      await ev(`document.querySelector('#circuitView0 .review-cancel').click(); true`);
      assert.match(await text('#circuitView0'), /Preview loading cancelled/);
      await ev(`window.__resolveDeferred(0,{preview:'WFla'}); true`);
      await sleep(50);
      assert.match(await text('#circuitView0'), /Preview loading cancelled/);
      assert.equal(await ev('document.querySelectorAll("#circuitView0 img").length'), 0);
      assert.equal(await ev('imported.pagePreviews[1]'), undefined);
      await deferred(false);
      assert.deepEqual(await errors(), []);
    });

    await test('browser: resolve keeps manual edits, open folds, picked state, view, focus, selection and scroll', async () => {
      await reset();
      const c = sampleCircuit({ title: 'Preserve card' });
      c.missing = ['R2', 'C1'];
      c.netlist = 'V1 vin 0 0\nR1 vin out 1k\nR2 out 0 ?\nC1 out ? ?\nE1 out 0 0 vin 100k';
      await render(samplePayload([c]));
      // Manually edit wiring/drive, open the fold, change include checkbox and view.
      await ev(`(()=>{
        const fold=document.querySelector('#wrap0 details[data-fold="wiring"]'); fold.open=true;
        document.getElementById('wiring0').value='V1 vin 0 0\\nR1 vin out 2.2k\\nR2 out 0 ?\\nC1 out ? ?\\nE1 out 0 0 vin 100k';
        document.getElementById('drive0').value='V9';
        document.getElementById('freq0').value='2500';
        const pick=document.getElementById('pick0'); pick.checked=false; pick.dispatchEvent(new Event('change'));
        document.querySelector('#wrap0 [data-view="optimized"]').click();
        document.getElementById('miss0_0').value='4.7k';
        document.getElementById('miss0_1').value='10u';
        // Make the page tall enough to scroll; focus must not scroll the field.
        document.querySelector('main').style.paddingBottom='1600px';
        const input=document.getElementById('drive0');
        input.focus({preventScroll:true});
        input.setSelectionRange(0,2);
        window.scrollTo(0,180);
        return true;
      })()`);
      await ev('imported.circuits[0].missing=["R2","C1"]; true');
      const scrollBefore = await ev('window.scrollY');
      assert.ok(scrollBefore > 0, 'expected the page to scroll');
      await deferred(true);
      await ev('resolveCard(0,false,false,null); true');
      await sleep(30);
      assert.match(await text('#reviewStatus0'), /Applying values and simulating locally/);
      assert.equal(await ev('document.querySelectorAll("#reviewStatus0 .review-cancel").length'), 1);
      const sent = (await calls())[0].body;
      assert.match(sent.input.netlist, /R1 vin out 2\.2k/);
      assert.equal(sent.input.config.source, 'V9');
      assert.equal(sent.input.config.frequency, '2500');
      assert.deepEqual(sent.values, { R2: '4.7k', C1: '10u' });
      const response = sampleCircuit({
        title: 'Preserve card',
        netlist: sent.input.netlist.replace('R2 out 0 ?', 'R2 out 0 4.7k').replace('C1 out ? ?', 'C1 out 0 10u'),
        config: sent.input.config,
        missing: [],
        ok: true,
        check: false,
        simulation: { dc: 2.1, vpp: 1.2, gain: 4.5, phase: 180 },
        warnings: [],
        graph_issues: [{ kind: 'warning', message: 'Still review feedback.' }],
        views: { reconstructed: c.views.reconstructed, optimized: c.views.optimized },
        svg: c.svg,
        input: { ...c.input, netlist: sent.input.netlist.replace('R2 out 0 ?', 'R2 out 0 4.7k') },
        page: 1,
      });
      await ev(`window.__resolveDeferred(0,${JSON.stringify(response)}); true`);
      await sleep(50);
      await deferred(false);
      assert.equal(await ev('document.querySelector("#circuitView0").dataset.view'), 'optimized');
      assert.equal(await ev('document.querySelector("#wrap0 details[data-fold=wiring]").open'), true);
      assert.equal(await ev('document.getElementById("pick0").checked'), false);
      assert.equal(await ev('document.getElementById("drive0").value'), 'V9');
      assert.equal(await ev('document.getElementById("freq0").value'), '2500');
      assert.equal(await ev('document.getElementById("wiring0").value.includes("R2 out 0 4.7k")'), true);
      assert.equal(await ev('document.activeElement && document.activeElement.id'), 'drive0');
      assert.equal(await ev('document.activeElement.selectionStart'), 0);
      assert.equal(await ev('document.activeElement.selectionEnd'), 2);
      assert.equal(await ev('window.scrollY'), scrollBefore);
      const status = await text('#reviewStatus0');
      assert.match(status, /Simulation does not verify the wiring/);
      assert.doesNotMatch(status, /verified\b/i);
      assert.deepEqual(await errors(), []);
    });

    await test('browser: resolve error keeps edits, retry works, cancel is stale-safe and late errors are ignored', async () => {
      await reset();
      const c = sampleCircuit({ title: 'Recovery card' });
      await render(samplePayload([c]));
      // Missing-value validation error focuses the empty input and keeps other edits.
      const editedWiring = 'V1 vin 0 0\nR1 vin out 5k\nR2 out 0 ?\nE1 out 0 0 vin 100k';
      await ev(`document.getElementById('wiring0').value=${JSON.stringify(editedWiring)}; resolveCard(0,false,false,null); true`);
      await sleep(30);
      assert.match(await text('#reviewStatus0'), /Missing values/);
      assert.equal(await ev('document.activeElement && document.activeElement.id'), 'miss0_0');
      assert.equal(await ev('document.getElementById("wiring0").value'), editedWiring);
      assert.equal(await ev('document.getElementById("miss0_0").getAttribute("aria-invalid")'), 'true');
      // API failure keeps manual inputs and offers Retry.
      await ev(`document.getElementById('miss0_0').value='2k'; true`);
      await queue([{ error: 'ngspice failed <script>bad</script>' }]);
      await click('#wrap0 [data-review-focus="apply"]');
      await sleep(50);
      const errorText = await text('#reviewStatus0');
      assert.match(errorText, /Simulation failed|Local recheck failed/i);
      assert.match(errorText, /ngspice failed <script>bad<\/script>/);
      assert.equal(await ev('document.querySelectorAll("#reviewStatus0 [role=alert], #reviewStatus0 .note.warn").length > 0'), true);
      assert.equal(await ev('document.getElementById("miss0_0").value'), '2k');
      assert.equal(await ev('document.getElementById("wiring0").value'), editedWiring);
      assert.equal(await ev('document.querySelectorAll("#reviewStatus0 [onclick*=\\"retryResolve\\"]").length'), 1);
      // Retry with a successful response.
      const sentInput = (await calls())[0].body.input;
      const okResponse = sampleCircuit({ title: 'Recovery card', netlist: sentInput.netlist.replace('R2 out 0 ?', 'R2 out 0 2k'), missing: [], ok: true, check: false, simulation: { dc: 1, vpp: 1, gain: 0, phase: 0 }, warnings: [], graph_issues: [] });
      await queue([{ response: okResponse }]);
      await ev(`document.querySelector('#reviewStatus0 [onclick*="retryResolve"]').click(); true`);
      await sleep(50);
      assert.match(await text('#reviewStatus0'), /Local check finished|Simulated locally/);
      assert.match(await ev('document.getElementById("wiring0").value'), /R1 vin out 5k/);
      assert.match(await ev('document.getElementById("wiring0").value'), /R2 out 0 2k/);
      // Cancel a deferred recheck; a late resolve must not replace the card.
      await ev(`(()=>{const fold=document.querySelector('#wrap0 details[data-fold="wiring"]');fold.open=true;document.getElementById('wiring0').value='V1 vin 0 0\\nR1 vin out 9k\\nR2 out 0 2k\\nE1 out 0 0 vin 100k';return true})()`);
      await deferred(true);
      await ev(`document.querySelector('#wrap0 [data-review-focus="recheck"]').click(); true`);
      await sleep(30);
      assert.match(await text('#reviewStatus0'), /Rechecking/);
      const hitCancel = await ev(`(()=>{
        const busy=document.getElementById('busy');busy.hidden=false;
        const cancel=document.querySelector('#reviewStatus0 .review-cancel');
        const rect=cancel.getBoundingClientRect();
        const hit=document.elementFromPoint(rect.left+rect.width/2,rect.top+rect.height/2);
        busy.hidden=true;
        return !!hit&&(hit===cancel||cancel.contains(hit));
      })()`);
      assert.equal(hitCancel, true, 'Cancel must remain clickable above the busy overlay');
      await ev(`document.querySelector('#reviewStatus0 .review-cancel').click(); true`);
      assert.match(await text('#reviewStatus0'), /Local check cancelled/);
      const stale = sampleCircuit({ title: 'STALE SHOULD NOT APPEAR', ok: true, missing: [], netlist: 'STALE', check: false, simulation: { dc: 9, vpp: 9, gain: 9, phase: 9 }, graph_issues: [], warnings: [] });
      await ev(`window.__resolveDeferred(0,${JSON.stringify(stale)}); true`);
      await sleep(50);
      assert.equal(await ev('document.querySelector("h2")?.textContent.includes("STALE")'), false);
      assert.match(await ev('document.getElementById("wiring0").value'), /R1 vin out 9k/);
      assert.equal(await ev('document.querySelector("#wrap0 [data-review-focus=recheck]").disabled'), false);
      await deferred(false);
      assert.deepEqual(await errors(), []);
    });

    await test('browser: pin editor fixes E pins on edited wires, preserves values, handles validation and retry', async () => {
      await reset();
      const c = sampleCircuit({ title: 'Pin card', graph_issues: [{ kind: 'inferred_component', message: 'E1 inferred; verify pins.', component: 'E1' }], warnings: [] });
      await render(samplePayload([c]), { pagePreviews: { 1: 'QUJD' } });
      // Manual unsaved wire edit in the card must be used by the pin fix.
      await ev(`(()=>{const fold=document.querySelector('#wrap0 details[data-fold="wiring"]');fold.open=true;document.getElementById('wiring0').value='V1 vin 0 0\\nR1 vin out 2.2k\\nR2 out 0 ?\\nE1 out 0 0 vin 100k';return true})()`);
      await ev(`document.querySelector('#wrap0 [data-focus-key="compare"], #wrap0 [data-review-focus="compare"]').click(); true`);
      await sleep(30);
      assert.equal(await ev('!!document.querySelector("dialog.wire-compare[open]")'), true);
      assert.equal(await ev('document.querySelectorAll(".wire-compare [data-element][role=button][tabindex=\\"0\\"]").length >= 3'), true);
      // Choose E1 from the accessible component selector; E pins have proper SPICE order and labels.
      await ev(`(()=>{const sel=document.querySelector('.wire-compare [data-component-select]');const opts=[...sel.options];const target=opts.find(o=>o.textContent.startsWith('E1'));sel.value=target.value;sel.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
      const labels = await ev('[...document.querySelectorAll(".wire-compare [data-pin-index]")].map(i=>i.getAttribute("aria-label"))');
      assert.deepEqual(labels, ['Output for E1', 'Reference for E1', 'Non-inverting (+) for E1', 'Inverting (−) for E1']);
      const pinValues = await ev('[...document.querySelectorAll(".wire-compare [data-pin-index]")].map(i=>i.value)');
      assert.deepEqual(pinValues, ['out', '0', '0', 'vin']);
      assert.match(await text('.wire-compare .review-pin-value'), /100k/);
      // Invalid node name stays in the modal with a validation message and no API call.
      await ev(`(()=>{const inputs=[...document.querySelectorAll('.wire-compare [data-pin-index]')];inputs[0].value='bad node';document.querySelector('.wire-compare [data-apply-pin]').click();return true})()`);
      await sleep(20);
      assert.match(await text('.wire-compare [data-pin-status]'), /letters, digits or underscores/);
      assert.equal((await calls()).filter(c => c.route === 'studio/resolve').length, 0);
      assert.equal(await ev('!!document.querySelector("dialog.wire-compare[open]")'), true);
      // Valid pin change with API failure keeps modal open, exposes retry, and preserves card textarea edits.
      await ev(`(()=>{const inputs=[...document.querySelectorAll('.wire-compare [data-pin-index]')];inputs[0].value='n_out';inputs[3].value='fb';return true})()`);
      await queue([{ error: 'Simulator rejected the edited row' }]);
      await ev(`document.querySelector('.wire-compare [data-apply-pin]').click(); true`);
      await sleep(50);
      assert.equal(await ev('!!document.querySelector("dialog.wire-compare[open]")'), true);
      assert.match(await text('.wire-compare [data-pin-status]'), /Simulator rejected the edited row/);
      assert.equal(await ev('document.querySelectorAll(".wire-compare [data-modal-retry]").length'), 1);
      assert.match(await ev('document.getElementById("wiring0").value'), /E1 n_out 0 0 fb 100k/);
      assert.match(await ev('document.getElementById("wiring0").value'), /R1 vin out 2\.2k/);
      // Retry uses the current pin values and succeeds; modal closes and focus lands on card status.
      await deferred(true);
      await ev(`document.querySelector('.wire-compare [data-modal-retry]').click(); true`);
      await sleep(30);
      assert.match(await text('.wire-compare [data-pin-status]'), /Applying pin fix/);
      const sent = (await calls()).filter(c => c.route === 'studio/resolve').pop().body;
      assert.match(sent.input.netlist, /E1 n_out 0 0 fb 100k/);
      assert.match(sent.input.netlist, /R1 vin out 2\.2k/);
      const response = sampleCircuit({ title: 'Pin card', netlist: sent.input.netlist.replace('R2 out 0 ?', 'R2 out 0 2k'), config: sent.input.config, missing: [], ok: true, check: false, simulation: { dc: 1, vpp: 1, gain: 0, phase: 0 }, graph_issues: [], warnings: [], input: { ...c.input, netlist: sent.input.netlist.replace('R2 out 0 ?', 'R2 out 0 2k') } });
      await ev(`window.__resolveDeferred(0,${JSON.stringify(response)}); true`);
      await sleep(60);
      await deferred(false);
      assert.equal(await ev('document.querySelector("dialog.wire-compare")?.open || false'), false);
      assert.match(await ev('document.getElementById("wiring0").value'), /E1 n_out 0 0 fb 100k/);
      assert.match(await text('#reviewStatus0'), /Simulation does not verify the wiring/);
      assert.equal(await ev('document.activeElement && document.activeElement.id'), 'reviewStatus0');
      assert.deepEqual(await errors(), []);
    });

    await test('browser: compare modal keyboard selection, preview error retry, cancel and focus restore', async () => {
      await reset();
      const c = sampleCircuit({ title: 'Modal card' });
      await render(samplePayload([c]), { sourceName: 'lab.pdf' });
      await queue([{ error: 'Preview service unavailable' }]);
      // Open via the compare button and focus restoration check.
      await ev(`(()=>{const btn=document.querySelector('#wrap0 [data-review-focus="compare"]');btn.focus();btn.click();return true})()`);
      await sleep(50);
      assert.equal(await ev('!!document.querySelector("dialog.wire-compare[open]")'), true);
      assert.match(await text('.wire-compare .review-handout'), /Preview service unavailable/);
      assert.equal(await ev('document.querySelectorAll(".wire-compare .review-handout [data-retry-preview]").length'), 1);
      // Pin inspection still works while preview failed.
      assert.match(await text('.wire-compare .wire-pin'), /Select a symbol/);
      // Keyboard activation on a symbol opens the editor and focuses the first pin input.
      await ev(`(()=>{const el=document.querySelector('.wire-compare [data-element="R1"]');el.focus();el.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));return true})()`);
      assert.equal(await ev('document.activeElement && document.activeElement.getAttribute("aria-label")'), 'Terminal A for R1');
      assert.equal(await ev('document.querySelector(".wire-compare [data-pin-index]").value'), 'vin');
      // Retry preview succeeds.
      await queue([{ response: { preview: 'QUJD' } }]);
      await ev(`document.querySelector('.wire-compare [data-retry-preview]').click(); true`);
      await sleep(50);
      assert.equal(await ev('document.querySelectorAll(".wire-compare .review-handout img").length'), 1);
      // Zoom toggle works.
      await click('.wire-compare [data-zoom]');
      assert.match(await text('.wire-compare [data-zoom]'), /Fit page/);
      // Close with Escape-like cancel event / close button returns focus to trigger.
      await click('.wire-compare [data-close]');
      await sleep(20);
      assert.equal(await ev('document.querySelectorAll("dialog.wire-compare").length'), 0);
      assert.equal(await ev('document.activeElement && document.activeElement.dataset.reviewFocus'), 'compare');
      // Modal preview cancel during deferred request ignores its late response.
      await ev(`document.querySelector('#wrap0 [data-review-focus="compare"]').click(); true`);
      await sleep(20);
      await ev(`(()=>{const btn=document.querySelector('.wire-compare [data-retry-preview]')||document.querySelector('.wire-compare [data-close]');return true})()`);
      await ev(`document.querySelector('.wire-compare [data-close]').click(); true`);
      await sleep(20);
      await deferred(true);
      await ev(`document.querySelector('#wrap0 [data-review-focus="compare"]').click(); true`);
      // cached preview now exists so clear it to exercise loading/cancel
      await sleep(20);
      await ev(`imported.pagePreviews={}; document.querySelector('.wire-compare [data-close]').click(); true`);
      await ev(`document.querySelector('#wrap0 [data-review-focus="compare"]').click(); true`);
      await sleep(30);
      assert.match(await text('.wire-compare .review-handout'), /Rendering original page/);
      await ev(`document.querySelector('.wire-compare .review-handout .review-cancel').click(); true`);
      assert.match(await text('.wire-compare .review-handout'), /Preview loading cancelled/);
      await ev(`window.__resolveDeferred(0,{preview:'WFla'}); true`);
      await sleep(50);
      assert.match(await text('.wire-compare .review-handout'), /Preview loading cancelled/);
      assert.equal(await ev('document.querySelectorAll(".wire-compare .review-handout img").length'), 0);
      await ev(`document.querySelector('.wire-compare [data-close]').click(); true`);
      await deferred(false);
      assert.deepEqual(await errors(), []);
    });

    await test('browser: graphless cards keep warnings, missing evidence and pin inspection functional', async () => {
      await reset();
      const graphless = {
        title: 'Graphless section', figure: 'Fig G', page: null,
        netlist: 'V1 in 0 0\nR1 in out 3.3k\nR2 out 0 1k',
        config: { source: 'V1', output: 'out', frequency: 1000, amplitude: 1 },
        input: { title: 'Graphless section', figure: 'Fig G', netlist: 'V1 in 0 0\nR1 in out 3.3k\nR2 out 0 1k', config: { source: 'V1', output: 'out', frequency: 1000, amplitude: 1 } },
        missing: [], values: {}, choices: {}, readings: [], questions: [],
        warnings: ['Check single-ended wires at n1.'], wiring_issues: ['Check single-ended wires at n1.'],
        ok: true, check: true, simulation: { dc: 1, vpp: 2, gain: 3, phase: 4 },
      };
      await render(samplePayload([graphless]));
      assert.match(await text('#wrap0 .review-evidence'), /No graph inspection evidence was supplied/);
      assert.match(await text('#wrap0 .review-warnings'), /Check single-ended wires/);
      assert.equal(await ev('document.querySelectorAll("#wrap0 .view-toggle button:not(:disabled)").length'), 0);
      assert.equal(await ev('document.querySelectorAll("#wrap0 [data-review-focus=compare]").length'), 1);
      await ev(`document.querySelector('#wrap0 [data-review-focus="compare"]').click(); true`);
      await sleep(20);
      assert.equal(await ev('!!document.querySelector("dialog.wire-compare[open]")'), true);
      assert.match(await text('.wire-compare .wire-schematic'), /No schematic drawing supplied/);
      await ev(`(()=>{const sel=document.querySelector('.wire-compare [data-component-select]');sel.value='1';sel.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
      const vals = await ev('[...document.querySelectorAll(".wire-compare [data-pin-index]")].map(i=>i.value)');
      assert.deepEqual(vals, ['in', 'out']);
      await ev(`document.querySelector('.wire-compare [data-close]').click(); true`);
      // Netlist edit/recheck works without a graph.
      await ev(`(()=>{const fold=document.querySelector('#wrap0 details[data-fold="wiring"]');fold.open=true;document.getElementById('wiring0').value='V1 in 0 0\\nR1 in out 4.7k\\nR2 out 0 1k';return true})()`);
      const okRes = { ...graphless, netlist: 'V1 in 0 0\nR1 in out 4.7k\nR2 out 0 1k', input: { ...graphless.input, netlist: 'V1 in 0 0\nR1 in out 4.7k\nR2 out 0 1k' } };
      await queue([{ response: okRes }]);
      await ev(`document.querySelector('#wrap0 [data-review-focus="recheck"]').click(); true`);
      await sleep(40);
      assert.match(await text('#reviewStatus0'), /Simulation does not verify the wiring/);
      assert.match(await ev('document.getElementById("wiring0").value'), /R1 in out 4\.7k/);
      assert.deepEqual(await errors(), []);
    });

    await test('browser: reorder and separate-draft rerender keep typed values, title, checkbox and scroll', async () => {
      await reset();
      const a = sampleCircuit({ title: 'Alpha', ok: true, simulation: { dc: 1, vpp: 1, gain: 1, phase: 0 } });
      const b = sampleCircuit({ title: 'Beta', ok: true, simulation: { dc: 1, vpp: 1, gain: 1, phase: 0 }, netlist: 'V1 vin 0 0\nR1 vin out 1k\nR2 out 0 ?\nE1 out 0 0 vin 100k', input: { ...sampleCircuit().input } });
      b.title = 'Beta';
      await render(samplePayload([a, b], { name: 'Reorder.pdf' }));
      await ev(`(()=>{
        document.getElementById('importLabTitle').value='My preserved lab'; document.getElementById('importLabTitle').dispatchEvent(new Event('input',{bubbles:true}));
        const fold=document.querySelector('#wrap0 details[data-fold="wiring"]');fold.open=true;
        document.getElementById('wiring0').value='EDITED ALPHA WIRE';
        document.getElementById('drive0').value='V7';
        document.getElementById('miss0_0').value='8.8k';
        const pick=document.getElementById('pick0');pick.checked=false;pick.dispatchEvent(new Event('change'));
        document.querySelector('main').style.paddingBottom='1200px';window.scrollTo(0,120);
        return true;
      })()`);
      const scrollBefore = await ev('window.scrollY');
      // Move section 1 (Beta) up, so the edited Alpha card moves to index 1.
      await ev(`document.querySelector('#wrap1 [data-review-focus="move-up"]').click(); true`);
      assert.equal(await ev('imported.circuits[0].title'), 'Beta');
      assert.equal(await ev('document.querySelector("#wrap1 h2")?.textContent'), '2 · Alpha');
      assert.equal(await ev('document.getElementById("wiring1").value'), 'EDITED ALPHA WIRE');
      assert.equal(await ev('document.getElementById("drive1").value'), 'V7');
      assert.equal(await ev('document.getElementById("miss1_0").value'), '8.8k');
      assert.equal(await ev('document.getElementById("pick1").checked'), false);
      assert.equal(await ev('document.querySelector("#wrap1 details[data-fold=wiring]").open'), true);
      assert.equal(await ev('document.getElementById("importLabTitle").value'), 'My preserved lab');
      assert.equal(await ev('window.scrollY'), scrollBefore);
      // Separate drafts rerender must also keep unsaved card edits and title.
      await queue([
        { response: { id: 1 } },
        { response: { id: 2 } },
      ]);
      await ev(`document.getElementById('pick1').checked=true; document.getElementById('pick1').dispatchEvent(new Event('change')); true`);
      await ev(`createSeparateDrafts(); true`);
      await sleep(80);
      assert.equal(await ev('document.getElementById("importLabTitle").value'), 'My preserved lab');
      assert.equal(await ev('window.scrollY'), scrollBefore);
      assert.match(await text('main'), /separate draft\(s\) saved/);
      const saveCalls = (await calls()).filter(call => call.route === 'studio/save');
      assert.equal(saveCalls.length, 2);
      assert.ok(saveCalls.some(call => call.body.netlist.includes('EDITED ALPHA WIRE')));
      assert.ok(saveCalls.some(call => call.body.config.source === 'V7'));
      assert.equal(await ev('imported.circuits[1].netlist'), 'EDITED ALPHA WIRE');
      assert.deepEqual(await errors(), []);
    });

    await test('browser: recheck keeps typed missing values and edits made while the request is in flight', async () => {
      await reset();
      const c = sampleCircuit({ title: 'In-flight card' });
      await render(samplePayload([c]));
      await ev(`(()=>{
        const fold=document.querySelector('#wrap0 details[data-fold="wiring"]');fold.open=true;
        document.getElementById('miss0_0').value='3.3k';
        document.getElementById('freq0').value='2000';
        return true;
      })()`);
      await deferred(true);
      await ev(`document.querySelector('#wrap0 [data-review-focus="recheck"]').click(); true`);
      await sleep(30);
      const sent = (await calls())[0].body;
      assert.equal(sent.recheck, true);
      assert.equal(sent.input.config.frequency, '2000');
      assert.match(sent.input.netlist, /R2 out 0 \?/);
      // Edit another field while the first request is still pending.
      await ev(`document.getElementById('drive0').value='V5'; true`);
      const response = sampleCircuit({ title: 'In-flight card', netlist: c.netlist, config: { ...c.config, frequency: 2000 }, missing: ['R2'], values: {}, ok: false, check: true, simulation: null, warnings: ['Check feedback polarity.'], graph_issues: c.graph_issues });
      await ev(`window.__resolveDeferred(0,${JSON.stringify(response)}); true`);
      await sleep(60);
      await deferred(false);
      assert.equal(await ev('document.getElementById("miss0_0").value'), '3.3k');
      assert.equal(await ev('document.getElementById("drive0").value'), 'V5');
      assert.equal(await ev('document.getElementById("freq0").value'), '2000');
      assert.match(await ev('document.getElementById("wiring0").value'), /R2 out 0 \?/);
      const status = await text('#reviewStatus0');
      assert.match(status, /values are still missing/);
      assert.match(status, /Changes made while rechecking were kept/);
      assert.deepEqual(await errors(), []);
    });

    await test('browser: canceling a pin re-simulation keeps edited wiring and ignores the late response', async () => {
      await reset();
      const c = sampleCircuit({ title: 'Pin cancel card', graph_issues: [{ kind: 'inferred_component', message: 'E1 inferred; verify pins.', component: 'E1' }], warnings: [] });
      await render(samplePayload([c]), { pagePreviews: { 1: 'QUJD' } });
      await ev(`(()=>{const fold=document.querySelector('#wrap0 details[data-fold="wiring"]');fold.open=true;document.getElementById('wiring0').value='V1 vin 0 0\\nR1 vin out 1k\\nR2 out 0 ?\\nE1 out 0 0 vin 100k';return true})()`);
      await ev(`document.querySelector('#wrap0 [data-review-focus="compare"]').click(); true`);
      await sleep(20);
      await ev(`(()=>{const sel=document.querySelector('.wire-compare [data-component-select]');const target=[...sel.options].find(o=>o.textContent.startsWith('E1'));sel.value=target.value;sel.dispatchEvent(new Event('change',{bubbles:true}));const inputs=[...document.querySelectorAll('.wire-compare [data-pin-index]')];inputs[0].value='cancelled_out';return true})()`);
      await deferred(true);
      await ev(`document.querySelector('.wire-compare [data-apply-pin]').click(); true`);
      await sleep(30);
      assert.match(await text('.wire-compare [data-pin-status]'), /Applying pin fix/);
      assert.equal(await ev('document.querySelectorAll(".wire-compare [data-pin-status] [data-modal-cancel]").length'), 1);
      await ev(`document.querySelector('.wire-compare [data-pin-status] [data-modal-cancel]').click(); true`);
      assert.match(await text('.wire-compare [data-pin-status]'), /Local check cancelled/);
      assert.equal(await ev('!!document.querySelector("dialog.wire-compare[open]")'), true);
      assert.match(await ev('document.getElementById("wiring0").value'), /E1 cancelled_out 0 0 vin 100k/);
      assert.match(await text('#reviewStatus0'), /Local check cancelled/);
      assert.equal(await ev('document.querySelector(".wire-compare [data-apply-pin]").disabled'), false);
      const stale = sampleCircuit({ title: 'STALE PIN', netlist: 'STALE', missing: [], ok: true, check: false, simulation: { dc: 1, vpp: 1, gain: 1, phase: 1 }, graph_issues: [], warnings: [] });
      await ev(`window.__resolveDeferred(0,${JSON.stringify(stale)}); true`);
      await sleep(60);
      await deferred(false);
      assert.equal(await ev('document.querySelector("h2")?.textContent.includes("STALE")'), false);
      assert.equal(await ev('document.getElementById("wiring0").value.includes("STALE")'), false);
      assert.equal(await ev('!!document.querySelector("dialog.wire-compare[open]")'), true);
      await ev(`document.querySelector('.wire-compare [data-close]').click(); true`);
      assert.deepEqual(await errors(), []);
    });

    await test('browser: lab draft creation validates selection and recovers from an API error without losing edits', async () => {
      await reset();
      const a = sampleCircuit({ title: 'Draft A' });
      const b = sampleCircuit({ title: 'Draft B' });
      await render(samplePayload([a, b], { name: 'Draft.pdf' }));
      await ev(`(()=>{
        sessionStorage.setItem('scope-import-job','job-token');
        document.getElementById('importLabTitle').value='Draft title kept';
        document.getElementById('importLabTitle').dispatchEvent(new Event('input',{bubbles:true}));
        const fold=document.querySelector('#wrap0 details[data-fold="wiring"]');fold.open=true;
        document.getElementById('wiring0').value='DRAFT EDIT KEPT';
        const pick=document.getElementById('pick1');pick.checked=false;pick.dispatchEvent(new Event('change'));
        return true;
      })()`);
      await queue([{ error: 'Draft service unavailable' }]);
      await ev(`document.getElementById('createBatch').click(); true`);
      await sleep(50);
      assert.equal(await ev('document.getElementById("createBatch").disabled'), false);
      assert.equal(await ev('document.getElementById("importLabTitle").value'), 'Draft title kept');
      assert.equal(await ev('document.getElementById("wiring0").value'), 'DRAFT EDIT KEPT');
      assert.match(await text('#toast'), /Draft service unavailable/);
      await queue([{ response: { id: 5, sections: [{ id: 1 }] } }]);
      await ev(`document.getElementById('createBatch').click(); true`);
      await sleep(60);
      const createCalls = (await calls()).filter(call => call.route === 'assignments/create');
      assert.equal(createCalls.length, 2);
      const finalCall = createCalls[createCalls.length - 1].body;
      assert.equal(finalCall.title, 'Draft title kept');
      assert.equal(finalCall.sections.length, 1);
      assert.equal(finalCall.sections[0].netlist, 'DRAFT EDIT KEPT');
      assert.equal(await ev('sessionStorage.getItem("scope-import-job")'), null);
      assert.match(await text('#toast'), /Lab draft created/);
      assert.deepEqual(await errors(), []);
    });

    await test('browser: layout at 390/768/1365 px has no horizontal overflow and modal stacks cleanly', async () => {
      await reset();
      const c1 = sampleCircuit({ title: 'Responsive card with a longer title to test wrapping' });
      const c2 = sampleCircuit({ title: 'Second responsive card', graph_issues: [{ kind: 'missing_value', message: 'A very long warning message that should wrap cleanly inside the issue list without pushing the action buttons out of the viewport.', component: 'R2' }] });
      const dummyPng = await ev('window.__dummyPng');
      await render(samplePayload([c1, c2], { name: 'long-file-name-without-any-spaces-for-layout-testing-1234567890.pdf' }), { sourceName: 'lab.pdf', pagePreviews: { 1: dummyPng } });
      for (const width of [390, 768, 1365]) {
        await browser.setViewport(width, 900);
        await sleep(60);
        const layout = await ev(`(()=>{
          const overflow=document.documentElement.scrollWidth-window.innerWidth;
          const wraps=[...document.querySelectorAll('.review-wrap')].map(w=>{const r=w.getBoundingClientRect();return {left:r.left,right:r.right,width:r.width}});
          const issueButtons=[...document.querySelectorAll('.issue-actions button')].map(b=>{const r=b.getBoundingClientRect();return {left:r.left,right:r.right}});
          const toggles=[...document.querySelectorAll('.view-toggle')].map(t=>{const r=t.getBoundingClientRect();return {left:r.left,right:r.right}});
          return {overflow,wraps,issueButtons,toggles,innerWidth:window.innerWidth};
        })()`);
        assert.ok(layout.overflow <= 1, `page overflows at ${width}px by ${layout.overflow}`);
        for (const wrap of layout.wraps) {
          assert.ok(wrap.left >= -1 && wrap.right <= width + 1, `review card out of bounds at ${width}px`);
        }
        for (const btn of layout.issueButtons) assert.ok(btn.left >= -1 && btn.right <= width + 1, `issue button out of bounds at ${width}px`);
        for (const toggle of layout.toggles) assert.ok(toggle.left >= -1 && toggle.right <= width + 1, `view toggle out of bounds at ${width}px`);
        await browser.screenshot(`review-${width}.png`);
        await ev(`document.querySelector('#wrap0 .review-evidence').scrollIntoView({block:'center'}); true`);
        await sleep(30);
        await browser.screenshot(`review-evidence-${width}.png`);
        // Open compare dialog and check it fits and stacks on narrow screens.
        await ev(`document.querySelector('#wrap0 [data-review-focus="compare"]').click(); true`);
        await sleep(40);
        await ev(`(()=>{const sel=document.querySelector('.wire-compare [data-component-select]');sel.value='1';sel.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
        const modalLayout = await ev(`(()=>{
          const dialog=document.querySelector('dialog.wire-compare');
          const rect=dialog.getBoundingClientRect();
          const grid=getComputedStyle(dialog.querySelector('.review-compare-grid')).gridTemplateColumns.split(' ').length;
          const pinGrid=getComputedStyle(dialog.querySelector('.pin-fix .pin-grid')||dialog).gridTemplateColumns;
          return {left:rect.left,right:rect.right,width:rect.width,scrollWidth:dialog.scrollWidth,clientWidth:dialog.clientWidth,grid,pinGrid,pinInputs:dialog.querySelectorAll('[data-pin-index]').length,innerWidth:window.innerWidth,open:dialog.open};
        })()`);
        assert.equal(modalLayout.open, true);
        assert.ok(modalLayout.pinInputs >= 2, 'pin editor should be visible for the selected component');
        assert.ok(modalLayout.left >= -1 && modalLayout.right <= width + 1, `modal out of bounds at ${width}px`);
        assert.ok(modalLayout.scrollWidth <= modalLayout.clientWidth + 1, `modal content overflows at ${width}px`);
        if (width <= 880) assert.equal(modalLayout.grid, 1, `modal pair should stack at ${width}px`);
        else assert.equal(modalLayout.grid, 2, `modal pair should be two columns at ${width}px`);
        await browser.screenshot(`review-modal-${width}.png`);
        await ev(`document.querySelector('.wire-compare [data-pin-editor]').scrollIntoView({block:'center'}); true`);
        await sleep(30);
        await browser.screenshot(`review-modal-pins-${width}.png`);
        await ev(`document.querySelector('.wire-compare [data-close]').click(); true`);
        await sleep(20);
      }
      await reset();
      assert.deepEqual(await errors(), []);
    });
  };
}

async function main() {
  await unitTests();
  const browser = findBrowser();
  if (!browser || typeof WebSocket !== 'function' || typeof fetch !== 'function') {
    browserSkipped = browser ? 'Node runtime has no built-in WebSocket/fetch for CDP' : 'No local Chrome/Edge found';
    console.log(`SKIP browser checks - ${browserSkipped}`);
    return;
  }
  if (!fs.existsSync(TMP_ROOT)) fs.mkdirSync(TMP_ROOT, { recursive: true });
  const dir = fs.mkdtempSync(path.join(TMP_ROOT, 'night-review-test-'));
  let session = null;
  try {
    const harness = buildHarness(dir);
    session = await launchBrowser(dir, harness);
    if (!session) {
      browserSkipped = 'Browser did not start';
      console.log(`SKIP browser checks - ${browserSkipped}`);
      return;
    }
    await browserTests(session)();
  } finally {
    if (session) await session.cleanup();
    if (!process.env.NIGHT_REVIEW_KEEP_TMP) fs.rmSync(dir, { recursive: true, force: true });
  }
}

main().catch(error => {
  failed++;
  failures.push({ name: 'runner', error });
  console.error(error);
}).finally(() => {
  console.log(`\n${passed} passed, ${failed} failed${browserSkipped ? `, browser skipped: ${browserSkipped}` : ''}`);
  if (failed) {
    for (const failure of failures) console.error(`- ${failure.name}`);
    process.exitCode = 1;
  }
});

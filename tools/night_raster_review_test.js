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
const crypto = require('node:crypto');

const ROOT = path.resolve(__dirname, '..');
const INPUT_DIR = path.join(ROOT, 'tmp', 'input');
const SHOTS_DIR = path.join(ROOT, 'tmp', process.env.NIGHT_PHASE2_SCREENSHOTS ? 'phase2-shots' : 'phase3-shots');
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

function miniFigure(identity = 'fig-mini', options = {}) {
  const page = options.page || 1;
  const value = options.value ?? '?';
  const flags = !!options.flags;
  const bboxV = [100, 600, 130, 640];
  const bboxR1 = [200, 600, 230, 640];
  const bboxR2 = [300, 600, 330, 640];
  const componentFlags = flags ? {
    orientation_uncertain: true, pin_order_uncertain: true, polarity_uncertain: true, partial_contacts: true,
  } : {};
  const havePins = value !== '?';
  const vPins = havePins ? [{ name: 'p1', point: [115, 620], net: 'in' }, { name: 'p2', point: [115, 600], net: '0' }] : [];
  const r1Pins = havePins ? [{ name: 'p1', point: [215, 620], net: 'in' }, { name: 'p2', point: [215, 600], net: 'out' }] : [];
  const r2Pins = havePins ? [{ name: 'p1', point: [315, 620], net: 'out' }, { name: 'p2', point: [315, 600], net: '0' }] : [];
  return {
    page,
    figure: identity,
    title: options.title || `Raster review · ${identity}`,
    staff_only: true,
    review_only: true,
    auto_grade: false,
    draft_emitted: false,
    status: 'incomplete',
    reason: value === '?' ? 'Raster contacts require manual review.' : '',
    warnings: ['Raster review only.'],
    symbols: [
      { id: 'V1', class: 'voltage_source', box: [0.1, 0.1, 0.2, 0.2], score: 0.91, page_bbox: bboxV },
      { id: 'R1', class: 'resistor', box: [0.3, 0.1, 0.4, 0.2], score: 0.88, page_bbox: bboxR1 },
      { id: 'R2', class: 'resistor', box: [0.5, 0.1, 0.6, 0.2], score: 0.86, page_bbox: bboxR2 },
      { id: 'G1', class: 'ground', box: [0.7, 0.1, 0.78, 0.18], score: 0.82, page_bbox: [400, 580, 430, 600] },
    ],
    wiring: { segments: [], junctions: [], contacts: [], warnings: [] },
    crop: {
      crop_pixels: [100, 100, 600, 700],
      crop_size: [500, 600],
      working_size: [500, 600],
      render_scale: [1.95751634, 1.95707071],
      detector_scale: [1.0, 1.0],
      bbox_points: [100, 100, 500, 700],
    },
    graph: {
      schema: 'scopesense.circuit_graph/1',
      page,
      source: {
        width: 612.0,
        height: 792.0,
        coordinate_system: 'pdf-points-bottom-left',
        raster: {
          model: 'test-raster', crop_pixels: [100, 100, 600, 700], crop_size: [500, 600],
          working_size: [500, 600], render_size: [1198, 1550],
          render_scale: [1.95751634, 1.95707071], detector_scale: [1.0, 1.0],
          bbox_points: [100, 100, 500, 700],
        },
      },
      figure: { id: identity, bbox: [100, 100, 500, 700] },
      components: [
        { id: 'V1', kind: 'V', type: 'voltage_source', value, bbox: bboxV, pins: vPins, confidence: 0.91, evidence: [], ...componentFlags },
        { id: 'R1', kind: 'R', type: 'resistor', value, bbox: bboxR1, pins: r1Pins, confidence: 0.88, evidence: [], ...componentFlags },
        { id: 'R2', kind: 'R', type: 'resistor', value, bbox: bboxR2, pins: r2Pins, confidence: 0.86, evidence: [], ...componentFlags },
      ],
      wires: [
        { points: [[130, 620], [200, 620]], confidence: 0.75, evidence: [{ kind: 'raster-wire-segment' }] },
        { points: [[230, 600], [300, 600]], confidence: 0.75, evidence: [{ kind: 'raster-wire-segment' }] },
      ],
      junctions: [
        { point: [215, 620], kind: 'dot', verified: true, evidence: [] },
        { point: [315, 600], kind: 'tee', verified: true, evidence: [] },
      ],
      labels: [{ text: 'GND', bbox: [400, 580, 430, 600], role: 'ground', confidence: 0.82 }],
      ports: [],
      nets: [{ name: 'in', pins: [{ component: 'V1', pin: 'p1' }], ground: false }],
      unknowns: clone(options.unknowns || []),
      confidence: 0.52,
      warnings: [],
      graph_issues: [],
    },
    graph_issues: [],
  };
}


function miniSolvedGraph() {
  return {
    schema: 'scopesense.raster_edit/1',
    components: [
      {
        original_id: 'V1', symbol_index: 0, added: false, id: 'V1', kind: 'V', type: 'voltage_source', value: '5',
        pins: [{ label: 'Positive (+)', net: 'in', detected: true, point: [115, 620], side: 'right', contact_confidence: 0.8 }, { label: 'Negative (-)', net: '0', detected: true, point: [115, 600], side: 'left', contact_confidence: 0.8 }],
        confirmations: { orientation: false, pin_order: false, polarity: false },
      },
      {
        original_id: 'R1', symbol_index: 1, added: false, id: 'R1', kind: 'R', type: 'resistor', value: '1k',
        pins: [{ label: 'Terminal A', net: 'in', detected: true, point: [215, 620], side: 'right', contact_confidence: 0.8 }, { label: 'Terminal B', net: 'out', detected: true, point: [215, 600], side: 'left', contact_confidence: 0.8 }],
        confirmations: { orientation: false, pin_order: false, polarity: false },
      },
      {
        original_id: 'R2', symbol_index: 2, added: false, id: 'R2', kind: 'R', type: 'resistor', value: '2k',
        pins: [{ label: 'Terminal A', net: 'out', detected: true, point: [315, 620], side: 'right', contact_confidence: 0.8 }, { label: 'Terminal B', net: '0', detected: true, point: [315, 600], side: 'left', contact_confidence: 0.8 }],
        confirmations: { orientation: false, pin_order: false, polarity: false },
      },
    ],
    checkConfig: { source: 'V1', output: 'out', frequency: '1000', amplitude: '1', waveform: 'sine' },
    confirmations: { ground: false, junction: false, reviewed: false },
    notes: '',
  };
}

function guidedFigurePayload(count, identity = 'guided') {
  const figures = [];
  for (let index = 0; index < count; index++) {
    const title = index < 5 ? `Filter stage ${index + 1}` : (index % 3 === 0 ? `Amplifier stage ${index + 1}` : `Review figure ${index + 1}`);
    figures.push(miniFigure(`${identity}-${index + 1}`, { page: index + 1, title, flags: index % 2 === 0 }));
  }
  return samplePayloadFrom(RASTER_3, { figures, name: `${identity}.pdf` });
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
window.__openedAssignments=[];
function openAssignment(id){window.__openedAssignments.push(id);return Promise.resolve({id:id,sections:[{id:1}]})}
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
 imported.rasterSourceFingerprint=options.sourceName?(options.fingerprint||'a'.repeat(64)):(options.fingerprint||'');
 importSource=options.sourceName?new File(['%PDF-1.4 test'],options.sourceName,{type:'application/pdf'}):null;
 reviewSession++;
 window.__errors.length=0;
 showImport();
 return true;
};
window.__closeDialogs=function(){document.querySelectorAll('dialog').forEach(dialog=>{try{dialog.close()}catch(_){}});};
window.__statusLabels={incomplete:'Incomplete',editing:'Editing',validation_required:'Validation required',ready_for_review:'Ready for review',instructor_approved:'Instructor approved'};
window.__detailForState=function(index,overrides){
 const state=RasterReview.states.get(imported.incomplete_figures[index]);
 const fig=imported.incomplete_figures[index];
 const status=(overrides&&overrides.status)||'incomplete';
 const now=new Date().toISOString();
 const base={
  id:1,title:state.model.title||fig.title||'Raster figure',source_name:imported.name||'handout.pdf',
  source_fingerprint:(imported.rasterSourceFingerprint||'a'.repeat(64)),page:state.model.page||fig.page||1,
  figure_identity:fig.figure||('fig-'+(index+1)),status,
  status_label:window.__statusLabels[status]||status,revision:1,validated_revision:0,validation:{},
  validation_fresh:false,can_approve:false,approved_by:null,approved_at:null,approved_revision:null,
  review_payload:{},revisions:[{number:1,kind:'detected',status:status,approved:false,note:'Initial detected graph',created:now,component_count:state.draft.components.length,validation:{ok:false,error_count:0,warning_count:0,first_error:''}}],
  created:now,updated:now,edited_graph:RasterReview.serializeDraftForServer(state.draft),
  original_figure:fig,original_graph:fig.graph||{},original_digest:'0'.repeat(64),revision_count:1,
  needs_attention:status!=='instructor_approved'
 };
 return Object.assign(base,overrides||{});
};
</script>
<script>${IMPORT_JS}</script>
<script>${RASTER_JS}</script>
</body></html>`;
  const harness = path.join(dir, 'raster-harness.html');
  fs.writeFileSync(harness, html, 'utf8');
  return harness;
}

async function launchBrowser(dir, harness, options = {}) {
  const browser = findBrowser();
  if (!browser) return null;
  if (typeof WebSocket !== 'function' || typeof fetch !== 'function') return null;
  const profile = path.join(dir, options.profile || 'profile');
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
  if (options.initScript) await send('Page.addScriptToEvaluateOnNewDocument', { source: options.initScript });
  await send('Page.navigate', { url: options.url || pathToFileURL(harness).href });
  const readyExpression = options.readyExpression || 'document.readyState === "complete" && typeof showImport === "function" && typeof RasterReview !== "undefined"';
  for (let i = 0; i < (options.readyAttempts || 120); i++) {
    try {
      if (await evaluate(readyExpression)) break;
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

async function phase3IntegrationTest() {
  if (process.env.NIGHT_RASTER_SKIP_INTEGRATION) { integrationSkipped = 'disabled by env'; return; }
  const python = findPython();
  if (!python) { integrationSkipped = 'Python environment not found'; return; }
  const dir = path.join(ROOT, 'tmp', 'night-raster-phase3-' + process.pid);
  fs.rmSync(dir, { recursive: true, force: true, maxRetries: 4, retryDelay: 100 });
  fs.mkdirSync(dir, { recursive: true });
  const env = { ...process.env };
  delete env.ELECTRON_RUN_AS_NODE;
  env.SCOPE_HOME = dir;
  env.DJANGO_SECRET_KEY = 'phase3-isolated-integration-secret';
  env.PYTHONUTF8 = '1';
  const migrate = spawnSync(python, ['manage.py', 'migrate', '--noinput'], { cwd: ROOT, env, encoding: 'utf8', timeout: 60000 });
  if (migrate.status !== 0) throw new Error('isolated migrate failed: ' + (migrate.stderr || migrate.stdout || '').slice(0, 400));
  const userCode = "from django.contrib.auth.models import User; User.objects.create_user('phase3teacher1', password='Phase3Pass!', is_staff=True); User.objects.create_user('phase3teacher2', password='Phase3Pass!', is_staff=True); User.objects.create_user('phase3student1', password='Phase3Pass!', is_staff=False)";
  const users = spawnSync(python, ['manage.py', 'shell', '-c', userCode], { cwd: ROOT, env, encoding: 'utf8', timeout: 30000 });
  if (users.status !== 0) throw new Error('isolated user creation failed: ' + (users.stderr || users.stdout || '').slice(0, 400));
  let server = null;
  let base = '';
  const stopServer = async () => {
    if (!server) return;
    const proc = server;
    server = null;
    try { proc.kill(); } catch (_) {}
    await new Promise(resolve => {
      if (proc.exitCode != null) return resolve();
      const timer = setTimeout(() => { try { proc.kill('SIGKILL'); } catch (_) {} resolve(); }, 1500);
      proc.once('exit', () => { clearTimeout(timer); resolve(); });
    });
    await sleep(300);
  };
  const startServer = async () => {
    const port = await freePort();
    const nextBase = `http://127.0.0.1:${port}`;
    const proc = spawn(python, ['manage.py', 'runserver', `127.0.0.1:${port}`, '--noreload'], {
      cwd: ROOT, env, stdio: 'ignore', windowsHide: true,
    });
    let ready = false;
    for (let i = 0; i < 80 && !ready; i++) {
      try {
        const res = await fetch(nextBase + '/');
        if (res.status === 200) ready = true;
      } catch (_) {}
      if (!ready) await sleep(200);
    }
    if (!ready) {
      try { proc.kill(); } catch (_) {}
      throw new Error('isolated phase 3 server did not become ready on 127.0.0.1:' + port);
    }
    server = proc;
    base = nextBase;
  };
  const api = async (method, route, options = {}) => {
    const headers = {};
    if (options.token) headers.Authorization = 'Bearer ' + options.token;
    let body;
    if (options.form) body = options.form;
    else if (options.body !== undefined) { headers['Content-Type'] = 'application/json'; body = JSON.stringify(options.body); }
    const res = await fetch(base + route, { method, headers, body });
    const raw = await res.text();
    let data = null;
    try { data = raw ? JSON.parse(raw) : null; } catch (_) { data = raw; }
    return { status: res.status, data };
  };
  const login = async username => {
    const res = await fetch(base + '/api/login/', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password: 'Phase3Pass!' }),
    });
    assert.equal(res.status, 200, 'login failed for ' + username);
    return res.json();
  };
  const registerPayload = (figure, fingerprint, overrides = {}) => ({
    figure, source_fingerprint: fingerprint, source_name: 'phase3.pdf',
    page: figure.page, figure_identity: figure.figure, title: figure.title, ...overrides,
  });
  try {
    await startServer();
    const teacher1 = await login('phase3teacher1');
    const teacher2 = await login('phase3teacher2');
    const student = await login('phase3student1');
    assert.equal(teacher1.staff, true);
    assert.equal(student.staff, false);

    // Fingerprint endpoint hashes the real local PDF bytes.
    const form = new FormData();
    form.append('file', new Blob([fs.readFileSync(RASTER_3_PDF)], { type: 'application/pdf' }), 'raster-3.pdf');
    const fingerprint = await api('POST', '/api/raster/fingerprint/', { token: teacher1.token, form });
    assert.equal(fingerprint.status, 200, 'fingerprint endpoint failed');
    assert.equal(fingerprint.data.fingerprint, crypto.createHash('sha256').update(fs.readFileSync(RASTER_3_PDF)).digest('hex'));
    assert.equal((await api('POST', '/api/raster/fingerprint/', { token: student.token, form })).status, 403);

    // Register two private drafts (multi-figure isolation); missing pins/values start incomplete.
    const fp1 = '1'.repeat(64);
    const figureA = miniFigure('int-persist', { page: 1 });
    const figureB = miniFigure('int-page2', { page: 2 });
    const regA = await api('POST', '/api/raster/drafts/', { token: teacher1.token, body: registerPayload(figureA, fp1) });
    assert.equal(regA.status, 201, JSON.stringify(regA.data));
    assert.equal(regA.data.created, true);
    const draftA = regA.data.draft;
    assert.equal(draftA.status, 'incomplete');
    assert.equal(draftA.revision, 1);
    assert.equal(draftA.original_figure.graph.components[0].value, '?');
    assert.equal(draftA.edited_graph.components[0].value, '?');
    const dupA = await api('POST', '/api/raster/drafts/', { token: teacher1.token, body: registerPayload(figureA, fp1) });
    assert.equal(dupA.status, 200);
    assert.equal(dupA.data.created, false);
    assert.equal(dupA.data.draft.id, draftA.id);
    const regB = await api('POST', '/api/raster/drafts/', { token: teacher1.token, body: registerPayload(figureB, fp1) });
    assert.equal(regB.status, 201);
    const draftB = regB.data.draft;
    assert.notEqual(draftB.id, draftA.id);
    assert.equal(draftB.page, 2);

    // Broken graph/missing pins validation fails and blocks approval.
    const validateBroken = await api('POST', `/api/raster/drafts/${draftA.id}/validate/`, { token: teacher1.token, body: { base_revision: 1 } });
    assert.equal(validateBroken.status, 200, JSON.stringify(validateBroken.data));
    assert.equal(validateBroken.data.status, 'validation_required');
    assert.equal(validateBroken.data.validation.ok, false);
    const brokenCodes = validateBroken.data.validation.errors.map(item => item.code);
    assert.ok(brokenCodes.includes('missing_pin'), 'missing_pin not reported: ' + brokenCodes.join(','));
    assert.ok(brokenCodes.includes('missing_value'), 'missing_value not reported: ' + brokenCodes.join(','));
    const approveBroken = await api('POST', `/api/raster/drafts/${draftA.id}/approve/`, { token: teacher1.token, body: { approve: true, confirm_reviewed: true } });
    assert.equal(approveBroken.status, 409);
    assert.equal(approveBroken.data.state_error, true);

    // Save solution at revision 2, then prove a stale tab gets 409 and cannot overwrite.
    const solved = miniSolvedGraph();
    const saveOk = await api('POST', `/api/raster/drafts/${draftA.id}/save/`, { token: teacher1.token, body: { edited_graph: solved, base_revision: 1, kind: 'manual', note: 'Solved graph' } });
    assert.equal(saveOk.status, 200, JSON.stringify(saveOk.data));
    assert.equal(saveOk.data.saved, true);
    assert.equal(saveOk.data.revision, 2);
    assert.equal(saveOk.data.draft.status, 'editing');
    const loadedA = await api('GET', `/api/raster/drafts/${draftA.id}/`, { token: teacher1.token });
    assert.equal(loadedA.status, 200);
    assert.equal(loadedA.data.draft.original_figure.graph.components[0].value, '?', 'original figure must stay immutable');
    assert.equal(loadedA.data.draft.original_graph.components[0].value, '?', 'original graph must stay immutable');
    assert.equal(loadedA.data.draft.edited_graph.components[0].value, '5');
    const conflictGraph = miniSolvedGraph();
    conflictGraph.components.find(item => item.id === 'R1').value = '4.7k';
    const staleSave = await api('POST', `/api/raster/drafts/${draftA.id}/save/`, { token: teacher1.token, body: { edited_graph: conflictGraph, base_revision: 1, kind: 'manual', note: 'Stale tab' } });
    assert.equal(staleSave.status, 409);
    assert.equal(staleSave.data.conflict, true);
    assert.equal(staleSave.data.current_revision, 2);
    assert.equal(staleSave.data.current.edited_graph.components.find(item => item.id === 'R1').value, '1k', 'stale save must not overwrite server graph');
    const retrySave = await api('POST', `/api/raster/drafts/${draftA.id}/save/`, { token: teacher1.token, body: { edited_graph: conflictGraph, base_revision: 2, kind: 'manual', note: 'Retried manual save' } });
    assert.equal(retrySave.status, 200);
    assert.equal(retrySave.data.revision, 3);
    assert.equal(retrySave.data.draft.edited_graph.components.find(item => item.id === 'R1').value, '4.7k');
    // Draft B was not affected by edits to draft A.
    const loadedB = await api('GET', `/api/raster/drafts/${draftB.id}/`, { token: teacher1.token });
    assert.equal(loadedB.data.draft.revision, 1);
    assert.equal(loadedB.data.draft.status, 'incomplete');
    assert.equal(loadedB.data.draft.edited_graph.components.find(item => item.id === 'R1').value, '?');

    // Backend validation -> Ready for review.
    const validateOk = await api('POST', `/api/raster/drafts/${draftA.id}/validate/`, { token: teacher1.token, body: { base_revision: 3 } });
    assert.equal(validateOk.status, 200, JSON.stringify(validateOk.data));
    assert.equal(validateOk.data.status, 'ready_for_review');
    assert.equal(validateOk.data.validation.ok, true);
    assert.ok(Number.isFinite(Number(validateOk.data.validation.simulation_summary.vpp)));
    assert.match(validateOk.data.validation.disclaimer, /Simulation success does not verify electrical correctness/);

    // Student and unauthenticated denial; other teacher isolation and unauthorized approval.
    assert.equal((await api('GET', `/api/raster/drafts/${draftA.id}/`, { token: student.token })).status, 403);
    assert.equal((await api('GET', '/api/raster/drafts/', { token: student.token })).status, 403);
    assert.equal((await api('POST', '/api/raster/drafts/', { token: student.token, body: registerPayload(figureA, fp1) })).status, 403);
    assert.equal((await api('POST', `/api/raster/drafts/${draftA.id}/save/`, { token: student.token, body: { edited_graph: solved, base_revision: 3 } })).status, 403);
    assert.equal((await api('POST', `/api/raster/drafts/${draftA.id}/approve/`, { token: student.token, body: { approve: true, confirm_reviewed: true } })).status, 403);
    assert.equal((await api('GET', `/api/raster/drafts/${draftA.id}/review-payload/`, { token: student.token })).status, 403);
    assert.equal((await api('POST', `/api/raster/drafts/${draftA.id}/approve/`, { body: { approve: true, confirm_reviewed: true } })).status, 401);
    const list2 = await api('GET', '/api/raster/drafts/', { token: teacher2.token });
    assert.equal(list2.status, 200);
    assert.deepEqual(list2.data.items, []);
    assert.equal((await api('GET', `/api/raster/drafts/${draftA.id}/`, { token: teacher2.token })).status, 404);
    assert.equal((await api('POST', `/api/raster/drafts/${draftA.id}/approve/`, { token: teacher2.token, body: { approve: true, confirm_reviewed: true } })).status, 404);
    assert.equal((await api('POST', `/api/raster/drafts/${draftA.id}/save/`, { token: teacher2.token, body: { edited_graph: solved, base_revision: 3 } })).status, 404);
    // Second teacher can own a separate draft with the same source fingerprint/identity.
    const regC = await api('POST', '/api/raster/drafts/', { token: teacher2.token, body: registerPayload(figureA, fp1) });
    assert.equal(regC.status, 201);
    const draftC = regC.data.draft;
    assert.notEqual(draftC.id, draftA.id);
    const saveC = await api('POST', `/api/raster/drafts/${draftC.id}/save/`, { token: teacher2.token, body: { edited_graph: miniSolvedGraph(), base_revision: 1 } });
    assert.equal(saveC.status, 200);
    assert.equal((await api('POST', `/api/raster/drafts/${draftC.id}/validate/`, { token: teacher2.token, body: {} })).status, 200);
    const approveC = await api('POST', `/api/raster/drafts/${draftC.id}/approve/`, { token: teacher2.token, body: { approve: true, confirm_reviewed: true } });
    assert.equal(approveC.status, 200, JSON.stringify(approveC.data));
    assert.equal(approveC.data.draft.status, 'instructor_approved');
    const list1 = await api('GET', '/api/raster/drafts/', { token: teacher1.token });
    assert.deepEqual(list1.data.items.map(item => item.id).sort(), [draftA.id, draftB.id].sort());
    // Teacher1 draft is still not approved after denied attempts.
    assert.equal((await api('GET', `/api/raster/drafts/${draftA.id}/`, { token: teacher1.token })).data.draft.status, 'ready_for_review');

    // Explicit approval flags, stale base revision and idempotency.
    assert.equal((await api('POST', `/api/raster/drafts/${draftA.id}/approve/`, { token: teacher1.token, body: { approve: true } })).status, 400);
    assert.equal((await api('POST', `/api/raster/drafts/${draftA.id}/approve/`, { token: teacher1.token, body: { approve: true, confirm_reviewed: false } })).status, 400);
    assert.equal((await api('POST', `/api/raster/drafts/${draftA.id}/approve/`, { token: teacher1.token, body: { approve: true, confirm_reviewed: true, base_revision: 2 } })).status, 409);
    const approvedA = await api('POST', `/api/raster/drafts/${draftA.id}/approve/`, { token: teacher1.token, body: { approve: true, confirm_reviewed: true, base_revision: 3 } });
    assert.equal(approvedA.status, 200, JSON.stringify(approvedA.data));
    assert.equal(approvedA.data.approved, true);
    assert.equal(approvedA.data.draft.status, 'instructor_approved');
    assert.equal(approvedA.data.draft.approved_by, 'phase3teacher1');
    assert.equal(approvedA.data.draft.approved_revision, 3);
    assert.equal(approvedA.data.review_payload.schema, 'scopesense.raster_review_payload/1');
    assert.match(approvedA.data.review_payload.netlist, /V1 in 0 5/);
    assert.ok(approvedA.data.review_payload.assignment_payload.sections.length === 1);
    assert.equal(approvedA.data.review_payload.assignment_payload.published, undefined);
    const approvedAgain = await api('POST', `/api/raster/drafts/${draftA.id}/approve/`, { token: teacher1.token, body: { approve: true, confirm_reviewed: true, base_revision: 3 } });
    assert.equal(approvedAgain.status, 200);
    assert.equal(approvedAgain.data.already_approved, true);
    const payloadEndpoint = await api('GET', `/api/raster/drafts/${draftA.id}/review-payload/`, { token: teacher1.token });
    assert.equal(payloadEndpoint.status, 200);
    assert.equal(payloadEndpoint.data.review_payload.draft_id, draftA.id);
    assert.equal(payloadEndpoint.data.assignment_payload.sections[0].netlist, approvedA.data.review_payload.netlist);
    assert.equal((await api('GET', `/api/raster/drafts/${draftA.id}/review-payload/`, { token: teacher2.token })).status, 404);

    // Approval alone created no assignment; explicit transfer creates unpublished practice and exam drafts.
    const assignmentsBefore = await api('GET', '/api/assignments/', { token: teacher1.token });
    assert.equal(assignmentsBefore.status, 200);
    assert.equal(assignmentsBefore.data.items.length, 0, 'approval must not auto-create a lab assignment');
    const assignmentPayload = clone(approvedA.data.review_payload.assignment_payload);
    const practiceCreate = await api('POST', '/api/assignments/create/', { token: teacher1.token, body: assignmentPayload });
    assert.equal(practiceCreate.status, 200, JSON.stringify(practiceCreate.data));
    assert.equal(practiceCreate.data.published, false);
    assert.equal(practiceCreate.data.duplicate, false);
    assert.equal(practiceCreate.data.sections.length, 1);
    assert.equal(practiceCreate.data.sections[0].ready, true);
    assert.match(practiceCreate.data.active_section.netlist, /V1 in 0 5/);
    const practiceId = practiceCreate.data.id;
    const practiceDuplicate = await api('POST', '/api/assignments/create/', { token: teacher1.token, body: assignmentPayload });
    assert.equal(practiceDuplicate.status, 200);
    assert.equal(practiceDuplicate.data.duplicate, true);
    assert.equal(practiceDuplicate.data.id, practiceId);
    const examPayload = clone(assignmentPayload);
    examPayload.import_key = assignmentPayload.import_key + '-exam';
    examPayload.title = 'Approved raster review exam';
    examPayload.mode = 'exam';
    examPayload.policy = { ai_mode: 'disabled', max_hints: 0, hide_expected: true };
    const examCreate = await api('POST', '/api/assignments/create/', { token: teacher1.token, body: examPayload });
    assert.equal(examCreate.status, 200, JSON.stringify(examCreate.data));
    assert.equal(examCreate.data.mode, 'exam');
    assert.equal(examCreate.data.published, false);
    const examId = examCreate.data.id;
    const studentAssignments = await api('GET', '/api/assignments/', { token: student.token });
    assert.equal(studentAssignments.status, 200);
    assert.deepEqual(studentAssignments.data.items, [], 'unpublished practice/exam assignments must not leak to students');
    assert.equal(JSON.stringify(studentAssignments.data).includes('V1 in 0 5'), false);
    assert.equal((await api('GET', `/api/assignments/${practiceId}/`, { token: student.token })).status, 404);
    assert.equal((await api('GET', `/api/assignments/${examId}/`, { token: student.token })).status, 404);
    const teacherAssignments = await api('GET', '/api/assignments/', { token: teacher1.token });
    assert.deepEqual(teacherAssignments.data.items.map(item => item.id).sort(), [examId, practiceId].sort());

    // Revision history, revert clearing approval/validation, stale revert conflict and current-revision no-op.
    const revisionsBefore = await api('GET', `/api/raster/drafts/${draftA.id}/revisions/`, { token: teacher1.token });
    assert.equal(revisionsBefore.status, 200);
    assert.deepEqual(revisionsBefore.data.items.map(item => item.number), [3, 2, 1]);
    const revertStale = await api('POST', `/api/raster/drafts/${draftA.id}/revert/`, { token: teacher1.token, body: { revision: 2, base_revision: 2 } });
    assert.equal(revertStale.status, 409);
    const reverted = await api('POST', `/api/raster/drafts/${draftA.id}/revert/`, { token: teacher1.token, body: { revision: 2, base_revision: 3 } });
    assert.equal(reverted.status, 200, JSON.stringify(reverted.data));
    assert.equal(reverted.data.reverted, true);
    assert.equal(reverted.data.revision, 4);
    assert.equal(reverted.data.draft.status, 'editing');
    assert.equal(reverted.data.draft.approved_by, null);
    assert.equal(reverted.data.draft.validation_fresh, false);
    assert.equal(reverted.data.draft.edited_graph.components.find(item => item.id === 'R1').value, '1k');
    assert.equal((await api('GET', `/api/raster/drafts/${draftA.id}/review-payload/`, { token: teacher1.token })).status, 409);
    const sameRev = await api('POST', `/api/raster/drafts/${draftA.id}/revert/`, { token: teacher1.token, body: { revision: 4, base_revision: 4 } });
    assert.equal(sameRev.status, 200);
    assert.equal(sameRev.data.unchanged, true);
    const revisionsAfter = await api('GET', `/api/raster/drafts/${draftA.id}/revisions/`, { token: teacher1.token });
    assert.equal(revisionsAfter.data.items.length, 4);
    assert.equal(revisionsAfter.data.items[0].kind, 'revert');

    // Network failure while server is stopped, then restart persistence and retry of the pending save.
    await stopServer();
    let networkFailed = false;
    try { await fetch(base + `/api/raster/drafts/${draftA.id}/`); } catch (_) { networkFailed = true; }
    assert.equal(networkFailed, true, 'request should fail while the isolated server is stopped');
    await startServer();
    const teacher1Again = await login('phase3teacher1');
    const teacher2Again = await login('phase3teacher2');
    const afterRestartA = await api('GET', `/api/raster/drafts/${draftA.id}/`, { token: teacher1Again.token });
    assert.equal(afterRestartA.status, 200);
    assert.equal(afterRestartA.data.draft.revision, 4);
    assert.equal(afterRestartA.data.draft.status, 'editing');
    assert.equal(afterRestartA.data.draft.edited_graph.components.find(item => item.id === 'R1').value, '1k');
    const afterRestartB = await api('GET', `/api/raster/drafts/${draftB.id}/`, { token: teacher1Again.token });
    assert.equal(afterRestartB.data.draft.revision, 1);
    const afterRestartC = await api('GET', `/api/raster/drafts/${draftC.id}/`, { token: teacher2Again.token });
    assert.equal(afterRestartC.status, 200);
    assert.equal(afterRestartC.data.draft.status, 'instructor_approved');
    assert.equal(afterRestartC.data.draft.review_payload.draft_id, draftC.id);
    const retryGraph = miniSolvedGraph();
    retryGraph.components.find(item => item.id === 'R1').value = '2.2k';
    const retryAfterRestart = await api('POST', `/api/raster/drafts/${draftA.id}/save/`, { token: teacher1Again.token, body: { edited_graph: retryGraph, base_revision: 4, kind: 'manual', note: 'Retry after restart' } });
    assert.equal(retryAfterRestart.status, 200, JSON.stringify(retryAfterRestart.data));
    assert.equal(retryAfterRestart.data.revision, 5);
    assert.equal(retryAfterRestart.data.draft.edited_graph.components.find(item => item.id === 'R1').value, '2.2k');
    const validateAfterRestart = await api('POST', `/api/raster/drafts/${draftA.id}/validate/`, { token: teacher1Again.token, body: { base_revision: 5 } });
    assert.equal(validateAfterRestart.status, 200);
    assert.equal(validateAfterRestart.data.status, 'ready_for_review');

    // Real browser end-to-end against the isolated localhost server (no mocked API).
    const browserExe = findBrowser();
    if (browserExe && typeof WebSocket === 'function' && typeof fetch === 'function') {
      const browserDir = path.join(dir, 'browser');
      fs.mkdirSync(browserDir, { recursive: true });
      const liveFigure = miniFigure('browser-live', { page: 1 });
      liveFigure.title = 'Browser live review';
      liveFigure.reason = '';
      const liveGraphComponents = liveFigure.graph.components;
      liveGraphComponents[0].value = '5';
      liveGraphComponents[0].pins = [{ name: 'p1', point: [115, 620], net: 'in' }, { name: 'p2', point: [115, 600], net: '0' }];
      liveGraphComponents[1].value = '1k';
      liveGraphComponents[1].pins = [{ name: 'p1', point: [215, 620], net: 'in' }, { name: 'p2', point: [215, 600], net: 'out' }];
      liveGraphComponents[2].value = '2k';
      liveGraphComponents[2].pins = [{ name: 'p1', point: [315, 620], net: 'out' }, { name: 'p2', point: [315, 600], net: '0' }];
      const livePayload = samplePayloadFrom(RASTER_3, { figures: [liveFigure], name: 'browser-live.pdf' });
      const liveInjection = `(function(){window.confirm=()=>true;window.__phase3Errors=[];window.addEventListener('error',event=>window.__phase3Errors.push(event.message));const payload=${JSON.stringify(livePayload).replace(/<\//g, '<\\/')};imported=payload;imported.pagePreviews={};imported.rasterSourceFingerprint='${'9'.repeat(64)}';importSource=null;reviewSession++;showImport();})();`;
      const liveHtml = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ScopeSense live raster review</title><link rel="stylesheet" href="/static/style.css"></head><body><header id="header"></header><main id="main"></main><div id="toast" role="status"></div><div id="busy" hidden><div>Working locally…</div></div>
<script src="/static/app.js"></script><script src="/static/student.js"></script><script src="/static/studio.js"></script><script src="/static/assignment.js"></script><script src="/static/import.js"></script><script src="/static/raster_review.js"></script><script src="/static/validation.js"></script>
<script>${liveInjection}</script></body></html>`;
      const accountJson = JSON.stringify(teacher1Again);
      let session = null;
      try {
        session = await launchBrowser(browserDir, null, {
          url: base + '/',
          initScript: `window.sessionStorage.setItem('account', ${JSON.stringify(accountJson)});`,
          readyExpression: `document.readyState === 'complete' && typeof showImport === 'function' && typeof RasterReview !== 'undefined' && document.querySelector('#main .filters') !== null`,
          readyAttempts: 200,
        });
        assert.ok(session, 'real browser did not start');
        const waitFor = async (expression, timeout = 15000, label = expression) => {
          const started = Date.now();
          while (Date.now() - started < timeout) {
            try { if (await session.evaluate(`Boolean(${expression})`)) return true; } catch (_) {}
            await sleep(120);
          }
          let stateSnapshot = '';
          try {
            stateSnapshot = await session.evaluate(`(()=>{try{return JSON.stringify({href:location.href,main:(document.querySelector('#main')?.textContent||'').slice(0,180),errors:window.__phase3Errors||[],show:typeof showImport,importedType:typeof imported});}catch(error){return String(error);}})()`);
          } catch (_) {}
          throw new Error('Timed out in real browser waiting for ' + label + (stateSnapshot ? ' :: ' + stateSnapshot : ''));
        };
        const setLiveDocument = async () => {
          const tree = await session.send('Page.getFrameTree');
          await session.send('Page.setDocumentContent', { frameId: tree.frameTree.frame.id, html: liveHtml });
          await waitFor(`document.querySelector('.raster-review') && document.querySelector('[data-raster-start-persistent]')`, 10000, 'live raster review render');
        };
        await setLiveDocument();
        await session.evaluate(`(()=>{const el=document.querySelector('[data-raster-check-field="output"]');if(!el)throw Error('missing output select');el.value='out';el.dispatchEvent(new Event('change',{bubbles:true}));return true;})()`);
        await waitFor(`document.querySelector('.raster-review').dataset.rasterReviewStatus === 'editing'`, 5000, 'local editing status');
        await session.evaluate(`document.querySelector('[data-raster-start-persistent]').click()`);
        await waitFor(`document.querySelector('[data-raster-persistent]')?.textContent.includes('Server draft #') && document.querySelector('[data-raster-save-indicator]')?.textContent.includes('Saved · revision')`, 15000, 'real server save');
        const listBrowser = await api('GET', '/api/raster/drafts/', { token: teacher1Again.token });
        const liveDraft = listBrowser.data.items.find(item => item.figure_identity === 'browser-live');
        assert.ok(liveDraft, 'browser live draft not listed on server');
        assert.equal(liveDraft.status, 'editing');
        assert.equal(await session.evaluate(`document.querySelector('[data-raster-header-status]').textContent`), 'Editing');
        await session.evaluate(`document.querySelector('[data-raster-validate]').click()`);
        await waitFor(`document.querySelector('[data-raster-header-status]')?.textContent === 'Ready for review' && document.querySelector('[data-raster-validation-result]')?.textContent.includes('Backend validation passed')`, 25000, 'real backend validation');
        assert.match(await session.evaluate(`document.querySelector('[data-raster-validation-result]').textContent`), /Simulation success does not verify electrical correctness/);
        await session.evaluate(`document.querySelector('[data-raster-approve]').click()`);
        await waitFor(`document.querySelector('[data-raster-approve-confirm-btn]')?.disabled === true`, 5000, 'approval confirmation gate');
        await session.evaluate(`(()=>{const c=document.querySelector('[data-raster-approve-confirm]');c.checked=true;c.dispatchEvent(new Event('change',{bubbles:true}));return true;})()`);
        await waitFor(`document.querySelector('[data-raster-approve-confirm-btn]') && !document.querySelector('[data-raster-approve-confirm-btn]').disabled`, 5000, 'enabled approval confirmation');
        await session.evaluate(`document.querySelector('[data-raster-approve-confirm-btn]').click()`);
        await waitFor(`document.querySelector('[data-raster-header-status]')?.textContent === 'Instructor approved' && document.querySelector('[data-raster-approved]')`, 25000, 'real approval');
        const liveApproved = await api('GET', `/api/raster/drafts/${liveDraft.id}/`, { token: teacher1Again.token });
        assert.equal(liveApproved.status, 200);
        assert.equal(liveApproved.data.draft.status, 'instructor_approved');
        assert.equal(liveApproved.data.draft.approved_by, 'phase3teacher1');
        assert.equal(liveApproved.data.draft.review_payload.assignment_payload.title, 'Browser live review');
        const assignmentsBeforeBrowser = await api('GET', '/api/assignments/', { token: teacher1Again.token });
        assert.equal(assignmentsBeforeBrowser.data.items.some(item => item.title === 'Browser live review'), false, 'approval must not auto-create an assignment');
        await session.evaluate(`document.querySelector('.raster-layout').scrollIntoView({block:'start'}); true`);
        await sleep(150);
        await session.screenshot('phase3-live-browser-approved-draft.png');
        await session.evaluate(`document.querySelector('[data-raster-use-approved]').click()`);
        let newAssignment = null;
        for (let attempt = 0; attempt < 80 && !newAssignment; attempt++) {
          await sleep(150);
          const listed = await api('GET', '/api/assignments/', { token: teacher1Again.token });
          newAssignment = listed.data.items.find(item => item.title === 'Browser live review');
        }
        assert.ok(newAssignment, 'approved payload did not create a lab draft');
        assert.equal(newAssignment.published, false);
        const newAssignmentDetail = await api('GET', `/api/assignments/${newAssignment.id}/`, { token: teacher1Again.token });
        assert.equal(newAssignmentDetail.status, 200);
        assert.match(newAssignmentDetail.data.active_section.netlist, /V1 in 0 5/);
        assert.equal(newAssignmentDetail.data.published, false);
        const liveErrors = await session.evaluate('window.__phase3Errors || []');
        assert.deepEqual(liveErrors, []);
        await session.screenshot('phase3-live-browser-approved.png');
        // Reload the app page in a fresh JS context; sessionStorage survives and the saved draft reopens from the server library.
        await session.send('Page.navigate', { url: base + '/?reopen=1' });
        await waitFor(`location.search === '?reopen=1' && document.readyState === 'complete' && typeof showImport === 'function' && typeof RasterReview !== 'undefined' && document.querySelector('#main .filters') !== null`, 20000, 'page reload');
        await setLiveDocument();
        await session.evaluate(`document.querySelector('[data-raster-open-library]').click()`);
        await waitFor(`[...document.querySelectorAll('.raster-library-row')].some(row => row.textContent.includes('Browser live review'))`, 15000, 'live saved draft library');
        await session.evaluate(`(()=>{const row=[...document.querySelectorAll('.raster-library-row')].find(item=>item.textContent.includes('Browser live review'));if(!row)throw Error('saved row missing');row.querySelector('[data-raster-open-saved]').click();return true;})()`);
        await waitFor(`document.querySelector('[data-raster-persistent]')?.textContent.includes('Server draft #${liveDraft.id}') && document.querySelector('[data-raster-header-status]')?.textContent === 'Instructor approved' && document.querySelector('[data-raster-approved]')`, 15000, 'reopened saved draft after reload');
        const reopened = await session.evaluate(`(()=>{const s=RasterReview.states.get(imported.incomplete_figures[0]);return {id:s.persistent?.id,status:s.persistent?.status,output:s.draft.checkConfig?.output,revision:s.persistent?.revision};})()`);
        assert.equal(reopened.id, liveDraft.id);
        assert.equal(reopened.status, 'instructor_approved');
        assert.equal(reopened.output, 'out');
        assert.equal(reopened.revision, 1);
        await session.screenshot('phase3-live-browser-reopened.png');
        console.log('   phase 3 real browser: save, backend validation, explicit approval, payload transfer and reopen after reload verified against isolated server');
      } finally {
        if (session) await session.cleanup();
      }
    } else {
      console.log('   phase 3 real browser flow skipped: no local Chrome/Edge or Node WebSocket/fetch');
    }
    console.log('   phase 3 server integration: 2 teachers, student denial, conflicts, approval payload, revert, restart persistence and exam isolation verified');
  } finally {
    await stopServer();
    try { fs.rmSync(dir, { recursive: true, force: true, maxRetries: 6, retryDelay: 150 }); } catch (_) {}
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
  const setSelect = async (selector, value) => ev(`(()=>{const el=document.querySelector(${JSON.stringify(selector)});if(!el)throw Error('missing select '+${JSON.stringify(selector)});el.value=${JSON.stringify(value)};el.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
  const setCheckbox = async (selector, checked) => ev(`(()=>{const el=document.querySelector(${JSON.stringify(selector)});if(!el)throw Error('missing checkbox '+${JSON.stringify(selector)});el.checked=${checked ? 'true' : 'false'};el.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
  const applyDetail = (index, overrides) => ev(`(()=>{const state=RasterReview.states.get(imported.incomplete_figures[${index}]);const detail=window.__detailForState(${index},${JSON.stringify(overrides || {})});RasterReview.applyDetail(state,detail);return true;})()`);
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

    await test('raster browser phase 3: save, autosave, backend validation statuses and approval gating', async () => {
      await reset();
      const figure = miniFigure('fig-flow');
      await render(samplePayloadFrom(RASTER_3, { figures: [figure], name: 'flow.pdf' }), { sourceName: 'flow.pdf', fingerprint: 'b'.repeat(64) });
      assert.match(await text('[data-raster-persistent]'), /Persistent review draft/);
      assert.match(await text('[data-raster-save-indicator]'), /Local draft only — not saved to server/);
      assert.match(await text('[data-raster-header-status]'), /Incomplete/);
      assert.equal(await ev('document.querySelector("[data-raster-approve]")'), null);
      assert.equal(await ev('document.querySelector("[data-raster-start-persistent]").disabled'), false);
      await setSelect('[data-raster-component-select]', '1');
      await setField('[data-raster-edit-field="value"]', '1k');
      assert.match(await text('[data-raster-header-status]'), /Editing/);
      assert.equal(await ev('document.querySelector(".raster-review").dataset.rasterReviewStatus'), 'editing');
      // Save to server: persistent draft, revision 1, status Editing.
      await ev(`(()=>{const detail=window.__detailForState(0,{id:41,status:'editing',revision:1});window.__queue([{response:{draft:detail,created:true}}]);return true})()`);
      await ev(`document.querySelector('[data-raster-start-persistent]').click()`);
      await sleep(80);
      let callsNow = await calls();
      const startCall = callsNow.find(call => call.route === 'raster/drafts' && call.body && call.body.figure);
      assert.ok(startCall, 'create draft call missing');
      assert.equal(startCall.body.source_fingerprint, 'b'.repeat(64));
      assert.equal(startCall.body.figure.figure, 'fig-flow');
      assert.equal(startCall.body.edited_graph.components.find(c => c.id === 'R1').value, '1k');
      assert.match(await text('[data-raster-persistent]'), /Server draft #41 · revision 1/);
      assert.match(await text('[data-raster-save-indicator]'), /Saved · revision 1/);
      assert.match(await text('[data-raster-header-status]'), /Editing/);
      assert.match(await text('[data-raster-nav="0"]'), /Editing/);
      assert.equal(await ev('document.querySelector("[data-raster-approve]").disabled'), true);
      assert.equal(callsNow.some(call => call.route === 'assignments/create'), false);
      // Edit after save: unsaved indicator, then debounced autosave creates revision 2.
      await setField('[data-raster-edit-field="value"]', '2k');
      assert.match(await text('[data-raster-save-indicator]'), /Unsaved local changes/);
      await ev(`(()=>{const detail=window.__detailForState(0,{id:41,status:'editing',revision:2});window.__queue([{response:{draft:detail,saved:true,unchanged:false,revision:2}}]);return true})()`);
      await sleep(1250);
      callsNow = await calls();
      let saveCalls = callsNow.filter(call => call.route === 'raster/drafts/41/save');
      assert.equal(saveCalls.length, 1, 'autosave did not fire exactly once');
      assert.equal(saveCalls[0].body.kind, 'auto');
      assert.equal(saveCalls[0].body.base_revision, 1);
      assert.equal(saveCalls[0].body.edited_graph.components.find(c => c.id === 'R1').value, '2k');
      assert.match(await text('[data-raster-save-indicator]'), /Saved · revision 2/);
      // Manual save creates revision 3 and replaces the scheduled autosave.
      await setField('[data-raster-edit-field="value"]', '3k');
      await ev(`(()=>{const detail=window.__detailForState(0,{id:41,status:'editing',revision:3});window.__queue([{response:{draft:detail,saved:true,unchanged:false,revision:3}}]);return true})()`);
      await ev(`document.querySelector('[data-raster-save-now]').click()`);
      await sleep(80);
      saveCalls = (await calls()).filter(call => call.route === 'raster/drafts/41/save');
      assert.equal(saveCalls.length, 2);
      assert.equal(saveCalls[1].body.kind, 'manual');
      assert.equal(saveCalls[1].body.base_revision, 2);
      assert.match(await text('[data-raster-save-indicator]'), /Saved · revision 3/);
      // Failed backend validation -> Validation required, approval disabled.
      const disclaimer = 'Simulation success does not verify electrical correctness by itself; the instructor must review the corrected graph and explicitly approve it.';
      await ev(`(()=>{const validation={ok:false,errors:[{code:'missing_pin',message:'R1 missing pin or unassigned net.'}],warnings:[],checks:{components:3,pins_assigned:2,pins_expected:6,confirmations_complete:false},simulation_summary:null,disclaimer:${JSON.stringify(disclaimer)}};const detail=window.__detailForState(0,{id:41,status:'validation_required',revision:3,validated_revision:3,validation_fresh:true,can_approve:false,validation});window.__queue([{response:{draft:detail,validation,status:'validation_required'}}]);return true})()`);
      await ev(`document.querySelector('[data-raster-validate]').click()`);
      await sleep(80);
      callsNow = await calls();
      const validateCalls = callsNow.filter(call => call.route === 'raster/drafts/41/validate');
      assert.equal(validateCalls.length, 1);
      assert.deepEqual(validateCalls[0].body, { base_revision: 3 });
      assert.match(await text('[data-raster-header-status]'), /Validation required/);
      assert.match(await text('[data-raster-persistent]'), /Backend validation found 1 issue/);
      assert.match(await text('[data-raster-validation-result]'), /missing_pin/);
      assert.equal(await ev('document.querySelector("[data-raster-approve]").disabled'), true);
      assert.equal(await ev(`document.querySelector('[data-raster-nav="0"]').textContent.includes('Validation required')`), true);
      assert.equal(await ev('document.querySelector(".raster-review").dataset.rasterReviewStatus'), 'validation_required');
      // Successful backend validation -> Ready for review; approve becomes available only now.
      await ev(`(()=>{const validation={ok:true,errors:[],warnings:[],checks:{components:3,pins_assigned:6,pins_expected:6,confirmations_complete:true,simulation_ran:true,simulation_ok:true},simulation_summary:{dc:2.5,vpp:1.25,gain:1.02,phase:0},disclaimer:${JSON.stringify(disclaimer)}};const detail=window.__detailForState(0,{id:41,status:'ready_for_review',revision:3,validated_revision:3,validation_fresh:true,can_approve:true,validation});window.__queue([{response:{draft:detail,validation,status:'ready_for_review'}}]);return true})()`);
      await ev(`document.querySelector('[data-raster-validate]').click()`);
      await sleep(80);
      assert.match(await text('[data-raster-header-status]'), /Ready for review/);
      assert.match(await text('[data-raster-validation-result]'), /Backend validation passed · revision 3/);
      assert.match(await text('[data-raster-validation-result]'), /Simulation success does not verify electrical correctness/);
      assert.match(await text('[data-raster-simulation-badge]'), /Backend validated/);
      assert.equal(await ev('document.querySelector("[data-raster-approve]").disabled'), false);
      assert.equal(await ev('document.querySelector(".raster-review").dataset.rasterReviewStatus'), 'ready_for_review');
      assert.equal((await calls()).some(call => call.route === 'raster/drafts/41/approve' || call.route === 'assignments/create'), false);
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser phase 3: explicit approval, payload transfer and editing after approval', async () => {
      await reset();
      const figure = miniFigure('fig-approval');
      await render(samplePayloadFrom(RASTER_3, { figures: [figure], name: 'approval.pdf' }), { sourceName: 'approval.pdf', fingerprint: 'c'.repeat(64) });
      const validation = { ok: true, errors: [], warnings: [], checks: { components: 3, pins_assigned: 6, pins_expected: 6, confirmations_complete: true, simulation_ran: true, simulation_ok: true }, simulation_summary: { dc: 2.5, vpp: 1.25, gain: 1.02, phase: 0 }, disclaimer: 'Simulation success does not verify electrical correctness by itself; the instructor must review the corrected graph and explicitly approve it.' };
      await ev(`(()=>{const state=RasterReview.states.get(imported.incomplete_figures[0]);const detail=window.__detailForState(0,{id:42,status:'ready_for_review',revision:3,validated_revision:3,validation_fresh:true,can_approve:true,validation:${JSON.stringify(validation)}});RasterReview.applyDetail(state,detail);return true})()`);
      assert.match(await text('[data-raster-header-status]'), /Ready for review/);
      assert.equal(await ev('document.querySelector("[data-raster-approve]").disabled'), false);
      await ev(`document.querySelector('[data-raster-approve]').click()`);
      assert.match(await text('.raster-approval-box'), /Confirm instructor approval/);
      assert.match(await text('.raster-approval-box'), /simulation alone does not prove electrical correctness/);
      assert.equal(await ev('document.querySelector("[data-raster-approve-confirm-btn]").disabled'), true);
      await setCheckbox('[data-raster-approve-confirm]', true);
      assert.equal(await ev('document.querySelector("[data-raster-approve-confirm-btn]").disabled'), false);
      await ev(`(()=>{
        const validation=${JSON.stringify(validation)};
        const detail=window.__detailForState(0,{id:42,status:'instructor_approved',revision:3,validated_revision:3,validation_fresh:true,can_approve:false,approved_by:'instructor',approved_at:new Date().toISOString(),approved_revision:3,validation});
        const netlist='V1 in 0 5\\nR1 in out 1k\\nR2 out 0 2k';
        const config={source:'V1',output:'out',frequency:1000,amplitude:1,waveform:'sine'};
        detail.review_payload={schema:'scopesense.raster_review_payload/1',draft_id:42,revision:3,status:'instructor_approved',netlist,config,approval:{draft_id:42,revision:3,approved_by:'instructor',approved_at:detail.approved_at,confirmed_reviewed:true},assignment_payload:{title:'Approval stage',summary:'Approved raster review',source:'',pages:[],steps:[],import_key:'raster-review-42-r3',sections:[{title:'Approval stage',figure:'fig-approval',page:1,netlist,config,readings:[{metric:'vpp',label:'Output swing',tolerance:5,absolute:0}],questions:[],source:'',pages:[],incomplete_reason:''}]}};
        window.__queue([{response:{draft:detail,approved:true,already_approved:false,review_payload:detail.review_payload}}]);
        return true;
      })()`);
      await ev(`document.querySelector('[data-raster-approve-confirm-btn]').click()`);
      await sleep(80);
      let callsNow = await calls();
      const approveCalls = callsNow.filter(call => call.route === 'raster/drafts/42/approve');
      assert.equal(approveCalls.length, 1);
      assert.deepEqual(approveCalls[0].body, { approve: true, confirm_reviewed: true, base_revision: 3 });
      assert.match(await text('[data-raster-header-status]'), /Instructor approved/);
      assert.match(await text('[data-raster-approved]'), /Instructor approved · revision 3/);
      assert.match(await text('[data-raster-approved]'), /Approval did not publish or create a lab automatically/);
      assert.ok(await ev('document.querySelector("[data-raster-use-approved]")'));
      assert.equal(callsNow.some(call => call.route === 'assignments/create'), false, 'approval must not auto-create a lab');
      await ev(`document.querySelector('[data-raster-show-payload]').click()`);
      assert.match(await text('.raster-payload-preview'), /V1 in 0 5/);
      await ev(`window.__queue([{response:{id:77,duplicate:false,sections:[{id:1}]}}]); document.querySelector('[data-raster-use-approved]').click()`);
      await sleep(80);
      callsNow = await calls();
      const assignmentCall = callsNow.find(call => call.route === 'assignments/create');
      assert.ok(assignmentCall, 'assignment creation call missing');
      assert.equal(assignmentCall.body.import_key, 'raster-review-42-r3');
      assert.equal(assignmentCall.body.sections[0].netlist, 'V1 in 0 5\nR1 in out 1k\nR2 out 0 2k');
      assert.deepEqual(await ev('window.__openedAssignments'), [77]);
      assert.match(await text('#toast'), /Unpublished lab draft created from approved payload/);
      assert.equal(callsNow.some(call => /publish/.test(call.route)), false);
      // Editing after approval warns, then saving reopens the draft for validation.
      await setSelect('[data-raster-component-select]', '1');
      await setField('[data-raster-edit-field="value"]', '4.7k');
      assert.match(await text('[data-raster-persistent]'), /approved at revision 3\. Saving local changes reopens it for validation/);
      await ev(`(()=>{
        const detail=window.__detailForState(0,{id:42,status:'editing',revision:4,validated_revision:3,validation_fresh:false,can_approve:false,approved_by:null,approved_at:null,approved_revision:null,review_payload:{},validation:${JSON.stringify(validation)}});
        detail.revisions=[{number:1,kind:'detected',status:'incomplete',approved:false,created:new Date().toISOString(),note:'Initial detected graph'},{number:2,kind:'manual',status:'editing',approved:false,created:new Date().toISOString(),note:'Manual save'},{number:3,kind:'manual',status:'ready_for_review',approved:true,created:new Date().toISOString(),note:'Validated'},{number:4,kind:'manual',status:'editing',approved:false,created:new Date().toISOString(),note:'Manual save'}];
        window.__queue([{response:{draft:detail,saved:true,unchanged:false,revision:4}}]);
        return true;
      })()`);
      await ev(`document.querySelector('[data-raster-save-now]').click()`);
      await sleep(80);
      callsNow = await calls();
      const saves = callsNow.filter(call => call.route === 'raster/drafts/42/save');
      assert.equal(saves.length, 1);
      assert.equal(saves[0].body.base_revision, 3);
      assert.equal(saves[0].body.edited_graph.components.find(c => c.id === 'R1').value, '4.7k');
      assert.match(await text('[data-raster-header-status]'), /Editing/);
      assert.equal(await ev('document.querySelector("[data-raster-approved]")'), null);
      assert.equal(await ev('document.querySelector("[data-raster-approve]").disabled'), true);
      assert.match(await text('[data-raster-validation-result]'), /Last backend validation was for revision 3; current draft revision is 4/);
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser phase 3: Original, Edited and Differences comparison uses signs and colours', async () => {
      await reset();
      await render(samplePayloadFrom(RASTER_3, { figures: [miniFigure('fig-compare')], name: 'compare.pdf' }));
      // Add R3 (new component) with value and pins.
      await ev(`document.querySelector('[data-raster-add-component]').click()`);
      assert.equal(await ev('document.querySelector("[data-raster-editor] input[readonly]").value'), 'R3');
      await setField('[data-raster-edit-field="value"]', '3k');
      await setField('[data-raster-edit-field="pin"][data-raster-pin-index="0"]', 'out');
      await setField('[data-raster-edit-field="pin"][data-raster-pin-index="1"]', '0');
      // Delete R2.
      await setSelect('[data-raster-component-select]', '2');
      await ev(`document.querySelector('[data-raster-delete-component]').click()`);
      // Change R1 value and both pins.
      await setSelect('[data-raster-component-select]', '1');
      await setField('[data-raster-edit-field="value"]', '1k');
      await setField('[data-raster-edit-field="pin"][data-raster-pin-index="0"]', 'in');
      await setField('[data-raster-edit-field="pin"][data-raster-pin-index="1"]', 'out');
      const diff = await ev(`(()=>{const state=RasterReview.states.get(imported.incomplete_figures[0]);return RasterReview.localDiff(state);})()`);
      assert.equal(diff.counts.added, 1);
      assert.equal(diff.counts.deleted, 1);
      assert.equal(diff.counts.changed_values, 1);
      assert.equal(diff.counts.changed_connections, 2);
      // Switch to PDF-only first, then Original compare tab: graph overlay must become visible.
      await ev(`document.querySelector('[data-raster-view="original"]').click()`);
      await ev(`document.querySelector('[data-raster-compare-view="original"]').click()`);
      assert.notEqual(await ev('getComputedStyle(document.querySelector("[data-raster-overlay]")).display'), 'none');
      assert.equal(await ev('document.querySelector("[data-raster-compare-view=\\"original\\"]").getAttribute("aria-pressed")'), 'true');
      assert.equal(await ev('document.querySelector("[data-raster-diff-panel]").hidden'), true);
      assert.match(await text('[data-raster-compare-note]'), /original detected graph \(read-only\)/);
      assert.equal(await ev('document.querySelectorAll(".raster-review .raster-symbol").length'), 4);
      assert.equal(await ev('document.querySelectorAll(".raster-review .raster-symbol.is-added,.raster-review .raster-symbol.is-changed,.raster-review .raster-symbol.is-deleted").length'), 0);
      assert.equal(await text('[data-label-symbol="2"]'), 'R2');
      assert.equal(await ev('document.querySelector(\'[data-label-symbol="10000"]\')'), null);
      // Edited view shows only the current graph.
      await ev(`document.querySelector('[data-raster-compare-view="edited"]').click()`);
      assert.equal(await ev('document.querySelector("[data-raster-diff-panel]").hidden'), true);
      assert.equal(await ev('document.querySelectorAll(".raster-review .raster-symbol").length'), 4);
      assert.equal(await ev('document.querySelector(\'[data-symbol-index="2"]\')'), null);
      assert.ok(await ev('document.querySelector(\'[data-symbol-index="1"]\').classList.contains("is-changed")'));
      assert.ok(await ev('document.querySelector(\'[data-symbol-index="10000"]\').classList.contains("is-added")'));
      assert.equal(await ev('document.querySelectorAll(".raster-review .raster-symbol.is-deleted").length'), 0);
      assert.equal(await text('[data-label-symbol="10000"]'), 'R3');
      // Differences view adds deleted markers, text signs and side diff breakdown.
      await ev(`document.querySelector('[data-raster-compare-view="differences"]').click()`);
      assert.equal(await ev('document.querySelector("[data-raster-diff-panel]").hidden'), false);
      assert.equal(await ev('document.querySelectorAll(".raster-review .raster-symbol").length'), 5);
      assert.ok(await ev('document.querySelector(\'[data-symbol-index="2"]\').classList.contains("is-deleted")'));
      assert.equal(await text('[data-label-symbol="2"]'), 'DEL R2');
      assert.equal(await text('[data-label-symbol="1"]'), '~ R1');
      assert.equal(await text('[data-label-symbol="10000"]'), '+ R3');
      const panel = await text('[data-raster-diff-panel]');
      assert.match(panel, /Differences · Original vs Edited/);
      assert.match(panel, /Signs and words are shown alongside colour/);
      assert.match(panel, /\+ Added R3/);
      assert.match(panel, /× Deleted R2/);
      assert.match(panel, /~ Changed value R1: \? → 1k/);
      assert.match(panel, /≠ Changed pin R1 Terminal A: unassigned → in/);
      assert.match(panel, /≠ Changed pin R1 Terminal B: unassigned → out/);
      assert.match(panel, /Added components \(1\)/);
      assert.match(panel, /Deleted components \(1\)/);
      assert.match(panel, /Changed values \(1\)/);
      assert.match(panel, /Changed pin connections \(2\)/);
      const colors = await ev(`(()=>{const box=i=>getComputedStyle(document.querySelector('.raster-symbol[data-symbol-index="'+i+'"] .raster-symbol-box')).stroke;return {added:box(10000),changed:box(1),deleted:box(2)};})()`);
      assert.equal(colors.added, 'rgb(11, 110, 138)');
      assert.equal(colors.changed, 'rgb(199, 84, 18)');
      assert.equal(colors.deleted, 'rgb(138, 63, 0)');
      await ev(`document.querySelector('.raster-layout').scrollIntoView({block:'start'}); true`);
      await sleep(120);
      await browser.screenshot('phase3-compare-differences-1365.png');
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser phase 3: confirmations resolve uncertainties and remaining problems stay visible', async () => {
      await reset();
      await render(samplePayloadFrom(RASTER_5, { name: 'confirm.pdf' }));
      await ev(`document.querySelector('[data-raster-compare-view="differences"]').click()`);
      assert.ok(await ev('document.querySelector(\'[data-raster-figure-confirm="ground"]\')'));
      let panel = await text('[data-raster-diff-panel]');
      assert.match(panel, /Remaining problems/);
      assert.match(panel, /Ground connection confirmation is still required/);
      assert.doesNotMatch(panel, /Ground connections confirmed/);
      await setCheckbox('[data-raster-figure-confirm="ground"]', true);
      assert.equal(await ev('document.querySelector(\'[data-raster-figure-confirm="ground"]\').checked'), true);
      panel = await text('[data-raster-diff-panel]');
      assert.match(panel, /Resolved uncertainties/);
      assert.match(panel, /Ground connections confirmed\./);
      assert.doesNotMatch(panel, /Ground connection confirmation is still required/);
      // Component-level confirmations for Q1.
      await setSelect('[data-raster-component-select]', '3');
      assert.match(await text('[data-raster-details]'), /Q1/);
      assert.equal(await ev('document.querySelectorAll("[data-raster-editor] [data-raster-confirm]").length'), 3);
      await setCheckbox('[data-raster-editor] [data-raster-confirm="orientation"]', true);
      await setCheckbox('[data-raster-editor] [data-raster-confirm="pin_order"]', true);
      await setCheckbox('[data-raster-editor] [data-raster-confirm="polarity"]', true);
      assert.equal(await ev('document.querySelector(\'[data-raster-editor] [data-raster-confirm="orientation"]\').checked'), true);
      assert.equal(await ev('document.querySelector(\'[data-raster-editor] [data-raster-confirm="pin_order"]\').checked'), true);
      assert.equal(await ev('document.querySelector(\'[data-raster-editor] [data-raster-confirm="polarity"]\').checked'), true);
      panel = await text('[data-raster-diff-panel]');
      assert.match(panel, /Pin orientation\/polarity confirmed\./);
      assert.match(panel, /Remaining problems/);
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser phase 3: save conflicts can reload latest or overwrite; network errors retry', async () => {
      await reset();
      await render(samplePayloadFrom(RASTER_3, { figures: [miniFigure('fig-conflict')], name: 'conflict.pdf' }), { sourceName: 'conflict.pdf', fingerprint: 'd'.repeat(64) });
      await applyDetail(0, { id: 55, revision: 2, status: 'editing' });
      assert.match(await text('[data-raster-save-indicator]'), /Saved · revision 2/);
      await setSelect('[data-raster-component-select]', '1');
      await setField('[data-raster-edit-field="value"]', '2k');
      // Two-tab conflict: save returns 409, frontend then loads current server revision for the conflict panel.
      await ev(`(()=>{
        const server=window.__detailForState(0,{id:55,status:'ready_for_review',revision:5,validated_revision:5,validation_fresh:true,can_approve:true,validation:{ok:true,errors:[],checks:{},simulation_summary:{}}});
        server.edited_graph.components.find(c=>c.id==='R1').value='8k';
        window.__queue([
          {error:'Draft changed since revision 2 was loaded.',status:409},
          {response:{draft:server}}
        ]);
        return true;
      })()`);
      await ev(`document.querySelector('[data-raster-save-now]').click()`);
      await sleep(100);
      let callsNow = await calls();
      const conflictSaves = callsNow.filter(call => call.route === 'raster/drafts/55/save');
      assert.equal(conflictSaves.length, 1);
      assert.equal(conflictSaves[0].body.base_revision, 2);
      assert.equal(callsNow.filter(call => call.route === 'raster/drafts/55' && !call.body).length, 1);
      assert.match(await text('.raster-conflict'), /Save conflict detected/);
      assert.match(await text('.raster-conflict'), /Server revision: 5 · Ready for review/);
      assert.equal(await ev('document.querySelector("[data-raster-save-now]").disabled'), true);
      assert.equal(await ev('document.querySelector("[data-raster-validate]").disabled'), true);
      assert.equal(await ev('document.querySelector("[data-raster-approve]").disabled'), true);
      assert.match(await text('[data-raster-save-indicator]'), /Conflict/);
      assert.equal(await ev('document.querySelector(".raster-review").dataset.rasterSaveState'), 'conflict');
      assert.equal(await ev(`RasterReview.states.get(imported.incomplete_figures[0]).draft.components.find(c=>c.id==='R1').value`), '2k');
      // Overwrite uses the freshly fetched server revision as base.
      await ev(`(()=>{const detail=window.__detailForState(0,{id:55,status:'editing',revision:6});window.__queue([{response:{draft:detail,saved:true,unchanged:false,revision:6}}]);return true})()`);
      await ev(`document.querySelector('[data-raster-conflict-overwrite]').click()`);
      await sleep(100);
      callsNow = await calls();
      const allSaves = callsNow.filter(call => call.route === 'raster/drafts/55/save');
      assert.equal(allSaves.length, 2);
      assert.equal(allSaves[1].body.base_revision, 5);
      assert.equal(allSaves[1].body.edited_graph.components.find(c => c.id === 'R1').value, '2k');
      assert.equal(await ev('document.querySelector(".raster-conflict")'), null);
      assert.match(await text('[data-raster-save-indicator]'), /Saved · revision 6/);
      assert.equal(await ev('RasterReview.hasUnsavedRasterDrafts()'), false);
      // Reload latest discards local edits and replaces the graph with server revision 7.
      await setField('[data-raster-edit-field="value"]', '3k');
      await ev(`(()=>{
        const server=window.__detailForState(0,{id:55,status:'editing',revision:7});
        server.edited_graph.components.find(c=>c.id==='R1').value='9k';
        window.__queue([
          {error:'Draft changed since revision 6 was loaded.',status:409},
          {response:{draft:server}},
          {response:{draft:server}}
        ]);
        return true;
      })()`);
      await ev(`document.querySelector('[data-raster-save-now]').click()`);
      await sleep(100);
      assert.match(await text('.raster-conflict'), /Server revision: 7/);
      await ev(`document.querySelector('[data-raster-conflict-reload]').click()`);
      await sleep(100);
      assert.equal(await ev(`RasterReview.states.get(imported.incomplete_figures[0]).draft.components.find(c=>c.id==='R1').value`), '9k');
      assert.match(await text('[data-raster-save-indicator]'), /Saved · revision 7/);
      assert.equal(await ev('document.querySelector(".raster-conflict")'), null);
      assert.equal(await ev('RasterReview.hasUnsavedRasterDrafts()'), false);
      // Server save network error keeps local edits and offers retry.
      await applyDetail(0, { id: 60, revision: 1, status: 'editing' });
      await setField('[data-raster-edit-field="value"]', '4.7k');
      await queue([{ error: 'Cannot reach the local ScopeSense server. Check that it is running on this computer and try again.' }]);
      await ev(`document.querySelector('[data-raster-save-now]').click()`);
      await sleep(80);
      assert.match(await text('.raster-persist-error'), /Save failed/);
      assert.match(await text('.raster-persist-error'), /Cannot reach the local ScopeSense server/);
      assert.equal(await ev(`RasterReview.states.get(imported.incomplete_figures[0]).draft.components.find(c=>c.id==='R1').value`), '4.7k');
      await ev(`window.__queue([{response:{draft:window.__detailForState(0,{id:60,status:'editing',revision:2}),saved:true,unchanged:false,revision:2}}]); document.querySelector('[data-raster-retry-failed]').click()`);
      await sleep(100);
      callsNow = await calls();
      const retrySave = callsNow.filter(call => call.route === 'raster/drafts/60/save').pop();
      assert.equal(retrySave.body.base_revision, 1);
      assert.equal(retrySave.body.edited_graph.components.find(c => c.id === 'R1').value, '4.7k');
      assert.match(await text('[data-raster-save-indicator]'), /Saved · revision 2/);
      assert.equal(await ev('document.querySelector(".raster-save-error")'), null);
      assert.equal(await ev('RasterReview.hasUnsavedRasterDrafts()'), false);
      // Initial save failure (no server draft yet) also exposes a retry without losing edits.
      await reset();
      await render(samplePayloadFrom(RASTER_3, { figures: [miniFigure('fig-retry')], name: 'retry.pdf' }), { sourceName: 'retry.pdf', fingerprint: 'e'.repeat(64) });
      await setSelect('[data-raster-component-select]', '1');
      await setField('[data-raster-edit-field="value"]', '1k');
      await queue([{ error: 'Server temporarily unavailable.' }]);
      await ev(`document.querySelector('[data-raster-start-persistent]').click()`);
      await sleep(80);
      assert.match(await text('.raster-persist-error'), /Save failed/);
      assert.match(await text('.raster-persist-error'), /Server temporarily unavailable/);
      assert.equal(await ev(`RasterReview.states.get(imported.incomplete_figures[0]).draft.components.find(c=>c.id==='R1').value`), '1k');
      await ev(`window.__queue([{response:{draft:window.__detailForState(0,{id:61,status:'editing',revision:1}),created:true}}]); document.querySelector('[data-raster-retry-failed]').click()`);
      await sleep(100);
      callsNow = await calls();
      assert.equal(callsNow.filter(call => call.route === 'raster/drafts').length, 2);
      assert.match(await text('[data-raster-save-indicator]'), /Saved · revision 1/);
      assert.match(await text('[data-raster-header-status]'), /Editing/);
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser phase 3: revision history can revert to an earlier snapshot', async () => {
      await reset();
      await render(samplePayloadFrom(RASTER_3, { figures: [miniFigure('fig-revert')], name: 'revert.pdf' }), { sourceName: 'revert.pdf', fingerprint: 'f'.repeat(64) });
      await setSelect('[data-raster-component-select]', '1');
      await setField('[data-raster-edit-field="value"]', '2k');
      await ev(`(()=>{
        const now=new Date().toISOString();
        const detail=window.__detailForState(0,{id:70,status:'editing',revision:3});
        detail.revisions=[
          {number:1,kind:'detected',status:'incomplete',approved:false,created:now,note:'Initial detected graph'},
          {number:2,kind:'manual',status:'editing',approved:false,created:now,note:'Manual save'},
          {number:3,kind:'manual',status:'editing',approved:false,created:now,note:'Manual save'}
        ];
        RasterReview.applyDetail(RasterReview.states.get(imported.incomplete_figures[0]),detail);
        return true;
      })()`);
      assert.match(await text('[data-raster-persistent]'), /Revision history \(3\)/);
      await ev(`window.__confirmResult=false; document.querySelector('[data-raster-revert="1"]').click()`);
      assert.equal((await calls()).filter(call => call.route.endsWith('/revert')).length, 0, 'cancelled revert must not call API');
      await ev(`window.__confirmResult=true; window.__queue([{response:{draft:(()=>{const now=new Date().toISOString();const d=window.__detailForState(0,{id:70,status:'editing',revision:4});d.edited_graph.components.find(c=>c.id==='R1').value='1k';d.revisions=[{number:4,kind:'revert',status:'editing',approved:false,created:now,note:'Reverted to revision 1'},{number:3,kind:'manual',status:'editing',approved:false,created:now,note:'Manual save'},{number:2,kind:'manual',status:'editing',approved:false,created:now,note:'Manual save'},{number:1,kind:'detected',status:'incomplete',approved:false,created:now,note:'Initial detected graph'}];return d;})(),reverted:true,unchanged:false,revision:4,source_revision:1}}]); document.querySelector('[data-raster-revert="1"]').click()`);
      await sleep(100);
      const revertCalls = (await calls()).filter(call => call.route === 'raster/drafts/70/revert');
      assert.equal(revertCalls.length, 1);
      assert.deepEqual(revertCalls[0].body, { revision: 1, base_revision: 3 });
      assert.equal(await ev(`RasterReview.states.get(imported.incomplete_figures[0]).draft.components.find(c=>c.id==='R1').value`), '1k');
      assert.match(await text('[data-raster-save-indicator]'), /Saved · revision 4/);
      assert.match(await text('[data-raster-header-status]'), /Editing/);
      assert.match(await text('[data-raster-persistent]'), /Revision history \(4\)/);
      assert.match(await text('[data-raster-persistent]'), /Reverted to revision 1/);
      assert.match(await text('[data-raster-persistent]'), /No fresh backend validation is available yet/);
      assert.equal(await ev('document.querySelector("[data-raster-approve]").disabled'), true);
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser phase 3: saved draft library loads, retries and reopens a server draft', async () => {
      await reset();
      await render(samplePayloadFrom(RASTER_3, { figures: [miniFigure('fig-saved-source')], name: 'source.pdf' }), { sourceName: 'source.pdf', fingerprint: 'a'.repeat(64) });
      const savedDetail = await ev(`(()=>{
        const base=window.__detailForState(0,{id:90,title:'Saved stage',source_name:'saved.pdf',figure_identity:'saved-1',status:'ready_for_review',revision:4,validated_revision:4,validation_fresh:true,can_approve:true,validation:{ok:true,errors:[],checks:{components:3,pins_assigned:6,pins_expected:6,confirmations_complete:true},simulation_summary:{dc:2.5,vpp:1.25}}});
        base.edited_graph.components.find(c=>c.id==='R1').value='3.3k';
        base.revisions=[{number:4,kind:'manual',status:'ready_for_review',approved:false,created:new Date().toISOString(),note:'Manual save'}];
        return base;
      })()`);
      // Make local edits dirty so opening the saved draft exercises the confirm/clear path.
      await setSelect('[data-raster-component-select]', '1');
      await setField('[data-raster-edit-field="value"]', '2k');
      assert.equal(await ev('RasterReview.hasUnsavedRasterDrafts()'), true);
      await queue([{ error: 'Saved drafts server unavailable.' }]);
      await ev(`document.querySelector('[data-raster-open-library]').click()`);
      await sleep(80);
      assert.match(await text('[data-raster-library]'), /Could not load saved drafts/);
      assert.match(await text('[data-raster-library]'), /Saved drafts server unavailable/);
      const listItem = { id: 90, title: 'Saved stage', source_name: 'saved.pdf', page: 1, figure_identity: 'saved-1', status: 'ready_for_review', status_label: 'Ready for review', revision: 4, updated: new Date().toISOString() };
      await queue([{ response: { items: [listItem], total: 1, filtered: 1, counts: { ready_for_review: 1 }, completion: { approved: 0, total: 1, percent: 0, needs_attention: 1 } } }]);
      await ev(`document.querySelector('[data-raster-retry-library]').click()`);
      await sleep(80);
      assert.match(await text('[data-raster-library]'), /Saved drafts on server \(1\)/);
      assert.match(await text('[data-raster-library]'), /Saved stage/);
      assert.match(await text('[data-raster-library]'), /Ready for review/);
      assert.equal(await ev('document.querySelector("[data-raster-open-library]").getAttribute("aria-expanded")'), 'true');
      // Manager search filters the saved draft list too.
      await ev(`(()=>{const i=document.querySelector('[data-raster-search]');i.value='nomatch';i.dispatchEvent(new Event('input',{bubbles:true}));return true})()`);
      assert.match(await text('[data-raster-library]'), /No saved drafts match the current search\/filter/);
      await ev(`(()=>{const i=document.querySelector('[data-raster-search]');i.value='stage';i.dispatchEvent(new Event('input',{bubbles:true}));return true})()`);
      assert.match(await text('[data-raster-library]'), /Saved stage/);
      await ev(`(()=>{const i=document.querySelector('[data-raster-search]');i.value='';i.dispatchEvent(new Event('input',{bubbles:true}));return true})()`);
      await queue([{ response: { draft: savedDetail } }]);
      await ev(`document.querySelector('[data-raster-open-saved="90"]').click()`);
      await sleep(120);
      const reopenCalls = await calls();
      assert.equal(reopenCalls.filter(call => call.route === 'raster/drafts/90' && !call.body).length, 1);
      const body = await ev('document.querySelector("#main").textContent');
      assert.match(body, /Saved raster review · saved\.pdf/);
      assert.match(body, /Reopened from the server/);
      assert.match(body, /Saved raster review draft #90/);
      assert.match(await text('[data-raster-persistent]'), /Server draft #90 · revision 4/);
      assert.match(await text('[data-raster-header-status]'), /Ready for review/);
      assert.equal(await ev(`RasterReview.states.get(imported.incomplete_figures[0]).draft.components.find(c=>c.id==='R1').value`), '3.3k');
      assert.equal(await ev('RasterReview.hasUnsavedRasterDrafts()'), false);
      assert.match(await text('[data-raster-preview-bar]'), /Original page preview unavailable/);
      assert.deepEqual(await errors(), []);
    });

    await test('raster browser phase 3: 20-figure manager supports search, filters, progress, navigation, shortcuts and mobile layouts', async () => {
      await reset();
      await render(guidedFigurePayload(20));
      assert.equal(await ev('document.querySelectorAll(".raster-review").length'), 20);
      assert.equal(await ev('document.querySelectorAll("[data-raster-nav]").length'), 20);
      assert.match(await text('[data-raster-progress-text]'), /0 of 20 approved · 20 need attention/);
      const filterOptions = await ev(`[...document.querySelectorAll('[data-raster-status-filter] option')].map(o=>o.value)`);
      assert.deepEqual(filterOptions, ['', 'incomplete', 'editing', 'validation_required', 'ready_for_review', 'instructor_approved']);
      const filterLabels = await ev(`[...document.querySelectorAll('[data-raster-status-filter] option')].map(o=>o.textContent)`);
      for (const label of ['Incomplete', 'Editing', 'Validation required', 'Ready for review', 'Instructor approved']) assert.ok(filterLabels.includes(label), `missing status option ${label}`);
      // Apply a mix of statuses through the normal detail-application path.
      const statusMap = { 0: 'ready_for_review', 1: 'validation_required', 2: 'instructor_approved', 3: 'editing', 6: 'instructor_approved', 12: 'instructor_approved' };
      for (const [index, status] of Object.entries(statusMap)) {
        const ok = status === 'ready_for_review' || status === 'instructor_approved';
        const number = Number(index);
        await ev(`(()=>{
          const status=${JSON.stringify(status)};
          const detail=window.__detailForState(${number},{id:${200 + number},status,status_label:window.__statusLabels[status],revision:2,validated_revision:2,validation_fresh:true,validation:{ok:${ok},errors:${ok ? '[]' : '[{code:"missing_pin",message:"Incomplete figure"}]'},checks:{components:3,pins_assigned:2,pins_expected:6,confirmations_complete:false},simulation_summary:${ok ? '{dc:2.5,vpp:1.25}' : 'null'}},can_approve:${status === 'ready_for_review'}});
          RasterReview.applyDetail(RasterReview.states.get(imported.incomplete_figures[${number}]),detail);
          return true;
        })()`);
      }
      assert.match(await text('[data-raster-progress-text]'), /3 of 20 approved · 17 need attention/);
      assert.equal(await ev('document.querySelector(".raster-progress").getAttribute("aria-valuenow")'), '3');
      assert.match(await text('[data-raster-nav="2"]'), /Instructor approved/);
      assert.match(await text('[data-raster-nav="1"]'), /Validation required/);
      assert.match(await text('[data-raster-nav="3"]'), /Editing/);
      // Search filter.
      await ev(`(()=>{const i=document.querySelector('[data-raster-search]');i.value='Filter stage';i.dispatchEvent(new Event('input',{bubbles:true}));return true})()`);
      assert.equal(await ev('document.querySelectorAll("[data-raster-nav]:not([hidden])").length'), 5);
      assert.equal(await ev('document.querySelectorAll(".raster-review:not([hidden])").length'), 5);
      assert.match(await text('[data-raster-manager-count]'), /Showing 5 of 20/);
      await ev(`(()=>{const i=document.querySelector('[data-raster-search]');i.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));return true})()`);
      assert.equal(await ev('document.querySelectorAll("[data-raster-nav]:not([hidden])").length'), 20);
      assert.equal(await ev('document.querySelectorAll(".raster-review:not([hidden])").length'), 20);
      // Status filter.
      await setSelect('[data-raster-status-filter]', 'instructor_approved');
      assert.equal(await ev('document.querySelectorAll("[data-raster-nav]:not([hidden])").length'), 3);
      assert.equal(await ev('document.querySelectorAll(".raster-review:not([hidden])").length'), 3);
      assert.match(await text('[data-raster-manager-count]'), /Showing 3 of 20/);
      assert.match(await text('[data-raster-progress-text]'), /3 of 20 approved · 17 need attention/);
      await setSelect('[data-raster-status-filter]', '');
      // Problems-only toggle excludes approved figures.
      await setCheckbox('[data-raster-problems-only]', true);
      assert.equal(await ev('document.querySelectorAll("[data-raster-nav]:not([hidden])").length'), 17);
      assert.equal(await ev('document.querySelectorAll(".raster-review:not([hidden])").length'), 17);
      await setCheckbox('[data-raster-problems-only]', false);
      assert.equal(await ev('document.querySelectorAll("[data-raster-nav]:not([hidden])").length'), 20);
      // Figure navigation: click row, j/k shortcuts, buttons and slash search focus.
      await ev(`document.querySelector('[data-raster-nav="4"]').click()`);
      assert.equal(await ev('document.querySelector("[data-raster-nav=\\"4\\"]").getAttribute("aria-current")'), 'true');
      assert.equal(await ev('document.activeElement && document.activeElement.getAttribute("data-raster-index")'), '4');
      await ev(`(()=>{const m=document.querySelector('[data-raster-manager]');m.dispatchEvent(new KeyboardEvent('keydown',{key:'j',bubbles:true}));return true})()`);
      assert.equal(await ev('document.querySelector("[data-raster-nav=\\"5\\"]").getAttribute("aria-current")'), 'true');
      await ev(`(()=>{const m=document.querySelector('[data-raster-manager]');m.dispatchEvent(new KeyboardEvent('keydown',{key:'k',bubbles:true}));return true})()`);
      assert.equal(await ev('document.querySelector("[data-raster-nav=\\"4\\"]").getAttribute("aria-current")'), 'true');
      await ev(`document.querySelector('[data-raster-next]').click()`);
      assert.equal(await ev('document.querySelector("[data-raster-nav=\\"5\\"]").getAttribute("aria-current")'), 'true');
      await ev(`document.querySelector('[data-raster-prev]').click()`);
      assert.equal(await ev('document.querySelector("[data-raster-nav=\\"4\\"]").getAttribute("aria-current")'), 'true');
      await ev(`(()=>{const m=document.querySelector('[data-raster-manager]');m.dispatchEvent(new KeyboardEvent('keydown',{key:'/',bubbles:true}));return true})()`);
      assert.equal(await ev('document.activeElement && document.activeElement.matches("[data-raster-search]")'), true);
      // Responsive layouts for the 20-figure queue.
      for (const width of [390, 768, 1365]) {
        await browser.setViewport(width, 900);
        await sleep(180);
        const layout = await ev(`(()=>{const m=document.querySelector('[data-raster-manager]').getBoundingClientRect();const s=document.querySelector('[data-raster-search]').getBoundingClientRect();return {overflow:document.documentElement.scrollWidth-window.innerWidth,left:m.left,right:m.right,width:window.innerWidth,searchRight:s.right,managerRight:m.right};})()`);
        assert.ok(layout.overflow <= 1, `manager overflow at ${width}px: ${layout.overflow}`);
        assert.ok(layout.left >= -1 && layout.right <= layout.width + 1, `manager out of bounds at ${width}px`);
        assert.ok(layout.searchRight <= layout.managerRight + 1, `search input overflows manager at ${width}px`);
        await ev(`window.scrollTo(0,0); true`);
        await browser.screenshot(`phase3-manager-20-${width}.png`);
      }
      await browser.setViewport(1365, 900);
      await sleep(120);
      assert.deepEqual(await errors(), []);
    });
  };
}

async function main() {
  await unitTests();
  await test('integration: isolated SQLite + localhost server serves real PDF previews and resolve endpoint', async () => {
    await integrationTest();
  });
  await test('integration phase 3: isolated SQLite + localhost server validates drafts, approval, isolation, revert and restart persistence', async () => {
    await phase3IntegrationTest();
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
